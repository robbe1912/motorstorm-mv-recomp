#ifdef MOTORSTORM_MEMORY_COPY_FIXTURE
#include "native_memory_copy_api.h"
#else
#include "ppu_recomp.h"
#endif
#include <atomic>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <stdexcept>

void game_original_memcpy(ppu_context*);
void game_original_fw_memcpy(ppu_context*);

namespace {
struct State;
State& state();
struct State {
    bool enabled = true;
    bool profile = false;
    std::atomic<std::uint64_t> copies{0}, fallbacks{0};
    State() {
        const char* mode = std::getenv("MS_NATIVE_MEMORY_COPY");
        if (mode && std::strcmp(mode, "0") && std::strcmp(mode, "1"))
            throw std::runtime_error("MS_NATIVE_MEMORY_COPY must be 0 or 1");
        enabled = !mode || std::strcmp(mode, "0");
        const char* profiling = std::getenv("MS_NATIVE_MEMORY_COPY_PROFILE");
        if (profiling && std::strcmp(profiling, "0") && std::strcmp(profiling, "1"))
            throw std::runtime_error("MS_NATIVE_MEMORY_COPY_PROFILE must be 0 or 1");
        profile = profiling && !std::strcmp(profiling, "1");
        std::atexit(report);
        std::fprintf(stderr, "[native-memory-copy] enabled=%d profile=%d\n", enabled ? 1 : 0, profile ? 1 : 0);
    }
    /* With the profile on, the report line comes at the first counted call of a
     * counter and after each 4194304 counted calls of it. A bounded run ends
     * with a terminate, so the line at exit alone does not show the counts. */
    static constexpr std::uint64_t report_period = 1ull << 22;
    static void count(std::atomic<std::uint64_t>& counter) {
        if (!state().profile) return;
        if ((counter.fetch_add(1, std::memory_order_relaxed) & (report_period - 1)) == 0) report();
    }
    static void report() {
        std::fprintf(stderr, "[native-memory-copy] native=%llu reference=%llu\n",
            static_cast<unsigned long long>(state().copies.load()),
            static_cast<unsigned long long>(state().fallbacks.load()));
    }
};
State& state() { static State value; return value; }

/* True when each access of the lifted memcpy inside [ea, ea + n) is an
 * inline access of the host byte vm_base + ea: no diagnostic route, no
 * reserved line of the store (path before PPU_FM4), inside the bounds,
 * outside the alias window and on pages without a route bit. The store
 * test applies to the destination only. */
bool plain(std::uint32_t ea, std::uint32_t n, bool store) {
    if (ppu_fm_slow || ppu_fm_spin_det) return false;
    if (ppu_vm_size && static_cast<std::uint64_t>(ea) + n > ppu_vm_size) return false;
    if (ea < 0x50000000u && static_cast<std::uint64_t>(ea) + n > 0x45000000u) return false;
#if !PPU_FM4
    if (store && g_spu_coh_armed)
        for (std::uint64_t line = ea >> PPU_FM_COH_LINE_SHIFT,
                last = (static_cast<std::uint64_t>(ea) + n - 1) >> PPU_FM_COH_LINE_SHIFT; line <= last; ++line)
            if (spu_coh_bitmap_test(static_cast<std::uint32_t>(line << PPU_FM_COH_LINE_SHIFT))) return false;
#endif
    for (std::uint64_t page = ea >> PPU_FM_PAGE_SHIFT,
            last = (static_cast<std::uint64_t>(ea) + n - 1) >> PPU_FM_PAGE_SHIFT; page <= last; ++page)
        if (ppu_fm_kind[page]) return false;
    return true;
}
}

/* Guest memcpy(dst = r3, src = r4, n = r5) 0xC1F8F8: a byte loop below 7
 * bytes, else GPR loops in one of two directions. It returns dst in r3 with
 * 32 bits. The lifted function keeps each case that the native copy does
 * not prove equal: a count above 32 bits, a range that wraps, two ranges
 * that overlap, and a range with a page of a special route. */
void motorstorm_memcpy(ppu_context* context) {
    State& current = state();
    const std::uint64_t length = context->gpr[5];
    const std::uint32_t dst = static_cast<std::uint32_t>(context->gpr[3]);
    const std::uint32_t src = static_cast<std::uint32_t>(context->gpr[4]);
    const bool native = current.enabled && length <= 0xFFFFFFFFull
        && (length == 0 || ((static_cast<std::uint64_t>(dst) + length <= 0x100000000ull
            && static_cast<std::uint64_t>(src) + length <= 0x100000000ull)
            && !(static_cast<std::uint64_t>(dst) < static_cast<std::uint64_t>(src) + length
                && static_cast<std::uint64_t>(src) < static_cast<std::uint64_t>(dst) + length)
            && plain(src, static_cast<std::uint32_t>(length), false)
            && plain(dst, static_cast<std::uint32_t>(length), true)));
    if (native) {
        if (length) {
            vm_cpu_read_sync(src, static_cast<std::uint32_t>(length));
            std::memmove(vm_base + dst, vm_base + src, static_cast<size_t>(length));
        }
        context->gpr[3] = dst;
        State::count(current.copies);
        return;
    }
    State::count(current.fallbacks);
    game_original_memcpy(context);
}

/* Guest FwMemcpy(dst = r3, src = r4, n = r5) 0xC7C724. The lifted function
 * copies the bytes like memcpy. For n = 0 it writes no byte and r3 keeps its
 * input value. For n of 1 or more, r3 is the low 32 bits of dst + (n & ~15)
 * after the call. The lifted function also reads 16 bytes at dst at entry and
 * up to 15 bytes past src + n. A read changes no memory, so the native entry
 * does not repeat them. The native entry has the admission rule of
 * motorstorm_memcpy without the test for overlap. An overlap with dst above
 * src is not bit-identical: the result of the lifted function depends on the
 * alignment of dst and on the distance. With the destination below the
 * source, memmove gives the bytes of the lifted function. */
void motorstorm_fw_memcpy(ppu_context* context) {
    State& current = state();
    const std::uint64_t count = context->gpr[5];
    const std::uint32_t out = static_cast<std::uint32_t>(context->gpr[3]);
    const std::uint32_t in = static_cast<std::uint32_t>(context->gpr[4]);
    const bool native = current.enabled && count <= 0xFFFFFFFFull
        && (count == 0 || ((static_cast<std::uint64_t>(out) + count <= 0x100000000ull
            && static_cast<std::uint64_t>(in) + count <= 0x100000000ull)
            && plain(in, static_cast<std::uint32_t>(count), false)
            && plain(out, static_cast<std::uint32_t>(count), true)));
    if (native) {
        if (count) {
            vm_cpu_read_sync(in, static_cast<std::uint32_t>(count));
            std::memmove(vm_base + out, vm_base + in, static_cast<size_t>(count));
            context->gpr[3] = static_cast<std::uint32_t>(out + (count & ~15ull));
        }
        State::count(current.copies);
        return;
    }
    State::count(current.fallbacks);
    game_original_fw_memcpy(context);
}
