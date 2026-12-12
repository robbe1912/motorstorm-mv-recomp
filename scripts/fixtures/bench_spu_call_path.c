/* Timing harness of scripts/bench_spu_call_path.py.
 *
 * It links the production spu_drain.c and spu_float_simd.c with the lifted-style unit
 * bench_spu_call_path_lifted.c and with the stubs of spu_call_path_stubs.c. No game
 * input. The numbers are the cost of this fixture. They are not a frame time of the
 * game.
 *
 * Arguments: reps, iterations of the cases without hops, iterations of the cases with
 * hops, hops per call, hold_scope (1: the SIMD scope is held around each timing loop,
 * as the top-level run of the game holds it), cpu (-1: no thread affinity). */
#include "spu_native_owned.h"
#include "spu_float_simd.h"
#include "spu_call_path_stubs.h"
#ifdef SPU_OWNED_CACHE_BENCH
#include "spu_owned_cache.h"
#endif
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#ifdef _WIN32
#include <windows.h>
#else
#include <time.h>
#endif

static spu_context* ctx;
#ifdef SPU_OWNED_CACHE_BENCH
/* The admission cache fixture (scripts/fixtures/spu_owned_cache.h) in the gate of the
 * hop loop. The harness holds the generation and one cache for its context. */
uint64_t g_spu_owned_generation = 0;
spu_owned_cache g_spu_owned_cache_bench;
/* Each change of the resident list makes the generation +1. */
static void registered(void) { g_spu_owned_generation++; }
#else
static void registered(void) {}
#endif

/* Context states. `job` is a job context: policy_mode is 0, so the drain makes no gate
 * call. `owner` is a policy context with one resident owner [0x2000, 0x2100) of image
 * 200: it holds the four hop addresses and not 0x2100. `pass` is a policy context with
 * no owner and the policy pass on: its window [0x1400, 0x2100) holds the hop addresses. */
static void set_job(void)
{
    ctx->policy_mode = 0; ctx->image_id = 210;
    ctx->resident_code[0].image_id = 0; ctx->pm_pass_end = 0;
    registered();
}

static void set_owner(void)
{
    ctx->policy_mode = 1; ctx->image_id = 200; ctx->img_ls_base = 0xA00; ctx->pm_pass_end = 0;
    ctx->resident_code[0].lsa = 0x2000; ctx->resident_code[0].size = 0x100;
    ctx->resident_code[0].image_id = 200;
    registered();
}

static void set_pass(void)
{
    ctx->policy_mode = 1; ctx->image_id = 200; ctx->img_ls_base = 0xA00;
    ctx->resident_code[0].image_id = 0;
    ctx->pm_pass_end = 0x2100;
    registered();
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

/* Cycles of this thread so far. The count does not change with the load of the other
 * cores, and it does not depend on the clock of the core. */
static uint64_t thread_cycles(void)
{
#ifdef _WIN32
    ULONG64 cycles = 0;
    QueryThreadCycleTime(GetCurrentThread(), &cycles);
    return cycles;
#else
    return 0;
#endif
}

/* ns and thread cycles for one call of `call` with `hops` hops of the lifted unit. */
static void bench_measure(void (*call)(spu_context*), uint32_t hops, long iters, int hold_scope,
                          double* ns, double* cycles)
{
    uint64_t scope = hold_scope ? spu_sf_simd_enter() : 0;
    uint64_t c0 = thread_cycles();
    double t0 = now_s();
    for (long i = 0; i < iters; ++i) {
        ctx->gpr[4]._u32[0] = hops;
        call(ctx);
    }
    double t1 = now_s();
    uint64_t c1 = thread_cycles();
    *ns = (t1 - t0) / (double)iters * 1e9;
    *cycles = (double)(c1 - c0) / (double)iters;
    if (hold_scope) spu_sf_simd_leave(scope);
}

int main(int argc, char** argv)
{
    long reps = argc > 1 ? atol(argv[1]) : 1;
    long iters_fast = argc > 2 ? atol(argv[2]) : 200000;
    long iters_hop = argc > 3 ? atol(argv[3]) : 2000;
    uint32_t hops = argc > 4 ? (uint32_t)atol(argv[4]) : 256;
    int hold_scope = argc > 5 ? atoi(argv[5]) : 1;
    int cpu = argc > 6 ? atoi(argv[6]) : -1;
    int failed = 0;
    /* name, context state, call, hops per call, iterations, 1 when each hop goes to the resolver */
    struct { const char* name; void (*set)(void); void (*call)(spu_context*); uint32_t hops; long iters; int resolver; } cases[] = {
        { "glue", set_job, bench_call_glue, 0, iters_fast, 0 },
        { "fast", set_job, bench_call_fast, 0, iters_fast, 0 },
        { "slow-job-1", set_job, bench_call_fast, 1, iters_fast, 0 },
        { "slow-owner-1", set_owner, bench_call_fast, 1, iters_fast, 0 },
        { "hop-job", set_job, bench_call_fast, hops, iters_hop, 0 },
        { "hop-owner", set_owner, bench_call_fast, hops, iters_hop, 0 },
        { "hop-pass", set_pass, bench_call_fast, hops, iters_hop, 0 },
        { "hop-resolver-job", set_job, bench_call_resolver, hops, iters_hop, 1 },
        { "hop-resolver-owner", set_owner, bench_call_resolver, hops, iters_hop, 1 },
    };
#ifdef _WIN32
    if (cpu >= 0) SetThreadAffinityMask(GetCurrentThread(), (DWORD_PTR)1 << cpu);
#endif
    ctx = (spu_context*)calloc(1, sizeof(spu_context));
    if (!ctx) return 2;
    spu_context_init(ctx, 0);
    ctx->status = SPU_STATUS_RUNNING;
    ctx->host_depth = 1;
    take_admission();
    printf("admission=0x%X scope=%d hops=%u\n", spu_admission(), hold_scope, hops);
    for (long rep = 0; rep < reps; ++rep) {
        for (unsigned c = 0; c < sizeof(cases) / sizeof(cases[0]); ++c) {
            double ns, cycles;
            long expected_resolver, expected_lookup;
            cases[c].set();
            reset_thread();
            bench_clear_counts();
            ctx->gpr[4]._u32[0] = cases[c].hops;
            cases[c].call(ctx);
            /* One call makes `hops` hops. A resolver hop goes to the resolver. */
            expected_resolver = cases[c].resolver ? cases[c].hops : 0;
            if (cases[c].hops && ctx->gpr[4]._u32[0] != 0xFFFFFFFFu) {
                printf("FAIL %s: the hop chain stopped early (gpr4 = 0x%X)\n", cases[c].name, ctx->gpr[4]._u32[0]);
                failed = 1;
            }
            bench_measure(cases[c].call, cases[c].hops, cases[c].iters, hold_scope, &ns, &cycles);
            expected_resolver += (long)cases[c].iters * expected_resolver;
            /* The resolver of a policy context makes one lifted lookup for each of its calls. */
            expected_lookup = cases[c].resolver && ctx->policy_mode ? expected_resolver : 0;
            /* Each hop went through the gate and the lifted entry, or through the
             * resolver: no stub ran beside the resolver hops and their lookups. */
            if (bench_resolver_calls != expected_resolver || bench_lookup_calls != expected_lookup ||
                bench_svc_calls || bench_tick_calls || bench_stack_calls || bench_restart_calls ||
                bench_halt_calls || bench_probe_calls || bench_interp_calls) {
                printf("FAIL %s: stub count (resolver %ld expected %ld, lookup %ld expected %ld, svc %ld, "
                       "tick %ld, stack %ld, restart %ld, halt %ld, probe %ld, interp %ld)\n",
                       cases[c].name, bench_resolver_calls, expected_resolver, bench_lookup_calls, expected_lookup,
                       bench_svc_calls, bench_tick_calls, bench_stack_calls, bench_restart_calls, bench_halt_calls,
                       bench_probe_calls, bench_interp_calls);
                failed = 1;
            }
            printf("case=%s rep=%ld ns=%.3f cyc=%.1f\n", cases[c].name, rep, ns, cycles);
        }
    }
    free(ctx);
    return failed;
}
