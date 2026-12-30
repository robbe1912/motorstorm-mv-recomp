// Code of the game that assumes the 1/30 s frame of the console, at one physics
// step per frame of any length: the rider, the steering and the weight shift of
// a bike. Guest addresses are those of the debug ELF with TOC 0xE8A6C0.
#include "ppu_recomp.h"
#include "chosen_step.h"
#include "step_smooth.h"
#include <algorithm>
#include <atomic>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>

void game_original_rider_apply_ragdoll(ppu_context*);
void game_original_rider_fall(ppu_context*);
void game_original_bike_steering(ppu_context*);
void game_original_weight_shift(ppu_context*);
void game_original_vehicle_phase3(ppu_context*);
void game_original_vehicle_phase7(ppu_context*);
void game_original_ai_race_update(ppu_context*);
void game_original_ai_race_pre_update(ppu_context*);
void game_original_time_seconds(ppu_context*);

namespace {
// MS_RIDER_NEXT_STEP=1: Character::ApplyRagdoll 0x237FC4 takes the step of the
// next Havok entry in place of the step of this frame. The function predicts
// the seat (T + velocity of the vehicle x dt) and gives the bodies of the rider
// the velocity that reaches it in dt. The next Havok step applies that velocity
// for its own time, so dt has to be that time.
bool nextStep() {
    static const bool value = step_smooth::readCorrection("MS_RIDER_NEXT_STEP");
    return value;
}

// MS_RIDER_FALL_TIME=1: the fall test compares the mean velocities of the chest
// in two periods of 1/30 s, as the console does with its frames. In slow motion
// a frame of the console holds less time of the race, and so do the two periods.
// RagDollController::ShouldRagdollDie 0x240584 lets the rider fall when
// |velocity - velocity at the call before| x 30 is above a limit: the change
// per second at the 30 frames per second of the console. The 30 is a constant
// (900 under the root, 0x24060C); the function does not read its dt.
bool fallTime() {
    static const bool value = step_smooth::readCorrection("MS_RIDER_FALL_TIME");
    return value;
}

// MS_BIKE_FILTER_TIME=1: two filters of a bike keep their speed. Each runs once
// per half step of the vehicles and takes a fixed part of its new value, with no
// time in it. At 30 frames per second a half step is 1/60 s.
//
// - Steering::setBikeSteering 0x653AA8: steer = 0.9 x steer + 0.1 x wanted
//   (0x653C44, 0x653C5C and 0x653CDC). The time constant is 158 ms on the
//   console and 27 ms at 175 frames per second: the front wheel follows the
//   stick six times faster.
// - Weightshift::CalculateNewCMPos 0x656C00: pull = 0.8 x pull + 0.2 x force
//   (0x656C30). 75 ms on the console, 13 ms at 175 frames per second.
//
// They change the forces on a bike, so MS_SHORT_STEPS=1 does not turn them on.
bool filterTime() {
    static const bool value = step_smooth::readSwitch("MS_BIKE_FILTER_TIME");
    return value;
}

// MS_VEHICLE_GRAVITY_TIME=1: the wheels see the vertical speed of the console.
// The vehicle code runs before the Havok step, and Havok adds the gravity of the
// whole step at its end. So inside a step of the time dt a vehicle at rest seems
// to move up, at g x dt / 2 on average, and the dampers of the tyres and of the
// suspension pull it down. At 30 frames per second that is 0.16 m/s, and the
// game places its vehicles with that pull. At 175 frames per second the pull is
// almost gone, and a parked bike stands 4.6 cm higher. The vehicle code gets the
// missing speed on top, and the velocity that it gives back loses it again. The
// slow motion of a crash keeps the value, so the vehicles keep their height.
// It changes the forces on the vehicle, so MS_SHORT_STEPS=1 does not turn it on.
bool gravityTime() {
    static const bool value = step_smooth::readSwitch("MS_VEHICLE_GRAVITY_TIME");
    return value;
}

// MS_AI_TICK=1: the AI drivers think once per frame of the console.
// AIRACEMANAGER::PreUpdate 0x157C8C and Update 0x15CDDC run once per frame, and
// much of their code has no time in it: the damping of the steering
// (FuzzyDriver_GetAction 0x72A20) uses the change of the error since the last
// frame, the avoidance adds its force to the distance to the line in each frame
// (DRIVER::GetAvoidanceForces 0x8265C), and the way back to the line is 0.994
// per frame. At 175 frames per second the drivers steer with a sixth of the
// damping and dodge six times faster. With the switch the two functions run
// once per 1/30 s of the race. Between two runs each vehicle keeps its inputs
// (VehicleComponent +0x40C), and Time::GetSeconds 0x67173C gives the AI the time
// since its last run.
bool aiTick() {
    static const bool value = step_smooth::readCorrection("MS_AI_TICK");
    return value;
}

// MS_RIDER_FALL_LOG=1: one [fall] line per fall, and one per second with the
// largest change of the second.
bool fallLog() {
    static const bool value = step_smooth::readSwitch("MS_RIDER_FALL_LOG");
    return value;
}

constexpr double consoleFrame = 1.0 / 30.0;
constexpr std::uint32_t steerOffset = 0x14;     // Steering: the filtered steer
constexpr std::uint32_t pullOffset = 0x30;      // Weightshift: the filtered force
constexpr std::uint32_t forceOffset = 0x120;    // ChassisState: the mean force
constexpr std::uint32_t activeOffset = 0x8D;    // RagDollController: the test runs
constexpr std::uint32_t beforeOffset = 0x70;    // the velocity of the call before
constexpr std::uint32_t bodiesOffset = 0x14;    // hkRagdollInstance, bodies at +8
constexpr std::uint32_t velocityOffset = 0x180; // hkRigidBody: motion +0xA0, velocity +0xE0
constexpr std::uint32_t placeOffset = 0xE0;     // hkRigidBody: transform +0xB0, translation +0x30

struct Vector {
    float x = 0, y = 0, z = 0;
};

float readFloat(std::uint32_t address) {
    const std::uint32_t bits = vm_read32(address);
    float value = 0;
    std::memcpy(&value, &bits, sizeof(value));
    return value;
}

void writeFloat(std::uint32_t address, float value) {
    std::uint32_t bits = 0;
    std::memcpy(&bits, &value, sizeof(bits));
    vm_write32(address, bits);
}

Vector readVector(std::uint32_t address) {
    return {readFloat(address), readFloat(address + 4), readFloat(address + 8)};
}

float distance(const Vector& a, const Vector& b) {
    return std::sqrt((a.x - b.x) * (a.x - b.x) + (a.y - b.y) * (a.y - b.y) + (a.z - b.z) * (a.z - b.z));
}

bool same(const Vector& a, const Vector& b) { return !std::memcmp(&a, &b, sizeof(a)); }

// The way of the chest of one rider over the last two frames of the console. The
// velocity that the game reads is a command: the distance to the seat divided by
// the step. At a step of 5 ms a distance of 5 cm gives 10 m/s, at 33 ms 1.5 m/s,
// and the joints of the body do not let it move that far. The way is what the
// chest did.
struct Rider {
    static constexpr unsigned size = 256;
    std::uint32_t self = 0;
    unsigned count = 0, first = 0;
    double time[size] = {}, way[size][3] = {};
    double step = 0; // the step of the call before
    Vector start, last;

    unsigned at(unsigned i) const { return (first + i) % size; }

    void begin(const Vector& velocity, const Vector& place) {
        count = 1;
        first = 0;
        time[0] = 0;
        way[0][0] = place.x;
        way[0][1] = place.y;
        way[0][2] = place.z;
        start = velocity;
    }

    // The game put the rider at another place: no body moves at 300 m/s.
    bool jumped(const Vector& place) const {
        const double* from = way[at(count - 1)];
        return std::hypot(place.x - from[0], place.y - from[1], place.z - from[2]) > 1.0 + 300.0 * step;
    }

    void add(double seconds, const Vector& place) {
        if (count == size) {
            first = at(1);
            --count;
        }
        const unsigned from = at(count - 1), to = at(count);
        time[to] = time[from] + seconds;
        way[to][0] = place.x;
        way[to][1] = place.y;
        way[to][2] = place.z;
        ++count;
        // One sample at or before the start of the window stays.
        while (count > 2 && time[at(1)] <= time[to] - 2 * consoleFrame) {
            first = at(1);
            --count;
        }
    }

    // The way along one axis at `when`. The start velocity holds before the
    // first sample.
    double wayAt(double when, unsigned axis) const {
        const float startAxis[] = {start.x, start.y, start.z};
        if (when <= time[at(0)]) return way[at(0)][axis] + (when - time[at(0)]) * startAxis[axis];
        for (unsigned i = 1; i < count; ++i) {
            const double a = time[at(i - 1)], b = time[at(i)];
            if (when > b) continue;
            const double part = b > a ? (when - a) / (b - a) : 1.0;
            return way[at(i - 1)][axis] + part * (way[at(i)][axis] - way[at(i - 1)][axis]);
        }
        return way[at(count - 1)][axis];
    }

    // The mean velocity of the last `window` seconds minus that of the same time before.
    float change(double window, unsigned axis) const {
        const double now = time[at(count - 1)];
        const double middle = wayAt(now - window, axis);
        return static_cast<float>((wayAt(now, axis) - 2 * middle + wayAt(now - 2 * window, axis)) / window);
    }
};

// The step of T1 (GlobalVars + 0x50 + 0x10), in microseconds, through the TOC slot of g_pGlobalVars.
constexpr std::uint32_t globalVarsSlot = 0xE829CC, mainStepOffset = 0x60, resetPressOffset = 0x1EC;
// The time mode of T1 (Timer + 0x18) and its time rate: below 1 in the slow motion of a crash.
constexpr std::uint32_t mainModeOffset = 0x68, rateOffset = 0x14;

// The time of the race in one frame of the console.
double consoleFrameNow() {
    const std::uint32_t globals = vm_read32(globalVarsSlot) ? vm_read32(vm_read32(globalVarsSlot)) : 0;
    const std::uint32_t mode = globals ? vm_read32(globals + mainModeOffset) : 0;
    const double rate = mode ? readFloat(mode + rateOffset) : 1.0;
    return consoleFrame * (rate > 0.01 && rate < 1.0 ? rate : 1.0);
}

// The frames of the console in a half step of the vehicles. A half step of the
// length of the console (30 frames per second, or a tick of 1/30 s) gives 1.
double consoleHalfSteps(double seconds) {
    const double console = consoleFrameNow() / 2;
    return std::fabs(seconds - console) < 1e-5 ? 1.0 : seconds / console;
}

constexpr double havokClamp = 0.050847456;      // HavokUpdate cuts a longer step

// The frames of the console in the last step of T1. A frame of the console and
// a game without g_pGlobalVars give 1.
double consoleFrames() {
    const std::uint32_t globals = vm_read32(globalVarsSlot) ? vm_read32(vm_read32(globalVarsSlot)) : 0;
    if (!globals) return 1.0;
    const double step = std::clamp(static_cast<double>(vm_read64(globals + mainStepOffset)) * 1e-6, 0.0, havokClamp);
    const double frames = step / consoleFrameNow();
    return std::fabs(frames - 1.0) < 1e-3 ? 1.0 : frames;
}

// The AI drivers. PreUpdate runs on the thread of the AI or on the main thread,
// and Update later in the same frame on the main thread. The semaphores of the
// game order them, which the compiler does not know: the numbers are atomic.
struct AiClock {
    std::atomic<double> owed{0};              // frames of the console since the last run
    std::atomic<std::uint64_t> elapsedUs{0};  // T1 of these frames
    std::atomic<std::uint64_t> stepUs{0};     // the time of this run
    std::atomic<bool> rests{false};           // this frame has no run
};
AiClock aiClock;
// The time that GetSeconds gives this thread for T1. 0: no AI code runs in it.
thread_local std::uint64_t aiStepUs = 0;

std::uint32_t mainStepAddress() {
    const std::uint32_t globals = vm_read32(globalVarsSlot) ? vm_read32(vm_read32(globalVarsSlot)) : 0;
    return globals ? globals + mainStepOffset : 0;
}

// While it lives, T1 gives this thread the time of the run. A throw ends it too.
class AiTime {
public:
    AiTime() { aiStepUs = aiClock.stepUs; }
    ~AiTime() { aiStepUs = 0; }
    AiTime(const AiTime&) = delete;
    AiTime& operator=(const AiTime&) = delete;
};

// While it lives, the byte of a press of SELECT is 1. 0: no press to give.
class GivenPress {
public:
    explicit GivenPress(std::uint32_t address) : address_(address) { if (address_) vm_write8(address_, 1); }
    ~GivenPress() { if (address_) vm_write8(address_, 0); }
    GivenPress(const GivenPress&) = delete;
    GivenPress& operator=(const GivenPress&) = delete;

private:
    const std::uint32_t address_;
};

void runAi(ppu_context* ctx, void (*original)(ppu_context*)) {
    const AiTime time;
    original(ctx);
}

// GameVehicleAction: the vehicle and its body. Vehicle: the vertical velocity of
// the chassis and the one that goes back to the body.
constexpr std::uint32_t vehicleOffset = 4, bodyOffset = 8, chassisSpeedOffset = 0x1224, bodySpeedOffset = 0x1384;

// The speed that each vehicle got at the start of its half step.
struct MissingSpeed {
    std::uint32_t action = 0;
    float speed = 0;
};
// A table with more owners than places gives the oldest place away: that owner
// starts anew. One line tells it.
void warnFull(const char* what, unsigned places) {
    std::fprintf(stderr, "[short-steps] more than %u %s: the oldest entry starts anew\n", places, what);
}

MissingSpeed& missingSpeedOf(std::uint32_t action) {
    static thread_local MissingSpeed entries[64];
    static thread_local unsigned turn = 0;
    for (MissingSpeed& entry : entries)
        if (entry.action == action) return entry;
    if (turn == 64) warnFull("vehicles", 64);
    MissingSpeed& entry = entries[turn++ % 64];
    entry = {action, 0};
    return entry;
}

constexpr unsigned maxRiders = 32;
Rider& riderOf(std::uint32_t self) {
    static thread_local Rider riders[maxRiders];
    static thread_local unsigned used = 0, turn = 0;
    for (unsigned i = 0; i < used; ++i)
        if (riders[i].self == self) return riders[i];
    if (used == maxRiders && !turn) warnFull("riders", maxRiders);
    Rider& rider = riders[used < maxRiders ? used++ : turn++ % maxRiders];
    rider.self = self;
    rider.count = 0;
    return rider;
}

void logFall(std::uint32_t self, double dt, float limit, float change, float away, bool falls) {
    struct Line {
        std::uint32_t self = 0;
        double seconds = 0;
        float change = 0, away = 0;
        unsigned calls = 0;
    };
    static thread_local Line lines[maxRiders];
    Line* line = nullptr;
    for (Line& entry : lines)
        if (entry.self == self || !entry.self) {
            line = &entry;
            break;
        }
    if (!line) return;
    line->self = self;
    line->seconds += dt;
    line->change = std::max(line->change, change);
    line->away = std::max(line->away, away);
    ++line->calls;
    if (!falls && line->seconds < 1.0) return;
    std::fprintf(stderr, "[fall] rider=%08X %s calls=%u dt_ms=%.3f change=%.1f most=%.1f limit=%.1f away=%.3f\n", self,
                 falls ? "FALLS" : "rides", line->calls, dt * 1000.0, change, line->change, limit, line->away);
    *line = Line{};
    line->self = self;
}
} // namespace

void motorstorm_rider_apply_ragdoll(ppu_context* ctx) {
    // The time mode holds the step that T1 gets at the end of this frame, with the
    // time rate. The measured step is not known yet, and a frame without a step
    // (a pause) keeps its dt of 0.
    if (const std::uint32_t mode = nextStep() ? chosen_step::current().mode : 0; mode && ctx->fpr[1] > 0) {
        const double step = std::min(static_cast<double>(vm_read64(mode)) * 1e-6, havokClamp);
        if (step > 0) ctx->fpr[1] = static_cast<float>(step);
    }
    game_original_rider_apply_ragdoll(ctx);
}

void motorstorm_rider_fall(ppu_context* ctx) {
    const auto self = static_cast<std::uint32_t>(ctx->gpr[3]);
    if ((!fallTime() && !fallLog()) || !vm_read8(self + activeOffset)) {
        game_original_rider_fall(ctx);
        return;
    }
    const std::uint32_t bodies = vm_read32(vm_read32(self + bodiesOffset) + 8);
    const Vector velocity = readVector(vm_read32(bodies + 4) + velocityOffset);
    const double dt = std::max(0.0, ctx->fpr[1]);
    const float limit = static_cast<float>(ctx->fpr[2]);
    const float away = distance(readVector(static_cast<std::uint32_t>(ctx->gpr[5]) + 0x30),
                                readVector(vm_read32(bodies) + placeOffset));
    if (fallTime()) {
        Rider& rider = riderOf(self);
        // The game sets the velocity of the call before after a reset and at the
        // start of a ride: the window starts there again.
        const Vector before = readVector(self + beforeOffset);
        const Vector place = readVector(vm_read32(bodies + 4) + placeOffset);
        if (!rider.count || !same(before, rider.last) || rider.jumped(place)) rider.begin(before, place);
        else rider.add(rider.step, place);
        rider.step = dt;
        rider.last = velocity;
        // A frame of the console or a longer one keeps the test of the game.
        if (const double window = consoleFrameNow(); dt < window - 1e-5) {
            writeFloat(self + beforeOffset, velocity.x - rider.change(window, 0));
            writeFloat(self + beforeOffset + 4, velocity.y - rider.change(window, 1));
            writeFloat(self + beforeOffset + 8, velocity.z - rider.change(window, 2));
        }
    }
    const float change = 30.0f * distance(velocity, readVector(self + beforeOffset));
    game_original_rider_fall(ctx);
    if (fallLog()) logFall(self, dt, limit, change, away, static_cast<std::uint32_t>(ctx->gpr[3]) != 0);
}

void motorstorm_bike_steering(ppu_context* ctx) {
    const double halves = filterTime() ? consoleHalfSteps(ctx->fpr[2]) : 1.0;
    if (halves == 1.0 || !(halves > 0)) {
        game_original_bike_steering(ctx);
        return;
    }
    const std::uint32_t steer = static_cast<std::uint32_t>(ctx->gpr[3]) + steerOffset;
    const double before = readFloat(steer);
    game_original_bike_steering(ctx);
    constexpr double part = 0.9;
    const double wanted = (readFloat(steer) - part * before) / (1.0 - part);
    const double kept = std::pow(part, halves);
    writeFloat(steer, static_cast<float>(kept * before + (1.0 - kept) * wanted));
}

void motorstorm_weight_shift(ppu_context* ctx) {
    const double halves = filterTime() ? consoleHalfSteps(ctx->fpr[1]) : 1.0;
    if (halves != 1.0 && halves > 0) {
        // The function computes 0.8 x pull + 0.2 x force and then uses the
        // result. It gets the pull that makes this result the wanted one.
        constexpr double part = 0.8;
        const double kept = std::pow(part, halves);
        const std::uint32_t pull = static_cast<std::uint32_t>(ctx->gpr[3]) + pullOffset;
        const std::uint32_t force = static_cast<std::uint32_t>(ctx->gpr[4]) + forceOffset;
        for (std::uint32_t i = 0; i < 12; i += 4) {
            const double wanted = kept * readFloat(pull + i) + (1.0 - kept) * readFloat(force + i);
            writeFloat(pull + i, static_cast<float>((wanted - (1.0 - part) * readFloat(force + i)) / part));
        }
    }
    game_original_weight_shift(ctx);
}

// GameVehicleAction::applyActionPhase3 0x65495C: the start of a half step. It
// copies the velocity of the body to the vehicle.
void motorstorm_vehicle_phase3(ppu_context* ctx) {
    const double step = 2.0 * ctx->fpr[1];
    if (!gravityTime() || !(step > 0)) {
        game_original_vehicle_phase3(ctx);
        return;
    }
    const auto action = static_cast<std::uint32_t>(ctx->gpr[3]);
    MissingSpeed& missing = missingSpeedOf(action);
    missing.speed = step < consoleFrame - 2e-5 ? static_cast<float>(9.81 * (consoleFrame - step) / 2) : 0.0f;
    if (missing.speed == 0.0f) {
        game_original_vehicle_phase3(ctx);
        return;
    }
    const std::uint32_t speed = vm_read32(action + bodyOffset) + velocityOffset + 4;
    const float before = readFloat(speed);
    writeFloat(speed, before + missing.speed);
    game_original_vehicle_phase3(ctx);
    writeFloat(speed, before);
}

// GameVehicleAction::applyActionPhase7 0x656ACC: the end of a half step. It
// gives the velocity of the vehicle to the body.
void motorstorm_vehicle_phase7(ppu_context* ctx) {
    if (gravityTime()) {
        const auto action = static_cast<std::uint32_t>(ctx->gpr[3]);
        MissingSpeed& missing = missingSpeedOf(action);
        if (missing.speed != 0.0f) {
            const std::uint32_t vehicle = vm_read32(action + vehicleOffset);
            for (const std::uint32_t offset : {chassisSpeedOffset, bodySpeedOffset})
                writeFloat(vehicle + offset, readFloat(vehicle + offset) - missing.speed);
            missing.speed = 0;
        }
    }
    game_original_vehicle_phase7(ctx);
}

void motorstorm_ai_race_pre_update(ppu_context* ctx) {
    if (!aiTick()) {
        game_original_ai_race_pre_update(ctx);
        return;
    }
    const std::uint32_t address = mainStepAddress();
    const std::uint64_t step = address ? vm_read64(address) : 0;
    const double owed = aiClock.owed + consoleFrames();
    const std::uint64_t elapsed = aiClock.elapsedUs + step;
    // A frame without time (a pause) and a frame of the console run as in the game.
    const bool rests = step && owed < 1.0 - 1e-6;
    aiClock.rests = rests;
    aiClock.owed = rests ? owed : std::clamp(step ? owed - 1.0 : 0.0, 0.0, 1.0);
    aiClock.elapsedUs = rests ? elapsed : 0;
    if (rests) return;
    aiClock.stepUs = elapsed;
    runAi(ctx, game_original_ai_race_pre_update);
}

void motorstorm_ai_race_update(ppu_context* ctx) {
    if (!aiTick()) {
        game_original_ai_race_update(ctx);
        return;
    }
    // The pad update writes 1 to GlobalVars +0x1EC in the one frame of a press of
    // SELECT, and DRIVER::Update 0x85EEC then puts the player back on the track. A
    // press in a frame without a run waits for the next one, also over a pause.
    static bool waits = false; // the main thread only
    const std::uint32_t step = mainStepAddress(), press = step ? step - mainStepOffset + resetPressOffset : 0;
    const bool pressed = press && vm_read8(press);
    if (aiClock.rests) {
        waits = waits || pressed;
        return;
    }
    const bool gives = waits && press && !pressed;
    waits = false;
    const GivenPress given(gives ? press : 0);
    runAi(ctx, game_original_ai_race_update);
}

// Time::GetSeconds 0x67173C: microseconds to seconds, in the steps of the game.
void motorstorm_time_seconds(ppu_context* ctx) {
    if (aiStepUs && static_cast<std::uint32_t>(ctx->gpr[3]) == mainStepAddress()) {
        ctx->fpr[1] = static_cast<float>(aiStepUs) * 1e-6f;
        return;
    }
    game_original_time_seconds(ctx);
}
