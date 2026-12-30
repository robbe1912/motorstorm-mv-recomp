#pragma once
// The step of the main game timer T1 at one physics step per frame.
//
// HavokUpdate 0x4F0BF0 makes one step per frame with the step of T1. The
// measured step is the time of the frame before, so it changes from frame to
// frame with each change of the host's frame time. Two things then go wrong:
//
// - A frame moves the world by the time of another frame: the picture jumps.
// - The rider's body gets a velocity command per frame: its distance to the
//   seat divided by the step of this frame (applyKeyFrame 0x9A4D3C). The next
//   Havok step applies it for the time of the next frame. At 50 m/s a
//   difference of 2 ms puts the body 0.1 m off, and the command that brings it
//   back is a jolt.
//
// MS_STEP_SMOOTH=1 gives T1 an even step: the mean time of a frame, plus a
// small part of the distance to the wall clock. The game keeps the time of the
// wall clock, and two steps in a row differ by little.
#include <algorithm>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <stdexcept>
#include <string>

namespace step_smooth {
inline bool readSwitch(const char* name) {
    const char* mode = std::getenv(name);
    if (mode && std::strcmp(mode, "0") && std::strcmp(mode, "1"))
        throw std::runtime_error(std::string(name) + " must be 0 or 1");
    return mode && !std::strcmp(mode, "1");
}

// MS_SHORT_STEPS=1 turns on each correction for one physics step per frame that
// has no value of its own, but not the three for the forces on a vehicle
// (docs/OPERATIONS.md).
inline bool readCorrection(const char* name) { return std::getenv(name) ? readSwitch(name) : readSwitch("MS_SHORT_STEPS"); }

inline bool enabled() {
    static const bool value = readCorrection("MS_STEP_SMOOTH");
    return value;
}

struct Smoother {
    static constexpr double weight = 0.1;      // of a new frame time in the mean
    static constexpr double pull = 0.05;       // part of the distance that one frame takes back
    static constexpr double most = 0.15;       // largest correction, as a part of the mean
    static constexpr double longest = 50847.0; // HavokUpdate cuts a longer step
    static constexpr double farthest = 100000.0; // a longer distance is dropped time

    double meanUs = 0; // the mean time of a frame
    double behindUs = 0; // the wall time that the steps did not take yet

    // The step after a frame of `frameUs`.
    std::int64_t next(std::int64_t frameUs) {
        const double frame = std::clamp(static_cast<double>(frameUs), 0.0, longest);
        meanUs = meanUs > 0 ? meanUs + weight * (frame - meanUs) : frame;
        behindUs = std::clamp(behindUs + frame, -farthest, farthest);
        const double limit = most * meanUs;
        // The mean step comes off first: the pull acts on what then remains.
        const double step = meanUs + std::clamp(pull * (behindUs - meanUs), -limit, limit);
        const auto whole = static_cast<std::int64_t>(step + 0.5);
        behindUs -= static_cast<double>(whole);
        return whole;
    }

    // A pause takes no game time. The mean stays: the first step after the
    // pause has the length of the last one before it.
    std::int64_t hold() const { return static_cast<std::int64_t>(meanUs + 0.5); }
};
} // namespace step_smooth
