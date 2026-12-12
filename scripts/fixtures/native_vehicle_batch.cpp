// Authored unit and shadow-verification fixture for src/motorstorm/vehicle_batch_adapter.cpp.
// Tests mode handling, admission/fallbacks, vtable patching/restore, alias-window reads,
// mask=1 and mask=7 exact match, bail handling, and mismatch detection.
#include "vehicle_batch_fixture_api.h"
#include "vehicle_batch.h"
#include "vehicle_update.h"

#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <stdexcept>
#include <string>
#include <vector>

void motorstorm_vehicle_batch_process(ppu_context*);
void motorstorm_vehicle_batch_wait(ppu_context*);

namespace {

constexpr uint32_t kMemSize = 0x200000u;  // 2 MiB backing store
constexpr uint32_t kAliasBase = 0x45000000u;
constexpr uint32_t kAliasEnd = 0x50000000u;
constexpr uint32_t kAliasMapBase = 0x00100000u;  // maps alias 0x45000000 -> backing 0x100000

std::vector<uint8_t> g_mem(kMemSize, 0u);
MotorstormVehicleTemplate g_tmpl{};
bool g_tmpl_ready = false;

int g_orig_process_calls = 0;
int g_orig_wait_calls = 0;
bool g_kernel_should_bail = false;
bool g_spu_corrupt_byte = false;
uint32_t g_last_sys = 0u;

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

uint32_t map_ea(uint32_t ea) {
    if (ea >= kAliasBase && ea < kAliasEnd) {
        return kAliasMapBase + (ea - kAliasBase);
    }
    return ea;
}

void write_guest_be32(uint32_t ea, uint32_t v) {
    const uint32_t off = map_ea(ea);
    store_be32(g_mem.data() + off, v);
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
    const uint32_t off = map_ea(job_ea);
    for (uint32_t i = 0; i < MOTORSTORM_VEHICLE_XFORM_BYTES; i += 4u) {
        store_be32(g_mem.data() + off + i, xf_seed + i);
    }
    store_be32(g_mem.data() + off + 0x40u, vehicle_ea);
    store_be32(g_mem.data() + off + 0x44u, dt_bits);
    store_be32(g_mem.data() + off + 0x48u, num_substeps);
    store_be32(g_mem.data() + off + 0x4Cu, mask);
}

#define CHECK(cond)                                                                      \
    do {                                                                                 \
        if (!(cond)) {                                                                   \
            std::fprintf(stderr, "FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond);         \
            std::exit(1);                                                                \
        }                                                                                \
    } while (0)

}  // namespace

extern "C" uint8_t* vm_base = nullptr;

unsigned char ppu_fm_page(std::uint32_t page) {
    const uint32_t ea = page << PPU_FM_PAGE_SHIFT;
    if (ea >= kAliasBase && ea < kAliasEnd) return PPU_FM_K_ALIAS;
    return 0u;
}

bool ppu_fm_oob(std::uint32_t ea, std::uint32_t len) {
    return static_cast<uint64_t>(ea) + len > kMemSize;
}

bool ppu_fm_alias_ea(unsigned int, std::uint32_t* ea) {
    if (*ea >= kAliasBase && *ea < kAliasEnd) {
        *ea = kAliasMapBase + (*ea - kAliasBase);
        return true;
    }
    return false;
}

std::uint8_t vm_read8(std::uint32_t ea) {
    const uint32_t off = map_ea(ea);
    return off < kMemSize ? g_mem[off] : 0u;
}

std::uint32_t vm_read32(std::uint32_t ea) {
    const uint32_t off = map_ea(ea);
    return off + 4u <= kMemSize ? load_be32(g_mem.data() + off) : 0u;
}

std::uint64_t vm_read64(std::uint32_t ea) {
    const uint64_t hi = vm_read32(ea);
    const uint64_t lo = vm_read32(ea + 4u);
    return (hi << 32) | lo;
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

    if (g_kernel_should_bail) {
        state->bail_pc = 0x12340u;
        state->pc = 0x12340u;
        return 0;
    }

    const uint32_t vehicle_ls = state->gpr[3]._u32[0];
    const uint32_t xform_ls = state->gpr[7]._u32[0];
    const uint32_t dt_bits = state->gpr[4]._u32[0];
    const uint32_t num_substeps = state->gpr[6]._u32[0];
    const uint32_t mask = state->gpr[8]._u32[0];

    apply_model_update(state->ls + vehicle_ls, state->ls + xform_ls,
                       dt_bits, num_substeps, mask, vehicle_ls);
    return 1;
}

void game_original_vehicle_batch_process(ppu_context* ctx) {
    ++g_orig_process_calls;
    g_last_sys = static_cast<uint32_t>(ctx->gpr[3]);
}

void game_original_vehicle_batch_wait(ppu_context* ctx) {
    ++g_orig_wait_calls;
    const uint32_t sys = static_cast<uint32_t>(ctx->gpr[3]);
    if (sys < 0x10000u || sys + 0x34u > kMemSize) return;
    const uint32_t count = vm_read32(sys + 0x28u);
    const uint32_t jobs_ea = vm_read32(sys + 0x24u);
    if (count == 0u || count > MOTORSTORM_VEHICLE_MAX_JOBS || jobs_ea < 0x10000u) return;

    // Simulate SPURS completing each job and Vehicle::patchVTable restoring PPU vtables.
    std::vector<uint8_t> sim_ls(MOTORSTORM_VEHICLE_LS_SIZE, 0u);
    for (uint32_t i = 0; i < count; ++i) {
        const uint32_t j_off = map_ea(jobs_ea + i * MOTORSTORM_VEHICLE_JOB_BYTES);
        const uint32_t veh_ea = load_be32(g_mem.data() + j_off + 0x40u);
        const uint32_t dt_bits = load_be32(g_mem.data() + j_off + 0x44u);
        const uint32_t num_substeps = load_be32(g_mem.data() + j_off + 0x48u);
        const uint32_t mask = load_be32(g_mem.data() + j_off + 0x4Cu);
        const uint32_t v_off = map_ea(veh_ea);
        if (v_off + MOTORSTORM_VEHICLE_BYTES > kMemSize) continue;

        std::memcpy(sim_ls.data() + g_tmpl.vehicle_ls, g_mem.data() + v_off, MOTORSTORM_VEHICLE_BYTES);
        MotorstormVehicleSavedWords saved{};
        CHECK(motorstorm_vehicle_patch_spu_vtables(sim_ls.data(), g_tmpl.vehicle_ls, &saved) == 1);
        apply_model_update(sim_ls.data() + g_tmpl.vehicle_ls, g_mem.data() + j_off,
                           dt_bits, num_substeps, mask, g_tmpl.vehicle_ls);
        std::memcpy(g_mem.data() + v_off, sim_ls.data() + g_tmpl.vehicle_ls, MOTORSTORM_VEHICLE_BYTES);
        motorstorm_vehicle_restore_ppu_words(g_mem.data() + v_off, &saved);
        if (g_spu_corrupt_byte && i == 0u) {
            g_mem[v_off + 0x0100u] ^= 0x5Au;
        }
    }
}

int main(int argc, char** argv) {
    vm_base = g_mem.data();
    init_template();
    const std::string test = argc > 1 ? argv[1] : "verify";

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
        return 0;
    }

    if (test == "invalid") {
        ppu_context ctx{};
        bool threw = false;
        try {
            motorstorm_vehicle_batch_process(&ctx);
        } catch (const std::runtime_error& e) {
            threw = std::string(e.what()) == "MS_VEHICLE_BATCH must be 0 or verify";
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

    return 0;
}
