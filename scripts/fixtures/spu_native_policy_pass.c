/* Native policy pass (SPU_NATIVE_POLICY_PASS) through the real module
 * loader, interpreter, drain and owned gate. An authored policy image loads
 * at LS 0xA00 through spu_run_policy_module. Its lifted functions are
 * authored in the shapes of the lifter's output. The home window stays
 * interpreted, the window above it runs compiled at its lifted entries, and
 * every other target keeps the interpreter. Each run reports the guest
 * result, the compiled calls and the admitted end of the window. */
#define FIXTURE_REAL_SPU_ALIAS 1
#define FIXTURE_REAL_MS_NOW 1
#define main existing_handoff_main
#include "spu_interpreter_handoff.c"
#undef main
#include "spu_native_owned.h"
#include "spu_workload.h"

#define IMG 3
#define BASE 0xA00u
#define PP_CHECK(x) do { if (!(x)) { fprintf(stderr,"FAIL %s:%d: %s\n",__FILE__,__LINE__,#x); exit(1); } } while (0)
void spu_begin_image(int image_id);                               /* spu_channels.c */
void spu_register_function(uint32_t addr, void (*fn)(spu_context*));
spu_lifted_fn spu_lookup(uint32_t addr, int image_id);   /* spu_channels.c (exported) */
extern int (*g_spu_user_event_hook)(spu_context*, uint32_t);
#define PP_SIZE 0x1A0Cu               /* window [0xA00, 0x240C) */
unsigned long long ps3_ms_now(void) { return 0; }

static unsigned n1500, n2400, hook_value, home_call;
static spu_context* seen;
static int event_hook(spu_context* c, uint32_t v) { seen = c; hook_value = v; return 1; }
static void forbidden(const char* what) {
    fprintf(stderr, "FORBIDDEN compiled policy %s\n", what); exit(2);
}
static uint64_t fnv(const uint8_t* p, uint32_t n) {
    uint64_t h = 1469598103934665603ULL;
    for (uint32_t i = 0; i < n; i++) h = (h ^ p[i]) * 1099511628211ULL;
    return h;
}
static void pputw(uint8_t* img, uint32_t ls, uint32_t w) {
    uint8_t* p = img + ls - BASE;
    p[0] = (uint8_t)(w >> 24); p[1] = (uint8_t)(w >> 16); p[2] = (uint8_t)(w >> 8); p[3] = (uint8_t)w;
}

/* Lifted functions of the image, in the shapes of the lifter's output. */
static void home_b00(spu_context* c);
static void win_2400(spu_context* c);
static void entry(spu_context* c) { (void)c; forbidden("entry 0xA00"); }
static void home_a5c(spu_context* c) { (void)c; forbidden("home 0xA5C"); }
static void home_b00(spu_context* c) { (void)c; forbidden("home 0xB00"); }
static void win_1500(spu_context* c) {              /* brasl $r6,0x2400; ai $r5,$r5,2; bi $r0 */
    ++n1500;
    c->gpr[6] = spu_link(0x1504); { int32_t _si = (int32_t)c->image_id; c->host_depth++; win_2400(c);
        spu_drain_call(c, 0x1504); c->host_depth--; spu_img_restore(c, _si); }
    c->gpr[5] = spu_ai(c->gpr[5], 2);
    SPU_RET(c);
}
static void win_2400(spu_context* c) {              /* ai $r5,$r5,7; bi $r6, or brasl $r7,0xB00; bi $r6 */
    ++n2400; c->gpr[5] = spu_ai(c->gpr[5], 7);
    if (home_call) {                                /* a direct host call into the home window */
        c->gpr[7] = spu_link(0x2408); { int32_t _si = (int32_t)c->image_id; c->host_depth++; home_b00(c);
            spu_drain_call(c, 0x2408); c->host_depth--; spu_img_restore(c, _si); }
    }
    SPU_RET_REG(c, 6);
}
static void job_3000(spu_context* c) { (void)c; forbidden("job 0x3000"); }

static void program(uint8_t* img) {
    pputw(img, 0xA00, 0x40800005); /* il $r5,0 */
    pputw(img, 0xA04, 0x3102A000); /* brasl $r0,0x1500: lifted entry in the window */
    pputw(img, 0xA08, 0x31028B80); /* brasl $r0,0x145C: no LS entry; label 0xA5C is lifted */
    pputw(img, 0xA0C, 0x31016000); /* brasl $r0,0xB00: lifted home entry */
    pputw(img, 0xA10, 0x42180008); /* ila $r8,0x3000 */
    pputw(img, 0xA14, 0x420B0009); /* ila $r9,0x1600 */
    pputw(img, 0xA18, 0x3400048A); /* lqd $r10,0($r9): the job template */
    pputw(img, 0xA1C, 0x2400040A); /* stqd $r10,0($r8): the job lands above the window */
    pputw(img, 0xA20, 0x31060000); /* brasl $r0,0x3000: lifted entry above the window */
    pputw(img, 0xA24, 0x420B1009); /* ila $r9,0x1620 */
    pputw(img, 0xA28, 0x24000485); /* stqd $r5,0($r9): guest data enters the window */
    pputw(img, 0xA2C, 0x21A00F05); /* wrch SPU_WrOutIntrMbox,$r5 */
    pputw(img, 0xA30, 0x4204E000); /* ila $r0,0x9C0: exit to kernel */
    pputw(img, 0xA34, 0x35000000); /* bi $r0 */
    pputw(img, 0x1600, 0x1C190285); /* job template: ai $r5,$r5,100 */
    pputw(img, 0x1604, 0x35000000); /* bi $r0 */
    pputw(img, 0xA5C, 0x1C0C8285); /* ai $r5,$r5,50: lifted home label, never run */
    pputw(img, 0xA60, 0x35000000); /* bi $r0 */
    pputw(img, 0xB00, 0x1C004285); /* ai $r5,$r5,1 */
    pputw(img, 0xB04, 0x35000000); /* bi $r0 */
    pputw(img, 0x145C, 0x1C00C285); /* ai $r5,$r5,3 */
    pputw(img, 0x1460, 0x35000000); /* bi $r0 */
    pputw(img, 0x1500, 0x31048006); /* brasl $r6,0x2400 */
    pputw(img, 0x1504, 0x1C008285); /* ai $r5,$r5,2 */
    pputw(img, 0x1508, 0x35000000); /* bi $r0 */
    pputw(img, 0x2400, 0x1C01C285); /* ai $r5,$r5,7 */
    /* bi $r6; the home-call modes call 0xB00 with brasl (absolute) or brsl (relative) */
    pputw(img, 0x2404, home_call == 1 ? 0x31016007u : home_call == 2 ? 0x337CDF87u : 0x35000300u);
    pputw(img, 0x2408, 0x35000300); /* bi $r6 */
}

static void run(const uint8_t* pm, uint32_t wid) {
    n1500 = n2400 = 0; seen = NULL;
    spu_run_policy_module(entry, IMG, pm, PP_SIZE, 0x1234, wid, 0x1000, 0);
    PP_CHECK(seen != NULL);
    const uint8_t* q = seen->ls + 0x1620;
    printf("RUN wid=%u acc=%u data=%02X%02X%02X%02X pass_end=%05X win1500=%u win2400=%u\n", wid, hook_value,
           q[0], q[1], q[2], q[3], seen->pm_pass_end, n1500, n2400);
}

int main(int argc, char** argv) {
#ifdef _WIN32
    _set_error_mode(_OUT_TO_STDERR); _set_abort_behavior(0, _WRITE_ABORT_MSG | _CALL_REPORTFAULT);
#endif
    PP_CHECK(argc == 2);
    const char* mode = argv[1];
    if (!strcmp(mode, "env")) { printf("%d\n", spu_owned_policy_pass()); return 0; }

    static uint8_t image[PP_SIZE], copy[PP_SIZE], changed[PP_SIZE];
    home_call = !strcmp(mode, "home-call") ? 1 : !strcmp(mode, "home-call-rel") ? 2 : 0;
    memset(image, 0, sizeof image);
    program(image);
    if (!strcmp(mode, "patched")) pputw(image, 0x1610, 0x317FD84F); /* a kernel-hook word the load patches */
    memcpy(copy, image, sizeof image);
    memcpy(changed, image, sizeof image);
    pputw(changed, 0x1610, 0x13579BDF);                                 /* one data word differs */
    uint64_t key = fnv(image, sizeof image);
    if (!strcmp(mode, "mismatch")) key ^= 1;                           /* the registry holds another key */
    spu_workload_register_img(key, entry, IMG, "policy pass fixture");

    /* LS-address lifts; the "labels" mode puts them at their image-relative labels. */
    const uint32_t off = !strcmp(mode, "labels") ? BASE : 0;
    spu_begin_image(IMG);
    spu_register_function(0xA00 - off, entry);
    spu_register_function(0xA5C - off, home_a5c);
    spu_register_function(0xB00 - off, home_b00);
    spu_register_function(0x1500 - off, win_1500);
    spu_register_function(0x2400 - off, win_2400);
    spu_register_function(0x3000 - off, job_3000);

    /* The registry resolves a lifted entry at its address under every dispatch cache mode. */
    PP_CHECK(spu_lookup(0x2400 - off, IMG) == (spu_lifted_fn)win_2400);
    g_spu_user_event_hook = event_hook;
    if (!strcmp(mode, "reference")) {
        run(image, 0);
    } else {
        run(image, 0);       /* first load of the slot */
        run(image, 0);       /* same slot: no load, the window holds the guest data of run 1 */
        run(copy, 0);        /* a new source: load, same text */
        run(changed, 0);     /* a new source: load, text differs from the image */
        run(changed, 1);     /* another slot: load, text differs from the image */
    }
    return 0;
}
