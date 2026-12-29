// Stand-in for the generated ppu_recomp.h and for the memory of a race, for the fixtures of the
// modules that use src/motorstorm/race_clock.h. No game data. scripts/race_clock_check.py puts it
// into the build folder as ppu_recomp.h.
#pragma once
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <map>
#include <string>
#include <vector>

struct ppu_context { std::uint64_t gpr[32]; double fpr[32]; std::uint64_t lr; };

// Memory of the game: bytes in the order of the console, one map entry per word that a test uses.
namespace race {
inline std::map<std::uint32_t, std::uint32_t> words;   // by address / 4
inline unsigned stores = 0;
inline std::uint32_t& word(std::uint64_t address) { return words[static_cast<std::uint32_t>(address) / 4]; }
inline float get(std::uint64_t address) { const std::uint32_t bits = word(address); float value; std::memcpy(&value, &bits, 4); return value; }
inline void put(std::uint64_t address, double wide) { const float value = static_cast<float>(wide); std::memcpy(&word(address), &value, 4); }

constexpr std::uint32_t kGlobals = 0x40001E00, kTimeMode = 0x40001D00;
inline void begin(double rate = 1.0) {                  // a race; below 1: the slow motion of a crash
    words.clear();
    word(0x10138E40) = kGlobals;
    word(kGlobals + 0x68) = kTimeMode;
    put(kTimeMode + 0x14, rate);
}
inline void step(std::uint64_t microseconds) { word(kGlobals + 0x60) = static_cast<std::uint32_t>(microseconds >> 32); word(kGlobals + 0x64) = static_cast<std::uint32_t>(microseconds); }

// The frame times of a rate, in seconds.
inline double frame(const std::string& rate, unsigned i) {
    static const double uneven[] = {0.0057, 0.0121, 0.0064, 0.0049, 0.0180, 0.0058, 0.0072};
    return rate == "uneven" ? uneven[i % 7] : 1.0 / std::stod(rate);
}
// Calls `each` for the frames of `seconds` of real time. Steps are whole microseconds of the race.
template <class Each> void run(const std::string& rate, double seconds, double slow, Each each) {
    double time = 0;
    for (unsigned i = 0;; ++i) {
        const auto us = static_cast<std::uint64_t>(1e6 * slow * std::min(frame(rate, i), seconds - time) + 0.5);
        if (us < 20) return;
        time += static_cast<double>(us) * 1e-6 / slow;
        step(us);
        each(i);
    }
}
inline int bad = 0;
}  // namespace race
#define CHECK(x) do { if (!(x)) { std::fprintf(stderr, "FAIL line %d: %s\n", __LINE__, #x); ++race::bad; } } while (0)
inline bool near(double value, double wanted, double part = 1e-3) { return std::fabs(value - wanted) <= part * std::fabs(wanted) + 1e-9; }

inline std::uint8_t vm_read8(std::uint64_t a) { return static_cast<std::uint8_t>(race::word(a) >> (24 - 8 * (a & 3))); }
inline std::uint32_t vm_read32(std::uint64_t a) { return race::word(a); }
inline std::uint64_t vm_read64(std::uint64_t a) { return std::uint64_t(race::word(a)) << 32 | race::word(a + 4); }
inline void vm_write8(std::uint64_t a, std::uint8_t v) { ++race::stores; std::uint32_t& w = race::word(a); const int at = 24 - 8 * int(a & 3); w = (w & ~(0xFFu << at)) | std::uint32_t(v) << at; }
inline void vm_write32(std::uint64_t a, std::uint32_t v) { ++race::stores; race::word(a) = v; }
