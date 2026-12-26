"""Check the direct expansion of non-indexed strips and fans (rsx_vplan_expand_strip).

The fixture compares every byte with one fetch per output vertex. Three
broken copies of the header must fail. No game inputs or GPU are used.
"""
import datetime
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
VIDEO = ROOT / 'vendor/ps3recomp/libs/video'
MUTANTS = {
    'strip winding': ('const u32 odd = fan ? 0u : (j & 1u);', 'const u32 odd = 0u;'),
    'fan hub': ('if (!fan) memcpy(window, window + (size_t)n * nslots,', 'memcpy(window, window + (size_t)n * nslots,'),
    'carried vertex': ('memcpy(window + nslots, window + (size_t)(n + 1u) * nslots,', 'memcpy(window + nslots, window + (size_t)n * nslots,'),
}


def build_and_run(out, header, env):
    out.mkdir(parents=True)
    (out / 'rsx_vertex_fetch.h').write_text(header, encoding='utf-8')
    exe = out / ('check.exe' if os.name == 'nt' else 'check')
    # The header under test is the copy in out: its directory is searched first.
    source = out / 'check.c'
    source.write_text((ROOT / 'scripts/fixtures/rsx_strip_expand.c').read_text(encoding='utf-8'), encoding='utf-8')
    include = ROOT / 'vendor/ps3recomp/include'
    fetch = out / 'rsx_vertex_fetch.c'
    fetch.write_text((VIDEO / 'rsx_vertex_fetch.c').read_text(encoding='utf-8'), encoding='utf-8')
    if os.name == 'nt' and not os.environ.get('CC'):
        cmd = [env['MV_CLANG'], '/nologo', '/O2', '/I' + str(include), '/I' + str(VIDEO),
               str(source), str(fetch), '/Fe' + str(exe), '/Fo' + str(out) + os.sep]
    else:
        cmd = [env.get('CC', 'cc'), '-std=c11', '-O2', '-I' + str(include), '-I' + str(VIDEO),
               '-o', str(exe), str(source), str(fetch), '-lm']
    build = subprocess.run(cmd, env=env, capture_output=True, text=True, errors='replace', timeout=120)
    (out / 'build.log').write_text(build.stdout + build.stderr, encoding='utf-8')
    if build.returncode:
        print(build.stdout + build.stderr)
        raise SystemExit('Build failed: ' + str(out))
    run = subprocess.run([str(exe)], capture_output=True, text=True, timeout=60)
    (out / 'run.log').write_text(run.stdout + run.stderr, encoding='utf-8')
    return run


def main():
    env = os.environ.copy()
    if os.name == 'nt' and not env.get('CC'):
        from project import build_environment
        env = build_environment()
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ')
    out = ROOT / 'temp/checks' / ('rsx-strip-expand-' + stamp)
    header = (VIDEO / 'rsx_vertex_fetch.h').read_text(encoding='utf-8')
    run = build_and_run(out / 'production', header, env)
    print(run.stdout.strip())
    failed = run.returncode != 0
    for name, (old, new) in MUTANTS.items():
        assert header.count(old) == 1, 'mutant does not apply: ' + name
        run = build_and_run(out / name.replace(' ', '-'), header.replace(old, new), env)
        caught = run.returncode == 1 and run.stdout.startswith('FAIL')
        print(('caught' if caught else 'NOT CAUGHT') + ': ' + name)
        failed |= not caught
    print('Evidence:', out)
    return int(failed)


if __name__ == '__main__':
    sys.exit(main())
