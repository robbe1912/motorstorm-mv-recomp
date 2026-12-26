// Authored fixture of the spin part of the marker wait (MS_JOB_WAIT_SPIN_US). The check compiles
// the production adapter (its Windows build or its POSIX build) with the stand-in ppu_recomp.h of
// this directory and this file. A job list lives at guest address 0x5000: taken at +18, active at
// +20 to +31, all in the 128-byte line 0x5000. argv[1] names the scenario; MS_JOB_WAIT_SPIN_US and
// SPURS_MARKER_WAKE come from the environment, one process per scenario.
// The counter line of the adapter prints at the first wait that ends one second after the previous
// line. After a scenario the fixture sleeps 1.1 s and runs a wait that is complete at its first
// poll: that wait closes the second, and one line holds the samples of the scenario.
// Prints one record on stdout.
#include <atomic>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <thread>
#ifdef _WIN32
#include <Windows.h>
#include "ps3emu/spu_host_line_commit.h"
#endif
#include "ppu_recomp.h"

void motorstorm_job_marker_wait(ppu_context*);
namespace { std::atomic<unsigned> g_original_calls{0}; }
// The guest wait: a spin until the counters complete. It leaves the registers of the context.
void game_original_job_marker_wait(ppu_context* ctx) {
    ++g_original_calls;
    while (vm_read16(0x5000 + 18) < 3 || vm_read16(0x5000 + 20) < 3) std::this_thread::yield();
}
#ifdef _WIN32
// The runtime defines this pointer. The adapter installs its hook with SPURS_MARKER_WAKE=1.
extern "C" { void (*g_spu_host_line_commit_hook)(std::uint32_t) = nullptr; }
#endif

namespace {
std::atomic<unsigned> g_taken{1}, g_active{0};

std::uint64_t now_us() {
    return static_cast<std::uint64_t>(std::chrono::duration_cast<std::chrono::microseconds>(
        std::chrono::steady_clock::now().time_since_epoch()).count());
}

ppu_context context() {
    ppu_context ctx;
    std::memset(&ctx, 0, sizeof(ctx));
    ctx.gpr[3] = 0x1000;   // wait object: the job list address is at +4
    ctx.gpr[4] = 3;        // marker 3
    return ctx;
}

void complete() {
    g_active = 3;          // the six lanes read one value
    g_taken = 3;
}

// One wait of `delay_ms`. `wake`: the completing thread reports the commit of the job list line.
// Returns the time of the wait, 1 when the wait saw the marker complete.
std::uint64_t wait_once(unsigned delay_ms, bool wake, unsigned& complete_waits) {
    g_taken = 1; g_active = 0;
    std::thread commit([delay_ms, wake] {
        std::this_thread::sleep_for(std::chrono::milliseconds(delay_ms));
        complete();
#ifdef _WIN32
        if (wake && g_spu_host_line_commit_hook) g_spu_host_line_commit_hook(0x5000);
#else
        (void)wake;
#endif
    });
    const auto start = now_us();
    auto ctx = context();
    motorstorm_job_marker_wait(&ctx);
    const auto elapsed = now_us() - start;
    commit.join();
    complete_waits += ctx.gpr[0] == 3 ? 1u : 0u;
    return elapsed;
}

// Closes the second of the counter line with a wait that has no step.
void close_second() {
    std::this_thread::sleep_for(std::chrono::milliseconds(1100));
    g_taken = 3; g_active = 3;
    auto ctx = context();
    motorstorm_job_marker_wait(&ctx);
}
}

std::uint32_t vm_read32(std::uint64_t address) { return address == 0x1004 ? 0x5000u : 0u; }
std::uint16_t vm_read16(std::uint64_t address) {
    if (address == 0x5000 + 18) return static_cast<std::uint16_t>(g_taken.load());
    return static_cast<std::uint16_t>(g_active.load());
}

int main(int argc, char** argv) {
    const char* scenario = argc > 1 ? argv[1] : "";
    unsigned delay = 12, count = 1;
    bool wake = false, fallback = false;
    if (!std::strcmp(scenario, "off")) { delay = 30; }
    else if (!std::strcmp(scenario, "spin_short")) { delay = 30; }
    else if (!std::strcmp(scenario, "spin_all")) { delay = 30; }
    else if (!std::strcmp(scenario, "spin_wake")) { wake = true; count = 5; }
    else if (!std::strcmp(scenario, "spin_twice")) { delay = 20; count = 2; }
    else if (!std::strcmp(scenario, "bad")) { delay = 5; count = 3; fallback = true; }
    else { std::fprintf(stderr, "unknown scenario %s\n", scenario); return 2; }
    std::uint64_t elapsed = 0;
    unsigned complete_waits = 0;
    for (unsigned i = 0; i < count; ++i) elapsed += wait_once(delay, wake, complete_waits);
    if (!fallback) close_second();
    std::printf("[job_wait_spin] scenario=%s elapsed_us=%llu waits=%u complete=%u original=%u\n", scenario,
                static_cast<unsigned long long>(elapsed), count, complete_waits,
                g_original_calls.load());
    return 0;
}
