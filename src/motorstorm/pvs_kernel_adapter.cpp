/* Entry of the native kernel of the PVS job (SPU image 210, spupvs). PvsKernel-5.

   scripts/native_game_binding.py binds each entry to one lifted function head of the generated
   unit jobmod_056ac0eea1a6_e12270. The binding gives the lifted function the name
   game_original_pvs_XXXX. A wrapper with the lifted name calls motorstorm_pvs_entry_XXXX
   (pvs_kernel.c). game_pvs_XXXX_code_matches compares the code in the local store with the bytes
   of the original ELF.

   The kernel (pvs_kernel.c, made by temp/pvskernel/p5_gen.py) runs the statements of the lifted
   functions of the job image. A direct call is a C call. A jump is a tail call. The lifted functions
   with a channel, a DMA command, a stop or a halt stay lifted. A call of such a function runs in
   the lifted call bracket (vu_lcall, vu_icall_lifted of pvs_kernel.c). A jump to such a function at
   kernel depth 0 runs the lifted function (vu_leaf_run). The kernel goes on natively when that
   function ends in a jump to a held function (vu_follow). One kernel run covers the job main from
   its entry to its return.

   The kernel ends in one of these ways. ctx then holds the state of the lifted path at that point:
     RETURN    a return at kernel depth 0. pc is the return address. The trampoline is
               spu_indirect_branch when host_depth is 0 (the state of SPU_RET).
     JUMP      a jump to lifted code at depth 0. The lifted function of the target is the trampoline.
     INDIRECT  a jump through a register with a change of the interrupt state. spu_indirect_branch is
               the trampoline.
     DONE      the code reached the return address of the drain. That drain returns.
     STOP      the kernel stopped and gave the code to the lifted drain: an interrupt is pending at
               the target of a jump, lifted code left the state of an interrupt, the test hook fired,
               or lifted code at depth 0 did not end in a jump to a held function. pc is that point
               and the trampoline is the state of the lifted path. stop_reason tells why. Each lifted
               statement before that point is complete, and no statement after it.
   With MS_NATIVE_PVS_STOP_LOG=1 each counter line is followed by the stop sites of the kernel:
   the stop address, the stop reason, the event bits pending at the stop and the count.
   The drain that called the entry (spu_drain_call) goes on from that state on its normal path. It
   takes a pending interrupt before it dispatches pc. The lifted path never runs the entry a second
   time: lifted code can have sent a DMA command inside the kernel run. The adapter puts nothing
   back and restarts nothing.

   The lifted code runs from its first statement when the mode is off or when the admission refuses
   the context.

   Entries of the adapter: index 0 is 0x4030, the job entry of the policy module. Index 1 is 0x43C0,
   the job main: lifted 0x4238 calls it after its tag wait. The kernel does not hold 0x4218 and 0x4238
   (channel operations), so a run of index 0 stops at 0x4238 and lifted 0x4238 calls index 1. The
   counters, the stop sites and the time counters belong to one entry.

   The PM service (SPU_PM_NATIVE_SVC=1) does not refuse the kernel. The kernel holds job image code
   only. It reaches the lifted code of a service through the bracket of a lifted call (drain_ret_pc and
   host_depth as the lifted call sets them), and spu_indirect_branch makes the admission of the service
   with the same state on both paths (pm_svc_call_ok of spu_channels.c).

   Time counters: each call that is not a reference run adds its microseconds to one class of its
   entry. us_return: exit RETURN or DONE. us_interrupt: stop with reason interrupt. us_lifted: stop
   with reason lifted. us_other: the other stops and a shadow run. us_refused: a refusal. A class
   holds the admission of its calls. The counters line ends with the five sums and wall_us, the clock
   of the line less the clock of the first timed call. The reference mode has no timed call.

   MS_NATIVE_PVS selects the mode. Absent or "0": lifted code only. "1": kernel. "shadow": the
   kernel runs on a private copy of the context, and the lifted code runs on the live registered
   context. Lifted code on a copy has real effects (DMA commands, channels, policy services), so
   the kernel copy stops before the first lifted code. The lifted entry then runs one time on the
   live context. The compare runs only when the kernel run on the copy is complete with no lifted
   code. It ignores the address of the local store, the step counter, and a reservation loss by a
   peer. A difference counts and prints a line. The program goes on with the result of the lifted
   code. The live context is never replaced by a copy. */
#include "spu_context.h"
#include "spu_coherency.h"
#include "pvs_kernel.h"
#include "spu_native_owned.h"

#include <atomic>
#include <chrono>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <exception>
#include <filesystem>
#include <new>
#include <string>
#include <utility>

extern "C" {
void game_original_pvs_4030(spu_context* ctx);
int game_pvs_4030_code_matches(const spu_context* ctx);
void game_original_pvs_43C0(spu_context* ctx); /* the lifted job main */
}

/* The clock of the time counters, in microseconds. scripts/check_pvs_body_entry.py sets its own. */
#ifndef MOTORSTORM_PVS_CLOCK_US
#define MOTORSTORM_PVS_CLOCK_US() \
    static_cast<uint64_t>(std::chrono::duration_cast<std::chrono::microseconds>( \
        std::chrono::steady_clock::now().time_since_epoch()).count())
#endif

namespace {

constexpr uint32_t kImage = 0x4000;       /* image 210 is at 0x4000..0x164F0 of the local store */
constexpr int kImageId = 210;
constexpr uint32_t kImageEnd = 0x16500;
constexpr uint32_t kLsSize = 0x40000;
constexpr uint32_t kLsMask = kLsSize - 1u;

struct Entry {
    uint32_t address;
    void (*original)(spu_context* ctx);
    int (*matches)(const spu_context* ctx);
};

const Entry kEntries[] = {
    {0x4030u, game_original_pvs_4030, game_pvs_4030_code_matches},
    {0x43C0u, game_original_pvs_43C0, game_pvs_4030_code_matches}, /* the windows of entry 0 cover 0x43C0 */
};
constexpr uint32_t kEntryCount = static_cast<uint32_t>(sizeof(kEntries) / sizeof(kEntries[0]));
static_assert(kEntryCount == 2);

uint32_t env_mode() {
    const char* text = std::getenv("MS_NATIVE_PVS");
    if (text && !std::strcmp(text, "1")) return MOTORSTORM_PVS_NATIVE;
    return text && !std::strcmp(text, "shadow") ? MOTORSTORM_PVS_SHADOW : MOTORSTORM_PVS_REFERENCE;
}

std::atomic<uint32_t> g_mode{env_mode()};
/* The counters of each entry: index 0 the job entry 0x4030, index 1 the job main 0x43C0. */
std::atomic<uint64_t> g_calls[kEntryCount] = {0, 0}, g_kernel[kEntryCount] = {0, 0},
    g_compared[kEntryCount] = {0, 0}, g_fallbacks[kEntryCount] = {0, 0}, g_stops[kEntryCount] = {0, 0},
    g_mismatches[kEntryCount] = {0, 0}, g_pure[kEntryCount] = {0, 0};
std::atomic<uint64_t> g_exits[kEntryCount][7] = {{0, 0, 0, 0, 0, 0, 0}, {0, 0, 0, 0, 0, 0, 0}}; /* kernel runs by exit kind */
std::atomic<uint64_t> g_leaf[kEntryCount][2] = {{0, 0}, {0, 0}};                             /* sum of leaves and of follows */
std::atomic<uint64_t> g_stop_reasons[kEntryCount][MOTORSTORM_PVS_STOP_COUNT] = {{0, 0, 0, 0, 0, 0}, {0, 0, 0, 0, 0, 0}};

/* The stop sites of the kernel, a diagnostic table for MS_NATIVE_PVS_STOP_LOG=1: the stop address,
   the stop reason and the event bits that were pending at the stop. 64 sites; a site beyond them
   counts as other. */
struct StopSite {
    uint32_t address;
    uint32_t reason;
    uint32_t events;
    uint64_t count;
};
StopSite g_stop_sites[kEntryCount][64] = {};
uint64_t g_stop_other[kEntryCount] = {0, 0};
std::atomic<uint32_t> g_stop_lock{0};

/* 1 when MS_NATIVE_PVS_STOP_LOG is "1". The stop site table is written and printed then only. */
uint32_t stop_log() {
    static const uint32_t on = [] {
        const char* text = std::getenv("MS_NATIVE_PVS_STOP_LOG");
        return text && !std::strcmp(text, "1") ? 1u : 0u;
    }();
    return on;
}

void print_stop_sites(uint32_t index);

/* The name of a stop reason of the kernel. */
const char* stop_name(uint32_t reason) {
    switch (reason) {
        case MOTORSTORM_PVS_STOP_INTERRUPT: return "interrupt";
        case MOTORSTORM_PVS_STOP_DEFER: return "defer";
        case MOTORSTORM_PVS_STOP_TEST: return "test";
        case MOTORSTORM_PVS_STOP_LIFTED: return "lifted";
        case MOTORSTORM_PVS_STOP_STATE: return "state";
        case MOTORSTORM_PVS_STOP_LEAF: return "leaf";
        default: return "other";
    }
}

/* The exit of the last kernel run of the thread, and the address of its stop. */
thread_local uint32_t t_exit_kind = 0, t_stop_pc = 0;

/* The test hook of the binding check: the kernel stops at the first jump to this address. It fires
   one time on a thread. */
thread_local uint32_t t_test_stop = 0;

struct alignas(64) Box {
    spu_context context;
};

/* Storage of one thread. A thread runs one SPU context at a time. The thread frees the storage
   when it ends. */
struct Storage {
    Box* boxes = nullptr; /* shadow mode: the entry copy and the kernel copy */
    unsigned depth = 0;   /* 1 while a shadow run is active on this thread */
    ~Storage() { delete[] boxes; }
};

thread_local Storage value;

/* The part of the image check that refuses, as text for the refusal line. */
const char* overlay_reason(const spu_context* ctx) {
    static thread_local char text[96];
    if (ctx->interp_span_lo < ctx->interp_span_hi) return "interpreter span";
    for (const auto& span : ctx->resident_code) {
        if (!span.image_id || span.lsa >= kImageEnd || span.lsa + span.size <= kImage) continue;
        snprintf(text, sizeof text, "resident overlay: image %d rel %u at 0x%05X size 0x%X", span.image_id, span.rel, span.lsa, span.size);
        return text;
    }
    return "resident overlay";
}

/* The reason why the lifted code must run, or 0. The kernel is exact for the states that pass. */
const char* admission(spu_context* ctx, uint32_t index, uint32_t mode) {
    if (!kEntries[index].matches(ctx)) return "code identity";
    if (!ctx->policy_mode || ctx->ls != ctx->ls_store || ctx->status != SPU_STATUS_RUNNING) return "context policy";
    if (ctx->irq_frame || ctx->irq_saved) return "interrupt state";
    if (ctx->list_stall_mask || (ctx->int_enable && (ctx->event_status & ctx->event_mask))) return "pending event";
    if (ctx->interp_span_lo < ctx->interp_span_hi) return "interpreter span";
    if (g_spu_ls_gate < 0) spu_ls_gate_init();
    if (g_spu_ls_gate != 0 || g_spu_smc_watch > 0 || g_spu_ls_watch_n > 0) return "local store probe";
    if (!spu_native_owned_run_ok(ctx, kEntries[index].address)) return "owned stop list";
    if (!motorstorm_pvs_image_is_plain(ctx)) return overlay_reason(ctx);
    if (mode == MOTORSTORM_PVS_SHADOW && !(ctx->drain_ret_pc & kLsMask)) return "no drain return address";
    return nullptr;
}

/* The lifted function of the entry runs from its first statement. `reason`: why the kernel did not
   run. */
void lifted(spu_context* ctx, uint32_t index, const char* reason) {
    const uint64_t n = ++g_fallbacks[index];
    if (n <= 8 || n % 4096 == 0)
        fprintf(stderr, "[native-pvs] entry=%05X fallback=%llu reason=%s pc=%05X\n", kEntries[index].address,
                static_cast<unsigned long long>(n), reason, ctx->pc & kLsMask);
    kEntries[index].original(ctx);
}


/* The lines of an entry start with its prefix. g_us holds the time counters of an entry by class
   (time_class, then the shadow runs, then the refusals). g_wall0 is the clock of the first timed
   call. */
constexpr const char* kPrefix[kEntryCount] = {"[native-pvs] ", "[native-pvs] body "};
std::atomic<uint64_t> g_us[kEntryCount][5] = {{0, 0, 0, 0, 0}, {0, 0, 0, 0, 0}};
std::atomic<uint64_t> g_wall0{0};
std::atomic<uint32_t> g_wall_set{0};

uint64_t relaxed(const std::atomic<uint64_t>& value) { return value.load(std::memory_order_relaxed); }

void load_exits(uint32_t index, uint64_t out[7]) {
    for (unsigned i = 0; i < 7; ++i) out[i] = relaxed(g_exits[index][i]);
}

void load_leaf(uint32_t index, uint64_t out[2 + MOTORSTORM_PVS_STOP_COUNT]) {
    out[0] = relaxed(g_leaf[index][0]);
    out[1] = relaxed(g_leaf[index][1]);
    for (unsigned i = 0; i < MOTORSTORM_PVS_STOP_COUNT; ++i) out[2 + i] = relaxed(g_stop_reasons[index][i]);
}

/* The time class of a complete kernel run: 0 return, 1 stop with reason interrupt, 2 stop with
   reason lifted, 3 the other stops. */
unsigned time_class(const MotorstormPvsState& state) {
    if (state.exit_kind == MOTORSTORM_PVS_EXIT_RETURN || state.exit_kind == MOTORSTORM_PVS_EXIT_DONE) return 0;
    if (state.exit_kind == MOTORSTORM_PVS_EXIT_STOP && state.stop_reason == MOTORSTORM_PVS_STOP_INTERRUPT) return 1;
    if (state.exit_kind == MOTORSTORM_PVS_EXIT_STOP && state.stop_reason == MOTORSTORM_PVS_STOP_LIFTED) return 2;
    return 3;
}

/* Adds the time of a call, from t0 to now, to a class of its entry. */
void add_time(uint32_t index, unsigned kind, uint64_t t0) {
    g_us[index][kind].fetch_add(MOTORSTORM_PVS_CLOCK_US() - t0, std::memory_order_relaxed);
}

/* The clock of the first timed call. Threads of the first call store one value. */
void note_wall(uint64_t now) {
    uint32_t expected = 0;
    if (g_wall_set.compare_exchange_strong(expected, 1u, std::memory_order_relaxed))
        g_wall0.store(now, std::memory_order_relaxed);
}

/* The microseconds since the first timed call. 0 before the first timed call. */
uint64_t elapsed_us() {
    return g_wall_set.load(std::memory_order_relaxed) ? MOTORSTORM_PVS_CLOCK_US() - relaxed(g_wall0) : 0;
}

/* The counters line of an entry: at the first call and then each 4096 calls. */
void report(uint32_t index) {
    const uint64_t calls = relaxed(g_calls[index]);
    if (calls == 1 || calls % 4096 == 0) {
        uint64_t exits[7], leaf[2 + MOTORSTORM_PVS_STOP_COUNT], us[5];
        load_exits(index, exits);
        load_leaf(index, leaf);
        for (unsigned i = 0; i < 5; ++i) us[i] = relaxed(g_us[index][i]);
        const uint64_t wall = elapsed_us();
        using ull = unsigned long long;
        fprintf(stderr,
                "%scalls=%llu kernel=%llu returns=%llu stops=%llu stop_interrupt=%llu stop_defer=%llu "
                "stop_test=%llu stop_lifted=%llu stop_state=%llu stop_leaf=%llu compared=%llu fallbacks=%llu "
                "mismatches=%llu "
                "shadow_lifted=%llu leaves=%llu follows=%llu us_return=%llu us_interrupt=%llu us_lifted=%llu "
                "us_other=%llu us_refused=%llu wall_us=%llu\n",
                kPrefix[index], static_cast<ull>(calls), static_cast<ull>(relaxed(g_kernel[index])),
                static_cast<ull>(exits[MOTORSTORM_PVS_EXIT_RETURN]), static_cast<ull>(relaxed(g_stops[index])),
                static_cast<ull>(leaf[2 + MOTORSTORM_PVS_STOP_INTERRUPT]),
                static_cast<ull>(leaf[2 + MOTORSTORM_PVS_STOP_DEFER]),
                static_cast<ull>(leaf[2 + MOTORSTORM_PVS_STOP_TEST]),
                static_cast<ull>(leaf[2 + MOTORSTORM_PVS_STOP_LIFTED]),
                static_cast<ull>(leaf[2 + MOTORSTORM_PVS_STOP_STATE]),
                static_cast<ull>(leaf[2 + MOTORSTORM_PVS_STOP_LEAF]),
                static_cast<ull>(relaxed(g_compared[index])), static_cast<ull>(relaxed(g_fallbacks[index])),
                static_cast<ull>(relaxed(g_mismatches[index])), static_cast<ull>(relaxed(g_pure[index])),
                static_cast<ull>(leaf[0]), static_cast<ull>(leaf[1]), static_cast<ull>(us[0]),
                static_cast<ull>(us[1]), static_cast<ull>(us[2]), static_cast<ull>(us[3]),
                static_cast<ull>(us[4]), static_cast<ull>(wall));
        if (stop_log()) print_stop_sites(index);
    }
}

/* The kernel returned 0: it has no exit state. The generator makes this unreachable (a start
   address that is not an entry). The adapter cannot continue from an unknown state. */
[[noreturn]] void no_exit_state() {
    fprintf(stderr, "NATIVE_PVS_ERROR the kernel returned without an exit state\n");
    std::abort();
}

/* The state of a kernel run. The test hook goes into the state of each run. */
MotorstormPvsState start(spu_context* ctx) {
    MotorstormPvsState state{};
    state.r0 = ctx->drain_ret_pc & kLsMask;
    state.owned = spu_native_owned_policy(ctx) ? 1u : 0u;
    state.host_depth0 = ctx->host_depth;
    state.test_stop = t_test_stop;
    return state;
}

/* One stop of the kernel of an entry in the stop site table of the entry. The context holds the
   state of the stop: the event bits are those that the lifted drain sees first. */
void note_stop(const spu_context& ctx, const MotorstormPvsState& state, uint32_t index) {
    const uint32_t events = ctx.event_status & ctx.event_mask;
    while (g_stop_lock.exchange(1, std::memory_order_acquire)) {}
    StopSite* const sites = g_stop_sites[index];
    unsigned free = 64;
    for (unsigned i = 0; i < 64; ++i) {
        const StopSite& site = sites[i];
        if (site.count == 0) {
            if (i < free) free = i;
        } else if (site.address == state.bail_pc && site.reason == state.stop_reason && site.events == events) {
            ++sites[i].count;
            g_stop_lock.store(0, std::memory_order_release);
            return;
        }
    }
    if (free < 64) sites[free] = StopSite{state.bail_pc, state.stop_reason, events, 1};
    else ++g_stop_other[index];
    g_stop_lock.store(0, std::memory_order_release);
}

/* The stop sites of the kernel of an entry, the largest count first. */
void print_stop_sites(uint32_t index) {
    StopSite copy[64];
    while (g_stop_lock.exchange(1, std::memory_order_acquire)) {}
    for (unsigned i = 0; i < 64; ++i) copy[i] = g_stop_sites[index][i];
    const uint64_t other = g_stop_other[index];
    g_stop_lock.store(0, std::memory_order_release);
    unsigned order[64], n = 0;
    for (unsigned i = 0; i < 64; ++i)
        if (copy[i].count) order[n++] = i;
    for (unsigned a = 1; a < n; ++a) { /* insertion sort by the count, largest first */
        const unsigned key = order[a];
        unsigned b = a;
        while (b > 0 && copy[order[b - 1]].count < copy[key].count) {
            order[b] = order[b - 1];
            --b;
        }
        order[b] = key;
    }
    for (unsigned i = 0; i < n; ++i) {
        const StopSite& site = copy[order[i]];
        fprintf(stderr, "%sstop site=%05X reason=%s events=%03X count=%llu\n", kPrefix[index], site.address,
                stop_name(site.reason), site.events, static_cast<unsigned long long>(site.count));
    }
    fprintf(stderr, "%sstop sites=%u other=%llu\n", kPrefix[index], n,
            static_cast<unsigned long long>(other));
}

/* Counters of an entry and the exit of the thread after a kernel run of that entry. The test hook
   fires one time. */
void ran(const spu_context* ctx, const MotorstormPvsState& state, uint32_t index) {
    ++g_kernel[index];
    t_exit_kind = state.exit_kind;
    t_stop_pc = state.bail_pc;
    if (state.exit_kind && state.exit_kind < 7) ++g_exits[index][state.exit_kind];
    g_leaf[index][0] += state.leaves;
    g_leaf[index][1] += state.follows;
    if (state.exit_kind == MOTORSTORM_PVS_EXIT_STOP) {
        ++g_stops[index];
        if (state.stop_reason < MOTORSTORM_PVS_STOP_COUNT) ++g_stop_reasons[index][state.stop_reason];
        if (t_test_stop && t_test_stop == state.bail_pc) t_test_stop = 0;
        if (stop_log()) note_stop(*ctx, state, index);
    }
}

constexpr unsigned kMaxSaved = 4;

/* Writes the entry copy, the live context and the kernel copy of a differing shadow compare:
   8 bytes "PVSHADOW1", then three spu_context. Returns the path, or an empty text when the file
   was not written. */
std::string save_mismatch(const spu_context* entry, const spu_context* reference, const spu_context* candidate,
                          uint64_t count) {
    try {
        const std::filesystem::path directory = "temp/pvs-shadow";
        std::filesystem::create_directories(directory);
        const std::filesystem::path path = directory / ("mismatch_" + std::to_string(count) + ".bin");
        std::FILE* file = std::fopen(path.string().c_str(), "wb");
        if (!file) return {};
        const spu_context* copies[3] = {entry, reference, candidate};
        bool ok = std::fwrite("PVSHADOW1", 1, 8, file) == 8;
        for (const spu_context* copy : copies)
            ok = ok && std::fwrite(copy, 1, sizeof(spu_context), file) == sizeof(spu_context);
        std::fclose(file);
        return ok ? std::filesystem::absolute(path).string() : std::string();
    } catch (...) {
        return {};
    }
}

/* Shadow mode. The kernel runs on a private copy of the context. The lifted entry runs on the live
   registered context. Returns true: the kernel run on the copy is complete, the lifted entry ran
   on the live context, and the compare ran. Returns false: the kernel copy stopped before the
   entry was complete (exit LIFTED or STOP). No lifted code ran on the copy then, so nothing ran
   twice. The caller runs the lifted entry one time on the live context. */
bool shadow(spu_context* ctx, uint32_t index, const MotorstormPvsState& base) {
    Storage& store = value;
    if (store.depth) return false;
    if (!store.boxes) store.boxes = new Box[2];
    const struct Leave {
        Storage& store;
        ~Leave() { store.depth = 0; }
    } leave{store};
    store.depth = 1;
    spu_context* entry = &store.boxes[0].context;
    spu_context* candidate = &store.boxes[1].context;
    /* The entry copy of the live context. The lock line keeps a peer write out of the copy. */
    spu_lockline_lock();
    memcpy(entry, ctx, sizeof *entry);
    spu_lockline_unlock();
    entry->ls = entry->ls_store;
    memcpy(candidate, entry, sizeof *candidate);
    candidate->ls = candidate->ls_store;
    MotorstormPvsState state = base;
    state.pure = 1u;
    if (!motorstorm_pvs_run(candidate, &state, index)) no_exit_state();
    ran(candidate, state, index);
    if (state.exit_kind == MOTORSTORM_PVS_EXIT_LIFTED) {
        ++g_pure[index];
        return false;
    }
    if (state.exit_kind != MOTORSTORM_PVS_EXIT_RETURN && state.exit_kind != MOTORSTORM_PVS_EXIT_DONE) return false;
    /* The kernel run on the copy is complete. The lifted entry runs on the live context up to the
       return address of the drain. host_depth and drain_ret_pc get the values that the lifted call
       bracket leaves. */
    const uint32_t drain0 = ctx->drain_ret_pc;
    kEntries[index].original(ctx);
    spu_drain_call(ctx, base.r0);
    ctx->drain_ret_pc = drain0;
    if (state.exit_kind == MOTORSTORM_PVS_EXIT_RETURN && ctx->host_depth == 0)
        g_spu_trampoline_fn = spu_indirect_branch; /* the state that SPU_RET of the lifted code leaves */
    /* The local store addresses differ. Steps count lifted dispatches. A peer can only clear
       resv_valid and set SPU_EVENT_LR. Compare all other event bits and detect any other
       reservation change. */
    constexpr size_t kLs = offsetof(spu_context, ls);
    constexpr size_t kLsStore = offsetof(spu_context, ls_store);
    constexpr size_t kSteps = offsetof(spu_context, steps);
    constexpr size_t kEvents = offsetof(spu_context, event_status);
    constexpr size_t kValid = offsetof(spu_context, resv_valid);
    spu_lockline_lock();
    const uint32_t live_events = ctx->event_status;
    const int live_valid = ctx->resv_valid;
    spu_lockline_unlock();
    const uint32_t reference_events = (live_events & ~SPU_EVENT_LR) | (entry->event_status & SPU_EVENT_LR);
    const int reference_valid = entry->resv_valid == 1 && live_valid == 0 ? 1 : live_valid;
    const auto* a = reinterpret_cast<const unsigned char*>(ctx);
    const auto* b = reinterpret_cast<const unsigned char*>(candidate);
    const auto reference_byte = [&](size_t i) -> unsigned char {
        if (i >= kEvents && i < kEvents + sizeof reference_events)
            return reinterpret_cast<const unsigned char*>(&reference_events)[i - kEvents];
        if (i >= kValid && i < kValid + sizeof reference_valid)
            return reinterpret_cast<const unsigned char*>(&reference_valid)[i - kValid];
        return a[i];
    };
    size_t first = sizeof(spu_context), differences = 0;
    for (size_t i = 0; i < sizeof(spu_context); ++i)
        if ((i < kLs || i >= kLs + sizeof ctx->ls) && (i < kSteps || i >= kSteps + sizeof ctx->steps) &&
            reference_byte(i) != b[i]) {
            if (first == sizeof(spu_context)) first = i;
            ++differences;
        }
    ++g_compared[index];
    if (!differences) return true;
    const uint64_t count = g_mismatches[index].fetch_add(1, std::memory_order_relaxed) + 1;
    const std::string file = count <= kMaxSaved ? save_mismatch(entry, ctx, candidate, count) : "";
    const bool in_store = first >= kLsStore && first < kLsStore + SPU_LS_SIZE;
    if (count <= 8 || count % 4096 == 0)
        fprintf(stderr, "NATIVE_PVS_SHADOW_MISMATCH count=%llu differences=%zu first_context_byte=%zu first_ls=0x%05zX "
                        "reference=%02x native=%02x file=%s\n",
                static_cast<unsigned long long>(count), differences, first, in_store ? first - kLsStore : 0,
                reference_byte(first), b[first], file.empty() ? "-" : file.c_str());
    return true;
}

void enter(spu_context* ctx, uint32_t index) {
    if (index >= kEntryCount) {
        kEntries[0].original(ctx); /* not an entry of the adapter: the lifted entry 0 runs */
        return;
    }
    /* Mixed objects: the kernel object holds fewer extents than the adapter. The lifted function
     * of this entry runs; the lifted function of another entry does not run, and the kernel
     * does not start. */
    if (index >= motorstorm_pvs_extent_count) {
        kEntries[index].original(ctx);
        return;
    }
    ++g_calls[index];
    const uint32_t mode = g_mode.load(std::memory_order_relaxed);
    if (mode == MOTORSTORM_PVS_REFERENCE) {
        kEntries[index].original(ctx); /* the reference mode: no kernel and no time counter */
        return;
    }
    const uint64_t t0 = MOTORSTORM_PVS_CLOCK_US();
    note_wall(t0);
    const char* reason = admission(ctx, index, mode);
    if (reason) {
        add_time(index, 4, t0); /* refused */
        lifted(ctx, index, reason);
        return;
    }
    MotorstormPvsState state = start(ctx);
    if (mode == MOTORSTORM_PVS_NATIVE) {
        const int exit = motorstorm_pvs_run(ctx, &state, index);
        if (!exit) no_exit_state();
        ran(ctx, state, index);
        add_time(index, time_class(state), t0);
        report(index); /* also at a hand-off: the lifted drain goes on at ctx->pc */
        return;
    }
    const bool compared = shadow(ctx, index, state);
    add_time(index, 3, t0); /* a shadow run */
    report(index);
    /* The kernel copy stopped before the entry was complete. The lifted entry runs on the live
       context from its first statement. */
    if (!compared) kEntries[index].original(ctx);
}

} // namespace

extern "C" {

void motorstorm_pvs_enter(spu_context* ctx, uint32_t index) {
    try {
        enter(ctx, index);
    } catch (const std::exception& error) {
        fprintf(stderr, "NATIVE_PVS_ERROR entry=%05X what=%s\n", kEntries[index < kEntryCount ? index : 0].address,
                error.what());
        std::abort();
    } catch (...) {
        fprintf(stderr, "NATIVE_PVS_ERROR entry=%05X\n", kEntries[index < kEntryCount ? index : 0].address);
        std::abort();
    }
}

void motorstorm_pvs_set_mode(uint32_t mode) { g_mode.store(mode, std::memory_order_relaxed); }

uint32_t motorstorm_pvs_mode(void) { return g_mode.load(std::memory_order_relaxed); }

void motorstorm_pvs_test_stop(uint32_t address) { t_test_stop = address; }

uint32_t motorstorm_pvs_entry_count(void) { return kEntryCount; }

void motorstorm_pvs_entry_counters(uint32_t index, uint64_t out[7]) {
    out[0] = relaxed(g_calls[index]);
    out[1] = relaxed(g_kernel[index]);
    out[2] = relaxed(g_compared[index]);
    out[3] = relaxed(g_fallbacks[index]);
    out[4] = relaxed(g_stops[index]);
    out[5] = relaxed(g_mismatches[index]);
    out[6] = relaxed(g_pure[index]);
}

/* The sums over the entries. */
void motorstorm_pvs_counters(uint64_t out[7]) {
    for (unsigned i = 0; i < 7; ++i) out[i] = 0;
    for (uint32_t index = 0; index < kEntryCount; ++index) {
        uint64_t one[7];
        motorstorm_pvs_entry_counters(index, one);
        for (unsigned i = 0; i < 7; ++i) out[i] += one[i];
    }
}

uint32_t motorstorm_pvs_last_exit(uint32_t* bail_pc) {
    if (bail_pc) *bail_pc = t_stop_pc;
    return t_exit_kind;
}

void motorstorm_pvs_entry_exit_counters(uint32_t index, uint64_t out[7]) { load_exits(index, out); }

void motorstorm_pvs_exit_counters(uint64_t out[7]) {
    for (unsigned i = 0; i < 7; ++i) out[i] = 0;
    for (uint32_t index = 0; index < kEntryCount; ++index) {
        uint64_t one[7];
        load_exits(index, one);
        for (unsigned i = 0; i < 7; ++i) out[i] += one[i];
    }
}

void motorstorm_pvs_entry_stop_counters(uint32_t index, uint64_t out[MOTORSTORM_PVS_STOP_COUNT]) {
    for (unsigned i = 0; i < MOTORSTORM_PVS_STOP_COUNT; ++i) out[i] = relaxed(g_stop_reasons[index][i]);
}

void motorstorm_pvs_leaf_counters(uint64_t out[2 + MOTORSTORM_PVS_STOP_COUNT]) {
    for (unsigned i = 0; i < 2 + MOTORSTORM_PVS_STOP_COUNT; ++i) out[i] = 0;
    for (uint32_t index = 0; index < kEntryCount; ++index) {
        uint64_t one[2 + MOTORSTORM_PVS_STOP_COUNT];
        load_leaf(index, one);
        for (unsigned i = 0; i < 2 + MOTORSTORM_PVS_STOP_COUNT; ++i) out[i] += one[i];
    }
}

void motorstorm_pvs_time_counters(uint32_t index, uint64_t out[6]) {
    for (unsigned i = 0; i < 5; ++i) out[i] = relaxed(g_us[index][i]);
    out[5] = elapsed_us();
}

/* The job image in the local store is the plain image. The lifted resolver gives the first
   resident span that holds an address the precedence over the lift of the context image. A
   resident span that overlaps the job image must be the job image itself: image 210 at its own
   addresses (rel 0) and not smaller than the lifted code. The kernel does not hold the code of
   another span. An interpreter span refuses too: the resolver runs that code with the
   interpreter. The resident overlay flag and the walk-in span of the policy module do not
   matter: the resolver reads the flag only when no span holds the address, and the walk-in span
   is the job image itself. pvs_kernel.c holds the callers (the admission and vu_follow). */
int motorstorm_pvs_image_is_plain(const spu_context* ctx) {
    if (ctx->interp_span_lo < ctx->interp_span_hi) return 0;
    for (const auto& span : ctx->resident_code) {
        if (!span.image_id || span.lsa >= kImageEnd || span.lsa + span.size <= kImage) continue;
        /* The span overlaps the job image. */
        if (span.image_id != kImageId || span.rel != 0 || span.lsa > kImage || span.lsa + span.size < kImageEnd) return 0;
    }
    return 1;
}

} // extern "C"
