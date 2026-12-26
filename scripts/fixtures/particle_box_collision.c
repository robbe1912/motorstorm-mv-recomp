/* Oracle of the hand-written box collision block of the particle kernel (issue 333).

   src/motorstorm/particle_kernel.c includes particle_box_collision_loop.h. This fixture includes
   the kernel file, so it sees the lifted pair (pk_b_00A87C, pk_b_00A86C) and the hand-written pair
   (pk_box_loop, pk_box_step). The lifted pair is the reference.

   A case is a local store image with registers at the entry of LS 0x0A700. Steps of a case:
   entry  The kernel runs LS 0x0A700 up to the check after its prologue. It stops at LS 0x0A87C,
          or at LS 0x0ABEC when the count is 0. The stop state is the entry state of the block.
   run    The reference runs the lifted pair from a copy of the entry state. The kernel runs the
          hand-written loop from another copy. Return code, pc, bail_pc, all 128 registers and the
          whole local store (262144 bytes) must be equal.
   trace  Both forms start again from the entry state with an interrupt source that stops the run at
          each check of the block. Each stop must have the same address and equal states in the two
          forms. From each stop, both forms then run to the end without an interrupt source. The end
          states must be equal.
   The check at LS 0x0ABEC needs a source on the turn counter r85. The fixture takes it from each
   stop of the trace when the next check is that one.

   The interrupt source: pk_interrupt reads ctx->int_enable, ctx->event_status and ctx->event_mask.
   The fixture places these three fields of a spu_context over bytes of the image: event_status over
   a register word that the block changes at a known point, event_mask over the next word, and
   int_enable over a byte at the distance that the struct gives. The block does not read the two
   words. The byte of int_enable is not read by the block when "inert" is 1 in the output.

   Usage: particle_box_collision.exe check [pool file]
          particle_box_collision.exe bench [pool file]
   The pool file holds the 80 bytes of the constant pool at LS 0x17360. Without a file the fixture
   uses patterns of byte indices: rows of the box with one value set give unit axes.
   Exit code 0: all equal. 1: a difference, a stop at another address, or a run that does not end.
*/
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#if defined(_WIN32)
/* The two clock functions of the system, without windows.h: its macros change the names of the
   headers of the kernel. */
__declspec(dllimport) int __stdcall QueryPerformanceCounter(long long* value);
__declspec(dllimport) int __stdcall QueryPerformanceFrequency(long long* value);
#else
#include <time.h>
#endif

#include "particle_kernel.h"
#include "spu_float_simd.h"

#ifndef PARTICLE_BOX_KERNEL
#define PARTICLE_BOX_KERNEL "../../src/motorstorm/particle_kernel.c"
#endif
#include PARTICLE_BOX_KERNEL

enum { LS_SIZE = 0x40000, REGS = 128 };
enum { CONTACTS = 0x4000, POOL = 0x17360, Q_ADDR = 0x17500, P_ADDR = 0x17600, BASE = 0x18000, STACK = 0x3FF00,
       RETURN = 0x15530, MAX_N = 1024 };
enum { LOOP = 0x0A87C, STEP = 0x0A86C, EPILOGUE = 0x0ABEC };
/* The prologue of LS 0x0A700 writes r2 to r18 and r80 to r101 and saves r0, r1 and r80 to r101.
   r19 holds its entry value at the first check of the block. */
enum { ENTRY_REG = 19 };
/* The source of the trace stops at each check of the block. r100 is the constant 108 in each word.
   The block reads word 0 of r100 only, and the prologue saved r100 before the source was set. */
enum { TRACE_REG = 100, TRACE_MASK = 4u };
enum { SHAPE_SKIP = 0, SHAPE_NEAR = 1, SHAPE_FAR = 2, SHAPE_CUBE = 3, SHAPE_INSIDE = 4, SHAPE_RANDOM = 5 };
enum { F_INF = 0x7F800000u, F_NAN = 0x7FC00000u, F_NAN_PAYLOAD = 0x7F800001u, F_DENORMAL = 0x00000001u,
       F_NEG_ZERO = 0x80000000u, F_TWO_126 = 0x7E800000u, F_TWO_127 = 0x7F000000u, F_MIN_NORMAL = 0x00800000u };

typedef struct {
    _Alignas(16) uint8_t ls[LS_SIZE];
    u128 gpr[REGS];
    MotorstormParticleState state;
    uint8_t spare[2048]; /* room for the fields of the interrupt source after the registers */
} image;

static _Alignas(16) image I[8];

static int g_fail;
static unsigned g_cases, g_runs, g_equal, g_traces, g_stops, g_ends, g_end_plain, g_epilogue_stops, g_full;
static unsigned g_stop_count[4]; /* stops at the loop, the step, the epilogue, any other address */
static int g_inert_r100, g_inert_r85, g_quiet, g_debug;
static ptrdiff_t g_mask_distance, g_enable_distance;
static const char* g_pool_name;

static void put32(uint8_t* m, uint32_t a, uint32_t v) {
    m[a] = (uint8_t)(v >> 24);
    m[a + 1] = (uint8_t)(v >> 16);
    m[a + 2] = (uint8_t)(v >> 8);
    m[a + 3] = (uint8_t)v;
}

static uint32_t get32(const uint8_t* m, uint32_t a) {
    return ((uint32_t)m[a] << 24) | ((uint32_t)m[a + 1] << 16) | ((uint32_t)m[a + 2] << 8) | m[a + 3];
}

static void putf(uint8_t* m, uint32_t a, float f) {
    uint32_t u;
    memcpy(&u, &f, 4);
    put32(m, a, u);
}

static float fbits(uint32_t b) {
    float f;
    memcpy(&f, &b, 4);
    return f;
}

static uint32_t next(uint32_t* s) {
    uint32_t x = *s;
    x ^= x << 13;
    x ^= x >> 17;
    x ^= x << 5;
    return *s = x;
}

static float frand(uint32_t* s, float lo, float hi) {
    return lo + (hi - lo) * ((float)(next(s) >> 8) / (float)0x01000000);
}

static float special(uint32_t* s) {
    static const uint32_t bits[10] = { F_INF, 0xFF800000u, F_NAN, F_NAN_PAYLOAD, F_DENORMAL, 0x807FFFFFu, F_NEG_ZERO,
                                       F_TWO_126, F_TWO_127, F_MIN_NORMAL };
    return fbits(bits[next(s) % 10]);
}

static void fix(image* im) {
    im->state.gpr = im->gpr;
    im->state.ls = im->ls;
}

static void copy_image(image* d, const image* s) {
    memcpy(d, s, sizeof *d);
    fix(d);
    d->state.ctx = NULL;
}

static void hex16(const u128* v, char* out) {
    for (int k = 0; k < 16; ++k) sprintf(out + 2 * k, "%02X", v->_u8[k]);
    out[32] = 0;
}

/* The number of differing parts: registers, local store bytes, pc and bail_pc. Prints the first
   three. */
static unsigned compare(const image* a, const image* b, const char* what) {
    unsigned diff = 0, shown = g_quiet ? 1000 : 0;
    char ha[40], hb[40];
    for (int i = 0; i < REGS; ++i) {
        if (memcmp(a->gpr[i]._u8, b->gpr[i]._u8, 16) == 0) continue;
        ++diff;
        if (shown++ < 3) {
            hex16(&a->gpr[i], ha);
            hex16(&b->gpr[i], hb);
            printf("DIFF %s r%d: reference %s kernel %s\n", what, i, ha, hb);
        }
    }
    for (uint32_t address = 0; address < LS_SIZE; ++address) {
        if (a->ls[address] == b->ls[address]) continue;
        ++diff;
        if (shown++ < 3)
            printf("DIFF %s ls %05X: reference %02X kernel %02X\n", what, address, a->ls[address], b->ls[address]);
    }
    if (a->state.pc != b->state.pc || a->state.bail_pc != b->state.bail_pc) {
        ++diff;
        if (shown++ < 3)
            printf("DIFF %s pc: reference %05X bail %05X, kernel %05X bail %05X\n", what, a->state.pc & 0x3ffffu,
                   a->state.bail_pc & 0x3ffffu, b->state.pc & 0x3ffffu, b->state.bail_pc & 0x3ffffu);
    }
    return diff;
}

/* The local store quadwords at which two images differ. Puts the first `max` addresses into out. */
static unsigned ls_diffs(const image* a, const image* b, uint32_t* out, unsigned max) {
    unsigned count = 0;
    for (uint32_t address = 0; address < LS_SIZE; address += 16) {
        if (memcmp(a->ls + address, b->ls + address, 16) == 0) continue;
        if (count < max) out[count] = address;
        ++count;
    }
    return count;
}

/* The reference: the lifted pair runs from entry. The three addresses of the block go to the lifted
   functions. The run ends at the return address (1) or at a stop (0, bail_pc is the address). */
static int reference_run(MotorstormParticleState* s, uint32_t entry) {
    s->bail_pc = 0;
    s->defer = 0;
    s->ret = s->gpr[0]._u32[0] & 0x3ffffu;
    s->pc = entry & 0x3ffffu;
    for (;;) {
        const uint32_t a = s->pc & 0x3ffffu;
        pk_status r;
        if (a == s->ret) return 1;
        if (a == LOOP) r = pk_b_00A87C(s);
        else if (a == STEP) r = pk_b_00A86C(s);
        else if (a == EPILOGUE) r = pk_b_00ABEC(s);
        else if (a == RETURN) {
            /* The function came back to its return address, but word 0 of r0 held another address
               at the entry of this run (a stop after the call of the list write). The kernel stops
               here with bail_pc 0. */
            s->pc = a;
            return 0;
        } else {
            pk_bail(s, a);
            return 0;
        }
        if (r != PK_RETURNED) return 0;
    }
}

/* The run stopped because the function came back to its return address while r0 held another
   address at the entry of the run. */
static int at_return(const image* im) {
    return (im->state.pc & 0x3ffffu) == RETURN && (im->state.bail_pc & 0x3ffffu) == 0;
}

static int kernel_run(MotorstormParticleState* s, uint32_t entry) {
    return motorstorm_particle_kernel(s, entry);
}

/* Places the three fields over the image. event_status is word `word` of register `reg`. */
static void set_source(image* im, int reg, int word, uint32_t mask, int enable) {
    uint8_t* target = im->gpr[reg]._u8 + 4 * word;
    spu_context* c = (spu_context*)(target - offsetof(spu_context, event_status));
    c->event_mask = mask;
    c->int_enable = (uint32_t)enable;
    im->state.ctx = c;
}

static void clear_source(image* im) {
    im->state.ctx = NULL;
}

static void put_pool(uint8_t* m, const uint8_t* raw) {
    static const uint32_t patA[4] = { 0x00010203u, 0x04050607u, 0x08090A0Bu, 0x80808080u };
    static const uint32_t patB[4] = { 0x10111213u, 0x14151617u, 0x18191A1Bu, 0x80808080u };
    static const uint32_t patC[4] = { 0x00010203u, 0x04050607u, 0x08090A0Bu, 0x1C1D1E1Fu };
    if (raw) {
        memcpy(m + POOL, raw, 80);
        return;
    }
    for (int k = 0; k < 4; ++k) {
        put32(m, POOL + 4 * k, patA[k]);
        put32(m, POOL + 0x10 + 4 * k, patB[k]);
        put32(m, POOL + 0x20 + 4 * k, patB[k]);
        put32(m, POOL + 0x30 + 4 * k, patA[k]);
        put32(m, POOL + 0x40 + 4 * k, patC[k]);
    }
}

static void put_record(uint8_t* m, uint32_t r, uint32_t flag, const float* size, const float* pos) {
    for (uint32_t o = 0; o < 128; o += 4) put32(m, r + o, 0x01000000u * (o + 1) + r + o);
    for (int k = 0; k < 3; ++k) {
        putf(m, r + 4u * (uint32_t)k, size[k]);
        putf(m, r + 0x30 + 4u * (uint32_t)k, pos[k]);
    }
    put32(m, r + 100, flag);
}

/* Builds the local store image and the registers at the entry of LS 0x0A700. edge: 1 special floats
   in the sizes, 2 in the box, 3 in the positions. seed drives the random numbers. */
static void build(image* im, unsigned n, int shape, int response, unsigned capacity, float scale, int edge,
                  uint32_t seed, const uint8_t* pool) {
    uint32_t rng = seed * 2654435761u + 0x9E3779B9u;
    float size[3] = { 0.1f, 0.1f, 0.1f }, pos[3] = { 0.0f, 0.0f, 0.0f };
    memset(im, 0, sizeof *im);
    fix(im);
    for (int i = 0; i < REGS; ++i)
        for (int k = 0; k < 4; ++k) im->gpr[i]._u32[k] = 0x5A5A0000u ^ (uint32_t)(i * 4 + k) * 0x01010101u;
    im->gpr[0] = spu_il(RETURN);
    im->gpr[1] = spu_il(STACK);
    im->gpr[3] = spu_il(P_ADDR);
    im->gpr[4] = spu_il(Q_ADDR);
    put_pool(im->ls, pool);
    for (uint32_t a = P_ADDR; a < P_ADDR + 1792; a += 4) put32(im->ls, a, next(&rng) | 1u);
    put32(im->ls, P_ADDR + 4, BASE);
    put32(im->ls, P_ADDR + 8, n);
    put32(im->ls, P_ADDR + 684, 0);
    put32(im->ls, P_ADDR + 688, capacity);
    put32(im->ls, P_ADDR + 692, CONTACTS);
    putf(im->ls, P_ADDR + 1780, scale);
    for (uint32_t a = Q_ADDR; a < Q_ADDR + 128; a += 4) put32(im->ls, a, next(&rng) | 1u);
    putf(im->ls, Q_ADDR + 0x10, 1.0f);
    putf(im->ls, Q_ADDR + 0x24, 1.0f);
    putf(im->ls, Q_ADDR + 0x38, 1.0f);
    putf(im->ls, Q_ADDR + 0x40, 3.0f);
    putf(im->ls, Q_ADDR + 0x44, 3.0f);
    putf(im->ls, Q_ADDR + 0x48, 3.0f);
    putf(im->ls, Q_ADDR + 0x50, 1.0f);
    putf(im->ls, Q_ADDR + 0x54, 1.0f);
    putf(im->ls, Q_ADDR + 0x58, 1.0f);
    putf(im->ls, Q_ADDR + 0x60, 0.0f);
    putf(im->ls, Q_ADDR + 0x64, 0.0f);
    putf(im->ls, Q_ADDR + 0x68, 0.0f); /* the centre of the box: 0, or no directed case hits */
    put32(im->ls, Q_ADDR + 116, response ? 0x01000000u : 0u);
    if (edge == 2) { /* one special value in each vector of the box */
        putf(im->ls, Q_ADDR + 0x14, fbits(F_INF));
        putf(im->ls, Q_ADDR + 0x28, fbits(F_NAN_PAYLOAD));
        putf(im->ls, Q_ADDR + 0x3C, fbits(F_DENORMAL));
        putf(im->ls, Q_ADDR + 0x40, fbits(F_NEG_ZERO));
        putf(im->ls, Q_ADDR + 0x4C, fbits(F_INF));
        putf(im->ls, Q_ADDR + 0x54, fbits(F_NAN));
        putf(im->ls, Q_ADDR + 0x5C, fbits(F_DENORMAL));
        putf(im->ls, Q_ADDR + 0x64, fbits(F_TWO_126));
        putf(im->ls, Q_ADDR + 0x68, fbits(F_NEG_ZERO));
    }
    if (shape == SHAPE_RANDOM && next(&rng) % 8 == 0) putf(im->ls, Q_ADDR + 0x50, special(&rng));
    for (uint32_t a = CONTACTS; a < CONTACTS + 16u * (n < 64 ? 64 : n); a += 4) put32(im->ls, a, next(&rng));
    for (unsigned i = 0; i < n; ++i) {
        const uint32_t r = BASE + 128u * i;
        uint32_t flag = 1u;
        size[0] = size[1] = size[2] = 0.1f;
        switch (shape) {
        case SHAPE_SKIP: flag = 0; /* fall through */
        case SHAPE_NEAR: for (int k = 0; k < 3; ++k) pos[k] = frand(&rng, 0.0f, 1.0f); break;
        case SHAPE_FAR: for (int k = 0; k < 3; ++k) pos[k] = frand(&rng, 2.5f, 5.0f); break;
        case SHAPE_CUBE: for (int k = 0; k < 3; ++k) pos[k] = frand(&rng, -5.0f, 5.0f); break;
        case SHAPE_INSIDE: for (int k = 0; k < 3; ++k) pos[k] = frand(&rng, -0.5f, 0.5f); break;
        default: {
            const uint32_t pick = next(&rng);
            flag = pick % 10u < 3u ? 0u : (pick % 10u < 4u ? 0x00000100u << (pick % 4u) : 1u);
            const uint32_t place = pick >> 28;
            for (int k = 0; k < 3; ++k) {
                if (place == 15u) pos[k] = special(&rng);
                else if (place < 4u) pos[k] = frand(&rng, 2.5f, 9.0f);
                else if (place < 7u) pos[k] = frand(&rng, -0.5f, 0.5f);
                else pos[k] = frand(&rng, -6.0f, 6.0f);
                size[k] = next(&rng) % 25u == 0u ? special(&rng) : frand(&rng, 0.01f, 2.0f);
            }
            break;
        }
        }
        if (edge == 1) for (int k = 0; k < 3; ++k) size[k] = special(&rng);
        if (edge == 3) for (int k = 0; k < 3; ++k) pos[k] = special(&rng);
        put_record(im->ls, r, flag, size, pos);
    }
}

/* Runs the kernel from LS 0x0A700 up to the check after the prologue. The source is word 1 of
   ENTRY_REG with its lowest set bit as the mask: the prologue does not write that register and
   does not save it, so the word holds its entry value and the first check stops the run. That
   check is the entry of the block. The stop state is complete: no byte of it comes from the source.
   Returns 0 and gives the stop address. */
static int capture_entry(const image* start, image* e, unsigned* address) {
    const uint32_t status = start->gpr[ENTRY_REG]._u32[1];
    const uint32_t mask = status ? status & (0u - status) : 0u;
    copy_image(e, start);
    if (!mask) {
        printf("FAIL entry: word 1 of r%d is 0, so the source has no bit to stop at\n", ENTRY_REG);
        return 1;
    }
    set_source(e, ENTRY_REG, 1, mask, 1);
    const int r = kernel_run(&e->state, 0x0A700);
    *address = e->state.bail_pc;
    clear_source(e);
    e->gpr[ENTRY_REG]._u32[2] = start->gpr[ENTRY_REG]._u32[2]; /* the word that held the mask */
    if (memcmp(&e->gpr[ENTRY_REG], &start->gpr[ENTRY_REG], 16) != 0) {
        printf("FAIL entry: r%d changed before the first check\n", ENTRY_REG);
        return 1;
    }
    if (r != 0 || (*address != LOOP && *address != EPILOGUE)) {
        printf("FAIL entry: the kernel returns %d at %05X, expected a stop at %05X or %05X\n", r, *address, LOOP,
               EPILOGUE);
        return 1;
    }
    return 0;
}

/* Is the byte of int_enable one that the block does not read? reg and word give event_status; the
   mask word holds its natural value. The run with the source (int_enable 0) must equal the run
   without. */
static int probe(image* e, int reg, int word, uint32_t natural_mask) {
    copy_image(&I[6], e);
    copy_image(&I[7], e);
    kernel_run(&I[6].state, LOOP);
    set_source(&I[7], reg, word, natural_mask, 0);
    kernel_run(&I[7].state, LOOP);
    clear_source(&I[7]);
    g_quiet = 1;
    const unsigned diff = compare(&I[6], &I[7], "probe");
    g_quiet = 0;
    return diff == 0;
}

/* The mask value for a source on r85 (word 1) that lets the checks at turn counter s pass and stops
   at the first check after the next step. */
static uint32_t epilogue_mask(uint32_t s) {
    uint32_t k = 1;
    if (s) {
        k = 0;
        while (s & (1u << k)) ++k;
    }
    return (1u << k) - s;
}

static void run_case(const char* name, const image* start) {
    image* e = &I[1];
    image* r = &I[2];
    image* k = &I[3];
    image* plain = &I[4];
    image* rc = &I[5];
    image* kc = &I[6];
    image* temp = &I[7];
    unsigned address = 0, stops = 0;
    unsigned bad = g_fail;
    char line[160];
    ++g_cases;
    if (capture_entry(start, e, &address)) {
        ++g_fail;
        return;
    }
    const uint32_t n = get32(e->ls, P_ADDR + 8);
    if (address == EPILOGUE) { /* count 0: the block is the epilogue */
        copy_image(r, e);
        copy_image(k, e);
        const int rr = reference_run(&r->state, EPILOGUE);
        const int kr = kernel_run(&k->state, EPILOGUE);
        ++g_runs;
        if (rr != 1 || kr != 1 || compare(r, k, name) != 0) ++g_fail;
        else ++g_equal;
        copy_image(temp, start);
        if (kernel_run(&temp->state, 0x0A700) != 1 || memcmp(temp->ls, k->ls, LS_SIZE) != 0) {
            printf("FAIL %s: the whole function LS 0x0A700 does not give the local store of the reference\n", name);
            ++g_fail;
        } else ++g_full;
        snprintf(line, sizeof line, "CASE %-26s N=0 epilogue run %s\n", name, bad == g_fail ? "OK" : "FAIL");
        printf("%s", line);
        return;
    }
    /* run: both forms from the entry state to the end */
    copy_image(r, e);
    copy_image(k, e);
    const int rr = reference_run(&r->state, LOOP);
    const int kr = kernel_run(&k->state, LOOP);
    ++g_runs;
    const int run_bad = rr != 1 || kr != 1 || compare(r, k, name) != 0;
    if (run_bad) {
        ++g_fail;
        printf("FAIL %s: run returns reference %d kernel %d\n", name, rr, kr);
    } else ++g_equal;
    copy_image(plain, k);
    copy_image(temp, start);
    {
        uint32_t at[4];
        unsigned count = 0;
        if (kernel_run(&temp->state, 0x0A700) != 1) {
            ++g_fail;
            printf("FAIL %s: the whole function LS 0x0A700 returns %d at %05X\n", name,
                   kernel_run(&temp->state, 0x0A700), temp->state.bail_pc);
        } else if ((count = ls_diffs(temp, plain, at, 4)) != 0) {
            ++g_fail;
            printf("FAIL %s: the whole function LS 0x0A700 does not give the local store of the kernel run from the "
                   "entry state: %u quadwords, first %05X %05X\n", name, count, at[0], count > 1 ? at[1] : 0u);
        } else ++g_full;
    }
    /* the check at LS 0x0ABEC from the entry state: a source on r85 stops at the first check after
       the first step. It is that check when the count is 1. */
    copy_image(rc, e);
    copy_image(kc, e);
    set_source(rc, 85, 1, epilogue_mask(0), 1);
    set_source(kc, 85, 1, epilogue_mask(0), 1);
    const int br = reference_run(&rc->state, LOOP);
    const int bk = kernel_run(&kc->state, LOOP);
    clear_source(rc);
    clear_source(kc);
    if (br != bk) {
        ++g_fail;
        printf("FAIL %s epilogue source from the entry: reference returns %d, kernel %d\n", name, br, bk);
    } else if (br == 0) {
        if (rc->state.bail_pc != kc->state.bail_pc || compare(rc, kc, "stop from the entry") != 0) ++g_fail;
        if (br == 0 && rc->state.bail_pc == EPILOGUE) ++g_epilogue_stops;
    }
    /* trace: a stop at each check of the block. The source is r100 (TRACE_REG). From each stop the
       forms run on to the end without a source: that end must equal the plain run. */
    copy_image(r, e);
    copy_image(k, e);
    set_source(r, TRACE_REG, 1, TRACE_MASK, 1);
    set_source(k, TRACE_REG, 1, TRACE_MASK, 1);
    ++g_traces;
    const unsigned limit = n <= 24u ? 6u * n + 16u : 9u;
    for (unsigned iteration = 0; iteration < limit; ++iteration) {
        const unsigned entry_r = r->state.bail_pc, entry_k = k->state.bail_pc;
        const int tr = reference_run(&r->state, entry_r);
        const int tk = kernel_run(&k->state, entry_k);
        if (tr != tk) {
            ++g_fail;
            printf("FAIL %s trace %u: reference returns %d, kernel %d\n", name, iteration, tr, tk);
            break;
        }
        if (tr == 1 || at_return(r) || at_return(k)) { /* both ended */
            if ((tr == 1) != (tk == 1) || at_return(r) != at_return(k)) {
                ++g_fail;
                printf("FAIL %s trace %u: the forms end differently, reference %d at %05X bail %05X, kernel %d at "
                       "%05X bail %05X\n", name, iteration, tr, r->state.pc & 0x3ffffu, r->state.bail_pc & 0x3ffffu,
                       tk, k->state.pc & 0x3ffffu, k->state.bail_pc & 0x3ffffu);
            } else if (compare(r, k, "trace end") != 0) ++g_fail;
            break;
        }
        ++stops;
        g_stop_count[r->state.bail_pc == LOOP ? 0 : (r->state.bail_pc == STEP ? 1 : (r->state.bail_pc == EPILOGUE ? 2 : 3))] += 1;
        if (compare(r, k, "stop") != 0) {
            ++g_fail;
            break;
        }
        ++g_stops;
        /* from the stop to the end, without a source */
        copy_image(rc, r);
        copy_image(kc, k);
        clear_source(rc);
        clear_source(kc);
        const int er = reference_run(&rc->state, rc->state.bail_pc);
        const int ek = kernel_run(&kc->state, kc->state.bail_pc);
        if ((er == 1 || at_return(rc)) && (ek == 1 || at_return(kc)) && compare(rc, kc, "end from stop") == 0) {
            ++g_ends;
            g_quiet = 1;
            const unsigned plain_diff = compare(rc, plain, "end from stop against the plain run");
            g_quiet = 0;
            if (g_debug)
                printf("TRACE %s stop %u at %05X, r80 %08X r85 %u: end against the plain run %u differences\n", name,
                       iteration, entry_r, r->gpr[80]._u32[0], r->gpr[85]._u32[0], plain_diff);
            if (plain_diff == 0) ++g_end_plain;
            else {
                ++g_fail;
                compare(rc, plain, "end from stop against the plain run");
            }
        } else {
            ++g_fail;
            printf("FAIL %s trace %u: from the stop to the end, reference %d at %05X bail %05X, kernel %d at %05X bail "
                   "%05X\n", name, iteration, er, rc->state.pc & 0x3ffffu, rc->state.bail_pc & 0x3ffffu, ek,
                   kc->state.pc & 0x3ffffu, kc->state.bail_pc & 0x3ffffu);
        }
        /* the check at LS 0x0ABEC: a source on r85 from this stop */
        copy_image(temp, r);
        copy_image(rc, k);
        const uint32_t s = r->gpr[85]._u32[0];
        set_source(temp, 85, 1, epilogue_mask(s), 1);
        set_source(rc, 85, 1, epilogue_mask(s), 1);
        const int ar = reference_run(&temp->state, temp->state.bail_pc);
        const int ak = kernel_run(&rc->state, rc->state.bail_pc);
        clear_source(temp);
        clear_source(rc);
        if (ar != ak) {
            ++g_fail;
            printf("FAIL %s epilogue source at r85 %u: reference returns %d, kernel %d\n", name, s, ar, ak);
        } else if (ar == 0 && temp->state.bail_pc == EPILOGUE) {
            ++g_epilogue_stops;
            if (compare(temp, rc, "epilogue stop") != 0) ++g_fail;
        }
    }
    snprintf(line, sizeof line, "CASE %-26s N=%-4u contacts=%-3u count=%-4u run %s stops=%u\n", name, n,
             get32(plain->ls, P_ADDR + 684), get32(plain->ls, P_ADDR + 8), bad == g_fail ? "OK" : "FAIL", stops);
    printf("%s", line);
}

static void directed(const uint8_t* pool) {
    build(&I[0], 16, SHAPE_SKIP, 0, 64, 1.0f, 0, 1, pool);
    run_case("skipped", &I[0]);
    build(&I[0], 16, SHAPE_NEAR, 0, 64, 1.0f, 0, 2, pool);
    run_case("no_hit", &I[0]);
    build(&I[0], 16, SHAPE_NEAR, 0, 64, 1.0f, 0, 3, pool);
    putf(I[0].ls, BASE + 128u * 5u + 0x30, 3.0f);
    putf(I[0].ls, BASE + 128u * 5u + 0x34, 3.0f);
    putf(I[0].ls, BASE + 128u * 5u + 0x38, 3.0f);
    run_case("one_hit", &I[0]);
    build(&I[0], 16, SHAPE_FAR, 0, 64, 1.0f, 0, 4, pool);
    run_case("all_hit", &I[0]);
    build(&I[0], 16, SHAPE_FAR, 1, 64, 1.0f, 0, 5, pool);
    run_case("all_hit_remove", &I[0]);
    build(&I[0], 24, SHAPE_NEAR, 1, 64, 1.0f, 0, 6, pool);
    for (unsigned i = 0; i < 24; i += 3) putf(I[0].ls, BASE + 128u * i + 0x30, 4.0f);
    for (unsigned i = 1; i < 24; i += 3) put32(I[0].ls, BASE + 128u * i + 100, 0u);
    run_case("mixed_remove", &I[0]);
    build(&I[0], 16, SHAPE_INSIDE, 0, 64, 1.0f, 0, 7, pool);
    run_case("inside", &I[0]);
    build(&I[0], 16, SHAPE_FAR, 0, 64, 0.05f, 0, 8, pool);
    run_case("limit", &I[0]);
    build(&I[0], 16, SHAPE_FAR, 0, 0, 1.0f, 0, 9, pool);
    run_case("list_empty", &I[0]);
    build(&I[0], 16, SHAPE_FAR, 1, 3, 1.0f, 0, 10, pool);
    run_case("list_three_remove", &I[0]);
    build(&I[0], 12, SHAPE_CUBE, 0, 64, 1.0f, 1, 11, pool);
    run_case("edge_size", &I[0]);
    build(&I[0], 12, SHAPE_CUBE, 0, 64, 1.0f, 3, 12, pool);
    run_case("edge_position", &I[0]);
    build(&I[0], 12, SHAPE_CUBE, 0, 64, 1.0f, 2, 13, pool);
    run_case("edge_box", &I[0]);
    build(&I[0], 12, SHAPE_NEAR, 0, 64, 1.0f, 0, 14, pool);
    putf(I[0].ls, Q_ADDR + 0x10, fbits(F_INF)); /* size 0.1, axis inf, and a zero size lane */
    for (unsigned i = 0; i < 12; ++i) putf(I[0].ls, BASE + 128u * i, 0.0f);
    run_case("axis_inf_size_zero", &I[0]);
    for (int v = 0; v < 4; ++v) {
        static const uint32_t bits[4] = { F_NAN_PAYLOAD, F_INF, F_DENORMAL, F_NEG_ZERO };
        char name[32];
        build(&I[0], 8, SHAPE_CUBE, v % 2, 64, fbits(bits[v]), 0, 15, pool);
        snprintf(name, sizeof name, "scale_%08X", bits[v]);
        run_case(name, &I[0]);
    }
    build(&I[0], 0, SHAPE_NEAR, 0, 64, 1.0f, 0, 16, pool);
    run_case("count_zero", &I[0]);
    build(&I[0], 1, SHAPE_SKIP, 0, 64, 1.0f, 0, 17, pool);
    run_case("one_skip", &I[0]);
    build(&I[0], 1, SHAPE_NEAR, 0, 64, 1.0f, 0, 18, pool);
    run_case("one_no_hit", &I[0]);
    build(&I[0], 1, SHAPE_FAR, 1, 64, 1.0f, 0, 19, pool);
    run_case("one_hit_remove", &I[0]);
    build(&I[0], 2, SHAPE_NEAR, 0, 64, 1.0f, 0, 20, pool);
    put32(I[0].ls, BASE + 128u + 100, 0u);
    run_case("two_skip_hot", &I[0]);
    build(&I[0], 2, SHAPE_NEAR, 0, 64, 1.0f, 0, 21, pool);
    put32(I[0].ls, BASE + 100, 0u);
    run_case("two_hot_skip", &I[0]);
    build(&I[0], 2, SHAPE_FAR, 1, 64, 1.0f, 0, 22, pool);
    put32(I[0].ls, BASE + 100, 0u);
    run_case("two_hit_skip_remove", &I[0]);
    build(&I[0], 2, SHAPE_FAR, 1, 64, 1.0f, 0, 23, pool);
    run_case("two_hits_remove", &I[0]);
    build(&I[0], 12, SHAPE_FAR, 0, 64, 1.0f, 0, 24, pool);
    for (unsigned i = 0; i < 12; ++i)
        put32(I[0].ls, BASE + 128u * i + 100, i % 3 == 0 ? 0x00000100u << (i % 4u) : (i % 3 == 1 ? 0xFF000000u : 0u));
    run_case("flag_words", &I[0]);
    /* A turn outside the box, then a hit (the cold path), then a skip: the step of the skip turn
       must not park the tail state of the first turn. */
    build(&I[0], 3, SHAPE_NEAR, 0, 64, 1.0f, 0, 15, pool);
    for (unsigned i = 0; i < 3; ++i) putf(I[0].ls, BASE + 128u * 1u + 0x30 + 4u * i, 3.0f);
    put32(I[0].ls, BASE + 100, 0u);
    run_case("hot_cold_skip", &I[0]);
}

/* Builds random case c of a seed. The seed 1..seeds and c give all values. Returns the count. */
static unsigned build_random(image* im, const uint8_t* pool, unsigned seeds, unsigned seed, unsigned c, char* name,
                             size_t size) {
    uint32_t rng = seed * 0x9E3779B9u;
    unsigned n = 0;
    for (unsigned i = 0; i <= c; ++i) {
        n = next(&rng) % 101u;
        if (next(&rng) % 2u) n %= 25u;
        const int shape = (int)(next(&rng) % 6u);
        const int edge = (int)(next(&rng) % 13u);
        const float scale = next(&rng) % 12u == 0u ? special(&rng) : frand(&rng, 0.01f, 4.0f);
        if (i == c)
            build(im, n, shape == SHAPE_RANDOM ? SHAPE_RANDOM : (int)(next(&rng) % 5), (int)(next(&rng) % 2u),
                  next(&rng) % (n + 2u), scale, edge < 4 ? edge : 0, seed * 1000u + c, pool);
    }
    (void)seeds;
    snprintf(name, size, "random_%u_%02u", seed, c);
    return n;
}

static void random_cases(const uint8_t* pool, unsigned seeds, unsigned per_seed) {
    char name[48];
    for (unsigned seed = 1; seed <= seeds; ++seed)
        for (unsigned c = 0; c < per_seed; ++c) {
            build_random(&I[0], pool, seeds, seed, c, name, sizeof name);
            run_case(name, &I[0]);
        }
}

static void show(const char* what, const image* im) {
    char h3[40], h4[40], h80[40];
    hex16(&im->gpr[3], h3);
    hex16(&im->gpr[4], h4);
    hex16(&im->gpr[80], h80);
    printf("DEBUG   %-34s returns at %05X; r3 %s r4 %s r80 %s r85 %08X\n", what, im->state.pc & 0x3ffffu, h3, h4,
           h80, im->gpr[85]._u32[0]);
}

/* One case with a stop at each check of the block: the source takes every bit of word 1 of r80.
   Prints the run from the entry to the end, the run from each stop to the end, and the state of
   each stop. Usage: particle_box_collision.exe debug <case>; case is `skipped`, `no_hit` or
   random_<seed>_<c>. */
static int debug_case(const uint8_t* pool, const char* which) {
    const uint64_t scope = spu_sf_simd_enter();
    image* r = &I[2];
    image* k = &I[3];
    image* rc = &I[5];
    image* kc = &I[6];
    char name[48];
    unsigned address = 0;
    unsigned n;
    if (strcmp(which, "skipped") == 0 || strcmp(which, "no_hit") == 0) {
        n = 16;
        build(&I[0], n, which[0] == 's' ? SHAPE_SKIP : SHAPE_NEAR, 0, 64, 1.0f, 0, which[0] == 's' ? 1 : 2, pool);
        snprintf(name, sizeof name, "%s", which);
    } else {
        unsigned seed = 1, c = 0;
        if (sscanf(which, "random_%u_%u", &seed, &c) != 2) {
            printf("FAIL debug: unknown case %s\n", which);
            spu_sf_simd_leave(scope);
            return 2;
        }
        n = build_random(&I[0], pool, 1, seed, c, name, sizeof name);
    }
    printf("DEBUG %s N=%u: P words", name, n);
    for (unsigned a = 0; a < 16; a += 4) printf(" %08X", get32(I[0].ls, P_ADDR + a));
    printf("\n");
    if (capture_entry(&I[0], &I[1], &address)) {
        spu_sf_simd_leave(scope);
        return 1;
    }
    show("entry state", &I[1]);
    image* plain = &I[4];
    copy_image(plain, &I[1]);
    copy_image(k, &I[1]);
    kernel_run(&plain->state, LOOP);
    show("plain kernel run", plain);
    copy_image(k, &I[1]);
    kernel_run(&k->state, LOOP);
    copy_image(r, &I[1]);
    reference_run(&r->state, LOOP);
    g_quiet = 1;
    printf("DEBUG plain run reference against kernel: %u differences\n", compare(r, k, "plain"));
    g_quiet = 0;
    copy_image(r, &I[1]);
    copy_image(k, &I[1]);
    set_source(r, TRACE_REG, 1, TRACE_MASK, 1);
    set_source(k, TRACE_REG, 1, TRACE_MASK, 1);
    for (unsigned iteration = 0;; ++iteration) {
        const int tr = reference_run(&r->state, r->state.bail_pc);
        const int tk = kernel_run(&k->state, k->state.bail_pc);
        if (tr != tk || tr == 1) {
            printf("DEBUG end after %u stops: reference %d, kernel %d\n", iteration, tr, tk);
            show("end reference", r);
            show("end kernel", k);
            break;
        }
        g_quiet = 1;
        const unsigned diff = compare(r, k, "stop");
        g_quiet = 0;
        char line[96];
        snprintf(line, sizeof line, "stop %u at %05X against kernel: %u differences", iteration, r->state.bail_pc,
                 diff);
        show(line, r);
        if (diff) {
            compare(r, k, "stop");
            break;
        }
        copy_image(kc, k);
        clear_source(rc);
        clear_source(kc);
        const int er = reference_run(&rc->state, rc->state.bail_pc);
        const int ek = kernel_run(&kc->state, kc->state.bail_pc);
        g_quiet = 1;
        const unsigned against = compare(rc, plain, "quiet"), forms = compare(rc, kc, "quiet");
        g_quiet = 0;
        snprintf(line, sizeof line, "  from the stop to the end: %d, against plain %u, forms %u", er, against, forms);
        show(line, rc);
        show("  kernel", kc);
    }
    clear_source(r);
    clear_source(k);
    spu_sf_simd_leave(scope);
    return g_fail != 0;
}

static int check(const uint8_t* pool) {
    const uint64_t scope = spu_sf_simd_enter();
    g_mask_distance = (ptrdiff_t)offsetof(spu_context, event_mask) - (ptrdiff_t)offsetof(spu_context, event_status);
    g_enable_distance = (ptrdiff_t)offsetof(spu_context, int_enable) - (ptrdiff_t)offsetof(spu_context, event_status);
    printf("SOURCE event_mask at %+td, int_enable at %+td bytes from event_status\n", g_mask_distance, g_enable_distance);
    if (g_mask_distance != 4) {
        printf("FAIL the layout of spu_context changed: event_mask must be the word after event_status\n");
        spu_sf_simd_leave(scope);
        return 1;
    }
    /* the inert probe needs one entry state */
    build(&I[0], 8, SHAPE_NEAR, 0, 64, 1.0f, 0, 99, pool);
    unsigned address = 0;
    if (capture_entry(&I[0], &I[1], &address)) {
        spu_sf_simd_leave(scope);
        return 1;
    }
    g_debug = getenv("BLOCK_DEBUG") != NULL;
    /* r100 is a constant of the block. Its words 1 to 3 are not read, so the source there does not
       change a result. That must hold: the trace compares the end of each stop with the plain run.
       r85 is the turn counter. The block reads word 0 of it. The source on r85 stops at the check of
       the epilogue only, and both forms carry its bytes. */
    g_inert_r100 = probe(&I[1], TRACE_REG, 1, TRACE_MASK);
    g_inert_r85 = probe(&I[1], 85, 1, epilogue_mask(0));
    const ptrdiff_t at = g_enable_distance + 4; /* bytes from word 1 of the register to int_enable */
    for (int i = 0; i < 2; ++i) {
        const int reg = i ? 85 : TRACE_REG;
        printf("SOURCE r%d word 1: int_enable at register %td word %td: inert %d\n", reg, reg + at / 16,
               at % 16 / 4, i ? g_inert_r85 : g_inert_r100);
    }
    if (!g_inert_r100) {
        printf("FAIL the source on r%d changes the result of the block: the trace would not be exact\n", TRACE_REG);
        ++g_fail;
    }
    directed(pool);
    random_cases(pool, 8, 48);
    printf("STOPS loop %u, step %u, epilogue %u, inner %u, epilogue source %u\n", g_stop_count[0], g_stop_count[1],
           g_stop_count[2], g_stop_count[3], g_epilogue_stops);
    if (g_stop_count[3]) {
        printf("FAIL %u stops at an address inside the call of the list write: the reference cannot run from there\n",
               g_stop_count[3]);
        ++g_fail;
    }
    printf("BLOCK pool=%s cases=%u runs=%u equal=%u whole=%u traces=%u stops=%u ends=%u end_plain=%u epilogue=%u "
           "inner=%u fail=%u\n", g_pool_name, g_cases, g_runs, g_equal, g_full, g_traces, g_stops, g_ends,
           g_end_plain, g_epilogue_stops, g_stop_count[3], g_fail);
    spu_sf_simd_leave(scope);
    return g_fail != 0;
}

#if defined(_WIN32)
static unsigned long long now_ns(void) {
    static long long frequency;
    long long t;
    if (frequency == 0) QueryPerformanceFrequency(&frequency);
    QueryPerformanceCounter(&t);
    return (unsigned long long)((long double)t * 1e9L / (long double)frequency);
}
#else
static unsigned long long now_ns(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (unsigned long long)ts.tv_sec * 1000000000ull + (unsigned long long)ts.tv_nsec;
}
#endif

enum { BENCH_N = 1024, BENCH_PASSES = 9, BENCH_CALLS = 20 };

static void bench_shape(const char* name, int shape, int response, const uint8_t* pool) {
    static const char* side[2] = { "lifted", "kernel" };
    double time[BENCH_PASSES][2];
    double med[2], lo[2], hi[2];
    unsigned address = 0;
    build(&I[0], BENCH_N, shape, response, 4u * BENCH_N, 1.0f, 0, 7, pool);
    if (capture_entry(&I[0], &I[1], &address) || address != LOOP) {
        ++g_fail;
        return;
    }
    for (int p = 0; p < BENCH_PASSES; ++p) {
        const int first = p % 2; /* the sides alternate */
        for (int q = 0; q < 2; ++q) {
            const int s = (first + q) % 2;
            unsigned long long total = 0;
            for (int c = 0; c < BENCH_CALLS; ++c) {
                copy_image(&I[2], &I[1]);
                const unsigned long long t0 = now_ns();
                const int done = s ? kernel_run(&I[2].state, LOOP) : reference_run(&I[2].state, LOOP);
                const unsigned long long t1 = now_ns();
                if (done != 1) {
                    printf("FAIL bench %s: side %s does not end\n", name, side[s]);
                    ++g_fail;
                    return;
                }
                total += t1 - t0;
            }
            time[p][s] = (double)total / BENCH_CALLS;
        }
    }
    for (int s = 0; s < 2; ++s) {
        double v[BENCH_PASSES];
        for (int p = 0; p < BENCH_PASSES; ++p) v[p] = time[p][s];
        for (int a = 1; a < BENCH_PASSES; ++a) { /* insertion sort */
            const double x = v[a];
            int b = a - 1;
            while (b >= 0 && v[b] > x) {
                v[b + 1] = v[b];
                --b;
            }
            v[b + 1] = x;
        }
        med[s] = v[BENCH_PASSES / 2];
        lo[s] = v[0];
        hi[s] = v[BENCH_PASSES - 1];
    }
    printf("BENCH %-18s N=%u lifted_ns=%.1f lifted_lo=%.1f lifted_hi=%.1f kernel_ns=%.1f kernel_lo=%.1f kernel_hi=%.1f "
           "kernel_per_lifted=%.3f\n", name, BENCH_N, med[0], lo[0], hi[0], med[1], lo[1], hi[1], med[1] / med[0]);
}

static int bench(const uint8_t* pool) {
    const uint64_t scope = spu_sf_simd_enter();
    bench_shape("skipped", SHAPE_SKIP, 0, pool);
    bench_shape("no_hit", SHAPE_NEAR, 0, pool);
    bench_shape("hit_contacts", SHAPE_FAR, 0, pool);
    bench_shape("hit_remove", SHAPE_FAR, 1, pool);
    spu_sf_simd_leave(scope);
    return g_fail != 0;
}

int main(int argc, char** argv) {
    uint8_t pool[80];
    const uint8_t* raw = NULL;
    if (argc >= 3 && strcmp(argv[1], "debug") != 0) {
        FILE* f = fopen(argv[2], "rb");
        if (!f || fread(pool, 1, 80, f) != 80) {
            printf("FAIL cannot read 80 bytes of the pool file %s\n", argv[2]);
            return 2;
        }
        fclose(f);
        raw = pool;
        g_pool_name = "file";
    } else g_pool_name = "synthetic";
    if (argc >= 2 && strcmp(argv[1], "check") == 0) return check(raw);
    if (argc >= 2 && strcmp(argv[1], "bench") == 0) return bench(raw);
    if (argc >= 3 && strcmp(argv[1], "debug") == 0) return debug_case(raw, argv[2]);
    printf("usage: particle_box_collision.exe check|bench [pool file] | debug <case>\n");
    return 2;
}
