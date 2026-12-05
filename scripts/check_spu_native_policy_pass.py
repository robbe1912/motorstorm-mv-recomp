#!/usr/bin/env python3
"""Game-free checks for the native policy pass (SPU_NATIVE_POLICY_PASS).

Builds the actual SPU runtime (module loader, interpreter, drain, owned gate,
channels) with an authored fixture: a policy image that the real module loader
copies to LS 0xA00. The fixture proves that the gate admits the lifted policy
text outside the kernel-home window only with the switch on and a matching
text identity, that a failed identity keeps the interpreter, and that the home
window and the code above the image keep their rules after the pass. Source
mutants of each rule must each fail. No game data is read and no speed is
claimed."""
import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
SDK = ROOT / 'vendor/ps3recomp'
SPU = SDK / 'runtime/spu'
FIXTURE = ROOT / 'scripts/fixtures/spu_native_policy_pass.c'
HANDOFF = ROOT / 'scripts/fixtures/spu_interpreter_handoff.c'
NAMES = ['spu_channels.c', 'spu_drain.c', 'spu_lockstep.c', 'spu_coherency.c', 'spu_workload.c', 'spurs_policy.c',
         'spurs_job.c', 'spu_tsp_weak.c', 'spu_vm_pagemap.c', 'spurs_policy_blob_weak.c', 'spu_interp.c',
         'spu_float_simd.c', 'spu_task_lifecycle.c']
EXTRA = ['runtime/platform/win32_compat.c', 'runtime/memory/guest_read_sync.c', 'runtime/diag/spu_execution_observer.c',
         'runtime/diag/loadtime_trace.c', 'runtime/platform/thread_name.c', 'runtime/syscalls/spu_ea_alias.c']
WINDOW_END = 0x240C
RUN = re.compile(r'RUN wid=(\d+) acc=(\d+) data=([0-9A-F]{8}) pass_end=([0-9A-F]{5}) win1500=(\d+) win2400=(\d+)')
# mode -> (SPU_NATIVE_OWNED_JOBS, SPU_NATIVE_POLICY_PASS, SPU_PM_INTERP or None), runs, guest result,
# compiled calls (win1500, win2400) after each run, admitted window end after each run.
ALL_OFF = dict(counts=[(0, 0)] * 5, end=[0] * 5)
MODES = {
    'reference': ((None, None, '1'), 1, 113, dict(counts=[(0, 0)], end=[0])),
    'off': (('1', None, None), 5, 113, ALL_OFF),
    'pass': (('1', '1', None), 5, 113, dict(counts=[(1, 1)] * 3 + [(0, 0)] * 2, end=[WINDOW_END] * 3 + [0, 0])),
    'mismatch': (('1', '1', None), 5, 113, ALL_OFF),
    'patched': (('1', '1', None), 5, 113, ALL_OFF),
    'labels': (('1', '1', None), 5, 113, ALL_OFF),
    # The window code calls 0xB00 with brasl (absolute) or brsl (relative). The load refuses the pass, and the
    # interpreter runs the program: 7 + 1 (0xB00 returns through $r0 to 0xA08, so 2 is skipped) + 3 + 1 + 100.
    'home-call': (('1', '1', None), 5, 112, ALL_OFF),
    'home-call-rel': (('1', '1', None), 5, 112, ALL_OFF),
}
# The three lookup sites of the label retry run under their own dispatch cache mode.
CACHE_MODES = {'pass': [None, '0', 'shadow']}
POLICY, HEADER, CHANNELS = 'spurs_policy.c', 'spu_native_owned.h', 'spu_channels.c'
CALL = '        pm_policy_pass_load(ctx, pm_size, entry);\n    }\n'
LOAD = '    if (!spu_owned_policy_pass()) return;\n'
IDENTITY = '    const int known = spu_workload_find_img(key, &image) != NULL && image == ctx->image_id;\n'
ADMIT = 'ctx->pm_pass_end = known && ls_labels && !home_transfer ? ctx->img_ls_base + pm_size : 0;'
RANGE = ('    return ctx->pm_pass_end != 0 && pc >= ctx->img_ls_base + SPU_PM_POLICY_PASS_HOME &&\n'
         '           pc < ctx->pm_pass_end;\n')
# Each mutant is a list of alternatives. Each alternative is a list of (file, production text, mutant
# text), and every alternative must make at least one run fail.
MUTANTS = {
    'switch-ignored': [[(POLICY, LOAD, '')]],
    'identity-missing': [[(POLICY, IDENTITY, '    const int known = spu_owned_policy_pass(); (void)key; (void)image;\n')]],
    'identity-outside-load': [[(POLICY, CALL, '    }\n    pm_policy_pass_load(ctx, pm_size, entry);\n')],
                              [(POLICY, '    if (first)\n        memcpy(ctx->ls + 0xA00, pm_host, pm_size);\n',
                                '    if (first) {\n        pm_policy_pass_load(ctx, pm_size, entry);\n'
                                '        memcpy(ctx->ls + 0xA00, pm_host, pm_size); }\n'),
                               (POLICY, CALL, '    }\n')],
                              [(POLICY, '        unsigned patched = 0;\n',
                                '        pm_policy_pass_load(ctx, pm_size, entry);\n        unsigned patched = 0;\n'),
                               (POLICY, CALL, '    }\n')]],
    'scope-not-restored': [[(HEADER, RANGE, RANGE.replace('pc < ctx->pm_pass_end;', 'pc < SPU_LS_SIZE;'))]],
    'home-window-rule-changed': [[(HEADER, RANGE, RANGE.replace(' + SPU_PM_POLICY_PASS_HOME', ''))],
                                 [(POLICY, ADMIT, ADMIT.replace(' && !home_transfer', ''))],
                                 [(POLICY, 'const uint32_t op = (w >> 23) & 0x1FFu;', 'const uint32_t op = w >> 24;')],
                                 [(POLICY, 'int32_t target = (int32_t)(i < 0x8000u ? i : i - 0x10000u) * 4;',
                                   'int32_t target = (int32_t)i * 4;')]],
    'lift-labels-unchecked': [[(POLICY, ADMIT, ADMIT.replace(' && ls_labels', ''))]],
    'collision-retry-enabled': [[(CHANNELS, 'if (!fn && ctx && ctx->policy_mode && ctx->img_ls_base && !ctx->pm_pass_end &&',
                                  'if (!fn && ctx && ctx->policy_mode && ctx->img_ls_base &&')],
                                [(CHANNELS, 'if (!fn && ctx->policy_mode && ctx->img_ls_base && !ctx->pm_pass_end &&',
                                  'if (!fn && ctx->policy_mode && ctx->img_ls_base &&')],
                                [(CHANNELS, 'if (!flat && ctx->policy_mode && ctx->img_ls_base && !ctx->pm_pass_end &&',
                                  'if (!flat && ctx->policy_mode && ctx->img_ls_base &&')]],
}


def stage(name, mutations):
    """A copy of the SPU runtime with one alternative applied. The production build uses the tree."""
    if name is None:
        return SPU
    base = OUT / ('tree-' + name)
    shutil.copytree(SPU, base)
    texts = {}
    for file, old, new in mutations:
        path = base / file
        text = texts.get(file) or path.read_bytes().decode().replace('\r\n', '\n')
        assert text.count(old) == 1, (name, file, old, text.count(old))
        texts[file] = text.replace(old, new)
    for file, text in texts.items():
        (base / file).write_bytes(text.encode())
    return base


def build(source, label, mutations=()):
    target = OUT / label
    target.mkdir()
    shutil.copy(HANDOFF, target / HANDOFF.name)
    sources = [FIXTURE, ROOT / 'scripts/fixtures/ppu_fm_window_off.c', *[source / n for n in NAMES],
               *[SDK / p for p in EXTRA]]
    if os.name == 'nt':
        from project import build_environment
        env = build_environment()
        compiler = env.get('MV_CLANG') or shutil.which('clang-cl')
        if not compiler:
            raise SystemExit('clang-cl plus the Visual Studio developer environment is required')
    else:
        env = os.environ.copy()
        compiler = env.get('CC') or shutil.which('cc')
    clang = 'clang' in subprocess.run([compiler, '--version'], capture_output=True, text=True, timeout=10).stdout.lower()
    if clang:
        sources.append(source / 'spu_dispatch_mt.c')
    includes = [target, SDK / 'include', source, SDK / 'runtime/platform']
    binary = target / ('test.exe' if os.name == 'nt' else 'test')
    if os.name == 'nt':
        command = [compiler, '/nologo', '/TC', '/std:c17', '/O1', '/UNDEBUG', '/MDd', '/D_CRT_SECURE_NO_WARNINGS',
                   *['/I' + str(p) for p in includes], *map(str, sources), '/Fo' + str(target) + os.sep,
                   '/Fe' + str(binary), '/link', 'Synchronization.lib']
    else:
        command = [compiler, '-std=gnu17', '-D_GNU_SOURCE', '-O1', '-UNDEBUG', *['-I' + str(p) for p in includes],
                   *map(str, sources), '-pthread', '-lm', '-o', str(binary)]
    result = subprocess.run(command, capture_output=True, text=True, timeout=300, env=env)
    (target / 'build.log').write_text(result.stdout + result.stderr, encoding='utf-8')
    entry = dict(label=label, returncode=result.returncode, mutations=[list(m) for m in mutations],
                 sources={str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sources
                          if p.is_relative_to(ROOT)})
    if result.returncode:
        print('\n'.join([x for x in (result.stdout + result.stderr).splitlines() if 'error' in x.lower()][-12:]))
    return binary, entry


def environment():
    return {k: v for k, v in os.environ.items() if not k.startswith(('SPU_', 'SPURS_', 'YDKJ_', 'LBP_', 'GH3_'))}


def run(binary, mode, cache=None):
    owned, switch, interp = MODES[mode][0]
    env = environment()
    env['SPU_INTERP_UNLIFTED'] = '1'
    if owned is not None:
        env['SPU_NATIVE_OWNED_JOBS'] = owned
    if switch is not None:
        env['SPU_NATIVE_POLICY_PASS'] = switch
    if interp is not None:
        env['SPU_PM_INTERP'] = interp
    if cache is not None:
        env['SPU_DISPATCH_CACHE'] = cache
    r = subprocess.run([str(binary), mode], cwd=binary.parent, env=env, capture_output=True, text=True, timeout=30)
    runs = [dict(wid=int(m[0]), acc=int(m[1]), data=m[2], end=int(m[3], 16), counts=(int(m[4]), int(m[5])))
            for m in RUN.findall(r.stdout)]
    return dict(mode=mode, cache=cache, returncode=r.returncode, runs=runs,
                stdout=r.stdout.strip()[-600:], stderr=r.stderr.strip()[-1500:])


def verdict(result):
    """The empty list when one run keeps every rule of its mode."""
    _, runs, acc, want = MODES[result['mode']]
    why = []
    if result['returncode'] != 0:
        why.append('exit %d' % result['returncode'])
    if 'FORBIDDEN' in result['stderr']:
        why.append(next(x for x in result['stderr'].splitlines() if 'FORBIDDEN' in x))
    if '[spu-flat] shadow mismatch' in result['stderr']:
        why.append('flat lookup disagrees with the registry')
    if len(result['runs']) != runs:
        why.append('runs %d expected %d' % (len(result['runs']), runs))
    if [x['counts'] for x in result['runs']] != want['counts']:
        why.append('compiled calls %s expected %s' % ([x['counts'] for x in result['runs']], want['counts']))
    if [x['end'] for x in result['runs']] != want['end']:
        why.append('admitted end %s expected %s' % (['%05X' % x['end'] for x in result['runs']],
                                                   ['%05X' % e for e in want['end']]))
    if any(x['acc'] != acc or x['data'] != '%08X' % acc for x in result['runs']):
        why.append('guest result %s expected %d' % ([(x['acc'], x['data']) for x in result['runs']], acc))
    return why


def runs_of(binary):
    """Every run of the production rules: each mode, and the pass under each dispatch cache mode."""
    for mode in MODES:
        for cache in CACHE_MODES.get(mode, [None]):
            yield run(binary, mode, cache)


def switch_runs(binary):
    """The switch is off when it is not set, and it takes only 0 or 1."""
    ok = True
    for value, expected in [(None, '0'), ('0', '0'), ('1', '1'), ('2', None)]:
        env = environment()
        if value is not None:
            env['SPU_NATIVE_POLICY_PASS'] = value
        r = subprocess.run([str(binary), 'env'], cwd=binary.parent, env=env, capture_output=True, text=True,
                           timeout=30)
        if expected is None:
            good = r.returncode != 0 and 'invalid SPU_NATIVE_POLICY_PASS: expected 0 or 1' in r.stderr
        else:
            good = r.returncode == 0 and r.stdout.strip() == expected
        ok &= good
        print('%s SPU_NATIVE_POLICY_PASS=%s%s' % ('PASS' if good else 'FAIL', value,
                                                 '' if good else ': exit %d stdout %r stderr %r' % (
                                                     r.returncode, r.stdout.strip()[-100:], r.stderr.strip()[-300:])))
    return ok


def main():
    global OUT
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--output', type=Path, help='Directory for the builds and result.json')
    parser.add_argument('--mutants', action='store_true', help='Also build and run each source mutant')
    args = parser.parse_args()
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ')
    OUT = (args.output or ROOT / 'temp/checks' / ('spu-native-policy-pass-' + stamp)).resolve()
    OUT.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(SDK / 'tools'))
    records, ok = [], True
    binary, entry = build(stage(None, None), 'production')
    records.append(entry)
    if entry['returncode']:
        print('FAIL production build')
        return 1
    for result in runs_of(binary):
        why = verdict(result)
        ok &= not why
        records.append(dict(production=True, **result))
        print('%s %s cache=%s%s' % ('PASS' if not why else 'FAIL', result['mode'], result['cache'],
                                   '' if not why else ': ' + '; '.join(why)))
    ok &= switch_runs(binary)
    if args.mutants:
        print('Mutants: %d' % len(MUTANTS))
        for name, alternatives in MUTANTS.items():
            killed, unbuilt = [], []
            for index, mutations in enumerate(alternatives):
                label = 'mutant-%s-%d' % (name, index)
                try:
                    binary, entry = build(stage('%s-%d' % (name, index), mutations), label, mutations)
                except AssertionError as error:
                    entry = dict(label=label, returncode=1, mutations=[list(m) for m in mutations], error=str(error))
                records.append(entry)
                if entry['returncode']:
                    print('FAIL %s: the mutant does not build (exit %d) %s' % (
                        label, entry['returncode'], entry.get('error', '')))
                    unbuilt.append(label)
                    continue
                for result in runs_of(binary):
                    why = verdict(result)
                    records.append(dict(mutant=name, **result))
                    if why:
                        killed.append('%s %s cache=%s: %s' % (label, result['mode'], result['cache'], '; '.join(why)))
                        break
            good = len(killed) == len(alternatives) and not unbuilt
            ok &= good
            print('mutant %s: %s' % (name, 'rejected by %s' % ' | '.join(killed) if good else
                                    'NOT REJECTED (%d of %d alternatives rejected, %d do not build)' % (
                                        len(killed), len(alternatives), len(unbuilt))))
    (OUT / 'result.json').write_text(json.dumps(dict(ok=ok, records=records), indent=1), encoding='utf-8')
    print('Result: %s' % OUT)
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
