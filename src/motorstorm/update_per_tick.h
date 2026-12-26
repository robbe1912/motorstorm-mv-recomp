// MS_UPDATE_PER_TICK and MS_UPDATE_LOG (issue 333): MotorStorm::Update
// 0x004EBD10 once per tick.
//
// The console ran one simulation tick per game frame, so every system of the
// game update ran once per tick. With one clock for all (MS_FRAME_TICKS=1
// MS_PHYSICS_HZ=30) a host frame runs 0, 1, 2 or more ticks: the Havok step
// runs once per tick (vehicle_step_log.cpp) and the rest of the update runs
// once per frame. With the switch on, the wrapper of MotorStorm::Update runs
// the lifted update once per tick of the plan that the Havok entry of the
// frame takes. A pass gets the time of one tick: f1 of the call, the step
// word of T1 and the 1/30 s words. The Havok entry of a pass runs one tick
// (updatePass in vehicle_step_log.cpp).
//
// Each pass enters the lifted update with the construct in r3. The lifted
// update returns void and leaves the r3 of its last call in the context:
// GAMEFLOWMANAGER::onMsgUpdate returns with the Timer of the game flow
// manager, which is not a construct. The game passes the construct in r3 at
// each frame (ConstructManager::Update 0x004E78F0). The wrapper does the same
// before each pass.
//
// A frame between two ticks (a plan without a tick in the unpaused race) runs
// no pass. The lifted update then skips all its systems but the camera, and
// the springs of the camera would take a step for each frame. The hook of
// CameraSystem::Update (pose_interpolation.cpp) leaves that step out: the
// camera runs once per tick, as each other system.
//
// The loop runs in the window of the race only: the countdown and the race of
// the game flow. The menus, the load of a level and the placement of the
// vehicles keep the update once per frame. The window and the pause and rate
// tests are in src/motorstorm/update_per_tick.cpp.
//
// What stays per frame: the camera of a paused game, the frame words, the pad,
// the render record and the present.
//
// The pad update writes a press as a flag of one frame. A press on a frame
// between two ticks waits for the next tick (press_hold and press_give).
//
// The audio (MotorStormRender::audioUpdate 0x00271168) does not run on a frame
// between two ticks. Its dt is the step of T1, which is 0 there, and
// Listener::SetFrameTime 0x005D0860 divides by it for the doppler of each
// sound. The hook of MotorStormRender::Render drops it (pose_interpolation.cpp).
//
// The header holds the state that the host files read: the pass of the
// wrapper on the calling thread, and the counters of MS_UPDATE_LOG. It also
// declares the entry of the module. The switch, the loop of the wrapper and
// the [update] line are in src/motorstorm/update_per_tick.cpp. The header
// needs the name of the guest context type only: the lifted ppu_recomp.h and
// the stand-ins of the host checks define a struct ppu_context.
//
// MS_UPDATE_LOG=1 prints one [update] line per second of host time, from the
// loop and from the plain body. The fields passes, ticks, havok, sync, char,
// cam, flow and publish count the calls of a system in the second; loop and
// fallback count the frames of the loop and the frames with the plain body.
// argfix counts the passes whose r3 was not the construct before the wrapper
// set it, and presses the button presses that waited for a tick. The contract "once per tick" holds for a system when its field
// equals `ticks` in each line of the race.

#pragma once
#include <atomic>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <stdexcept>

struct ppu_context;

namespace update_per_tick {

enum Field : unsigned {
    passes,     // calls of the lifted update through the wrapper
    ticks,      // ticks of the plans that the Havok entries ran
    havok,      // calls of HavokSystem::Update 0x004F05D0
    sync,       // calls of MotorStormRender::SyncWorldTransforms 0x0026C4F8
    character,  // calls of the lifted CharacterSystem::Update 0x005BB7A4
    camera,     // calls of the lifted CameraSystem::Update 0x00217168
    flow,       // calls of GAMEFLOWMANAGER::onMsgUpdate 0x00390BD4
    publish,    // publications of the present plan
    argfix,     // passes that did not start with the construct in r3
    presses,    // button presses of a frame between two ticks, given to a tick

    loop,       // frames of the loop of the wrapper
    fallback,   // frames with the plain body while the switch is on
    field_count
};

namespace detail {

// The counters of the fields of the [update] line.
inline std::atomic<std::uint64_t> counts[field_count]{};
// The pass of the loop of the wrapper on this thread: -1 outside the loop.
inline thread_local std::int64_t pass = -1;
// True from the update of a frame between two ticks to the next update.
inline thread_local bool between = false;

} // namespace detail

// The module: MS_UPDATE_PER_TICK (an unset value or 0 is off; another value
// than 1 throws at the first read; on, the switch needs the plan of whole
// ticks and refuses the per-tick character switches and the arm ragdoll tick
// switches).
[[nodiscard]] bool on();
// The entry of the wrapper of the lifted update. dt is f1 of the call: the
// time of all the ticks of the frame. Off, the module calls the lifted update
// once with dt. On, the module takes the plan of the frame before the Havok
// entry does and, in the window of the race, calls the lifted update once per
// tick with the time of one tick. Outside the window it calls the lifted
// update once with dt.
void run(ppu_context* context, float dt);
// The [update] line, when one second of host time passed. The frame thread
// calls it after the loop of passes and after the plain body.
void line();
// The frame bookkeeping of vehicle_step_log.cpp: the Havok frame opens before
// the first pass, and the present plan is published after the last pass.
void vehicle_step_update_open();
void vehicle_step_update_publish(unsigned ticks);

// MS_UPDATE_LOG: an unset value or 0 is off. Another value than 1 throws at
// the first read.
inline bool logging() {
    static const bool value = [] {
        const char* mode = std::getenv("MS_UPDATE_LOG");
        if (mode && std::strcmp(mode, "0") && std::strcmp(mode, "1"))
            throw std::runtime_error("MS_UPDATE_LOG must be 0 or 1");
        return mode && std::strcmp(mode, "0") != 0;
    }();
    return value;
}

// True inside a pass of the loop of the wrapper; true inside a pass after
// the first. The module sets the pass before a pass and ends it after the
// last pass.
inline bool pass_active() { return detail::pass >= 0; }
inline bool later_pass() { return detail::pass > 0; }
inline void set_pass(unsigned tick) { detail::pass = static_cast<std::int64_t>(tick); }
inline void end_pass() { detail::pass = -1; }
// True in a frame between two ticks: the switch is on, the race runs, and the
// plan of the frame has no tick. The last sync still holds.
inline bool between_ticks() { return detail::between; }
inline void set_between(bool value) { detail::between = value; }

// Adds to a field of the [update] line.
inline void count(Field field, std::uint64_t n = 1) {
    if (logging()) detail::counts[field].fetch_add(n, std::memory_order_relaxed);
}

} // namespace update_per_tick
