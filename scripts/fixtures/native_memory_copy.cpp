// Authored model of the lifted memcpy 0xC1F8F8, of the lifted FwMemcpy
// 0xC7C724, and a small host world. The file contains no guest code.
// scripts/check_native_memory_copy.py compiles it with
// src/motorstorm/memory_copy.cpp.
//
// argv[1] selects the expected route of each case:
//   native     a case with a plain range uses the native entry. The other
//              cases call the model.
//   reference  each case calls the model (MS_NATIVE_MEMORY_COPY=0).
//   switch     one call inside a try block. The program prints the message
//              of the exception.
//   period     4194306 native copies of 0 bytes. With the profile on, the
//              count writes two report lines and the exit one more.
#include "native_memory_copy_api.h"
#include <cstdio>
#include <cstring>
#include <exception>
#include <stdexcept>
#include <string>
#include <vector>

void motorstorm_memcpy(ppu_context*);
void motorstorm_fw_memcpy(ppu_context*);

namespace {
constexpr std::uint32_t window = 0x10000, window_end = 0x18000;  // the guest range the model maps
constexpr std::uint32_t guard_end = 0x20000;                     // end of the bytes below vm_base
std::uint8_t host[guard_end], shadow[guard_end], pattern[window_end - window];
std::uint8_t* world = host;  // the bytes of the model: host or shadow
int calls;                   // calls of the model, one for each call of the lifted function
int syncs;                   // calls of vm_cpu_read_sync
bool sync_allowed = false;   // the next copy may call vm_cpu_read_sync
int outside;                 // accesses of the model outside the window
std::uint32_t sync_address, sync_bytes;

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
};

// One lifted function: the native entry, the model of the lifted function and
// the table of its cases. The model copies on the shadow bytes. It returns the
// value of r3 after the call. Its first argument is the value of r3 before.
struct Function {
    const char* name;
    void (*entry)(ppu_context*);
    std::uint64_t (*model)(std::uint64_t r3, std::uint32_t dst, std::uint32_t src, std::uint64_t count);
    std::vector<Case> (*cases)();
};
}

std::uint8_t* vm_base = host;
std::uint32_t ppu_vm_size = 0;
volatile std::uint32_t ppu_fm_slow = 0, ppu_fm_spin_det = 0;
volatile int g_spu_coh_armed = 0;
unsigned char ppu_fm_kind[PPU_FM_PAGES];
unsigned char g_spu_coh_bitmap[PPU_FM_COH_BITMAP_BYTES];

void vm_cpu_read_sync(std::uint32_t address, std::uint32_t bytes) {
    // The adapter admits a case that must fall back (a mutant). The throw
    // stops the case before the copy writes outside the world.
    if (!sync_allowed) throw std::runtime_error("native route for a case that must fall back");
    ++syncs;
    sync_address = address;
    sync_bytes = bytes;
}

// The same bits as the function of the fast memory API.
int spu_coh_bitmap_test(std::uint32_t address) {
    const std::uint32_t line = address >> PPU_FM_COH_LINE_SHIFT;
    return (g_spu_coh_bitmap[line >> 3] >> (line & 7)) & 1;
}

namespace {
bool mapped(std::uint32_t address) { return address >= window && address < window_end; }

std::uint8_t read(std::uint32_t address) {
    if (!mapped(address)) {
        ++outside;
        return 0xA5;
    }
    return world[address];
}

void write(std::uint32_t address, std::uint8_t value) {
    if (mapped(address)) world[address] = value;
    else ++outside;
}

// The bytes a case copies: the count, or the window for a count above it.
// The game does not make that call.
std::uint64_t bytes_of(std::uint64_t count) { return count < window ? count : window; }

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

// The model of the lifted FwMemcpy 0xC7C724. It copies the bytes forward,
// like memcpy. For a count of zero it writes no byte and r3 keeps its input
// value. For a count of 1 or more, r3 is the low 32 bits of dst + (count &
// ~15). The table holds an overlap only with the destination below the
// source. There the lifted function gives the bytes of memmove.
std::uint64_t fw_model(std::uint64_t r3, std::uint32_t dst, std::uint32_t src, std::uint64_t count) {
    const std::uint64_t bytes = bytes_of(count);
    for (std::uint64_t i = 0; i < bytes; ++i)
        write(static_cast<std::uint32_t>(dst + i), read(static_cast<std::uint32_t>(src + i)));
    return count ? static_cast<std::uint32_t>(dst + (count & ~15ull)) : r3;
}

void mark(const Case& item) {
    ppu_fm_slow = item.slow;
    ppu_fm_spin_det = item.spin;
    g_spu_coh_armed = static_cast<int>(item.armed);
    ppu_vm_size = item.bound;
    if (item.route_page) ppu_fm_kind[item.route_page] = 1;
    if (item.reserved) {
        const unsigned char bit = static_cast<unsigned char>(1u << ((item.reserved >> PPU_FM_COH_LINE_SHIFT) & 7));
        g_spu_coh_bitmap[item.reserved >> (PPU_FM_COH_LINE_SHIFT + 3)] |= bit;
    }
}

void unmark(const Case& item) {
    if (item.route_page) ppu_fm_kind[item.route_page] = 0;
    if (item.reserved) {
        const unsigned char bit = static_cast<unsigned char>(1u << ((item.reserved >> PPU_FM_COH_LINE_SHIFT) & 7));
        g_spu_coh_bitmap[item.reserved >> (PPU_FM_COH_LINE_SHIFT + 3)] &= static_cast<unsigned char>(~bit);
    }
}

// The window starts each case with the same bytes in both worlds: a different
// byte at each address.
void fill() {
    std::memcpy(host + window, pattern, sizeof(pattern));
    std::memcpy(shadow + window, pattern, sizeof(pattern));
}

// The cases of the route state. Each one holds for the two functions.
std::vector<Case> route_cases() {
    return {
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
        // The bounds and the alias window.
        {"destination ends above ppu_vm_size", 0x14FF0, 0x11000, 32, false, 0, 0, 0, 0x15000},
        {"source ends above ppu_vm_size", 0x11000, 0x11FF0, 32, false, 0, 0, 0, 0x12000},
        {"destination ends at ppu_vm_size", 0x14FE0, 0x11000, 32, true, 0, 0, 0, 0x15000},
        {"source ends at ppu_vm_size", 0x11000, 0x11FE0, 32, true, 0, 0, 0, 0x12000},
        {"destination crosses into the alias window", 0x44FFFFF8, 0x11000, 16},
        {"source crosses into the alias window", 0x14000, 0x44FFFFF8, 16},
        {"destination is inside the alias window", 0x46000000, 0x11000, 16},
        {"source is inside the alias window", 0x14000, 0x46000000, 16},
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
        {"zero count inside the alias window", 0x46000000, 0x11000, 0, true},
    };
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

// Runs one case. The model on the shadow bytes is the reference. Returns true
// when the route, the bytes, r3, the read sync and the accesses agree.
bool run(const Case& item, bool native, const Function& function) {
    const std::uint64_t tag = item.upper ? 0x5678ull << 32 : 0;
    fill();
    mark(item);
    calls = syncs = outside = 0;
    sync_allowed = native && item.count != 0;
    world = shadow;
    const std::uint64_t expected_r3 = function.model(item.dst | tag, item.dst, item.src, item.count);
    const int expected_outside = outside;
    outside = 0;
    world = host;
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
    const bool bytes = std::memcmp(host + window, shadow + window, window_end - window) == 0;
    const bool route = calls == (native ? 0 : 1);
    const bool sync = syncs == (native && item.count ? 1 : 0) &&
        (!syncs || (sync_address == item.src && sync_bytes == static_cast<std::uint32_t>(item.count)));
    const bool result = context.gpr[3] == expected_r3;
    const bool accesses = outside == expected_outside;
    unmark(item);
    if (threw) return false;
    if (!(bytes && route && sync && result && accesses)) {
        std::printf("FAIL %s %s: calls=%d syncs=%d sync=%08x+%u r3=%016llx expected=%016llx "
                    "bytes=%s outside=%d\n",
                    function.name, item.name.c_str(), calls, syncs, sync_address, sync_bytes,
                    static_cast<unsigned long long>(context.gpr[3]),
                    static_cast<unsigned long long>(expected_r3), bytes ? "same" : "different", outside);
        return false;
    }
    return true;
}
}

// Stand-in for the lifted memcpy 0xC1F8F8.
void game_original_memcpy(ppu_context* context) {
    ++calls;
    context->gpr[3] = model(context->gpr[3], static_cast<std::uint32_t>(context->gpr[3]),
                            static_cast<std::uint32_t>(context->gpr[4]), context->gpr[5]);
}

// Stand-in for the lifted FwMemcpy 0xC7C724.
void game_original_fw_memcpy(ppu_context* context) {
    ++calls;
    context->gpr[3] = fw_model(context->gpr[3], static_cast<std::uint32_t>(context->gpr[3]),
                               static_cast<std::uint32_t>(context->gpr[4]), context->gpr[5]);
}

int main(int argc, char** argv) {
    const std::string mode = argc > 1 ? argv[1] : "";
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
        for (std::uint64_t i = 0; i < 4194306; ++i) motorstorm_memcpy(&context);
        return 0;
    }
    if (mode != "native" && mode != "reference") {
        std::printf("usage: %s native|reference|switch|period\n", argv[0]);
        return 2;
    }
    // The guard regions keep the first pattern. No case may write there.
    std::uint32_t x = 0x87654321u;
    for (std::uint32_t address = 0; address < guard_end; ++address) {
        x = x * 1664525u + 1013904223u;
        shadow[address] = host[address] = static_cast<std::uint8_t>(x >> 24);
    }
    std::memcpy(pattern, host + window, sizeof(pattern));
    int natives = 0, references = 0, eligible = 0, failures = 0;
    for (const Function& function : FUNCTIONS)
        for (const Case& item : function.cases()) {
            const bool native = mode == "native" && item.native;
            natives += native;
            references += !native;
            eligible += item.native;
            failures += !run(item, native, function);
        }
    const bool guard = std::memcmp(host, shadow, window) == 0 &&
        std::memcmp(host + window_end, shadow + window_end, guard_end - window_end) == 0;
    if (!guard) {
        std::printf("FAIL guard: a case wrote below the window or above it\n");
        ++failures;
    }
    std::printf("native=%d reference=%d eligible=%d failed=%d\n", natives, references, eligible, failures);
    return failures != 0;
}
