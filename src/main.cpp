/*
 * ps3recomp game project -- entry point template.
 *
 * This is the runner. It boots a lifted title through the toolkit's PPU
 * scaffold: allocate the flat guest VM, load the PPU ELF named on the command
 * line, register the lifted function table and the HLE NID handlers, start a
 * frame clock, and dispatch the entry OPD.
 *
 * The scaffold does the work; nothing below reimplements it. ppu_load_elf,
 * ppu_recomp_register, ppu_hle_init, ppu_sysprx_register, ppu_fs_register,
 * lv2_init_syscalls and ppu_run all come from the toolkit, compiled into this
 * project from PS3RECOMP_DIR (see CMakeLists.txt). What is left here is the
 * part a port owns: which backend to present through, how the frame clock is
 * paced, and whatever diagnostics the title turns out to need.
 *
 * runtime/ppu/tests/boot_main.cpp in the toolkit is the same boot in its
 * fully-instrumented form -- crash filter, hang watchdog, guest-PC sampling
 * profiler. Read it when a boot goes wrong; copy from it what the title
 * needs. It is deliberately not what a fresh project starts with.
 *
 * The one part that IS duplicated from it is the frame clock below, because a
 * port is expected to change its pacing and a shared one would be the wrong
 * shape for that. It was copied faithfully, comments and all. If a pacing bug
 * is fixed in one of the two, look at the other.
 *
 * This builds on Windows, macOS and Linux. CI builds and runs it against the
 * boot smoke title on the last two, and compile-checks it against clang-cl on
 * the first (tools/check_ppu_scaffold.py).
 */

/* The lifter's generated header, which declares ppu_context and the function
 * table. It comes first: everything below is written against that struct. */
#include "ppu_recomp.h"

/* The Win32 names -- Sleep, GetTickCount64, CreateThread, InterlockedIncrement,
 * VirtualAlloc, the scalar typedefs -- from one place. On Windows this is a
 * passthrough to <windows.h>; off Windows the toolkit's shim supplies the same
 * names over pthreads and mmap, so the call sites below are written once. */
#include "win32_compat.h"
#include "thread_name.h"   /* ps3_thread_setname */
#include "ps3emu/loadtime_trace.h"   /* #11 load-stage timing (observer) */
#ifdef PORT_ENABLE_JOB_CAPTURE
#include "motorstorm/job_capture_control.h"
#endif
#include "pgo_profile_flush.h"  /* a --pgo-generate build writes its raw profile (#386) */
#include "motorstorm/no_dialogs.h"   /* a diagnostic build writes its reports to stderr, not to a dialog */
#if defined(MOTORSTORM_DEFORMATION_DEPTH_OBSERVER)
#include "motorstorm/deformation_depth_observer.h"
#endif
#include "vm_watch.h"               /* opt-in guest write watch (PS3RECOMP_VM_WRITE_WATCH=1) */

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifdef _WIN32
/* timeBeginPeriod: <windows.h> arrives with WIN32_LEAN_AND_MEAN set, which
 * excludes the multimedia timer API, so it is asked for by name -- and after
 * windows.h, since timeapi.h uses UINT. No shim exists off Windows because
 * there is nothing to shim: the 15.6 ms default timer granularity this works
 * around is a Windows problem. */
#include <timeapi.h>
#endif

/* ---------------------------------------------------------------------------
 * What the scaffold gives this file
 * -----------------------------------------------------------------------*/
extern "C" {
uint32_t ppu_load_elf(const char* path);      /* ELF -> guest RAM, returns entry OPD */
void     ppu_recomp_register(void);           /* generated: lifted table -> address map */
void     ppu_hle_init(void);                  /* firmware import NID -> HLE handler */
void     ppu_sysprx_register(void);           /* boot-critical CRT (sys_initialize_tls, ...) */
void     ppu_fs_register(void);               /* cellFs over the real game directory */
void     lv2_init_syscalls(void);             /* the lv2 syscall table */
int      ppu_run(uint32_t entry_opd, uint32_t stack_top);

/* This project's own: load whatever real system PRX modules the title needs
 * into guest RAM and register their exports. stubs.cpp has the empty version
 * a game with no lifted PRX wants. */
void     ps3_load_prx_modules(void);

extern const char* ppu_vfs_root;              /* host dir the PS3 mount points map into */

/* The status the guest handed to sys_process_exit. A title that exits that way
 * never returns through ppu_run, so this is only read on the path where the
 * entry function unwound instead. */
extern int     g_sys_process_exit_called;
extern int32_t g_sys_process_exit_code;

/* Host-provided symbols the runtime and the HLE libraries link against. */
uint8_t* vm_base = nullptr;
extern uint32_t ppu_vm_size;                  /* ppu_loader.cpp: the OOB guard */

/* Guest-callback dispatch. g_ps3_guest_caller is the hook the HLE runtime
 * calls back into recompiled code through -- cellSysutil events and the GCM
 * vblank/flip handlers. ppu_guest_call does the OPD -> dispatch. */
typedef void (*ps3_guest_caller_fn)(uint32_t, uint64_t, uint64_t, uint64_t, uint64_t,
                                    uint64_t, uint64_t, uint64_t, uint64_t);
extern ps3_guest_caller_fn g_ps3_guest_caller;
uint64_t ppu_guest_call(uint32_t, uint64_t, uint64_t, uint64_t, uint64_t,
                        uint64_t, uint64_t, uint64_t, uint64_t);

/* The GCM half of the frame clock. */
void     cellGcmTickVBlank(void);
void     cellGcmTickFlip(void);
int      cellGcm_take_flip_pending_synced(void);
int      cellGcm_peek_flip_pending_synced(void);
unsigned cellGcm_flip_limit_fps(void);       /* GCM_FLIP_LIMIT_FPS; 0 = off */
void     cellGcm_flip_lat_present(int phase);
void     cellGcm_flip_lat_iteration(unsigned long long ns);
int      cellGcm_flip_lat_enabled(void);
void     cellGcm_rsx_process_fifo(void);      /* drain get -> put */
unsigned cellGcm_flip_request_count(void);
/* A guest thread whose fence wait found the FIFO dry sets this; waiting on it
 * here instead of a blind sleep services fence/label polls at ~0ms latency. */
void*    cellGcm_fifo_kick_event(void);
}

/* ppu_loader.cpp: the opt-in PS3_SAMPLE profiler over the guest and runtime
 * code of every thread. Inert unless PS3_SAMPLE is set. C++ linkage. */
void ps3_sampler_start(void);

/* ---------------------------------------------------------------------------
 * RSX present backend
 * -----------------------------------------------------------------------*/
/* D3D12 on Windows, Metal on Apple, and the null backend's headless software
 * path anywhere else -- the same selection runtime/host/host_posix.c and the
 * toolkit's boot harness make. All three expose the same three entry points,
 * so the frame clock below is backend-agnostic. */
#if defined(_WIN32)
extern "C" int  rsx_d3d12_backend_init(uint32_t w, uint32_t h, const char* title);
extern "C" void rsx_d3d12_backend_present(void);
extern "C" int  rsx_d3d12_backend_pump_messages(void);
#  define rsx_backend_init    rsx_d3d12_backend_init
#  define rsx_backend_present rsx_d3d12_backend_present
#  define rsx_backend_pump    rsx_d3d12_backend_pump_messages
#  define RSX_BACKEND_NAME    "D3D12"
#elif defined(__APPLE__)
extern "C" int  rsx_metal_backend_init(uint32_t w, uint32_t h, const char* title);
extern "C" void rsx_metal_backend_present(void);
extern "C" int  rsx_metal_backend_pump_messages(void);
#  define rsx_backend_init    rsx_metal_backend_init
#  define rsx_backend_present rsx_metal_backend_present
#  define rsx_backend_pump    rsx_metal_backend_pump_messages
#  define RSX_BACKEND_NAME    "Metal"
#else
extern "C" int  rsx_null_backend_init(uint32_t w, uint32_t h, const char* title);
extern "C" void rsx_null_backend_present(void);
extern "C" int  rsx_null_backend_pump_messages(void);
#  define rsx_backend_init    rsx_null_backend_init
#  define rsx_backend_present rsx_null_backend_present
#  define rsx_backend_pump    rsx_null_backend_pump_messages
#  define RSX_BACKEND_NAME    "null (headless software)"
#endif

/* ---------------------------------------------------------------------------
 * Configuration
 * -----------------------------------------------------------------------*/
/* The flat VM must span every region the PS3 memory map uses, not just the
 * game image: sys_ppu_thread_create puts thread stacks at 0xD0000000, so a
 * smaller arena makes every spawned thread's stack access out of bounds. */
#define VM_SIZE       0x100010000ull   /* the full 32-bit guest space + a 64K guard */
#define STACK_TOP     0x0FF00000u      /* main-thread stack, below the 0x10000000 segment */
#define WINDOW_WIDTH  1280
#define WINDOW_HEIGHT 720

/* ---------------------------------------------------------------------------
 * Frame clock
 * -----------------------------------------------------------------------*/
/* On real hardware the RSX raises a vblank interrupt about 60 times a second
 * and that is what drives the game's frame loop. With no RSX it is synthesized
 * here: a host thread calls cellGcmTickVBlank/TickFlip, which invoke the
 * handlers the guest registered, and drains the GCM FIFO. Without this the
 * title initialises, registers its handlers and then waits forever.
 *
 * The ticks are driven off real elapsed time rather than off how long present()
 * took: a hidden or occluded window makes present block hard, and pacing the
 * ticks behind it paces the whole game behind it. The loop runs at a fast
 * (~1 ms) cadence so the FIFO drain -- the thing every guest fence and label
 * poll waits on -- never waits a 16 ms beat, while vblank/flip completions
 * fire only on the 59.94 Hz beats. */
static volatile LONG g_frames_presented = 0;

/* Frames handed to the backend at a guest FLIP boundary -- one per frame the
 * guest actually finished. The presents made before the guest's first flip, so
 * a fresh window is not left blank through a long boot, carry no guest frame
 * and are deliberately not counted. */
extern "C" unsigned ppu_boot_frames_presented(void)
{
    return (unsigned)g_frames_presented;
}

static void present_guest_frame(void)
{
    rsx_backend_present();
    /* This thread increments and guest threads read, so interlocked rather
     * than a volatile ++, which on arm64 is neither atomic nor a fence. */
    InterlockedIncrement(&g_frames_presented);
}

/* ---------------------------------------------------------------------------
 * Present limit
 * -----------------------------------------------------------------------*/
/* GCM_FLIP_LIMIT_FPS=<N> presents at most N guest frames a second: the frame
 * clock takes a pending flip only when at least 1 / N s passed since the
 * start of the previous present. The limit also turns on the prompt flip
 * completion (cellGcmSys.c), so the guest main thread waits in
 * cellGcmSetWaitFlip for the rest of the period and the game loop runs at
 * the limit.
 *
 * The hold is a return, never a wait: the loop keeps its vblank beats and
 * its FIFO drain. A frame slower than the period is not held. The first
 * flip is not held, so a boot, a menu change or a pause longer than the
 * period presents its next flip at once. With the limit off (fps 0), these
 * functions return before they touch anything. */
static unsigned long long s_flip_limit_present_ns;   /* start of the previous present */
static unsigned s_flip_limit_presents;               /* guest frames presented */
static unsigned s_flip_limit_holds;                  /* held flips; the first prints the run log line */

/* Frame clock time in ns, from its first read. Frame clock thread only. */
static unsigned long long frame_clock_ns(void)
{
#ifdef _WIN32
    static LARGE_INTEGER origin, freq;
    LARGE_INTEGER now;
    if (!freq.QuadPart) { QueryPerformanceFrequency(&freq); QueryPerformanceCounter(&origin); }
    QueryPerformanceCounter(&now);
    return (unsigned long long)((double)(now.QuadPart - origin.QuadPart) * 1e9 / (double)freq.QuadPart);
#else
    static ULONGLONG origin;
    if (!origin) origin = GetTickCount64();
    return (GetTickCount64() - origin) * 1000000ull;
#endif
}

/* GCM_FLIP_LIMIT_GRID=1 (default off): the holds of GCM_FLIP_LIMIT_FPS
 * follow a deadline grid (see frame_clock_iteration). Read once. */
static int flip_limit_grid_on(void)
{
    static int on = -1;
    if (on < 0) {
        const char* e = getenv("GCM_FLIP_LIMIT_GRID");
        on = e && e[0] == '1' && !e[1];
    }
    return on;
}

/* The period of the limit in ns; 0 when the limit is off. */
static unsigned long long flip_limit_period_ns(unsigned fps)
{
    return fps ? 1000000000ull / fps : 0;
}

/* 1 while a pending flip has to wait for the end of its period. */
static int flip_limit_holds(unsigned fps)
{
    const unsigned long long period = flip_limit_period_ns(fps);
    if (!period || !s_flip_limit_presents || !cellGcm_peek_flip_pending_synced()) return 0;
    const unsigned long long now = frame_clock_ns();
    if (now - s_flip_limit_present_ns >= period) return 0;
    if (!s_flip_limit_holds++)
        fprintf(stderr, "[FPSLIMIT] fps=%u prompt=1\n", fps);
    return 1;
}

/* Length of the next wait of the loop, in 100 ns units: the slice, or less
 * when the current period of the limit ends before the slice ends, so that
 * a held flip is taken at its deadline and not one slice later. The result
 * is 1 to the slice. */
static unsigned flip_limit_slice_100ns(unsigned fps, unsigned slice_100ns)
{
    const unsigned long long period = flip_limit_period_ns(fps);
    if (!period || !s_flip_limit_presents) return slice_100ns;
    const unsigned long long now = frame_clock_ns();
    const unsigned long long end = s_flip_limit_present_ns + period;
    if (now >= end) return slice_100ns;
    const unsigned to_due = (unsigned)((end - now) / 100 + 1);
    return to_due < slice_100ns ? to_due : slice_100ns;
}

/* One fast-cadence iteration of the frame loop: pump window messages, drain
 * the FIFO, present a completed flip. Returns 0 when the window died; the
 * caller then stops touching the backend but keeps the vblank beats going,
 * so the guest does not hang behind a closed window. */
static int frame_clock_iteration(int rsx_ok, unsigned flip_limit_fps)
{
    if (!rsx_ok) return 1;
    if (rsx_backend_pump() != 0) return 0;
    /* Drain FIRST, at the fast (~1 ms) cadence: titles fence every render
     * pass on an RSX label the drain writes. At a 16 ms drain each fence
     * cost a frame's worth of time (wave: six passes -> ~7 fps; the
     * MotorStorm menu sat at 13-26 fps with a ~33 ms gap between submits
     * because every wait landed on the next 16 ms beat). */
    cellGcm_rsx_process_fifo();
    /* GCM_FLIP_LIMIT_FPS: a flip that came early waits here for the end of
     * its period. The return keeps the beats and the drain of the loop
     * running; the loop ends its next wait at the end of the period. */
    if (flip_limit_holds(flip_limit_fps)) return 1;
    /* Present once the drain has consumed the flipped frame:
     * take_flip_pending_synced only fires at get==put, so the batch held is
     * exactly the completed frame (the guest blocks in WaitFlip after
     * flipping). */
    if (cellGcm_take_flip_pending_synced()) {
        /* GCM_FLIP_LIMIT_FPS: the start of this present is the reference of
         * the next hold. GCM_FLIP_LIMIT_GRID=1: a frame taken less than one
         * eighth of a period after its deadline moves the reference by one
         * period instead, so the wake and take latency after each deadline
         * does not lengthen every period (the limit is reached, not
         * undershot). A later frame starts the grid again at its take, so a
         * slow frame is never followed by a catch-up. */
        if (flip_limit_fps) {
            const unsigned long long now = frame_clock_ns();
            const unsigned long long period = flip_limit_period_ns(flip_limit_fps);
            if (flip_limit_grid_on() && s_flip_limit_presents &&
                now - s_flip_limit_present_ns < period + period / 8)
                s_flip_limit_present_ns += period;
            else
                s_flip_limit_present_ns = now;
            s_flip_limit_presents++;
        }
        present_guest_frame();
        cellGcm_flip_lat_present(1);   /* FLIP_LAT=1 diagnostic only */
        return 1;
    }
    /* Boot fallback: before the first flip, present freely so the window is
     * not left blank through a long boot. */
    if (cellGcm_flip_request_count() == 0) rsx_backend_present();
    return 1;
}

/* ---------------------------------------------------------------------------
 * Flip sequence diagnostic (MS_TEST_FLIP_SEQUENCE)
 * -----------------------------------------------------------------------*/
/* MS_TEST_FLIP_SEQUENCE=1 and MS_TEST_FLIP_ARM=<arm file> change the rate of
 * the present limit inside one run. It is the test of issue 341 at three
 * presentation rates: 10 s at 30, 5, 60 and 30 frames a second, then the
 * configured rate (GCM_FLIP_LIMIT_FPS) again.
 *
 * The sequence starts once per run, and only when the arm file exists. Write
 * that file after normal PLAY is on screen. Until the sequence starts, the
 * frame clock looks for the file at most once per FLIP_SEQUENCE_POLL_NS.
 * After the sequence it reads no file again, so a new arm file starts nothing.
 *
 * The limit stays the one of GCM_FLIP_LIMIT_FPS; only its rate changes. Each
 * pass of the loop takes its rate here. The iteration of the pass and the
 * next slice use it. A flip that waits at a change then waits for the end of
 * the period of the new rate.
 *
 * Without both variables the rate is the configured one. The loop then reads
 * no file, no variable of the environment and no clock for this. */
#define FLIP_SEQUENCE_SEGMENT_NS 10000000000ull    /* the length of one rate */
#define FLIP_SEQUENCE_POLL_NS    250000000ull      /* the time between two looks at the arm file */
static const unsigned s_flip_sequence_rates[] = { 30, 5, 60, 30 };   /* frames a second, in the order of the run */
#define FLIP_SEQUENCE_COUNT ((unsigned)(sizeof s_flip_sequence_rates / sizeof s_flip_sequence_rates[0]))
enum { FLIP_SEQUENCE_OFF, FLIP_SEQUENCE_WAITING, FLIP_SEQUENCE_RUNNING, FLIP_SEQUENCE_DONE };
static int s_flip_sequence_state;               /* FLIP_SEQUENCE_*; the frame clock thread only */
static const char* s_flip_sequence_arm;         /* MS_TEST_FLIP_ARM */
static unsigned s_flip_sequence_number;         /* the rates that started: FLIP_SEQUENCE_COUNT + 1 when the sequence ended */
static unsigned s_flip_sequence_fps;            /* the rate that is on: the configured one, or one of the sequence */
static unsigned long long s_flip_sequence_next_ns;   /* the next look at the arm file, or the end of the rate that is on */

/* Read once, at the start of the frame clock. */
static void flip_sequence_begin(unsigned configured_fps)
{
    const char* value = getenv("MS_TEST_FLIP_SEQUENCE");
    if (!value || strcmp(value, "1")) return;
    s_flip_sequence_arm = getenv("MS_TEST_FLIP_ARM");
    if (!s_flip_sequence_arm || !*s_flip_sequence_arm) return;
    s_flip_sequence_state = FLIP_SEQUENCE_WAITING;
    s_flip_sequence_fps = configured_fps;
    fprintf(stderr, "[FLIPSEQ] wait fps=%u arm=%s\n", configured_fps, s_flip_sequence_arm);
}

/* Monotonic time in ns of the host: the clock of the frame rate statistics
 * (rsx_fps_stats.c, fps_now_ns). */
static unsigned long long flip_sequence_host_ns(void)
{
    LARGE_INTEGER frequency, now;
    QueryPerformanceFrequency(&frequency);
    QueryPerformanceCounter(&now);
    return (unsigned long long)((double)now.QuadPart * 1e9 / (double)frequency.QuadPart);
}

/* The line of one change of the rate. seg is the rate that starts: 1 to
 * FLIP_SEQUENCE_COUNT for the sequence, then the configured rate. now is the
 * time of the frame clock, host_ns the time of the frame rate statistics, and
 * frames the guest frames presented before this pass. The next line ends the
 * rate that starts here. */
static void flip_sequence_log(unsigned from, unsigned long long now)
{
    fprintf(stderr, "[FLIPSEQ] seg=%u fps=%u->%u t_ns=%llu host_ns=%llu frames=%u\n",
            s_flip_sequence_number, from, s_flip_sequence_fps,
            now, flip_sequence_host_ns(), (unsigned)g_frames_presented);
}

/* The rate of the present limit for one pass of the loop. */
static unsigned flip_limit_rate(unsigned configured_fps)
{
    /* Off, or the sequence ran: the configured rate. Nothing else is read. */
    if (s_flip_sequence_state != FLIP_SEQUENCE_WAITING && s_flip_sequence_state != FLIP_SEQUENCE_RUNNING)
        return configured_fps;
    const unsigned long long now = frame_clock_ns();
    if (s_flip_sequence_state == FLIP_SEQUENCE_WAITING) {
        /* The frame clock looks for the arm file here only, once per poll. */
        if (now < s_flip_sequence_next_ns) return configured_fps;
        s_flip_sequence_next_ns = now + FLIP_SEQUENCE_POLL_NS;
        if (GetFileAttributesA(s_flip_sequence_arm) == INVALID_FILE_ATTRIBUTES) return configured_fps;
        s_flip_sequence_state = FLIP_SEQUENCE_RUNNING;
        s_flip_sequence_next_ns = now;        /* the first rate starts in this pass */
    }
    /* The ends of the rates stay at their times from the arm. A late pass (a
     * debugger pause) reports each change that it missed. */
    while (now >= s_flip_sequence_next_ns) {
        const unsigned from = s_flip_sequence_fps;
        s_flip_sequence_next_ns += FLIP_SEQUENCE_SEGMENT_NS;
        s_flip_sequence_number++;
        s_flip_sequence_fps = s_flip_sequence_number <= FLIP_SEQUENCE_COUNT
                            ? s_flip_sequence_rates[s_flip_sequence_number - 1] : configured_fps;
        if (s_flip_sequence_number > FLIP_SEQUENCE_COUNT) s_flip_sequence_state = FLIP_SEQUENCE_DONE;
        flip_sequence_log(from, now);
    }
    return s_flip_sequence_fps;
}

static DWORD WINAPI frame_clock(LPVOID)
{
    const char* title = getenv("PS3_TITLE");
    if (!title || !*title) title = "ps3recomp";

    int rsx_ok = (rsx_backend_init(WINDOW_WIDTH, WINDOW_HEIGHT, title) == 0);
    fprintf(stderr, "[rsx] %s backend init %s\n", RSX_BACKEND_NAME,
            rsx_ok ? "OK -- window open" : "FAILED");

    /* GCM_FLIP_LIMIT_FPS, read once: 0 keeps the loop as it is. */
    const unsigned flip_limit_fps = cellGcm_flip_limit_fps();
    /* The rate of the present limit in the last pass: the configured one,
     * until MS_TEST_FLIP_SEQUENCE changes it inside the loop. */
    unsigned fps = flip_limit_fps;
    flip_sequence_begin(flip_limit_fps);

#ifdef _WIN32
    /* Vblank beats at the true PS3 rate (59.94 Hz NTSC), accumulated on QPC.
     * GetTickCount64 + `next_tick += 16` quantized the beat to whole ms at
     * 62.5 Hz, which drifts against the 59.94 Hz vsync present and made every
     * flip-synced title skip beats. Accumulating qpf*1001/60000 QPC ticks
     * holds 60000/1001 Hz to within the period truncation (<=1 tick/beat). */
    LARGE_INTEGER qpf_li, qpc_li;
    QueryPerformanceFrequency(&qpf_li);
    QueryPerformanceCounter(&qpc_li);
    const ULONGLONG vblank_period = (ULONGLONG)(qpf_li.QuadPart * 1001ULL / 60000ULL);
    ULONGLONG next_tick = (ULONGLONG)qpc_li.QuadPart;
    /* A --pgo-generate build writes its raw profile here: the launcher ends a
     * run with TerminateProcess, so the exit hook of the profile runtime never
     * runs. An ordinary build drops this at once (src/pgo_profile_flush.h). */
    ULONGLONG next_profile = (ULONGLONG)qpc_li.QuadPart + qpf_li.QuadPart * PGO_PROFILE_FLUSH_SECONDS;
    /* High-resolution waitable timer for the fast cadence. Sleep() rounds to
     * the 15.6 ms scheduler tick -- and Windows 10+ ignores timeBeginPeriod
     * for unfocused processes -- which capped the FIFO-drain cadence at
     * ~64 Hz and paced guests into the 13-26 fps range. The
     * HIGH_RESOLUTION flag is precise and focus-independent (Win10 1803+).
     * The kick event is in the wait set: a fence-starved guest wakes the
     * drain immediately instead of after the timer slice. */
    HANDLE hrtimer = CreateWaitableTimerExW(NULL, NULL,
        0x00000002 /* CREATE_WAITABLE_TIMER_HIGH_RESOLUTION */, TIMER_ALL_ACCESS);
    HANDLE kick = (HANDLE)cellGcm_fifo_kick_event();
    HANDLE waits[2]; int n_waits = 0;
    if (hrtimer) waits[n_waits++] = hrtimer;
    if (kick)    waits[n_waits++] = kick;

    for (;;) {
        /* One slice of the loop: 1 ms, 100 ns units (2 ms without the
         * high-resolution timer). GCM_FLIP_LIMIT_FPS ends a slice earlier,
         * at the end of the period, and the take follows there. Each slice
         * ticks the beats and drains. */
        const unsigned slice = flip_limit_slice_100ns(fps, hrtimer ? 10000u : 20000u);
        if (hrtimer) {
            LARGE_INTEGER due; due.QuadPart = -(LONGLONG)slice;
            SetWaitableTimer(hrtimer, &due, 0, NULL, NULL, FALSE);
            WaitForMultipleObjects(n_waits, waits, FALSE, 2);
        } else if (kick) {
            WaitForSingleObject(kick, (slice + 9999) / 10000);
        } else {
            Sleep((slice + 9999) / 10000);
        }
        QueryPerformanceCounter(&qpc_li);
        ULONGLONG now = (ULONGLONG)qpc_li.QuadPart;
        if ((long long)(now - next_profile) >= 0) {
            next_profile = now + qpf_li.QuadPart * PGO_PROFILE_FLUSH_SECONDS;
            pgo_profile_flush();
        }
        while ((long long)(now - next_tick) >= 0) {
            cellGcmTickVBlank();
            /* Flip completion on the vblank beat = 59.94 Hz vsync pacing;
             * with the fast fence drain below, an unpaced guest otherwise
             * runs far past 60 fps. */
            cellGcmTickFlip();
            next_tick += vblank_period;
            /* Fell >1 s behind (debugger pause, machine sleep): resync
             * instead of machine-gunning catch-up vblanks. */
            if ((long long)(now - next_tick) > (long long)(qpf_li.QuadPart)) {
                next_tick = now;
                break;
            }
        }
        /* MS_TEST_FLIP_SEQUENCE: the rate of this pass. Its iteration and the
         * next slice use it. */
        fps = flip_limit_rate(flip_limit_fps);
        if (!frame_clock_iteration(rsx_ok, fps)) rsx_ok = 0;
        /* FLIP_LAT=1: how long beats queue behind one iteration. */
        if (cellGcm_flip_lat_enabled()) {
            LARGE_INTEGER done;
            QueryPerformanceCounter(&done);
            cellGcm_flip_lat_iteration((unsigned long long)((done.QuadPart - (LONGLONG)now) * 1000000000.0 / qpf_li.QuadPart));
        }
    }
#else
    /* POSIX: no waitable-timer API; plain sleeps are already fine-grained.
     * 17 ms whole-ms beats ~= 58.8 Hz (the smoke titles do not pace on it). */
    ULONGLONG next_tick = GetTickCount64();
    for (;;) {
        Sleep((flip_limit_slice_100ns(fps, 20000) + 9999) / 10000);   /* 2 ms; GCM_FLIP_LIMIT_FPS ends it at the end of the period */
        ULONGLONG now = GetTickCount64();
        while ((long long)(now - next_tick) >= 0) {
            cellGcmTickVBlank();
            cellGcmTickFlip();
            next_tick += 17;
            if ((long long)(now - next_tick) > 1000) { next_tick = now; break; }
        }
        fps = flip_limit_rate(flip_limit_fps);   /* MS_TEST_FLIP_SEQUENCE */
        if (!frame_clock_iteration(rsx_ok, fps)) rsx_ok = 0;
    }
#endif
    return 0;
}

/* ---------------------------------------------------------------------------
 * VFS root
 * -----------------------------------------------------------------------*/
/* Derive the directory holding PS3_GAME from the EBOOT path
 * <root>/PS3_GAME/USRDIR/EBOOT.elf -> <root>. $PS3_VFS_ROOT overrides. */
static char s_vfs_root[1024];

static void derive_vfs_root(const char* eboot)
{
    const char* env = getenv("PS3_VFS_ROOT");
    if (env && *env) { ppu_vfs_root = env; return; }

    strncpy(s_vfs_root, eboot, sizeof s_vfs_root - 1);
    for (char* p = s_vfs_root; *p; p++) if (*p == '\\') *p = '/';
    /* strip EBOOT.elf, USRDIR and PS3_GAME */
    for (int i = 0; i < 3; i++) { char* s = strrchr(s_vfs_root, '/'); if (s) *s = 0; }
    if (!s_vfs_root[0]) strcpy(s_vfs_root, ".");
    ppu_vfs_root = s_vfs_root;
}

/* ---------------------------------------------------------------------------
 * Guest VM
 * -----------------------------------------------------------------------*/
#ifdef _WIN32
/* Demand-paging for the flat VM: reserve the whole 4 GB guest space, which
 * costs no commit, and commit each 64 KB page on first access. Every 32-bit
 * guest offset is then valid, so a garbage guest pointer reads zero instead of
 * killing the process. Faults outside the arena fall through untouched. */
static LONG WINAPI vm_commit_veh(EXCEPTION_POINTERS* ep)
{
    if (ep->ExceptionRecord->ExceptionCode == EXCEPTION_ACCESS_VIOLATION) {
        ULONG_PTR fault = ep->ExceptionRecord->ExceptionInformation[1];
        uintptr_t base  = (uintptr_t)vm_base;
        if (vm_base && fault >= base && fault < base + VM_SIZE) {
            void* page = (void*)(fault & ~(uintptr_t)0xFFFF);
            /* MEM_COMMIT makes every page of the block read-write, watched or not. */
            vm_watch_change_begin(page, 0x10000);
            void* committed = VirtualAlloc(page, 0x10000, MEM_COMMIT, PAGE_READWRITE);
            vm_watch_change_end(page, 0x10000, committed != NULL);
            if (committed) return EXCEPTION_CONTINUE_EXECUTION;
        }
    }
    return EXCEPTION_CONTINUE_SEARCH;
}
#endif

static bool alloc_guest_vm(void)
{
#ifdef _WIN32
    AddVectoredExceptionHandler(1, vm_commit_veh);
    vm_base = (uint8_t*)VirtualAlloc(NULL, VM_SIZE, MEM_RESERVE, PAGE_READWRITE);
    ppu_vm_size = 0;              /* the whole space is backed; no OOB guard needed */
#else
    /* No vectored exception handlers off Windows, so the arena is committed up
     * front and lazily backed by the OS: only pages the title touches cost
     * anything. It stops below the 0xE0000000 mark, so ppu_vm_size arms the
     * loader's bounds check for what is left. */
    vm_base = (uint8_t*)calloc(1, 0xE0000000u);
    ppu_vm_size = 0xE0000000u;
#endif
    return vm_base != nullptr;
}

/* ---------------------------------------------------------------------------
 * Main
 * -----------------------------------------------------------------------*/
static void harness_guest_caller(uint32_t opd, uint64_t a0, uint64_t a1,
                                 uint64_t a2, uint64_t a3, uint64_t a4,
                                 uint64_t a5, uint64_t a6, uint64_t a7)
{
    ppu_guest_call(opd, a0, a1, a2, a3, a4, a5, a6, a7);
}

int main(int argc, char** argv)
{
    /* First: no modal dialog from the debug CRT or from WER. A dialog stops
     * the thread until a person clicks it, and an owned run has nobody there. */
    motorstorm::no_dialogs();
    if (argc < 2) {
        printf("usage: %s <PPU ELF>\n", argv[0]);
        return 2;
    }

#ifdef _WIN32
#pragma comment(lib, "winmm.lib")
    /* 1 ms timer resolution. The default granularity is about 15.6 ms, which
     * inflates every shorter wait the title makes and throttles the whole
     * thing. POSIX timers are already fine-grained. */
    timeBeginPeriod(1);
    setvbuf(stdout, NULL, _IONBF, 0);   /* unbuffered: do not lose prints on a kill */
#endif

    printf("=== ps3recomp game runner ===\n");

#ifdef PORT_ENABLE_JOB_CAPTURE
    if (!job_capture_control_start()) {
        fprintf(stderr, "ERROR: job capture setup failed\n");
        return 1;
    }
#endif

    if (!alloc_guest_vm()) {
        fprintf(stderr, "ERROR: could not allocate the guest address space\n");
        return 1;
    }
    if (loadtime_on()) loadtime_event("boot", "stage=vm_alloc");
    /* After alloc_guest_vm: the watch's handler then runs before vm_commit_veh. */
    vm_watch_enable();

    uint32_t entry = ppu_load_elf(argv[1]);
    if (!entry) {
        fprintf(stderr, "ERROR: could not load %s\n", argv[1]);
        return 1;
    }
    if (loadtime_on()) { char d[96];
        snprintf(d, sizeof d, "stage=elf_loaded entry=0x%08X", entry);
        loadtime_event("boot", d); }

    derive_vfs_root(argv[1]);
    printf("[boot] VFS root: %s\n", ppu_vfs_root);
    if (loadtime_on()) loadtime_event("boot", "stage=vfs_root");

    /* MotorStorm imports the bare-name sys_net exports (connect, getsockname,
     * send, ...). Only the PS3_NET_ONLINE model registers them; without it
     * every one falls to the unresolved-NID default, which answers CELL_OK
     * with out-params untouched. Sockets that cannot reach PSN fail with
     * honest host errors, which is the offline behavior the game expects. */
    _putenv("PS3_NET_ONLINE=1");

    ppu_recomp_register();   /* lifted function table -> address map */
#if defined(MOTORSTORM_DEFORMATION_DEPTH_OBSERVER)
    /* The optional observer only shadows exact registered entries and calls
     * their lifted originals. It is installed while guest dispatch is idle. */
    deformation_depth_observer_install();
#endif
    ps3_load_prx_modules();  /* this game's lifted system PRX, if it has any */
    ppu_hle_init();          /* firmware import NID -> HLE handlers */
    ppu_sysprx_register();   /* boot-critical CRT */
    ppu_fs_register();       /* cellFs over the game directory */
    lv2_init_syscalls();     /* the lv2 syscall table */
    if (loadtime_on()) loadtime_event("boot", "stage=services_ready");

    /* Install the guest-callback hook, then start the frame clock. It no-ops
     * until the title registers its vblank and flip handlers during init. */
    g_ps3_guest_caller = harness_guest_caller;
    { HANDLE _fc = CreateThread(NULL, 4u * 1024 * 1024, frame_clock, NULL, 0, NULL);
      ps3_thread_setname((uintptr_t)_fc, "frame_clock"); }
    /* Opt-in sampling profiler (PS3_SAMPLE=<ms>): after the lifted tables are
     * registered, before the first guest instruction. */
    ps3_sampler_start();

    printf("\n[boot] dispatching entry OPD 0x%08X (stack top 0x%08X)\n\n",
           entry, STACK_TOP);
    if (loadtime_on()) { char d[96];
        snprintf(d, sizeof d, "stage=entry_dispatch opd=0x%08X", entry);
        loadtime_event("boot", d); }

    int rc = ppu_run(entry, STACK_TOP);
    printf("\n[boot] ppu_run returned %d (entry function unwound)\n", rc);
    if (loadtime_on()) { char d[96];
        snprintf(d, sizeof d, "stage=ppu_run_return rc=%d", rc);
        loadtime_event("boot", d); }

    /* A title that called sys_process_exit never reaches this line: that path
     * ends in the host exit(). Getting here means the entry function returned
     * instead, so hand back the status the guest published if it published
     * one. Returning a hardcoded 0 would report success for a run that never
     * got anywhere. */
    return g_sys_process_exit_called ? (int)g_sys_process_exit_code : 0;
}
