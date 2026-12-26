/* Native entry of the vehicle update of SPU image 219 ("spuvehicle"): the code from LS 0x11FE0 up
   to its return address 0x20CE0.

   scripts/native_game_binding.py binds the entry to the lifted function
   jobmod_8de1770ee613_e1cd40_spu_func_00011FE0 of the generated unit. The binding gives the lifted
   function the name game_original_vehicle_update. A wrapper with the lifted name calls
   motorstorm_vehicle_update_entry. game_vehicle_update_code_matches compares the code in the local
   store with the bytes of the original ELF.

   The kernel (vehicle_update.c) runs the statements of the lifted function and of the functions
   that it calls. The entry puts the registers of the return into the context and sets pc. That is
   the state that SPU_RET of the lifted path leaves at 0x20CE0. The entry does not change
   g_spu_trampoline_fn, host_depth or drain_ret_pc. The call bracket of the lifted code then runs
   spu_drain_call(ctx, 0x20CE0), which returns on its normal path.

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

   MS_NATIVE_VEHICLE_UPDATE selects the mode. Absent or "0": lifted code only. "1": kernel.
   "shadow": the kernel runs on a copy and the lifted code runs on the live context. Shadow
   compares the results without treating a reservation loss from another processor as a kernel
   difference. A difference counts, prints a line and writes the entry state with both results
   to temp/vehicle-shadow/ (the first four of the process). */
#include "spu_context.h"
#include "spu_coherency.h"
#include "spu_interp.h"
#include "vehicle_batch.h"
#include "vehicle_update.h"
#include "job_trace.h"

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
extern "C" {
void game_original_vehicle_update(spu_context* ctx);
int game_vehicle_update_code_matches(const spu_context* ctx);
extern int g_spu_pm_svc_on; /* the PM service switch of the SPU runtime (spu_native_owned.h) */
void motorstorm_vehicle_update_entry(spu_context* ctx) noexcept;
uint64_t motorstorm_vehicle_update_native_runs() noexcept;
/* The counters of the report line in its order: completed, stops, resumed, compared, fallbacks,
   mismatches. */
void motorstorm_vehicle_update_counters(uint64_t* out) noexcept;
}

namespace {

constexpr uint32_t kImage = 0x4000; /* image 219 fills 0x4000..0x21400 of the local store */
constexpr uint32_t kImageEnd = 0x21400;
constexpr int kImageId = 219; /* id of the image registry of the runtime */
static_assert(MOTORSTORM_VEHICLE_IMAGE_BASE == kImage && MOTORSTORM_VEHICLE_IMAGE_END == kImageEnd,
              "vehicle batch template range must match image 219");

bool batch_verify_enabled() noexcept {
    static const bool value = [] {
        const char* text = std::getenv("MS_VEHICLE_BATCH");
        return text && !std::strcmp(text, "verify");
    }();
    return value;
}

struct TemplateSlot {
    std::atomic<uint8_t> state{0}; /* 0 = empty, 1 = capturing, 2 = ready */
    alignas(16) MotorstormVehicleTemplate data{};
};

TemplateSlot g_batch_template{};

enum class Mode { reference, shadow, native };

Mode mode() {
    static const Mode value = [] {
        const char* text = std::getenv("MS_NATIVE_VEHICLE_UPDATE");
        if (text && !std::strcmp(text, "1")) return Mode::native;
        return text && !std::strcmp(text, "shadow") ? Mode::shadow : Mode::reference;
    }();
    return value;
}

std::atomic<uint64_t> g_calls, g_native, g_stops, g_resumed, g_compared, g_fallbacks, g_mismatches;

struct alignas(64) Box {
    spu_context context;
};

/* Storage of one thread. A thread runs one SPU context at a time. The thread frees the storage
   when it ends. */
struct Storage {
    Box* boxes = nullptr; /* entry and kernel copies */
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
                 "[native-vehicle-update] completed=%llu stops=%llu resumed=%llu compared=%llu fallbacks=%llu "
                 "mismatches=%llu\n",
                 (unsigned long long)g_native.load(std::memory_order_relaxed),
                 (unsigned long long)g_stops.load(std::memory_order_relaxed),
                 (unsigned long long)g_resumed.load(std::memory_order_relaxed),
                 (unsigned long long)g_compared.load(std::memory_order_relaxed),
                 (unsigned long long)g_fallbacks.load(std::memory_order_relaxed),
                 (unsigned long long)g_mismatches.load(std::memory_order_relaxed));
}

/* The fallback line prints for the first 8 refusals and then each 4096th. The first refusal of
   each reason prints the fields of the refused context once, for the reading of the game. */
bool dump_once(const char* reason) {
    static const char* seen[8] = {};
    for (auto& s : seen) {
        if (s == reason) return false;
        if (!s) { s = reason; return true; }
    }
    return false;
}

void refused(const spu_context* ctx, const char* reason) {
    const uint64_t n = g_fallbacks.load(std::memory_order_relaxed);
    if (n <= 8 || n % 4096 == 0)
        std::fprintf(stderr, "[native-vehicle-update] ORIGINAL fallback=%llu reason=%s\n",
                     (unsigned long long)n, reason);
    if (!dump_once(reason)) return;
    std::fprintf(stderr, "[native-vehicle-update] REFUSED reason=%s image=%d depth=%u r0=0x%05X "
                 "policy=%d status=0x%X int_enable=%u event_mask=0x%X event_status=0x%X resv=%d "
                 "stall=0x%X irq_saved=%d wi=0x%05X..0x%05X pm_svc=%d\n",
                 reason, (int)ctx->image_id, (unsigned)ctx->host_depth,
                 (unsigned)(ctx->gpr[0]._u32[0] & 0x3ffffu), (int)ctx->policy_mode,
                 (unsigned)ctx->status, (unsigned)ctx->int_enable, (unsigned)ctx->event_mask,
                 *(const volatile uint32_t*)&ctx->event_status, (int)ctx->resv_valid,
                 (unsigned)ctx->list_stall_mask, (int)ctx->irq_saved,
                 (unsigned)ctx->wi_span_lo, (unsigned)ctx->wi_span_hi, (int)g_spu_pm_svc_on);
    for (const auto& span : ctx->resident_code)
        if (span.image_id)
            std::fprintf(stderr, "[native-vehicle-update] SPAN lsa=0x%05X size=0x%X image=%d rel=0x%X "
                                "src=0x%08X\n",
                         (unsigned)span.lsa, (unsigned)span.size, (int)span.image_id,
                         (unsigned)span.rel, (unsigned)span.source_ea);
}

/* Only the plain image at its link base may be resident inside the image range: no span of
   another image, no shifted copy of the image, no interpreter span. They change the code.
   A job context keeps its own image id (3 in the game); the staged job image is a resident
   span, so the span names the image. The walk-in span of the policy mode is the resident span
   of the running module (0x04000..0x21270 in run 20261126T222711.851371Z). The lifted path and
   the kernel do not read it, so it is not a condition. */
bool image_is_plain(const spu_context* ctx) {
    for (const auto& span : ctx->resident_code) {
        const uint64_t end = uint64_t(span.lsa) + span.size;
        const bool inside = span.size && span.lsa < kImageEnd && end > kImage;
        if (inside && (span.image_id != kImageId || span.lsa != kImage || span.rel != 0)) return false;
    }
    return true;
}

/* Zero cost when MS_VEHICLE_BATCH is off: returns on the cached boolean. In verify
   mode, snapshots image 219 and initial SPU ABI registers once on the first verified
   entry and publishes them with release semantics. */
void capture_batch_template(const spu_context* ctx) noexcept {
    if (!batch_verify_enabled()) return;
    if (g_batch_template.state.load(std::memory_order_acquire) == 2u) return;
    if (!ctx || !ctx->ls) return;
    if (!game_vehicle_update_code_matches(ctx) || !image_is_plain(ctx)) return;
    uint8_t expected = 0u;
    if (!g_batch_template.state.compare_exchange_strong(expected, 1u, std::memory_order_acq_rel))
        return;
    g_batch_template.data.r1 = ctx->gpr[1]._u32[0] & 0x3ffffu;
    g_batch_template.data.vehicle_ls = ctx->gpr[3]._u32[0] & 0x3ffffu;
    g_batch_template.data.xform_ls = ctx->gpr[7]._u32[0] & 0x3ffffu;
    g_batch_template.data.r5 = ctx->gpr[5]._u32[0];
    std::memcpy(g_batch_template.data.image, ctx->ls + kImage, kImageEnd - kImage);
    g_batch_template.state.store(2u, std::memory_order_release);
    std::fprintf(stderr,
                 "[vehicle-batch] template captured r1=0x%05X vehicle_ls=0x%05X xform_ls=0x%05X r5=0x%X\n",
                 (unsigned)g_batch_template.data.r1, (unsigned)g_batch_template.data.vehicle_ls,
                 (unsigned)g_batch_template.data.xform_ls, (unsigned)g_batch_template.data.r5);
}

/* The kernel runs only in the state of the kernel pairs: the call bracket of the job, image 219
   alone in the local store, no pending interrupt, no state of an interrupt, no local store probe.
   The kernel loads and stores without the probe path of the lifted accessors. Returns the reason
   of a refusal. */
const char* admission(const spu_context* ctx) {
    if (!game_vehicle_update_code_matches(ctx)) return "code identity";
    if (!ctx->host_depth) return "not inside a call";
    if ((ctx->gpr[0]._u32[0] & 0x3ffffu) != MOTORSTORM_VEHICLE_RETURN) return "return address";
    if (!ctx->policy_mode || ctx->ls != ctx->ls_store || ctx->status != SPU_STATUS_RUNNING)
        return "context policy";
    /* irq_saved or irq_frame: the code is inside an interrupt. The lifted code must end it. */
    if (ctx->list_stall_mask || !ctx->int_enable || (ctx->event_mask & ~2u) || ctx->irq_saved ||
        ctx->irq_frame)
        return "interrupt state";
    /* A reservation of the context is not a condition: the extent has no atomic operation, so
       the kernel does not read or change it. The call holds a reservation in the game. */
    if (*(const volatile uint32_t*)&ctx->event_status & ctx->event_mask) return "pending event";
    if (g_spu_ls_gate < 0) spu_ls_gate_init();
    if (g_spu_ls_gate != 0) return "local store probe";
    if (!image_is_plain(ctx)) return "resident overlay";
    /* A stop of the kernel sets the trampoline of the lifted path. No transfer of another path
       may wait there. The lifted path calls the entry from a drain loop, which leaves no
       trampoline. */
    if (g_spu_trampoline_fn) return "pending trampoline";
    return nullptr;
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
int resume(MotorstormVehicleState* state, uint32_t ret) {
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
   bracket of the lifted code then runs spu_drain_call(ctx, MOTORSTORM_VEHICLE_RETURN), which goes
   on there. A return to another address sets ctx->pc to that address and no trampoline: the drain
   goes on there as it does after a lifted return. The report counts both as a stop.
   stopped: the kernel stopped and the lifted code does not go on. That is a stop on the copy of
   the shadow mode, or lifted code of a resume that ended the context. */
Run run_kernel(spu_context* ctx, const bool live) {
    MotorstormVehicleState state{};
    state.gpr = ctx->gpr;
    state.ls = ctx->ls;
    state.ctx = ctx;
    if (live) state.resume = resume;
    motorstorm::job_trace_event(motorstorm::job_trace::kKernelEnter, static_cast<std::uint32_t>(kImageId));
    const bool done = motorstorm_vehicle_update(&state) != 0;
    motorstorm::job_trace_event(motorstorm::job_trace::kKernelExit, static_cast<std::uint32_t>(kImageId));
    if (done) {
        ctx->pc = state.gpr[0]._u32[0]; /* SPU_RET of the lifted path: pc is word 0 of r0 */
        return Run::completed;
    }
    if (!live || ctx->status != SPU_STATUS_RUNNING) return Run::stopped;
    if (state.bail_pc) aim(ctx, state.bail_pc);
    else ctx->pc = state.pc; /* the extent returned to another address */
    return Run::handed;
}

constexpr unsigned kMaxSaved = 4;

/* Writes the entry state and both results of a differing shadow compare: 8 bytes "VSHADOW1",
   then for the entry copy, the lifted copy and the kernel copy each 2048 bytes of registers and
   the local store. Returns the path, or an empty text when the file was not written. */
std::string save_mismatch(const spu_context* entry, const spu_context* reference, const spu_context* candidate,
                          uint64_t count) {
    try {
        const std::filesystem::path directory = "temp/vehicle-shadow";
        std::filesystem::create_directories(directory);
        const std::filesystem::path path = directory / ("mismatch_" + std::to_string(count) + ".bin");
        std::FILE* file = std::fopen(path.string().c_str(), "wb");
        if (!file) return {};
        const spu_context* copies[3] = {entry, reference, candidate};
        bool ok = std::fwrite("VSHADOW1", 1, 8, file) == 8;
        for (const spu_context* copy : copies)
            ok = ok && std::fwrite(copy->gpr, 1, sizeof copy->gpr, file) == sizeof copy->gpr &&
                 std::fwrite(copy->ls, 1, MOTORSTORM_VEHICLE_LS_SIZE, file) == MOTORSTORM_VEHICLE_LS_SIZE;
        std::fclose(file);
        return ok ? std::filesystem::absolute(path).string() : std::string();
    } catch (...) {
        return {};
    }
}

/* Keep the live context registered so a peer write can invalidate its reservation while the
   lifted code runs. Do not publish a copy over the live context. */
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
    game_original_vehicle_update(ctx);
    spu_drain_call(ctx, MOTORSTORM_VEHICLE_RETURN);
    /* The drain of the call bracket, on the copy with the kernel result. It returns at once. It
       puts the copy in the same drain state as the reference copy. */
    spu_drain_call(candidate, MOTORSTORM_VEHICLE_RETURN);
    /* The local store addresses differ. Steps count lifted dispatches. A peer can only clear
       resv_valid and set SPU_EVENT_LR. The admitted extent never uses reservation commands or
       enables that event. Compare all other event bits and detect any other reservation change. */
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
    if (differences) {
        const uint64_t count = g_mismatches.fetch_add(1, std::memory_order_relaxed) + 1;
        const std::string file = count <= kMaxSaved ? save_mismatch(entry, ctx, candidate, count) : "";
        const bool in_store = first >= kLsStore && first < kLsStore + SPU_LS_SIZE;
        if (count <= 8 || count % 4096 == 0)
            std::fprintf(stderr, "NATIVE_VEHICLE_UPDATE_SHADOW_MISMATCH count=%llu differences=%zu "
                         "first_context_byte=%zu first_ls=0x%05zX reference=%02x native=%02x file=%s\n",
                         (unsigned long long)count, differences, first, in_store ? first - kLsStore : 0,
                         reference_byte(first), b[first], file.empty() ? "-" : file.c_str());
    }
    return true;
}

}  // namespace

extern "C" void motorstorm_vehicle_update_entry(spu_context* ctx) noexcept {
    try {
        capture_batch_template(ctx);
        const Mode now = mode();
        if (now == Mode::reference) {
            game_original_vehicle_update(ctx);
            return;
        }
        ++g_calls;
        const char* reason = admission(ctx);
        if (!reason) {
            if (now == Mode::native) {
                const Run run = run_kernel(ctx, true);
                if (run == Run::completed) ++g_native;
                else if (run == Run::handed) ++g_stops;
                /* Run::stopped: lifted code of a resume ended the context. The lifted path
                   unwinds in the same way. The lifted entry must not run again. */
            } else if (shadow(ctx)) {
                ++g_compared;
            } else {
                reason = "kernel stopped";
            }
        }
        if (reason) {
            ++g_fallbacks;
            refused(ctx, reason);
        }
        report();
        if (reason) game_original_vehicle_update(ctx);
    } catch (const std::exception& error) {
        std::fprintf(stderr, "NATIVE_VEHICLE_UPDATE_ERROR %s\n", error.what());
        std::abort();
    } catch (...) {
        std::fputs("NATIVE_VEHICLE_UPDATE_ERROR unknown exception\n", stderr);
        std::abort();
    }
}

/* The number of calls that the kernel completed. The checks read it. */
extern "C" uint64_t motorstorm_vehicle_update_native_runs() noexcept {
    return g_native.load(std::memory_order_relaxed);
}

extern "C" void motorstorm_vehicle_update_counters(uint64_t* out) noexcept {
    out[0] = g_native.load(std::memory_order_relaxed);
    out[1] = g_stops.load(std::memory_order_relaxed);
    out[2] = g_resumed.load(std::memory_order_relaxed);
    out[3] = g_compared.load(std::memory_order_relaxed);
    out[4] = g_fallbacks.load(std::memory_order_relaxed);
    out[5] = g_mismatches.load(std::memory_order_relaxed);
}

extern "C" const MotorstormVehicleTemplate* motorstorm_vehicle_update_template(void) {
    return g_batch_template.state.load(std::memory_order_acquire) == 2u ? &g_batch_template.data
                                                                        : nullptr;
}
