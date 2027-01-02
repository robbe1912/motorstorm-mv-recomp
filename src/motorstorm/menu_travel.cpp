// Quicker ways through the menus (MS_MENU_TRAVEL=1).
//
// The game makes at most one event for its menus out of the pad in each frame. ClientHandler::updateInput notes the button
// that was just pressed, and getGuiEvent gives the event for it. A direction that stays pressed gives one event and no
// more. Here it gives its event again after a moment, as a key does, so a long row of words or values passes by itself.
//
// Most menus are a row of words, HorizontalSlideMenu, and the row stops at its last word. A new press goes on at the
// other end now. A direction that stays pressed still stops at the end. Both copies of the row in the game (evo, and dlc
// for the pages of the later modes) look for the next word that can be chosen, from the chosen one on. So the way around
// is the same search, with a place in front of the first word or behind the last one as the chosen one.
//
// The two rows of the loudness in SETUP are a scale. They keep their ends.
#include "guest_call.h"
#include "menu_travel.h"
#include "options_pages.h"

#include <chrono>
#include <cstdlib>
#include <cstring>

#ifdef MENU_TRAVEL_CHECK
struct Clock {   // the check sets the time
    using duration = std::chrono::milliseconds;
    using time_point = std::chrono::time_point<Clock, duration>;
    static time_point now();
};
#endif
void game_original_gui_event(ppu_context*);        // ClientHandler::getGuiEvent()
void game_original_row_right(ppu_context*);        // evo::HorizontalSlideMenu::right(): 1 if there was a word
void game_original_row_left(ppu_context*);         // evo::HorizontalSlideMenu::left()
void game_original_page_row_input(ppu_context*);   // dlc::HorizontalSlideMenu::handleInput(Event): 1 if the row used it
void game_original_setup_event(ppu_context*);      // ToolboxState::HandleEvent(Event): the menus of SETUP

namespace {

using guest::load;
using guest::store;
#ifndef MENU_TRAVEL_CHECK
using Clock = std::chrono::steady_clock;
#endif

constexpr std::uint32_t kPressed = 0x17C, kDown = 0x188;   // ClientHandler: the number of the new button; in the lower half a bit for each one that is down
constexpr struct { std::uint32_t number, bit; } kDirections[] = {{3, 0x1000}, {4, 0x4000}, {5, 0x8000}, {6, 0x2000}};
constexpr std::chrono::milliseconds kFirst{400}, kNext{120}, kGap{500};
constexpr std::uint32_t kRepeated = 0x80000000;   // in kPressed behind a repeated event. The next frame of the pad writes over it

enum Event { kRight = 0, kLeft = 0x3F };
struct Row { std::uint32_t words, chosen; };   // where a row has its vector of words and the number of the chosen one
constexpr Row kRow{0x50, 0x60}, kPageRow{0x5C, 0x6C};
constexpr std::uint32_t kWordBytes = 0x4C, kUsable = 0x42, kClosed = 0x9E;                // a word; its byte "can be chosen"; a byte of the row in evo: it takes no step
constexpr std::uint32_t kSetupRow = 0x78, kSetupWaits = 0x84, kNoWait = 0xFFFFFFFF;       // ToolboxState: its row; frames until a choice acts
constexpr std::uint32_t kMusicVolume = 0x10066878, kSoundVolume = 0x100668C8;             // the virtual functions of the two states

std::uint32_t direction;   // the one that stays pressed, or 0
bool again;                // the event of this frame is a repeated one

std::uint32_t bit(std::uint32_t number) {
    for (const auto& d : kDirections) if (d.number == number) return d.bit;
    return 0;
}

void repeat(std::uint32_t handler) {
    static Clock::time_point next, asked;
    const std::uint32_t pressed = load(handler + kPressed);
    const Clock::time_point now = Clock::now(), before = asked;
    asked = now;
    if (direction && pressed == (direction | kRepeated)) {   // the game asks twice in some frames
        store(handler + kPressed, direction);
        return;
    }
    again = false;
    if (pressed) {
        direction = bit(pressed) ? pressed : 0;
        next = now + kFirst;
    } else if (!(load(handler + kDown) & bit(direction))) {
        direction = 0;
    } else if (now - before > kGap) {
        next = now + kFirst;   // no menu asked for a while (a race loads): as after a press
    } else if (now >= next) {
        next = now + kNext;   // one event after a long frame, not all that are missing
        again = true;
        store(handler + kPressed, direction);
    }
}

std::uint32_t words(std::uint32_t menu, const Row& row) { return (load(menu + row.words + 4) - load(menu + row.words)) / kWordBytes; }
std::uint32_t other_end(std::uint32_t menu, const Row& row, bool right) { return right ? 0xFFFFFFFF : words(menu, row); }

// Whether the search from the other end finds a word before it comes to the chosen one. The game starts a slide also to the
// word that is chosen already, so the search must not get there.
bool other_word(std::uint32_t menu, const Row& row, bool right) {
    const std::uint32_t first = load(menu + row.words), count = words(menu, row), chosen = load(menu + row.chosen);
    for (std::uint32_t i = 0; i < count; ++i) {
        const std::uint32_t word = right ? i : count - 1 - i;
        if (word == chosen) return false;
        if (vm_base[first + word * kWordBytes + kUsable]) return true;
    }
    return false;
}

// The step of a row. If there is no word on this side, once more from the other end.
void step(ppu_context* context, const Row& row, bool right, void (*original)(ppu_context*)) {
    if (!menu_travel::turns()) {
        original(context);
        return;
    }
    const ppu_context before = *context;
    const std::uint32_t menu = static_cast<std::uint32_t>(context->gpr[3]), chosen = load(menu + row.chosen);
    original(context);
    guest::complete_calls(context);
    if (static_cast<std::uint32_t>(context->gpr[3]) || !other_word(menu, row, right)) return;
    store(menu + row.chosen, other_end(menu, row, right));
    *context = before;
    original(context);
    guest::complete_calls(context);
    if (static_cast<std::uint32_t>(context->gpr[3])) return;
    store(menu + row.chosen, chosen);   // the row takes no step
}

// SETUP asks its row first whether there is a word on this side, and then does nothing. So the turn begins here. Its handler
// plays a sound and applies the value without another question, so there must be a word to go to.
void setup_step(ppu_context* context) {
    const std::uint32_t state = static_cast<std::uint32_t>(context->gpr[3]), event = static_cast<std::uint32_t>(context->gpr[4]);
    const std::uint32_t menu = load(state + kSetupRow), type = load(state);
    const bool right = event == kRight;
    if (!menu_travel::turns() || (!right && event != kLeft) || !menu || load(state + kSetupWaits) != kNoWait || type == kMusicVolume || type == kSoundVolume ||
        vm_base[menu + kClosed]) {
        game_original_setup_event(context);
        return;
    }
    const std::uint32_t chosen = load(menu + kRow.chosen), end = other_end(menu, kRow, right);
    if (chosen != (right ? words(menu, kRow) - 1 : 0) || !other_word(menu, kRow, right)) {
        game_original_setup_event(context);
        return;
    }
    store(menu + kRow.chosen, end);
    game_original_setup_event(context);
    guest::complete_calls(context);
    if (load(menu + kRow.chosen) == end) store(menu + kRow.chosen, chosen);
}

}  // namespace

namespace menu_travel {

bool enabled() {
    static const bool on = [] {
        const char* const text = std::getenv("MS_MENU_TRAVEL");
        return text && !std::strcmp(text, "1");
    }();
    return on;
}
bool held() { return again; }
bool turns() { return enabled() && !again; }

}  // namespace menu_travel

void motorstorm_gui_event(ppu_context* context) {
    if (!menu_travel::enabled()) {
        game_original_gui_event(context);
        return;
    }
    const std::uint32_t handler = static_cast<std::uint32_t>(context->gpr[3]);
    repeat(handler);
    game_original_gui_event(context);
    guest::complete_calls(context);
    if (again) store(handler + kPressed, direction | kRepeated);
}

void motorstorm_row_right(ppu_context* context) { step(context, kRow, true, game_original_row_right); }
void motorstorm_row_left(ppu_context* context) { step(context, kRow, false, game_original_row_left); }

void motorstorm_page_row_input(ppu_context* context) {
    const std::uint32_t event = static_cast<std::uint32_t>(context->gpr[4]);
    if (event == kRight || event == kLeft) step(context, kPageRow, event == kRight, game_original_page_row_input);
    else game_original_page_row_input(context);
}

void motorstorm_setup_event(ppu_context* context) {
    if (!options_pages_event(context, setup_step)) setup_step(context);
}
