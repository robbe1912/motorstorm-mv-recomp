#include "ppu_recomp.h"
#include <algorithm>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <exception>
#include <map>
#include <string>

void motorstorm_countdown_time(ppu_context *);
void motorstorm_frame_time(ppu_context *);

// Sparse guest memory: one byte per address. A byte that was never written is 0.
static std::map<std::uint64_t, std::uint8_t> memory;
// Writes of the native under test. Stores of the fake guest code are not counted.
static unsigned writes, flowCalls, appCalls;
// Frame time of the fake guest timer and the state that its handler selects.
static std::uint32_t frameUs, nextState;
// Timer total after the call that selects state 13: the start of the countdown.
static std::uint64_t guestStartUs;
// Clock of the fixture build of the native (MOTORSTORM_FRAME_TIME_FIXTURE).
static std::chrono::steady_clock::time_point fakeTime =
    std::chrono::steady_clock::time_point{} + std::chrono::seconds(5);
// The main timer T1: g_pGlobalVars through its TOC slot, GlobalVars on the
// stack of main, and the total and the step of the Timer.
static const std::uint64_t globalVarsPointerSlot = 0xE829CC;
static const std::uint64_t globalVarsPointer = 0x10138E40;
static const std::uint64_t globalVars = 0x0FEFFC28;
static const std::uint64_t mainTimerTotal = globalVars + 0x50 + 0x08;
static const std::uint64_t mainTimerStep = globalVars + 0x50 + 0x10;
static bool stepMainTimer; // The fake ApplicationProcessing steps T1 like 0x112DC.

template <unsigned Size> static std::uint64_t load(std::uint64_t address) {
    std::uint64_t value = 0;
    for (unsigned i = 0; i < Size; ++i)
        value |= std::uint64_t(memory[address + i]) << (8 * i);
    return value;
}
template <unsigned Size> static void store(std::uint64_t address, std::uint64_t value) {
    for (unsigned i = 0; i < Size; ++i)
        memory[address + i] = static_cast<std::uint8_t>(value >> (8 * i));
}

std::uint32_t vm_read32(std::uint64_t address) { return static_cast<std::uint32_t>(load<4>(address)); }
std::uint64_t vm_read64(std::uint64_t address) { return load<8>(address); }
void vm_write32(std::uint64_t address, std::uint32_t value) {
    ++writes;
    store<4>(address, value);
}

// Guest addresses of the debug ELF.
static const std::uint64_t object = 0x20000000; // fake GAMEFLOWMANAGER
static const std::uint64_t state = object + 0x68;
static const std::uint64_t timerTotal = object + 0x38;
static const std::uint64_t counter = object + 0x70;
static const std::uint64_t start = object + 0x8C;
static const std::uint64_t secsWord = 0x10064124;
static const std::uint64_t ticksWord = 0x1013A634;
static const std::uint64_t frameWords[] = {0xE8A248, 0xE8D144, 0xE8D13C, 0xE88010, 0xE88348};

// Failures go to stdout: the t1-log modes hold the stderr of the native in a file.
static void check(bool condition, const char *message) {
    if (!condition) {
        std::fprintf(stdout, "FAIL %s\n", message);
        std::exit(1);
    }
}

// The lifted func_00390BD4 after its binding: the state handler, then the loop
// tail that steps the timer and adds 1 to the frame counter.
void game_original_game_flow_update(ppu_context *) {
    ++flowCalls;
    const bool loading = load<4>(state) == 12;
    if (loading) {
        store<4>(start, load<4>(counter)); // 0x391DD4
        store<4>(ticksWord, 3 * 60);       // 0x391E00: secs * (60 / 1)
        store<4>(state, 13);               // 0x391E24
    }
    if (nextState)
        store<4>(state, nextState);
    store<8>(timerTotal, load<8>(timerTotal) + frameUs); // Timer::Step
    store<4>(counter, load<4>(counter) + 1);             // 0x390D80
    if (loading)
        guestStartUs = load<8>(timerTotal);
}
void game_original_application_processing(ppu_context *) {
    ++appCalls;
    if (stepMainTimer) { // Timer::Step 0x673704: the step of the call, then total += step.
        store<8>(mainTimerStep, 16667);
        store<8>(mainTimerTotal, load<8>(mainTimerTotal) + load<8>(mainTimerStep));
    }
}
std::chrono::steady_clock::time_point motorstorm_frame_time_fixture_now() { return fakeTime; }

static void callFlow() {
    ppu_context context{};
    context.gpr[3] = object;
    motorstorm_countdown_time(&context);
}
static void callApplication() {
    ppu_context context{};
    motorstorm_frame_time(&context);
}
// Difference that the guest readers compute: counter - start value.
static std::uint32_t difference() {
    return static_cast<std::uint32_t>(load<4>(counter) - load<4>(start));
}
// Countdown digit of GAMEFLOWMANAGER::Render (0x38FC94): (ticks - difference) / 60 + 1.
static std::uint32_t digit() {
    return static_cast<std::uint32_t>((load<4>(ticksWord) - difference()) / 60 + 1);
}
static void resetCountdown(std::uint32_t frameTime) {
    frameUs = frameTime;
    nextState = 0;
    store<4>(state, 12);
    store<8>(timerTotal, 0);
    store<4>(counter, 0);
    store<4>(secsWord, 3);
    store<4>(ticksWord, 0);
}
// Busy wait on the same clock that the native reads, without a thread library.
static void waitMilliseconds(double milliseconds) {
    const auto end = std::chrono::steady_clock::now() +
                     std::chrono::duration_cast<std::chrono::steady_clock::duration>(
                         std::chrono::duration<double, std::milli>(milliseconds));
    while (std::chrono::steady_clock::now() < end) {
    }
}

struct Rate {
    const char *name;
    std::uint32_t frameUs;
    unsigned framesToThree; // Calls after the start call at 3.000 s of measured time.
    unsigned before;        // Difference one call earlier.
    unsigned atThree;       // Difference after framesToThree calls.
};

// The difference is 1 on the start frame and rises with the measured time:
// 1 + microseconds * 180 / 3000000, with integer division.
static const Rate rates[] = {
    {"30 FPS", 33333u, 90u, 178u, 180u},
    {"40 FPS", 25000u, 120u, 179u, 181u},
    {"60 FPS", 16667u, 180u, 180u, 181u},
};

static void checkRate(bool condition, const Rate &rate, const char *what) {
    if (!condition) {
        std::fprintf(stdout, "FAIL %s: %s\n", rate.name, what);
        std::exit(1);
    }
}

static void checkCountdown() {
    for (const auto &rate : rates) {
        resetCountdown(rate.frameUs);
        callFlow();
        checkRate(difference() == 1, rate, "the difference is 1 on the first frame");
        checkRate(digit() == 3, rate, "the first frame shows digit 3, not 4");
        const double frame = rate.frameUs / 1e6;
        double firstOf[4] = {0, 0, 0, 0}; // Measured time of the first frame of a digit.
        double complete = 0;              // Measured time when the difference reaches the ticks.
        unsigned lastDigit = 3;
        for (unsigned n = 1; n <= rate.framesToThree; ++n) {
            callFlow();
            const double seconds = static_cast<double>(load<8>(timerTotal) - guestStartUs) / 1e6;
            if (difference() < 180 && lastDigit != digit())
                firstOf[digit()] = seconds;
            lastDigit = digit();
            if (complete == 0 && difference() >= 180)
                complete = seconds;
            if (n == rate.framesToThree - 1)
                checkRate(difference() == rate.before, rate, "difference one frame before 3.00 s");
            if (n == rate.framesToThree)
                checkRate(difference() == rate.atThree, rate, "difference at 3.00 s");
        }
        checkRate(complete > 3.0 - frame && complete <= 3.0 + frame, rate,
                  "the countdown is complete at 3.00 s");
        checkRate(firstOf[2] > 1.0 - frame && firstOf[2] <= 1.0 + frame, rate,
                  "digit 2 starts at 1.00 s");
        checkRate(firstOf[1] > 2.0 - frame && firstOf[1] <= 2.0 + frame, rate,
                  "digit 1 starts at 2.00 s");
        std::printf("countdown %s: complete after %u calls\n", rate.name, rate.framesToThree);
    }
}

static void checkTransitions() {
    // State 13 from the first call: there is no 12 -> 13 change, so nothing is written.
    resetCountdown(33333);
    store<4>(state, 13);
    for (unsigned n = 0; n < 100; ++n)
        callFlow();
    check(writes == 0 && flowCalls == 100, "a run without the start writes nothing");
    // 12 -> 13 starts the countdown.
    resetCountdown(33333);
    callFlow();
    check(writes == 1 && difference() == 1, "state 12 to 13 starts the countdown");
    // A state other than 13 ends it. Later calls in state 13 write nothing.
    store<4>(state, 14);
    callFlow();
    check(writes == 1, "a state other than 13 ends the countdown without a write");
    store<4>(state, 13);
    for (unsigned n = 0; n < 100; ++n)
        callFlow();
    check(writes == 1, "an ended countdown stays ended");
    // The next 12 -> 13 change starts it again.
    store<4>(state, 12);
    callFlow();
    check(writes == 2 && difference() == 1, "a second 12 to 13 change starts the countdown");
}

static float decode(std::uint64_t word) {
    const auto bits = load<4>(word);
    float seconds = 0;
    std::memcpy(&seconds, &bits, sizeof(seconds));
    return seconds;
}

static void checkFrameTime() {
    const auto first = std::chrono::steady_clock::now();
    callApplication();
    check(appCalls == 1 && writes == 0, "the first call of a thread stores nothing");
    waitMilliseconds(50.0);
    const auto beforeSecond = std::chrono::steady_clock::now();
    callApplication();
    const auto last = std::chrono::steady_clock::now();
    check(appCalls == 2 && writes == 5, "one store for each of the five 1/60 s words");
    for (const auto word : frameWords)
        check(load<4>(word) == load<4>(frameWords[0]), "the five words hold one value");
    // The stored interval lies inside the measured time of the two calls and
    // holds the full wait.
    const float seconds = decode(frameWords[0]);
    const double outer = std::chrono::duration<double>(last - first).count();
    check(seconds >= 0.049f && static_cast<double>(seconds) <= outer + 1e-6,
          "the words decode to the frame time of the host");
    // The next call holds the interval since the last call, not since the first.
    callApplication();
    const auto end = std::chrono::steady_clock::now();
    const float third = decode(frameWords[0]);
    check(writes == 10, "each call stores the five words again");
    // A stall of 49 ms or more between the two calls makes the new interval
    // long too. The measured time of both calls shows such a stall.
    const double span = std::chrono::duration<double>(end - beforeSecond).count();
    check(span >= 0.099 || third < seconds, "a call without a wait stores a short interval");
}

// The native prints the T1 line to stderr. The capture file holds that stderr.
static std::string captureText(const char *path) {
    std::string text;
    if (std::FILE *file = std::fopen(path, "rb")) {
        char buffer[256];
        while (const auto size = std::fread(buffer, 1, sizeof(buffer), file))
            text.append(buffer, size);
        std::fclose(file);
    }
    // Windows writes each new line as two bytes.
    text.erase(std::remove(text.begin(), text.end(), '\r'), text.end());
    return text;
}

// MS_FRAME_TIME_LOG=1 with the fake clock: one call for each 16667 us. The first
// line comes after the first full second, the second one second later.
static void checkT1Log(bool words, bool logged, const char *capture) {
    store<4>(globalVarsPointerSlot, globalVarsPointer);
    store<4>(globalVarsPointer, globalVars);
    stepMainTimer = true;
    const auto call = [] {
        fakeTime += std::chrono::microseconds(16667);
        callApplication();
        std::fflush(stderr);
    };
    if (!std::freopen(capture, "w", stderr))
        std::exit(3);
    // 60 wall steps of 16667 us and 61 calls with one T1 step each.
    const std::string line = "[dt5] t1 wall_us=" + std::to_string(60 * 16667) + " t1_us=" +
                             std::to_string(61 * 16667) + " frames=61\n";
    for (unsigned n = 1; n <= 60; ++n)
        call();
    check(captureText(capture).empty(), "no line before the first full second");
    call();
    if (logged)
        check(captureText(capture) == line, "the first line: 61 calls and 61 x 16667 us");
    for (unsigned n = 62; n <= 122; ++n)
        call();
    if (logged)
        check(captureText(capture) == line + line, "the second line counts its second only");
    else
        check(captureText(capture).empty(), "MS_FRAME_TIME_LOG absent: no line");
    check(appCalls == 122, "each call reaches the original");
    if (words) {
        // The log adds no write and does not change the time of the words.
        check(writes == 121 * 5, "the log adds no write");
        const float step = std::chrono::duration<float>(std::chrono::microseconds(16667)).count();
        std::uint32_t bits = 0;
        std::memcpy(&bits, &step, sizeof(bits));
        check(load<4>(frameWords[0]) == bits, "the log does not change the time of the words");
    } else {
        check(writes == 0, "MS_FRAME_TIME=0: the wrapper logs and writes no word");
    }
}

static void checkOriginal() {
    resetCountdown(33333);
    callFlow();
    callFlow();
    check(writes == 0 && flowCalls == 2, "MS_FRAME_TIME=0: the countdown wrapper writes nothing");
    check(difference() == 2, "MS_FRAME_TIME=0: the guest start value stays");
    callApplication();
    waitMilliseconds(5.0);
    callApplication();
    check(writes == 0 && appCalls == 2, "MS_FRAME_TIME=0: the frame-time wrapper writes nothing");
}

static int runFixture(int argc, char **argv) {
    const bool t1 = !std::strcmp(argv[1], "t1-log") || !std::strcmp(argv[1], "t1-log-original") ||
                    !std::strcmp(argv[1], "t1-no-log");
    check(argc == (t1 ? 3 : 2), "fixture arguments");
    if (!std::strcmp(argv[1], "countdown"))
        checkCountdown();
    else if (!std::strcmp(argv[1], "transitions"))
        checkTransitions();
    else if (!std::strcmp(argv[1], "frame-time"))
        checkFrameTime();
    else if (!std::strcmp(argv[1], "original"))
        checkOriginal();
    else if (!std::strcmp(argv[1], "t1-log"))
        checkT1Log(true, true, argv[2]);
    else if (!std::strcmp(argv[1], "t1-log-original"))
        checkT1Log(false, true, argv[2]);
    else if (!std::strcmp(argv[1], "t1-no-log"))
        checkT1Log(true, false, argv[2]);
    else
        check(false, "fixture mode");
    std::puts("PASS native frame time");
    return 0;
}

int main(int argc, char **argv) {
    try {
        return runFixture(argc, argv);
    } catch (const std::exception &error) {
        std::fprintf(stdout, "%s\n", error.what());
        return 2;
    }
}
