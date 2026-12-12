/* Shadow verification adapter for the vehicle SPU batch:
   - VehicleSystemBase::ProcessAllVehiclesSPU (func_008A5F38)
   - VehicleSystemBase::WaitForCompletionSPU  (func_008A5F78)

   MS_VEHICLE_BATCH selects the mode:
   - unset, empty, or "0": off (direct pass-through to the lifted functions).
   - "verify": stage pre-SPU Vehicle inputs, run the lifted SPURS path untouched,
     run motorstorm_vehicle_update(&state) directly on the host with ctx=nullptr,
     restore saved pre-SPU PPU vtable and internal pointer words, and compare all
     0x1E20 bytes against guest RAM after WaitForCompletionSPU finishes.
   - any other value: fail loudly. */
#ifdef MOTORSTORM_VEHICLE_BATCH_FIXTURE
#include "vehicle_batch_fixture_api.h"
#else
#include "ppu_recomp.h"
#endif
#include "vehicle_batch.h"
#include "vehicle_update.h"

#include <atomic>
#include <chrono>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <memory>
#include <stdexcept>
#include <string>

void game_original_vehicle_batch_process(ppu_context*);
void game_original_vehicle_batch_wait(ppu_context*);
void motorstorm_vehicle_batch_process(ppu_context*);
void motorstorm_vehicle_batch_wait(ppu_context*);

namespace {

constexpr uint32_t kSysJobsOffset = 0x24u;
constexpr uint32_t kSysCountOffset = 0x28u;
constexpr uint32_t kSysMinBytes = 0x34u;
constexpr uint32_t kJobVehicleEaOffset = 0x40u;
constexpr uint32_t kJobDtOffset = 0x44u;
constexpr uint32_t kJobSubstepsOffset = 0x48u;
constexpr uint32_t kJobMaskOffset = 0x4Cu;
constexpr uint32_t kMinStackHeadroom = 0x1000u;
constexpr uint32_t kCallerLinkSaveBytes = 0x20u;
constexpr unsigned kMaxSavedMismatches = 4u;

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

enum class Mode { off, verify };

std::atomic<uint64_t> g_batches{0};
std::atomic<uint64_t> g_jobs{0};
std::atomic<uint64_t> g_mask1{0};
std::atomic<uint64_t> g_mask7{0};
std::atomic<uint64_t> g_other{0};
std::atomic<uint64_t> g_ok{0};
std::atomic<uint64_t> g_mismatch{0};
std::atomic<uint64_t> g_bails{0};
std::atomic<uint64_t> g_fallbacks{0};
std::atomic<uint64_t> g_mask1_ns{0};
std::atomic<uint64_t> g_mask7_ns{0};
std::atomic<uint64_t> g_mask1_waves{0};
std::atomic<uint64_t> g_mask7_waves{0};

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
    if (!force) {
        if (batches != 1u && batches % 256u != 0u) return;
    } else if (batches == 0u && g_fallbacks.load(std::memory_order_relaxed) == 0u) {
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
                 "ok=%llu mismatch=%llu bails=%llu fallbacks=%llu mask1_us=%.1f mask7_us=%.1f\n",
                 static_cast<unsigned long long>(batches),
                 static_cast<unsigned long long>(g_jobs.load(std::memory_order_relaxed)),
                 static_cast<unsigned long long>(g_mask1.load(std::memory_order_relaxed)),
                 static_cast<unsigned long long>(g_mask7.load(std::memory_order_relaxed)),
                 static_cast<unsigned long long>(g_other.load(std::memory_order_relaxed)),
                 static_cast<unsigned long long>(g_ok.load(std::memory_order_relaxed)),
                 static_cast<unsigned long long>(g_mismatch.load(std::memory_order_relaxed)),
                 static_cast<unsigned long long>(g_bails.load(std::memory_order_relaxed)),
                 static_cast<unsigned long long>(g_fallbacks.load(std::memory_order_relaxed)),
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
        std::fprintf(stderr, "[vehicle-batch] invalid MS_VEHICLE_BATCH=%s (expected 0 or verify)\n", text);
        throw std::runtime_error("MS_VEHICLE_BATCH must be 0 or verify");
    }();
    return value;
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

bool ranges_overlap(uint32_t a0, uint32_t a1, uint32_t b0, uint32_t b1) noexcept {
    return a0 < b1 && b0 < a1;
}

bool template_layout_valid(const MotorstormVehicleTemplate* tmpl) noexcept {
    if (!tmpl) return false;
    if ((tmpl->r1 & 0xFu) != 0u || (tmpl->vehicle_ls & 0xFu) != 0u || (tmpl->xform_ls & 0xFu) != 0u)
        return false;
    if (tmpl->vehicle_ls + MOTORSTORM_VEHICLE_BYTES > MOTORSTORM_VEHICLE_LS_SIZE) return false;
    if (tmpl->xform_ls + MOTORSTORM_VEHICLE_XFORM_BYTES > MOTORSTORM_VEHICLE_LS_SIZE) return false;
    if (tmpl->r1 < kMinStackHeadroom ||
        tmpl->r1 + kCallerLinkSaveBytes > MOTORSTORM_VEHICLE_LS_SIZE)
        return false;
    const uint32_t img0 = MOTORSTORM_VEHICLE_IMAGE_BASE;
    const uint32_t img1 = MOTORSTORM_VEHICLE_IMAGE_END;
    const uint32_t veh0 = tmpl->vehicle_ls;
    const uint32_t veh1 = veh0 + MOTORSTORM_VEHICLE_BYTES;
    const uint32_t xf0 = tmpl->xform_ls;
    const uint32_t xf1 = xf0 + MOTORSTORM_VEHICLE_XFORM_BYTES;
    const uint32_t stk0 = tmpl->r1 - kMinStackHeadroom;
    const uint32_t stk1 = tmpl->r1 + kCallerLinkSaveBytes;
    if (ranges_overlap(veh0, veh1, img0, img1)) return false;
    if (ranges_overlap(xf0, xf1, img0, img1)) return false;
    if (ranges_overlap(veh0, veh1, xf0, xf1)) return false;
    if (ranges_overlap(stk0, stk1, img0, img1)) return false;
    if (ranges_overlap(stk0, stk1, veh0, veh1)) return false;
    if (ranges_overlap(stk0, stk1, xf0, xf1)) return false;
    return true;
}

struct JobSlot {
    uint32_t vehicle_ea = 0;
    uint32_t dt_bits = 0;
    uint32_t num_substeps = 0;
    uint32_t mask = 0;
    uint32_t bail_pc = 0;
    bool bailed = false;
    bool skipped = false;
    alignas(16) uint8_t xform[MOTORSTORM_VEHICLE_XFORM_BYTES]{};
    alignas(16) uint8_t input[MOTORSTORM_VEHICLE_BYTES]{};
    alignas(16) uint8_t output[MOTORSTORM_VEHICLE_BYTES]{};
};

struct BatchStorage {
    bool ls_initialized = false;
    const MotorstormVehicleTemplate* loaded_template = nullptr;
    bool warned_image_change = false;
    bool active = false;
    uint32_t active_sys = 0;
    uint32_t active_count = 0;
    uint32_t active_r1 = 0;
    uint32_t active_vehicle_ls = 0;
    uint32_t active_xform_ls = 0;
    uint32_t active_r5 = 0;
    alignas(64) uint8_t ls[MOTORSTORM_VEHICLE_LS_SIZE]{};
    alignas(16) u128 gpr[128]{};
    JobSlot slots[MOTORSTORM_VEHICLE_MAX_JOBS]{};
    alignas(16) uint8_t post_wait[MOTORSTORM_VEHICLE_BYTES]{};
};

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

void ensure_ls_template(BatchStorage& store, const MotorstormVehicleTemplate* tmpl) noexcept {
    if (store.ls_initialized && store.loaded_template == tmpl) return;
    std::memset(store.ls, 0, sizeof(store.ls));
    std::memcpy(store.ls + MOTORSTORM_VEHICLE_IMAGE_BASE, tmpl->image, MOTORSTORM_VEHICLE_IMAGE_SIZE);
    store.ls_initialized = true;
    store.loaded_template = tmpl;
    store.warned_image_change = false;
}

}  // namespace

extern "C" int motorstorm_vehicle_patch_spu_vtables(uint8_t* ls, uint32_t vehicle_ls,
                                                    MotorstormVehicleSavedWords* saved) {
    if (!ls || (vehicle_ls & 0xFu) != 0u ||
        vehicle_ls + MOTORSTORM_VEHICLE_BYTES > MOTORSTORM_VEHICLE_LS_SIZE)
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
    if (mode() == Mode::off) {
        game_original_vehicle_batch_process(ctx);
        return;
    }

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
        slot.bail_pc = 0u;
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
    ensure_ls_template(store, tmpl);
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

    for (uint32_t i = 0; i < count; ++i) {
        JobSlot& slot = store.slots[i];
        g_jobs.fetch_add(1, std::memory_order_relaxed);
        if (slot.mask == 1u) {
            g_mask1.fetch_add(1, std::memory_order_relaxed);
        } else if (slot.mask == 7u) {
            g_mask7.fetch_add(1, std::memory_order_relaxed);
        } else {
            g_other.fetch_add(1, std::memory_order_relaxed);
        }

        const auto t0 = std::chrono::steady_clock::now();
        std::memcpy(store.ls + tmpl->vehicle_ls, slot.input, MOTORSTORM_VEHICLE_BYTES);
        std::memcpy(store.ls + tmpl->xform_ls, slot.xform, MOTORSTORM_VEHICLE_XFORM_BYTES);

        MotorstormVehicleSavedWords saved{};
        if (!motorstorm_vehicle_patch_spu_vtables(store.ls, tmpl->vehicle_ls, &saved)) {
            slot.skipped = true;
            record_fallback("invalid vehicle topology");
            continue;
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
        }
        const auto t1 = std::chrono::steady_clock::now();
        const uint64_t elapsed_ns = static_cast<uint64_t>(
            std::chrono::duration_cast<std::chrono::nanoseconds>(t1 - t0).count());

        if (!completed) {
            slot.bailed = true;
            slot.bail_pc = state.bail_pc;
            const uint64_t b = g_bails.fetch_add(1, std::memory_order_relaxed) + 1u;
            if (b <= 8u || b % 4096u == 0u) {
                std::fprintf(stderr,
                             "[vehicle-batch] kernel bail=%llu bail_pc=0x%05X pc=0x%05X "
                             "mask=%u substeps=%d vehicle_ea=0x%08X\n",
                             static_cast<unsigned long long>(b),
                             static_cast<unsigned>(state.bail_pc),
                             static_cast<unsigned>(state.pc),
                             static_cast<unsigned>(slot.mask),
                             static_cast<int>(static_cast<int32_t>(slot.num_substeps)),
                             static_cast<unsigned>(slot.vehicle_ea));
            }
        } else {
            if (slot.mask == 1u) {
                batch_mask1_ns += elapsed_ns;
                had_mask1 = true;
            } else if (slot.mask == 7u) {
                batch_mask7_ns += elapsed_ns;
                had_mask7 = true;
            }
        }

        if (std::memcmp(store.ls + MOTORSTORM_VEHICLE_IMAGE_BASE, tmpl->image,
                        MOTORSTORM_VEHICLE_IMAGE_SIZE) != 0) {
            if (!store.warned_image_change) {
                store.warned_image_change = true;
                std::fprintf(stderr, "[vehicle-batch] image-219 static LS region modified by kernel\n");
            }
            std::memcpy(store.ls + MOTORSTORM_VEHICLE_IMAGE_BASE, tmpl->image,
                        MOTORSTORM_VEHICLE_IMAGE_SIZE);
        }
    }

    if (had_mask1) {
        g_mask1_ns.fetch_add(batch_mask1_ns, std::memory_order_relaxed);
        g_mask1_waves.fetch_add(1, std::memory_order_relaxed);
    }
    if (had_mask7) {
        g_mask7_ns.fetch_add(batch_mask7_ns, std::memory_order_relaxed);
        g_mask7_waves.fetch_add(1, std::memory_order_relaxed);
    }
}

void motorstorm_vehicle_batch_wait(ppu_context* ctx) {
    if (mode() == Mode::off) {
        game_original_vehicle_batch_wait(ctx);
        return;
    }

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
            g_ok.fetch_add(1, std::memory_order_relaxed);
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
        const uint64_t count = g_mismatch.fetch_add(1, std::memory_order_relaxed) + 1u;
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

    g_batches.fetch_add(1, std::memory_order_relaxed);
    print_summary(false);
}
