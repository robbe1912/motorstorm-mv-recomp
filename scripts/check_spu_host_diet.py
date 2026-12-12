#!/usr/bin/env python3
"""Checks of the SPU host diet: the admission cache design (lever A) and the drain call
(lever B). No game input; no performance claim.

1. Oracle of the admission cache design. scripts/fixtures/spu_owned_cache.h holds the
   cache: one interval of pcs per context with the answer of the scan of the resident
   code slots, and the generation of the resident lists at the fill. The runtime does not
   use it. scripts/fixtures/spu_owned_cache_oracle.c compiles it with the production
   spu_native_owned.h. It feeds random resident lists, random context states and random
   registration sequences to the cache and to spu_native_owned_run_ok. Each writer of a
   resident_code[] entry makes the generation +1. The two paths must give the same answer
   on each call. The run also needs hits of both kinds and a call of each writer.
2. Text audit of the cache fixture. One run cannot reach a write that lands between the
   scan and the stamp. So the audit holds: the cache reads the generation one time on a
   call, and it reads it before the scan.
3. Behavior of the drain call. scripts/fixtures/spu_host_diet.c runs the production
   spu_drain.c and spu_float_simd.c with lifted-style functions. Its scenarios hold the
   rules of the lean drain call: the SIMD scope, the interrupt frame, the gate of a
   hop that names the resolver, and the depth guard with its outlined report.
4. --mutants changes one text of the production sources or of the cache fixture for each
   rule. A mutant is rejected when the audit names it, or when the build succeeds and the
   oracle or one scenario then fails.
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / 'scripts'))
import bench_spu_call_path as bench  # noqa: E402  (it loads the compiler environment)

FIXTURES = root / 'scripts/fixtures'
CACHE = FIXTURES / 'spu_owned_cache.h'
ORACLE = FIXTURES / 'spu_owned_cache_oracle.c'
DIET = FIXTURES / 'spu_host_diet.c'
DIET_LIFTED = FIXTURES / 'spu_host_diet_lifted.c'
DRAIN = 'runtime/spu/spu_drain.c'
GATE = 'runtime/spu/spu_native_owned.h'
SEEDS = [1, 2, 3, 4]
STEPS = 40000

# The texts of the cache fixture that the audit holds.
GENERATION_READ = 'const uint64_t generation = spu_owned_generation_load();'
STAMP_STORE = 'c->stamp = generation;'
SCAN_CALL = 'c->kind = spu_owned_scan(ctx, pc, image'

# name: (file, text of the fixture or of the production line, text of the mutant). The
# text occurs one time.
CACHE_MUTANTS = {
    # The oracle writes the generation with its own functions. A cache that reads a
    # private counter sees no registration change.
    'cache-generation-frozen': (CACHE, 'return __atomic_load_n(&g_spu_owned_generation, __ATOMIC_RELAXED);',
                                'return 0;'),
    # A write between the scan and this read is lost. The audit names it.
    'cache-stamp-after-scan': (CACHE, '    c->stamp = generation;\n', '    c->stamp = spu_owned_generation_load();\n'),
    'cache-image-limit-ignored': (CACHE, 'c->stamp == generation && c->image == image &&', 'c->stamp == generation &&'),
    'cache-kind-ignored': (CACHE, 'return c->kind ? c->answer :', 'return 1 ? c->answer :'),
    'cache-interval-open-low': (CACHE, 'pc - c->base < c->end - c->base', 'pc - c->base <= c->end - c->base'),
    'cache-owner-interval-uncut': (CACHE, '        if (b > lo) lo = b;\n        if (e < hi) hi = e;\n', ''),
    'cache-later-owner-wins': (CACHE, 'if (found || e == b) continue;', 'if (e == b) continue;'),
    'cache-owner-above-not-cut': (CACHE, '        if (pc < b) { if (b < hi) hi = b; continue; }\n',
                                  '        if (pc < b) continue;\n'),
    'cache-owner-below-not-cut': (CACHE, '        if (pc - b >= e - b) { if (e > lo) lo = e; continue; }\n',
                                  '        if (pc - b >= e - b) continue;\n'),
    'cache-tail-cached': (CACHE, 'return c->kind ? c->answer : (image ? 0 : spu_owned_tail(ctx, pc, admission));',
                          'return c->kind ? c->answer : 0;'),
    'cache-state-pending-dropped': (CACHE,
                                    '        (ctx->int_enable && (ctx->event_status & ctx->event_mask)) ||\n'
                                    '        (admission & SPU_ADM_STOP)) return 0;\n    const int image',
                                    '        0 ||\n        (admission & SPU_ADM_STOP)) return 0;\n    const int image'),
}

# name: (file, text of the production line, text of the mutant)
PRODUCTION_MUTANTS = {
    'scope-leave-never': (DRAIN, '    if (!(saved >> 32) || !spu_sf_csr_is_spu((uint32_t)saved))\n        spu_sf_simd_leave(saved);\n',
                          ''),
    'scope-held-test-dropped': (DRAIN, '    if (!(saved >> 32) || !spu_sf_csr_is_spu((uint32_t)saved))\n',
                                '    if (!spu_sf_csr_is_spu((uint32_t)saved))\n'),
    'scope-mxcsr-test-dropped': (DRAIN, '    if (!(saved >> 32) || !spu_sf_csr_is_spu((uint32_t)saved))\n',
                                 '    if (!(saved >> 32))\n'),
    'frame-prev-link-dropped': (DRAIN, '                        f.prev = (spu_irq_frame*)ctx->irq_frame;\n', ''),
    'frame-depth-link-dropped': (DRAIN, '                        f.depth = ctx->host_depth;\n', ''),
    'frame-image-link-dropped': (DRAIN, '                        f.image_id = ctx->image_id;\n', ''),
    'resolver-skip-word-dropped': (GATE,
                                   '    return (admission & (SPU_ADM_UNRESOLVED | SPU_ADM_PROBE)) != 0 ||\n',
                                   '    return 0 ||\n'),
    'resolver-skip-probe-dropped': (GATE,
                                    '    return (admission & (SPU_ADM_UNRESOLVED | SPU_ADM_PROBE)) != 0 ||\n',
                                    '    return (admission & (SPU_ADM_UNRESOLVED | 0)) != 0 ||\n'),
    'resolver-skip-unresolved-dropped': (GATE,
                                         '    return (admission & (SPU_ADM_UNRESOLVED | SPU_ADM_PROBE)) != 0 ||\n',
                                         '    return (admission & (0 | SPU_ADM_PROBE)) != 0 ||\n'),
    'resolver-skip-service-dropped': (GATE,
                                      '    return (admission & (SPU_ADM_UNRESOLVED | SPU_ADM_PROBE)) != 0 ||\n'
                                      '           ((admission & SPU_ADM_SVC) && g_spu_svc_scope.ctx == ctx);\n',
                                      '    return (admission & (SPU_ADM_UNRESOLVED | SPU_ADM_PROBE)) != 0;\n'),
    'resolver-skip-named-hop': (DRAIN, 'if (owned && fn == spu_indirect_branch && !spu_owned_gate_effects(ctx)) {',
                                'if (owned && !spu_owned_gate_effects(ctx)) {'),
    # The outlined report path. A trip below the limit halts, a trip without the halt
    # does not stop the SPU, and a guard without the trip never stops it.
    'depth-trip-below-limit': (DRAIN, '    if (ctx->host_depth < spu_depth_limit()) return;\n', ''),
    'depth-trip-without-halt': (DRAIN, '    { extern void spu_halt(spu_context*); spu_halt(ctx); }\n', ''),
    'depth-limit-raised': (DRAIN, '    if (ctx->host_depth < spu_depth_limit()) return;\n',
                           '    if (ctx->host_depth < spu_depth_limit() + 100000u) return;\n'),
}


def audit_cache(text):
    """The rules of the cache fixture text that one run cannot reach."""
    problems = []
    read, scan = text.find(GENERATION_READ), text.find(SCAN_CALL)
    if read < 0 or scan < 0 or read > scan:
        problems.append('the cache does not read the generation before the scan')
    reads = text.count('spu_owned_generation_load();')
    if reads != 1:
        problems.append('the cache reads the generation %d times on a call' % reads)
    if text.count(STAMP_STORE) != 1:
        problems.append('the stamp of the cache does not come from the read before the scan')
    return problems


def as_text(part):
    """The text of the output of a process that did not end."""
    if isinstance(part, bytes):
        return part.decode('utf-8', 'replace')
    return part or ''


def run(exe, *arguments):
    """Runs one fixture. Returns (the exit code, stdout, stderr). The environment holds
    no SPU_ option. A fixture that does not end in 120 seconds returns the code 124."""
    env = {k: v for k, v in os.environ.items() if not k.startswith('SPU_')}
    try:
        done = subprocess.run([str(exe)] + [str(a) for a in arguments], capture_output=True, text=True,
                              timeout=120, env=env)
    except subprocess.TimeoutExpired as expired:
        return 124, as_text(expired.stdout), as_text(expired.stderr) + '\nHANG: no end after 120 seconds'
    return done.returncode, done.stdout, done.stderr


def errors(log):
    return '\n'.join(x for x in log.splitlines() if 'error' in x.lower())[-3000:]


def build_cache_oracle(staged, target, cache_dir):
    """Compiles the oracle with the cache header of cache_dir and the production headers
    of the staged copy. The oracle is compiled from a copy in target: the quote include
    of the cache header searches the directory of the source first, so the copy makes
    the header of cache_dir the first one. Returns the executable, or prints the errors
    and returns None."""
    target.mkdir()
    source = target / ORACLE.name
    source.write_text(ORACLE.read_text(encoding='utf-8'), encoding='utf-8')
    code, log = bench.compile_units(staged, target, 'O2', [(source, ('SPU_OWNED_CACHE_COUNT=1',), False)],
                                    'oracle', extra_includes=[cache_dir])
    if code:
        print(errors(log))
        return None
    return target / ('oracle.exe' if os.name == 'nt' else 'oracle')


def build_diet(out, changes):
    """Compiles the behavior fixture with the production sources, with the text changes.
    Returns the executable, or prints the reason and returns None."""
    target = out / 'diet'
    target.mkdir(parents=True)
    try:
        staged = bench.stage(target, None, changes)
    except SystemExit as problem:
        print(str(problem))
        return None
    code, log = bench.build(staged, target, 'O2',
                            [(bench.STUBS, (), False), (DIET, (), False), (DIET_LIFTED, bench.LIFTED_DEFINES, True),
                             (bench.LIFTED, bench.LIFTED_DEFINES, True)],
                            name='spu_host_diet')
    if code:
        print(errors(log))
        return None
    return target / ('spu_host_diet.exe' if os.name == 'nt' else 'spu_host_diet')


def oracle_run(exe, seeds, stop_on_failure=False):
    """Runs the oracle on each seed. Returns the lines of the last seed, and one line for
    each failed seed. With stop_on_failure the first failed seed ends the run."""
    failed, lines = [], []
    for seed in seeds:
        code, out, err = run(exe, seed, STEPS)
        lines = out.splitlines()
        if code or 'oracle: seed=' not in out:
            failed.append('seed %d: rc=%d %s %s' % (seed, code, ' | '.join(lines[-3:]), err[-300:]))
            if stop_on_failure:
                break
    return lines, failed


def changed_text(source, old, new):
    """The text of the fixture `source` with one change, or (None, the reason)."""
    text = source.read_text(encoding='utf-8')
    if text.count(old) != 1:
        return None, 'the text occurs %d times in %s' % (text.count(old), source.name)
    return text.replace(old, new), None


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--mutants', action='store_true', help='also build one mutant for each rule')
    parser.add_argument('--seeds', type=int, nargs='*', help='seeds of the oracle (default %s)' % SEEDS)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    seeds = args.seeds or SEEDS
    out = (args.output or root / 'temp/checks' / ('spu-host-diet-' + str(time.time_ns()))).resolve()
    out.mkdir(parents=True, exist_ok=False)
    failed = []

    problems = audit_cache(CACHE.read_text(encoding='utf-8'))
    failed += ['audit: ' + x for x in problems]
    print('Audit of the cache fixture: %s' % ('; '.join(problems) or 'ok'))

    staged = bench.stage(out / 'stage-oracle')
    oracle = build_cache_oracle(staged, out / 'oracle', FIXTURES)
    if not oracle:
        return 1
    lines, bad = oracle_run(oracle, seeds)
    failed += bad
    print('Oracle of the admission cache (%d seeds, %d steps each):' % (len(seeds), STEPS))
    for line in lines:
        print('  ' + line)

    diet = build_diet(out, ())
    if not diet:
        return 1
    code, out_text, _ = run(diet)
    print('Behavior of the drain call:')
    for line in out_text.splitlines():
        print('  ' + line)
    if code:
        failed.append('spu_host_diet: rc=%d' % code)

    if args.mutants:
        rows = []
        print('| Mutant | Source | Result | Failed check |')
        print('|---|---|---|---|')
        for name, (path, old, new) in list(CACHE_MUTANTS.items()) + list(PRODUCTION_MUTANTS.items()):
            detail, bad, problem = '', [], ''
            if path == CACHE:
                text, problem = changed_text(path, old, new)
                if text is not None:
                    bad = audit_cache(text)
                    if not bad:
                        header_dir = out / (name + '-header')
                        header_dir.mkdir()
                        (header_dir / CACHE.name).write_text(text, encoding='utf-8')
                        exe = build_cache_oracle(staged, out / name, header_dir)
                        if not exe:
                            problem = 'build failed'
                        else:
                            _, bad = oracle_run(exe, seeds, True)
            else:
                exe = build_diet(out / name, [(path, old, new)])
                if exe:
                    code, out_text, _ = run(exe)
                    bad = ['rc=%d' % code] if code else []
                    detail = '; '.join(x[:120] for x in out_text.splitlines() if x.startswith('FAIL'))[:260]
                else:
                    problem = 'build failed'
            if problem:
                verdict = 'NOT REJECTED'
                bad = [problem]
            elif bad:
                verdict = 'rejected'
            else:
                verdict = 'NOT REJECTED'
                bad = ['the fixture passes']
            if verdict == 'NOT REJECTED':
                failed += ['%s: %s' % (name, x) for x in bad]
            rows.append(dict(name=name, verdict=verdict, detail=detail or bad[0]))
            print('| %s | %s | %s | %s |' % (name, 'cache fixture' if path == CACHE else path,
                                             verdict, (detail or bad[0])[:200]))
        (out / 'result.json').write_text(json.dumps(dict(rows=rows, failed=failed), indent=1), encoding='utf-8')
    for line in failed:
        print('FAIL ' + line)
    print('%s: %s' % ('FAIL' if failed else 'PASS', out))
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
