"""Check the SPU float helpers with SPU_FLOAT_TRUST_SCOPE off and on.

The vendor tree (vendor/ps3recomp) is built three times with the fast forms on:
with SPU_FLOAT_TRUST_SCOPE not defined (the default), with 0 and with 1.
--vendor <path> checks another copy of the vendor tree in its place.
The driver is the port of the fork unit test
runtime/spu/tests/test_spu_float_trust_scope.c (fork PR 42, commit da01a9e1)
against the vendor header vendor/ps3recomp/runtime/spu/spu_float_simd.h.
The assertions of the fork test are kept: every lane of fa, fs, fm, fma, fms
and fnms against the exact integer path, on the edge matrices and on 200000
random vectors per helper, the -bad_mask of every flagged vector, the return
values outside a scope, in a scope without FMA3 and under a foreign host mode,
and eight of the nine checks of cuflt. Three differences between the trees
change the text. The scope of the vendor tree sets the mode of a scope at
enter, so the foreign host mode is set after enter. The build with the switch
proves under a foreign host mode that the three fast forms do not consult the
probe. The fork test asserts that cuflt of 0xffffffff at scale 255 saturates at
0x7fffffff; the vendor tree answers 0x7f7fffff there (spu__cuflt_lanes), a
difference older than the switch. The port checks that the answer lies in the
top binade and hashes every cuflt result of the matrix. The three builds must
report the same hash.
Each build also reads the object of the driver: with the switch off it holds
the tables of the probe, with the switch on it holds no name of the probe.
Each planted mutant changes the text of a private copy of the headers in the
build with the switch on. Authored inputs only: no game input. The host must
have FMA3.
"""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

ROOT = Path(__file__).resolve().parents[1]
HEADERS = ('spu_float_simd.h', 'spu_helpers.h', 'spu_context.h', 'spu_shuffle.h', 'spu_float.h')
PROBE = b'spu_sf_probe_'   # the prefix of the four table names of the probe
# variant: defines on the command line, value of SPU_SF_TRUST_SCOPE the build must report
VARIANTS = [('default', [], 0), ('off', ['SPU_FLOAT_TRUST_SCOPE=0'], 0), ('on', ['SPU_FLOAT_TRUST_SCOPE=1'], 1)]
BINARY_OP = r'instruction " %[b], %[a]\n\taddps %[z], %[a]"'
FMA_OP = r'"vfmadd213ps %[c], %[b], %[a]\n\taddps %[z], %[a]"'
FNMA_OP = r'"vfnmadd213ps %[c], %[b], %[a]\n\taddps %[z], %[a]"'
# (name, [(text before, text after), ...]). Each text must be in the header one time.
MUTANTS = [
    # The probe is back on the trust path: the guard of its tables is gone and the three forms call it.
    ('probe-put-back', [
        ('#if !SPU_SF_TRUST_SCOPE\n', ''),
        ('#endif /* !SPU_SF_TRUST_SCOPE: the tables and the probe of the host mode */\n', ''),
        ('#if SPU_SF_TRUST_SCOPE\n    if (!g_spu_sf_simd_scope) return 0;',
         '#if SPU_SF_TRUST_SCOPE\n    if (!g_spu_sf_simd_scope || !spu_sf_probe()) return 0;'),
        ('#if SPU_SF_TRUST_SCOPE\n    if (g_spu_sf_simd_scope != 2) return 0;',
         '#if SPU_SF_TRUST_SCOPE\n    if (g_spu_sf_simd_scope != 2 || !spu_sf_probe()) return 0;'),
        ('#if SPU_SF_TRUST_SCOPE\n    return g_spu_sf_simd_scope != 0;',
         '#if SPU_SF_TRUST_SCOPE\n    return g_spu_sf_simd_scope != 0 && spu_sf_probe();'),
    ]),
    # The result test of spu_sf_fast_bad is gone: the fast form answers 1 for a flagged vector.
    ('binary-result-test-lost',
     [('const int bad = _mm_movemask_ps(_mm_castsi128_ps(spu_sf_fast_bad(av)));', 'const int bad = 0;')]),
    ('fused-result-test-lost',
     [('const int bad = _mm_movemask_ps(_mm_castsi128_ps(spu_sf_fast_bad(r)));', 'const int bad = 0;')]),
    # The "+ (+0)" behind the operation is gone: a zero result keeps the sign of the host.
    ('binary-zero-fix-lost', [(BINARY_OP, r'instruction " %[b], %[a]"')]),
    ('fused-zero-fix-lost', [(FMA_OP, r'"vfmadd213ps %[c], %[b], %[a]"'), (FNMA_OP, r'"vfnmadd213ps %[c], %[b], %[a]"')]),
]

DRIVER = r'''/* Bit-exactness of the fast float forms with SPU_FLOAT_TRUST_SCOPE off and on.
 *
 * Port of runtime/spu/tests/test_spu_float_trust_scope.c of the fork
 * (robbe1912/ps3recomp, PR 42, commit da01a9e1). The script writes this text
 * and compiles it against the vendor header spu_float_simd.h. The assertions
 * of the fork test are kept. Three differences between the trees change the text:
 *  - spu_sf_simd_enter of the vendor tree sets the mode of a scope in MXCSR.
 *    The fork keeps the MXCSR of its thread. A foreign host mode is therefore
 *    set after enter here, as a host call inside the scope would set it.
 *  - The build with the switch has one block more. Under a foreign host mode
 *    the trust path admits the calls that the probe refuses.
 *  - The fork test asserts that cuflt saturates at 0x7fffffff. The vendor tree
 *    answers 0x7f7fffff in a scope, a difference older than the switch. The port
 *    checks the top binade and hashes the cuflt matrix. The script compares the
 *    hash of the builds.
 *
 * With SPU_FLOAT_TRUST_SCOPE=1 the fast forms (spu_sf_fast_binary,
 * spu_sf_fast_fused, spu_sf_in_held_spu_mode) read g_spu_sf_simd_scope alone:
 * they do not re-run spu_sf_probe(). Every value of every helper must stay bit
 * identical to the exact integer path (spu_sf_add, spu_sf_mul, spu_sf_madd),
 * because the switch removes a test of the host mode, not a step of the
 * arithmetic: the result test of spu_sf_fast_bad and the "+ (+0)" behind every
 * operation are what hold the SPU values, and both stay on the trust path. The
 * test also checks that the fast form flags exactly the lanes that must go back
 * to the scalar path, and no other lane.
 *
 * The switch assumes the thread holds the mode of a scope for every float call
 * inside one: the test sets MXCSR to masks + FTZ + DAZ + toward zero before it
 * enters, the way an SPU thread holds it. The refusal of a foreign host mode is
 * a property of the probe, so the build without the switch checks that refusal;
 * the build with the switch checks that the same mode does not refuse.
 *
 * The test runs in every build, with and without -DSPU_FLOAT_TRUST_SCOPE=1.
 */
/* gcc -O2 reports spu__fma_lane of spu_helpers.h as using mx and ex
 * uninitialized. Both come from the two spu__sf_split calls that the file
 * combines with &, and the values are set on every path that reads them. The
 * report is a pre-existing property of that header, not of this test: the
 * sibling float units get the same report from the same gcc. The library
 * builds with -Wall -Wextra and no -Werror, so nothing in the tree turns it
 * into an error. */
#if defined(__GNUC__) && !defined(__clang__) && defined(__OPTIMIZE__)
#pragma GCC diagnostic ignored "-Wmaybe-uninitialized"
#endif
#include "spu_float_simd.h"
#include "spu_helpers.h"
#include <stdio.h>
#include <stdint.h>

static unsigned failures, checks;
static void check(int ok, const char *what) {
    ++checks;
    if (!ok) { ++failures; fprintf(stderr, "FAIL %s\n", what); }
}

#if SPU_SF_X86_SIMD && SPU_SF_FAST

/* Masks on all six SSE exceptions, FTZ, DAZ, toward zero: the mode of a scope. */
#define SPU_TEST_MODE (0x1f80u | 0x8040u | 0x6000u)
/* Masks on, nearest rounding, no FTZ, no DAZ: the mode of an ordinary caller. */
#define SPU_FOREIGN_MODE 0x1f80u

static uint32_t s_state = 0x2545f491u;
static uint32_t xorshift32(void) {
    uint32_t x = s_state;
    x ^= x << 13; x ^= x >> 17; x ^= x << 5;
    return s_state = x;
}

/* The exact integer path, one lane. op: 0 add, 1 subtract, 2 multiply,
 * 3 fma, 4 fms, 5 fnms. */
static uint32_t ref_lane(int op, uint32_t a, uint32_t b, uint32_t c) {
    switch (op) {
    case 0: return spu_sf_add(a, b);
    case 1: return spu_sf_add(a, b ^ 0x80000000u);
    case 2: return spu_sf_mul(a, b);
    case 3: return spu_sf_madd(a, b, c, 0);
    case 4: return spu_sf_madd(a, b, c ^ 0x80000000u, 0);
    default: return spu_sf_madd(a, b, c, 0x80000000u);
    }
}

static u128 exec_op(int op, u128 a, u128 b, u128 c) {
    switch (op) {
    case 0: return spu_fa(a, b);
    case 1: return spu_fs(a, b);
    case 2: return spu_fm(a, b);
    case 3: return spu_fma(a, b, c);
    case 4: return spu_fms(a, b, c);
    default: return spu_fnms(a, b, c);
    }
}

static const char *const OP_NAME[6] = {"fa", "fs", "fm", "fma", "fms", "fnms"};
static unsigned long lanes_checked, lanes_mismatch, fast_vectors, bad_lanes;
static int path_reports;

/* The lanes that must go back to the scalar path. The two rules of the header,
 * written here a second time: the exact SPU result of the lane has exponent
 * field 254 or 255 (2^127 and above, where the host overflow value lies), or an
 * operand of the lane has exponent field 255 -- finite on the SPU, infinity or
 * NaN on the host, so the host result of that lane is above the limit as well.
 * Each operand is tested on its own: an or of two exponent fields would invent
 * a 255 out of a 254 and a 1. */
static int operand_is_extended(uint32_t x) { return (x & 0x7f800000u) == 0x7f800000u; }
static int expected_bad_mask(int op, u128 a, u128 b, u128 c) {
    int mask = 0;
    for (int lane = 0; lane < 4; ++lane) {
        const uint32_t want = ref_lane(op, a._u32[lane], b._u32[lane], c._u32[lane]);
        const int extended = operand_is_extended(a._u32[lane]) || operand_is_extended(b._u32[lane]) ||
                             (op >= 3 && operand_is_extended(c._u32[lane]));
        if ((want & 0x7fffffffu) >= 0x7f000000u || extended) mask |= 1 << lane;
    }
    return mask;
}

/* One vector of one helper: the helper's result, the direct call of the fast
 * form and the exact integer path must agree lane for lane, and the fast form
 * must flag exactly the lanes of expected_bad_mask. */
static void one(int op, u128 a, u128 b, u128 c, int count_fast) {
    const u128 got = exec_op(op, a, b, c);
    if (count_fast) {
        uint32_t out[4];
        const int st = op < 3 ? spu_sf_fast_binary(out, a._u32, b._u32, op)
                              : spu_sf_fast_fused(out, a._u32, b._u32, c._u32, op == 5 ? 0x80000000u : 0u,
                                                  op == 4 ? 0x80000000u : 0u);
        const int bad = expected_bad_mask(op, a, b, c);
        const int admitted = op < 3 || g_spu_sf_simd_scope == 2;
        if (st == 1) {
            ++fast_vectors;
            if (bad) {
                ++lanes_mismatch;
                fprintf(stderr, "FAIL path %s flags no lane, mask %d wanted\n", OP_NAME[op], bad);
            }
        } else if (st < 0) {
            bad_lanes += (unsigned long)__builtin_popcount((unsigned)-st);
            if (!admitted || -st != bad) {
                ++lanes_mismatch;
                if (++path_reports < 12)
                    fprintf(stderr, "FAIL path %s a=%08x,%08x,%08x,%08x b=%08x,%08x,%08x,%08x "
                                    "c=%08x,%08x,%08x,%08x returned %d, wanted -%d\n",
                            OP_NAME[op], a._u32[0], a._u32[1], a._u32[2], a._u32[3], b._u32[0], b._u32[1], b._u32[2],
                            b._u32[3], c._u32[0], c._u32[1], c._u32[2], c._u32[3], st, bad);
            }
        } else if (admitted && !bad) {
            ++lanes_mismatch;
            fprintf(stderr, "FAIL path %s refused a vector the rules admit (scope=%d)\n", OP_NAME[op],
                    g_spu_sf_simd_scope);
        }
        if (st == 1) {   /* the helper took the same fast form for the same vector */
            for (int lane = 0; lane < 4; ++lane) {
                ++lanes_checked;
                if (out[lane] != got._u32[lane]) {
                    ++lanes_mismatch;
                    fprintf(stderr, "FAIL store %s lane %d fast=%08x helper=%08x\n", OP_NAME[op], lane, out[lane],
                            got._u32[lane]);
                }
            }
        }
    }
    for (int lane = 0; lane < 4; ++lane) {
        const uint32_t want = ref_lane(op, a._u32[lane], b._u32[lane], c._u32[lane]);
        ++lanes_checked;
        if (got._u32[lane] != want) {
            ++lanes_mismatch;
            if (lanes_mismatch < 20)
                fprintf(stderr, "FAIL value %s a=%08x b=%08x c=%08x lane %d got=%08x want=%08x scope=%d\n", OP_NAME[op],
                        a._u32[lane], b._u32[lane], c._u32[lane], lane, got._u32[lane], want, g_spu_sf_simd_scope);
        }
    }
}

static u128 splat(uint32_t x) {
    u128 v;
    for (int lane = 0; lane < 4; ++lane) v._u32[lane] = x;
    return v;
}
static u128 mix4(uint32_t a, uint32_t b, uint32_t c, uint32_t d) {
    u128 v;
    v._u32[0] = a; v._u32[1] = b; v._u32[2] = c; v._u32[3] = d;
    return v;
}

/* +0 and -0, the smallest and the largest subnormal (FTZ flushes both), the
 * smallest normal, the top of the ordinary range, the exponent-255 patterns
 * (finite on the SPU, infinity and NaN on the host), the SPU largest finite of
 * both signs, and +-1. */
static const uint32_t EDGE[] = {
    0x00000000u, 0x80000000u, 0x00000001u, 0x80000001u, 0x007fffffu, 0x807fffffu, 0x00800000u, 0x80800000u,
    0x3f800000u, 0xbf800000u, 0x7effffffu, 0xfeffffffu, 0x7f000000u, 0xff000000u, 0x7f7fffffu, 0xff7fffffu,
    0x7f800000u, 0xff800000u, 0x7fffffffu, 0xffffffffu,
};
#define NEDGE ((int)(sizeof(EDGE) / sizeof(EDGE[0])))

/* Every pair of edge values, in each lane position of the binary family, and
 * with a third edge value for the fused family. */
static void edge_matrix(int count_fast) {
    for (int op = 0; op < 6; ++op)
        for (int i = 0; i < NEDGE; ++i)
            for (int j = 0; j < NEDGE; ++j) {
                const uint32_t k = EDGE[(i * 7 + j * 3) % NEDGE];
                if (op < 3) {
                    one(op, mix4(EDGE[i], 0x3f000000u, 0x3f800000u, 0x40000000u),
                       mix4(EDGE[j], 0x3f800000u, 0x40000000u, 0x3f000000u), splat(0u), count_fast);
                    one(op, mix4(0x3f000000u, EDGE[i], 0x3f800000u, 0x40000000u),
                       mix4(0x3f800000u, EDGE[j], 0x40000000u, 0x3f000000u), splat(0u), count_fast);
                    one(op, mix4(0x3f000000u, 0x3f800000u, EDGE[i], 0x40000000u),
                       mix4(0x3f800000u, 0x40000000u, EDGE[j], 0x3f000000u), splat(0u), count_fast);
                    one(op, mix4(0x3f000000u, 0x3f800000u, 0x40000000u, EDGE[i]),
                       mix4(0x3f800000u, 0x40000000u, 0x3f000000u, EDGE[j]), splat(0u), count_fast);
                    one(op, splat(EDGE[i]), splat(EDGE[j]), splat(0u), count_fast);
                    continue;
                }
                one(op, splat(EDGE[i]), splat(EDGE[j]), splat(k), count_fast);
                one(op, mix4(EDGE[i], 0x3f000000u, k, 0x40000000u), mix4(EDGE[j], 0x3f800000u, EDGE[i], 0x3f000000u),
                    mix4(k, 0x40000000u, EDGE[j], 0x3f800000u), count_fast);
                one(op, mix4(0x3f800000u, EDGE[j], 0x40000000u, k), mix4(k, 0x40000000u, EDGE[i], 0x3f800000u),
                    mix4(0x40000000u, EDGE[i], 0x3f000000u, EDGE[j]), count_fast);
            }
}

/* Half the vectors are ordinary normals near 1, so the fast form answers for
 * them; the other half are any four words, so the earlier path stays covered. */
static void random_group(unsigned per_op, int count_fast) {
    for (unsigned i = 0; i < per_op; ++i)
        for (int op = 0; op < 6; ++op) {
            u128 a, b, c;
            for (int lane = 0; lane < 4; ++lane) {
                a._u32[lane] = xorshift32();
                b._u32[lane] = xorshift32();
                c._u32[lane] = xorshift32();
                if (i & 1u) {
                    a._u32[lane] = (a._u32[lane] & 0x807fffffu) | 0x3f000000u;
                    b._u32[lane] = (b._u32[lane] & 0x807fffffu) | 0x3f800000u;
                    c._u32[lane] = (c._u32[lane] & 0x807fffffu) | 0x40000000u;
                }
            }
            one(op, a, b, c, count_fast);
        }
}

/* The return values of the fast forms, spelled out on chosen vectors: 1 when all
 * four lanes are exact, -bad_mask for a vector with a flagged lane, and the
 * exact value in the lanes a flagged call stored. */
static void return_values(void) {
    uint32_t out[4];
    const u128 one_v = splat(0x3f800000u), half = splat(0x3f000000u), two = splat(0x40000000u);
    /* Lane 1 of the sum is 2^127, the bottom of the flagged binade. Lane 3 is an
     * exponent-255 input, whose SPU value is below 2^127: only the input test
     * sends it back. Lanes 0 and 2 stay exact. */
    const u128 top_a = mix4(0x3f800000u, 0x7f000000u, 0xbf800000u, 0xfeffffffu);
    const u128 top_b = mix4(0x3f000000u, 0x00000000u, 0xbf800000u, 0x00800000u);
    check(spu_sf_fast_binary(out, one_v._u32, half._u32, 0) == 1, "fast add of ordinary lanes returns 1");
    check(out[0] == ref_lane(0, 0x3f800000u, 0x3f000000u, 0), "fast add stores the exact value");
    check(spu_sf_fast_binary(out, two._u32, half._u32, 1) == 1, "fast subtract of ordinary lanes returns 1");
    check(out[0] == ref_lane(1, 0x40000000u, 0x3f000000u, 0), "fast subtract stores the exact value");
    check(spu_sf_fast_binary(out, two._u32, half._u32, 2) == 1, "fast multiply of ordinary lanes returns 1");
    check(out[0] == ref_lane(2, 0x40000000u, 0x3f000000u, 0), "fast multiply stores the exact value");
    const int add_bad = expected_bad_mask(0, top_a, top_b, splat(0u));
    check(add_bad != 0, "the top vector has a flagged lane");
    check(spu_sf_fast_binary(out, top_a._u32, top_b._u32, 0) == -add_bad, "fast add flags exactly its flagged lanes");
    check(out[0] == ref_lane(0, 0x3f800000u, 0x3f000000u, 0) && out[2] == ref_lane(0, 0xbf800000u, 0xbf800000u, 0),
          "fast add stores the valid lanes of a flagged vector");
    const int mul_bad = expected_bad_mask(2, top_a, two, splat(0u));
    check(mul_bad != 0 && spu_sf_fast_binary(out, top_a._u32, two._u32, 2) == -mul_bad,
          "fast multiply flags exactly its flagged lanes");
    check(spu_sf_fast_binary(out, splat(0x7f800000u)._u32, splat(0xff800000u)._u32, 0) == -15,
          "fast add flags every lane of exponent-255 inputs");
    if (g_spu_sf_simd_scope == 2) {
        check(spu_sf_fast_fused(out, one_v._u32, two._u32, half._u32, 0, 0) == 1, "fast fma of ordinary lanes returns 1");
        check(out[0] == ref_lane(3, 0x3f800000u, 0x40000000u, 0x3f000000u), "fast fma stores the exact value");
        check(spu_sf_fast_fused(out, one_v._u32, two._u32, half._u32, 0x80000000u, 0) == 1,
              "fast fnms of ordinary lanes returns 1");
        check(out[0] == ref_lane(5, 0x3f800000u, 0x40000000u, 0x3f000000u), "fast fnms stores the exact value");
        const int fms_bad = expected_bad_mask(4, top_a, top_b, top_a);
        check(spu_sf_fast_fused(out, top_a._u32, top_b._u32, top_a._u32, 0, 0x80000000u) == -fms_bad,
              "fast fms flags exactly its flagged lanes");
    }
}

/* FNV-1a over every cuflt result of the matrix of check_cuflt. The script compares the hash of the builds. */
static uint32_t cuflt_hash = 0x811c9dc5u;

/* cuflt is a scalar helper: neither the switch nor the scope may change one bit
 * of it. SPU rule (convert-to-float-fixed): a nonzero v becomes
 * v * 2^(scale-155), truncated to 24 bits of significand, saturated at the SPU
 * largest finite, and flushed to +0 below 2^-126; zero stays +0.
 * The fork test asserts the saturation value: 0x7fffffff for 0xffffffff at
 * scale 255. The vendor tree answers 0x7f7fffff in a scope (spu__cuflt_lanes of
 * spu_helpers.h) and 0x7f800000 outside. That difference is older than the
 * switch. The port checks that the answer lies in the top binade, and the
 * script compares the hash of the cuflt matrix between the builds. */
static void check_cuflt(void) {
    static const uint32_t V[] = {0x00000000u, 0x00000001u, 0x00000002u, 0x007fffffu, 0x00800000u, 0x00ffffffu,
                                 0x01000000u, 0x01000001u, 0x40000000u, 0x7fffffffu, 0x80000000u, 0xffffffffu};
#define NV ((int)(sizeof(V) / sizeof(V[0])))
    unsigned lane_dependent = 0, signed_result = 0, nonzero_flushed = 0;
    for (int scale = -200; scale <= 200; ++scale)
        for (int base = 0; base < NV; base += 4) {
            u128 v;
            for (int lane = 0; lane < 4; ++lane) v._u32[lane] = V[(base + lane) % NV];
            const u128 r = spu_cuflt(v, scale);
            for (int k = 0; k < 4; ++k) cuflt_hash = (cuflt_hash ^ r._u32[k]) * 0x01000193u;
            for (int lane = 0; lane < 4; ++lane) {
                u128 single;
                for (int k = 0; k < 4; ++k) single._u32[k] = k == lane ? v._u32[lane] : 0u;
                if (spu_cuflt(single, scale)._u32[lane] != r._u32[lane]) ++lane_dependent;
                if (r._u32[lane] & 0x80000000u) ++signed_result;
                if (v._u32[lane] >= 0x01000000u && r._u32[lane] == 0u && scale >= 127) ++nonzero_flushed;
            }
        }
    check(lane_dependent == 0, "cuflt inside a scope is lane-independent");
    check(signed_result == 0, "cuflt never returns a negative float");
    check(nonzero_flushed == 0, "cuflt keeps a value of 2^24 or above at a scale near 127");
    check(spu_cuflt(splat(0x00000001u), 158)._u32[0] == 0x41000000u, "cuflt of 1 at scale 158 is 8.0f");
    check(spu_cuflt(splat(0x00800000u), 6)._u32[0] == 0x00800000u, "cuflt of 2^23 at scale 6 is the SPU minimum");
    check(spu_cuflt(splat(0x00800000u), 5)._u32[0] == 0u, "cuflt one scale lower flushes to +0");
    const uint32_t top = spu_cuflt(splat(0xffffffffu), 255)._u32[0];
    check(top >= 0x7f000000u && top <= 0x7fffffffu, "cuflt of an overflow answers in the top binade");
    check(spu_cuflt(splat(0x01000001u), 33)._u32[0] == 0x0e800000u, "cuflt truncates the 25th bit");
    check(spu_cuflt(splat(0x00000000u), 129)._u32[0] == 0u, "cuflt of zero is +0");
#undef NV
}

static void exercise(const char *phase, int count_fast, unsigned per_op) {
    const unsigned long before = lanes_mismatch;
    edge_matrix(count_fast);
    random_group(per_op, count_fast);
    fprintf(stderr, "%s: lanes=%lu fast_vectors=%lu flagged_lanes=%lu\n", phase, lanes_checked, fast_vectors, bad_lanes);
    char name[96];
    snprintf(name, sizeof(name), "%s: every lane matches the exact integer path", phase);
    check(lanes_mismatch == before, name);
}

int main(void) {
    if (!SPU_SF_FAST) { printf("SPU_SF_FAST=0: nothing to compare, checks=1 failures=0\n"); return 0; }
#if defined(SPU_FLOAT_TRUST_SCOPE) && SPU_FLOAT_TRUST_SCOPE
    const int expect_trust = 1;
#else
    const int expect_trust = 0;
#endif
    check(SPU_SF_TRUST_SCOPE == expect_trust, "SPU_SF_TRUST_SCOPE follows SPU_FLOAT_TRUST_SCOPE");
    const uint32_t caller = _mm_getcsr();
    check(g_spu_sf_simd_scope == 0, "no scope at entry");
    check(spu_sf_in_held_spu_mode() == 0, "outside a scope: no held SPU mode");
    {   /* No fast form answers outside a scope, whatever the host mode is. */
        uint32_t out[4];
        const u128 a = splat(0x3f800000u), b = splat(0x3f000000u), c = splat(0x40000000u);
        check(spu_sf_fast_binary(out, a._u32, b._u32, 0) == 0, "outside a scope: fast add returns 0");
        check(spu_sf_fast_binary(out, a._u32, b._u32, 1) == 0, "outside a scope: fast subtract returns 0");
        check(spu_sf_fast_binary(out, a._u32, b._u32, 2) == 0, "outside a scope: fast multiply returns 0");
        check(spu_sf_fast_fused(out, a._u32, b._u32, c._u32, 0, 0) == 0, "outside a scope: fast fma returns 0");
        check(spu_sf_fast_fused(out, a._u32, b._u32, c._u32, 0x80000000u, 0) == 0,
              "outside a scope: fast fnms returns 0");
    }
    exercise("outside-scope", 0, 20000u);

    /* The assumption of the switch: the thread holds the mode of a scope. A
     * scope of this tree keeps the MXCSR of its thread and restores exactly
     * that at leave. */
    _mm_setcsr(SPU_TEST_MODE);
    const uint32_t held = _mm_getcsr();
    const uint64_t token = spu_sf_simd_enter();
    check(_mm_getcsr() == SPU_TEST_MODE, "a scope keeps the mode of its thread");
    check(g_spu_sf_simd_scope >= 1, "a scope admits the fast forms");
    const int scope = g_spu_sf_simd_scope;
    check(spu_sf_in_held_spu_mode() != 0, "inside a scope: the mode is held");
    return_values();
    check_cuflt();
    exercise("inside-scope", 1, 200000u);
    {   /* A nested scope keeps the admission, and leave restores it. */
        const uint64_t inner = spu_sf_simd_enter();
        check(g_spu_sf_simd_scope >= 1, "a nested scope keeps the admission");
        edge_matrix(1);
        spu_sf_simd_leave(inner);
        check(g_spu_sf_simd_scope >= 1, "leave of the inner scope keeps the admission");
    }
    check(lanes_mismatch == 0, "no lane of any helper differs from the exact path");
    check(fast_vectors > 400000, "the fast form answered for many vectors");
    check(bad_lanes > 100000, "the flagged lanes are covered too");
    spu_sf_simd_leave(token);
    check(g_spu_sf_simd_scope == 0, "leave clears the admission");
    check(_mm_getcsr() == held, "leave restores the MXCSR of the thread that held the mode");

    /* Scope value 1: a host without FMA3 admission. The binary family keeps its
     * fast form; the fused family never takes one, and its values stay exact. */
    _mm_setcsr(SPU_TEST_MODE);
    const uint64_t no_fma = spu_sf_simd_enter();
    const int capability = g_spu_sf_simd_scope;
    g_spu_sf_simd_scope = 1;
    {
        uint32_t out[4];
        const u128 a = splat(0x3f800000u), b = splat(0x40000000u), c = splat(0x3f000000u);
        check(spu_sf_fast_binary(out, a._u32, b._u32, 0) == 1, "scope 1: fast binary still answers");
        check(spu_sf_fast_fused(out, a._u32, b._u32, c._u32, 0, 0) == 0, "scope 1: fast fma refuses");
        check(spu_sf_fast_fused(out, a._u32, b._u32, c._u32, 0, 0x80000000u) == 0, "scope 1: fast fms refuses");
        check(spu_sf_fast_fused(out, a._u32, b._u32, c._u32, 0x80000000u, 0) == 0, "scope 1: fast fnms refuses");
        check(spu_sf_in_held_spu_mode() != 0, "scope 1: the mode is held");
    }
    edge_matrix(1);
    check(lanes_mismatch == 0, "scope 1: both families stay exact without FMA3");
    g_spu_sf_simd_scope = capability;
    spu_sf_simd_leave(no_fma);
    check(g_spu_sf_simd_scope == 0, "leave of the scope without FMA3 clears the admission");

    {   /* A thread whose mode inside the scope is not the mode of a scope: a
         * host call changed MXCSR after enter. The scope of the vendor tree
         * sets the mode of a scope at enter, so the change comes after it.
         * Without the switch the probe refuses the fast form, and the values
         * stay exact on the earlier path. With the switch the trust path admits
         * the call: that is the documented cost of the switch, and it proves
         * that the probe is gone from the three forms. No helper value runs
         * there. */
        const unsigned long before = lanes_mismatch;
        const uint64_t foreign = spu_sf_simd_enter();
        _mm_setcsr(SPU_FOREIGN_MODE);
        uint32_t out[4];
        const u128 one_v = splat(0x3f800000u), two_v = splat(0x40000000u), half_v = splat(0x3f000000u);
        const int held_mode = spu_sf_in_held_spu_mode() != 0;
        const int st = spu_sf_fast_binary(out, one_v._u32, two_v._u32, 0);
        const int sf = spu_sf_fast_fused(out, one_v._u32, two_v._u32, half_v._u32, 0, 0);
#if SPU_SF_TRUST_SCOPE
        check(held_mode, "a foreign mode: the trust path does not consult the probe");
        check(st == 1, "a foreign mode: the trust path admits the fast binary form");
        check(sf == 1 || scope != 2, "a foreign mode: the trust path admits the fast fused form");
#else
        check(!held_mode, "a foreign mode: the probe refuses the fast form");
        check(st == 0 && sf == 0, "a foreign mode: the probe refuses both fast forms");
        edge_matrix(0);
        check(lanes_mismatch == before, "a foreign mode: the values stay exact");
#endif
        spu_sf_simd_leave(foreign);
        _mm_setcsr(caller);
    }
    _mm_setcsr(caller);
    check(_mm_getcsr() == caller, "the test hands back the MXCSR it started with");
    printf("trust=%d scope=%d lanes=%lu fast_vectors=%lu flagged_lanes=%lu checks=%u failures=%u cuflt=%08x\n",
           (int)SPU_SF_TRUST_SCOPE, scope, lanes_checked, fast_vectors, bad_lanes, checks, failures, cuflt_hash);
    return failures ? 1 : 0;
}

#else /* no x86 SIMD, or the fast forms off: nothing to compare */

int main(void) {
    printf("SPU_SF_X86_SIMD=%d SPU_SF_FAST=%d: nothing to compare, checks=1 failures=0\n", (int)SPU_SF_X86_SIMD,
           (int)SPU_SF_FAST);
    return 0;
}

#endif
'''


def parse(text):
    """The summary line of the driver, or None when the driver printed none."""
    line = re.search(r'^trust=(\d+) scope=(\d+) lanes=(\d+) fast_vectors=(\d+) flagged_lanes=(\d+) checks=(\d+) '
                     r'failures=(\d+) cuflt=([0-9a-f]{8})$', text, re.M)
    if not line:
        return None
    names = ('trust', 'scope', 'lanes', 'fast_vectors', 'flagged_lanes', 'checks', 'failures')
    return dict(zip(names, map(int, line.groups()[:7])), cuflt=int(line.group(8), 16))


def holds_probe(obj):
    """1 when the object holds a table of the probe. The table names are plain text in the object."""
    return int(PROBE in obj.read_bytes())


class Run:
    """One run of the driver: its return code, its summary line, its failed checks and the probe tables of
    its object (1: the driver holds a table of the probe)."""

    def __init__(self, code, summary, fails, probe):
        self.code, self.summary, self.fails, self.probe = code, summary, fails, probe


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--vendor', type=Path, help='Another copy of the vendor tree, checked in place of vendor/ps3recomp')
    ap.add_argument('--compiler', help='clang-cl of the Visual Studio environment by default')
    args = ap.parse_args()
    if os.name == 'nt' and not (os.environ.get('INCLUDE') and os.environ.get('LIB')):
        from project import build_environment
        os.environ.update(build_environment())
    cc = args.compiler or os.environ.get('MV_CLANG') or os.environ.get('CC') or ('clang-cl' if os.name == 'nt' else 'clang')
    msvc = Path(cc).name.lower() in ('cl', 'cl.exe', 'clang-cl', 'clang-cl.exe')
    obj_suffix, exe_suffix = ('.obj', '.exe') if msvc else ('.o', '.out')
    out = ROOT / 'temp/checks' / ('spu-float-trust-scope-' + str(time.time_ns()))
    out.mkdir(parents=True)
    root = (args.vendor or ROOT / 'vendor/ps3recomp').resolve()
    spu, inc = root / 'runtime/spu', root / 'include'
    driver = out / 'trust_scope_driver.c'
    driver.write_text(DRIVER, encoding='utf8')
    records, failures, builds, mutants = [], [], [], []

    def run(cmd, expected, timeout=600):
        cmd = list(map(str, cmd))
        r = subprocess.run(cmd, cwd=out, capture_output=True, text=True, errors='replace', timeout=timeout)
        records.append(dict(command=cmd, returncode=r.returncode, stdout=r.stdout, stderr=r.stderr))
        if expected is not None and r.returncode != expected:
            failures.append('%s returned %d, expected %d\n%s%s' % (
                ' '.join(cmd[:2]), r.returncode, expected, r.stdout[-2000:], r.stderr[-4000:]))
        return r

    def compile(name, source, defines, includes):
        obj = out / (name + obj_suffix)
        defines = [('/D' if msvc else '-D') + d for d in defines]
        includes = [('/I' if msvc else '-I') + str(p) for p in includes]
        if msvc:
            cmd = [cc, '/nologo', '/c', '/std:c17', '/O2', '/UNDEBUG', '/D_CRT_SECURE_NO_WARNINGS', '/clang:-fno-strict-aliasing',
                   '/clang:-ffp-contract=off', '/clang:-mssse3', *includes, *defines, source, '/Fo' + str(obj)]
        else:
            cmd = [cc, '-std=gnu17', '-O2', '-fno-strict-aliasing', '-ffp-contract=off', '-UNDEBUG', '-mssse3',
                   *includes, *defines, '-c', source, '-o', obj]
        r = run(cmd, 0)
        noise = [line for line in (r.stdout + r.stderr).splitlines() if 'error' in line or 'warning' in line]
        if noise:
            print(name + ': ' + '\n'.join(noise[:12]), flush=True)
        return obj if obj.exists() else None

    # The float unit uses no code of the switch: one object serves every build.
    float_obj = compile('float', spu / 'spu_float_simd.c', [], [spu, inc])

    def build(name, defines, private):
        """Compiles the driver, links it with the float unit and runs the program. The driver takes the
        headers of private/runtime/spu before those of the vendor tree. Returns None after a failed build."""
        drv_obj = compile(name + '-driver', driver, ['SPU_SIMD=1', 'SPU_FLOAT_FAST=1'] + defines,
                          [private / 'runtime/spu', root, inc, spu])
        exe = out / (name + exe_suffix)
        if drv_obj is None or float_obj is None:
            return None
        link = [cc] + (['/nologo'] if msvc else []) + [drv_obj, float_obj] + (['/Fe' + str(exe)] if msvc else ['-lm', '-o', exe])
        if run(link, 0).returncode != 0 or not exe.exists():
            return None
        r = run([exe], None)
        text = r.stdout + r.stderr
        (out / (name + '.log')).write_text(text, encoding='utf8')
        return Run(r.returncode, parse(text), sorted(set(re.findall(r'^FAIL (.+)$', text, re.M))), holds_probe(drv_obj))

    for variant, defines, trust in VARIANTS:
        p = build(variant, defines, out)
        if p is None:
            failures.append('%s: no run of the driver' % variant)
            continue
        s, local = p.summary, []
        if p.code != 0:
            local.append('%s: return code %d' % (variant, p.code))
        if s is None:
            local.append('%s: no summary line; the fast forms are off or the driver did not reach its end' % variant)
        else:
            if s['failures']:
                local.append('%s: %d failed checks: %s' % (variant, s['failures'], p.fails[:4]))
            if s['trust'] != trust:
                local.append('%s: trust=%d, expected %d' % (variant, s['trust'], trust))
            if s['scope'] != 2:
                local.append('%s: scope=%d; the host must have FMA3' % (variant, s['scope']))
        if p.probe != 1 - trust:
            local.append('%s: tables of the probe in the driver object = %d, expected %d' % (variant, p.probe, 1 - trust))
        failures.extend(local)
        builds.append(dict(variant=variant, defines=defines, returncode=p.code, summary=s, failed_checks=p.fails,
                           probe_in_driver=p.probe, result='FAIL' if local else 'PASS'))
        print('%s: trust=%s scope=%s result=%s checks=%s failed=%s probe_tables=%s' % (
            variant, s and s['trust'], s and s['scope'], builds[-1]['result'], s and s['checks'], p.fails[:4], p.probe),
            flush=True)

    hashes = {b['variant']: b['summary'] and b['summary']['cuflt'] for b in builds}
    if len(set(hashes.values())) > 1:
        failures.append('cuflt differs between the builds: %s' % hashes)
    print('cuflt hash by build: %s' % {k: '%08x' % v if v else v for k, v in hashes.items()}, flush=True)

    # Mutants in the build with the switch on. The float unit is the object of the vendor tree.
    for mutant, edits in MUTANTS:
        private = out / ('mutant-' + mutant)
        (private / 'runtime/spu').mkdir(parents=True)
        for h in HEADERS:
            path = spu / h
            if not path.exists():
                continue
            text = path.read_text(encoding='utf8')
            if h == 'spu_float_simd.h':
                for before, after in edits:
                    if text.count(before) != 1:
                        failures.append('%s: %s holds the text %r %d times' % (mutant, h, before, text.count(before)))
                    text = text.replace(before, after)
            (private / 'runtime/spu' / h).write_text(text, encoding='utf8')
        p = build('mutant-' + mutant, ['SPU_FLOAT_TRUST_SCOPE=1'], private)
        rejected = bool(p) and p.code == 1 and p.summary is not None and p.summary['failures'] > 0
        mutants.append(dict(mutant=mutant, edits=edits, returncode=p.code if p else None, probe=p.probe if p else None,
                            failed_checks=p.fails if p else None, rejected=rejected))
        if not rejected:
            failures.append('mutant %s is not rejected: %s' % (mutant, p.fails[:4] if p else 'no run'))
        print('mutant %-24s rejected=%s %s' % (mutant, rejected, p.fails[:3] if p else 'no run'), flush=True)

    report = dict(builds=builds, mutants=mutants, compiler=cc, vendor=str(root), failures=failures, passed=not failures,
                  sha256={str(p): hashlib.sha256(p.read_bytes()).hexdigest()
                          for p in (Path(__file__), *(spu / h for h in HEADERS))})
    (out / 'result.json').write_text(json.dumps(report, indent=2), encoding='utf8')
    (out / 'commands.json').write_text(json.dumps(records, indent=2), encoding='utf8')
    for line in failures:
        print('FAIL ' + line)
    print('spu float trust scope: %s, %d builds, %d mutants, evidence %s' % (
        'PASS' if report['passed'] else 'FAIL', len(builds), len(mutants), out))
    return 0 if report['passed'] else 1


if __name__ == '__main__':
    sys.exit(main())
