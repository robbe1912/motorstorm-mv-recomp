#pragma once
// Authored stand-in for the part of the generated ppu_recomp.h and of the
// fast memory API that src/motorstorm/memory_copy.cpp reads. The file contains
// no guest code. The compiler command line sets PPU_FM4 for the build that
// models the paths before PPU_FM4.
#include <cstdint>

#ifndef PPU_FM3
#define PPU_FM3 1
#endif
#ifndef PPU_FM4
#define PPU_FM4 1
#endif
#if !PPU_FM3
#undef PPU_FM4
#define PPU_FM4 0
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
#define PPU_FM_K_READ  0x08u
#define PPU_FM_K_WRITE 0x10u
#if PPU_FM4
#define PPU_FM_K_SLOW_R 0x01u
#define PPU_FM_K_SLOW_W 0x02u
#define PPU_FM_K_SYNC   0x20u
#define PPU_FM_K_ALIAS  0x40u
#define PPU_FM_K_COH    0x80u
#endif
extern unsigned char ppu_fm_kind[PPU_FM_PAGES];

#define PPU_FM_COH_LINE_SHIFT 7
#define PPU_FM_COH_BITMAP_BYTES (1u << ((32 - PPU_FM_COH_LINE_SHIFT) - 3))
extern unsigned char g_spu_coh_bitmap[PPU_FM_COH_BITMAP_BYTES];

#if PPU_FM3
#define PPU_FM_ALIAS_LO       0x45000000u
#define PPU_FM_ALIAS_HI       0x50000000u
#define PPU_FM_ALIAS_DELTA    0x05000000u
#define PPU_FM_ALIAS_PAGES    ((PPU_FM_ALIAS_HI - PPU_FM_ALIAS_LO) >> PPU_FM_PAGE_SHIFT)
#define PPU_FM_ALIAS_IDENTITY 0u
#define PPU_FM_ALIAS_ALIAS    1u
#define PPU_FM_ALIAS_MIXED    2u
extern volatile unsigned char sysmem_spu_alias_page[PPU_FM_ALIAS_PAGES];

static inline unsigned char ppu_fm_alias_state(std::uint32_t ea) {
    return sysmem_spu_alias_page[(ea - PPU_FM_ALIAS_LO) >> PPU_FM_PAGE_SHIFT];
}
#endif

extern volatile std::uint32_t vm_read_sync_any;
extern volatile unsigned char vm_read_sync_pages[1u << 20];
static inline unsigned char vm_read_sync_page(unsigned index) {
    return vm_read_sync_pages[index];
}

int spu_coh_bitmap_test(std::uint32_t address);
void vm_cpu_read_sync(std::uint32_t address, std::uint32_t bytes);
