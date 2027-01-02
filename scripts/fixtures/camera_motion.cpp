// The switches MOTION BLUR and SCREEN SHAKE in an authored frame, for src/motorstorm/camera_motion.cpp. No game data.
#include "motorstorm/camera_motion.h"
#include "ppu_recomp.h"

#include <cstdint>
#include <cstdio>

void motorstorm_blur_view(ppu_context*);
void motorstorm_blur_object(ppu_context*);
void motorstorm_camera_shaken(ppu_context*);

namespace {
enum : std::uint64_t { VIEW = 0x1000, MATRIX = 0x2000, LIST = 0x3000, SHAKE = 0x4000 };
int views, objects, shakes, bad;
std::uint64_t now, last;   // the camera of this frame and of the last one in the view
#define CHECK(x) do { if (!(x)) { std::fprintf(stderr, "FAIL line %d: %s\n", __LINE__, #x); ++bad; } } while (0)

// One frame: whether the camera moved for the blur, whether an object moved, and whether the camera shakes.
struct Frame { bool moved, object, shaken; };
Frame frame(bool jumps = false) {
    const int had = objects, shook = shakes;
    ppu_context c{};
    c.gpr[3] = VIEW; c.gpr[4] = MATRIX + 0x40 * (views + 1); c.gpr[5] = jumps;
    motorstorm_blur_view(&c);
    CHECK(now == MATRIX + 0x40u * static_cast<unsigned>(views));   // the view has the new camera in any case
    c.gpr[3] = LIST; c.gpr[4] = VIEW;
    motorstorm_blur_object(&c);
    c.gpr[3] = SHAKE; c.gpr[4] = MATRIX;
    motorstorm_camera_shaken(&c);
    return {now != last, objects != had, shakes != shook};
}
bool is(Frame f, bool blur, bool shake) { return f.moved == blur && f.object == blur && f.shaken == shake; }
}  // namespace

void game_original_blur_view(ppu_context* c) {
    CHECK(c->gpr[3] == VIEW);
    ++views;
    last = c->gpr[5] ? c->gpr[4] : now;
    now = c->gpr[4];
}
void game_original_blur_object(ppu_context* c) { CHECK(c->gpr[3] == LIST && c->gpr[4] == VIEW); ++objects; }
void game_original_camera_shaken(ppu_context* c) { CHECK(c->gpr[3] == SHAKE && c->gpr[4] == MATRIX); ++shakes; }

int main(int, char** arguments) {
    const bool blur = arguments[1][0] == '1', shake = arguments[2][0] == '1';   // what the switches say at the start
    CHECK(is(frame(), blur, shake) && is(frame(), blur, shake));
    CHECK(views == 2 && objects == (blur ? 2 : 0) && shakes == (shake ? 2 : 0));
    CHECK(!frame(true).moved);          // a jump of the game stays one
    camera_motion::blur.choose("0");    // the menu, while the game runs
    CHECK(is(frame(), false, shake));
    camera_motion::shake.choose("0");
    CHECK(is(frame(), false, false));
    camera_motion::blur.choose("1");
    CHECK(is(frame(), true, false));
    camera_motion::shake.choose("1");
    CHECK(is(frame(), true, true));
    camera_motion::shake.choose("off");   // not a value: the game as it is
    camera_motion::blur.choose("");
    CHECK(is(frame(), true, true) && views == 8);
    if (bad) return 1;
    std::puts("camera motion: passed");
    return 0;
}
