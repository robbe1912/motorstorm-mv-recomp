// Numbers that the game uses once per frame, for the time of the frame.
//
// Some functions of the game move a value by a fixed amount, or by a fixed part of the
// way that is left, in each call. The console called them 30 times per second, and at a
// higher frame rate the values moved too fast. A wrapper gives such a function its
// numbers for this frame and puts the old ones back: an amount becomes amount x f, a
// part becomes 1 - (1 - part)^f. f is the step of the real-time timer of the game (T3)
// in frames of the console, at most 1, so a game at 30 frames per second does what it
// did. The functions run in each frame.
//
//  - OsdSystemEntity::Update (0x4C1D50), GuiSystemComponent::UpdateAnims (0x4875F0): the
//    animations of the HUD take 1/60 s per call from a time mode that no timer has in a
//    race. The digits of the countdown, FINAL LAP and RACE OVER were gone too soon. The
//    brightness of FINAL LAP goes up by 0.08 and down by 0.8. In the menus T1 has that
//    time mode, and the animations get the measured step.
//  - CameraSystem::PivotCamera (0x1F1A30): the look to the side with the right stick
//    takes 0.2 of the way.
//  - CameraSystem::UpdateVehicleViewerCamera (0x20447C): the camera of the vehicle
//    choice takes 0.1, 0.05 or 0.01 of the way.
//  - ToneMapSetup::PassSetup (0x7400B0): the eye gets used to light and dark by a part
//    that the track gives, 0.2 for most.
//  - Character::UpdateDrivingState (0x2328EC): the hold of a rider rises by 10 in the
//    air and falls by 20 on the ground.
//  - VehicleComponent::UpdateContinualEffects (0x32BA58): the wind pushes a loose part
//    with 0.1 of the speed of its vehicle. In a pause the pushes added up: none then,
//    but at 30 frames per second the pause stays as it was.
//  - MotorStormRender::audioUpdate (0x271168): the engine of the player comes back by
//    0.0125 after a boost, the wheels of the others fade by 0.1.
//  - VehicleSoundParams::Evaluate (0x8B4318): the engine of a bike or an ATV of the
//    player loses 0.005 in the air.
//
// And the other way round: the explosion of a vehicle makes its particles in one frame,
// rate x step of them, so at 150 frames per second only a fifth came out.
//  - ParticleEffects::Imp::Generate (0x3EE708) starts the four effects of
//    VehicleComponent::DoDeathExplosion, and ParticleSystem::Source (0x70EB78) gets
//    their rate / f. The step is that of the particles, which is one frame old.
//
// AudioCallbacks::OnAudioPostUpdate (0x453588) stays as it is: a scraping sound rises by
// 0.1 and falls by 0.05, and the 0.1 is also the threshold of another sound.
//
// MS_CONSOLE_FRAMES=0, or MS_FRAME_TIME=0, leaves all numbers alone.
// MS_CONSOLE_FRAMES_LOG=1 writes a [rates] line every 10 seconds: for each function the
// calls that got other numbers, and all its calls. Guest addresses are those of the
// debug ELF. The game calls all of them on its main thread.
#include "ppu_recomp.h"
#include "console_pace.h"
#include "ghost_effects.h"
#include "guest_call.h"
#include <cmath>
#include <cstdint>
#include <initializer_list>

void game_original_osd_entity_update(ppu_context*);
void game_original_gui_anims_update(ppu_context*);
void game_original_pivot_camera(ppu_context*);
void game_original_vehicle_viewer_camera(ppu_context*);
void game_original_tone_map_setup(ppu_context*);
void game_original_driving_state(ppu_context*);
void game_original_continual_effects(ppu_context*);
void game_original_audio_update(ppu_context*);
void game_original_vehicle_sound(ppu_context*);
void game_original_particle_generate(ppu_context*);
void game_original_particle_source(ppu_context*);

namespace {
using console_pace::load;
using console_pace::store;

enum Function : unsigned { hud, menus, look, viewer, exposure, rider, wind, sounds, engine, wreck, function_count };
const char* const kNames[function_count] = {"hud", "menus", "look", "viewer", "exposure", "rider", "wind", "sounds", "engine", "wreck"};
console_pace::Log<function_count> rates_log("rates", kNames);

enum Kind { amount, part };
struct Number { std::uint32_t at; Kind kind; };

// The numbers for this frame, until the end of the block.
class Numbers {
public:
    Numbers(Function function, double frames, std::initializer_list<Number> numbers) {
        rates_log.add(function, frames != 1.0);
        if (frames == 1.0) return;
        for (const Number& number : numbers) {
            kept[count] = {number.at, load(number.at)};
            const double value = console_pace::load_float(number.at);
            console_pace::store_float(number.at, static_cast<float>(number.kind == amount ? value * frames : 1.0 - std::pow(1.0 - value, frames)));
            count++;
        }
    }
    ~Numbers() { while (count) { count--; store(kept[count].at, kept[count].bits); } }
    Numbers(const Numbers&) = delete;
    Numbers& operator=(const Numbers&) = delete;

private:
    struct { std::uint32_t at, bits; } kept[3];
    unsigned count = 0;
};

// The step of the time mode at g_pConfig + 8, which the animations of the HUD read:
// 1/60 s. A race has 30 calls per second and T1 another mode (GlobalVars + 0), so there
// the animations run at half their speed. In the menus T1 has this mode, and they go by
// the clock. When T1 measures its time (step mode 1), nobody keeps the step up to date.
constexpr std::uint32_t kConfig = 0x10138D48, kConfigMode = 8, kStepMode = 0x1C;
class HudStep {
public:
    explicit HudStep(double frames) {
        const std::uint32_t globals = load(console_pace::kGlobalVars), config = load(kConfig);
        if (frames == 1.0 || !config) return;
        const std::uint32_t mode = config + kConfigMode, race = load(globals + console_pace::kRaceMode);
        double step = static_cast<double>(console_pace::load64(mode));
        if (race == globals) step *= frames;
        else if (race == mode && load(mode + kStepMode) == 1) step = std::fmin(step, frames * console_pace::kTick);
        else return;
        at = mode;
        kept = console_pace::load64(at);
        console_pace::store64(at, static_cast<std::uint64_t>(step + 0.5));
    }
    ~HudStep() { if (at) console_pace::store64(at, kept); }
    bool changed() const { return at != 0; }
    HudStep(const HudStep&) = delete;
    HudStep& operator=(const HudStep&) = delete;

private:
    std::uint32_t at = 0;
    std::uint64_t kept = 0;
};

std::uint32_t object(const ppu_context* context) { return static_cast<std::uint32_t>(context->gpr[3]); }

double burst = 1.0; // on top of the rate of a particle source
struct Burst { // for one call, also when it throws
    explicit Burst(double value) { burst = value; }
    ~Burst() { burst = 1.0; }
};

// ParticleSystem makes rate x step particles. The list of a frame got its step one frame
// before (ParticleEffects::Update keeps it at + 0xC4, in seconds): that of T1, with the
// time rate of a slow motion. The console had rate x 1/30 s x time rate.
double burst_of_frame() {
    const std::uint32_t globals = console_pace::enabled() ? load(console_pace::kGlobalVars) : 0, effects = globals ? load(0x10138D78) : 0;
    const std::uint32_t mode = globals ? load(globals + console_pace::kRaceMode) : 0;
    const double rate = mode ? console_pace::load_float(mode + 0x14) : 1.0, step = effects ? 1e6 * console_pace::load_float(effects + 0xC4) : 0.0;
    const double frames = console_pace::frames_of(rate > 0.01 && rate < 1.0 ? step / rate : step);
    return frames > 0 ? 1.0 / frames : 1.0;
}
}

void motorstorm_osd_entity_update(ppu_context* context) {
    const double frames = console_pace::frames();
    const HudStep step(frames);
    const Numbers numbers(hud, frames, {{0xE8BAD4, amount}, {0xE8BAD8, amount}});
    game_original_osd_entity_update(context);
}
void motorstorm_gui_anims_update(ppu_context* context) {
    const double frames = console_pace::frames();
    const HudStep step(frames);
    rates_log.add(menus, step.changed());
    game_original_gui_anims_update(context);
}
void motorstorm_pivot_camera(ppu_context* context) {
    const Numbers numbers(look, console_pace::frames(), {{object(context) + 0x6C8, part}});
    game_original_pivot_camera(context);
}
void motorstorm_vehicle_viewer_camera(ppu_context* context) {
    const Numbers numbers(viewer, console_pace::frames(), {{0xE8614C, part}, {0xE85EB0, part}, {0xE86154, part}});
    game_original_vehicle_viewer_camera(context);
}
void motorstorm_tone_map_setup(ppu_context* context) {
    const Numbers numbers(exposure, console_pace::frames(), {{load(object(context) + 8) + 0x190, part}}); // of PostEffectsInstance
    game_original_tone_map_setup(context);
}
void motorstorm_driving_state(ppu_context* context) {
    const Numbers numbers(rider, console_pace::frames(), {{object(context) + 0x490, amount}, {object(context) + 0x494, amount}});
    game_original_driving_state(context);
}
void motorstorm_continual_effects(ppu_context* context) {
    const double frames = console_pace::frames();
    const Numbers numbers(wind, frames != 1.0 && console_pace::paused() ? 0.0 : frames, {{0x10063CA8, amount}});
    const ghost_effects::Quiet quiet(ghost_effects::begin_turn(guest::load(object(context) + 0x2C)));   // its number
    game_original_continual_effects(context);
    guest::complete_calls(context);
}
void motorstorm_audio_update(ppu_context* context) {
    const Numbers numbers(sounds, console_pace::frames(), {{0xE8762C, amount}, {0xE91278, amount}, {0xE9127C, amount}});
    game_original_audio_update(context);
}
void motorstorm_vehicle_sound(ppu_context* context) {
    const Numbers numbers(engine, console_pace::frames(), {{0xE918A0, amount}});
    game_original_vehicle_sound(context);
}
void motorstorm_particle_generate(ppu_context* context) {
    // The fireball, the sparks, the flash and the glow of a wreck, each for one frame.
    const std::int32_t effect = static_cast<std::int32_t>(context->gpr[4]);
    const bool wrecked = effect == 11 || effect == 13 || effect == 18 || effect == 20;
    const Burst rate(wrecked ? burst_of_frame() : 1.0);
    if (wrecked) rates_log.add(wreck, burst != 1.0);
    game_original_particle_generate(context);
}
void motorstorm_particle_source(ppu_context* context) {
    if (burst != 1.0) context->fpr[1] *= burst;
    game_original_particle_source(context);
}
