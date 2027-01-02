// The shadow map of an authored race, for src/motorstorm/shadow_switch.cpp. No game data.
#include "motorstorm/shadow_switch.h"
#include "ppu_recomp.h"

#include <cstdint>
#include <cstdio>
#include <cstring>
#include <stdexcept>
#include <string>
#include <vector>

void motorstorm_shadow_map(ppu_context*);
extern "C" { thread_local void (*g_trampoline_fn)(void*) = nullptr; thread_local ppu_context* g_active_ctx = nullptr; std::uint8_t* vm_base = nullptr; }

namespace {
enum : std::uint32_t { MODULE = 0x400, BYTES = 0x100, READY = 0xA0, STACK = 0x1000 };
std::vector<std::uint8_t> memory(0x1100), made(BYTES);
int cleared, drawn, bad;
bool breaks;
#define CHECK(x) do { if (!(x)) { std::fprintf(stderr, "FAIL line %d: %s\n", __LINE__, #x); ++bad; } } while (0)

// Every byte of the module but the one of the map has to stay as it is, and that one has to be back after the frame.
void track(std::uint8_t ready) {
    for (std::uint32_t i = 0; i < BYTES; ++i) memory[MODULE + i] = std::uint8_t(0x11 + 7 * i);
    memory[MODULE + READY] = ready;
    std::memcpy(made.data(), &memory[MODULE], BYTES);
}
bool same(bool all) {
    for (std::uint32_t i = 0; i < BYTES; ++i) if ((all || i != READY) && memory[MODULE + i] != made[i]) return false;
    return true;
}
// A tail call of the game, which the caller has to finish.
void objects(void* context) {
    CHECK(static_cast<ppu_context*>(context)->gpr[3] == MODULE);
    if (memory[MODULE + READY]) ++drawn; else ++cleared;
}
// One frame: "map" with the objects in it, "clear" without them.
std::string frame() {
    cleared = drawn = 0;
    ppu_context c{};
    c.gpr[1] = STACK; c.gpr[3] = MODULE;
    motorstorm_shadow_map(&c);
    while (g_trampoline_fn) { const auto next = g_trampoline_fn; g_trampoline_fn = nullptr; next(&c); }   // as the caller does
    CHECK(same(true) && drawn + cleared == 1);
    return drawn ? "map" : "clear";
}
}  // namespace

void game_original_shadow_map(ppu_context* c) {
    CHECK(c->gpr[3] == MODULE && c->gpr[1] == STACK && same(false));
    if (breaks) throw std::runtime_error("the game stops here");
    g_trampoline_fn = objects;
}

int main(int, char** arguments) {
    vm_base = memory.data();
    const std::string start = arguments[1];   // what the switch means at the start: on or off
    track(1);
    CHECK(frame() == (start == "on" ? "map" : "clear") && shadow_switch::on() == (start == "on"));
    for (const char* const text : {"1", "off", "2", "off", "4", "1.5", "", "offs", "OFF", "0"}) {   // the menu, while the game runs
        shadow_switch::choose(text);
        CHECK(frame() == (std::strcmp(text, "off") ? "map" : "clear"));
    }
    track(0);   // a track without a shadow map stays one
    for (const char* const text : {"off", "1"}) { shadow_switch::choose(text); CHECK(frame() == "clear"); }
    track(0x5A);   // the byte comes back as it was, also when the frame ends early
    shadow_switch::choose("off");
    breaks = true;
    bool thrown = false;
    try { frame(); } catch (const std::runtime_error&) { thrown = true; }
    CHECK(thrown && same(true));
    breaks = false;
    CHECK(frame() == "clear");
    if (bad) return 1;
    std::puts("shadow switch: passed");
    return 0;
}
