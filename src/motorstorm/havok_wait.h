// MS_HAVOK_WAIT=1: a thread that waits inside a Havok step sleeps (off by default).
//
// The two PPU workers and the four SPU tasks of a step wait for each other in busy-wait
// semaphores (hkSemaphoreBusyWait: PPU 0xB15968, SPU 0xAA90) and at the lock of the job queue
// (cellSyncMutex, SPU 0xAE98). On the console each of them has a processor of its own. Here each
// one that waits keeps a hardware thread of the host busy, and on a Steam Deck all of them are
// needed for something else.
//
// With the switch a waiter looks at the counter in the guest memory for some microseconds and
// then sleeps on that word. Only two pieces of guest code raise a counter:
// hkSemaphoreBusyWait::release() on the PPU (0xB159D4) and the loop of cellAtomicIncr32 in the
// step task (LS 0xAD3C). Both are bound, and each wakes one sleeper for each count after its
// store. The count itself is still taken with the atomic operation of the guest. At the queue
// lock a waiter reads the ticket with a plain load until it is its own: the guest makes one
// GETLLAR after the other there, and each of them takes the one host lock of all atomics,
// which the owner of the queue needs to free it.
//
// havok_wait.cpp has the PPU side, havok_wait_spu.cpp the SPU side.
#pragma once
#include <cstdint>
#include <immintrin.h>

namespace havok_wait {
bool enabled();   // MS_HAVOK_WAIT=1, read at the first wait

// One pause takes 30 to 45 ns on a desktop processor and 21 ns on a Steam Deck.
constexpr unsigned kPauses = 800;
// The longest sleep. A Havok step is shorter, so only an error ends a sleep this way.
constexpr unsigned kSleepMs = 4;

template <class Ready> bool pause_until(Ready ready) {
    for (unsigned i = 0; i < kPauses; ++i) {
        if (ready()) return true;
        _mm_pause();
    }
    return false;
}
// The counter at this guest address was 0. Returns when it is not 0, or after a sleep.
void wait_counter(std::uint32_t counter);
// `count` counts were added to it.
void released(std::uint32_t counter, int count);
// Since the start. late: sleeps that lasted to their end although the counter was raised, because nobody woke them.
struct Counts { unsigned long long sleeps, wakes, late; };
Counts counts();
}  // namespace havok_wait
