#pragma once

#include <atomic>
#include <cstdio>
#include <cstdlib>
#include <cstring>

// How far away an object still throws its shadow: SHADOW DISTANCE in SETTINGS, MS_SHADOW_DISTANCE at the start. In
// percent of the distance of the game: 100 is the game (default), 200 is twice as far.
namespace shadow_distance {

inline constexpr const char* kValues[] = {"100", "200", "400", "1000"};
inline constexpr int kCount = 4;

inline std::atomic<int> chosen{-1};   // -1: nobody has chosen yet

inline void choose(const char* text) {
    int percent = 0;
    for (const char* const value : kValues)
        if (!std::strcmp(text, value)) percent = std::atoi(value);
    if (!percent) {
        std::fprintf(stderr, "[shadows] MS_SHADOW_DISTANCE: %s is not 100, 200, 400 or 1000, so 100\n", text);
        percent = 100;
    }
    chosen = percent;
}
inline int percent() {
    if (chosen < 0) {
        const char* const text = std::getenv("MS_SHADOW_DISTANCE");
        choose(text && *text ? text : "100");
    }
    return chosen;
}

}  // namespace shadow_distance
