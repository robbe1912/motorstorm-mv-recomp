// MS_RIDER_LEAN_TIME=1: the rider leans at the speed of the console.
//
// Character::UpdateSteerWeights (0x232BDC) runs once per frame and moves the two weights
// of the lean poses by 0.05 of the way to the wanted lean, and by 0.065 on a vehicle with
// a steering wheel or a bar. Without the hook, doubling the frame rate halves
// the time constant for both kinds of vehicle.
//
// The hook gives the weights the change that the last step of the race holds
// (race_clock.h). A step of 1/30 s runs the game function as it is, so a game at 30
// frames per second does what it did. A step without race time keeps the pose as it
// is. Only the pose changes, no force. Guest addresses are those of the debug ELF.
#include "race_clock.h"

void game_original_steer_weights(ppu_context*);

namespace {
bool enabled() {
    static const bool value = race_clock::correction("MS_RIDER_LEAN_TIME");
    return value;
}

// Character: the two weights, and the kind of its vehicle.
constexpr std::uint32_t kLean = 0x32C, kKind = 0x368;
}  // namespace

void motorstorm_steer_weights(ppu_context* context) {
    using race_clock::read_float;
    using race_clock::write_float;
    // A stall counts as at most three console frames, also during a slow-motion crash.
    constexpr double maxFrames = race_clock::kLongest / race_clock::kFrame;
    const double frames = enabled() ? std::min(race_clock::frames(), maxFrames) : 1.0;
    if (frames == 1.0) {
        game_original_steer_weights(context);
        return;
    }
    // A step without race time keeps the pose as it is: the game function does not run.
    // It tests both weights against exact zero to set the byte of the pose, and a second
    // run on the weights that hold the lean leaves a rest in float rounding. That rest
    // can set the byte with no race time.
    if (frames == 0.0) return;
    const auto self = static_cast<std::uint32_t>(context->gpr[3]);
    const double part = vm_read32(self + kKind) == 1 ? 0.065 : 0.05;
    const double kept = std::pow(1.0 - part, frames);
    const ppu_context entry = *context;
    const double before[2] = {read_float(self + kLean), read_float(self + kLean + 4)};
    game_original_steer_weights(context);
    // The first call shows the lean that the game wants. The function gives its result to
    // the animations, so it runs again with the weights that make this result the one for
    // this step.
    for (std::uint32_t i = 0; i < 2; ++i) {
        const double lean = before[i] + (read_float(self + kLean + 4 * i) - before[i]) / part;
        const double wanted = lean + (before[i] - lean) * kept;
        write_float(self + kLean + 4 * i, static_cast<float>((wanted - part * lean) / (1.0 - part)));
    }
    *context = entry;
    game_original_steer_weights(context);
}
