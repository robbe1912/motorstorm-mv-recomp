/* Lifted-style unit of the host diet behavior fixtures. No game bytes.
 *
 * The functions copy the form of a generated SPU unit (tools/spu_lifter.py):
 *   direct call: ctx->gpr[0] = spu_link(RET); { int32_t _si = (int32_t)ctx->image_id;
 *                 uint32_t _sr = ctx->drain_ret_pc; ctx->drain_ret_pc = RET;
 *                 ctx->host_depth++; callee(ctx); spu_drain_call(ctx, RET); ctx->host_depth--;
 *                 ctx->drain_ret_pc = _sr; spu_img_restore(ctx, _si); }
 *   branch to a known target: { ctx->pc = TGT; g_spu_trampoline_fn = fn; return; }
 *   computed branch:          { ctx->pc = TGT; g_spu_trampoline_fn = spu_indirect_branch; return; }
 *   return:                   SPU_RET(ctx)
 *   iret:                     interrupts are on and the pc is srr0; the resolver restores
 *                              the register file at the resume pc.
 *
 * The return pc of every call is 0x204. gpr[4] word 0 is the hop count that the harness
 * sets before a call. The addresses:
 *   0x2200 and 0x2240  named trampolines;
 *   0x2280 and 0x22C0  resolver trampolines;
 *   0x2300 and 0x2340  named trampolines; each function sets an MXCSR exception flag;
 *   0x2400 and 0x2440  a named hop to a target that no lookup knows (diet_entry has no
 *                      entry for 0x2440);
 *   0x3000 and 0x3040  one named hop; the interrupt is pending before the second function;
 *   0x3100             the interrupt handler: it acknowledges the event and makes a call;
 *   0x3140             the called function: an iret. */
#include <emmintrin.h>
#include "spu_context.h"
#include "spu_helpers.h"
#include "spu_host_diet.h"

void spu_drain_call(spu_context* ctx, uint32_t return_pc);
void spu_img_restore(spu_context* ctx, int32_t saved_img);

#define DIET_RETURN_PC 0x204u
#define DIET_CALL(callee) \
    ctx->gpr[0] = spu_link(DIET_RETURN_PC); \
    { int32_t _si = (int32_t)ctx->image_id; uint32_t _sr = ctx->drain_ret_pc; \
      ctx->drain_ret_pc = DIET_RETURN_PC; ctx->host_depth++; \
      callee; spu_drain_call(ctx, DIET_RETURN_PC); ctx->host_depth--; \
      ctx->drain_ret_pc = _sr; spu_img_restore(ctx, _si); }
#define DIET_HOP_OR_RETURN \
    if (ctx->gpr[4]._u32[0]-- == 0) { SPU_RET(ctx); }

long diet_named_runs, diet_flag_runs, diet_irq_b_runs, diet_handler_runs;
long diet_handler_exits, diet_target_runs;

void diet_clear_counts(void)
{
    diet_named_runs = diet_flag_runs = diet_irq_b_runs = diet_handler_runs = 0;
    diet_handler_exits = diet_target_runs = 0;
}

void diet_spu_func_2240(spu_context* ctx);
void diet_spu_func_2340(spu_context* ctx);
void diet_spu_func_2440(spu_context* ctx);
void diet_spu_func_3040(spu_context* ctx);
void diet_spu_func_3140(spu_context* ctx);

void diet_spu_func_2200(spu_context* ctx)
{
    diet_named_runs++;
    DIET_HOP_OR_RETURN
    { ctx->pc = 0x2240; g_spu_trampoline_fn = diet_spu_func_2240; return; }
}

void diet_spu_func_2240(spu_context* ctx)
{
    diet_named_runs++;
    DIET_HOP_OR_RETURN
    { ctx->pc = 0x2200; g_spu_trampoline_fn = diet_spu_func_2200; return; }
}

void diet_spu_func_2280(spu_context* ctx)
{
    DIET_HOP_OR_RETURN
    { ctx->pc = 0x22C0; g_spu_trampoline_fn = spu_indirect_branch; return; }
}

void diet_spu_func_22C0(spu_context* ctx)
{
    DIET_HOP_OR_RETURN
    { ctx->pc = 0x2280; g_spu_trampoline_fn = spu_indirect_branch; return; }
}

void diet_spu_func_2300(spu_context* ctx)
{
    diet_flag_runs++;
    _mm_setcsr(_mm_getcsr() | 0x10u);   /* a masked exception raised a sticky flag */
    DIET_HOP_OR_RETURN
    { ctx->pc = 0x2340; g_spu_trampoline_fn = diet_spu_func_2340; return; }
}

void diet_spu_func_2340(spu_context* ctx)
{
    diet_flag_runs++;
    _mm_setcsr(_mm_getcsr() | 0x20u);
    DIET_HOP_OR_RETURN
    { ctx->pc = 0x2300; g_spu_trampoline_fn = diet_spu_func_2300; return; }
}

void diet_spu_func_2400(spu_context* ctx)
{
    { ctx->pc = 0x2440; g_spu_trampoline_fn = diet_spu_func_2440; return; }
}

void diet_spu_func_2440(spu_context* ctx)
{
    diet_target_runs++;
    SPU_RET(ctx);
}

void diet_spu_func_3000(spu_context* ctx)
{
    { ctx->pc = 0x3040; g_spu_trampoline_fn = diet_spu_func_3040; return; }
}

void diet_spu_func_3040(spu_context* ctx)
{
    diet_irq_b_runs++;
    SPU_RET(ctx);
}

/* The interrupt handler. It acknowledges the event, changes a register, and makes a
 * lifted call. The called function makes the iret. The drain call of the nested call
 * returns here only when the iret does not jump into the frame that took the interrupt. */
void diet_spu_func_3100(spu_context* ctx)
{
    diet_handler_runs++;
    ctx->event_status = 0;
    ctx->gpr[7]._u32[0] = 0x77;
    DIET_CALL(diet_spu_func_3140(ctx))
    diet_handler_exits++;
    SPU_RET(ctx);
}

/* The last function of the handler: an iret. Interrupts are on and the pc is the
 * interrupt return pc. The resolver restores the register file there. */
void diet_spu_func_3140(spu_context* ctx)
{
    ctx->int_enable = 1;
    ctx->pc = ctx->srr0 & SPU_LS_MASK;
    g_spu_trampoline_fn = spu_indirect_branch;
    return;
}

spu_fn diet_entry(uint32_t lsa)
{
    switch (lsa) {
    case 0x2200: return diet_spu_func_2200;
    case 0x2240: return diet_spu_func_2240;
    case 0x2280: return diet_spu_func_2280;
    case 0x22C0: return diet_spu_func_22C0;
    case 0x2300: return diet_spu_func_2300;
    case 0x2340: return diet_spu_func_2340;
    case 0x2400: return diet_spu_func_2400;
    case 0x3000: return diet_spu_func_3000;
    case 0x3040: return diet_spu_func_3040;
    case 0x3100: return diet_spu_func_3100;
    case 0x3140: return diet_spu_func_3140;
    default: return 0;   /* 0x2440: the target of the refused hop has no entry */
    }
}

void diet_call_named(spu_context* ctx) { DIET_CALL(diet_spu_func_2200(ctx)) }
void diet_call_flag(spu_context* ctx) { DIET_CALL(diet_spu_func_2300(ctx)) }
void diet_call_resolver(spu_context* ctx) { DIET_CALL(diet_spu_func_2280(ctx)) }
void diet_call_refused(spu_context* ctx) { DIET_CALL(diet_spu_func_2400(ctx)) }
void diet_call_irq(spu_context* ctx) { DIET_CALL(diet_spu_func_3000(ctx)) }
