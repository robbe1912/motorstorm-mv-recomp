"""Compile the production GCM_FLIP_LIMIT_FPS hold decision (its GCM_FLIP_LIMIT_GRID deadline grid, and the
places of GCM_FLIP_LIMIT_RESERVE) against an authored frame clock."""
import os
import re
import subprocess
import tempfile
from pathlib import Path
from unittest.mock import patch
from check_rsx_submit_draws import VIDEO, compile_c, function

ROOT = Path(__file__).resolve().parents[1]
FPS = 'GCM_FLIP_LIMIT_FPS'
GRID = 'GCM_FLIP_LIMIT_GRID'
RESERVE = 'GCM_FLIP_LIMIT_RESERVE'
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
PRESENT = 'static void present_guest_frame(void)'
ITERATION = 'static int frame_clock_iteration(int rsx_ok, unsigned flip_limit_fps)'
# The loop of src/main.cpp: what each change must keep.
LOOP = (
    ('read once', 'const unsigned flip_limit_fps = cellGcm_flip_limit_fps();', 1),
    ('slice', 'const unsigned slice = flip_limit_slice_100ns(flip_limit_fps, hrtimer ? 10000u : 20000u);', 1),
    ('timer', 'due.QuadPart = -(LONGLONG)slice;', 1),
    ('kick wait', 'WaitForSingleObject(kick, (slice + 9999) / 10000);', 1),
    ('sleep', 'Sleep((slice + 9999) / 10000);', 1),
    ('POSIX sleep', 'Sleep((flip_limit_slice_100ns(flip_limit_fps, 20000) + 9999) / 10000);', 1),
    ('iteration', 'if (!frame_clock_iteration(rsx_ok, flip_limit_fps)) rsx_ok = 0;', 2),
)
SEP = '\n\n'
ITERATION_CALL = 'if (!frame_clock_iteration(rsx_ok, flip_limit_fps)) rsx_ok = 0;'
# The GCM state and the host backend that the production code reads. The frame
# clock time is authored: clock_ns is the time, clock_step_ns is what one read costs.
HEAD = r'''#define _CRT_SECURE_NO_WARNINGS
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
#ifdef _WIN32
typedef union { long long QuadPart; } LARGE_INTEGER;
static void QueryPerformanceFrequency(LARGE_INTEGER* value) { value->QuadPart = (long long)GIGA; }   /* one tick is 1 ns */
static void QueryPerformanceCounter(LARGE_INTEGER* value) { value->QuadPart = (long long)clock_read(); }
#else
typedef unsigned long long ULONGLONG;
static ULONGLONG GetTickCount64(void) { return (ULONGLONG)(clock_read() / MS); }   /* whole ms, as the POSIX build */
#endif
static unsigned env_reads;
static const char* rsx_env_once(const char* name) { env_reads++; return getenv(name); }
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
'''
MIDDLE = r'''
/* The host backend and the loop around the production iteration. */
static long g_frames_presented;
static long InterlockedIncrement(long* value) { return ++*value; }
static int drains, flips;
static int rsx_backend_pump(void) { return 0; }
static void rsx_backend_present(void) { note('P'); }
static int backend_place = -1;            /* GCM_FLIP_LIMIT_RESERVE: 1 a place is free, 0 none, -1 no reserve */
static unsigned backend_asked;
static int rsx_backend_place(unsigned fps) { backend_asked = fps; return backend_place; }
static void cellGcm_rsx_process_fifo(void) { drains++; }
static unsigned cellGcm_flip_request_count(void) { return (unsigned)flips; }
'''
TEST = r'''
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

/* The backend has places for finished frames: a flip waits for a place and not for a time. */
static void state_reserve(void) {
    unsigned fps = cellGcm_flip_limit_fps();
    backend_place = 1;
    at(100 * MS); frame_ready(1); iterate(fps);
    at(102 * MS); frame_ready(1); iterate(fps);
    at(104 * MS); frame_ready(1); iterate(fps);
    expect_u64("a free place takes a frame that comes early", (u64)presented(), 3);
    expect_u64("the backend knows the limit", backend_asked, fps);
    expect_u64("no deadline ends the slice", flip_limit_slice_100ns(fps, 400000u), 400000u);
    backend_place = 0;
    at(106 * MS); frame_ready(1); iterate(fps);
    at(400 * MS); iterate(fps);
    expect_u64("without a place the flip waits, also after its period", (u64)presented(), 3);
    expect_u64("the held flip is not taken", (u64)s_flip_pending, 1);
    backend_place = 1;
    at(401 * MS); iterate(fps);
    expect_u64("it goes in when a place is free", (u64)presented(), 4);
    backend_place = -1;                      /* the window moved to a screen with another rate */
    at(402 * MS); frame_ready(1); iterate(fps);
    expect_u64("without a reserve the limit holds the flip", (u64)presented(), 4);
    expect_u64("and its deadline ends the slice", flip_limit_slice_100ns(fps, 400000u), 323334u);
    at(435 * MS); iterate(fps);
    expect_u64("until the end of the period", (u64)presented(), 5);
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
        {"grid", state_grid}, {"nogrid", state_nogrid}, {"grid_rejected", state_nogrid},
        {"reserve", state_reserve},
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
    ('grid', {FPS: '60', GRID: '1'}), ('nogrid', {FPS: '60'}),
    ('grid_rejected', [{FPS: '60', GRID: value} for value in ('10', '1 ', ' 1', '', '0', '2', 'true', 'on')]),
    ('reserve', {FPS: '30'}),
)
# The run log line of the first hold: state: frames a second.
HELD = {'hold30': 30, 'hold60': 60, 'hold120': 120, 'first': 30, 'pause': 30, 'no_block': 30,
        'grid': 60, 'nogrid': 60, 'grid_rejected': 60, 'reserve': 30}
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
    ('grid on by default', 'LIMIT', "on = e && e[0] == '1' && !e[1];", "on = !e || (e[0] == '1' && !e[1]);", 'nogrid'),
    ('grid value not exact', 'LIMIT', "on = e && e[0] == '1' && !e[1];", "on = e && e[0] == '1';", 'grid_rejected'),
    ('grid off', 'ITERATION', 'if (flip_limit_grid_on() && s_flip_limit_presents &&',
     'if (0 && flip_limit_grid_on() && s_flip_limit_presents &&', 'grid'),
    ('grid tolerance of a period', 'ITERATION', 'now - s_flip_limit_present_ns < period + period / 8)',
     'now - s_flip_limit_present_ns < period + period)', 'grid'),
    ('grid never restarts', 'ITERATION', '                s_flip_limit_present_ns = now;',
     '                s_flip_limit_present_ns = s_flip_limit_presents ? s_flip_limit_present_ns + period : now;', 'grid'),
    ('reserve not asked', 'LIMIT', '    if (place >= 0) return !place;\n', '', 'reserve'),
    ('no wait for a place', 'LIMIT', 'if (place >= 0) return !place;', 'if (place >= 0) return 0;', 'reserve'),
    ('no reserve is no place', 'LIMIT', 'if (place >= 0) return !place;', 'if (place) return place < 0;', 'hold30'),
    ('slice of a deadline with a reserve', 'LIMIT', ' || s_flip_limit_reserve) return slice_100ns;', ') return slice_100ns;', 'reserve'),
    ('slice without a deadline for ever', 'LIMIT', 's_flip_limit_reserve = place >= 0;', 's_flip_limit_reserve |= place >= 0;', 'reserve'),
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
    loop = main[main.index('static DWORD WINAPI frame_clock(LPVOID)'):]
    for name, line, count in LOOP:
        assert loop.count(line) == count, f'{name}: {loop.count(line)} times'
    assert 'due.QuadPart = -10000;' not in loop
    assert loop.index('cellGcmTickFlip();') < loop.index(ITERATION_CALL)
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
        'ITERATION': function(main, ITERATION),
    }


def build(found, out, name):
    order = ('VBLANK', 'INTERVAL', 'FALLBACK', 'PARSER', 'LIMIT_ON', 'SWITCH', 'PROMPT', 'AT_TAKE', 'HOLD_ENABLED',
             'REQUESTED', 'BEAT', 'PEEK', 'TAKE')
    host = ('LIMIT', 'PRESENT', 'ITERATION')
    unit = out / (name + '.c')
    exe = out / (name + '.exe' if os.name == 'nt' else name)
    unit.write_text(HEAD + SEP.join(found[key] for key in order) + MIDDLE + SEP.join(found[key] for key in host) + TEST,
                    encoding='utf-8')
    compile_c(unit, exe, out)
    return exe


def run(exe, state, environment):
    env = {key: value for key, value in os.environ.items() if not key.startswith('GCM_')}
    env.update(environment)
    return subprocess.run([str(exe), state], capture_output=True, text=True, timeout=20, env=env)


def lines_ok(name, environment, lines):
    """The run log of a state: the line of the first hold, one report, or nothing."""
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
             "if args.fps_limit_grid:env['GCM_FLIP_LIMIT_GRID']='1'",
             "if args.fps_limit_reserve:env['GCM_FLIP_LIMIT_RESERVE']=str(args.fps_limit_reserve)",
             "'GCM_FLIP_LIMIT_FPS','GCM_FLIP_LIMIT_GRID','GCM_FLIP_LIMIT_RESERVE','PERF'")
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
    def reserve(*options, inherited=None):
        made = case()
        try:
            with patch.dict(os.environ, inherited or {}):
                record, env = made.launch(*options)
            return record['environment'].get(RESERVE), env.get(RESERVE)
        finally:
            made.doCleanups()
    reserves = (
        ('inherited reserve cleared', reserve('--fps-limit', '30', inherited={RESERVE: '2'}), (None, None)),
        ('--fps-limit-reserve 0', reserve('--fps-limit', '30', '--fps-limit-reserve', '0'), (None, None)),
        ('--fps-limit-reserve 2', reserve('--fps-limit', '30', '--fps-limit-reserve', '2'), ('2', '2')),
        ('--fps-limit-reserve 1 with the preset and vsync', reserve('--preset', 'race', '--vsync', '1', '--fps-limit', '30', '--fps-limit-reserve', '1'), ('1', '1')),
    )
    for name, got, want in reserves:
        if got != want:
            raise RuntimeError(f'launcher {name}: record, env = {got}; want {want}')
    for pattern, *options in (('The reserve must be 0 (off) or 1..3 frames', '--fps-limit', '30', '--fps-limit-reserve', '4'),
                              ('The reserve must be 0 (off) or 1..3 frames', '--fps-limit', '30', '--fps-limit-reserve', '-1'),
                              ('--fps-limit-reserve needs --fps-limit and vsync', '--fps-limit-reserve', '1'),
                              ('--fps-limit-reserve needs --fps-limit and vsync', '--fps-limit', '30', '--fps-limit-reserve', '1', '--vsync', '0'),
                              ('--fps-limit-reserve needs --fps-limit and vsync', '--preset', 'race', '--fps-limit', '30', '--fps-limit-reserve', '1')):
        made = case()
        try:
            made.rejected(re.escape(pattern), *options)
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
    return len(results) + len(reserves) + 5 + len(intervals) + 7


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
    print(f'PASS: GCM_FLIP_LIMIT_FPS holds only the present of an early flip (GCM_FLIP_LIMIT_GRID: deadline grid; GCM_FLIP_LIMIT_RESERVE: places); {states} states, '
          f'{len(MUTANTS)} mutants exposed; the flip fixture in mode both with the limit only; '
          f'launcher: {launches} launches')


if __name__ == '__main__':
    main()
