/* Fixture of MS_MAIN_SPLIT (main_split.h, the header of this folder).
 *
 * The hooks of the host code carry the marks of the patch. A fake clock and a
 * fake thread id stand in for the system. The lines of the module go to a
 * string. The script of each mode runs five frames.
 *
 * Usage: main_split_fixture <expected file>
 * The exit code is 0 when the C translation unit holds the same state object
 * as this file and every captured line equals the expected file. */
#define MOTORSTORM_MAIN_SPLIT_FIXTURE
#include "main_split.h"

#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <functional>
#include <string>

static std::uint64_t now_us = 0, cpu_us = 0;
static unsigned long thread_id = 1;
static std::string out;
static int problems = 0;

extern "C" std::uint64_t main_split_fixture_now_us(void) { return now_us; }
extern "C" std::uint64_t main_split_fixture_cpu_us(void) { return cpu_us; }
extern "C" unsigned long main_split_fixture_thread(void) { return thread_id; }
extern "C" void main_split_emit(const char* line) {
    out += line;
    out += '\n';
}

// The C translation unit (main_split_fixture_flip.c): the flip wait and its
// state object.
extern "C" void fixture_flip(void);
extern "C" std::uintptr_t fixture_state_address(void);

using Body = std::function<void()>;

static void at(std::uint64_t now, std::uint64_t cpu) {
    now_us = now;
    cpu_us = cpu;
}

// The wait between the two marks of the C file: the clock moves here.
static Body flip_body = nullptr;
extern "C" void fixture_flip_wait(void) {
    if (flip_body) flip_body();
}

// The hooks of the host code with the marks of mainsplit_callsite.patch. The
// clock at the call is the time of the enter; the clock at the end of the body
// is the time of the leave.
static std::uint32_t havok_lr = 0x004EBE68u;  // the race site of MotorStorm::Update

// frame_time.cpp: motorstorm_frame_time.
static void hook_frame(Body body) {
    const MainSplitScope main_split_section(MS_SPLIT_FRAME);
    if (body) body();
}

// vehicle_step_log.cpp: motorstorm_observe_havok_update.
static void hook_havok(Body body) {
    // The logic update starts at the race site. It ends at the render record or
    // at the end of the frame: the section has no scope of its own here.
    if (static_cast<std::uint32_t>(havok_lr) == 0x004EBE68u) main_split_enter(MS_SPLIT_LOGIC);
    const MainSplitScope main_split_section(MS_SPLIT_HAVOK);
    if (body) body();
}

// vehicle_step_log.cpp: motorstorm_observe_havok_system_update.
static void hook_step(Body body) {
    const MainSplitScope main_split_section(MS_SPLIT_STEP);
    if (body) body();
}

// pose_interpolation.cpp: motorstorm_pose_render.
static void hook_render(Body body) {
    const MainSplitScope main_split_section(MS_SPLIT_RENDER);
    if (body) body();
}

static void check(bool ok, const char* what) {
    if (!ok) {
        std::fprintf(stdout, "FAIL %s\n", what);
        ++problems;
    }
}

// Frame 1: one tick, the logic ends at the render, the flip wait is in the C file.
static void frame1() {
    havok_lr = 0x004EBE68u;
    flip_body = [] { at(14010, 9851); };
    at(0, 0);
    hook_frame([] {
        at(200, 100);
        hook_havok([] {
            at(300, 150);
            hook_step([] { at(1300, 400); });
            at(1500, 500);
        });
        at(1900, 800);
        hook_render([] { at(10900, 9800); });
        at(11000, 9850);
        fixture_flip();
        at(14100, 9900);
    });
}

// Frame 2: two ticks, a mark of another thread, no flip. The line of the second.
static void frame2() {
    constexpr std::uint64_t t = 1020000, c = 60000;
    at(t, c);
    hook_frame([] {
        at(t + 200, c + 100);
        hook_havok([] {
            at(t + 300, c + 150);
            hook_step([] { at(t + 500, c + 250); });
            at(t + 600, c + 300);
            hook_step([] { at(t + 800, c + 400); });
            at(t + 1100, c + 450);
        });
        // A mark of another thread: nothing happens.
        thread_id = 2;
        at(t + 1200, c + 500);
        hook_render(nullptr);
        thread_id = 1;
        at(t + 1300, c + 550);
        hook_render([] { at(t + 2300, c + 1550); });
        at(t + 2400, c + 1650);
    });
}

// Frame 3: a flip wait outside a frame, Havok from VehicleViewer::Update (no
// logic section), a mark of another thread.
static void frame3() {
    havok_lr = 0x004ED72Cu;
    constexpr std::uint64_t t = 1030000, c = 70000;
    flip_body = [] { at(t + 300, c + 1); };
    at(t, c);
    fixture_flip();
    at(t + 1000, c + 100);
    hook_frame([] {
        at(t + 1100, c + 150);
        hook_havok([] {
            at(t + 1150, c + 160);
            hook_step([] { at(t + 1350, c + 260); });
            at(t + 1400, c + 300);
        });
        thread_id = 2;
        at(t + 1500, c + 320);
        hook_render(nullptr);
        thread_id = 1;
        at(t + 1600, c + 350);
        hook_render([] { at(t + 2600, c + 1350); });
        at(t + 2700, c + 1400);
    });
}

// Frame 4: sections that stay open (the calls of the module itself). The next
// frame closes them. A leave with nothing open does nothing.
static void frame4() {
    at(1049000, 80000);
    main_split_enter(MS_SPLIT_FRAME);
    at(1049100, 80050);
    main_split_enter(MS_SPLIT_LOGIC);
    at(1049200, 80060);
    main_split_enter(MS_SPLIT_HAVOK);
    at(1050000, 80500);
    hook_frame([] { at(1050200, 80600); });
    at(1051000, 80700);
    main_split_leave();
}

// Frame 5: a short frame a second later: the line of the second prints.
static void frame5() {
    at(2100000, 200000);
    hook_frame([] { at(2100300, 200100); });
}

// One second after the last line: a flip wait outside a frame prints no line.
static void flip_outside_a_frame() {
    flip_body = [] { at(3101300, 300201); };
    at(3101000, 300200);
    fixture_flip();
}

int main(int argc, char** argv) {
    if (argc != 2) {
        std::fprintf(stdout, "FAIL usage: main_split_fixture <expected file>\n");
        return 2;
    }
    // One state object for the C file and this file.
    check(fixture_state_address() == reinterpret_cast<std::uintptr_t>(&g_main_split),
          "the C file holds another state object");

    frame1();
    frame2();
    frame3();
    frame4();
    frame5();
    flip_outside_a_frame();

    std::string expected;
    if (FILE* file = std::fopen(argv[1], "rb")) {
        char buffer[4096];
        size_t n;
        while ((n = std::fread(buffer, 1, sizeof buffer, file)) > 0) expected.append(buffer, n);
        std::fclose(file);
    } else {
        check(false, "the expected file is not there");
    }
    std::fputs(out.c_str(), stdout);
    if (out != expected) {
        std::fprintf(stdout, "FAIL the lines differ from the expected file\n--- expected\n%s--- end\n",
                     expected.c_str());
        ++problems;
    }
    std::fprintf(stdout, "%s\n", problems ? "FAIL" : "PASS");
    return problems ? 1 : 0;
}
