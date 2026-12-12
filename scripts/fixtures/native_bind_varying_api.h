#pragma once
// Authored stand-in for the part of the generated ppu_recomp.h and of the fast
// memory API that src/motorstorm/bind_varying.cpp reads. The file contains no
// guest code. scripts/check_native_bind_varying.py compiles the adapter with it
// and with scripts/fixtures/native_bind_varying.cpp. The compiler command line
// sets PPU_FM4 for the build before the lean gate.
#include <cstddef>
#include <cstdint>
#if defined(_MSC_VER) && !defined(__clang__)
#include <intrin.h>
#endif

#ifndef PPU_FM4
#define PPU_FM4 1
#endif
#ifndef PPU_FM_PAGE_SHIFT
#define PPU_FM_PAGE_SHIFT 12
#endif
#ifndef PPU_FM_COH_LINE_SHIFT
#define PPU_FM_COH_LINE_SHIFT 7
#endif
#ifndef PPU_THREAD_LOCAL
#  ifdef _MSC_VER
#    define PPU_THREAD_LOCAL __declspec(thread)
#  else
#    define PPU_THREAD_LOCAL __thread
#  endif
#endif

/* The page bytes and the kinds of ppu_fastmem.h. */
#define PPU_FM_PAGES (1u << (32 - PPU_FM_PAGE_SHIFT))
#define PPU_FM_COH_BITMAP_BYTES (1u << ((32 - PPU_FM_COH_LINE_SHIFT) - 3))
#define PPU_FM_K_READ 0x08u
#define PPU_FM_K_WRITE 0x10u
#if PPU_FM4 || defined(MOTORSTORM_BIND_VARYING_HARNESS_DEFS)
#define PPU_FM_K_SLOW_R 0x01u
#define PPU_FM_K_SLOW_W 0x02u
#define PPU_FM_K_SYNC 0x20u
#define PPU_FM_K_ALIAS 0x40u
#define PPU_FM_K_COH 0x80u
#endif
#define PPU_FM_ALIAS_DELTA 0x05000000u

typedef union {
    uint8_t  b[16];
    uint16_t h[8];
    uint32_t w[4];
    uint64_t d[2];
    float    f[4];
} ppu_vr;

typedef struct ppu_context {
    uint64_t gpr[32];
    double   fpr[32];
#ifdef _MSC_VER
    __declspec(align(16)) ppu_vr vr[32];
#else
    ppu_vr   vr[32] __attribute__((aligned(16)));
#endif
    uint32_t cr;
    uint64_t lr;
    uint64_t ctr;
    uint32_t xer;
    uint32_t fpscr;
    uint32_t vscr;
    uint64_t cia;
    uint64_t thread_id;
    uint64_t reserve_addr;
    uint64_t reserve_value;
    int      reserve_valid;
} ppu_context;

extern "C" {
extern uint8_t* vm_base;
extern uint32_t ppu_vm_size;
extern volatile uint32_t ppu_fm_slow;
extern volatile uint32_t ppu_fm_spin_det;
extern unsigned char ppu_fm_kind[PPU_FM_PAGES];
extern volatile int g_spu_coh_armed;
extern unsigned char g_spu_coh_bitmap[PPU_FM_COH_BITMAP_BYTES];
/* The lean gate of the fixture, in native_bind_varying.cpp: the page byte
 * selects the inline path, the alias path or the route of the fixture. */
uint8_t ppu_fm_read8(uint64_t address);
uint32_t ppu_fm_read32(uint64_t address);
void ppu_fm_write8(uint64_t address, uint8_t value);
void ppu_fm_write32(uint64_t address, uint32_t value);
}

/* Same text as spu_coh_bitmap_test. The caller tests g_spu_coh_armed first. */
static __inline int spu_coh_bitmap_test(uint32_t addr)
{
    uint32_t line = addr >> PPU_FM_COH_LINE_SHIFT;
    return (g_spu_coh_bitmap[line >> 3] >> (line & 7)) & 1u;
}

#if PPU_FM4
/* The page byte of the lean gate: a volatile acquire load. */
static __inline unsigned char ppu_fm_page(uint32_t index)
{
#if defined(_MSC_VER) && !defined(__clang__)
    return (unsigned char)_InterlockedCompareExchange8((volatile char*)&ppu_fm_kind[index], 0, 0);
#else
    return __atomic_load_n((const volatile unsigned char*)&ppu_fm_kind[index], __ATOMIC_ACQUIRE);
#endif
}
#endif
