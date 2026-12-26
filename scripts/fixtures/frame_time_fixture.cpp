#include "ppu_recomp.h"
#include "chosen_step.h"
#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <exception>
#include <map>
#include <set>
#include <string>

void motorstorm_countdown_time(ppu_context *);
void motorstorm_frame_time(ppu_context *);

// The plan of the frame for the whole-tick mode (MS_FRAME_TICKS=1).
#include "physics_clock.h"
#include "ps3emu/plan_clock.h"   // the clock of PAD_SCRIPT_CLOCK=plan
#include <vector>

// Sparse guest memory: one byte per address. A byte that was never written is 0.
static std::map<std::uint64_t, std::uint8_t> memory;
// Writes and reads of the native under test. Stores and loads of the fake
// guest code are not counted.
static unsigned writes, reads, flowCalls, appCalls;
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
// The TimeMode of T1: GlobalVars + 0x68 holds its address. The TimeMode is
// 0x28 bytes: +0x00 the fixed step in microseconds (TimeMode::updateValues
// 0x672CC8), +0x10 the refresh rate, +0x14 the float time rate, +0x18 the
// fixed step count, +0x1C the 32 bit step mode (TimeMode::TimeMode 0x673134).
static const std::uint64_t mainTimerMode = globalVars + 0x50 + 0x18;
static const std::uint64_t mainTimerPaused = globalVars + 0x50 + 0x1C;
// TimeMode A is GlobalVars + 0x00, as in death_cam_fixture.cpp. g_pGlobalVars
// is the address of the mode, so the full-rate switch of the native reaches
// the mode of T1.
static const std::uint64_t mode = globalVars;
static const std::uint64_t modeStep = mode + 0x00;
static const std::uint64_t modeStepCount = mode + 0x18;
static const std::uint64_t modeStepMode = mode + 0x1C;
// The measured frame time: the step of the fake Timer::Step in a step mode that
// is not 0. 0 is a paused timer.
static std::uint64_t t1StepUs = 16667;
// Whole ticks: the plan that the fake HavokUpdate takes inside the frame
// function, one entry per frame: ticks, their time in microseconds, and the
// time that the cap dropped.
static bool takePlanInCall = false;
static std::vector<unsigned> planTicks;
static std::vector<std::int64_t> planUs, planDropped;
// Addresses of the stores of the native under test.
static std::set<std::uint64_t> written;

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

std::uint32_t vm_read32(std::uint64_t address) { ++reads; return static_cast<std::uint32_t>(load<4>(address)); }
std::uint8_t vm_read8(std::uint64_t address) { ++reads; return static_cast<std::uint8_t>(load<1>(address)); }
std::uint64_t vm_read64(std::uint64_t address) { ++reads; return load<8>(address); }
void vm_write8(std::uint64_t address, std::uint8_t value) {
    ++writes;
    written.insert(address);
    store<1>(address, value);
}
void vm_write32(std::uint64_t address, std::uint32_t value) {
    ++writes;
    written.insert(address);
    store<4>(address, value);
}
void vm_write64(std::uint64_t address, std::uint64_t value) {
    ++writes;
    written.insert(address);
    store<8>(address, value);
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
// The three 1/30 s words of the ELF. The wrapper writes the time of T1 in
// seconds. The third word is the accelerator ramp of ApplyInputs (0x651ABC).
static const std::uint64_t secondWords[] = {0xE87558, 0xE8F2B8, 0xE8E314};
static const std::uint64_t substepCapWord = 0xE915B0;
static const std::uint32_t substepCapUncapBits = 0x7F800000u; // +inf

// The TimeMode of the fake GAMEFLOWMANAGER (+0x08) and its timer as Timer::Step
// 0x673704 leaves it: the step at Timer +0x10 and the paused byte at +0x1C.
static const std::uint64_t flowMode = object + 0x08;
static const std::uint64_t flowTimerStep = object + 0x40;
static const std::uint64_t flowTimerPaused = object + 0x4C;
// Not 0: the fake guest ends the countdown (state 14) in the call in which the
// reader 0x392EB4 finds counter - start at this value. The game compares the
// difference with GameFlow_CountDown321Ticks.
static std::uint32_t endAtDifference = 0;

// The eight words that the frame-time wrapper stores.
static std::set<std::uint64_t> timeWords() {
    std::set<std::uint64_t> words(std::begin(frameWords), std::end(frameWords));
    words.insert(std::begin(secondWords), std::end(secondWords));
    return words;
}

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
    // The reader 0x392EB4 reads the start value of the call before.
    if (endAtDifference && !loading && load<4>(state) == 13 &&
        static_cast<std::int32_t>(load<4>(counter) - load<4>(start)) >=
            static_cast<std::int32_t>(endAtDifference))
        store<4>(state, 14);
    if (loading) {
        store<4>(start, load<4>(counter)); // 0x391DD4
        store<4>(ticksWord, 3 * 60);       // 0x391E00: secs * (60 / 1)
        store<4>(state, 13);               // 0x391E24
    }
    if (nextState)
        store<4>(state, nextState);
    // Timer::Step 0x673704: a paused timer steps 0.
    const std::uint64_t step = load<1>(flowTimerPaused) ? 0 : frameUs;
    store<8>(flowTimerStep, step);
    store<8>(timerTotal, load<8>(timerTotal) + step);
    store<4>(counter, load<4>(counter) + 1); // 0x390D80
    if (loading)
        guestStartUs = load<8>(timerTotal);
}
static std::int64_t appWorkUs = 0;
// Timer::Step on T1 (0x673768): step mode 0 gives the fixed step of the
// mode, another value gives the measured time. A paused timer steps 0.
static std::uint64_t guestStep() {
    const std::uint64_t currentMode = load<4>(mainTimerMode);
    return load<1>(mainTimerPaused) ? 0
         : (load<4>(currentMode + 0x1C) ? t1StepUs : load<8>(currentMode));
}
// The next call ends the pause, as GameUnPause does inside the frame.
static bool unpauseInCall = false;
void game_original_application_processing(ppu_context *) {
    ++appCalls;
    if (unpauseInCall)
        store<1>(mainTimerPaused, 0);
    unpauseInCall = false;
    if (appWorkUs > 0)
        fakeTime += std::chrono::microseconds(appWorkUs);
    // ApplicationProcessing 0x11274 to 0x112DC: g_pGlobalVars through its TOC
    // slot, a null test, then Timer::Step on T1. Timer::Step reads the step
    // mode at 0x673768: 0 gives the fixed step of the mode, another value
    // gives the measured time.
    const std::uint64_t vars = load<4>(globalVarsPointer);
    const std::uint64_t currentMode = vars ? load<4>(mainTimerMode) : 0;
    // A step that the wrapper chose is known in the frame (chosen_step.cpp).
    static const char *wrapped = std::getenv("MS_FRAME_TIME");
    if (wrapped && !std::strcmp(wrapped, "0")) {
        check(!chosen_step::current().mode, "no wrapper, no chosen step");
    } else if (load<1>(mainTimerPaused)) {
        // T1 stands: the grid path chooses no step in a pause.
    } else if (currentMode && load<4>(currentMode + 0x1C) == 0) {
        const auto &chosen = chosen_step::current();
        const auto rateBits = static_cast<std::uint32_t>(load<4>(currentMode + 0x14));
        float rate = 0.0f;
        std::memcpy(&rate, &rateBits, sizeof(rate));
        check(chosen.mode == currentMode && static_cast<std::int64_t>(rate * static_cast<float>(chosen.us)) ==
                                                static_cast<std::int64_t>(load<8>(currentMode)),
              "the frame holds its chosen step");
    } else {
        check(!chosen_step::current().mode, "a frame with the measured step has no chosen step");
    }
    if (stepMainTimer && currentMode) {
        const std::uint64_t step = guestStep();
        store<8>(mainTimerStep, step);
        store<8>(mainTimerTotal, load<8>(mainTimerTotal) + step);
    }
    // The Havok hook takes the plan of the frame before inside the frame
    // function (issue 333, the lost ticks). The plan of this frame stays in
    // the clock for the next frame. The vectors hold the plan of the frame.
    if (takePlanInCall) {
        physics_clock::takePrevious();
        const auto plan = physics_clock::clock().plan;
        planTicks.push_back(plan.ticks);
        planUs.push_back(plan.frameUs);
        planDropped.push_back(plan.droppedUs);
    }
}
std::chrono::steady_clock::time_point motorstorm_frame_time_fixture_now() { return fakeTime; }

// The wait of the frame pacing: the clock moves on, the fixture counts the time.
static std::int64_t paceWaitUs = 0;
static int paceWaits = 0;
void motorstorm_frame_time_fixture_wait(std::int64_t us) {
    fakeTime += std::chrono::microseconds(us);
    paceWaitUs += us;
    ++paceWaits;
}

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
// The pointers of the frame function and the TimeMode of T1: refresh 60, time
// rate 1, fixed step count 1 and step mode 1, the words of a tree with the DT4
// table.
static void resetFrame(std::uint32_t baselineUs) {
    store<4>(globalVarsPointerSlot, globalVarsPointer);
    store<4>(globalVarsPointer, globalVars);
    store<4>(mainTimerMode, mode);
    store<8>(modeStep, baselineUs);
    store<4>(mode + 0x10, 60);
    store<4>(mode + 0x14, 0x3F800000);
    store<4>(modeStepCount, 1);
    store<4>(modeStepMode, 1);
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

// The 1/30 s word for a step of T1 in microseconds: the form of the native,
// microseconds to seconds in double with one rounding to float, stopped at
// the clamp of HavokUpdate.
static float secondsWord(std::uint64_t us) {
    return std::min(static_cast<float>(static_cast<double>(us) * 1e-6), 0.050847456f);
}

// The 1/30 s words hold one value.
static bool oneSecondWord() {
    for (const auto word : secondWords)
        if (load<4>(word) != load<4>(secondWords[0]))
            return false;
    return true;
}

static void checkFrameTime() {
    resetFrame(16666); // One fixed step at 60 Hz.
    const auto first = std::chrono::steady_clock::now();
    callApplication();
    check(appCalls == 1 && writes == 0, "the first call of a thread stores nothing");
    waitMilliseconds(50.0);
    const auto beforeSecond = std::chrono::steady_clock::now();
    callApplication();
    const auto last = std::chrono::steady_clock::now();
    check(appCalls == 2 && writes == 8,
          "one store for each of the five 1/60 s words and of the three 1/30 s words");
    for (const auto word : frameWords)
        check(load<4>(word) == load<4>(frameWords[0]), "the five words hold one value");
    // The word is the frame time of the host times frame / baseline. At this
    // baseline the factor is 1.00006 for a frame of 50 ms. The stored value
    // lies inside the measured time of the two calls with that factor.
    const float seconds = decode(frameWords[0]);
    const double outer = std::chrono::duration<double>(last - first).count();
    check(seconds >= 0.049f && static_cast<double>(seconds) <= outer * 1.0001,
          "the words decode to the frame time of the host");
    // The three 1/30 s words hold the frame of the host in seconds at the rate 1.0.
    const float frameSeconds = decode(secondWords[0]);
    check(oneSecondWord() && frameSeconds >= 0.049f &&
              static_cast<double>(frameSeconds) <= outer * 1.0001,
          "the 1/30 s words decode to the frame time of the host");
    // The next call holds the interval since the last call, not since the first.
    callApplication();
    const auto end = std::chrono::steady_clock::now();
    const float third = decode(frameWords[0]);
    check(writes == 16, "each call stores the eight words again");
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
    // The identifier of the host thread changes with each run: the text holds N for it.
    for (std::size_t at = text.find(" tid="); at != std::string::npos;
         at = text.find(" tid=", at + 5)) {
        const std::size_t end = text.find_first_not_of("0123456789", at + 5);
        check(end > at + 5, "the line holds a number after tid=");
        text.replace(at + 5, end - at - 5, "N");
    }
    return text;
}

// MS_FRAME_TIME_LOG=1 with the fake clock: one call for each 16667 us. The first
// line comes after the first full second, the second one second later.
static void checkT1Log(bool words, bool logged, const char *capture) {
    resetFrame(16667);
    stepMainTimer = true;
    const auto call = [] {
        fakeTime += std::chrono::microseconds(16667);
        callApplication();
        std::fflush(stderr);
    };
    if (!std::freopen(capture, "w", stderr))
        std::exit(3);
    // The first call sets the start time. Each later call completes one interval.
    const char *fixedEnv = std::getenv("MS_FIXED_STEP");
    const bool fixedOn = words && fixedEnv && std::strcmp(fixedEnv, "1") == 0;
    const std::string line = "[dt5] t1 wall_us=" + std::to_string(60 * 16667) + " t1_us=" +
                             std::to_string(60 * 16667) + " frames=60 steps=" +
                             std::to_string(fixedOn ? 60 : 0) + " dropped_us=0 pace_us=0 substep_k=- tid=N\n";
    for (unsigned n = 1; n <= 60; ++n)
        call();
    check(captureText(capture).empty(), "no line before the first full second");
    call();
    if (logged)
        check(captureText(capture) == line, "the first line covers exactly 60 T1 steps");
    for (unsigned n = 62; n <= 121; ++n)
        call();
    if (logged)
        check(captureText(capture) == line + line, "the second line counts its second only");
    else
        check(captureText(capture).empty(), "MS_FRAME_TIME_LOG absent: no line");
    check(appCalls == 121, "each call reaches the original");
    if (words) {
        // The log adds no write and does not change the time of the words.
        check(fixedOn || writes == 120 * 8, "the log adds no write");
        check(load<4>(frameWords[0]) == 0x3C888889u, "the log does not change the value of the words");
    } else {
        check(writes == 0, "MS_FRAME_TIME=0: the wrapper logs and writes no word");
    }
}

// MS_FRAME_TIME_LOG=1 with frames of 10 ms: each frame waits at its end for
// the rest of its step, and the line counts the waited microseconds.
static void checkT1PaceLog(const char *capture) {
    resetFrame(16667);
    stepMainTimer = true;
    const auto call = [] {
        fakeTime += std::chrono::microseconds(10000);
        callApplication();
        std::fflush(stderr);
    };
    if (!std::freopen(capture, "w", stderr))
        std::exit(3);
    // 60 frames of 16667 us after the first call: the first line comes with call 61.
    for (unsigned n = 1; n <= 60; ++n)
        call();
    check(captureText(capture).empty(), "no line before the first full second");
    call();
    const std::string line = "[dt5] t1 wall_us=1000020 t1_us=1000020 frames=60 steps=60 dropped_us=0 "
                             "pace_us=400020 substep_k=- tid=N\n";
    check(captureText(capture) == line, "the line counts the waits of 60 frames of 10 ms");
    check(appCalls == 61, "each call reaches the original");
}

struct Scale {
    std::uint32_t frameUs, baselineUs;
    std::uint32_t rateBits; // TimeMode + 0x14, the float time rate of T1.
    std::uint32_t bits;     // The word that the five readers of 1/60 s load.
    // The word that the seven readers of 1/30 s load: the time of T1 in seconds.
    std::uint32_t secondBits;
};

// The five 1/60 s words hold 0x3C888889 * frame / baseline: the three forced
// frames at the two fixed steps of the game, a frame that equals the baseline
// (the guest constant), and a frame over the clamp of HavokUpdate (0x3D50456C).
// They do not get the time rate.
// The three 1/30 s words hold the time of T1: rate x frame, truncated to
// microseconds (Timer::Step 0x673800), then stopped at the clamp (HavokUpdate
// 0x4F0C50). The rate comes first. The rows with the rate 0.2 (0x3E4CCCCD)
// hold trunc(0.2 x frame) = 6666, 4444, 3333 and 20000 us. The last row is
// over the clamp before the rate (100000 us) and below it after the rate.
// With the rate 1.0 the rows keep the bits of the frame of the host.
static const Scale scales[] = {
    {33333u, 16666u, 0x3F800000u, 0x3D088995u, 0x3D08882Fu},
    {22222u, 16666u, 0x3F800000u, 0x3CB60CC6u, 0x3CB60AE9u},
    {16667u, 16666u, 0x3F800000u, 0x3C888AA2u, 0x3C88893Bu},
    {33333u, 33333u, 0x3F800000u, 0x3C888889u, 0x3D08882Fu},
    {22222u, 33333u, 0x3F800000u, 0x3C360B61u, 0x3CB60AE9u},
    {16667u, 33333u, 0x3F800000u, 0x3C088995u, 0x3C88893Bu},
    {16667u, 16667u, 0x3F800000u, 0x3C888889u, 0x3C88893Bu},
    {22222u, 22222u, 0x3F800000u, 0x3C888889u, 0x3CB60AE9u},
    {100000u, 16666u, 0x3F800000u, 0x3D50478Fu, 0x3D50456Cu},
    {100000u, 33333u, 0x3F800000u, 0x3CD045F5u, 0x3D50456Cu},
    {33333u, 16666u, 0x3E4CCCCDu, 0x3D088995u, 0x3BDA6E76u},
    {22222u, 16666u, 0x3E4CCCCDu, 0x3CB60CC6u, 0x3B919EF9u},
    {16667u, 16667u, 0x3E4CCCCDu, 0x3C888889u, 0x3B5A6E76u},
    {100000u, 16666u, 0x3E4CCCCDu, 0x3D50478Fu, 0x3CA3D70Au},
};

// The five 1/60 s words and the three 1/30 s words that the script reads from
// the ELF are the words of the fixture.
static void checkScale(char **argv) {
    for (unsigned i = 0; i < 5; ++i)
        check(std::strtoull(argv[2 + i], nullptr, 16) == frameWords[i],
              "the five words of the ELF are the words of the fixture");
    for (unsigned i = 0; i < 3; ++i)
        check(std::strtoull(argv[7 + i], nullptr, 16) == secondWords[i],
              "the three 1/30 s words of the ELF are the words of the fixture");
    stepMainTimer = true;
    for (const auto &scale : scales) {
        resetFrame(scale.baselineUs);
        store<4>(mode + 0x14, scale.rateBits);
        t1StepUs = scale.frameUs;
        callApplication();
        fakeTime += std::chrono::microseconds(scale.frameUs);
        callApplication();
        for (const auto word : frameWords)
            check(load<4>(word) == scale.bits, "the word is 0x3C888889 * frame / baseline");
        for (const auto word : secondWords)
            check(load<4>(word) == scale.secondBits,
                  "the 1/30 s word is the time of T1 in seconds");
        // The accelerator ramp of GameVehicleSystem::ApplyInputs (0x651ABC):
        // the accelerator of the vehicle rises by the ramp word for each frame
        // with a higher request. The ramp needs 1 / (rate x frame) frames, within
        // one frame, to reach 1.0.
        float rate = 0.0f, ramp = 0.0f, pedal = 0.0f;
        std::memcpy(&rate, &scale.rateBits, sizeof(rate));
        std::memcpy(&ramp, &scale.secondBits, sizeof(ramp));
        unsigned frames = 0;
        while (pedal < 1.0f && frames < 100000) {
            pedal += ramp;
            ++frames;
        }
        const double step = static_cast<double>(rate) * scale.frameUs * 1e-6;
        const double gameFrame = step < 0.050847456 ? step : 0.050847456;
        const double expected = 1.0 / gameFrame;
        check(frames + 1.01 >= expected && frames <= expected + 1.01,
              "the accelerator ramp takes one second of game time");
        std::printf("ramp frame_us=%u rate=%g frames=%u seconds=%g\n", scale.frameUs, rate, frames,
                    frames * gameFrame);
        std::printf("scale frame_us=%u baseline_us=%u rate=%g word=0x%08X second=0x%08X ramp=0x%08X\n",
                    scale.frameUs, scale.baselineUs, rate,
                    static_cast<unsigned>(load<4>(frameWords[0])),
                    static_cast<unsigned>(load<4>(secondWords[0])),
                    static_cast<unsigned>(load<4>(secondWords[2])));
    }
    check(written == timeWords(), "the wrapper stores the eight words and no other address");
    // A paused T1 has the step 0 (Timer::Step 0x673744). The words hold the
    // step of the host: the ticker of the pause menu keeps its speed.
    resetFrame(16667);
    t1StepUs = 0;
    callApplication();
    fakeTime += std::chrono::microseconds(16667);
    callApplication();
    check(load<8>(mainTimerStep) == 0 && load<4>(frameWords[0]) == 0x3C888889u,
          "a paused T1 does not stop the words");
}

static void checkWorldClock() {
    resetFrame(33333);
    stepMainTimer = true;
    callApplication();
    for (const int fps : {30, 5, 60, 30}) {
        double pedal = 0, ticker = 0;
        for (int i = 1; i <= fps; ++i) {
            t1StepUs = i * 1000000 / fps - (i - 1) * 1000000 / fps;
            fakeTime += std::chrono::microseconds(t1StepUs);
            callApplication();
            pedal += decode(0xE8E314);
            ticker += decode(frameWords[0]);
            const double wall = static_cast<double>(i * 1000000 / fps) * 1e-6;
            check(std::abs(pedal - wall) < 0.000002, "pedal must follow elapsed game time");
            check(std::abs(ticker - wall / (60 * 0.033333)) < 0.000002,
                  "UI must keep its speed across changes of presentation rate");
        }
    }
    store<4>(mode + 0x14, 0x3E4CCCCDu);
    fakeTime += std::chrono::milliseconds(200);
    callApplication();
    check(std::abs(decode(0xE8E314) - 0.04) < 0.000001, "slow motion scales the pedal once");
    fakeTime += std::chrono::milliseconds(500);
    callApplication();
    check(std::abs(decode(0xE8E314) - 0.2 * 8 / 30) < 0.000001,
          "stall recovery limits wall time before slow motion");
    store<1>(mainTimerPaused, 1);
    fakeTime += std::chrono::milliseconds(200);
    callApplication();
    check(load<8>(mainTimerStep) == 0 && std::abs(decode(frameWords[0]) - .2 / (60 * .033333)) < .000002,
          "the pause menu keeps the measured UI speed");
    check(written == timeWords(), "the world clock must not write vehicle overrides");
}

// One clock for all (MS_FRAME_TICKS=1). The frame wrapper plans whole ticks
// of 1/30 s, T1 steps by their time, and the plan that the Havok hook takes
// inside the frame holds the same count. The sum of T1 follows the wall time
// within one tick. The 1/30 s words hold the time of the ticks. The five UI
// ticker words keep the measured step of each frame (DT5).
// The part of the case that changes the time rate of the mode: none, the
// time rate of the mode (MS_DEATH_CAM_SLOWMO unset or 1), or the rate 1.0
// that the wrapper sets with MS_DEATH_CAM_SLOWMO=0.
enum class RateMode { Skip, Scaled, Full };

static void checkWholeTicks(RateMode rateMode) {
    resetFrame(33333);
    physics_clock::resetFrame(); // A plan of a scenario before must not reach this one.
    stepMainTimer = true;
    takePlanInCall = true;
    planTicks.clear();
    planUs.clear();
    planDropped.clear();
    callApplication();
    check(planTicks == std::vector<unsigned>{0} && load<8>(mainTimerStep) == t1StepUs,
          "the first call has no frame time: no plan, and the step of the mode");
    const auto stepOf = [] { return static_cast<std::int64_t>(load<8>(mainTimerStep)); };
    // The 1/30 s word for a step of T1 in microseconds: the form of the
    // native, with the limit of the world clock (eight ticks) in place of the
    // clamp of HavokUpdate.
    const auto wordOf = [](std::int64_t us) {
        return static_cast<double>(
            std::min(static_cast<float>(static_cast<double>(us) * 1e-6), 8.0f / 30.0f));
    };
    // One frame of `us` microseconds: the clock moves and the frame function
    // runs. After the call the mode holds its fixed step and the measured
    // step mode, the plan is taken, and the three 1/30 s words hold the time.
    const auto oneFrame = [&](std::int64_t us) {
        fakeTime += std::chrono::microseconds(us);
        callApplication();
        const unsigned ticks = planTicks.back();
        const std::int64_t step = stepOf();
        // T1 is ticks x 33,333 us, plus the microsecond of the third tick.
        check(step == planUs.back() && step >= ticks * 33333 && step <= ticks * 33334,
              "T1 steps by the time of the planned ticks");
        check(physics_clock::takePrevious().ticks == 0, "the previous plan is taken once in a frame");
        check(load<4>(modeStepMode) == 1 && load<8>(modeStep) == 33333,
              "after the frame call the mode keeps its fixed step and the measured step mode");
        check(guestStep() == t1StepUs,
              "a timer that steps outside the frame call keeps the measured time");
        check(oneSecondWord() && decode(0xE8E314) == wordOf(step),
              "the 1/30 s words hold the time of T1");
        return ticks;
    };
    // 30 presents per second for two seconds: one tick in each frame. The
    // frames of 33,333 and 33,334 us end their tick with one microsecond of
    // slack. The sum of T1 lacks only the fraction of the microsecond of the
    // tick that the carry did not give back yet.
    std::int64_t wall = 0, sum = 0;
    unsigned ticks = 0;
    double ticker = 0, pedal = 0;
    for (int i = 0; i < 60; ++i) {
        const std::int64_t us = (i + 1) * 1000000 / 30 - i * 1000000 / 30;
        const unsigned found = oneFrame(us);
        wall += us;
        sum += stepOf();
        ticks += found;
        ticker += decode(frameWords[0]);
        pedal += decode(0xE8E314);
        check(found == 1, "30 presents per second: one tick in each frame");
    }
    check(ticks == 60 && wall - sum >= 0 && wall - sum <= 12,
          "the sum of T1 follows the wall time within the fraction of a tick");
    const double timed = static_cast<double>(wall) * 1e-6;
    check(std::abs(ticker - timed / (60 * 0.033333)) < 0.00002,
          "the UI step keeps its speed with whole ticks");
    check(std::abs(pedal - timed) < 0.00002, "the 1/30 s words give the time of the ticks");
    // 60 presents per second: zero or one tick in a frame, 30 ticks in a
    // second. A frame without a tick gives T1 the step 0. The UI ticker
    // words hold the measured step of each frame, and the 1/30 s words hold
    // the time of the ticks only.
    wall = sum = 0;
    ticks = 0;
    ticker = pedal = 0;
    for (int i = 0; i < 60; ++i) {
        const std::int64_t us = (i + 1) * 1000000 / 60 - i * 1000000 / 60;
        const unsigned found = oneFrame(us);
        wall += us;
        sum += stepOf();
        ticks += found;
        ticker += decode(frameWords[0]);
        pedal += decode(0xE8E314);
        check(found <= 1, "60 presents per second: zero or one tick in a frame");
        if (!found)
            check(std::abs(decode(frameWords[0]) - static_cast<double>(us) * 1e-6 / (60 * 0.033333)) < 1e-9,
                  "a frame without a tick gives the UI ticker the measured step");
    }
    const double timed60 = static_cast<double>(wall) * 1e-6;
    check(ticks == 30 && wall - sum <= 33334, "60 presents per second: the sum of T1 follows the wall time");
    check(std::abs(ticker - timed60 / (60 * 0.033333)) < 0.00002,
          "60 presents per second: the UI step keeps the measured speed");
    check(std::abs(pedal - static_cast<double>(sum) * 1e-6) < 0.00002,
          "60 presents per second: the 1/30 s words give the time of the ticks only");
    // 20 presents per second: one or two ticks in a frame, 30 ticks in the
    // second.
    wall = sum = 0;
    ticks = 0;
    for (int i = 0; i < 20; ++i) {
        const unsigned found = oneFrame(50000);
        wall += 50000;
        sum += stepOf();
        ticks += found;
        check(found == 1 || found == 2, "20 presents per second: one or two ticks in a frame");
    }
    check(ticks == 30 && wall - sum <= 12,
          "20 presents per second: the sum of T1 follows the wall time");
    // A 500 ms frame runs eight ticks, the cap of the Havok wrapper, and drops
    // the other time. The half tick before the stall stays.
    check(oneFrame(500000) == 8 && planDropped.back() == (500000 * 30 - 8000000) / 30,
          "a 500 ms frame runs eight ticks and drops the other time");
    // Pause clears the clock. A 10 ms frame holds 30 percent of a tick. T1
    // steps 0 in the pause. The first frames after the pause start from a
    // clear clock: the fourth 10 ms frame holds the tick.
    check(oneFrame(10000) == 0, "a 10 ms frame holds no tick");
    store<1>(mainTimerPaused, 1);
    fakeTime += std::chrono::milliseconds(200);
    callApplication();
    check(stepOf() == 0 && planTicks.back() == 0 && physics_clock::takePrevious().ticks == 0,
          "a paused frame plans no tick");
    // The frame that ends the pause: the clock has no plan for its time, so T1
    // steps 0 and its sum stays.
    const std::uint64_t pausedSum = load<8>(mainTimerTotal);
    unpauseInCall = true;
    fakeTime += std::chrono::milliseconds(6);
    callApplication();
    check(!load<1>(mainTimerPaused) && stepOf() == 0 && load<8>(mainTimerTotal) == pausedSum,
          "the frame of the unpause gives T1 no time without a tick");
    check(physics_clock::takePrevious().ticks == 0 && load<4>(modeStepMode) != 0,
          "the frame of the unpause plans no tick and keeps the measured mode");
    check(oneFrame(10000) == 0 && oneFrame(10000) == 0 && oneFrame(10000) == 0 &&
              oneFrame(10000) == 1,
          "pause clears the unfinished tick");
    // The time rate of the mode scales the step of T1 and the 1/30 s words.
    // One tick of 33,333 us at rate 0.2 is 6,666 us. With MS_DEATH_CAM_SLOWMO
    // =0 the wrapper holds the rate at 1.0: T1 gets the full time of the tick.
    if (rateMode != RateMode::Skip) {
        store<4>(mode + 0x14, 0x3E4CCCCDu);
        fakeTime += std::chrono::microseconds(50000);
        callApplication();
        check(planTicks.back() == 1 && planUs.back() >= 33333 && planUs.back() <= 33334,
              "a frame at another time rate holds one tick");
        const std::int64_t expected = rateMode == RateMode::Full ? planUs.back() : 6666;
        check(stepOf() == expected, "the time rate scales the step of T1");
        check(decode(0xE8E314) == wordOf(expected) && oneSecondWord() &&
                  physics_clock::takePrevious().ticks == 0,
              "the time rate scales the 1/30 s words like the step of T1");
        if (rateMode == RateMode::Full)
            check(load<4>(mode + 0x14) == 0x3F800000u,
                  "MS_DEATH_CAM_SLOWMO=0 holds the time rate at 1.0");
    }
    std::set<std::uint64_t> expected = timeWords();
    expected.insert(modeStep);
    expected.insert(modeStepMode);
    // The frame of the unpause gives the step of T1 back.
    expected.insert(mainTimerStep);
    expected.insert(mainTimerTotal);
    // MS_DEATH_CAM_SLOWMO=0: the wrapper also writes the time rate 1.0.
    if (rateMode == RateMode::Full)
        expected.insert(mode + 0x14);
    check(written == expected, "whole ticks write the time words, the step of the mode, its step mode and the step of T1 at an unpause only");
}

// DT4 at run time. The wrapper sets the step mode of the time mode of T1 to 1
// before the original steps T1. Time mode A of main (0x131C0) has step mode 0
// and a fixed step count of 2 in a tree without the DT4 table.
static void checkStepMode() {
    resetFrame(33333);
    store<4>(modeStepCount, 2);
    store<4>(modeStepMode, 0);
    stepMainTimer = true;
    t1StepUs = 25000;
    reads = writes = 0;
    callApplication();
    check(appCalls == 1, "one call reaches the original");
    check(load<4>(modeStepMode) == 1, "one call sets the step mode of T1 to 1");
    check(load<8>(mainTimerStep) == 25000,
          "T1 steps with the measured time in the call that sets the step mode");
    check(load<8>(modeStep) == 33333 && load<4>(mode + 0x10) == 60 &&
              load<4>(mode + 0x14) == 0x3F800000u && load<4>(modeStepCount) == 2,
          "the step, the refresh rate, the time rate and the fixed step count keep "
          "their values");
    check(writes == 1 && written == std::set<std::uint64_t>{modeStepMode},
          "the first call of a thread stores the step mode word and no other word");
    std::set<std::uint64_t> expected = timeWords();
    expected.insert(modeStepMode);
    callApplication();
    check(writes == 9 && written == expected,
          "the second call stores the eight words and the step mode once");
    // A mode with step mode 1, the word of a tree with the DT4 table: the mode
    // gets no store.
    resetFrame(16666);
    reads = writes = 0;
    written.clear();
    callApplication();
    check(load<8>(modeStep) == 16666 && load<4>(modeStepCount) == 1 &&
              load<8>(mainTimerStep) == 25000,
          "a mode with step mode 1 keeps its step and its fixed step count");
    check(writes == 8 && written == timeWords(),
          "a mode with step mode 1 gets no store");
    // g_pGlobalVars is 0: the wrapper reads its slot and its pointer, then no
    // word through the null pointer. The original skips T1 too (0x11280).
    resetFrame(16666);
    store<4>(globalVarsPointer, 0);
    store<8>(mainTimerTotal, 0);
    reads = writes = 0;
    callApplication();
    check(appCalls == 4 && writes == 0 && reads == 2,
          "g_pGlobalVars 0: no read and no store through the null pointer");
    check(load<8>(mainTimerTotal) == 0, "g_pGlobalVars 0: the original does not step T1");
    // T1 holds no time mode.
    resetFrame(16666);
    store<4>(mainTimerMode, 0);
    store<8>(mainTimerTotal, 0);
    reads = writes = 0;
    callApplication();
    check(appCalls == 5 && writes == 0 && reads == 3,
          "mode pointer 0: no read and no store through the null pointer");
    check(load<8>(mainTimerTotal) == 0, "mode pointer 0: the original does not step T1");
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
    // The base arm leaves a fixed step mode as it is.
    resetFrame(33333);
    store<4>(modeStepCount, 2);
    store<4>(modeStepMode, 0);
    stepMainTimer = true;
    t1StepUs = 25000;
    reads = writes = 0;
    callApplication();
    callApplication();
    check(appCalls == 4 && writes == 0 && reads == 0,
          "MS_FRAME_TIME=0: the wrapper reads and writes no word of the time mode of T1");
    check(load<4>(modeStepMode) == 0 && load<4>(modeStepCount) == 2,
          "MS_FRAME_TIME=0: the step mode of T1 stays 0");
    check(load<8>(mainTimerStep) == 33333, "MS_FRAME_TIME=0: T1 keeps the fixed step");
}

// Fixed 1/60 s simulation step with accumulator (MS_FIXED_STEP=1, opt-in),
// and the frame pacing at the end of a frame with one step.
static void checkFixedStep() {
    resetFrame(16667);
    store<4>(modeStepMode, 1);
    stepMainTimer = true;
    // First call on this thread: 1 fixed step (16667 us), no wait.
    callApplication();
    check(load<8>(mainTimerStep) == 16667, "fixed step: first call steps by 16667 us");
    check(load<8>(modeStep) == 16667, "fixed step: mode baseline restored after first call");
    check(load<4>(modeStepMode) == 0, "fixed step: sets step mode to 0 (fixed)");
    check(paceWaits == 0, "fixed step: the first call does not wait");

    // 22 ms, then 28 ms, then 22 ms: 1, 2 and 1 steps. The rests stay below half a step, so no wait.
    std::int64_t totalBefore = static_cast<std::int64_t>(load<8>(mainTimerTotal));
    const auto start = fakeTime;
    paceWaitUs = 0;
    paceWaits = 0;
    fakeTime += std::chrono::microseconds(22000);
    callApplication();
    check(load<8>(mainTimerStep) == 16667, "fixed step: 22 ms gives 1 step");
    check(std::abs(decode(secondWords[0]) - 1.0f / 60.0f) < 1e-5f && oneSecondWord(),
          "fixed step: the 1/30 s words hold 1 fixed step");
    fakeTime += std::chrono::microseconds(28000);
    callApplication();
    check(load<8>(mainTimerStep) == 2 * 16667, "fixed step: 28 ms after 22 ms gives 2 steps");
    check(std::abs(decode(frameWords[0]) - 2.0f / 60.0f) < 1e-5f,
          "fixed step: ticker words agree with 2 fixed steps");
    check(std::abs(decode(secondWords[0]) - 2.0f / 60.0f) < 1e-5f && oneSecondWord(),
          "fixed step: the 1/30 s words hold 2 fixed steps");
    check(load<8>(modeStep) == 16667, "fixed step: mode baseline restored after 2-step call");
    fakeTime += std::chrono::microseconds(22000);
    callApplication();
    check(load<8>(mainTimerStep) == 16667, "fixed step: 22 ms after 2 steps gives 1 step");
    check(paceWaits == 0, "fixed step: a frame with two steps does not wait for its rest");

    // Frames of 10 ms (100 FPS without pacing): each frame waits at its end, so that one
    // step takes one step of wall time. After three frames T1 agrees with the wall clock.
    fakeTime += std::chrono::microseconds(10000);
    callApplication();
    check(load<8>(mainTimerStep) == 16667, "fixed step: a 10 ms frame gives 1 step");
    check(paceWaits == 1 && paceWaitUs == 1335, "fixed step: the 10 ms frame waits 1335 us for the rest of its step");
    fakeTime += std::chrono::microseconds(10000);
    callApplication();
    check(load<8>(mainTimerStep) == 16667, "fixed step: the next 10 ms frame gives 1 step");
    check(paceWaits == 2 && paceWaitUs == 8002, "fixed step: the next 10 ms frame waits 6667 us");
    fakeTime += std::chrono::microseconds(10000);
    callApplication();
    check(paceWaits == 3 && paceWaitUs == 14669, "fixed step: the third 10 ms frame waits 6667 us");
    const std::int64_t deltaTotal = static_cast<std::int64_t>(load<8>(mainTimerTotal)) - totalBefore;
    const auto wall = std::chrono::duration_cast<std::chrono::microseconds>(fakeTime - start).count();
    check(deltaTotal == 7 * 16667 && wall == deltaTotal,
          "fixed step: 7 steps take 116669 us of wall time with the waits");
    check(wall == 22000 + 28000 + 22000 + 3 * 10000 + 14669,
          "fixed step: the waits are part of the wall time of the frames");

    // The time rate in the mode. TimeMode::updateValues 0x672CC8 stores the
    // fixed step with the rate: float32 rate x float32 step, truncated to
    // microseconds. SetTimeRate 0x672E68 calls the update. In the step mode 0,
    // Timer::Step 0x673778 copies that step to Timer + 0x10. T1 and the 1/30 s
    // words hold the step of the grid with the rate: 3333 us at the rate 0.2
    // (0.2 x 16667 = 3333.4) and 11666 us at the rate 0.7 (0.7 x 16667 =
    // 11666.9: the product is truncated, not rounded).
    const char *slowMotion = std::getenv("MS_DEATH_CAM_SLOWMO");
    const bool fullRate = slowMotion && !std::strcmp(slowMotion, "0");
    if (fullRate) {
        // MS_DEATH_CAM_SLOWMO=0 on the fixed step: the wrapper sets the rate of
        // the mode to 1.0 before the original, and T1 steps the full step.
        store<4>(mode + 0x14, 0x3E4CCCCDu);
        fakeTime += std::chrono::microseconds(22000);
        callApplication();
        check(load<4>(mode + 0x14) == 0x3F800000u,
              "fixed step: MS_DEATH_CAM_SLOWMO=0 sets the time rate to 1.0");
        check(load<8>(mainTimerStep) == 16667,
              "fixed step: MS_DEATH_CAM_SLOWMO=0: T1 steps by the full step");
    } else {
        store<4>(mode + 0x14, 0x3E4CCCCDu);
        fakeTime += std::chrono::microseconds(22000);
        callApplication();
        check(load<8>(mainTimerStep) == 3333, "fixed step: T1 steps by 3333 us at the time rate 0.2");
        check(decode(secondWords[0]) == secondsWord(3333) && oneSecondWord(),
              "fixed step: the 1/30 s words hold the time of T1 at the time rate 0.2");
        check(load<8>(modeStep) == 16667, "fixed step: the mode step is restored at the time rate 0.2");
        // The accelerator ramp of ApplyInputs (0x651ABC) takes one second of
        // game time: 300 frames at the rate 0.2, within one frame.
        float pedal = 0.0f;
        unsigned frames = 0;
        while (pedal < 1.0f && frames < 100000) {
            pedal += decode(secondWords[2]);
            ++frames;
        }
        check(frames + 1 >= 300u && frames <= 301u,
              "fixed step: the accelerator ramp takes one second of game time at the time rate 0.2");
        store<4>(mode + 0x14, 0x3F333333u);
        fakeTime += std::chrono::microseconds(11334);
        callApplication();
        check(load<8>(mainTimerStep) == 11666, "fixed step: T1 steps by 11666 us at the time rate 0.7");
        check(decode(secondWords[0]) == secondsWord(11666) && oneSecondWord(),
              "fixed step: the 1/30 s words hold the time of T1 at the time rate 0.7");
    }
    store<4>(mode + 0x14, 0x3F800000u);

    // Stall of 200 ms: clamped to 4 steps and drops the rest (no spiral of steps).
    fakeTime += std::chrono::microseconds(200000);
    callApplication();
    check(load<8>(mainTimerStep) == 4 * 16667, "fixed step: 200 ms stall gives 4 steps");
    fakeTime += std::chrono::microseconds(16667);
    callApplication();
    check(load<8>(mainTimerStep) == 16667, "fixed step: stall dropped rest (next frame is 1 step)");

    // Pause (SetGamePause sets Timer + 0x1C): resets the accumulator and steps T1 by 0.
    fakeTime += std::chrono::microseconds(24000);
    callApplication();
    store<1>(mainTimerPaused, 1);
    fakeTime += std::chrono::microseconds(100000);
    const unsigned writesBeforePause = writes;
    callApplication();
    check(load<8>(mainTimerStep) == 0, "fixed step: paused T1 steps by 0");
    // The paused frame stores the eight words with the time of the host frame,
    // stopped at the clamp of HavokUpdate.
    check(writes == writesBeforePause + 8 && decode(secondWords[0]) == secondsWord(100000) &&
              oneSecondWord(),
          "fixed step: a paused frame stores the words with the time of the host frame");
    store<1>(mainTimerPaused, 0);
    fakeTime += std::chrono::microseconds(20000);
    callApplication();
    check(load<8>(mainTimerStep) == 16667, "fixed step: pause reset accumulator (1 step after unpause)");

    // Real-work frames: work happens inside ApplicationProcessing, with ~50 us
    // between calls. Menu work (4.5 ms) must wait only the remaining ~12.1 ms
    // of the 16.667 ms step, never a full step on top of work.
    appWorkUs = 4500;
    paceWaitUs = 0;
    paceWaits = 0;
    fakeTime += std::chrono::microseconds(50);
    callApplication(); // settle boundary
    const auto menuStart = fakeTime;
    const std::int64_t menuT1Start = static_cast<std::int64_t>(load<8>(mainTimerTotal));
    paceWaitUs = 0;
    paceWaits = 0;
    for (int i = 0; i < 60; ++i) {
        fakeTime += std::chrono::microseconds(50);
        callApplication();
    }
    const auto menuWall =
        std::chrono::duration_cast<std::chrono::microseconds>(fakeTime - menuStart).count();
    const std::int64_t menuT1 = static_cast<std::int64_t>(load<8>(mainTimerTotal)) - menuT1Start;
    check(menuT1 == 60 * 16667, "fixed step: 60 menu frames advance 60 fixed steps");
    check(menuWall == 60 * 16667, "fixed step: 60 menu frames take 1.000 s wall time");
    check(paceWaits == 60 && paceWaitUs == 60 * (16667 - 4550),
          "fixed step: menu pacing subtracts ApplicationProcessing work time");

    // 45 FPS race work (22 ms inside ApplicationProcessing, 50 us between calls):
    // must never wait and must keep game time tracking wall time (multi-step catch-up).
    appWorkUs = 22000;
    fakeTime += std::chrono::microseconds(50);
    callApplication(); // settle transition from 60 FPS menu to 45 FPS race
    paceWaitUs = 0;
    paceWaits = 0;
    const auto raceStart = fakeTime;
    const std::int64_t raceT1Start = static_cast<std::int64_t>(load<8>(mainTimerTotal));
    for (int i = 0; i < 30; ++i) {
        fakeTime += std::chrono::microseconds(50);
        callApplication();
    }
    const auto raceWall =
        std::chrono::duration_cast<std::chrono::microseconds>(fakeTime - raceStart).count();
    const std::int64_t raceT1 = static_cast<std::int64_t>(load<8>(mainTimerTotal)) - raceT1Start;
    check(paceWaits == 0 && paceWaitUs == 0,
          "fixed step: 45 FPS race work performs zero pacing waits");
    check(raceWall == 30 * 22050, "fixed step: 45 FPS race frames take only work + overhead");
    check(std::abs(raceT1 - raceWall) <= 16667,
          "fixed step: 45 FPS race T1 tracks wall time within one step (no slow motion)");
    appWorkUs = 0;
}

// The grids of MS_FIXED_STEP. rate is 60 or 240.
// The float32 of the bits of a word.
static float bitsFloat(std::uint32_t bits) {
    float value = 0;
    std::memcpy(&value, &bits, sizeof(value));
    return value;
}

// The count of the guest in float32: half = frame x 0.5, with frame from the
// microseconds of T1 in double and clamped, then count = ceil(half x multiplier).
// A half step of at least 0.01669449 s gives the fixed count 8.
static std::uint32_t subStepCount(std::uint64_t t1Us, float multiplier) {
    float frame = static_cast<float>(static_cast<double>(t1Us) * 1e-6);
    frame = std::min(frame, bitsFloat(0x3D50456Cu));
    const float half = frame * 0.5f;
    if (half >= 0.01669449f)
        return 8;
    return static_cast<std::uint32_t>(std::ceil(half * multiplier));
}

// The vehicle half step of the game (docs/research/VEHICLE_STEP_RATE.md): each
// of the two half steps of a frame runs ceil(half x 479.2f) sub-steps, with
// half = T1 / 2 in seconds (4 on the 60 Hz grid, 1 on the 240 Hz grid). The
// count is computed in float32.
static std::uint32_t subSteps(std::uint64_t t1Us) {
    const float half = static_cast<float>(static_cast<double>(t1Us) * 5e-7);
    return static_cast<std::uint32_t>(std::ceil(half * 479.2f));
}

// MS_FIXED_STEP=60 and MS_FIXED_STEP=240. The valid values print no line.
static void checkGrid(unsigned rate, const char *capture) {
    if (!std::freopen(capture, "w", stderr))
        std::exit(3);
    const std::int64_t stepUs = rate == 60 ? 16667 : 4167;
    const std::int64_t maxSteps = rate == 60 ? 4 : 12;
    resetFrame(static_cast<std::uint32_t>(stepUs));
    store<4>(modeStepMode, 1);
    stepMainTimer = true;
    appWorkUs = 0;
    paceWaitUs = 0;
    paceWaits = 0;
    // The first call of a thread: one step, no wait.
    callApplication();
    check(load<8>(mainTimerStep) == static_cast<std::uint64_t>(stepUs) && load<8>(modeStep) == static_cast<std::uint64_t>(stepUs),
          "grid: the first call steps by one step of the grid");
    const auto frame = [&](std::int64_t frameUs, std::int64_t steps) {
        fakeTime += std::chrono::microseconds(frameUs);
        callApplication();
        check(load<8>(mainTimerStep) == static_cast<std::uint64_t>(steps * stepUs),
              "grid: the frame gives its number of steps");
        check(load<8>(modeStep) == static_cast<std::uint64_t>(stepUs), "grid: the mode step is restored");
        // The 1/30 s words hold steps x step in seconds, as a float of the
        // microseconds, stopped at the clamp of HavokUpdate.
        const float expected = std::min(
            static_cast<float>(static_cast<double>(steps * stepUs) * 1e-6), 0.050847456f);
        if (decode(secondWords[0]) != expected)
            std::printf("grid %u: frame %lld, steps %lld, word %.9g, expected %.9g\n", rate,
                        static_cast<long long>(frameUs), static_cast<long long>(steps),
                        static_cast<double>(decode(secondWords[0])), static_cast<double>(expected));
        check(decode(secondWords[0]) == expected && oneSecondWord(),
              "grid: the 1/30 s words hold the steps of the frame");
        check(load<4>(modeStepMode) == 0, "grid: the step mode stays fixed");
        // At 240 Hz the count is the step count. At 60 Hz it is 4 per step.
        check(subSteps(load<8>(mainTimerStep)) == steps * (rate == 60 ? 4 : 1),
              "grid: the vehicle sub-step count of the frame");
    };
    if (rate == 60) {
        // 60 Hz: a 16667 us frame gives 1 step and T1 = 16667 us. An 18000 us
        // frame gives 1 step; the 28000 us frame after it gives 2 steps.
        frame(16667, 1);
        frame(18000, 1);
        frame(28000, 2);
    } else {
        // 240 Hz: a 21000 us frame gives 5 steps (20835 us). The rest of 165 us
        // stays in the accumulator. After 12 frames the rest needs a sixth step.
        frame(21000, 5);
        for (unsigned n = 2; n <= 12; ++n)
            frame(21000, 5);
        frame(21000, 6);
        // Short frames: one step each, with a debt. The grid does not wait.
        frame(3000, 1);
        frame(3000, 1);
        frame(700, 1);
        frame(21000, 3);
        check(paceWaits == 0 && paceWaitUs == 0, "grid 240: no frame pacing at 240 Hz");
    }
    // A pause resets the accumulator: the next frame starts without a rest.
    store<1>(mainTimerPaused, 1);
    fakeTime += std::chrono::microseconds(1000);
    callApplication();
    check(load<8>(mainTimerStep) == 0, "grid: a paused T1 steps by 0");
    store<1>(mainTimerPaused, 0);
    // The cap: a stall of 200 ms gives maxSteps steps. The rest is dropped, so
    // the next frame of one step gives one step.
    frame(200000, maxSteps);
    frame(stepUs, 1);
    if (rate == 240) {
        // 200 frames of 12 to 45 ms: the vehicle sub-step count of each frame
        // equals the step count of the frame.
        std::int64_t wall = 0, t1 = 0, minSteps = 99, maxStepsSeen = 0;
        unsigned equal = 0;
        const std::uint64_t total = load<8>(mainTimerTotal);
        const auto start = fakeTime;
        for (unsigned i = 0; i < 200; ++i) {
            const std::int64_t frameUs = 12000 + static_cast<std::int64_t>(i) * 33000 / 199;
            fakeTime += std::chrono::microseconds(frameUs);
            callApplication();
            const std::uint64_t t1Us = load<8>(mainTimerStep);
            check(t1Us % static_cast<std::uint64_t>(stepUs) == 0, "grid 240: T1 is a multiple of the grid step");
            const std::int64_t steps = static_cast<std::int64_t>(t1Us / static_cast<std::uint64_t>(stepUs));
            check(decode(secondWords[0]) == static_cast<float>(static_cast<double>(t1Us) * 1e-6),
                  "grid 240: the 1/30 s words hold the steps of the frame");
            equal += subSteps(t1Us) == steps;
            minSteps = std::min(minSteps, steps);
            maxStepsSeen = std::max(maxStepsSeen, steps);
            wall += frameUs;
            t1 += static_cast<std::int64_t>(t1Us);
        }
        check(paceWaits == 0, "grid 240: the 200 frames do not wait");
        check(equal == 200, "grid 240: the sub-step count equals the step count in each frame");
        check(std::abs(wall - t1) <= stepUs &&
                  static_cast<std::int64_t>(load<8>(mainTimerTotal)) - static_cast<std::int64_t>(total) == t1 &&
                  (fakeTime - start) == std::chrono::microseconds(wall),
              "grid 240: T1 follows the wall clock within one step");
        std::printf("grid 240: 200 frames of 12 to 45 ms, steps %lld to %lld, "
                    "sub-steps equal to steps in %u of 200 frames\n",
                    static_cast<long long>(minSteps), static_cast<long long>(maxStepsSeen), equal);
    }
    check(captureText(capture).empty(), "grid: a valid value prints no line");
}

// MS_FRAME_TIME_LOG=1 at 240 Hz: ten frames of 100 ms give the cap of 12 steps
// each. The dropped time of each frame is in the log line.
static void checkGridLog(const char *capture) {
    if (!std::freopen(capture, "w", stderr))
        std::exit(3);
    resetFrame(4167);
    store<4>(modeStepMode, 1);
    stepMainTimer = true;
    callApplication();
    for (unsigned n = 1; n <= 9; ++n) {
        fakeTime += std::chrono::microseconds(100000);
        callApplication();
        std::fflush(stderr);
        check(captureText(capture).empty(), "grid 240: no log line before the first full second");
    }
    fakeTime += std::chrono::microseconds(100000);
    callApplication();
    std::fflush(stderr);
    // Each capped frame drops 100000 - 12 x 4167 = 49996 us.
    check(captureText(capture) ==
              "[dt5] t1 wall_us=1000000 t1_us=500040 frames=10 steps=120 dropped_us=499960 "
              "pace_us=0 substep_k=- tid=N\n",
          "grid 240: the line counts the capped steps and the dropped time");
}

// MS_FIXED_STEP with a value that is no grid: the fixed step is off, the step
// is the measured step, and the log holds one line.
static void checkGridInvalid(const char *capture) {
    if (!std::freopen(capture, "w", stderr))
        std::exit(3);
    resetFrame(16667);
    store<4>(modeStepMode, 1);
    stepMainTimer = true;
    t1StepUs = 25000;
    callApplication();
    for (unsigned n = 0; n < 5; ++n) {
        fakeTime += std::chrono::microseconds(25000);
        callApplication();
        std::fflush(stderr);
    }
    check(load<8>(mainTimerStep) == 25000, "invalid value: T1 steps with the measured time");
    check(load<4>(modeStepMode) == 1 && load<8>(modeStep) == 16667, "invalid value: the mode is not set to fixed");
    const std::string line =
        "[dt5] MS_FIXED_STEP=61 is not 0, 1, 60 or 240: the fixed step is off\n";
    check(captureText(capture) == line, "invalid value: one line in the log");
}

// GOT 0xE915B8, the sub-step multiplier of applyActionPreUpdate (0x8A36A4).
// The ELF holds 479.2f.
static const std::uint64_t substepWord = 0xE915B8;
static const std::uint32_t substepConstant = 0x43EF999Au;

// MS_VEHICLE_SUBSTEPS=8, and the switch off. Measured frames on the fake
// clock: 16,667 us and 20,833 us get the forced multiplier, 33,333 us and a
// frame of 100 ms (above the clamp) get the constant of the ELF. The limits
// of the window, 14,000 us and 28,000 us, get the constant of the ELF too.
// The forced word gives the count 8. The constant of the ELF gives 4 and 5
// on the first two frames. The vehicle code reads the step of T1, so two rows
// with the time rate 0.5 use T1: a frame of 20 ms has T1 = 10 ms and gets the
// constant of the ELF, a frame of 40 ms has T1 = 20 ms and gets the forced
// multiplier.
static void checkSubsteps(bool on) {
    resetFrame(16666);
    store<4>(modeStepMode, 1);
    stepMainTimer = true;
    callApplication();
    check(!written.count(substepWord), "sub-steps: the first call of a thread writes no word");
    struct Row {
        std::uint64_t frame;
        std::uint32_t rateBits;
        bool forced;
    };
    static const Row rows[] = {
        {16667, 0x3F800000u, true},  {20833, 0x3F800000u, true},
        {33333, 0x3F800000u, false}, {100000, 0x3F800000u, false},
        {14000, 0x3F800000u, false}, {28000, 0x3F800000u, false},
        {20000, 0x3F000000u, false}, {40000, 0x3F000000u, true},
    };
    for (const auto &row : rows) {
        store<4>(mode + 0x14, row.rateBits);
        fakeTime += std::chrono::microseconds(row.frame);
        t1StepUs = row.frame;
        callApplication();
        // The step of T1: rate x frame, truncated to microseconds (Timer::Step 0x673800).
        const double rate = bitsFloat(row.rateBits);
        const auto t1Us = static_cast<std::uint64_t>(rate * static_cast<double>(row.frame));
        const std::string name = std::to_string(row.frame) + " us at the rate " + std::to_string(rate) + ": ";
        const std::uint32_t word = load<4>(substepWord);
        if (!on) {
            check(!written.count(substepWord) && word == 0,
                  "sub-steps off: the wrapper does not write the word");
            continue;
        }
        check(written.count(substepWord), "sub-steps: the wrapper writes the word");
        if (!row.forced) {
            check(word == substepConstant, (name + "the word is the constant of the ELF").c_str());
            continue;
        }
        check(subStepCount(t1Us, bitsFloat(word)) == 8, (name + "the word gives the count 8").c_str());
        check(word != substepConstant && subStepCount(t1Us, 479.2f) < 8,
              (name + "the word is not the constant of the ELF").c_str());
    }
}

// MS_FRAME_TIME_LOG=1 with MS_VEHICLE_SUBSTEPS=8: the line holds the rounded
// multiplier for the forced frames and - for the constant of the ELF.
static void checkSubstepsLog(const char *capture) {
    resetFrame(16666);
    store<4>(modeStepMode, 1);
    stepMainTimer = true;
    if (!std::freopen(capture, "w", stderr))
        std::exit(3);
    callApplication();
    const auto call = [](std::uint64_t frame) {
        fakeTime += std::chrono::microseconds(frame);
        t1StepUs = frame;
        callApplication();
        std::fflush(stderr);
    };
    for (unsigned n = 0; n < 60; ++n)
        call(16667);
    const std::string forced = "[dt5] t1 wall_us=1000020 t1_us=1000020 frames=60 steps=0 dropped_us=0 "
                               "pace_us=0 substep_k=900 tid=N\n";
    check(captureText(capture) == forced, "sub-step log: the line holds substep_k=900");
    // The new period starts at the end of the last one, even across a rate change.
    for (unsigned n = 0; n < 31; ++n)
        call(33333);
    const std::string constant = "[dt5] t1 wall_us=1033323 t1_us=1033323 frames=31 steps=0 "
                                 "dropped_us=0 pace_us=0 substep_k=- tid=N\n";
    check(captureText(capture) == forced + constant,
          "sub-step log: the line holds - for the constant of the ELF");
}

// MS_VEHICLE_SUBSTEP_UNCAP=1 writes +inf (0x7F800000) to GOT 0xE915B0 once on
// the first step of T1. When unset (or 0), the word is not written.
static void checkSubstepUncap(bool on) {
    resetFrame(16666);
    store<4>(modeStepMode, 1);
    stepMainTimer = true;
    callApplication();
    if (!on) {
        check(!written.count(substepCapWord) && load<4>(substepCapWord) == 0,
              "substep-uncap off: the wrapper does not write GOT 0xE915B0");
        return;
    }
    check(written.count(substepCapWord) && load<4>(substepCapWord) == substepCapUncapBits,
          "substep-uncap on: GOT 0xE915B0 is 0x7F800000 after the first step of T1");
    // The write happens once; a second call does not write it again.
    written.erase(substepCapWord);
    fakeTime += std::chrono::microseconds(16667);
    callApplication();
    check(!written.count(substepCapWord),
          "substep-uncap on: GOT 0xE915B0 is written once");
}

// MS_DYNAMIC_FPS=1 alone: grid 240 from [dt5] fields, sub-step mode on, cap
// word written. Also checks the model of the guest code at 0x8A34BC for T1
// steps from 4 ms to 60 ms.
static void checkDynamicFps(const char *capture) {
    resetFrame(16666);
    store<4>(modeStepMode, 1);
    stepMainTimer = true;
    if (!std::freopen(capture, "w", stderr))
        std::exit(3);
    callApplication();
    check(written.count(substepCapWord) && load<4>(substepCapWord) == substepCapUncapBits,
          "dynamic-fps: GOT 0xE915B0 is 0x7F800000");
    // 48 frames of 20,835 us = 1,000,080 us, each 5 steps of 4,167 us = 20,835 us.
    for (unsigned n = 0; n < 48; ++n) {
        fakeTime += std::chrono::microseconds(20835);
        callApplication();
        std::fflush(stderr);
    }
    check(written.count(substepWord) && load<4>(substepWord) != substepConstant,
          "dynamic-fps: GOT 0xE915B8 holds the forced multiplier");
    const std::string text = captureText(capture);
    check(text.find("frames=48 steps=240 dropped_us=0 pace_us=0 substep_k=720") != std::string::npos,
          "dynamic-fps: [dt5] line shows 240 Hz grid and forced substep_k=720");

    // Model of the guest code at 0x8A34BC (VehicleAction::applyActionPreUpdate)
    // with the Havok clamp (0x3D50456C = 0.050847456 s) and the fixed cap unit
    // word at GOT 0xE915B4 (0x3B08C2E2 = 0.00208681f s).
    // When half > cap: count = 8, unit = 0.00208681f (fixed word at 0xE915B4).
    // Else: count = ceil(half * k), unit = half / count.
    // Mode 8 (MS_VEHICLE_SUBSTEPS=8) writes k = 7.5 / half for 14 ms < t1 < 28 ms
    // (14,000 us < stepUs < 28,000 us), else restores elfK = 479.200012f.
    const float havokClamp = bitsFloat(0x3D50456Cu);
    const float elfCap = 0.01669449f;
    const float elfCapUnit = bitsFloat(0x3B08C2E2u);
    const float infCap = bitsFloat(substepCapUncapBits);
    const float elfK = 479.200012f;
    struct ModelRow {
        const char *label;
        double rawMs;
        bool onGrid240;
        bool mode8;
        bool uncap;
        int expectedCount;
        double expectedUnitMs;
    };
    const ModelRow rows[] = {
        // Base (measured, mode 0, cap on): above cap -> count 8, fixed unit 2.0868 ms.
        {"base 16.668 ms", 16.668, false, false, false, 4, 2.0835},
        {"base 33.336 ms", 33.336, false, false, false, 8, 2.0835},
        {"base 50.000 ms", 50.000, false, false, false, 8, 2.0868},
        {"base 66.667 ms (clamped)", 66.667, false, false, false, 8, 2.0868},
        // Uncap only (measured, mode 0, uncap on): Havok clamp caps count at 13.
        {"uncap 16.668 ms", 16.668, false, false, true, 4, 2.0835},
        {"uncap 50.000 ms", 50.000, false, false, true, 12, 2.0833},
        {"uncap 66.667 ms (clamped)", 66.667, false, false, true, 13, 1.9557},
        // Preset (240 Hz grid, mode 8, uncap on):
        // - 16.668 ms and 20.835 ms are in (14 ms, 28 ms) -> mode 8 gives count 8, unit = half / 8.
        // - 50.004 ms (cap 12 steps) -> count 12, unit 2.0835 ms.
        // - 66.667 ms on 240 Hz grid caps at 12 steps (50.004 ms) -> count 12, unit 2.0835 ms.
        {"preset 8.334 ms", 8.334, true, true, true, 2, 2.0835},
        {"preset 16.668 ms (mode 8)", 16.668, true, true, true, 8, 1.0418},
        {"preset 20.835 ms (mode 8)", 20.835, true, true, true, 8, 1.3022},
        {"preset 33.336 ms", 33.336, true, true, true, 8, 2.0835},
        {"preset 50.004 ms", 50.004, true, true, true, 12, 2.0835},
        {"preset 66.667 ms (grid cap)", 66.667, true, true, true, 12, 2.0835},
        // Preset with explicit MS_VEHICLE_SUBSTEPS=0 (240 Hz grid, mode 0, uncap on).
        {"preset-no-mode8 16.668 ms", 16.668, true, false, true, 4, 2.0835},
        // Preset with explicit MS_VEHICLE_SUBSTEP_UNCAP=0 (240 Hz grid, mode 8, cap on).
        {"preset-capped 50.004 ms", 50.004, true, true, false, 8, 2.0868},
    };
    for (const ModelRow &row : rows) {
        double stepMs = row.rawMs;
        if (row.onGrid240) {
            const long long steps = std::llround(stepMs * 1000.0 / 4167.0);
            const long long clampedSteps = steps > 12 ? 12 : (steps < 1 ? 1 : steps);
            stepMs = static_cast<double>(clampedSteps * 4167) * 1e-3;
        }
        float t1 = static_cast<float>(stepMs * 1e-3);
        if (t1 > havokClamp)
            t1 = havokClamp;
        const float half = 0.5f * t1;
        const float cap = row.uncap ? infCap : elfCap;
        const bool inMode8 = row.mode8 && (stepMs > 14.0 && stepMs < 28.0);
        const float k = inMode8 ? (7.5f / half) : elfK;
        const int count = (half > cap) ? 8 : static_cast<int>(std::ceil(half * k));
        const double unitMs =
            ((half > cap) ? static_cast<double>(elfCapUnit) : static_cast<double>(half / static_cast<float>(count))) *
            1000.0;
        check(count == row.expectedCount, row.label);
        check(std::fabs(unitMs - row.expectedUnitMs) < 0.001, row.label);
    }
}

// MS_FIXED_STEP=1 with MS_DYNAMIC_FPS=1: the 60 Hz grid wins.
static void checkDynamicFpsFixed60() {
    resetFrame(16666);
    store<4>(modeStepMode, 1);
    stepMainTimer = true;
    callApplication();
    fakeTime += std::chrono::microseconds(16667);
    callApplication();
    check(load<8>(mainTimerStep) == 16667,
          "dynamic-fps + MS_FIXED_STEP=1: 60 Hz grid wins (16667 us step)");
}

// The countdown and MS_TICK_PATTERN. Each frame plans the ticks of its entry
// of the list. `wallUs` is the wall time of a frame; it is also the measured
// step of the timer of the fake manager. The run ends in the call in which the
// fake guest ends the countdown. `calls` counts the calls from the start call,
// `ticks` is the number of ticks that the frames after the start call plan up
// to that call: the ticks from the start to GO. `elapsed` is the time of the
// timer of the manager from the start call, `step` is its last step and
// `writes` counts the stores of the native inside the calls. `lead` frames run
// before the start call. `paused` calls after the tenth hold the timer of the
// manager. `rateBits` is the float time rate of its mode.
struct CountdownEnd {
    unsigned calls, ticks, writes;
    std::int64_t elapsed;
    std::uint64_t step;
};

static CountdownEnd runCountdown(std::uint32_t wallUs, unsigned paused, unsigned rateBits,
                                 unsigned lead) {
    for (unsigned n = 0; n != lead; ++n) {
        fakeTime += std::chrono::microseconds(wallUs);
        callApplication();
        callFlow();
    }
    resetCountdown(wallUs);
    store<4>(flowMode + 0x14, rateBits);
    store<1>(flowTimerPaused, 0);
    endAtDifference = 180;
    const std::size_t base = planTicks.size();
    CountdownEnd end{0, 0, 0, 0, 0};
    std::uint64_t startTotal = 0; // Timer total after the start call.
    for (;;) {
        // The first call is the start call: the paused calls are the 11th to
        // the (10 + paused)th.
        store<1>(flowTimerPaused, end.calls >= 10 && end.calls < 10 + paused ? 1 : 0);
        fakeTime += std::chrono::microseconds(wallUs);
        callApplication();
        const unsigned before = writes;
        callFlow();
        end.writes += writes - before;
        ++end.calls;
        if (end.calls == 1)
            startTotal = load<8>(timerTotal);
        if (load<4>(state) != 13)
            break;
    }
    endAtDifference = 0;
    // The plan of the start call was made before the start.
    for (std::size_t i = base + 1; i != planTicks.size(); ++i)
        end.ticks += planTicks[i];
    end.elapsed = static_cast<std::int64_t>(load<8>(timerTotal)) -
                  static_cast<std::int64_t>(startTotal);
    end.step = load<8>(flowTimerStep);
    return end;
}

// The clock of the frame function for the countdown runs: whole ticks, the
// vectors hold the plan of each frame. The first call plans nothing.
static void resetPatternClock() {
    resetFrame(33333);
    physics_clock::resetFrame();
    stepMainTimer = true;
    takePlanInCall = true;
    planTicks.clear();
    callApplication();
}

// MS_TICK_PATTERN=1: every frame plans one tick of 33333 us. The timer of the
// manager takes the time of the plan, so the countdown ends after the same
// number of calls and of ticks for each wall time of a frame. 180 counts of
// 1/60 s end in the 92nd call: the reader of the call sees the difference of
// the call before. A pause of the timer holds the countdown. Half the time
// rate needs twice the calls.
static void checkCountdownPattern() {
    resetPatternClock();
    const std::uint32_t walls[] = {12000, 40000, 90000};
    CountdownEnd ends[3];
    for (unsigned w = 0; w != 3; ++w) {
        ends[w] = runCountdown(walls[w], 0, 0x3F800000, 0);
        std::printf("countdown pattern 1: wall %u us: %u calls, %u ticks, timer %lld us, "
                    "step %llu us\n", walls[w], ends[w].calls, ends[w].ticks,
                    static_cast<long long>(ends[w].elapsed),
                    static_cast<unsigned long long>(ends[w].step));
    }
    check(ends[0].calls == ends[1].calls && ends[1].calls == ends[2].calls,
          "pattern 1: the countdown ends after the same number of calls for each wall time");
    check(ends[0].ticks == ends[1].ticks && ends[1].ticks == ends[2].ticks,
          "pattern 1: the countdown ends after the same number of ticks for each wall time");
    check(ends[1].calls == 92 && ends[1].ticks == 91,
          "pattern 1: the countdown ends after 92 calls of one tick");
    check(ends[1].elapsed == 91 * 33333 && ends[1].step == 33333,
          "pattern 1: the timer of the manager holds the time of the plan");
    const CountdownEnd paused = runCountdown(40000, 5, 0x3F800000, 0);
    std::printf("countdown pattern 1: five paused calls: %u calls, %u ticks, timer %lld us\n",
                paused.calls, paused.ticks, static_cast<long long>(paused.elapsed));
    check(paused.calls == ends[1].calls + 5 && paused.ticks == ends[1].ticks + 5,
          "pattern 1: five paused calls move the end by five calls");
    const CountdownEnd half = runCountdown(90000, 0, 0x3F000000, 0);
    std::printf("countdown pattern 1: half the rate: %u calls, timer %lld us, step %llu us\n",
                half.calls, static_cast<long long>(half.elapsed),
                static_cast<unsigned long long>(half.step));
    check(half.calls == 2 * (ends[1].calls - 1) && half.step == 16666,
          "pattern 1: half the time rate needs twice the calls");
    // A call before the first plan of the thread keeps the measured step.
    resetCountdown(40000);
    store<4>(flowMode + 0x14, 0x3F800000);
    store<1>(flowTimerPaused, 0);
    physics_clock::resetFrame();
    callFlow();
    check(load<8>(flowTimerStep) == 40000 && load<8>(timerTotal) == 40000,
          "pattern 1: a call before the first plan keeps the measured step");
}

// MS_TICK_PATTERN=1,2: the frames plan one tick, then two. The list starts
// again at the start call, so the number of calls and of ticks from the start
// is the same for each number of frames before the start and for each wall
// time.
static void checkCountdownPatternList() {
    resetPatternClock();
    const CountdownEnd plain = runCountdown(40000, 0, 0x3F800000, 0);
    std::printf("countdown pattern 1,2: %u calls, %u ticks\n", plain.calls, plain.ticks);
    check(plain.ticks > plain.calls, "pattern 1,2: the frames plan one or two ticks");
    for (const unsigned lead : {1u, 2u, 3u}) {
        const CountdownEnd other = runCountdown(40000, 0, 0x3F800000, lead);
        check(other.calls == plain.calls && other.ticks == plain.ticks,
              "pattern 1,2: the list starts again at the start call");
    }
    const CountdownEnd slow = runCountdown(90000, 0, 0x3F800000, 0);
    check(slow.calls == plain.calls && slow.ticks == plain.ticks,
          "pattern 1,2: the wall time of a frame changes nothing");
}

// Without MS_TICK_PATTERN the countdown keeps the measured time: the wall
// time of a frame sets the number of calls, the step of the timer of the
// manager is that wall time, and each call before the end writes the start
// value only.
static void checkCountdownMeasured() {
    resetPatternClock();
    const std::uint32_t walls[] = {12000, 40000, 90000};
    CountdownEnd ends[3];
    for (unsigned w = 0; w != 3; ++w) {
        ends[w] = runCountdown(walls[w], 0, 0x3F800000, 0);
        std::printf("countdown measured: wall %u us: %u calls\n", walls[w], ends[w].calls);
    }
    check(ends[0].calls > ends[1].calls && ends[1].calls > ends[2].calls,
          "measured: a longer frame ends the countdown after fewer calls");
    for (unsigned w = 0; w != 3; ++w) {
        check(ends[w].elapsed == static_cast<std::int64_t>(walls[w]) * (ends[w].calls - 1) &&
                  ends[w].step == walls[w],
              "measured: the timer of the manager keeps the measured step");
        check(ends[w].writes == ends[w].calls - 1,
              "measured: each call before the end writes the start value only");
    }
    const CountdownEnd paused = runCountdown(40000, 5, 0x3F800000, 0);
    check(paused.calls == ends[1].calls + 5 && paused.step == 40000,
          "measured: five paused calls move the end by five calls");
}

// ---------------------------------------------------------------- plan clock

// The lifted evo::math::SeedRandomNumberGenerator 0x0067A8BC (unit 003): the
// pointer of the generator from TOC + 0x4344, the high word r4 at +4, then
// the low word r3 at +0. The counters hold the calls of the run.
static unsigned seedCalls = 0;
static std::uint64_t seedR2 = 0, seedR3 = 0, seedR4 = 0;
void func_0067A8BC(ppu_context* ctx) {
    ++seedCalls;
    seedR2 = ctx->gpr[2];
    seedR3 = ctx->gpr[3];
    seedR4 = ctx->gpr[4];
    ctx->gpr[9] = vm_read32(ctx->gpr[2] + 0x4344);
    vm_write32(ctx->gpr[9] + 0x4, static_cast<std::uint32_t>(ctx->gpr[4]));
    vm_write32(ctx->gpr[9] + 0x0, static_cast<std::uint32_t>(ctx->gpr[3]));
}

// MS_RNG_PIN_AT_COUNTDOWN: the start call of a countdown seeds the generator
// with the constant of the time base pin, 79800000 (r3) and 0 (r4), through
// the lifted function with the TOC of the game. The TOC of the caller stays.
// The calls inside the countdown and at its end do not seed. The start of the
// next countdown seeds again. Without the switch the generator keeps its
// words.
static void checkRngPin(bool on) {
    constexpr std::uint64_t toc = 0xE8A6C0;
    constexpr std::uint64_t generator = 0x20007000; // the pointer in TOC + 0x4344
    constexpr std::uint64_t foreignToc = 0x30000000;
    store<4>(toc + 0x4344, static_cast<std::uint32_t>(generator));
    store<4>(generator, 0x11);
    store<4>(generator + 4, 0x22);
    resetCountdown(40000);
    store<1>(flowTimerPaused, 0);
    endAtDifference = 0;
    ppu_context context{};
    context.gpr[2] = foreignToc;
    context.gpr[3] = object;
    context.gpr[9] = 0x55;
    motorstorm_countdown_time(&context); // the start call
    check(load<4>(state) == 13, "rng pin: the first call is the start call");
    check(seedCalls == (on ? 1u : 0u), "rng pin: one call at the start call with the switch, none without");
    check(context.gpr[2] == foreignToc, "rng pin: the TOC of the caller stays");
    check(load<4>(generator) == (on ? 79800000u : 0x11u) &&
              load<4>(generator + 4) == (on ? 0u : 0x22u),
          "rng pin: the generator holds the seed of the pin with the switch, its words without");
    check(context.gpr[3] == object && context.gpr[4] == 0 && context.gpr[9] == 0x55,
          "rng pin: r3, r4 and r9 of the caller stay after the call");
    if (on)
        check(seedR2 == toc && seedR3 == 79800000 && seedR4 == 0,
              "rng pin: the lifted function gets the TOC of the game, the low word in r3 and 0 in r4");
    motorstorm_countdown_time(&context); // inside the countdown
    nextState = 14;
    motorstorm_countdown_time(&context); // the end
    nextState = 0;
    check(load<4>(state) == 14, "rng pin: the third call ends the countdown");
    check(seedCalls == (on ? 1u : 0u), "rng pin: the calls inside the countdown and at its end do not seed");
    resetCountdown(40000);
    motorstorm_countdown_time(&context); // the start call of the next race
    check(seedCalls == (on ? 2u : 0u), "rng pin: the start of the next countdown seeds again");
    std::printf("rng pin %s: %u call(s), generator %08X %08X, toc %016llX\n", on ? "on" : "off",
                seedCalls, static_cast<unsigned>(load<4>(generator + 4)),
                static_cast<unsigned>(load<4>(generator)),
                static_cast<unsigned long long>(context.gpr[2]));
}

// The clock of PAD_SCRIPT_CLOCK=plan (motorstorm_plan_clock). A frame runs
// in the order of the game: the frame wrapper plans, the game flow update
// runs, then the Havok entry runs the plan of the frame before and counts
// the fidelity ticks (the fidelity log of vehicle_step_log.cpp). The clock
// is read at two poll points of each frame: before the plan (a) and after
// the Havok entry (b). The run: three menu frames, a countdown of six
// ticks, two race frames, then a restart with its countdown.
struct PlanReading {
    bool off;
    long long f, r, k, c;
};
static std::vector<PlanReading> readings;

static void planClockRead() {
    plan_clock state{};
    if (motorstorm_plan_clock(&state) != 0) {
        readings.push_back(PlanReading{true, 0, 0, 0, 0});
        return;
    }
    readings.push_back(PlanReading{false, state.frame, state.race, state.race_tick,
                                   state.countdown_tick});
}

static void printPlanReading(unsigned frame, const char *point, const PlanReading &reading) {
    if (reading.off)
        std::printf("plan frame %u %s: off\n", frame, point);
    else
        std::printf("plan frame %u %s: f=%lld r=%lld k=%lld c=%lld\n", frame, point, reading.f,
                    reading.r, reading.k, reading.c);
}

static bool sameReading(const PlanReading &reading, long long f, long long r, long long k,
                        long long c) {
    return !reading.off && reading.f == f && reading.r == r && reading.k == k && reading.c == c;
}

// The wall time of one frame of the plan clock run. The variants 0, 1, 3 and 4
// take 33333 us: one tick for the pattern. Variant 2, the measured plan,
// takes 70000 us on the first frame of each countdown (two ticks) and 25000
// us on each other frame (no tick or one tick).
static std::uint32_t planClockWallUs(unsigned variant, unsigned frame) {
    if (variant != 2) return 33333;
    return frame == 4 || frame == 13 ? 70000 : 25000;
}

// variant 0: the pattern of the list and the fidelity log. 1: no fidelity
// log. 2: the measured plan (no pattern) and the fidelity log. 3:
// MS_FRAME_TIME=0. 4: MS_FRAME_TICKS=0: the frame wrapper plans no frame.
// The clock is on from the first planned frame in the variants 0 and 2, and
// is off in the other three.
static void checkPlanClock(unsigned variant) {
    resetPatternClock();
    takePlanInCall = false; // the Havok entry runs after the game flow update
    endAtDifference = 0;
    store<4>(state, 14); // a menu: no countdown
    store<1>(flowTimerPaused, 0);
    readings.clear();
    planTicks.clear();
    const bool count = variant == 0 || variant == 2; // the fidelity log counts the ticks
    unsigned frame = 0;
    const auto runFrame = [&] {
        ++frame;
        fakeTime += std::chrono::microseconds(planClockWallUs(variant, frame));
        planClockRead();
        callApplication();
        planTicks.push_back(physics_clock::clock().plan.ticks); // the plan of the frame
        callFlow();
        const auto plan = physics_clock::takePrevious(); // the plan of the frame before
        if (count)
            for (unsigned n = 0; n != plan.ticks; ++n)
                physics_clock::fidelityTick().fetch_add(1);
        planClockRead();
    };
    for (unsigned n = 0; n != 3; ++n) runFrame(); // the menu
    for (unsigned race = 1; race != 3; ++race) {
        resetCountdown(33333);
        store<1>(flowTimerPaused, 0);
        store<4>(state, 12);
        // Six frames in state 13. The reader 0x392EB4 sees the difference of
        // the call before. The timer of the fake manager steps 33333 us per
        // call, with the pattern (planTime) and with the measured plan (the
        // step of resetCountdown), so the wrapper writes a difference of 1,
        // 3, 5, 7, 9 and 11: the seventh frame sees 11. Without the wrappers
        // (MS_FRAME_TIME=0) the start value stays the counter: the difference
        // grows by one.
        endAtDifference = variant == 3 ? 6 : 10;
        for (unsigned n = 0; n != (race == 1 ? 9u : 7u); ++n)
            runFrame(); // the countdown, then race frames: two, then one
        check(load<4>(state) == 14, "plan clock: the seventh frame ends the countdown");
    }
    for (unsigned n = 0; n != readings.size(); ++n)
        printPlanReading(n / 2 + 1, n % 2 ? "b" : "a", readings[n]);
    std::printf("plan clock variant %u: %u frames, %zu readings", variant, frame, readings.size());
    if (variant == 2)
        for (const unsigned ticks : planTicks) std::printf(" %u", ticks);
    std::printf("\n");
    check(readings.size() == 38 && planTicks.size() == 19,
          "plan clock: two readings and one plan for each of the 19 frames");
    if (readings.size() != 38 || planTicks.size() != 19) return;
    // The readings after the Havok entry of each frame: the frame of the
    // plan, the race, the tick of the race and the tick of the countdown.
    // Frames 1 to 3 are the menu. The first countdown starts in frame 4 and
    // ends in frame 10; the second countdown starts in frame 13.
    // The pattern plans one tick in each frame: the Havok entry of the start
    // frame counts the first tick of the countdown, and GO is tick 1.
    const long long expectedPattern[19][4] = {
        {1, 0, -1, -1}, {2, 0, -1, -1}, {3, 0, -1, -1},
        {4, 1, -1, 1}, {5, 1, -1, 2}, {6, 1, -1, 3}, {7, 1, -1, 4}, {8, 1, -1, 5}, {9, 1, -1, 6},
        {10, 1, 1, -1}, {11, 1, 2, -1}, {12, 1, 3, -1},
        {13, 2, -1, 1}, {14, 2, -1, 2}, {15, 2, -1, 3}, {16, 2, -1, 4}, {17, 2, -1, 5},
        {18, 2, -1, 6}, {19, 2, 1, -1}};
    // The measured plan: the plan of each frame, and the readings after the
    // Havok entry of each frame. The first frame plans no tick and still
    // turns the clock on. The start frame of a countdown plans two ticks and
    // counts one. The frame after it counts two: c moves from 1 to 3. A frame
    // without a tick holds c and k. The GO frame counts the tick of the frame
    // before.
    const unsigned expectedMeasuredPlan[19] = {0, 1, 1, 2, 1, 0, 1, 1, 1, 0, 1, 1, 2, 1, 0, 1, 1, 1, 0};
    const long long expectedMeasured[19][4] = {
        {1, 0, -1, -1}, {2, 0, -1, -1}, {3, 0, -1, -1},
        {4, 1, -1, 1}, {5, 1, -1, 3}, {6, 1, -1, 4}, {7, 1, -1, 4}, {8, 1, -1, 5}, {9, 1, -1, 6},
        {10, 1, 1, -1}, {11, 1, 1, -1}, {12, 1, 2, -1},
        {13, 2, -1, 1}, {14, 2, -1, 3}, {15, 2, -1, 4}, {16, 2, -1, 4}, {17, 2, -1, 5},
        {18, 2, -1, 6}, {19, 2, 1, -1}};
    if (variant == 0 || variant == 2) {
        for (unsigned n = 0; n != 19; ++n)
            check(planTicks[n] == (variant == 0 ? 1u : expectedMeasuredPlan[n]),
                  "plan clock: the plan of each frame: one tick with the pattern, none, one or two "
                  "with the measured plan");
    }
    if (variant != 0 && variant != 2) {
        for (unsigned n = 0; n != 38; ++n)
            check(readings[n].off,
                  "plan clock: the clock is off without the log, without the wrappers and without "
                  "a plan of the frames");
        return;
    }
    const bool pattern = variant == 0;
    const auto &expected = pattern ? expectedPattern : expectedMeasured;
    check(readings[0].off, pattern ? "plan clock: the clock is off before the first plan of the list"
                                   : "plan clock measured: the clock is off before the first planned frame");
    for (unsigned n = 1; n != 19; ++n) {
        const PlanReading &b = readings[2 * n + 1];
        const PlanReading &a = readings[2 * n];
        check(sameReading(b, expected[n][0], expected[n][1], expected[n][2], expected[n][3]),
              pattern ? "plan clock: the reading after the Havok entry of the frame"
                      : "plan clock measured: the reading after the Havok entry of the frame");
        check(sameReading(a, expected[n - 1][0], expected[n - 1][1], expected[n - 1][2],
                          expected[n - 1][3]),
              pattern ? "plan clock: the reading before the plan equals the reading after the frame before"
                      : "plan clock measured: the reading before the plan equals the reading after the "
                        "frame before");
    }
}
static int runFixture(int argc, char **argv) {
    const bool scale = !std::strcmp(argv[1], "scale");
    const bool t1 = !std::strcmp(argv[1], "t1-log") || !std::strcmp(argv[1], "t1-log-original") ||
                    !std::strcmp(argv[1], "t1-no-log") || !std::strcmp(argv[1], "t1-pace-log");
    const bool grid = !std::strcmp(argv[1], "grid-60") || !std::strcmp(argv[1], "grid-240") ||
                      !std::strcmp(argv[1], "grid-240-log") || !std::strcmp(argv[1], "grid-invalid") ||
                      !std::strcmp(argv[1], "grid-invalid-preset");
    const bool needCapture = t1 || grid || !std::strcmp(argv[1], "substeps-log") ||
                             !std::strcmp(argv[1], "dynamic-fps");
    check(argc == (needCapture ? 3 : scale ? 10 : 2),
          "fixture arguments");
    if (!std::strcmp(argv[1], "countdown"))
        checkCountdown();
    else if (!std::strcmp(argv[1], "transitions"))
        checkTransitions();
    else if (!std::strcmp(argv[1], "frame-time"))
        checkFrameTime();
    else if (!std::strcmp(argv[1], "scale"))
        checkScale(argv);
    else if (!std::strcmp(argv[1], "world-clock"))
        checkWorldClock();
    else if (!std::strcmp(argv[1], "whole-ticks") || !std::strcmp(argv[1], "whole-ticks-one"))
        checkWholeTicks(RateMode::Skip);
    else if (!std::strcmp(argv[1], "whole-ticks-slowmo"))
        checkWholeTicks(RateMode::Scaled);
    else if (!std::strcmp(argv[1], "whole-ticks-slowmo-off"))
        checkWholeTicks(RateMode::Full);
    else if (!std::strcmp(argv[1], "step"))
        checkStepMode();
    else if (!std::strcmp(argv[1], "original"))
        checkOriginal();
    else if (!std::strcmp(argv[1], "t1-log"))
        checkT1Log(true, true, argv[2]);
    else if (!std::strcmp(argv[1], "t1-log-original"))
        checkT1Log(false, true, argv[2]);
    else if (!std::strcmp(argv[1], "t1-no-log"))
        checkT1Log(true, false, argv[2]);
    else if (!std::strcmp(argv[1], "t1-pace-log"))
        checkT1PaceLog(argv[2]);
    else if (!std::strcmp(argv[1], "fixed-step"))
        checkFixedStep();
    else if (!std::strcmp(argv[1], "fixed-step-slowmo"))
        checkFixedStep();
    else if (!std::strcmp(argv[1], "grid-60"))
        checkGrid(60, argv[2]);
    else if (!std::strcmp(argv[1], "grid-240"))
        checkGrid(240, argv[2]);
    else if (!std::strcmp(argv[1], "grid-240-log"))
        checkGridLog(argv[2]);
    else if (!std::strcmp(argv[1], "grid-invalid") || !std::strcmp(argv[1], "grid-invalid-preset"))
        checkGridInvalid(argv[2]);
    else if (!std::strcmp(argv[1], "substeps"))
        checkSubsteps(true);
    else if (!std::strcmp(argv[1], "substeps-off"))
        checkSubsteps(false);
    else if (!std::strcmp(argv[1], "substeps-log"))
        checkSubstepsLog(argv[2]);
    else if (!std::strcmp(argv[1], "substep-uncap"))
        checkSubstepUncap(true);
    else if (!std::strcmp(argv[1], "substep-uncap-off"))
        checkSubstepUncap(false);
    else if (!std::strcmp(argv[1], "dynamic-fps"))
        checkDynamicFps(argv[2]);
    else if (!std::strcmp(argv[1], "dynamic-fps-fixed-60"))
        checkDynamicFpsFixed60();
    else if (!std::strcmp(argv[1], "countdown-pattern"))
        checkCountdownPattern();
    else if (!std::strcmp(argv[1], "countdown-pattern-list"))
        checkCountdownPatternList();
    else if (!std::strcmp(argv[1], "countdown-measured"))
        checkCountdownMeasured();
    else if (!std::strcmp(argv[1], "plan-clock"))
        checkPlanClock(0);
    else if (!std::strcmp(argv[1], "plan-clock-log-off"))
        checkPlanClock(1);
    else if (!std::strcmp(argv[1], "plan-clock-measured"))
        checkPlanClock(2);
    else if (!std::strcmp(argv[1], "plan-clock-base"))
        checkPlanClock(3);
    else if (!std::strcmp(argv[1], "plan-clock-no-plan"))
        checkPlanClock(4);
    else if (!std::strcmp(argv[1], "rng-pin"))
        checkRngPin(true);
    else if (!std::strcmp(argv[1], "rng-pin-off"))
        checkRngPin(false);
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
