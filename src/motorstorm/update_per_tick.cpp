// MS_UPDATE_PER_TICK and MS_UPDATE_LOG: update_per_tick.h.
#include "update_per_tick.h"
#include "ppu_recomp.h"

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cstdio>
#include <cstring>
#include <stdexcept>

#include "physics_clock.h"

#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#else
#include <sys/syscall.h>
#include <unistd.h>
#endif

void game_original_motorstorm_update(ppu_context* context);

// The wrapper of MotorStorm::Update (native_game_binding.py, update_tick).
void motorstorm_update_per_tick(ppu_context* context, float dt) {
    update_per_tick::run(context, dt);
}

namespace update_per_tick {

#ifdef MOTORSTORM_UPDATE_PER_TICK_FIXTURE
// The fixture of scripts/check_update_per_tick.py gives the clock, the thread
// and the output.
std::uint64_t fixture_now_us();
std::uint64_t fixture_thread();
std::FILE* fixture_out();
#endif

namespace {

// The words of the time of T1, as frame_time.cpp holds them (kMainTimer,
// kTimerStep, kFrameSecondWords, kFrameClampBits). scripts
// /check_update_per_tick.py compares the two files.
constexpr std::uint32_t kMainTimer = 0x50u;  // T1 of GlobalVars
constexpr std::uint32_t kTimerStep = 0x10u;  // Timer + 0x10: the step, in microseconds
constexpr std::uint32_t kFrameSecondWords[] = {0xE87558u, 0xE8F2B8u, 0xE8E314u};
constexpr std::uint32_t kFrameClampBits = 0x3D50456Cu;  // 0.050847 s: the clamp of HavokUpdate

struct LineState {
    bool started = false;
    std::uint64_t startUs = 0;
};
thread_local LineState lineState;

// The words of the time of T1 of the frame, for the restore after the loop.
struct UpdateWords {
    bool saved = false;
    std::uint64_t step = 0;
    std::uint32_t bits[sizeof(kFrameSecondWords) / sizeof(kFrameSecondWords[0])] = {};
};
thread_local UpdateWords updateWords;

constexpr std::size_t word_count() { return sizeof(kFrameSecondWords) / sizeof(kFrameSecondWords[0]); }

bool asks(const char* name) {
    const char* value = std::getenv(name);
    return value && std::strcmp(value, "1") == 0;
}

#ifdef MOTORSTORM_UPDATE_PER_TICK_FIXTURE
#define UPDATE_PER_TICK_NOW_US() fixture_now_us()
#define UPDATE_PER_TICK_THREAD() fixture_thread()
#define UPDATE_PER_TICK_OUT() fixture_out()
#else
std::uint64_t steady_now_us() {
    return static_cast<std::uint64_t>(std::chrono::duration_cast<std::chrono::microseconds>(
                                          std::chrono::steady_clock::now().time_since_epoch())
                                          .count());
}
std::uint64_t host_thread_id() {
#ifdef _WIN32
    return GetCurrentThreadId();
#else
    return static_cast<std::uint64_t>(::syscall(SYS_gettid));
#endif
}
#define UPDATE_PER_TICK_NOW_US() steady_now_us()
#define UPDATE_PER_TICK_THREAD() host_thread_id()
#define UPDATE_PER_TICK_OUT() stderr
#endif

} // namespace

bool on() {
    static const bool value = [] {
        const char* mode = std::getenv("MS_UPDATE_PER_TICK");
        if (mode && std::strcmp(mode, "0") && std::strcmp(mode, "1"))
            throw std::runtime_error("MS_UPDATE_PER_TICK must be 0 or 1");
        const bool wanted = mode && std::strcmp(mode, "0") != 0;
        if (!wanted) return false;
        if (!physics_clock::wholeTickFrames())
            throw std::runtime_error("MS_UPDATE_PER_TICK needs MS_FRAME_TICKS=1 and MS_PHYSICS_HZ=30");
        // The per-tick character hooks and the arm ragdoll tick hooks run
        // inside the Havok entry. The game update of a pass runs them.
        if (asks("MS_CHARACTER_PER_TICK") || asks("MS_CHARACTER_SYNC_PER_TICK") ||
            asks("MS_ARM_RAGDOLL_DT_TICK") || asks("MS_ARM_RAGDOLL_DT_PLAN") ||
            asks("MS_ARM_RAGDOLL_TICK_DRIVE") || asks("MS_ARM_RAGDOLL_PER_TICK"))
            throw std::runtime_error(
                "MS_UPDATE_PER_TICK does not run together with MS_CHARACTER_PER_TICK=1, "
                "MS_CHARACTER_SYNC_PER_TICK=1, MS_ARM_RAGDOLL_DT_TICK=1, MS_ARM_RAGDOLL_DT_PLAN=1, "
                "MS_ARM_RAGDOLL_TICK_DRIVE=1 or MS_ARM_RAGDOLL_PER_TICK=1");
        return true;
    }();
    return value;
}

// The microseconds of one tick, as Timer::Step holds them for a frame of one
// tick: the seconds of the tick in whole microseconds, rounded (0.031f is
// 30999.998 us).
void frame_time_update_words(std::uint32_t globals, float seconds) {
    if (!updateWords.saved) {
        updateWords.saved = true;
        updateWords.step = vm_read64(globals + kMainTimer + kTimerStep);
        for (std::size_t i = 0; i < word_count(); ++i)
            updateWords.bits[i] = vm_read32(kFrameSecondWords[i]);
    }
    const auto us = static_cast<std::int64_t>(static_cast<double>(seconds) * 1e6 + 0.5);
    // The clamp of the words of the frame: the clamp of HavokUpdate, or the
    // time of the cap of ticks with the plan of whole ticks.
    float clamp = 0.0f;
    std::memcpy(&clamp, &kFrameClampBits, sizeof(clamp));
    if (physics_clock::enabled()) clamp = static_cast<float>(physics_clock::maxTicks) / physics_clock::hz;
    const float t1 = std::min(static_cast<float>(static_cast<double>(us) * 1e-6), clamp);
    std::uint32_t bits = 0;
    std::memcpy(&bits, &t1, sizeof(bits));
    // The step word of T1 (Timer + 0x10): the game reads it as dt, and its
    // timers advance with it.
    vm_write64(globals + kMainTimer + kTimerStep, static_cast<std::uint64_t>(us));
    for (const auto word : kFrameSecondWords) vm_write32(word, bits);
}

void frame_time_update_words_restore(std::uint32_t globals) {
    if (!updateWords.saved) return;
    updateWords.saved = false;
    vm_write64(globals + kMainTimer + kTimerStep, updateWords.step);
    for (std::size_t i = 0; i < word_count(); ++i) vm_write32(kFrameSecondWords[i], updateWords.bits[i]);
}

namespace {

// The window of the race. MotorStorm construct + 0x48 holds the game flow
// manager: row 23 of the lifted update calls GAMEFLOWMANAGER::onMsgUpdate
// 0x00390BD4 with it (unit 002). The state word of the manager (+0x68) is 12
// (Load) from the start of the load to the end of its streams, with the
// vehicles on the grid and T1 unpaused. onMsgUpdate writes 13 (Countdown) at
// 0x00391E08, 14 (Race) at 0x00391FB8 and 15 at 0x0039232C (the end of the
// race). frame_time.cpp reads the same word: kState and kStateCountdown.
// The loop of the wrapper ran in state 12 with build cand30 and in the states
// 13 and 14 with build cand32: both builds stalled at the first pass after the
// first of a frame (the note at the loop of run()).
constexpr std::uint32_t kConstructFlow = 0x48u;
constexpr std::uint32_t kFlowState = 0x68u;
constexpr std::uint32_t kStateCountdown = 13u;
constexpr std::uint32_t kStateRace = 14u;

// True in the window of the race: the countdown or the race. Outside it (the
// menus, the load of the level, the placement of the vehicles) the update of
// the game runs as without the switch.
bool in_race(std::uint32_t construct) {
    const auto manager = vm_read32(construct + kConstructFlow);
    if (!manager) return false;
    const auto state = vm_read32(manager + kFlowState);
    return state == kStateCountdown || state == kStateRace;
}

// The game pauses at GlobalVars + 0x6C and reads the time rate of its time
// mode at GlobalVars + 0x68 (TimeMode + 0x14), as advancePlannedWorld does.
bool runs(std::uint32_t globals) {
    if (!globals || vm_read8(globals + 0x6Cu)) return false;
    const auto mode = vm_read32(globals + 0x68u);
    const auto bits = mode ? vm_read32(mode + 0x14u) : 0x3F800000u;
    float rate = 0.0f;
    std::memcpy(&rate, &bits, sizeof(rate));
    return rate > 0.0f;
}

// The plan of the frame has a tick, and the game runs.
bool loops(std::uint32_t globals, const physics_clock::FramePlan& plan) {
    return plan.ticks != 0 && runs(globals);
}

// The one-frame button flags of GlobalVars. The pad update of the frame
// (ClientHandler::updateInput 0x00456DA4) runs before the wrapper and writes 1
// on the frame of a press and 0 on the next one. DRIVER::Update reads +0x1EC
// (the reset to the track) and GagActionDeathCam::Update reads +0x1F4 (the
// button that ends the view of a crash). Both run once per tick, so a press on
// a frame between two ticks was lost. The console read the pad once per tick.
constexpr std::uint32_t kPressFlags[] = {0x1ECu, 0x1F4u};
constexpr std::size_t kPressCount = sizeof(kPressFlags) / sizeof(kPressFlags[0]);
// A press that no tick has seen yet, for each flag.
thread_local bool pressHeld[kPressCount] = {};

void press_forget() {
    for (auto& held : pressHeld) held = false;
}

// A frame between two ticks: the presses wait for the next tick.
void press_hold(std::uint32_t globals) {
    for (std::size_t i = 0; i < kPressCount; ++i)
        if (vm_read8(globals + kPressFlags[i])) pressHeld[i] = true;
}

// Before a pass. The first tick of the frame sees the presses that waited; a
// further tick sees none, because one press belongs to one tick.
void press_give(std::uint32_t globals, unsigned tick) {
    for (std::size_t i = 0; i < kPressCount; ++i) {
        if (tick) {
            vm_write8(globals + kPressFlags[i], 0);
        } else if (pressHeld[i]) {
            pressHeld[i] = false;
            count(presses);
            vm_write8(globals + kPressFlags[i], 1);
        }
    }
}

// The guest words of the last call of the wrapper on this thread, for the
// state fields of the [update] line.
struct CallState {
    std::uint32_t construct = 0;
    std::uint32_t globals = 0;
    unsigned prevTicks = 0;
};
thread_local CallState callState;

} // namespace

void line() {
    if (!logging()) return;
    const auto now = UPDATE_PER_TICK_NOW_US();
    if (!lineState.started) {
        lineState.started = true;
        lineState.startUs = now;
        return;
    }
    if (now - lineState.startUs < 1000000ULL) return;
    // The state of the last call of the wrapper: the pause byte and the time
    // rate of T1, the ticks of the plan that it took, its pass, and the state
    // of the game flow. A read of a null word is not made: the runtime logs
    // a null read as a guest fault.
    std::uint32_t paused = 1, rateBits = 0;
    if (callState.globals) {
        paused = vm_read8(callState.globals + 0x6Cu);
        const auto mode = vm_read32(callState.globals + 0x68u);
        rateBits = mode ? vm_read32(mode + 0x14u) : 0x3F800000u;
    }
    float rate = 0.0f;
    std::memcpy(&rate, &rateBits, sizeof(rate));
    const auto manager = callState.construct ? vm_read32(callState.construct + kConstructFlow) : 0u;
    const auto flowState = manager ? static_cast<std::int64_t>(vm_read32(manager + kFlowState)) : -1;
    std::fprintf(UPDATE_PER_TICK_OUT(),
                 "[update] passes=%llu ticks=%llu havok=%llu sync=%llu char=%llu cam=%llu flow=%llu "
                 "publish=%llu tid=%llu loops=%llu fallback=%llu paused=%u rate=%lld prev_ticks=%u "
                 "pass=%lld flow_state=%lld argfix=%llu presses=%llu\n",
                 static_cast<unsigned long long>(detail::counts[passes].load(std::memory_order_relaxed)),
                 static_cast<unsigned long long>(detail::counts[ticks].load(std::memory_order_relaxed)),
                 static_cast<unsigned long long>(detail::counts[havok].load(std::memory_order_relaxed)),
                 static_cast<unsigned long long>(detail::counts[sync].load(std::memory_order_relaxed)),
                 static_cast<unsigned long long>(detail::counts[character].load(std::memory_order_relaxed)),
                 static_cast<unsigned long long>(detail::counts[camera].load(std::memory_order_relaxed)),
                 static_cast<unsigned long long>(detail::counts[flow].load(std::memory_order_relaxed)),
                 static_cast<unsigned long long>(detail::counts[publish].load(std::memory_order_relaxed)),
                 static_cast<unsigned long long>(UPDATE_PER_TICK_THREAD()),
                 static_cast<unsigned long long>(detail::counts[loop].load(std::memory_order_relaxed)),
                 static_cast<unsigned long long>(detail::counts[fallback].load(std::memory_order_relaxed)),
                 static_cast<unsigned>(paused),
                 static_cast<long long>(static_cast<double>(rate) * 1000.0),
                 static_cast<unsigned>(callState.prevTicks),
                 static_cast<long long>(detail::pass),
                 static_cast<long long>(flowState),
                 static_cast<unsigned long long>(detail::counts[argfix].load(std::memory_order_relaxed)),
                 static_cast<unsigned long long>(detail::counts[presses].load(std::memory_order_relaxed)));
    for (auto& value : detail::counts) value.store(0, std::memory_order_relaxed);
    lineState.startUs = now;
}

void run(ppu_context* context, float dt) {
    (void)dt;
    if (!on() || !physics_clock::wholeTickFrames()) {
        game_original_motorstorm_update(context);
        return;
    }
    // HavokUpdate reads g_pGlobalVars at TOC + 0x19C8. gpr[3] is the
    // MotorStorm construct: the this of the lifted update.
    const auto toc = static_cast<std::uint32_t>(context->gpr[2]);
    const auto construct = static_cast<std::uint32_t>(context->gpr[3]);
    const auto globals = vm_read32(vm_read32(toc + 0x19C8u));
    const auto plan = physics_clock::takePrevious();
    callState.construct = construct;
    callState.globals = globals;
    callState.prevTicks = plan.ticks;
    // Outside the window of the race, a paused game, a time rate of 0 or a
    // plan without a tick: the update of the game runs as without the switch,
    // and its Havok entry takes the plan.
    set_between(plan.ticks == 0 && in_race(construct) && runs(globals));
    if (!in_race(construct) || !loops(globals, plan)) {
        if (between_ticks()) press_hold(globals);
        else press_forget();
        physics_clock::give_back(plan);
        count(passes);
        count(fallback);
        game_original_motorstorm_update(context);
        line();
        return;
    }
    vehicle_step_update_open();
    count(loop);
    for (unsigned tick = 0; tick < plan.ticks; ++tick) {
        // One tick is rate / hz seconds. The first tick holds the carry of
        // the microsecond (firstSeconds).
        const float seconds = tick ? plan.tickSeconds : plan.firstSeconds;
        physics_clock::set_pass_tick(seconds);
        frame_time_update_words(globals, seconds);
        context->fpr[1] = seconds;
        press_give(globals, tick);
        // The lifted update returns void and leaves the r3 of its last call in
        // the context: its last row calls GAMEFLOWMANAGER::onMsgUpdate
        // 0x00390BD4, which returns with the Timer of the game flow manager in
        // r3 (manager + 0x30: r25 at loc_00390CFC, Timer::Step 0x00673704 with
        // it at lr 0x00390D54, the return at loc_00390E58). The game passes the
        // construct in r3 at each frame (ConstructManager::Update 0x004E78F0),
        // so each pass does the same. Without it, the second pass of a frame
        // ran the body on the Timer: the tail of HavokUpdate read its vtable
        // word (0) and called NULL (lr 0x004F0CD4). Builds cand30 and cand32
        // stalled there, at the first frame of two ticks of the loop.
        if (static_cast<std::uint32_t>(context->gpr[3]) != construct) count(argfix);
        context->gpr[3] = construct;
        set_pass(tick);
        count(passes);
        count(ticks);
        game_original_motorstorm_update(context);
    }
    end_pass();
    frame_time_update_words_restore(globals);
    vehicle_step_update_publish(plan.ticks);
    count(publish);
    line();
}

} // namespace update_per_tick
