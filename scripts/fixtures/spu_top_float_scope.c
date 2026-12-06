/* Fixture of scripts/check_spu_top_float_scope.py.
 *
 * It compiles the production spu_run_with_halt of spu_channels.c (the build
 * writes it as top_run.inc) with the real float scope unit spu_float_simd.c.
 * Each probe of a run records whether the SPU float mode is held: a scope is
 * open and the MXCSR is in SPU mode. The scenarios check that the entry
 * function, the re-entry target of a guest stack reset and every target of
 * the trampoline chain of SPU_DRAIN run inside the top-level scope, and that
 * the run returns with the state of its caller. */
#include <setjmp.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include "spu_float_simd.h"

#define SPU_LS_MASK 0x3ffffu

typedef union { uint32_t _u32[4]; } spu_vec;
typedef struct spu_context {
    int image_id;
    spu_vec gpr[128];
    uint64_t steps;
    int host_depth, irq_frame;
    uint32_t drain_ret_pc, interp_span_lo, interp_span_hi, interp_return_pc;
    uint32_t pc, img_ls_base, wi_resume_link;
    int policy_mode, wi_state, wi_img, pm_designed, pm_win_touched, wi_link_pending;
} spu_context;

static jmp_buf s_spu_halt_env;
static int s_spu_halt_armed;
void (*g_spu_trampoline_fn)(spu_context*);

static int s_lock_ring;
static void yz_lockstep_register(spu_context* ctx) { (void)ctx; s_lock_ring++; }
static void yz_lockstep_unregister(spu_context* ctx) { (void)ctx; s_lock_ring--; }
static int spu_admission(void) { return 0; }
static uint32_t spu_interp_stats_mark(void) { return 0; }
static void spu_interp_stats_unwind(uint32_t mark) { (void)mark; }
void spu_lt_unwind(void) {}
void spu_irq_regs_forget(spu_context* ctx) { (void)ctx; }
static int spu_native_owned_policy(spu_context* ctx) { (void)ctx; return 0; }
void spu_pm_interp_trampoline(spu_context* ctx) { (void)ctx; }

int spu_run_with_halt(void (*entry)(spu_context*), spu_context* ctx);

/* Trampoline model of SPU_DRAIN in spu_context.h: call each queued target. */
#define SPU_DRAIN(ctx) do { \
    while (g_spu_trampoline_fn) { \
        void (*target)(spu_context*) = g_spu_trampoline_fn; \
        g_spu_trampoline_fn = 0; \
        target(ctx); \
    } \
} while (0)

static int probes, bad;

static int held(void) {
    return g_spu_sf_simd_scope != 0 && spu_sf_csr_is_spu(_mm_getcsr());
}

static void probe(const char* where) {
    probes++;
    /* Every probe outside a scope gets its own line: a mutant can move more
     * than one part of the run out of the scope. */
    if (!held()) {
        fprintf(stderr, "FAIL %s ran outside a float scope (scope=%d csr=0x%04x)\n",
                where, g_spu_sf_simd_scope, (unsigned)_mm_getcsr());
        bad = 1;
    }
}

static void target_last(spu_context* ctx) { (void)ctx; probe("third trampoline target"); }

static void target_two(spu_context* ctx) {
    (void)ctx;
    probe("second trampoline target");
    g_spu_trampoline_fn = target_last;
}

static void target_one(spu_context* ctx) {
    (void)ctx;
    probe("first trampoline target");
    g_spu_trampoline_fn = target_two;
}

/* Production: the interpreter trampoline that a stack reset re-enters. */
void spu_indirect_branch(spu_context* ctx) {
    (void)ctx;
    probe("stack reset re-entry");
    g_spu_trampoline_fn = target_one;
}

static void entry_normal(spu_context* ctx) {
    (void)ctx;
    probe("entry function");
    g_spu_trampoline_fn = target_one;
}

static void entry_halt(spu_context* ctx) {
    (void)ctx;
    probe("entry function before a halt");
    longjmp(s_spu_halt_env, 1);
}

static void entry_reset(spu_context* ctx) {
    (void)ctx;
    probe("entry function before a stack reset");
    longjmp(s_spu_halt_env, 2);
}

static spu_context s_inner;
static void entry_nested(spu_context* ctx) {
    (void)ctx;
    probe("nested run entry function");
    g_spu_trampoline_fn = target_one;
}

static void entry_outer_of_nested(spu_context* ctx) {
    (void)ctx;
    probe("outer run entry function");
    if (spu_run_with_halt(entry_nested, &s_inner)) {
        fprintf(stderr, "FAIL nested run reported a halt\n");
        bad = 1;
    } else {
        probe("outer entry after the nested run");
        g_spu_trampoline_fn = target_one;
    }
}

#include "top_run.inc"

static int state(const char* where, int scope, uint32_t csr) {
    if (g_spu_sf_simd_scope != scope || _mm_getcsr() != csr) {
        fprintf(stderr, "FAIL %s: scope=%d csr=0x%04x, expected scope=%d csr=0x%04x\n",
                where, g_spu_sf_simd_scope, (unsigned)_mm_getcsr(), scope, (unsigned)csr);
        return 0;
    }
    return 1;
}

int main(int argc, char** argv) {
    static spu_context ctx;
    const char* mode = argc > 1 ? argv[1] : "normal";
    void (*entry)(spu_context*) = entry_normal;
    int expect_return = 0, expect_probes = 4;
    int returned;
    uint64_t outer, outer_mark;
    uint32_t csr, outer_csr;
    int outer_scope;
    /* One caller MXCSR without SPU mode: every control bit distinct from it. */
    csr = (_mm_getcsr() & ~SPU_SF_CSR_SPU) | 0x0300u;
    _mm_setcsr(csr);
    if (g_spu_sf_simd_scope != 0) { fprintf(stderr, "FAIL a scope is open before the run\n"); return 1; }
    if (!strcmp(mode, "halt")) { entry = entry_halt; expect_return = 1; expect_probes = 1; }
    else if (!strcmp(mode, "reset")) { entry = entry_reset; expect_probes = 5; }
    else if (!strcmp(mode, "nested")) { entry = entry_outer_of_nested; expect_probes = 9; }
    else if (strcmp(mode, "normal")) { fprintf(stderr, "FAIL unknown mode %s\n", mode); return 2; }

    returned = spu_run_with_halt(entry, &ctx);
    if (returned != expect_return) {
        fprintf(stderr, "FAIL spu_run_with_halt returned %d, expected %d\n", returned, expect_return);
        bad = 1;
    }
    if (probes != expect_probes) {
        fprintf(stderr, "FAIL %d probes, expected %d\n", probes, expect_probes);
        bad = 1;
    }
    if (g_spu_trampoline_fn) { fprintf(stderr, "FAIL a trampoline target is pending after the run\n"); bad = 1; }
    if (s_lock_ring != 0) { fprintf(stderr, "FAIL lockstep ring count %d after the run\n", s_lock_ring); bad = 1; }
    if (!state("state after the run", 0, csr)) bad = 1;

    /* A caller that already holds a scope gets it back after the run. */
    outer = spu_sf_simd_enter();
    outer_mark = spu_sf_simd_mark();
    outer_csr = _mm_getcsr();
    outer_scope = g_spu_sf_simd_scope;
    if (!held()) { fprintf(stderr, "FAIL the fixture scope is not held\n"); return 1; }
    probes = 0;
    returned = spu_run_with_halt(entry_normal, &ctx);
    if (returned != 0 || probes != 4) {
        fprintf(stderr, "FAIL run inside a caller scope: return %d, %d probes\n", returned, probes);
        bad = 1;
    }
    if (!state("state after the run inside a caller scope", outer_scope, outer_csr)) bad = 1;
    if (spu_sf_simd_mark() != outer_mark) { fprintf(stderr, "FAIL the caller scope token changed\n"); bad = 1; }
    spu_sf_simd_leave(outer);
    if (!state("state after the fixture scope", 0, csr)) bad = 1;

    if (bad) return 1;
    printf("PASS mode=%s probes=%d\n", mode, expect_probes + 4);
    return 0;
}
