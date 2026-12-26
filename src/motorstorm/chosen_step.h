#pragma once
// The step of the main timer T1 that frame_time.cpp chose for the frame that runs,
// in place of the measured time.
#include <cstdint>

namespace chosen_step {
struct Step {
    std::uint32_t mode = 0; // the TimeMode of T1; 0: T1 takes the measured time
    std::int64_t us = 0;    // the step without the time rate
};

inline Step& current() {
    static thread_local Step value;
    return value;
}
} // namespace chosen_step
