/* Native leaf for the block function of the mstream DSP compressor (SPU lift image 20
 * mstream_dsp_dbg_compressor, LS base 0x2EF80).
 *
 * Guest function: LS 0x2F078..0x2F340 (178 words). It is the second half of the module
 * function +0x90: the 26-word prologue at 0x2F010 loads the constant tables and falls through
 * into 0x2F078. The extent holds a 32-trip loop over a block of 8 x 128 float samples and an
 * exit with reciprocal refinements. The compressor runs interpreted after a stage-probe miss;
 * the interpreter then reaches the entry of the leaf through the prologue.
 *
 * Every statement of compressor_block_body.inc calls the helper that the interpreter calls for
 * the same opcode. scripts/spu/transcribe_spu_leaf.py makes the file from the image. */
#include "spu_interp.h"
#include "spu_native_leaf.h"
#include "spu_helpers.h"
#include "compressor_block_leaf.h"
#include "compressor_block_body.inc"
#include <stdatomic.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static atomic_ullong calls, compares, instructions_total;

/* FNV-1a-64, the production fingerprint function of the runtime. */
static uint64_t fnv1a64(const uint8_t* p, size_t n) {
    uint64_t h = 1469598103934665603ull;
    for (size_t i = 0; i < n; i++) { h ^= p[i]; h *= 1099511628211ull; }
    return h;
}

/* Guard 1, code identity: the extent in the local store has the fingerprint of the reviewed image. */
static int code_matches(const spu_context* c) {
    return fnv1a64(c->ls + COMPRESSOR_BLOCK_BEGIN_PC, COMPRESSOR_BLOCK_END_PC - COMPRESSOR_BLOCK_BEGIN_PC) ==
           COMPRESSOR_BLOCK_CODE_FNV1A64;
}

/* Guard 2, bounded execution: lane 0 of r36 is the loop counter (ai +8 per trip, exit when the
 * counter is 256). The branch tests lane 0 after the add. A counter from 0 to 248 on the lattice
 * of 8 gives (256 - k) / 8 trips. Every other value, 256 included, never reaches 256 again
 * within 2^29 trips. The interpreter can stop such a loop at its budget; a native leaf cannot. */
static int trip_count(const spu_context* c, uint32_t* n) {
    int32_t k = c->gpr[36]._s32[0];
    if (k >= 0 && k < 256 && !(k & 7)) { *n = (uint32_t)(256 - k) / 8u; return 1; }
    return 0;
}

/* Guard 3, no self-modifying code: the loop stores 128 bytes per iteration through r21. The
 * kernel executes the reviewed words; the interpreter would execute the stored bytes. Addresses
 * wrap at 256 KiB like the helpers do. */
static int stores_hit_code(const spu_context* c, uint32_t n) {
    uint32_t lo = c->gpr[21]._u32[0] & 0x3FFFFu & ~0xFu;
    uint32_t hi = lo + 128u * n;
    if (hi <= 0x40000u) return lo < COMPRESSOR_BLOCK_END_PC && hi > COMPRESSOR_BLOCK_BEGIN_PC;
    return lo < COMPRESSOR_BLOCK_END_PC || (hi - 0x40000u) > COMPRESSOR_BLOCK_BEGIN_PC;
}

/* The guest loop condition ends the loop, as in the interpreted run. */
static void run(spu_context* c) {
    do {
        compressor_block_iteration(c);
    } while (COMPRESSOR_BLOCK_LOOP_CONDITION);
    compressor_block_exit(c);           /* ends with bi r0 */
}

static void execute_native(spu_context* c, const spu_native_leaf_plan* plan) {
    run(c);
    c->pc = plan->resume_pc;
    const unsigned long long count = atomic_fetch_add_explicit(&calls, 1, memory_order_relaxed) + 1u;
    const unsigned long long total =
        atomic_fetch_add_explicit(&instructions_total, plan->instructions, memory_order_relaxed) + plan->instructions;
    if (count == 1u || count % 1024u == 0u)
        fprintf(stderr, "[native-compressor-block] completed=%llu instructions=%llu instructions_total=%llu\n",
                count, (unsigned long long)plan->instructions, total);
}

/* The interpreter state of the caller thread. The nested run writes these; the caller owns them. */
struct Reports {
    uint64_t steps;
    uint32_t last_pc;
    int budget_hit;
    spu_lifted_fn queued;
};
static struct Reports reports_save(void) {
    struct Reports r = { g_spu_interp_steps, g_spu_interp_last_pc, g_spu_interp_budget_hit, g_spu_trampoline_fn };
    return r;
}
static void reports_restore(const struct Reports* r) {
    g_spu_interp_steps = r->steps; g_spu_interp_last_pc = r->last_pc;
    g_spu_interp_budget_hit = r->budget_hit; g_spu_trampoline_fn = r->queued;
}

/* The interpreter on one context from the entry of the leaf to the resume pc. The dispatcher
 * of the caller is busy, so the nested run never dispatches a leaf. */
static int interpreted(spu_context* c, const spu_native_leaf_plan* plan) {
    struct Reports saved = reports_save();
    spu_interp_run_until_budget(c, COMPRESSOR_BLOCK_BEGIN_PC, plan->resume_pc, plan->instructions);
    int exact = c->pc == plan->resume_pc && g_spu_interp_steps == plan->instructions &&
                g_spu_interp_last_pc == COMPRESSOR_BLOCK_LAST_PC && !g_spu_interp_budget_hit;
    reports_restore(&saved);
    return exact;
}

static void execute_interpreted(spu_context* c, const spu_native_leaf_plan* plan) {
    if (!interpreted(c, plan)) {
        fprintf(stderr, "NATIVE_COMPRESSOR_BLOCK_ERROR original continuation/count mismatch\n");
        abort();
    }
    atomic_fetch_add_explicit(&compares, 1, memory_order_relaxed);
}

/* Shadow mode: the kernel on one copy, the interpreter on another copy, both of the caller's
 * context. A difference is a fatal error. Returns 1 when equal, -1 when a copy cannot be made. */
static int shadow_equal(const spu_context* c, const spu_native_leaf_plan* plan) {
    spu_context* native = malloc(sizeof *native);
    spu_context* reference = malloc(sizeof *reference);
    if (!native || !reference) { free(native); free(reference); return -1; }
    memcpy(native, c, sizeof *native);
    memcpy(reference, c, sizeof *reference);
    native->ls = native->ls_store;
    reference->ls = reference->ls_store;
    run(native);
    native->pc = plan->resume_pc;
    int exact = interpreted(reference, plan);
    reference->ls = native->ls;
    const uint8_t* a = (const uint8_t*)native;
    const uint8_t* b = (const uint8_t*)reference;
    size_t i = 0;
    while (exact && i < sizeof *native && a[i] == b[i]) i++;
    if (exact && i == sizeof *native) {
        free(native); free(reference);
        return 1;
    }
    if (exact)
        fprintf(stderr, "NATIVE_COMPRESSOR_BLOCK_DIFF byte=%zu native=%02x reference=%02x\n", i, a[i], b[i]);
    else
        fprintf(stderr, "NATIVE_COMPRESSOR_BLOCK_DIFF continuation: reference pc=0x%05X resume=0x%05X "
                        "(native=reference context was required)\n", reference->pc, plan->resume_pc);
    free(native); free(reference);
    abort();
}

int compressor_block_prepare(const spu_context* c, uint64_t remaining, spu_native_leaf_plan* plan,
                             int mode, const char** decline) {
    const char* reason = "mode";
    uint32_t n = 0;
    if (mode == COMPRESSOR_BLOCK_REFERENCE) goto decline;
    reason = "entry pc";
    if (c->pc != COMPRESSOR_BLOCK_BEGIN_PC) goto decline;
    reason = "interrupt return";
    if (c->irq_saved) goto decline;        /* bi r0 then is an interrupt return */
    uint32_t resume = c->gpr[0]._u32[0] & 0x3FFFCu;
    reason = "resume pc inside the extent";
    if (resume >= COMPRESSOR_BLOCK_BEGIN_PC && resume < COMPRESSOR_BLOCK_END_PC) goto decline;
    reason = "code identity";
    if (!code_matches(c)) goto decline;
    reason = "trip count";
    if (!trip_count(c, &n)) goto decline;
    reason = "stores reach the extent";
    if (stores_hit_code(c, n)) goto decline;
    uint64_t steps = (uint64_t)COMPRESSOR_BLOCK_LOOP_STEPS * n + COMPRESSOR_BLOCK_EXIT_STEPS;
    reason = "instruction budget";
    if (steps > remaining) goto decline;
    plan->instructions = steps;
    plan->last_pc = COMPRESSOR_BLOCK_LAST_PC;
    plan->resume_pc = resume;
    plan->cookie = NULL;
    if (mode == COMPRESSOR_BLOCK_SHADOW) {
        plan->execute = execute_interpreted;
        if (shadow_equal(c, plan) < 0) { reason = "shadow allocation"; goto decline; }
        return 1;
    }
    plan->execute = execute_native;
    return 1;
decline:
    if (decline) *decline = reason;
    return 0;
}

unsigned long long compressor_block_leaf_calls(void) {
    return atomic_load_explicit(&calls, memory_order_relaxed);
}
unsigned long long compressor_block_leaf_compares(void) {
    return atomic_load_explicit(&compares, memory_order_relaxed);
}
