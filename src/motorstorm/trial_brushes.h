// The brushes behind the words of the pause menu of the Time Trial (MS_WRECKREATION).
//
// The disc has none of the pictures that the Time Trial asks for. But the HUD of a race has a yellow and a brown brush for
// each word of the regular pause menu, as parts of its scene, and this HUD is there in the Time Trial too. So these parts
// are shown behind the words of the Time Trial, each moved up or down to its word.
//
// The menu has one word more than the regular one: its third word takes the brush of the first one, which is drawn twice.
//
// SETTINGS (pause_settings.cpp) is one word more in both menus, with the brown brush of the second word in both. So it
// keeps its look wherever the cursor is. In the regular menu that brush is drawn twice, or only behind SETTINGS while the
// second word has the cursor. While the cursor is on SETTINGS itself, it takes the yellow brush of the first word.
#pragma once

#include "guest_call.h"
#include "pause_settings.h"

#include <cmath>
#include <cstdint>
#include <cstdlib>
#include <string>
#include <vector>

namespace trial_brushes {

// OsdSystemComponent, the HUD: its entities are the pictures and the texts of its scene, in that order each.
constexpr std::uint32_t kHud = 0x10138D98, kEntities = 0x664, kEntitiesEnd = 0x668, kEntity = 0x94;
constexpr std::uint32_t kShown = 0xC, kKind = 0x44, kName = 0x64, kObjects = 0x30;
constexpr std::uint32_t kEye = 0x850, kCamera = 0x10138E20;   // g_pCameraSystem: SetGuiCamera looks from there along -z
constexpr float kHalfHeight = 0.28755433f;                    // half the height of the page at a distance of 1: tan(0.28)
constexpr int kPage = 720;

// The words of the regular menu, and the middle of each on a page of 720 lines.
struct Word { const char* name; int y; };
constexpr Word kWords[] = {{"pause_continue", 290}, {"pause_restart", 340}, {"pause_quit", 389}, {"pause_tilt", 439}};
constexpr int kOwn[] = {0, 1, 0, 2, 3, 1};   // whose brush each word of the Time Trial has

struct Line { int y; bool chosen; };
inline std::vector<Line> lines;    // of the menu that was drawn last
inline int age = 2;                // the frames since then
struct Brush { std::uint32_t object; int down; };
inline std::vector<Brush> brushes; // of this frame: the object, and how many lines it goes down

inline void begin() { lines.clear(); }
inline void add(int y, bool chosen) {
    for (Line& line : lines)
        if (std::abs(line.y - y) < 8) { line.chosen = line.chosen || chosen; return; }
    lines.push_back({y, chosen});
}
inline void end() { age = 0; }

// While it lives, the HUD shows the brushes of the menu. The game collects its HUD in this time.
class Shown {
public:
    Shown() {
        brushes.clear();
        if (age >= 2) {
            settings();
            return;
        }
        ++age;
        if (lines.empty()) return;
        pictures([this](std::uint32_t entity, const std::string& name, std::uint32_t object) {
            bool shown = false;
            for (std::size_t i = 0; i < lines.size() && i < sizeof kOwn / sizeof *kOwn; ++i) {
                const Word& word = kWords[kOwn[i]];
                if (name != std::string(word.name) + (lines[i].chosen ? "_highlight" : "_mud")) continue;
                brushes.push_back({object, lines[i].y - word.y});
                shown = true;
            }
            if (shown) lend(entity);
        });
    }
    ~Shown() { for (const std::uint32_t at : lent_) vm_base[at] = 0; }
    Shown(const Shown&) = delete;
    Shown& operator=(const Shown&) = delete;

private:
    template <class Each> static void pictures(Each each) {
        const std::uint32_t hud = guest::load(kHud), scene = hud ? guest::load(hud) : 0;
        if (!scene) return;
        std::uint32_t object = guest::load(scene + kObjects);
        for (std::uint32_t entity = guest::load(hud + kEntities), last = guest::load(hud + kEntitiesEnd); entity != last; entity += kEntity) {
            if (guest::load(entity + kKind)) continue;   // a text
            each(entity, guest::string(entity + kName), guest::load(object));
            object += 4;
        }
    }
    void lend(std::uint32_t entity) {
        if (vm_base[entity + kShown]) return;
        vm_base[entity + kShown] = 1;
        lent_.push_back(entity + kShown);
    }
    void settings() {
        const pause_settings::Word word = pause_settings::word();
        if (word == pause_settings::Word::kAway) return;
        const bool chosen = word == pause_settings::Word::kChosen;
        const Word& spare = kWords[chosen ? 0 : kOwn[5]];
        pictures([&](std::uint32_t entity, const std::string& name, std::uint32_t object) {
            const bool mud = name == std::string(spare.name) + "_mud";
            if (!mud && (!chosen || name != std::string(spare.name) + "_highlight")) return;
            if (mud != chosen) {
                if (mud && vm_base[entity + kShown]) brushes.push_back({object, 0});   // behind its own word too
                brushes.push_back({object, pause_settings::kWordLine - spare.y});
            }
            lend(entity);
        });
    }

    std::vector<std::uint32_t> lent_;
};

// How far up a matrix goes for a brush. world is the matrix that the drawing takes.
inline float up(std::uint32_t world, int down) {
    const std::uint32_t eye = guest::load(kCamera) + kEye + 8, z = world + 0x38;
    const std::uint32_t words[] = {guest::load(eye), guest::load(z)};
    float from, to;
    std::memcpy(&from, &words[0], 4);
    std::memcpy(&to, &words[1], 4);
    return -2.0f * static_cast<float>(down) / kPage * (from - to) * kHalfHeight;
}

}  // namespace trial_brushes
