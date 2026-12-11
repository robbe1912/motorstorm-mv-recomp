#!/usr/bin/env python3
"""Micro-benchmark of the SPU drain path.

Compiles the production spu_drain.c and spu_float_simd.c with the flags of the game
build and links them with units of scripts/fixtures:
- spu_drain_bench_stubs.c holds stubs for the runtime units that are not linked. The
  stubs hold the state of the measured run: owned jobs on, native services on, no
  observer, no launch option, no stack-reset entry, no lockstep.
- bench_spu_drain.c holds the timing harness.
- bench_spu_drain_lifted.c holds a lifted-style unit: the call form of a generated SPU
  unit around a small body, without game bytes.

Cases, in ns for one lifted direct call:
- glue:      the call without spu_drain_call (the glue of the caller stands alone);
- fast:      spu_drain_call returns on its fast path;
- hop-job:   H hops through the loop of the drain body in a job context (no gate call);
- hop-owner: H hops in a policy context that a resident owner admits (the gate runs);
- hop-pass:  H hops in a policy context that the policy pass admits (the gate runs).
The hop value of a case is (its time - the time of `fast`) / H.

Each case must end with the hop chain complete and with no stub call: a refusal of the
gate would send the hop to the resolver stub.

--ref REV measures the runtime sources of a Git revision with the same fixtures.
The numbers are for one build on one host. They are not a frame time of the game.
No game input.
"""
import argparse
import datetime
import json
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
STUBS = root / 'scripts/fixtures/spu_drain_bench_stubs.c'
HARNESS = root / 'scripts/fixtures/bench_spu_drain.c'
LIFTED = root / 'scripts/fixtures/bench_spu_drain_lifted.c'
DEFINES = ['PPU_FM3=1', 'PS3_ATOMIC_OBSERVATION=0', 'PS3_EXECUTION_OBSERVATION=0',
           'PS3_SPURS_SCHEDULER_OBSERVATION=0', 'SPU_FLOAT_FAST=1', 'SPU_SIMD=1']
LIFTED_DEFINES = ['SPU_LS_PROBES=0', 'SPU_USE_DISPATCH_MT']
CASES = ['glue', 'fast', 'hop-job', 'hop-owner', 'hop-pass']
REPS, ITERS_FAST, ITERS_HOP, HOPS = 9, 200000, 2000, 256


def stage(out, ref=None, sources=None):
    """A copy of the runtime sources: of the worktree, or of one Git revision. The
    files of `sources` ({path below vendor/ps3recomp: text}) replace the copies."""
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
            tar.extractall(d)
    for name, text in (sources or {}).items():
        (d / 'vendor/ps3recomp' / name).write_text(text, encoding='utf-8', newline='\n')
    return d


def build(d, out, mains=((HARNESS, False), (LIFTED, True)), runtime=RUNTIME):
    """Compiles the runtime units, the stubs and the main units with the flags of the
    game build, and links them. A main unit is (source, lifted): a lifted unit gets the
    flags of a generated SPU unit. Returns (the executable, the exit code, the log)."""
    windows = os.name == 'nt'
    if windows:
        compiler = os.environ.get('MV_CLANG') or shutil.which('clang-cl')
        if not compiler:
            raise SystemExit('clang-cl plus the Visual Studio developer environment is required')
    else:
        compiler = os.environ.get('CC') or shutil.which('cc')
        if not compiler:
            raise SystemExit('C compiler required')
    includes = ['-I' + str(d / 'vendor/ps3recomp/runtime/spu'), '-I' + str(d / 'vendor/ps3recomp/runtime/platform'),
                '-I' + str(d / 'vendor/ps3recomp/include')]
    defines = ['-D' + name for name in DEFINES]
    lifted_defines = ['-D' + name for name in LIFTED_DEFINES]
    if windows:
        common = [compiler, '/nologo', '/TC', '/std:c17', '/MD', '/UNDEBUG', '/clang:-O2', '/Ob2',
                  '/clang:-fno-strict-aliasing', '/clang:-ffp-contract=off', '-msse4.1']
        exe = out / 'spu_drain_bench.exe'
    else:
        common = [compiler, '-std=gnu17', '-O2', '-UNDEBUG', '-fno-strict-aliasing', '-ffp-contract=off', '-msse4.1']
        exe = out / 'spu_drain_bench'
    # A lifted-style unit gets the flags of a generated SPU unit.
    lifted_extra = ['/clang:-mssse3'] if windows else ['-mssse3']
    units = [(d / 'vendor/ps3recomp' / name, defines, False) for name in runtime]
    units += [(STUBS, defines, False)] + [(source, defines + (lifted_defines if lifted else []), lifted)
                                         for source, lifted in mains]
    objects, log = [], ''
    for index, (source, extra, lifted) in enumerate(units):
        obj = out / ('unit%d.obj' % index if windows else 'unit%d.o' % index)
        listing = ['/Fa' + str(out / 'spu_drain.asm')] if windows and source.name == 'spu_drain.c' else []
        command = common + defines + extra + (lifted_extra if lifted else []) + includes + (
            ['/c', '/Fo' + str(obj)] + listing if windows else ['-c', '-o', str(obj)]) + [str(source)]
        result = subprocess.run(command, capture_output=True, text=True, timeout=600)
        log += '$ ' + ' '.join(command) + '\n' + result.stdout + result.stderr + '\n'
        if result.returncode:
            (out / 'build.log').write_text(log, encoding='utf-8')
            return exe, result.returncode, log
        objects.append(obj)
    command = ([compiler, '/nologo', '/MD'] if windows else [compiler]) + [str(o) for o in objects] + (
        ['/Fe' + str(exe)] if windows else ['-o', str(exe)])
    result = subprocess.run(command, capture_output=True, text=True, timeout=600)
    log += '$ ' + ' '.join(command) + '\n' + result.stdout + result.stderr + '\n'
    (out / 'build.log').write_text(log, encoding='utf-8')
    return exe, result.returncode, log


def measure(exe, reps):
    """Runs the timing harness. Returns (the minimum and the median ns of each case,
    the admission word, the failed lines)."""
    env = {k: v for k, v in os.environ.items() if not k.startswith('SPU_')}
    result = subprocess.run([str(exe), str(reps), str(ITERS_FAST), str(ITERS_HOP), str(HOPS)],
                            capture_output=True, text=True, timeout=600, env=env)
    lines = (result.stdout + result.stderr).splitlines()
    values = {name: [] for name in CASES}
    word, failed = None, []
    for line in lines:
        if line.startswith('case='):
            parts = dict(p.split('=') for p in line.split())
            values[parts['case']].append(float(parts['ns']))
        elif line.startswith('admission='):
            word = int(line.split('=')[1], 16)
        elif line.startswith('FAIL') or 'error' in line.lower():
            failed.append(line)
    if result.returncode:
        failed.append('harness exit code %d' % result.returncode)
    table = {name: (min(v), statistics.median(v)) for name, v in values.items() if v}
    return table, word, failed


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--ref', help='measure the runtime sources of this Git revision (default: the worktree)')
    parser.add_argument('--reps', type=int, default=REPS, help='repetitions of each case (default %d)' % REPS)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ')
    out = (args.output or root / 'temp/checks' / ('bench-spu-drain-' + stamp)).resolve()
    out.mkdir(parents=True, exist_ok=False)
    exe, code, log = build(stage(out, args.ref), out)
    label = args.ref or 'worktree'
    if code:
        print('%s: BUILD FAILED\n%s' % (label, '\n'.join(x for x in log.splitlines() if 'error' in x.lower())[-1500:]))
        return 1
    table, word, failed = measure(exe, args.reps)
    report = dict(game_inputs=False, ref=label, reps=args.reps, hops=HOPS, admission=word,
                  cases={name: dict(min_ns=a, median_ns=b) for name, (a, b) in table.items()}, failed=failed)
    (out / 'result.json').write_text(json.dumps(report, indent=1), encoding='utf-8')
    print('%s: admission 0x%X, %d reps, %d hops' % (label, word or 0, args.reps, HOPS))
    print('| Case | ns per call (min) | ns per call (median) | ns per hop (min) |')
    print('|---|---|---|---|')
    fast = table['fast'][0] if 'fast' in table else 0.0
    for name in CASES:
        if name not in table:
            continue
        hop = '' if name in ('glue', 'fast') else '%.2f' % ((table[name][0] - fast) / HOPS)
        print('| %s | %.2f | %.2f | %s |' % (name, table[name][0], table[name][1], hop))
    for line in failed:
        print(line)
    print('output: ' + str(out))
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
