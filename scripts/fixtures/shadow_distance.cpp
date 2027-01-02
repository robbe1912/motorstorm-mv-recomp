// The views of an authored frame, for src/motorstorm/shadow_distance.cpp. No game data.
#include "motorstorm/shadow_distance.h"
#include "ppu_recomp.h"

#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <stdexcept>
#include <string>
#include <vector>

void motorstorm_visible_set(ppu_context*);
extern "C" { thread_local void (*g_trampoline_fn)(void*) = nullptr; thread_local ppu_context* g_active_ctx = nullptr; std::uint8_t* vm_base = nullptr; }

namespace {
// The list of objects, its table of entries, and an entry and a view for each of three views: picture, shadow map, mirror.
enum : std::uint32_t { LIST = 0x400, BYTES = 0x100, TABLE = 0x600, ENTRIES = 0x640, VIEWS = 0x1000, NEXT = 0x400, STACK = 0x3000 };
const std::uint32_t kinds[] = {0, 0xDAF7, 0x1DAF7};
std::vector<std::uint8_t> memory(0x3100), made;
int jobs, bad;
bool breaks;
float size, limit;
#define CHECK(x) do { if (!(x)) { std::fprintf(stderr, "FAIL line %d: %s\n", __LINE__, #x); ++bad; } } while (0)

void word(std::uint32_t at, std::uint32_t value) { for (int i = 0; i < 4; ++i) memory[at + unsigned(i)] = std::uint8_t(value >> (24 - 8 * i)); }
void put(std::uint32_t at, float value) { std::uint32_t bits; std::memcpy(&bits, &value, 4); word(at, bits); }
float number(std::uint32_t at) {
    const std::uint8_t* p = &memory[at];
    const std::uint32_t bits = std::uint32_t(p[0]) << 24 | std::uint32_t(p[1]) << 16 | std::uint32_t(p[2]) << 8 | p[3];
    float value;
    std::memcpy(&value, &bits, 4);
    return value;
}
bool near(float a, float b) { return a > b * 0.9999f && a < b * 1.0001f; }

void race() {
    for (std::uint32_t i = 0; i < BYTES; ++i) memory[LIST + i] = std::uint8_t(0x11 + 7 * i);
    word(LIST + 0x80, TABLE);
    put(LIST + 0x3C, 1.1f);   // the size of all objects, and the limit of each view
    for (std::uint32_t i = 0; i < 3; ++i) {
        put(LIST + 0x90 + 4 * i, i == 1 ? 0.015f : 0.009f);
        word(TABLE + 4 * i, ENTRIES + 0x20 * i);
        word(ENTRIES + 0x20 * i + 4, VIEWS + NEXT * i);
        word(VIEWS + NEXT * i + 0x270, kinds[i]);
    }
    made = memory;
}
// The job of one view. The game gets every byte back after it.
void view(std::uint32_t index) {
    ppu_context c{};
    c.gpr[1] = STACK; c.gpr[3] = LIST; c.gpr[4] = index;
    const int before = jobs;
    motorstorm_visible_set(&c);
    while (g_trampoline_fn) { const auto next = g_trampoline_fn; g_trampoline_fn = nullptr; next(&c); }   // as the caller does
    CHECK(jobs == before + 1 && memory == made);
}
// How far away the last job still draws a part of this size, and how far it keeps the fuller model.
float drawn(float part) { return part / limit; }
float fuller() { return size / 0.1f; }
bool is(int percent) {
    const float times = float(percent) / 100.0f;
    view(0);
    const bool picture = size == 1.1f && limit == 0.009f;   // the same bits
    view(1);
    const bool shadows = near(drawn(0.3f), 20.0f * times) && near(fuller(), 11.0f * times) && (percent != 100 || (size == 1.1f && limit == 0.015f));
    view(2);
    return picture && shadows && size == 1.1f && limit == 0.009f;
}
// The job reads the list in a tail call, which the hook has to finish before it puts the numbers back.
void job(void* context) {
    const ppu_context* c = static_cast<ppu_context*>(context);
    CHECK(c->gpr[3] == LIST);
    size = number(LIST + 0x3C);
    limit = number(LIST + 0x90 + 4 * std::uint32_t(c->gpr[4]));
    for (std::size_t i = 0; i < memory.size(); ++i) {
        const bool ours = (i >= LIST + 0x3C && i < LIST + 0x40) || (i >= LIST + 0x94 && i < LIST + 0x98);
        if (!ours && memory[i] != made[i]) { CHECK(!"another byte has changed"); break; }
    }
    ++jobs;
}
}  // namespace

void game_original_visible_set(ppu_context* c) {
    CHECK(c->gpr[1] == STACK && c->gpr[3] == LIST && c->gpr[4] < 3);
    if (breaks) throw std::runtime_error("the game stops here");
    g_trampoline_fn = job;
}

int main(int, char** arguments) {
    vm_base = memory.data();
    const int start = std::atoi(arguments[1]);   // what the switch means at the start
    race();
    CHECK(is(start) && is(start));
    for (const int percent : {1000, 400, 200, 100, 200}) {   // the menu, while the game runs
        shadow_distance::choose(std::to_string(percent).c_str());
        CHECK(is(percent) && shadow_distance::percent() == percent);
    }
    for (const char* const text : {"", "0", "150", "-200", "far", "2000", "20", "10000"}) {   // not a value: the game as it is
        shadow_distance::choose("200");
        shadow_distance::choose(text);
        CHECK(shadow_distance::percent() == 100 && is(100));
    }
    shadow_distance::choose("400");   // the game gets its numbers back, also when the job ends early
    breaks = true;
    bool thrown = false;
    try { view(1); } catch (const std::runtime_error&) { thrown = true; }
    CHECK(thrown && memory == made);
    breaks = false;
    CHECK(is(400));
    if (bad) return 1;
    std::puts("shadow distance: passed");
    return 0;
}
