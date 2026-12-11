/* Stubs for the runtime units that the drain fixtures do not link. Shared by
 * scripts/bench_spu_drain.py (through bench_spu_drain.c) and
 * scripts/check_spu_drain_diet.py (through spu_drain_diet.c).
 *
 * The defaults hold the state of the measured run: owned jobs on, native services on,
 * no observer, no launch option, no stack-reset entry, no lockstep. The knobs let a
 * fixture change one switch. The counters let a fixture name the stub that ran. */
#ifndef SPU_DRAIN_BENCH_STUBS_H
#define SPU_DRAIN_BENCH_STUBS_H

#include "spu_context.h"

extern int g_spu_ls_watch_n;            /* SPU_LS_WATCH: read and off */
extern int g_spu_pm_svc_on;             /* SPU_PM_NATIVE_SVC */
extern int g_spu_job_dump;              /* the job dump is off */
extern uint8_t* vm_base;

/* Knobs. */
extern int bench_owned_jobs;            /* SPU_NATIVE_OWNED_JOBS of spu_native_owned_enabled */
extern int bench_owned_image;           /* SPU_NATIVE_OWNED_IMAGE of spu_native_owned_image */
extern int bench_owned_observed;        /* the observation switch of spu_native_owned_observed */
/* The functions of the lifted-style unit bench_spu_drain_lifted.c. */
void bench_call_glue(spu_context* ctx);
void bench_call_fast(spu_context* ctx);
void bench_call_outside(spu_context* ctx);
void bench_spu_func_02000(spu_context* ctx);
void bench_spu_func_02040(spu_context* ctx);
void bench_spu_func_02100(spu_context* ctx);
extern int bench_svc_answer;            /* the answer of spu_pm_svc_can_run */
/* The pc at which the stack-reset stub makes an event pending, or 0. */
extern uint32_t bench_raise_at_pc;

/* Counters, cleared by bench_clear_counts. */
extern long bench_svc_calls, bench_drain_done_calls, bench_resolver_calls, bench_stack_calls;
extern long bench_tick_calls, bench_restart_calls, bench_halt_calls, bench_probe_calls;
extern long bench_lookup_calls, bench_interp_calls;

/* The lifted entries by LS address, or 0. */
typedef void (*spu_fn)(spu_context*);
spu_fn bench_entry(uint32_t lsa);
void bench_clear_counts(void);

#endif
