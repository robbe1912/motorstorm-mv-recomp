"""Blocking waits of the lock-line lock, the cellSync mutex ticket and the SPU line poll.

Issue 333. A host thread that waits for the SPU lock-line lock, for a cellSync
mutex ticket, or (as an SPU task) for a change of one guest line parks after its
spin budget instead of spinning and yielding. This check compiles the production
vendor/ps3recomp/runtime/spu/spu/spu_coherency.c and
vendor/ps3recomp/libs/sync/cellSync.c with an embedded game-free fixture and proves:

- a parked waiter uses no CPU while the lock is held (thread CPU time);
- a release before the waiter counts itself, before its wait call, with a re-lock
  between the two, and before the ticket wait, is not lost (the waiter acquires
  in a short time);
- under contention a park ends by a wake and not by the safety timeout (with the
  test hooks no park ends by the timeout; with the production timeout of 1 ms for
  a mutex fewer than 5 of 100 parks, because a preempted holder can let a park
  time out and the waiter then re-reads its word);
- with SPU_LOCKLINE_WAIT=0 and SPU_GETLLAR_WAIT=0 the old spin path is taken
  (yields are counted, no park happens) and every wait still ends;
- seven source mutants fail.

Hosts without WaitOnAddress keep the spins: there the check stops after the
standalone compiles. --source-root DIR reads each production file below DIR when
it exists there (a copy of a patched tree). No game input; no performance claim.
"""
import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
VENDOR = 'vendor/ps3recomp'
COH_SRC = VENDOR + '/runtime/spu/spu_coherency.c'
COH_HDR = VENDOR + '/runtime/spu/spu_coherency.h'
SYNC_SRC = VENDOR + '/libs/sync/cellSync.c'
CHAN_SRC = VENDOR + '/runtime/spu/spu_channels.c'
GUEST_SYNC = VENDOR + '/runtime/memory/guest_read_sync.c'
LAUNCHER = 'scripts/run.py'

OFF_ENV = {'SPU_LOCKLINE_WAIT': '0', 'SPU_GETLLAR_WAIT': '0'}

# (file, text, count): each text must be present exactly `count` times in the patched source.
NEEDLES = (
    (COH_SRC, 'WaitOnAddress((volatile VOID*)&g_lockline, &observed, sizeof(observed), SPU_COH_LOCK_WAIT_MS)', 1),
    (COH_SRC, 'if (g_lockline_ctl[0]) WakeByAddressSingle((PVOID)&g_lockline);', 1),
    (COH_SRC, 'getenv("SPU_LOCKLINE_WAIT")', 1),
    (COH_SRC, 'getenv("SPU_GETLLAR_WAIT")', 1),
    (COH_SRC, 'COH_ST(SPU_COH_ST_LOCK_YIELDS);', 1),
    (COH_SRC, '    spu_coh_wake_word(ea & ~127u);', 2),
    (COH_SRC, 'void spu_coh_wake_word(uint32_t ea)\n{\n    if (g_coh_word_waiters) spu_coh_wake_line(ea);\n', 1),
    (COH_SRC, 'int same = memcmp(w, mem_line, sizeof w) == 0;', 1),
    (COH_HDR, 'void spu_coh_spin_backoff(spu_context* ctx, uint32_t ea, const uint8_t* ls_line, const uint8_t* mem_line);', 1),
    (SYNC_SRC, 'if (ok) spu_coh_wake_word(ea);', 1),
    (SYNC_SRC, 'spu_coh_wake_word(_ea);', 1),
    (SYNC_SRC, 'if (spu_coh_wait_on()) sync_wait_ticket(mutex, _ea, ticket); else SYNC_YIELD();', 1),
    (CHAN_SRC, 'spu_coh_spin_backoff(ctx, ea, ls, mem);', 1),
    (LAUNCHER, "'--spu-lockline-wait'", 1),
    (LAUNCHER, "'--spu-getllar-wait'", 1),
)

# (name, text): the index of the first text must be below the index of the second.
ORDERS = (
    (COH_SRC, 'uint32_t gen = spu_coh_wait_gen(ea);', 'spu_lockline_lock();',
     'the spin back-off reads the generation before it re-reads the line'),
    (COH_SRC, 'uint32_t gen = spu_coh_wait_gen(ea);', 'int same = memcmp(w, mem_line, sizeof w) == 0;',
     'the spin back-off re-reads the line after the generation'),
    (SYNC_SRC, 'uint32_t gen = spu_coh_wait_gen(ea);', 'spu_coh_wait_enter(ea);',
     'the ticket wait reads the generation before it counts itself'),
    (SYNC_SRC, 'spu_coh_wait_enter(ea);', 'uint32_t g = sync_bswap32(atomic_load(&m->lock));',
     'the ticket wait re-reads the word after it counted itself'),
    (SYNC_SRC, 'uint32_t g = sync_bswap32(atomic_load(&m->lock));', 'spu_coh_wait_key(ea, gen, SYNC_WAIT_MS',
     'the ticket wait re-reads the word before it parks'),
    (CHAN_SRC, 'ctx->resv_ea = ea; ctx->resv_valid = 1; ctx->atomic_stat = 4;', 'spu_coh_spin_backoff(ctx, ea, ls, mem);',
     'the back-off follows the GETLLAR copy'),
    (CHAN_SRC, 'spu_coh_spin_backoff(ctx, ea, ls, mem);', '/* SPU_LLARWATCH=<hex EA>: every GETLLAR of that line',
     'the back-off stays inside the GETLLAR case'),
)

# (name, file, old, new, expected count, reason). Each mutant must make the fixture fail.
MUTANTS = (
    ('lock-unlock-no-wake', COH_SRC,
     '    if (g_lockline_ctl[0]) WakeByAddressSingle((PVOID)&g_lockline);\n', '', 1,
     'the unlock does not wake the parked waiter'),
    ('lock-waiter-uncounted', COH_SRC,
     '                _InterlockedIncrement(&g_lockline_ctl[0]);\n', '', 1,
     'the waiter does not count itself, so the unlock does not wake'),
    ('lock-observe-at-wait', COH_SRC,
     '                if (!WaitOnAddress((volatile VOID*)&g_lockline, &observed, sizeof(observed), SPU_COH_LOCK_WAIT_MS))',
     '                observed = g_lockline;\n'
     '                if (!WaitOnAddress((volatile VOID*)&g_lockline, &observed, sizeof(observed), SPU_COH_LOCK_WAIT_MS))', 1,
     'the waiter waits for a change of the value at its wait call, so an unlock between its failed exchange and its wait is lost'),
    ('notify-no-wake', COH_SRC,
     'void spu_coh_notify_write(uint32_t ea)\n{\n'
     '    spu_coh_wake_word(ea & ~127u);   /* a parked waiter of a word in this line (issue 333) */\n',
     'void spu_coh_notify_write(uint32_t ea)\n{\n', 1,
     'an SPU release of the mutex line does not wake the PPU waiter'),
    ('ticket-no-recheck', SYNC_SRC,
     '    if ((uint16_t)(g >> 16) != ticket)\n',
     '    if (1)\n', 1,
     'the ticket wait parks without a re-read of the word'),
    ('sync-cas-no-wake', SYNC_SRC,
     '    if (ok) spu_coh_wake_word(ea);   /* a PPU thread parked on this mutex */\n', '', 1,
     'a PPU release of a mutex on a line without an SPU reservation does not wake'),
    ('spin-never-parks', COH_SRC,
     '    if (t_n < SPU_COH_SPIN_STREAK) { t_n++; return; }',
     '    if (t_n < 0xFFFFFFFFu) { t_n++; return; }', 1,
     'an SPU task that polls one line never parks'),
)

FIXTURE_C = r'''
/*
 * Fixture for scripts/check_lock_wait.py (issue 333).
 * Runs the production spu_coherency.c and cellSync.c with real host threads and
 * checks the blocking waits: no CPU for a parked waiter, no lost wake-up at the
 * gaps of each wait, the spin path with the switches at 0, and the SPU task
 * back-off. Windows only: the waits park through WaitOnAddress.
 */
#include "spu_coherency.c"
#include "../ppu/ppu_memory.h"

#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifdef _WIN32
#include <windows.h>
#endif

/* A long safety timeout makes a lost wake-up a long wait, not one tick. */
unsigned long spu_coh_wait_test_ms(int kind)
{
    (void)kind;
    return 1000;
}

#ifdef SPU_COH_WAIT_TEST_HOOKS
static int g_hook_point = -1;
static HANDLE g_hook_at, g_hook_go;
void spu_coh_wait_test_hook(int point)
{
    if (point != g_hook_point) return;
    SetEvent(g_hook_at);
    WaitForSingleObject(g_hook_go, 10000);
}
#endif

#include "../../libs/sync/cellSync.c"

static uint8_t g_guest_mem[2 * 1024 * 1024];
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
void spu_ch_wake(spu_context* ctx) { (void)ctx; }

static int g_pass = 0;
static int g_fail = 0;
static const char* g_test = "";

#define TEST(name) do { g_test = (name); fprintf(stderr, "test: %s\n", (name)); } while (0)
#define CHECK(cond) do {                                                \
    if (cond) { g_pass++; } else {                                      \
        g_fail++;                                                       \
        fprintf(stderr, "FAIL: %s (line %d): %s\n",                     \
                g_test, __LINE__, #cond);                               \
    }                                                                   \
} while (0)

#define MUTEX_EA        0x00080000u   /* a mutex on a line no SPU reserved */
#define SPU_MUTEX_EA    0x00090000u   /* a mutex on a line an SPU reserved */
#define TASK_EA         0x00100000u   /* the line an SPU task polls */
#define CONTEND_THREADS 4
#define CONTEND_ITERS   5000
#define WAKE_MS         50.0          /* bound for the acquire after a wake or a release */
#define CHAIN_MS        100.0         /* bound for three waiters that acquire one after the other */
#ifdef SPU_COH_WAIT_TEST_HOOKS
/* The waits end by a wake only: a park that ends by the safety timeout is a lost wake-up. */
#define LONG_TIMEOUTS   1
#define PARK_CPU_BOUND  5.0           /* ms of CPU of a parked waiter in its window */
#else
/* Production timeouts: a hold longer than the timeout re-parks the waiter, by design. */
#define LONG_TIMEOUTS   0
#define PARK_CPU_BOUND  50.0
#endif

#ifdef _WIN32

static double now_ms(void)
{
    static LARGE_INTEGER freq;
    LARGE_INTEGER c;
    if (!freq.QuadPart) QueryPerformanceFrequency(&freq);
    QueryPerformanceCounter(&c);
    return (double)c.QuadPart * 1000.0 / (double)freq.QuadPart;
}

static double thread_cpu_ms(HANDLE t)
{
    FILETIME c, e, k, u;
    ULONGLONG n;
    CHECK(GetThreadTimes(t, &c, &e, &k, &u));
    n = ((ULONGLONG)k.dwHighDateTime << 32 | k.dwLowDateTime)
      + ((ULONGLONG)u.dwHighDateTime << 32 | u.dwLowDateTime);
    return (double)n / 10000.0;
}

/* Wait up to `ms` for `cond`. `cond` is read again on every pass. */
#define WAIT_UP_TO(ms, cond) do {                                      \
    double _t0 = now_ms();                                              \
    while (!(cond) && now_ms() - _t0 < (ms)) Sleep(1);                  \
} while (0)

static spu_coh_wait_stat stat_now(void)
{
    spu_coh_wait_stat s;
    spu_coh_wait_stat_get(&s);
    return s;
}

static int g_lock_counter = 0;
static DWORD WINAPI lockline_worker(LPVOID arg)
{
    (void)arg;
    for (int i = 0; i < CONTEND_ITERS; ++i) {
        spu_lockline_lock();
        g_lock_counter++;
        spu_lockline_unlock();
    }
    return 0;
}

static int g_mutex_counter = 0;
static DWORD WINAPI mutex_worker(LPVOID arg)
{
    CellSyncMutex* m = (CellSyncMutex*)arg;
    for (int i = 0; i < CONTEND_ITERS; ++i) {
        if (cellSyncMutexLock(m) == CELL_OK) {
            g_mutex_counter++;
            cellSyncMutexUnlock(m);
        }
    }
    return 0;
}

enum { KIND_LOCK, KIND_TICKET };
typedef struct waiter {
    int kind;
    CellSyncMutex* m;
    double got;      /* time of the acquire */
} waiter;

static HANDLE start_waiter(waiter* w, int kind, CellSyncMutex* m, LPTHREAD_START_ROUTINE fn)
{
    w->kind = kind;
    w->m = m;
    w->got = 0.0;
    HANDLE t = CreateThread(NULL, 0, fn, w, 0, NULL);
    CHECK(t != NULL);
    return t;
}

static DWORD WINAPI waiter_main(LPVOID arg)
{
    waiter* w = (waiter*)arg;
    if (w->kind == KIND_LOCK) {
        spu_lockline_lock();
        w->got = now_ms();
        spu_lockline_unlock();
    } else {
        cellSyncMutexLock(w->m);
        w->got = now_ms();
        cellSyncMutexUnlock(w->m);
    }
    return 0;
}

static void reset_hooks(void)
{
#ifdef SPU_COH_WAIT_TEST_HOOKS
    g_hook_point = -1;
    ResetEvent(g_hook_at);
    ResetEvent(g_hook_go);
#endif
}

static void test_contention(void)
{
    HANDLE th[CONTEND_THREADS];
    int i;
    spu_coh_wait_stat s0 = stat_now();
    long long sync_parks0 = (long long)atomic_load(&g_sync_wait_parks);
    long long sync_timeouts0 = (long long)atomic_load(&g_sync_wait_timeouts);

    TEST("spu_lockline_lock/unlock: 4 threads x 5000 = 20000");
    for (i = 0; i < CONTEND_THREADS; ++i) th[i] = CreateThread(NULL, 0, lockline_worker, NULL, 0, NULL);
    for (i = 0; i < CONTEND_THREADS; ++i) CHECK(th[i] != NULL);
    WaitForMultipleObjects(CONTEND_THREADS, th, TRUE, 60000);
    for (i = 0; i < CONTEND_THREADS; ++i) CloseHandle(th[i]);
    CHECK(g_lock_counter == CONTEND_THREADS * CONTEND_ITERS);

    TEST("cellSyncMutexLock/Unlock: 4 threads x 5000 = 20000");
    CellSyncMutex* m = (CellSyncMutex*)(uintptr_t)MUTEX_EA;
    CHECK(cellSyncMutexInitialize(m) == CELL_OK);
    for (i = 0; i < CONTEND_THREADS; ++i) th[i] = CreateThread(NULL, 0, mutex_worker, m, 0, NULL);
    for (i = 0; i < CONTEND_THREADS; ++i) CHECK(th[i] != NULL);
    WaitForMultipleObjects(CONTEND_THREADS, th, TRUE, 60000);
    for (i = 0; i < CONTEND_THREADS; ++i) CloseHandle(th[i]);
    CHECK(g_mutex_counter == CONTEND_THREADS * CONTEND_ITERS);

    if (spu_coh_wait_on()) {
        /* Under contention a park ends by a wake, not by the safety timeout.
         * With the hooks the timeout is one second (spu_coh_wait_test_ms), so one
         * timeout is a lost wake-up. With the production timeouts (1 ms for a
         * mutex ticket, 50 ms for a lock line) a holder that the host preempts
         * can let a park end by the timeout; the waiter then re-reads its word
         * and parks again. A lost wake-up ends each park by the timeout, so the
         * share of the parks that end so stays below 5 of 100. */
        TEST("contention: parks end by a wake, not by the safety timeout");
        spu_coh_wait_stat s1 = stat_now();
        long long lock_timeouts = (long long)(s1.lock_timeouts - s0.lock_timeouts);
        long long sync_parks = (long long)atomic_load(&g_sync_wait_parks) - sync_parks0;
        long long sync_timeouts = (long long)atomic_load(&g_sync_wait_timeouts) - sync_timeouts0;
        if (lock_timeouts || sync_timeouts) {
            fprintf(stderr, "note: %lld lock-line parks and %lld of %lld mutex parks ended by the timeout\n",
                    lock_timeouts, sync_timeouts, sync_parks);
        }
#ifdef SPU_COH_WAIT_TEST_HOOKS
        /* The lock-line statistics exist only with the hooks. */
        CHECK(lock_timeouts == 0);
        CHECK(sync_timeouts == 0);
#else
        CHECK(sync_timeouts * 20 <= sync_parks);
#endif
    }
}

static void test_lock_park_cpu(void)
{
    TEST("lock-line lock: the waiter parks and uses no CPU while the lock is held");
    int on = spu_coh_wait_on();
    spu_coh_wait_stat s0 = stat_now();
    waiter w;
    spu_lockline_lock();
    HANDLE t = start_waiter(&w, KIND_LOCK, NULL, waiter_main);
    if (on) WAIT_UP_TO(2000, stat_now().lock_waits != s0.lock_waits);
    Sleep(50);
    double c0 = thread_cpu_ms(t);
    Sleep(300);
    double c1 = thread_cpu_ms(t);
    double t_unlock = now_ms();
    spu_lockline_unlock();
    CHECK(WaitForSingleObject(t, 10000) == WAIT_OBJECT_0);
    spu_coh_wait_stat s1 = stat_now();
    double lat = w.got - t_unlock;
    printf("  lock-line wait (%s): waiter CPU %6.2f ms in 300 ms, acquire %.2f ms after the unlock\n",
           on ? "park" : "spin", c1 - c0, lat);
    if (on) {
        CHECK(s1.lock_waits > s0.lock_waits);
        CHECK(c1 - c0 <= PARK_CPU_BOUND);
    } else {
        CHECK(s1.lock_waits == s0.lock_waits);
        CHECK(s1.lock_yields > s0.lock_yields);
    }
    CHECK(lat <= WAKE_MS);
    if (LONG_TIMEOUTS) CHECK(s1.lock_timeouts == s0.lock_timeouts);
    CloseHandle(t);
}

#ifdef SPU_COH_WAIT_TEST_HOOKS
static void test_lock_release_before_count(void)
{
    TEST("lock-line lock: a release before the waiter counts itself is not lost");
    spu_coh_wait_stat s0 = stat_now();
    waiter w;
    spu_lockline_lock();
    g_hook_point = SPU_COH_HOOK_LOCK_BEFORE_COUNT;
    HANDLE t = start_waiter(&w, KIND_LOCK, NULL, waiter_main);
    CHECK(WaitForSingleObject(g_hook_at, 10000) == WAIT_OBJECT_0);
    double t_unlock = now_ms();
    spu_lockline_unlock();            /* nobody is counted: no wake */
    SetEvent(g_hook_go);
    CHECK(WaitForSingleObject(t, 10000) == WAIT_OBJECT_0);
    reset_hooks();
    spu_coh_wait_stat s1 = stat_now();
    double lat = w.got - t_unlock;
    printf("  release before the count: acquire %.2f ms after the unlock\n", lat);
    CHECK(lat <= WAKE_MS);
    CHECK(s1.lock_timeouts == s0.lock_timeouts);
    CloseHandle(t);
}

#endif

#ifdef SPU_COH_WAIT_TEST_HOOKS
static void test_lock_release_before_wait(void)
{
    TEST("lock-line lock: an unlock and a re-lock before the wait of the waiter are not lost");
    spu_coh_wait_stat s0 = stat_now();
    waiter w;
    spu_lockline_lock();
    g_hook_point = SPU_COH_HOOK_LOCK_BEFORE_WAIT;
    HANDLE t = start_waiter(&w, KIND_LOCK, NULL, waiter_main);
    CHECK(WaitForSingleObject(g_hook_at, 10000) == WAIT_OBJECT_0);
    spu_lockline_unlock();            /* its wake reaches nobody: the waiter is not in its wait */
    spu_lockline_lock();              /* the lock is taken again: the waiter parks on a held lock */
    SetEvent(g_hook_go);
    Sleep(100);
    double t_unlock = now_ms();
    spu_lockline_unlock();
    CHECK(WaitForSingleObject(t, 10000) == WAIT_OBJECT_0);
    reset_hooks();
    spu_coh_wait_stat s1 = stat_now();
    double lat = w.got - t_unlock;
    printf("  release and re-lock before the wait: acquire %.2f ms after the second unlock\n", lat);
    CHECK(lat <= WAKE_MS);
    CHECK(s1.lock_timeouts == s0.lock_timeouts);
    CloseHandle(t);
}

#endif

static void test_ticket_park_cpu(void)
{
    TEST("cellSyncMutex: three waiters park, use no CPU, and acquire after the release");
    int on = spu_coh_wait_on();
    CellSyncMutex* m = (CellSyncMutex*)(uintptr_t)MUTEX_EA;
    CHECK(cellSyncMutexInitialize(m) == CELL_OK);
    long long parks0 = (long long)atomic_load(&g_sync_wait_parks);
    CHECK(cellSyncMutexLock(m) == CELL_OK);
    waiter w[3];
    HANDLE t[3];
    for (int i = 0; i < 3; ++i) t[i] = start_waiter(&w[i], KIND_TICKET, m, waiter_main);
    if (on) WAIT_UP_TO(2000, (long long)atomic_load(&g_sync_wait_parks) >= parks0 + 3);
    Sleep(100);
    double c0[3], c1[3];
    for (int i = 0; i < 3; ++i) c0[i] = thread_cpu_ms(t[i]);
    Sleep(300);
    for (int i = 0; i < 3; ++i) c1[i] = thread_cpu_ms(t[i]);
    double t_unlock = now_ms();
    CHECK(cellSyncMutexUnlock(m) == CELL_OK);
    for (int i = 0; i < 3; ++i) CHECK(WaitForSingleObject(t[i], 10000) == WAIT_OBJECT_0);
    double worst_cpu = 0.0, worst_lat = 0.0;
    for (int i = 0; i < 3; ++i) {
        if (c1[i] - c0[i] > worst_cpu) worst_cpu = c1[i] - c0[i];
        if (w[i].got - t_unlock > worst_lat) worst_lat = w[i].got - t_unlock;
    }
    printf("  ticket wait (%s): worst waiter CPU %6.2f ms in 300 ms, last acquire %.2f ms after the release\n",
           on ? "park" : "spin", worst_cpu, worst_lat);
    if (on) {
        CHECK((long long)atomic_load(&g_sync_wait_parks) >= parks0 + 3);
        CHECK(worst_cpu <= PARK_CPU_BOUND);
    } else {
        CHECK((long long)atomic_load(&g_sync_wait_parks) == parks0);
    }
    CHECK(worst_lat <= CHAIN_MS);
    for (int i = 0; i < 3; ++i) CloseHandle(t[i]);
}

static void test_spu_release_wakes_ticket(void)
{
    TEST("cellSyncMutex: a release through the SPU PUTLLC notify path wakes the parked PPU waiter");
    static spu_context spu;
    memset(&spu, 0, sizeof spu);
    spu.spu_id = 7;
    spu.image_id = 7;
    CellSyncMutex* m = (CellSyncMutex*)(uintptr_t)SPU_MUTEX_EA;         /* the guest address: the HLE converts it */
    CellSyncMutex* host = (CellSyncMutex*)(vm_base + SPU_MUTEX_EA);     /* the word the SPU writes */
    CHECK(cellSyncMutexInitialize(m) == CELL_OK);
    spu_lockline_lock();
    spu.resv_ea = SPU_MUTEX_EA;
    spu.resv_valid = 1;
    spu_coh_reserve(&spu, SPU_MUTEX_EA);
    spu_lockline_unlock();
    CHECK(spu_coh_is_reserved(SPU_MUTEX_EA));
    long long parks0 = (long long)atomic_load(&g_sync_wait_parks);
    long long timeouts0 = (long long)atomic_load(&g_sync_wait_timeouts);
    CHECK(cellSyncMutexLock(m) == CELL_OK);
    waiter w;
    HANDLE t = start_waiter(&w, KIND_TICKET, m, waiter_main);
    WAIT_UP_TO(2000, (long long)atomic_load(&g_sync_wait_parks) >= parks0 + 1);
    Sleep(50);
    double t_rel = now_ms();
    spu_lockline_lock();              /* the SPU release: m_freed++ under the lock-line lock, then the notify */
    uint32_t g = sync_bswap32(atomic_load(&host->lock));
    uint32_t ng = ((uint32_t)(uint16_t)((g >> 16) + 1) << 16) | (uint16_t)g;
    atomic_store(&host->lock, sync_bswap32(ng));
    spu_coh_notify_write(SPU_MUTEX_EA);
    spu_lockline_unlock();
    CHECK(WaitForSingleObject(t, 10000) == WAIT_OBJECT_0);
    double lat = w.got - t_rel;
    printf("  SPU release: acquire %.2f ms after the notify\n", lat);
    CHECK((long long)atomic_load(&g_sync_wait_parks) >= parks0 + 1);
    CHECK(lat <= WAKE_MS);
    if (LONG_TIMEOUTS) CHECK((long long)atomic_load(&g_sync_wait_timeouts) == timeouts0);
    CloseHandle(t);
    spu_lockline_lock();
    spu_coh_clear_resv(&spu);
    spu_lockline_unlock();
    spu_coh_unregister(&spu);
}

static spu_context g_task_ctx;
static uint8_t g_task_ls[128];
static volatile LONG g_task_stop = 0;
static double g_task_got = 0.0;

static DWORD WINAPI task_poll_main(LPVOID arg)
{
    (void)arg;
    do {
        spu_coh_spin_backoff(&g_task_ctx, TASK_EA, g_task_ls, g_guest_mem + TASK_EA);
    } while (!g_task_stop);
    g_task_got = now_ms();
    return 0;
}

static void test_task_backoff(void)
{
    TEST("SPU task: a thread that re-reads one unchanged line parks after the streak, and a writer wakes it");
    int on = spu_coh_spin_wait_on();
    memset(&g_task_ctx, 0, sizeof g_task_ctx);
    g_task_ctx.spu_id = 3;
    g_task_ctx.image_id = 3;          /* policy_mode 0: an SPU task */
    memcpy(g_task_ls, g_guest_mem + TASK_EA, 128);
    spu_coh_wait_stat s0 = stat_now();
    for (int i = 0; i < SPU_COH_SPIN_STREAK + 1; ++i)
        spu_coh_spin_backoff(&g_task_ctx, TASK_EA, g_task_ls, g_guest_mem + TASK_EA);
    CHECK(stat_now().spin_waits == s0.spin_waits);       /* no park before the streak */
    g_task_ctx.policy_mode = 1;
    for (int i = 0; i < 2 * (SPU_COH_SPIN_STREAK + 1); ++i)
        spu_coh_spin_backoff(&g_task_ctx, TASK_EA, g_task_ls, g_guest_mem + TASK_EA);
    CHECK(stat_now().spin_waits == s0.spin_waits);       /* a policy module never parks */
    g_task_ctx.policy_mode = 0;

    g_task_stop = 0;
    g_task_got = 0.0;
    HANDLE t = CreateThread(NULL, 0, task_poll_main, NULL, 0, NULL);
    CHECK(t != NULL);
    double c0 = 0.0, c1 = 0.0, lat = 0.0;
    if (on) {
        WAIT_UP_TO(2000, stat_now().spin_waits >= s0.spin_waits + 1);
        Sleep(50);
        c0 = thread_cpu_ms(t);
        Sleep(200);
        c1 = thread_cpu_ms(t);
        double t_write = now_ms();
        spu_lockline_lock();          /* a writer of the line */
        g_task_stop = 1;              /* the thread ends at its next pass, before it polls again */
        g_guest_mem[TASK_EA] ^= 0xFF;
        spu_coh_notify_write(TASK_EA);
        spu_lockline_unlock();
        CHECK(WaitForSingleObject(t, 10000) == WAIT_OBJECT_0);
        lat = g_task_got - t_write;
        printf("  SPU task poll (park): CPU %6.2f ms in 200 ms, return %.2f ms after the write\n", c1 - c0, lat);
        CHECK(stat_now().spin_waits >= s0.spin_waits + 1);
        CHECK(c1 - c0 <= PARK_CPU_BOUND);
        CHECK(lat <= WAKE_MS);
        if (LONG_TIMEOUTS) CHECK(stat_now().spin_timeouts == s0.spin_timeouts);
    } else {
        Sleep(300);
        g_task_stop = 1;
        CHECK(WaitForSingleObject(t, 10000) == WAIT_OBJECT_0);
        CHECK(stat_now().spin_waits == s0.spin_waits);
        printf("  SPU task poll (spin): no park in 300 ms\n");
    }
    CloseHandle(t);
}

#ifdef SPU_COH_WAIT_TEST_HOOKS
static void test_ticket_release_before_wait(void)
{
    TEST("cellSyncMutex: a release before the waiter reads the generation is not lost");
    CellSyncMutex* m = (CellSyncMutex*)(uintptr_t)MUTEX_EA;
    CHECK(cellSyncMutexInitialize(m) == CELL_OK);
    long long parks0 = (long long)atomic_load(&g_sync_wait_parks);
    long long timeouts0 = (long long)atomic_load(&g_sync_wait_timeouts);
    CHECK(cellSyncMutexLock(m) == CELL_OK);
    waiter w;
    g_hook_point = SPU_COH_HOOK_WORD_BEFORE_WAIT;
    HANDLE t = start_waiter(&w, KIND_TICKET, m, waiter_main);
    CHECK(WaitForSingleObject(g_hook_at, 10000) == WAIT_OBJECT_0);
    double t_unlock = now_ms();
    CHECK(cellSyncMutexUnlock(m) == CELL_OK);   /* the waiter is not counted: no wake */
    SetEvent(g_hook_go);
    CHECK(WaitForSingleObject(t, 10000) == WAIT_OBJECT_0);
    reset_hooks();
    double lat = w.got - t_unlock;
    printf("  release before the ticket wait: acquire %.2f ms after the unlock\n", lat);
    CHECK((long long)atomic_load(&g_sync_wait_parks) >= parks0 + 1);
    CHECK(lat <= WAKE_MS);
    CHECK((long long)atomic_load(&g_sync_wait_timeouts) == timeouts0);
    CloseHandle(t);
}

#endif

int main(void)
{
    setvbuf(stdout, NULL, _IONBF, 0);   /* the lines survive a crash of a mutant */
    int on = spu_coh_wait_on();
    int on_spin = spu_coh_spin_wait_on();
#ifdef SPU_COH_WAIT_TEST_HOOKS
    g_hook_at = CreateEventW(NULL, TRUE, FALSE, NULL);
    g_hook_go = CreateEventW(NULL, TRUE, FALSE, NULL);
    CHECK(g_hook_at != NULL && g_hook_go != NULL);
#endif
    printf("mode: lock-line wait %s, GETLLAR wait %s\n", on ? "park" : "spin", on_spin ? "park" : "spin");
    CHECK(on == on_spin);
    test_contention();
    test_lock_park_cpu();
    test_ticket_park_cpu();
    test_task_backoff();
    if (on) test_spu_release_wakes_ticket();
#ifdef SPU_COH_WAIT_TEST_HOOKS
    if (on) {
        test_lock_release_before_count();
        test_lock_release_before_wait();
        test_ticket_release_before_wait();
    }
#endif
    printf("lock_wait: %d passed, %d failed\n", g_pass, g_fail);
    if (g_fail == 0) puts("PASS");
    return g_fail == 0 ? 0 : 1;
}

#else /* !_WIN32 */

int main(void)
{
    puts("lock_wait: the waits park on MSVC hosts only");
    puts("PASS");
    return 0;
}

#endif
'''

VARIANTS = (
    # (label, hooks, env)
    ('on-hooks', True, {}),
    ('on-plain', False, {}),
    ('off-hooks', True, OFF_ENV),
    ('off-plain', False, OFF_ENV),
)


def source_root():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--source-root', help='read each production file below this directory when it exists there')
    ap.add_argument('--only', help='comma list of the variant and mutant labels to run (for example on-hooks,mutant-ticket-no-recheck); default: all')
    args = ap.parse_args()
    overlay = Path(args.source_root).resolve() if args.source_root else None
    only = {name.strip() for name in args.only.split(',')} if args.only else None
    return overlay, only


def resolve(rel, overlay):
    if overlay is not None:
        p = overlay / rel
        if p.exists():
            return p
    return ROOT / rel


def compiler_and_env():
    if os.name == 'nt':
        from project import build_environment
        env = build_environment()
        cc = env.get('MV_CLANG') or shutil.which('clang-cl') or shutil.which('cl')
        if not cc:
            raise SystemExit('clang-cl or cl is required on Windows')
        return cc, env, True
    cc = shutil.which(os.environ.get('CC', 'cc'))
    if not cc:
        raise SystemExit(f"C compiler not found: {os.environ.get('CC', 'cc')}")
    return cc, os.environ.copy(), False


def normalize_lf(text):
    return text.replace('\r\n', '\n')


def apply_mutant(text, old, new, expected_count, name):
    count = text.count(old)
    if count != expected_count:
        raise SystemExit(f'Mutant {name}: expected {expected_count} match(es), found {count}')
    return text.replace(old, new)


def check_sources(texts, report):
    """The patched text must hold every needle. The tree without the change fails here, by name."""
    ok = True
    report['sources'] = {}
    for rel, needle, count in NEEDLES:
        found = normalize_lf(texts[rel]).count(needle)
        good = found == count
        report['sources'].setdefault(rel, []).append({'needle': needle[:70], 'expected': count, 'found': found})
        print(f'source/{rel} {needle[:48]!r}: {"PASS" if good else "FAIL"} ({found} of {count})')
        ok &= good
    for rel, first, second, why in ORDERS:
        text = normalize_lf(texts[rel])
        a, b = text.find(first), text.find(second)
        good = a >= 0 and b >= 0 and a < b
        report['sources'].setdefault(rel, []).append({'order': why, 'first': a, 'second': b})
        print(f'source/{rel} order "{why}": {"PASS" if good else "FAIL"}')
        ok &= good
    return ok


def compile_standalone(cc, env, is_msvc, out, paths, overlay):
    """Compile the three units from a staged tree.

    The stage holds every header of the two directories and the three units. A quoted include
    looks in the directory of the including file first, so an overlay that holds only the
    changed files needs the complete header set beside them to see the patched header."""
    folder = out / 'standalone'
    folder.mkdir()
    stage = folder                      # a copy of vendor/ps3recomp with the overlay files on top
    shutil.copytree(ROOT / VENDOR, stage / VENDOR)
    if overlay is not None:
        for changed in sorted(p for p in overlay.rglob('*') if p.is_file()):
            rel = changed.relative_to(overlay).as_posix()
            if (ROOT / rel).is_file() and rel.startswith(VENDOR + '/'):
                shutil.copyfile(changed, stage / rel)
    incs = [stage / VENDOR / 'runtime/spu', stage / VENDOR / 'libs/sync', stage / VENDOR / 'include']
    if not is_msvc:
        incs.append(stage / VENDOR / 'runtime/platform')
    results = {}
    for label, rel, syntax_only in (
        ('spu_coherency.c', COH_SRC, False),
        ('cellSync.c', SYNC_SRC, False),
        ('spu_channels.c', CHAN_SRC, True),
    ):
        src = stage / rel
        obj = folder / (label.replace('.', '_') + '.obj')
        if is_msvc:
            cmd = [cc, '/nologo', '/TC', '/std:c17', '/O2', '/W3', '/D_CRT_SECURE_NO_WARNINGS']
        else:
            cmd = [cc, '-std=gnu17', '-O2', '-D_GNU_SOURCE']
            if not syntax_only:
                cmd += ['-Wall', '-Wextra', '-Werror']
        for d in incs:
            cmd.append(('/I' if is_msvc else '-I') + str(d))
        cmd += ['/Zs', str(src)] if (is_msvc and syntax_only) else \
               ['-fsyntax-only', str(src)] if syntax_only else \
               ['/c', str(src), '/Fo' + str(obj)] if is_msvc else \
               ['-c', str(src), '-o', str(obj)]
        res = subprocess.run(cmd, cwd=folder, env=env, capture_output=True, text=True, timeout=180)
        (folder / (label + '.log')).write_text(res.stdout + res.stderr, encoding='utf-8')
        results[label] = res.returncode
        if res.returncode != 0:
            print(f'compile/{label}: FAIL\n{res.stdout}{res.stderr}')
            raise SystemExit(1)
        print(f'compile/{label}: PASS')
    return results


def build_and_run(cc, env, out, label, paths, coh_text, sync_text, hooks, run_env):
    folder = out / label
    spu_dir = folder / 'runtime/spu'
    ppu_dir = folder / 'runtime/ppu'
    sync_dir = folder / 'libs/sync'
    for d in (spu_dir, ppu_dir, sync_dir):
        d.mkdir(parents=True)
    (spu_dir / 'spu_coherency.c').write_text(coh_text, encoding='utf-8', newline='\n')
    (spu_dir / 'spu_coherency.h').write_bytes(paths[COH_HDR].read_bytes())
    (sync_dir / 'cellSync.c').write_text(sync_text, encoding='utf-8', newline='\n')
    ppu_mem = (ROOT / VENDOR / 'runtime/ppu/ppu_memory.h').resolve().as_posix()
    (ppu_dir / 'ppu_memory.h').write_text(f'#include "{ppu_mem}"\n', encoding='utf-8', newline='\n')
    fixture = spu_dir / 'fixture.c'
    fixture.write_text(FIXTURE_C.lstrip('\n'), encoding='utf-8', newline='\n')

    exe = folder / 'fixture.exe'
    cmd = [cc, '/nologo', '/TC', '/std:c17', '/O2', '/UNDEBUG', '/D_CRT_SECURE_NO_WARNINGS']
    if hooks:
        cmd.append('/DSPU_COH_WAIT_TEST_HOOKS')
    for d in (ROOT / VENDOR / 'include', ROOT / VENDOR / 'runtime/spu', ROOT / VENDOR / 'libs/sync'):
        cmd.append('/I' + str(d))
    cmd += [str(fixture), str(ROOT / GUEST_SYNC), '/Fe' + str(exe), '/Fo' + str(folder) + os.sep]
    built = subprocess.run(cmd, cwd=folder, env=env, capture_output=True, text=True, timeout=180)
    (folder / 'build.log').write_text(built.stdout + built.stderr, encoding='utf-8')
    if built.returncode != 0:
        raise SystemExit(f'Build failed for {label}:\n{built.stdout}\n{built.stderr}')
    child_env = dict(os.environ)
    child_env.update(run_env)
    ran = subprocess.run([str(exe)], cwd=folder, env=child_env, capture_output=True, text=True, timeout=120)
    (folder / 'run.log').write_text(ran.stdout + ran.stderr, encoding='utf-8')
    return ran.returncode, ran.stdout, ran.stderr


def main():
    overlay, only = source_root()
    sys.stdout.reconfigure(line_buffering=True)
    cc, env, is_msvc = compiler_and_env()
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ')
    out = ROOT / 'temp/checks' / ('lock-wait-' + stamp)
    out.mkdir(parents=True)

    rels = (COH_HDR, COH_SRC, SYNC_SRC, CHAN_SRC, LAUNCHER)
    paths = {rel: resolve(rel, overlay) for rel in rels}
    texts = {rel: normalize_lf(paths[rel].read_text(encoding='utf-8')) for rel in rels}
    report = {
        'game_inputs': False,
        'compiler': cc,
        'source_root': str(overlay) if overlay else None,
        'inputs': {rel: {'path': str(paths[rel]), 'sha256': hashlib.sha256(paths[rel].read_bytes()).hexdigest()}
                   for rel in rels},
    }
    ok = check_sources(texts, report)
    if not ok:
        (out / 'result.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
        print('FAIL (source): the tree does not hold the blocking waits', out)
        return 1

    report['standalone'] = compile_standalone(cc, env, is_msvc, out, paths, overlay)
    if not is_msvc:
        report['fixture'] = 'SKIP: the waits park through WaitOnAddress on MSVC hosts only'
        (out / 'result.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
        print('fixture: SKIP (the waits park through WaitOnAddress on MSVC hosts only)')
        print('PASS', out)
        return 0

    coh_base, sync_base = texts[COH_SRC], texts[SYNC_SRC]
    report['variants'] = {}
    for label, hooks, run_env in VARIANTS:
        if only is not None and label not in only:
            continue
        rc, stdout, stderr = build_and_run(cc, env, out, label, paths, coh_base, sync_base, hooks, run_env)
        stdout, stderr = stdout or '', stderr or ''
        passed = rc == 0 and stdout.strip().splitlines()[-1:] == ['PASS']
        report['variants'][label] = {'returncode': rc, 'passed': passed, 'output': (stdout + stderr).strip()}
        print(f'variant/{label}: {"PASS" if passed else "FAIL"}')
        for line in stdout.splitlines():
            if line.startswith('  '):
                print('   ' + line.strip())
        if not passed:
            print(stderr.strip()[-2000:])
        ok &= passed

    report['mutants'] = {}
    for name, rel, old, new, count, why in MUTANTS:
        coh_text, sync_text = coh_base, sync_base
        if only is not None and 'mutant-' + name not in only:
            continue
        if rel == COH_SRC:
            coh_text = apply_mutant(coh_base, old, new, count, name)
        else:
            sync_text = apply_mutant(sync_base, old, new, count, name)
        rc, stdout, stderr = build_and_run(cc, env, out, 'mutant-' + name, paths, coh_text, sync_text, True, {})
        # A mutant is dead when a named assertion fails. A crash alone is not a kill.
        first_fail = next((ln for ln in stderr.splitlines() if ln.startswith('FAIL:')), '')
        killed = rc != 0 and first_fail != ''
        report['mutants'][name] = {'killed': killed, 'why': why, 'returncode': rc, 'first_fail': first_fail}
        print(f'mutant/{name}: {"KILLED" if killed else "SURVIVED"} ({why}; {first_fail})')
        ok &= killed

    (out / 'result.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(('PASS' if ok else 'FAIL') + (f' (subset {sorted(only)})' if only is not None else ''), out)
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
