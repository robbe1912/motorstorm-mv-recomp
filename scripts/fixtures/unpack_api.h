/* What src/motorstorm/unpack.cpp uses of the lifted program: a guest memory of 2 MB from GUEST on. */
#pragma once
#include <cstdint>
#include <cstdlib>
struct ppu_context { std::uint64_t gpr[32]; };
inline constexpr std::uint32_t GUEST = 0x100000u, GUEST_BYTES = 0x200000u;
extern "C" std::uint8_t* vm_base;
#define PPU_FM4 0
#define PPU_FM_PAGE_SHIFT 12
#define PPU_FM_COH_LINE_SHIFT 7
extern int ppu_fm_slow, ppu_fm_spin_det, g_spu_coh_armed;
extern std::uint64_t ppu_vm_size;
extern std::uint8_t ppu_fm_kind[1u << 20];
bool spu_coh_bitmap_test(std::uint32_t ea);
void vm_cpu_read_sync(std::uint32_t ea, std::uint32_t bytes);
