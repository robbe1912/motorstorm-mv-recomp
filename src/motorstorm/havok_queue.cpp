// The order of the simulation islands in a Havok step (docs/research/HAVOK_STEP.md).
//
// hkMultiThreadedSimulation::processNextJob 0xA6738C puts the first SPU job of each island (subtype 1)
// at the front of the SPU queue, so the workers take the islands in reverse. Island 0 is mostly the
// largest one: it starts last, and its last jobs run when the other workers have nothing left to do.
// MS_HAVOK_LARGE_FIRST=1 puts such a job at the front only when no earlier island of the step has more
// constraints, else at the back. The other jobs of an island still go to the front. Islands do not
// share bodies, so their order changes no result of the solver.
#include "ppu_recomp.h"
#include <atomic>
#include <cstdint>
#include <cstdio>
#include <cstdlib>

void game_original_job_add(ppu_context*);

void motorstorm_job_add(ppu_context* context) {
    static const bool enabled = [] { const char* t = std::getenv("MS_HAVOK_LARGE_FIRST"); return t && *t == '1'; }();
    if (enabled && static_cast<std::uint32_t>(context->gpr[6]) == 2 && static_cast<std::uint32_t>(context->gpr[5]) == 0) {
        const std::uint32_t job = static_cast<std::uint32_t>(context->gpr[4]);
        if (vm_read16(job) == 1) {
            static std::atomic<std::uint32_t> largest{0};
            static std::atomic<unsigned long long> front{0}, back{0};
            const std::uint32_t island = vm_read16(job + 2), size = vm_read16(job + 0x12);
            if (island == 0) largest.store(0, std::memory_order_relaxed);
            std::uint32_t seen = largest.load(std::memory_order_relaxed);
            const bool first = size >= seen;
            while (size > seen && !largest.compare_exchange_weak(seen, size, std::memory_order_relaxed)) {}
            if (!first) context->gpr[5] = 1;
            const unsigned long long n = (first ? front : back).fetch_add(1, std::memory_order_relaxed) + 1;
            if (first && (n == 1 || (n & 0xFFFF) == 0))
                std::fprintf(stderr, "[havok-queue] front=%llu back=%llu\n", n, back.load());
        }
    }
    game_original_job_add(context);
}
