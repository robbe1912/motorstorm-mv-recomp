#pragma once

#include <algorithm>
#include <atomic>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <stdexcept>

namespace physics_clock {
constexpr unsigned hz = 30;
// The ticks of one frame after a stall or a load, on each path: the cap of
// the plan here and of the accumulator of the Havok wrapper without the
// plan. A longer frame drops the time above the cap.
constexpr unsigned maxTicks = 8;
constexpr std::int64_t maxFrameUs = (1000000 * maxTicks + hz / 2) / hz;

// Keep the vector bytes in guest order. The scalar uses host order.
struct ChaseInput {
    std::uint8_t velocity[16], position[16], direction[16];
    float forward;
};

inline bool enabled() {
    static const bool value = [] {
        const char* mode = std::getenv("MS_PHYSICS_HZ");
        if (!mode || !std::strcmp(mode, "0")) return false;
        if (std::strcmp(mode, "30")) throw std::runtime_error("MS_PHYSICS_HZ must be 0 or 30");
        return true;
    }();
    return value;
}

// One clock for all (issue 333, the limb quiver). With MS_FRAME_TICKS=1 the
// frame wrapper of frame_time.cpp plans the whole ticks of a frame here, T1
// gets the time of these ticks, and the Havok wrapper of
// vehicle_step_log.cpp runs the same count one frame later (takePrevious).
// Animation, IK, camera and Havok then step with one time, as on the console.
// 0 keeps the step of before: T1 holds the measured time and the Havok
// wrapper owns an accumulator. An unset value is 1 with the clock of
// MS_PHYSICS_HZ, and has no effect without it.
inline bool wholeTickFrames() {
    static const bool value = [] {
        const char* mode = std::getenv("MS_FRAME_TICKS");
        if (mode && std::strcmp(mode, "0") && std::strcmp(mode, "1"))
            throw std::runtime_error("MS_FRAME_TICKS must be 0 or 1");
        return mode ? std::strcmp(mode, "0") != 0 : enabled();
    }();
    return value && enabled();
}

// The step of T1 for one tick: the fixed step of the game at 30 Hz
// (TimeMode::updateValues 0x672CC8: 1,000,000 / 30 microseconds, truncated).
constexpr std::int64_t tickUs = (1000000 + hz / 2) / hz;

// The plan of one frame: what the frame words give the game and what Havok runs.
struct FramePlan {
    unsigned ticks = 0;        // whole ticks of the frame
    std::int64_t frameUs = 0;  // ticks x tickUs: the time that T1 gets
    std::int64_t droppedUs = 0; // wall time above the cap
    float firstSeconds = 0;    // world time of the first tick
    float tickSeconds = 0;     // world time of each later tick
    double phase = 0;          // the unfinished tick after this plan (Clock::phase)
};

// The world clock of a thread. Units are 1/30 microsecond, so one tick is
// 1,000,000 units. `phase` is the unfinished tick; `scaled` is its part in
// world time, for a change of the time rate inside a tick (the death cam).
// `micro` is the fraction of a microsecond that T1 did not get: a tick is
// 33,333.33 us and T1 takes whole microseconds.
// `plan` is the plan of the current frame. `previous` is the plan of the
// frame before, as the entry of the Havok wrapper of that frame left it: the
// entry takes `previous`, never `plan`, so an entry leaves the plan of its
// own frame whole for the next frame. `before` is the same plan, and no entry
// takes it: its phase belongs to the ticks that ran up to this frame.
struct Clock {
    double phase = 0;
    double scaled = 0;
    double micro = 0;
    FramePlan plan;
    FramePlan previous;
    FramePlan before;
    unsigned plannedTicks = 0;  // ticks of the last plan; takePrevious() keeps this count
    std::int64_t lastWallUs = 0; // wall time of the last plan
    double lastRate = 0;         // time rate of the last plan
    unsigned patternIndex = 0;   // next entry of MS_TICK_PATTERN
};

// One clock for each thread. The function is inline: both wrappers of one
// executable share the clock.
inline Clock& clock() {
    static thread_local Clock value;
    return value;
}

// A pause, a scene change or a time rate that is not positive drops the
// unfinished tick, the plan and the plan of the frame before.
inline void resetFrame() { clock() = Clock{}; }

// The number of plans of the thread. The hook entries of one frame share it.
// A pause does not change it.
inline unsigned& planCount() {
    static thread_local unsigned value = 0;
    return value;
}

// The tick counter of the fidelity log (MS_FIDELITY_LOG, vehicle_step_log.cpp).
// The frame wrapper stores 0 at the countdown end. The Havok wrapper takes
// one count for each tick of the world step.
inline std::atomic<std::uint64_t>& fidelityTick() {
    static std::atomic<std::uint64_t> value{0};
    return value;
}

// MS_FIDELITY_LOG=1: the lines of the fidelity log of each tick of the world
// step (fidelity_log.h). The plan clock of the pad (frame_time.cpp) is on
// only with the log: the tick of a race is the counter of the [fid] lines.
inline bool fidelityLogOn() {
    static const bool value = [] {
        const char* mode = std::getenv("MS_FIDELITY_LOG");
        if (mode && std::strcmp(mode, "0") && std::strcmp(mode, "1"))
            throw std::runtime_error("MS_FIDELITY_LOG must be 0 or 1");
        return mode && std::strcmp(mode, "0") != 0;
    }();
    return value;
}

// MS_TICK_PATTERN=<list>: the physics fidelity test (docs/NATIVE_GAME.md).
// The ticks of a frame come from the list, cycling: 1,1,1,2 gives one tick in
// three frames and two in the fourth. The plan does not read the wall time,
// so the simulation is a function of the inputs and of the list. The switch
// needs MS_FRAME_TICKS=1 with MS_PHYSICS_HZ=30. Without the switch the plan
// is planClock.
struct Pattern {
    char text[maxTicks * 8];       // the list as the switch gives it
    unsigned count = 0;            // entries of the list
    unsigned ticks[maxTicks * 8];  // the entries
};

// The list of the switch, or nullptr without the switch (also with an empty
// value). The first plan throws on a bad list: a 0, a value above the cap
// of the plan or another character.
inline const Pattern* tickPattern() {
    static const Pattern* value = [] {
        const char* mode = std::getenv("MS_TICK_PATTERN");
        if (!mode || !*mode) return static_cast<Pattern*>(nullptr);
        if (!wholeTickFrames())
            throw std::runtime_error("MS_TICK_PATTERN needs MS_FRAME_TICKS=1");
        Pattern p;
        const std::size_t size = std::strlen(mode);
        if (size >= sizeof p.text || mode[size - 1] == ',')
            throw std::runtime_error("MS_TICK_PATTERN: a list of tick counts, such as 1,1,1,2");
        std::memcpy(p.text, mode, size + 1);
        for (const char* at = p.text; *at;) {
            char* end = nullptr;
            const unsigned long number = std::strtoul(at, &end, 10);
            if (number < 1 || number > maxTicks || p.count == maxTicks * 8)
                throw std::runtime_error("MS_TICK_PATTERN: each entry is a tick count from 1 to 8");
            p.ticks[p.count++] = static_cast<unsigned>(number);
            at = *end == ',' ? end + 1 : end;
        }
        return new Pattern(p);
    }();
    return value;
}

// The next entry of the list, for the thread that plans. It is part of the
// clock: resetFrame starts the list again.
inline unsigned& patternNext() { return clock().patternIndex; }

// The frame time of the ticks: T1 gets whole microseconds.
inline std::int64_t patternFrameUs(unsigned ticks) { return static_cast<std::int64_t>(ticks) * tickUs; }

// Timer::Step runs after the present, so the game reads the step of T1 of
// the frame before. Its gate of HavokUpdate passes when that step holds a
// tick. The entry of a frame therefore runs the plan of the frame before:
// an entry never takes the plan of its own frame, and the plan keeps its
// ticks for the next frame. Every plan ends here: the plan of the wall time
// and a plan of the list.
inline void keepPlan(Clock& c, const FramePlan& plan, std::int64_t wallUs, double rate) {
    c.before = c.plan;
    c.previous = c.plan;
    c.plan = plan;
    c.plan.phase = c.phase;
    c.plannedTicks = plan.ticks;
    c.lastWallUs = wallUs;
    c.lastRate = rate;
}

// A plan of the list: the next entry gives the ticks. One tick is rate / hz
// seconds, also for the first tick: the clock has no partial tick. The wall
// time is not read. The clock keeps the plan, as planClock does.
inline FramePlan planPattern(const Pattern& pattern, Clock& c, std::int64_t wallUs, double rate) {
    FramePlan plan;
    plan.ticks = pattern.ticks[patternNext()];
    patternNext() = (patternNext() + 1) % pattern.count;
    plan.frameUs = patternFrameUs(plan.ticks);
    plan.firstSeconds = static_cast<float>(rate / hz);
    plan.tickSeconds = static_cast<float>(rate / hz);
    keepPlan(c, plan, wallUs, rate);
    return plan;
}

// Plans a frame of `wallUs` microseconds at the time rate `rate`. The frame
// wrapper calls this once per frame, before it writes the frame words. The
// plan of the frame before moves to `previous`: the entry of the Havok
// wrapper in this frame runs that plan.
inline FramePlan planClock(Clock& c, std::int64_t wallUs, double rate) {
    constexpr double tick = 1000000.0;
    constexpr double limit = maxTicks * tick;
    FramePlan plan;
    // Limit this frame, not the partial tick saved before the stall.
    double remaining = static_cast<double>(std::max<std::int64_t>(0, wallUs)) * hz;
    if (remaining > limit) {
        const double droppedUs = (remaining - limit) / hz;
        if (droppedUs >= 1.0)
            std::fprintf(stderr, "[physics] dropped_us=%.0f\n", droppedUs);
        plan.droppedUs = static_cast<std::int64_t>(droppedUs);
        remaining = limit;
    }
    // Carry the rounding debt instead of alternating zero and two ticks at a
    // 33,333 / 33,334 us boundary: the unfinished tick of the last frame ends
    // the first tick of this frame.
    // A frame of 33,333 us is one tick of 33,333.33 us: one microsecond of
    // slack (30 units) ends the tick. Without it, frames of exactly 33,333 us
    // give zero ticks.
    double needed = tick - c.phase;
    const double firstNeeded = needed;
    while (needed <= remaining + hz && plan.ticks < maxTicks) {
        remaining -= needed;
        needed = tick;
        ++plan.ticks;
    }
    if (plan.ticks) {
        plan.firstSeconds = static_cast<float>((c.scaled + firstNeeded * rate) / (hz * tick));
        plan.tickSeconds = static_cast<float>(rate / hz);
        c.phase = c.scaled = 0;
    }
    c.phase += remaining;
    c.scaled += remaining * rate;
    plan.frameUs = static_cast<std::int64_t>(plan.ticks) * tickUs;
    // Give the microseconds back on the third ticks: without them the sum of
    // T1 falls 10 us per second behind the wall time.
    c.micro += plan.ticks * (tick / hz - tickUs);
    while (c.micro >= 1.0) {
        ++plan.frameUs;
        c.micro -= 1.0;
    }
    keepPlan(c, plan, wallUs, rate);
    return plan;
}

// planFrame on the clock of the thread. The body of the plan is planClock on
// the clock `c`: the clock of the thread, or a copy of it for the plan of
// the next frame (driveHorizonSeconds). The clock keeps the wall time and
// the rate of the plan.
inline FramePlan planFrame(std::int64_t wallUs, double rate) {
    ++planCount();
    if (const Pattern* pattern = tickPattern()) {
        if (planCount() == 1)
            std::fprintf(stderr, "[physics] pattern=%s\n", pattern->text);
        return planPattern(*pattern, clock(), wallUs, rate);
    }
    return planClock(clock(), wallUs, rate);
}

// The world time of the ticks of a plan: the time from the start of its
// first tick to the end of its last.
inline float horizonOf(const FramePlan& plan) {
    return static_cast<float>(plan.firstSeconds + static_cast<double>(plan.ticks - 1) * plan.tickSeconds);
}

// The time that a command of the game update of this frame acts on: the
// ticks of the next Havok entry. The entry of frame N runs the plan of frame
// N - 1, so the command of frame N acts on `clock().plan`, in frame N + 1.
// A plan without a tick: the game update of the next frame does not run,
// because its dt is the time of that plan (0), so the command also acts on
// the ticks of the frame after. planClock on a copy of the clock predicts
// that plan with the wall time and the rate of the last plan; the copy keeps
// the clock of the thread. With MS_FRAME_TICKS=1 and MS_PHYSICS_HZ=30.
// The horizon is never 0: applyKeyFrame divides by the dt.
inline float driveHorizonSeconds() {
    const FramePlan& plan = clock().plan;
    if (plan.ticks) return horizonOf(plan);
    Clock next = clock();
    const FramePlan predicted = planClock(next, clock().lastWallUs, clock().lastRate);
    if (predicted.ticks) return horizonOf(predicted);
    return static_cast<float>(1.0 / hz);
}

// The Havok wrapper takes the plan of the frame before. An entry in a frame
// whose previous plan is empty runs no tick: the frame before planned no
// tick, or its entry took the plan of the frame before it. A second
// HavokUpdate in the same frame runs no tick. The plan of the current frame
// stays in the clock for the next frame.
inline FramePlan takePrevious() {
    const FramePlan plan = clock().previous;
    clock().previous = FramePlan{};
    return plan;
}

// MS_UPDATE_PER_TICK (update_per_tick.h): the wrapper of MotorStorm::Update
// reads the plan of the frame before the Havok entry does. A plan that the
// wrapper does not loop goes back for the Havok entry.
inline void give_back(const FramePlan& plan) { clock().previous = plan; }

// A pass of the wrapper of MS_UPDATE_PER_TICK holds one tick. The Havok entry
// of the pass takes this plan: one tick with the time of that tick.
inline void set_pass_tick(float seconds) {
    FramePlan plan;
    plan.ticks = 1;
    plan.frameUs = static_cast<std::int64_t>(static_cast<double>(seconds) * 1e6 + 0.5);
    plan.firstSeconds = plan.tickSeconds = seconds;
    clock().previous = plan;
}
} // namespace physics_clock
