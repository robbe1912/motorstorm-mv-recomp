/* The stubs of spu_drain_bench_stubs.h. No game input. */
#include "spu_native_owned.h"
#include "spu_job_dump.h"
#include "spu_interp.h"
#include "spu_float_simd.h"
#include "spu_drain_bench_stubs.h"

/* Functions of the lifted-style unit bench_spu_drain_lifted.c. */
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
long bench_lookup_calls, bench_interp_calls, bench_enter_calls, bench_leave_calls;
/* A stand-in for an event that another thread signals between the gate of a hop and
 * the interrupt take. When it is set, the stack-reset stub makes an event pending
 * when the launch check runs at that pc. */
uint32_t bench_raise_at_pc = 0;

void bench_clear_counts(void)
{
    bench_svc_calls = bench_drain_done_calls = bench_resolver_calls = bench_stack_calls = 0;
    bench_tick_calls = bench_restart_calls = bench_halt_calls = bench_probe_calls = 0;
    bench_lookup_calls = bench_interp_calls = bench_enter_calls = bench_leave_calls = 0;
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

spu_fn bench_entry(uint32_t lsa)
{
    switch (lsa) {
    case 0x2000: return bench_spu_func_02000;
    case 0x2040: return bench_spu_func_02040;
    case 0x2100: return bench_spu_func_02100;
    case 0x2140: return bench_call_outside;
    default: return 0;
    }
}

spu_fn spu_lookup(uint32_t addr, int image_id)
{ (void)image_id; bench_lookup_calls++; return bench_entry(addr & SPU_LS_MASK); }

spu_lifted_fn spu_lifted_lookup(const spu_context* ctx, uint32_t lsa)
{ (void)ctx; bench_lookup_calls++; return bench_entry(lsa & SPU_LS_MASK); }

/* The production resolver finds the lifted function of the pc and runs it. A refusal
 * of the gate sends the hop here. */
void spu_indirect_branch(spu_context* ctx)
{
    bench_resolver_calls++;
    spu_fn fn = bench_entry(ctx->pc & SPU_LS_MASK);
    if (fn) fn(ctx);
}

void spu_restart_dispatch(spu_context* ctx) { (void)ctx; bench_restart_calls++; }
void spu_halt(spu_context* ctx) { (void)ctx; bench_halt_calls++; }
void yz_lockstep_tick(spu_context* ctx) { (void)ctx; bench_tick_calls++; }
void spu_check_stack_reset(spu_context* ctx, void (*fn)(spu_context*)) { (void)fn;
    if (bench_raise_at_pc && (ctx->pc & SPU_LS_MASK) == bench_raise_at_pc) {
        ctx->int_enable = 1; ctx->event_status = 1; ctx->event_mask = 1;
    }
    bench_stack_calls++; }
uint32_t spu_interp_run_until(spu_context* ctx, uint32_t start_lsa, uint32_t stop_lsa)
{ (void)ctx; (void)start_lsa; (void)stop_lsa; bench_interp_calls++; return 0; }
