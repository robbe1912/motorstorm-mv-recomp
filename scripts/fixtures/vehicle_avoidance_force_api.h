#pragma once
// Authored stand-in for the part of the generated ppu_recomp.h and of the fast
// memory API that src/motorstorm/vehicle_avoidance_force.cpp and the lifted
// bodies of the fixture read. The file holds no guest code. The compiler
// command line sets PPU_FM4.
#include <cstdint>
#include <cstring>
#if defined(_MSC_VER) && !defined(__clang__)
#include <intrin.h>
#endif

#ifndef PPU_FM4
#define PPU_FM4 1
#endif

using std::int16_t;
using std::int32_t;
using std::int64_t;
using std::uint8_t;
using std::uint16_t;
using std::uint32_t;
using std::uint64_t;

#ifdef _MSC_VER
typedef __declspec(align(16)) union u128 {
    std::uint8_t bytes[16];
    std::uint64_t q[2];
} u128;
#else
typedef union __attribute__((aligned(16))) u128 {
    std::uint8_t bytes[16];
    std::uint64_t q[2];
} u128;
#endif

struct ppu_context {
    std::uint64_t gpr[32];
    double fpr[32];
    u128 vr[32];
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
    int reserve_valid;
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

#ifdef _MSC_VER
#define PPU_THREAD_LOCAL __declspec(thread)
#else
#define PPU_THREAD_LOCAL __thread
#endif
extern "C" PPU_THREAD_LOCAL void (*g_trampoline_fn)(void*);

inline std::uint32_t fixture_bswap32(std::uint32_t x) {
#if defined(_MSC_VER) && !defined(__clang__)
    return _byteswap_ulong(x);
#else
    return __builtin_bswap32(x);
#endif
}

inline std::uint64_t fixture_bswap64(std::uint64_t x) {
#if defined(_MSC_VER) && !defined(__clang__)
    return _byteswap_uint64(x);
#else
    return __builtin_bswap64(x);
#endif
}

// The lifted scalar helpers of the real build read and write the big-endian
// guest memory below vm_base. The fixture defines them.
std::uint8_t vm_read8(std::uint64_t address);
std::uint32_t vm_read32(std::uint64_t address);
std::uint64_t vm_read64(std::uint64_t address);
void vm_write32(std::uint64_t address, std::uint32_t val);
void vm_write64(std::uint64_t address, std::uint64_t val);

// The trampoline drain of the generated translation units.
#define DRAIN_TRAMPOLINE(ctx) do { while (g_trampoline_fn) { void(*_tf)(void*) = g_trampoline_fn; g_trampoline_fn = 0; _tf((void*)(ctx)); } } while (0)
