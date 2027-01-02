// SHADOW DISTANCE: what the percentage of shadow_distance.h does in the game.
//
// SceneObjectList::ComputeVisibleSet gives the objects of the track to a job that makes the list for one view. The job
// leaves out a part that is small in this view, and it takes a simpler model for an object that is small. The shadow map
// has a view of its own with a limit of its own, which is higher than that of the picture. So the shadow of a small
// object, such as a pile of tires, is missing until the player is close, although the object itself is there.
//
// The size of an object halves with twice the distance. So half the limit keeps its shadow up to twice the distance, and
// twice the size keeps the fuller model in it as far. Both numbers are in the list of objects. They change for the view of
// the shadow map only, and the game gets them back after the call: the next view reads the second one too.
#include "shadow_distance.h"
#include "guest_call.h"

#include <cstdint>
#include <cstring>

void game_original_visible_set(ppu_context*);   // SceneObjectList::ComputeVisibleSet(unsigned)

namespace {

// SceneObjectList: float, the size of all objects for the choice of the model; its entries, one for each view; float for
// each view, the smallest size of a part.
constexpr std::uint32_t kModelSize = 0x3C, kViews = 0x80, kPartLimit = 0x90;
constexpr std::uint32_t kView = 0x4, kKind = 0x270;   // entry: its view; view: what it is for
constexpr std::uint32_t kShadowMap = 0xDAF7;

class Scaled {
public:
    Scaled(std::uint32_t address, float factor) : address_(address), word_(guest::load(address)) {
        float value;
        std::memcpy(&value, &word_, 4);
        value *= factor;
        std::uint32_t scaled;
        std::memcpy(&scaled, &value, 4);
        guest::store(address, scaled);
    }
    ~Scaled() { guest::store(address_, word_); }
    Scaled(const Scaled&) = delete;
    Scaled& operator=(const Scaled&) = delete;

private:
    const std::uint32_t address_, word_;
};

bool shadow_map(std::uint32_t list, std::uint32_t index) {
    const std::uint32_t entry = guest::load(guest::load(list + kViews) + 4 * index);
    return guest::load(guest::load(entry + kView) + kKind) == kShadowMap;
}

}  // namespace

void motorstorm_visible_set(ppu_context* context) {
    const std::uint32_t list = static_cast<std::uint32_t>(context->gpr[3]), index = static_cast<std::uint32_t>(context->gpr[4]);
    const float times = static_cast<float>(shadow_distance::percent()) / 100.0f;
    if (times == 1.0f || !shadow_map(list, index)) return game_original_visible_set(context);
    const Scaled limit(list + kPartLimit + 4 * index, 1.0f / times), size(list + kModelSize, times);
    game_original_visible_set(context);
    guest::complete_calls(context);
}
