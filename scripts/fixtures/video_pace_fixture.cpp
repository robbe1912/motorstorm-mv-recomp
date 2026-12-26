// Authored clock and call counts for src/motorstorm/video_pace.cpp.
#include "ppu_recomp.h"
#include <cstdio>
#include <cstdlib>
#include <cstring>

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
std::uint32_t vm_read32(std::uint32_t address) {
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

int main(int argc, char** argv) {
    const char* mode = argc > 1 ? argv[1] : "";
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
