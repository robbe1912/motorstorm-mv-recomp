#include "ppu_recomp.h"
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <stdexcept>

void game_original_havok_system(ppu_context*);

namespace {
// Guest function HavokSystem::HavokSystem() 0x4F18A0. The lifted game code
// loads the address of the static HavokSystem::NUM_SPU_THREADS through TOC
// slot 0x199C of the game TOC 0xE8A6C0. The value of the game is 4. The
// constructor, the task start loop and the completion wait read the count.
constexpr std::uint32_t count_address = 0x10066034;
// The constructor zeroes count entries of the task argument array at this + 0x10.
// The next array starts at this + 0x28, so the array has room for 6 entries.
constexpr std::uint32_t task_limit = 6;

// 0 keeps the game count. 1..6 is the Havok SPU task count.
std::uint32_t requested() {
    static const std::uint32_t value = [] {
        const char* text = std::getenv("MS_HAVOK_SPU_TASKS");
        if (!text || std::strcmp(text, "0") == 0) return 0u;
        char* end = nullptr;
        const long count = std::strtol(text, &end, 10);
        if (*end != '\0' || count < 1 || count > static_cast<long>(task_limit))
            throw std::runtime_error("MS_HAVOK_SPU_TASKS must be 0 or 1..6");
        return static_cast<std::uint32_t>(count);
    }();
    return value;
}
}

void motorstorm_havok_spu_tasks(ppu_context* context) {
    const std::uint32_t game = vm_read32(count_address);
    const std::uint32_t set = requested();
    if (set != 0) vm_write32(count_address, set);
    game_original_havok_system(context);
    // The lifted function ends with a tail call. The lifted caller drains it.
    const std::uint32_t count = vm_read32(count_address);
    std::fprintf(stderr, "[HAVOK_SPU_TASKS] game=%u set=%u count=%u\n", game, set, count);
}
