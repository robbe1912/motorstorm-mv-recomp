#pragma once
// Authored stand-in for the part of the generated ppu_recomp.h and of the
// fast memory API that src/motorstorm/memory_copy.cpp reads. The file contains
// no guest code. The compiler command line sets PPU_FM4 for the build that
// models the reserved store lines.
#include <cstdint>

#ifndef PPU_FM4
#define PPU_FM4 1
#endif

struct ppu_context {
    std::uint64_t gpr[32];
};

extern std::uint8_t* vm_base;
extern std::uint32_t ppu_vm_size;
extern volatile std::uint32_t ppu_fm_slow;
extern volatile std::uint32_t ppu_fm_spin_det;
extern volatile int g_spu_coh_armed;

#define PPU_FM_PAGE_SHIFT 12
#define PPU_FM_PAGES (1u << (32 - PPU_FM_PAGE_SHIFT))
extern unsigned char ppu_fm_kind[PPU_FM_PAGES];

#define PPU_FM_COH_LINE_SHIFT 7
#define PPU_FM_COH_BITMAP_BYTES (1u << ((32 - PPU_FM_COH_LINE_SHIFT) - 3))
extern unsigned char g_spu_coh_bitmap[PPU_FM_COH_BITMAP_BYTES];

int spu_coh_bitmap_test(std::uint32_t address);
void vm_cpu_read_sync(std::uint32_t address, std::uint32_t bytes);
