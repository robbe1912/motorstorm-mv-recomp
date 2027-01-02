/* What src/motorstorm/text_numbers.cpp uses of the lifted program: a big-endian guest memory of 64 KB. */
#pragma once
#include <cstdint>
#include <cstdlib>
struct ppu_context { std::uint64_t gpr[32]; };
inline constexpr std::uint32_t GUEST = 0x100000u, GUEST_BYTES = 0x10000u;
extern std::uint8_t guest[GUEST_BYTES];
inline std::uint8_t* at(std::uint32_t ea, std::uint32_t n) { if (ea < GUEST || ea - GUEST > GUEST_BYTES - n) std::abort(); return guest + (ea - GUEST); }
inline std::uint8_t vm_read8(std::uint32_t ea) { return *at(ea, 1); }
inline std::uint32_t vm_read32(std::uint32_t ea) { const std::uint8_t* p = at(ea, 4); return std::uint32_t(p[0]) << 24 | std::uint32_t(p[1]) << 16 | std::uint32_t(p[2]) << 8 | p[3]; }
inline void vm_write32(std::uint32_t ea, std::uint32_t v) { std::uint8_t* p = at(ea, 4); p[0] = std::uint8_t(v >> 24); p[1] = std::uint8_t(v >> 16); p[2] = std::uint8_t(v >> 8); p[3] = std::uint8_t(v); }
