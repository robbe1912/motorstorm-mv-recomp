#!/usr/bin/env python3
"""Whole-vector vperm, vsldoi, vmaxfp and vminfp in the vendored PPU lifter: same bits as the previous form.

vperm was emitted as a 16-iteration byte loop, and vmaxfp/vminfp as four
byte-swapped scalar lanes with NaN and signed-zero rules. They now call
ppu_vx_perm, ppu_vx_max and ppu_vx_min from the source preamble. With SSE2
they work on the whole vector; for vperm a selector that is one run
s, s+1, ..., s+15 is a single load from a||b, and SSSE3 builds shuffle every
selector. Without SSE2, or with PPU_VX_SCALAR, they keep the per-lane loops.
vsldoi was two 16-byte copies to a buffer and one 16-byte load across them,
which the store buffer of the host cannot forward. It now calls ppu_vx_sldoi,
which keeps the bytes in vector registers.
This check compiles the lifter's output for hand-assembled instructions next
to the previous output and compares every vector register bit for bit, in
every lane. These ops select operands rather than compute, so no lane may
differ, NaNs included:

- operands: random bits, normal ranges, zeros, denormals, infinities, quiet
  and signalling NaNs with payloads, equal and sign-only-different pairs;
  vperm selectors that are runs starting anywhere from 0 to 31 (lvsl/lvsr),
  runs with the ignored high bits set, word splats and random bytes;
- every MXCSR rounding mode, with and without flush-to-zero and
  denormals-are-zero (16 modes);
- distinct registers and each way the destination can alias a source;
- vsldoi with every shift count from 0 to 15;
- SSE2 at the lift's flags and at -O2, SSSE3, and the per-lane fallback.

Compiled mutants of the helpers and of the emission must each differ.

No SDK, no ELF, no game bytes. Run: python scripts/check_ppu_vmx_perm.py
"""

import argparse
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SDK = ROOT / 'vendor/ps3recomp'
sys.path.insert(0, str(SDK / 'tools'))

import ppu_disasm                                   # noqa: E402
import ppu_lifter                                   # noqa: E402

# The emission before the helpers, per op (operands in encoding order vD,vA,vB,vC).
PREVIOUS = {
    'vperm': ('{{ uint8_t* a = (uint8_t*)&ctx->vr[{a}]; uint8_t* b = (uint8_t*)&ctx->vr[{b}]; '
              'uint8_t* c = (uint8_t*)&ctx->vr[{c}]; uint8_t* d = (uint8_t*)&ctx->vr[{d}]; uint8_t tmp[16]; '
              'for (int i = 0; i < 16; i++) {{ uint8_t sel = c[i] & 0x1F; tmp[i] = (sel < 16) ? a[sel] : b[sel - 16]; }} '
              'memcpy(d, tmp, 16); }}'),
    'vsldoi': ('{{ uint8_t tmp[32]; memcpy(tmp, &ctx->vr[{a}], 16); memcpy(tmp+16, &ctx->vr[{b}], 16); '
               'memcpy(&ctx->vr[{d}], tmp + {c}, 16); }}'),
    'vmaxfp': ('{{ float a[4],b[4],d[4]; ppu_vldf4(&ctx->vr[{a}],a); ppu_vldf4(&ctx->vr[{b}],b); '
               'for(int i=0;i<4;i++) d[i] = (a[i]!=a[i]) ? a[i]+a[i] : (b[i]!=b[i]) ? b[i]+b[i] : '
               '((a[i]>b[i]) ? a[i] : (b[i]>a[i]) ? b[i] : (signbit(a[i]) ? b[i] : a[i])); ppu_vstf4(&ctx->vr[{d}],d); }}'),
    'vminfp': ('{{ float a[4],b[4],d[4]; ppu_vldf4(&ctx->vr[{a}],a); ppu_vldf4(&ctx->vr[{b}],b); '
               'for(int i=0;i<4;i++) d[i] = (a[i]!=a[i]) ? a[i]+a[i] : (b[i]!=b[i]) ? b[i]+b[i] : '
               '((a[i]<b[i]) ? a[i] : (b[i]<a[i]) ? b[i] : (signbit(a[i]) ? a[i] : b[i])); ppu_vstf4(&ctx->vr[{d}],d); }}'),
}


def va_form(xo, d, a, b, c):
    return (4 << 26) | (d << 21) | (a << 16) | (b << 11) | (c << 6) | xo


def vx_form(xo, d, a, b):
    return (4 << 26) | (d << 21) | (a << 16) | (b << 11) | xo


ENCODE = {
    'vperm': lambda d, a, b, c: va_form(43, d, a, b, c),
    'vsldoi': lambda d, a, b, c: va_form(44, d, a, b, c),   # c is the shift count
    'vmaxfp': lambda d, a, b, c: vx_form(1034, d, a, b),
    'vminfp': lambda d, a, b, c: vx_form(1098, d, a, b),
}

# (vD, vA, vB, vC): distinct, then the destination aliasing each source, then all one.
REGISTERS = [(3, 4, 5, 6), (4, 4, 5, 6), (5, 4, 5, 6), (6, 4, 5, 6), (7, 7, 7, 7), (8, 9, 8, 9)]
# vsldoi: (vD, vA, vB, count). Each count with distinct registers, with vD = vA, with vD = vB and with one register.
SHIFTS = [(d, a, b, sh) for sh in range(16) for d, a, b in ((3, 4, 5), (4, 4, 5), (5, 4, 5), (7, 7, 7))]


def cases(op):
    return SHIFTS if op == 'vsldoi' else REGISTERS

DRIVER = r"""
#include <xmmintrin.h>
#include <stdio.h>
typedef void (*ppu_vx_test_fn)(ppu_context*);
struct ppu_vx_test { const char* op; ppu_vx_test_fn now, before; };
static const struct ppu_vx_test TESTS[] = { TEST_TABLE };
static uint64_t rng = 0x9E3779B97F4A7C15ull;
static uint32_t next32(void) { rng ^= rng << 13; rng ^= rng >> 7; rng ^= rng << 17; return (uint32_t)(rng >> 21); }
static uint32_t operand(int kind) {
    static const uint32_t special[] = {
        0x00000000u, 0x80000000u, 0x7F800000u, 0xFF800000u, 0x7FC00000u, 0xFFC00000u, 0x7F800001u,
        0xFFA5A5A5u, 0x7FC12345u, 0x00000001u, 0x80000001u, 0x007FFFFFu, 0x807FFFFFu, 0x00800000u,
        0x80800000u, 0x7F7FFFFFu, 0xFF7FFFFFu, 0x3F800000u, 0xBF800000u, 0x3F800001u, 0x7FBFFFFFu};
    uint32_t r = next32();
    switch (kind) {
    case 0: return r;
    case 1: return (r & 0x807FFFFFu) | ((100u + next32() % 54u) << 23);   /* moderate normals */
    case 2: return special[r % (sizeof special / sizeof special[0])];
    case 3: return (r & 0x80000000u) | ((next32() % 4u) << 23) | (next32() & 0x7FFFFFu); /* tiny, denormal */
    case 4: return (r & 0x800FFFFFu) | ((120u + next32() % 8u) << 23);    /* close values */
    default: return (r & 0x80000000u) | 0x7F800001u | (next32() & 0x3FFFFFu); /* signalling NaN */
    }
}
static void fill(ppu_context* ctx, int kind) {
    if (kind >= 7) {   /* vperm selectors in every register; vmaxfp/vminfp see byte patterns */
        for (int v = 0; v < 32; v++) {
            const uint32_t r = next32(), s = r % 32u, hi = ((r >> 8) & 1u) ? (next32() & 0xE0u) : 0u;
            const int shape = kind == 7 ? (int)((r >> 12) % 4u) : 4;
            for (int i = 0; i < 16; i++) {
                uint8_t x;
                switch (shape) {
                case 0: x = (uint8_t)(s + (uint32_t)i); break;                    /* lvsl run, may pass 31 */
                case 1: x = (uint8_t)(((s + (uint32_t)i) & 0x1Fu) | hi); break;   /* run with high bits */
                case 2: x = (uint8_t)((s & ~3u) + (uint32_t)(i & 3)); break;      /* word splat */
                case 3: x = (uint8_t)(16u - (s & 15u) + (uint32_t)i); break;      /* lvsr run */
                default: x = (uint8_t)next32(); break;                            /* random bytes */
                }
                ctx->vr[v].b[i] = x;
            }
        }
        return;
    }
    for (int v = 0; v < 32; v++)
        for (int i = 0; i < 4; i++) {
            uint32_t x = operand(kind == 6 ? (int)(next32() % 6u) : kind);
            ctx->vr[v].b[4 * i] = (uint8_t)(x >> 24); ctx->vr[v].b[4 * i + 1] = (uint8_t)(x >> 16);
            ctx->vr[v].b[4 * i + 2] = (uint8_t)(x >> 8); ctx->vr[v].b[4 * i + 3] = (uint8_t)x;
        }
    if (kind == 2 || kind == 3 || kind == 6)   /* equal and sign-only-different lanes between sources */
        for (int v = 5; v < 10; v++)
            for (int i = 0; i < 4; i++)
                if (next32() & 1u) {
                    const int src = v == 5 ? 4 : v - 1;
                    for (int k = 0; k < 4; k++) ctx->vr[v].b[4 * i + k] = ctx->vr[src].b[4 * i + k];
                    if (next32() & 1u) ctx->vr[v].b[4 * i] ^= 0x80u;
                }
}
int main(int argc, char** argv) {
    long rounds = argc > 1 ? atol(argv[1]) : 2000;
    static const unsigned modes[4] = {_MM_ROUND_NEAREST, _MM_ROUND_DOWN, _MM_ROUND_UP, _MM_ROUND_TOWARD_ZERO};
    const unsigned saved = _mm_getcsr();
    long cases = 0, differ = 0;
    static int shown[sizeof TESTS / sizeof TESTS[0]];
    static ppu_context x, y;
    for (long n = 0; n < rounds; n++)
        for (int m = 0; m < 16; m++) {
            fill(&x, (int)(n % 9));
            for (unsigned t = 0; t < sizeof TESTS / sizeof TESTS[0]; t++) {
                memcpy(&y, &x, sizeof x);
                ppu_context before; memcpy(&before, &x, sizeof x);
                _mm_setcsr((saved & ~0xE040u) | modes[m & 3] | ((m & 4) ? 0x8000u : 0) | ((m & 8) ? 0x0040u : 0));
                TESTS[t].now(&y);
                TESTS[t].before(&before);
                _mm_setcsr(saved);
                cases++;
                if (memcmp(y.vr, before.vr, sizeof y.vr)) {
                    if (!shown[t]++) printf("DIFFER %s test=%u mode=%d round=%ld\n", TESTS[t].op, t, m, n);
                    differ++;
                }
            }
        }
    printf("cases=%ld differ=%ld\n", cases, differ);
    return differ != 0;
}
"""


def emitted(lifter, op, regs):
    word = ENCODE[op](*regs)
    insn = ppu_disasm.decode(word, 0x10000)
    if insn is None or insn.mnemonic != op:
        raise SystemExit(f'ENCODING {op} {word:08X} -> {insn and insn.mnemonic}')
    return lifter._translate_op(insn, ppu_lifter.LiftedFunction())


def translation_unit(preamble, emit):
    """A C++ unit: the lifter's own source preamble, then each op twice."""
    lines = [preamble.replace('#include "ppu_recomp.h"', '#include "ppu_recomp.h"\n#include <stdlib.h>'), '']
    table = []
    for k, (op, regs) in enumerate((op, r) for op in PREVIOUS for r in cases(op)):
        d, a, b, c = regs
        lines.append(f'static void now_{k}(ppu_context* ctx) {{ {emit(op, regs)} }}')
        lines.append(f'static void before_{k}(ppu_context* ctx) {{ {PREVIOUS[op].format(d=d, a=a, b=b, c=c)} }}')
        table.append(f'{{"{op}", now_{k}, before_{k}}}')
    lines.append(DRIVER.replace('TEST_TABLE', ', '.join(table)))
    return '\n'.join(lines)


def main():
    if os.name == 'nt' and not (os.environ.get('INCLUDE') and os.environ.get('LIB')):
        sys.path.insert(0, str(ROOT / 'scripts'))
        from project import build_environment
        os.environ.update(build_environment())
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--compiler', default=os.environ.get('MV_CLANGXX') or ('clang-cl' if os.name == 'nt' else 'clang++'))
    ap.add_argument('--rounds', type=int, default=2000)
    args = ap.parse_args()
    cc = shutil.which(args.compiler) or args.compiler
    msvc = Path(cc).name.lower() in ('clang-cl', 'clang-cl.exe')
    out = ROOT / 'temp/checks' / f'ppu-vmx-perm-{time.time_ns()}'
    out.mkdir(parents=True)
    (out / 'ppu_recomp.h').write_text(ppu_lifter.HEADER_PREAMBLE, encoding='utf-8')
    lifter = ppu_lifter.PPULifter()
    preamble = '\n'.join(lifter._preamble_lines())
    failures = []

    def build_and_run(name, source, opt='O1', define=None, ssse3=False):
        cpp = out / f'{name}.cpp'
        cpp.write_text(source, encoding='utf-8')
        exe = out / (name + ('.exe' if os.name == 'nt' else ''))
        inc = [out, SDK / 'include']
        if msvc:
            cmd = [cc, '/nologo', '/TP', '/std:c++17', '/EHsc', f'/clang:-{opt}', '/Ob1', '/clang:-fno-strict-aliasing',
                   '/clang:-ffp-contract=off', '/w', '/D_CRT_SECURE_NO_WARNINGS', *(['/clang:-mssse3'] if ssse3 else []),
                   *(['/D' + define] if define else []), *['/I' + str(x) for x in inc],
                   str(cpp), '/Fe' + str(exe), '/Fo' + str(out) + os.sep]
        else:
            cmd = [cc, '-std=c++17', f'-{opt}', '-fno-strict-aliasing', '-ffp-contract=off', '-w', *(['-mssse3'] if ssse3 else []),
                   *(['-D' + define] if define else []), *['-I' + str(x) for x in inc], str(cpp), '-o', str(exe)]
        r = subprocess.run([str(x) for x in cmd], capture_output=True, text=True, errors='replace', timeout=300)
        if r.returncode:
            print(r.stdout[-3000:], r.stderr[-3000:])
            raise SystemExit(f'BUILD {name} failed')
        r = subprocess.run([str(exe), str(args.rounds)], capture_output=True, text=True, errors='replace', timeout=600)
        return r.returncode, r.stdout.strip().splitlines()

    lift = lambda op, regs: emitted(lifter, op, regs)
    for op, helper in (('vperm', 'ppu_vx_perm('), ('vsldoi', 'ppu_vx_sldoi('), ('vmaxfp', 'ppu_vx_max('), ('vminfp', 'ppu_vx_min(')):
        text = lift(op, cases(op)[0])
        if helper not in text or 'for' in text or 'memcpy' in text:
            print(f'FAIL {op} is not emitted through {helper[:-1]}: {text}')
            failures.append(f'emission {op}')

    # Every lane of every register must match: these ops select, they do not compute.
    for name, opt, define, ssse3 in [('sse2', 'O1', None, False), ('sse2-O2', 'O2', None, False),
                                     ('ssse3', 'O1', None, True), ('scalar', 'O1', 'PPU_VX_SCALAR', False)]:
        rc, lines = build_and_run(name, translation_unit(preamble, lift), opt, define, ssse3)
        print(f'{"ok  " if rc == 0 else "FAIL"} {name}: {lines[-1] if lines else "no output"}')
        if rc:
            print('\n'.join(lines[:8]))
            failures.append(name)

    def swap(text, old, new):
        assert text.count(old) == 1, old
        return text.replace(old, new)
    helper_mutants = [
        ('perm-run-wraps', 'vperm', False, '_mm_loadu_si128((const __m128i*)(ab + s))', '_mm_loadu_si128((const __m128i*)(ab + (s & 15u)))'),
        ('perm-general-ignores-b', 'vperm', False, 'r[i] = ab[k[i]];', 'r[i] = ab[k[i] & 15u];'),
        ('perm-shuffle-sources-swapped', 'vperm', True, '_mm_shuffle_epi8(va, sel)), _mm_and_si128(hi, _mm_shuffle_epi8(vb, sel))',
         '_mm_shuffle_epi8(vb, sel)), _mm_and_si128(hi, _mm_shuffle_epi8(va, sel))'),
        ('sldoi-sse2-count-off-by-one', 'vsldoi', False, '16 - (sh))', '15 - (sh))'),
        ('sldoi-ssse3-sources-swapped', 'vsldoi', True,
         '_mm_alignr_epi8(_mm_loadu_si128((const __m128i*)(b)), \\\n                                                    _mm_loadu_si128((const __m128i*)(a))',
         '_mm_alignr_epi8(_mm_loadu_si128((const __m128i*)(a)), \\\n                                                    _mm_loadu_si128((const __m128i*)(b))'),
        ('max-tie-takes-negative', 'vmaxfp', False, 'max ? _mm_andnot_ps(x_neg, _mm_castsi128_ps(_mm_set1_epi32(-1))) : x_neg', 'x_neg'),
        ('nan-vb-before-va', 'vminfp', False,
         '    r = _mm_or_ps(_mm_andnot_ps(yn, r), _mm_and_ps(yn, _mm_or_ps(y, quiet)));\n    return _mm_or_ps(_mm_andnot_ps(xn, r), _mm_and_ps(xn, _mm_or_ps(x, quiet)));',
         '    r = _mm_or_ps(_mm_andnot_ps(xn, r), _mm_and_ps(xn, _mm_or_ps(x, quiet)));\n    return _mm_or_ps(_mm_andnot_ps(yn, r), _mm_and_ps(yn, _mm_or_ps(y, quiet)));'),
        ('nan-not-quieted', 'vmaxfp', False, '_mm_castsi128_ps(_mm_set1_epi32(0x00400000))', '_mm_castsi128_ps(_mm_set1_epi32(0))'),
    ]
    for name, op, ssse3, old, new in helper_mutants:
        rc, lines = build_and_run('mutant-' + name, translation_unit(swap(preamble, old, new), lift), ssse3=ssse3)
        hit = any(f'DIFFER {op} ' in x for x in lines)
        print(f'{"ok  " if rc and hit else "FAIL"} mutant {name} differs in {op}: {lines[-1] if lines else ""}')
        if not (rc and hit):
            failures.append('mutant ' + name)
    # The emission must keep the operand order and the right helper.
    emission_mutants = [
        ('emission-perm-a-b', 'vperm', lambda op, regs: lift(op, (regs[0], regs[2], regs[1], regs[3]) if op == 'vperm' else regs)),
        ('emission-sldoi-a-b', 'vsldoi', lambda op, regs: lift(op, (regs[0], regs[2], regs[1], regs[3]) if op == 'vsldoi' else regs)),
        ('emission-sldoi-count', 'vsldoi', lambda op, regs: lift(op, (*regs[:3], regs[3] ^ 1) if op == 'vsldoi' else regs)),
        ('emission-max-is-min', 'vmaxfp', lambda op, regs: lift(op, regs).replace('ppu_vx_max(', 'ppu_vx_min(')),
    ]
    for name, op, emit in emission_mutants:
        rc, lines = build_and_run('mutant-' + name, translation_unit(preamble, emit))
        hit = any(f'DIFFER {op} ' in x for x in lines)
        print(f'{"ok  " if rc and hit else "FAIL"} mutant {name} differs in {op}: {lines[-1] if lines else ""}')
        if not (rc and hit):
            failures.append('mutant ' + name)

    if failures:
        print('FAILED: ' + ', '.join(failures))
        return 1
    print(f'PASS: whole-vector vperm/vsldoi/vmaxfp/vminfp give the previous bits in every lane; '
          f'{len(helper_mutants) + len(emission_mutants)} mutants rejected')
    return 0


if __name__ == '__main__':
    sys.exit(main())
