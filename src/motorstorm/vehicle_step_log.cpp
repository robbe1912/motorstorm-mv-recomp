#include "ppu_recomp.h"
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <stdexcept>

void game_original_havok_update(ppu_context*);
void game_original_havok_system_update(ppu_context*);
void game_original_action_pre_update(ppu_context*);
void game_original_action_post_post_update(ppu_context*);
void game_original_apply_car_action(ppu_context*);
void game_original_apply_bike_action(ppu_context*);

#ifdef MOTORSTORM_VEHICLE_STEP_FIXTURE
// scripts/check_vehicle_step_log.py compiles this file with the clock of its
// fixture. The fixture advances its clock by each frame.
std::chrono::steady_clock::time_point motorstorm_vehicle_step_fixture_now();
#endif

namespace {
std::chrono::steady_clock::time_point hostTime() {
#ifdef MOTORSTORM_VEHICLE_STEP_FIXTURE
    return motorstorm_vehicle_step_fixture_now();
#else
    return std::chrono::steady_clock::now();
#endif
}

// MS_VEHICLE_STEP_LOG=1 prints one [vstep] line for each second of game
// frames on the thread of the game. An unset value or 0 prints nothing. The
// wrappers read the float argument and one word of the action and write no
// guest memory.
bool logging() {
    static const bool value = [] {
        const char* mode = std::getenv("MS_VEHICLE_STEP_LOG");
        if (mode && std::strcmp(mode, "0") && std::strcmp(mode, "1"))
            throw std::runtime_error("MS_VEHICLE_STEP_LOG must be 0 or 1");
        return mode && std::strcmp(mode, "0") != 0;
    }();
    return value;
}

// VehicleAction::applyActionPreUpdate(float) 0x8A34BC stores the iteration
// count of Vehicle::update at this + 0x0C (stw at 0x8A3558 and 0x8A36FC) and
// the step unit in seconds at this + 0x10.
constexpr std::uint64_t count_offset = 0x0C;
constexpr std::uint64_t unit_offset = 0x10;
// An argument above this value selects the fixed count 8 (lfs at 0x8A34E0).
constexpr float fixed_limit = 0.01669449f;
// Substep buckets 0..6 hold exact counts; bucket 7 holds 7 and more.
constexpr std::size_t buckets = 8;
// Iteration count buckets 0..12 hold exact counts; bucket 13 holds 13 and more.
constexpr std::size_t count_buckets = 14;

float bitsToFloat(std::uint32_t bits) {
    float value = 0.0f;
    std::memcpy(&value, &bits, sizeof(value));
    return value;
}

struct Counts {
    std::uint64_t frames = 0;                 // HavokUpdate calls with one step or more
    std::uint64_t skipped = 0;                // HavokUpdate calls without a step
    std::uint64_t substeps[buckets]{};        // HavokSystem::Update calls per frame
    std::uint64_t pre = 0;                    // applyActionPreUpdate calls
    std::uint64_t fixed = 0;                  // of them with an argument above fixed_limit
    std::uint64_t counts[count_buckets]{};    // iteration count of Vehicle::update (0..13+)
    std::uint64_t velocities = 0;             // applyActionPostPostUpdate calls
    std::uint64_t car = 0;                    // applyCarAction calls
    std::uint64_t bike = 0;                   // applyBikeAction calls
    std::uint32_t chassis_max = 0;            // car + bike calls of one frame
    double dt_sum = 0.0, dt_max = 0.0;        // argument of applyActionPreUpdate, seconds
    double unit_sum = 0.0, unit_max = 0.0;    // stored unit at action + 0x10, seconds
};
Counts counts{};
// Calls since the start of the HavokUpdate call that runs now.
struct Frame { std::uint32_t substeps = 0, chassis = 0; } frame;

void add(std::uint64_t* histogram, std::size_t size, std::uint64_t value) {
    ++histogram[value < size ? static_cast<std::size_t>(value) : size - 1];
}

void histogram(char* text, std::size_t capacity, const std::uint64_t* values, std::size_t size) {
    std::size_t used = 0;
    for (std::size_t index = 0; index != size; ++index) {
        const int written = std::snprintf(text + used, capacity - used, index == 0 ? "%llu" : "/%llu",
                                          static_cast<unsigned long long>(values[index]));
        if (written < 0 || static_cast<std::size_t>(written) >= capacity - used)
            throw std::runtime_error("Vehicle step histogram does not fit its text");
        used += static_cast<std::size_t>(written);
    }
}

// One line for each second of the thread that calls HavokUpdate: the frame
// count, the two histograms, the call counts, and the mean and the maximum of
// the half step and stored unit in milliseconds. The first line comes after the
// first full second.
void print(std::int64_t elapsedUs) {
    char substeps[192], countsText[256];
    histogram(substeps, sizeof(substeps), counts.substeps, buckets);
    histogram(countsText, sizeof(countsText), counts.counts, count_buckets);
    const double mean = counts.pre ? counts.dt_sum / static_cast<double>(counts.pre) : 0.0;
    const double unitMean = counts.pre ? counts.unit_sum / static_cast<double>(counts.pre) : 0.0;
    std::fprintf(stderr,
                 "[vstep] wall_us=%lld frames=%llu skip=%llu substeps=%s pre=%llu fixed=%llu n=%s "
                 "vel=%llu chassis=%llu car=%llu bike=%llu chassis_max_frame=%u "
                 "pre_dt_ms=%.3f/%.3f unit_ms=%.3f/%.3f\n",
                 static_cast<long long>(elapsedUs),
                 static_cast<unsigned long long>(counts.frames),
                 static_cast<unsigned long long>(counts.skipped), substeps,
                 static_cast<unsigned long long>(counts.pre),
                 static_cast<unsigned long long>(counts.fixed), countsText,
                 static_cast<unsigned long long>(counts.velocities),
                 static_cast<unsigned long long>(counts.car + counts.bike),
                 static_cast<unsigned long long>(counts.car),
                 static_cast<unsigned long long>(counts.bike),
                 static_cast<unsigned>(counts.chassis_max), mean * 1000.0,
                 counts.dt_max * 1000.0, unitMean * 1000.0, counts.unit_max * 1000.0);
    counts = Counts{};
}
} // namespace

// HavokUpdate(Construct*) 0x4F0BF0: one game frame of physics.
void motorstorm_observe_havok_update(ppu_context* context) {
    if (!logging()) {
        game_original_havok_update(context);
        return;
    }
    game_original_havok_update(context);
    if (frame.substeps == 0)
        ++counts.skipped;
    else
        ++counts.frames;
    add(counts.substeps, buckets, frame.substeps);
    if (frame.chassis > counts.chassis_max) counts.chassis_max = frame.chassis;
    frame = Frame{};
    static std::chrono::steady_clock::time_point lineStart{};
    static bool started = false;
    const auto now = hostTime();
    if (!started) {
        started = true;
        lineStart = now;
        return;
    }
    if (now - lineStart < std::chrono::seconds(1)) return;
    print(std::chrono::duration_cast<std::chrono::microseconds>(now - lineStart).count());
    lineStart = now;
}

// HavokSystem::Update(float) 0x4F05D0: one call per step of the world.
void motorstorm_observe_havok_system_update(ppu_context* context) {
    if (logging()) ++frame.substeps;
    game_original_havok_system_update(context);
}

// VehicleAction::applyActionPreUpdate(float) 0x8A34BC: the start of one half
// step of a vehicle. r3 is the action.
void motorstorm_observe_action_pre_update(ppu_context* context) {
    if (!logging()) {
        game_original_action_pre_update(context);
        return;
    }
    const std::uint64_t action = context->gpr[3];
    const double dt = static_cast<float>(context->fpr[1]);
    game_original_action_pre_update(context);
    ++counts.pre;
    if (dt > fixed_limit) ++counts.fixed;
    counts.dt_sum += dt;
    if (dt > counts.dt_max) counts.dt_max = dt;
    add(counts.counts, count_buckets, vm_read32(action + count_offset));
    const double unit = bitsToFloat(vm_read32(action + unit_offset));
    counts.unit_sum += unit;
    if (unit > counts.unit_max) counts.unit_max = unit;
}

// VehicleAction::applyActionPostPostUpdate() 0x8A3CEC: sets the velocity of
// the body.
void motorstorm_observe_action_post_post_update(ppu_context* context) {
    if (logging()) ++counts.velocities;
    game_original_action_post_post_update(context);
}

// GameVehicleAction::applyCarAction(float) 0x655258: chassis forces and
// torques of a car, scaled by the half step.
void motorstorm_observe_apply_car_action(ppu_context* context) {
    if (logging()) {
        ++counts.car;
        ++frame.chassis;
    }
    game_original_apply_car_action(context);
}

// GameVehicleAction::applyBikeAction(float) 0x655B2C: the same for a bike.
void motorstorm_observe_apply_bike_action(ppu_context* context) {
    if (logging()) {
        ++counts.bike;
        ++frame.chassis;
    }
    game_original_apply_bike_action(context);
}
