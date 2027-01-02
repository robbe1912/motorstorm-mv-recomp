// DT4 of issue #341 at run time: the main game timer steps with the measured time.
// DT5: the race countdown and the 1/60 s UI step follow measured time.
// DT6 scales the UI step by the fixed step of the time mode of the main timer.
// Guest addresses are those of the debug ELF with TOC 0xE8A6C0.
#include "ppu_recomp.h"
#include "chosen_step.h"
#include "step_smooth.h"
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
#else
#include <functional>
#endif

void game_original_game_flow_update(ppu_context*);
void game_original_application_processing(ppu_context*);
#ifdef MOTORSTORM_LIST_WORKER
void list_worker_frame_start();
#endif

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

// MS_FIXED_STEP selects the fixed step of T1 from a grid.
struct FixedGrid {
    const char* names[2]; // The values of the switch that select the grid.
    std::int64_t stepUs;  // The fixed step, in microseconds.
    std::int64_t maxSteps; // The step cap of one frame.
    bool pacing; // A frame with one step waits for the end of the step.
};

// The step time and the step cap of each grid come from this table. The step is
// 1,000,000 / rate in microseconds, rounded.
constexpr FixedGrid kFixedGrids[] = {
    {{"1", "60"}, 16667, 4, true},
    {{"240", ""}, 4167, 12, false},
};

// MS_DYNAMIC_FPS=1 is a preset: grid 240, vehicle sub-steps 8 and vehicle
// sub-step uncap 1. An explicit MS_FIXED_STEP, MS_VEHICLE_SUBSTEPS or
// MS_VEHICLE_SUBSTEP_UNCAP keeps priority over the preset. Default 0 (off).
bool dynamicFps() {
    static const bool value = [] {
        const char* mode = std::getenv("MS_DYNAMIC_FPS");
        if (mode && std::strcmp(mode, "0") && std::strcmp(mode, "1"))
            throw std::runtime_error("MS_DYNAMIC_FPS must be 0 or 1");
        return mode && std::strcmp(mode, "0") != 0;
    }();
    return value;
}

// MS_FIXED_STEP=0 (default) uses the measured step of DT4/DT5/DT6. 1 and 60
// select the grid of 60 Hz. 240 selects the grid of 240 Hz. Another value is
// off, with one line in the log. Returns 0 when the fixed step is off.
// When unset and MS_DYNAMIC_FPS=1, selects the 240 Hz grid.
const FixedGrid* fixedGrid() {
    static const FixedGrid* value = [] {
        const char* mode = std::getenv("MS_FIXED_STEP");
        if (!mode)
            return dynamicFps() ? &kFixedGrids[1] : static_cast<const FixedGrid*>(nullptr);
        if (!std::strcmp(mode, "0"))
            return static_cast<const FixedGrid*>(nullptr);
        for (const auto& grid : kFixedGrids)
            for (const auto name : grid.names)
                if (*name && !std::strcmp(mode, name))
                    return &grid;
        std::fprintf(stderr,
                     "[dt5] MS_FIXED_STEP=%s is not 0, 1, 60 or 240: the fixed step is off\n",
                     mode);
        return static_cast<const FixedGrid*>(nullptr);
    }();
    return value;
}

// MS_VEHICLE_SUBSTEPS=8 sets the count of the vehicle sub-steps of each half
// step to the count of the console, for a step of T1 from 14 to 28 ms. The
// value all does so for each step up to the cap of the game. The default (unset
// or 0) writes no word. When unset, MS_DYNAMIC_FPS=1 selects the mode 8.
enum class Substeps { off, window, all };
Substeps vehicleSubstepMode() {
    static const Substeps value = [] {
        const char* mode = std::getenv("MS_VEHICLE_SUBSTEPS");
        if (!mode)
            return dynamicFps() ? Substeps::window : Substeps::off;
        if (!std::strcmp(mode, "0"))
            return Substeps::off;
        if (!std::strcmp(mode, "8"))
            return Substeps::window;
        if (!std::strcmp(mode, "all"))
            return Substeps::all;
        throw std::runtime_error("MS_VEHICLE_SUBSTEPS must be 0, 8 or all");
    }();
    return value;
}
bool vehicleSubsteps() { return vehicleSubstepMode() != Substeps::off; }

// MS_VEHICLE_SUBSTEP_UNCAP=1 stores +inf (0x7F800000) in GOT 0xE915B0 once,
// so applyActionPreUpdate never takes the cap branch (count = 8) below
// 30 FPS. Default 0 (off), or 1 when MS_DYNAMIC_FPS=1 and unset.
bool vehicleSubstepUncap() {
    static const bool value = [] {
        const char* mode = std::getenv("MS_VEHICLE_SUBSTEP_UNCAP");
        if (mode && std::strcmp(mode, "0") && std::strcmp(mode, "1"))
            throw std::runtime_error("MS_VEHICLE_SUBSTEP_UNCAP must be 0 or 1");
        return mode ? std::strcmp(mode, "0") != 0 : dynamicFps();
    }();
    return value;
}

// GOT 0xE915B0. applyActionPreUpdate reads the word with lfs at 0x8A34E0
// (0x6EF0(r2)) and caps count at 8 when half > word (0.01669449f).
constexpr std::uint32_t kSubstepCapWord = 0xE915B0u;
constexpr std::uint32_t kSubstepCapUncapBits = 0x7F800000u; // +inf
constexpr float kSubstepCap = 0.0166944899f; // the constant of the ELF

// GOT 0xE915B8. applyActionPreUpdate reads the word with lfs at 0x8A36A4 and
// computes count = ceil(half x word), with half = the step of T1 x 0.5. No
constexpr std::uint32_t kSubstepWord = 0xE915B8u;
constexpr std::uint32_t kSubstepMultiplierBits = 0x43EF999Au; // 479.2f, the constant of the ELF
// The forced multiplier of the last writeFrameWords on this thread. 0: the
// last write stored the constant of the ELF, or there was no write.
thread_local std::uint32_t substepBits = 0;

void writeSubstepCap() {
    static thread_local bool substepCapWritten = false;
    if (!substepCapWritten && vehicleSubstepUncap()) {
        vm_write32(kSubstepCapWord, kSubstepCapUncapBits);
        substepCapWritten = true;
    }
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

// MS_DEATH_CAM_LOG=1 prints one line per second with the time rate of the main
// time mode, the death cam and the step of T1. An unset value or 0 prints
// nothing. The log reads guest memory and writes none.
bool deathCamLogging() {
    static const bool value = [] {
        const char* mode = std::getenv("MS_DEATH_CAM_LOG");
        if (mode && std::strcmp(mode, "0") && std::strcmp(mode, "1"))
            throw std::runtime_error("MS_DEATH_CAM_LOG must be 0 or 1");
        return mode && std::strcmp(mode, "0") != 0;
    }();
    return value;
}

// MS_DEATH_CAM_SLOWMO=0 sets the time rate of TimeMode A to 1.0 at the start of
// each frame. The slow motion of the death cam then lasts one frame for each
// store of its rate. An unset value or 1 changes nothing.
bool deathCamSlowMotionOff() {
    static const bool value = [] {
        const char* mode = std::getenv("MS_DEATH_CAM_SLOWMO");
        if (mode && std::strcmp(mode, "0") && std::strcmp(mode, "1"))
            throw std::runtime_error("MS_DEATH_CAM_SLOWMO must be 0 or 1");
        return mode && std::strcmp(mode, "0") == 0;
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

// The identifier of the host thread that calls: the thread id of Windows, or
// the hash of the thread on the other systems and in the fixture build.
std::uint64_t hostThreadId() {
#if defined(_WIN32) && !defined(MOTORSTORM_FRAME_TIME_FIXTURE)
    return GetCurrentThreadId();
#else
    return std::hash<std::thread::id>{}(std::this_thread::get_id());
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

// One line for each second of the thread that calls the frame function: wall
// microseconds, the sum of the T1 steps, the number of calls, the fixed-step
// count, the dropped microseconds, the microseconds of the frame pacing and
// the identifier of the host thread. The first line comes after the first full second.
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
    // The forced multiplier rounds to an integer, as 900 at 60 Hz. The line
    // prints - when the switch is off or the word holds the constant of the ELF.
    char substepText[16] = "-";
    if (vehicleSubsteps() && substepBits) {
        float forced = 0;
        std::memcpy(&forced, &substepBits, sizeof(forced));
        std::snprintf(substepText, sizeof(substepText), "%d", static_cast<int>(forced + 0.5f));
    }
    std::fprintf(stderr,
                 "[dt5] t1 wall_us=%lld t1_us=%lld frames=%lld steps=%lld dropped_us=%lld pace_us=%lld substep_k=%s tid=%llu\n",
                 static_cast<long long>(wall), static_cast<long long>(t1Us),
                 static_cast<long long>(calls), static_cast<long long>(steps),
                 static_cast<long long>(droppedUs), static_cast<long long>(pacedTotal), substepText,
                 static_cast<unsigned long long>(hostThreadId()));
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

// The 1/30 s words. The five wheel command list callbacks read GOT 0xE8F2B8
// with lfs: WheelCommandListCallback::RenderPreamble 0x6DCA50,
// DefaultCallback 0x6DD464, UnblendedCallback 0x6DDAA4, BlendedCallback
// 0x6DE0E8 and UnblendedRenderCommandListCallback 0x6DE730. Each computes
// field + 0x0C x wheelBlurScale x word, the blur angle of the wheel for one
// frame. MotorStormRender::EvaluateWorldTransforms reads GOT 0xE87558
// with lfs at 0x26DAC0: field + 0x568 x (0.01 + field + 0x558 x word) is the
// size of one spray plume. evo::gamevehicle::GameVehicleSystem::ApplyInputs
// 0x651A60 reads GOT 0xE8E314 with lfs at 0x651ABC: when the accelerator of
// the request (gameVehicleInput + 0x04) is above the accelerator of the
// vehicle, the vehicle gets its accelerator plus the word (fadds 0x651AC0,
// stfs 0x651AC4). The call runs once per frame (GameManager::ApplyInputs),
// so the pedal of the ELF needs 30 frames to go from 0 to 1. No other
// instruction with the TOC as base register reaches one of the three words.
// Each word holds the time that T1 advances in one frame, in seconds. The
// constant of the ELF, 1/30 s, is one frame of 30 Hz at the time rate 1.0.
// With the frame time in the word the pedal needs 1.0 s of game time at
// each frame rate.
constexpr std::uint32_t kFrameSecondWords[] = {0xE87558u, 0xE8F2B8u, 0xE8E314u};
// Timer + 0x18 holds the TimeMode of a timer. TimeMode::updateValues 0x672CC8
// stores the fixed step in TimeMode + 0x00, in microseconds: fixed step count
// x 1,000,000 / refresh rate. The value does not depend on the step mode. It
// is 16,666 us at one step of 60 Hz, 33,333 us at two steps (the vehicle
// preview) and in the frames of ProgressUpdate (refresh 30). The update then
// multiplies that step by the time rate (+0x14) in float32 and truncates the
// product to microseconds (fctidz, then Time::SetTimeMicroSeconds 0x671654,
// called at 0x672D30). TimeMode::SetTimeRate 0x672E68 calls the update. Thus
// the fixed step of the mode holds the time rate, and Timer::Step in the step
// mode 0 gives T1 the time of that rate.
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

// HavokUpdate 0x4F0C50 stops the step of T1 at this value (GOT 0xE8C0D0).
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
// rate is the time rate of T1 in the frame. The measured step and the fixed
// grids pass the rate of the mode: the 1/30 s words hold the time that T1
// advances in the frame, rate x frame, on each path.
void writeFrameWords(std::int64_t frameUs, std::uint32_t mode, float rate) {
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
    // The 1/30 s words hold the time of T1 in seconds, without the baseline.
    // Timer::Step 0x6737FC multiplies the microseconds of the frame by the
    // rate in double and truncates to microseconds (fctidz 0x673800).
    // HavokUpdate 0x4F0C50 stops that step at the clamp: the rate comes
    // before the clamp. With the rate 1.0 the word is the frame of the host.
    const auto t1Us =
        static_cast<std::int64_t>(static_cast<double>(rate) * static_cast<double>(frameUs));
    const float t1 = std::min(static_cast<float>(static_cast<double>(t1Us) * 1e-6), clamp);
    std::uint32_t t1Bits = 0;
    std::memcpy(&t1Bits, &t1, sizeof(t1Bits));
    for (const auto word : kFrameSecondWords) vm_write32(word, t1Bits);
    // The sub-step count of the console. The vehicle code reads the step of
    // T1, so the window and the multiplier use t1: at a time rate below 1.0
    // the step of T1 is shorter than the frame of the host. With
    // k = 7.5 / (0.5 x t1) the guest computes ceil(half x k) = 8 for each
    // step of T1 in the window. Outside the window the word holds the
    // constant of the ELF.
    if (vehicleSubsteps()) {
        std::uint32_t substep = 0;
        // The part of a half step that adds the forces to the body runs
        // count - 1 times (0x8A32E8): the body gets (count - 1) / count of them.
        // The console has the count 8 at each step. With the constant of the ELF
        // the count at 175 fps is 2, and the body gets half of the forces.
        const bool all = vehicleSubstepMode() == Substeps::all;
        const float low = all ? 0.0f : 0.014f;
        const float high = all ? 2.0f * kSubstepCap : 0.028f;
        if (low < t1 && t1 < high) {
            const float forced = 7.5f / (0.5f * t1);
            std::memcpy(&substep, &forced, sizeof(substep));
        }
        substepBits = substep;
        vm_write32(kSubstepWord, substep ? substep : kSubstepMultiplierBits);
    }
}

// Microseconds of T1 in the step mode 0 for a frame of n grid steps. The form
// is that of TimeMode::updateValues 0x672CC8: the time rate times the fixed
// step, both in float32, then a truncation to microseconds (fctidz). The
// product 0.7 x 16667 = 11666.9 gives 11666. With the rate 1.0 the step is the
// frame of the grid.
std::int64_t fixedStepUs(std::int64_t frameUs, float rate) {
    return static_cast<std::int64_t>(rate * static_cast<float>(frameUs));
}

// DT4 at run time, before the original steps T1 at 0x112DC: one store when the
// step mode of the mode is not 1. The fixed step count (TimeMode + 0x18) keeps
// its value.
void forceMeasuredStep(std::uint32_t mode) {
    if (vm_read32(mode + kTimeModeStepMode) != kStepModeMeasured)
        vm_write32(mode + kTimeModeStepMode, kStepModeMeasured);
}

// The death cam. GagActionDeathCam::Update 0x19A454 stores 0.2 as the time
// rate of TimeMode A in the start of its hold (0x19A75C, SetTimeRate
// 0x672E68); the destructor stores 1.0 (0x19ADE4). Timer::Step 0x6737FC
// multiplies the measured time by the rate of the mode of its timer, so T1
// runs at one fifth of the wall clock in the hold. TimeMode A is GlobalVars
// + 0x00, and T1 holds its address (GlobalVars + 0x68). The rate also stands
// in the fixed step of the mode (TimeMode + 0x00, see kTimeModeStep), which
// Timer::Step reads in the step mode 0 only. On the measured step one store of
// the rate is the full change. updateValues 0x672CC8 computes the minimum
// interval of TimeMode + 0x08 from +0x18, +0x10, +0x20 and +0x21, and
// Timer::Step 0x673704 does not read +0x08.
constexpr std::uint32_t kTimeModeRate = 0x14u;

float rateOf(std::uint32_t mode) {
    float rate = 0.0f;
    const auto bits = vm_read32(mode + kTimeModeRate);
    std::memcpy(&rate, &bits, sizeof(rate));
    return rate;
}

// TimeMode A with the time rate 1.0. The function makes one store of 4 bytes
// and only when the rate is below 1.0.
void forceFullRate() {
    const auto mode = vm_read32(vm_read32(kGlobalVarsPointerSlot));
    if (!mode || !(rateOf(mode) < 1.0f))
        return;
    const float rate = 1.0f;
    std::uint32_t bits = 0;
    std::memcpy(&bits, &rate, sizeof(bits));
    vm_write32(mode + kTimeModeRate, bits);
}

// AIRaceGod (g_pAIRaceGod) holds its death cam action in +0x124: the store of
// AIRaceGod::TriggerDeathCam is 0x14CFA8; AIRaceGod::Update stores 0 there
// when the action ends (0x14F284). The action holds its state in +0x74 (0:
// start, 1: wait, 2: slow down, 3: hold, 5: fade; store 0x19A704) and the real
// time T3 of the start of its last state in +0x90 (0x19A4D8, 0x19A6A0).
constexpr std::uint64_t kAiraceGodPointer = 0x10138DD0u;
constexpr std::uint32_t kRaceGodDeathCam = 0x124u;
constexpr std::uint32_t kDeathCamState = 0x74u;
constexpr std::uint32_t kDeathCamStateStart = 0x90u;
constexpr std::uint32_t kRealTimerTotal = 0x90u + 0x08u; // T3 of GlobalVars

// One line for each second of the thread that calls the frame function: the
// wall microseconds; the sum, the smallest, the mean and the largest T1 step
// of the second; the time rate and the step mode of TimeMode A; the death cam
// action, its state and the real time of its state. cam=0x00000000 means that
// no death cam action exists. The first line comes after the first full second.
void logDeathCam() {
    static thread_local std::chrono::steady_clock::time_point lineStart{};
    static thread_local bool lineValid = false;
    static thread_local std::int64_t t1Us = 0, minUs = 0, maxUs = 0, calls = 0;
    const auto globals = vm_read32(vm_read32(kGlobalVarsPointerSlot));
    const auto step =
        globals ? static_cast<std::int64_t>(vm_read64(globals + kMainTimer + kTimerStep)) : 0;
    t1Us += step;
    minUs = calls ? std::min(minUs, step) : step;
    maxUs = calls ? std::max(maxUs, step) : step;
    ++calls;
    const auto now = hostTime();
    if (!lineValid) {
        lineStart = now;
        lineValid = true;
    }
    const auto line = now - lineStart;
    if (line < std::chrono::seconds(1))
        return;
    const auto wall = std::chrono::duration_cast<std::chrono::microseconds>(line).count();
    const auto god = vm_read32(kAiraceGodPointer);
    const auto cam = god ? vm_read32(god + kRaceGodDeathCam) : 0u;
    int state = -1;
    std::int64_t stateUs = 0;
    if (cam) {
        state = static_cast<int>(static_cast<std::int32_t>(vm_read32(cam + kDeathCamState)));
        stateUs = static_cast<std::int64_t>(vm_read64(globals + kRealTimerTotal)) -
                  static_cast<std::int64_t>(vm_read64(cam + kDeathCamStateStart));
    }
    std::fprintf(stderr,
                 "[dc] wall_us=%lld t1_us=%lld frames=%lld t1_step_us min=%lld avg=%lld "
                 "max=%lld rate=%.3f stepmode=%u cam=0x%08X state=%d state_us=%lld\n",
                 static_cast<long long>(wall), static_cast<long long>(t1Us),
                 static_cast<long long>(calls), static_cast<long long>(minUs),
                 static_cast<long long>(t1Us / calls), static_cast<long long>(maxUs),
                 static_cast<double>(globals ? rateOf(globals) : 1.0f),
                 static_cast<unsigned>(globals ? vm_read32(globals + kTimeModeStepMode) : 1u),
                 static_cast<unsigned>(cam), state, static_cast<long long>(stateUs));
    lineStart = now;
    t1Us = 0;
    minUs = 0;
    maxUs = 0;
    calls = 0;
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
#ifdef MOTORSTORM_LIST_WORKER
    list_worker_frame_start(); // the first thing that the original does is to start the job queues again
#endif
    const bool log = logging();
    if (!enabled()) {
        game_original_application_processing(context);
        if (log)
            logMainTimer(0, 0);
        if (deathCamLogging())
            logDeathCam();
        return;
    }
    // The time mode of T1, or 0 when the game holds no GlobalVars or T1 holds
    // no mode. The original tests the pointer too: the wrapper stores nothing.
    const auto mode = mainTimerMode();
    // The time rate of T1 (TimeMode + 0x14), or 1.0 without a mode. The
    // 1/30 s words hold the time of T1 in the frame.
    const float rate = mode ? rateOf(mode) : 1.0f;
    if (!mode) {
        game_original_application_processing(context);
        if (log)
            logMainTimer(0, 0);
        if (deathCamLogging())
            logDeathCam();
        return;
    }
    writeSubstepCap();
    // One step for each call of the frame function on this thread. The first call
    // of a thread has no earlier time, so it stores no ticker word. The host
    // clock is used because SetGamePause 0x38DD88 pauses the game timer T1: a
    // step from the delta of T1 is 0 in the pause menu, and the ticker stops.
    static thread_local std::chrono::steady_clock::time_point last{};
    static thread_local bool lastValid = false;
    static thread_local std::int64_t accumulatorUs = 0;
    const auto now = hostTime();
    const FixedGrid* grid = fixedGrid();
    // MS_STEP_SMOOTH=1 (step_smooth.h): T1 gets an even step in place of the time
    // of the frame before. MS_FIXED_STEP, MS_DYNAMIC_FPS keep their own step.
    const bool smooth = !grid && step_smooth::enabled();
    if (!grid && !smooth) {
        if (lastValid) {
            const auto frameUs =
                std::chrono::duration_cast<std::chrono::microseconds>(now - last).count();
            writeFrameWords(frameUs, mode, rate);
        }
        last = now;
        lastValid = true;
        // The death cam cannot hold the game in slow motion.
        if (deathCamSlowMotionOff())
            forceFullRate();
        forceMeasuredStep(mode);
        game_original_application_processing(context);
        if (log)
            logMainTimer(0, 0);
        if (deathCamLogging())
            logDeathCam();
        return;
    }
    if (smooth) {
        static thread_local step_smooth::Smoother smoother;
        const auto globals = vm_read32(vm_read32(kGlobalVarsPointerSlot));
        const bool paused = vm_read8(globals + kMainTimer + kTimerPaused) != 0;
        const auto frameUs =
            lastValid ? std::max<std::int64_t>(
                            0, std::chrono::duration_cast<std::chrono::microseconds>(now - last).count())
                      : 0;
        // The death cam cannot hold the game in slow motion.
        if (deathCamSlowMotionOff())
            forceFullRate();
        const float stepRate = rateOf(mode);
        const auto stepUs = !lastValid ? 0 : paused ? smoother.hold() : smoother.next(frameUs);
        last = now;
        lastValid = true;
        if (stepUs <= 0) {
            forceMeasuredStep(mode);
            game_original_application_processing(context);
        } else {
            writeFrameWords(paused ? frameUs : stepUs, mode, stepRate);
            // The step mode 0 gives T1 the step in TimeMode + 0x00 (Timer::Step
            // 0x673778). A game that ends its pause in this call takes the same
            // step: a measured one would hold the time of a frame of the pause.
            const auto savedModeStep = vm_read64(mode + kTimeModeStep);
            if (vm_read32(mode + kTimeModeStepMode) != kStepModeFixed)
                vm_write32(mode + kTimeModeStepMode, kStepModeFixed);
            vm_write64(mode + kTimeModeStep, static_cast<std::uint64_t>(fixedStepUs(stepUs, stepRate)));
            chosen_step::current() = {mode, stepUs};
            game_original_application_processing(context);
            chosen_step::current() = {};
            vm_write64(mode + kTimeModeStep, savedModeStep);
            forceMeasuredStep(mode);
        }
        if (log)
            logMainTimer(0, 0);
        if (deathCamLogging())
            logDeathCam();
        return;
    }
    const auto globals = vm_read32(vm_read32(kGlobalVarsPointerSlot));
    const bool paused = vm_read8(globals + kMainTimer + kTimerPaused) != 0;
    if (paused) {
        accumulatorUs = 0;
        if (lastValid) {
            const auto frameUs =
                std::chrono::duration_cast<std::chrono::microseconds>(now - last).count();
            writeFrameWords(frameUs, mode, rate);
        }
        last = now;
        lastValid = true;
        game_original_application_processing(context);
        if (log)
            logMainTimer(0, 0);
        if (deathCamLogging())
            logDeathCam();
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
            (accumulatorUs >= 0) ? (accumulatorUs + grid->stepUs / 2) / grid->stepUs : 0;
        if (rawSteps > grid->maxSteps) {
            steps = grid->maxSteps;
            droppedUs = accumulatorUs - steps * grid->stepUs;
            accumulatorUs = 0;
        } else {
            steps = std::max<std::int64_t>(1, rawSteps);
            accumulatorUs -= steps * grid->stepUs;
            pacing = grid->pacing && steps == 1 && accumulatorUs < 0;
        }
        writeFrameWords(steps * grid->stepUs, mode, rate);
    }
    last = now;
    lastValid = true;
    // The death cam cannot hold the game in slow motion. With the switch the
    // wrapper sets the rate to 1.0 before the original, and the step of T1
    // uses that rate.
    float stepRate = rate;
    if (deathCamSlowMotionOff()) {
        forceFullRate();
        stepRate = rateOf(mode);
    }
    // Timer::Step 0x673778 copies TimeMode + 0x00 to Timer + 0x10 in the step
    // mode 0. The wrapper puts the time of the frame there: n steps of the
    // grid with the time rate, in the form of TimeMode::updateValues.
    const auto savedModeStep = vm_read64(mode + kTimeModeStep);
    if (vm_read32(mode + kTimeModeStepMode) != kStepModeFixed)
        vm_write32(mode + kTimeModeStepMode, kStepModeFixed);
    vm_write64(mode + kTimeModeStep,
               static_cast<std::uint64_t>(fixedStepUs(steps * grid->stepUs, stepRate)));
    chosen_step::current() = {mode, steps * grid->stepUs};
    game_original_application_processing(context);
    chosen_step::current() = {};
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
    if (deathCamLogging())
        logDeathCam();
}
