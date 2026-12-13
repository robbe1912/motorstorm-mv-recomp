#include "havok_sync.h"

#ifdef MOTORSTORM_HAVOK_SYNC_FIXTURE
#include "native_havok_sync_api.h"
#else
#include "spu_coherency.h"
#include "ppu_recomp.h"
#endif

#include <atomic>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <limits>

#ifndef MS_HAVOK_SYNC_REPORT_INTERVAL_NS
#define MS_HAVOK_SYNC_REPORT_INTERVAL_NS 10000000000LL
#endif

#ifdef _WIN32
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#elif defined(__linux__)
#include <climits>
#include <ctime>
#include <linux/futex.h>
#include <sched.h>
#include <sys/syscall.h>
#include <unistd.h>
#else
#include <sched.h>
#include <thread>
#endif

// PPU lifted originals live in ppu_recomp.cpp_005.cpp (C++ linkage).
void game_original_havok_sem_ppu_acquire(ppu_context*);
void game_original_havok_sem_ppu_release(ppu_context*);

// SPU lifted originals and code matchers live in spu_0001_at_00F06000/spu_recomp.c (C linkage).
extern "C" {
void game_original_havok_sem_spu_acquire(spu_context*);
void game_original_havok_sem_spu_release(spu_context*);
void game_original_havok_mutex_spu_lock(spu_context*);
void game_original_havok_mutex_spu_unlock(spu_context*);
int game_havok_sem_spu_acquire_code_matches(const spu_context*);
int game_havok_sem_spu_release_code_matches(const spu_context*);
int game_havok_mutex_spu_lock_code_matches(const spu_context*);
int game_havok_mutex_spu_unlock_code_matches(const spu_context*);
void motorstorm_havok_sem_spu_acquire(spu_context*);
void motorstorm_havok_sem_spu_release(spu_context*);
void motorstorm_havok_mutex_spu_lock(spu_context*);
void motorstorm_havok_mutex_spu_unlock(spu_context*);
}

namespace {

constexpr std::uint32_t kCellOk = 0u;
constexpr std::uint32_t kCellSyncErrorAlign = 0x80410110u;
constexpr std::uint32_t kCellSyncErrorNullPointer = 0x80410111u;
constexpr std::uint32_t kAliasStart = 0x45000000u;
constexpr std::uint32_t kAliasEnd = 0x50000000u;
constexpr std::uint32_t kMmioStart = 0xE0000000u;
constexpr unsigned kSemSpinIters = 64u;
constexpr unsigned kMutexSpinIters = 128u;

struct State;
State& state();

struct State {
    bool enabled = false;
    std::atomic<std::uint64_t> ppu_acq{0};
    std::atomic<std::uint64_t> ppu_park{0};
    std::atomic<std::uint64_t> ppu_rel{0};
    std::atomic<std::uint64_t> spu_acq{0};
    std::atomic<std::uint64_t> spu_park{0};
    std::atomic<std::uint64_t> spu_rel{0};
    std::atomic<std::uint64_t> spu_lock{0};
    std::atomic<std::uint64_t> spu_unlock{0};
    std::atomic<std::uint64_t> fallbacks{0};

    static constexpr std::uint64_t kReportMinCheckpoint = 1ull << 16;
    static constexpr std::int64_t kReportIntervalNs =
        static_cast<std::int64_t>(MS_HAVOK_SYNC_REPORT_INTERVAL_NS);
    static constexpr std::int64_t kUnsetReportNs = std::numeric_limits<std::int64_t>::min();

    alignas(64) std::atomic<std::int64_t> next_report_ns{kUnsetReportNs};

    State() {
        const char* mode = std::getenv("MS_NATIVE_HAVOK_SYNC");
        if (!mode || std::strcmp(mode, "0") == 0) {
            enabled = false;
        } else if (std::strcmp(mode, "1") == 0) {
            enabled = true;
        } else {
            std::fprintf(stderr, "NATIVE_HAVOK_SYNC_ERROR MS_NATIVE_HAVOK_SYNC must be 0 or 1\n");
            std::fflush(stderr);
            std::_Exit(2);
        }
        std::atexit(report);
    }

    static void report() {
        const State& s = state();
        const std::uint64_t total =
            s.ppu_acq.load(std::memory_order_relaxed) +
            s.ppu_rel.load(std::memory_order_relaxed) +
            s.spu_acq.load(std::memory_order_relaxed) +
            s.spu_rel.load(std::memory_order_relaxed) +
            s.spu_lock.load(std::memory_order_relaxed) +
            s.spu_unlock.load(std::memory_order_relaxed) +
            s.fallbacks.load(std::memory_order_relaxed);
        if (!s.enabled && total == 0) return;
        std::fprintf(stderr,
            "[native-havok-sync] ppu_acq=%llu ppu_park=%llu ppu_rel=%llu "
            "spu_acq=%llu spu_park=%llu spu_rel=%llu "
            "spu_lock=%llu spu_unlock=%llu fallbacks=%llu\n",
            static_cast<unsigned long long>(s.ppu_acq.load(std::memory_order_relaxed)),
            static_cast<unsigned long long>(s.ppu_park.load(std::memory_order_relaxed)),
            static_cast<unsigned long long>(s.ppu_rel.load(std::memory_order_relaxed)),
            static_cast<unsigned long long>(s.spu_acq.load(std::memory_order_relaxed)),
            static_cast<unsigned long long>(s.spu_park.load(std::memory_order_relaxed)),
            static_cast<unsigned long long>(s.spu_rel.load(std::memory_order_relaxed)),
            static_cast<unsigned long long>(s.spu_lock.load(std::memory_order_relaxed)),
            static_cast<unsigned long long>(s.spu_unlock.load(std::memory_order_relaxed)),
            static_cast<unsigned long long>(s.fallbacks.load(std::memory_order_relaxed)));
        std::fflush(stderr);
    }
};

State& state() {
    static State value;
    return value;
}

inline std::int64_t steady_clock_ns() {
    return static_cast<std::int64_t>(
        std::chrono::duration_cast<std::chrono::nanoseconds>(
            std::chrono::steady_clock::now().time_since_epoch()).count());
}

// Monotonic periodic schedule: lazily arm next_report_ns to now + interval on
// the first checkpoint, then advance to now + interval via CAS when reached so
// an idle pause produces one report on resume instead of a catch-up burst.
inline bool periodic_report_due(State& current) {
    if constexpr (State::kReportIntervalNs <= 0) return false;
    std::int64_t next = current.next_report_ns.load(std::memory_order_relaxed);
    const std::int64_t now = steady_clock_ns();
    if (next == State::kUnsetReportNs) {
        const std::int64_t first_due = now + State::kReportIntervalNs;
        if (current.next_report_ns.compare_exchange_strong(
                next, first_due, std::memory_order_acq_rel, std::memory_order_relaxed)) {
            return false;
        }
    }
    if (now < next) return false;
    const std::int64_t updated = now + State::kReportIntervalNs;
    return current.next_report_ns.compare_exchange_strong(
        next, updated, std::memory_order_acq_rel, std::memory_order_relaxed);
}

inline void count_checkpoint(std::atomic<std::uint64_t>& counter) {
    const std::uint64_t n = counter.fetch_add(1, std::memory_order_relaxed) + 1u;
    State& current = state();
    if (!current.enabled) return;
    const bool count_due =
        (n == 1u || (n >= State::kReportMinCheckpoint && (n & (n - 1u)) == 0u));
    const bool time_due = periodic_report_due(current);
    if (count_due || time_due) {
        State::report();
    }
}

inline void count_fallback() {
    state().fallbacks.fetch_add(1, std::memory_order_relaxed);
}

inline std::uint32_t bswap32(std::uint32_t v) {
    return (v >> 24) | ((v >> 8) & 0x0000FF00u)
         | ((v << 8) & 0x00FF0000u) | (v << 24);
}

inline void cpu_pause() {
#ifdef _WIN32
    YieldProcessor();
#elif defined(__x86_64__) || defined(__i386__)
    __builtin_ia32_pause();
#elif defined(__aarch64__)
    __asm__ __volatile__("yield" ::: "memory");
#else
    ((void)0);
#endif
}

inline void thread_yield() {
#ifdef _WIN32
    SwitchToThread();
#else
    sched_yield();
#endif
}

inline void park_if_zero(volatile std::uint32_t* ptr) {
#ifdef _WIN32
    std::uint32_t zero = 0u;
    WaitOnAddress(const_cast<void*>(static_cast<const volatile void*>(ptr)),
                  &zero, sizeof(std::uint32_t), 1u);
#elif defined(__linux__)
    struct timespec ts;
    ts.tv_sec = 0;
    ts.tv_nsec = 1000000L;
    syscall(SYS_futex, const_cast<void*>(static_cast<const volatile void*>(ptr)),
            FUTEX_WAIT_PRIVATE, 0u, &ts, nullptr, 0);
#else
    (void)ptr;
    std::this_thread::sleep_for(std::chrono::milliseconds(1));
#endif
}

inline void wake_one(volatile std::uint32_t* ptr) {
#ifdef _WIN32
    WakeByAddressSingle(const_cast<void*>(static_cast<const volatile void*>(ptr)));
#elif defined(__linux__)
    syscall(SYS_futex, const_cast<void*>(static_cast<const volatile void*>(ptr)),
            FUTEX_WAKE_PRIVATE, 1, nullptr, nullptr, 0);
#else
    (void)ptr;
#endif
}

inline void wake_all(volatile std::uint32_t* ptr) {
#ifdef _WIN32
    WakeByAddressAll(const_cast<void*>(static_cast<const volatile void*>(ptr)));
#elif defined(__linux__)
    syscall(SYS_futex, const_cast<void*>(static_cast<const volatile void*>(ptr)),
            FUTEX_WAKE_PRIVATE, INT_MAX, nullptr, nullptr, 0);
#else
    (void)ptr;
#endif
}

inline std::uint32_t atomic_load_acquire(const volatile std::uint32_t* ptr) {
#if defined(_MSC_VER) && !defined(__clang__)
    const std::uint32_t value = *ptr;
    _ReadWriteBarrier();
    return value;
#else
    return __atomic_load_n(ptr, __ATOMIC_ACQUIRE);
#endif
}

inline std::uint32_t atomic_load_relaxed(const volatile std::uint32_t* ptr) {
#if defined(_MSC_VER) && !defined(__clang__)
    return *ptr;
#else
    return __atomic_load_n(ptr, __ATOMIC_RELAXED);
#endif
}

inline bool atomic_cas_seqcst(volatile std::uint32_t* ptr,
                              std::uint32_t* expected,
                              std::uint32_t desired) {
#if defined(_MSC_VER) && !defined(__clang__)
    const long exp = static_cast<long>(*expected);
    const long prev = _InterlockedCompareExchange(
        reinterpret_cast<volatile long*>(ptr), static_cast<long>(desired), exp);
    if (prev == exp) return true;
    *expected = static_cast<std::uint32_t>(prev);
    return false;
#else
    return __atomic_compare_exchange_n(
        ptr, expected, desired, false, __ATOMIC_SEQ_CST, __ATOMIC_SEQ_CST);
#endif
}

// Atomic word update under the SPU lock-line lock with coherency notification.
inline bool locked_cas_be32(std::uint32_t ea,
                            std::uint32_t* expected_raw,
                            std::uint32_t desired_raw) {
    volatile std::uint32_t* ptr = reinterpret_cast<volatile std::uint32_t*>(vm_base + ea);
    spu_lockline_lock();
    const bool ok = atomic_cas_seqcst(ptr, expected_raw, desired_raw);
    if (ok && spu_coh_is_reserved(ea)) spu_coh_notify_write(ea);
    spu_lockline_unlock();
    return ok;
}

inline bool valid_guest_ea(std::uint32_t ea) {
    if (!vm_base) return false;
    if (ea == 0u || (ea & 3u) != 0u) return false;
    if (ea >= kMmioStart) return false;
    if (ea >= kAliasStart && ea < kAliasEnd) return false;
    if (ppu_vm_size && static_cast<std::uint64_t>(ea) + 4u > ppu_vm_size) return false;
    return true;
}

inline std::uint32_t read_ls_be32(const std::uint8_t* ls, std::uint32_t lsa) {
    const std::uint8_t* p = ls + (lsa & SPU_LS_MASK);
    return (static_cast<std::uint32_t>(p[0]) << 24)
         | (static_cast<std::uint32_t>(p[1]) << 16)
         | (static_cast<std::uint32_t>(p[2]) << 8)
         | static_cast<std::uint32_t>(p[3]);
}

inline void spu_set_r3(spu_context* ctx, std::uint32_t value) {
    ctx->gpr[3]._u32[0] = value;
    ctx->gpr[3]._u32[1] = value;
    ctx->gpr[3]._u32[2] = value;
    ctx->gpr[3]._u32[3] = value;
}

bool sem_try_acquire(std::uint32_t ea) {
    volatile std::uint32_t* ptr = reinterpret_cast<volatile std::uint32_t*>(vm_base + ea);
    for (;;) {
        std::uint32_t raw = atomic_load_acquire(ptr);
        const std::uint32_t cur = bswap32(raw);
        if (cur == 0u) return false;
        const std::uint32_t next_raw = bswap32(cur - 1u);
        if (locked_cas_be32(ea, &raw, next_raw)) return true;
    }
}

void sem_acquire(std::uint32_t ea,
                 std::atomic<std::uint64_t>& park_counter,
                 const spu_context* spu_ctx) {
    volatile std::uint32_t* ptr = reinterpret_cast<volatile std::uint32_t*>(vm_base + ea);
    for (;;) {
        if (sem_try_acquire(ea)) return;
        for (unsigned i = 0; i < kSemSpinIters; ++i) {
            if (atomic_load_relaxed(ptr) != 0u) break;
            cpu_pause();
        }
        if (atomic_load_relaxed(ptr) != 0u) continue;
        if (spu_ctx && (spu_ctx->status & (SPU_STATUS_STOPPED_BY_STOP | SPU_STATUS_STOPPED_BY_HALT))) {
            return;
        }
        park_counter.fetch_add(1, std::memory_order_relaxed);
        park_if_zero(ptr);
    }
}

void sem_release(std::uint32_t ea, std::int32_t count) {
    if (count <= 0) return;
    volatile std::uint32_t* ptr = reinterpret_cast<volatile std::uint32_t*>(vm_base + ea);
    const std::uint32_t add = static_cast<std::uint32_t>(count);
    for (;;) {
        std::uint32_t raw = atomic_load_acquire(ptr);
        const std::uint32_t cur = bswap32(raw);
        const std::uint32_t next_raw = bswap32(cur + add);
        if (locked_cas_be32(ea, &raw, next_raw)) break;
    }
    if (count == 1) wake_one(ptr);
    else wake_all(ptr);
}

}  // namespace

// PPU hkSemaphoreBusyWait::acquire (func_00B15968).
void motorstorm_havok_sem_ppu_acquire(ppu_context* ctx) {
    State& current = state();
    if (!current.enabled || !ctx) {
        count_fallback();
        game_original_havok_sem_ppu_acquire(ctx);
        return;
    }
    const std::uint32_t self = static_cast<std::uint32_t>(ctx->gpr[3]);
    if (self > 0xFFFFFFF8u || !valid_guest_ea(self + 4u)) {
        count_fallback();
        game_original_havok_sem_ppu_acquire(ctx);
        return;
    }
    const std::uint32_t ea = vm_read32(self + 4u);
    if (!valid_guest_ea(ea)) {
        count_fallback();
        game_original_havok_sem_ppu_acquire(ctx);
        return;
    }
    sem_acquire(ea, current.ppu_park, nullptr);
    ctx->reserve_addr = 0;
    count_checkpoint(current.ppu_acq);
}

// PPU hkSemaphoreBusyWait::release (func_00B159D4).
void motorstorm_havok_sem_ppu_release(ppu_context* ctx) {
    State& current = state();
    if (!current.enabled || !ctx) {
        count_fallback();
        game_original_havok_sem_ppu_release(ctx);
        return;
    }
    const std::int32_t count = static_cast<std::int32_t>(static_cast<std::uint32_t>(ctx->gpr[4]));
    if (count <= 0) {
        current.ppu_rel.fetch_add(1, std::memory_order_relaxed);
        return;
    }
    const std::uint32_t self = static_cast<std::uint32_t>(ctx->gpr[3]);
    if (self > 0xFFFFFFF8u || !valid_guest_ea(self + 4u)) {
        count_fallback();
        game_original_havok_sem_ppu_release(ctx);
        return;
    }
    const std::uint32_t ea = vm_read32(self + 4u);
    if (!valid_guest_ea(ea)) {
        count_fallback();
        game_original_havok_sem_ppu_release(ctx);
        return;
    }
    sem_release(ea, count);
    ctx->reserve_addr = 0;
    current.ppu_rel.fetch_add(1, std::memory_order_relaxed);
}

// SPU image 2 hkSemaphoreBusyWait::acquire (0x0AA90).
extern "C" void motorstorm_havok_sem_spu_acquire(spu_context* ctx) {
    State& current = state();
    if (!current.enabled || !ctx || !ctx->ls || !game_havok_sem_spu_acquire_code_matches(ctx)) {
        count_fallback();
        game_original_havok_sem_spu_acquire(ctx);
        return;
    }
    const std::uint32_t this_ls = ctx->gpr[3]._u32[0];
    if (((this_ls + 128u) & 127u) != 0u) {
        count_fallback();
        game_original_havok_sem_spu_acquire(ctx);
        return;
    }
    const std::uint32_t ea = read_ls_be32(ctx->ls, (this_ls + 4u) & SPU_LS_MASK);
    if (!valid_guest_ea(ea)) {
        count_fallback();
        game_original_havok_sem_spu_acquire(ctx);
        return;
    }
    sem_acquire(ea, current.spu_park, ctx);
    count_checkpoint(current.spu_acq);
    SPU_RET(ctx);
}

// SPU image 2 hkSemaphoreBusyWait::release (0x0AB50).
extern "C" void motorstorm_havok_sem_spu_release(spu_context* ctx) {
    State& current = state();
    if (!current.enabled || !ctx || !ctx->ls || !game_havok_sem_spu_release_code_matches(ctx)) {
        count_fallback();
        game_original_havok_sem_spu_release(ctx);
        return;
    }
    const std::int32_t count = static_cast<std::int32_t>(ctx->gpr[4]._u32[0]);
    if (count <= 0) {
        current.spu_rel.fetch_add(1, std::memory_order_relaxed);
        SPU_RET(ctx);
    }
    const std::uint32_t this_ls = ctx->gpr[3]._u32[0];
    if (((this_ls + 128u) & 127u) != 0u) {
        count_fallback();
        game_original_havok_sem_spu_release(ctx);
        return;
    }
    const std::uint32_t ea = read_ls_be32(ctx->ls, (this_ls + 4u) & SPU_LS_MASK);
    if (!valid_guest_ea(ea)) {
        count_fallback();
        game_original_havok_sem_spu_release(ctx);
        return;
    }
    sem_release(ea, count);
    current.spu_rel.fetch_add(1, std::memory_order_relaxed);
    SPU_RET(ctx);
}

// SPU image 2 cellSyncMutexLock (0x0AE98).
extern "C" void motorstorm_havok_mutex_spu_lock(spu_context* ctx) {
    State& current = state();
    if (!current.enabled || !ctx || !ctx->ls || !game_havok_mutex_spu_lock_code_matches(ctx)) {
        count_fallback();
        game_original_havok_mutex_spu_lock(ctx);
        return;
    }
    const std::uint32_t eah = ctx->gpr[3]._u32[0];
    const std::uint32_t eal = ctx->gpr[3]._u32[1];
    if (eah == 0u && eal == 0u) {
        spu_set_r3(ctx, kCellSyncErrorNullPointer);
        count_checkpoint(current.spu_lock);
        SPU_RET(ctx);
    }
    if ((eal & 3u) != 0u) {
        spu_set_r3(ctx, kCellSyncErrorAlign);
        count_checkpoint(current.spu_lock);
        SPU_RET(ctx);
    }
    if (eah != 0u || !valid_guest_ea(eal)) {
        count_fallback();
        game_original_havok_mutex_spu_lock(ctx);
        return;
    }
    volatile std::uint32_t* ptr = reinterpret_cast<volatile std::uint32_t*>(vm_base + eal);
    std::uint16_t ticket = 0u;
    for (;;) {
        std::uint32_t raw = atomic_load_acquire(ptr);
        const std::uint32_t g = bswap32(raw);
        ticket = static_cast<std::uint16_t>(g & 0xFFFFu);
        const std::uint32_t next_g = (g & 0xFFFF0000u)
            | static_cast<std::uint16_t>(ticket + 1u);
        if (locked_cas_be32(eal, &raw, bswap32(next_g))) break;
    }
    unsigned spins = 0u;
    for (;;) {
        const std::uint32_t g = bswap32(atomic_load_acquire(ptr));
        if (static_cast<std::uint16_t>(g >> 16) == ticket) break;
        cpu_pause();
        if (++spins >= kMutexSpinIters) {
            thread_yield();
            spins = 0u;
        }
    }
    count_checkpoint(current.spu_lock);
    spu_set_r3(ctx, kCellOk);
    SPU_RET(ctx);
}

// SPU image 2 cellSyncMutexUnlock (0x0B050).
extern "C" void motorstorm_havok_mutex_spu_unlock(spu_context* ctx) {
    State& current = state();
    if (!current.enabled || !ctx || !ctx->ls || !game_havok_mutex_spu_unlock_code_matches(ctx)) {
        count_fallback();
        game_original_havok_mutex_spu_unlock(ctx);
        return;
    }
    const std::uint32_t eah = ctx->gpr[3]._u32[0];
    const std::uint32_t eal = ctx->gpr[3]._u32[1];
    if ((eal & 3u) != 0u) {
        spu_set_r3(ctx, kCellSyncErrorAlign);
        current.spu_unlock.fetch_add(1, std::memory_order_relaxed);
        SPU_RET(ctx);
    }
    if (eah == 0u && eal == 0u) {
        spu_set_r3(ctx, kCellSyncErrorNullPointer);
        current.spu_unlock.fetch_add(1, std::memory_order_relaxed);
        SPU_RET(ctx);
    }
    if (eah != 0u || !valid_guest_ea(eal)) {
        count_fallback();
        game_original_havok_mutex_spu_unlock(ctx);
        return;
    }
    volatile std::uint32_t* ptr = reinterpret_cast<volatile std::uint32_t*>(vm_base + eal);
    for (;;) {
        std::uint32_t raw = atomic_load_acquire(ptr);
        const std::uint32_t g = bswap32(raw);
        const std::uint16_t next_freed = static_cast<std::uint16_t>((g >> 16) + 1u);
        const std::uint32_t next_g = (static_cast<std::uint32_t>(next_freed) << 16)
            | (g & 0xFFFFu);
        if (locked_cas_be32(eal, &raw, bswap32(next_g))) break;
    }
    current.spu_unlock.fetch_add(1, std::memory_order_relaxed);
    spu_set_r3(ctx, kCellOk);
    SPU_RET(ctx);
}

extern "C" void motorstorm_havok_sync_counts(MotorstormHavokSyncCounts* out) {
    if (!out) return;
    const State& s = state();
    out->ppu_acq = s.ppu_acq.load(std::memory_order_relaxed);
    out->ppu_park = s.ppu_park.load(std::memory_order_relaxed);
    out->ppu_rel = s.ppu_rel.load(std::memory_order_relaxed);
    out->spu_acq = s.spu_acq.load(std::memory_order_relaxed);
    out->spu_park = s.spu_park.load(std::memory_order_relaxed);
    out->spu_rel = s.spu_rel.load(std::memory_order_relaxed);
    out->spu_lock = s.spu_lock.load(std::memory_order_relaxed);
    out->spu_unlock = s.spu_unlock.load(std::memory_order_relaxed);
    out->fallbacks = s.fallbacks.load(std::memory_order_relaxed);
}
