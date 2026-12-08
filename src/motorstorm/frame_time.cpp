// DT4 of issue #341 at run time: the main game timer steps with the measured time.
// DT5: the race countdown and the 1/60 s UI step follow measured time.
// DT6 scales the UI step by the fixed step of the time mode of the main timer.
// Guest addresses are those of the debug ELF with TOC 0xE8A6C0.
#include "ppu_recomp.h"
#include <algorithm>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <stdexcept>
#include <thread>
#if defined(_WIN32) && !defined(MOTORSTORM_FRAME_TIME_FIXTURE)
/* High-resolution waitable timer of the frame pacing. */
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#endif

void game_original_game_flow_update(ppu_context*);
void game_original_application_processing(ppu_context*);

#ifdef MOTORSTORM_FRAME_TIME_FIXTURE
// scripts/check_frame_time.py compiles this file with the clock of its fixture.
// The fixture advances its clock by each wait.
std::chrono::steady_clock::time_point motorstorm_frame_time_fixture_now();
void motorstorm_frame_time_fixture_wait(std::int64_t us);
#endif

namespace {
// MS_FRAME_TIME=0 selects the base arm of the A/B test: each wrapper calls only
// the original. An unset value or 1 enables the wrappers.
bool enabled() {
    static const bool value = [] {
        const char* mode = std::getenv("MS_FRAME_TIME");
        if (mode && std::strcmp(mode, "0") && std::strcmp(mode, "1"))
            throw std::runtime_error("MS_FRAME_TIME must be 0 or 1");
        return !mode || std::strcmp(mode, "0") != 0;
    }();
    return value;
}

// MS_FIXED_STEP=0 returns to the measured step of DT4/DT5/DT6. An unset value
// or 1 enables the fixed 1/60 s step with an accumulator for the main timer T1.
bool fixedStepEnabled() {
    static const bool value = [] {
        const char* mode = std::getenv("MS_FIXED_STEP");
        if (mode && std::strcmp(mode, "0") && std::strcmp(mode, "1"))
            throw std::runtime_error("MS_FIXED_STEP must be 0 or 1");
        return !mode || std::strcmp(mode, "0") != 0;
    }();
    return value;
}

// MS_FRAME_TIME_LOG=1 prints the rate of the main game timer T1 against the
// wall clock once per second. An unset value or 0 prints nothing. The log
// reads guest memory and writes none. It also runs with MS_FRAME_TIME=0.
bool logging() {
    static const bool value = [] {
        const char* mode = std::getenv("MS_FRAME_TIME_LOG");
        if (mode && std::strcmp(mode, "0") && std::strcmp(mode, "1"))
            throw std::runtime_error("MS_FRAME_TIME_LOG must be 0 or 1");
        return mode && std::strcmp(mode, "0") != 0;
    }();
    return value;
}

std::chrono::steady_clock::time_point hostTime() {
#ifdef MOTORSTORM_FRAME_TIME_FIXTURE
    return motorstorm_frame_time_fixture_now();
#else
    return std::chrono::steady_clock::now();
#endif
}

// Microseconds that the frame pacing waited on this thread.
thread_local std::int64_t pacedUs = 0;

// Waits for the given microseconds of the steady clock. Most of the wait
// sleeps. The last half millisecond spins, so that the frame does not end late.
void waitMicroseconds(std::int64_t us) {
    pacedUs += us;
#ifdef MOTORSTORM_FRAME_TIME_FIXTURE
    motorstorm_frame_time_fixture_wait(us);
#else
    const auto target = std::chrono::steady_clock::now() + std::chrono::microseconds(us);
    constexpr std::int64_t kSpinUs = 500;
    if (us > kSpinUs) {
        const auto sleepUs = static_cast<std::int64_t>(us - kSpinUs);
#if defined(_WIN32)
        // The high-resolution waitable timer of the frame clock in src/main.cpp.
        // Sleep() and std::this_thread::sleep_for round up to the scheduler
        // tick of 15.6 ms.
        static const HANDLE timer = [] {
            return CreateWaitableTimerExW(nullptr, nullptr,
                                          0x00000002 /* CREATE_WAITABLE_TIMER_HIGH_RESOLUTION */,
                                          TIMER_ALL_ACCESS);
        }();
        LARGE_INTEGER due;
        due.QuadPart = -sleepUs * 10; // Relative time in units of 100 ns.
        if (!timer || !SetWaitableTimer(timer, &due, 0, nullptr, nullptr, FALSE))
            std::this_thread::sleep_for(std::chrono::microseconds(sleepUs));
        else
            WaitForSingleObject(timer, INFINITE);
#else
        std::this_thread::sleep_for(std::chrono::microseconds(sleepUs));
#endif
    }
    while (std::chrono::steady_clock::now() < target) {
    }
#endif
}

// GAMEFLOWMANAGER fields (onMsgUpdate 0x390BD4). State 12 stores the frame
// counter +0x70 in +0x8C (0x391DD4). The readers 0x392EB4, 0x38FC5C and 0x38CAD0
// compute counter - start value. The wrapper sets that difference from the
// measured timer total, so each reader keeps its code.
constexpr std::uint32_t kState = 0x68u;
constexpr std::uint32_t kTimerTotal = 0x38u; // Timer + 0x08, measured microseconds.
constexpr std::uint32_t kFrameCounter = 0x70u;
constexpr std::uint32_t kCountdownStart = 0x8Cu;
constexpr std::uint64_t kCountdownSecsAddress = 0x10064124u; // GameFlow_CountDown321Secs
constexpr std::uint64_t kCountdownTicksAddress = 0x1013A634u; // GameFlow_Countdown321Ticks
constexpr std::uint32_t kStateLoad = 12u;
constexpr std::uint32_t kStateCountdown = 13u;

std::int64_t countdownStartUs = 0;
std::int64_t countdownFrames = 0;
std::chrono::steady_clock::time_point countdownStartHost{};
bool countdownActive = false;

// The main game timer T1. ApplicationProcessing 0x11238 reads g_pGlobalVars
// through its TOC slot (0x11274) and steps GlobalVars + 0x50 (0x112D4).
// Timer::Step 0x673704 stores the step of the call in Timer + 0x10: 64 bit,
// microseconds (0x67380C).
constexpr std::uint64_t kGlobalVarsPointerSlot = 0xE829CCu; // TOC 0xE8A6C0 - 0x7CF4
constexpr std::uint32_t kMainTimer = 0x50u;
constexpr std::uint32_t kTimerStep = 0x10u;
constexpr std::uint32_t kTimerPaused = 0x1Cu;

// Fixed 1/60 s simulation step (rounded from 1,000,000 / 60 us) and per-frame
// step cap to prevent a spiral of steps after a stall.
constexpr std::int64_t kFixedStepUs = 16667;
constexpr std::int64_t kMaxFixedSteps = 4;

// One line for each second of the thread that calls the frame function: wall
// microseconds, the sum of the T1 steps, the number of calls, the fixed-step
// count, the dropped microseconds and the microseconds of the frame pacing.
// The first line comes after the first full second.
void logMainTimer(std::int64_t frameSteps, std::int64_t frameDroppedUs) {
    static thread_local std::chrono::steady_clock::time_point lineStart{};
    static thread_local std::int64_t t1Us = 0;
    static thread_local std::int64_t calls = 0;
    static thread_local std::int64_t steps = 0;
    static thread_local std::int64_t droppedUs = 0;
    static thread_local std::int64_t pacedTotal = 0;
    const auto globals = vm_read32(vm_read32(kGlobalVarsPointerSlot));
    t1Us += static_cast<std::int64_t>(vm_read64(globals + kMainTimer + kTimerStep));
    ++calls;
    steps += frameSteps;
    droppedUs += frameDroppedUs;
    pacedTotal += pacedUs;
    pacedUs = 0;
    const auto now = hostTime();
    if (calls == 1)
        lineStart = now;
    if (now - lineStart < std::chrono::seconds(1))
        return;
    const auto wall =
        std::chrono::duration_cast<std::chrono::microseconds>(now - lineStart).count();
    std::fprintf(stderr,
                 "[dt5] t1 wall_us=%lld t1_us=%lld frames=%lld steps=%lld dropped_us=%lld pace_us=%lld\n",
                 static_cast<long long>(wall), static_cast<long long>(t1Us),
                 static_cast<long long>(calls), static_cast<long long>(steps),
                 static_cast<long long>(droppedUs), static_cast<long long>(pacedTotal));
    lineStart = now;
    t1Us = 0;
    calls = 0;
    steps = 0;
    droppedUs = 0;
    pacedTotal = 0;
}

// The 1/60 s words of evo::Ticker::update (0x3EB098), evo::GuiWidget::updateTime
// (0x57C9C8), evo::GuiBack::process (0x57C460), dlc::GuiWidget::updateTime
// (0x2CAA70) and dlc::GuiBack::process (0x2E46C8). No other instruction with
// the TOC as base register reaches one of the five words.
constexpr std::uint32_t kFrameTimeWords[] = {0xE8A248u, 0xE8D144u, 0xE8D13Cu,
                                             0xE88010u, 0xE88348u};
// The five readers add the word to a clock, or subtract speed * word, for each
// call. Their step for each second is word / baseline. The word
// kTickerStepBits * frame / baseline gives the step of the console in each
// state, where baseline is the fixed frame time of that state.
constexpr std::uint32_t kTickerStepBits = 0x3C888889u; // the five words of the ELF
// Timer + 0x18 holds the TimeMode of a timer. TimeMode::updateValues 0x672CC8
// stores the fixed step in TimeMode + 0x00, in microseconds: fixed step count
// x 1,000,000 / refresh rate. The value does not depend on the step mode. It
// is 16,666 us at one step of 60 Hz, 33,333 us at two steps (the vehicle
// preview) and in the frames of ProgressUpdate (refresh 30).
constexpr std::uint32_t kTimerMode = 0x18u;
constexpr std::uint32_t kTimeModeStep = 0x00u;

// TimeMode + 0x1C holds the step mode, 32 bit. The constructor TimeMode::TimeMode
// 0x673134 stores it with stw. Timer::Step reads it with lwz at 0x673768. Step
// mode 0 gives the fixed step of the mode for each call. Another value gives time
// rate x (system time - system time of the last call). The DT4 table (#429) sets
// step mode 1 in the three fixed modes that T1 gets. A PPU tree that was
// generated before that table has step mode 0 there.
constexpr std::uint32_t kTimeModeStepMode = 0x1Cu;
constexpr std::uint32_t kStepModeFixed = 0u;
constexpr std::uint32_t kStepModeMeasured = 1u;

// HavokUpdate 0x4F0C50 stops its frame time at this value (GOT 0xE8C0D0).
constexpr std::uint32_t kFrameClampBits = 0x3D50456Cu;
static_assert(sizeof(float) == sizeof(std::uint32_t), "float32 holds the guest step");

// The time mode of T1, or 0: g_pGlobalVars is 0, or T1 holds no mode. The frame
// function tests g_pGlobalVars in the same way (0x1127C).
std::uint32_t mainTimerMode() {
    const auto globals = vm_read32(vm_read32(kGlobalVarsPointerSlot));
    return globals ? vm_read32(globals + kMainTimer + kTimerMode) : 0u;
}

// Microseconds in double, then one rounding to float: the form of
// Time::GetSeconds 0x67173C. A frame that equals the baseline gives equal
// floats, so the word is the guest constant.
void writeFrameWords(std::int64_t frameUs, std::uint32_t mode) {
    float clamp = 0.0f, step = 0.0f;
    std::memcpy(&clamp, &kFrameClampBits, sizeof(clamp));
    std::memcpy(&step, &kTickerStepBits, sizeof(step));
    const float frame =
        std::min(static_cast<float>(static_cast<double>(frameUs) * 1e-6), clamp);
    const auto baselineUs = static_cast<std::int64_t>(vm_read64(mode + kTimeModeStep));
    const float baseline = static_cast<float>(static_cast<double>(baselineUs) * 1e-6);
    const float seconds = step * (frame / baseline);
    std::uint32_t bits = 0;
    std::memcpy(&bits, &seconds, sizeof(bits));
    for (const auto word : kFrameTimeWords) vm_write32(word, bits);
}

// DT4 at run time, before the original steps T1 at 0x112DC: one store when the
// step mode of the mode is not 1. The fixed step count (TimeMode + 0x18) keeps
// its value.
void forceMeasuredStep(std::uint32_t mode) {
    if (vm_read32(mode + kTimeModeStepMode) != kStepModeMeasured)
        vm_write32(mode + kTimeModeStepMode, kStepModeMeasured);
}
}

void motorstorm_countdown_time(ppu_context* context) {
    if (!enabled()) {
        game_original_game_flow_update(context);
        return;
    }
    const auto self = static_cast<std::uint32_t>(context->gpr[3]);
    const auto before = vm_read32(self + kState);
    game_original_game_flow_update(context);
    const auto after = vm_read32(self + kState);
    if (before == kStateLoad && after == kStateCountdown) {
        countdownStartUs = static_cast<std::int64_t>(vm_read64(self + kTimerTotal));
        countdownStartHost = hostTime();
        countdownFrames = 0;
        countdownActive = true;
        std::fprintf(stderr, "[dt5] countdown start gfm=0x%08X ticks=%d\n", self,
                     static_cast<int>(vm_read32(kCountdownTicksAddress)));
    }
    if (!countdownActive) return;
    if (after != kStateCountdown) {
        countdownActive = false;
        const auto ms = std::chrono::duration_cast<std::chrono::milliseconds>(
            hostTime() - countdownStartHost).count();
        std::fprintf(stderr, "[dt5] countdown end frames=%lld us=%lld wall_ms=%lld\n",
                     static_cast<long long>(countdownFrames),
                     static_cast<long long>(static_cast<std::int64_t>(vm_read64(self + kTimerTotal)) - countdownStartUs),
                     static_cast<long long>(ms));
        return;
    }
    const auto ticks = static_cast<std::int64_t>(static_cast<std::int32_t>(vm_read32(kCountdownTicksAddress)));
    const auto secs = static_cast<std::int64_t>(static_cast<std::int32_t>(vm_read32(kCountdownSecsAddress)));
    const auto elapsed = static_cast<std::int64_t>(vm_read64(self + kTimerTotal)) - countdownStartUs;
    // The difference is 1 on the start frame, as in the guest code. It increases
    // by one for each 1/60 s of measured time: the digit is 3, never 4.
    const std::int64_t frames = 1 + elapsed * ticks / (secs * 1000000);
    vm_write32(self + kCountdownStart,
               vm_read32(self + kFrameCounter) - static_cast<std::uint32_t>(frames));
    ++countdownFrames;
}

void motorstorm_frame_time(ppu_context* context) {
    const bool log = logging();
    if (!enabled()) {
        game_original_application_processing(context);
        if (log)
            logMainTimer(0, 0);
        return;
    }
    // The time mode of T1, or 0 when the game holds no GlobalVars or T1 holds
    // no mode. The original tests the pointer too: the wrapper stores nothing.
    const auto mode = mainTimerMode();
    if (!mode) {
        game_original_application_processing(context);
        if (log)
            logMainTimer(0, 0);
        return;
    }
    // One step for each call of the frame function on this thread. The first call
    // of a thread has no earlier time, so it stores no ticker word. The host
    // clock is used because SetGamePause 0x38DD88 pauses the game timer T1: a
    // step from the delta of T1 is 0 in the pause menu, and the ticker stops.
    static thread_local std::chrono::steady_clock::time_point last{};
    static thread_local bool lastValid = false;
    static thread_local std::int64_t accumulatorUs = 0;
    const auto now = hostTime();
    if (!fixedStepEnabled()) {
        if (lastValid) {
            const auto frameUs =
                std::chrono::duration_cast<std::chrono::microseconds>(now - last).count();
            writeFrameWords(frameUs, mode);
        }
        last = now;
        lastValid = true;
        forceMeasuredStep(mode);
        game_original_application_processing(context);
        if (log)
            logMainTimer(0, 0);
        return;
    }
    const auto globals = vm_read32(vm_read32(kGlobalVarsPointerSlot));
    const bool paused = vm_read8(globals + kMainTimer + kTimerPaused) != 0;
    if (paused) {
        accumulatorUs = 0;
        if (lastValid) {
            const auto frameUs =
                std::chrono::duration_cast<std::chrono::microseconds>(now - last).count();
            writeFrameWords(frameUs, mode);
        }
        last = now;
        lastValid = true;
        game_original_application_processing(context);
        if (log)
            logMainTimer(0, 0);
        return;
    }
    std::int64_t steps = 1;
    std::int64_t droppedUs = 0;
    // A frame with one step ends no earlier than one step of wall time.
    bool pacing = false;
    if (lastValid) {
        const auto frameUs = std::max<std::int64_t>(
            0, std::chrono::duration_cast<std::chrono::microseconds>(now - last).count());
        accumulatorUs += frameUs;
        const std::int64_t rawSteps =
            (accumulatorUs >= 0) ? (accumulatorUs + kFixedStepUs / 2) / kFixedStepUs : 0;
        if (rawSteps > kMaxFixedSteps) {
            steps = kMaxFixedSteps;
            droppedUs = accumulatorUs - steps * kFixedStepUs;
            accumulatorUs = 0;
        } else {
            steps = std::max<std::int64_t>(1, rawSteps);
            accumulatorUs -= steps * kFixedStepUs;
            pacing = steps == 1 && accumulatorUs < 0;
        }
        writeFrameWords(steps * kFixedStepUs, mode);
    }
    last = now;
    lastValid = true;
    const auto savedModeStep = vm_read64(mode + kTimeModeStep);
    if (vm_read32(mode + kTimeModeStepMode) != kStepModeFixed)
        vm_write32(mode + kTimeModeStepMode, kStepModeFixed);
    vm_write64(mode + kTimeModeStep, static_cast<std::uint64_t>(steps * kFixedStepUs));
    game_original_application_processing(context);
    vm_write64(mode + kTimeModeStep, savedModeStep);
    // Frame pacing at the end of a 1-step frame. Account for the wall time
    // spent inside ApplicationProcessing so we wait only the remaining part
    // of the 1/60 s step, never a full step on top of the frame's own work.
    if (pacing) {
        const auto workUs = std::max<std::int64_t>(
            0, std::chrono::duration_cast<std::chrono::microseconds>(hostTime() - now).count());
        const auto waitUs = -accumulatorUs - workUs;
        if (waitUs > 0) {
            waitMicroseconds(waitUs);
            accumulatorUs = 0;
            last = hostTime();
        }
    }
    if (log)
        logMainTimer(steps, droppedUs);
}
