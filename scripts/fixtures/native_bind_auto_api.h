#pragma once
// Authored stand-in for the generated ppu_recomp.h as far as
// src/motorstorm/bind_auto.cpp and the lifted reference code of
// scripts/check_native_bind_auto.py read it. The file contains no guest code.
// The fast memory API is the real header of the vendor tree. The compiler
// command line sets PPU_FM4 and MOTORSTORM_BIND_AUTO_FIXTURE.
#include <cstdint>

typedef union {
    std::uint8_t  b[16];
    std::uint16_t h[8];
    std::uint32_t w[4];
    std::uint64_t d[2];
    float         f[4];
} ppu_vr;

typedef struct ppu_context {
    std::uint64_t gpr[32];
    double   fpr[32];
#ifdef _MSC_VER
    __declspec(align(16)) ppu_vr vr[32];
#else
    ppu_vr   vr[32] __attribute__((aligned(16)));
#endif
    std::uint32_t cr;
    std::uint64_t lr;
    std::uint64_t ctr;
    std::uint32_t xer;
    std::uint32_t fpscr;
    std::uint32_t vscr;
    std::uint64_t cia;
    std::uint64_t thread_id;
    std::uint64_t reserve_addr;
    std::uint64_t reserve_value;
    int      reserve_valid;
} ppu_context;

#ifndef PPU_THREAD_LOCAL
#  ifdef _MSC_VER
#    define PPU_THREAD_LOCAL __declspec(thread)
#  else
#    define PPU_THREAD_LOCAL __thread
#  endif
#endif

#include "ps3emu/ppu_fastmem.h"
#ifndef PPU_FASTMEM_NO_RENAME
#  define vm_read8   ppu_fm_read8
#  define vm_read16  ppu_fm_read16
#  define vm_read32  ppu_fm_read32
#  define vm_read64  ppu_fm_read64
#  define vm_write8  ppu_fm_write8
#  define vm_write16 ppu_fm_write16
#  define vm_write32 ppu_fm_write32
#  define vm_write64 ppu_fm_write64
#endif

extern "C" PPU_THREAD_LOCAL void (*g_trampoline_fn)(void*);
extern "C" void ps3_indirect_call(ppu_context* ctx);

/* The lifted entry of the binding, the native entry and the lifted callees
 * with side effects. */
void game_original_bind_auto(ppu_context* ctx);
void native_bind_auto(ppu_context* ctx);
void func_00C87D3C(ppu_context* ctx);
void func_007B868C(ppu_context* ctx);
void func_007B85FC(ppu_context* ctx);
void func_00010E94(ppu_context* ctx);

/* Direct entries of the ported functions and of the lifted bodies. The
 * registers r3..r8, r11 and r2 are the entry registers of the lifted
 * functions. */
void native_native_bind(ppu_context* ctx);
void native_set_parameter(ppu_context* ctx);
void native_set_vector(ppu_context* ctx);
void native_set_matrix(ppu_context* ctx);
void native_set_vertex(ppu_context* ctx);
void native_set_fragment(ppu_context* ctx);
void game_original_native_bind(ppu_context* ctx);
void game_original_set_parameter(ppu_context* ctx);
void game_original_set_vector(ppu_context* ctx);
void game_original_set_matrix(ppu_context* ctx);
void game_original_set_vertex(ppu_context* ctx);
void game_original_set_fragment(ppu_context* ctx);

/* The fixture records the entry of each ported function with the registers of
 * the lifted entry: r1, lr, then the arguments. */
extern bool g_bind_auto_trace_on;
void bind_auto_trace(int id, const ppu_context* ctx, const std::uint64_t* args, int n,
                     const std::uint32_t* host_words = nullptr);

/* Shadow register comparator exposed to the fixture self-test. */
bool native_bind_auto_contract_equal(const ppu_context* native, const ppu_context* lifted, const char** field);

/* Memory policy of one 4 KiB page of the shadow. False: the shadow refuses
 * the page and the lifted body runs. */
bool native_bind_auto_plain_page(std::uint32_t base);
