// The SPU side of MS_HAVOK_WAIT (havok_wait.h): SPU image spu_0001_at_00F06000, the Havok step task.
#include "havok_wait.h"
#include "spu_context.h"
#include "spu_helpers.h"

#include <cstdlib>

extern "C" {
extern uint8_t* vm_base;
std::uint32_t sysmem_spu_alias_fixup(std::uint32_t);
void game_original_havok_spu_delay(spu_context*);    // lifted 0xAAE8
void game_original_havok_spu_ticket(spu_context*);   // lifted 0xAFD8
void game_original_havok_spu_release(spu_context*);  // lifted 0xAD3C
void motorstorm_havok_spu_delay(spu_context* ctx);
void motorstorm_havok_spu_ticket(spu_context* ctx);
void motorstorm_havok_spu_release(spu_context* ctx);
}

namespace {
std::uint32_t local_be32(const spu_context* ctx, std::uint32_t address) {
    const std::uint8_t* p = ctx->ls + (address & 0x3FFFCu);
    return std::uint32_t(p[0]) << 24 | std::uint32_t(p[1]) << 16 | std::uint32_t(p[2]) << 8 | p[3];
}
// A plain read of a word that others write with locked operations. An old value costs one more pause: the guest code
// makes its own check after each of these looks. A lock line of SPURS can come with its second address.
std::uint32_t guest_be32(std::uint32_t address) {
    const std::uint32_t raw = *reinterpret_cast<const volatile std::uint32_t*>(vm_base + sysmem_spu_alias_fixup(address));
    return raw >> 24 | (raw >> 8 & 0xFF00u) | (raw << 8 & 0xFF0000u) | raw << 24;
}
// With SPU_LOCKSTEP one SPU runs at a time. One that waits here would keep the turn of the one it waits for.
bool enabled() {
    static const bool turns = [] { const char* const text = std::getenv("SPU_LOCKSTEP"); return text && text[0] && text[0] != '0'; }();
    return !turns && havok_wait::enabled();
}
}  // namespace

// 0xAAE8 is the delay between two attempts of hkSemaphoreBusyWait::acquire(): r6 counts from 0 to r7 = 1000
// and each round stores the same 0 in the frame. Then it makes the next attempt. r80 is the semaphore in local
// store; the word at r80 + 4 is the guest address of the counter. The last round alone leaves the registers and
// the frame as 1000 rounds do.
void motorstorm_havok_spu_delay(spu_context* ctx) {
    if (enabled() && ctx->gpr[6]._u32[0] == 0 && ctx->gpr[7]._u32[0] == 1000) {
        havok_wait::wait_counter(local_be32(ctx, ctx->gpr[80]._u32[0] + 4));
        for (unsigned i = 0; i < 4; ++i) ctx->gpr[6]._u32[i] = 999;
    }
    game_original_havok_spu_delay(ctx);
}

// 0xAD3C is the GETLLAR/PUTLLC loop of cellAtomicIncr32, which only hkSemaphoreBusyWait::release() calls. It ends
// when the increment is committed. r7 is the guest address of the line, r3 the counter in the local copy.
void motorstorm_havok_spu_release(spu_context* ctx) {
    const std::uint32_t counter = ctx->gpr[7]._u32[0] | (ctx->gpr[3]._u32[0] & 124u);
    game_original_havok_spu_release(ctx);
    if (havok_wait::enabled()) havok_wait::released(counter, 1);
}

// 0xAFD8 waits until the ticket that is served (the halfword at the mutex) is the own ticket, the low halfword of
// r8. r3 is the guest address of the line, r6 the mutex in the local copy. The guest code reads the line again
// afterwards, so an early end of the wait here is safe.
void motorstorm_havok_spu_ticket(spu_context* ctx) {
    if (enabled()) {
        const std::uint32_t mutex = (ctx->gpr[3]._u32[0] & ~127u) | (ctx->gpr[6]._u32[0] & 124u);
        const std::uint32_t ticket = ctx->gpr[8]._u32[0] & 0xFFFFu;
        havok_wait::pause_until([&] { return guest_be32(mutex) >> 16 == ticket; });
    }
    game_original_havok_spu_ticket(ctx);
}
