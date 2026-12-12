/* Stubs for the runtime units that the call path fixtures do not link. Used by
 * scripts/bench_spu_call_path.py (through bench_spu_call_path.c).
 *
 * The defaults hold the state of the measured run: owned jobs on, native services on,
 * no observer, no launch option, no stack-reset entry, no lockstep. The knobs let the
 * harness change one switch. The counters let the harness name the stub that ran. */
#ifndef SPU_CALL_PATH_STUBS_H
#define SPU_CALL_PATH_STUBS_H

#include "spu_context.h"

extern int g_spu_ls_watch_n;            /* SPU_LS_WATCH: read and off */
extern int g_spu_pm_svc_on;             /* SPU_PM_NATIVE_SVC */
extern int g_spu_job_dump;              /* the job dump is off */
extern uint8_t* vm_base;

/* Knobs. */
extern int bench_owned_jobs;            /* SPU_NATIVE_OWNED_JOBS of spu_native_owned_enabled */
extern int bench_owned_image;           /* SPU_NATIVE_OWNED_IMAGE of spu_native_owned_image */
extern int bench_owned_observed;        /* the observation switch of spu_native_owned_observed */
extern int bench_svc_answer;            /* the answer of spu_pm_svc_can_run */

/* The functions of the lifted-style unit bench_spu_call_path_lifted.c. */
void bench_call_glue(spu_context* ctx);
void bench_call_fast(spu_context* ctx);
void bench_call_resolver(spu_context* ctx);
void bench_spu_func_02000(spu_context* ctx);
void bench_spu_func_02040(spu_context* ctx);
void bench_spu_func_02080(spu_context* ctx);
void bench_spu_func_020C0(spu_context* ctx);
void bench_spu_func_02100(spu_context* ctx);

/* A lifted function. */
typedef void (*spu_fn)(spu_context*);

/* The lifted entry of an LS address, or 0. */
spu_fn bench_entry(uint32_t lsa);

/* A lifted entry outside the table of bench_entry, or 0. The host diet fixtures set
 * it. Default 0. */
extern spu_fn (*bench_entry_hook)(uint32_t lsa);

/* Counters, cleared by bench_clear_counts. */
extern long bench_svc_calls, bench_drain_done_calls, bench_resolver_calls, bench_stack_calls;
extern long bench_tick_calls, bench_restart_calls, bench_halt_calls, bench_probe_calls;
extern long bench_lookup_calls, bench_interp_calls;
void bench_clear_counts(void);

#endif
