/* Authored fixture for PS3RECOMP_SPU_SIGNAL_POLL_MS and wall-time WAIT_SIGNAL
 * polling/drain in vendor/ps3recomp/runtime/spu/spu_workload.c. */
#include "spu_workload.c"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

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
void spurs_ef_set_from_spu(uint32_t flag_ea, uint16_t bits) { (void)flag_ea; (void)bits; }
uint32_t g_ydkj_real_spurs_ea, g_ydkj_real_taskset_ea;
void ydkj_wake_all_event_flags(void) {}
unsigned mainspin_watch_n(void) { return 0; }
unsigned mainspin_watch_at(int i) { (void)i; return 0; }
uint32_t spu_thread_register_phantom(void) { return 0; }
void spu_thread_publish_ctx(uint32_t tid, void* ctx) { (void)tid; (void)ctx; }
uint64_t spurs_pm_build_context(uint8_t* ls, uint32_t ea, uint32_t id, uint32_t a, uint32_t b)
{ (void)ls; (void)ea; (void)id; (void)a; (void)b; return 0; }

static const uint32_t TASKSET_EA = 0x10000u;
static const uint32_t TASK_ID = 3u;

/* Simulate a missed CV signal: sleep 15 ms, then set CSTS_SIGNALLED directly
 * in guest memory without calling spu_taskset_signal_task (no CV wake). */
static DWORD WINAPI missed_wake_signaler(LPVOID unused)
{
    (void)unused;
    Sleep(15);
    ts_lock();
    spurs_bitset_set(TASKSET_EA + CSTS_SIGNALLED, TASK_ID);
    ts_unlock();
    return 0;
}

int main(int argc, char** argv)
{
    const char* mode = argc > 1 ? argv[1] : "poll-ms";
    if (!strcmp(mode, "poll-ms")) {
        printf("poll_ms=%d\n", spu_wait_signal_poll_ms());
        return 0;
    }

    vm_base = VirtualAlloc(NULL, 0x20000, MEM_RESERVE | MEM_COMMIT, PAGE_READWRITE);
    assert(vm_base);
    memset(vm_base + TASKSET_EA, 0, 0x200);

    if (!strcmp(mode, "missed-wake")) {
        HANDLE h = CreateThread(NULL, 0, missed_wake_signaler, NULL, 0, NULL);
        assert(h != NULL);
        unsigned long long t0 = ps3_ms_now();
        int rc = spu_taskset_wait_signal(TASKSET_EA, TASK_ID);
        unsigned long long elapsed = ps3_ms_now() - t0;
        WaitForSingleObject(h, INFINITE);
        CloseHandle(h);
        int cleared = !spurs_bitset_test(TASKSET_EA + CSTS_SIGNALLED, TASK_ID);
        printf("rc=%d elapsed_ms=%llu cleared=%d\n", rc, elapsed, cleared);
    } else if (!strcmp(mode, "drain")) {
        unsigned long long t0 = ps3_ms_now();
        int rc = spu_taskset_wait_signal(TASKSET_EA, TASK_ID);
        unsigned long long elapsed = ps3_ms_now() - t0;
        printf("rc=%d elapsed_ms=%llu\n", rc, elapsed);
    } else {
        fprintf(stderr, "FAIL: unknown mode: %s\n", mode);
        return 2;
    }

    VirtualFree(vm_base, 0, MEM_RELEASE);
    return 0;
}
