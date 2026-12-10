/* Timing harness of scripts/bench_spu_drain.py.
 *
 * It links the production spu_drain.c and spu_float_simd.c with the lifted-style unit
 * bench_spu_drain_lifted.c and with the stubs of spu_drain_bench_stubs.c. No game
 * input; no performance claim for the game. */
#include "spu_native_owned.h"
#include "spu_drain_bench_stubs.h"
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#ifdef _WIN32
#include <windows.h>
#else
#include <time.h>
#endif

static spu_context* ctx;

/* Context states. `job` is a job context: the drain makes no gate call. `owner` is a
 * policy context with a resident owner that holds the two hop addresses 0x2000 and
 * 0x2040. `pass` is a policy context with the policy pass on and no owner: its window
 * [0x1400, 0x2100) holds the hop addresses. 0x2100 is outside the owner and the window. */
static void set_job(void)
{
    ctx->policy_mode = 0; ctx->image_id = 210;
    ctx->resident_code[0].image_id = 0; ctx->pm_pass_end = 0;
}

static void set_owner(void)
{
    ctx->policy_mode = 1; ctx->image_id = 200; ctx->img_ls_base = 0xA00; ctx->pm_pass_end = 0;
    ctx->resident_code[0].lsa = 0x2000; ctx->resident_code[0].size = 0x100;
    ctx->resident_code[0].image_id = 200;
}

static void set_pass(void)
{
    ctx->policy_mode = 1; ctx->image_id = 200; ctx->img_ls_base = 0xA00;
    ctx->resident_code[0].image_id = 0;
    ctx->pm_pass_end = 0x2100;
}

static void reset_thread(void)
{
    g_spu_trampoline_fn = 0;
    ctx->drain_ret_pc = 0; ctx->irq_frame = 0; ctx->irq_saved = 0;
    g_spu_svc_scope.ctx = 0;
}

/* The admission word of the measured run, made by the production reader. */
static void take_admission(void)
{
    g_spu_ls_watch_n = 0; g_spu_ls_probe = 0; g_spu_smc_watch = 0; g_spu_job_dump = -1;
    g_yz_lockstep_on = 0; g_spu_stack_reset_n = 0; g_spu_launch_options = SPU_LAUNCH_INIT;
    g_spu_native_owned_mode = 2; g_spu_native_owned_observed = 1; g_spu_native_owned_image = 1;
    g_spu_pm_svc_on = 1;
    spu_admission_retake();
    (void)spu_admission();
}

/* No stub ran in a timing case: each hop went through the gate and the lifted entry. */
static int quiet(void)
{
    return bench_resolver_calls == 0 && bench_svc_calls == 0 && bench_tick_calls == 0 &&
           bench_stack_calls == 0 && bench_restart_calls == 0 && bench_halt_calls == 0 &&
           bench_probe_calls == 0 && bench_lookup_calls == 0 && bench_interp_calls == 0;
}

static double now_s(void)
{
#ifdef _WIN32
    LARGE_INTEGER c, f;
    QueryPerformanceCounter(&c);
    QueryPerformanceFrequency(&f);
    return (double)c.QuadPart / (double)f.QuadPart;
#else
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (double)ts.tv_sec + (double)ts.tv_nsec * 1e-9;
#endif
}

/* ns for one call of `call` with `hops` hops of the lifted unit. */
double bench_measure(void (*call)(spu_context*), uint32_t hops, long iters)
{
    double t0 = now_s();
    for (long i = 0; i < iters; ++i) {
        ctx->gpr[4]._u32[0] = hops;
        call(ctx);
    }
    return (now_s() - t0) / (double)iters * 1e9;
}

int main(int argc, char** argv)
{
    long reps = argc > 1 ? atol(argv[1]) : 7;
    long iters_fast = argc > 2 ? atol(argv[2]) : 200000;
    long iters_hop = argc > 3 ? atol(argv[3]) : 2000;
    uint32_t hops = argc > 4 ? (uint32_t)atol(argv[4]) : 256;
    int failed = 0;
    struct { const char* name; void (*set)(void); void (*call)(spu_context*); uint32_t hops; long iters; } cases[] = {
        { "glue", set_job, bench_call_glue, 0, iters_fast },
        { "fast", set_job, bench_call_fast, 0, iters_fast },
        { "hop-job", set_job, bench_call_fast, hops, iters_hop },
        { "hop-owner", set_owner, bench_call_fast, hops, iters_hop },
        { "hop-pass", set_pass, bench_call_fast, hops, iters_hop },
    };
    ctx = (spu_context*)calloc(1, sizeof(spu_context));
    if (!ctx) return 2;
    spu_context_init(ctx, 0);
    ctx->status = SPU_STATUS_RUNNING;
    ctx->host_depth = 1;
    take_admission();
    printf("admission=0x%X\n", spu_admission());
    for (long rep = 0; rep < reps; ++rep) {
        for (unsigned c = 0; c < sizeof(cases) / sizeof(cases[0]); ++c) {
            double ns;
            cases[c].set();
            reset_thread();
            bench_clear_counts();
            ctx->gpr[4]._u32[0] = cases[c].hops;
            cases[c].call(ctx);
            if (cases[c].hops && ctx->gpr[4]._u32[0] != 0xFFFFFFFFu) {
                printf("FAIL %s: the hop chain stopped early (gpr4 = 0x%X)\n", cases[c].name, ctx->gpr[4]._u32[0]);
                failed = 1;
            }
            ns = bench_measure(cases[c].call, cases[c].hops, cases[c].iters);
            if (!quiet()) {
                printf("FAIL %s: a stub ran (resolver %ld svc %ld tick %ld stack %ld restart %ld halt %ld probe %ld lookup %ld interp %ld)\n",
                       cases[c].name, bench_resolver_calls, bench_svc_calls, bench_tick_calls, bench_stack_calls,
                       bench_restart_calls, bench_halt_calls, bench_probe_calls, bench_lookup_calls, bench_interp_calls);
                failed = 1;
            }
            printf("case=%s rep=%ld ns=%.3f\n", cases[c].name, rep, ns);
        }
    }
    free(ctx);
    return failed;
}
