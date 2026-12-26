#ifdef MOTORSTORM_MEMORY_COPY_FIXTURE
#include "native_memory_copy_api.h"
#else
#include "ppu_recomp.h"
#endif
#include <atomic>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <stdexcept>

void game_original_memcpy(ppu_context*);
void game_original_fw_memcpy(ppu_context*);

namespace {
enum class Reject { None, Other, AliasMixed, SyncPage };

struct State;
State& state();
struct State {
    bool enabled = true;
    bool profile = false;
    std::atomic<std::uint64_t> copies{0}, fallbacks{0}, alias_mixed{0}, sync_page{0};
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
     * counter and after each 1048576 counted calls of it. A bounded run ends
     * with a terminate, so the line at exit alone does not show the counts. */
    static constexpr std::uint64_t report_period = 1ull << 20;
    static bool first_of_period(std::uint64_t count) { return (count & (report_period - 1)) == 0; }
    static void count(std::atomic<std::uint64_t>& counter) {
        if (!state().profile) return;
        if (first_of_period(counter.fetch_add(1, std::memory_order_relaxed))) report();
    }
    /* Counts one call of the lifted function. `reason` names the rule that
     * sent the call there: a MIXED page of the alias window, a page of a
     * read-sync range, or any other rule. Each counter writes its line at
     * its first count and at each period. */
    static void count_fallback(Reject reason) {
        State& current = state();
        if (!current.profile) return;
        bool line = first_of_period(current.fallbacks.fetch_add(1, std::memory_order_relaxed));
        if (reason == Reject::AliasMixed)
            line |= first_of_period(current.alias_mixed.fetch_add(1, std::memory_order_relaxed));
        else if (reason == Reject::SyncPage)
            line |= first_of_period(current.sync_page.fetch_add(1, std::memory_order_relaxed));
        if (line) report();
    }
    static void report() {
        std::fprintf(stderr,
            "[native-memory-copy] native=%llu reference=%llu alias_mixed=%llu sync_page=%llu\n",
            static_cast<unsigned long long>(state().copies.load()),
            static_cast<unsigned long long>(state().fallbacks.load()),
            static_cast<unsigned long long>(state().alias_mixed.load()),
            static_cast<unsigned long long>(state().sync_page.load()));
    }
};
State& state() { static State value; return value; }

/* One run of pages with one answer of the LV1 alias window. `host` is the
 * first EA of the run, or that EA minus PPU_FM_ALIAS_DELTA for an ALIAS run. */
struct Segment {
    std::uint32_t host, length;
};

/* The segments of one copy range, in the order of the EAs. The table is on
 * the stack. A range with more runs than the table holds takes the lifted
 * function. */
struct Segments {
    static constexpr std::size_t capacity = 64;
    std::size_t count = 0;
    Segment items[capacity];
    /* Adds one run. A run that follows the last segment in host memory
     * extends that segment. */
    bool add(std::uint32_t host, std::uint32_t length) {
        if (count && items[count - 1].host + items[count - 1].length == host) {
            items[count - 1].length += length;
            return true;
        }
        if (count == capacity) return false;
        items[count++] = Segment{host, length};
        return true;
    }
};

/* Walks the pages of [ea, ea + n), n of 1 or more, and adds one segment per
 * run of pages with one rule. Outside the alias window each access of the
 * lifted function is an inline access of the host byte vm_base + ea. Inside
 * the window the page answer decides, as it does for the lifted function:
 * IDENTITY keeps the EA. ALIAS gives the EA minus PPU_FM_ALIAS_DELTA when
 * allow_alias is set, else the lifted function. MIXED gives the lifted
 * function. The other tests of each page stay: no diagnostic route, inside
 * ppu_vm_size, no route bit on the page, no reserved line of a store before
 * PPU_FM4. PPU_FM4 adds the page test of a read-sync range. The store range
 * of allow_alias must keep one rule from its first page to its last page: a
 * store of 2, 4 or 8 bytes of the lifted function can cross a page boundary,
 * and it takes the rule of the page of its first byte. */
Reject resolve(std::uint32_t ea, std::uint32_t n, bool store, bool allow_alias, Segments& out) {
    if (ppu_fm_slow || ppu_fm_spin_det) return Reject::Other;
    const std::uint64_t first = ea >> PPU_FM_PAGE_SHIFT;
    const std::uint64_t last = (static_cast<std::uint64_t>(ea) + n - 1) >> PPU_FM_PAGE_SHIFT;
    std::uint32_t rule = 0;
    for (std::uint64_t page = first; page <= last; ++page) {
        const std::uint64_t low = page == first ? ea : page << PPU_FM_PAGE_SHIFT;
        const std::uint64_t high = page == last
            ? static_cast<std::uint64_t>(ea) + n : (page + 1) << PPU_FM_PAGE_SHIFT;
        std::uint32_t shift = 0, host_page = static_cast<std::uint32_t>(page);
        bool window = false;
#if PPU_FM3
        window = page >= (PPU_FM_ALIAS_LO >> PPU_FM_PAGE_SHIFT)
            && page < (PPU_FM_ALIAS_HI >> PPU_FM_PAGE_SHIFT);
        if (window) {
            const unsigned char answer = ppu_fm_alias_state(static_cast<std::uint32_t>(page << PPU_FM_PAGE_SHIFT));
            if (answer == PPU_FM_ALIAS_MIXED) return Reject::AliasMixed;
            if (answer == PPU_FM_ALIAS_ALIAS) {
                if (!allow_alias) return Reject::Other;
                shift = PPU_FM_ALIAS_DELTA;
                host_page -= PPU_FM_ALIAS_DELTA >> PPU_FM_PAGE_SHIFT;
            } else if (answer != PPU_FM_ALIAS_IDENTITY) {
                return Reject::Other;
            }
        }
#else
        /* Without the page table of the window the window has no answer. */
        if (page >= (0x45000000u >> PPU_FM_PAGE_SHIFT) && page < (0x50000000u >> PPU_FM_PAGE_SHIFT))
            return Reject::Other;
#endif
        const std::uint32_t host = static_cast<std::uint32_t>(low - shift);
        const std::uint32_t length = static_cast<std::uint32_t>(high - low);
        if (ppu_vm_size && static_cast<std::uint64_t>(host) + length > ppu_vm_size) return Reject::Other;
#if PPU_FM4
        (void)store;
        if (vm_read_sync_any && (vm_read_sync_page(static_cast<unsigned>(page))
                                || vm_read_sync_page(host_page))) return Reject::SyncPage;
        /* An ALIAS page may hold PPU_FM_K_ALIAS only. The page of its host
         * address decides the route of the access, as ppu_fm_alias_ea does. */
        const unsigned char refused = static_cast<unsigned char>(shift ? ~PPU_FM_K_ALIAS : 0xFFu);
        if ((ppu_fm_kind[page] & refused) | (ppu_fm_kind[host_page] & refused)) return Reject::Other;
#else
        /* Before PPU_FM4 ppu_fm_arm flags each page of the window, and the
         * gate of the lifted access reads no page byte of the host address. */
        if (!window && ppu_fm_kind[page]) return Reject::Other;
        if (store && g_spu_coh_armed)
            for (std::uint64_t line = host >> PPU_FM_COH_LINE_SHIFT,
                    end = (static_cast<std::uint64_t>(host) + length - 1) >> PPU_FM_COH_LINE_SHIFT;
                    line <= end; ++line)
                if (spu_coh_bitmap_test(static_cast<std::uint32_t>(line << PPU_FM_COH_LINE_SHIFT)))
                    return Reject::Other;
#endif
        if (store && allow_alias) {
            if (shift != rule && page != first) return Reject::Other;
            rule = shift;
        }
        if (!out.add(host, length)) return Reject::Other;
    }
    return Reject::None;
}

/* True when a source segment and a destination segment share a host byte.
 * The lifted memcpy gives its own byte sequence there, so it stays the
 * reference. A virtual overlap that the page answers pull apart in host
 * memory is a plain copy. */
bool overlaps(const Segments& from, const Segments& to) {
    for (std::size_t i = 0; i < from.count; ++i)
        for (std::size_t j = 0; j < to.count; ++j)
            if (static_cast<std::uint64_t>(from.items[i].host)
                    < static_cast<std::uint64_t>(to.items[j].host) + to.items[j].length
                && static_cast<std::uint64_t>(to.items[j].host)
                    < static_cast<std::uint64_t>(from.items[i].host) + from.items[i].length)
                return true;
    return false;
}

/* Copies each byte from the source segment to the destination segment at the
 * same offset of the range. The caller has proved that the two tables hold
 * no common host byte. One segment on each side is one memmove. Before
 * PPU_FM4 each load of the lifted function calls vm_cpu_read_sync on the
 * host address of the access, so each source segment makes that call. */
void copy_segments(const Segments& from, const Segments& to, std::uint32_t total) {
#if !PPU_FM4
    for (std::size_t i = 0; i < from.count; ++i)
        vm_cpu_read_sync(from.items[i].host, from.items[i].length);
#endif
    std::size_t i = 0, j = 0;
    std::uint32_t used_from = 0, used_to = 0, at = 0;
    while (at < total) {
        const std::uint32_t length = from.items[i].length - used_from < to.items[j].length - used_to
            ? from.items[i].length - used_from : to.items[j].length - used_to;
        std::memmove(vm_base + to.items[j].host + used_to, vm_base + from.items[i].host + used_from,
            static_cast<size_t>(length));
        at += length;
        used_from += length;
        used_to += length;
        if (used_from == from.items[i].length) { ++i; used_from = 0; }
        if (used_to == to.items[j].length) { ++j; used_to = 0; }
    }
}
}

/* Guest memcpy(dst = r3, src = r4, n = r5) 0xC1F8F8: a byte loop below 7
 * bytes, else GPR loops in one of two directions. It returns dst in r3 with
 * 32 bits. Each load and each store of the lifted function goes through the
 * fast memory access, so the page answer of the LV1 alias window applies:
 * an ALIAS page is the host page of the EA minus PPU_FM_ALIAS_DELTA. The
 * lifted function keeps each case that the native copy does not prove
 * equal: a count above 32 bits, a range that wraps, a range with a MIXED
 * page or with a page of a special route, a store range that changes the
 * page answer, and a source and a destination that share a host byte. */
void motorstorm_memcpy(ppu_context* context) {
    State& current = state();
    const std::uint64_t length = context->gpr[5];
    const std::uint32_t dst = static_cast<std::uint32_t>(context->gpr[3]);
    const std::uint32_t src = static_cast<std::uint32_t>(context->gpr[4]);
    Reject reason = Reject::Other;
    if (current.enabled && length <= 0xFFFFFFFFull) {
        if (length == 0) {
            reason = Reject::None;
        } else if (static_cast<std::uint64_t>(dst) + length <= 0x100000000ull
                   && static_cast<std::uint64_t>(src) + length <= 0x100000000ull) {
            const std::uint32_t len = static_cast<std::uint32_t>(length);
            Segments from, to;
            reason = resolve(src, len, false, true, from);
            if (reason == Reject::None) reason = resolve(dst, len, true, true, to);
            if (reason == Reject::None && overlaps(from, to)) reason = Reject::Other;
            if (reason == Reject::None) copy_segments(from, to, len);
        }
    }
    if (reason == Reject::None) {
        context->gpr[3] = dst;
        State::count(current.copies);
        return;
    }
    State::count_fallback(reason);
    game_original_memcpy(context);
}

/* Guest FwMemcpy(dst = r3, src = r4, n = r5) 0xC7C724. The lifted function
 * copies the bytes like memcpy with VMX loads and stores on vm_base + ea.
 * Those accesses do not read the page answer of the LV1 alias window: an
 * ALIAS page gives the lifted function, an IDENTITY page gives the native
 * copy, a MIXED page gives the lifted function. For n = 0 it writes no byte
 * and r3 keeps its input value. For n of 1 or more, r3 is the low 32 bits
 * of dst + (n & ~15) after the call. The lifted function also reads 16
 * bytes at dst at entry and up to 15 bytes past src + n. A read changes no
 * memory, so the native entry does not repeat them. The native entry has
 * the admission rule of motorstorm_memcpy without the test for an overlap.
 * An overlap with dst above src is not bit-identical: the result of the
 * lifted function depends on the alignment of dst and on the distance. With
 * the destination below the source, memmove gives the bytes of the lifted
 * function. */
void motorstorm_fw_memcpy(ppu_context* context) {
    State& current = state();
    const std::uint64_t count = context->gpr[5];
    const std::uint32_t out = static_cast<std::uint32_t>(context->gpr[3]);
    const std::uint32_t in = static_cast<std::uint32_t>(context->gpr[4]);
    Reject reason = Reject::Other;
    if (current.enabled && count <= 0xFFFFFFFFull) {
        if (count == 0) {
            reason = Reject::None;
        } else if (static_cast<std::uint64_t>(out) + count <= 0x100000000ull
                   && static_cast<std::uint64_t>(in) + count <= 0x100000000ull) {
            const std::uint32_t len = static_cast<std::uint32_t>(count);
            Segments from, to;
            reason = resolve(in, len, false, false, from);
            if (reason == Reject::None) reason = resolve(out, len, true, false, to);
            if (reason == Reject::None) copy_segments(from, to, len);
        }
    }
    if (reason == Reject::None) {
        if (count) {
            context->gpr[3] = static_cast<std::uint32_t>(out + (count & ~15ull));
        }
        State::count(current.copies);
        return;
    }
    State::count_fallback(reason);
    game_original_fw_memcpy(context);
}
