// How the native code of the menus reads the memory of the game and calls its functions.
#pragma once

#include "ppu_recomp.h"

#include <algorithm>
#include <cstdint>
#include <cstring>
#include <initializer_list>
#include <string>

extern "C" thread_local void (*g_trampoline_fn)(void*);
extern "C" thread_local ppu_context* g_active_ctx;
extern "C" uint8_t* vm_base;

namespace guest {

inline std::uint32_t load(std::uint32_t address) {
    const std::uint8_t* const p = vm_base + address;
    return std::uint32_t(p[0]) << 24 | std::uint32_t(p[1]) << 16 | std::uint32_t(p[2]) << 8 | p[3];
}
inline void store(std::uint32_t address, std::uint32_t value) {
    for (int i = 0; i < 4; ++i) vm_base[address + i] = static_cast<std::uint8_t>(value >> (24 - 8 * i));
}
inline const char* chars(std::uint32_t address) { return reinterpret_cast<const char*>(vm_base + address); }
// A std::string of the game: a text of up to 15 characters is inside, a longer one is elsewhere.
inline std::string string(std::uint32_t address) {
    const std::uint32_t inside = address + 0x4, length = load(address + 0x14), room = load(address + 0x18);
    return std::string(chars(room > 15 ? load(inside) : inside), length);
}

// A call that ends in another function leaves that one to its caller.
inline void complete_calls(ppu_context* context) {
    while (g_trampoline_fn) {
        const auto next = g_trampoline_fn;
        g_trampoline_fn = nullptr;
        next(context);
    }
}

// A number, or a text that the call copies into its frame.
struct Argument {
    Argument(std::uint32_t value) : number(value) {}
    Argument(int value) : number(static_cast<std::uint64_t>(static_cast<std::int64_t>(value))) {}
    Argument(const char* value) : text(value) {}
    std::uint64_t number = 0;
    const char* text = nullptr;
};

constexpr std::uint32_t kFrame = 0x300, kRoom = 0x80, kText = 0x100;

// Bytes in the frame of the next call for a result that the function writes. They keep it until the call after that.
inline std::uint32_t room(const ppu_context* context) { return static_cast<std::uint32_t>(context->gpr[1]) - kFrame + kRoom; }

// A function that calls through a pointer makes its registers the active ones of the thread, and the atomics of the runtime
// look for the reservation there. Those of a call are gone after it: a lock that the game takes next would never succeed.
class KeepActive {
public:
    KeepActive() = default;
    ~KeepActive() { g_active_ctx = active_; }
    KeepActive(const KeepActive&) = delete;
    KeepActive& operator=(const KeepActive&) = delete;

private:
    ppu_context* const active_ = g_active_ctx;
};

// Calls a function of the game in a frame of its own below the frame of the caller. The arguments go into r3, r4 and
// so on. One of them can be a text.
inline std::uint32_t call(const ppu_context* context, void (*function)(ppu_context*), std::initializer_list<Argument> arguments) {
    ppu_context c = *context;
    const std::uint32_t above = static_cast<std::uint32_t>(context->gpr[1]), frame = above - kFrame;
    store(frame, 0);
    store(frame + 4, above);
    c.gpr[1] = frame;
    int reg = 3;
    for (const Argument& argument : arguments) {
        c.gpr[reg] = argument.number;
        if (argument.text) {
            const std::size_t length = std::min<std::size_t>(std::strlen(argument.text), kFrame - kText - 1);
            std::memcpy(vm_base + frame + kText, argument.text, length);
            vm_base[frame + kText + length] = 0;
            c.gpr[reg] = frame + kText;
        }
        ++reg;
    }
    const KeepActive keep;
    function(&c);
    complete_calls(&c);
    return static_cast<std::uint32_t>(c.gpr[3]);
}

}  // namespace guest
