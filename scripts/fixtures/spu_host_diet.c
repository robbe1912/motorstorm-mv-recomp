/* Behavior scenarios of the SPU host diet (lever B). No game input.
 *
 * The production spu_drain.c and spu_float_simd.c run with the stubs of the call path
 * fixtures (spu_call_path_stubs.c) and the lifted-style unit spu_host_diet_lifted.c.
 * scripts/check_spu_host_diet.py builds one mutant of the production text for each rule.
 * A mutant is rejected when the build succeeds and one scenario fails. The scenarios:
 *  - scope-free-host, scope-free-spu: the scope is not held at the call. The MXCSR and
 *    the scope have the values of the entry after the call;
 *  - scope-held: the top-level run holds one scope over its calls. The scope is still
 *    held after a call. An MXCSR exception flag that the lifted code sets stays set, as
 *    on the fast return path. The leave of the outer scope gives the host MXCSR back;
 *  - scope-held-host: the scope is held and the MXCSR is in host mode at the entry (a
 *    native kernel of the game holds a host FP scope inside the SIMD scope). The host
 *    value is back after the call;
 *  - interrupt-return: an interrupt is taken in the drain body. The handler makes a
 *    lifted call. An iret jumps into the frame that took the interrupt. The stack below
 *    the harness holds 0xA5 bytes before the call, so a field of the frame that is not
 *    written at the take does not hold zero: the frame must link the fields at the take;
 *  - resolver-probe, resolver-service, resolver-unresolved: a hop that names the
 *    resolver keeps the call of the gate when the call has an effect: the job dump
 *    probe, the service scope of this context, the stop list before the admission word
 *    holds the switches. The count of the effect is two for each resolver hop: one in
 *    the gate of the hop and one in the admission of the resolver;
 *  - named-admitted, named-refused: a hop that names a lifted function keeps the gate
 *    also when the gate has no effect: with the saved register file on the context and
 *    no kernel-home pass the hop goes to the resolver;
 *  - depth-guard: the depth guard returns below the limit of the host depth, halts the
 *    SPU at the limit, and halts again after its one-time report.
 * Each scenario prints one line `PASS <name>` or `FAIL <name> <detail>`. The exit code
 * is 1 when one scenario fails. */
#include <emmintrin.h>
#include <setjmp.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "spu_context.h"
#include "spu_native_owned.h"
#include "spu_float_simd.h"
#include "spu_call_path_stubs.h"
#include "spu_host_diet.h"

#define HOST_CSR 0x1F80u
#define SPU_CSR (HOST_CSR | SPU_SF_CSR_SPU)

static spu_context* ctx;
static uint8_t ls[SPU_LS_SIZE];
static const char* scenario;
static int failures, before;

static void check(int ok, const char* what)
{
    if (!ok) {
        printf("FAIL %s: %s\n", scenario, what);
        failures++;
    }
}
#define CHECK(cond) check((cond), #cond)

static void begin(const char* name) { scenario = name; before = failures; }

static void end(void)
{
    if (failures == before)
        printf("PASS %s\n", scenario);
}

/* The harness stack below this frame holds 0xA5 bytes when the next calls run. */
__attribute__((noinline)) static void poison_stack(void)
{
    volatile uint8_t fill[4096];
    for (unsigned i = 0; i < sizeof fill; i++) fill[i] = 0xA5;
}

/* The switches are read and off. The admission word holds them. */
static void take_admission(void)
{
    g_spu_ls_watch_n = 0;
    g_spu_ls_probe = 0;
    g_spu_smc_watch = 0;
    g_spu_job_dump = -1;
    g_spu_native_owned_mode = 2;
    g_spu_native_owned_observed = 1;
    g_spu_native_owned_image = 1;
    g_spu_pm_svc_on = 1;
    spu_admission_retake();
    (void)spu_admission();
}

/* A policy context of image 200, without a resident owner, without a pass window. */
static void reset(void)
{
    take_admission();
    memset(ctx->resident_code, 0, sizeof ctx->resident_code);
    ctx->policy_mode = 1;
    ctx->image_id = 200;
    ctx->img_ls_base = 0xA00;
    ctx->pm_pass_end = 0;
    ctx->pm_home_hash = 0;
    ctx->host_depth = 0;
    ctx->int_enable = 0;
    ctx->event_status = 0;
    ctx->event_mask = 0;
    ctx->irq_frame = 0;
    ctx->irq_saved = 0;
    ctx->drain_ret_pc = 0;
    ctx->resident_ovl = 0;
    memset(&ctx->gpr[4], 0, sizeof ctx->gpr[4]);
    memset(&ctx->gpr[7], 0, sizeof ctx->gpr[7]);
    g_spu_trampoline_fn = 0;
    g_spu_svc_scope.ctx = 0;
    g_spu_svc_scope.ret = 0;
    g_spu_svc_scope.depth = 0;
    g_spu_job_dump = -1;
    bench_svc_answer = 0;
    bench_entry_hook = diet_entry;
    bench_clear_counts();
    diet_clear_counts();
    _mm_setcsr(HOST_CSR);
}

/* The resident owner [0x2200, 0x2400) of image 200: the four pairs of the unit. */
static void set_owner(void)
{
    ctx->resident_code[0].lsa = 0x2200;
    ctx->resident_code[0].size = 0x200;
    ctx->resident_code[0].image_id = 200;
}

/* The policy pass window [lo, end) without an owner. */
static void set_pass(uint32_t lo, uint32_t end)
{
    ctx->img_ls_base = lo - SPU_PM_POLICY_PASS_HOME;
    ctx->pm_pass_end = end;
}

/* The state of the context after a call: no frame, no depth, no trampoline, no halt. */
static int call_is_clean(void)
{
    return ctx->host_depth == 0 && ctx->irq_frame == 0 && ctx->irq_saved == 0 && ctx->drain_ret_pc == 0 &&
           g_spu_trampoline_fn == 0 && ctx->image_id == 200 && bench_halt_calls == 0 &&
           bench_restart_calls == 0 && bench_interp_calls == 0;
}

/* - - scope - - */

static void scope_free(uint32_t entry_csr, const char* name)
{
    begin(name);
    reset();
    set_owner();   /* the gate admits the named hops; a miss does not return in the runtime */
    _mm_setcsr(entry_csr);
    ctx->gpr[4]._u32[0] = 2;
    diet_call_named(ctx);
    CHECK(_mm_getcsr() == entry_csr);
    CHECK(g_spu_sf_simd_scope == 0);
    CHECK(call_is_clean());
    CHECK(diet_named_runs == 3 && bench_drain_done_calls == 1);
    end();
}

static void scope_held(int flag, const char* name)
{
    uint64_t top;
    begin(name);
    reset();
    set_owner();
    top = spu_sf_simd_enter();
    CHECK(g_spu_sf_simd_scope != 0 && _mm_getcsr() == SPU_CSR);
    ctx->gpr[4]._u32[0] = 2;
    if (flag)
        diet_call_flag(ctx);
    else {
        _mm_setcsr(HOST_CSR);   /* a native kernel holds the host FP mode inside the scope */
        diet_call_named(ctx);
    }
    CHECK(_mm_getcsr() == (flag ? (SPU_CSR | 0x30u) : HOST_CSR));
    CHECK(g_spu_sf_simd_scope != 0);
    spu_sf_simd_leave(top);
    CHECK(_mm_getcsr() == HOST_CSR && g_spu_sf_simd_scope == 0);
    CHECK(call_is_clean());
    CHECK(flag ? diet_flag_runs == 3 : diet_named_runs == 3);
    end();
}

/* - - interrupt - - */

static void interrupt_return(void)
{
    begin("interrupt-return");
    reset();
    set_pass(0x2E00, 0x3200);
    ctx->pm_home_hash = 1;   /* home pass: the admission admits the handler while the frame is linked */
    ls[0] = 0x30; ls[1] = 0x06; ls[2] = 0x20; ls[3] = 0x00;   /* LS 0: bra 0x3100 */
    ctx->int_enable = 1;
    ctx->event_status = 0x10;
    ctx->event_mask = 0x10;
    poison_stack();
    diet_call_irq(ctx);
    CHECK(call_is_clean());
    CHECK(ctx->int_enable == 1 && ctx->event_status == 0);
    CHECK(ctx->gpr[7]._u32[0] == 0);   /* the register file of the resume pc is back */
    CHECK(diet_handler_runs == 1 && diet_irq_b_runs == 1 && diet_handler_exits == 0);
    end();
}

/* - - hop that names the resolver: the effects of the gate - - */

/* Runs the resolver pair for `hops` hops. effect: 0 the job dump probe (owner), 1 the
 * service scope of this context (pass window), 2 the same with an admission word that
 * holds no switch (the stop list runs). */
static void resolver_effect(int effect, const char* name)
{
    long expect;
    begin(name);
    reset();
    if (effect == 0) {
        set_owner();
        g_spu_job_dump = 1;   /* PROBE */
    } else {
        set_pass(0x2200, 0x2400);
        g_spu_svc_scope.ctx = ctx;
        g_spu_svc_scope.ret = 0x400;
        g_spu_svc_scope.depth = 5;
        bench_svc_answer = 1;
        if (effect == 2)
            g_spu_ls_watch_n = -1;   /* the switch is not read: the word holds no switch */
    }
    spu_admission_retake();
    ctx->gpr[4]._u32[0] = 4;
    diet_call_resolver(ctx);
    expect = 4;
    CHECK(bench_resolver_calls == expect);
    CHECK((effect == 0 ? bench_probe_calls : bench_svc_calls) == 2 * expect);
    CHECK(call_is_clean());
    end();
}

/* - - hop that names a lifted function: the gate stays - - */

static void named_target(int refused, const char* name)
{
    begin(name);
    reset();
    set_owner();
    set_pass(0x2400, 0x2500);   /* the pass window admits the named target 0x2440 */
    ctx->gpr[4]._u32[0] = 0;
    if (refused)
        ctx->irq_saved = 1;   /* the saved register file stops the lifted code */
    diet_call_refused(ctx);
    if (refused) {
        CHECK(diet_target_runs == 0);
        CHECK(bench_resolver_calls == 1 && bench_restart_calls == 1);
        CHECK(ctx->host_depth == 0 && ctx->drain_ret_pc == 0 && g_spu_trampoline_fn == 0);
    } else {
        CHECK(diet_target_runs == 1 && bench_resolver_calls == 0);
        CHECK(call_is_clean());
    }
    end();
}

/* - - depth guard - - */

/* The guard halts the SPU when the host depth is at the limit. Its report prints one
 * time in the process and does not suppress a later halt. Below the limit it returns. */
static void depth_guard(void)
{
    begin("depth-guard");
    reset();
    ctx->host_depth = 1;
    spu_depth_guard(ctx);
    CHECK(bench_halt_calls == 0);
    ctx->host_depth = 100000u;
    spu_depth_guard(ctx);
    CHECK(bench_halt_calls == 1);
    spu_depth_guard(ctx);
    CHECK(bench_halt_calls == 2);   /* the one-time report does not suppress the halt */
    ctx->host_depth = 1;
    spu_depth_guard(ctx);
    CHECK(bench_halt_calls == 2);
    ctx->host_depth = 0;
    end();
}

int main(void)
{
    ctx = calloc(1, sizeof *ctx);
    ctx->ls = ls;
    scope_free(HOST_CSR, "scope-free-host");
    scope_free(SPU_CSR, "scope-free-spu");
    scope_held(1, "scope-held");
    scope_held(0, "scope-held-host");
    interrupt_return();
    resolver_effect(0, "resolver-probe");
    resolver_effect(1, "resolver-service");
    resolver_effect(2, "resolver-unresolved");
    named_target(0, "named-admitted");
    named_target(1, "named-refused");
    depth_guard();
    printf(failures ? "RESULT %d failed\n" : "RESULT all scenarios passed\n", failures);
    return failures != 0;
}
