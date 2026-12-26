#pragma once
// Authored stand-in for the parts of the generated ppu_recomp.h that src/motorstorm/havok_queue.cpp reads.
// The file contains no guest code. scripts/check_havok_islands.py copies it to its work folder under that name.
#include <cstdint>

struct ppu_context { std::uint64_t gpr[32]; };

extern std::uint8_t memory[0x10000];
inline std::uint16_t vm_read16(std::uint64_t ea) {
    const std::uint8_t* p = memory + (static_cast<std::uint32_t>(ea) & 0xFFFFu);
    return static_cast<std::uint16_t>(p[0] << 8 | p[1]);
}
