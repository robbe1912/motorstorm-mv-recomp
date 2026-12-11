#!/usr/bin/env python3
"""The M49 FF-composite guard of mfc_do_transfer_mode (spu_dma.h) is live (#468).

The alias fixup at the top of mfc_do_transfer_mode keeps the low 32 bits of
the EA. The guard tests the high word that the command wrote (MFC_EAH), saved
before the fixup. fixtures/spu_ff_composite_guard.c runs the production
function: a policy GET of image 200 with EAH 0xFFFFFFFF moves no data, and
the neighbour cases transfer. Each mutant of spu_dma.h must make the fixture
fail; the first is the test on the fixed-up EA that main had before. Exit 1 on
a failure."""
import datetime
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[1]
VENDOR = ROOT / 'vendor/ps3recomp'
SPU = VENDOR / 'runtime/spu'
PLATFORM = VENDOR / 'runtime/platform'
INCLUDE = VENDOR / 'include'
FIXTURE = ROOT / 'scripts/fixtures/spu_ff_composite_guard.c'
SAVE = '    const uint32_t ea_hi = (uint32_t)(ea >> 32);\n'
FIXUP = '      ea = sysmem_spu_alias_fixup((uint32_t)ea); }\n'
TEST = 'ea_hi == 0xFFFFFFFFu && mfc_is_get(cmd), 0)) {'

# Each changes spu_dma.h; the fixture must fail on every one.
MUTANTS = [
    ('test-after-fixup', lambda h: h.replace(TEST, '(ea >> 32) == 0xFFFFFFFFull && mfc_is_get(cmd), 0)) {')),
    ('save-after-fixup', lambda h: h.replace(SAVE, '').replace(FIXUP, FIXUP + SAVE)),
    ('image-dropped', lambda h: h.replace('spu->policy_mode && spu->image_id == 200 &&\n                         ea_hi',
                                          'spu->policy_mode &&\n                         ea_hi')),
    ('get-dropped', lambda h: h.replace(TEST, 'ea_hi == 0xFFFFFFFFu, 0)) {')),
    ('list-aborted', lambda h: h.replace('ea_hi, (uint32_t)ea, size);\n        return 0;',
                                       'ea_hi, (uint32_t)ea, size);\n        return 1;')),
]


def read(path):
    return path.read_text(encoding='utf-8').replace('\r\n', '\n')


def run(args, env=None, timeout=180):
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=timeout, env=env)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(args, 124, '', 'FAIL timeout after %d s\n' % timeout)


def toolchain():
    """clang-cl of the Windows build environment (MV_CLANG when set), else CC or cc."""
    if os.name == 'nt':
        env = os.environ.copy()
        if not env.get('MV_CLANG'):
            from project import build_environment
            env = build_environment()
        return env, env['MV_CLANG'], True
    env = os.environ.copy()
    cc = shutil.which(env.get('CC', 'cc'))
    if not cc:
        raise SystemExit('A C11 compiler is required')
    return env, cc, False


def command(tool, includes, src, exe):
    cc, windows = tool[1], tool[2]
    if windows:
        return ([cc, '/nologo', '/std:c17', '/TC', '/O2', '/UNDEBUG', '/D_CRT_SECURE_NO_WARNINGS']
                + ['/I' + str(p) for p in includes] + [str(src), '/Fe' + str(exe)])
    return ([cc, '-std=c11', '-D_GNU_SOURCE', '-O2', '-UNDEBUG', '-pthread']
            + ['-I' + str(p) for p in includes]
            + [str(src), str(PLATFORM / 'win32_compat.c'), '-o', str(exe)])


def source_checks(header):
    fn = header[header.index('static inline int mfc_do_transfer_mode('):]
    fn = fn[:fn.index('\nstatic inline int mfc_do_transfer(')]
    if fn.count(SAVE) != 1 or fn.count(FIXUP) != 1 or fn.count(TEST) != 1:
        raise SystemExit('FAIL source: mfc_do_transfer_mode must save the high word once, fix up once '
                         'and test the saved high word once')
    if not fn.index(SAVE) < fn.index(FIXUP) < fn.index(TEST):
        raise SystemExit('FAIL source: the high word must be saved before the alias fixup')
    if '(ea >> 32)' in fn[fn.index(FIXUP):]:
        raise SystemExit('FAIL source: a test of (ea >> 32) after the alias fixup is always 0')


def first_errors(text):
    lines = [l for l in text.splitlines() if l.strip()]
    hits = [l for l in lines if 'error' in l or 'undefined' in l or 'referenced' in l]
    return '\n'.join(l[:300] for l in (hits[:8] if len(hits) > 1 else lines[-10:]))


def build_run(out, name, header, tool):
    """Build and run one variant; its spu_dma.h comes first on the include path.
    The state is 'pass', 'fail' (a case failed) or 'build'."""
    d = out / name
    d.mkdir()
    (d / 'spu_dma.h').write_text(header, encoding='utf-8')
    src, exe = d / 'check.c', d / ('check.exe' if os.name == 'nt' else 'check')
    shutil.copyfile(FIXTURE, src)
    build = run(command(tool, (d, INCLUDE, SPU, PLATFORM), src, exe), env=tool[0])
    (d / 'build.log').write_text(build.stdout + build.stderr, encoding='utf-8')
    if build.returncode:
        return 'build', 'build failed: ' + first_errors(build.stderr + build.stdout)
    clean = {k: v for k, v in tool[0].items() if not k.startswith('SPU_')}
    result = run([str(exe)], env=clean, timeout=60)
    (d / 'check.log').write_text(result.stdout + result.stderr, encoding='utf-8')
    fails = [l for l in result.stderr.splitlines() if l.startswith('FAIL')]
    if result.returncode:
        fails.append('exit ' + str(result.returncode))
    return ('pass' if not fails else 'fail'), '; '.join(fails) or result.stdout[-300:]


def main():
    tool = toolchain()
    header = read(SPU / 'spu_dma.h')
    source_checks(header)
    print('PASS source: the high word is saved before the alias fixup and the guard tests it')
    out = ROOT / 'temp/checks' / ('spu-ff-composite-' + datetime.datetime.now(
        datetime.timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ'))
    out.mkdir(parents=True)
    rows = []
    state, text = build_run(out, 'current', header, tool)
    ok = state == 'pass'
    print(state.upper() + ' current: ' + text[:700])
    rows.append(dict(variant='current', state=state, reason=text[:600]))
    for name, mutate in MUTANTS:
        changed = mutate(header)
        if changed == header:
            print(f'FAIL mutant {name}: anchor not found')
            rows.append(dict(variant=name, state='anchor', reason='not found'))
            ok = False
            continue
        state, text = build_run(out, name, changed, tool)
        caught = state == 'fail'
        print(f"{'mutant' if caught else 'FAIL mutant'} {name} {'caught' if caught else state}: {text[:300]}")
        rows.append(dict(variant=name, state=state, reason=text[:600]))
        ok = ok and caught
    (out / 'result.json').write_text(json.dumps(dict(game_inputs=False, results=rows,
        sha256={str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in
                (FIXTURE, SPU / 'spu_dma.h')}), indent=2))
    print('Evidence:', out)
    if not ok:
        raise SystemExit(1)
    print('PASS: FF-composite guard and', len(MUTANTS), 'mutants rejected')


if __name__ == '__main__':
    main()
