// Authored objects for src/motorstorm/console_frames.cpp. No game data. Each stand-in of a
// game function counts its calls as the game does. argv[1] = off: each call counts.
// on: 30 calls per second count, at each frame rate, and each part lasts as long as at 30.
#include "ppu_recomp.h"
#include "pause_settings.h"
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <vector>

static std::vector<std::uint8_t> memory(0x10200000);
extern "C" { std::uint8_t* vm_base = memory.data(); }

#define PART(name) void motorstorm_##name(ppu_context*); void game_original_##name(ppu_context* context)
static std::uint32_t load(std::uint32_t at) { const std::uint8_t* p = memory.data() + at; return std::uint32_t(p[0]) << 24 | std::uint32_t(p[1]) << 16 | std::uint32_t(p[2]) << 8 | p[3]; }
static void store(std::uint32_t at, std::uint32_t v) { std::uint8_t* p = memory.data() + at; p[0] = std::uint8_t(v >> 24); p[1] = std::uint8_t(v >> 16); p[2] = std::uint8_t(v >> 8); p[3] = std::uint8_t(v); }
static std::uint32_t self(ppu_context* c) { return std::uint32_t(c->gpr[3]); }
static std::uint32_t step(std::uint32_t at, int by) { store(at, load(at) + std::uint32_t(by)); return load(at); }

static float real(std::uint32_t at) { const std::uint32_t v = load(at); float f; std::memcpy(&f, &v, 4); return f; }
static void real(std::uint32_t at, float f) { std::uint32_t v; std::memcpy(&v, &f, 4); store(at, v); }

static const std::uint32_t kGlobals = 0x1000, kSettings = 0x2000, kSystem = 0x3000, kGaugeOffset = 0x1013AA80, kGaugeAlpha = 0x10065B24;
static int draws[4096], dries[4096], splats[4096], hits, steers, ended, updates, normal;
static bool shaking = true, onRoof = true, inWindow = true, boosting = true, strongPart = true, again = false;
static std::vector<std::uint32_t> pedal;
static const std::uint32_t kFlameMin = 0x10063A2C, kFlameMax = 0x10063A30;
static int placed = 0, wanted = 0, changes = 0, list = 0;
static bool lit = false, broken = false, ownFlame = true;
static float flameLength = 0;

PART(ambient_splat) { ++splats[self(context) >> 4 & 4095]; }
PART(vehicle_mud_render) { // a 32nd of the frames takes mud off
    const std::uint32_t object = self(context);
    ++draws[object >> 4 & 4095];
    dries[object >> 4 & 4095] += !((load(load(object + 0x68) + 0x2B0) + load(object + 0x64C)) & 31);
}
PART(vehicle_update) {
    const std::uint32_t object = self(context), settings = load(0x10138E48);
    ++updates;
    if (strongPart && std::int32_t(load(object + 0x440)) > 0 && !step(object + 0x440, -1)) ++normal;
    if (again) store(object + 0x440, 99);
    for (std::uint32_t at : {0x3C8u, 0x3CCu}) { // the two strengths of the blur
        const float strength = real(object + at) + (boosting ? real(settings + 0xB4) : -real(settings + 0xB8));
        real(object + at, strength > 1 ? 1 : strength < 0.5f ? 0.5f : strength);
    }
}
PART(gag_damage_update) {
    if (std::int32_t(step(self(context) + 0x74, -1)) == -1) { context->gpr[3] = 1; return; }
    ++hits;
    context->gpr[3] = 0;
}
PART(vehicle_logic_update) {
    const std::uint32_t object = self(context);
    if (load(object + 0x598) && std::int32_t(step(object + 0x59C, -1)) <= 0) { store(object + 0x598, 0); ++ended; }
}
PART(ghosted_flash) { context->gpr[3] = inWindow ? step(self(context) + 0x110, 1) & 1 : 0; }
PART(temperature_gauge) {
    if (!shaking) { store(kGaugeOffset, 0); store(kGaugeOffset + 4, 0); store(kGaugeAlpha, 1); return; }
    const std::uint32_t n = step(self(context) + 0x704, 1);
    store(kGaugeOffset, 1000 + n); store(kGaugeOffset + 4, 2000 + n); store(kGaugeAlpha, 3000 + n);
}
PART(bloom_flash) {
    const std::uint32_t object = self(context);
    if (load(object + 0x698) > 15) { store(object + 0x698, 0); memory[object + 0x790] = 0; }
    step(object + 0x698, 1);
}
PART(gag_rev_engine) { // a pattern of 60 values, then a pause
    const std::uint32_t object = self(context);
    if (load(object + 0x78)) return;
    pedal.push_back(load(object + 0x88));
    if (step(object + 0x88, 1) == 60) store(object + 0x78, 1);
}
PART(gag_start_line_update) {
    const std::uint32_t object = self(context);
    motorstorm_gag_rev_engine(context);
    context->gpr[3] = object;
    const std::int32_t left = std::int32_t(step(object + 0x74, -1));
    context->gpr[3] = left <= 0;
}
PART(gag_lock_wheels_update) { ++steers; const std::int32_t left = std::int32_t(step(self(context) + 0x74, -1)); context->gpr[3] = left <= 0; }
PART(gag_indecision_time) {
    const std::uint32_t at = self(context) + 0x6C;
    if (std::int32_t(load(at)) <= -1) { context->gpr[3] = 1; return; }
    context->gpr[3] = std::int32_t(step(at, -1)) > 0;
}
static void show(std::uint32_t object) { // the place on the screen
    if (load(object + 0x79C) < 30) step(object + 0x79C, 1);
    if (wanted == placed || load(object + 0x79C) <= 29) return;
    placed = wanted; ++changes;
    store(object + 0x79C, 0);
}
PART(race_position) { show(self(context)); }
PART(race_position_of) { show(self(context)); }
PART(osd_script_event) { // gpr[4]: a button. +0x700: hidden
    const std::uint32_t object = self(context), at = object + (list ? 0x794 : 0x798);
    if (context->gpr[4]) { store(at, 0); memory[object + 0x700] = 0; return; }
    if (step(at, 1) > (list ? 249u : 149u)) memory[object + 0x700] = 1;
}
static int menu_events;
static void event_of_menu(ppu_context* context) { ++menu_events; game_original_osd_script_event(context); }
PART(bulb_state) {
    const std::uint32_t at = self(context) + 0x500;
    lit = context->gpr[4] != 0;
    if (memory[self(context) + 0x134]) return;
    const std::int32_t calls = std::int32_t(load(at));
    if (!lit) lit = (calls > 0 ? std::int32_t(step(at, -1)) : calls) > 3;
    else if (calls <= 9) lit = std::int32_t(step(at, 1)) > 3;
}
PART(boost_sound_fade) { real(self(context) + 0x54, std::fmax(real(self(context) + 0x54) - 0.05f, 0.0f)); }
PART(exhaust_flame) {
    static std::uint32_t random = 1;
    if (!memory[self(context) + 0xC]) { flameLength = real(kFlameMin) == 2 && real(kFlameMax) == 3 ? -1.0f : -2.0f; return; }
    if (broken) throw 1;
    ownFlame = ownFlame && real(kFlameMin) == 2 && real(kFlameMax) == 3;
    random = random * 1103515245u + 12345u;
    flameLength = real(kFlameMin) + (real(kFlameMax) - real(kFlameMin)) * float(random >> 16) / 65536.0f;
}
PART(gag_stay_inverted_update) {
    const std::uint32_t object = self(context);
    if (onRoof) step(object + 0x7C, 1); else store(object + 0x7C, 0);
    memory[object + 0x38] = load(object + 0x7C) > 120;
    context->gpr[3] = 0;
}

static std::int64_t now = 5000000000;
static void pass(std::int64_t us) {
    now += us;
    step(kSystem + 0x2B0, 1); // a frame
    store(kGlobals + 0x98, std::uint32_t(std::uint64_t(now) >> 32));
    store(kGlobals + 0x9C, std::uint32_t(now));
    store(kGlobals + 0xA4, us > 0 ? std::uint32_t(us) : 0); // the step of the timer
}
static std::uint64_t call(void (*part)(ppu_context*), std::uint32_t object, std::uint64_t second = 0) {
    ppu_context context{};
    context.gpr[3] = object;
    context.gpr[4] = second;
    part(&context);
    return context.gpr[3];
}
static std::uint32_t fresh() { static std::uint32_t next = 0x100000; next += 0x1000; std::memset(memory.data() + next, 0, 0x1000); return next; }
#define CHECK(x) do { if (!(x)) { std::printf("%d us, line %d: %s\n", us, __LINE__, #x); return 1; } } while (0)
#define NEAR(value, wanted, by) do { const double got = (value); if (std::fabs(got - (wanted)) > (by)) { std::printf("%d us, line %d: %s = %.3f, wanted %.3f\n", us, __LINE__, #value, got, double(wanted)); return 1; } } while (0)

// All parts with frames of `us` microseconds. `rate` is the number of counted calls per second.
static int parts(int us, double rate) {
    const double frame = us * 1e-6, slack = 1.6 / rate + 2 * frame;
    // Until the action ends, in seconds; the answer that means its end.
    const auto length = [&](void (*part)(ppu_context*), std::uint32_t object, std::uint64_t end) {
        int frames = 0;
        do { pass(us); ++frames; } while (call(part, object) != end && frames < 1000000);
        return frames * frame;
    };
    std::uint32_t object = fresh();
    store(object + 0x74, 60); steers = 0;
    const double locked = length(motorstorm_gag_lock_wheels_update, object, 1);
    NEAR(locked, 60 / rate, slack);
    CHECK(load(object + 0x74) == 0);                                   // it ends with a call that counts
    NEAR(steers, locked / frame, 1);                                   // it steers in each frame
    object = fresh(); store(object + 0x6C, 90);
    NEAR(length(motorstorm_gag_indecision_time, object, 0), 90 / rate, slack);
    CHECK(load(object + 0x6C) == 0);
    object = fresh(); store(object + 0x6C, 0xFFFFFFFFu);               // without an end
    for (int i = 0; i < 50; ++i) { pass(us); CHECK(call(motorstorm_gag_indecision_time, object) == 1 && load(object + 0x6C) == 0xFFFFFFFFu); }
    object = fresh(); store(object + 0x74, 45); hits = 0;
    NEAR(length(motorstorm_gag_damage_update, object, 1), 46 / rate, slack);
    CHECK(hits == 45);                                                 // and not one hit per frame
    object = fresh(); store(object + 0x598, 1); store(object + 0x59C, 30); ended = 0;
    int frames = 0;
    while (!ended && frames < 100000) { pass(us); ++frames; call(motorstorm_vehicle_logic_update, object); }
    NEAR(frames * frame, 30 / rate, slack);
    // The start line: 120 calls, and the pattern of the pedal below it.
    object = fresh(); store(object + 0x74, 120); pedal.clear();
    NEAR(length(motorstorm_gag_start_line_update, object, 1), 120 / rate, slack);
    CHECK(load(object + 0x74) == 0 && load(object + 0x78) == 1 && !pedal.empty() && pedal.front() == 0 && pedal.back() == 59);
    for (std::size_t i = 1; i < pedal.size(); ++i) CHECK(pedal[i] == pedal[i - 1] || pedal[i] == pedal[i - 1] + 1);
    NEAR(pedal.size() * frame, 60 / rate, slack);
    // The roof: 120 calls, then the mark.
    object = fresh(); onRoof = true; frames = 0;
    while (!memory[object + 0x38] && frames < 100000) { pass(us); ++frames; call(motorstorm_gag_stay_inverted_update, object); }
    NEAR(frames * frame, 121 / rate, slack);
    onRoof = false; pass(us); call(motorstorm_gag_stay_inverted_update, object); CHECK(!load(object + 0x7C) && !memory[object + 0x38]);
    // The flash of 16 steps.
    object = fresh(); memory[object + 0x790] = 1; frames = 0;
    while (memory[object + 0x790] && frames < 100000) { pass(us); ++frames; call(motorstorm_bloom_flash, object); }
    NEAR(frames * frame, 17 / rate, slack);
    // The blinking of a vehicle and the shaking gauge: how often they change in 10 seconds.
    object = fresh(); inWindow = true;
    const std::uint32_t screen = fresh();
    int blinks = 0, moves = 0;
    std::uint64_t seen = 2; std::uint32_t place = 0;
    for (frames = 0; frames * frame < 10; ++frames) {
        pass(us);
        const std::uint64_t flash = call(motorstorm_ghosted_flash, object);
        CHECK(flash <= 1);
        blinks += flash != seen; seen = flash;
        call(motorstorm_temperature_gauge, screen);
        const std::uint32_t x = load(kGaugeOffset);
        CHECK(load(kGaugeOffset + 4) == x + 1000 && load(kGaugeAlpha) == x + 2000);
        moves += x != place; place = x;
    }
    NEAR(blinks, 10 * rate, 2);
    NEAR(moves, 10 * rate, 2);
    // Without the shake the gauge stands still at once, and out of the window nothing blinks.
    shaking = false; inWindow = false;
    const std::uint32_t blink = load(object + 0x110);
    for (int i = 0; i < 40; ++i) {
        pass(us);
        call(motorstorm_temperature_gauge, screen);
        CHECK(!load(kGaugeOffset) && !load(kGaugeOffset + 4) && load(kGaugeAlpha) == 1);
        CHECK(call(motorstorm_ghosted_flash, object) == 0 && load(object + 0x110) == blink);
    }
    shaking = true; inWindow = true;
    // The strong start of a boost lasts 30 calls. The vehicle is updated in each frame.
    object = fresh(); store(object + 0x440, 30); real(object + 0x3C8, 0.5f); real(object + 0x3CC, 0.5f);
    normal = updates = frames = 0; boosting = true;
    int blurred = 0;
    for (; frames * frame < 60 / rate; ++frames) {
        const int before = normal;
        pass(us); call(motorstorm_vehicle_update, object);
        CHECK(real(kSettings + 0xB4) == 0.015f && real(kSettings + 0xB8) == 0.02f);
        if (normal != before) NEAR((frames + 1) * frame, 30 / rate, slack);
        if (!blurred && real(object + 0x3C8) == 1 && real(object + 0x3CC) == 1) blurred = frames + 1;
    }
    CHECK(normal == 1 && load(object + 0x440) == 0 && updates == frames);
    NEAR(blurred * frame, 34 / rate, slack);
    boosting = false;
    for (frames = 0; real(object + 0x3C8) > 0.5f || real(object + 0x3CC) > 0.5f; ++frames) { pass(us); call(motorstorm_vehicle_update, object); CHECK(frames < 100000); }
    NEAR(frames * frame, 25 / rate, slack);
    // A call that leaves the counter alone, and one that starts it anew.
    store(object + 0x440, 30); strongPart = false;
    for (int i = 0; i < 50; ++i) { pass(us); call(motorstorm_vehicle_update, object); CHECK(load(object + 0x440) == 30); }
    strongPart = again = true;
    for (int i = 0; i < 50; ++i) { store(object + 0x440, 30); pass(us); call(motorstorm_vehicle_update, object); CHECK(load(object + 0x440) == 99); }
    again = false;
    // The place on the screen: at least 30 calls between two changes.
    for (void (*part)(ppu_context*) : {motorstorm_race_position, motorstorm_race_position_of}) {
        object = fresh(); changes = placed = wanted = 0;
        for (frames = 0; frames * frame < 10; ++frames) { pass(us); wanted = frames & 1; call(part, object); }
        NEAR(changes, 10 * rate / 30.5, 1.2 + rate / 100);           // one more frame when the place is the old one
    }
    // The menu after a race: 150 calls without a button, and a button starts them anew.
    for (list = 0; list < 2; ++list) {
        const std::uint32_t at = list ? 0x794 : 0x798;
        pause_settings::event = list ? event_of_menu : nullptr;      // SETTINGS in the pause menu sees each button first
        menu_events = 0;
        const double wait = (list ? 250 : 150) / rate;
        object = fresh();
        for (frames = 0; !memory[object + 0x700] && frames < 100000; ++frames) { pass(us); call(motorstorm_osd_script_event, object); }
        NEAR(frames * frame, wait, slack);
        pass(us); call(motorstorm_osd_script_event, object, 1);
        CHECK(!memory[object + 0x700] && load(object + at) == 0);
        const int events = frames + 1;
        for (frames = 0; !memory[object + 0x700] && frames < 100000; ++frames) { pass(us); call(motorstorm_osd_script_event, object); }
        NEAR(frames * frame, wait, slack);
        CHECK(menu_events == (list ? events + frames : 0));
    }
    pause_settings::event = nullptr;
    // The brake lights: on with the fourth call and off with the seventh, once each.
    object = fresh(); lit = false;
    int switched = 0, on = 0, off = 0;
    for (frames = 0; frames * frame < 40 / rate; ++frames) {
        const bool before = lit;
        pass(us); call(motorstorm_bulb_state, object, frames * frame < 20 / rate);
        if (lit == before) continue;
        ++switched; (lit ? on : off) = frames;
    }
    CHECK(switched == 2 && load(object + 0x500) == 0);
    NEAR(on * frame, 3 / rate, 0.3 / rate + frame);
    NEAR(off * frame, 26 / rate, 1.2 / rate + 2 * frame);
    memory[object + 0x134] = 1;                                        // that of the player has no counter
    for (int i = 0; i < 40; ++i) { pass(us); call(motorstorm_bulb_state, object, i & 1); CHECK(lit == bool(i & 1) && !load(object + 0x500)); }
    // The sounds of a long boost: 20 calls.
    object = fresh(); real(object + 0x54, 1);
    for (frames = 0; real(object + 0x54) > 0.001f && frames < 100000; ++frames) { pass(us); call(motorstorm_boost_sound_fade, object); }
    NEAR(frames * frame, 20 / rate, slack);
    // The flames of two boosts: a new length per call, not the same for both.
    std::uint32_t flames[2] = {fresh(), fresh()};
    memory[flames[0] + 0xC] = memory[flames[1] + 0xC] = 1;
    float lengths[2] = {}, shortest = 9, longest = 0;
    int moved = 0, same = 0;
    double way = 0;
    ownFlame = true;
    for (frames = 0; frames * frame < 10; ++frames) {
        pass(us);
        for (int i = 0; i < 2; ++i) {
            call(motorstorm_exhaust_flame, flames[i]);
            CHECK(real(kFlameMin) == 2 && real(kFlameMax) == 3 && flameLength >= 2 && flameLength <= 3);
            if (flameLength != lengths[i] && frames) way += std::fabs(flameLength - lengths[i]);
            moved += flameLength != lengths[i]; lengths[i] = flameLength;
            shortest = std::fmin(shortest, flameLength); longest = std::fmax(longest, flameLength);
        }
        same += lengths[0] == lengths[1];
    }
    NEAR(moved, 20 * rate, 4);
    CHECK(ownFlame == (us > 33000 || rate > 40));                      // at 30 frames per second the game chooses
    CHECK(shortest < 2.1f && longest > 2.9f && same < 3);
    NEAR(way / moved, 1 / 3.0, 0.05);                                  // random numbers, not a slope
    bool caught = false;                                               // an error in the function: the numbers are back
    broken = true; pass(us);
    try { call(motorstorm_exhaust_flame, flames[0]); } catch (int) { caught = true; }
    CHECK(caught && real(kFlameMin) == 2 && real(kFlameMax) == 3);
    broken = false;
    memory[flames[0] + 0xC] = 0; pass(us); call(motorstorm_exhaust_flame, flames[0]); CHECK(flameLength == -1);
    memory[flames[0] + 0xC] = 1;
    memory[kGlobals + 0x6C] = 1;                                       // in a pause the game chooses
    for (int i = 0; i < 9; ++i) { pass(us); call(motorstorm_exhaust_flame, flames[0]); CHECK(flameLength != lengths[0]); lengths[0] = flameLength; }
    memory[kGlobals + 0x6C] = 0;
    // The mud of twelve vehicles: each at the pace, and not all in the same frame.
    std::uint32_t vehicles[12], number = 3;
    for (std::uint32_t& v : vehicles) {
        v = fresh() + 0x40;
        draws[v >> 4 & 4095] = dries[v >> 4 & 4095] = splats[v >> 4 & 4095] = 0;
        store(v + 0x68, kSystem); store(v + 0x64C, number++);
    }
    int most = 0;
    for (frames = 0; frames * frame < 10; ++frames) {
        pass(us);
        int before = 0, after = 0;
        for (std::uint32_t v : vehicles) before += draws[v >> 4 & 4095];
        for (std::uint32_t v : vehicles) { call(motorstorm_ambient_splat, v); call(motorstorm_vehicle_mud_render, v); }
        for (std::uint32_t v : vehicles) after += draws[v >> 4 & 4095];
        if (frames > 0 && after - before > most) most = after - before;
    }
    number = 3;
    for (std::uint32_t v : vehicles) {
        NEAR(draws[v >> 4 & 4095], 10 * rate, 3);
        NEAR(splats[v >> 4 & 4095], 10 * rate, 3);
        NEAR(dries[v >> 4 & 4095], 10 * rate / 32, 1.2);
        CHECK(load(v + 0x64C) == number++);
    }
    if (us >= 8000 || rate > 31) return 0;
    CHECK(most <= 7);
    // They still take turns after a long frame and after a pause.
    for (std::int64_t length : {80000, 3000000}) {
        pass(length);
        for (std::uint32_t v : vehicles) call(motorstorm_vehicle_mud_render, v);
        for (int i = 0; i < 200; ++i) {
            pass(us);
            int before = 0, after = 0;
            for (std::uint32_t v : vehicles) { before += draws[v >> 4 & 4095]; call(motorstorm_vehicle_mud_render, v); after += draws[v >> 4 & 4095]; }
            CHECK(after - before <= 7);
        }
    }
    return 0;
}

int main(int argc, char** argv) {
    store(0x10138E40, kGlobals);
    store(0x10138E48, kSettings);
    real(kSettings + 0xB4, 0.015f); real(kSettings + 0xB8, 0.02f);
    real(kFlameMin, 2); real(kFlameMax, 3);
    int us = 6250;
    if (argc > 2 && !std::strcmp(argv[1], "log")) {
        // Frames of the given length for 25 seconds, and 15 seconds after the timer started
        // again: three lines. scripts/check_console_frames.py reads them.
        const std::uint32_t object = fresh();
        us = std::atoi(argv[2]);
        for (int seconds : {25, 15}) {
            for (int left = seconds * 1000000; left > 0; left -= us) { pass(us); call(motorstorm_ambient_splat, object); call(motorstorm_vehicle_update, object); }
            pass(-4000000000);
        }
        std::puts("console frames: passed"); return 0;
    }
    if (argc > 1 && !std::strcmp(argv[1], "off")) {
        if (parts(6250, 160)) return 1;
        std::puts("console frames: passed"); return 0;
    }
    for (int length : {33333, 40000, 16667, 22222, 8333, 7692, 6250, 4000})
        if (parts(length, length < 33000 ? 30 : 1e6 / length)) return 1;
    // At 30 frames per second and below each call counts, also with uneven frames.
    std::uint32_t object = fresh(); store(object + 0x74, 2000);
    call(motorstorm_gag_lock_wheels_update, object);
    for (int i = 0; i < 900; ++i) {
        const std::uint32_t left = load(object + 0x74);
        pass(i < 300 ? 33333 : i < 600 ? (i & 1 ? 32100 : 34566) : 50000);
        call(motorstorm_gag_lock_wheels_update, object);
        CHECK(load(object + 0x74) == left - 1);
    }
    // Objects at equal distances do not push each other out of the table: all parts of 15
    // vehicles, and 30 flames.
    const auto vehicle = [](int i) { return 0x800000u + unsigned(i) * 0x1790u; };
    const auto burner = [](int i) { return 0x900000u + unsigned(i) * 0xA0u; };
    float last[30] = {};
    int fluttered[30] = {};
    for (int i = 0; i < 15; ++i) splats[vehicle(i) >> 4 & 4095] = draws[vehicle(i) >> 4 & 4095] = 0;
    for (int i = 0; i < 30; ++i) memory[burner(i) + 0xC] = 1;
    for (int frame = 0; frame < 1600; ++frame) {
        pass(6250);
        for (int i = 0; i < 15; ++i)
            for (void (*part)(ppu_context*) : {motorstorm_ambient_splat, motorstorm_vehicle_mud_render, motorstorm_vehicle_update, motorstorm_ghosted_flash,
                                               motorstorm_bulb_state, motorstorm_gag_rev_engine, motorstorm_gag_start_line_update}) call(part, vehicle(i));
        for (int i = 0; i < 30; ++i) { call(motorstorm_exhaust_flame, burner(i)); fluttered[i] += flameLength != last[i]; last[i] = flameLength; }
    }
    for (int i = 0; i < 15; ++i) { NEAR(splats[vehicle(i) >> 4 & 4095], 300, 3); NEAR(draws[vehicle(i) >> 4 & 4095], 300, 3); }
    for (int i = 0; i < 30; ++i) NEAR(fluttered[i], 300, 3);
    // More objects than the table holds: nothing is lost, and the last ones keep their pace.
    for (int i = 0; i < 3000; ++i) { pass(10); call(motorstorm_vehicle_mud_render, 0x4000000u + i * 0x40u); }
    object = fresh(); store(object + 0x74, 30);
    int frames = 0;
    do { pass(us); ++frames; } while (!call(motorstorm_gag_lock_wheels_update, object) && frames < 1000);
    NEAR(frames * us * 1e-6, 1.0, 0.06);
    // The timer starts again: the call counts, and the pace goes on.
    object = fresh(); store(object + 0x74, 1000);
    pass(us); call(motorstorm_gag_lock_wheels_update, object); pass(us); call(motorstorm_gag_lock_wheels_update, object);
    CHECK(load(object + 0x74) == 999);
    pass(-4000000000); call(motorstorm_gag_lock_wheels_update, object); CHECK(load(object + 0x74) == 998);
    pass(us); call(motorstorm_gag_lock_wheels_update, object); CHECK(load(object + 0x74) == 998);
    // Without the variables of the game each call counts.
    store(0x10138E40, 0);
    for (int i = 0; i < 10; ++i) call(motorstorm_gag_lock_wheels_update, object);
    CHECK(load(object + 0x74) == 988);
    std::puts("console frames: passed");
    return 0;
}
