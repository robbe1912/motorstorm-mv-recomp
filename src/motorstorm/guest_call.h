// How the native code of the menus reads the memory of the game and calls its functions.
#pragma once

#include "ppu_recomp.h"

#include <cstdint>

extern "C" thread_local void (*g_trampoline_fn)(void*);
extern "C" uint8_t* vm_base;

namespace guest {

inline std::uint32_t load(std::uint32_t address) {
    const std::uint8_t* const p = vm_base + address;
    return std::uint32_t(p[0]) << 24 | std::uint32_t(p[1]) << 16 | std::uint32_t(p[2]) << 8 | p[3];
}
inline void store(std::uint32_t address, std::uint32_t value) {
    for (int i = 0; i < 4; ++i) vm_base[address + i] = static_cast<std::uint8_t>(value >> (24 - 8 * i));
}

// A call that ends in another function leaves that one to its caller.
inline void complete_calls(ppu_context* context) {
    while (g_trampoline_fn) {
        const auto next = g_trampoline_fn;
        g_trampoline_fn = nullptr;
        next(context);
    }
}

}  // namespace guest
