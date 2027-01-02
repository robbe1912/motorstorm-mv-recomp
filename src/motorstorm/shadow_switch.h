#pragma once

#include <atomic>
#include <cstdlib>
#include <cstring>

// SHADOWS OFF in SETTINGS: RSX_SHADOW_SCALE=off at the start. Any other value is the size of the shadow map.
namespace shadow_switch {

inline std::atomic<int> state{-1};   // 1: shadows; 0: none; -1: nobody has chosen yet

inline void choose(const char* text) { state = std::strcmp(text, "off") != 0; }
inline bool on() {
    if (state < 0) {
        const char* const text = std::getenv("RSX_SHADOW_SCALE");
        choose(text ? text : "");
    }
    return state != 0;
}

}  // namespace shadow_switch
