// MS_CAMERA_SHAKE_TIME=1: the camera shakes at the speed of the console.
//
// CameraShake::Update (0x1DDF7C) runs once per frame and has no time in it. Each call
// moves four phases by a fixed angle, takes 0.3 of the way from the strength to the
// impact, and lets the impact and the daze of a crash decay. At 60 frames per second the
// camera shakes twice as fast as on the console, and for half as long.
//
// The hook gives each of these numbers the change that the last step of the race holds
// (race_clock.h). A step of 1/30 s runs the game function as it is, so a game at 30
// frames per second does what it did. The picture shows the last sample of the step of
// the console, and the daze ends at zero where the console ends it. Guest addresses are
// those of the debug ELF.
#include "race_clock.h"
#include <iterator>
#include <limits>

void game_original_camera_shake(ppu_context*);

namespace {
bool enabled() {
    static const bool value = race_clock::correction("MS_CAMERA_SHAKE_TIME");
    return value;
}

// CameraShake: two picture offsets, four phases, their angles and the crash state.
constexpr std::uint32_t kPicture = 0x04, kImpactFlag = 0x50;
constexpr std::uint32_t kPhase = 0x14, kAngle = 0x34, kStrength = 0x44, kImpact = 0x48, kDaze = 0x4C;
constexpr double kKept = 0.7;                   // of the way from the strength to the impact, per call
constexpr std::uint32_t kFade = 0x10062060;     // g_impactDamping: 0.85 of the impact stays, per call
constexpr std::uint32_t kDrop = 0x1006205C;     // g_groggynessDecay: 0.8 of the daze goes, per call
}  // namespace

void motorstorm_camera_shake(ppu_context* context) {
    using race_clock::read_float;
    using race_clock::write_float;
    // T1 already includes slow motion. Limit the count after conversion to console frames.
    constexpr double maxFrames = race_clock::kLongest / race_clock::kFrame;
    const double frames = enabled() ? std::min(race_clock::frames(), maxFrames) : 1.0;
    if (frames == 1.0) {
        game_original_camera_shake(context);
        return;
    }
    const auto self = static_cast<std::uint32_t>(context->gpr[3]);
    if (frames == 0.0) {
        // Keep the original call and its register results. Restore the last picture
        // and the shake state as bits. Adding one drop can round away a small daze.
        constexpr std::uint32_t fields[] = {kPicture, kPicture + 4, kPhase, kPhase + 4,
                                            kPhase + 8, kPhase + 12, kStrength, kImpact, kDaze};
        std::uint32_t saved[std::size(fields)];
        for (std::size_t i = 0; i < std::size(fields); ++i) saved[i] = vm_read32(self + fields[i]);
        const auto flag = vm_read8(self + kImpactFlag);
        game_original_camera_shake(context);
        for (std::size_t i = 0; i < std::size(fields); ++i) {
            const auto address = self + fields[i];
            if (vm_read32(address) != saved[i]) vm_write32(address, saved[i]);
        }
        if (vm_read8(self + kImpactFlag) != flag) vm_write8(self + kImpactFlag, flag);
        return;
    }
    float phase[4], shown[4];
    for (std::uint32_t i = 0; i < 4; ++i) phase[i] = read_float(self + kPhase + 4 * i);
    const double strength = read_float(self + kStrength), impact = read_float(self + kImpact), daze = read_float(self + kDaze);
    // The strength follows an impact that fades: after n calls of the game it holds
    // kKept^n of itself and the sum of n parts of the impact. That sum has a closed form
    // for any n. The function moves the strength first and then shakes with it, so it gets
    // the strength that makes its result the one for this step.
    const double fade = read_float(kFade), kept = std::pow(kKept, frames);
    const double wanted = strength * kept + impact * (1.0 - kKept) * (std::pow(fade, frames) - kept) / (fade - kKept);
    const auto given = static_cast<float>((wanted - (1.0 - kKept) * impact) / kKept);
    write_float(self + kStrength, given);
    // The offsets of the picture are the waves at the phases as the function reads them,
    // and the function stores each phase one angle on. So the phases start one angle
    // before the ones the step stores: the picture is the last sample of the step.
    for (std::uint32_t i = 0; i < 4; ++i) {
        shown[i] = static_cast<float>(phase[i] + (frames - 1.0) * read_float(self + kAngle + 4 * i));
        write_float(self + kPhase + 4 * i, shown[i]);
    }
    // The function takes a fixed amount from the daze and stops at zero. A part of a step
    // takes the same part of the amount: the daze starts by the rest of the amount higher,
    // and the function stops at zero where the console stops. The start value is rounded
    // down, so that no rest of the daze stays above zero at the end.
    const double drop = read_float(kDrop);
    const double ahead = std::max(0.0, daze + (1.0 - frames) * drop);
    auto given_daze = static_cast<float>(ahead);
    if (given_daze > ahead) given_daze = std::nextafter(given_daze, 0.0f);
    if (given_daze > drop) {
        // Use the time left before rounding the guest float down. At the one-microsecond
        // boundary the two terms can nearly cancel. Allow for double rounding in the
        // clock conversion and arithmetic at the scale of the larger term, the daze.
        const double remaining = daze - frames * drop;
        const double roundoff = 8.0 * std::numeric_limits<double>::epsilon() * daze;
        const double one_us = 1e-6 * drop / race_clock::frame_now();
        if (remaining + roundoff < one_us) {
            // The previous step may have rounded its start down before the game took
            // one drop. Allow for that loss only if the subtraction gives this daze.
            // The next float is the first start that would not round down to this one.
            const auto prior = static_cast<float>(daze + drop);
            const double upper = std::nextafter(prior, std::numeric_limits<float>::infinity());
            const double prior_loss = upper - (daze + drop);
            if (prior - static_cast<float>(drop) != daze || remaining + roundoff + prior_loss <= one_us)
                given_daze = static_cast<float>(drop);
        }
    }
    write_float(self + kDaze, given_daze);
    game_original_camera_shake(context);
    // A camera without a vehicle returns before it reads the strength or moves a phase.
    // Then nothing of the object changed, and the numbers go back to what they were.
    const double impact_after = read_float(self + kImpact);
    bool ran = impact_after != impact || read_float(self + kStrength) != given || read_float(self + kDaze) != given_daze;
    for (std::uint32_t i = 0; i < 4; ++i) ran = ran || read_float(self + kPhase + 4 * i) != shown[i];
    if (!ran) {
        write_float(self + kStrength, static_cast<float>(strength));
        write_float(self + kDaze, static_cast<float>(daze));
        for (std::uint32_t i = 0; i < 4; ++i) write_float(self + kPhase + 4 * i, phase[i]);
        return;
    }
    // The function moved each phase by one angle. The step moves it by its frames of the console.
    for (std::uint32_t i = 0; i < 4; ++i)
        if (read_float(self + kPhase + 4 * i) != shown[i])
            write_float(self + kPhase + 4 * i, static_cast<float>(phase[i] + frames * read_float(self + kAngle + 4 * i)));
    if (impact > 0 && impact_after > 0) write_float(self + kImpact, static_cast<float>(impact * std::pow(impact_after / impact, frames)));
}
