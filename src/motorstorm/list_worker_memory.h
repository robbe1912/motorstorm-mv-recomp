/* Guest memory of the list worker (list_worker.cpp), included by the generated
 * copy of the list functions after the prelude of a lifted unit.
 * The generated file sets LIST_WORKER_CODE: its vm_read and vm_write then use the map.
 *
 * One byte per 4 KB guest page: 0 = never used so far, 1 = the worker has its
 * own page, 2 = write the guest page (the command words), 4 = the copy of the
 * page is not ready yet, 8 = read the guest page; the main thread copies it
 * before it changes it (list_worker_share), 16 = as 8, but the renderer marked
 * the page: each load first asks it for the pixels of a surface that lies there
 * (guest_read_sync.h), as the loads of the lifted code do. The first store to a
 * page with 0, 8 or 16 makes the own page. The own pages lie in a second 4 GB
 * reservation at the same offsets, so only the base changes. */
#pragma once
#include <stdint.h>
#include <string.h>
#include "ppu_recomp.h"

struct list_worker_frame {
    ppu_context context; /* first: the lifted code gets a pointer to it */
    uint8_t* pages;
    uint8_t* base[2]; /* [0] guest, [1] own pages */
};
struct list_worker_entry { uint32_t address; void (*function)(ppu_context*); };

void list_worker_claim(ppu_context* ctx, uint32_t page);
void list_worker_use(ppu_context* ctx, uint32_t ea, size_t size);
void list_worker_indirect(ppu_context* ctx);
[[noreturn]] void list_worker_miss(ppu_context* ctx, uint32_t address);

/* A load inside of one page. */
static inline __attribute__((always_inline)) void lw_load_page(ppu_context* ctx, void* to, uint32_t ea, size_t size) {
    const list_worker_frame* f = reinterpret_cast<const list_worker_frame*>(ctx);
    const uint8_t* state = f->pages + (ea >> 12);
    uint8_t s = __atomic_load_n(state, __ATOMIC_RELAXED);
    if (__builtin_expect((s & 15u) == 0, 0)) {
        list_worker_use(ctx, ea, size);
        s = __atomic_load_n(state, __ATOMIC_RELAXED);
    }
    memcpy(to, f->base[s & 1u] + ea, size);
    if (s & 1u) return;
    /* The main thread changes a page after its copy is ready: a value from before that is right. */
    __atomic_thread_fence(__ATOMIC_ACQUIRE);
    if (__builtin_expect(__atomic_load_n(state, __ATOMIC_RELAXED) & 1u, 0)) memcpy(to, f->base[1] + ea, size);
}
/* Two pages can have two places, so a load over their border has two parts. */
static __attribute__((noinline, unused)) void lw_load_parts(ppu_context* ctx, uint8_t* to, uint32_t ea, size_t size) {
    const size_t left = 4096u - (ea & 4095u);
    lw_load_page(ctx, to, ea, left);
    lw_load_page(ctx, to + left, ea + (uint32_t)left, size - left);
}
static inline __attribute__((always_inline)) void lw_load(ppu_context* ctx, void* to, uint32_t ea, size_t size) {
    if (__builtin_expect((ea & 4095u) + size > 4096u, 0)) lw_load_parts(ctx, static_cast<uint8_t*>(to), ea, size);
    else lw_load_page(ctx, to, ea, size);
}
static inline uint8_t* lw_write(ppu_context* ctx, uint32_t ea) {
    list_worker_frame* f = reinterpret_cast<list_worker_frame*>(ctx);
    uint8_t state = f->pages[ea >> 12];
    if (__builtin_expect((state & 3u) == 0, 0)) {
        list_worker_claim(ctx, ea >> 12);
        state = f->pages[ea >> 12];
    }
    return f->base[state & 1u] + ea;
}
static inline void lw_store(ppu_context* ctx, uint32_t ea, const void* from, size_t size) {
    if (__builtin_expect((ea & 4095u) + size > 4096u, 0)) for (uint32_t i = 0; i < size; i++) *lw_write(ctx, ea + i) = static_cast<const uint8_t*>(from)[i];
    else memcpy(lw_write(ctx, ea), from, size);
}
static inline uint8_t lw_read8(ppu_context* c, uint64_t a) { uint8_t v; lw_load(c, &v, (uint32_t)a, 1); return v; }
static inline uint16_t lw_read16(ppu_context* c, uint64_t a) { uint16_t v; lw_load(c, &v, (uint32_t)a, 2); return __builtin_bswap16(v); }
static inline uint32_t lw_read32(ppu_context* c, uint64_t a) { uint32_t v; lw_load(c, &v, (uint32_t)a, 4); return __builtin_bswap32(v); }
static inline uint64_t lw_read64(ppu_context* c, uint64_t a) { uint64_t v; lw_load(c, &v, (uint32_t)a, 8); return __builtin_bswap64(v); }
static inline void lw_write8(ppu_context* c, uint64_t a, uint8_t v) { *lw_write(c, (uint32_t)a) = v; }
static inline void lw_write16(ppu_context* c, uint64_t a, uint16_t v) { v = __builtin_bswap16(v); lw_store(c, (uint32_t)a, &v, 2); }
static inline void lw_write32(ppu_context* c, uint64_t a, uint32_t v) { v = __builtin_bswap32(v); lw_store(c, (uint32_t)a, &v, 4); }
static inline void lw_write64(ppu_context* c, uint64_t a, uint64_t v) { v = __builtin_bswap64(v); lw_store(c, (uint32_t)a, &v, 8); }

#ifdef LIST_WORKER_CODE
#undef vm_read8
#undef vm_read16
#undef vm_read32
#undef vm_read64
#undef vm_write8
#undef vm_write16
#undef vm_write32
#undef vm_write64
#define vm_read8(a) lw_read8(ctx, (a))
#define vm_read16(a) lw_read16(ctx, (a))
#define vm_read32(a) lw_read32(ctx, (a))
#define vm_read64(a) lw_read64(ctx, (a))
#define vm_write8(a, v) lw_write8(ctx, (a), (uint8_t)(v))
#define vm_write16(a, v) lw_write16(ctx, (a), (uint16_t)(v))
#define vm_write32(a, v) lw_write32(ctx, (a), (uint32_t)(v))
#define vm_write64(a, v) lw_write64(ctx, (a), (uint64_t)(v))
#endif
