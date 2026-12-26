// Differential and contract fixture for src/motorstorm/bind_auto.cpp.
// The file contains no guest code. scripts/check_native_bind_auto.py compiles
// it with src/motorstorm/bind_auto.cpp and, when a lifted tree is present,
// with the nine extracted lifted bodies in a temporary unit
// (MOTORSTORM_BIND_AUTO_HAS_LIFTED=1).
//
// argv[1] selects the run mode:
//   compare           lifted original vs native_bind_auto on every case
//                     (requires MOTORSTORM_BIND_AUTO_HAS_LIFTED=1).
//   shadow            runs every case in MS_NATIVE_BIND_AUTO=shadow and checks
//                     the output against lifted (HAS_LIFTED=1).
//   shadow-no-lifted  checks shadow abort-and-rerun and mismatch detection
//                     when HAS_LIFTED=0.
//   digest            runs every case through native_bind_auto and prints a
//                     JSON object of per-case hashes and lean-gate counts.
//   off               runs four calls in MS_NATIVE_BIND_AUTO=off and verifies
//                     every call reaches game_original_bind_auto.
//   counters          runs eight calls in MS_NATIVE_BIND_AUTO=native.
//   switch            one call inside try/catch; prints the exception text.
//   time              runs the largest case 3 warm-up + 20 timed reps on both
//                     lifted and native paths with steady_clock (HAS_LIFTED=1).
#define PPU_FASTMEM_NO_RENAME
#include "native_bind_auto_api.h"

#include <algorithm>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <exception>
#include <functional>
#include <iterator>
#include <stdexcept>
#include <string>
#include <vector>

#ifndef MOTORSTORM_BIND_AUTO_HAS_LIFTED
#define MOTORSTORM_BIND_AUTO_HAS_LIFTED 0
#endif

namespace {

constexpr std::uint32_t MEM_SIZE   = 0x00400000u;  // 4 MiB guest window
constexpr std::uint32_t TOC_BASE   = 0x00100000u;
constexpr std::uint32_t STR_FILE   = 0x00110000u;
constexpr std::uint32_t STR_UNK    = 0x00110040u;
constexpr std::uint32_t VEC_CONST  = 0x00110100u;  // 7 * 16 bytes
constexpr std::uint32_t JTABLE     = 0x00110200u;  // 13 * 4 bytes
constexpr std::uint32_t GAME_TIME  = 0x00110300u;
constexpr std::uint32_t CMD_CTX    = 0x00200000u;
constexpr std::uint32_t TECH_BASE  = 0x00201000u;
constexpr std::uint32_t STATE_BASE = 0x00202000u;
constexpr std::uint32_t CAM_BASE   = 0x00203000u;
constexpr std::uint32_t LIST_BASE  = 0x00204000u;
constexpr std::uint32_t VS_SHADER  = 0x00205000u;
constexpr std::uint32_t FS_SHADER  = 0x00206000u;
constexpr std::uint32_t FS_IMAGE   = 0x00207000u;
constexpr std::uint32_t CMD_BUF    = 0x00300000u;
constexpr std::uint32_t STACK_TOP  = 0x003FF000u;
constexpr std::uint32_t FAR_LIST   = 0x00280000u;  // a long element list: 1000 * 0x24 bytes

// The 13 ELF jump-table targets at 0x007BC0A0 (kinds 0..12).
constexpr std::uint32_t REAL_TARGETS[13] = {
    0x007BC0F8u, 0x007BC12Cu, 0x007BC148u, 0x007BC168u,
    0x007BC0D4u, 0x007BC184u, 0x007BC284u, 0x007BC380u,
    0x007BC49Cu, 0x007BC4B8u, 0x007BC0F8u, 0x007BC4D8u,
    0x007BC518u,
};

alignas(16) std::uint8_t g_mem[MEM_SIZE];
alignas(16) std::uint8_t g_lifted_mem[MEM_SIZE];

struct Event {
    int id;
    std::uint64_t args[8];
    int n;
    std::uint32_t words[16];
    int nw;
    /* FNV-1a of the guest stack bytes that the lifted code wrote for the
     * active frames when the call-out happened. 0 for internal events. */
    std::uint64_t stack;
};

bool g_trace_enabled = true;
bool g_internal_trace = true;
std::vector<Event> g_trace;
std::uint64_t g_fr[4] = {};  // vm_read8, 16, 32, 64
std::uint64_t g_fw[4] = {};  // vm_write8, 16, 32, 64
std::uint64_t g_sync[4] = {};  // vm_read_sync_dispatch of 1, 2, 4, 8 bytes
std::uint64_t g_coh = 0;       // spu_coh_notify_write
std::uint64_t g_original_calls = 0;
std::uint32_t g_reserve_rc = 0;

void reset_counters() {
    g_trace.clear();
    std::memset(g_fr, 0, sizeof(g_fr));
    std::memset(g_fw, 0, sizeof(g_fw));
    std::memset(g_sync, 0, sizeof(g_sync));
    g_coh = 0;
    g_original_calls = 0;
}

/* The counters of one run and the index of each group in the array. */
constexpr int kCounts = 13;
constexpr int kFamilyRead = 0;    /* 4 slots: vm_read8, 16, 32, 64 */
constexpr int kFamilyWrite = 4;   /* 4 slots: vm_write8, 16, 32, 64 */
constexpr int kCoherence = 8;     /* 1 slot: spu_coh_notify_write */
constexpr int kReadSync = 9;      /* 4 slots: vm_read_sync_dispatch of 1, 2, 4, 8 bytes */

void take_counts(std::uint64_t out[kCounts]) {
    for (int i = 0; i < 4; ++i) out[kFamilyRead + i] = g_fr[i];
    for (int i = 0; i < 4; ++i) out[kFamilyWrite + i] = g_fw[i];
    out[kCoherence] = g_coh;
    for (int i = 0; i < 4; ++i) out[kReadSync + i] = g_sync[i];
}

/* Text of the counters: "fr=.. fw=.. coh=.. sync=.." */
std::string counts_text(const std::uint64_t c[kCounts]) {
    char buf[160];
    std::snprintf(buf, sizeof(buf), "fr=%llu,%llu,%llu,%llu fw=%llu,%llu,%llu,%llu coh=%llu sync=%llu,%llu,%llu,%llu",
                  (unsigned long long)c[0], (unsigned long long)c[1], (unsigned long long)c[2], (unsigned long long)c[3],
                  (unsigned long long)c[4], (unsigned long long)c[5], (unsigned long long)c[6], (unsigned long long)c[7],
                  (unsigned long long)c[kCoherence],
                  (unsigned long long)c[kReadSync], (unsigned long long)c[kReadSync + 1],
                  (unsigned long long)c[kReadSync + 2], (unsigned long long)c[kReadSync + 3]);
    return std::string(buf);
}

/* The route counters of the native run against the ones of the lifted run. */
bool compare_route_counts(const char* config, const std::uint64_t (&l)[kCounts],
                          const std::uint64_t (&n)[kCounts], std::string& diff) {
    const auto fail = [&]() {
        diff = " counts lifted[" + counts_text(l) + "] native[" + counts_text(n) + "]";
        return false;
    };
    // plain and routed must never hit vm_read*/vm_write*, sync or coh.
    if (std::strcmp(config, "plain") == 0 || std::strcmp(config, "routed") == 0) {
        for (int i = 0; i < kCounts; ++i)
            if (n[i] != 0) return fail();
        return true;
    }
    // family: native must route reads through vm_read* whenever lifted did,
    // and never trigger sync or coh.
    if (std::strcmp(config, "family") == 0) {
        std::uint64_t lifted_reads = 0, native_reads = 0;
        for (int w = 0; w < 4; ++w) {
            lifted_reads += l[kFamilyRead + w];
            native_reads += n[kFamilyRead + w];
        }
        if ((lifted_reads > 0 && native_reads == 0) || n[kCoherence]) return fail();
        for (int w = 0; w < 4; ++w)
            if (n[kReadSync + w]) return fail();
        return true;
    }
    // sync marks only live non-stack data pages: every width hit by lifted
    // must also be hit by native, and native must hit no width that lifted
    // did not.
    if (std::strcmp(config, "sync") == 0) {
        for (int w = 0; w < 4; ++w)
            if ((l[kReadSync + w] > 0) != (n[kReadSync + w] > 0)) return fail();
        return true;
    }
    // coh marks only CMD_BUF: every command-buffer write must trigger
    // spu_coh_notify_write the exact same number of times.
    if (n[kCoherence] != l[kCoherence]) return fail();
    return true;
}

/* Mode "route_selftest": compare_route_counts on authored counter arrays.
 * The comparator must accept equal counters. It must reject one dropped
 * dispatch of each sync width (also the 8-byte width) and one dropped
 * coherence notice when all other slots are equal. */
int run_route_selftest() {
    int cases = 0;
    int bad = 0;
    std::string diff;
    const auto expect = [&](bool ok, const char* what) {
        ++cases;
        if (!ok) {
            ++bad;
            std::printf("DIFF route_selftest case=%s%s\n", what, diff.c_str());
        }
        diff.clear();
    };
    const auto text = [](char (&what)[80], const char* format, int value) {
        std::snprintf(what, 80, format, value);
    };
    std::uint64_t lifted[kCounts] = {};
    std::uint64_t native_counts[kCounts] = {};
    // take_counts: each counter lands in its named slot.
    reset_counters();
    g_fr[1] = 2;
    g_fw[3] = 3;
    g_coh = 4;
    g_sync[3] = 5;
    std::memset(lifted, 0, sizeof(lifted));
    take_counts(lifted);
    for (int slot = 0; slot < kCounts; ++slot) {
        std::uint64_t expected = 0;
        if (slot == kFamilyRead + 1) expected = 2;
        if (slot == kFamilyWrite + 3) expected = 3;
        if (slot == kCoherence) expected = 4;
        if (slot == kReadSync + 3) expected = 5;
        char what[80];
        text(what, "take_counts slot %d", slot);
        expect(lifted[slot] == expected, what);
    }
    reset_counters();
    const auto fill = [](std::uint64_t (&c)[kCounts], std::uint64_t coherence, std::uint64_t sync) {
        for (int w = 0; w < 4; ++w) {
            c[kFamilyRead + w] = 10 + w;
            c[kFamilyWrite + w] = 20 + w;
            c[kReadSync + w] = sync;
        }
        c[kCoherence] = coherence;
    };
    // Equal counters pass in the configurations that count routes.
    fill(lifted, 7, 3);
    std::memcpy(native_counts, lifted, sizeof(lifted));
    for (const char* config : {"sync", "coh"})
        expect(compare_route_counts(config, lifted, native_counts, diff) && diff.empty(), "equal counters");
    fill(lifted, 0, 0);
    fill(native_counts, 0, 0);
    expect(compare_route_counts("family", lifted, native_counts, diff) && diff.empty(), "equal counters");
    // One dropped sync width at a time, also when only lifted lacks it.
    fill(lifted, 7, 3);
    for (int w = 0; w < 4; ++w) {
        char what[80];
        std::memcpy(native_counts, lifted, sizeof(lifted));
        native_counts[kReadSync + w] = 0;
        text(what, "native drops the %d-byte read sync", 1 << w);
        expect(!compare_route_counts("sync", lifted, native_counts, diff), what);
        native_counts[kReadSync + w] = 3;
        lifted[kReadSync + w] = 0;
        text(what, "lifted drops the %d-byte read sync", 1 << w);
        expect(!compare_route_counts("sync", lifted, native_counts, diff), what);
        lifted[kReadSync + w] = 3;
    }
    // The coherence count must be exact.
    std::memcpy(native_counts, lifted, sizeof(lifted));
    --native_counts[kCoherence];
    expect(!compare_route_counts("coh", lifted, native_counts, diff), "native drops a coherence notice");
    native_counts[kCoherence] += 2;
    expect(!compare_route_counts("coh", lifted, native_counts, diff), "native adds a coherence notice");
    // plain and routed: each route counter of the native run is a diff.
    for (int slot = 0; slot < kCounts; ++slot) {
        std::memset(native_counts, 0, sizeof(native_counts));
        native_counts[slot] = 1;
        char what[80];
        text(what, "native counts slot %d in plain or routed", slot);
        expect(!compare_route_counts("plain", lifted, native_counts, diff), what);
        expect(!compare_route_counts("routed", lifted, native_counts, diff), what);
    }
    std::memset(lifted, 0, sizeof(lifted));
    std::memcpy(native_counts, lifted, sizeof(lifted));
    expect(compare_route_counts("plain", lifted, native_counts, diff) && diff.empty(), "plain without routes");
    expect(compare_route_counts("routed", lifted, native_counts, diff) && diff.empty(), "routed without routes");
    // family: a coherence notice or a sync dispatch of the native run is a diff.
    for (int w = 0; w < 4; ++w) lifted[kFamilyRead + w] = 5;
    for (int slot : {kCoherence, kReadSync, kReadSync + 1, kReadSync + 2, kReadSync + 3}) {
        std::memcpy(native_counts, lifted, sizeof(lifted));
        native_counts[slot] = 1;
        char what[80];
        text(what, "native counts slot %d in family", slot);
        expect(!compare_route_counts("family", lifted, native_counts, diff), what);
    }
    std::memcpy(native_counts, lifted, sizeof(lifted));
    for (int w = 0; w < 4; ++w) native_counts[kFamilyRead + w] = 0;
    expect(!compare_route_counts("family", lifted, native_counts, diff), "native skips the read family");
    std::printf("route_selftest cases=%d diffs=%d\n", cases, bad);
    return bad ? 1 : 0;
}

std::uint8_t rd8(const std::uint8_t* m, std::uint32_t a) { return a < MEM_SIZE ? m[a] : 0; }
std::uint16_t rd16(const std::uint8_t* m, std::uint32_t a) {
    if (a + 2 > MEM_SIZE) return 0;
    return static_cast<std::uint16_t>((m[a] << 8) | m[a + 1]);
}
std::uint32_t rd32(const std::uint8_t* m, std::uint32_t a) {
    if (a + 4 > MEM_SIZE) return 0;
    return (static_cast<std::uint32_t>(m[a]) << 24) |
           (static_cast<std::uint32_t>(m[a + 1]) << 16) |
           (static_cast<std::uint32_t>(m[a + 2]) << 8) |
           static_cast<std::uint32_t>(m[a + 3]);
}
std::uint64_t rd64(const std::uint8_t* m, std::uint32_t a) {
    return (static_cast<std::uint64_t>(rd32(m, a)) << 32) | rd32(m, a + 4);
}

void wr8(std::uint8_t* m, std::uint32_t a, std::uint8_t v) { if (a < MEM_SIZE) m[a] = v; }
void wr16(std::uint8_t* m, std::uint32_t a, std::uint16_t v) {
    if (a + 2 > MEM_SIZE) return;
    m[a] = static_cast<std::uint8_t>(v >> 8);
    m[a + 1] = static_cast<std::uint8_t>(v);
}
void wr32(std::uint8_t* m, std::uint32_t a, std::uint32_t v) {
    if (a + 4 > MEM_SIZE) return;
    m[a] = static_cast<std::uint8_t>(v >> 24);
    m[a + 1] = static_cast<std::uint8_t>(v >> 16);
    m[a + 2] = static_cast<std::uint8_t>(v >> 8);
    m[a + 3] = static_cast<std::uint8_t>(v);
}
void wr64(std::uint8_t* m, std::uint32_t a, std::uint64_t v) {
    wr32(m, a, static_cast<std::uint32_t>(v >> 32));
    wr32(m, a + 4, static_cast<std::uint32_t>(v));
}
void wrf(std::uint8_t* m, std::uint32_t a, float v) {
    std::uint32_t b;
    std::memcpy(&b, &v, 4);
    wr32(m, a, b);
}

/* The guest stack at a call-out. Lifted writes only the linkage, the saved
 * registers, and the live data of each active frame. Bytes between those
 * slots are not written and are skipped. The decoder starts at the stack
 * pointer of the callee and follows the back chain to STACK_TOP. The return
 * address names the lifted function of each frame. When the chain is not a
 * lifted chain, the hash covers the raw bytes up to STACK_TOP, so a wrong
 * chain of the native code changes the hash. */
enum FrameKind { F_NONE, F_BIND_AUTO, F_SET_VECTOR, F_SET_MATRIX, F_SET_PARAMETER, F_RESERVE_RETRY, F_SET_FRAGMENT };
struct FrameSlot {
    std::uint32_t offset;
    std::uint32_t size;
};
struct FrameLayout {
    FrameKind kind;
    std::uint32_t size;
    std::uint32_t lr_offset;
    const FrameSlot* slots;
    std::uint32_t slot_count;
};
#define SLOT_COUNT(a) (static_cast<std::uint32_t>(sizeof(a) / sizeof((a)[0])))
constexpr FrameSlot kBindAutoSlots[] = {{0x00, 8}, {0x98, 8}, {0xA0, 8}, {0xA8, 8}, {0xC0, 8}};
constexpr FrameSlot kBindAutoKind11Slots[] = {{0x70, 4}, {0x80, 8}};
constexpr FrameSlot kSetVectorSlots[] = {{0x00, 8}, {0x90, 8}};
constexpr FrameSlot kSetMatrixSlots[] = {{0x00, 8}, {0xC0, 16}, {0xF0, 8}};
constexpr FrameSlot kSetParameterSlots[] = {
    {0x00, 8}, {0x70, 4}, {0x74, 4}, {0x78, 4}, {0x88, 8}, {0x90, 8}, {0x98, 8}, {0xA8, 4}, {0xB0, 8},
};
/* The unit 003 TOC slot of the SetParameter frame. The import veneers
 * func_007B86AC and func_007B869C write it before the constant upload
 * [006:497419, 497360]. The reporter path of a matrix has no veneer, so the
 * slot is hashed at events 6, 7 and 8 only. */
constexpr FrameSlot kSetParameterTocSlots[] = {{0x28, 8}};
constexpr FrameSlot kReserveRetrySlots[] = {{0x00, 8}, {0x60, 8}, {0x68, 8}, {0x70, 8}, {0x78, 8}, {0x90, 8}};
constexpr FrameSlot kSetFragmentSlots[] = {{0x00, 8}, {0x78, 0x58}, {0xE0, 8}};  /* r21..r31 at +0x78..+0xC8 */

/* The return address inside the function that owns the frame. */
FrameKind frame_of_return(std::uint64_t lr) {
    switch (lr) {
    case 0x007BC0F4u: case 0x007BC140u: case 0x007BC160u: case 0x007BC17Cu:
    case 0x007BC4B0u: case 0x007BC4D0u: case 0x007BC510u: case 0x007BC530u:
        return F_BIND_AUTO;          /* calls from func_007BC040 */
    case 0x007BB7CCu: case 0x007BB8FCu:
        return F_SET_VECTOR;         /* calls from func_007BB774 */
    case 0x007BBB78u: case 0x007BBD3Cu: case 0x007BBDD0u: case 0x007BBE04u:
    case 0x007BBE3Cu: case 0x007BC03Cu:
        return F_SET_MATRIX;         /* calls from func_007BBB24 */
    case 0x007BAE68u: case 0x007BAEB8u: case 0x007BAECCu: case 0x007BAF1Cu:
        return F_SET_PARAMETER;      /* calls from func_007BADD4 */
    case 0x00C7E4E0u: case 0x00C7E4C0u:
        return F_SET_FRAGMENT;       /* calls from func_00C7E1FC */
    case 0x00C8E030u:
        return F_RESERVE_RETRY;      /* call from func_00C8E008 */
    default:
        return F_NONE;
    }
}

std::uint64_t stack_hash(const ppu_context* ctx, int id) {
    std::uint64_t h = 0xCBF29CE484222325ull;
    const auto add = [&](const std::uint8_t* p, std::size_t n) {
        for (std::size_t i = 0; i < n; ++i) {
            h ^= p[i];
            h *= 0x100000001B3ull;
        }
    };
    const auto add_range = [&](std::uint32_t a, std::uint32_t n) { add(g_mem + a, n); };
    const std::uint32_t callee_r1 = static_cast<std::uint32_t>(ctx->gpr[1]);
    std::uint32_t r1 = callee_r1;
    std::uint64_t lr = ctx->lr;
    bool lifted_chain = true;
    FrameKind inner = F_NONE;
    for (int depth = 0; r1 != STACK_TOP; ++depth) {
        const FrameKind kind = (depth == 0 && id == 10) ? F_BIND_AUTO : frame_of_return(lr);
        if (depth == 0) inner = kind;
        FrameLayout layout{};
        switch (kind) {
        case F_BIND_AUTO: layout = {kind, 0xB0, 0xC0, kBindAutoSlots, SLOT_COUNT(kBindAutoSlots)}; break;
        case F_SET_VECTOR: layout = {kind, 0x80, 0x90, kSetVectorSlots, SLOT_COUNT(kSetVectorSlots)}; break;
        case F_SET_MATRIX: layout = {kind, 0xE0, 0xF0, kSetMatrixSlots, SLOT_COUNT(kSetMatrixSlots)}; break;
        case F_SET_PARAMETER: layout = {kind, 0xA0, 0xB0, kSetParameterSlots, SLOT_COUNT(kSetParameterSlots)}; break;
        case F_RESERVE_RETRY: layout = {kind, 0x80, 0x90, kReserveRetrySlots, SLOT_COUNT(kReserveRetrySlots)}; break;
        case F_SET_FRAGMENT: layout = {kind, 0xD0, 0xE0, kSetFragmentSlots, SLOT_COUNT(kSetFragmentSlots)}; break;
        default: break;
        }
        if (depth == 8 || kind == F_NONE || (r1 & 0xFu) != 0 || r1 < STACK_TOP - 0x1000u ||
            r1 + layout.size > STACK_TOP || rd64(g_mem, r1) != r1 + layout.size) {
            lifted_chain = false;
            break;
        }
        for (std::uint32_t i = 0; i < layout.slot_count; ++i)
            add_range(r1 + layout.slots[i].offset, layout.slots[i].size);
        if (kind == F_SET_PARAMETER && (id == 6 || id == 7 || id == 8))
            for (const FrameSlot& s : kSetParameterTocSlots) add_range(r1 + s.offset, s.size);
        /* The time slots of kind 11 [003:441922, 441926]: the SetParameter call
         * of the frame returns into 0x007BC510 [003:441929]. */
        if (kind == F_BIND_AUTO && lr == 0x007BC510ull)
            for (const FrameSlot& s : kBindAutoKind11Slots) add_range(r1 + s.offset, s.size);
        /* Transformed matrix and vector stack payloads written before SetParameter. */
        if (kind == F_SET_MATRIX && (lr == 0x007BBD3Cu || lr == 0x007BBDD0u || lr == 0x007BC03Cu))
            add_range(r1 + 0x80u, 64u);
        if (kind == F_SET_VECTOR && lr == 0x007BB8FCu)
            add_range(r1 + 0x70u, 16u);
        lr = rd64(g_mem, r1 + layout.lr_offset);
        r1 = static_cast<std::uint32_t>(rd64(g_mem, r1));
    }
    if (!lifted_chain) {
        h = 0x84222325CBF29CEull ^ callee_r1;
        if (callee_r1 < STACK_TOP) add_range(callee_r1, STACK_TOP - callee_r1);
        return h;
    }
    /* Stack data that the callee receives through a pointer argument: the
     * constant vectors through r6 of ReserveFailed [006:518265, 518270]
     * (r5 is the vector count, 16 bytes per vector), or the error record
     * through r3 of the reporter [003:441282-441286]. */
    const std::uint32_t data =
        (id == 9) ? static_cast<std::uint32_t>(ctx->gpr[3])
                  : (inner == F_RESERVE_RETRY) ? static_cast<std::uint32_t>(rd64(g_mem, callee_r1 + 0x60)) : callee_r1;
    const std::uint64_t bytes =
        (id == 9) ? 8u : (inner == F_RESERVE_RETRY) ? (16u * rd64(g_mem, callee_r1 + 0x68)) : 0u;
    const std::uint64_t end = (std::uint64_t)data + bytes;
    if (bytes && data >= callee_r1 && end <= STACK_TOP) add_range(data, static_cast<std::uint32_t>(bytes));
    return h;
}

void record_event(int id, const std::uint64_t* args, int n, std::uint32_t val_addr = 0, int val_words = 0) {
    if (!g_trace_enabled) return;
    Event e{};
    e.id = id;
    e.n = n < 8 ? n : 8;
    for (int i = 0; i < e.n; ++i) e.args[i] = args[i];
    e.nw = val_words < 16 ? val_words : 16;
    for (int i = 0; i < e.nw; ++i) e.words[i] = rd32(g_mem, val_addr + static_cast<std::uint32_t>(i * 4));
    g_trace.push_back(e);
}

/* A lifted call-out. The event keeps the hash of the active guest frames. */
void record_call(int id, const ppu_context* ctx, const std::uint64_t* args, int n) {
    if (!g_trace_enabled) return;
    Event e{};
    e.id = id;
    e.n = n < 8 ? n : 8;
    for (int i = 0; i < e.n; ++i) e.args[i] = args[i];
    e.stack = stack_hash(ctx, id);
    g_trace.push_back(e);
}

bool compare_regs(const ppu_context& a, const ppu_context& b, std::string& diff) {
    static const int gprs[] = {1, 2, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31};
    char buf[160];
    for (int i : gprs) {
        if (a.gpr[i] != b.gpr[i]) {
            std::snprintf(buf, sizeof(buf), " gpr[%d] lifted=0x%llx native=0x%llx", i,
                          static_cast<unsigned long long>(a.gpr[i]), static_cast<unsigned long long>(b.gpr[i]));
            diff = buf;
            return false;
        }
    }
    if (a.lr != b.lr) {
        std::snprintf(buf, sizeof(buf), " lr lifted=0x%llx native=0x%llx",
                      static_cast<unsigned long long>(a.lr), static_cast<unsigned long long>(b.lr));
        diff = buf;
        return false;
    }
    if (a.xer != b.xer) {
        std::snprintf(buf, sizeof(buf), " xer lifted=0x%x native=0x%x", a.xer, b.xer);
        diff = buf;
        return false;
    }
    if ((a.cr ^ b.cr) & 0xFFFFFFF0u) {
        std::snprintf(buf, sizeof(buf), " cr lifted=0x%08x native=0x%08x", a.cr, b.cr);
        diff = buf;
        return false;
    }
    for (int i = 14; i < 32; ++i) {
        if (std::memcmp(&a.fpr[i], &b.fpr[i], 8) != 0) {
            std::snprintf(buf, sizeof(buf), " fpr[%d] differs", i);
            diff = buf;
            return false;
        }
    }
    for (int i = 20; i < 32; ++i) {
        if (std::memcmp(&a.vr[i], &b.vr[i], 16) != 0) {
            std::snprintf(buf, sizeof(buf), " vr[%d] differs", i);
            diff = buf;
            return false;
        }
    }
    if (a.fpscr != b.fpscr) {
        std::snprintf(buf, sizeof(buf), " fpscr lifted=0x%x native=0x%x", a.fpscr, b.fpscr);
        diff = buf;
        return false;
    }
    if (a.vscr != b.vscr) {
        std::snprintf(buf, sizeof(buf), " vscr lifted=0x%x native=0x%x", a.vscr, b.vscr);
        diff = buf;
        return false;
    }
    if (a.cia != b.cia) {
        std::snprintf(buf, sizeof(buf), " cia lifted=0x%llx native=0x%llx",
                      static_cast<unsigned long long>(a.cia), static_cast<unsigned long long>(b.cia));
        diff = buf;
        return false;
    }
    if (a.thread_id != b.thread_id) {
        std::snprintf(buf, sizeof(buf), " thread_id lifted=0x%llx native=0x%llx",
                      static_cast<unsigned long long>(a.thread_id), static_cast<unsigned long long>(b.thread_id));
        diff = buf;
        return false;
    }
    if (a.reserve_addr != b.reserve_addr) {
        std::snprintf(buf, sizeof(buf), " reserve_addr lifted=0x%llx native=0x%llx",
                      static_cast<unsigned long long>(a.reserve_addr), static_cast<unsigned long long>(b.reserve_addr));
        diff = buf;
        return false;
    }
    if (a.reserve_value != b.reserve_value) {
        std::snprintf(buf, sizeof(buf), " reserve_value lifted=0x%llx native=0x%llx",
                      static_cast<unsigned long long>(a.reserve_value), static_cast<unsigned long long>(b.reserve_value));
        diff = buf;
        return false;
    }
    if (a.reserve_valid != b.reserve_valid) {
        std::snprintf(buf, sizeof(buf), " reserve_valid lifted=%d native=%d", a.reserve_valid, b.reserve_valid);
        diff = buf;
        return false;
    }
    return true;
}

#if MOTORSTORM_BIND_AUTO_HAS_LIFTED
bool compare_trace(const std::vector<Event>& a, const std::vector<Event>& b, std::string& diff) {
    char buf[200];
    if (a.size() != b.size()) {
        std::snprintf(buf, sizeof(buf), "trace length lifted=%zu native=%zu", a.size(), b.size());
        diff = buf;
        return false;
    }
    for (std::size_t i = 0; i < a.size(); ++i) {
        const Event& x = a[i];
        const Event& y = b[i];
        if (x.id != y.id || x.n != y.n || x.nw != y.nw) {
            std::snprintf(buf, sizeof(buf), "trace[%zu] header lifted=(%d,%d,%d) native=(%d,%d,%d)",
                          i, x.id, x.n, x.nw, y.id, y.n, y.nw);
            diff = buf;
            return false;
        }
        for (int k = 0; k < x.n; ++k) {
            if (x.args[k] != y.args[k]) {
                std::snprintf(buf, sizeof(buf), "trace[%zu] id=%d arg[%d] lifted=0x%llx native=0x%llx",
                              i, x.id, k, static_cast<unsigned long long>(x.args[k]),
                              static_cast<unsigned long long>(y.args[k]));
                diff = buf;
                return false;
            }
        }
        for (int k = 0; k < x.nw; ++k) {
            if (x.words[k] != y.words[k]) {
                std::snprintf(buf, sizeof(buf), "trace[%zu] id=%d word[%d] lifted=0x%08x native=0x%08x",
                              i, x.id, k, x.words[k], y.words[k]);
                diff = buf;
                return false;
            }
        }
        if (x.stack != y.stack) {
            std::snprintf(buf, sizeof(buf), "trace[%zu] id=%d stack lifted=%016llx native=%016llx", i, x.id,
                          static_cast<unsigned long long>(x.stack), static_cast<unsigned long long>(y.stack));
            diff = buf;
            return false;
        }
    }
    return true;
}
#endif

}  // namespace

// Fast memory runtime symbols required by vendor/ps3recomp/include/ps3emu/ppu_fastmem.h.
extern "C" {
std::uint8_t* vm_base = g_mem;
std::uint32_t ppu_vm_size = MEM_SIZE;
std::uint32_t ppu_hle_inject_base = 0;
volatile std::uint32_t ppu_fm_slow = 0;
volatile std::uint32_t ppu_fm_spin_det = 0;
unsigned char ppu_fm_kind[PPU_FM_PAGES];
volatile int g_spu_coh_armed = 0;
unsigned char g_spu_coh_bitmap[PPU_FM_COH_BITMAP_BYTES];
volatile unsigned char sysmem_spu_alias_page[PPU_FM_ALIAS_PAGES];
PPU_THREAD_LOCAL void (*g_trampoline_fn)(void*) = nullptr;
volatile unsigned char vm_read_sync_pages[1u << 20];
volatile std::uint32_t vm_read_sync_any = 0;

void vm_read_sync_dispatch(std::uint32_t, std::uint32_t bytes) {
    switch (bytes) {
    case 1: ++g_sync[0]; break;
    case 2: ++g_sync[1]; break;
    case 4: ++g_sync[2]; break;
    case 8: ++g_sync[3]; break;
    default: break;
    }
}
// No surface holds pending bytes in this fixture: a store of a marked page lands nothing.
void vm_write_sync_dispatch(std::uint32_t, std::uint32_t) {}
void spu_coh_notify_write(std::uint32_t) { ++g_coh; }

/* The write family of the runtime (runtime/ppu/ppu_memory.h) tells the SPU
 * coherency owner about each write to an armed line. */
void fixture_note_coherence(std::uint32_t a) {
    const std::uint32_t line = a >> PPU_FM_COH_LINE_SHIFT;
    if (g_spu_coh_armed && ((g_spu_coh_bitmap[line >> 3] >> (line & 7)) & 1)) spu_coh_notify_write(a);
}

void ppu_fm_count_hit(unsigned) {}
int spu_coh_is_reserved(std::uint32_t) { return 0; }
void spu_coh_set_mark_hook(void (*)(std::uint32_t)) {}
std::uint32_t sysmem_spu_alias_fixup(std::uint32_t) { return 0; }
void ppu_fm_hotread8(std::uint32_t, void*) {}
void ppu_fm_hotread16(std::uint32_t, void*) {}
void ppu_fm_hotread32(std::uint32_t, std::uint32_t, void*) {}
void ppu_fm_hotread64(std::uint32_t, std::uint64_t, void*) {}

std::uint8_t vm_read8(std::uint64_t a) { ++g_fr[0]; return rd8(g_mem, static_cast<std::uint32_t>(a)); }
std::uint16_t vm_read16(std::uint64_t a) { ++g_fr[1]; return rd16(g_mem, static_cast<std::uint32_t>(a)); }
std::uint32_t vm_read32(std::uint64_t a) { ++g_fr[2]; return rd32(g_mem, static_cast<std::uint32_t>(a)); }
std::uint64_t vm_read64(std::uint64_t a) { ++g_fr[3]; return rd64(g_mem, static_cast<std::uint32_t>(a)); }
void vm_write8(std::uint64_t a, std::uint8_t v) {
    ++g_fw[0];
    fixture_note_coherence(static_cast<std::uint32_t>(a));
    wr8(g_mem, static_cast<std::uint32_t>(a), v);
}
void vm_write16(std::uint64_t a, std::uint16_t v) {
    ++g_fw[1];
    fixture_note_coherence(static_cast<std::uint32_t>(a));
    wr16(g_mem, static_cast<std::uint32_t>(a), v);
}
void vm_write32(std::uint64_t a, std::uint32_t v) {
    ++g_fw[2];
    fixture_note_coherence(static_cast<std::uint32_t>(a));
    wr32(g_mem, static_cast<std::uint32_t>(a), v);
}
void vm_write64(std::uint64_t a, std::uint64_t v) {
    ++g_fw[3];
    fixture_note_coherence(static_cast<std::uint32_t>(a));
    wr64(g_mem, static_cast<std::uint32_t>(a), v);
}
void ppu_fm_refpoll() {}

void ps3_indirect_call(ppu_context* ctx) {
    const std::uint64_t args[8] = {
        ctx->gpr[1], ctx->lr, ctx->gpr[2], ctx->ctr,
        ctx->gpr[4], ctx->gpr[29], ctx->gpr[30], ctx->gpr[31],
    };
    record_call(10, ctx, args, 8);
}
}  // extern "C"

bool g_bind_auto_trace_on = false;

/* Hooks of mode shadow_edges. The trace hook changes a byte of the read set
 * during the native run, after the native code read it and wrote its copy.
 * The reference hook runs inside game_original_bind_auto after its body, so
 * its change happens during the lifted run of the shadow. */
int g_trace_hook_event = -1;
enum ReferenceHook {
    H_NONE,
    H_UNTOUCHED,       // a byte beside a written byte; no run reads or writes it
    H_MISSING,         // a byte of the command buffer window; the native run does not write it
    H_UNSTABLE_AFTER,  // a byte of the read set; the lifted body does not write it
    H_WRONG_BYTE,      // a byte of the write set of the native run
    H_FOREIGN_STATE,   // a byte of state outside the owned output set
    H_FOREIGN_TECH,    // a byte of technique outside the owned output set
};
/* N1: the end field of the list is at self + 0xB4. The technique moves to
 * TECH_BASE + 0xF4C, so that field lies on page 0x202, which is marked for
 * read sync. The memory policy of the shadow refuses that page. The bytes
 * after the one element are 0xFF: a walk that runs past the real end reads
 * them. */
constexpr std::uint32_t REFUSED_SELF = TECH_BASE + 0xF4Cu;
void refused_end_input(ppu_context& ctx) {
    std::memmove(g_mem + REFUSED_SELF, g_mem + TECH_BASE, 0x100u);
    std::memset(g_mem + LIST_BASE + 0x124u, 0xFF, 0x50000u);
    ctx.gpr[3] = REFUSED_SELF;
    vm_read_sync_any = 1;
    vm_read_sync_pages[(REFUSED_SELF + 0xB4u) >> 12] = 1;
#if PPU_FM4
    ppu_fm_kind[(REFUSED_SELF + 0xB4u) >> 12] = PPU_FM_K_SYNC;
#endif
}
void refused_end_done() {
    vm_read_sync_any = 0;
    vm_read_sync_pages[(REFUSED_SELF + 0xB4u) >> 12] = 0;
#if PPU_FM4
    ppu_fm_kind[(REFUSED_SELF + 0xB4u) >> 12] = 0;
#endif
}
ReferenceHook g_reference_hook = H_NONE;

void reference_hook() {
    switch (g_reference_hook) {
    case H_UNTOUCHED:
        wr8(g_mem, VS_SHADER + 0x24u, rd8(g_mem, VS_SHADER + 0x24u) ^ 0x5Au);
        break;
    case H_MISSING:
        wr8(g_mem, CMD_BUF + 0x40u, rd8(g_mem, CMD_BUF + 0x40u) ^ 0xA5u);
        break;
    case H_UNSTABLE_AFTER:
        wr32(g_mem, TECH_BASE + 0xB4u, rd32(g_mem, TECH_BASE + 0xB4u) ^ 0x24u);
        break;
    case H_WRONG_BYTE:
        wr8(g_mem, STACK_TOP + 0x10u, rd8(g_mem, STACK_TOP + 0x10u) ^ 0x5Au);
        break;
    case H_FOREIGN_STATE:
        wr8(g_mem, STATE_BASE + 0x3F0u, rd8(g_mem, STATE_BASE + 0x3F0u) ^ 0xA5u);
        break;
    case H_FOREIGN_TECH:
        wr8(g_mem, TECH_BASE + 0xF0u, rd8(g_mem, TECH_BASE + 0xF0u) ^ 0x5Au);
        break;
    default:
        break;
    }
}

void bind_auto_trace(int id, const ppu_context*, const std::uint64_t* args, int n,
                     const std::uint32_t* host_words) {
    if (id == g_trace_hook_event) {
        g_trace_hook_event = -1;
        wr8(g_mem, STATE_BASE + 0x1Au, 0u);
    }
    if (!g_trace_enabled || !g_internal_trace) return;
    std::uint32_t val_addr = 0;
    int val_words = 0;
    if (id == 4 && n >= 6) {
        val_addr = static_cast<std::uint32_t>(args[5]);
        val_words = static_cast<int>(args[4] * 4);
    } else if (id == 5 && n >= 8) {
        val_addr = static_cast<std::uint32_t>(args[5]);
        val_words = static_cast<int>(args[7] * 4);
    }
    if (host_words != nullptr) {
        Event e{};
        e.id = id;
        e.n = n < 8 ? n : 8;
        for (int i = 0; i < e.n; ++i) e.args[i] = args[i];
        e.nw = val_words < 16 ? val_words : 16;
        for (int i = 0; i < e.nw; ++i) e.words[i] = host_words[i];
        g_trace.push_back(e);
        return;
    }
    record_event(id, args, n, val_addr, val_words);
}

// Lifted callees with side effects.
void func_00C87D3C(ppu_context* ctx) {
    /* The callee reads r3 and r4 only [006:79439]. r5 and r6 are not compared:
     * lifted r5 and r6 differ by call site and the callee does not read them. */
    const std::uint64_t args[5] = {ctx->gpr[1], ctx->lr, ctx->gpr[2], ctx->gpr[3], ctx->gpr[4]};
    record_call(6, ctx, args, 5);
    const std::uint32_t cmd = static_cast<std::uint32_t>(ctx->gpr[3]);
    const std::uint32_t words = static_cast<std::uint32_t>(ctx->gpr[4]);
    if (g_reserve_rc == 0) {
        const std::uint32_t cur = rd32(g_mem, cmd + 8);
        wr32(g_mem, cmd + 4, cur + words * 4 + 0x400u);
    }
    ctx->gpr[3] = g_reserve_rc;
    ctx->gpr[11] = 0x55AA0000ull;  // volatile scratch
    ctx->gpr[5] = 0x5A5A0000ull;   // volatile scratch
    ctx->gpr[6] = 0x6A6A0000ull;   // volatile scratch
}

/* The fatal reporter. Lifted SetMatrixAutoParam enters it with r4 = [toc + 0x62C0]
 * and r9 = [toc + 0x6278] [003:441278-441283]. The reporter reads entry r3, r4
 * and r5 and saves r7..r10 (its register save area) [000:1395]. r5..r8 and r10
 * stay the entry values of the ported functions in both runs. */
void func_00010E94(ppu_context* ctx) {
    const std::uint64_t args[7] = {
        ctx->gpr[1], ctx->lr, ctx->gpr[2], ctx->gpr[3], ctx->gpr[4], ctx->gpr[9],
        rd32(g_mem, static_cast<std::uint32_t>(ctx->gpr[3]) + 4),
    };
    record_call(9, ctx, args, 7);
}

void func_007B868C(ppu_context* ctx) {
    const std::uint64_t args[5] = {ctx->gpr[1], ctx->lr, ctx->gpr[2], ctx->gpr[3], ctx->gpr[4]};
    record_call(7, ctx, args, 5);
    wr32(g_mem, static_cast<std::uint32_t>(ctx->gpr[3]) + 0x18u, 0xDEAD0001u);
    ctx->gpr[4] = 0xC0DE0001ull;   // volatile scratch
}

void func_007B85FC(ppu_context* ctx) {
    const std::uint64_t args[5] = {ctx->gpr[1], ctx->lr, ctx->gpr[2], ctx->gpr[3], ctx->gpr[4]};
    record_call(8, ctx, args, 5);
    wr32(g_mem, static_cast<std::uint32_t>(ctx->gpr[3]) + 0x1Cu, 0xDEAD0002u);
}

void game_original_bind_auto(ppu_context* ctx) {
    ++g_original_calls;
#if MOTORSTORM_BIND_AUTO_HAS_LIFTED
    game_original_native_bind(ctx);
#else
    // The stub writes what the lifted prologue writes: the link register at
    // r1 + 0x10 [003:441608].
    wr64(g_mem, static_cast<std::uint32_t>(ctx->gpr[1]) + 0x10u, ctx->lr);
    const std::uint64_t args[3] = {ctx->gpr[1], ctx->lr, ctx->gpr[3]};
    record_event(99, args, 3);
#endif
    reference_hook();
}

/* END OF PART 1 */

namespace {

struct Element {
    std::uint32_t kind, mode, space, stage, index, last;
};

struct Knobs {
    std::uint32_t reserve_rc = 0;   // return value of the ReserveFailed stub
    std::uint32_t room = 0x7FFF0u;  // bytes between put and limit
    std::uint8_t flags[4] = {0, 0, 0, 0};   // state + 0x1A..0x1D
    std::int32_t time = 12345;       // state + 0x2B0
    float game_time = 0.5f;          // s_gameTime
    std::int32_t vs_refs = 2;        // VS shader + 0x20
    std::uint8_t vs_free = 0;        // VS shader + 0x1C
    std::uint8_t tech_flag = 0;      // technique + 0xEC
    std::uint32_t location = 1;      // fragment shader + 0xC
    bool bad_jtable = false;         // replace jump-table entry 10 with an unknown target
    std::vector<std::vector<std::uint16_t>> slots;  // slots per fragment constant index
    std::vector<std::uint16_t> patch_counts;         // patches per slot
    bool far_list = false;           // the element list at FAR_LIST, not at LIST_BASE + 0x100
};

Knobs g_k;
std::vector<Element> g_list;
std::uint32_t g_seed = 0x9E3779B9u;

std::uint32_t rnd() {
    g_seed = g_seed * 1664525u + 1013904223u;
    return g_seed;
}
float finite_float() {
    return static_cast<float>(static_cast<int32_t>(rnd() % 8001u) - 4000) / 1000.0f;
}
void put_matrix(std::uint32_t a, bool invertible) {
    for (int r = 0; r < 4; ++r) {
        for (int c = 0; c < 4; ++c) {
            float v = finite_float() * 0.25f;
            if (invertible && r == c) v += 4.0f;
            wrf(g_mem, a + static_cast<std::uint32_t>(r) * 16u + static_cast<std::uint32_t>(c) * 4u, v);
        }
    }
}
void put_vector(std::uint32_t a) {
    for (int c = 0; c < 4; ++c) wrf(g_mem, a + static_cast<std::uint32_t>(c) * 4u, finite_float());
}

void add(std::uint32_t kind, std::uint32_t mode = 0, std::uint32_t space = 0, std::uint32_t stage = 0,
         std::uint32_t index = 3, std::uint32_t last = 9) {
    g_list.push_back(Element{kind, mode, space, stage, index, last});
}

void put_string(std::uint32_t a, const char* s) {
    std::memcpy(g_mem + a, s, std::strlen(s) + 1);
}

/* The fixed part of the image: TOC data, the jump table, the technique, the
 * matrices and the shader data. The cases add the element list. */
void build_image() {
    std::memset(g_mem, 0, sizeof(g_mem));
    for (std::uint32_t a = 0x00100000u; a < 0x00300000u; a += 4) wr32(g_mem, a, rnd() & 0x7FFFFFFFu);
    for (std::uint32_t a = 0x003F0000u; a < MEM_SIZE; a += 4) wr32(g_mem, a, rnd());
    wr32(g_mem, TOC_BASE + 0x6268, CMD_CTX);
    wr32(g_mem, TOC_BASE + 0x6278, STR_FILE);
    static const std::uint8_t consts[7][16] = {
        {0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0xFF, 0xFF, 0xFF, 0xFF},
        {0x00, 0x01, 0x02, 0x03, 0x10, 0x11, 0x12, 0x13, 0x08, 0x09, 0x0A, 0x0B, 0x18, 0x19, 0x1A, 0x1B},
        {0x04, 0x05, 0x06, 0x07, 0x14, 0x15, 0x16, 0x17, 0x0C, 0x0D, 0x0E, 0x0F, 0x1C, 0x1D, 0x1E, 0x1F},
        {0x00, 0x01, 0x02, 0x03, 0x04, 0x05, 0x06, 0x07, 0x10, 0x11, 0x12, 0x13, 0x14, 0x15, 0x16, 0x17},
        {0x08, 0x09, 0x0A, 0x0B, 0x0C, 0x0D, 0x0E, 0x0F, 0x18, 0x19, 0x1A, 0x1B, 0x1C, 0x1D, 0x1E, 0x1F},
        {0x04, 0x05, 0x06, 0x07, 0x00, 0x01, 0x02, 0x03, 0x0C, 0x0D, 0x0E, 0x0F, 0x08, 0x09, 0x0A, 0x0B},
        {0x3F, 0x80, 0x00, 0x00, 0x3F, 0x80, 0x00, 0x00, 0x3F, 0x80, 0x00, 0x00, 0x3F, 0x80, 0x00, 0x00},
    };
    for (int i = 0; i < 7; ++i) {
        wr32(g_mem, TOC_BASE + 0x62A4u + static_cast<std::uint32_t>(i) * 4u, VEC_CONST + static_cast<std::uint32_t>(i) * 16u);
        std::memcpy(g_mem + VEC_CONST + static_cast<std::uint32_t>(i) * 16u, consts[i], 16);
    }
    put_string(STR_FILE, "atg/technique.cpp");
    put_string(STR_UNK, "Technique::Start: AutoParam = UNKNOWN!");
    wr32(g_mem, TOC_BASE + 0x62C0, STR_UNK);
    wr32(g_mem, TOC_BASE + 0x62C4, JTABLE);
    wr32(g_mem, TOC_BASE + 0x62C8, GAME_TIME);
    /* The entries are 32-bit offsets from the table [003:441624-441627]. */
    for (int i = 0; i < 13; ++i) wr32(g_mem, JTABLE + static_cast<std::uint32_t>(i) * 4u, REAL_TARGETS[i] - JTABLE);
    // Command buffer context: base, limit, put.
    wr32(g_mem, CMD_CTX + 0, CMD_BUF);
    wr32(g_mem, CMD_CTX + 8, CMD_BUF);
    // Technique (the auto-param vector header is embedded at TECH_BASE + 0xAC;
    // begin is at +0xB0 and end is at +0xB4).
    wr32(g_mem, TECH_BASE + 0x20, STATE_BASE);
    wr32(g_mem, TECH_BASE + 0x68, VS_SHADER);
    wr32(g_mem, TECH_BASE + 0x6C, FS_SHADER);
    // State and camera.
    wr32(g_mem, STATE_BASE + 0x10, CAM_BASE);
    const std::uint32_t state_matrices[9] = {0x30, 0xB0, 0xF0, 0x130, 0x170, 0x1B0, 0x1F0, 0x230, 0x270};
    for (std::uint32_t m : state_matrices) put_matrix(STATE_BASE + m, true);
    const std::uint32_t camera_matrices[3] = {0x30, 0x70, 0xB0};
    for (std::uint32_t m : camera_matrices) put_matrix(CAM_BASE + m, true);
    put_vector(CAM_BASE + 0xE0);
    // Vertex shader object.
    wr32(g_mem, VS_SHADER + 0x20, 0);
    wr8(g_mem, VS_SHADER + 0x1C, 0);
    // Fragment program: object, image, parameter table, index lists, patch lists.
    wr32(g_mem, FS_SHADER + 0x0, FS_IMAGE);
    wr32(g_mem, FS_SHADER + 0xC, 1);
    wr32(g_mem, FS_SHADER + 0x14, 0x400);
    wr32(g_mem, FS_IMAGE + 0x0, 0x54410001u);
    wr16(g_mem, FS_IMAGE + 0x12, 0x100);
    wr16(g_mem, FS_IMAGE + 0x16, 0x600);
    for (std::uint32_t i = 0; i < 8; ++i) {
        wr16(g_mem, FS_IMAGE + 0x100u + 12u * i + 0xA, static_cast<std::uint16_t>(0x200u + 0x40u * i));
        for (std::uint32_t s = 0; s < 8; ++s) wr16(g_mem, FS_IMAGE + 0x200u + 0x40u * i + 2u * s, 0xFFFF);
        for (std::uint32_t s = 0; s < 8; ++s) {
            wr32(g_mem, FS_IMAGE + 0x600u + 4u * s + 0x18u, 0x200u + 0x40u * s);
            wr16(g_mem, FS_IMAGE + 0x800u + 0x40u * s, 0);
        }
    }
}

void apply_case(const std::function<void()>& setup) {
    g_seed = 0x9E3779B9u;
    build_image();
    g_k = Knobs();
    g_list.clear();
    g_reserve_rc = g_k.reserve_rc;
    setup();
    g_reserve_rc = g_k.reserve_rc;
    wr32(g_mem, CMD_CTX + 4, CMD_BUF + g_k.room);
    wr8(g_mem, STATE_BASE + 0x1A, g_k.flags[0]);
    wr8(g_mem, STATE_BASE + 0x1B, g_k.flags[1]);
    wr8(g_mem, STATE_BASE + 0x1C, g_k.flags[2]);
    wr8(g_mem, STATE_BASE + 0x1D, g_k.flags[3]);
    if (g_k.bad_jtable) wr32(g_mem, JTABLE + 10u * 4u, 0x007BC999u - JTABLE);
    wr32(g_mem, STATE_BASE + 0x2B0, static_cast<std::uint32_t>(g_k.time));
    wrf(g_mem, GAME_TIME, g_k.game_time);
    wr32(g_mem, VS_SHADER + 0x20, static_cast<std::uint32_t>(g_k.vs_refs));
    wr8(g_mem, VS_SHADER + 0x1C, g_k.vs_free);
    wr8(g_mem, TECH_BASE + 0xEC, g_k.tech_flag);
    wr32(g_mem, FS_SHADER + 0xC, g_k.location);
    for (std::uint32_t i = 0; i < g_k.slots.size() && i < 8; ++i) {
        std::uint32_t s = 0;
        for (; s < g_k.slots[i].size() && s < 8; ++s) {
            wr16(g_mem, FS_IMAGE + 0x200u + 0x40u * i + 2u * s, g_k.slots[i][s]);
        }
        for (; s < 8; ++s) wr16(g_mem, FS_IMAGE + 0x200u + 0x40u * i + 2u * s, 0xFFFF);
    }
    for (std::uint32_t s = 0; s < g_k.patch_counts.size() && s < 8; ++s) {
        const std::uint16_t patches = g_k.patch_counts[s];
        wr16(g_mem, FS_IMAGE + 0x800u + 0x40u * s, patches);
        for (std::uint32_t p = 0; p < patches && p < 30; ++p) {
            wr16(g_mem, FS_IMAGE + 0x802u + 0x40u * s + 2u * p, static_cast<std::uint16_t>(0x1000u * (s + 1) + p));
        }
    }
    // The list of the auto parameters.
    std::uint32_t addr = g_k.far_list ? FAR_LIST : LIST_BASE + 0x100u;
    const std::uint32_t first = addr;
    for (const Element& e : g_list) {
        wr32(g_mem, addr + 0x0, 0x11111111u);
        wr32(g_mem, addr + 4, e.stage);
        wr32(g_mem, addr + 8, e.index);
        wr32(g_mem, addr + 0xC, e.last);
        wr32(g_mem, addr + 0x10, 0x22222222u);
        wr32(g_mem, addr + 0x14, e.kind);
        wr32(g_mem, addr + 0x18, e.mode);
        wr32(g_mem, addr + 0x1C, e.space);
        wr32(g_mem, addr + 0x20, 0x33333333u);
        addr += 0x24;
    }
    wr32(g_mem, TECH_BASE + 0xB0, first);
    wr32(g_mem, TECH_BASE + 0xB4, addr);
}

ppu_context make_entry() {
    ppu_context c{};
    for (int i = 0; i < 32; ++i) {
        // One rnd() call per statement. C++ does not fix the order of two calls in one expression,
        // and the digests must not depend on the compiler.
        const std::uint32_t gpr_hi = rnd();
        const std::uint32_t gpr_lo = rnd();
        c.gpr[i] = (static_cast<std::uint64_t>(gpr_hi) << 32) | gpr_lo;
        const std::uint32_t fpr_hi = rnd();
        const std::uint32_t fpr_lo = rnd();
        const std::uint64_t bits = (static_cast<std::uint64_t>(fpr_hi) << 32) | fpr_lo;
        std::memcpy(&c.fpr[i], &bits, 8);
        std::memcpy(&c.vr[i], &c.gpr[i], 8);
        std::memcpy(c.vr[i].b + 8, &c.fpr[i], 8);
    }
    c.gpr[1] = STACK_TOP;
    c.gpr[2] = TOC_BASE;
    c.gpr[3] = TECH_BASE;
    c.lr = 0x00ABCDEF0ull;
    c.cr = 0x89ABCDEFu;
    c.ctr = 0x1234;
    c.xer = 0xA0000037u;
    c.fpscr = 0x82024001u;
    c.vscr = 0x00010001u;
    c.cia = 0x007BC040ull;
    c.thread_id = 0x0000000001000203ull;
    c.reserve_addr = 0x00201080ull;
    c.reserve_value = 0x1122334455667788ull;
    c.reserve_valid = 1;
    return c;
}

/* Mode "reg_selftest": flip every field of ppu_context and check both
 * compare_regs and the adapter shadow comparator contract_equal. Compared
 * fields must be rejected; allowlisted fields must be accepted. */
int run_reg_selftest() {
    const ppu_context base = make_entry();
    int cases = 0;
    int bad = 0;
    const auto check_both = [&](const ppu_context& mod, bool expect_equal, const char* what) {
        ++cases;
        std::string diff;
        const bool fix_ok = compare_regs(base, mod, diff);
        const char* field = nullptr;
        const bool adp_ok = native_bind_auto_contract_equal(&mod, &base, &field);
        if (fix_ok != expect_equal || adp_ok != expect_equal ||
            (!expect_equal && (diff.empty() || field == nullptr))) {
            ++bad;
            std::printf("DIFF reg_selftest case=%s expect=%d fix=%d adp=%d field=%s%s\n",
                        what, expect_equal ? 1 : 0, fix_ok ? 1 : 0, adp_ok ? 1 : 0,
                        field ? field : "null", diff.c_str());
        }
    };
    check_both(base, true, "equal");
    for (int i = 0; i < 32; ++i) {
        ppu_context mod = base;
        mod.gpr[i] ^= 1ull;
        const bool allowed = (i == 0 || (i >= 3 && i <= 12));
        char what[48];
        std::snprintf(what, sizeof(what), "gpr[%d]", i);
        check_both(mod, allowed, what);
    }
    {
        ppu_context mod = base;
        mod.lr ^= 4ull;
        check_both(mod, false, "lr");
    }
    {
        ppu_context mod = base;
        mod.ctr ^= 1ull;
        check_both(mod, true, "ctr");
    }
    {
        ppu_context mod = base;
        mod.xer ^= (1u << 29);
        check_both(mod, false, "xer");
    }
    for (int f = 0; f < 8; ++f) {
        for (int bit : {0, 3}) {
            ppu_context mod = base;
            mod.cr ^= (1u << (f * 4 + bit));
            char what[48];
            std::snprintf(what, sizeof(what), "cr%d_bit%d", f, bit);
            check_both(mod, f == 0, what);
        }
    }
    for (int i = 0; i < 32; ++i) {
        ppu_context mod = base;
        std::uint64_t bits = 0;
        std::memcpy(&bits, &mod.fpr[i], 8);
        bits ^= 1ull;
        std::memcpy(&mod.fpr[i], &bits, 8);
        char what[48];
        std::snprintf(what, sizeof(what), "fpr[%d]", i);
        check_both(mod, i < 14, what);
    }
    for (int i = 0; i < 32; ++i) {
        ppu_context mod = base;
        mod.vr[i].b[15] ^= 1u;
        char what[48];
        std::snprintf(what, sizeof(what), "vr[%d]", i);
        check_both(mod, i < 20, what);
    }
    {
        ppu_context mod = base;
        mod.fpscr ^= 1u;
        check_both(mod, false, "fpscr");
    }
    {
        ppu_context mod = base;
        mod.vscr ^= 1u;
        check_both(mod, false, "vscr");
    }
    {
        ppu_context mod = base;
        mod.cia ^= 4ull;
        check_both(mod, false, "cia");
    }
    {
        ppu_context mod = base;
        mod.thread_id ^= 1ull;
        check_both(mod, false, "thread_id");
    }
    {
        ppu_context mod = base;
        mod.reserve_addr ^= 0x80ull;
        check_both(mod, false, "reserve_addr");
    }
    {
        ppu_context mod = base;
        mod.reserve_value ^= 1ull;
        check_both(mod, false, "reserve_value");
    }
    {
        ppu_context mod = base;
        mod.reserve_valid ^= 1;
        check_both(mod, false, "reserve_valid");
    }
    std::printf("reg_selftest cases=%d diffs=%d\n", cases, bad);
    return bad ? 1 : 0;
}

/* plain:  the lean gate takes every access.
 * family: ppu_fm_slow sends every access to the vm_read and vm_write family.
 * routed: every page has the slow route bits, so every access goes through
 *         the out-of-line gate, which takes the lean body.
 * sync:   the read route bit and a read-sync mark on the data pages. Each
 *         scalar read of a marked page calls vm_read_sync_dispatch.
 * coh:    the write route bit on every page and an armed coherence bitmap on
 *         the command buffer. Each scalar write there goes to the vm_write
 *         family, which calls spu_coh_notify_write. */
void set_config(const char* config) {
    std::memset(ppu_fm_kind, 0, sizeof(ppu_fm_kind));
    ppu_fm_slow = 0;
    std::memset(g_spu_coh_bitmap, 0, sizeof(g_spu_coh_bitmap));
    g_spu_coh_armed = 0;
    vm_read_sync_any = 0;
    std::memset(const_cast<unsigned char*>(vm_read_sync_pages), 0, sizeof(vm_read_sync_pages));
#if PPU_FM4
    constexpr unsigned char kSlowAll = PPU_FM_K_SLOW_R | PPU_FM_K_SLOW_W;
    constexpr unsigned char kSyncBit = PPU_FM_K_SYNC;
    constexpr unsigned char kCohBit = PPU_FM_K_COH;
#else
    constexpr unsigned char kSlowAll = PPU_FM_K_READ | PPU_FM_K_WRITE;
    constexpr unsigned char kSyncBit = 0;
    constexpr unsigned char kCohBit = 0;
#endif
    if (std::strcmp(config, "family") == 0) {
        ppu_fm_slow = PPU_FM_S_ALL;
#if PPU_FM4
        for (std::size_t i = 0; i < sizeof(ppu_fm_kind); ++i) ppu_fm_kind[i] = kSlowAll;
#endif
    } else if (std::strcmp(config, "routed") == 0) {
        for (std::size_t i = 0; i < sizeof(ppu_fm_kind); ++i) ppu_fm_kind[i] = kSlowAll;
    } else if (std::strcmp(config, "sync") == 0) {
        for (std::size_t i = 0; i < sizeof(ppu_fm_kind); ++i) ppu_fm_kind[i] = kSlowAll;
        for (std::uint32_t page : {0x100u, 0x200u, 0x201u, 0x202u, 0x203u, 0x204u, 0x205u, 0x207u}) {
            ppu_fm_kind[page] |= kSyncBit;
            vm_read_sync_pages[page] = 1;
        }
        vm_read_sync_any = 1;
    } else if (std::strcmp(config, "coh") == 0) {
        for (std::size_t i = 0; i < sizeof(ppu_fm_kind); ++i) ppu_fm_kind[i] = static_cast<unsigned char>(kSlowAll | kCohBit);
        for (std::uint32_t a = CMD_BUF; a < CMD_BUF + 0x2000u; a += 1u << PPU_FM_COH_LINE_SHIFT) {
            const std::uint32_t line = a >> PPU_FM_COH_LINE_SHIFT;
            g_spu_coh_bitmap[line >> 3] |= static_cast<unsigned char>(1u << (line & 7));
        }
        g_spu_coh_armed = 1;
    }
}

/* ------------------------------------------------------------------ */
/* Cases                                                               */
/* ------------------------------------------------------------------ */

struct Case {
    std::string name;
    std::function<void()> setup;
    int target;
};
std::vector<Case> g_cases;

// A direct call of one ported callee: the target and the entry registers.
enum Target { T_BIND, T_SET_PARAMETER, T_SET_VECTOR, T_SET_MATRIX, T_SET_VERTEX, T_SET_FRAGMENT };
struct Direct {
    int target = T_BIND;
    std::uint64_t r[12] = {};
};
Direct g_direct;

void add_case(const std::string& name, const std::function<void()>& setup) {
    g_direct = Direct{};
    setup();
    g_cases.push_back(Case{name, setup, g_direct.target});
}

/* A direct call takes its registers from the list element at LIST_BASE + 0x100:
 * the handle is element + 4, the parameter is the element. */
void direct(int target, std::uint64_t r3, std::uint64_t r4, std::uint64_t r5, std::uint64_t r6 = 0,
            std::uint64_t r7 = 0, std::uint64_t r8 = 0, std::uint64_t r11 = 0, std::uint64_t r9 = 0) {
    g_direct.target = target;
    g_direct.r[3] = r3;
    g_direct.r[4] = r4;
    g_direct.r[5] = r5;
    g_direct.r[6] = r6;
    g_direct.r[7] = r7;
    g_direct.r[8] = r8;
    g_direct.r[9] = r9;
    g_direct.r[11] = r11;
}

constexpr std::uint32_t ELEMENT0 = LIST_BASE + 0x100u;
constexpr std::uint32_t VALUES = STATE_BASE + 0x300u;  // 20 vectors of noise words

void build_cases() {
    g_cases.clear();
    add_case("empty", [] {});
    add_case("kind0", [] { add(0); });
    add_case("kind10", [] { add(10); });
    for (std::uint32_t kind : {1u, 2u, 3u}) {
        for (std::uint32_t mode = 0; mode <= 4; ++mode) {
            add_case("kind" + std::to_string(kind) + "_mode" + std::to_string(mode), [kind, mode] { add(kind, mode); });
        }
        add_case("kind" + std::to_string(kind) + "_mode5", [kind] { add(kind, 5); });
        add_case("kind" + std::to_string(kind) + "_mode_max", [kind] { add(kind, 0xFFFFFFFFu); });
    }
    // The lazy flags: kind 4 at state + 0x1A, kind 6 at +0x1B, kind 5 at +0x1C, kind 7 at +0x1D.
    const int flag_index[4] = {0, 2, 1, 3};
    for (std::uint32_t kind : {4u, 5u, 6u, 7u}) {
        const int fi = flag_index[kind - 4];
        for (std::uint32_t lazy : {0u, 1u, 0x80u}) {
            add_case("kind" + std::to_string(kind) + "_lazy" + std::to_string(lazy), [kind, fi, lazy] {
                add(kind, 1);
                g_k.flags[fi] = static_cast<std::uint8_t>(lazy);
            });
        }
        for (std::uint32_t mode : {0u, 2u, 3u, 4u}) {
            add_case("kind" + std::to_string(kind) + "_mode" + std::to_string(mode) + "_lazy",
                     [kind, fi, mode] {
                add(kind, mode);
                g_k.flags[fi] = 1;
            });
        }
    }
    for (std::uint32_t mode = 0; mode <= 4; ++mode) {
        add_case("kind8_mode" + std::to_string(mode), [mode] { add(8, mode); });
    }
    for (std::uint32_t space = 0; space <= 5; ++space) {
        add_case("kind9_space" + std::to_string(space), [space] { add(9, 0, space); });
    }
    add_case("kind11", [] { add(11); });
    add_case("kind11_neg", [] { add(11); g_k.time = -7654321; });
    add_case("kind11_big", [] { add(11); g_k.time = 0x7FFFFFFF; });
    add_case("kind11_min", [] { add(11); g_k.time = static_cast<std::int32_t>(0x80000000u); });
    add_case("kind11_fragment", [] { add(11, 0, 0, 1); });
    add_case("kind11_stage7", [] { add(11, 0, 0, 7); });
    add_case("kind12", [] { add(12); });
    add_case("kind12_neg", [] { add(12); g_k.game_time = -2.75f; });
    add_case("kind12_fragment", [] { add(12, 0, 0, 1); });
    add_case("kind13", [] { add(13); });
    add_case("kind_max", [] { add(0xFFFFFFFFu); });
    add_case("skip_mixed", [] { add(13); add(1, 1); add(0xFFFFFFFFu); add(2, 0); add(0); add(10); add(3, 0, 0, 1); });
    add_case("all_kinds", [] {
        add(0); add(1, 0); add(2, 1); add(3, 2); add(4, 3, 0, 0); add(5, 4); add(6, 0, 2); add(7, 1, 3);
        add(8, 2); add(9, 0, 2); add(10); add(11); add(12); add(9, 0, 3); add(11, 0, 0, 1); add(12, 0, 0, 1);
    });
    add_case("all_lazy", [] {
        add(4); add(5); add(6); add(7); add(4, 3); add(5, 3); add(6, 3); add(7, 3);
        for (int i = 0; i < 4; ++i) g_k.flags[i] = 0x7F;
    });
    // Reserve paths of the vertex upload.
    add_case("reserve_vs", [] { add(11); add(12); g_k.room = 0x10; });
    add_case("reserve_vs_fail", [] { add(11); add(12); g_k.room = 0x10; g_k.reserve_rc = 1; });
    add_case("reserve_vs_once", [] { add(11); add(11); add(11); g_k.room = 0x20; });
    // Reserve paths of the fragment upload.
    add_case("reserve_fs", [] { add(11, 0, 0, 1); g_k.room = 0x10; });
    add_case("reserve_fs_fail", [] { add(11, 0, 0, 1); g_k.room = 0x10; g_k.reserve_rc = 1; });
    add_case("reserve_fs_patch", [] {
        add(11, 0, 0, 1); add(12, 0, 0, 1);
        g_k.room = 0x30;
        g_k.slots = {{0, 0xFFFF, 2, 0xFFFF}};
        g_k.patch_counts = {1, 2, 3, 4};
    });
    add_case("reserve_fs_patch_fail", [] {
        add(11, 0, 0, 1);
        g_k.room = 0x30;
        g_k.slots = {{0, 0xFFFF, 2, 0xFFFF}};
        g_k.patch_counts = {1, 2, 3, 4};
        g_k.reserve_rc = 1;
    });
    add_case("reserve_fs_patch_tight", [] {
        add(11, 0, 0, 1); add(12, 0, 0, 1);
        g_k.room = 0x30 + 0x24;
        g_k.slots = {{0, 1, 2, 3}};
        g_k.patch_counts = {1, 1, 1, 1};
    });
    // Fragment patch lists.
    add_case("fs_patches_all", [] {
        add(11, 0, 0, 1);
        g_k.slots = {{0, 1, 2, 3}};
        g_k.patch_counts = {1, 2, 3, 4};
    });
    add_case("fs_patches_none", [] {
        add(11, 0, 0, 1);
        g_k.slots = {{0xFFFF, 0xFFFF, 0xFFFF, 0xFFFF}};
    });
    add_case("fs_patches_zero", [] {
        add(11, 0, 0, 1);
        g_k.slots = {{0, 0, 0, 0}};
        g_k.patch_counts = {0};
    });
    add_case("fs_patches_slot7", [] {
        add(11, 0, 0, 1, 5);
        g_k.slots = {{}, {}, {}, {}, {}, {7, 0xFFFF, 7, 0xFFFF}};
        g_k.patch_counts = {0, 0, 0, 0, 0, 0, 0, 12};
    });
    add_case("fs_location0", [] { add(11, 0, 0, 1); g_k.location = 0; });
    add_case("fs_index0", [] { add(11, 0, 0, 1, 0); g_k.slots = {{0, 2, 0xFFFF, 0xFFFF}}; g_k.patch_counts = {2, 0, 1}; });
    add_case("fs_index7", [] { add(11, 0, 0, 1, 7); g_k.slots = {{}, {}, {}, {}, {}, {}, {}, {3, 0xFFFF, 0xFFFF, 5}}; g_k.patch_counts = {0, 0, 0, 5, 0, 2}; });
    // Vertex shader reference count.
    add_case("vs_refs0", [] { add(11); g_k.vs_refs = 0; });
    add_case("vs_refs0_free", [] { add(11); g_k.vs_refs = 0; g_k.vs_free = 1; });
    add_case("vs_refs1", [] { add(11); g_k.vs_refs = 1; });
    add_case("vs_refs_neg", [] { add(11); g_k.vs_refs = -1; });
    add_case("vs_refs0_twice", [] { add(11); add(12); g_k.vs_refs = 0; });
    add_case("tech_flag", [] { add(11); g_k.tech_flag = 1; });
    add_case("vs_index_max", [] { add(11, 0, 0, 0, 0xFFFFFFFFu, 0xFFFFFFFFu); });
    // Direct calls of the ported callees.
    for (std::uint32_t count = 1; count <= 20; ++count) {
        add_case("vertex_count" + std::to_string(count), [count] {
            add(11);
            direct(T_SET_VERTEX, CMD_CTX, 5, count, VALUES, 0, 0, 0);
        });
    }
    add_case("vertex_count20_reserve", [] {
        add(11);
        direct(T_SET_VERTEX, CMD_CTX, 5, 20, VALUES, 0, 0, 0);
        g_k.room = 0x40;
    });
    add_case("vertex_count20_reserve_fail", [] {
        add(11);
        direct(T_SET_VERTEX, CMD_CTX, 5, 20, VALUES, 0, 0, 0);
        g_k.room = 0x40;
        g_k.reserve_rc = 1;
    });
    add_case("vertex_count9_tight", [] {
        add(11);
        direct(T_SET_VERTEX, CMD_CTX, 0, 9, VALUES, 0, 0, 0);
        g_k.room = 0x88 + 8 + 16;
    });
    add_case("vertex_count0", [] { add(11); direct(T_SET_VERTEX, CMD_CTX, 2, 0, VALUES, 0, 0, 0); });
    for (std::uint32_t count = 1; count <= 8; ++count) {
        add_case("fragment_count" + std::to_string(count), [count] {
            add(11);
            g_k.slots = {{}, {}, {}, {0, 0xFFFF, 2, 1, 0xFFFF, 3, 7, 0xFFFF}};
            g_k.patch_counts = {1, 2, 3, 4, 0, 2, 0, 1};
            direct(T_SET_FRAGMENT, CMD_CTX, TECH_BASE + 0x6C, 3, VALUES, 0, count);
        });
    }
    add_case("fragment_count6_offset2", [] {
        add(11);
        g_k.slots = {{}, {}, {}, {0, 1, 2, 3, 4, 5, 6, 7}};
        g_k.patch_counts = {1, 1, 1, 1, 1, 1, 1, 1};
        direct(T_SET_FRAGMENT, CMD_CTX, TECH_BASE + 0x6C, 3, VALUES, 2, 6);
    });
    add_case("fragment_skip_header", [] {
        add(11);
        g_k.slots = {{}, {}, {}, {0, 1, 2, 3, 4, 5, 6, 7}};
        g_k.patch_counts = {1, 2, 1, 2, 1, 2, 1, 2};
        direct(T_SET_FRAGMENT, CMD_CTX, TECH_BASE + 0x6C, 3, VALUES, 0, 4, 0, 1);
    });
    add_case("unknown_target", [] {
        add(10);
        g_k.bad_jtable = true;
    });
    add_case("fragment_count8_reserve", [] {
        add(11);
        g_k.slots = {{}, {}, {}, {0, 1, 2, 3, 4, 5, 6, 7}};
        g_k.patch_counts = {3, 3, 3, 3, 3, 3, 3, 3};
        direct(T_SET_FRAGMENT, CMD_CTX, TECH_BASE + 0x6C, 3, VALUES, 0, 8);
        g_k.room = 0x30;
    });
    add_case("fragment_count8_reserve_fail", [] {
        add(11);
        g_k.slots = {{}, {}, {}, {0, 1, 2, 3, 4, 5, 6, 7}};
        g_k.patch_counts = {3, 3, 3, 3, 3, 3, 3, 3};
        direct(T_SET_FRAGMENT, CMD_CTX, TECH_BASE + 0x6C, 3, VALUES, 0, 8);
        g_k.room = 0x30;
        g_k.reserve_rc = 1;
    });
    for (std::uint32_t count : {1u, 3u, 4u, 5u, 8u, 12u, 100u, 0xFFFFFFFFu}) {
        add_case("parameter_vs_count" + std::to_string(count), [count] {
            add(11);
            direct(T_SET_PARAMETER, TECH_BASE, ELEMENT0 + 4, count, VALUES);
        });
    }
    for (std::uint32_t stage : {1u, 2u, 7u}) {
        add_case("parameter_fs_stage" + std::to_string(stage), [stage] {
            add(11, 0, 0, stage);
            g_k.slots = {{}, {}, {}, {0, 0xFFFF, 0xFFFF, 0xFFFF}};
            g_k.patch_counts = {2};
            direct(T_SET_PARAMETER, TECH_BASE, ELEMENT0 + 4, 4, VALUES);
        });
    }
    add_case("parameter_vs_refs0", [] {
        add(11);
        g_k.vs_refs = 0;
        g_k.vs_free = 1;
        direct(T_SET_PARAMETER, TECH_BASE, ELEMENT0 + 4, 4, VALUES);
    });
    add_case("parameter_vs_reserve", [] {
        add(11);
        g_k.room = 0x10;
        direct(T_SET_PARAMETER, TECH_BASE, ELEMENT0 + 4, 20, VALUES);
    });
    add_case("parameter_vs_reserve_fail", [] {
        add(11);
        g_k.room = 0x10;
        g_k.reserve_rc = 1;
        direct(T_SET_PARAMETER, TECH_BASE, ELEMENT0 + 4, 20, VALUES);
    });
    for (std::uint32_t space = 0; space <= 5; ++space) {
        add_case("vector_space" + std::to_string(space), [space] {
            add(9, 0, space);
            direct(T_SET_VECTOR, TECH_BASE, ELEMENT0, CAM_BASE + 0xE0);
        });
    }
    for (std::uint32_t kind : {0u, 1u, 2u, 3u, 4u}) {
        for (std::uint32_t mode = 0; mode <= 4; ++mode) {
            add_case("matrix_kind" + std::to_string(kind) + "_mode" + std::to_string(mode), [kind, mode] {
                add(kind, mode);
                direct(T_SET_MATRIX, TECH_BASE, ELEMENT0, STATE_BASE + 0x30);
            });
        }
    }
    add_case("matrix_kind2_mode1_camera", [] {
        add(2, 1);
        direct(T_SET_MATRIX, TECH_BASE, ELEMENT0, CAM_BASE + 0xB0);
    });
    // Random lists with a fixed seed.
    for (int r = 0; r < 24; ++r) {
        add_case("random" + std::to_string(r), [r] {
            g_seed = 0x51ED270Bu + static_cast<std::uint32_t>(r);
            const int n = 5 + static_cast<int>(rnd() % 9u);
            for (int i = 0; i < n; ++i) {
                static const std::uint32_t kinds[16] = {1, 2, 3, 4, 5, 6, 7, 8, 9, 11, 12, 0, 10, 13, 0xFFFFFFFFu, 1};
                const std::uint32_t kind = kinds[rnd() % 16u];
                // One rnd() call per statement: the order of the calls in one argument list is not fixed.
                const std::uint32_t last = rnd();
                const std::uint32_t index = rnd() % 8u;
                const std::uint32_t stage = (rnd() % 4u == 0) ? 1u : 0u;
                const std::uint32_t space = rnd() % 5u;
                const std::uint32_t mode = rnd() % 6u;
                add(kind, mode, space, stage, index, last);
            }
            for (int i = 0; i < 4; ++i) g_k.flags[i] = static_cast<std::uint8_t>(rnd() % 3u);
            g_k.time = static_cast<std::int32_t>(rnd());
            g_k.game_time = finite_float();
            g_k.vs_refs = static_cast<std::int32_t>(rnd() % 3u) - 1;
            g_k.vs_free = static_cast<std::uint8_t>(rnd() % 2u);
            g_k.room = (rnd() % 4u == 0) ? 0x10u + rnd() % 0x40u : 0x7FFF0u;
            g_k.reserve_rc = (rnd() % 4u == 0) ? 1u : 0u;
            g_k.tech_flag = static_cast<std::uint8_t>(rnd() % 2u);
            g_k.location = rnd() % 3u;
            g_k.slots = {{0, 1, 2, 3}, {0xFFFF, 0xFFFF, 0xFFFF, 0xFFFF}, {0, 0xFFFF, 0xFFFF, 0xFFFF},
                         {1, 2, 0xFFFF, 0xFFFF}, {3, 3, 3, 3}, {}, {}, {7, 0xFFFF, 0xFFFF, 0xFFFF}};
            g_k.patch_counts = {1, 2, 3, 4, 2, 1, 0, 5};
        });
    }
    add_case("window_overflow", [] {
        // 1000 matrix elements upload 0x48 bytes each: 0x11940 bytes. This is
        // more than the 0x10000 byte command buffer window of the shadow.
        // vs_refs stays positive so the vertex shader destructor does not run.
        g_k.far_list = true;
        g_k.vs_refs = 2000;
        for (int i = 0; i < 1000; ++i) add(1);
    });
    // The largest input of the timing mode (valid matrix modes 0..3).
    add_case("big", [] {
        for (int i = 0; i < 64; ++i) {
            static const std::uint32_t kinds[13] = {1, 2, 3, 4, 5, 6, 7, 8, 9, 11, 12, 4, 6};
            add(kinds[i % 13], i % 4u, i % 4u, (i % 5u == 0) ? 1u : 0u, i % 8u, 9);
        }
        for (int i = 0; i < 4; ++i) g_k.flags[i] = 1;
        g_k.slots = {{0, 1, 2, 3}, {1, 2, 3, 0}, {2, 3, 0, 1}, {3, 0, 1, 2},
                     {0, 0xFFFF, 2, 0xFFFF}, {1, 0xFFFF, 3, 0xFFFF}, {0, 1, 0xFFFF, 0xFFFF}, {2, 3, 0xFFFF, 0xFFFF}};
        g_k.patch_counts = {1, 2, 3, 4};
    });
}

/* ------------------------------------------------------------------ */
/* Runs                                                                */
/* ------------------------------------------------------------------ */

const char* const g_configs[5] = {"plain", "family", "routed", "sync", "coh"};

/* The adapter reads the mode from this variable at its first call. */
void set_mode_env(const char* value) {
#ifdef _MSC_VER
    _putenv_s("MS_NATIVE_BIND_AUTO", value);
#else
    setenv("MS_NATIVE_BIND_AUTO", value, 1);
#endif
}
void unset_mode_env() {
#ifdef _MSC_VER
    _putenv_s("MS_NATIVE_BIND_AUTO", "");
#else
    unsetenv("MS_NATIVE_BIND_AUTO");
#endif
}

struct Sha256 {
    std::uint32_t h[8];
    std::uint64_t bits;
    std::uint8_t buf[64];
    std::size_t n;
    static std::uint32_t ror(std::uint32_t x, int c) { return (x >> c) | (x << (32 - c)); }
    void init() {
        static const std::uint32_t k[8] = {0x6a09e667u, 0xbb67ae85u, 0x3c6ef372u, 0xa54ff53au,
                                           0x510e527fu, 0x9b05688cu, 0x1f83d9abu, 0x5be0cd19u};
        std::memcpy(h, k, sizeof(h));
        bits = 0;
        n = 0;
    }
    void block(const std::uint8_t* p) {
        static const std::uint32_t K[64] = {
            0x428a2f98u, 0x71374491u, 0xb5c0fbcfu, 0xe9b5dba5u, 0x3956c25bu, 0x59f111f1u, 0x923f82a4u, 0xab1c5ed5u,
            0xd807aa98u, 0x12835b01u, 0x243185beu, 0x550c7dc3u, 0x72be5d74u, 0x80deb1feu, 0x9bdc06a7u, 0xc19bf174u,
            0xe49b69c1u, 0xefbe4786u, 0x0fc19dc6u, 0x240ca1ccu, 0x2de92c6fu, 0x4a7484aau, 0x5cb0a9dcu, 0x76f988dau,
            0x983e5152u, 0xa831c66du, 0xb00327c8u, 0xbf597fc7u, 0xc6e00bf3u, 0xd5a79147u, 0x06ca6351u, 0x14292967u,
            0x27b70a85u, 0x2e1b2138u, 0x4d2c6dfcu, 0x53380d13u, 0x650a7354u, 0x766a0abbu, 0x81c2c92eu, 0x92722c85u,
            0xa2bfe8a1u, 0xa81a664bu, 0xc24b8b70u, 0xc76c51a3u, 0xd192e819u, 0xd6990624u, 0xf40e3585u, 0x106aa070u,
            0x19a4c116u, 0x1e376c08u, 0x2748774cu, 0x34b0bcb5u, 0x391c0cb3u, 0x4ed8aa4au, 0x5b9cca4fu, 0x682e6ff3u,
            0x748f82eeu, 0x78a5636fu, 0x84c87814u, 0x8cc70208u, 0x90befffau, 0xa4506cebu, 0xbef9a3f7u, 0xc67178f2u};
        std::uint32_t w[64];
        for (int i = 0; i < 16; ++i)
            w[i] = (static_cast<std::uint32_t>(p[4 * i]) << 24) | (static_cast<std::uint32_t>(p[4 * i + 1]) << 16)
                 | (static_cast<std::uint32_t>(p[4 * i + 2]) << 8) | static_cast<std::uint32_t>(p[4 * i + 3]);
        for (int i = 16; i < 64; ++i) {
            const std::uint32_t s0 = ror(w[i - 15], 7) ^ ror(w[i - 15], 18) ^ (w[i - 15] >> 3);
            const std::uint32_t s1 = ror(w[i - 2], 17) ^ ror(w[i - 2], 19) ^ (w[i - 2] >> 10);
            w[i] = w[i - 16] + s0 + w[i - 7] + s1;
        }
        std::uint32_t a = h[0], b = h[1], c = h[2], d = h[3], e = h[4], f = h[5], g = h[6], z = h[7];
        for (int i = 0; i < 64; ++i) {
            const std::uint32_t s1 = ror(e, 6) ^ ror(e, 11) ^ ror(e, 25);
            const std::uint32_t ch = (e & f) ^ (~e & g);
            const std::uint32_t t1 = z + s1 + ch + K[i] + w[i];
            const std::uint32_t s0 = ror(a, 2) ^ ror(a, 13) ^ ror(a, 22);
            const std::uint32_t maj = (a & b) ^ (a & c) ^ (b & c);
            const std::uint32_t t2 = s0 + maj;
            z = g; g = f; f = e; e = d + t1; d = c; c = b; b = a; a = t1 + t2;
        }
        h[0] += a; h[1] += b; h[2] += c; h[3] += d; h[4] += e; h[5] += f; h[6] += g; h[7] += z;
    }
    void update(const void* data, std::size_t len) {
        const std::uint8_t* q = static_cast<const std::uint8_t*>(data);
        bits += static_cast<std::uint64_t>(len) * 8;
        while (len) {
            if (n == 64) {
                block(buf);
                n = 0;
            }
            const std::size_t take = (64 - n < len) ? 64 - n : len;
            std::memcpy(buf + n, q, take);
            n += take;
            q += take;
            len -= take;
        }
    }
    std::string final() {
        const std::uint64_t length = bits;
        const std::uint8_t one = 0x80, zero = 0;
        update(&one, 1);
        while (n != 56) update(&zero, 1);
        std::uint8_t tail[8];
        for (int i = 0; i < 8; ++i) tail[i] = static_cast<std::uint8_t>(length >> (56 - 8 * i));
        update(tail, 8);
        char out[65];
        for (int i = 0; i < 8; ++i) std::snprintf(out + 8 * i, 9, "%08x", h[i]);
        return std::string(out);
    }
};

void call_entry(int target, bool native, ppu_context* ctx) {
    if (native) {
        switch (target) {
        case T_BIND: native_native_bind(ctx); break;
        case T_SET_PARAMETER: native_set_parameter(ctx); break;
        case T_SET_VECTOR: native_set_vector(ctx); break;
        case T_SET_MATRIX: native_set_matrix(ctx); break;
        case T_SET_VERTEX: native_set_vertex(ctx); break;
        default: native_set_fragment(ctx); break;
        }
    } else {
        switch (target) {
        case T_BIND: game_original_native_bind(ctx); break;
        case T_SET_PARAMETER: game_original_set_parameter(ctx); break;
        case T_SET_VECTOR: game_original_set_vector(ctx); break;
        case T_SET_MATRIX: game_original_set_matrix(ctx); break;
        case T_SET_VERTEX: game_original_set_vertex(ctx); break;
        default: game_original_set_fragment(ctx); break;
        }
    }
}

/* Builds the image of the case and the entry context. The lifted and the
 * native run of a case call this function again and get the same bytes. */
template <class F>
void prepare(const Case& c, F run) {
    g_direct = Direct{};
    apply_case(c.setup);
    ppu_context ctx = make_entry();
    if (c.target != T_BIND) {
        for (int i = 3; i <= 9; ++i) ctx.gpr[i] = g_direct.r[i];
        ctx.gpr[11] = g_direct.r[11];
        ctx.gpr[2] = (c.target == T_SET_VERTEX || c.target == T_SET_FRAGMENT) ? TOC_BASE + 0xFA68u : TOC_BASE;
        ctx.lr = 0x00D17EC7ull;
    }
    reset_counters();
    run(ctx);
}

std::string digest_run(const ppu_context& c) {
    Sha256 s;
    s.init();
    constexpr std::size_t kPage = 4096;
    static const std::uint8_t zero_page[kPage] = {};
    for (std::uint32_t off = 0; off < MEM_SIZE; off += kPage) {
        if (std::memcmp(g_mem + off, zero_page, kPage) != 0) {
            s.update(&off, sizeof(off));
            s.update(g_mem + off, kPage);
        }
    }
    static const int gprs[] = {1, 2, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31};
    for (int i : gprs) s.update(&c.gpr[i], 8);
    s.update(&c.lr, 8);
    s.update(&c.xer, 4);
    const std::uint32_t cr = c.cr & 0xFFFFFFF0u;
    s.update(&cr, 4);
    for (int i = 14; i < 32; ++i) s.update(&c.fpr[i], 8);
    for (int i = 20; i < 32; ++i) s.update(&c.vr[i], 16);
    s.update(&c.fpscr, 4);
    s.update(&c.vscr, 4);
    s.update(&c.cia, 8);
    s.update(&c.thread_id, 8);
    s.update(&c.reserve_addr, 8);
    s.update(&c.reserve_value, 8);
    s.update(&c.reserve_valid, sizeof(c.reserve_valid));
    s.update(g_fr, sizeof(g_fr));
    s.update(g_fw, sizeof(g_fw));
    s.update(g_sync, sizeof(g_sync));
    s.update(&g_coh, sizeof(g_coh));
    const std::size_t count = g_trace.size();
    s.update(&count, sizeof(count));
    for (const Event& e : g_trace) {
        s.update(&e.id, sizeof(e.id));
        s.update(&e.n, sizeof(e.n));
        s.update(e.args, sizeof(std::uint64_t) * static_cast<std::size_t>(e.n));
        s.update(&e.nw, sizeof(e.nw));
        s.update(e.words, sizeof(std::uint32_t) * static_cast<std::size_t>(e.nw));
        s.update(&e.stack, sizeof(e.stack));
    }
    return s.final();
}

#if MOTORSTORM_BIND_AUTO_HAS_LIFTED
/* The lifted frames below STACK_TOP. The deepest chain is BindAutoParams
 * (0xB0), SetParameter (0xA0), SetFragment (0xD0), and a callee frame. The
 * native code writes these bytes only at a call-out. stack_hash compares
 * them there. */
constexpr std::size_t DEAD_STACK_LO = STACK_TOP - 0x340u;
constexpr std::size_t DEAD_STACK_HI = STACK_TOP;

bool live_memory_equal() {
    return std::memcmp(g_lifted_mem, g_mem, DEAD_STACK_LO) == 0 &&
           std::memcmp(g_lifted_mem + DEAD_STACK_HI, g_mem + DEAD_STACK_HI, MEM_SIZE - DEAD_STACK_HI) == 0;
}

void show_memory_diffs(std::string& text) {
    int shown = 0;
    char line[160];
    for (std::size_t i = 0; i < MEM_SIZE && shown < 4; ++i) {
        if (i >= DEAD_STACK_LO && i < DEAD_STACK_HI) continue;
        if (g_mem[i] == g_lifted_mem[i] || (i && g_mem[i - 1] != g_lifted_mem[i - 1])) continue;
        std::snprintf(line, sizeof(line), " memory 0x%06x lifted=%02x native=%02x", static_cast<unsigned>(i),
                      g_lifted_mem[i], g_mem[i]);
        text += line;
        ++shown;
    }
}

int run_compare() {
    g_trace_enabled = true;
    g_internal_trace = false;
    g_bind_auto_trace_on = false;
    int bad = 0;
    for (const char* config : g_configs) {
        set_config(config);
        for (const Case& c : g_cases) {
            ppu_context lifted{}, native{};
            std::string diff;
            std::uint64_t counts[kCounts] = {};
            prepare(c, [&](ppu_context& ctx) {
                call_entry(c.target, false, &ctx);
                lifted = ctx;
                take_counts(counts);
            });
            std::memcpy(g_lifted_mem, g_mem, MEM_SIZE);
            const std::vector<Event> lifted_trace = g_trace;
            prepare(c, [&](ppu_context& ctx) { call_entry(c.target, true, &ctx); native = ctx; });
            std::uint64_t native_counts[kCounts] = {};
            take_counts(native_counts);
            if (!live_memory_equal()) {
                diff = "memory";
                show_memory_diffs(diff);
            } else if (!compare_regs(lifted, native, diff)) {
            } else if (!compare_trace(lifted_trace, g_trace, diff)) {
            } else if (!compare_route_counts(config, counts, native_counts, diff)) {
            }
            if (!diff.empty()) {
                ++bad;
                if (bad <= 40) std::printf("DIFF config=%s case=%s%s\n", config, c.name.c_str(), diff.c_str());
            }
        }
    }
    std::printf("compare cases=%zu configs=5 diffs=%d\n", g_cases.size(), bad);
    return bad ? 1 : 0;
}
#endif

int run_digest(const char* path) {
    g_trace_enabled = true;
    g_internal_trace = true;
    g_bind_auto_trace_on = true;
    const bool off = std::strcmp(path, "off") == 0;
    if (off) set_mode_env("off");
    for (const char* config : g_configs) {
        set_config(config);
        std::string json = "{\"mode\":\"digest\",\"path\":\"" + std::string(path) + "\",\"config\":\"" + config + "\",\"cases\":{";
        bool first = true;
        for (const Case& c : g_cases) {
            if (off && c.target != T_BIND) continue;
            std::string hex;
            prepare(c, [&](ppu_context& ctx) {
                if (off) native_bind_auto(&ctx);
                else call_entry(c.target, true, &ctx);
                hex = digest_run(ctx);
            });
            if (!first) json += ",";
            first = false;
            json += "\"" + c.name + "\":\"" + hex + "\"";
        }
        json += "}}";
        std::printf("%s\n", json.c_str());
    }
    return 0;
}

/* Mode "counters": calls of the entry with a mode of the environment. The
 * output counts the calls that reach game_original_bind_auto. */
int run_counters(const char* mode, int calls) {
    set_mode_env(mode);
    g_trace_enabled = false;
    g_bind_auto_trace_on = false;
    int original = 0;
    int done = 0;
    std::size_t i = 0;
    while (done < calls) {
        const Case& c = g_cases[i];
        i = (i + 1) % g_cases.size();
        if (c.target != T_BIND) continue;
        prepare(c, [&](ppu_context& ctx) {
            native_bind_auto(&ctx);
            original += static_cast<int>(g_original_calls);
        });
        ++done;
    }
    std::printf("counters mode=%s calls=%d original_calls=%d\n", mode, done, original);
    return 0;
}

#if MOTORSTORM_BIND_AUTO_HAS_LIFTED
/* Mode "shadow": the shadow run ends with the lifted body on the original
 * state. The result must equal the lifted run. The adapter prints its own
 * counters. */
int run_shadow() {
    set_mode_env("shadow");
    g_trace_enabled = false;
    g_bind_auto_trace_on = false;
    int bad = 0;
    std::size_t ran = 0;
    for (const char* config : g_configs) {
        set_config(config);
        for (const Case& c : g_cases) {
            if (c.target != T_BIND) continue;
            ++ran;
            ppu_context reference{};
            prepare(c, [&](ppu_context& ctx) { game_original_native_bind(&ctx); reference = ctx; });
            std::memcpy(g_lifted_mem, g_mem, MEM_SIZE);
            ppu_context actual{};
            prepare(c, [&](ppu_context& ctx) { native_bind_auto(&ctx); actual = ctx; });
            std::string diff;
            if (!live_memory_equal()) {
                diff = "memory";
                show_memory_diffs(diff);
            } else if (!compare_regs(reference, actual, diff)) {
            }
            if (!diff.empty()) {
                ++bad;
                if (bad <= 20) std::printf("DIFF config=%s case=%s%s\n", config, c.name.c_str(), diff.c_str());
            }
        }
    }
    std::printf("shadow cases=%zu configs=5 diffs=%d\n", ran / 5, bad);
    return bad ? 1 : 0;
}
#endif

/* Mode "shadow_abort": cases that reach a lifted callee or an unknown jump
 * target. The shadow run stops before the call. Nothing of the native run is
 * verified, so the adapter must run game_original_bind_auto once on the
 * entry state and count a fallback. The result must equal the reference run
 * of game_original_bind_auto. Without the lifted tree the stub writes the
 * link register slot only. */
int run_shadow_abort() {
    set_mode_env("shadow");
    g_trace_enabled = false;
    g_bind_auto_trace_on = false;
    set_config("plain");
    int bad = 0;
    const char* names[] = {"vs_refs0", "kind1_mode5", "reserve_vs", "reserve_fs_fail", "unknown_target"};
    for (const char* name : names) {
        auto it = std::find_if(g_cases.begin(), g_cases.end(),
                               [name](const Case& c) { return c.name == name; });
        if (it == g_cases.end()) {
            std::printf("shadow_abort missing case %s\n", name);
            return 2;
        }
        ppu_context reference{};
        prepare(*it, [&](ppu_context& ctx) { game_original_bind_auto(&ctx); reference = ctx; });
        std::memcpy(g_lifted_mem, g_mem, MEM_SIZE);
        ppu_context actual{};
        prepare(*it, [&](ppu_context& ctx) { native_bind_auto(&ctx); actual = ctx; });
        std::string diff;
        if (std::memcmp(g_lifted_mem, g_mem, MEM_SIZE) != 0) diff = "memory";
#if MOTORSTORM_BIND_AUTO_HAS_LIFTED
        else if (!compare_regs(reference, actual, diff)) {
        }
#endif
        if (g_original_calls != 1) diff += " original_calls";
        if (!diff.empty()) {
            ++bad;
            std::printf("DIFF shadow_abort case=%s%s original_calls=%llu\n", name, diff.c_str(),
                        static_cast<unsigned long long>(g_original_calls));
        }
    }
    std::printf("shadow_abort cases=5 diffs=%d\n", bad);
    return bad ? 1 : 0;
}

#if !MOTORSTORM_BIND_AUTO_HAS_LIFTED
/* Mode "shadow_mismatch": without the lifted tree, game_original_bind_auto is
 * a no-op stub, so a non-aborting case in shadow mode must report a mismatch. */
int run_shadow_mismatch() {
    set_mode_env("shadow");
    g_trace_enabled = false;
    g_bind_auto_trace_on = false;
    set_config("plain");
    auto it = std::find_if(g_cases.begin(), g_cases.end(), [](const Case& c) { return c.name == "kind11"; });
    if (it == g_cases.end()) return 2;
    prepare(*it, [](ppu_context& ctx) { native_bind_auto(&ctx); });
    std::printf("shadow_mismatch original_calls=%llu\n", static_cast<unsigned long long>(g_original_calls));
    return g_original_calls == 1 ? 0 : 1;
}
#endif

const Case* find_case(const char* name) {
    const auto it = std::find_if(g_cases.begin(), g_cases.end(),
                                 [name](const Case& c) { return c.name == name; });
    return it == g_cases.end() ? nullptr : &*it;
}

/* Mode "shadow_policy": the memory policy of the shadow. Each refused call
 * must run game_original_bind_auto once and count a fallback. The two
 * allowed calls must be compared. The adapter prints its counters.
 * The fixture memory is 4 MiB. The lifted body cannot run on an entry in
 * the MMIO range or in the LV1 alias window, so those two probes run
 * without the lifted tree only. */
int run_shadow_policy() {
    set_mode_env("shadow");
    g_trace_enabled = false;
    g_bind_auto_trace_on = false;
    set_config("plain");
    struct Probe {
        const char* name;
        const char* case_name;
        std::function<void()> policy;
        std::uint64_t r3;   // the entry r3; 0 keeps the technique of the case
        bool refused;
    };
    if (find_case("empty") == nullptr || find_case("kind11") == nullptr ||
        find_case("window_overflow") == nullptr) {
        std::printf("shadow_policy missing case\n");
        return 2;
    }
    const auto arm_line = [](std::uint32_t a) {
        const std::uint32_t line = a >> PPU_FM_COH_LINE_SHIFT;
        g_spu_coh_bitmap[line >> 3] |= static_cast<unsigned char>(1u << (line & 7));
        g_spu_coh_armed = 1;
    };
#if PPU_FM4
    constexpr std::uint32_t kSlowR = PPU_FM_K_SLOW_R;
    constexpr std::uint32_t kSlowW = PPU_FM_K_SLOW_W;
#else
    constexpr std::uint32_t kSlowR = PPU_FM_K_READ;
    constexpr std::uint32_t kSlowW = PPU_FM_K_WRITE;
#endif
    std::vector<Probe> probes;
    const auto refused = [&](const char* name, const char* case_name, std::function<void()> policy,
                             std::uint64_t r3 = 0) {
        probes.push_back(Probe{name, case_name, std::move(policy), r3, true});
    };
    const auto allowed = [&](const char* name, std::function<void()> policy) {
        probes.push_back(Probe{name, "empty", std::move(policy), 0, false});
    };
    refused("slow", "empty", [] { ppu_fm_slow = PPU_FM_S_ALL; });
    refused("null_page", "empty", [] {}, 0x8000u);
#if !MOTORSTORM_BIND_AUTO_HAS_LIFTED
    refused("mmio_page", "empty", [] {}, 0xE0001000ull);
    refused("alias_page", "empty", [] {}, 0x45001000ull);
#endif
    refused("past_vm_page", "empty", [] { ppu_vm_size = TECH_BASE + 0x800u; });
    refused("refpoll_page", "kind11", [] { ppu_hle_inject_base = CMD_BUF - 0x2008u; });
#if PPU_FM4
    refused("sync_bit_page", "empty", [] { ppu_fm_kind[TECH_BASE >> 12] = PPU_FM_K_SYNC; });
    refused("alias_bit_page", "empty", [] {
        ppu_fm_kind[TECH_BASE >> 12] = static_cast<unsigned char>(PPU_FM_K_ALIAS | PPU_FM_K_READ);
    });
#endif
    refused("read_sync_page", "empty", [] {
        vm_read_sync_any = 1;
        vm_read_sync_pages[TECH_BASE >> 12] = 1;
    });
    refused("coherence_line", "kind11", [&arm_line] { arm_line(VS_SHADER + 0x20u); });
    refused("window", "window_overflow", [] {});
    allowed("slow_route_bits", [] {
        for (std::size_t i = 0; i < sizeof(ppu_fm_kind); ++i)
            ppu_fm_kind[i] = static_cast<std::uint8_t>(kSlowR | kSlowW);
    });
    allowed("coherence_other_page", [&arm_line] { arm_line(0x00380000u); });
    allowed("spin_det", [] { ppu_fm_spin_det = 1; });

    int bad = 0;
    for (const Probe& probe : probes) {
        const Case* pc = find_case(probe.case_name);
        probe.policy();
        prepare(*pc, [&](ppu_context& ctx) {
            if (probe.r3) {
                if (probe.r3 + 0x100u <= MEM_SIZE) std::memcpy(g_mem + probe.r3, g_mem + TECH_BASE, 0x100);
                ctx.gpr[3] = probe.r3;
            }
            native_bind_auto(&ctx);
        });
        set_config("plain");
        ppu_vm_size = MEM_SIZE;
        ppu_hle_inject_base = 0;
        ppu_fm_spin_det = 0;
        if (g_original_calls != 1) {
            ++bad;
            std::printf("DIFF shadow_policy probe=%s original_calls=%llu\n", probe.name,
                        static_cast<unsigned long long>(g_original_calls));
        }
    }
    /* The MMIO range and the LV1 alias window lie past the fixture memory.
     * Each base passes all other rules of the policy. The rule check calls
     * the policy function: the rule alone must refuse the base. A VM size of
     * 0 disables the rule for pages past the end of the VM. */
    struct Rule {
        const char* name;
        std::uint32_t vm_size;
        std::uint32_t base;
    };
    const Rule rules[] = {
        {"mmio_range", 0u, 0xE0001000u},
        {"lv1_alias_window", 0x60000000u, 0x45001000u},
    };
    for (const Rule& rule : rules) {
        ppu_vm_size = rule.vm_size;
        if (native_bind_auto_plain_page(rule.base)) {
            ++bad;
            std::printf("DIFF shadow_policy rule=%s page_accepted\n", rule.name);
        }
    }
    ppu_vm_size = MEM_SIZE;
    std::printf("shadow_policy probes=%zu refused=%zu diffs=%d\n", probes.size(),
                probes.size() - 3, bad);
    return bad ? 1 : 0;
}

/* Mode "shadow_edges": the write set, the read set, and the output ranges
 * of the shadow. The adapter prints its counters at call 1, 2, and 4.
 *   untouched_byte: the lifted body changes a byte beside a written byte.
 *     The native run does not read or write it.
 *   missing_write: the lifted body changes a byte of the command buffer
 *     window. The native run does not write it.
 *   wrong_byte: the lifted body changes a byte of the write set of the
 *     native run.
 *   unstable_after: a byte of the read set changes during the lifted run.
 *   unstable_before: a byte of the read set changes during the native run.
 *     The native code read the byte and wrote its copy before the change.
 * The last two calls are unstable: the adapter does not compare them and
 * does not count a mismatch. */
int run_shadow_edges() {
    set_mode_env("shadow");
    g_trace_enabled = false;
    set_config("plain");
    const struct Probe {
        const char* name;
        const char* case_name;
        ReferenceHook hook;
    } probes[] = {
        {"untouched_byte", "kind11", H_UNTOUCHED},
        {"missing_write", "empty", H_MISSING},
        {"wrong_byte", "empty", H_WRONG_BYTE},
        {"unstable_after", "empty", H_UNSTABLE_AFTER},
    };
    int bad = 0;
    const auto note = [&](const char* name) {
        if (g_original_calls != 1) {
            ++bad;
            std::printf("DIFF shadow_edges probe=%s original_calls=%llu\n", name,
                        static_cast<unsigned long long>(g_original_calls));
        }
    };
    for (const auto& probe : probes) {
        const Case* pc = find_case(probe.case_name);
        if (pc == nullptr) {
            std::printf("shadow_edges missing case %s\n", probe.case_name);
            return 2;
        }
        g_reference_hook = probe.hook;
        prepare(*pc, [](ppu_context& ctx) { native_bind_auto(&ctx); });
        g_reference_hook = H_NONE;
        note(probe.name);
    }
    {
        const Case* pc = find_case("kind4_lazy1");
        if (pc == nullptr) return 2;
        g_bind_auto_trace_on = true;
        g_trace_hook_event = 4;  // after kind 4 read and cleared STATE_BASE + 0x1A
        prepare(*pc, [](ppu_context& ctx) { native_bind_auto(&ctx); });
        g_bind_auto_trace_on = false;
        g_trace_hook_event = -1;
        note("unstable_before");
    }
    std::printf("shadow_edges probes=%zu diffs=%d\n", std::size(probes) + 1, bad);
    return bad ? 1 : 0;
}

/* Mode "shadow_refused" (N1): a shadow run that refuses the read of the list
 * end must stop at once, run game_original_bind_auto once on the entry state
 * and count a fallback. The result must equal the lifted run. */
int run_shadow_refused() {
    set_mode_env("shadow");
    g_trace_enabled = false;
    g_bind_auto_trace_on = false;
    set_config("plain");
    const Case* pc = find_case("kind0");
    if (pc == nullptr) return 2;
    ppu_context reference{}, actual{};
    prepare(*pc, [&](ppu_context& ctx) { refused_end_input(ctx); game_original_bind_auto(&ctx); reference = ctx; });
    refused_end_done();
    std::memcpy(g_lifted_mem, g_mem, MEM_SIZE);
    prepare(*pc, [&](ppu_context& ctx) { refused_end_input(ctx); native_bind_auto(&ctx); actual = ctx; });
    refused_end_done();
    const bool memory = std::memcmp(g_lifted_mem, g_mem, MEM_SIZE) == 0;
    bool exact = memory && g_original_calls == 1;
#if MOTORSTORM_BIND_AUTO_HAS_LIFTED
    exact = exact && std::memcmp(&reference, &actual, sizeof(actual)) == 0;
#endif
    std::printf("shadow_refused memory_equal=%d original_calls=%llu\n", memory ? 1 : 0,
                static_cast<unsigned long long>(g_original_calls));
    return exact ? 0 : 1;
}
/* Mode "native_refused" (N1): the same input in native mode. Native mode
 * reads through the lean gate and does not refuse the page, so the call does
 * not reach game_original_bind_auto. */
int run_native_refused() {
    set_mode_env("native");
    g_trace_enabled = false;
    g_bind_auto_trace_on = false;
    set_config("plain");
    const Case* pc = find_case("kind0");
    if (pc == nullptr) return 2;
#if MOTORSTORM_BIND_AUTO_HAS_LIFTED
    ppu_context reference{}, actual{};
    prepare(*pc, [&](ppu_context& ctx) { refused_end_input(ctx); game_original_bind_auto(&ctx); reference = ctx; });
    refused_end_done();
    std::memcpy(g_lifted_mem, g_mem, MEM_SIZE);
    prepare(*pc, [&](ppu_context& ctx) { refused_end_input(ctx); native_bind_auto(&ctx); actual = ctx; });
    refused_end_done();
    std::string diff;
    const bool memory = live_memory_equal();
    const bool registers = compare_regs(reference, actual, diff);
    std::printf("native_refused live_memory_equal=%d contract_equal=%d original_calls=%d\n", memory ? 1 : 0,
                registers ? 1 : 0, static_cast<int>(g_original_calls));
    return memory && registers && g_original_calls == 0 ? 0 : 1;
#else
    prepare(*pc, [&](ppu_context& ctx) { refused_end_input(ctx); native_bind_auto(&ctx); });
    refused_end_done();
    std::printf("native_refused original_calls=%d\n", static_cast<int>(g_original_calls));
    return g_original_calls == 0 ? 0 : 1;
#endif
}

/* Mode "shadow_foreign" (N2): a write of another writer to a byte of the
 * state or technique object that this lifted operation does not own must not
 * count as a mismatch. */
int run_shadow_foreign() {
    set_mode_env("shadow");
    g_trace_enabled = false;
    g_bind_auto_trace_on = false;
    set_config("plain");
    const struct Probe {
        const char* name;
        const char* case_name;
        ReferenceHook hook;
    } probes[] = {
        {"foreign_state_empty", "empty", H_FOREIGN_STATE},
        {"foreign_tech_empty", "empty", H_FOREIGN_TECH},
#if MOTORSTORM_BIND_AUTO_HAS_LIFTED
        {"foreign_state_kind11", "kind11", H_FOREIGN_STATE},
        {"foreign_tech_kind11", "kind11", H_FOREIGN_TECH},
#endif
    };
    int bad = 0;
    for (const auto& probe : probes) {
        const Case* pc = find_case(probe.case_name);
        if (pc == nullptr) return 2;
        g_reference_hook = probe.hook;
        prepare(*pc, [](ppu_context& ctx) { native_bind_auto(&ctx); });
        g_reference_hook = H_NONE;
        if (g_original_calls != 1) {
            ++bad;
            std::printf("DIFF shadow_foreign probe=%s original_calls=%llu\n", probe.name,
                        static_cast<unsigned long long>(g_original_calls));
        }
    }
    std::printf("shadow_foreign probes=%zu diffs=%d\n", std::size(probes), bad);
    return bad ? 1 : 0;
}

/* Mode "shadow_missing_rw" (N3): case kind4_lazy1 reads and clears
 * STATE_BASE + 0x1A. A missing native clear must report a mismatch, not an
 * unstable input. */
int run_shadow_missing_rw() {
    set_mode_env("shadow");
    g_trace_enabled = false;
    g_bind_auto_trace_on = false;
    set_config("plain");
    const Case* pc = find_case("kind4_lazy1");
    if (pc == nullptr) return 2;
    prepare(*pc, [](ppu_context& ctx) { native_bind_auto(&ctx); });
    std::printf("shadow_missing_rw lifted_flag=%u original_calls=%llu\n",
                static_cast<unsigned>(rd8(g_mem, STATE_BASE + 0x1Au)),
                static_cast<unsigned long long>(g_original_calls));
    return g_original_calls == 1 ? 0 : 1;
}

/* Mode "switch": the value of the environment variable at the first call. */
int run_switch(const char* value) {
    if (std::strcmp(value, "unset") == 0)
        unset_mode_env();
    else
        set_mode_env(value);
    const Case& c = g_cases.front();
    try {
        prepare(c, [](ppu_context& ctx) { native_bind_auto(&ctx); });
    } catch (const std::exception& e) {
        std::printf("switch value=%s exception=%s\n", value, e.what());
        return 0;
    }
    std::printf("switch value=%s exception=none\n", value);
    return 0;
}

/* Mode "time": the largest input through the lifted body and through the
 * native body. Three warm-up runs and 20 measured runs for each path, the
 * same input bytes for each run, the median of a steady clock. */
#if MOTORSTORM_BIND_AUTO_HAS_LIFTED
int run_time() {
    auto it = std::find_if(g_cases.begin(), g_cases.end(), [](const Case& c) { return c.name == "big"; });
    if (it == g_cases.end()) return 2;
    const Case& c = *it;
    set_config("plain");
    set_mode_env("native");
    g_trace_enabled = false;
    g_internal_trace = false;
    g_bind_auto_trace_on = false;
    ppu_context entry{};
    prepare(c, [&](ppu_context& x) { entry = x; });
    std::memcpy(g_lifted_mem, g_mem, MEM_SIZE);
    const auto restore = [&]() {
        // Restore only the mutable regions (CMD_CTX..VALUES, CMD_BUF, stack).
        std::memcpy(g_mem + CMD_CTX, g_lifted_mem + CMD_CTX, 0x10000u);
        std::memcpy(g_mem + CMD_BUF, g_lifted_mem + CMD_BUF, 0x10000u);
        std::memcpy(g_mem + STACK_TOP - 0x1000u, g_lifted_mem + STACK_TOP - 0x1000u, 0x1040u);
    };
    std::vector<double> lifted_us, native_us;
    for (int rep = -3; rep < 20; ++rep) {
        restore();
        ppu_context ctx = entry;
        auto t0 = std::chrono::steady_clock::now();
        game_original_native_bind(&ctx);
        auto t1 = std::chrono::steady_clock::now();
        if (rep >= 0)
            lifted_us.push_back(std::chrono::duration<double, std::micro>(t1 - t0).count());
        restore();
        ctx = entry;
        t0 = std::chrono::steady_clock::now();
        native_bind_auto(&ctx);
        t1 = std::chrono::steady_clock::now();
        if (rep >= 0)
            native_us.push_back(std::chrono::duration<double, std::micro>(t1 - t0).count());
    }
    const auto median = [](std::vector<double>& v) {
        std::sort(v.begin(), v.end());
        return (v[v.size() / 2 - 1] + v[v.size() / 2]) * 0.5;
    };
    const double l = median(lifted_us), n = median(native_us);
    std::printf("[native-bind-auto] time case=%s calls=20 lifted_us=%.3f native_us=%.3f ratio=%.3f\n",
                c.name.c_str(), l, n, l / n);
    return 0;
}
#endif

}  // namespace

#if defined(_WIN32)
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
/* A fault of the port stops the run with a line that names the code and
 * the address. The check script fails on the exit code 3. */
int crash_filter(void* info) {
    const EXCEPTION_POINTERS* e = static_cast<const EXCEPTION_POINTERS*>(info);
    const auto base = reinterpret_cast<std::uint64_t>(GetModuleHandleW(nullptr));
    const auto where = reinterpret_cast<std::uint64_t>(e->ExceptionRecord->ExceptionAddress);
    std::printf("crash code=0x%08lx rva=0x%llx data=0x%llx", static_cast<unsigned long>(e->ExceptionRecord->ExceptionCode),
                static_cast<unsigned long long>(where - base),
                static_cast<unsigned long long>(e->ExceptionRecord->ExceptionInformation[1]));
    if (e->ExceptionRecord->NumberParameters >= 2 && e->ExceptionRecord->ExceptionInformation[0] == 0) {
        const auto ea = static_cast<std::uint32_t>(e->ExceptionRecord->ExceptionInformation[1] -
                                                   reinterpret_cast<std::uint64_t>(vm_base));
        std::printf(" guest_ea=0x%x", ea);
    }
    std::printf("\n");
    /* The last trace events name the port step that faulted. */
    for (std::size_t i = g_trace.size() > 8 ? g_trace.size() - 8 : 0; i < g_trace.size(); ++i) {
        std::printf("  event id=%d", g_trace[i].id);
        for (int k = 0; k < g_trace[i].n; ++k)
            std::printf(" %llx", static_cast<unsigned long long>(g_trace[i].args[k]));
        std::printf("\n");
    }
    std::fflush(stdout);
    return EXCEPTION_EXECUTE_HANDLER;
}
int run_guarded(int (*fn)()) {
    __try {
        return fn();
    } __except (crash_filter(GetExceptionInformation())) {
        return 3;
    }
}
#else
int run_guarded(int (*fn)()) { return fn(); }
#endif

/* Mode "one": the native run of one case with its trace events. */
int run_one(const char* name) {
    auto it = std::find_if(g_cases.begin(), g_cases.end(), [name](const Case& c) { return c.name == name; });
    if (it == g_cases.end()) {
        std::printf("one missing case %s\n", name);
        return 2;
    }
    set_config("plain");
    g_trace_enabled = true;
    g_internal_trace = true;
    g_bind_auto_trace_on = true;
    prepare(*it, [&](ppu_context& ctx) { call_entry(it->target, true, &ctx); });
    for (const Event& e : g_trace) {
        std::printf("event id=%d", e.id);
        for (int k = 0; k < e.n; ++k) std::printf(" %llx", static_cast<unsigned long long>(e.args[k]));
        if (e.nw) {
            std::printf(" words:");
            for (int k = 0; k < e.nw; ++k) std::printf(" %08x", e.words[k]);
        }
        if (e.stack) std::printf(" stack=%016llx", static_cast<unsigned long long>(e.stack));
        std::printf("\n");
    }
    std::printf("one case=%s events=%zu put=%x refcount=%x\n", name, g_trace.size(), rd32(g_mem, CMD_CTX + 8),
                rd32(g_mem, VS_SHADER + 0x20));
    return 0;
}

int usage() {
    std::printf("usage: native_bind_auto_fixture compare|digest native|off|counters <mode> <calls>|shadow|"
                "shadow_abort|shadow_policy|shadow_edges|shadow_refused|native_refused|shadow_foreign|"
                "shadow_missing_rw|switch <value>|time|"
                "one <case>|list|route_selftest|reg_selftest\n");
    return 2;
}

// Arguments of the modes that take them.
const char* g_digest_path = "";
const char* g_counters_mode = "";
int g_counters_calls = 0;
const char* g_switch_value = "";

#if !MOTORSTORM_BIND_AUTO_HAS_LIFTED
/* Without a lifted tree the lifted bodies are not available. */
void game_original_native_bind(ppu_context*) { std::fputs("no lifted tree\n", stderr); std::abort(); }
void game_original_set_parameter(ppu_context*) { std::fputs("no lifted tree\n", stderr); std::abort(); }
void game_original_set_vector(ppu_context*) { std::fputs("no lifted tree\n", stderr); std::abort(); }
void game_original_set_matrix(ppu_context*) { std::fputs("no lifted tree\n", stderr); std::abort(); }
void game_original_set_vertex(ppu_context*) { std::fputs("no lifted tree\n", stderr); std::abort(); }
void game_original_set_fragment(ppu_context*) { std::fputs("no lifted tree\n", stderr); std::abort(); }
#endif

int main(int argc, char** argv) {
    if (argc < 2) return usage();
    const std::string mode = argv[1];
    build_cases();
    if (mode == "list") {
        for (const Case& c : g_cases) std::printf("%s\n", c.name.c_str());
        return 0;
    }
    if (mode == "compare") {
#if MOTORSTORM_BIND_AUTO_HAS_LIFTED
        return run_guarded(run_compare);
#else
        std::fputs("compare needs the lifted tree\n", stderr);
        return 2;
#endif
    }
    if (mode == "digest" && argc >= 3) {
        g_digest_path = argv[2];
        return run_guarded([] { return run_digest(g_digest_path); });
    }
    if (mode == "counters" && argc >= 4) {
        g_counters_mode = argv[2];
        g_counters_calls = std::atoi(argv[3]);
        return run_guarded([] { return run_counters(g_counters_mode, g_counters_calls); });
    }
    if (mode == "shadow") {
#if MOTORSTORM_BIND_AUTO_HAS_LIFTED
        return run_guarded(run_shadow);
#else
        std::fputs("shadow needs the lifted tree\n", stderr);
        return 2;
#endif
    }
    if (mode == "shadow_abort") return run_guarded(run_shadow_abort);
    if (mode == "shadow_refused") return run_guarded(run_shadow_refused);
    if (mode == "native_refused") return run_guarded(run_native_refused);
    if (mode == "shadow_foreign") return run_guarded(run_shadow_foreign);
    if (mode == "shadow_missing_rw") return run_guarded(run_shadow_missing_rw);
    if (mode == "shadow_policy") return run_guarded(run_shadow_policy);
    if (mode == "shadow_edges") return run_guarded(run_shadow_edges);
    if (mode == "route_selftest") return run_guarded(run_route_selftest);
    if (mode == "reg_selftest") return run_guarded(run_reg_selftest);
    if (mode == "shadow_mismatch") {
#if !MOTORSTORM_BIND_AUTO_HAS_LIFTED
        return run_guarded(run_shadow_mismatch);
#else
        std::fputs("shadow_mismatch is only for non-lifted builds\n", stderr);
        return 2;
#endif
    }
    if (mode == "switch" && argc >= 3) {
        g_switch_value = argv[2];
        return run_guarded([] { return run_switch(g_switch_value); });
    }
    if (mode == "one" && argc >= 3) {
        g_switch_value = argv[2];
        return run_guarded([] { return run_one(g_switch_value); });
    }
    if (mode == "time") {
#if MOTORSTORM_BIND_AUTO_HAS_LIFTED
        return run_guarded(run_time);
#else
        std::fputs("time needs the lifted tree\n", stderr);
        return 2;
#endif
    }
    return usage();
}
