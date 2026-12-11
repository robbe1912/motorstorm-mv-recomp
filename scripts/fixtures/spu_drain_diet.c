/* Fixture of scripts/check_spu_drain_diet.py. No game bytes.
 *
 * It drives the production drain loop and the fast path of spu_drain_call with an
 * authored context and two lifted-style functions.
 *
 * A chain starts in the loop of the drain body. The function at LS 0x8000 runs and
 * names the function at 0x8040. `change` runs between the two hops: it stands for a
 * write of the context state that a lifted function makes. A hop that the gate refuses
 * goes to the resolver stub. The stub has no lifted entry at 0x8000 or 0x8040, so a
 * refused chain stops there. A refusal shows as: the lifted function did not run, and
 * the resolver ran once.
 *
 * The SIMD scope of spu_float_simd.c stands in as two counters. The slow path of
 * spu_drain_call enters the scope. The fast path does not.
 *
 * argv[1] names the mode. "timing": SPU_INTERP_STATS is on, the fast path is closed,
 * the fixture holds the clean call. "interp": SPU_PM_INTERP is on, the fixture holds
 * the event between the gate and the take. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "spu_native_owned.h"
#include "spu_drain_bench_stubs.h"

void spu_drain_call(spu_context* ctx, uint32_t return_pc);

static long enter_calls, leave_calls;
uint64_t spu_sf_simd_enter(void) { enter_calls++; return 0; }
void spu_sf_simd_leave(uint64_t saved) { (void)saved; leave_calls++; }

static spu_context* ctx;
static const uint32_t RETURN_PC = 0x3000;
static int saved_admission;
static int failed, passed;

/* The state between the two hops. */
static void (*change)(void);
static long runs_8000, runs_8040;

static void func_8040(spu_context* c) { (void)c; runs_8040++; }

static void func_8000(spu_context* c)
{
    runs_8000++;
    if (change) change();
    { c->pc = 0x8040; g_spu_trampoline_fn = func_8040; return; }
}

static void drop_image(void) { ctx->image_id = -1; }
static void enter_interrupt_frame(void) { ctx->irq_frame = (void*)1; }
static void raise_event(void) { ctx->int_enable = 1; ctx->event_status = 1; ctx->event_mask = 1; }
static void set_stop_bit(void) { g_spu_admission |= SPU_ADM_STOP; }
static void change_home_window(void) { ctx->pm_home_hash = 0; }

/* The state of the measured run: owned jobs on, native services on, no observer, no
 * launch option, no stack-reset entry, no lockstep. */
static void take_admission(void)
{
    g_spu_ls_watch_n = 0; g_spu_ls_probe = 0; g_spu_smc_watch = 0; g_spu_job_dump = -1;
    g_yz_lockstep_on = 0; g_spu_stack_reset_n = 0; g_spu_launch_options = SPU_LAUNCH_INIT;
    g_spu_native_owned_mode = 2; g_spu_native_owned_observed = 1; g_spu_native_owned_image = 1;
    g_spu_pm_svc_on = 1;
    spu_admission_retake();
    (void)spu_admission();
    saved_admission = g_spu_admission;
}

/* Every scenario starts from this state. LS 0 holds no branch, so a pending interrupt
 * is not taken. */
static void base(void)
{
    g_spu_admission = saved_admission;
    bench_owned_image = 0; g_spu_native_owned_image = 1;
    change = 0;
    ctx->policy_mode = 0; ctx->image_id = 0; ctx->img_ls_base = 0; ctx->pm_pass_end = 0;
    ctx->pm_home_hash = 0;
    memset(ctx->resident_code, 0, sizeof ctx->resident_code);
    ctx->irq_frame = 0; ctx->irq_saved = 0; ctx->int_enable = 0; ctx->event_status = 0; ctx->event_mask = 0;
    ctx->host_depth = 1; ctx->drain_ret_pc = 0; g_spu_svc_scope.ctx = 0;
    g_spu_trampoline_fn = 0;
    memset(ctx->ls, 0, 16);
}

/* A policy context with one resident owner. The owner holds 0x8000 and 0x8040. */
static void set_owner(void)
{
    ctx->policy_mode = 1; ctx->image_id = 200; ctx->img_ls_base = 0xA00; ctx->pm_pass_end = 0;
    ctx->resident_code[0].lsa = 0x8000; ctx->resident_code[0].size = 0x100;
    ctx->resident_code[0].image_id = 200;
}

static void clear_counts(void)
{
    bench_clear_counts(); enter_calls = leave_calls = 0; runs_8000 = runs_8040 = 0;
}

static void start(uint32_t pc, void (*fn)(spu_context*))
{
    clear_counts();
    g_spu_trampoline_fn = fn; ctx->pc = pc;
}

static void check(const char* name, long a, long b, long resolver, long enter, long leave, long done)
{
    if (runs_8000 == a && runs_8040 == b && bench_resolver_calls == resolver && enter_calls == enter &&
        leave_calls == leave && bench_drain_done_calls == done) {
        passed++;
        printf("PASS %s\n", name);
    } else {
        failed++;
        printf("FAIL %s: runs=%ld,%ld resolver=%ld enter=%ld leave=%ld drain_done=%ld, expected %ld,%ld %ld %ld %ld %ld\n",
               name, runs_8000, runs_8040, bench_resolver_calls, enter_calls, leave_calls, bench_drain_done_calls,
               a, b, resolver, enter, leave, done);
    }
}

/* One chain through the loop of the drain body. The body runs in the SIMD scope. */
static void chain(const char* name, long a, long b, long resolver)
{
    spu_drain_call(ctx, RETURN_PC);
    check(name, a, b, resolver, 1, 1, 1);
}

/* A lifted call that returns with no lifted code left to run: no chain runs. */
static void clean_call(const char* name, uint32_t pc, void (*pending)(spu_context*), uint32_t depth,
                       long enter, long leave)
{
    base(); set_owner();
    clear_counts();
    ctx->host_depth = depth; ctx->pc = pc; g_spu_trampoline_fn = pending;
    spu_drain_call(ctx, RETURN_PC);
    check(name, 0, 0, 0, enter, leave, 1);
}

/* The depth limit is private to spu_drain.c. The fast path ends at one half of it:
 * the first depth that takes the slow path is that half. It is below the limit, so
 * the depth guard does not trip. */
static uint32_t half_limit(void)
{
    uint32_t d;
    for (d = 2; d < (1u << 20); ++d) {
        base(); set_owner();
        clear_counts();
        ctx->host_depth = d; ctx->pc = RETURN_PC;
        spu_drain_call(ctx, RETURN_PC);
        if (enter_calls) return d;
    }
    return 1;
}

int main(int argc, char** argv)
{
    const char* mode = argc > 1 ? argv[1] : "default";
    int timing = !strcmp(mode, "timing"), forced = !strcmp(mode, "interp");
    uint32_t deep;
    ctx = (spu_context*)calloc(1, sizeof(spu_context));
    if (!ctx) return 2;
    spu_context_init(ctx, 0);
    ctx->status = SPU_STATUS_RUNNING;
    take_admission();

    if (forced) {
        /* An event that arrives between the gate of the hop and the take. The
         * launch check runs there; its stack-reset stub stands for the other
         * thread. Forced interpretation hands the taken dispatch to the function
         * of the hop. The handler at 0x2100 is outside the owner, so the gate of
         * the taken dispatch sends it to the resolver. */
        base(); set_owner();
        ctx->ls[0] = 0x30; ctx->ls[1] = 0x04; ctx->ls[2] = 0x20; ctx->ls[3] = 0x00;
        g_pm_flow_ctx = ctx;
        start(0x8000, func_8000);
        bench_raise_at_pc = 0x8040;
        spu_drain_call(ctx, RETURN_PC);
        bench_raise_at_pc = 0;
        check("event-between-gate-and-take", 1, 0, 1, 1, 1, 1);
    }
    if (timing) {
        /* SPU_INTERP_STATS is on: the timing wrapper must see the call. */
        clean_call("timing-on-is-slow", RETURN_PC, 0, 1, 1, 1);
    } else {
        deep = half_limit();
        printf("half depth limit %u\n", deep);

        /* Each admission rule refuses through the drain loop. */
        base(); set_owner(); drop_image(); start(0x8000, func_8000); chain("no-image", 0, 0, 1);
        base(); set_owner(); start(0x8F00, func_8000); chain("pc-outside-owner", 0, 0, 1);
        base(); set_owner(); enter_interrupt_frame(); start(0x8000, func_8000);
        chain("interrupt-frame-without-home-pass", 0, 0, 1);
        base(); set_owner(); raise_event(); start(0x8000, func_8000); chain("pending-event", 0, 0, 1);
        base(); set_owner(); set_stop_bit(); start(0x8000, func_8000); chain("stop-bit", 0, 0, 1);
        base(); set_owner(); ctx->resident_code[0].image_id = -7; start(0x8000, func_8000);
        chain("blocked-owner", 0, 0, 1);
        base(); set_owner(); g_spu_admission |= SPU_ADM_IMAGE; g_spu_native_owned_image = 202;
        start(0x8000, func_8000); chain("owner-of-another-image", 0, 0, 1);

        /* Each owner kind admits. */
        base(); set_owner(); start(0x8000, func_8000); chain("owner-admits", 1, 1, 0);
        base(); set_owner(); g_spu_admission |= SPU_ADM_IMAGE; g_spu_native_owned_image = 201;
        start(0x8000, func_8000); chain("owner-of-the-image-option", 1, 1, 0);
        base(); set_owner(); ctx->resident_code[0].image_id = 0; ctx->pm_pass_end = 0x8100;
        start(0x8000, func_8000); chain("policy-pass-admits", 1, 1, 0);
        base(); set_owner(); ctx->policy_mode = 0; ctx->image_id = -1;
        start(0x8000, func_8000); chain("job-context-has-no-gate", 1, 1, 0);
        base(); set_owner(); enter_interrupt_frame(); ctx->pm_home_hash = 0x1234;
        start(0x8000, func_8000); chain("home-pass-admits-in-interrupt-frame", 1, 1, 0);

        /* A write of the state between two hops changes the result of the next hop. */
        base(); set_owner(); change = drop_image; start(0x8000, func_8000); chain("image-dropped-between-hops", 1, 0, 1);
        base(); set_owner(); change = enter_interrupt_frame; start(0x8000, func_8000);
        chain("interrupt-entered-between-hops", 1, 0, 1);
        base(); set_owner(); change = raise_event; start(0x8000, func_8000); chain("event-raised-between-hops", 1, 0, 1);
        base(); set_owner(); change = set_stop_bit; start(0x8000, func_8000); chain("stop-bit-between-hops", 1, 0, 1);
        base(); set_owner(); enter_interrupt_frame(); ctx->pm_home_hash = 0x1234; change = change_home_window;
        start(0x8000, func_8000); chain("home-window-write-between-hops", 1, 0, 1);

        /* A write of the state between two calls changes the result of the next call. */
        base(); set_owner(); enter_interrupt_frame(); start(0x8000, func_8000); chain("interrupt-frame-refuses", 0, 0, 1);
        ctx->irq_frame = 0; start(0x8000, func_8000); chain("interrupt-exit-admits", 1, 1, 0);
        base(); set_owner(); drop_image(); start(0x8000, func_8000); chain("no-image-refuses", 0, 0, 1);
        ctx->image_id = 200; start(0x8000, func_8000); chain("image-load-admits", 1, 1, 0);

        /* An interrupt taken in the loop. LS 0 holds bra 0x2100: the handler is the
         * lifted entry 0x2100 of the stub table, outside the owner. The gate of the
         * taken dispatch sends it to the resolver. */
        base(); set_owner();
        ctx->ls[0] = 0x30; ctx->ls[1] = 0x04; ctx->ls[2] = 0x20; ctx->ls[3] = 0x00;
        change = raise_event; start(0x8000, func_8000); chain("taken-interrupt-outside-owner", 1, 0, 1);

        /* The fast path keeps its cases. */
        clean_call("clean-call-is-fast", RETURN_PC, 0, 1, 0, 0);
        clean_call("resolver-pending-is-fast", RETURN_PC, spu_indirect_branch, 1, 0, 0);
        clean_call("other-pc-is-slow", RETURN_PC + 4, 0, 1, 1, 1);
        clean_call("deep-call-is-slow", RETURN_PC, 0, deep, 1, 1);
        base();
        start(RETURN_PC, func_8000);
        spu_drain_call(ctx, RETURN_PC);
        check("real-trampoline-at-return-pc-is-slow", 1, 1, 0, 1, 1, 1);
        base(); set_owner();
        start(RETURN_PC, spu_indirect_branch);
        ctx->host_depth = deep;
        spu_drain_call(ctx, RETURN_PC);
        check("return-pc-ends-the-loop", 0, 0, 0, 1, 1, 1);
    }
    printf("RESULT failed=%d passed=%d\n", failed, passed);
    return failed ? 1 : 0;
}
