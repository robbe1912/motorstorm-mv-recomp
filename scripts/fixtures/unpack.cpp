/* Blocks go through src/motorstorm/unpack.cpp. The "original" here knows the right bytes from the file of cases.
 * unpack <cases> <mode>: name, block, bytes; mode is the text of MS_NATIVE_UNPACK. */
#include "ppu_recomp.h"
#include "evo_pack.h"
#include <cstdio>
#include <cstring>
#include <string>
#include <vector>
void motorstorm_unpack(ppu_context*);
extern "C" { std::uint8_t* vm_base; }
int ppu_fm_slow, ppu_fm_spin_det, g_spu_coh_armed; std::uint64_t ppu_vm_size; std::uint8_t ppu_fm_kind[1u << 20];
static std::uint32_t coherent = 0xFFFFFFFFu, synced_from, synced_to;
bool spu_coh_bitmap_test(std::uint32_t ea) { return (ea & ~127u) == coherent; }
void vm_cpu_read_sync(std::uint32_t ea, std::uint32_t bytes) { if (!synced_to || ea < synced_from) synced_from = ea; if (ea + bytes > synced_to) synced_to = ea + bytes; }

static const std::vector<std::uint8_t>* right;   // what the original unpacks now, or null: it refuses
static unsigned originals; static bool spoil;
void game_original_unpack(ppu_context* c) {
    ++originals;
    if (right) std::memcpy(vm_base + std::uint32_t(c->gpr[3]), right->data(), right->size());
    if (right && spoil) vm_base[std::uint32_t(c->gpr[3]) + right->size() / 2] ^= 1;
    c->gpr[3] = right ? 1 : 0;
}
static int failed;
#define CHECK(name, ...) do { if (!(__VA_ARGS__) && failed++ < 8) std::printf("FAIL %s: %s\n", name, #__VA_ARGS__); } while (0)

int main(int argc, char** argv) {
    if (argc != 3) return 2;
    const bool off = !std::strcmp(argv[2], "0") || !std::strcmp(argv[2], "unset"), compare = !std::strcmp(argv[2], "2");
    std::vector<std::uint8_t> memory(GUEST_BYTES + 64, 0xCD); vm_base = memory.data() + 32 - GUEST;
    std::FILE* f = std::fopen(argv[1], "rb"); if (!f) return 2;
    const std::uint32_t block = GUEST + 0x1003, out = GUEST + 0x100000;   // any alignment of the block
    std::vector<std::uint8_t> packed, bytes, first_packed, first_bytes, stored; char name[64]; unsigned head[3]; unsigned cases = 0;
    const auto call = [&](std::uint32_t to, std::uint32_t from) {
        ppu_context c{}; for (int i = 0; i < 32; ++i) c.gpr[i] = 0x1111111100000000ull + i;
        c.gpr[3] = 0xFFFFFFFF00000000ull | to; c.gpr[4] = 0xFFFFFFFF00000000ull | from;   // the upper halves do not count
        originals = 0; synced_from = synced_to = 0; motorstorm_unpack(&c);
        for (int i = 14; i < 32; ++i) CHECK("registers", c.gpr[i] == 0x1111111100000000ull + i);
        return c.gpr[3];
    };
    while (std::fread(name, 1, 64, f) == 64 && std::fread(head, 4, 3, f) == 3) {
        packed.resize(head[0]); bytes.resize(head[1]); ++cases;   // head[2]: 1 good, 0 to be refused, 2 damaged: any answer
        if (head[0] && std::fread(packed.data(), 1, head[0], f) != head[0]) return 2;
        if (head[1] && std::fread(bytes.data(), 1, head[1], f) != head[1]) return 2;
        if (!std::strcmp(name, "stored")) stored = packed;
        if (cases == 3) { first_packed = packed; first_bytes = bytes; }
        std::memset(memory.data(), 0xCD, memory.size()); std::memcpy(vm_base + block, packed.data(), packed.size());
        const std::vector<std::uint8_t> before = memory; right = head[2] == 1 ? &bytes : nullptr;
        const auto answer = call(out, block);
        const std::size_t promised = packed.size() < 8 ? 0 : evo_pack::be32(packed.data() + 4);
        if (promised <= 0x100000u) {                          // also a block that is refused stays inside the room that it asks for
            std::vector<std::uint8_t> room(promised + 32, 0xA5); evo_pack::unpack(packed.data(), packed.size(), room.data(), promised);
            CHECK(name, std::vector<std::uint8_t>(room.begin() + std::ptrdiff_t(promised), room.end()) == std::vector<std::uint8_t>(32, 0xA5));
        }
        if (head[2] == 1) {
            CHECK(name, answer == 1);
            CHECK(name, !std::memcmp(vm_base + out, bytes.data(), bytes.size()));
            CHECK(name, originals == unsigned(off || compare));
            if (!off) CHECK(name, synced_from == block && synced_to >= block + packed.size());
            std::vector<std::uint8_t> now = memory; std::memcpy(now.data() + 32 + (out - GUEST), before.data() + 32 + (out - GUEST), bytes.size());
            CHECK(name, now == before);                       // nothing beside the output
        } else if (head[2] == 0) {
            CHECK(name, answer == 0); CHECK(name, originals == 1);
            CHECK(name, memory == before);                    // only the original writes for a refused block
        }
        else { CHECK(name, originals <= 1); if (originals && !answer) CHECK(name, memory == before); std::vector<std::uint8_t> now = memory; const std::size_t at = 32 + (out - GUEST), room = 0x100000 < now.size() - at ? 0x100000 : now.size() - at;
               std::memcpy(now.data() + at, before.data() + at, room); CHECK(name, now == before); }
    }
    std::fclose(f);
    /* The places where a store or a load of the lifted code is no plain access: the original does it. */
    const auto plain = [&](const char* what, unsigned wanted, std::uint32_t to = 0, std::uint32_t from = 0) {
        std::memcpy(vm_base + (from ? from : block), first_packed.data(), first_packed.size()); right = &first_bytes;
        CHECK(what, call(to ? to : out, from ? from : block) == 1 && originals == wanted);
    };
    const unsigned direct = off || compare ? 1 : 0;
    plain("plain", direct);
    ppu_fm_slow = 1; plain("slow path", 1); ppu_fm_slow = 0;
    ppu_fm_spin_det = 1; plain("spin detection", 1); ppu_fm_spin_det = 0;
    ppu_fm_kind[(out + 0x7FFF) >> 12] = 1; plain("last page of the output", 1); ppu_fm_kind[(out + 0x7FFF) >> 12] = 0;
    ppu_fm_kind[(out + 0x8000) >> 12] = 1; plain("the page behind the output", direct); ppu_fm_kind[(out + 0x8000) >> 12] = 0;
    ppu_fm_kind[block >> 12] = 1; plain("page of the block", 1); ppu_fm_kind[block >> 12] = 0;
    ppu_fm_kind[(block + first_packed.size() - 1) >> 12] = 1; plain("last page of the block", 1); ppu_fm_kind[(block + first_packed.size() - 1) >> 12] = 0;
    coherent = out + 0x7F80; plain("reserved line, not armed", direct); g_spu_coh_armed = 1; plain("reserved line of the output", 1);
    coherent = block & ~127u; plain("reserved line of the block", direct); g_spu_coh_armed = 0; coherent = 0xFFFFFFFFu;
    ppu_vm_size = out + 0x7FFF; plain("end of the memory", 1); ppu_vm_size = out + 0x8000; plain("just inside the memory", direct); ppu_vm_size = 0;
    /* Output over the block. The block is a stored one, which a wrong copy would "unpack" without an error. */
    const std::uint32_t length = std::uint32_t(stored.size()), room = length - 16;
    const struct { const char* name; std::uint32_t to; unsigned wanted; } places[] = {{"output 8 bytes into the block", block + 8, 1}, {"output from the last byte", block + length - 1, 1},
        {"output behind the block", block + length, direct}, {"output to the first byte", block - room + 1, 1}, {"output before the block", block - room, direct}};
    const std::vector<std::uint8_t> unpacked(stored.begin() + 16, stored.end());
    for (const auto& place : places) {
        const std::uint32_t shift = place.to < block ? 0x8000 : 0;   // room before the block
        std::memcpy(vm_base + block + shift, stored.data(), length); right = &unpacked;
        CHECK(place.name, call(place.to + shift, block + shift) == 1 && originals == place.wanted);
    }
    if (compare) {   // a difference is told
        spoil = true; std::memcpy(vm_base + block, first_packed.data(), first_packed.size()); right = &first_bytes; call(out, block); spoil = false;
    }
    std::printf("%u blocks, %d failures\n", cases, failed);
    return failed ? 1 : 0;
}
