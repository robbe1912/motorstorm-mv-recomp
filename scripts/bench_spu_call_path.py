#!/usr/bin/env python3
"""Micro-benchmark of one lifted SPU call through the drain path.

Compiles the production spu_drain.c and spu_float_simd.c with units of scripts/fixtures:
- spu_call_path_stubs.c holds stubs for the runtime units that are not linked. The stubs
  hold the state of the measured run: owned jobs on, native services on, no observer, no
  launch option, no stack-reset entry, no lockstep.
- bench_spu_call_path.c holds the timing harness. It holds the SIMD scope around each
  timing loop, as the top-level run of the game holds it.
- bench_spu_call_path_lifted.c holds a lifted-style unit: the call form of a generated
  SPU unit around a small body, without game bytes.

Cases, in ns for one lifted direct call:
- glue:                the call without spu_drain_call (the glue of the caller stands alone);
- fast:                spu_drain_call returns on its fast path;
- slow-job-1:          one hop through the loop of the drain body in a job context;
- slow-owner-1:        one hop in a policy context that a resident owner admits;
- hop-job:             H hops in a job context (no gate call);
- hop-owner:           H hops in a policy context that a resident owner admits (the gate runs);
- hop-pass:            H hops in a policy context that the policy pass admits (the gate runs);
- hop-resolver-job:    H hops to the resolver in a job context;
- hop-resolver-owner:  H hops to the resolver in a policy context that an owner admits.
The hop value of a case is (its time - the time of `fast`) / H. The slow value of a case
is its time - the time of `fast`.

--ref REV measures the runtime sources of a Git revision with the same fixtures.
--level O1 (the default) compiles the runtime at /clang:-O1 /Ob1. That is the level of
the vendor runtime in the game build (CMakeLists.txt, PORT_OPTIMIZE_NATIVE; the
launch.json of the measured run names runtime_optimization ps3recomp_runtime).
--level O2 compiles at /clang:-O2 /Ob2.
--steps builds one variant for each step of the path. A variant removes one step from
the staged copy of spu_drain.c. The difference to the production time is the cost of
the step.

Two builds run in turns, one repetition each, so that a change of the host load acts on
both. Each value is the median of the repetitions. Each difference is the median of the
paired differences of one repetition. The harness also prints the thread cycle time of
each case: it does not change with the clock of the host or with the load of the other
cores.
Each case must end with the hop chain complete and with no stub call beside the resolver
hops of a resolver case.
The numbers are for one build on one host. They are not a frame time of the game.
No game input.
"""
import argparse
import datetime
import json
import math
import os
from pathlib import Path
import shutil
import statistics
import subprocess
import sys
import tarfile

root = Path(__file__).resolve().parents[1]
sdk = root / 'vendor/ps3recomp'
sys.path.insert(0, str(sdk / 'tools'))
if os.name == 'nt':
    from project import build_environment
    os.environ.update(build_environment())

RUNTIME = ['runtime/spu/spu_drain.c', 'runtime/spu/spu_float_simd.c']
TREES = ['vendor/ps3recomp/runtime/spu', 'vendor/ps3recomp/include', 'vendor/ps3recomp/runtime/platform']
STUBS = root / 'scripts/fixtures/spu_call_path_stubs.c'
HARNESS = root / 'scripts/fixtures/bench_spu_call_path.c'
LIFTED = root / 'scripts/fixtures/bench_spu_call_path_lifted.c'
DEFINES = ['PPU_FM3=1', 'PS3_ATOMIC_OBSERVATION=0', 'PS3_EXECUTION_OBSERVATION=0',
           'PS3_SPURS_SCHEDULER_OBSERVATION=0', 'SPU_FLOAT_FAST=1', 'SPU_SIMD=1']
LIFTED_DEFINES = ['SPU_LS_PROBES=0', 'SPU_USE_DISPATCH_MT']
LEVELS = {'O1': ['/clang:-O1', '/Ob1'], 'O2': ['/clang:-O2', '/Ob2']}
CASES = ['glue', 'fast', 'slow-job-1', 'slow-owner-1', 'hop-job', 'hop-owner', 'hop-pass',
         'hop-resolver-job', 'hop-resolver-owner']
REPS, ITERS_FAST, ITERS_HOP, HOPS = 15, 2000000, 10000, 256
DIFF_CASES = [case for case in CASES if case != 'glue']  # the cases through spu_drain_call
DRAIN = 'runtime/spu/spu_drain.c'
GATE_LINE = 'else if (owned && !spu_native_owned_run_ok(ctx,ctx->pc))'
# name: (path below vendor/ps3recomp, list of (text of the production, text of the variant))
STEPS = [
    ('owned-word', [(DRAIN, '            const int owned = spu_native_owned_policy(ctx);',
                     '            const int owned = ctx->policy_mode != 0;')]),
    ('gate', [(DRAIN, GATE_LINE, 'else if (0 && owned && !spu_native_owned_run_ok(ctx,ctx->pc))')]),
    ('hop-hooks', [(DRAIN, '            spu_hop_lockstep(ctx);', '            (void)0;'),
                   (DRAIN, '            spu_hop_launch(ctx, (void*)fn);', '            (void)fn;')]),
    ('depth-guard', [(DRAIN, '    spu_depth_guard(ctx);\n', '    (void)0;\n')]),
    ('simd-scope', [(DRAIN, '    uint64_t saved=spu_sf_simd_enter();\n    spu_drain_call_scoped_body(ctx,return_pc);\n',
                     '    spu_drain_call_scoped_body(ctx,return_pc);\n'),
                    (DRAIN, '    if (!(saved >> 32) || !spu_sf_csr_is_spu((uint32_t)saved))\n        spu_sf_simd_leave(saved);\n', '')]),
    ('interrupt-test', [(DRAIN, '            if (ctx->int_enable && (ctx->event_status & ctx->event_mask)) {', '            if (0) {')]),
    ('clm-probe', [(DRAIN, '{ static int s_clm = -1;\n              if (s_clm < 0) s_clm = getenv("SPU_PM_CLM") ? 1 : 0;\n              if (s_clm && ctx->policy_mode',
                    '{ if (0 && ctx->policy_mode')]),
    ('drain-ret-pc', [(DRAIN, 'ctx->drain_ret_pc = (return_pc & SPU_LS_MASK) ? (return_pc & SPU_LS_MASK) : SPU_LS_SIZE;', '(void)return_pc;')]),
    ('return-test', [(DRAIN, 'if ((g_spu_trampoline_fn == spu_indirect_branch || owned) &&', 'if (0 && (g_spu_trampoline_fn == spu_indirect_branch || owned) &&')]),
]
# The admission cache of scripts/fixtures/spu_owned_cache.h in the gate of the hop loop.
CACHE = [(DRAIN, '#include "spu_native_owned.h"\n',
          '#define SPU_OWNED_CACHE_BENCH\n#include "spu_native_owned.h"\n#include "spu_owned_cache.h"\n'),
         (DRAIN, '} else if (owned && !spu_native_owned_run_ok(ctx,ctx->pc))',
          '} else if (owned && !spu_owned_cached_run_ok(ctx,ctx->pc,spu_owned_cache_of(ctx)))')]
CACHE_DEFINE = ['SPU_OWNED_CACHE_BENCH']
# Layout: a pad function before spu_drain_call moves the drain call and the drain body
# to other addresses. The cost of the loop changes with its address.
PAD_ANCHOR = 'void spu_drain_call(spu_context* ctx, uint32_t return_pc) {'
PAD = '__attribute__((noinline, used)) static void bench_pad(void) { __asm__ volatile(".fill %d, 1, 0x90"); }\n'


def stage(out, ref=None, changes=()):
    """A copy of the runtime sources: of the worktree, or of one Git revision. Each
    change (path below vendor/ps3recomp, text, variant) must occur one time."""
    d = out / 'stage'
    if not ref:
        for tree in TREES:
            shutil.copytree(root / tree, d / tree)
    else:
        archive = out / 'runtime.tar'
        with open(archive, 'wb') as handle:
            result = subprocess.run(['git', 'archive', ref] + TREES, cwd=root, stdout=handle, stderr=subprocess.PIPE)
        if result.returncode:
            raise SystemExit('git archive %s failed: %s' % (ref, result.stderr.decode('utf-8', 'replace')[-400:]))
        with tarfile.open(archive) as tar:
            tar.extractall(d, filter='data')
    for name, before, after in changes:
        file = d / 'vendor/ps3recomp' / name
        text = file.read_text(encoding='utf-8').replace('\r\n', '\n')
        if text.count(before) != 1:
            raise SystemExit('%s: the text of the step occurs %d times:\n%s' % (name, text.count(before), before))
        file.write_text(text.replace(before, after), encoding='utf-8', newline='\n')
    return d


def compile_units(d, out, level, units, name, extra_includes=()):
    """Compiles the units of a staged copy d and links them. A unit is (source, extra
    defines, lifted): a lifted unit gets the flags of a generated SPU unit. Returns (the
    exit code, the log)."""
    windows = os.name == 'nt'
    compiler = os.environ.get('MV_CLANG') or shutil.which('clang-cl' if windows else 'cc')
    if not compiler:
        raise SystemExit('clang-cl plus the Visual Studio developer environment are required')
    includes = ['-I' + str(d / 'vendor/ps3recomp/runtime/spu'), '-I' + str(d / 'vendor/ps3recomp/runtime/platform'),
                '-I' + str(d / 'vendor/ps3recomp/include')] + ['-I' + str(x) for x in extra_includes]
    defines = ['-D' + name_ for name_ in DEFINES]
    lifted_defines = ['-D' + name_ for name_ in LIFTED_DEFINES]
    if windows:
        common = [compiler, '/nologo', '/TC', '/std:c17', '/MD', '/UNDEBUG'] + LEVELS[level] + [
            '/clang:-fno-strict-aliasing', '/clang:-ffp-contract=off', '-msse4.1']
    else:
        common = [compiler, '-std=gnu17', '-UNDEBUG', '-fno-strict-aliasing', '-ffp-contract=off', '-msse4.1',
                  '-O1' if level == 'O1' else '-O2']
    exe = out / (name + '.exe' if windows else name)
    lifted_extra = ['/clang:-mssse3'] if windows else ['-mssse3']
    objects, log = [], ''
    for index, (source, extra, lifted) in enumerate(units):
        obj = out / ('unit%d.obj' % index if windows else 'unit%d.o' % index)
        listing = ['/Fa' + str(out / 'spu_drain.asm')] if windows and source.name == 'spu_drain.c' else []
        command = common + ['-D' + x for x in extra] + (lifted_extra if lifted else []) + includes + (
            ['/c', '/Fo' + str(obj)] + listing if windows else ['-c', '-o', str(obj)]) + [str(source)]
        result = subprocess.run(command, capture_output=True, text=True, timeout=600)
        log += '$ ' + ' '.join(command) + '\n' + result.stdout + result.stderr + '\n'
        if result.returncode:
            (out / 'build.log').write_text(log, encoding='utf-8')
            return result.returncode, log
        objects.append(obj)
    command = ([compiler, '/nologo', '/MD'] if windows else [compiler]) + [str(o) for o in objects] + (
        ['/Fe' + str(exe)] if windows else ['-o', str(exe)])
    result = subprocess.run(command, capture_output=True, text=True, timeout=600)
    log += '$ ' + ' '.join(command) + '\n' + result.stdout + result.stderr + '\n'
    (out / 'build.log').write_text(log, encoding='utf-8')
    return result.returncode, log


def build(d, out, level, mains, name='bench_spu_call_path', extra_includes=()):
    """Compiles the runtime units and the main units of a staged copy, and links them."""
    units = [(d / 'vendor/ps3recomp' / name_, (), False) for name_ in RUNTIME] + list(mains)
    return compile_units(d, out, level, units, name, extra_includes)


def run_once(exe, scope, cpu):
    """One repetition of the timing harness. Returns ({case: (ns, cycles)},
    the admission word, the failed lines)."""
    env = {k: v for k, v in os.environ.items() if not k.startswith('SPU_')}
    command = [str(exe), '1', str(ITERS_FAST), str(ITERS_HOP), str(HOPS), str(scope), str(cpu)]
    result = subprocess.run(command, capture_output=True, text=True, timeout=900, env=env)
    values, word, failed = {}, None, []
    for line in (result.stdout + result.stderr).splitlines():
        parts = dict(p.split('=') for p in line.split()) if line.startswith('case=') else {}
        if parts.get('case') in CASES:
            values[parts['case']] = (float(parts['ns']), float(parts.get('cyc', 0)))
        elif line.startswith('admission='):
            word = int(line.split()[0].split('=')[1], 16)
        elif line.startswith('FAIL') or 'error' in line.lower() or 'warning' in line.lower():
            failed.append(line)
    if result.returncode:
        failed.append('harness exit code %d' % result.returncode)
    return values, word, failed


def measure(exes, reps, scope, cpu):
    """Runs the harnesses in turns, one repetition each. Returns
    ({label: {case: [(ns, cycles) ...]}}, the admission word, the failed lines)."""
    series, word, failed = {label: {case: [] for case in CASES} for label in exes}, None, []
    for _ in range(reps):
        for label, exe in exes.items():
            values, seen, bad = run_once(exe, scope, cpu)
            word, failed = word or seen, failed + ['%s: %s' % (label, x) for x in bad]
            for case, pair in values.items():
                series[label][case].append(pair)
    return series, word, failed


def median(values):
    return statistics.median(values) if values else 0.0


def table(series):
    """{case: (median ns, p90 ns, median cycles)} of one series."""
    result = {}
    for case, pairs in series.items():
        if pairs:
            ns = sorted(p[0] for p in pairs)
            result[case] = (median(ns), ns[max(0, math.ceil(0.9 * len(ns)) - 1)], median([p[1] for p in pairs]))
    return result


def show(one, label):
    """The table of one series: ns for one lifted call, ns per hop and per slow call."""
    print('%s: one lifted call, %d repetitions, %d hops: median ns, p90 ns, median cycles' % (label, REPS, HOPS))
    print('| Case | median ns | p90 ns | ns per hop | ns per slow call | cycles |')
    print('|---|---|---|---|---|---|')
    fast = one['fast'][0] if 'fast' in one else 0.0
    for case in CASES:
        if case not in one:
            continue
        mid, high, cycles = one[case]
        hop = '' if not case.startswith('hop-') else '%.2f' % ((mid - fast) / HOPS)
        slow = '' if not case.startswith('slow-') else '%.2f' % (mid - fast)
        print('| %s | %.2f | %.2f | %s | %s | %.0f |' % (case, mid, high, hop, slow, cycles))


def build_variant(label, ref, changes, out, level, cache=False):
    """Stages, builds and returns the executable of one variant. With cache, the hop loop
    calls the admission cache fixture and the harness holds its generation counter."""
    target = out / label
    target.mkdir()
    own = CACHE_DEFINE if cache else ()
    mains = [(STUBS, own, False), (HARNESS, own, False), (LIFTED, LIFTED_DEFINES, True)]
    code, log = build(stage(target, ref, changes), target, level, mains,
                      extra_includes=[root / 'scripts/fixtures'] if cache else ())
    if code:
        print('%s: BUILD FAILED\n%s' % (label, '\n'.join(x for x in log.splitlines() if 'error' in x.lower())[-1500:]))
        return None
    return target / ('bench_spu_call_path.exe' if os.name == 'nt' else 'bench_spu_call_path')


def show_difference(a, b, title):
    """Paired differences of two series, per case: median and minimum of (b - a).
    Returns {case: row}."""
    print('%s: one lifted call per repetition (second build - first build): median, minimum, maximum; in ns and in cycles' % title)
    print('| Case | first median ns | second median ns | median delta ns | min delta ns | max delta ns | median delta cycles |')
    print('|---|---|---|---|---|---|---|')
    rows = {}
    for case in DIFF_CASES:
        if case not in a or case not in b:
            continue
        dns = [y[0] - x[0] for x, y in zip(a[case], b[case])]
        dcy = [y[1] - x[1] for x, y in zip(a[case], b[case])]
        rows[case] = dict(a_ns=median([p[0] for p in a[case]]), b_ns=median([p[0] for p in b[case]]),
                          median_ns=median(dns), min_ns=min(dns), max_ns=max(dns), median_cycles=median(dcy),
                          min_cycles=min(dcy), max_cycles=max(dcy))
        print('| %s | %.2f | %.2f | %+.2f | %+.2f | %+.2f | %+.0f |' % (
            case, rows[case]['a_ns'], rows[case]['b_ns'], rows[case]['median_ns'], rows[case]['min_ns'],
            rows[case]['max_ns'], rows[case]['median_cycles']))
    return rows


def show_pads(pairs, title):
    """Differences of A and B over the pads. `pairs` is {pad: {case: row}} from
    show_difference. A row of the table holds the median of the pads, and the smallest
    and the largest difference of the pads. The smallest cost of a step over the pads is
    the stable value: the address of the loop changes the cost of the loop by itself."""
    print('%s: difference over %d pads (second build - first build): median of the pads, smallest, largest' % (title, len(pairs)))
    print('| Case | pads | ns per hop: median, min, max | ns per slow call: median, min, max | cycles per hop or call: median, min, max |')
    print('|---|---|---|---|---|')
    rows = {}
    for case in DIFF_CASES:
        if any(case not in rows_of_pad for rows_of_pad in pairs.values()):
            continue
        ns = [pairs[pad][case]['median_ns'] for pad in pairs]
        cy = [pairs[pad][case]['median_cycles'] for pad in pairs]
        one = HOPS if case.startswith('hop-') else 1
        hop = '%.2f, %.2f, %.2f' % (median(ns) / one, min(ns) / one, max(ns) / one) if case.startswith('hop-') else ''
        slow = '%.2f, %.2f, %.2f' % (median(ns), min(ns), max(ns)) if case.startswith('slow-') else ''
        cyc = '%.1f, %.1f, %.1f' % (median(cy) / one, min(cy) / one, max(cy) / one) if case != 'fast' else ''
        rows[case] = dict(pads=sorted(pairs), ns=ns, cycles=cy, median_ns=median(ns), min_ns=min(ns),
                          max_ns=max(ns), median_cycles=median(cy), min_cycles=min(cy), max_cycles=max(cy))
        print('| %s | %s | %s | %s | %s |' % (case, ' '.join(str(p) for p in pairs), hop, slow, cyc))
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--ref', help='measure the runtime sources of this Git revision (default: the worktree)')
    parser.add_argument('--against', help='measure the worktree against this Git revision')
    parser.add_argument('--pads', help='comma-separated pad sizes in bytes before spu_drain_call; the two builds '
                        'are measured at each pad')
    parser.add_argument('--reps', type=int, default=REPS, help='repetitions of each build (default %d)' % REPS)
    parser.add_argument('--level', choices=sorted(LEVELS), default='O1')
    parser.add_argument('--no-scope', action='store_true', help='do not hold the SIMD scope around the timing loops')
    parser.add_argument('--cpu', type=int, default=-1, help='pin the thread to this CPU (default: no affinity)')
    parser.add_argument('--steps', action='store_true', help='measure one variant for each step of the path')
    parser.add_argument('--cache', action='store_true', help='measure the admission cache fixture of '
                        'scripts/fixtures/spu_owned_cache.h in the gate of the hop loop against the worktree')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ')
    out = (args.output or root / 'temp/checks' / ('bench-spu-call-path-' + stamp)).resolve()
    out.mkdir(parents=True, exist_ok=False)
    scope = 0 if args.no_scope else 1
    result = {}
    result.update(game_inputs=False, level=args.level, reps=args.reps, hops=HOPS, iters_fast=ITERS_FAST,
                  iters_hop=ITERS_HOP, scope=scope, cpu=args.cpu, cache=args.cache)
    result['builds'], result['differences'], result['steps'], result['pads'] = {}, {}, {}, {}
    result['failed'] = []
    failed = result['failed']
    first, second = ('B', 'C') if args.cache else ('A', 'B')
    if args.cache:
        names = {first: None, second: None}
    else:
        names = {first: args.against or args.ref, second: None} if (args.against or args.ref) else {second: None}
    against = ('cache fixture against worktree' if args.cache else 'worktree against ' + str(names.get(first)))
    label_of = {first: str(names.get(first)), second: 'worktree + cache fixture' if args.cache else 'worktree'}
    exes = {}
    pads = [int(x) for x in args.pads.split(',')] if args.pads else [0]
    for pad in pads:
        pad_changes = ((DRAIN, PAD_ANCHOR, (PAD % pad if pad else '') + PAD_ANCHOR),) if pad else ()
        for label, ref in names.items():
            name = label if not args.pads else '%s-%d' % (label, pad)
            cache = args.cache and label == second
            exe = build_variant(name, ref, pad_changes + (tuple(CACHE) if cache else ()), out, args.level, cache)
            if exe:
                exes[name] = exe
            else:
                failed.append('build failed: ' + name)
    if exes and not failed:
        series, word, bad = measure(exes, args.reps, scope, args.cpu)
        failed += bad
        result['admission'] = word
        if args.pads:
            for pad in pads:
                result['pads'][pad] = show_difference(series['%s-%d' % (first, pad)], series['%s-%d' % (second, pad)],
                                                      'pad %d: %s' % (pad, against))
                print()
            result['differences']['over pads'] = show_pads(result['pads'], against)
        else:
            for label, one in series.items():
                rows = table(one)
                result['builds'][label] = dict(ref=names[label], cases={case: dict(median_ns=a, p90_ns=b, median_cycles=c)
                                                                             for case, (a, b, c) in rows.items()})
                show(rows, label + ' = ' + label_of[label])
            if first in series:
                result['differences']['second-first'] = show_difference(series[first], series[second], against)
        if args.steps:
            print('\n| Step removed | Case | production ns | variant ns | median delta ns | min delta ns | max delta ns | median delta cycles |')
            print('|---|---|---|---|---|---|---|---|')
            base = exes['B' if not args.pads else 'B-%d' % pads[0]]
            for name, changes in STEPS:
                exe = build_variant('step-' + name, None, changes, out, args.level)
                if not exe:
                    failed.append('build failed: step ' + name)
                    break
                pair, _, bad = measure({'production': base, 'variant': exe}, args.reps, scope, args.cpu)
                failed += ['step %s: %s' % (name, x) for x in bad]
                lines = []
                for case in DIFF_CASES:
                    a = [p[0] for p in pair['production'][case]]
                    b = [p[0] for p in pair['variant'][case]]
                    dns = [y - x for x, y in zip(a, b)]
                    dcy = [y[1] - x[1] for x, y in zip(pair['production'][case], pair['variant'][case])]
                    row = dict(production_ns=median(a), variant_ns=median(b), median_ns=median(dns), min_ns=min(dns),
                               max_ns=max(dns), median_cycles=median(dcy))
                    result['steps'].setdefault(name, {})[case] = row
                    lines.append('| %s | %s | %.2f | %.2f | %+.2f | %+.2f | %+.2f | %+.0f |' % (
                        name, case, row['production_ns'], row['variant_ns'], row['median_ns'], row['min_ns'],
                        row['max_ns'], row['median_cycles']))
                print('\n'.join(lines))
                if bad:
                    break
    (out / 'result.json').write_text(json.dumps(result, indent=1), encoding='utf-8')
    for line in failed:
        print(line)
    print('output: ' + str(out))
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
