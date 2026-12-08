"""Compile and run the vendored SPU lock-line coherency and cellSyncMutex check.

Compiles vendor/ps3recomp/runtime/spu/spu_coherency.c and
vendor/ps3recomp/libs/sync/cellSync.c with scripts/fixtures/spu_coherency.c
and verifies standalone compiles (including spu_channels.c syntax) plus eight
targeted source mutants. No game input; no performance claim.
"""
import datetime
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
VENDOR = ROOT / 'vendor/ps3recomp'
COH_SRC = VENDOR / 'runtime/spu/spu_coherency.c'
COH_HDR = VENDOR / 'runtime/spu/spu_coherency.h'
SYNC_SRC = VENDOR / 'libs/sync/cellSync.c'
CHAN_SRC = VENDOR / 'runtime/spu/spu_channels.c'
GUEST_SYNC = VENDOR / 'runtime/memory/guest_read_sync.c'
FIXTURE = ROOT / 'scripts/fixtures/spu_coherency.c'

MUTANTS = (
    ('skip-active-mask-set', 'coh',
     's_coh_active_mask |= (1u << free_slot);',
     '(void)free_slot;', 1, False),
    ('wrong-line-compare', 'coh',
     '    while (m) {\n'
     '        unsigned i = coh_ctz32(m);\n'
     '        m &= m - 1u;\n'
     '        if (s_coh_resv_line[i] != line) continue;\n'
     '        spu_context* c = s_coh_ctxs[i];\n'
     '        if (!c) {\n'
     '            s_coh_active_mask &= ~(1u << i);\n'
     '            continue;\n'
     '        }\n'
     '        if (c->resv_valid',
     '    while (m) {\n'
     '        unsigned i = coh_ctz32(m);\n'
     '        m &= m - 1u;\n'
     '        if (s_coh_resv_line[i] == line) continue;\n'
     '        spu_context* c = s_coh_ctxs[i];\n'
     '        if (!c) {\n'
     '            s_coh_active_mask &= ~(1u << i);\n'
     '            continue;\n'
     '        }\n'
     '        if (c->resv_valid', 1, False),
    ('clear-self-bit-in-except', 'coh',
     'if ((const void*)c == self) continue;',
     'if ((const void*)c == self) { s_coh_active_mask &= ~(1u << i); continue; }', 1, False),
    ('skip-clear-resv', 'coh',
     '        if (s_coh_ctxs[i] == ctx) {\n'
     '            s_coh_active_mask &= ~(1u << i);\n'
     '            return;\n'
     '        }',
     '        if (s_coh_ctxs[i] == ctx) {\n'
     '            return;\n'
     '        }', 1, False),
    ('skip-unregister-mask-clear', 'coh',
     '            s_coh_ctxs[i] = NULL;\n'
     '            s_coh_resv_line[i] = 0;\n'
     '            s_coh_active_mask &= ~(1u << i);\n'
     '            spu_lockline_unlock();',
     '            s_coh_ctxs[i] = NULL;\n'
     '            s_coh_resv_line[i] = 0;\n'
     '            spu_lockline_unlock();', 1, False),
    ('skip-overflow-notify', 'coh',
     'if (s_coh_overflow) coh_notify_overflow(line, NULL);',
     '(void)s_coh_overflow;', 1, False),
    ('skip-lazy-clear', 'coh',
     '            spu_ch_wake(c);\n'
     '        } else if (!c->resv_valid) {\n'
     '            s_coh_active_mask &= ~(1u << i);\n'
     '        }\n'
     '    }\n'
     '    if (s_coh_overflow) coh_notify_overflow(line, NULL);',
     '            spu_ch_wake(c);\n'
     '        } else if (!c->resv_valid) {\n'
     '        }\n'
     '    }\n'
     '    if (s_coh_overflow) coh_notify_overflow(line, NULL);', 1, False),
    ('skip-sync-pause', 'sync',
     '        SYNC_PAUSE();\n'
     '        if (++spins >= 256)',
     '        if (++spins >= 256)', 1, True),
)


def compiler_and_env():
    if os.name == 'nt':
        from project import build_environment
        env = build_environment()
        cc = env.get('MV_CLANG') or shutil.which('clang-cl') or shutil.which('cl')
        if not cc:
            raise SystemExit('clang-cl or cl is required on Windows')
        return cc, env, True
    cc = shutil.which(os.environ.get('CC', 'cc'))
    if not cc:
        raise SystemExit(f"C compiler not found: {os.environ.get('CC', 'cc')}")
    return cc, os.environ.copy(), False


def normalize_lf(text):
    return text.replace('\r\n', '\n')


def apply_mutant(text, old, new, expected_count, name):
    count = text.count(old)
    if count != expected_count:
        raise SystemExit(f'Mutant {name}: expected {expected_count} match(es), found {count}')
    return text.replace(old, new)


def compile_standalone(cc, env, is_msvc, out):
    folder = out / 'standalone'
    folder.mkdir()
    incs = [VENDOR / 'include', VENDOR / 'runtime/spu', VENDOR / 'libs/sync']
    if not is_msvc:
        incs.append(VENDOR / 'runtime/platform')
    results = {}
    for label, src, syntax_only in (
        ('spu_coherency.c', COH_SRC, False),
        ('cellSync.c', SYNC_SRC, False),
        ('spu_channels.c', CHAN_SRC, True),
    ):
        obj = folder / (label.replace('.', '_') + '.obj')
        if is_msvc:
            cmd = [cc, '/nologo', '/TC', '/std:c17', '/O2', '/W3',
                   '/D_CRT_SECURE_NO_WARNINGS']
            for d in incs:
                cmd.append('/I' + str(d))
            if syntax_only:
                cmd += ['/Zs', str(src)]
            else:
                cmd += ['/c', str(src), '/Fo' + str(obj)]
        else:
            cmd = [cc, '-std=gnu17', '-O2', '-D_GNU_SOURCE']
            if not syntax_only:
                cmd += ['-Wall', '-Wextra', '-Werror']
            for d in incs:
                cmd.append('-I' + str(d))
            if syntax_only:
                cmd += ['-fsyntax-only', str(src)]
            else:
                cmd += ['-c', str(src), '-o', str(obj)]
        res = subprocess.run(cmd, cwd=folder, env=env, capture_output=True, text=True, timeout=120)
        (folder / (label + '.log')).write_text(res.stdout + res.stderr, encoding='utf-8')
        results[label] = res.returncode
        if res.returncode != 0:
            raise SystemExit(f'Standalone compile failed for {label}:\n{res.stdout}\n{res.stderr}')
        print(f'compile/{label}: PASS')
    return results


def build_and_run_case(cc, env, is_msvc, out, label, coh_text, sync_text, hook_pause):
    folder = out / label
    spu_dir = folder / 'runtime/spu'
    tests_dir = spu_dir / 'tests'
    ppu_dir = folder / 'runtime/ppu'
    sync_dir = folder / 'libs/sync'
    for d in (tests_dir, ppu_dir, sync_dir):
        d.mkdir(parents=True, exist_ok=True)

    (spu_dir / 'spu_coherency.c').write_text(coh_text, encoding='utf-8', newline='\n')
    (sync_dir / 'cellSync.c').write_text(sync_text, encoding='utf-8', newline='\n')
    ppu_mem = (VENDOR / 'runtime/ppu/ppu_memory.h').resolve().as_posix()
    (ppu_dir / 'ppu_memory.h').write_text(f'#include "{ppu_mem}"\n', encoding='utf-8', newline='\n')
    fixture_copy = tests_dir / 'spu_coherency.c'
    fixture_copy.write_bytes(FIXTURE.read_bytes())

    exe = folder / ('fixture.exe' if is_msvc else 'fixture')
    incs = [VENDOR / 'include', VENDOR / 'runtime/spu', VENDOR / 'libs/sync']
    if is_msvc:
        cmd = [cc, '/nologo', '/TC', '/std:c17', '/O2', '/UNDEBUG',
               '/D_CRT_SECURE_NO_WARNINGS']
        if hook_pause:
            cmd.append('/DSPU_COH_TEST_HOOK_PAUSE')
        for d in incs:
            cmd.append('/I' + str(d))
        cmd += [str(fixture_copy), str(GUEST_SYNC),
                '/Fe' + str(exe), '/Fo' + str(folder) + os.sep]
    else:
        cmd = [cc, '-std=gnu17', '-O2', '-UNDEBUG', '-Wall', '-Wextra', '-Werror', '-pthread']
        if hook_pause:
            cmd.append('-DSPU_COH_TEST_HOOK_PAUSE')
        for d in incs:
            cmd.append('-I' + str(d))
        cmd += [str(fixture_copy), str(GUEST_SYNC), '-o', str(exe)]

    built = subprocess.run(cmd, cwd=folder, env=env, capture_output=True, text=True, timeout=120)
    (folder / 'build.log').write_text(built.stdout + built.stderr, encoding='utf-8')
    if built.returncode != 0:
        raise SystemExit(f'Build failed for {label}:\n{built.stdout}\n{built.stderr}')
    ran = subprocess.run([str(exe)], cwd=folder, capture_output=True, text=True, timeout=60)
    (folder / 'run.log').write_text(ran.stdout + ran.stderr, encoding='utf-8')
    return ran.returncode, ran.stdout, ran.stderr


def main():
    cc, env, is_msvc = compiler_and_env()
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ')
    out = ROOT / 'temp/checks' / ('spu-coherency-' + stamp)
    out.mkdir(parents=True)

    coh_base = normalize_lf(COH_SRC.read_text(encoding='utf-8'))
    sync_base = normalize_lf(SYNC_SRC.read_text(encoding='utf-8'))

    report = {
        'game_inputs': False,
        'compiler': cc,
        'inputs': {
            str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in (COH_HDR, COH_SRC, SYNC_SRC, CHAN_SRC, FIXTURE)
        },
        'standalone': compile_standalone(cc, env, is_msvc, out),
        'production': {},
        'mutants': {},
    }

    ok = True
    for label, hook in (('production', False), ('production-pause-hook', True)):
        rc, stdout, stderr = build_and_run_case(cc, env, is_msvc, out, label, coh_base, sync_base, hook)
        passed = rc == 0 and stdout.strip().splitlines()[-1:] == ['PASS']
        report['production'][label] = {'returncode': rc, 'passed': passed, 'output': (stdout + stderr).strip()}
        print(f'{label}: {"PASS" if passed else "FAIL"} ({stdout.strip().splitlines()[0] if stdout.strip() else ""})')
        ok &= passed

    for name, target, old, new, count, hook in MUTANTS:
        coh_text = coh_base
        sync_text = sync_base
        if target == 'coh':
            coh_text = apply_mutant(coh_base, old, new, count, name)
        else:
            sync_text = apply_mutant(sync_base, old, new, count, name)
        rc, stdout, stderr = build_and_run_case(
            cc, env, is_msvc, out, 'mutant-' + name, coh_text, sync_text, hook
        )
        killed = rc != 0
        first_fail = next((ln for ln in stderr.splitlines() if ln.startswith('FAIL:')), '')
        report['mutants'][name] = {'killed': killed, 'returncode': rc, 'first_fail': first_fail}
        print(f'mutant/{name}: {"KILLED" if killed else "SURVIVED"} (rc={rc}, {first_fail})')
        ok &= killed

    (out / 'result.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print('PASS' if ok else 'FAIL', out)
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
