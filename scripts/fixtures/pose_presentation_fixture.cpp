// Fixture of scripts/check_pose_presentation.py: one bike, its rider and a chase
// camera, with the order of the game (issue 561).
//
// The stand-ins of the lifted guests are a small simulation. A tick moves the
// bike, the rider leans after it and the camera follows it on a spring; both
// read the pose that the module leaves in the guest memory. So a window around
// the character or the camera update changes the simulation, and the S field of
// a frame line shows it: it is a hash of the bytes that the simulation keeps.
//
// Output. T: one line per tick with the true values. F: one line per present
// with the shown values: b bike, w0..w2 the first axis of the wheel and l its
// length, r the scene root of the rider, q its base in the Render, n the first bone of the rider relative
// to its base, x the exhaust flame, c the camera, v the field of view, S the hash after the frame.
//
// The lifted Render leaves the audio update as a tail call with the render
// object in r3; the caller of the hook runs it. A frame with a tick runs it
// once, after the hook and on the true pose. A frame between two ticks runs none.
#include "ppu_recomp.h"

#include "physics_clock.h"
#include "update_per_tick.h"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <exception>
#include <string>

void func_00271168(ppu_context*);
void motorstorm_pose_sync(ppu_context*);
void motorstorm_pose_vehicle_sync(ppu_context*);
void motorstorm_pose_rider_sync(ppu_context*);
void motorstorm_pose_set_local_to_world(ppu_context*);
void motorstorm_pose_set_local_to_parent(ppu_context*);
void motorstorm_pose_character_update(ppu_context*);
void motorstorm_pose_camera_update(ppu_context*);
void motorstorm_pose_evaluate(ppu_context*);
void motorstorm_pose_prepare_characters(ppu_context*);
void motorstorm_pose_render(ppu_context*);

namespace {

constexpr std::uint32_t origin = 0x100000;
constexpr std::size_t extent = 0x40000;
constexpr std::uint32_t component = origin + 0x1000, vehicle = origin + 0x1300, scene = origin + 0x1400;
constexpr std::uint32_t tree = scene + 0xC, resource = origin + 0x1580;
constexpr std::uint32_t local = origin + 0x2400, world = origin + 0x2600;
constexpr std::uint32_t toc = origin + 0x30000 + 0x3320;
constexpr std::uint32_t owner = origin + 0x3080, table = origin + 0x6000, object = origin + 0x6200;
constexpr std::uint32_t evaluate_mode = origin + 0x3100;
constexpr std::uint32_t transform = origin + 0x8000, position = origin + 0x9500;
constexpr std::uint32_t rider = origin + 0x7000;  // the Character; its base is in place at + 0x10
constexpr std::uint32_t rider_scene = origin + 0x7600, rider_tree = rider_scene + 0xC;
constexpr std::uint32_t rider_resource = origin + 0x7680, rider_local = origin + 0x7700, rider_world = origin + 0x7800;
constexpr std::uint32_t bones = origin + 0x7900;
constexpr std::uint32_t characters = origin + 0x7A00, list = origin + 0x7A40;
constexpr std::uint32_t camera_system = origin + 0xA000, camera_cell = origin + 0xAB00, system_cell = origin + 0xAB04;
constexpr std::uint32_t camera_a = origin + 0xAC00, camera_b = origin + 0xAD00;
constexpr std::uint32_t source = origin + 0xB000;
// The flame manager: one flame, 2 m behind the bike, placed by the evaluate.
constexpr std::uint32_t flames_cell = origin + 0xB100, flames = origin + 0xB110, flame = origin + 0xB200 + 0xA0;
constexpr std::uint32_t flame_object = origin + 0xB400, flame_tree = flame_object + 0xC, flame_model = origin + 0xB480;
constexpr std::uint32_t flame_nodes = origin + 0xB4C0, flame_local = origin + 0xB500, flame_world = origin + 0xB600;
// Node 2 is a loose part of a wreck. It is relative to node 0, the bike.
constexpr std::uint32_t parents = origin + 0x2200;
// Node 3 is a part that broke off: its own parent, with node 0 as its old root
// in the table of the roots.
constexpr std::uint32_t roots = origin + 0x2220;
// Node 4 is a loose part that the game places from its rigid body, before the
// sync of the vehicle. Node 5 is a hub: on the bike, broken off, on the bike.
constexpr std::uint32_t nodes = 6, rider_nodes = 2, bone_count = 2;

std::uint8_t memory[extent];
int tick;
float lean, camera_x;       // the state of the rider and of the spring
bool stepped;               // the running update holds a tick
int cut_at = -1, swap_at = -1, respawn_at = -1, throw_at = -1;
int break_at = -1, mend_at = -1, stop_at = -1;  // of the hub, and of the body of node 4
float base_x;               // the base of the rider after its update
float offset;               // the respawn moves the bike by this much
std::int64_t now_us, start_us;
std::int64_t tick_work = 0;  // the wall time of a tick, before the evaluate of its frame
std::int64_t render_work[3] = {};  // of Render: in the frame of a tick, the frame after it, and the others
int since_tick = 0;         // frames
double time_rate = 1.0;
bool paused;                // the game updates the camera only
bool turning;               // the bike turns 0.3 rad in each tick

std::uint8_t* host(std::uint32_t address) {
    if (address < origin || address - origin >= extent) {
        std::fprintf(stderr, "FIXTURE bad address %08x\n", address);
        std::abort();
    }
    return memory + (address - origin);
}
void put32(std::uint32_t address, std::uint32_t value) {
    for (unsigned i = 0; i < 4; ++i) *host(address + i) = static_cast<std::uint8_t>(value >> (24 - 8 * i));
}
std::uint32_t get32(std::uint32_t address) {
    std::uint32_t value = 0;
    for (unsigned i = 0; i < 4; ++i) value = value << 8 | *host(address + i);
    return value;
}
void put(std::uint32_t address, float value) {
    std::uint32_t bits;
    std::memcpy(&bits, &value, 4);
    put32(address, bits);
}
float get(std::uint32_t address) {
    const std::uint32_t bits = get32(address);
    float value;
    std::memcpy(&value, &bits, 4);
    return value;
}
// A matrix with a turn about the x axis and the translation x, y.
void put_matrix(std::uint32_t address, float x, float y, float angle = 0.0f) {
    for (unsigned i = 0; i < 16; ++i) put(address + i * 4, i % 5 == 0 ? 1.0f : 0.0f);
    put(address + 0x14, std::cos(angle));
    put(address + 0x18, std::sin(angle));
    put(address + 0x24, -std::sin(angle));
    put(address + 0x28, std::cos(angle));
    put(address + 0x30, x);
    put(address + 0x34, y);
}
// The bike speeds up: 1 m in the first tick and 0.02 m more in each tick.
float bike() { return static_cast<float>(tick) + 0.01f * static_cast<float>(tick * tick) + offset; }
float wheel() { return 2.2f * static_cast<float>(tick); }  // more than a quarter turn in one tick
// The part rolls 0.1 m in each tick, 20 m beside the bike.
float part() { return 10.0f + 0.1f * static_cast<float>(tick); }
// The body of node 4 lies still for 3 ticks and then falls 0.4 m in each tick.
bool body_free() { return stop_at < 0 || tick < stop_at; }
float body() { return 5.0f + 0.4f * static_cast<float>(std::max(0, tick - 3)); }
float body_x() { return body_free() ? body() : bike() + 1.5f; }
// The hub is 0.7 m before the bike. It breaks off and rolls 0.1 m in each tick.
bool hub_free() { return break_at >= 0 && tick >= break_at && tick < mend_at; }
float hub() {
    if (!hub_free()) return bike() + 0.7f;
    const float last = static_cast<float>(break_at - 1);
    return last + 0.01f * last * last + 0.7f + 0.1f * static_cast<float>(tick - break_at + 1);
}
float bike_turn() { return turning ? 0.3f * static_cast<float>(tick) : 0.0f; }
std::uint32_t camera() { return get32(camera_cell); }

// to = a * b, with rows as vectors.
void put_product(std::uint32_t to, std::uint32_t a, std::uint32_t b) {
    float sum[16] = {};
    for (unsigned row = 0; row < 4; ++row)
        for (unsigned column = 0; column < 4; ++column)
            for (unsigned k = 0; k < 4; ++k)
                sum[row * 4 + column] += get(a + (row * 4 + k) * 4) * get(b + (k * 4 + column) * 4);
    for (unsigned i = 0; i < 16; ++i) put(to + i * 4, sum[i]);
}

std::uint64_t digest() {
    std::uint64_t hash = 1469598103934665603ull;
    const auto add = [&](std::uint32_t begin, std::uint32_t bytes) {
        for (std::uint32_t i = 0; i < bytes; ++i) hash = (hash ^ *host(begin + i)) * 1099511628211ull;
    };
    add(local, nodes * 64);
    // The world matrices of a dirty tree are out of date: the next evaluate makes them.
    if (!*host(tree + 0x1C)) add(world, nodes * 64);
    add(tree, 0x20);
    add(transform, 64);
    add(position, 16);
    add(rider, 0x320);
    add(rider_tree, 0x20);
    add(rider_local, rider_nodes * 64);
    add(rider_world, rider_nodes * 64);
    add(camera_system + 0x9E8, 4);
    add(camera_a, 0x60);
    add(camera_b, 0x60);
    put(source + 0x80, lean);
    put(source + 0x84, camera_x);
    add(source + 0x80, 8);
    return hash;
}

void update();

void setup() {
    put32(component + 0x130, vehicle);
    put32(component + 0xEC, 0x00F0C0FF);
    put32(component + 0x220, 0);
    put32(vehicle + 0x314, scene);
    put32(tree + 4, resource);
    put32(tree + 8, nodes);
    put32(tree + 0xC, local);
    put32(tree + 0x10, world);
    put32(tree + 0x18, parents);
    put32(tree + 0x14, roots);
    put32(parents + 12, 3);
    put_matrix(local + 256, 5.0f, 30.0f);
    put32(resource + 0x20, nodes);
    put32(toc - 0x1888, owner);
    put32(owner, table);
    put32(table + 0x14, object);
    put32(object + 4, transform - 0x12A0);
    put32(object + 8, position - 0xE0);
    put32(table + 0x8 + 0x38, 1);  // the state of the vehicle: flame 1, then none
    for (std::uint32_t k = 1; k < 4; ++k) put32(table + 0x8 + 0x38 + k * 4, ~0u);
    put32(toc - 0x3310, flames_cell);
    put32(flames_cell, flames);
    put32(flames + 0x18, flame - 0xA0);
    put32(flame + 8, flame_object);
    put32(flame_object, flame_model);
    put32(flame_model + 0x24, flame_nodes);
    put32(flame_nodes, 0);
    put32(flame_tree + 0xC, flame_local);
    put32(flame_tree + 0x10, flame_world);
    put32(toc + 0x4A40, evaluate_mode);
    put32(rider + 0x90, rider_scene);
    put32(rider + 0x68, bones);
    put32(rider + 0x70, bone_count);
    put32(rider_tree + 4, rider_resource);
    put32(rider_tree + 0xC, rider_local);
    put32(rider_tree + 0x10, rider_world);
    put32(rider_resource + 0x20, rider_nodes);
    put32(characters + 0x18, list);
    put32(characters + 0x1C, list + 4);
    put32(list, rider);
    put32(toc - 0x3040, camera_cell);
    put32(toc - 0x3320, system_cell);
    put32(system_cell, camera_system);
    put32(camera_cell, camera_a);
    put_matrix(rider_local + 64, 0.0f, 0.5f);
    camera_x = -5.0f;
    // The bike stands on the grid.
    paused = true;
    update();
    paused = false;
}

// One Havok tick.
void havok() {
    ++tick;
    if (tick == respawn_at) offset = 400.0f;
    put_matrix(transform, bike(), 0.0f);
    put(position, bike());
    stepped = true;
    now_us += tick_work;
}

// The evaluate on the SPUs takes the root of a node from the parents. The one
// of the PPU takes it from the table, and the topology flag makes the table.
void evaluate_tree(std::uint32_t h, std::uint32_t count, bool ppu = false) {
    if (*host(h + 0x1D)) {
        if (ppu && h == tree)
            for (std::uint32_t node = 0; node < count; ++node) put32(roots + node * 4, get32(parents + node * 4));
        *host(h + 0x1C) = 1;
        *host(h + 0x1D) = 0;
    }
    if (!*host(h + 0x1C)) return;
    const std::uint32_t from = get32(h + 0xC), to = get32(h + 0x10);
    for (std::uint32_t node = 0; node < count; ++node)
        for (unsigned i = 0; i < 64; ++i) *host(to + node * 64 + i) = *host(from + node * 64 + i);
    if (h == tree) {
        put_product(world + 128, local + 128, world);
        put_product(world + 256, local + 256, world);
        if (get32(parents + 20) != 5) put_product(world + 320, local + 320, world);
        for (std::uint32_t node = 3; ppu && node < 6; node += 2)
            if (get32(parents + node * 4) == node)
                for (unsigned i = 0x30; i < 0x3C; ++i)
                    *host(world + node * 64 + i) = *host(local + get32(roots + node * 4) * 64 + i);
    }
    *host(h + 0x1C) = 0;
}

void set_local(ppu_context* ctx) {
    const auto h = static_cast<std::uint32_t>(ctx->gpr[3]), node = static_cast<std::uint32_t>(ctx->gpr[4]);
    for (unsigned i = 0; i < 64; ++i)
        *host(get32(h + 0xC) + node * 64 + i) = *host(static_cast<std::uint32_t>(ctx->gpr[5]) + i);
    *host(h + 0x1C) = 1;
}

void update() {
    ppu_context ctx{};
    ctx.gpr[2] = toc;
    motorstorm_pose_sync(&ctx);
    motorstorm_pose_character_update(&ctx);
    motorstorm_pose_camera_update(&ctx);
    motorstorm_pose_evaluate(&ctx);
    // VehicleComponent::ResetDamage between the evaluate and the Render: the part
    // is on the bike again. Nothing writes this place a second time.
    if (stepped && tick + 1 == stop_at) {
        put_matrix(local + 256, 1.5f, 0.0f);
        *host(tree + 0x1C) = 1;
    }
    if (stepped)
        std::printf("T k=%d b=%.6f r=%.6f n=%.6f c=%.6f v=%.6f p=%.6f g=%.6f h=%.6f\n", tick, bike(), get(rider + 0x40),
                    lean - get(rider + 0x40), camera_x, get(camera()), part(), body_x(), hub());
    stepped = false;
}

constexpr std::uint32_t render_object = 0x7700u;
bool rendering = false;
unsigned audio_calls = 0;

void render(int index, const physics_clock::FramePlan& plan, std::int64_t wall) {
    ppu_context ctx{};
    ctx.gpr[2] = toc;
    const bool between = update_per_tick::between_ticks();
    const std::int64_t blend = now_us;
    rendering = true;
    motorstorm_pose_render(&ctx);
    rendering = false;
    audio_calls = 0;
    if (g_trampoline_fn) {
        void (*next)(void*) = g_trampoline_fn;
        g_trampoline_fn = nullptr;
        next(&ctx);
    }
    if (audio_calls != (between ? 0u : 1u))
        std::fprintf(stderr, "FIXTURE %u audio updates in frame %d\n", audio_calls, index);
    std::printf(" S=%016llx k=%d t=%u a=%.6f i=%d u=%lld w=%lld z=%lld\n", static_cast<unsigned long long>(digest()), tick, plan.ticks,
                physics_clock::clock().phase / 1000000.0, index, static_cast<long long>(wall),
                static_cast<long long>(blend), static_cast<long long>(now_us));
}

// A plan without a tick: the lifted update runs the camera and no other system.
void frame(std::int64_t wall, int index) {
    const physics_clock::FramePlan plan = physics_clock::planFrame(wall, time_rate);
    now_us = start_us += wall;
    const physics_clock::FramePlan previous = physics_clock::takePrevious();
    since_tick = previous.ticks ? 0 : since_tick + 1;
    update_per_tick::set_between(!paused && !previous.ticks);
    if (paused || !previous.ticks) {
        ppu_context ctx{};
        ctx.gpr[2] = toc;
        motorstorm_pose_camera_update(&ctx);
    } else {
        for (unsigned t = 0; t < previous.ticks; ++t) {
            update_per_tick::set_pass(t);
            havok();
            update();
        }
        update_per_tick::end_pass();
    }
    // The evaluate alone places the flame: a Render leaves its bytes.
    std::uint8_t before[128];
    std::memcpy(before, host(flame_local), 64);
    std::memcpy(before + 64, host(flame_world), 64);
    render(index, plan, wall);
    if (std::memcmp(before, host(flame_local), 64) || std::memcmp(before + 64, host(flame_world), 64))
        std::fprintf(stderr, "FIXTURE the Render of frame %d moved the flame\n", index);
}

} // namespace

std::uint8_t vm_read8(std::uint32_t address) { return *host(address); }
std::uint32_t vm_read32(std::uint32_t address) { return get32(address); }
void vm_write8(std::uint32_t address, std::uint8_t value) { *host(address) = value; }
std::int64_t motorstorm_pose_fixture_now_us() { return now_us; }
bool update_per_tick::on() { return !std::getenv("FIXTURE_UPDATE_OFF"); }
extern "C" {
PPU_THREAD_LOCAL void (*g_trampoline_fn)(void*) = nullptr;
}

void game_original_pose_set_local_to_parent(ppu_context* ctx) { set_local(ctx); }
void game_original_pose_set_local_to_world(ppu_context* ctx) { set_local(ctx); }

// The node of the component by a plain copy, the wheel by its setter.
void game_original_pose_vehicle_sync(ppu_context* ctx) {
    put_matrix(local, bike(), 0.0f, bike_turn());
    *host(tree + 0x1C) = 1;
    put_matrix(source, 0.0f, 0.3f, wheel());
    ctx->gpr[3] = tree;
    ctx->gpr[4] = 1;
    ctx->gpr[5] = source;
    motorstorm_pose_set_local_to_parent(ctx);
    // SetLocalToWorld of the part: its world matrix times the inverse of the bike.
    put_matrix(source + 0x40, part(), 20.0f, 0.5f);
    put_matrix(source + 0xC0, 0.0f, 0.0f, -bike_turn());
    put(source + 0xC0 + 0x30, -bike());
    put_product(source, source + 0x40, source + 0xC0);
    ctx->gpr[3] = tree;
    ctx->gpr[4] = 2;
    ctx->gpr[5] = source;
    motorstorm_pose_set_local_to_world(ctx);
    // The hub: SetLocalToParent on the bike. Hierarchy::Disconnect makes it its
    // own root, and SetLocalToWorld gives it its place in the world.
    if (get32(parents + 20) != (hub_free() ? 5u : 0u)) {
        put32(parents + 20, hub_free() ? 5 : 0);
        *host(tree + 0x1D) = 1;
    }
    put_matrix(source + 0x140, hub_free() ? hub() : 0.7f, 0.0f);
    ctx->gpr[3] = tree;
    ctx->gpr[4] = 5;
    ctx->gpr[5] = source + 0x140;
    if (hub_free()) motorstorm_pose_set_local_to_world(ctx);
    else motorstorm_pose_set_local_to_parent(ctx);
    // The part that broke off: its place in the world.
    ctx->gpr[3] = tree;
    ctx->gpr[4] = 3;
    ctx->gpr[5] = source + 0x40;
    motorstorm_pose_set_local_to_world(ctx);
}

// Character::UpdatePosition writes the base in place.
void game_original_pose_rider_sync(ppu_context* ctx) {
    const auto self = static_cast<std::uint32_t>(ctx->gpr[3]);
    put_matrix(self + 0x10, bike(), 1.0f);
    put_matrix(self + 0x2D0, bike(), 2.0f);
}

// SceneObjectList::RigidBodyTransformsSet: SetLocalToWorld of each free body.
void place_bodies(ppu_context* ctx) {
    put_matrix(local, bike(), 0.0f, bike_turn());
    if (!body_free()) return;
    put_matrix(source + 0x1C0, body(), 30.0f, 0.5f);
    put_matrix(source + 0x200, 0.0f, 0.0f, -bike_turn());
    put(source + 0x200 + 0x30, -bike());
    put_product(source + 0x180, source + 0x1C0, source + 0x200);
    ctx->gpr[3] = tree;
    ctx->gpr[4] = 4;
    ctx->gpr[5] = source + 0x180;
    motorstorm_pose_set_local_to_world(ctx);
}

void game_original_pose_sync(ppu_context* ctx) {
    place_bodies(ctx);
    ctx->gpr[3] = component;
    motorstorm_pose_vehicle_sync(ctx);
    ctx->gpr[3] = rider;
    motorstorm_pose_rider_sync(ctx);
}

// The rider leans after its base, then SetSceneObjectTransforms: the root of
// the scene object takes the base.
void game_original_pose_character_update(ppu_context* ctx) {
    // A thrown rider: the sync wrote the base on the bike, and the ragdoll holds
    // it behind the bike.
    if (throw_at >= 0 && tick >= throw_at)
        put_matrix(rider + 0x10, bike() - 0.4f * static_cast<float>(tick - throw_at + 1), 1.0f);
    base_x = get(rider + 0x40);
    if (stepped) lean += 0.5f * (base_x - lean);
    ctx->gpr[3] = rider_tree;
    ctx->gpr[4] = 0;
    ctx->gpr[5] = rider + 0x10;
    set_local(ctx);
}

// The spring follows the state transform of the bike. HasCut: bit 0 is the
// cut, and the next update after a read (bit 1) clears both.
void game_original_pose_camera_update(ppu_context*) {
    if (get32(camera_system + 0x9E8) & 2u) put32(camera_system + 0x9E8, 0);
    if (stepped) {
        camera_x += 0.3f * (get(transform + 0x30) - 5.0f - camera_x);
        if (tick == cut_at || tick == respawn_at) {
            camera_x = get(transform + 0x30) - 2.0f;
            put32(camera_system + 0x9E8, 1);
        }
        if (tick == swap_at) {
            camera_x = get(transform + 0x30) - 2.5f;  // below the limit of a far step
            put32(camera_cell, camera_b);
        }
    } else if (!paused) {
        camera_x += 0.01f;  // the spring of a frame without a tick
    }
    put(camera(), 1.0f + 0.01f * static_cast<float>(tick));
    put_matrix(camera() + 0x10, camera_x, 2.0f);
}

void game_original_pose_evaluate(ppu_context*) {
    evaluate_tree(tree, nodes);
    evaluate_tree(rider_tree, rider_nodes);
    put_matrix(flame_local, get(world + 0x30) - 2.0f, 0.4f);
    *host(flame_tree + 0x1C) = 1;
    evaluate_tree(flame_tree, 1);
}

// UpdateShaderMatrices: the bones relative to the base.
void game_original_pose_prepare_characters(ppu_context*) {
    for (std::uint32_t bone = 0; bone < bone_count; ++bone)
        put_matrix(bones + bone * 64, lean - base_x, static_cast<float>(bone));
}

void game_original_pose_render(ppu_context* ctx) {
    now_us += render_work[since_tick < 2 ? since_tick : 2];
    std::uint32_t flags = get32(camera_system + 0x9E8);
    if (flags & 1u) put32(camera_system + 0x9E8, flags | 2u);
    const float view = get(camera() + 0x40), fov = get(camera());
    ctx->gpr[3] = characters;
    motorstorm_pose_prepare_characters(ctx);
    const float y = get(world + 64 + 0x14), z = get(world + 64 + 0x18);
    std::printf("F b=%.6f w=%.6f,%.6f l=%.6f r=%.6f q=%.6f n=%.6f x=%.6f c=%.6f v=%.6f p=%.6f o=%.6f,%.6f e=%.6f,%.6f g=%.6f,%.6f h=%.6f", get(world + 0x30), y, z,
                std::sqrt(y * y + z * z), get(rider_world + 0x30), get(rider + 0x40), get(bones + 64 + 0x30), get(flame_world + 0x30), view, fov,
                get(world + 128 + 0x30), get(world + 128 + 0x34), get(world + 128 + 0x38),
                get(world + 192 + 0x30), get(world + 192 + 0x34), get(world + 256 + 0x30), get(world + 256 + 0x34),
                get(world + 320 + 0x30));
    ctx->gpr[3] = render_object;
    g_trampoline_fn = reinterpret_cast<void (*)(void*)>(func_00271168);
}

// MotorStormRender::audioUpdate.
void func_00271168(ppu_context* ctx) {
    ++audio_calls;
    if (rendering) std::fprintf(stderr, "FIXTURE the audio update ran inside the hook\n");
    if (ctx->gpr[3] != render_object)
        std::fprintf(stderr, "FIXTURE audio update of %08x\n", static_cast<unsigned>(ctx->gpr[3]));
}

void func_0085BEE0(ppu_context* ctx) {
    const auto h = static_cast<std::uint32_t>(ctx->gpr[3]);
    if (h != tree && h != rider_tree && h != flame_tree) {
        std::fprintf(stderr, "FIXTURE evaluate of %08x\n", h);
        std::abort();
    }
    evaluate_tree(h, h == flame_tree ? 1 : h == tree ? nodes : rider_nodes, true);
}

int main(int argc, char** argv) {
    const std::string scenario = argc > 1 ? argv[1] : "";
    try {
        setup();
        int index = 0;
        const auto run = [&](int count, std::int64_t first, std::int64_t second) {
            for (int i = 0; i < count; ++i, ++index) frame(i % 2 ? second : first, index);
        };
        if (scenario == "fast") {
            run(120, 5714, 5715);  // 175 presents per second: 0 or 1 tick
        } else if (scenario == "sixty") {
            run(60, 16667, 16666);
        } else if (scenario == "deck") {
            run(30, 58000, 57000);  // 1 or 2 ticks
        } else if (scenario == "threes") {
            run(12, 95000, 98000);  // 2 or 3 ticks
        } else if (scenario == "uneven") {
            for (const int wall : {7000, 31000, 9000, 52000, 6000, 6000, 6000, 101000, 12000, 40000, 6000, 23000, 8000, 34000})
                frame(wall, index++);
        } else if (scenario == "cut" || scenario == "swap" || scenario == "respawn" || scenario == "thrown") {
            (scenario == "cut" ? cut_at : scenario == "swap" ? swap_at : scenario == "thrown" ? throw_at : respawn_at) = 9;
            run(90, 5714, 5715);
            run(10, 58000, 57000);
        } else if (scenario == "wreck") {
            turning = true;
            break_at = 6;
            mend_at = 9;
            stop_at = 13;
            run(90, 5714, 5715);
            run(10, 58000, 57000);
        } else if (scenario == "again") {
            // Render without the game update, twice: the live pose and no write.
            run(12, 16667, 16666);
            for (int i = 0; i < 2; ++i, ++index) {
                const physics_clock::FramePlan plan = physics_clock::planFrame(16667, 1.0);
                now_us = start_us += 16667;
                render(index, plan, 16667);
            }
            run(12, 16667, 16666);
        } else if (scenario == "paced") {
            // As in the game: a frame with a tick takes twice the time, and the
            // tick is in its first half. The clock gets that time one frame later.
            // The Render after a tick takes longer. The middle runs in slow motion.
            tick_work = 6000;
            render_work[0] = 3000;
            render_work[1] = 5000;
            render_work[2] = 2000;
            for (int last = 0; index < 240; ++index) {
                time_rate = index >= 100 && index < 160 ? 0.3 : 1.0;
                const int now = tick;
                frame(now != last ? 12000 : 6000, index);
                last = now;
            }
        } else if (scenario == "pause") {
            run(30, 5714, 5715);
            paused = true;
            run(8, 5714, 5715);
            paused = false;
            run(30, 5714, 5715);
        } else {
            std::fprintf(stderr, "FIXTURE unknown scenario %s\n", scenario.c_str());
            return 2;
        }
    } catch (const std::exception& error) {
        std::printf("X message=%s\n", error.what());
    }
    return 0;
}
