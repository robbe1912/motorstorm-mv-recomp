/* Benchmark of scripts/check_spu_kernel_direct.py: the store and the call frame of the SPU kernels
   before they ran directly, against the store and the frame of now.

   The check builds this file with direct_store.h, which holds the store of vehicle_update.c.
   Before the change, each store of a kernel saved one 4 KB page of the local store before the
   first store into that page. A kernel call started with an empty set of saved pages. The call
   frame before the change held the 128 registers: the entry cleared the state, copied the
   registers in, ran the kernel, and copied the registers out.

   Usage: spu_kernel_direct_bench
   Output: one BENCH line per measurement: the round, the case, the side, and the nanoseconds of
   one call. */
#include "spu_context.h"
#include "vehicle_update.h"
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#if defined(_WIN32)
#include <windows.h>
#else
#include <time.h>
#endif

#if defined(_WIN32)
static uint64_t now(void) {
    LARGE_INTEGER t, f;
    QueryPerformanceCounter(&t);
    QueryPerformanceFrequency(&f);
    return (uint64_t)(t.QuadPart / f.QuadPart) * 1000000000ull +
           (uint64_t)(t.QuadPart % f.QuadPart) * 1000000000ull / (uint64_t)f.QuadPart;
}
#else
static uint64_t now(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (uint64_t)t.tv_sec * 1000000000ull + (uint64_t)t.tv_nsec;
}
#endif

/* The fields of the kernel state that a store reads. */
typedef struct { u128* gpr; uint8_t* ls; uint8_t* saved; uint64_t dirty; } StoreState;

/* The store of the kernels before the change: copy on write, one 4 KB page per first store. */
static inline void cow_write(StoreState* s, uint32_t lsa, u128 v) {
    const uint32_t offset = lsa & 0x3ffffu & ~0xfu;
    if (s->saved && !(s->dirty & (1ull << (offset >> 12)))) {
        s->dirty |= 1ull << (offset >> 12);
        memcpy(s->saved + (offset & ~0xfffu), s->ls + (offset & ~0xfffu), 0x1000u);
    }
    spu_ls_store16(s->ls + offset, v);
}

/* The store of the kernels now. */
#include "direct_store.h"

/* The state of the kernel before the change held the registers. */
typedef struct {
    u128 gpr[128]; uint8_t* ls; uint32_t pc; uint32_t bail_pc; uint8_t* saved; uint64_t dirty;
    const spu_context* ctx;
} OldState;

static uint8_t store[0x40000], saved[0x40000];
static spu_context context;
static uint32_t addresses[1024];
static uint64_t sink;

/* The kernels of the frame benchmark do no work: the frame is what is measured. The compiler
   does not inline them, so it cannot remove a copy of the frame. */
#if defined(_WIN32)
#define NOINLINE __declspec(noinline)
#else
#define NOINLINE __attribute__((noinline))
#endif
static NOINLINE int nothing_old(OldState* s) { s->pc = s->gpr[0]._u32[0]; return 1; }
static NOINLINE int nothing_new(MotorstormVehicleState* s) { s->pc = s->gpr[0]._u32[0]; return 1; }

/* The call frame before the change. */
static int old_frame(void) {
    OldState state;
    memset(&state, 0, sizeof state);
    state.ctx = &context;
    state.ls = context.ls;
    state.saved = saved;
    memcpy(state.gpr, context.gpr, sizeof state.gpr);
    const int done = nothing_old(&state);
    if (done) memcpy(context.gpr, state.gpr, sizeof context.gpr);
    return done;
}

/* The call frame now: the state points at the registers and the local store of the context. */
static int new_frame(void) {
    MotorstormVehicleState state;
    memset(&state, 0, sizeof state);
    state.gpr = context.gpr;
    state.ls = context.ls;
    state.ctx = &context;
    const int done = nothing_new(&state);
    if (done) context.pc = state.gpr[0]._u32[0];
    return done;
}

/* `calls` calls with `count` stores each. The addresses walk over `pages` pages of the local
   store. Each call starts with an empty set of saved pages. Returns the nanoseconds. */
static uint64_t store_time(unsigned pages, unsigned count, int direct, uint64_t calls) {
    StoreState s;
    uint64_t c, i, sum = 0;
    unsigned n;
    for (n = 0; n < count; ++n) addresses[n] = (n % pages) * 0x1000u + (n / pages) * 16u;
    memset(store, 0, sizeof store);
    s.gpr = context.gpr;
    s.ls = store;
    s.saved = saved;
    const uint64_t t0 = now();
    for (c = 0; c < calls; ++c) {
        s.dirty = 0;
        for (i = 0; i < count; ++i) {
            if (direct) direct_write(&s, addresses[i], context.gpr[i & 127]);
            else cow_write(&s, addresses[i], context.gpr[i & 127]);
        }
    }
    const uint64_t t1 = now();
    for (i = 0; i < sizeof store; i += 4096) sum += store[i] + store[i + 1] + store[i + 15];
    sink = sum;
    return t1 - t0;
}

static uint64_t frame_time(int direct, uint64_t calls) {
    uint64_t c, sum = 0;
    const uint64_t t0 = now();
    for (c = 0; c < calls; ++c) sum += (uint64_t)(direct ? new_frame() : old_frame());
    const uint64_t t1 = now();
    sink = sum;
    return t1 - t0;
}

/* One measurement of at least 40 ms: the nanoseconds of one call. frame: the case of the call
   frame. */
static double measure(int frame, unsigned pages, unsigned count, int direct) {
    uint64_t calls = 1000;
    uint64_t t = frame ? frame_time(direct, calls) : store_time(pages, count, direct, calls);
    if (t < 40000000ull) calls = calls * 40000000ull / (t ? t : 1);
    if (calls > 100000000ull) calls = 100000000ull;
    t = frame ? frame_time(direct, calls) : store_time(pages, count, direct, calls);
    return (double)t / (double)calls;
}

/* The two stores write the same bytes, and the saved page holds the bytes from before the store. */
static uint8_t expected[0x40000];

static unsigned stores_differ(void) {
    StoreState s;
    uint32_t a;
    unsigned different = 0;
    s.gpr = context.gpr;
    s.ls = store;
    s.saved = saved;
    for (a = 0x1000; a < 0x31000; a += 0x1000) {
        const u128 value = context.gpr[a & 127];
        memset(expected, 0x5A, sizeof expected);
        spu_ls_store16(expected + (a & 0x3ffffu & ~0xfu), value);
        memset(store, 0x5A, sizeof store);
        memset(saved, 0, sizeof saved);
        s.dirty = 0;
        cow_write(&s, a, value);
        different += memcmp(store, expected, sizeof store) != 0;
        different += saved[a & ~0xfffu] != 0x5A || saved[(a & ~0xfffu) + 0xfffu] != 0x5A;
        memset(store, 0x5A, sizeof store);
        direct_write(&s, a, value);
        different += memcmp(store, expected, sizeof store) != 0;
    }
    return different;
}

int main(void) {
    /* pages and stores of a call */
    static const unsigned cases[3][2] = {{48, 48}, {8, 384}, {1, 48}};
    static const char* const names[4] = {"48 pages, 48 stores", "8 pages, 384 stores", "1 page, 48 stores",
                                         "call frame"};
    unsigned round, i, side;
    for (i = 0; i < 128; ++i) context.gpr[i]._u32[0] = i + 1, context.gpr[i]._u32[1] = i * 7u + 3u;
    const unsigned different = stores_differ();
    printf("STORES different=%u\n", different);
    for (round = 0; round < 9; ++round) {
        for (i = 0; i < 4; ++i) {
            for (side = 0; side < 2; ++side) {
                /* An odd round measures the direct side first. */
                const int direct = (int)((side + round) & 1u);
                const double ns = measure(i == 3, cases[i][0], cases[i][1], direct);
                printf("BENCH round=%u case=%s side=%s ns=%.3f\n", round + 1, names[i],
                       direct ? "direct" : "cow", ns);
            }
        }
    }
    printf("SINK %llu\n", (unsigned long long)sink);
    return different != 0;
}
