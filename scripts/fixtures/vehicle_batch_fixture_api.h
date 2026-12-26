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
#define PPU_FM_K_WRITE 0x08u

/* Bits of a page byte. ppu_fastmem.h has the route, window and owner bits and
   the two page answers only with PPU_FM4. The stand-in keeps that rule, so an
   adapter that uses one of them without a PPU_FM4 guard fails here as it fails
   in the real PPU_FM4=0 build. The values differ from ppu_fastmem.h. No two
   bits share a position. */
#define VB_FIXTURE_K_SLOW_R 0x02u
#define VB_FIXTURE_K_SLOW_W 0x10u
#define VB_FIXTURE_K_ALIAS 0x04u
#define VB_FIXTURE_K_SYNC 0x20u
#define VB_FIXTURE_K_COH 0x40u

#if PPU_FM4
#define PPU_FM_K_SLOW_R VB_FIXTURE_K_SLOW_R
#define PPU_FM_K_SLOW_W VB_FIXTURE_K_SLOW_W
#define PPU_FM_K_ALIAS VB_FIXTURE_K_ALIAS
#define PPU_FM_K_SYNC VB_FIXTURE_K_SYNC
#define PPU_FM_K_COH VB_FIXTURE_K_COH

/* Page byte of one 4 KB page. A plain page of the backing store gives 0 unless
   the fixture set bits. A page of the window [0x45000000, 0x50000000) gives
   VB_FIXTURE_K_ALIAS unless the fixture set other bits. */
unsigned char ppu_fm_page(std::uint32_t page);

/* Alias answer of the window. An EA of the window maps to its primary address
   (EA - 0x44F00000) when the primary page has no route bit of mask. Returns
   false when the EA is outside the window or the primary page has one. */
bool ppu_fm_alias_ea(unsigned int mask, std::uint32_t* ea);
#endif

/* True when the range leaves the backing store of 2 MiB. */
bool ppu_fm_oob(std::uint32_t ea, std::uint32_t len);

#define PPU_FM_LEAN(k, mask) (((k) & (mask)) != 0u)

/* Guest memory accessors. The address is the 32-bit EA. Each accessor serves
   the live guest image, or the reference image while the fixture computes a
   reference with the original functions. A write stores the big-endian value
   and enters the write log of the fixture. */
std::uint8_t vm_read8(std::uint32_t ea);
std::uint32_t vm_read32(std::uint32_t ea);
std::uint64_t vm_read64(std::uint32_t ea);
void vm_write8(std::uint32_t ea, std::uint8_t val);
void vm_write32(std::uint32_t ea, std::uint32_t val);
void vm_write64(std::uint32_t ea, std::uint64_t val);
