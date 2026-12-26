#include "main_split.h"          /* MS_RENDER_SPLIT: the parts of the render section */
#ifdef MOTORSTORM_BIND_AUTO_FIXTURE
#include "native_bind_auto_api.h"
#else
#include "ppu_recomp.h"
#endif
#include <atomic>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <stdexcept>

/* Slice S2 of the Bind family: renderer::Technique::BindAutoParams (0x007BC040)
 * and the lifted functions it calls: SetParameterValuefc 0x007BADD4,
 * SetVectorAutoParam 0x007BB774, SetMatrixAutoParam 0x007BBB24,
 * SetVertexProgramConstants 0x00C8DE50 with its reserve retry 0x00C8E008,
 * SetFragmentProgramConstant 0x00C7E1FC, and the two veneers 0x007B86AC and
 * 0x007B869C that set the TOC of unit 006.
 *
 * Every guest fact below comes from the lifted tree
 * build/generated/ppu5-mainlift-20261204/ppu/ (read-only input). A comment
 * [003:N] cites line N of ppu_recomp.cpp_003.cpp; [006:N] cites line N of
 * ppu_recomp.cpp_006.cpp.
 *
 * Scalar guest accesses go through the lean gate of the lifted unit
 * (ppu_fm_read*, ppu_fm_write*). The 16-byte vector loads and stores use
 * vm_base, as the lifted lvx and stvx do [003:441301, 441393]. Vector math
 * runs in host SSE2 registers with exact non-FMA rounding matching the lifted
 * helpers [003:111-164]. No dead guest stack frames or callee-save spills are
 * written; guest frames are set only on the slow paths that call a lifted
 * callee or ps3_indirect_call.
 *
 * Lifted callees with side effects stay lifted calls: ReserveFailed
 * 0x00C87D3C, the shader destructor 0x007B868C, the free callback
 * 0x007B85FC, and the fatal reporter 0x00010E94. */

void game_original_bind_auto(ppu_context* ctx);
extern "C" PPU_THREAD_LOCAL void (*g_trampoline_fn)(void*);
extern "C" void ps3_indirect_call(ppu_context* ctx);

#ifdef MOTORSTORM_BIND_AUTO_FIXTURE
#define BIND_AUTO_TRACE(id, ...)                                                              \
    do {                                                                                      \
        if (g_bind_auto_trace_on) {                                                           \
            const std::uint64_t bind_auto_args[] = {__VA_ARGS__};                             \
            bind_auto_trace((id), ctx, bind_auto_args,                                        \
                            static_cast<int>(sizeof(bind_auto_args) / sizeof(bind_auto_args[0]))); \
        }                                                                                     \
    } while (0)
#define BIND_AUTO_TRACE_WORDS(id, words, ...)                                                 \
    do {                                                                                      \
        if (g_bind_auto_trace_on) {                                                           \
            const std::uint64_t bind_auto_args[] = {__VA_ARGS__};                             \
            bind_auto_trace((id), ctx, bind_auto_args,                                        \
                            static_cast<int>(sizeof(bind_auto_args) / sizeof(bind_auto_args[0])), \
                            (words));                                                         \
        }                                                                                     \
    } while (0)
#else
#define BIND_AUTO_TRACE(...) ((void)0)
#define BIND_AUTO_TRACE_WORDS(...) ((void)0)
#endif

#if !defined(PPU_VX_SCALAR) && (defined(__SSE2__) || defined(_M_X64) || defined(_M_AMD64))
#include <emmintrin.h>
#if defined(__FMA__)
#include <immintrin.h>
#endif
#define BIND_AUTO_VX_SSE 1
#else
#define BIND_AUTO_VX_SSE 0
#endif

namespace {

using std::int32_t;
using std::int64_t;
using std::uint8_t;
using std::uint16_t;
using std::uint32_t;
using std::uint64_t;

/* ------------------------------------------------------------------ */
/* Byte-swap, rotate and vector helpers matching unit 003.             */
/* ------------------------------------------------------------------ */

inline uint32_t ppu_vbswap32(uint32_t x) {
    return (x >> 24) | ((x >> 8) & 0xFF00u) | ((x << 8) & 0xFF0000u) | (x << 24);
}

inline uint32_t rotl32(uint32_t v, int sh) {
    return (v << sh) | (v >> (32 - sh));
}

inline uint64_t ppc_rotl64(uint64_t v, int n) {
    n &= 63;
    return n ? ((v << n) | (v >> (64 - n))) : v;
}
inline uint64_t ppc_mask64(int mb, int me) {
    uint64_t mask;
    if (mb <= me) {
        mask = (mb == 0) ? ~0ULL : (~0ULL >> mb);
        mask &= (me == 63) ? ~0ULL : (~0ULL << (63 - me));
    } else {
        mask = (~0ULL >> mb) | (~0ULL << (63 - me));
    }
    return mask;
}
inline uint64_t ppc_rldicl(uint64_t rs, int sh, int mb) {
    return ppc_rotl64(rs, sh) & ppc_mask64(mb, 63);
}
inline uint64_t ppc_rldic(uint64_t rs, int sh, int mb) {
    int me = 63 - sh;
    return ppc_rotl64(rs, sh) & ppc_mask64(mb, me);
}
inline int64_t ppc_sraw(uint32_t* xer, int32_t rs, int n) {
    int sh = n & 0x3F;
    uint32_t so = (sh == 0) ? 0u : ((sh >= 32) ? (uint32_t)rs : ((uint32_t)rs & (((uint32_t)1u << sh) - 1u)));
    uint32_t ca = (rs < 0 && so != 0u) ? 1u : 0u;
    *xer = (*xer & ~(1u << 29)) | (ca << 29);
    return (int64_t)((sh >= 32) ? (rs >> 31) : (rs >> sh));
}
inline double ppu_frsp(double b) {
    if (b != b) return b;
    return (double)(float)b;
}

inline void set_cr_signed(ppu_context* ctx, int shift, int64_t a, int64_t b) {
    const uint32_t v = (a < b) ? 8u : (a > b) ? 4u : 2u;
    ctx->cr = (ctx->cr & ~(0xFu << shift)) | (v << shift);
}
inline void set_cr_unsigned(ppu_context* ctx, int shift, uint64_t a, uint64_t b) {
    const uint32_t v = (a < b) ? 8u : (a > b) ? 4u : 2u;
    ctx->cr = (ctx->cr & ~(0xFu << shift)) | (v << shift);
}

/* Host 4-lane float vector. Every arithmetic operation has the rounding of the lifted
 * helpers ppu_vx_* of the console float lift: vmaddfp and vnmsubfp are fused (one
 * rounding), with FMA3 under __FMA__ and with fmaf per lane otherwise; a NaN result of
 * vnmsubfp is not negated. */
#if BIND_AUTO_VX_SSE
struct Vec4 {
    __m128 v;

    static inline Vec4 zero() { return Vec4{_mm_setzero_ps()}; }
    static inline Vec4 one() { return Vec4{_mm_set1_ps(1.0f)}; }
    static inline Vec4 from_be(const ppu_vr& raw) {
        __m128i x = _mm_loadu_si128((const __m128i*)&raw);
        x = _mm_or_si128(_mm_slli_epi16(x, 8), _mm_srli_epi16(x, 8));
        x = _mm_shufflehi_epi16(_mm_shufflelo_epi16(x, _MM_SHUFFLE(2, 3, 0, 1)), _MM_SHUFFLE(2, 3, 0, 1));
        return Vec4{_mm_castsi128_ps(x)};
    }
    inline void to_be(ppu_vr& raw) const {
        __m128i x = _mm_castps_si128(v);
        x = _mm_or_si128(_mm_slli_epi16(x, 8), _mm_srli_epi16(x, 8));
        x = _mm_shufflehi_epi16(_mm_shufflelo_epi16(x, _MM_SHUFFLE(2, 3, 0, 1)), _MM_SHUFFLE(2, 3, 0, 1));
        _mm_storeu_si128((__m128i*)&raw, x);
    }
    inline void to_words(uint32_t out[4]) const {
        _mm_storeu_ps((float*)out, v);
    }
    static inline Vec4 add(Vec4 a, Vec4 b) { return Vec4{_mm_add_ps(a.v, b.v)}; }
    static inline Vec4 sub(Vec4 a, Vec4 b) { return Vec4{_mm_sub_ps(a.v, b.v)}; }
#if defined(__FMA__)
    static inline Vec4 madd(Vec4 a, Vec4 b, Vec4 c) { return Vec4{_mm_fmadd_ps(a.v, c.v, b.v)}; }
    static inline Vec4 nmsub(Vec4 a, Vec4 b, Vec4 c) {
        const __m128 r = _mm_fmsub_ps(a.v, c.v, b.v);
        const __m128 nan = _mm_cmpunord_ps(r, r);
        const __m128 neg = _mm_xor_ps(r, _mm_set1_ps(-0.0f));
        return Vec4{_mm_or_ps(_mm_and_ps(nan, r), _mm_andnot_ps(nan, neg))};
    }
#else
    static inline Vec4 madd(Vec4 a, Vec4 b, Vec4 c) {
        float x[4], y[4], z[4], r[4];
        _mm_storeu_ps(x, a.v); _mm_storeu_ps(y, b.v); _mm_storeu_ps(z, c.v);
        for (int i = 0; i < 4; i++) r[i] = fmaf(x[i], z[i], y[i]);
        return Vec4{_mm_loadu_ps(r)};
    }
    static inline Vec4 nmsub(Vec4 a, Vec4 b, Vec4 c) {
        float x[4], y[4], z[4], r[4];
        _mm_storeu_ps(x, a.v); _mm_storeu_ps(y, b.v); _mm_storeu_ps(z, c.v);
        for (int i = 0; i < 4; i++) { const float t = fmaf(x[i], z[i], -y[i]); r[i] = (t != t) ? t : -t; }
        return Vec4{_mm_loadu_ps(r)};
    }
#endif
    static inline Vec4 recip(Vec4 a) { return Vec4{_mm_div_ps(_mm_set1_ps(1.0f), a.v)}; }
    template <int L>
    static inline Vec4 splat(Vec4 a) { return Vec4{_mm_shuffle_ps(a.v, a.v, _MM_SHUFFLE(L, L, L, L))}; }
    static inline Vec4 unpacklo(Vec4 a, Vec4 b) { return Vec4{_mm_unpacklo_ps(a.v, b.v)}; }
    static inline Vec4 unpackhi(Vec4 a, Vec4 b) { return Vec4{_mm_unpackhi_ps(a.v, b.v)}; }
    /* TOC permute masks of SetMatrixAutoParam [003:441298-441326]. */
    static inline Vec4 perm_even(Vec4 a, Vec4 b) {
        const __m128 t = _mm_shuffle_ps(a.v, b.v, _MM_SHUFFLE(2, 0, 2, 0));
        return Vec4{_mm_shuffle_ps(t, t, _MM_SHUFFLE(3, 1, 2, 0))};
    }
    static inline Vec4 perm_odd(Vec4 a, Vec4 b) {
        const __m128 t = _mm_shuffle_ps(a.v, b.v, _MM_SHUFFLE(3, 1, 3, 1));
        return Vec4{_mm_shuffle_ps(t, t, _MM_SHUFFLE(3, 1, 2, 0))};
    }
    static inline Vec4 perm_hi(Vec4 a, Vec4 b) { return Vec4{_mm_movehl_ps(b.v, a.v)}; }
    static inline Vec4 perm_lo(Vec4 a, Vec4 b) { return Vec4{_mm_movelh_ps(a.v, b.v)}; }
    static inline Vec4 perm_swap(Vec4 a) { return Vec4{_mm_shuffle_ps(a.v, a.v, _MM_SHUFFLE(2, 3, 0, 1))}; }
    static inline Vec4 slide8(Vec4 a) { return Vec4{_mm_shuffle_ps(a.v, a.v, _MM_SHUFFLE(1, 0, 3, 2))}; }
    static inline Vec4 zero_lane3(Vec4 a) {
        const __m128i m = _mm_setr_epi32(-1, -1, -1, 0);
        return Vec4{_mm_and_ps(a.v, _mm_castsi128_ps(m))};
    }
    static inline void transpose4(Vec4& r0, Vec4& r1, Vec4& r2, Vec4& r3) {
        _MM_TRANSPOSE4_PS(r0.v, r1.v, r2.v, r3.v);
    }
};
#else
struct Vec4 {
    float f[4];

    static inline Vec4 zero() { return Vec4{{0.0f, 0.0f, 0.0f, 0.0f}}; }
    static inline Vec4 one() { return Vec4{{1.0f, 1.0f, 1.0f, 1.0f}}; }
    static inline Vec4 from_be(const ppu_vr& raw) {
        Vec4 out;
        for (int i = 0; i < 4; ++i) {
            uint32_t b;
            memcpy(&b, raw.b + i * 4, 4);
            b = ppu_vbswap32(b);
            memcpy(&out.f[i], &b, 4);
        }
        return out;
    }
    inline void to_be(ppu_vr& raw) const {
        for (int i = 0; i < 4; ++i) {
            uint32_t b;
            memcpy(&b, &f[i], 4);
            b = ppu_vbswap32(b);
            memcpy(raw.b + i * 4, &b, 4);
        }
    }
    inline void to_words(uint32_t out[4]) const { memcpy(out, f, 16); }
    static inline Vec4 add(Vec4 a, Vec4 b) {
        return Vec4{{a.f[0] + b.f[0], a.f[1] + b.f[1], a.f[2] + b.f[2], a.f[3] + b.f[3]}};
    }
    static inline Vec4 sub(Vec4 a, Vec4 b) {
        return Vec4{{a.f[0] - b.f[0], a.f[1] - b.f[1], a.f[2] - b.f[2], a.f[3] - b.f[3]}};
    }
    static inline Vec4 madd(Vec4 a, Vec4 b, Vec4 c) {
        return Vec4{{fmaf(a.f[0], c.f[0], b.f[0]), fmaf(a.f[1], c.f[1], b.f[1]),
                     fmaf(a.f[2], c.f[2], b.f[2]), fmaf(a.f[3], c.f[3], b.f[3])}};
    }
    static inline Vec4 nmsub(Vec4 a, Vec4 b, Vec4 c) {
        Vec4 r;
        for (int i = 0; i < 4; i++) { const float t = fmaf(a.f[i], c.f[i], -b.f[i]); r.f[i] = (t != t) ? t : -t; }
        return r;
    }
    static inline Vec4 recip(Vec4 a) {
        return Vec4{{1.0f / a.f[0], 1.0f / a.f[1], 1.0f / a.f[2], 1.0f / a.f[3]}};
    }
    template <int L>
    static inline Vec4 splat(Vec4 a) { return Vec4{{a.f[L], a.f[L], a.f[L], a.f[L]}}; }
    static inline Vec4 unpacklo(Vec4 a, Vec4 b) { return Vec4{{a.f[0], b.f[0], a.f[1], b.f[1]}}; }
    static inline Vec4 unpackhi(Vec4 a, Vec4 b) { return Vec4{{a.f[2], b.f[2], a.f[3], b.f[3]}}; }
    static inline Vec4 perm_even(Vec4 a, Vec4 b) { return Vec4{{a.f[0], b.f[0], a.f[2], b.f[2]}}; }
    static inline Vec4 perm_odd(Vec4 a, Vec4 b) { return Vec4{{a.f[1], b.f[1], a.f[3], b.f[3]}}; }
    static inline Vec4 perm_hi(Vec4 a, Vec4 b) { return Vec4{{a.f[2], a.f[3], b.f[2], b.f[3]}}; }
    static inline Vec4 perm_lo(Vec4 a, Vec4 b) { return Vec4{{a.f[0], a.f[1], b.f[0], b.f[1]}}; }
    static inline Vec4 perm_swap(Vec4 a) { return Vec4{{a.f[1], a.f[0], a.f[3], a.f[2]}}; }
    static inline Vec4 slide8(Vec4 a) { return Vec4{{a.f[2], a.f[3], a.f[0], a.f[1]}}; }
    static inline Vec4 zero_lane3(Vec4 a) { return Vec4{{a.f[0], a.f[1], a.f[2], 0.0f}}; }
    static inline void transpose4(Vec4& r0, Vec4& r1, Vec4& r2, Vec4& r3) {
        const Vec4 t0 = unpacklo(r0, r2), t1 = unpacklo(r1, r3);
        const Vec4 t2 = unpackhi(r0, r2), t3 = unpackhi(r1, r3);
        r0 = unpacklo(t0, t1);
        r1 = unpackhi(t0, t1);
        r2 = unpacklo(t2, t3);
        r3 = unpackhi(t2, t3);
    }
};
#endif

template <class A>
inline Vec4 vload_vec(A& a, uint64_t ea) {
    ppu_vr raw;
    a.vload(raw, ea);
    return Vec4::from_be(raw);
}
template <class A>
inline void vstore_vec(A& a, Vec4 x, uint64_t ea) {
    ppu_vr raw;
    x.to_be(raw);
    a.vstore(raw, ea);
}

/* ------------------------------------------------------------------ */
/* Access policies.                                                    */
/* ------------------------------------------------------------------ */

/* Native mode: the lean gate for scalar accesses, vm_base for vectors. */
struct Native {
    static constexpr bool stops() { return false; }
    static constexpr bool refused() { return false; }
    uint8_t r8(uint64_t a) const { return ppu_fm_read8(a); }
    uint16_t r16(uint64_t a) const { return ppu_fm_read16(a); }
    uint32_t r32(uint64_t a) const { return ppu_fm_read32(a); }
    uint64_t r64(uint64_t a) const { return ppu_fm_read64(a); }
    void w8(uint64_t a, uint8_t v) const { ppu_fm_write8(a, v); }
    void w16(uint64_t a, uint16_t v) const { ppu_fm_write16(a, v); }
    void w32(uint64_t a, uint32_t v) const { ppu_fm_write32(a, v); }
    void w64(uint64_t a, uint64_t v) const { ppu_fm_write64(a, v); }
    void vload(ppu_vr& d, uint64_t ea) const {
        memcpy(&d, vm_base + (uint32_t)(ea & ~0xFULL), 16);
    }
    void vstore(const ppu_vr& s, uint64_t ea) const {
        memcpy(vm_base + (uint32_t)(ea & ~0xFULL), &s, 16);
    }
    /* The output set of the lifted operation. Native mode keeps no set. */
    void out(uint64_t, std::size_t) const {}
};

/* Memory policy of the shadow. A page is isolated only when the native run
 * and the lifted body read and write it as plain memory. Refused: the null
 * and MMIO ranges, pages past the end of the VM, the LV1 alias window, the
 * page of the GCM ref-poll word, pages of a read-sync range, and pages with
 * an armed coherence line. The slow route bits of a page stay allowed: the
 * out-of-line gate takes the lean body for them. */
bool plain_page(uint32_t base) {
    if (base < 0x10000u || base >= 0xE0000000u) return false;
    if (ppu_vm_size && (uint64_t)base + 0x1000u > ppu_vm_size) return false;
    if (base >= PPU_FM_ALIAS_LO && base < PPU_FM_ALIAS_HI) return false;
    if (base == ((ppu_hle_inject_base + 0x2008u) & ~0xFFFu)) return false;
    const uint32_t page = base >> 12;
#if PPU_FM4
    if (ppu_fm_kind[page] & (PPU_FM_K_SYNC | PPU_FM_K_ALIAS)) return false;
#endif
    if (vm_read_sync_any && vm_read_sync_page(page)) return false;
    if (g_spu_coh_armed)
        for (uint32_t off = 0; off < 0x1000u; off += 1u << PPU_FM_COH_LINE_SHIFT)
            if (spu_coh_bitmap_test(base + off)) return false;
    return true;
}

/* A raw 4-byte read of a plain page. False when the policy refuses the page. */
bool plain_read32(uint32_t address, uint32_t& value) {
    if (!plain_page(address & ~0xFFFu)) return false;
    memcpy(&value, vm_base + address, 4);
    value = ppu_vbswap32(value);
    return true;
}

/* Shadow mode. The native run reads the guest memory and keeps the bytes of
 * its write set in page copies, so the guest memory keeps the entry state
 * until the comparison ends. Each page keeps the first value of every byte
 * the run read (`first`) and the value of every byte the run wrote
 * (`value`). A byte of the read set that was not written keeps its first
 * value in `value` as well.
 *
 * The output set is the set of bytes that the lifted operation owns. The
 * adapter declares it at the sites of the lifted stores, in statements that
 * are separate from the native stores. A missing native store stays in the
 * output set. `first` holds the entry value of a declared byte. */
struct Shadow : Native {
    static constexpr bool stops() { return true; }
    static constexpr uint32_t page_size = 0x1000;
    static constexpr std::size_t capacity = 64;
    struct Page {
        uint32_t number;
        uint8_t value[page_size];
        uint8_t first[page_size];
        uint8_t read[page_size / 8];
        uint8_t written[page_size / 8];
        uint8_t output[page_size / 8];
    };
    static Page* storage() {
        static thread_local Page pages[capacity];
        return pages;
    }
    /* The command buffer window of the call: [put, min(limit, put + 0x10000)). */
    static constexpr uint32_t window_max = 0x10000;
    Page* pages;
    std::size_t count;
    mutable std::size_t last;
    bool aborted;
    uint32_t put;
    uint32_t limit;

    Shadow() : pages(storage()), count(0), last(0), aborted(false), put(0), limit(0) {}
    /* True after a refused access. The caller must stop before it uses a
     * refused value. */
    bool refused() const { return aborted; }

    /* Entry refusal and the command buffer window [003:440343, 006:86500, 86502]. */
    bool begin(uint64_t toc) {
        if (ppu_fm_slow != 0) return false;
        uint32_t cmd, new_limit, new_put;
        if (plain_read32((uint32_t)toc + 0x6268, cmd) && cmd != 0 && plain_read32(cmd + 4, new_limit) &&
            plain_read32(cmd + 8, new_put) && new_put <= new_limit) {
            put = new_put;
            limit = new_limit;
        }
        return true;
    }

    Page* find(uint32_t number) const {
        if (count && pages[last].number == number) return &pages[last];
        for (std::size_t i = 0; i < count; ++i)
            if (pages[i].number == number) {
                last = i;
                return &pages[i];
            }
        return nullptr;
    }
    /* The page of an access. The first access of a page applies the memory
     * policy. A write past the window of the command buffer stops the run. */
    Page* touch(uint64_t address, bool write) {
        const uint32_t ea = (uint32_t)address;
        if (write && put <= ea && ea < limit && ea - put >= window_max) {
            aborted = true;
            return nullptr;
        }
        Page* page = find(ea >> 12);
        if (!page) {
            if (count == capacity || !plain_page(ea & ~(page_size - 1u))) {
                aborted = true;
                return nullptr;
            }
            page = &pages[count++];
            last = count - 1;
            page->number = ea >> 12;
            memset(page->read, 0, sizeof(page->read));
            memset(page->written, 0, sizeof(page->written));
            memset(page->output, 0, sizeof(page->output));
         }
         return page;
     }
    /* Guest pages hold big-endian bytes, matching vm_base and ppu_fastmem.h.
     * Scalars are in host byte order. */
    uint8_t r8(uint64_t a) {
        Page* page = touch(a, false);
        if (!page) return 0;
        const uint32_t off = (uint32_t)a & (page_size - 1);
        const uint8_t bit = static_cast<uint8_t>(1u << (off & 7));
        if (!(page->read[off >> 3] & bit)) {
            page->first[off] = vm_base[(uint32_t)a];
            page->read[off >> 3] |= bit;
            if (!(page->written[off >> 3] & bit)) page->value[off] = page->first[off];
        }
        return page->value[off];
    }
    uint16_t r16(uint64_t a) { return static_cast<uint16_t>((static_cast<uint16_t>(r8(a)) << 8) | r8(a + 1)); }
    uint32_t r32(uint64_t a) { return (static_cast<uint32_t>(r16(a)) << 16) | r16(a + 2); }
    uint64_t r64(uint64_t a) { return (static_cast<uint64_t>(r32(a)) << 32) | r32(a + 4); }
    void w8(uint64_t a, uint8_t v) {
        Page* page = touch(a, true);
        if (!page) return;
        const uint32_t off = (uint32_t)a & (page_size - 1);
        page->value[off] = v;
        page->written[off >> 3] |= static_cast<uint8_t>(1u << (off & 7));
    }
    void w16(uint64_t a, uint16_t v) {
        w8(a, static_cast<uint8_t>(v >> 8));
        w8(a + 1, static_cast<uint8_t>(v));
    }
    void w32(uint64_t a, uint32_t v) {
        w16(a, static_cast<uint16_t>(v >> 16));
        w16(a + 2, static_cast<uint16_t>(v));
    }
    void w64(uint64_t a, uint64_t v) {
        w32(a, static_cast<uint32_t>(v >> 32));
        w32(a + 4, static_cast<uint32_t>(v));
    }
    void vload(ppu_vr& d, uint64_t ea) {
        uint8_t* out = reinterpret_cast<uint8_t*>(&d);
        const uint64_t address = ea & ~0xFULL;
        for (int i = 0; i < 16; ++i) out[i] = r8(address + static_cast<unsigned>(i));
    }
    void vstore(const ppu_vr& s, uint64_t ea) {
        const uint8_t* in = reinterpret_cast<const uint8_t*>(&s);
        const uint64_t address = ea & ~0xFULL;
        for (int i = 0; i < 16; ++i) w8(address + static_cast<unsigned>(i), in[i]);
    }
    /* Declares that the lifted operation owns `length` bytes from `address`.
     * The guest memory is at the entry state, so the byte keeps its entry
     * value. A refused page stops the run. */
    void out(uint64_t address, std::size_t length) {
        while (length) {
            Page* page = touch(address, false);
            if (!page) return;
            const uint32_t off = (uint32_t)address & (page_size - 1);
            const std::size_t room = page_size - off;
            const std::size_t chunk = length < room ? length : room;
            const uint32_t base = page->number << 12;
            for (std::size_t i = 0; i < chunk; ++i) {
                const uint32_t pos = off + (uint32_t)i;
                const uint8_t bit = static_cast<uint8_t>(1u << (pos & 7));
                if (!((page->read[pos >> 3] | page->output[pos >> 3]) & bit))
                    page->first[pos] = vm_base[base + pos];
                page->output[pos >> 3] |= bit;
            }
            address += chunk;
            length -= chunk;
        }
    }
    /* The first byte of the read set that no longer has its first-read value.
     * `after_lifted` leaves out the output set: the lifted body owns it.
     * Selection never reads `written`, so a missing native store cannot hide
     * as an unstable input. False when the read set is stable. */
    bool changed(bool after_lifted, uint64_t& address, uint8_t& first, uint8_t& live) const {
        for (std::size_t i = 0; i < count; ++i) {
            const Page& page = pages[i];
            const uint32_t base = page.number << 12;
            for (uint32_t b = 0; b < page_size / 8; ++b) {
                if (!page.read[b]) continue;
                for (uint32_t k = 0; k < 8; ++k) {
                    if (!(page.read[b] & (1u << k))) continue;
                    if (after_lifted && (page.output[b] & (1u << k))) continue;
                    const uint32_t off = 8 * b + k;
                    if (page.first[off] != vm_base[base + off]) {
                        address = base + off;
                        first = page.first[off];
                        live = vm_base[base + off];
                        return true;
                    }
                }
            }
        }
        return false;
    }
};

/* [003:311-317] Drain of the pending trampolines after a lifted callee. */
void drain(ppu_context* ctx) {
    while (g_trampoline_fn) {
        void (*next)(void*) = g_trampoline_fn;
        g_trampoline_fn = 0;
        next((void*)ctx);
    }
}

/* The TOC distance from unit 003 to unit 006: the add of the two veneers
 * [006:497421]. */
constexpr uint64_t unit6_toc = (uint64_t)(int64_t)(int32_t)(0x1u << 16) + (uint64_t)(int64_t)(-1432);

/* Active lifted frame chain held on the host stack. Fast paths write no dead
 * guest frames; materialize_frames spills every active frame, saved state,
 * live local payload, and veneer TOC slot before any lifted call-out. */
struct Frame {
    enum Kind : std::uint8_t {
        bind_auto_k,
        set_vector_k,
        set_matrix_k,
        set_parameter_k,
        reserve_retry_k,
        set_fragment_k
    };
    const Frame* parent = nullptr;
    Kind kind = bind_auto_k;
    uint64_t r1 = 0;
    uint64_t r1_entry = 0;
    uint64_t lr_entry = 0;
    uint64_t toc = 0;
    uint64_t r29 = 0;
    uint64_t r30 = 0;
    uint64_t r31 = 0;
    uint64_t out_r29 = 0;
    uint64_t out_r30 = 0;
    uint64_t out_r31 = 0;
    uint32_t cr_entry = 0;
    uint32_t stage = 0;
    uint32_t index = 0;
    uint32_t extra = 0;
    bool has_toc_slot = false;
    const uint32_t* words = nullptr;
    uint64_t words_ea = 0;
    uint32_t word_count = 0;
    bool has_time = false;
    int64_t time64 = 0;
    uint32_t time_f32 = 0;
    uint64_t rr_cmd = 0;
    uint64_t rr_index = 0;
    uint64_t rr_count = 0;
    uint64_t rr_values = 0;
};

/* The r6 data of SetParameterValuefc. Lifted stores each 16-byte block with
 * one vector store [003:441070, 441592-441595]. The words are in host order. */
template <class A>
void store_words(A& a, const Frame* f) {
    for (uint32_t i = 0; i < f->word_count; i += 4) {
        ppu_vr raw;
        for (int k = 0; k < 4; ++k) raw.w[k] = ppu_vbswap32(f->words[i + k]);
        a.vstore(raw, f->words_ea + 4u * i);
    }
}

template <class A>
void materialize_frames(A& a, const ppu_context* ctx, const Frame* f) {
    if (!f) return;
    if (f->parent) materialize_frames(a, ctx, f->parent);
    switch (f->kind) {
    case Frame::bind_auto_k:
        a.w64(f->r1, f->r1_entry);                                          /* [003:441605] */
        a.w64(f->r1 + 0x98, f->r29);                                        /* [003:441610] */
        a.w64(f->r1 + 0xA0, f->r30);                                        /* [003:441607] */
        a.w64(f->r1 + 0xA8, f->r31);                                        /* [003:441613] */
        a.w64(f->r1_entry + 0x10, f->lr_entry);                             /* [003:441608] */
        if (f->has_time) {
            a.w64(f->r1 + 0x80, static_cast<uint64_t>(f->time64));          /* [003:441922] */
            a.w32(f->r1 + 0x70, f->time_f32);                               /* [003:441926] */
        }
        break;
    case Frame::set_vector_k:
        a.w64(f->r1, f->r1_entry);                                          /* [003:441008] */
        a.w64(f->r1_entry + 0x10, f->lr_entry);                             /* [003:441010] */
        if (f->words) store_words(a, f);                                    /* [003:441070, 441105] */
        break;
    case Frame::set_matrix_k:
        a.w64(f->r1, f->r1_entry);                                          /* [003:441264] */
        a.vstore(ctx->vr[31], f->r1 + 0xC0);                                /* [003:441265] */
        a.w64(f->r1_entry + 0x10, f->lr_entry);                             /* [003:441268] */
        if (f->words) store_words(a, f);                                    /* [003:441393-441398, 441431-441436, 441592-441595] */
        break;
    case Frame::set_parameter_k:
        a.w64(f->r1, f->r1_entry);                                          /* [003:440310] */
        a.w32(f->r1 + 0x70, f->stage);                                      /* [003:440326] */
        a.w32(f->r1 + 0x74, f->index);                                      /* [003:440323] */
        a.w32(f->r1 + 0x78, f->extra);                                      /* [003:440325] */
        a.w64(f->r1 + 0x88, f->r29);                                        /* [003:440314] */
        a.w64(f->r1 + 0x90, f->r30);                                        /* [003:440315] */
        a.w64(f->r1 + 0x98, f->r31);                                        /* [003:440312] */
        a.w32(f->r1_entry + 0x08, f->cr_entry);                             /* [003:440317] */
        a.w64(f->r1_entry + 0x10, f->lr_entry);                             /* [003:440319] */
        if (f->has_toc_slot) a.w64(f->r1 + 0x28, f->toc);                   /* [006:497360, 497419] */
        break;
    case Frame::reserve_retry_k:
        a.w64(f->r1, f->r1_entry);                                          /* [006:518261] */
        a.w64(f->r1 + 0x60, f->rr_values);                                  /* [006:518265] */
        a.w64(f->r1 + 0x68, f->rr_count);                                   /* [006:518264] */
        a.w64(f->r1 + 0x70, f->rr_index);                                   /* [006:518263] */
        a.w64(f->r1 + 0x78, f->rr_cmd);                                     /* [006:518262] */
        a.w64(f->r1_entry + 0x10, f->lr_entry);                             /* [006:518267] */
        break;
    case Frame::set_fragment_k:
        a.w64(f->r1, f->r1_entry);                                          /* [006:67970] */
        for (int i = 0; i < 8; ++i)
            a.w64(f->r1 + 0x78 + static_cast<uint64_t>(i) * 8, ctx->gpr[21 + i]);
        a.w64(f->r1 + 0xB8, f->r29);                                        /* [006:67972] */
        a.w64(f->r1 + 0xC0, f->r30);                                        /* [006:67977] */
        a.w64(f->r1 + 0xC8, f->r31);                                        /* [006:67998] */
        a.w64(f->r1_entry + 0x10, f->lr_entry);                             /* [006:67974] */
        break;
    }
}

/* A lifted callee with side effects. Materializes the active guest frame
 * chain, sets the exact guest stack pointer, TOC, LR, r3 and r4 of the lifted
 * call site, and restores r1, r2 and LR on return. Shadow mode stops before
 * the call so the lifted body sees the original state. */
template <class A>
bool call_lifted(A& a, ppu_context* ctx, const Frame* frame, uint64_t r1_callee, uint64_t toc_callee,
                 void (*callee)(ppu_context*), uint64_t r3, uint64_t r4, uint64_t link) {
    if (A::stops()) return false;
    materialize_frames(a, ctx, frame);
    const uint64_t saved_r1 = ctx->gpr[1];
    const uint64_t saved_r2 = ctx->gpr[2];
    const uint64_t saved_lr = ctx->lr;
    ctx->gpr[1] = r1_callee;
    ctx->gpr[2] = toc_callee;
    ctx->gpr[3] = r3;
    ctx->gpr[4] = r4;
    ctx->lr = link;
    callee(ctx);
    drain(ctx);
    ctx->gpr[1] = saved_r1;
    ctx->gpr[2] = saved_r2;
    ctx->lr = saved_lr;
    return true;
}

/* ------------------------------------------------------------------ */
/* SetVertexProgramConstants 0x00C8DE50 and its reserve retry           */
/* 0x00C8E008.                                                         */
/* ------------------------------------------------------------------ */

/* Entry registers of the lifted call [003:440347, 006:497419-497422]: r3 cmd,
 * r4 index, r5 count, r6 values, r11 = stage [003:440320]. When `host_words`
 * is non-null, the caller already computed the host-endian constant words in
 * registers and passes them without a guest stack round-trip. */
template <class A>
bool upload_vertex_constants(A& a, ppu_context* ctx, const Frame* parent, uint64_t r1, uint64_t toc,
                             uint64_t lr_entry, uint64_t cmd, uint64_t& index, uint32_t count,
                             uint64_t values, const uint32_t* host_words, uint32_t r11_low3);

/* The lifted function leaves r4 = index + 8 * (count >> 3), or the entry
 * index when the reserve fails [006:86577, 86627]. SetParameterValuefc then
 * passes that r4 to the destructor and the free callback [003:440369-440374]. */
template <class A>
bool set_vertex_constants(A& a, ppu_context* ctx, const Frame* parent, uint64_t r1, uint64_t toc,
                          uint64_t lr_entry, uint64_t cmd, uint64_t index, uint32_t count,
                          uint64_t values, const uint32_t* host_words, uint32_t r11_low3) {
    const bool done = upload_vertex_constants(a, ctx, parent, r1, toc, lr_entry, cmd, index, count, values,
                                              host_words, r11_low3);
    ctx->gpr[4] = index;
    return done;
}

template <class A>
bool upload_vertex_constants(A& a, ppu_context* ctx, const Frame* parent, uint64_t r1, uint64_t toc,
                             uint64_t lr_entry, uint64_t cmd, uint64_t& index, uint32_t count,
                             uint64_t values, const uint32_t* host_words, uint32_t r11_low3) {
    uint64_t cur = 0;
    uint32_t full = 0;
    uint32_t tail = 0;
    for (;;) {
        BIND_AUTO_TRACE_WORDS(4, host_words, r1, lr_entry, cmd, index, count, values, r11_low3);
        const uint32_t limit = a.r32(cmd + 4);                              /* [006:86500] */
        full = count >> 3;                                                  /* [006:86501] */
        set_cr_signed(ctx, 28, (int64_t)(uint64_t)full, 0);                 /* CR7 [006:86509] */
        cur = a.r32(cmd + 8);                                               /* [006:86502] */
        const uint32_t r11_32 = (count & ~7u) | (r11_low3 & 7u);            /* [006:86503] */
        tail = (count & 7u) << 20;                                          /* [006:86505] */
        const uint64_t needed = (uint64_t)(count << 4) + 8 + cur + r11_32;  /* [006:86499, 86504, 86506, 86508] */
        if ((uint32_t)needed > limit) {
            /* Reserve retry 0x00C8E008 [006:518261-518282]. */
            Frame rr;
            rr.parent = parent;
            rr.kind = Frame::reserve_retry_k;
            rr.r1 = r1 - 0x80;
            rr.r1_entry = r1;
            rr.lr_entry = lr_entry;
            rr.rr_cmd = cmd;
            rr.rr_index = index;
            rr.rr_count = count;
            rr.rr_values = values;
            if (!call_lifted(a, ctx, &rr, rr.r1, toc, func_00C87D3C, cmd,
                             ppc_rldicl(needed - cur, 62, 2), 0x00C8E030))
                return false;
            if (ctx->gpr[3] != 0) return true;                              /* [006:518272, 518280] */
            r11_low3 = (uint32_t)ctx->gpr[11] & 7u;
            continue;                                                       /* [006:518280] */
        }
        break;
    }
    a.out(cmd + 8, 4);                                                      /* [006:86589, 86610] */
    uint64_t from = values;
    const uint32_t* hp = host_words;
    for (uint32_t n = full; n; --n) {                                       /* [006:86507, 86512, 86585] */
        a.w32(cur, 0x00840000u | 0x1EFCu);                                  /* [006:86515, 86518, 86520] */
        a.w32(cur + 4, (uint32_t)index);                                    /* [006:86521] */
        for (int group = 0; group < 8; ++group) {                           /* [006:86514-86583] */
            const uint64_t dst = cur + 8 + (uint64_t)group * 0x10;
            uint32_t w0, w1, w2, w3;
            if (hp) {
                w0 = hp[0]; w1 = hp[1]; w2 = hp[2]; w3 = hp[3];
                hp += 4;
            } else {
                const uint64_t src = from + (uint64_t)group * 0x10;
                w0 = a.r32(src); w1 = a.r32(src + 4); w2 = a.r32(src + 8); w3 = a.r32(src + 0xC);
            }
            a.w32(dst, w0);
            a.w32(dst + 4, w1);
            a.w32(dst + 8, w2);
            a.w32(dst + 0xC, w3);
        }
        index += 8;                                                         /* [006:86577] */
        from += 0x80;                                                       /* [006:86579] */
        cur += 0x88;                                                        /* [006:86584] */
    }
    uint32_t header = tail + 0x40000u;                                      /* [006:86588] */
    a.w32(cmd + 8, (uint32_t)cur);                                          /* [006:86589] */
    if (!tail) return true;                                                 /* [006:86587, 86590] */
    const uint32_t left = count & 7u;                                       /* [006:86591] */
    header |= 0x1EFCu;                                                      /* [006:86592] */
    a.w32(cur, header);                                                     /* [006:86594] */
    a.w32(cur + 4, (uint32_t)index);                                        /* [006:86595] */
    cur += 8;                                                               /* [006:86596] */
    for (uint32_t n = left; n; --n) {                                       /* [006:86598-86609] */
        uint32_t w0, w1, w2, w3;
        if (hp) {
            w0 = hp[0]; w1 = hp[1]; w2 = hp[2]; w3 = hp[3];
            hp += 4;
        } else {
            w0 = a.r32(from); w1 = a.r32(from + 4); w2 = a.r32(from + 8); w3 = a.r32(from + 0xC);
            from += 0x10;
        }
        a.w32(cur, w0);
        a.w32(cur + 4, w1);
        a.w32(cur + 8, w2);
        a.w32(cur + 0xC, w3);
        cur += 0x10;
    }
    a.w32(cmd + 8, (uint32_t)cur);                                          /* [006:86610] */
    return true;
}

/* ------------------------------------------------------------------ */
/* SetFragmentProgramConstant 0x00C7E1FC.                               */
/* ------------------------------------------------------------------ */

/* Entry registers of the lifted call [003:440386-440395, 006:497360-497363]:
 * r3 cmd, r4 program, r5 index, r6 values, r7 offset, r8 count, r9 = 0. */
template <class A>
bool set_fragment_constants(A& a, ppu_context* ctx, const Frame* parent, uint64_t r1_entry,
                            uint64_t toc, uint64_t lr_entry, uint64_t cmd, uint64_t program,
                            uint32_t index, uint64_t values, const uint32_t* host_words,
                            uint64_t offset, uint32_t count, uint64_t skip_header) {
    BIND_AUTO_TRACE_WORDS(5, host_words, r1_entry, lr_entry, cmd, program, index, values, offset, count);
    const uint64_t r1 = r1_entry - 0xD0;                                    /* [006:67970] */
    if (!parent) a.w64(r1_entry + 0x10, lr_entry);                          /* [006:67974] */
    Frame frame;
    frame.parent = parent;
    frame.kind = Frame::set_fragment_k;
    frame.r1 = r1;
    frame.r1_entry = r1_entry;
    frame.lr_entry = lr_entry;
    frame.r29 = parent ? parent->out_r29 : ctx->gpr[29];
    frame.r30 = parent ? parent->out_r30 : ctx->gpr[30];
    frame.r31 = parent ? parent->out_r31 : ctx->gpr[31];
    const uint32_t shader = a.r32(program);                                 /* r29 [006:67976] */
    const uint32_t image = a.r32(shader);                                   /* r4, r10 [006:67985, 67987] */
    const uint32_t location = a.r32(shader + 0xC);                          /* [006:67986] */
    const uint32_t param_offset = a.r16(image + 0x12);                      /* r7 [006:67995] */
    const uint32_t patch_offset = a.r16(image + 0x16);                      /* [006:67996] */
    const uint32_t ucode_offset = a.r32(shader + 0x14);                     /* [006:68000] */
    const uint32_t patch_base = (uint32_t)(patch_offset + image);           /* r21 [006:67999-68002] */
    const uint32_t param_base = (uint32_t)((index * 12u) + param_offset + image);   /* [006:67973-68003] */
    const uint32_t index_list = (uint32_t)(a.r16(param_base + 0xA) + image);   /* r28 [006:68004-68006] */
    const uint32_t magic = location ? 0xFEED0001u : 0xFEED0000u;            /* r31 [006:68007-68009, 68150-68153] */

    uint64_t cur = 0;
    if (skip_header == 0) {                                                 /* [006:68011-68012] */
        cur = a.r32(cmd + 8);                                               /* r6 [006:68013] */
        const uint32_t limit = a.r32(cmd + 4);                              /* [006:68014] */
        if ((uint32_t)(cur + 0x20) > limit) {                               /* [006:68015-68017] */
            if (!call_lifted(a, ctx, &frame, r1, toc, func_00C87D3C, cmd, 8, 0x00C7E4E0)) return false;
            if (ctx->gpr[3] != 0) return true;                              /* [006:68172-68173] */
            cur = a.r32(cmd + 8);                                           /* [006:68174] */
        }
        a.out(cmd + 8, 4);                                                  /* [006:68037] */
        a.w32(cur + 0x08, magic);                                           /* [006:68023] */
        a.w32(cur + 0x00, 0x00086184u);                                     /* [006:68019-68025] */
        a.w32(cur + 0x10, ucode_offset);                                    /* [006:68027] */
        a.w32(cur + 0x04, magic);                                           /* [006:68029] */
        a.w32(cur + 0x0C, 0x0004630Cu);                                     /* [006:68022, 68028, 68032] */
        a.w32(cur + 0x14, 0x00086300u);                                     /* [006:68024, 68030, 68034] */
        a.w32(cur + 0x1C, 0x10001000u);                                     /* [006:68026, 68031, 68036] */
        a.w32(cmd + 8, static_cast<uint32_t>(cur + 0x20));                  /* [006:68037] */
        a.w32(cur + 0x18, 0x0000000Bu);                                     /* [006:68035, 68038] */
        cur += 0x20;
    }

    const uint32_t* hp = host_words;
    const uint32_t end = (uint32_t)(offset + count);                        /* r22 [006:68040-68041] */
    for (uint32_t i = (uint32_t)offset; i < end; ++i) {                     /* [006:68042-68043, 68130-68133] */
        const uint32_t slot = a.r16((uint32_t)(index_list + 2 * i));        /* [006:68051] */
        if (slot != 0xFFFFu) {                                              /* [006:68052-68053] */
            const uint32_t patch = (slot << 2) + 0x10u;                     /* r9 [006:68054-68056] */
            const uint32_t list = (uint32_t)(a.r32(patch_base + patch + 8) + patch_base);   /* r31 [006:68057-68060] */
            const uint32_t patches = a.r16(list);                           /* r29 [006:68061] */
            if (patches != 0) {                                             /* [006:68062-68063] */
                cur = a.r32(cmd + 8);                                       /* r6 [006:68065] */
                const uint32_t space = a.r32(cmd + 4);                      /* r10 [006:68067] */
                const uint32_t words = patches * 9u;                        /* r9, r4 [006:68068-68072] */
                if ((uint32_t)(cur + patches * 0x24u) > space) {            /* [006:68064-68073] */
                    if (!call_lifted(a, ctx, &frame, r1, toc, func_00C87D3C, cmd, words, 0x00C7E4C0)) return false;
                    if (ctx->gpr[3] != 0) return true;                      /* [006:68158-68159] */
                    cur = a.r32(cmd + 8);                                   /* [006:68160] */
                }
                a.out(cmd + 8, 4);                                          /* [006:68124] */
                uint32_t w0, w1, w2, w3;
                if (hp) {
                    w0 = hp[0]; w1 = hp[1]; w2 = hp[2]; w3 = hp[3];
                } else {
                    w0 = a.r32(values); w1 = a.r32(values + 4);
                    w2 = a.r32(values + 8); w3 = a.r32(values + 0xC);
                }
                w0 = rotl32(w0, 16);                                        /* [006:68084-68087] */
                w1 = rotl32(w1, 16);
                w2 = rotl32(w2, 16);
                w3 = rotl32(w3, 16);
                for (uint32_t p = 0; p < patches; ++p) {                    /* [006:68076-68123] */
                    const uint32_t raw = a.r16(list + 2 + 2 * p);           /* [006:68083, 68115] */
                    const uint32_t field = ((raw << 8) & 0x00FF0000u) | ((raw << 2) & 0x000003FCu);   /* [006:68110-68116] */
                    a.w32(cur + 0x00, 0x000CA304u);                         /* [006:68088-68109] */
                    a.w32(cur + 0x08, 0x00010004u);                         /* [006:68089-68111] */
                    a.w32(cur + 0x0C, 0x00010004u);                         /* [006:68113] */
                    a.w32(cur + 0x10, 0x0010A400u);                         /* [006:68090-68114] */
                    a.w32(cur + 0x14, w0);                                  /* [006:68117] */
                    a.w32(cur + 0x18, w1);                                  /* [006:68118] */
                    a.w32(cur + 0x04, field);                               /* [006:68119] */
                    a.w32(cur + 0x1C, w2);                                  /* [006:68120] */
                    a.w32(cur + 0x20, w3);                                  /* [006:68121] */
                    cur += 0x24;                                            /* [006:68107, 68122] */
                }
                a.w32(cmd + 8, static_cast<uint32_t>(cur));                 /* [006:68124] */
            }
        }
        if (hp) hp += 4;
        values = static_cast<uint32_t>(values + 0x10);                      /* r25 [006:68127, 68131] */
    }
    return true;
}

/* ------------------------------------------------------------------ */
/* SetParameterValuefc 0x007BADD4.                                      */
/* ------------------------------------------------------------------ */

template <class A>
bool set_parameter(A& a, ppu_context* ctx, const Frame* parent, uint64_t r1_entry, uint64_t toc,
                   uint64_t lr_entry, uint64_t self, uint64_t handle, uint64_t count, uint64_t values,
                   const uint32_t* host_words) {
    BIND_AUTO_TRACE(3, r1_entry, lr_entry, self, handle, count, values);
    const uint64_t r1 = r1_entry - 0xA0;                                    /* [003:440310] */
    const uint32_t cr_entry = ctx->cr;                                      /* [003:440309] */
    if (!parent) {
        a.w32(r1_entry + 0x08, cr_entry);                                   /* [003:440317] */
        a.w64(r1_entry + 0x10, lr_entry);                                   /* [003:440319] */
    }
    const uint32_t stage = a.r32(handle);                                   /* r11 [003:440320] */
    uint32_t index = a.r32(handle + 4);                                     /* r9 [003:440321] */
    const uint32_t extra = a.r32(handle + 8);                               /* r0 [003:440322] */
    Frame frame;
    frame.parent = parent;
    frame.kind = Frame::set_parameter_k;
    frame.r1 = r1;
    frame.r1_entry = r1_entry;
    frame.lr_entry = lr_entry;
    frame.toc = toc;
    frame.r29 = parent ? parent->out_r29 : ctx->gpr[29];
    frame.r30 = parent ? parent->out_r30 : ctx->gpr[30];
    frame.r31 = parent ? parent->out_r31 : ctx->gpr[31];
    frame.out_r29 = frame.r29;
    frame.out_r30 = frame.r30;
    frame.out_r31 = self;
    frame.cr_entry = cr_entry;
    frame.stage = stage;
    frame.index = index;
    frame.extra = extra;
    const uint32_t vectors =                                                /* [003:440342, 440345-440346] */
        (uint32_t)ppc_rldicl((uint64_t)ppc_sraw(&ctx->xer, (int32_t)((uint32_t)count + 3u), 2), 0, 32);
    if (stage == 0) {
        /* Vertex program [003:440332-440355]. */
        const uint32_t shader = a.r32(self + 0x68);                         /* r31 [003:440335] */
        if (shader != 0) {
            a.out(shader + 0x20, 4);                                        /* [003:440340, 440354] */
            const uint32_t uses = a.r32(shader + 0x20) + 1;                 /* [003:440338-440339] */
            a.w32(shader + 0x20, uses);                                     /* [003:440340] */
        }
        const uint32_t cmd = a.r32(toc + 0x6268);                           /* r3 [003:440343] */
        frame.has_toc_slot = true;
        if (!set_vertex_constants(a, ctx, &frame, r1, toc + unit6_toc, 0x007BAE68, cmd, index,
                                  vectors, values, host_words, 0))
            return false;
        const uint64_t vs_r4 = ctx->gpr[4];                                 /* r4 after the upload [006:86577] */
        if (shader != 0) {
            const int32_t left = (int32_t)(a.r32(shader + 0x20) - 1u);      /* r9 [003:440350-440353] */
            a.w32(shader + 0x20, (uint32_t)left);                           /* [003:440354] */
            if (left == 0) {                                                /* [003:440355] */
                const uint8_t free_flag = a.r8(shader + 0x1C);              /* r29 [003:440367] */
                if (!call_lifted(a, ctx, &frame, r1, toc, func_007B868C, shader, vs_r4, 0x007BAEB8))
                    return false;
                if (free_flag != 0) {                                       /* [003:440371-440372] */
                    if (!call_lifted(a, ctx, &frame, r1, toc, func_007B85FC, shader, ctx->gpr[4], 0x007BAECC))
                        return false;
                }
            }
        }
    } else {
        /* Fragment program [003:440386-440395]. */
        const uint32_t cmd = a.r32(toc + 0x6268);                           /* r3 [003:440387] */
        a.out(self + 0xEC, 1);                                              /* [003:440392] */
        a.w8(self + 0xEC, 1);                                               /* [003:440392] */
        frame.has_toc_slot = true;
        if (!set_fragment_constants(a, ctx, &frame, r1, toc + unit6_toc, 0x007BAF1C, cmd, self + 0x6C,
                                    index, values, host_words, 0, vectors, 0))
            return false;
    }
    return true;
}

/* ------------------------------------------------------------------ */
/* SetVectorAutoParam 0x007BB774.                                       */
/* ------------------------------------------------------------------ */

/* The vector block of spaces 2 and 3 [003:441075-441105, 441036-441070]:
 * one matrix at `base`, the vector at `vec`, result written to `out`. */
template <class A>
void transform(A& a, uint64_t vec, uint64_t base, uint32_t out[4]) {
    const Vec4 z = Vec4::zero();
    const Vec4 v12 = Vec4::sub(vload_vec(a, vec), vload_vec(a, base + 0x30));   /* [003:441075-441082] */
    const Vec4 v9 = vload_vec(a, base + 0x20);                              /* [003:441084] */
    const Vec4 v7 = vload_vec(a, base + 0x30);                              /* [003:441085] */
    const Vec4 v11_in = vload_vec(a, base + 0x10);                          /* [003:441086] */
    const Vec4 v0_in = vload_vec(a, base);                                  /* [003:441087] */
    const Vec4 v10 = Vec4::unpacklo(v11_in, v7);                            /* [003:441088] */
    const Vec4 v1_a = Vec4::unpacklo(v0_in, v9);                            /* [003:441089] */
    const Vec4 v8 = Vec4::splat<0>(v12);                                    /* [003:441090] */
    const Vec4 v6 = Vec4::splat<1>(v12);                                    /* [003:441091] */
    const Vec4 v0_hi = Vec4::unpackhi(v0_in, v9);                           /* [003:441092] */
    const Vec4 v13_a = Vec4::unpacklo(v1_a, v10);                           /* [003:441093] */
    const Vec4 v1_b = Vec4::unpackhi(v1_a, v10);                            /* [003:441094] */
    const Vec4 v11_hi = Vec4::unpackhi(v11_in, v7);                         /* [003:441095] */
    const Vec4 v12_z = Vec4::splat<2>(v12);                                 /* [003:441096] */
    const Vec4 v13_b = Vec4::madd(v13_a, z, v8);                            /* [003:441097] */
    const Vec4 v0_b = Vec4::unpacklo(v0_hi, v11_hi);                        /* [003:441099] */
    const Vec4 v1_c = Vec4::madd(v1_b, v13_b, v6);                          /* [003:441100] */
    const Vec4 v0_c = Vec4::madd(v0_b, v1_c, v12_z);                        /* [003:441101] */
    /* select(v0, v12, {0,0,0,FF}) then slide12 then slide(0, 4) clears lane 3 [003:441102-441104]. */
    Vec4::zero_lane3(v0_c).to_words(out);
}

template <class A>
bool set_vector(A& a, ppu_context* ctx, const Frame* parent, uint64_t r1_entry, uint64_t toc,
                uint64_t lr_entry, uint64_t self, uint64_t param, uint64_t vec) {
    BIND_AUTO_TRACE(2, r1_entry, lr_entry, self, param, vec);
    const uint64_t r1 = r1_entry - 0x80;                                    /* [003:441008] */
    if (!parent) a.w64(r1_entry + 0x10, lr_entry);                          /* [003:441010] */
    Frame frame;
    frame.parent = parent;
    frame.kind = Frame::set_vector_k;
    frame.r1 = r1;
    frame.r1_entry = r1_entry;
    frame.lr_entry = lr_entry;
    frame.out_r29 = parent ? parent->out_r29 : ctx->gpr[29];
    frame.out_r30 = parent ? parent->out_r30 : ctx->gpr[30];
    frame.out_r31 = parent ? parent->out_r31 : ctx->gpr[31];
    const uint32_t space = a.r32(param + 0x1C);                             /* [003:441013] */
    set_cr_signed(ctx, 0, (int32_t)space, 2);                               /* CR0 [003:441016] */
    set_cr_signed(ctx, 4, (int32_t)space, 3);                               /* CR1 [003:441020] */
    uint32_t host_words[4];
    const uint32_t* host_ptr = nullptr;
    uint64_t values = vec;                                                  /* r6 [003:441023] */
    if (space == 2) {                                                       /* [003:441016, 441021] */
        const uint32_t base = a.r32(self + 0x20) + 0x30u;                   /* [003:441073-441078] */
        transform(a, vec, base, host_words);
        host_ptr = host_words;
        values = r1 + 0x70;
    } else if (space == 3) {                                                /* [003:441020, 441026] */
        const uint32_t state = a.r32(self + 0x20);                          /* [003:441034] */
        const uint32_t base = a.r32(state + 0x10) + 0x30u;                  /* [003:441042-441045] */
        transform(a, vec, base, host_words);
        host_ptr = host_words;
        values = r1 + 0x70;
    }
    if (host_ptr) {
        frame.words = host_ptr;
        frame.words_ea = values;
        frame.word_count = 4;
    }
    const uint64_t link = (space == 2) ? 0x007BB8FCu : 0x007BB7CCu;         /* [003:441028, 441106] */
    return set_parameter(a, ctx, &frame, r1, toc, link, self, param + 4, 4, values, host_ptr);
}

/* ------------------------------------------------------------------ */
/* SetMatrixAutoParam 0x007BBB24.                                       */
/* ------------------------------------------------------------------ */

/* Inverse of the matrix at `mat` [003:441297-441392]. Returns the four rows
 * (v3, v19, v9, v2) directly in host Vec4 registers. */
template <class A>
void inverse(A& a, uint64_t mat, Vec4& out0, Vec4& out1, Vec4& out2, Vec4& out3) {
    Vec4 v10 = vload_vec(a, mat + 0x30);                                    /* [003:441301] */
    Vec4 v1 = vload_vec(a, mat + 0x10);                                     /* [003:441303] */
    Vec4 v11 = vload_vec(a, mat + 0x20);                                    /* [003:441305] */
    Vec4 v13 = vload_vec(a, mat);                                           /* [003:441309] */
    Vec4 v9 = Vec4::perm_odd(v11, v10);                                     /* [003:441314] */
    Vec4 v12 = Vec4::perm_odd(v13, v1);                                     /* [003:441316] */
    v11 = Vec4::perm_even(v11, v10);                                        /* [003:441317] */
    v10 = Vec4::zero();                                                     /* [003:441318] */
    v13 = Vec4::perm_even(v13, v1);                                         /* [003:441319] */
    Vec4 v19 = Vec4::perm_hi(v9, v12);                                      /* [003:441322] */
    Vec4 v0 = Vec4::perm_hi(v13, v11);                                      /* [003:441323] */
    const Vec4 v31 = Vec4::one();                                           /* [003:441331] */
    v1 = Vec4::madd(v0, v10, v19);                                          /* [003:441327] */
    v9 = Vec4::perm_lo(v9, v12);                                            /* [003:441328] */
    Vec4 v3 = Vec4::slide8(v0);                                             /* [003:441329] */
    v13 = Vec4::perm_lo(v13, v11);                                          /* [003:441330] */
    v0 = Vec4::madd(v9, v10, v0);                                           /* [003:441333] */
    Vec4 v8 = Vec4::slide8(v9);                                             /* [003:441334] */
    Vec4 v7 = Vec4::madd(v13, v10, v9);                                     /* [003:441335] */
    Vec4 v5 = Vec4::madd(v13, v10, v19);                                    /* [003:441336] */
    v8 = Vec4::madd(v19, v10, v8);                                          /* [003:441337] */
    Vec4 v6 = Vec4::madd(v13, v10, v3);                                     /* [003:441338] */
    v1 = Vec4::perm_swap(v1);                                               /* [003:441339] */
    Vec4 v18 = Vec4::nmsub(v9, v10, v1);                                    /* [003:441340] */
    v12 = Vec4::slide8(v1);                                                 /* [003:441341] */
    v0 = Vec4::perm_swap(v0);                                               /* [003:441342] */
    v1 = Vec4::nmsub(v13, v10, v1);                                         /* [003:441343] */
    v7 = Vec4::perm_swap(v7);                                               /* [003:441344] */
    v5 = Vec4::perm_swap(v5);                                               /* [003:441345] */
    v8 = Vec4::perm_swap(v8);                                               /* [003:441346] */
    v11 = Vec4::madd(v13, v10, v0);                                         /* [003:441347] */
    Vec4 v17 = Vec4::slide8(v0);                                            /* [003:441348] */
    Vec4 v16 = Vec4::slide8(v7);                                            /* [003:441349] */
    Vec4 v14 = Vec4::slide8(v5);                                            /* [003:441350] */
    Vec4 v4 = Vec4::madd(v13, v10, v8);                                     /* [003:441351] */
    Vec4 v15 = Vec4::slide8(v8);                                            /* [003:441352] */
    v6 = Vec4::perm_swap(v6);                                               /* [003:441353] */
    v18 = Vec4::madd(v9, v18, v12);                                         /* [003:441354] */
    v12 = Vec4::madd(v13, v1, v12);                                         /* [003:441355] */
    Vec4 v2 = Vec4::slide8(v6);                                             /* [003:441356] */
    v11 = Vec4::nmsub(v13, v11, v17);                                       /* [003:441357] */
    v4 = Vec4::nmsub(v13, v4, v15);                                         /* [003:441358] */
    v0 = Vec4::madd(v19, v18, v0);                                          /* [003:441359] */
    v12 = Vec4::slide8(v12);                                                /* [003:441360] */
    v11 = Vec4::slide8(v11);                                                /* [003:441361] */
    v12 = Vec4::nmsub(v3, v12, v5);                                         /* [003:441362] */
    v4 = Vec4::slide8(v4);                                                  /* [003:441363] */
    v11 = Vec4::madd(v3, v11, v7);                                          /* [003:441364] */
    v17 = Vec4::nmsub(v19, v0, v17);                                        /* [003:441365] */
    v7 = Vec4::nmsub(v19, v4, v7);                                          /* [003:441366] */
    v12 = Vec4::madd(v3, v12, v14);                                         /* [003:441367] */
    v11 = Vec4::nmsub(v3, v11, v16);                                        /* [003:441368] */
    v8 = Vec4::madd(v3, v17, v8);                                           /* [003:441369] */
    v16 = Vec4::madd(v19, v7, v16);                                         /* [003:441370] */
    v12 = Vec4::madd(v19, v12, v6);                                         /* [003:441371] */
    v6 = Vec4::nmsub(v9, v11, v6);                                          /* [003:441372] */
    v3 = Vec4::nmsub(v3, v8, v15);                                          /* [003:441373] */
    v5 = Vec4::madd(v9, v16, v5);                                           /* [003:441374] */
    v19 = Vec4::nmsub(v19, v12, v2);                                        /* [003:441375] */
    v2 = Vec4::madd(v9, v6, v2);                                            /* [003:441376] */
    v13 = Vec4::madd(v13, v10, v3);                                         /* [003:441377] */
    v9 = Vec4::nmsub(v9, v5, v14);                                          /* [003:441378] */
    v12 = Vec4::splat<3>(v13);                                              /* [003:441379] */
    v0 = Vec4::splat<1>(v13);                                               /* [003:441380] */
    v1 = Vec4::splat<0>(v13);                                               /* [003:441381] */
    v13 = Vec4::splat<2>(v13);                                              /* [003:441382] */
    v1 = Vec4::add(v1, v0);                                                 /* [003:441383] */
    v13 = Vec4::add(v13, v12);                                              /* [003:441384] */
    v1 = Vec4::add(v1, v13);                                                /* [003:441385] */
    v0 = Vec4::recip(v1);                                                   /* [003:441386] */
    v1 = Vec4::nmsub(v1, v31, v0);                                          /* [003:441387] */
    v1 = Vec4::madd(v1, v0, v0);                                            /* [003:441388] */
    out3 = Vec4::madd(v2, v10, v1);                                         /* [003:441389] */
    out0 = Vec4::madd(v3, v10, v1);                                         /* [003:441390] */
    out1 = Vec4::madd(v19, v10, v1);                                        /* [003:441391] */
    out2 = Vec4::madd(v9, v10, v1);                                         /* [003:441392] */
}

template <class A>
bool set_matrix(A& a, ppu_context* ctx, const Frame* parent, uint64_t r1_entry, uint64_t toc,
                uint64_t lr_entry, uint64_t self, uint64_t param, uint64_t mat) {
    BIND_AUTO_TRACE(1, r1_entry, lr_entry, self, param, mat);
    const uint64_t r1 = r1_entry - 0xE0;                                    /* [003:441264] */
    if (!parent) a.w64(r1_entry + 0x10, lr_entry);                          /* [003:441268] */
    Frame frame;
    frame.parent = parent;
    frame.kind = Frame::set_matrix_k;
    frame.r1 = r1;
    frame.r1_entry = r1_entry;
    frame.lr_entry = lr_entry;
    frame.out_r29 = parent ? parent->out_r29 : ctx->gpr[29];
    frame.out_r30 = parent ? parent->out_r30 : ctx->gpr[30];
    frame.out_r31 = parent ? parent->out_r31 : ctx->gpr[31];
    const uint32_t mode = a.r32(param + 0x18);                              /* [003:441269] */
    uint32_t host_words[16];
    const uint32_t* host_ptr = nullptr;
    uint64_t values = mat;
    uint64_t link = 0x007BBE04;                                             /* [003:441452] */
    if (mode == 1) {                                                        /* [003:441270-441271] */
        const uint32_t kind = a.r32(param + 0x14);                          /* [003:441294] */
        set_cr_signed(ctx, 0, (int32_t)kind, 2);                            /* CR0 [003:441295] */
        if (kind == 2) {                                                    /* [003:441296] */
            const uint32_t state = a.r32(self + 0x20);                      /* [003:441460] */
            values = (uint32_t)(a.r32(state + 0x10) + 0xB0u);               /* [003:441464-441466] */
            link = 0x007BBE3C;                                              /* [003:441467] */
        } else {
            Vec4 r0, r1v, r2v, r3v;
            inverse(a, mat, r0, r1v, r2v, r3v);                             /* [003:441297-441392] */
            r0.to_words(host_words + 0);
            r1v.to_words(host_words + 4);
            r2v.to_words(host_words + 8);
            r3v.to_words(host_words + 12);
            host_ptr = host_words;
            values = r1 + 0x80;
            link = 0x007BBD3C;                                              /* [003:441399] */
        }
    } else if (mode == 2) {                                                 /* [003:441272-441274] */
        const uint32_t kind = a.r32(param + 0x14);                          /* [003:441407] */
        set_cr_signed(ctx, 0, (int32_t)kind, 2);                            /* CR0 [003:441408] */
        if (kind == 2) {                                                    /* [003:441409] */
            const uint32_t state = a.r32(self + 0x20);                      /* [003:441460] */
            values = (uint32_t)(a.r32(state + 0x10) + 0xB0u);               /* [003:441464-441466] */
            link = 0x007BBE3C;                                              /* [003:441467] */
        } else {
            Vec4 r0 = vload_vec(a, mat);                                    /* [003:441411-441417] */
            Vec4 r1v = vload_vec(a, mat + 0x10);
            Vec4 r2v = vload_vec(a, mat + 0x20);
            Vec4 r3v = vload_vec(a, mat + 0x30);
            Vec4::transpose4(r0, r1v, r2v, r3v);                            /* [003:441419-441430] */
            r0.to_words(host_words + 0);
            r1v.to_words(host_words + 4);
            r2v.to_words(host_words + 8);
            r3v.to_words(host_words + 12);
            host_ptr = host_words;
            values = r1 + 0x80;
            link = 0x007BBDD0;                                              /* [003:441437] */
        }
    } else if (mode == 3) {                                                 /* [003:441275-441276] */
        const uint32_t kind = a.r32(param + 0x14);                          /* [003:441475] */
        set_cr_signed(ctx, 0, (int32_t)kind, 2);                            /* CR0 [003:441476] */
        if (kind != 2) {                                                    /* [003:441477] */
            Vec4 r0, r1v, r2v, r3v;
            inverse(a, mat, r0, r1v, r2v, r3v);                             /* [003:441478-441575] */
            Vec4::transpose4(r0, r1v, r2v, r3v);                            /* [003:441584-441591] */
            r0.to_words(host_words + 0);
            r1v.to_words(host_words + 4);
            r2v.to_words(host_words + 8);
            r3v.to_words(host_words + 12);
            host_ptr = host_words;
            values = r1 + 0x80;
            link = 0x007BC03C;                                              /* [003:441596] */
        }
    } else if (mode != 0) {                                                 /* [003:441444-441446] */
        if (A::stops()) return false;
        set_cr_signed(ctx, 0, (int32_t)mode, (int32_t)mode < 0 ? 0 : 3);    /* CR0 [003:441275, 441445] */
        const uint32_t file = a.r32(toc + 0x6278);                          /* r9 [003:441278] */
        a.w32(r1 + 0x70, file);                                             /* [003:441282] */
        a.w32(r1 + 0x74, 0x820u);                                           /* [003:441279, 441283] */
        const uint32_t text = a.r32(toc + 0x62C0);                          /* r4 [003:441280] */
        ctx->gpr[9] = file;                                                 /* r9 stays live [003:441282] */
        return call_lifted(a, ctx, &frame, r1, toc, func_00010E94, r1 + 0x70, text, 0x007BBB78);
    } else {
        set_cr_signed(ctx, 0, 0, 0);                                        /* CR0 [003:441445] */
    }
    if (host_ptr) {
        frame.words = host_ptr;
        frame.words_ea = values;
        frame.word_count = 16;
    }
    return set_parameter(a, ctx, &frame, r1, toc, link, self, param + 4, 16, values, host_ptr);
}

/* ------------------------------------------------------------------ */
/* BindAutoParams 0x007BC040.                                           */
/* ------------------------------------------------------------------ */

/* The targets of the jump table of BindAutoParams at TOC + 0x62C4
 * [003:441623-441629]. The target 0x007BC0F8 is the end of the loop: kinds 0
 * and 10 go there and do nothing [003:441640]. */
constexpr bool known_target(std::uint32_t target) {
    switch (target) {
    case 0x007BC0D4:
    case 0x007BC0F8:
    case 0x007BC12C:
    case 0x007BC148:
    case 0x007BC168:
    case 0x007BC184:
    case 0x007BC284:
    case 0x007BC380:
    case 0x007BC49C:
    case 0x007BC4B8:
    case 0x007BC4D8:
    case 0x007BC518:
        return true;
    default:
        return false;
    }
}

inline Vec4 lazy_row(Vec4 r, Vec4 b0, Vec4 b1, Vec4 b2, Vec4 b3, Vec4 z) {
    const Vec4 p0 = Vec4::madd(b0, z, Vec4::splat<0>(r));
    const Vec4 p1 = Vec4::madd(b1, z, Vec4::splat<1>(r));
    const Vec4 p2 = Vec4::madd(b3, p0, Vec4::splat<2>(r));
    const Vec4 p3 = Vec4::madd(b2, p1, Vec4::splat<3>(r));
    return Vec4::add(p2, p3);
}

/* Product of the 4x4 matrix at `rows_a` with the matrix whose four rows
 * `rows_b` names, in the order the lifted code loads them into v10, v9, v1 and
 * v0 [003:441707-441757]. The result goes to the 16-byte rows of `dst`
 * [003:441886-441894]. */
template <class A>
void lazy_multiply(A& a, uint64_t rows_a, const uint64_t (&rows_b)[4], uint64_t dst) {
    const Vec4 a0 = vload_vec(a, rows_a);                                   /* [003:441707] */
    const Vec4 a1 = vload_vec(a, rows_a + 0x10);                            /* [003:441709] */
    const Vec4 a2 = vload_vec(a, rows_a + 0x20);                            /* [003:441710] */
    const Vec4 a3 = vload_vec(a, rows_a + 0x30);                            /* [003:441712] */
    const Vec4 b0 = vload_vec(a, rows_b[0]);                                /* [003:441727] */
    const Vec4 b1 = vload_vec(a, rows_b[1]);                                /* [003:441729] */
    const Vec4 b2 = vload_vec(a, rows_b[2]);                                /* [003:441747] */
    const Vec4 b3 = vload_vec(a, rows_b[3]);                                /* [003:441749] */
    const Vec4 z = Vec4::zero();                                            /* [003:441713] */
    vstore_vec(a, lazy_row(a3, b0, b1, b2, b3, z), dst + 0x30);             /* [003:441891] */
    vstore_vec(a, lazy_row(a0, b0, b1, b2, b3, z), dst);                    /* [003:441892] */
    vstore_vec(a, lazy_row(a1, b0, b1, b2, b3, z), dst + 0x10);             /* [003:441893] */
    vstore_vec(a, lazy_row(a2, b0, b1, b2, b3, z), dst + 0x20);             /* [003:441894] */
}

/* Entry register: r3 = the technique [003:441609-441611]. The list of the auto
 * parameters is embedded at self + 0xAC: its begin is at +4 [003:441614], its
 * end at +8 [003:441615]; one element is 0x24 bytes [003:441655] and its kind
 * is at +0x14 [003:441620]. */
template <class A>
bool bind_auto(A& a, ppu_context* ctx) {
    const uint64_t self = ctx->gpr[3];
    const uint64_t r1_entry = ctx->gpr[1];
    const uint64_t lr_entry = ctx->lr;
    const uint64_t toc = ctx->gpr[2];
    BIND_AUTO_TRACE(0, r1_entry, lr_entry, self);
    const uint64_t r1 = r1_entry - 0xB0;                                    /* [003:441605] */
    a.w64(r1_entry + 0x10, lr_entry);                                       /* [003:441608] */
    const uint32_t list = static_cast<uint32_t>(self + 0xAC);               /* r30 [003:441609, 441612] */
    Frame frame;
    frame.kind = Frame::bind_auto_k;
    frame.r1 = r1;
    frame.r1_entry = r1_entry;
    frame.lr_entry = lr_entry;
    frame.r29 = ctx->gpr[29];
    frame.r30 = ctx->gpr[30];
    frame.r31 = ctx->gpr[31];
    frame.out_r29 = self;
    frame.out_r30 = list;
    uint64_t element = a.r32(list + 4);                                     /* r4 [003:441614] */
    uint64_t end = a.r32(list + 8);                                         /* r10 [003:441615] */
    for (;;) {
        /* A refused read of the shadow gives no end value. Stop here, before
         * the value controls the walk. */
        if (a.refused()) return false;
        if ((int32_t)end == (int32_t)element) break;                        /* [003:441616-441617, 441657-441658] */
        const uint64_t current = element;                                   /* r31 [003:441618, 441656] */
        frame.out_r31 = current;
        const uint32_t kind = a.r32(element + 0x14);                        /* r0 [003:441620] */
        bool reread = true;
        if (kind > 0xCu) {                                                  /* [003:441621-441622] */
            reread = false;
        } else {
            set_cr_unsigned(ctx, 0, kind, 0xCu);                            /* CR0 [003:441621] */
            const uint32_t table = a.r32(toc + 0x62C4);                     /* r11 [003:441623] */
            const uint32_t offset = a.r32(ppc_rldic(kind, 2, 30) + table);  /* r0 [003:441624-441625] */
            const int64_t wide = (int64_t)(int32_t)offset + table;          /* r0 [003:441626-441627] */
            const uint32_t target = (uint32_t)wide;
            const bool arm = known_target(target) && target != 0x007BC0F8 && target != 0x007BC518;
            const uint32_t state = arm ? a.r32(self + 0x20) : 0;
            switch (target) {
            case 0x007BC0F8:                                                /* kinds 0 and 10 */
                reread = false;                                             /* [003:441654] */
                break;
            case 0x007BC0D4:                                                /* kind 4 */
                a.out(state + 0x1A, 1);                                     /* [003:441963] */
                a.out(state + 0xF0, 0x40);                                  /* [003:441997] */
                if (a.r8(state + 0x1A) != 0) {                              /* [003:441646-441648] */
                    const uint32_t camera = a.r32(state + 0x10);            /* [003:441940-441945] */
                    const uint64_t base = camera + 0x30u;
                    const uint64_t rows_b[4] = {base, base + 0x10, base + 0x30, base + 0x20};
                    a.w8(state + 0x1A, 0);                                  /* [003:441963] */
                    lazy_multiply(a, state + 0x30, rows_b, state + 0xF0);   /* [003:441941-441997] */
                }
                if (!set_matrix(a, ctx, &frame, r1, toc, 0x007BC0F4, self, current, state + 0xF0)) return false;
                break;
            case 0x007BC12C:                                                /* kind 1 */
                if (!set_matrix(a, ctx, &frame, r1, toc, 0x007BC140, self, current, state + 0x30)) return false;
                break;
            case 0x007BC148:                                                /* kind 2 */
                if (!set_matrix(a, ctx, &frame, r1, toc, 0x007BC160, self, current,
                                (uint32_t)(a.r32(state + 0x10) + 0x30u)))
                    return false;
                break;
            case 0x007BC168:                                                /* kind 3 */
                if (!set_matrix(a, ctx, &frame, r1, toc, 0x007BC17C, self, current, state + 0x1F0)) return false;
                break;
            case 0x007BC184:                                                /* kind 5 */
                a.out(state + 0x1C, 1);                                     /* [003:441723] */
                a.out(state + 0x170, 0x40);                                 /* [003:441757] */
                if (a.r8(state + 0x1C) != 0) {                              /* [003:441697-441699] */
                    const uint32_t camera = a.r32(state + 0x10);            /* [003:441700-441705] */
                    const uint64_t base = camera + 0x70u;
                    const uint64_t rows_b[4] = {base, base + 0x10, base + 0x30, base + 0x20};
                    a.w8(state + 0x1C, 0);                                  /* [003:441723] */
                    lazy_multiply(a, state + 0xB0, rows_b, state + 0x170);  /* [003:441701-441757] */
                }
                if (!set_matrix(a, ctx, &frame, r1, toc, 0x007BC0F4, self, current, state + 0x170)) return false;
                break;
            case 0x007BC284:                                                /* kind 6 */
                a.out(state + 0x1B, 1);                                     /* [003:441794] */
                a.out(state + 0x130, 0x40);                                 /* [003:441821] */
                if (a.r8(state + 0x1B) != 0) {                              /* [003:441762-441764] */
                    const uint64_t rows_b[4] = {state + 0x230, state + 0x240, state + 0x260, state + 0x250};
                    a.w8(state + 0x1B, 0);                                  /* [003:441794] */
                    lazy_multiply(a, state + 0x30, rows_b, state + 0x130);  /* [003:441766-441821] */
                }
                if (!set_matrix(a, ctx, &frame, r1, toc, 0x007BC0F4, self, current, state + 0x130)) return false;
                break;
            case 0x007BC380:                                                /* kind 7 */
                a.out(state + 0x1D, 1);                                     /* [003:441858] */
                a.out(state + 0x1B0, 0x40);                                 /* [003:441885] */
                if (a.r8(state + 0x1D) != 0) {                              /* [003:441826-441828] */
                    const uint64_t rows_b[4] = {state + 0x270, state + 0x280, state + 0x2A0, state + 0x290};
                    a.w8(state + 0x1D, 0);                                  /* [003:441858] */
                    lazy_multiply(a, state + 0xB0, rows_b, state + 0x1B0);  /* [003:441830-441885] */
                }
                if (!set_matrix(a, ctx, &frame, r1, toc, 0x007BC0F4, self, current, state + 0x1B0)) return false;
                break;
            case 0x007BC49C:                                                /* kind 8 */
                if (!set_matrix(a, ctx, &frame, r1, toc, 0x007BC4B0, self, current, state + 0x230)) return false;
                break;
            case 0x007BC4B8:                                                /* kind 9 */
                if (!set_vector(a, ctx, &frame, r1, toc, 0x007BC4D0, self, current,
                                (uint32_t)(a.r32(state + 0x10) + 0xE0u)))
                    return false;
                break;
            case 0x007BC4D8: {                                              /* kind 11 */
                const int64_t time = (int64_t)(int32_t)a.r32(state + 0x2B0);   /* [003:441920-441921] */
                const float single = (float)ppu_frsp((double)time);         /* [003:441925-441926] */
                uint32_t host_words[4];
                memcpy(&host_words[0], &single, 4);
                /* Lifted kind 11 writes only r1 + 0x70 and passes count=4, so lanes
                 * 1..3 read the untouched guest stack bytes at r1 + 0x74..0x7C. */
                host_words[1] = a.r32(r1 + 0x74);
                host_words[2] = a.r32(r1 + 0x78);
                host_words[3] = a.r32(r1 + 0x7C);
                frame.has_time = true;
                frame.time64 = time;
                frame.time_f32 = host_words[0];
                const bool ok = set_parameter(a, ctx, &frame, r1, toc, 0x007BC510, self,
                                              ppc_rldicl(current + 4, 0, 32), 4, r1 + 0x70, host_words);
                frame.has_time = false;
                if (!ok) return false;
                break;
            }
            case 0x007BC518: {                                              /* kind 12 */
                const uint32_t time_pointer = a.r32(toc + 0x62C8);          /* r6 [003:441932] */
                if (!set_parameter(a, ctx, &frame, r1, toc, 0x007BC530, self,
                                   ppc_rldicl(current + 4, 0, 32), 4, time_pointer, nullptr))
                    return false;
                break;
            }
            default:                                                        /* [003:441629] */
                /* An unknown target: materialize the lifted frame, then call
                 * ps3_indirect_call and return without running the epilogue.
                 * Shadow mode stops before the call. */
                if (A::stops()) return false;
                materialize_frames(a, ctx, &frame);
                ctx->gpr[1] = r1;
                ctx->ctr = target;
                ctx->gpr[0] = (uint64_t)wide;
                ctx->gpr[4] = current;
                ctx->gpr[9] = ppc_rldic(kind, 2, 30);
                ctx->gpr[11] = table;
                ctx->gpr[29] = self;
                ctx->gpr[30] = list;
                ctx->gpr[31] = current;
                ps3_indirect_call(ctx);
                return true;
            }
        }
        if (reread) end = a.r32(list + 8);                                  /* [003:441653-441937] */
        element = ppc_rldicl(current + 0x24, 0, 32);                        /* [003:441655-441656, 441659] */
    }
    ctx->lr = lr_entry;                                                     /* loc_007BC110 [003:441662-441665] */
    ctx->gpr[1] = r1_entry;                                                 /* [003:441667] */
    return true;
}

/* ------------------------------------------------------------------ */
/* State, shadow comparison and the entry.                              */
/* ------------------------------------------------------------------ */

struct State;
State& state();
struct State {
    enum class Mode : std::uint8_t { off, native, shadow };
    Mode mode;
    std::atomic<std::uint64_t> completed{0}, compared{0}, mismatches{0}, fallbacks{0}, unstable{0}, details{0};

    State() {
        const char* text = std::getenv("MS_NATIVE_BIND_AUTO");
        if (text && !std::strcmp(text, "off"))
            mode = Mode::off;
        else if (text && !std::strcmp(text, "shadow"))
            mode = Mode::shadow;
        else if (!text || !*text || !std::strcmp(text, "native"))
            mode = Mode::native;
        else
            throw std::runtime_error("MS_NATIVE_BIND_AUTO must be off, native or shadow");
        std::atexit(report);
        std::fprintf(stderr, "[native-bind-auto] mode=%s\n",
                     mode == Mode::off ? "off" : mode == Mode::shadow ? "shadow" : "native");
    }
    /* The report line comes at the first counted call, at each power of two
     * of the count, and at exit. */
    static void count(std::atomic<std::uint64_t>& counter) {
        const std::uint64_t n = counter.fetch_add(1, std::memory_order_relaxed) + 1;
        if ((n & (n - 1)) == 0) report();
    }
    static void report() {
        const State& s = state();
        std::fprintf(stderr,
                     "[native-bind-auto] completed=%llu compared=%llu mismatches=%llu fallbacks=%llu unstable=%llu\n",
                     static_cast<unsigned long long>(s.completed.load()),
                     static_cast<unsigned long long>(s.compared.load()),
                     static_cast<unsigned long long>(s.mismatches.load()),
                     static_cast<unsigned long long>(s.fallbacks.load()),
                     static_cast<unsigned long long>(s.unstable.load()));
    }
    static void detail(const char* what, std::uint64_t address, std::uint64_t mine, std::uint64_t lifted) {
        if (state().details.fetch_add(1, std::memory_order_relaxed) < 64)
            std::fprintf(stderr, "[native-bind-auto] mismatch %s address=0x%llx native=0x%llx lifted=0x%llx\n",
                         what, static_cast<unsigned long long>(address),
                         static_cast<unsigned long long>(mine), static_cast<unsigned long long>(lifted));
    }
    static void changed_input(std::uint64_t address, std::uint64_t first, std::uint64_t live) {
        if (state().details.fetch_add(1, std::memory_order_relaxed) < 64)
            std::fprintf(stderr, "[native-bind-auto] unstable address=0x%llx first=0x%llx live=0x%llx\n",
                         static_cast<unsigned long long>(address), static_cast<unsigned long long>(first),
                         static_cast<unsigned long long>(live));
    }
};
State& state() {
    static State value;
    return value;
}

/* Compared guest state: r1, r2, r13..r31, lr, xer, CR1..CR7 (bits 4..31),
 * f14..f31, vr20..vr31, fpscr, vscr, cia, thread_id, and reservation state.
 * Allowlist (dead at the sole caller func_007BD740 [003:443330-443515]):
 * r0, r3..r12, ctr, CR0 (bits 0..3), f0..f13, and vr0..vr19. */
bool contract_equal(const ppu_context& native, const ppu_context& lifted, const char*& field) {
    static const int gpr[] = {1, 2, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31};
    for (int i : gpr)
        if (native.gpr[i] != lifted.gpr[i]) {
            field = "gpr";
            return false;
        }
    if (native.lr != lifted.lr) { field = "lr"; return false; }
    if (native.xer != lifted.xer) { field = "xer"; return false; }
    if ((native.cr ^ lifted.cr) & 0xFFFFFFF0u) { field = "cr"; return false; }
    for (int i = 14; i < 32; ++i) {
        uint64_t a, b;
        memcpy(&a, &native.fpr[i], 8);
        memcpy(&b, &lifted.fpr[i], 8);
        if (a != b) { field = "fpr"; return false; }
    }
    for (int i = 20; i < 32; ++i)
        if (memcmp(&native.vr[i], &lifted.vr[i], 16)) { field = "vr"; return false; }
    if (native.fpscr != lifted.fpscr) { field = "fpscr"; return false; }
    if (native.vscr != lifted.vscr) { field = "vscr"; return false; }
    if (native.cia != lifted.cia) { field = "cia"; return false; }
    if (native.thread_id != lifted.thread_id) { field = "thread_id"; return false; }
    if (native.reserve_addr != lifted.reserve_addr) { field = "reserve_addr"; return false; }
    if (native.reserve_value != lifted.reserve_value) { field = "reserve_value"; return false; }
    if (native.reserve_valid != lifted.reserve_valid) { field = "reserve_valid"; return false; }
    return true;
}

/* Shadow mode. The native run keeps its write set in page copies. Every byte
 * of the read set must keep its first-read value up to the lifted run and,
 * outside the output set, after the lifted run. A changed
 * read set is an unstable sample: it is not compared and not a mismatch.
 * Otherwise the registers of the contract must be equal, each native write
 * must equal the lifted byte, and each byte of the output set that the
 * lifted body changed must have a native write. The output set covers only
 * the bytes that this operation owns. A write of another writer to another
 * byte of the same object is not a mismatch. A run that stops before a
 * lifted callee, an unknown jump target, a page of the memory policy, or the
 * end of the command buffer window is not verified: nothing of the native
 * run is kept. The lifted body runs once on the entry state and the call
 * counts as a fallback. */
void shadow_run(ppu_context* ctx) {
    State& s = state();
    Shadow shadow;
    const ppu_context entry = *ctx;
    if (!shadow.begin(entry.gpr[2]) || !bind_auto(shadow, ctx) || shadow.aborted) {
    fallback:
        *ctx = entry;
        s.fallbacks.fetch_add(1, std::memory_order_relaxed);
        game_original_bind_auto(ctx);
        return;
    }
    const ppu_context native_final = *ctx;
    uint64_t address = 0;
    uint8_t first = 0;
    uint8_t live = 0;
    const bool stable = !shadow.changed(false, address, first, live);
    if (stable && shadow.limit > shadow.put) {                              /* the command buffer window [006:86500, 86502] */
        shadow.out(shadow.put,
                   (std::size_t)(shadow.limit - shadow.put < Shadow::window_max ? shadow.limit - shadow.put
                                                                               : Shadow::window_max));
        if (shadow.aborted) goto fallback;
    }
    *ctx = entry;
    game_original_bind_auto(ctx);
    if (!stable || shadow.changed(true, address, first, live)) {
        s.unstable.fetch_add(1, std::memory_order_relaxed);
        State::changed_input(address, first, live);
        return;
    }
    s.compared.fetch_add(1, std::memory_order_relaxed);
    std::size_t bad = 0;
    const auto note = [&](std::uint64_t address, std::uint64_t mine, std::uint64_t lifted) {
        if (++bad <= 8) State::detail("byte", address, mine, lifted);
    };
    /* The write set and the output set. A native write must equal the lifted
     * byte. A byte of the output set without a native write is a missing
     * write when the lifted body changed it. */
    for (std::size_t i = 0; i < shadow.count; ++i) {
        const Shadow::Page& page = shadow.pages[i];
        const uint32_t base = page.number << 12;
        for (uint32_t b = 0; b < Shadow::page_size / 8; ++b) {
            if (!(page.written[b] | page.output[b])) continue;
            for (uint32_t k = 0; k < 8; ++k) {
                const uint8_t bit = static_cast<uint8_t>(1u << k);
                const uint32_t off = 8 * b + k;
                if (page.written[b] & bit) {
                    if (vm_base[base + off] != page.value[off]) note(base + off, page.value[off], vm_base[base + off]);
                } else if (page.output[b] & bit && vm_base[base + off] != page.first[off]) {
                    note(base + off, page.first[off], vm_base[base + off]);
                }
            }
        }
    }
    const char* field = nullptr;
    if (!contract_equal(native_final, *ctx, field)) {
        ++bad;
        State::detail(field, 0, 0, 0);
    }
    if (bad) s.mismatches.fetch_add(1, std::memory_order_relaxed);
}

}  // namespace

void native_bind_auto(ppu_context* ctx) {
    const MainSplitPart main_split_part(MS_PART_BINDAUTO);   /* MS_RENDER_SPLIT */
    State& s = state();
    if (s.mode == State::Mode::off) {
        s.fallbacks.fetch_add(1, std::memory_order_relaxed);
        game_original_bind_auto(ctx);
        State::count(s.completed);
        return;
    }
    if (s.mode == State::Mode::shadow) {
        shadow_run(ctx);
        State::count(s.completed);
        return;
    }
    Native a;
    bind_auto(a, ctx);
    State::count(s.completed);
}

#ifdef MOTORSTORM_BIND_AUTO_FIXTURE
/* Direct entries of the ported functions for the differential fixture of
 * scripts/check_native_bind_auto.py. The registers are the entry registers of
 * the lifted functions. */
void native_native_bind(ppu_context* ctx) {
    Native a;
    bind_auto(a, ctx);
}
void native_set_parameter(ppu_context* ctx) {
    Native a;
    set_parameter(a, ctx, nullptr, ctx->gpr[1], ctx->gpr[2], ctx->lr,
                  ctx->gpr[3], ctx->gpr[4], ctx->gpr[5], ctx->gpr[6], nullptr);
}
void native_set_vector(ppu_context* ctx) {
    Native a;
    set_vector(a, ctx, nullptr, ctx->gpr[1], ctx->gpr[2], ctx->lr, ctx->gpr[3], ctx->gpr[4], ctx->gpr[5]);
}
void native_set_matrix(ppu_context* ctx) {
    Native a;
    set_matrix(a, ctx, nullptr, ctx->gpr[1], ctx->gpr[2], ctx->lr, ctx->gpr[3], ctx->gpr[4], ctx->gpr[5]);
}
void native_set_vertex(ppu_context* ctx) {
    Native a;
    set_vertex_constants(a, ctx, nullptr, ctx->gpr[1], ctx->gpr[2], ctx->lr,
                         ctx->gpr[3], ctx->gpr[4], (uint32_t)ctx->gpr[5], ctx->gpr[6],
                         nullptr, (uint32_t)ctx->gpr[11] & 7u);
}
void native_set_fragment(ppu_context* ctx) {
    Native a;
    set_fragment_constants(a, ctx, nullptr, ctx->gpr[1], ctx->gpr[2], ctx->lr,
                           ctx->gpr[3], ctx->gpr[4], (uint32_t)ctx->gpr[5], ctx->gpr[6],
                           nullptr, (uint32_t)ctx->gpr[7], (uint32_t)ctx->gpr[8], ctx->gpr[9]);
}
bool native_bind_auto_contract_equal(const ppu_context* native, const ppu_context* lifted, const char** field) {
    const char* f = nullptr;
    const bool ok = contract_equal(*native, *lifted, f);
    if (field) *field = f;
    return ok;
}
/* The memory policy of one page of the shadow. The fixture has no memory in
 * the MMIO range and in the LV1 alias window, so it tests those two rules
 * through this entry. */
bool native_bind_auto_plain_page(std::uint32_t base) { return plain_page(base); }
#endif
