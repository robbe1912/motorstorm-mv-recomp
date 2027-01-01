// The game unpacks each 32 KB of its files with evo::Unpack(out, block) 0x701D54, mostly on its main thread while a race
// starts. MS_NATIVE_UNPACK: unset or 0 = original, 1 = evo_pack.h, 2 = both, with a comparison of the bytes.
// Guest addresses are those of the debug ELF.
#include "ppu_recomp.h"
#include "evo_pack.h"
#include <atomic>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <stdexcept>
#include <vector>

void game_original_unpack(ppu_context*);

namespace {
enum Mode { kOriginal, kDirect, kCompare };
struct State {
    Mode mode = kOriginal;
    std::atomic<std::uint64_t> direct{0}, original{0}, wrong{0};
    State() {
        const char* text = std::getenv("MS_NATIVE_UNPACK");
        if (text && (text[0] < '0' || text[0] > '2' || text[1])) throw std::runtime_error("MS_NATIVE_UNPACK must be 0, 1 or 2");
        mode = text ? static_cast<Mode>(text[0] - '0') : kOriginal;
        if (mode != kOriginal) std::fprintf(stderr, "[unpack] mode=%d\n", static_cast<int>(mode));
    }
    void count(std::atomic<std::uint64_t>& counter) {
        const std::uint64_t n = counter.fetch_add(1, std::memory_order_relaxed) + 1;
        if (n >= 64 && !(n & (n - 1)))
            std::fprintf(stderr, "[unpack] direct=%llu original=%llu wrong=%llu\n", static_cast<unsigned long long>(direct.load()),
                static_cast<unsigned long long>(original.load()), static_cast<unsigned long long>(wrong.load()));
    }
};
State& state() { static State value; return value; }

// Each access of the lifted function inside [ea, ea + n) is an access of the host byte vm_base + ea (memory_copy.cpp).
bool plain(std::uint32_t ea, std::uint32_t n, bool store) {
    const std::uint64_t end = std::uint64_t(ea) + n;
    if (!n || ppu_fm_slow || ppu_fm_spin_det || (ppu_vm_size && end > ppu_vm_size) || end > 0x100000000ull) return false;
    if (ea < 0x50000000u && end > 0x45000000u) return false;
#if !PPU_FM4
    if (store && g_spu_coh_armed)
        for (std::uint64_t line = ea >> PPU_FM_COH_LINE_SHIFT; line <= (end - 1) >> PPU_FM_COH_LINE_SHIFT; ++line)
            if (spu_coh_bitmap_test(static_cast<std::uint32_t>(line << PPU_FM_COH_LINE_SHIFT))) return false;
#else
    (void)store;
#endif
    for (std::uint64_t page = ea >> PPU_FM_PAGE_SHIFT; page <= (end - 1) >> PPU_FM_PAGE_SHIFT; ++page)
        if (ppu_fm_kind[page]) return false;
    return true;
}
}  // namespace

// r3 = 1 when the block gives the number of bytes in its header, else 0. A block that this side does not read goes to the
// original. Until then nothing is written to the guest: the original writes only the bytes before the damage.
void motorstorm_unpack(ppu_context* context) {
    State& current = state();
    const std::uint32_t out = static_cast<std::uint32_t>(context->gpr[3]), block = static_cast<std::uint32_t>(context->gpr[4]);
    std::uint32_t size = 0, room = 0;
    bool direct = false;
    if (current.mode != kOriginal && plain(block, evo_pack::kHeader, false)) {
        vm_cpu_read_sync(block, evo_pack::kHeader);
        const std::uint8_t* const head = vm_base + block;
        room = evo_pack::be32(head + 4);
        size = head[13] ? room : evo_pack::be32(head + 8);
        direct = room && room <= 0x100000u && size <= 0x100000u && plain(block, evo_pack::kHeader + size, false)
            && plain(out, room, true)
            && (std::uint64_t(out) + room <= block || std::uint64_t(block) + evo_pack::kHeader + size <= out);
        if (direct) vm_cpu_read_sync(block, static_cast<std::uint32_t>(evo_pack::kHeader) + size);
    }
    static thread_local std::vector<std::uint8_t> bytes;
    if (direct) {
        if (bytes.size() < room) bytes.resize(room);
        direct = evo_pack::unpack(vm_base + block, evo_pack::kHeader + size, bytes.data(), room) != 0;
    }
    if (direct && current.mode == kDirect) {
        std::memcpy(vm_base + out, bytes.data(), room);
        context->gpr[3] = 1;
        current.count(current.direct);
        return;
    }
    if (current.mode == kCompare) {
        game_original_unpack(context);
        if (direct) {
            if (context->gpr[3] != 1 || std::memcmp(bytes.data(), vm_base + out, room))
                if (current.wrong.fetch_add(1) < 16)
                    std::fprintf(stderr, "[unpack] WRONG block %08X, %u bytes, original %u\n", block, room, static_cast<unsigned>(context->gpr[3]));
            current.count(current.direct);
            return;
        }
        current.count(current.original);
        return;
    }
    if (current.mode != kOriginal) current.count(current.original);
    game_original_unpack(context);
}
