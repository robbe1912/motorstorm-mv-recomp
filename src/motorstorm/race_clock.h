#pragma once
// The last step of the race in frames of the console.
//
// The console drew 30 frames per second, and some code of the game runs once per
// frame and has no time in it. At 60 frames per second such code does in one second
// what the console did in two. A hook that gives it its pace back asks here how many
// frames of the console the last step of the race was long.
//
// T1 is the timer of the race (GlobalVars + 0x50). Its time mode has a rate below 1
// in the slow motion of a crash. A frame of the console held less time of the race
// then, and the code without a time went on once per frame.
//
// Guest addresses are those of the debug ELF.
#include "ppu_recomp.h"
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <stdexcept>
#include <string>

namespace race_clock {
constexpr double kFrame = 1.0 / 30.0;
constexpr double kLongest = 0.1;                     // a stall counts as three frames of the console
constexpr std::uint32_t kGlobalVars = 0x10138E40;    // g_pGlobalVars
constexpr std::uint32_t kStep = 0x60, kMode = 0x68;  // T1: its last step in microseconds, its time mode
constexpr std::uint32_t kRate = 0x14;                // of the time mode

inline float read_float(std::uint32_t address) {
    const std::uint32_t bits = vm_read32(address);
    float value = 0;
    std::memcpy(&value, &bits, sizeof value);
    return value;
}
inline void write_float(std::uint32_t address, float value) {
    std::uint32_t bits = 0;
    std::memcpy(&bits, &value, sizeof bits);
    vm_write32(address, bits);
}

// A switch that is off until it is 1.
inline bool setting(const char* name) {
    const char* const text = std::getenv(name);
    if (text && std::strcmp(text, "0") && std::strcmp(text, "1")) throw std::runtime_error(std::string(name) + " must be 0 or 1");
    return text && *text == '1';
}

// A correction for one physics step per frame: its own switch, or MS_SHORT_STEPS
// when the player sets no switch of its own (docs/OPERATIONS.md).
inline bool correction(const char* name) { return std::getenv(name) ? setting(name) : setting("MS_SHORT_STEPS"); }

// The step of T1, or 0 before the game has its global variables.
inline std::uint32_t step_address() {
    const std::uint32_t globals = vm_read32(kGlobalVars);
    return globals ? globals + kStep : 0;
}

// The time of the race in one frame of the console.
inline double frame_now() {
    const std::uint32_t step = step_address(), mode = step ? vm_read32(step - kStep + kMode) : 0;
    const double rate = mode ? read_float(mode + kRate) : 1.0;
    return kFrame * (rate > 0.01 && rate < 1.0 ? rate : 1.0);
}

// The last step in frames of the console: exactly 1 at 30 frames per second, 0 in a
// pause, and `without` before the game has its global variables.
inline double frames(double without = 1.0) {
    const std::uint32_t address = step_address();
    if (!address) return without;
    const double seconds = std::clamp(static_cast<double>(vm_read64(address)) * 1e-6, 0.0, kLongest);
    const double count = seconds / frame_now();
    return std::fabs(count - 1.0) < 1e-3 ? 1.0 : count;
}
}  // namespace race_clock
