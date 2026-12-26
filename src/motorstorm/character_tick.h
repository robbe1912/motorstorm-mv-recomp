#pragma once

// CharacterSystem::Update once per Havok tick (issue 333, candidate I: the
// rider arm pulses).
//
// Off. The game calls CharacterSystem::Update 0x005BB7A4 once per frame from
// MotorStorm::Update 0x004EBD10, after the Havok entry of the frame. The return
// address of the call is 0x004EBF04. A frame of n ticks has n world steps and
// one character update: SamplePose, ApplyRagdoll 0x00237FC4,
// DoRagdollFeedback 0x002432B0 and driveToPose 0x009A02E4 run once. One
// velocity command of applyKeyFrame 0x009A4D3C then covers all n world steps.
// The console has one tick in each frame.
//
// On (MS_CHARACTER_PER_TICK=1). The tick loop of vehicle_step_log.cpp calls
// tick() after each Havok step of the frame. tick() runs the lifted body with
// dt = the seconds of that tick. The call of the game of that frame is then a
// no-op: skip() returns true at the race site. A frame without a tick keeps the
// call of the game. The calls of VehicleViewer::HavokDependentUpdate keep their
// course. The switch needs MS_FRAME_TICKS=1 with MS_PHYSICS_HZ=30.
// Facts, cost and risks: docs/NATIVE_GAME.md.
//
// The call runs on the entry context of the thread. A copy of the context is
// not the active context of the reservation emulation: each stwcx below an
// lwarx of the call then fails forever (vendor/ps3recomp/runtime/ppu/
// ppu_loader.cpp, ppu_stwcx32). The lifted body reads r2 (TOC), r3 (this), r5
// (the flag) and f1 (dt) at its entry. tick() saves r1, r2, r3, lr and f1 of
// the entry and restores them after the call: the next tick enters
// HavokUpdate with its own values.
//
// this, TOC, the flag and the lifted body come from the last call of the game
// at the race site on the thread. Each tick compares this with the
// CharacterSystem of the game: the word at *(*(TOC + 0x18BC)). A mismatch
// makes no call and drops the capture. The call of the game of the frame then
// runs and captures again.
//
// The sync per tick (MS_CHARACTER_SYNC_PER_TICK=1, candidate I3; the switch
// needs MS_CHARACTER_PER_TICK=1, or it is ignored with one [chartick]
// sync=ignored line). The game runs MotorStormRender::SyncWorldTransforms
// 0x0026C4F8 once per frame from ModuleManager::SyncWorldTransforms
// 0x002686D8 (return address 0x00268710), after the Havok entry of the frame.
// It writes the base matrices of the riders (Character::UpdatePosition
// 0x002340CC), the base of the IK hand and elbow targets. On the console it
// runs after the step and before the character update of the frame. On,
// tick() runs it before the character update of each tick, on the entry
// context, with r1, r2, r3, lr and f1 saved and restored. The hook of the sync of
// the game (pose_interpolation.cpp) captures the function to run, the
// instance (r3) and the TOC (r2) of its call. The game reaches the hook with
// r3 = [ModuleManager + 4]; the ModuleManager is the word at the cell
// *(TOC + 0x1878) (MotorStorm::Update 0x004EBD10,
// ModuleManager::SyncWorldTransforms 0x002686D8). The module does not test
// that address. A capture holds for two frames after its frame: an older
// capture makes no sync and counts it.
//
// Lines. Off: one [chartick] line per session. On: one [chartick] line at the
// first event, then one per second of host time, with the counters of the
// session.

#include "physics_clock.h"
#include "ppu_recomp.h"

#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <stdexcept>

namespace character_tick {

// A lifted body or a host function that runs one.
using Body = void (*)(ppu_context*);
// The return address of the call of MotorStorm::Update.
constexpr std::uint32_t race_site = 0x004EBF04;
// *(TOC + 0x18BC) is the address of the pointer to the CharacterSystem.
constexpr std::uint32_t system_cell = 0x18BC;
// *(TOC + 0x1878) is the address of the pointer to the ModuleManager.
constexpr std::uint32_t module_cell = 0x1878;

// The capture of the sync: the last call of the game at the entry of the hook
// of MotorStormRender::SyncWorldTransforms.
struct Sync {
    Body body = nullptr;
    std::uint32_t self = 0, toc = 0;
    // The word of the game for r3: [ModuleManager + 4]. For the line only.
    std::uint32_t reference = 0;
    std::uint64_t frame = 0;  // the frame counter of the capture
    bool captured = false;
};
// A capture is valid for this number of frames after its frame.
constexpr std::uint64_t sync_age = 2;

struct State {
    // The capture: the last call of the game at the race site.
    Body body = nullptr;
    std::uint32_t self = 0, toc = 0, flag = 0;
    bool captured = false;
    Sync sync;
    unsigned updates = 0;  // character updates of the current frame
    // The counters of the session.
    std::uint64_t frames = 0, ticks = 0, calls = 0, skipped = 0, natural = 0, stale = 0, zero = 0;
    std::uint64_t syncs = 0, sync_stale = 0;
    bool announced = false, sync_ignored = false;
    std::chrono::steady_clock::time_point last_line{};
};

inline State& state() {
    static thread_local State value;
    return value;
}

// MS_CHARACTER_PER_TICK: an unset value or 0 is off. Another value than 1
// throws at the first read.
[[nodiscard]] inline bool on() {
    static const bool value = [] {
        const char* mode = std::getenv("MS_CHARACTER_PER_TICK");
        if (mode && std::strcmp(mode, "0") && std::strcmp(mode, "1"))
            throw std::runtime_error("MS_CHARACTER_PER_TICK must be 0 or 1");
        const bool on = mode && std::strcmp(mode, "0") != 0;
        if (on && !physics_clock::wholeTickFrames())
            throw std::runtime_error("MS_CHARACTER_PER_TICK needs MS_FRAME_TICKS=1 and MS_PHYSICS_HZ=30");
        return on;
    }();
    return value;
}

// MS_CHARACTER_SYNC_PER_TICK: an unset value or 0 is off. Another value than
// 1 throws at the first read.
[[nodiscard]] inline bool sync_wanted() {
    static const bool value = [] {
        const char* asked = std::getenv("MS_CHARACTER_SYNC_PER_TICK");
        if (asked && std::strcmp(asked, "0") && std::strcmp(asked, "1"))
            throw std::runtime_error("MS_CHARACTER_SYNC_PER_TICK must be 0 or 1");
        return asked && std::strcmp(asked, "0") != 0;
    }();
    return value;
}

// The sync runs per tick: the switch asks for it and the module is on.
[[nodiscard]] inline bool sync_on() {
    static const bool value = sync_wanted() && on();
    return value;
}

// The [chartick] line. Without `force` it prints only when the thread printed
// no line or the last line is one second old.
inline void line(bool force) {
    State& s = state();
    if (!on()) {
        // Off: one line per session, whatever `force` is.
        if (s.announced) return;
        std::fprintf(stderr, "[chartick] mode=off\n");
        s.announced = true;
        return;
    }
    const auto now = std::chrono::steady_clock::now();
    if (!force && s.announced && now - s.last_line < std::chrono::seconds(1)) return;
    const std::uint64_t counts[] = {s.frames, s.ticks, s.calls, s.skipped, s.natural, s.stale, s.zero,
                                    s.syncs, s.sync_stale};
    std::fprintf(stderr,
                 "[chartick] mode=on frames=%llu ticks=%llu calls=%llu skipped=%llu natural=%llu stale=%llu "
                 "zero_dt=%llu syncs=%llu sync_stale=%llu sync_r3=%08X sync_toc=%08X sync_ref=%08X "
                 "self=%08X\n",
                 static_cast<unsigned long long>(counts[0]), static_cast<unsigned long long>(counts[1]),
                 static_cast<unsigned long long>(counts[2]), static_cast<unsigned long long>(counts[3]),
                 static_cast<unsigned long long>(counts[4]), static_cast<unsigned long long>(counts[5]),
                 static_cast<unsigned long long>(counts[6]), static_cast<unsigned long long>(counts[7]),
                 static_cast<unsigned long long>(counts[8]), static_cast<unsigned>(s.sync.self),
                 static_cast<unsigned>(s.sync.toc), static_cast<unsigned>(s.sync.reference),
                 static_cast<unsigned>(s.self));
    s.announced = true;
    s.last_line = now;
}

// The entry of HavokUpdate 0x004F0BF0: the frame has no character update yet.
// A frame that ran a tick without a call of CharacterSystem::Update leaves no
// count for the next frame.
inline void frame() {
    if (!on()) {
        // MS_CHARACTER_SYNC_PER_TICK=1 without MS_CHARACTER_PER_TICK=1: the
        // sync needs the tick loop of the character update. One line.
        State& s = state();
        if (sync_wanted() && !s.sync_ignored) {
            s.sync_ignored = true;
            std::fprintf(stderr, "[chartick] sync=ignored\n");
        }
        return;
    }
    State& s = state();
    s.updates = 0;
    ++s.frames;
    line(false);
}

// The index of the character update that runs: 0 for the first update of the
// frame, 1 and more for the updates of the further ticks. The value holds
// while the lifted body runs and until the game call of the frame.
[[nodiscard]] inline unsigned index() {
    return state().updates;
}

// MotorStormRender::SyncWorldTransforms before the character update of a
// tick. The call runs on the entry context: r1, r2, r3, lr and f1 of the
// entry come back after it. The lifted body reads r2 (TOC) and r3 (this) at
// its entry.
inline void sync(ppu_context* context) {
    State& s = state();
    if (!s.sync.captured) return;
    // The capture has a function and is not older than sync_age frames. The
    // sync of the game runs at the end of a frame; the ticks of the next
    // frame use it.
    if (!s.sync.body || s.frames - s.sync.frame > sync_age) {
        ++s.sync_stale;
        return;
    }
    const std::uint64_t stack = context->gpr[1], toc = context->gpr[2], self = context->gpr[3], link = context->lr;
    const double dt = context->fpr[1];
    context->gpr[2] = s.sync.toc;
    context->gpr[3] = s.sync.self;
    s.sync.body(context);
    context->gpr[1] = stack;
    context->gpr[2] = toc;
    context->gpr[3] = self;
    context->lr = link;
    context->fpr[1] = dt;
    ++s.syncs;
}

// At the entry of the hook of the sync of the game. `body` runs the lifted
// MotorStormRender::SyncWorldTransforms.
inline void capture_sync(ppu_context* context, Body body) {
    State& s = state();
    // The word of the game for r3, read as the game reads it: the cell at
    // *(r2 + 0x1878), the ModuleManager at *cell, then + 4.
    std::uint32_t reference = 0;
    const std::uint32_t cell = vm_read32(static_cast<std::uint32_t>(context->gpr[2]) + module_cell);
    if (cell) {
        const std::uint32_t manager = vm_read32(cell);
        if (manager) reference = vm_read32(manager + 4);
    }
    s.sync.body = body;
    s.sync.self = static_cast<std::uint32_t>(context->gpr[3]);
    s.sync.toc = static_cast<std::uint32_t>(context->gpr[2]);
    s.sync.reference = reference;
    s.sync.frame = s.frames;
    s.sync.captured = true;
}

// After a Havok step of the frame: one character update with dt = `seconds`.
inline void tick(ppu_context* context, float seconds) {
    if (!on()) return;
    State& s = state();
    ++s.ticks;
    line(false);
    if (!s.captured) return;
    // applyKeyFrame divides by the dt.
    if (!(seconds > 0.0f)) {
        ++s.zero;
        return;
    }
    if (vm_read32(vm_read32(s.toc + system_cell)) != s.self) {
        s.captured = false;
        ++s.stale;
        return;
    }
    // MS_CHARACTER_SYNC_PER_TICK=1: the order of the console, step, sync,
    // update. Only a tick with a character update gets a sync.
    if (sync_on()) sync(context);
    const std::uint64_t r1 = context->gpr[1], r2 = context->gpr[2], r3 = context->gpr[3], lr = context->lr;
    const double f1 = context->fpr[1];
    context->gpr[2] = s.toc;
    context->gpr[3] = s.self;
    context->gpr[5] = s.flag;
    context->fpr[1] = seconds;
    s.body(context);
    context->gpr[1] = r1;
    context->gpr[2] = r2;
    context->gpr[3] = r3;
    context->lr = lr;
    context->fpr[1] = f1;
    ++s.calls;
    ++s.updates;
}

// At the entry of the call of the game. True: the tick loop of the frame ran
// the update, and the call is a no-op. `body` is the lifted body.
[[nodiscard]] inline bool skip(ppu_context* context, Body body) {
    State& s = state();
    if (!on()) {
        line(true);
        return false;
    }
    line(false);
    if (static_cast<std::uint32_t>(context->lr) != race_site) return false;
    s.body = body;
    s.self = static_cast<std::uint32_t>(context->gpr[3]);
    s.toc = static_cast<std::uint32_t>(context->gpr[2]);
    s.flag = static_cast<std::uint32_t>(context->gpr[5]);
    s.captured = true;
    if (!s.updates) {
        ++s.natural;
        return false;
    }
    s.updates = 0;
    ++s.skipped;
    return true;
}

}  // namespace character_tick
