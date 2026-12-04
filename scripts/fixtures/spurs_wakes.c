/* Authored fixture for per-worker CV wakes, worker inline self-admission,
 * SPURS_SELF_PICK=0 opt-out, and SPU line-commit publication wakes. */
#define spu_workload_dispatch_async fixture_unbounded_dispatch
#include "thread_name.h"
#include "cellSpurs.c"
#undef spu_workload_dispatch_async
#include <assert.h>
#include <stdatomic.h>
#include <string.h>
#include "spu_coherency.h"

void spu_indirect_branch(spu_context*);
void spu_halt(spu_context*);
uint8_t* vm_base;
PPU_THREAD_LOCAL ppu_context* g_active_ctx;
uint32_t ppu_vm_size = 0x20000;
int g_resv_store_active;
uint32_t g_ww_lo, g_ww_hi, g_barrier_sync_watch;
uint32_t g_spu_image_src_ea, g_spu_image_ls_start, g_spu_image_span;
unsigned long long ps3_ms_now(void)
{
    LARGE_INTEGER n, f;
    QueryPerformanceCounter(&n);
    QueryPerformanceFrequency(&f);
    return (unsigned long long)(n.QuadPart * 1000 / f.QuadPart);
}
void ppu_resv_break_store(uint64_t ea) { (void)ea; }
void ps3_ww_report_inline(uint32_t a, uint64_t v, int w) { (void)a; (void)v; (void)w; }
void sys_event_queue_cancel_by_id(u32 id) { (void)id; }
void sys_event_queue_uncancel_by_id(u32 id) { (void)id; }
static void unexpected_api(const char* name)
{
    fprintf(stderr, "FAIL: unexpected out-of-scope API: %s\n", name);
    abort();
}
void spurs_taskset_init(uint32_t ea, uint32_t spurs, uint64_t args, uint32_t wid,
                        uint32_t size, uint32_t evf1, uint32_t evf2)
{ (void)ea; (void)spurs; (void)args; (void)wid; (void)size; (void)evf1; (void)evf2; unexpected_api("taskset init"); }
void spurs_taskset_add_task(uint32_t ea, uint32_t id, uint64_t elf, uint64_t context,
                            const uint32_t args[4], const uint32_t pattern[4])
{ (void)ea; (void)id; (void)elf; (void)context; (void)args; (void)pattern; unexpected_api("taskset add task"); }
int sys_event_queue_push_by_id(uint32_t id, uint64_t source, uint64_t a, uint64_t b, uint64_t c)
{ (void)id; (void)source; (void)a; (void)b; (void)c; unexpected_api("job-chain event push"); return -1; }
uint64_t spurs_pm_build_context(uint8_t* ls, uint32_t ea, uint32_t id, uint32_t a, uint32_t b)
{ (void)ls; (void)ea; (void)id; (void)a; (void)b; unexpected_api("taskset context build"); return 0; }
void ydkj_wake_all_event_flags(void) { unexpected_api("unrelated event-flag wake"); }
unsigned mainspin_watch_n(void) { unexpected_api("mainspin count"); return 0; }
unsigned mainspin_watch_at(int i) { (void)i; unexpected_api("mainspin record"); return 0; }
uint32_t spu_thread_register_phantom(void) { unexpected_api("phantom registration"); return 0; }
void spu_thread_publish_ctx(uint32_t tid, void* ctx) { (void)tid; (void)ctx; unexpected_api("phantom context publication"); }
int fixture_unbounded_dispatch(const uint8_t* pm, uint32_t size, uint32_t data, const uint32_t* task_arg)
{ (void)pm; (void)size; (void)data; (void)task_arg; unexpected_api("unowned legacy dispatch"); return -1; }

static atomic_uint one_shot_runs;
static atomic_uint burst_runs;
static const unsigned BURST_TARGET = 20;

static void one_shot_policy(spu_context* c)
{
    u32 ea = spu_ls_read32(c, 0x1C4);
    u32 lane = spu_ls_read32(c, 0x1C8);
    u32 wid = spu_ls_read32(c, 0x1DC);
    assert(lane == 0);
    spu_lockline_lock();
    vm_base[ea + SPURS_WKL_READY1 + wid] = 0;
    vm_base[ea + SPURS_WKL_STATE1 + wid] = 3;
    ef_line_end(ea);
    atomic_fetch_add(&one_shot_runs, 1);
    c->pc = SPURS_PM_EXIT_TO_KERNEL_LS;
    spu_indirect_branch(c);
}

static void burst_policy(spu_context* c)
{
    u32 ea = spu_ls_read32(c, 0x1C4);
    u32 wid = spu_ls_read32(c, 0x1DC);
    unsigned n = atomic_fetch_add(&burst_runs, 1) + 1;
    if (n >= BURST_TARGET) {
        spu_lockline_lock();
        vm_base[ea + SPURS_WKL_READY1 + wid] = 0;
        vm_base[ea + SPURS_WKL_STATE1 + wid] = 3;
        ef_line_end(ea);
    }
    c->pc = SPURS_PM_EXIT_TO_KERNEL_LS;
    spu_indirect_branch(c);
}

static void wait_for_count(atomic_uint* p, unsigned target, const char* what)
{
    const unsigned long long deadline = ps3_ms_now() + 4000;
    do {
        if (atomic_load(p) >= target) return;
        Sleep(1);
    } while (ps3_ms_now() < deadline);
    fprintf(stderr, "FAIL: timeout waiting for %s (got %u, want %u)\n",
            what, atomic_load(p), target);
    exit(1);
}

static void finalize_inst(u32 ea)
{
    const unsigned long long deadline = ps3_ms_now() + 4000;
    do {
        s32 rc = cellSpursFinalize((CellSpurs*)(uintptr_t)ea);
        if (!rc) return;
        assert((u32)rc == CELL_SPURS_CORE_ERROR_BUSY);
        Sleep(1);
    } while (ps3_ms_now() < deadline);
    fprintf(stderr, "FAIL: finalize timed out\n");
    exit(1);
}

static void register_pm(unsigned ea, unsigned byte, spu_lifted_entry_fn fn, int image)
{
    memset(vm_base + ea, byte, 16);
    spu_workload_register_img(spu_workload_fingerprint(vm_base + ea, 16),
                              fn, image, "spurs wakes fixture");
}

static void run_per_worker_wake(void)
{
    atomic_store(&one_shot_runs, 0);
    assert(cellSpursInitialize((CellSpurs*)0x1000, 4, 0, 0, 0) == 0);
    /* Wait until all four workers have entered their per-slot CV wait. */
    Sleep(25);
    __atomic_store_n(&s_spurs_idle_worker_wakes, 0, __ATOMIC_RELEASE);
    memset(vm_base + 0x8020, 0, 8);
    vm_base[0x8020] = 1; /* lane 0 only; lanes 1..3 remain idle */
    assert(cellSpursAddWorkload((CellSpurs*)0x1000, (u32*)0x8000,
                                (void*)0x9000, 16, 0, (u8*)0x8020, 1, 1) == 0);
    wait_for_count(&one_shot_runs, 1, "initial lane-0 dispatch");
    for (unsigned i = 1; i < 16; i++) {
        vm_write8(0x1000 + SPURS_WKL_STATE1, 2);
        assert(cellSpursReadyCountStore((CellSpurs*)0x1000, 0, 1) == 0);
        assert(cellSpursWakeUp((CellSpurs*)0x1000) == 0);
        wait_for_count(&one_shot_runs, i + 1, "repeated lane-0 dispatch");
    }
    Sleep(15);
    uint64_t idle_wakes = __atomic_load_n(&s_spurs_idle_worker_wakes, __ATOMIC_ACQUIRE);
    finalize_inst(0x1000);
    if (idle_wakes != 0) {
        fprintf(stderr, "FAIL: per-worker wake regression: idle worker woke %llu time(s)\n",
                (unsigned long long)idle_wakes);
        exit(1);
    }
    puts("PASS per-worker CV wake: 16 lane-0 dispatches caused 0 idle wakes on lanes 1..3");
}

static void run_self_pick(int expect_self_pick)
{
    atomic_store(&burst_runs, 0);
    __atomic_store_n(&s_spurs_self_picks, 0, __ATOMIC_RELEASE);
    assert(cellSpursInitialize((CellSpurs*)0x1000, 1, 0, 0, 0) == 0);
    assert(cellSpursAddWorkload((CellSpurs*)0x1000, (u32*)0x8000,
                                (void*)0x9100, 16, 0, NULL, 1, 1) == 0);
    assert(cellSpursReadyCountStore((CellSpurs*)0x1000, 0, 1) == 0);
    wait_for_count(&burst_runs, BURST_TARGET, "burst completion");
    uint64_t self_picks = __atomic_load_n(&s_spurs_self_picks, __ATOMIC_ACQUIRE);
    finalize_inst(0x1000);
    if (expect_self_pick) {
        if (self_picks < BURST_TARGET - 1) {
            fprintf(stderr, "FAIL: worker inline self-pick regression: self_picks=%llu (want >= %u)\n",
                    (unsigned long long)self_picks, BURST_TARGET - 1);
            exit(1);
        }
        printf("PASS worker inline self-pick: %u runs completed with %llu inline self-picks\n",
               BURST_TARGET, (unsigned long long)self_picks);
    } else {
        if (self_picks != 0) {
            fprintf(stderr, "FAIL: SPURS_SELF_PICK=0 opt-out ignored: self_picks=%llu\n",
                    (unsigned long long)self_picks);
            exit(1);
        }
        printf("PASS SPURS_SELF_PICK=0 opt-out: %u runs completed with 0 inline self-picks\n",
               BURST_TARGET);
    }
}

static void run_notify_line_commit(void)
{
    extern void (*g_spu_line_commit_hook)(uint32_t);
    assert(cellSpursInitialize((CellSpurs*)0x1000, 1, 0, 0, 0) == 0);
    if (g_spu_line_commit_hook != spurs_commit_hook) {
        fprintf(stderr, "FAIL: line-commit wake hook missing\n");
        finalize_inst(0x1000);
        exit(1);
    }
    struct SpursInst* si = spurs_inst_find(0x1000);
    assert(si != NULL);
    /* Hold si->lock while invoking the hook: spurs_line_committed must NOT
     * acquire si->lock, and must increment si->kicks for the matching line. */
    AcquireSRWLockExclusive(&si->lock);
    __atomic_store_n(&si->kicks, 0, __ATOMIC_RELEASE);
    g_spu_line_commit_hook(0x5000u & ~127u); /* unrelated line */
    u32 kicks_unrelated = __atomic_load_n(&si->kicks, __ATOMIC_ACQUIRE);
    g_spu_line_commit_hook(0x1000u & ~127u); /* SPURS request line */
    u32 kicks_matching = __atomic_load_n(&si->kicks, __ATOMIC_ACQUIRE);
    ReleaseSRWLockExclusive(&si->lock);
    finalize_inst(0x1000);
    if (kicks_unrelated != 0 || kicks_matching != 1) {
        fprintf(stderr, "FAIL: line-commit wake failed: unrelated=%u matching=%u\n",
                kicks_unrelated, kicks_matching);
        exit(1);
    }
    puts("PASS SPU line-commit wake: lock-free kick on matching request line only");
}

int main(int argc, char** argv)
{
    const char* mode = argc > 1 ? argv[1] : "default";
    vm_base = VirtualAlloc(NULL, 0x50000000ull, MEM_RESERVE, PAGE_READWRITE);
    assert(vm_base);
    assert(VirtualAlloc(vm_base, ppu_vm_size, MEM_COMMIT, PAGE_READWRITE));
    assert(VirtualAlloc(vm_base + 0x4023F000, 0x1000, MEM_COMMIT, PAGE_READWRITE));
    register_pm(0x9000, 0x11, one_shot_policy, 77);
    register_pm(0x9100, 0x22, burst_policy, 78);

    if (!strcmp(mode, "default")) {
        run_per_worker_wake();
        run_self_pick(1);
    } else if (!strcmp(mode, "no-self-pick")) {
        run_self_pick(0);
    } else if (!strcmp(mode, "notify")) {
        run_notify_line_commit();
    } else {
        fprintf(stderr, "FAIL: unknown mode: %s\n", mode);
        return 2;
    }

    assert(VirtualFree(vm_base, 0, MEM_RELEASE));
    return 0;
}
