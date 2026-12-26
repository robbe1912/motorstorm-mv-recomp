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
// Mode 3 is mode 2 with one presentation time for all that the frame shows
// (issue 561). Mode 2 runs the character update and the camera update inside a
// window: the arm targets, the ragdoll drive and the chase springs then take
// the blended pose of a vehicle as their input, and their own results (the
// scene nodes and the bones of a rider, the view of the camera) step once per
// tick. The vehicle glides, and the rider and the view do not. Mode 3 has no
// window around the two updates: the simulation reads the true pose only. It
// keeps a pair P0, P1 of four more outputs and blends all of them with the one
// weight of the frame, inside the evaluate and the render windows only:
//   the nodes of the scene object of each rider,
//   the bone matrices that CharacterSystem::PrepareForRender makes for the draw,
//   the matrix and the field of view of the current camera.
// The exhaust flames keep their place on the blended vehicle.
// The loose parts of a wreck stay nodes of the hierarchy of their vehicle, also
// after the respawn, tens of metres away. Mode 3 blends their place in the
// world, not their place relative to the vehicle: blend_free_parts.
// A cut (CameraSystem::HasCut), a new camera and a step of more than
// far_per_tick show the live pose. Mode 3 turns the axes of a matrix and does
// not blend them: a wheel turns by more than a quarter turn in one tick, and
// the blend of its two matrices shrinks it.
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
// A frame between two ticks. The lifted update runs no sync and no evaluate in
// a frame whose plan has no tick: at 120 presents per second three of four
// presents. Mode 3 blends these frames too. The pair
// of the last sync still holds, and the weight takes the phase of the frame.
// Render first opens an evaluate window of its own: the blended local
// matrices, then the lifted Hierarchy::Evaluate of each hierarchy.
//
// A frame without a sync. The pairs belong to the frame of their sync, and in
// mode 3 to the frames between two ticks that follow it without a gap. The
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
// Switches. MS_POSE_INTERPOLATION=1 turns mode 1 on, =2 mode 2 and =3 mode 3. All need
// MS_FRAME_TICKS=1 with MS_PHYSICS_HZ=30, and mode 3 needs MS_UPDATE_PER_TICK=1. MS_POSE_INTERPOLATION_LOG=1 prints one
// [pose] line per vehicle and present, with or without the interpolation, and
// the [pose-facts] lines of step 1. The default of both is 0.
// MS_POSE_INTERPOLATION_LOG=1 also prints one [pose-nodes] line per present for
// the vehicle of slot 0: the live root matrices, the member world matrices and
// the count of the evaluate windows (task 3), and one [pose-camera] line with
// the view that the present shows.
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
#include <memory>
#include <stdexcept>
#include <vector>

// The ten lifted guests. The generator renames each definition.
void game_original_pose_sync(ppu_context*);
void game_original_pose_vehicle_sync(ppu_context*);
void game_original_pose_rider_sync(ppu_context*);
void game_original_pose_set_local_to_world(ppu_context*);
void game_original_pose_set_local_to_parent(ppu_context*);
void game_original_pose_character_update(ppu_context*);
void game_original_pose_camera_update(ppu_context*);
void game_original_pose_evaluate(ppu_context*);
void game_original_pose_render(ppu_context*);
void game_original_pose_prepare_characters(ppu_context*);
// evo::sceneresources::Hierarchy::Evaluate 0x0085BEE0 (unit 004).
void func_0085BEE0(ppu_context* ctx);
void func_00271168(ppu_context* ctx);
extern "C" PPU_THREAD_LOCAL void (*g_trampoline_fn)(void*);

#ifdef MOTORSTORM_POSE_FIXTURE
// Clock of the fixture of scripts/check_pose_interpolation.py.
std::int64_t motorstorm_pose_fixture_now_us();
#endif

namespace {

constexpr unsigned max_vehicles = 16;
constexpr unsigned max_members = 128;     // recorded nodes of one vehicle hierarchy
constexpr unsigned max_member_node = 256; // the vehicles of the game have 101 to 253 nodes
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
constexpr std::uint32_t hierarchy_parent = 0x18;
constexpr std::uint32_t hierarchy_flag = 0x1C;
constexpr std::uint32_t hierarchy_topology = 0x1D;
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
// Character::UpdatePosition 0x002340CC writes the base matrix in place:
// addi r9, r28, 0x10, then four stvx. SetSceneObjectTransforms 0x005B3614 reads
// it at the same place. It is no pointer.
constexpr std::uint32_t rider_base = 0x10;
constexpr std::uint32_t rider_second = 0x2D0;
constexpr std::uint32_t world_translation = 0x30;
// Mode 3. SetSceneObjectTransforms writes the nodes of the hierarchy at
// *(Character + 0x90) + 0xC. UpdateShaderMatrices 0x005B319C writes
// *(Character + 0x70) bone matrices at *(Character + 0x68), relative to the
// base; PrepareForRender 0x005BB924 calls it for each Character of the vector at
// CharacterSystem + 0x14 (begin at + 0x18, end at + 0x1C).
constexpr std::uint32_t rider_scene = 0x90;
constexpr std::uint32_t rider_bones = 0x68;
constexpr std::uint32_t rider_bone_count = 0x70;
constexpr std::uint32_t characters_begin = 0x18;
constexpr std::uint32_t characters_end = 0x1C;
// MotorStormRender::viewUpdate 0x00274BA0 copies the view from the record at
// *(*(TOC - 0x3040)): the field of view at + 0, the matrix at + 0x10.
// CameraSystem::HasCut 0x001ECBF4 tests bit 0 of the word at + 0x9E8 of the
// CameraSystem *(*(TOC - 0x3320)). A read by the game also sets bit 1; the
// module reads the word alone.
constexpr std::uint32_t toc_camera_record = 0x3040;
constexpr std::uint32_t toc_camera_system = 0x3320;
constexpr std::uint32_t camera_flags = 0x9E8;
constexpr std::uint32_t camera_cut = 1;
constexpr std::uint32_t camera_matrix = 0x10;
// MotorStormRender::EvaluateWorldTransforms 0x0026D0A8 gives each exhaust flame
// a place on its vehicle. The vehicle state holds four flame indices at + 0x38
// (-1: none). The flames of the ExhaustFlameManager *(*(TOC - 0x3310)) stand at
// *(manager + 0x18), 0xA0 bytes each, with the scene object at + 8.
// ExhaustFlame's update 0x00317BCC writes the world pose to the root node of the
// object: *(*(*(object) + 0x24)).
constexpr std::uint32_t toc_flames = 0x3310;
constexpr std::uint32_t state_flames = 0x38;
constexpr unsigned flames_per_vehicle = 4;
constexpr std::uint32_t flames_begin = 0x18;
constexpr std::uint32_t flame_stride = 0xA0;
constexpr std::uint32_t flame_object = 8;
constexpr std::uint32_t object_model = 0x24;
constexpr unsigned max_tree_nodes = 64;
constexpr unsigned max_bones = 128;
constexpr float far_per_tick = 8.0f;  // metres in one tick: 240 m/s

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
// blends at every present with a pair, and 3 is mode 2 with one presentation
// time for the vehicle, the rider and the camera. Another value throws.
unsigned mode() {
    static const unsigned value = [] {
        const char* text = std::getenv("MS_POSE_INTERPOLATION");
        if (!text || !std::strcmp(text, "0")) return 0u;
        if (std::strcmp(text, "1") && std::strcmp(text, "2") && std::strcmp(text, "3"))
            throw std::runtime_error("MS_POSE_INTERPOLATION must be 0, 1, 2 or 3");
        if (!physics_clock::wholeTickFrames())
            throw std::runtime_error("MS_POSE_INTERPOLATION requires MS_FRAME_TICKS=1 with MS_PHYSICS_HZ=30");
        if (text[0] == '3' && !update_per_tick::on())
            throw std::runtime_error("MS_POSE_INTERPOLATION=3 requires MS_UPDATE_PER_TICK=1");
        return static_cast<unsigned>(text[0] - '0');
    }();
    return value;
}

// Modes 2 and 3 blend at every present with a pair.
bool every_present() { return mode() >= 2; }
// Mode 3: one presentation time.
bool presenting() { return mode() == 3; }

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
    unsigned last = 0;    // the last setter: a wheel that breaks off changes it
    std::uint32_t site = 0;  // the return address of the first setter (debug)
    std::uint32_t parent = 0;   // the parent of the node when p1 was read
    std::uint64_t placed = 0;   // the sync that last placed the node from its rigid body
    bool body = false;          // only the rigid bodies write this node
    bool has_p1 = false;  // p1 holds the pose of the last tick
    bool has_p0 = false;  // p0 holds the pose of the tick before
    Matrix p0{}, p1{};
};

struct Vehicle {
    std::uint32_t component = 0, index = 0, hierarchy = 0, object = 0, state = 0;
    bool seen = false;
    bool has_p1 = false, has_p0 = false;
    Matrix transform_p0{}, transform_p1{};
    float position_p0[4]{}, position_p1[4]{};
    unsigned members = 0, dropped = 0;
    std::uint8_t slot[max_member_node]{};  // node -> 1 + its index in `member`
    Member member[max_members];
};

struct Rider {
    std::uint32_t self = 0;
    bool seen = false;
    bool has_p1 = false, has_p0 = false;
    Matrix base_p0{}, base_p1{}, second_p0{}, second_p1{};
};

// Mode 3: the scene nodes of one rider.
struct Tree {
    std::uint32_t self = 0, hierarchy = 0;
    unsigned nodes = 0;
    std::uint64_t sync = 0;  // the sync of p1
    bool has_p1 = false, has_p0 = false;
    Matrix p0[max_tree_nodes], p1[max_tree_nodes];
};

// Mode 3: the bone matrices of one rider.
struct Bones {
    std::uint32_t self = 0;
    unsigned count = 0;
    std::uint64_t present = 0;  // the present of p1
    bool has_p1 = false, has_p0 = false;
    Matrix p0[max_bones], p1[max_bones];
};

// Mode 3: the view of the current camera.
struct Camera {
    std::uint32_t record = 0;
    std::uint64_t sync = 0;
    bool has_p1 = false, has_p0 = false;
    float fov_p0 = 0, fov_p1 = 0;
    Matrix p0{}, p1{};
};

// Mode 3: an exhaust flame, relative to the vehicle that the evaluate showed.
struct Flame {
    std::uint32_t hierarchy = 0, node = 0, vehicle = 0;
    Matrix place{};
};

struct Presentation {
    unsigned flames = 0;
    Flame flame[max_vehicles * flames_per_vehicle];
    Tree tree[max_riders];
    Bones bones[max_riders];
    Camera camera;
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
    std::uint8_t flag, topology;
};

// The blocks of one window: the vehicles, the two matrices of each rider and the camera.
constexpr unsigned max_state_matrices = max_vehicles + max_riders * 2 + 1;
constexpr unsigned max_hierarchy_matrices =
    max_vehicles * (max_members + flames_per_vehicle) + max_riders * max_tree_nodes;
constexpr unsigned max_hierarchies = max_vehicles * (1 + flames_per_vehicle) + max_riders;

// State block and rider bytes of one window. The end of the window restores them.
struct Scratch {
    unsigned matrices = 0, vectors = 0, written = 0;
    SavedMatrix matrix[max_state_matrices];
    SavedVector vector[max_vehicles + 1];

    void clear() { matrices = vectors = written = 0; }
};

// A hierarchy node of one window: its bytes before the window and the bytes that
// the window shows.
struct SavedNode {
    std::uint32_t address;
    std::uint8_t bytes[matrix_bytes], shown[matrix_bytes];
};

// Hierarchy bytes of one window.
struct HierarchyScratch {
    unsigned matrices = 0, flags = 0, written = 0;
    bool between = false;  // the window of a frame between two ticks
    std::vector<SavedNode> matrix;  // sized at the first save
    SavedFlag flag[max_hierarchies];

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
    // the frame ran.
    unsigned ran_ticks = 0;
    // True in a pass after the first of MS_UPDATE_PER_TICK: the sync of the
    // pass moves no p1 to p0 and keys no plan.
    bool later_pass = false;
    // Mode 3. `tick` is true in the sync that moves p1 to p0. `ticked` stays
    // true from that sync to the end of the Render of the frame.
    bool tick = false, ticked = false;
    // Mode 3. True while each Render since the last sync showed the pairs.
    bool held_pairs = false;
    // Mode 3. The shown time: `shown` - 1 is its distance to the newest tick, in
    // ticks. `shown_lag` is the mean time of a frame, `shown_us` the wall time that
    // the last step went to. `shown_ready` ends with the frame, and `shown_runs`
    // with a Render that did not move the shown time.
    double shown = 0, shown_lag = 0;
    std::int64_t shown_us = 0;
    // The mean time from the first blend of a frame to the end of its Render, for
    // each place after a tick. `shown_at` is the first blend of this frame.
    static constexpr unsigned shown_places = 8;
    double shown_gap[shown_places] = {};
    unsigned shown_place = 0;
    std::int64_t shown_at = 0;
    bool shown_ready = false, shown_runs = false;
    std::uint64_t presents = 0;
    std::unique_ptr<Presentation> presentation;
    unsigned window_bits = 0, last_written = 0;
    unsigned vehicles = 0, riders = 0, vehicle_dropped = 0, rider_dropped = 0;
    unsigned evaluate_calls = 0;
    std::uint64_t evaluate_mark = 0;  // evaluate_done at the previous [pose-nodes] line
    std::uint32_t restore_us_last = 0, restore_us_max = 0;
    unsigned nodes_kept = 0;  // nodes that the game wrote between its evaluate and the restore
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
    return r.self + rider_base;
}

// The next three functions save the live bytes. The result is false when the
// scratch is full: the block is then left untouched, so the window does not
// restore it.
bool save_matrix(Scratch& w, std::uint32_t address) {
    if (w.matrices == max_state_matrices) return false;
    SavedMatrix& saved = w.matrix[w.matrices++];
    saved.address = address;
    copy_from_guest(saved.bytes, address, matrix_bytes);
    return true;
}

bool save_vector(Scratch& w, std::uint32_t address) {
    if (w.vectors == max_vehicles + 1) return false;
    SavedVector& saved = w.vector[w.vectors++];
    saved.address = address;
    copy_from_guest(saved.bytes, address, vector_bytes);
    return true;
}

bool save_hierarchy_matrix(HierarchyScratch& h, std::uint32_t address) {
    if (h.matrices == max_hierarchy_matrices) return false;
    if (h.matrix.empty()) h.matrix.resize(max_hierarchy_matrices);
    SavedNode& saved = h.matrix[h.matrices++];
    saved.address = address;
    copy_from_guest(saved.bytes, address, matrix_bytes);
    return true;
}

// The bytes that the window wrote, for the final restore.
void keep_shown(HierarchyScratch& h) {
    for (unsigned i = 0; i < h.matrices; ++i) copy_from_guest(h.matrix[i].shown, h.matrix[i].address, matrix_bytes);
}

void save_hierarchy_flag(HierarchyScratch& h, std::uint32_t hierarchy) {
    for (unsigned i = 0; i < h.flags; ++i)
        if (h.flag[i].hierarchy == hierarchy) return;
    if (h.flags == max_hierarchies) return;
    SavedFlag& saved = h.flag[h.flags++];
    saved.hierarchy = hierarchy;
    saved.flag = vm_read8(hierarchy + hierarchy_flag);
    saved.topology = vm_read8(hierarchy + hierarchy_topology);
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

// The axes of a matrix (rows 0 to 2) as lengths and a turn. A mirrored matrix
// has its third axis reversed first. False without three axes at right angles.
bool turn_of(const float* m, float* length, float* q, bool& mirrored) {
    float r[3][3];
    for (unsigned i = 0; i < 3; ++i) {
        const float* row = m + i * 4;
        length[i] = std::sqrt(row[0] * row[0] + row[1] * row[1] + row[2] * row[2]);
        if (!(length[i] > 1e-6f)) return false;
        for (unsigned j = 0; j < 3; ++j) r[i][j] = row[j] / length[i];
    }
    const auto dot = [&](unsigned a, unsigned b) { return r[a][0] * r[b][0] + r[a][1] * r[b][1] + r[a][2] * r[b][2]; };
    if (std::fabs(dot(0, 1)) > 0.01f || std::fabs(dot(0, 2)) > 0.01f || std::fabs(dot(1, 2)) > 0.01f) return false;
    const float det = r[0][0] * (r[1][1] * r[2][2] - r[1][2] * r[2][1]) -
                      r[0][1] * (r[1][0] * r[2][2] - r[1][2] * r[2][0]) +
                      r[0][2] * (r[1][0] * r[2][1] - r[1][1] * r[2][0]);
    mirrored = det < 0.0f;
    if (mirrored)
        for (unsigned j = 0; j < 3; ++j) r[2][j] = -r[2][j];
    // q = w, x, y, z with the largest part first computed.
    const float trace = r[0][0] + r[1][1] + r[2][2];
    if (trace > 0.0f) {
        const float d = std::sqrt(trace + 1.0f) * 2.0f;
        q[0] = d * 0.25f;
        q[1] = (r[1][2] - r[2][1]) / d;
        q[2] = (r[2][0] - r[0][2]) / d;
        q[3] = (r[0][1] - r[1][0]) / d;
    } else {
        const unsigned i = r[0][0] >= r[1][1] && r[0][0] >= r[2][2] ? 0u : r[1][1] >= r[2][2] ? 1u : 2u;
        const unsigned j = (i + 1) % 3, k = (i + 2) % 3;
        const float d = std::sqrt(std::max(0.0f, 1.0f + r[i][i] - r[j][j] - r[k][k])) * 2.0f;
        if (!(d > 1e-6f)) return false;
        q[0] = (r[j][k] - r[k][j]) / d;
        q[1 + i] = d * 0.25f;
        q[1 + j] = (r[i][j] + r[j][i]) / d;
        q[1 + k] = (r[i][k] + r[k][i]) / d;
    }
    return true;
}

// The pose at `w` between p0 (0) and p1 (1): the translation on a line, the
// axes on the shorter turn. Without a turn of both, all 16 floats on a line.
void between(const float* p0, const float* p1, float w, float* out) {
    for (unsigned i = 0; i < matrix_floats; ++i) out[i] = p0[i] + w * (p1[i] - p0[i]);
    bool turned = false;
    for (unsigned i = 0; i < 12 && !turned; ++i) turned = i % 4 != 3 && p0[i] != p1[i];
    if (!turned) return;
    float l0[3], l1[3], q0[4], q1[4], q[4];
    bool m0 = false, m1 = false;
    if (!turn_of(p0, l0, q0, m0) || !turn_of(p1, l1, q1, m1) || m0 != m1) return;
    float dot = q0[0] * q1[0] + q0[1] * q1[1] + q0[2] * q1[2] + q0[3] * q1[3];
    const float side = dot < 0.0f ? -1.0f : 1.0f;
    dot = std::min(dot * side, 1.0f);
    float a = 1.0f - w, b = w;
    if (dot < 0.9995f) {
        const float angle = std::acos(dot), s = std::sin(angle);
        a = std::sin((1.0f - w) * angle) / s;
        b = std::sin(w * angle) / s;
    }
    float norm = 0.0f;
    for (unsigned i = 0; i < 4; ++i) {
        q[i] = a * q0[i] + b * side * q1[i];
        norm += q[i] * q[i];
    }
    norm = 1.0f / std::sqrt(norm);
    for (float& part : q) part *= norm;
    const float r[3][3] = {
        {1.0f - 2.0f * (q[2] * q[2] + q[3] * q[3]), 2.0f * (q[1] * q[2] + q[0] * q[3]), 2.0f * (q[1] * q[3] - q[0] * q[2])},
        {2.0f * (q[1] * q[2] - q[0] * q[3]), 1.0f - 2.0f * (q[1] * q[1] + q[3] * q[3]), 2.0f * (q[2] * q[3] + q[0] * q[1])},
        {2.0f * (q[1] * q[3] + q[0] * q[2]), 2.0f * (q[2] * q[3] - q[0] * q[1]), 1.0f - 2.0f * (q[1] * q[1] + q[2] * q[2])}};
    for (unsigned i = 0; i < 3; ++i) {
        const float length = (l0[i] + w * (l1[i] - l0[i])) * (i == 2 && m0 ? -1.0f : 1.0f);
        for (unsigned j = 0; j < 3; ++j) out[i * 4 + j] = r[i][j] * length;
    }
}

// Writes the blend of one pose matrix: on a line in modes 1 and 2, with a turn
// of the axes in mode 3.
unsigned blend_pose(std::uint32_t address, const float* p0, float weight) {
    if (!presenting()) return blend(address, matrix_floats, p0, weight);
    float live[matrix_floats], out[matrix_floats];
    read_floats(address, matrix_floats, live);
    if (!finite_all(p0, matrix_floats) || !finite_all(live, matrix_floats)) return 0;
    between(p0, live, weight, out);
    write_floats(address, matrix_floats, out);
    return 1;
}

// Mode 3: true when the step from p0 to p1 is no drive: a respawn, a teleport
// or a cut. The present then shows p1.
bool far_step(const State& s, const Matrix& p0, const Matrix& p1) {
    if (!presenting()) return false;
    const float x = p1.v[12] - p0.v[12], y = p1.v[13] - p0.v[13], z = p1.v[14] - p0.v[14];
    const float limit = far_per_tick * static_cast<float>(s.span > 0 ? s.span : 1u);
    return !(x * x + y * y + z * z <= limit * limit);
}

// a = (alpha + span - 1) / span, cut to 0..1. Mode 1 takes alpha from the plan
// of the frame. Mode 2 takes it from the plan whose ticks the Havok entry of
// the frame ran: the plan of the frame before, with or without a sync there.
//
// Mode 3 has its own clock for the shown time: advance_shown.

// Mode 3: the shown time of this frame, once per frame, before its first blend.
// The clock of the ticks takes the time of a frame one frame later, and the
// frames have different times: one with a tick takes longer than one between two
// ticks. A shown time from that clock moves on by the time of another frame, so
// the vehicle, the rider and the camera run too fast in one present and too slow
// in the next.
//
// The presents follow the end of Render, so the shown time moves on by the time
// between the ends of two Renders. The first blend comes earlier, and not by the
// same time in each frame: the frame of a tick blends before Render, a frame
// between two ticks inside it, and the Render after a tick takes longer. Each
// place after a tick has its own mean.
//
// A slow pull keeps the shown time at one place behind the clock of the ticks: by
// the mean time of a frame. A tick that the clock just reached runs in the next
// frame, so with this lag the shown time stays in the last tick. A gap (the first
// frame, a pause, a Render without an update) or a distance above one tick sets
// it anew. A slow time rate changes the length of a tick, not their number, so it
// has no part here.
constexpr double shown_pull = 0.05, shown_gap_pull = 0.1;
void advance_shown(State& s) {
    if (!presenting() || s.shown_ready) return;
    s.shown_ready = true;
    if (physics_clock::tickPattern()) {
        s.shown = 0.0;
        return;
    }
    constexpr double per_us = physics_clock::hz / 1000000.0;
    const physics_clock::Clock& clock = physics_clock::clock();
    s.shown_place = s.ticked ? 0 : std::min(s.shown_place + 1, State::shown_places - 1);
    s.shown_at = steady_us();
    const std::int64_t now = s.shown_at + static_cast<std::int64_t>(s.shown_gap[s.shown_place]);
    const double most = physics_clock::maxTicks;
    const double wall = static_cast<double>(s.shown_runs ? now - s.shown_us : clock.lastWallUs);
    const double step = std::clamp(wall * per_us, 0.0, most);
    s.shown_us = now;
    s.shown_lag += (s.shown_runs ? shown_pull : 1.0) * (step - s.shown_lag);
    const double wanted = clock.phase / 1000000.0 + clock.plan.ticks - s.shown_lag;
    const double next = s.shown + step - (s.ticked ? s.span : 0u);
    const double miss = wanted - next;
    s.shown = !s.shown_runs || std::fabs(miss) > 1.0 ? wanted : next + shown_pull * miss;
    s.shown_runs = true;
}

// The end of Render of a frame that moved the shown time.
void learn_shown_gap(State& s) {
    if (!s.shown_ready) return;
    double& mean = s.shown_gap[s.shown_place];
    const double gap = std::min(static_cast<double>(steady_us() - s.shown_at), 1000000.0 / physics_clock::hz);
    mean += (mean > 0 ? shown_gap_pull : 1.0) * (gap - mean);
}

float weight(const State& s) {
    const double phase = every_present() ? physics_clock::clock().before.phase : physics_clock::clock().phase;
    const double alpha = presenting() ? s.shown : phase / 1000000.0;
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
        if (every_present()) {
            // The entry of this frame took the plan of the frame before when the
            // clock holds no previous plan. A previous plan that is still there
            // did not run, and a plan without a tick runs no tick.
            s.ran_ticks = physics_clock::clock().previous.ticks == 0 ? physics_clock::clock().before.ticks : 0;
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

// Mode 3: a part that no rigid body placed in this sync is on its vehicle again.
// It has a fixed local matrix and needs no pair.
void drop_attached_parts(const State& s, Vehicle& v) {
    unsigned kept = 0;
    for (unsigned k = 0; k < v.members; ++k) {
        const std::uint32_t node = v.member[k].node;
        const bool stays = !v.member[k].body || v.member[k].placed == s.syncs;
        v.slot[node] = stays ? static_cast<std::uint8_t>(kept + 1) : 0;
        if (!stays) continue;
        if (kept != k) v.member[kept] = v.member[k];
        ++kept;
    }
    v.members = kept;
}

void capture_rider(Rider& r, bool tick) {
    if (tick) {
        r.base_p0 = r.base_p1;
        r.second_p0 = r.second_p1;
        r.has_p0 = r.has_p1;
    }
    read_floats(base_address(r), matrix_floats, r.base_p1.v);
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
        "vehicle_dropped=%u rider_dropped=%u evaluate_calls=%u restore_us_last=%u restore_us_max=%u nodes_kept=%u\n",
        static_cast<unsigned long long>(s.syncs), s.rule_active ? 1u : 0u, s.frame_active ? 1u : 0u,
        s.frame_ticks, s.span, s.vehicles, s.riders, s.vehicle_dropped, s.rider_dropped,
        s.evaluate_calls, s.restore_us_last, s.restore_us_max, s.nodes_kept);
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

void follow_parents(const State& s, Vehicle& v);

// End of the pose sync. A frame with a tick moves p1 to p0, then p1 takes the
// pose of the tick. The vehicles and the riders that the sync did not visit
// are dropped.
void end_sync(State& s, const ppu_context* ctx) {
    const bool tick = s.ran_ticks >= 1 && !s.later_pass;
    s.tick = tick;
    s.ticked = s.ticked || tick;
    for (unsigned i = 0; i < s.vehicles; ++i) {
        Vehicle& v = s.vehicle[i];
        if (!v.seen) continue;
        capture_vehicle(v, tick);
        if (presenting()) drop_attached_parts(s, v);
        for (unsigned k = 0; k < v.members; ++k) capture_member(v.member[k], tick);
        if (presenting()) follow_parents(s, v);
    }
    // Mode 3 takes the base after the character update: capture_trees.
    if (!presenting())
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
    s.frame_active = every_present() ? has_pair(s) : mode() == 1 && s.rule_active && has_pair(s);
    s.window_bits = 0;
    s.last_written = 0;
    if (logging()) log_facts(s, ctx);
}

// A record hook adds a node of the armed vehicle hierarchy.
void record(State& s, Vehicle& v, std::uint32_t hierarchy, std::uint32_t node, unsigned kind) {
    if (hierarchy != v.hierarchy) return;
    if (node < max_member_node && v.slot[node]) {
        Member& m = v.member[v.slot[node] - 1];
        if (!m.kind) m.kind = kind;
        m.last = kind;
        m.body = false;
        return;
    }
    const std::uint32_t resource = vm_read32(hierarchy + hierarchy_resource);
    if (!resource || node >= vm_read32(resource + resource_node_count)) {
        if (!resource) ++s.debug_no_resource; else ++s.debug_bad_node;
        return;
    }
    if (v.members == max_members || node >= max_member_node) {
        ++v.dropped;
        return;
    }
    Member& m = v.member[v.members++];
    m.hierarchy = hierarchy;
    m.node = node;
    m.kind = kind;
    m.last = kind;
    m.site = s.debug_site;
    v.slot[node] = static_cast<std::uint8_t>(v.members);
}

// Mode 3: SceneObjectList::RigidBodyTransformsSet 0x006BFB38 gives each part of
// a vehicle with a free rigid body the place of that body, before the sync of
// the vehicle. The part is relative to its vehicle, as the parts that the sync
// itself writes: without a pair it follows the blend of the vehicle, and a part
// that lies still jumps by the step of the vehicle in each present. The hook of
// SetLocalToWorld calls this before the write. A new part takes its place on
// the vehicle, which it had until now, as the pose of the tick before.
void record_body(State& s, std::uint32_t hierarchy, std::uint32_t node) {
    Vehicle* v = nullptr;
    for (unsigned i = 0; i < s.vehicles && !v; ++i)
        if (s.vehicle[i].hierarchy == hierarchy) v = &s.vehicle[i];
    if (!v || node >= max_member_node) return;
    if (!v->slot[node]) {
        record(s, *v, hierarchy, node, kind_world);
        if (!v->slot[node]) return;
        Member& m = v->member[v->slot[node] - 1];
        const std::uint32_t parents = vm_read32(hierarchy + hierarchy_parent);
        m.parent = parents ? vm_read32(parents + node * 4) : node;
        m.body = true;
        read_floats(member_address(m), matrix_floats, m.p1.v);
        m.has_p1 = m.parent != node;
    }
    Member& m = v->member[v->slot[node] - 1];
    m.last = kind_world;
    m.placed = s.syncs;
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
    std::uint32_t object = 0, state_address = 0;
    if (index < max_vehicles) {
        const std::uint32_t owner = vm_read32(static_cast<std::uint32_t>(ctx->gpr[2]) - toc_vehicle_owner);
        if (owner) {
            const std::uint32_t system = vm_read32(owner);
            s.debug_system = system;
            if (system) {
                const std::uint32_t state = system + id * state_stride + static_cast<std::uint32_t>(state_bias);
                s.debug_state = state;
                object = vm_read32(state + state_object);
                state_address = state;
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
    v->state = state_address;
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

Presentation& presentation(State& s) {
    if (!s.presentation) s.presentation = std::make_unique<Presentation>();
    return *s.presentation;
}

// Mode 3, after the character update of a pass: the base and the scene nodes of
// each rider of the last sync. The sync puts the base of a rider on the bike,
// and the character update moves the base of a thrown rider to its ragdoll. A
// frame with a tick moves p1 to p0 in its first pass, as the sync does. A rider
// without the update of the sync before has no pair.
void capture_trees(State& s) {
    Presentation& p = presentation(s);
    for (unsigned i = 0; i < s.riders; ++i) {
        const std::uint32_t self = s.rider[i].self;
        if (s.rider[i].seen) capture_rider(s.rider[i], s.tick);
        Tree* t = nullptr;
        for (Tree& candidate : p.tree)
            if (candidate.self == self) t = &candidate;
        for (Tree& candidate : p.tree)
            if (!t && (!candidate.self || candidate.sync + 1 < s.syncs)) t = &candidate;
        if (!t) continue;
        const std::uint32_t scene = vm_read32(self + rider_scene);
        const std::uint32_t hierarchy = scene ? scene + scene_hierarchy : 0;
        const std::uint32_t resource = hierarchy ? vm_read32(hierarchy + hierarchy_resource) : 0;
        const unsigned nodes = resource ? vm_read32(resource + resource_node_count) : 0;
        if (t->self != self || t->hierarchy != hierarchy || t->nodes != nodes || t->sync + 1 < s.syncs)
            t->has_p0 = t->has_p1 = false;
        t->self = self;
        t->hierarchy = hierarchy;
        t->nodes = nodes;
        t->sync = s.syncs;
        if (!nodes || nodes > max_tree_nodes) {
            t->has_p0 = t->has_p1 = false;
            continue;
        }
        if (s.tick) {
            std::memcpy(t->p0, t->p1, nodes * sizeof t->p0[0]);
            t->has_p0 = t->has_p1;
        }
        const std::uint32_t local = vm_read32(hierarchy + hierarchy_local);
        for (unsigned node = 0; node < nodes; ++node)
            read_floats(local + node * matrix_bytes, matrix_floats, t->p1[node].v);
        t->has_p1 = true;
    }
}

// Mode 3: the scene nodes of the riders in the evaluate window. The flag of
// the hierarchy goes up, so the evaluate reads the blended matrices.
void blend_trees(State& s, HierarchyScratch& h, float a) {
    Presentation& p = presentation(s);
    for (unsigned i = 0; i < s.riders; ++i) {
        const Rider& r = s.rider[i];
        if (!r.seen || (r.has_p0 && far_step(s, r.base_p0, r.base_p1))) continue;
        for (const Tree& t : p.tree) {
            if (t.self != r.self || t.sync != s.syncs || !t.has_p0) continue;
            const std::uint32_t local = vm_read32(t.hierarchy + hierarchy_local);
            save_hierarchy_flag(h, t.hierarchy);
            for (unsigned node = 0; node < t.nodes; ++node) {
                const std::uint32_t address = local + node * matrix_bytes;
                if (!save_hierarchy_matrix(h, address)) break;
                h.written += blend_pose(address, t.p0[node].v, a);
            }
            vm_write8(t.hierarchy + hierarchy_flag, 1);
        }
    }
}

// The local matrix of the node that holds the pose of the vehicle.
std::uint32_t vehicle_node(const Vehicle& v) {
    return vm_read32(v.hierarchy + hierarchy_local) + vm_read32(v.component + component_node) * matrix_bytes;
}

// out = a * b, with rows as vectors: first a, then b.
void multiply(const Matrix& a, const Matrix& b, Matrix& out) {
    for (unsigned row = 0; row < 4; ++row)
        for (unsigned column = 0; column < 4; ++column) {
            float sum = 0;
            for (unsigned k = 0; k < 4; ++k) sum += a.v[row * 4 + k] * b.v[k * 4 + column];
            out.v[row * 4 + column] = sum;
        }
}

// The inverse of a turn and a translation.
void invert(const Matrix& m, Matrix& out) {
    out = Matrix{};
    for (unsigned i = 0; i < 3; ++i)
        for (unsigned j = 0; j < 3; ++j) {
            out.v[i * 4 + j] = m.v[j * 4 + i];
            out.v[12 + i] -= m.v[12 + j] * m.v[i * 4 + j];
        }
    out.v[15] = 1.0f;
}

const Member* member_of(const Vehicle& v, std::uint32_t node) {
    return node < max_member_node && v.slot[node] ? &v.member[v.slot[node] - 1] : nullptr;
}

// The world matrix of a node: its local matrix times those of its parents.
// `pose` 0 takes p0 of the members, 1 takes p1, and 2 the matrices that the
// hierarchy holds now. False when a member has no such pose.
constexpr unsigned pose_shown = 2;
bool world_of(const Vehicle& v, std::uint32_t node, unsigned pose, Matrix& out) {
    const std::uint32_t local = vm_read32(v.hierarchy + hierarchy_local);
    const std::uint32_t parents = vm_read32(v.hierarchy + hierarchy_parent);
    if (!parents) return false;
    for (unsigned depth = 0; depth < max_tree_nodes; ++depth) {
        const Member* m = pose == pose_shown ? nullptr : member_of(v, node);
        Matrix own, sum;
        if (m && !(pose ? m->has_p1 : m->has_p0)) return false;
        if (m) own = pose ? m->p1 : m->p0;
        else read_floats(local + node * matrix_bytes, matrix_floats, own.v);
        if (depth) {
            multiply(out, own, sum);
            out = sum;
        } else {
            out = own;
        }
        const std::uint32_t parent = vm_read32(parents + node * 4);
        if (parent == node) return finite_all(out.v, matrix_floats);
        node = parent;
    }
    return false;
}

// True when the axes have the length 1 and stand at right angles: invert works.
bool rigid(const Matrix& m) {
    float length[3], q[4];
    bool mirrored = false;
    if (!turn_of(m.v, length, q, mirrored)) return false;
    return std::fabs(length[0] - 1.0f) < 1e-2f && std::fabs(length[1] - 1.0f) < 1e-2f && std::fabs(length[2] - 1.0f) < 1e-2f;
}

// Mode 3, after the capture: a part that broke off since the tick before is its
// own root (Hierarchy::Disconnect 0x0085BC4C), and one that went back on has its
// parent again. Its p1 is relative to the new parent and its p0 to the old one,
// so a blend of the two is no place at all. Here p0 becomes the same place in
// the world relative to the new parent. The nodes go up from the root. A step
// that is no drive has no pair.
void follow_parents(const State& s, Vehicle& v) {
    const std::uint32_t parents = vm_read32(v.hierarchy + hierarchy_parent);
    if (!parents) return;
    for (std::uint32_t node = 0; node < max_member_node; ++node) {
        if (!v.slot[node]) continue;
        Member& m = v.member[v.slot[node] - 1];
        const std::uint32_t was = m.parent, parent = vm_read32(parents + node * 4);
        m.parent = parent;
        if (!m.has_p0 || was == parent) continue;
        Matrix place = m.p0, base, back;
        bool found = was == node;
        if (!found && world_of(v, was, 0, base)) {
            multiply(m.p0, base, place);
            found = true;
        }
        if (found && parent != node) {
            found = world_of(v, parent, 0, base) && rigid(base);
            if (found) {
                const Matrix world = place;
                invert(base, back);
                multiply(world, back, place);
            }
        }
        m.has_p0 = found && finite_all(place.v, matrix_floats) && !far_step(s, place, m.p1);
        if (m.has_p0) m.p0 = place;
    }
}

// Mode 3: the loose parts of a wreck. The game writes such a part with
// SetLocalToWorld, relative to its vehicle. The vehicle drives away and turns,
// so the local matrix of a part that lies still changes with each tick. The
// blend of that matrix and the blend of the vehicle are two paths, and their
// product leaves the place of the part: the more, the farther the vehicle is.
// Here the part takes the blend of its two places in the world, relative to
// the vehicle that this present shows. The nodes go up from the root: a parent
// has its matrix before its children. `saved` is the count of the members with
// saved bytes.
constexpr float part_moved = 1e-3f;
void blend_free_parts(const State& s, const Vehicle& v, unsigned saved, float a) {
    for (std::uint32_t node = 0; node < max_member_node; ++node) {
        const Member* const part = member_of(v, node);
        if (!part || v.slot[node] > saved || part->last != kind_world || !part->has_p0) continue;
        bool moved = false;
        for (unsigned i = 0; i < matrix_floats && !moved; ++i) moved = std::fabs(part->p1.v[i] - part->p0.v[i]) > part_moved;
        const std::uint32_t parents = vm_read32(v.hierarchy + hierarchy_parent);
        const std::uint32_t parent = parents ? vm_read32(parents + part->node * 4) : part->node;
        Matrix from, to, shown, base, back, own;
        if (!moved || parent == part->node || !world_of(v, part->node, 0, from) || !world_of(v, part->node, 1, to) ||
            !world_of(v, parent, pose_shown, base) || !rigid(base))
            continue;
        if (far_step(s, from, to)) shown = to;
        else between(from.v, to.v, a, shown.v);
        invert(base, back);
        multiply(shown, back, own);
        if (finite_all(own.v, matrix_floats)) write_floats(member_address(*part), matrix_floats, own.v);
    }
}

// Mode 3, after the evaluate of the game: the place of each flame on the
// vehicle that this evaluate showed. The hierarchies still hold that pose.
void capture_flames(State& s, const ppu_context* ctx) {
    Presentation& p = presentation(s);
    p.flames = 0;
    const std::uint32_t cell = vm_read32(static_cast<std::uint32_t>(ctx->gpr[2]) - toc_flames);
    const std::uint32_t manager = cell ? vm_read32(cell) : 0;
    const std::uint32_t first = manager ? vm_read32(manager + flames_begin) : 0;
    if (!first) return;
    for (unsigned i = 0; i < s.vehicles; ++i) {
        const Vehicle& v = s.vehicle[i];
        if (!v.seen || !v.state) continue;
        Matrix shown, back, live;
        read_floats(vehicle_node(v), matrix_floats, shown.v);
        invert(shown, back);
        for (unsigned k = 0; k < flames_per_vehicle; ++k) {
            const std::uint32_t index = vm_read32(v.state + state_flames + k * 4);
            if (index == ~0u) continue;
            const std::uint32_t object = vm_read32(first + index * flame_stride + flame_object);
            if (!object) continue;
            Flame& flame = p.flame[p.flames++];
            flame.hierarchy = object + scene_hierarchy;
            flame.node = vm_read32(vm_read32(vm_read32(object) + object_model));
            flame.vehicle = v.index;
            read_floats(vm_read32(flame.hierarchy + hierarchy_local) + flame.node * matrix_bytes, matrix_floats, live.v);
            multiply(live, back, flame.place);
        }
    }
}

// Mode 3, a frame between two ticks: the flames follow the blended vehicles.
void place_flames(State& s, HierarchyScratch& h) {
    const Presentation& p = presentation(s);
    for (unsigned i = 0; i < p.flames; ++i) {
        const Flame& flame = p.flame[i];
        for (unsigned k = 0; k < s.vehicles; ++k) {
            if (s.vehicle[k].index != flame.vehicle) continue;
            const std::uint32_t address = vm_read32(flame.hierarchy + hierarchy_local) + flame.node * matrix_bytes;
            if (!save_hierarchy_matrix(h, address)) return;
            save_hierarchy_flag(h, flame.hierarchy);
            Matrix shown, live;
            read_floats(vehicle_node(s.vehicle[k]), matrix_floats, shown.v);
            multiply(flame.place, shown, live);
            write_floats(address, matrix_floats, live.v);
        }
    }
}

// The view record of the current camera, or 0.
std::uint32_t camera_record(const ppu_context* ctx) {
    const std::uint32_t cell = vm_read32(static_cast<std::uint32_t>(ctx->gpr[2]) - toc_camera_record);
    return cell ? vm_read32(cell) : 0;
}

bool camera_has_cut(const ppu_context* ctx) {
    const std::uint32_t cell = vm_read32(static_cast<std::uint32_t>(ctx->gpr[2]) - toc_camera_system);
    const std::uint32_t system = cell ? vm_read32(cell) : 0;
    return system && (vm_read32(system + camera_flags) & camera_cut) != 0;
}

// Mode 3, after the camera update of a pass. A cut or another camera drops p0:
// the present shows the new view.
void capture_camera(State& s, const ppu_context* ctx) {
    Camera& c = presentation(s).camera;
    const std::uint32_t record = camera_record(ctx);
    if (c.record != record || c.sync + 1 < s.syncs) c.has_p0 = c.has_p1 = false;
    c.record = record;
    c.sync = s.syncs;
    if (!record) return;
    if (s.tick) {
        c.p0 = c.p1;
        c.fov_p0 = c.fov_p1;
        c.has_p0 = c.has_p1;
    }
    if (camera_has_cut(ctx)) c.has_p0 = false;
    read_floats(record, 1, &c.fov_p1);
    read_floats(record + camera_matrix, matrix_floats, c.p1.v);
    c.has_p1 = true;
}

// Mode 3: the view of the render window. The end of the window restores it.
unsigned blend_camera(State& s, Scratch& w, float a) {
    const Camera& c = presentation(s).camera;
    if (!c.record || !c.has_p0 || c.sync != s.syncs || far_step(s, c.p0, c.p1)) return 0;
    unsigned written = 0;
    if (save_matrix(w, c.record + camera_matrix)) written += blend_pose(c.record + camera_matrix, c.p0.v, a);
    if (save_vector(w, c.record)) written += blend(c.record, 1, &c.fov_p0, a);
    return written;
}

// Mode 3, after PrepareForRender: the game made the bone matrices of the live
// pose for this Render. The pair is the last one of the frame before and this
// one. The game makes them again in each Render, so nothing restores them.
void blend_bones(State& s, std::uint32_t system) {
    Presentation& p = presentation(s);
    const std::uint32_t begin = vm_read32(system + characters_begin), end = vm_read32(system + characters_end);
    if (!begin || end <= begin) return;
    const float a = weight(s);
    const unsigned count = std::min<unsigned>((end - begin) / 4, max_riders);
    for (unsigned i = 0; i < count; ++i) {
        const std::uint32_t self = vm_read32(begin + i * 4);
        if (!self) continue;
        Bones* b = nullptr;
        for (Bones& candidate : p.bones)
            if (candidate.self == self) b = &candidate;
        for (Bones& candidate : p.bones)
            if (!b && (!candidate.self || candidate.present + 1 < s.presents)) b = &candidate;
        if (!b) continue;
        const std::uint32_t bones = vm_read32(self + rider_bones);
        const unsigned n = vm_read32(self + rider_bone_count);
        if (b->self != self || b->count != n || b->present + 1 < s.presents) b->has_p0 = b->has_p1 = false;
        b->self = self;
        b->count = n;
        b->present = s.presents;
        if (!bones || !n || n > max_bones) {
            b->has_p0 = b->has_p1 = false;
            continue;
        }
        if (s.ticked) {
            std::memcpy(b->p0, b->p1, n * sizeof b->p0[0]);
            b->has_p0 = b->has_p1;
        }
        for (unsigned k = 0; k < n; ++k) read_floats(bones + k * matrix_bytes, matrix_floats, b->p1[k].v);
        b->has_p1 = true;
        if (!s.frame_active || !b->has_p0) continue;
        for (unsigned k = 0; k < n; ++k) (void)blend(bones + k * matrix_bytes, matrix_floats, b->p0[k].v, a);
    }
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
        if (!v.seen || (v.has_p0 && far_step(s, v.transform_p0, v.transform_p1))) continue;
        if (v.object) {
            const std::uint32_t transform = transform_address(v), position = position_address(v);
            if (save_matrix(w, transform) && v.has_p0)
                w.written += blend_pose(transform, v.transform_p0.v, a);
            if (save_vector(w, position) && v.has_p0) w.written += blend(position, 4, v.position_p0, a);
        }
    }
    for (unsigned i = 0; i < s.riders; ++i) {
        Rider& r = s.rider[i];
        if (!r.seen || (r.has_p0 && far_step(s, r.base_p0, r.base_p1))) continue;
        const std::uint32_t second = r.self + rider_second, base = base_address(r);
        if (save_matrix(w, second) && r.has_p0) w.written += blend_pose(second, r.second_p0.v, a);
        if (save_matrix(w, base) && r.has_p0) w.written += blend_pose(base, r.base_p0.v, a);
    }
    if (presenting() && bit == render_bit) w.written += blend_camera(s, w, a);
    unsigned written = w.written;
    if (hierarchy) {
        for (unsigned i = 0; i < s.vehicles; ++i) {
            const Vehicle& v = s.vehicle[i];
            if (v.has_p0 && far_step(s, v.transform_p0, v.transform_p1)) continue;
            unsigned saved = 0;
            for (; saved < v.members; ++saved) {
                const Member& m = v.member[saved];
                const std::uint32_t address = member_address(m);
                if (!save_hierarchy_matrix(h, address)) break;
                save_hierarchy_flag(h, m.hierarchy);
                if (m.has_p0) h.written += blend_pose(address, m.p0.v, a);
            }
            if (presenting()) blend_free_parts(s, v, saved, a);
        }
        if (presenting()) blend_trees(s, h, a);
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

// The lifted evaluate of each hierarchy of the scratch: the world matrices from
// the local matrices that the hierarchy holds now. It clears the flag.
//
// Hierarchy::Evaluate 0x0085BEE0 adds the translation of the root of a node, and
// takes the root from a table. Hierarchy::Disconnect 0x0085BC4C makes a part
// that breaks off its own root and sets the topology flag. The evaluate of the
// game on the SPUs places the part and clears the flag, but the table keeps the
// old root. Without a new table this evaluate puts each loose part of a wreck
// at the place of its vehicle. With the topology flag set it makes the table
// first, from the parents.
void evaluate_hierarchies(State& s, ppu_context* ctx, const HierarchyScratch& h) {
    for (unsigned i = 0; i < h.flags; ++i) vm_write8(h.flag[i].hierarchy + hierarchy_flag, 1);
    for (unsigned i = 0; i < h.flags; ++i) vm_write8(h.flag[i].hierarchy + hierarchy_topology, 1);
    const std::uint64_t r3 = ctx->gpr[3], lr = ctx->lr;
    for (unsigned i = 0; i < h.flags; ++i) {
        ctx->gpr[3] = h.flag[i].hierarchy;
        func_0085BEE0(ctx);
        ++s.evaluate_calls;
        drain(ctx);
    }
    ctx->gpr[3] = r3;
    ctx->lr = lr;
}

// Final restore of the hierarchy nodes. The true local matrices go back. Each
// hierarchy is then dirty, and the lifted evaluate recomputes its world
// matrices and clears the flag. The game state is the state of a run without
// the interpolation.
void final_restore(State& s, ppu_context* ctx) {
    const std::int64_t start = steady_us();
    HierarchyScratch& h = *s.keep;
    for (unsigned i = 0; i < h.matrices; ++i) {
        // The game runs between its evaluate and the Render: a respawn there puts
        // each loose part back on its vehicle (VehicleComponent::ResetDamage
        // 0x0032C5F8), once. A node that no longer holds the shown bytes keeps
        // the new ones.
        const SavedNode& node = h.matrix[i];
        std::uint8_t now[matrix_bytes];
        copy_from_guest(now, node.address, matrix_bytes);
        if (!std::memcmp(now, node.shown, matrix_bytes)) copy_to_guest(node.address, node.bytes, matrix_bytes);
        else ++s.nodes_kept;
    }
    // A hierarchy that the game made dirty after its last evaluate stays dirty.
    // The evaluate of the game cleared the flags that its window saved. A frame
    // between two ticks has no such evaluate.
    for (unsigned i = 0; i < h.flags; ++i) {
        SavedFlag& f = h.flag[i];
        f.flag = vm_read8(f.hierarchy + hierarchy_flag) | (h.between ? f.flag : 0);
        f.topology = vm_read8(f.hierarchy + hierarchy_topology) | (h.between ? f.topology : 0);
    }
    evaluate_hierarchies(s, ctx, h);
    for (unsigned i = 0; i < h.flags; ++i) {
        if (h.flag[i].flag) vm_write8(h.flag[i].hierarchy + hierarchy_flag, h.flag[i].flag);
        if (h.flag[i].topology) vm_write8(h.flag[i].hierarchy + hierarchy_topology, h.flag[i].topology);
    }
    h.clear();
    s.hierarchy_pending = false;
    s.restore_us_last = static_cast<std::uint32_t>(std::max<std::int64_t>(0, steady_us() - start));
    s.restore_us_max = std::max(s.restore_us_max, s.restore_us_last);
}

// Mode 3, a frame between two ticks: the evaluate window of the game did not
// run, so the hierarchies take the pose of this present here. The final restore
// ends the window, as it ends the window of the game.
void evaluate_between(State& s, ppu_context* ctx) {
    advance_shown(s);
    begin_window(s, evaluate_bit, true);
    place_flames(s, *s.live);
    keep_shown(*s.live);
    s.live->between = true;
    std::swap(s.live, s.keep);
    s.hierarchy_pending = true;
    end_window(s, true);
    evaluate_hierarchies(s, ctx, *s.keep);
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
    print_matrix(rider ? base_address(*rider) : 0, rider != nullptr);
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

// One [pose-camera] line per present: the view, the scene root of the first
// rider and its first bone, as the present shows them.
void log_camera(const State& s, const ppu_context* ctx, std::int64_t since) {
    const std::uint32_t record = camera_record(ctx);
    if (!record) return;
    float fov = 0;
    read_floats(record, 1, &fov);
    std::fprintf(stderr, "[pose-camera] f=%llu present_us=%lld record=%08x cut=%u fov=%.4f m=",
                 static_cast<unsigned long long>(s.renders), static_cast<long long>(since), record,
                 camera_has_cut(ctx) ? 1u : 0u, fov);
    print_matrix(record + camera_matrix, true);
    // The rider of the first record: its scene root and its first bone.
    const std::uint32_t self = s.riders && s.rider[0].seen ? s.rider[0].self : 0;
    const std::uint32_t scene = self ? vm_read32(self + rider_scene) : 0;
    const std::uint32_t bones = self ? vm_read32(self + rider_bones) : 0;
    std::fprintf(stderr, " root=");
    print_matrix(scene ? world_address(scene + scene_hierarchy, 0) : 0, scene != 0);
    std::fprintf(stderr, " bone=");
    print_matrix(bones, bones != 0);
    std::fprintf(stderr, "\n");
}

// One [pose] line per vehicle and present. The position is the translation of
// the world matrix of the first node that SetLocalToWorld wrote: the position
// that this present shows. `alpha` is the unfinished tick of the plan of the
// frame. `a` is the weight of the windows of the frame.
void log_rows(State& s, const ppu_context* ctx) {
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
    log_camera(s, ctx, since);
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
    advance_shown(s);
    begin_window(s, bit, true);
    if (keep_hierarchy) keep_shown(*s.live);
    s.live->between = false;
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
    else if (presenting()) record_body(state(), static_cast<std::uint32_t>(ctx->gpr[3]), static_cast<std::uint32_t>(ctx->gpr[4]));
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
    if (character_tick::skip(ctx, game_original_pose_character_update)) {
        if (presenting()) capture_trees(state());
        return;
    }
    update_per_tick::count(update_per_tick::character);
    const bool track = tracking();
    if (track) character_started.fetch_add(1, std::memory_order_relaxed);
    if (presenting()) {
        // Mode 3: the update reads the true pose.
        game_original_pose_character_update(ctx);
        capture_trees(state());
    } else {
        run_window(ctx, character_bit, false, game_original_pose_character_update);
    }
    if (track) character_done.fetch_add(1, std::memory_order_relaxed);
}

// CameraSystem::Update 0x00217168.
void motorstorm_pose_camera_update(ppu_context* ctx) {
    // MS_UPDATE_PER_TICK: the camera runs once per tick.
    if (update_per_tick::between_ticks()) return;
    update_per_tick::count(update_per_tick::camera);
    if (!presenting()) {
        run_window(ctx, camera_bit, false, game_original_pose_camera_update);
        return;
    }
    // Mode 3: the springs read the true pose.
    const std::uint64_t toc = ctx->gpr[2];
    game_original_pose_camera_update(ctx);
    ctx->gpr[2] = toc;
    capture_camera(state(), ctx);
}

// ModuleManager::EvaluateWorldTransforms 0x00268724. The hierarchy nodes stay
// interpolated until the end of the render.
void motorstorm_pose_evaluate(ppu_context* ctx) {
    const bool track = tracking();
    if (track) evaluate_started.fetch_add(1, std::memory_order_relaxed);
    const std::uint64_t toc = ctx->gpr[2];
    run_window(ctx, evaluate_bit, true, game_original_pose_evaluate);
    ctx->gpr[2] = toc;
    if (presenting() && state().frame_active) capture_flames(state(), ctx);
    if (track) evaluate_done.fetch_add(1, std::memory_order_relaxed);
}

// CharacterSystem::PrepareForRender 0x005BB924, inside Render.
void motorstorm_pose_prepare_characters(ppu_context* ctx) {
    const std::uint32_t system = static_cast<std::uint32_t>(ctx->gpr[3]);
    game_original_pose_prepare_characters(ctx);
    if (presenting() && system) blend_bones(state(), system);
}

// The lifted Render ends with a tail call of MotorStormRender::audioUpdate
// 0x00271168: it leaves the function in g_trampoline_fn, and the caller of the
// hook runs it. The final restore calls lifted code and drains the trampoline,
// so it ran the audio update too early, with another r3 than the render
// object. The hook takes the call here and gives it back at its end: the audio
// then reads the true pose of the tick.
using TailCall = void (*)(void*);

TailCall take_tail() {
    const TailCall tail = g_trampoline_fn;
    g_trampoline_fn = nullptr;
    return tail;
}

// A frame between two ticks drops the audio update: its dt is 0 there, and the
// audio system divides by it (update_per_tick.h).
void give_tail(TailCall tail, bool between) {
    const bool audio = tail == reinterpret_cast<TailCall>(func_00271168);
    if (!between || !audio) g_trampoline_fn = tail;
}

// MotorStormRender::Render 0x00284564. The last consumer of the frame. Its
// end ends the frame of the pairs.
void motorstorm_pose_render(ppu_context* ctx) {
    // MS_MAIN_SPLIT=1: the command record of the RSX (MotorStormRender::Render
    // 0x00284564). It ends on both return paths.
    const MainSplitScope main_split_section(MS_SPLIT_RENDER);
    if (!tracking()) {
        game_original_pose_render(ctx);
        give_tail(take_tail(), update_per_tick::between_ticks());
        return;
    }
    State& s = state();
    // The flag ends here: a Render without an update of its own has no pair.
    const bool between = update_per_tick::between_ticks();
    update_per_tick::set_between(false);
    if (presenting() && between && s.held_pairs && !s.frame_active) {
        s.frame_active = true;
        evaluate_between(s, ctx);
    }
    const bool apply = s.frame_active;
    ++s.presents;
    if (apply) begin_window(s, render_bit, !s.hierarchy_pending);
    game_original_pose_render(ctx);
    const TailCall tail = take_tail();
    learn_shown_gap(s);
    if (logging()) log_rows(s, ctx);
    if (apply) end_window(s, false);
    if (s.hierarchy_pending) final_restore(s, ctx);
    // The end of the frame. A Render without a sync shows the live bytes and
    // writes none: the pairs belong to the frame of their sync.
    s.held_pairs = apply;
    s.frame_active = false;
    s.ticked = false;
    s.shown_runs = s.shown_ready;
    s.shown_ready = false;
    give_tail(tail, between);
}
