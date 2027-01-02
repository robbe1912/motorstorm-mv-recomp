// PC OPTIONS and QUIT TO DESKTOP in the main menu, behind SETUP (MS_PC_OPTIONS, src/pc_options.h).
//
// The main menu of the game is one row of words, evo::HorizontalSlideMenu. The
// game fills it from text each time it enters the state MainMenuState. This
// file adds two words. The accept button on the first one fills the row with
// the options instead, and the accept button on an option takes its next value.
// The second one fills the row with a question, NO and YES. The row starts on NO,
// and nobody can choose the question itself. YES closes the window. A button that was down when
// the question opened does nothing in it. The back button brings the words
// of the game back. The state of the game stays
// MainMenuState all the time: MenuState::HandleEvent gives its answer to the
// state machine, and "nothing" (0x30) starts no transition.
//
// WRECKREATION (MS_WRECKREATION, src/wreckreation.h) is a word behind the first one. The accept
// button on it sends the event of a mode that the game still has but never shows.
#include "guest_call.h"
#include "menu_travel.h"
#include "wreckreation_menu.h"
#include "../pc_options.h"
#include "../wreckreation.h"

#include <algorithm>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <string>
#include <vector>

void game_original_main_menu_entry(ppu_context*);      // MainMenuState::EntryAction
void game_original_main_menu_exit(ppu_context*);       // MainMenuState::ExitAction
void game_original_main_menu_update(ppu_context*);     // MainMenuState::Update
void game_original_menu_handle_event(ppu_context*);    // MenuState::HandleEvent, all menus
void game_original_main_menu_accept(ppu_context*);   // MainMenuState::onAccept: looks up the event of the chosen word
void func_0047C518(ppu_context*);   // GUIAudio::PlaySound(GUISound)
void func_005354CC(ppu_context*);   // MenuState::Update
void func_0058F9DC(ppu_context*);   // HorizontalSlideMenu::setSelection(int)
void func_00591D0C(ppu_context*);   // HorizontalSlideMenu::addMenuItemTooltip(int, const char*)
void func_00593D98(ppu_context*);   // HorizontalSlideMenu::resetMenuItems()
void func_00594000(ppu_context*);   // HorizontalSlideMenu::addMenuItem(const char*)
void func_00596958(ppu_context*);   // HorizontalSlideMenu::appear()
void func_005978B0(ppu_context*);   // HorizontalSlideMenu::setMenuItemText(int, const char*)

namespace {

using guest::call;
using guest::load;
using guest::store;

constexpr std::uint32_t kGuiAudio = 0x10138D10;                      // g_pGUIAudio
constexpr std::uint32_t kClient = 0x10138E00, kDown = 0x188;         // g_pClientHandler; its buttons that are down
constexpr std::uint32_t kChoosing = 0xF040;                          // of them: the four directions and the accept button
constexpr std::uint32_t kMenu = 0x44, kChoice = 0x70, kNoChoice = 0xFFFFFFFFu;   // MenuState: the row; calls until a choice acts
constexpr std::uint32_t kItems = 0x50, kItemsEnd = 0x54, kSelection = 0x60;   // the row: vector of items, the selected one
constexpr std::uint32_t kItemBytes = 0x4C, kItemHelp = 0x1C, kItemFlags = 0x40, kItemFlagBytes = 3;   // an item: two std::string first
constexpr std::uint32_t kItemUsable = 0x42;                          // the last of these bytes
constexpr int kWreckreation = 1, kOnline = 1;                        // the place of our word; that of ONLINE in the row of the game
enum Event { kRight = 0, kAccept = 4, kBack = 8, kWreckreationMode = 0x22, kNothing = 0x30, kLeft = 0x3F };
enum Sound { kSoundAccept = 1, kSoundBack = 2 };
enum Page { kGame, kOptions, kQuestion };                            // what the row shows
const char* const kQuestionWords[] = {"QUIT TO DESKTOP?", "NO", "YES"};
constexpr int kNo = 1, kYes = 2;

struct Word {
    std::string text, help;
    std::uint8_t flags[kItemFlagBytes];   // highlighted, and whether it can be chosen
};
struct {
    std::uint32_t state;        // the MainMenuState while the game is in it
    int game;                   // words that the game puts into its row
    int options, quit;          // our words behind them
    std::vector<Word> words;    // its row while a page of ours is open
    Page open;
    bool released;              // the pad was let go since the page opened
} page;

int items(std::uint32_t menu) { return static_cast<int>((load(menu + kItemsEnd) - load(menu + kItems)) / kItemBytes); }
std::uint32_t item(std::uint32_t menu, int index) { return load(menu + kItems) + index * kItemBytes; }

void play(const ppu_context* context, Sound sound) {
    if (const std::uint32_t audio = load(kGuiAudio)) call(context, func_0047C518, {audio, sound});
}
std::string option_text(int option) {
    char out[64];
    pc_options::text(option, out, sizeof out);
    return out;
}

Word word(std::uint32_t item) {
    Word w{guest::string(item), guest::string(item + kItemHelp), {}};
    std::memcpy(w.flags, vm_base + item + kItemFlags, sizeof w.flags);
    return w;
}
std::vector<Word> words(std::uint32_t menu) {
    std::vector<Word> out;
    for (int i = 0; i < items(menu); ++i) out.push_back(word(item(menu, i)));
    return out;
}
void show(const ppu_context* context, std::uint32_t menu, int selection) {
    call(context, func_0058F9DC, {menu, selection});
    call(context, func_00596958, {menu});
}
void fill(const ppu_context* context, std::uint32_t menu, const std::vector<Word>& words, int selection) {
    call(context, func_00593D98, {menu});
    for (const Word& w : words) {
        call(context, func_00594000, {menu, w.text.c_str()});
        if (!w.help.empty()) call(context, func_00591D0C, {menu, items(menu) - 1, w.help.c_str()});
        std::memcpy(vm_base + load(menu + kItemsEnd) - kItemBytes + kItemFlags, w.flags, sizeof w.flags);
    }
    show(context, menu, selection);
}
void open(const ppu_context* context, std::uint32_t menu, Page which) {
    page.words = words(menu);
    call(context, func_00593D98, {menu});
    if (which == kOptions) {
        for (int i = 0; i < pc_options::count(); ++i) call(context, func_00594000, {menu, option_text(i).c_str()});
    } else {
        for (const char* text : kQuestionWords) call(context, func_00594000, {menu, text});
    }
    show(context, menu, which == kOptions ? 0 : kNo);
    page.open = which;
    page.released = false;
}
void close(const ppu_context* context, std::uint32_t menu) {
    fill(context, menu, page.words, page.open == kOptions ? page.options : page.quit);
    page.open = kGame;
}

// The number of a word in the row that the game knows: there, our words are missing.
int in_game(int selection) {
    if (wreckreation::enabled() && selection > kWreckreation) --selection;
    return page.game ? std::min(selection, page.game - 1) : selection;
}
// The row counts with our words, and the game looks for the event of a choice in its own list.
struct Counted {
    Counted(std::uint32_t menu, int selection) : place(menu + kSelection), selection(selection) {
        store(place, static_cast<std::uint32_t>(in_game(selection)));
    }
    ~Counted() { store(place, static_cast<std::uint32_t>(selection)); }
    std::uint32_t place;
    int selection;
};

}  // namespace

void motorstorm_main_menu_entry(ppu_context* context) {
    const std::uint32_t state = static_cast<std::uint32_t>(context->gpr[3]);
    const std::uint32_t old = load(state + kMenu);   // the row stays from one visit to the next, and so does the chosen word
    const int selection = old ? static_cast<int>(load(old + kSelection)) : 0;
    if (old) store(old + kSelection, static_cast<std::uint32_t>(in_game(selection)));   // the game places the row before our words are in it
    game_original_main_menu_entry(context);
    if (!pc_options::enabled() && !wreckreation::enabled()) return;
    guest::complete_calls(context);
    const std::uint32_t menu = load(state + kMenu);
    page.state = state;
    page.game = items(menu);
    page.open = kGame;
    std::fprintf(stderr, "[menu] the main menu opens\n");   // a test run that sees no picture waits for this
    if (wreckreation::enabled()) {
        wreckreation_back_in_menu(context);
        std::vector<Word> row = words(menu);
        row.insert(row.begin() + kWreckreation, {"WRECKREATION", "", {0, 0, 1}});
        fill(context, menu, row, selection);
    }
    page.options = page.quit = -1;
    if (!pc_options::enabled()) return;
    page.options = items(menu);
    page.quit = page.options + 1;
    call(context, func_00594000, {menu, "PC OPTIONS"});
    call(context, func_00594000, {menu, "QUIT TO DESKTOP"});
    if (old) show(context, menu, selection);
}

void motorstorm_main_menu_exit(ppu_context* context) {
    page.state = 0;
    page.open = kGame;
    game_original_main_menu_exit(context);
}

// The update of the main menu switches its second word (ONLINE) on and off in each frame.
void motorstorm_main_menu_update(ppu_context* context) {
    const std::uint32_t state = static_cast<std::uint32_t>(context->gpr[3]);
    if (page.open && page.state == state) {
        const std::uint32_t client = load(kClient);
        if (!client || !(load(client + kDown) & kChoosing)) page.released = true;
        func_005354CC(context);
        return;
    }
    game_original_main_menu_update(context);
    if (!wreckreation::enabled() || page.state != state) return;
    guest::complete_calls(context);
    const std::uint32_t menu = load(state + kMenu);   // our word stands where the game looks for ONLINE
    vm_base[item(menu, kOnline + 1) + kItemUsable] = vm_base[item(menu, kOnline) + kItemUsable];
    vm_base[item(menu, kWreckreation) + kItemUsable] = 1;
}

// The first accept: the game looks up the event of the word in its own list, as the choice itself does later.
void motorstorm_main_menu_accept(ppu_context* context) {
    const std::uint32_t state = static_cast<std::uint32_t>(context->gpr[3]);
    if (!page.state || state != page.state) {
        game_original_main_menu_accept(context);
        return;
    }
    const std::uint32_t menu = load(state + kMenu);
    const int selected = static_cast<int>(load(menu + kSelection));
    if (wreckreation::enabled() && selected == kWreckreation) return;   // the list has no event for it
    const Counted counted(menu, selected);
    game_original_main_menu_accept(context);
    guest::complete_calls(context);
}

void motorstorm_menu_handle_event(ppu_context* context) {
    const std::uint32_t state = static_cast<std::uint32_t>(context->gpr[3]);
    const std::uint32_t event = static_cast<std::uint32_t>(context->gpr[4]);
    if (!page.state || state != page.state) {
        game_original_menu_handle_event(context);
        return;
    }
    const std::uint32_t menu = load(state + kMenu);
    const int selected = static_cast<int>(load(menu + kSelection));
    if (load(state + kChoice) != kNoChoice) {   // a choice of the game waits for its moment
        const Counted counted(menu, selected);
        game_original_menu_handle_event(context);
        guest::complete_calls(context);
        if (wreckreation::enabled() && selected == kWreckreation && load(state + kChoice) == kNoChoice) {
            wreckreation_leave_menu();
            context->gpr[3] = kWreckreationMode;
        }
        return;
    }
    if (!page.open) {
        if (event != kAccept || (selected != page.options && selected != page.quit)) {
            game_original_menu_handle_event(context);
            return;
        }
        play(context, kSoundAccept);
        open(context, menu, selected == page.options ? kOptions : kQuestion);
    } else if (page.open == kQuestion && !page.released && event != kBack) {
        // The press that opened the question, or a direction held since before it, chooses nothing here.
    } else if (event == kRight || event == kLeft) {
        // The question is only read, so its row ends at NO: the game draws a word that is switched off too dark.
        const bool at_end = page.open == kQuestion && selected == (event == kLeft ? kNo : kYes);
        if (!at_end || menu_travel::turns()) {
            if (at_end) context->gpr[4] = event == kLeft ? kRight : kLeft;
            game_original_menu_handle_event(context);
            return;
        }
    } else if (event == kAccept && page.open == kQuestion && selected == kYes) {
        play(context, kSoundAccept);
        pc_options::quit();
    } else if (event == kBack || (event == kAccept && page.open == kQuestion)) {
        play(context, kSoundBack);
        close(context, menu);
    } else if (event == kAccept && selected >= 0 && selected < pc_options::count()) {
        play(context, kSoundAccept);
        pc_options::next(selected);
        call(context, func_005978B0, {menu, selected, option_text(selected).c_str()});
    }
    context->gpr[3] = kNothing;   // the clock that starts the demo waits while a page of ours is open
}
