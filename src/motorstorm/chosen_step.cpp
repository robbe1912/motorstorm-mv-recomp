// A chosen step of T1 survives a change of the time rate in the frame.
//
// frame_time.cpp writes the step to TimeMode + 0x00 before the frame, and
// Timer::Step 0x673778 reads it at the end. SetTimeRate 0x672E68 runs in between:
// it calls TimeMode::updateValues 0x672CC8, which writes rate x 1/60 s there. The
// death cam sets the rate in each frame of its first 0.5 s, so T1 then stepped by
// 1/60 s per frame: three times too fast at 175 frames per second. The riders fell
// behind their seats and off.
#include "ppu_recomp.h"
#include "chosen_step.h"
#include <cstring>

void game_original_time_mode_values(ppu_context*);

void motorstorm_time_mode_values(ppu_context* ctx) {
    const auto mode = static_cast<std::uint32_t>(ctx->gpr[3]);
    game_original_time_mode_values(ctx);
    const chosen_step::Step& chosen = chosen_step::current();
    if (!chosen.mode || chosen.mode != mode) return;
    const std::uint32_t bits = vm_read32(mode + 0x14);
    float rate = 0;
    std::memcpy(&rate, &bits, sizeof(rate));
    // The form of updateValues: float32, truncated to microseconds.
    vm_write64(mode, static_cast<std::uint64_t>(static_cast<std::int64_t>(rate * static_cast<float>(chosen.us))));
}
