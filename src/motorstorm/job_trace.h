/* Binary event buffer of the job path (job_trace.bin in the run directory).
 *
 * MS_JOB_TRACE=1 turns the events on. Any other value, or no value, turns them
 * off. When the events are off, a call reads no clock, takes no lock and
 * writes no byte.
 *
 * Event path, per event, with the events on:
 *   1. one load of the thread-local buffer pointer,
 *   2. one load and one store of the event counter of the thread,
 *   3. one clock read,
 *   4. one 16-byte store into the buffer of the thread.
 * There is no lock, no allocation, no I/O and no virtual call. Each thread has
 * one buffer of 2^22 events (64 MB) that the first event of the thread
 * allocates. The buffer is a ring: when it is full, the oldest event goes and
 * the header of the file records the count of the lost events.
 *
 * Event, 16 bytes little endian: uint64 t, uint32 code, uint32 value.
 *   t     raw count of QueryPerformanceCounter on Windows, steady clock
 *         nanoseconds elsewhere (the clock of the wait profile)
 *   code  kind in bits 0..7, thread role in bits 8..15, lane in bits 16..23
 *   value see the kinds
 *
 * Kinds and values:
 *   1 wait_start    value = guest return address of the wait
 *   2 wait_end      value = duration in clock counts
 *   3 kernel_enter  value = SPU image
 *   4 kernel_exit   value = SPU image
 *   5 commit        value = guest line address; bit 31 of code = 1 when the
 *                  line is in the waited range of the job list
 *   6 add_job       value = guest address of the job
 *   10..18          SPURS lane events of libs/spurs/spurs_lane_trace.h; bits
 *                  16..31 of value = workload id
 * Thread roles: 1 = PPU thread, 2 = SPURS coordinator thread, 16 + lane = lane.
 *
 * MS_JOB_TRACE_DIR names the directory of the file; the default is the working
 * directory. A thread of this header copies new events into the file four
 * times a second, so the file is complete up to 250 ms when a guard ends the
 * process. The header of the file holds the clock frequency, the count of
 * each thread and the lost events; scripts/run.py prints them to job_trace.txt.
 *
 * The helper is header-only. The fixture checks compile the adapters as single
 * translation units without a link step for more units. */
#pragma once
#include <atomic>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <ctime>
#if defined(_WIN32) && !defined(MOTORSTORM_JOB_WAIT_FIXTURE)
#include <Windows.h>
#else
#include <functional>
#include <thread>
#endif

namespace motorstorm {
namespace job_trace {

inline constexpr unsigned kEventBits = 22;
inline constexpr std::uint32_t kCapacity = 1u << kEventBits;
inline constexpr unsigned kSlots = 32;
inline constexpr std::uint32_t kHeaderBytes = 4096;
inline constexpr std::uint32_t kMagic = 0x4A425431u;   // JBT1
inline constexpr std::uint32_t kRolePpu = 1, kRoleKernel = 2, kRoleLane = 16;

enum Kind : std::uint32_t {
    kWaitStart = 1, kWaitEnd, kKernelEnter, kKernelExit, kCommit, kAddJob,
    kLanePick = 10, kLanePickNone, kLaneRunBegin, kLaneRunEnd, kLanePark,
    kLaneWake, kLanePass, kLaneKick, kLanePoll
};

struct Event {
    std::uint64_t t;
    std::uint32_t code, value;
};
static_assert(sizeof(Event) == 16, "job_trace.bin holds 16-byte events");

// Slot state: 0 free, 1 in use, 2 the buffer of the thread was not allocated.
struct alignas(64) Slot {
    std::atomic<std::uint64_t> count{0};
    std::atomic<std::uint32_t> state{0};
    std::uint32_t role, lane, thread;
    std::uint64_t flushed{0};   // flusher thread only
    Event* events;
};
static_assert(sizeof(Slot) == 64, "job_trace.bin holds 64-byte slot records");

inline Slot slots[kSlots];
inline std::atomic<std::uint64_t> frequency{0};
// Both are zero before the first event of a thread: constant initialization,
// so a read needs no guard check.
inline thread_local Slot* tls_slot = nullptr;
inline thread_local std::uint32_t tls_role = kRolePpu;

inline std::uint64_t now() noexcept {
#if defined(_WIN32) && !defined(MOTORSTORM_JOB_WAIT_FIXTURE)
    LARGE_INTEGER counter;
    QueryPerformanceCounter(&counter);
    return static_cast<std::uint64_t>(counter.QuadPart);
#else
    return static_cast<std::uint64_t>(std::chrono::duration_cast<std::chrono::nanoseconds>(
        std::chrono::steady_clock::now().time_since_epoch()).count());
#endif
}

inline std::uint64_t clock_frequency() noexcept {
#if defined(_WIN32) && !defined(MOTORSTORM_JOB_WAIT_FIXTURE)
    LARGE_INTEGER hz;
    QueryPerformanceFrequency(&hz);
    return static_cast<std::uint64_t>(hz.QuadPart);
#else
    return 1000000000ull;
#endif
}

inline void flush() noexcept;   // defined below

inline void flush_forever() noexcept {
    for (;;) {
        flush();
#if defined(_WIN32) && !defined(MOTORSTORM_JOB_WAIT_FIXTURE)
        Sleep(250);
#else
        std::this_thread::sleep_for(std::chrono::milliseconds(250));
#endif
    }
}

// Opens the file and starts the flusher. Called one time, before any event.
inline void start() noexcept {
    std::atomic_store_explicit(&frequency, clock_frequency(), std::memory_order_relaxed);
    flush();
    std::atexit(flush);
#if defined(_WIN32) && !defined(MOTORSTORM_JOB_WAIT_FIXTURE)
    HANDLE thread = CreateThread(nullptr, 1u << 18, [](LPVOID) -> DWORD { flush_forever(); return 0; },
                                 nullptr, 0, nullptr);
    if (thread) CloseHandle(thread);
#else
    std::thread([] { flush_forever(); }).detach();
#endif
}

// Reads the environment one time for the process.
inline bool on() noexcept {
    static const bool value = [] {
        const char* mode = std::getenv("MS_JOB_TRACE");
        if (mode && !std::strcmp(mode, "1")) start();
        return mode && !std::strcmp(mode, "1");
    }();
    return value;
}

// First event of a thread: take a slot and allocate the buffer. Returns 0
// when the process has no slot or memory left; that thread then records nothing.
inline Slot* take_slot() noexcept {
    Slot* result = nullptr;
    for (Slot& slot : slots) {
        std::uint32_t free_slot = 0;
        if (!slot.state.compare_exchange_strong(free_slot, 1, std::memory_order_acq_rel)) continue;
#if defined(_WIN32) && !defined(MOTORSTORM_JOB_WAIT_FIXTURE)
        slot.events = static_cast<Event*>(VirtualAlloc(nullptr, kCapacity * sizeof(Event),
                                                       MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE));
#else
        slot.events = static_cast<Event*>(std::calloc(kCapacity, sizeof(Event)));
#endif
        if (!slot.events) {
            slot.state.store(2, std::memory_order_release);
            return nullptr;
        }
        slot.role = tls_role;
#if defined(_WIN32) && !defined(MOTORSTORM_JOB_WAIT_FIXTURE)
        slot.thread = GetCurrentThreadId();
#else
        slot.thread = static_cast<std::uint32_t>(std::hash<std::thread::id>{}(std::this_thread::get_id()));
#endif
        result = &slot;
        break;
    }
    return result;
}

// Sets the role of the thread (and the lane for a lane thread).
inline void set_role(std::uint32_t role, std::uint32_t lane = 0) noexcept {
    tls_role = role;
    if (Slot* slot = tls_slot) {
        slot->role = role;
        slot->lane = lane;
    }
}

// Records one event. Call only when on() is true.
inline std::uint64_t event(std::uint32_t kind, std::uint32_t value, std::uint32_t lane = 0,
                            std::uint32_t flag = 0) noexcept {
    Slot* slot = tls_slot;
    if (!slot) {
        slot = take_slot();
        if (!slot) return 0;
        tls_slot = slot;
    }
    const std::uint64_t count = slot->count.load(std::memory_order_relaxed);
    Event& record = slot->events[count & (kCapacity - 1)];
    record.t = now();
    record.code = kind | (tls_role << 8) | (lane << 16) | flag;
    record.value = value;
    slot->count.store(count + 1, std::memory_order_release);
    return record.t;
}

inline void put64(unsigned char* p, std::uint64_t v) noexcept { std::memcpy(p, &v, 8); }
inline void put32(unsigned char* p, std::uint32_t v) noexcept { std::memcpy(p, &v, 4); }

// Copies the events after the last copy into the slot region of the thread and
// rewrites the header. A reader sees an event only after its counter is higher.
inline void flush() noexcept {
    if (!frequency.load(std::memory_order_relaxed)) return;
    const char* directory = std::getenv("MS_JOB_TRACE_DIR");
    char path[1024];
    std::snprintf(path, sizeof path, "%s%sjob_trace.bin", directory ? directory : "",
                  directory && *directory ? "/" : "");
    FILE* file = std::fopen(path, "r+b");
    if (!file) return;
    unsigned char header[kHeaderBytes];
    std::memset(header, 0, sizeof header);
    put32(header + 0, kMagic);
    put32(header + 4, 1);
    put32(header + 8, sizeof(Event));
    put32(header + 12, kSlots);
    put64(header + 16, frequency.load(std::memory_order_relaxed));
    put32(header + 24, kEventBits);
    for (unsigned i = 0; i < kSlots; i++) {
        Slot& slot = slots[i];
        const std::uint64_t count = slot.count.load(std::memory_order_acquire);
        unsigned char* record = header + 64 + i * sizeof(Slot);
        put64(record, count);
        put64(record + 8, count > kCapacity ? count - kCapacity : 0);
        put32(record + 16, slot.role);
        put32(record + 20, slot.lane);
        put32(record + 24, slot.thread);
        put32(record + 28, slot.state.load(std::memory_order_relaxed));
        if (count <= slot.flushed) continue;
        const std::uint64_t begin = slot.flushed & (kCapacity - 1);
        const std::uint64_t total = count - slot.flushed;
        const std::uint64_t first = total < kCapacity - begin ? total : kCapacity - begin;
        const std::uint64_t base = kHeaderBytes + static_cast<std::uint64_t>(i) * kCapacity * sizeof(Event);
#if defined(_WIN32)
        _fseeki64(file, static_cast<__int64>(base + begin * sizeof(Event)), SEEK_SET);
#else
        fseeko(file, static_cast<off_t>(base + begin * sizeof(Event)), SEEK_SET);
#endif
        std::fwrite(slot.events + begin, sizeof(Event), static_cast<std::size_t>(first), file);
        if (total > first)
            std::fwrite(slot.events, sizeof(Event), static_cast<std::size_t>(total - first), file);
        slot.flushed = count;
    }
#if defined(_WIN32)
    _fseeki64(file, 0, SEEK_SET);
#else
    fseeko(file, 0, SEEK_SET);
#endif
    std::fwrite(header, 1, sizeof header, file);
    std::fclose(file);
}

// The hook variable of the fork runtime (default 0: no hook).
extern "C" {
// A fixture can link this header without the SPURS runtime, so the zero
// definition stands here as it does in the header of the fork.
#if defined(_MSC_VER)
__declspec(selectany)
#elif defined(__GNUC__) || defined(__clang__)
__attribute__((weak))
#endif
void (*spurs_lane_trace_hook)(unsigned, unsigned, unsigned, unsigned) = 0;
}

// Hook of the SPURS lane trace (libs/spurs/spurs_lane_trace.h). A pass event
// of the coordinator thread has role 2. Every other lane event has role
// 16 + lane and names the lane in code bits 16..23. A kick comes from the
// thread that published a job: a game thread, a lane thread or the coordinator
// thread. That thread keeps its role, so the waits of a game thread stay
// events of a PPU thread.
inline void lane_hook(unsigned lane, unsigned kind, unsigned wid, unsigned value) noexcept {
    if (kind != kLaneKick) set_role(kind == kLanePass ? kRoleKernel : kRoleLane + lane, lane);
    event(kind, value | (wid << 16), lane);
}

struct LaneHook {
    LaneHook() noexcept {
        if (on()) spurs_lane_trace_hook = lane_hook;
    }
};

}  // namespace job_trace
}  // namespace motorstorm

namespace motorstorm {

// Installs the lane hook at process start when MS_JOB_TRACE=1. Put this line
// in one translation unit of the game.
#define MOTORSTORM_JOB_TRACE_LANE_HOOK \
    static motorstorm::job_trace::LaneHook job_trace_lane_hook_;

// Records one event of the thread and returns its clock count (0 when the
// events are off).
inline std::uint64_t job_trace_event(std::uint32_t kind, std::uint32_t value) noexcept {
    return job_trace::on() ? job_trace::event(kind, value) : 0;
}

// Same, with bit 31 of code set (a commit in the waited range of the job list).
inline void job_trace_flagged(std::uint32_t kind, std::uint32_t value, bool flag) noexcept {
    if (job_trace::on()) job_trace::event(kind, value, 0, flag ? 0x80000000u : 0);
}

}  // namespace motorstorm
