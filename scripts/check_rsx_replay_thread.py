"""Check the helper thread of the D3D12 renderer (RSX_REPLAY_THREAD).

The render thread records one batch while the helper turns the batch before it
into D3D12 commands. The pending list, which tells client threads what is not
submitted yet, then holds the targets of both batches. The test runs the list
code of rsx_cpu_surface.inc against a plain model, with random draws, reads and
hand-overs, and fails when
  - a read misses a target that is not submitted yet;
  - a target of the submitted batch stays in the list;
  - an overflow of one batch is lost or outlives that batch.
It also checks that every path that needs the batch submitted ends the helper's
batch first. --mutants breaks each rule and expects a failure.
"""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parent.parent
VIDEO = ROOT / 'vendor/ps3recomp/libs/video'
SURFACE, BACKEND = 'rsx_cpu_surface.inc', 'rsx_d3d12_backend.c'

HEAD_C = r"""
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#define REQUIRE(x) do { if (!(x)) { printf("line %d: %s\n", __LINE__, #x); return 1; } } while (0)
typedef uint32_t u32;
typedef uint64_t u64;
#define _Atomic
static u64 cpu_surface_view_load(const u64 *value) { return *value; }
static void cpu_surface_view_store(u64 *value, u64 next) { *value = next; }
static int s_recorded;
static void cpu_surface_view_recorded(int pending) { s_recorded = pending; }
static struct { int (*serve)(u32, u32); } s_cpu_surface_deform;
"""

TEST_C = r"""
static uint32_t s_seed = 1;
static uint32_t rnd(uint32_t n) { s_seed = s_seed * 1664525u + 1013904223u; return (s_seed >> 8) % n; }

/* The model: every target of a batch, without a limit. */
typedef struct { u32 begin[4096], end[4096], count; int unknown, full; } Model;
static Model s_model[2];
static int model_overlaps(const Model *m, u32 address, u32 bytes)
{
    if (m->unknown) return 1;
    for (u32 i = 0; i < m->count; i++) if (address < m->end[i] && address + bytes > m->begin[i]) return 1;
    return 0;
}
static int compare(int in_flight)
{
    const int full = s_cpu_surface_pending_overflow != 0;
    /* "All of memory" stands only for a batch whose target found no place. */
    REQUIRE(full == (s_model[0].unknown || s_model[0].full || s_model[1].unknown || s_model[1].full));
    for (int i = 0; i < 40; i++) {
        const u32 address = 0x1000u * (1 + rnd(220)), bytes = 1 + rnd(0x3000);
        const int want = model_overlaps(&s_model[1], address, bytes) || (in_flight && model_overlaps(&s_model[0], address, bytes));
        const int got = cpu_surface_pending_overlaps(address, bytes);
        REQUIRE(!want || got);
        REQUIRE(full || got == want);
    }
    REQUIRE(!(s_cpu_surface_pending_sequence & 1));
    REQUIRE(s_recorded == (s_cpu_surface_pending_count || s_cpu_surface_pending_overflow));
    return 0;
}
static int run(uint32_t seed, uint32_t targets, int helper)
{
    int in_flight = 0;
    s_seed = seed;
    memset(s_model, 0, sizeof s_model);
    cpu_surface_batch_closed(); cpu_surface_batch_submitted();   /* as cpu_surface_install */
    cpu_surface_batch_closed(); cpu_surface_batch_submitted();
    for (int batch = 0; batch < 400; batch++) {
        /* The helper's batch ends at one of these draws, or at the next hand-over. */
        const u32 draws = rnd(150), submit_at = rnd(200);
        for (u32 d = 0; d <= draws; d++) {
            if (in_flight && d == submit_at) {
                cpu_surface_batch_submitted(); in_flight = 0; memset(&s_model[0], 0, sizeof s_model[0]);
                if (compare(0)) return 1;
            }
            Model *m = &s_model[1];
            if (rnd(4000) == 0) { cpu_surface_pending_add(0x1000, 256, 0); m->unknown = 1; }
            else {
                const u32 k = rnd(targets), begin = 0x3000u * (1 + k), end = begin + 0x1000u * (1 + k % 3);
                u32 own = 0;   /* 1 when this batch wrote the target before */
                for (u32 i = 0; i < m->count; i++) own |= m->begin[i] == begin;
                if (!own && s_cpu_surface_pending_count == CPU_SURFACE_PENDING_MAX) m->full = 1;
                cpu_surface_pending_add(begin, 256, (end - begin) / 256);
                m->begin[m->count] = begin; m->end[m->count++] = end;
            }
        }
        if (compare(in_flight)) return 1;
        if (in_flight) { cpu_surface_batch_submitted(); memset(&s_model[0], 0, sizeof s_model[0]); if (compare(0)) return 1; }
        /* render_frame: the recorded batch goes to the helper, or is submitted at once. */
        s_model[0] = s_model[1]; memset(&s_model[1], 0, sizeof s_model[1]);
        cpu_surface_batch_closed();
        in_flight = helper && rnd(5) != 0;
        if (!in_flight) { cpu_surface_batch_submitted(); memset(&s_model[0], 0, sizeof s_model[0]); }
        if (compare(in_flight)) return 1;
    }
    return 0;
}
int main(void)
{
    static const uint32_t targets[] = {3, 20, 40, 70};
    (void)s_cpu_surface_prompt;
    for (int helper = 0; helper < 2; helper++)
        for (int t = 0; t < 4; t++)
            for (uint32_t seed = 1; seed <= 6; seed++)
                if (run(seed * 7919, targets[t], helper)) { printf("helper %d targets %u seed %u\n", helper, targets[t], seed); return 1; }
    printf("PASS\n");
    return 0;
}
"""

# (name, text, replacement) in the list code
MUTANTS = [
    ('search-both-batches', 'for(u64 i=s_cpu_surface_pending_split;i<count;i++)', 'for(u64 i=0;i<count;i++)'),
    ('submit-clears-all', 'for(u64 i=split;i<count;i++) {', 'for(u64 i=count;i<count;i++) {'),
    ('submit-keeps-all', 'cpu_surface_view_store(&s_cpu_surface_pending_count,count-split);', ';'),
    ('move-drops-end', 'cpu_surface_view_store(&s_cpu_surface_pending[i-split].end,', '(void)('),
    ('overflow-lost', '(u64)s_cpu_surface_pending_overflow_new);', '0);'),
    ('overflow-stays', '    s_cpu_surface_pending_overflow_new=0;\n', ''),
    ('overflow-not-noted', 's_cpu_surface_pending_overflow_new=1;cpu_surface_view_store(&s_cpu_surface_pending_overflow,1);return;}\n',
     'cpu_surface_view_store(&s_cpu_surface_pending_overflow,1);return;}\n'),
    ('split-stays', '    s_cpu_surface_pending_split=0;\n', ''),
    ('split-not-set', '    s_cpu_surface_pending_split=cpu_surface_view_load(&s_cpu_surface_pending_count);\n', ''),
    ('recorded-bit', 'cpu_surface_view_recorded(count>split || s_cpu_surface_pending_overflow_new);', 'cpu_surface_view_recorded(0);'),
]

# A use of submitted work, and the call that has to stand before it.
GUARDS = [
    (BACKEND, 'static int wait_for_gpu(void)\n{', 'replay_join();', '->Signal('),
    (BACKEND, 'static void batch_ring_wait(u64 batch)\n{', 'replay_join();', 'rsx_batch_ring_poll('),
    (BACKEND, 'static void batch_ring_settle(void)\n{', 'replay_join();', 's_ring.submitted'),
    (BACKEND, 'static void render_frame(void)\n{', 'replay_join();', 's_d3d.draw_count'),
    (BACKEND, 'static void cpu_surface_flush_recorded(int at_pump)\n{', 'replay_poll(s_cpu_surface_head != NULL);', 'cpu_surface_flush_wanted('),
    # Only the render thread ends a batch.
    (BACKEND, 'static void replay_join(void)\n{', 'GetCurrentThreadId() != s_replay.owner', 'replay_end();'),
    (BACKEND, 'static void replay_poll(int wanted)\n{', 'GetCurrentThreadId() != s_replay.owner', 'replay_end();'),
    (BACKEND, 'static void replay_start(const replay_batch* batch)\n{', 's_replay.owner = GetCurrentThreadId();', 'SetEvent(s_replay.go)'),
    (BACKEND, 'void rsx_d3d12_backend_present(void)\n{', 'replay_join();', '}'),
    (SURFACE, 'static void cpu_surface_copy(OffRT *r) {', 'replay_join();', 'gpu_generation'),
    (SURFACE, 'static void cpu_surface_read(u32 address,u32 bytes) {', 'replay_join();', 's_cpu_surface_recording'),
    # The client threads must not see a surface as current while the helper records a write to it.
    (BACKEND, 'static void replay_start(const replay_batch* batch)\n{', 'cpu_surface_written(', 'SetEvent(s_replay.go)'),
    # The statistics and capture switches keep the pass inline.
    (BACKEND, 'static int replay_take(void)\n{', '!s_draw_pso[d].resolved', 'return 1;'),
    (BACKEND, 'static int replay_on(void)\n{', '!batch_ring_on()', 'CreateThread('),
]


def list_code(text):
    a = text.index('#define CPU_SURFACE_PENDING_MAX 64')
    b = text.index('/* Client thread. 1 when the renderer holds nothing', a)
    c = text.index('/* render_frame submitted every recorded draw. */', b)
    d = text.index('static void cpu_surface_service_ready(void) {', c)
    return text[a:b] + text[c:d]


def guards_ok(texts):
    for name, scope, guard, use in GUARDS:
        text = texts[name]
        start = text.find(scope)
        if start < 0:
            return f'{name}: no {scope!r}'
        body = text[start + len(scope):text.index('\n}\n', start) + 2]
        g, u = body.find(guard), body.find(use)
        if g < 0 or u < 0 or g > u:
            return f'{name}: {guard!r} does not stand before {use!r} in {scope!r}'
    return None


def compile_and_run(folder, name, code, env, compiler, msvc):
    d = folder / name
    d.mkdir(parents=True)
    src = d / 'test.c'
    src.write_text(HEAD_C + code + TEST_C, encoding='utf-8')
    exe = d / ('test.exe' if os.name == 'nt' else 'test')
    if msvc:
        command = [compiler, '/nologo', '/TC', '/std:c17', '/O2', '/W3', str(src),
                   '/Fe:' + str(exe), '/Fo' + str(d) + os.sep]
    else:
        command = [compiler, '-std=c17', '-O2', '-Wall', '-Wextra', '-Werror', '-Wno-unused-function',
                   str(src), '-o', str(exe)]
    built = subprocess.run(command, env=env, capture_output=True, text=True, timeout=120)
    if built.returncode:
        if name == 'real':
            raise SystemExit(f'FAIL {name}: does not compile\n{built.stdout}{built.stderr}')
        return built.returncode, 'does not compile'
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
    texts = {n: (VIDEO / n).read_text(encoding='utf-8') for n in (SURFACE, BACKEND)}
    problem = guards_ok(texts)
    if problem:
        raise SystemExit('FAIL ' + problem)
    code = list_code(texts[SURFACE])
    caught = 0
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        folder = Path(folder)
        status, out = compile_and_run(folder, 'real', code, env, compiler, msvc)
        if status or out != 'PASS':
            raise SystemExit(f'FAIL {out}')
        if args.mutants:
            for name, old, new in MUTANTS:
                if old not in code:
                    raise SystemExit(f'FAIL mutant {name}: its text is not there')
                status, out = compile_and_run(folder, name, code.replace(old, new), env, compiler, msvc)
                if not status or out == 'does not compile':
                    raise SystemExit(f'FAIL mutant {name} was not caught ({out})')
                caught += 1
            for file, scope, guard, use in GUARDS:
                at = texts[file].index(guard, texts[file].index(scope))
                if not guards_ok({**texts, file: texts[file][:at] + texts[file][at + len(guard):]}):
                    raise SystemExit(f'FAIL removed guard {guard!r} in {scope!r} was not caught')
                caught += 1
    print(f'PASS: pending list of two batches and the joins of the helper ({caught} mutants caught)')


if __name__ == '__main__':
    main()
