#pragma once

#include <atomic>
#include <cstdio>
#include <cstdlib>
#include <cstring>

// Where the parts of the race HUD stand in a picture wider than 16:9: HUD in PC OPTIONS, MS_HUD_PLACE at the start.
//   middle  on the 16:9 page in the middle of the picture, as the game places them (default)
//   edges   the boost display at the left edge of the picture; the time, the lap and the position at the right one
namespace hud_place {

inline std::atomic<int> at_edges{-1};   // -1: nobody has chosen yet

inline void choose(const char* text) {
    const bool edges = !std::strcmp(text, "edges");
    if (!edges && std::strcmp(text, "middle")) std::fprintf(stderr, "[hud] MS_HUD_PLACE=%s is not middle or edges: middle\n", text);
    at_edges = edges;
}

inline bool edges() {
    if (at_edges < 0) {
        const char* const text = std::getenv("MS_HUD_PLACE");
        choose(text && *text ? text : "middle");
    }
    return at_edges == 1;
}

// The Time Trial draws flat texts and boxes: its lists at the left and the right side, and in the middle a bar, a menu and a page.
inline thread_local bool flat_at_edges;   // the left half goes to the left edge of the picture, the right half to the right one

class FlatAtEdges {   // until this ends
public:
    explicit FlatAtEdges(bool at_edges) : before_(flat_at_edges) { flat_at_edges = at_edges; }
    ~FlatAtEdges() { flat_at_edges = before_; }
    FlatAtEdges(const FlatAtEdges&) = delete;
    FlatAtEdges& operator=(const FlatAtEdges&) = delete;

private:
    bool before_;
};

}  // namespace hud_place
