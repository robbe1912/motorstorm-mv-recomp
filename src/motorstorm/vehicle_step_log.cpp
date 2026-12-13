#include "ppu_recomp.h"
#include <atomic>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <stdexcept>
#if defined(_WIN32) && !defined(MOTORSTORM_VEHICLE_STEP_FIXTURE)
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#else
#include <functional>
#include <thread>
#endif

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
constexpr std::memory_order relaxed = std::memory_order_relaxed;

std::chrono::steady_clock::time_point hostTime() {
#ifdef MOTORSTORM_VEHICLE_STEP_FIXTURE
    return motorstorm_vehicle_step_fixture_now();
#else
    return std::chrono::steady_clock::now();
#endif
}

// The identifier of the host thread that calls: the thread id of Windows, or
// the hash of the thread on the other systems and in the fixture build.
std::uint64_t hostThreadId() {
#if defined(_WIN32) && !defined(MOTORSTORM_VEHICLE_STEP_FIXTURE)
    return GetCurrentThreadId();
#else
    return std::hash<std::thread::id>{}(std::this_thread::get_id());
#endif
}

// MS_VEHICLE_STEP_LOG=1 prints one [vstep] line for each second of game
// frames on each thread that calls HavokUpdate. An unset value or 0 prints
// nothing. The wrappers read the float argument and two words of the action
// and write no guest memory.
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

// The counters are atomic: two PPU threads can run a wrapped function at the
// same time, and each count stays exact. Each line holds the counts of all
// threads since the previous line of any thread. A line takes its values one
// after the other, so a count of another thread can fall into the next line.
struct Counts {
    std::atomic<std::uint64_t> frames{0};                 // HavokUpdate calls with one step or more
    std::atomic<std::uint64_t> skipped{0};                // HavokUpdate calls without a step
    std::atomic<std::uint64_t> substeps[buckets]{};       // HavokSystem::Update calls per frame
    std::atomic<std::uint64_t> pre{0};                    // applyActionPreUpdate calls
    std::atomic<std::uint64_t> fixed{0};                  // of them with an argument above fixed_limit
    std::atomic<std::uint64_t> counts[count_buckets]{};   // iteration count of Vehicle::update (0..13+)
    std::atomic<std::uint64_t> velocities{0};             // applyActionPostPostUpdate calls
    std::atomic<std::uint64_t> car{0};                    // applyCarAction calls
    std::atomic<std::uint64_t> bike{0};                   // applyBikeAction calls
    std::atomic<std::uint32_t> chassis_max{0};            // car + bike calls of one frame
    std::atomic<double> dt_sum{0.0}, dt_max{0.0};         // argument of applyActionPreUpdate, seconds
    std::atomic<double> unit_sum{0.0}, unit_max{0.0};     // stored unit at action + 0x10, seconds
};
Counts counts{};
// Calls since the start of the HavokUpdate call that runs on this thread.
struct Frame { std::uint32_t substeps = 0, chassis = 0; };
thread_local Frame frame;

// The value of the counter, then 0 in the counter. A line takes each count once.
template <typename T>
T take(std::atomic<T>& counter) {
    return counter.exchange(T(0), relaxed);
}

void add(std::atomic<std::uint64_t>* histogram, std::size_t size, std::uint64_t value) {
    histogram[value < size ? static_cast<std::size_t>(value) : size - 1].fetch_add(1, relaxed);
}

// Adds `value` to the sum. The loop keeps the add of a thread when another
// thread changes the sum at the same time.
void addSum(std::atomic<double>& sum, double value) {
    double current = sum.load(relaxed);
    while (!sum.compare_exchange_weak(current, current + value, relaxed)) {
    }
}

// Raises the maximum to `value`. The loop keeps the raise of a thread when
// another thread raises the maximum at the same time.
template <typename T>
void raiseMax(std::atomic<T>& largest, T value) {
    T current = largest.load(relaxed);
    while (value > current && !largest.compare_exchange_weak(current, value, relaxed)) {
    }
}

void histogram(char* text, std::size_t capacity, std::atomic<std::uint64_t>* values, std::size_t size) {
    std::size_t used = 0;
    for (std::size_t index = 0; index != size; ++index) {
        const int written = std::snprintf(text + used, capacity - used, index == 0 ? "%llu" : "/%llu",
                                          static_cast<unsigned long long>(take(values[index])));
        if (written < 0 || static_cast<std::size_t>(written) >= capacity - used)
            throw std::runtime_error("Vehicle step histogram does not fit its text");
        used += static_cast<std::size_t>(written);
    }
}

// One line for each second of a thread that calls HavokUpdate: the frame
// count, the two histograms, the call counts, the mean and the maximum of the
// half step and stored unit in milliseconds, and the identifier of the host
// thread. The first line comes after the first full second.
void print(std::int64_t elapsedUs) {
    char substeps[192], countsText[256];
    histogram(substeps, sizeof(substeps), counts.substeps, buckets);
    histogram(countsText, sizeof(countsText), counts.counts, count_buckets);
    const std::uint64_t frames = take(counts.frames), skipped = take(counts.skipped),
                          pre = take(counts.pre), fixed = take(counts.fixed);
    const std::uint64_t velocities = take(counts.velocities), car = take(counts.car),
                          bike = take(counts.bike);
    const std::uint32_t chassisMax = take(counts.chassis_max);
    const double dtSum = take(counts.dt_sum), dtMax = take(counts.dt_max);
    const double unitSum = take(counts.unit_sum), unitMax = take(counts.unit_max);
    const double mean = pre ? dtSum / static_cast<double>(pre) : 0.0;
    const double unitMean = pre ? unitSum / static_cast<double>(pre) : 0.0;
    std::fprintf(stderr,
                 "[vstep] wall_us=%lld frames=%llu skip=%llu substeps=%s pre=%llu fixed=%llu n=%s "
                 "vel=%llu chassis=%llu car=%llu bike=%llu chassis_max_frame=%u "
                 "pre_dt_ms=%.3f/%.3f unit_ms=%.3f/%.3f tid=%llu\n",
                 static_cast<long long>(elapsedUs),
                 static_cast<unsigned long long>(frames),
                 static_cast<unsigned long long>(skipped), substeps,
                 static_cast<unsigned long long>(pre),
                 static_cast<unsigned long long>(fixed), countsText,
                 static_cast<unsigned long long>(velocities),
                 static_cast<unsigned long long>(car + bike),
                 static_cast<unsigned long long>(car),
                 static_cast<unsigned long long>(bike),
                 chassisMax, mean * 1000.0, dtMax * 1000.0, unitMean * 1000.0,
                 unitMax * 1000.0, static_cast<unsigned long long>(hostThreadId()));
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
        counts.skipped.fetch_add(1, relaxed);
    else
        counts.frames.fetch_add(1, relaxed);
    add(counts.substeps, buckets, frame.substeps);
    raiseMax(counts.chassis_max, frame.chassis);
    frame = Frame{};
    static thread_local std::chrono::steady_clock::time_point lineStart{};
    static thread_local bool started = false;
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
    counts.pre.fetch_add(1, relaxed);
    if (dt > fixed_limit) counts.fixed.fetch_add(1, relaxed);
    addSum(counts.dt_sum, dt);
    raiseMax(counts.dt_max, dt);
    add(counts.counts, count_buckets, vm_read32(action + count_offset));
    const double unit = bitsToFloat(vm_read32(action + unit_offset));
    addSum(counts.unit_sum, unit);
    raiseMax(counts.unit_max, unit);
}

// VehicleAction::applyActionPostPostUpdate() 0x8A3CEC: sets the velocity of
// the body.
void motorstorm_observe_action_post_post_update(ppu_context* context) {
    if (logging()) counts.velocities.fetch_add(1, relaxed);
    game_original_action_post_post_update(context);
}

// GameVehicleAction::applyCarAction(float) 0x655258: chassis forces and
// torques of a car, scaled by the half step.
void motorstorm_observe_apply_car_action(ppu_context* context) {
    if (logging()) {
        counts.car.fetch_add(1, relaxed);
        ++frame.chassis;
    }
    game_original_apply_car_action(context);
}

// GameVehicleAction::applyBikeAction(float) 0x655B2C: the same for a bike.
void motorstorm_observe_apply_bike_action(ppu_context* context) {
    if (logging()) {
        counts.bike.fetch_add(1, relaxed);
        ++frame.chassis;
    }
    game_original_apply_bike_action(context);
}
