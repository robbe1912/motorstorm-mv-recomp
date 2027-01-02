#pragma once
// Authored stand-in for the parts of the generated ppu_recomp.h that src/motorstorm/havok_wait.cpp reads.
// The file contains no guest code. scripts/check_havok_wait.py copies it to its work folder under that name.
#include <atomic>
#include <cstdint>

struct ppu_context {
    std::uint64_t gpr[32];
    std::uint32_t cr, reserve_addr, reserve_value;
};

extern "C" std::uint8_t* vm_base;
extern "C" std::uint32_t sysmem_spu_alias_fixup(std::uint32_t);

inline std::uint32_t swap32(std::uint32_t v) { return v >> 24 | (v >> 8 & 0xFF00u) | (v << 8 & 0xFF0000u) | v << 24; }
inline std::atomic<std::uint32_t>& word_at(std::uint32_t ea) {
    return *reinterpret_cast<std::atomic<std::uint32_t>*>(vm_base + sysmem_spu_alias_fixup(ea));
}
extern std::atomic<int> looks;   // how often somebody read a word
inline std::uint32_t vm_read32(std::uint32_t ea) { ++looks; return swap32(word_at(ea).load()); }
// stwcx.: stores only when the reservation of this thread is on the word and the word did not change.
extern thread_local ppu_context* running;
inline bool ppu_stwcx32(std::uint32_t ea, std::uint32_t before, std::uint32_t after) {
    if (running && (running->reserve_addr != ea || running->reserve_value != before)) return false;
    std::uint32_t expected = swap32(before);
    return word_at(ea).compare_exchange_strong(expected, swap32(after));
}
