/* SPU_HOP with the production drain loop and resolver: which jumps between lifted blocks skip a
 * step of the loop, and which do not. scripts/check_spu_direct_hops.py runs each scenario. */
#define OWNED_MAIN_NAME hops_base_main
#include "spu_native_owned.c"
#undef main

void spu_overlay_note_get(spu_context*, uint32_t, const uint8_t*, uint32_t);
void spu_irq_regs_save(spu_context*);

/* Each write of the pending target in this file counts one jump that takes the loop. */
typedef void (*hop_fn)(spu_context*);
static unsigned long long loop_jumps, block_calls;
static hop_fn* counted(void);
static hop_fn* counted(void) { ++loop_jumps; return &g_spu_trampoline_fn; }
#define g_spu_trampoline_fn (*counted())

static unsigned rounds, event_round, drop_round, save_round, single_round;
static int to_return, far_calls;
static uint32_t far_target;

static void func_A(spu_context*);
static void func_B(spu_context*);
static void func_far(spu_context*);
static void func_at_return(spu_context* ctx) { far_calls += 100; SPU_RET(ctx); }

static void func_A(spu_context* ctx) {
    ++block_calls;
    const unsigned round = ++ctx->gpr[3]._u32[0];
    ctx->event_status = 0;
    if (round == event_round) ctx->event_status = 1;
    if (round == drop_round) spu_overlay_note_get(ctx, 0x10000, ctx->ls + 0x4000, 16);
    if (round == save_round) spu_irq_regs_save(ctx);
    if (round == single_round) spu_hops_single(ctx, 1);
    if (round >= rounds) {
        if (to_return) { SPU_HOP(ctx, 0x4018, func_at_return); }
        if (far_target) { SPU_HOP(ctx, far_target, func_far); }
        SPU_RET(ctx);
    }
    SPU_HOP(ctx, 0x4010, func_B);
}
static void func_B(spu_context* ctx) {
    ++block_calls;
    ctx->gpr[4]._u32[0] += ctx->gpr[3]._u32[0];
    SPU_HOP(ctx, 0x4000, func_A);
}
static void func_far(spu_context* ctx) { ++far_calls; SPU_RET(ctx); }

static void expect(const char* what, unsigned long long value, unsigned long long least, unsigned long long most) {
    if (value >= least && value <= most) return;
    fprintf(stderr, "FAIL %s=%llu expected %llu to %llu\n", what, value, least, most);
    exit(1);
}

int main(int argc, char** argv) {
#ifdef _WIN32
    _set_error_mode(_OUT_TO_STDERR);_set_abort_behavior(0,_WRITE_ABORT_MSG|_CALL_REPORTFAULT);
#endif
    OWNED_CHECK(argc == 3);
    const char* mode = argv[1];
    const int open = atoi(argv[2]);          /* 1: the option is on, and nothing forbids the range */
    const int job = !strncmp(mode, "job", 3);
    spu_context_init(&ctx, 0);
    ctx.image_id = job ? 25 : 77; ctx.policy_mode = !job; ctx.img_ls_base = job ? 0 : 0x200;
    ctx.status = SPU_STATUS_RUNNING;
    ctx.gpr[0] = spu_link(0x204);
    word(0x4000, 0x35000000); word(0x4010, 0x35000000);   /* bi r0: the code after a dropped owner */
    if (!job) {
        ctx.resident_code[1].lsa = 0x4000; ctx.resident_code[1].size = 0x20; ctx.resident_code[1].image_id = 25;
    }
    spu_begin_image(25);
    spu_register_function(0x4000, func_A); spu_register_function(0x4010, func_B);
    spu_register_function(0x4018, func_at_return); spu_register_function(0x5000, func_far);
    rounds = 1000;
    uint32_t back = 0x204;
    unsigned long long most = 1;            /* jumps that may take the loop with an open range */
    if (!strcmp(mode, "policy") || !strcmp(mode, "job")) { rounds = 3000000; }
    else if (!strcmp(mode, "event") || !strcmp(mode, "job-event")) { ctx.int_enable = 1; ctx.event_mask = 1; event_round = 500; most = 3; }   /* the event stays for two jumps */
    else if (!strcmp(mode, "saved") || !strcmp(mode, "job-saved")) { save_round = 500; }
    else if (!strcmp(mode, "single") || !strcmp(mode, "job-single")) { single_round = 500; }
    else if (!strcmp(mode, "dropped")) { drop_round = 500; }
    else if (!strcmp(mode, "return") || !strcmp(mode, "job-return")) { to_return = 1; back = 0x4018; ctx.gpr[0] = spu_link(0x4018); most = 2; }
    else if (!strcmp(mode, "far")) {
        far_target = 0x5000; most = 2;
        ctx.resident_code[2].lsa = 0x5000; ctx.resident_code[2].size = 8; ctx.resident_code[2].image_id = 26;
        spu_begin_image(26); spu_register_function(0x5000, func_far);
    }
    else if (!strcmp(mode, "overlap")) {
        ctx.resident_code[2].lsa = 0x401C; ctx.resident_code[2].size = 0x10; ctx.resident_code[2].image_id = 26;
    }
    else if (!strcmp(mode, "no-return")) { }
    else if (!strcmp(mode, "job-start")) {
        /* A run opens the range before the first loop; LS 0 stays out of it. */
        (void)spu_ls_read128(&ctx, 0x4000); spu_job_dump_probe(&ctx, 0x4000); (void)spu_admission();
        ctx.pc = 0x4000; func_A(&ctx); spu_drain_call(&ctx, 0x204);   /* the options are read */
        ctx.hop_len = 0;
        spu_hops_open_job(&ctx);
        expect("open at 0x4000", (unsigned)spu_hop_is_open(&ctx, 0x4000), (unsigned)open, (unsigned)open);
        expect("open at the end", (unsigned)spu_hop_is_open(&ctx, SPU_LS_SIZE - 4), (unsigned)open, (unsigned)open);
        expect("open at 0", (unsigned)spu_hop_is_open(&ctx, 0), 0, 0);
        ctx.policy_mode = 1; ctx.hop_len = 0;
        spu_hops_open_job(&ctx);
        expect("policy context", ctx.hop_len, 0, 0);
        printf("PASS %s\n", mode);
        return 0;
    }
    else { fprintf(stderr, "unknown scenario %s\n", mode); return 2; }

    (void)spu_ls_read128(&ctx, 0x4000); spu_job_dump_probe(&ctx, 0x4000);   /* as the first transfer of a run does */
    ctx.pc = 0x4000; ctx.host_depth = 1;
#undef g_spu_trampoline_fn
    g_spu_trampoline_fn = func_A;
#define g_spu_trampoline_fn (*counted())
    if (!strcmp(mode, "no-return")) {
        /* The innermost drain is gone and its caller has not put the return address back. */
        spu_drain_call(&ctx, 0x204);
        OWNED_CHECK(!open || ctx.hop_len);
        OWNED_CHECK(ctx.drain_ret_pc == 0);
        OWNED_CHECK(!spu_hop_is_open(&ctx, 0x4010));
        ctx.drain_ret_pc = 0x204;
        expect("open", (unsigned)spu_hop_is_open(&ctx, 0x4010), (unsigned)open, (unsigned)open);
        expect("open below", (unsigned)spu_hop_is_open(&ctx, 0x3FFC), 0, 0);
        expect("open at the last word", (unsigned)spu_hop_is_open(&ctx, 0x401C), (unsigned)open, (unsigned)open);
        expect("open behind", (unsigned)spu_hop_is_open(&ctx, 0x4020), 0, 0);
        printf("PASS %s\n", mode);
        return 0;
    }
    spu_drain_call(&ctx, back);
    const unsigned long long jumps = loop_jumps;
    OWNED_CHECK((ctx.pc & SPU_LS_MASK) == back);
    if (!strcmp(mode, "dropped") || !strcmp(mode, "saved") || !strcmp(mode, "event")) {
        /* Round 500 drops the owner, saves the interrupt state or raises an event. Its jump must
         * take the loop, which keeps the lifted code out from there: the interpreter runs the
         * `bi r0` at B. */
        expect("rounds", ctx.gpr[3]._u32[0], 500, 500);
        expect("sum", ctx.gpr[4]._u32[0], 499u * 500u / 2u, 499u * 500u / 2u);
        if (strcmp(mode, "event")) expect("range", ctx.hop_len, 0, 0);
        expect("loop jumps", jumps, open ? 1 : 999, open ? 2 : 1000);
        printf("PASS %s\n", mode);
        return 0;
    }
    expect("rounds", ctx.gpr[3]._u32[0], rounds, rounds);
    expect("sum", ctx.gpr[4]._u32[0], (uint32_t)((unsigned long long)(rounds - 1) * rounds / 2), (uint32_t)((unsigned long long)(rounds - 1) * rounds / 2));
    expect("blocks", block_calls, 2ull * rounds - 1, 2ull * rounds - 1);
    /* Each jump is one step, with the loop or without it. */
    const unsigned long long steps = 2ull * rounds - 1 + (job ? to_return : 0) + (far_target != 0);
    expect("steps", ctx.steps, steps, steps);
    /* A policy context returns at the address, a job context runs the block there. */
    expect("far calls", (unsigned)far_calls, to_return && job ? 100 : far_target ? 1 : 0, to_return && job ? 100 : far_target ? 1 : 0);
    if (!strcmp(mode, "job-saved") || !strcmp(mode, "single") || !strcmp(mode, "job-single"))
        expect("loop jumps", jumps, open ? 999 : 1998, open ? 1002 : 1999);   /* from round 500 on */
    else if (open) expect("loop jumps", jumps, strstr(mode, "event") ? 1 : 0, most);
    else expect("loop jumps", jumps, 2ull * rounds - 2, 2ull * rounds);
    printf("PASS %s jumps=%llu\n", mode, jumps);
    return 0;
}
