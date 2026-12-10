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

   The lifted code runs when the mode is off, when the admission refuses the context, or when the
   kernel stops before the return address. A stop puts back the local store pages that the kernel
   changed (copy on write).

   MS_NATIVE_VEHICLE_UPDATE selects the mode. Absent or "0": lifted code only. "1": kernel.
   "shadow": the kernel runs on a copy and the lifted code runs on the live context. Shadow
   compares the results without treating a reservation loss from another processor as a kernel
   difference. A difference counts, prints a line and writes the entry state with both results
   to temp/vehicle-shadow/ (the first four of the process). */
#include "spu_context.h"
#include "spu_coherency.h"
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
}

namespace {

constexpr uint32_t kImage = 0x4000; /* image 219 fills 0x4000..0x21400 of the local store */
constexpr uint32_t kImageEnd = 0x21400;
constexpr int kImageId = 219; /* id of the image registry of the runtime */
constexpr uint32_t kPage = 0x1000;
constexpr uint32_t kPages = MOTORSTORM_VEHICLE_LS_SIZE / kPage;

enum class Mode { reference, shadow, native };

Mode mode() {
    static const Mode value = [] {
        const char* text = std::getenv("MS_NATIVE_VEHICLE_UPDATE");
        if (text && !std::strcmp(text, "1")) return Mode::native;
        return text && !std::strcmp(text, "shadow") ? Mode::shadow : Mode::reference;
    }();
    return value;
}

std::atomic<uint64_t> g_calls, g_native, g_compared, g_fallbacks, g_mismatches;

struct alignas(64) Box {
    spu_context context;
};

/* Storage of one thread. A thread runs one SPU context at a time. The thread frees the storage
   when it ends. */
struct Storage {
    uint8_t* saved = static_cast<uint8_t*>(std::calloc(MOTORSTORM_VEHICLE_LS_SIZE, 1));
    Box* boxes = nullptr; /* entry and kernel copies */
    unsigned depth = 0; /* 1 while a shadow compare runs on this thread */
    ~Storage() {
        std::free(saved);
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
    std::fprintf(stderr, "[native-vehicle-update] completed=%llu compared=%llu fallbacks=%llu mismatches=%llu\n",
                 (unsigned long long)g_native.load(std::memory_order_relaxed),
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

/* The kernel runs only in the state of the kernel pairs: the call bracket of the job, image 219
   alone in the local store, no pending interrupt, no local store probe. The kernel loads and
   stores without the probe path of the lifted accessors. Returns the reason of a refusal. */
const char* admission(const spu_context* ctx) {
    if (!game_vehicle_update_code_matches(ctx)) return "code identity";
    if (!ctx->host_depth) return "not inside a call";
    if ((ctx->gpr[0]._u32[0] & 0x3ffffu) != MOTORSTORM_VEHICLE_RETURN) return "return address";
    if (!ctx->policy_mode || ctx->ls != ctx->ls_store || ctx->status != SPU_STATUS_RUNNING)
        return "context policy";
    if (ctx->list_stall_mask || !ctx->int_enable || (ctx->event_mask & ~2u) || ctx->irq_saved)
        return "interrupt state";
    /* A reservation of the context is not a condition: the extent has no atomic operation, so
       the kernel does not read or change it. The call holds a reservation in the game. */
    if (*(const volatile uint32_t*)&ctx->event_status & ctx->event_mask) return "pending event";
    if (g_spu_ls_gate < 0) spu_ls_gate_init();
    if (g_spu_ls_gate != 0) return "local store probe";
    if (!image_is_plain(ctx)) return "resident overlay";
    return nullptr;
}

/* Runs the kernel on the local store of ctx. Returns true: the registers of the return are in
   ctx->gpr and ctx->pc is set. Returns false: the kernel stopped. The local store is then as it
   was at the entry. */
bool run_kernel(spu_context* ctx) {
    MotorstormVehicleState state;
    std::memset(&state, 0, sizeof state);
    state.ctx = ctx;
    state.ls = ctx->ls;
    state.saved = storage().saved;
    std::memcpy(state.gpr, ctx->gpr, sizeof state.gpr);
    motorstorm::job_trace_event(motorstorm::job_trace::kKernelEnter, static_cast<std::uint32_t>(kImageId));
    const bool done = motorstorm_vehicle_update(&state) != 0;
    motorstorm::job_trace_event(motorstorm::job_trace::kKernelExit, static_cast<std::uint32_t>(kImageId));
    if (!done) {
        const uint8_t* saved = state.saved;
        for (uint32_t page = 0; page < kPages; ++page)
            if (state.dirty & (1ull << page))
                std::memcpy(ctx->ls + kPage * page, saved + kPage * page, kPage);
        return false;
    }
    std::memcpy(ctx->gpr, state.gpr, sizeof ctx->gpr);
    ctx->pc = state.gpr[0]._u32[0]; /* SPU_RET of the lifted path: pc is word 0 of r0 */
    return true;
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
    if (!run_kernel(candidate)) return false;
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
        if (mode() == Mode::reference) {
            game_original_vehicle_update(ctx);
            return;
        }
        ++g_calls;
        const char* reason = admission(ctx);
        if (!reason) {
            const bool done = mode() == Mode::native ? run_kernel(ctx) : shadow(ctx);
            if (done) ++g_native;
            if (mode() == Mode::shadow && done) ++g_compared;
            if (!done) reason = "kernel stopped";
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
