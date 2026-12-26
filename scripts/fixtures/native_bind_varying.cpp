// Authored model of the lifted Technique::BindVaryingParams 0x7B9A08 and of
// the lifted functions that it calls, with a small host world. The file
// contains no guest code. scripts/check_native_bind_varying.py compiles it
// with src/motorstorm/bind_varying.cpp. With MOTORSTORM_BIND_VARYING_REAL_LIFTED
// the lifted functions come from the lifted tree that the check names, and
// the model below is not compiled.
//
// argv[1] selects the mode of the adapter. MS_NATIVE_BIND_VARYING must hold
// the same mode in the environment.
//   reference  0       The adapter calls the lifted route of each case.
//   native     1       The native entry runs directly through the per-access
//                      lean gate (ppu_fm_read8/32, ppu_fm_write32). Only a
//                      global diagnostic or spin-detector switch falls back to
//                      the lifted route before the first write.
//   shadow     shadow  The lifted route runs, then the native entry on the
//                      same input. The lifted result is the result of the case.
//   cap        shadow  Two calls on a 3.5 MiB real-guest command buffer: one
//                      that fits in the 64 KiB window and compares, and one
//                      that writes past the window and counts shadow_overflow.
//   mismatch   shadow  Nine calls where the lifted route perturbs one
//                      observable register or reservation field each so shadow
//                      mode reports and counts every mismatch and keeps the
//                      lifted result.
//   switch     2       One call inside a try block. The program prints the
//                      message of the exception.
//   report     1       Five calls. The counter line comes at 1, 2 and 4 calls
//                      and at exit.
//   time       1       The largest case through the lifted route and through
//                      the native entry: 20 timed calls on each after 3
//                      warm-up calls, with the same input bytes before each
//                      call.
#include <algorithm>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <exception>
#include <string>
#include <vector>

#ifdef MOTORSTORM_BIND_VARYING_REAL_LIFTED
#include "ppu_recomp.h"
#else
#define MOTORSTORM_BIND_VARYING_HARNESS_DEFS 1
#include "native_bind_varying_api.h"
#endif

void native_bind_varying(ppu_context*);
void func_007B9A08(ppu_context*);

#if defined(_WIN32)
extern "C" __declspec(dllimport) void* __stdcall VirtualAlloc(void*, std::size_t, std::uint32_t, std::uint32_t);
#else
#include <sys/mman.h>
#include <unistd.h>
#endif

extern "C" {
PPU_THREAD_LOCAL void (*g_trampoline_fn)(void*);
std::uint8_t* vm_base = nullptr;
std::uint32_t ppu_vm_size = 0;
volatile std::uint32_t ppu_fm_slow = 0, ppu_fm_spin_det = 0;
unsigned char ppu_fm_kind[PPU_FM_PAGES];
volatile int g_spu_coh_armed = 0;
unsigned char g_spu_coh_bitmap[PPU_FM_COH_BITMAP_BYTES];
}

namespace {
void fail(const char* message) {
    std::fprintf(stderr, "FAIL: %s\n", message);
    std::exit(1);
}

/* The guest memory: three arenas below vm_base. The data of each case is
 * big-endian in the arena of the case. */
constexpr std::uint64_t guest_reserve = 0x50000000;
constexpr std::uint32_t arena_size = 0x17000;
constexpr std::uint32_t low_arena = 0x00020000;                          // below the alias window
constexpr std::uint32_t heap_arena = 0x4A100000;                         // inside [0x45000000, 0x50000000)
constexpr std::uint32_t mirror_arena = heap_arena - PPU_FM_ALIAS_DELTA;  // its primary address
constexpr std::uint32_t arena_count = 3;
constexpr std::uint32_t big_vector_arena = 0x40900000;                   // host IO space for large binding vectors
constexpr std::uint32_t big_vector_size = 0x10000;
constexpr std::uint32_t cmd_arena = 0x40914000;                          // host IO command buffer (GcKernel::Initialise)
constexpr std::uint32_t cmd_arena_size = 0x381000;
constexpr std::uint32_t cmd_start = 0x409140C0;                          // ioAddr + 0x140C0 real buffer base
constexpr std::uint32_t cmd_real_room = 0x0037FFFC;                      // (0x380000 & ~3) - 4 real free suffix
constexpr std::uint32_t cmd_snapshot_size = 0x20000;                     // covers 64 KiB window plus overflow tail

/* The objects of a case, as offsets in the arena of the case. */
constexpr std::uint32_t
    self_at = 0x0000,          // the technique: +0x20 the renderer, +0xDC the varying parameters
    varying_at = self_at + 0xDC,  // +4 the pointer of the binding vector, +8 its end
    stream_at = 0x0100,        // two objects of 0x100 bytes: the records of the next call
    old_at = 0x0300,           // the two objects of the current records
    render_at = 0x0500,        // the renderer: the stream records are at +0x2A4 + stream * 8
    free_page = 0x1000,        // no object of a case is in this page
    state_at = 0x2000,         // the stream states, 0x1000 bytes apart
    records_at = 0x5000,       // 64 attribute records of 24 bytes
    vector_at = 0x7000,        // the binding vector: elements of 12 bytes
    second_at = 0x8800,        // the second binding vector of the handler that rebinds
    descriptors_at = 0x9000,   // 64 descriptors of 0x40 bytes: +0x38 the usage, +0x3C the index
    formats_at = 0xA000,       // 64 format records of 8 bytes: +4, +5 and +6 are the format bytes
    command_at = 0xB000,       // the command context
    alternate_at = 0xB100,     // the second command context: the context of the last command
    opd_at = 0xB200,           // the OPD of the handler
    buffer_at = 0xC000,        // the command buffer
    buffer_bytes = 0x2000,
    alternate_buffer_at = 0xE000,
    replacement_buffer_at = 0xE800,  // replacement command buffer for reserve-replace handler
    toc_at = 0x10000,          // +0x6228 the command context, +0x6268 the context of the last command
    stack_at = 0x16F00;        // r1 at the entry

/* The command context of the fixture: +4 the limit, +8 the write pointer, +0xC
 * the OPD of the handler, +0x10 the start of the buffer, +0x14 the count of
 * the flushes, +0x18 the second context, +0x1C the address of the pointer of
 * the binding vector, +0x20 the second binding vector and +0x24 its end. */
constexpr std::uint32_t scratch_below = 0x340;  // the deepest guest stack of the lifted route: 0xE0 + 0x90 + 0xB0 + 0x80 + 0x70 + 0x20
constexpr std::uint32_t scratch_above = 0x18;   // the link register slot at r1 + 0x10
constexpr std::uint32_t shadow_cap = 0x10000;   // the cap of the shadow mode of the adapter

std::uint32_t arena_base(std::uint32_t index) {
    const std::uint32_t bases[arena_count] = {low_arena, heap_arena, mirror_arena};
    return bases[index];
}

bool committed(std::uint32_t address, std::uint32_t bytes) {
    for (std::uint32_t index = 0; index != arena_count; ++index) {
        const std::uint32_t base = arena_base(index);
        if (address >= base && static_cast<std::uint64_t>(address) + bytes
            <= static_cast<std::uint64_t>(base) + arena_size) return true;
    }
    if (address >= big_vector_arena
        && static_cast<std::uint64_t>(address) + bytes <= static_cast<std::uint64_t>(big_vector_arena) + big_vector_size)
        return true;
    if (address >= cmd_arena
        && static_cast<std::uint64_t>(address) + bytes <= static_cast<std::uint64_t>(cmd_arena) + cmd_arena_size)
        return true;
    return false;
}

void map_world() {
#if defined(_WIN32)
    void* reserved = VirtualAlloc(nullptr, static_cast<std::size_t>(guest_reserve), 0x2000, 0x01);
    if (!reserved) fail("VirtualAlloc reserve");
    for (std::uint32_t index = 0; index != arena_count; ++index)
        if (!VirtualAlloc(static_cast<std::uint8_t*>(reserved) + arena_base(index), arena_size, 0x1000, 0x04))
            fail("VirtualAlloc commit");
    if (!VirtualAlloc(static_cast<std::uint8_t*>(reserved) + big_vector_arena, big_vector_size, 0x1000, 0x04))
        fail("VirtualAlloc commit big_vector_arena");
    if (!VirtualAlloc(static_cast<std::uint8_t*>(reserved) + cmd_arena, cmd_arena_size, 0x1000, 0x04))
        fail("VirtualAlloc commit cmd_arena");
    vm_base = static_cast<std::uint8_t*>(reserved);
#else
    void* reserved = mmap(nullptr, static_cast<std::size_t>(guest_reserve), PROT_NONE,
                          MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (reserved == MAP_FAILED) fail("mmap reserve");
    for (std::uint32_t index = 0; index != arena_count; ++index)
        if (mprotect(static_cast<std::uint8_t*>(reserved) + arena_base(index), arena_size,
                     PROT_READ | PROT_WRITE) != 0) fail("mprotect commit");
    if (mprotect(static_cast<std::uint8_t*>(reserved) + big_vector_arena, big_vector_size,
                 PROT_READ | PROT_WRITE) != 0) fail("mprotect commit big_vector_arena");
    if (mprotect(static_cast<std::uint8_t*>(reserved) + cmd_arena, cmd_arena_size,
                 PROT_READ | PROT_WRITE) != 0) fail("mprotect commit cmd_arena");
    vm_base = static_cast<std::uint8_t*>(reserved);
#endif
}

std::uint32_t be32(const std::uint8_t* p) {
    return static_cast<std::uint32_t>(p[0]) << 24 | static_cast<std::uint32_t>(p[1]) << 16
        | static_cast<std::uint32_t>(p[2]) << 8 | static_cast<std::uint32_t>(p[3]);
}

std::uint64_t be64(const std::uint8_t* p) {
    return static_cast<std::uint64_t>(be32(p)) << 32 | be32(p + 4);
}

void put32(std::uint8_t* p, std::uint32_t value) {
    p[0] = static_cast<std::uint8_t>(value >> 24);
    p[1] = static_cast<std::uint8_t>(value >> 16);
    p[2] = static_cast<std::uint8_t>(value >> 8);
    p[3] = static_cast<std::uint8_t>(value);
}

void put64(std::uint8_t* p, std::uint64_t value) {
    put32(p, static_cast<std::uint32_t>(value >> 32));
    put32(p + 4, static_cast<std::uint32_t>(value));
}

/* The accessors of the world: big-endian data at vm_base + address. */
void check(std::uint64_t address, std::uint32_t bytes) {
    if (committed(static_cast<std::uint32_t>(address), bytes)) return;
    std::fprintf(stderr, "FAIL: an access outside the committed guest memory: 0x%016llX\n",
                 static_cast<unsigned long long>(address));
    std::exit(1);
}

std::uint8_t h_read8(std::uint64_t a) { check(a, 1); return vm_base[static_cast<std::uint32_t>(a)]; }
std::uint32_t h_read32(std::uint64_t a) { check(a, 4); return be32(vm_base + static_cast<std::uint32_t>(a)); }
std::uint64_t h_read64(std::uint64_t a) { check(a, 8); return be64(vm_base + static_cast<std::uint32_t>(a)); }
void h_write8(std::uint64_t a, std::uint8_t v) { check(a, 1); vm_base[static_cast<std::uint32_t>(a)] = v; }
void h_write32(std::uint64_t a, std::uint32_t v) { check(a, 4); put32(vm_base + static_cast<std::uint32_t>(a), v); }
void h_write64(std::uint64_t a, std::uint64_t v) { check(a, 8); put64(vm_base + static_cast<std::uint32_t>(a), v); }

/* The counters of one call. */
int model_calls;        // calls of the lifted route through game_original_bind_varying
int native_reads;       // gate accesses of the adapter: reads
int native_writes;      // gate accesses of the adapter: writes
int native_routed;      // gate accesses of the adapter that go out of line
std::uint32_t stack_low;  // the lowest address of the stack that the lifted route wrote
int handler_calls;
int shadow_live_writes;   // writes to live shared memory outside thread stack during shadow replay
int shadow_coh_notifies;  // coherent write notifies during shadow replay
bool in_shadow_replay;    // true after game_original_bind_varying returns in shadow mode
int inv_stage;            // 0 idle, 1 zero payload written, 2 command pointer advanced
std::uint32_t inv_slot;   // base address of in-flight invalidate command
bool bad_write_order;
const char* stub_error;
bool inject_mismatch;
int mismatch_kind;        // 0 none, 1 XER[CA], 2 r0, 3 CTR, 4 FPR, 5 VR, 6 FPSCR, 7 VSCR, 8 reservation, 9 LR
bool active_replace_in_lifted;

void reset_counters() {
    model_calls = native_reads = native_writes = native_routed = handler_calls = 0;
    shadow_live_writes = shadow_coh_notifies = 0;
    in_shadow_replay = false;
    stack_low = ~0u;
    inv_stage = 0;
    inv_slot = 0;
    bad_write_order = false;
    stub_error = nullptr;
}

void set_variable(const char* value) {
#if defined(_WIN32)
    _putenv_s("MS_NATIVE_BIND_VARYING", value);
#else
    setenv("MS_NATIVE_BIND_VARYING", value, 1);
#endif
}

std::uint32_t slot_bits(int element) {
    const std::uint32_t bits = (static_cast<std::uint32_t>(element) * 7u + 3u) & 0x1Fu;
    return element % 3 == 2 ? bits | 0x20u : bits;
}

/* The descriptor of an element: 0 to 63. The usage is d & 7 and the index is
 * d >> 3, so the state byte is at d: the 96 elements read each state byte. */
std::uint32_t descriptor_of(int element) { return static_cast<std::uint32_t>((element * 5 + 3) % 64); }
}

namespace {
enum class Handler { none, flush, drop, rebind, replace };
constexpr std::uint32_t flush_address = 0x00C90000;    // the buffer starts again, then the command repeats
constexpr std::uint32_t drop_address = 0x00C90010;     // the command ends without a write
constexpr std::uint32_t rebind_address = 0x00C90020;   // the flush, and the binding vector moves
constexpr std::uint32_t replace_address = 0x00C90030;  // the handler replaces buffer pointer and limit

std::uint32_t handler_address(Handler handler) {
    switch (handler) {
    case Handler::flush: return flush_address;
    case Handler::drop: return drop_address;
    case Handler::rebind: return rebind_address;
    case Handler::replace: return replace_address;
    default: return 0;
    }
}

struct Case {
    const char* name;
    int elements = 4;             // elements of the binding vector
    int bytes = -1;               // its size in bytes: -1 is 12 * elements
    bool skip[2] = {};            // the stream record of that stream holds 0
    bool no_attribute[2] = {};    // the state bytes of that stream answer 0xFF
    bool half_missing = false;    // every second descriptor answers 0xFF in both streams
    bool null_vector = false;     // the pointer of the binding vector is 0
    bool heap = false;            // the world lies in the alias window
    bool real_layout = false;     // shared GcKernel::ms_context with 3.5 MiB command buffer in host IO space
    bool overlap_buffers = false; // main and alternate command buffers overlap
    int pointer_offset = 0;       // the write pointer at the entry lies this far above the buffer start
    bool inverted_pointer = false; // the write pointer at the entry lies 8 bytes above the limit
    bool far_replacement = false; // the replace handler moves the buffer to the host IO command arena
    bool replace_in_lifted = false; // simulate reserve replacement of buffer pointer and limit during lifted call
    int room = static_cast<int>(buffer_bytes);  // bytes of the command buffer above the write pointer
    int last_room = 0x800;                      // bytes of the alternate buffer above its write pointer
    Handler handler = Handler::none;
    unsigned char mark = 0;       // the page byte of the marked page
    std::uint32_t marked = 0;     // the offset of the marked page in the arena
    std::uint32_t slow = 0;       // value of ppu_fm_slow
    std::uint32_t spin = 0;       // value of ppu_fm_spin_det
    std::uint32_t bound = 0;      // value of ppu_vm_size
    std::uint32_t armed = 0;      // value of g_spu_coh_armed, with a reserved line in the buffer
    std::uint32_t xer = 0x20000000;  // XER[CA] is set at the entry
    bool fallback = false;        // the expected route in the native mode
    bool expect_routed = false;   // expects at least one out-of-line gate access in model mode
};

std::uint32_t case_base = low_arena;  // the arena of the case that runs
bool active_real_layout = false;
std::uint32_t bound_attributes;        // set by build: attributes with a field byte below 0xFF

std::uint32_t base_of(const Case& item) { return item.heap ? heap_arena : low_arena; }

/* A pattern in the three arenas, then the page bytes and the switches. */
void reset_world(const Case& item) {
    ppu_fm_slow = item.slow;
    ppu_fm_spin_det = item.spin;
    ppu_vm_size = item.bound;
    g_spu_coh_armed = static_cast<int>(item.armed);
    std::memset(ppu_fm_kind, 0, PPU_FM_PAGES);
    std::memset(g_spu_coh_bitmap, 0, sizeof g_spu_coh_bitmap);
    if (item.mark) ppu_fm_kind[(base_of(item) + item.marked) >> PPU_FM_PAGE_SHIFT] = item.mark;
    if (item.armed) {
        const std::uint32_t line = (base_of(item) + buffer_at) >> PPU_FM_COH_LINE_SHIFT;
        g_spu_coh_bitmap[line >> 3] |= static_cast<unsigned char>(1u << (line & 7));
    }
    const auto fill_region = [](std::uint32_t base, std::uint32_t bytes) {
        for (std::uint32_t offset = 0; offset != bytes; ++offset) {
            const std::uint32_t x = (base + offset) * 2654435761u;
            vm_base[base + offset] = static_cast<std::uint8_t>((x >> 24) ^ (x >> 16) ^ x);
        }
    };
    for (std::uint32_t index = 0; index != arena_count; ++index)
        fill_region(arena_base(index), arena_size);
    if (item.real_layout) {
        fill_region(big_vector_arena, big_vector_size);
        fill_region(cmd_arena, cmd_snapshot_size);
    }
}

/* The size in bytes of the binding vector, and the count of the elements as the
 * lifted function computes it: the signed size, shifted two bits, times the
 * inverse of three. */
std::int32_t vector_bytes(const Case& item) {
    return item.bytes < 0 ? item.elements * 12 : item.bytes;
}
std::uint32_t element_count(const Case& item) {
    return static_cast<std::uint32_t>(static_cast<std::int64_t>(vector_bytes(item) >> 2) * 0xAAAAAAABll);
}

/* The objects of the case in the arena of the case. Each stream has a record
 * for the next call at render + 0x2A4 and a current record at +0x2B4. The
 * lifted function copies the first record into the second one. The state of
 * a stream reads the current record. */
void build(const Case& item) {
    bound_attributes = 0;
    const std::uint32_t base = base_of(item);
    const std::uint32_t render = base + render_at + 0x10u;
    h_write32(base + self_at + 0x20, base + render_at);
    /* A vertex buffer object: +7 the bound flag, +0x14 the data offset, +0x24
     * the usage word, +0x30 the formats, +0x4C the count. The handle at
     * +0x58 + count * 4 holds the address of the object in word 0. */
    const auto vertex_object = [&](std::uint32_t object, std::uint32_t count, std::uint32_t bound) {
        h_write8(object + 0x7, static_cast<std::uint8_t>(bound));
        h_write32(object + 0x14, (object & 0xFFu) + 0x20u);
        h_write32(object + 0x24, (object & 0xFFu) + 0x31u);
        h_write32(object + 0x30, base + formats_at);
        h_write32(object + 0x4C, count);
        h_write32(object + 0x58u + count * 4u, object);
    };
    for (std::uint32_t stream = 0; stream != 2; ++stream) {
        /* Each record has two words: the stream object and its state. The
         * records are eight bytes apart. */
        const std::uint32_t record = render + 0x2A4u + stream * 8u;
        const std::uint32_t current = render + 0x2B4u + stream * 8u;
        const std::uint32_t object = base + stream_at + stream * 0x100u;
        const std::uint32_t old = base + old_at + stream * 0x100u;
        const std::uint32_t state = base + state_at + stream * 0x1000u;
        h_write32(record + 0x0, item.skip[stream] ? 0u : object);
        h_write32(record + 0x4, 0x21u + stream);
        h_write32(current + 0x0, old);       // the vertex buffer object of the current call
        h_write32(current + 0x4, 0x11u + stream);  // its data offset
        h_write32(object + 0x54, state);
        vertex_object(object, 5u + stream * 2u, (item.elements + stream) % 2);
        vertex_object(old, 7u + stream, 1u);
        /* The field byte of the attribute (usage, index) is at state + usage * 8 + index + 0x20. */
        for (int d = 0; d != 64; ++d) {
            const bool missing = item.no_attribute[stream] || (item.half_missing && d % 2 == 1);
            h_write8(state + 0x20u + static_cast<std::uint32_t>(d), missing ? 0xFF : static_cast<std::uint8_t>(d));
        }
        if (item.skip[stream]) continue;
        for (std::uint32_t element = 0; element != element_count(item); ++element) {
            const std::uint32_t index = descriptor_of(static_cast<int>(element));
            const bool missing = item.no_attribute[stream] || (item.half_missing && index % 2 == 1);
            bound_attributes += missing ? 0u : 1u;
        }
        h_write32(state + 0x70, render);
        h_write32(state + 0x78, 0x40u + stream * 0x20u);
        h_write32(state + 0x80, base + records_at);
    }
    for (int field = 0; field != 64; ++field) {
        const std::uint32_t at = base + records_at + static_cast<std::uint32_t>(field) * 24u;
        h_write32(at + 0x0, 0x60000000u + static_cast<std::uint32_t>(field));
        h_write32(at + 0xC, field % 5 == 4 ? 0u : 1u + static_cast<std::uint32_t>(field % 5));
        h_write32(at + 0x10, 0x1100u + static_cast<std::uint32_t>(field));
    }
    for (int field = 0; field != 64; ++field) {
        const std::uint32_t at = base + formats_at + static_cast<std::uint32_t>(field) * 8u;
        h_write8(at + 4, static_cast<std::uint8_t>(field & 7));
        h_write8(at + 5, static_cast<std::uint8_t>((field >> 1) & 0xF));
        h_write8(at + 6, static_cast<std::uint8_t>((field >> 2) & 3));
    }
    for (int d = 0; d != 64; ++d) {
        const std::uint32_t at = base + descriptors_at + static_cast<std::uint32_t>(d) * 0x40u;
        h_write32(at + 0x38, static_cast<std::uint32_t>(d >> 3));
        h_write32(at + 0x3C, static_cast<std::uint32_t>(d & 7));
    }
    const std::uint32_t vec_base = item.real_layout ? big_vector_arena : base + vector_at;
    const std::uint32_t sec_base = item.real_layout ? big_vector_arena + 0x8000u : base + second_at;
    h_write32(base + varying_at + 4, item.null_vector ? 0u : vec_base);
    h_write32(base + varying_at + 8, item.null_vector ? 0u : vec_base + vector_bytes(item));
    for (std::uint32_t element = 0; element != element_count(item); ++element) {
        const std::uint32_t at = vec_base + element * 12u;
        const std::uint32_t second = sec_base + element * 12u;
        const std::uint32_t descriptor = base + descriptors_at + descriptor_of(static_cast<int>(element)) * 0x40u;
        h_write32(at + 0, 0x70000000u + static_cast<std::uint32_t>(element));
        h_write32(at + 4, slot_bits(element));
        h_write32(at + 8, descriptor);
        h_write32(second + 0, 0x70000000u + static_cast<std::uint32_t>(element));
        h_write32(second + 4, slot_bits(element) ^ 0x20u);
        h_write32(second + 8, descriptor);
    }
    const std::uint32_t command = base + command_at;
    const std::uint32_t main_buf = item.real_layout ? cmd_start : base + buffer_at;
    const std::uint32_t pointer = main_buf + static_cast<std::uint32_t>(item.pointer_offset)
        + (item.inverted_pointer ? static_cast<std::uint32_t>(item.room) + 8u : 0u);
    h_write32(command + 0x0, main_buf);
    h_write32(command + 0x4, main_buf + static_cast<std::uint32_t>(item.pointer_offset + item.room));
    h_write32(command + 0x8, pointer);
    h_write32(command + 0xC, item.handler == Handler::none ? 0u : base + opd_at);
    h_write32(command + 0x10, main_buf);
    h_write32(command + 0x14, 0);
    h_write32(command + 0x18, base + alternate_at);
    h_write32(command + 0x1C, base + varying_at + 4);
    h_write32(command + 0x20, sec_base);
    h_write32(command + 0x24, sec_base + static_cast<std::uint32_t>(vector_bytes(item)));
    const std::uint32_t replacement = item.far_replacement ? cmd_arena + 0x100u : base + replacement_buffer_at;
    h_write32(command + 0x28, replacement);
    h_write32(command + 0x2C, replacement + 0x1000u);
    h_write32(base + opd_at + 0, handler_address(item.handler));
    h_write32(base + opd_at + 4, base + toc_at);
    const std::uint32_t alternate = base + alternate_at;
    if (item.overlap_buffers) {
        h_write32(alternate + 0x4, base + buffer_at + 0x180u);
        h_write32(alternate + 0x8, base + buffer_at + 0x40u);
        h_write32(alternate + 0x10, base + buffer_at + 0x40u);
    } else {
        h_write32(alternate + 0x4, base + alternate_buffer_at + 0x800u);
        h_write32(alternate + 0x8, base + alternate_buffer_at + 0x800u - static_cast<std::uint32_t>(item.last_room));
        h_write32(alternate + 0x10, base + alternate_buffer_at);
    }
    h_write32(alternate + 0xC, item.handler == Handler::none ? 0u : base + opd_at);
    h_write32(alternate + 0x14, 0);
    h_write32(alternate + 0x18, alternate);
    h_write32(alternate + 0x28, base + replacement_buffer_at);
    h_write32(alternate + 0x2C, base + replacement_buffer_at + 0x1000u);
    h_write32(base + toc_at + 0x6228, command);
    h_write32(base + toc_at + 0x6268, item.real_layout ? command : base + alternate_at);
    h_write32(base + stack_at, base + stack_at);  // the back chain of the caller
    if (item.heap) std::memcpy(vm_base + mirror_arena, vm_base + heap_arena, arena_size);
    if (item.heap && (item.mark & PPU_FM_K_ALIAS)) {
        for (int d = 0; d != 64; ++d) {
            const std::uint32_t mirror = mirror_arena + descriptors_at + static_cast<std::uint32_t>(d) * 0x40u;
            const int alt = (d + 1) & 63;
            h_write32(mirror + 0x38, static_cast<std::uint32_t>(alt >> 3));
            h_write32(mirror + 0x3C, static_cast<std::uint32_t>(alt & 7));
        }
    }
}

void entry_registers(ppu_context& ctx, const Case& item) {
    std::memset(&ctx, 0, sizeof ctx);
    for (int r = 0; r != 32; ++r) ctx.gpr[r] = 0x0123456789ABC000ull + static_cast<std::uint64_t>(r) * 0x101ull;
    const std::uint32_t base = base_of(item);
    ctx.gpr[1] = base + stack_at;
    ctx.gpr[2] = base + toc_at;
    ctx.gpr[3] = 0x0100000000000000ull | base;  // bits above bit 31: the function does not read them
    ctx.cr = 0x89ABCDEF;
    ctx.lr = 0x007BDB0C;
    ctx.ctr = 0x00C80000;
    ctx.xer = item.xer;
    ctx.fpscr = 0x12345678;
    ctx.vscr = 0x9ABCDEF0;
    ctx.cia = 0x007BDAFC;
    ctx.thread_id = 7;
    for (int r = 0; r != 32; ++r) {
        ctx.fpr[r] = 1.5 + static_cast<double>(r) * 0.25;
        ctx.vr[r].w[0] = 0x10000000u + static_cast<std::uint32_t>(r);
        ctx.vr[r].w[1] = 0x20000000u + static_cast<std::uint32_t>(r);
        ctx.vr[r].w[2] = 0x30000000u + static_cast<std::uint32_t>(r);
        ctx.vr[r].w[3] = 0x40000000u + static_cast<std::uint32_t>(r);
    }
    ctx.reserve_addr = base + 0x400u;
    ctx.reserve_value = 0x1122334455667788ull;
    ctx.reserve_valid = 1;
}
}

extern "C" void ps3_indirect_call(ppu_context* ctx);

#ifndef MOTORSTORM_BIND_VARYING_REAL_LIFTED
namespace {
unsigned char page_byte(std::uint32_t ea) {
#if PPU_FM4
    return ppu_fm_page(ea >> PPU_FM_PAGE_SHIFT);
#else
    return ppu_fm_kind[ea >> PPU_FM_PAGE_SHIFT];
#endif
}

std::uint32_t translate_alias(std::uint32_t ea) {
    if (ea >= heap_arena && ea < heap_arena + arena_size && (page_byte(ea) & PPU_FM_K_ALIAS))
        return ea - PPU_FM_ALIAS_DELTA;
    return ea;
}

/* The accessors of the lifted route. m_write64 follows the guest stack. */
std::uint32_t m_read8(std::uint64_t a) { return h_read8(translate_alias(static_cast<std::uint32_t>(a))); }
std::uint32_t m_read32(std::uint64_t a) { return h_read32(translate_alias(static_cast<std::uint32_t>(a))); }
std::uint64_t m_read64(std::uint64_t a) { return h_read64(translate_alias(static_cast<std::uint32_t>(a))); }
void m_write32(std::uint64_t a, std::uint32_t v) { h_write32(translate_alias(static_cast<std::uint32_t>(a)), v); }
void m_write64(std::uint64_t a, std::uint64_t v) {
    const std::uint32_t address = static_cast<std::uint32_t>(a);
    const std::uint32_t stack = case_base + stack_at;
    if (address < stack + scratch_above && address + 8u > stack - 0x400u && address < stack_low) stack_low = address;
    h_write64(translate_alias(address), v);
}

/* The lean gate of ppu_fastmem.h on the world. The page byte selects the
 * inline path, the primary address of an alias page, or the route of the
 * fixture. A routed access reads the same bytes and counts. */
bool in_thread_stack(std::uint32_t ea, std::uint32_t bytes) {
    const std::uint32_t stack = case_base + stack_at;
    return ea >= stack - scratch_below && static_cast<std::uint64_t>(ea) + bytes <= stack + scratch_above;
}

void observe_shadow_write(std::uint32_t ea, std::uint32_t bytes) {
    if (!in_shadow_replay) return;
    if (!in_thread_stack(ea, bytes)) ++shadow_live_writes;
    const unsigned char byte = page_byte(ea);
    const bool coh_page = (byte & PPU_FM_K_COH) != 0
        || ((byte & PPU_FM_K_ALIAS) && (page_byte(ea - PPU_FM_ALIAS_DELTA) & PPU_FM_K_COH));
    const bool coh_line = g_spu_coh_armed != 0 && spu_coh_bitmap_test(ea) != 0;
    if (coh_page || coh_line) ++shadow_coh_notifies;
}

void observe_invalidate_write(std::uint32_t ea, std::uint32_t v) {
    const std::uint32_t cmd_ptr_ea = case_base + command_at + 8u;
    if (inv_stage == 1) {
        if (ea == cmd_ptr_ea && v == inv_slot + 8u) {
            inv_stage = 2;
            return;
        }
        if (v == 0x00041714u) bad_write_order = true;
        inv_stage = 0;
    } else if (inv_stage == 2) {
        if (ea == inv_slot && v == 0x00041714u) {
            inv_stage = 0;
            return;
        }
        bad_write_order = true;
        inv_stage = 0;
    }
    if (v == 0x00041714u) {
        bad_write_order = true;
        return;
    }
    const bool in_main = ea >= case_base + buffer_at + 4u && ea < case_base + buffer_at + buffer_bytes
        && ((ea - (case_base + buffer_at)) & 7u) == 4u;
    const bool in_cmd = ea >= cmd_start + 4u && ea < cmd_start + cmd_real_room
        && ((ea - cmd_start) & 7u) == 4u;
    const bool in_replacement = ea >= case_base + replacement_buffer_at + 4u
        && ea < case_base + replacement_buffer_at + 0x1000u
        && ((ea - (case_base + replacement_buffer_at)) & 7u) == 4u;
    if (v == 0u && (in_main || in_cmd || in_replacement)) {
        inv_slot = ea - 4u;
        inv_stage = 1;
    }
}

std::uint32_t route(std::uint32_t ea, std::uint32_t bytes, std::uint32_t kind) {
    check(ea, bytes);
    if (ppu_vm_size && static_cast<std::uint64_t>(ea) + bytes > ppu_vm_size) {
        ++native_routed;
        return translate_alias(ea);
    }
    const unsigned char byte = page_byte(ea);
    if (byte & (PPU_FM_K_ALIAS | kind)) {
        if ((byte & kind) || (page_byte(ea - PPU_FM_ALIAS_DELTA) & kind)) {
            ++native_routed;
            return translate_alias(ea);
        }
        return ea - PPU_FM_ALIAS_DELTA;
    }
    return ea;
}
}

extern "C" {
std::uint8_t ppu_fm_read8(std::uint64_t a) {
    ++native_reads;
    return h_read8(route(static_cast<std::uint32_t>(a), 1, PPU_FM_K_READ | PPU_FM_K_SLOW_R));
}

std::uint32_t ppu_fm_read32(std::uint64_t a) {
    ++native_reads;
    return h_read32(route(static_cast<std::uint32_t>(a), 4, PPU_FM_K_READ | PPU_FM_K_SLOW_R));
}

void ppu_fm_write8(std::uint64_t a, std::uint8_t v) {
    ++native_writes;
    const std::uint32_t ea = static_cast<std::uint32_t>(a);
    observe_shadow_write(ea, 1u);
    h_write8(route(ea, 1, PPU_FM_K_WRITE | PPU_FM_K_SLOW_W), v);
}

void ppu_fm_write32(std::uint64_t a, std::uint32_t v) {
    ++native_writes;
    const std::uint32_t ea = static_cast<std::uint32_t>(a);
    observe_shadow_write(ea, 4u);
    observe_invalidate_write(ea, v);
    h_write32(route(ea, 4, PPU_FM_K_WRITE | PPU_FM_K_SLOW_W), v);
}
}

namespace {
/* The formulas of the lifter for the instructions of the model. */
std::uint32_t rotate(std::uint32_t rs, int sh) {
    sh &= 31;
    return sh ? (rs << sh) | (rs >> (32 - sh)) : rs;
}

std::uint32_t mask_of(int mb, int me) {
    if (mb <= me) return (~0u >> mb) & (~0u << (31 - me));
    return (~0u >> mb) | (~0u << (31 - me));
}

std::uint32_t rlwinm(std::uint32_t rs, int sh, int mb, int me) { return rotate(rs, sh) & mask_of(mb, me); }

std::uint32_t rlwimi(std::uint32_t ra, std::uint32_t rs, int sh, int mb, int me) {
    const std::uint32_t mask = mask_of(mb, me);
    return (rotate(rs, sh) & mask) | (ra & ~mask);
}

/* cmpd and cmplw: field CR0. */
void cr_signed(ppu_context* ctx, std::int64_t a, std::int64_t b) {
    ctx->cr = (ctx->cr & ~0xFu) | static_cast<std::uint32_t>((a < b) ? 8 : (a > b) ? 4 : 2);
}

void cr_unsigned(ppu_context* ctx, std::uint32_t a, std::uint32_t b) {
    ctx->cr = (ctx->cr & ~0xFu) | ((a < b) ? 8u : (a > b) ? 4u : 2u);
}

/* The guest stack of the lifted functions. */
void push(ppu_context* ctx, std::uint64_t size) {
    m_write64(ctx->gpr[1] - size, ctx->gpr[1]);
    ctx->gpr[1] -= size;
}

void save(ppu_context* ctx, std::uint64_t offset, std::uint64_t value) {
    m_write64(ctx->gpr[1] + offset, value);
}

void call(ppu_context* ctx, std::uint64_t back, void (*target)(ppu_context*)) {
    ctx->lr = back;
    target(ctx);
    while (g_trampoline_fn) {
        void (*next)(void*) = g_trampoline_fn;
        g_trampoline_fn = nullptr;
        next(ctx);
    }
}

/* The lifted code puts the next fragment in the trampoline pointer. */
void defer(void (*target)(ppu_context*)) {
    void (*entry)(void*);
    static_assert(sizeof entry == sizeof target, "the sizes of the pointers differ");
    std::memcpy(&entry, &target, sizeof entry);
    g_trampoline_fn = entry;
}
}

void func_00C8C890(ppu_context* ctx);
void func_00C8C8C4(ppu_context* ctx);
void func_00C8C980(ppu_context* ctx);
void func_00C8C9BC(ppu_context* ctx);
void func_00C8CA20(ppu_context* ctx);
void func_00C8CA4C(ppu_context* ctx);
void func_00C8D710(ppu_context* ctx);
void func_00C8D740(ppu_context* ctx);

/* CommandContext::ReserveFailed. Without a handler it returns 1. With a
 * handler it calls the handler through its OPD and returns the result. */
void func_00C87D3C(ppu_context* ctx) {
    push(ctx, 0x70);
    save(ctx, 0x80, ctx->lr);
    const std::uint32_t handler = m_read32(ctx->gpr[3] + 0xC);
    cr_signed(ctx, static_cast<std::int64_t>(handler), 0);
    std::uint64_t result = 1;
    if (!(ctx->cr & 2u)) {
        ctx->ctr = m_read32(handler);
        save(ctx, 0x28, ctx->gpr[2]);
        ctx->gpr[2] = m_read32(handler + 4);
        call(ctx, 0x00C87D6C, ps3_indirect_call);
        ctx->gpr[2] = m_read64(ctx->gpr[1] + 0x28);
        result = ctx->gpr[3];
    }
    ctx->gpr[3] = result;
    ctx->lr = m_read64(ctx->gpr[1] + 0x80);
    ctx->gpr[1] += 0x70;
}

namespace {
/* The reserve path of a command. The volatile registers of the command go to
 * the stack, then ReserveFailed runs. A result of 0 repeats the command
 * through the trampoline. The other results end the command without a write. */
void reserve_path(ppu_context* ctx, int count, std::uint64_t back, void (*again)(ppu_context*)) {
    push(ctx, 0x80);
    for (int r = 0; r < count; ++r) save(ctx, 0x78u - static_cast<std::uint64_t>(r) * 8u, ctx->gpr[3 + r]);
    save(ctx, 0x90, ctx->lr);
    ctx->gpr[4] = 2;
    call(ctx, back, func_00C87D3C);
    cr_signed(ctx, static_cast<std::int64_t>(ctx->gpr[3]), 0);
    ctx->lr = m_read64(ctx->gpr[1] + 0x90);
    for (int r = 0; r < count; ++r) ctx->gpr[3 + r] = m_read64(ctx->gpr[1] + 0x78u - static_cast<std::uint64_t>(r) * 8u);
    ctx->gpr[1] += 0x80;
    if (ctx->cr & 2u) defer(again);
}
}

void func_00C8C8C4(ppu_context* ctx) { reserve_path(ctx, 4, 0x00C8C8E8, func_00C8C890); }
void func_00C8C9BC(ppu_context* ctx) { reserve_path(ctx, 6, 0x00C8C9E8, func_00C8C980); }
void func_00C8D740(ppu_context* ctx) { reserve_path(ctx, 1, 0x00C8D758, func_00C8D710); }
void func_00C8CA4C(ppu_context* ctx) { reserve_path(ctx, 2, 0x00C8CA68, func_00C8CA20); }

/* CommandContext::SetVertexAttribFormat. r4 is the slot. */
void func_00C8C980(ppu_context* ctx) {
    std::uint32_t payload = rlwimi(static_cast<std::uint32_t>(ctx->gpr[5]),
                                   static_cast<std::uint32_t>(ctx->gpr[6]), 4, 0, 27);
    const std::uint32_t pointer = m_read32(ctx->gpr[3] + 8);
    const std::uint32_t command = rlwinm(static_cast<std::uint32_t>(ctx->gpr[4]), 2, 0, 29) + 0x1740u;
    const std::uint32_t limit = m_read32(ctx->gpr[3] + 4);
    const std::uint32_t next = pointer + 8u;
    payload = rlwimi(payload, static_cast<std::uint32_t>(ctx->gpr[7]), 8, 0, 23);
    cr_unsigned(ctx, next, limit);
    payload = rlwimi(payload, static_cast<std::uint32_t>(ctx->gpr[8]), 16, 0, 15);
    if (ctx->cr & 4u) { defer(func_00C8C9BC); return; }
    m_write32(pointer + 4, payload);
    m_write32(pointer, command | 0x00040000u);
    m_write32(ctx->gpr[3] + 8, next);
}

/* CommandContext::SetVertexAttribPointer. r4 is the slot, r5 the data, r6 the flag. */
void func_00C8C890(ppu_context* ctx) {
    const std::uint32_t pointer = m_read32(ctx->gpr[3] + 8);
    const std::uint32_t command = (rlwinm(static_cast<std::uint32_t>(ctx->gpr[4]), 2, 0, 29) + 0x1680u) | 0x00040000u;
    const std::uint32_t payload = static_cast<std::uint32_t>(ctx->gpr[5]) | static_cast<std::uint32_t>(ctx->gpr[6]);
    const std::uint32_t limit = m_read32(ctx->gpr[3] + 4);
    const std::uint32_t next = pointer + 8u;
    cr_unsigned(ctx, next, limit);
    if (ctx->cr & 4u) { defer(func_00C8C8C4); return; }
    m_write32(pointer + 4, payload);
    m_write32(ctx->gpr[3] + 8, next);
    m_write32(pointer, command);
}

/* CommandContext::InvalidatePostTransformCache. */
void func_00C8D710(ppu_context* ctx) {
    if (ctx->gpr[2] != case_base + toc_at + 0xFA68u) stub_error = "func_00C8D710 TOC mismatch";
    if (ctx->lr != 0x007B793Cu && ctx->lr != 0x007B7948u && ctx->lr != 0x007B7954u)
        stub_error = "func_00C8D710 LR mismatch";
    const std::uint32_t pointer = m_read32(ctx->gpr[3] + 8);
    const std::uint32_t limit = m_read32(ctx->gpr[3] + 4);
    const std::uint32_t next = pointer + 8u;
    cr_unsigned(ctx, next, limit);
    if (ctx->cr & 4u) { defer(func_00C8D740); return; }
    m_write32(pointer + 4, 0);
    m_write32(ctx->gpr[3] + 8, next);
    m_write32(pointer, 0x00041714u);
}

/* CommandContext::SetVertexAttribFrequencyMode. r4 is the mode. */
void func_00C8CA20(ppu_context* ctx) {
    if (ctx->gpr[2] != case_base + toc_at + 0xFA68u) stub_error = "func_00C8CA20 TOC mismatch";
    if (ctx->lr != 0x007B9AF0u) stub_error = "func_00C8CA20 LR mismatch";
    const std::uint32_t pointer = m_read32(ctx->gpr[3] + 8);
    const std::uint32_t limit = m_read32(ctx->gpr[3] + 4);
    const std::uint32_t next = pointer + 8u;
    cr_unsigned(ctx, next, limit);
    if (ctx->cr & 4u) { defer(func_00C8CA4C); return; }
    m_write32(pointer + 4, static_cast<std::uint32_t>(ctx->gpr[4]));
    m_write32(ctx->gpr[3] + 8, next);
    m_write32(pointer, 0x00041FC0u);
}

void func_00C7DFE0(ppu_context* ctx) {
    if (ctx->gpr[2] != case_base + toc_at + 0xFA68u) stub_error = "func_00C7DFE0 TOC mismatch";
    if (ctx->lr != 0x007B7930u) stub_error = "func_00C7DFE0 LR mismatch";
    const std::uint64_t kept25 = ctx->gpr[25], kept26 = ctx->gpr[26], kept27 = ctx->gpr[27],
                        kept28 = ctx->gpr[28], kept29 = ctx->gpr[29];
    const std::uint32_t number = (static_cast<std::uint32_t>(ctx->gpr[6]) << 3) & ~7u;
    push(ctx, 0xB0);
    save(ctx, 0x98, kept29);
    save(ctx, 0xC0, ctx->lr);
    const std::uint32_t layout = m_read32(ctx->gpr[5]);
    save(ctx, 0x90, kept28);
    const std::uint64_t handle = ctx->gpr[5];
    save(ctx, 0x78, kept25);
    const std::uint32_t field = static_cast<std::uint32_t>(ctx->gpr[7]);
    save(ctx, 0x80, kept26);
    const std::uint32_t slot = static_cast<std::uint32_t>(ctx->gpr[4]);
    save(ctx, 0x88, kept27);
    const std::uint64_t context = ctx->gpr[3];
    const std::uint32_t formats = m_read32(layout + 0x30);
    ctx->gpr[7] = m_read32(layout + 0x24);  // the usage word of the format command
    const std::uint32_t record = formats + number;
    ctx->gpr[5] = m_read8(record + 5);
    ctx->gpr[6] = m_read8(record + 6);
    call(ctx, 0x00C7E034, func_00C8C980);
    const std::uint32_t vertex = m_read32(handle);  // the handle is read again after the call
    ctx->gpr[3] = context;
    const std::uint32_t extra = m_read8(record + 4);
    ctx->gpr[4] = slot;
    ctx->gpr[6] = 0;
    const std::uint32_t data = m_read32(vertex + 0x14) + field;
    const std::uint32_t flag = m_read8(vertex + 7);
    cr_signed(ctx, static_cast<std::int64_t>(static_cast<std::int32_t>(flag)), 0);
    ctx->gpr[5] = data + extra;
    /* The flag byte 0 keeps argument 0. The other values set bit 31. */
    const bool zero = (ctx->cr & 2u) != 0;
    if (!zero) ctx->gpr[6] = 0x80000000u;
    call(ctx, zero ? 0x00C7E06C : 0x00C7E09C, func_00C8C890);
    ctx->lr = m_read64(ctx->gpr[1] + 0xC0);
    ctx->gpr[25] = kept25;
    ctx->gpr[26] = kept26;
    ctx->gpr[27] = kept27;
    ctx->gpr[28] = kept28;
    ctx->gpr[29] = kept29;
    ctx->gpr[1] += 0xB0;
}

namespace {
/* The import stubs: the TOC register moves to the TOC of the callee, and the
 * callee runs through the trampoline. */
void import(ppu_context* ctx, void (*target)(ppu_context*)) {
    m_write64(ctx->gpr[1] + 0x28, ctx->gpr[2]);
    ctx->gpr[2] += 0xFA68;
    defer(target);
}
}

void func_007B1820(ppu_context* ctx) { import(ctx, func_00C8D710); }
void func_007B1840(ppu_context* ctx) { import(ctx, func_00C7DFE0); }
void func_007B858C(ppu_context* ctx) { import(ctx, func_00C8CA20); }

/* StreamFormat::SetVertexAttribute. r3 is the stream state, r4 the stream, r5
 * is not read, r6 the attribute slot, r7 the usage and r8 the usage index.
 * The function returns the frequency flag of the attribute. */
void func_007B788C(ppu_context* ctx) {
    const std::uint64_t kept28 = ctx->gpr[28], kept29 = ctx->gpr[29];
    const std::int32_t offset = static_cast<std::int32_t>(
        ((static_cast<std::uint32_t>(ctx->gpr[7]) << 3) & ~7u) + static_cast<std::uint32_t>(ctx->gpr[8]) + 0x20u);
    const std::uint32_t stream = (static_cast<std::uint32_t>(ctx->gpr[4]) << 3) & ~7u;
    const std::uint64_t state = ctx->gpr[3];
    const std::uint32_t slot = static_cast<std::uint32_t>(ctx->gpr[6]);
    push(ctx, 0x90);
    save(ctx, 0x70, kept28);
    save(ctx, 0x78, kept29);
    save(ctx, 0xA0, ctx->lr);
    const std::uint32_t field = m_read8(state + static_cast<std::int64_t>(offset));
    cr_signed(ctx, static_cast<std::int64_t>(field), 0xFF);
    std::uint64_t flag = 0;
    if (!(ctx->cr & 2u)) {
        const std::uint32_t renderer = m_read32(state + 0x70);
        const std::uint32_t records = m_read32(state + 0x80);
        const std::uint32_t stride = m_read32(state + 0x78);
        const std::uint32_t commands = m_read32(ctx->gpr[2] + 0x6228);
        const std::uint32_t record = records + (field << 5) - (field << 3);
        const std::uint32_t at = renderer + stream + 0x2B4u;
        const std::uint32_t vertex = m_read32(at);
        const std::uint32_t data_offset = static_cast<std::uint32_t>(
            static_cast<std::int64_t>(static_cast<std::int32_t>(m_read32(at + 4)))
            * static_cast<std::int64_t>(static_cast<std::int32_t>(stride)));
        ctx->gpr[3] = commands;
        ctx->gpr[4] = slot;
        ctx->gpr[5] = vertex + (m_read32(vertex + 0x4C) << 2) + 0x58u;
        ctx->gpr[6] = field;
        ctx->gpr[7] = data_offset;
        ctx->gpr[8] = m_read32(record + 0x10);
        call(ctx, 0x007B7930, func_007B1840);
        ctx->gpr[2] = m_read64(ctx->gpr[1] + 0x28);
        ctx->gpr[3] = commands;
        call(ctx, 0x007B793C, func_007B1820);
        ctx->gpr[2] = m_read64(ctx->gpr[1] + 0x28);
        ctx->gpr[3] = commands;
        call(ctx, 0x007B7948, func_007B1820);
        ctx->gpr[2] = m_read64(ctx->gpr[1] + 0x28);
        ctx->gpr[3] = commands;
        call(ctx, 0x007B7954, func_007B1820);
        ctx->gpr[2] = m_read64(ctx->gpr[1] + 0x28);
        flag = m_read32(record + 0xC);
    }
    ctx->gpr[3] = flag;
    ctx->lr = m_read64(ctx->gpr[1] + 0xA0);
    ctx->gpr[28] = kept28;
    ctx->gpr[29] = kept29;
    ctx->gpr[1] += 0x90;
}

/* Technique::BindVaryingParams. r3 is the technique. */
void func_007B9A08(ppu_context* ctx) {
    std::uint64_t kept[13];
    for (int r = 19; r != 32; ++r) kept[r - 19] = ctx->gpr[r];
    const std::uint32_t varying = static_cast<std::uint32_t>(ctx->gpr[3] + 0xDCu);
    push(ctx, 0xE0);
    for (int r = 19; r != 32; ++r) save(ctx, 0x78u + static_cast<std::uint64_t>(r - 19) * 8u, kept[r - 19]);
    save(ctx, 0xF0, ctx->lr);
    const std::uint32_t render = m_read32(ctx->gpr[3] + 0x20) + 0x10u;
    std::uint32_t mask = 0;
    for (std::uint32_t stream = 0; stream != 2; ++stream) {
        const std::uint32_t record = render + stream * 8u + 0x2A4u;
        const std::uint32_t object = m_read32(record);
        cr_signed(ctx, static_cast<std::int64_t>(object), 0);
        if (!(ctx->cr & 2u)) {
            std::uint32_t begin = m_read32(varying + 4);
            const std::uint32_t state = m_read32(object + 0x54);
            cr_signed(ctx, static_cast<std::int64_t>(begin), 0);
            if (!(ctx->cr & 2u)) {
                /* srawi of the size: XER[CA] and the count of the elements. */
                const std::int32_t bytes = static_cast<std::int32_t>(m_read32(varying + 8) - begin);
                const bool carry = bytes < 0 && (static_cast<std::uint32_t>(bytes) & 3u) != 0u;
                ctx->xer = (ctx->xer & ~(1u << 29)) | (carry ? 1u << 29 : 0u);
                const std::uint32_t count = static_cast<std::uint32_t>(
                    static_cast<std::int64_t>(bytes >> 2) * 0xAAAAAAABll);
                for (std::uint32_t element = 0; element != count; ++element) {
                    const std::uint32_t at = begin + element * 12u;
                    const std::uint32_t descriptor = m_read32(at + 8);
                    const std::uint32_t slot = m_read32(at + 4);
                    const std::uint32_t usage_index = m_read32(descriptor + 0x3C);
                    const std::uint32_t usage = m_read32(descriptor + 0x38);
                    ctx->gpr[3] = state;
                    ctx->gpr[4] = stream;
                    ctx->gpr[5] = element;
                    ctx->gpr[6] = slot;
                    ctx->gpr[7] = usage;
                    ctx->gpr[8] = usage_index;
                    call(ctx, 0x007B9B6C, func_007B788C);
                    /* The lifted call can move the binding vector: its pointer is read again. */
                    begin = m_read32(varying + 4);
                    const std::uint32_t bits = m_read32(begin + element * 12u + 4);
                    mask |= (bits & 0x20u) ? 0u : (static_cast<std::uint32_t>(ctx->gpr[3]) << (bits & 0x1Fu));
                }
            }
        }
        const std::uint32_t bound = m_read32(record + 4);
        const std::uint32_t current = m_read32(record);
        m_write32(record + 0x14, bound);
        m_write32(record + 0x10, current);
    }
    ctx->gpr[4] = mask;
    ctx->gpr[3] = m_read32(ctx->gpr[2] + 0x6268);
    call(ctx, 0x007B9AF0, func_007B858C);
    ctx->gpr[2] = m_read64(ctx->gpr[1] + 0x28);
    ctx->gpr[0] = m_read64(ctx->gpr[1] + 0xF0);
    ctx->lr = ctx->gpr[0];
    for (int r = 19; r != 32; ++r) ctx->gpr[r] = kept[r - 19];
    ctx->gpr[1] += 0xE0;
}
#endif

/* The lifted route, through the name that the adapter calls. */
void game_original_bind_varying(ppu_context* ctx) {
    ++model_calls;
    func_007B9A08(ctx);
    if (active_replace_in_lifted) {
        const std::uint32_t cmd = case_base + command_at;
        h_write32(cmd + 4u, case_base + replacement_buffer_at + 0x1000u);
    }
    if (inject_mismatch) {
        switch (mismatch_kind) {
        case 1: ctx->xer ^= 1u << 29; break;
        case 2: ctx->gpr[0] ^= 4u; break;
        case 3: ctx->ctr ^= 4u; break;
        case 4: ctx->fpr[3] = -ctx->fpr[3]; break;
        case 5: ctx->vr[5].w[2] ^= 1u; break;
        case 6: ctx->fpscr ^= 1u; break;
        case 7: ctx->vscr ^= 1u; break;
        case 8: ctx->reserve_valid ^= 1; break;
        case 9: ctx->lr ^= 4u; break;
        default: ctx->xer ^= 1u << 29; break;
        }
    }
    in_shadow_replay = true;
}

namespace {
/* The handlers of ReserveFailed. Each one is guest code of the fixture: it
 * has a frame of 0x20 bytes, and r3 is its result. A result of 0 repeats the
 * command. */
void handler_flush(ppu_context* ctx) {
    h_write64(ctx->gpr[1] - 0x20, ctx->gpr[1]);
    ctx->gpr[1] -= 0x20;
    h_write64(ctx->gpr[1] + 0x30, ctx->lr);
    h_write32(ctx->gpr[3] + 8, h_read32(ctx->gpr[3] + 0x10));  // the write pointer returns to the start
    h_write32(ctx->gpr[3] + 0x14, h_read32(ctx->gpr[3] + 0x14) + 1u);
    ctx->gpr[3] = 0;
    ctx->lr = h_read64(ctx->gpr[1] + 0x30);
    ctx->gpr[1] += 0x20;
}

void handler_drop(ppu_context* ctx) {
    h_write64(ctx->gpr[1] - 0x20, ctx->gpr[1]);
    ctx->gpr[1] -= 0x20;
    h_write64(ctx->gpr[1] + 0x30, ctx->lr);
    ctx->gpr[3] = h_read32(ctx->gpr[3] + 0x18);  // a context that is not 0: the command ends
    ctx->lr = h_read64(ctx->gpr[1] + 0x30);
    ctx->gpr[1] += 0x20;
}

void handler_rebind(ppu_context* ctx) {
    h_write64(ctx->gpr[1] - 0x20, ctx->gpr[1]);
    ctx->gpr[1] -= 0x20;
    h_write64(ctx->gpr[1] + 0x30, ctx->lr);
    h_write32(ctx->gpr[3] + 8, h_read32(ctx->gpr[3] + 0x10));
    h_write32(ctx->gpr[3] + 0x14, h_read32(ctx->gpr[3] + 0x14) + 1u);
    h_write32(h_read32(ctx->gpr[3] + 0x1C) + 0, h_read32(ctx->gpr[3] + 0x20));      // the binding vector moves
    h_write32(h_read32(ctx->gpr[3] + 0x1C) + 4, h_read32(ctx->gpr[3] + 0x24));
    ctx->gpr[3] = 0;
    ctx->lr = h_read64(ctx->gpr[1] + 0x30);
    ctx->gpr[1] += 0x20;
}

/* Replaces both the command buffer write pointer and its limit with a larger
 * replacement buffer at replacement_buffer_at. */
void handler_replace(ppu_context* ctx) {
    h_write64(ctx->gpr[1] - 0x20, ctx->gpr[1]);
    ctx->gpr[1] -= 0x20;
    h_write64(ctx->gpr[1] + 0x30, ctx->lr);
    h_write32(ctx->gpr[3] + 8, h_read32(ctx->gpr[3] + 0x28));
    h_write32(ctx->gpr[3] + 4, h_read32(ctx->gpr[3] + 0x2C));
    h_write32(ctx->gpr[3] + 0x14, h_read32(ctx->gpr[3] + 0x14) + 1u);
    ctx->gpr[3] = 0;
    ctx->lr = h_read64(ctx->gpr[1] + 0x30);
    ctx->gpr[1] += 0x20;
}
}

/* The indirect call of the guest: ctr selects the handler. */
extern "C" void ps3_indirect_call(ppu_context* ctx) {
    if (++handler_calls > 1000) fail("the handler repeats the command without end");
    if (ctx->ctr == flush_address) { handler_flush(ctx); return; }
    if (ctx->ctr == drop_address) { handler_drop(ctx); return; }
    if (ctx->ctr == rebind_address) { handler_rebind(ctx); return; }
    if (ctx->ctr == replace_address) { handler_replace(ctx); return; }
    fail("an indirect call to an address without a handler");
}

#ifdef MOTORSTORM_BIND_VARYING_REAL_LIFTED
/* The runtime symbols that the real header names. The out-of-line gate of
 * the fixture reads the same bytes and counts. */
#undef vm_read8
#undef vm_read16
#undef vm_read32
#undef vm_read64
#undef vm_write8
#undef vm_write16
#undef vm_write32
#undef vm_write64
extern "C" {
std::uint32_t ppu_hle_inject_base = 0xFFFF0000u;
std::uint8_t vm_read8(std::uint64_t a) { ++native_reads; ++native_routed; return h_read8(a); }
std::uint16_t vm_read16(std::uint64_t a) { ++native_reads; ++native_routed; return static_cast<std::uint16_t>(h_read32(a) >> 16); }
std::uint32_t vm_read32(std::uint64_t a) { ++native_reads; ++native_routed; return h_read32(a); }
std::uint64_t vm_read64(std::uint64_t a) { ++native_reads; ++native_routed; return h_read64(a); }
void observe_real_write(std::uint64_t a, std::uint32_t bytes) {
    if (!in_shadow_replay) return;
    const std::uint32_t ea = static_cast<std::uint32_t>(a);
    const std::uint32_t stack = case_base + stack_at;
    if (!(ea >= stack - scratch_below && static_cast<std::uint64_t>(ea) + bytes <= stack + scratch_above))
        ++shadow_live_writes;
    if ((ppu_fm_kind[ea >> PPU_FM_PAGE_SHIFT] & PPU_FM_K_COH)
        || (g_spu_coh_armed != 0 && spu_coh_bitmap_test(ea) != 0))
        ++shadow_coh_notifies;
}
void vm_write8(std::uint64_t a, std::uint8_t v) {
    ++native_writes; ++native_routed; observe_real_write(a, 1u); h_write8(a, v);
}
void vm_write16(std::uint64_t a, std::uint16_t v) {
    ++native_writes; ++native_routed; observe_real_write(a, 2u); h_write32(a, static_cast<std::uint32_t>(v) << 16);
}
void vm_write32(std::uint64_t a, std::uint32_t v) {
    ++native_writes; ++native_routed; observe_real_write(a, 4u); h_write32(a, v);
}
void vm_write64(std::uint64_t a, std::uint64_t v) {
    ++native_writes; ++native_routed; observe_real_write(a, 8u); h_write64(a, v);
}
void ppu_fm_refpoll(void) { fail("the page of the reference poll is not in the fixture"); }
void ppu_fm_hotread8(std::uint32_t, void*) {}
void ppu_fm_hotread16(std::uint32_t, void*) {}
void ppu_fm_hotread32(std::uint32_t, std::uint32_t, void*) {}
void ppu_fm_hotread64(std::uint32_t, std::uint64_t, void*) {}
void ppu_fm_count_hit(unsigned) {}
volatile std::uint32_t vm_read_sync_any = 0;
volatile unsigned char vm_read_sync_pages[PPU_FM_PAGES];
void vm_read_sync_dispatch(std::uint32_t, std::uint32_t) {}
std::uint32_t sysmem_spu_alias_fixup(std::uint32_t ea) {
    if (ea >= heap_arena && ea < heap_arena + arena_size &&
        (ppu_fm_kind[ea >> PPU_FM_PAGE_SHIFT] & PPU_FM_K_ALIAS))
        return ea - PPU_FM_ALIAS_DELTA;
    return ea;
}
}
#endif

namespace {
/* The table of the cases. The lifted route gives the expected result of each
 * case. `fallback` is the route of a case in the native mode. */
std::vector<Case> cases() {
    std::vector<Case> items;
    const auto add = [&](const char* name, void (*set)(Case&)) {
        Case item{name};
        set(item);
        items.push_back(item);
    };
    add("one element", [](Case& c) { c.elements = 1; });
    add("two elements", [](Case& c) { c.elements = 2; });
    add("three elements", [](Case& c) { c.elements = 3; });
    add("four elements", [](Case& c) { c.elements = 4; });
    add("ninety-six elements", [](Case& c) { c.elements = 96; });
    add("empty binding vector", [](Case& c) { c.elements = 0; });
    add("null binding vector", [](Case& c) { c.null_vector = true; });
    add("second stream skipped", [](Case& c) { c.skip[1] = true; });
    add("first stream skipped", [](Case& c) { c.skip[0] = true; });
    add("both streams skipped", [](Case& c) { c.skip[0] = c.skip[1] = true; });
    add("attribute byte 0xFF in one stream", [](Case& c) { c.no_attribute[1] = true; });
    add("every second attribute byte is 0xFF", [](Case& c) { c.half_missing = true; });
    add("no carry before the call", [](Case& c) { c.xer = 0; });
    add("vector of 50 bytes", [](Case& c) { c.elements = 4; c.bytes = 50; });
    /* The command buffer. Each attribute writes five commands: two in the
     * lifted call and three inline. The eight attributes of the four elements
     * need 320 bytes, and the final command 8 bytes more. */
    add("one command of room after the call", [](Case& c) { c.room = 328; c.handler = Handler::flush; });
    add("command buffer full at the final command", [](Case& c) { c.room = 328; c.last_room = 0; c.handler = Handler::flush; });
    add("command buffer short by one command", [](Case& c) { c.room = 312; c.handler = Handler::flush; });
    add("command buffer full in a lifted call", [](Case& c) { c.room = 128; c.handler = Handler::flush; });
    add("command buffer full in an inline command", [](Case& c) { c.room = 144; c.handler = Handler::flush; });
    add("command buffer full without a handler", [](Case& c) { c.room = 144; });
    add("command dropped by the handler", [](Case& c) { c.room = 144; c.handler = Handler::drop; });
    add("command dropped at the final command", [](Case& c) {
        c.elements = 1;
        c.room = 328;
        c.last_room = 4;
        c.handler = Handler::drop;
    });
    add("binding vector moved by the handler", [](Case& c) { c.room = 128; c.handler = Handler::rebind; });
    add("command buffer and limit replaced by the handler", [](Case& c) { c.room = 128; c.handler = Handler::replace; });
    add("command buffer and limit replaced on last command", [](Case& c) {
        c.room = 328;
        c.last_room = 4;
        c.handler = Handler::replace;
    });
    add("reserve metadata replaced during lifted call", [](Case& c) {
        c.elements = 1;
        c.room = 328;
        c.replace_in_lifted = true;
    });
    /* The context word of the command buffer: the write pointer of the entry.
     * The mode 1 entry counts a call as overflow only when the limit is the
     * same and the write pointer moved forward by more than shadow_cap. */
    add("handler replaces the limit with a distant buffer", [](Case& c) {
        c.room = 128;
        c.handler = Handler::replace;
        c.far_replacement = true;
    });
    add("handler moves the write pointer back", [](Case& c) {
        c.room = 128;
        c.pointer_offset = 0x100;
        c.handler = Handler::flush;
    });
    add("write pointer above the limit", [](Case& c) { c.inverted_pointer = true; });
    add("overlapping command buffers", [](Case& c) { c.overlap_buffers = true; });
    add("world in the alias window", [](Case& c) { c.heap = true; });
    add("route bit on another page", [](Case& c) {
        c.mark = static_cast<unsigned char>(PPU_FM_K_READ | PPU_FM_K_SYNC);
        c.marked = free_page;
    });
    add("route bit on the page of the technique", [](Case& c) {
        c.mark = static_cast<unsigned char>(PPU_FM_K_READ | PPU_FM_K_SYNC);
        c.marked = self_at;
        c.expect_routed = true;
    });
    add("route bit on the page of the binding vector", [](Case& c) {
        c.mark = static_cast<unsigned char>(PPU_FM_K_READ | PPU_FM_K_SYNC);
        c.marked = vector_at;
        c.expect_routed = true;
    });
    add("route bit on the page of the descriptors", [](Case& c) {
        c.mark = static_cast<unsigned char>(PPU_FM_K_READ | PPU_FM_K_SLOW_R);
        c.marked = descriptors_at;
        c.expect_routed = true;
    });
    add("coherent page of the command buffer", [](Case& c) {
        c.mark = static_cast<unsigned char>(PPU_FM_K_WRITE | PPU_FM_K_COH);
        c.marked = buffer_at;
        c.expect_routed = true;
    });
    add("alias page of the descriptors", [](Case& c) {
        c.heap = true;
        c.mark = static_cast<unsigned char>(PPU_FM_K_ALIAS);
        c.marked = descriptors_at;
    });
    add("alias page of the command buffer", [](Case& c) {
        c.heap = true;
        c.mark = static_cast<unsigned char>(PPU_FM_K_ALIAS);
        c.marked = buffer_at;
    });
    add("coherent page on the guest stack", [](Case& c) {
        c.mark = static_cast<unsigned char>(PPU_FM_K_WRITE | PPU_FM_K_COH);
        c.marked = stack_at;
    });
    add("spin detector on", [](Case& c) { c.spin = 1; c.fallback = true; });
    add("diagnostic route on", [](Case& c) { c.slow = 1; c.fallback = true; });
    add("bound below the world", [](Case& c) { c.bound = low_arena + 0x1000; c.expect_routed = true; });
    add("reserved line in the command buffer", [](Case& c) { c.armed = 1; });
    add("real guest layout 3.5 MiB command buffer", [](Case& c) {
        c.real_layout = true;
        c.elements = 4;
        c.room = static_cast<int>(cmd_real_room);
    });
    add("command writes beyond shadow cap", [](Case& c) {
        c.real_layout = true;
        c.elements = 820;
        c.room = static_cast<int>(cmd_real_room);
    });
    return items;
}

/* The shadow mode compares only when diagnostics are off, buffers do not
 * overlap, the stack scratch is plain, no reserve path runs, and the bytes
 * written by the call fit in the captured shadow window. */
bool compared_expected(const Case& item) {
    if (item.slow || item.spin || item.overlap_buffers || item.replace_in_lifted || item.inverted_pointer) return false;
#if PPU_FM4
    if ((item.mark & PPU_FM_K_ALIAS) && item.marked == buffer_at) return false;
#else
    if (item.heap) return false;
#endif
    if (item.mark != 0 && item.marked == stack_at) return false;
    if (item.bound && static_cast<std::uint64_t>(base_of(item) + stack_at + scratch_above) > item.bound) return false;
    if (item.real_layout) {
        const std::uint32_t needed = 8u * 5u * bound_attributes + 8u;
        return item.room > 0
            && static_cast<std::uint32_t>(item.room) >= needed
            && needed <= shadow_cap;
    }
    return item.room > 0
        && item.last_room > 0
        && static_cast<std::uint32_t>(item.room) >= 8u * 5u * bound_attributes
        && static_cast<std::uint32_t>(item.last_room) >= 8u
        && 8u * 5u * bound_attributes <= shadow_cap;
}

bool native_expected(const Case& item) {
    return !item.fallback;
}

/* The result of one call: the context, and the bytes of the three arenas. The
 * scratch of the guest stack is not a result: the lifted route has one frame
 * more than the native entry below each call of a lifted callee. */
struct Snapshot {
    ppu_context context;
    std::vector<std::uint8_t> memory;
    explicit Snapshot(const ppu_context& ctx)
        : context(ctx),
          memory(static_cast<std::size_t>(arena_count) * arena_size
                 + (active_real_layout ? static_cast<std::size_t>(big_vector_size + cmd_snapshot_size) : 0u)) {
        for (std::uint32_t index = 0; index != arena_count; ++index)
            std::memcpy(&memory[static_cast<std::size_t>(index) * arena_size], vm_base + arena_base(index), arena_size);
        if (active_real_layout) {
            const std::size_t vec_off = static_cast<std::size_t>(arena_count) * arena_size;
            std::memcpy(&memory[vec_off], vm_base + big_vector_arena, big_vector_size);
            std::memcpy(&memory[vec_off + big_vector_size], vm_base + cmd_arena, cmd_snapshot_size);
        }
        const std::size_t stack = static_cast<std::size_t>(case_base == heap_arena) * arena_size + stack_at;
        std::memset(&memory[stack - scratch_below], 0, scratch_below + scratch_above);
    }
};

/* Observable contract registers: r0 (caller LR in lifted epilogue), r1, r2,
 * r13 to r31, cr, lr, xer, fpr[0..31], vr[0..31], fpscr, vscr, ctr, cia,
 * thread_id, and the reservation state. */
const char* kept_difference(const ppu_context& a, const ppu_context& b) {
    if (a.gpr[0] != b.gpr[0]) return "r0";
    if (a.gpr[1] != b.gpr[1]) return "r1";
    if (a.gpr[2] != b.gpr[2]) return "r2";
    for (int r = 13; r != 32; ++r) if (a.gpr[r] != b.gpr[r]) return "a non-volatile register";
    if (a.cr != b.cr) return "cr";
    if (a.lr != b.lr) return "lr";
    if (a.xer != b.xer) return "xer";
    if (std::memcmp(a.fpr, b.fpr, sizeof a.fpr) != 0) return "an fpr";
    if (std::memcmp(a.vr, b.vr, sizeof a.vr) != 0) return "a vr";
    if (a.fpscr != b.fpscr) return "fpscr";
    if (a.vscr != b.vscr) return "vscr";
    if (a.ctr != b.ctr) return "ctr";
    if (a.cia != b.cia) return "cia";
    if (a.thread_id != b.thread_id) return "thread_id";
    if (a.reserve_addr != b.reserve_addr || a.reserve_value != b.reserve_value
        || a.reserve_valid != b.reserve_valid) return "the reservation";
    return nullptr;
}

struct Result {
    bool ok;
    bool native;     // the adapter did not call the lifted route for the result
    bool compared;   // the shadow mode compares the call
    char text[192];
};

/* One case. The lifted route gives the expected result. Then the adapter runs
 * on the same input. In the shadow mode the lifted route is also the result of
 * the adapter, and the adapter leaves no other byte. */
Result run_case(const Case& item, const char* mode) {
    Result result{};
    case_base = base_of(item);
    active_real_layout = item.real_layout;
    reset_world(item);
    ppu_context expected;
    entry_registers(expected, item);
    build(item);
    result.compared = compared_expected(item);
    const bool reference = std::strcmp(mode, "reference") == 0;
    const bool cap = std::strcmp(mode, "cap") == 0;
    const bool shadow = cap || std::strcmp(mode, "shadow") == 0;
    reset_counters();
    active_replace_in_lifted = shadow && item.replace_in_lifted;
    if (active_replace_in_lifted) game_original_bind_varying(&expected);
    else func_007B9A08(&expected);
    if (stack_low < case_base + stack_at - scratch_below) fail("the lifted route wrote below its scratch zone");
    const Snapshot lifted(expected);
    const int lifted_handlers = handler_calls;

    reset_world(item);
    ppu_context actual;
    entry_registers(actual, item);
    build(item);
    reset_counters();
    active_replace_in_lifted = shadow && item.replace_in_lifted;
    native_bind_varying(&actual);
    active_replace_in_lifted = false;
    const bool native = native_expected(item);
    result.native = model_calls == 0;
    result.ok = true;
    result.text[0] = 0;
    /* The calls of the lifted route through the adapter. The reference mode,
     * the shadow mode and a fallback make one call. */
    const int calls = reference || shadow || !native ? 1 : 0;
    if (model_calls != calls) {
        std::snprintf(result.text, sizeof result.text, "the adapter made %d calls of the lifted route, expected %d",
                      model_calls, calls);
        result.ok = false;
    }
    if (result.ok && shadow && shadow_live_writes != 0) {
        std::snprintf(result.text, sizeof result.text,
                      "shadow replay wrote %d words to live shared memory", shadow_live_writes);
        result.ok = false;
    }
    if (result.ok && shadow && shadow_coh_notifies != 0) {
        std::snprintf(result.text, sizeof result.text,
                      "shadow replay triggered %d coherent write notifies", shadow_coh_notifies);
        result.ok = false;
    }
    if (result.ok && shadow && handler_calls != lifted_handlers) {
        std::snprintf(result.text, sizeof result.text,
                      "shadow replay called reserve handlers %d times, expected %d", handler_calls, lifted_handlers);
        result.ok = false;
    }
#ifndef MOTORSTORM_BIND_VARYING_REAL_LIFTED
    /* The gate of the fixture counts the writes of the adapter. A fallback
     * comes before the first write. */
    if (result.ok && !reference && !shadow && !native && native_writes != 0) {
        std::snprintf(result.text, sizeof result.text, "the adapter wrote %d words before its fallback", native_writes);
        result.ok = false;
    }
    if (result.ok && !reference && !shadow && native && native_writes == 0) {
        std::snprintf(result.text, sizeof result.text, "the native entry wrote no word");
        result.ok = false;
    }
    if (result.ok && !reference && !shadow && native && item.expect_routed && native_routed == 0) {
        std::snprintf(result.text, sizeof result.text, "a routed page did not go through the gate slow path");
        result.ok = false;
    }
    if (result.ok && !reference && !shadow && native && (bad_write_order || inv_stage != 0)) {
        std::snprintf(result.text, sizeof result.text,
                      "invalidate command broke payload, pointer-advance, opcode write order");
        result.ok = false;
    }
    if (result.ok && stub_error) {
        std::snprintf(result.text, sizeof result.text, "%s", stub_error);
        result.ok = false;
    }
#else
    (void)native_writes;
#endif
    const Snapshot after(actual);
    const char* field = kept_difference(lifted.context, after.context);
    if (result.ok && field) {
        std::snprintf(result.text, sizeof result.text, "%s differs", field);
        result.ok = false;
    }
    const std::size_t arenas_bytes = static_cast<std::size_t>(arena_count) * arena_size;
    for (std::size_t index = 0; result.ok && index != lifted.memory.size(); ++index) {
        if (lifted.memory[index] == after.memory[index]) continue;
        std::uint32_t ea = 0;
        if (index < arenas_bytes) {
            const std::uint32_t arena = static_cast<std::uint32_t>(index / arena_size);
            ea = arena_base(arena) + static_cast<std::uint32_t>(index % arena_size);
        } else if (index < arenas_bytes + big_vector_size) {
            ea = big_vector_arena + static_cast<std::uint32_t>(index - arenas_bytes);
        } else {
            ea = cmd_arena + static_cast<std::uint32_t>(index - arenas_bytes - big_vector_size);
        }
        std::snprintf(result.text, sizeof result.text, "byte 0x%08X differs: lifted 0x%02X, adapter 0x%02X",
                      ea, lifted.memory[index], after.memory[index]);
        result.ok = false;
    }
    return result;
}

int run_cases(const char* mode) {
    int failures = 0, native = 0, compared = 0;
    std::vector<Case> items = cases();
    /* FIXTURE_CASE keeps the cases whose name holds the value. */
    if (const char* filter = std::getenv("FIXTURE_CASE"))
        items.erase(std::remove_if(items.begin(), items.end(),
                    [filter](const Case& item) { return !std::strstr(item.name, filter); }), items.end());
    const bool shadow = std::strcmp(mode, "shadow") == 0;
    for (const Case& item : items) {
        const Result result = run_case(item, mode);
        native += result.native ? 1 : 0;
        compared += result.compared ? 1 : 0;
        if (result.ok) {
            if (shadow) std::printf("ok %s route=lifted compared=%d\n", item.name, result.compared ? 1 : 0);
            else std::printf("ok %s route=%s\n", item.name, result.native ? "native" : "lifted");
        } else {
            ++failures;
            std::printf("FAIL %s: %s\n", item.name, result.text);
        }
    }
    if (shadow)
        std::printf("%s %s cases=%zu compared=%d failed=%d\n", failures ? "FAIL" : "PASS", mode, items.size(),
                    compared, failures);
    else
        std::printf("%s %s cases=%zu native=%d failed=%d\n", failures ? "FAIL" : "PASS", mode, items.size(),
                    native, failures);
    return failures ? 1 : 0;
}
}

/* Two calls in shadow mode on the real 3.5 MiB guest command buffer: one call
 * whose writes fit inside the 64 KiB captured window (compared) and one call
 * whose writes pass the captured window (shadow_overflow fallback). */
int run_cap() {
    Case fits{"real guest layout 3.5 MiB command buffer"};
    fits.real_layout = true;
    fits.elements = 4;
    fits.room = static_cast<int>(cmd_real_room);
    Case overflows{"command writes beyond shadow cap"};
    overflows.real_layout = true;
    overflows.elements = 820;
    overflows.room = static_cast<int>(cmd_real_room);
    const Case items[2] = {fits, overflows};
    int failures = 0, compared = 0;
    for (const Case& item : items) {
        const Result result = run_case(item, "cap");
        compared += result.compared ? 1 : 0;
        if (!result.ok) {
            ++failures;
            std::printf("FAIL %s: %s\n", item.name, result.text);
        } else {
            std::printf("ok %s route=lifted compared=%d\n", item.name, result.compared ? 1 : 0);
        }
    }
    std::printf("%s cap cases=2 compared=%d failed=%d\n", failures ? "FAIL" : "PASS", compared, failures);
    return failures ? 1 : 0;
}

/* Nine shadow calls where the lifted route perturbs each observable register
 * class: XER[CA], r0, CTR, FPR, VR, FPSCR, VSCR, reservation state, and LR.
 * Shadow mode must detect every mismatch and keep the lifted result. */
int run_mismatch() {
    const char* const labels[9] = {
        "xer", "r0", "ctr", "fpr", "vr", "fpscr", "vscr", "reservation", "lr"
    };
    int failures = 0;
    for (int kind = 1; kind <= 9; ++kind) {
        Case item{"injected shadow mismatch"};
        item.elements = 1;
        case_base = base_of(item);
        reset_world(item);
        ppu_context expected;
        entry_registers(expected, item);
        build(item);
        reset_counters();
        inject_mismatch = true;
        mismatch_kind = kind;
        game_original_bind_varying(&expected);
        const Snapshot lifted(expected);

        reset_world(item);
        ppu_context actual;
        entry_registers(actual, item);
        build(item);
        reset_counters();
        native_bind_varying(&actual);
        inject_mismatch = false;
        mismatch_kind = 0;
        const Snapshot after(actual);
        if (model_calls != 1 || shadow_live_writes != 0 || shadow_coh_notifies != 0) {
            std::printf("FAIL %s (%s): calls=%d live_writes=%d coh=%d\n",
                        item.name, labels[kind - 1], model_calls, shadow_live_writes, shadow_coh_notifies);
            ++failures;
            continue;
        }
        if (const char* field = kept_difference(lifted.context, after.context)) {
            std::printf("FAIL %s (%s): %s differs from lifted result\n", item.name, labels[kind - 1], field);
            ++failures;
            continue;
        }
        if (lifted.memory != after.memory) {
            std::printf("FAIL %s (%s): memory differs from lifted result\n", item.name, labels[kind - 1]);
            ++failures;
            continue;
        }
        std::printf("ok %s %s route=lifted compared=1\n", item.name, labels[kind - 1]);
    }
    std::printf("%s mismatch cases=9 compared=9 failed=%d\n", failures ? "FAIL" : "PASS", failures);
    return failures ? 1 : 0;
}

/* A value of the switch that the adapter refuses. */
int run_switch() {
    set_variable("2");
    ppu_context ctx{};
    try {
        native_bind_varying(&ctx);
    } catch (const std::exception& error) {
        std::printf("message=%s\nPASS switch\n", error.what());
        return 0;
    }
    std::printf("FAIL switch: the adapter accepted the value 2\n");
    return 1;
}

/* Five calls of the adapter: four through the native entry and one through
 * the lifted route. */
int run_report() {
    const std::vector<Case> items = cases();
    const char* const names[] = {"one element", "two elements", "spin detector on", "three elements", "four elements"};
    int failures = 0;
    for (const char* name : names) {
        for (const Case& item : items) {
            if (std::strcmp(item.name, name) != 0) continue;
            const Result result = run_case(item, "native");
            if (!result.ok) {
                ++failures;
                std::printf("FAIL %s: %s\n", item.name, result.text);
            }
        }
    }
    std::printf("%s report calls=5 failed=%d\n", failures ? "FAIL" : "PASS", failures);
    return failures ? 1 : 0;
}

namespace {
constexpr int warm_calls = 3, timed_calls = 20;

/* One call after a copy of the input bytes. The copy is not in the time. The
 * clock is steady. */
double one_call(void (*entry)(ppu_context*), const std::vector<std::uint8_t>& input, const ppu_context& context) {
    std::memcpy(vm_base + case_base, input.data(), arena_size);
    ppu_context ctx = context;
    const std::chrono::steady_clock::time_point start = std::chrono::steady_clock::now();
    entry(&ctx);
    const std::chrono::steady_clock::time_point stop = std::chrono::steady_clock::now();
    return std::chrono::duration<double, std::micro>(stop - start).count();
}

struct Timing { double median, low, high; };

Timing statistics(std::vector<double> samples) {
    std::sort(samples.begin(), samples.end());
    return Timing{samples[samples.size() / 2], samples.front(), samples.back()};
}
}

/* The largest case through the two routes. The warm-up calls come first. Then
 * each timed call of the lifted route is next to a timed call of the native
 * entry. The input bytes are the same before each call. */
int run_time() {
    Case item{"ninety-six elements"};
    item.elements = 96;
    case_base = base_of(item);
    reset_world(item);
    ppu_context context;
    entry_registers(context, item);
    build(item);
    const std::vector<std::uint8_t> input(vm_base + case_base, vm_base + case_base + arena_size);
    std::vector<double> lifted, native;
    for (int i = 0; i != warm_calls; ++i) {
        one_call(func_007B9A08, input, context);
        one_call(native_bind_varying, input, context);
    }
    for (int i = 0; i != timed_calls; ++i) {
        lifted.push_back(one_call(func_007B9A08, input, context));
        native.push_back(one_call(native_bind_varying, input, context));
    }
    const Timing a = statistics(lifted), b = statistics(native);
    std::printf("time lifted calls=%d median_us=%.4f low_us=%.4f high_us=%.4f\n", timed_calls, a.median, a.low, a.high);
    std::printf("time native calls=%d median_us=%.4f low_us=%.4f high_us=%.4f\n", timed_calls, b.median, b.low, b.high);
    std::printf("time lifted/native ratio=%.3f elements=%d\n", a.median / b.median, item.elements);
#ifdef MOTORSTORM_BIND_VARYING_REAL_LIFTED
    const char* route = "lifted";
#else
    const char* route = "model";
#endif
    std::printf("PASS time %s\n", route);
    return 0;
}

int main(int argc, char** argv) {
    const std::string mode = argc > 1 ? argv[1] : "";
    map_world();
    /* The adapter reads MS_NATIVE_BIND_VARYING at its first call. The switch
     * mode sets the value in run_switch. */
    const char* const variable = mode == "reference" ? "0"
        : (mode == "shadow" || mode == "cap" || mode == "mismatch") ? "shadow" : "1";
    set_variable(variable);
    if (mode == "reference" || mode == "native" || mode == "shadow") return run_cases(mode.c_str());
    if (mode == "cap") return run_cap();
    if (mode == "mismatch") return run_mismatch();
    if (mode == "switch") return run_switch();
    if (mode == "report") return run_report();
    if (mode == "time") return run_time();
    fail("unknown mode: reference, native, shadow, cap, mismatch, switch, report or time");
}
