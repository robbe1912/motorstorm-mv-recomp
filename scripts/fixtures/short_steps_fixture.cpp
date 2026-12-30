// Fixture of scripts/check_short_steps.py: src/motorstorm/short_steps.cpp and the
// even step of src/motorstorm/step_smooth.h on a small guest memory. The lean, the
// shake, the race camera and the camera on a path come from rider_lean.cpp,
// camera_shake.cpp, camera_follow.cpp and camera_path.cpp, which link here.
#include "ppu_recomp.h"
#include "chosen_step.h"
#include "step_smooth.h"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <map>
#include <string>
#include <vector>

void motorstorm_rider_apply_ragdoll(ppu_context*);
void motorstorm_rider_fall(ppu_context*);
void motorstorm_bike_steering(ppu_context*);
void motorstorm_weight_shift(ppu_context*);
void motorstorm_steer_weights(ppu_context*);
void motorstorm_camera_shake(ppu_context*);
void motorstorm_vehicle_phase3(ppu_context*);
void motorstorm_vehicle_phase7(ppu_context*);
void motorstorm_ai_race_pre_update(ppu_context*);
void motorstorm_ai_race_update(ppu_context*);
void motorstorm_time_seconds(ppu_context*);
void motorstorm_vehicle_camera(ppu_context*);
void motorstorm_fixed_camera(ppu_context*);
void motorstorm_camera_location(ppu_context*);

static std::uint8_t memory[0x6000];
static std::uint64_t main_step = 0; // T1: the slot of g_pGlobalVars gives the address 0x10
static unsigned stores = 0;

// The numbers of the cameras in the data of the ELF.
static std::map<std::uint32_t, std::uint32_t> numbers;

std::uint8_t vm_read8(std::uint64_t address) {
    return address >= 0x10000000 ? static_cast<std::uint8_t>(numbers.at(static_cast<std::uint32_t>(address))) : memory[address];
}
// The step of T1, that of T3 at 0x1EA0, or the step in the time mode at 0x1400.
static std::uint64_t mode_step = 0, real_step = 0;
std::uint64_t vm_read64(std::uint64_t address) { return address == 0x1400 ? mode_step : address == 0x1EA0 ? real_step : main_step; }
std::uint32_t vm_read32(std::uint64_t address) {
    if (address == 0xE829CC) return 0x1F00;
    if (address >= 0x10000000) return numbers.at(static_cast<std::uint32_t>(address));
    std::uint32_t value = 0;
    std::memcpy(&value, memory + address, sizeof(value));
    return value;
}
void vm_write8(std::uint64_t address, std::uint8_t value) {
    ++stores;
    memory[address] = value;
}
void vm_write32(std::uint64_t address, std::uint32_t value) {
    ++stores;
    if (address >= 0x10000000) {
        numbers.at(static_cast<std::uint32_t>(address)) = value;
        return;
    }
    std::memcpy(memory + address, &value, sizeof(value));
}

static float get(std::uint64_t address) {
    float value = 0;
    std::memcpy(&value, memory + address, sizeof(value));
    return value;
}
static void put(std::uint64_t address, double wide) {
    const float value = static_cast<float>(wide);
    std::memcpy(memory + address, &value, sizeof(value));
}
static void word(std::uint64_t address, std::uint32_t value) { std::memcpy(memory + address, &value, sizeof(value)); }

// The guest objects.
constexpr std::uint32_t controller = 0x100, ragdoll = 0x200, bodies = 0x300, pelvis = 0x400, chest = 0x800;
constexpr std::uint32_t target = 0x1000, steering = 0x1100, shift = 0x1200, chassis = 0x1300;

// The lifted bodies: the arithmetic of the ELF.
static double ragdoll_dt = -1;
void game_original_rider_apply_ragdoll(ppu_context* ctx) { ragdoll_dt = ctx->fpr[1]; }

void game_original_rider_fall(ppu_context* ctx) {
    const auto self = static_cast<std::uint32_t>(ctx->gpr[3]);
    ctx->gpr[3] = 0;
    if (!memory[self + 0x8D]) return;
    double away = 0, change = 0;
    for (unsigned i = 0; i < 12; i += 4) {
        const double d = get(target + 0x30 + i) - get(pelvis + 0xB0 + 0x30 + i);
        away += d * d;
    }
    if (away > 1.125) {
        ctx->gpr[3] = 1;
        return;
    }
    for (unsigned i = 0; i < 16; i += 4) {
        const float now = get(chest + 0xA0 + 0xE0 + i);
        const double d = i < 12 ? now - get(self + 0x70 + i) : 0.0;
        change += d * d;
        put(self + 0x70 + i, now);
    }
    if (change * 900.0 > ctx->fpr[2] * ctx->fpr[2]) ctx->gpr[3] = 1;
}

static float wanted_steer = 0;
void game_original_bike_steering(ppu_context* ctx) {
    const auto self = static_cast<std::uint32_t>(ctx->gpr[3]);
    put(self + 0x14, 0.9f * get(self + 0x14) + 0.1f * wanted_steer);
}
void game_original_weight_shift(ppu_context* ctx) {
    const auto self = static_cast<std::uint32_t>(ctx->gpr[3]), state = static_cast<std::uint32_t>(ctx->gpr[4]);
    for (unsigned i = 0; i < 16; i += 4)
        put(self + 0x30 + i, 0.8f * get(self + 0x30 + i) + 0.2f * get(state + 0x120 + i));
}

// Character::UpdateSteerWeights: the animations at 0x700 get the result.
static float wanted_lean[2] = {};
void game_original_steer_weights(ppu_context* ctx) {
    const auto self = static_cast<std::uint32_t>(ctx->gpr[3]);
    std::uint32_t kind = 0;
    std::memcpy(&kind, memory + self + 0x368, sizeof(kind));
    const float part = kind == 1 ? 0.065f : 0.05f;
    for (unsigned i = 0; i < 2; ++i) {
        const float old = get(self + 0x32C + 4 * i);
        put(self + 0x32C + 4 * i, part * (wanted_lean[i] - old) + old);
        put(0x700 + 4 * i, get(self + 0x32C + 4 * i));
    }
    ctx->gpr[3] = 0;
}

// CameraShake::Update without its cosines: the output is the strength.
static bool shake_vehicle = true;
void game_original_camera_shake(ppu_context* ctx) {
    const auto self = static_cast<std::uint32_t>(ctx->gpr[3]);
    if (!shake_vehicle) return;
    put(self + 0x44, 0.7f * get(self + 0x44) + 0.3f * get(self + 0x48));
    put(self + 4, get(self + 0x44));
    for (unsigned i = 0; i < 16; i += 4) put(self + 0x14 + i, get(self + 0x14 + i) + get(self + 0x34 + i));
    put(self + 0x48, get(self + 0x48) * 0.85f);
    put(self + 0x4C, std::max(0.0f, get(self + 0x4C) - 0.8f));
}

// Time::GetSeconds. T1 has the address t1, and 0x80 is another time.
static std::uint32_t t1() { return vm_read32(0x1F00) + 0x60; }
void game_original_time_seconds(ppu_context* ctx) {
    ctx->fpr[1] = ctx->gpr[3] == t1() ? static_cast<float>(main_step) * 1e-6f : 7.0f;
}
static double seconds_of(std::uint32_t address) {
    ppu_context ctx{};
    ctx.gpr[3] = address;
    motorstorm_time_seconds(&ctx);
    return ctx.fpr[1];
}

// One AI driver: +0x70 the distance to the line, +0x74 the steering that the
// vehicle keeps, +0x78 the distance of the last run. The damping uses the change
// since the last run, as in the game.
static double ai_seconds = 0;
static unsigned ai_runs[2] = {};
static bool ai_other = true;
static unsigned ai_presses = 0; // runs that saw a press of SELECT
static bool ai_throws = false;
static std::uint32_t select() { return vm_read32(0x1F00) + 0x1EC; }
void game_original_ai_race_pre_update(ppu_context*) {
    ai_seconds += seconds_of(t1());
    ai_other = ai_other && seconds_of(0x80) == 7.0;
    ++ai_runs[0];
    if (ai_throws) throw 1;
}
void game_original_ai_race_update(ppu_context* ctx) {
    const auto self = static_cast<std::uint32_t>(ctx->gpr[3]);
    const double error = get(self + 0x70);
    put(self + 0x74, 4.0 * error + 72.0 * (error - get(self + 0x78)));
    put(self + 0x78, error);
    ai_seconds += seconds_of(t1());
    ++ai_runs[1];
    ai_presses += memory[select()] != 0;
    if (ai_throws) throw 1;
}

// The chase camera: the two springs of UpdateFinalChaseCamera on one axis, and the
// numbers that count per call. `road` is the place of the vehicle.
static double number(std::uint32_t address) {
    float value = 0;
    std::memcpy(&value, &numbers.at(address), sizeof(value));
    return value;
}
struct Chase {
    double road = 0, speed = 0;                 // the vehicle
    double x = 0, v = 0, look = 0, x2 = 0, v2 = 0; // the springs and the look target
    double distance = 0, filter = 1, crash = 1, crash2 = 1, bonnet = 1;
    unsigned calls = 0;
};
static Chase chase;
void game_original_vehicle_camera(ppu_context* ctx) {
    const double dt = number(0x10007170);
    chase.v += (900.0 * (chase.road - chase.x) + 80.0 * (chase.speed - chase.v)) * dt;
    chase.x += chase.v * number(0x10007174);
    const double moved = (chase.x - chase.look) * number(0x10007180);
    chase.look = chase.x;
    chase.v2 += (20.0 * (chase.look - chase.x2) + 8.0 * (moved - chase.v2)) * number(0x10007178);
    chase.x2 += chase.v2 * number(0x1000717C);
    chase.distance += number(0x100622D4) + number(0x100622D8);
    chase.filter *= 1.0 - number(0x101398C0);
    chase.bonnet *= 1.0 - number(0x10139898);
    chase.crash *= 1.0 - number(0x100622DC);
    chase.crash2 *= 1.0 - number(0x100622E0);
    // The game activates a camera inside of an update.
    if (++chase.calls == 5) motorstorm_fixed_camera(ctx);
}
static double seen_place = 0;
void game_original_camera_location(ppu_context* ctx) { seen_place = get(ctx->gpr[3] + 0x20); }
static double fixed_step = 0;
// The view from a bike: `eye_base` is the place of the bike, eye_place the place of the eye.
static double eye_base = 0;
static bool on_bike = false;
static std::uint32_t view = 0; // another number: a look back
static void number(std::uint32_t address, double wide) {
    const float value = static_cast<float>(wide);
    std::memcpy(&numbers.at(address), &value, sizeof(value));
}
void game_original_fixed_camera(ppu_context*) {
    fixed_step = number(0x10007170);
    if (numbers.at(0x10139A14) != view) { // ResetFixedCamera
        numbers.at(0x10139A14) = view;
        numbers.at(0x10139A10) = 0;
        for (std::uint32_t i = 0; i < 12; i += 4) number(0x10139A00 + i, 0.0);
    }
    if (view) return;
    for (std::uint32_t i = 0; on_bike && i < 12; i += 4) {
        const double eye = (1 + i) * eye_base + number(0x10139A00 + i), offset = number(0x10139A00 + i);
        number(0x10139A00 + i, number(0x1006225C) * (offset + (numbers.at(0x10139A10) ? eye - number(0x101399F0 + i) : 0.0)));
        number(0x101399F0 + i, eye);
    }
    if (on_bike) numbers.at(0x10139A10) = 1;
}

// GameVehicleAction: the velocity of the body goes to the vehicle and back.
constexpr std::uint32_t action = 0x2000, other = 0x2100, vehicle = 0x3000, body = 0x5000;
static unsigned phases = 0;
void game_original_vehicle_phase3(ppu_context* ctx) {
    const auto self = static_cast<std::uint32_t>(ctx->gpr[3]);
    for (const std::uint32_t offset : {0x1224u, 0x1384u})
        word(vm_read32(self + 4) + offset, vm_read32(vm_read32(self + 8) + 0x184));
    ++phases;
}
void game_original_vehicle_phase7(ppu_context* ctx) {
    const auto self = static_cast<std::uint32_t>(ctx->gpr[3]);
    word(vm_read32(self + 8) + 0x184, vm_read32(vm_read32(self + 4) + 0x1384));
    ++phases;
}

static double slow = 1; // the time rate of T1
static void rider() {
    std::memset(memory, 0, sizeof(memory));
    word(0x1F00, 0x1E00);
    word(0x1E68, 0x1D00);
    // The same global variables for race_clock.h, and a camera system without a time demo,
    // for rider_lean.cpp, camera_shake.cpp, camera_follow.cpp and camera_path.cpp.
    numbers[0x10138E40] = 0x1E00;
    numbers[0x10138E20] = 0x2A00;
    put(0x1D14, slow);
    memory[controller + 0x8D] = 1;
    word(controller + 0x14, ragdoll);
    word(ragdoll + 8, bodies);
    word(bodies, pelvis);
    word(bodies + 4, chest);
}

static double hold = 1; // the part of the velocity that the joints let through
static bool fall(double dt, double speed, double limit, double away = 0) {
    put(chest + 0x180, speed);
    put(chest + 0x184, 2 * speed);
    put(target + 0x34, away);
    ppu_context ctx{};
    ctx.gpr[3] = controller;
    ctx.gpr[5] = target;
    ctx.fpr[1] = dt;
    ctx.fpr[2] = limit;
    motorstorm_rider_fall(&ctx);
    // The Havok step moves the chest.
    put(chest + 0xE0, get(chest + 0xE0) + dt * speed * hold);
    put(chest + 0xE4, get(chest + 0xE4) + dt * 2 * speed * hold);
    return ctx.gpr[3] != 0;
}

// The frame times of a mode, in seconds.
static double frame(const std::string& rate, unsigned i) {
    if (rate == "30") return 1.0 / 30.0;
    if (rate == "60") return 1.0 / 60.0;
    if (rate == "175") return 1.0 / 175.0;
    if (rate == "20") return 1.0 / 20.0;
    static const double uneven[] = {0.0057, 0.0121, 0.0064, 0.0049, 0.0180, 0.0058, 0.0072};
    return uneven[i % 7];
}

// The lowest limit without a fall, for a speed over time.
template <class Speed> static double limit_of(const std::string& rate, Speed speed) {
    double low = 0, high = 100000;
    for (int round = 0; round < 40; ++round) {
        const double limit = (low + high) / 2;
        rider();
        put(controller + 0x70, speed(0.0));
        put(controller + 0x74, 2 * speed(0.0));
        double time = 0;
        bool fell = false;
        for (unsigned i = 0; time < 2.0 && !fell; ++i) {
            const double dt = frame(rate, i) * slow;
            time += dt;
            fell = fall(dt, speed(time), limit);
        }
        (fell ? low : high) = limit;
    }
    return high;
}

int main(int argc, char** argv) {
    const std::string mode = argc > 1 ? argv[1] : "", rate = argc > 2 ? argv[2] : "30";
    if (mode == "fall") {
        const double root = std::sqrt(5.0);
        // A steady push of 40 m/s2, and a hit of 3 m/s at t = 1.
        std::printf("push %.3f\n", limit_of(rate, [](double t) { return 40.0 * t; }) / root);
        std::printf("hit %.3f\n", limit_of(rate, [](double t) { return t < 1.0 ? 0.0 : 3.0; }) / root);
        // Noise of the seat: the velocity jumps by 6 m/s from call to call.
        bool up = false;
        std::printf("noise %.3f\n", limit_of(rate, [&up](double t) {
                        up = !up;
                        return t > 0 ? (up ? 3.0 : -3.0) : 0.0;
                    }) / root);
        // A ride that starts at 50 m/s.
        std::printf("steady %.3f\n", limit_of(rate, [](double) { return 50.0; }) / root);
        // A command that the body does not follow: 4 cm from the seat, back and
        // forth in 0.1 s.
        hold = 0.05;
        const double step = frame(rate, 0);
        std::printf("command %.3f\n", limit_of(rate, [step](double t) { return 0.04 / step * std::sin(62.8 * t); }) / root);
        hold = 1;
        // A reset by the game: the velocity of the call before gets a new value.
        rider();
        for (unsigned i = 0; i < 40; ++i) fall(frame(rate, i), 5.0, 1e9);
        put(controller + 0x70, 50.0);
        put(controller + 0x74, 100.0);
        std::printf("reset %d\n", fall(frame(rate, 0), 50.0, 10.0) ? 1 : 0);
        // Slow motion: a hit of 3 m/s that takes 1/30 s of the race. The frames of
        // the console hold a quarter of their time.
        slow = 0.25;
        std::printf("slow %.3f\n", limit_of(rate, [](double t) { return 90.0 * std::clamp(t - 1.0, 0.0, 1.0 / 30.0); }) / root);
        slow = 1;
        // The distance to the seat, and the flag that switches the test off.
        std::printf("away %d %d\n", fall(frame(rate, 0), 50.0, 1e9, 1.0) ? 1 : 0, fall(frame(rate, 0), 50.0, 1e9, 1.1) ? 1 : 0);
        memory[controller + 0x8D] = 0;
        std::printf("asleep %d\n", fall(frame(rate, 0), 9000.0, 1.0, 9.0) ? 1 : 0);
    } else if (mode == "filter") {
        rider();
        put(steering + 0x14, -0.4);
        wanted_steer = 0.6f;
        for (unsigned i = 0; i < 12; i += 4) {
            put(shift + 0x30 + i, 2.0 + i);
            put(chassis + 0x120 + i, -3.0 + i);
        }
        double time = 0;
        unsigned next = 0;
        stores = 0;
        for (unsigned i = 0; next < 4; ++i) {
            const double half = frame(rate, i) / 2;
            for (int pass = 0; pass < 2; ++pass) {
                ppu_context ctx{};
                ctx.gpr[3] = steering;
                ctx.fpr[1] = 0.25;
                ctx.fpr[2] = static_cast<float>(half);
                motorstorm_bike_steering(&ctx);
                ctx.gpr[3] = shift;
                ctx.gpr[4] = chassis;
                ctx.fpr[1] = static_cast<float>(half);
                motorstorm_weight_shift(&ctx);
                time += half;
            }
            static const double at[] = {0.1, 0.2, 0.4, 0.8};
            // The values as a part of the way, on the curve of the console.
            if (time + 1e-9 >= at[next]) {
                const double steer = (get(steering + 0x14) - 0.6) / -1.0, pull = (get(shift + 0x34) - 1.0) / 5.0;
                std::printf("at %.5f steer %.5f pull %.5f\n", time, std::log(steer) / time, std::log(pull) / time);
                ++next;
            }
        }
        std::printf("stores %u\n", stores);
    } else if (mode == "drive") {
        ppu_context ctx{};
        // No chosen step, a step of 0, a step, a long step.
        const std::uint64_t steps[] = {6250, 0, 6250, 90000};
        for (unsigned i = 0; i < 4; ++i) {
            chosen_step::current() = {i ? 0x1400u : 0u, 1};
            mode_step = steps[i];
            ctx.fpr[1] = 0.0125;
            motorstorm_rider_apply_ragdoll(&ctx);
            std::printf("dt %.6f\n", ragdoll_dt);
        }
        ctx.fpr[1] = 0;
        motorstorm_rider_apply_ragdoll(&ctx);
        std::printf("dt %.6f\n", ragdoll_dt);
    } else if (mode == "lean") {
        // Each kind of vehicle, and a frame of a pause.
        for (const std::uint32_t kind : {1u, 0u, 2u}) {
            rider();
            word(controller + 0x368, kind);
            put(controller + 0x32C, -0.4);
            put(controller + 0x330, 0.8);
            wanted_lean[0] = 0.6f;
            wanted_lean[1] = 0.0f;
            double time = 0;
            for (unsigned i = 0; time < 0.4; ++i) {
                main_step = static_cast<std::uint64_t>(1e6 * std::min(frame(rate, i), 0.4 - time) + 0.5);
                if (main_step < 100) break;
                time += static_cast<double>(main_step) * 1e-6;
                ppu_context ctx{};
                ctx.gpr[3] = controller;
                motorstorm_steer_weights(&ctx);
                if (i == 3 && argc < 4) {
                    const float held = get(controller + 0x32C);
                    main_step = 0;
                    ctx.gpr[3] = controller;
                    motorstorm_steer_weights(&ctx);
                    if (std::fabs(get(controller + 0x32C) - held) > 1e-6) std::printf("moves in a pause\n");
                }
            }
            std::printf("lean %.4f %.4f %.4f %.4f\n", get(controller + 0x32C), get(controller + 0x330), get(0x700), get(0x704));
        }
    } else if (mode == "rest") {
        // A parked bike of 180 kg on two tyres, with the order of the game: two
        // half steps of 8 sub-steps, the first of which gives no force, and then
        // the gravity of the whole step. The numbers are those of a memory dump.
        constexpr double mass = 180, spring = 33000, damper = 8000, gravity = 9.81;
        rider();
        word(action + 4, vehicle);
        word(action + 8, body);
        word(other + 4, vehicle);
        word(other + 8, body);
        double depth = 0.02, time = 0, mean = 0, load = 0, weight = 0;
        for (unsigned i = 0; time < 4.0; ++i) {
            const double step = frame(rate, i);
            for (unsigned half = 0; half < 2; ++half) {
                ppu_context ctx{};
                ctx.gpr[3] = action;
                ctx.fpr[1] = step / 2;
                const double before = get(body + 0x184);
                motorstorm_vehicle_phase3(&ctx);
                if (get(body + 0x184) != static_cast<float>(before)) std::printf("at the body changes\n");
                double up = get(vehicle + 0x1384);
                for (unsigned sub = 1; sub < 8; ++sub) {
                    const double force = std::max(0.0, spring * depth - damper * up);
                    up += force / mass * step / 16;
                    if (time > 3.0) load += force * step / 16;
                }
                put(vehicle + 0x1384, up);
                put(vehicle + 0x1224, up);
                ctx = ppu_context{};
                ctx.gpr[3] = action;
                ctx.fpr[1] = step / 2;
                motorstorm_vehicle_phase7(&ctx);
                if (get(vehicle + 0x1224) != get(vehicle + 0x1384)) std::printf("at the two speeds differ\n");
            }
            put(body + 0x184, get(body + 0x184) - gravity * step);
            depth -= get(body + 0x184) * step;
            time += step;
            if (time > 3.0) mean += step * depth, weight += step;
        }
        std::printf("depth %.5f\nload %.2f\n", mean / weight, load / weight);
        // An end without a start, a start of another vehicle, and a pause change nothing.
        put(body + 0x184, 1.0);
        put(vehicle + 0x1384, 2.0);
        put(vehicle + 0x1224, 2.0);
        ppu_context ctx{};
        ctx.gpr[3] = action;
        ctx.fpr[1] = 0.003;
        motorstorm_vehicle_phase7(&ctx);
        std::printf("alone %.4f\n", get(body + 0x184));
        put(body + 0x184, 1.0);
        ctx.gpr[3] = other;
        motorstorm_vehicle_phase3(&ctx);
        std::printf("start %.4f\n", get(vehicle + 0x1384));
        put(vehicle + 0x1384, 2.0);
        ctx.gpr[3] = action;
        motorstorm_vehicle_phase7(&ctx);
        std::printf("other %.4f\n", get(body + 0x184));
        put(body + 0x184, 1.0);
        ctx.fpr[1] = 0;
        motorstorm_vehicle_phase3(&ctx);
        std::printf("pause %.4f\nphases %u\n", get(vehicle + 0x1384), phases % 2);
    } else if (mode == "ai") {
        slow = argc > 3 && !std::strcmp(argv[3], "slow") ? 0.25 : 1.0;
        rider();
        put(target + 0x70, 1.0);
        put(target + 0x74, 0.0);
        put(target + 0x78, 1.0);
        double time = 0, speed = 0, swing = 0, race = 0;
        bool outside = true, kept = true;
        unsigned presses = 0;
        for (unsigned i = 0; time < 6.0; ++i) {
            const double wall = frame(rate, i);
            memory[select()] = i % 23 == 4; // the pad update: 1 in the frame of a press
            presses += memory[select()];
            main_step = static_cast<std::uint64_t>(1e6 * slow * wall + 0.5);
            // The vehicle keeps the last steering. The time of the test is the wall time.
            speed -= get(target + 0x74) * wall;
            put(target + 0x70, get(target + 0x70) + speed * wall);
            time += wall;
            race += static_cast<double>(main_step) * 1e-6;
            if (time > 2.0) swing = std::max(swing, std::fabs(static_cast<double>(get(target + 0x70))));
            ppu_context ctx{};
            ctx.gpr[3] = target;
            motorstorm_ai_race_pre_update(&ctx);
            outside = outside && std::fabs(seconds_of(t1()) - static_cast<double>(main_step) * 1e-6) < 1e-7;
            ctx.gpr[3] = target;
            motorstorm_ai_race_update(&ctx);
            kept = kept && memory[select()] == (i % 23 == 4);
        }
        std::printf("swing %.4f\nlag %.4f\nruns %u %u\nother %d\n", swing, race - ai_seconds / 2, ai_runs[0], ai_runs[1],
                    ai_other && outside);
        std::printf("press %u %u %d\n", presses, ai_presses, kept);
        // A pause: the AI runs in each frame, without time.
        const unsigned before = ai_runs[1];
        main_step = 0;
        ai_seconds = 0;
        for (unsigned i = 0; i < 5; ++i) {
            ppu_context ctx{};
            ctx.gpr[3] = target;
            motorstorm_ai_race_pre_update(&ctx);
            motorstorm_ai_race_update(&ctx);
        }
        std::printf("pause %u %d\n", ai_runs[1] - before, ai_seconds < 0.08);
        // Both halves throw, the second one with a press of the frame before: T1 and the byte are those of the game again.
        if (argc > 3 && !std::strcmp(argv[3], "throws")) {
            int thrown = 0;
            bool clean = true;
            const auto half = [&](void (*run)(ppu_context*)) {
                ppu_context ctx{};
                ctx.gpr[3] = target;
                try { run(&ctx); } catch (int) { ++thrown; }
                clean = clean && std::fabs(seconds_of(t1()) - static_cast<double>(main_step) * 1e-6) < 1e-7;
            };
            main_step = 5714; // 175 frames per second: this frame rests, and the press waits
            half(motorstorm_ai_race_pre_update);
            memory[select()] = 1;
            half(motorstorm_ai_race_update);
            memory[select()] = 0;
            main_step = 33333;
            ai_throws = true;
            const unsigned seen = ai_presses;
            half(motorstorm_ai_race_pre_update);
            half(motorstorm_ai_race_update);
            std::printf("throw %d %d %u %d\n", thrown, clean, ai_presses - seen, memory[select()]);
        }
    } else if (mode == "camera") {
        slow = argc > 3 ? 0.25 : 1.0;
        rider();
        const std::map<std::uint32_t, float> start = {
            {0x10007170, 1.0f / 60}, {0x10007174, 1.0f / 60}, {0x10007178, 1.0f / 60}, {0x1000717C, 1.0f / 60},
            {0x10007180, 60.0f}, {0x10007184, 60.0f}, {0x10007188, 60.0f}, {0x1000718C, 60.0f},
            {0x100622D4, 0.1f}, {0x100622D8, 1.0f}, {0x100622DC, 0.2f}, {0x100622E0, 0.1f}, {0x101398C0, 0.05f}, {0x10139898, 0.05f},
            {0x10139A00, 0.0f}, {0x10139A04, 0.0f}, {0x10139A08, 0.0f}, {0x101399F0, 0.0f}, {0x101399F4, 0.0f}, {0x101399F8, 0.0f},
            {0x10139A10, 0.0f}, {0x10139A14, 0.0f}, {0x1006225C, 0.3f}};
        for (const auto& [address, value] : start) std::memcpy(&numbers[address], &value, sizeof(value));
        const auto first = numbers;
        // The vehicle weaves by 1.5 m to each side.
        const auto road = [](double t) { return 1.5 * std::sin(2.0 * t); };
        double time = 0, next = 0.1;
        for (unsigned i = 0; time < 4.0 - 1e-9; ++i) {
            const double wall = std::min(frame(rate, i), 4.0 - time);
            main_step = static_cast<std::uint64_t>(1e6 * slow * wall + 0.5);
            if (main_step < 100) break;
            const double before = chase.x2 - chase.road;
            time += wall;
            chase.speed = (road(time) - chase.road) / wall;
            chase.road = road(time);
            ppu_context ctx{};
            motorstorm_vehicle_camera(&ctx);
            for (; next <= time + 1e-9 && next < 3.95; next += 0.1) {
                const double after = chase.x2 - chase.road;
                std::printf("gap %.4f\n", before + (after - before) * (1.0 - (time - next) / wall));
            }
        }
        std::printf("way %.3f\nfilters %.5f %.5f %.5f %.5f\nkept %d\nfixed %.6f\n", chase.distance, chase.filter * 100, chase.bonnet * 100,
                    chase.crash * 1e12, chase.crash2 * 1e6, first == numbers, fixed_step);
        // A pause: by real time, and by the numbers of the game without it.
        main_step = 0;
        ppu_context ctx{};
        for (const double real : {frame(rate, 0), 1.0, 0.0}) {
            real_step = static_cast<std::uint64_t>(1e6 * real + 0.5);
            motorstorm_fixed_camera(&ctx);
            std::printf("pause %.6f\n", fixed_step);
        }
        // The view from a bike: 1.5 s at 30 m/s, then 0.2 s to 5 m/s.
        on_bike = true;
        double last = 0;
        time = 0, next = 0.1;
        for (unsigned i = 0; time < 3.0 - 1e-9; ++i) {
            const double wall = std::min(frame(rate, i), 3.0 - time);
            main_step = static_cast<std::uint64_t>(1e6 * slow * wall + 0.5);
            if (main_step < 100) break;
            const double middle = time + wall / 2;
            time += wall;
            eye_base += slow * wall * (middle < 1.5 ? 30.0 : middle < 1.7 ? 30.0 - 125.0 * (middle - 1.5) : 5.0);
            motorstorm_fixed_camera(&ctx);
            const double offset = number(0x10139A00);
            for (; next <= time + 1e-9 && next < 2.95; next += 0.1)
                std::printf("eye %.4f\n", last + (offset - last) * (1.0 - (time - next) / wall));
            last = offset;
        }
        std::printf("axes %.4f %.4f\n", number(0x10139A04) / number(0x10139A00), number(0x10139A08) / number(0x10139A00));
        // A look back: the offset starts at 0 in both frames that change the view.
        for (const std::uint32_t next_view : {1u, 1u, 0u}) {
            view = next_view;
            motorstorm_fixed_camera(&ctx);
            std::printf("back %.4f\n", number(0x10139A00));
        }
        // The first call has no place before it. A view without the bike leaves the offset.
        numbers.at(0x10139A10) = 0;
        number(0x10139A00, 1.0);
        motorstorm_fixed_camera(&ctx);
        std::printf("start %.4f\n", number(0x10139A00));
        on_bike = false;
        number(0x10139A00, 1.0);
        motorstorm_fixed_camera(&ctx);
        std::printf("other %.4f\n", number(0x10139A00));
    } else if (mode == "path") {
        // The hook: a camera on a path, and one that is not (mode 1). The frame has
        // 8 ms of T1: 0.24 of a place.
        rider();
        main_step = 8000;
        for (const std::uint32_t kind : {2u, 1u}) {
            const std::uint32_t locator = 0x1500 + 0x30 * kind;
            word(locator, kind);
            put(locator + 0x20, 20);
            ppu_context ctx{};
            ctx.gpr[3] = locator;
            motorstorm_camera_location(&ctx);
            const double first = seen_place;
            put(locator + 0x20, first + 1);
            motorstorm_camera_location(&ctx);
            std::printf("hook%u %d %.3f %d\n", kind, first == 20, seen_place - 20, seen_place == get(locator + 0x20));
        }
    } else if (mode == "shake") {
        slow = argc > 3 ? 0.25 : 1.0;
        constexpr std::uint32_t shake = 0x1500;
        rider();
        for (unsigned i = 0; i < 4; ++i) put(shake + 0x34 + 4 * i, 0.5 + i);
        put(shake + 0x48, 100.0);
        put(shake + 0x4C, 60.0);
        // g_impactDamping and g_groggynessDecay, which camera_shake.cpp reads.
        for (const auto& [address, value] : std::map<std::uint32_t, float>{{0x10062060, 0.85f}, {0x1006205C, 0.8f}})
            std::memcpy(&numbers[address], &value, sizeof(value));
        double time = 0;
        for (unsigned i = 0; time < 0.4; ++i) {
            // The steps of T1 are whole microseconds. The last one ends at 0.4 s.
            main_step = static_cast<std::uint64_t>(1e6 * slow * std::min(frame(rate, i), 0.4 - time) + 0.5);
            if (!main_step) break;
            time += static_cast<double>(main_step) * 1e-6 / slow;
            ppu_context ctx{};
            ctx.gpr[3] = shake;
            motorstorm_camera_shake(&ctx);
        }
        std::printf("phase %.4f %.4f\nimpact %.4f\ndaze %.4f\nstrength %.4f %.4f\n", get(shake + 0x14), get(shake + 0x20),
                    get(shake + 0x48), get(shake + 0x4C), get(shake + 0x44), get(shake + 4));
        // A pause, and a camera without a vehicle.
        const std::vector<std::uint8_t> kept(memory + shake, memory + shake + 0x60);
        ppu_context ctx{};
        ctx.gpr[3] = shake;
        main_step = 0;
        motorstorm_camera_shake(&ctx);
        std::printf("pause %d\n", std::memcmp(kept.data() + 0x14, memory + shake + 0x14, 0x10) ? 1 : 0);
        shake_vehicle = false;
        main_step = 5700;
        // Phases, their steps, strength, impact and daze stay as they are.
        const std::vector<std::uint8_t> rest(memory + shake, memory + shake + 0x60);
        for (int i = 0; i < 3; ++i) motorstorm_camera_shake(&ctx);
        std::printf("none %d\n", std::memcmp(rest.data() + 0x14, memory + shake + 0x14, 0x3C) ? 1 : 0);
    } else if (mode == "crowd") {
        // More vehicles than places, and more riders. A bike of the start is a new one then.
        rider();
        put(body + 0x184, 1.0);
        for (int pass = 0; pass < 3; ++pass)
            for (std::uint32_t i = 0; i < 70; ++i) {
                const std::uint32_t self = 0x2000 + 0x10 * i;
                word(self + 4, vehicle);
                word(self + 8, body);
                ppu_context ctx{};
                ctx.gpr[3] = self;
                ctx.fpr[1] = 0.003;
                motorstorm_vehicle_phase3(&ctx);
                motorstorm_vehicle_phase7(&ctx);
            }
        std::printf("speed %.4f\n", get(body + 0x184));
        for (int pass = 0; pass < 3; ++pass)
            for (std::uint32_t i = 0; i < 40; ++i) {
                const std::uint32_t self = 0x3000 + 0x90 * i;
                std::memcpy(memory + self, memory + controller, 0x90);
                put(chest + 0x180, 5.0);
                ppu_context ctx{};
                ctx.gpr[3] = self;
                ctx.gpr[5] = target;
                ctx.fpr[1] = 0.006;
                ctx.fpr[2] = 1e9;
                motorstorm_rider_fall(&ctx);
            }
    } else if (mode == "smooth") {
        // Uneven frames, three stalls of 40 ms, another rate, a pause.
        step_smooth::Smoother smoother;
        std::int64_t wall = 0, game = 0, before = 0, largest = 0, farthest = 0, faster = 0;
        for (unsigned i = 0; i < 2000; ++i) {
            const auto us = static_cast<std::int64_t>(1e6 * frame(i < 1000 ? "uneven" : "60", i)) + (i >= 500 && i < 503 ? 40000 : 0);
            const std::int64_t step = smoother.next(us);
            wall += us;
            game += step;
            if (i > 100 && i < 500) {
                largest = std::max<std::int64_t>(largest, std::llabs(step - before));
                farthest = std::max<std::int64_t>(farthest, std::llabs(wall - game));
            }
            faster = std::max(faster, 1000 * (step - smoother.hold()) / smoother.hold());
            before = step;
        }
        std::printf("largest %lld farthest %lld end %lld step %lld hold %lld faster %lld\n", static_cast<long long>(largest),
                    static_cast<long long>(farthest), static_cast<long long>(wall - game), static_cast<long long>(before),
                    static_cast<long long>(smoother.hold()), static_cast<long long>(faster));
    } else {
        return 2;
    }
}
