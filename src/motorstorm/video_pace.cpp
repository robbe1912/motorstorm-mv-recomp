// The menu and intro videos play at their own rate.
// VideoPlayer::Render (0x2644D0) takes the next decoded picture at every second
// call and draws the old one again at the others: a byte in the data of the
// title changes at each call. It reads no clock. The pictures of the disc are
// 30000/1001 per second, so the speed is right at 60 calls a second. At 175 a
// video ran at 87.5 pictures a second. The wrapper sets the byte before each
// call: 0 when a picture is due, 1 when none is.
// In a picture that is wider than 16:9 the wrapper also gives the film its shape (film_shape.h).
// Guest addresses are those of the debug ELF with TOC 0xE8A6C0.
#include "ppu_recomp.h"
#include "film_shape.h"
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <stdexcept>
#include <string>

void game_original_video_render(ppu_context*);
extern "C" thread_local void (*g_trampoline_fn)(void*);
#if defined(_WIN32) || defined(MOTORSTORM_VIDEO_PACE_FIXTURE)
extern "C" float rsx_d3d12_picture_aspect(void);   // 0: the picture has the shape of the title's display
#else
static float rsx_d3d12_picture_aspect() { return 0.0f; }   // the D3D12 backend is for Windows
#endif

#ifdef MOTORSTORM_VIDEO_PACE_FIXTURE
std::int64_t motorstorm_video_pace_fixture_now();
#endif

namespace {
bool flag(const char* name, bool unset) {
    const char* mode = std::getenv(name);
    if (mode && std::strcmp(mode, "0") && std::strcmp(mode, "1"))
        throw std::runtime_error(std::string(name) + " must be 0 or 1");
    return mode ? std::strcmp(mode, "0") != 0 : unset;
}

std::int64_t nowNs() {
#ifdef MOTORSTORM_VIDEO_PACE_FIXTURE
    return motorstorm_video_pace_fixture_now();
#else
    return std::chrono::duration_cast<std::chrono::nanoseconds>(
        std::chrono::steady_clock::now().time_since_epoch()).count();
#endif
}

constexpr std::uint32_t kSkipSlot = 0x3498; // TOC - 0x3498: the address of the byte.
constexpr std::int64_t kPictureNs = 33366667; // 1001/30000 s
constexpr std::int64_t kLogNs = 1000000000;

// One entry for each player object. The title has one or two.
struct Player {
    std::uint32_t object = 0;
    std::int64_t due = 0; // The time of the next picture.
};
constexpr unsigned kPlayers = 4;

bool pictureDue(std::uint32_t object, std::int64_t now) {
    static thread_local Player players[kPlayers];
    static thread_local unsigned next = 0;
    Player* player = nullptr;
    for (auto& entry : players)
        if (entry.object == object) player = &entry;
    if (!player) {
        player = &players[next++ % kPlayers];
        *player = {object, now};
    }
    if (now < player->due) return false;
    player->due += kPictureNs;
    // Late: the next call may take one at once, but no more than that one is made up.
    // So a game near 30 fps with uneven frames loses no pictures.
    if (player->due < now) player->due = now;
    return true;
}

void logRate(bool shown, std::int64_t now) {
    static thread_local std::int64_t start = 0;
    static thread_local unsigned calls = 0, pictures = 0;
    if (!start) start = now;
    if (now - start >= kLogNs) {
        std::fprintf(stderr, "[video-pace] calls=%u pictures=%u ms=%lld\n", calls, pictures,
                     static_cast<long long>((now - start) / 1000000));
        start = now;
        calls = pictures = 0;
    }
    ++calls;
    pictures += shown;
}
}

// MS_VIDEO_PACE=0 leaves the byte to the title. Unset or 1 sets it by the clock.
// MS_VIDEO_PACE_LOG=1 prints the calls and the calls with a picture once per second.
void motorstorm_video_pace(ppu_context* context) {
    static const bool enabled = flag("MS_VIDEO_PACE", true);
    static const bool logging = flag("MS_VIDEO_PACE_LOG", false);
    const auto now = nowNs();
    const auto skip = vm_read32(static_cast<std::uint32_t>(context->gpr[2]) - kSkipSlot);
    if (enabled) vm_write8(skip, pictureDue(static_cast<std::uint32_t>(context->gpr[3]), now) ? 0 : 1);
    if (logging) logRate(vm_read8(skip) == 0, now);
    const film_shape::Crop crop(static_cast<std::uint32_t>(context->gpr[3]), rsx_d3d12_picture_aspect());
    game_original_video_render(context);
    while (crop && g_trampoline_fn) {   // a last part of the drawing that the caller would run
        const auto next = g_trampoline_fn;
        g_trampoline_fn = nullptr;
        next(context);
    }
}
