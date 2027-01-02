// The ghosts of a time trial leave nothing behind: no dust, no dirt of the wheels, no lumps. wreckreation_race.cpp names them
// before each update of the world and stops their effects. MotorStormRender::worldUpdate goes through the vehicles and calls
// VehicleComponent::UpdateContinualEffects() first for each of them; console_rates.cpp has that function and begins the turn, or, in a build without
// the frame time, motorstorm_ghost_turn in wreckreation_race.cpp.
#pragma once
#include <algorithm>
#include <array>
#include <cstdint>

namespace ghost_effects {

inline std::array<std::uint32_t, 7> numbers{};   // of their vehicles; 0: none
inline bool turn_of_ghost = false;               // worldUpdate is at a ghost
inline int stopped = 0;                          // more than 0: ParticleEffects::Generate makes nothing

class Quiet {
public:
    explicit Quiet(bool on) : on_(on) { stopped += on_; }
    ~Quiet() { stopped -= on_; }
    Quiet(const Quiet&) = delete;
    Quiet& operator=(const Quiet&) = delete;

private:
    bool on_;
};

inline bool begin_turn(std::uint32_t number) {
    return turn_of_ghost = number && std::find(numbers.begin(), numbers.end(), number) != numbers.end();
}

}  // namespace ghost_effects
