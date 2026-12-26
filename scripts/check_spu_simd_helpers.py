"""Bit-exact regression and mutant suite for Wave 2 SPU float, compare, and shift helpers."""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / 'scripts/fixtures/spu_simd_helpers_driver.c'
SPU_DIR = ROOT / 'vendor/ps3recomp/runtime/spu'

# (name, header_file, old_text, new_text, expected_failing_ops)
MUTANTS = [
    ('fa-per-lane-fix-lost', 'spu_helpers.h',
     'spu__fa_fix(spu__sf_ld(a), spu__sf_ld(b))',
     'spu__sf_ld(r)', ('fa',)),
    ('fma-per-lane-fix-lost', 'spu_helpers.h',
     'spu__fma_fix(spu__sf_ld(a), spu__sf_ld(b), spu__sf_ld(c))',
     'spu__sf_ld(r)', ('fma',)),
    ('sf-top-off-by-one', 'spu_float.h',
     '#if defined(__clang__) || defined(__GNUC__)\n    return 63u-(unsigned)__builtin_clzll(m);',
     '#if defined(__clang__) || defined(__GNUC__)\n    return 62u-(unsigned)__builtin_clzll(m);',
     ('fa', 'fs', 'fm', 'fma', 'fms', 'fnms')),
    ('fi-borrow-lost', 'spu_helpers.h',
     'const __m128i small = _mm_cmpgt_epi32(_mm_xor_si128(sy, sgn), _mm_xor_si128(b19, sgn));',
     'const __m128i small = _mm_setzero_si128();', ('fi',)),
    ('fi-zero-underflow-lost', 'spu_helpers.h',
     'const __m128i zero = _mm_cmpgt_epi32(_mm_set1_epi32(1), e2);',
     'const __m128i zero = _mm_setzero_si128();', ('fi',)),
    ('cflts-daz-denormal-lost', 'spu_helpers.h',
     'if (k >= 127 && !(g_spu_sf_host_csr & 0x40u)) {',
     'if (0 && k >= 127 && !(g_spu_sf_host_csr & 0x40u)) {', ('cflts', 'cfltu')),
    ('cfltu-high-bit-lost', 'spu_helpers.h',
     'const __m128i v = _mm_xor_si128(_mm_unpacklo_epi64(r0, r1), hi);',
     'const __m128i v = ((void)hi, _mm_unpacklo_epi64(r0, r1));', ('cfltu',)),
    ('cuflt-round-dir-lost', 'spu_helpers.h',
     '    else if (urc == 2u)\n        uinc = _mm_cmpgt_epi32(urem, uzero);',
     '    else if (urc == 2u)\n        uinc = uzero;', ('cuflt',)),
    ('fceq-signed-zero-lost', 'spu_helpers.h',
     '_mm_cmpeq_epi32(_mm_or_si128(aa, ab), _mm_setzero_si128()));',
     '_mm_setzero_si128());', ('fceq',)),
    ('fceq-nan-check-lost', 'spu_helpers.h',
     'return spu__x86_st(_mm_andnot_si128(spu__x86_f32_nan(aa, ab), eq));',
     'return spu__x86_st(eq);', ('fceq',)),
    ('fcgt-neg-order-broken', 'spu_helpers.h',
     'return _mm_sub_epi32(_mm_xor_si128(av, sgn), sgn);',
     'return _mm_xor_si128(av, sgn);', ('fcgt',)),
    ('fcmeq-abs-mask-lost', 'spu_helpers.h',
     'return spu__x86_st(_mm_andnot_si128(spu__x86_f32_nan(aa, ab), _mm_cmpeq_epi32(aa, ab)));',
     'return spu__x86_st(_mm_andnot_si128(spu__x86_f32_nan(aa, ab), _mm_cmpeq_epi32(spu__x86_ld(a), spu__x86_ld(b))));',
     ('fcmeq',)),
    ('fcmgt-nan-check-lost', 'spu_helpers.h',
     'return spu__x86_st(_mm_andnot_si128(spu__x86_f32_nan(aa, ab), _mm_cmpgt_epi32(aa, ab)));',
     'return spu__x86_st(_mm_cmpgt_epi32(aa, ab));', ('fcmgt',)),
    ('shlqb-carry-dir-wrong', 'spu_helpers.h',
     ': _mm_srli_si128(v, 4);',
     ': _mm_slli_si128(v, 4);', ('shlqbii', 'shlqbi')),
    ('rotqb-wrap-lost', 'spu_helpers.h',
     'const __m128i carry = rot ? _mm_shuffle_epi32(v, _MM_SHUFFLE(0, 3, 2, 1))',
     'const __m128i carry = rot ? _mm_shuffle_epi32(v, _MM_SHUFFLE(3, 2, 1, 0))',
     ('rotqbii', 'rotqbi')),
    ('shrqb-carry-dir-wrong', 'spu_helpers.h',
     '_mm_sll_epi32(_mm_slli_si128(v, 4), lc)));',
     '_mm_sll_epi32(_mm_srli_si128(v, 4), lc)));', ('rotqmbi', 'rotqmbii')),
    ('shlby-oob-not-zeroed', 'spu_helpers.h',
     '#define SPU__X86_SHL_SRC(sh, j) ((((j) ^ 3) + (sh)) < 16 ? ((((j) ^ 3) + (sh)) ^ 3) : 0x80)',
     '#define SPU__X86_SHL_SRC(sh, j) ((((j) ^ 3) + (sh)) < 16 ? ((((j) ^ 3) + (sh)) ^ 3) : 0)',
     ('shlqbyi', 'shlqby', 'shlqbybi')),
    ('shrby-clamp-lost', 'spu_helpers.h',
     '    if (idx > 16u) idx = 16u;\n    return _mm_load_si128((const __m128i*)mask + idx);\n}\n#undef SPU__X86_SHR_ROW',
     '    if (idx > 16u) idx = 15u;\n    return _mm_load_si128((const __m128i*)mask + idx);\n}\n#undef SPU__X86_SHR_ROW',
     ('rotqmby', 'rotqmbybi', 'rotqmbyi')),
    ('rotqbybi-shift-lost', 'spu_helpers.h',
     'static inline u128 spu_rotqbybi(u128 a, u128 b) { return spu__x86_st(_mm_shuffle_epi8(spu__x86_ld(a), spu__x86_rot_mask((int)(b._u32[0] >> 3)))); }',
     'static inline u128 spu_rotqbybi(u128 a, u128 b) { return spu__x86_st(_mm_shuffle_epi8(spu__x86_ld(a), spu__x86_rot_mask((int)b._u32[0]))); }',
     ('rotqbybi',)),
]

# The integer path per lane serves only the builds without the fast forms.
SCALAR_MUTANTS = ('sf-top-off-by-one',)


def parse_output(text):
    gates = {}
    summary = {}
    for line in text.splitlines():
        parts = line.split()
        if not parts:
            continue
        if parts[0] == 'gates':
            for tok in parts[1:]:
                k, v = tok.split('=', 1)
                gates[k] = int(v)
        elif parts[0].startswith('result='):
            for tok in parts:
                k, v = tok.split('=', 1)
                summary[k] = v if k == 'result' else int(v)
    return gates, summary


def build_and_run(cc, msvc, out_dir, name, defines, isa_flags, extra_include=None, expect_pass=True):
    exe = out_dir / (name + ('.exe' if os.name == 'nt' else ''))
    sdk = ROOT / 'vendor/ps3recomp'
    inc = ([str(extra_include)] if extra_include else []) + [str(sdk), str(sdk / 'include'), str(SPU_DIR)]
    if msvc:
        cmd = [
            cc, '/nologo', '/std:c17', '/O2', '/UNDEBUG', '/D_CRT_SECURE_NO_WARNINGS',
            '/clang:-ffp-contract=off',
            *[f'/clang:{f}' for f in isa_flags],
            *[f'/I{p}' for p in inc],
            *[f'/D{d}' for d in defines],
            str(DRIVER), str(SPU_DIR / 'spu_float_simd.c'),
            f'/Fe{exe}', f'/Fo{out_dir}{os.sep}',
        ]
    else:
        cmd = [
            cc, '-std=c17', '-O2', '-fno-strict-aliasing', '-ffp-contract=off', '-UNDEBUG',
            '-Wall', '-Wextra', '-Werror',
            *isa_flags,
            *[f'-I{p}' for p in inc],
            *[f'-D{d}' for d in defines],
            str(DRIVER), str(SPU_DIR / 'spu_float_simd.c'),
            '-lm', '-o', str(exe),
        ]
    r_build = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, errors='replace', timeout=120)
    if r_build.returncode != 0:
        raise RuntimeError(f'build {name} failed:\n{r_build.stdout[-2000:]}\n{r_build.stderr[-2000:]}')
    r_run = subprocess.run([str(exe)], cwd=ROOT, capture_output=True, text=True, errors='replace', timeout=120)
    gates, summary = parse_output(r_run.stdout)
    if expect_pass and (r_run.returncode != 0 or summary.get('result') != 'PASS'):
        raise RuntimeError(f'run {name} failed (rc={r_run.returncode}):\n{r_run.stdout}\n{r_run.stderr[-2000:]}')
    return gates, summary, r_run.returncode


def main():
    if os.name == 'nt' and not (os.environ.get('INCLUDE') and os.environ.get('LIB')):
        from project import build_environment
        os.environ.update(build_environment())
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--compiler', default=os.environ.get('MV_CLANG') or os.environ.get('CC') or ('clang-cl' if os.name == 'nt' else 'clang'))
    args = ap.parse_args()
    cc = shutil.which(args.compiler) or args.compiler
    msvc = Path(cc).name.lower() in ('cl', 'cl.exe', 'clang-cl', 'clang-cl.exe')

    out = ROOT / 'temp/checks' / ('spu-simd-helpers-' + str(time.time_ns()))
    out.mkdir(parents=True)

    variants = [
        ('simd-ssse3', ['SPU_SIMD=1', 'SPU_FLOAT_FAST=1'], ['-mssse3'],  {'x86': 1, 'ssse3': 1, 'fast': 1}),
        ('simd-sse41', ['SPU_SIMD=1', 'SPU_FLOAT_FAST=1'], ['-msse4.1'], {'x86': 1, 'ssse3': 1, 'fast': 1}),
        ('simd-sse2',  ['SPU_SIMD=1', 'SPU_FLOAT_FAST=1'], ['-mno-ssse3'], {'x86': 1, 'ssse3': 0, 'fast': 1}),
        ('scalar',     ['SPU_SIMD=0', 'SPU_FLOAT_FAST=0'], ['-mno-ssse3'], {'x86': 0, 'ssse3': 0, 'fast': 0}),
    ]
    variant_results = {}
    for name, defs, isa, want_gates in variants:
        gates, summary, _ = build_and_run(cc, msvc, out, name, defs, isa, expect_pass=True)
        if gates != want_gates:
            raise RuntimeError(f'{name}: gate mismatch got={gates} want={want_gates}')
        variant_results[name] = {'gates': gates, 'summary': summary}
        print(f'{name:12s} gates={gates} result={summary["result"]} cases={summary["cases"]} failures={summary["failures"]}')

    mutant_results = {}
    for mname, fname, old, new, want_ops in MUTANTS:
        mroot = out / ('mut-' + mname)
        mhdr = mroot / 'runtime/spu'
        mhdr.mkdir(parents=True)
        src = (SPU_DIR / fname).read_text(encoding='utf8').replace('\r\n', '\n')
        count = src.count(old)
        if count != 1:
            raise RuntimeError(f'mutant {mname}: anchor count={count} in {fname}')
        (mhdr / fname).write_text(src.replace(old, new, 1), encoding='utf8')
        # Also copy sibling headers into mhdr so #include "spu_float.h" resolves to patched files.
        for sib in ('spu_float.h', 'spu_float_simd.h', 'spu_helpers.h'):
            if sib != fname:
                shutil.copy2(SPU_DIR / sib, mhdr / sib)
        defs, isa = variants[-1][1:3] if mname in SCALAR_MUTANTS else variants[0][1:3]
        _, summary, rc = build_and_run(
            cc, msvc, mroot, 'mut', defs, isa,
            extra_include=mroot, expect_pass=False,
        )
        failed_ops = {k: v for k, v in summary.items() if k not in ('result', 'cases', 'failures') and v > 0}
        missing = [op for op in want_ops if op not in failed_ops]
        rejected = rc != 0 and not missing
        print(f'mutant {mname:26s} rejected={rejected} {failed_ops}')
        if not rejected:
            raise RuntimeError(f'mutant {mname} not rejected cleanly (rc={rc}, missing={missing}, got={failed_ops})')
        mutant_results[mname] = {'rejected': True, 'failed_ops': failed_ops}

    hashes = {
        str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in (SPU_DIR / 'spu_float.h', SPU_DIR / 'spu_float_simd.h', SPU_DIR / 'spu_helpers.h', DRIVER)
    }
    report = {
        'passed': True,
        'compiler': cc,
        'variants': variant_results,
        'mutants': mutant_results,
        'source_sha256': hashes,
    }
    (out / 'result.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf8')
    print(f'spu simd helpers: PASS, {len(variants)} builds, {len(MUTANTS)} mutants, evidence {out}')


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print(f'FAIL: {exc}', file=sys.stderr)
        sys.exit(1)
