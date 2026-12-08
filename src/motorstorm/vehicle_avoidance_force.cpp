// Native implementation of DRIVER::GetVehicleToAINodeAvoidanceForce (0x000741D0).
// The vector math runs on the host. Five guest helpers stay lifted and run on
// the guest context: HelperNodesManager::getHelperNodeFromID,
// HelperNode::GetType, HelperNode::isSingleVehicleFlagSet,
// HelperNode::doesNodeApplyToSpline and CalcLocalTransformFromGlobal.
// The lifted body writes only 0x470 guest bytes (its frame and the result
// pointer slot above it) and the 16 bytes at the aligned result address.
// When a guard fails, the adapter restores these bytes and the entry context,
// then runs the lifted body. The two fatal-report paths also use the lifted
// body.
//
// VMX rules that differ from x86 SSE, copied from the vendor helpers:
//  - vmaxfp and vminfp return the NaN operand with its quiet bit set. On
//    equal operands (also +0.0 and -0.0) max keeps the first operand unless
//    it is negative. Min keeps the first operand only when it is negative.
//  - vmaddfp rounds the product, then rounds the sum. The code does not fuse.
//  - fcmpo with a NaN operand gives SO. A "greater" or "less" branch is then
//    not taken.

#ifdef MOTORSTORM_VEHICLE_AVOIDANCE_FIXTURE
#include "vehicle_avoidance_force_api.h"
#else
#include "ppu_recomp.h"
#endif

#include <atomic>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <emmintrin.h>
#include <string>

#if defined(_MSC_VER) && !defined(__clang__)
#include <intrin.h>
#endif

extern "C" PPU_THREAD_LOCAL void (*g_trampoline_fn)(void*);

void game_original_vehicle_avoidance_force(ppu_context*);
void func_001098A8(ppu_context*); // HelperNodesManager::getHelperNodeFromID
void func_00108914(ppu_context*); // HelperNode::GetType
void func_001088CC(ppu_context*); // HelperNode::isSingleVehicleFlagSet
void func_00108B08(ppu_context*); // HelperNode::doesNodeApplyToSpline
void func_000737F4(ppu_context*); // CalcLocalTransformFromGlobal
void func_00010E94(ppu_context*); // evo::kernel::debug::fatalData::operator()

namespace {

typedef __m128 V;

constexpr std::uint32_t kCallFrame = 0x430;                   // stdu r1, -0x430(r1)
constexpr std::uint32_t kFrameBytes = kCallFrame + 0x40;      // through the result pointer slot
constexpr std::uint32_t kResultPointer = 0x468;
constexpr std::uint32_t kConstantSpan = 0x188;                // [toc - 0x7268, toc - 0x70E0)
constexpr std::uint32_t kClassTable = 0x80;                   // eight class vectors
constexpr std::int32_t kMaxClassList = 20;                    // class list entries that stay inside [sp + 0x1B0, sp + 0x2F0)

enum class Mode : std::uint8_t { reference, native, shadow };

bool read_environment(const char* name, std::string& value) {
#if defined(_MSC_VER)
    char* raw = nullptr;
    std::size_t len = 0;
    if (_dupenv_s(&raw, &len, name) != 0 || raw == nullptr) return false;
    value.assign(raw);
    std::free(raw);
    return true;
#else
    const char* raw = std::getenv(name);
    if (raw == nullptr) return false;
    value.assign(raw);
    return true;
#endif
}

void report(std::uint64_t completed, std::uint64_t compared, std::uint64_t fallbacks,
            std::uint64_t mismatches) {
    std::fprintf(stderr, "[native-vehicle-avoidance] completed=%llu compared=%llu fallbacks=%llu mismatches=%llu\n",
                 static_cast<unsigned long long>(completed), static_cast<unsigned long long>(compared),
                 static_cast<unsigned long long>(fallbacks), static_cast<unsigned long long>(mismatches));
}

struct State;
State& state();

struct State {
    Mode mode = Mode::reference;
    std::atomic<std::uint64_t> completed{0};
    std::atomic<std::uint64_t> compared{0};
    std::atomic<std::uint64_t> fallbacks{0};
    std::atomic<std::uint64_t> mismatches{0};

    State() {
        std::string value;
        const bool present = read_environment("MS_NATIVE_VEHICLE_AVOIDANCE", value);
        if (present && value == "1") {
            mode = Mode::native;
        } else if (present && value == "shadow") {
            mode = Mode::shadow;
        } else {
            if (present && value != "0") {
                std::fprintf(stderr, "[native-vehicle-avoidance] value '%s' is not 0, 1 or shadow; the lifted function runs\n",
                             value.c_str());
            }
            mode = Mode::reference;
        }
        std::atexit(report_at_exit);
    }

    static void report_at_exit() {
        State& s = state();
        if (s.mode == Mode::reference) return;
        report(s.completed.load(), s.compared.load(), s.fallbacks.load(), s.mismatches.load());
    }
};

State& state() {
    static State value;
    return value;
}

// Counts the call. One line is printed at each power-of-two count.
void account() {
    State& s = state();
    const std::uint64_t completed = s.completed.fetch_add(1, std::memory_order_relaxed) + 1;
    if ((completed & (completed - 1)) == 0) {
        report(completed, s.compared.load(), s.fallbacks.load(), s.mismatches.load());
    }
}

inline void drain_trampoline(ppu_context* ctx) {
    while (g_trampoline_fn) {
        void (*next)(void*) = g_trampoline_fn;
        g_trampoline_fn = nullptr;
        next(ctx);
    }
}

inline std::uint32_t bswap32(std::uint32_t x) {
#if defined(_MSC_VER) && !defined(__clang__)
    return _byteswap_ulong(x);
#else
    return __builtin_bswap32(x);
#endif
}

inline std::uint64_t bswap64(std::uint64_t x) {
#if defined(_MSC_VER) && !defined(__clang__)
    return _byteswap_uint64(x);
#else
    return __builtin_bswap64(x);
#endif
}

inline std::uint8_t rd8(std::uint32_t ea) {
    return vm_base[ea];
}

inline std::uint32_t rd32(std::uint32_t ea) {
    std::uint32_t v;
    std::memcpy(&v, vm_base + ea, 4);
    return bswap32(v);
}

inline std::uint64_t rd64(std::uint32_t ea) {
    std::uint64_t v;
    std::memcpy(&v, vm_base + ea, 8);
    return bswap64(v);
}

inline void wr32(std::uint32_t ea, std::uint32_t v) {
    const std::uint32_t be = bswap32(v);
    std::memcpy(vm_base + ea, &be, 4);
}

inline void wr64(std::uint32_t ea, std::uint64_t v) {
    const std::uint64_t be = bswap64(v);
    std::memcpy(vm_base + ea, &be, 8);
}

// lvx and stvx: the lane order of a guest vector is big-endian.
inline __m128i swap_lanes(__m128i x) {
    x = _mm_or_si128(_mm_slli_epi16(x, 8), _mm_srli_epi16(x, 8));
    return _mm_shufflehi_epi16(_mm_shufflelo_epi16(x, _MM_SHUFFLE(2, 3, 0, 1)), _MM_SHUFFLE(2, 3, 0, 1));
}

inline V load(std::uint32_t ea) {
    __m128i x;
    std::memcpy(&x, vm_base + ea, 16);
    return _mm_castsi128_ps(swap_lanes(x));
}

inline void store(std::uint32_t ea, V v) {
    const __m128i x = swap_lanes(_mm_castps_si128(v));
    std::memcpy(vm_base + ea, &x, 16);
}

// lfs: the guest float becomes a double.
inline double lfs(std::uint32_t ea) {
    const std::uint32_t bits = rd32(ea);
    float f;
    std::memcpy(&f, &bits, 4);
    return f;
}

// stfs: the double becomes a guest float.
inline void stfs(std::uint32_t ea, double d) {
    const float f = static_cast<float>(d);
    std::uint32_t bits;
    std::memcpy(&bits, &f, 4);
    wr32(ea, bits);
}

inline bool overlaps(std::uint32_t a, std::uint32_t alen, std::uint32_t b, std::uint32_t blen) {
    if (alen == 0 || blen == 0) return false;
    const std::uint64_t a_end = static_cast<std::uint64_t>(a) + alen;
    const std::uint64_t b_end = static_cast<std::uint64_t>(b) + blen;
    return static_cast<std::uint64_t>(a) < b_end && static_cast<std::uint64_t>(b) < a_end;
}

/* True when each access inside [ea, ea + n) is an inline access to vm_base + ea:
 * no diagnostic route, no SPU coherency store hit (before PPU_FM4), inside VM
 * bounds, outside the RSX alias window, and on pages without a route bit. */
bool plain(std::uint32_t ea, std::uint32_t n, bool store) {
    if (n == 0) return true;
    if (ppu_fm_slow || ppu_fm_spin_det) return false;
    const std::uint64_t end = static_cast<std::uint64_t>(ea) + static_cast<std::uint64_t>(n);
    if (end > 0x100000000ull) return false;
    if (ppu_vm_size && end > ppu_vm_size) return false;
    if (ea < 0x50000000u && end > 0x45000000u) return false;
#if !PPU_FM4
    if (store && g_spu_coh_armed) {
        const std::uint64_t last_line = (end - 1) >> PPU_FM_COH_LINE_SHIFT;
        for (std::uint64_t line = ea >> PPU_FM_COH_LINE_SHIFT; line <= last_line; ++line) {
            if (spu_coh_bitmap_test(static_cast<std::uint32_t>(line << PPU_FM_COH_LINE_SHIFT))) {
                return false;
            }
        }
    }
#else
    (void)store;
#endif
    const std::uint64_t last_page = (end - 1) >> PPU_FM_PAGE_SHIFT;
    for (std::uint64_t page = ea >> PPU_FM_PAGE_SHIFT; page <= last_page; ++page) {
        if (ppu_fm_kind[page]) return false;
    }
#if !PPU_FM4
    if (!store) {
        vm_cpu_read_sync(ea, n);
    }
#endif
    return true;
}

// The entry state that a fallback restores: the context, the frame bytes and
// the result bytes.
struct Entry {
    ppu_context context;
    std::uint32_t sp = 0;
    std::uint32_t toc = 0;
    std::uint32_t self = 0;
    std::uint32_t result = 0;
    std::uint64_t out = 0;
    std::uint8_t frame[kFrameBytes];
    std::uint8_t bytes[16];
};

// A native read must be plain and must not reach the frame. The lifted body
// reads the frame only through its own stores.
bool readable(std::uint32_t sp, std::uint32_t ea, std::uint32_t n) {
    return !overlaps(ea, n, sp, kFrameBytes) && plain(ea, n, false);
}

bool prepare(ppu_context* ctx, Entry& e) {
    const std::uint64_t r1 = ctx->gpr[1];
    const std::uint64_t toc = ctx->gpr[2];
    const std::uint64_t self = ctx->gpr[3];
    const std::uint64_t out = ctx->gpr[4];
    if (r1 > 0xFFFFFFFFull || toc > 0xFFFFFFFFull || self > 0xFFFFFFFFull || out > 0xFFFFFFFFull) return false;
    if (toc < 0x7268ull || self + 0x3C4ull > 0x100000000ull) return false;
    // lvsl with an aligned stack pointer is the identity permutation.
    if (r1 < 0x1000ull || (r1 & 0xF) != 0) return false;
    e.sp = static_cast<std::uint32_t>(r1) - kCallFrame;
    e.result = static_cast<std::uint32_t>(out) & ~0xFu;
    if (overlaps(e.result, 16, e.sp, kFrameBytes)) return false;
    if (!plain(e.sp, kFrameBytes, true) || !plain(e.result, 16, true)) return false;
    e.toc = static_cast<std::uint32_t>(toc);
    e.self = static_cast<std::uint32_t>(self);
    e.out = out;
    if (!readable(e.sp, e.toc - 0x7268, kConstantSpan)) return false;
    e.context = *ctx;
    std::memcpy(e.frame, vm_base + e.sp, kFrameBytes);
    std::memcpy(e.bytes, vm_base + e.result, 16);
    return true;
}

void restore(const Entry& e, ppu_context* ctx) {
    *ctx = e.context;
    std::memcpy(vm_base + e.sp, e.frame, kFrameBytes);
    std::memcpy(vm_base + e.result, e.bytes, 16);
}

// vspltw.
inline V splat(V v, int lane) {
    switch (lane) {
    case 0: return _mm_shuffle_ps(v, v, _MM_SHUFFLE(0, 0, 0, 0));
    case 1: return _mm_shuffle_ps(v, v, _MM_SHUFFLE(1, 1, 1, 1));
    case 2: return _mm_shuffle_ps(v, v, _MM_SHUFFLE(2, 2, 2, 2));
    default: return _mm_shuffle_ps(v, v, _MM_SHUFFLE(3, 3, 3, 3));
    }
}

// vspltw of one guest float.
inline V splat_bits(std::uint32_t bits) {
    return _mm_castsi128_ps(_mm_set1_epi32(static_cast<int>(bits)));
}

// vsel: (a & ~mask) | (b & mask).
inline V select(V a, V b, V mask) {
    return _mm_or_ps(_mm_andnot_ps(mask, a), _mm_and_ps(mask, b));
}

// vmaddfp vD = vA * vC + vB. The product is rounded first.
inline V madd(V a, V b, V c) {
    return _mm_add_ps(_mm_mul_ps(a, c), b);
}

inline V minmax(V x, V y, int max) {
    const V quiet = _mm_castsi128_ps(_mm_set1_epi32(0x00400000));
    const V xn = _mm_cmpunord_ps(x, x), yn = _mm_cmpunord_ps(y, y);
    const V x_wins = max ? _mm_cmpgt_ps(x, y) : _mm_cmplt_ps(x, y);
    const V y_wins = max ? _mm_cmpgt_ps(y, x) : _mm_cmplt_ps(y, x);
    /* Equal operands: max keeps x unless x is negative, min keeps x if it is. */
    const V x_neg = _mm_castsi128_ps(_mm_srai_epi32(_mm_castps_si128(x), 31));
    const V tie_x = _mm_andnot_ps(_mm_or_ps(x_wins, y_wins), max ? _mm_andnot_ps(x_neg, _mm_castsi128_ps(_mm_set1_epi32(-1))) : x_neg);
    const V take_x = _mm_or_ps(x_wins, tie_x);
    V r = _mm_or_ps(_mm_and_ps(take_x, x), _mm_andnot_ps(take_x, y));
    r = _mm_or_ps(_mm_andnot_ps(yn, r), _mm_and_ps(yn, _mm_or_ps(y, quiet)));
    return _mm_or_ps(_mm_andnot_ps(xn, r), _mm_and_ps(xn, _mm_or_ps(x, quiet)));
}

// The scalar float helpers of the lifter.
inline double ppu_fp_quiet(double x) {
    std::uint64_t b;
    std::memcpy(&b, &x, 8);
    b |= 0x0008000000000000ull;
    std::memcpy(&x, &b, 8);
    return x;
}

inline double ppu_fp_default_qnan() {
    const std::uint64_t b = 0x7FF8000000000000ull;
    double x;
    std::memcpy(&x, &b, 8);
    return x;
}

inline double ppu_fp_bin(double a, double b, double r) {
    if (a != a) return ppu_fp_quiet(a);
    if (b != b) return ppu_fp_quiet(b);
    if (r != r) return ppu_fp_default_qnan();
    return r;
}

inline double ppu_fadd(double a, double b) { return ppu_fp_bin(a, b, a + b); }
inline double ppu_fsub(double a, double b) { return ppu_fp_bin(a, b, a - b); }
inline double ppu_fmul(double a, double b) { return ppu_fp_bin(a, b, a * b); }
inline double ppu_fp_single(double r) { return (r != r) ? r : (double)(float)r; }

// One class entry is (e0, e1, e2, tail[0]). The lifted body builds it with
// two vsldoi.
inline V class_entry(V e, V tail) {
    const V top = _mm_shuffle_ps(e, tail, _MM_SHUFFLE(0, 0, 2, 2));    // (e2, e2, tail[0], tail[0])
    return _mm_shuffle_ps(e, top, _MM_SHUFFLE(2, 0, 1, 0));            // (e0, e1, e2, tail[0])
}

// (row2 * e2 + (row0 * e0 + 0)) + (row3 * e3 + (row1 * e1 + 0)).
// The lifted body uses four vmaddfp and one vaddfp in this order.
inline V class_sum(V row0, V row1, V row2, V row3, V entry, V zero) {
    const V a = madd(row0, zero, splat(entry, 0));
    const V b = madd(row1, zero, splat(entry, 1));
    return _mm_add_ps(madd(row2, a, splat(entry, 2)), madd(row3, b, splat(entry, 3)));
}

// vmaxfp and vminfp take the new value as the first operand. The vsel keeps
// the masked lanes of the old bound.
inline void bound(V sum, V mask, V& high, V& low) {
    high = select(minmax(sum, high, 1), high, mask);
    low = select(minmax(sum, low, 0), low, mask);
}

enum class Step { next, fallback };

// The state that the nodes of one call share.
struct Call {
    std::uint32_t hits = 0;            // r23: a float bit pattern that counts the accepted nodes
};

// One loop pass: the node filter, the local bounds and the result update.
Step node_step(ppu_context* ctx, const Entry& e, std::int32_t i, std::uint32_t nodes,
               std::uint32_t classes, V mask, V tail, Call& call) {
    const std::uint32_t sp = e.sp;
    const std::uint32_t toc = e.toc;
    const std::uint32_t self = e.self;
    const V zero = _mm_setzero_ps();

    if (!readable(sp, nodes, 8)) return Step::fallback;
    std::uint32_t manager = rd32(nodes);
    if (manager == 0) {
        wr32(sp + 0x74, rd32(toc - 0x71B4));
        wr32(sp + 0x78, 0x2Du);
        ctx->gpr[1] = sp;
        ctx->gpr[2] = toc;
        ctx->gpr[3] = static_cast<std::uint64_t>(sp + 0x74);
        ctx->gpr[4] = rd32(toc - 0x71B0);
        ctx->gpr[5] = rd32(nodes + 4);
        ctx->lr = 0x00074A04;
        func_00010E94(ctx);
        drain_trampoline(ctx);
        manager = rd32(nodes);
    }

    ctx->gpr[1] = sp;
    ctx->gpr[3] = static_cast<std::uint64_t>(manager + 0x78);
    ctx->gpr[4] = static_cast<std::uint64_t>(static_cast<std::int64_t>(i));
    ctx->lr = 0x00074378;
    func_001098A8(ctx);
    drain_trampoline(ctx);
    const std::uint64_t node64 = ctx->gpr[3];
    if (node64 == 0) return Step::next;
    const std::uint32_t node = static_cast<std::uint32_t>(node64);
    if (static_cast<std::uint64_t>(node) + 0x166ull > 0x100000000ull ||
        !(readable(sp, (node + 0x10) & ~0xFu, 16) && readable(sp, node + 0x154, 1) &&
          readable(sp, node + 0x165, 1) && readable(sp, node + 0x30, 4))) {
        return Step::fallback;
    }
    if (rd8(node + 0x154) == 0) return Step::next;

    ctx->gpr[3] = node64;
    ctx->lr = 0x00074398;
    func_00108914(ctx);
    drain_trampoline(ctx);
    if (static_cast<std::int32_t>(static_cast<std::uint32_t>(ctx->gpr[3])) != 2) return Step::next;
    if (rd8(node + 0x165) == 0) return Step::next;

    if (!readable(sp, self + 0x3C0, 4)) return Step::fallback;
    ctx->gpr[3] = node64;
    ctx->gpr[4] = rd32(self + 0x3C0);
    ctx->lr = 0x000743BC;
    func_001088CC(ctx);
    drain_trampoline(ctx);
    if (ctx->gpr[3] == 0) return Step::next;

    if (!readable(sp, self + 0x1C, 4)) return Step::fallback;
    ctx->gpr[3] = node64;
    ctx->gpr[4] = static_cast<std::uint64_t>(static_cast<std::int64_t>(static_cast<std::int32_t>(rd32(self + 0x1C))));
    ctx->lr = 0x000743D8;
    func_00108B08(ctx);
    drain_trampoline(ctx);
    if (ctx->gpr[3] == 0) return Step::next;

    // CalcLocalTransformFromGlobal writes the four local rows to the frame.
    ctx->gpr[3] = static_cast<std::uint64_t>(self + 0xB0);
    ctx->gpr[4] = static_cast<std::uint64_t>(node + 0xD0);
    ctx->gpr[5] = static_cast<std::uint64_t>(sp + 0x170);
    ctx->lr = 0x000743FC;
    func_000737F4(ctx);
    drain_trampoline(ctx);

    // Each row gets one position lane. The masked lanes keep the row value.
    const V position = load((node + 0x10) & ~0xFu);
    const V x = splat(position, 0);
    const V y = splat(position, 1);
    const V z = splat(position, 2);
    store(sp + 0xB0, x);
    stfs(sp + 0x70, lfs(sp + 0xB0));
    V row0 = load(sp + 0x170);
    row0 = select(madd(row0, zero, splat_bits(rd32(sp + 0x70))), row0, mask);
    store(sp + 0x170, row0);
    store(sp + 0xA0, y);
    stfs(sp + 0x70, lfs(sp + 0xA0));
    V row1 = load(sp + 0x180);
    row1 = select(madd(row1, zero, splat_bits(rd32(sp + 0x70))), row1, mask);
    store(sp + 0x180, row1);
    store(sp + 0x90, z);
    stfs(sp + 0x70, lfs(sp + 0x90));
    V row2 = load(sp + 0x190);
    const double limit = lfs(toc - 0x7264);
    row2 = select(madd(row2, zero, splat_bits(rd32(sp + 0x70))), row2, mask);
    store(sp + 0x190, row2);
    const V row3 = load(sp + 0x1A0);
    // The node is used only when the third row's height is above the limit.
    store(sp + 0xD0, splat(row3, 2));
    if (!(lfs(sp + 0xD0) > limit)) return Step::next;

    // The bound starts at the bytes that the first class slot holds for this node.
    V high = load(sp + 0x1B0);
    V low = high;
    if (static_cast<std::int32_t>(rd32(node + 0x30)) == 1) {
        // The list class: one sum for each entry of the table.
        const std::uint32_t entries_ptr = rd32(toc - 0x70EC);
        if (!readable(sp, entries_ptr, 4)) return Step::fallback;
        const std::int32_t entries = static_cast<std::int32_t>(rd32(entries_ptr));
        if (entries > 0) {
            const std::uint32_t table = rd32(toc - 0x724C);
            const std::uint32_t table_base = table & ~0xFu;
            const std::uint64_t bytes = static_cast<std::uint64_t>(static_cast<std::uint32_t>(entries)) * 16u;
            // The stores must stay inside the 20-entry stack array, and no element address may wrap.
            if (entries > kMaxClassList || static_cast<std::uint64_t>(table_base) + bytes > 0x100000000ull ||
                !readable(sp, table_base, static_cast<std::uint32_t>(bytes))) {
                return Step::fallback;
            }
            for (std::int32_t j = 0; j < entries; ++j) {
                const std::uint32_t offset = (static_cast<std::uint32_t>(j) << 4) & 0x0FFFFFFFu;   // rlwinm j, 4, 0, 27
                const std::uint32_t slot = sp + 0x1B0 + offset;
                const V entry = class_entry(load(table_base + offset), tail);
                const V sum = class_sum(row0, row1, row2, row3, entry, zero);
                bound(sum, mask, high, low);
                store(slot, sum);
            }
        }
    } else {
        const std::uint32_t classes_base = classes & ~0xFu;
        if (static_cast<std::uint64_t>(classes_base) + kClassTable > 0x100000000ull ||
            !readable(sp, classes_base, kClassTable)) {
            return Step::fallback;
        }
        for (std::int32_t k = 0; k < 8; ++k) {
            const std::uint32_t offset = 16u * static_cast<std::uint32_t>(k);
            const V entry = class_entry(load(classes_base + offset), tail);
            const V sum = class_sum(row0, row1, row2, row3, entry, zero);
            store(sp + 0x1B0 + offset, sum);
            bound(sum, mask, high, low);
        }
    }
    // The acceptance tests of the bounding box.
    const V high_x = splat(high, 0);
    const V low_x = splat(low, 0);
    const double low_limit = lfs(toc - 0x7258);
    store(sp + 0xE0, high_x);
    store(sp + 0x140, low_x);
    store(sp + 0x150, low_x);
    double range = ppu_fp_single(ppu_fsub(lfs(sp + 0xE0), lfs(sp + 0x140)));
    if (lfs(sp + 0x140) > low_limit) return Step::next;
    range = ppu_fp_single(ppu_fadd(range, range));
    const double high_limit = lfs(toc - 0x713C);
    store(sp + 0x160, high_x);
    // A value below its limit rejects the node. A NaN or an equal value does not.
    if (lfs(sp + 0x160) < high_limit) return Step::next;
    store(sp + 0x130, splat(high, 2));
    if (lfs(sp + 0x130) < limit) return Step::next;
    store(sp + 0x120, splat(low, 2));
    if (range < lfs(sp + 0x120)) return Step::next;
    store(sp + 0x110, splat(low, 1));
    if (lfs(sp + 0x110) > low_limit) return Step::next;
    store(sp + 0x100, splat(high, 1));
    if (lfs(sp + 0x100) < high_limit) return Step::next;
    const double center_scale = lfs(toc - 0x7148);
    store(sp + 0xF0, high_x);
    store(sp + 0xC0, low_x);
    const double center =
        ppu_fp_single(ppu_fmul(ppu_fp_single(ppu_fadd(lfs(sp + 0xF0), lfs(sp + 0xC0))), center_scale));
    // The force vector is the high one when the center is above the limit.
    std::uint32_t force_pointer = rd32(toc - 0x70E4);
    if (center > limit) force_pointer = rd32(toc - 0x70E8);
    const std::uint32_t force_address = force_pointer & ~0xFu;
    if (!readable(sp, force_address, 16)) return Step::fallback;
    const V force = load(force_address);

    const V sum = _mm_add_ps(load(e.result), force);
    wr32(sp + 0x330, call.hits);
    stfs(sp + 0x330, ppu_fp_single(ppu_fadd(lfs(sp + 0x330), lfs(toc - 0x7258))));
    const V before = load(e.result);
    call.hits = rd32(sp + 0x330);
    store(e.result, select(sum, before, mask));
    return Step::next;
}

// The native body. False means that the lifted body must run from the entry state.
bool run(ppu_context* ctx, const Entry& e, Call& call) {
    const std::uint32_t sp = e.sp;
    const std::uint32_t toc = e.toc;
    const ppu_context& saved = e.context;

    // Prologue: back chain, VMX saves, callee saves and the result pointer slot.
    wr64(sp, saved.gpr[1]);
    for (int k = 0; k < 5; ++k) {
        std::memcpy(vm_base + sp + 0x340 + 16u * static_cast<std::uint32_t>(k), &saved.vr[27 + k], 16);
    }
    wr64(sp + kResultPointer, e.out);
    for (int k = 0; k < 17; ++k) {
        wr64(sp + 0x3A0 + 8u * static_cast<std::uint32_t>(k), saved.gpr[14 + k]);    // r14 to r30
    }
    wr64(sp + 0x428, saved.gpr[31]);
    wr64(sp + 0x440, saved.lr);

    // The node table and its manager. A null table or manager is a fatal
    // report in the lifted body.
    const std::uint32_t nodes = rd32(toc - 0x7190);
    if (nodes == 0) return false;
    if (!readable(sp, nodes, 8)) return false;
    const std::uint32_t manager = rd32(nodes);
    if (manager == 0) return false;
    if (static_cast<std::uint64_t>(manager) + 0xA0ull > 0x100000000ull || !readable(sp, manager + 0x9C, 4)) return false;
    const std::int32_t count = static_cast<std::int32_t>(rd32(manager + 0x9C));
    if (count > 0) {
        // The local pointers of the lifted body.
        wr64(sp + 0x300, sp + 0x1C0);
        wr64(sp + 0x2F0, sp + 0x1E0);
        wr64(sp + 0x320, sp + 0x1A0);
        wr64(sp + 0x328, sp + 0xB0);
        wr64(sp + 0x2F8, sp + 0x1F0);
        wr64(sp + 0x318, sp + 0x200);
        wr64(sp + 0x310, sp + 0x210);
        wr64(sp + 0x308, sp + 0x220);
        // The lane mask, the class tail and the class table.
        const std::uint32_t mask_at = rd32(toc - 0x70F4) & ~0xFu;
        const std::uint32_t tail_at = rd32(toc - 0x70F0) & ~0xFu;
        if (!readable(sp, mask_at, 16) || !readable(sp, tail_at, 16)) return false;
        const V mask = load(mask_at);
        const V tail = load(tail_at);
        const std::uint32_t classes = rd32(toc - 0x7200);
        for (std::int32_t i = 0; i < count; ++i) {
            if (node_step(ctx, e, i, nodes, classes, mask, tail, call) == Step::fallback) return false;
        }
    }

    // Epilogue.
    wr32(sp + 0x330, call.hits);
    ctx->fpr[1] = lfs(sp + 0x330);
    for (int k = 0; k < 5; ++k) {
        std::memcpy(&ctx->vr[27 + k], vm_base + sp + 0x340 + 16u * static_cast<std::uint32_t>(k), 16);
    }
    for (int r = 14; r < 32; ++r) {
        ctx->gpr[r] = saved.gpr[r];
    }
    ctx->lr = rd64(sp + 0x440);
    ctx->gpr[1] = saved.gpr[1];
    return true;
}

// The shadow result of the native body.
struct Compared {
    ppu_context context;
    std::uint8_t frame[kFrameBytes];
    std::uint8_t bytes[16];
};

// Returns the name of the first region that differs, or null. The offset is
// the first differing byte, register number or vector number.
const char* first_difference(const Entry& e, const Compared& native, const ppu_context* ctx, std::uint32_t& offset) {
    for (std::uint32_t k = 0; k < 16; ++k) {
        if (native.bytes[k] != vm_base[e.result + k]) { offset = k; return "result"; }
    }
    for (std::uint32_t k = 0; k < kFrameBytes; ++k) {
        if (native.frame[k] != vm_base[e.sp + k]) { offset = k; return "frame"; }
    }
    // The non-volatile registers, the stack pointer and the link register.
    for (int r = 14; r < 32; ++r) {
        if (native.context.gpr[r] != ctx->gpr[r]) { offset = static_cast<std::uint32_t>(r); return "gpr"; }
    }
    if (std::memcmp(&native.context.fpr[1], &ctx->fpr[1], 8) != 0) { offset = 1; return "fpr"; }
    if (native.context.gpr[1] != ctx->gpr[1] || native.context.gpr[2] != ctx->gpr[2]) { offset = 1; return "gpr"; }
    if (native.context.lr != ctx->lr) { offset = 0; return "lr"; }
    for (int f = 14; f < 32; ++f) {
        if (std::memcmp(&native.context.fpr[f], &ctx->fpr[f], 8) != 0) { offset = static_cast<std::uint32_t>(f); return "fpr"; }
    }
    for (int v = 20; v < 32; ++v) {
        if (std::memcmp(&native.context.vr[v], &ctx->vr[v], 16) != 0) { offset = static_cast<std::uint32_t>(v); return "vr"; }
    }
    return nullptr;
}

}  // namespace

void motorstorm_vehicle_avoidance_force(ppu_context* ctx) {
    State& s = state();
    if (s.mode == Mode::reference) {
        game_original_vehicle_avoidance_force(ctx);
        return;
    }
    account();
    Entry entry;
    if (!prepare(ctx, entry)) {
        s.fallbacks.fetch_add(1, std::memory_order_relaxed);
        game_original_vehicle_avoidance_force(ctx);
        return;
    }
    Call call;
    const bool native_done = run(ctx, entry, call);
    if (s.mode == Mode::native) {
        if (native_done) return;
        s.fallbacks.fetch_add(1, std::memory_order_relaxed);
        restore(entry, ctx);
        game_original_vehicle_avoidance_force(ctx);
        return;
    }

    // Shadow mode: keep the native result. Then the lifted body runs from the entry state.
    Compared native;
    if (native_done) {
        std::memcpy(native.frame, vm_base + entry.sp, kFrameBytes);
        std::memcpy(native.bytes, vm_base + entry.result, 16);
        native.context = *ctx;
    }
    restore(entry, ctx);
    game_original_vehicle_avoidance_force(ctx);
    if (!native_done) {
        s.fallbacks.fetch_add(1, std::memory_order_relaxed);
        return;
    }
    const std::uint64_t compared = s.compared.fetch_add(1, std::memory_order_relaxed) + 1;
    std::uint32_t offset = 0;
    const char* region = first_difference(entry, native, ctx, offset);
    if (region == nullptr) return;
    const std::uint64_t mismatches = s.mismatches.fetch_add(1, std::memory_order_relaxed) + 1;
    if (mismatches <= 8 || mismatches % 4096 == 0) {
        std::fprintf(stderr, "[native-vehicle-avoidance] mismatch=%llu compared=%llu region=%s offset=0x%X\n",
                     static_cast<unsigned long long>(mismatches), static_cast<unsigned long long>(compared),
                     region, offset);
    }
}
