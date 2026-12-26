"""Compile the production GCM_FLIP_LIMIT_FPS hold decision (and its GCM_FLIP_LIMIT_GRID deadline grid)
against an authored frame clock."""
import os
import re
import subprocess
import tempfile
from pathlib import Path
from unittest.mock import patch
from check_rsx_submit_draws import VIDEO, compile_c, function

ROOT = Path(__file__).resolve().parents[1]
FPS = 'GCM_FLIP_LIMIT_FPS'
SEQ = 'MS_TEST_FLIP_SEQUENCE'
ARM = 'MS_TEST_FLIP_ARM'
# Values of MS_TEST_FLIP_SEQUENCE that keep the diagnostic off.
SEQ_OFF_VALUES = ('', '0', '2', '01', ' 1', '1 ', 'yes', 'true', '-1', 'x')
GRID = 'GCM_FLIP_LIMIT_GRID'
REPORT = 'GCM_FLIP_LIMIT_FPS must be a decimal 1..240'
LAUNCH_RANGE = 'Frame limit must be 0 (off) or 1..240'
MIN_INTERVAL = 'GCM_FLIP_MIN_INTERVAL_US'
INTERVAL_RANGE = 'Flip minimum interval must be 0..100000 us'
INTERVAL_NEEDS = '--flip-min-interval-us needs --prompt-flip or --fps-limit'
# Production parts. Each one is found in its file by the anchor.
PARSER = 'unsigned cellGcm_flip_limit_fps(void)'
LIMIT_ON = 'static int gcm_flip_limit_on(void)'
SWITCH = 'static int gcm_flip_switch('
PROMPT = 'static int gcm_flip_prompt(void)'
AT_TAKE = 'static int gcm_flip_at_take(void)'
HOLD_ENABLED = 'static int gcm_flip_hold_enabled(void)'
REQUESTED = 'static int gcm_flip_limit_requested(void)'
BEAT = 'static int gcm_flip_beat_waits_for_take(u64 now)'
PEEK = 'int cellGcm_peek_flip_pending_synced(void)'
TAKE = 'int cellGcm_take_flip_pending_synced(void)'
INTERVAL = 'static u64 gcm_flip_min_interval_ns(void)'
LIMIT_NAME = ' * Present limit\n'
LIMIT_END = '/* One fast-cadence iteration of the frame loop'
SEQUENCE_NAME = ' * Flip sequence diagnostic (MS_TEST_FLIP_SEQUENCE)'
FRAME_CLOCK = 'static DWORD WINAPI frame_clock(LPVOID)'
PRESENT = 'static void present_guest_frame(void)'
ITERATION = 'static int frame_clock_iteration(int rsx_ok, unsigned flip_limit_fps)'
# The loop of src/main.cpp: what each change must keep. Each pass waits the
# slice of the rate of its last pass, then takes the rate of MS_TEST_FLIP_SEQUENCE
# for its iteration and for its next slice.
LOOP = (
    ('read once', 'const unsigned flip_limit_fps = cellGcm_flip_limit_fps();', 1),
    ('diagnostic start', 'flip_sequence_begin(flip_limit_fps);', 1),
    ('last rate', 'unsigned fps = flip_limit_fps;', 1),
    ('rate of the pass', 'fps = flip_limit_rate(flip_limit_fps);', 2),
    ('slice', 'const unsigned slice = flip_limit_slice_100ns(fps, hrtimer ? 10000u : 20000u);', 1),
    ('timer', 'due.QuadPart = -(LONGLONG)slice;', 1),
    ('kick wait', 'WaitForSingleObject(kick, (slice + 9999) / 10000);', 1),
    ('sleep', 'Sleep((slice + 9999) / 10000);', 1),
    ('POSIX sleep', 'Sleep((flip_limit_slice_100ns(fps, 20000) + 9999) / 10000);', 1),
    ('iteration', 'if (!frame_clock_iteration(rsx_ok, fps)) rsx_ok = 0;', 2),
)
SEP = '\n\n'
ITERATION_CALL = 'if (!frame_clock_iteration(rsx_ok, fps)) rsx_ok = 0;'
# The GCM state and the host backend that the production code reads. The frame
# clock time is authored: clock_ns is the time, clock_step_ns is what one read costs.
HEAD = r'''#define _CRT_SECURE_NO_WARNINGS
#include <stdarg.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef uint32_t u32;
typedef uint64_t u64;
#define GIGA 1000000000ull
#define MS 1000000ull
static u64 clock_ns, clock_step_ns;
static u64 clock_read(void) { u64 t = clock_ns; clock_ns += clock_step_ns; return t; }
/* One tick is 1 ns. The counter is the clock of the frame clock and, read
   from zero, the host time of MS_TEST_FLIP_SEQUENCE. */
typedef union { long long QuadPart; } LARGE_INTEGER;
static void QueryPerformanceFrequency(LARGE_INTEGER* value) { value->QuadPart = (long long)GIGA; }
static void QueryPerformanceCounter(LARGE_INTEGER* value) { value->QuadPart = (long long)clock_read(); }
#ifndef _WIN32
typedef unsigned long long ULONGLONG;
static ULONGLONG GetTickCount64(void) { return (ULONGLONG)(clock_read() / MS); }   /* whole ms, as the POSIX build */
#endif
static unsigned env_reads;
static const char* rsx_env_once(const char* name) { env_reads++; return getenv(name); }
/* The environment reads of src/main.cpp: main_env_reads counts each one,
   main_test_env_reads those of the MS_TEST_ names (GCM_FLIP_LIMIT_GRID is read
   once in the loop, at the first present of a limited run). */
static unsigned main_env_reads, main_test_env_reads;
static const char* main_getenv(const char* name) {
    main_env_reads++;
    if (!strncmp(name, "MS_TEST_", 8)) main_test_env_reads++;
    return getenv(name);
}
#define getenv main_getenv
/* MS_TEST_FLIP_ARM: the arm file. file_checks counts each look at it. */
#define INVALID_FILE_ATTRIBUTES 0xFFFFFFFFu
static unsigned file_checks;
static int arm_file;
static unsigned GetFileAttributesA(const char* path) { (void)path; file_checks++; return arm_file ? 0u : INVALID_FILE_ATTRIBUTES; }
/* All that the production code writes to stderr. The text also goes to
   stderr: the test reads the lines of MS_TEST_FLIP_SEQUENCE from the copy. */
static char log_text[65536];
static size_t log_len;
static int log_fprintf(FILE* stream, const char* format, ...)
{
    char text[512];
    va_list args;
    int n;
    va_start(args, format);
    n = vsnprintf(text, sizeof text, format, args);
    va_end(args);
    if (n > 0) {
        size_t size = (size_t)n;
        if (size >= sizeof log_text - log_len) size = sizeof log_text - log_len - 1;
        memcpy(log_text + log_len, text, size);
        log_len += size;
        log_text[log_len] = 0;
    }
    return fputs(text, stream);
}
#define fprintf(stream, ...) log_fprintf(stream, __VA_ARGS__)
#define GCM_CONTROL_GUEST_ADDR 0u
static u32 control[2];                    /* put at +0, get at +4; get == put once the drain reached the flip */
static u32 vm_read32(u32 address) { return control[address / 4]; }
static _Atomic int s_flip_pending;
static _Atomic u32 s_flip_hold;
static int s_flip_lock;
static void AcquireSRWLockExclusive(int* lock) { *lock = 1; }
static void ReleaseSRWLockExclusive(int* lock) { *lock = 0; }
static u64 s_flip_beat_deferred_ns, s_flip_present_gen, s_flip_drained_gen;
static u64 s_flip_wait_gen, s_flip_requested_gen;
/* a: latency phase 0 in the take; k: completion of the take; P: present; b: latency phase 1 */
static char events[64];
static int event_count;
static void note(char event) { events[event_count++] = event; events[event_count] = 0; }
static void cellGcm_flip_lat_present(int phase) { note(phase ? 'b' : 'a'); }
static void gcm_flip_complete_taken(u64 min_interval_ns) { (void)min_interval_ns; note('k'); }
static void lv2_timebase_frame(void) {}   /* PS3_TIMEBASE_PIN: sys_timer.c is not part of this fixture */
'''
MIDDLE = r'''
/* The host backend and the loop around the production iteration. */
static long g_frames_presented;
static long InterlockedIncrement(long* value) { return ++*value; }
static int drains, flips;
static int rsx_backend_pump(void) { return 0; }
static void rsx_backend_present(void) { note('P'); }
static void cellGcm_rsx_process_fifo(void) { drains++; }
static unsigned cellGcm_flip_request_count(void) { return (unsigned)flips; }
'''
TEST = r'''
#undef fprintf   /* the messages of the test go to stderr */
static void at(u64 ns) { clock_ns = ns; }
static long presented(void) { return g_frames_presented; }
static void frame_ready(int drained) {     /* the guest ended a frame and waits in cellGcmSetWaitFlip */
    flips++;
    control[0] += 64;                      /* put: the commands of the frame are in the FIFO */
    if (drained) {                         /* the drain reached the flip marker and stops there */
        control[1] = control[0];
        s_flip_pending = 1;
        s_flip_hold = 1;
    }
}
static int iterate(unsigned fps) { return frame_clock_iteration(1, fps); }

static const char* state;
static int bad;
static void fail(const char* what, u64 got, u64 want) {
    if (bad++ < 8) fprintf(stderr, "FAIL %s: %s is %llu; want %llu\n", state, what,
                           (unsigned long long)got, (unsigned long long)want);
}
static void expect(const char* what, int condition) {
    if (!condition && bad++ < 8) fprintf(stderr, "FAIL %s: %s\n", state, what);
}
static void expect_u64(const char* what, u64 got, u64 want) {
    if (got != want) fail(what, got, want);
}

/* off, zero, empty, above240, rejected: the limit is off and no flip waits. */
static void state_nolimit(void) {
    unsigned fps = cellGcm_flip_limit_fps();
    expect_u64("the limit is off", fps, 0);
    for (int i = 0; i < 3; i++) {
        at((10 + i) * MS); frame_ready(1); iterate(fps);
        expect_u64("no hold at any time", (u64)presented(), (u64)(i + 1));
    }
    expect("the order of the take and the present is the old one", !strcmp(events, "akPbakPbakPb"));
}

/* One present at 10 ms. Every whole ms before due_ms is inside the period. */
static void check_rate(unsigned want, u64 due_ms) {
    unsigned fps = cellGcm_flip_limit_fps();
    (void)cellGcm_flip_limit_fps();
    expect_u64("the limit", fps, want);
    expect_u64("reads of GCM_FLIP_LIMIT_FPS", env_reads, 1);
    at(10 * MS); frame_ready(1); iterate(fps);
    expect_u64("the first flip presents at once", (u64)presented(), 1);
    expect_u64("the first flip is taken", (u64)s_flip_pending, 0);
    for (u64 offset = 0; offset < due_ms; offset++) {
        at((10 + offset) * MS); frame_ready(1);
        expect("the iteration returns", iterate(fps) == 1);
        expect_u64("presents", (u64)presented(), 1);
        expect_u64("the held flip is not taken", (u64)s_flip_pending, 1);
    }
    expect_u64("the drain ran in each iteration", (u64)drains, (u64)(due_ms + 1));
    expect("a held iteration completes and presents nothing", !strcmp(events, "akPb"));
    at((10 + due_ms) * MS);
    expect("the iteration returns", iterate(fps) == 1);
    expect_u64("presents at the end of the period", (u64)presented(), 2);
    expect("the take completes the flip before the present", !strcmp(events, "akPbakPb"));
    at((10 + due_ms + 1) * MS); frame_ready(1); iterate(fps);
    expect_u64("the next period starts at this present", (u64)presented(), 2);
}
static void state_hold30(void) { check_rate(30, 34); }    /* 1 / 30 s = 33.33 ms */
static void state_hold60(void) { check_rate(60, 17); }    /* 16.67 ms */
static void state_hold120(void) { check_rate(120, 9); }   /* 8.33 ms */

static void state_first(void) {
    unsigned fps = cellGcm_flip_limit_fps();
    at(2 * MS); frame_ready(1); iterate(fps);
    expect_u64("the first flip presents at once", (u64)presented(), 1);
    at(4 * MS); frame_ready(1); iterate(fps);
    expect_u64("the second flip waits", (u64)presented(), 1);
}

static void state_late(void) {
    unsigned fps = cellGcm_flip_limit_fps();
    static const u64 times[] = {100, 134, 200, 500};
    for (int i = 0; i < 4; i++) {
        at(times[i] * MS); frame_ready(1); iterate(fps);
        expect_u64("a late flip presents at once", (u64)presented(), (u64)(i + 1));
    }
}

static void state_pause(void) {
    unsigned fps = cellGcm_flip_limit_fps();
    at(100 * MS); frame_ready(1); iterate(fps);
    at(110 * MS); frame_ready(1); iterate(fps);
    expect_u64("a flip 10 ms after the previous present waits", (u64)presented(), 1);
    at(600 * MS);                            /* the loop ran nothing for 490 ms */
    expect("the iteration returns", iterate(fps) == 1);
    expect_u64("the held flip presents after the pause", (u64)presented(), 2);
    at(900 * MS); frame_ready(1); iterate(fps);   /* 300 ms without a flip */
    expect_u64("the next flip after a pause presents at once", (u64)presented(), 3);
}

static void state_slice(void) {
    unsigned fps = cellGcm_flip_limit_fps();
    expect_u64("before the first present", flip_limit_slice_100ns(fps, 10000u), 10000u);
    at(100 * MS); frame_ready(1); iterate(fps);    /* the period ends at 133.333 ms */
    at(132 * MS);
    expect_u64("1.33 ms to the end: the 1 ms slice", flip_limit_slice_100ns(fps, 10000u), 10000u);
    expect_u64("1.33 ms to the end: the 2 ms slice", flip_limit_slice_100ns(fps, 20000u), 13334u);
    at(133 * MS);
    expect_u64("0.33 ms to the end: the 1 ms slice", flip_limit_slice_100ns(fps, 10000u), 3334u);
    expect_u64("0.33 ms to the end: the 2 ms slice", flip_limit_slice_100ns(fps, 20000u), 3334u);
    at(134 * MS);
    expect_u64("after the end of the period", flip_limit_slice_100ns(fps, 20000u), 20000u);
}

/* The peek is the test of the take. hold_path: the drain hold is on (the limit or GCM_FLIP_PROMPT). */
static void check_peek(int hold_path) {
    for (int pending = 0; pending < 2; pending++)
    for (int drained = 0; drained < 2; drained++)
    for (int hold = 0; hold < 2; hold++) {
        s_flip_pending = pending; s_flip_hold = (u32)hold;
        control[0] = 100; control[1] = drained ? 100 : 36;
        char before[64];
        strcpy(before, events);
        int peek = cellGcm_peek_flip_pending_synced();
        expect("the peek changes nothing", s_flip_pending == pending && s_flip_hold == (u32)hold && !strcmp(events, before));
        expect_u64("the answer", (u64)peek, (u64)(pending && (drained || (hold_path && hold))));
        int take = cellGcm_take_flip_pending_synced();
        expect_u64("the peek is the test of the take", (u64)peek, (u64)take);
        expect_u64("the take consumes only a flip it takes", (u64)s_flip_pending, take ? 0u : (u64)pending);
    }
}
static void state_peek(void) { check_peek(0); }
static void state_peek_limit(void) { check_peek(1); }

static void check_switches(int prompt, int at_take) {
    expect_u64("GCM_FLIP_PROMPT switch", (u64)gcm_flip_prompt(), (u64)prompt);
    expect_u64("GCM_FLIP_AT_TAKE switch", (u64)gcm_flip_at_take(), (u64)at_take);
    expect_u64("drain hold switch", (u64)gcm_flip_hold_enabled(), (u64)(prompt || at_take));
}
static void state_switches_none(void) { check_switches(0, 0); }
static void state_switches_limit(void) { check_switches(1, 1); }
static void state_switches_prompt(void) { check_switches(1, 0); }
static void state_switches_take(void) { check_switches(0, 1); }

static void state_beat_none(void) {
    s_flip_pending = 1;
    expect_u64("the default: the beat publishes a pending flip", (u64)gcm_flip_beat_waits_for_take(GIGA), 0);
}
/* The limit is off and GCM_FLIP_AT_TAKE is on: the old behaviour. */
static void state_beat_take(void) {
    s_flip_pending = 0; s_flip_beat_deferred_ns = 0;
    expect_u64("no pending flip: the beat publishes", (u64)gcm_flip_beat_waits_for_take(GIGA), 0);
    s_flip_pending = 1;
    expect_u64("a pending flip: the first beat leaves it to the take", (u64)gcm_flip_beat_waits_for_take(GIGA), 1);
    expect_u64("half a second of beats", (u64)gcm_flip_beat_waits_for_take(GIGA + 500 * MS), 1);
    expect_u64("a second of beats: the fallback", (u64)gcm_flip_beat_waits_for_take(2 * GIGA), 0);
    s_flip_beat_deferred_ns = 0;
    expect_u64("the next flip starts at its own first beat", (u64)gcm_flip_beat_waits_for_take(2 * GIGA), 1);
}
/* The limit is on: a requested flip waits for the take also before the drain reaches its marker. */
static void state_beat_limit(void) {
    s_flip_wait_gen = 7; s_flip_requested_gen = 7;   /* the wait holds a flip request */
    s_flip_present_gen = 6;                          /* the frame clock took the previous flip */
    s_flip_pending = 0; s_flip_beat_deferred_ns = 0;
    expect_u64("the wait holds a flip request", (u64)gcm_flip_limit_requested(), 1);
    expect_u64("requested, not drained: the beat leaves it to the take", (u64)gcm_flip_beat_waits_for_take(GIGA), 1);
    expect_u64("half a second of beats", (u64)gcm_flip_beat_waits_for_take(GIGA + 500 * MS), 1);
    expect_u64("a frame that never drains: the fallback after a second", (u64)gcm_flip_beat_waits_for_take(2 * GIGA), 0);
    s_flip_pending = 1; s_flip_beat_deferred_ns = 0;
    expect_u64("a pending flip: the beat leaves it to the take", (u64)gcm_flip_beat_waits_for_take(3 * GIGA), 1);
}
/* The limit is on: a wait without a flip request is completed at once, as before. */
static void state_beat_unrequested(void) {
    s_flip_wait_gen = 7; s_flip_requested_gen = 6;   /* the request belongs to an older wait */
    s_flip_pending = 0; s_flip_beat_deferred_ns = 0;
    expect_u64("the wait holds no flip request", (u64)gcm_flip_limit_requested(), 0);
    expect_u64("no pending flip and no request: the beat publishes", (u64)gcm_flip_beat_waits_for_take(GIGA), 0);
}
/* The limit is on: the take of a flip does not complete it inside the vblank cap. The beat completes it. */
static void state_beat_taken(void) {
    s_flip_wait_gen = 7; s_flip_requested_gen = 7;   /* the wait holds a flip request */
    s_flip_present_gen = 7;                          /* the frame clock took that flip */
    s_flip_pending = 0; s_flip_beat_deferred_ns = 0;
    expect_u64("the request has no frame left to take", (u64)gcm_flip_limit_requested(), 0);
    expect_u64("a taken flip: the beat publishes", (u64)gcm_flip_beat_waits_for_take(GIGA), 0);
}

/* Time passes only when the production code reads the clock: 1 ms a read. The
 * loop adds its 1 ms slice between two iterations. A hold that waits inside the
 * iteration costs more than the one read of the decision. */
static void state_no_block(void) {
    unsigned fps = cellGcm_flip_limit_fps();
    at(MS); (void)frame_clock_ns();      /* the first read of the clock sets its origin (time 0 is no origin on POSIX) */
    clock_step_ns = MS;
    at(100 * MS); frame_ready(1); iterate(fps);
    expect_u64("the first flip presents at once", (u64)presented(), 1);
    frame_ready(1);
    u64 presented_at = 0;
    int i;
    for (i = 0; i < 60 && presented() == 1; i++) {
        u64 start = clock_ns;
        expect("the iteration returns", iterate(fps) == 1);
        u64 ran = clock_ns - start;
        u64 allowed = presented() == 2 ? 2 * MS : MS;   /* a take reads the clock once more */
        if (ran > allowed) {
            if (bad++ < 8) fprintf(stderr, "FAIL %s: one iteration ran %llu ns; the hold waits inside the iteration\n", state, (unsigned long long)ran);
            break;
        }
        if (presented() == 2) { presented_at = clock_ns; break; }
        clock_ns += MS;
    }
    expect_u64("the held flip presents", (u64)presented(), 2);
    expect_u64("it presents in the loop pass after the end of its period", presented_at <= 137 * MS, 1);
    expect_u64("the drain ran in each iteration", (u64)drains, (u64)(i + 2));
}

/* ---- MS_TEST_FLIP_SEQUENCE ------------------------------------------------
 * The loop of src/main.cpp around the production rate. The wait of a pass is
 * the slice of the rate of the last pass; then the pass takes its rate and
 * runs the iteration with it. The guest ends a frame before each pass that
 * has no flip waiting. The arm file is written between two passes. The first
 * read of the frame clock is at 1 ms, so t_ns counts from there. */
static const unsigned sequence_rates[] = { 30, 5, 60, 30 };   /* frames a second, in the order of the run */
static unsigned loop_fps;             /* the rate of the last pass */
static unsigned loop_passes;          /* the passes of the loop */
static unsigned loop_number;          /* the changes of the rate so far */
static u64 change_t_ns[16];           /* the time of each change */
static long change_frames[16];        /* the guest frames presented before the pass of each change */
static struct { unsigned number, count; u64 t_ns, host_ns; long frames; } writes[16];   /* the passes that wrote change lines */
static unsigned write_count;

/* A change line has two clocks. The host clock has ns. The frame clock has ns
   on Windows and whole ms (GetTickCount64) in the POSIX build. */
#ifdef _WIN32
#define FRAME_NS(t) (t)
#else
#define FRAME_NS(t) ((t) / MS * MS)
#endif

/* The rate from the n-th change on: 1..4 are the rates of the sequence, then the configured rate. */
static unsigned sequence_rate(unsigned configured, unsigned n) {
    return n >= 1 && n <= 4 ? sequence_rates[n - 1] : configured;
}

static void loop_start(unsigned configured) {     /* the start of the frame clock */
    at(MS); (void)frame_clock_ns();
    flip_sequence_begin(configured);
    loop_fps = configured;
}

static void loop_pass(unsigned configured) {
    event_count = 0;
    if (!s_flip_pending) frame_ready(1);
    clock_ns += (u64)flip_limit_slice_100ns(loop_fps, 10000u) * 100u;
    const size_t written = log_len;
    const u64 t_ns = FRAME_NS(clock_ns - MS), host_ns = clock_ns;   /* the two clocks of the change line */
    const long frames = presented();
    loop_fps = flip_limit_rate(configured);
    if (log_len != written) {                     /* the pass wrote lines: count its change lines */
        unsigned count = 0;
        for (const char* p = strstr(written ? log_text + written - 1 : log_text, "\n[FLIPSEQ] seg=");
             p; p = strstr(p + 1, "\n[FLIPSEQ] seg=")) count++;
        if (count) {
            writes[write_count].number = loop_number + 1;
            writes[write_count].count = count;
            writes[write_count].t_ns = t_ns;
            writes[write_count].host_ns = host_ns;
            writes[write_count].frames = frames;
            write_count++;
            for (unsigned n = loop_number + 1; n <= loop_number + count; n++)
                if (n < 16) { change_t_ns[n] = t_ns; change_frames[n] = frames; }
            loop_number += count;
        }
    }
    (void)frame_clock_iteration(1, loop_fps);
    loop_passes++;
}

static void run_before(unsigned configured, u64 t_ns) {   /* the passes that act before the time t_ns of the frame clock */
    /* A pass acts at the end of its wait: the slice of the rate of the last pass. */
    while (clock_ns - MS + (u64)flip_limit_slice_100ns(loop_fps, 10000u) * 100u < t_ns) loop_pass(configured);
}
static void run_until(unsigned configured, u64 t_ms) { run_before(configured, t_ms * MS); }

/* Each change line: the rate that starts, the two rates, the two times and the frames presented before the pass. */
static void check_lines(unsigned configured) {
    char line[16][200];
    unsigned count = 0, index = 0;
    for (const char* p = strstr(log_text, "[FLIPSEQ] seg="); p && count < 16; p = strstr(p + 1, "[FLIPSEQ] seg=")) {
        size_t n = strcspn(p, "\n");
        if (n >= sizeof line[0]) n = sizeof line[0] - 1;
        memcpy(line[count], p, n);
        line[count][n] = 0;
        count++;
    }
    expect_u64("the number of change lines", (u64)count, (u64)loop_number);
    for (unsigned w = 0; w < write_count; w++)
        for (unsigned j = 0; j < writes[w].count && index < count; j++, index++) {
            const unsigned number = writes[w].number + j;
            char want[200];
            snprintf(want, sizeof want, "[FLIPSEQ] seg=%u fps=%u->%u t_ns=%llu host_ns=%llu frames=%u",
                     number, sequence_rate(configured, number - 1), sequence_rate(configured, number),
                     (unsigned long long)writes[w].t_ns, (unsigned long long)writes[w].host_ns, (unsigned)writes[w].frames);
            if (strcmp(line[index], want) && bad++ < 8)
                fprintf(stderr, "FAIL %s: change line %u is \"%s\"; want \"%s\"\n", state, number, line[index], want);
        }
    expect_u64("one line per change", (u64)index, (u64)count);
}

/* The diagnostic is off: the rate is the configured one, and the loop reads no file and no
   diagnostic switch, also when the arm file exists. The one environment read of a limited
   run is the first read of GCM_FLIP_LIMIT_GRID. */
static void check_sequence_off(unsigned configured) {
    loop_start(configured);
    const unsigned reads = main_env_reads, test_reads = main_test_env_reads;
    run_until(configured, 5001);                  /* the passes at 1..5000 ms */
    expect_u64("the rate is the configured one", (u64)loop_fps, (u64)configured);
    expect_u64("looks at the arm file", (u64)file_checks, 0);
    expect_u64("reads of the environment in the loop", (u64)(main_env_reads - reads), (u64)(configured ? 1 : 0));
    expect_u64("reads of a diagnostic switch in the loop", (u64)(main_test_env_reads - test_reads), 0);
    expect("writes no line of the diagnostic", !strstr(log_text, "[FLIPSEQ]"));
    if (configured)
        expect("the limit holds as before: 140..156 presents in 5 s", presented() >= 140 && presented() <= 156);
    else {
        expect_u64("a present in each pass", (u64)presented(), 5000);
        expect_u64("passes", (u64)loop_passes, 5000);
    }
}

/* MS_TEST_FLIP_SEQUENCE=1 with a path: the frame clock looks for the arm file once per 250 ms. Nothing else changes. */
static void state_seq_wait(void) {
    loop_start(0);
    expect("the first line is the wait line", !strncmp(log_text, "[FLIPSEQ] wait fps=0 arm=", 24));
    run_until(0, 5001);                           /* the passes at 1..5000 ms; the looks at 1, 251, .. 4751 ms */
    expect_u64("one look at the arm file per 250 ms", (u64)file_checks, 20);
    expect_u64("the rate stays the configured one", (u64)loop_fps, 0);
    expect_u64("a present in each pass", (u64)presented(), 5000);
    expect_u64("no change line", (u64)loop_number, 0);
}

/* The sequence of one run. The arm file comes at 3 s. The rates change at the
 * arm and then each 10 s. Then the configured rate is back, and the sequence
 * does not start again. */
static void check_sequence_run(unsigned configured) {
    loop_start(configured);
    run_until(configured, 2999);
    expect_u64("no arm file: no change", (u64)loop_number, 0);
    arm_file = 1;                                 /* written at 2999 ms, between two looks */
    run_until(configured, 3014);                  /* the 13th look is at 3001..3013 ms: a pass waits at most 1 ms */
    expect_u64("the arm starts the first rate in the pass of the look", (u64)loop_number, 1);
    expect_u64("t of the first change", (u64)(change_t_ns[1] >= 3001 * MS && change_t_ns[1] < 3014 * MS), 1);
    expect_u64("the first rate", (u64)loop_fps, 30);
    const unsigned looks = file_checks;           /* 13; the last one saw the arm file */
    expect_u64("looks up to the arm", (u64)looks, 13);
    const u64 arm = change_t_ns[1];
    arm_file = 0;                                 /* the launcher removes its marker: the sequence goes on */
    for (unsigned n = 2; n <= 5; n++) {
        const u64 due = arm + (n - 1) * 10 * GIGA;
        run_before(configured, due);
        expect_u64("no change before the end of the rate", (u64)loop_number, (u64)(n - 1));
        run_before(configured, due + 2 * MS);
        expect_u64("the change at the end of the rate", (u64)loop_number, (u64)n);
        expect_u64("the change is in the first pass after the end of the rate",
                   (u64)(change_t_ns[n] >= due && change_t_ns[n] < due + 2 * MS), 1);
    }
    for (unsigned n = 1; n <= 4; n++) {           /* the presents of each rate of the sequence */
        const long shown = change_frames[n + 1] - change_frames[n];
        const unsigned nominal = sequence_rates[n - 1] * 10;
        char what[80];
        /* The clock of the POSIX build has whole ms: a period of 16.67 ms is 17 ms there. */
        snprintf(what, sizeof what, "the presents of rate %u in 10 s are %ld; want %u..%u",
                 n, shown, nominal * 97 / 100, nominal + 2);
        expect(what, shown >= (long)(nominal * 97 / 100) && shown <= (long)nominal + 2);
    }
    expect_u64("the configured rate is back", (u64)loop_fps, (u64)configured);
    const long frames = presented();
    const unsigned passes = loop_passes;
    run_before(configured, arm + 40 * GIGA + 1002 * MS);   /* 1 s with the configured rate */
    if (configured)
        expect("the limit holds again: 28..32 presents in 1 s", presented() - frames >= 28 && presented() - frames <= 32);
    else
        expect_u64("unrestricted again: a present in each pass", (u64)(presented() - frames), (u64)(loop_passes - passes));
    arm_file = 1;                                 /* a new marker after the sequence */
    run_before(configured, arm + 92 * GIGA);      /* 52 s: a second sequence would be complete */
    expect_u64("the sequence does not start again", (u64)loop_number, 5);
    expect_u64("no look at the arm file after the sequence", (u64)file_checks, (u64)looks);
    check_lines(configured);
}

/* The frame clock runs nothing for 35 s inside the sequence. The pass that
 * returns reports the three changes that it missed, at its own time. */
static void state_seq_late(void) {
    loop_start(0);
    run_until(0, 2999);
    arm_file = 1;
    run_until(0, 5002);                           /* 2 s into the first rate */
    expect_u64("one change", (u64)loop_number, 1);
    clock_ns += 35 * GIGA;
    run_until(0, 40005);
    expect_u64("the pass that returns reports the three changes", (u64)loop_number, 4);
    expect_u64("in one pass", (u64)(write_count == 2 && writes[1].count == 3), 1);
    expect_u64("at the time of that pass", (u64)(change_t_ns[4] >= 40002 * MS && change_t_ns[4] < 40005 * MS), 1);
    run_until(0, 53005);
    expect_u64("then the configured rate", (u64)loop_number, 5);
    expect_u64("the rate", (u64)loop_fps, 0);
    check_lines(0);
}

static void state_seq_off(void) { arm_file = 1; check_sequence_off(0); }      /* MS_TEST_FLIP_SEQUENCE is unset */
static void state_seq_value(void) { arm_file = 1; check_sequence_off(30); }   /* a value that is not 1 */
static void state_seq_noarm(void) { arm_file = 1; check_sequence_off(0); }    /* no path: no look at any file */
static void state_seq_run(void) { check_sequence_run(0); }
static void state_seq_configured30(void) { check_sequence_run(30); }

/* GCM_FLIP_LIMIT_FPS=60. All times are whole ms, which the POSIX frame clock
 * reads exactly. A present taken 18 ms after the previous one, less than one
 * eighth of a period late (18.75 ms), moves the grid by one period (to
 * 116.667 ms) with GCM_FLIP_LIMIT_GRID=1 and restarts it at the take (118 ms)
 * without. A frame at 134 ms is due on the grid (133.333 ms) and early
 * without (134.667 ms). */
static void grid_start(unsigned fps) {
    at(100 * MS); frame_ready(1); iterate(fps);
    expect_u64("the first flip presents at once", (u64)presented(), 1);
    at(101 * MS); frame_ready(1); iterate(fps);
    expect_u64("an early flip waits", (u64)presented(), 1);
    at(118 * MS); iterate(fps);
    expect_u64("the held flip presents after its period", (u64)presented(), 2);
    at(119 * MS); frame_ready(1); iterate(fps);
    expect_u64("the next flip waits", (u64)presented(), 2);
}
static void state_grid(void) {
    unsigned fps = cellGcm_flip_limit_fps();
    grid_start(fps);
    at(134 * MS); iterate(fps);
    expect_u64("the grid: due at 133.333 ms, presents at 134 ms", (u64)presented(), 3);
    /* 160 ms is 26.7 ms after the deadline of 133.333 ms: more than one
     * eighth of a period, so the grid restarts at the take; no catch-up. */
    at(160 * MS); frame_ready(1); iterate(fps);
    expect_u64("a late flip presents at once", (u64)presented(), 4);
    at(161 * MS); frame_ready(1); iterate(fps);
    at(176 * MS); iterate(fps);
    expect_u64("after a late frame the grid starts at its take: 176 ms is early", (u64)presented(), 4);
    at(177 * MS); iterate(fps);
    expect_u64("177 ms is due (176.667 ms)", (u64)presented(), 5);
}
static void state_nogrid(void) {
    unsigned fps = cellGcm_flip_limit_fps();
    grid_start(fps);
    at(134 * MS); iterate(fps);
    expect_u64("without the grid the period starts at the take of 118 ms: 134 ms is early", (u64)presented(), 2);
    at(135 * MS); iterate(fps);
    expect_u64("due at 134.667 ms", (u64)presented(), 3);
}

int main(int argc, char** argv) {
    static const struct { const char* name; void (*run)(void); } states[] = {
        {"off", state_nolimit}, {"zero", state_nolimit}, {"empty", state_nolimit},
        {"above240", state_nolimit}, {"rejected", state_nolimit},
        {"hold30", state_hold30}, {"hold60", state_hold60}, {"hold120", state_hold120},
        {"first", state_first}, {"late", state_late}, {"pause", state_pause}, {"slice", state_slice},
        {"peek", state_peek}, {"peek_limit", state_peek_limit},
        {"switches_none", state_switches_none}, {"switches_limit", state_switches_limit},
        {"switches_prompt", state_switches_prompt}, {"switches_take", state_switches_take},
        {"beat_none", state_beat_none}, {"beat_take", state_beat_take}, {"beat_limit", state_beat_limit},
        {"beat_unrequested", state_beat_unrequested}, {"beat_taken", state_beat_taken},
        {"no_block", state_no_block},
        {"seq_off", state_seq_off}, {"seq_value", state_seq_value}, {"seq_noarm", state_seq_noarm},
        {"seq_wait", state_seq_wait}, {"seq_run", state_seq_run}, {"seq_configured30", state_seq_configured30},
        {"seq_late", state_seq_late},
        {"grid", state_grid}, {"nogrid", state_nogrid}, {"grid_rejected", state_nogrid},
    };
    if (argc != 2) return 2;
    for (unsigned i = 0; i < sizeof(states) / sizeof(states[0]); i++)
        if (!strcmp(argv[1], states[i].name)) {
            state = states[i].name;
            states[i].run();
            if (bad) return 1;
            printf("ok\n");
            return 0;
        }
    return 2;
}
'''

# name, environment; a list runs one state with each of its values
BAD_VALUES = ('999', '1000', '99999999999', '30x', 'x30', '-1', ' 30', '30 ', '1.5', '0x1e')
STATES = (
    ('off', {}), ('zero', {FPS: '0'}), ('empty', {FPS: ''}), ('above240', {FPS: '241'}),
    ('rejected', [{FPS: value} for value in BAD_VALUES]),
    ('hold30', {FPS: '30'}), ('hold60', {FPS: '60'}), ('hold120', {FPS: '120'}),
    ('first', {FPS: '30'}), ('late', {FPS: '30'}), ('pause', {FPS: '30'}), ('slice', {FPS: '30'}),
    ('peek', {}), ('peek_limit', {FPS: '30'}),
    ('switches_none', {}), ('switches_limit', {FPS: '30'}),
    ('switches_prompt', {'GCM_FLIP_PROMPT': '1'}), ('switches_take', {'GCM_FLIP_AT_TAKE': '1'}),
    ('beat_none', {}), ('beat_take', {'GCM_FLIP_AT_TAKE': '1'}), ('beat_limit', {FPS: '30'}),
    ('beat_unrequested', {FPS: '30'}), ('beat_taken', {FPS: '30'}),
    ('no_block', {FPS: '30'}),
    ('seq_off', {ARM: 'flip-sequence.arm'}),
    ('seq_value', [{SEQ: value, ARM: 'flip-sequence.arm'} for value in SEQ_OFF_VALUES]),
    ('seq_noarm', [{SEQ: '1'}, {SEQ: '1', ARM: ''}]),
    ('seq_wait', {SEQ: '1', ARM: 'flip-sequence.arm'}),
    ('seq_run', {SEQ: '1', ARM: 'flip-sequence.arm'}),
    ('seq_configured30', {SEQ: '1', ARM: 'flip-sequence.arm', FPS: '30'}),
    ('seq_late', {SEQ: '1', ARM: 'flip-sequence.arm'}),
    ('grid', {FPS: '60', GRID: '1'}), ('nogrid', {FPS: '60'}),
    ('grid_rejected', [{FPS: '60', GRID: value} for value in ('10', '1 ', ' 1', '', '0', '2', 'true', 'on')]),
)
# The run log line of the first hold: state: frames a second.
HELD = {'hold30': 30, 'hold60': 60, 'hold120': 120, 'first': 30, 'pause': 30, 'no_block': 30, 'seq_value': 30,
        'grid': 60, 'nogrid': 60, 'grid_rejected': 60}
# name, part, original, replacement, state that must fail
MUTANTS = (
    ('limit on by default', 'PARSER', '    fps = 0;\n', '    fps = 30;\n', 'off'),
    ('no first-flip rule', 'LIMIT',
     'if (!period || !s_flip_limit_presents || !cellGcm_peek_flip_pending_synced()) return 0;',
     'if (!period || !cellGcm_peek_flip_pending_synced()) return 0;', 'first'),
    ('period of N ms', 'LIMIT', 'return fps ? 1000000000ull / fps : 0;',
     'return fps ? 1000000ull * fps : 0;', 'hold60'),
    ('period in microseconds', 'LIMIT', 'return fps ? 1000000000ull / fps : 0;',
     'return fps ? 1000000ull / fps : 0;', 'hold30'),
    ('blocking wait', 'ITERATION', 'if (flip_limit_holds(flip_limit_fps)) return 1;',
     'while (flip_limit_holds(flip_limit_fps)) {}', 'no_block'),
    ('slice ignores the end of the period', 'LIMIT',
     'const unsigned to_due = (unsigned)((end - now) / 100 + 1);', 'const unsigned to_due = slice_100ns;', 'slice'),
    ('beat completes a requested flip', 'BEAT', '(!s_flip_pending && !gcm_flip_limit_requested())',
     '(!s_flip_pending)', 'beat_limit'),
    ('beat defers a wait without a request', 'REQUESTED',
     ' && s_flip_requested_gen == s_flip_wait_gen\n        && s_flip_present_gen != s_flip_wait_gen;',
     ' && s_flip_present_gen != s_flip_wait_gen;', 'beat_unrequested'),
    ('beat defers a taken flip', 'REQUESTED', ' && s_flip_present_gen != s_flip_wait_gen;',
     ' && s_flip_requested_gen == s_flip_wait_gen;', 'beat_taken'),
    ('limit leaves the switches off', 'SWITCH', ' || gcm_flip_limit_on();', ';', 'switches_limit'),
    ('value above 240 accepted', 'PARSER', 'if (p == value || *p || n > 240)',
     'if (p == value || *p || n > 2400)', 'above240'),
    ('value 0 is on', 'PARSER', 'fps = (int)n;   /* 0 stays off */',
     'fps = n ? (int)n : 30;   /* 0 stays off */', 'zero'),
    ('peek ignores the drain hold', 'PEEK', 'return get == put || (gcm_flip_hold_enabled() && s_flip_hold);',
     'return get == put;', 'peek_limit'),
    ('sequence without MS_TEST_FLIP_SEQUENCE=1', 'SEQUENCE', 'if (!value || strcmp(value, "1")) return;',
     'if (!value) return;', 'seq_value'),
    ('sequence without MS_TEST_FLIP_ARM', 'SEQUENCE', 'if (!s_flip_sequence_arm || !*s_flip_sequence_arm) return;',
     '', 'seq_noarm'),
    ('arm file looked at in each pass', 'SEQUENCE', 's_flip_sequence_next_ns = now + FLIP_SEQUENCE_POLL_NS;',
     '', 'seq_wait'),
    ('first rate starts at the next poll', 'SEQUENCE', 's_flip_sequence_next_ns = now;', '', 'seq_run'),
    ('rate of 1 s', 'SEQUENCE', '#define FLIP_SEQUENCE_SEGMENT_NS 10000000000ull',
     '#define FLIP_SEQUENCE_SEGMENT_NS 1000000000ull', 'seq_run'),
    ('rates in the order 30, 60, 5, 30', 'SEQUENCE', '{ 30, 5, 60, 30 }', '{ 30, 60, 5, 30 }', 'seq_run'),
    ('configured rate does not return', 'SEQUENCE', ': configured_fps;', ': s_flip_sequence_rates[0];', 'seq_run'),
    ('sequence can start again', 'SEQUENCE', 's_flip_sequence_state = FLIP_SEQUENCE_DONE;',
     's_flip_sequence_state = FLIP_SEQUENCE_WAITING;', 'seq_run'),
    ('late pass reports one change', 'SEQUENCE', 'while (now >= s_flip_sequence_next_ns) {',
     'if (now >= s_flip_sequence_next_ns) {', 'seq_late'),
    ('line has not the time of the change', 'SEQUENCE', 'flip_sequence_log(from, now);',
     'flip_sequence_log(from, s_flip_sequence_next_ns);', 'seq_run'),
    ('line has not the frames presented', 'SEQUENCE', 'now, flip_sequence_host_ns(), (unsigned)g_frames_presented);',
     'now, flip_sequence_host_ns(), s_flip_sequence_number);', 'seq_run'),
    ('grid on by default', 'LIMIT', "on = e && e[0] == '1' && !e[1];", "on = !e || (e[0] == '1' && !e[1]);", 'nogrid'),
    ('grid value not exact', 'LIMIT', "on = e && e[0] == '1' && !e[1];", "on = e && e[0] == '1';", 'grid_rejected'),
    ('grid off', 'ITERATION', 'if (flip_limit_grid_on() && s_flip_limit_presents &&',
     'if (0 && flip_limit_grid_on() && s_flip_limit_presents &&', 'grid'),
    ('grid tolerance of a period', 'ITERATION', 'now - s_flip_limit_present_ns < period + period / 8)',
     'now - s_flip_limit_present_ns < period + period)', 'grid'),
    ('grid never restarts', 'ITERATION', '                s_flip_limit_present_ns = now;',
     '                s_flip_limit_present_ns = s_flip_limit_presents ? s_flip_limit_present_ns + period : now;', 'grid'),
)


def parts():
    """The production parts, in the order of the unit."""
    main = (ROOT / 'src/main.cpp').read_text(encoding='utf-8')
    gcm = (VIDEO / 'cellGcmSys.c').read_text(encoding='utf-8')
    def define(name):
        found = re.search(r'^#define ' + name + r' [^\n]+$', gcm, re.M)
        assert found, name
        return found.group(0)
    # The present-limit block: its comment head to the comment of the iteration.
    start = main.rindex('/*', 0, main.index(LIMIT_NAME))
    loop = main[main.index(FRAME_CLOCK):]
    for name, line, count in LOOP:
        assert loop.count(line) == count, f'{name}: {loop.count(line)} times'
    assert 'due.QuadPart = -10000;' not in loop
    assert ('flip_limit_slice_100ns(flip_limit_fps' not in loop
            and 'frame_clock_iteration(rsx_ok, flip_limit_fps)' not in loop)
    # Each platform block of the loop: the slice, the beats, the rate of the pass, the iteration with it.
    for block in (loop[:loop.index('#else')], loop[loop.index('#else'):]):
        marks = [block.index(mark) for mark in (
            'flip_limit_slice_100ns(fps,', 'cellGcmTickFlip();', 'fps = flip_limit_rate(flip_limit_fps);', ITERATION_CALL)]
        assert marks == sorted(marks) and block.count(ITERATION_CALL) == 1, 'loop: slice, beats, rate, iteration'
    # The flip sequence diagnostic: its comment head to the frame clock. Its one
    # file access is the arm file, and the rate of a pass reaches it only after
    # the poll time. No other code of the frame clock reads a file or MS_TEST_.
    sequence = main[main.rindex('/*', 0, main.index(SEQUENCE_NAME)):main.index(FRAME_CLOCK)]
    clock = main[main.index(LIMIT_NAME):]
    assert clock.count('GetFileAttributes') == 1 and clock.count('getenv("MS_TEST_') == 2
    assert sequence.index('if (now < s_flip_sequence_next_ns) return configured_fps;') < sequence.index('GetFileAttributesA(')
    # Each switch variable has one reader; the limit turns both on through that one read.
    assert gcm.count('"GCM_FLIP_PROMPT"') == 1 and gcm.count('"GCM_FLIP_AT_TAKE"') == 1
    # A flip request records its wait for the beat rule, under the lock.
    request = function(gcm, 'static s32 gcm_flip_request(u32 bufferId, int in_fifo)')
    stamp = '    s_flip_requested_gen = s_flip_wait_gen;'
    assert request.count(stamp) == 1
    assert request.index('gcm_flip_wait_opened();') < request.index(stamp) < request.index('ReleaseSRWLockExclusive(&s_flip_lock);')
    return {
        'VBLANK': define('GCM_VBLANK_PERIOD_NS'), 'FALLBACK': define('GCM_FLIP_BEAT_FALLBACK_NS'),
        'HOLD_ENABLED': function(gcm, HOLD_ENABLED), 'PARSER': function(gcm, PARSER),
        'LIMIT_ON': function(gcm, LIMIT_ON), 'SWITCH': function(gcm, SWITCH),
        'PROMPT': function(gcm, PROMPT), 'AT_TAKE': function(gcm, AT_TAKE),
        'REQUESTED': function(gcm, REQUESTED), 'BEAT': function(gcm, BEAT),
        'PEEK': function(gcm, PEEK), 'TAKE': function(gcm, TAKE), 'INTERVAL': function(gcm, INTERVAL),
        'LIMIT': main[start:main.index(LIMIT_END)], 'PRESENT': function(main, PRESENT),
        'ITERATION': function(main, ITERATION), 'SEQUENCE': sequence,
    }


def build(found, out, name):
    order = ('VBLANK', 'INTERVAL', 'FALLBACK', 'PARSER', 'LIMIT_ON', 'SWITCH', 'PROMPT', 'AT_TAKE', 'HOLD_ENABLED',
             'REQUESTED', 'BEAT', 'PEEK', 'TAKE')
    host = ('LIMIT', 'PRESENT', 'ITERATION', 'SEQUENCE')   # the diagnostic is after MIDDLE: it reads g_frames_presented
    unit = out / (name + '.c')
    exe = out / (name + '.exe' if os.name == 'nt' else name)
    unit.write_text(HEAD + SEP.join(found[key] for key in order) + MIDDLE + SEP.join(found[key] for key in host) + TEST,
                    encoding='utf-8')
    compile_c(unit, exe, out)
    return exe


def run(exe, state, environment):
    env = {key: value for key, value in os.environ.items() if not key.startswith(('GCM_', 'MS_TEST_FLIP'))}
    env.update(environment)
    return subprocess.run([str(exe), state], capture_output=True, text=True, timeout=20, env=env)


# A state with the diagnostic on, and the number of its changes of the rate.
# Its run log: the wait line, then one line per change. The line of the first
# hold of the limit can be between.
SEQ_CHANGES = {'seq_wait': 0, 'seq_run': 5, 'seq_configured30': 5, 'seq_late': 5}


def lines_ok(name, environment, lines):
    """The run log of a state: the line of the first hold, one report, the lines of the diagnostic, or nothing."""
    if name in SEQ_CHANGES:
        wait = f'[FLIPSEQ] wait fps={environment.get(FPS, "0")} arm={environment[ARM]}'
        return (lines[0] == wait and sum(line.startswith('[FLIPSEQ] seg=') for line in lines) == SEQ_CHANGES[name]
                and all(line.startswith('[FLIPSEQ] seg=') or line == '[FPSLIMIT] fps=30 prompt=1' for line in lines[1:]))
    if name in HELD:
        return lines == [f'[FPSLIMIT] fps={HELD[name]} prompt=1']
    if name in ('above240', 'rejected'):
        return (len(lines) == 1 and REPORT in lines[0] and 'the limit is off' in lines[0]
                and f"got '{environment[FPS]}'" in lines[0])
    return lines == []


def check_states(out):
    runs = [(name, environment) for name, environments in STATES
            for environment in (environments if isinstance(environments, list) else [environments])]
    found = parts()
    exe = build(found, out, 'production')
    for name, environment in runs:
        r = run(exe, name, environment)
        lines = r.stderr.splitlines()
        if r.returncode != 0 or r.stdout.strip() != 'ok' or not lines_ok(name, environment, lines):
            raise RuntimeError(f'state {name} {environment}: {r.returncode} {r.stdout} {r.stderr}')
    for name, part, old, new, wrong in MUTANTS:
        assert found[part].count(old) == 1, name
        changed = dict(found)
        changed[part] = found[part].replace(old, new)
        exe = build(changed, out, 'mutant')      # a mutant that does not compile is not exposed
        r = run(exe, wrong, next(environment for state, environment in runs if state == wrong))
        if r.returncode != 1 or f'FAIL {wrong}:' not in r.stderr:
            raise RuntimeError(f'{name} mutant not exposed by "{wrong}": {r.returncode} {r.stdout} {r.stderr}')
    return len(runs)


def check_launcher():
    """The launcher option sets and records the switch, and only the option does."""
    text = (ROOT / 'scripts/run.py').read_text(encoding='utf-8')
    marks = ("ap.add_argument('--fps-limit',", 'if not 0<=args.fps_limit<=240:', 'for key in list(env):',
             "if args.fps_limit:env['GCM_FLIP_LIMIT_FPS']=str(args.fps_limit)",
             "if args.fps_limit_grid:env['GCM_FLIP_LIMIT_GRID']='1'", "'GCM_FLIP_LIMIT_FPS','GCM_FLIP_LIMIT_GRID','PERF'")
    places = [text.index(mark) for mark in marks]
    assert places == sorted(places), 'launcher: the strip must come before the set, the record last'
    import check_runtime_profile as profiles
    def case():
        made = profiles.ExecutionProfileTests('test_flip_default')
        made.setUp()
        return made
    def launch(*options, inherited=None):
        made = case()
        try:
            with patch.dict(os.environ, inherited or {}):
                record, env = made.launch(*options)
            return record['environment'].get(FPS), env.get(FPS), record['environment'].get(GRID), env.get(GRID)
        finally:
            made.doCleanups()
    def rejected(*options):
        made = case()
        try:
            made.rejected(re.escape(LAUNCH_RANGE), *options)
        finally:
            made.doCleanups()
    off = (None, None, None, None)
    results = (
        ('default', launch(), off),
        ('inherited value cleared', launch(inherited={FPS: '30'}), off),
        ('inherited grid cleared', launch('--fps-limit', '30', inherited={GRID: '1'}), ('30', '30', None, None)),
        ('--fps-limit 0', launch('--fps-limit', '0'), off),
        ('--fps-limit 30', launch('--fps-limit', '30'), ('30', '30', None, None)),
        ('--fps-limit 1', launch('--fps-limit', '1'), ('1', '1', None, None)),
        ('--fps-limit 240', launch('--fps-limit', '240'), ('240', '240', None, None)),
        ('--fps-limit 30 over an inherited value', launch('--fps-limit', '30', inherited={FPS: '240'}), ('30', '30', None, None)),
        ('--fps-limit 60 --fps-limit-grid', launch('--fps-limit', '60', '--fps-limit-grid'), ('60', '60', '1', '1')),
    )
    for name, got, want in results:
        if got != want:
            raise RuntimeError(f'launcher {name}: record, env = {got}; want {want}')
    for value in ('241', '1000', '-1'):
        rejected('--fps-limit', value)
    made = case()
    try:
        made.rejected(re.escape('--fps-limit-grid needs --fps-limit'), '--fps-limit-grid')
    finally:
        made.doCleanups()
    def interval(*options, inherited=None):
        made = case()
        try:
            with patch.dict(os.environ, inherited or {}):
                record, env = made.launch(*options)
            return record['environment'].get(MIN_INTERVAL), env.get(MIN_INTERVAL)
        finally:
            made.doCleanups()
    def refused(pattern, *options):
        made = case()
        try:
            made.rejected(re.escape(pattern), *options)
        finally:
            made.doCleanups()
    intervals = (
        ('interval default', interval('--prompt-flip'), (None, None)),
        ('interval inherited value cleared', interval('--prompt-flip', inherited={MIN_INTERVAL: '0'}), (None, None)),
        ('--flip-min-interval-us 0', interval('--prompt-flip', '--flip-min-interval-us', '0'), ('0', '0')),
        ('--flip-min-interval-us 100000', interval('--prompt-flip', '--flip-min-interval-us', '100000'), ('100000', '100000')),
        ('--flip-min-interval-us 0 with the limit', interval('--fps-limit', '30', '--flip-min-interval-us', '0'), ('0', '0')),
    )
    for name, got, want in intervals:
        if got != want:
            raise RuntimeError(f'launcher {name}: record, env = {got}; want {want}')
    for value in ('100001', '-1'):
        refused(INTERVAL_RANGE, '--prompt-flip', '--flip-min-interval-us', value)
    refused(INTERVAL_NEEDS, '--flip-min-interval-us', '0')
    return len(results) + len(intervals) + 7


def check_fixture(out):
    """The flip fixture of the vendor file in its mode both, with GCM_FLIP_LIMIT_FPS as the only switch."""
    import check_gcm_flip_prompt as flip
    exe, log = flip.build(out, 'limit-fixture', flip.SOURCE.read_text(encoding='utf-8'))
    if not exe:
        raise RuntimeError('the flip fixture does not build: ' + log)
    env = {key: value for key, value in os.environ.items() if not key.startswith('GCM_')}
    env.update({FPS: '30', 'FLIP_LAT': '1'})
    r = subprocess.run([str(exe), 'both'], capture_output=True, text=True, timeout=120, env=env)
    if r.returncode != 0 or 'PASS mode=both' not in r.stdout:
        raise RuntimeError(f'the flip fixture in mode both with the limit only: {r.returncode} '
                           f'{r.stdout[-600:]} {r.stderr[-600:]}')


def main():
    with tempfile.TemporaryDirectory(prefix='flip-limit-') as directory:
        states = check_states(Path(directory))
        check_fixture(Path(directory))
    launches = check_launcher()
    print(f'PASS: GCM_FLIP_LIMIT_FPS holds only the present of an early flip (GCM_FLIP_LIMIT_GRID: deadline grid) '
          f'and MS_TEST_FLIP_SEQUENCE changes its rate in one run; {states} states, {len(MUTANTS)} mutants exposed; '
          f'the flip fixture in mode both with the limit only; launcher: {launches} launches')


if __name__ == '__main__':
    main()
