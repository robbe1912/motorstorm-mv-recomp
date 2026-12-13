// Authored model of the lifted memcpy 0xC1F8F8, of the lifted FwMemcpy
// 0xC7C724, and a small sparse host world. The file contains no guest code.
// scripts/check_native_memory_copy.py compiles it with
// src/motorstorm/memory_copy.cpp.
//
// The world has five committed ranges of the guest memory. The other bytes
// of the 4 GB space are not mapped: an access there stops the process. Each
// case fills the ranges that its addresses can reach with a pattern, runs
// the model on a shadow copy of the world, then runs the entry on the world.
// The model of the lifted memcpy reads and writes each byte at the address
// that the page answer of the LV1 alias window gives. The model of the lifted
// FwMemcpy reads and writes each byte at its own address.
//
// argv[1] selects the expected route of each case:
//   native     a case with an admitted range uses the native entry. The other
//              cases call the model.
//   reference  each case calls the model (MS_NATIVE_MEMORY_COPY=0).
//   switch     one call inside a try block. The program prints the message
//              of the exception.
//   period     1048578 native copies of 0 bytes. With the profile on, the
//              count writes two report lines and the exit one more.
#if !defined(_WIN32) && !defined(_GNU_SOURCE)
#define _GNU_SOURCE
#endif
#include "native_memory_copy_api.h"
#include <algorithm>
#include <cstdio>
#include <cstring>
#include <exception>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#else
#include <sys/mman.h>
#endif

void motorstorm_memcpy(ppu_context*);
void motorstorm_fw_memcpy(ppu_context*);

namespace {
struct Region {
    std::uint32_t lo, hi;  // the committed bytes [lo, hi)
};

constexpr std::size_t vm_span = 0x51000000u;
constexpr Region REGIONS[] = {
    {0x0000F000u, 0x00019000u},  // the range 0x10000..0x18000 and a guard page on each side
    {0x3FFFF000u, 0x40009000u},  // the host pages 0x40000000.. of the window pages 0x45000000..
    {0x44FFD000u, 0x45009000u},  // the entry of the window at 0x45000000 and its first 8 pages
    {0x4AFFB000u, 0x4B001000u},  // the host page 0x4AFFF000 of the window page 0x4FFFF000
    {0x4FFFB000u, 0x50005000u},  // the exit of the window at 0x50000000
};
constexpr unsigned region_count = sizeof(REGIONS) / sizeof(REGIONS[0]);
constexpr unsigned all_regions = (1u << region_count) - 1u;

std::uint8_t *host_vm = nullptr, *shadow_vm = nullptr, *world = nullptr;
std::vector<std::uint8_t> patterns[region_count];
int calls;    // calls of the model, one for each call of the lifted function
int syncs;    // calls of vm_cpu_read_sync
int outside;  // accesses of the model outside the committed ranges
bool sync_allowed = false;  // the next copy may call vm_cpu_read_sync
bool dirty = false;         // the entry wrote a byte before it called the model
unsigned current_regions = 0;
std::vector<std::pair<std::uint32_t, std::uint32_t>> sync_calls;

enum class Reason { None, Other, AliasMixed, SyncPage };

struct AliasPage {
    std::uint32_t page;      // a page number of the window
    unsigned char state;     // its answer
    bool kind_from_runtime;  // PPU_FM4: the page byte that the runtime holds for the answer
};

struct Case {
    std::string name;
    std::uint32_t dst, src;
    std::uint64_t count;
    bool native = false;           // the expected route in the native mode
    std::uint32_t slow = 0;        // value of ppu_fm_slow
    std::uint32_t spin = 0;        // value of ppu_fm_spin_det
    std::uint32_t armed = 0;       // value of g_spu_coh_armed
    std::uint32_t bound = 0;       // value of ppu_vm_size
    std::uint32_t route_page = 0;  // a page that gets a route bit
    std::uint32_t reserved = 0;    // the address of a line that gets a reserved bit
    bool upper = false;            // r3 and r4 carry bits above bit 31
    Reason reason = Reason::Other; // the rule that sends the case to the model
    std::vector<AliasPage> aliases;
    std::uint32_t sync_any = 0;    // value of vm_read_sync_any
    std::uint32_t sync_page = 0;   // a page that gets a mark of a read-sync range
    bool sync_kind = false;        // PPU_FM4: the page byte gets the bits of the runtime
    unsigned char route_bits = 1;
};

// One lifted function: the native entry, the model of the lifted function and
// the table of its cases. The model copies on the shadow world. It returns the
// value of r3 after the call. Its first argument is the value of r3 before.
struct Function {
    const char* name;
    void (*entry)(ppu_context*);
    std::uint64_t (*model)(std::uint64_t r3, std::uint32_t dst, std::uint32_t src, std::uint64_t count);
    std::vector<Case> (*cases)();
};

std::uint8_t* allocate() {
#ifdef _WIN32
    void* base = VirtualAlloc(nullptr, vm_span, MEM_RESERVE, PAGE_NOACCESS);
    if (!base) throw std::runtime_error("VirtualAlloc reserve failed");
    for (const Region& region : REGIONS)
        if (!VirtualAlloc(static_cast<std::uint8_t*>(base) + region.lo, region.hi - region.lo,
                          MEM_COMMIT, PAGE_READWRITE))
            throw std::runtime_error("VirtualAlloc commit failed");
#else
    void* base = mmap(nullptr, vm_span, PROT_NONE, MAP_PRIVATE | MAP_ANONYMOUS | MAP_NORESERVE, -1, 0);
    if (base == MAP_FAILED) throw std::runtime_error("mmap reserve failed");
    for (const Region& region : REGIONS)
        if (mprotect(static_cast<std::uint8_t*>(base) + region.lo, region.hi - region.lo,
                     PROT_READ | PROT_WRITE) != 0)
            throw std::runtime_error("mprotect commit failed");
#endif
    return static_cast<std::uint8_t*>(base);
}

bool mapped(std::uint32_t address) {
    for (const Region& region : REGIONS)
        if (address >= region.lo && address < region.hi) return true;
    return false;
}

std::uint8_t raw_read(std::uint32_t address) {
    if (!mapped(address)) {
        ++outside;
        return 0xA5;
    }
    return world[address];
}

void raw_write(std::uint32_t address, std::uint8_t value) {
    if (mapped(address)) world[address] = value;
    else ++outside;
}

// The address of the host byte of an access of the lifted memcpy.
std::uint32_t translated(std::uint32_t address) {
#if PPU_FM3
    if (address >= PPU_FM_ALIAS_LO && address < PPU_FM_ALIAS_HI
        && ppu_fm_alias_state(address) == PPU_FM_ALIAS_ALIAS)
        return address - PPU_FM_ALIAS_DELTA;
#endif
    return address;
}

std::uint8_t read(std::uint32_t address) { return raw_read(translated(address)); }
void write(std::uint32_t address, std::uint8_t value) { raw_write(translated(address), value); }

// The bytes a case copies: the count, or 64 KiB for a count above it. The
// game does not make that call.
std::uint64_t bytes_of(std::uint64_t count) { return count < 0x10000u ? count : 0x10000u; }

// The model of the lifted memcpy 0xC1F8F8. Each address has 32 bits and wraps.
// Below 7 bytes the function copies forward. From 7 bytes it copies backward
// when the page of the source is below the page of the destination, and
// forward in the other cases. It returns the destination in r3, with 32 bits.
std::uint64_t model(std::uint64_t, std::uint32_t dst, std::uint32_t src, std::uint64_t count) {
    const bool backward = count >= 7 && (src >> 12) < (dst >> 12);
    const std::uint64_t bytes = bytes_of(count);
    for (std::uint64_t i = 0; i < bytes; ++i) {
        const std::uint64_t index = backward ? count - 1 - i : i;
        write(static_cast<std::uint32_t>(dst + index), read(static_cast<std::uint32_t>(src + index)));
    }
    return dst;
}

// The model of the lifted FwMemcpy 0xC7C724. Its VMX loads and stores use
// the address of each byte, with no page answer. It copies the bytes
// forward. For a count of zero it writes no byte and r3 keeps its input
// value. For a count of 1 or more, r3 is the low 32 bits of dst + (count &
// ~15). The table holds an overlap only with the destination below the
// source. There the lifted function gives the bytes of memmove.
std::uint64_t fw_model(std::uint64_t r3, std::uint32_t dst, std::uint32_t src, std::uint64_t count) {
    const std::uint64_t bytes = bytes_of(count);
    for (std::uint64_t i = 0; i < bytes; ++i)
        raw_write(static_cast<std::uint32_t>(dst + i), raw_read(static_cast<std::uint32_t>(src + i)));
    return count ? static_cast<std::uint32_t>(dst + (count & ~15ull)) : r3;
}

// The committed ranges that the two addresses of a case and their host
// addresses can reach. A count of zero counts one byte: a stray write must
// show.
unsigned touched(const Case& item) {
    const std::uint64_t bytes = item.count ? item.count : 1;
    const std::uint32_t starts[4] = {item.src, item.dst, item.src - PPU_FM_ALIAS_DELTA,
                                     item.dst - PPU_FM_ALIAS_DELTA};
    unsigned mask = 0;
    for (const std::uint32_t start : starts) {
        const std::uint64_t end = (std::min)(
            static_cast<std::uint64_t>(start) + bytes, static_cast<std::uint64_t>(0x100000000ull));
        for (unsigned i = 0; i < region_count; ++i)
            if (static_cast<std::uint64_t>(start) < REGIONS[i].hi && REGIONS[i].lo < end) mask |= 1u << i;
    }
    return mask;
}

void fill(unsigned mask) {
    for (unsigned i = 0; i < region_count; ++i)
        if (mask & (1u << i)) {
            std::memcpy(host_vm + REGIONS[i].lo, patterns[i].data(), patterns[i].size());
            std::memcpy(shadow_vm + REGIONS[i].lo, patterns[i].data(), patterns[i].size());
        }
}

// Both worlds hold the same bytes in the ranges of the mask.
bool worlds_equal(unsigned mask) {
    for (unsigned i = 0; i < region_count; ++i)
        if ((mask & (1u << i))
            && std::memcmp(host_vm + REGIONS[i].lo, shadow_vm + REGIONS[i].lo, patterns[i].size()) != 0)
            return false;
    return true;
}

// The host world holds the pattern of the entry in the ranges of the mask.
bool host_is_untouched(unsigned mask) {
    for (unsigned i = 0; i < region_count; ++i)
        if ((mask & (1u << i))
            && std::memcmp(host_vm + REGIONS[i].lo, patterns[i].data(), patterns[i].size()) != 0)
            return false;
    return true;
}

unsigned char default_kind(std::uint32_t page) {
#if !PPU_FM4 && PPU_FM3
    if (page >= (PPU_FM_ALIAS_LO >> PPU_FM_PAGE_SHIFT) && page < (PPU_FM_ALIAS_HI >> PPU_FM_PAGE_SHIFT))
        return static_cast<unsigned char>(PPU_FM_K_READ | PPU_FM_K_WRITE);
#else
    (void)page;
#endif
    return 0;
}

void mark(const Case& item) {
    ppu_fm_slow = item.slow;
    ppu_fm_spin_det = item.spin;
    g_spu_coh_armed = static_cast<int>(item.armed);
    ppu_vm_size = item.bound;
#if PPU_FM3
    for (const AliasPage& entry : item.aliases) {
        sysmem_spu_alias_page[entry.page - (PPU_FM_ALIAS_LO >> PPU_FM_PAGE_SHIFT)] = entry.state;
#if PPU_FM4
        if (entry.kind_from_runtime)
            ppu_fm_kind[entry.page] = static_cast<unsigned char>(
                entry.state == PPU_FM_ALIAS_ALIAS ? PPU_FM_K_ALIAS
                : entry.state == PPU_FM_ALIAS_MIXED ? PPU_FM_K_READ | PPU_FM_K_WRITE : 0);
        else
            ppu_fm_kind[entry.page] = 0;
#endif
    }
#endif
    vm_read_sync_any = item.sync_any;
    if (item.sync_page) {
        vm_read_sync_pages[item.sync_page] = 1;
#if PPU_FM4
        if (item.sync_kind)
            ppu_fm_kind[item.sync_page] |= static_cast<unsigned char>(PPU_FM_K_READ | PPU_FM_K_SYNC);
#endif
    }
    if (item.route_page) ppu_fm_kind[item.route_page] |= item.route_bits;
    if (item.reserved) {
        const unsigned char bit = static_cast<unsigned char>(1u << ((item.reserved >> PPU_FM_COH_LINE_SHIFT) & 7));
        g_spu_coh_bitmap[item.reserved >> (PPU_FM_COH_LINE_SHIFT + 3)] |= bit;
    }
}

void unmark(const Case& item) {
    vm_read_sync_any = 0;
    if (item.sync_page) {
        vm_read_sync_pages[item.sync_page] = 0;
        ppu_fm_kind[item.sync_page] = default_kind(item.sync_page);
    }
#if PPU_FM3
    for (const AliasPage& entry : item.aliases) {
        sysmem_spu_alias_page[entry.page - (PPU_FM_ALIAS_LO >> PPU_FM_PAGE_SHIFT)] = PPU_FM_ALIAS_IDENTITY;
        ppu_fm_kind[entry.page] = default_kind(entry.page);
    }
#endif
    if (item.route_page) ppu_fm_kind[item.route_page] = default_kind(item.route_page);
    if (item.reserved) {
        const unsigned char bit = static_cast<unsigned char>(1u << ((item.reserved >> PPU_FM_COH_LINE_SHIFT) & 7));
        g_spu_coh_bitmap[item.reserved >> (PPU_FM_COH_LINE_SHIFT + 3)] &= static_cast<unsigned char>(~bit);
    }
}

using Segments = std::vector<std::pair<std::uint32_t, std::uint32_t>>;

// The calls of vm_cpu_read_sync that the paths before PPU_FM4 make for a
// native copy: one call per run of source pages with one page answer.
Segments expected_sync_calls(const Case& item) {
    Segments segments;
    const std::uint64_t end = static_cast<std::uint64_t>(item.src) + item.count;
    const std::uint64_t first = item.src >> PPU_FM_PAGE_SHIFT, last = (end - 1) >> PPU_FM_PAGE_SHIFT;
    for (std::uint64_t page = first; page <= last; ++page) {
        const std::uint64_t low = page == first ? item.src : page << PPU_FM_PAGE_SHIFT;
        const std::uint64_t high = page == last ? end : (page + 1) << PPU_FM_PAGE_SHIFT;
        const std::uint32_t host = translated(static_cast<std::uint32_t>(low));
        const std::uint32_t length = static_cast<std::uint32_t>(high - low);
        if (!segments.empty() && segments.back().first + segments.back().second == host)
            segments.back().second += length;
        else
            segments.push_back({host, length});
    }
    return segments;
}

Case alias_case(const char* name, std::uint32_t dst, std::uint32_t src, std::uint64_t count,
                bool native, Reason reason, std::vector<AliasPage> aliases) {
    Case item;
    item.name = name;
    item.dst = dst;
    item.src = src;
    item.count = count;
    item.native = native;
    item.reason = native ? Reason::None : reason;
    item.aliases = std::move(aliases);
    return item;
}

Case sync_case(const char* name, std::uint32_t dst, std::uint32_t src, std::uint64_t count,
               std::uint32_t page, bool kind, bool native, std::vector<AliasPage> aliases = {}) {
    Case item;
    item.name = name;
    item.dst = dst;
    item.src = src;
    item.count = count;
    item.native = native;
    item.reason = native ? Reason::None : Reason::SyncPage;
    item.aliases = std::move(aliases);
    item.sync_any = 1;
    item.sync_page = page;
    item.sync_kind = kind;
    return item;
}

constexpr unsigned char identity = PPU_FM_ALIAS_IDENTITY, alias = PPU_FM_ALIAS_ALIAS,
                      mixed = PPU_FM_ALIAS_MIXED;

// The cases of the route state that hold for the two functions.
std::vector<Case> route_cases() {
    std::vector<Case> cases = {
        // A range that wraps the 32-bit space.
        {"destination wraps", 0xFFFFFFF8, 0x11000, 16},
        {"source wraps", 0x11000, 0xFFFFFFF8, 16},
        {"destination wraps at the last address", 0xFFFFFFFF, 0x11000, 2},
        {"source wraps at the last address", 0x11000, 0xFFFFFFFF, 6},
        {"destination wraps, count 0x200", 0xFFFFFF00, 0x11000, 0x200},
        {"source wraps, count 0x200", 0x14000, 0xFFFFFF00, 0x200},
        {"destination wraps, count 0x10000", 0xFFFF0001, 0x11000, 0x10000},
        // A page with a route bit.
        {"route bit on the source page", 0x14000, 0x11000, 16, false, 0, 0, 0, 0, 0x11},
        {"route bit on the destination page", 0x14000, 0x11000, 16, false, 0, 0, 0, 0, 0x14},
        {"route bit on the last source page", 0x14000, 0x11FF0, 32, false, 0, 0, 0, 0, 0x12},
        {"route bit on the last destination page", 0x14FF0, 0x11000, 32, false, 0, 0, 0, 0, 0x15},
        {"route bit on a source page between", 0x14000, 0x11000, 0x2000, false, 0, 0, 0, 0, 0x12},
        {"route bit on a destination page between", 0x14000, 0x11000, 0x2000, false, 0, 0, 0, 0, 0x15},
        {"route bit on a page after the source range", 0x14000, 0x11000, 16, true, 0, 0, 0, 0, 0x12},
        {"route bit on a page after the destination range", 0x14FF0, 0x11000, 8, true, 0, 0, 0, 0, 0x15},
        // The diagnostic route.
        {"ppu_fm_slow set", 0x14000, 0x11000, 16, false, 1},
        {"ppu_fm_spin_det set", 0x14000, 0x11000, 16, false, 0, 1},
        // A count above 32 bits.
        {"count above 32 bits", 0x14000, 0x11000, 0x100000000ull + 5},
        // The bounds.
        {"destination ends above ppu_vm_size", 0x14FF0, 0x11000, 32, false, 0, 0, 0, 0x15000},
        {"source ends above ppu_vm_size", 0x11000, 0x11FF0, 32, false, 0, 0, 0, 0x12000},
        {"destination ends at ppu_vm_size", 0x14FE0, 0x11000, 32, true, 0, 0, 0, 0x15000},
        {"source ends at ppu_vm_size", 0x11000, 0x11FE0, 32, true, 0, 0, 0, 0x12000},
        // Bits above bit 31 of r3 and r4 are not part of the address.
        {"addresses with bits above 32", 0x14000, 0x11000, 16, true, 0, 0, 0, 0, 0, 0, true},
        // A reserved store line. Before PPU_FM4 the store of the lifted
        // function takes the other path for a reserved line of the destination.
        {"reserved store line at the destination", 0x14000, 0x11000, 16, PPU_FM4 != 0, 0, 0, 1, 0, 0, 0x14000},
        {"reserved store line at the end of the destination", 0x14078, 0x11000, 16, PPU_FM4 != 0, 0, 0, 1, 0, 0, 0x14080},
        {"reserved store line at the source", 0x14000, 0x11000, 16, true, 0, 0, 1, 0, 0, 0x11000},
        {"reserved store line, store not armed", 0x14000, 0x11000, 16, true, 0, 0, 0, 0, 0, 0x14000},
        // A count of zero copies no byte, so each route state leaves it native.
        {"zero count with ppu_fm_slow set", 0x14000, 0x11000, 0, true, 1},
        {"zero count with ppu_fm_spin_det set", 0x14000, 0x11000, 0, true, 0, 1},
        {"zero count with a route bit on the destination page", 0x14000, 0x11000, 0, true, 0, 0, 0, 0, 0x14},
        {"zero count with a reserved store line", 0x14000, 0x11000, 0, true, 0, 0, 1, 0, 0, 0x14000},
        {"zero count at the last address", 0xFFFFFFFF, 0x11000, 0, true},
        {"zero count on a MIXED page", 0x46000000, 0x11000, 0, true},
    };
    // An IDENTITY page of the window is a plain page for the two functions.
    cases.push_back(alias_case("IDENTITY page as destination", 0x45001000, 0x11000, 64, true,
                               Reason::None, {{0x45001, identity, true}}));
    cases.push_back(alias_case("IDENTITY page as source", 0x14000, 0x45001000, 64, true,
                               Reason::None, {{0x45001, identity, true}}));
    cases.push_back(alias_case("IDENTITY pages as source and as destination", 0x45004000, 0x45001000, 96,
                               true, Reason::None, {{0x45001, identity, true}, {0x45004, identity, true}}));
    cases.push_back(alias_case("destination crosses into the window at 0x45000000", 0x44FFFFF0, 0x11000, 32,
                               true, Reason::None, {{0x45000, identity, true}}));
    cases.push_back(alias_case("source crosses into the window at 0x45000000", 0x14000, 0x44FFFFF0, 32,
                               true, Reason::None, {{0x45000, identity, true}}));
    cases.push_back(alias_case("source leaves the window at 0x50000000", 0x14000, 0x4FFFFFF0, 32,
                               true, Reason::None, {{0x4FFFF, identity, true}}));
    cases.push_back(alias_case("destination leaves the window at 0x50000000", 0x4FFFFFF0, 0x11000, 32,
                               true, Reason::None, {{0x4FFFF, identity, true}}));
    // A MIXED page sends the call to the lifted function before any write.
    cases.push_back(alias_case("MIXED page as source", 0x14000, 0x45003000, 64, false, Reason::AliasMixed,
                               {{0x45003, mixed, true}}));
    cases.push_back(alias_case("MIXED page as destination", 0x45003000, 0x11000, 64, false, Reason::AliasMixed,
                               {{0x45003, mixed, true}}));
    cases.push_back(alias_case("MIXED page without a route bit as source", 0x14000, 0x45003000, 64, false,
                               Reason::AliasMixed, {{0x45003, mixed, false}}));
    cases.push_back(alias_case("source crosses IDENTITY into MIXED", 0x14000, 0x45001FF0, 32, false,
                               Reason::AliasMixed, {{0x45001, identity, true}, {0x45002, mixed, true}}));
    cases.push_back(alias_case("destination crosses IDENTITY into MIXED", 0x45001FF0, 0x11000, 32, false,
                               Reason::AliasMixed, {{0x45001, identity, true}, {0x45002, mixed, true}}));
    cases.push_back(alias_case("MIXED page behind the last byte of the source", 0x14000, 0x45002FF0, 32, false,
                               Reason::AliasMixed, {{0x45002, identity, true}, {0x45003, mixed, true}}));
    // A page of a read-sync range. PPU_FM4 refuses the range through the
    // page test. Before PPU_FM4 the copy calls vm_cpu_read_sync, as before.
    cases.push_back(sync_case("read-sync page of the source", 0x14000, 0x11000, 32, 0x11, false, PPU_FM4 == 0));
    cases.push_back(sync_case("read-sync page of the source with its route bit", 0x14000, 0x11000, 32, 0x11,
                              true, PPU_FM4 == 0));
    cases.push_back(sync_case("read-sync page of the destination", 0x14000, 0x11000, 32, 0x14, false, PPU_FM4 == 0));
    cases.push_back(sync_case("read-sync page of the last source page", 0x14000, 0x11FF0, 32, 0x12, true,
                              PPU_FM4 == 0));
    cases.push_back(sync_case("read-sync IDENTITY page of the window", 0x14000, 0x45001000, 32, 0x45001, true,
                              PPU_FM4 == 0, {{0x45001, identity, true}}));
    cases.push_back(sync_case("read-sync flag set, the page not marked", 0x14000, 0x11000, 32, 0x13, false, true));
    {
        Case item = sync_case("read-sync page marked, the flag zero", 0x14000, 0x11000, 32, 0x11, false, true);
        item.sync_any = 0;
        cases.push_back(item);
    }
    cases.push_back(sync_case("zero count on a read-sync page", 0x14000, 0x11000, 0, 0x11, true, true));
    return cases;
}

std::vector<Case> memcpy_cases() {
    std::vector<Case> cases = {
        // Overlap in both orders, inside one page and across a page boundary.
        {"overlap, destination above the source", 0x11018, 0x11010, 16},
        {"overlap, destination below the source", 0x11018, 0x11020, 16},
        {"overlap, destination one page above the source", 0x12000, 0x11FF0, 32},
        {"overlap, destination one page below the source", 0x11FF0, 0x12000, 32},
    };
    const std::vector<Case> shared = route_cases();
    cases.insert(cases.end(), shared.begin(), shared.end());
    // An ALIAS page is the host page of the EA minus PPU_FM_ALIAS_DELTA.
    cases.push_back(alias_case("ALIAS page as source", 0x14000, 0x45002000, 64, true, Reason::None,
                               {{0x45002, alias, true}}));
    cases.push_back(alias_case("ALIAS page as destination", 0x45002000, 0x11000, 64, true, Reason::None,
                               {{0x45002, alias, true}}));
    cases.push_back(alias_case("ALIAS pages as source and as destination", 0x45005000, 0x45002000, 96, true,
                               Reason::None, {{0x45002, alias, true}, {0x45005, alias, true}}));
    cases.push_back(alias_case("source crosses IDENTITY into ALIAS", 0x14000, 0x45001FF0, 64, true, Reason::None,
                               {{0x45001, identity, true}, {0x45002, alias, true}}));
    cases.push_back(alias_case("source crosses ALIAS into IDENTITY", 0x14000, 0x45002FF0, 64, true, Reason::None,
                               {{0x45002, alias, true}, {0x45003, identity, true}}));
    cases.push_back(alias_case("source crosses four page answers", 0x14000, 0x45001FF0, 0x2040, true,
                               Reason::None, {{0x45001, identity, true}, {0x45002, alias, true},
                                              {0x45003, identity, true}, {0x45004, alias, true}}));
    cases.push_back(alias_case("source enters the window onto an ALIAS page", 0x14000, 0x44FFFFF0, 32, true,
                               Reason::None, {{0x45000, alias, true}}));
    cases.push_back(alias_case("source leaves the window at 0x50000000 from an ALIAS page", 0x14000,
                               0x4FFFFFF0, 32, true, Reason::None, {{0x4FFFF, alias, true}}));
    // The store range of the lifted function must keep one page answer.
    cases.push_back(alias_case("destination crosses IDENTITY into ALIAS", 0x45001FF0, 0x11000, 64, false,
                               Reason::Other, {{0x45001, identity, true}, {0x45002, alias, true}}));
    cases.push_back(alias_case("destination crosses ALIAS into IDENTITY", 0x45002FF0, 0x11000, 64, false,
                               Reason::Other, {{0x45002, alias, true}, {0x45003, identity, true}}));
    cases.push_back(alias_case("destination enters the window onto an ALIAS page", 0x44FFFFF0, 0x11000, 32,
                               false, Reason::Other, {{0x45000, alias, true}}));
    cases.push_back(alias_case("destination leaves the window at 0x50000000 from an ALIAS page",
                               0x4FFFFFF0, 0x11000, 32, false, Reason::Other, {{0x4FFFF, alias, true}}));
    // A source segment and a destination segment that share a host byte.
    cases.push_back(alias_case("ALIAS source shares a host byte with the destination", 0x40002008, 0x45002000,
                               32, false, Reason::Other, {{0x45002, alias, true}}));
    cases.push_back(alias_case("ALIAS destination shares a host byte with the source", 0x45002000, 0x40002008,
                               32, false, Reason::Other, {{0x45002, alias, true}}));
    // A source that crosses IDENTITY into ALIAS overlaps an ALIAS destination
    // on the shared host page 0x40002000.
    cases.push_back(alias_case("virtual overlap whose ALIAS tail shares host bytes", 0x45002000, 0x45001F00,
                               0x200, false, Reason::Other,
                               {{0x45001, identity, true}, {0x45002, alias, true}}));
    // The tests of a plain page hold for the host page of an ALIAS page.
    {
        Case item = alias_case("host page of an ALIAS source inside ppu_vm_size", 0x14000, 0x45002000, 16, true,
                               Reason::None, {{0x45002, alias, true}});
        item.bound = 0x42000000u;
        cases.push_back(item);
    }
    {
        Case item = alias_case("host page of an ALIAS source ends above ppu_vm_size", 0x14000, 0x45002000, 16,
                               false, Reason::Other, {{0x45002, alias, true}});
        item.bound = 0x40002008u;
        cases.push_back(item);
    }
    {
        // PPU_FM4 tests the page byte of the host page. The paths before
        // PPU_FM4 read no page byte there.
        Case item = alias_case("route bit on the host page of an ALIAS source", 0x14000, 0x45002000, 16,
                               PPU_FM4 == 0, Reason::Other, {{0x45002, alias, true}});
        item.route_page = 0x40002u;
        item.route_bits = PPU_FM_K_READ;
        cases.push_back(item);
    }
    {
        // PPU_FM4 reads no page byte of a page of the window before PPU_FM4.
        Case item = alias_case("route bit on an IDENTITY page of the window", 0x14000, 0x45001000, 16,
                               PPU_FM4 == 0, Reason::Other, {{0x45001, identity, true}});
        item.route_page = 0x45001u;
        item.route_bits = PPU_FM_K_READ;
        cases.push_back(item);
    }
    {
        Case item = alias_case("route bit on an ALIAS page of the window", 0x14000, 0x45002000, 16,
                               PPU_FM4 == 0, Reason::Other, {{0x45002, alias, true}});
        item.route_page = 0x45002u;
        item.route_bits = static_cast<unsigned char>(PPU_FM_K_READ | PPU_FM_K_WRITE);
        cases.push_back(item);
    }
    {
        Case item = sync_case("read-sync page of the host page of an ALIAS source", 0x14000, 0x45002000, 32,
                              0x40002, false, PPU_FM4 == 0, {{0x45002, alias, true}});
        cases.push_back(item);
    }
    {
        // Before PPU_FM4 the store tests the reserved lines of the host page.
        Case item = alias_case("reserved store line on the host page of an ALIAS destination", 0x45002000,
                               0x11000, 16, PPU_FM4 != 0, Reason::Other, {{0x45002, alias, true}});
        item.armed = 1;
        item.reserved = 0x40002000u;
        cases.push_back(item);
    }
    {
        Case item = alias_case("reserved store line on the host page, store not armed", 0x45002000, 0x11000,
                               16, true, Reason::None, {{0x45002, alias, true}});
        item.reserved = 0x40002000u;
        cases.push_back(item);
    }
    // Each count with each alignment of the source and of the destination,
    // with the source below the destination and with the source above it.
    const std::uint64_t counts[] = {0, 1, 6, 7, 16, 100, 4097};
    for (std::uint64_t count : counts)
        for (int source_above = 0; source_above < 2; ++source_above)
            for (std::uint32_t a = 0; a < 8; ++a)
                for (std::uint32_t b = 0; b < 8; ++b)
                    cases.push_back({std::to_string(count) + " bytes, source +" + std::to_string(a) +
                                     ", destination +" + std::to_string(b) +
                                     (source_above ? ", source above" : ", source below"),
                                     (source_above ? 0x11000 : 0x14000) + b,
                                     (source_above ? 0x14000 : 0x11000) + a, count, true});
    return cases;
}

const std::uint64_t fw_counts[] = {0, 1, 15, 16, 17, 31, 32, 33, 63, 64, 65, 79, 255, 256};

std::vector<Case> fw_cases() {
    std::vector<Case> cases = {
        // A count of zero keeps each bit of r3.
        {"zero count with bits above 32", 0x14000, 0x11000, 0, true, 0, 0, 0, 0, 0, 0, true},
    };
    const std::vector<Case> shared = route_cases();
    cases.insert(cases.end(), shared.begin(), shared.end());
    // The lifted FwMemcpy reads no page answer. An ALIAS page is the lifted
    // function, and no byte is written before the call.
    cases.push_back(alias_case("FwMemcpy ALIAS page as source", 0x14000, 0x45002000, 64, false, Reason::Other,
                               {{0x45002, alias, true}}));
    cases.push_back(alias_case("FwMemcpy ALIAS page as destination", 0x45002000, 0x11000, 64, false,
                               Reason::Other, {{0x45002, alias, true}}));
    cases.push_back(alias_case("FwMemcpy source crosses IDENTITY into ALIAS", 0x14000, 0x45001FF0, 64, false,
                               Reason::Other, {{0x45001, identity, true}, {0x45002, alias, true}}));
    cases.push_back(alias_case("FwMemcpy destination crosses IDENTITY into ALIAS", 0x45001FF0, 0x11000, 64,
                               false, Reason::Other, {{0x45001, identity, true}, {0x45002, alias, true}}));
    cases.push_back(alias_case("FwMemcpy overlap on an IDENTITY page", 0x45001000, 0x45001010, 64, true,
                               Reason::None, {{0x45001, identity, true}}));
    cases.push_back(alias_case("FwMemcpy overlap that leaves the window at 0x50000000", 0x4FFFFFF0, 0x50000000,
                               64, true, Reason::None, {{0x4FFFF, identity, true}}));
    // Each count with each alignment of the source and of the destination.
    for (std::uint64_t count : fw_counts)
        for (std::uint32_t a = 0; a < 16; ++a)
            for (std::uint32_t b = 0; b < 16; ++b)
                cases.push_back({std::to_string(count) + " bytes, source +" + std::to_string(a) +
                                 ", destination +" + std::to_string(b),
                                 0x14000 + b, 0x11000 + a, count, true});
    // An overlap with the destination below the source. There the lifted
    // function gives the bytes of memmove. The distance is 1 to 80.
    const std::uint32_t distances[] = {1, 2, 3, 5, 7, 8, 9, 15, 16, 17, 24, 31, 32, 33, 47, 63, 64, 65, 80};
    for (std::uint64_t count : fw_counts)
        for (std::uint32_t distance : distances)
            for (std::uint32_t a = 0; a < 16; ++a)
                if (count > distance)
                    cases.push_back({std::to_string(count) + " bytes, source " + std::to_string(distance) +
                                     " bytes above the destination, destination +" + std::to_string(a),
                                     0x11000 + a, 0x11000 + a + distance, count, true});
    // The same address for the source and for the destination writes each
    // byte back.
    for (std::uint64_t count : fw_counts)
        cases.push_back({"same source and destination, " + std::to_string(count) + " bytes",
                         0x11000 + static_cast<std::uint32_t>(count % 16),
                         0x11000 + static_cast<std::uint32_t>(count % 16), count, true});
    return cases;
}

const Function FUNCTIONS[] = {{"memcpy", motorstorm_memcpy, model, memcpy_cases},
                              {"FwMemcpy", motorstorm_fw_memcpy, fw_model, fw_cases}};

// Runs one case. The model on the shadow world is the reference. Returns true
// when the route, the bytes, r3, the read sync, the accesses and the state
// of the entry agree.
bool run(const Case& item, bool native, const Function& function) {
    const std::uint64_t tag = item.upper ? 0x5678ull << 32 : 0;
    current_regions = touched(item);
    fill(current_regions);
    mark(item);
    calls = syncs = outside = 0;
    dirty = false;
    sync_calls.clear();
#if PPU_FM4
    // The counting stub accepts each call. run() refuses a native copy that
    // makes one.
    sync_allowed = true;
#else
    // The stub refuses a call of a case that must fall back: a wrong route
    // then stops before the copy writes outside the committed ranges.
    sync_allowed = native && item.count != 0;
#endif
    world = shadow_vm;
    const std::uint64_t expected_r3 = function.model(item.dst | tag, item.dst, item.src, item.count);
    const int expected_outside = outside;
    outside = 0;
    world = host_vm;
    ppu_context context{};
    context.gpr[3] = item.dst | tag;
    context.gpr[4] = item.src | tag;
    context.gpr[5] = item.count;
    bool threw = false;
    try {
        function.entry(&context);
    } catch (const std::exception& error) {
        threw = true;
        std::printf("FAIL %s %s: %s\n", function.name, item.name.c_str(), error.what());
    }
    const bool bytes = worlds_equal(current_regions);
    const bool route = calls == (native ? 0 : 1);
#if PPU_FM4
    const bool sync = syncs == 0;
#else
    const Segments expected_sync = native && item.count ? expected_sync_calls(item) : Segments{};
    const bool sync = sync_calls == expected_sync;
#endif
    const bool result = context.gpr[3] == expected_r3;
    const bool accesses = outside == expected_outside;
    const bool clean = !dirty;
    unmark(item);
    if (threw) return false;
    if (!(bytes && route && sync && result && accesses && clean)) {
        std::printf("FAIL %s %s: calls=%d syncs=%d r3=%016llx expected=%016llx "
                    "bytes=%s outside=%d clean=%d\n",
                    function.name, item.name.c_str(), calls, syncs,
                    static_cast<unsigned long long>(context.gpr[3]),
                    static_cast<unsigned long long>(expected_r3), bytes ? "same" : "different",
                    outside, clean ? 1 : 0);
        return false;
    }
    return true;
}
}

std::uint8_t* vm_base = nullptr;
std::uint32_t ppu_vm_size = 0;
volatile std::uint32_t ppu_fm_slow = 0, ppu_fm_spin_det = 0;
volatile int g_spu_coh_armed = 0;
unsigned char ppu_fm_kind[PPU_FM_PAGES];
unsigned char g_spu_coh_bitmap[PPU_FM_COH_BITMAP_BYTES];
#if PPU_FM3
volatile unsigned char sysmem_spu_alias_page[PPU_FM_ALIAS_PAGES];
#endif
volatile std::uint32_t vm_read_sync_any = 0;
volatile unsigned char vm_read_sync_pages[1u << 20];

void vm_cpu_read_sync(std::uint32_t address, std::uint32_t bytes) {
    if (!sync_allowed) throw std::runtime_error("native route for a case that must fall back");
    ++syncs;
    sync_calls.push_back({address, bytes});
}

int spu_coh_bitmap_test(std::uint32_t address) {
    const std::uint32_t line = address >> PPU_FM_COH_LINE_SHIFT;
    return (g_spu_coh_bitmap[line >> 3] >> (line & 7)) & 1;
}

// The lifted functions. Each one counts its call and proves that the entry
// wrote no byte before the call.
void game_original_memcpy(ppu_context* context) {
    ++calls;
    if (world == host_vm && !host_is_untouched(current_regions)) dirty = true;
    context->gpr[3] = model(context->gpr[3], static_cast<std::uint32_t>(context->gpr[3]),
                            static_cast<std::uint32_t>(context->gpr[4]), context->gpr[5]);
}

void game_original_fw_memcpy(ppu_context* context) {
    ++calls;
    if (world == host_vm && !host_is_untouched(current_regions)) dirty = true;
    context->gpr[3] = fw_model(context->gpr[3], static_cast<std::uint32_t>(context->gpr[3]),
                               static_cast<std::uint32_t>(context->gpr[4]), context->gpr[5]);
}

int main(int argc, char** argv) {
#ifdef _WIN32
    // A wrong access stops the process with its exit code and no dialog.
    SetErrorMode(SEM_FAILCRITICALERRORS | SEM_NOGPFAULTERRORBOX | SEM_NOOPENFILEERRORBOX);
#endif
    const std::string mode = argc > 1 ? argv[1] : "";
    host_vm = allocate();
    shadow_vm = allocate();
    vm_base = host_vm;
#if !PPU_FM4 && PPU_FM3
    // ppu_fm_arm flags each page of the window before PPU_FM4.
    for (std::uint32_t page = PPU_FM_ALIAS_LO >> PPU_FM_PAGE_SHIFT;
         page < PPU_FM_ALIAS_HI >> PPU_FM_PAGE_SHIFT; ++page)
        ppu_fm_kind[page] = static_cast<unsigned char>(PPU_FM_K_READ | PPU_FM_K_WRITE);
#endif
    std::uint32_t x = 0x87654321u;
    for (unsigned i = 0; i < region_count; ++i) {
        patterns[i].resize(REGIONS[i].hi - REGIONS[i].lo);
        for (std::uint8_t& byte : patterns[i]) {
            x = x * 1664525u + 1013904223u;
            byte = static_cast<std::uint8_t>(x >> 24);
        }
    }

    if (mode == "switch") {
        ppu_context context{};
        context.gpr[3] = 0x14000;
        context.gpr[4] = 0x11000;
        context.gpr[5] = 16;
        sync_allowed = true;
        try {
            motorstorm_memcpy(&context);
        } catch (const std::exception& error) {
            std::printf("message=%s\n", error.what());
            return 0;
        }
        std::printf("message=none calls=%d\n", calls);
        return 0;
    }
    if (mode == "period") {
        ppu_context context{};
        context.gpr[3] = 0x14000;
        context.gpr[4] = 0x11000;
        for (std::uint64_t i = 0; i < (1ull << 20) + 2; ++i) motorstorm_memcpy(&context);
        return 0;
    }
    if (mode != "native" && mode != "reference") {
        std::printf("usage: %s native|reference|switch|period\n", argv[0]);
        return 2;
    }
    int natives = 0, references = 0, alias_mixed = 0, sync_page = 0, eligible = 0, failures = 0;
    for (const Function& function : FUNCTIONS)
        for (const Case& item : function.cases()) {
            const bool native = mode == "native" && item.native;
            // With the switch off the entry reads no page, so it counts no reason.
            const bool refused = mode == "native" && !item.native;
            natives += native;
            references += !native;
            alias_mixed += refused && item.reason == Reason::AliasMixed;
            sync_page += refused && item.reason == Reason::SyncPage;
            eligible += item.native;
            failures += !run(item, native, function);
        }
    std::printf("native=%d reference=%d alias_mixed=%d sync_page=%d eligible=%d failed=%d\n",
                natives, references, alias_mixed, sync_page, eligible, failures);
    return failures != 0;
}
