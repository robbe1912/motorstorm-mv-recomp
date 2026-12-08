// Standalone oracle and edge-case fixture for src/motorstorm/calc_local_transform.cpp.
#include "native_memory_copy_api.h"
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <stdexcept>
#include <vector>

void motorstorm_calc_local_transform(ppu_context*);

static std::vector<std::uint8_t> g_mem(2 * 1024 * 1024);
std::uint8_t* vm_base = g_mem.data();
std::uint32_t ppu_vm_size = static_cast<std::uint32_t>(g_mem.size());
volatile std::uint32_t ppu_fm_slow = 0;
volatile std::uint32_t ppu_fm_spin_det = 0;
volatile int g_spu_coh_armed = 0;
unsigned char ppu_fm_kind[PPU_FM_PAGES];
unsigned char g_spu_coh_bitmap[PPU_FM_COH_BITMAP_BYTES];

static unsigned g_original_calls = 0;
static unsigned g_sync_calls = 0;

int spu_coh_bitmap_test(std::uint32_t address) {
    const std::uint32_t line = address >> PPU_FM_COH_LINE_SHIFT;
    return (g_spu_coh_bitmap[line >> 3] >> (line & 7)) & 1;
}

void vm_cpu_read_sync(std::uint32_t, std::uint32_t) {
    ++g_sync_calls;
}

static std::uint32_t bswap32(std::uint32_t x) {
    return (x >> 24) | ((x >> 8) & 0xFF00u) | ((x << 8) & 0xFF0000u) | (x << 24);
}

static float read_be_f32(std::uint32_t ea) {
    std::uint32_t raw = 0;
    std::memcpy(&raw, vm_base + ea, 4);
    raw = bswap32(raw);
    float f = 0.0f;
    std::memcpy(&f, &raw, 4);
    return f;
}

static void write_be_u32(std::uint32_t ea, std::uint32_t v) {
    const std::uint32_t be = bswap32(v);
    std::memcpy(vm_base + ea, &be, 4);
}

static void write_be_f32(std::uint32_t ea, float f) {
    std::uint32_t raw = 0;
    std::memcpy(&raw, &f, 4);
    write_be_u32(ea, raw);
}

// Reference model reproducing the exact scalar evaluation order of lifted func_000737F4:
// each dot product computes ((p.x * v.x + 0.0f) + p.y * v.y) + p.z * v.z,
// passes through float->double->float, and writes w = 0.0f (rows 0..2) or vr[6][0] (row 3).
static void reference_calc_local(std::uint32_t r3, std::uint32_t r4, std::uint32_t r5, std::uint32_t toc) {
    float P[4][4], G[4][4];
    for (int r = 0; r < 4; ++r) {
        for (int c = 0; c < 4; ++c) {
            P[r][c] = read_be_f32(r3 + 16 * r + 4 * c);
            G[r][c] = read_be_f32(r4 + 16 * r + 4 * c);
        }
    }
    std::uint32_t ptr_be = 0;
    std::memcpy(&ptr_be, vm_base + (toc - 0x710Cu), 4);
    const std::uint32_t const_base = bswap32(ptr_be) & ~0xFu;
    std::uint32_t w3_be = 0;
    std::memcpy(&w3_be, vm_base + const_base, 4);

    float D[4];
    for (int c = 0; c < 4; ++c) D[c] = G[3][c] - P[3][c];

    auto dot3 = [](const float a[4], const float b[4]) -> float {
        const float t0 = a[0] * b[0] + 0.0f;
        const float t1 = a[1] * b[1] + t0;
        const float t2 = a[2] * b[2] + t1;
        const double widened = static_cast<double>(t2);
        return static_cast<float>(widened);
    };

    const float* rows[4] = {G[0], G[1], G[2], D};
    for (int r = 0; r < 4; ++r) {
        write_be_f32(r5 + 16 * r + 0, dot3(P[0], rows[r]));
        write_be_f32(r5 + 16 * r + 4, dot3(P[1], rows[r]));
        write_be_f32(r5 + 16 * r + 8, dot3(P[2], rows[r]));
        if (r < 3) write_be_u32(r5 + 16 * r + 12, 0u);
        else std::memcpy(vm_base + r5 + 16 * r + 12, &w3_be, 4);
    }
}

void game_original_calc_local_transform(ppu_context* ctx) {
    ++g_original_calls;
    (void)ctx;
}

static void check(bool ok, const char* msg) {
    if (!ok) {
        std::fprintf(stderr, "FAIL: %s\n", msg);
        std::exit(1);
    }
}

static std::uint64_t g_rng = 0xD1B54A32D192ED03ull;
static std::uint32_t next_u32() {
    g_rng ^= g_rng << 13;
    g_rng ^= g_rng >> 7;
    g_rng ^= g_rng << 17;
    return static_cast<std::uint32_t>(g_rng);
}

static float next_float(int mode) {
    const std::uint32_t u = next_u32();
    if (mode == 0) {
        return (static_cast<float>(static_cast<int>(u) >> 8) / 8388608.0f) * 100.0f;
    }
    if (mode == 1) {
        static const std::uint32_t special[] = {
            0x00000000u, 0x80000000u, 0x3F800000u, 0xBF800000u,
            0x00000001u, 0x80000001u, 0x007FFFFFu, 0x00800000u,
            0x3EAAAAABu, 0xBEAAAAABu, 0x47C35000u, 0xC7C35000u,
            0x33800000u, 0xB3800000u, 0x4E800000u, 0xCE800000u
        };
        std::uint32_t bits = special[u & 15u];
        float f = 0.0f;
        std::memcpy(&f, &bits, 4);
        return f;
    }
    return (static_cast<float>(static_cast<int>(u & 0xFFFFu) - 32768) / 32768.0f);
}

static void setup_toc(std::uint32_t toc, std::uint32_t const_ea, std::uint32_t w3_val) {
    write_be_u32(toc - 0x710Cu, const_ea);
    write_be_u32(const_ea & ~0xFu, w3_val);
}

int main(int argc, char** argv) {
    const bool reference_mode = argc > 1 && std::strcmp(argv[1], "reference") == 0;
    const bool invalid_env = argc > 1 && std::strcmp(argv[1], "invalid-env") == 0;

    if (invalid_env) {
        ppu_context ctx{};
        try {
            motorstorm_calc_local_transform(&ctx);
        } catch (const std::runtime_error& e) {
            check(std::strcmp(e.what(), "MS_NATIVE_CALC_LOCAL_TRANSFORM must be 0 or 1") == 0,
                  "Invalid env exception text");
            std::puts("PASS invalid-env rejected");
            return 0;
        }
        check(false, "Invalid env must throw");
    }

    const std::uint32_t TOC = 0x20000u;
    const std::uint32_t CONST_EA = 0x30000u;
    const std::uint32_t P_EA = 0x40000u;
    const std::uint32_t G_EA = 0x41000u;
    const std::uint32_t L_EA = 0x42000u;
    const std::uint32_t REF_EA = 0x43000u;
    setup_toc(TOC, CONST_EA, 0x3F800000u);

    ppu_context ctx{};
    ctx.gpr[2] = TOC;
    ctx.gpr[3] = P_EA;
    ctx.gpr[4] = G_EA;
    ctx.gpr[5] = L_EA;

    if (reference_mode) {
        g_original_calls = 0;
        motorstorm_calc_local_transform(&ctx);
        check(g_original_calls == 1, "Reference mode calls original");
        std::puts("PASS reference mode");
        return 0;
    }

    // 1. 10,000 randomized matrices across general, orthonormal-like, and corner floats: 0-ULP bit exact.
    for (int trial = 0; trial < 10000; ++trial) {
        const std::uint32_t w3 = (trial % 7 == 0) ? 0x40000000u : 0x3F800000u;
        setup_toc(TOC, CONST_EA, w3);
        const int mode = trial % 3;
        for (int i = 0; i < 16; ++i) {
            write_be_f32(P_EA + 4 * i, next_float(mode));
            write_be_f32(G_EA + 4 * i, next_float(mode));
        }
        std::memset(vm_base + L_EA, 0xA5, 64);
        std::memset(vm_base + REF_EA, 0x5A, 64);
        reference_calc_local(P_EA, G_EA, REF_EA, TOC);
        g_original_calls = 0;
        g_sync_calls = 0;
        const ppu_context saved_ctx = ctx;
        motorstorm_calc_local_transform(&ctx);
        check(g_original_calls == 0, "Supported finite trial must run native");
        check(g_sync_calls >= 4, "Native path must call vm_cpu_read_sync");
        check(std::memcmp(&saved_ctx, &ctx, sizeof(ctx)) == 0, "Context preserved");
        check(std::memcmp(vm_base + L_EA, vm_base + REF_EA, 64) == 0, "Bit-exact 64-byte matrix output");
    }

    // 2. Fallback guards: misaligned, aliased, non-finite, slowmem, spin-det, alias window, page kind, coh bitmap.
    auto expect_fallback = [&](const char* label, ppu_context test_ctx) {
        std::vector<std::uint8_t> before(vm_base + L_EA, vm_base + L_EA + 64);
        g_original_calls = 0;
        motorstorm_calc_local_transform(&test_ctx);
        check(g_original_calls == 1, label);
        check(std::memcmp(vm_base + L_EA, before.data(), 64) == 0, "Fallback writes no bytes");
    };

    // Misaligned r3, r4, r5
    { ppu_context c = ctx; c.gpr[3] = P_EA + 4; expect_fallback("Misaligned P falls back", c); }
    { ppu_context c = ctx; c.gpr[4] = G_EA + 8; expect_fallback("Misaligned G falls back", c); }
    { ppu_context c = ctx; c.gpr[5] = L_EA + 4; expect_fallback("Misaligned L falls back", c); }

    // Aliased L == P, L == G, partial overlap
    { ppu_context c = ctx; c.gpr[5] = P_EA; expect_fallback("L==P overlap falls back", c); }
    { ppu_context c = ctx; c.gpr[5] = G_EA + 32; expect_fallback("L overlaps G falls back", c); }

    // Non-finite input (NaN / Inf) in P or G
    {
        write_be_u32(P_EA + 8, 0x7FC00000u);
        expect_fallback("NaN in P falls back", ctx);
        write_be_f32(P_EA + 8, 1.0f);
        write_be_u32(G_EA + 52, 0x7F800000u);
        expect_fallback("Inf in G falls back", ctx);
        write_be_f32(G_EA + 52, 1.0f);
    }

    // Slow mode and spin detector
    ppu_fm_slow = 1; expect_fallback("ppu_fm_slow falls back", ctx); ppu_fm_slow = 0;
    ppu_fm_spin_det = 1; expect_fallback("ppu_fm_spin_det falls back", ctx); ppu_fm_spin_det = 0;

    // Alias window 0x45000000..0x50000000
    {
        const std::uint32_t old_size = ppu_vm_size;
        ppu_vm_size = 0;
        ppu_context c = ctx; c.gpr[3] = 0x45000000u;
        expect_fallback("Alias window falls back", c);
        ppu_vm_size = old_size;
    }

    // Routed page bit in ppu_fm_kind
    ppu_fm_kind[L_EA >> PPU_FM_PAGE_SHIFT] = 1;
    expect_fallback("Routed output page falls back", ctx);
    ppu_fm_kind[L_EA >> PPU_FM_PAGE_SHIFT] = 0;

#if !PPU_FM4
    // Coherency reservation on output line when PPU_FM4 == 0
    g_spu_coh_armed = 1;
    const std::uint32_t line = L_EA >> PPU_FM_COH_LINE_SHIFT;
    g_spu_coh_bitmap[line >> 3] |= static_cast<unsigned char>(1u << (line & 7));
    expect_fallback("Reserved coherency line falls back", ctx);
    g_spu_coh_bitmap[line >> 3] &= static_cast<unsigned char>(~(1u << (line & 7)));
    g_spu_coh_armed = 0;
#endif

    std::puts("PASS native_calc_local_transform: 10000 bit-exact matrix trials and all fallback guards");
    return 0;
}
