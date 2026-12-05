#!/usr/bin/env python3
"""Game-free checks for the kernel-home pass of the policy image (SPU_PM_HOME_PASS).

Builds the actual SPU runtime (module loader, interrupt take, interpreter,
drain, owned gate, channels) with an authored fixture: a policy image that
the real module loader copies to LS 0xA00. Its interrupt glue at 0xA2C has
a lifted entry and an interrupt vector at LS 0 targets it. The fixture
proves that the module entry and the interrupt glue run as lifted code only
with the switch on, the policy pass admitted, a lifted entry at the glue
and a hash of the window bytes that matches at each admission; that a guest
write into the window returns the glue to the interpreter; that a job
context never gets the admission; and that the interrupt state stops the
lifted code in every other case. Source mutants of each rule must each
fail. No game data is read and no speed is claimed."""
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
FIXTURE = ROOT / 'scripts/fixtures/spu_pm_home_pass.c'
HANDOFF = ROOT / 'scripts/fixtures/spu_interpreter_handoff.c'
NAMES = ['spu_channels.c', 'spu_drain.c', 'spu_lockstep.c', 'spu_coherency.c', 'spu_workload.c', 'spurs_policy.c',
         'spurs_job.c', 'spu_tsp_weak.c', 'spu_vm_pagemap.c', 'spurs_policy_blob_weak.c', 'spu_interp.c',
         'spu_float_simd.c', 'spu_task_lifecycle.c']
EXTRA = ['runtime/platform/win32_compat.c', 'runtime/memory/guest_read_sync.c', 'runtime/diag/spu_execution_observer.c',
         'runtime/diag/loadtime_trace.c', 'runtime/platform/thread_name.c', 'runtime/syscalls/spu_ea_alias.c']
OUT = None
RUN = re.compile(r'RUN raised=(\d+) count=(\d+) flag=([0-9A-F]{8}) hook=([0-9A-F]{8}) pass_end=([0-9A-F]{5}) '
                 r'home=(\d) armed=(\d+) a00=(\d+) a2c=(\d+) a40=(\d+) a60=(\d+) w1400=(\d+) w1440=(\d+) '
                 r'w1500=(\d+) gate=(-?\d+),(-?\d+),(-?\d+),(-?\d+)')
FIELDS = 'raised count flag hook pass_end home armed a00 a2c a40 a60 w1400 w1440 w1500 g1 g2 g3 g4'.split()
HEX = {'flag': '%08X', 'hook': '%08X', 'pass_end': '%05X'}
SERVED, STUB = 0xFFFFFFFF, 0x5A5A                 # the handler kept $r9; the stub stored its constant
NO_OWNER, IRQ_FRAME, WINDOW, PASS_END = 12, 5, 0x1630, 0x1630   # stop codes; admitted ends
OFF = (NO_OWNER, IRQ_FRAME, IRQ_FRAME, IRQ_FRAME)  # gate: job, glue in interrupt, above span, lifted handler
HOME = (NO_OWNER, 0, NO_OWNER, 0)
# mode -> (SPU_NATIVE_OWNED_JOBS, SPU_NATIVE_POLICY_PASS, SPU_PM_HOME_PASS, SPU_PM_INTERP or None),
# expected row per run, expected text of the load line. One row holds: interrupts raised, handler calls,
# the register test, the stub marker, the policy window end, the home hash, re-armed interrupts, the
# compiled calls (entry, glue, 0xA40 stub call, iret, main 0x1400, main 0x1440, handler) and the gate.
INTERPRETED = (6, 6, SERVED, STUB, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0) + OFF
MAIN_LIFTED = (6, 6, SERVED, STUB, PASS_END, 0, 0, 0, 0, 0, 0, 6, 6, 0) + OFF
GLUE_LIFTED = (6, 6, SERVED, STUB, PASS_END, 1, 0, 1, 6, 6, 6, 6, 6, 6) + HOME
MODES = {
    'reference': ((None, None, None, '1'), [INTERPRETED] * 2, None),
    # The loader writes no [pm-home] line when the switch is off or when the policy pass is refused.
    'off': (('1', '1', None, None), [MAIN_LIFTED] * 2, None),
    'home': (('1', '1', '1', None), [GLUE_LIFTED] * 2, 'entry=ls: native home pass on'),
    # The handler re-arms the event after each odd call: the next interrupt is taken at the lifted iret.
    'rearm': (('1', '1', '1', None),
              [(6, 12, SERVED, STUB, PASS_END, 1, 6, 1, 12, 12, 12, 6, 6, 12) + HOME] * 2,
              'entry=ls: native home pass on'),
    # The guest writes one glue word after the first interrupt: the bytes no longer hash to the stored value.
    'corrupt': (('1', '1', '1', None), [(6, 6, SERVED, STUB, PASS_END, 1, 0, 1, 1, 1, 1, 6, 6, 6,
                                         NO_OWNER, NO_OWNER, NO_OWNER, 0)], 'entry=ls: native home pass on'),
    # The registry holds another key: the policy pass is refused and the home pass gets no hash.
    'mismatch': (('1', '1', '1', None), [INTERPRETED] * 2, None),
    # No lifted function at the glue: the home pass gets no hash and the glue stays interpreted.
    'no-entry': (('1', '1', '1', None), [MAIN_LIFTED] * 2, 'entry=none: native home pass off'),
}
# The glue entry lookup of the load and the lookups of the dispatch run under their own dispatch cache mode.
CACHE_MODES = {'home': [None, '0', 'shadow'], 'off': ['shadow']}
POLICY, HEADER, DRAIN = 'spurs_policy.c', 'spu_native_owned.h', 'spu_drain.c'
LOAD = '    if (ctx->pm_pass_end && spu_owned_pm_home_pass()) {\n'
SET_HASH = '        if (glue_entry) ctx->pm_home_hash = spu_pm_home_hash(ctx->ls + ctx->img_ls_base);\n'
JOB_RULE = '    return ctx->policy_mode && ctx->pm_home_hash != 0;\n'
SPAN_RULE = '           pc < ctx->img_ls_base + SPU_PM_HOME_PASS_SPAN &&\n'
HASH_RULE = '           spu_pm_home_hash(ctx->ls + ctx->img_ls_base) == ctx->pm_home_hash;\n'
RUN_IRQ = '        ((ctx->irq_frame || ctx->irq_saved) && !spu_pm_home_pass(ctx)) ||\n'
STOP_IRQ = ('    if (ctx->irq_frame && !spu_pm_home_pass(ctx)) return SPU_STOP_IRQ_FRAME;\n'
            '    if (ctx->irq_saved && !spu_pm_home_pass(ctx)) return SPU_STOP_IRQ_SAVED;\n')
TAKE_GUARD = '    if (spu_pm_home_pass(ctx) && ctx->irq_saved && ctx->int_enable) spu_irq_regs_maybe_restore(ctx);\n'
# Each mutant is a list of alternatives. Each alternative is a list of (file, production text, mutant
# text), and every alternative must make at least one run fail.
MUTANTS = {
    'switch-ignored': [[(POLICY, LOAD, '    if (ctx->pm_pass_end) {\n')]],
    'hash-not-checked': [[(HEADER, HASH_RULE, '           1;\n')]],
    'irq-refusal-dropped-without-switch': [[(HEADER, RUN_IRQ, '')], [(HEADER, STOP_IRQ, '')]],
    'home-admitted-for-job-context': [[(HEADER, JOB_RULE, '    return ctx->pm_home_hash != 0;\n')]],
    'take-guard-removed': [[(DRAIN, TAKE_GUARD, '')]],
    'pass-refused-home-set': [[(POLICY, LOAD, '    if (spu_owned_pm_home_pass()) {\n')]],
    'glue-entry-unchecked': [[(POLICY, SET_HASH,
                               '        ctx->pm_home_hash = spu_pm_home_hash(ctx->ls + ctx->img_ls_base);\n')]],
    'span-widened': [[(HEADER, SPAN_RULE, '           pc < ctx->img_ls_base + SPU_PM_POLICY_PASS_HOME &&\n')]],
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
    owned, policy, home, interp = MODES[mode][0]
    env = environment()
    if mode == 'reference':
        env['SPU_INTERP_UNLIFTED'] = '1'       # the interpreter does not rejoin the lifted text
    if owned is not None:
        env['SPU_NATIVE_OWNED_JOBS'] = owned
    if policy is not None:
        env['SPU_NATIVE_POLICY_PASS'] = policy
    if home is not None:
        env['SPU_PM_HOME_PASS'] = home
    if interp is not None:
        env['SPU_PM_INTERP'] = interp
    if cache is not None:
        env['SPU_DISPATCH_CACHE'] = cache
    try:
        r = subprocess.run([str(binary), mode], cwd=binary.parent, env=env, capture_output=True, text=True,
                           timeout=60)
        code, out, err = r.returncode, r.stdout, r.stderr
    except subprocess.TimeoutExpired as error:
        code, out, err = -9, error.stdout or b'', error.stderr or b''
        if isinstance(out, bytes):
            out, err = out.decode(errors='replace'), err.decode(errors='replace')
        err += '\nTIMEOUT after 60 s'
    rows = [tuple(int(x, 16) if name in HEX else int(x) for name, x in zip(FIELDS, m)) for m in RUN.findall(out)]
    # The interrupt trace fills stderr: the verdict reads the full log, the record keeps its end.
    return dict(mode=mode, cache=cache, returncode=code, runs=rows, stdout=out.strip()[-600:], log=err,
                stderr=err.strip()[-600:])


def show(row):
    return ' '.join('%s=%s' % (name, (HEX.get(name, '%d') % value)) for name, value in zip(FIELDS, row))


def verdict(result):
    """The empty list when every run of the mode keeps each rule."""
    want, line = MODES[result['mode']][1:]
    why = []
    if result['returncode'] != 0:
        why.append('exit %d' % result['returncode'])
    if 'TIMEOUT' in result['log']:
        why.append('the run did not end')
    if '[spu-flat] shadow mismatch' in result['log']:
        why.append('flat lookup disagrees with the registry')
    logged = [x[x.index('entry='):] for x in result['log'].splitlines() if x.startswith('[pm-home]')][-1:]
    if logged != ([line] if line else []):
        why.append('load line %r expected %r' % (logged, line))
    if result['runs'] != want:
        why.append('rows [%s] expected [%s]' % (' | '.join(map(show, result['runs'])), ' | '.join(map(show, want))))
    return why


def runs_of(binary):
    """Every run of the production rules: each mode, and the lifted glue and the lifted text under each
    dispatch cache mode."""
    for mode in MODES:
        for cache in CACHE_MODES.get(mode, [None]):
            yield run(binary, mode, cache)


def switch_runs(binary):
    """The switch is off when it is not set, and it takes only 0 or 1."""
    ok = True
    for value, expected in [(None, '0'), ('0', '0'), ('1', '1'), ('2', None)]:
        env = environment()
        if value is not None:
            env['SPU_PM_HOME_PASS'] = value
        try:
            r = subprocess.run([str(binary), 'env'], cwd=binary.parent, env=env, capture_output=True, text=True,
                               timeout=30)
            code, out, err = r.returncode, r.stdout.strip(), r.stderr.strip()
        except subprocess.TimeoutExpired:
            code, out, err = -9, '', ''
        if expected is None:
            good = code != 0 and 'invalid SPU_PM_HOME_PASS: expected 0 or 1' in err
        else:
            good = code == 0 and out == expected
        ok &= good
        print('%s SPU_PM_HOME_PASS=%s%s' % ('PASS' if good else 'FAIL', value,
                                           '' if good else ': exit %d stdout %r stderr %r' % (code, out[-100:], err[-300:])))
    return ok


def main():
    global OUT
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--output', type=Path, help='Directory for the builds and result.json')
    parser.add_argument('--mutants', action='store_true', help='Also build and run each source mutant')
    args = parser.parse_args()
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ')
    OUT = (args.output or ROOT / 'temp/checks' / ('spu-pm-home-pass-' + stamp)).resolve()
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
        records.append(dict(production=True, **{k: v for k, v in result.items() if k != 'log'}))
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
                    records.append(dict(mutant=name, **{k: v for k, v in result.items() if k != 'log'}))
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
