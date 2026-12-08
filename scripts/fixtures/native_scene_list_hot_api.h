#pragma once
#include <cstddef>
#include <cstdint>

#ifndef PPU_FM_PAGE_SHIFT
#define PPU_FM_PAGE_SHIFT 16
#endif
#ifndef PPU_FM_COH_LINE_SHIFT
#define PPU_FM_COH_LINE_SHIFT 7
#endif
#ifndef PPU_FM4
#define PPU_FM4 1
#endif

#ifndef PPU_THREAD_LOCAL
#  ifdef _MSC_VER
#    define PPU_THREAD_LOCAL __declspec(thread)
#  else
#    define PPU_THREAD_LOCAL __thread
#  endif
#endif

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
extern uint64_t ppu_vm_size;
extern uint32_t ppu_fm_slow;
extern int      ppu_fm_spin_det;
extern uint8_t  ppu_fm_kind[65536];
extern int      g_spu_coh_armed;
int spu_coh_bitmap_test(uint32_t ea);
void vm_cpu_read_sync(uint32_t ea, uint32_t size);
}
