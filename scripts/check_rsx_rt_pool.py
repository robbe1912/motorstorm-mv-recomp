"""Render-target pool of the D3D12 backend: a full pool keeps the targets of the running frame (issue #551).

Compiles the production off_rt_batch_begin, off_rt_pool_lru, off_rt_victim and
off_rt_pool_log with an authored pool of the fields they read. The pool starts
full of the targets of earlier races. Then a race runs: each frame is several
batches, and each batch uses its own targets.

1. A target of the running frame is never replaced. After the first frame no
   target is made again.
2. Old targets are replaced before the pool grows, the oldest first.
3. A pool whose targets are all recent grows. A target that the running batch
   uses is never replaced.
4. RSX_RT_POOL_LRU=0 gives the old rule, and the old rule makes targets again in
   every frame (the defect).
5. Wiring: off_rt_get takes the slot from off_rt_victim, and render_frame starts
   each batch with off_rt_batch_begin.

Mutants must fail. No GPU, no game data, no performance claim.
Run: python scripts/check_rsx_rt_pool.py
"""
import os
import re
import subprocess
import tempfile
from pathlib import Path

from check_rsx_render_lookups import BACKEND, WINDOWS, build, compiler, function, mutate, read

HARNESS = r'''
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef uint32_t u32;
typedef uint64_t u64;
typedef struct { void* res; u32 off; int used; u64 last_batch; } OffRT;
static struct { OffRT* off_rt; int off_rt_cap; } s_d3d;
@POOL@
static int s_made, s_grown;
static int fail(const char* what, int value) { printf("%s (%d)\n", what, value); return 1; }

static int find(u32 off)
{
    for (int i = 0; i < s_d3d.off_rt_cap; i++)
        if (s_d3d.off_rt[i].res && s_d3d.off_rt[i].off == off) return i;
    return -1;
}
/* off_rt_get without the GPU work: a hit, a free slot, a replacement or a larger pool. */
static int get(u32 off)
{
    int slot = find(off);
    if (slot < 0) {
        for (int i = 0; i < s_d3d.off_rt_cap && slot < 0; i++)
            if (!s_d3d.off_rt[i].res) slot = i;
        if (slot < 0) {
            slot = off_rt_victim();
            if (slot >= 0 && s_d3d.off_rt[slot].used) { printf("a target in use was replaced\n"); exit(1); }
            if (slot < 0) {
                const int old = s_d3d.off_rt_cap;
                s_d3d.off_rt = (OffRT*)realloc(s_d3d.off_rt, (size_t)old * 2u * sizeof(OffRT));
                if (!s_d3d.off_rt) exit(1);
                memset(s_d3d.off_rt + old, 0, (size_t)old * sizeof(OffRT));
                s_d3d.off_rt_cap = old * 2;
                s_grown++;
                slot = old;
            }
        }
        s_d3d.off_rt[slot].res = &s_made;
        s_d3d.off_rt[slot].off = off;
        s_made++;
    }
    s_d3d.off_rt[slot].used = 1;
    return slot;
}
/* A batch pins the targets it finds before it makes a new one, as render_frame does. */
static void batch(u32 first, int count)
{
    off_rt_batch_begin();
    for (int i = 0; i < count; i++) {
        const int slot = find(first + (u32)i);
        if (slot >= 0) s_d3d.off_rt[slot].used = 1;
    }
    for (int i = 0; i < count; i++) get(first + (u32)i);
}
static void start(int cap)
{
    free(s_d3d.off_rt);
    s_d3d.off_rt = (OffRT*)calloc((size_t)cap, sizeof(OffRT));
    if (!s_d3d.off_rt) exit(1);
    s_d3d.off_rt_cap = cap;
    s_made = s_grown = 0;
}

int main(int argc, char** argv)
{
    const int old_rule = argc > 1 && !strcmp(argv[1], "old");
    enum { CAP = 128, BATCHES = 4, EACH = 10 };
    /* The earlier races: every slot has a target, slot by slot older to newer. */
    start(CAP);
    for (int i = 0; i < CAP; i++) batch(0x1000u + (u32)i, 1);
    /* The loading screen: many batches with one target of the pool. */
    for (int i = 0; i < 2000; i++) batch(0x1000u + CAP - 1u, 1);
    s_made = 0;
    /* The race: frames of four batches, each batch with its own ten targets. */
    for (int frame = 0; frame < 300; frame++) {
        for (int b = 0; b < BATCHES; b++) batch(0x9000u + (u32)b * 0x100u, EACH);
        if (!frame && !old_rule && s_made != BATCHES * EACH) return fail("first frame made", s_made);
    }
    if (old_rule) {
        if (s_made <= 300 * EACH) return fail("the old rule should make targets again", s_made);
        printf("old rule: %d targets made in 300 frames\n", s_made);
        return 0;
    }
    if (s_made != BATCHES * EACH) return fail("targets made again", s_made);
    if (s_grown) return fail("the pool grew although it held old targets", s_grown);
    /* The oldest went first: the targets 0..39 are gone, 40..127 stay. */
    for (int i = 0; i < CAP; i++)
        if ((find(0x1000u + (u32)i) >= 0) != (i >= BATCHES * EACH)) return fail("wrong target replaced", i);

    /* A pool of recent targets grows, and none is lost. */
    start(16);
    for (int frame = 0; frame < 200; frame++)
        for (int b = 0; b < 5; b++) batch(0x5000u + (u32)b * 0x100u, 8);
    if (s_made != 40) return fail("recent targets were replaced", s_made);
    if (s_d3d.off_rt_cap != 64) return fail("capacity", s_d3d.off_rt_cap);

    /* The age limit: one batch short of it grows, at the limit it replaces. */
    for (int wait = 0; wait < 2; wait++) {
        start(2);
        batch(0x100u, 1);
        batch(0x200u, 1);
        for (u32 i = 0; i + 3u - (u32)wait < OFF_RT_KEEP_BATCHES; i++) batch(0x200u, 1);
        batch(0x300u, 1);
        if (s_grown != !wait) return fail("age limit", wait);
        if ((find(0x100u) < 0) != wait) return fail("age limit, target", wait);
    }

    /* One batch that uses the whole pool. */
    start(16);
    batch(0x100u, 16);
    for (int i = 0; i < 2000; i++) batch(0x100u, 16);
    batch(0x100u, 17);
    if (s_made != 17 || s_grown != 1) return fail("a batch over the whole pool", s_made);
    printf("pool: 40 targets made once, old targets replaced oldest first, growth when all are recent\n");
    return 0;
}
'''


def source(backend):
    start = backend.index('#define OFF_RT_KEEP_BATCHES')
    end = backend.index(function(backend, 'static void off_rt_pool_log(u32 off, int slot)'))
    return HARNESS.replace('@POOL@', backend[start:end] + function(backend, 'static void off_rt_pool_log(u32 off, int slot)')
                           .replace('static void', 'void', 1))


MUTANTS = [
    ('first-unused', 's_d3d.off_rt[i].last_batch < s_d3d.off_rt[slot].last_batch', '0'),
    ('newest', 's_d3d.off_rt[i].last_batch < s_d3d.off_rt[slot].last_batch',
     's_d3d.off_rt[i].last_batch > s_d3d.off_rt[slot].last_batch'),
    ('no-age-limit', 's_off_rt_batch - s_d3d.off_rt[slot].last_batch < OFF_RT_KEEP_BATCHES) return -1;',
     '0) return -1;'),
    ('age-limit-off-by-one', '.last_batch < OFF_RT_KEEP_BATCHES) return -1;', '.last_batch <= OFF_RT_KEEP_BATCHES) return -1;'),
    ('never-replaces', '    return slot;\n}\n/* One line', '    return -1;\n}\n/* One line'),
    ('replaces-used', '        if (s_d3d.off_rt[i].used) continue;\n        if (!off_rt_pool_lru())', '        if (!off_rt_pool_lru())'),
    ('no-stamp', 's_d3d.off_rt[i].last_batch = s_off_rt_batch;', '(void)0;'),
    ('no-batch-count', '    s_off_rt_batch++;\n', ''),
]


def wiring(backend):
    get = function(backend, 'static int off_rt_get(u32 off, u32 w, u32 h, u32 rsx_fmt, u32 guest_pitch)')
    if not re.search(r'slot = off_rt_victim\(\);\s*if \(slot < 0 && off_rt_grow\(\) < 0\)', get):
        return 'off_rt_get does not take the slot from off_rt_victim'
    frame = function(backend, 'static void render_frame(void)\n{')
    begin, pin = frame.find('off_rt_batch_begin();'), frame.find('int rt = off_rt_find(dr->rt_off);')
    if not 0 <= begin < pin:
        return 'render_frame does not start the batch before it pins the targets'
    if backend.count('off_rt_batch_begin();') != 1:
        return 'off_rt_batch_begin has another caller'
    return None


WIRING_MUTANTS = [
    ('wiring-no-victim', 'slot = off_rt_victim();', 'slot = 0;'),
    ('wiring-no-batch', '    off_rt_batch_begin();\n', ''),
]


def run(exe, *args, lru='1'):
    env = dict(os.environ, RSX_RT_POOL_LRU=lru)
    return subprocess.run([str(exe), *args], capture_output=True, text=True, timeout=120, env=env)


def main():
    backend = read(BACKEND)
    problem = wiring(backend)
    if problem:
        raise SystemExit('FAIL wiring: ' + problem)
    for name, old, new in WIRING_MUTANTS:
        if not wiring(mutate(backend, old, new)):
            raise SystemExit(f'FAIL mutant {name} survived')
        print(f'mutant {name} caught')
    cc = compiler()
    with tempfile.TemporaryDirectory(prefix='rsx-rt-pool-') as td:
        d = Path(td)
        suffix = '.exe' if WINDOWS else ''
        exe = d / ('pool' + suffix)
        build(cc, source(backend), exe, d)
        for args, lru in (((), '1'), (('old',), '0')):
            r = run(exe, *args, lru=lru)
            if r.returncode:
                raise SystemExit(f'FAIL {args} RSX_RT_POOL_LRU={lru}:\n{r.stdout}{r.stderr}')
            print(r.stdout.strip())
        if run(exe, lru='0').returncode == 0:
            raise SystemExit('FAIL the old rule passes the new scenario')
        for name, old, new in MUTANTS:
            m = d / (name.replace('-', '_') + suffix)
            build(cc, source(mutate(backend, old, new)), m, d)
            if run(m).returncode == 0:
                raise SystemExit(f'FAIL mutant {name} survived')
            print(f'mutant {name} caught')
    print('PASS: a full render-target pool keeps the targets of the running frame')


if __name__ == '__main__':
    main()
