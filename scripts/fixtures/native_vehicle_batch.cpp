// Authored unit, shadow-verification and direct-execution fixture for
// src/motorstorm/vehicle_batch_adapter.cpp. Tests mode handling,
// admission/fallbacks, vtable patching/restore, alias-window reads and writes,
// mask=1 and mask=7 exact match, bail handling, mismatch detection, and the
// direct contract: no guest change before the matching wait, one complete
// commit with the count reset last, and one call of each original function on
// each fallback. With PPU_FM4=0 the direct mode is the original pair only.
#include "vehicle_batch_fixture_api.h"
#include "vehicle_batch.h"
#include "vehicle_update.h"

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <mutex>
#include <stdexcept>
#include <string>
#include <thread>
#include <vector>

void motorstorm_vehicle_batch_process(ppu_context*);
void motorstorm_vehicle_batch_wait(ppu_context*);

namespace {

#define CHECK(cond)                                                                      \
    do {                                                                                 \
        if (!(cond)) {                                                                   \
            std::fprintf(stderr, "FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond);         \
            std::exit(1);                                                                \
        }                                                                                \
    } while (0)

[[noreturn]] void fixture_fail(const char* where, const char* detail) {
    std::fprintf(stderr, "FAIL %s: %s\n", where, detail);
    std::exit(1);
}

constexpr uint32_t kMemSize = 0x200000u;  // 2 MiB backing store
constexpr uint32_t kAliasBase = 0x45000000u;
constexpr uint32_t kAliasEnd = 0x50000000u;
constexpr uint32_t kAliasMapBase = 0x00100000u;  // maps alias 0x45000000 -> backing 0x100000
constexpr uint32_t kSysBytes = 0x40u;             // bytes of the system struct that the adapter needs
constexpr uint32_t kSysJobsOffset = 0x24u;
constexpr uint32_t kSysCountOffset = 0x28u;
constexpr uint32_t kBailMarkerOffset = 0x1D00u;   // a word that the model does not change
constexpr uint32_t kBailMarker = 0x0BA11B0Bu;
constexpr uint32_t kDtBits = 0x3C888889u;         // dt word of each staged descriptor
constexpr uint32_t kSeed = 0x13572468u;

constexpr uint32_t kSysA = 0x20000u;
constexpr uint32_t kJobsA = 0x21000u;
constexpr uint32_t kSysB = 0x24000u;
constexpr uint32_t kJobsB = 0x25000u;
constexpr uint32_t kHighSys = 0x170000u;   // a system struct that has an alias
constexpr uint32_t kHighJobs = 0x180000u;
constexpr uint32_t kVehicleStride = 0x2000u;   // one 0x1E20-byte vehicle and a gap
constexpr uint32_t kPlainVehicle0 = 0x30000u;   // plain_vehicle(i) = kPlainVehicle0 + i * kVehicleStride
constexpr uint32_t kAliasPrimary0 = 0x120000u;  // alias_vehicle(i) is the alias of this address + i * kVehicleStride

// PPU_FM4=0 has no page answers. The direct mode then runs the original pair only.
constexpr bool kDirectCapable = PPU_FM4 != 0;

constexpr uint32_t kPlainPages = kMemSize >> PPU_FM_PAGE_SHIFT;
constexpr uint32_t kAliasFirstPage = kAliasBase >> PPU_FM_PAGE_SHIFT;
constexpr uint32_t kAliasPages = (kAliasEnd - kAliasBase) >> PPU_FM_PAGE_SHIFT;

// Guest memory. g_cur is the image that the accessors serve: the live image
// during the adapter calls, the reference image while the fixture computes a
// reference with the original functions.
std::vector<uint8_t> g_mem(kMemSize, 0u);  // live guest memory
std::vector<uint8_t> g_ref(kMemSize, 0u);  // reference image
uint8_t* g_cur = nullptr;

// Page bytes: one per plain page of the backing store and one per page of the alias window.
std::vector<unsigned char> g_plain_kind(kPlainPages, 0u);
std::vector<unsigned char> g_alias_kind(kAliasPages, VB_FIXTURE_K_ALIAS);

MotorstormVehicleTemplate g_tmpl{};
bool g_tmpl_ready = false;

std::atomic<bool> g_kernel_should_bail{false};    // the kernel stops at each job
std::atomic<uint32_t> g_kernel_completions{0};    // kernel calls that completed a vehicle
std::atomic<uint32_t> g_completions_at_start{0};  // g_kernel_completions when the batch under test began
bool g_spu_corrupt_byte = false;
// True: the vtable words of a new vehicle are not those of the constructors. In a race they are.
bool g_foreign_vtables = false;

int g_orig_process_calls = 0;
int g_orig_wait_calls = 0;
uint64_t g_link_calls = 0;      // func_0089F3E4 calls of the adapter
int g_orig_process_phase = 0;  // adapter call that holds the latest original process: 1 process, 2 wait
int g_orig_wait_phase = 0;
int g_phase = 0;               // 0 outside the adapter, 1 inside its process call, 2 inside its wait call
bool g_count_originals = true; // false while the reference image runs the original functions
uint32_t g_last_process_sys = 0u;
uint32_t g_last_wait_sys = 0u;

struct GuestWrite {
    uint32_t ea;
    uint32_t width;
    std::uint64_t value;
};
// The write log of the adapter. A mutex guards it: a worker thread of the adapter can write.
std::mutex g_write_mutex;
std::vector<GuestWrite> g_writes;
bool g_log_writes = false;
uint32_t g_commit_watch_ea = 0u;  // the count word of an admitted batch while its wait runs
const char* g_commit_watch_error = nullptr;

uint64_t g_expected_direct_batches = 0u;
uint64_t g_expected_direct_jobs = 0u;

uint32_t load_be32(const uint8_t* p) {
    return (static_cast<uint32_t>(p[0]) << 24) |
           (static_cast<uint32_t>(p[1]) << 16) |
           (static_cast<uint32_t>(p[2]) << 8) |
           static_cast<uint32_t>(p[3]);
}

void store_be32(uint8_t* p, uint32_t v) {
    p[0] = static_cast<uint8_t>(v >> 24);
    p[1] = static_cast<uint8_t>(v >> 16);
    p[2] = static_cast<uint8_t>(v >> 8);
    p[3] = static_cast<uint8_t>(v);
}

void store_be64(uint8_t* p, std::uint64_t v) {
    store_be32(p, static_cast<uint32_t>(v >> 32));
    store_be32(p + 4, static_cast<uint32_t>(v));
}

uint32_t map_ea(uint32_t ea) {
    if (ea >= kAliasBase && ea < kAliasEnd) {
        return kAliasMapBase + (ea - kAliasBase);
    }
    return ea;
}

// The bytes of a guest range in the served image, or null when the range leaves the backing store.
uint8_t* served_bytes(uint32_t ea, uint32_t len) {
    const std::uint64_t off = map_ea(ea);
    return off + len <= kMemSize ? g_cur + off : nullptr;
}

uint32_t read_guest_be32(uint32_t ea) {
    const uint8_t* p = served_bytes(ea, 4u);
    if (p == nullptr) fixture_fail("read_guest_be32", "the word leaves the backing store");
    return load_be32(p);
}

void write_guest_be32(uint32_t ea, uint32_t v) {
    uint8_t* p = served_bytes(ea, 4u);
    if (p == nullptr) fixture_fail("write_guest_be32", "the word leaves the backing store");
    store_be32(p, v);
}

// One write of the adapter: its log entry, and at the count word of an admitted batch the proof of the order.
void record_write(uint32_t ea, std::uint64_t value, uint32_t width) {
    std::lock_guard<std::mutex> lock(g_write_mutex);
    if (g_log_writes) g_writes.push_back(GuestWrite{ea, width, value});
    if (g_commit_watch_ea == 0u || ea != g_commit_watch_ea) return;
    if (value != 0u) {
        g_commit_watch_error = "the adapter does not store 0 in the count word";
        return;
    }
    // Each byte of the guest memory outside the count word already holds its reference value.
    const size_t count = map_ea(ea);
    for (size_t i = 0; i < kMemSize; ++i) {
        if (i >= count && i < count + 4u) continue;
        if (g_cur[i] != g_ref[i]) {
            g_commit_watch_error = "the count reset came before the outputs were in guest memory";
            return;
        }
    }
}

// Starts the write log of the adapter for one batch or one sequence of calls.
void begin_batch() {
    std::lock_guard<std::mutex> lock(g_write_mutex);
    g_writes.clear();
    g_log_writes = true;
    g_commit_watch_ea = 0u;
    g_commit_watch_error = nullptr;
}

void end_batch() {
    std::lock_guard<std::mutex> lock(g_write_mutex);
    g_log_writes = false;
    g_commit_watch_ea = 0u;
}

size_t write_count() {
    std::lock_guard<std::mutex> lock(g_write_mutex);
    return g_writes.size();
}

GuestWrite last_write() {
    std::lock_guard<std::mutex> lock(g_write_mutex);
    CHECK(!g_writes.empty());
    return g_writes.back();
}

// From here to the end of the batch, a write of the count word proves that every other guest byte
// holds its reference value.
void arm_commit_watch(uint32_t sys_ea) {
    std::lock_guard<std::mutex> lock(g_write_mutex);
    g_commit_watch_ea = sys_ea + kSysCountOffset;
    g_commit_watch_error = nullptr;
}

const char* commit_watch_error() {
    std::lock_guard<std::mutex> lock(g_write_mutex);
    return g_commit_watch_error;
}

void reset_page_kinds() {
    std::fill(g_plain_kind.begin(), g_plain_kind.end(), 0u);
    std::fill(g_alias_kind.begin(), g_alias_kind.end(), static_cast<unsigned char>(VB_FIXTURE_K_ALIAS));
}

// Sets the page byte of the page that holds ea.
void set_page_kind(uint32_t ea, unsigned char kind) {
    const uint32_t page = ea >> PPU_FM_PAGE_SHIFT;
    if (page >= kAliasFirstPage && page < kAliasFirstPage + kAliasPages) {
        g_alias_kind[page - kAliasFirstPage] = kind;
    } else if (page < kPlainPages) {
        g_plain_kind[page] = kind;
    } else {
        fixture_fail("set_page_kind", "the address has no page byte");
    }
}

void init_template() {
    std::memset(&g_tmpl, 0, sizeof(g_tmpl));
    g_tmpl.r1 = 0x3F000u;
    g_tmpl.vehicle_ls = 0x24000u;
    g_tmpl.xform_ls = 0x28000u;
    g_tmpl.r5 = 1u;
    for (size_t i = 0; i < MOTORSTORM_VEHICLE_IMAGE_SIZE; ++i) {
        g_tmpl.image[i] = static_cast<uint8_t>((i * 31u + 7u) & 0xFFu);
    }
}

uint32_t plain_vehicle(uint32_t slot) {
    return kPlainVehicle0 + slot * kVehicleStride;
}

// The alias EA of an address at or above kAliasMapBase.
uint32_t alias_of(uint32_t primary) {
    return primary - kAliasMapBase + kAliasBase;
}

uint32_t alias_vehicle(uint32_t slot) {
    return alias_of(kAliasPrimary0 + slot * kVehicleStride);
}

// The vtable words that func_0089F3E4 writes into each vehicle, whatever the vehicle held before.
void write_game_vtables(uint8_t* v) {
    for (const uint32_t wheel : {0x0000u, 0x0220u, 0x0440u, 0x0660u}) store_be32(v + wheel, 0x00C0AB50u);
    store_be32(v + 0x0F10u, 0x00C09D87u);
    for (const uint32_t component : {0x0F78u, 0x0FF0u, 0x1068u, 0x10E0u}) store_be32(v + component, 0x00C0F0ACu);
}

void populate_vehicle(uint8_t* v, uint32_t seed) {
    std::memset(v, 0, MOTORSTORM_VEHICLE_BYTES);
    for (uint32_t i = 0; i < MOTORSTORM_VEHICLE_BYTES; i += 4u) {
        store_be32(v + i, seed ^ (i * 0x01010101u));
    }
    // Valid topology: 2 components, engine links to component 1, component 0 links to wheel 2.
    store_be32(v + 0x11F4u, 2u);  // comp_count
    store_be32(v + 0x0F54u, 1u);  // eng_kind = component
    store_be32(v + 0x0F5Cu, 1u);  // eng_idx = 1
    // Component 0 at 0x0F78: 1 link to wheel 2
    store_be32(v + 0x0F78u + 0x10u, 1u);
    store_be32(v + 0x0F78u + 0x14u + 4u, 2u);
    store_be32(v + 0x0F78u + 0x14u + 8u, 2u);
    // Component 1 at 0x0FF0: 0 links
    store_be32(v + 0x0FF0u + 0x10u, 0u);
    store_be32(v + kBailMarkerOffset, 0u);
    if (!g_foreign_vtables) write_game_vtables(v);
}

// The pointers that the original wait writes into each vehicle after its job
// (func_0089F3E4), from the address of the vehicle. Written apart from the adapter.
void write_game_pointers(uint8_t* v, uint32_t ea) {
    const auto target = [ea](uint32_t kind, uint32_t index, uint32_t old) {
        return kind == 1u ? ea + 0x0F78u + index * 120u : kind == 2u ? ea + index * 544u : old;
    };
    store_be32(v + 0x0EF0u, ea + 0x0F10u);
    store_be32(v + 0x0F58u, target(load_be32(v + 0x0F54u), load_be32(v + 0x0F5Cu), load_be32(v + 0x0F58u)));
    for (uint32_t c = 0; c < load_be32(v + 0x11F4u) && c < 4u; ++c) {
        uint8_t* const links = v + 0x0F78u + c * 120u + 0x14u;
        for (uint32_t k = 0; k < load_be32(links - 4u) && k < 4u; ++k) {
            uint8_t* const link = links + k * 24u;
            store_be32(link, target(load_be32(link + 4u), load_be32(link + 8u), load_be32(link)));
        }
    }
}

// Writes one vehicle into the served image.
void plant_vehicle(uint32_t ea, uint32_t seed) {
    uint8_t* v = served_bytes(ea, MOTORSTORM_VEHICLE_BYTES);
    if (v == nullptr) fixture_fail("plant_vehicle", "the vehicle leaves the backing store");
    populate_vehicle(v, seed);
}

// Deterministic authored vehicle update model used by both host kernel and simulated SPU.
void apply_model_update(uint8_t* v, const uint8_t* xform, uint32_t dt_bits,
                        uint32_t num_substeps, uint32_t mask, uint32_t vehicle_ls) {
    // Verify SPU vtables and internal pointers are patched as expected.
    if (load_be32(v + 0x0F10u) != MOTORSTORM_VEHICLE_SPU_VT_ENGINE ||
        load_be32(v + 0x0000u) != MOTORSTORM_VEHICLE_SPU_VT_WHEEL ||
        load_be32(v + 0x0F78u) != MOTORSTORM_VEHICLE_SPU_VT_COMPONENT ||
        load_be32(v + 0x0EF0u) != vehicle_ls + 0x0F10u) {
        std::fprintf(stderr, "model: SPU vtables not patched\n");
        std::abort();
    }
    const uint32_t xf0 = load_be32(xform);
    const uint32_t mix = dt_bits ^ (num_substeps * 0x9E3779B9u) ^ (mask * 0x85EBCA6Bu) ^ xf0;
    // Write deterministic output into non-vtable words across the full 0x1E20 buffer,
    // including the very last word (0x1E1C) so truncated copies are caught.
    store_be32(v + 0x0010u, load_be32(v + 0x0010u) ^ mix);
    store_be32(v + 0x0800u, load_be32(v + 0x0800u) + mix + mask);
    store_be32(v + 0x1E1Cu, load_be32(v + 0x1E1Cu) ^ (mix + num_substeps));
}

void write_job(uint32_t job_ea, uint32_t vehicle_ea, uint32_t dt_bits,
               uint32_t num_substeps, uint32_t mask, uint32_t xf_seed) {
    uint8_t* job = served_bytes(job_ea, MOTORSTORM_VEHICLE_JOB_BYTES);
    if (job == nullptr) fixture_fail("write_job", "the descriptor leaves the backing store");
    for (uint32_t i = 0; i < MOTORSTORM_VEHICLE_XFORM_BYTES; i += 4u) {
        store_be32(job + i, xf_seed + i);
    }
    store_be32(job + 0x40u, vehicle_ea);
    store_be32(job + 0x44u, dt_bits);
    store_be32(job + 0x48u, num_substeps);
    store_be32(job + 0x4Cu, mask);
}

struct JobSpec {
    uint32_t vehicle_ea;
    uint32_t num_substeps;
    uint32_t mask;
};

// Stages one batch into the live guest memory: its descriptors, the job array
// pointer and the count of its system struct, and a marker word in its tail.
void stage_batch(uint32_t sys_ea, uint32_t jobs_ea, const JobSpec* jobs, uint32_t count) {
    for (uint32_t i = 0; i < count; ++i) {
        write_job(jobs_ea + i * MOTORSTORM_VEHICLE_JOB_BYTES, jobs[i].vehicle_ea, kDtBits,
                  jobs[i].num_substeps, jobs[i].mask, 0x200u + i * 0x10u);
    }
    write_guest_be32(sys_ea + kSysJobsOffset, jobs_ea);
    write_guest_be32(sys_ea + kSysCountOffset, count);
    write_guest_be32(sys_ea + 0x38u, 0x5A5A5A5Au);
}

// The stop of the delayed-bail case comes after another vehicle of the batch
// completed. The bounded wait keeps a wrong adapter from a deadlock.
void wait_for_a_completed_vehicle() {
    const std::chrono::steady_clock::time_point deadline =
        std::chrono::steady_clock::now() + std::chrono::seconds(5);
    while (g_kernel_completions.load(std::memory_order_relaxed) <= g_completions_at_start.load() &&
           std::chrono::steady_clock::now() < deadline) {
        std::this_thread::sleep_for(std::chrono::milliseconds(1));
    }
}

}  // namespace

extern "C" uint8_t* vm_base = nullptr;

unsigned char ppu_fm_page(std::uint32_t page) {
    if (page >= kAliasFirstPage && page < kAliasFirstPage + kAliasPages) {
        return g_alias_kind[page - kAliasFirstPage];
    }
    return page < kPlainPages ? g_plain_kind[page] : 0u;
}

bool ppu_fm_oob(std::uint32_t ea, std::uint32_t len) {
    return static_cast<std::uint64_t>(ea) + len > kMemSize;
}

// As ppu_fm_alias_ea of PPU_FM4: the access runs on the primary address when that page has no route bit of the kind.
bool ppu_fm_alias_ea(unsigned int mask, std::uint32_t* ea) {
    if (*ea < kAliasBase || *ea >= kAliasEnd) return false;
    const std::uint32_t primary = *ea - (kAliasBase - kAliasMapBase);
    if (PPU_FM_LEAN(ppu_fm_page(primary >> PPU_FM_PAGE_SHIFT), mask)) return false;
    *ea = primary;
    return true;
}

std::uint8_t vm_read8(std::uint32_t ea) {
    const std::uint64_t off = map_ea(ea);
    return off < kMemSize ? g_cur[off] : 0u;
}

std::uint32_t vm_read32(std::uint32_t ea) {
    const uint8_t* p = served_bytes(ea, 4u);
    return p != nullptr ? load_be32(p) : 0u;
}

std::uint64_t vm_read64(std::uint32_t ea) {
    const std::uint64_t hi = vm_read32(ea);
    const std::uint64_t lo = vm_read32(ea + 4u);
    return (hi << 32) | lo;
}

void vm_write8(std::uint32_t ea, std::uint8_t val) {
    record_write(ea, val, 1u);
    const std::uint64_t off = map_ea(ea);
    if (off < kMemSize) g_cur[off] = val;
}

void vm_write32(std::uint32_t ea, std::uint32_t val) {
    record_write(ea, val, 4u);
    uint8_t* p = served_bytes(ea, 4u);
    if (p != nullptr) store_be32(p, val);
}

void vm_write64(std::uint32_t ea, std::uint64_t val) {
    record_write(ea, val, 8u);
    uint8_t* p = served_bytes(ea, 8u);
    if (p != nullptr) store_be64(p, val);
}

extern "C" const MotorstormVehicleTemplate* motorstorm_vehicle_update_template(void) {
    return g_tmpl_ready ? &g_tmpl : nullptr;
}

extern "C" int motorstorm_vehicle_update(MotorstormVehicleState* state) {
    CHECK(state != nullptr && state->gpr != nullptr && state->ls != nullptr);
    CHECK(state->ctx == nullptr);
    CHECK(state->gpr[0]._u32[0] == MOTORSTORM_VEHICLE_RETURN);
    CHECK(state->gpr[1]._u32[0] == g_tmpl.r1);
    CHECK(state->gpr[3]._u32[0] == g_tmpl.vehicle_ls);
    CHECK(state->gpr[5]._u32[0] == g_tmpl.r5);
    CHECK(state->gpr[7]._u32[0] == g_tmpl.xform_ls);

    const uint32_t vehicle_ls = state->gpr[3]._u32[0];
    uint8_t* const vehicle = state->ls + vehicle_ls;
    // Two kinds of stop: the switch of the verify tests, and a vehicle that carries the bail marker.
    if (g_kernel_should_bail.load() || load_be32(vehicle + kBailMarkerOffset) == kBailMarker) {
        if (!g_kernel_should_bail.load()) wait_for_a_completed_vehicle();
        state->bail_pc = 0x12340u;
        state->pc = 0x12340u;
        return 0;
    }

    const uint32_t xform_ls = state->gpr[7]._u32[0];
    const uint32_t dt_bits = state->gpr[4]._u32[0];
    const uint32_t num_substeps = state->gpr[6]._u32[0];
    const uint32_t mask = state->gpr[8]._u32[0];

    apply_model_update(vehicle, state->ls + xform_ls, dt_bits, num_substeps, mask, vehicle_ls);
    g_kernel_completions.fetch_add(1, std::memory_order_relaxed);
    return 1;
}

void game_original_vehicle_batch_process(ppu_context* ctx) {
    if (g_count_originals) {
        ++g_orig_process_calls;
        g_orig_process_phase = g_phase;
        g_last_process_sys = static_cast<uint32_t>(ctx->gpr[3]);
    }
}

// The function of the game that ends the wait for one vehicle. It uses the volatile registers.
void func_0089F3E4(ppu_context* ctx) {
    const uint32_t ea = static_cast<uint32_t>(ctx->gpr[3]);
    uint8_t* const v = served_bytes(ea, MOTORSTORM_VEHICLE_BYTES);
    if (v == nullptr) fixture_fail("func_0089F3E4", "no vehicle");
    ++g_link_calls;
    write_game_vtables(v);
    write_game_pointers(v, ea);
    ctx->gpr[0] = 0x0089F3E4u;
    for (uint32_t i = 3; i <= 12u; ++i) ctx->gpr[i] = 0xDEAD0000u + i;
}

void game_original_vehicle_batch_wait(ppu_context* ctx) {
    if (g_count_originals) {
        ++g_orig_wait_calls;
        g_orig_wait_phase = g_phase;
        g_last_wait_sys = static_cast<uint32_t>(ctx->gpr[3]);
    }
    const uint32_t sys = static_cast<uint32_t>(ctx->gpr[3]);
    if (sys < 0x10000u || sys + kSysBytes > kMemSize) return;

    const uint32_t count = vm_read32(sys + kSysCountOffset);
    const uint32_t jobs_ea = vm_read32(sys + kSysJobsOffset);
    if (count != 0u && count <= MOTORSTORM_VEHICLE_MAX_JOBS) {
        // Simulate SPURS completing each job and Vehicle::patchVTable restoring PPU vtables.
        std::vector<uint8_t> sim_ls(MOTORSTORM_VEHICLE_LS_SIZE, 0u);
        for (uint32_t i = 0; i < count; ++i) {
            const uint8_t* const job =
                served_bytes(jobs_ea + i * MOTORSTORM_VEHICLE_JOB_BYTES, MOTORSTORM_VEHICLE_JOB_BYTES);
            if (job == nullptr) continue;
            const uint32_t veh_ea = load_be32(job + 0x40u);
            // The DMA of an address outside the guest buffers changes nothing.
            uint8_t* const v = veh_ea >= 0x10000u ? served_bytes(veh_ea, MOTORSTORM_VEHICLE_BYTES) : nullptr;
            if (v == nullptr) continue;

            std::memcpy(sim_ls.data() + g_tmpl.vehicle_ls, v, MOTORSTORM_VEHICLE_BYTES);
            MotorstormVehicleSavedWords saved{};
            if (motorstorm_vehicle_patch_spu_vtables(sim_ls.data(), g_tmpl.vehicle_ls, &saved) == 1) {
                apply_model_update(sim_ls.data() + g_tmpl.vehicle_ls, job, load_be32(job + 0x44u),
                                   load_be32(job + 0x48u), load_be32(job + 0x4Cu), g_tmpl.vehicle_ls);
                std::memcpy(v, sim_ls.data() + g_tmpl.vehicle_ls, MOTORSTORM_VEHICLE_BYTES);
                motorstorm_vehicle_restore_ppu_words(v, &saved);
                write_game_vtables(v);
                write_game_pointers(v, veh_ea);
            }
            if (g_spu_corrupt_byte && i == 0u) {
                v[0x0100u] ^= 0x5Au;
            }
        }
    }
    // WaitForCompletionSPU ends with a job count of 0.
    store_be32(served_bytes(sys + kSysCountOffset, 4u), 0u);
}

namespace {

// ---- The direct contract -------------------------------------------------------

// Serves the reference image to the accessors and to the original functions.
void enter_reference_image() {
    g_cur = g_ref.data();
    vm_base = g_cur;
    g_count_originals = false;
}

void leave_reference_image() {
    g_cur = g_mem.data();
    vm_base = g_cur;
    g_count_originals = true;
}

// Runs one original function on the reference image.
void reference_call(bool wait, uint32_t sys_ea) {
    ppu_context ctx{};
    ctx.gpr[3] = sys_ea;
    enter_reference_image();
    if (wait) {
        game_original_vehicle_batch_wait(&ctx);
    } else {
        game_original_vehicle_batch_process(&ctx);
    }
    leave_reference_image();
}

// Reference of one fallback: the original pair runs once on the reference image.
void reference_original_pair(uint32_t sys_ea) {
    reference_call(false, sys_ea);
    reference_call(true, sys_ea);
}

// Reference of an admitted batch on the reference image. It is written apart
// from the adapter and apart from the kernel stub: the model changes three
// words of each vehicle, and the vtable words and the pointers get the values that
// the original wait writes. Each other byte of the vehicle keeps its input value.
// The count word becomes 0.
void reference_direct(uint32_t sys_ea) {
    enter_reference_image();
    const uint8_t* const sys = served_bytes(sys_ea, kSysBytes);
    uint8_t* const count_word = served_bytes(sys_ea + kSysCountOffset, 4u);
    if (sys == nullptr || count_word == nullptr) fixture_fail("reference_direct", "no system struct");
    const uint32_t count = load_be32(count_word);
    const uint32_t jobs_ea = load_be32(sys + kSysJobsOffset);
    for (uint32_t i = 0; i < count; ++i) {
        const uint8_t* const job =
            served_bytes(jobs_ea + i * MOTORSTORM_VEHICLE_JOB_BYTES, MOTORSTORM_VEHICLE_JOB_BYTES);
        if (job == nullptr) fixture_fail("reference_direct", "no descriptor");
        const uint32_t vehicle_ea = load_be32(job + 0x40u);
        const uint32_t dt_bits = load_be32(job + 0x44u);
        const uint32_t num_substeps = load_be32(job + 0x48u);
        const uint32_t mask = load_be32(job + 0x4Cu);
        const uint32_t mix = dt_bits ^ (num_substeps * 0x9E3779B9u) ^ (mask * 0x85EBCA6Bu) ^ load_be32(job);
        uint8_t* const v = served_bytes(vehicle_ea, MOTORSTORM_VEHICLE_BYTES);
        if (v == nullptr) fixture_fail("reference_direct", "no vehicle");
        store_be32(v + 0x0010u, load_be32(v + 0x0010u) ^ mix);
        store_be32(v + 0x0800u, load_be32(v + 0x0800u) + mix + mask);
        store_be32(v + MOTORSTORM_VEHICLE_BYTES - 4u,
                   load_be32(v + MOTORSTORM_VEHICLE_BYTES - 4u) ^ (mix + num_substeps));
        write_game_vtables(v);
        write_game_pointers(v, vehicle_ea);
    }
    store_be32(count_word, 0u);
    leave_reference_image();
}

// The live guest memory must equal the reference image in each byte.
void expect_memory(const char* name, const char* when) {
    const uint8_t* const live = g_mem.data();
    const uint8_t* const ref = g_ref.data();
    if (std::memcmp(live, ref, kMemSize) == 0) return;
    size_t first = 0u;
    while (first < kMemSize && live[first] == ref[first]) ++first;
    size_t diffs = 0u;
    for (size_t i = first; i < kMemSize; ++i) diffs += live[i] != ref[i] ? 1u : 0u;
    std::fprintf(stderr,
                 "FAIL %s: the guest memory differs from its reference %s: %zu bytes from 0x%06zX, "
                 "guest=0x%02X reference=0x%02X\n",
                 name, when, diffs, first, live[first], ref[first]);
    std::exit(1);
}

struct Counters {
    int process;
    int wait;
    uint64_t direct_batches;
    uint64_t direct_jobs;
};

Counters counters() {
    MotorstormVehicleBatchStats st{};
    motorstorm_vehicle_batch_stats(&st);
    return Counters{g_orig_process_calls, g_orig_wait_calls, st.direct_batches, st.direct_jobs};
}

// The adapter called the original process once, inside its own process call.
void expect_original_process(const Counters& before, uint32_t sys_ea) {
    CHECK(g_orig_process_calls == before.process + 1);
    CHECK(g_orig_process_phase == 1);
    CHECK(g_last_process_sys == sys_ea);
}

// A complete fallback. Each original function ran exactly once for this
// system: the original process inside `process_phase` and the original wait
// inside the wait call. The adapter published no direct batch.
void expect_original_pair(const Counters& before, uint32_t sys_ea, int process_phase) {
    CHECK(g_orig_process_calls == before.process + 1);
    CHECK(g_orig_process_phase == process_phase);
    CHECK(g_last_process_sys == sys_ea);
    CHECK(g_orig_wait_calls == before.wait + 1);
    CHECK(g_orig_wait_phase == 2);
    CHECK(g_last_wait_sys == sys_ea);
    const Counters now = counters();
    CHECK(now.direct_batches == before.direct_batches);
    CHECK(now.direct_jobs == before.direct_jobs);
}

// An admitted batch. No original function ran. The batch was published. The
// last guest write of the adapter is the count reset: a 32-bit store of 0 that
// came after each output (commit_watch_error proves the order).
void expect_direct_commit(const Counters& before, uint32_t sys_ea, uint32_t count) {
    CHECK(g_orig_process_calls == before.process);
    CHECK(g_orig_wait_calls == before.wait);
    const char* const error = commit_watch_error();
    if (error != nullptr) fixture_fail("direct commit", error);
    const GuestWrite last = last_write();
    CHECK(last.ea == sys_ea + kSysCountOffset);
    CHECK(last.width == 4u);
    CHECK(last.value == 0u);
    const Counters now = counters();
    CHECK(now.direct_batches == before.direct_batches + 1u);
    CHECK(now.direct_jobs == before.direct_jobs + count);
}

// One adapter call on the live image. The adapter must leave the PPU context as it was.
void live_call(bool wait, uint32_t sys_ea) {
    ppu_context ctx{};
    ctx.gpr[3] = sys_ea;
    const ppu_context before = ctx;
    g_phase = wait ? 2 : 1;
    if (wait) {
        motorstorm_vehicle_batch_wait(&ctx);
    } else {
        motorstorm_vehicle_batch_process(&ctx);
    }
    g_phase = 0;
    if (std::memcmp(&ctx, &before, sizeof(ctx)) != 0) {
        fixture_fail(wait ? "the wait call" : "the process call", "the adapter changed the PPU context");
    }
}

// Empties the live guest memory and the page bytes for the next case.
void reset_guest() {
    std::memset(g_mem.data(), 0, kMemSize);
    reset_page_kinds();
    g_tmpl_ready = true;
    g_kernel_should_bail.store(false);
    g_spu_corrupt_byte = false;
}

// Plants the vehicles of slots 0..3, plain and behind the alias.
void plant_standard_vehicles() {
    for (uint32_t slot = 0; slot < 4u; ++slot) {
        plant_vehicle(plain_vehicle(slot), kSeed + 2u * slot);
        plant_vehicle(alias_vehicle(slot), kSeed + 2u * slot + 1u);
    }
}

enum class Outcome { direct, fallback, fallback_at_wait };

// The outcome of an eligible batch: direct with PPU_FM4, else the original pair.
Outcome admitted() {
    return kDirectCapable ? Outcome::direct : Outcome::fallback;
}

// The outcome of a batch whose guest data changes between the two calls.
Outcome stale() {
    return kDirectCapable ? Outcome::fallback_at_wait : Outcome::fallback;
}

// Runs one process call and one wait call of the adapter for one system, and
// checks both against the reference. `change` runs between the two calls.
void run_pair(const char* name, uint32_t sys_ea, Outcome outcome, void (*change)() = nullptr) {
    uint32_t count = 0u;
    if (sys_ea >= 0x10000u && sys_ea + kSysBytes <= kMemSize) {
        count = read_guest_be32(sys_ea + kSysCountOffset);
    }

    const Counters before = counters();
    std::memcpy(g_ref.data(), g_mem.data(), kMemSize);
    begin_batch();

    live_call(false, sys_ea);
    // No guest write before the wait, in each outcome. The adapter also writes nothing when it
    // refuses the batch.
    expect_memory(name, "after the process call");
    CHECK(write_count() == 0u);
    CHECK(g_orig_wait_calls == before.wait);
    if (outcome == Outcome::fallback) {
        expect_original_process(before, sys_ea);
    } else {
        CHECK(g_orig_process_calls == before.process);
    }

    if (change != nullptr) change();

    if (outcome == Outcome::direct) {
        reference_direct(sys_ea);
        arm_commit_watch(sys_ea);
    } else {
        std::memcpy(g_ref.data(), g_mem.data(), kMemSize);  // the current data
        reference_original_pair(sys_ea);
    }

    live_call(true, sys_ea);
    end_batch();
    expect_memory(name, "after the wait call");
    if (outcome == Outcome::direct) {
        expect_direct_commit(before, sys_ea, count);
        g_expected_direct_batches += 1u;
        g_expected_direct_jobs += count;
    } else {
        expect_original_pair(before, sys_ea, outcome == Outcome::fallback ? 1 : 2);
    }
}

// The changes between the two calls of the stale cases: the guest writes into the batch that the
// adapter holds.
void change_descriptor() {
    write_guest_be32(kJobsA + 0x4Cu, 7u);  // the mask of job 0: 1 -> 7
}

void change_count() {
    write_guest_be32(kSysA + kSysCountOffset, 1u);  // 2 jobs -> 1 job
}

void change_input() {
    uint8_t* const v = served_bytes(plain_vehicle(0), MOTORSTORM_VEHICLE_BYTES);
    if (v == nullptr) fixture_fail("change_input", "no vehicle");
    const uint32_t last = MOTORSTORM_VEHICLE_BYTES - 4u;
    store_be32(v + last, load_be32(v + last) ^ 0x00100000u);
}

// A wait for another system: the original wait serves it. The pending batch of
// its owner stays pending and commits at the wait of the owner.
void case_wrong_sys_wait() {
    reset_guest();
    plant_standard_vehicles();
    const JobSpec jobs[2] = {{plain_vehicle(0), 1u, 1u}, {alias_vehicle(0), 1u, 1u}};
    stage_batch(kSysA, kJobsA, jobs, 2u);
    stage_batch(kSysB, kJobsB, nullptr, 0u);

    const Counters before = counters();
    std::memcpy(g_ref.data(), g_mem.data(), kMemSize);
    begin_batch();
    live_call(false, kSysA);
    expect_memory("wait for another system", "after the process call");

    live_call(true, kSysB);
    // The other system has no batch. Its wait changes nothing, also in the pending batch of the
    // first system.
    expect_memory("wait for another system", "after the wait of the other system");
    CHECK(write_count() == 0u);
    CHECK(g_orig_wait_calls == before.wait + 1);
    CHECK(g_orig_wait_phase == 2);
    CHECK(g_last_wait_sys == kSysB);
    if (kDirectCapable) {
        CHECK(g_orig_process_calls == before.process);
    } else {
        CHECK(g_orig_process_calls == before.process + 1);
    }

    const Counters middle = counters();
    if (kDirectCapable) {
        reference_direct(kSysA);
        arm_commit_watch(kSysA);
    } else {
        reference_original_pair(kSysA);
    }
    live_call(true, kSysA);
    end_batch();
    expect_memory("wait for another system", "after the wait of the owner");
    if (kDirectCapable) {
        expect_direct_commit(middle, kSysA, 2u);
        g_expected_direct_batches += 1u;
        g_expected_direct_jobs += 2u;
    } else {
        CHECK(g_orig_process_calls == before.process + 1);
        CHECK(g_orig_process_phase == 1);
        CHECK(g_orig_wait_calls == middle.wait + 1);
        const Counters now = counters();
        CHECK(now.direct_batches == before.direct_batches && now.direct_jobs == before.direct_jobs);
    }
}

// Two owners are pending at once. Each wait commits the batch of its own system.
void case_two_pending_owners(bool second_waits_first) {
    reset_guest();
    plant_standard_vehicles();
    const JobSpec first[2] = {{plain_vehicle(0), 1u, 1u}, {alias_vehicle(0), 1u, 1u}};
    const JobSpec second[2] = {{plain_vehicle(1), 3u, 7u}, {alias_vehicle(1), 3u, 7u}};
    stage_batch(kSysA, kJobsA, first, 2u);
    stage_batch(kSysB, kJobsB, second, 2u);

    const Counters before = counters();
    std::memcpy(g_ref.data(), g_mem.data(), kMemSize);
    begin_batch();
    live_call(false, kSysA);
    live_call(false, kSysB);
    expect_memory("two pending owners", "after the two process calls");
    CHECK(write_count() == 0u);

    const uint32_t wait_order[2] = {second_waits_first ? kSysB : kSysA, second_waits_first ? kSysA : kSysB};
    Counters reached = before;
    if (!kDirectCapable) CHECK(g_orig_process_calls == before.process + 2);

    for (const uint32_t sys_ea : wait_order) {
        if (kDirectCapable) {
            CHECK(g_orig_process_calls == before.process);
            reference_direct(sys_ea);
            arm_commit_watch(sys_ea);
        } else {
            reference_original_pair(sys_ea);
        }
        live_call(true, sys_ea);
        if (sys_ea == wait_order[1]) end_batch();
        expect_memory("two pending owners", "after a wait");
        if (kDirectCapable) {
            expect_direct_commit(reached, sys_ea, 2u);
            g_expected_direct_batches += 1u;
            g_expected_direct_jobs += 2u;
        }
        reached = counters();
    }

    if (!kDirectCapable) {
        CHECK(g_orig_process_calls == before.process + 2);
        CHECK(g_orig_wait_calls == before.wait + 2);
        CHECK(g_orig_wait_phase == 2);
        CHECK(reached.direct_batches == before.direct_batches && reached.direct_jobs == before.direct_jobs);
    }
}

void run_direct_suite() {
    g_foreign_vtables = true;
    // 1. An eligible mask=1 batch: one plain vehicle and one alias-backed vehicle.
    reset_guest();
    plant_standard_vehicles();
    {
        const JobSpec jobs[2] = {{plain_vehicle(0), 1u, 1u}, {alias_vehicle(0), 1u, 1u}};
        stage_batch(kSysA, kJobsA, jobs, 2u);
        run_pair("mask 1 batch", kSysA, admitted());

        // Anchors of the exactness. The descriptor of job 0 has the dt word kDtBits and the xform
        // word 0x200.
        const uint32_t mix = kDtBits ^ (1u * 0x9E3779B9u) ^ (1u * 0x85EBCA6Bu) ^ 0x200u;
        const uint32_t last = MOTORSTORM_VEHICLE_BYTES - 4u;
        const uint32_t input_last = kSeed ^ (last * 0x01010101u);
        const uint32_t vehicle = plain_vehicle(0);
        CHECK(read_guest_be32(vehicle + last) == (input_last ^ (mix + 1u)));
        CHECK(g_mem[map_ea(vehicle) + MOTORSTORM_VEHICLE_BYTES - 1u] ==
              static_cast<uint8_t>(input_last ^ (mix + 1u)));
        // Each of the 9 vtable words that the SPU patch changes holds the value of its constructor,
        // not the one of the input.
        for (const uint32_t offset : {0x0000u, 0x0220u, 0x0440u, 0x0660u, 0x0F10u,
                                      0x0F78u, 0x0FF0u, 0x1068u, 0x10E0u}) {
            const uint32_t word = offset < 0x0F10u ? 0x00C0AB50u : offset == 0x0F10u ? 0x00C09D87u : 0x00C0F0ACu;
            CHECK(word != (kSeed ^ (offset * 0x01010101u)) && read_guest_be32(vehicle + offset) == word);
        }
        // The 3 pointers hold addresses of this vehicle, in the alias window for an alias vehicle.
        for (const uint32_t ea : {vehicle, alias_vehicle(0)}) {
            CHECK(read_guest_be32(ea + 0x0EF0u) == ea + 0x0F10u);
            CHECK(read_guest_be32(ea + 0x0F58u) == ea + 0x0FF0u);   // component 1
            CHECK(read_guest_be32(ea + 0x0F8Cu) == ea + 0x0440u);   // wheel 2
        }
    }

    // 2. mask=7 batches with 0, 1, 8 and 12 substeps.
    for (const uint32_t substeps : {0u, 1u, 8u, 12u}) {
        reset_guest();
        plant_standard_vehicles();
        const JobSpec jobs[2] = {{plain_vehicle(0), substeps, 7u}, {alias_vehicle(1), substeps, 7u}};
        stage_batch(kSysA, kJobsA, jobs, 2u);
        run_pair("mask 7 batch", kSysA, admitted());
    }

    // 3. The largest batch of each mask: 16 jobs. The mask=7 batch holds every substep count from
    // 0 to 12.
    for (const uint32_t mask : {7u, 1u}) {
        reset_guest();
        JobSpec jobs[MOTORSTORM_VEHICLE_MAX_JOBS];
        for (uint32_t i = 0; i < MOTORSTORM_VEHICLE_MAX_JOBS; ++i) {
            const uint32_t slot = i >> 1u;
            const uint32_t ea = (i & 1u) == 0u ? plain_vehicle(slot) : alias_vehicle(slot);
            plant_vehicle(ea, kSeed + i);
            jobs[i] = JobSpec{ea, mask == 7u ? i % 13u : 1u, mask};
        }
        stage_batch(kSysA, kJobsA, jobs, MOTORSTORM_VEHICLE_MAX_JOBS);
        run_pair("16 jobs", kSysA, admitted());
    }

    // 4. Four dependent waves on the same vehicles, in the order of one frame: mask 1, mask 7, a
    // PPU stage, mask 1, mask 7 with 0 substeps.
    reset_guest();
    plant_standard_vehicles();
    {
        const uint32_t substeps[4] = {1u, 3u, 1u, 0u};
        for (uint32_t wave = 0; wave < 4u; ++wave) {
            if (wave == 2u) {
                // Phase 4 of StepVehicles runs on the PPU between the two SPU waves and writes
                // into the vehicles.
                for (const uint32_t ea : {plain_vehicle(0), alias_vehicle(0), plain_vehicle(1), alias_vehicle(1)}) {
                    uint8_t* const v = served_bytes(ea, MOTORSTORM_VEHICLE_BYTES);
                    if (v == nullptr) fixture_fail("PPU stage", "no vehicle");
                    store_be32(v + 0x0500u, load_be32(v + 0x0500u) ^ 0x01000000u);
                }
            }
            const uint32_t mask = (wave % 2u == 0u) ? 1u : 7u;
            const JobSpec jobs[4] = {{plain_vehicle(0), substeps[wave], mask},
                                     {alias_vehicle(0), substeps[wave], mask},
                                     {plain_vehicle(1), substeps[wave], mask},
                                     {alias_vehicle(1), substeps[wave], mask}};
            stage_batch(kSysA, kJobsA, jobs, 4u);
            run_pair("repeated wave", kSysA, admitted());
        }
    }

    // 5. count == 0: no batch and no guest change.
    reset_guest();
    stage_batch(kSysA, kJobsA, nullptr, 0u);
    {
        const Counters before = counters();
        std::memcpy(g_ref.data(), g_mem.data(), kMemSize);
        begin_batch();
        live_call(false, kSysA);
        expect_memory("count 0", "after the process call");
        live_call(true, kSysA);
        end_batch();
        expect_memory("count 0", "after the wait call");
        const Counters now = counters();
        CHECK(now.direct_batches == before.direct_batches && now.direct_jobs == before.direct_jobs);
    }

    // 6. More than 16 jobs: the original pair.
    reset_guest();
    plant_standard_vehicles();
    {
        JobSpec jobs[17];
        for (uint32_t i = 0; i < 17u; ++i) {
            jobs[i] = JobSpec{(i & 1u) == 0u ? plain_vehicle(i & 3u) : alias_vehicle(i & 3u), 1u, 1u};
        }
        stage_batch(kSysA, kJobsA, jobs, 17u);
        run_pair("17 jobs", kSysA, Outcome::fallback);
    }

    // 7. Masks and substep counts outside the contract: the original pair.
    struct Refused {
        const char* name;
        uint32_t mask0, sub0, mask1, sub1;
    };
    const Refused refused[] = {
        {"mask 0", 0u, 1u, 0u, 1u},
        {"mask 2", 2u, 1u, 2u, 1u},
        {"mask 3", 3u, 1u, 3u, 1u},
        {"mask 4", 4u, 1u, 4u, 1u},
        {"mask 5", 5u, 1u, 5u, 1u},
        {"mask 6", 6u, 1u, 6u, 1u},
        {"mask 8", 8u, 1u, 8u, 1u},
        {"mask 0xFFFFFFFF", 0xFFFFFFFFu, 1u, 0xFFFFFFFFu, 1u},
        {"mask 1 with 0 substeps", 1u, 0u, 1u, 1u},
        {"mask 1 with 2 substeps on the second job", 1u, 1u, 1u, 2u},
        {"mask 7 with 13 substeps", 7u, 13u, 7u, 1u},
        {"mask 7 with 0xFFFFFFFF substeps", 7u, 1u, 7u, 0xFFFFFFFFu},
        {"mask 1 and mask 7 in one batch", 1u, 1u, 7u, 2u},
        {"mask 7 and mask 1 in one batch", 7u, 2u, 1u, 1u},
    };
    for (const Refused& item : refused) {
        reset_guest();
        plant_standard_vehicles();
        const JobSpec jobs[2] = {{plain_vehicle(0), item.sub0, item.mask0}, {alias_vehicle(0), item.sub1, item.mask1}};
        stage_batch(kSysA, kJobsA, jobs, 2u);
        run_pair(item.name, kSysA, Outcome::fallback);
    }

    // 8. The kernel stops on the second job after the first job completed: no vehicle is written,
    // and the original pair runs.
    reset_guest();
    plant_standard_vehicles();
    {
        uint8_t* const bailing = served_bytes(alias_vehicle(0), MOTORSTORM_VEHICLE_BYTES);
        if (bailing == nullptr) fixture_fail("delayed bail", "no vehicle");
        store_be32(bailing + kBailMarkerOffset, kBailMarker);
        const JobSpec jobs[3] = {{plain_vehicle(0), 2u, 7u}, {alias_vehicle(0), 2u, 7u}, {plain_vehicle(1), 2u, 7u}};
        stage_batch(kSysA, kJobsA, jobs, 3u);
        const uint32_t completions = g_kernel_completions.load();
        g_completions_at_start.store(completions);
        run_pair("delayed bail", kSysA, Outcome::fallback);
        // A vehicle completed before the stop, so a partial commit would have had something to
        // write.
        if (kDirectCapable) CHECK(g_kernel_completions.load() > completions);
    }

    // 9. No template: the original pair.
    reset_guest();
    plant_standard_vehicles();
    {
        const JobSpec jobs[2] = {{plain_vehicle(0), 1u, 1u}, {alias_vehicle(0), 1u, 1u}};
        stage_batch(kSysA, kJobsA, jobs, 2u);
        g_tmpl_ready = false;
        run_pair("template unavailable", kSysA, Outcome::fallback);
        g_tmpl_ready = true;
    }

    // 10. A vehicle with a topology that the SPU patch rejects: the original pair.
    reset_guest();
    plant_standard_vehicles();
    {
        uint8_t* const v = served_bytes(plain_vehicle(1), MOTORSTORM_VEHICLE_BYTES);
        if (v == nullptr) fixture_fail("invalid topology", "no vehicle");
        store_be32(v + 0x11F4u, 9u);
        const JobSpec jobs[2] = {{plain_vehicle(0), 1u, 1u}, {plain_vehicle(1), 1u, 1u}};
        stage_batch(kSysA, kJobsA, jobs, 2u);
        run_pair("invalid vehicle topology", kSysA, Outcome::fallback);
    }

    // 11. Addresses that the adapter cannot use: the original pair.
    struct Invalid {
        const char* name;
        uint32_t vehicle_ea;
    };
    const Invalid invalid[] = {
        {"vehicle below 0x10000", 0x8000u},
        {"vehicle at 0xFFFFF000", 0xFFFFF000u},
        {"vehicle that crosses the end of the backing store", kMemSize - 0x1000u},
        {"alias vehicle whose primary address leaves the backing store", alias_of(kMemSize)},
    };
    for (const Invalid& item : invalid) {
        reset_guest();
        plant_standard_vehicles();
        const JobSpec jobs[1] = {{item.vehicle_ea, 1u, 1u}};
        stage_batch(kSysA, kJobsA, jobs, 1u);
        run_pair(item.name, kSysA, Outcome::fallback);
    }
    reset_guest();
    plant_standard_vehicles();
    {
        const JobSpec jobs[1] = {{plain_vehicle(0), 1u, 1u}};
        stage_batch(kSysA, kJobsA, jobs, 1u);
        write_guest_be32(kSysA + kSysJobsOffset, 0u);
        run_pair("job array below 0x10000", kSysA, Outcome::fallback);
        stage_batch(kSysA, kJobsA, jobs, 1u);
        run_pair("system struct below 0x10000", 0u, Outcome::fallback);
    }

    // 12. Outputs that share bytes with each other, with their descriptors or with their system
    // struct: the original pair.
    struct Overlap {
        const char* name;
        uint32_t sys_ea, jobs_ea, vehicle0, vehicle1;
    };
    const Overlap overlaps[] = {
        {"the same plain vehicle twice", kSysA, kJobsA, plain_vehicle(0), plain_vehicle(0)},
        {"two plain vehicles that overlap in part", kSysA, kJobsA, plain_vehicle(0), plain_vehicle(0) + 0x800u},
        {"a plain vehicle and the alias of the same bytes", kSysA, kJobsA, kAliasPrimary0, alias_of(kAliasPrimary0)},
        {"a plain vehicle and an alias vehicle that overlap in part", kSysA, kJobsA, kAliasPrimary0,
         alias_of(kAliasPrimary0 + 0x1000u)},
        {"a vehicle over its job array", kSysA, kJobsA, kJobsA, plain_vehicle(0)},
        {"a vehicle over its system struct", kSysA, kJobsA, kSysA, plain_vehicle(0)},
        {"a vehicle over the last words of its system struct", kSysA, kJobsB, kSysA + 0x34u, plain_vehicle(0)},
        {"an alias vehicle over its job array", kSysB, kHighJobs, alias_of(kHighJobs), plain_vehicle(0)},
        {"an alias vehicle over its system struct", kHighSys, kHighJobs, alias_of(kHighSys), plain_vehicle(0)},
    };
    for (const Overlap& item : overlaps) {
        reset_guest();
        plant_standard_vehicles();
        const JobSpec jobs[2] = {{item.vehicle0, 1u, 1u}, {item.vehicle1, 1u, 1u}};
        stage_batch(item.sys_ea, item.jobs_ea, jobs, 2u);
        run_pair(item.name, item.sys_ea, Outcome::fallback);
    }

    // 13. Page bytes that route a store into the vehicle buffer: the original pair.
    const unsigned char write_route = static_cast<unsigned char>(PPU_FM_K_WRITE | VB_FIXTURE_K_SLOW_W);
    const unsigned char mixed = static_cast<unsigned char>(VB_FIXTURE_K_ALIAS | PPU_FM_K_WRITE | VB_FIXTURE_K_SLOW_W);
    const unsigned char coherent = static_cast<unsigned char>(PPU_FM_K_WRITE | VB_FIXTURE_K_COH);
    struct Routed {
        const char* name;
        uint32_t vehicle_ea, page_ea;
        unsigned char kind;
    };
    const Routed routed[] = {
        {"a plain vehicle whose first page routes writes", plain_vehicle(0), plain_vehicle(0), write_route},
        {"a plain vehicle whose second page routes writes", plain_vehicle(0), plain_vehicle(0) + PPU_FM_PAGE_SIZE,
         write_route},
        {"a plain vehicle on a coherent page", plain_vehicle(0), plain_vehicle(0), coherent},
        {"an alias vehicle whose first page is mixed", alias_vehicle(0), alias_vehicle(0), mixed},
        {"an alias vehicle whose second page is mixed", alias_vehicle(0), alias_vehicle(0) + PPU_FM_PAGE_SIZE, mixed},
        {"an alias vehicle whose primary page routes writes", alias_vehicle(0), kAliasPrimary0, write_route},
    };
    for (const Routed& item : routed) {
        reset_guest();
        plant_standard_vehicles();
        set_page_kind(item.page_ea, item.kind);
        const JobSpec jobs[2] = {{plain_vehicle(1), 1u, 1u}, {item.vehicle_ea, 1u, 1u}};
        stage_batch(kSysA, kJobsA, jobs, 2u);
        run_pair(item.name, kSysA, Outcome::fallback);
    }
    reset_page_kinds();

    // 14. The guest data changes between the two calls. The pending batch is stale: the adapter
    // drops it and runs the original pair on the current data inside the wait.
    struct Stale {
        const char* name;
        void (*change)();
    };
    const Stale stale_cases[] = {
        {"a descriptor that changed after the process call", change_descriptor},
        {"a count that changed after the process call", change_count},
        {"an input vehicle that changed after the process call", change_input},
        {"a write route added before the wait", [] {
            set_page_kind(kAliasPrimary0 + PPU_FM_PAGE_SIZE, VB_FIXTURE_K_SYNC);
        }},
    };
    for (const Stale& item : stale_cases) {
        reset_guest();
        plant_standard_vehicles();
        const JobSpec jobs[2] = {{plain_vehicle(0), 1u, 1u}, {alias_vehicle(0), 1u, 1u}};
        stage_batch(kSysA, kJobsA, jobs, 2u);
        run_pair(item.name, kSysA, stale(), item.change);
    }

    reset_page_kinds();
    // 15. A wait for another system keeps the pending batch of its owner.
    case_wrong_sys_wait();

    // 16. Two owners are pending at once, and each wait commits its own batch.
    case_two_pending_owners(false);
    case_two_pending_owners(true);

    // 17. The batch after each refusal and each sequence is eligible again.
    reset_guest();
    plant_standard_vehicles();
    {
        const JobSpec jobs[2] = {{plain_vehicle(2), 5u, 7u}, {alias_vehicle(2), 5u, 7u}};
        stage_batch(kSysA, kJobsA, jobs, 2u);
        run_pair("batch after the sequences", kSysA, admitted());
    }

    // 18. The game submits a batch and never waits for it. The next batch of the same system is
    // eligible, and its wait commits it.
    reset_guest();
    plant_standard_vehicles();
    {
        const JobSpec lost[2] = {{plain_vehicle(0), 1u, 1u}, {alias_vehicle(0), 1u, 1u}};
        stage_batch(kSysA, kJobsA, lost, 2u);
        const Counters before = counters();
        begin_batch();
        live_call(false, kSysA);
        end_batch();
        CHECK(g_orig_process_calls == before.process + (kDirectCapable ? 0 : 1));
        const JobSpec jobs[2] = {{plain_vehicle(1), 2u, 7u}, {alias_vehicle(1), 2u, 7u}};
        stage_batch(kSysA, kJobsA, jobs, 2u);
        run_pair("batch after one without a wait", kSysA, admitted());
    }

    // The verify counters did not move. The direct counters hold each published batch and its jobs.
    MotorstormVehicleBatchStats st{};
    motorstorm_vehicle_batch_stats(&st);
    CHECK(st.batches == 0u && st.jobs == 0u && st.mask1 == 0u && st.mask7 == 0u && st.other == 0u);
    CHECK(st.ok == 0u && st.mismatch == 0u);
    CHECK(st.direct_batches == g_expected_direct_batches);
    CHECK(st.direct_jobs == g_expected_direct_jobs && g_link_calls == g_expected_direct_jobs);
    if (kDirectCapable) CHECK(g_expected_direct_batches >= 12u);
}

}  // namespace

int main(int argc, char** argv) {
    g_cur = g_mem.data();
    vm_base = g_cur;
    init_template();
    const std::string test = argc > 1 ? argv[1] : "verify";

    if (test == "threads") {   // the count that the worker pool uses for its limit
        std::printf("%u\n", std::thread::hardware_concurrency());
        return 0;
    }

    if (test == "off") {
        ppu_context ctx{};
        ctx.gpr[3] = 0x20000u;
        write_guest_be32(0x20028u, 1u);
        motorstorm_vehicle_batch_process(&ctx);
        motorstorm_vehicle_batch_wait(&ctx);
        MotorstormVehicleBatchStats st{};
        motorstorm_vehicle_batch_stats(&st);
        CHECK(g_orig_process_calls == 1 && g_orig_wait_calls == 1);
        CHECK(st.batches == 0u && st.jobs == 0u && st.fallbacks == 0u);
        CHECK(st.direct_batches == 0u && st.direct_jobs == 0u);
        return 0;
    }

    if (test == "invalid") {
        ppu_context ctx{};
        bool threw = false;
        try {
            motorstorm_vehicle_batch_process(&ctx);
        } catch (const std::runtime_error& e) {
            threw = std::string(e.what()) == "MS_VEHICLE_BATCH must be 0, verify or direct";
        }
        CHECK(threw);
        return 0;
    }

    // Direct vtable patch + restore unit checks.
    {
        std::vector<uint8_t> ls(MOTORSTORM_VEHICLE_LS_SIZE, 0u);
        std::vector<uint8_t> orig(MOTORSTORM_VEHICLE_BYTES, 0u);
        populate_vehicle(orig.data(), 0x12345678u);
        std::memcpy(ls.data() + g_tmpl.vehicle_ls, orig.data(), MOTORSTORM_VEHICLE_BYTES);

        MotorstormVehicleSavedWords saved{};
        CHECK(motorstorm_vehicle_patch_spu_vtables(ls.data(), g_tmpl.vehicle_ls, &saved) == 1);
        CHECK(saved.count == 12u);  // 1 eng + 4 comp + 4 wheel + 1 self + 1 eng_link + 1 comp_link
        CHECK(load_be32(ls.data() + g_tmpl.vehicle_ls + 0x0F10u) == MOTORSTORM_VEHICLE_SPU_VT_ENGINE);
        CHECK(load_be32(ls.data() + g_tmpl.vehicle_ls + 0x0EF0u) == g_tmpl.vehicle_ls + 0x0F10u);
        CHECK(load_be32(ls.data() + g_tmpl.vehicle_ls + 0x0F58u) == g_tmpl.vehicle_ls + 0x0F78u + 0x78u);
        CHECK(load_be32(ls.data() + g_tmpl.vehicle_ls + 0x0F78u + 0x14u) == g_tmpl.vehicle_ls + 0x0440u);

        motorstorm_vehicle_restore_ppu_words(ls.data() + g_tmpl.vehicle_ls, &saved);
        CHECK(std::memcmp(ls.data() + g_tmpl.vehicle_ls, orig.data(), MOTORSTORM_VEHICLE_BYTES) == 0);

        // Out-of-range component count must fail without mutating LS.
        store_be32(ls.data() + g_tmpl.vehicle_ls + 0x11F4u, 9u);
        std::vector<uint8_t> before(ls.data() + g_tmpl.vehicle_ls,
                                    ls.data() + g_tmpl.vehicle_ls + MOTORSTORM_VEHICLE_BYTES);
        CHECK(motorstorm_vehicle_patch_spu_vtables(ls.data(), g_tmpl.vehicle_ls, &saved) == 0);
        CHECK(std::memcmp(ls.data() + g_tmpl.vehicle_ls, before.data(), MOTORSTORM_VEHICLE_BYTES) == 0);
    }

    if (test == "direct") {
        run_direct_suite();
        return 0;
    }

    const uint32_t sys_ea = 0x20000u;
    const uint32_t jobs_ea = 0x21000u;
    const uint32_t veh0_ea = 0x30000u;
    const uint32_t veh1_ea = kAliasBase + 0x2000u;  // inside [0x45000000, 0x50000000) alias window
    ppu_context ctx{};
    ctx.gpr[3] = sys_ea;

    // 1. count == 0: no-op pass-through, 0 fallbacks.
    write_guest_be32(sys_ea + 0x24u, jobs_ea);
    write_guest_be32(sys_ea + 0x28u, 0u);
    motorstorm_vehicle_batch_process(&ctx);
    motorstorm_vehicle_batch_wait(&ctx);
    MotorstormVehicleBatchStats st{};
    motorstorm_vehicle_batch_stats(&st);
    CHECK(st.batches == 0u && st.fallbacks == 0u);

    // 2. Template not yet captured: fallback counted.
    g_tmpl_ready = false;
    write_guest_be32(sys_ea + 0x28u, 1u);
    populate_vehicle(g_mem.data() + map_ea(veh0_ea), 0x11111111u);
    write_job(jobs_ea, veh0_ea, 0x3C888889u, 2u, 1u, 0x100u);
    motorstorm_vehicle_batch_process(&ctx);
    motorstorm_vehicle_batch_wait(&ctx);
    motorstorm_vehicle_batch_stats(&st);
    CHECK(st.fallbacks == 1u && st.batches == 0u);

    // 3. count > 16: fallback counted.
    g_tmpl_ready = true;
    write_guest_be32(sys_ea + 0x28u, 17u);
    motorstorm_vehicle_batch_process(&ctx);
    motorstorm_vehicle_batch_wait(&ctx);
    motorstorm_vehicle_batch_stats(&st);
    CHECK(st.fallbacks == 2u && st.batches == 0u);

    // 4. Valid mask=1 batch with 2 vehicles (one in plain RAM, one in alias window).
    write_guest_be32(sys_ea + 0x28u, 2u);
    populate_vehicle(g_mem.data() + map_ea(veh0_ea), 0x22222222u);
    populate_vehicle(g_mem.data() + map_ea(veh1_ea), 0x33333333u);
    write_job(jobs_ea, veh0_ea, 0x3C888889u, 4u, 1u, 0x200u);
    write_job(jobs_ea + MOTORSTORM_VEHICLE_JOB_BYTES, veh1_ea, 0x3C888889u, 4u, 1u, 0x300u);
    motorstorm_vehicle_batch_process(&ctx);
    motorstorm_vehicle_batch_wait(&ctx);
    motorstorm_vehicle_batch_stats(&st);
    CHECK(st.batches == 1u && st.jobs == 2u && st.mask1 == 2u && st.ok == 2u && st.mismatch == 0u);

    // 5. Valid mask=7 batch with 1 vehicle.
    write_guest_be32(sys_ea + 0x28u, 1u);
    populate_vehicle(g_mem.data() + map_ea(veh0_ea), 0x44444444u);
    write_job(jobs_ea, veh0_ea, 0x3C888889u, 8u, 7u, 0x400u);
    motorstorm_vehicle_batch_process(&ctx);
    motorstorm_vehicle_batch_wait(&ctx);
    motorstorm_vehicle_batch_stats(&st);
    CHECK(st.batches == 2u && st.jobs == 3u && st.mask7 == 1u && st.ok == 3u && st.mismatch == 0u);

    // 6. Kernel bail: counted in bails, not mismatch.
    g_kernel_should_bail = true;
    write_guest_be32(sys_ea + 0x28u, 1u);
    populate_vehicle(g_mem.data() + map_ea(veh0_ea), 0x55555555u);
    write_job(jobs_ea, veh0_ea, 0x3C888889u, 2u, 1u, 0x500u);
    motorstorm_vehicle_batch_process(&ctx);
    motorstorm_vehicle_batch_wait(&ctx);
    g_kernel_should_bail = false;
    motorstorm_vehicle_batch_stats(&st);
    CHECK(st.bails == 1u && st.mismatch == 0u && st.ok == 3u);

    // 7. Mismatch detection: simulated SPU corrupts one byte -> mismatch == 1.
    g_spu_corrupt_byte = true;
    write_guest_be32(sys_ea + 0x28u, 1u);
    populate_vehicle(g_mem.data() + map_ea(veh0_ea), 0x66666666u);
    write_job(jobs_ea, veh0_ea, 0x3C888889u, 2u, 7u, 0x600u);
    motorstorm_vehicle_batch_process(&ctx);
    motorstorm_vehicle_batch_wait(&ctx);
    g_spu_corrupt_byte = false;
    motorstorm_vehicle_batch_stats(&st);
    CHECK(st.mismatch == 1u && st.ok == 3u);

    // The direct counters do not move in verify mode.
    CHECK(st.direct_batches == 0u && st.direct_jobs == 0u);

    return 0;
}
