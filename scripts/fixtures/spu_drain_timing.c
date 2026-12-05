/* Fixture of the dispatch timing of spu_drain.c (SPU_INTERP_STATS). The
 * production block from the thread-local switch to lt_dispatch replaces the
 * marker. No guest code: one context, two lifted functions. */
#include <windows.h>
#include <intrin.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#define SPU_THREAD_LOCAL __declspec(thread)
#define SPU_LS_MASK 0x3FFFFu
typedef struct spu_context spu_context;
struct spu_context { int image_id; uint32_t pc; };
static void spu_indirect_branch(spu_context* ctx) { (void)ctx; }   /* compared, never called */
/* PRODUCTION_TIMING */

static unsigned calls, nested_calls;
static spu_context* last_ctx;
static void leaf(spu_context* ctx) { ++calls; last_ctx = ctx; }
static void nested(spu_context* ctx) { ++nested_calls; }
static void parent(spu_context* ctx) { ++calls; last_ctx = ctx; lt_dispatch(ctx, nested); }

#define CHECK(x) do { if (!(x)) { fprintf(stderr, "FAIL line %d: %s\n", __LINE__, #x); return 1; } } while (0)
static unsigned slots(void)
{
    unsigned n = 0;
    for (int j = 0; j < LT_SLOTS; j++) n += lt_slot[j].n;
    return n;
}
int main(void)
{
    spu_context c;
    memset(&c, 0, sizeof c);
    c.image_id = 7; c.pc = 0x1234;
    /* spu_drain_call reads the switch of the thread before a drain body runs. */
    const int on = lt_enabled();
    /* One dispatch of each kind first: leaf, parent, resolver. */
    lt_dispatch(&c, leaf);
    c.pc = 0x4000;
    lt_dispatch(&c, spu_indirect_branch);
    CHECK(lt_depth == 0);
    /* Then 1000 leaves and one parent. The parent dispatches the nested
     * function: its frame counts in lt_all, not in lt_n. */
    c.pc = 0x1234;
    for (unsigned i = 0; i < 1000; i++) lt_dispatch(&c, leaf);
    CHECK(calls == 1001 && last_ctx == &c);
    lt_dispatch(&c, parent);
    CHECK(calls == 1002 && nested_calls == 1);
    if (!on) {
        /* The timing is off: no timing state changes. */
        CHECK(lt_all == 0 && lt_n == 0 && slots() == 0 && lt_hz == 0.0);
        puts("timing off: 1003 lifted calls, no timed frame");
        return 0;
    }
    /* The timing is on: each dispatch is one timed frame, the nested one too,
     * so 1004 frames: the leaf, the resolver, 1000 leaves, the parent and the
     * nested function. The resolver has image 0xFFFFFFFF and pc 0x4000. */
    CHECK(lt_all == 1004 && lt_n == 1003 && slots() == 1004);
    /* Each entry is in the slot of its hash. pc 0x1234 hashes to slot 61 and
     * holds the 1003 frames of image 7. The resolver hashes to slot 0. */
    CHECK(lt_slot[61].n == 1003 && lt_slot[61].image == 7 && lt_slot[61].pc == 0x1234);
    CHECK(lt_slot[0].n == 1 && lt_slot[0].image == 0xFFFFFFFFu && lt_slot[0].pc == 0x4000);
    CHECK(slots() == 1004);
    puts("timing on: 1004 timed frames, 1003 of depth 1, resolver frame kept");
    return 0;
}
