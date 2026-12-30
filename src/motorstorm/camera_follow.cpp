// MS_CAMERA_FOLLOW_TIME=1 shortens the camera step above 30 FPS.
//
// CameraSystem::UpdateFinalChaseCamera (0x20AD84) hangs the camera on two springs and moves
// them by 1/60 s in each call. It has no time in it, and the vehicle moves by the step of
// the race. At 60 frames per second the springs are twice as fast as on the console, so the
// camera stands in another place, and with uneven frames the distance to the vehicle jumps
// from frame to frame: the view jitters. More numbers count per call: the way of the camera
// out of a collision and back, the filter of the speed, and the camera of a crash
// (UpdateDeathSpinCamera, 0x206580).
//
// The hooks of UpdateCameraVehicle (0x216F1C) and UpdateFixedCamera (0x20E808) give these
// numbers the value for the last step of the race (race_clock.h), call the original and put
// the old values back. Only the cameras read them, but for the 60 (VehicleComponent::CalcImp,
// on the same thread). No step is longer than that of the game: the first spring (900 and 80)
// swings up by itself from 1.33 frames of the console on. So at 30 frames per second and
// below nothing changes. Guest addresses are those of the debug ELF.
#include "camera_log.h"
#include "race_clock.h"
#include <atomic>
#include <cstdio>
#include <iterator>

void game_original_vehicle_camera(ppu_context*);
void game_original_fixed_camera(ppu_context*);

namespace {
bool enabled() {
    static const bool value = race_clock::correction("MS_CAMERA_FOLLOW_TIME");
    return value;
}

struct Number {
    std::uint32_t address;
    enum { way, speed, part } kind;   // a way per call, one over a way, a part of the distance per call
};
constexpr Number kNumbers[] = {
    {0x10007170, Number::way}, {0x10007174, Number::way}, {0x10007178, Number::way}, {0x1000717C, Number::way},          // the 1/60 s of the springs
    {0x10007180, Number::speed}, {0x10007184, Number::speed}, {0x10007188, Number::speed}, {0x1000718C, Number::speed},  // 60: the way of one call as a speed
    {0x100622D4, Number::way}, {0x100622D8, Number::way},     // camCollideSpeedOut, camCollideSpeedIn
    {0x100622DC, Number::part}, {0x100622E0, Number::part},   // deathCamTargetLerp, deathCamPosLerp
    {0x101398C0, Number::part}, {0x10139898, Number::part},   // the filter of the speed: g_FinalChaseCamSF, g_BonnetCamSF
};
constexpr std::uint32_t kRealStep = 0xA0;   // GlobalVars: T3 (+0x90), its last step in microseconds

// The last step of the race in frames of the console, and 1 at most.
double race_frames() { return enabled() ? std::min(race_clock::frames(), 1.0) : 1.0; }

// In a pause the race has no step, but the camera moves on around the vehicle: by the
// real-time timer of the game (T3).
double pause_frames() {
    const std::uint32_t globals = vm_read32(race_clock::kGlobalVars);
    return globals ? std::min(static_cast<double>(vm_read64(globals + kRealStep)) * 1e-6 / race_clock::kFrame, 1.0) : 1.0;
}

void run(ppu_context* context, void (*original)(ppu_context*)) {
    static thread_local bool inside = false;   // the game activates a camera inside of an update
    double frames = inside ? 1.0 : race_frames();
    const double t1 = frames;
    if (frames <= 0.0) frames = pause_frames();
    if (frames == 1.0 || frames <= 0.0) {
        original(context);
        return;
    }
    std::uint32_t before[std::size(kNumbers)];
    for (std::size_t i = 0; i < std::size(kNumbers); ++i) {
        before[i] = vm_read32(kNumbers[i].address);
        const double value = race_clock::read_float(kNumbers[i].address);
        const double now = kNumbers[i].kind == Number::way     ? value * frames
                           : kNumbers[i].kind == Number::speed ? value / frames
                                                               : 1.0 - std::pow(1.0 - value, frames);
        race_clock::write_float(kNumbers[i].address, static_cast<float>(now));
    }
    const auto restore = [&] {
        inside = false;
        for (std::size_t i = 0; i < std::size(kNumbers); ++i) vm_write32(kNumbers[i].address, before[i]);
    };
    inside = true;
    try {
        original(context);
    } catch (...) {
        restore();
        throw;
    }
    restore();
    static const bool logging = race_clock::setting("MS_FRAME_TIME_LOG");
    if (logging && t1 > 0.0) {
        static std::atomic<std::uint64_t> calls[2]{};
        const bool fixed = original == game_original_fixed_camera;
        const auto n = calls[fixed].fetch_add(1, std::memory_order_relaxed);
        if (n < 256 * 30 && n % 30 == 0)
            std::fprintf(stderr, "[camera-follow] %s t1_frames=%.6f\n", fixed ? "fixed" : "vehicle", t1);
    }
}

// The view from a bike or an ATV (UpdateFixedCamera). gBikeCamOffset moves the eye: each
// call makes it 0.3 x (offset + way of the eye since the last call). At an even speed that is
// 0.43 x the way per call: 0.43 m at 30 m/s on the console, and 0.21 m at 60 frames per second.
constexpr std::uint32_t kOffset = 0x10139A00, kPlace = 0x101399F0, kPlaceValid = 0x10139A10, kView = 0x10139A14, kDamping = 0x1006225C;
struct Eye {
    float offset[3], place[3];
};
Eye eye_now() {
    Eye eye{};
    for (std::uint32_t i = 0; i < 3; ++i) {
        eye.offset[i] = race_clock::read_float(kOffset + 4 * i);
        eye.place[i] = race_clock::read_float(kPlace + 4 * i);
    }
    return eye;
}
// After a call that moved the eye: the offset for the time of the frame.
void follow(const Eye& before, bool valid) {
    const double frames = race_frames();
    const Eye after = eye_now();
    if (frames == 1.0 || frames <= 0.0 || !std::memcmp(&before, &after, sizeof after)) return;
    const double damping = race_clock::read_float(kDamping), kept = std::pow(damping, frames);
    for (std::uint32_t i = 0; i < 3; ++i) {
        const double way = valid ? (static_cast<double>(after.place[i]) - before.place[i]) / frames : 0.0;
        race_clock::write_float(kOffset + 4 * i, static_cast<float>(kept * before.offset[i] + (1.0 - kept) * damping / (1.0 - damping) * way));
    }
}

void fixed_camera(ppu_context* context) {
    if (!enabled()) return game_original_fixed_camera(context);
    const Eye before = eye_now();
    const bool valid = vm_read8(kPlaceValid) != 0;
    const std::uint32_t view = vm_read32(kView);
    run(context, game_original_fixed_camera);
    // A look back or to the side is another view: the game starts the offset anew.
    if (vm_read32(kView) == view) follow(before, valid);
}
}  // namespace

// The vehicle is the first argument of UpdateCameraVehicle after `this`, and the second one of UpdateFixedCamera.
void motorstorm_vehicle_camera(ppu_context* context) {
    camera_log::around("vehicle", static_cast<std::uint32_t>(context->gpr[4]), [&] { run(context, game_original_vehicle_camera); });
}

void motorstorm_fixed_camera(ppu_context* context) {
    camera_log::around("fixed", static_cast<std::uint32_t>(context->gpr[5]), [&] { fixed_camera(context); });
}
