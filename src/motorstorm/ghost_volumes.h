// The ghosts of a time trial throw no shadow, so they also get no dark patch on the ground: an occlusion volume, which the
// game draws for each vehicle and for the rider of a bike (AmbOccVolRenderManager). wreckreation_race.cpp names their scene
// object instances before each picture, and takes these out of the table of the volumes before the game draws it.
#pragma once
#include <array>
#include <atomic>
#include <cstdint>

namespace ghost_volumes {

inline std::array<std::atomic<std::uint32_t>, 21> instances{};   // 0: none. Seven ghosts, then their riders

inline bool left_out(std::uint32_t instance) {
    for (const auto& one : instances)
        if (instance && one.load(std::memory_order_relaxed) == instance) return true;
    return false;
}

}  // namespace ghost_volumes
