"""RSX_VP_RAW (stage D0): the raw fetch region of an indexed strip against an independent decode.

Compiles the production raw upload, the production indexed draw callback and
the production fetch of today with authored guest memory
(scripts/fixtures/rsx_vp_raw.c.in). The program runs once with the switch off
and once with it on; the records and the vertices of today must digest the
same. --baseline REV compiles the callback at REV with the same fixture and
compares the switch-off digest. Every mutant of the raw upload must fail with
the switch on and must not change the switch-off output.
"""
import argparse
import datetime
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VIDEO = ROOT / 'vendor/ps3recomp/libs/video'
INCLUDE = ROOT / 'vendor/ps3recomp/include'
BACKEND = VIDEO / 'rsx_d3d12_backend.c'
FETCH = VIDEO / 'rsx_vertex_fetch.c'
TEMPLATE = ROOT / 'scripts/fixtures/rsx_vp_raw.c.in'
PASS = 'PASS RSX_VP_RAW'
RAW_COMMENT = '/* RSX_VP_RAW: raw fetch of one indexed strip or fan (stage D0).'
RAW_FUNCTION = 'static const rsx_vp_raw_upload* upload_strip_vp_raw('
RAW_SWITCH = '/* RSX_VP_RAW=1:'
UPLOADS = ('static int vtx_pos_cap(', 'static void read_vp_vertex(', 'static void read_vp_vertex_packed(',
           'static void vp_put_vertex(', 'static u32 index_array_base(', 'static u32 read_guest_index(',
           'static void vp_upload_reserve(', 'static u32 upload_strip_vp_indexed(',
           'static const rsx_vp_index_upload* upload_strip_vp_idxbuf(')
LIMITS = ('VP_CB_STRIDE', 'VP_VERT_STRIDE', 'PHASE_DRAW_B0_BYTES')
# Each mutant changes the raw upload only.
MUTANTS = (
    # The mapping of the first page serves the whole range (PR #363: endpoints only).
    ('wrong-page', 'const u32 n = to - from < left ? to - from : left;', 'const u32 n = to - from;'),
    # Every index the scan reads enters the element range, the restart index too.
    ('restart-counted', 'const u32 index = read_guest_index(state, first + k);',
     'const u32 index = read_guest_index(state, first + k);\n'
     '        if (index < minimum) minimum = index;\n'
     '        if (index > maximum) maximum = index;'),
    # The last element of the range is not copied.
    ('maximum-off-by-one', 'const u64 range = (u64)(maximum - minimum) + 1u;', 'const u64 range = (u64)(maximum - minimum);'),
    # A range above 65535 keeps a 2-byte list.
    ('narrow-list', 'const u32 index_bytes = maximum - minimum > 65535u ? 4u : 2u;', 'const u32 index_bytes = 2u;'),
    # The strip starts again at every draw of one stream.
    ('cursor-reset-each-call', 'if (owner != state || epoch != state->begin_epoch || previous_fan != fan) {', 'if (1) {'),
)


def function(text, signature):
    start = text.index(signature)
    return text[start:text.index('\n}\n', start) + 3]


def raw_block(text):
    """Constants, result type, scratch, helpers and function of the raw upload."""
    if RAW_COMMENT not in text:
        return ''
    start = text.index(RAW_COMMENT)
    return text[start:text.index('\n}\n', text.index(RAW_FUNCTION, start)) + 3]


def switch_block(text, marker):
    """A switch reader with its batch counters: the comment up to its blank line."""
    at = text.find(marker)
    return text[at:text.index('\n\n', at)] if at >= 0 else ''


def expand(source, template):
    limits = ''
    for name in LIMITS:
        found = re.search(r'^#define ' + name + r'[^\n]*', source, re.M)
        if not found:
            raise RuntimeError('anchor changed: #define ' + name)
        limits += found.group(0) + '\n'
    record = source[source.index('typedef struct {'):source.index('} D3D12DrawRecord;') + len('} D3D12DrawRecord;')]
    # The RSX_STRIP_NATIVE switch reader (when present) stands before the merge test.
    callbacks_at = source.find('/* RSX_STRIP_NATIVE=1:')
    if callbacks_at < 0:
        callbacks_at = source.index('static int vp_triangle_can_merge(')
    layout = ''.join(function(source, signature) for signature in ('static void vp_vs_unref(', 'static void vp_layout_begin('))
    profile_at = source.index('/* RSX_VERTEX_PROFILE=1:')
    parts = {
        '@LIMITS@': limits, '@RECORD@': record, '@LAYOUT@': layout,
        '@PROFILE@': source[profile_at:source.index('static void rsx_vertex_profile_finish(', profile_at)],
        '@IDXBUF@': switch_block(source, '/* RSX_VP_IDXBUF=1:'), '@VPRAW@': switch_block(source, RAW_SWITCH),
        '@UPLOADS@': '\n'.join(function(source, signature) for signature in UPLOADS),
        '@RAW@': raw_block(source),
        '@CALLBACKS@': source[callbacks_at:source.index('static void d3d12_bind_texture(', callbacks_at)],
    }
    for key, value in parts.items():
        template = template.replace(key, value)
    return template


def digest_lines(stdout):
    """Per case: the records, bytes and digest of today's output."""
    lines = []
    for line in stdout.splitlines():
        if line.startswith('CASE '):
            found = re.search(r'^(CASE \S+).*?(records=\d+ bytes=\d+ fnv1a=[0-9A-Fa-f]+)$', line)
            if not found:
                raise RuntimeError('case line without digest: ' + line)
            lines.append(found.group(1) + ' ' + found.group(2))
    if not lines:
        raise RuntimeError('no case line in output')
    return lines


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--cc', default=None)
    parser.add_argument('--baseline', help='compile the callback at this revision with the same fixture')
    args = parser.parse_args()
    env = None
    if os.name == 'nt':
        sys.path.insert(0, str(ROOT / 'scripts'))
        from project import build_environment
        env = build_environment()
    args.cc = args.cc or (env['MV_CLANG'] if env else os.environ.get('CC', 'cc'))
    windows = Path(args.cc).name.lower() in ('clang-cl', 'clang-cl.exe', 'cl', 'cl.exe')
    includes = [str(VIDEO), str(INCLUDE)]
    current = BACKEND.read_text(encoding='utf-8')
    cases = [('current', current, True, False)]
    block = raw_block(current)
    if not block:
        raise RuntimeError('anchor changed: the raw upload block is missing')
    for name, old, new in MUTANTS:
        # A mutant that does not apply proves nothing: each must change the block once.
        if block.count(old) != 1:
            raise RuntimeError('preflight control did not find the anchor of mutant ' + name)
        cases.append((name, current.replace(block, block.replace(old, new, 1)), True, True))
    if args.baseline:
        cases.append(('baseline', subprocess.check_output(
            ['git', 'show', args.baseline + ':' + BACKEND.relative_to(ROOT).as_posix()], cwd=ROOT).decode(), False, False))
    stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
    evidence = ROOT / 'temp/checks' / ('vp-raw-' + stamp)
    evidence.mkdir(parents=True)
    results = []
    reference_off = None
    with __import__('tempfile').TemporaryDirectory(prefix='vp-raw-') as directory:
        out = Path(directory)
        for name, source, present, reject in cases:
            folder = out / name
            folder.mkdir()
            exe = folder / (name + ('.exe' if windows else ''))
            unit = folder / (name + '.c')
            unit.write_text(expand(source, TEMPLATE.read_text(encoding='utf-8')), encoding='utf-8', newline='\n')
            defines = ['MAX_DRAWS=8'] + (['VP_RAW_PRESENT'] if present else [])
            objects = []
            for src, obj in ((unit, folder / (name + '.o')), (FETCH, folder / 'fetch.o')):
                if windows:
                    command = [args.cc, '/nologo', '/std:c17', '/O2', *['/I' + p for p in includes],
                               *['/D' + d for d in defines], '/c', str(src), '/Fo' + str(obj)]
                else:
                    command = [args.cc, '-std=gnu11', '-O2', *['-I' + p for p in includes],
                               *['-D' + d for d in defines], '-c', str(src), '-o', str(obj)]
                built = subprocess.run(command, cwd=folder, env=env, capture_output=True, text=True, timeout=900)
                (folder / 'build.log').write_text(built.stdout + built.stderr, encoding='utf-8')
                if built.returncode:
                    raise RuntimeError(name + ': compile failed\n' + built.stdout + built.stderr[-4000:])
                objects.append(obj)
            command = [args.cc, *[str(o) for o in objects]] + (['/Fe' + str(exe)] if windows else ['-o', str(exe)])
            linked = subprocess.run(command, cwd=folder, env=env, capture_output=True, text=True, timeout=900)
            if linked.returncode:
                raise RuntimeError(name + ': link failed\n' + linked.stdout + linked.stderr[-4000:])
            runs = {}
            for mode in (('off', 'on') if present else ('off',)):
                run_env = {k: v for k, v in (env if env is not None else os.environ).items()
                           if not k.startswith(('RSX_', 'VP_', 'VTX_', 'IDX'))}
                if mode == 'on':
                    run_env['RSX_VP_RAW'] = '1'
                run = subprocess.run([str(exe)], capture_output=True, text=True, timeout=600, env=run_env)
                runs[mode] = run
                (folder / (mode + '.log')).write_text(run.stdout + run.stderr, encoding='utf-8')
            if reject:
                if runs['on'].returncode == 0 or 'FAIL RSX_VP_RAW' not in runs['on'].stderr:
                    raise RuntimeError(name + ' did not expose the defect: ' + runs['on'].stdout[-2000:] + runs['on'].stderr[-2000:])
                if runs['off'].returncode or PASS not in runs['off'].stdout or digest_lines(runs['off'].stdout) != reference_off:
                    raise RuntimeError(name + ' changed the switch-off output: ' + runs['off'].stdout[-2000:] + runs['off'].stderr[-2000:])
                note = 'expected rejection: ' + runs['on'].stderr.strip().splitlines()[-1]
            else:
                for run in runs.values():
                    if run.returncode or PASS not in run.stdout:
                        raise RuntimeError(name + ': ' + run.stdout[-2000:] + run.stderr[-2000:])
                digests = {mode: digest_lines(run.stdout) for mode, run in runs.items()}
                if 'on' in digests and digests['on'] != digests['off']:
                    raise RuntimeError(name + ': the switch-on output of today differs from the switch-off output')
                if reference_off is None:
                    reference_off = digests['off']
                elif digests['off'] != reference_off:
                    raise RuntimeError(name + ': the switch-off output differs from the current output')
                summary = [l for l in runs['off'].stdout.splitlines() if l.startswith('SUMMARY')][0]
                note = 'off: ' + summary[len('SUMMARY '):]
                if 'on' in runs:
                    summary = [l for l in runs['on'].stdout.splitlines() if l.startswith('SUMMARY')][0]
                    note += '; on: ' + summary[len('SUMMARY '):]
                    if 'admitted=0 ' in summary or 'refused=0 ' in summary:
                        raise RuntimeError('the switch-on run must hold admitted and refused draws: ' + summary)
            print(f'{name}: {note}')
            results.append(dict(case=name, mutant=reject, note=note))
    hashes = {str(path.relative_to(ROOT).as_posix()): hashlib.sha256(path.read_bytes()).hexdigest()
              for path in (BACKEND, FETCH, TEMPLATE, Path(__file__).resolve())}
    (evidence / 'result.json').write_text(json.dumps(dict(
        claim='RSX_VP_RAW stage D0 on authored guest memory: raw region, index list and descriptors equal an '
              'independent decode; refused draws and the switch off keep the output of today; no game or frame-time claim',
        compiler=args.cc, cases=results, sha256=hashes, baseline=args.baseline), indent=1), encoding='utf-8')
    print(PASS + ': ' + str(len(results) - 1 - (1 if args.baseline else 0)) + ' mutants rejected, ' + str(evidence))


if __name__ == '__main__':
    main()
