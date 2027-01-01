/* Paired shadow-verification and direct host adapter for the vehicle SPU batch:
   - VehicleSystemBase::ProcessAllVehiclesSPU (func_008A5F38)
   - VehicleSystemBase::WaitForCompletionSPU  (func_008A5F78)

   MS_VEHICLE_BATCH selects the mode:
   - unset, empty, or "0": off (direct pass-through to the lifted functions).
   - "verify": stage pre-SPU Vehicle inputs, run the lifted SPURS path untouched,
     run motorstorm_vehicle_update(&state) on the host with ctx=nullptr, restore
     saved pre-SPU PPU vtable and internal pointer words, and compare all 0x1E20
     bytes against guest RAM after WaitForCompletionSPU finishes.
   - "direct": stage admitted batches, execute independent vehicles on the host
     with isolated per-thread scratch stores without SPURS, hold outputs private
     until the matching WaitForCompletionSPU, verify descriptors/count/inputs and
     routes before publishing, and clear *(sys + 0x28) last.
   - any other value: fail loudly. */
#ifdef MOTORSTORM_VEHICLE_BATCH_FIXTURE
#include "vehicle_batch_fixture_api.h"
#else
#include "ppu_recomp.h"
#include "spu_float_simd.h"
#endif
#include "vehicle_batch.h"
#include "vehicle_update.h"
#if defined(PPU_FM4) && PPU_FM4
#include "vehicle_workers.h"
#endif

#include <atomic>
#include <chrono>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <memory>
#include <new>
#if defined(PPU_FM4) && PPU_FM4
#include <mutex>
#include <utility>
#endif
#include <stdexcept>
#include <string>

void game_original_vehicle_batch_process(ppu_context*);
void game_original_vehicle_batch_wait(ppu_context*);
#if defined(PPU_FM4) && PPU_FM4
// WaitForCompletionSPU calls it for each vehicle: new vtable words of the wheels, the engine
// and the components, and the pointers between them.
void func_0089F3E4(ppu_context*);
#endif
void motorstorm_vehicle_batch_process(ppu_context*);
void motorstorm_vehicle_batch_wait(ppu_context*);

namespace {

constexpr uint32_t kSysJobsOffset = 0x24u;
constexpr uint32_t kSysCountOffset = 0x28u;
// Keep the original marker at +0x38 outside every job and vehicle buffer.
constexpr uint32_t kSysMinBytes = 0x40u;
constexpr uint32_t kJobVehicleEaOffset = 0x40u;
constexpr uint32_t kJobDtOffset = 0x44u;
constexpr uint32_t kJobSubstepsOffset = 0x48u;
constexpr uint32_t kJobMaskOffset = 0x4Cu;
constexpr uint32_t kMinStackHeadroom = 0x1000u;
constexpr uint32_t kCallerLinkSaveBytes = 0x20u;
constexpr unsigned kMaxSavedMismatches = 4u;

constexpr uint32_t kWheelStride = 0x220u;
constexpr uint32_t kWheelOffsets[4] = {0x0000u, 0x0220u, 0x0440u, 0x0660u};
constexpr uint32_t kEngineSelfPtrOffset = 0x0EF0u;
constexpr uint32_t kEngineVtableOffset = 0x0F10u;
constexpr uint32_t kEngineLinkKindOffset = 0x0F54u;
constexpr uint32_t kEngineLinkPtrOffset = 0x0F58u;
constexpr uint32_t kEngineLinkIdxOffset = 0x0F5Cu;
constexpr uint32_t kComponentBaseOffset = 0x0F78u;
constexpr uint32_t kComponentStride = 0x78u;
constexpr uint32_t kComponentLinkCountOffset = 0x10u;
constexpr uint32_t kComponentLinksOffset = 0x14u;
constexpr uint32_t kComponentLinkStride = 0x18u;
constexpr uint32_t kComponentCountOffset = 0x11F4u;
constexpr uint32_t kMaxWheels = 4u;
constexpr uint32_t kMaxComponents = 4u;
constexpr uint32_t kMaxComponentLinks = 4u;

enum class Mode { off, verify, direct };

std::atomic<uint64_t> g_batches{0};
std::atomic<uint64_t> g_jobs{0};
std::atomic<uint64_t> g_mask1{0};
std::atomic<uint64_t> g_mask7{0};
std::atomic<uint64_t> g_other{0};
std::atomic<uint64_t> g_ok{0};
std::atomic<uint64_t> g_mismatch{0};
std::atomic<uint64_t> g_bails{0};
std::atomic<uint64_t> g_fallbacks{0};
std::atomic<uint64_t> g_direct_batches{0};
std::atomic<uint64_t> g_direct_jobs{0};
std::atomic<uint64_t> g_direct_mask1{0};
std::atomic<uint64_t> g_direct_mask7{0};
std::atomic<uint64_t> g_mask1_ns{0};
std::atomic<uint64_t> g_mask7_ns{0};
std::atomic<uint64_t> g_mask1_waves{0};
std::atomic<uint64_t> g_mask7_waves{0};
std::atomic<bool> g_warned_image_change{false};

uint32_t load_be32(const uint8_t* p) noexcept {
    return (static_cast<uint32_t>(p[0]) << 24) |
           (static_cast<uint32_t>(p[1]) << 16) |
           (static_cast<uint32_t>(p[2]) << 8) |
           static_cast<uint32_t>(p[3]);
}

void store_be32(uint8_t* p, uint32_t v) noexcept {
    p[0] = static_cast<uint8_t>(v >> 24);
    p[1] = static_cast<uint8_t>(v >> 16);
    p[2] = static_cast<uint8_t>(v >> 8);
    p[3] = static_cast<uint8_t>(v);
}

void store_be64(uint8_t* p, uint64_t v) noexcept {
    p[0] = static_cast<uint8_t>(v >> 56);
    p[1] = static_cast<uint8_t>(v >> 48);
    p[2] = static_cast<uint8_t>(v >> 40);
    p[3] = static_cast<uint8_t>(v >> 32);
    p[4] = static_cast<uint8_t>(v >> 24);
    p[5] = static_cast<uint8_t>(v >> 16);
    p[6] = static_cast<uint8_t>(v >> 8);
    p[7] = static_cast<uint8_t>(v);
}

void print_summary(bool force) noexcept {
    const uint64_t batches = g_batches.load(std::memory_order_relaxed);
    const uint64_t direct_batches = g_direct_batches.load(std::memory_order_relaxed);
    const uint64_t total_batches = batches + direct_batches;
    if (!force) {
        if (total_batches == 0u || (total_batches != 1u && total_batches % 256u != 0u)) return;
    } else if (total_batches == 0u && g_fallbacks.load(std::memory_order_relaxed) == 0u) {
        return;
    }
    const uint64_t m1_waves = g_mask1_waves.load(std::memory_order_relaxed);
    const uint64_t m7_waves = g_mask7_waves.load(std::memory_order_relaxed);
    const double m1_us = m1_waves
        ? (static_cast<double>(g_mask1_ns.load(std::memory_order_relaxed)) / 1000.0) /
              static_cast<double>(m1_waves)
        : 0.0;
    const double m7_us = m7_waves
        ? (static_cast<double>(g_mask7_ns.load(std::memory_order_relaxed)) / 1000.0) /
              static_cast<double>(m7_waves)
        : 0.0;
    std::fprintf(stderr,
                 "[vehicle-batch] batches=%llu jobs=%llu mask1=%llu mask7=%llu other=%llu "
                 "ok=%llu mismatch=%llu bails=%llu fallbacks=%llu "
                 "direct_batches=%llu direct_jobs=%llu direct_mask1=%llu direct_mask7=%llu "
                 "mask1_us=%.1f mask7_us=%.1f\n",
                 static_cast<unsigned long long>(batches),
                 static_cast<unsigned long long>(g_jobs.load(std::memory_order_relaxed)),
                 static_cast<unsigned long long>(g_mask1.load(std::memory_order_relaxed)),
                 static_cast<unsigned long long>(g_mask7.load(std::memory_order_relaxed)),
                 static_cast<unsigned long long>(g_other.load(std::memory_order_relaxed)),
                 static_cast<unsigned long long>(g_ok.load(std::memory_order_relaxed)),
                 static_cast<unsigned long long>(g_mismatch.load(std::memory_order_relaxed)),
                 static_cast<unsigned long long>(g_bails.load(std::memory_order_relaxed)),
                 static_cast<unsigned long long>(g_fallbacks.load(std::memory_order_relaxed)),
                 static_cast<unsigned long long>(direct_batches),
                 static_cast<unsigned long long>(g_direct_jobs.load(std::memory_order_relaxed)),
                 static_cast<unsigned long long>(g_direct_mask1.load(std::memory_order_relaxed)),
                 static_cast<unsigned long long>(g_direct_mask7.load(std::memory_order_relaxed)),
                 m1_us, m7_us);
}

void report_at_exit() noexcept {
    print_summary(true);
}

Mode mode() {
    static const Mode value = [] {
        const char* text = std::getenv("MS_VEHICLE_BATCH");
        if (!text || !text[0] || !std::strcmp(text, "0")) return Mode::off;
        if (!std::strcmp(text, "verify")) {
            std::atexit(report_at_exit);
            return Mode::verify;
        }
        if (!std::strcmp(text, "direct")) {
            std::atexit(report_at_exit);
            return Mode::direct;
        }
        std::fprintf(stderr,
                     "[vehicle-batch] invalid MS_VEHICLE_BATCH=%s (expected 0, verify or direct)\n",
                     text);
        throw std::runtime_error("MS_VEHICLE_BATCH must be 0, verify or direct");
    }();
    return value;
}

void warn_image_change_once() noexcept {
    if (!g_warned_image_change.exchange(true, std::memory_order_relaxed)) {
        std::fprintf(stderr, "[vehicle-batch] image-219 static LS region modified by kernel\n");
    }
}

void record_fallback(const char* reason) noexcept {
    const uint64_t n = g_fallbacks.fetch_add(1, std::memory_order_relaxed) + 1;
    if (n <= 8u || n % 4096u == 0u) {
        std::fprintf(stderr, "[vehicle-batch] fallback=%llu reason=%s\n",
                     static_cast<unsigned long long>(n), reason);
    }
}

bool is_valid_guest_range(uint32_t ea, uint32_t len) noexcept {
    if (ea < 0x10000u) return false;
    return static_cast<uint64_t>(ea) + len <= 0x100000000ull;
}

void read_guest_slow(uint32_t ea, uint8_t* dst, uint32_t len) noexcept {
    uint32_t off = 0;
    while (off < len && ((ea + off) & 7u) != 0u) {
        dst[off] = vm_read8(ea + off);
        ++off;
    }
    while (off + 8u <= len) {
        store_be64(dst + off, vm_read64(ea + off));
        off += 8u;
    }
    while (off < len) {
        dst[off] = vm_read8(ea + off);
        ++off;
    }
}

/* Reads guest bytes without rejecting the [0x45000000, 0x50000000) alias window.
   On PPU_FM4, plain readable pages and uniform ALIAS pages copy directly from
   vm_base; flagged or mixed pages fall back to vm_read64/vm_read8. */
bool read_guest_bytes(uint32_t ea, uint8_t* dst, uint32_t len) noexcept {
    if (!is_valid_guest_range(ea, len)) return false;
#if defined(PPU_FM4) && PPU_FM4
    uint32_t off = 0;
    while (off < len) {
        const uint32_t cur = ea + off;
        const uint32_t page_rem = PPU_FM_PAGE_SIZE - (cur & (PPU_FM_PAGE_SIZE - 1u));
        const uint32_t chunk = (len - off) < page_rem ? (len - off) : page_rem;
        const unsigned char k = ppu_fm_page(cur >> PPU_FM_PAGE_SHIFT);
        uint32_t direct_ea = cur;
        bool direct = false;
        if (!PPU_FM_LEAN(k, PPU_FM_K_READ | PPU_FM_K_SLOW_R)) {
            if (!PPU_FM_LEAN(k, PPU_FM_K_ALIAS)) {
                direct = !ppu_fm_oob(direct_ea, chunk);
            } else if (ppu_fm_alias_ea(PPU_FM_K_READ | PPU_FM_K_SLOW_R, &direct_ea)) {
                direct = !ppu_fm_oob(direct_ea, chunk);
            }
        }
        if (direct) {
            std::memcpy(dst + off, vm_base + direct_ea, chunk);
        } else {
            read_guest_slow(cur, dst + off, chunk);
        }
        off += chunk;
    }
#else
    read_guest_slow(ea, dst, len);
#endif
    return true;
}

bool ranges_overlap_u64(uint64_t a0, uint64_t alen, uint64_t b0, uint64_t blen) noexcept {
    return a0 < b0 + blen && b0 < a0 + alen;
}

bool template_layout_valid(const MotorstormVehicleTemplate* tmpl) noexcept {
    if (!tmpl) return false;
    if ((tmpl->r1 & 0xFu) != 0u || (tmpl->vehicle_ls & 0xFu) != 0u || (tmpl->xform_ls & 0xFu) != 0u)
        return false;
    if (tmpl->vehicle_ls > MOTORSTORM_VEHICLE_LS_SIZE - MOTORSTORM_VEHICLE_BYTES) return false;
    if (tmpl->xform_ls > MOTORSTORM_VEHICLE_LS_SIZE - MOTORSTORM_VEHICLE_XFORM_BYTES) return false;
    if (tmpl->r1 < kMinStackHeadroom ||
        tmpl->r1 > MOTORSTORM_VEHICLE_LS_SIZE - kCallerLinkSaveBytes)
        return false;
    const uint64_t img0 = MOTORSTORM_VEHICLE_IMAGE_BASE;
    const uint64_t img_len = MOTORSTORM_VEHICLE_IMAGE_SIZE;
    const uint64_t veh0 = tmpl->vehicle_ls;
    const uint64_t veh_len = MOTORSTORM_VEHICLE_BYTES;
    const uint64_t xf0 = tmpl->xform_ls;
    const uint64_t xf_len = MOTORSTORM_VEHICLE_XFORM_BYTES;
    const uint64_t stk0 = static_cast<uint64_t>(tmpl->r1) - kMinStackHeadroom;
    const uint64_t stk_len = static_cast<uint64_t>(kMinStackHeadroom) + kCallerLinkSaveBytes;
    if (ranges_overlap_u64(veh0, veh_len, img0, img_len)) return false;
    if (ranges_overlap_u64(xf0, xf_len, img0, img_len)) return false;
    if (ranges_overlap_u64(veh0, veh_len, xf0, xf_len)) return false;
    if (ranges_overlap_u64(stk0, stk_len, img0, img_len)) return false;
    if (ranges_overlap_u64(stk0, stk_len, veh0, veh_len)) return false;
    if (ranges_overlap_u64(stk0, stk_len, xf0, xf_len)) return false;
    return true;
}

/* Enters the runtime SPU float SIMD scope per wave on each executing thread and
   always restores the thread's MXCSR and scope flag on exit. */
struct SpuFloatScopeGuard {
#ifndef MOTORSTORM_VEHICLE_BATCH_FIXTURE
    uint64_t saved = 0u;
    SpuFloatScopeGuard() noexcept : saved(spu_sf_simd_enter()) {}
    ~SpuFloatScopeGuard() noexcept { spu_sf_simd_leave(saved); }
#else
    SpuFloatScopeGuard() noexcept {}
    ~SpuFloatScopeGuard() noexcept {}
#endif
    SpuFloatScopeGuard(const SpuFloatScopeGuard&) = delete;
    SpuFloatScopeGuard& operator=(const SpuFloatScopeGuard&) = delete;
};

enum class JobRunStatus { ok, invalid_topology, bailed, image_changed };

struct JobSlot {
    uint32_t vehicle_ea = 0;
    uint32_t vehicle_backing = 0;
    uint32_t dt_bits = 0;
    uint32_t num_substeps = 0;
    uint32_t mask = 0;
    uint32_t bail_pc = 0;
    uint32_t pc = 0;
    JobRunStatus status = JobRunStatus::ok;
    bool bailed = false;
    bool skipped = false;
    bool image_changed = false;
    alignas(16) uint8_t xform[MOTORSTORM_VEHICLE_XFORM_BYTES]{};
    alignas(16) uint8_t input[MOTORSTORM_VEHICLE_BYTES]{};
    alignas(16) uint8_t output[MOTORSTORM_VEHICLE_BYTES]{};
};

/* Per-thread isolated SPU local store and register file. Never shared across threads. */
struct ScratchStore {
    bool ls_initialized = false;
    const MotorstormVehicleTemplate* loaded_template = nullptr;
    alignas(64) uint8_t ls[MOTORSTORM_VEHICLE_LS_SIZE]{};
    alignas(16) u128 gpr[128]{};
};

struct BatchStorage {
    bool active = false;
    uint32_t active_sys = 0;
    uint32_t active_count = 0;
    uint32_t active_r1 = 0;
    uint32_t active_vehicle_ls = 0;
    uint32_t active_xform_ls = 0;
    uint32_t active_r5 = 0;
    JobSlot slots[MOTORSTORM_VEHICLE_MAX_JOBS]{};
    alignas(16) uint8_t post_wait[MOTORSTORM_VEHICLE_BYTES]{};
};

ScratchStore& caller_scratch() {
    static thread_local std::unique_ptr<ScratchStore> value;
    if (!value) value = std::make_unique<ScratchStore>();
    return *value;
}

BatchStorage& storage() {
    static thread_local std::unique_ptr<BatchStorage> value;
    if (!value) value = std::make_unique<BatchStorage>();
    return *value;
}

std::string save_mismatch(const BatchStorage& store, const JobSlot& slot,
                          const uint8_t* expected, uint64_t count) {
    try {
        const std::filesystem::path directory = "temp/vehicle-batch-shadow";
        std::filesystem::create_directories(directory);
        const std::filesystem::path path = directory / ("mismatch_" + std::to_string(count) + ".bin");
        std::FILE* file = std::fopen(path.string().c_str(), "wb");
        if (!file) return {};
        const uint32_t header[8] = {
            slot.vehicle_ea, slot.dt_bits, slot.num_substeps, slot.mask,
            store.active_r1, store.active_vehicle_ls, store.active_xform_ls, store.active_r5
        };
        const bool ok =
            std::fwrite("VBATCH01", 1, 8, file) == 8 &&
            std::fwrite(header, sizeof(header[0]), 8, file) == 8 &&
            std::fwrite(slot.xform, 1, MOTORSTORM_VEHICLE_XFORM_BYTES, file) == MOTORSTORM_VEHICLE_XFORM_BYTES &&
            std::fwrite(slot.input, 1, MOTORSTORM_VEHICLE_BYTES, file) == MOTORSTORM_VEHICLE_BYTES &&
            std::fwrite(expected, 1, MOTORSTORM_VEHICLE_BYTES, file) == MOTORSTORM_VEHICLE_BYTES &&
            std::fwrite(slot.output, 1, MOTORSTORM_VEHICLE_BYTES, file) == MOTORSTORM_VEHICLE_BYTES;
        std::fclose(file);
        return ok ? std::filesystem::absolute(path).string() : std::string();
    } catch (...) {
        return {};
    }
}

void ensure_ls_template(ScratchStore& store, const MotorstormVehicleTemplate* tmpl) noexcept {
    if (store.ls_initialized && store.loaded_template == tmpl) return;
    std::memset(store.ls, 0, sizeof(store.ls));
    std::memcpy(store.ls + MOTORSTORM_VEHICLE_IMAGE_BASE, tmpl->image, MOTORSTORM_VEHICLE_IMAGE_SIZE);
    store.ls_initialized = true;
    store.loaded_template = tmpl;
}

void log_kernel_bail(const JobSlot& slot) noexcept {
    const uint64_t b = g_bails.fetch_add(1u, std::memory_order_relaxed) + 1u;
    if (b <= 8u || b % 4096u == 0u) {
        std::fprintf(stderr,
                     "[vehicle-batch] kernel bail=%llu bail_pc=0x%05X pc=0x%05X "
                     "mask=%u substeps=%d vehicle_ea=0x%08X\n",
                     static_cast<unsigned long long>(b),
                     static_cast<unsigned>(slot.bail_pc),
                     static_cast<unsigned>(slot.pc),
                     static_cast<unsigned>(slot.mask),
                     static_cast<int>(static_cast<int32_t>(slot.num_substeps)),
                     static_cast<unsigned>(slot.vehicle_ea));
    }
}

/* Executes one staged vehicle job in the caller's private scratch store.
   Shared by verify mode and direct mode. */
JobRunStatus execute_vehicle_job(ScratchStore& store,
                                 const MotorstormVehicleTemplate* tmpl,
                                 JobSlot& slot,
                                 uint64_t* elapsed_ns) noexcept {
    ensure_ls_template(store, tmpl);
    slot.bailed = false;
    slot.skipped = false;
    slot.image_changed = false;
    slot.bail_pc = 0u;
    slot.pc = 0u;

    const auto t0 = elapsed_ns ? std::chrono::steady_clock::now()
                               : std::chrono::steady_clock::time_point{};
    std::memcpy(store.ls + tmpl->vehicle_ls, slot.input, MOTORSTORM_VEHICLE_BYTES);
    std::memcpy(store.ls + tmpl->xform_ls, slot.xform, MOTORSTORM_VEHICLE_XFORM_BYTES);

    MotorstormVehicleSavedWords saved{};
    if (!motorstorm_vehicle_patch_spu_vtables(store.ls, tmpl->vehicle_ls, &saved)) {
        slot.skipped = true;
        slot.status = JobRunStatus::invalid_topology;
        return JobRunStatus::invalid_topology;
    }

    /* Exact ABI from spu_func_00020C70: r4/r6/r8 are byte-rotations of the
       job tail quadword {vehicle_ea, dt_bits, num_substeps, mask}. */
    std::memset(store.gpr, 0, sizeof(store.gpr));
    store.gpr[0]._u32[0] = MOTORSTORM_VEHICLE_RETURN;
    store.gpr[1]._u32[0] = tmpl->r1;
    store.gpr[3]._u32[0] = tmpl->vehicle_ls;
    store.gpr[4]._u32[0] = slot.dt_bits;
    store.gpr[4]._u32[1] = slot.num_substeps;
    store.gpr[4]._u32[2] = slot.mask;
    store.gpr[4]._u32[3] = slot.vehicle_ea;
    store.gpr[5]._u32[0] = tmpl->r5;
    store.gpr[5]._u32[1] = tmpl->r5;
    store.gpr[5]._u32[2] = tmpl->r5;
    store.gpr[5]._u32[3] = tmpl->r5;
    store.gpr[6]._u32[0] = slot.num_substeps;
    store.gpr[6]._u32[1] = slot.mask;
    store.gpr[6]._u32[2] = slot.vehicle_ea;
    store.gpr[6]._u32[3] = slot.dt_bits;
    store.gpr[7]._u32[0] = tmpl->xform_ls;
    store.gpr[8]._u32[0] = slot.mask;
    store.gpr[8]._u32[1] = slot.vehicle_ea;
    store.gpr[8]._u32[2] = slot.dt_bits;
    store.gpr[8]._u32[3] = slot.num_substeps;

    MotorstormVehicleState state{};
    state.gpr = store.gpr;
    state.ls = store.ls;
    state.ctx = nullptr;
    state.resume = nullptr;
    const int completed = motorstorm_vehicle_update(&state);
    if (completed) {
        std::memcpy(slot.output, store.ls + tmpl->vehicle_ls, MOTORSTORM_VEHICLE_BYTES);
        motorstorm_vehicle_restore_ppu_words(slot.output, &saved);
        motorstorm_vehicle_patch_ppu_pointers(slot.output, slot.vehicle_ea);
    }
    if (elapsed_ns) {
        const auto t1 = std::chrono::steady_clock::now();
        *elapsed_ns = static_cast<uint64_t>(
            std::chrono::duration_cast<std::chrono::nanoseconds>(t1 - t0).count());
    }

    const bool image_changed =
        std::memcmp(store.ls + MOTORSTORM_VEHICLE_IMAGE_BASE, tmpl->image,
                    MOTORSTORM_VEHICLE_IMAGE_SIZE) != 0;
    if (image_changed) {
        slot.image_changed = true;
        store.ls_initialized = false;
    }

    if (!completed) {
        store.ls_initialized = false;
        slot.bailed = true;
        slot.bail_pc = state.bail_pc;
        slot.pc = state.pc;
        slot.status = JobRunStatus::bailed;
        return JobRunStatus::bailed;
    }
    if (image_changed) {
        slot.status = JobRunStatus::image_changed;
        return JobRunStatus::image_changed;
    }
    slot.status = JobRunStatus::ok;
    return JobRunStatus::ok;
}

#if defined(PPU_FM4) && PPU_FM4
constexpr uint32_t kMaxDirectMask7Substeps = 12u;
constexpr size_t kMaxDirectBatches = 4u;
/* PPU_FM_S_READ is a subset of PPU_FM_S_WRITE, so PPU_FM_K_SLOW_W already
   catches unarmed fastmem and every read/write diagnostic, count, or watch.
   PPU_FM_K_SLOW_R alone reflects default ppu_fm_spin_det=1 (PPU spin-loop
   detector) and must not disable direct vehicle batches on standalone runs. */
constexpr uint32_t kReadWriteRouteMask =
    PPU_FM_K_READ | PPU_FM_K_WRITE | PPU_FM_K_SLOW_W | PPU_FM_K_SYNC | PPU_FM_K_COH;

/* Resolves [ea, ea + len) to one contiguous direct backing range in vm_base
   that has no read/write/sync/coherency slow route and no mixed alias page. */
bool resolve_contiguous_rw(uint32_t ea, uint32_t len, uint32_t* out_backing) noexcept {
    if (!out_backing || len == 0u || !is_valid_guest_range(ea, len)) return false;
    uint32_t off = 0u;
    uint32_t backing_base = 0u;
    while (off < len) {
        const uint32_t cur = ea + off;
        const uint32_t page_rem = PPU_FM_PAGE_SIZE - (cur & (PPU_FM_PAGE_SIZE - 1u));
        const uint32_t chunk = (len - off) < page_rem ? (len - off) : page_rem;
        const unsigned char k = ppu_fm_page(cur >> PPU_FM_PAGE_SHIFT);
        if (PPU_FM_LEAN(k, kReadWriteRouteMask)) return false;
        uint32_t direct_ea = cur;
        if (PPU_FM_LEAN(k, PPU_FM_K_ALIAS)) {
            if (!ppu_fm_alias_ea(kReadWriteRouteMask, &direct_ea)) return false;
        }
        if (!is_valid_guest_range(direct_ea, chunk) || ppu_fm_oob(direct_ea, chunk)) {
            return false;
        }
        if (off == 0u) {
            backing_base = direct_ea;
        } else if (static_cast<uint64_t>(backing_base) + off !=
                   static_cast<uint64_t>(direct_ea)) {
            return false;
        }
        off += chunk;
    }
    *out_backing = backing_base;
    return true;
}

struct PendingDirectBatch {
    uint32_t sys = 0u;
    uint32_t sys_backing = 0u;
    uint32_t jobs_ea = 0u;
    uint32_t jobs_backing = 0u;
    uint32_t count = 0u;
    uint32_t mask = 0u;
    alignas(16) uint8_t raw_jobs[MOTORSTORM_VEHICLE_MAX_JOBS * MOTORSTORM_VEHICLE_JOB_BYTES]{};
    JobSlot slots[MOTORSTORM_VEHICLE_MAX_JOBS]{};
};

// A system owns at most one submitted wave. Keep the buffers for the next
// wave, but bound their lifetime cost even if a guest omits a wait.
struct PendingRegistry {
    std::mutex mutex;
    std::unique_ptr<PendingDirectBatch> active[kMaxDirectBatches];
    std::unique_ptr<PendingDirectBatch> spare[kMaxDirectBatches];
};

// Like the worker pool: never destroyed.
PendingRegistry& pending_registry() {
    static PendingRegistry& reg = *new PendingRegistry();
    return reg;
}

std::unique_ptr<PendingDirectBatch> acquire_pending_batch() noexcept {
    PendingRegistry& reg = pending_registry();
    {
        std::lock_guard<std::mutex> lk(reg.mutex);
        for (auto& batch : reg.spare)
            if (batch) return std::move(batch);
    }
    return std::unique_ptr<PendingDirectBatch>(new (std::nothrow) PendingDirectBatch());
}

void release_pending_batch(std::unique_ptr<PendingDirectBatch> batch) noexcept {
    if (!batch) return;
    PendingRegistry& reg = pending_registry();
    std::lock_guard<std::mutex> lk(reg.mutex);
    for (auto& spare : reg.spare) {
        if (!spare) {
            spare = std::move(batch);
            return;
        }
    }
}

bool store_pending_batch(std::unique_ptr<PendingDirectBatch> batch) noexcept {
    PendingRegistry& reg = pending_registry();
    std::lock_guard<std::mutex> lk(reg.mutex);
    for (const auto& owner : reg.active)
        if (owner && owner->sys == batch->sys) return false;
    for (auto& owner : reg.active) {
        if (!owner) {
            owner = std::move(batch);
            return true;
        }
    }
    return false;
}

std::unique_ptr<PendingDirectBatch> take_pending_batch(uint32_t sys) noexcept {
    PendingRegistry& reg = pending_registry();
    std::lock_guard<std::mutex> lk(reg.mutex);
    for (auto& owner : reg.active)
        if (owner && owner->sys == sys) return std::move(owner);
    return nullptr;
}

void discard_pending_owner(uint32_t sys) noexcept {
    release_pending_batch(take_pending_batch(sys));
}

struct DirectWaveContext {
    const MotorstormVehicleTemplate* tmpl = nullptr;
    JobSlot* slots = nullptr;
    uint32_t count = 0u;
    std::atomic<uint32_t> next_job{0u};
    std::atomic<bool> failed{false};
};

void direct_wave_worker(ScratchStore& store, void* raw_user) noexcept {
    auto* wave = static_cast<DirectWaveContext*>(raw_user);
    uint32_t idx = wave->next_job.fetch_add(1u, std::memory_order_relaxed);
    if (idx >= wave->count || wave->failed.load(std::memory_order_acquire)) {
        return;
    }

    SpuFloatScopeGuard float_scope;
    while (idx < wave->count) {
        if (wave->failed.load(std::memory_order_acquire)) {
            break;
        }
        JobSlot& slot = wave->slots[idx];
        const JobRunStatus st = execute_vehicle_job(store, wave->tmpl, slot, nullptr);
        if (st != JobRunStatus::ok) {
            wave->failed.store(true, std::memory_order_release);
            break;
        }
        idx = wave->next_job.fetch_add(1u, std::memory_order_relaxed);
    }
}

using DirectPool = motorstorm::vehicle_detail::VehicleWorkerPool<ScratchStore>;

/* MS_VEHICLE_WORKERS: the helper threads of the direct batches, 0 to
   kMaxWorkers. The game thread is always one more. */
uint32_t direct_workers_wanted() noexcept {
    const char* text = std::getenv("MS_VEHICLE_WORKERS");
    if (!text || !*text) return DirectPool::kDefaultWorkers;
    uint32_t value = 0u;
    const char* at = text;
    for (; *at >= '0' && *at <= '9' && value <= DirectPool::kMaxWorkers; ++at)
        value = value * 10u + static_cast<uint32_t>(*at - '0');
    if (*at || value > DirectPool::kMaxWorkers) {
        std::fprintf(stderr,
                     "[vehicle-batch] invalid MS_VEHICLE_WORKERS=%s (expected 0 to %u), using %u\n",
                     text, DirectPool::kMaxWorkers, DirectPool::kDefaultWorkers);
        return DirectPool::kDefaultWorkers;
    }
    return value;
}

// The pool lives as long as the process. A static object would end at exit()
// while the game thread can still start a wave.
DirectPool& direct_worker_pool() {
    static DirectPool& pool = *new DirectPool(direct_workers_wanted());
    static const bool logged = [] {
        std::fprintf(stderr, "[vehicle-batch] direct workers=%u\n", pool.worker_count());
        return true;
    }();
    (void)logged;
    return pool;
}

// The threads and the buffers of the first wave, made at the first batch that the
// game submits. That batch has no template yet and runs in the original code, so
// the start does not fall into the first direct wave of a race.
void prepare_direct_mode() {
    static const bool ready = [] {
        (void)direct_worker_pool();
        (void)caller_scratch();
        release_pending_batch(acquire_pending_batch());
        return true;
    }();
    (void)ready;
}
#endif

void verify_process(ppu_context* ctx) {
    BatchStorage& store = storage();
    store.active = false;
    const uint32_t sys = static_cast<uint32_t>(ctx->gpr[3]);
    if (!is_valid_guest_range(sys, kSysMinBytes)) {
        record_fallback("invalid sys");
        game_original_vehicle_batch_process(ctx);
        return;
    }

    const uint32_t count = vm_read32(sys + kSysCountOffset);
    if (count == 0u) {
        game_original_vehicle_batch_process(ctx);
        return;
    }

    const MotorstormVehicleTemplate* const tmpl = motorstorm_vehicle_update_template();
    if (!tmpl) {
        record_fallback("template not captured");
        game_original_vehicle_batch_process(ctx);
        return;
    }
    if (!template_layout_valid(tmpl)) {
        record_fallback("invalid template layout");
        game_original_vehicle_batch_process(ctx);
        return;
    }
    if (count > MOTORSTORM_VEHICLE_MAX_JOBS) {
        record_fallback("count exceeds 16");
        game_original_vehicle_batch_process(ctx);
        return;
    }

    const uint32_t jobs_ea = vm_read32(sys + kSysJobsOffset);
    if (!is_valid_guest_range(jobs_ea, count * MOTORSTORM_VEHICLE_JOB_BYTES)) {
        record_fallback("invalid jobs_ea");
        game_original_vehicle_batch_process(ctx);
        return;
    }

    /* Stage all descriptors and pre-SPU Vehicle inputs before SPURS starts DMA. */
    uint8_t raw_job[MOTORSTORM_VEHICLE_JOB_BYTES];
    for (uint32_t i = 0; i < count; ++i) {
        if (!read_guest_bytes(jobs_ea + i * MOTORSTORM_VEHICLE_JOB_BYTES, raw_job,
                              MOTORSTORM_VEHICLE_JOB_BYTES)) {
            record_fallback("job descriptor read");
            game_original_vehicle_batch_process(ctx);
            return;
        }
        JobSlot& slot = store.slots[i];
        slot.bailed = false;
        slot.skipped = false;
        slot.image_changed = false;
        slot.bail_pc = 0u;
        slot.pc = 0u;
        std::memcpy(slot.xform, raw_job, MOTORSTORM_VEHICLE_XFORM_BYTES);
        slot.vehicle_ea = load_be32(raw_job + kJobVehicleEaOffset);
        slot.dt_bits = load_be32(raw_job + kJobDtOffset);
        slot.num_substeps = load_be32(raw_job + kJobSubstepsOffset);
        slot.mask = load_be32(raw_job + kJobMaskOffset);
        if (!read_guest_bytes(slot.vehicle_ea, slot.input, MOTORSTORM_VEHICLE_BYTES)) {
            record_fallback("invalid vehicle_ea");
            game_original_vehicle_batch_process(ctx);
            return;
        }
    }

    /* Submit the real SPURS vehicle batch untouched. */
    game_original_vehicle_batch_process(ctx);

    /* Run isolated host verification on the staged pre-SPU copies. */
    store.active = true;
    store.active_sys = sys;
    store.active_count = count;
    store.active_r1 = tmpl->r1;
    store.active_vehicle_ls = tmpl->vehicle_ls;
    store.active_xform_ls = tmpl->xform_ls;
    store.active_r5 = tmpl->r5;

    uint64_t batch_mask1_ns = 0u;
    uint64_t batch_mask7_ns = 0u;
    bool had_mask1 = false;
    bool had_mask7 = false;

    {
        SpuFloatScopeGuard float_scope;
        for (uint32_t i = 0; i < count; ++i) {
            JobSlot& slot = store.slots[i];
            g_jobs.fetch_add(1u, std::memory_order_relaxed);
            if (slot.mask == 1u) {
                g_mask1.fetch_add(1u, std::memory_order_relaxed);
            } else if (slot.mask == 7u) {
                g_mask7.fetch_add(1u, std::memory_order_relaxed);
            } else {
                g_other.fetch_add(1u, std::memory_order_relaxed);
            }

            uint64_t elapsed_ns = 0u;
            const JobRunStatus status =
                execute_vehicle_job(caller_scratch(), tmpl, slot, &elapsed_ns);
            if (slot.image_changed) {
                warn_image_change_once();
            }
            if (status == JobRunStatus::invalid_topology) {
                record_fallback("invalid vehicle topology");
                continue;
            }
            if (status == JobRunStatus::bailed) {
                log_kernel_bail(slot);
                continue;
            }
            if (slot.mask == 1u) {
                batch_mask1_ns += elapsed_ns;
                had_mask1 = true;
            } else if (slot.mask == 7u) {
                batch_mask7_ns += elapsed_ns;
                had_mask7 = true;
            }
        }
    }

    if (had_mask1) {
        g_mask1_ns.fetch_add(batch_mask1_ns, std::memory_order_relaxed);
        g_mask1_waves.fetch_add(1u, std::memory_order_relaxed);
    }
    if (had_mask7) {
        g_mask7_ns.fetch_add(batch_mask7_ns, std::memory_order_relaxed);
        g_mask7_waves.fetch_add(1u, std::memory_order_relaxed);
    }
}

void verify_wait(ppu_context* ctx) {
    const uint32_t sys = static_cast<uint32_t>(ctx->gpr[3]);
    game_original_vehicle_batch_wait(ctx);

    BatchStorage& store = storage();
    if (!store.active || store.active_sys != sys) return;
    store.active = false;

    for (uint32_t i = 0; i < store.active_count; ++i) {
        const JobSlot& slot = store.slots[i];
        if (slot.bailed || slot.skipped) continue;
        if (!read_guest_bytes(slot.vehicle_ea, store.post_wait, MOTORSTORM_VEHICLE_BYTES)) {
            record_fallback("post-wait vehicle read");
            continue;
        }
        if (std::memcmp(store.post_wait, slot.output, MOTORSTORM_VEHICLE_BYTES) == 0) {
            g_ok.fetch_add(1u, std::memory_order_relaxed);
            continue;
        }
        size_t first = MOTORSTORM_VEHICLE_BYTES;
        size_t diff_bytes = 0;
        for (size_t b = 0; b < MOTORSTORM_VEHICLE_BYTES; ++b) {
            if (store.post_wait[b] != slot.output[b]) {
                if (first == MOTORSTORM_VEHICLE_BYTES) first = b;
                ++diff_bytes;
            }
        }
        const uint64_t count = g_mismatch.fetch_add(1u, std::memory_order_relaxed) + 1u;
        const std::string file = count <= kMaxSavedMismatches
            ? save_mismatch(store, slot, store.post_wait, count)
            : std::string();
        if (count <= 8u || count % 4096u == 0u) {
            const uint32_t word_off = static_cast<uint32_t>(first & ~size_t(3u));
            const uint32_t expected_word = load_be32(store.post_wait + word_off);
            const uint32_t actual_word = load_be32(slot.output + word_off);
            std::fprintf(stderr,
                         "VEHICLE_BATCH_SHADOW_MISMATCH count=%llu offset=0x%04zX word_off=0x%04X "
                         "expected=0x%08X actual=0x%08X diff_bytes=%zu mask=%u substeps=%d "
                         "vehicle_ea=0x%08X file=%s\n",
                         static_cast<unsigned long long>(count), first,
                         static_cast<unsigned>(word_off),
                         static_cast<unsigned>(expected_word),
                         static_cast<unsigned>(actual_word),
                         diff_bytes, static_cast<unsigned>(slot.mask),
                         static_cast<int>(static_cast<int32_t>(slot.num_substeps)),
                         static_cast<unsigned>(slot.vehicle_ea),
                         file.empty() ? "-" : file.c_str());
        }
    }

    g_batches.fetch_add(1u, std::memory_order_relaxed);
    print_summary(false);
}

void direct_process(ppu_context* ctx) {
#if !(defined(PPU_FM4) && PPU_FM4)
    record_fallback("ppu_fm4 unavailable");
    game_original_vehicle_batch_process(ctx);
#else
    prepare_direct_mode();
    const uint32_t sys = static_cast<uint32_t>(ctx->gpr[3]);
    if (!is_valid_guest_range(sys, kSysMinBytes)) {
        record_fallback("invalid sys");
        game_original_vehicle_batch_process(ctx);
        return;
    }

    auto fallback_direct = [&](const char* reason) {
        discard_pending_owner(sys);
        record_fallback(reason);
        game_original_vehicle_batch_process(ctx);
    };

    uint32_t sys_backing = 0u;
    if (!resolve_contiguous_rw(sys, kSysMinBytes, &sys_backing)) {
        fallback_direct("routed sys");
        return;
    }

    const uint32_t count = load_be32(vm_base + sys_backing + kSysCountOffset);
    if (count == 0u) {
        discard_pending_owner(sys);
        game_original_vehicle_batch_process(ctx);
        return;
    }

    const MotorstormVehicleTemplate* const tmpl = motorstorm_vehicle_update_template();
    if (!tmpl) {
        fallback_direct("template not captured");
        return;
    }
    if (!template_layout_valid(tmpl)) {
        fallback_direct("invalid template layout");
        return;
    }
    if (count > MOTORSTORM_VEHICLE_MAX_JOBS) {
        fallback_direct("count exceeds 16");
        return;
    }

    const uint32_t jobs_ea = load_be32(vm_base + sys_backing + kSysJobsOffset);
    const uint32_t jobs_bytes = count * MOTORSTORM_VEHICLE_JOB_BYTES;
    uint32_t jobs_backing = 0u;
    if (!resolve_contiguous_rw(jobs_ea, jobs_bytes, &jobs_backing)) {
        fallback_direct("routed jobs");
        return;
    }
    if (ranges_overlap_u64(sys, kSysMinBytes, jobs_ea, jobs_bytes) ||
        ranges_overlap_u64(sys_backing, kSysMinBytes, jobs_backing, jobs_bytes)) {
        fallback_direct("sys overlaps jobs");
        return;
    }

    // A batch of this system that the game never waited for is void now.
    discard_pending_owner(sys);
    std::unique_ptr<PendingDirectBatch> batch = acquire_pending_batch();
    if (!batch) {
        fallback_direct("batch allocation failed");
        return;
    }
    batch->sys = sys;
    batch->sys_backing = sys_backing;
    batch->jobs_ea = jobs_ea;
    batch->jobs_backing = jobs_backing;
    batch->count = count;
    std::memcpy(batch->raw_jobs, vm_base + jobs_backing, jobs_bytes);

    uint32_t batch_mask = 0u;
    uint32_t active_work_jobs = 0u;
    for (uint32_t i = 0u; i < count; ++i) {
        const uint8_t* const raw_job = batch->raw_jobs + i * MOTORSTORM_VEHICLE_JOB_BYTES;
        JobSlot& slot = batch->slots[i];
        slot.bailed = false;
        slot.skipped = false;
        slot.image_changed = false;
        slot.bail_pc = 0u;
        slot.pc = 0u;
        slot.status = JobRunStatus::ok;
        std::memcpy(slot.xform, raw_job, MOTORSTORM_VEHICLE_XFORM_BYTES);
        slot.vehicle_ea = load_be32(raw_job + kJobVehicleEaOffset);
        slot.dt_bits = load_be32(raw_job + kJobDtOffset);
        slot.num_substeps = load_be32(raw_job + kJobSubstepsOffset);
        slot.mask = load_be32(raw_job + kJobMaskOffset);

        if (i == 0u) {
            batch_mask = slot.mask;
            if (batch_mask != 1u && batch_mask != 7u) {
                release_pending_batch(std::move(batch));
                fallback_direct("unsupported mask");
                return;
            }
        } else if (slot.mask != batch_mask) {
            release_pending_batch(std::move(batch));
            fallback_direct("mixed mask");
            return;
        }

        if (batch_mask == 1u) {
            if (slot.num_substeps != 1u) {
                release_pending_batch(std::move(batch));
                fallback_direct("unsupported mask1 substeps");
                return;
            }
        } else if (slot.num_substeps > kMaxDirectMask7Substeps) {
            release_pending_batch(std::move(batch));
            fallback_direct("unsupported mask7 substeps");
            return;
        }

        if (slot.num_substeps > 0u && (slot.dt_bits & 0x7FFFFFFFu) != 0u) {
            ++active_work_jobs;
        }

        if (!resolve_contiguous_rw(slot.vehicle_ea, MOTORSTORM_VEHICLE_BYTES,
                                   &slot.vehicle_backing)) {
            release_pending_batch(std::move(batch));
            fallback_direct("routed vehicle");
            return;
        }
        if (ranges_overlap_u64(slot.vehicle_ea, MOTORSTORM_VEHICLE_BYTES, sys, kSysMinBytes) ||
            ranges_overlap_u64(slot.vehicle_backing, MOTORSTORM_VEHICLE_BYTES,
                               sys_backing, kSysMinBytes)) {
            release_pending_batch(std::move(batch));
            fallback_direct("vehicle overlaps sys");
            return;
        }
        if (ranges_overlap_u64(slot.vehicle_ea, MOTORSTORM_VEHICLE_BYTES, jobs_ea, jobs_bytes) ||
            ranges_overlap_u64(slot.vehicle_backing, MOTORSTORM_VEHICLE_BYTES,
                               jobs_backing, jobs_bytes)) {
            release_pending_batch(std::move(batch));
            fallback_direct("vehicle overlaps jobs");
            return;
        }
        for (uint32_t j = 0u; j < i; ++j) {
            if (ranges_overlap_u64(slot.vehicle_ea, MOTORSTORM_VEHICLE_BYTES,
                                   batch->slots[j].vehicle_ea, MOTORSTORM_VEHICLE_BYTES) ||
                ranges_overlap_u64(slot.vehicle_backing, MOTORSTORM_VEHICLE_BYTES,
                                   batch->slots[j].vehicle_backing, MOTORSTORM_VEHICLE_BYTES)) {
                release_pending_batch(std::move(batch));
                fallback_direct("overlapping vehicles");
                return;
            }
        }

        std::memcpy(slot.input, vm_base + slot.vehicle_backing, MOTORSTORM_VEHICLE_BYTES);
    }
    batch->mask = batch_mask;

    DirectWaveContext wave{};
    wave.tmpl = tmpl;
    wave.slots = batch->slots;
    wave.count = count;

    const uint32_t max_pool_threads = direct_worker_pool().worker_count() + 1u;
    uint32_t max_threads = 1u;
    if (count > 1u && active_work_jobs > 1u &&
        !(batch_mask == 1u && active_work_jobs <= 2u)) {
        max_threads = active_work_jobs < max_pool_threads ? active_work_jobs : max_pool_threads;
    }
    ScratchStore& caller_store = caller_scratch();
    if (max_threads <= 1u) {
        direct_wave_worker(caller_store, &wave);
    } else {
        direct_worker_pool().run_wave(
            count, max_threads, caller_store,
            motorstorm::vehicle_detail::VehicleWorkerPool<ScratchStore>::WaveTask{
                &direct_wave_worker, &wave});
    }

    if (wave.failed.load(std::memory_order_acquire)) {
        const char* fail_reason = "kernel failure";
        bool reason_set = false;
        for (uint32_t i = 0u; i < count; ++i) {
            const JobSlot& slot = batch->slots[i];
            if (slot.image_changed) {
                warn_image_change_once();
            }
            if (slot.status == JobRunStatus::bailed) {
                log_kernel_bail(slot);
                if (!reason_set) {
                    fail_reason = "kernel bail";
                    reason_set = true;
                }
            } else if (slot.status == JobRunStatus::invalid_topology) {
                if (!reason_set) {
                    fail_reason = "invalid vehicle topology";
                    reason_set = true;
                }
            } else if (slot.status == JobRunStatus::image_changed) {
                if (!reason_set) {
                    fail_reason = "image modified";
                    reason_set = true;
                }
            }
        }
        release_pending_batch(std::move(batch));
        fallback_direct(fail_reason);
        return;
    }

    if (!store_pending_batch(std::move(batch))) {
        fallback_direct("duplicate owner or full pending registry");
        return;
    }
#endif
}

void direct_wait(ppu_context* ctx) {
#if defined(PPU_FM4) && PPU_FM4
    const uint32_t sys = static_cast<uint32_t>(ctx->gpr[3]);
    std::unique_ptr<PendingDirectBatch> batch = take_pending_batch(sys);
    if (!batch) {
        game_original_vehicle_batch_wait(ctx);
        return;
    }

    const char* stale_reason = nullptr;
    uint32_t cur_sys_backing = 0u;
    uint32_t cur_jobs_backing = 0u;
    const uint32_t jobs_bytes = batch->count * MOTORSTORM_VEHICLE_JOB_BYTES;

    if (!resolve_contiguous_rw(sys, kSysMinBytes, &cur_sys_backing) ||
        cur_sys_backing != batch->sys_backing) {
        stale_reason = "stale sys route";
    } else if (load_be32(vm_base + cur_sys_backing + kSysCountOffset) != batch->count) {
        stale_reason = "stale count";
    } else if (load_be32(vm_base + cur_sys_backing + kSysJobsOffset) != batch->jobs_ea) {
        stale_reason = "stale jobs_ea";
    } else if (!resolve_contiguous_rw(batch->jobs_ea, jobs_bytes, &cur_jobs_backing) ||
               cur_jobs_backing != batch->jobs_backing) {
        stale_reason = "stale jobs route";
    } else if (std::memcmp(vm_base + cur_jobs_backing, batch->raw_jobs, jobs_bytes) != 0) {
        stale_reason = "stale descriptors";
    } else {
        for (uint32_t i = 0u; i < batch->count; ++i) {
            const JobSlot& slot = batch->slots[i];
            // Equal descriptors and backing addresses preserve the overlap
            // checks from submission. A remap is stale even for equal bytes.
            uint32_t backing = 0u;
            if (!resolve_contiguous_rw(slot.vehicle_ea, MOTORSTORM_VEHICLE_BYTES, &backing) ||
                backing != slot.vehicle_backing) {
                stale_reason = "stale vehicle route";
                break;
            }
            if (std::memcmp(vm_base + backing, slot.input,
                            MOTORSTORM_VEHICLE_BYTES) != 0) {
                stale_reason = "stale vehicle input";
                break;
            }
        }
    }

    if (stale_reason) {
        release_pending_batch(std::move(batch));
        record_fallback(stale_reason);
        const uint64_t saved_r3 = ctx->gpr[3];
        game_original_vehicle_batch_process(ctx);
        ctx->gpr[3] = saved_r3;
        game_original_vehicle_batch_wait(ctx);
        return;
    }

    for (uint32_t i = 0u; i < batch->count; ++i) {
        std::memcpy(vm_base + batch->slots[i].vehicle_backing, batch->slots[i].output,
                    MOTORSTORM_VEHICLE_BYTES);
    }
    // The last step of the original wait. Its vtable words come from constructors and not
    // from the input of the vehicle, so the function of the game writes them here too.
    const ppu_context saved = *ctx;
    for (uint32_t i = 0u; i < batch->count; ++i) {
        ctx->gpr[3] = batch->slots[i].vehicle_ea;
        func_0089F3E4(ctx);
    }
    *ctx = saved;
    std::atomic_thread_fence(std::memory_order_release);
    vm_write32(sys + kSysCountOffset, 0u);

    g_direct_batches.fetch_add(1u, std::memory_order_relaxed);
    g_direct_jobs.fetch_add(batch->count, std::memory_order_relaxed);
    auto& published = batch->mask == 1u ? g_direct_mask1 : g_direct_mask7;
    published.fetch_add(batch->count, std::memory_order_relaxed);
    release_pending_batch(std::move(batch));
    print_summary(false);
#else
    game_original_vehicle_batch_wait(ctx);
#endif
}

}  // namespace

extern "C" int motorstorm_vehicle_patch_spu_vtables(uint8_t* ls, uint32_t vehicle_ls,
                                                    MotorstormVehicleSavedWords* saved) {
    if (!ls || (vehicle_ls & 0xFu) != 0u ||
        vehicle_ls > MOTORSTORM_VEHICLE_LS_SIZE - MOTORSTORM_VEHICLE_BYTES)
        return 0;
    uint8_t* const v = ls + vehicle_ls;
    const int32_t comp_count = static_cast<int32_t>(load_be32(v + kComponentCountOffset));
    if (comp_count < 0 || comp_count > static_cast<int32_t>(kMaxComponents)) return 0;

    const uint32_t eng_kind = load_be32(v + kEngineLinkKindOffset);
    const uint32_t eng_idx = load_be32(v + kEngineLinkIdxOffset);
    if ((eng_kind == 1u && eng_idx >= kMaxComponents) ||
        (eng_kind == 2u && eng_idx >= kMaxWheels))
        return 0;

    for (int32_t i = 0; i < comp_count; ++i) {
        const uint32_t comp_off = kComponentBaseOffset + kComponentStride * static_cast<uint32_t>(i);
        const int32_t link_count = static_cast<int32_t>(load_be32(v + comp_off + kComponentLinkCountOffset));
        if (link_count < 0 || link_count > static_cast<int32_t>(kMaxComponentLinks)) return 0;
        for (int32_t j = 0; j < link_count; ++j) {
            const uint32_t entry_off = comp_off + kComponentLinksOffset +
                                       kComponentLinkStride * static_cast<uint32_t>(j);
            const uint32_t kind = load_be32(v + entry_off + 4u);
            const uint32_t idx = load_be32(v + entry_off + 8u);
            if ((kind == 1u && idx >= kMaxComponents) ||
                (kind == 2u && idx >= kMaxWheels))
                return 0;
        }
    }

    if (saved) saved->count = 0u;
    auto patch_word = [&](uint32_t offset, uint32_t replacement) noexcept -> bool {
        if (saved) {
            if (saved->count >= MOTORSTORM_VEHICLE_MAX_SAVED_WORDS) return false;
            saved->words[saved->count].offset = offset;
            saved->words[saved->count].value = load_be32(v + offset);
            ++saved->count;
        }
        store_be32(v + offset, replacement);
        return true;
    };

    if (!patch_word(kEngineVtableOffset, MOTORSTORM_VEHICLE_SPU_VT_ENGINE)) return 0;
    for (uint32_t i = 0; i < kMaxComponents; ++i) {
        if (!patch_word(kComponentBaseOffset + kComponentStride * i,
                        MOTORSTORM_VEHICLE_SPU_VT_COMPONENT))
            return 0;
    }
    for (uint32_t i = 0; i < kMaxWheels; ++i) {
        if (!patch_word(kWheelOffsets[i], MOTORSTORM_VEHICLE_SPU_VT_WHEEL)) return 0;
    }
    if (!patch_word(kEngineSelfPtrOffset, vehicle_ls + kEngineVtableOffset)) return 0;
    if (eng_kind == 1u) {
        if (!patch_word(kEngineLinkPtrOffset,
                        vehicle_ls + kComponentBaseOffset + kComponentStride * eng_idx))
            return 0;
    } else if (eng_kind == 2u) {
        if (!patch_word(kEngineLinkPtrOffset, vehicle_ls + kWheelOffsets[eng_idx])) return 0;
    }
    for (int32_t i = 0; i < comp_count; ++i) {
        const uint32_t comp_off = kComponentBaseOffset + kComponentStride * static_cast<uint32_t>(i);
        const int32_t link_count = static_cast<int32_t>(load_be32(v + comp_off + kComponentLinkCountOffset));
        for (int32_t j = 0; j < link_count; ++j) {
            const uint32_t entry_off = comp_off + kComponentLinksOffset +
                                       kComponentLinkStride * static_cast<uint32_t>(j);
            const uint32_t kind = load_be32(v + entry_off + 4u);
            const uint32_t idx = load_be32(v + entry_off + 8u);
            if (kind == 1u) {
                if (!patch_word(entry_off,
                                vehicle_ls + kComponentBaseOffset + kComponentStride * idx))
                    return 0;
            } else if (kind == 2u) {
                if (!patch_word(entry_off, vehicle_ls + kWheelOffsets[idx])) return 0;
            }
        }
    }
    return 1;
}

extern "C" void motorstorm_vehicle_restore_ppu_words(uint8_t* vehicle_bytes,
                                                     const MotorstormVehicleSavedWords* saved) {
    if (!vehicle_bytes || !saved) return;
    const uint32_t count = saved->count < MOTORSTORM_VEHICLE_MAX_SAVED_WORDS
        ? saved->count
        : static_cast<uint32_t>(MOTORSTORM_VEHICLE_MAX_SAVED_WORDS);
    for (uint32_t i = 0; i < count; ++i) {
        const uint32_t off = saved->words[i].offset;
        if (off + 4u <= MOTORSTORM_VEHICLE_BYTES) {
            store_be32(vehicle_bytes + off, saved->words[i].value);
        }
    }
}

extern "C" void motorstorm_vehicle_patch_ppu_pointers(uint8_t* vehicle_bytes, uint32_t vehicle_ea) {
    if (!vehicle_bytes) return;
    uint8_t* const v = vehicle_bytes;
    // Another kind than a component (1) or a wheel (2) keeps its pointer.
    const auto patch_link = [v, vehicle_ea](uint32_t pointer_off, uint32_t kind, uint32_t idx) noexcept {
        if (kind == 1u) {
            store_be32(v + pointer_off, vehicle_ea + kComponentBaseOffset + kComponentStride * idx);
        } else if (kind == 2u) {
            store_be32(v + pointer_off, vehicle_ea + kWheelStride * idx);
        }
    };
    store_be32(v + kEngineSelfPtrOffset, vehicle_ea + kEngineVtableOffset);
    patch_link(kEngineLinkPtrOffset, load_be32(v + kEngineLinkKindOffset), load_be32(v + kEngineLinkIdxOffset));
    const uint32_t comp_count = load_be32(v + kComponentCountOffset);
    for (uint32_t i = 0; i < comp_count && i < kMaxComponents; ++i) {
        const uint32_t comp_off = kComponentBaseOffset + kComponentStride * i;
        const uint32_t link_count = load_be32(v + comp_off + kComponentLinkCountOffset);
        for (uint32_t j = 0; j < link_count && j < kMaxComponentLinks; ++j) {
            const uint32_t entry_off = comp_off + kComponentLinksOffset + kComponentLinkStride * j;
            patch_link(entry_off, load_be32(v + entry_off + 4u), load_be32(v + entry_off + 8u));
        }
    }
}

extern "C" void motorstorm_vehicle_batch_stats(MotorstormVehicleBatchStats* out) {
    if (!out) return;
    const uint64_t m1_waves = g_mask1_waves.load(std::memory_order_relaxed);
    const uint64_t m7_waves = g_mask7_waves.load(std::memory_order_relaxed);
    out->batches = g_batches.load(std::memory_order_relaxed);
    out->jobs = g_jobs.load(std::memory_order_relaxed);
    out->mask1 = g_mask1.load(std::memory_order_relaxed);
    out->mask7 = g_mask7.load(std::memory_order_relaxed);
    out->other = g_other.load(std::memory_order_relaxed);
    out->ok = g_ok.load(std::memory_order_relaxed);
    out->mismatch = g_mismatch.load(std::memory_order_relaxed);
    out->bails = g_bails.load(std::memory_order_relaxed);
    out->fallbacks = g_fallbacks.load(std::memory_order_relaxed);
    out->direct_batches = g_direct_batches.load(std::memory_order_relaxed);
    out->direct_jobs = g_direct_jobs.load(std::memory_order_relaxed);
    out->mask1_us = m1_waves
        ? (static_cast<double>(g_mask1_ns.load(std::memory_order_relaxed)) / 1000.0) /
              static_cast<double>(m1_waves)
        : 0.0;
    out->mask7_us = m7_waves
        ? (static_cast<double>(g_mask7_ns.load(std::memory_order_relaxed)) / 1000.0) /
              static_cast<double>(m7_waves)
        : 0.0;
}

void motorstorm_vehicle_batch_process(ppu_context* ctx) {
    const Mode cur_mode = mode();
    if (cur_mode == Mode::off) {
        game_original_vehicle_batch_process(ctx);
        return;
    }
    if (cur_mode == Mode::verify) {
        verify_process(ctx);
        return;
    }
    direct_process(ctx);
}

void motorstorm_vehicle_batch_wait(ppu_context* ctx) {
    const Mode cur_mode = mode();
    if (cur_mode == Mode::off) {
        game_original_vehicle_batch_wait(ctx);
        return;
    }
    if (cur_mode == Mode::verify) {
        verify_wait(ctx);
        return;
    }
    direct_wait(ctx);
}
