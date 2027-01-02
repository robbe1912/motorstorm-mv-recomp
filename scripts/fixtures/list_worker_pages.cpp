/* Authored pages for scripts/check_list_worker.py: the loads and stores of a copy over the border of two pages
 * (list_worker_memory.h), and the guard of the stores of native_bind_auto (its struct Native is native_memory.inc). */
#include "motorstorm/list_worker_memory.h"
#include "motorstorm/list_worker_guard.h"
#include <cstddef>
#include <cstdio>
#include <vector>

extern "C" uint8_t* vm_base;
static std::vector<uint8_t> guest(0x10000), own(0x10000), before;
uint8_t* vm_base = guest.data();
volatile unsigned char vm_read_sync_pages[1u << 20];
volatile uint32_t vm_read_sync_any;
extern "C" void vm_read_sync_dispatch(uint32_t, uint32_t) {}
static int failed;
static void fail(const char* what, uint32_t ea, size_t size) { if (failed++ < 8) std::printf("FAIL %s: %05X, %u bytes\n", what, ea, static_cast<unsigned>(size)); }

/* The copy never has to take a page here: each state is set before. */
void list_worker_claim(ppu_context*, uint32_t page) { fail("claim", page << 12, 0); }
void list_worker_use(ppu_context*, uint32_t ea, size_t size) { fail("use", ea, size); }
void list_worker_miss(ppu_context*, uint32_t) { throw 1; }

/* The main thread keeps a page before its first store to it. */
uint32_t list_worker_active, list_worker_seen[1u << 20];
static std::vector<uint32_t> shared;
void list_worker_share(uint32_t page) {
    list_worker_seen[page] = list_worker_active;
    if (guest != before) fail("the store came before the guard", page << 12, 0);
    shared.push_back(page);
}

struct ppu_vr { uint8_t bytes[16]; };
#define ppu_fm_read8(a) (vm_base[(uint32_t)(a)])
#define ppu_fm_read16(a) ((uint16_t)0)
#define ppu_fm_read32(a) ((uint32_t)0)
#define ppu_fm_read64(a) ((uint64_t)0)
#define ppu_fm_write8(a, v) fx_write8((a), (v))
#define ppu_fm_write16(a, v) fx_write16((a), (v))
#define ppu_fm_write32(a, v) fx_write32((a), (v))
#define ppu_fm_write64(a, v) fx_write64((a), (v))
#include "native_memory.inc"

static uint64_t big(const uint8_t* p, size_t size) { uint64_t v = 0; for (size_t i = 0; i < size; i++) v = v << 8 | p[i]; return v; }

static void copy_pages() {
    static std::vector<uint8_t> pages(1u << 20);
    list_worker_frame frame{};
    frame.pages = pages.data();
    frame.base[0] = guest.data();
    frame.base[1] = own.data();
    ppu_context* ctx = &frame.context;
    for (uint32_t states = 0; states < 4; states++) {
        /* 1: the page is an own one. 8: a load takes the guest page. 2: a store does. */
        for (uint32_t i = 0; i < 0x10000u; i++) { guest[i] = static_cast<uint8_t>(i * 7u + (i >> 8)); own[i] = static_cast<uint8_t>(i * 5u + 101u + (i >> 7)); }
        const uint8_t load[2] = {static_cast<uint8_t>(states & 1u ? 1 : 8), static_cast<uint8_t>(states & 2u ? 1 : 8)};
        const auto place = [&](uint32_t ea) -> uint8_t& { return (load[(ea >> 12) - 2u] == 1 ? own : guest)[ea]; };
        for (const size_t size : {size_t(1), size_t(2), size_t(4), size_t(8), size_t(16)}) {
            for (uint32_t ea = 0x3000u - 18u; ea < 0x3002u; ea++) {
                uint8_t wanted[16], got[16];
                for (uint32_t i = 0; i < size; i++) wanted[i] = place(ea + i);
                pages[2] = load[0]; pages[3] = load[1];
                lw_load(ctx, got, ea, size);
                if (memcmp(got, wanted, size)) fail("load", ea, size);
                if (size == 2 && lw_read16(ctx, ea) != big(wanted, 2)) fail("read16", ea, size);
                if (size == 4 && lw_read32(ctx, ea) != big(wanted, 4)) fail("read32", ea, size);
                if (size == 8 && lw_read64(ctx, ea) != big(wanted, 8)) fail("read64", ea, size);
                if (size == 16) continue;   /* a store of a vector has the address of a vector */
                pages[2] = load[0] == 1 ? 1 : 2; pages[3] = load[1] == 1 ? 1 : 2;
                std::vector<uint8_t> want_guest = guest, want_own = own;
                const uint64_t value = 0x8899AABBCCDDEEFFull * (ea | 1u);
                for (uint32_t i = 0; i < size; i++) (load[((ea + i) >> 12) - 2u] == 1 ? want_own : want_guest)[ea + i] = static_cast<uint8_t>(value >> (8 * (size - 1 - i)));
                if (size == 1) lw_write8(ctx, ea, static_cast<uint8_t>(value));
                if (size == 2) lw_write16(ctx, ea, static_cast<uint16_t>(value));
                if (size == 4) lw_write32(ctx, ea, static_cast<uint32_t>(value));
                if (size == 8) lw_write64(ctx, ea, value);
                if (guest != want_guest || own != want_own) fail("store", ea, size);
            }
        }
    }
}

static void native_stores() {
    const Native native{};
    for (int kind = 0; kind < 5; kind++) {
        list_worker_active = 7u + static_cast<uint32_t>(kind);
        const uint32_t ea = 0x5008u + 0x1000u * static_cast<uint32_t>(kind);
        for (int again = 0; again < 2; again++) {
            before = guest;
            shared.clear();
            if (kind == 0) native.w8(ea, 0x5A);
            if (kind == 1) native.w16(ea, 0x5A5B);
            if (kind == 2) native.w32(ea, 0x5A5B5C5Du);
            if (kind == 3) native.w64(ea, 0x5A5B5C5D5E5F6061ull);
            if (kind == 4) { ppu_vr v; memset(&v, 0x5A, sizeof v); native.vstore(v, ea); }
            if (again ? !shared.empty() : shared != std::vector<uint32_t>{ea >> 12}) fail("the guard of a native store", ea, static_cast<size_t>(kind));
            if (!again && guest == before) fail("a native store", ea, static_cast<size_t>(kind));
        }
    }
    list_worker_active = 0;   /* no copy runs */
    before = guest;
    shared.clear();
    native.w32(0xC000u, 1);
    if (!shared.empty()) fail("a guard without a copy", 0xC000u, 4);
}

int main() {
    copy_pages();
    native_stores();
    if (!failed) std::puts("pages: passed");
    return failed ? 1 : 0;
}
