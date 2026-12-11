#!/usr/bin/env python3
"""Check of the cost diet of the SPU drain path.

The diet removes work from the hop path of the drain loop and from the entry of
spu_drain_call. No admission rule, no probe and no stop reason may change. This check
builds the production spu_drain.c with the fixture scripts/fixtures/spu_drain_diet.c
and the stubs of scripts/fixtures/spu_drain_bench_stubs.c, and proves:
- each admission rule still refuses a hop in the drain loop: no image, pc outside the
  owner, interrupt frame without home pass, pending event, stop bit, blocked owner,
  owner of another image under the image option;
- each owner kind admits: a resident owner, an owner under the image option, the
  policy pass, a job context that has no gate;
- the result of the gate follows each write of the state between two hops and between
  two calls: image, interrupt entry and exit, home window, event, admission word;
- the gate of a taken dispatch refuses an event that arrives between the gate of the
  hop and the take; the return test of the loop still holds;
- the fast path keeps its cases: a clean call and a pending resolver are fast; another
  pc, a real trampoline, a deep call and timing on take the slow path.

The fixture runs a second time with SPU_INTERP_STATS=1 and a third time with
SPU_PM_INTERP=1.

Each mutant below removes one rule or one hop from the staged sources. The fixture
must fail for each one. A mutant that the fixture does not reject fails this check.
No game input.
"""
import argparse
import datetime
import json
import os
from pathlib import Path
import subprocess
import sys

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / 'scripts'))
import bench_spu_drain as bench

DRAIN = 'runtime/spu/spu_drain.c'
GATE = 'runtime/spu/spu_native_owned.h'
FIXTURE = root / 'scripts/fixtures/spu_drain_diet.c'
# The lifted unit of the benchmark holds the entries of the stub table.
MAINS = ((FIXTURE, False), (bench.LIFTED, True))
RUNTIME = [DRAIN]

GATE_LINE = 'if (owned && !spu_native_owned_run_ok(ctx,ctx->pc))'
TAKE_LINE = 'if (spu_native_owned_policy(ctx) && !spu_native_owned_run_ok(ctx,ctx->pc))'
MUTANTS = [
    # The gate of a hop, and the policy test that feeds it.
    ('gate-skipped', DRAIN, GATE_LINE, 'if (0)'),
    ('policy-test-inverted', DRAIN, 'const int owned = spu_native_owned_policy(ctx);',
     'const int owned = !spu_native_owned_policy(ctx);'),
    # The gate of a dispatch that an interrupt took.
    ('post-take-gate-skipped', DRAIN, TAKE_LINE, 'if (0)'),
    # The return test of the loop.
    ('return-test-dropped', DRAIN,
     'if ((g_spu_trampoline_fn == spu_indirect_branch || owned) &&\n'
     '                (ctx->pc & SPU_LS_MASK) == (return_pc & SPU_LS_MASK)) {',
     'if (0) {'),
    # One test of the fast path at a time.
    ('fast-ignores-trampoline', DRAIN,
     '(!tramp || tramp == spu_indirect_branch) && timing_off;', 'timing_off;'),
    ('fast-ignores-pc', DRAIN,
     '(ctx->pc & SPU_LS_MASK) == (return_pc & SPU_LS_MASK) &&\n', ''),
    ('fast-ignores-depth', DRAIN, '(uint32_t)ctx->host_depth < (dlim >> 1) &&', 'dlim &&'),
    ('fast-ignores-timing', DRAIN, ' && timing_off;', ';'),
    # Two rules of the gate, reached through the drain loop.
    ('interrupt-frame-rule-removed', GATE,
     '((ctx->irq_frame || ctx->irq_saved) && !spu_pm_home_pass(ctx)) ||\n', ''),
    ('stop-rule-removed', GATE, '(admission & SPU_ADM_STOP)) return 0;', '0) return 0;'),
]
MODES = ['default', 'timing', 'interp']
ENV = {'timing': {'SPU_INTERP_STATS': '1'}, 'interp': {'SPU_PM_INTERP': '1'}}


def source(path):
    return (root / 'vendor/ps3recomp' / path).read_text(encoding='utf-8')


def variant(base, name, changes):
    """Builds one variant and runs the fixture of each mode. `changes` is a list of
    (path, old text, new text). Returns (the exit code of the build, the modes)."""
    out = base / name
    out.mkdir(parents=True, exist_ok=False)
    sources = {}
    for path, old, new in changes:
        full = sources.get(path) or source(path)
        count = full.count(old)
        if count != 1:
            raise SystemExit('%s: the text occurs %d times in %s: %r' % (name, count, path, old))
        sources[path] = full.replace(old, new)
    exe, code, log = bench.build(bench.stage(out, sources=sources), out, mains=MAINS, runtime=RUNTIME)
    modes = {}
    if code:
        (out / 'run.log').write_text('\n'.join(x for x in log.splitlines() if 'error' in x.lower())[-3000:],
                                     encoding='utf-8')
        return code, modes
    for mode in MODES:
        env = {k: v for k, v in os.environ.items() if not k.startswith('SPU_')}
        env.update(ENV.get(mode, {}))
        result = subprocess.run([str(exe), mode], capture_output=True, text=True, timeout=300, env=env)
        (out / (mode + '.log')).write_text(result.stdout + result.stderr, encoding='utf-8')
        lines = result.stdout.splitlines()
        modes[mode] = dict(code=result.returncode,
                           passed=[line.split()[1] for line in lines if line.startswith('PASS')],
                           failed=[line for line in lines if line.startswith('FAIL')])
    return 0, modes


def rejected(modes):
    """The reason of a rejection: the scenario names that fail, an exit code, or a
    failed build. An empty text means: not rejected."""
    if not modes:
        return 'build failed'
    names = [name for mode in modes.values() for name in mode['failed']]
    if names:
        return 'rejected by ' + ', '.join(names)
    codes = [mode['code'] for mode in modes.values()]
    return ('rejected by exit code %s' % codes) if any(codes) else ''


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--no-mutants', action='store_true', help='build the production sources only')
    args = parser.parse_args()
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ')
    out = (args.output or root / 'temp/checks' / ('spu-drain-diet-' + stamp)).resolve()
    out.mkdir(parents=True, exist_ok=False)
    report = dict(game_inputs=False, production={}, mutants={})
    code, modes = variant(out, 'production', [])
    why = rejected(modes)
    if code or why:
        report['production'] = dict(result='FAIL', reason=why)
        (out / 'result.json').write_text(json.dumps(report, indent=1), encoding='utf-8')
        print('FAIL production: %s' % why)
        for mode in modes.values():
            for line in mode['failed']:
                print('  ' + line)
        return 1
    count = sum(len(m['passed']) for m in modes.values())
    report['production'] = dict(result='pass', passed=count)
    print('production: %d scenarios pass (%d with timing on)' % (count, len(modes['timing']['passed'])))
    ok = True
    if not args.no_mutants:
        for name, path, old, new in MUTANTS:
            code, modes = variant(out, name, [(path, old, new)])
            why = rejected(modes)
            report['mutants'][name] = why if why else 'NOT REJECTED'
            print('mutant %s: %s' % (name, report['mutants'][name]))
            ok &= bool(why)
    (out / 'result.json').write_text(json.dumps(report, indent=1), encoding='utf-8')
    print('output: ' + str(out))
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
