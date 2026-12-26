// Random steps through src/motorstorm/havok_queue.cpp against an authored rule. Mode off: the priority of
// the caller. Mode on: an SPU job of subtype 1 that asks for the front gets it only when no earlier island
// of the step has more constraints. The routine must call the original once and write no guest memory.
#include "ppu_recomp.h"
#include <algorithm>
#include <cstdio>
#include <cstring>
#include <random>
#include <string>

void motorstorm_job_add(ppu_context*);
std::uint8_t memory[0x10000];

namespace {
ppu_context seen;
int originals, failures;
void check(bool good, const char* what) { if (!good && ++failures < 20) std::printf("FAIL %s\n", what); }
void put(std::uint32_t at, std::uint32_t v) { memory[at] = static_cast<std::uint8_t>(v >> 8); memory[at + 1] = static_cast<std::uint8_t>(v); }
}
void game_original_job_add(ppu_context* c) { ++originals; seen = *c; }

int main(int argc, char** argv) {
    const bool on = argc > 1 && std::string(argv[1]) == "on";
    std::mt19937 rng(20261225);
    const auto pick = [&rng](std::uint32_t n) { return static_cast<std::uint32_t>(rng() % n); };
    int behind = 0;
    for (int step = 0; step < 4000; ++step) {
        std::uint32_t largest = 0;
        const std::uint32_t islands = 1 + pick(12);
        for (std::uint32_t island = 0; island < islands; ++island) {
            // The first jobs of the islands arrive in order, with other jobs between them.
            for (std::uint32_t other = pick(4); other > 0; --other) {
                std::uint32_t type = pick(10), queue = pick(4), given = pick(2);
                if (type == 1 && queue == 2 && given == 0) given = 1;
                const std::uint32_t job = 0x100 + 0x80 * pick(64);
                put(job, type); put(job + 2, pick(12)); put(job + 0x12, pick(0x10000));
                ppu_context c{}; c.gpr[3] = 0x7000; c.gpr[4] = job; c.gpr[5] = given; c.gpr[6] = queue;
                originals = 0; motorstorm_job_add(&c);
                check(originals == 1 && seen.gpr[4] == job && seen.gpr[5] == given && seen.gpr[6] == queue, "another job keeps its place");
            }
            const std::uint32_t job = 0x100 + 0x80 * pick(64), count = pick(8) ? pick(300) : pick(0x10000);
            put(job, 1); put(job + 2, island); put(job + 0x12, count);
            std::uint8_t before[sizeof memory]; std::memcpy(before, memory, sizeof memory);
            ppu_context c{}; for (auto& r : c.gpr) r = rng(); c.gpr[4] = job; c.gpr[5] = 0; c.gpr[6] = 2;
            ppu_context expected = c;
            if (on && count < largest) { expected.gpr[5] = 1; ++behind; }
            largest = std::max(largest, count);
            originals = 0; motorstorm_job_add(&c);
            check(originals == 1, "one call of the original");
            check(!std::memcmp(&seen, &expected, sizeof seen), "registers of the original");
            check(!std::memcmp(before, memory, sizeof memory), "guest memory");
        }
    }
    check(!on || behind > 1000, "islands behind a larger one");
    std::printf(failures ? "%d failures\n" : "havok islands: passed (%d failures)\n", failures);
    return failures ? 1 : 0;
}
