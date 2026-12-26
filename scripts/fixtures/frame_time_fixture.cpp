#include "ppu_recomp.h"
#include "chosen_step.h"
#include "step_smooth.h"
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
static std::int64_t appWorkUs = 0;
// The chosen step in the frame.
static chosen_step::Step chosenSeen;
void game_original_application_processing(ppu_context *) {
    ++appCalls;
    chosenSeen = chosen_step::current();
    if (appWorkUs > 0)
        fakeTime += std::chrono::microseconds(appWorkUs);
    // ApplicationProcessing 0x11274 to 0x112DC: g_pGlobalVars through its TOC
    // slot, a null test, then Timer::Step on T1. Timer::Step reads the step
    // mode at 0x673768: 0 gives the fixed step of the mode, another value
    // gives the measured time.
    const std::uint64_t vars = load<4>(globalVarsPointer);
    const std::uint64_t currentMode = vars ? load<4>(mainTimerMode) : 0;
    if (stepMainTimer && currentMode) {
        const std::uint64_t step = load<1>(mainTimerPaused) ? 0
                                 : (load<4>(currentMode + 0x1C) ? t1StepUs : load<8>(currentMode));
        store<8>(mainTimerStep, step);
        store<8>(mainTimerTotal, load<8>(mainTimerTotal) + step);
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
    // 60 wall steps of 16667 us and 61 calls with one T1 step each.
    const char *fixedEnv = std::getenv("MS_FIXED_STEP");
    const bool fixedOn = words && fixedEnv && std::strcmp(fixedEnv, "1") == 0;
    const std::string line = "[dt5] t1 wall_us=" + std::to_string(60 * 16667) + " t1_us=" +
                             std::to_string(61 * 16667) + " frames=61 steps=" +
                             std::to_string(fixedOn ? 61 : 0) + " dropped_us=0 pace_us=0 substep_k=- tid=N\n";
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
        check(fixedOn || writes == 121 * 8, "the log adds no write");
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
    const std::string line = "[dt5] t1 wall_us=1000020 t1_us=1016687 frames=61 steps=61 dropped_us=0 "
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

// MS_STEP_SMOOTH=1: T1 takes the even step of step_smooth::Smoother.
static void checkSmooth() {
    resetFrame(16667);
    stepMainTimer = true;
    callApplication();
    check(load<4>(modeStepMode) == 1 && !chosenSeen.mode, "smooth: the first call has no step");
    step_smooth::Smoother model;
    static const std::int64_t frames[] = {5700, 9100, 4800, 16000, 5700, 6100, 90000, 5700, 5700};
    std::int64_t wall = 0, before = static_cast<std::int64_t>(load<8>(mainTimerTotal)), step = 0;
    for (int i = 0; i < 90; ++i) {
        const std::int64_t us = frames[i % 9];
        fakeTime += std::chrono::microseconds(us);
        wall += us;
        step = model.next(us);
        callApplication();
        check(load<8>(mainTimerStep) == static_cast<std::uint64_t>(step), "smooth: T1 takes the even step");
        check(chosenSeen.mode == mode && chosenSeen.us == step, "smooth: the frame holds its step");
        check(!chosen_step::current().mode, "smooth: the step ends with the frame");
        check(decode(secondWords[0]) == secondsWord(static_cast<std::uint64_t>(step)) && oneSecondWord(),
              "smooth: the 1/30 s words hold the even step");
        check(load<8>(modeStep) == 16667 && load<4>(modeStepMode) == 1, "smooth: the mode of the game is back");
    }
    // The ten frames of 90 ms count as 50.847 ms each, like in HavokUpdate.
    const std::int64_t game = static_cast<std::int64_t>(load<8>(mainTimerTotal)) - before;
    check(std::llabs(game + 10 * (90000 - 50847) - wall) < 60000, "smooth: T1 keeps the time of the wall clock");
    // The time rate of the death cam.
    store<4>(mode + 0x14, 0x3F000000u);
    fakeTime += std::chrono::microseconds(5700);
    step = model.next(5700);
    callApplication();
    check(load<8>(mainTimerStep) == static_cast<std::uint64_t>(step / 2) && chosenSeen.us == step,
          "smooth: T1 steps by half at the time rate 0.5");
    store<4>(mode + 0x14, 0x3F800000u);
    // A pause of 3 s: T1 stands, and the first step after it has the usual length.
    store<1>(mainTimerPaused, 1);
    for (int i = 0; i < 3; ++i) {
        fakeTime += std::chrono::microseconds(1000000);
        callApplication();
        check(load<8>(mainTimerStep) == 0, "smooth: T1 stands in a pause");
        check(chosenSeen.us == model.hold(), "smooth: a pause holds the mean step");
    }
    store<1>(mainTimerPaused, 0);
    fakeTime += std::chrono::microseconds(5700);
    step = model.next(5700);
    callApplication();
    check(load<8>(mainTimerStep) == static_cast<std::uint64_t>(step), "smooth: the pause takes no game time");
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
    // The line holds the first call too. Each capped frame drops
    // 100000 - 12 x 4167 = 49996 us.
    check(captureText(capture) ==
              "[dt5] t1 wall_us=1000000 t1_us=504207 frames=11 steps=121 dropped_us=499960 "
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

// The share of the forces of the wheels that reaches the body in a half step:
// the first sub-step only probes the ground.
static double forceShare(std::uint32_t count) { return (count - 1.0) / count; }

// MS_VEHICLE_SUBSTEPS=all: the count 8 for each step up to the cap of the game
// (2 x 16.694 ms), also in slow motion. The body gets the 7/8 of the console.
static void checkSubstepsAll() {
    resetFrame(16666);
    store<4>(modeStepMode, 1);
    stepMainTimer = true;
    callApplication();
    check(!written.count(substepWord), "all sub-steps: the first call of a thread writes no word");
    struct Row {
        std::uint64_t frame;
        std::uint32_t rateBits;
        bool forced;
    };
    static const Row rows[] = {
        {4167, 0x3F800000u, true},   {5714, 0x3F800000u, true},   {8333, 0x3F800000u, true},
        {14000, 0x3F800000u, true},  {16667, 0x3F800000u, true},  {28000, 0x3F800000u, true},
        {33333, 0x3F800000u, true},  {33387, 0x3F800000u, true},  {33391, 0x3F800000u, false},
        {50000, 0x3F800000u, false}, {100000, 0x3F800000u, false}, {5714, 0x3E4CCCCDu, true},
        {50000, 0x3F000000u, true},
    };
    for (const auto &row : rows) {
        store<4>(mode + 0x14, row.rateBits);
        fakeTime += std::chrono::microseconds(row.frame);
        t1StepUs = row.frame;
        callApplication();
        const double rate = bitsFloat(row.rateBits);
        const auto t1Us = static_cast<std::uint64_t>(rate * static_cast<double>(row.frame));
        const std::string name = "all sub-steps, " + std::to_string(row.frame) + " us at the rate " + std::to_string(rate) + ": ";
        const std::uint32_t word = load<4>(substepWord);
        check(written.count(substepWord), (name + "the wrapper writes the word").c_str());
        check((word != substepConstant) == row.forced, (name + "forced or the constant of the ELF").c_str());
        check(forceShare(subStepCount(t1Us, bitsFloat(word))) == 7.0 / 8.0,
              (name + "the body gets 7/8 of the forces").c_str());
    }
    check(forceShare(subStepCount(5714, 479.2f)) == 0.5, "the constant of the ELF gives half of the forces at 175 fps");
    // A frame of no length (rate 0) writes no infinite multiplier.
    store<4>(mode + 0x14, 0);
    fakeTime += std::chrono::microseconds(5714);
    t1StepUs = 0;
    callApplication();
    check(load<4>(substepWord) == substepConstant, "all sub-steps: a step of 0 gets the constant of the ELF");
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
    const std::string forced = "[dt5] t1 wall_us=1000020 t1_us=1016687 frames=61 steps=0 dropped_us=0 "
                               "pace_us=0 substep_k=900 tid=N\n";
    check(captureText(capture) == forced, "sub-step log: the line holds substep_k=900");
    // The first call of a period starts the clock, so 32 calls cover 31 frames.
    for (unsigned n = 0; n < 32; ++n)
        call(33333);
    const std::string constant = "[dt5] t1 wall_us=1033323 t1_us=1066656 frames=32 steps=0 "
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
    check(text.find("steps=241 dropped_us=0 pace_us=0 substep_k=720") != std::string::npos,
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
    else if (!std::strcmp(argv[1], "smooth"))
        checkSmooth();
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
    else if (!std::strcmp(argv[1], "substeps-all"))
        checkSubstepsAll();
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
