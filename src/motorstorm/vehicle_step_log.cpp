#include "ppu_recomp.h"
#include "physics_clock.h"
#include "character_tick.h"
#include "main_split.h"
#include "update_per_tick.h"
#include "fidelity_log.h"
#include "transform_jobs.h"
#include <algorithm>
#include <cmath>
#include <atomic>
#include <cstdarg>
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

// Defined with the arm limit and the ragdoll feedback per tick below.
namespace {
bool armRagdollLimitOn();
[[maybe_unused]] bool armRagdollPerTickOn();
void armRagdollPerTickEntry();
void armRagdollPerTickLine();
void armRagdollPerTickTick(ppu_context*, float, bool);
[[maybe_unused]] bool armRagdollDtTickOn();
void armRagdollDtEntry();
void armRagdollDtTick(float);
[[maybe_unused]] bool armRagdollDtPlanOn();
void armRagdollDtPlanFeedback(ppu_context*);
void armRagdollDtPlanCount();
[[maybe_unused]] bool armRagdollTickDriveOn();
void armRagdollTickDriveEntry();
void armRagdollTickDriveTick(ppu_context*, float, bool);
void armRagdollTickDriveLine();
void armRagdollTickDriveStart(ppu_context*);
void armRagdollTickDriveFeedback(ppu_context*);
void armRagdollTickDriveSave(ppu_context*);
}
void game_original_ragdoll_feedback(ppu_context*);
void game_original_drive_to_pose(ppu_context*);

void game_original_havok_update(ppu_context*, float tick_seconds);
void game_original_havok_system_update(ppu_context*);
void game_original_action_pre_update(ppu_context*);
void game_original_action_post_post_update(ppu_context*);
void game_original_apply_car_action(ppu_context*);
void game_original_apply_bike_action(ppu_context*);
void game_original_chase_update(ppu_context*, unsigned chase_ticks, const physics_clock::ChaseInput* past);
void game_original_chase_init(ppu_context*);
void game_original_ik_fixup(ppu_context*);
void game_original_do_arm_ik(ppu_context*);
void game_original_do_foot_ik(ppu_context*);
void game_original_hierarchy_get(ppu_context*);
void game_original_evaluate_hierarchy(ppu_context*);
void game_original_apply_ragdoll(ppu_context*);
void game_original_transform_local_to_world(ppu_context*);

void game_original_pose_model_space(ppu_context*);
void game_original_ragdoll_pose_model_space(ppu_context*);
void game_original_animated_update(ppu_context*);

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

// MS_VEHICLE_TRAJECTORY=1 prints one [vtraj] line after each complete world
// step of the physics clock: the world state of each vehicle with an action.
// An unset value or 0 prints nothing and reads no guest memory. The line
// needs the complete step of MS_PHYSICS_HZ=30: the game clock without it
// steps the world by the length of each frame.
bool trajectory() {
    static const bool value = [] {
        const char* mode = std::getenv("MS_VEHICLE_TRAJECTORY");
        if (mode && std::strcmp(mode, "0") && std::strcmp(mode, "1"))
            throw std::runtime_error("MS_VEHICLE_TRAJECTORY must be 0 or 1");
        const bool on = mode && std::strcmp(mode, "0") != 0;
        if (on && !physics_clock::enabled())
            throw std::runtime_error("MS_VEHICLE_TRAJECTORY needs MS_PHYSICS_HZ=30");
        return on;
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

// The trajectory reads words that the game reads in the same HavokUpdate
// call on the same thread after the step: GameVehicleSystem::VisualUpdate
// (0x64F3B4) reads active, the action, the vehicle and the body, then
// ChassisState::setDynamics (0x89C88C) copies the state of the body. The
// entries of the global offset table use the TOC of HavokUpdate (0xE8A6C0
// in the debug ELF).
constexpr std::uint64_t vehicleSystemSlot = 0x19BC;  // g_pGameVehicleSystem 0x10138E80
constexpr std::uint64_t raceManagerSlot = 0x6178;    // g_pAIRaceManager 0x10138DA8, at TOC - 0x6178
// GameVehicleSystem: 16 slots of 0x58 bytes (CreateVehicle 0x6507BC, DeleteVehicle
// 0x651CF8). DeleteVehicle clears active and the action.
constexpr unsigned vehicleSlots = 16;
constexpr std::uint64_t slotStride = 0x58;
constexpr std::uint64_t stateOffset = 0x08;   // VehicleState*: GetType 0x64F2E0 reads its first word
constexpr std::uint64_t activeOffset = 0x10;  // uint8_t
constexpr std::uint64_t actionOffset = 0x14;  // GameVehicleAction*
constexpr std::uint64_t idOffset = 0x18;      // int32_t vehicleID = 0x00F0C0FF + slot
// GameVehicleAction (0x6550F8) keeps its rigid body at +0x08.
constexpr std::uint64_t actionBodyOffset = 0x08;
// hkRigidBody: GetPosition 0x64EF58 reads the translation at +0xE0,
// GetLinearVelocity 0x64F1CC reads +0x180 and GetAngularVelocity 0x64F214
// reads +0x190. The columns X, Y and Z of the rotation start at +0xB0.
constexpr std::uint64_t bodyRotation = 0xB0, bodyPosition = 0xE0;
constexpr std::uint64_t bodyLinear = 0x180, bodyAngular = 0x190;
// AIRACEMANAGER: GetPlayer 0x151174 reads the player index at +0x66E0 and the
// driver count at +0x04, and returns this + 0x10 + index * 0x450. The driver
// entry keeps its vehicleID at +0x7C: IsVehicleTouchingOther 0x15374C passes
// that word to GameVehicleSystem::GetTransform (0x652154).
constexpr std::uint64_t managerDrivers = 0x04;
constexpr std::uint64_t managerPlayer = 0x66E0;
constexpr std::uint64_t driverStride = 0x450, driverVehicle = 0x10 + 0x7C, driverEid = 0x10 + 0x78;

float guestFloat(std::uint64_t address) {
    return bitsToFloat(vm_read32(address));
}

// A word of the driver entry of the player. The driver entries of
// AIRACEMANAGER start at +0x10 and are 0x450 bytes apart; the player index is
// at +0x66E0 and the driver count at +0x04. 0 without a race manager or
// without a player.
std::uint32_t playerDriverWord(ppu_context* context, std::uint64_t offset) {
    const std::uint64_t manager = vm_read32(vm_read32(context->gpr[2] - raceManagerSlot));
    if (!manager) return 0;
    const std::int32_t index = static_cast<std::int32_t>(vm_read32(manager + managerPlayer));
    const std::int32_t drivers = static_cast<std::int32_t>(vm_read32(manager + managerDrivers));
    if (index < 0 || index >= drivers) return 0;
    return vm_read32(manager + offset + static_cast<std::uint64_t>(index) * driverStride);
}

// The vehicleID of the player: the word +0x7C of its driver entry.
std::uint32_t playerVehicle(ppu_context* context) {
    return playerDriverWord(context, driverVehicle);
}

// The EID of the vehicle of the player: the word +0x78 of its driver entry, the
// result of AIRACEMANAGER::GetPlayerOrFakePlayerEID (0x1583CC). The rider is
// the Character with this EID at +0x310: Character::SetAttachedVehicle(int)
// (0x238AD8) stores it there, and Character::ApplyRagdoll (0x237FC4) finds the
// driver entry with it (AIRACEMANAGER::GetDriverPtrFromEID 0x15161C compares
// the word +0x78). The EID is not the vehicleID: Supervisor::ResolveEntityID
// (0x629048) reads the type in the upper half of an EID and the index in the
// lower half.
std::uint32_t playerEid(ppu_context* context) {
    return playerDriverWord(context, driverEid);
}

// Adds the result of snprintf to `used`. Throws when the text does not fit.
void appended(std::size_t& used, int written, std::size_t capacity) {
    if (written < 0 || static_cast<std::size_t>(written) >= capacity - used)
        throw std::runtime_error("Vehicle trajectory does not fit its line");
    used += static_cast<std::size_t>(written);
}

// One [vtraj] line after each complete step of a thread: the frame and the
// number of the step on the thread, the step in milliseconds, the vehicleID
// of the player, and each active vehicle with an action and a body. The
// position is in meters in the world frame, the linear velocity in m/s and
// the angular velocity in rad/s. rot holds the columns X, Y and Z of the
// body in the world frame. The line goes out with one write.
// A crash and its reset move a vehicle in one step. A move of more than
// respawnMetres between two steps of a thread prints one [vrespawn] line
// before the [vtraj] line: the vehicle, the step, the positions before and
// after, and the distance in meters.
constexpr float respawnMetres = 5.0f;
void printTrajectory(ppu_context* context, std::uint64_t frame, unsigned tick, float seconds) {
    const std::uint64_t system = vm_read32(vm_read32(context->gpr[2] + vehicleSystemSlot));
    std::uint64_t bodies[vehicleSlots] = {};
    unsigned vehicles = 0;
    if (system) {
        for (unsigned slot = 0; slot != vehicleSlots; ++slot) {
            const std::uint64_t state = system + slot * slotStride;
            const std::uint64_t action = vm_read8(state + activeOffset) ? vm_read32(state + actionOffset) : 0;
            bodies[slot] = action ? vm_read32(action + actionBodyOffset) : 0;
            if (bodies[slot]) ++vehicles;
        }
    }
    const std::uint32_t playerId = system ? playerVehicle(context) : 0;
    static thread_local float lastPosition[vehicleSlots][3];
    static thread_local bool seen[vehicleSlots] = {};
    for (unsigned slot = 0; system && slot != vehicleSlots; ++slot) {
        if (!bodies[slot]) continue;
        const std::uint64_t body = bodies[slot];
        const float x = guestFloat(body + bodyPosition), y = guestFloat(body + bodyPosition + 4),
                    z = guestFloat(body + bodyPosition + 8);
        const float dx = x - lastPosition[slot][0], dy = y - lastPosition[slot][1],
                    dz = z - lastPosition[slot][2];
        const float square = dx * dx + dy * dy + dz * dz;
        if (seen[slot] && square > respawnMetres * respawnMetres) {
            char marker[256];
            const int n = std::snprintf(marker, sizeof(marker),
                                        "[vrespawn] f=%llu k=%u id=%08X from=%.3f,%.3f,%.3f to=%.3f,%.3f,%.3f dist=%.1f\n",
                                        static_cast<unsigned long long>(frame), tick,
                                        static_cast<unsigned>(vm_read32(system + slot * slotStride + idOffset)),
                                        lastPosition[slot][0], lastPosition[slot][1], lastPosition[slot][2],
                                        x, y, z, static_cast<double>(std::sqrt(square)));
            if (n > 0) std::fwrite(marker, 1, static_cast<std::size_t>(n), stderr);
        }
        lastPosition[slot][0] = x;
        lastPosition[slot][1] = y;
        lastPosition[slot][2] = z;
        seen[slot] = true;
    }
    char line[16384];
    std::size_t used = 0;
    appended(used, std::snprintf(line, sizeof(line), "[vtraj] f=%llu k=%u step_ms=%.3f pl=%08X n=%u",
                                 static_cast<unsigned long long>(frame), tick,
                                 static_cast<double>(seconds) * 1000.0, static_cast<unsigned>(playerId),
                                 vehicles), sizeof(line));
    for (unsigned slot = 0; system && slot != vehicleSlots; ++slot) {
        if (!bodies[slot]) continue;
        const std::uint64_t state = system + slot * slotStride, body = bodies[slot];
        const std::uint32_t id = vm_read32(state + idOffset);
        const std::uint64_t vehicleState = vm_read32(state + stateOffset);
        appended(used, std::snprintf(line + used, sizeof(line) - used,
                                     " id=%08X p=%u ty=%d pos=%.3f,%.3f,%.3f "
                                     "rot=%.3f,%.3f,%.3f,%.3f,%.3f,%.3f,%.3f,%.3f,%.3f "
                                     "lin=%.3f,%.3f,%.3f ang=%.3f,%.3f,%.3f",
                                     static_cast<unsigned>(id), static_cast<unsigned>(id == playerId),
                                     vehicleState ? static_cast<int>(static_cast<std::int32_t>(vm_read32(vehicleState))) : -1,
                                     guestFloat(body + bodyPosition), guestFloat(body + bodyPosition + 4),
                                     guestFloat(body + bodyPosition + 8), guestFloat(body + bodyRotation),
                                     guestFloat(body + bodyRotation + 4), guestFloat(body + bodyRotation + 8),
                                     guestFloat(body + bodyRotation + 0x10), guestFloat(body + bodyRotation + 0x14),
                                     guestFloat(body + bodyRotation + 0x18), guestFloat(body + bodyRotation + 0x20),
                                     guestFloat(body + bodyRotation + 0x24), guestFloat(body + bodyRotation + 0x28),
                                     guestFloat(body + bodyLinear), guestFloat(body + bodyLinear + 4),
                                     guestFloat(body + bodyLinear + 8), guestFloat(body + bodyAngular),
                                     guestFloat(body + bodyAngular + 4), guestFloat(body + bodyAngular + 8)),
                 sizeof(line));
    }
    appended(used, std::snprintf(line + used, sizeof(line) - used, " tid=%llu\n",
                                 static_cast<unsigned long long>(hostThreadId())), sizeof(line));
    std::fwrite(line, 1, used, stderr);
}

// Accumulate 30 times the elapsed microseconds. One tick costs 1,000,000
// units. Keep the scaled part of an unfinished tick across a time-rate change.
struct WorldClock {
    std::uint64_t construct = 0;
    std::uint32_t globals = 0;
    double phase = 0;
    double scaled = 0;
    std::uint64_t sample = 0;
    double lastRate = 0;
};

// The chase update follows HavokUpdate on the same thread. A frame can
// complete zero or more ticks before the camera reads the vehicle state.
thread_local std::uint64_t trajectoryFrame = 0, trajectoryTick = 0;
struct ChaseSample {
    std::uint64_t frame = 0, tick = 0;
    std::uint32_t camera = 0, vehicle = 0, component = 0;
};
thread_local ChaseSample lastChase;

// The Havok frame and the tick of the last entry of any thread that completed
// a tick. The arm trace (end of this file) prints them for a thread that runs
// no Havok entry and has zeros in the thread-local counters above.
std::atomic<std::uint64_t> publishedFrame{0}, publishedTick{0};
bool armTrace();
// The fidelity log (MS_FIDELITY_LOG): the lines of one tick of the world step.
void fidelityTickLine(ppu_context* context);
void fidelityRider(ppu_context* context);
void fidelityCameraSample(std::uint32_t camera);
void publishTick() {
    publishedTick.store(trajectoryTick, relaxed);
    publishedFrame.store(trajectoryFrame, relaxed);
}

// The facts of the last Havok entry of a thread, for the arm trace: the frame
// time f1 at the entry, the ticks it ran and its calls of HavokSystem::Update
// (the sub-steps).
struct HavokEntry {
    float dt = 0.0f;
    unsigned ticks = 0, substeps = 0;
    std::uint64_t tickAtEntry = 0;
};
thread_local HavokEntry entryFact;

// The plan of the present that the game reads. The Havok entry of a frame
// takes the plan of the frame before (physics_clock::takePrevious, the lost
// ticks of docs/NATIVE_GAME.md). `frame` is the Havok frame that ran it.
struct PresentPlan {
    std::uint64_t frame = 0;
    unsigned ticks = 0;
};
thread_local PresentPlan presentPlan;

struct ChaseHistory {
    physics_clock::ChaseInput inputs[physics_clock::maxTicks - 1];
    unsigned count = 0;
    std::uint32_t chassis = 0;
};
thread_local ChaseHistory history;

// GetVehicleState (0x64DFDC) returns slot + 8. The chase camera reads
// the chassis at +4 from that address. Never retain a guest pointer to read later.
std::uint32_t chaseChassis(ppu_context* context, std::uint32_t vehicle) {
    const unsigned slot = vehicle - 0x00F0C0FFu;
    if (slot >= vehicleSlots) return 0;
    const auto system = vm_read32(vm_read32(context->gpr[2] + vehicleSystemSlot));
    const auto entry = system + slot * slotStride;
    if (!system || !vm_read8(entry + activeOffset) || vm_read32(entry + idOffset) != vehicle)
        return 0;
    return vm_read32(entry + stateOffset + 4);
}

void saveChaseInput(ppu_context* context) {
    if (!lastChase.frame || lastChase.frame + 1 != trajectoryFrame) return;
    const auto chassis = chaseChassis(context, lastChase.vehicle);
    if (!chassis || (history.count && chassis != history.chassis)) return;
    history.chassis = chassis;
    auto& input = history.inputs[history.count++];
    std::memcpy(input.velocity, vm_base + chassis + 0x10, 16);
    std::memcpy(input.position, vm_base + chassis + 0x20, 16);
    std::memcpy(input.direction, vm_base + chassis + 0xD0, 16);
    input.forward = guestFloat(chassis + 0x100);
}

void advancePlannedWorld(ppu_context*, std::uint64_t construct, std::uint32_t globals, bool trace);

// MS_UPDATE_PER_TICK (update_per_tick.h): the Havok entry of a pass of the
// wrapper of MotorStorm::Update. The pass holds a plan of one tick
// (physics_clock::set_pass_tick). The wrapper opened the Havok frame before
// the first pass and publishes the present plan after the last pass. The
// game update of the pass runs the sync and the character update: this path
// runs the step and the lines of one tick only.
void updatePass(ppu_context* context, std::uint64_t construct, bool trace) {
    const physics_clock::FramePlan tick = physics_clock::takePrevious();
    update_per_tick::count(update_per_tick::ticks);
    const float seconds = tick.firstSeconds;
    // The guest function returns void and can overwrite its r3 argument.
    context->gpr[3] = construct;
    game_original_havok_update(context, seconds);
    ++trajectoryTick;
    if (physics_clock::fidelityLogOn()) fidelityTickLine(context);
    if (trace) printTrajectory(context, trajectoryFrame, static_cast<unsigned>(trajectoryTick), seconds);
}

void advanceWorld(ppu_context* context, bool trace) {
    static thread_local WorldClock clock;
    const auto construct = context->gpr[3];
    // HavokUpdate reads g_pGlobalVars at TOC + 0x19C8. T1 starts at +0x50.
    const auto globals = vm_read32(vm_read32(context->gpr[2] + 0x19C8));
    // The first call, or another Havok system, starts the accumulator. The
    // clock of the plan belongs to the frame wrapper of the thread: a first
    // call after a plan keeps that plan.
    if (clock.construct != construct || clock.globals != globals) {
        clock = WorldClock{construct, globals};
        lastChase = {};
    }
    if (!globals) {
        game_original_havok_update(context, 0);
        return;
    }
    if (update_per_tick::pass_active()) {
        // MS_UPDATE_PER_TICK: one tick of a pass of the update wrapper.
        updatePass(context, construct, trace);
        return;
    }
    if (physics_clock::wholeTickFrames()) {
        advancePlannedWorld(context, construct, globals, trace);
        return;
    }
    // Timer::Step (0x673704) saves the unscaled system time at T1 + 0.
    // The step at +0x10 loses up to 5 us of wall time at the death camera rate.
    const auto sample = vm_read64(globals + 0x50);
    const auto us = static_cast<std::int64_t>(vm_read64(globals + 0x60));
    const auto mode = vm_read32(globals + 0x68);
    const double currentRate = mode ? bitsToFloat(vm_read32(mode + 0x14)) : 1.0;
    const auto previous = clock.sample;
    const double lastRate = clock.lastRate;
    clock.sample = sample;
    clock.lastRate = currentRate;
    if (us <= 0 || vm_read8(globals + 0x6C) || !(currentRate > 0)) {
        clock.phase = clock.scaled = 0;
        lastChase = {};
        return;
    }
    // A mode change can follow Timer::Step. Use the rate that produced the
    // recorded step. Do not count time from a frame with no world update.
    double rate = currentRate;
    double wallUs = static_cast<double>(us) / rate;
    if (previous && sample > previous) {
        const double elapsed = static_cast<double>(sample - previous);
        const auto matches = [elapsed, us](double candidate) {
            const double fraction = elapsed * candidate - static_cast<double>(us);
            return fraction >= 0 && fraction < 1;
        };
        if (matches(currentRate)) {
            wallUs = elapsed;
        } else if (matches(lastRate)) {
            wallUs = elapsed;
            rate = lastRate;
        }
    }
    // A 200 ms frame needs six complete pre/world/post/construct sequences.
    // Limit recovery from a long stall. Do not feed a large step to the world.
    constexpr double tick = 1000000.0;
    constexpr double limit = physics_clock::maxTicks * tick;
    double remaining = wallUs * physics_clock::hz;
    // Limit this frame, not the partial tick saved before the stall.
    if (remaining > limit) {
        const double droppedUs = (remaining - limit) / physics_clock::hz;
        if (droppedUs >= 1.0)
            std::fprintf(stderr, "[physics] dropped_us=%.0f\n", droppedUs);
        remaining = limit;
    }
    ++trajectoryFrame;
    history.count = 0;
    // Carry the rounding debt instead of alternating zero and two ticks
    // at a 33,333 / 33,334 us boundary.
    while (clock.phase + remaining + physics_clock::hz >= tick) {
        const double needed = tick - clock.phase;
        const float seconds = static_cast<float>((clock.scaled + needed * rate) / (physics_clock::hz * tick));
        remaining -= needed;
        clock.phase = clock.scaled = 0;
        // The guest function returns void and can overwrite its r3 argument.
        context->gpr[3] = construct;
        game_original_havok_update(context, seconds);
        character_tick::tick(context, seconds);
        ++trajectoryTick;
        if (armTrace()) publishTick();
        if (physics_clock::fidelityLogOn()) fidelityTickLine(context);
        if (armRagdollDtTickOn()) armRagdollDtTick(seconds);
        if (armRagdollTickDriveOn())
            armRagdollTickDriveTick(context, seconds, remaining + physics_clock::hz < tick);
        if (armRagdollPerTickOn())
            armRagdollPerTickTick(context, seconds, remaining + physics_clock::hz < tick);
        // Only intermediate ticks need a copy. The view reads the last one live.
        if (remaining + physics_clock::hz >= tick)
            saveChaseInput(context);
        if (trace)
            printTrajectory(context, trajectoryFrame, static_cast<unsigned>(trajectoryTick), seconds);
    }
    clock.phase += remaining;
    clock.scaled += remaining * rate;
}

// One clock for all (MS_FRAME_TICKS=1). The frame wrapper planned the ticks
// of the frame in physics_clock (frame_time.cpp); the step of T1 is their
// time. Timer::Step runs after the present, so the game reads the step of T1
// of the frame before, and its gate of HavokUpdate passes when that step
// holds a tick (issue 333, the lost ticks). This wrapper runs the plan of the
// frame before: exactly the ticks whose time the game read. Animation, IK,
// camera and Havok step with one time, as on the console.
void advancePlannedWorld(ppu_context* context, std::uint64_t construct, std::uint32_t globals,
                         bool trace) {
    const auto mode = vm_read32(globals + 0x68);
    const double currentRate = mode ? bitsToFloat(vm_read32(mode + 0x14)) : 1.0;
    if (vm_read8(globals + 0x6C) || !(currentRate > 0)) {
        presentPlan = {};
        physics_clock::resetFrame();
        lastChase = {};
        return;
    }
    const auto plan = physics_clock::takePrevious();
    update_per_tick::count(update_per_tick::ticks, plan.ticks);
    // A frame without a tick is a frame too: the camera reads a span of zero.
    ++trajectoryFrame;
    // The present plan: the plan of the frame before that this entry ran.
    presentPlan = {trajectoryFrame, plan.ticks};
    history.count = 0;
    for (unsigned tick = 0; tick < plan.ticks; ++tick) {
        const float seconds = tick ? plan.tickSeconds : plan.firstSeconds;
        // The guest function returns void and can overwrite its r3 argument.
        context->gpr[3] = construct;
        game_original_havok_update(context, seconds);
        character_tick::tick(context, seconds);
        ++trajectoryTick;
        if (armTrace()) publishTick();
        if (physics_clock::fidelityLogOn()) fidelityTickLine(context);
        if (armRagdollDtTickOn()) armRagdollDtTick(seconds);
        if (armRagdollTickDriveOn()) armRagdollTickDriveTick(context, seconds, tick + 1 == plan.ticks);
        if (armRagdollPerTickOn()) armRagdollPerTickTick(context, seconds, tick + 1 == plan.ticks);
        // Only intermediate ticks need a copy. The view reads the last one live.
        if (tick + 1 < plan.ticks)
            saveChaseInput(context);
        if (trace)
            printTrajectory(context, trajectoryFrame, static_cast<unsigned>(trajectoryTick),
                            seconds);
    }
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

// The facts of one hook entry, read before the guest body runs: it overwrites
// f1, lr and r3.
struct Entry {
    std::uint64_t f1 = 0, lr = 0, toc = 0, construct = 0;
    std::int64_t frameUs = 0;
    unsigned planned = 0, previous = 0, serial = 0, number = 0;
};

// A hook entry that ran no HavokSystem::Update prints its inputs under
// MS_VEHICLE_STEP_LOG. `plan` is the tick count of the plan of the frame at
// the entry. `prev` and `left` are the tick counts of the plan of the frame
// before, at the entry and after the hook: the entry runs `prev` ticks. The
// guest body HavokUpdate 0x4F0BF0 reads the step of T1
// (g_pGlobalVars + 0x60, an int64 count of microseconds), the time scale at
// TOC + 0x3FD8, the time rate at TimeMode + 0x14 and the flag object at TOC +
// 0x1A0C: its byte selects the branch. A step without the clock prints the
// same line.
void logSkippedEntry(const Entry& entry, unsigned left) {
    const auto globals = vm_read32(vm_read32(entry.toc + 0x19C8));
    const auto mode = globals ? vm_read32(globals + 0x68) : 0;
    const auto scale = bitsToFloat(vm_read32(entry.toc + 0x3FD8));
    const auto step = globals ? static_cast<std::int64_t>(vm_read64(globals + 0x60)) : 0;
    const float seconds = static_cast<float>(static_cast<double>(step) * static_cast<double>(scale));
    const float rate = mode ? bitsToFloat(vm_read32(mode + 0x14)) : 1.0f;
    const auto modeStep = mode ? static_cast<std::int64_t>(vm_read64(mode)) : 0;
    const auto stepMode = mode ? vm_read32(mode + 0x1C) : 0;
    const auto flagObject = vm_read32(entry.toc + 0x1A0C);
    std::uint64_t bits = 0;
    std::memcpy(&bits, &entry.f1, sizeof(bits));
    std::fprintf(stderr,
                 "[vskip] entry=%u serial=%u plan=%u prev=%u left=%u frame_us=%lld t1_us=%lld t1_s=%.9g "
                 "paused=%u mode=%08X rate=%.6f mode_step=%lld step_mode=%u flag_object=%08X "
                 "flag=%u lr=%08X f1=%016llx f1_f=%.9g construct=%08X tid=%llu\n",
                 entry.number, entry.serial, entry.planned, entry.previous, left,
                 static_cast<long long>(entry.frameUs),
                 static_cast<long long>(step), static_cast<double>(seconds),
                 globals ? static_cast<unsigned>(vm_read8(globals + 0x6C)) : 0u,
                 static_cast<unsigned>(mode), static_cast<double>(rate),
                 static_cast<long long>(modeStep), static_cast<unsigned>(stepMode),
                 static_cast<unsigned>(flagObject),
                 flagObject ? static_cast<unsigned>(vm_read8(flagObject)) : 0u,
                 static_cast<unsigned>(entry.lr), static_cast<unsigned long long>(bits),
                 static_cast<double>(static_cast<float>(entry.f1)),
                 static_cast<unsigned>(entry.construct),
                 static_cast<unsigned long long>(hostThreadId()));
}

// MS_UPDATE_PER_TICK (update_per_tick.h): the wrapper of MotorStorm::Update
// runs the game update once per tick. It opens the Havok frame before the
// first pass and publishes the present plan after the last pass. The Havok
// entry of a pass (updatePass) does neither.
void update_per_tick::vehicle_step_update_open() {
    trajectoryFrame += 1;
    history.count = 0;
}

void update_per_tick::vehicle_step_update_publish(unsigned ticks) {
    // The present plan: the ticks that the passes of the frame ran.
    presentPlan = {trajectoryFrame, ticks};
}

// HavokUpdate(Construct*) 0x4F0BF0: one game frame of physics.
void motorstorm_observe_havok_update(ppu_context* context) {
    // MS_MAIN_SPLIT=1: the logic update starts at the race site of HavokUpdate
    // (return address 0x004EBE68 in MotorStorm::Update 0x004EBD10). The section
    // ends at the render record or at the end of the frame.
    if (static_cast<std::uint32_t>(context->lr) == 0x004EBE68u) main_split_enter(MS_SPLIT_LOGIC);
    const MainSplitScope main_split_section(MS_SPLIT_HAVOK);
    const bool trace = trajectory();
    const bool log = logging();
    static thread_local unsigned entries = 0;
    Entry entry;
    if (armRagdollPerTickOn()) armRagdollPerTickEntry();
    if (armRagdollDtTickOn()) armRagdollDtEntry();
    if (armRagdollTickDriveOn()) armRagdollTickDriveEntry();
    if (log) {
        entry.f1 = context->fpr[1];
        entry.lr = context->lr;
        entry.toc = context->gpr[2];
        entry.construct = context->gpr[3];
        entry.planned = physics_clock::clock().plan.ticks;
        entry.previous = physics_clock::clock().previous.ticks;
        entry.frameUs = physics_clock::clock().plan.frameUs;
        entry.serial = physics_clock::planCount();
        entry.number = ++entries;
    }
    if (armTrace() || armRagdollLimitOn()) {
        entryFact = HavokEntry{};
        entryFact.dt = static_cast<float>(context->fpr[1]);
        entryFact.tickAtEntry = trajectoryTick;
    }
    character_tick::frame();
    if (physics_clock::enabled())
        advanceWorld(context, trace);
    else
    game_original_havok_update(context, 0);
    // MS_UPDATE_PER_TICK: the first pass closes the entry of the frame. A
    // later pass adds its sub-steps to the same entry and prints nothing.
    if (update_per_tick::later_pass()) return;
    if (armRagdollPerTickOn()) armRagdollPerTickLine();
    if (armRagdollTickDriveOn()) armRagdollTickDriveLine();
    if (armTrace()) entryFact.ticks = static_cast<unsigned>(trajectoryTick - entryFact.tickAtEntry);
    if (!log) return;
    if (frame.substeps == 0) {
        counts.skipped.fetch_add(1, relaxed);
        logSkippedEntry(entry, physics_clock::clock().previous.ticks);
    } else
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

// Camera::SetupCameraFromTo 0x1DD960 (call 0x20B780) ends the chase camera. It
// writes the basis that the renderer reads into the object of g_pCamera
// (0x10138E10): axis0 at +0x10, axis1 at +0x20, forward at +0x30 (unit
// vector from the look target to the position), position at +0x40. The field
// of view is the float at +0x00 (GetCameraFOV 0x1EE1FC).
constexpr std::uint32_t cameraObject = 0x10138E10;
constexpr std::uint64_t lookOffset = 0x3C0, spring2Offset = 0x3D0, springOffset = 0x390;

// One [vcamf] line per game frame: the springs and the look target after the
// last chase call of the frame, and the basis and the field of view as the
// next frame finds them. The line prints at the first chase call of the next
// frame, so that it also holds the writes after the chase call of the frame.
// `n` counts the frames with a chase call.
struct FinalCamera {
    std::uint64_t frame = 0, firstTick = 0, lastTick = 0;
    float spring1[3] = {}, spring2[3] = {}, look[3] = {};
    unsigned calls = 0;
};
thread_local FinalCamera finalCamera;
thread_local std::uint64_t cameraFrames = 0;

void logFinalCamera() {
    const auto object = vm_read32(cameraObject);
    std::fprintf(stderr,
                 "[vcamf] n=%llu f=%llu k0=%llu k=%llu calls=%u spring1=%.3f,%.3f,%.3f "
                 "spring2=%.3f,%.3f,%.3f look=%.3f,%.3f,%.3f",
                 static_cast<unsigned long long>(cameraFrames),
                 static_cast<unsigned long long>(finalCamera.frame),
                 static_cast<unsigned long long>(finalCamera.firstTick),
                 static_cast<unsigned long long>(finalCamera.lastTick), finalCamera.calls,
                 finalCamera.spring1[0], finalCamera.spring1[1], finalCamera.spring1[2],
                 finalCamera.spring2[0], finalCamera.spring2[1], finalCamera.spring2[2],
                 finalCamera.look[0], finalCamera.look[1], finalCamera.look[2]);
    if (object) {
        std::fprintf(stderr, " cam=%08X fov=%.3f axis0=%.3f,%.3f,%.3f axis1=%.3f,%.3f,%.3f "
                     "fwd=%.3f,%.3f,%.3f pos=%.3f,%.3f,%.3f",
                     static_cast<unsigned>(object), guestFloat(object),
                     guestFloat(object + 0x10), guestFloat(object + 0x14), guestFloat(object + 0x18),
                     guestFloat(object + 0x20), guestFloat(object + 0x24), guestFloat(object + 0x28),
                     guestFloat(object + 0x30), guestFloat(object + 0x34), guestFloat(object + 0x38),
                     guestFloat(object + 0x40), guestFloat(object + 0x44), guestFloat(object + 0x48));
    }
    std::fprintf(stderr, " tid=%llu\n", static_cast<unsigned long long>(hostThreadId()));
}
// UpdateFinalChaseCamera 0x0020AD84 steps 1/60 s per call and has no time
// input. With one clock for all, a present without a tick runs the update
// with dt = 0: nothing in the world moves, so the camera must not move. The
// body runs when the plan of the present holds one tick or more. That is the
// plan of the frame before, which the Havok entry of the present took
// (physics_clock::takePrevious): the plan that the game reads. With the
// measured step (MS_FRAME_TICKS=0) the body always runs.
bool chase_body_runs() {
    // MS_UPDATE_PER_TICK: a pass of the update wrapper runs the camera of the
    // game once per tick, as the console does.
    if (update_per_tick::pass_active()) return true;
    if (!physics_clock::wholeTickFrames()) return true;
    return presentPlan.frame == trajectoryFrame && presentPlan.ticks >= 1;
}

// UpdateCameraVehicle reads the mode through the pointer at +0x1C before
// dispatch to UpdateFinalChaseCamera. Save the arguments before r3/r4 change.
void motorstorm_observe_chase_update(ppu_context* context) {
    const auto camera = static_cast<std::uint32_t>(context->gpr[3]);
    const auto vehicle = static_cast<unsigned>(context->gpr[4]);
    const bool trace = trajectory();
    const auto mode = trace ? vm_read32(vm_read32(camera + 0x1C) + 0x1C4) : 0u;
    const auto component = static_cast<std::uint32_t>(context->gpr[5]);
    unsigned span = 1;
    const bool consecutive = physics_clock::enabled() && lastChase.frame &&
                             lastChase.frame + 1 == trajectoryFrame &&
                             lastChase.camera == camera && lastChase.vehicle == vehicle &&
                             lastChase.component == component;
    if (consecutive) span = static_cast<unsigned>(trajectoryTick - lastChase.tick);
    if (!chase_body_runs()) {
        // A present without a tick returns at once. The springs and the look
        // target keep their values, and the call leaves no last chase call.
        if (trace)
            std::fprintf(stderr,
                         "[vcam] f=%llu k=%llu cam=%08X id=%08X mode=%u span=%u "
                         "spring1=%.3f,%.3f,%.3f spring2=%.3f,%.3f,%.3f body=skip tid=%llu\n",
                         static_cast<unsigned long long>(trajectoryFrame),
                         static_cast<unsigned long long>(trajectoryTick), camera, vehicle, mode, span,
                         guestFloat(camera + 0x390), guestFloat(camera + 0x394), guestFloat(camera + 0x398),
                         guestFloat(camera + 0x3D0), guestFloat(camera + 0x3D4), guestFloat(camera + 0x3D8),
                         static_cast<unsigned long long>(hostThreadId()));
        return;
    }
    if (physics_clock::enabled())
        lastChase = {trajectoryFrame, trajectoryTick, camera, vehicle, component};
    // A cut needs the live pose. Use the average velocity if any sample is
    // missing. Never combine samples from two different chassis.
    unsigned liveTicks = span;
    if (span != 1 && vehicle - 0x00F0C0FFu < vehicleSlots && vm_read8(camera + 0x6C4)) {
        liveTicks = 1;
    } else if (span > 1 && history.count == span - 1 &&
               history.chassis == chaseChassis(context, vehicle)) {
        const auto r3 = context->gpr[3], r4 = context->gpr[4], r5 = context->gpr[5], lr = context->lr;
        for (unsigned i = 0; i < history.count; ++i) {
            game_original_chase_update(context, 1, &history.inputs[i]);
            context->gpr[3] = r3;
            context->gpr[4] = r4;
            context->gpr[5] = r5;
            context->lr = lr;
            if (!lastChase.frame) break; // The guest reset the camera.
        }
        liveTicks = 1;
    }
    game_original_chase_update(context, liveTicks, nullptr);
    if (physics_clock::fidelityLogOn()) fidelityCameraSample(camera);
    if (!trace) return;
    // The frame line of the previous frame, before this frame changes the camera.
    if (finalCamera.calls && finalCamera.frame != trajectoryFrame) {
        logFinalCamera();
        finalCamera = {};
    }
    if (!finalCamera.calls) {
        finalCamera.frame = trajectoryFrame;
        finalCamera.firstTick = trajectoryTick;
        ++cameraFrames;
    }
    finalCamera.lastTick = trajectoryTick;
    ++finalCamera.calls;
    std::fprintf(stderr,
                 "[vcam] f=%llu k=%llu cam=%08X id=%08X mode=%u span=%u "
                 "spring1=%.3f,%.3f,%.3f spring2=%.3f,%.3f,%.3f body=run tid=%llu\n",
                 static_cast<unsigned long long>(trajectoryFrame),
                 static_cast<unsigned long long>(trajectoryTick), camera, vehicle, mode, span,
                 guestFloat(camera + 0x390), guestFloat(camera + 0x394), guestFloat(camera + 0x398),
                 guestFloat(camera + 0x3D0), guestFloat(camera + 0x3D4), guestFloat(camera + 0x3D8),
                 static_cast<unsigned long long>(hostThreadId()));
    for (unsigned i = 0; i != 3; ++i) {
        finalCamera.spring1[i] = guestFloat(camera + springOffset + 4 * i);
        finalCamera.spring2[i] = guestFloat(camera + spring2Offset + 4 * i);
        finalCamera.look[i] = guestFloat(camera + lookOffset + 4 * i);
    }
}

void game_original_apply_damage(ppu_context*);
void game_original_level_damage(ppu_context*);
void game_original_kill_driver(ppu_context*);


// The rider release of a vehicle (issue 333). Guest addresses of the debug
// ELF. The observers read guest memory and write none.
// g_pGlobalSettings keeps the damage scale at +0x24.
constexpr std::uint32_t globalSettings = 0x10138E48;
constexpr std::uint32_t lowHealth = 0x10063BEC, highHealth = 0x10063BF0;
constexpr std::uint32_t onlineInterface = 0x10138D20;

// VehicleComponent::ApplyDamage 0x338474: r3 is the component, r4 the
// damage_info_struct. WorldCollisionListener::contactPointConfirmedCallback
// 0x4E6B9C builds the struct: +0x28 the body, +0x40 |computeImpulse|
// (0x4E4000). ApplyDamage computes level = 100 * impulse * scale /
// (LowHealth + (HighHealth - LowHealth) * damage + 0.01) and stores it at
// +0x490. One [vdmg] line per call.
void motorstorm_observe_apply_damage(ppu_context* context) {
    const bool trace = trajectory();
    const auto component = static_cast<std::uint32_t>(context->gpr[3]);
    const auto info = static_cast<std::uint32_t>(context->gpr[4]);
    const auto caller = static_cast<unsigned>(context->lr);
    const bool damage = trace && info && vm_read32(info + 0x28) != 0;
    const float impulse = damage ? guestFloat(info + 0x40) : 0.0f;
    const float scale = damage ? guestFloat(vm_read32(globalSettings) + 0x24) : 0.0f;
    const float before = trace ? guestFloat(component + 0x21C) : 0.0f;
    game_original_apply_damage(context);
    if (!trace) return;
    std::fprintf(stderr,
                 "[vdmg] f=%llu k=%llu id=%08X lr=%08X guard=%u body=%08X impulse=%.6g scale=%.6g "
                 "damage0=%.6g low=%.6g high=%.6g level=%.6g damage1=%.6g exploded=%u tid=%llu\n",
                 static_cast<unsigned long long>(trajectoryFrame),
                 static_cast<unsigned long long>(trajectoryTick),
                 vm_read32(component + 0x2C), caller, static_cast<unsigned>(vm_read8(component + 0x10C)),
                 damage ? vm_read32(info + 0x28) : 0u, static_cast<double>(impulse),
                 static_cast<double>(scale), static_cast<double>(before),
                 static_cast<double>(guestFloat(lowHealth)), static_cast<double>(guestFloat(highHealth)),
                 static_cast<double>(guestFloat(component + 0x490)),
                 static_cast<double>(guestFloat(component + 0x21C)),
                 static_cast<unsigned>(vm_read8(component + 0x22C)),
                 static_cast<unsigned long long>(hostThreadId()));
}

// VehicleComponent::DoLevelDamage 0x335058: f1 is the level. The decision is
// at 0x33528C: a level of 100 or more releases the rider when the component
// is not exploded (+0x22C) and the vehicle is not remote (cr4 at 0x33527C).
// ApplyDamage returns to 0x3385C8. Render 0x336668 and onMsgSimulateHit
// 0x337360 call the function for each visual damage level.
void motorstorm_observe_level_damage(ppu_context* context) {
    const bool trace = trajectory();
    const auto component = static_cast<std::uint32_t>(context->gpr[3]);
    const auto caller = static_cast<unsigned>(context->lr);
    const float level = static_cast<float>(context->fpr[1]);
    const bool before = trace && vm_read8(component + 0x22C) != 0;
    game_original_level_damage(context);
    if (!trace) return;
    const bool after = vm_read8(component + 0x22C) != 0;
    if (caller != 0x003385C8 && before == after) return;
    std::fprintf(stderr,
                 "[vlevel] f=%llu k=%llu id=%08X lr=%08X level=%.6g damage=%.6g exploded0=%u "
                 "exploded1=%u tid=%llu\n",
                 static_cast<unsigned long long>(trajectoryFrame),
                 static_cast<unsigned long long>(trajectoryTick),
                 vm_read32(component + 0x2C), caller, static_cast<double>(level),
                 static_cast<double>(guestFloat(component + 0x21C)), before ? 1u : 0u, after ? 1u : 0u,
                 static_cast<unsigned long long>(hostThreadId()));
}

// AIRACEMANAGER::KillDriver 0x152DB0: r4 is the AIDriverState. Its byte +5 is
// the dead flag. DRIVER = *(AIDriverState) keeps the character at +0x78 and
// the vehicle at +0x7C. CharacterSystem::SetRagdollDying (call 0x152E70)
// releases the rider. One [vkill] line per call.
void motorstorm_observe_kill_driver(ppu_context* context) {
    const bool trace = trajectory();
    const auto state = static_cast<std::uint32_t>(context->gpr[4]);
    const auto caller = static_cast<unsigned>(context->lr);
    const auto driver = trace && state ? vm_read32(state) : 0;
    const bool before = trace && state && vm_read8(state + 5) != 0;
    game_original_kill_driver(context);
    if (!trace) return;
    const bool after = state && vm_read8(state + 5) != 0;
    std::fprintf(stderr,
                 "[vkill] f=%llu k=%llu lr=%08X state=%08X vehicle=%08X character=%08X dead0=%u "
                 "dead1=%u flag258=%u online=%08X remote=%08X wait=%.6g tid=%llu\n",
                 static_cast<unsigned long long>(trajectoryFrame),
                 static_cast<unsigned long long>(trajectoryTick), caller, state,
                 driver ? vm_read32(driver + 0x7C) : 0u, driver ? vm_read32(driver + 0x78) : 0u,
                 before ? 1u : 0u, after ? 1u : 0u,
                 driver ? static_cast<unsigned>(vm_read8(driver + 0x258)) : 0u,
                 vm_read32(onlineInterface), driver ? vm_read32(driver + 0x338) : 0u,
                 static_cast<double>(state ? guestFloat(state + 8) : 0.0f),
                 static_cast<unsigned long long>(hostThreadId()));
}

// At LR 0x20B998 the greater-than branch leaves both comparison operands
// in f13 and f0. Other callers can initialise the camera without that test.
void motorstorm_observe_chase_init(ppu_context* context) {
    lastChase = {};
    if (trajectory()) {
        const auto caller = static_cast<unsigned>(context->lr);
        const bool threshold = caller == 0x0020B998;
        std::fprintf(stderr,
                     "[vcam-init] f=%llu k=%llu cam=%08X lr=%08X value=%.3f limit=%.3f tid=%llu\n",
                     static_cast<unsigned long long>(trajectoryFrame),
                     static_cast<unsigned long long>(trajectoryTick),
                     static_cast<unsigned>(context->gpr[3]), caller,
                     threshold ? context->fpr[13] : 0.0, threshold ? context->fpr[0] : 0.0,
                     static_cast<unsigned long long>(hostThreadId()));
    }
    game_original_chase_init(context);
}

// HavokSystem::Update(float) 0x4F05D0: one call per step of the world.
void motorstorm_observe_havok_system_update(ppu_context* context) {
    const MainSplitScope main_split_section(MS_SPLIT_STEP);
    update_per_tick::count(update_per_tick::havok);
    if (logging()) ++frame.substeps;
    if (armTrace()) ++entryFact.substeps;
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

// Arm trace of the rider (issue 333). Observers: they read guest memory and
// write none, with three exceptions, each behind its own switch (below):
// MS_ARM_RAGDOLL_BLEND_ZERO=1 and MS_ARM_RAGDOLL_BLEND make the observer of
// ApplyRagdoll write the blend weight of the ragdoll;
// MS_ARM_RAGDOLL_POS_LIMIT and MS_ARM_RAGDOLL_ROT_LIMIT make the observer
// of the call 0x2438EC write the blended pose. MS_ARM_TRACE=1
// prints one [arm] line for each call of
// Character::IKFixUp 0x236920 that runs an arm IK for the rider of the
// vehicle of the player. An unset value or 0 prints nothing, and each
// observer calls the lifted body at once.
//
// Lifted bodies of the tree build/generated/ppu5-mainlift-20261204:
//   Character::IKFixUp 0x236920 holds the two calls of DoArmIK (return
//     0x236E20 and 0x237070) and four calls of DoFootIK.
//   IKController::DoArmIK 0x23D638: r3 the IKController, r4 the hkPose, r5
//     the arm, r6 the hand target (float4), r7 a second target (float4),
//     r8 and r9 two arguments. The IKController holds four bone numbers of
//     an arm at +0x00, +0x08, +0x10 and +0x18 and a weight at +0x20, each
//     four bytes for each arm.
//   IKController::DoFootIK 0x23D070: r5 the leg, r6 the target (float4).
//   Vehicle::HierarchyGet 0x6D73FC returns the hierarchy of the vehicle.
//     IKFixUp reads it first: the call returns to 0x2369F0.
//   Hierarchy::Evaluate 0x85BEE0 is one lifted evaluation.
//   Character::ApplyRagdoll 0x237FC4 runs before IKFixUp in Character::Update.
//     The Character holds its pose at +0x5C, its IKController at +0x34C, its
//     RagDollController at +0x350 and its StateContext at +0x360. The controller
//     holds its active flag at +0x8D, +0x8C, a teleport countdown at +0x84 and
//     the blend weight, target and step of the feedback at +0xB4, +0xB8, +0xBC.
//     Its word +0x14 is the hkRagdollInstance: the body pointers at +8 of the
//     instance, the count at +0x10 of the data at +0x20.
//   IKController::GetBoneState 0x23EBFC reads the std::map at +0xF0 of the
//     controller: a node holds the key at +0xC, the value at +0x10 and a byte
//     at +0x15 that is not 0 for the head node.
//   StateContext::GetCurrentState 0x5A7C90 returns the first word of the
//     state at +4 of the StateContext.
// The hkPose holds an array with 48 bytes per bone at +0x10. The first 16
// bytes of a bone are its position in the pose. The Character holds the
// entity id of its vehicle at +0x310, four node numbers at +0xAC, +0xB4,
// +0xBC and +0xC0 (n0 to n3 of the line) and five matrices at +0x110,
// +0x150, +0x1D0, +0x250 and +0x2D0 (m110 to m2D0 of the line: the last row).
namespace {
constexpr std::uint32_t characterVehicle = 0x310;
constexpr std::uint32_t characterNode = 0xAC;
constexpr std::uint32_t characterMatrix[5] = {0x110, 0x150, 0x1D0, 0x250, 0x2D0};
constexpr std::uint32_t hierarchyCount = 0x08, hierarchyWorld = 0x10, hierarchyFlag = 0x1C;
constexpr std::uint32_t matrixRow = 0x30, matrixBytes = 0x40, boneBytes = 48, boneLimit = 4096;
constexpr unsigned arms = 2, chainBones = 4, nodes = 4;
constexpr std::size_t armLineBytes = 4096;
constexpr std::uint32_t characterWorld = 0x10, characterPose = 0x5C, characterController = 0x34C,
                     characterRagdoll = 0x350, characterStates = 0x360;
constexpr std::uint32_t controllerStates = 0xF0, boneRotation = 0x10;
constexpr unsigned stateSteps = 64, ragdollBodyLimit = 64;

// MS_ARM_TRACE: an unset value, an empty value or 0 is off, 1 prints the
// [arm] line, 2 prints it with the rg record of the ragdoll base (the
// diagnostic switches of the rider of the player, below). Another value
// throws at the first read.
unsigned armTraceLevel() {
    static const unsigned level = [] {
        const char* mode = std::getenv("MS_ARM_TRACE");
        if (!mode || !*mode || std::strcmp(mode, "0") == 0) return 0u;
        if (std::strcmp(mode, "1") == 0) return 1u;
        if (std::strcmp(mode, "2") == 0) return 2u;
        throw std::runtime_error("MS_ARM_TRACE must be 0, 1 or 2");
    }();
    return level;
}

bool armTrace() {
    return armTraceLevel() != 0;
}

// MS_ARM_RAGDOLL_BLEND_ZERO=1 holds the blend weight of the ragdoll feedback
// at 0 (test 3 of the arm read): before the body of Character::ApplyRagdoll
// runs, the observer writes 0 into +0xB4, +0xB8 and +0xBC of the
// RagDollController (weight, target and step). RagDollController::
// DoRagdollFeedback 0x2432B0 blends the local pose of the animation with the
// local pose of the bodies with this weight (label 0x243E14): weight 0 leaves
// the animated pose. An unset value or 0 writes nothing.
[[maybe_unused]] bool armBlendZero() {
    static const bool on = [] {
        const char* mode = std::getenv("MS_ARM_RAGDOLL_BLEND_ZERO");
        if (mode && std::strcmp(mode, "0") && std::strcmp(mode, "1"))
            throw std::runtime_error("MS_ARM_RAGDOLL_BLEND_ZERO must be 0 or 1");
        return mode && std::strcmp(mode, "0") != 0;
    }();
    return on;
}

struct ArmCall {
    bool ran = false;
    int bone[chainBones] = {-1, -1, -1, -1};
    int argument8 = 0, argument9 = 0, state[chainBones] = {-1, -1, -1, -1};
    float weight = 0.0f, target[3]{}, second[3]{}, before[chainBones][3]{}, after[chainBones][3]{},
          rotation[4]{};
};

// The state of the ragdoll around Character::ApplyRagdoll, and one rigid
// body for each arm: the body with its center of mass nearest to the middle
// of the upper arm.
struct BodySample {
    float position[3]{}, velocity[3]{};
};
// MS_ARM_RAGDOLL_DT_TICK=1: the ticks of the Havok entry of this thread and
// the call of the ragdoll feedback of the player rider in the frame.
struct RagdollDtTrace {
    float seconds = 0.0f;    // the seconds that game_original_havok_update got
    unsigned ticks = 0;      // the ticks of the entry so far
    bool active = false;     // the last ApplyRagdoll was the rider of the player
    std::uint32_t self = 0;  // that Character
    bool called = false;     // its DoRagdollFeedback ran
    float frameDt = 0.0f, tickDt = 0.0f, error[arms]{};
};
thread_local RagdollDtTrace ragdollDt;

// MS_ARM_RAGDOLL_DT_PLAN=1: the counters of the [ardtp] line: the calls of
// the ragdoll feedback of the player rider that got the horizon, by ticks of
// the plan of the frame (one, two, or none: the horizon then comes from the
// predicted plan), and the lowest, the sum and the highest horizon in ms.
struct RagdollDtPlanCounters {
    std::uint64_t calls = 0, ticks1 = 0, ticks2 = 0, ticks0 = 0;
    double msMin = 0.0, msSum = 0.0, msMax = 0.0;

    void add(float seconds, unsigned ticks) {
        const double ms = static_cast<double>(seconds) * 1000.0;
        if (!calls || ms < msMin) msMin = ms;
        if (!calls || ms > msMax) msMax = ms;
        msSum += ms;
        ++calls;
        ticks1 += ticks == 1;
        ticks2 += ticks == 2;
        ticks0 += ticks == 0;
    }
};
// MS_ARM_RAGDOLL_DT_TICK=1: the counters of the path on this thread. A line
// of the counters holds the counts since the previous line, then the counts
// of the ride.
struct RagdollDtCounters {
    std::uint64_t second = ~std::uint64_t(0);
    std::uint64_t starts = 0, activeTrue = 0, feedbackCalls = 0, pointerMismatch = 0, calledTrue = 0,
                  endRuns = 0, linePrints = 0;
    std::uint64_t allStarts = 0, allActiveTrue = 0, allFeedbackCalls = 0, allPointerMismatch = 0,
                  allCalledTrue = 0, allEndRuns = 0, allLinePrints = 0;
    // MS_ARM_RAGDOLL_DT_PLAN=1: the game second of the last [ardtp] line, and
    // the counters of that line since the previous line and of the ride.
    std::uint64_t planSecond = ~std::uint64_t(0);
    RagdollDtPlanCounters plan, allPlan;
};
thread_local RagdollDtCounters ragdollDtCounters;

struct RagdollFrame {
    bool active = false;
    std::uint32_t self = 0;
    std::uint64_t frame = 0, tick = 0;
    int type = -1, countdown = 0, body[arms] = {-1, -1};
    unsigned activeFlag = 0, feedback = 0;
    float blend = 0.0f, blendTarget = 0.0f, blendStep = 0.0f, blendAfter = 0.0f, distance[arms]{};
    float before[arms][3]{}, after[arms][3]{};
    BodySample bodyBefore[arms], bodyAfter[arms];
    RagdollDtTrace dt;
    // MS_ARM_TRACE=2: the ragdoll base of the call of DoRagdollFeedback of
    // the player rider. animation and ragdollPose: the mid bone of each arm
    // after hkPose::getPoseModelSpace and in the output of
    // hkRagdollInstance::getPoseModelSpace. now and next: the translation
    // rows of the two base matrices r6 and r7; velocity: (next - now) / dt.
    // `base`: the call ran. `inside`: the call runs.
    bool base = false, inside = false;
    float animation[arms][3]{}, ragdollPose[arms][3]{}, now[3]{}, next[3]{}, velocity[3]{};
};

struct ArmFrame {
    bool active = false;
    std::uint32_t player = 0, self = 0, hierarchy = 0;
    int node[nodes] = {-1, -1, -1, -1};
    float matrix[5][3]{}, foot[arms][3]{}, nodePosition[nodes][3]{};
    ArmCall call[arms];
    HavokEntry entry;
    RagdollFrame ragdoll;
    std::uint64_t nativeBefore = 0, liftedBefore = 0;
    std::uint32_t nativeThreadBefore = 0, liftedThreadBefore = 0;
    std::uint64_t publishedFrame = 0, publishedTick = 0;
};
thread_local ArmFrame armFrame;
thread_local RagdollFrame ragdollFrame;
int armBody[arms] = {-1, -1};

int guestInt(std::uint32_t address) {
    return static_cast<std::int32_t>(vm_read32(address));
}

// Three guest floats in a row.
void readPosition(std::uint32_t address, float* out) {
    for (unsigned c = 0; c < 3; ++c) out[c] = guestFloat(address + 4 * c);
}

// The positions of bones of a pose: 48 bytes per bone at *(pose + 0x10).
// A bone number outside 0..4095 leaves three zeros.
void readBones(std::uint32_t pose, const int* bone, float* out) {
    const std::uint32_t transforms = pose ? vm_read32(pose + 0x10) : 0;
    for (unsigned i = 0; i < chainBones; ++i) {
        const bool valid = transforms && bone[i] >= 0 && static_cast<std::uint32_t>(bone[i]) < boneLimit;
        if (valid)
            readPosition(transforms + boneBytes * static_cast<std::uint32_t>(bone[i]), out + 3 * i);
    }
}

// IKController::GetBoneState 0x23EBFC: the std::map at +0xF0 of the
// controller holds the head node at +4, the root at head + 4, and a node
// holds its left child at +0, its right child at +8, its key at +0xC, its
// value at +0x10 and a byte at +0x15 that is not 0 for the head node. The
// walk of the lifted body: a key not below the wanted key keeps the node and
// goes left, a lower key goes right. -1 when the key is not in the map.
[[maybe_unused]] int boneState(std::uint32_t controller, int bone) {
    if (bone < 0 || static_cast<std::uint32_t>(bone) >= boneLimit) return -1;
    const std::uint32_t head = vm_read32(controller + controllerStates + 4);
    std::uint32_t node = vm_read32(head + 4), kept = head;
    for (unsigned steps = 0; steps < stateSteps && vm_read8(node + 0x15) == 0; ++steps) {
        if (guestInt(node + 0xC) >= bone) {
            kept = node;
            node = vm_read32(node);
        } else
            node = vm_read32(node + 8);
    }
    return kept != head && guestInt(kept + 0xC) <= bone ? guestInt(kept + 0x10) : -1;
}

// A point of the model space of the Character in the world: the matrix at
// +0x10 of the Character holds four rows, and a row vector times the matrix.
void worldPosition(std::uint32_t self, const float* model, float* out) {
    for (unsigned c = 0; c < 3; ++c) {
        float sum = guestFloat(self + characterWorld + matrixRow + 4 * c);
        for (unsigned r = 0; r < 3; ++r) sum += model[r] * guestFloat(self + characterWorld + 16 * r + 4 * c);
        out[c] = sum;
    }
}

// The position of the mid bone of each arm in the pose.
void readMidBones(std::uint32_t self, float (*position)[3]) {
    const auto controller = vm_read32(self + characterController);
    const auto pose = vm_read32(self + characterPose);
    const std::uint32_t transforms = pose ? vm_read32(pose + 0x10) : 0;
    for (unsigned a = 0; a < arms; ++a) {
        const int mid = controller ? guestInt(controller + 8 + 4 * a) : -1;
        if (transforms && mid >= 0 && static_cast<std::uint32_t>(mid) < boneLimit)
            readPosition(transforms + boneBytes * static_cast<std::uint32_t>(mid), position[a]);
    }
}

// The position of the mid bone of each arm in an array of 48 bytes per bone
// of the rider of the player (MS_ARM_TRACE=2). `offset` is the translation
// in a bone.
void readArmBones(std::uint32_t transforms, std::uint32_t offset, float (*position)[3]) {
    const auto controller = vm_read32(ragdollFrame.self + characterController);
    for (unsigned a = 0; a < arms; ++a) {
        const int mid = controller ? guestInt(controller + 8 + 4 * a) : -1;
        if (transforms && mid >= 0 && static_cast<std::uint32_t>(mid) < boneLimit)
            readPosition(transforms + boneBytes * static_cast<std::uint32_t>(mid) + offset, position[a]);
    }
}

// MS_FIDELITY_LOG=1 prints the state of each tick of the world step: the
// physics fidelity test (docs/NATIVE_GAME.md). The switch is
// physics_clock::fidelityLogOn. The lines come from fidelity_log.h: the tick
// line, one line per vehicle, per rider and the camera line. The state lives
// in thread-local storage: no allocation per tick.
// The characters that IKFixUp saw in the last Havok frame and that can be
// riders, and the camera after its last update. `eid` is the EID of the
// vehicle of the character (its word +0x310).
struct FidelityRider {
    std::uint32_t eid = 0, character = 0;
};
thread_local FidelityRider fidelityRiderList[fidelity_log::maxRiders];
thread_local unsigned fidelityRiderCount = 0;
thread_local std::uint64_t fidelityRiderFrame = 0;
thread_local float fidelityCamera[6] = {};
thread_local bool fidelityCameraValid = false;
thread_local fidelity_log::Sample fidelitySample;

// IKFixUp runs for the characters of a frame. The list holds the characters
// of one Havok frame: a new frame number starts a new list.
void fidelityRider(ppu_context* context) {
    const auto self = static_cast<std::uint32_t>(context->gpr[3]);
    if (!self) return;
    if (fidelityRiderFrame != trajectoryFrame) {
        fidelityRiderFrame = trajectoryFrame;
        fidelityRiderCount = 0;
    }
    for (unsigned i = 0; i < fidelityRiderCount; ++i)
        if (fidelityRiderList[i].character == self) return;
    if (fidelityRiderCount == fidelity_log::maxRiders) return;
    fidelityRiderList[fidelityRiderCount++] = {vm_read32(self + characterVehicle), self};
}

// The bones of the arm trace set of a character in the world: for each arm
// the middle bone and the end bone (the bone indices that IKFixUp uses).
void fidelityBones(std::uint32_t self, float (*position)[3]) {
    const auto controller = vm_read32(self + characterController);
    const auto pose = vm_read32(self + characterPose);
    const std::uint32_t transforms = pose ? vm_read32(pose + 0x10) : 0;
    for (unsigned a = 0; a < arms; ++a) {
        const int mid = controller ? guestInt(controller + 8 + 4 * a) : -1;
        const int end = controller ? guestInt(controller + 0x10 + 4 * a) : -1;
        if (transforms && mid >= 0 && static_cast<std::uint32_t>(mid) < boneLimit)
            readPosition(transforms + boneBytes * static_cast<std::uint32_t>(mid), position[2 * a]);
        if (transforms && end >= 0 && static_cast<std::uint32_t>(end) < boneLimit)
            readPosition(transforms + boneBytes * static_cast<std::uint32_t>(end), position[2 * a + 1]);
    }
}

// The camera after its update: the position is the second spring, the
// direction goes from there to the look point.
void fidelityCameraSample(std::uint32_t camera) {
    readPosition(static_cast<std::uint32_t>(camera + spring2Offset), fidelityCamera);
    readPosition(static_cast<std::uint32_t>(camera + lookOffset), fidelityCamera + 3);
    for (unsigned i = 0; i < 3; ++i) fidelityCamera[3 + i] -= fidelityCamera[i];
    fidelityCameraValid = true;
}

// The vehicleID of the driver entry with this EID. Character +0x310 holds the
// EID of the vehicle of a rider, not the vehicleID. AIRACEMANAGER::
// GetDriverPtrFromEID (0x15161C) finds the entry by the word +0x78 of each
// driver entry; the entry keeps its vehicleID at +0x7C. 0 without a race
// manager, without an entry for the EID, or for the EID 0.
constexpr std::int32_t driverLimit = 32;
std::uint32_t driverVehicleOfEid(ppu_context* context, std::uint32_t eid) {
    if (!eid) return 0;
    const std::uint64_t manager = vm_read32(vm_read32(context->gpr[2] - raceManagerSlot));
    if (!manager) return 0;
    const auto stored = static_cast<std::int32_t>(vm_read32(manager + managerDrivers));
    const std::int32_t drivers = stored < driverLimit ? stored : driverLimit;
    for (std::int32_t i = 0; i < drivers; ++i) {
        const std::uint64_t entry = manager + static_cast<std::uint64_t>(i) * driverStride;
        if (vm_read32(entry + driverEid) == eid) return vm_read32(entry + driverVehicle);
    }
    return 0;
}

// The lines of one tick. Every active slot of the vehicle system with a body
// is a vehicle. The riders are the characters of the list whose EID leads to
// one of these vehicles. The tick number comes from physics_clock.
void fidelityTickLine(ppu_context* context) {
    fidelity_log::Sample& s = fidelitySample;
    s = fidelity_log::Sample{};
    s.tick = physics_clock::fidelityTick().fetch_add(1, relaxed);
    const std::uint64_t system = vm_read32(vm_read32(context->gpr[2] + vehicleSystemSlot));
    for (unsigned slot = 0; system && slot != vehicleSlots; ++slot) {
        const std::uint64_t state = system + slot * slotStride;
        const std::uint64_t action = vm_read8(state + activeOffset) ? vm_read32(state + actionOffset) : 0;
        const std::uint64_t body = action ? vm_read32(action + actionBodyOffset) : 0;
        if (!body) continue;
        if (s.vehicleCount == fidelity_log::maxVehicles) break;
        auto& v = s.vehicles[s.vehicleCount++];
        v.id = vm_read32(state + idOffset);
        readPosition(static_cast<std::uint32_t>(body + bodyPosition), v.position);
        float rotation[9];
        for (unsigned column = 0; column != 3; ++column)
            readPosition(static_cast<std::uint32_t>(body + bodyRotation + 16 * column), rotation + 3 * column);
        fidelity_log::orientation(rotation, v.orientation);
        readPosition(static_cast<std::uint32_t>(body + bodyLinear), v.linear);
        readPosition(static_cast<std::uint32_t>(body + bodyAngular), v.angular);
    }
    for (unsigned i = 0; i < fidelityRiderCount; ++i) {
        const FidelityRider& rider = fidelityRiderList[i];
        const std::uint32_t vehicle = driverVehicleOfEid(context, rider.eid);
        bool rides = false;
        for (unsigned n = 0; n < s.vehicleCount; ++n) rides = rides || s.vehicles[n].id == vehicle;
        if (!rides || s.riderCount == fidelity_log::maxRiders) continue;
        auto& r = s.riders[s.riderCount++];
        r.vehicle = vehicle;
        r.character = rider.character;
        fidelityBones(rider.character, r.bone);
    }
    s.camera = fidelityCameraValid;
    for (unsigned i = 0; i < 3; ++i) {
        s.cameraPosition[i] = fidelityCamera[i];
        s.cameraDirection[i] = fidelityCamera[3 + i];
    }
    fidelity_log::print(s);
}

// The hkRagdollInstance of the character. RagDollController keeps it at +0x14
// (DoRagdollFeedback 0x2432B0 reads it there). The instance keeps the array
// of its rigid bodies at +0x08 and the ragdoll data at +0x20; the data keeps
// the bone count at +0x10.
[[maybe_unused]] std::uint32_t ragdollInstance(std::uint32_t self) {
    const auto controller = vm_read32(self + characterRagdoll);
    return controller ? vm_read32(controller + 0x14) : 0;
}

// The rigid body of each upper arm: the body with its center of mass nearest
// to the middle of the bone between the mid bone and the end bone, in the
// world. The bodies of a ride keep their index while the distance stays
// below half a metre.
[[maybe_unused]] void matchBodies(std::uint32_t self, RagdollFrame& frame) {
    const auto controller = vm_read32(self + characterController);
    const auto ragdoll = ragdollInstance(self);
    const auto pose = vm_read32(self + characterPose);
    const std::uint32_t transforms = pose ? vm_read32(pose + 0x10) : 0;
    const std::uint32_t data = ragdoll ? vm_read32(ragdoll + 0x20) : 0;
    const auto count = data ? std::min<std::uint32_t>(vm_read32(data + 0x10), ragdollBodyLimit) : 0u;
    const std::uint32_t bodies = count ? vm_read32(ragdoll + 8) : 0;
    for (unsigned a = 0; a < arms; ++a) {
        frame.body[a] = -1;
        const int mid = controller ? guestInt(controller + 8 + 4 * a) : -1;
        const int end = controller ? guestInt(controller + 0x10 + 4 * a) : -1;
        const bool bones = transforms && mid >= 0 && end >= 0 && static_cast<std::uint32_t>(mid) < boneLimit &&
                           static_cast<std::uint32_t>(end) < boneLimit;
        if (!bones || !bodies) continue;
        float middle[3], world[3];
        for (unsigned c = 0; c < 3; ++c)
            middle[c] = 0.5f * (guestFloat(transforms + boneBytes * static_cast<std::uint32_t>(mid) + 4 * c) +
                               guestFloat(transforms + boneBytes * static_cast<std::uint32_t>(end) + 4 * c));
        worldPosition(self, middle, world);
        const auto distanceOf = [&](unsigned index) {
            const std::uint32_t body = vm_read32(bodies + 4 * index);
            float sum = 0.0f;
            for (unsigned c = 0; c < 3; ++c) {
                const float e = guestFloat(body + bodyPosition + 4 * c) - world[c];
                sum += e * e;
            }
            return std::sqrt(sum);
        };
        int best = -1;
        float bestDistance = 0.5f;
        if (armBody[a] >= 0 && static_cast<unsigned>(armBody[a]) < count) {
            const float known = distanceOf(static_cast<unsigned>(armBody[a]));
            if (known < bestDistance) {
                best = armBody[a];
                bestDistance = known;
            }
        }
        for (unsigned index = 0; index < count; ++index) {
            const float distance = distanceOf(index);
            if (distance < bestDistance) {
                best = static_cast<int>(index);
                bestDistance = distance;
            }
        }
        armBody[a] = frame.body[a] = best;
        frame.distance[a] = bestDistance;
    }
}

// The position and the velocity of the matched bodies.
void sampleBodies(std::uint32_t self, const RagdollFrame& frame, BodySample* sample) {
    const auto ragdoll = ragdollInstance(self);
    const std::uint32_t bodies = ragdoll ? vm_read32(ragdoll + 8) : 0;
    for (unsigned a = 0; a < arms; ++a) {
        if (frame.body[a] < 0 || !bodies) continue;
        const std::uint32_t body = vm_read32(bodies + 4 * static_cast<std::uint32_t>(frame.body[a]));
        readPosition(body + bodyPosition, sample[a].position);
        readPosition(body + bodyLinear, sample[a].velocity);
    }
}

// Appends formatted text to a line of `capacity` bytes.
void appendText(char* line, std::size_t& used, std::size_t capacity, const char* format, ...) {
    std::va_list arguments;
    va_start(arguments, format);
    const int written = std::vsnprintf(line + used, capacity - used, format, arguments);
    va_end(arguments);
    appended(used, written, capacity);
}

void appendPosition(char* line, std::size_t& used, const float* position) {
    appendText(line, used, armLineBytes, "%.3f,%.3f,%.3f", static_cast<double>(position[0]),
               static_cast<double>(position[1]), static_cast<double>(position[2]));
}

// One [arm] line: the arms before and after the IK, the targets, the vehicle
// nodes, the matrices of the Character and the finished transform
// evaluations around the IK (native: the native scene evaluation; lifted:
// Hierarchy::Evaluate; nt and lt: the thread of the last one). f and k are
// the Havok frame and the tick of this thread; hf and hk are those of the
// last entry of any thread that completed a tick.
void armTraceLine(const ArmFrame& frame) {
    char line[armLineBytes];
    std::size_t used = 0;
    float position[nodes][3] = {};
    const std::uint32_t world = frame.hierarchy ? vm_read32(frame.hierarchy + hierarchyWorld) : 0;
    const std::uint32_t count = frame.hierarchy ? vm_read32(frame.hierarchy + hierarchyCount) : 0;
    for (unsigned i = 0; i < nodes; ++i) {
        const bool valid = world && frame.node[i] >= 0 && static_cast<std::uint32_t>(frame.node[i]) < count;
        if (valid)
            readPosition(world + matrixBytes * static_cast<std::uint32_t>(frame.node[i]) + matrixRow, position[i]);
    }
    const std::uint32_t flag = frame.hierarchy ? vm_read8(frame.hierarchy + hierarchyFlag) : 0;
    appendText(line, used, armLineBytes,
               "[arm] f=%llu k=%llu hf=%llu hk=%llu tid=%llu st=%u player=%08X self=%08X h=%08X",
               static_cast<unsigned long long>(trajectoryFrame),
               static_cast<unsigned long long>(trajectoryTick),
               static_cast<unsigned long long>(frame.publishedFrame),
               static_cast<unsigned long long>(frame.publishedTick),
               static_cast<unsigned long long>(hostThreadId()), motorstorm::jobs::thread_hash(),
               frame.player, frame.self, frame.hierarchy);
    for (unsigned a = 0; a < arms; ++a) {
        const ArmCall& call = frame.call[a];
        if (!call.ran) {
            appendText(line, used, armLineBytes, " | L%u=-", a);
            continue;
        }
        appendText(line, used, armLineBytes, " | L%u=t=", a);
        appendPosition(line, used, call.target);
        appendText(line, used, armLineBytes, " u=");
        appendPosition(line, used, call.second);
        appendText(line, used, armLineBytes, " b=%d,%d,%d,%d w=%.3f r8=%d r9=%d pre=", call.bone[0], call.bone[1],
                   call.bone[2], call.bone[3], static_cast<double>(call.weight), call.argument8, call.argument9);
        for (unsigned i = 0; i < chainBones; ++i) {
            if (i) appendText(line, used, armLineBytes, "|");
            appendPosition(line, used, call.before[i]);
        }
        appendText(line, used, armLineBytes, " post=");
        for (unsigned i = 0; i < chainBones; ++i) {
            if (i) appendText(line, used, armLineBytes, "|");
            appendPosition(line, used, call.after[i]);
        }
        appendText(line, used, armLineBytes, " bs=%d,%d,%d,%d q=%.3f,%.3f,%.3f,%.3f", call.state[0],
                   call.state[1], call.state[2], call.state[3], static_cast<double>(call.rotation[0]),
                   static_cast<double>(call.rotation[1]), static_cast<double>(call.rotation[2]),
                   static_cast<double>(call.rotation[3]));
    }
    appendText(line, used, armLineBytes, " | foot=");
    for (unsigned a = 0; a < arms; ++a) {
        if (a) appendText(line, used, armLineBytes, "|");
        appendPosition(line, used, frame.foot[a]);
    }
    appendText(line, used, armLineBytes, " | nodes=");
    for (unsigned i = 0; i < nodes; ++i) {
        appendText(line, used, armLineBytes, "%s%d@", i ? " " : "", frame.node[i]);
        appendPosition(line, used, position[i]);
    }
    appendText(line, used, armLineBytes, " hflag=%u |", static_cast<unsigned>(flag));
    for (unsigned i = 0; i < 5; ++i) {
        appendText(line, used, armLineBytes, " m%03X=", static_cast<unsigned>(characterMatrix[i]));
        appendPosition(line, used, frame.matrix[i]);
    }
    appendText(line, used, armLineBytes,
               " | jobs native=%llu nt=%u lifted=%llu lt=%u -> native=%llu nt=%u lifted=%llu lt=%u",
               static_cast<unsigned long long>(frame.nativeBefore), frame.nativeThreadBefore,
               static_cast<unsigned long long>(frame.liftedBefore), frame.liftedThreadBefore,
               static_cast<unsigned long long>(motorstorm::jobs::native_finished.load(relaxed)),
               motorstorm::jobs::native_thread.load(relaxed),
               static_cast<unsigned long long>(motorstorm::jobs::lifted_finished.load(relaxed)),
               static_cast<unsigned long long>(motorstorm::jobs::lifted_thread.load(relaxed)));
    appendText(line, used, armLineBytes, " | havok t=%u s=%u dtms=%.3f", frame.entry.ticks,
               frame.entry.substeps, static_cast<double>(frame.entry.dt) * 1000.0);
    const RagdollFrame& ragdoll = frame.ragdoll;
    if (!ragdoll.active) {
        appendText(line, used, armLineBytes, " | rag -");
    } else {
        appendText(line, used, armLineBytes,
                   " | rag a=%u fb=%u cd=%d w=%.3f target=%.3f step=%.3f after=%.3f state=%d",
                   ragdoll.activeFlag, ragdoll.feedback, ragdoll.countdown, static_cast<double>(ragdoll.blend),
                   static_cast<double>(ragdoll.blendTarget), static_cast<double>(ragdoll.blendStep),
                   static_cast<double>(ragdoll.blendAfter), ragdoll.type);
    }
    for (unsigned a = 0; a < arms; ++a) {
        if (!ragdoll.active || ragdoll.body[a] < 0) {
            appendText(line, used, armLineBytes, " | R%u -", a);
            continue;
        }
        appendText(line, used, armLineBytes, " | R%u pre=", a);
        appendPosition(line, used, ragdoll.before[a]);
        appendText(line, used, armLineBytes, " post=");
        appendPosition(line, used, ragdoll.after[a]);
        appendText(line, used, armLineBytes, " rb=%d d=%.3f bp=", ragdoll.body[a],
                   static_cast<double>(ragdoll.distance[a]));
        appendPosition(line, used, ragdoll.bodyBefore[a].position);
        appendText(line, used, armLineBytes, " bv=");
        appendPosition(line, used, ragdoll.bodyBefore[a].velocity);
        appendText(line, used, armLineBytes, " ap=");
        appendPosition(line, used, ragdoll.bodyAfter[a].position);
        appendText(line, used, armLineBytes, " av=");
        appendPosition(line, used, ragdoll.bodyAfter[a].velocity);
    }
    // MS_ARM_TRACE=2: the rg record of the ragdoll base of the call of
    // DoRagdollFeedback that ran for this line.
    if (armTraceLevel() == 2) {
        if (!ragdoll.active || !ragdoll.base) {
            appendText(line, used, armLineBytes, " | rg -");
        } else {
            appendText(line, used, armLineBytes, " | rg A=");
            appendPosition(line, used, ragdoll.animation[0]);
            appendText(line, used, armLineBytes, " Rm=");
            appendPosition(line, used, ragdoll.ragdollPose[0]);
            appendText(line, used, armLineBytes, " Tn=%.4f,%.4f,%.4f Tx=%.4f,%.4f,%.4f",
                       static_cast<double>(ragdoll.now[0]), static_cast<double>(ragdoll.now[1]),
                       static_cast<double>(ragdoll.now[2]), static_cast<double>(ragdoll.next[0]),
                       static_cast<double>(ragdoll.next[1]), static_cast<double>(ragdoll.next[2]));
            if (std::isfinite(ragdoll.velocity[0]))
                appendText(line, used, armLineBytes, " X=%.4f,%.4f,%.4f", static_cast<double>(ragdoll.velocity[0]),
                           static_cast<double>(ragdoll.velocity[1]), static_cast<double>(ragdoll.velocity[2]));
            else
                appendText(line, used, armLineBytes, " X=-");
            appendText(line, used, armLineBytes, " A1=");
            appendPosition(line, used, ragdoll.animation[1]);
            appendText(line, used, armLineBytes, " Rm1=");
            appendPosition(line, used, ragdoll.ragdollPose[1]);
        }
    }
    std::fprintf(stderr, "%s\n", line);
    std::fflush(stderr);
}
}

// Vehicle::HierarchyGet 0x6D73FC. The trace keeps the hierarchy that IKFixUp
// reads: that call returns to 0x2369F0.
void motorstorm_observe_hierarchy_get(ppu_context* context) {
    game_original_hierarchy_get(context);
    if (armTrace() && armFrame.active && context->lr == 0x002369F0u)
        armFrame.hierarchy = static_cast<std::uint32_t>(context->gpr[3]);
}

// Hierarchy::Evaluate 0x85BEE0 counts each finished lifted evaluation.
void motorstorm_observe_evaluate_hierarchy(ppu_context* context) {
    game_original_evaluate_hierarchy(context);
    if (armTrace()) {
        motorstorm::jobs::lifted_thread.store(motorstorm::jobs::thread_hash());
        motorstorm::jobs::lifted_finished.fetch_add(1);
    }
}

// IKController::DoFootIK 0x23D070: the trace keeps the target of the leg.
void motorstorm_observe_do_foot_ik(ppu_context* context) {
    if (armTrace() && armFrame.active) {
        const auto leg = static_cast<std::uint32_t>(context->gpr[5]);
        if (leg < arms) readPosition(static_cast<std::uint32_t>(context->gpr[6]), armFrame.foot[leg]);
    }
    game_original_do_foot_ik(context);
}

// IKController::DoArmIK 0x23D638: the trace keeps the arguments and the
// positions of the bones of the arm before and after the body.
void motorstorm_observe_do_arm_ik(ppu_context* context) {
    ArmCall* call = nullptr;
    if (armTrace() && armFrame.active) {
        const auto arm = static_cast<std::uint32_t>(context->gpr[5]);
        if (arm < arms) call = &armFrame.call[arm];
    }
    std::uint32_t pose = 0;
    if (call) {
        const auto controller = static_cast<std::uint32_t>(context->gpr[3]);
        const auto arm = static_cast<std::uint32_t>(context->gpr[5]);
        *call = ArmCall{};
        call->ran = true;
        for (unsigned i = 0; i < chainBones; ++i) call->bone[i] = guestInt(controller + 8 * i + 4 * arm);
        call->weight = guestFloat(controller + 0x20 + 4 * arm);
        call->argument8 = static_cast<int>(static_cast<std::uint32_t>(context->gpr[8]));
        call->argument9 = static_cast<int>(static_cast<std::uint32_t>(context->gpr[9]));
        readPosition(static_cast<std::uint32_t>(context->gpr[6]), call->target);
        readPosition(static_cast<std::uint32_t>(context->gpr[7]), call->second);
        readBones(static_cast<std::uint32_t>(context->gpr[4]), call->bone, call->before[0]);
        for (unsigned i = 0; i < chainBones; ++i) call->state[i] = boneState(controller, call->bone[i]);
        pose = static_cast<std::uint32_t>(context->gpr[4]);
        const std::uint32_t transforms = pose ? vm_read32(pose + 0x10) : 0;
        if (transforms && call->bone[1] >= 0 && static_cast<std::uint32_t>(call->bone[1]) < boneLimit)
            for (unsigned c = 0; c < 4; ++c)
                call->rotation[c] = guestFloat(transforms + boneBytes * static_cast<std::uint32_t>(call->bone[1]) +
                                               boneRotation + 4 * c);
    }
    game_original_do_arm_ik(context);
    // Register r4 is volatile: the body of DoArmIK changes it, so the chain after the body
    // is read through the pose pointer of the entry.
    if (call) readBones(pose, call->bone, call->after[0]);
}

namespace {

// MS_ARM_RAGDOLL_POS_LIMIT (metres per second) and MS_ARM_RAGDOLL_ROT_LIMIT
// (degrees per second) limit the change of each bone of the blended ragdoll
// pose of the player rider between two frames (candidate 3 of the arm read).
// RagDollController::DoRagdollFeedback 0x2432B0 blends the local pose of the
// animation with the local pose of the bodies (labels 0x243E14 and 0x243C44)
// and gives the array to hkSkeletonUtils::transformLocalPoseToWorldPose at
// 0x2438EC. The observer of that function holds the translation of each bone
// below the rate times the frame time and turns its quaternion toward the
// value of the frame before. The scale stays. The pose of the frame before is
// replaced without a limit after a ragdoll countdown above 0, a blend of 0,
// another state type, another controller, a gap above 100 ms or another count
// of bones. One [armlim] line per game second holds the calls, the bones, the
// clamped bones and the largest translation and angle before the limit. An
// unset value or 0 switches that limit off.
constexpr unsigned ragdollBoneLimit = 64;

// The rate of one limit switch. An unset value or 0 is 0 (off).
double armRagdollLimitRate(const char* name) {
    const char* mode = std::getenv(name);
    if (!mode || !*mode || std::strcmp(mode, "0") == 0) return 0.0;
    char* end = nullptr;
    const double value = std::strtod(mode, &end);
    if (end == mode || *end || !(value > 0.0) || !(value < 1.0e6))
        throw std::runtime_error("MS_ARM_RAGDOLL_POS_LIMIT and MS_ARM_RAGDOLL_ROT_LIMIT must be numbers "
                                 "above 0 and below 1e6");
    return value;
}

// The rates of the two limit switches: metres per second, then degrees per second.
const double* armRagdollLimitRates() {
    static const double rates[2] = {armRagdollLimitRate("MS_ARM_RAGDOLL_POS_LIMIT"),
                                    armRagdollLimitRate("MS_ARM_RAGDOLL_ROT_LIMIT")};
    return rates;
}

// True when one of the two limit switches is above 0. The Havok entry keeps
// the frame time of the frame for the limit, also with the arm trace off.
[[maybe_unused]] bool armRagdollLimitOn() {
    const double* rates = armRagdollLimitRates();
    return rates[0] > 0.0 || rates[1] > 0.0;
}

struct RagdollLimit {
    bool on = false, active = false, fresh = true;
    double position = 0.0, rotation = 0.0, dt = 0.0;
    double largestPosition = 0.0, largestRotation = 0.0;
    int type = -1, count = 0;
    std::uint32_t controller = 0;
    std::uint64_t tick = 0, second = ~std::uint64_t(0);
    std::uint64_t lines = 0, bones = 0, clamped = 0;
    float bone[ragdollBoneLimit][8] = {};
};
thread_local RagdollLimit ragdollLimit;

// The frame of the limit starts with Character::ApplyRagdoll of the player
// rider that has an active ragdoll.
void armRagdollLimitStart(ppu_context* context) {
    RagdollLimit& limit = ragdollLimit;
    limit.active = false;
    const double* rates = armRagdollLimitRates();
    limit.position = rates[0];
    limit.rotation = rates[1];
    limit.on = limit.position > 0.0 || limit.rotation > 0.0;
    if (!limit.on) return;
    const auto self = static_cast<std::uint32_t>(context->gpr[3]);
    const std::uint32_t player = playerEid(context);
    if (!player || !self || vm_read32(self + characterVehicle) != player) return;
    const auto controller = vm_read32(self + characterRagdoll);
    if (!controller || !vm_read8(controller + 0x8D)) return;
    const auto states = vm_read32(self + characterStates);
    const auto current = states ? vm_read32(states + 4) : 0;
    const int type = current ? static_cast<std::int32_t>(vm_read32(current)) : -1;
    const bool countdown = static_cast<std::int32_t>(vm_read32(controller + 0x84)) > 0;
    const bool blend = guestFloat(controller + 0xB4) > 0.0f;
    const bool gap = limit.tick && trajectoryTick > limit.tick + 3;
    limit.fresh = countdown || !blend || gap || type != limit.type || controller != limit.controller;
    limit.type = type;
    limit.controller = controller;
    limit.tick = trajectoryTick;
    limit.dt = static_cast<double>(entryFact.dt);
    limit.active = true;
    ++limit.lines;
}

// The frame of the limit ends with the return of Character::ApplyRagdoll. A
// new game second prints the line of the second before.
void armRagdollLimitEnd() {
    RagdollLimit& limit = ragdollLimit;
    limit.active = false;
    if (!limit.on) return;
    const std::uint64_t second = trajectoryTick / 30;
    if (second == limit.second) return;
    const bool report = limit.second != ~std::uint64_t(0);
    limit.second = second;
    if (!report) return;
    if (limit.lines)
        std::fprintf(stderr, "[armlim] lines=%llu bones=%llu clamped=%llu pos_mm=%.1f rot_deg=%.1f\n",
                     static_cast<unsigned long long>(limit.lines), static_cast<unsigned long long>(limit.bones),
                     static_cast<unsigned long long>(limit.clamped), limit.largestPosition * 1000.0,
                     limit.largestRotation);
    std::fflush(stderr);
    limit.lines = limit.bones = limit.clamped = 0;
    limit.largestPosition = limit.largestRotation = 0.0;
}

// Eight words of one bone of the blended pose: the translation, the pad word
// and the quaternion. The scale follows at +0x20.
void readRagdollBone(std::uint32_t bone, float* out) {
    for (unsigned c = 0; c != 8; ++c) out[c] = guestFloat(bone + 4 * c);
}

// The limit at the call 0x2438EC: r6 holds N bones of 48 bytes.
void armRagdollLimitPose(ppu_context* context) {
    RagdollLimit& limit = ragdollLimit;
    if (!limit.active) return;
    const int count = static_cast<int>(static_cast<std::uint32_t>(context->gpr[3]));
    const auto pose = static_cast<std::uint32_t>(context->gpr[6]);
    if (!pose || count <= 0) return;
    const int bones = count < static_cast<int>(ragdollBoneLimit) ? count : static_cast<int>(ragdollBoneLimit);
    const double position = limit.position * limit.dt;
    const double rotation = limit.rotation * limit.dt * (3.141592653589793 / 180.0);
    if (limit.fresh || count != limit.count) {
        limit.fresh = false;
        limit.count = count;
        for (int i = 0; i != bones; ++i) readRagdollBone(pose + boneBytes * static_cast<unsigned>(i), limit.bone[i]);
    } else {
        for (int i = 0; i != bones; ++i) {
            const std::uint32_t address = pose + boneBytes * static_cast<unsigned>(i);
            float value[8];
            readRagdollBone(address, value);
            bool clamped = false;
            double delta[3] = {value[0] - limit.bone[i][0], value[1] - limit.bone[i][1], value[2] - limit.bone[i][2]};
            const double length = std::sqrt(delta[0] * delta[0] + delta[1] * delta[1] + delta[2] * delta[2]);
            if (position > 0.0 && length > position) {
                for (unsigned c = 0; c != 3; ++c)
                    value[c] = static_cast<float>(limit.bone[i][c] + delta[c] / length * position);
                if (length > limit.largestPosition) limit.largestPosition = length;
                clamped = true;
            }
            double turn[4] = {value[4], value[5], value[6], value[7]};
            double dot = 0.0;
            for (unsigned c = 0; c != 4; ++c) dot += limit.bone[i][4 + c] * turn[c];
            if (dot < 0.0) {
                for (double& part : turn) part = -part;
                dot = -dot;
            }
            const double angle = dot < 1.0 ? 2.0 * std::acos(dot) : 0.0;
            if (rotation > 0.0 && angle > rotation) {
                const double t = rotation / angle;
                double norm = 0.0;
                for (unsigned c = 0; c != 4; ++c) {
                    turn[c] = limit.bone[i][4 + c] + t * (turn[c] - limit.bone[i][4 + c]);
                    norm += turn[c] * turn[c];
                }
                norm = std::sqrt(norm);
                for (unsigned c = 0; c != 4; ++c) value[4 + c] = static_cast<float>(turn[c] / norm);
                const double degrees = angle * (180.0 / 3.141592653589793);
                if (degrees > limit.largestRotation) limit.largestRotation = degrees;
                clamped = true;
            }
            if (clamped) {
                // The translation and the quaternion. The pad word stays as read.
                for (const unsigned c : {0u, 1u, 2u, 4u, 5u, 6u, 7u}) {
                    std::uint32_t bits = 0;
                    std::memcpy(&bits, &value[c], 4);
                    vm_write32(address + 4 * c, bits);
                }
                ++limit.clamped;
            }
            for (unsigned c = 0; c != 8; ++c) limit.bone[i][c] = value[c];
        }
    }
    limit.bones += static_cast<std::uint64_t>(bones);
}

} // namespace

namespace {

// MS_ARM_RAGDOLL_PER_TICK=1 runs the ragdoll feedback once per Havok tick
// (candidate B of the arm read). Character::ApplyRagdoll 0x237FC4 runs once
// per frame, after the Havok entry of the frame, and gives the frame time
// as dt to RagDollController::DoRagdollFeedback 0x2432B0. Its call of
// hkRagdollRigidBodyController::driveToPose (0x243AD8) ends in
// hkKeyFrameHierarchyUtility::applyKeyFrame 0x9A4D3C: the position error
// and the rotation error become velocities through 1 / dt (0x9A53A8), and
// the bodies get the velocities. A frame of two ticks holds one target for
// two ticks. With the switch on, the Havok wrapper runs the feedback of
// each character again after each tick that is not the last tick of the
// entry, with the world time of that tick as dt. The natural call of the
// frame is the call of the last tick: it runs with the time of that tick as
// dt, and it does not run in a frame without a tick. The extra calls use
// the animation pose of the frame before; the natural call uses the pose of
// the frame. The feedback path of ApplyRagdoll needs the byte at +0x355,
// the ragdoll controller at +0x350, no byte at +0x375 (the velocity delta)
// and no byte at +0x354 (the crash ragdoll): a character on another path
// gets no extra call. The thread holds one record for each of at most 16
// characters (then the record of the next slot is replaced): self, the TOC
// and the bool argument of its last call on the feedback path. A record
// gives extra calls only when the natural call of the character ran after
// the last entry with a tick. One [armtick] line per game second holds the
// calls. The first line with a character that has a driver holds the gains
// and the limits of two bones of the controller of the first such character
// of the thread (11 floats of a record of stride 0x30), once per thread.
// The line ends with the host thread (tid). An unset value or 0 switches it
// off.
[[maybe_unused]] bool armRagdollPerTickOn() {
    static const bool on = [] {
        const char* mode = std::getenv("MS_ARM_RAGDOLL_PER_TICK");
        if (mode && std::strcmp(mode, "0") && std::strcmp(mode, "1"))
            throw std::runtime_error("MS_ARM_RAGDOLL_PER_TICK must be 0 or 1");
        return mode && std::strcmp(mode, "0") != 0;
    }();
    return on;
}

constexpr unsigned ragdollCharacters = 16;

struct RagdollCharacter {
    std::uint32_t self = 0, toc = 0;
    std::uint64_t tick = 0, frame = 0;
    unsigned flag = 0;
};

struct RagdollPerTick {
    RagdollCharacter character[ragdollCharacters] = {};
    unsigned next = 0;
    std::uint64_t tickedFrame = 0, entryTicks = 0, second = ~std::uint64_t(0);
    std::uint64_t calls = 0, natural = 0, skipped = 0, extra = 0, framesExtra = 0, ticks = 0, frames = 0,
                  maxTicks = 0;
    float tickSeconds = 0.0f;
    bool gains = true;  // the next line reads the gains of two bones
    int count = 0, index[2] = {0, 0};
    float gain[2][11] = {};
};
thread_local RagdollPerTick ragdollPerTick;

// The path of the feedback in ApplyRagdoll (0x237FD8..0x238134).
bool ragdollFeedbackPath(std::uint32_t self) {
    return vm_read8(self + 0x355) && vm_read32(self + characterRagdoll) && !vm_read8(self + 0x375) &&
           !vm_read8(self + 0x354);
}

RagdollCharacter* ragdollCharacter(std::uint32_t self) {
    for (auto& record : ragdollPerTick.character)
        if (record.self == self) return &record;
    return nullptr;
}

RagdollCharacter* ragdollCharacterAdd(std::uint32_t self) {
    for (auto& record : ragdollPerTick.character)
        if (!record.self) {
            record = RagdollCharacter{self, 0, 0, 0, 0};
            return &record;
        }
    RagdollPerTick& per = ragdollPerTick;
    RagdollCharacter& record = per.character[per.next];
    per.next = (per.next + 1) % ragdollCharacters;
    record = RagdollCharacter{self, 0, 0, 0, 0};
    return &record;
}

// The control records that applyKeyFrame reads (0x9A5660..0x9A56A0): the
// record of bone i is [[driver] + 0x30 * map[i]] with the bone map at
// [driver + 0x24] (0 is the identity). The fields are c4, c8, cC, c10, c14,
// c18, the weight, c20, c24, c28 and c2C. Reads two bones of the character
// into the line state: the record 0 and the record at count / 2. False: the
// character has no record.
bool armRagdollPerTickGains(std::uint32_t self) {
    RagdollPerTick& per = ragdollPerTick;
    const auto controller = vm_read32(self + characterRagdoll);
    const auto driver = controller ? vm_read32(controller + 0x18) : 0;
    const auto records = driver ? vm_read32(driver) : 0;
    const int count = driver ? static_cast<std::int32_t>(vm_read32(driver + 0x18)) : 0;
    const auto map = driver ? vm_read32(driver + 0x24) : 0;
    if (!records || count <= 0 || count > 4096) return false;
    for (unsigned k = 0; k != 2; ++k) {
        const int bone = k ? count / 2 : 0;
        const int mapped = map ? static_cast<std::int32_t>(vm_read32(map + 4 * static_cast<unsigned>(bone)))
                               : bone;
        if (mapped < 0 || mapped >= count) {
            per.index[k] = -1;
            continue;
        }
        per.index[k] = mapped;
        const std::uint32_t record = records + 0x30 * static_cast<std::uint32_t>(mapped);
        for (unsigned c = 0; c != 11; ++c) per.gain[k][c] = guestFloat(record + 4 + 4 * c);
    }
    per.count = count;
    return true;
}

// Character::ApplyRagdoll with the switch on. False: no tick ran since the
// last feedback call of the character (a frame without a tick); the body
// does not run. A tick ran: the time of that tick is the dt of the call.
bool armRagdollPerTickNatural(ppu_context* context) {
    RagdollPerTick& per = ragdollPerTick;
    const auto self = static_cast<std::uint32_t>(context->gpr[3]);
    ++per.calls;
    RagdollCharacter* record = ragdollCharacter(self);
    if (record && record->tick == trajectoryTick) {
        ++per.skipped;
        return false;
    }
    if (record) context->fpr[1] = per.tickSeconds;
    ++per.natural;
    if (!ragdollFeedbackPath(self)) {
        if (record) *record = RagdollCharacter{};
        return true;
    }
    if (!record) record = ragdollCharacterAdd(self);
    record->toc = static_cast<std::uint32_t>(context->gpr[2]);
    record->flag = static_cast<unsigned>(context->gpr[5]);
    record->tick = trajectoryTick;
    record->frame = per.tickedFrame;
    return true;
}

// The entry of HavokUpdate starts.
void armRagdollPerTickEntry() { ragdollPerTick.entryTicks = 0; }

// After a tick of the entry. `last`: the tick is the last of the entry.
void armRagdollPerTickTick(ppu_context* context, float seconds, bool last) {
    RagdollPerTick& per = ragdollPerTick;
    if (!per.entryTicks++) {
        ++per.tickedFrame;
        ++per.frames;
    }
    ++per.ticks;
    if (per.entryTicks > per.maxTicks) per.maxTicks = per.entryTicks;
    per.tickSeconds = seconds;
    if (last) return;
    bool any = false;
    for (auto& record : per.character) {
        if (!record.self || record.frame + 1 != per.tickedFrame) continue;
        if (!ragdollFeedbackPath(record.self)) {
            record = RagdollCharacter{};
            continue;
        }
        // The entry of HavokUpdate keeps its registers: the call runs on a
        // copy of its context. The stack, the thread, the reserve state and
        // the non-volatile registers stay those of the entry.
        ppu_context call = *context;
        call.gpr[2] = record.toc;
        call.gpr[3] = record.self;
        call.gpr[5] = record.flag;
        call.fpr[1] = seconds;
        game_original_apply_ragdoll(&call);
        record.tick = trajectoryTick;
        ++per.extra;
        any = true;
    }
    if (any) ++per.framesExtra;
}

// The end of the entry of HavokUpdate. A new game second prints the line of
// the second before, when the second had a call or an extra call. One write:
// the lines of two threads do not interleave. tid: the host thread.
void armRagdollPerTickLine() {
    RagdollPerTick& per = ragdollPerTick;
    const std::uint64_t second = trajectoryTick / 30;
    if (second == per.second) return;
    const bool report = per.second != ~std::uint64_t(0);
    per.second = second;
    if (!report) return;
    if (per.calls || per.extra) {
        bool gains = false;
        if (per.gains) {
            // The controller of the first character with a driver.
            for (const auto& record : per.character)
                if (record.self && armRagdollPerTickGains(record.self)) {
                    per.gains = false;
                    gains = true;
                    break;
                }
        }
        char line[1024];
        std::size_t used = 0;
        appended(used, std::snprintf(line, sizeof(line),
                                     "[armtick] calls=%llu natural=%llu skipped=%llu extra=%llu frames_extra=%llu "
                                     "ticks=%llu frames=%llu max_ticks=%llu",
                                     static_cast<unsigned long long>(per.calls), static_cast<unsigned long long>(per.natural),
                                     static_cast<unsigned long long>(per.skipped), static_cast<unsigned long long>(per.extra),
                                     static_cast<unsigned long long>(per.framesExtra),
                                     static_cast<unsigned long long>(per.ticks), static_cast<unsigned long long>(per.frames),
                                     static_cast<unsigned long long>(per.maxTicks)),
                 sizeof(line));
        if (gains) {
            appended(used, std::snprintf(line + used, sizeof(line) - used, " gains count=%d", per.count), sizeof(line));
            for (unsigned k = 0; k != 2; ++k) {
                if (per.index[k] < 0) continue;
                appended(used, std::snprintf(line + used, sizeof(line) - used,
                                             " bone%d c4=%.3f c8=%.3f cC=%.3f c10=%.3f c14=%.3f c18=%.3f w=%.3f "
                                             "c20=%.3f c24=%.3f c28=%.3f c2C=%.3f",
                                             per.index[k], per.gain[k][0], per.gain[k][1], per.gain[k][2],
                                             per.gain[k][3], per.gain[k][4], per.gain[k][5], per.gain[k][6],
                                             per.gain[k][7], per.gain[k][8], per.gain[k][9], per.gain[k][10]),
                         sizeof(line));
            }
        }
        appended(used, std::snprintf(line + used, sizeof(line) - used, " tid=%llu\n",
                                     static_cast<unsigned long long>(hostThreadId())),
                 sizeof(line));
        std::fwrite(line, 1, used, stderr);
    }
    per.calls = per.natural = per.skipped = per.extra = per.framesExtra = 0;
    per.ticks = per.frames = per.maxTicks = 0;
}

} // namespace

// Character::ApplyRagdoll(float, bool) 0x237FC4: the trace keeps the state of
// the ragdoll, the mid bone of each arm and its rigid body before and after
// the body. MS_ARM_RAGDOLL_BLEND_ZERO=1 writes the blend weight to 0 here.
namespace {

// MS_ARM_RAGDOLL_DT_TICK=1 gives one tick as dt to the ragdoll drive of the
// player rider (candidate E of the arm read). Character::ApplyRagdoll
// 0x237FC4 gives the frame time to RagDollController::DoRagdollFeedback
// 0x2432B0; its fmr f1, f31 at 0x243AC4 is the only reader of dt there,
// before the call of driveToPose at 0x243AD8. applyKeyFrame 0x9A4D3C
// divides the errors by dt (0x9A53A8). The observer of DoRagdollFeedback
// sets fpr[1] to the tick seconds that game_original_havok_update got in
// this entry, for the controller of the player rider only: r3 of the call
// must be the word at self + 0x350 of the Character, which the lifted
// ApplyRagdoll loads there (lwz r3, 0x350(r30)); self is kept at the entry
// of ApplyRagdoll. A frame without a tick keeps the frame time. Other
// characters keep the frame time. MS_ARM_RAGDOLL_PER_TICK=1 does not run
// together with this switch: both on throw at start-up. One [ardt] line
// prints after each [arm] line of the trace whose ApplyRagdoll called the
// feedback: the frame, the ticks, the frame dt and the tick dt in ms, and
// err0, err1: the distance of the end bone and the mid bone of each arm in
// the pose after the call, in mm. The trace (MS_ARM_TRACE=1) prints that
// line; the switch does not need the trace.
// One [ardtc] line per game second holds the counters of the path since the
// previous line, then the same counters of the ride after `total`:
// `starts`: calls of ApplyRagdoll; `active_true`: calls of the player
// rider; `feedback_calls`: calls of DoRagdollFeedback; `pointer_mismatch`:
// calls of the player rider with another controller in r3; `called_true`:
// calls that got the tick dt; `end_runs`: calls of the player rider whose
// feedback got the tick dt; `line_prints`: [ardt] lines. The line prints at
// the end of a call of ApplyRagdoll of the player rider in the first tick
// of a game second. An unset value or 0 switches the switch off.
[[maybe_unused]] bool armRagdollDtTickOn() {
    static const bool on = [] {
        const char* mode = std::getenv("MS_ARM_RAGDOLL_DT_TICK");
        if (mode && std::strcmp(mode, "0") && std::strcmp(mode, "1"))
            throw std::runtime_error("MS_ARM_RAGDOLL_DT_TICK must be 0 or 1");
        const bool value = mode && std::strcmp(mode, "0") != 0;
        if (value && armRagdollPerTickOn())
            throw std::runtime_error("MS_ARM_RAGDOLL_DT_TICK and MS_ARM_RAGDOLL_PER_TICK do not run together");
        return value;
    }();
    return on;
}

// MS_ARM_RAGDOLL_DT_PLAN=1 (candidate G of issue 333): the dt of the ragdoll
// drive of the player rider is the time of the ticks that its command acts
// on, not the time of the frame before. `Character::ApplyRagdoll` calls
// `DoRagdollFeedback` once per frame, and `applyKeyFrame` divides by that dt
// (f31 = C1 / dt at 0x9A53A8). The command sets the body velocities for the
// ticks that follow it. The game update of frame N runs with the time of
// the plan of frame N - 1, which `HavokUpdate` of frame N runs. The command
// of frame N acts on the ticks of frame N + 1: the plan of frame N
// (`physics_clock::driveHorizonSeconds`). The console runs one tick per
// frame, so both numbers are 33.333 ms. A command of one tick in a frame of
// two ticks moves the bodies half the way, and the next command pulls them
// back. The switch needs MS_FRAME_TICKS=1 with MS_PHYSICS_HZ=30, and does
// not run together with MS_ARM_RAGDOLL_DT_TICK=1: both write f1 at the same
// entry. An unset value or 0 switches the switch off.
// One [ardtp] line per game second holds the counters of the path since the
// previous line, then the same counters of the ride after `total`:
// `calls`: calls of DoRagdollFeedback of the player rider that got the
// horizon; `ticks1`, `ticks2`: calls with a plan of one or two ticks;
// `ticks0`: calls with a plan without a tick, where the horizon comes from
// the predicted plan of the next frame; `horizon_ms_min`, `horizon_ms_mean`,
// `horizon_ms_max`: the horizon in ms. The line prints at the end of a call
// of ApplyRagdoll of the player rider in the first tick of a game second.
[[maybe_unused]] bool armRagdollDtPlanOn() {
    static const bool on = [] {
        const char* mode = std::getenv("MS_ARM_RAGDOLL_DT_PLAN");
        if (mode && std::strcmp(mode, "0") && std::strcmp(mode, "1"))
            throw std::runtime_error("MS_ARM_RAGDOLL_DT_PLAN must be 0 or 1");
        const bool value = mode && std::strcmp(mode, "0") != 0;
        if (value && armRagdollDtTickOn())
            throw std::runtime_error("MS_ARM_RAGDOLL_DT_PLAN and MS_ARM_RAGDOLL_DT_TICK do not run together");
        if (value && !physics_clock::wholeTickFrames())
            throw std::runtime_error("MS_ARM_RAGDOLL_DT_PLAN needs MS_FRAME_TICKS=1 and MS_PHYSICS_HZ=30");
        return value;
    }();
    return on;
}

// The entry of HavokUpdate starts: the frame has no tick yet.
void armRagdollDtEntry() { ragdollDt.ticks = 0; }

// After a tick of the entry.
void armRagdollDtTick(float seconds) {
    ragdollDt.seconds = seconds;
    ++ragdollDt.ticks;
}

// The entry of ApplyRagdoll. The rider of the vehicle of the player is the
// character of the switch.
void armRagdollDtStart(ppu_context* context) {
    RagdollDtTrace& dt = ragdollDt;
    RagdollDtCounters& counters = ragdollDtCounters;
    dt.called = false;
    const auto self = static_cast<std::uint32_t>(context->gpr[3]);
    const std::uint32_t player = playerEid(context);
    dt.active = player && self && vm_read32(self + characterVehicle) == player;
    dt.self = self;
    ++counters.starts;
    ++counters.allStarts;
    counters.activeTrue += dt.active;
    counters.allActiveTrue += dt.active;
}

// The entry of DoRagdollFeedback: r3 is the controller of the character, the
// word that the lifted ApplyRagdoll loads from the field of the Character.
void armRagdollDtFeedback(ppu_context* context) {
    RagdollDtTrace& dt = ragdollDt;
    RagdollDtCounters& counters = ragdollDtCounters;
    dt.called = false;
    ++counters.feedbackCalls;
    ++counters.allFeedbackCalls;
    const std::uint32_t controller = dt.active ? vm_read32(dt.self + characterRagdoll) : 0;
    if (!controller || context->gpr[3] != controller) {
        counters.pointerMismatch += dt.active;
        counters.allPointerMismatch += dt.active;
        return;
    }
    dt.called = true;
    ++counters.calledTrue;
    ++counters.allCalledTrue;
    dt.frameDt = static_cast<float>(context->fpr[1]);
    dt.tickDt = dt.ticks ? dt.seconds : dt.frameDt;
    context->fpr[1] = dt.tickDt;
}

// The entry of DoRagdollFeedback with MS_ARM_RAGDOLL_DT_PLAN=1: the dt of the
// player rider becomes the time of the ticks that its command acts on.
// Another character keeps the frame time.
void armRagdollDtPlanFeedback(ppu_context* context) {
    RagdollDtTrace& dt = ragdollDt;
    RagdollDtCounters& counters = ragdollDtCounters;
    const std::uint32_t controller = dt.active ? vm_read32(dt.self + characterRagdoll) : 0;
    if (!controller || context->gpr[3] != controller) return;
    const float horizon = physics_clock::driveHorizonSeconds();
    context->fpr[1] = horizon;
    const unsigned ticks = physics_clock::clock().plan.ticks;
    RagdollDtPlanCounters* sets[] = {&counters.plan, &counters.allPlan};
    for (RagdollDtPlanCounters* set : sets) set->add(horizon, ticks);
}

// The end of ApplyRagdoll: the line state and the arm errors of the pose.
void armRagdollDtEnd(RagdollDtTrace& out) {
    out = ragdollDt;
    const auto controller = vm_read32(ragdollDt.self + characterController);
    const auto pose = vm_read32(ragdollDt.self + characterPose);
    for (unsigned a = 0; a < arms; ++a) {
        // start, mid, end and next of an arm: four bytes each at +0x00,
        // +0x08, +0x10 and +0x18 of the IKController.
        const int midBone[chainBones] = {guestInt(controller + 0x08 + 4 * a), -1, -1, -1};
        const int endBone[chainBones] = {guestInt(controller + 0x10 + 4 * a), -1, -1, -1};
        float midPosition[3 * chainBones]{}, endPosition[3 * chainBones]{};
        readBones(pose, midBone, midPosition);
        readBones(pose, endBone, endPosition);
        float length = 0.0f;
        for (unsigned c = 0; c < 3; ++c) {
            const float d = endPosition[c] - midPosition[c];
            length += d * d;
        }
        out.error[a] = 1000.0f * std::sqrt(length);
    }
}

// One [ardt] line after the [arm] line: f and k as there, hk the published
// tick at the entry of IKFixUp.
void armRagdollDtLine(const ArmFrame& frame) {
    RagdollDtCounters& counters = ragdollDtCounters;
    ++counters.linePrints;
    ++counters.allLinePrints;
    const RagdollDtTrace& dt = frame.ragdoll.dt;
    std::fprintf(stderr,
                 "[ardt] f=%llu k=%llu hk=%llu ticks=%u frame_dt=%.3f tick_dt=%.3f err0=%.3f err1=%.3f\n",
                 static_cast<unsigned long long>(trajectoryFrame),
                 static_cast<unsigned long long>(trajectoryTick),
                 static_cast<unsigned long long>(frame.publishedTick), dt.ticks,
                 static_cast<double>(dt.frameDt) * 1000.0, static_cast<double>(dt.tickDt) * 1000.0,
                  static_cast<double>(dt.error[0]), static_cast<double>(dt.error[1]));
}

// The end of ApplyRagdoll. A call whose feedback got the tick dt counts as
// an end. Then the [ardtc] line prints when the game second changed. The
// first call of a ride prints nothing.
void armRagdollDtCount() {
    RagdollDtCounters& counters = ragdollDtCounters;
    if (ragdollDt.called) {
        ++counters.endRuns;
        ++counters.allEndRuns;
    }
    if (!ragdollDt.active) return;
    const std::uint64_t second = trajectoryTick / 30;
    if (second == counters.second) return;
    const bool first = counters.second == ~std::uint64_t(0);
    counters.second = second;
    if (first) return;
    std::fprintf(stderr,
                 "[ardtc] starts=%llu active_true=%llu feedback_calls=%llu pointer_mismatch=%llu "
                 "called_true=%llu end_runs=%llu line_prints=%llu total starts=%llu active_true=%llu "
                 "feedback_calls=%llu pointer_mismatch=%llu called_true=%llu end_runs=%llu "
                 "line_prints=%llu tid=%llu\n",
                 static_cast<unsigned long long>(counters.starts),
                 static_cast<unsigned long long>(counters.activeTrue),
                 static_cast<unsigned long long>(counters.feedbackCalls),
                 static_cast<unsigned long long>(counters.pointerMismatch),
                 static_cast<unsigned long long>(counters.calledTrue),
                 static_cast<unsigned long long>(counters.endRuns),
                 static_cast<unsigned long long>(counters.linePrints),
                 static_cast<unsigned long long>(counters.allStarts),
                 static_cast<unsigned long long>(counters.allActiveTrue),
                 static_cast<unsigned long long>(counters.allFeedbackCalls),
                 static_cast<unsigned long long>(counters.allPointerMismatch),
                 static_cast<unsigned long long>(counters.allCalledTrue),
                 static_cast<unsigned long long>(counters.allEndRuns),
                 static_cast<unsigned long long>(counters.allLinePrints),
                 static_cast<unsigned long long>(hostThreadId()));
    std::fflush(stderr);
    counters.starts = counters.activeTrue = counters.feedbackCalls = counters.pointerMismatch = 0;
    counters.calledTrue = counters.endRuns = counters.linePrints = 0;
}

// The text of the counters of one [ardtp] set.
void armRagdollDtPlanText(const RagdollDtPlanCounters& set, char* out, std::size_t size) {
    std::snprintf(out, size,
                  "calls=%llu ticks1=%llu ticks2=%llu ticks0=%llu horizon_ms_min=%.1f horizon_ms_mean=%.1f "
                  "horizon_ms_max=%.1f",
                  static_cast<unsigned long long>(set.calls), static_cast<unsigned long long>(set.ticks1),
                  static_cast<unsigned long long>(set.ticks2), static_cast<unsigned long long>(set.ticks0),
                  set.msMin, set.calls ? set.msSum / static_cast<double>(set.calls) : 0.0, set.msMax);
}

// The end of ApplyRagdoll with MS_ARM_RAGDOLL_DT_PLAN=1. The [ardtp] line
// prints when the game second changed. The first call of a ride prints
// nothing.
void armRagdollDtPlanCount() {
    RagdollDtCounters& counters = ragdollDtCounters;
    if (!ragdollDt.active) return;
    const std::uint64_t second = trajectoryTick / 30;
    if (second == counters.planSecond) return;
    const bool planFirst = counters.planSecond == ~std::uint64_t(0);
    counters.planSecond = second;
    if (planFirst) return;
    char text[160], total[160];
    armRagdollDtPlanText(counters.plan, text, sizeof text);
    armRagdollDtPlanText(counters.allPlan, total, sizeof total);
    std::fprintf(stderr, "[ardtp] %s total %s tid=%llu\n", text, total,
                 static_cast<unsigned long long>(hostThreadId()));
    std::fflush(stderr);
    counters.plan = RagdollDtPlanCounters{};
}

// MS_ARM_RAGDOLL_BLEND=0..79 caps the blend weight of the ragdoll feedback
// of the player rider (candidate F of the arm read). Before the body of
// Character::ApplyRagdoll runs, the observer holds the weight, the target
// and the step of the feedback (+0xB4, +0xB8 and +0xBC of the RagDollController
// at +0x350 of the Character) at value / 100. A value below the cap stays.
// 80 to 100 and an empty value keep the game values. The cap does not run
// together with MS_ARM_RAGDOLL_BLEND_ZERO=1: both on throw at start-up. One
// [armblend] line per game second holds the cap, the calls of the player
// rider in the second, the lowest and the highest weight before the cap and
// the calls with a value above the cap.
[[maybe_unused]] int armRagdollBlendCap() {
    static const int value = [] {
        const char* mode = std::getenv("MS_ARM_RAGDOLL_BLEND");
        if (!mode || !*mode) return -1;
        char* end = nullptr;
        const long value = std::strtol(mode, &end, 10);
        if (*mode < '0' || *mode > '9' || end == mode || *end || value < 0 || value > 100)
            throw std::runtime_error("MS_ARM_RAGDOLL_BLEND must be a number from 0 to 100");
        if (value < 80 && armBlendZero())
            throw std::runtime_error("MS_ARM_RAGDOLL_BLEND and MS_ARM_RAGDOLL_BLEND_ZERO do not run together");
        return value < 80 ? static_cast<int>(value) : -1;
    }();
    return value;
}

// The counters of the cap for one game second on this thread.
struct RagdollBlend {
    std::uint64_t second = ~std::uint64_t(0), calls = 0, capped = 0;
    float lowest = 1.0f, highest = 0.0f;
};
thread_local RagdollBlend ragdollBlend;

// The entry of ApplyRagdoll of the player rider: the cap on the three fields.
void armRagdollBlendStart(std::uint32_t self) {
    RagdollBlend& blend = ragdollBlend;
    const auto controller = vm_read32(self + characterRagdoll);
    if (!controller) return;
    const float limit = armRagdollBlendCap() / 100.0f;
    const float weight = guestFloat(controller + 0xB4);
    ++blend.calls;
    blend.lowest = blend.calls == 1 ? weight : std::min(blend.lowest, weight);
    blend.highest = std::max(blend.highest, weight);
    bool capped = false;
    for (const std::uint32_t field : {0xB4u, 0xB8u, 0xBCu}) {
        const float value = guestFloat(controller + field);
        const float held = value > limit ? limit : value;
        std::uint32_t bits = 0;
        std::memcpy(&bits, &held, 4);
        vm_write32(controller + field, bits);
        capped = capped || value > limit;
    }
    blend.capped += capped;
}

// The end of ApplyRagdoll. A new game second prints the line of the second
// before. A second without a call of the player rider prints nothing.
void armRagdollBlendLine() {
    RagdollBlend& blend = ragdollBlend;
    const std::uint64_t second = trajectoryTick / 30;
    if (second == blend.second) return;
    const bool first = blend.second == ~std::uint64_t(0);
    blend.second = second;
    if (first || !blend.calls) return;
    std::fprintf(stderr, "[armblend] cap=%d calls=%llu lowest=%.3f highest=%.3f capped=%llu tid=%llu\n",
                 armRagdollBlendCap(), static_cast<unsigned long long>(blend.calls),
                 static_cast<double>(blend.lowest), static_cast<double>(blend.highest),
                 static_cast<unsigned long long>(blend.capped),
                 static_cast<unsigned long long>(hostThreadId()));
    std::fflush(stderr);
    blend.calls = blend.capped = 0;
    blend.lowest = 1.0f;
    blend.highest = 0.0f;
}

// MS_ARM_RAGDOLL_TICK_DRIVE=1 makes the interval of the ragdoll drive of the
// player rider one Havok tick (candidate D form 1 of the arm read). It needs
// MS_PHYSICS_HZ=30 and MS_FRAME_TICKS=1. RagDollController::DoRagdollFeedback
// 0x2432B0 gives the frame time as dt to its call of
// hkRagdollRigidBodyController::driveToPose (the call at 0x243AD8). The call
// comes after the Havok entry of the frame, so its command acts on the ticks
// of the next line. The command interval and the integration interval are
// equal only in a step from a 1-tick line to a 1-tick line. With the switch
// on:
// 1. The natural call of the player rider gets one tick as dt. The observer
//    of DoRagdollFeedback sets fpr[1] when the entry of the frame had a tick:
//    r3 of the call must be the word at self + 0x350 of the Character. Other
//    characters and a frame without a tick keep the frame time. This is the
//    rule of MS_ARM_RAGDOLL_DT_TICK, with its own state here.
// 2. From the second tick of a Havok entry on, the entry calls driveToPose
//    again with the saved arguments of the last natural call and one tick as
//    dt. The first tick of an entry gets no call: the natural call of the
//    line before acts on it. At one tick per frame no extra call runs.
// driveToPose 0x9A02E4 (unit 004) reads r3 (the driver), f1 and r6 only. r6
// points to the 0x30 bytes of the worldFromRoot transform (the vector loads
// at 0x9A0300, 0x9A0318 and 0x9A0320). It stores r5 to its stack and does not
// read it, it overwrites r4, and it does not read r7 to r10. The bone count
// of the call is the word at r3 + 0x18 (0x9A033C). At the natural call r6 is
// r1 + 0x90 of the frame of DoRagdollFeedback (stdu r1, -0x250), which is
// dead at the next line: the observer copies the 0x30 bytes to a host buffer.
// The extra call writes them in a frame of the copy of the context (the rule
// is at the buffer), not at r1 - 0x40 of the entry: that is the frame of
// driveToPose (stdu r1, -0xC0 at 0x9A02E4), and its store at 0x9A0308 (stw r0,
// 0xA4(r1), r1 - 0x1C) runs before the third vector load at 0x9A0320. Word
// 0x24 of the target was replaced in each extra call of the first build. Risk:
// guest code that runs in the call and writes in that frame changes the
// target of that call. The buffer lives for one lifted call. No allocator.
// The observer accepts a call only when lr is 0x243ADC and r3 is the word at
// controller + 0x18 of the rider: the driver pointer, not the address of the
// field. One [armtdrive] line per game second holds the counters of the
// second (the list is at armRagdollTickDriveLine): `calls` and `extra` count
// the saved natural calls and the extra calls; `saved_missing` and `nonfinite`
// the ticks without one; `other_calls`, `lr_miss`, `bad_bones` and `bad_align`
// the calls that get no save.
// MS_ARM_RAGDOLL_PER_TICK=1 does not run together with this switch: both on
// throw at start-up. An unset value or 0 switches it off. Measured rides: 0.
[[maybe_unused]] bool armRagdollTickDriveOn() {
    static const bool on = [] {
        const char* mode = std::getenv("MS_ARM_RAGDOLL_TICK_DRIVE");
        if (mode && std::strcmp(mode, "0") && std::strcmp(mode, "1"))
            throw std::runtime_error("MS_ARM_RAGDOLL_TICK_DRIVE must be 0 or 1");
        const bool value = mode && std::strcmp(mode, "0") != 0;
        if (value && armRagdollPerTickOn())
            throw std::runtime_error("MS_ARM_RAGDOLL_TICK_DRIVE and MS_ARM_RAGDOLL_PER_TICK do not run together");
        return value;
    }();
    return on;
}

constexpr unsigned ragdollDriveWords = 12;  // 0x30 bytes: three vectors

struct RagdollTickDrive {
    // The last natural call: the driver, the other arguments, the transform,
    // and the tick counter after the entry of its line.
    std::uint32_t controller = 0, driver = 0, r4 = 0, r5 = 0, r7 = 0, toc = 0, bones = 0;
    std::uint32_t world[ragdollDriveWords] = {};
    std::uint64_t tick = 0;
    bool saved = false, called = false;
    bool finite = false;  // the saved transform has no NaN or inf word
    // The entry of HavokUpdate: its ticks so far and the time of its last tick.
    unsigned entryTicks = 0;
    std::uint64_t ticks = 0;
    float tickSeconds = 0.0f, frameDt = 0.0f;
    bool frameExtra = false;  // the entry got an extra call
    // The counters of the game second.
    std::uint64_t calls = 0, extra = 0, framesExtra = 0, ticksInExtra = 0, pointerMismatch = 0,
                  savedMissing = 0, nonfinite = 0, otherCalls = 0, lrMiss = 0, badBones = 0, badAlign = 0,
                  second = ~std::uint64_t(0);
};
thread_local RagdollTickDrive ragdollTickDrive;

// The entry of HavokUpdate starts.
void armRagdollTickDriveEntry() {
    ragdollTickDrive.entryTicks = 0;
    ragdollTickDrive.ticks = 0;
}

// After a tick of the entry. `seconds`: the time of the tick. `last`: the
// tick is the last of the entry.
void armRagdollTickDriveTick(ppu_context* context, float seconds, bool last) {
    RagdollTickDrive& drive = ragdollTickDrive;
    drive.tickSeconds = seconds;
    ++drive.ticks;
    const unsigned count = ++drive.entryTicks;  // 1 for the first tick of the entry
    if (count == 1) return;  // the first tick keeps the command of the line before
    if (!drive.saved || trajectoryTick != drive.tick + count) {
        ++drive.savedMissing;
    } else if (!drive.finite) {
        ++drive.nonfinite;  // a NaN or inf word in the saved transform
    } else {
        // The entry keeps its registers: the call runs on a copy of its context.
        // The copy gets a frame below the stack pointer of the entry. The frame
        // of the callee and the stores of the lifted stubs stay below the frame
        // and in its linkage area (frame to frame + 0x50). The transform is the
        // top of the frame. The first build wrote it at r1 - 0x40 of the entry,
        // which is the frame of driveToPose (r1 - 0xC0 to r1): the store at
        // 0x9A0308 (stw r0, 0xA4(r1), r1 - 0x1C) replaced word 0x24 before the
        // third vector load at 0x9A0320.
        ppu_context call = *context;
        const auto entrySp = context->gpr[1];
        const auto frame = (entrySp - 0x90) & ~std::uint64_t(0xF);
        vm_write64(frame, entrySp);  // back chain
        const auto buffer = static_cast<std::uint32_t>(frame + 0x60);  // 0x30 bytes
        for (unsigned i = 0; i != ragdollDriveWords; ++i) vm_write32(buffer + 4 * i, drive.world[i]);
        call.gpr[1] = frame;
        call.gpr[2] = drive.toc;
        call.gpr[3] = drive.driver;
        call.gpr[4] = drive.r4;
        call.gpr[5] = drive.r5;
        call.gpr[6] = buffer;
        call.gpr[7] = drive.r7;
        call.fpr[1] = seconds;  // one tick
        call.lr = 0;  // Not the call of DoRagdollFeedback: the observer does not save this call.
        game_original_drive_to_pose(&call);
        ++drive.extra;
        if (count == 2) drive.frameExtra = true;
    }
    if (!last) return;
    if (!drive.frameExtra) return;
    ++drive.framesExtra;
    drive.ticksInExtra += drive.entryTicks;
    drive.frameExtra = false;
}

// The end of the entry of HavokUpdate. A new game second prints the line of
// the second before. One write: the lines of two threads do not interleave.
// The counters of the second: `calls`: saved natural calls; `extra`: extra
// calls; `frames_extra`: entries with an extra call; `ticks_in_extra`: the
// ticks of those entries; `bones`: the bone count of the last saved call;
// `pointer_mismatch`: natural calls of the rider with another driver in r3;
// `saved_missing`: ticks from the second on without a saved call of the line
// before; `nonfinite`: such ticks without an extra call because the saved
// transform has a NaN or inf word; `other_calls`: calls of DoRagdollFeedback
// of a character that is not the rider; `lr_miss`: calls of driveToPose from
// another site than 0x243AD8; `bad_bones`, `bad_align`: calls of the rider
// that the observer does not save (bone count 0 or above 4096, r6 not 16
// byte aligned).
void armRagdollTickDriveLine() {
    RagdollTickDrive& drive = ragdollTickDrive;
    const std::uint64_t second = trajectoryTick / 30;
    if (second == drive.second) return;
    const bool report = drive.second != ~std::uint64_t(0);
    drive.second = second;
    if (!report) return;
    char line[512];  // the longest line is 415 bytes: 13 counters of 20 digits
    const int written = std::snprintf(line, sizeof(line),
                                      "[armtdrive] calls=%llu extra=%llu frames_extra=%llu ticks_in_extra=%llu "
                                      "bones=%llu pointer_mismatch=%llu saved_missing=%llu nonfinite=%llu "
                                      "other_calls=%llu lr_miss=%llu bad_bones=%llu bad_align=%llu tid=%llu\n",
                                      static_cast<unsigned long long>(drive.calls), static_cast<unsigned long long>(drive.extra),
                                      static_cast<unsigned long long>(drive.framesExtra),
                                      static_cast<unsigned long long>(drive.ticksInExtra),
                                      static_cast<unsigned long long>(drive.bones),
                                      static_cast<unsigned long long>(drive.pointerMismatch),
                                      static_cast<unsigned long long>(drive.savedMissing),
                                      static_cast<unsigned long long>(drive.nonfinite),
                                      static_cast<unsigned long long>(drive.otherCalls),
                                      static_cast<unsigned long long>(drive.lrMiss),
                                      static_cast<unsigned long long>(drive.badBones),
                                      static_cast<unsigned long long>(drive.badAlign),
                                      static_cast<unsigned long long>(hostThreadId()));
    std::fwrite(line, 1, static_cast<std::size_t>(written > 0 ? written : 0), stderr);
    drive.calls = drive.extra = drive.framesExtra = drive.ticksInExtra = 0;
    drive.pointerMismatch = drive.savedMissing = drive.nonfinite = 0;
    drive.otherCalls = drive.lrMiss = drive.badBones = drive.badAlign = 0;
}

// The entry of ApplyRagdoll. The rider of the vehicle of the player is the
// character of the switch.
void armRagdollTickDriveStart(ppu_context* context) {
    RagdollTickDrive& drive = ragdollTickDrive;
    drive.called = false;
    const auto self = static_cast<std::uint32_t>(context->gpr[3]);
    const std::uint32_t player = playerEid(context);
    drive.controller = player && self && vm_read32(self + characterVehicle) == player
                           ? vm_read32(self + characterRagdoll) : 0;
}

// The entry of DoRagdollFeedback: r3 is the controller of the character, the
// word that the lifted ApplyRagdoll loads from the field of the Character.
// The natural call gets one tick as dt when the entry of the frame had a tick.
void armRagdollTickDriveFeedback(ppu_context* context) {
    RagdollTickDrive& drive = ragdollTickDrive;
    drive.called = false;
    if (!drive.controller || context->gpr[3] != drive.controller) return;
    drive.called = true;
    drive.frameDt = static_cast<float>(context->fpr[1]);
    if (drive.ticks) context->fpr[1] = drive.tickSeconds;
}

// The entry of driveToPose. The call of DoRagdollFeedback of the rider
// (lr 0x243ADC) saves its arguments. r3 must be the driver of the
// controller: the word at controller + 0x18, not the address of the field.
void armRagdollTickDriveSave(ppu_context* context) {
    RagdollTickDrive& drive = ragdollTickDrive;
    if (context->lr != 0x00243ADC) {
        ++drive.lrMiss;
        return;
    }
    if (!drive.called) {
        ++drive.otherCalls;  // the feedback of a character that is not the rider
        return;
    }
    const auto driver = static_cast<std::uint32_t>(context->gpr[3]);
    if (driver != vm_read32(drive.controller + 0x18)) {
        ++drive.pointerMismatch;
        return;
    }
    const std::uint32_t bones = vm_read32(driver + 0x18);
    const auto world = static_cast<std::uint32_t>(context->gpr[6]);
    if (!bones || bones > 4096) {
        ++drive.badBones;
        return;
    }
    if (world & 0xF) {
        ++drive.badAlign;
        return;
    }
    for (unsigned i = 0; i != ragdollDriveWords; ++i) drive.world[i] = vm_read32(world + 4 * i);
    // A NaN or inf word has the eight exponent bits set: no extra call then.
    bool finite = true;
    for (unsigned i = 0; i != ragdollDriveWords; ++i)
        finite = finite && (drive.world[i] & 0x7F800000u) != 0x7F800000u;
    drive.finite = finite;
    drive.driver = driver;
    drive.r4 = static_cast<std::uint32_t>(context->gpr[4]);
    drive.r5 = static_cast<std::uint32_t>(context->gpr[5]);
    drive.r7 = static_cast<std::uint32_t>(context->gpr[7]);
    drive.toc = static_cast<std::uint32_t>(context->gpr[2]);
    drive.bones = bones;
    drive.tick = trajectoryTick;
    drive.saved = true;
    ++drive.calls;
}

} // namespace

namespace {

// The diagnostic switches of the ragdoll base of the player rider (chain L
// of issue 333). An unset value or 0 is off, 1 is on, another value throws at
// the first read. Each switch acts at tick 1 and more of a frame, for the
// rider of the player only, and needs MS_CHARACTER_PER_TICK=1.
// MS_RAG_BASE_FIRST_TICK: DoRagdollFeedback gets the two base matrices (r6
// and r7) of the first tick of the frame, from a scratch frame on the guest
// stack. MS_RAG_NEXT_NOW: r7 keeps the matrix of the tick with the
// translation row of r6: the prediction X * dt is off. With both on
// MS_RAG_NEXT_NOW runs last. MS_RAG_ANIM_HOLD: AnimatedObject::Update runs
// with dt 0. Each prints one [ragdiag] line per session when it first acts.
constexpr unsigned ragdollBaseFirstTick = 0, ragdollNextNow = 1, ragdollAnimHold = 2, ragdollDiagnosticCount = 3;
const char* const ragdollDiagnosticNames[] = {"MS_RAG_BASE_FIRST_TICK", "MS_RAG_NEXT_NOW", "MS_RAG_ANIM_HOLD"};
static_assert(sizeof(ragdollDiagnosticNames) / sizeof(ragdollDiagnosticNames[0]) == ragdollDiagnosticCount,
              "one name per ragdoll diagnostic");
const char* const ragdollDiagnosticRejected[] = {
    "MS_RAG_BASE_FIRST_TICK must be 0 or 1", "MS_RAG_NEXT_NOW must be 0 or 1", "MS_RAG_ANIM_HOLD must be 0 or 1"};

struct RagdollSwitches {
    bool on[ragdollDiagnosticCount] = {};
    bool any = false;
};

RagdollSwitches& ragdollSwitches() {
    static thread_local RagdollSwitches value = [] {
        RagdollSwitches parsed;
        for (unsigned d = 0; d != ragdollDiagnosticCount; ++d) {
            const char* mode = std::getenv(ragdollDiagnosticNames[d]);
            if (mode && std::strcmp(mode, "0") && std::strcmp(mode, "1"))
                throw std::runtime_error(ragdollDiagnosticRejected[d]);
            parsed.on[d] = mode && std::strcmp(mode, "0") != 0;
            parsed.any = parsed.any || parsed.on[d];
        }
        if (parsed.any && !character_tick::on())
            throw std::runtime_error(
                "MS_RAG_BASE_FIRST_TICK, MS_RAG_NEXT_NOW and MS_RAG_ANIM_HOLD need MS_CHARACTER_PER_TICK=1");
        return parsed;
    }();
    return value;
}

// One line per session for the diagnostic that acts.
void ragdollAnnounce(unsigned diagnostic) {
    static std::atomic<bool> announced[ragdollDiagnosticCount] = {};
    if (announced[diagnostic].exchange(true, std::memory_order_relaxed)) return;
    std::fprintf(stderr, "[ragdiag] %s=1\n", ragdollDiagnosticNames[diagnostic]);
    std::fflush(stderr);
}

// The registers that a diagnostic call of DoRagdollFeedback changes: the
// caller restores them after the body.
struct RagdollSaved {
    std::uint64_t r1 = 0, r6 = 0, r7 = 0;
    bool redirected = false;
};

// The scratch frame of a diagnostic call on the guest stack, below r1 of the
// call: the back chain at +0x00, the linkage area of the callee free below
// +0x60, the two base matrices at +0x60 and +0xA0.
constexpr std::uint64_t ragdollScratchBytes = 0xE0, ragdollScratchNow = 0x60, ragdollScratchNext = 0xA0;
constexpr unsigned matrixWords = matrixBytes / 4, matrixRowWord = matrixRow / 4;
// hkPose::getPoseModelSpace 0x9BF690 returns an array of hkTransform: the
// translation is at +0x10 of the 48 bytes of a bone. The call of
// DoRagdollFeedback returns to 0x002434E0.
// hkRagdollInstance::getPoseModelSpace 0x9A1F40 fills an array of
// hkQsTransform: the translation is at +0x00. The call returns to 0x00243778
// with the hkRagdollInstance of the rider in r3. The call of
// AnimatedObject::Update in Character::Update returns to 0x00238978.
constexpr std::uint32_t modelTranslation = 0x10, feedbackPoseReturn = 0x002434E0,
                     feedbackRagdollPoseReturn = 0x00243778, characterUpdateReturn = 0x00238978;

// MS_RAG_BASE_FIRST_TICK: the two base matrices of the first tick.
struct RagdollBase {
    std::uint32_t now[matrixWords] = {}, next[matrixWords] = {};
    bool saved = false;
};
thread_local RagdollBase ragdollBase;

void readMatrix(std::uint64_t address, std::uint32_t* words) {
    for (unsigned w = 0; w != matrixWords; ++w) words[w] = vm_read32(address + 4 * w);
}

void writeMatrix(std::uint64_t address, const std::uint32_t* words) {
    for (unsigned w = 0; w != matrixWords; ++w) vm_write32(address + 4 * w, words[w]);
}

// The Character of r3 is the rider of the vehicle of the player.
bool playerRider(ppu_context* context) {
    const auto self = static_cast<std::uint32_t>(context->gpr[3]);
    const std::uint32_t player = playerEid(context);
    return player && self && vm_read32(self + characterVehicle) == player;
}

// The entry of DoRagdollFeedback for the rider of the player. Trace level 2
// keeps the ragdoll base of the call for the rg record: the translation rows
// of the two base matrices r6 (the world matrix of the Character) and r7
// (the same with Tn + X * dt, built by Character::ApplyRagdoll at 0x238248)
// and X = (Tx - Tn) / dt. The two base switches replace r6 and r7 at tick 1
// and more. Returns true when the caller runs ragdollFeedbackExit.
bool ragdollFeedbackEntry(ppu_context* context, RagdollSaved& saved, float dt) {
    RagdollFrame& frame = ragdollFrame;
    const auto controller = static_cast<std::uint32_t>(context->gpr[3]);
    if (!frame.active || controller != vm_read32(frame.self + characterRagdoll)) return false;
    const unsigned level = armTraceLevel();
    const RagdollSwitches& switches = ragdollSwitches();
    if (level != 2 && !switches.on[ragdollBaseFirstTick] && !switches.on[ragdollNextNow]) return false;
    // r1, r6 and r7 of the entry come back after the body.
    saved.r1 = context->gpr[1];
    saved.r6 = context->gpr[6];
    saved.r7 = context->gpr[7];
    const unsigned index = character_tick::index();
    if (level == 2) {
        readPosition(static_cast<std::uint32_t>(context->gpr[6]) + matrixRow, frame.now);
        readPosition(static_cast<std::uint32_t>(context->gpr[7]) + matrixRow, frame.next);
        for (unsigned c = 0; c < 3; ++c)
            frame.velocity[c] = dt > 0.0f ? (frame.next[c] - frame.now[c]) / dt : std::nanf("");
        frame.base = true;
    }
    frame.inside = true;
    std::uint32_t now[matrixWords] = {}, next[matrixWords] = {};
    bool scratch = false;
    if (switches.on[ragdollBaseFirstTick]) {
        ragdollAnnounce(ragdollBaseFirstTick);
        if (index) {
            if (ragdollBase.saved) {
                std::memcpy(now, ragdollBase.now, sizeof(now));
                std::memcpy(next, ragdollBase.next, sizeof(next));
                scratch = true;
            }
        } else {
            readMatrix(context->gpr[6], ragdollBase.now);
            readMatrix(context->gpr[7], ragdollBase.next);
            ragdollBase.saved = true;
        }
    }
    if (switches.on[ragdollNextNow]) {
        ragdollAnnounce(ragdollNextNow);
        if (index) {
            readMatrix(context->gpr[6], now);
            readMatrix(context->gpr[7], next);
            for (unsigned w = 0; w != 4; ++w) next[matrixRowWord + w] = now[matrixRowWord + w];
            scratch = true;
        }
    }
    if (scratch) {
        // r1 of the call is 16 byte aligned: the frame and its matrices are too.
        saved.redirected = true;
        const std::uint64_t address = saved.r1 - ragdollScratchBytes;
        vm_write64(address, saved.r1);
        writeMatrix(address + ragdollScratchNow, now);
        writeMatrix(address + ragdollScratchNext, next);
        context->gpr[1] = address;
        context->gpr[6] = address + ragdollScratchNow;
        context->gpr[7] = address + ragdollScratchNext;
    }
    return true;
}

// The exit of the call of DoRagdollFeedback: r1, r6 and r7 are those of the
// entry.
void ragdollFeedbackExit(ppu_context* context, const RagdollSaved& saved) {
    ragdollFrame.inside = false;
    context->gpr[6] = saved.r6;
    context->gpr[7] = saved.r7;
    if (saved.redirected) context->gpr[1] = saved.r1;
}

} // namespace

// RagDollController::DoRagdollFeedback 0x2432B0.
// MS_ARM_RAGDOLL_DT_TICK=1 sets dt to one tick for the player rider.
// MS_ARM_RAGDOLL_DT_PLAN=1 sets dt to the time of the ticks of the plan of
// the frame. The two switches do not run together. MS_ARM_TRACE=2 keeps the
// ragdoll base of the call of the player rider; MS_RAG_BASE_FIRST_TICK and
// MS_RAG_NEXT_NOW change the base matrices of the call at tick 1 and more.
void motorstorm_observe_ragdoll_feedback(ppu_context* context) {
    // The dt of the call built r7 in ApplyRagdoll: read it before the three
    // switches below change it.
    const float dt = static_cast<float>(context->fpr[1]);
    if (armRagdollDtPlanOn()) armRagdollDtPlanFeedback(context);
    if (armRagdollDtTickOn()) armRagdollDtFeedback(context);
    if (armRagdollTickDriveOn()) armRagdollTickDriveFeedback(context);
    RagdollSaved saved;
    const bool rider = ragdollFeedbackEntry(context, saved, dt);
    game_original_ragdoll_feedback(context);
    if (rider) ragdollFeedbackExit(context, saved);
}

// hkPose::getPoseModelSpace 0x9BF690. MS_ARM_TRACE=2: the call of
// DoRagdollFeedback of the player rider (lr 0x002434E0, r3 the pose of the
// rider) keeps the animation side A of the rg record after the body: the
// mid bone of each arm in the model-space array of the pose (+0x10).
void motorstorm_observe_pose_model_space(ppu_context* context) {
    const auto pose = static_cast<std::uint32_t>(context->gpr[3]);
    const bool capture = context->lr == feedbackPoseReturn && armTraceLevel() == 2 && ragdollFrame.inside &&
                         pose == vm_read32(ragdollFrame.self + characterPose);
    game_original_pose_model_space(context);
    if (capture) readArmBones(vm_read32(pose + 0x10), modelTranslation, ragdollFrame.animation);
}

// hkRagdollInstance::getPoseModelSpace 0x9A1F40. MS_ARM_TRACE=2: the call
// of DoRagdollFeedback of the player rider (lr 0x00243778, r3 the instance
// of the rider) keeps the ragdoll side Rm of the rg record after the body:
// the mid bone of each arm in the output array r4.
void motorstorm_observe_ragdoll_pose_model_space(ppu_context* context) {
    const auto instance = static_cast<std::uint32_t>(context->gpr[3]);
    const auto output = static_cast<std::uint32_t>(context->gpr[4]);
    const bool capture = context->lr == feedbackRagdollPoseReturn && armTraceLevel() == 2 && ragdollFrame.inside &&
                         instance && instance == ragdollInstance(ragdollFrame.self);
    game_original_ragdoll_pose_model_space(context);
    if (capture) readArmBones(output, 0, ragdollFrame.ragdollPose);
}

// AnimatedObject::Update 0x5A6890. MS_RAG_ANIM_HOLD=1: the call of
// Character::Update 0x238814 (lr 0x00238978) of the player rider runs with
// dt 0 at tick 1 and more of a frame. f1 comes back after the body.
void motorstorm_observe_animated_update(ppu_context* context) {
    const RagdollSwitches& switches = ragdollSwitches();
    bool hold = false;
    if (switches.on[ragdollAnimHold] && context->lr == characterUpdateReturn && playerRider(context)) {
        ragdollAnnounce(ragdollAnimHold);
        hold = character_tick::index() >= 1;
    }
    const double dt = context->fpr[1];
    if (hold) context->fpr[1] = 0.0;
    game_original_animated_update(context);
    if (hold) context->fpr[1] = dt;
}

// hkRagdollRigidBodyController::driveToPose 0x9A02E4.
// MS_ARM_RAGDOLL_TICK_DRIVE=1 saves the call of DoRagdollFeedback.
void motorstorm_observe_drive_to_pose(ppu_context* context) {
    if (armRagdollTickDriveOn()) armRagdollTickDriveSave(context);
    game_original_drive_to_pose(context);
}

void motorstorm_observe_apply_ragdoll(ppu_context* context) {
    if (armRagdollDtTickOn()) armRagdollDtStart(context);
    if (armRagdollDtPlanOn()) armRagdollDtStart(context);
    if (armRagdollTickDriveOn()) armRagdollTickDriveStart(context);
    if (armRagdollPerTickOn() && !armRagdollPerTickNatural(context)) return;
    RagdollFrame* frame = nullptr;
    if (armTrace() || ragdollSwitches().any) {
        const auto self = static_cast<std::uint32_t>(context->gpr[3]);
        const std::uint32_t player = playerEid(context);
        if (player && self && vm_read32(self + characterVehicle) == player) {
            frame = &ragdollFrame;
            ragdollFrame = RagdollFrame{};
            ragdollFrame.active = true;
            ragdollFrame.self = self;
            ragdollFrame.frame = trajectoryFrame;
            ragdollFrame.tick = trajectoryTick;
            const auto ragdoll = vm_read32(self + characterRagdoll);
            if (ragdoll) {
                ragdollFrame.activeFlag = vm_read8(ragdoll + 0x8D);
                ragdollFrame.feedback = vm_read8(ragdoll + 0x8C);
                ragdollFrame.countdown = guestInt(ragdoll + 0x84);
                ragdollFrame.blend = guestFloat(ragdoll + 0xB4);
                ragdollFrame.blendTarget = guestFloat(ragdoll + 0xB8);
                ragdollFrame.blendStep = guestFloat(ragdoll + 0xBC);
                if (armBlendZero())
                    for (const std::uint64_t field : {0xB4ull, 0xB8ull, 0xBCull})
                        vm_write32(std::uint64_t(ragdoll) + field, 0);
            }
            const auto states = vm_read32(self + characterStates);
            const auto current = states ? vm_read32(states + 4) : 0;
            ragdollFrame.type = current ? guestInt(current) : -1;
            readMidBones(self, ragdollFrame.before);
            matchBodies(self, ragdollFrame);
            sampleBodies(self, ragdollFrame, ragdollFrame.bodyBefore);
        }
    }
    if (armRagdollBlendCap() >= 0) {
        const auto self = static_cast<std::uint32_t>(context->gpr[3]);
        const std::uint32_t player = playerEid(context);
        if (player && self && vm_read32(self + characterVehicle) == player) armRagdollBlendStart(self);
    }
    armRagdollLimitStart(context);
    game_original_apply_ragdoll(context);
    armRagdollLimitEnd();
    if (armRagdollBlendCap() >= 0) armRagdollBlendLine();
    if (armRagdollDtTickOn()) armRagdollDtCount();
    if (armRagdollDtPlanOn()) armRagdollDtPlanCount();
    if (!frame) return;
    const auto ragdoll = vm_read32(frame->self + characterRagdoll);
    frame->blendAfter = ragdoll ? guestFloat(ragdoll + 0xB4) : 0.0f;
    readMidBones(frame->self, frame->after);
    sampleBodies(frame->self, *frame, frame->bodyAfter);
    if (ragdollDt.called) {
        if (frame) armRagdollDtEnd(frame->dt);
        ragdollDt.called = false;
    }
}

// hkSkeletonUtils::transformLocalPoseToWorldPose 0x9C140C. The call of
// RagDollController::DoRagdollFeedback at 0x2438EC gives the blended local
// pose of the player rider in r6. The limit changes that array before the body.
void motorstorm_observe_transform_local_to_world(ppu_context* context) {
    if (context->lr == 0x002438ECu) armRagdollLimitPose(context);
    game_original_transform_local_to_world(context);
}

// Character::IKFixUp 0x236920. The line prints for the rider of the vehicle
// of the player when a call of DoArmIK ran.
void motorstorm_observe_ik_fixup(ppu_context* context) {
    if (physics_clock::fidelityLogOn()) fidelityRider(context);
    if (!armTrace()) {
        game_original_ik_fixup(context);
        return;
    }
    const ArmFrame outer = armFrame;
    armFrame = ArmFrame{};
    const auto self = static_cast<std::uint32_t>(context->gpr[3]);
    const std::uint32_t player = playerEid(context);
    armFrame.player = player;
    armFrame.self = self;
    armFrame.active = player && self && vm_read32(self + characterVehicle) == player;
    if (armFrame.active) {
        for (unsigned i = 0; i < nodes; ++i) armFrame.node[i] = guestInt(self + characterNode + 4 * i);
        for (unsigned i = 0; i < 5; ++i) readPosition(self + characterMatrix[i] + matrixRow, armFrame.matrix[i]);
        armFrame.nativeBefore = motorstorm::jobs::native_finished.load(relaxed);
        armFrame.nativeThreadBefore = motorstorm::jobs::native_thread.load(relaxed);
        armFrame.liftedBefore = motorstorm::jobs::lifted_finished.load(relaxed);
        armFrame.liftedThreadBefore = motorstorm::jobs::lifted_thread.load(relaxed);
        armFrame.publishedFrame = publishedFrame.load(relaxed);
        armFrame.publishedTick = publishedTick.load(relaxed);
        armFrame.entry = entryFact;
        if (ragdollFrame.active && ragdollFrame.self == self && ragdollFrame.frame == trajectoryFrame &&
            ragdollFrame.tick == trajectoryTick)
            armFrame.ragdoll = ragdollFrame;
    }
    game_original_ik_fixup(context);
    if (armFrame.active && (armFrame.call[0].ran || armFrame.call[1].ran)) armTraceLine(armFrame);
    if (armFrame.active && armFrame.ragdoll.dt.called) armRagdollDtLine(armFrame);
    armFrame = outer;
}
