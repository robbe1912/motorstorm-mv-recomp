// Parts of the game that count its frames keep the pace of the console.
//
// The console drew 30 frames per second, and some parts of the game count the calls
// of their update as time. At a higher frame rate they ran too fast. A hook gives
// each object 30 counted calls per second, on the clock of the real-time timer of the
// game (T3 of GlobalVars), which also runs while the race is paused.
//
// A call between two of them either does not run at all:
//  - VehicleComponent::AmbientSplat (0x320780): one new spot of mud on a vehicle per
//    call.
//  - VehicleMud::Render (0x6E3474): draws the new mud and dents of a vehicle on the
//    six sides of its mud map. What waits is drawn by the next counted call. Each
//    32nd call also takes some mud off again.
//  - GagActionDamage::Update (0x198A90): one hit on the vehicle per call.
//  - GameVehicleSystem::LogicUpdate (0x651E04): only counts down the constraints
//    between two vehicles, and ends those that are over.
//  - AIRaceGod::FadeoutBoostExention (0x14DAE8): takes 0.05 off the volume of the two
//    sounds of a long boost.
// or it runs and its counter goes back:
//  - VehicleComponent::onMsgUpdate (0x3373CC): the strong start of a boost lasts 30
//    calls, and the blur of a boost comes and goes by a fixed amount per call.
//  - VehicleComponent::onMsgGetGhostedFlash (0x321438): a vehicle that came back to
//    the track is not drawn in every second call.
//  - OsdSystemComponent::UpdateTemperatureGauge (0x4BFA60): place and brightness of
//    the boost gauge when it shakes.
//  - OsdSystemComponent::DisplayBloomFlash (0x4BFCB8): a flash of 16 calls.
//  - GagActionOnStartLine::revEngine (0x1AF474): the AI plays recorded patterns of the
//    accelerator, one value per call; ::Update (0x1AF7CC): the calls until it starts.
//  - GagActionLockWheels::Update (0x1A83F0), GagActionIndecision::UpdateTime
//    (0x1A6B50): the length of the action in calls.
//  - GagActionStayInverted::Update (0x1D13C8): a vehicle that lies on its roof for more
//    than 120 calls.
//  - OsdSystemComponent::ShowRacePosition (0x4C5790), and the one for other modes
//    (0x4C5F54): the place changes no sooner than 30 calls after its last change.
//  - OsdSystemComponent::onMsgPostScriptEvent (0x4D32DC): the menu after a race goes away
//    after 150 calls without a button, a list after 250.
//  - VehicleComponent::BulbState (0x325358): the brake lights of the other vehicles go on
//    after 4 calls and off after 7.
//  - ExhaustFlame::Process (0x317BCC): a new random length of the flame of a boost.
//
// A frame of 1/30 s or more counts each time, so a game at 30 frames per second does
// what it did. MS_CONSOLE_FRAMES=0, or MS_FRAME_TIME=0, counts each call.
// MS_CONSOLE_FRAMES_LOG=1 writes the calls and the counted calls every 10 seconds.
// Guest addresses are those of the debug ELF. The game calls all of them on its main
// thread.
#include "ppu_recomp.h"
#include "console_pace.h"
#include "pause_settings.h"
#include <cstdint>

void game_original_ambient_splat(ppu_context*);
void game_original_vehicle_mud_render(ppu_context*);
void game_original_vehicle_update(ppu_context*);
void game_original_gag_damage_update(ppu_context*);
void game_original_vehicle_logic_update(ppu_context*);
void game_original_ghosted_flash(ppu_context*);
void game_original_temperature_gauge(ppu_context*);
void game_original_bloom_flash(ppu_context*);
void game_original_gag_rev_engine(ppu_context*);
void game_original_gag_start_line_update(ppu_context*);
void game_original_gag_lock_wheels_update(ppu_context*);
void game_original_gag_indecision_time(ppu_context*);
void game_original_gag_stay_inverted_update(ppu_context*);
void game_original_race_position(ppu_context*);
void game_original_race_position_of(ppu_context*);
void game_original_osd_script_event(ppu_context*);
void game_original_bulb_state(ppu_context*);
void game_original_boost_sound_fade(ppu_context*);
void game_original_exhaust_flame(ppu_context*);

namespace {
using console_pace::enabled;
using console_pace::load;
using console_pace::store;
enum Part : unsigned { splat, mud, vehicle, damage, constraints, ghost, gauge, bloom, rev, start_line, lock_wheels, indecision, inverted, place, menu, bulbs, roar, flame, part_count };
const char* const kNames[part_count] = {"splat", "mud", "vehicle", "damage", "constraints", "ghost", "gauge", "bloom", "rev", "start", "lock", "indecision", "inverted", "place", "menu", "bulbs", "roar", "flame"};
constexpr std::uint32_t kGaugeOffset = 0x1013AA80, kGaugeAlpha = 0x10065B24;
constexpr std::uint32_t kGlobalSettings = 0x10138E48;               // g_pGlobalSettings
constexpr std::uint32_t kBlurRise = 0xB4, kBlurFall = 0xB8;         // of GlobalSettings, per call
constexpr std::uint32_t kStrongBoost = 0x440;                       // of VehicleComponent: calls until its end
constexpr std::uint32_t kRenderSystem = 0x68, kMudNumber = 0x64C;   // of VehicleMud
constexpr std::uint32_t kPresented = 0x2B0;                         // of RenderSystem: frames
constexpr std::uint32_t kFlameMin = 0x10063A2C, kFlameMax = 0x10063A30; // flame_min_size, flame_max_size
constexpr std::uint32_t kBurns = 0xC;                               // of ExhaustFlame
constexpr std::uint32_t kPlayer = 0x134, kBrakeCalls = 0x500;       // of VehicleComponent
constexpr std::uint32_t kIdleCalls[] = {0x794, 0x798};              // of OsdSystemComponent: a list, the menu after a race

console_pace::Log<part_count> frames_log("pace", kNames);

// True when the call is one that the console counted. Each object has its own pace.
// `calls` gets the number of the counted calls of the object, and 0 when each call counts.
bool counted(Part part, const ppu_context* context, std::uint32_t* calls = nullptr) {
    std::int64_t now;
    if (calls) *calls = 0;
    if (!enabled() || !console_pace::real_time(now)) return true;
    static struct Entry { std::uint32_t object; Part part; std::uint32_t calls; console_pace::Pace pace; } entries[1024];
    const std::uint32_t object = static_cast<std::uint32_t>(context->gpr[3]), mixed = (object >> 4) * 0x9E3779B1u + part * 0x61C88647u;
    Entry* entry = &entries[mixed >> 22];
    bool known = false;
    for (std::uint32_t i = 0; i < 32 && !known; i++) { // no place: the entry that was not used for the longest time
        Entry& e = entries[((mixed >> 22) + i) & 1023u];
        known = e.object == object && e.part == part;
        if (known || e.pace.time < entry->pace.time) entry = &e;
    }
    const bool result = entry->pace.step(!known, now);
    if (!known) {
        entry->object = object;
        entry->part = part;
        // The vehicles take turns: their mud is not drawn in the same frame.
        if (part == mud) entry->pace.owed = static_cast<std::int64_t>(mixed) % console_pace::kTick;
    }
    entry->calls += result;
    if (calls) *calls = entry->calls;
    frames_log.add(part, result);
    return result;
}

// Runs the function. Not counted, a counter that made one step goes back: true then.
bool held(Part part, ppu_context* context, void (*original)(ppu_context*), std::uint32_t offset, std::int32_t step) {
    const std::uint32_t at = static_cast<std::uint32_t>(context->gpr[3]) + offset, before = load(at);
    const bool frame = counted(part, context);
    original(context);
    if (frame || load(at) != before + static_cast<std::uint32_t>(step)) return false;
    store(at, before);
    return true;
}
}

void motorstorm_ambient_splat(ppu_context* context) {
    if (counted(splat, context)) game_original_ambient_splat(context);
}
void motorstorm_vehicle_mud_render(ppu_context* context) {
    const std::uint32_t object = static_cast<std::uint32_t>(context->gpr[3]);
    std::uint32_t calls;
    if (!counted(mud, context, &calls)) return;
    // The game takes mud off when (presented frames + number of the vehicle) & 31 is 0. At a
    // steady 60 or 120 frames per second that frame is always or never a counted one, so the
    // counted calls take the place of the presented frames.
    const std::uint32_t number = load(object + kMudNumber);
    if (calls) store(object + kMudNumber, number + calls - load(load(object + kRenderSystem) + kPresented));
    game_original_vehicle_mud_render(context);
    store(object + kMudNumber, number);
}
void motorstorm_vehicle_update(ppu_context* context) {
    if (counted(vehicle, context)) return game_original_vehicle_update(context);
    // The call takes 1 off the counter of the strong start, and at 0 the normal boost begins.
    // So the counter goes up before the call, and back when the call left it alone.
    const std::uint32_t at = static_cast<std::uint32_t>(context->gpr[3]) + kStrongBoost, left = load(at), settings = load(kGlobalSettings);
    const bool strong = static_cast<std::int32_t>(left) > 0;
    std::uint32_t rise = 0, fall = 0;
    if (strong) store(at, left + 1);
    if (settings) {
        rise = load(settings + kBlurRise);
        fall = load(settings + kBlurFall);
        store(settings + kBlurRise, 0);
        store(settings + kBlurFall, 0);
    }
    game_original_vehicle_update(context);
    if (settings) {
        store(settings + kBlurRise, rise);
        store(settings + kBlurFall, fall);
    }
    if (strong && load(at) == left + 1) store(at, left);
}
void motorstorm_gag_damage_update(ppu_context* context) {
    if (counted(damage, context)) game_original_gag_damage_update(context);
    else context->gpr[3] = 0; // it goes on
}
void motorstorm_vehicle_logic_update(ppu_context* context) {
    if (counted(constraints, context)) game_original_vehicle_logic_update(context);
}

void motorstorm_ghosted_flash(ppu_context* context) { held(ghost, context, game_original_ghosted_flash, 0x110, 1); }
void motorstorm_temperature_gauge(ppu_context* context) {
    const std::uint32_t x = load(kGaugeOffset), y = load(kGaugeOffset + 4), alpha = load(kGaugeAlpha);
    if (!held(gauge, context, game_original_temperature_gauge, 0x704, 1)) return;
    store(kGaugeOffset, x);
    store(kGaugeOffset + 4, y);
    store(kGaugeAlpha, alpha);
}
void motorstorm_bloom_flash(ppu_context* context) { held(bloom, context, game_original_bloom_flash, 0x698, 1); }
void motorstorm_gag_rev_engine(ppu_context* context) { held(rev, context, game_original_gag_rev_engine, 0x88, 1); }
// The answer is 0 while the action goes on, but 1 for UpdateTime.
void motorstorm_gag_start_line_update(ppu_context* context) {
    if (held(start_line, context, game_original_gag_start_line_update, 0x74, -1)) context->gpr[3] = 0;
}
void motorstorm_gag_lock_wheels_update(ppu_context* context) {
    if (held(lock_wheels, context, game_original_gag_lock_wheels_update, 0x74, -1)) context->gpr[3] = 0;
}
void motorstorm_gag_indecision_time(ppu_context* context) {
    if (held(indecision, context, game_original_gag_indecision_time, 0x6C, -1)) context->gpr[3] = 1;
}
void motorstorm_gag_stay_inverted_update(ppu_context* context) { held(inverted, context, game_original_gag_stay_inverted_update, 0x7C, 1); }
void motorstorm_race_position(ppu_context* context) { held(place, context, game_original_race_position, 0x79C, 1); }
void motorstorm_race_position_of(ppu_context* context) { held(place, context, game_original_race_position_of, 0x79C, 1); }
void motorstorm_osd_script_event(ppu_context* context) {
    const std::uint32_t object = static_cast<std::uint32_t>(context->gpr[3]), before[] = {load(object + kIdleCalls[0]), load(object + kIdleCalls[1])};
    const bool frame = counted(menu, context);
    (pause_settings::event ? pause_settings::event : game_original_osd_script_event)(context); // a button starts the count again at once
    for (unsigned i = 0; !frame && i < 2; i++)
        if (load(object + kIdleCalls[i]) == before[i] + 1) store(object + kIdleCalls[i], before[i]);
}
void motorstorm_bulb_state(ppu_context* context) {
    const std::uint32_t object = static_cast<std::uint32_t>(context->gpr[3]);
    // The call counts and then looks at the number (above 3: on), so the number makes its
    // step back before the call. Braking adds 1 up to 10, and else 1 goes off down to 0.
    if (!vm_base[object + kPlayer] && !counted(bulbs, context)) {
        const std::int32_t calls = static_cast<std::int32_t>(load(object + kBrakeCalls));
        const bool brakes = context->gpr[4] != 0;
        if (brakes ? calls < 10 : calls > 0) store(object + kBrakeCalls, static_cast<std::uint32_t>(brakes ? calls - 1 : calls + 1));
    }
    game_original_bulb_state(context);
}
void motorstorm_boost_sound_fade(ppu_context* context) {
    if (counted(roar, context)) game_original_boost_sound_fade(context);
}
void motorstorm_exhaust_flame(ppu_context* context) {
    const std::uint32_t object = static_cast<std::uint32_t>(context->gpr[3]);
    std::uint32_t calls = 0;
    if (vm_base[object + kBurns] && !console_pace::paused()) counted(flame, context, &calls);
    if (!calls || console_pace::frames() == 1.0) return game_original_exhaust_flame(context); // the game chooses
    // The function draws a length between two numbers. Both get the length of this step,
    // which is a random number made from the flame and the step.
    const console_pace::Borrowed least(kFlameMin), most(kFlameMax);
    std::uint32_t mixed = (object >> 4) * 0x9E3779B1u ^ calls * 0x85EBCA77u;
    mixed = (mixed ^ mixed >> 15) * 0x2C1B3C6Du;
    mixed = (mixed ^ mixed >> 12) * 0x297A2D39u;
    mixed ^= mixed >> 15;
    const float from = console_pace::load_float(kFlameMin), to = console_pace::load_float(kFlameMax);
    const float length = from + (to - from) * (static_cast<float>(mixed >> 8) / 16777216.0f);
    console_pace::store_float(kFlameMin, length);
    console_pace::store_float(kFlameMax, length);
    game_original_exhaust_flame(context);
}
