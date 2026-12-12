/* Design fixture of the admission cache (lever A of the SPU host diet).
 * scripts/check_spu_host_diet.py compares the cache with spu_native_owned_run_ok.
 * The runtime does not use this header.
 *
 * spu_native_owned_run_ok scans the four resident code slots on each call. The cache
 * holds, for one context, the interval of the pcs around the last pc that filled it,
 * with the answer of the scan for that interval and the generation of the resident
 * lists at the time of the fill.
 *
 * The cache is exact when these rules hold:
 *  - Each write of a resident_code[] entry of any context makes the generation +1.
 *    One counter serves the process. A write on another thread costs one miss and
 *    changes no answer.
 *  - The cache is a field of the context. spu_context_init clears it with the context.
 *  - The cache reads the generation before it scans. A write between that read and the
 *    stamp store leaves a stamp that is older than the generation at the next call: the
 *    cache misses then. One run cannot reach that window. The text audit of
 *    scripts/check_spu_host_diet.py holds the rule.
 *  - A hit needs the same image limit as the fill.
 *
 * These tests stay on each call: the admission word with its effects, and the state of
 * the context (image, LS, range and alignment of the pc, interrupt registers, pending
 * event, stop bit). The answer for a pc without an owner (service scope, policy pass
 * window, kernel home) also comes from the state of the context, so the tail runs on
 * each call.
 *
 * The answer of the scan has two kinds.
 *  - OWNER. An owner contains the pc. The scan gives the validity of that owner. The
 *    interval is the range of that owner without the ranges of the owners in the slots
 *    before it: the scan reaches those owners first.
 *  - NONE. No owner contains the pc. The interval is the gap between the nearest owner
 *    ranges on the two sides of the pc.
 */
#ifndef SPU_OWNED_CACHE_H
#define SPU_OWNED_CACHE_H

#include "spu_native_owned.h"

#ifdef __cplusplus
extern "C" {
#endif

/* +1 at each write of a resident_code[] entry. */
extern uint64_t g_spu_owned_generation;
#ifdef SPU_OWNED_CACHE_COUNT
/* Hits by kind since the start: [0] NONE, [1] OWNER. */
extern long g_spu_owned_cache_hits[2];
#endif

enum { SPU_OWNED_SLOTS = (int)(sizeof(((spu_context*)0)->resident_code) /
                               sizeof(((spu_context*)0)->resident_code[0])) };

typedef struct spu_owned_cache {
    uint32_t base;    /* first pc of the interval */
    uint32_t end;     /* one past the last pc of the interval */
    int32_t image;    /* the image limit at the fill */
    int32_t answer;   /* kind OWNER: the validity of the owner */
    int32_t kind;     /* 1: OWNER; 0: NONE */
    uint64_t stamp;   /* the generation at the fill */
} spu_owned_cache;

#ifdef SPU_OWNED_CACHE_BENCH
/* The bench links no context field: one cache stands for the context of the harness. */
extern spu_owned_cache g_spu_owned_cache_bench;
#define spu_owned_cache_of(ctx) (&g_spu_owned_cache_bench)
#else
#define spu_owned_cache_of(ctx) (&(ctx)->owned_cache)
#endif

static inline uint64_t spu_owned_generation_load(void)
{
#if defined(_MSC_VER) && !defined(__clang__)
    return *(const volatile uint64_t*)&g_spu_owned_generation;
#else
    return __atomic_load_n(&g_spu_owned_generation, __ATOMIC_RELAXED);
#endif
}

/* The pcs that one slot contains. The production test of containment is: pc >= lsa
 * and pc - lsa < size. The gate sends each pc at or above SPU_LS_SIZE to the resolver,
 * so the interval is [lsa, min(lsa + size, SPU_LS_SIZE)). The interval is empty when
 * lsa is at or above SPU_LS_SIZE, or when the size is 0. */
static inline void spu_owned_slot_range(uint32_t lsa, uint32_t size, uint32_t* base, uint32_t* end)
{
    const uint64_t e = (uint64_t)lsa + size;
    *base = lsa;
    *end = lsa < SPU_LS_SIZE ? (uint32_t)(e < SPU_LS_SIZE ? e : SPU_LS_SIZE) : lsa;
}

/* The scan of spu_native_owned_run_ok, with the interval. Returns 1 for kind OWNER
 * and 0 for kind NONE. The validity of an owner goes to answer. The interval goes to
 * base and end. [lo, hi) is the interval. Each owner that the scan passes and that
 * does not hold the pc makes it smaller on one side. */
static inline int spu_owned_scan(const spu_context* ctx, uint32_t pc, int image, int* answer,
                                 uint32_t* base, uint32_t* end)
{
    uint32_t lo = 0, hi = SPU_LS_SIZE;
    int found = 0;
    for (int i = 0; i < SPU_OWNED_SLOTS; i++) {
        const int id = ctx->resident_code[i].image_id;
        if (!id) continue;
        const uint32_t lsa = ctx->resident_code[i].lsa, size = ctx->resident_code[i].size;
        uint32_t b, e;
        spu_owned_slot_range(lsa, size, &b, &e);
        if (found || e == b) continue;
        if (pc < b) { if (b < hi) hi = b; continue; }
        if (pc - b >= e - b) { if (e > lo) lo = e; continue; }
        found = 1;
        /* The validity test of the production scan. */
        *answer = id > 0 && (!image || image == id) && lsa < SPU_LS_SIZE && size <= SPU_LS_SIZE - lsa;
        if (b > lo) lo = b;
        if (e < hi) hi = e;
    }
    *base = lo;
    *end = hi;
    return found;
}

/* The answer of the production scan for a pc without an owner. */
static inline int spu_owned_tail(const spu_context* ctx, uint32_t pc, unsigned admission)
{
    return ((admission & SPU_ADM_SVC) && g_spu_svc_scope.ctx == ctx && spu_pm_svc_can_run(ctx,pc)) ||
           spu_pm_policy_pass_ok(ctx,pc) || spu_pm_home_ok(ctx,pc);
}

static inline int spu_owned_answer(const spu_context* ctx, uint32_t pc, const spu_owned_cache* c,
                                   int image, unsigned admission)
{
    return c->kind ? c->answer : (image ? 0 : spu_owned_tail(ctx, pc, admission));
}

/* The gate of a lifted call with the cache of the context. Same answer as
 * spu_native_owned_run_ok on every call. */
static inline int spu_owned_cached_run_ok(const spu_context* ctx, uint32_t pc, spu_owned_cache* c)
{
    const unsigned admission = spu_admission();
    if (__builtin_expect(admission & (SPU_ADM_UNRESOLVED | SPU_ADM_PROBE), 0))
        return spu_native_owned_run_ok(ctx, pc);   /* the production call keeps its effects */
    if (ctx->image_id < 0 || !ctx->ls ||
        pc >= SPU_LS_SIZE || (pc & 3) ||
        ((ctx->irq_frame || ctx->irq_saved) && !spu_pm_home_pass(ctx)) ||
        (ctx->int_enable && (ctx->event_status & ctx->event_mask)) ||
        (admission & SPU_ADM_STOP)) return 0;
    const int image = (admission & SPU_ADM_IMAGE) ? spu_owned_image() : 0;
    const uint64_t generation = spu_owned_generation_load();
    if (c->stamp == generation && c->image == image && pc - c->base < c->end - c->base) {
#ifdef SPU_OWNED_CACHE_COUNT
        g_spu_owned_cache_hits[c->kind]++;
#endif
        return spu_owned_answer(ctx, pc, c, image, admission);
    }
    c->answer = 0;
    c->kind = spu_owned_scan(ctx, pc, image, &c->answer, &c->base, &c->end);
    c->image = image;
    c->stamp = generation;
    return spu_owned_answer(ctx, pc, c, image, admission);
}

#ifdef __cplusplus
}
#endif
#endif
