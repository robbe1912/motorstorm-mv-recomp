#pragma once

#include <cstdint>

namespace motorstorm::game {

struct Float4 {
    float value[4];
};

struct Matrix4 {
    Float4 row[4];
};

// Caller-owned host buffers. Parents precede their children; roots parent
// themselves. Local and world matrices occupy separate buffers.
struct WorldTransforms {
    std::uint32_t count;
    const Matrix4* local;
    Matrix4* world;
    const std::uint32_t* parent;
    std::uint32_t* root;
    bool transforms_dirty;
    bool topology_dirty;
    // Set by the evaluation. The root table is only right after a topology change
    // that the PPU evaluated. The SPU job of the game takes the root from the
    // parents and leaves the table as it is; the pending roots here are the right
    // ones, and the caller must not write them back.
    bool stale_roots = false;
};

// Requires x86 AVX/FMA and strict floating-point compilation. Updates host
// buffers only. On invalid inputs or unsupported numeric range, discard the
// pending outputs; callers commit completed results after this returns.
void evaluate_world_transforms(WorldTransforms& transforms);

}
