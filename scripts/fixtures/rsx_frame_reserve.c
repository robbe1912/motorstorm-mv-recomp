/* GCM_FLIP_LIMIT_RESERVE: the parts of the renderer that let finished frames
 * wait for their turn, against an authored swap chain, screen and clock. */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "rsx_frame_reserve.h"

typedef uint64_t u64;
typedef unsigned long long ULONGLONG;
typedef int HRESULT;
typedef unsigned DWORD;
typedef void* HANDLE;
typedef void* HMONITOR;
typedef struct { long long QuadPart; } LARGE_INTEGER;
typedef struct { unsigned cbSize; char szDevice[32]; } MONITORINFO, MONITORINFOEXA;
typedef struct { unsigned dmSize, dmDisplayFrequency; } DEVMODEA;
#define SUCCEEDED(hr) ((hr) >= 0)
#define WAIT_OBJECT_0 0u
#define WAIT_TIMEOUT 258u
#define WAIT_FAILED 0xFFFFFFFFu
#define MONITOR_DEFAULTTONEAREST 2
#define ENUM_CURRENT_SETTINGS (-1)
#define MS 1000000ull

/* The swap chain of the test: `latency` frames may wait, and the screen takes
 * one every `interval` refreshes. Each frame that leaves makes a place free. */
static struct {
    int latency, places, queued, refused;
    unsigned waits, long_waits, monitor_reads, closed;
    unsigned hz;           /* what the screen reports */
    double real_hz;        /* what it does, if that is another rate */
    int no_monitor, other_monitor;
    int broken, stuck;     /* each wait fails; the screen takes no frame */
    u64 now_ns, next_ns;
} chain;
static unsigned interval_of_present;

static void screen_until(u64 at) {
    while (chain.queued && chain.next_ns <= at) {
        chain.queued--; chain.places++;
        chain.next_ns += (u64)(interval_of_present * 1e9 / (chain.real_hz > 0 ? chain.real_hz : chain.hz));
    }
    chain.now_ns = at;
}
typedef struct SwapChain SwapChain;
typedef struct {
    HRESULT (*SetMaximumFrameLatency)(SwapChain*, unsigned);
    HANDLE (*GetFrameLatencyWaitableObject)(SwapChain*);
} SwapChainVtbl;
struct SwapChain { const SwapChainVtbl* lpVtbl; };
static HRESULT set_latency(SwapChain* sc, unsigned frames) {
    (void)sc;
    if (chain.refused) return -1;
    chain.latency = chain.places = (int)frames;
    return 0;
}
static HANDLE waitable(SwapChain* sc) { (void)sc; return &chain; }
static const SwapChainVtbl vtable = {set_latency, waitable};
static SwapChain swap_chain = {&vtable};
static struct { SwapChain* swap_chain; void* hwnd; int vsync; } s_d3d;

static unsigned WaitForSingleObject(HANDLE handle, unsigned ms) {
    if (handle != &chain) { fprintf(stderr, "a wait without the object\n"); exit(3); }
    chain.waits++;
    if (chain.broken) return WAIT_FAILED;
    if (!chain.places && ms) {
        chain.long_waits++;
        if (chain.stuck) { chain.now_ns += ms * MS; return WAIT_TIMEOUT; }
        screen_until(chain.next_ns);
    }
    if (!chain.places) return WAIT_TIMEOUT;
    chain.places--;
    return WAIT_OBJECT_0;
}
static unsigned GetLastError(void) { return 6; }
static int slower_gpu;
static int gpu_scale_on(void) { return slower_gpu; }
static int CloseHandle(HANDLE handle) { chain.closed += handle == &chain; return 1; }
static ULONGLONG GetTickCount64(void) { return chain.now_ns / MS; }
static int QueryPerformanceCounter(LARGE_INTEGER* v) { v->QuadPart = (long long)chain.now_ns; return 1; }
static int QueryPerformanceFrequency(LARGE_INTEGER* v) { v->QuadPart = 1000000000; return 1; }
static void* MonitorFromWindow(void* hwnd, unsigned flags) { (void)hwnd; (void)flags; return chain.other_monitor ? (void*)&vtable : &chain; }
static int GetMonitorInfoA(void* monitor, MONITORINFO* info) {
    (void)monitor;
    chain.monitor_reads++;
    if (info->cbSize != sizeof(MONITORINFOEXA)) exit(4);
    strcpy(info->szDevice, "SCREEN");
    return !chain.no_monitor;
}
static int EnumDisplaySettingsA(const char* device, int mode, DEVMODEA* out) {
    if (strcmp(device, "SCREEN") || mode != ENUM_CURRENT_SETTINGS || out->dmSize != sizeof *out) exit(5);
    out->dmDisplayFrequency = chain.hz;
    return 1;
}
/* PRODUCTION */

static int bad;
static const char* state;
static void want(const char* what, long long got, long long expected) {
    if (got != expected && bad++ < 8) fprintf(stderr, "FAIL %s: %s is %lld; want %lld\n", state, what, got, expected);
}
static void start(unsigned hz) {
    memset(&chain, 0, sizeof chain);
    memset(&s_reserve, 0, sizeof s_reserve);
    chain.hz = hz; chain.now_ns = 5000 * MS;
    s_d3d.swap_chain = &swap_chain; s_d3d.hwnd = &chain; s_d3d.vsync = 1;
    s_reserve.frames = reserve_wanted();
    reserve_start();
}
/* What the frame clock and the end of a batch do with a finished frame. */
static int offer(unsigned fps, u64 at) {
    screen_until(at);
    const int place = rsx_d3d12_frame_place(fps);
    if (!place) return 0;
    interval_of_present = s_reserve.interval ? s_reserve.interval : 1;
    reserve_present();
    if (!chain.queued) chain.next_ns = chain.now_ns + (u64)(interval_of_present * 1e9 / (chain.real_hz > 0 ? chain.real_hz : chain.hz));
    chain.queued++;
    return 1;
}

static void rules(void) {
    static const struct { const char* text; int frames; } values[] = {
        {NULL, 0}, {"", 0}, {"0", 0}, {"1", 1}, {"2", 2}, {"3", 3}, {"4", -1}, {"9", -1}, {"-1", -1}, {"00", -1}, {"1 ", -1}, {"10", -1}, {"on", -1}};
    static const struct { unsigned hz, fps, interval; } screens[] = {
        {90, 30, 3}, {60, 30, 2}, {59, 30, 2}, {120, 30, 4}, {119, 30, 4}, {60, 60, 1}, {59, 60, 1}, {61, 60, 1}, {240, 60, 4},
        {175, 175, 1}, {175, 88, 2}, {165, 82, 2}, {48, 24, 2}, {30, 30, 1},
        {144, 30, 0}, {150, 30, 0}, {175, 60, 0}, {75, 30, 0}, {100, 30, 0}, {58, 30, 0}, {63, 30, 0}, {300, 60, 0}, {40, 30, 0}, {29, 30, 0}, {14, 30, 0},
        {0, 30, 0}, {60, 0, 0}, {0, 0, 0}};
    char label[64];
    for (unsigned i = 0; i < sizeof values / sizeof *values; i++) {
        snprintf(label, sizeof label, "the value '%s'", values[i].text ? values[i].text : "(none)");
        want(label, rsx_reserve_parse(values[i].text), values[i].frames);
    }
    for (unsigned i = 0; i < sizeof screens / sizeof *screens; i++) {
        snprintf(label, sizeof label, "refreshes for %u frames at %u Hz", screens[i].fps, screens[i].hz);
        want(label, rsx_reserve_interval(screens[i].hz, screens[i].fps), screens[i].interval);
    }
}
static void turns(void) {
    rsx_reserve_turns t = {0};
    const u64 period = 33333333;
    static const struct { u64 at_ms; int late; } frames[] = {
        {1000, 0}, {1005, 0}, {1010, 0},        /* the title is ahead: turns at 1000, 1033, 1067 */
        {1100, 0}, {1134, 0},                   /* on time: 1100, and within the tolerance of 1 ms after 1133 */
        {1180, 1},                              /* its turn was 1167 */
        {1200, 0}, {1246, 0}, {1249, 0},        /* turns from 1180 on: 1213, 1247, 1280 */
        {1320, 1}, {1360, 1},
        {5000, 0}, {5005, 0}};                  /* a load: no late frame, and new turns */
    for (unsigned i = 0; i < sizeof frames / sizeof *frames; i++) {
        char label[40];
        snprintf(label, sizeof label, "late at %llu ms", (unsigned long long)frames[i].at_ms);
        want(label, rsx_reserve_frame(&t, frames[i].at_ms * MS, period), frames[i].late);
    }
    want("frames", (long long)t.frames, 13);
    want("late frames", (long long)t.late, 3);
    want("another period starts anew", rsx_reserve_frame(&t, 5100 * MS, period / 2), 0);
}
/* Two finished frames wait, on a screen with 90 Hz at 30 frames a second. */
static void ahead(void) {
    start(90);
    want("the latency of the swap chain", chain.latency, 2);
    u64 t = chain.now_ns;
    want("first frame", offer(30, t), 1);
    want("second frame", offer(30, t + 1 * MS), 1);
    want("refreshes for each frame", s_reserve.interval, 3);
    want("third frame", offer(30, t + 2 * MS), 0);
    want("still full", offer(30, t + 33 * MS), 0);
    want("after the turn of the first frame", offer(30, t + 34 * MS), 1);
    want("full again", offer(30, t + 40 * MS), 0);
    want("no blocking wait", chain.long_waits, 0);
    /* A frame that takes 60 ms: two frames wait, so the screen has one for each turn. */
    want("a slow frame", offer(30, t + 100 * MS), 1);
    want("late frames", (long long)s_reserve.turns.late, 0);
    want("the next one takes too long", offer(30, t + 190 * MS), 1);
    want("one late frame", (long long)s_reserve.turns.late, 1);
    want("the screen is asked once a second", chain.monitor_reads, 1);
    /* A place that was taken stays taken until a frame is in it. */
    screen_until(t + 400 * MS);
    const unsigned waits = chain.waits;
    want("free", rsx_d3d12_frame_place(30), 1);
    want("still free", rsx_d3d12_frame_place(30), 1);
    want("one wait for one place", chain.waits - waits, 1);
    reserve_stop();
    want("the object is closed", chain.closed, 1);
    want("no reserve any more", rsx_d3d12_frame_place(30), -1);
}
/* Every present takes exactly one place, also one that asked for none. */
static void balance(void) {
    start(60);
    u64 t = chain.now_ns;
    for (int i = 0; i < 5; i++) {               /* the boot, or a menu without a limit */
        screen_until(t + (u64)i * 40 * MS);
        interval_of_present = 1;
        reserve_present();
        if (!chain.queued) chain.next_ns = chain.now_ns + 16 * MS;
        chain.queued++;
    }
    screen_until(t + 400 * MS);
    want("all places are free again", chain.places, chain.latency);
    want("frames of the limit alone are counted", (long long)s_reserve.turns.frames, 0);
    interval_of_present = 1;
    reserve_present(); chain.queued++; chain.next_ns = chain.now_ns + 16 * MS;
    reserve_present(); chain.queued++;
    want("no wait before the queue is full", chain.long_waits, 0);
    reserve_present();
    want("a present without a free place waits for one", chain.long_waits, 1);
}
static void other_screens(void) {
    start(144);
    want("144 Hz has no reserve at 30", rsx_d3d12_frame_place(30), -1);
    want("one refresh for each frame", s_reserve.interval, 0);
    want("another limit is asked at once", rsx_d3d12_frame_place(72), 1);
    want("two refreshes", s_reserve.interval, 2);
    chain.hz = 60;                               /* the window moves */
    want("not before a second", s_reserve.interval, 2);
    screen_until(chain.now_ns + 1000 * MS);
    want("60 Hz has none at 72", rsx_d3d12_frame_place(72), -1);
    want("and 60 has", rsx_d3d12_frame_place(60), 1);
    want("one refresh", s_reserve.interval, 1);
    s_d3d.vsync = 0;
    want("nor has a run without vsync", rsx_d3d12_frame_place(60), -1);
    want("its presents have no interval", s_reserve.interval, 0);
    s_d3d.vsync = 1;
    want("no limit, no reserve", rsx_d3d12_frame_place(0), -1);
    chain.no_monitor = 1;
    screen_until(chain.now_ns + 1000 * MS);
    want("an unknown screen has none", rsx_d3d12_frame_place(60), -1);
    chain.no_monitor = 0; chain.hz = 1;
    screen_until(chain.now_ns + 1000 * MS);
    want("nor has the default rate of a driver", rsx_d3d12_frame_place(1), -1);
}
/* The frame clock asks every millisecond, and the title has the next frame `work` later. Returns the frames of
 * the time, all of them with the reserve unless it ended. */
static unsigned play(unsigned fps, unsigned work_ms, unsigned time_ms) {
    const u64 end = chain.now_ns + time_ms * MS;
    u64 at = chain.now_ns;
    unsigned frames = 0;
    while (at < end) {
        const int place = (screen_until(at), rsx_d3d12_frame_place(fps));
        if (place < 0) break;
        if (!place) { at += MS; continue; }
        interval_of_present = s_reserve.interval;
        reserve_present();
        if (s_reserve.other_rate) want("the reserve ends with that frame", s_reserve.interval, 0);
        /* The frame on the screen keeps its turn. After that the next refresh takes this one. */
        if (!chain.queued && chain.next_ns <= chain.now_ns) chain.next_ns = chain.now_ns + (u64)(1e9 / (chain.real_hz > 0 ? chain.real_hz : chain.hz));
        chain.queued++; frames++;
        at += work_ms * MS;
    }
    return frames;
}
/* A screen that runs at another rate than it reports ends the reserve, and the limit holds the frames. */
static void other_rates(void) {
    start(90);
    want("a fast title on a true screen", play(30, 5, 20000) >= 595, 1);
    want("a slow title", play(30, 60, 20000) >= 330, 1);
    want("both keep the reserve", s_reserve.interval, 3);
    want("nothing speaks against the screen", s_reserve.other_rate, 0);
    start(60); chain.real_hz = 90;             /* 45 frames a second instead of 30 */
    want("it ends within 3 s", play(30, 5, 20000) < 135, 1);
    want("the screen was too fast", s_reserve.other_rate, 1);
    want("the limit holds the frames", rsx_d3d12_frame_place(30), -1);
    screen_until(chain.now_ns + 5000 * MS);
    want("also after the next look at the screen", rsx_d3d12_frame_place(30), -1);
    want("a present of the limit has one refresh", s_reserve.interval, 0);
    want("another limit is tried again", rsx_d3d12_frame_place(60), 1);
    start(90); chain.real_hz = 60;             /* 20 frames a second instead of 30 */
    want("it ends within 7 s", play(30, 5, 20000) < 135, 1);
    want("the screen was too slow", s_reserve.other_rate, 1);
    start(120); chain.real_hz = 114;           /* 57 frames a second instead of 60 */
    want("5 % are another rate too", play(60, 5, 20000) < 135, 1);
    want("the screen was a little too slow", s_reserve.other_rate, 1);
    chain.other_monitor = 1; chain.real_hz = 0;
    screen_until(chain.now_ns + 1000 * MS);
    want("another screen with the same number is tried again", rsx_d3d12_frame_place(60), 1);
    want("with its refreshes", s_reserve.interval, 2);
    start(90); chain.real_hz = 60;             /* the title is slower still, so nothing waits: no sign, and no harm */
    want("a slow title sees no other rate", play(30, 90, 20000) >= 220, 1);
    want("its reserve stays", s_reserve.interval, 3);
}
/* The refresh rate of a screen is never the round number that it reports. In ten minutes the difference must not end
 * the reserve, nor hide a late frame. */
static void true_rates(void) {
    static const struct { unsigned hz; double real_hz; unsigned fps, interval; } screens[] = {
        {90, 90.06, 30, 3}, {60, 59.94, 30, 2}, {59, 59.94, 60, 1}, {60, 60.3, 60, 1}, {144, 143.86, 72, 2}};
    for (unsigned i = 0; i < sizeof screens / sizeof *screens; i++) {
        start(screens[i].hz);
        chain.real_hz = screens[i].real_hz;
        want("ten minutes ahead", play(screens[i].fps, 5, 600000) >= 597 * screens[i].fps, 1);
        want("the reserve stays", s_reserve.interval, screens[i].interval);
        const u64 late = s_reserve.turns.late;
        want("no frame was late", late <= 1, 1);
        screen_until(chain.now_ns + 250 * MS);           /* one slow frame, longer than the reserve */
        play(screens[i].fps, 5, 100);
        want("a late frame is seen", s_reserve.turns.late - late >= 1, 1);
    }
    start(90);                                           /* vkd3d-proton: nine frames at one refresh each after every pause */
    for (unsigned i = 0; i < 40; i++) {
        chain.real_hz = 3 * 90.06; play(30, 5, 100);
        chain.real_hz = 90.06; play(30, 5, 200 * i);
        screen_until(chain.now_ns + 1100 * MS);
    }
    want("a quick start is no other rate", s_reserve.interval, 3);
    start(90);                                           /* and without a pause, with true spans between */
    for (unsigned i = 0; i < 40; i++) { chain.real_hz = 3 * 90.06; play(30, 5, 100); chain.real_hz = 90.06; play(30, 5, 2500); }
    want("nor are quick frames now and then", s_reserve.interval, 3);
    start(90);                                           /* a slow frame now and then: the span begins again */
    for (unsigned i = 0; i < 60; i++) { play(30, 5, 900); screen_until(chain.now_ns + 120 * MS); }
    want("stutters are no other rate", s_reserve.interval, 3);
    start(90);                                           /* the machine sleeps while a frame waits */
    for (unsigned i = 0; i < 40; i++) {
        play(30, 5, 700);
        while (rsx_d3d12_frame_place(30) > 0) { interval_of_present = 3; reserve_present(); chain.queued++; }
        chain.now_ns += 900 * MS; chain.next_ns += 900 * MS;
        screen_until(chain.now_ns + 40 * MS);
    }
    want("nor is a sleep", s_reserve.interval, 3);
    start(90); chain.real_hz = 11.4;                     /* a screen that is off can take 262 ms for a frame */
    play(30, 5, 60000);
    want("nor a screen that is off", s_reserve.interval, 3);
    start(60);
    for (unsigned i = 0; i < 20; i++) { play(30, 5, 700); play(60, 5, 700); }
    want("nor another limit", s_reserve.interval, 1);
    rsx_reserve_turns t = {0};
    u64 at = 0;
    for (unsigned i = 0; i < 41; i++) {                  /* the 41st has another limit */
        const u64 period = i < 40 ? 33333333ull : 16666667ull;
        at += period;
        rsx_reserve_frame(&t, at, period);
        want("a true screen", rsx_reserve_wrong_rate(&t, at, 1, 1), 0);
    }
    want("another limit begins another span", t.full, 1);
}
/* A wait that fails must not hold a flip for ever, and a present goes on without a place. */
static void broken(void) {
    start(90);
    want("a place at first", offer(30, chain.now_ns), 1);
    chain.broken = 1;
    want("the limit holds the flip", rsx_d3d12_frame_place(30), -1);
    want("one refresh for each frame", s_reserve.interval, 0);
    const unsigned waits = chain.waits;
    screen_until(chain.now_ns + 2000 * MS);
    want("it stays so with another limit", rsx_d3d12_frame_place(45), -1);
    reserve_present();
    want("no more waits", chain.waits, waits);
    start(90);
    want("a place", offer(30, chain.now_ns), 1);
    chain.broken = 1;
    reserve_present();
    want("a present sees it too", s_reserve.lost, 1);
    want("and the limit holds the next one", rsx_d3d12_frame_place(30), -1);
}
static void stuck(void) {
    start(90);
    want("a place", offer(30, chain.now_ns), 1);
    want("a second one", offer(30, chain.now_ns), 1);
    chain.stuck = 1;
    reserve_present();
    reserve_present();
    want("each present waits a second at most", chain.long_waits, 2);
    want("the reserve stays", s_reserve.lost, 0);
    chain.stuck = 0;
    screen_until(chain.now_ns + 100 * MS);
    want("the screen goes on", rsx_d3d12_frame_place(30), 1);
}
static void scaled(void) {
    slower_gpu = 1;
    start(90);
    want("frames", s_reserve.frames, 0);
    want("no place", rsx_d3d12_frame_place(30), -1);
    want("no wait", chain.waits, 0);
}
static void off(void) {
    start(60);
    want("frames", s_reserve.frames, 0);
    want("no place", rsx_d3d12_frame_place(30), -1);
    reserve_present();
    want("no wait", chain.waits, 0);
    want("no latency", chain.latency, 0);
    want("the screen is not asked", chain.monitor_reads, 0);
    reserve_stop();
    want("nothing to close", chain.closed, 0);
}
static void refused(void) {
    memset(&chain, 0, sizeof chain);
    memset(&s_reserve, 0, sizeof s_reserve);
    chain.hz = 60; chain.refused = 1;
    s_d3d.swap_chain = &swap_chain; s_d3d.vsync = 1;
    s_reserve.frames = reserve_wanted();
    reserve_start();
    want("a swap chain without the object", rsx_d3d12_frame_place(30), -1);
    reserve_present();
    want("no wait", chain.waits, 0);
}

int main(int argc, char** argv) {
    static const struct { const char* name; void (*run)(void); } states[] = {
        {"rules", rules}, {"turns", turns}, {"ahead", ahead}, {"balance", balance}, {"other_screens", other_screens}, {"other_rates", other_rates}, {"true_rates", true_rates},
        {"broken", broken}, {"stuck", stuck}, {"scaled", scaled}, {"off", off}, {"zero", off}, {"rejected", off}, {"refused", refused}};
    for (unsigned i = 0; argc == 2 && i < sizeof states / sizeof *states; i++)
        if (!strcmp(argv[1], states[i].name)) {
            state = states[i].name;
            states[i].run();
            if (!bad) printf("ok\n");
            return bad ? 1 : 0;
        }
    return 2;
}
