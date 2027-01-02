// SHADOWS OFF. The game has tracks without a shadow map: for these GenShadowMap clears the map, draws nothing into it,
// and everything that reads it is in the light. Without shadows each track is such a track while GenShadowMap runs, so
// the game does not draw the objects into the map either.
#include "shadow_switch.h"
#include "guest_call.h"

#include <cstdint>

void game_original_shadow_map(ppu_context*);   // ShadowMapModule::GenShadowMap()

namespace {

constexpr std::uint32_t kReady = 0xA0;   // ShadowMapModule: byte, the track has a shadow map

class WithoutMap {
public:
    explicit WithoutMap(std::uint32_t module) : byte_(vm_base + module + kReady), ready_(*byte_) { *byte_ = 0; }
    ~WithoutMap() { *byte_ = ready_; }
    WithoutMap(const WithoutMap&) = delete;
    WithoutMap& operator=(const WithoutMap&) = delete;

private:
    std::uint8_t* const byte_;
    const std::uint8_t ready_;
};

}  // namespace

void motorstorm_shadow_map(ppu_context* context) {
    if (shadow_switch::on()) return game_original_shadow_map(context);
    const WithoutMap now(static_cast<std::uint32_t>(context->gpr[3]));
    game_original_shadow_map(context);
    guest::complete_calls(context);
}
