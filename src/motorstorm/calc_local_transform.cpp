// Native SSE2/SSSE3 implementation of CalcLocalTransformFromGlobal (0x000737F4).
// Computes L = P^-1 * G for orthonormal parent matrix P (r3) and child matrix G (r4),
// writing L to r5 in exact ppu_vx_madd / ppu_vx_sub IEEE-754 evaluation order.
#ifdef MOTORSTORM_CALC_LOCAL_FIXTURE
#include "native_memory_copy_api.h"
#else
#include "ppu_recomp.h"
#endif
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <emmintrin.h>
#if defined(__SSSE3__)
#include <tmmintrin.h>
#endif
#include <stdexcept>

void game_original_calc_local_transform(ppu_context*);

namespace {

struct State {
    bool enabled = true;
    State() {
        const char* mode = std::getenv("MS_NATIVE_CALC_LOCAL_TRANSFORM");
        if (mode && std::strcmp(mode, "0") && std::strcmp(mode, "1"))
            throw std::runtime_error("MS_NATIVE_CALC_LOCAL_TRANSFORM must be 0 or 1");
        enabled = !mode || std::strcmp(mode, "0") != 0;
        std::fprintf(stderr, "[native-calc-local] enabled=%d\n", enabled ? 1 : 0);
    }
};

State& state() {
    static State value;
    return value;
}

inline std::uint32_t bswap32(std::uint32_t x) {
#if defined(_MSC_VER)
    return _byteswap_ulong(x);
#else
    return __builtin_bswap32(x);
#endif
}

inline __m128i bswap32x4(__m128i x) {
#if defined(__SSSE3__)
    const __m128i mask = _mm_setr_epi8(3, 2, 1, 0, 7, 6, 5, 4, 11, 10, 9, 8, 15, 14, 13, 12);
    return _mm_shuffle_epi8(x, mask);
#else
    x = _mm_or_si128(_mm_slli_epi16(x, 8), _mm_srli_epi16(x, 8));
    return _mm_shufflehi_epi16(_mm_shufflelo_epi16(x, _MM_SHUFFLE(2, 3, 0, 1)), _MM_SHUFFLE(2, 3, 0, 1));
#endif
}

inline __m128 load_be_f4(const std::uint8_t* ptr) {
    return _mm_castsi128_ps(bswap32x4(_mm_loadu_si128(reinterpret_cast<const __m128i*>(ptr))));
}

inline void store_be_f4_with_w(std::uint8_t* ptr, __m128 v, std::uint32_t w_be) {
    const __m128i be = bswap32x4(_mm_castps_si128(v));
    const __m128i mask_xyz = _mm_setr_epi32(-1, -1, -1, 0);
    const __m128i w_lane = _mm_setr_epi32(0, 0, 0, static_cast<int>(w_be));
    _mm_storeu_si128(reinterpret_cast<__m128i*>(ptr), _mm_or_si128(_mm_and_si128(be, mask_xyz), w_lane));
}

bool plain(std::uint32_t ea, std::uint32_t n, bool store) {
    if (ppu_fm_slow || ppu_fm_spin_det) return false;
    if (ppu_vm_size && static_cast<std::uint64_t>(ea) + n > ppu_vm_size) return false;
    if (ea < 0x50000000u && static_cast<std::uint64_t>(ea) + n > 0x45000000u) return false;
#if !PPU_FM4
    if (store && g_spu_coh_armed) {
        for (std::uint64_t line = ea >> PPU_FM_COH_LINE_SHIFT,
                last = (static_cast<std::uint64_t>(ea) + n - 1) >> PPU_FM_COH_LINE_SHIFT;
             line <= last; ++line) {
            if (spu_coh_bitmap_test(static_cast<std::uint32_t>(line << PPU_FM_COH_LINE_SHIFT)))
                return false;
        }
    }
#else
    (void)store;
#endif
    for (std::uint64_t page = ea >> PPU_FM_PAGE_SHIFT,
            last = (static_cast<std::uint64_t>(ea) + n - 1) >> PPU_FM_PAGE_SHIFT;
         page <= last; ++page) {
        if (ppu_fm_kind[page]) return false;
    }
    return true;
}

inline bool non_finite_pair(__m128 a, __m128 b) {
    const __m128i exp_mask = _mm_set1_epi32(0x7F800000);
    const __m128i na = _mm_cmpeq_epi32(_mm_and_si128(_mm_castps_si128(a), exp_mask), exp_mask);
    const __m128i nb = _mm_cmpeq_epi32(_mm_and_si128(_mm_castps_si128(b), exp_mask), exp_mask);
    return _mm_movemask_epi8(_mm_or_si128(na, nb)) != 0;
}

inline __m128 dot3_row(__m128 px, __m128 py, __m128 pz, __m128 v, __m128 zero) {
    const __m128 vx = _mm_shuffle_ps(v, v, _MM_SHUFFLE(0, 0, 0, 0));
    const __m128 vy = _mm_shuffle_ps(v, v, _MM_SHUFFLE(1, 1, 1, 1));
    const __m128 vz = _mm_shuffle_ps(v, v, _MM_SHUFFLE(2, 2, 2, 2));
    __m128 acc = _mm_add_ps(_mm_mul_ps(px, vx), zero);
    acc = _mm_add_ps(_mm_mul_ps(py, vy), acc);
    acc = _mm_add_ps(_mm_mul_ps(pz, vz), acc);
    return acc;
}

} // namespace

void motorstorm_calc_local_transform(ppu_context* ctx) {
    const State& current = state();
    if (!current.enabled) {
        game_original_calc_local_transform(ctx);
        return;
    }
    const std::uint32_t r3 = static_cast<std::uint32_t>(ctx->gpr[3]);
    const std::uint32_t r4 = static_cast<std::uint32_t>(ctx->gpr[4]);
    const std::uint32_t r5 = static_cast<std::uint32_t>(ctx->gpr[5]);
    const std::uint32_t toc_ea = static_cast<std::uint32_t>(ctx->gpr[2] + static_cast<std::int64_t>(-0x710C));
    if (((r3 | r4 | r5) & 0xFu) != 0 ||
        r3 > 0xFFFFFFC0u || r4 > 0xFFFFFFC0u || r5 > 0xFFFFFFC0u || toc_ea > 0xFFFFFFFCu) {
        game_original_calc_local_transform(ctx);
        return;
    }
    const std::uint64_t p_lo = r3, p_hi = static_cast<std::uint64_t>(r3) + 64ull;
    const std::uint64_t g_lo = r4, g_hi = static_cast<std::uint64_t>(r4) + 64ull;
    const std::uint64_t l_lo = r5, l_hi = static_cast<std::uint64_t>(r5) + 64ull;
    if ((l_lo < p_hi && p_lo < l_hi) || (l_lo < g_hi && g_lo < l_hi)) {
        game_original_calc_local_transform(ctx);
        return;
    }
    if (!plain(r3, 64, false) || !plain(r4, 64, false) || !plain(r5, 64, true) || !plain(toc_ea, 4, false)) {
        game_original_calc_local_transform(ctx);
        return;
    }
    vm_cpu_read_sync(toc_ea, 4);
    std::uint32_t const_ptr_be = 0;
    std::memcpy(&const_ptr_be, vm_base + toc_ea, 4);
    const std::uint32_t const_base = bswap32(const_ptr_be) & ~0xFu;
    if (const_base > 0xFFFFFFF0u || !plain(const_base, 16, false)) {
        game_original_calc_local_transform(ctx);
        return;
    }

    vm_cpu_read_sync(r3, 64);
    vm_cpu_read_sync(r4, 64);
    vm_cpu_read_sync(const_base, 16);

    const std::uint8_t* p_mem = vm_base + r3;
    const std::uint8_t* g_mem = vm_base + r4;
    const __m128 p0 = load_be_f4(p_mem + 0x00);
    const __m128 p1 = load_be_f4(p_mem + 0x10);
    const __m128 p2 = load_be_f4(p_mem + 0x20);
    const __m128 p3 = load_be_f4(p_mem + 0x30);
    const __m128 g0 = load_be_f4(g_mem + 0x00);
    const __m128 g1 = load_be_f4(g_mem + 0x10);
    const __m128 g2 = load_be_f4(g_mem + 0x20);
    const __m128 g3 = load_be_f4(g_mem + 0x30);

    if (non_finite_pair(p0, p1) || non_finite_pair(p2, p3) ||
        non_finite_pair(g0, g1) || non_finite_pair(g2, g3)) {
        game_original_calc_local_transform(ctx);
        return;
    }

    const __m128 zero = _mm_setzero_ps();
    const __m128 diff = _mm_sub_ps(g3, p3);

    const __m128 t0 = _mm_unpacklo_ps(p0, p1);
    const __m128 t1 = _mm_unpacklo_ps(p2, zero);
    const __m128 px = _mm_movelh_ps(t0, t1);
    const __m128 py = _mm_movehl_ps(t1, t0);
    const __m128 t2 = _mm_unpackhi_ps(p0, p1);
    const __m128 t3 = _mm_unpackhi_ps(p2, zero);
    const __m128 pz = _mm_movelh_ps(t2, t3);

    const __m128 l0 = dot3_row(px, py, pz, g0, zero);
    const __m128 l1 = dot3_row(px, py, pz, g1, zero);
    const __m128 l2 = dot3_row(px, py, pz, g2, zero);
    const __m128 l3 = dot3_row(px, py, pz, diff, zero);

    std::uint32_t w3_be = 0;
    std::memcpy(&w3_be, vm_base + const_base, 4);

    std::uint8_t* out = vm_base + r5;
    store_be_f4_with_w(out + 0x00, l0, 0u);
    store_be_f4_with_w(out + 0x10, l1, 0u);
    store_be_f4_with_w(out + 0x20, l2, 0u);
    store_be_f4_with_w(out + 0x30, l3, w3_be);
}
