// Fixture of MS_TICK_PATTERN (src/motorstorm/physics_clock.h).
// Usage: physics_pattern <case>
// One case per process: the switches are read once, at the first use.
//   one          pattern 1: every frame plans one tick, whatever the wall time
//   cycle        pattern 1,1,1,2: the ticks cycle 1,1,1,2
//   switch-off   no pattern: the plan equals the planner of the wall time
//   zero         a list with a 0 is refused
//   nine         a value above 8 is refused
//   needs-clock  the pattern needs MS_FRAME_TICKS=1 and MS_PHYSICS_HZ=30
//   line         the first plan prints one [physics] pattern line (stderr)
//   log-on       MS_FIDELITY_LOG=1: the fidelity log is on
//   log-off      MS_FIDELITY_LOG=0: the fidelity log is off
#include "physics_clock.h"

#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <algorithm>

namespace {
void put(const char* name, const char* value) {
#ifdef _WIN32
    _putenv_s(name, value);
#else
    setenv(name, value, 1);
#endif
}
int failures = 0;
void expect(bool ok, const char* what) {
    if (!ok) {
        std::printf("PATTERN FAIL %s\n", what);
        ++failures;
    }
}
bool sameBits(float a, float b) {
    std::uint32_t x, y;
    std::memcpy(&x, &a, 4);
    std::memcpy(&y, &b, 4);
    return x == y;
}

// The planner of the wall time as it was before MS_TICK_PATTERN: the body of
// planFrame at commit c4504ada. With the switch off the production plan
// must equal it bit for bit.
struct Reference {
    double phase = 0, scaled = 0, micro = 0;
    physics_clock::FramePlan plan, previous;
};
physics_clock::FramePlan reference(Reference& c, std::int64_t wallUs, double rate) {
    constexpr double tick = 1000000.0;
    constexpr double limit = physics_clock::maxTicks * tick;
    constexpr unsigned hz = physics_clock::hz;
    constexpr std::int64_t tickUs = physics_clock::tickUs;
    physics_clock::FramePlan plan;
    double remaining = static_cast<double>(std::max<std::int64_t>(0, wallUs)) * hz;
    if (remaining > limit) {
        const double droppedUs = (remaining - limit) / hz;
        plan.droppedUs = static_cast<std::int64_t>(droppedUs);
        remaining = limit;
    }
    double needed = tick - c.phase;
    const double firstNeeded = needed;
    while (needed <= remaining + hz && plan.ticks < physics_clock::maxTicks) {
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
    c.micro += plan.ticks * (tick / hz - tickUs);
    while (c.micro >= 1.0) {
        ++plan.frameUs;
        c.micro -= 1.0;
    }
    c.previous = c.plan;
    c.plan = plan;
    return plan;
}

void switches(const char* pattern, const char* frameTicks, const char* hz) {
    put("MS_TICK_PATTERN", pattern);
    put("MS_FRAME_TICKS", frameTicks);
    put("MS_PHYSICS_HZ", hz);
}

// Plans the wall times and returns true when the ticks equal `wanted`.
bool ticksAre(const std::initializer_list<std::int64_t>& walls, const unsigned* wanted, unsigned count) {
    physics_clock::resetFrame();
    unsigned i = 0;
    for (const auto wallUs : walls) {
        if (i == count) return false;
        const auto plan = physics_clock::planFrame(wallUs, 1.0);
        if (plan.ticks != wanted[i]) {
            std::printf("PATTERN frame %u: ticks %u, wanted %u\n", i, plan.ticks, wanted[i]);
            return false;
        }
        ++i;
    }
    return i == count;
}
} // namespace

int main(int argc, char** argv) {
    const char* name = argc > 1 ? argv[1] : "";
    if (!std::strcmp(name, "one")) {
        switches("1", "1", "30");
        const unsigned wanted[5] = {1, 1, 1, 1, 1};
        expect(ticksAre({33333, 40000, 0, 100000, 33334}, wanted, 5), "pattern 1: one tick in every frame");
        physics_clock::resetFrame();
        for (const auto wallUs : {33333, 40000, 0, 100000, 33334}) {
            const auto plan = physics_clock::planFrame(wallUs, 1.0);
            expect(plan.frameUs == physics_clock::tickUs, "frameUs is ticks x tickUs");
            expect(plan.droppedUs == 0, "droppedUs is 0");
            expect(sameBits(plan.firstSeconds, 1.0f / 30.0f) && sameBits(plan.tickSeconds, 1.0f / 30.0f),
                   "firstSeconds and tickSeconds are one tick of the rate");
        }
    } else if (!std::strcmp(name, "cycle")) {
        switches("1,1,1,2", "1", "30");
        const unsigned wanted[9] = {1, 1, 1, 2, 1, 1, 1, 2, 1};
        expect(ticksAre({0, 666666, 1000, 40000, 0, 50000, 90000, 10, 70000}, wanted, 9),
               "pattern 1,1,1,2 cycles, the wall time does not take part");
        physics_clock::resetFrame();
        physics_clock::planFrame(0, 1.0);
        physics_clock::planFrame(0, 1.0);
        physics_clock::planFrame(0, 1.0);
        const auto four = physics_clock::planFrame(0, 1.0);
        expect(four.ticks == 2 && four.frameUs == 2 * physics_clock::tickUs, "the frame of two ticks");
        // The Havok wrapper takes the plan of the frame before.
        const auto taken = physics_clock::takePrevious();
        expect(taken.ticks == 1 && taken.frameUs == physics_clock::tickUs, "previous holds the plan before");
        expect(physics_clock::clock().plan.ticks == 2, "the plan of the frame stays whole");
    } else if (!std::strcmp(name, "switch-off")) {
        switches("", "1", "30");
        const std::int64_t walls[] = {0, 1, 33333, 33334, 16667, 16666, 50000, 66666, 66667, 100000,
                                      200000, 266667, 0, 40000, 33000};
        for (const double rate : {1.0, 0.2}) {
            physics_clock::resetFrame();
            Reference ref;
            for (const auto wallUs : walls) {
                const auto plan = physics_clock::planFrame(wallUs, rate);
                const auto want = reference(ref, wallUs, rate);
                expect(plan.ticks == want.ticks && plan.frameUs == want.frameUs && plan.droppedUs == want.droppedUs &&
                           sameBits(plan.firstSeconds, want.firstSeconds) &&
                           sameBits(plan.tickSeconds, want.tickSeconds),
                       "no pattern: the plan of the wall time, bit for bit");
            }
        }
    } else if (!std::strcmp(name, "zero")) {
        switches("1,0,1", "1", "30");
        bool thrown = false;
        try {
            physics_clock::planFrame(33333, 1.0);
        } catch (const std::runtime_error& e) {
            thrown = std::strstr(e.what(), "MS_TICK_PATTERN") != nullptr;
        }
        expect(thrown, "a list with a 0 is refused with the name of the switch");
    } else if (!std::strcmp(name, "nine")) {
        switches("9", "1", "30");
        bool thrown = false;
        try {
            physics_clock::planFrame(33333, 1.0);
        } catch (const std::runtime_error& e) {
            thrown = std::strstr(e.what(), "MS_TICK_PATTERN") != nullptr;
        }
        expect(thrown, "a value above 8 is refused");
    } else if (!std::strcmp(name, "needs-clock")) {
        switches("1", "0", "30");
        bool thrown = false;
        try {
            physics_clock::planFrame(33333, 1.0);
        } catch (const std::runtime_error& e) {
            thrown = std::strstr(e.what(), "MS_TICK_PATTERN") != nullptr;
        }
        expect(thrown, "MS_FRAME_TICKS=0 is refused");
    } else if (!std::strcmp(name, "log-on") || !std::strcmp(name, "log-off")) {
        // The switch of the fidelity log (physics_clock::fidelityLogOn).
        const bool on = !std::strcmp(name, "log-on");
        switches("1", "1", "30");
        put("MS_FIDELITY_LOG", on ? "1" : "0");
        expect(physics_clock::fidelityLogOn() == on, "the switch of the fidelity log");
    } else if (!std::strcmp(name, "line")) {
        switches("1,1,1,2", "1", "30");
        for (unsigned i = 0; i < 5; ++i) physics_clock::planFrame(33333, 1.0);
    } else {
        std::printf("PATTERN FAIL unknown case %s\n", name);
        ++failures;
    }
    if (failures) {
        std::printf("PATTERN %s FAILED (%d)\n", name, failures);
        return 1;
    }
    std::printf("PATTERN %s ok\n", name);
    return 0;
}
