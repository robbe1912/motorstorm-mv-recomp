/* Value-only SIMD under a scoped SPU rounding environment.
 *
 * A scope (spu_sf_simd_enter/leave) holds the host MXCSR in SPU mode for its
 * whole extent: truncation, flush-to-zero, denormals-are-zero, every
 * exception masked. SPU single-precision arithmetic then runs without
 * switching the MXCSR per operation. Each operation still reads the MXCSR
 * and only uses the held mode when it is actually present; otherwise (for
 * example after a longjmp restored an older MXCSR) it switches around the
 * operation as before. Helpers that compute with ordinary host arithmetic
 * (conversions, double precision) run in the environment recorded when the
 * outermost scope was entered (spu_sf_host_begin/end), so their results do
 * not depend on the scope.
 * The fast forms at the end make the float helpers one x86 operation inside a scope. */
#ifndef PS3RECOMP_SPU_FLOAT_SIMD_H
#define PS3RECOMP_SPU_FLOAT_SIMD_H
#include <stdint.h>
#if !defined(__cplusplus) && (defined(__clang__) || defined(__GNUC__)) && defined(__STDC_VERSION__) && __STDC_VERSION__ >= 201112L
#define SPU_SF_TLS _Thread_local
#elif defined(__clang__) || defined(__GNUC__)
#define SPU_SF_TLS __thread
#elif defined(_MSC_VER)
#define SPU_SF_TLS __declspec(thread)
#else
#define SPU_SF_TLS __thread
#endif
#ifdef __cplusplus
extern "C" {
#endif
extern SPU_SF_TLS int g_spu_sf_simd_scope;
/* MXCSR of the caller of the outermost scope (control bits are used). */
extern SPU_SF_TLS uint32_t g_spu_sf_host_csr;
uint64_t spu_sf_simd_enter(void);
/* The current float state as a token for spu_sf_simd_leave, without entering
 * a scope. Take it before a setjmp: a longjmp out of a scope skips its leave,
 * and whether longjmp itself restores the MXCSR depends on the platform. */
uint64_t spu_sf_simd_mark(void);
void spu_sf_simd_leave(uint64_t saved);
int spu_sf_simd_fused(uint32_t *out,const uint32_t *a,const uint32_t *b,
                      const uint32_t *c,uint32_t negate_product,uint32_t negate_c);
#ifdef __cplusplus
}
#endif
#if defined(__SSE2__) || defined(_M_X64)
#define SPU_SF_X86_SIMD 1
#include <emmintrin.h>
/* MXCSR control bits of SPU mode: RC=11 (truncate), FTZ, DAZ and all six
 * exception masks. The low six bits are sticky status flags. */
#define SPU_SF_CSR_SPU 0xffc0u
static inline int spu_sf_csr_is_spu(uint32_t csr) {
    return (csr & SPU_SF_CSR_SPU)==SPU_SF_CSR_SPU;
}
static inline uint32_t spu_sf_simd_round_begin(void) {
    uint32_t saved=_mm_getcsr();
    _mm_setcsr(saved|SPU_SF_CSR_SPU);
    return saved;
}
/* Host arithmetic inside a scope: switch to the caller's environment for the
 * helper's own arithmetic and back. Outside a scope the current controls are
 * the caller's, SPU mode included, and outside SPU mode nothing is held, so
 * neither switches. The token is the MXCSR to go back to, or 0 for no switch
 * (a held MXCSR is never 0). */
static inline uint32_t spu_sf_host_begin(void) {
    uint32_t csr=_mm_getcsr();
    if (!spu_sf_csr_is_spu(csr) || !g_spu_sf_simd_scope) return 0;
    _mm_setcsr((g_spu_sf_host_csr & ~0x3fu)|(csr & 0x3fu));
    return csr;
}
static inline void spu_sf_host_end(uint32_t held) {
    if (held) _mm_setcsr(held);
}
static inline int spu_sf_simd_extended(__m128i a) {
    const __m128i exponent = _mm_set1_epi32(0x7f800000);
    return _mm_movemask_epi8(_mm_cmpeq_epi32(_mm_and_si128(a,exponent),exponent));
}
static inline int spu_sf_simd_store(uint32_t *out,__m128 value) {
    __m128i bits=_mm_castps_si128(value);
    __m128i magnitude=_mm_and_si128(bits,_mm_set1_epi32(0x7fffffff));
    /* Host RTZ overflow yields its largest finite value. Recompute the entire
     * vector near that boundary, including valid SPU exponent-255 results. */
    if (_mm_movemask_epi8(_mm_cmpgt_epi32(magnitude,_mm_set1_epi32(0x7effffff)))) return 0;
    bits=_mm_andnot_si128(_mm_cmpeq_epi32(magnitude,_mm_setzero_si128()),bits);
    _mm_storeu_si128((__m128i *)out,bits);
    return 1;
}
#if defined(__GNUC__) && !defined(__clang__)
__attribute__((optimize("rounding-math")))
#endif
static inline int spu_sf_simd_binary(uint32_t *out,const uint32_t *a,
                                     const uint32_t *b,int operation) {
#if defined(__clang__)
#pragma STDC FENV_ACCESS ON
#elif defined(_MSC_VER)
#pragma fenv_access(on)
#endif
    if (!g_spu_sf_simd_scope) return 0;
    __m128i av=_mm_loadu_si128((const __m128i *)a),bv=_mm_loadu_si128((const __m128i *)b);
    if (spu_sf_simd_extended(av) || spu_sf_simd_extended(bv)) return 0;
    if (operation==1) bv=_mm_xor_si128(bv,_mm_set1_epi32((int)0x80000000u));
    __m128 af=_mm_castsi128_ps(av),bf=_mm_castsi128_ps(bv);
    if (spu_sf_csr_is_spu(_mm_getcsr()))   /* held by the scope */
        return spu_sf_simd_store(out,operation==2 ? _mm_mul_ps(af,bf) : _mm_add_ps(af,bf));
    uint32_t saved=spu_sf_simd_round_begin();
    int result=spu_sf_simd_store(out,operation==2 ? _mm_mul_ps(af,bf) : _mm_add_ps(af,bf));
    _mm_setcsr(saved);
    return result;
}
/* ---- Fast forms of the float helpers ----------------------------------------------
 * Inside a scope the default path is one x86 operation and no MXCSR access. It
 * applies when all of these hold:
 *  - a scope is active, so the masks are those of the scope;
 *  - a probe of the host mode proves rounding toward zero, FTZ and DAZ. The probe
 *    replaces the MXCSR read of spu_sf_simd_binary;
 *  - no result lane has exponent field 254 or 255 (2^127 and above), where the
 *    host overflow value lies. An input with exponent field 255 gives a host
 *    result with exponent field 255 (infinity or NaN), so the same test sends
 *    these calls to the earlier path.
 * The operation is followed by "+ (+0)", which makes every zero result +0. The
 * SPU has one zero; the host keeps the sign of a zero sum and of a flushed result.
 * Every other call takes the earlier path, out of line.
 * The probe raises the underflow and inexact flags in every call in the mode
 * of a scope. A call that takes the earlier path after the operation can also
 * raise the overflow or invalid flag. A scope restores the MXCSR of its caller
 * at leave. In a scope whose MXCSR was changed from outside, the probe raises
 * also the precision or denormal flag; the values stay exact there.
 * The fused family needs FMA3 in the host, admitted by CPUID and XGETBV
 * (scope == 2). The FMA3 instruction is inline assembly: a unit compiled
 * without FMA cannot inline a function with a target attribute. */
#if (defined(__clang__) || defined(__GNUC__)) && !(defined(SPU_FLOAT_FAST) && !SPU_FLOAT_FAST)
#define SPU_SF_FAST 1
#else
#define SPU_SF_FAST 0
#endif
#if SPU_SF_FAST
typedef union { uint32_t u[4]; __m128i v; } spu_sf_vec4;
/* The tables of the probe are volatile: the compiler executes the probe for
 * every call and does not move a probe operation out of its branch.
 * Step A (addps): RTZ on both signs (lanes 0 and 1) and FTZ on an exact
 * subnormal result (lane 2), with no denormal operands so an unheld caller with
 * FTZ=0 does not get its denormal sticky flag raised.
 * Step B (mulps): DAZ on denormal operands (all lanes). */
static const volatile spu_sf_vec4 spu_sf_probe_input = { { 0x4e800000u, 0xce800000u, 0x00c00000u, 0x00000000u } };
static const volatile spu_sf_vec4 spu_sf_probe_add = { { 0x42800001u, 0xc2800001u, 0x80800000u, 0x00000000u } };
static const volatile spu_sf_vec4 spu_sf_probe_sum = { { 0x4e800000u, 0xce800000u, 0x00000000u, 0x00000000u } };
static const volatile spu_sf_vec4 spu_sf_probe_mul = { { 0x00000001u, 0x80000001u, 0x00000001u, 0x3f800000u } };
/* 1 when the host mode is the mode of a scope. Call it only inside a scope:
 * step B raises the denormal flag without DAZ. */
static __attribute__((always_inline)) inline int spu_sf_probe(void) {
    const __m128 input = _mm_castsi128_ps(spu_sf_probe_input.v);
    const __m128i sum = _mm_castps_si128(_mm_add_ps(input, _mm_castsi128_ps(spu_sf_probe_add.v)));
    if (_mm_movemask_epi8(_mm_cmpeq_epi32(sum, spu_sf_probe_sum.v)) != 0xffff) return 0;
    const __m128i product = _mm_castps_si128(_mm_mul_ps(input, _mm_castsi128_ps(spu_sf_probe_mul.v)));
    return _mm_movemask_epi8(_mm_cmpeq_epi32(product, _mm_setzero_si128())) == 0xffff;
}
/* The operation, then "+ (+0)". Inline assembly: the compiler cannot fold a call
 * with constant operands, cannot move the operation across an MXCSR write, and
 * takes it as a dependence on the rounding mode it does not model. */
#define SPU_SF_FAST_OP(name, instruction) \
static __attribute__((always_inline)) inline __m128i name(__m128i a, __m128i b) { \
    __asm__ __volatile__(instruction " %[b], %[a]\n\taddps %[z], %[a]" \
                         : [a] "+x"(a) : [b] "x"(b), [z] "x"(_mm_setzero_ps())); \
    return a; \
}
SPU_SF_FAST_OP(spu_sf_fast_add, "addps")
SPU_SF_FAST_OP(spu_sf_fast_sub, "subps")
SPU_SF_FAST_OP(spu_sf_fast_mul, "mulps")
/* a*b + c with one rounding, then "+ (+0)". Same reason for inline assembly.
 * AT&T operand order: destination last. The caller admitted FMA3 (scope == 2). */
static __attribute__((always_inline)) inline __m128i spu_sf_fast_fma(__m128i a, __m128i b, __m128i c) {
    __asm__ __volatile__("vfmadd213ps %[c], %[b], %[a]\n\taddps %[z], %[a]"
                         : [a] "+x"(a) : [b] "x"(b), [c] "x"(c), [z] "x"(_mm_setzero_ps()));
    return a;
}
/* c - a*b with one rounding: the sign of the product costs no operation. */
static __attribute__((always_inline)) inline __m128i spu_sf_fast_fnma(__m128i a, __m128i b, __m128i c) {
    __asm__ __volatile__("vfnmadd213ps %[c], %[b], %[a]\n\taddps %[z], %[a]"
                         : [a] "+x"(a) : [b] "x"(b), [c] "x"(c), [z] "x"(_mm_setzero_ps()));
    return a;
}

/* The lanes that must take the earlier path: a result of 2^127 and above. */
static __attribute__((always_inline)) inline __m128i spu_sf_fast_bad(__m128i result) {
    return _mm_cmpgt_epi32(_mm_and_si128(result, _mm_set1_epi32(0x7fffffff)), _mm_set1_epi32(0x7effffff));
}
/* ---- The lanes outside the host range, four at a time --------------------------------
 * a*b + c for every SPU operand, in host doubles, for the calls that
 * spu_sf_fast_bad rejects. A double holds each SPU number (exponent field 255
 * included) and each product of two (48 bits) exactly. The sum is rounded toward
 * zero to 53 bits and the result is then cut to 24 bits: two truncations give the
 * same bits as one. A result below 2^-126 is +0 and one above the SPU range is
 * the largest value of its sign, as in spu_sf_pack.
 * Call it only in the mode of a scope: the sum must round toward zero.
 * The method (all four lanes in doubles in place of an integer path per lane) is
 * adapted from dodoflump/K2XPC, runtime/include/kz/spu_ops.h (ext_fma), used with
 * the author's permission, K2XPC issue #49. This form needs SSE2 only. */
static __attribute__((always_inline)) inline void spu_sf_wide_load(__m128i a, __m128d *lo, __m128d *hi) {
    /* The exponent field gains 1023 - 127 = 896, and the low 3 bits go to the low dword.
     * An exponent field of 0 is the number 0. */
    const __m128i magnitude = _mm_and_si128(a, _mm_set1_epi32(0x7fffffff));
    const __m128i nonzero = _mm_cmpgt_epi32(magnitude, _mm_set1_epi32(0x007fffff));
    const __m128i high = _mm_and_si128(nonzero, _mm_or_si128(
        _mm_add_epi32(_mm_srli_epi32(magnitude, 3), _mm_set1_epi32(0x38000000)),
        _mm_and_si128(a, _mm_set1_epi32((int)0x80000000u))));
    const __m128i low = _mm_and_si128(nonzero, _mm_slli_epi32(a, 29));
    *lo = _mm_castsi128_pd(_mm_unpacklo_epi32(low, high));
    *hi = _mm_castsi128_pd(_mm_unpackhi_epi32(low, high));
}
/* Inline assembly for the reason given at SPU_SF_FAST_OP. */
static __attribute__((always_inline)) inline __m128d spu_sf_wide_add(__m128d a, __m128d b) {
    __asm__ __volatile__("addpd %[b], %[a]" : [a] "+x"(a) : [b] "x"(b));
    return a;
}
static __attribute__((always_inline)) inline __m128i spu_sf_wide_store(__m128d lo, __m128d hi) {
    const __m128 l = _mm_castpd_ps(lo), h = _mm_castpd_ps(hi);
    const __m128i high = _mm_castps_si128(_mm_shuffle_ps(l, h, _MM_SHUFFLE(3, 1, 3, 1)));
    const __m128i low = _mm_castps_si128(_mm_shuffle_ps(l, h, _MM_SHUFFLE(2, 0, 2, 0)));
    const __m128i magnitude = _mm_and_si128(high, _mm_set1_epi32(0x7fffffff));
    const __m128i sign = _mm_and_si128(high, _mm_set1_epi32((int)0x80000000u));
    const __m128i value = _mm_or_si128(_mm_slli_epi32(_mm_sub_epi32(magnitude, _mm_set1_epi32(0x38000000)), 3),
                                       _mm_srli_epi32(low, 29));
    const __m128i over = _mm_cmpgt_epi32(magnitude, _mm_set1_epi32(0x47ffffff));   /* 2^129 and above */
    const __m128i normal = _mm_cmpgt_epi32(magnitude, _mm_set1_epi32(0x380fffff)); /* 2^-126 and above */
    const __m128i bounded = _mm_or_si128(_mm_andnot_si128(over, value), _mm_srli_epi32(over, 1));
    return _mm_and_si128(normal, _mm_or_si128(bounded, sign));
}
static __attribute__((always_inline)) inline __m128i spu_sf_wide_mul(__m128i a, __m128i b) {
    __m128d al, ah, bl, bh;
    spu_sf_wide_load(a, &al, &ah);
    spu_sf_wide_load(b, &bl, &bh);
    return spu_sf_wide_store(_mm_mul_pd(al, bl), _mm_mul_pd(ah, bh));
}
static __attribute__((always_inline)) inline __m128i spu_sf_wide_sum(__m128i a, __m128i b) {
    __m128d al, ah, bl, bh;
    spu_sf_wide_load(a, &al, &ah);
    spu_sf_wide_load(b, &bl, &bh);
    return spu_sf_wide_store(spu_sf_wide_add(al, bl), spu_sf_wide_add(ah, bh));
}
static __attribute__((always_inline)) inline __m128i spu_sf_wide_madd(__m128i a, __m128i b, __m128i c) {
    __m128d al, ah, bl, bh, cl, ch;
    spu_sf_wide_load(a, &al, &ah);
    spu_sf_wide_load(b, &bl, &bh);
    spu_sf_wide_load(c, &cl, &ch);
    return spu_sf_wide_store(spu_sf_wide_add(_mm_mul_pd(al, bl), cl), spu_sf_wide_add(_mm_mul_pd(ah, bh), ch));
}
/* operation: 0 add, 1 subtract, 2 multiply. Returns 1 when all four lanes are
 * exact in out, 0 when scope or host mode disallows the fast form, or -bad_mask
 * (-1..-15) when valid lanes are stored in out and set bits mark lanes that
 * the caller recomputes (spu_sf_wide_*, exact for all four lanes). */
static __attribute__((always_inline)) inline int spu_sf_fast_binary(uint32_t *out, const uint32_t *a,
                                                                   const uint32_t *b, int operation) {
    if (!g_spu_sf_simd_scope || !spu_sf_probe()) return 0;
    __m128i av = _mm_loadu_si128((const __m128i *)a), bv = _mm_loadu_si128((const __m128i *)b);
    av = operation == 2 ? spu_sf_fast_mul(av, bv) : operation == 1 ? spu_sf_fast_sub(av, bv) : spu_sf_fast_add(av, bv);
    _mm_storeu_si128((__m128i *)out, av);
    const int bad = _mm_movemask_ps(_mm_castsi128_ps(spu_sf_fast_bad(av)));
    if (bad) return -bad;
    return 1;
}
/* (+-a*b) + (+-c) with one rounding. Same return convention as
 * spu_sf_fast_binary. The caller admitted FMA3 (scope == 2). */
static __attribute__((always_inline)) inline int spu_sf_fast_fused(uint32_t *out, const uint32_t *a,
                                                                  const uint32_t *b, const uint32_t *c,
                                                                  uint32_t negate_product, uint32_t negate_c) {
    if (g_spu_sf_simd_scope != 2 || !spu_sf_probe()) return 0;
    __m128i av = _mm_loadu_si128((const __m128i *)a), bv = _mm_loadu_si128((const __m128i *)b),
            cv = _mm_loadu_si128((const __m128i *)c);
    if (negate_c) cv = _mm_xor_si128(cv, _mm_set1_epi32((int)0x80000000u));
    const __m128i r = negate_product ? spu_sf_fast_fnma(av, bv, cv) : spu_sf_fast_fma(av, bv, cv);
    _mm_storeu_si128((__m128i *)out, r);
    const int bad = _mm_movemask_ps(_mm_castsi128_ps(spu_sf_fast_bad(r)));
    if (bad) return -bad;
    return 1;
}
static __attribute__((always_inline)) inline int spu_sf_in_held_spu_mode(void) {
    return g_spu_sf_simd_scope && spu_sf_probe();
}
#else
static inline int spu_sf_fast_binary(uint32_t *out, const uint32_t *a, const uint32_t *b, int operation) {
    (void)out; (void)a; (void)b; (void)operation; return 0;
}
static inline int spu_sf_fast_fused(uint32_t *out, const uint32_t *a, const uint32_t *b, const uint32_t *c,
                                    uint32_t negate_product, uint32_t negate_c) {
    (void)out; (void)a; (void)b; (void)c; (void)negate_product; (void)negate_c; return 0;
}
static inline int spu_sf_in_held_spu_mode(void) {
    return g_spu_sf_simd_scope && spu_sf_csr_is_spu(_mm_getcsr());
}
#endif
#else
#define SPU_SF_X86_SIMD 0
#define SPU_SF_FAST 0
static inline int spu_sf_fast_binary(uint32_t *out,const uint32_t *a,const uint32_t *b,int operation) {
    (void)out;(void)a;(void)b;(void)operation;return 0;
}
static inline int spu_sf_fast_fused(uint32_t *out,const uint32_t *a,const uint32_t *b,
                                    const uint32_t *c,uint32_t negate_product,uint32_t negate_c) {
    (void)out;(void)a;(void)b;(void)c;(void)negate_product;(void)negate_c;return 0;
}
static inline int spu_sf_csr_is_spu(uint32_t csr) { (void)csr; return 0; }
static inline int spu_sf_in_held_spu_mode(void) { return 0; }
static inline uint32_t spu_sf_host_begin(void) { return 0; }
static inline void spu_sf_host_end(uint32_t held) { (void)held; }
static inline int spu_sf_simd_binary(uint32_t *out,const uint32_t *a,
                                     const uint32_t *b,int operation) {
    (void)out;(void)a;(void)b;(void)operation;return 0;
}
#endif
#endif
