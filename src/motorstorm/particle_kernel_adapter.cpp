/* Native entry of the command interpreter of the particle job of SPU image 213 ("spuparticlesystem",
   lifted unit jobmod_556b30b5e654_e12e20): the code from LS 0x12030 up to the return address in r0.

   scripts/native_game_binding.py binds the entry to the lifted function
   jobmod_556b30b5e654_e12e20_spu_func_00012030 of the generated unit. The binding gives the lifted
   function the name game_original_particle_commands. A wrapper with the lifted name calls
   motorstorm_particle_kernel_entry. game_particle_kernel_code_matches compares the code in the
   local store with the bytes of the original ELF.

   The kernel (particle_kernel.c) runs the statements of the lifted function and of the functions
   that it calls. The entry puts the registers of the return into the context and sets pc. That is
   the state that SPU_RET of the lifted path leaves at the return address. The entry does not change
   g_spu_trampoline_fn, host_depth or drain_ret_pc. In policy mode the entry sets wi_prev_pc to the
   return address. The lifted path leaves the address of its last interpreter fetch there. The
   runtime reads the field only at a walk-in ENTER, which needs wi_state not 1, and a context that
   runs the code of its own module has wi_state 1. So the two values do not change a later
   walk-in. The call bracket of the lifted code then runs spu_drain_call(ctx, return address),
   which returns on its normal path.

   The lifted code runs when the mode is off or when the admission refuses the context. It runs
   the entry from its first statement then. A kernel that stops does not put the lifted code back
   to the entry: the kernel changed the registers and the local store, and lifted code inside the
   extent can have sent a DMA command. The lifted code goes on at the stop address:
   - A stop inside a function that the entry calls (resume): the lifted code runs from the stop
     address to the return address of the call, in the frame of the kernel. The kernel goes on
     after the call. The report counts that as resumed.
   - A stop in the entry function: pc is the stop address and g_spu_trampoline_fn is the lifted
     function there. That is the state of the lifted path at the end of the block before the
     jump. The call bracket goes on there. The report counts that as a stop.
   - A return of the entry to another address: pc is that address and the trampoline is clear.
     The drain of the call bracket goes on there, as after a return of lifted code.
   Each statement before a stop address is complete.
   The kernel holds its own copy of the random generator (0x170D0), of its
   init (0x17248) and of the particle box collision batch (0xA700 to 0xABEC): a native run does not
   call a lifted symbol.

   MS_NATIVE_PARTICLE_KERNEL selects the mode. Absent or "0": lifted code only. "1": kernel.
   "shadow": the kernel runs on a copy of the context and the lifted code runs on the live
   context. A difference counts and prints NATIVE_PARTICLE_KERNEL_SHADOW_MISMATCH; the program
   runs on. The game state comes from the lifted code. The compare reads all state except the
   fields that shadow() names, among them the volatile registers r3 to r79. */
#include "spu_context.h"
#include "spu_coherency.h"
#include "spu_interp.h"
#include "particle_kernel.h"

#include <atomic>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <exception>
#include <filesystem>
#include <new>
#include <string>

#ifdef MOTORSTORM_PARTICLE_FIXTURE
/* Fixtures replace the environment and can switch the mode while they run. */
extern "C" const char* motorstorm_particle_fixture_option(const char* name);
#endif

struct MotorstormParticleKernelCounts {
    unsigned long long native_calls, compared, fallbacks, mismatches;
};

extern "C" {
void game_original_particle_commands(spu_context* ctx);
int game_particle_kernel_code_matches(const spu_context* ctx);
extern int g_spu_pm_svc_on; /* the PM service switch of the SPU runtime (spu_native_owned.h) */
void motorstorm_particle_kernel_entry(spu_context* ctx) noexcept;
void motorstorm_particle_kernel_counts(MotorstormParticleKernelCounts* out) noexcept;
uint64_t motorstorm_particle_kernel_native_runs() noexcept;
/* The counters of the report line in its order: completed, stops, resumed, compared, fallbacks,
   mismatches. */
void motorstorm_particle_kernel_counters(uint64_t* out) noexcept;
}

namespace {


enum class Mode { reference, shadow, native };

Mode parse(const char* text) {
    if (text && !std::strcmp(text, "1")) return Mode::native;
    return text && !std::strcmp(text, "shadow") ? Mode::shadow : Mode::reference;
}

Mode mode() {
#ifdef MOTORSTORM_PARTICLE_FIXTURE
    return parse(motorstorm_particle_fixture_option("MS_NATIVE_PARTICLE_KERNEL"));
#else
    static const Mode value = parse(std::getenv("MS_NATIVE_PARTICLE_KERNEL"));
    return value;
#endif
}

std::atomic<uint64_t> g_calls, g_native, g_stops, g_resumed, g_compared, g_fallbacks, g_mismatches;

struct alignas(64) Box {
    spu_context context;
};

/* Storage of one thread. A thread runs one SPU context at a time. The thread frees the storage
   when it ends. */
struct Storage {
    Box* boxes = nullptr;
    unsigned depth = 0; /* 1 while a shadow compare runs on this thread */
    ~Storage() {
        delete[] boxes;
    }
};

Storage& storage() {
    static thread_local Storage value;
    return value;
}

void report() {
    const uint64_t calls = g_calls.load(std::memory_order_relaxed);
    if (calls != 1 && calls % 256 != 0) return;
    std::fprintf(stderr,
                 "[native-particle-kernel] completed=%llu stops=%llu resumed=%llu compared=%llu fallbacks=%llu "
                 "mismatches=%llu\n",
                 (unsigned long long)g_native.load(std::memory_order_relaxed),
                 (unsigned long long)g_stops.load(std::memory_order_relaxed),
                 (unsigned long long)g_resumed.load(std::memory_order_relaxed),
                 (unsigned long long)g_compared.load(std::memory_order_relaxed),
                 (unsigned long long)g_fallbacks.load(std::memory_order_relaxed),
                 (unsigned long long)g_mismatches.load(std::memory_order_relaxed));
}

/* The reasons of a refusal. The entry prints the first fallback of each reason, then each 4096th. */
enum Reason : unsigned {
    R_NONE = 0, R_CODE, R_CALL, R_RETURN, R_POLICY, R_INTERRUPT, R_PENDING, R_PM, R_PROBE, R_WATCH,
    R_TRAMPOLINE, R_STOPPED, R_SHADOW, R_COUNT
};
constexpr const char* kReasons[R_COUNT] = {"", "code identity", "not inside a call", "return address",
                                           "context policy", "interrupt state", "pending event", "PM service",
                                           "local store probe", "local store watch", "pending trampoline",
                                           "kernel stopped", "shadow state changed"};
std::atomic<uint64_t> g_reason_count[R_COUNT];

void refused(unsigned reason) {
    ++g_fallbacks;
    const uint64_t count = ++g_reason_count[reason];
    if (count == 1 || count % 4096 == 0)
        std::fprintf(stderr, "[native-particle-kernel] ORIGINAL fallbacks=%llu reason=%s (%llu of this reason)\n",
                     (unsigned long long)g_fallbacks.load(std::memory_order_relaxed), kReasons[reason],
                     (unsigned long long)count);
}

/* The kernel runs only in the state of the kernel pairs: the call bracket of the job, image 213
   alone in the local store, no pending event, no state of an interrupt, no local store probe.
   The kernel loads and stores without the probe path of the lifted accessors. A context with
   interrupts disabled is admitted: the kernel reads int_enable at each jump target, as the lifted
   drain does. Returns the reason of a refusal, or R_NONE. */
unsigned admission(const spu_context* ctx) {
    if (!game_particle_kernel_code_matches(ctx)) return R_CODE;
    if (!ctx->host_depth) return R_CALL;
    const uint32_t ret = ctx->gpr[0]._u32[0] & 0x3ffffu;
    if (ret != MOTORSTORM_PARTICLE_RETURN_A && ret != MOTORSTORM_PARTICLE_RETURN_B) return R_RETURN;
    if (!ctx->policy_mode || ctx->ls != ctx->ls_store || ctx->status != SPU_STATUS_RUNNING) return R_POLICY;
    /* irq_saved or irq_frame: the code is inside an interrupt. The lifted code must end it. */
    if (ctx->list_stall_mask || ctx->irq_saved || ctx->irq_frame) return R_INTERRUPT;
    /* A reservation of the context is not a condition: the kernel has no atomic command, so it
       does not read or change it. The call holds a reservation in the game (the policy claim). */
    if (*(const volatile uint32_t*)&ctx->event_status & ctx->event_mask) return R_PENDING;
    if (g_spu_ls_gate < 0) spu_ls_gate_init();
    if (g_spu_ls_gate != 0) return R_PROBE;
    if (g_spu_ls_watch_n > 0) return R_WATCH;
    /* A stop of the kernel sets the trampoline of the lifted path. No transfer of another path
       may wait there. The lifted path calls the entry from a drain loop, which leaves no
       trampoline. */
    if (g_spu_trampoline_fn) return R_TRAMPOLINE;
    return R_NONE;
}

/* The state of the lifted path at the end of a block that goes to address: pc is the address and
   the trampoline is the lifted function of the address, or the indirect resolver. */
void aim(spu_context* ctx, uint32_t address) {
    const spu_lifted_fn fn = spu_lifted_lookup(ctx, address);
    ctx->pc = address;
    g_spu_trampoline_fn = fn ? fn : spu_indirect_branch;
}

/* The kernel stopped inside a call: a function of the callee is not ported, or a jump target of
   the callee needs the lifted path. The lifted code goes on at the stop address and runs to the
   return address of the call. That is the code that the call bracket of the lifted path runs.
   host_depth, drain_ret_pc and image_id get the values of that bracket for that time. Returns 1
   when the lifted code came back at the return address: the kernel goes on after the call. */
int resume(MotorstormParticleState* state, uint32_t ret) {
    spu_context* const ctx = const_cast<spu_context*>(state->ctx);
    if (ctx->status != SPU_STATUS_RUNNING) return 0; /* lifted code ended the context */
    const int32_t image = (int32_t)ctx->image_id;
    const uint32_t drain = ctx->drain_ret_pc, depth = ctx->host_depth;
    aim(ctx, state->bail_pc);
    ctx->drain_ret_pc = ret;
    ctx->host_depth = depth + 1;
    spu_drain_call(ctx, ret);
    ctx->host_depth = depth;
    ctx->drain_ret_pc = drain;
    spu_img_restore(ctx, image);
    ++g_resumed;
    /* Lifted code left the state of an interrupt: the kernel stops at its next jump target. */
    state->defer = ctx->irq_saved || ctx->irq_frame ? 1u : 0u;
    if (ctx->status != SPU_STATUS_RUNNING) return 0; /* a stop or a halt in the lifted code */
    state->bail_pc = 0u; /* the stop is resolved: a later stop in the entry names its own address */
    state->pc = ctx->pc;
    return 1;
}

enum class Run { stopped, completed, handed };

/* Runs the kernel on the registers and the local store of ctx. The kernel copies nothing and
   keeps no copy.
   completed: the extent returned. The registers of the return are in ctx->gpr and ctx->pc is
   set. handed (live only): the kernel stopped in the entry function. A stop at an address sets
   ctx->pc and g_spu_trampoline_fn to the state of the lifted path before the jump there. The call
   bracket of the lifted code then runs spu_drain_call(ctx, return address), which goes on there.
   A return to another address sets ctx->pc to that address and no trampoline: the drain goes on
   there as it does after a lifted return. The report counts both as a stop.
   stopped: the kernel stopped and the lifted code does not go on. That is a stop on the copy of
   the shadow mode, or lifted code of a resume that ended the context. */
Run run_kernel(spu_context* ctx, const bool live) {
    MotorstormParticleState state{};
    state.gpr = ctx->gpr;
    state.ls = ctx->ls;
    state.ctx = ctx;
    if (live) state.resume = resume;
    if (motorstorm_particle_kernel(&state, MOTORSTORM_PARTICLE_ENTRY)) {
        ctx->pc = state.gpr[0]._u32[0]; /* SPU_RET of the lifted path: pc is word 0 of r0 */
        if (ctx->policy_mode) ctx->wi_prev_pc = ctx->pc & SPU_LS_MASK; /* the last fetch of the lifted path */
        return Run::completed;
    }
    if (!live || ctx->status != SPU_STATUS_RUNNING) return Run::stopped;
    if (state.bail_pc) aim(ctx, state.bail_pc);
    else ctx->pc = state.pc; /* the extent returned to another address */
    return Run::handed;
}

constexpr unsigned kMaxSaved = 4;
constexpr size_t kBigDifferences = 16; /* a difference in more than two words is saved */
std::atomic<uint64_t> g_big;

/* Writes the entry state and both results of a differing shadow compare: 8 bytes "PSHADOW1",
   then for the entry copy, the lifted copy and the kernel copy each 2048 bytes of registers and
   the local store. Returns the path, or an empty text when the file was not written. */
std::string save_mismatch(const spu_context* entry, const spu_context* reference, const spu_context* candidate,
                          const char* kind, uint64_t count) {
    try {
        const std::filesystem::path directory = "temp/particle-shadow";
        std::filesystem::create_directories(directory);
        const std::filesystem::path path = directory / (std::string(kind) + "_" + std::to_string(count) + ".bin");
        std::FILE* file = std::fopen(path.string().c_str(), "wb");
        if (!file) return {};
        const spu_context* copies[3] = {entry, reference, candidate};
        bool ok = std::fwrite("PSHADOW1", 1, 8, file) == 8;
        for (const spu_context* copy : copies)
            ok = ok && std::fwrite(copy->gpr, 1, sizeof copy->gpr, file) == sizeof copy->gpr &&
                 std::fwrite(copy->ls, 1, MOTORSTORM_PARTICLE_LS_SIZE, file) == MOTORSTORM_PARTICLE_LS_SIZE;
        std::fclose(file);
        return ok ? std::filesystem::absolute(path).string() : std::string();
    } catch (...) {
        return {};
    }
}

/* Keep the live context registered so a peer write can invalidate its reservation while the
   lifted code runs, and so the lifted code changes the guest memory once, as in mode 0. Do not
   publish a copy over the live context. Returns false when the kernel stopped on its copy. A
   difference of the compare does not stop the run: it counts and prints. */
bool shadow(spu_context* ctx) {
    Storage& store = storage();
    if (store.depth) return false;
    if (!store.boxes) store.boxes = new Box[2];
    const struct Leave {
        Storage& store;
        ~Leave() { store.depth = 0; }
    } leave{store};
    store.depth = 1;
    spu_context* entry = &store.boxes[0].context;
    spu_context* candidate = &store.boxes[1].context;
    spu_lockline_lock();
    std::memcpy(entry, ctx, sizeof *entry);
    spu_lockline_unlock();
    entry->ls = entry->ls_store;
    std::memcpy(candidate, entry, sizeof *candidate);
    candidate->ls = candidate->ls_store;
    if (run_kernel(candidate, false) != Run::completed) return false;
    const uint32_t ret = ctx->gpr[0]._u32[0] & 0x3ffffu;
    game_original_particle_commands(ctx);
    spu_drain_call(ctx, ret);
    /* The drain of the call bracket, on the copy with the kernel result. It returns at once. It
       puts the copy in the same drain state as the live context. */
    spu_drain_call(candidate, ret);
    /* The local store addresses differ. Steps count lifted dispatches. A peer can only clear
       resv_valid and set SPU_EVENT_LR. The kernel has no atomic command and does not enable that
       event. Compare all other event bits and detect any other reservation change.
       wi_prev_pc is the address of the last fetch of the interpreter. The lifted path changes it
       at each fetch. The runtime reads it only at a walk-in ENTER, and that needs wi_state not 1.
       A context that runs the code of its own module has wi_state 1. So no ENTER reads the value
       after the return, and the compare does not read it. */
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
    /* r3 to r79 are volatile in the SPU ABI. The lifted path of the game runs the native collision
       leaf (0xA700) in place of the lifted loop 0xA87C. That leaf writes only its result registers,
       so r3 to r14 keep the values of the lifted prologue. The kernel runs the lifted loop and
       writes them. Both call sites write each of these registers before they read it. The replay
       check compares all registers. So this compare reads r0 to r2 and r80 to r127 only. */
    constexpr size_t kPrev = offsetof(spu_context, wi_prev_pc);
    constexpr size_t kVolatile = offsetof(spu_context, gpr[3]);
    constexpr size_t kVolatileEnd = offsetof(spu_context, gpr[80]);
    const auto ignored = [&](size_t i) {
        return (i >= kLs && i < kLs + sizeof ctx->ls) || (i >= kSteps && i < kSteps + sizeof ctx->steps) ||
               (i >= kPrev && i < kPrev + sizeof ctx->wi_prev_pc) || (i >= kVolatile && i < kVolatileEnd);
    };
    /* Byte ranges of the difference. The first five ranges stay apart. The sixth range covers
       all the rest, and a plus sign marks it. */
    constexpr size_t kRanges = 6;
    size_t first = sizeof(spu_context), differences = 0;
    size_t start[kRanges] = {}, end[kRanges] = {};
    size_t open = kRanges;
    bool merged = false;
    for (size_t i = 0; i < sizeof(spu_context); ++i) {
        if (ignored(i) || reference_byte(i) == b[i]) continue;
        if (first == sizeof(spu_context)) first = i;
        ++differences;
        if (open == kRanges) {
            open = 0;
            start[0] = i;
            end[0] = i + 1;
        } else if (i == end[open]) {
            ++end[open];
        } else if (open + 1 < kRanges) {
            start[++open] = i;
            end[open] = i + 1;
        } else {
            end[open] = i + 1;
            merged = true;
        }
    }
    if (differences) {
        const uint64_t count = g_mismatches.fetch_add(1, std::memory_order_relaxed) + 1;
        const bool big = differences >= kBigDifferences;
        const uint64_t big_number = big ? g_big.fetch_add(1, std::memory_order_relaxed) + 1 : 0;
        std::string file;
        if (count <= kMaxSaved)
            file = save_mismatch(entry, ctx, candidate, "mismatch", count);
        else if (big && big_number <= kMaxSaved)
            file = save_mismatch(entry, ctx, candidate, "big", big_number);
        const bool in_store = first >= kLsStore && first < kLsStore + SPU_LS_SIZE;
        char where[160] = {};
        if (big) {
            size_t used = 0;
            for (size_t r = 0; r < kRanges && end[r]; ++r) {
                const int written = std::snprintf(where + used, sizeof where - used, "%s%zu-%zu%s ", r ? "" : "bytes=",
                                                  start[r], end[r], r + 1 == kRanges && merged ? "+" : "");
                if (written < 0 || used + (size_t)written >= sizeof where) break;
                used += (size_t)written;
            }
        }
        if (count <= 8 || count % 4096 == 0 || (big && big_number <= 8))
            std::fprintf(stderr, "NATIVE_PARTICLE_KERNEL_SHADOW_MISMATCH count=%llu differences=%zu "
                         "first_context_byte=%zu first_ls=0x%05zX reference=%02x native=%02x ref_pc=0x%05X "
                         "native_pc=0x%05X depth=%u/%u %sfile=%s\n",
                         (unsigned long long)count, differences, first, in_store ? first - kLsStore : 0,
                         reference_byte(first), b[first], (unsigned)(ctx->pc & SPU_LS_MASK),
                         (unsigned)(candidate->pc & SPU_LS_MASK), (unsigned)ctx->host_depth,
                         (unsigned)candidate->host_depth, where, file.empty() ? "-" : file.c_str());
    }
    ++g_compared;
    return true;
}

}  // namespace

extern "C" void motorstorm_particle_kernel_entry(spu_context* ctx) noexcept {
    try {
        const Mode now = mode();
        if (now == Mode::reference) {
            game_original_particle_commands(ctx);
            return;
        }
        ++g_calls;
        unsigned reason = admission(ctx);
        if (!reason) {
            if (now == Mode::native) {
                const Run run = run_kernel(ctx, true);
                if (run == Run::completed) ++g_native;
                else if (run == Run::handed) ++g_stops;
                /* Run::stopped: lifted code of a resume ended the context. The lifted path
                   unwinds in the same way. The lifted entry must not run again. */
            } else if (!shadow(ctx)) {
                reason = R_SHADOW;
            }
        }
        if (reason) refused(reason);
        report();
        if (reason) game_original_particle_commands(ctx);
    } catch (const std::exception& error) {
        std::fprintf(stderr, "NATIVE_PARTICLE_KERNEL_ERROR %s\n", error.what());
        std::abort();
    } catch (...) {
        std::fputs("NATIVE_PARTICLE_KERNEL_ERROR unknown exception\n", stderr);
        std::abort();
    }
}

/* The number of calls that the kernel completed. */
extern "C" uint64_t motorstorm_particle_kernel_native_runs() noexcept {
    return g_native.load(std::memory_order_relaxed);
}

extern "C" void motorstorm_particle_kernel_counts(MotorstormParticleKernelCounts* out) noexcept {
    out->native_calls = g_native.load(std::memory_order_relaxed);
    out->compared = g_compared.load(std::memory_order_relaxed);
    out->fallbacks = g_fallbacks.load(std::memory_order_relaxed);
    out->mismatches = g_mismatches.load(std::memory_order_relaxed);
}

extern "C" void motorstorm_particle_kernel_counters(uint64_t* out) noexcept {
    out[0] = g_native.load(std::memory_order_relaxed);
    out[1] = g_stops.load(std::memory_order_relaxed);
    out[2] = g_resumed.load(std::memory_order_relaxed);
    out[3] = g_compared.load(std::memory_order_relaxed);
    out[4] = g_fallbacks.load(std::memory_order_relaxed);
    out[5] = g_mismatches.load(std::memory_order_relaxed);
}
