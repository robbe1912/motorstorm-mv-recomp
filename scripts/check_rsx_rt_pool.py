"""Render-target pool of the D3D12 backend: a full pool keeps the targets of the running frame (issue #551).

Compiles the production functions of the pool, from off_rt_batch_begin to off_rt_create,
with an authored pool of the fields they read, a device that has a set amount of memory
and stand-ins for the GPU wait, the growth and the release of a target. The pool starts
full of the targets of earlier races. Then a race runs: each frame is several
batches, and each batch uses its own targets.

1. A target of the running frame is never replaced. After the first frame no
   target is made again.
2. Old targets are replaced before the pool grows, the oldest first.
3. A pool whose targets are all recent grows. A target that the running batch
   uses is never replaced.
4. A pool with RSX_RT_POOL_MB MiB of targets replaces its oldest one and does not
   grow, unless one batch uses the whole pool. A wrong value gives 1024.
5. RSX_RT_POOL_LRU=0 gives the old rule, and the old rule makes targets again in
   every frame (the defect).
6. The limit counts for an empty slot of a grown pool too, unless one batch uses
   all targets.
7. A device without memory gets it back from the oldest targets, one after the
   other. A target of the running batch never goes, and another error frees none.
8. A sampled cube pins its six faces, and a flat texture only itself.
9. Wiring: off_rt_get takes the slot from off_rt_slot and the resource from
   off_rt_create, names a target that got no memory, and render_frame starts each
   batch with off_rt_batch_begin and pins its inputs with off_rt_pin_input.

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
typedef int32_t HRESULT;
#define FAILED(hr) ((HRESULT)(hr) < 0)
#define E_OUTOFMEMORY ((HRESULT)0x8007000EL)
#define E_LOST ((HRESULT)0x887A0005L)
typedef struct { int Type; } D3D12_HEAP_PROPERTIES;
typedef struct { u32 Width, Height, Format; } D3D12_RESOURCE_DESC;
typedef struct { u32 Format; } D3D12_CLEAR_VALUE;
enum { D3D12_HEAP_TYPE_DEFAULT = 1, D3D12_HEAP_FLAG_NONE = 0, D3D12_RESOURCE_STATE_COPY_DEST = 0x400 };
static const int IID_ID3D12Resource = 1;
typedef struct Device Device;
typedef struct { HRESULT (*CreateCommittedResource)(Device*, const D3D12_HEAP_PROPERTIES*, int, const D3D12_RESOURCE_DESC*,
                                                    int, const D3D12_CLEAR_VALUE*, const int*, void**); } DeviceVtbl;
struct Device { const DeviceVtbl* lpVtbl; };
typedef struct { void* res; u32 off, w, h, dxgi; int used; u64 last_batch; } OffRT;
enum { DXGI_FORMAT_R32G32B32A32_FLOAT = 2, DXGI_FORMAT_R16G16B16A16_FLOAT = 10, DXGI_FORMAT_R8G8B8A8_UNORM = 28 };
static struct { OffRT* off_rt; int off_rt_cap; Device* device; } s_d3d;
static int s_made, s_grown, s_dropped, s_calls, s_waited;
static int s_room;        /* so many targets fit into the memory of the device; 0: any number */
static HRESULT s_error;   /* the device answers with it instead */
static u32 s_w = 64, s_h = 64, s_format = DXGI_FORMAT_R8G8B8A8_UNORM;
static int fail(const char* what, int value) { printf("%s (%d)\n", what, value); return 1; }
static int find(u32 off)
{
    for (int i = 0; i < s_d3d.off_rt_cap; i++)
        if (s_d3d.off_rt[i].res && s_d3d.off_rt[i].off == off) return i;
    return -1;
}
#define off_rt_find find
static void wait_for_gpu_required(void) { s_waited = 1; }
static void off_rt_drop(int slot)
{
    if (s_d3d.off_rt[slot].used) { printf("a target in use was replaced\n"); exit(1); }
    if (!s_d3d.off_rt[slot].res) { printf("an empty slot was dropped\n"); exit(1); }
    if (!s_waited) { printf("a target went before the GPU was done\n"); exit(1); }
    s_d3d.off_rt[slot].res = NULL;
    s_dropped++;
}
static int off_rt_grow(void)
{
    const int old = s_d3d.off_rt_cap;
    OffRT* const pool = (OffRT*)realloc(s_d3d.off_rt, (size_t)old * 2u * sizeof(OffRT));
    if (!pool) exit(1);
    memset(pool + old, 0, (size_t)old * sizeof(OffRT));
    s_d3d.off_rt = pool;
    s_d3d.off_rt_cap = old * 2;
    s_grown++;
    return 0;
}
static HRESULT device_create(Device* device, const D3D12_HEAP_PROPERTIES* heap, int flags, const D3D12_RESOURCE_DESC* td,
                             int state, const D3D12_CLEAR_VALUE* cv, const int* iid, void** out)
{
    int have = 0;
    (void)device; (void)heap; (void)flags; (void)td; (void)state; (void)cv; (void)iid;
    if (++s_calls > 1000) { printf("the device is asked without end\n"); exit(1); }
    for (int i = 0; i < s_d3d.off_rt_cap; i++) have += s_d3d.off_rt[i].res != NULL;
    if (s_error) return s_error;
    if (s_room && have >= s_room) return E_OUTOFMEMORY;
    *out = &s_made;
    return 0;
}
static const DeviceVtbl s_vtbl = {device_create};
static Device s_device = {&s_vtbl};
@POOL@

/* off_rt_get without the fill of the new target. */
static int get(u32 off)
{
    int slot = find(off);
    if (slot < 0) {
        const D3D12_RESOURCE_DESC td = {s_w, s_h, s_format};
        const D3D12_CLEAR_VALUE cv = {s_format};
        s_waited = 0;
        slot = off_rt_slot(off);
        if (slot < 0 || s_d3d.off_rt[slot].res) { printf("no empty slot (%d)\n", slot); exit(1); }
        s_waited = s_calls = 0;
        if (FAILED(off_rt_create(slot, &td, &cv))) return -1;
        s_d3d.off_rt[slot].off = off;
        s_d3d.off_rt[slot].w = s_w;
        s_d3d.off_rt[slot].h = s_h;
        s_d3d.off_rt[slot].dxgi = s_format;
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
    s_d3d.device = &s_device;
    s_made = s_grown = s_dropped = s_calls = s_room = 0;
    s_error = 0;
}

/* RSX_RT_POOL_MB=16: a pool of 16 targets with 1 MiB each. `under` is what the pool needs of it to grow. */
static int limited(u32 w, u32 h, u32 format, int grows, const char* what)
{
    s_w = w; s_h = h; s_format = format;
    start(16);
    for (u32 i = 0; i < 16; i++) batch(0x100u + i, 1);
    batch(0x200u, 1);
    if (s_grown != grows) return fail(what, s_grown);
    if (!grows && (find(0x100u) >= 0 || find(0x101u) < 0)) return fail("not the oldest target was replaced", 0);
    return 0;
}

int main(int argc, char** argv)
{
    if (argc > 1 && !strcmp(argv[1], "limit")) {
        if (limited(512, 512, DXGI_FORMAT_R8G8B8A8_UNORM, 0, "growth at the limit") ||
            limited(512, 511, DXGI_FORMAT_R8G8B8A8_UNORM, 1, "no growth below the limit") ||
            limited(256, 512, DXGI_FORMAT_R16G16B16A16_FLOAT, 0, "8 bytes a texel") ||
            limited(256, 256, DXGI_FORMAT_R32G32B32A32_FLOAT, 0, "16 bytes a texel") ||
            limited(256, 256, DXGI_FORMAT_R8G8B8A8_UNORM, 1, "4 bytes a texel")) return 1;
        /* One batch needs more than the pool has. */
        s_w = s_h = 512; s_format = DXGI_FORMAT_R8G8B8A8_UNORM;
        start(16);
        batch(0x100u, 17);
        if (s_made != 17 || s_grown != 1) return fail("a batch over the whole pool at the limit", s_made);
        /* The pool has 32 slots now and 15 of them are empty. The limit still counts. */
        batch(0x300u, 1);
        if (s_dropped != 1 || find(0x100u) >= 0 || find(0x101u) < 0) return fail("an empty slot over the limit", s_dropped);
        /* A batch that uses all targets takes the empty slots. */
        batch(0x101u, 20);
        if (s_grown != 1) return fail("growth with empty slots", s_grown);
        for (u32 i = 0; i < 20; i++) if (find(0x101u + i) < 0) return fail("a target of the batch is gone", (int)i);
        printf("limit: the oldest target goes at 16 MiB, also with empty slots, a batch over the whole pool still grows it\n");
        return 0;
    }
    if (argc > 1 && !strcmp(argv[1], "memory")) {
        /* The device has room for 8 targets, the pool for 16. */
        start(16);
        for (u32 i = 0; i < 8; i++) batch(0x100u + i, 1);
        s_room = 8;
        batch(0x200u, 1);
        if (find(0x200u) < 0 || s_dropped != 1 || find(0x100u) >= 0) return fail("no second try after a free target", s_dropped);
        /* Something else took half of the memory: one target is not enough. */
        s_room = 4;
        batch(0x300u, 1);
        if (find(0x300u) < 0 || s_dropped != 6) return fail("not freed until the target fits", s_dropped);
        if (find(0x105u) >= 0 || find(0x106u) < 0 || find(0x200u) < 0) return fail("not the oldest targets went", 0);
        /* The batch uses the four targets itself: the fifth gets none, and nothing goes. */
        s_dropped = s_calls = 0;
        off_rt_batch_begin();
        for (int i = 0; i < s_d3d.off_rt_cap; i++) if (s_d3d.off_rt[i].res) s_d3d.off_rt[i].used = 1;
        if (get(0x400u) >= 0 || s_dropped || s_calls != 1) return fail("a batch without memory", s_dropped);
        /* A lost device frees nothing. */
        s_error = E_LOST; s_calls = 0;
        off_rt_batch_begin();
        if (get(0x500u) >= 0 || s_dropped || s_calls != 1) return fail("another error", s_dropped);
        printf("memory: the oldest targets go until the new one fits, none of the batch, none for another error\n");
        return 0;
    }
    if (argc > 1 && !strcmp(argv[1], "cube")) {
        /* Six faces behind each other in guest memory, 64x64 with 8 bytes a texel, and a flat target. */
        const u32 step = 64u * 64u * 8u;
        s_format = DXGI_FORMAT_R16G16B16A16_FLOAT;
        start(16);
        for (u32 f = 0; f < 7; f++) batch(0x10000u + f * step, 1);
        for (int cube = 0; cube < 2; cube++) {
            off_rt_batch_begin();
            off_rt_pin_input(find(0x10000u), cube);
            for (u32 f = 0; f < 7; f++)
                if (s_d3d.off_rt[find(0x10000u + f * step)].used != (f == 0 || (cube && f < 6))) return fail("pins of a cube", (int)f);
        }
        printf("cube: all six faces are pinned\n");
        return 0;
    }
    if (argc > 1 && !strcmp(argv[1], "default")) {
        if (off_rt_pool_limit() != 1024ull << 20) return fail("limit without a good value", (int)(off_rt_pool_limit() >> 20));
        return 0;
    }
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
    end = backend.index(function(backend, 'static void off_rt_drop(int slot)\n{'))
    # The comment of off_rt_drop belongs to the part that is cut off.
    end = backend.rindex('/* The target of a slot goes.', start, end)
    parts = [backend[start:end], function(backend, 'static u32 rt_cube_stride(const OffRT* r)\n{')]
    parts += [function(backend, head) for head in (
        'static void off_rt_pin_input(int slot, int cube)', 'static int off_rt_slot(u32 off)',
        'static HRESULT off_rt_create(int slot, const D3D12_RESOURCE_DESC* td, const D3D12_CLEAR_VALUE* cv)')]
    return HARNESS.replace('@POOL@', '\n'.join(parts))


MUTANTS = [
    ('first-unused', 's_d3d.off_rt[i].last_batch < s_d3d.off_rt[slot].last_batch', '0'),
    ('newest', 's_d3d.off_rt[i].last_batch < s_d3d.off_rt[slot].last_batch',
     's_d3d.off_rt[i].last_batch > s_d3d.off_rt[slot].last_batch'),
    ('no-age-limit', 's_off_rt_batch - s_d3d.off_rt[slot].last_batch >= OFF_RT_KEEP_BATCHES) return slot;', '1) return slot;'),
    ('age-limit-off-by-one', '.last_batch >= OFF_RT_KEEP_BATCHES) return slot;', '.last_batch > OFF_RT_KEEP_BATCHES) return slot;'),
    ('never-replaces', '.last_batch >= OFF_RT_KEEP_BATCHES) return slot;', '.last_batch >= OFF_RT_KEEP_BATCHES) return -1;'),
    ('replaces-used', '!s_d3d.off_rt[i].res || s_d3d.off_rt[i].used) continue;', '!s_d3d.off_rt[i].res) continue;'),
    ('no-stamp', 's_d3d.off_rt[i].last_batch = s_off_rt_batch;', '(void)0;'),
    ('no-batch-count', '    s_off_rt_batch++;\n', ''),
]


def wiring(backend):
    get = function(backend, 'static int off_rt_get(u32 off, u32 w, u32 h, u32 rsx_fmt, u32 guest_pitch, u32 guest_address)')
    if not re.search(r'slot = off_rt_slot\(off\);\s*if \(slot < 0\) return -1;', get):
        return 'off_rt_get does not take the slot from off_rt_slot'
    if 'created = off_rt_create(slot, &td, &cv);' not in get or 'CreateCommittedResource' in get.split('off_rt_create', 1)[0]:
        return 'off_rt_get does not take the resource from off_rt_create'
    if 'slot = off_rt_oldest();' not in function(backend, 'static int off_rt_slot(u32 off)'):
        return 'off_rt_slot does not replace the oldest target when the pool cannot grow'
    if not re.search(r'if \(FAILED\(created\)\) \{.*?no memory for RT.*?return -1;\s*\}', get, re.S):
        return 'off_rt_get does not name a target that got no memory'
    frame = function(backend, 'static void render_frame(void)\n{')
    begin, pin = frame.find('off_rt_batch_begin();'), frame.find('int rt = off_rt_find(dr->rt_off);')
    if not 0 <= begin < pin:
        return 'render_frame does not start the batch before it pins the targets'
    if 'off_rt_pin_input(rt, dr->tex[u].cube && rt_cube_on());' not in frame:
        return 'render_frame does not pin the faces of a sampled cube'
    if backend.count('off_rt_batch_begin();') != 1:
        return 'off_rt_batch_begin has another caller'
    return None


# These must fail with RSX_RT_POOL_MB=16.
LIMIT_MUTANTS = [
    ('no-limit', 'if (off_rt_pool_bytes() < off_rt_pool_limit()) return -1;', 'return -1;'),
    ('limit-off-by-one', 'off_rt_pool_bytes() < off_rt_pool_limit()', 'off_rt_pool_bytes() <= off_rt_pool_limit()'),
    ('always-at-the-limit', 'if (off_rt_pool_bytes() < off_rt_pool_limit()) return -1;', ''),
    ('limit-over-a-whole-batch', '    const int slot = off_rt_oldest();\n', '    int slot = off_rt_oldest(); if (slot < 0) slot = 0;\n'),
    ('half-floats-as-4-bytes', 'DXGI_FORMAT_R16G16B16A16_FLOAT ? 8u :\n                        r->dxgi', 'DXGI_FORMAT_R16G16B16A16_FLOAT ? 4u :\n                        r->dxgi'),
    ('floats-as-4-bytes', 'DXGI_FORMAT_R32G32B32A32_FLOAT ? 16u : 4u;\n        if (r->res)', 'DXGI_FORMAT_R32G32B32A32_FLOAT ? 4u : 4u;\n        if (r->res)'),
]


# The sizes and formats of LIMIT_MUTANTS stay; these are about the empty slots of a grown pool.
LIMIT_MUTANTS += [
    ('no-limit-for-empty-slots', 'int slot = off_rt_empty(1);', 'int slot = off_rt_empty(0);'),
    ('growth-with-empty-slots', 'if (empty >= 0) return empty;', '(void)empty;'),
]

# These must fail in the scenario "memory".
MEMORY_MUTANTS = [
    ('no-second-try', 'const int spare = hr == E_OUTOFMEMORY ? off_rt_oldest() : -1;', 'const int spare = -1; (void)off_rt_oldest;'),
    ('one-try-only', 'hr == E_OUTOFMEMORY ? off_rt_oldest()', 'hr == E_OUTOFMEMORY && !freed ? off_rt_oldest()'),
    ('frees-for-any-error', 'hr == E_OUTOFMEMORY ? off_rt_oldest()', 'FAILED(hr) ? off_rt_oldest()'),
    ('frees-before-the-gpu-is-done', '        wait_for_gpu_required();\n        off_rt_drop(spare);', '        off_rt_drop(spare);'),
    ('memory-takes-an-empty-slot', '!s_d3d.off_rt[i].res || s_d3d.off_rt[i].used) continue;', 's_d3d.off_rt[i].used) continue;'),
    ('memory-takes-a-used-one', '!s_d3d.off_rt[i].res || s_d3d.off_rt[i].used) continue;', '!s_d3d.off_rt[i].res) continue;'),
]
CUBE_MUTANTS = [
    ('one-face', 'stride && face < 6;', 'stride && face < 1;'),
    ('five-faces', 'stride && face < 6;', 'stride && face < 5;'),
    ('seven-faces', 'stride && face < 6;', 'stride && face < 7;'),
    ('flat-as-a-cube', 'cube ? rt_cube_stride(&s_d3d.off_rt[slot]) : 0;', 'rt_cube_stride(&s_d3d.off_rt[slot]) + 0u * (u32)cube;'),
]


WIRING_MUTANTS = [
    ('wiring-one-face', 'off_rt_pin_input(rt, dr->tex[u].cube && rt_cube_on());', 's_d3d.off_rt[rt].used = 1;'),
    ('wiring-no-second-try', 'const HRESULT created = off_rt_create(slot, &td, &cv);',
     'const HRESULT created = s_d3d.device->lpVtbl->CreateCommittedResource(0);'),
    ('wiring-no-oldest', 'slot = off_rt_oldest();   /* no larger pool */', 'slot = 0;'),
    ('wiring-silent-failure', '"[D3D12] no memory for RT', '"[D3D12] RT'),
    ('wiring-no-victim', 'slot = off_rt_slot(off);', 'slot = 0;'),
    ('wiring-no-batch', '    off_rt_batch_begin();\n', ''),
]


def run(exe, *args, lru='1', mib=None):
    env = dict(os.environ, RSX_RT_POOL_LRU=lru)
    env.pop('RSX_RT_POOL_MB', None)
    if mib is not None:
        env['RSX_RT_POOL_MB'] = mib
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
        r = run(exe, 'limit', mib='16')
        if r.returncode:
            raise SystemExit(f'FAIL limit:\n{r.stdout}{r.stderr}')
        print(r.stdout.strip())
        for scenario in ('memory', 'cube'):
            r = run(exe, scenario)
            if r.returncode:
                raise SystemExit(f'FAIL {scenario}:\n{r.stdout}{r.stderr}')
            print(r.stdout.strip())
        for mib in (None, '', '0', '-5', '12x', 'much', '65537', '99999999999999999999'):
            r = run(exe, 'default', mib=mib)
            if r.returncode or (('is not 1 to 65536' in r.stderr) != (mib is not None)):
                raise SystemExit(f'FAIL RSX_RT_POOL_MB={mib!r}:\n{r.stdout}{r.stderr}')
        if run(exe, lru='0').returncode == 0:
            raise SystemExit('FAIL the old rule passes the new scenario')
        for mutants, args, mib in ((MUTANTS, (), None), (LIMIT_MUTANTS, ('limit',), '16'),
                                   (MEMORY_MUTANTS, ('memory',), None), (CUBE_MUTANTS, ('cube',), None)):
            for name, old, new in mutants:
                m = d / (name.replace('-', '_') + suffix)
                build(cc, source(mutate(backend, old, new)), m, d)
                if run(m, *args, mib=mib).returncode == 0:
                    raise SystemExit(f'FAIL mutant {name} survived')
                print(f'mutant {name} caught')
    print('PASS: a full render-target pool keeps the targets of the running frame')


if __name__ == '__main__':
    main()
