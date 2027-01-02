// The title's own program format, "SHO" 8, all offsets from its start:
//   +0x04 u32 kind, 0 = vertex program, 1 = fragment program
//   +0x0E u16 number of samplers
//   +0x14 u16 offset of the samplers, 8 bytes each: u32 name hash, u16 0, u16 texture unit
//   +0x16 u16 offset of the GPU part: u32 microcode bytes, u32 input mask, u32 shader control,
//         u32 0, u32 offset of the microcode from the GPU part
//         of a vertex program: u16 instructions, u16 first store slot, u32 registers, u32 input mask,
//         u32 output mask, u16 end and u16 offset of the microcode from the GPU part
#pragma once
#include <cstddef>
#include <cstdint>
#include <cstring>

namespace shader_blob {
enum : std::uint32_t { kMagic = 0x53484F08, kVertex = 0, kFragment = 1, kHeaderBytes = 0x18, kGpuBytes = 0x14 };

inline std::uint32_t be16(const std::uint8_t* p) { return std::uint32_t(p[0]) << 8 | p[1]; }
inline std::uint32_t be32(const std::uint8_t* p) { return be16(p) << 16 | be16(p + 2); }

// The next mark that starts before `last`, or null. `end` is the end of the bytes.
inline const std::uint8_t* next(const std::uint8_t* p, const std::uint8_t* last, const std::uint8_t* end) {
    while (p < last && (p = static_cast<const std::uint8_t*>(std::memchr(p, kMagic >> 24, static_cast<std::size_t>(last - p)))) != nullptr) {
        if (end - p >= 4 && be32(p) == kMagic) return p;
        ++p;
    }
    return nullptr;
}

// The bytes of the program at p, or 0 when there is none that ends within `left` bytes.
inline std::uint32_t size(const std::uint8_t* p, std::size_t left) {
    if (left < kHeaderBytes || be32(p) != kMagic) return 0;
    const std::uint32_t kind = be32(p + 4), gpu = be16(p + 0x16);
    if (gpu < kHeaderBytes || gpu > left || left - gpu < kGpuBytes) return 0;
    std::uint64_t end = 0;                    // of the microcode, from the GPU part
    if (kind == kVertex) {
        end = be16(p + gpu + 16);
        const std::uint32_t bytes = 16 * be16(p + gpu);
        if (!bytes || be16(p + gpu + 18) + bytes != end) return 0;
    } else if (kind == kFragment) {
        const std::uint32_t bytes = be32(p + gpu), ucode = be32(p + gpu + 16);
        if (bytes < 16 || bytes % 16 || ucode < kGpuBytes) return 0;
        end = std::uint64_t(ucode) + bytes;
    } else {
        return 0;
    }
    return end <= left - gpu ? static_cast<std::uint32_t>(gpu + end) : 0;
}
}  // namespace shader_blob
