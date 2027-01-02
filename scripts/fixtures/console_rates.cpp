// Authored objects for src/motorstorm/console_rates.cpp. No game data. Each stand-in of a
// game function uses its number once per call, as the game does. argv[1] = off: the
// numbers stay those of the game. on: each value moves as at 30 calls per second, at
// each frame rate, and a game at 30 frames per second sees the bits of the game.
#include "ppu_recomp.h"
#include "ghost_effects.h"
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <vector>

static std::vector<std::uint8_t> memory(0x10200000);
extern "C" { std::uint8_t* vm_base = memory.data(); }
extern "C" thread_local void (*g_trampoline_fn)(void*);
thread_local void (*g_trampoline_fn)(void*) = nullptr;
extern "C" thread_local ppu_context* g_active_ctx;
thread_local ppu_context* g_active_ctx = nullptr;

static std::uint32_t load(std::uint32_t at) { const std::uint8_t* p = memory.data() + at; return std::uint32_t(p[0]) << 24 | std::uint32_t(p[1]) << 16 | std::uint32_t(p[2]) << 8 | p[3]; }
static void store(std::uint32_t at, std::uint32_t v) { std::uint8_t* p = memory.data() + at; p[0] = std::uint8_t(v >> 24); p[1] = std::uint8_t(v >> 16); p[2] = std::uint8_t(v >> 8); p[3] = std::uint8_t(v); }
static std::uint64_t load64(std::uint32_t at) { return std::uint64_t(load(at)) << 32 | load(at + 4); }
static void store64(std::uint32_t at, std::uint64_t v) { store(at, std::uint32_t(v >> 32)); store(at + 4, std::uint32_t(v)); }
static double real(std::uint32_t at) { const std::uint32_t v = load(at); float f; std::memcpy(&f, &v, 4); return f; }
static void real(std::uint32_t at, double wide) { const float f = float(wide); std::uint32_t v; std::memcpy(&v, &f, 4); store(at, v); }

// GlobalVars with the time mode of the race at + 0, the configuration with that of the
// menus at + 8, and an object with a pointer to another one at + 8.
static const std::uint32_t kGlobals = 0x1000, kConfig = 0x2000, kObject = 0x3000, kEffects = 0x4000, kParticles = 0x5000;
static const std::uint32_t kNumbers[] = {0xE8BAD4, 0xE8BAD8, 0xE8614C, 0xE85EB0, 0xE86154, 0x10063CA8, 0xE8762C, 0xE91278, 0xE9127C, 0xE918A0,
                                         kObject + 0x6C8, kObject + 0x490, kObject + 0x494, kEffects + 0x190};
static const double kValues[] = {0.08, 0.8, 0.1, 0.05, 0.01, 0.1, 0.0125, 0.1, -0.1, 0.005, 0.2, 10, 20, 0.2};

// What the functions move. The first call of each compares its numbers with those of the game.
enum { hud, menus, up, down, look, stick, height, slow, light, hold, fall, wind, engine, wheels, quiet, air, values };
static double value[values];
static bool same = true, intact = true, broken = false;
static double use(std::uint32_t at) {
    for (unsigned i = 0; i < sizeof kNumbers / sizeof *kNumbers; ++i) if (kNumbers[i] == at) same = same && real(at) == double(float(kValues[i]));
    return real(at);
}
static void toward(int which, std::uint32_t at) { value[which] += (1 - value[which]) * use(at); }

#define PART(name) void motorstorm_##name(ppu_context*); void game_original_##name(ppu_context* context)
#define SELF std::uint32_t(context->gpr[3])
PART(osd_entity_update) { (void)context; if (broken) throw 1; value[hud] += double(load64(kConfig + 8)) * 1e-6; same = same && load64(kConfig + 8) == 16666; value[up] += use(0xE8BAD4); value[down] += use(0xE8BAD8); }
PART(gui_anims_update) { (void)context; intact = intact && load64(8) == 12345; value[menus] += double(load64(kConfig + 8)) * 1e-6; }
PART(pivot_camera) { toward(look, SELF + 0x6C8); }
PART(vehicle_viewer_camera) { (void)context; toward(stick, 0xE8614C); toward(height, 0xE85EB0); toward(slow, 0xE86154); }
PART(tone_map_setup) { toward(light, load(SELF + 8) + 0x190); }
PART(driving_state) { value[hold] += use(SELF + 0x490); value[fall] += use(SELF + 0x494); }
static int calm = -1, calm_at_end = -1;   // whether the effects are stopped, in the function and in the one that it ends with
PART(continual_effects) {
    (void)context;
    value[wind] += use(0x10063CA8);
    calm = ghost_effects::stopped;
    g_trampoline_fn = [](void*) { calm_at_end = ghost_effects::stopped; };
}
PART(audio_update) { (void)context; value[engine] += use(0xE8762C); value[wheels] += use(0xE91278); value[quiet] += use(0xE9127C); }
PART(vehicle_sound) { (void)context; value[air] += use(0xE918A0); }
static double particles = 0, list = 0; // the step of the list: that of the frame before
PART(particle_source) { if (broken) throw 1; particles += context->fpr[1] * list; }
PART(particle_generate) { // two sources
    context->fpr[1] = 7000; motorstorm_particle_source(context);
    context->fpr[1] = 500; motorstorm_particle_source(context);
}

static double rate = 1; // the time rate of T1
static std::int64_t now = 0; // the time of T3
static void pass(int us, bool stands = false) {
    now += us;
    store64(kGlobals + 0x98, std::uint64_t(now));
    list = double(load64(kGlobals + 0x60)) * 1e-6;
    real(kParticles + 0xC4, list);
    store64(kGlobals + 0xA0, std::uint64_t(us));
    store64(kGlobals + 0x60, stands ? 0 : std::uint64_t(rate * us + 0.5));
    memory[kGlobals + 0x6C] = stands;
}
static void call(void (*part)(ppu_context*), std::uint32_t object, std::uint64_t second = 0) {
    ppu_context context{};
    context.gpr[3] = object;
    context.gpr[4] = second;
    part(&context);
}
static void all() {
    call(motorstorm_osd_entity_update, kObject); call(motorstorm_gui_anims_update, kObject);
    call(motorstorm_pivot_camera, kObject); call(motorstorm_vehicle_viewer_camera, kObject);
    call(motorstorm_tone_map_setup, kObject); call(motorstorm_driving_state, kObject);
    call(motorstorm_continual_effects, kObject); call(motorstorm_audio_update, kObject);
    call(motorstorm_vehicle_sound, kObject);
}
#define CHECK(x) do { if (!(x)) { std::printf("%d us, line %d: %s\n", us, __LINE__, #x); return 1; } } while (0)
#define NEAR(got, wanted) do { const double g = (got), w = (wanted); if (std::fabs(g - w) > 2e-3 * (1 + std::fabs(w))) { std::printf("%d us, line %d: %s = %.5f, wanted %.5f\n", us, __LINE__, #got, g, w); return 1; } } while (0)

// Frames of `us` microseconds for a second, or uneven ones around it. `steps`: how many
// calls of the console that is.
static int second(int us, bool uneven, double steps) {
    std::memset(value, 0, sizeof value);
    same = true;
    const int frames = us > 33333 ? 25 : int(1e6 / us + 0.5);
    for (int i = 0; i < frames; ++i) {
        pass(uneven ? us + (i % 2 ? us / 3 : -(us / 3)) : us);
        all();
        for (unsigned n = 0; n < sizeof kNumbers / sizeof *kNumbers; ++n) CHECK(real(kNumbers[n]) == double(float(kValues[n])));
        CHECK(load64(kConfig + 8) == 16666);
    }
    NEAR(value[hud], steps * 0.016666); NEAR(value[menus], steps * 0.016666);
    const double wanted[values] = {value[hud], value[menus], 0.08, 0.8, -0.2, -0.1, -0.05, -0.01, -0.2, 10, 20, 0.1, 0.0125, 0.1, -0.1, 0.005};
    for (int i = up; i < values; ++i) {
        const bool part = i >= look && i <= light;
        // A part: the calls of the console that leave as much of the way as there is.
        const double done = part ? std::log(std::fmax(1 - value[i], 1e-300)) / std::log(1 + wanted[i]) : value[i] / wanted[i];
        if (std::fabs(done - steps) > 2e-3 * steps) { std::printf("%d us: value %d made %.4f steps, wanted %.4f\n", us, i, done, steps); return 1; }
    }
    return 0;
}

// The vehicle of a ghost has its turn without effects. The turn lasts until the next vehicle, and the stop only for this function.
static int turns() {
    const int us = 0;
    const auto turn = [](std::uint32_t number) {
        store(kObject + 0x2C, number); store(kObject + 0x28, number ^ 1);
        calm = calm_at_end = -1;
        call(motorstorm_continual_effects, kObject);
        const bool good = calm == calm_at_end && !ghost_effects::stopped && !g_trampoline_fn && ghost_effects::turn_of_ghost == (calm == 1);
        return good ? calm : -1;
    };
    CHECK(turn(0x20005) == 0);
    ghost_effects::numbers = {0x20005, 0, 0, 0, 0, 0, 0x2000A};
    CHECK(turn(0x20005) == 1 && turn(0x20006) == 0 && turn(0x2000A) == 1 && turn(0) == 0 && turn(0x20004) == 0);
    ghost_effects::numbers = {};
    CHECK(turn(0x20005) == 0);
    return 0;
}

int main(int argc, char** argv) {
    const bool off = argc > 1 && !std::strcmp(argv[1], "off");
    store(0x10138E40, kGlobals); store(0x10138D48, kConfig); store(0x10138D78, kParticles);
    store(kGlobals + 0x68, kGlobals); // T1 has the time mode of the race
    store64(kConfig + 8, 16666);
    store64(8, 12345); // not a time mode
    store(kObject + 8, kEffects);
    for (unsigned i = 0; i < sizeof kNumbers / sizeof *kNumbers; ++i) real(kNumbers[i], kValues[i]);
    real(kGlobals + 0x14, 1);
    int us = 6250;
    if (argc > 2 && !std::strcmp(argv[1], "log")) {
        // Frames of the given length for 25 seconds, and 15 seconds after the timer started
        // again: three lines. scripts/check_console_rates.py reads them.
        us = std::atoi(argv[2]);
        for (int seconds : {25, 15}) {
            now = 0;
            for (int left = seconds * 1000000; left > 0; left -= us) { pass(us); all(); call(motorstorm_particle_generate, kObject, 11); }
        }
        std::puts("console rates: passed"); return 0;
    }
    if (turns()) return 1;
    if (off) {
        if (second(us, false, 160)) return 1;
        CHECK(same);
        value[wind] = 0; pass(us, true); call(motorstorm_continual_effects, kObject); NEAR(value[wind], 0.1);
        pass(us); pass(us); particles = 0; call(motorstorm_particle_generate, kObject, 11); NEAR(particles, 7500 * 0.00625);
        std::puts("console rates: passed"); return 0;
    }
    for (int length : {33333, 40000, 25000, 16667, 8333, 6250, 4000}) {
        us = length;
        if (second(us, false, us > 33333 ? 25 : 30)) return 1;
        CHECK(same == (us >= 33333)); // the bits of the game at 30 frames per second
        if (us < 20000 && second(us, true, 30)) return 1;
        // The explosion of a vehicle: 250 particles, and a fifth of them in slow motion. The other effects go by the time.
        for (double motion : {1.0, 0.2}) {
            rate = motion; real(kGlobals + 0x14, motion);
            pass(us); pass(us / 2 + 900); // the frame of the wreck has another length
            const double step = us * 1e-6, console = us > 33333 ? step : 0.033333;
            for (int effect : {11, 13, 18, 20}) { particles = 0; call(motorstorm_particle_generate, kObject, effect); NEAR(particles, 7500 * motion * console); }
            particles = 0; ppu_context source{}; source.fpr[1] = 1000; motorstorm_particle_source(&source); NEAR(particles, 1000 * motion * step); // a source of its own
            for (int effect : {4, 6, 7, 12, 14}) { particles = 0; call(motorstorm_particle_generate, kObject, effect); NEAR(particles, 7500 * motion * step); }
        }
        rate = 1; real(kGlobals + 0x14, 1);
        // An error in a function of the game: the numbers are back, and the next source has its own rate.
        for (int part : {0, 1}) {
            bool caught = false;
            pass(us); pass(us); broken = true;
            try { part ? call(motorstorm_particle_generate, kObject, 11) : call(motorstorm_osd_entity_update, kObject); } catch (int) { caught = true; }
            broken = false;
            CHECK(caught && load64(kConfig + 8) == 16666 && real(0xE8BAD4) == double(0.08f) && real(0xE8BAD8) == double(0.8f));
            particles = 0; ppu_context source{}; source.fpr[1] = 1000; motorstorm_particle_source(&source); NEAR(particles, 1000 * us * 1e-6);
        }
        // The wind of a pause: none, but the game at 30 frames per second keeps its own.
        value[wind] = value[engine] = 0;
        for (int i = 0; i < 20; ++i) { pass(us, true); call(motorstorm_continual_effects, kObject); call(motorstorm_audio_update, kObject); }
        NEAR(value[wind], us < 31333 ? 0 : 2); CHECK(value[engine] > 0);
        particles = 0; call(motorstorm_particle_generate, kObject, 11); NEAR(particles, 0);
        // In the menus T1 has the time mode of the animations. When it measures, they get the
        // measured step, and else the one that the game or the wrapper of T1 keeps there.
        store(kGlobals + 0x68, kConfig + 8);
        for (int measured : {0, 1}) {
            store(kConfig + 0x24, unsigned(measured));
            value[menus] = 0; pass(us); call(motorstorm_gui_anims_update, kObject);
            NEAR(value[menus], measured && us < 16666 ? us * 1e-6 : 0.016666);
            CHECK(load64(kConfig + 8) == 16666);
        }
        // Loading has a third time mode.
        store(kGlobals + 0x68, kConfig + 0x30);
        value[menus] = 0; pass(us); call(motorstorm_gui_anims_update, kObject); NEAR(value[menus], 0.016666);
        store(kGlobals + 0x68, kGlobals);
    }
    // A frame that is a little shorter than 1/30 s sees the bits of the game too.
    same = true; us = 32000; pass(us); all(); CHECK(same);
    // Before the game has its configuration, and before it has its variables.
    us = 6250; pass(us); store(0x10138D48, 0); call(motorstorm_gui_anims_update, kObject); CHECK(intact);
    same = true;
    store(0x10138E40, 0); all(); CHECK(same);
    std::puts("console rates: passed");
    return 0;
}
