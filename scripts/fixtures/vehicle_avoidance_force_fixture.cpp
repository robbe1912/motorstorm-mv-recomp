// Fixture of scripts/check_vehicle_avoidance_force.py.
// The build adds "vendor_helpers.inc" (the float, VMX and rotate helpers of
// the lifter) and, in lifted mode, "lifted_bodies.inc" (the lifted target body
// and its five lifted callees). The adapter is the second source file.
//
// The fixture builds a small guest world: a node table, a manager, helper
// nodes, a driver, a TOC constant pool and a stack. Mode "0" and mode "2" must
// call the original only. Mode "1" must match the original bit for bit: the
// result, the 0x470 frame bytes, the non-volatile registers, the sequence of
// guest calls and the whole guest memory image. Mode "shadow" must leave the
// result of the original in place.
#include "vehicle_avoidance_force_api.h"

#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <functional>
#include <iterator>
#include <random>
#include <string>
#include <utility>
#include <vector>

#include "vendor_helpers.inc"

#ifdef MOTORSTORM_VEHICLE_AVOIDANCE_LIFTED
void func_00010E94(ppu_context*);
void func_000737F4(ppu_context*);
void func_001098A8(ppu_context*);
void func_00108914(ppu_context*);
void func_001088CC(ppu_context*);
void func_00108B08(ppu_context*);
#include "lifted_bodies.inc"
#endif

void motorstorm_vehicle_avoidance_force(ppu_context*);
void game_original_vehicle_avoidance_force(ppu_context*);
extern int g_original_mark;   // size of the call log when the original started

// ---------------------------------------------------------------------------
// Guest memory and fast memory state
// ---------------------------------------------------------------------------

constexpr std::uint32_t kImage = 0x00800000;          // direct image, then the alias image of routed pages
constexpr std::uint32_t kStack = 0x00080000;          // entry stack pointer
constexpr std::uint32_t kStaleLow = kStack - 0x600;   // callee scratch below the frame
constexpr std::uint32_t kStaleHigh = kStack + 0x4B0;
constexpr std::uint32_t kResult = 0x00090000;
constexpr std::uint32_t kDriver = 0x00100000;
constexpr std::uint32_t kToc = 0x00200000;
constexpr std::uint32_t kNodesGlobal = 0x00300000;    // toc[-0x7190]
constexpr std::uint32_t kManager = 0x00310000;
constexpr std::uint32_t kNodes = 0x00400000;          // helper nodes, stride 0x170
constexpr std::uint32_t kSpline = 0x00500000;
constexpr std::uint32_t kMask = 0x00600000;           // toc[-0x70F4]
constexpr std::uint32_t kTail = 0x00601000;           // toc[-0x70F0]
constexpr std::uint32_t kClasses = 0x00602000;        // toc[-0x7200], eight vectors
constexpr std::uint32_t kListTable = 0x00603000;      // toc[-0x724C]
constexpr std::uint32_t kListCount = 0x00604000;      // toc[-0x70EC]
constexpr std::uint32_t kForceLow = 0x00605000;       // toc[-0x70E4]
constexpr std::uint32_t kForceHigh = 0x00606000;      // toc[-0x70E8]
constexpr std::uint32_t kTransformConst = 0x00607000; // toc[-0x710C], vector constant of func_000737F4
constexpr std::uint32_t kWindow = 0x45000000;         // start of the RSX alias window
constexpr int kMaxNodes = 24;
constexpr int kMaxList = 64;

std::vector<std::uint8_t> g_image_native(2 * kImage), g_image_reference(2 * kImage);
std::uint8_t* vm_base = nullptr;
std::uint32_t ppu_vm_size = 0;
volatile std::uint32_t ppu_fm_slow = 0;
volatile std::uint32_t ppu_fm_spin_det = 0;
volatile int g_spu_coh_armed = 0;
unsigned char ppu_fm_kind[PPU_FM_PAGES];
unsigned char g_spu_coh_bitmap[PPU_FM_COH_BITMAP_BYTES];

extern "C" {
PPU_THREAD_LOCAL void (*g_trampoline_fn)(void*) = nullptr;
}

int g_read_syncs = 0;
std::uint32_t g_coh_line = 0xFFFFFFFFu;   // the one armed 128-byte coherency line

void vm_cpu_read_sync(std::uint32_t, std::uint32_t) { ++g_read_syncs; }

int spu_coh_bitmap_test(std::uint32_t address) {
    return (address >> PPU_FM_COH_LINE_SHIFT) == g_coh_line ? 1 : 0;
}

inline std::uint32_t at(std::uint32_t address) { return address; }

// A page with a route bit reads and writes through the alias image. The
// scalar helpers of the lifted code then see other bytes than a direct access.
inline std::uint8_t* routed(std::uint32_t address) {
    return ppu_fm_kind[address >> PPU_FM_PAGE_SHIFT] ? vm_base + kImage + address : vm_base + address;
}

std::uint8_t vm_read8(std::uint64_t address) {
    return *routed(static_cast<std::uint32_t>(address));
}

std::uint32_t vm_read32(std::uint64_t address) {
    std::uint32_t v;
    std::memcpy(&v, routed(static_cast<std::uint32_t>(address)), 4);
    return fixture_bswap32(v);
}

std::uint64_t vm_read64(std::uint64_t address) {
    std::uint64_t v;
    std::memcpy(&v, routed(static_cast<std::uint32_t>(address)), 8);
    return fixture_bswap64(v);
}

void vm_write32(std::uint64_t address, std::uint32_t val) {
    const std::uint32_t be = fixture_bswap32(val);
    std::memcpy(routed(static_cast<std::uint32_t>(address)), &be, 4);
}

void vm_write64(std::uint64_t address, std::uint64_t val) {
    const std::uint64_t be = fixture_bswap64(val);
    std::memcpy(routed(static_cast<std::uint32_t>(address)), &be, 8);
}

// ---------------------------------------------------------------------------
// Guest memory helpers of the fixture
// ---------------------------------------------------------------------------

void put32(std::uint32_t address, std::uint32_t value) {
    const std::uint32_t be = fixture_bswap32(value);
    std::memcpy(vm_base + address, &be, 4);
}

void put64(std::uint32_t address, std::uint64_t value) {
    const std::uint64_t be = fixture_bswap64(value);
    std::memcpy(vm_base + address, &be, 8);
}

void put_bytes(std::uint32_t address, const void* source, std::size_t bytes) {
    std::memcpy(vm_base + address, source, bytes);
}

std::uint32_t get32(std::uint32_t address) {
    std::uint32_t v;
    std::memcpy(&v, vm_base + address, 4);
    return fixture_bswap32(v);
}

float bits_to_float(std::uint32_t bits) {
    float f;
    std::memcpy(&f, &bits, 4);
    return f;
}

std::uint32_t float_to_bits(float f) {
    std::uint32_t bits;
    std::memcpy(&bits, &f, 4);
    return bits;
}

double load_float(std::uint64_t address) {
    return bits_to_float(vm_read32(address));
}

void store_float(std::uint64_t address, double value) {
    vm_write32(address, float_to_bits(static_cast<float>(value)));
}

void set_cr(ppu_context* ctx, int field, std::uint32_t value) {
    ctx->cr = (ctx->cr & ~(0xFu << (4 * field))) | (value << (4 * field));
}

std::uint32_t compare_signed(std::int64_t a, std::int64_t b) {
    return (a < b) ? 8 : (a > b) ? 4 : 2;
}

// Raw guest vectors in a small register file. Each operation is a vendor helper.
struct Vx {
    u128 r[32];
    void lvsl_perm(int d, int s, std::uint64_t address) {
        u128 p;
        const std::uint8_t b = static_cast<std::uint8_t>(address & 0xFu);
        for (int i = 0; i < 16; ++i) p.bytes[i] = static_cast<std::uint8_t>(b + i);
        ppu_vx_perm(&r[d], &r[s], &r[s], &p);
    }

    void clear(int d) { std::memset(&r[d], 0, 16); }
    void splat(int d, int s, int lane) {
        std::uint32_t* dv = reinterpret_cast<std::uint32_t*>(&r[d]);
        const std::uint32_t value = reinterpret_cast<const std::uint32_t*>(&r[s])[lane];
        dv[0] = dv[1] = dv[2] = dv[3] = value;
    }
    void shift(int d, int a, int b, int count) {
        std::uint8_t tmp[32];
        std::memcpy(tmp, &r[a], 16);
        std::memcpy(tmp + 16, &r[b], 16);
        std::memcpy(&r[d], tmp + count, 16);
    }
    void or_(int d, int a, int b) {
        std::uint64_t* dv = reinterpret_cast<std::uint64_t*>(&r[d]);
        const std::uint64_t* av = reinterpret_cast<const std::uint64_t*>(&r[a]);
        const std::uint64_t* bv = reinterpret_cast<const std::uint64_t*>(&r[b]);
        dv[0] = av[0] | bv[0];
        dv[1] = av[1] | bv[1];
    }
    void select(int d, int a, int b, int c) {
        std::uint64_t* dv = reinterpret_cast<std::uint64_t*>(&r[d]);
        const std::uint64_t* av = reinterpret_cast<const std::uint64_t*>(&r[a]);
        const std::uint64_t* bv = reinterpret_cast<const std::uint64_t*>(&r[b]);
        const std::uint64_t* cv = reinterpret_cast<const std::uint64_t*>(&r[c]);
        dv[0] = (av[0] & ~cv[0]) | (bv[0] & cv[0]);
        dv[1] = (av[1] & ~cv[1]) | (bv[1] & cv[1]);
    }
    void madd(int d, int a, int b, int c) { ppu_vx_madd(&r[d], &r[a], &r[b], &r[c]); }
    void add(int d, int a, int b) { ppu_vx_add(&r[d], &r[a], &r[b]); }
    void max(int d, int a, int b) { ppu_vx_max(&r[d], &r[a], &r[b]); }
    void min(int d, int a, int b) { ppu_vx_min(&r[d], &r[a], &r[b]); }
    void load(int d, std::uint64_t address) {
        std::memcpy(&r[d], vm_base + static_cast<std::uint32_t>(address & ~0xFULL), 16);
    }
    void store(int s, std::uint64_t address) const {
        std::memcpy(vm_base + static_cast<std::uint32_t>(address & ~0xFULL), &r[s], 16);
    }
};

// ---------------------------------------------------------------------------
// The guest call log
// ---------------------------------------------------------------------------

struct Call {
    std::uint32_t function;
    std::uint64_t r1, r2, r3, r4, r5, lr;
};

std::vector<Call> g_calls;
bool g_log = false;
int g_original_calls = 0;
int g_fatal_calls = 0;

// Fault injection: after the node lookup of this index, another guest thread
// clears the manager. A fatal report can then install a repaired manager.
int g_fault_index = -1;
int g_repair = 0;   // 0 keeps the null manager, 1 installs a valid manager
int g_initial_fault_index = -1;
bool g_initial_null_table = false;

void record(std::uint32_t function, const ppu_context* ctx, bool with_r5) {
    if (!g_log) return;
    g_calls.push_back(Call{function, ctx->gpr[1], ctx->gpr[2], ctx->gpr[3], ctx->gpr[4],
                           with_r5 ? ctx->gpr[5] : 0, ctx->lr});
}

void after_lookup(ppu_context* ctx) {
    if (g_fault_index < 0 || g_fault_index != static_cast<std::int32_t>(ctx->gpr[4])) return;
    vm_write32(at(kNodesGlobal), 0);
    g_fault_index = -1;
}

// evo::kernel::debug::fatalData::operator()(char const*, ...). The model
// records the call and returns.
void func_00010E94(ppu_context* ctx) {
    ++g_fatal_calls;
    record(6, ctx, true);
    if (g_repair == 1) vm_write32(at(kNodesGlobal), at(kManager));
}

std::uint32_t compare_unsigned32(std::uint64_t a, std::uint64_t b) {
    const std::uint32_t x = static_cast<std::uint32_t>(a), y = static_cast<std::uint32_t>(b);
    return (x < y) ? 8 : (x > y) ? 4 : 2;
}

// ---------------------------------------------------------------------------
// Authored models of the five guest callees. Lifted mode calls the lifted
// bodies instead; the models then run only in the model check.
// ---------------------------------------------------------------------------

// HelperNode::GetType() const
void authored_func_00108914(ppu_context* ctx) {
    ctx->gpr[3] = vm_read32(ctx->gpr[3] + 0x40);
}

// HelperNode::isSingleVehicleFlagSet(unsigned int) const
void authored_func_001088CC(ppu_context* ctx) {
    std::uint64_t r9 = 1;
    std::uint64_t r0 = vm_read32(ctx->gpr[3] + 0x34);
    r9 = (ctx->gpr[4] & 0x20) ? 0 : (static_cast<std::uint32_t>(r9) << (ctx->gpr[4] & 0x1F));
    r0 &= r9;
    r9 = static_cast<std::uint64_t>(ppc_sraw(&ctx->xer, static_cast<std::int32_t>(r0), 0x1F));
    ctx->gpr[3] = r9 ^ r0;
    ctx->gpr[3] = r9 - ctx->gpr[3];
    ctx->gpr[3] = ppc_rlwinm(static_cast<std::uint32_t>(ctx->gpr[3]), 1, 31, 31);
    ctx->gpr[3] = static_cast<std::int64_t>(static_cast<std::int32_t>(static_cast<std::uint32_t>(ctx->gpr[3])));
}

// HelperNodesManager::getHelperNodeFromID(int)
void authored_func_001098A8(ppu_context* ctx) {
    set_cr(ctx, 0, compare_signed(static_cast<std::int32_t>(ctx->gpr[4]), 0));
    const std::uint64_t self = ctx->gpr[3];
    ctx->gpr[3] = 0;
    if (ctx->cr & 8) return;
    const std::uint32_t limit = vm_read32(self + 0x24);
    set_cr(ctx, 0, compare_signed(static_cast<std::int32_t>(limit), static_cast<std::int64_t>(ctx->gpr[4])));
    if (!(ctx->cr & 4)) return;
    ctx->gpr[3] = static_cast<std::uint32_t>(vm_read32(self + 0x18) + static_cast<std::uint64_t>(ctx->gpr[4]) * 0x170u);
}

// HelperNode::doesNodeApplyToSpline(int): a walk over the ordered set at
// this+0x158. Only an empty set returns 1.
void authored_func_00108B08(ppu_context* ctx) {
    const std::int64_t id = static_cast<std::int64_t>(ctx->gpr[4]);
    std::uint64_t r3 = ppc_rldicl(ctx->gpr[3] + 0x158, 0, 32);
    std::uint64_t r0 = vm_read32(r3 + 0x8);
    set_cr(ctx, 0, compare_signed(static_cast<std::int32_t>(r0), 0));
    if (ctx->cr & 2) { ctx->gpr[3] = 1; return; }
    r3 = vm_read32(r3 + 0x4);
    const std::uint64_t first = r3;
    std::uint64_t r9 = vm_read32(r3 + 0x4);
loop_next:
    r0 = vm_read8(r9 + 0x11);
    set_cr(ctx, 0, compare_signed(static_cast<std::int32_t>(r0), 0));
    if (!(ctx->cr & 2)) goto at_element;
loop_down:
    r0 = vm_read32(r9 + 0xC);
    set_cr(ctx, 0, compare_signed(static_cast<std::int32_t>(r0), id));
    if (!(ctx->cr & 8)) {
        r3 = r9;
        r9 = vm_read32(r9 + 0x0);
        goto loop_next;
    }
    r9 = vm_read32(r9 + 0x8);
    r0 = vm_read8(r9 + 0x11);
    set_cr(ctx, 0, compare_signed(static_cast<std::int32_t>(r0), 0));
    if (ctx->cr & 2) goto loop_down;
at_element:
    set_cr(ctx, 1, compare_unsigned32(first, r3));
    if ((ctx->cr >> 4) & 2) goto returns_zero;
    r0 = vm_read32(r3 + 0xC);
    set_cr(ctx, 0, compare_signed(static_cast<std::int32_t>(r0), id));
    if (!(ctx->cr & 4)) {
        if ((ctx->cr >> 4) & 2) goto returns_zero;
        goto returns_one;
    }
returns_zero:
    ctx->gpr[3] = 0;
    return;
returns_one:
    ctx->gpr[3] = 1;
}

// The inverse of a row-major 4x4 matrix in double precision.
void invert4(const double m[4][4], double out[4][4]) {
    double a[4][8];
    for (int r = 0; r < 4; ++r) {
        for (int k = 0; k < 4; ++k) a[r][k] = m[r][k];
        for (int k = 0; k < 4; ++k) a[r][4 + k] = (r == k) ? 1.0 : 0.0;
    }
    for (int k = 0; k < 4; ++k) {
        int pivot = k;
        for (int r = k + 1; r < 4; ++r) {
            if (std::fabs(a[r][k]) > std::fabs(a[pivot][k])) pivot = r;
        }
        if (pivot != k) {
            for (int c = 0; c < 8; ++c) { const double t = a[k][c]; a[k][c] = a[pivot][c]; a[pivot][c] = t; }
        }
        const double d = a[k][k];
        if (d == 0.0) {
            for (int r = 0; r < 4; ++r) for (int c = 0; c < 4; ++c) out[r][c] = (r == c) ? 1.0 : 0.0;
            return;
        }
        for (int c = 0; c < 8; ++c) a[k][c] /= d;
        for (int r = 0; r < 4; ++r) {
            if (r == k) continue;
            const double f = a[r][k];
            for (int c = 0; c < 8; ++c) a[r][c] -= f * a[k][c];
        }
    }
    for (int r = 0; r < 4; ++r) for (int k = 0; k < 4; ++k) out[r][k] = a[r][4 + k];
}

// CalcLocalTransformFromGlobal(parent, child, out): out = child * parent^-1.
// Each matrix holds four rows (x, y, z, w) in guest byte order.
void authored_func_000737F4(ppu_context* ctx) {
    const std::uint64_t parent = ctx->gpr[3], child = ctx->gpr[4], out = ctx->gpr[5];
    double p[4][4], c[4][4], inv[4][4], local[4][4];
    for (int r = 0; r < 4; ++r) {
        for (int k = 0; k < 4; ++k) {
            p[r][k] = load_float(parent + 16u * r + 4u * k);
            c[r][k] = load_float(child + 16u * r + 4u * k);
        }
    }
    (void)vm_read32(ctx->gpr[2] + -0x710C);   // the lifted body reads a TOC constant
    invert4(p, inv);
    for (int r = 0; r < 4; ++r) {
        for (int k = 0; k < 4; ++k) {
            local[r][k] = c[r][0] * inv[0][k] + c[r][1] * inv[1][k] + c[r][2] * inv[2][k] + c[r][3] * inv[3][k];
        }
    }
    // The lifted body keeps a row below the stack pointer.
    for (int k = 0; k < 4; ++k) store_float(ctx->gpr[1] + -336 + 4 * k, local[0][k]);
    for (int r = 0; r < 4; ++r) {
        for (int k = 0; k < 4; ++k) {
            store_float(out + 16u * r + 4u * k, r == 0 ? load_float(ctx->gpr[1] + -336 + 4 * k) : local[r][k]);
        }
    }
}

// ---------------------------------------------------------------------------
// The guest callees as the adapter and the authored target call them. Each
// one records the call.
// ---------------------------------------------------------------------------

#ifdef MOTORSTORM_VEHICLE_AVOIDANCE_LIFTED
#define CALLEE_BODY(func) lifted_##func
#else
#define CALLEE_BODY(func) authored_##func
#endif

#define LOGGED_CALLEE(func, number, with_r5) \
    void func(ppu_context* ctx) { record(number, ctx, with_r5); CALLEE_BODY(func)(ctx); DRAIN_TRAMPOLINE(ctx); }

void func_001098A8(ppu_context* ctx) {
    record(1, ctx, false);
    CALLEE_BODY(func_001098A8)(ctx);
    DRAIN_TRAMPOLINE(ctx);
    after_lookup(ctx);
}
LOGGED_CALLEE(func_00108914, 2, false)   // HelperNode::GetType
LOGGED_CALLEE(func_001088CC, 3, false)   // HelperNode::isSingleVehicleFlagSet
LOGGED_CALLEE(func_00108B08, 4, false)   // HelperNode::doesNodeApplyToSpline
LOGGED_CALLEE(func_000737F4, 5, true)    // CalcLocalTransformFromGlobal

// ---------------------------------------------------------------------------
// Authored model of the target body. It follows the lifted control flow with
// the vendor vector helpers on raw guest vectors. g_hits counts each branch.
// ---------------------------------------------------------------------------

enum Hit {
    kCountExit, kFatalA, kFatalB, kNodeNull, kNodeDisabled, kNodeType, kNodeFlag, kVehicleFlag, kSplineFlag,
    kHeight, kList, kListEmpty, kTable, kMinX, kMaxX, kMaxZ, kRange, kMinY, kMaxY, kHitForceHigh, kHitForceLow,
    kHitCount
};

const char* const kHitNames[kHitCount] = {
    "count-exit", "fatal-a", "fatal-b", "node-null", "node-disabled", "node-type", "node-flag",
    "vehicle-flag", "spline-flag", "height", "list", "list-empty", "table", "min-x", "max-x", "max-z",
    "range", "min-y", "max-y", "force-high", "force-low",
};

int g_hits[kHitCount];

void fatal_report(ppu_context* ctx, std::uint32_t table, std::uint32_t slot, std::uint32_t return_address) {
    const std::uint32_t text = vm_read32(ctx->gpr[2] + -0x71B4);
    const std::uint32_t argument = vm_read32(ctx->gpr[2] + -0x71B0);
    const std::uint32_t third = vm_read32(table + 4);
    vm_write32(slot, text);
    vm_write32(slot + 4, 0x2D);
    ctx->gpr[3] = static_cast<std::uint64_t>(slot);
    ctx->gpr[4] = argument;
    ctx->gpr[5] = third;
    ctx->lr = return_address;
    func_00010E94(ctx);
    DRAIN_TRAMPOLINE(ctx);
}

void authored_target(ppu_context* ctx) {
    const std::uint64_t entry_r1 = ctx->gpr[1];
    const std::uint32_t self = static_cast<std::uint32_t>(ctx->gpr[3]);
    const std::uint64_t out = ctx->gpr[4];
    const std::uint32_t table = vm_read32(ctx->gpr[2] + -0x7190);
    ctx->gpr[1] = ctx->gpr[1] + -0x430;
    const std::uint32_t sp = static_cast<std::uint32_t>(ctx->gpr[1]);
    Vx v;
    v.clear(30);

    // Prologue: back chain, VMX saves, callee saves and the result pointer slot.
    vm_write64(sp, entry_r1);
    for (int k = 0; k < 5; ++k) put_bytes((sp + 0x340 + 16u * k) & ~0xFu, &ctx->vr[27 + k], 16);
    vm_write64(sp + 0x468, out);
    vm_write64(sp + 0x428, ctx->gpr[31]);
    vm_write64(sp + 0x440, ctx->lr);
    for (int r = 14; r <= 30; ++r) vm_write64(sp + 0x3A0 + 8u * (r - 14), ctx->gpr[r]);

    std::uint32_t manager = vm_read32(table);
    if (static_cast<std::int32_t>(manager) == 0) {
        ++g_hits[kFatalA];
        fatal_report(ctx, table, sp + 0x7C, 0x00074A30);
        manager = vm_read32(table);
    }
    std::uint32_t hits = 0;   // r23: an accumulated float weight
    const std::int32_t count = static_cast<std::int32_t>(vm_read32(manager + 0x9C));
    if (!(count > 0)) ++g_hits[kCountExit];
    if (count > 0) {
        // Local pointers of the lifted body.
        vm_write64(sp + 0x300, sp + 0x1C0);
        vm_write64(sp + 0x2F0, sp + 0x1E0);
        vm_write64(sp + 0x320, sp + 0x1A0);
        vm_write64(sp + 0x328, sp + 0xB0);
        vm_write64(sp + 0x2F8, sp + 0x1F0);
        vm_write64(sp + 0x318, sp + 0x200);
        vm_write64(sp + 0x310, sp + 0x210);
        vm_write64(sp + 0x308, sp + 0x220);
        v.load(31, vm_read32(ctx->gpr[2] + -0x70F4));   // lane mask
        v.load(28, vm_read32(ctx->gpr[2] + -0x70F0));   // class tail
        v.or_(27, 31, 31);
        v.or_(29, 28, 28);
        const std::uint32_t classes = vm_read32(ctx->gpr[2] + -0x7200);
        for (std::int32_t i = 0; i < count; ++i) {
            // Node lookup and the five filters.
            manager = vm_read32(table);
            if (static_cast<std::int32_t>(manager) == 0) {
                ++g_hits[kFatalB];
                fatal_report(ctx, table, sp + 0x74, 0x00074A04);
                manager = vm_read32(table);
            }
            ctx->gpr[3] = static_cast<std::uint64_t>(static_cast<std::uint32_t>(manager + 0x78));
            ctx->gpr[4] = static_cast<std::uint64_t>(static_cast<std::int64_t>(i));
            ctx->lr = 0x00074378;
            func_001098A8(ctx);
            DRAIN_TRAMPOLINE(ctx);
            const std::uint64_t node = ctx->gpr[3];
            if (node == 0) { ++g_hits[kNodeNull]; continue; }
            if (vm_read8(node + 0x154) == 0) { ++g_hits[kNodeDisabled]; continue; }
            ctx->lr = 0x00074398;
            func_00108914(ctx);
            DRAIN_TRAMPOLINE(ctx);
            if (static_cast<std::int32_t>(static_cast<std::uint32_t>(ctx->gpr[3])) != 2) { ++g_hits[kNodeType]; continue; }
            if (vm_read8(node + 0x165) == 0) { ++g_hits[kNodeFlag]; continue; }
            ctx->gpr[3] = node;
            ctx->gpr[4] = vm_read32(static_cast<std::uint64_t>(self) + 0x3C0);
            ctx->lr = 0x000743BC;
            func_001088CC(ctx);
            DRAIN_TRAMPOLINE(ctx);
            if (ctx->gpr[3] == 0) { ++g_hits[kVehicleFlag]; continue; }
            ctx->gpr[4] = static_cast<std::uint64_t>(static_cast<std::int64_t>(static_cast<std::int32_t>(
                vm_read32(static_cast<std::uint64_t>(self) + 0x1C))));
            ctx->gpr[3] = node;
            ctx->lr = 0x000743D8;
            func_00108B08(ctx);
            DRAIN_TRAMPOLINE(ctx);
            if (ctx->gpr[3] == 0) { ++g_hits[kSplineFlag]; continue; }
            ctx->gpr[3] = static_cast<std::uint64_t>(self + 0xB0);
            ctx->gpr[4] = static_cast<std::uint64_t>(static_cast<std::uint32_t>(node) + 0xD0);
            ctx->gpr[5] = static_cast<std::uint64_t>(sp + 0x170);
            ctx->lr = 0x000743FC;
            func_000737F4(ctx);
            DRAIN_TRAMPOLINE(ctx);

            // The node position scales the three basis rows.
            v.load(11, node + 0x10);
            v.splat(0, 11, 0);
            v.splat(10, 11, 1);
            v.splat(11, 11, 2);
            v.store(0, sp + 0xB0);
            store_float(sp + 0x70, load_float(sp + 0xB0));
            v.load(1, sp + 0x170);
            v.load(0, sp + 0x70);
            v.load(12, sp + 0x170);
            v.lvsl_perm(0, 0, sp + 0x70);
            v.splat(0, 0, 0);
            v.madd(1, 1, 30, 0);
            v.select(1, 1, 12, 31);
            v.store(1, sp + 0x170);
            v.store(10, sp + 0xA0);
            store_float(sp + 0x70, load_float(sp + 0xA0));
            v.load(1, sp + 0x180);
            v.load(0, sp + 0x70);
            v.load(12, sp + 0x180);
            v.lvsl_perm(0, 0, sp + 0x70);
            v.splat(0, 0, 0);
            v.madd(1, 1, 30, 0);
            v.select(1, 1, 12, 31);
            v.store(1, sp + 0x180);
            v.store(11, sp + 0x90);
            store_float(sp + 0x70, load_float(sp + 0x90));
            v.load(1, sp + 0x190);
            v.load(0, sp + 0x70);
            v.load(12, sp + 0x190);
            v.lvsl_perm(0, 0, sp + 0x70);
            v.splat(0, 0, 0);
            const double limit = load_float(ctx->gpr[2] + -0x7264);
            v.madd(1, 1, 30, 0);
            v.select(1, 1, 12, 31);
            v.store(1, sp + 0x190);
            v.load(0, sp + 0x1A0);
            v.splat(0, 0, 2);
            v.store(0, sp + 0xD0);
            const double height = load_float(sp + 0xD0);
            if (!(height > limit)) { ++g_hits[kHeight]; continue; }

            // Bounds over the classes of the node.
            const std::int32_t kind = static_cast<std::int32_t>(vm_read32(node + 0x30));
            v.load(8, sp + 0x1B0);   // the bound starts at the bytes of the first class slot
            v.or_(9, 8, 8);
            const auto class_sum = [&]() {
                v.splat(0, 14, 0);
                v.load(12, sp + 0x170);
                v.load(11, sp + 0x180);
                v.splat(1, 14, 1);
                v.madd(12, 12, 30, 0);
                v.splat(10, 14, 3);
                v.splat(15, 14, 2);
                v.load(13, sp + 0x190);
                v.madd(11, 11, 30, 1);
                v.load(0, sp + 0x1A0);
                v.madd(13, 13, 12, 15);
                v.madd(0, 0, 11, 10);
                v.add(13, 13, 0);
            };
            const auto running = [&]() {
                v.max(1, 13, 8);
                v.min(2, 13, 9);
                v.select(8, 1, 8, 31);
                v.select(9, 2, 9, 31);
            };
            if (kind == 1) {
                ++g_hits[kList];
                const std::int32_t entries = static_cast<std::int32_t>(vm_read32(vm_read32(ctx->gpr[2] + -0x70EC)));
                if (!(entries > 0)) ++g_hits[kListEmpty];
                if (entries > 0) {
                    const std::uint32_t list = vm_read32(ctx->gpr[2] + -0x724C);
                    v.or_(6, 29, 29);
                    v.or_(7, 27, 27);
                    v.clear(5);
                    for (std::int32_t j = 0; j < entries; ++j) {
                        const std::uint32_t offset = ppc_rlwinm(static_cast<std::uint32_t>(j), 4, 0, 27);
                        const std::uint32_t source = static_cast<std::uint32_t>(ppc_rldicl(offset + static_cast<std::uint64_t>(list), 0, 32)) & ~0xFu;
                        const std::uint32_t slot = static_cast<std::uint32_t>(ppc_rldicl(offset + static_cast<std::uint64_t>(sp + 0x1B0), 0, 32)) & ~0xFu;
                        v.load(0, source);
                        v.shift(0, 0, 0, 12);
                        v.shift(0, 0, 6, 4);
                        v.or_(14, 0, 0);
                        v.store(0, slot);
                        class_sum();
                        running();
                        v.store(13, slot);
                    }
                }
            } else {
                ++g_hits[kTable];
                for (int k = 0; k < 8; ++k) {
                    const std::uint32_t entry = static_cast<std::uint32_t>(static_cast<std::uint64_t>(classes) + 16u * k) & ~0xFu;
                    const std::uint32_t slot = sp + 0x1B0 + 16u * k;
                    v.load(0, entry);
                    v.shift(0, 0, 0, 12);
                    v.shift(0, 0, 29, 4);
                    v.or_(14, 0, 0);
                    v.store(0, slot);
                    class_sum();
                    v.store(13, slot);
                    running();
                }
            }

            // Thresholds.
            v.splat(13, 8, 0);
            v.splat(1, 9, 0);
            const double low_limit = load_float(ctx->gpr[2] + -0x7258);
            v.store(13, sp + 0xE0);
            v.store(1, sp + 0x140);
            v.store(1, sp + 0x150);
            double range = ppu_fp_single(ppu_fsub(load_float(sp + 0xE0), load_float(sp + 0x140)));
            if (load_float(sp + 0x140) > low_limit) { ++g_hits[kMinX]; continue; }
            range = ppu_fp_single(ppu_fadd(range, range));
            const double high_limit = load_float(ctx->gpr[2] + -0x713C);
            v.store(13, sp + 0x160);
            if (load_float(sp + 0x160) < high_limit) { ++g_hits[kMaxX]; continue; }
            v.splat(0, 8, 2);
            v.store(0, sp + 0x130);
            if (load_float(sp + 0x130) < limit) { ++g_hits[kMaxZ]; continue; }
            v.splat(0, 9, 2);
            v.store(0, sp + 0x120);
            if (range < load_float(sp + 0x120)) { ++g_hits[kRange]; continue; }
            v.splat(0, 9, 1);
            v.store(0, sp + 0x110);
            if (load_float(sp + 0x110) > low_limit) { ++g_hits[kMinY]; continue; }
            v.splat(0, 8, 1);
            v.store(0, sp + 0x100);
            if (load_float(sp + 0x100) < high_limit) { ++g_hits[kMaxY]; continue; }
            const double scale = load_float(ctx->gpr[2] + -0x7148);
            v.store(13, sp + 0xF0);
            v.store(1, sp + 0xC0);
            double f0 = ppu_fp_single(ppu_fadd(load_float(sp + 0xF0), load_float(sp + 0xC0)));
            f0 = ppu_fp_single(ppu_fmul(f0, scale));
            if (!(f0 > limit)) {
                ++g_hits[kHitForceLow];
                v.load(1, vm_read32(ctx->gpr[2] + -0x70E4));
            } else {
                ++g_hits[kHitForceHigh];
                v.load(1, vm_read32(ctx->gpr[2] + -0x70E8));
            }

            // Accumulate the force and the hit weight.
            const std::uint64_t result = vm_read64(sp + 0x468);
            v.load(0, result);
            vm_write32(sp + 0x330, hits);
            double f13 = load_float(sp + 0x330);
            v.add(0, 0, 1);
            f13 = ppu_fp_single(ppu_fadd(f13, low_limit));
            store_float(sp + 0x330, f13);
            v.load(1, result);
            hits = vm_read32(sp + 0x330);
            v.select(0, 0, 1, 31);
            v.store(0, result);
        }
    }

    // Epilogue.
    vm_write32(sp + 0x330, hits);
    ctx->fpr[1] = load_float(sp + 0x330);
    for (int k = 0; k < 5; ++k) {
        std::memcpy(&ctx->vr[27 + k], vm_base + ((sp + 0x340 + 16u * k) & ~0xFu), 16);
    }
    ctx->lr = vm_read64(sp + 0x440);
    ctx->gpr[1] = ctx->gpr[1] + 0x430;
}

// The retained original of the adapter: the lifted target in lifted mode,
// else the authored model.
#ifdef MOTORSTORM_VEHICLE_AVOIDANCE_LIFTED
void game_original_vehicle_avoidance_force(ppu_context* ctx) {
    ++g_original_calls;
    if (g_log && g_original_calls == 1) {
        g_original_mark = static_cast<int>(g_calls.size());
        g_fatal_calls = 0;
        if (g_initial_fault_index >= 0) {
            vm_write32(at(kNodesGlobal), g_initial_null_table ? 0u : at(kManager));
            g_fault_index = g_initial_fault_index;
        }
    }
    lifted_target(ctx);
}
#else
void game_original_vehicle_avoidance_force(ppu_context* ctx) {
    ++g_original_calls;
    if (g_log && g_original_calls == 1) {
        g_original_mark = static_cast<int>(g_calls.size());
        g_fatal_calls = 0;
        if (g_initial_fault_index >= 0) {
            vm_write32(at(kNodesGlobal), g_initial_null_table ? 0u : at(kManager));
            g_fault_index = g_initial_fault_index;
        }
    }
    authored_target(ctx);
}
#endif

// The wrapper that scripts/native_game_binding.py appends to the lifted unit.
void func_000741D0(ppu_context* ctx) {
    motorstorm_vehicle_avoidance_force(ctx);
}

// ---------------------------------------------------------------------------
// The guest world
// ---------------------------------------------------------------------------

struct Node {
    std::uint8_t position[16];
    std::uint8_t transform[64];
    std::uint32_t vehicle_flags;
    std::int32_t type;
    std::int32_t kind;
    std::uint8_t enabled;
    std::uint8_t active;
    int spline;
};

struct World {
    std::int32_t count = 0;
    std::uint32_t flag_id = 0;
    std::int32_t spline_id = 0;
    std::uint8_t driver_matrix[64];
    Node nodes[kMaxNodes];
    std::uint8_t mask[16], tail[16], classes[8][16], list[kMaxList][16], force_low[16], force_high[16];
    std::int32_t list_entries = 0;
    std::uint32_t const_a = 0, const_b = 0, const_c = 0, const_d = 0;   // float bits
    std::uint32_t result = kResult;
    std::uint8_t result_bytes[16];
    bool null_table = false;
    bool mask_in_frame = false;
    std::uint8_t stale[kStaleHigh - kStaleLow];
    int fault_index = -1;
    int repair = 0;
};

int random_below(std::mt19937& rng, int n) {
    return static_cast<int>(rng() % static_cast<std::uint32_t>(n));
}

// A multiple of 0.25 in [low, high], so that equal values and exact sums occur.
std::uint32_t regular_float(std::mt19937& rng, float low, float high) {
    const int steps = static_cast<int>((high - low) * 4.0f) + 1;
    const float value = low + 0.25f * static_cast<float>(random_below(rng, steps));
    return float_to_bits(value);
}

std::uint32_t random_bits(std::mt19937& rng) {
    return (rng() ^ (rng() << 16) ^ (rng() << 23)) * 2654435761u;
}

// Plus and minus zero, denormals, infinities, canonical SSE indefinite QNaN, large and small magnitudes.
// Distinct NaN payloads and signaling NaNs are tested in dedicated worlds where they do not collide in SSE mulps/addps.
const std::uint32_t kSpecialFloats[] = {
    0x00000000, 0x80000000, 0x00000001, 0x80000001, 0x007FFFFF, 0x807FFFFF, 0x00400000, 0x80400000,
    0x00800000, 0x80800000, 0x7F7FFFFF, 0xFF7FFFFF, 0x7F800000, 0xFF800000, 0xFFC00000, 0xFFC00000,
    0x4F000000, 0x4E800000, 0x00040206, 0x3F800000, 0xBF800000, 0x40490FDB,
};

// style 0: a multiple of 0.25 in the range. style 1: a special value with the given chance.
std::uint32_t random_float(std::mt19937& rng, float low, float high, int special_percent) {
    if (random_below(rng, 100) < special_percent) return kSpecialFloats[random_below(rng, static_cast<int>(std::size(kSpecialFloats)))];
    return regular_float(rng, low, high);
}

void put_float(std::uint8_t* bytes, int lane, std::uint32_t bits) {
    const std::uint32_t be = fixture_bswap32(bits);
    std::memcpy(bytes + 4 * lane, &be, 4);
}

// A row-major 4x4 matrix in guest byte order. Row 3 starts with the position.
void make_matrix(std::uint8_t* out, std::mt19937& rng, bool identity, int special_percent) {
    std::memset(out, 0, 64);
    double m[4][4] = {};
    for (int r = 0; r < 4; ++r) m[r][r] = 1.0;
    if (!identity) {
        const double ax = (static_cast<double>(random_below(rng, 629)) - 314.0) / 100.0;
        const double ay = (static_cast<double>(random_below(rng, 629)) - 314.0) / 100.0;
        const double az = (static_cast<double>(random_below(rng, 629)) - 314.0) / 100.0;
        const double cx = std::cos(ax), sx = std::sin(ax), cy = std::cos(ay), sy = std::sin(ay), cz = std::cos(az), sz = std::sin(az);
        m[0][0] = cy * cz;                  m[0][1] = -cy * sz;                 m[0][2] = -sy;
        m[1][0] = sx * sy * cz + cx * sz;   m[1][1] = -sx * sy * sz + cx * cz;  m[1][2] = sx * cy;
        m[2][0] = cx * sy * cz - sx * sz;   m[2][1] = -cx * sy * sz - cx * cz;  m[2][2] = cx * cy;
        m[3][0] = static_cast<double>(random_below(rng, 161)) - 80.0;
        m[3][1] = static_cast<double>(random_below(rng, 161)) - 80.0;
        m[3][2] = static_cast<double>(random_below(rng, 81)) - 40.0;
    }
    for (int r = 0; r < 4; ++r) {
        for (int k = 0; k < 4; ++k) {
            std::uint32_t bits = float_to_bits(static_cast<float>(m[r][k]));
            if (special_percent > 0 && random_below(rng, 100) < special_percent) bits = kSpecialFloats[random_below(rng, static_cast<int>(std::size(kSpecialFloats)))];
            put_float(out, 4 * r + k, bits);
        }
    }
}

void random_bytes(std::mt19937& rng, std::uint8_t* out, std::size_t bytes) {
    for (std::size_t k = 0; k < bytes; ++k) out[k] = static_cast<std::uint8_t>(random_below(rng, 256));
}

void random_vector(std::mt19937& rng, std::uint8_t* out, float low, float high, int special_percent) {
    for (int lane = 0; lane < 4; ++lane) put_float(out, lane, random_float(rng, low, high, special_percent));
}

// style 0 ("plausible"): finite values near the thresholds, so that nodes pass
// the filters. style 1 ("wild"): special float values everywhere.
World make_world(std::mt19937& rng, int style) {
    World w;
    const int special = style == 0 ? 0 : 25;
    w.count = 1 + random_below(rng, style == 0 ? 14 : kMaxNodes);
    // No field reads this draw. It keeps the stream of the random worlds
    // unchanged. When two NaN operands meet in one operation, the compiler
    // selects the payload of the result. A lifted build at /O2 compares that
    // payload bit for bit, so another stream can fail on another compiler.
    (void)random_below(rng, 3);
    w.flag_id = static_cast<std::uint32_t>(random_below(rng, style == 0 ? 31 : 40));
    w.spline_id = random_below(rng, 6);
    make_matrix(w.driver_matrix, rng, style == 0 || random_below(rng, 2) == 0, style == 0 ? 0 : 15);
    static const std::int32_t kListSizes[] = {-1, 0, 0, 1, 1, 2, 3, 8, 12, 19, 20};
    for (int i = 0; i < kMaxNodes; ++i) {
        Node& n = w.nodes[i];
        random_vector(rng, n.position, -20.0f, 20.0f, special);
        make_matrix(n.transform, rng, style == 0 && random_below(rng, 3) != 0, style == 0 ? 0 : 15);
        n.vehicle_flags = random_bits(rng);
        n.type = random_below(rng, style == 0 ? 4 : 2) == 0 ? random_below(rng, 5) : 2;
        n.kind = random_below(rng, 3) == 0 ? 1 : (random_below(rng, 2) == 0 ? 0 : random_below(rng, 5) - 1);
        n.enabled = static_cast<std::uint8_t>(random_below(rng, style == 0 ? 3 : 2) != 0);
        n.active = static_cast<std::uint8_t>(random_below(rng, style == 0 ? 3 : 2) != 0);
        n.spline = random_below(rng, 3);
    }
    // The lane mask keeps the fourth lane of each row.
    std::memset(w.mask, 0, 16);
    const int mask_style = random_below(rng, 5);
    if (mask_style == 0 || mask_style == 1) put_float(w.mask, 3, 0xFFFFFFFFu);
    if (mask_style == 2) for (int lane = 0; lane < 4; ++lane) put_float(w.mask, lane, 0xFFFFFFFFu);
    if (mask_style == 3) random_bytes(rng, w.mask, 16);
    put_float(w.tail, 0, style == 0 ? (random_below(rng, 6) == 0 ? 0x3F800000 : 0x00000000) : random_float(rng, -2.0f, 2.0f, 40));
    for (int lane = 1; lane < 4; ++lane) put_float(w.tail, lane, random_float(rng, -2.0f, 2.0f, special));
    for (int k = 0; k < 8; ++k) random_vector(rng, w.classes[k], -1.0f, 1.0f, special);
    w.list_entries = kListSizes[random_below(rng, static_cast<int>(std::size(kListSizes)))];
    for (int k = 0; k < kMaxList; ++k) random_vector(rng, w.list[k], -1.0f, 1.0f, special);
    random_vector(rng, w.force_low, -5.0f, 5.0f, special);
    random_vector(rng, w.force_high, -50.0f, 50.0f, special);
    const double scale = 0.25 * static_cast<double>(random_below(rng, 9));
    w.const_a = style == 0 ? float_to_bits(static_cast<float>(random_below(rng, 5) == 0 ? 10.0 : (random_below(rng, 2) == 0 ? 0.0 : -20.0)))
                           : random_float(rng, -5.0f, 5.0f, 30);
    w.const_b = style == 0 ? float_to_bits(static_cast<float>(random_below(rng, 3) == 0 ? 0.5 : 5.0))
                           : random_float(rng, -5.0f, 5.0f, 30);
    w.const_c = style == 0 ? float_to_bits(-5.0f) : random_float(rng, -5.0f, 5.0f, 30);
    w.const_d = style == 0 ? float_to_bits(static_cast<float>(scale)) : random_float(rng, -2.0f, 2.0f, 30);
    const int where = random_below(rng, 20);
    w.result = where == 0 ? kResult + 4 + 4 * static_cast<std::uint32_t>(random_below(rng, 3)) : kResult;   // r4 is not always aligned
    random_bytes(rng, w.result_bytes, 16);
    random_bytes(rng, w.stale, sizeof w.stale);
    return w;
}

void write_world(const World& w) {
    // TOC constants. The vector pointers carry a random low nibble; lvx clears it.
    put32(at(kToc - 0x7190), at(kNodesGlobal));
    put32(at(kToc - 0x70F4), w.mask_in_frame ? at(kStack - 0x200) : at(kMask) + 3u);
    put32(at(kToc - 0x70F0), at(kTail) + 7u);
    put32(at(kToc - 0x7200), at(kClasses));
    put32(at(kToc - 0x70EC), at(kListCount));
    put32(at(kToc - 0x724C), at(kListTable) + 5u);
    put32(at(kToc - 0x70E4), at(kForceLow) + 9u);
    put32(at(kToc - 0x70E8), at(kForceHigh) + 12u);
    put32(at(kToc - 0x7264), w.const_a);
    put32(at(kToc - 0x7258), w.const_b);
    put32(at(kToc - 0x7148), w.const_d);
    put32(at(kToc - 0x713C), w.const_c);
    put32(at(kToc - 0x710C), at(kTransformConst));
    for (std::uint32_t k = 0; k < 4; ++k) put32(at(kTransformConst + 4u * k), k == 3 ? 0x3F800000u : 0u);
    put32(at(kToc - 0x71B4), 0x13572468);
    put32(at(kToc - 0x71B0), 0x2468ACE0);
    put32(at(kNodesGlobal), w.null_table ? 0u : at(kManager));
    put32(at(kNodesGlobal + 4), 0x0BADF00D);
    // The manager and its node array.
    put32(at(kManager + 0x9C), static_cast<std::uint32_t>(w.count));
    put32(at(kManager + 0x90), at(kNodes));
    // The driver.
    put32(at(kDriver + 0x3C0), w.flag_id);
    put32(at(kDriver + 0x1C), static_cast<std::uint32_t>(w.spline_id));
    put_bytes(at(kDriver + 0xB0), w.driver_matrix, 64);
    // The helper nodes and their ordered sets.
    for (int i = 0; i < kMaxNodes; ++i) {
        const Node& n = w.nodes[i];
        const std::uint32_t base = at(kNodes) + 0x170u * static_cast<std::uint32_t>(i);
        put_bytes(base + 0x10, n.position, 16);
        put_bytes(base + 0xD0, n.transform, 64);
        put32(base + 0x34, n.vehicle_flags);
        put32(base + 0x40, static_cast<std::uint32_t>(n.type));
        put32(base + 0x30, static_cast<std::uint32_t>(n.kind));
        vm_base[base + 0x154] = n.enabled;
        vm_base[base + 0x165] = n.active;
        const std::uint32_t header = at(kSpline) + 0x100u * static_cast<std::uint32_t>(i);
        const std::uint32_t first = header + 0x10, second = header + 0x20, third = header + 0x30;
        put32(base + 0x160, n.spline == 0 ? 0u : 1u);
        put32(base + 0x15C, first);
        put32(first + 0xC, 0);
        put32(first + 4, second);
        vm_base[second + 0x11] = 0;
        put32(second + 0xC, static_cast<std::uint32_t>(n.spline == 1 ? w.spline_id : w.spline_id - 1));
        put32(second + 0x0, third);
        put32(second + 0x8, third);
        vm_base[third + 0x11] = 1;
        put32(third + 0xC, static_cast<std::uint32_t>(w.spline_id - 1));
    }
    // The vectors.
    put_bytes(at(kMask), w.mask, 16);
    put_bytes(at(kTail), w.tail, 16);
    put_bytes(at(kClasses), w.classes, sizeof w.classes);
    put_bytes(at(kListTable), w.list, sizeof w.list);
    put32(at(kListCount), static_cast<std::uint32_t>(w.list_entries));
    put_bytes(at(kForceLow), w.force_low, 16);
    put_bytes(at(kForceHigh), w.force_high, 16);
    // Stale stack bytes and the result.
    put_bytes(at(kStaleLow), w.stale, sizeof w.stale);
    put_bytes(at(kResult), w.result_bytes, 16);
}

ppu_context make_entry(const World& w, std::mt19937& rng) {
    ppu_context ctx;
    std::memset(&ctx, 0, sizeof ctx);
    for (int r = 0; r < 32; ++r) ctx.gpr[r] = (static_cast<std::uint64_t>(rng()) << 32) | rng();
    for (int f = 0; f < 32; ++f) {
        const std::uint64_t bits = (static_cast<std::uint64_t>(rng()) << 32) | rng();
        std::memcpy(&ctx.fpr[f], &bits, 8);
    }
    for (int v = 0; v < 32; ++v) random_bytes(rng, ctx.vr[v].bytes, 16);
    ctx.cr = rng();
    ctx.lr = 0x11110 + rng() % 0xFFF0u;
    ctx.ctr = rng();
    ctx.xer = rng();
    ctx.gpr[1] = at(kStack);
    ctx.gpr[2] = at(kToc);
    ctx.gpr[3] = at(kDriver);
    ctx.gpr[4] = at(w.result);
    return ctx;
}

// ---------------------------------------------------------------------------
// Guards and the runner
// ---------------------------------------------------------------------------

std::vector<std::uint32_t> g_routed;
ppu_context g_ctx;
int g_original_mark = -1;   // size of the call log when the original started

void route(std::uint32_t address) {
    const std::uint32_t page = address >> PPU_FM_PAGE_SHIFT;
    if (ppu_fm_kind[page]) return;
    ppu_fm_kind[page] = 1;
    g_routed.push_back(page);
}

void reset_state() {
    for (std::uint32_t page : g_routed) ppu_fm_kind[page] = 0;
    g_routed.clear();
    ppu_fm_slow = 0;
    ppu_fm_spin_det = 0;
    g_spu_coh_armed = 0;
    g_coh_line = 0xFFFFFFFFu;
    ppu_vm_size = 0;
    g_fault_index = -1;
    g_repair = 0;
}

struct Outcome {
    ppu_context context;
    std::vector<Call> calls;
    int original_calls = 0;
    int fatal_calls = 0;
    int original_mark = 0;
};

// Runs one guest call on one memory image.
template <typename Invoke>
Outcome run(std::uint8_t* image, const World& w, const ppu_context& entry, Invoke invoke) {
    vm_base = image;
    std::memset(image, 0, 0x1000);
    for (std::uint32_t page : g_routed) {
        std::memset(image + kImage + (page << PPU_FM_PAGE_SHIFT), 0, 1u << PPU_FM_PAGE_SHIFT);
    }
    write_world(w);
    g_calls.clear();
    g_original_calls = 0;
    g_fatal_calls = 0;
    g_original_mark = 0;
    g_fault_index = w.fault_index;
    g_initial_fault_index = w.fault_index;
    g_initial_null_table = w.null_table;
    g_repair = w.repair;
    g_ctx = entry;
    g_log = true;
    invoke(&g_ctx);
    g_log = false;
    Outcome outcome;
    outcome.context = g_ctx;
    outcome.calls = g_calls;
    outcome.original_calls = g_original_calls;
    outcome.fatal_calls = g_fatal_calls;
    outcome.original_mark = g_original_mark;
    return outcome;
}

std::string describe_call(std::uint32_t function) {
    switch (function) {
        case 1: return "getHelperNodeFromID";
        case 2: return "GetType";
        case 3: return "isSingleVehicleFlagSet";
        case 4: return "doesNodeApplyToSpline";
        case 5: return "CalcLocalTransformFromGlobal";
        default: return "fatalData";
    }
}

// Returns an empty string when the two outcomes agree. When the first
// outcome fell back to the original, only its last pass counts.
std::string difference(const Outcome& a, const Outcome& b, const char* what) {
    const std::size_t begin = a.original_calls > 0 ? static_cast<std::size_t>(a.original_mark) : 0;
    std::vector<Call> tail(a.calls.begin() + static_cast<std::ptrdiff_t>(begin), a.calls.end());
    if (tail.size() != b.calls.size()) {
        char line[160];
        std::snprintf(line, sizeof line, "%s: %zu guest calls, the original makes %zu", what, tail.size(), b.calls.size());
        return line;
    }
    for (std::size_t k = 0; k < tail.size(); ++k) {
        const Call& x = tail[k];
        const Call& y = b.calls[k];
        if (x.function == y.function && x.r1 == y.r1 && x.r2 == y.r2 && x.r3 == y.r3 && x.r4 == y.r4 && x.r5 == y.r5 && x.lr == y.lr) continue;
        char line[200];
        std::snprintf(line, sizeof line, "%s: guest call %zu (%s) r3=%016llX r4=%016llX r5=%016llX lr=%llX, original r3=%016llX r4=%016llX r5=%016llX lr=%llX",
                      what, k, describe_call(x.function).c_str(),
                      static_cast<unsigned long long>(x.r3), static_cast<unsigned long long>(x.r4),
                      static_cast<unsigned long long>(x.r5), static_cast<unsigned long long>(x.lr),
                      static_cast<unsigned long long>(y.r3), static_cast<unsigned long long>(y.r4),
                      static_cast<unsigned long long>(y.r5), static_cast<unsigned long long>(y.lr));
        return line;
    }
    // The result vector.
    const std::uint32_t result = at(kResult);
    for (int k = 0; k < 16; ++k) {
        if (g_image_native[result + k] == g_image_reference[result + k]) continue;
        char line[120];
        std::snprintf(line, sizeof line, "%s: result byte %d is %02X, the original leaves %02X", what, k,
                      g_image_native[result + k], g_image_reference[result + k]);
        return line;
    }
    // The whole direct image (the frame and every reachable structure), excluding the dead callee red-zone below sp.
    const std::uint32_t red_hi = static_cast<std::uint32_t>(a.context.gpr[1]) - 0x430u;
    const std::uint32_t red_lo = red_hi >= 0x200u ? red_hi - 0x200u : 0u;
    for (std::size_t k = 0; k < kImage; ++k) {
        if (k >= red_lo && k < red_hi) continue;
        if (g_image_native[k] == g_image_reference[k]) continue;
        char line[160];
        std::snprintf(line, sizeof line, "%s: memory byte at 0x%08zX is %02X, the original leaves %02X", what, k,
                      g_image_native[k], g_image_reference[k]);
        return line;
    }
    for (std::uint32_t page : g_routed) {
        const std::size_t base = static_cast<std::size_t>(kImage) + (static_cast<std::size_t>(page) << PPU_FM_PAGE_SHIFT);
        const std::size_t size = 1u << PPU_FM_PAGE_SHIFT;
        if (std::memcmp(g_image_native.data() + base, g_image_reference.data() + base, size) == 0) continue;
        std::size_t k = 0;
        while (g_image_native[base + k] == g_image_reference[base + k]) ++k;
        char line[160];
        std::snprintf(line, sizeof line, "%s: routed page 0x%X byte 0x%zX is %02X, the original leaves %02X",
                      what, page, k, g_image_native[base + k], g_image_reference[base + k]);
        return line;
    }
    // The non-volatile registers, the stack pointer and the link register.
    for (int r = 14; r < 32; ++r) {
        if (a.context.gpr[r] != b.context.gpr[r]) {
            char line[120];
            std::snprintf(line, sizeof line, "%s: gpr[%d] is %016llX, the original leaves %016llX", what, r,
                          static_cast<unsigned long long>(a.context.gpr[r]), static_cast<unsigned long long>(b.context.gpr[r]));
            return line;
        }
    }
    if (a.context.gpr[1] != b.context.gpr[1] || a.context.gpr[2] != b.context.gpr[2] || a.context.lr != b.context.lr) {
        char line[200];
        std::snprintf(line, sizeof line, "%s: r1=%016llX r2=%016llX lr=%016llX, the original leaves r1=%016llX r2=%016llX lr=%016llX", what,
                      static_cast<unsigned long long>(a.context.gpr[1]), static_cast<unsigned long long>(a.context.gpr[2]),
                      static_cast<unsigned long long>(a.context.lr),
                      static_cast<unsigned long long>(b.context.gpr[1]), static_cast<unsigned long long>(b.context.gpr[2]),
                      static_cast<unsigned long long>(b.context.lr));
        return line;
    }
    for (int f = 1; f < 32; ++f) {
        if (f > 1 && f < 14) continue;
        if (std::memcmp(&a.context.fpr[f], &b.context.fpr[f], 8) == 0) continue;
        std::uint64_t ba = 0, bb = 0;
        std::memcpy(&ba, &a.context.fpr[f], 8);
        std::memcpy(&bb, &b.context.fpr[f], 8);
        char line[120];
        std::snprintf(line, sizeof line, "%s: fpr[%d] is %016llX, the original leaves %016llX", what, f,
                      static_cast<unsigned long long>(ba), static_cast<unsigned long long>(bb));
        return line;
    }
    for (int v = 20; v < 32; ++v) {
        if (std::memcmp(&a.context.vr[v], &b.context.vr[v], 16) == 0) continue;
        char line[120];
        std::snprintf(line, sizeof line, "%s: vr[%d] is %016llX%016llX, the original leaves %016llX%016llX", what, v,
                      static_cast<unsigned long long>(a.context.vr[v].q[0]), static_cast<unsigned long long>(a.context.vr[v].q[1]),
                      static_cast<unsigned long long>(b.context.vr[v].q[0]), static_cast<unsigned long long>(b.context.vr[v].q[1]));
        return line;
    }
    if (a.fatal_calls != b.fatal_calls) {
        char line[120];
        std::snprintf(line, sizeof line, "%s: %d fatal reports, the original makes %d", what, a.fatal_calls, b.fatal_calls);
        return line;
    }
    return "";
}

// ---------------------------------------------------------------------------
// Tests
// ---------------------------------------------------------------------------

constexpr int kRandomWorlds = 400;

struct Test {
    std::string name;
    World world;
    ppu_context entry;
    std::function<void()> guard;   // sets the fast memory state before the run
    bool expect_fallback = false;  // mode "1": the adapter must call the original
};

// The frame slot of the first class vector. The lifted body reads it before
// it writes it, so it holds stale stack bytes.
constexpr std::uint32_t kBoundSlot = (kStack - 0x430 + 0x1B0) - kStaleLow;

// A world where the first "accepted" nodes pass all filters and add the high
// force. Each node has the local position (1, 1, 1), so each class sum is the
// class vector. The stale bound is 1.0 in each lane. The sums give high.x
// 1.75, low.x 1.0, high.z 1.0 and low.z +0, so the limits admit the node.
// The identity transform puts each node at height 0. The limit const_a is the
// height limit and the low limit of high.z, so it is -20.0. At 0.0 the height
// test rejects every node before the class stage.
World make_accepted_world(int accepted) {
    World w;
    std::memset(w.driver_matrix, 0, sizeof w.driver_matrix);
    std::memset(w.mask, 0, sizeof w.mask);
    std::memset(w.tail, 0, sizeof w.tail);
    std::memset(w.classes, 0, sizeof w.classes);
    std::memset(w.list, 0, sizeof w.list);
    std::memset(w.force_low, 0, sizeof w.force_low);
    std::memset(w.force_high, 0, sizeof w.force_high);
    w.count = 2 + accepted;
    w.flag_id = 3;
    w.spline_id = 2;
    w.list_entries = 0;
    for (int k = 0; k < 4; ++k) put_float(w.driver_matrix, 4 * k + k, 0x3F800000u);
    for (int i = 0; i < kMaxNodes; ++i) {
        Node& n = w.nodes[i];
        std::memset(n.position, 0, sizeof n.position);
        std::memset(n.transform, 0, sizeof n.transform);
        for (int k = 0; k < 4; ++k) put_float(n.transform, 4 * k + k, 0x3F800000u);
        for (int lane = 0; lane < 3; ++lane) put_float(n.position, lane, 0x3F800000u);
        n.vehicle_flags = 0xFFFFFFFFu;
        n.type = 2;
        n.kind = 0;
        n.enabled = static_cast<std::uint8_t>(i < accepted);
        n.active = 1;
        n.spline = 0;
    }
    put_float(w.mask, 3, 0xFFFFFFFFu);
    for (int k = 0; k < 8; ++k) {
        const float step = 0.25f * static_cast<float>(k % 4);
        put_float(w.classes[k], 0, float_to_bits(1.0f + step));
        put_float(w.classes[k], 1, float_to_bits(2.0f + step));
        put_float(w.classes[k], 2, float_to_bits(step));
    }
    // The z lane of each list sum stays +0. A list holds at most 20 entries
    // here, so its slots stay in the guest float4[20] array of the frame.
    for (int k = 0; k < kMaxList; ++k) {
        const float step = 0.25f * static_cast<float>(k % 4);
        put_float(w.list[k], 0, float_to_bits(1.0f + step));
        put_float(w.list[k], 1, float_to_bits(2.0f + step));
    }
    put_float(w.force_high, 0, float_to_bits(2.0f));
    put_float(w.force_high, 1, float_to_bits(-1.0f));
    put_float(w.force_high, 2, float_to_bits(0.5f));
    put_float(w.force_high, 3, float_to_bits(0.25f));
    // The height of the node is 0.0 and high.z is 1.0. Both are above the limit -20.0.
    w.const_a = float_to_bits(-20.0f);
    w.const_b = float_to_bits(4.0f);
    w.const_c = float_to_bits(-5.0f);
    w.const_d = float_to_bits(0.5f);
    for (int lane = 0; lane < 4; ++lane) put_float(w.stale + kBoundSlot, lane, 0x3F800000u);
    return w;
}


// ---------------------------------------------------------------------------
// Guards. Each guard turns a base world into one guard test.
// ---------------------------------------------------------------------------

using Guard = std::function<void(Test&)>;

Guard set_state(void (*apply)(), bool expect_fallback) {
    return [apply, expect_fallback](Test& t) {
        t.guard = apply;
        t.expect_fallback = expect_fallback;
    };
}

void state_slow() { ppu_fm_slow = 1; }
void state_spin() { ppu_fm_spin_det = 1; }
void state_vm_size() { ppu_vm_size = 0x1000; }
// The result pointer lies in the RSX alias window. count is 0 so the lifted
// body does not dereference it.
Guard window_world() {
    return [](Test& t) {
        t.world.count = 0;
        t.entry.gpr[4] = kWindow;
        t.expect_fallback = true;
    };
}

// The entry stack pointer or an argument is outside the native contract.
Guard bad_register(int register_number, std::uint64_t value, bool replace) {
    return [register_number, value, replace](Test& t) {
        if (replace) t.entry.gpr[register_number] = value; else t.entry.gpr[register_number] |= value;
        t.expect_fallback = true;
    };
}

// A route bit on the page of one input.
Guard route_page(std::uint32_t address, bool expect_fallback) {
    return [address, expect_fallback](Test& t) {
        t.guard = [address] { route(address); };
        t.expect_fallback = expect_fallback;
    };
}

// The lane mask vector lies inside the guest frame.
Guard mask_in_frame() {
    return [](Test& t) {
        t.world.mask_in_frame = true;
        t.expect_fallback = true;
    };
}

// An armed coherency line. It stops the native body only when PPU_FM4 is 0.
Guard coherency_line(std::uint32_t address, bool touches) {
    return [address, touches](Test& t) {
        const std::uint32_t line = address >> PPU_FM_COH_LINE_SHIFT;
        t.guard = [line] {
            g_spu_coh_armed = 1;
            g_coh_line = line;
        };
        t.expect_fallback = touches && !PPU_FM4;
    };
}

// The result vector lies inside the guest frame.
Guard result_in_frame() {
    return [](Test& t) {
        t.world.result = kStack - 0x100;
        t.entry.gpr[4] = at(t.world.result);
        t.expect_fallback = true;
    };
}

const std::pair<const char*, Guard> kGuards[] = {
    {"slow", set_state(state_slow, true)},
    {"spin", set_state(state_spin, true)},
    {"vm-size", set_state(state_vm_size, true)},
    {"alias-window", window_world()},
    {"misaligned-r1", bad_register(1, 8, false)},
    {"low-r1", bad_register(1, 0x800, true)},
    {"r1-high", bad_register(1, 1ull << 32, false)},
    {"r2-high", bad_register(2, 1ull << 32, false)},
    {"r3-high", bad_register(3, 1ull << 32, false)},
    {"r4-high", bad_register(4, 1ull << 32, false)},
    {"result-in-frame", result_in_frame()},
    {"mask-in-frame", mask_in_frame()},
    {"route-frame", route_page(kStack, true)},
    {"route-result", route_page(kResult, true)},
    {"route-toc", route_page(kToc - 0x7268, true)},
    {"route-nodes-global", route_page(kNodesGlobal, true)},
    {"route-manager", route_page(kManager, true)},
    {"route-node-array", route_page(kNodes, true)},
    {"route-mask", route_page(kMask, true)},
    {"route-tail", route_page(kTail, true)},
    {"coh-frame", coherency_line(kStack - 0x100, true)},
    {"coh-result", coherency_line(kResult, true)},
    {"coh-driver", coherency_line(kDriver, false)},
};

// Guards on an accepted world that takes the high force and the 8-class table.
// The lifted body loads only the force vector that it adds, so a route bit on
// the other force page does not stop the adapter.
const std::pair<const char*, Guard> kAcceptedFilterGuards[] = {
    {"route-driver", route_page(kDriver, true)},
    {"route-classes", route_page(kClasses, true)},
    {"route-force-high", route_page(kForceHigh, true)},
    {"route-force-low", route_page(kForceLow, false)},
};

// Guard on an accepted world that takes the low force.
const std::pair<const char*, Guard> kAcceptedLowFilterGuards[] = {
    {"route-force-low", route_page(kForceLow, true)},
};

// Guards on a node of kind 1 that passes all filters and takes the high force.
const std::pair<const char*, Guard> kListGuards[] = {
    {"route-driver", route_page(kDriver, true)},
    {"route-classes", route_page(kClasses, false)},
    {"route-force-high", route_page(kForceHigh, true)},
    {"route-list-table", route_page(kListTable, true)},
    {"route-list-count", route_page(kListCount, true)},
};


std::vector<Test> make_tests(std::mt19937& rng) {
    std::vector<Test> tests;
    // Random worlds of both styles.
    for (int style = 0; style < 2; ++style) {
        rng.seed(0x5EEDu + static_cast<std::uint32_t>(style));
        for (int k = 0; k < kRandomWorlds; ++k) {
            const World world = make_world(rng, style);
            Test t;
            t.name = (style == 0 ? "plausible-" : "wild-") + std::to_string(k);
            t.world = world;
            t.entry = make_entry(world, rng);
            t.expect_fallback = false;
            tests.push_back(std::move(t));
        }
    }
    // Crafted worlds.
    rng.seed(0xA11CEu);
    auto crafted = [&](const std::string& name, const World& world, bool fallback) {
        Test t;
        t.name = name;
        t.world = world;
        t.entry = make_entry(world, rng);
        t.expect_fallback = fallback;
        tests.push_back(std::move(t));
    };
    for (int accepted = 1; accepted <= 3; ++accepted) {
        crafted("accepted-" + std::to_string(accepted), make_accepted_world(accepted), false);
    }
    // The center equals the limit. The lifted body takes the low force.
    {
        World c = make_accepted_world(1);
        put_float(c.nodes[0].transform, 4 * 3 + 2, float_to_bits(2.0f));
        put_float(c.stale + kBoundSlot, 2, float_to_bits(2.0f));
        c.const_a = float_to_bits(1.375f);
        crafted("center-equal-limit", c, false);
    }
    // The low y bound rejects the node. The stale bound clears low.x to +0 and
    // keeps low.y at 1.0. The low limit is 0.5. The tests before the y test
    // pass: low.x 0.0, high.x 1.75, high.z 1.0 and low.z +0.
    {
        World y = make_accepted_world(1);
        put_float(y.stale + kBoundSlot, 0, 0);
        y.const_b = float_to_bits(0.5f);
        crafted("min-y-reject", y, false);
    }
    // The x lanes of the sums hold a quiet NaN with one payload. The stale bound
    // holds a quiet NaN with another payload.
    {
        World n = make_accepted_world(1);
        put_float(n.nodes[0].transform, 0, 0x7FC12345u);
        put_float(n.stale + kBoundSlot, 0, 0x7FC54321u);
        crafted("nan-both-operands", n, false);
    }
    // Only the stale bound is NaN. It is a signaling NaN in the z lane.
    {
        World n = make_accepted_world(1);
        put_float(n.stale + kBoundSlot, 2, 0x7F800001u);
        crafted("nan-stale-bound", n, false);
    }
    // The z lanes of the sums are +0. The stale bound is -0 in the z lane.
    {
        World z = make_accepted_world(1);
        for (int k = 0; k < 8; ++k) put_float(z.classes[k], 2, 0);
        put_float(z.stale + kBoundSlot, 2, 0x80000000u);
        crafted("zero-sign", z, false);
    }
    // The x lane of each sum is (1 + 2^-12) * (1 + 2^-11 + 2^-23) - 12291 * 2^-24.
    // The product first rounds to 1 + 6146 * 2^-23. The sum is then the tie
    // 1 + 2^-24 and rounds to 1. One rounding of the exact sum gives 1 + 2^-23.
    {
        World d = make_accepted_world(1);
        std::uint8_t* rows = d.nodes[0].transform;
        std::memset(rows, 0, 64);
        put_float(rows, 0, 0xBA400C00u);
        put_float(rows, 5, 0x3F800000u);
        put_float(rows, 8, 0x3F800800u);
        put_float(rows, 10, 0x3F800000u);
        put_float(rows, 15, 0x3F800000u);
        for (int k = 0; k < 8; ++k) {
            put_float(d.classes[k], 0, 0x3F800000u);
            put_float(d.classes[k], 1, 0x3F800000u);
            put_float(d.classes[k], 2, 0x3F801001u);
        }
        put_float(d.stale + kBoundSlot, 0, 0);
        put_float(d.stale + kBoundSlot, 1, 0);
        put_float(d.stale + kBoundSlot, 2, 0);
        put_float(d.stale + kBoundSlot, 3, 0x3F800000u);
        crafted("double-rounding", d, false);
    }
    for (std::int32_t entries : {-1, 0, 1, 8, 19, 20}) {
        World w = make_accepted_world(1);
        w.nodes[0].kind = 1;
        w.list_entries = entries;
        crafted("list-" + std::to_string(entries), w, false);
    }
    {
        World w = make_accepted_world(2);
        w.nodes[0].kind = 1;
        w.list_entries = 20;
        crafted("list-20-multi", w, false);
    }
    for (std::int32_t entries : {21, 25, 30, 41, 43, 44}) {
        World w = make_accepted_world(1);
        w.nodes[0].kind = 1;
        w.list_entries = entries;
        crafted("list-" + std::to_string(entries), w, true);
    }
    for (std::int32_t entries : {0, 8, 21, 44}) {
        World w = make_accepted_world(1);
        w.nodes[0].kind = 1;
        w.list_entries = entries;
        w.nodes[0].enabled = 0;
        crafted("list-skipped-" + std::to_string(entries), w, false);
    }
    // The fatal report paths.
    for (int repair = 0; repair < 2; ++repair) {
        World w = make_accepted_world(1);
        w.null_table = true;
        w.repair = repair;
        crafted("fatal-null-table-repair-" + std::to_string(repair), w, true);
    }
    for (int repair = 0; repair < 2; ++repair) {
        for (int fault = 0; fault < 3; ++fault) {
            World f = make_accepted_world(2);
            f.fault_index = fault;
            f.repair = repair;
            crafted("fatal-loop-" + std::to_string(fault) + "-repair-" + std::to_string(repair), f, false);
        }
    }
    return tests;
}

// Adds the guard tests of one base world.
void add_guard_tests(std::vector<Test>& tests, const std::string& base_name, const World& base, std::mt19937& rng,
                     const std::pair<const char*, Guard>* guards, int count) {
    for (int k = 0; k < count; ++k) {
        Test t;
        t.name = base_name + "-" + guards[k].first;
        t.world = base;
        t.entry = make_entry(t.world, rng);
        guards[k].second(t);
        tests.push_back(std::move(t));
    }
}

// ---------------------------------------------------------------------------
// The suite
// ---------------------------------------------------------------------------

int g_failures = 0;
int g_fallback_count = 0;

void expect(bool condition, const std::string& message) {
    if (condition) return;
    if (g_failures < 5) std::printf("FAIL %s\n", message.c_str());
    ++g_failures;
}

std::string decimal(long long value) { return std::to_string(value); }

// One test: the adapter on the native image, the original on the reference image.
void run_test(const Test& t, const std::string& mode) {
    reset_state();
    if (t.guard) t.guard();
    g_read_syncs = 0;
    Outcome adapter = run(g_image_native.data(), t.world, t.entry,
                          [](ppu_context* ctx) { motorstorm_vehicle_avoidance_force(ctx); });
    const int adapter_originals = adapter.original_calls;
    const int adapter_syncs = g_read_syncs;
    if ((mode == "1" || mode == "shadow") && t.expect_fallback) ++g_fallback_count;
    reset_state();
    if (t.guard) t.guard();
    const Outcome reference = run(g_image_reference.data(), t.world, t.entry,
                                  [](ppu_context* ctx) { game_original_vehicle_avoidance_force(ctx); });
    reset_state();

    if (mode == "0" || mode == "2") {
        expect(adapter_originals == 1, t.name + ": mode " + mode + " must call the original once, it made " + decimal(adapter_originals));
    } else if (mode == "1") {
        expect(adapter_originals == (t.expect_fallback ? 1 : 0),
               t.name + ": mode 1 " + (t.expect_fallback ? "must fall back" : "must not fall back") + ", the original ran " +
                   decimal(adapter_originals) + " times");
        if (!t.expect_fallback) {
            expect((adapter_syncs > 0) == !PPU_FM4,
                   t.name + ": read synchronization count is " + decimal(adapter_syncs) + " with PPU_FM4=" + decimal(PPU_FM4));
        }
    }
    if (t.name.rfind("fatal", 0) == 0) {
        expect(reference.fatal_calls >= 1, t.name + ": the original must reach the fatal report");
    }
    const std::string diff = difference(adapter, reference, t.name.c_str());
    expect(diff.empty(), diff);
#ifdef MOTORSTORM_VEHICLE_AVOIDANCE_LIFTED
    // The authored model with the lifted callees must equal the lifted target.
    if (t.guard) t.guard();
    const Outcome model = run(g_image_native.data(), t.world, t.entry,
                              [](ppu_context* ctx) { authored_target(ctx); });
    reset_state();
    const std::string model_diff = difference(model, reference, ("authored model " + t.name).c_str());
    expect(model_diff.empty(), model_diff);
#endif
}

void check_coverage() {
    for (int h = 0; h < kHitCount; ++h) {
        expect(g_hits[h] > 0, std::string("branch not covered: ") + kHitNames[h]);
    }
}

#ifdef MOTORSTORM_VEHICLE_AVOIDANCE_LIFTED
// The four authored leaf models against the lifted bodies on random arguments.
void check_leaf_models(std::mt19937& rng) {
    const World w = make_world(rng, 0);
    for (int k = 0; k < 3000; ++k) {
        reset_state();
        ppu_context a = make_entry(w, rng);
        const std::uint32_t node = at(kNodes) + 0x170u * static_cast<std::uint32_t>(random_below(rng, kMaxNodes));
        const int which = k % 4;
        if (which == 2) {
            a.gpr[3] = at(kManager + 0x78);
            a.gpr[4] = static_cast<std::uint64_t>(static_cast<std::int64_t>(random_below(rng, kMaxNodes + 6) - 3));
        } else if (which == 3) {
            a.gpr[3] = node;
            a.gpr[4] = static_cast<std::uint64_t>(static_cast<std::int64_t>(random_below(rng, 8)));
        } else {
            a.gpr[3] = random_below(rng, 2) == 0 ? node : static_cast<std::uint64_t>(rng() % 0x100000u);
            a.gpr[4] = random_below(rng, 2) ? static_cast<std::uint64_t>(random_below(rng, 40))
                                            : (static_cast<std::uint64_t>(rng() % 4) << 32) | rng();
        }
        vm_base = g_image_native.data();
        write_world(w);
        ppu_context b = a;
        const std::uint32_t cr = a.cr, xer = a.xer;
        if (which == 0) { authored_func_001088CC(&a); lifted_func_001088CC(&b); }
        if (which == 1) { authored_func_00108914(&a); lifted_func_00108914(&b); }
        if (which == 2) { authored_func_001098A8(&a); lifted_func_001098A8(&b); }
        if (which == 3) { authored_func_00108B08(&a); lifted_func_00108B08(&b); }
        char line[160];
        std::snprintf(line, sizeof line, "leaf model %d: r3 %016llX against %016llX, cr %08X against %08X, xer %08X against %08X",
                      which, static_cast<unsigned long long>(a.gpr[3]), static_cast<unsigned long long>(b.gpr[3]),
                      a.cr ^ cr, b.cr ^ cr, a.xer ^ xer, b.xer ^ xer);
        expect(a.gpr[3] == b.gpr[3] && a.cr == b.cr && a.xer == b.xer, line);
    }
}
#endif

int main(int argc, char** argv) {
    const std::string usage = "usage: vehicle_avoidance_force_fixture <0|1|2|shadow>";
    if (argc != 2) {
        std::printf("%s\n", usage.c_str());
        return 2;
    }
    const std::string mode = argv[1];
    if (mode != "0" && mode != "1" && mode != "2" && mode != "shadow") {
        std::printf("%s\n", usage.c_str());
        return 2;
    }
    std::memset(g_image_native.data(), 0, g_image_native.size());
    std::memset(g_image_reference.data(), 0, g_image_reference.size());
    std::mt19937 rng(1);
    std::vector<Test> tests = make_tests(rng);
    rng.seed(0xC0FFEEu);
    const World accepted = make_accepted_world(1);
    World accepted_low = make_accepted_world(1);
    put_float(accepted_low.nodes[0].transform, 4 * 3 + 2, float_to_bits(2.0f));
    put_float(accepted_low.stale + kBoundSlot, 2, float_to_bits(2.0f));
    accepted_low.const_a = float_to_bits(1.375f);
    const World plausible = make_world(rng, 0);
    const World wild = make_world(rng, 1);
    World listed = make_accepted_world(1);
    listed.nodes[0].kind = 1;
    listed.list_entries = 8;
    add_guard_tests(tests, "accepted", accepted, rng, kGuards, static_cast<int>(std::size(kGuards)));
    add_guard_tests(tests, "plausible", plausible, rng, kGuards, static_cast<int>(std::size(kGuards)));
    add_guard_tests(tests, "wild", wild, rng, kGuards, static_cast<int>(std::size(kGuards)));
    add_guard_tests(tests, "accepted", accepted, rng, kAcceptedFilterGuards, static_cast<int>(std::size(kAcceptedFilterGuards)));
    add_guard_tests(tests, "accepted-low", accepted_low, rng, kAcceptedLowFilterGuards, static_cast<int>(std::size(kAcceptedLowFilterGuards)));
    add_guard_tests(tests, "listed", listed, rng, kListGuards, static_cast<int>(std::size(kListGuards)));
    for (const Test& t : tests) run_test(t, mode);
#ifdef MOTORSTORM_VEHICLE_AVOIDANCE_LIFTED
    check_leaf_models(rng);
#endif
    check_coverage();
    if (g_failures != 0) {
        std::printf("FAILED mode=%s failures=%d\n", mode.c_str(), g_failures);
        return 1;
    }
    std::printf("OK mode=%s lifted=%d PPU_FM4=%d tests=%zu fallbacks=%d\n", mode.c_str(),
#ifdef MOTORSTORM_VEHICLE_AVOIDANCE_LIFTED
                1,
#else
                0,
#endif
                PPU_FM4, tests.size(), g_fallback_count);
    return 0;
}
