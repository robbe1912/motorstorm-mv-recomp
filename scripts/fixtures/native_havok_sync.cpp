#include "havok_sync.h"
#include "native_havok_sync_api.h"

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <mutex>
#include <thread>
#include <vector>

#ifdef _WIN32
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <windows.h>
#else
#include <sched.h>
#endif

// Forward declarations of the six native entry points in havok_sync.cpp.
void motorstorm_havok_sem_ppu_acquire(ppu_context* ctx);
void motorstorm_havok_sem_ppu_release(ppu_context* ctx);

extern "C" {
void motorstorm_havok_sem_spu_acquire(spu_context* ctx);
void motorstorm_havok_sem_spu_release(spu_context* ctx);
void motorstorm_havok_mutex_spu_lock(spu_context* ctx);
void motorstorm_havok_mutex_spu_unlock(spu_context* ctx);
}

namespace {

#ifndef MS_HAVOK_SYNC_REPORT_INTERVAL_NS
#define MS_HAVOK_SYNC_REPORT_INTERVAL_NS 10000000000LL
#endif

constexpr std::uint32_t kGuestMemSize = 0x00400000u;  // 4 MiB guest RAM fixture.
constexpr std::uint32_t kCellOk = 0u;
constexpr std::uint32_t kCellSyncErrorAlign = 0x80410110u;
constexpr std::uint32_t kCellSyncErrorNullPointer = 0x80410111u;

alignas(128) std::uint8_t g_guest_mem[kGuestMemSize];

std::mutex g_lockline_mutex;
thread_local int tl_lockline_depth = 0;

std::atomic<std::uint64_t> g_lockline_locks{0};
std::atomic<std::uint64_t> g_lockline_unlocks{0};
std::atomic<std::uint64_t> g_reserved_checks{0};
std::atomic<std::uint64_t> g_reserved_checks_unlocked{0};
std::atomic<std::uint64_t> g_notify_writes{0};
std::atomic<std::uint64_t> g_notify_writes_unlocked{0};
std::atomic<std::uint32_t> g_reserved_ea{0};

std::atomic<int> g_match_sem_acq{1};
std::atomic<int> g_match_sem_rel{1};
std::atomic<int> g_match_mutex_lock{1};
std::atomic<int> g_match_mutex_unlock{1};

std::atomic<std::uint64_t> g_orig_ppu_acq{0};
std::atomic<std::uint64_t> g_orig_ppu_rel{0};
std::atomic<std::uint64_t> g_orig_spu_acq{0};
std::atomic<std::uint64_t> g_orig_spu_rel{0};
std::atomic<std::uint64_t> g_orig_mutex_lock{0};
std::atomic<std::uint64_t> g_orig_mutex_unlock{0};

int g_failures = 0;

void fail(const char* what) {
    std::fprintf(stdout, "FAIL %s\n", what);
    std::fflush(stdout);
    ++g_failures;
}

void check(bool cond, const char* what) {
    if (!cond) fail(what);
}

inline std::uint32_t bswap32(std::uint32_t v) {
    return (v >> 24) | ((v >> 8) & 0x0000FF00u)
         | ((v << 8) & 0x00FF0000u) | (v << 24);
}

inline void guest_write_be32(std::uint32_t ea, std::uint32_t value) {
    const std::uint32_t raw = bswap32(value);
    std::memcpy(vm_base + ea, &raw, sizeof(raw));
}

inline std::uint32_t guest_read_be32(std::uint32_t ea) {
    std::uint32_t raw = 0u;
    std::memcpy(&raw, vm_base + ea, sizeof(raw));
    return bswap32(raw);
}

inline void ls_write_be32(std::uint8_t* ls, std::uint32_t lsa, std::uint32_t value) {
    const std::uint32_t raw = bswap32(value);
    std::memcpy(ls + (lsa & SPU_LS_MASK), &raw, sizeof(raw));
}

inline void reset_guest() {
    std::memset(g_guest_mem, 0, sizeof(g_guest_mem));
    vm_base = g_guest_mem;
    ppu_vm_size = kGuestMemSize;
    g_reserved_ea.store(0u, std::memory_order_relaxed);
    g_match_sem_acq.store(1, std::memory_order_relaxed);
    g_match_sem_rel.store(1, std::memory_order_relaxed);
    g_match_mutex_lock.store(1, std::memory_order_relaxed);
    g_match_mutex_unlock.store(1, std::memory_order_relaxed);
}

inline void reset_coherency_counters() {
    g_lockline_locks.store(0, std::memory_order_relaxed);
    g_lockline_unlocks.store(0, std::memory_order_relaxed);
    g_reserved_checks.store(0, std::memory_order_relaxed);
    g_reserved_checks_unlocked.store(0, std::memory_order_relaxed);
    g_notify_writes.store(0, std::memory_order_relaxed);
    g_notify_writes_unlocked.store(0, std::memory_order_relaxed);
}

inline void reset_original_counters() {
    g_orig_ppu_acq.store(0, std::memory_order_relaxed);
    g_orig_ppu_rel.store(0, std::memory_order_relaxed);
    g_orig_spu_acq.store(0, std::memory_order_relaxed);
    g_orig_spu_rel.store(0, std::memory_order_relaxed);
    g_orig_mutex_lock.store(0, std::memory_order_relaxed);
    g_orig_mutex_unlock.store(0, std::memory_order_relaxed);
}

ppu_context make_ppu_ctx(std::uint32_t this_ea, std::int32_t count = 0) {
    ppu_context ctx{};
    for (int i = 0; i < 32; ++i) {
        ctx.gpr[i] = 0xA500000000000000ull | static_cast<std::uint64_t>(i);
    }
    ctx.gpr[3] = this_ea;
    ctx.gpr[4] = static_cast<std::uint64_t>(static_cast<std::uint32_t>(count));
    ctx.lr = 0x00123456ull;
    ctx.reserve_addr = 0x00001000u;
    ctx.reserve_value = 0x11223344ull;
    return ctx;
}

void check_ppu_preserved(const ppu_context& before, const ppu_context& after, const char* label) {
    check(after.gpr[1] == before.gpr[1], label);
    check(after.gpr[2] == before.gpr[2], label);
    check(after.lr == before.lr, label);
    for (int i = 14; i < 32; ++i) {
        if (after.gpr[i] != before.gpr[i]) {
            fail(label);
            break;
        }
    }
}

struct SpuHarness {
    alignas(128) std::uint8_t ls[SPU_LS_SIZE];
    spu_context ctx;

    void init(std::uint32_t ret_pc = 0x00012340u) {
        std::memset(ls, 0, sizeof(ls));
        std::memset(&ctx, 0, sizeof(ctx));
        ctx.ls = ls;
        ctx.pc = 0x0000DEADu;
        ctx.gpr[0]._u32[0] = ret_pc;
        ctx.gpr[1]._u32[0] = 0x0003F000u;
        for (int r = 80; r < 128; ++r) {
            for (int w = 0; w < 4; ++w) {
                ctx.gpr[r]._u32[w] = 0x5A000000u | (static_cast<std::uint32_t>(r) << 4)
                    | static_cast<std::uint32_t>(w);
            }
        }
    }

    void check_preserved(std::uint32_t ret_pc, const char* label) const {
        check(ctx.pc == ret_pc, label);
        check(ctx.gpr[1]._u32[0] == 0x0003F000u, label);
        for (int r = 80; r < 128; ++r) {
            for (int w = 0; w < 4; ++w) {
                const std::uint32_t want = 0x5A000000u
                    | (static_cast<std::uint32_t>(r) << 4) | static_cast<std::uint32_t>(w);
                if (ctx.gpr[r]._u32[w] != want) {
                    fail(label);
                    return;
                }
            }
        }
    }
};

void check_spu_r3_broadcast(const spu_context& ctx, std::uint32_t expected, const char* label) {
    check(ctx.gpr[3]._u32[0] == expected && ctx.gpr[3]._u32[1] == expected &&
          ctx.gpr[3]._u32[2] == expected && ctx.gpr[3]._u32[3] == expected, label);
}

// Host-side PPU cellSyncMutex protocol matching vendor/ps3recomp/libs/sync/cellSync.c.
void host_cell_sync_mutex_lock(std::uint32_t ea) {
    volatile std::uint32_t* ptr = reinterpret_cast<volatile std::uint32_t*>(vm_base + ea);
    std::uint16_t ticket = 0u;
    for (;;) {
        std::uint32_t raw = __atomic_load_n(ptr, __ATOMIC_ACQUIRE);
        const std::uint32_t g = bswap32(raw);
        ticket = static_cast<std::uint16_t>(g & 0xFFFFu);
        const std::uint32_t next_g = (g & 0xFFFF0000u)
            | static_cast<std::uint16_t>(ticket + 1u);
        const std::uint32_t desired = bswap32(next_g);
        spu_lockline_lock();
        const bool ok = __atomic_compare_exchange_n(
            ptr, &raw, desired, false, __ATOMIC_SEQ_CST, __ATOMIC_SEQ_CST);
        if (ok && spu_coh_is_reserved(ea)) spu_coh_notify_write(ea);
        spu_lockline_unlock();
        if (ok) break;
    }
    unsigned spins = 0u;
    for (;;) {
        const std::uint32_t g = bswap32(__atomic_load_n(ptr, __ATOMIC_ACQUIRE));
        if (static_cast<std::uint16_t>(g >> 16) == ticket) break;
        if (++spins >= 128u) {
#ifdef _WIN32
            SwitchToThread();
#else
            sched_yield();
#endif
            spins = 0u;
        }
    }
}

void host_cell_sync_mutex_unlock(std::uint32_t ea) {
    volatile std::uint32_t* ptr = reinterpret_cast<volatile std::uint32_t*>(vm_base + ea);
    for (;;) {
        std::uint32_t raw = __atomic_load_n(ptr, __ATOMIC_ACQUIRE);
        const std::uint32_t g = bswap32(raw);
        const std::uint16_t next_freed = static_cast<std::uint16_t>((g >> 16) + 1u);
        const std::uint32_t next_g = (static_cast<std::uint32_t>(next_freed) << 16)
            | (g & 0xFFFFu);
        const std::uint32_t desired = bswap32(next_g);
        spu_lockline_lock();
        const bool ok = __atomic_compare_exchange_n(
            ptr, &raw, desired, false, __ATOMIC_SEQ_CST, __ATOMIC_SEQ_CST);
        if (ok && spu_coh_is_reserved(ea)) spu_coh_notify_write(ea);
        spu_lockline_unlock();
        if (ok) break;
    }
}

void spin_us(int micros) {
    const auto end = std::chrono::steady_clock::now() + std::chrono::microseconds(micros);
    while (std::chrono::steady_clock::now() < end) {
        std::this_thread::yield();
    }
}

// -------------------------------------------------------------------------
// 1. Single-thread semaphore, mutex, error codes, and fallback tests
// -------------------------------------------------------------------------
void test_single_thread_and_fallbacks() {
    reset_guest();
    reset_original_counters();

    const std::uint32_t sem_obj = 0x00010000u;
    const std::uint32_t sem_ea = 0x00010080u;
    guest_write_be32(sem_obj + 4u, sem_ea);
    guest_write_be32(sem_ea, 2u);

    // PPU acquire: 2 -> 1
    {
        ppu_context before = make_ppu_ctx(sem_obj);
        ppu_context ctx = before;
        motorstorm_havok_sem_ppu_acquire(&ctx);
        check(guest_read_be32(sem_ea) == 1u, "ppu sem acquire decrements BE32 2->1");
        check(ctx.reserve_addr == 0u, "ppu sem acquire clears reserve_addr");
        check_ppu_preserved(before, ctx, "ppu sem acquire preserves callee-saved regs");
    }

    // SPU acquire: 1 -> 0
    SpuHarness spu;
    spu.init(0x00012400u);
    const std::uint32_t spu_sem_ls = 0x00002000u;  // 128-byte aligned
    ls_write_be32(spu.ls, spu_sem_ls + 4u, sem_ea);
    spu.ctx.gpr[3]._u32[0] = spu_sem_ls;
    motorstorm_havok_sem_spu_acquire(&spu.ctx);
    check(guest_read_be32(sem_ea) == 0u, "spu sem acquire decrements BE32 1->0");
    spu.check_preserved(0x00012400u, "spu sem acquire preserves callee-saved regs and PC");

    // PPU release(0) and release(-1): no-op
    {
        ppu_context ctx = make_ppu_ctx(sem_obj, 0);
        motorstorm_havok_sem_ppu_release(&ctx);
        check(guest_read_be32(sem_ea) == 0u, "ppu release(0) does not increment");
        ctx = make_ppu_ctx(sem_obj, -1);
        motorstorm_havok_sem_ppu_release(&ctx);
        check(guest_read_be32(sem_ea) == 0u, "ppu release(-1) does not modify count");
    }

    // SPU release(0) and release(-3): no-op + SPU_RET
    {
        spu.init(0x00012440u);
        ls_write_be32(spu.ls, spu_sem_ls + 4u, sem_ea);
        spu.ctx.gpr[3]._u32[0] = spu_sem_ls;
        spu.ctx.gpr[4]._u32[0] = 0u;
        motorstorm_havok_sem_spu_release(&spu.ctx);
        check(guest_read_be32(sem_ea) == 0u, "spu release(0) does not increment");
        spu.check_preserved(0x00012440u, "spu release(0) returns via SPU_RET");

        spu.init(0x00012480u);
        ls_write_be32(spu.ls, spu_sem_ls + 4u, sem_ea);
        spu.ctx.gpr[3]._u32[0] = spu_sem_ls;
        spu.ctx.gpr[4]._u32[0] = static_cast<std::uint32_t>(-3);
        motorstorm_havok_sem_spu_release(&spu.ctx);
        check(guest_read_be32(sem_ea) == 0u, "spu release(-3) does not modify count");
        spu.check_preserved(0x00012480u, "spu release(-3) returns via SPU_RET");
    }

    // PPU release(3) -> 3, SPU release(2) -> 5
    {
        ppu_context before = make_ppu_ctx(sem_obj, 3);
        ppu_context ctx = before;
        motorstorm_havok_sem_ppu_release(&ctx);
        check(guest_read_be32(sem_ea) == 3u, "ppu release(3) sets BE32 to 3");
        check(ctx.reserve_addr == 0u, "ppu release clears reserve_addr");
        check_ppu_preserved(before, ctx, "ppu release preserves callee-saved regs");
    }
    {
        spu.init(0x000124C0u);
        ls_write_be32(spu.ls, spu_sem_ls + 4u, sem_ea);
        spu.ctx.gpr[3]._u32[0] = spu_sem_ls;
        spu.ctx.gpr[4]._u32[0] = 2u;
        motorstorm_havok_sem_spu_release(&spu.ctx);
        check(guest_read_be32(sem_ea) == 5u, "spu release(2) adds 2 -> 5");
        spu.check_preserved(0x000124C0u, "spu release(2) preserves regs and PC");
    }

    // SPU mutex error codes, wire format, and 16-bit wraparound
    const std::uint32_t mutex_ea = 0x00010100u;
    guest_write_be32(mutex_ea, 0u);
    {
        // Null pointer error on lock and unlock
        spu.init(0x00012500u);
        spu.ctx.gpr[3]._u32[0] = 0u;
        spu.ctx.gpr[3]._u32[1] = 0u;
        motorstorm_havok_mutex_spu_lock(&spu.ctx);
        check_spu_r3_broadcast(spu.ctx, kCellSyncErrorNullPointer, "mutex lock null -> 0x80410111");
        spu.check_preserved(0x00012500u, "mutex lock null SPU_RET");

        spu.init(0x00012510u);
        spu.ctx.gpr[3]._u32[0] = 0u;
        spu.ctx.gpr[3]._u32[1] = 0u;
        motorstorm_havok_mutex_spu_unlock(&spu.ctx);
        check_spu_r3_broadcast(spu.ctx, kCellSyncErrorNullPointer, "mutex unlock null -> 0x80410111");
        spu.check_preserved(0x00012510u, "mutex unlock null SPU_RET");

        // Align error on lock and unlock (including with nonzero eah)
        for (std::uint32_t bad_eal : {0x00010101u, 0x00010102u, 0x00010103u}) {
            spu.init(0x00012520u);
            spu.ctx.gpr[3]._u32[0] = 0u;
            spu.ctx.gpr[3]._u32[1] = bad_eal;
            motorstorm_havok_mutex_spu_lock(&spu.ctx);
            check_spu_r3_broadcast(spu.ctx, kCellSyncErrorAlign, "mutex lock bad align -> 0x80410110");
            spu.check_preserved(0x00012520u, "mutex lock bad align SPU_RET");

            spu.init(0x00012530u);
            spu.ctx.gpr[3]._u32[0] = 0u;
            spu.ctx.gpr[3]._u32[1] = bad_eal;
            motorstorm_havok_mutex_spu_unlock(&spu.ctx);
            check_spu_r3_broadcast(spu.ctx, kCellSyncErrorAlign, "mutex unlock bad align -> 0x80410110");
            spu.check_preserved(0x00012530u, "mutex unlock bad align SPU_RET");
        }

        // Valid lock/unlock BE32 ticket layout
        spu.init(0x00012540u);
        spu.ctx.gpr[3]._u32[0] = 0u;
        spu.ctx.gpr[3]._u32[1] = mutex_ea;
        motorstorm_havok_mutex_spu_lock(&spu.ctx);
        check_spu_r3_broadcast(spu.ctx, kCellOk, "mutex lock ok -> 0 across r3");
        check(guest_read_be32(mutex_ea) == 0x00000001u, "mutex lock BE32 word == 0x00000001");
        spu.check_preserved(0x00012540u, "mutex lock ok SPU_RET");

        spu.init(0x00012550u);
        spu.ctx.gpr[3]._u32[0] = 0u;
        spu.ctx.gpr[3]._u32[1] = mutex_ea;
        motorstorm_havok_mutex_spu_unlock(&spu.ctx);
        check_spu_r3_broadcast(spu.ctx, kCellOk, "mutex unlock ok -> 0 across r3");
        check(guest_read_be32(mutex_ea) == 0x00010001u, "mutex unlock BE32 word == 0x00010001");
        spu.check_preserved(0x00012550u, "mutex unlock ok SPU_RET");

        // 16-bit ticket wraparound: 0xFFFFFFFF -> lock -> 0xFFFF0000 -> unlock -> 0x00000000
        guest_write_be32(mutex_ea, 0xFFFFFFFFu);
        spu.init(0x00012560u);
        spu.ctx.gpr[3]._u32[0] = 0u;
        spu.ctx.gpr[3]._u32[1] = mutex_ea;
        motorstorm_havok_mutex_spu_lock(&spu.ctx);
        check(guest_read_be32(mutex_ea) == 0xFFFF0000u, "mutex lock 16-bit wraparound");
        spu.init(0x00012570u);
        spu.ctx.gpr[3]._u32[0] = 0u;
        spu.ctx.gpr[3]._u32[1] = mutex_ea;
        motorstorm_havok_mutex_spu_unlock(&spu.ctx);
        check(guest_read_be32(mutex_ea) == 0x00000000u, "mutex unlock 16-bit wraparound");
    }

    // Fallback paths: bad alignment, out-of-range EA, nonzero eah, failed matchers
    MotorstormHavokSyncCounts before_fb{};
    motorstorm_havok_sync_counts(&before_fb);
    std::uint64_t expected_fb = 0;

    // PPU bad self alignment / out of bounds / bad inner EA
    {
        ppu_context ctx = make_ppu_ctx(0x00010002u);  // unaligned self
        motorstorm_havok_sem_ppu_acquire(&ctx);
        ++expected_fb;

        ctx = make_ppu_ctx(0x00010002u, 1);
        motorstorm_havok_sem_ppu_release(&ctx);
        ++expected_fb;

        const std::uint32_t bad_obj = 0x00010200u;
        guest_write_be32(bad_obj + 4u, 0x45000000u);  // alias window
        ctx = make_ppu_ctx(bad_obj);
        motorstorm_havok_sem_ppu_acquire(&ctx);
        ++expected_fb;

        guest_write_be32(bad_obj + 4u, kGuestMemSize + 0x100u);  // past ppu_vm_size
        ctx = make_ppu_ctx(bad_obj, 1);
        motorstorm_havok_sem_ppu_release(&ctx);
        ++expected_fb;
    }

    // SPU semaphore bad LS 128-byte alignment + bad EA + bad matcher
    {
        spu.init();
        ls_write_be32(spu.ls, 0x00002010u + 4u, sem_ea);
        spu.ctx.gpr[3]._u32[0] = 0x00002010u;  // not 128-byte aligned
        motorstorm_havok_sem_spu_acquire(&spu.ctx);
        ++expected_fb;

        spu.init();
        ls_write_be32(spu.ls, 0x00002010u + 4u, sem_ea);
        spu.ctx.gpr[3]._u32[0] = 0x00002010u;
        spu.ctx.gpr[4]._u32[0] = 1u;
        motorstorm_havok_sem_spu_release(&spu.ctx);
        ++expected_fb;

        // Unaligned inner EA
        spu.init();
        ls_write_be32(spu.ls, spu_sem_ls + 4u, 0x00010082u);
        spu.ctx.gpr[3]._u32[0] = spu_sem_ls;
        motorstorm_havok_sem_spu_acquire(&spu.ctx);
        ++expected_fb;

        // Failed matcher
        g_match_sem_acq.store(0, std::memory_order_relaxed);
        spu.init();
        ls_write_be32(spu.ls, spu_sem_ls + 4u, sem_ea);
        spu.ctx.gpr[3]._u32[0] = spu_sem_ls;
        motorstorm_havok_sem_spu_acquire(&spu.ctx);
        ++expected_fb;
        g_match_sem_acq.store(1, std::memory_order_relaxed);

        g_match_sem_rel.store(0, std::memory_order_relaxed);
        spu.init();
        ls_write_be32(spu.ls, spu_sem_ls + 4u, sem_ea);
        spu.ctx.gpr[3]._u32[0] = spu_sem_ls;
        spu.ctx.gpr[4]._u32[0] = 1u;
        motorstorm_havok_sem_spu_release(&spu.ctx);
        ++expected_fb;
        g_match_sem_rel.store(1, std::memory_order_relaxed);
    }

    // SPU mutex nonzero eah, out-of-range eal, failed matcher
    {
        spu.init();
        spu.ctx.gpr[3]._u32[0] = 1u;
        spu.ctx.gpr[3]._u32[1] = mutex_ea;
        motorstorm_havok_mutex_spu_lock(&spu.ctx);
        ++expected_fb;

        spu.init();
        spu.ctx.gpr[3]._u32[0] = 0u;
        spu.ctx.gpr[3]._u32[1] = kGuestMemSize + 0x100u;
        motorstorm_havok_mutex_spu_unlock(&spu.ctx);
        ++expected_fb;

        g_match_mutex_lock.store(0, std::memory_order_relaxed);
        spu.init();
        spu.ctx.gpr[3]._u32[0] = 0u;
        spu.ctx.gpr[3]._u32[1] = mutex_ea;
        motorstorm_havok_mutex_spu_lock(&spu.ctx);
        ++expected_fb;
        g_match_mutex_lock.store(1, std::memory_order_relaxed);

        g_match_mutex_unlock.store(0, std::memory_order_relaxed);
        spu.init();
        spu.ctx.gpr[3]._u32[0] = 0u;
        spu.ctx.gpr[3]._u32[1] = mutex_ea;
        motorstorm_havok_mutex_spu_unlock(&spu.ctx);
        ++expected_fb;
        g_match_mutex_unlock.store(1, std::memory_order_relaxed);
    }

    MotorstormHavokSyncCounts after_fb{};
    motorstorm_havok_sync_counts(&after_fb);
    check(after_fb.fallbacks - before_fb.fallbacks == expected_fb, "fallback counter matches fallback cases");
    check(g_orig_ppu_acq.load() == 2u, "ppu acquire fallback invoked original");
    check(g_orig_ppu_rel.load() == 2u, "ppu release fallback invoked original");
    check(g_orig_spu_acq.load() == 3u, "spu acquire fallback invoked original");
    check(g_orig_spu_rel.load() == 2u, "spu release fallback invoked original");
    check(g_orig_mutex_lock.load() == 2u, "spu mutex lock fallback invoked original");
    check(g_orig_mutex_unlock.load() == 2u, "spu mutex unlock fallback invoked original");
}

// -------------------------------------------------------------------------
// 2. Coherency test: spu_lockline_lock + spu_coh_notify_write under reservation
// -------------------------------------------------------------------------
void test_coherency() {
    reset_guest();
    reset_coherency_counters();

    const std::uint32_t sem_obj = 0x00020000u;
    const std::uint32_t sem_ea = 0x00020080u;
    const std::uint32_t mutex_ea = 0x00020100u;
    const std::uint32_t spu_sem_ls = 0x00003000u;

    guest_write_be32(sem_obj + 4u, sem_ea);
    guest_write_be32(sem_ea, 0u);
    guest_write_be32(mutex_ea, 0u);

    SpuHarness spu;
    spu.init();
    ls_write_be32(spu.ls, spu_sem_ls + 4u, sem_ea);

    // Arm reservation on sem_ea: 4 writes (ppu rel, ppu acq, spu rel, spu acq)
    g_reserved_ea.store(sem_ea, std::memory_order_relaxed);

    ppu_context ctx = make_ppu_ctx(sem_obj, 1);
    motorstorm_havok_sem_ppu_release(&ctx);
    ctx = make_ppu_ctx(sem_obj);
    motorstorm_havok_sem_ppu_acquire(&ctx);

    spu.ctx.gpr[3]._u32[0] = spu_sem_ls;
    spu.ctx.gpr[4]._u32[0] = 1u;
    motorstorm_havok_sem_spu_release(&spu.ctx);
    spu.ctx.gpr[3]._u32[0] = spu_sem_ls;
    motorstorm_havok_sem_spu_acquire(&spu.ctx);

    // Arm reservation on mutex_ea: 2 writes (lock, unlock)
    g_reserved_ea.store(mutex_ea, std::memory_order_relaxed);
    spu.ctx.gpr[3]._u32[0] = 0u;
    spu.ctx.gpr[3]._u32[1] = mutex_ea;
    motorstorm_havok_mutex_spu_lock(&spu.ctx);
    spu.ctx.gpr[3]._u32[0] = 0u;
    spu.ctx.gpr[3]._u32[1] = mutex_ea;
    motorstorm_havok_mutex_spu_unlock(&spu.ctx);

    check(g_lockline_locks.load() == 6u, "coherency: lockline_lock invoked on all 6 atomic writes");
    check(g_lockline_unlocks.load() == 6u, "coherency: lockline_unlock balanced with lock");
    check(g_reserved_checks.load() == 6u, "coherency: spu_coh_is_reserved checked on all 6 writes");
    check(g_reserved_checks_unlocked.load() == 0u, "coherency: spu_coh_is_reserved called inside lockline lock");
    check(g_notify_writes.load() == 6u, "coherency: spu_coh_notify_write called on all 6 reserved writes");
    check(g_notify_writes_unlocked.load() == 0u, "coherency: spu_coh_notify_write called inside lockline lock");

    // Unreserved EA must NOT trigger spu_coh_notify_write
    g_reserved_ea.store(0x0002F000u, std::memory_order_relaxed);
    const std::uint64_t notifies_before = g_notify_writes.load();
    ctx = make_ppu_ctx(sem_obj, 1);
    motorstorm_havok_sem_ppu_release(&ctx);
    ctx = make_ppu_ctx(sem_obj);
    motorstorm_havok_sem_ppu_acquire(&ctx);
    check(g_notify_writes.load() == notifies_before, "coherency: no notify when EA is not reserved");
    g_reserved_ea.store(0u, std::memory_order_relaxed);
}

// -------------------------------------------------------------------------
// 3. Deterministic wake latency check (rejects dropped wake_one / wake_all)
// -------------------------------------------------------------------------
void test_wake_delivery() {
    reset_guest();

    const std::uint32_t sem_obj = 0x00030000u;
    const std::uint32_t sem_ea = 0x00030080u;
    const std::uint32_t spu_sem_ls = 0x00004000u;
    guest_write_be32(sem_obj + 4u, sem_ea);
    guest_write_be32(sem_ea, 0u);

    // 3a. wake_one (release(1) wakes a parked SPU consumer)
    {
        constexpr int kIters = 30;
        std::vector<double> wake_us;
        wake_us.reserve(kIters);

        std::atomic<int> iter_ready{0};
        std::atomic<std::int64_t> wake_ns{0};

        std::thread consumer([&]() {
            SpuHarness spu;
            spu.init();
            ls_write_be32(spu.ls, spu_sem_ls + 4u, sem_ea);
            for (int i = 1; i <= kIters; ++i) {
                while (iter_ready.load(std::memory_order_acquire) < i) {
                    std::this_thread::yield();
                }
                spu.ctx.gpr[3]._u32[0] = spu_sem_ls;
                motorstorm_havok_sem_spu_acquire(&spu.ctx);
                const auto now = std::chrono::steady_clock::now().time_since_epoch().count();
                wake_ns.store(now, std::memory_order_release);
            }
        });

        for (int i = 1; i <= kIters; ++i) {
            MotorstormHavokSyncCounts before{};
            motorstorm_havok_sync_counts(&before);
            wake_ns.store(0, std::memory_order_relaxed);
            iter_ready.store(i, std::memory_order_release);

            // Wait until consumer enters park_if_zero.
            for (;;) {
                MotorstormHavokSyncCounts cur{};
                motorstorm_havok_sync_counts(&cur);
                if (cur.spu_park > before.spu_park) break;
                std::this_thread::yield();
            }
            spin_us(100);  // Ensure consumer is inside kernel wait.

            const auto t0 = std::chrono::steady_clock::now().time_since_epoch().count();
            ppu_context ctx = make_ppu_ctx(sem_obj, 1);
            motorstorm_havok_sem_ppu_release(&ctx);

            std::int64_t t1 = 0;
            while ((t1 = wake_ns.load(std::memory_order_acquire)) == 0) {
                std::this_thread::yield();
            }
            const double us = static_cast<double>(t1 - t0) / 1000.0;
            wake_us.push_back(us > 0.0 ? us : 0.0);
        }
        consumer.join();
        std::sort(wake_us.begin(), wake_us.end());
        const double median = wake_us[wake_us.size() / 2];
        check(median < 500.0, "wake_one median wake latency < 500 us (dropped wake detector)");
    }

    // 3b. wake_all (release(2) wakes BOTH a parked PPU consumer and a parked SPU consumer)
    {
        constexpr int kIters = 25;
        std::vector<double> wake_us;
        wake_us.reserve(kIters);

        std::atomic<int> iter_ready{0};
        std::atomic<std::int64_t> wake_ppu_ns{0};
        std::atomic<std::int64_t> wake_spu_ns{0};

        std::thread ppu_consumer([&]() {
            for (int i = 1; i <= kIters; ++i) {
                while (iter_ready.load(std::memory_order_acquire) < i) {
                    std::this_thread::yield();
                }
                ppu_context ctx = make_ppu_ctx(sem_obj);
                motorstorm_havok_sem_ppu_acquire(&ctx);
                wake_ppu_ns.store(
                    std::chrono::steady_clock::now().time_since_epoch().count(),
                    std::memory_order_release);
            }
        });

        std::thread spu_consumer([&]() {
            SpuHarness spu;
            spu.init();
            ls_write_be32(spu.ls, spu_sem_ls + 4u, sem_ea);
            for (int i = 1; i <= kIters; ++i) {
                while (iter_ready.load(std::memory_order_acquire) < i) {
                    std::this_thread::yield();
                }
                spu.ctx.gpr[3]._u32[0] = spu_sem_ls;
                motorstorm_havok_sem_spu_acquire(&spu.ctx);
                wake_spu_ns.store(
                    std::chrono::steady_clock::now().time_since_epoch().count(),
                    std::memory_order_release);
            }
        });

        SpuHarness rel_spu;
        rel_spu.init();
        ls_write_be32(rel_spu.ls, spu_sem_ls + 4u, sem_ea);

        for (int i = 1; i <= kIters; ++i) {
            MotorstormHavokSyncCounts before{};
            motorstorm_havok_sync_counts(&before);
            wake_ppu_ns.store(0, std::memory_order_relaxed);
            wake_spu_ns.store(0, std::memory_order_relaxed);
            iter_ready.store(i, std::memory_order_release);

            for (;;) {
                MotorstormHavokSyncCounts cur{};
                motorstorm_havok_sync_counts(&cur);
                if (cur.ppu_park > before.ppu_park && cur.spu_park > before.spu_park) break;
                std::this_thread::yield();
            }
            spin_us(100);

            const auto t0 = std::chrono::steady_clock::now().time_since_epoch().count();
            rel_spu.ctx.gpr[3]._u32[0] = spu_sem_ls;
            rel_spu.ctx.gpr[4]._u32[0] = 2u;
            motorstorm_havok_sem_spu_release(&rel_spu.ctx);

            std::int64_t t1a = 0, t1b = 0;
            while ((t1a = wake_ppu_ns.load(std::memory_order_acquire)) == 0 ||
                   (t1b = wake_spu_ns.load(std::memory_order_acquire)) == 0) {
                std::this_thread::yield();
            }
            const std::int64_t tmax = t1a > t1b ? t1a : t1b;
            const double us = static_cast<double>(tmax - t0) / 1000.0;
            wake_us.push_back(us > 0.0 ? us : 0.0);
        }
        ppu_consumer.join();
        spu_consumer.join();
        std::sort(wake_us.begin(), wake_us.end());
        const double median = wake_us[wake_us.size() / 2];
        check(median < 500.0, "wake_all median wake latency for 2 waiters < 500 us");
    }
}

// -------------------------------------------------------------------------
// 4. Multi-threaded PPU<->SPU semaphore stress test (2 PPU + 4 SPU threads)
// -------------------------------------------------------------------------
void test_semaphore_stress() {
    reset_guest();

    constexpr int kNumPpu = 2;
    constexpr int kNumSpu = 4;
    constexpr int kTotalWorkers = kNumPpu + kNumSpu;
    constexpr int kPerWorkerTokens = 500;
    constexpr int kTotalTokens = kTotalWorkers * kPerWorkerTokens;

    const std::uint32_t sem_obj = 0x00040000u;
    const std::uint32_t sem_ea = 0x00040080u;
    const std::uint32_t spu_sem_ls = 0x00005000u;
    guest_write_be32(sem_obj + 4u, sem_ea);
    guest_write_be32(sem_ea, 0u);

    MotorstormHavokSyncCounts before{};
    motorstorm_havok_sync_counts(&before);

    std::atomic<int> acquired_total{0};
    std::vector<std::thread> workers;
    workers.reserve(kTotalWorkers);

    for (int t = 0; t < kNumPpu; ++t) {
        workers.emplace_back([&]() {
            for (int i = 0; i < kPerWorkerTokens; ++i) {
                ppu_context ctx = make_ppu_ctx(sem_obj);
                motorstorm_havok_sem_ppu_acquire(&ctx);
                acquired_total.fetch_add(1, std::memory_order_relaxed);
            }
        });
    }
    for (int t = 0; t < kNumSpu; ++t) {
        workers.emplace_back([&]() {
            SpuHarness spu;
            spu.init();
            ls_write_be32(spu.ls, spu_sem_ls + 4u, sem_ea);
            for (int i = 0; i < kPerWorkerTokens; ++i) {
                spu.ctx.gpr[3]._u32[0] = spu_sem_ls;
                motorstorm_havok_sem_spu_acquire(&spu.ctx);
                acquired_total.fetch_add(1, std::memory_order_relaxed);
            }
        });
    }

    // Two producers (1 PPU + 1 SPU) releasing batches of 1..4 totaling kTotalTokens.
    std::atomic<int> released_total{0};
    std::thread ppu_producer([&]() {
        const int target = kTotalTokens / 2;
        int sent = 0;
        int step = 0;
        while (sent < target) {
            int batch = (step % 4) + 1;
            if (sent + batch > target) batch = target - sent;
            ppu_context ctx = make_ppu_ctx(sem_obj, batch);
            motorstorm_havok_sem_ppu_release(&ctx);
            sent += batch;
            released_total.fetch_add(batch, std::memory_order_relaxed);
            if ((++step & 7) == 0) std::this_thread::yield();
        }
    });
    std::thread spu_producer([&]() {
        SpuHarness spu;
        spu.init();
        ls_write_be32(spu.ls, spu_sem_ls + 4u, sem_ea);
        const int target = kTotalTokens - (kTotalTokens / 2);
        int sent = 0;
        int step = 1;
        while (sent < target) {
            int batch = (step % 4) + 1;
            if (sent + batch > target) batch = target - sent;
            spu.ctx.gpr[3]._u32[0] = spu_sem_ls;
            spu.ctx.gpr[4]._u32[0] = static_cast<std::uint32_t>(batch);
            motorstorm_havok_sem_spu_release(&spu.ctx);
            sent += batch;
            released_total.fetch_add(batch, std::memory_order_relaxed);
            if ((++step & 7) == 0) std::this_thread::yield();
        }
    });

    ppu_producer.join();
    spu_producer.join();
    for (auto& w : workers) w.join();

    MotorstormHavokSyncCounts after{};
    motorstorm_havok_sync_counts(&after);

    check(acquired_total.load() == kTotalTokens, "sem stress: exact token conservation (acquired)");
    check(released_total.load() == kTotalTokens, "sem stress: exact token conservation (released)");
    check(guest_read_be32(sem_ea) == 0u, "sem stress: final guest BE32 word is 0");
    check(after.ppu_acq - before.ppu_acq == static_cast<std::uint64_t>(kNumPpu * kPerWorkerTokens),
          "sem stress: ppu_acq count exact");
    check(after.spu_acq - before.spu_acq == static_cast<std::uint64_t>(kNumSpu * kPerWorkerTokens),
          "sem stress: spu_acq count exact");
    check(after.ppu_park > 0u, "sem stress: ppu_park > 0");
    check(after.spu_park > 0u, "sem stress: spu_park > 0");
}

// -------------------------------------------------------------------------
// 5. Multi-threaded PPU<->SPU cellSyncMutex stress test
// -------------------------------------------------------------------------
void test_mutex_stress() {
    reset_guest();

    const std::uint32_t mutex_ea = 0x00050080u;
    guest_write_be32(mutex_ea, 0u);

    constexpr int kNumPpu = 2;
    constexpr int kNumSpu = 4;
    constexpr int kIters = 2500;

    std::uint64_t shared_counter = 0;
    std::vector<std::thread> threads;
    threads.reserve(kNumPpu + kNumSpu);

    for (int t = 0; t < kNumPpu; ++t) {
        threads.emplace_back([&]() {
            for (int i = 0; i < kIters; ++i) {
                host_cell_sync_mutex_lock(mutex_ea);
                const std::uint64_t v = shared_counter;
                if ((i & 31) == 0) std::this_thread::yield();
                shared_counter = v + 1u;
                host_cell_sync_mutex_unlock(mutex_ea);
            }
        });
    }
    for (int t = 0; t < kNumSpu; ++t) {
        threads.emplace_back([&]() {
            SpuHarness spu;
            spu.init(0x00013000u);
            for (int i = 0; i < kIters; ++i) {
                spu.ctx.gpr[3]._u32[0] = 0u;
                spu.ctx.gpr[3]._u32[1] = mutex_ea;
                motorstorm_havok_mutex_spu_lock(&spu.ctx);
                if (spu.ctx.gpr[3]._u32[0] != kCellOk) {
                    fail("mutex stress: spu lock returned nonzero");
                    return;
                }
                const std::uint64_t v = shared_counter;
                if ((i & 31) == 0) std::this_thread::yield();
                shared_counter = v + 1u;
                spu.ctx.gpr[3]._u32[0] = 0u;
                spu.ctx.gpr[3]._u32[1] = mutex_ea;
                motorstorm_havok_mutex_spu_unlock(&spu.ctx);
                if (spu.ctx.gpr[3]._u32[0] != kCellOk) {
                    fail("mutex stress: spu unlock returned nonzero");
                    return;
                }
            }
        });
    }

    for (auto& th : threads) th.join();

    const std::uint64_t expected = static_cast<std::uint64_t>((kNumPpu + kNumSpu) * kIters);
    check(shared_counter == expected, "mutex stress: mutual exclusion preserves shared counter");
    const std::uint32_t final_word = guest_read_be32(mutex_ea);
    const std::uint16_t ticket_expected = static_cast<std::uint16_t>(expected & 0xFFFFu);
    check(static_cast<std::uint16_t>(final_word >> 16) == ticket_expected &&
          static_cast<std::uint16_t>(final_word & 0xFFFFu) == ticket_expected,
          "mutex stress: final BE32 ticket word m_freed == m_order");
}

// -------------------------------------------------------------------------
// Reference mode (MS_NATIVE_HAVOK_SYNC=0 or unset)
// -------------------------------------------------------------------------
void test_reference_mode() {
    reset_guest();
    reset_original_counters();

    const std::uint32_t sem_obj = 0x00060000u;
    const std::uint32_t sem_ea = 0x00060080u;
    const std::uint32_t mutex_ea = 0x00060100u;
    const std::uint32_t spu_sem_ls = 0x00006000u;
    guest_write_be32(sem_obj + 4u, sem_ea);
    guest_write_be32(sem_ea, 1u);
    guest_write_be32(mutex_ea, 0u);

    ppu_context pctx = make_ppu_ctx(sem_obj, 1);
    motorstorm_havok_sem_ppu_acquire(&pctx);
    motorstorm_havok_sem_ppu_release(&pctx);

    SpuHarness spu;
    spu.init();
    ls_write_be32(spu.ls, spu_sem_ls + 4u, sem_ea);
    spu.ctx.gpr[3]._u32[0] = spu_sem_ls;
    spu.ctx.gpr[4]._u32[0] = 1u;
    motorstorm_havok_sem_spu_acquire(&spu.ctx);
    spu.ctx.gpr[3]._u32[0] = spu_sem_ls;
    spu.ctx.gpr[4]._u32[0] = 1u;
    motorstorm_havok_sem_spu_release(&spu.ctx);

    spu.ctx.gpr[3]._u32[0] = 0u;
    spu.ctx.gpr[3]._u32[1] = mutex_ea;
    motorstorm_havok_mutex_spu_lock(&spu.ctx);
    spu.ctx.gpr[3]._u32[0] = 0u;
    spu.ctx.gpr[3]._u32[1] = mutex_ea;
    motorstorm_havok_mutex_spu_unlock(&spu.ctx);

    MotorstormHavokSyncCounts c{};
    motorstorm_havok_sync_counts(&c);
    check(c.ppu_acq == 0u && c.ppu_rel == 0u && c.spu_acq == 0u &&
          c.spu_rel == 0u && c.spu_lock == 0u && c.spu_unlock == 0u,
          "reference mode: zero native counts");
    check(c.fallbacks == 6u, "reference mode: fallbacks == 6");
    check(g_orig_ppu_acq.load() == 1u && g_orig_ppu_rel.load() == 1u &&
          g_orig_spu_acq.load() == 1u && g_orig_spu_rel.load() == 1u &&
          g_orig_mutex_lock.load() == 1u && g_orig_mutex_unlock.load() == 1u,
          "reference mode: all 6 lifted originals invoked");
}

// -------------------------------------------------------------------------
// Microbenchmark mode (--time): 1000 contended PPU<->SPU handoffs +
// 10000 uncontended mutex lock/unlock pairs
// -------------------------------------------------------------------------
void run_benchmark() {
    reset_guest();

    const std::uint32_t sem_ppu_obj = 0x00070000u;
    const std::uint32_t sem_ppu_ea = 0x00070080u;
    const std::uint32_t sem_spu_obj = 0x00070100u;
    const std::uint32_t sem_spu_ea = 0x00070180u;
    const std::uint32_t mutex_ea = 0x00070200u;
    const std::uint32_t spu_ppu_ls = 0x00007000u;
    const std::uint32_t spu_spu_ls = 0x00007080u;

    guest_write_be32(sem_ppu_obj + 4u, sem_ppu_ea);
    guest_write_be32(sem_spu_obj + 4u, sem_spu_ea);
    guest_write_be32(sem_ppu_ea, 0u);
    guest_write_be32(sem_spu_ea, 0u);
    guest_write_be32(mutex_ea, 0u);

    constexpr int kTrials = 7;
    constexpr int kHandoffs = 1000;
    constexpr int kMutexPairs = 10000;

    std::vector<double> sem_trials;
    sem_trials.reserve(kTrials);

    for (int trial = 0; trial < kTrials; ++trial) {
        guest_write_be32(sem_ppu_ea, 0u);
        guest_write_be32(sem_spu_ea, 0u);
        std::atomic<bool> ready{false};

        std::thread spu_side([&]() {
            SpuHarness spu;
            spu.init();
            ls_write_be32(spu.ls, spu_ppu_ls + 4u, sem_ppu_ea);
            ls_write_be32(spu.ls, spu_spu_ls + 4u, sem_spu_ea);
            ready.store(true, std::memory_order_release);
            for (int i = 0; i < kHandoffs; ++i) {
                spu.ctx.gpr[3]._u32[0] = spu_spu_ls;
                motorstorm_havok_sem_spu_acquire(&spu.ctx);
                spu.ctx.gpr[3]._u32[0] = spu_ppu_ls;
                spu.ctx.gpr[4]._u32[0] = 1u;
                motorstorm_havok_sem_spu_release(&spu.ctx);
            }
        });

        while (!ready.load(std::memory_order_acquire)) {
            std::this_thread::yield();
        }
        const auto t0 = std::chrono::steady_clock::now();
        for (int i = 0; i < kHandoffs; ++i) {
            ppu_context rel = make_ppu_ctx(sem_spu_obj, 1);
            motorstorm_havok_sem_ppu_release(&rel);
            ppu_context acq = make_ppu_ctx(sem_ppu_obj);
            motorstorm_havok_sem_ppu_acquire(&acq);
        }
        const auto t1 = std::chrono::steady_clock::now();
        spu_side.join();
        const double us = std::chrono::duration<double, std::micro>(t1 - t0).count();
        sem_trials.push_back(us);
    }

    std::vector<double> mutex_trials;
    mutex_trials.reserve(kTrials);
    SpuHarness spu;
    spu.init();
    for (int trial = 0; trial < kTrials; ++trial) {
        guest_write_be32(mutex_ea, 0u);
        const auto t0 = std::chrono::steady_clock::now();
        for (int i = 0; i < kMutexPairs; ++i) {
            spu.ctx.gpr[3]._u32[0] = 0u;
            spu.ctx.gpr[3]._u32[1] = mutex_ea;
            motorstorm_havok_mutex_spu_lock(&spu.ctx);
            spu.ctx.gpr[3]._u32[0] = 0u;
            spu.ctx.gpr[3]._u32[1] = mutex_ea;
            motorstorm_havok_mutex_spu_unlock(&spu.ctx);
        }
        const auto t1 = std::chrono::steady_clock::now();
        const double us = std::chrono::duration<double, std::micro>(t1 - t0).count();
        mutex_trials.push_back(us);
    }

    std::sort(sem_trials.begin(), sem_trials.end());
    std::sort(mutex_trials.begin(), mutex_trials.end());
    const double sem_median_us = sem_trials[kTrials / 2];
    const double mutex_median_us = mutex_trials[kTrials / 2];
    std::fprintf(stdout,
        "BENCH sem_handoff_1000_median_us=%.2f mutex_10000_median_us=%.2f\n",
        sem_median_us, mutex_median_us);
}

void wait_until_steady(std::chrono::steady_clock::time_point target) {
    for (;;) {
        const auto now = std::chrono::steady_clock::now();
        if (now >= target) break;
        const auto remaining = target - now;
        if (remaining > std::chrono::milliseconds(2)) {
            std::this_thread::sleep_for(std::chrono::milliseconds(1));
        } else {
            std::this_thread::yield();
        }
    }
}

void test_zero_disabled_mode() {
    MotorstormHavokSyncCounts c{};
    motorstorm_havok_sync_counts(&c);
    check(c.ppu_acq == 0u && c.ppu_park == 0u && c.ppu_rel == 0u &&
          c.spu_acq == 0u && c.spu_park == 0u && c.spu_rel == 0u &&
          c.spu_lock == 0u && c.spu_unlock == 0u && c.fallbacks == 0u,
          "zero-disabled: all counts zero");
}

void test_periodic_reporting() {
    reset_guest();

    const std::uint32_t sem_obj = 0x00080000u;
    const std::uint32_t sem_ea = 0x00080080u;
    guest_write_be32(sem_obj + 4u, sem_ea);
    guest_write_be32(sem_ea, 100u);

    const std::int64_t interval_ns = static_cast<std::int64_t>(MS_HAVOK_SYNC_REPORT_INTERVAL_NS);
    const auto step = std::chrono::nanoseconds(interval_ns) + std::chrono::milliseconds(5);

    // Call 1 fires the n == 1 report and arms next_report_ns; call 2 passes 2 rapidly.
    ppu_context ctx = make_ppu_ctx(sem_obj);
    motorstorm_havok_sem_ppu_acquire(&ctx);
    motorstorm_havok_sem_ppu_acquire(&ctx);

    // Periodic call 1 at n == 3 (not a power of two), then rapid call at n == 4.
    wait_until_steady(std::chrono::steady_clock::now() + step);
    motorstorm_havok_sem_ppu_acquire(&ctx);
    motorstorm_havok_sem_ppu_acquire(&ctx);

    // Periodic calls 2..4 at n == 5, 6, 7 (none is a power of two).
    for (int i = 0; i < 3; ++i) {
        wait_until_steady(std::chrono::steady_clock::now() + step);
        motorstorm_havok_sem_ppu_acquire(&ctx);
    }

    MotorstormHavokSyncCounts c{};
    motorstorm_havok_sync_counts(&c);
    check(c.ppu_acq == 7u, "periodic: expected 7 ppu_acq calls");
    std::fprintf(stdout, "SUMMARY ppu_acq=%llu failed=%d\n",
        static_cast<unsigned long long>(c.ppu_acq), g_failures);
    std::fflush(stdout);
    std::fflush(stderr);
    // Exit without running atexit so the test verifies periodic reports alone.
    std::_Exit(g_failures == 0 ? 0 : 1);
}

void test_periodic_contention() {
    reset_guest();

    const std::int64_t interval_ns = static_cast<std::int64_t>(MS_HAVOK_SYNC_REPORT_INTERVAL_NS);
    const unsigned hw = std::thread::hardware_concurrency();
    const unsigned num_threads = (hw >= 4u) ? (hw > 8u ? 8u : hw) : 4u;
    constexpr int kRounds = 20;

    // Prime state with one call (spu_lock == 1 fires n == 1 and arms next_report_ns).
    SpuHarness prime;
    prime.init(0x00014000u);
    prime.ctx.gpr[3]._u32[0] = 0u;
    prime.ctx.gpr[3]._u32[1] = 0u;
    motorstorm_havok_mutex_spu_lock(&prime.ctx);

    std::atomic<int> phase{0};
    std::atomic<unsigned> arrived{0};
    std::atomic<unsigned> done{0};

    std::vector<std::thread> workers;
    workers.reserve(num_threads);
    for (unsigned t = 0; t < num_threads; ++t) {
        workers.emplace_back([&]() {
            SpuHarness spu;
            spu.init(0x00014000u);
            for (int r = 0; r < kRounds; ++r) {
                const int gather = 2 * r + 1;
                const int launch = 2 * r + 2;
                while (phase.load(std::memory_order_acquire) < gather) {
                    std::this_thread::yield();
                }
                arrived.fetch_add(1, std::memory_order_acq_rel);
                unsigned spins = 0u;
                while (phase.load(std::memory_order_acquire) < launch) {
                    if (++spins >= 1024u) {
                        std::this_thread::yield();
                        spins = 0u;
                    }
                }
                // Null EA returns through count_checkpoint without taking g_lockline_mutex,
                // so all threads enter periodic_report_due in parallel.
                spu.ctx.gpr[3]._u32[0] = 0u;
                spu.ctx.gpr[3]._u32[1] = 0u;
                motorstorm_havok_mutex_spu_lock(&spu.ctx);
                done.fetch_add(1, std::memory_order_acq_rel);
            }
        });
    }

    std::int64_t max_allowed_periodic = 0;
    auto prev_end = std::chrono::steady_clock::now();
    for (int r = 0; r < kRounds; ++r) {
        const int gather = 2 * r + 1;
        const int launch = 2 * r + 2;
        const auto due_at = prev_end + std::chrono::nanoseconds(interval_ns)
                            + std::chrono::milliseconds(3);
        wait_until_steady(due_at);
        arrived.store(0u, std::memory_order_relaxed);
        done.store(0u, std::memory_order_relaxed);
        phase.store(gather, std::memory_order_release);
        while (arrived.load(std::memory_order_acquire) < num_threads) {
            std::this_thread::yield();
        }
        const auto t_before = std::chrono::steady_clock::now();
        phase.store(launch, std::memory_order_release);
        while (done.load(std::memory_order_acquire) < num_threads) {
            std::this_thread::yield();
        }
        const auto t_after = std::chrono::steady_clock::now();
        prev_end = t_after;
        std::int64_t round_ns = std::chrono::duration_cast<std::chrono::nanoseconds>(
            t_after - t_before).count();
        if (round_ns < 0) round_ns = 0;
        max_allowed_periodic += 1 + (round_ns / interval_ns);
    }

    for (auto& w : workers) w.join();

    MotorstormHavokSyncCounts c{};
    motorstorm_havok_sync_counts(&c);
    const std::uint64_t expected_locks = 1u + static_cast<std::uint64_t>(kRounds) * num_threads;
    check(c.spu_lock == expected_locks, "periodic-contention: exact spu_lock count");
    std::fprintf(stdout,
        "CONTENTION rounds=%d threads=%u spu_lock=%llu max_periodic=%lld failed=%d\n",
        kRounds, num_threads,
        static_cast<unsigned long long>(c.spu_lock),
        static_cast<long long>(max_allowed_periodic),
        g_failures);
    std::fflush(stdout);
    std::fflush(stderr);
    std::_Exit(g_failures == 0 ? 0 : 1);
}

}  // namespace

// Runtime globals and hooks supplied by the fixture.
extern "C" {

std::uint8_t* vm_base = g_guest_mem;
std::uint32_t ppu_vm_size = kGuestMemSize;

std::uint32_t vm_read32(std::uint32_t ea) {
    return guest_read_be32(ea);
}

void spu_lockline_lock(void) {
    g_lockline_mutex.lock();
    ++tl_lockline_depth;
    g_lockline_locks.fetch_add(1, std::memory_order_relaxed);
}

void spu_lockline_unlock(void) {
    --tl_lockline_depth;
    g_lockline_unlocks.fetch_add(1, std::memory_order_relaxed);
    g_lockline_mutex.unlock();
}

int spu_coh_is_reserved(std::uint32_t ea) {
    g_reserved_checks.fetch_add(1, std::memory_order_relaxed);
    if (tl_lockline_depth <= 0) {
        g_reserved_checks_unlocked.fetch_add(1, std::memory_order_relaxed);
    }
    const std::uint32_t armed = g_reserved_ea.load(std::memory_order_relaxed);
    return (armed != 0u && (armed & ~127u) == (ea & ~127u)) ? 1 : 0;
}

void spu_coh_notify_write(std::uint32_t ea) {
    (void)ea;
    g_notify_writes.fetch_add(1, std::memory_order_relaxed);
    if (tl_lockline_depth <= 0) {
        g_notify_writes_unlocked.fetch_add(1, std::memory_order_relaxed);
    }
}

int game_havok_sem_spu_acquire_code_matches(const spu_context* ctx) {
    (void)ctx;
    return g_match_sem_acq.load(std::memory_order_relaxed);
}

int game_havok_sem_spu_release_code_matches(const spu_context* ctx) {
    (void)ctx;
    return g_match_sem_rel.load(std::memory_order_relaxed);
}

int game_havok_mutex_spu_lock_code_matches(const spu_context* ctx) {
    (void)ctx;
    return g_match_mutex_lock.load(std::memory_order_relaxed);
}

int game_havok_mutex_spu_unlock_code_matches(const spu_context* ctx) {
    (void)ctx;
    return g_match_mutex_unlock.load(std::memory_order_relaxed);
}

void game_original_havok_sem_spu_acquire(spu_context* ctx) {
    g_orig_spu_acq.fetch_add(1, std::memory_order_relaxed);
    if (ctx) ctx->pc = ctx->gpr[0]._u32[0];
}

void game_original_havok_sem_spu_release(spu_context* ctx) {
    g_orig_spu_rel.fetch_add(1, std::memory_order_relaxed);
    if (ctx) ctx->pc = ctx->gpr[0]._u32[0];
}

void game_original_havok_mutex_spu_lock(spu_context* ctx) {
    g_orig_mutex_lock.fetch_add(1, std::memory_order_relaxed);
    if (ctx) ctx->pc = ctx->gpr[0]._u32[0];
}

void game_original_havok_mutex_spu_unlock(spu_context* ctx) {
    g_orig_mutex_unlock.fetch_add(1, std::memory_order_relaxed);
    if (ctx) ctx->pc = ctx->gpr[0]._u32[0];
}

}  // extern "C"

void game_original_havok_sem_ppu_acquire(ppu_context* ctx) {
    (void)ctx;
    g_orig_ppu_acq.fetch_add(1, std::memory_order_relaxed);
}

void game_original_havok_sem_ppu_release(ppu_context* ctx) {
    (void)ctx;
    g_orig_ppu_rel.fetch_add(1, std::memory_order_relaxed);
}

int main(int argc, char** argv) {
    const char* mode = (argc > 1) ? argv[1] : "native";
    if (std::strcmp(mode, "native") == 0) {
        test_single_thread_and_fallbacks();
        if (g_failures == 0) test_coherency();
        if (g_failures == 0) test_wake_delivery();
        if (g_failures == 0) test_semaphore_stress();
        if (g_failures == 0) test_mutex_stress();
        MotorstormHavokSyncCounts c{};
        motorstorm_havok_sync_counts(&c);
        std::fprintf(stdout,
            "SUMMARY ppu_acq=%llu ppu_park=%llu ppu_rel=%llu spu_acq=%llu "
            "spu_park=%llu spu_rel=%llu spu_lock=%llu spu_unlock=%llu "
            "fallbacks=%llu failed=%d\n",
            static_cast<unsigned long long>(c.ppu_acq),
            static_cast<unsigned long long>(c.ppu_park),
            static_cast<unsigned long long>(c.ppu_rel),
            static_cast<unsigned long long>(c.spu_acq),
            static_cast<unsigned long long>(c.spu_park),
            static_cast<unsigned long long>(c.spu_rel),
            static_cast<unsigned long long>(c.spu_lock),
            static_cast<unsigned long long>(c.spu_unlock),
            static_cast<unsigned long long>(c.fallbacks),
            g_failures);
        return g_failures == 0 ? 0 : 1;
    }
    if (std::strcmp(mode, "reference") == 0) {
        test_reference_mode();
        std::fprintf(stdout, "SUMMARY failed=%d\n", g_failures);
        return g_failures == 0 ? 0 : 1;
    }
    if (std::strcmp(mode, "zero-disabled") == 0) {
        test_zero_disabled_mode();
        std::fprintf(stdout, "SUMMARY failed=%d\n", g_failures);
        return g_failures == 0 ? 0 : 1;
    }
    if (std::strcmp(mode, "periodic") == 0) {
        test_periodic_reporting();
        return g_failures == 0 ? 0 : 1;
    }
    if (std::strcmp(mode, "periodic-contention") == 0) {
        test_periodic_contention();
        return g_failures == 0 ? 0 : 1;
    }
    if (std::strcmp(mode, "switch") == 0) {
        reset_guest();
        ppu_context ctx = make_ppu_ctx(0x00010000u);
        motorstorm_havok_sem_ppu_acquire(&ctx);
        std::fprintf(stdout, "UNEXPECTED_SUCCESS\n");
        return 0;
    }
    if (std::strcmp(mode, "time") == 0) {
        run_benchmark();
        return g_failures == 0 ? 0 : 1;
    }
    std::fprintf(stderr, "Unknown mode: %s\n", mode);
    return 3;
}
