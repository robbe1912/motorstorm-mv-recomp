#pragma once
#include <cstdint>

struct MotorstormHavokSyncCounts {
    std::uint64_t ppu_acq;
    std::uint64_t ppu_park;
    std::uint64_t ppu_rel;
    std::uint64_t spu_acq;
    std::uint64_t spu_park;
    std::uint64_t spu_rel;
    std::uint64_t spu_lock;
    std::uint64_t spu_unlock;
    std::uint64_t fallbacks;
};

extern "C" void motorstorm_havok_sync_counts(MotorstormHavokSyncCounts* out);
