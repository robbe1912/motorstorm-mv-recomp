// Authored fixture of the filtered marker wake (SPURS_MARKER_WAKE=2). The check compiles the
// production adapter with the stand-in ppu_recomp.h of this directory and this file. A job
// list lives at guest address 0x5000: taken at +18, active at +20 to +31, in the line 0x5000.
// One store of the stand-in line is one commit of the line: taken in the low halfword, the
// value of the six lanes in the high halfword. The check compiles with
// MOTORSTORM_JOB_WAIT_WAKE_FALLBACK_MS=200, so that a lost wake shows as a wait of 200 ms.
// A poll of the wait reads seven counters; the reads on the waiting thread count the polls.
// Prints one record per scenario.
#include <atomic>
#include <chrono>
#include <thread>
#include <cstdio>
#include <cstring>
#include <Windows.h>
#include "ps3emu/spu_host_line_commit.h"
#include "ppu_recomp.h"

void motorstorm_job_marker_wait(ppu_context*);
// The adapter calls this when it refuses its switches. The wait then returns no result.
unsigned g_original_calls = 0;
void game_original_job_marker_wait(ppu_context*) { ++g_original_calls; }
// The runtime defines this pointer. The adapter installs its hook with SPURS_MARKER_WAKE=1 or 2.
extern "C" { void (*g_spu_host_line_commit_hook)(std::uint32_t) = nullptr; }

namespace {
constexpr std::uint64_t kList = 0x5000;
constexpr std::uint16_t kMarker = 3;
constexpr unsigned kStalePolls = 64;   // polls before the first timed step of the wait
constexpr unsigned kCommitting = 10000;
using Clock = std::chrono::steady_clock;

std::atomic<std::uint32_t> g_line{1u};            // taken 1, lanes 0: the marker is not complete
thread_local bool g_in_hook = false;              // the hook reads the counters on the committing thread
thread_local unsigned g_reads = 0;                // counter reads of the polls on the waiting thread
bool g_hold_taken = false;                        // scenario "stale": the first 64 reads of taken return 1
unsigned g_taken_reads = 0;
unsigned g_original_calls = 0;

std::uint64_t now_ms() {
    return static_cast<std::uint64_t>(std::chrono::duration_cast<std::chrono::milliseconds>(
        Clock::now().time_since_epoch()).count());
}

ppu_context context() {
    ppu_context ctx;
    std::memset(&ctx, 0xa5, sizeof(ctx));
    ctx.gpr[3] = 0x1000;   // wait object: the job list address is at +4
    ctx.gpr[4] = kMarker;
    return ctx;
}

// The runtime reports a commit of the job list line.
void commit() {
    if (!g_spu_host_line_commit_hook) return;
    g_in_hook = true;
    g_spu_host_line_commit_hook(static_cast<std::uint32_t>(kList));
    g_in_hook = false;
}

struct Result {
    std::uint64_t ns = 0;
    unsigned polls = 0;
    int complete = 0;
};

Result wait_once() {
    auto ctx = context();
    const unsigned before = g_reads;
    const auto start = Clock::now();
    motorstorm_job_marker_wait(&ctx);
    const auto ns = static_cast<std::uint64_t>(std::chrono::duration_cast<std::chrono::nanoseconds>(
        Clock::now() - start).count());
    return {ns, (g_reads - before) / 7, ctx.gpr[0] == kMarker ? 1 : 0};
}

std::uint64_t elapsed_ms(const Result& result) { return result.ns / 1000000; }

void report(const char* scenario, const Result& result) {
    std::printf("[job_marker_wake_filter] scenario=%s elapsed=%llu polls=%u complete=%d\n", scenario,
                static_cast<unsigned long long>(elapsed_ms(result)), result.polls, result.complete);
}

void scenario_before() {
    g_line.store((3u << 16) | 3u);   // the marker is complete before the wait
    report("before", wait_once());
}

// Scenario "wake": one committing report ends the wait. Scenario "lag": taken reaches the
// marker first; that commit does not complete the marker. Scenario "fallback": the counters
// complete without a commit report.
void scenario_delayed(int kind) {
    g_line.store(1u);
    std::thread commit_thread([kind] {
        if (kind == 2) std::this_thread::sleep_for(std::chrono::milliseconds(5));
        if (kind == 2) { g_line.store((0u << 16) | 3u); commit(); }
        std::this_thread::sleep_for(std::chrono::milliseconds(kind == 2 ? 15 : 20));
        g_line.store((3u << 16) | 3u);
        if (kind != 0) commit();
    });
    const Result result = wait_once();
    commit_thread.join();
    report(kind == 0 ? "fallback" : kind == 1 ? "wake" : "lag", result);
}

// Scenario "stale": the last lane read of the 64th poll completes the marker and reports the
// commit on the waiting thread. Taken was read before the commit: that poll does not see the
// completion, and the next step must not rest on the fallback time.
void scenario_stale() {
    g_line.store(1u); g_hold_taken = true; g_taken_reads = 0;
    report("stale", wait_once());
}

double turns_per_ns() {
    volatile int sink = 0;
    const auto start = Clock::now();
    for (int i = 0; i < 100000; ++i) sink = sink + 1;
    const auto ns = std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now() - start).count();
    return ns > 0 ? 100000.0 / static_cast<double>(ns) : 0.5;
}

void spin_ns(double ns, double turns_per_ns) {
    volatile int sink = 0;
    const unsigned turns = static_cast<unsigned>(ns * turns_per_ns);
    for (unsigned i = 0; i < turns; ++i) sink = sink + 1;
}

void pause() { YieldProcessor(); }

// Scenario "concurrent": the committing thread resets the list, waits 12 to 42 us, then stores
// taken = marker and reports the commit; 50 us later it stores the lane value and reports the
// commit. The waiter is blocked before the first commit, so each wait reads 64 polls before
// its step: with the filter the step ends at the second commit only (65 polls), without it
// the first commit wakes the waiter, who polls and steps again (66 polls). `extra` counts the
// waits with a second step; `lost` counts the waits of 150 ms or more (the fallback time).
// Scenario "race": the first commit comes 0 to 12 us after the reset and the second 0 to 42 us
// after the first, so that the second commit lands in the polls, at the entry of the step or
// in the window between the waiting flag and the wait of the step. The assertions are: no
// wait is lost, every wait completes, and with the filter at most 1 % of the waits of each
// set have a second step.
void scenario_concurrent(bool apart) {
    const double turns = turns_per_ns();
    std::atomic<unsigned> lost{0}, extra{0}, polls_total{0}, bad{0};
    // The committing thread starts iteration i after the waiter finished iteration i - 1.
    std::atomic<unsigned> ready{0}, consumed{0};
    std::thread signaler([&] {
        for (unsigned i = 0; i < kCommitting; ++i) {
            while (consumed.load(std::memory_order_acquire) != i) pause();
            g_line.store(1u);   // list reset between two waits: no commit report
            ready.store(i + 1, std::memory_order_release);
            spin_ns(apart ? 12000.0 + (i % 600) * 50.0 : (i % 600) * 20.0, turns);
            g_line.store((0u << 16) | 3u);   // taken reaches the marker: not complete
            commit();
            spin_ns(apart ? 50000.0 : (i % 300) * 100.0, turns);
            g_line.store((3u << 16) | 3u);   // the lanes reach the marker: complete
            commit();
        }
    });
    std::uint64_t ns_total = 0;
    for (unsigned i = 0; i < kCommitting; ++i) {
        while (ready.load(std::memory_order_acquire) != i + 1) pause();
        const Result result = wait_once();
        consumed.store(i + 1, std::memory_order_release);
        ns_total += result.ns;
        polls_total += result.polls;
        if (result.ns >= 150000000ull) lost.fetch_add(1);
        if (result.polls >= kStalePolls + 2) extra.fetch_add(1);
        if (!result.complete) bad.fetch_add(1);
    }
    signaler.join();
    std::printf("[job_marker_wake_filter] scenario=%s elapsed=%llu polls=%u complete=%d lost=%u extra=%u\n",
                apart ? "concurrent" : "race", static_cast<unsigned long long>(ns_total / 1000000),
                polls_total.load(), bad.load() == 0 ? 1 : 0, lost.load(), extra.load());
}
}

std::uint32_t vm_read32(std::uint64_t address) { return address == 0x1004 ? static_cast<std::uint32_t>(kList) : 0u; }
std::uint16_t vm_read16(std::uint64_t address) {
    if (!g_in_hook) ++g_reads;
    if (address == kList + 20 + 5 * 2 && g_hold_taken && !g_in_hook && g_taken_reads >= kStalePolls) {
        g_hold_taken = false;
        g_line.store((3u << 16) | 3u);
        commit();
    } else if (address == kList + 18 && g_hold_taken && !g_in_hook && ++g_taken_reads <= kStalePolls) {
        return 1;
    }
    const std::uint32_t line = g_line.load();
    return static_cast<std::uint16_t>(address == kList + 18 ? line & 0xffffu : line >> 16);
}

int main() {
    std::setvbuf(stdout, nullptr, _IONBF, 0);
    std::printf("[job_marker_wake_filter] installed=%d\n", g_spu_host_line_commit_hook ? 1 : 0);
    scenario_before();
    scenario_delayed(1);
    scenario_delayed(2);
    scenario_stale();
    scenario_delayed(0);
    scenario_concurrent(true);
    scenario_concurrent(false);
    return 0;
}
