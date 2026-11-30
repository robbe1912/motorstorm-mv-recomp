/* Equivalence test of the native compressor block leaf (src/motorstorm/compressor_block_leaf.c).
 *
 * Oracle   : the production interpreter, leaf in mode COMPRESSOR_BLOCK_REFERENCE.
 * Candidate : the same interpreter, leaf in mode COMPRESSOR_BLOCK_NATIVE or COMPRESSOR_BLOCK_SHADOW.
 * Pattern  : compare() of scripts/fixtures/native_leaf_dispatch.c, with the stub block
 *            and the host FP helpers copied from that file.
 * Asserted per case: equal run result, equal g_spu_interp_steps, equal
 * g_spu_interp_last_pc, equal g_spu_interp_budget_hit, equal caller TLS trampoline,
 * byte-equal whole spu_context (registers and the 256 KiB local store), unchanged host
 * FP control word, and the planned number of real leaf executions.
 * Exit code: 0 PASS, 1 FAIL (require), 86 abort (dispatcher native_error).
 *
 * Usage: fixture.exe <mode> <image.pic>
 *   mode normal    : all cases, kernel mode; the shadow cases compare the kernel with the
 *                    interpreter on copies and must not report a difference
 *   mode reference : all cases with the leaf in reference mode (sanity: must also pass)
 *   mode shadow    : all cases with the leaf in shadow mode (the interpreter runs the context)
 * The image is the private .pic of lift image 20 (PT_LOAD at module offset 0x80, 0xD00 bytes).
 */
#include "spu_interp.h"
#include "spu_native_leaf.h"
#include "compressor_block_leaf.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdatomic.h>
#include <signal.h>
#if defined(__x86_64__) || defined(_M_X64) || defined(__i386__) || defined(_M_IX86)
#include <xmmintrin.h>
typedef unsigned HostFP;
static HostFP get_fp(void) { return _mm_getcsr(); }
static void set_fp(HostFP s) { _mm_setcsr(s); }
static void mode_fp(HostFP s, unsigned mode) { set_fp((s & ~0x6000u) | (mode << 13) | 0x20u); }
static int same_fp(HostFP a, HostFP b) { return a == b; }
#else
#error Host FP verification needs x86
#endif

/* ---- link stubs: copied from scripts/fixtures/native_leaf_dispatch.c ---- */
u128 spu_rdch(spu_context* c, uint32_t ch) { (void)c; (void)ch; abort(); }
void spu_wrch(spu_context* c, uint32_t ch, u128 v) { (void)c; (void)ch; (void)v; abort(); }
uint32_t spu_rchcnt(spu_context* c, uint32_t ch) { (void)c; (void)ch; abort(); }
void spu_spurs_taskset_syscall(spu_context* c) { (void)c; abort(); }
void spu_trace_pc(spu_context* c, uint32_t pc) { (void)c; (void)pc; abort(); }
spu_lifted_fn spu_lifted_lookup(const spu_context* c, uint32_t pc) { (void)c; (void)pc; return NULL; }
void spu_indirect_branch(spu_context* c) { (void)c; abort(); }
int spu_pm_recoverable_bail(spu_context* c, uint32_t site, int service) { (void)c; (void)site; (void)service; abort(); }
int spu_walkin_lift(uint32_t pc, int image, int relative) { (void)pc; (void)image; (void)relative; abort(); }
volatile unsigned g_spu_iret_bails;
void spu_pm_fill_note(spu_context* c, uint32_t lsa, const void* bytes, const char* src) {
    (void)c; (void)lsa; (void)bytes; (void)src; abort();
}
void spu_lockline_lock(void) { abort(); }
void spu_lockline_unlock(void) { abort(); }
void spu_coh_notify_write(uint32_t ea) { (void)ea; abort(); }
void spu_check_stack_reset(spu_context* c, void (*fn)(spu_context*)) { (void)c; (void)fn; abort(); }
void spu_halt(spu_context* c) { (void)c; abort(); }
void spu_restart_dispatch(spu_context* c) { (void)c; abort(); }
void yz_lockstep_tick(spu_context* c) { (void)c; abort(); }
void (*spu_lookup(uint32_t address, int image))(spu_context*) { (void)address; (void)image; abort(); }
uint8_t* vm_base;
int g_spu_ls_watch_n, g_spu_ls_probe, g_wws_read_probe, g_wws_code_probe, g_spu_smc_watch, g_spu_ls_dbg;
void spu_ls_watch_slow(uint32_t a, int w, const uint8_t* p, uint32_t pc, uint32_t lr) {
    (void)a; (void)w; (void)p; (void)pc; (void)lr; abort();
}
extern unsigned leaf_test_environment_reads(void);
void spu_trace_dump(uint32_t at);
/* ---- end of copied stubs ---- */

/* The fixture registers the production guard with its own mode switch. */
static atomic_int leaf_mode;
static int fixture_prepare(const spu_context* c, uint64_t remaining, spu_native_leaf_plan* plan) {
    return compressor_block_prepare(c, remaining, plan, atomic_load(&leaf_mode), NULL);
}
static int leaf_register(void) {
    static const spu_native_leaf leaf = { COMPRESSOR_BLOCK_BEGIN_PC, COMPRESSOR_BLOCK_END_PC, fixture_prepare };
    return spu_native_leaf_register(&leaf);
}

#define IMAGE_BASE 0x2EF80u     /* staging base of lift image 20 */
#define ENTRY_PC  0x2F010u      /* func_0002F010: 26-word prologue, falls through into the leaf */
#define LEAF_PC   0x2F078u      /* leaf entry (loop head) */
#define LINK_PC   0x043D0u      /* link value observed in the Yd run (lr=0x043D0) */
#define IN_LS     0x01000u      /* input block: 8 channels x 128 float samples */
#define OUT_LS    0x02000u      /* output block: same size */
#define SP        0x3FF00u      /* stack pointer */
#define PROLOGUE_STEPS 26u

static uint8_t image[0xD00];
static size_t image_size;
static unsigned compares, leaf_calls_total;
static int run_mode;     /* 0 reference, 1 native, 2 shadow */

static void require(int ok, const char* why) {
    if (!ok) { fprintf(stderr, "FAIL %s\n", why); exit(1); }
}
static void be32(uint8_t* p, uint32_t w) { p[0] = (uint8_t)(w >> 24); p[1] = (uint8_t)(w >> 16); p[2] = (uint8_t)(w >> 8); p[3] = (uint8_t)w; }
static uint32_t word(const uint8_t* p) { return ((uint32_t)p[0] << 24) | ((uint32_t)p[1] << 16) | ((uint32_t)p[2] << 8) | p[3]; }
static uint32_t rd32(const uint8_t* p) { return ((uint32_t)p[0] << 24) | ((uint32_t)p[1] << 16) | ((uint32_t)p[2] << 8) | p[3]; }
static u128 splat(uint32_t v) { u128 r; for (int i = 0; i < 4; i++) r._u32[i] = v; return r; }
static void aborted(int sig) { (void)sig; _Exit(86); }
static void forbidden_continuation(spu_context* c) { (void)c; abort(); }

/* Deterministic input generator: splitmix64, reset per program so the reference and the
 * candidate read identical bytes. */
static uint64_t rng;
static uint32_t next32(void) {
    rng += 0x9E3779B97F4A7C15ull;
    uint64_t z = rng;
    z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ull;
    z = (z ^ (z >> 27)) * 0x94D049BB133111EBull;
    return (uint32_t)((z ^ (z >> 31)) >> 32);
}
static uint32_t sample(unsigned pattern, unsigned index) {
    static const uint32_t special[] = {
        0x00000000u, 0x80000000u, 0x00000001u, 0x80000001u, 0x007FFFFFu, 0x00800000u,
        0x3F800000u, 0xBF800000u, 0x40400000u, 0x44000000u, 0x7F7FFFFFu, 0xFF7FFFFFu,
        0x7F800000u, 0xFF800000u, 0x7FC00000u, 0xFFC00000u, 0x7F800001u, 0x3F000000u,
        0x40490FDBu, 0x4B000000u, 0x00400000u, 0x3EAAAAABu };
    switch (pattern) {
    case 0: {   /* audio-like: magnitude below 1, all exponent ranges down to denormals */
        uint32_t mant = next32() & 0x7FFFFFu, exp = 127u - next32() % 26u, sign = next32() & 0x80000000u;
        return sign | (exp << 23) | mant;
    }
    case 1:     /* specials: zeros, denormals, infinities, NaNs, the constants of the code */
        return special[(index * 7u) % 22u];
    case 2: {   /* loud: magnitude 0.5..3.0, both gain branches alternate */
        uint32_t mant = 0x800000u | (next32() & 0x7FFFFFu), exp = 126u + next32() % 3u, sign = next32() & 0x80000000u;
        return sign | (exp << 23) | mant;
    }
    case 3:     /* all zero: +0.0f is also the word of `stop 0` (self-modifying-code case) */
        return 0u;
    default:    /* unrestricted 32-bit patterns */
        return next32();
    }
}

/* options: 1 = list stall, 2 = pending interrupt with vector at LS 0, 8 = irq_saved with the
 * link as resume pc, 16 = image_id -1, 32 = patch ai r36 +8 -> +16 (16 iterations),
 * 64 = patch the lnop at 0x2F0BC to nop (same behavior, different word),
 * 128 = patch the never-executed lnop at 0x2F33C (same behavior, different word),
 * 256 = patch bit 31 of the first word at 0x2F078 (different behavior, different word),
 * 512 = link register inside the extent (the exit would return into the leaf),
 * 1024 = link register 0x2F95C, the return site of the brsl at 0x2F958 inside the module */
static spu_context* program(unsigned pattern, uint32_t counter, uint32_t param, unsigned options, uint32_t out_ls) {
    spu_context* c = (spu_context*)calloc(1, sizeof(*c));
    require(c != NULL, "allocation");
    c->ls = c->ls_store; c->image_id = (options & 16) ? -1 : 0;
    for (unsigned r = 0; r < 128; r++) for (unsigned lane = 0; lane < 4; lane++) c->gpr[r]._u32[lane] = 0x12345678u + 17 * r + lane;
    memcpy(c->ls + IMAGE_BASE + 0x80, image, image_size);          /* PT_LOAD of the .pic */
    rng = 0x12345678u + pattern;
    for (unsigned i = 0; i < 1024; i++) be32(c->ls + IN_LS + 4 * i, sample(pattern, i));
    for (unsigned i = 0; i < 1024; i++) be32(c->ls + OUT_LS + 4 * i, 0xDEADBEEFu);  /* poison: every store must land */
    be32(c->ls + LINK_PC, 0x00002000u);                            /* STOP 0x2000 at the link */
    c->gpr[0] = splat(LINK_PC); c->gpr[1] = splat(SP);
    c->gpr[3] = splat(IN_LS); c->gpr[4] = splat(out_ls);
    c->gpr[5] = splat(counter); c->gpr[6] = splat(param);
    if (options & 1) c->list_stall_mask = 1;
    if (options & 2) {   /* real interrupt: BRA at LS 0 to a handler that stops with 0x2002 */
        c->int_enable = 1; c->event_status = c->event_mask = 2;
        be32(c->ls, 0x30000000u | ((0x300u / 4) << 7)); be32(c->ls + 0x300, 0x00002002u);
    }
    if (options & 8) { c->irq_saved = 1; c->int_enable = 1; c->irq_resume_pc = LINK_PC; }
    if (options & 32) be32(c->ls + 0x2F190, word(c->ls + 0x2F190) + (8u << 14));   /* I10 lives in bits 14..23 */
    if (options & 64) be32(c->ls + 0x2F0BC, 0x40200000u);
    if (options & 128) be32(c->ls + 0x2F33C, word(c->ls + 0x2F33C) + 1u);
    if (options & 256) be32(c->ls + 0x2F078, word(c->ls + 0x2F078) ^ 0x80000000u);
    if (options & 512) c->gpr[0] = splat(0x2F200u);            /* link inside the extent */
    if (options & 1024) c->gpr[0] = splat(0x2F95Cu);           /* link inside the module, outside the extent */
    return c;
}

typedef struct { uint32_t start, stop; uint64_t budget; } run_step;

/* Runs on both contexts after every run step, for cases that change a register between steps. */
static void (*between_steps)(spu_context*);

/* One case: the same run steps on two programs; `expected` = leaf executions of the candidate. */
static void compare(const char* name, unsigned pattern, uint32_t counter, uint32_t param, unsigned options,
                    uint32_t out_ls, uint64_t ceiling, const run_step* steps, unsigned nsteps, int expected) {
    if (getenv("LEAF_FIXTURE_VERBOSE")) fprintf(stderr, "case %s\n", name);
    spu_context* ref = program(pattern, counter, param, options, out_ls);
    spu_context* actual = program(pattern, counter, param, options, out_ls);
    HostFP csr = get_fp();
    g_spu_interp_budget = ceiling; g_spu_interp_budget_hit = 0;
    int before = (int)compressor_block_leaf_calls();
    int compares_before = (int)compressor_block_leaf_compares();
    uint32_t result = 0, last = 0, hit = 0; uint64_t total = 0;
    void (*trampoline)(spu_context*) = forbidden_continuation;
    atomic_store(&leaf_mode, COMPRESSOR_BLOCK_REFERENCE);
    for (unsigned i = 0; i < nsteps; i++) {
        g_spu_trampoline_fn = forbidden_continuation;
        result = spu_interp_run_until_budget(ref, steps[i].start, steps[i].stop, steps[i].budget);
        total += g_spu_interp_steps; last = g_spu_interp_last_pc; hit |= g_spu_interp_budget_hit;
        trampoline = g_spu_trampoline_fn;                   /* the interpreter may arm a re-dispatch */
        g_spu_interp_budget_hit = 0;
        if (between_steps) between_steps(ref);
    }
    atomic_store(&leaf_mode, run_mode == 0 ? COMPRESSOR_BLOCK_REFERENCE : run_mode == 1 ? COMPRESSOR_BLOCK_NATIVE : COMPRESSOR_BLOCK_SHADOW);
    uint32_t got = 0; uint64_t got_total = 0; uint32_t got_hit = 0;
    for (unsigned i = 0; i < nsteps; i++) {
        g_spu_trampoline_fn = forbidden_continuation;
        got = spu_interp_run_until_budget(actual, steps[i].start, steps[i].stop, steps[i].budget);
        got_total += g_spu_interp_steps; got_hit |= g_spu_interp_budget_hit;
        g_spu_interp_budget_hit = 0;
        if (between_steps) between_steps(actual);
    }
    char why[160];
    int planned = run_mode == 0 ? 0 : expected;
    int got_planned = run_mode == 2 ? (int)compressor_block_leaf_compares() - compares_before
                                    : (int)compressor_block_leaf_calls() - before;
    int got_other = run_mode == 2 ? (int)compressor_block_leaf_calls() - before
                                  : (int)compressor_block_leaf_compares() - compares_before;
    snprintf(why, sizeof why, "%s: leaf executions (got %d, planned %d)", name, got_planned, planned);
    require(got_planned == planned, why);
    snprintf(why, sizeof why, "%s: executions of the other kind (got %d, planned 0)", name, got_other);
    require(got_other == 0, why);
    snprintf(why, sizeof why, "%s: stop/budget/count/last-PC parity (result %04X/%04X steps %llu/%llu last %05X/%05X hit %u/%u)",
             name, got, result, (unsigned long long)got_total, (unsigned long long)total, g_spu_interp_last_pc, last, got_hit, hit);
    require(got == result && got_total == total && g_spu_interp_last_pc == last && got_hit == hit, why);
    require(g_spu_trampoline_fn == trampoline, "caller TLS queue");
    actual->ls = ref->ls;
    if (memcmp(actual, ref, sizeof(*ref))) {
        const uint8_t* a = (const uint8_t*)actual, *b = (const uint8_t*)ref; size_t i = 0;
        while (a[i] == b[i]) i++;
        snprintf(why, sizeof why, "complete context parity: first differing byte %zu (native %02X reference %02X)", i, a[i], b[i]);
        require(0, why);
    }
    require(same_fp(get_fp(), csr), "caller FP state");
    g_spu_interp_budget = 0;
    free(ref); free(actual);
    compares++; leaf_calls_total += (unsigned)planned;
}

/* Sets lane 0 of the loop counter between two run steps, after the prologue stopped at the leaf entry. */
static uint32_t entry_counter;
static void set_entry_counter(spu_context* c) { c->gpr[36]._u32[0] = entry_counter; }

static void cases(uint64_t ceiling) {
    static const uint32_t counters[] = {0, 1, 5, 64, 255, 256};
    static const uint32_t params[] = {0, 1, 64, 100, 0x7FFFFFFFu, 0x80000000u};
    static const uint64_t budgets[] = {1, 25, 26, 27, 116, 656, 992, 2992, 2993, 2994, 100000};
    static const uint64_t ceilings[] = {100, 2992, 2993, 5000};
    static const uint32_t ks[] = {1, 7, 31};
    char name[96];
    run_step one = {ENTRY_PC, LINK_PC, 0};
    /* 1. input shapes x counter x parameter: full run through the real prologue, 1 leaf call */
    for (unsigned p = 0; p <= 4; p++) for (unsigned ci = 0; ci < 6; ci++) for (unsigned pi = 0; pi < 6; pi++) {
        snprintf(name, sizeof name, "pattern %u counter %u param %u", p, counters[ci], params[pi]);
        compare(name, p, counters[ci], params[pi], 0, OUT_LS, ceiling, &one, 1, 1);
    }
    /* 2. local budget: below, at and above the exact step count */
    for (unsigned i = 0; i < sizeof budgets / sizeof budgets[0]; i++) {
        run_step s = {ENTRY_PC, LINK_PC, budgets[i]};
        snprintf(name, sizeof name, "budget %llu", (unsigned long long)budgets[i]);
        compare(name, 0, 5, 100, 0, OUT_LS, ceiling, &s, 1, budgets[i] >= PROLOGUE_STEPS + 90u * 32u + 87u ? 1 : 0);
    }
    /* 3. legacy global ceiling (g_spu_interp_budget) */
    for (unsigned i = 0; i < sizeof ceilings / sizeof ceilings[0]; i++) {
        snprintf(name, sizeof name, "legacy ceiling %llu", (unsigned long long)ceilings[i]);
        compare(name, 0, 5, 100, 0, OUT_LS, ceilings[i], &one, 1, ceilings[i] >= PROLOGUE_STEPS + 90u * 32u + 87u + 1 ? 1 : 0);
    }
    /* 4. dispatcher state guards: the leaf must stay out */
    compare("list stall", 0, 5, 100, 1, OUT_LS, ceiling, &one, 1, 0);
    compare("pending interrupt", 0, 5, 100, 2, OUT_LS, ceiling, &one, 1, 0);
    compare("irq_saved at the link", 0, 5, 100, 8, OUT_LS, ceiling, &one, 1, 0);
    compare("image_id -1", 0, 5, 100, 16, OUT_LS, ceiling, &one, 1, 1);
    /* 5. resume at the loop head after a budget stop (prologue only, then mid-loop) */
    for (unsigned i = 0; i < sizeof ks / sizeof ks[i]; i++) {
        run_step s[2] = {{ENTRY_PC, LINK_PC, PROLOGUE_STEPS + 90u * ks[i]}, {LEAF_PC, LINK_PC, 0}};
        snprintf(name, sizeof name, "resume after %u iterations", ks[i]);
        compare(name, 0, 5, 100, 0, OUT_LS, ceiling, s, 2, 1);
    }
    /* 6. stop inside the extent: the dispatcher must skip the leaf */
    { run_step s = {ENTRY_PC, LEAF_PC + 0x100u, 0}; compare("stop inside the extent", 0, 5, 100, 0, OUT_LS, ceiling, &s, 1, 0); }
    /* 7. code identity: a different word makes the leaf decline, the interpreter runs the bytes */
    compare("patched ai +16 (16 iterations)", 0, 5, 100, 32, OUT_LS, ceiling, &one, 1, 0);
    compare("patched lnop -> nop (same behavior)", 0, 5, 100, 64, OUT_LS, ceiling, &one, 1, 0);
    compare("patched word after bi (same behavior)", 0, 5, 100, 128, OUT_LS, ceiling, &one, 1, 0);
    compare("patched first word (bit 31)", 0, 5, 100, 256, OUT_LS, ceiling, &one, 1, 0);
    /* 8. self-modifying code: the output block covers the exit words 0x2F300..0x2FD00 */
    compare("stores overwrite the exit (SMC)", 3, 5, 100, 0, 0x2F300u, ceiling, &one, 1, 0);
    /* 9. link inside the extent: the exit would return into the leaf; a budget stops the run */
    { run_step s = {ENTRY_PC, LINK_PC, 20000}; compare("link inside the extent", 0, 5, 100, 512, OUT_LS, ceiling, &s, 1, 0); }
    /* 9b. link at the return site of the call inside the module: outside the extent, so the leaf runs */
    { run_step s = {ENTRY_PC, 0x2F95Cu, 0}; compare("link at the call site 0x2F95C", 0, 5, 100, 1024, OUT_LS, ceiling, &s, 1, 1); }
    /* 10. loop counter at the entry: the prologue stops at the leaf entry, then the counter changes.
     * The branch tests the counter after the add of 8. Only a counter on the lattice of 8 below 256
     * ends the loop; the leaf plans exactly that many trips. */
    { run_step s[2] = {{ENTRY_PC, LINK_PC, PROLOGUE_STEPS}, {LEAF_PC, LINK_PC, 60000}};
      between_steps = set_entry_counter;
      entry_counter = 5u;
      compare("counter 5 at the entry (off lattice)", 0, 5, 100, 0, OUT_LS, ceiling, s, 2, 0);
      entry_counter = 256u;
      compare("counter 256 at the entry (never ends)", 0, 5, 100, 0, OUT_LS, ceiling, s, 2, 0);
      entry_counter = 248u;
      compare("counter 248 at the entry (one trip)", 0, 5, 100, 0, OUT_LS, ceiling, s, 2, 1);
      entry_counter = 8u;
      compare("counter 8 at the entry (31 trips)", 0, 5, 100, 0, OUT_LS, ceiling, s, 2, 1); }
    between_steps = NULL;
}

int main(int argc, char** argv) {
    signal(SIGABRT, aborted);
    const char* mode = argc > 1 ? argv[1] : "normal";
    require(argc > 2, "usage: fixture.exe <normal|reference|shadow> <image.pic>");
    require(!strcmp(mode, "normal") || !strcmp(mode, "reference") || !strcmp(mode, "shadow"), "mode");
    run_mode = !strcmp(mode, "reference") ? 0 : !strcmp(mode, "shadow") ? 2 : 1;
    FILE* f = fopen(argv[2], "rb");
    require(f != NULL, "open image");
    uint8_t header[0x100];
    require(fread(header, 1, sizeof header, f) == sizeof header, "read image header");
    require(header[0] == 0x7F && header[1] == 'E' && header[4] == 1 && header[5] == 2, "image must be ELF32 big-endian");
    uint32_t phoff = rd32(header + 0x1C); uint16_t phentsize = header[42] << 8 | header[43], phnum = header[44] << 8 | header[45];
    int found = 0;
    for (uint16_t i = 0; i < phnum && !found; i++) {
        const uint8_t* p = header + phoff + (size_t)i * phentsize;
        uint32_t type = rd32(p), off = rd32(p + 4), vaddr = rd32(p + 8), filesz = rd32(p + 16);
        if (type != 1 || filesz == 0 || filesz > sizeof image) continue;
        require(vaddr == 0x80 && filesz == sizeof image, "unexpected primary PT_LOAD");
        require(fseek(f, (long)off, SEEK_SET) == 0 && fread(image, 1, filesz, f) == filesz, "read PT_LOAD");
        image_size = filesz; found = 1;
    }
    fclose(f);
    require(found, "primary PT_LOAD");
    require(leaf_register() == 0, "leaf registration");   /* before the first interpreter run */
    printf("image %s, PT_LOAD %zu bytes at LS 0x%05X, extent LS [0x%05X,0x%05X) identity 0x%016llX\n",
           COMPRESSOR_BLOCK_IMAGE_SHA256, image_size, IMAGE_BASE + 0x80, COMPRESSOR_BLOCK_BEGIN_PC, COMPRESSOR_BLOCK_END_PC,
           (unsigned long long)COMPRESSOR_BLOCK_CODE_FNV1A64);
    HostFP saved = get_fp();
    for (unsigned rounding = 0; rounding < 4; rounding++) {
        mode_fp(saved, rounding);
        cases(0);
    }
    set_fp(saved);
    printf("PASS %s mode: %u compares, %u leaf executions, whole-context parity against the interpreter, 4 host rounding modes\n",
           mode, compares, leaf_calls_total);
    return 0;
}
