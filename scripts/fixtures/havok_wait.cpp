// The waits of an authored Havok step for src/motorstorm/havok_wait.cpp and havok_wait_spu.cpp.
// No game data. The stand-ins of the guest functions do what the comments of those files say of them.
#include "ppu_recomp.h"
#include "spu_context.h"
#include "havok_wait.h"

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <thread>
#include <vector>

void motorstorm_havok_semaphore_acquire(ppu_context*);
void motorstorm_havok_semaphore_release(ppu_context*);
extern "C" void motorstorm_havok_spu_delay(spu_context*);
extern "C" void motorstorm_havok_spu_ticket(spu_context*);
extern "C" void motorstorm_havok_spu_release(spu_context*);

using Clock = std::chrono::steady_clock;
alignas(128) static std::uint8_t memory[0x20000];
std::uint8_t* vm_base = memory;
thread_local ppu_context* running;
std::atomic<int> looks;

// The upper half of the memory is a second address of the lower one, as the system area is for the SPUs.
constexpr std::uint32_t kAlias = 0x10000;
extern "C" std::uint32_t sysmem_spu_alias_fixup(std::uint32_t ea) { return ea & (kAlias - 1); }

static std::atomic<int> bad, ppu_attempts, ppu_releases, spu_attempts, spu_releases, spu_tickets;
#define CHECK(x) do { if (!(x)) { std::printf("line %d: %s\n", __LINE__, #x); ++bad; } } while (0)

constexpr std::uint32_t kObject = 0x100, kCounter = 0x4094;       // a semaphore, and its counter inside a line
constexpr std::uint32_t kLocal = 0x2000, kFrame = 0x3000;         // the same semaphore in the local store of a task

static void put(std::uint32_t ea, std::uint32_t value) { word_at(ea).store(swap32(value)); }
static void pass_time(int us) { const auto end = Clock::now() + std::chrono::microseconds(us); while (Clock::now() < end) {} }
static double us_since(Clock::time_point start) { return std::chrono::duration<double, std::micro>(Clock::now() - start).count(); }

// hkSemaphoreBusyWait::acquire(): attempts with a delay between them. The registers of the attempt that takes a count.
void game_original_havok_semaphore_acquire(ppu_context* c) {
    ++ppu_attempts;
    const std::uint32_t counter = vm_read32(std::uint32_t(c->gpr[3]) + 4);
    for (;;) {
        const std::uint32_t value = vm_read32(counter);
        if (value) {
            c->reserve_addr = counter;
            c->reserve_value = value;
            if (ppu_stwcx32(counter, value, value - 1)) {
                c->gpr[9] = counter;
                c->gpr[11] = value;
                c->gpr[0] = std::uint64_t(value) - 1;
                c->reserve_addr = 0;
                c->cr = (c->cr & 0x0FFFFFF0u) | 0x20000000u | (std::int32_t(value) < 0 ? 8u : 4u);
                return;
            }
        }
        std::this_thread::yield();
    }
}
static void add(std::uint32_t counter, std::uint32_t count) {
    std::atomic<std::uint32_t>& word = word_at(counter);
    std::uint32_t old = word.load();
    while (!word.compare_exchange_weak(old, swap32(swap32(old) + count))) {}
}
void game_original_havok_semaphore_release(ppu_context* c) {
    ++ppu_releases;
    add(vm_read32(std::uint32_t(c->gpr[3]) + 4), std::uint32_t(c->gpr[4]));
}
// The delay of the SPU: r6 counts to r7, one store of 0 in the frame for each round. Then the next attempt of the
// guest: it takes a count when there is one, and says so in r3.
extern "C" void game_original_havok_spu_delay(spu_context* c) {
    ++spu_attempts;
    std::uint32_t rounds = 0;
    for (std::uint32_t& i = c->gpr[6]._u32[0]; i != c->gpr[7]._u32[0]; ++i) { std::memset(c->ls + kFrame, 0, 4); ++rounds; }
    for (int i = 1; i < 4; ++i) c->gpr[6]._u32[i] += rounds;
    c->gpr[90]._u32[0] = rounds;
    std::uint32_t counter = 0;
    for (int i = 0; i < 4; ++i) counter = counter << 8 | c->ls[kLocal + 4 + i];
    std::atomic<std::uint32_t>& word = word_at(counter);
    std::uint32_t old = word.load();
    c->gpr[3]._u32[0] = 0;
    while (swap32(old)) if (word.compare_exchange_weak(old, swap32(swap32(old) - 1))) { c->gpr[3]._u32[0] = 1; break; }
}
extern "C" void game_original_havok_spu_release(spu_context* c) { ++spu_releases; add(c->gpr[7]._u32[0] | (c->gpr[3]._u32[0] & 124u), 1); }
extern "C" void game_original_havok_spu_ticket(spu_context* c) {
    ++spu_tickets;
    const std::uint32_t mutex = (c->gpr[3]._u32[0] & ~127u) | (c->gpr[6]._u32[0] & 124u);
    while (vm_read32(mutex) >> 16 != c->gpr[8]._u32[0]) std::this_thread::yield();
}

static void acquire() {
    ppu_context c{};
    c.gpr[3] = kObject;
    running = &c;
    motorstorm_havok_semaphore_acquire(&c);
    running = nullptr;
}
static void release(int count) {
    ppu_context c{};
    c.gpr[3] = kObject;
    c.gpr[4] = std::uint64_t(std::int64_t(count));
    motorstorm_havok_semaphore_release(&c);
}
// A task that acquires: the delay and the attempt until one takes a count. `alias`: the task has the second address.
struct Task {
    std::vector<spu_context> store = std::vector<spu_context>(1);
    spu_context* c = store.data();
    explicit Task(bool alias) {
        const std::uint32_t counter = kCounter + (alias ? kAlias : 0);
        for (int i = 0; i < 4; ++i) c->ls[kLocal + 4 + i] = std::uint8_t(counter >> (24 - 8 * i));
        c->gpr[80]._u32[0] = kLocal;
        c->gpr[7]._u32[0] = counter & ~127u;
        c->gpr[3]._u32[0] = counter & 127u;
    }
    void acquire() {
        do {
            for (std::uint32_t& lane : c->gpr[6]._u32) lane = 0;
            for (std::uint32_t& lane : c->gpr[7]._u32) lane = 1000;
            motorstorm_havok_spu_delay(c);
        } while (!c->gpr[3]._u32[0]);
    }
    void release(bool alias) {
        const std::uint32_t counter = kCounter + (alias ? kAlias : 0);
        c->gpr[7]._u32[0] = counter & ~127u;
        c->gpr[3]._u32[0] = 0x40000u - 0x80u + (counter & 127u);   // in the copy of the line in local store
        motorstorm_havok_spu_release(c);
    }
};

// With the switch off each function is the one of the guest.
static void off() {
    put(kCounter, 2);
    acquire(); release(1); acquire();
    CHECK(ppu_attempts == 2 && ppu_releases == 1 && vm_read32(kCounter) == 1);
    Task task(false);
    task.acquire();
    CHECK(spu_attempts == 1 && task.c->gpr[90]._u32[0] == 1000 && vm_read32(kCounter) == 0);
    task.release(false);
    CHECK(spu_releases == 1 && vm_read32(kCounter) == 1);
}

// What a guest function leaves behind.
static void registers() {
    for (std::uint32_t value : {1u, 7u, 0x80000001u}) {
        ppu_context ours{}, guest{};
        for (ppu_context* c : {&ours, &guest}) {
            for (int i = 0; i < 32; ++i) c->gpr[i] = 0xAAAA0000u + std::uint32_t(i);
            c->gpr[3] = kObject;
            c->cr = 0x9ABCDEF1u;
            put(kCounter, value);
            running = c;
            if (c == &ours) motorstorm_havok_semaphore_acquire(c); else game_original_havok_semaphore_acquire(c);
            running = nullptr;
            CHECK(vm_read32(kCounter) == value - 1);
        }
        CHECK(!std::memcmp(&ours, &guest, sizeof(std::uint64_t) * 32) && ours.cr == guest.cr && ours.reserve_addr == guest.reserve_addr);
    }
    CHECK(ppu_attempts == 3);                                    // only the three of the comparison
    put(kCounter, 1);
    Task task(false);
    task.c->ls[kFrame] = 1;
    task.acquire();
    CHECK(task.c->gpr[90]._u32[0] == 1 && !task.c->ls[kFrame]);  // one round, and the frame as after 1000
    for (std::uint32_t lane : task.c->gpr[6]._u32) CHECK(lane == 1000);
    // The same code with other counts is not this delay.
    put(kCounter, 1);
    task.c->gpr[6]._u32[0] = 5; task.c->gpr[7]._u32[0] = 15;
    motorstorm_havok_spu_delay(task.c);
    CHECK(task.c->gpr[90]._u32[0] == 10);
}

// A waiter sleeps, and a release of either side at either address wakes it long before the sleep ends by itself.
template <class Wait, class Wake> static double wake_time(Wait wait, Wake wake) {
    std::vector<double> times;
    for (int round = 0; round < 60; ++round) {
        put(kCounter, 0);
        std::atomic<bool> ready{false};
        Clock::time_point end;
        std::thread sleeper([&] { ready = true; wait(); end = Clock::now(); });
        while (!ready) std::this_thread::yield();
        pass_time(700 + 37 * round);   // after its pauses, inside its sleep
        const auto start = Clock::now();
        wake();
        sleeper.join();
        times.push_back(std::chrono::duration<double, std::micro>(end - start).count());
        CHECK(vm_read32(kCounter) == 0);
    }
    std::sort(times.begin(), times.end());
    return times[times.size() * 3 / 4];
}
static void wakes() {
    for (int alias = 0; alias < 2; ++alias) {
        Task sleeper(alias), waker(!alias);
        const double times[] = {
            wake_time([] { acquire(); }, [] { release(1); }),
            wake_time([] { acquire(); }, [&] { waker.release(!alias); }),
            wake_time([&] { sleeper.acquire(); }, [] { release(1); }),
            wake_time([&] { sleeper.acquire(); }, [&] { waker.release(!alias); }),
        };
        for (double time : times) { CHECK(time < 1000.0); if (time >= 1000.0) std::printf("a wake takes %.0f us\n", time); }
    }
    // Several counts wake several sleepers. The time of the last one.
    std::vector<double> times;
    for (int round = 0; round < 12; ++round) {
        put(kCounter, 0);
        std::vector<std::thread> group;
        std::atomic<int> up{0};
        std::atomic<double> last{0};
        Clock::time_point start;
        for (int i = 0; i < 4; ++i) group.emplace_back([&] {
            ++up;
            acquire();
            const double t = us_since(start);
            for (double seen = last; t > seen && !last.compare_exchange_weak(seen, t);) {}
        });
        while (up < 4) std::this_thread::yield();
        pass_time(900);
        start = Clock::now();
        release(4);
        for (std::thread& t : group) t.join();
        CHECK(vm_read32(kCounter) == 0);
        times.push_back(last);
    }
    std::sort(times.begin(), times.end());
    CHECK(times[8] < 2000.0);
    CHECK(havok_wait::counts().late <= 1);   // one: a release right at the end of a sleep
}

// A counter that goes up without a release: nobody wakes the sleeper, and the line in the log must say so on each host.
static void late() {
    int told = 0;
    for (int round = 0; round < 8; ++round) {
        put(kCounter, 0);
        const auto before = havok_wait::counts();
        std::thread sleeper([] { acquire(); });
        while (havok_wait::counts().sleeps == before.sleeps) std::this_thread::yield();
        pass_time(500);
        put(kCounter, 1);
        sleeper.join();
        told += havok_wait::counts().late == before.late + 1;
    }
    CHECK(told >= 6);
}

// A waiter leaves the processor alone: in 40 ms it looks at the counter only some times.
static void rest() {
    for (int spu = 0; spu < 2; ++spu) {
        put(kCounter, 0);
        Task task(false);
        const int looked = looks, tried = spu_attempts;
        const auto before = havok_wait::counts();
        std::thread waiter([&] { if (spu) task.acquire(); else acquire(); });
        std::this_thread::sleep_for(std::chrono::milliseconds(40));
        CHECK(looks - looked < 400 && spu_attempts - tried < 400);
        release(1);
        waiter.join();
        CHECK(havok_wait::counts().late - before.late <= 1);   // the sleeps before it ended with a counter of 0
    }
}

// Six threads pass counts around, as the workers and the tasks of a step do.
static void traffic() {
    put(kCounter, 3);
    std::atomic<long> taken{0};
    std::vector<std::thread> threads;
    for (int i = 0; i < 6; ++i) threads.emplace_back([&, i] {
        Task task(i & 1);
        for (int k = 0; k < 4000; ++k) {
            if (i < 2) acquire(); else task.acquire();
            ++taken;
            for (volatile int spin = 0; spin < (k * 7 + i) % 300; spin = spin + 1) {}
            if ((k + i) & 1) release(1); else task.release(i & 2);
        }
    });
    for (std::thread& t : threads) t.join();
    CHECK(taken == 24000 && vm_read32(kCounter) == 3);
}

// At the queue lock a waiter looks at the ticket itself, and the guest code has the last word.
static void ticket() {
    constexpr std::uint32_t mutex = 0x5010;
    std::vector<spu_context> store(1);
    spu_context& t = store[0];
    t.gpr[3]._u32[0] = mutex & ~127u;
    t.gpr[6]._u32[0] = 0x3F80u + (mutex & 127u);
    t.gpr[8]._u32[0] = 7;
    put(mutex, 6u << 16 | 9u);
    std::thread owner([] { std::this_thread::sleep_for(std::chrono::microseconds(5)); put(0x5010, 7u << 16 | 9u); });
    motorstorm_havok_spu_ticket(&t);
    owner.join();
    CHECK(spu_tickets == 1 && vm_read32(mutex) >> 16 == 7);
    // The line by its second address: the ticket is served already, so the wait ends at the first look.
    std::memset(memory + kAlias + mutex, 0, 4);
    t.gpr[3]._u32[0] += kAlias;
    double least = 1e9, all_pauses = 1e9;
    for (int round = 0; round < 300; ++round) {
        auto start = Clock::now();
        motorstorm_havok_spu_ticket(&t);
        least = std::min(least, us_since(start));
        start = Clock::now();
        havok_wait::pause_until([] { return false; });
        all_pauses = std::min(all_pauses, us_since(start));
    }
    CHECK(least * 2 < all_pauses);   // how long a pause takes depends on the processor: 4 to 45 ns
}

// SPU_LOCKSTEP=1: the SPU side is the one of the guest, and a release of it still wakes a thread of the PPU.
static void turns() {
    put(kCounter, 1);
    Task task(false);
    task.acquire();
    CHECK(task.c->gpr[90]._u32[0] == 1000);
    put(kCounter, 0);
    std::thread sleeper([] { acquire(); });
    std::this_thread::sleep_for(std::chrono::milliseconds(1));
    task.release(false);
    sleeper.join();
    CHECK(vm_read32(kCounter) == 0 && havok_wait::counts().sleeps > 0);
}

int main(int argc, char** argv) {
    if (argc != 2) return 2;
    if (std::getenv("SET_LATE")) {   // as a preset of the title
#ifdef _WIN32
        _putenv_s("MS_HAVOK_WAIT", "1");
#else
        setenv("MS_HAVOK_WAIT", "1", 1);
#endif
    }
    std::thread([] { std::this_thread::sleep_for(std::chrono::seconds(30)); std::puts("a thread waits for ever"); std::_Exit(1); }).detach();
    put(kObject + 4, kCounter);
    if (std::string(argv[1]) == "off") off();
    else if (std::string(argv[1]) == "turns") turns();
    else { registers(); wakes(); late(); rest(); traffic(); ticket(); }
    if (!bad) std::puts("havok wait: passed");
    std::fflush(stdout);
    std::_Exit(bad ? 1 : 0);   // the thread above still sleeps
}
