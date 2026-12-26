/* The stubs of spu_call_path_stubs.h. No game input. */
#include "spu_native_owned.h"
#include "spu_job_dump.h"
#include "spu_interp.h"
#include "spu_float_simd.h"
#include "spu_call_path_stubs.h"

int g_spu_ls_watch_n = 0;
int g_spu_pm_svc_on = 1;
int g_spu_job_dump = -1;
uint8_t* vm_base = 0;

int bench_owned_jobs = 1;
int bench_owned_image = 0;
int bench_owned_observed = 0;
int bench_svc_answer = 0;

long bench_svc_calls, bench_drain_done_calls, bench_resolver_calls, bench_stack_calls;
long bench_tick_calls, bench_restart_calls, bench_halt_calls, bench_probe_calls;
long bench_lookup_calls, bench_interp_calls;

void bench_clear_counts(void)
{
    bench_svc_calls = bench_drain_done_calls = bench_resolver_calls = bench_stack_calls = 0;
    bench_tick_calls = bench_restart_calls = bench_halt_calls = bench_probe_calls = 0;
    bench_lookup_calls = bench_interp_calls = 0;
}

int spu_native_owned_enabled(void) { return bench_owned_jobs; }
int spu_native_owned_image(void) { return bench_owned_image; }
int spu_native_owned_observed(void) { return bench_owned_observed; }
void spu_job_dump_probe(const struct spu_context* ctx, uint32_t pc) { (void)ctx; (void)pc; bench_probe_calls++; }
void spu_ls_watch_slow(uint32_t lsa, int is_write, const uint8_t* p, uint32_t pc, uint32_t lr)
{ (void)lsa; (void)is_write; (void)p; (void)pc; (void)lr; }
void spu_pm_fill_note(spu_context* ctx, uint32_t lsa, const void* bytes16, const char* src)
{ (void)ctx; (void)lsa; (void)bytes16; (void)src; }
void spu_lockline_lock(void) {}
void spu_lockline_unlock(void) {}
void spu_coh_notify_write(uint32_t ea) { (void)ea; }
void spu_coh_notify_write_except(uint32_t ea, const void* self) { (void)ea; (void)self; }

/* The service test of spu_channels.c answers bench_svc_answer. */
int spu_pm_svc_can_run(const spu_context* ctx, uint32_t pc) { (void)ctx; (void)pc; bench_svc_calls++; return bench_svc_answer; }

/* The text of spu_pm_svc_drain_done in spu_channels.c: the scope of a service bracket
 * ends when the job returns to its caller. */
void spu_pm_svc_drain_done(spu_context* ctx, uint32_t return_pc)
{
    bench_drain_done_calls++;
    if (g_spu_svc_scope.ctx == ctx && g_spu_svc_scope.ret == (return_pc & SPU_LS_MASK) && ctx->host_depth == g_spu_svc_scope.depth)
        g_spu_svc_scope.ctx = NULL;
}

spu_fn (*bench_entry_hook)(uint32_t lsa);

spu_fn bench_entry(uint32_t lsa)
{
    if (bench_entry_hook) {
        spu_fn hooked = bench_entry_hook(lsa);
        if (hooked) return hooked;
    }
    switch (lsa) {
    case 0x2000: return bench_spu_func_02000;
    case 0x2040: return bench_spu_func_02040;
    case 0x2080: return bench_spu_func_02080;
    case 0x20C0: return bench_spu_func_020C0;
    case 0x2100: return bench_spu_func_02100;
    default: return 0;
    }
}

spu_fn spu_lookup(uint32_t addr, int image_id)
{ (void)image_id; bench_lookup_calls++; return bench_entry(addr & SPU_LS_MASK); }

spu_lifted_fn spu_lifted_lookup(const spu_context* ctx, uint32_t lsa)
{ (void)ctx; bench_lookup_calls++; return bench_entry(lsa & SPU_LS_MASK); }

/* The admission part of the production resolver: the miss test runs the policy test
 * and the admission again. The lookup of the lifted function stands for the scan of
 * the resolver. */
int spu_irq_regs_maybe_restore(spu_context* ctx);

void spu_indirect_branch(spu_context* ctx)
{
    bench_resolver_calls++;
    /* The production resolver restores the saved register file at the resume pc first. */
    (void)spu_irq_regs_maybe_restore(ctx);
    if (spu_native_owned_policy(ctx) && spu_native_owned_miss(ctx)) return;
    spu_fn fn = bench_entry(ctx->pc & SPU_LS_MASK);
    if (fn) fn(ctx);
}

void spu_restart_dispatch(spu_context* ctx) { (void)ctx; bench_restart_calls++; }
void spu_halt(spu_context* ctx) { (void)ctx; bench_halt_calls++; }
void yz_lockstep_tick(spu_context* ctx) { (void)ctx; bench_tick_calls++; }
void spu_check_stack_reset(spu_context* ctx, void (*fn)(spu_context*)) { (void)ctx; (void)fn; bench_stack_calls++; }
uint32_t spu_interp_run_until(spu_context* ctx, uint32_t start_lsa, uint32_t stop_lsa)
{ (void)ctx; (void)start_lsa; (void)stop_lsa; bench_interp_calls++; return 0; }
