/* Kernel-home pass (SPU_PM_HOME_PASS) through the real module loader,
 * interrupt take, interpreter, drain and owned gate. An authored policy
 * image loads at LS 0xA00 through spu_run_policy_module. Its lifted
 * functions are authored in the shapes of the lifter's output, call
 * brackets included. The main loop writes the outbound interrupt mailbox:
 * the host hook raises the stall-and-notify event and plants the vector at
 * LS 0. The glue at 0xA2C calls a stub that has no lifted entry and the
 * handler, then returns with iret. Each run reports the guest result, the
 * compiled calls, the admitted window and four decisions of the gate. */
#define FIXTURE_REAL_SPU_ALIAS 1
#define FIXTURE_REAL_MS_NOW 1
#define main existing_handoff_main
#include "spu_interpreter_handoff.c"
#undef main
#include "spu_native_owned.h"
#include "spu_workload.h"

#define IMG 3
#define BASE 0xA00u
#define HP_CHECK(x) do { if (!(x)) { fprintf(stderr,"FAIL %s:%d: %s\n",__FILE__,__LINE__,#x); exit(1); } } while (0)
void spu_begin_image(int image_id);                               /* spu_channels.c */
void spu_register_function(uint32_t addr, void (*fn)(spu_context*));
extern int (*g_spu_user_event_hook)(spu_context*, uint32_t);
void spu_wrch(spu_context* ctx, uint32_t channel, u128 value);  /* channel ABI of lifted code: no header declares it */
spu_lifted_fn spu_lookup(uint32_t addr, int image_id);          /* spu_channels.c (exported) */
#define HP_SIZE 0xC30u                /* image [0xA00, 0x1630) */
#define OUT_MBOX 30                   /* SPU_WrOutIntrMbox */
unsigned long long ps3_ms_now(void) { return 0; }

static unsigned raised, armed, corrupt_step, corrupted, rearm;
static unsigned n_a00, n_a2c, n_a40, n_a60, n_1400, n_1440, n_1500;
static uint32_t count_before, raised_before;
static spu_context* seen;
static const uint8_t* image;

static uint64_t fnv(const uint8_t* p, uint32_t n) {
    uint64_t h = 1469598103934665603ULL;
    for (uint32_t i = 0; i < n; i++) h = (h ^ p[i]) * 1099511628211ULL;
    return h;
}
static void pputw(uint8_t* ls, uint32_t at, uint32_t w) {
    ls[at] = (uint8_t)(w >> 24); ls[at+1] = (uint8_t)(w >> 16); ls[at+2] = (uint8_t)(w >> 8); ls[at+3] = (uint8_t)w;
}
static uint32_t lsw(const uint8_t* ls, uint32_t at) {
    return ((uint32_t)ls[at] << 24) | ((uint32_t)ls[at+1] << 16) | ((uint32_t)ls[at+2] << 8) | ls[at+3];
}
static void forbidden(const char* what) {
    fprintf(stderr, "FORBIDDEN compiled policy %s\n", what); exit(2);
}
static int event_hook(spu_context* c, uint32_t v) {
    seen = c;
    if (v == 0xFFFFFFFFu) {                 /* the handler wrote: the event is served */
        c->event_status &= ~2u;
        if (rearm && (lsw(c->ls, 0x1600) & 1)) { c->event_status |= 2u; ++armed; }
        return 1;
    }
    if (corrupt_step && !corrupted && raised_before + raised >= corrupt_step) {
        pputw(c->ls, 0xA44, 0x3102A000);     /* brasl $r0,0x1500: the same call with other bytes */
        corrupted = 1;
    }
    pputw(c->ls, 0, 0x30014580);             /* bra 0xA2C: the interrupt vector */
    c->event_mask = 2u; c->int_enable = 1; c->event_status |= 2u; ++raised;
    return 1;
}

/* Lifted functions of the image, in the shapes of the lifter's output. */
static void home_a40(spu_context* c);
static void home_a60(spu_context* c);
static void win_1400(spu_context* c);
static void win_1440(spu_context* c);
static void win_1500(spu_context* c);
#define HOP(at, fn) do { c->pc = (at); g_spu_trampoline_fn = (fn); return; } while (0)
#define BRACKET(link, body) do { int32_t _si = (int32_t)c->image_id; uint32_t _sr = c->drain_ret_pc; \
    c->drain_ret_pc = (link); c->host_depth++; body; spu_drain_call(c, (link)); c->host_depth--; \
    c->drain_ret_pc = _sr; spu_img_restore(c, _si); } while (0)

static void entry(spu_context* c) {                   /* 0xA00 */
    ++n_a00;                                           /* il $r5,0; ilhu/iohl $r9,0x12345678 */
    c->gpr[5] = spu_il(0);                             /* ila $r0,0x1400; bi $r0 */
    c->gpr[9] = spu_iohl(spu_ilhu(0x1234), 0x5678);
    HOP(0x1400, win_1400);
}
static void home_a2c(spu_context* c) {                 /* 0xA2C */
    ++n_a2c;                                           /* ila $r2,0xE40; ila $r3,0x1500; br 0xA40 */
    c->gpr[2] = spu_ila(0xE40);
    c->gpr[3] = spu_ila(0x1500);
    HOP(0xA40, home_a40);
}
static void home_a40(spu_context* c) {                 /* 0xA40 */
    ++n_a40;
    c->gpr[0] = spu_link(0xA44);                       /* bisl $r0,$r2: a stub with no lifted entry */
    BRACKET(0xA44, { c->pc = c->gpr[2]._u32[0]; spu_indirect_branch(c); });
    c->gpr[0] = spu_link(0xA48);                       /* brsl $r0,0x1500: the handler */
    BRACKET(0xA48, win_1500(c));
    HOP(0xA60, home_a60);                              /* br 0xA60 */
}
static void home_a60(spu_context* c) {                 /* 0xA60: iret $r0 */
    ++n_a60;
    c->int_enable = 1; c->pc = c->srr0; g_spu_trampoline_fn = spu_indirect_branch; return;
}
static void win_1400(spu_context* c) {                 /* stqa $r5,0x15F0; wrch out,$r5; ila $r0,0x1440; bi $r0 */
    ++n_1400;
    spu_ls_write128(c, 0x15F0, c->gpr[5]);
    spu_wrch(c, OUT_MBOX, c->gpr[5]);
    HOP(0x1440, win_1440);
}
static void win_1440(spu_context* c) {                 /* ai $r5,$r5,1; ceqi $r3,$r5,6; brnz $r3,0x1458; ila $r0,0x1400; bi $r0 */
    ++n_1440;
    c->gpr[5] = spu_ai(c->gpr[5], 1);
    c->gpr[3] = spu_ceqi(c->gpr[5], 6);
    if (c->gpr[3]._u32[0]) goto loc_01458;
    HOP(0x1400, win_1400);
loc_01458:                                             /* ilhu/iohl $r4,0x12345678; ceq $r3,$r9,$r4; stqa $r3,0x1610; ila $r0,0x9C0; bi $r0 */
    c->gpr[4] = spu_iohl(spu_ilhu(0x1234), 0x5678);
    c->gpr[3] = spu_ceq(c->gpr[9], c->gpr[4]);
    spu_ls_write128(c, 0x1610, c->gpr[3]);
    c->gpr[0] = spu_ila(0x9C0);                        /* stop 0 in the kernel area ends the module */
    SPU_RET(c);
}
static void win_1500(spu_context* c) {                 /* lqa $r3,0x1600; ai $r3,$r3,1; stqa $r3,0x1600; il $r9,-1; wrch out,$r9; bi $r0 */
    ++n_1500;
    c->gpr[3] = spu_ai(spu_ls_read128(c, 0x1600), 1);
    spu_ls_write128(c, 0x1600, c->gpr[3]);
    c->gpr[9] = spu_il(-1);
    spu_wrch(c, OUT_MBOX, c->gpr[9]);
    SPU_RET(c);
}

static void program(uint8_t* img) {
    #define W(ls, w) pputw(img, (ls) - BASE, (w))
    W(0xA00, 0x40800005); /* il $r5,0 */
    W(0xA04, 0x41091A09); /* ilhu $r9,0x1234 */
    W(0xA08, 0x60AB3C09); /* iohl $r9,0x5678 */
    W(0xA0C, 0x420A0000); /* ila $r0,0x1400 */
    W(0xA10, 0x35000000); /* bi $r0 */
    W(0xA2C, 0x42072002); /* ila $r2,0xE40: the stub has no lifted entry */
    W(0xA30, 0x420A8003); /* ila $r3,0x1500 */
    W(0xA34, 0x32000180); /* br 0xA40 */
    W(0xA40, 0x35200100); /* bisl $r0,$r2 */
    W(0xA44, 0x33015780); /* brsl $r0,0x1500 */
    W(0xA48, 0x32000300); /* br 0xA60 */
    W(0xA60, 0x35400000); /* iret $r0 */
    W(0xE40, 0x422D2D03); /* ila $r3,0x5A5A: the stub */
    W(0xE44, 0x2082C403); /* stqa $r3,0x1620 */
    W(0xE48, 0x35000000); /* bi $r0 */
    W(0x1400, 0x2082BE05); /* stqa $r5,0x15F0 */
    W(0x1404, 0x21A00F05); /* wrch SPU_WrOutIntrMbox,$r5 */
    W(0x1408, 0x420A2000); /* ila $r0,0x1440 */
    W(0x140C, 0x35000000); /* bi $r0 */
    W(0x1440, 0x1C004285); /* ai $r5,$r5,1 */
    W(0x1444, 0x7C018283); /* ceqi $r3,$r5,6 */
    W(0x1448, 0x21000203); /* brnz $r3,0x1458 */
    W(0x144C, 0x420A0000); /* ila $r0,0x1400 */
    W(0x1450, 0x35000000); /* bi $r0 */
    W(0x1458, 0x41091A04); /* ilhu $r4,0x1234 */
    W(0x145C, 0x60AB3C04); /* iohl $r4,0x5678 */
    W(0x1460, 0x78010483); /* ceq $r3,$r9,$r4 */
    W(0x1464, 0x2082C203); /* stqa $r3,0x1610 */
    W(0x1468, 0x4204E000); /* ila $r0,0x9C0: exit to kernel */
    W(0x146C, 0x35000000); /* bi $r0 */
    W(0x1500, 0x3082C003); /* lqa $r3,0x1600 */
    W(0x1504, 0x1C004183); /* ai $r3,$r3,1 */
    W(0x1508, 0x2082C003); /* stqa $r3,0x1600 */
    W(0x150C, 0x40FFFF89); /* il $r9,-1 */
    W(0x1510, 0x21A00F09); /* wrch SPU_WrOutIntrMbox,$r9 */
    W(0x1514, 0x35000000); /* bi $r0 */
    #undef W
}

static int reason(spu_context* c, uint32_t pc) {
    const int r = spu_native_owned_stop_reason(c, pc);
    HP_CHECK(spu_native_owned_run_ok(c, pc) == (r == 0));   /* the two forms of the stop list agree */
    return r;
}
static spu_context job, policy;
static void run(void) {
    raised = armed = 0; n_a00 = n_a2c = n_a40 = n_a60 = n_1400 = n_1440 = n_1500 = 0; seen = NULL;
    spu_run_policy_module(entry, IMG, image, HP_SIZE, 0x1234, 0, 0x1000, 0);
    HP_CHECK(seen != NULL);
    HP_CHECK(seen->host_depth == 0 && !seen->irq_saved && seen->irq_frame == NULL);
    const uint32_t count = lsw(seen->ls, 0x1600) - count_before, raises = raised;
    count_before = lsw(seen->ls, 0x1600); raised_before += raises;
    /* A job context with the proven hash and the proven bytes, at the glue. */
    job = *seen; job.policy_mode = 0; job.int_enable = 0; job.irq_saved = 0; job.irq_frame = NULL;
    const int g1 = reason(&job, 0xA2C);
    /* The policy context inside its interrupt: at the glue, above the span, in the lifted handler. */
    policy = *seen; policy.irq_saved = 1; policy.irq_frame = (void*)1; policy.int_enable = 0;
    const int g2 = reason(&policy, 0xA2C), g3 = reason(&policy, 0xB00), g4 = reason(&policy, 0x1500);
    printf("RUN raised=%u count=%u flag=%08X hook=%08X pass_end=%05X home=%d armed=%u a00=%u a2c=%u a40=%u "
           "a60=%u w1400=%u w1440=%u w1500=%u gate=%d,%d,%d,%d\n", raises, count, lsw(seen->ls, 0x1610),
           lsw(seen->ls, 0x1620), seen->pm_pass_end, seen->pm_home_hash != 0, armed, n_a00, n_a2c, n_a40,
           n_a60, n_1400, n_1440, n_1500, g1, g2, g3, g4);
}

int main(int argc, char** argv) {
#ifdef _WIN32
    _set_error_mode(_OUT_TO_STDERR); _set_abort_behavior(0, _WRITE_ABORT_MSG | _CALL_REPORTFAULT);
#endif
    HP_CHECK(argc == 2);
    const char* mode = argv[1];
    if (!strcmp(mode, "env")) { printf("%d\n", spu_owned_pm_home_pass()); return 0; }
    rearm = !strcmp(mode, "rearm");
    corrupt_step = !strcmp(mode, "corrupt") ? 1 : 0;

    static uint8_t bytes[HP_SIZE];
    memset(bytes, 0, sizeof bytes);
    program(bytes);
    image = bytes;
    uint64_t key = fnv(bytes, sizeof bytes);
    if (!strcmp(mode, "mismatch")) key ^= 1;                         /* the registry holds another key */
    spu_workload_register_img(key, entry, IMG, "home pass fixture");

    /* LS-address lifts. The "no-entry" mode has no lifted entry at the glue. */
    spu_begin_image(IMG);
    spu_register_function(0xA00, entry);
    if (strcmp(mode, "no-entry")) spu_register_function(0xA2C, home_a2c);
    spu_register_function(0xA40, home_a40);
    spu_register_function(0xA60, home_a60);
    spu_register_function(0x1400, win_1400);
    spu_register_function(0x1440, win_1440);
    spu_register_function(0x1500, win_1500);
    HP_CHECK(spu_lookup(0x1500, IMG) == (spu_lifted_fn)win_1500);
    HP_CHECK(!spu_lookup(0xE40, IMG));
    g_spu_user_event_hook = event_hook;
    run();
    if (strcmp(mode, "corrupt")) run();      /* the same slot again: no load, the hash stays */
    return 0;
}
