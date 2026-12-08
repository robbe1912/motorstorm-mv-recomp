/* Fixture for vendor/ps3recomp/runtime/ppu/ppu_flat_lookup.h and the
 * registry/dispatch slices of vendor/ps3recomp/runtime/ppu/ppu_loader.cpp. */
#include <atomic>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <thread>
#include <vector>

#include "ppu_flat_lookup.h"

struct ppu_context {
    uint64_t gpr[32];
    uint64_t ctr;
};
typedef void (*ppu_fn)(ppu_context*);

struct IcallConfig {
    bool diagnostics;
    bool tocfix;
};

static IcallConfig g_icall{false, false};
static thread_local int g_icall_depth = 0;
static thread_local ppu_context* g_active_ctx = nullptr;
static thread_local void (*g_trampoline_fn)(void*) = nullptr;

static int g_diag_calls = 0;
static int g_slow_calls = 0;
static int g_tramp_calls = 0;
static uint32_t g_tramp_seen_toc = 0;
static volatile int g_sink = 0;

static void ps3_indirect_call_diagnostic(ppu_context*) { g_diag_calls++; }
template<bool Diagnose>
static void ps3_indirect_call_impl(ppu_context*) { g_slow_calls++; }

#include PPU_FLAT_SLICE

static void tramp_target(void* raw)
{
    ppu_context* ctx = (ppu_context*)raw;
    g_tramp_calls++;
    g_tramp_seen_toc = (uint32_t)ctx->gpr[2];
}

static void fn_a(ppu_context* ctx) { g_sink = 1; if (ctx) ctx->gpr[3] = 0xAAu; }
static void fn_b(ppu_context* ctx) { g_sink = 2; if (ctx) ctx->gpr[3] = 0xBBu; }
static void fn_c(ppu_context* ctx) { g_sink = 3; if (ctx) ctx->gpr[3] = 0xCCu; }
static void fn_d(ppu_context* ctx) { g_sink = 4; if (ctx) ctx->gpr[3] = 0xDDu; }
static void fn_e(ppu_context* ctx) { g_sink = 5; if (ctx) ctx->gpr[3] = 0xEEu; }
static void fn_f(ppu_context* ctx) { g_sink = 6; if (ctx) ctx->gpr[3] = 0xFFu; }
static void fn_tramp(ppu_context* ctx)
{
    g_sink = 7;
    ctx->gpr[2] = 0xBAD00000u;
    g_trampoline_fn = tramp_target;
}

static int fail(const char* msg)
{
    std::fprintf(stderr, "FAIL: %s\n", msg);
    return 1;
}

int main()
{
    if (fn_a == fn_b || fn_b == fn_e || fn_d == fn_e || fn_e == fn_f)
        return fail("distinct test functions folded to identical addresses");

    /* Empty table misses all addresses. */
    const uint32_t probes[] = {
        0u, 4u, 0x00010200u, 0x00D2ABE0u, 0x00FFFFFCu,
        0x01000000u, 0x30014DC4u, 0xFFFFFFFCu, 0x00010201u, 0x00010202u, 0x00010203u
    };
    for (uint32_t a : probes) {
        if (ppu_flat_get(&g_fn_flat, a) != nullptr)
            return fail("empty flat table returned non-null");
        if (ppu_lookup(a) != nullptr || ppu_lookup_icall(a) != nullptr)
            return fail("empty lookup returned non-null");
    }

    /* Address 0 must never populate slot 0. */
    ppu_flat_put(&g_fn_flat, 0u, (void*)fn_a);
    if (ppu_flat_get(&g_fn_flat, 0u) != nullptr)
        return fail("address 0 entered flat table");

    /* Low aligned addresses populate flat table and resolve through flat path. */
    ppu_register_function(0x00000004u, fn_a);
    ppu_register_function(0x00010200u, fn_b);
    ppu_register_function(0x00D2ABE0u, fn_c);
    ppu_register_function(0x00FFFFFCu, fn_d);
    if (ppu_flat_get(&g_fn_flat, 0x00010200u) != (void*)fn_b)
        return fail("low address missing from flat table");
    if (ppu_lookup(0x00010200u) != fn_b || ppu_lookup_icall(0x00010200u) != fn_b)
        return fail("lookup failed for low address");

    /* Overwrite updates flat table immediately. */
    ppu_register_function(0x00010200u, fn_e);
    if (ppu_flat_get(&g_fn_flat, 0x00010200u) != (void*)fn_e)
        return fail("overwrite did not update flat table");
    if (ppu_lookup(0x00010200u) != fn_e || ppu_lookup_icall(0x00010200u) != fn_e)
        return fail("overwrite did not update lookups");

    /* Misaligned and high PRX addresses stay out of flat table and hit hash fallback. */
    for (uint32_t off = 1u; off <= 3u; ++off) {
        const uint32_t bad = 0x00010200u + off;
        ppu_register_function(bad, fn_f);
        if (ppu_flat_get(&g_fn_flat, bad) != nullptr)
            return fail("misaligned address hit flat table");
        if (ppu_flat_get(&g_fn_flat, 0x00010200u) != (void*)fn_e)
            return fail("misaligned write clobbered aligned slot");
        if (ppu_lookup(bad) != fn_f)
            return fail("misaligned address missed hash fallback");
    }
    const uint32_t highs[] = { 0x01000000u, 0x01010200u, 0x30014DC4u, 0xFFFFFFFCu };
    for (uint32_t h : highs) {
        ppu_register_function(h, fn_f);
        if (ppu_flat_get(&g_fn_flat, h) != nullptr)
            return fail("high address hit flat table");
        if (ppu_lookup(h) != fn_f || ppu_lookup_icall(h) != fn_f)
            return fail("high address missed hash fallback");
    }

    /* Verify both ppu_lookup and ppu_lookup_icall check flat table first. */
    const uint32_t flat_only = 0x00040000u;
    ppu_register_function(flat_only, fn_a);
    ppu_flat_put(&g_fn_flat, flat_only, nullptr);
    /* Prime t_ic cache with fn_a from hash table while flat slot is null. */
    if (ppu_lookup_icall(flat_only) != fn_a)
        return fail("icall fallback did not prime from hash table");
    /* Put fn_d into flat slot without bumping g_fn_gen: flat-first must win. */
    ppu_flat_put(&g_fn_flat, flat_only, (void*)fn_d);
    if (ppu_lookup(flat_only) != fn_d)
        return fail("ppu_lookup bypassed flat table");
    if (ppu_lookup_icall(flat_only) != fn_d)
        return fail("ppu_lookup_icall bypassed flat table");
    ppu_flat_put(&g_fn_flat, flat_only, nullptr);

    /* ps3_indirect_call fast path: low registered target executes directly without slow fallback. */
    ppu_context ctx{};
    ctx.ctr = 0x00010200u;
    ctx.gpr[2] = 0x00E9A128u;
    g_icall = {false, false};
    g_active_ctx = nullptr;
    g_icall_depth = 0;
    g_diag_calls = 0;
    g_slow_calls = 0;
    ps3_indirect_call(&ctx);
    if (ctx.gpr[3] != 0xEEu || g_slow_calls != 0 || g_diag_calls != 0)
        return fail("fast path did not dispatch low target directly");
    if (g_active_ctx != &ctx || g_icall_depth != 0)
        return fail("fast path did not maintain active context or depth");

    /* Trampoline drain with tocfix restores caller TOC before tail link. */
    ppu_register_function(0x00020000u, fn_tramp);
    ctx.ctr = 0x00020000u;
    ctx.gpr[2] = 0x00E9A128u;
    g_icall = {false, true};
    g_tramp_calls = 0;
    g_tramp_seen_toc = 0;
    ps3_indirect_call(&ctx);
    if (g_tramp_calls != 1 || g_tramp_seen_toc != 0x00E9A128u || g_icall_depth != 0)
        return fail("fast path trampoline drain or tocfix failed");

    /* Depth > 4000 falls back to ps3_indirect_call_impl<false>. */
    ctx.ctr = 0x00010200u;
    ctx.gpr[3] = 0u;
    g_icall = {false, false};
    g_icall_depth = 4001;
    g_slow_calls = 0;
    ps3_indirect_call(&ctx);
    if (g_slow_calls != 1 || ctx.gpr[3] != 0u)
        return fail("depth guard did not fall back to slow path");
    g_icall_depth = 0;

    /* Address 0 and PRX addresses fall back to ps3_indirect_call_impl<false>. */
    ctx.ctr = 0u;
    g_slow_calls = 0;
    ps3_indirect_call(&ctx);
    if (g_slow_calls != 1)
        return fail("address 0 did not fall back to slow path");

    ctx.ctr = 0x30014DC4u;
    g_slow_calls = 0;
    ps3_indirect_call(&ctx);
    if (g_slow_calls != 1)
        return fail("PRX target did not fall back to slow path");

    /* Diagnostics enabled delegates to ps3_indirect_call_diagnostic. */
    g_icall = {true, false};
    ctx.ctr = 0x00010200u;
    g_diag_calls = 0;
    g_slow_calls = 0;
    ps3_indirect_call(&ctx);
    if (g_diag_calls != 1 || g_slow_calls != 0)
        return fail("diagnostics mode did not route to diagnostic handler");

    /* Multi-threaded publish + overwrite + lookup stress test. */
    constexpr uint32_t kBase = 0x00200000u;
    constexpr uint32_t kCount = 2048u;
    std::atomic<bool> done{false};
    std::atomic<int> bad_reads{0};
    std::vector<std::thread> readers;
    for (int t = 0; t < 4; ++t) {
        readers.emplace_back([&]() {
            while (!done.load(std::memory_order_acquire)) {
                for (uint32_t k = 0; k < kCount; ++k) {
                    void* p = ppu_flat_get(&g_fn_flat, kBase + k * 4u);
                    if (p != nullptr && p != (void*)fn_a && p != (void*)fn_b)
                        bad_reads.fetch_add(1, std::memory_order_relaxed);
                }
            }
        });
    }
    for (uint32_t k = 0; k < kCount; ++k)
        ppu_flat_put(&g_fn_flat, kBase + k * 4u, (void*)fn_a);
    for (uint32_t k = 0; k < kCount; ++k)
        ppu_flat_put(&g_fn_flat, kBase + k * 4u, (void*)fn_b);
    done.store(true, std::memory_order_release);
    for (auto& th : readers) th.join();
    if (bad_reads.load() != 0)
        return fail("concurrent reader saw torn pointer");
    for (uint32_t k = 0; k < kCount; ++k) {
        if (ppu_flat_get(&g_fn_flat, kBase + k * 4u) != (void*)fn_b)
            return fail("final concurrent value mismatch");
    }

    std::printf("PASS\n");
    return 0;
}
