#!/usr/bin/env python3
"""PPU float results that match the console, against exact rational oracles.

The vendored lifter's source preamble now rounds these the way the PPU does:

- vmaddfp and vnmsubfp: fused, one rounding of the exact a*c+b (AltiVec PEM
  Rev. 3, Table 4-8 and 4.2.2.1). vnmsubfp is -(a*c-b): an exact zero is -0.
- fmadds, fmsubs, fnmadds, fnmsubs: the exact result rounded once to single.
  The double fma followed by a conversion to single rounded twice
  (sp00nznet#823, confirmed on a real PS3: 1.5 x 20000.6f + FLT_MIN is
  46EA61CD, not 46EA61CC).
- fsqrts: rounded once to single.
- fsqrt, fsqrts, frsqrte of a negative number: the default QNaN 7FF8...,
  not x86's FFF8... (sp00nznet#823).
- stfs: a bit copy of the double (Book I 4.6.3), not a rounding: 3F80123456789ABC
  stores 3C0091A2, not 3C0091A3 (sp00nznet#823); a signed zero below the
  denormal range.

This check compiles the lifter's own preamble with a small driver and compares
each helper with an exact Fraction oracle in Python over constructed cases
(results exactly halfway between two singles in the double, true ties,
cancellation, subnormal and overflow edges, negative zero) and random ones. It
also compiles the per-lane fallback (PPU_VX_SCALAR, fmaf), and builds with and
without FMA3. It checks that the lifter emits each instruction through its
helper, and that compiled mutants (the old double rounding, a wrong midpoint
test, a lost remainder sign, the old negative NaN, a rounding stfs, a wrong
denormal shift, an unfused vmaddfp, a vnmsubfp without -0) fail.

Not covered: the table estimates of fres/frsqrte and of the VMX estimate
instructions (frsqrte stays 1/sqrt), VSCR[NJ], FPSCR status bits and
non-nearest rounding modes.

No SDK, no ELF, no game bytes. Run: python scripts/check_ppu_fp_console.py
"""

import argparse
import math
import os
import random
import shutil
import struct
import subprocess
import sys
import time
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SDK = ROOT / 'vendor/ps3recomp'
sys.path.insert(0, str(SDK / 'tools'))

import ppu_disasm                                   # noqa: E402
import ppu_lifter                                   # noqa: E402

# --------------------------------------------------------------------- bits

def d2u(x):
    return struct.unpack('<Q', struct.pack('<d', x))[0]


def u2d(u):
    return struct.unpack('<d', struct.pack('<Q', u))[0]


def f2u(x):
    return struct.unpack('<I', struct.pack('<f', x))[0]


def u2f(u):
    return struct.unpack('<f', struct.pack('<I', u))[0]


# ------------------------------------------------------------------- oracles

def round_single(v, negative_zero=False):
    """The binary32 value nearest to the exact v (ties to even), as a float."""
    if v == 0:
        return -0.0 if negative_zero else 0.0
    sign = -1 if v < 0 else 1
    a = abs(v)
    e = a.numerator.bit_length() - a.denominator.bit_length()
    if Fraction(2) ** e > a:
        e -= 1
    quantum = Fraction(2) ** (max(e, -126) - 23)
    q = a / quantum
    n = math.floor(q)
    rest = q - n
    if rest > Fraction(1, 2) or (rest == Fraction(1, 2) and n % 2):
        n += 1
    r = n * quantum
    if r >= Fraction(2) ** 128:
        return sign * math.inf
    if r == 0:
        return -0.0 if sign < 0 else 0.0
    return sign * float(r)


def fma_single(a, c, b):
    """Single rounding of a*c+b for finite doubles; IEEE sign of an exact zero."""
    p = Fraction(a) * Fraction(c)
    v = p + Fraction(b)
    if v == 0:
        p_neg = (math.copysign(1, a) * math.copysign(1, c)) < 0
        neg = (p == 0 and b == 0 and p_neg and math.copysign(1, b) < 0)
        return -0.0 if neg else 0.0
    return round_single(v)


def sqrt_single(x):
    """Single rounding of sqrt(x), x a finite double >= 0."""
    if x == 0:
        return x
    v = Fraction(x)
    y = round_single(Fraction(math.sqrt(x)))
    up = lambda f: u2f(f2u(f) + 1)
    down = lambda f: u2f(f2u(f) - 1)
    while True:
        m = (Fraction(y) + Fraction(up(y))) / 2
        if v > m * m or (v == m * m and f2u(y) & 1):
            y = up(y)
            continue
        m = (Fraction(down(y)) + Fraction(y)) / 2
        if v < m * m or (v == m * m and f2u(y) & 1):
            y = down(y)
            continue
        return y


def stfs_word(x):
    """Book I 4.6.3 Store Floating-Point Single, and the console below 874."""
    u = d2u(x)
    e = (u >> 52) & 0x7FF
    if e > 896 or (u & 0x7FFFFFFFFFFFFFFF) == 0:
        return ((u >> 62) << 30) | ((u >> 29) & 0x3FFFFFFF)
    sign = (u >> 63) << 31
    if e < 874:
        return sign
    exp = e - 1023
    frac = (1 << 52) | (u & ((1 << 52) - 1))
    while exp < -126:
        frac >>= 1
        exp += 1
    return sign | ((frac >> 29) & 0x7FFFFF)


DEFAULT_QNAN = 0x7FF8000000000000

# -------------------------------------------------------------------- cases

def float_midpoint(rng):
    """A double exactly halfway between two adjacent normal singles."""
    while True:
        e = rng.randint(-120, 120)
        m = rng.getrandbits(23) | (1 << 23)
        return math.ldexp(m * 2 + 1, e - 24)


def scalar_cases(rng, count):
    rows = []          # (op, a, c, b) as doubles
    # Hardware values of sp00nznet#823 (real PS3 capture).
    flt_min = u2f(0x00800000)
    rows.append(('fmadds', 1.5, u2f(f2u(20000.6)), flt_min))
    rows.append(('stfs', u2d(0x3F80123456789ABC), 0.0, 0.0))
    for x in (-1.0, -0.5, -1e300, -math.inf):
        for op in ('fsqrt', 'fsqrts', 'frsqrte'):
            rows.append((op, x, 0.0, 0.0))
    for op in ('fsqrt', 'fsqrts', 'frsqrte'):
        rows += [(op, -0.0, 0.0, 0.0), (op, 0.0, 0.0, 0.0), (op, math.inf, 0.0, 0.0)]
    # fmadd family: products of singles that land on a single midpoint, plus a
    # tiny addend below half a double ulp (the double rounds onto the midpoint),
    # or none (a true tie).
    small = [1.5, 1.25, 1.75, 3.0, 5.0, 0.625, 0.375, 2.5, 1.125, 7.0, 0.875]
    found = 0
    while found < count:
        a = rng.choice(small) * rng.choice((1, -1)) * 2.0 ** rng.randint(-20, 20)
        c = u2f((rng.getrandbits(23) | (rng.randint(80, 170) << 23)) | (rng.getrandbits(1) << 31))
        p = Fraction(a) * Fraction(c)
        if p == 0:
            continue
        r = round_single(p)
        lo = Fraction(r)
        if lo == p:
            continue
        nxt = u2f(f2u(abs(r)) + 1) if (p > lo) == (r > 0) else u2f(f2u(abs(r)) - 1)
        mid = (lo + Fraction(math.copysign(nxt, r))) / 2
        if mid != p:
            continue
        found += 1
        ulp = math.ulp(float(p))
        for tiny in (0.0, ulp / 4, -ulp / 4, ulp / 1024, -ulp / 1024, flt_min, -flt_min, 1e-300, -1e-300):
            for op in ('fmadds', 'fmsubs', 'fnmadds', 'fnmsubs'):
                b = tiny if op in ('fmadds', 'fnmadds') else -tiny
                rows.append((op, a, c, b))
    # Midpoints reached through cancellation of a large addend.
    for _ in range(count):
        m = float_midpoint(rng)
        big = math.ldexp(1.0, rng.randint(60, 200)) * rng.choice((1, -1))
        a, c = big, 1.0
        b = m - big
        if b + big != m or Fraction(b) + Fraction(big) == Fraction(m):
            continue
        rows.append(('fmadds', a, c, b))
    # Random doubles and singles, cancellation, overflow and subnormal edges.
    for _ in range(count * 4):
        kind = rng.randrange(5)
        if kind == 0:
            a, c, b = (u2d(rng.getrandbits(64) & 0x7FEFFFFFFFFFFFFF | (rng.getrandbits(1) << 63)) for _ in range(3))
            a = math.ldexp(math.frexp(a)[0], rng.randint(-80, 80))
            c = math.ldexp(math.frexp(c)[0], rng.randint(-80, 80))
            b = math.ldexp(math.frexp(b)[0], rng.randint(-160, 160))
        elif kind == 1:
            a, c, b = (u2f(rng.getrandbits(23) | (rng.randint(60, 190) << 23) | (rng.getrandbits(1) << 31)) for _ in range(3))
        elif kind == 2:
            a = u2f(rng.getrandbits(23) | (rng.randint(100, 150) << 23))
            c = u2f(rng.getrandbits(23) | (rng.randint(100, 150) << 23))
            b = -a * c * (1 + rng.choice((0.0, 2 ** -30, -2 ** -40)))
        elif kind == 3:
            a = math.ldexp(1 + rng.random(), rng.randint(-80, -60))
            c = math.ldexp(1 + rng.random(), rng.randint(-80, -60))
            b = math.ldexp(rng.random(), -149) * rng.choice((1, -1))
        else:
            a = math.ldexp(1 + rng.random(), rng.randint(60, 64))
            c = math.ldexp(1 + rng.random(), rng.randint(60, 64))
            b = -math.ldexp(1, 127) * rng.random()
        op = rng.choice(('fmadds', 'fmsubs', 'fnmadds', 'fnmsubs'))
        rows.append((op, a, c, b))
    # fsqrts: squares of single midpoints (a true tie) and their neighbours
    # (the double square root rounds onto the midpoint).
    for _ in range(count):
        m = float_midpoint(rng)
        if not (-60 < math.frexp(m)[1] < 60):
            continue
        x = m * m
        if Fraction(x) != Fraction(m) ** 2:
            continue
        rows += [('fsqrts', x, 0.0, 0.0), ('fsqrts', math.nextafter(x, math.inf), 0.0, 0.0),
                 ('fsqrts', math.nextafter(x, 0.0), 0.0, 0.0)]
    for _ in range(count):
        x = math.ldexp(1 + rng.random(), rng.randint(-300, 300))
        rows.append(('fsqrt', x, 0.0, 0.0))
        # fsqrts: square roots in the normal single range.
        rows.append(('fsqrts', math.ldexp(1 + rng.random(), rng.randint(-250, 250)), 0.0, 0.0))
    # stfs over every exponent band.
    for e in list(range(860, 905)) + [0, 1, 500, 1100, 1150, 1151, 1152, 1500, 2046, 2047]:
        for _ in range(6):
            u = (rng.getrandbits(1) << 63) | (e << 52) | rng.getrandbits(52)
            rows.append(('stfs', u2d(u), 0.0, 0.0))
    rows += [('stfs', u2d(0x7FF4000000000001), 0.0, 0.0), ('stfs', u2d(0xFFF8123456789ABC), 0.0, 0.0),
             ('stfs', -0.0, 0.0, 0.0), ('stfs', math.inf, 0.0, 0.0)]
    return rows


def expected_scalar(op, a, c, b):
    """Expected 64-bit result (32-bit word for stfs)."""
    if op == 'stfs':
        return stfs_word(a)
    if op in ('fsqrt', 'fsqrts', 'frsqrte'):
        if a != a:
            return d2u(a) | 0x0008000000000000
        if a < 0:
            return DEFAULT_QNAN
        if op == 'fsqrt':
            return d2u(math.sqrt(a))
        if op == 'frsqrte':
            return d2u(1.0 / math.sqrt(a)) if a != 0 else d2u(math.copysign(math.inf, a))
        return d2u(sqrt_single(a)) if a != math.inf else d2u(math.inf)
    nb = -b if op in ('fmsubs', 'fnmsubs') else b
    r = fma_single(a, c, nb)
    if op in ('fnmadds', 'fnmsubs'):
        r = -r
    return d2u(r)


def vector_cases(rng, count):
    rows = []          # (op, a, b, c) as single bits; vD = a*c+b or -(a*c-b)
    for _ in range(count):
        kind = rng.randrange(4)
        a = rng.getrandbits(23) | (rng.randint(100, 150) << 23) | (rng.getrandbits(1) << 31)
        c = rng.getrandbits(23) | (rng.randint(100, 150) << 23) | (rng.getrandbits(1) << 31)
        p = Fraction(u2f(a)) * Fraction(u2f(c))
        if kind == 0:      # cancellation: b near -(a*c)
            b = f2u(-u2f(f2u(float(p)) if abs(p) < Fraction(2) ** 127 else 0)) ^ rng.getrandbits(3)
        elif kind == 1:    # exact cancellation where possible
            b = f2u(float(-p)) if Fraction(float(-p)) == -p else rng.getrandbits(32)
        elif kind == 2:
            b = rng.getrandbits(23) | (rng.randint(100, 150) << 23) | (rng.getrandbits(1) << 31)
        else:
            b = rng.getrandbits(32) & 0x7F7FFFFF
        for op in ('vmaddfp', 'vnmsubfp'):
            rows.append((op, a, b, c))
    # Exact zeros: a power of two times c is exact, so b = +-a*c cancels it
    # (vmaddfp a*c + (-a*c) is +0, vnmsubfp -(a*c - a*c) is -0).
    for _ in range(count // 4):
        a = f2u(math.ldexp(rng.choice((1.0, -1.0)), rng.randint(-20, 20)))
        c = rng.getrandbits(23) | (rng.randint(100, 150) << 23) | (rng.getrandbits(1) << 31)
        p = f2u(u2f(a) * u2f(c))
        rows += [('vmaddfp', a, p ^ 0x80000000, c), ('vnmsubfp', a, p, c)]
    return rows


def expected_vector(op, a, b, c):
    fa, fb, fc = u2f(a), u2f(b), u2f(c)
    if any(x != x or math.isinf(x) for x in (fa, fb, fc)):
        return None
    if op == 'vmaddfp':
        return f2u(fma_single(fa, fc, fb))
    v = fma_single(fa, fc, -fb)
    return f2u(-v)


# ------------------------------------------------------------------- driver

DRIVER = r"""
#include <stdio.h>
#include <stdlib.h>
#include <inttypes.h>
struct srow { int op; uint64_t a, c, b; };
struct vrow { int op; uint32_t a, b, c; };
static const struct srow S[] = { SROWS };
static const struct vrow V[] = { VROWS };
static double D(uint64_t u) { double d; memcpy(&d, &u, 8); return d; }
static uint64_t U(double d) { uint64_t u; memcpy(&u, &d, 8); return u; }
int main(void) {
    for (size_t i = 0; i < sizeof S / sizeof S[0]; i++) {
        double a = D(S[i].a), c = D(S[i].c), b = D(S[i].b);
        uint64_t r = 0;
        switch (S[i].op) {
        case 0: r = U(ppu_fmadds_core(a, c, b, 0, 0)); break;
        case 1: r = U(ppu_fmadds_core(a, c, b, 1, 0)); break;
        case 2: r = U(ppu_fmadds_core(a, c, b, 0, 1)); break;
        case 3: r = U(ppu_fmadds_core(a, c, b, 1, 1)); break;
        case 4: r = U(ppu_fsqrt(a)); break;
        case 5: r = U(ppu_fsqrts(a)); break;
        case 6: r = U(ppu_frsqrte(a)); break;
        case 7: r = ppu_stfs_bits(a); break;
        }
        printf("S %zu %016" PRIX64 "\n", i, r);
    }
    for (size_t i = 0; i < sizeof V / sizeof V[0]; i++) {
        ppu_vr va, vb, vc, vd;
        uint32_t la[4], lb[4], lc[4], ld[4];
        for (int k = 0; k < 4; k++) { la[k] = V[i].a; lb[k] = V[i].b; lc[k] = V[i].c; }
        ppu_vstu4(&va, la); ppu_vstu4(&vb, lb); ppu_vstu4(&vc, lc);
        if (V[i].op == 0) ppu_vx_madd(&vd, &va, &vb, &vc); else ppu_vx_nmsub(&vd, &va, &vb, &vc);
        ppu_vldu4(&vd, ld);
        printf("V %zu %08" PRIX32 " %08" PRIX32 "\n", i, ld[0], ld[3]);
    }
    return 0;
}
"""

SOPS = ['fmadds', 'fmsubs', 'fnmadds', 'fnmsubs', 'fsqrt', 'fsqrts', 'frsqrte', 'stfs']
VOPS = ['vmaddfp', 'vnmsubfp']


def translation_unit(preamble, srows, vrows):
    s = ', '.join(f'{{{SOPS.index(op)}, 0x{d2u(a):016X}ull, 0x{d2u(c):016X}ull, 0x{d2u(b):016X}ull}}'
                  for op, a, c, b in srows)
    v = ', '.join(f'{{{VOPS.index(op)}, 0x{a:08X}u, 0x{b:08X}u, 0x{c:08X}u}}' for op, a, b, c in vrows)
    body = preamble.replace('#include "ppu_recomp.h"', '#include "ppu_recomp.h"\n#include <stdlib.h>')
    return body + '\n' + DRIVER.replace('SROWS', s).replace('VROWS', v)


def A(op, d, a, b, c, xo):
    return (op << 26) | (d << 21) | (a << 16) | (b << 11) | (c << 6) | (xo << 1)


EMISSION = {
    'fmadds': (A(59, 1, 2, 3, 4, 29), 'ppu_fmadds_core(ctx->fpr[2], ctx->fpr[4], ctx->fpr[3], 0, 0)'),
    'fmsubs': (A(59, 1, 2, 3, 4, 28), 'ppu_fmadds_core(ctx->fpr[2], ctx->fpr[4], ctx->fpr[3], 1, 0)'),
    'fnmadds': (A(59, 1, 2, 3, 4, 31), 'ppu_fmadds_core(ctx->fpr[2], ctx->fpr[4], ctx->fpr[3], 0, 1)'),
    'fnmsubs': (A(59, 1, 2, 3, 4, 30), 'ppu_fmadds_core(ctx->fpr[2], ctx->fpr[4], ctx->fpr[3], 1, 1)'),
    'fmadd': (A(63, 1, 2, 3, 4, 29), 'ppu_fmadd_core(ctx->fpr[2], ctx->fpr[4], ctx->fpr[3], 0, 0)'),
    'fsqrts': (A(59, 1, 0, 3, 0, 22), 'ppu_fsqrts(ctx->fpr[3])'),
    'fsqrt': (A(63, 1, 0, 3, 0, 22), 'ppu_fsqrt(ctx->fpr[3])'),
    'frsqrte': (A(63, 1, 0, 3, 0, 26), 'ppu_frsqrte(ctx->fpr[3])'),
    'stfs': ((52 << 26) | (1 << 21) | (3 << 16) | 8, 'ppu_stfs_bits(ctx->fpr[1])'),
    'stfsu': ((53 << 26) | (1 << 21) | (3 << 16) | 8, 'ppu_stfs_bits(ctx->fpr[1])'),
    'stfsx': ((31 << 26) | (1 << 21) | (3 << 16) | (4 << 11) | (663 << 1), 'ppu_stfs_bits(ctx->fpr[1])'),
    'stfsux': ((31 << 26) | (1 << 21) | (3 << 16) | (4 << 11) | (695 << 1), 'ppu_stfs_bits(ctx->fpr[1])'),
}

MUTANTS = [
    ('double-rounding', 'S', '    const double in[4] = {a, c, nb, r};\n    double s = ppu_fp_single_rest(r, ppu_fp_fma_rest, in);',
     '    double s = ppu_fp_single(r);'),
    ('midpoint-mask', 'S', '(u & 0x1FFFFFFFULL) != 0x10000000ULL', '(u & 0x1FFFFFFFULL) != 0x08000000ULL'),
    ('rest-sign-lost', 'S', '    int s = rest(in);\n', '    int s = 0; (void)rest;\n'),
    ('sqrt-negative-nan', 'S', '    if (b < 0.0) return ppu_fp_default_qnan();\n    return sqrt(b);',
     '    return sqrt(b);'),
    ('fsqrts-double-rounding', 'S', '    return ppu_fp_single_rest(r, ppu_fp_sqrt_rest, in);', '    return ppu_fp_single(r); (void)in;'),
    ('stfs-rounds', 'S', '    uint64_t x; memcpy(&x, &d, 8);\n    const uint32_t e',
     '    { float f = (float)d; uint32_t w; memcpy(&w, &f, 4); return w; }\n    uint64_t x; memcpy(&x, &d, 8);\n    const uint32_t e'),
    ('stfs-denormal-shift', 'S', 'frac >>= (897u - e);', 'frac >>= (896u - e);'),
    ('stfs-below-range-kept', 'S', '    if (e < 874u) return sign;\n', ''),
    ('vmadd-unfused', 'V', 'ppu_vx_st(d, _mm_fmadd_ps(ppu_vx_ld(a), ppu_vx_ld(c), ppu_vx_ld(b)));',
     'ppu_vx_st(d, _mm_add_ps(_mm_mul_ps(ppu_vx_ld(a), ppu_vx_ld(c)), ppu_vx_ld(b)));'),
    ('vnmsub-positive-zero', 'V',
     '    ppu_vx_st(d, _mm_or_ps(_mm_and_ps(nan, r), _mm_andnot_ps(nan, neg)));',
     '    (void)nan; (void)neg; ppu_vx_st(d, _mm_fnmadd_ps(ppu_vx_ld(a), ppu_vx_ld(c), ppu_vx_ld(b)));'),
]


def main():
    if os.name == 'nt' and not (os.environ.get('INCLUDE') and os.environ.get('LIB')):
        sys.path.insert(0, str(ROOT / 'scripts'))
        from project import build_environment
        os.environ.update(build_environment())
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--compiler', default=os.environ.get('MV_CLANGXX') or ('clang-cl' if os.name == 'nt' else 'clang++'))
    ap.add_argument('--count', type=int, default=400)
    ap.add_argument('--seed', type=int, default=823)
    args = ap.parse_args()
    cc = shutil.which(args.compiler) or args.compiler
    msvc = Path(cc).name.lower() in ('clang-cl', 'clang-cl.exe')
    out = ROOT / 'temp/checks' / f'ppu-fp-console-{time.time_ns()}'
    out.mkdir(parents=True)
    (out / 'ppu_recomp.h').write_text(ppu_lifter.HEADER_PREAMBLE, encoding='utf-8')
    lifter = ppu_lifter.PPULifter()
    preamble = '\n'.join(lifter._preamble_lines())
    rng = random.Random(args.seed)
    srows = scalar_cases(rng, args.count)
    vrows = vector_cases(rng, args.count * 4)
    sexp = [expected_scalar(*r) for r in srows]
    vexp = [expected_vector(*r) for r in vrows]
    failures = []

    for op, (word, want) in EMISSION.items():
        insn = ppu_disasm.decode(word, 0x10000)
        text = lifter._translate_op(insn, ppu_lifter.LiftedFunction()) if insn and insn.mnemonic == op else ''
        if want not in text or '(float)ctx->fpr' in text:
            print(f'FAIL emission {op}: {text or "(no decode)"}')
            failures.append('emission ' + op)

    def build_and_run(name, source, fma, define=None):
        cpp = out / f'{name}.cpp'
        cpp.write_text(source, encoding='utf-8')
        exe = out / (name + ('.exe' if os.name == 'nt' else ''))
        inc = [out, SDK / 'include']
        if msvc:
            cmd = [cc, '/nologo', '/TP', '/std:c++17', '/EHsc', '/clang:-O1', '/Ob1', '/clang:-fno-strict-aliasing',
                   '/clang:-ffp-contract=off', '/w', '/D_CRT_SECURE_NO_WARNINGS', *(['/arch:AVX2'] if fma else []),
                   *(['/D' + define] if define else []), *['/I' + str(x) for x in inc],
                   str(cpp), '/Fe' + str(exe), '/Fo' + str(out) + os.sep]
        else:
            cmd = [cc, '-std=c++17', '-O1', '-fno-strict-aliasing', '-ffp-contract=off', '-w',
                   *(['-mavx2', '-mfma'] if fma else []), *(['-D' + define] if define else []),
                   *['-I' + str(x) for x in inc], str(cpp), '-o', str(exe)]
        r = subprocess.run([str(x) for x in cmd], capture_output=True, text=True, errors='replace', timeout=300)
        if r.returncode:
            print(r.stdout[-3000:], r.stderr[-3000:])
            raise SystemExit(f'BUILD {name} failed')
        r = subprocess.run([str(exe)], capture_output=True, text=True, errors='replace', timeout=300)
        if r.returncode:
            raise SystemExit(f'RUN {name} failed: {r.stderr[-500:]}')
        return r.stdout.split('\n')

    def compare(lines):
        bad = {'S': [], 'V': []}
        for line in lines:
            f = line.split()
            if not f:
                continue
            i = int(f[1])
            if f[0] == 'S':
                got, want = int(f[2], 16), sexp[i]
                if got != want:
                    bad['S'].append((srows[i][0], i, got, want))
            else:
                want = vexp[i]
                if want is None:
                    continue
                got0, got3 = int(f[2], 16), int(f[3], 16)
                if got0 != want or got3 != want:
                    bad['V'].append((vrows[i][0], i, got0, want))
        return bad

    for name, fma, define in [('fma3', True, None), ('sse2', False, None), ('scalar-fma3', True, 'PPU_VX_SCALAR')]:
        bad = compare(build_and_run(name, translation_unit(preamble, srows, vrows), fma, define))
        n = len(bad['S']) + len(bad['V'])
        print(f'{"ok  " if n == 0 else "FAIL"} {name}: {len(srows)} scalar rows, {len(vrows)} vector rows, {n} differ')
        for kind in 'SV':
            for op, i, got, want in bad[kind][:4]:
                print(f'     {op} row {i}: got {got:X}, expected {want:X}')
        if n:
            failures.append(name)

    for name, kind, old, new in MUTANTS:
        text = preamble
        if text.count(old) != 1:
            print(f'FAIL mutant {name}: anchor found {text.count(old)} times')
            failures.append('mutant ' + name)
            continue
        source = translation_unit(text.replace(old, new), srows, vrows)
        bad = compare(build_and_run('mutant-' + name, source, True))
        hit = len(bad[kind])
        print(f'{"ok  " if hit else "FAIL"} mutant {name}: {hit} rows differ')
        if not hit:
            failures.append('mutant ' + name)

    if failures:
        print('FAILED: ' + ', '.join(failures))
        return 1
    print(f'PASS: console float rounding of the lifter preamble matches the exact oracles; {len(MUTANTS)} mutants rejected')
    return 0


if __name__ == '__main__':
    sys.exit(main())
