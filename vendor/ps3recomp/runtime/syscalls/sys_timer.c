/*
 * ps3recomp - Timer and time syscalls (implementation)
 */

#include "sys_timer.h"
#include "ps3emu/loadtime_trace.h"   /* #11 load-stage timing (observer) */
#include "sys_event.h"
#include "../memory/vm.h"
#include <stdlib.h>   /* getenv -- an implicit decl returns int, truncating the pointer */
#include <string.h>
#include <stdlib.h>
#ifdef _WIN32
#include <intrin.h>   /* __rdtsc, __cpuid */
#endif
/* RD_PROBE_THREADSTATES: blocked-on tagging (sys_ppu_thread.c) */
extern void ppu_thread_wait_begin(ppu_context* ctx, const char* kind, uint64_t a, uint64_t b);
extern void ppu_thread_wait_end(ppu_context* ctx);

/* ---------------------------------------------------------------------------
 * Globals
 * -----------------------------------------------------------------------*/
sys_timer_info g_sys_timers[SYS_TIMER_MAX];

#ifdef _WIN32
#ifndef CREATE_WAITABLE_TIMER_MANUAL_RESET
#define CREATE_WAITABLE_TIMER_MANUAL_RESET 0x00000001u
#endif
#ifndef CREATE_WAITABLE_TIMER_HIGH_RESOLUTION
#define CREATE_WAITABLE_TIMER_HIGH_RESOLUTION 0x00000002u
#endif

static INIT_ONCE s_timer_fls_once = INIT_ONCE_STATIC_INIT;
static DWORD s_timer_fls = FLS_OUT_OF_INDEXES;
static volatile LONG s_short_sleep_min_us = -1;

static VOID WINAPI lv2_timer_fls_cleanup(PVOID data)
{
    if (data) CloseHandle((HANDLE)data);
}

static BOOL CALLBACK lv2_timer_fls_init(PINIT_ONCE once, PVOID param, PVOID* ctx)
{
    (void)once; (void)param; (void)ctx;
    s_timer_fls = FlsAlloc(lv2_timer_fls_cleanup);
    return TRUE;
}

static HANDLE lv2_thread_waitable_timer(void)
{
    InitOnceExecuteOnce(&s_timer_fls_once, lv2_timer_fls_init, NULL, NULL);
    if (s_timer_fls == FLS_OUT_OF_INDEXES) return NULL;
    HANDLE h = (HANDLE)FlsGetValue(s_timer_fls);
    if (h) return h;
    h = CreateWaitableTimerExW(NULL, NULL,
        CREATE_WAITABLE_TIMER_MANUAL_RESET | CREATE_WAITABLE_TIMER_HIGH_RESOLUTION,
        TIMER_ALL_ACCESS);
    if (!h) h = CreateWaitableTimerW(NULL, TRUE, NULL);
    if (h && !FlsSetValue(s_timer_fls, h)) {
        CloseHandle(h);
        return NULL;
    }
    return h;
}

static uint64_t lv2_short_sleep_min_us(void)
{
    LONG v = InterlockedCompareExchange(&s_short_sleep_min_us, -1, -1);
    if (v >= 0) return (uint64_t)v;
    const char* e = getenv("PS3RECOMP_SHORT_SLEEP_MIN_US");
    LONG parsed = 150;
    if (e && e[0]) {
        char* end = NULL;
        unsigned long val = strtoul(e, &end, 10);
        if (end && *end == '\0' && val <= 1000000UL)
            parsed = (LONG)val;
    }
    InterlockedExchange(&s_short_sleep_min_us, parsed);
    return (uint64_t)parsed;
}

static int lv2_wait_timer_usec(uint64_t usec)
{
    HANDLE timer = lv2_thread_waitable_timer();
    if (!timer) return 0;
    LARGE_INTEGER due;
    due.QuadPart = -((LONGLONG)usec * 10); /* 100ns units, negative = relative */
    if (!SetWaitableTimer(timer, &due, 0, NULL, NULL, FALSE)) return 0;
    return WaitForSingleObject(timer, INFINITE) == WAIT_OBJECT_0;
}
static LARGE_INTEGER s_qpc_freq;
static int           s_qpc_init = 0;

static void ensure_qpc_init(void)
{
    if (!s_qpc_init) {
        QueryPerformanceFrequency(&s_qpc_freq);
        s_qpc_init = 1;
    }
}

/* ---------------------------------------------------------------------------
 * Guest time warp (GUEST_TIME_WARP=N, 2..8; test harness only, off by default).
 *
 * Every clock the guest can read runs N times faster from the first read
 * until ps3_time_warp_end() (the frame clock calls it at the race load or at
 * its real-time limit), and guest sleeps and wait timeouts are N times
 * shorter. After the end the guest clock continues from where it got to at
 * the real rate. Host-side diagnostics ([FPS] lines, traces) keep real time.
 *
 * No step back: the end picks a switch point s_warp_end_real a little in the
 * future and publishes it (with the guest time there) before it clears the
 * factor. A reader maps real < switch point at N times and real >= switch
 * point at 1 times from the guest time there, so every reader uses the same
 * continuous, rising map, whichever of the two stores it sees first.
 * -----------------------------------------------------------------------*/
static volatile LONG     s_warp_n = -1;      /* -1 = not read yet; 1 after the end */
static volatile LONGLONG s_warp_t0;          /* real QPC anchor */
static volatile LONGLONG s_warp_end_real;    /* real QPC of the switch point, 0 while on */
static volatile LONGLONG s_warp_end_guest;   /* guest QPC at the switch point */
static volatile LONG     s_warp_factor;      /* N, kept after the end */

unsigned ps3_time_warp_n(void)
{
    LONG n = s_warp_n;
    if (n < 0) {
        const char* e = getenv("GUEST_TIME_WARP");
        long v = e ? strtol(e, NULL, 10) : 1;
        n = (v >= 2 && v <= 8) ? (LONG)v : 1;
        if (n > 1) {
            LARGE_INTEGER now; QueryPerformanceCounter(&now);
            InterlockedCompareExchange64((volatile LONGLONG*)&s_warp_t0, now.QuadPart, 0);
        }
        if (n > 1) InterlockedExchange(&s_warp_factor, n);
        if (InterlockedCompareExchange(&s_warp_n, n, -1) == -1 && n > 1)
            fprintf(stderr, "[WARP] guest clock x%ld until the race load\n", (long)n);
        n = s_warp_n;
    }
    return (unsigned)n;
}

/* Real QPC -> guest QPC. */
LONGLONG ps3_warp_qpc(LONGLONG real)
{
    /* The switch point is stored before the factor is cleared: a reader that
     * sees no switch point and N > 1 is before it; one that sees 1 reloads
     * and finds the switch point. */
    unsigned n = s_warp_end_real ? 1u : ps3_time_warp_n();
    if (n > 1) return s_warp_t0 + (real - s_warp_t0) * (LONGLONG)n;
    LONGLONG end_real = s_warp_end_real;
    if (end_real) {
        if (real >= end_real) return s_warp_end_guest + (real - end_real);
        return s_warp_t0 + (real - s_warp_t0) * (LONGLONG)s_warp_factor;
    }
    return real;
}

/* why: what ended the warp, for the log ("race-load ...", "limit ..."). */
void ps3_time_warp_end(const char* why)
{
    if (ps3_time_warp_n() <= 1) return;
    LARGE_INTEGER now; QueryPerformanceCounter(&now);
    LONGLONG freq = s_qpc_freq.QuadPart ? s_qpc_freq.QuadPart : 10000000;
    /* 20 ms ahead: a reader that sampled real time just before this call
     * and reads the factor just after still lands before the switch point. */
    LONGLONG end_real = now.QuadPart + freq / 50;
    s_warp_end_guest = s_warp_t0 + (end_real - s_warp_t0) * (LONGLONG)s_warp_factor;
    MemoryBarrier();
    s_warp_end_real = end_real;
    MemoryBarrier();
    InterlockedExchange(&s_warp_n, 1);
    fprintf(stderr, "[WARP] end %s guest_ahead=%.2fs\n", why ? why : "-",
            (double)(s_warp_end_guest - end_real) / (double)freq);
}

/* A guest wait of usec microseconds, in real microseconds. */
uint64_t ps3_warp_usec(uint64_t usec)
{
    unsigned n = ps3_time_warp_n();
    return n > 1 ? usec / n : usec;
}

int64_t lv2_usec_deadline(uint64_t usec)
{
    usec = ps3_warp_usec(usec);
    LARGE_INTEGER now;
    ensure_qpc_init();
    QueryPerformanceCounter(&now);
    return now.QuadPart +
        (int64_t)((usec * (uint64_t)s_qpc_freq.QuadPart) / 1000000ULL);
}

int lv2_deadline_passed(int64_t deadline)
{
    LARGE_INTEGER now;
    QueryPerformanceCounter(&now);
    return now.QuadPart >= deadline;
}

/* TSC ticks per QPC tick, Q32. 0 until the first spin calibrates it, -1 on a
 * CPU without the invariant TSC (the spin then polls QPC). */
static volatile LONGLONG s_tsc_per_qpc = 0;

static LONGLONG tsc_per_qpc(void)
{
    LONGLONG ratio = s_tsc_per_qpc;
    if (ratio) return ratio;
    int info[4];
    __cpuid(info, 0x80000007);
    if (!(info[3] & (1 << 8))) return s_tsc_per_qpc = -1;
    /* TSC read before QPC at the start, QPC before TSC at the end: the
     * quotient is never below the true ratio, so a TSC deadline is never
     * early. Two milliseconds give a relative error of 5e-5. */
    const unsigned __int64 tsc_start = __rdtsc();
    LARGE_INTEGER qpc_start, qpc_now;
    QueryPerformanceCounter(&qpc_start);
    do { QueryPerformanceCounter(&qpc_now); }
    while (qpc_now.QuadPart - qpc_start.QuadPart < s_qpc_freq.QuadPart / 500 + 1);
    const unsigned __int64 tsc = __rdtsc() - tsc_start;
    const unsigned __int64 qpc = (unsigned __int64)(qpc_now.QuadPart - qpc_start.QuadPart);
    ratio = (LONGLONG)(((tsc / qpc) << 32) + (((tsc % qpc) << 32) + qpc - 1) / qpc);
    s_tsc_per_qpc = ratio;
    return ratio;
}

void lv2_spin_usec(uint64_t usec)
{
    ensure_qpc_init();
    const unsigned __int64 qpc_ticks = (usec * (uint64_t)s_qpc_freq.QuadPart) / 1000000ULL;
    const LONGLONG ratio = tsc_per_qpc();
    if (ratio > 0) {
        /* Invariant TSC: this path reads no QPC (the start read fed only the
         * fallback below). Rounded up, and anchored at the first TSC read:
         * never done early. */
        const unsigned __int64 ticks = qpc_ticks * (unsigned __int64)(ratio >> 32) +
            ((qpc_ticks * (ratio & 0xFFFFFFFFULL) + 0xFFFFFFFFULL) >> 32);
        const unsigned __int64 deadline = __rdtsc() + ticks;
        while ((long long)(__rdtsc() - deadline) < 0) YieldProcessor();
        return;
    }
    /* No invariant TSC: poll QPC to a QPC deadline. */
    LARGE_INTEGER qpc_now;
    QueryPerformanceCounter(&qpc_now);
    const int64_t qpc_deadline = qpc_now.QuadPart + (int64_t)qpc_ticks;
    unsigned spin_n = 0;
    do {
        if ((++spin_n & 31u) == 0) SwitchToThread();
        else YieldProcessor();
        QueryPerformanceCounter(&qpc_now);
    } while (qpc_now.QuadPart < qpc_deadline);
}
#endif
#ifndef _WIN32
/* The warp is Windows-only; elsewhere the guest clock is real time. */
unsigned ps3_time_warp_n(void) { return 1; }
long long ps3_warp_qpc(long long real) { return real; }
void ps3_time_warp_end(const char* why) { (void)why; }
uint64_t ps3_warp_usec(uint64_t usec) { return usec; }
#endif

/* ---------------------------------------------------------------------------
 * PPU timebase (mftb/mftbu) -- THE guest clock.
 *
 * One global monotonic counter scaled to the PS3 timebase (79.8 MHz),
 * anchored at first use. The old lifter emission was a per-call-site
 * static that advanced 16667 ticks PER READ -- not a clock at all: every
 * guest timing loop (media pacers, throttles, profilers) computed garbage
 * from it, and each call site had a PRIVATE counter that only moved when
 * polled. Overflow-safe split multiply (rem < qpf, so
 * rem * 79.8e6 < ~8e14 << 2^63).
 * -----------------------------------------------------------------------*/
uint64_t ppu_timebase_now(void)
{
#ifdef _WIN32
    static LONGLONG t0 = 0;
    ensure_qpc_init();
    LARGE_INTEGER now;
    QueryPerformanceCounter(&now);
    now.QuadPart = ps3_warp_qpc(now.QuadPart);   /* GUEST_TIME_WARP */
    if (!t0) t0 = now.QuadPart;   /* benign race: same anchor either way */
    uint64_t d = (uint64_t)(now.QuadPart - t0);
    uint64_t q = (uint64_t)s_qpc_freq.QuadPart;
    return (d / q) * PS3_TIMEBASE_FREQ + (d % q) * PS3_TIMEBASE_FREQ / q;
#else
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * PS3_TIMEBASE_FREQ +
           (uint64_t)ts.tv_nsec * PS3_TIMEBASE_FREQ / 1000000000ull;
#endif
}

static void write_be32(uint32_t addr, uint32_t val)
{
    uint32_t* p = (uint32_t*)vm_to_host(addr);
#if __BYTE_ORDER__ == __ORDER_LITTLE_ENDIAN__ || defined(_WIN32)
    val = ((val >> 24) & 0xFF) | ((val >> 8) & 0xFF00) |
          ((val <<  8) & 0xFF0000) | ((val << 24) & 0xFF000000u);
#endif
    *p = val;
}

static void write_be64(uint32_t addr, uint64_t val)
{
    uint64_t* p = (uint64_t*)vm_to_host(addr);
#if __BYTE_ORDER__ == __ORDER_LITTLE_ENDIAN__ || defined(_WIN32)
    val = ((val >> 56) & 0xFFULL) |
          ((val >> 40) & 0xFF00ULL) |
          ((val >> 24) & 0xFF0000ULL) |
          ((val >>  8) & 0xFF000000ULL) |
          ((val <<  8) & 0xFF00000000ULL) |
          ((val << 24) & 0xFF0000000000ULL) |
          ((val << 40) & 0xFF000000000000ULL) |
          ((val << 56) & 0xFF00000000000000ULL);
#endif
    *p = val;
}

/* ---------------------------------------------------------------------------
 * sys_timer_usleep
 *
 * r3 = microseconds
 * -----------------------------------------------------------------------*/
static int64_t sys_timer_usleep_untraced(ppu_context* ctx)
{
    uint64_t usec = ps3_warp_usec(LV2_ARG_U64(ctx, 0));   /* GUEST_TIME_WARP */
    { extern unsigned long long ps3_qpc_us(void);
      static unsigned n=0; if (n++ < 60 || (n % 2000) == 0)
        fprintf(stderr, "[WAIT] t=%lluus timer_usleep(%llu us) lr=0x%08llX cia=0x%08llX #%u\n", ps3_qpc_us(),
        (unsigned long long)usec, (unsigned long long)ctx->lr, (unsigned long long)ctx->cia, n); }
    /* PPU_USLEEP_BT=<hex lr>: dump the host/guest call chain once from the
     * poll site whose lr matches -- "what is this loop waiting for". */
    { static long s_ubt = -1;
      if (s_ubt < 0) { const char* e = getenv("PPU_USLEEP_BT");
                       s_ubt = e ? (long)strtoul(e, 0, 16) : 0; }
      if (s_ubt && (uint32_t)ctx->lr == (uint32_t)s_ubt) {
          static int fired = 0;
          if (!fired) { fired = 1;
              extern void ppu_log_host_chain(const char*);
              ppu_log_host_chain("usleep-poll"); } } }
    /* PS3_POLLTOP=<seconds>: name the usleep poll sites.
     *
     * A title that is "hung" is usually not blocked on anything -- every thread
     * is spinning on sys_timer_usleep waiting for a flag, and [BLOCKSUM] only
     * says "syscall 141, 12s". This histograms the callers over a window and
     * prints the top ones, so the answer is a guest address rather than a
     * count. Keyed on ctx->lr: a host-stack backtrace through lifted code has
     * no unwind tables and invents chains (see the Guitar Hero III writeup),
     * and lr is the only guest chain that survives.
     *
     * Deliberately unlocked: the counts are a diagnostic, and a lost increment
     * under a race cannot change which site is at the top of a 30k-per-second
     * poll. */
    { static long s_pt = -1;
      if (s_pt < 0) { const char* e = getenv("PS3_POLLTOP");
                      s_pt = e ? (long)strtoul(e, 0, 10) : 0;
                      if (s_pt < 0) s_pt = 0; }
      if (s_pt > 0) {
        enum { PT_MAX = 128 };
        static uint32_t pt_lr[PT_MAX]; static uint32_t pt_n[PT_MAX];
        static uint64_t pt_us[PT_MAX]; static int pt_used = 0;
        static uint32_t pt_tid[PT_MAX];
        static unsigned long long pt_win = 0;
        uint32_t lr = (uint32_t)ctx->lr;
        int i = 0;
        for (; i < pt_used; i++) if (pt_lr[i] == lr) break;
        if (i == pt_used && pt_used < PT_MAX) {
            pt_lr[pt_used] = lr;
            /* The thread matters as much as the site: "who is waiting" is the
             * half that says whether a poll is the engine idling or the main
             * thread stuck. */
            pt_tid[pt_used] = (uint32_t)ctx->thread_id;
            pt_used++;
        }
        if (i < PT_MAX) { pt_n[i]++; pt_us[i] += usec; }
        { extern unsigned long long ps3_qpc_us(void);
          unsigned long long now = ps3_qpc_us();
          if (!pt_win) pt_win = now;
          else if (now - pt_win >= (unsigned long long)s_pt * 1000000ull) {
            fprintf(stderr, "--- usleep poll sites (last %lds) ---\n", s_pt);
            for (int k = 0; k < 8; k++) {
              int best = -1;
              for (int j = 0; j < pt_used; j++)
                if (pt_n[j] && (best < 0 || pt_n[j] > pt_n[best])) best = j;
              if (best < 0) break;
              fprintf(stderr, "  %8u calls  %6llums slept  tid=%-3u lr=0x%08X\n",
                      pt_n[best], (unsigned long long)(pt_us[best] / 1000),
                      pt_tid[best], pt_lr[best]);
              pt_n[best] = 0;
            }
            fflush(stderr);
            for (int j = 0; j < pt_used; j++) { pt_n[j] = 0; pt_us[j] = 0; }
            pt_win = now;
          } } } }

    /* PS3_WAIT_OBJ=<lr-hex>: when a usleep spin is reached from this return
     * address, dump the registers and the object they point at. A poll loop
     * tells you WHERE it is spinning; this tells you WHAT it is spinning on,
     * which is the part you actually need to find who never releases it. */
    { static long s_wo = -1;
      if (s_wo < 0) { const char* e = getenv("PS3_WAIT_OBJ");
                      s_wo = e ? (long)strtoul(e, 0, 16) : 0; }
      if (s_wo && (uint32_t)ctx->lr == (uint32_t)s_wo) {
        static int _n = 0;
        if (_n++ < 8) {
          /* Dump the words at EVERY plausible object register, not just r29.
           * Which register holds the object is per-title -- r29 was right for
           * the title this was written for and is a spin COUNTER in Guitar
           * Hero III, where the object is in r30/r31. Printing one guess makes
           * the tool silently report the wrong memory as "the thing it waits
           * on", which is worse than printing nothing. */
          fprintf(stderr, "[wait-obj] lr=0x%08X sleep=%lluus", (uint32_t)ctx->lr,
                  (unsigned long long)usec);
          static const int regs[] = { 28, 29, 30, 31, 3 };
          for (unsigned ri = 0; ri < sizeof regs / sizeof regs[0]; ri++) {
            const int r = regs[ri];
            const uint32_t o = (uint32_t)ctx->gpr[r];
            fprintf(stderr, "  r%d=0x%08X", r, o);
            /* Only deref something that looks like a guest pointer: a small
             * integer is a count, and dumping "memory at 4" is noise. */
            if (vm_base && o >= 0x10000u) {
              fprintf(stderr, "[");
              for (int w = 0; w < 4; w++) {
                const uint8_t* q = vm_base + o + (unsigned)w * 4u;
                uint32_t v = ((uint32_t)q[0] << 24) | ((uint32_t)q[1] << 16) |
                             ((uint32_t)q[2] << 8)  | (uint32_t)q[3];
                fprintf(stderr, "%s%08X", w ? " " : "", v);
              }
              fprintf(stderr, "]");
            }
          }
          fprintf(stderr, "\n"); fflush(stderr);
        } } }

    /* POLLSITE: resolve the host chain of the 1ms poller (LBP bringup) to
     * guest functions -- names the stage that is starving. */
    { static int _ps = -1; if (_ps < 0) _ps = getenv("POLLSITE") ? 12 : 0;
      if (_ps > 0 && usec == 1000) { _ps--;
        extern void ppu_log_host_chain(const char*);
        ppu_log_host_chain("usleep1ms"); } }

    ppu_thread_wait_begin(ctx, "timer_usleep", usec, 0);
#ifdef _WIN32
    /* Use high-resolution sleep via waitable timer for better precision */
    if (usec >= 1000) {
        if (!lv2_wait_timer_usec(usec)) {
            Sleep((DWORD)(usec / 1000));
        }
    } else if (usec > 0) {
        const uint64_t min_block = lv2_short_sleep_min_us();
        if (min_block > 0 && usec >= min_block) {
            if (!lv2_wait_timer_usec(usec)) {
                lv2_spin_usec(usec);
            }
        } else {
            /* Keep sub-150 us frame-path polls spinning to avoid scheduler
             * timer overshoot (~500 us) on tight sync checks. */
            lv2_spin_usec(usec);
        }
    }
#else
    if (usec > 0) {
        struct timespec ts;
        ts.tv_sec  = (time_t)(usec / 1000000);
        ts.tv_nsec = (long)((usec % 1000000) * 1000);
        nanosleep(&ts, NULL);
    }
#endif
    ppu_thread_wait_end(ctx);

    return CELL_OK;
}
int64_t sys_timer_usleep(ppu_context* ctx)
{
    if (!loadtime_on()) return sys_timer_usleep_untraced(ctx);
    const unsigned long long start = loadtime_us();
    const unsigned long long requested = LV2_ARG_U64(ctx, 0);
    char detail[224];
    snprintf(detail,sizeof detail,"start_us=%llu usec=%llu guest_tid=%llu",start,requested,(unsigned long long)ctx->thread_id);
    loadtime_event("wait_usleep_begin",detail);
    const int64_t result = sys_timer_usleep_untraced(ctx);
    if (loadtime_on()) {
        const unsigned long long end = loadtime_us();
        snprintf(detail,sizeof detail,"start_us=%llu end_us=%llu dur_us=%llu result=%lld usec=%llu guest_tid=%llu",start,end,end-start,(long long)result,requested,(unsigned long long)ctx->thread_id);
        loadtime_event("wait_usleep_end",detail);
    }
    return result;
}


/* ---------------------------------------------------------------------------
 * sys_timer_sleep
 *
 * r3 = seconds
 * -----------------------------------------------------------------------*/
static int64_t sys_timer_sleep_untraced(ppu_context* ctx)
{
    uint32_t sec = LV2_ARG_U32(ctx, 0);

#ifdef _WIN32
    Sleep((DWORD)(ps3_warp_usec((uint64_t)sec * 1000000ull) / 1000));   /* GUEST_TIME_WARP */
#else
    sleep(sec);
#endif

    return CELL_OK;
}
int64_t sys_timer_sleep(ppu_context* ctx)
{
    if (!loadtime_on()) return sys_timer_sleep_untraced(ctx);
    const unsigned long long start = loadtime_us();
    const unsigned long long requested = LV2_ARG_U64(ctx, 0);
    char detail[224];
    snprintf(detail,sizeof detail,"start_us=%llu sec=%llu guest_tid=%llu",start,requested,(unsigned long long)ctx->thread_id);
    loadtime_event("wait_sleep_begin",detail);
    const int64_t result = sys_timer_sleep_untraced(ctx);
    if (loadtime_on()) {
        const unsigned long long end = loadtime_us();
        snprintf(detail,sizeof detail,"start_us=%llu end_us=%llu dur_us=%llu result=%lld sec=%llu guest_tid=%llu",start,end,end-start,(long long)result,requested,(unsigned long long)ctx->thread_id);
        loadtime_event("wait_sleep_end",detail);
    }
    return result;
}


/* ---------------------------------------------------------------------------
 * sys_time_get_current_time
 *
 * r3 = pointer to receive seconds (u64*)
 * r4 = pointer to receive nanoseconds (u64*)
 * -----------------------------------------------------------------------*/
int64_t sys_time_get_current_time(ppu_context* ctx)
{
    uint32_t sec_addr  = LV2_ARG_PTR(ctx, 0);
    uint32_t nsec_addr = LV2_ARG_PTR(ctx, 1);

    uint64_t sec, nsec;

#ifdef _WIN32
    ensure_qpc_init();
    LARGE_INTEGER now;
    QueryPerformanceCounter(&now);
    now.QuadPart = ps3_warp_qpc(now.QuadPart);   /* GUEST_TIME_WARP */

    /* Convert QPC to seconds + nanoseconds */
    sec  = (uint64_t)(now.QuadPart / s_qpc_freq.QuadPart);
    uint64_t remainder = (uint64_t)(now.QuadPart % s_qpc_freq.QuadPart);
    nsec = (remainder * 1000000000ULL) / (uint64_t)s_qpc_freq.QuadPart;
#else
    struct timespec ts;
    clock_gettime(CLOCK_REALTIME, &ts);
    sec  = (uint64_t)ts.tv_sec;
    nsec = (uint64_t)ts.tv_nsec;
#endif

    if (sec_addr != 0) {
        write_be64(sec_addr, sec);
    }
    if (nsec_addr != 0) {
        write_be64(nsec_addr, nsec);
    }

    return CELL_OK;
}

/* ---------------------------------------------------------------------------
 * sys_time_get_timebase_frequency
 *
 * Returns the PS3 timebase frequency in r3.
 * -----------------------------------------------------------------------*/
int64_t sys_time_get_timebase_frequency(ppu_context* ctx)
{
    (void)ctx;
    return (int64_t)PS3_TIMEBASE_FREQ;
}

/* ---------------------------------------------------------------------------
 * Periodic timer thread
 * -----------------------------------------------------------------------*/

/* Forward declaration */
static void timer_send_event(sys_timer_info* t);

#ifdef _WIN32
static DWORD WINAPI timer_thread_proc(LPVOID param)
{
    sys_timer_info* t = (sys_timer_info*)param;

    /* [MOD] High-resolution waitable timer. The old WaitForSingleObject(
     * stop_event, ms) loop floored every period to whole milliseconds and
     * forced sub-ms periods to 1ms, drifting guest pacing clocks (a 30us
     * LV2 timer fired every ~1ms). SetWaitableTimer counts 100ns units and
     * re-signals automatically for periodic due times, so the host clock
     * matches LV2's high-res contract. */
    HANDLE timer = CreateWaitableTimerW(NULL, FALSE, NULL);
    if (!timer) return 0;

    LONG period100ns = 0;
    if (!t->one_shot) {
        /* LONG saturates at ~214.7s of period; clamp (no guest timer that
         * long is pacing-sensitive). */
        uint64_t p = t->period_usec * 10ull;
        period100ns = (p > 0x7FFFFFFFull) ? (LONG)0x7FFFFFFF : (LONG)p;
    }
    LARGE_INTEGER due;
    due.QuadPart = -((LONGLONG)t->delay_usec * 10); /* negative = relative */
    SetWaitableTimer(timer, &due, period100ns, NULL, NULL, FALSE);

    HANDLE hs[2] = { t->stop_event, timer };
    while (t->running) {
        DWORD r = WaitForMultipleObjects(2, hs, FALSE, INFINITE);
        if (r == WAIT_OBJECT_0) break;          /* stop signaled */
        if (r == WAIT_OBJECT_0 + 1) {           /* expired */
            timer_send_event(t);
            if (t->one_shot) break;
            continue;
        }
        break;
    }

    CancelWaitableTimer(timer);
    CloseHandle(timer);
    return 0;
}
#else
static void* timer_thread_proc(void* param)
{
    sys_timer_info* t = (sys_timer_info*)param;

    pthread_mutex_lock(&t->mtx);
    uint64_t remaining = t->delay_usec;
    while (!t->stop_flag) {
        struct timespec ts;
        clock_gettime(CLOCK_REALTIME, &ts);
        ts.tv_sec  += (time_t)(remaining / 1000000);
        ts.tv_nsec += (long)((remaining % 1000000) * 1000);
        if (ts.tv_nsec >= 1000000000L) {
            ts.tv_sec++;
            ts.tv_nsec -= 1000000000L;
        }

        int rc = pthread_cond_timedwait(&t->cv, &t->mtx, &ts);
        if (t->stop_flag) break;

        if (rc == ETIMEDOUT) {
            pthread_mutex_unlock(&t->mtx);
            timer_send_event(t);
            pthread_mutex_lock(&t->mtx);
            if (t->one_shot) break;
            remaining = t->period_usec;
        }
    }
    pthread_mutex_unlock(&t->mtx);

    return NULL;
}
#endif

static void timer_send_event(sys_timer_info* t)
{
    if (t->event_queue_id <= 0 || t->event_queue_id > SYS_EVENT_QUEUE_MAX)
        return;

    sys_event_queue_info* q = &g_sys_event_queues[t->event_queue_id - 1];
    if (!q->active)
        return;

    /* [MOD] Producer visibility (first 8 fires per timer): ties a woken
     * event_queue_receive to the timer that fed it. */
    { static unsigned char n_fire[SYS_TIMER_MAX + 1];
      const unsigned ti = (unsigned)(t - g_sys_timers) + 1u;
      if (ti <= SYS_TIMER_MAX && n_fire[ti] < 8) {
          n_fire[ti]++;
          fprintf(stderr, "[MOD][timer] fire timer=%u -> q=%d src=0x%llX d1=0x%llX (n=%u)\n",
                  ti, t->event_queue_id, (unsigned long long)t->source,
                  (unsigned long long)t->data1, n_fire[ti]);
      } }

    sys_event_t evt;
    evt.source = t->source;
    evt.data1  = t->data1;
    evt.data2  = 0;
    evt.data3  = 0;

    /* Push event (ignore if queue full) */
#ifdef _WIN32
    EnterCriticalSection(&q->lock);
#else
    pthread_mutex_lock(&q->lock);
#endif

    if (q->count < q->capacity) {
        q->buffer[q->tail] = evt;
        q->tail = (q->tail + 1) % q->capacity;
        q->count++;
#ifdef _WIN32
        WakeConditionVariable(&q->not_empty);
#else
        pthread_cond_signal(&q->not_empty);
#endif
    }

#ifdef _WIN32
    LeaveCriticalSection(&q->lock);
#else
    pthread_mutex_unlock(&q->lock);
#endif
}

/* ---------------------------------------------------------------------------
 * sys_timer_create
 *
 * r3 = pointer to receive timer ID (u32*)
 * -----------------------------------------------------------------------*/
int64_t sys_timer_create(ppu_context* ctx)
{
    uint32_t id_out_addr = LV2_ARG_PTR(ctx, 0);

    int slot = -1;
    for (int i = 0; i < SYS_TIMER_MAX; i++) {
        if (!g_sys_timers[i].active) { slot = i; break; }
    }
    if (slot < 0)
        return (int64_t)(int32_t)CELL_EAGAIN;

    sys_timer_info* t = &g_sys_timers[slot];
    memset(t, 0, sizeof(*t));
    t->active  = 1;
    t->running = 0;
    t->event_queue_id = 0;

#ifdef _WIN32
    t->stop_event    = NULL;
    t->thread_handle = NULL;
    t->timer_handle  = NULL;
#else
    pthread_mutex_init(&t->mtx, NULL);
    pthread_cond_init(&t->cv, NULL);
    t->stop_flag = 0;
#endif

    uint32_t timer_id = (uint32_t)(slot + 1);
    if (id_out_addr != 0) {
        write_be32(id_out_addr, timer_id);
    }

    { static int _n = 0; if (_n++ < 32)
        fprintf(stderr, "[MOD][timer] create -> id=%u\n", timer_id); }

    return CELL_OK;
}

/* ---------------------------------------------------------------------------
 * sys_timer_destroy
 *
 * r3 = timer_id
 * -----------------------------------------------------------------------*/
int64_t sys_timer_destroy(ppu_context* ctx)
{
    uint32_t timer_id = LV2_ARG_U32(ctx, 0);

    if (timer_id == 0 || timer_id > SYS_TIMER_MAX)
        return (int64_t)(int32_t)CELL_ESRCH;

    sys_timer_info* t = &g_sys_timers[timer_id - 1];
    if (!t->active)
        return (int64_t)(int32_t)CELL_ESRCH;

    /* Stop if running */
    if (t->running) {
        t->running = 0;
#ifdef _WIN32
        if (t->stop_event) SetEvent(t->stop_event);
        if (t->thread_handle) {
            WaitForSingleObject(t->thread_handle, 3000);
            CloseHandle(t->thread_handle);
        }
        if (t->stop_event) CloseHandle(t->stop_event);
#else
        pthread_mutex_lock(&t->mtx);
        t->stop_flag = 1;
        pthread_cond_signal(&t->cv);
        pthread_mutex_unlock(&t->mtx);
        pthread_join(t->thread, NULL);
        pthread_mutex_destroy(&t->mtx);
        pthread_cond_destroy(&t->cv);
#endif
    }

    fprintf(stderr, "[MOD][timer] destroy id=%u (q was %d)\n", timer_id, t->event_queue_id);

    t->active = 0;
    return CELL_OK;
}

/* ---------------------------------------------------------------------------
 * sys_timer_connect_event_queue
 *
 * r3 = timer_id
 * r4 = queue_id
 * r5 = source
 * r6 = data1
 * -----------------------------------------------------------------------*/
int64_t sys_timer_connect_event_queue(ppu_context* ctx)
{
    uint32_t timer_id = LV2_ARG_U32(ctx, 0);
    uint32_t queue_id = LV2_ARG_U32(ctx, 1);
    uint64_t source   = LV2_ARG_U64(ctx, 2);
    uint64_t data1    = LV2_ARG_U64(ctx, 3);

    if (timer_id == 0 || timer_id > SYS_TIMER_MAX)
        return (int64_t)(int32_t)CELL_ESRCH;

    sys_timer_info* t = &g_sys_timers[timer_id - 1];
    if (!t->active)
        return (int64_t)(int32_t)CELL_ESRCH;

    if (queue_id == 0 || queue_id > SYS_EVENT_QUEUE_MAX)
        return (int64_t)(int32_t)CELL_ESRCH;

    t->event_queue_id = (int32_t)queue_id;
    t->source         = source;
    t->data1          = data1;

    fprintf(stderr, "[MOD][timer] connect timer=%u -> queue=%u src=0x%llX data1=0x%llX\n",
            timer_id, queue_id, (unsigned long long)source, (unsigned long long)data1);

    return CELL_OK;
}

/* ---------------------------------------------------------------------------
 * sys_timer_disconnect_event_queue
 *
 * r3 = timer_id
 * -----------------------------------------------------------------------*/
int64_t sys_timer_disconnect_event_queue(ppu_context* ctx)
{
    uint32_t timer_id = LV2_ARG_U32(ctx, 0);

    if (timer_id == 0 || timer_id > SYS_TIMER_MAX)
        return (int64_t)(int32_t)CELL_ESRCH;

    sys_timer_info* t = &g_sys_timers[timer_id - 1];
    if (!t->active)
        return (int64_t)(int32_t)CELL_ESRCH;


    fprintf(stderr, "[MOD][timer] disconnect timer=%u (was q=%d)\n", timer_id, t->event_queue_id);
    t->event_queue_id = 0;
    return CELL_OK;
}

/* ---------------------------------------------------------------------------
 * sys_timer_start
 *
 * r3 = timer_id
 * r4 = base_time (absolute start time, 0 = now)
 * r5 = period_usec
 * -----------------------------------------------------------------------*/
int64_t sys_timer_start(ppu_context* ctx)
{
    uint32_t timer_id  = LV2_ARG_U32(ctx, 0);
    uint64_t base_time = LV2_ARG_U64(ctx, 1);
    uint64_t period    = LV2_ARG_U64(ctx, 2);

    if (timer_id == 0 || timer_id > SYS_TIMER_MAX)
        return (int64_t)(int32_t)CELL_ESRCH;

    sys_timer_info* t = &g_sys_timers[timer_id - 1];
    if (!t->active)
        return (int64_t)(int32_t)CELL_ESRCH;

    if (t->running)
        return (int64_t)(int32_t)CELL_EBUSY;

    /* [MOD] PS3 semantics restored: period == 0 is a ONE-SHOT timer that
     * fires once at the absolute base_time; a periodic timer fires first at
     * base_time (0 = now, i.e. one full period from now) and then every
     * period. The old code rejected period==0 outright and ignored
     * base_time entirely, so every one-shot LV2 wait failed EINVAL. */
    const int one_shot = (period == 0);
    if (one_shot && base_time == 0)
        return (int64_t)(int32_t)CELL_EINVAL; /* one-shot needs a fire time */

    uint64_t delay_us;
    if (base_time != 0) {
        /* base_time is absolute in the same clock domain
         * sys_time_get_current_time reports; convert to a relative delay.
         * A periodic timer whose base already passed fires on the next
         * tick rather than at base + k*period -- close enough for every
         * pacing use. */
        extern unsigned long long ps3_qpc_us(void);
        uint64_t now = ps3_qpc_us();
        delay_us = (base_time > now) ? (base_time - now) : 0;
    } else {
        delay_us = period;
    }
    if (delay_us > 0x7FFFFFFFFFFFFFFFull / 10ull)
        delay_us = 0x7FFFFFFFFFFFFFFFull / 10ull; /* keep *10 in LONGLONG */

    t->base_time_us = base_time;
    t->period_usec  = period;
    t->one_shot     = one_shot;
    t->delay_usec   = delay_us;
    t->running      = 1;

    fprintf(stderr, "[MOD][timer] start id=%u %s base=0x%llX delay=%lluu period=%lluu -> q=%d\n",
            timer_id, one_shot ? "ONE-SHOT" : "periodic",
            (unsigned long long)base_time, (unsigned long long)delay_us,
            (unsigned long long)period, t->event_queue_id);

#ifdef _WIN32
#include "../platform/thread_name.h"   /* ps3_thread_setname: CPU-time attribution */
    t->stop_event    = CreateEventA(NULL, TRUE, FALSE, NULL);
    t->thread_handle = CreateThread(NULL, 0, timer_thread_proc, t, 0, NULL);
    ps3_thread_setname((uintptr_t)t->thread_handle, "sys_timer");
#else
    t->stop_flag = 0;
    pthread_create(&t->thread, NULL, timer_thread_proc, t);
#endif

    return CELL_OK;
}

/* ---------------------------------------------------------------------------
 * sys_timer_stop
 *
 * r3 = timer_id
 * -----------------------------------------------------------------------*/
int64_t sys_timer_stop(ppu_context* ctx)
{
    uint32_t timer_id = LV2_ARG_U32(ctx, 0);

    if (timer_id == 0 || timer_id > SYS_TIMER_MAX)
        return (int64_t)(int32_t)CELL_ESRCH;

    sys_timer_info* t = &g_sys_timers[timer_id - 1];
    if (!t->active)
        return (int64_t)(int32_t)CELL_ESRCH;

    if (!t->running)
        return CELL_OK;

    t->running = 0;

#ifdef _WIN32
    if (t->stop_event) SetEvent(t->stop_event);
    if (t->thread_handle) {
        WaitForSingleObject(t->thread_handle, 3000);
        CloseHandle(t->thread_handle);
        t->thread_handle = NULL;
    }
    if (t->stop_event) {
        CloseHandle(t->stop_event);
        t->stop_event = NULL;
    }
#else
    pthread_mutex_lock(&t->mtx);
    t->stop_flag = 1;
    pthread_cond_signal(&t->cv);
    pthread_mutex_unlock(&t->mtx);
    pthread_join(t->thread, NULL);
#endif

    return CELL_OK;
}

/* ---------------------------------------------------------------------------
 * sys_timer_get_information
 *
 * r3 = timer_id
 * r4 = sys_timer_information_t* { u64 next_expire; u64 period; s32 state; }
 * state: 1 = SYS_TIMER_STATE_RUN, 0 = SYS_TIMER_STATE_STOP.
 * -----------------------------------------------------------------------*/
int64_t sys_timer_get_information(ppu_context* ctx)
{
    uint32_t timer_id  = LV2_ARG_U32(ctx, 0);
    uint32_t info_addr = LV2_ARG_PTR(ctx, 1);

    if (timer_id == 0 || timer_id > SYS_TIMER_MAX)
        return (int64_t)(int32_t)CELL_ESRCH;

    sys_timer_info* t = &g_sys_timers[timer_id - 1];
    if (!t->active)
        return (int64_t)(int32_t)CELL_ESRCH;

    if (info_addr != 0) {
        uint64_t next_expire = 0;
        if (t->running) {
            if (t->one_shot) {
                next_expire = t->base_time_us;
            } else {
                /* UNKNOWN: the precise next expiry lives inside the host
                 * waitable timer; report now+period, which is what guests
                 * use this call for (deadline math) to within one period. */
                extern unsigned long long ps3_qpc_us(void);
                next_expire = ps3_qpc_us() + t->period_usec;
            }
        }
        write_be64(info_addr + 0,  next_expire);
        write_be64(info_addr + 8,  t->one_shot ? 0 : t->period_usec);
        write_be32(info_addr + 16, t->running ? 1u : 0u);
        write_be32(info_addr + 20, 0);
    }

    { static int _n = 0; if (_n++ < 8)
        fprintf(stderr, "[MOD][timer] get_information id=%u state=%d\n",
                timer_id, t->running ? 1 : 0); }

    return CELL_OK;
}

/* ---------------------------------------------------------------------------
 * Registration
 *
 * The historical syscall-number collisions with the event-flag table
 * (141/142/145) are resolved -- lv2_syscall_table.h now defines
 * SYS_EVENT_FLAG_WAIT=85 / SYS_TIMER_USLEEP=141 etc. as distinct slots --
 * so every handler below registers plainly; no last-registration-wins.
 * -----------------------------------------------------------------------*/
void sys_timer_init(lv2_syscall_table* tbl)
{
    memset(g_sys_timers, 0, sizeof(g_sys_timers));

#ifdef _WIN32
    ensure_qpc_init();
#endif

    lv2_syscall_register(tbl, SYS_TIMER_CREATE,                   sys_timer_create);
    lv2_syscall_register(tbl, SYS_TIMER_DESTROY,                  sys_timer_destroy);
    lv2_syscall_register(tbl, SYS_TIMER_START,                    sys_timer_start);
    lv2_syscall_register(tbl, SYS_TIMER_STOP,                     sys_timer_stop);
    lv2_syscall_register(tbl, SYS_TIMER_CONNECT_EVENT_QUEUE,      sys_timer_connect_event_queue);
    lv2_syscall_register(tbl, SYS_TIMER_DISCONNECT_EVENT_QUEUE,   sys_timer_disconnect_event_queue);
    lv2_syscall_register(tbl, SYS_TIMER_GET_INFORMATION,          sys_timer_get_information);

    lv2_syscall_register(tbl, SYS_TIME_GET_TIMEBASE_FREQUENCY, sys_time_get_timebase_frequency);

    /* Time / sleep syscalls */
    lv2_syscall_register(tbl, SYS_TIMER_USLEEP,            sys_timer_usleep);
    lv2_syscall_register(tbl, SYS_TIMER_SLEEP,             sys_timer_sleep);
    lv2_syscall_register(tbl, SYS_TIME_GET_CURRENT_TIME,   sys_time_get_current_time);
}
