// The way of a camera along its path (the flight over the track before a race).
#pragma once
#include <algorithm>
#include <cmath>
#include <cstdint>

namespace camera_path {
// CameraSystem::Update 0x217168 adds 1 to the place on the path in each call and
// has no time in it: 30 places per second on the console, 150 at 150 frames per
// second. The game blends between two places, so a part of a place is valid.
class Clock {
public:
    // The place to draw. `place` is the one that the game wrote. `frames` is the
    // step of this frame in frames of the console, the same even step that moves
    // the vehicles. When it is 0 the race stands still, and the time of the call,
    // `seconds`, counts. Only a step of exactly 1 is changed: the first place of a
    // path and a camera at rest stay. A step is never longer than that of the
    // game: after a pause or a load the camera does not jump.
    float place(std::uint32_t locator, float place, double frames, double seconds) {
        Entry& entry = find(locator);
        if (entry.locator == locator && place == entry.last + 1.0f)
            place = entry.last + static_cast<float>(
                std::clamp(frames > 0 ? frames : (seconds - entry.seconds) * placesPerSecond, 0.0, 1.0));
        entry = {locator, place, seconds};
        return place;
    }

private:
    static constexpr double placesPerSecond = 30.0;
    struct Entry { std::uint32_t locator = 0; float last = 0; double seconds = 0; };
    // The camera system has two: the place of the camera and the place it looks at.
    Entry entries[2];
    unsigned next = 0;
    Entry& find(std::uint32_t locator) {
        for (Entry& entry : entries) if (entry.locator == locator) return entry;
        return entries[next++ % 2];
    }
};
} // namespace camera_path
