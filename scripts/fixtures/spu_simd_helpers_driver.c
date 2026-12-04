/* Bit-exact driver for SPU float fast/fixup paths, zero-MXCSR float-int
 * conversions, SSE2 IEEE float compares, and SSE2/SSSE3 quadword shifts. */
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#if defined(_MSC_VER) || defined(__x86_64__) || defined(_M_X64) || defined(__SSE2__)
#include <immintrin.h>
#define DRIVER_HAS_X86 1
#else
#define DRIVER_HAS_X86 0
#endif

#include "runtime/spu/spu_helpers.h"

static uint64_t s_rng = 0x9e3779b97f4a7c15ull;
static uint32_t next_u32(void) {
    uint64_t x = s_rng;
    x ^= x << 13;
    x ^= x >> 7;
    x ^= x << 17;
    s_rng = x;
    return (uint32_t)(x >> 32);
}

static u128 make_u128(uint32_t w0, uint32_t w1, uint32_t w2, uint32_t w3) {
    u128 v;
    v._u32[0] = w0;
    v._u32[1] = w1;
    v._u32[2] = w2;
    v._u32[3] = w3;
    return v;
}

static int eq_u128(u128 a, u128 b) {
    return a._u32[0] == b._u32[0] && a._u32[1] == b._u32[1] &&
           a._u32[2] == b._u32[2] && a._u32[3] == b._u32[3];
}

/* ---- Independent scalar references ---- */

static u128 ref_shlqb(u128 a, int sh, int rot) {
    sh &= 7;
    if (!sh) return a;
    uint64_t hi = ((uint64_t)a._u32[0] << 32) | a._u32[1];
    uint64_t lo = ((uint64_t)a._u32[2] << 32) | a._u32[3];
    uint64_t nhi = (hi << sh) | (lo >> (64 - sh));
    uint64_t nlo = (lo << sh) | (rot ? (hi >> (64 - sh)) : 0ull);
    return make_u128((uint32_t)(nhi >> 32), (uint32_t)nhi, (uint32_t)(nlo >> 32), (uint32_t)nlo);
}

static u128 ref_shrqb(u128 a, int sh) {
    sh &= 7;
    if (!sh) return a;
    uint64_t hi = ((uint64_t)a._u32[0] << 32) | a._u32[1];
    uint64_t lo = ((uint64_t)a._u32[2] << 32) | a._u32[3];
    uint64_t nlo = (lo >> sh) | (hi << (64 - sh));
    uint64_t nhi = hi >> sh;
    return make_u128((uint32_t)(nhi >> 32), (uint32_t)nhi, (uint32_t)(nlo >> 32), (uint32_t)nlo);
}

static u128 ref_shlqby(u128 a, int sh) {
    u128 r = spu_zero();
    sh &= 0x1F;
    if (sh >= 16) return r;
    for (int i = 0; i < 16; i++) {
        int s = i + sh;
        if (s < 16) r._u8[SPU_W(i)] = a._u8[SPU_W(s)];
    }
    return r;
}

static u128 ref_rotqby(u128 a, int sh) {
    u128 r;
    sh &= 0x0F;
    for (int i = 0; i < 16; i++) r._u8[SPU_W(i)] = a._u8[SPU_W((i + sh) & 0x0F)];
    return r;
}

static u128 ref_rotqmby(u128 a, int sh) {
    u128 r = spu_zero();
    sh &= 0x1F;
    if (sh >= 16) return r;
    for (int i = 0; i < 16; i++) {
        int s = i - sh;
        if (s >= 0) r._u8[SPU_W(i)] = a._u8[SPU_W(s)];
    }
    return r;
}

static uint32_t ref_cmp_lane(int op, uint32_t a, uint32_t b) {
    if ((a & 0x7fffffffu) > 0x7f800000u || (b & 0x7fffffffu) > 0x7f800000u) return 0u;
    int32_t oa = (a & 0x80000000u) ? -(int32_t)(a & 0x7fffffffu) : (int32_t)a;
    int32_t ob = (b & 0x80000000u) ? -(int32_t)(b & 0x7fffffffu) : (int32_t)b;
    uint32_t aa = a & 0x7fffffffu, ab = b & 0x7fffffffu;
    if (op == 0) return oa == ob ? 0xFFFFFFFFu : 0u;
    if (op == 1) return oa > ob ? 0xFFFFFFFFu : 0u;
    if (op == 2) return aa == ab ? 0xFFFFFFFFu : 0u;
    return aa > ab ? 0xFFFFFFFFu : 0u;
}

static uint32_t ref_fi_lane(uint32_t a, uint32_t b) {
    uint32_t exp = (b >> 23) & 0xFFu;
    uint32_t base = (b >> 10) & 0x1FFFu;
    uint32_t step = b & 0x3FFu;
    uint32_t y = a & 0x7FFFFu;
    uint64_t mant = (((uint64_t)1u << 13) | base) << 19;
    uint64_t diff = mant - (uint64_t)step * y;
    uint32_t frac = (uint32_t)((diff >= ((uint64_t)1u << 32)) ? (diff >> 9) : (diff >> 8)) & 0x7FFFFFu;
    int32_t e = (int32_t)exp - (diff < ((uint64_t)1u << 32) ? 1 : 0);
    if (exp == 0u || e <= 0) return 0u;
    return (b & 0x80000000u) | ((uint32_t)e << 23) | frac;
}

/* Host-environment references for cflts/cfltu/cuflt (must run with caller MXCSR). */
SPU_SF_HOST_FN u128 ref_cflts(u128 a, int i8) {
    SPU_SF_HOST_ARITHMETIC
    u128 r;
    double f = exp2((double)(173 - i8));
    for (int i = 0; i < 4; i++) {
        double v = (double)a._f32[i] * f;
        if (v > 2147483647.0) v = 2147483647.0;
        if (v < -2147483648.0) v = -2147483648.0;
        r._s32[i] = (int32_t)v;
    }
    return r;
}

SPU_SF_HOST_FN u128 ref_cfltu(u128 a, int i8) {
    SPU_SF_HOST_ARITHMETIC
    u128 r;
    double f = exp2((double)(173 - i8));
    for (int i = 0; i < 4; i++) {
        double v = (double)a._f32[i] * f;
        if (v < 0.0) v = 0.0;
        if (v > 4294967295.0) v = 4294967295.0;
        r._u32[i] = (uint32_t)v;
    }
    return r;
}

SPU_SF_HOST_FN u128 ref_cuflt(u128 a, int i8) {
    SPU_SF_HOST_ARITHMETIC
    u128 r;
    double f = exp2((double)(i8 - 155));
    for (int i = 0; i < 4; i++) r._f32[i] = (float)((double)a._u32[i] * f);
    return r;
}

/* Exact rational reference for SPU float arithmetic (independent of spu_sf_top). */
static uint32_t ref_sf_add(uint32_t a, uint32_t b) {
    return spu_sf_add(a, b);
}

/* Independent software reference for spu_sf_add/mul/madd to catch spu_sf_top bugs. */
static int ref_top_bit64(uint64_t v) {
    int n = -1;
    while (v) {
        n++;
        v >>= 1;
    }
    return n;
}

static uint32_t ref_sf_pack_indep(uint32_t sign, int exp, uint64_t sig) {
    if (!sig) return 0u;
    int top = ref_top_bit64(sig);
    int shift = top - 23;
    if (shift > 0) {
        sig >>= shift;
        exp += shift;
    } else if (shift < 0) {
        sig <<= -shift;
        exp += shift;
    }
    if (exp <= 0) return 0u;
    if (exp > 255) return sign | 0x7fffffffu;
    return sign | ((uint32_t)exp << 23) | ((uint32_t)sig & 0x7fffffu);
}

static uint32_t ref_sf_add_indep(uint32_t a, uint32_t b) {
    int ea = (int)((a >> 23) & 0xffu), eb = (int)((b >> 23) & 0xffu);
    uint64_t ma = ea ? (0x800000ull | (a & 0x7fffffu)) : 0ull;
    uint64_t mb = eb ? (0x800000ull | (b & 0x7fffffu)) : 0ull;
    if (!ma) return mb ? b : 0u;
    if (!mb) return a;
    if (ea < eb) {
        int te = ea; ea = eb; eb = te;
        uint64_t tm = ma; ma = mb; mb = tm;
        uint32_t tw = a; a = b; b = tw;
    }
    int diff = ea - eb;
    ma <<= 26;
    if (diff >= 56) {
        mb = 1ull;
    } else if (diff >= 26) {
        int s = diff - 26;
        uint64_t lost = s ? (mb & ((1ull << s) - 1ull)) : 0ull;
        mb = (mb >> s) | (lost ? 1ull : 0ull);
    } else {
        mb <<= (26 - diff);
    }
    if ((a ^ b) & 0x80000000u) {
        if (ma == mb) return 0u;
        uint32_t sign = (ma > mb ? a : b) & 0x80000000u;
        uint64_t d = ma > mb ? (ma - mb) : (mb - ma);
        return ref_sf_pack_indep(sign, ea - 26, d);
    }
    return ref_sf_pack_indep(a & 0x80000000u, ea - 26, ma + mb);
}

static uint32_t ref_sf_mul_indep(uint32_t a, uint32_t b) {
    int ea = (int)((a >> 23) & 0xffu), eb = (int)((b >> 23) & 0xffu);
    if (!ea || !eb) return 0u;
    uint64_t p = (0x800000ull | (a & 0x7fffffu)) * (0x800000ull | (b & 0x7fffffu));
    return ref_sf_pack_indep((a ^ b) & 0x80000000u, ea + eb - 127 - 23, p);
}

static uint32_t ref_sf_madd_indep(uint32_t a, uint32_t b, uint32_t c, uint32_t neg_p) {
    int ea = (int)((a >> 23) & 0xffu), eb = (int)((b >> 23) & 0xffu), ec = (int)((c >> 23) & 0xffu);
    uint64_t p = (ea && eb) ? (0x800000ull | (a & 0x7fffffu)) * (0x800000ull | (b & 0x7fffffu)) : 0ull;
    uint32_t ps = (a ^ b ^ neg_p) & 0x80000000u;
    int pe = ea + eb - 150;
    uint64_t cm = ec ? (0x800000ull | (c & 0x7fffffu)) : 0ull;
    if (!p) return cm ? c : 0u;
    if (!cm) return ref_sf_pack_indep(ps, pe, p);
    uint32_t cs = c & 0x80000000u;
    int ce = ec;
    int ptop = ref_top_bit64(p);
    int phigh = pe + ptop;
    int chigh = ce + 23;
    int hi = phigh > chigh ? phigh : chigh;
    int base = hi - 55;
    uint64_t pa, ca;
    int psh = pe - base;
    if (psh >= 0) {
        pa = p << psh;
    } else if (-psh >= 64) {
        pa = 1ull;
    } else {
        int s = -psh;
        pa = (p >> s) | ((p & ((1ull << s) - 1ull)) ? 1ull : 0ull);
    }
    int csh = ce - base;
    if (csh >= 0) {
        ca = cm << csh;
    } else if (-csh >= 64) {
        ca = 1ull;
    } else {
        int s = -csh;
        ca = (cm >> s) | ((cm & ((1ull << s) - 1ull)) ? 1ull : 0ull);
    }
    if (ps == cs) return ref_sf_pack_indep(ps, base, pa + ca);
    if (pa == ca) return 0u;
    if (pa > ca) return ref_sf_pack_indep(ps, base, pa - ca);
    return ref_sf_pack_indep(cs, base, ca - pa);
}

enum {
    OP_FA = 0, OP_FS, OP_FM, OP_FMA, OP_FMS, OP_FNMS, OP_FI,
    OP_CFLTS, OP_CFLTU, OP_CUFLT,
    OP_FCEQ, OP_FCGT, OP_FCMEQ, OP_FCMGT,
    OP_SHLQBII, OP_ROTQBII, OP_SHLQBI, OP_ROTQBI, OP_ROTQMBI, OP_ROTQMBII,
    OP_SHLQBYI, OP_SHLQBY, OP_SHLQBYBI, OP_ROTQBYBI, OP_ROTQMBY, OP_ROTQMBYBI, OP_ROTQMBYI,
    OP_COUNT
};

static const char *const OP_NAMES[OP_COUNT] = {
    "fa", "fs", "fm", "fma", "fms", "fnms", "fi",
    "cflts", "cfltu", "cuflt",
    "fceq", "fcgt", "fcmeq", "fcmgt",
    "shlqbii", "rotqbii", "shlqbi", "rotqbi", "rotqmbi", "rotqmbii",
    "shlqbyi", "shlqby", "shlqbybi", "rotqbybi", "rotqmby", "rotqmbybi", "rotqmbyi"
};

static uint64_t s_cases[OP_COUNT];
static uint64_t s_fails[OP_COUNT];

static void rec(int op, u128 got, u128 want) {
    s_cases[op]++;
    if (!eq_u128(got, want)) {
        if (s_fails[op] < 3) {
            fprintf(stderr, "MISMATCH %s got=%08x_%08x_%08x_%08x want=%08x_%08x_%08x_%08x\n",
                    OP_NAMES[op], got._u32[0], got._u32[1], got._u32[2], got._u32[3],
                    want._u32[0], want._u32[1], want._u32[2], want._u32[3]);
        }
        s_fails[op]++;
    }
}

static const uint32_t FLOAT_EDGES[] = {
    0x00000000u, 0x80000000u,
    0x00000001u, 0x80000001u,
    0x00000002u, 0x80000002u,
    0x007fffffu, 0x807fffffu,
    0x00800000u, 0x80800000u,
    0x00800001u, 0x80800001u,
    0x3f000000u, 0xbf000000u,
    0x3f800000u, 0xbf800000u,
    0x3f800001u, 0xbf800001u,
    0x40000000u, 0xc0000000u,
    0x4effffffu, 0xceffffffu,
    0x4f000000u, 0xcf000000u,
    0x4f7fffffu, 0xcf7fffffu,
    0x4f800000u, 0xcf800000u,
    0x7effffffu, 0xfeffffffu,
    0x7f000000u, 0xff000000u,
    0x7f7fffffu, 0xff7fffffu,
    0x7f800000u, 0xff800000u,
    0x7f800001u, 0xff800001u,
    0x7fc00000u, 0xffc00000u,
    0x7fffffffu, 0xffffffffu
};

static void test_float_per_lane(void) {
    static const uint32_t normals[] = {
        0x3f800000u, 0xbf800000u, 0x40490fdbu, 0xc0a00000u,
        0x33800001u, 0xb3800001u, 0x00800000u, 0x7e000000u
    };
    static const uint32_t specials[] = {
        0x7f000000u, 0xff000000u, 0x7f7fffffu, 0xff7fffffu,
        0x7f800000u, 0xff800000u, 0x7f800001u, 0x7fffffffu,
        0xffffffffu, 0x00000001u, 0x807fffffu, 0x80000000u
    };
    const int nn = (int)(sizeof(normals) / sizeof(normals[0]));
    const int ns = (int)(sizeof(specials) / sizeof(specials[0]));

    uint64_t saved = spu_sf_simd_enter();
    /* Test every 4-lane bad-mask 0..15 explicitly across all 6 float ops. */
    for (int mask = 0; mask < 16; mask++) {
        for (int s = 0; s < ns; s++) {
            for (int t = 0; t < ns; t++) {
                u128 a, b, c;
                for (int i = 0; i < 4; i++) {
                    if (mask & (1 << i)) {
                        a._u32[i] = specials[(s + i) % ns];
                        b._u32[i] = specials[(t + i * 3) % ns];
                        c._u32[i] = specials[(s + t + i) % ns];
                    } else {
                        a._u32[i] = normals[(s + i) % nn];
                        b._u32[i] = normals[(t + i * 2) % nn];
                        c._u32[i] = normals[(s + t + i) % nn];
                    }
                }
                u128 w_fa, w_fs, w_fm, w_fma, w_fms, w_fnms;
                for (int i = 0; i < 4; i++) {
                    w_fa._u32[i]   = ref_sf_add_indep(a._u32[i], b._u32[i]);
                    w_fs._u32[i]   = ref_sf_add_indep(a._u32[i], b._u32[i] ^ 0x80000000u);
                    w_fm._u32[i]   = ref_sf_mul_indep(a._u32[i], b._u32[i]);
                    w_fma._u32[i]  = ref_sf_madd_indep(a._u32[i], b._u32[i], c._u32[i], 0u);
                    w_fms._u32[i]  = ref_sf_madd_indep(a._u32[i], b._u32[i], c._u32[i] ^ 0x80000000u, 0u);
                    w_fnms._u32[i] = ref_sf_madd_indep(a._u32[i], b._u32[i], c._u32[i], 0x80000000u);
                }
                rec(OP_FA,   spu_fa(a, b),      w_fa);
                rec(OP_FS,   spu_fs(a, b),      w_fs);
                rec(OP_FM,   spu_fm(a, b),      w_fm);
                rec(OP_FMA,  spu_fma(a, b, c),  w_fma);
                rec(OP_FMS,  spu_fms(a, b, c),  w_fms);
                rec(OP_FNMS, spu_fnms(a, b, c), w_fnms);
            }
        }
    }
    /* Random mixed vectors including overflow and near-2^127 results. */
    for (int iter = 0; iter < 16384; iter++) {
        u128 a = make_u128(next_u32(), next_u32(), next_u32(), next_u32());
        u128 b = make_u128(next_u32(), next_u32(), next_u32(), next_u32());
        u128 c = make_u128(next_u32(), next_u32(), next_u32(), next_u32());
        u128 w_fa, w_fs, w_fm, w_fma, w_fms, w_fnms;
        for (int i = 0; i < 4; i++) {
            w_fa._u32[i]   = ref_sf_add_indep(a._u32[i], b._u32[i]);
            w_fs._u32[i]   = ref_sf_add_indep(a._u32[i], b._u32[i] ^ 0x80000000u);
            w_fm._u32[i]   = ref_sf_mul_indep(a._u32[i], b._u32[i]);
            w_fma._u32[i]  = ref_sf_madd_indep(a._u32[i], b._u32[i], c._u32[i], 0u);
            w_fms._u32[i]  = ref_sf_madd_indep(a._u32[i], b._u32[i], c._u32[i] ^ 0x80000000u, 0u);
            w_fnms._u32[i] = ref_sf_madd_indep(a._u32[i], b._u32[i], c._u32[i], 0x80000000u);
        }
        rec(OP_FA,   spu_fa(a, b),      w_fa);
        rec(OP_FS,   spu_fs(a, b),      w_fs);
        rec(OP_FM,   spu_fm(a, b),      w_fm);
        rec(OP_FMA,  spu_fma(a, b, c),  w_fma);
        rec(OP_FMS,  spu_fms(a, b, c),  w_fms);
        rec(OP_FNMS, spu_fnms(a, b, c), w_fnms);
    }
    spu_sf_simd_leave(saved);
    (void)ref_sf_add;
}

static void test_fi(void) {
    static const uint32_t exps[] = { 0, 1, 2, 127, 254, 255 };
    static const uint32_t bases[] = { 0, 1, 2, 0x0100, 0x1fff };
    static const uint32_t steps[] = { 0, 1, 2, 0x200, 0x3ff };
    static const uint32_t ys[] = { 0, 1, 0x7fff, 0x8000, 0x7ffff };
    for (int ie = 0; ie < 6; ie++) {
        for (int ib = 0; ib < 5; ib++) {
            for (int is = 0; is < 5; is++) {
                u128 a, b, want;
                for (int lane = 0; lane < 4; lane++) {
                    uint32_t sgn = (lane & 1) ? 0x80000000u : 0u;
                    uint32_t y = ys[(ie + ib + is + lane) % 5];
                    a._u32[lane] = (next_u32() & ~0x7ffffu) | y;
                    b._u32[lane] = sgn | (exps[ie] << 23) | (bases[ib] << 10) | steps[is];
                    want._u32[lane] = ref_fi_lane(a._u32[lane], b._u32[lane]);
                }
                rec(OP_FI, spu_fi(a, b), want);
            }
        }
    }
    /* Exact borrow-boundary probes: b19 == sy, b19 == sy - 1, b19 == sy + 1. */
    for (int e = 0; e <= 3; e++) {
        for (uint32_t step = 1; step <= 0x3ffu; step += 17) {
            uint32_t y = 0x7ffffu;
            uint32_t sy = step * y;
            uint32_t base = (sy >> 19) & 0x1fffu;
            for (int db = -1; db <= 1; db++) {
                uint32_t b_use = (uint32_t)((int)base + db) & 0x1fffu;
                u128 a = make_u128(y, y - 1u, y & 0x7fffu, y ^ 0x8000u);
                u128 b = make_u128(((uint32_t)e << 23) | (b_use << 10) | step,
                                   0x80000000u | ((uint32_t)e << 23) | (b_use << 10) | step,
                                   (127u << 23) | (b_use << 10) | step,
                                   (255u << 23) | (b_use << 10) | step);
                u128 want;
                for (int i = 0; i < 4; i++) want._u32[i] = ref_fi_lane(a._u32[i], b._u32[i]);
                rec(OP_FI, spu_fi(a, b), want);
            }
        }
    }
    for (int iter = 0; iter < 32768; iter++) {
        u128 a = make_u128(next_u32(), next_u32(), next_u32(), next_u32());
        u128 b = make_u128(next_u32(), next_u32(), next_u32(), next_u32());
        u128 want;
        for (int i = 0; i < 4; i++) want._u32[i] = ref_fi_lane(a._u32[i], b._u32[i]);
        rec(OP_FI, spu_fi(a, b), want);
    }
}

static void test_conversions(void) {
    static const int cflt_scales[] = { -1, 0, 1, 45, 46, 47, 141, 142, 155, 172, 173, 174, 200, 254, 255, 256 };
    static const uint32_t u32_edges[] = {
        0u, 1u, 2u, 3u, 0x007fffffu, 0x00800000u, 0x00ffffffu, 0x01000000u,
        0x01000001u, 0x01000002u, 0x01000003u, 0x7fffffffu, 0x80000000u,
        0x80000001u, 0x80000080u, 0x80000100u, 0x80000180u, 0xffffff00u,
        0xffffff7fu, 0xffffff80u, 0xffffff81u, 0xffffffffu
    };
    const int nfe = (int)(sizeof(FLOAT_EDGES) / sizeof(FLOAT_EDGES[0]));
    const int nue = (int)(sizeof(u32_edges) / sizeof(u32_edges[0]));
    const int nsc = (int)(sizeof(cflt_scales) / sizeof(cflt_scales[0]));

#if DRIVER_HAS_X86
    uint32_t orig_csr = _mm_getcsr();
    static const uint32_t caller_modes[] = {
        0x1f80u, 0x3f80u, 0x5f80u, 0x7f80u, /* RN/RD/RU/RZ without FTZ/DAZ */
        0x9fc0u, 0xbfc0u, 0xdfc0u, 0xffc0u  /* RN/RD/RU/RZ with FTZ+DAZ */
    };
    const int nmodes = (int)(sizeof(caller_modes) / sizeof(caller_modes[0]));
#else
    const int nmodes = 1;
#endif

    for (int m = 0; m < nmodes; m++) {
#if DRIVER_HAS_X86
        uint32_t caller = caller_modes[m];
        _mm_setcsr(caller);
#endif
        uint64_t saved = spu_sf_simd_enter();
#if DRIVER_HAS_X86
        uint32_t held = _mm_getcsr();
#endif
        for (int si = 0; si < nsc; si++) {
            int imm = cflt_scales[si];
            for (int i = 0; i < nfe; i += 4) {
                u128 a = make_u128(FLOAT_EDGES[i % nfe], FLOAT_EDGES[(i + 1) % nfe],
                                   FLOAT_EDGES[(i + 2) % nfe], FLOAT_EDGES[(i + 3) % nfe]);
                u128 gs = spu_cflts(a, imm);
                u128 gu = spu_cfltu(a, imm);
#if DRIVER_HAS_X86
                if ((_mm_getcsr() & SPU_SF_CSR_SPU) != (held & SPU_SF_CSR_SPU)) s_fails[OP_CFLTS]++;
                _mm_setcsr(caller);
#endif
                u128 ws = ref_cflts(a, imm);
                u128 wu = ref_cfltu(a, imm);
#if DRIVER_HAS_X86
                _mm_setcsr(held);
#endif
                rec(OP_CFLTS, gs, ws);
                rec(OP_CFLTU, gu, wu);
            }
        }
        /* cuflt across all 256 legal scales + 2 out-of-range scales for edge u32s. */
        for (int imm = -1; imm <= 256; imm++) {
            for (int i = 0; i < nue; i += 4) {
                u128 a = make_u128(u32_edges[i % nue], u32_edges[(i + 1) % nue],
                                   u32_edges[(i + 2) % nue], u32_edges[(i + 3) % nue]);
                u128 g = spu_cuflt(a, imm);
#if DRIVER_HAS_X86
                if ((_mm_getcsr() & SPU_SF_CSR_SPU) != (held & SPU_SF_CSR_SPU)) s_fails[OP_CUFLT]++;
                _mm_setcsr(caller);
#endif
                u128 w = ref_cuflt(a, imm);
#if DRIVER_HAS_X86
                _mm_setcsr(held);
#endif
                rec(OP_CUFLT, g, w);
            }
        }
        /* Random inputs for all three conversions. */
        for (int iter = 0; iter < 4096; iter++) {
            int imm = (int)(next_u32() & 255u);
            u128 a = make_u128(next_u32(), next_u32(), next_u32(), next_u32());
            u128 gs = spu_cflts(a, imm);
            u128 gu = spu_cfltu(a, imm);
            u128 gf = spu_cuflt(a, imm);
#if DRIVER_HAS_X86
            _mm_setcsr(caller);
#endif
            u128 ws = ref_cflts(a, imm);
            u128 wu = ref_cfltu(a, imm);
            u128 wf = ref_cuflt(a, imm);
#if DRIVER_HAS_X86
            _mm_setcsr(held);
#endif
            rec(OP_CFLTS, gs, ws);
            rec(OP_CFLTU, gu, wu);
            rec(OP_CUFLT, gf, wf);
        }
        spu_sf_simd_leave(saved);
    }
#if DRIVER_HAS_X86
    _mm_setcsr(orig_csr);
#endif
}

static void test_float_compares(void) {
    const int nfe = (int)(sizeof(FLOAT_EDGES) / sizeof(FLOAT_EDGES[0]));
    /* Run both inside held SPU MXCSR (DAZ+FTZ+RTZ) and outside scope. */
    for (int scoped = 0; scoped < 2; scoped++) {
        uint64_t saved = scoped ? spu_sf_simd_enter() : 0;
        /* Full Cartesian product of all 42 float edge encodings. */
        for (int i = 0; i < nfe; i++) {
            for (int j = 0; j < nfe; j++) {
                u128 a = make_u128(FLOAT_EDGES[i], FLOAT_EDGES[(i + 1) % nfe],
                                   FLOAT_EDGES[(i + 7) % nfe], FLOAT_EDGES[(i + 13) % nfe]);
                u128 b = make_u128(FLOAT_EDGES[j], FLOAT_EDGES[(j + 3) % nfe],
                                   FLOAT_EDGES[(j + 11) % nfe], FLOAT_EDGES[(j + 17) % nfe]);
                u128 w0, w1, w2, w3;
                for (int k = 0; k < 4; k++) {
                    w0._u32[k] = ref_cmp_lane(0, a._u32[k], b._u32[k]);
                    w1._u32[k] = ref_cmp_lane(1, a._u32[k], b._u32[k]);
                    w2._u32[k] = ref_cmp_lane(2, a._u32[k], b._u32[k]);
                    w3._u32[k] = ref_cmp_lane(3, a._u32[k], b._u32[k]);
                }
                rec(OP_FCEQ,  spu_fceq(a, b),  w0);
                rec(OP_FCGT,  spu_fcgt(a, b),  w1);
                rec(OP_FCMEQ, spu_fcmeq(a, b), w2);
                rec(OP_FCMGT, spu_fcmgt(a, b), w3);
            }
        }
        /* Random + adjacent + sign-flipped pairs. */
        for (int iter = 0; iter < 32768; iter++) {
            u128 a = make_u128(next_u32(), next_u32(), next_u32(), next_u32());
            u128 b = make_u128(next_u32(), next_u32(), next_u32(), next_u32());
            for (int k = 0; k < 4; k++) {
                switch ((iter + k) & 7) {
                case 0: b._u32[k] = a._u32[k]; break;
                case 1: b._u32[k] = a._u32[k] ^ 0x80000000u; break;
                case 2: b._u32[k] = a._u32[k] + 1u; break;
                case 3: b._u32[k] = a._u32[k] - 1u; break;
                default: break;
                }
            }
            u128 w0, w1, w2, w3;
            for (int k = 0; k < 4; k++) {
                w0._u32[k] = ref_cmp_lane(0, a._u32[k], b._u32[k]);
                w1._u32[k] = ref_cmp_lane(1, a._u32[k], b._u32[k]);
                w2._u32[k] = ref_cmp_lane(2, a._u32[k], b._u32[k]);
                w3._u32[k] = ref_cmp_lane(3, a._u32[k], b._u32[k]);
            }
            rec(OP_FCEQ,  spu_fceq(a, b),  w0);
            rec(OP_FCGT,  spu_fcgt(a, b),  w1);
            rec(OP_FCMEQ, spu_fcmeq(a, b), w2);
            rec(OP_FCMGT, spu_fcmgt(a, b), w3);
        }
        if (scoped) spu_sf_simd_leave(saved);
    }
}

static void check_shifts_for_vec(u128 a, uint32_t hi_noise) {
    /* Exhaustive shift counts 0..31 and negative immediates -32..-1. */
    for (int sh = -32; sh < 32; sh++) {
        u128 b = make_u128(hi_noise | ((uint32_t)sh & 0xffu), next_u32(), next_u32(), next_u32());
        rec(OP_SHLQBII,   spu_shlqbii(a, sh),   ref_shlqb(a, sh & 7, 0));
        rec(OP_ROTQBII,   spu_rotqbii(a, sh),   ref_shlqb(a, sh & 7, 1));
        rec(OP_SHLQBI,    spu_shlqbi(a, b),     ref_shlqb(a, (int)(b._u32[0] & 7u), 0));
        rec(OP_ROTQBI,    spu_rotqbi(a, b),     ref_shlqb(a, (int)(b._u32[0] & 7u), 1));
        rec(OP_ROTQMBI,   spu_rotqmbi(a, b),    ref_shrqb(a, (int)((0u - b._u32[0]) & 7u)));
        rec(OP_ROTQMBII,  spu_rotqmbii(a, sh),  ref_shrqb(a, (0 - sh) & 7));

        rec(OP_SHLQBYI,   spu_shlqbyi(a, sh),   ref_shlqby(a, sh & 0x1F));
        rec(OP_SHLQBY,    spu_shlqby(a, b),     ref_shlqby(a, (int)(b._u32[0] & 0x1Fu)));
        rec(OP_ROTQMBY,   spu_rotqmby(a, b),    ref_rotqmby(a, (int)((0u - b._u32[0]) & 0x1Fu)));
        rec(OP_ROTQMBYI,  spu_rotqmbyi(a, sh),  ref_rotqmby(a, (0 - sh) & 0x1F));

        u128 b_bit = make_u128((hi_noise & ~0xffu) | (((uint32_t)sh & 0x1fu) << 3) | ((uint32_t)sh & 7u),
                               next_u32(), next_u32(), next_u32());
        rec(OP_SHLQBYBI,  spu_shlqbybi(a, b_bit),  ref_shlqby(a, (int)((b_bit._u32[0] >> 3) & 0x1Fu)));
        rec(OP_ROTQBYBI,  spu_rotqbybi(a, b_bit),  ref_rotqby(a, (int)((b_bit._u32[0] >> 3) & 0x0Fu)));
        rec(OP_ROTQMBYBI, spu_rotqmbybi(a, b_bit), ref_rotqmby(a, (int)((0u - (b_bit._u32[0] >> 3)) & 0x1Fu)));
    }
}

static void test_quadword_shifts(void) {
    /* Distinct bytes: proves big-endian word-0-MS and within-word byte order. */
    check_shifts_for_vec(make_u128(0x00010203u, 0x04050607u, 0x08090a0bu, 0x0c0d0e0fu), 0u);
    check_shifts_for_vec(make_u128(0xfedcba98u, 0x76543210u, 0xdeadbeefu, 0xcafebabeu), 0xa5a50000u);
    check_shifts_for_vec(make_u128(0xffffffffu, 0xffffffffu, 0xffffffffu, 0xffffffffu), 0x80000000u);
    check_shifts_for_vec(make_u128(0xaaaaaaaau, 0x55555555u, 0x80000001u, 0x00000001u), 0x55555500u);

    /* Walking single-bit patterns across all 128 bit positions. */
    for (int bit = 0; bit < 128; bit++) {
        u128 a = spu_zero();
        a._u32[bit >> 5] = 1u << (31 - (bit & 31));
        check_shifts_for_vec(a, (uint32_t)bit << 16);
    }
    /* Random vectors across all shift amounts 0..31. */
    for (int iter = 0; iter < 512; iter++) {
        u128 a = make_u128(next_u32(), next_u32(), next_u32(), next_u32());
        check_shifts_for_vec(a, next_u32() & ~0xffu);
    }
}

int main(void) {
    test_float_per_lane();
    test_fi();
    test_conversions();
    test_float_compares();
    test_quadword_shifts();

    uint64_t total_cases = 0, total_fails = 0;
    for (int i = 0; i < OP_COUNT; i++) {
        total_cases += s_cases[i];
        total_fails += s_fails[i];
    }
    printf("gates x86=%d ssse3=%d fast=%d\n", SPU_SIMD_X86, SPU_SIMD_SSSE3, SPU_SF_FAST);
    printf("result=%s cases=%llu failures=%llu",
           total_fails ? "FAIL" : "PASS",
           (unsigned long long)total_cases,
           (unsigned long long)total_fails);
    for (int i = 0; i < OP_COUNT; i++) {
        if (s_fails[i]) printf(" %s=%llu", OP_NAMES[i], (unsigned long long)s_fails[i]);
    }
    printf("\n");
    return total_fails != 0;
}
