/* Shared declarations of the host diet behavior fixtures. No game input.
 * scripts/fixtures/spu_host_diet.c is the harness and spu_host_diet_lifted.c is the
 * lifted-style unit. scripts/check_spu_host_diet.py builds both with the production
 * spu_drain.c and spu_float_simd.c. */
#ifndef SPU_HOST_DIET_H
#define SPU_HOST_DIET_H

#include "spu_call_path_stubs.h"

/* The lifted entry of the unit for an LS address, or 0. */
spu_fn diet_entry(uint32_t lsa);
void diet_clear_counts(void);

/* Lifted calls. The callee of each call runs through the loop of the drain body. */
void diet_call_named(spu_context* ctx);      /* the callee hops through named trampolines */
void diet_call_flag(spu_context* ctx);       /* the same; each function sets an MXCSR flag */
void diet_call_resolver(spu_context* ctx);   /* the callee hops through the resolver */
void diet_call_irq(spu_context* ctx);        /* the callee hops once; an interrupt is pending */
void diet_call_refused(spu_context* ctx);    /* the callee hops to a target that no lookup knows */

/* Counters, cleared by diet_clear_counts. */
extern long diet_named_runs, diet_flag_runs, diet_irq_b_runs, diet_handler_runs;
extern long diet_handler_exits, diet_target_runs;
#endif
