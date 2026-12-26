// Fixture of scripts/check_pose_interpolation.py.
//
// The fixture is a model of the guest memory of one vehicle and one rider. The
// stand-ins of the ten lifted guests write the pose of the current tick with
// the semantics of the lifted bodies. The harness runs frames and prints one
// F line per frame and one X line at the end. The Python check builds the
// expected lines with a model of the module that reads no module source.
//
// Guest memory is 256 KiB at 0x00100000, plus the regions of the live samples.
// All addresses are big-endian words. The matrix of a pose is an identity
// matrix with the translation x = tick. The rider's second matrix has x = 2 *
// tick.
//
// The order of the game. A scenario with the prefix "late-" runs the Havok
// entry of a frame on the plan of the frame before, as the game does: the
// entry takes `previous` from the clock. The pose at a present is then one
// plan behind the phase of the plan of the frame. The scenarios "twos",
// "threes", "deck", "even" and "clamp" exist in that order only. "clamp"
// adds a phase above one tick to the clock at frame 0 and a negative phase at
// frame 1.
//
// The prefix "tick-" runs the order of MS_UPDATE_PER_TICK (update_per_tick.h):
// the wrapper takes the plan of the frame before and runs the game update
// once per tick of the plan, in a pass. Each pass holds one Havok tick, the
// pose sync, the character update and the camera update. A plan without a
// tick runs the game update once outside a pass. The evaluate and the render
// run once per frame. The scenarios "tick-late-deck", "tick-late-burst" and
// "tick-late-sixty" exist.
//
// The scenario "late-root" sets the node of the component to 0, and the
// stand-in of the vehicle sync writes the local matrix of node 0 with a plain
// copy, as the game does in a race: no setter writes it. The world of node 0
// holds the pose, and the F line prints it as w0.
//
// The scenario "late-load" is the hand over from the menu to the load of a
// race (run 982). After six synced frames the game update stops: the x of the
// state transform, of the position and of the two matrices of the rider hold
// the float 177265920, and Render runs alone for six frames. Four synced
// frames follow. A frame with Render alone prints -1 for the windows that
// did not run.
//
// The scenario "live" runs one frame with two live samples of host run
// 20261215T112758Z (the [pose-debug] lines of sync 123 and sync 1311). The
// Hierarchy is embedded at scene + 0xC, and its first word is the vtable
// pointer. Component + 0xEC holds the vehicle ID (00F0C0FF, 00F0C103). The
// slot of an ID is its difference from 0x00F0C0FF. The lines
// printed the addresses, the last node and the count of the setters. The
// other nodes stand for the wheels: they count down from the last node.
#include "ppu_recomp.h"

#include "physics_clock.h"
#include "update_per_tick.h"

#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <exception>
#include <string>

void motorstorm_pose_sync(ppu_context*);
void motorstorm_pose_vehicle_sync(ppu_context*);
void motorstorm_pose_rider_sync(ppu_context*);
void motorstorm_pose_set_local_to_world(ppu_context*);
void motorstorm_pose_set_local_to_parent(ppu_context*);
void motorstorm_pose_character_update(ppu_context*);
void motorstorm_pose_camera_update(ppu_context*);
void motorstorm_pose_evaluate(ppu_context*);
void motorstorm_pose_render(ppu_context*);
void motorstorm_pose_prepare_characters(ppu_context*);

namespace {

constexpr std::uint32_t memory_base = 0x100000;
constexpr std::size_t memory_size = 0x40000;

// Guest addresses of the model. The vehicle component owns the vehicle, and
// the vehicle owns the scene object. The Hierarchy is embedded at scene + 0xC.
constexpr std::uint32_t component = memory_base + 0x1000;
constexpr std::uint32_t vehicle = memory_base + 0x1300, scene = memory_base + 0x1400;
constexpr std::uint32_t hierarchy = scene + 0xC, resource = memory_base + 0x1580;
constexpr std::uint32_t local = memory_base + 0x2000, world = memory_base + 0x2100;
constexpr std::uint32_t parents = memory_base + 0x2200;
constexpr std::uint32_t toc = memory_base + 0x30000 + 0x1888;
constexpr std::uint32_t vehicle_system_owner_pointer = toc - 0x1888;  // GameVehicleSystem::GetState
constexpr std::uint32_t vehicle_system_owner = memory_base + 0x3080;
constexpr std::uint32_t evaluate_mode_pointer = toc + 0x4A40;    // ModuleManager
constexpr std::uint32_t evaluate_mode = memory_base + 0x31000;
constexpr std::uint32_t table = memory_base + 0x6000;            // the slot records, stride 0x58
constexpr std::uint32_t object = memory_base + 0x6200, object4 = memory_base + 0x6900;
constexpr std::uint32_t transform = memory_base + 0x8000, position = memory_base + 0x9500;
constexpr std::uint32_t transform4 = memory_base + 0x8100, position4 = memory_base + 0x9510;
constexpr std::uint32_t rider = memory_base + 0x7000, base = rider + 0x10;  // the base is in place
constexpr std::uint32_t second = rider + 0x2D0;
constexpr std::uint32_t source = memory_base + 0xA000;  // the matrix that the sync hands to a setter
constexpr std::uint32_t nodes = 4;

// The two live samples. `id` is the word at component + 0xEC, `last` the node
// of the last setter, `setters` the count of the setters of the vehicle sync.
struct Sample {
    std::uint32_t component, vehicle, scene, vtable, resource, nodes, last, id;
    unsigned setters;
};
constexpr Sample samples[] = {
    {0x403B7500, 0x4D284F70, 0x4D28B7D0, 0x1006A200, 0x4D288000, 45, 44, 0x00F0C0FF, 5},
    {0x403BB500, 0x534845A0, 0x534B15C0, 0x1006A200, 0x53490000, 123, 122, 0x00F0C103, 13},
};
constexpr std::uint32_t array_bytes = 0x20000;     // 123 nodes of 64 bytes fit
constexpr std::uint32_t arrays_base = 0x30000000;  // world and local matrices of the samples

// Guest memory: the model, then the regions of the live samples.
struct Region {
    std::uint32_t base;
    std::size_t size;
    std::uint8_t* bytes;
};
std::uint8_t memory[memory_size];
std::uint8_t live_components[0x10000], live_a[0x10000], live_b[0x40000], arrays[4][array_bytes];
const Region regions[] = {
    {memory_base, memory_size, memory},
    {0x403B0000, sizeof live_components, live_components},
    {0x4D280000, sizeof live_a, live_a},
    {0x53480000, sizeof live_b, live_b},
    {arrays_base, array_bytes, arrays[0]},
    {arrays_base + array_bytes, array_bytes, arrays[1]},
    {arrays_base + 2 * array_bytes, array_bytes, arrays[2]},
    {arrays_base + 3 * array_bytes, array_bytes, arrays[3]},
};

bool async_job;      // the evaluate job runs inside Render
bool late;           // the order of the game: the entry runs the plan of the frame before
bool per_tick;       // the order of MS_UPDATE_PER_TICK: the update runs once per tick, in a pass
bool root;           // "late-root": node 0 holds the pose, and no setter writes it
bool inject_phase;   // "late-clamp": a written clock phase at frame 0 and at frame 1
bool live;           // the scenario "live": the two live samples
int tick;            // the ticks that Havok ran
std::int64_t now_us; // the clock of the module
int evaluate_calls, job_queued;
// The float that the memory of the vehicle of the menu held in the load of run 982.
constexpr float reused = 177265920.0f;
float rendered, rendered_position, rendered_transform, rendered_root, character_seen, character_rider,
       character_second, character_transform, camera_seen, camera_transform, camera_position;

std::uint8_t* host(std::uint32_t address) {
    for (const Region& region : regions) {
        const std::uint64_t offset = address - region.base;
        if (address >= region.base && offset < region.size) return region.bytes + offset;
    }
    std::fprintf(stderr, "FIXTURE bad address %08x\n", address);
    std::abort();
    return nullptr;
}

void put32(std::uint32_t address, std::uint32_t value) {
    std::uint8_t* p = host(address);
    p[0] = static_cast<std::uint8_t>(value >> 24);
    p[1] = static_cast<std::uint8_t>(value >> 16);
    p[2] = static_cast<std::uint8_t>(value >> 8);
    p[3] = static_cast<std::uint8_t>(value);
}

std::uint32_t get32(std::uint32_t address) {
    const std::uint8_t* p = host(address);
    return (static_cast<std::uint32_t>(p[0]) << 24) | (static_cast<std::uint32_t>(p[1]) << 16) |
           (static_cast<std::uint32_t>(p[2]) << 8) | p[3];
}

void put_float(std::uint32_t address, float value) {
    std::uint32_t bits;
    std::memcpy(&bits, &value, 4);
    put32(address, bits);
}

float get_float(std::uint32_t address) {
    const std::uint32_t bits = get32(address);
    float value;
    std::memcpy(&value, &bits, 4);
    return value;
}

// An identity matrix with the translation x in row 3.
void put_matrix(std::uint32_t address, float x) {
    for (unsigned i = 0; i < 4; ++i)
        for (unsigned j = 0; j < 4; ++j) put_float(address + (i * 4 + j) * 4, i == j ? 1.0f : 0.0f);
    put_float(address + 0x30, x);
}

void setup(int mode) {
    live = false;
    std::memset(memory, 0, sizeof memory);
    put32(component + 0x130, vehicle);     // VehicleComponent::m_vehicle
    put32(component + 0xEC, 0x00F0C0FF);   // the vehicle ID of slot 0
    put32(component + 0x220, root ? 0u : 1u);  // the node that the pose sync reads first
    put32(vehicle + 0x314, scene);
    put32(hierarchy + 4, resource);
    put32(hierarchy + 8, nodes);
    put32(hierarchy + 0xC, local);         // the local matrices
    put32(hierarchy + 0x10, world);        // the world matrices
    put32(hierarchy + 0x18, parents);
    for (std::uint32_t node = 0; node < nodes; ++node)
        put32(parents + node * 4, node == 0 ? 0 : node == 1 ? 0 : 1);
    put32(resource + 0x20, nodes);
    // GameVehicleSystem::GetState 0x0064DFDC: this = *(*(TOC - 0x1888)), and
    // the state is the address this + id * 0x58 - 0x52C257A0 (the addis is
    // sign-extended). For the vehicle ID 0x00F0C0FF + slot, ID * 0x58 -
    // 0x52C257A0 is 0x8 + slot * 0x58: the state is the slot record + 8, and
    // the slot records start at this. GetPosition 0x0064EF58 and GetTransform
    // 0x00652154 read the action of a slot record at + 0x14. GetPosition
    // copies 16 bytes from *(action + 8) + 0xE0. GetTransform copies 64 bytes
    // from *(action + 4) + 0x12A0.
    put32(vehicle_system_owner_pointer, vehicle_system_owner);
    put32(vehicle_system_owner, table);
    put32(table + 0x14, object);
    put32(object + 4, transform - 0x12A0);  // the matrix of GetTransform
    put32(object + 8, position - 0xE0);      // the position of GetPosition
    put32(evaluate_mode_pointer, evaluate_mode);
    *host(evaluate_mode) = static_cast<std::uint8_t>(mode);
    tick = 0;
    put_matrix(transform, 0.0f);
    put_float(position, 0.0f);
}

// The model, then the two live samples in their regions. Slot 0 (the model)
// and slot 4 have an action.
void setup_live(int mode) {
    setup(mode);
    live = true;
    std::memset(live_components, 0, sizeof live_components);
    std::memset(live_a, 0, sizeof live_a);
    std::memset(live_b, 0, sizeof live_b);
    std::memset(arrays, 0, sizeof arrays);
    put32(table + 4 * 0x58 + 0x14, object4);
    put32(object4 + 4, transform4 - 0x12A0);
    put32(object4 + 8, position4 - 0xE0);
    put_matrix(transform4, 0.0f);
    put_float(position4, 0.0f);
    for (const Sample& sample : samples) {
        const unsigned s = static_cast<unsigned>(&sample - samples);
        const std::uint32_t h = sample.scene + 0xC;
        const std::uint32_t worlds = arrays_base + (2 * s) * array_bytes;
        const std::uint32_t locals = arrays_base + (2 * s + 1) * array_bytes;
        put32(sample.component + 0x130, sample.vehicle);
        put32(sample.component + 0xEC, sample.id);          // the live vehicle ID
        put32(sample.component + 0x220, sample.last);
        put32(sample.vehicle + 0x314, sample.scene);
        put32(h, sample.vtable);            // the vtable pointer of the embedded Hierarchy
        put32(h + 4, sample.resource);
        put32(h + 8, sample.nodes);
        put32(h + 0xC, locals);
        put32(h + 0x10, worlds);
        put32(sample.resource + 0x20, sample.nodes);
    }
}

// The live sample of a component, or -1 for the model.
int live_sample(std::uint32_t address) {
    for (unsigned s = 0; s != 2; ++s)
        if (samples[s].component == address) return static_cast<int>(s);
    return -1;
}

// HavokUpdate of the model: the state block takes the pose of the new tick.
void havok(unsigned ticks) {
    tick += static_cast<int>(ticks);
    put_matrix(transform, static_cast<float>(tick));
    put_float(position, static_cast<float>(tick));
    if (live) {
        put_matrix(transform4, static_cast<float>(tick));
        put_float(position4, static_cast<float>(tick));
    }
}

// Hierarchy::Evaluate of one hierarchy: world = local, then the flag is clear.
void evaluate_one(std::uint32_t h, std::uint32_t count) {
    const std::uint32_t locals = get32(h + 0xC), worlds = get32(h + 0x10);
    for (std::uint32_t node = 0; node < count; ++node)
        std::memcpy(host(worlds + node * 64), host(locals + node * 64), 64);
    *host(h + 0x1C) = 0;
}

// Hierarchy::Evaluate of the model: the model, then the live samples.
void evaluate() {
    evaluate_one(hierarchy, nodes);
    if (live)
        for (const Sample& sample : samples) evaluate_one(sample.scene + 0xC, sample.nodes);
}

// Hierarchy::GetLocalToWorld of the model: a dirty hierarchy reads the chain.
float node_x(std::uint32_t node) {
    if (*host(hierarchy + 0x1C)) return get_float(local + node * 64 + 0x30);
    return get_float(world + node * 64 + 0x30);
}

// The pose of the true state is in the guest memory.
bool true_pose() {
    const float x = static_cast<float>(tick);
    if (live) {
        for (const Sample& sample : samples) {
            const std::uint32_t h = sample.scene + 0xC;
            if (*host(h + 0x1C) != 0) return false;
            if (get_float(get32(h + 0xC) + sample.last * 64 + 0x30) != x) return false;
            if (get_float(get32(h + 0x10) + sample.last * 64 + 0x30) != x) return false;
        }
        return get_float(transform4 + 0x30) == x && get_float(position4) == x;
    }
    for (std::uint32_t node = 1; node < nodes; ++node)
        if (get_float(local + node * 64 + 0x30) != x) return false;
    if (*host(hierarchy + 0x1C) != 0) return false;
    for (std::uint32_t node = 1; node < nodes; ++node)
        if (get_float(world + node * 64 + 0x30) != x) return false;
    return get_float(transform + 0x30) == x &&
           get_float(position) == x &&
           get_float(base + 0x30) == x &&
           get_float(second + 0x30) == 2.0f * x;
}

void set_local(ppu_context* ctx) {
    const std::uint32_t h = static_cast<std::uint32_t>(ctx->gpr[3]);
    const std::uint32_t node = static_cast<std::uint32_t>(ctx->gpr[4]);
    const std::uint8_t* source_bytes = host(static_cast<std::uint32_t>(ctx->gpr[5]));
    for (std::uint32_t i = 0; i < 64; ++i) vm_write8(get32(h + 0xC) + node * 64 + i, source_bytes[i]);
    vm_write8(h + 0x1C, 1);
}

// The wrapper of MS_UPDATE_PER_TICK: the plan of the frame before runs in one
// pass per tick.
void passes(const physics_clock::FramePlan& previous) {
    ppu_context ctx{};
    ctx.gpr[2] = toc;
    if (!previous.ticks) {
        // A plan without a tick goes back for the Havok entry, and the game
        // update runs once outside a pass.
        physics_clock::give_back(previous);
        (void)physics_clock::takePrevious();  // the Havok entry of the update runs no tick
        motorstorm_pose_sync(&ctx);
        motorstorm_pose_character_update(&ctx);
        motorstorm_pose_camera_update(&ctx);
        return;
    }
    for (unsigned t = 0; t < previous.ticks; ++t) {
        physics_clock::set_pass_tick(1.0f / 30.0f);
        update_per_tick::set_pass(t);
        (void)physics_clock::takePrevious();  // the Havok entry of the pass takes its tick
        havok(1);
        motorstorm_pose_sync(&ctx);
        motorstorm_pose_character_update(&ctx);
        motorstorm_pose_camera_update(&ctx);
    }
    update_per_tick::end_pass();
}

// One F line: k frame, t ticks, a alpha, then the x of the pose that each
// window sees (see the table above), r true pose, e evaluate calls, w0 the
// world of node 0 that the render sees.
void print_frame(int index, const physics_clock::FramePlan& plan) {
    std::printf("F k=%d t=%u a=%.6f", index, plan.ticks, physics_clock::clock().phase / 1000000.0);
    std::printf(" rx=%.6f cx=%.6f kx=%.6f cr=%.6f c2=%.6f", rendered, character_seen, camera_seen, character_rider,
                character_second);
    std::printf(" sx=%.6f tx=%.6f rtx=%.6f rpx=%.6f ktx=%.6f kpx=%.6f", rendered_position, character_transform,
                rendered_transform, rendered_position, camera_transform, camera_position);
    std::printf(" r=%d e=%d w0=%.6f\n", true_pose() ? 1 : 0, evaluate_calls, rendered_root);
}

void frame(std::int64_t wall_us, int index) {
    // The frame wrapper plans the ticks. In the order of the game, the Havok
    // entry takes the plan of the frame before and runs its ticks. Without
    // "late-", the entry runs the plan of the frame.
    const physics_clock::FramePlan plan = physics_clock::planFrame(wall_us, 1.0);
    if (inject_phase && index < 2) {
        physics_clock::Clock& clock = physics_clock::clock();
        clock.phase = clock.plan.phase = index ? -500000.0 : 1200000.0;
    }
    now_us += wall_us;
    if (per_tick) {
        passes(physics_clock::takePrevious());
    } else {
        if (late) {
            const physics_clock::FramePlan previous = physics_clock::takePrevious();
            if (previous.ticks) havok(previous.ticks);
        } else if (plan.ticks) {
            havok(plan.ticks);
        }
        ppu_context ctx{};
        ctx.gpr[2] = toc;
        motorstorm_pose_sync(&ctx);
        motorstorm_pose_character_update(&ctx);
        motorstorm_pose_camera_update(&ctx);
    }
    ppu_context ctx{};
    ctx.gpr[2] = toc;
    motorstorm_pose_evaluate(&ctx);
    motorstorm_pose_render(&ctx);
    print_frame(index, plan);
}

// A frame of the load of "late-load": the frame wrapper plans, the game
// update does not run, and Render runs alone. The windows that did not run
// print -1.
void render_only(std::int64_t wall_us, int index) {
    const physics_clock::FramePlan plan = physics_clock::planFrame(wall_us, 1.0);
    now_us += wall_us;
    character_seen = camera_seen = character_rider = character_second = character_transform = camera_transform =
        camera_position = -1.0f;
    ppu_context ctx{};
    ctx.gpr[2] = toc;
    motorstorm_pose_render(&ctx);
    print_frame(index, plan);
}

// The memory of the vehicle gets other data: the load of "late-load".
void reuse() {
    put_float(transform + 0x30, reused);
    put_float(position, reused);
    put_float(base + 0x30, reused);
    put_float(second + 0x30, reused);
}

} // namespace

// The stand-ins of the lifted guests.

std::uint8_t vm_read8(std::uint32_t address) { return *host(address); }
std::uint32_t vm_read32(std::uint32_t address) { return get32(address); }
void vm_write8(std::uint32_t address, std::uint8_t value) { *host(address) = value; }
std::int64_t motorstorm_pose_fixture_now_us() { return now_us; }
bool update_per_tick::on() { return true; }
extern "C" {
// The lifted tree defines this thread-local in ppu_recomp.cpp.
PPU_THREAD_LOCAL void (*g_trampoline_fn)(void*) = nullptr;
}

// Hierarchy::SetLocalToParent and Hierarchy::SetLocalToWorld: r3 = hierarchy,
// r4 = node, r5 = the source matrix. The write is 64 bytes at *(hierarchy +
// 0xC) + node * 64, then the flag is 1.
void game_original_pose_set_local_to_parent(ppu_context* ctx) { set_local(ctx); }
void game_original_pose_set_local_to_world(ppu_context* ctx) { set_local(ctx); }

// VehicleComponent::onMsgSyncTransforms: r3 = the component. The wheels with
// SetLocalToParent, then the chassis with SetLocalToWorld. The hierarchy is
// the object at scene + 0xC, with scene = *(vehicle + 0x314).
void game_original_pose_vehicle_sync(ppu_context* ctx) {
    const std::uint32_t self = static_cast<std::uint32_t>(ctx->gpr[3]);
    ctx->gpr[3] = get32(get32(self + 0x130) + 0x314) + 0xC;
    ctx->gpr[5] = source;
    put_matrix(source, static_cast<float>(tick));
    // "late-root": the node of the component takes the pose with a plain copy.
    if (root) {
        put_matrix(local, static_cast<float>(tick));
        *host(hierarchy + 0x1C) = 1;
    }
    const int s = live_sample(self);
    if (s < 0) {
        ctx->gpr[4] = 2;
        motorstorm_pose_set_local_to_parent(ctx);
        ctx->gpr[4] = 3;
        motorstorm_pose_set_local_to_parent(ctx);
    } else {
        for (unsigned k = samples[s].setters; k > 1; --k) {
            ctx->gpr[4] = samples[s].last - (k - 1);
            motorstorm_pose_set_local_to_parent(ctx);
        }
    }
    ctx->gpr[4] = s < 0 ? 1 : samples[s].last;
    motorstorm_pose_set_local_to_world(ctx);
}

// Character::UpdatePosition: r3 = self. 64 bytes at self + 0x10 and 64 bytes at
// self + 0x2D0.
void game_original_pose_rider_sync(ppu_context* ctx) {
    const std::uint32_t self = static_cast<std::uint32_t>(ctx->gpr[3]);
    put_matrix(self + 0x10, static_cast<float>(tick));
    put_matrix(self + 0x2D0, 2.0f * static_cast<float>(tick));
}

// MotorStormRender::SyncWorldTransforms. The live scenario syncs the two
// samples and no rider.
void game_original_pose_sync(ppu_context* ctx) {
    if (live) {
        for (const Sample& sample : samples) {
            ctx->gpr[3] = sample.component;
            motorstorm_pose_vehicle_sync(ctx);
        }
        return;
    }
    ctx->gpr[3] = component;
    motorstorm_pose_vehicle_sync(ctx);
    ctx->gpr[3] = rider;
    motorstorm_pose_rider_sync(ctx);
}

// CharacterSystem::Update reads the chassis node and the rider matrices.
void game_original_pose_character_update(ppu_context*) {
    character_seen = node_x(1);
    character_rider = get_float(base + 0x30);
    character_second = get_float(second + 0x30);
    character_transform = get_float(transform + 0x30);
}

// CameraSystem::Update reads the chassis node.
void game_original_pose_camera_update(ppu_context*) {
    camera_seen = node_x(1);
    camera_transform = get_float(transform + 0x30);
    camera_position = get_float(position);
}

// ModuleManager::EvaluateWorldTransforms. With the async job, the evaluation
// runs later.
void game_original_pose_evaluate(ppu_context*) {
    if (async_job) job_queued = 1;
    else evaluate();
}

// MotorStormRender::Render: the job ends before the render lists read the pose.
void game_original_pose_render(ppu_context*) {
    if (job_queued) {
        job_queued = 0;
        evaluate();
    }
    rendered = node_x(1);
    rendered_position = get_float(position);
    rendered_transform = get_float(transform + 0x30);
    rendered_root = get_float(world + 0x30);
}

// CharacterSystem::PrepareForRender: mode 3 only, see check_pose_presentation.py.
void game_original_pose_prepare_characters(ppu_context*) {}

// MotorStormRender::audioUpdate: see check_pose_presentation.py.
void func_00271168(ppu_context*) {}

// evo::sceneresources::Hierarchy::Evaluate 0x0085BEE0: r3 = the hierarchy.
void func_0085BEE0(ppu_context* ctx) {
    if (ctx->gpr[3] != hierarchy) {
        std::fprintf(stderr, "FIXTURE evaluate of %llx\n", static_cast<unsigned long long>(ctx->gpr[3]));
        std::abort();
    }
    if (*host(hierarchy + 0x1C)) {
        evaluate();
        ++evaluate_calls;
    }
}

int main(int argc, char** argv) {
    std::string scenario = argc > 1 ? argv[1] : "";
    const std::string job = argc > 2 ? argv[2] : "sync";
    if (job == "async") async_job = true;
    per_tick = scenario.rfind("tick-", 0) == 0;
    if (per_tick) scenario.erase(0, 5);
    late = scenario.rfind("late-", 0) == 0;
    if (late) scenario.erase(0, 5);
    root = scenario == "root";
    inject_phase = scenario == "clamp";
    const int mode = std::getenv("FIXTURE_MODE") ? std::atoi(std::getenv("FIXTURE_MODE")) : 0;
    if (scenario == "live") setup_live(mode);
    else setup(mode);
    try {
        int index = 0;
        const auto run = [&](int count, std::int64_t first, std::int64_t second) {
            for (int i = 0; i < count; ++i, ++index) frame(i % 2 ? second : first, index);
        };
        if (scenario == "sixty") {
            run(40, 16667, 16666);
        } else if (scenario == "thirty") {
            run(30, 33334, 33333);
        } else if (scenario == "hitch") {
            // The rule stays on through one long frame.
            run(20, 16667, 16666);
            frame(50000, index++);
            run(20, 16667, 16666);
        } else if (scenario == "mixed") {
            // The rule turns off at 30 presents per second, then on again.
            run(12, 16667, 16666);
            run(10, 33334, 33333);
            run(12, 16667, 16666);
        } else if (scenario == "twos") {
            // Two ticks per frame, an unfinished tick below zero.
            run(24, 66666, 66667);
        } else if (scenario == "threes") {
            // Three ticks per frame, no unfinished tick.
            run(8, 100000, 100000);
        } else if (scenario == "deck") {
            // 57500 us per present: the plan is 1, 2, 2, 2, as on a Steam Deck.
            run(30, 58000, 57000);
        } else if (scenario == "even") {
            // One microsecond of slack ends each tick; the unfinished tick is negative.
            run(8, 33333, 33333);
        } else if (scenario == "clamp") {
            // The written phases give the clamp above one and the clamp below zero.
            frame(33334, index++);
            frame(10000, index++);
            run(4, 33334, 33334);
        } else if (scenario == "burst") {
            // The rule of mode 1 is on at 60 presents per second; the long frame plans two ticks.
            run(10, 16667, 16666);
            frame(70000, index++);
            run(10, 16667, 16666);
        } else if (scenario == "root") {
            // The node of the component holds the pose; no setter writes it.
            run(16, 58000, 57000);
        } else if (scenario == "load") {
            // Six synced frames, six frames with Render alone, four synced frames.
            run(6, 58000, 57000);
            reuse();
            for (int i = 0; i < 6; ++i) render_only(i % 2 ? 57000 : 58000, index++);
            run(4, 58000, 57000);
        } else if (scenario == "live") {
            // One frame with the two live samples.
            frame(16667, index++);
        } else {
            std::fprintf(stderr, "FIXTURE unknown scenario %s\n", scenario.c_str());
            return 2;
        }
    } catch (const std::exception& error) {
        std::printf("X message=%s\n", error.what());
        return 0;
    }
    return 0;
}
