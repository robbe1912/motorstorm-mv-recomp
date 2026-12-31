"""Check the helper thread of the D3D12 renderer (RSX_REPLAY_THREAD).

The render thread records one batch while the helper turns the batch before it
into D3D12 commands. The pending list, which tells client threads what is not
submitted yet, then holds the targets of both batches. The test runs the list
code of rsx_cpu_surface.inc against a plain model, with random draws, reads and
hand-overs, and fails when
  - a read misses a target that is not submitted yet;
  - a target of the submitted batch stays in the list;
  - an overflow of one batch is lost or outlives that batch.
It tries which captures leave the helper on: those of the display picture alone.
It also checks that every path that needs the batch submitted ends the helper's
batch first, and that the helper reads no texture state of the next batch.
A second program runs the helper itself with stand-ins for the drawing: it hands
batches over, ends the helper as the shutdown does, starts a second one, and
lets a start fail. The thread has to end, and each handle has to be closed.
--mutants breaks each rule and expects a failure.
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
static void cpu_surface_extent_changed(void) {}   /* check_cpu_surface_near.py has that part */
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
static int captures(void)
{
    REQUIRE(replay_capture_ok(NULL, NULL, NULL) && replay_capture_ok(NULL, "1", "0x1000"));   /* no capture */
    REQUIRE(replay_capture_ok("1:420:45", "1", NULL));
    REQUIRE(!replay_capture_ok("1:420:45", NULL, NULL) && !replay_capture_ok("1:420:45", "0", NULL));
    REQUIRE(!replay_capture_ok("1:420:45", "1", "0x1000"));
    return 0;
}
int main(void)
{
    static const uint32_t targets[] = {3, 20, 40, 70};
    (void)s_cpu_surface_prompt;
    if (captures()) return 1;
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
    ('overflow-not-noted', 'count==CPU_SURFACE_PENDING_MAX){s_cpu_surface_pending_overflow_new=1;', 'count==CPU_SURFACE_PENDING_MAX){'),
    ('hint-in-the-other-batch', 'hit<count && hit>=s_cpu_surface_pending_split && ', 'hit<count && '),
    ('split-stays', '    s_cpu_surface_pending_split=0;\n', ''),
    ('split-not-set', '    s_cpu_surface_pending_split=cpu_surface_view_load(&s_cpu_surface_pending_count);\n', ''),
    ('whole-capture', 'picture_only && !strcmp(picture_only, "1") && ', '(void)picture_only, '),   # the parameter stays read: -Wextra of Linux
    ('picture-switch-off', '!strcmp(picture_only, "1")', '1'),
    ('button-capture', ' && !button', ' && ((void)button, 1)'),
    ('no-capture', '!capture || ', '((void)capture, 0) || '),
    ('recorded-bit', 'cpu_surface_view_recorded(count>split || s_cpu_surface_pending_overflow_new);', 'cpu_surface_view_recorded(0);'),
]

# A use of submitted work, and the call that has to stand before it.
GUARDS = [
    (BACKEND, 'static int wait_for_gpu(void)\n{', 'replay_join();', '->Signal('),
    (BACKEND, 'static void batch_ring_wait(u64 batch)\n{', 'replay_join();', 'rsx_batch_ring_poll('),
    (BACKEND, 'static void batch_ring_settle(void)\n{', 'replay_join();', 's_ring.submitted'),
    (BACKEND, 'static void render_frame(void)\n{', 'replay_join();', 's_d3d.draw_count'),
    # The end of a batch takes only the closed entries out of the list.
    (BACKEND, 'static void render_frame(void)\n{', 'cpu_surface_batch_closed();', 'render_frame_finish();'),
    (BACKEND, 'static void cpu_surface_flush_recorded(int at_pump)\n{', 'replay_poll(s_cpu_surface_head != NULL);', 'cpu_surface_flush_wanted('),
    # Only the render thread ends a batch.
    (BACKEND, 'static void replay_join(void)\n{', 'GetCurrentThreadId() != s_replay.owner', 'replay_end();'),
    (BACKEND, 'static void replay_poll(int wanted)\n{', 'GetCurrentThreadId() != s_replay.owner', 'replay_end();'),
    (BACKEND, 'static void replay_start(const replay_batch* batch)\n{', 's_replay.owner = GetCurrentThreadId();', 'SetEvent(s_replay.go)'),
    (BACKEND, 'void rsx_d3d12_backend_present(void)\n{', 'replay_join();', '}'),
    # The shutdown ends the batch, then the helper, and only then what the helper uses.
    (BACKEND, 'void rsx_d3d12_backend_shutdown(void)\n{', 'replay_join();', 'replay_stop();'),
    (BACKEND, 'void rsx_d3d12_backend_shutdown(void)\n{', 'replay_stop();', 'cpu_surface_shutdown();'),
    (SURFACE, 'static void cpu_surface_copy(OffRT *r) {', 'replay_join();', 'gpu_generation'),
    (SURFACE, 'static void cpu_surface_read(u32 address,u32 bytes) {', 'replay_join();', 's_cpu_surface_recording'),
    (SURFACE, 'static void cpu_surface_write(u32 address,u32 bytes) {', 'replay_join();', 'gpu_generation'),
    (SURFACE, 'static void cpu_surface_forget(u32 address,u32 bytes) {', 'replay_join();', 's_cpu_surface_recording'),
    (SURFACE, 'static void cpu_surface_write_request(u32 address,u32 bytes,void *opaque) {', 'replay_join();', 's_cpu_surface_recording'),
    # The client threads must not see a surface as current while the helper records a write to it.
    (BACKEND, 'static void replay_start(const replay_batch* batch)\n{', 'cpu_surface_written(', 'SetEvent(s_replay.go)'),
    # The statistics and capture switches keep the pass inline.
    (BACKEND, 'static int replay_take(void)\n{', '!s_draw_pso[d].resolved', 'return 1;'),
    (BACKEND, 'static int replay_on(void)\n{', '!batch_ring_on()', 'CreateThread('),
    (BACKEND, 'static int replay_on(void)\n{', '!replay_capture_ok(getenv("RSX_CAP"), getenv("RSX_CAP_BACKBUFFER_ONLY"), getenv("RSX_CAP_PAD_MASK"))', 'CreateThread('),
    (BACKEND, 'static int replay_on(void)\n{', '"RSX_CAP_ARM_FILE"', 'CreateThread('),
    # A capture is a step of the third part, before the present. The helper has ended there.
    (BACKEND, 'static void render_frame_finish(void)\n{', 'rsx_capture_frame(', '->Present('),
]


# The helper has the batch. These change while the render thread records the next one.
NOT_FOR_THE_HELPER = [
    ('static void replay_vp_pass(const replay_batch* B)\n{', 's_d3d.tex_ready'),
    ('static void replay_vp_pass(const replay_batch* B)\n{', 's_d3d.tex_skipped'),
    ('static ID3D12PipelineState* vp_select_draw_pso(', 's_d3d.tex_'),
]

WORKER_HEAD_C = r"""
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifdef _WIN32
#include <windows.h>
#include <immintrin.h>
#else
#include "win32_compat.h"
#define _mm_pause() ((void)0)
#endif
typedef uint32_t u32;
typedef uint64_t u64;
#define MAX_DRAWS 256u
typedef struct { size_t ptr; } D3D12_CPU_DESCRIPTOR_HANDLE;
typedef struct { int is_vp, is_clear; u32 rt_off, rt_mrt[3]; } D3D12DrawRecord;
static struct { D3D12DrawRecord draws[MAX_DRAWS]; u32 draw_count; int vp_ready, dump_frames_left; } s_d3d;
static struct { int resolved; u64 evict_gen; void* pso; } s_draw_pso[MAX_DRAWS];
static u64 s_vp_fp_evictions;
static int s_present_this_frame;
static const char* rsx_env_once(const char* name) { return !strcmp(name, "RSX_REPLAY_THREAD") ? "1" : NULL; }
static int batch_ring_on(void) { return 1; }
static int gpu_scale_on(void) { return 0; }
static int perf_on(void) { return 0; }
static int phase_on(void) { return 0; }
static int phase_draw_csv_on(void) { return 0; }
static int off_rt_find(u32 off) { return (int)off; }
static int s_written;
static void cpu_surface_written(int primary, const int secondary[3]) { (void)primary; (void)secondary; s_written++; }
void* cellGcm_fifo_kick_event(void) { return NULL; }

/* The calls of the system, counted. The end of the helper may take 3 s, and a batch the 2 s of replay_join. */
static int s_opened, s_closed, s_refuse;
static _Atomic int s_ended;
static HANDLE s_thread;
static LPTHREAD_START_ROUTINE s_routine;
static DWORD WINAPI counted_routine(LPVOID argument) { const DWORD r = s_routine(argument); atomic_fetch_add(&s_ended, 1); return r; }
static HANDLE counted_thread(void* sa, size_t stack, LPTHREAD_START_ROUTINE routine, LPVOID argument, DWORD flags, DWORD* id)
{
    (void)sa;
    if (s_refuse) return NULL;
    s_routine = routine; s_opened++;
    return s_thread = CreateThread(NULL, stack, counted_routine, argument, flags, id);
}
static HANDLE counted_event(void* sa, BOOL manual, BOOL set, LPCSTR name) { (void)sa; s_opened++; return CreateEventA(NULL, manual, set, name); }
static BOOL counted_close(HANDLE h) { s_closed++; if (h == s_thread) s_thread = NULL; return CloseHandle(h); }
static DWORD limited_wait(HANDLE h, DWORD ms)
{
    const int end = h == s_thread;
    const DWORD r = WaitForSingleObject(h, end ? 3000 : ms);
    if (r != WAIT_OBJECT_0 && (end || ms != INFINITE)) { printf(end ? "the helper does not end\n" : "the helper has lost the batch\n"); fflush(stdout); _Exit(1); }
    return r;
}
#define CreateThread counted_thread
#define CreateEventA counted_event
#define CloseHandle counted_close
#define WaitForSingleObject limited_wait
"""

WORKER_TEST_C = r"""
#define REQUIRE(x) do { if (!(x)) { printf("line %d: %s\n", __LINE__, #x); fflush(stdout); _Exit(1); } } while (0)
static DWORD s_main, s_pass_thread;
static u32 s_pass_count;
static int s_pass_atlas, s_passes, s_finished;
static void replay_vp_pass(const replay_batch* B)
{
    s_pass_thread = GetCurrentThreadId(); s_pass_count = B->count; s_pass_atlas = B->atlas; s_passes++;
}
static void render_frame_finish(void) { s_finished++; REQUIRE(GetCurrentThreadId() == s_main && !replay_in_flight()); }
static void hand_over(u32 count, int atlas)
{
    const int passes = s_passes, finished = s_finished;
    s_d3d.draw_count = count;
    REQUIRE(replay_take() == 1);
    D3D12_CPU_DESCRIPTOR_HANDLE none = {0};
    const replay_batch batch = {s_d3d.draws, count, 0, none, 1, atlas};
    replay_start(&batch);
    replay_join();
    REQUIRE(s_passes == passes + 1 && s_finished == finished + 1);
    REQUIRE(s_pass_thread != s_main && s_pass_count == count && s_pass_atlas == atlas);
}
int main(void)
{
    s_main = GetCurrentThreadId();
    s_d3d.vp_ready = 1;
    for (u32 d = 0; d < MAX_DRAWS; d++) { s_d3d.draws[d].is_vp = 1; s_draw_pso[d].resolved = 1; s_draw_pso[d].pso = &s_d3d; }
    for (int run = 1; run <= 2; run++) {                       /* a second start of the backend has a second helper */
        for (int i = 0; i < 20; i++) hand_over(64u + (u32)i, i & 1);
        REQUIRE(s_opened == 3 * run && atomic_load(&s_ended) == run - 1);
        replay_join();
        replay_stop();
        REQUIRE(atomic_load(&s_ended) == run && s_closed == s_opened && !replay_in_flight());
        replay_stop();                                         /* nothing is left to end */
        REQUIRE(s_closed == s_opened);
    }
    s_refuse = 1;
    s_d3d.draw_count = 100;
    REQUIRE(replay_take() == 0 && s_opened == 8 && s_closed == 8);
    REQUIRE(replay_take() == 0 && s_opened == 8);              /* one attempt, not one for each batch */
    REQUIRE(s_written > 0);
    printf("PASS\n");
    fflush(stdout);
    _Exit(0);
}
"""
WORKER_MUTANTS = [
    ('helper-stays', '        if (atomic_load_explicit(&s_replay.stop, memory_order_acquire)) return 0;\n', ''),
    ('no-end-signal', '        atomic_store_explicit(&s_replay.stop, 1, memory_order_release);\n', ''),
    ('thread-handle-stays', '        CloseHandle(s_replay.thread);\n', ''),
    ('event-stays', '    if (s_replay.done) CloseHandle(s_replay.done);\n', ''),
    ('failed-start-keeps-events', 'replay_stop(); s_replay.on = -1; return 0;', 's_replay.on = -1; return 0;'),
    ('failed-start-again-and-again', 'replay_stop(); s_replay.on = -1; return 0;', 'replay_stop(); return 0;'),
    ('no-second-helper', '    s_replay.on = 0;\n', ''),
    ('second-helper-ends-at-once', '    atomic_store_explicit(&s_replay.stop, 0, memory_order_relaxed);\n', ''),
]


def worker_code(text):
    start = text.index('typedef struct {\n    D3D12DrawRecord* draws;')
    last = text.index('static void replay_start(const replay_batch* batch)\n{', start)
    return text[start:text.index('\n}\n', last) + 3]


def capture_code(text):
    start = text.index('static int replay_capture_ok(')
    return text[start:text.index('\n}\n', start) + 3]


def list_code(text):
    a = text.index('#define CPU_SURFACE_PENDING_MAX 64')
    near = text.index('/* One step of the scan of cpu_surface_near_find', a)
    b = text.index('/* Client thread. 1 when the renderer holds nothing', near)
    c = text.index('/* render_frame submitted every recorded draw. */', b)
    d = text.index('static void cpu_surface_service_ready(void) {', c)
    return text[a:near] + text[c:d]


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
    text = texts[BACKEND]
    for scope, state in NOT_FOR_THE_HELPER:
        start = text.find(scope)
        if start < 0 or state in text[start:text.index('\n}\n', start)]:
            return f'{BACKEND}: {scope!r} is not there or reads {state!r} of the next batch'
    return None


def compile_and_run(folder, name, code, env, compiler, msvc, worker=False):
    d = folder / name
    d.mkdir(parents=True)
    src = d / 'test.c'
    src.write_text(WORKER_HEAD_C + code + WORKER_TEST_C if worker else HEAD_C + code + TEST_C, encoding='utf-8')
    exe = d / ('test.exe' if os.name == 'nt' else 'test')
    if msvc:
        command = [compiler, '/nologo', '/TC', '/std:c17', '/O2', '/W3', str(src),
                   '/Fe:' + str(exe), '/Fo' + str(d) + os.sep]
    else:
        command = [compiler, '-std=c17', '-O2', '-Wall', '-Wextra', '-Werror', '-Wno-unused-function',
                   str(src), '-o', str(exe)]
        if worker:
            platform = ROOT / 'vendor/ps3recomp/runtime/platform'
            command[4:7] = ['-D_GNU_SOURCE', '-pthread', '-w', f'-I{platform}', str(platform / 'win32_compat.c')]
    built = subprocess.run(command, env=env, capture_output=True, text=True, timeout=120)
    if built.returncode:
        if name.startswith('real'):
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
    code = list_code(texts[SURFACE]) + capture_code(texts[BACKEND])
    caught = 0
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        folder = Path(folder)
        status, out = compile_and_run(folder, 'real', code, env, compiler, msvc)
        if status or out != 'PASS':
            raise SystemExit(f'FAIL {out}')
        worker = worker_code(texts[BACKEND])
        status, out = compile_and_run(folder, 'real-worker', worker, env, compiler, msvc, worker=True)
        if status or out != 'PASS':
            raise SystemExit(f'FAIL the helper: {out}')
        if args.mutants:
            for name, old, new in MUTANTS:
                if old not in code:
                    raise SystemExit(f'FAIL mutant {name}: its text is not there')
                status, out = compile_and_run(folder, name, code.replace(old, new), env, compiler, msvc)
                if not status or out == 'does not compile':
                    raise SystemExit(f'FAIL mutant {name} was not caught ({out})')
                caught += 1
            for name, old, new in WORKER_MUTANTS:
                if worker.count(old) != 1:
                    raise SystemExit(f'FAIL mutant {name}: its text is not there once')
                status, out = compile_and_run(folder, name, worker.replace(old, new), env, compiler, msvc, worker=True)
                if not status or out == 'does not compile':
                    raise SystemExit(f'FAIL mutant {name} was not caught ({out})')
                caught += 1
            for scope, state in NOT_FOR_THE_HELPER:
                at = texts[BACKEND].index('{', texts[BACKEND].index(scope)) + 1
                if not guards_ok({**texts, BACKEND: texts[BACKEND][:at] + f' (void){state}ready;' + texts[BACKEND][at:]}):
                    raise SystemExit(f'FAIL a read of {state!r} in {scope!r} was not caught')
                caught += 1
            for file, scope, guard, use in GUARDS:
                at = texts[file].index(guard, texts[file].index(scope))
                if not guards_ok({**texts, file: texts[file][:at] + texts[file][at + len(guard):]}):
                    raise SystemExit(f'FAIL removed guard {guard!r} in {scope!r} was not caught')
                caught += 1
    print(f'PASS: pending list of two batches, the start and the end of the helper, its joins and its captures ({caught} mutants caught)')


if __name__ == '__main__':
    main()
