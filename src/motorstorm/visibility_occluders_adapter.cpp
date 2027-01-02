/* MS_NATIVE_OCCLUDERS: two parts of each visibility job (SPU image 210, debug US) without lifted code.
 *
 *   0       off (default)
 *   shadow  the lifted code runs, and each result is compared with the native one
 *   1       native
 *
 * 1. The occluder stage, 0x4C80 to 0x5957 (visibility_occluders.c). It reads main memory directly.
 * 2. The test of each chosen occluder behind each other one, 0xF084 to 0xF337. The job does nothing with
 *    its result: none of its blocks stores, and the code behind it takes over the number of occluders only,
 *    which the test does not change. The native form is the way past it.
 *
 * scripts/native_game_binding.py renames the lifted functions to game_original_... and lets the lifted
 * symbols call this file. Each call compares the code and the constants in the local store first.
 *
 * Lines to stderr: the mode once at the first entry, also with the switch off, and the totals at exit. Each
 * cause of a run of the lifted stage counts on its own. */
#include "visibility_occluders.h"
#include "spu_context.h"
#include "spu_inplace_merge.h"
#include "spu_jobmod_identity.h"
#include <atomic>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <memory>
#include <optional>

extern "C" {
void game_original_visibility_occluders(spu_context*);
void game_original_visibility_hidden(spu_context*);
void motorstorm_visibility_occluders(spu_context*);
void motorstorm_visibility_hidden(spu_context*);
void jobmod_056ac0eea1a6_e12270_spu_func_0000F084(spu_context*); /* the test, by its lifted name: calls this file */
void jobmod_056ac0eea1a6_e12270_spu_func_0000F338(spu_context*); /* behind the test */
/* Generated beside the renamed functions: the windows of code and constants are those of the disc. */
int game_visibility_occluders_code_matches(const spu_context*);
int game_visibility_hidden_code_matches(const spu_context*);
extern uint8_t* vm_base;
extern unsigned char g_vm_page_bitmap[65536 / 8]; /* spu_vm_pagemap.c: one bit for each 64 KiB that the DMA code knows */
uint32_t sysmem_spu_alias_fixup(uint32_t);
}

namespace {
enum class Mode { reference, shadow, native };
constexpr uint32_t kReturn = 0x44f8, kFrame = 592, kBehindTest = 0xf338;
constexpr uint32_t kBodies = 0x166b0, kBuffers = 0x27010, kLowestStack = 0x3b000;

/* Why the lifted stage ran in place of the native one. Each cause has its own count. */
enum class Cause : unsigned {
    ownership, interrupt, run, event, watch, caller, stack, allocator, code,
    /* The native stage did not run, in the order of MotorstormOccluderRefusal. */
    float_mode, list, buffers, counts, index, memory,
    /* In shadow the lifted stage did not return to its caller. */
    drain,
    amount
};
constexpr unsigned causes = unsigned(Cause::amount);
constexpr const char* const cause_names[causes] = {
    "local-store ownership", "interrupt state", "run state", "pending event", "local-store watch", "caller", "stack", "allocator", "code",
    "float mode", "body list", "buffer address", "body counts", "face or edge index", "memory page", "lifted stage did not return",
};
static_assert(unsigned(Cause::memory) - unsigned(Cause::float_mode) == unsigned(OCCLUDER_NO_MEMORY),
              "the causes of the native stage keep the order of MotorstormOccluderRefusal");

struct State;
void summary();

struct State {
    State() {
        /* One line at the first entry, also with the switch off: the proof that the wrapper is bound. */
        std::fprintf(stderr, "[native-occluders] mode=%s\n", mode == Mode::reference ? "0" : mode == Mode::native ? "1" : "shadow");
        std::atexit(summary);
    }
    const Mode mode = [] {
        const char* text = std::getenv("MS_NATIVE_OCCLUDERS");
        if (!text || !std::strcmp(text, "0")) return Mode::reference;
        if (!std::strcmp(text, "1")) return Mode::native;
        if (!std::strcmp(text, "shadow")) return Mode::shadow;
        std::fputs("[native-occluders] MS_NATIVE_OCCLUDERS must be 0, shadow or 1\n", stderr);
        std::abort();
    }();
    std::atomic<unsigned long long> completed{0}, tests_skipped{0}, compared{0}, tests{0};
    std::atomic<unsigned long long> by_cause[causes]{};

    /* One more run of the lifted stage. A cause prints its first 8, then each 4096. */
    void fallback(Cause cause, uint32_t bodies) {
        const auto count = ++by_cause[unsigned(cause)];
        if (count <= 8 || count % 4096 == 0)
            std::fprintf(stderr, "[native-occluders] ORIGINAL fallback=%llu reason=%s bodies=%u\n", count, cause_names[unsigned(cause)], bodies);
    }
    unsigned long long fallbacks() const {
        unsigned long long total = 0;
        for (const auto& count : by_cause) total += count.load();
        return total;
    }
};
State& state() { static State value; return value; }

/* The totals at exit: the stage, the way past the test, then each cause with a count. */
void summary() {
    const State& s = state();
    std::fprintf(stderr, "[native-occluders] exit completed=%llu fallbacks=%llu tests_skipped=%llu", s.completed.load(), s.fallbacks(),
                 s.tests_skipped.load());
    if (s.mode == Mode::shadow) std::fprintf(stderr, " shadow_compared=%llu", s.compared.load());
    std::fputc('\n', stderr);
    for (unsigned cause = 0; cause < causes; ++cause)
        if (const auto count = s.by_cause[cause].load(); count)
            std::fprintf(stderr, "[native-occluders] exit fallbacks=%llu reason=%s\n", count, cause_names[cause]);
}

[[noreturn]] void fail(const char* message) {
    std::fprintf(stderr, "NATIVE_OCCLUDERS_ERROR %s\n", message);
    std::abort();
}

/* Why the lifted stage has to run, or none. The stage has no channel and no interrupt of its own here. */
std::optional<Cause> refusal(const spu_context* ctx) {
    if (ctx->ls != ctx->ls_store) return Cause::ownership;
    if (ctx->irq_saved || !ctx->int_enable) return Cause::interrupt;
    if (ctx->status != SPU_STATUS_RUNNING) return Cause::run;
    const volatile uint32_t& events = ctx->event_status;
    if (ctx->list_stall_mask || (events & ctx->event_mask)) return Cause::event;
    if (g_spu_ls_watch_n > 0) return Cause::watch;
    if ((ctx->gpr[0]._u32[0] & SPU_LS_MASK) != kReturn) return Cause::caller;
    const uint32_t stack = ctx->gpr[1]._u32[0], arena = ctx->gpr[3]._u32[0];
    if ((stack & 15) || stack < kLowestStack || stack > SPU_LS_SIZE - 32) return Cause::stack;
    if (arena < kBuffers || arena > SPU_LS_SIZE - 20) return Cause::allocator;
    if (!game_visibility_occluders_code_matches(ctx)) return Cause::code;
    return std::nullopt;
}

/* The bytes that a GET would bring. A page that the DMA code has not used yet has no bit: the lifted stage
 * runs once then, and its commands set it. */
int read_memory(uint32_t local_address, uint32_t address, uint32_t size, void* owner) {
    address = sysmem_spu_alias_fixup(address);
    const uint64_t last = static_cast<uint64_t>(address) + size - 1;
    if (last > 0xffffffffu) return 0;
    for (uint32_t page : {address >> 16, static_cast<uint32_t>(last >> 16)})
        if (!(g_vm_page_bitmap[page >> 3] >> (page & 7) & 1)) return 0;
    std::memcpy(static_cast<uint8_t*>(owner) + local_address, vm_base + address, size);
    return 1;
}

bool run_native(spu_context* ctx, MotorstormOccluderRefusal* refusal) {
    const uint32_t arena = ctx->gpr[3]._u32[0], first = stage_be32(ctx->ls + arena + 12);
    if (!motorstorm_visibility_occluder_stage(ctx->ls, arena, read_memory, ctx->ls, refusal)) return false;
    /* SPU_INPLACE_MERGE: what it remembers of the buffers ends here, as with the commands of the lifted stage. */
    const uint32_t end = stage_be32(ctx->ls + arena + 12);
    if (end > first) spu_ipm_invalidate(ctx, first, end - first);
    return true;
}

/* The cause of a native stage that did not run. */
Cause stage_cause(MotorstormOccluderRefusal refusal) { return Cause(unsigned(Cause::float_mode) + refusal); }

/* The lifted stage on the live context, the native one on a copy of the local store from before. */
void run_both(spu_context* ctx) {
    auto before = std::make_unique<spu_context>();
    std::memcpy(before.get(), ctx, sizeof(*ctx));
    uint8_t* const native = before->ls_store;
    const uint32_t stack = ctx->gpr[1]._u32[0], arena = ctx->gpr[3]._u32[0];
    MotorstormOccluderRefusal refused;
    const bool ran = motorstorm_visibility_occluder_stage(native, arena, read_memory, native, &refused);
    game_original_visibility_occluders(ctx);
    spu_drain_call(ctx, kReturn);
    const uint32_t bodies = stage_be32(ctx->ls + kBodies);
    /* An interrupt handler or a stop inside the lifted stage ends its run at another address. Then the lifted
     * stage did not finish, and there is nothing to compare. */
    if ((ctx->pc & SPU_LS_MASK) != kReturn) { state().fallback(Cause::drain, bodies); return; }
    if (!ran) { state().fallback(stage_cause(refused), bodies); return; }
    /* A function keeps r0, r1 and r80 to r127. The rest is free, and so is its own dead frame and the link
     * slot in the frame of its caller. */
    if (std::memcmp(before->gpr, ctx->gpr, 2 * sizeof(ctx->gpr[0])) ||
        std::memcmp(&before->gpr[80], &ctx->gpr[80], 48 * sizeof(ctx->gpr[0]))) fail("the lifted stage changed a saved register");
    for (uint32_t i = 0; i < SPU_LS_SIZE; ++i) {
        if (native[i] == ctx->ls[i] || (i >= stack - kFrame && i < stack) || (i >= stack + 16 && i < stack + 32)) continue;
        std::fprintf(stderr, "NATIVE_OCCLUDERS_SHADOW_MISMATCH address=0x%05X native=%02X lifted=%02X bodies=%u\n", i,
                     native[i], ctx->ls[i], stage_be32(ctx->ls + kBodies));
        std::abort();
    }
    const auto count = ++state().compared;
    if (count == 1 || count % 4096 == 0)
        std::fprintf(stderr, "[native-occluders] SHADOW compared=%llu fallbacks=%llu\n", count, state().fallbacks());
}

/* The lifted test runs up to its end. Then the local store and the registers that live on are as before. */
void run_test(spu_context* ctx) {
    auto before = std::make_unique<spu_context>();
    std::memcpy(before.get(), ctx, sizeof(*ctx));
    const uint32_t hops = spu_hops_single(ctx, 1);   /* this loop follows the jumps one by one */
    for (void (*next)(spu_context*) = game_original_visibility_hidden; (ctx->pc & SPU_LS_MASK) != kBehindTest;) {
        g_spu_trampoline_fn = nullptr;
        next(ctx);
        next = g_spu_trampoline_fn;
        if (!next) fail("the test of hidden occluders stopped");
        /* It starts anew for each occluder. */
        if (next == jobmod_056ac0eea1a6_e12270_spu_func_0000F084) next = game_original_visibility_hidden;
    }
    spu_hops_single(ctx, hops);
    if (std::memcmp(before->ls_store, ctx->ls_store, sizeof(ctx->ls_store)) ||
        std::memcmp(before->gpr, ctx->gpr, 2 * sizeof(ctx->gpr[0])) ||
        std::memcmp(&before->gpr[21], &ctx->gpr[21], sizeof(ctx->gpr[0])) ||
        std::memcmp(&before->gpr[80], &ctx->gpr[80], 48 * sizeof(ctx->gpr[0]))) fail("the test of hidden occluders changed something");
    const auto count = ++state().tests;
    if (count == 1 || count % 4096 == 0) std::fprintf(stderr, "[native-occluders] SHADOW tests=%llu\n", count);
}
} // namespace

extern "C" void motorstorm_visibility_occluders(spu_context* ctx) {
    State& s = state();
    if (s.mode == Mode::reference) { game_original_visibility_occluders(ctx); return; }
    std::optional<Cause> cause = refusal(ctx);
    if (!cause && s.mode == Mode::shadow) { run_both(ctx); return; }
    MotorstormOccluderRefusal refused;
    if (!cause && !run_native(ctx, &refused)) cause = stage_cause(refused);
    if (cause) {
        s.fallback(*cause, stage_be32(ctx->ls + kBodies));
        game_original_visibility_occluders(ctx);
        return;
    }
    const auto count = ++s.completed;
    if (count == 1 || count % 65536 == 0)
        std::fprintf(stderr, "[native-occluders] completed=%llu fallbacks=%llu\n", count, s.fallbacks());
    SPU_RET(ctx);
}

extern "C" void motorstorm_visibility_hidden(spu_context* ctx) {
    State& s = state();
    if (s.mode == Mode::reference || ctx->ls != ctx->ls_store || !game_visibility_hidden_code_matches(ctx)) {
        game_original_visibility_hidden(ctx);
        return;
    }
    if (s.mode == Mode::shadow) run_test(ctx);
    else ++s.tests_skipped;   /* the lifted test does not run */
    ctx->pc = kBehindTest;
    g_spu_trampoline_fn = jobmod_056ac0eea1a6_e12270_spu_func_0000F338;
}
