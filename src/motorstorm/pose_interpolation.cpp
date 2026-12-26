// Render pose interpolation between the last two physics ticks (issue 333, fix A).
//
// Fix B runs Havok in whole 30 Hz ticks. A frame without a tick shows the pose
// of the last tick again. This module shows lerp(P0, P1, a) in the render
// consumers instead. P0 and P1 are the poses of the last two ticks and
// a = (alpha + span - 1) / span. Each window applies the pose before the lifted
// consumer and restores the live bytes after it, so the game state keeps the
// true pose.
//
// Modes. MS_POSE_INTERPOLATION=1 blends by a rule of the plans: two plans
// without a tick in the last four plans and a mean plan interval below 25 ms.
// The rule stays off at 30 presents per second and below. Mode 2 blends at
// every present that holds a pair, so it serves a Steam Deck at 17 to 25
// presents per second with 1.5 to 1.7 ticks in a frame. There the true pose
// takes a double step at each second or third present.
//
// Mode 2 and the plan of the frame before. The Havok entry of a frame runs
// the plan of the frame before (advancePlannedWorld in vehicle_step_log.cpp
// with physics_clock::takePrevious). At a present, P1 is the pose after the
// ticks of that plan.
// The phase of the plan of the frame is one plan ahead of the pose: mode 2
// takes alpha from the plan whose ticks ran. With the pose x = tick, the
// blend is the clock of that plan less one tick, K - 1 + alpha, where K is
// the count of the ticks that ran. It moves on with the wall time at each
// present, with or without a tick in the frame. It lags the true pose P1 by
// 0 to one tick. P0 goes to P1 at the end of a frame whose entry ran a tick,
// not at the end of a frame whose plan holds a tick: the plan of a frame
// runs in the next frame. With MS_TICK_PATTERN the plan clock has no
// unfinished tick: alpha stays 0 and the blend shows the tick before the
// last tick.
//
// A frame without a sync. The pairs belong to the frame of their sync. The
// end of MotorStormRender::Render ends the frame: a later Render without a
// sync shows the live bytes and writes none. The load of a race runs Render
// without the game update, and the memory of the vehicles of the menu gets
// other data there (run 982: the state transform held the float 177265920,
// and the guest left with sys_process_exit).
//
// The node of the component. In a race the local matrix of the node at
// VehicleComponent + 0x220 holds the pose of the vehicle, and the nodes of
// the chassis and of the wheels stay at their place below it. The two
// setters do not write that node, so the arm of a vehicle adds it as a
// member with kind 3. Its pair comes from the sync, as the pair of each
// member.
//
// MS_UPDATE_PER_TICK (update_per_tick.h). The wrapper runs the game update
// once per tick of the plan of the frame before. The first pass of a frame
// keys the plan as the entry of a frame does. A later pass keeps the plan,
// the weight and P0 of the frame, and P1 takes the pose of its tick: the
// present shows lerp(P0, P1, a) between the pose before the first tick of
// the frame and the pose after its last tick.
//
// Members. H: the nodes of a vehicle hierarchy that the pose sync writes with
// Hierarchy::SetLocalToWorld 0x0085CB10 or Hierarchy::SetLocalToParent
// 0x0085BCA0 (64 bytes at *(hierarchy + 0xC) + node * 64). The hierarchy is the
// object at scene + 0xC, with scene = *(vehicle + 0x314). S: the transform
// and the position of the vehicle state block of the slot vehicle ID -
// 0x00F0C0FF. R: the two base matrices of a
// rider. The table of the guest proof of each field is in docs/NATIVE_GAME.md.
// The window of ModuleManager::EvaluateWorldTransforms keeps H until the
// end of MotorStormRender::Render: the evaluate job reads the local matrices.
// The final restore writes the true local matrices and calls the lifted
// Hierarchy::Evaluate once per hierarchy, so the world matrices hold the true
// pose again.
//
// Switches. MS_POSE_INTERPOLATION=1 turns mode 1 on and =2 mode 2. Both need
// MS_FRAME_TICKS=1 with MS_PHYSICS_HZ=30. MS_POSE_INTERPOLATION_LOG=1 prints one
// [pose] line per vehicle and present, with or without the interpolation, and
// the [pose-facts] lines of step 1. The default of both is 0.
// MS_POSE_INTERPOLATION_LOG=1 also prints one [pose-nodes] line per present for
// the vehicle of slot 0: the live root matrices, the member world matrices and
// the count of the evaluate windows (task 3).
// MS_POSE_INTERPOLATION_DEBUG=1 adds the [pose-debug] lines: the guest values
// that the guards of the vehicle sync read, the members with the call site of
// their setter, and the node entries of the component. Its default is 0.
// Facts of the lifted bodies: temp/issue333/producer/fixa/facts_impl.md.

#include "character_tick.h"
#include "ppu_recomp.h"
#include "physics_clock.h"
#include "main_split.h"
#include "update_per_tick.h"

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <stdexcept>

// The nine lifted guests. The generator renames each definition.
void game_original_pose_sync(ppu_context*);
void game_original_pose_vehicle_sync(ppu_context*);
void game_original_pose_rider_sync(ppu_context*);
void game_original_pose_set_local_to_world(ppu_context*);
void game_original_pose_set_local_to_parent(ppu_context*);
void game_original_pose_character_update(ppu_context*);
void game_original_pose_camera_update(ppu_context*);
void game_original_pose_evaluate(ppu_context*);
void game_original_pose_render(ppu_context*);
// evo::sceneresources::Hierarchy::Evaluate 0x0085BEE0 (unit 004).
void func_0085BEE0(ppu_context* ctx);
extern "C" PPU_THREAD_LOCAL void (*g_trampoline_fn)(void*);

#ifdef MOTORSTORM_POSE_FIXTURE
// Clock of the fixture of scripts/check_pose_interpolation.py.
std::int64_t motorstorm_pose_fixture_now_us();
#endif

namespace {

constexpr unsigned max_vehicles = 16;
constexpr unsigned max_members = 64;      // nodes of one vehicle hierarchy
constexpr unsigned max_riders = 16;
constexpr unsigned matrix_floats = 16;
constexpr std::uint32_t matrix_bytes = matrix_floats * 4;
constexpr std::uint32_t vector_bytes = 4 * 4;

// Guest layout of the lifted bodies.
constexpr std::uint32_t component_vehicle = 0x130;
constexpr std::uint32_t component_vehicle_id = 0xEC;  // int32_t vehicle ID = base + slot
constexpr std::uint32_t vehicle_id_base = 0x00F0C0FF;
constexpr std::uint32_t component_node = 0x220;
// VehicleComponent::onMsgSyncTransforms 0x003304E8 reads the nodes that its
// setters write from two fields of the component. Entry i is at + 0x170 +
// i * 0x18: its node at + 0 and its kind byte at - 4 (0: SetLocalToParent of a
// wheel, not 0: SetLocalToWorld). The count is at + 0x11C. The four
// attachment nodes are the words at + 0x1C8 (SetLocalToWorld).
constexpr std::uint32_t component_entry_count = 0x11C;
constexpr std::uint32_t component_entries = 0x170;
constexpr std::uint32_t entry_stride = 0x18;
constexpr std::int32_t entry_kind = -4;
constexpr std::uint32_t component_attach_nodes = 0x1C8;
constexpr unsigned attach_count = 4;
constexpr std::uint32_t vehicle_hierarchy = 0x314;   // the scene object of the vehicle
constexpr std::uint32_t scene_hierarchy = 0xC;       // its Hierarchy is embedded at + 0xC
constexpr std::uint32_t hierarchy_local = 0xC;
constexpr std::uint32_t hierarchy_resource = 0x4;
constexpr std::uint32_t hierarchy_world = 0x10;
constexpr std::uint32_t hierarchy_flag = 0x1C;
constexpr std::uint32_t resource_node_count = 0x20;
// GameVehicleSystem::GetState 0x0064DFDC returns an address. It loads no word:
// state = (uint32)(this + ID * 0x58 - 0x52C257A0) with this = *(*(TOC -
// 0x1888)) and the full vehicle ID. For ID = 0x00F0C0FF + slot, ID * 0x58 -
// 0x52C257A0 is 0x8 + slot * 0x58: the state is the slot record + 8, and the
// slot records start at this.
// GetPosition 0x0064EF58 and GetTransform 0x00652154 use the slot record. Both
// read the action at + 0x14. GetTransform copies 64 bytes from
// *(action + 4) + 0x12A0. GetPosition copies 16 bytes from
// *(action + 8) + 0xB0 + 0x30.
constexpr std::uint32_t state_stride = 0x58;
constexpr std::int32_t state_bias = -0x52C257A0;
constexpr std::uint32_t state_object = 0xC;  // the action at slot record + 0x14
constexpr std::uint32_t object_transform = 0x4;
constexpr std::uint32_t transform_offset = 0x12A0;
constexpr std::uint32_t object_position = 0x8;
constexpr std::uint32_t position_offset = 0xE0;
constexpr std::uint32_t toc_vehicle_owner = 0x1888;  // *(TOC - 0x1888) -> owner; *owner = system
constexpr std::uint32_t toc_evaluate_mode = 0x4A40;
constexpr std::uint32_t rider_base = 0x10;
constexpr std::uint32_t rider_second = 0x2D0;
constexpr std::uint32_t world_translation = 0x30;

constexpr unsigned kind_world = 1;   // Hierarchy::SetLocalToWorld
constexpr unsigned kind_parent = 2;  // Hierarchy::SetLocalToParent
constexpr unsigned kind_component = 3;  // the node at VehicleComponent + 0x220, added by the arm

// Activity rule. The rule turns on with two plans without a tick in the last
// four plans and a mean plan interval below fast_us. It turns off after eight
// plans with a tick, or with a mean plan interval of slow_us or more. So the
// rule stays off at 30 presents per second and below.
constexpr unsigned history_plans = 8;
constexpr unsigned rate_plans = 4;
constexpr unsigned zero_plans_needed = 2;
constexpr std::int64_t fast_us = 25000;
constexpr std::int64_t slow_us = 30000;
constexpr unsigned fact_syncs_first = 4;    // facts lines of the first syncs with a member
constexpr unsigned fact_syncs_every = 300;  // then one facts line each 300 syncs

// Window bits of the [pose] line.
constexpr unsigned character_bit = 1;
constexpr unsigned camera_bit = 2;
constexpr unsigned evaluate_bit = 4;
constexpr unsigned render_bit = 8;

// The evaluate windows and the character update windows of all threads. A
// window counts as done when its lifted guest returned.
std::atomic<std::uint64_t> evaluate_started{0}, evaluate_done{0};
std::atomic<std::uint64_t> character_started{0}, character_done{0};

std::int64_t steady_us() {
#ifdef MOTORSTORM_POSE_FIXTURE
    return motorstorm_pose_fixture_now_us();
#else
    return std::chrono::duration_cast<std::chrono::microseconds>(
        std::chrono::steady_clock::now().time_since_epoch()).count();
#endif
}

// `message` names the switch: "MS_... must be 0 or 1".
bool switch_value(const char* name, const char* message) {
    const char* text = std::getenv(name);
    if (!text || !std::strcmp(text, "0")) return false;
    if (std::strcmp(text, "1")) throw std::runtime_error(message);
    return true;
}

// The mode of MS_POSE_INTERPOLATION: 0 is off, 1 is the rule of the plans, 2
// blends at every present with a pair. Another value than 0, 1 or 2 throws.
unsigned mode() {
    static const unsigned value = [] {
        const char* text = std::getenv("MS_POSE_INTERPOLATION");
        if (!text || !std::strcmp(text, "0")) return 0u;
        if (std::strcmp(text, "1") && std::strcmp(text, "2"))
            throw std::runtime_error("MS_POSE_INTERPOLATION must be 0, 1 or 2");
        if (!physics_clock::wholeTickFrames())
            throw std::runtime_error("MS_POSE_INTERPOLATION requires MS_FRAME_TICKS=1 with MS_PHYSICS_HZ=30");
        return static_cast<unsigned>(text[0] - '0');
    }();
    return value;
}

bool logging() {
    static const bool value = switch_value("MS_POSE_INTERPOLATION_LOG", "MS_POSE_INTERPOLATION_LOG must be 0 or 1");
    return value;
}

bool debugging() {
    static const bool value = switch_value("MS_POSE_INTERPOLATION_DEBUG", "MS_POSE_INTERPOLATION_DEBUG must be 0 or 1");
    return value;
}

// With the log on and the interpolation off, the module tracks the members and
// prints the true pose. It writes no guest byte.
bool tracking() {
    return mode() != 0 || logging();
}

struct Matrix {
    float v[matrix_floats];
};

struct Member {
    std::uint32_t hierarchy = 0;
    std::uint32_t node = 0;
    unsigned kind = 0;    // the first setter that wrote the node
    std::uint32_t site = 0;  // the return address of the first setter (debug)
    bool has_p1 = false;  // p1 holds the pose of the last tick
    bool has_p0 = false;  // p0 holds the pose of the tick before
    Matrix p0{}, p1{};
};

struct Vehicle {
    std::uint32_t component = 0, index = 0, hierarchy = 0, object = 0;
    bool seen = false;
    bool has_p1 = false, has_p0 = false;
    Matrix transform_p0{}, transform_p1{};
    float position_p0[4]{}, position_p1[4]{};
    unsigned members = 0, dropped = 0;
    Member member[max_members];
};

struct Rider {
    std::uint32_t self = 0;
    bool seen = false;
    bool base = false;    // *(self + 0x10) is not 0
    bool has_p1 = false, has_p0 = false;
    Matrix base_p0{}, base_p1{}, second_p0{}, second_p1{};
};

struct SavedMatrix {
    std::uint32_t address;
    std::uint8_t bytes[matrix_bytes];
};

struct SavedVector {
    std::uint32_t address;
    std::uint8_t bytes[vector_bytes];
};

struct SavedFlag {
    std::uint32_t hierarchy;
    std::uint8_t flag;
};

// State block and rider bytes of one window. The end of the window restores them.
struct Scratch {
    unsigned matrices = 0, vectors = 0, written = 0;
    SavedMatrix matrix[max_vehicles + max_riders * 2];
    SavedVector vector[max_vehicles];

    void clear() { matrices = vectors = written = 0; }
};

// Hierarchy bytes of one window.
struct HierarchyScratch {
    unsigned matrices = 0, flags = 0, written = 0;
    SavedMatrix matrix[max_vehicles * max_members];
    SavedFlag flag[max_vehicles];

    void clear() { matrices = flags = written = 0; }
};

struct State {
    std::uint64_t syncs = 0, renders = 0;
    unsigned history[history_plans] = {};
    std::int64_t interval[rate_plans] = {};
    std::int64_t last_sync_us = 0, present_us = 0;
    unsigned plans = 0, intervals = 0, fact_syncs = 0;
    bool rule_active = false, frame_active = false;
    bool hierarchy_pending = false, facts_header = false;
    unsigned frame_ticks = 0, span = 1;
    // Mode 2. `ran_ticks` is the count of the ticks that the Havok entry of
    // the frame ran. `blend_phase` is the unfinished tick of the plan whose
    // ticks it ran: the plan of the previous sync. `previous_ticks` and
    // `previous_phase` become the plan of this sync at the next sync.
    unsigned ran_ticks = 0, previous_ticks = 0;
    double blend_phase = 0, previous_phase = 0;
    // True in a pass after the first of MS_UPDATE_PER_TICK: the sync of the
    // pass moves no p1 to p0 and keys no plan.
    bool later_pass = false;
    unsigned window_bits = 0, last_written = 0;
    unsigned vehicles = 0, riders = 0, vehicle_dropped = 0, rider_dropped = 0;
    unsigned evaluate_calls = 0;
    std::uint64_t evaluate_mark = 0;  // evaluate_done at the previous [pose-nodes] line
    std::uint32_t restore_us_last = 0, restore_us_max = 0;
    // The guest values that the guards of the last vehicle sync read (debug).
    std::uint64_t debug_calls = 0;
    unsigned debug_reason = 0, debug_index = 0, debug_setters = 0, debug_mismatch = 0;
    unsigned debug_no_resource = 0, debug_bad_node = 0, debug_last_node = 0;
    bool debug_in_sync = false;
    std::uint32_t debug_toc = 0, debug_component = 0, debug_vehicle = 0, debug_scene = 0;
    std::uint32_t debug_hierarchy = 0, debug_system = 0, debug_state = 0, debug_object = 0;
    std::uint32_t debug_last_hierarchy = 0;
    std::uint32_t debug_site = 0;
    Vehicle vehicle[max_vehicles];
    Rider rider[max_riders];
    Vehicle* armed = nullptr;
    Scratch state{};
    // The hierarchy bytes of the window that runs, and the bytes that an
    // evaluate window keeps until the final restore.
    HierarchyScratch hierarchy{}, held{};
    HierarchyScratch* live = &hierarchy;
    HierarchyScratch* keep = &held;
};

// All bindings run on the game thread. The record hooks read `armed` of their
// own thread only, so a setter on another thread changes nothing.
State& state() {
    static thread_local State value;
    return value;
}

// The generated header declares vm_read8 and vm_write8 only.
void copy_from_guest(void* host, std::uint32_t address, std::size_t count) {
    std::uint8_t* bytes = static_cast<std::uint8_t*>(host);
    for (std::size_t i = 0; i < count; ++i) bytes[i] = vm_read8(address + static_cast<std::uint32_t>(i));
}

void copy_to_guest(std::uint32_t address, const void* host, std::size_t count) {
    const std::uint8_t* bytes = static_cast<const std::uint8_t*>(host);
    for (std::size_t i = 0; i < count; ++i) vm_write8(address + static_cast<std::uint32_t>(i), bytes[i]);
}

std::uint32_t swap32(std::uint32_t v) {
    return (v << 24) | ((v & 0xFF00u) << 8) | ((v >> 8) & 0xFF00u) | (v >> 24);
}

// Guest floats are big-endian words.
void read_floats(std::uint32_t address, unsigned count, float* out) {
    std::uint32_t words[matrix_floats];
    copy_from_guest(words, address, count * sizeof words[0]);
    for (unsigned i = 0; i < count; ++i) {
        const std::uint32_t host = swap32(words[i]);
        std::memcpy(&out[i], &host, sizeof host);
    }
}

void write_floats(std::uint32_t address, unsigned count, const float* in) {
    std::uint32_t words[matrix_floats];
    for (unsigned i = 0; i < count; ++i) {
        std::uint32_t host;
        std::memcpy(&host, &in[i], sizeof host);
        words[i] = swap32(host);
    }
    copy_to_guest(address, words, count * sizeof words[0]);
}

bool finite_all(const float* v, unsigned count) {
    for (unsigned i = 0; i < count; ++i)
        if (!std::isfinite(v[i])) return false;
    return true;
}

std::uint32_t member_address(const Member& m) {
    return vm_read32(m.hierarchy + hierarchy_local) + m.node * matrix_bytes;
}

std::uint32_t transform_address(const Vehicle& v) {
    return vm_read32(v.object + object_transform) + transform_offset;
}

std::uint32_t position_address(const Vehicle& v) {
    return vm_read32(v.object + object_position) + position_offset;
}

std::uint32_t base_address(const Rider& r) {
    return vm_read32(r.self + rider_base);
}

// The next three functions save the live bytes. The result is false when the
// scratch is full: the block is then left untouched, so the window does not
// restore it.
bool save_matrix(Scratch& w, std::uint32_t address) {
    if (w.matrices == max_vehicles + max_riders * 2) return false;
    SavedMatrix& saved = w.matrix[w.matrices++];
    saved.address = address;
    copy_from_guest(saved.bytes, address, matrix_bytes);
    return true;
}

bool save_vector(Scratch& w, std::uint32_t address) {
    if (w.vectors == max_vehicles) return false;
    SavedVector& saved = w.vector[w.vectors++];
    saved.address = address;
    copy_from_guest(saved.bytes, address, vector_bytes);
    return true;
}

bool save_hierarchy_matrix(HierarchyScratch& h, std::uint32_t address) {
    if (h.matrices == max_vehicles * max_members) return false;
    SavedMatrix& saved = h.matrix[h.matrices++];
    saved.address = address;
    copy_from_guest(saved.bytes, address, matrix_bytes);
    return true;
}

void save_hierarchy_flag(HierarchyScratch& h, std::uint32_t hierarchy) {
    for (unsigned i = 0; i < h.flags; ++i)
        if (h.flag[i].hierarchy == hierarchy) return;
    if (h.flags == max_vehicles) return;
    SavedFlag& saved = h.flag[h.flags++];
    saved.hierarchy = hierarchy;
    saved.flag = vm_read8(hierarchy + hierarchy_flag);
}

// Writes lerp(p0, live, weight) to a block of floats. A non-finite value in
// p0 or in the live block leaves the block unchanged.
unsigned blend(std::uint32_t address, unsigned count, const float* p0, float weight) {
    float live[matrix_floats], out[matrix_floats];
    read_floats(address, count, live);
    if (!finite_all(p0, count) || !finite_all(live, count)) return 0;
    for (unsigned i = 0; i < count; ++i) out[i] = p0[i] + weight * (live[i] - p0[i]);
    write_floats(address, count, out);
    return 1;
}

// a = (alpha + span - 1) / span, cut to 0..1. Mode 1 takes alpha from the plan
// of the frame. Mode 2 takes it from the plan whose ticks the Havok entry of
// the frame ran: the plan of the frame before.
float weight(const State& s) {
    const double phase = mode() == 2 ? s.blend_phase : physics_clock::clock().phase;
    const double alpha = phase / 1000000.0;
    const double span = s.span > 0 ? s.span : 1.0;
    const double a = (alpha + span - 1.0) / span;
    return static_cast<float>(std::clamp(a, 0.0, 1.0));
}

void plan_rule(State& s) {
    unsigned zeros = 0, ticked = 0, plans = 0;
    for (; plans < history_plans && plans < s.plans; ++plans) {
        const unsigned ticks = s.history[(s.plans - 1 - plans) % history_plans];
        if (plans < rate_plans && ticks == 0) ++zeros;
        if (ticks >= 1) ++ticked;
    }
    const unsigned intervals = std::min(s.intervals, rate_plans);
    std::int64_t sum = 0;
    for (unsigned i = 0; i < intervals; ++i) sum += s.interval[i];
    const double mean = intervals ? static_cast<double>(sum) / intervals : 0.0;
    if (!s.rule_active && zeros >= zero_plans_needed && mean < static_cast<double>(fast_us))
        s.rule_active = true;
    if (s.rule_active &&
        ((plans >= history_plans && ticked == history_plans) || mean >= static_cast<double>(slow_us)))
        s.rule_active = false;
}

void begin_sync(State& s, const std::int64_t now) {
    // MS_UPDATE_PER_TICK: a pass after the first of a frame runs the plan of
    // the frame again. It keys no plan: the history, the rule and the
    // intervals of the plans see the first pass of a frame.
    s.later_pass = update_per_tick::later_pass();
    if (!s.later_pass) {
        if (s.syncs) {
            s.interval[s.intervals % rate_plans] = now - s.last_sync_us;
            ++s.intervals;
        }
        s.last_sync_us = now;
        s.frame_ticks = physics_clock::clock().plannedTicks;
        s.ran_ticks = s.frame_ticks;
        if (mode() == 2) {
            // The entry of this frame took the plan of the frame before when the
            // clock holds no previous plan. A previous plan that is still there
            // did not run, and a plan without a tick runs no tick.
            s.ran_ticks = physics_clock::clock().previous.ticks == 0 ? s.previous_ticks : 0;
            s.blend_phase = s.previous_phase;
            s.previous_ticks = s.frame_ticks;
            s.previous_phase = physics_clock::clock().phase;
        }
        s.history[s.plans % history_plans] = s.frame_ticks;
        ++s.plans;
        plan_rule(s);
    }
    ++s.syncs;
    for (unsigned i = 0; i < s.vehicles; ++i) s.vehicle[i].seen = false;
    for (unsigned i = 0; i < s.riders; ++i) s.rider[i].seen = false;
}

bool has_pair(const State& s) {
    for (unsigned i = 0; i < s.vehicles; ++i) {
        const Vehicle& v = s.vehicle[i];
        if (!v.seen) continue;
        if (v.object && v.has_p0) return true;
        for (unsigned k = 0; k < v.members; ++k)
            if (v.member[k].has_p0) return true;
    }
    for (unsigned i = 0; i < s.riders; ++i)
        if (s.rider[i].seen && s.rider[i].has_p0) return true;
    return false;
}

// The end of a frame with a tick moves p1 to p0. Then p1 takes the pose of the
// tick that ended. A member without p1 has no p0 in this frame and shows the
// true pose for one frame. A later pass of MS_UPDATE_PER_TICK keeps p0: the
// pair of the frame spans the ticks of the frame.
void capture_vehicle(Vehicle& v, bool tick) {
    if (tick) {
        v.transform_p0 = v.transform_p1;
        std::memcpy(v.position_p0, v.position_p1, vector_bytes);
        v.has_p0 = v.has_p1;
    }
    if (!v.object) return;
    read_floats(transform_address(v), matrix_floats, v.transform_p1.v);
    read_floats(position_address(v), 4, v.position_p1);
    v.has_p1 = true;
}

void capture_member(Member& m, bool tick) {
    if (tick) {
        m.p0 = m.p1;
        m.has_p0 = m.has_p1;
    }
    read_floats(member_address(m), matrix_floats, m.p1.v);
    m.has_p1 = true;
}

void capture_rider(Rider& r, bool tick) {
    if (tick) {
        r.base_p0 = r.base_p1;
        r.second_p0 = r.second_p1;
        r.has_p0 = r.has_p1;
    }
    r.base = vm_read32(r.self + rider_base) != 0;
    if (r.base) read_floats(base_address(r), matrix_floats, r.base_p1.v);
    read_floats(r.self + rider_second, matrix_floats, r.second_p1.v);
    r.has_p1 = true;
}

// Step 1 facts: the evaluate mode, the member counts, the node that the pose
// sync reads first, and the cost of the final restore. The lines cover the
// first syncs with a member, then one sync each 300.
void log_facts(State& s, const ppu_context* ctx) {
    if (!s.facts_header) {
        const std::uint32_t toc = static_cast<std::uint32_t>(ctx->gpr[2]);
        const unsigned mode = vm_read8(vm_read32(toc + toc_evaluate_mode));
        std::fprintf(stderr, "[pose-facts] evaluate_mode=%u\n", mode);
        s.facts_header = true;
    }
    bool members = false;
    for (unsigned i = 0; i < s.vehicles && !members; ++i)
        members = s.vehicle[i].seen && s.vehicle[i].members != 0;
    if (!members || (s.fact_syncs >= fact_syncs_first && s.syncs % fact_syncs_every != 0)) return;
    ++s.fact_syncs;
    std::fprintf(stderr,
        "[pose-facts] sync=%llu rule=%u active=%u ticks=%u span=%u vehicles=%u riders=%u "
        "vehicle_dropped=%u rider_dropped=%u evaluate_calls=%u restore_us_last=%u restore_us_max=%u\n",
        static_cast<unsigned long long>(s.syncs), s.rule_active ? 1u : 0u, s.frame_active ? 1u : 0u,
        s.frame_ticks, s.span, s.vehicles, s.riders, s.vehicle_dropped, s.rider_dropped,
        s.evaluate_calls, s.restore_us_last, s.restore_us_max);
    for (unsigned i = 0; i < s.vehicles; ++i) {
        const Vehicle& v = s.vehicle[i];
        if (!v.seen) continue;
        const std::uint32_t node = vm_read32(v.component + component_node);
        unsigned world = 0, parent = 0, kind = 0;
        for (unsigned k = 0; k < v.members; ++k) {
            const Member& m = v.member[k];
            if (m.kind == kind_world) ++world;
            if (m.kind == kind_parent) ++parent;
            if (m.hierarchy == v.hierarchy && m.node == node) kind = m.kind;
        }
        std::fprintf(stderr,
            "[pose-facts] sync=%llu i=%u hierarchy=%08x object=%08x members=%u world_setter=%u "
            "parent_setter=%u dropped=%u node=%u node_kind=%u\n",
            static_cast<unsigned long long>(s.syncs), v.index, v.hierarchy, v.object, v.members, world,
            parent, v.dropped, node, kind);
    }
}

// End of the pose sync. A frame with a tick moves p1 to p0, then p1 takes the
// pose of the tick. The vehicles and the riders that the sync did not visit
// are dropped.
void end_sync(State& s, const ppu_context* ctx) {
    const bool tick = s.ran_ticks >= 1 && !s.later_pass;
    for (unsigned i = 0; i < s.vehicles; ++i) {
        Vehicle& v = s.vehicle[i];
        if (!v.seen) continue;
        capture_vehicle(v, tick);
        for (unsigned k = 0; k < v.members; ++k) capture_member(v.member[k], tick);
    }
    for (unsigned i = 0; i < s.riders; ++i)
        if (s.rider[i].seen) capture_rider(s.rider[i], tick);
    unsigned kept = 0;
    for (unsigned i = 0; i < s.vehicles; ++i)
        if (s.vehicle[i].seen) {
            if (kept != i) s.vehicle[kept] = s.vehicle[i];
            ++kept;
        }
    s.vehicles = kept;
    kept = 0;
    for (unsigned i = 0; i < s.riders; ++i)
        if (s.rider[i].seen) {
            if (kept != i) s.rider[kept] = s.rider[i];
            ++kept;
        }
    s.riders = kept;
    if (tick) s.span = s.ran_ticks;
    // The log without the interpolation tracks and prints, and writes no byte.
    // Mode 2 needs no rule of the plans: each present with a pair blends.
    s.frame_active = mode() == 2 ? has_pair(s) : mode() == 1 && s.rule_active && has_pair(s);
    s.window_bits = 0;
    s.last_written = 0;
    if (logging()) log_facts(s, ctx);
}

// A record hook adds a node of the armed vehicle hierarchy.
void record(State& s, Vehicle& v, std::uint32_t hierarchy, std::uint32_t node, unsigned kind) {
    if (hierarchy != v.hierarchy) return;
    for (unsigned k = 0; k < v.members; ++k) {
        Member& m = v.member[k];
        if (m.hierarchy == hierarchy && m.node == node) {
            if (!m.kind) m.kind = kind;
            return;
        }
    }
    const std::uint32_t resource = vm_read32(hierarchy + hierarchy_resource);
    if (!resource || node >= vm_read32(resource + resource_node_count)) {
        if (!resource) ++s.debug_no_resource; else ++s.debug_bad_node;
        return;
    }
    if (v.members == max_members) {
        ++v.dropped;
        return;
    }
    Member& m = v.member[v.members++];
    m.hierarchy = hierarchy;
    m.node = node;
    m.kind = kind;
    m.site = s.debug_site;
}

// The record of the vehicle of one pose sync component, or a new record.
Vehicle* arm_vehicle(State& s, const ppu_context* ctx) {
    const std::uint32_t component = static_cast<std::uint32_t>(ctx->gpr[3]);
    const std::uint32_t vehicle = vm_read32(component + component_vehicle);
    s.debug_component = component;
    s.debug_vehicle = vehicle;
    s.debug_toc = static_cast<std::uint32_t>(ctx->gpr[2]);
    s.debug_reason = 1;
    if (!vehicle) return nullptr;
    const std::uint32_t scene = vm_read32(vehicle + vehicle_hierarchy);
    const std::uint32_t hierarchy = scene + scene_hierarchy;
    s.debug_scene = scene;
    s.debug_hierarchy = hierarchy;
    s.debug_reason = 2;
    if (!scene) return nullptr;
    const std::uint32_t id = vm_read32(component + component_vehicle_id);
    const std::uint32_t index = id - vehicle_id_base;
    s.debug_index = index;
    // GameVehicleSystem::GetState 0x0064DFDC with this = *(*(TOC - 0x1888)).
    // The callers pass the vehicle ID. The state is an address.
    std::uint32_t object = 0;
    if (index < max_vehicles) {
        const std::uint32_t owner = vm_read32(static_cast<std::uint32_t>(ctx->gpr[2]) - toc_vehicle_owner);
        if (owner) {
            const std::uint32_t system = vm_read32(owner);
            s.debug_system = system;
            if (system) {
                const std::uint32_t state = system + id * state_stride + static_cast<std::uint32_t>(state_bias);
                s.debug_state = state;
                object = vm_read32(state + state_object);
            }
        }
    }
    s.debug_object = object;
    Vehicle* v = nullptr;
    for (unsigned i = 0; i < s.vehicles && !v; ++i)
        if (s.vehicle[i].index == index) v = &s.vehicle[i];
    if (!v) {
        if (s.vehicles == max_vehicles) {
            ++s.vehicle_dropped;
            s.debug_reason = 3;
            return nullptr;
        }
        v = &s.vehicle[s.vehicles++];
    }
    // A new record, or a new vehicle object at the same state index, has no member.
    if (!v->hierarchy || v->hierarchy != hierarchy) {
        const std::uint32_t kept = index;
        *v = Vehicle{};
        v->index = kept;
    }
    v->component = component;
    v->hierarchy = hierarchy;
    v->object = object;
    s.debug_reason = 0;
    return v;
}

Rider* arm_rider(State& s, std::uint32_t self) {
    for (unsigned i = 0; i < s.riders; ++i)
        if (s.rider[i].self == self) return &s.rider[i];
    if (s.riders == max_riders) {
        ++s.rider_dropped;
        return nullptr;
    }
    Rider& r = s.rider[s.riders++];
    r = Rider{};
    r.self = self;
    return &r;
}

// Saves the live bytes of the state block, of the riders and (with `hierarchy`)
// of the hierarchy nodes, then writes the interpolated pose. The hierarchy bytes
// go to the scratch that no evaluate window of this frame holds.
void begin_window(State& s, unsigned bit, bool hierarchy) {
    Scratch& w = s.state;
    w.clear();
    // A window that keeps no hierarchy bytes restores none.
    HierarchyScratch& h = *s.live;
    h.clear();
    const float a = weight(s);
    for (unsigned i = 0; i < s.vehicles; ++i) {
        Vehicle& v = s.vehicle[i];
        if (!v.seen) continue;
        if (v.object) {
            const std::uint32_t transform = transform_address(v), position = position_address(v);
            if (save_matrix(w, transform) && v.has_p0)
                w.written += blend(transform, matrix_floats, v.transform_p0.v, a);
            if (save_vector(w, position) && v.has_p0) w.written += blend(position, 4, v.position_p0, a);
        }
    }
    for (unsigned i = 0; i < s.riders; ++i) {
        Rider& r = s.rider[i];
        if (!r.seen) continue;
        const std::uint32_t second = r.self + rider_second;
        if (save_matrix(w, second) && r.has_p0) w.written += blend(second, matrix_floats, r.second_p0.v, a);
        if (r.base) {
            const std::uint32_t base = base_address(r);
            if (save_matrix(w, base) && r.has_p0) w.written += blend(base, matrix_floats, r.base_p0.v, a);
        }
    }
    unsigned written = w.written;
    if (hierarchy) {
        for (unsigned i = 0; i < s.vehicles; ++i) {
            const Vehicle& v = s.vehicle[i];
            for (unsigned k = 0; k < v.members; ++k) {
                const Member& m = v.member[k];
                const std::uint32_t address = member_address(m);
                if (!save_hierarchy_matrix(h, address)) break;
                save_hierarchy_flag(h, m.hierarchy);
                if (m.has_p0) h.written += blend(address, matrix_floats, m.p0.v, a);
            }
        }
        written += h.written;
    }
    if (written) s.window_bits |= bit;
    s.last_written = written;
}

// Restores the state block and the rider bytes of the window, and the hierarchy
// bytes when the window does not keep them.
void end_window(State& s, bool keep_hierarchy) {
    const Scratch& w = s.state;
    for (unsigned i = 0; i < w.vectors; ++i) copy_to_guest(w.vector[i].address, w.vector[i].bytes, vector_bytes);
    for (unsigned i = 0; i < w.matrices; ++i) copy_to_guest(w.matrix[i].address, w.matrix[i].bytes, matrix_bytes);
    if (!keep_hierarchy) {
        const HierarchyScratch& h = *s.live;
        for (unsigned i = 0; i < h.matrices; ++i)
            copy_to_guest(h.matrix[i].address, h.matrix[i].bytes, matrix_bytes);
        for (unsigned i = 0; i < h.flags; ++i) vm_write8(h.flag[i].hierarchy + hierarchy_flag, h.flag[i].flag);
    }
}

void drain(ppu_context* ctx) {
    while (g_trampoline_fn) {
        void (*next)(void*) = g_trampoline_fn;
        g_trampoline_fn = nullptr;
        next(ctx);
    }
}

// Final restore of the hierarchy nodes. The true local matrices go back. Each
// hierarchy is then dirty, and the lifted evaluate recomputes its world
// matrices and clears the flag. The game state is the state of a run without
// the interpolation.
void final_restore(State& s, ppu_context* ctx) {
    const std::int64_t start = steady_us();
    HierarchyScratch& h = *s.keep;
    for (unsigned i = 0; i < h.matrices; ++i) copy_to_guest(h.matrix[i].address, h.matrix[i].bytes, matrix_bytes);
    for (unsigned i = 0; i < h.flags; ++i) vm_write8(h.flag[i].hierarchy + hierarchy_flag, 1);
    const std::uint64_t r3 = ctx->gpr[3], lr = ctx->lr;
    for (unsigned i = 0; i < h.flags; ++i) {
        ctx->gpr[3] = h.flag[i].hierarchy;
        func_0085BEE0(ctx);
        ++s.evaluate_calls;
        drain(ctx);
    }
    ctx->gpr[3] = r3;
    ctx->lr = lr;
    h.clear();
    s.hierarchy_pending = false;
    s.restore_us_last = static_cast<std::uint32_t>(std::max<std::int64_t>(0, steady_us() - start));
    s.restore_us_max = std::max(s.restore_us_max, s.restore_us_last);
}

// Prints 16 guest floats of a matrix, or "-" without an address.
void print_matrix(std::uint32_t address, bool valid) {
    if (!valid) {
        std::fprintf(stderr, "-");
        return;
    }
    float v[matrix_floats];
    read_floats(address, matrix_floats, v);
    for (unsigned i = 0; i < matrix_floats; ++i) std::fprintf(stderr, "%s%.4f", i ? "," : "", v[i]);
}

std::uint32_t world_address(std::uint32_t hierarchy, std::uint32_t node) {
    return vm_read32(hierarchy + hierarchy_world) + node * matrix_bytes;
}

// One [pose-nodes] line per present for the vehicle of slot 0 (task 3). It
// holds the live matrices that this present shows: the transform of the state
// block (vr), the world matrix of node 0 of the vehicle hierarchy (hw), the
// two matrices of the first rider (rr, rs) and the world matrix of each member
// (node:matrix). `eval` is the count of evaluate windows that ended after the
// previous line, `eval_open` the count that started and did not end,
// `eval_seq` and `char_seq` the sequence numbers of the last evaluate window
// and the last character update window that ended. The module has no sequence
// number of the game.
void log_nodes(State& s, std::int64_t since) {
    const Vehicle* root = nullptr;
    for (unsigned i = 0; i < s.vehicles && !root; ++i)
        if (s.vehicle[i].seen && s.vehicle[i].index == 0) root = &s.vehicle[i];
    if (!root) return;
    const Rider* rider = s.riders && s.rider[0].seen ? &s.rider[0] : nullptr;
    const bool rider_base = rider && rider->base;
    const std::uint64_t started = evaluate_started.load(std::memory_order_relaxed);
    const std::uint64_t done = evaluate_done.load(std::memory_order_relaxed);
    std::fprintf(stderr,
        "[pose-nodes] f=%llu i=0 present_us=%lld ticks=%u eval=%llu eval_open=%llu eval_seq=%llu "
        "char_seq=%llu riders=%u vr=",
        static_cast<unsigned long long>(s.renders), static_cast<long long>(since), s.frame_ticks,
        static_cast<unsigned long long>(done - s.evaluate_mark),
        static_cast<unsigned long long>(started - done), static_cast<unsigned long long>(done),
        static_cast<unsigned long long>(character_done.load(std::memory_order_relaxed)), s.riders);
    s.evaluate_mark = done;
    print_matrix(root->object ? transform_address(*root) : 0, root->object != 0);
    const std::uint32_t resource = vm_read32(root->hierarchy + hierarchy_resource);
    const bool nodes = root->hierarchy && resource && vm_read32(resource + resource_node_count) != 0;
    std::fprintf(stderr, " hw=");
    print_matrix(nodes ? world_address(root->hierarchy, 0) : 0, nodes);
    std::fprintf(stderr, " rr=");
    print_matrix(rider_base ? base_address(*rider) : 0, rider_base);
    std::fprintf(stderr, " rs=");
    print_matrix(rider ? rider->self + rider_second : 0, rider != nullptr);
    std::fprintf(stderr, " n=%u", root->members);
    for (unsigned k = 0; k < root->members && k < max_members; ++k) {
        const Member& m = root->member[k];
        std::fprintf(stderr, " %u:", m.node);
        print_matrix(nodes ? world_address(m.hierarchy, m.node) : 0, nodes);
    }
    std::fprintf(stderr, "\n");
}

// One [pose] line per vehicle and present. The position is the translation of
// the world matrix of the first node that SetLocalToWorld wrote: the position
// that this present shows. `alpha` is the unfinished tick of the plan of the
// frame. `a` is the weight of the windows of the frame.
void log_rows(State& s) {
    const std::int64_t now = steady_us();
    const std::int64_t since = s.renders ? now - s.present_us : 0;
    s.present_us = now;
    ++s.renders;
    const double alpha = physics_clock::clock().phase / 1000000.0;
    const double a = weight(s);
    for (unsigned i = 0; i < s.vehicles; ++i) {
        const Vehicle& v = s.vehicle[i];
        if (!v.seen || !v.members) continue;
        unsigned chosen = 0;
        for (unsigned k = 0; k < v.members; ++k)
            if (v.member[k].kind == kind_world) {
                chosen = k;
                break;
            }
        const Member& m = v.member[chosen];
        float translation[4];
        read_floats(vm_read32(m.hierarchy + hierarchy_world) + m.node * matrix_bytes + world_translation, 4, translation);
        std::fprintf(stderr,
            "[pose] f=%llu i=%u present_us=%lld ticks=%u span=%u alpha=%.4f active=%u w=%u n=%u "
            "px=%.4f py=%.4f pz=%.4f a=%.4f\n",
            static_cast<unsigned long long>(s.renders), v.index, static_cast<long long>(since), s.frame_ticks,
            s.span, alpha, s.frame_active ? 1u : 0u, s.window_bits, s.last_written, translation[0],
            translation[1], translation[2], a);
    }
    log_nodes(s, since);
    // A Render without a sync writes nothing: its line must not count the
    // blocks of the last window of the last synced frame.
    s.window_bits = 0;
    s.last_written = 0;
}

// Debug: a setter that runs inside a vehicle sync. `v` is null when no vehicle
// is armed. The counters cover one vehicle sync.
void debug_setter(State& s, const Vehicle* v, std::uint32_t hierarchy, std::uint32_t node) {
    if (!s.debug_in_sync) return;
    ++s.debug_setters;
    s.debug_last_hierarchy = hierarchy;
    s.debug_last_node = node;
    if (!v || hierarchy != v->hierarchy) ++s.debug_mismatch;
}

// Debug: the guest values that the guards of one vehicle sync read. `reason`
// is 1 without a vehicle, 2 without a hierarchy, 3 with a full table, 0 armed.
// The first 24 syncs print, then each 600th.
void log_arm(State& s, const Vehicle* v) {
    s.debug_in_sync = false;
    std::uint32_t transform = 0, position = 0;
    float tx = 0.0f, px = 0.0f;
    if (v && v->object) {
        transform = transform_address(*v);
        position = position_address(*v);
        read_floats(transform + world_translation, 1, &tx);
        read_floats(position, 1, &px);
    }
    if (s.debug_calls < 24 || s.debug_calls % 600 == 0)
        std::fprintf(stderr,
            "[pose-debug] sync=%llu call=%llu r3=%08x toc=%08x vehicle=%08x scene=%08x hierarchy=%08x "
            "index=%u system=%08x state=%08x object=%08x armed=%u reason=%u members=%u setters=%u "
            "mismatch=%u no_resource=%u bad_node=%u last_hierarchy=%08x last_node=%u "
            "transform=%08x tx=%.3f position=%08x px=%.3f\n",
            static_cast<unsigned long long>(s.syncs), static_cast<unsigned long long>(s.debug_calls),
            s.debug_component, s.debug_toc, s.debug_vehicle, s.debug_scene, s.debug_hierarchy, s.debug_index,
            s.debug_system, s.debug_state, s.debug_object, v ? 1u : 0u, s.debug_reason, v ? v->members : 0u,
            s.debug_setters, s.debug_mismatch, s.debug_no_resource, s.debug_bad_node, s.debug_last_hierarchy,
            s.debug_last_node, transform, tx, position, px);
    if (v) {
        // The members with the call site of their setter, then the node
        // entries and the attachment nodes of the component.
        std::int32_t attach[attach_count] = {};
        for (unsigned a = 0; a < attach_count; ++a)
            attach[a] = static_cast<std::int32_t>(vm_read32(v->component + component_attach_nodes + a * 4));
        std::fprintf(stderr, "[pose-debug-members] sync=%llu i=%u entry_count=%u attach=%d,%d,%d,%d\n",
                     static_cast<unsigned long long>(s.syncs), v->index,
                     vm_read32(v->component + component_entry_count), attach[0], attach[1], attach[2],
                     attach[3]);
        for (unsigned k = 0; k < v->members; ++k)
            std::fprintf(stderr, "[pose-debug-members] sync=%llu i=%u k=%u node=%u kind=%u site=%08x\n",
                         static_cast<unsigned long long>(s.syncs), v->index, k, v->member[k].node,
                         v->member[k].kind, v->member[k].site);
        const unsigned count = std::min(vm_read32(v->component + component_entry_count), 8u);
        for (unsigned e = 0; e < count; ++e) {
            const std::uint32_t entry = v->component + component_entries + e * entry_stride;
            const std::int32_t node = static_cast<std::int32_t>(vm_read32(entry));
            const unsigned kind = vm_read8(static_cast<std::int32_t>(entry) + entry_kind);
            std::fprintf(stderr, "[pose-debug-entry] sync=%llu i=%u e=%u node=%d kind=%u\n",
                         static_cast<unsigned long long>(s.syncs), v->index, e, node, kind);
        }
    }
    ++s.debug_calls;
}

// A consumer window: apply, run the lifted consumer, restore.
void run_window(ppu_context* ctx, unsigned bit, bool keep_hierarchy, void (*original)(ppu_context*)) {
    if (!tracking()) {
        original(ctx);
        return;
    }
    State& s = state();
    if (!s.frame_active) {
        original(ctx);
        return;
    }
    // The hierarchy bytes of an evaluate window that no Render ended go back
    // first: this window blends again from the true pose.
    if (s.hierarchy_pending) final_restore(s, ctx);
    begin_window(s, bit, true);
    original(ctx);
    if (keep_hierarchy) {
        // The bytes of this window stay interpolated until the final restore.
        std::swap(s.live, s.keep);
        s.hierarchy_pending = true;
    }
    end_window(s, keep_hierarchy);
}

// MotorStormRender::SyncWorldTransforms for the tick loop (character_tick.h,
// MS_CHARACTER_SYNC_PER_TICK=1). The final restore of a pending evaluate window
// comes first, as in the hook of the sync of the game: the lifted sync reads the
// hierarchy nodes, and they hold the true pose after the restore. The module
// counts no sync for this call: its syncs stay the syncs of the game.
void pose_tick_sync(ppu_context* ctx) {
    if (tracking()) {
        State& s = state();
        if (s.hierarchy_pending) final_restore(s, ctx);
    }
    game_original_pose_sync(ctx);
}

} // namespace

// MotorStormRender::SyncWorldTransforms 0x0026C4F8. Start and end of the pose
// sync of the frame.
void motorstorm_pose_sync(ppu_context* ctx) {
    // MS_CHARACTER_SYNC_PER_TICK=1: the tick loop runs the sync before each
    // character update of a tick, through pose_tick_sync.
    character_tick::capture_sync(ctx, pose_tick_sync);
    update_per_tick::count(update_per_tick::sync);
    if (!tracking()) {
        game_original_pose_sync(ctx);
        return;
    }
    State& s = state();
    if (s.hierarchy_pending) final_restore(s, ctx);
    begin_sync(s, steady_us());
    game_original_pose_sync(ctx);
    end_sync(s, ctx);
}

// VehicleComponent::onMsgSyncTransforms 0x003304E8. Its record hooks are the
// two setters below.
void motorstorm_pose_vehicle_sync(ppu_context* ctx) {
    State* s = tracking() ? &state() : nullptr;
    Vehicle* v = s ? arm_vehicle(*s, ctx) : nullptr;
    if (s) s->armed = v;
    if (s && debugging()) {
        s->debug_setters = s->debug_mismatch = s->debug_no_resource = s->debug_bad_node = 0;
        s->debug_last_hierarchy = s->debug_last_node = 0;
        s->debug_in_sync = true;
    }
    game_original_pose_vehicle_sync(ctx);
    if (s) {
        s->armed = nullptr;
        // The node of the component is a member from the arm on: the pose of
        // the vehicle in a race sits there, below no setter of the sync.
        if (v) record(*s, *v, v->hierarchy, vm_read32(v->component + component_node), kind_component);
        if (v) v->seen = true;
        if (debugging()) log_arm(*s, v);
    }
}

// Character::UpdatePosition 0x002340CC. It writes the two base matrices of the
// rider.
void motorstorm_pose_rider_sync(ppu_context* ctx) {
    Rider* r = tracking() ? arm_rider(state(), static_cast<std::uint32_t>(ctx->gpr[3])) : nullptr;
    game_original_pose_rider_sync(ctx);
    if (r) r->seen = true;
}

// Hierarchy::SetLocalToWorld 0x0085CB10: r3 = hierarchy, r4 = node.
void motorstorm_pose_set_local_to_world(ppu_context* ctx) {
    Vehicle* v = tracking() ? state().armed : nullptr;
    if (debugging()) debug_setter(state(), v, static_cast<std::uint32_t>(ctx->gpr[3]), static_cast<std::uint32_t>(ctx->gpr[4]));
    if (v) state().debug_site = static_cast<std::uint32_t>(ctx->lr);
    if (v) record(state(), *v, static_cast<std::uint32_t>(ctx->gpr[3]), static_cast<std::uint32_t>(ctx->gpr[4]), kind_world);
    game_original_pose_set_local_to_world(ctx);
}

// Hierarchy::SetLocalToParent 0x0085BCA0: r3 = hierarchy, r4 = node.
void motorstorm_pose_set_local_to_parent(ppu_context* ctx) {
    Vehicle* v = tracking() ? state().armed : nullptr;
    if (debugging()) debug_setter(state(), v, static_cast<std::uint32_t>(ctx->gpr[3]), static_cast<std::uint32_t>(ctx->gpr[4]));
    if (v) state().debug_site = static_cast<std::uint32_t>(ctx->lr);
    if (v) record(state(), *v, static_cast<std::uint32_t>(ctx->gpr[3]), static_cast<std::uint32_t>(ctx->gpr[4]), kind_parent);
    game_original_pose_set_local_to_parent(ctx);
}

// CharacterSystem::Update 0x005BB7A4.
void motorstorm_pose_character_update(ppu_context* ctx) {
    // MS_CHARACTER_PER_TICK=1: the tick loop of the frame ran the character update.
    if (character_tick::skip(ctx, game_original_pose_character_update)) return;
    update_per_tick::count(update_per_tick::character);
    const bool track = tracking();
    if (track) character_started.fetch_add(1, std::memory_order_relaxed);
    run_window(ctx, character_bit, false, game_original_pose_character_update);
    if (track) character_done.fetch_add(1, std::memory_order_relaxed);
}

// CameraSystem::Update 0x00217168.
void motorstorm_pose_camera_update(ppu_context* ctx) {
    update_per_tick::count(update_per_tick::camera);
    run_window(ctx, camera_bit, false, game_original_pose_camera_update);
}

// ModuleManager::EvaluateWorldTransforms 0x00268724. The hierarchy nodes stay
// interpolated until the end of the render.
void motorstorm_pose_evaluate(ppu_context* ctx) {
    const bool track = tracking();
    if (track) evaluate_started.fetch_add(1, std::memory_order_relaxed);
    run_window(ctx, evaluate_bit, true, game_original_pose_evaluate);
    if (track) evaluate_done.fetch_add(1, std::memory_order_relaxed);
}

// MotorStormRender::Render 0x00284564. The last consumer of the frame. Its
// end ends the frame of the pairs.
void motorstorm_pose_render(ppu_context* ctx) {
    // MS_MAIN_SPLIT=1: the command record of the RSX (MotorStormRender::Render
    // 0x00284564). It ends on both return paths.
    const MainSplitScope main_split_section(MS_SPLIT_RENDER);
    if (!tracking()) {
        game_original_pose_render(ctx);
        return;
    }
    State& s = state();
    const bool apply = s.frame_active;
    if (apply) begin_window(s, render_bit, !s.hierarchy_pending);
    game_original_pose_render(ctx);
    if (logging()) log_rows(s);
    if (apply) end_window(s, false);
    if (s.hierarchy_pending) final_restore(s, ctx);
    // The end of the frame. A Render without a sync shows the live bytes and
    // writes none: the pairs belong to the frame of their sync.
    s.frame_active = false;
}
