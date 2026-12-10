/* Time-stamped events of the marker wait path ([JOB_TRACE] lines on stderr).
 *
 * MS_JOB_TRACE=1 turns the events on. Any other value, or no value, turns them off.
 * When the events are off, a call reads no clock and writes no line.
 *
 * The time stamp uses the clock of the wait profile ([NATIVE_JOB_WAIT_PROFILE]):
 * QueryPerformanceCounter on Windows, steady clock nanoseconds elsewhere. The lines
 * print raw ticks. The wait profile lines of the same run give the frequency.
 *
 * Lines, with one stable key order:
 *   [JOB_TRACE] event=add_job thread=<tid> t=<qpc> list=0x<ea> job=0x<ea>
 *   [JOB_TRACE] event=kernel_enter thread=<tid> t=<qpc> image=<n>
 *   [JOB_TRACE] event=kernel_exit thread=<tid> t=<qpc> image=<n>
 *   [JOB_TRACE] event=commit thread=<tid> t=<qpc> line=0x<ea> wanted=<0|1>
 *
 * The helper is header-only. The fixture checks compile the adapters as single
 * translation units without a link step for more units. */
#pragma once
#include <atomic>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <cstdarg>
#if defined(_WIN32) && !defined(MOTORSTORM_JOB_WAIT_FIXTURE)
#include <Windows.h>
#else
#include <chrono>
#include <functional>
#include <thread>
#endif

namespace motorstorm {

// The environment is read one time for the process.
inline bool job_trace_on() noexcept {
    static const bool on = [] {
        const char* mode = std::getenv("MS_JOB_TRACE");
        return mode && !std::strcmp(mode, "1");
    }();
    return on;
}

// Returns false when the clock fails. `tick` keeps the raw count.
inline bool job_trace_clock(std::uint64_t& tick) noexcept {
#if defined(_WIN32) && !defined(MOTORSTORM_JOB_WAIT_FIXTURE)
    LARGE_INTEGER counter;
    if (!QueryPerformanceCounter(&counter) || counter.QuadPart < 0) return false;
    tick = static_cast<std::uint64_t>(counter.QuadPart);
    return true;
#else
    const auto count = std::chrono::duration_cast<std::chrono::nanoseconds>(
        std::chrono::steady_clock::now().time_since_epoch()).count();
    if (count < 0) return false;
    tick = static_cast<std::uint64_t>(count);
    return true;
#endif
}

inline std::uint64_t job_trace_thread() noexcept {
#if defined(_WIN32) && !defined(MOTORSTORM_JOB_WAIT_FIXTURE)
    return GetCurrentThreadId();
#else
    return std::hash<std::thread::id>{}(std::this_thread::get_id());
#endif
}

// Reads the clock and writes one line. Does nothing when the events are off or
// the clock fails.
inline void job_trace_line(const char* event, const char* keys, ...) noexcept {
    if (!job_trace_on()) return;
    std::uint64_t tick = 0;
    if (!job_trace_clock(tick)) return;
    va_list args;
    va_start(args, keys);
    std::fprintf(stderr, "[JOB_TRACE] event=%s thread=%llu t=%llu ", event,
                 static_cast<unsigned long long>(job_trace_thread()),
                 static_cast<unsigned long long>(tick));
    std::vfprintf(stderr, keys, args);
    va_end(args);
    std::fputc('\n', stderr);
}

}  // namespace motorstorm
