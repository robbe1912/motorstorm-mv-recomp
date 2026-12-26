/* The PAD_SCRIPT_CLOCK=plan block of cellPad.c on a fake plan clock.
 * scripts/check_plan_input.py strips the platform includes of cellPad.c,
 * writes the result as cellPad_under_test.c into the build directory and
 * builds this file with that directory on the include path.
 *
 * usage: plan_pad_harness <mode> [script]
 * The mode picks the run. The script is the value of PAD_SCRIPT. A run
 * prints the lines of the pad and ends with "MODE <name> ok". A failed
 * check prints "FAIL <mode>: <check>" and exits with 1.
 *
 * Modes:
 *   parse           the count line, four events, no press before the first race
 *   fire            the fire rule at and after the tick, the hold, a late poll
 *   race            the race field, the countdown field, k=0 at GO, one press
 *   hold-end        the next countdown ends a hold; an f event runs in any state
 *   measured        the counters of the measured plan after the Havok entry of
 *                   each frame (check_frame_time.py): a frame without a tick
 *                   holds c, the GO frame counts one tick
 *   clock-off       the hook returns -1: one line, no event, the PAD_FILE
 *                   line of the wall clock
 *   clock-late      the hook comes on after three polls; a late event fires
 *   file            PAD_FILE with the plan clock: the receipt holds the clock
 *   value           PAD_SCRIPT_CLOCK with another value: the script is off
 *   malformed       the script of the argument is off from its malformed event
 *   wall            the wall clock, PAD_SCRIPT_CLOCK unset
 *   wall-explicit   the wall clock, PAD_SCRIPT_CLOCK=wall
 */
#define _CRT_SECURE_NO_WARNINGS
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* Fake Win32/XInput layer before including cellPad.c (the stand-alone build
 * of scripts/check_pad_xinput_backoff.py). */
#ifndef _WIN32
#define _WIN32 1
#define PLAN_PAD_POSIX_HOST 1
#endif
#undef PS3RECOMP_PAD_USE_SDL2

typedef uint32_t DWORD;
typedef uint16_t WORD;
typedef uint8_t BYTE;
typedef int16_t SHORT;
typedef int BOOL;
typedef void* HWND;

#define ERROR_SUCCESS 0u
#define ERROR_DEVICE_NOT_CONNECTED 1167u

#define XINPUT_GAMEPAD_DPAD_UP        0x0001
#define XINPUT_GAMEPAD_DPAD_DOWN      0x0002
#define XINPUT_GAMEPAD_DPAD_LEFT      0x0004
#define XINPUT_GAMEPAD_DPAD_RIGHT     0x0008
#define XINPUT_GAMEPAD_START          0x0010
#define XINPUT_GAMEPAD_BACK           0x0020
#define XINPUT_GAMEPAD_LEFT_THUMB     0x0040
#define XINPUT_GAMEPAD_RIGHT_THUMB    0x0080
#define XINPUT_GAMEPAD_LEFT_SHOULDER  0x0100
#define XINPUT_GAMEPAD_RIGHT_SHOULDER 0x0200
#define XINPUT_GAMEPAD_A              0x1000
#define XINPUT_GAMEPAD_B              0x2000
#define XINPUT_GAMEPAD_X              0x4000
#define XINPUT_GAMEPAD_Y              0x8000

typedef struct {
    WORD wButtons;
    BYTE bLeftTrigger;
    BYTE bRightTrigger;
    SHORT sThumbLX;
    SHORT sThumbLY;
    SHORT sThumbRX;
    SHORT sThumbRY;
} XINPUT_GAMEPAD;

typedef struct {
    DWORD dwPacketNumber;
    XINPUT_GAMEPAD Gamepad;
} XINPUT_STATE;

typedef struct {
    WORD wLeftMotorSpeed;
    WORD wRightMotorSpeed;
} XINPUT_VIBRATION;

static uint64_t g_now_ms = 1000;

static DWORD fake_XInputGetState(DWORD idx, XINPUT_STATE* st) {
    if (idx != 0) return ERROR_DEVICE_NOT_CONNECTED;
    memset(st, 0, sizeof(*st));
    return ERROR_SUCCESS;
}
static uint64_t fake_GetTickCount64(void) { return g_now_ms; }
static SHORT fake_GetAsyncKeyState(int vkey) { (void)vkey; return 0; }
static HWND fake_GetForegroundWindow(void) { return NULL; }
static DWORD fake_GetWindowThreadProcessId(HWND w, DWORD* pid) {
    (void)w; if (pid) *pid = 1; return 1;
}
static DWORD fake_GetCurrentProcessId(void) { return 1; }

#define GetTickCount64 fake_GetTickCount64
#define XInputGetState fake_XInputGetState
#define XInputSetState fake_XInputSetState
#define GUEST_PTR(p, T) ((T)(p))
#define GetAsyncKeyState fake_GetAsyncKeyState
#define GetForegroundWindow fake_GetForegroundWindow
#define GetWindowThreadProcessId fake_GetWindowThreadProcessId
#define GetCurrentProcessId fake_GetCurrentProcessId
#define VK_UP 0x26
#define VK_DOWN 0x28
#define VK_LEFT 0x25
#define VK_RIGHT 0x27
#define VK_RETURN 0x0D
#define VK_SPACE 0x20
#define VK_TAB 0x09
#define VK_ESCAPE 0x1B
static DWORD fake_XInputSetState(DWORD idx, XINPUT_VIBRATION* v) {
    (void)idx; (void)v; return ERROR_SUCCESS;
}

/* Guest memory: one CellPadData at GUEST. */
#define GUEST 0x10000u
static unsigned char g_guest[256];
static void fake_write32(unsigned ea, uint32_t v) { memcpy(g_guest + (ea - GUEST), &v, 4); }
static void fake_write16(unsigned ea, uint16_t v) { memcpy(g_guest + (ea - GUEST), &v, 2); }
#define vm_write8(ea, v) ((g_guest[(ea) - GUEST] = (uint8_t)(v)))
#define vm_write16(ea, v) fake_write16((ea), (v))
#define vm_write32(ea, v) fake_write32((ea), (v))
#define vm_read32(ea) ((void)(ea), 0u)

/* Hooks of the vendor copy of cellPad.c (rsx_capture_event.h,
 * loadtime_trace.h). Inert no-ops. */
static void rsx_capture_pad_notify(unsigned mask) { (void)mask; }
static int loadtime_on(void) { return 0; }
static void loadtime_event(const char* kind, const char* detail) {
    (void)kind; (void)detail;
}
static const void* const pad_vendor_hook_sink[] = {
    (const void*)rsx_capture_pad_notify,
    (const void*)loadtime_on,
    (const void*)loadtime_event,
};

/* The plan clock hook (ps3emu/plan_clock.h): the frame wrapper of the game
 * provides the real one. The harness sets the four counters. */
#include "ps3emu/plan_clock.h"
static struct plan_clock g_clock = {0, 0, 0, 0};
static int g_clock_on = 0;
int motorstorm_plan_clock(struct plan_clock *out) {
    if (!g_clock_on) return -1;
    *out = g_clock;
    return 0;
}

#include "cellPad_under_test.c"

#define CHECK(cond) do { \
    if (!(cond)) { \
        fprintf(stderr, "FAIL %s: %s\n", g_mode, #cond); \
        return 1; \
    } \
} while (0)

static const char* g_mode = "";

static void put(const char* name, const char* value) {
#if defined(_WIN32) && !defined(PLAN_PAD_POSIX_HOST)
    _putenv_s(name, value);
#else
    if (value) setenv(name, value, 1); else unsetenv(name);
#endif
}

static CellPadData g_data;

/* One poll of port 0 four milliseconds after the one before. */
static unsigned poll(void) {
    memset(g_guest, 0, sizeof g_guest);
    g_now_ms += 4;
    cellPadGetData(0, (CellPadData*)(uintptr_t)GUEST);
    memcpy(&g_data, g_guest, sizeof g_data);
    return (unsigned)g_data.len;
}

/* The buttons as one mask: (DIGITAL2 << 8) | DIGITAL1. */
static unsigned pressed(void) {
    return ((unsigned)g_data.button[CELL_PAD_BTN_OFFSET_DIGITAL2] << 8) |
           (unsigned)g_data.button[CELL_PAD_BTN_OFFSET_DIGITAL1];
}

static void set_clock(long long race, long long race_tick, long long countdown_tick,
                      long long frame) {
    g_clock.race = race;
    g_clock.race_tick = race_tick;
    g_clock.countdown_tick = countdown_tick;
    g_clock.frame = frame;
    g_clock_on = 1;
}

static long long g_file_size(const char* path) {
    FILE* f = fopen(path, "rb");
    long long size = 0;
    if (!f) return -1;
    while (fgetc(f) != EOF) size++;
    fclose(f);
    return size;
}

static void write_file(const char* path, const char* text) {
    FILE* f = fopen(path, "wb");
    if (!f) { fprintf(stderr, "FAIL %s: cannot write %s\n", g_mode, path); exit(1); }
    fputs(text, f);
    fclose(f);
}

/* PAD_FILE before the first poll: one CROSS for four polls. */
static const char* const kPadFile = "pad_under_test.txt";

static int run_mode(const char* mode, const char* script) {
    g_mode = mode;
    if (script) put("PAD_SCRIPT", script);
    if (!strcmp(mode, "wall") || !strcmp(mode, "wall-explicit")) {
        if (!strcmp(mode, "wall-explicit")) put("PAD_SCRIPT_CLOCK", "wall");
        cellPadInit(7);
        set_clock(1, 0, -1, 1);
        /* The plan clock runs far past the event time: the wall clock
         * ignores it. The press comes at t0 + 1000 ms: poll 250, four
         * milliseconds apart, and holds for 40 polls. */
        for (int i = 0; i < 400; i++) {
            g_clock.race_tick = i;
            poll();
            if (i < 250) CHECK(pressed() == 0);
            if (i == 250 || i == 289) CHECK(pressed() == 0x0400);
            if (i == 290) CHECK(pressed() == 0);
        }
    } else if (!strcmp(mode, "parse")) {
        put("PAD_SCRIPT_CLOCK", "plan");
        cellPadInit(7);
        set_clock(0, -1, -1, 100);
        for (int i = 0; i < 5; i++) { poll(); CHECK(pressed() == 0); }
    } else if (!strcmp(mode, "fire")) {
        put("PAD_SCRIPT_CLOCK", "plan");
        cellPadInit(7);
        set_clock(1, 0, -1, 40);
        for (int i = 0; i < 30; i++) { g_clock.race_tick = i; poll(); CHECK(pressed() == 0); }
        for (int i = 30; i < 33; i++) { g_clock.race_tick = i; poll(); CHECK(pressed() == 0x0200); }
        g_clock.race_tick = 33; poll(); CHECK(pressed() == 0);
        /* Two polls in one tick: the second is not a later tick. */
        g_clock.race_tick = 50; poll(); CHECK(pressed() == 0);
        g_clock.race_tick = 50; poll(); CHECK(pressed() == 0);
        /* The first poll behind the whole window of the second event: one
         * press of one poll. */
        g_clock.race_tick = 105; poll(); CHECK(pressed() == 0x0008);
        g_clock.race_tick = 106; poll(); CHECK(pressed() == 0);
        for (int i = 107; i < 120; i++) { g_clock.race_tick = i; poll(); CHECK(pressed() == 0); }
    } else if (!strcmp(mode, "race")) {
        put("PAD_SCRIPT_CLOCK", "plan");
        cellPadInit(7);
        set_clock(1, -1, 84, 100);
        poll(); CHECK(pressed() == 0);
        g_clock.countdown_tick = 85; poll(); CHECK(pressed() == 0x4000);
        g_clock.countdown_tick = 86; poll(); CHECK(pressed() == 0x4000);
        g_clock.countdown_tick = 87; poll(); CHECK(pressed() == 0);
        set_clock(1, 0, -1, 193);
        poll(); CHECK(pressed() == 0x0010); /* k=0: GO */
        g_clock.race_tick = 1; poll(); CHECK(pressed() == 0);
        g_clock.race_tick = 5; poll(); CHECK(pressed() == 0); /* r=2 only */
        set_clock(2, -1, 85, 300);
        poll(); CHECK(pressed() == 0); /* the c event fired once */
        set_clock(2, 4, -1, 393);
        poll(); CHECK(pressed() == 0);
        g_clock.race_tick = 5; poll(); CHECK(pressed() == 0x0040);
        g_clock.race_tick = 6; poll(); CHECK(pressed() == 0);
    } else if (!strcmp(mode, "hold-end")) {
        put("PAD_SCRIPT_CLOCK", "plan");
        cellPadInit(7);
        set_clock(1, 99, -1, 9);
        poll(); CHECK(pressed() == 0);
        g_clock.race_tick = 100; poll(); CHECK(pressed() == 0x0200);
        g_clock.race_tick = 150; poll(); CHECK(pressed() == 0x0200);
        set_clock(2, -1, 3, 10); /* the restart countdown: the hold ends */
        poll(); CHECK(pressed() == 0x0080); /* f=10 fires in the countdown */
        g_clock.frame = 11; poll(); CHECK(pressed() == 0x0080);
        g_clock.frame = 12; poll(); CHECK(pressed() == 0x0080);
        g_clock.frame = 13; poll(); CHECK(pressed() == 0);
        set_clock(2, 0, -1, 500);
        poll(); CHECK(pressed() == 0); /* k=100 fired in race 1 only */
        g_clock.race_tick = 100; poll(); CHECK(pressed() == 0);
    } else if (!strcmp(mode, "measured")) {
        /* The clock of each poll is the reading after the Havok entry of one
         * frame of the fixture of check_frame_time.py (PLAN_CLOCK_MEASURED_AFTER):
         * (f, r, k, c). The plan of the frames: none, one, one, two, one, none, ... A
         * frame without a tick holds c and k. */
        static const long long seq[19][4] = {
            {1, 0, -1, -1}, {2, 0, -1, -1}, {3, 0, -1, -1},
            {4, 1, -1, 1}, {5, 1, -1, 3}, {6, 1, -1, 4}, {7, 1, -1, 4}, {8, 1, -1, 5},
            {9, 1, -1, 6},
            {10, 1, 1, -1}, {11, 1, 1, -1}, {12, 1, 2, -1},
            {13, 2, -1, 1}, {14, 2, -1, 3}, {15, 2, -1, 4}, {16, 2, -1, 4}, {17, 2, -1, 5},
            {18, 2, -1, 6}, {19, 2, 1, -1},
        };
        /* c=3 fires in frame 5 and holds two ticks: frame 6 counts one tick,
         * frame 7 plans none and holds c=4, frame 8 reads c=5. k=1 fires in
         * the GO frame 10 (k=0 is stepped over: the frame counts one tick) and
         * holds one tick. c=4 of race 2 fires in frame 15 and holds three
         * ticks: frames 16 to 18 read 4, 5, 6. The countdown end of frame 19
         * reads c=-1 and ends the hold. */
        static const unsigned press[19] = {0, 0, 0, 0, 0x4000, 0x4000, 0x4000, 0, 0,
                                           0x0010, 0x0010, 0, 0, 0,
                                           0x8000, 0x8000, 0x8000, 0x8000, 0};
        put("PAD_SCRIPT_CLOCK", "plan");
        cellPadInit(7);
        for (int i = 0; i < 19; i++) {
            set_clock(seq[i][1], seq[i][2], seq[i][3], seq[i][0]);
            poll();
            CHECK(pressed() == press[i]);
        }
    } else if (!strcmp(mode, "clock-off") || !strcmp(mode, "clock-late")) {
        put("PAD_SCRIPT_CLOCK", "plan");
        cellPadInit(7);
        if (!strcmp(mode, "clock-off")) put("PAD_FILE", kPadFile);
        for (int i = 0; i < 3; i++) { poll(); CHECK(pressed() == 0); }
        if (!strcmp(mode, "clock-off")) {
            write_file(kPadFile, "0x4000 4\n"); /* the file comes after the polls */
            poll(); CHECK(pressed() == 0x4000);
            CHECK(g_file_size(kPadFile) == 0); /* the receipt consumed it */
            for (int i = 0; i < 3; i++) { poll(); CHECK(pressed() == 0x4000); }
            poll(); CHECK(pressed() == 0);
        } else {
            set_clock(1, 7, -1, 30);
            poll(); CHECK(pressed() == 0x0200); /* behind k=5: it fires */
            g_clock.race_tick = 8; poll(); CHECK(pressed() == 0);
        }
    } else if (!strcmp(mode, "file")) {
        cellPadInit(7);
        write_file(kPadFile, "0x4000 4\n");
        put("PAD_FILE", kPadFile);
        set_clock(0, -1, -1, 102);
        poll(); CHECK(pressed() == 0x4000);
        CHECK(g_file_size(kPadFile) == 0);
        for (int i = 0; i < 3; i++) { poll(); CHECK(pressed() == 0x4000); }
        poll(); CHECK(pressed() == 0);
    } else if (!strcmp(mode, "value")) {
        put("PAD_SCRIPT_CLOCK", "fast");
        cellPadInit(7);
        set_clock(1, 5, -1, 5);
        for (int i = 0; i < 3; i++) { poll(); CHECK(pressed() == 0); }
    } else if (!strcmp(mode, "malformed")) {
        put("PAD_SCRIPT_CLOCK", "plan");
        cellPadInit(7);
        set_clock(1, 5, 5, 5);
        for (int i = 0; i < 3; i++) { poll(); CHECK(pressed() == 0); }
    } else {
        fprintf(stderr, "FAIL %s: unknown mode\n", mode);
        return 1;
    }
    /* The stubs are three: the pad calls none of them here. */
    CHECK(sizeof(pad_vendor_hook_sink) / sizeof(pad_vendor_hook_sink[0]) == 3);
    printf("MODE %s ok\n", mode);
    return 0;
}

int main(int argc, char** argv) {
    if (argc < 2) { fprintf(stderr, "usage: plan_pad_harness <mode> [script]\n"); return 2; }
    /* The three vendor hooks that cellPad.c calls stay in the sink. */
    if (sizeof(pad_vendor_hook_sink) / sizeof(pad_vendor_hook_sink[0]) != 3) return 2;
    return run_mode(argv[1], argc > 2 ? argv[2] : NULL);
}
