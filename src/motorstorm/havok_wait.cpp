// The PPU side of MS_HAVOK_WAIT (havok_wait.h), and the sleep of both sides.
#include "havok_wait.h"
#include "ppu_recomp.h"

#include <atomic>
#include <chrono>
#include <cstdio>
#include <cstdlib>

#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#pragma comment(lib, "onecore.lib")   // WaitOnAddress, as in spu_coherency.c
#else
#include "win32_compat.h"
#endif

void game_original_havok_semaphore_acquire(ppu_context*);
void game_original_havok_semaphore_release(ppu_context*);
extern "C" std::uint32_t sysmem_spu_alias_fixup(std::uint32_t);

namespace havok_wait {
// At the first wait and not at the start of the process: main() can set switches first.
bool enabled() {
    static const bool on = [] {
        const char* const text = std::getenv("MS_HAVOK_WAIT");
        return text && text[0] == '1' && !text[1];
    }();
    return on;
}

namespace {
// How many threads sleep, by the line of their counter. It is only a filter: a release with
// nobody asleep costs one load.
struct alignas(64) Sleepers { std::atomic<int> count{0}; std::atomic<unsigned> woken{0}; };   // woken: how often a release did that
Sleepers sleepers[64];
Sleepers& sleepers_of(std::uint32_t counter) { return sleepers[counter >> 7 & 63]; }

// The PPU and the SPU can reach a page by two guest addresses. Both sleep and wake on one host address.
volatile std::uint32_t* host_word(std::uint32_t counter) {
    return reinterpret_cast<volatile std::uint32_t*>(vm_base + sysmem_spu_alias_fixup(counter));
}

std::atomic<unsigned long long> sleeps{0}, wakes{0}, late{0};
void report() {
    const Counts now = counts();
    std::fprintf(stderr, "[havok-wait] sleeps=%llu wakes=%llu late=%llu\n", now.sleeps, now.wakes, now.late);
}
}  // namespace

Counts counts() { return {sleeps.load(), wakes.load(), late.load()}; }

void wait_counter(std::uint32_t counter) {
    volatile std::uint32_t* const word = host_word(counter);
    if (pause_until([=] { return *word != 0; })) return;   // a plain read: an old value costs one more pause
    Sleepers& own = sleepers_of(counter);
    // The count is a locked operation. A release writes the word with a locked operation, or before the locked
    // store that frees the lock of its line, and then reads the count. So the release sees this thread, or the
    // compare inside WaitOnAddress, under the lock of the wait queue, sees the raised word and returns at once.
    own.count.fetch_add(1);
    const unsigned woken = own.woken.load();
    std::uint32_t zero = 0;
    const unsigned long long number = sleeps.fetch_add(1, std::memory_order_relaxed);
    // Late is a sleep to its end, the counter is raised, and no release woke this line. What WaitOnAddress returns
    // then is not the same on each host, and it also returns at once when the word changed before the sleep.
    const auto start = std::chrono::steady_clock::now();
    WaitOnAddress(word, &zero, sizeof zero, kSleepMs);
    const bool slept = std::chrono::steady_clock::now() - start >= std::chrono::milliseconds(kSleepMs) / 2;
    if (slept && *word != 0 && own.woken.load() == woken) late.fetch_add(1, std::memory_order_relaxed);
    own.count.fetch_sub(1);
    if (number % 16384 == 0) report();
}

void released(std::uint32_t counter, int count) {
    if (count <= 0 || sleepers_of(counter).count.load() == 0) return;
    void* const word = const_cast<std::uint32_t*>(host_word(counter));
    wakes.fetch_add(1, std::memory_order_relaxed);
    sleepers_of(counter).woken.fetch_add(1);
    if (count == 1) WakeByAddressSingle(word); else WakeByAddressAll(word);
}
}  // namespace havok_wait

// Guest function hkSemaphoreBusyWait::acquire() 0xB15968: r3 = this, the word at this + 4 points to the
// counter. It takes one count, or waits until there is one. The registers are those that the attempt of the
// guest leaves when it succeeds; ctr and the word below the stack pointer, which only its delay changes, are dead.
void motorstorm_havok_semaphore_acquire(ppu_context* context) {
    if (!havok_wait::enabled()) { game_original_havok_semaphore_acquire(context); return; }
    const std::uint32_t counter = vm_read32(static_cast<std::uint32_t>(context->gpr[3]) + 4);
    for (;;) {
        const std::uint32_t value = vm_read32(counter);
        if (value == 0) { havok_wait::wait_counter(counter); continue; }
        context->reserve_addr = counter;       // the lwarx: ppu_stwcx32 refuses without it
        context->reserve_value = value;
        if (ppu_stwcx32(counter, value, value - 1)) {
            context->gpr[9] = counter;
            context->gpr[11] = value;
            context->gpr[0] = static_cast<std::uint64_t>(value) - 1;
            context->reserve_addr = 0;
            context->cr = (context->cr & 0x0FFFFFF0u) | 2u << 28 | (static_cast<std::int32_t>(value) < 0 ? 8u : 4u);
            return;
        }
    }
}

// Guest function hkSemaphoreBusyWait::release(int) 0xB159D4: r3 = this, r4 = counts. SPU tasks and PPU
// workers wait on semaphores of the same kind, so each release looks for sleepers of both.
void motorstorm_havok_semaphore_release(ppu_context* context) {
    if (!havok_wait::enabled()) { game_original_havok_semaphore_release(context); return; }
    const std::uint32_t counter = vm_read32(static_cast<std::uint32_t>(context->gpr[3]) + 4);
    const int count = static_cast<std::int32_t>(context->gpr[4]);
    game_original_havok_semaphore_release(context);
    havok_wait::released(counter, count);
}
