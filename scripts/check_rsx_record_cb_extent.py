"""Compile the production vp_record_cb with authored state, heap and adapters.

vp_record_cb copies the guest vertex-constant bank into the per-draw b0 slot.
The copy now covers only the registers the guest has written (the whole bank
on a slot's first record). The fixture builds the reference bytes itself
(the whole bank, the viewport epilogue, the projection fallback rule), checks
that no other heap byte changes, and states the copy extent of every record.
With --baseline <rev> the vp_record_cb of that revision is compiled the same
way and its per-record slot and record digests must equal the current ones.
The whole-bank rule (the copy before the change) is compiled from the current
text as well and must give the same digests, so the proof needs no revision.
Seven compiled mutants of the extent rule must fail."""
import argparse
import os
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / 'vendor/ps3recomp/libs/video/rsx_d3d12_backend.c'
TEMPLATE = ROOT / 'scripts/fixtures/rsx_record_cb_extent.c.in'
MODES = ('0', '1', '2')      # defaults, VP_FIXPROJ=1, VP_NOFIXPROJ=1
# One rule each: whole bank on a slot's first record, floor of 16 registers,
# mark never decreases, a new heap has no whole-copied slot, the mark is
# clamped to the bank, the mark is one above the highest written register.
MUTANTS = {
    'full-copy': ('      u32 n = RSX_MAX_VERTEX_CONSTANTS;\n      if (*w) n = mark < 16u ? 16u : mark;\n      else *w = 1;\n',
                  '      u32 n = RSX_MAX_VERTEX_CONSTANTS; (void)w;\n'),
    'no-floor': ('if (*w) n = mark < 16u ? 16u : mark;', 'if (*w) n = mark;'),
    'no-first-record': ('      if (*w) n = mark < 16u ? 16u : mark;\n      else *w = 1;\n',
                        '      n = mark < 16u ? 16u : mark; *w = 1;\n'),
    'shrinking-mark': ('if (mark < top) mark = top;', 'mark = top;'),
    'no-heap-guard': ('if (heap != s_d3d.vp_cb_mapped) { heap = s_d3d.vp_cb_mapped; memset(whole, 0, sizeof whole); }',
                      'heap = s_d3d.vp_cb_mapped;'),
    'no-clamp': ('      const u32 top = st->vertex_constants_hi < RSX_MAX_VERTEX_CONSTANTS\n'
                 '                   ? st->vertex_constants_hi + 1u : RSX_MAX_VERTEX_CONSTANTS;\n',
                 '      const u32 top = st->vertex_constants_hi + 1u;\n'),
    'mark-off-by-one': ('? st->vertex_constants_hi + 1u : RSX_MAX_VERTEX_CONSTANTS;',
                        '? st->vertex_constants_hi : RSX_MAX_VERTEX_CONSTANTS;'),
}


def expand(source, record_cb):
    start = source.index('typedef struct {')
    end = source.index('} D3D12DrawRecord;', start) + len('} D3D12DrawRecord;')
    return (TEMPLATE.read_text().replace('@RECORD@', source[start:end]).replace('@RECORD_CB@', record_cb))


def record_cb_of(source):
    start = source.index('static void vp_record_cb(u32 slot, int vs_idx, D3D12DrawRecord* dr)')
    return source[start:source.index('\n}\n', start) + 3]


def build(out, cc, env, name, text):
    src, exe = out / (name + '.c'), out / (name + ('.exe' if os.name == 'nt' else ''))
    src.write_text(text)
    if Path(cc).name.lower() in ('clang-cl', 'clang-cl.exe', 'cl', 'cl.exe'):
        command = [cc, '/nologo', '/std:c11', '/I' + str(ROOT / 'vendor/ps3recomp/include'),
                   '/I' + str(ROOT / 'vendor/ps3recomp/libs/video'), '/DMAX_DRAWS=8', '/DRSX_DRAWS_LIMIT=8', *(['/DBASELINE'] if name in ('baseline', 'whole-bank') else []),
                   str(src), '/Fe' + str(exe), '/Fo' + str(out / (name + '.obj'))]
    else:
        command = [cc, '-std=gnu11', '-I' + str(ROOT / 'vendor/ps3recomp/include'),
                   '/I' + str(ROOT / 'vendor/ps3recomp/libs/video'), '-DMAX_DRAWS=8', '-DRSX_DRAWS_LIMIT=8', *(['-DBASELINE'] if name in ('baseline', 'whole-bank') else []),
                   str(src), '-o', str(exe)]
    result = subprocess.run(command, cwd=out, env=env, capture_output=True, text=True, timeout=120)
    if result.returncode:
        raise RuntimeError(name + ' compiler failure: ' + result.stdout + result.stderr)


def run(out, exe, mode):
    result = subprocess.run([str(exe), mode], capture_output=True, text=True, timeout=60)
    (out / ('run-' + exe.stem + '-' + mode + '.log')).write_text(result.stdout + result.stderr)
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--cc', default=None)
    parser.add_argument('--baseline', help='revision whose vp_record_cb is compiled for the digest comparison')
    args = parser.parse_args()
    env = None
    if os.name == 'nt':
        from project import build_environment
        env = build_environment()
    args.cc = args.cc or (env['MV_CLANG'] if env else os.environ.get('CC', 'cc'))
    current = BACKEND.read_text()
    assert current.count('#define VP_CB_STRIDE      8448') == 1, 'the fixture stride is the backend stride'
    record_cb = record_cb_of(current)
    assert record_cb.count('memcpy(dst, st->vertex_constants, (size_t)n * 16u);') == 1
    with tempfile.TemporaryDirectory(prefix='record-cb-extent-') as directory:
        out = Path(directory)
        build(out, args.cc, env, 'current', expand(current, record_cb))
        exe = out / ('current' + ('.exe' if os.name == 'nt' else ''))
        digests = {}
        for mode in MODES:
            result = run(out, exe, mode)
            if result.returncode or 'PASS vp_record_cb slot bytes' not in result.stdout:
                raise RuntimeError('mode ' + mode + ': ' + result.stdout + result.stderr)
            digests[mode] = [line for line in result.stdout.splitlines() if line.startswith('REC ')]
            print('current mode=' + mode + ' ' + [line for line in result.stdout.splitlines() if line.startswith('TOTAL')][0])
        print('PASS vp_record_cb: slot and record bytes equal the whole-bank reference in three switch modes')
        # The rule before the change (whole bank on every record), from the
        # current text: same bytes, so the same digests.
        before, after = MUTANTS['full-copy']
        build(out, args.cc, env, 'whole-bank', expand(current, record_cb.replace(before, after)))
        exe = out / ('whole-bank' + ('.exe' if os.name == 'nt' else ''))
        for mode in MODES:
            result = run(out, exe, mode)
            if result.returncode or 'PASS vp_record_cb slot bytes' not in result.stdout:
                raise RuntimeError('whole-bank mode ' + mode + ': ' + result.stdout + result.stderr)
            if [line for line in result.stdout.splitlines() if line.startswith('REC ')] != digests[mode]:
                raise RuntimeError('slot or record bytes differ from the whole-bank rule in mode ' + mode)
        print('PASS slot and record digests equal the whole-bank rule in three switch modes')
        if args.baseline:
            try:
                old = subprocess.check_output(['git', 'show', args.baseline + ':vendor/ps3recomp/libs/video/rsx_d3d12_backend.c'],
                                              cwd=ROOT, stderr=subprocess.DEVNULL).decode()
            except subprocess.CalledProcessError:
                raise RuntimeError('baseline revision ' + args.baseline + ' is not in this repository; run where it is')
            assert 'memcpy(dst, st->vertex_constants, RSX_MAX_VERTEX_CONSTANTS * 16);' in record_cb_of(old)
            build(out, args.cc, env, 'baseline', expand(old, record_cb_of(old)))
            exe = out / ('baseline' + ('.exe' if os.name == 'nt' else ''))
            for mode in MODES:
                result = run(out, exe, mode)
                if result.returncode or 'PASS vp_record_cb slot bytes' not in result.stdout:
                    raise RuntimeError('baseline mode ' + mode + ': ' + result.stdout + result.stderr)
                old_digests = [line for line in result.stdout.splitlines() if line.startswith('REC ')]
                if old_digests != digests[mode]:
                    raise RuntimeError('slot or record bytes differ from ' + args.baseline + ' in mode ' + mode)
            print('PASS slot and record digests equal the vp_record_cb of ' + args.baseline + ' (' + str(len(digests['0'])) + ' records x 3 modes)')
        for name, (before, after) in MUTANTS.items():
            assert record_cb.count(before) == 1, name
            build(out, args.cc, env, name, expand(current, record_cb.replace(before, after)))
            exe = out / (name + ('.exe' if os.name == 'nt' else ''))
            rejected = []
            for mode in MODES:
                result = run(out, exe, mode)
                if result.returncode and 'FAIL' in result.stderr:
                    rejected.append(mode + ': ' + result.stderr.strip())
            if not rejected:
                raise RuntimeError('mutant ' + name + ' survived')
            print('mutant ' + name + ': rejected in mode ' + rejected[0])
    print('PASS record constant copy extent')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
