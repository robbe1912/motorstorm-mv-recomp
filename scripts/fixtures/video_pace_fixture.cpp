// Authored clock and call counts for src/motorstorm/video_pace.cpp.
#include "ppu_recomp.h"
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <map>

static std::int64_t s_now;
static unsigned s_shown[2];
static std::int64_t s_last[2], s_least = 1000000000;

// The byte of the title: 0 takes a new picture. Its address is in a slot of the TOC.
static constexpr std::uint32_t s_toc = 0x100000, s_byte_at = 0x5000;
static std::uint8_t s_skip;
static unsigned s_calls;

static void bad_address(std::uint32_t address) {
    std::fprintf(stderr, "FAIL address %x\n", static_cast<unsigned>(address));
    std::exit(1);
}
// The film: the player at 0x1000, what it draws with, its pixels and their texture. Only in the mode "shape".
static float s_aspect;
static std::map<std::uint32_t, std::uint32_t> s_words;
static std::uint32_t s_drawn[3];
static bool s_leaves;
extern "C" float rsx_d3d12_picture_aspect(void) { return s_aspect; }
extern "C" thread_local void (*g_trampoline_fn)(void*);
thread_local void (*g_trampoline_fn)(void*) = nullptr;
static void drawn(void*) {
    s_drawn[0] = s_words[0x3214];
    s_drawn[1] = s_words[0x3220];
    s_drawn[2] = s_words[0x3238];
}
void vm_write32(std::uint32_t address, std::uint32_t value) {
    if (!s_words.count(address)) bad_address(address);
    s_words[address] = value;
}
std::uint32_t vm_read32(std::uint32_t address) {
    const auto word = s_words.find(address);
    if (word != s_words.end()) return word->second;
    if (address != s_toc - 0x3498) bad_address(address);
    return s_byte_at;
}
std::uint8_t vm_read8(std::uint32_t address) {
    if (address != s_byte_at) bad_address(address);
    return s_skip;
}
void vm_write8(std::uint32_t address, std::uint8_t value) {
    if (address != s_byte_at) bad_address(address);
    s_skip = value;
}

std::int64_t motorstorm_video_pace_fixture_now() { return s_now; }
// VideoPlayer::Render: the byte changes at each call, and 0 took a picture.
void game_original_video_render(ppu_context* context) {
    ++s_calls;
    if (!s_words.empty()) {
        if (s_leaves) throw 1;
        g_trampoline_fn = drawn;   // the drawing ends with a tail call
        return;
    }
    const bool skip = s_skip != 0;
    s_skip ^= 1;
    if (skip) return;
    const unsigned player = context->gpr[3] == 0x1000 ? 0 : 1;
    if (s_shown[player] && s_now - s_last[player] < s_least) s_least = s_now - s_last[player];
    s_last[player] = s_now;
    ++s_shown[player];
}
void motorstorm_video_pace(ppu_context*);

static void check(bool ok, const char* what) {
    if (!ok) { std::fprintf(stderr, "FAIL %s: %u %u least %lld\n", what, s_shown[0], s_shown[1],
                            static_cast<long long>(s_least)); std::exit(1); }
}
// `seconds` of calls at `hz` for `players` players; each player's pictures land in s_shown.
static void play(double hz, int seconds, unsigned players) {
    const auto step = static_cast<std::int64_t>(1e9 / hz);
    const std::int64_t end = s_now + seconds * std::int64_t{1000000000};
    s_shown[0] = s_shown[1] = 0;
    s_least = 1000000000;
    for (; s_now < end; s_now += step)
        for (unsigned player = 0; player < players; ++player) {
            ppu_context context;
            context.gpr[2] = s_toc;
            context.gpr[3] = player ? 0x2000 : 0x1000;
            motorstorm_video_pace(&context);
        }
}

// One call with the film: the texture that the drawing saw, and it is as before afterwards.
static bool film(float aspect, std::uint32_t rows) {
    s_words = {{0x1004, 0x3000}, {0x300C, 0x3100}, {0x318C, 0x3200}, {0x3214, 0x0445BB80}, {0x3220, 0x0445BB80},
               {0x3224, 0x0001A529}, {0x3238, 0x050002D0}, {0x3240, 0x00101400}};
    const auto before = s_words;
    s_aspect = aspect;
    std::memset(s_drawn, 0, sizeof s_drawn);
    ppu_context context;
    context.gpr[2] = s_toc;
    context.gpr[3] = 0x1000;
    motorstorm_video_pace(&context);
    if (g_trampoline_fn) { const auto next = g_trampoline_fn; g_trampoline_fn = nullptr; next(&context); }   // the caller
    const std::uint32_t offset = 0x0445BB80 + rows * 0x1400;
    return s_words == before && s_drawn[0] == offset && s_drawn[1] == offset && s_drawn[2] == 0x050002D0 - 2 * rows;
}
// The film is not there, or not a picture of rows: nothing is looked at behind it and nothing changes.
static bool without(std::uint32_t address, std::uint32_t value) {
    s_words = {{0x1004, 0x3000}, {0x300C, 0x3100}, {0x318C, 0x3200}, {0x3214, 0x0445BB80}, {0x3220, 0x0445BB80},
               {0x3224, 0x0001A529}, {0x3238, 0x050002D0}, {0x3240, 0x00101400}};
    s_words[address] = value;
    const auto before = s_words;
    s_aspect = 43.0f / 18.0f;
    ppu_context context;
    context.gpr[2] = s_toc;
    context.gpr[3] = 0x1000;
    motorstorm_video_pace(&context);
    if (g_trampoline_fn) { const auto next = g_trampoline_fn; g_trampoline_fn = nullptr; next(&context); }
    return s_words == before && s_drawn[1] == before.at(0x3220) && s_drawn[2] == before.at(0x3238);
}
static void shape() {
    check(film(43.0f / 18.0f, 92), "21:9 shows 536 of the 720 rows");
    check(film(2.35f, 88) && film(32.0f / 9.0f, 180), "whole rows, and 32:9 shows half of them");
    check(film(0.0f, 0) && film(16.0f / 9.0f, 0) && film(4.0f / 3.0f, 0), "a film in its own shape and a narrower picture stay");
    check(without(0x1004, 0) && without(0x300C, 0) && without(0x318C, 0), "no film");
    check(without(0x3224, 0x00018529) && without(0x3240, 0) && without(0x3238, 0), "not a picture of rows");
    film(43.0f / 18.0f, 92);
    const auto before = s_words;
    ppu_context context;
    context.gpr[2] = s_toc;
    context.gpr[3] = 0x1000;
    s_leaves = true;
    bool out = false;
    try { motorstorm_video_pace(&context); } catch (int) { out = true; }
    s_leaves = false;
    check(out && s_words == before, "the game leaves the drawing: the texture is as before");
}

int main(int argc, char** argv) {
    const char* mode = argc > 1 ? argv[1] : "";
    if (!std::strcmp(mode, "shape")) {
        shape();
        return 0;
    }
    s_now = 5000000000;
    if (!std::strcmp(mode, "off")) {
        play(175, 10, 1);
        check(s_shown[0] >= 875 && s_shown[0] <= 876, "every second call takes a picture");
        return 0;
    }
    play(175, 1, 1);
    check(s_calls >= 175, "each call draws");
    const double rates[] = {60.0, 87.5, 144.0, 175.0, 500.0};
    for (double hz : rates) {
        play(hz, 100, 1);
        check(s_shown[0] >= 2996 && s_shown[0] <= 2999, "29.97 pictures a second");
        check(s_least >= 33366667 - static_cast<std::int64_t>(1e9 / hz), "even spacing");
    }
    play(20, 100, 1);
    check(s_shown[0] >= 1999, "a slow game takes a picture at each call");
    // Nine frames of 33 ms, then one of 50 ms.
    s_shown[0] = 0;
    for (int frame = 0; frame < 3000; ++frame) {
        ppu_context context;
        context.gpr[2] = s_toc;
        context.gpr[3] = 0x1000;
        motorstorm_video_pace(&context);
        s_now += frame % 10 ? 33000000 : 50000000;
    }
    check(s_shown[0] >= 2990, "an uneven 30 fps loses no pictures");
    play(175, 100, 2);
    check(s_shown[0] >= 2996 && s_shown[0] <= 2999 && s_shown[1] >= 2996 && s_shown[1] <= 2999, "two players");
    // A long stop is not made up for with a burst.
    s_now += 60 * std::int64_t{1000000000};
    play(175, 1, 1);
    check(s_shown[0] >= 29 && s_shown[0] <= 31, "no burst after a stop");
    return 0;
}
