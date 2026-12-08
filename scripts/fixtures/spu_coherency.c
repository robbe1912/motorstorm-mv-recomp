/*
 * Fixture for scripts/check_spu_coherency.py.
 * Exercises the vendored spu_coherency.c and cellSync.c with real host threads
 * and checks game-only exports, the 32-slot active-mask directory, overflow,
 * spu_coh_clear_resv, lazy clear, and cellSyncMutex contention.
 */

#include "../spu_coherency.c"
#include "../../ppu/ppu_memory.h"

#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifdef _WIN32
#include <windows.h>
#else
#include <pthread.h>
#include <time.h>
#endif

#ifdef SPU_COH_TEST_HOOK_PAUSE
static atomic_uint g_sync_pauses;
static inline void test_sync_pause_hook(void)
{
    atomic_fetch_add_explicit(&g_sync_pauses, 1u, memory_order_relaxed);
#if defined(_WIN32)
    YieldProcessor();
#elif defined(__x86_64__) || defined(__i386__)
    __builtin_ia32_pause();
#elif defined(__aarch64__)
    __asm__ __volatile__("yield" ::: "memory");
#endif
}
#define SYNC_PAUSE() test_sync_pause_hook()
#endif

#include "../../../libs/sync/cellSync.c"

static uint8_t g_guest_mem[1024 * 1024];
uint8_t* vm_base = g_guest_mem;
uintptr_t vm_base_addr = (uintptr_t)g_guest_mem;
uint32_t g_ww_lo = 0;
uint32_t g_ww_hi = 0;
void ps3_ww_report_inline(uint32_t addr, uint64_t val, int width)
{
    (void)addr;
    (void)val;
    (void)width;
}
uint32_t sysmem_spu_alias_fixup(uint32_t addr) { return addr; }
int g_resv_store_active = 0;
void ppu_resv_break_store(uint64_t ea) { (void)ea; }

static int g_wakes = 0;
static spu_context* g_last_woken = NULL;
void spu_ch_wake(spu_context* ctx)
{
    g_wakes++;
    g_last_woken = ctx;
}

static int g_pass = 0;
static int g_fail = 0;
static const char* g_test = "";

#define TEST(name) do { g_test = (name); } while (0)
#define CHECK(cond) do {                                                \
    if (cond) { g_pass++; } else {                                      \
        g_fail++;                                                       \
        fprintf(stderr, "FAIL: %s (line %d): %s\n",                     \
                g_test, __LINE__, #cond);                               \
    }                                                                   \
} while (0)

#define LINE_A         0x00010000u
#define LINE_B         0x00010080u
#define LINE_C         0x00020000u
#define SYNC_MUTEX_EA  0x00080000u
#define CONTEND_THREADS 4
#define CONTEND_ITERS   5000

static void spu_reset(spu_context* c, uint32_t id)
{
    memset(c, 0, sizeof(*c));
    c->spu_id = id;
    c->image_id = (int)id;
}

static void spu_getllar(spu_context* c, uint32_t ea)
{
    ea &= ~127u;
    spu_lockline_lock();
    memcpy(c->resv_line, g_guest_mem + ea, 128);
    c->resv_ea = ea;
    c->resv_valid = 1;
    spu_coh_reserve(c, ea);
    spu_lockline_unlock();
}

static uint32_t g_mark_calls = 0;
static uint32_t g_last_mark_page = 0;
static void test_mark_hook(uint32_t page)
{
    g_mark_calls++;
    g_last_mark_page = page;
}

static void test_exports_and_alignment(void)
{
    spu_context a;
    spu_reset(&a, 0);

    TEST("g_lockline is 64-byte aligned");
    CHECK((((uintptr_t)&g_lockline) & 63u) == 0u);

    TEST("game exports start unarmed and report mark hook");
    CHECK(g_spu_coh_armed == 0);
    CHECK(spu_coh_is_reserved(LINE_A) == 0);
    CHECK(spu_coh_bitmap_test(LINE_A) == 0);

    spu_getllar(&a, LINE_A);
    CHECK(g_spu_coh_armed == 1);
    CHECK(spu_coh_is_reserved(LINE_A) == 1);
    CHECK(spu_coh_bitmap_test(LINE_A + 64u) == 1);
    CHECK(spu_coh_bitmap_test(LINE_B) == 0);

    g_mark_calls = 0;
    g_last_mark_page = 0;
    spu_coh_set_mark_hook(test_mark_hook);
    CHECK(g_mark_calls == 1u);
    CHECK(g_last_mark_page == (LINE_A >> 12));

    spu_getllar(&a, LINE_C);
    CHECK(g_mark_calls == 2u);
    CHECK(g_last_mark_page == (LINE_C >> 12));

    spu_coh_set_mark_hook(NULL);
    spu_coh_unregister(&a);
    CHECK(s_coh_active_mask == 0u);
}

static void test_directory_and_clear(void)
{
    spu_context a;
    spu_context b;
    spu_reset(&a, 0);
    spu_reset(&b, 1);

    TEST("0 active reservations fast exit wakes nothing");
    CHECK(s_coh_active_mask == 0u);
    CHECK(s_coh_overflow == NULL);
    g_wakes = 0;
    unsigned long raised_before = g_spu_lr_raise;
    spu_lockline_lock();
    spu_coh_notify_write(LINE_A);
    spu_coh_notify_write_except(LINE_A, &a);
    spu_lockline_unlock();
    CHECK(g_wakes == 0);
    CHECK(g_spu_lr_raise == raised_before);

    TEST("spu_coh_clear_resv clears active bit so notify does not touch ctx");
    spu_getllar(&a, LINE_A);
    CHECK(s_coh_active_mask != 0u);
    spu_lockline_lock();
    spu_coh_clear_resv(&a);
    CHECK(s_coh_active_mask == 0u);
    g_wakes = 0;
    spu_coh_notify_write(LINE_A);
    spu_lockline_unlock();
    CHECK(g_wakes == 0);
    CHECK(a.resv_valid == 1);
    CHECK(a.event_status == 0u);

    TEST("lazy clear drops active bit when resv_valid is cleared without clear_resv");
    spu_getllar(&a, LINE_A);
    CHECK(s_coh_active_mask != 0u);
    a.resv_valid = 0;
    g_wakes = 0;
    spu_lockline_lock();
    spu_coh_notify_write(LINE_A);
    CHECK(s_coh_active_mask == 0u);
    a.resv_valid = 1;
    spu_coh_notify_write(LINE_A);
    spu_lockline_unlock();
    CHECK(g_wakes == 0);
    CHECK(a.resv_valid == 1);
    CHECK(a.event_status == 0u);

    TEST("lazy clear also works inside notify_write_except");
    spu_getllar(&a, LINE_A);
    a.resv_valid = 0;
    g_wakes = 0;
    spu_lockline_lock();
    spu_coh_notify_write_except(LINE_A, &b);
    CHECK(s_coh_active_mask == 0u);
    spu_lockline_unlock();
    CHECK(g_wakes == 0);

    TEST("spu_coh_unregister clears active mask bit");
    spu_getllar(&a, LINE_A);
    CHECK(s_coh_active_mask != 0u);
    spu_coh_unregister(&a);
    CHECK(s_coh_active_mask == 0u);
}

static void test_32_slots_and_notify_except(void)
{
    enum { N = SPU_COH_MAX_CTX };
    spu_context* c = (spu_context*)calloc(N, sizeof(*c));
    CHECK(c != NULL);
    for (unsigned i = 0; i < N; ++i) spu_reset(&c[i], i);

    TEST("notify_write_except preserves self active bit and wakes peer");
    spu_getllar(&c[0], LINE_A);
    spu_getllar(&c[1], LINE_A);
    spu_getllar(&c[2], LINE_B);
    g_wakes = 0;
    unsigned long raised_before = g_spu_lr_raise;
    spu_lockline_lock();
    spu_coh_notify_write_except(LINE_A, &c[0]);
    spu_lockline_unlock();
    CHECK(g_wakes == 1);
    CHECK(g_last_woken == &c[1]);
    CHECK(g_spu_lr_raise == raised_before + 1);
    CHECK(c[1].resv_valid == 0);
    CHECK((c[1].event_status & SPU_EVENT_LR) == SPU_EVENT_LR);
    CHECK(c[0].resv_valid == 1);
    CHECK(c[0].event_status == 0u);
    CHECK(c[2].resv_valid == 1);
    spu_lockline_lock();
    spu_coh_notify_write(LINE_A);
    spu_lockline_unlock();
    CHECK(g_wakes == 2);
    CHECK(c[0].resv_valid == 0);
    CHECK((c[0].event_status & SPU_EVENT_LR) == SPU_EVENT_LR);
    spu_coh_unregister(&c[2]);
    spu_coh_unregister(&c[1]);
    spu_coh_unregister(&c[0]);
    CHECK(s_coh_active_mask == 0u);

    TEST("32 contexts on distinct lines wake only the matching context");
    for (unsigned i = 0; i < N; ++i) {
        c[i].event_status = 0;
        spu_getllar(&c[i], 0x00050000u + i * 128u);
    }
    CHECK(s_coh_active_mask == 0xFFFFFFFFu);
    CHECK(s_coh_overflow == NULL);
    g_wakes = 0;
    raised_before = g_spu_lr_raise;
    spu_lockline_lock();
    spu_coh_notify_write(0x00050000u + 19u * 128u + 8u);
    spu_lockline_unlock();
    CHECK(g_wakes == 1);
    CHECK(g_spu_lr_raise == raised_before + 1);
    for (unsigned i = 0; i < N; ++i) {
        if (i == 19u) {
            CHECK(c[i].resv_valid == 0);
            CHECK((c[i].event_status & SPU_EVENT_LR) == SPU_EVENT_LR);
        } else {
            CHECK(c[i].resv_valid == 1);
            CHECK(c[i].event_status == 0u);
        }
    }

    TEST("32 contexts on shared lines wake only the matching group");
    for (unsigned i = 0; i < N; ++i) {
        c[i].event_status = 0;
        spu_getllar(&c[i], (i & 1u) ? LINE_B : LINE_A);
    }
    g_wakes = 0;
    spu_lockline_lock();
    spu_coh_notify_write(LINE_A + 32u);
    spu_lockline_unlock();
    CHECK(g_wakes == N / 2);
    for (unsigned i = 0; i < N; ++i) {
        if ((i & 1u) == 0u) {
            CHECK(c[i].resv_valid == 0);
            CHECK((c[i].event_status & SPU_EVENT_LR) == SPU_EVENT_LR);
        } else {
            CHECK(c[i].resv_valid == 1);
            CHECK(c[i].event_status == 0u);
        }
    }

    for (unsigned i = 0; i < N; ++i) spu_coh_unregister(&c[i]);
    CHECK(s_coh_active_mask == 0u);
    free(c);
}

static void test_overflow_40_contexts(void)
{
    enum { N = 40 };
    spu_context* c = (spu_context*)calloc(N, sizeof(*c));
    CHECK(c != NULL);
    for (unsigned i = 0; i < N; ++i) {
        spu_reset(&c[i], i);
        spu_getllar(&c[i], LINE_A);
    }
    CHECK(s_coh_overflow != NULL);

    TEST("notify_write_except with 40 contexts leaves overflow self intact");
    g_wakes = 0;
    spu_lockline_lock();
    spu_coh_notify_write_except(LINE_A, &c[35]);
    spu_lockline_unlock();
    CHECK(g_wakes == N - 1);
    CHECK(c[35].resv_valid == 1);
    CHECK(c[35].event_status == 0u);
    g_wakes = 0;
    spu_lockline_lock();
    spu_coh_notify_write(LINE_A);
    spu_lockline_unlock();
    CHECK(g_wakes == 1);
    CHECK(c[35].resv_valid == 0);

    TEST("notify_write wakes all 40 contexts including overflow");
    for (unsigned i = 0; i < N; ++i) {
        c[i].event_status = 0;
        spu_getllar(&c[i], LINE_B);
    }
    g_wakes = 0;
    spu_lockline_lock();
    spu_coh_notify_write(LINE_B + 4u);
    spu_lockline_unlock();
    CHECK(g_wakes == N);
    for (unsigned i = 0; i < N; ++i) {
        CHECK(c[i].resv_valid == 0);
        CHECK((c[i].event_status & SPU_EVENT_LR) == SPU_EVENT_LR);
    }

    TEST("unregister removes overflow contexts selectively");
    for (unsigned i = 0; i < N; ++i) {
        c[i].event_status = 0;
        spu_getllar(&c[i], LINE_C);
    }
    for (unsigned i = 32; i < 36; ++i) spu_coh_unregister(&c[i]);
    g_wakes = 0;
    spu_lockline_lock();
    spu_coh_notify_write(LINE_C);
    spu_lockline_unlock();
    CHECK(g_wakes == N - 4);

    TEST("forget_range clears both inline slots and overflow list");
    for (unsigned i = 0; i < N; ++i) {
        c[i].event_status = 0;
        spu_getllar(&c[i], LINE_A);
    }
    spu_coh_forget_range((uintptr_t)c, (uintptr_t)(c + N));
    CHECK(s_coh_active_mask == 0u);
    CHECK(s_coh_overflow == NULL);
    free(c);
    g_wakes = 0;
    spu_lockline_lock();
    spu_coh_notify_write(LINE_A);
    spu_lockline_unlock();
    CHECK(g_wakes == 0);
}

static int g_lockline_counter;
static int g_sync_mutex_counter;

#ifdef _WIN32
static DWORD WINAPI lockline_worker(LPVOID arg)
#else
static void* lockline_worker(void* arg)
#endif
{
    (void)arg;
    for (int i = 0; i < CONTEND_ITERS; ++i) {
        spu_lockline_lock();
        g_lockline_counter++;
        spu_lockline_unlock();
    }
    return 0;
}

#ifdef _WIN32
static DWORD WINAPI sync_mutex_worker(LPVOID arg)
#else
static void* sync_mutex_worker(void* arg)
#endif
{
    (void)arg;
    CellSyncMutex* m = (CellSyncMutex*)(uintptr_t)SYNC_MUTEX_EA;
    for (int i = 0; i < CONTEND_ITERS; ++i) {
        if (cellSyncMutexLock(m) == CELL_OK) {
            g_sync_mutex_counter++;
            cellSyncMutexUnlock(m);
        }
    }
    return 0;
}

#ifdef SPU_COH_TEST_HOOK_PAUSE
static atomic_int g_pause_worker_done;
#ifdef _WIN32
static DWORD WINAPI pause_hook_worker(LPVOID arg)
#else
static void* pause_hook_worker(void* arg)
#endif
{
    (void)arg;
    CellSyncMutex* m = (CellSyncMutex*)(uintptr_t)SYNC_MUTEX_EA;
    if (cellSyncMutexLock(m) == CELL_OK)
        cellSyncMutexUnlock(m);
    atomic_store(&g_pause_worker_done, 1);
    return 0;
}
#endif

static void test_sleep_1ms(void)
{
#ifdef _WIN32
    Sleep(1);
#else
    struct timespec ts = { 0, 1000000 };
    nanosleep(&ts, NULL);
#endif
}

static void test_contention(void)
{
    TEST("spu_lockline_lock/unlock 4 threads x 5000 = 20000");
    g_lockline_counter = 0;
#ifdef _WIN32
    HANDLE th[CONTEND_THREADS];
    for (int i = 0; i < CONTEND_THREADS; ++i) {
        th[i] = CreateThread(NULL, 0, lockline_worker, NULL, 0, NULL);
        CHECK(th[i] != NULL);
    }
    WaitForMultipleObjects(CONTEND_THREADS, th, TRUE, INFINITE);
    for (int i = 0; i < CONTEND_THREADS; ++i) CloseHandle(th[i]);
#else
    pthread_t th[CONTEND_THREADS];
    for (int i = 0; i < CONTEND_THREADS; ++i)
        CHECK(pthread_create(&th[i], NULL, lockline_worker, NULL) == 0);
    for (int i = 0; i < CONTEND_THREADS; ++i)
        CHECK(pthread_join(th[i], NULL) == 0);
#endif
    CHECK(g_lockline_counter == CONTEND_THREADS * CONTEND_ITERS);

    TEST("cellSyncMutexLock/Unlock 4 threads x 5000 = 20000");
    CellSyncMutex* m = (CellSyncMutex*)(uintptr_t)SYNC_MUTEX_EA;
    CHECK(cellSyncMutexInitialize(m) == CELL_OK);
    g_sync_mutex_counter = 0;
#ifdef _WIN32
    for (int i = 0; i < CONTEND_THREADS; ++i) {
        th[i] = CreateThread(NULL, 0, sync_mutex_worker, NULL, 0, NULL);
        CHECK(th[i] != NULL);
    }
    WaitForMultipleObjects(CONTEND_THREADS, th, TRUE, INFINITE);
    for (int i = 0; i < CONTEND_THREADS; ++i) CloseHandle(th[i]);
#else
    for (int i = 0; i < CONTEND_THREADS; ++i)
        CHECK(pthread_create(&th[i], NULL, sync_mutex_worker, NULL) == 0);
    for (int i = 0; i < CONTEND_THREADS; ++i)
        CHECK(pthread_join(th[i], NULL) == 0);
#endif
    CHECK(g_sync_mutex_counter == CONTEND_THREADS * CONTEND_ITERS);

#ifdef SPU_COH_TEST_HOOK_PAUSE
    TEST("contended cellSyncMutexLock executes SYNC_PAUSE");
    CHECK(cellSyncMutexInitialize(m) == CELL_OK);
    atomic_store(&g_sync_pauses, 0u);
    atomic_store(&g_pause_worker_done, 0);
    CHECK(cellSyncMutexLock(m) == CELL_OK);
#ifdef _WIN32
    HANDLE pth = CreateThread(NULL, 0, pause_hook_worker, NULL, 0, NULL);
    CHECK(pth != NULL);
#else
    pthread_t pth;
    CHECK(pthread_create(&pth, NULL, pause_hook_worker, NULL) == 0);
#endif
    for (int ms = 0; ms < 200; ++ms) {
        if (atomic_load(&g_sync_pauses) > 0u) break;
        test_sleep_1ms();
    }
    unsigned int observed_pauses = atomic_load(&g_sync_pauses);
    CHECK(cellSyncMutexUnlock(m) == CELL_OK);
#ifdef _WIN32
    WaitForSingleObject(pth, INFINITE);
    CloseHandle(pth);
#else
    CHECK(pthread_join(pth, NULL) == 0);
#endif
    CHECK(atomic_load(&g_pause_worker_done) == 1);
    CHECK(observed_pauses > 0u);
    (void)test_sync_pause_hook;
#else
    (void)test_sleep_1ms;
#endif
}

int main(void)
{
    test_exports_and_alignment();
    test_directory_and_clear();
    test_32_slots_and_notify_except();
    test_overflow_40_contexts();
    test_contention();
    printf("spu_coherency: %d passed, %d failed\n", g_pass, g_fail);
    if (g_fail == 0) puts("PASS");
    return g_fail == 0 ? 0 : 1;
}
