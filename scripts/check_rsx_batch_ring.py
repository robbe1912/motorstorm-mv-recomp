"""Check the batch ring of the D3D12 renderer (RSX_BATCHES_IN_FLIGHT).

rsx_batch_ring.h decides which submitted batch has to be complete before the
next submission. The test runs it against a simulated GPU that completes
batches at random times, for depths 1 to 3, and fails when
  - a batch records into an upload segment, or takes an allocator or reference
    list, that a batch in flight still uses;
  - more batches than the depth are in flight;
  - the ring waits for a batch that did not have to be complete;
  - a completion is reported before the fence value of its batch.
It also grows an upload buffer of 2 to 4 segments and compares every byte, and
checks the places in the backend that rewrite something a batch in flight can
still read. --mutants breaks each rule and expects a failure.
"""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parent.parent
VIDEO = ROOT / 'vendor/ps3recomp/libs/video'

TEST_C = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "rsx_batch_ring.h"
#include "rsx_upload_buffer.h"
#define REQUIRE(x) do { if (!(x)) { printf("line %d: %s\n", __LINE__, #x); return 1; } } while (0)

static uint32_t s_seed = 1;
static uint32_t rnd(uint32_t n) { s_seed = s_seed * 1664525u + 1013904223u; return (s_seed >> 8) % n; }

/* The GPU: the fence value of every batch, and how many are complete. */
static uint64_t s_value[20001];
static uint64_t s_done;

static int ring_run(uint32_t depth, uint32_t seed)
{
    rsx_batch_ring ring;
    const uint32_t segments = rsx_batch_ring_segments(depth);
    uint64_t segment_user[8] = {0}, slot_user[RSX_BATCH_RING_MAX] = {0};
    uint64_t timestamps[RSX_BATCH_RING_DEPTH_MAX] = {0};
    uint64_t next = 1, fence = 0, waits = 0, most = 0;
    memset(&ring, 0, sizeof ring);
    ring.depth = depth; s_seed = seed; s_done = 0;
    REQUIRE(segments <= RSX_BATCH_RING_MAX);
    for (; next <= 20000; ++next) {
        /* Recording writes the segment of this batch. */
        const uint64_t segment = next % segments, slot = next % RSX_BATCH_RING_MAX;
        REQUIRE(!segment_user[segment] || segment_user[segment] <= s_done);
        segment_user[segment] = next;
        /* The GPU finishes some batches meanwhile. */
        while (s_done + 1 < next && rnd(3) == 0) ++s_done;
        /* The start of the submission. */
        rsx_batch_ring_poll(&ring, s_done ? s_value[s_done] : 0);
        REQUIRE(ring.completed == s_done);
        const uint64_t need = rsx_batch_ring_required(&ring);
        REQUIRE(need == (next > depth ? next - depth : 0));
        if (rsx_batch_ring_busy(&ring, need)) {
            /* A full ring refuses the submission. */
            rsx_batch_ring full = ring;
            REQUIRE(!rsx_batch_ring_submit(&full, fence + 1));
            REQUIRE(!memcmp(&full, &ring, sizeof ring));
            ++waits;
            REQUIRE(rsx_batch_ring_fence(&ring, need) == s_value[need]);
            s_done = need;
            rsx_batch_ring_poll(&ring, s_value[s_done]);
        }
        REQUIRE(!rsx_batch_ring_busy(&ring, need));
        const uint32_t slot_id = rsx_batch_timestamp_slot(ring.submitted, depth);
        REQUIRE(slot_id < depth);
        REQUIRE(timestamps[slot_id] == need);
        timestamps[slot_id] = next;
        REQUIRE(ring.completed == s_done);
        REQUIRE(!slot_user[slot] || slot_user[slot] <= s_done);
        slot_user[slot] = next;
        /* Other waits take fence values too, so the values have gaps. A value
         * just below the next one completes nothing. */
        if (fence) REQUIRE(!rsx_batch_ring_submit(&ring, fence));
        fence += 1 + rnd(4);
        s_value[next] = fence;
        REQUIRE(rsx_batch_ring_submit(&ring, fence));
        REQUIRE(ring.submitted == next);
        rsx_batch_ring_poll(&ring, fence - 1);
        REQUIRE(rsx_batch_ring_busy(&ring, next));
        /* poll(fence - 1) completed the earlier batches: put the GPU there. */
        if (rnd(2)) { ring.completed = s_done; }
        else s_done = next - 1;
        if (next - s_done > most) most = next - s_done;
        REQUIRE(next - s_done <= depth);
        REQUIRE(ring.completed == s_done);
    }
    REQUIRE(most == depth);   /* the ring is used in full */
    REQUIRE(waits > 100);
    return 0;
}

static int s_fail_retire;
static int up_allocate(void* c, uint64_t bytes, rsx_upload_buffer* b)
{
    (void)c;
    b->memory = malloc((size_t)bytes);
    if (!b->memory) return 0;
    memset(b->memory, 0xEE, (size_t)bytes);
    b->resource = b->memory;
    return 1;
}
static int up_retire(void* c) { (void)c; return !s_fail_retire; }
static void up_dispose(void* c, rsx_upload_buffer* b) { (void)c; free(b->memory); }
static int grow_run(uint32_t field, uint32_t segments)
{
    const rsx_upload_ops ops = {NULL, up_allocate, up_retire, up_dispose};
    rsx_upload_buffer b;
    uint32_t i, k;
    memset(&b, 0, sizeof b);
    REQUIRE(up_allocate(NULL, 64ull * 16 * segments, &b));
    b.capacity = 64; b.segments = field;
    for (i = 0; i < segments; i++) for (k = 0; k < 1024; k++)
        ((unsigned char*)b.memory)[i * 1024 + k] = (unsigned char)(i * 67 + k * 13 + 1);
    s_fail_retire = 1;
    REQUIRE(!rsx_upload_reserve(&b, 160, 200, 16, &ops));
    REQUIRE(b.capacity == 64 && b.segments == field);
    s_fail_retire = 0;
    REQUIRE(rsx_upload_reserve(&b, 160, 200, 16, &ops));
    REQUIRE(b.capacity == 256 && b.segments == field);
    for (i = 0; i < segments; i++) for (k = 0; k < 1024; k++)
        REQUIRE(((unsigned char*)b.memory)[i * 4096 + k] == (unsigned char)(i * 67 + k * 13 + 1));
    free(b.memory);
    return 0;
}

int main(void)
{
    uint32_t d, seed;
    REQUIRE(rsx_batch_ring_parse("1") == 1 && rsx_batch_ring_parse("2") == 2 && rsx_batch_ring_parse("3") == 3);
    REQUIRE(!rsx_batch_ring_parse("0") && !rsx_batch_ring_parse("4") && !rsx_batch_ring_parse(""));
    REQUIRE(!rsx_batch_ring_parse(NULL) && !rsx_batch_ring_parse("2 ") && !rsx_batch_ring_parse("22") && !rsx_batch_ring_parse("-1"));
    for (d = 1; d <= RSX_BATCH_RING_DEPTH_MAX; d++)
        for (seed = 1; seed <= 5; seed++) if (ring_run(d, seed * 7919)) { printf("depth %u\n", d); return 1; }
    if (grow_run(0, 2) || grow_run(2, 2) || grow_run(3, 3) || grow_run(4, 4)) return 1;
    printf("PASS\n");
    return 0;
}
"""

# (name, file, text, replacement)
MUTANTS = [
    ('late_timestamp', 'rsx_batch_ring.h', 'submitted % depth', 'submitted % (depth + 1u)'),
    ('wait-one-late', 'rsx_batch_ring.h', 'ring->submitted + 1u - ring->depth : 0u', 'ring->submitted - ring->depth : 0u'),
    ('wait-one-early', 'rsx_batch_ring.h', 'ring->submitted + 1u - ring->depth : 0u', 'ring->submitted + 2u - ring->depth : 0u'),
    ('segment-missing', 'rsx_batch_ring.h', '{ return depth + 1u; }', '{ return depth; }'),
    ('busy-inclusive', 'rsx_batch_ring.h', 'return batch > ring->completed;', 'return batch > ring->completed + 1u;'),
    ('poll-strict', 'rsx_batch_ring.h', 'ring->completed + 1u) <= reached', 'ring->completed + 1u) < reached'),
    ('poll-early', 'rsx_batch_ring.h', 'ring->completed + 1u) <= reached', 'ring->completed + 1u) <= reached + 1u'),
    ('poll-one-only', 'rsx_batch_ring.h', '    while (ring->completed < ring->submitted', '    if (ring->completed < ring->submitted'),
    ('submit-when-full', 'rsx_batch_ring.h', 'if (rsx_batch_ring_required(ring) > ring->completed) return 0;', ''),
    ('submit-old-value', 'rsx_batch_ring.h', 'fence <= rsx_batch_ring_fence', 'fence < rsx_batch_ring_fence'),
    ('fence-before-count', 'rsx_batch_ring.h', '    ++ring->submitted;\n    ring->fence[ring->submitted % RSX_BATCH_RING_MAX] = fence;',
     '    ring->fence[ring->submitted % RSX_BATCH_RING_MAX] = fence;\n    ++ring->submitted;'),
    ('parse-tail', 'rsx_batch_ring.h', ' || text[1]) return 0;', ') return 0;'),
    ('grow-two-only', 'rsx_upload_buffer.h', 'i < segments; ++i', 'i < 2u; ++i'),
    ('grow-old-offset', 'rsx_upload_buffer.h', 'next.memory + (size_t)new_bytes * i', 'next.memory + (size_t)old_bytes * i'),
    ('grow-forgets-count', 'rsx_upload_buffer.h', '    next.segments = buffer->segments;\n', ''),
]

# A rewrite of something shared, and the guard that has to stand before it.
GUARDS = [
    ('rsx_d3d12_backend.c', 'static int srv_persist_begin_batch(', 'batch_ring_settle();', 'srv_persist_reset();\n        s_srv_persist.heap'),
    ('rsx_d3d12_backend.c', 'static void render_frame(void)\n{', 'if (!srv_persist_active) batch_ring_settle();', 'srv_persist_finish_table('),
    ('rsx_d3d12_backend.c', 'static void render_frame(void)\n{', 'rsx_d3d12_depth_replaces(', 'rsx_d3d12_depth_prepare_scaled('),
    ('rsx_d3d12_backend.c', 'static void display_resize(void)\n{', 'batch_ring_settle();', 's_screen_copy->lpVtbl->Release'),
    ('rsx_d3d12_backend.c', 'static void render_frame(void)\n{', 'batch_ring_settle();\n        if (s_d3d.tex_resource)', 's_d3d.tex_resource->lpVtbl->Release'),
    ('rsx_d3d12_backend.c', 'static void render_frame(void)\n{', 'batch_ring_begin();', 'allocator->lpVtbl->Reset(allocator);'),
    ('rsx_d3d12_backend.c', 'static u32 upload_vertices_from_rsx(', 'batch_ring_settle();', 's_d3d.vb_mapped'),
    ('rsx_d3d12_backend.c', 'static u32 upload_quads_from_rsx(', 'batch_ring_settle();', 's_d3d.vb_mapped'),
    ('rsx_d3d12_texture_residency.h', 'static void texture_slot_release(', 'if (batch_ring_busy(t->last_batch)) batch_ring_settle();', 't->res->lpVtbl->Release'),
    ('rsx_d3d12_texture_residency.h', 'static void texture_retention_begin_batch(', 't->last_batch = batch_ring_last();', 't->used = 0;'),
]


def guards_ok(texts):
    for name, scope, guard, use in GUARDS:
        text = texts[name]
        start = text.find(scope)
        if start < 0:
            return f'{name}: no {scope!r}'
        g, u = text.find(guard, start), text.find(use, start)
        if g < 0 or u < 0 or g > u:
            return f'{name}: {guard!r} does not stand before {use!r} in {scope!r}'
    text = texts['rsx_d3d12_backend.c']
    busy = text.find('if (batch_ring_busy(t->upload_batch)) batch_ring_settle();')
    if busy < 0 or not 0 < text.find('t->up->lpVtbl->Map(t->up', busy) - busy < 300:
        return 'the texture upload buffer is mapped without its guard'
    move = text[text.index('static void batch_ring_next(int presented)\n{'):]
    move = move[:move.index('\n}\n')]
    if not 0 < move.find('= ++s_d3d.fence_values') < move.find('->Signal(') < move.find('rsx_batch_ring_submit('):
        return 'a batch of the ring needs a new fence value before Signal'
    if 'vp_parity ^' in text:
        return 'the upload parity still assumes two halves'
    return None


def compile_and_run(folder, name, headers, env, compiler, msvc):
    d = folder / name
    d.mkdir(parents=True)
    for file, text in headers.items():
        (d / file).write_text(text, encoding='utf-8')
    src = d / 'test.c'
    src.write_text(TEST_C, encoding='utf-8')
    exe = d / ('test.exe' if os.name == 'nt' else 'test')
    if msvc:
        command = [compiler, '/nologo', '/TC', '/std:c17', '/O2', '/W3', '/I' + str(d), str(src),
                   '/Fe:' + str(exe), '/Fo' + str(d) + os.sep]
    else:
        command = [compiler, '-std=c17', '-O2', '-Wall', '-Wextra', '-Werror', '-Wno-unused-function',
                   '-I' + str(d), str(src), '-o', str(exe)]
    built = subprocess.run(command, env=env, capture_output=True, text=True, timeout=120)
    if built.returncode:
        raise SystemExit(f'FAIL {name}: does not compile\n{built.stdout}{built.stderr}')
    ran = subprocess.run([str(exe)], capture_output=True, text=True, timeout=120)
    return ran.returncode, ran.stdout.strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mutants', action='store_true')
    parser.add_argument('--cc', default=os.environ.get('CC'))
    args = parser.parse_args()
    env = os.environ.copy()
    msvc = False
    if os.name == 'nt' and not args.cc:
        from project import build_environment
        env = build_environment()
        compiler, msvc = env['MV_CLANG'], True
    else:
        compiler = shutil.which(args.cc or 'cc')
        if not compiler:
            raise SystemExit('C compiler not found')
        msvc = Path(compiler).name.lower() in {'cl', 'cl.exe', 'clang-cl', 'clang-cl.exe'}
    names = {g[0] for g in GUARDS} | {'rsx_batch_ring.h', 'rsx_upload_buffer.h'}
    texts = {n: (VIDEO / n).read_text(encoding='utf-8') for n in names}
    problem = guards_ok(texts)
    if problem:
        raise SystemExit('FAIL ' + problem)
    headers = {n: texts[n] for n in ('rsx_batch_ring.h', 'rsx_upload_buffer.h')}
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        folder = Path(folder)
        code, out = compile_and_run(folder, 'real', headers, env, compiler, msvc)
        if code or out != 'PASS':
            raise SystemExit(f'FAIL {out}')
        caught = 0
        if args.mutants:
            for name, file, old, new in MUTANTS:
                if headers[file].count(old) != 1:
                    raise SystemExit(f'FAIL mutant {name}: its text is not there once')
                code, out = compile_and_run(folder, name, {**headers, file: headers[file].replace(old, new)},
                                            env, compiler, msvc)
                if not code:
                    raise SystemExit(f'FAIL mutant {name} was not caught')
                caught += 1
            for file, scope, guard, use in GUARDS:
                at = texts[file].index(guard, texts[file].index(scope))
                if not guards_ok({**texts, file: texts[file][:at] + texts[file][at + len(guard):]}):
                    raise SystemExit(f'FAIL removed guard {guard!r} was not caught')
                caught += 1
    print(f'PASS: batch ring, upload segments and guards ({caught} mutants caught)')


if __name__ == '__main__':
    main()
