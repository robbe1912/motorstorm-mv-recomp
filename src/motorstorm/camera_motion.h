#pragma once

#include <atomic>
#include <cstdio>
#include <cstdlib>
#include <cstring>

// Two movements of the picture that a player can switch off: MOTION BLUR and SCREEN SHAKE in SETTINGS,
// MS_MOTION_BLUR and MS_SCREEN_SHAKE at the start. 1 is the game (default), 0 leaves the movement out.
namespace camera_motion {

class Switch {
public:
    using Read = const char* (*)();   // the text of the environment
    explicit Switch(Read read) : read_(read) {}
    void choose(const char* text) {
        const bool off = !std::strcmp(text, "0");
        if (!off && std::strcmp(text, "1")) std::fprintf(stderr, "[camera] MS_MOTION_BLUR, MS_SCREEN_SHAKE: %s is not 0 or 1, so 1\n", text);
        on_ = !off;
    }
    bool on() {
        if (on_ < 0) {
            const char* const text = read_();
            choose(text && *text ? text : "1");
        }
        return on_ == 1;
    }

private:
    Read read_;
    std::atomic<int> on_{-1};   // -1: nobody has chosen yet
};

inline Switch blur{[]() -> const char* { return std::getenv("MS_MOTION_BLUR"); }};
inline Switch shake{[]() -> const char* { return std::getenv("MS_SCREEN_SHAKE"); }};

}  // namespace camera_motion
