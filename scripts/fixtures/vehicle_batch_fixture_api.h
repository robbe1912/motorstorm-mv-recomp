#pragma once
// Authored stand-in for the part of the generated ppu_recomp.h and fastmem API
// that src/motorstorm/vehicle_batch_adapter.cpp reads. Contains no guest code.
#include <cstdint>

#ifndef PPU_FM4
#define PPU_FM4 1
#endif

struct ppu_context {
    std::uint64_t gpr[32];
};

extern "C" {
extern std::uint8_t* vm_base;
}

#define PPU_FM_PAGE_SHIFT 12u
#define PPU_FM_PAGE_SIZE (1u << PPU_FM_PAGE_SHIFT)
#define PPU_FM_K_READ 0x01u
#define PPU_FM_K_SLOW_R 0x02u
#define PPU_FM_K_ALIAS 0x04u

unsigned char ppu_fm_page(std::uint32_t page);
bool ppu_fm_oob(std::uint32_t ea, std::uint32_t len);
bool ppu_fm_alias_ea(unsigned int mask, std::uint32_t* ea);

#define PPU_FM_LEAN(k, mask) (((k) & (mask)) != 0u)

std::uint8_t vm_read8(std::uint32_t ea);
std::uint32_t vm_read32(std::uint32_t ea);
std::uint64_t vm_read64(std::uint32_t ea);
