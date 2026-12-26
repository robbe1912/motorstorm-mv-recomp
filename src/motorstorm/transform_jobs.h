#pragma once
#include <atomic>
#include <cstdint>
#include <functional>
#include <thread>

namespace motorstorm::jobs {
// Finished evaluations of transform hierarchies, for the arm trace of
// vehicle_step_log.cpp (docs/NATIVE_GAME.md, section "Frame time with whole
// ticks"). The native scene evaluation in scene_hierarchy.cpp and the observer
// of Hierarchy::Evaluate count. One producer writes each pair without a lock;
// a reader samples both words.
inline std::atomic<std::uint64_t> native_finished{0};
inline std::atomic<std::uint32_t> native_thread{0};
inline std::atomic<std::uint64_t> lifted_finished{0};
inline std::atomic<std::uint32_t> lifted_thread{0};

// The hash of the host thread, the same value in each translation unit.
inline std::uint32_t thread_hash() {
    return static_cast<std::uint32_t>(std::hash<std::thread::id>{}(std::this_thread::get_id()));
}
}
