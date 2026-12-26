/* Lifted-style unit of scripts/bench_spu_call_path.py.
 *
 * The functions copy the form of a generated SPU unit, without game bytes. A direct
 * call is:
 *   ctx->gpr[0] = spu_link(ret); { int32_t _si = (int32_t)ctx->image_id; ctx->host_depth++;
 *     callee(ctx); spu_drain_call(ctx, ret); ctx->host_depth--; spu_img_restore(ctx, _si); }
 * A branch to a known target is:
 *   { ctx->pc = target; g_spu_trampoline_fn = target_fn; return; }
 * A computed branch names the resolver:
 *   { ctx->pc = target; g_spu_trampoline_fn = spu_indirect_branch; return; }
 *
 * gpr[4] word 0 is the hop count that the harness sets before each call. The pair at
 * 0x2000 and 0x2040 hops through named trampolines until the count is zero. The pair
 * at 0x2080 and 0x20C0 does the same through the resolver. Each function then returns
 * to the link register. 0x2100 lies outside the owner of the harness. */
#include "spu_context.h"
#include "spu_helpers.h"

void spu_drain_call(spu_context* ctx, uint32_t return_pc);
void spu_img_restore(spu_context* ctx, int32_t saved_img);

#define BENCH_RETURN_PC 0x204u
#define BENCH_BODY(v) \
    ctx->gpr[2] = spu_ila(0x1E434); \
    ctx->gpr[3] = spu_ila(v); \
    ctx->gpr[5] = spu_ila(0x1630A); \
    ctx->gpr[6] = spu_ila(0x3D363);

void bench_spu_func_02000(spu_context* ctx);
void bench_spu_func_02040(spu_context* ctx);
void bench_spu_func_02080(spu_context* ctx);
void bench_spu_func_020C0(spu_context* ctx);
extern void spu_indirect_branch(spu_context* ctx);

void bench_spu_func_02000(spu_context* ctx) {
    BENCH_BODY(0x3A6DD)
    if (ctx->gpr[4]._u32[0]-- == 0) { SPU_RET(ctx); }
    { ctx->pc = 0x2040; g_spu_trampoline_fn = bench_spu_func_02040; return; }
}

void bench_spu_func_02040(spu_context* ctx) {
    BENCH_BODY(0x2A9C1)
    if (ctx->gpr[4]._u32[0]-- == 0) { SPU_RET(ctx); }
    { ctx->pc = 0x2000; g_spu_trampoline_fn = bench_spu_func_02000; return; }
}

void bench_spu_func_02080(spu_context* ctx) {
    BENCH_BODY(0x3A6DD)
    if (ctx->gpr[4]._u32[0]-- == 0) { SPU_RET(ctx); }
    { ctx->pc = 0x20C0; g_spu_trampoline_fn = spu_indirect_branch; return; }
}

void bench_spu_func_020C0(spu_context* ctx) {
    BENCH_BODY(0x2A9C1)
    if (ctx->gpr[4]._u32[0]-- == 0) { SPU_RET(ctx); }
    { ctx->pc = 0x2080; g_spu_trampoline_fn = spu_indirect_branch; return; }
}

/* A lifted function outside the resident owner: the same body, then a return. */
void bench_spu_func_02100(spu_context* ctx) {
    BENCH_BODY(0x55u)
    SPU_RET(ctx);
}

/* The lifted call without the drain call: the glue of the caller stands alone. */
void bench_call_glue(spu_context* ctx) {
    BENCH_BODY(0x1Fu)
    ctx->gpr[0] = spu_link(BENCH_RETURN_PC); { int32_t _si = (int32_t)ctx->image_id; ctx->host_depth++; bench_spu_func_02000(ctx); ctx->host_depth--; spu_img_restore(ctx, _si); }
    SPU_RET(ctx);
}

/* The lifted call with the drain call. With a hop count of zero the callee returns
 * at once: the fast path of spu_drain_call runs. With a hop count above zero each hop
 * runs through the loop of the drain body. */
void bench_call_fast(spu_context* ctx) {
    BENCH_BODY(0x1Fu)
    ctx->gpr[0] = spu_link(BENCH_RETURN_PC); { int32_t _si = (int32_t)ctx->image_id; ctx->host_depth++; bench_spu_func_02000(ctx); spu_drain_call(ctx, BENCH_RETURN_PC); ctx->host_depth--; spu_img_restore(ctx, _si); }
    SPU_RET(ctx);
}

/* The lifted call with the drain call: each hop of the callee goes to the resolver. */
void bench_call_resolver(spu_context* ctx) {
    BENCH_BODY(0x1Fu)
    ctx->gpr[0] = spu_link(BENCH_RETURN_PC); { int32_t _si = (int32_t)ctx->image_id; ctx->host_depth++; bench_spu_func_02080(ctx); spu_drain_call(ctx, BENCH_RETURN_PC); ctx->host_depth--; spu_img_restore(ctx, _si); }
    SPU_RET(ctx);
}
