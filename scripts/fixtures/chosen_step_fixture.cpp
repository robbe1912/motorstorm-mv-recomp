// Fixture of scripts/check_chosen_step.py: src/motorstorm/chosen_step.cpp.
#include "ppu_recomp.h"
#include "chosen_step.h"
#include <cstdint>
#include <cstdio>
#include <cstring>

void motorstorm_time_mode_values(ppu_context*);

static std::uint8_t memory[0x200];
std::uint32_t vm_read32(std::uint64_t address) {
    std::uint32_t value = 0;
    std::memcpy(&value, memory + address, sizeof(value));
    return value;
}
void vm_write64(std::uint64_t address, std::uint64_t value) { std::memcpy(memory + address, &value, sizeof(value)); }

// TimeMode::updateValues: rate x 1/60 s. It leaves another value in r3.
void game_original_time_mode_values(ppu_context* ctx) {
    const auto mode = static_cast<std::uint32_t>(ctx->gpr[3]);
    float rate = 0;
    std::memcpy(&rate, memory + mode + 0x14, sizeof(rate));
    vm_write64(mode, static_cast<std::uint64_t>(rate * 16666.0f));
    ctx->gpr[3] = 0x77;
}

int main() {
    constexpr std::uint32_t mode = 0x100;
    const float rate = 0.75f;
    std::memcpy(memory + mode + 0x14, &rate, sizeof(rate));
    // A step of 5.7 ms, the time of a frame without a tick, another time mode and
    // the measured step.
    const chosen_step::Step steps[] = {{mode, 5700}, {mode, 0}, {mode - 0x50, 5700}, {}};
    for (const auto& step : steps) {
        chosen_step::current() = step;
        ppu_context ctx{};
        ctx.gpr[3] = mode;
        motorstorm_time_mode_values(&ctx);
        std::printf("%u ", vm_read32(mode));
    }
}
