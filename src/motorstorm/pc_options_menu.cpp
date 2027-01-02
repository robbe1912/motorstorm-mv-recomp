// SETTINGS and QUIT GAME in the main menu (MS_PC_OPTIONS, src/pc_options.h).
//
// The main menu of the game is one row of words, evo::HorizontalSlideMenu. The
// game fills it from text each time it enters the state MainMenuState. This
// file puts the words into another order: SETUP is called SETTINGS (options_pages.cpp)
// and stands in front of EXTRAS, and QUIT GAME is the last word. The accept button
// on it fills the row with a question, NO and YES. The row starts on NO, and nobody
// can choose the question itself. YES closes the window. A button that was down when the
// question opened does nothing in it. The back button brings the words of the game
// back. The state of the game stays MainMenuState all the time: MenuState::HandleEvent
// gives its answer to the state machine, and "nothing" (0x30) starts no transition.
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
void game_original_race_made(ppu_context*);            // GAMEFLOWMANAGER::GAMEFLOWMANAGER(), at the end of the load of a race
void game_original_race_gone(ppu_context*);            // its destructor
void game_original_menu_handle_event(ppu_context*);    // MenuState::HandleEvent, all menus
void game_original_main_menu_accept(ppu_context*);   // MainMenuState::onAccept: looks up the event of the chosen word
void func_0047C518(ppu_context*);   // GUIAudio::PlaySound(GUISound)
void func_005354CC(ppu_context*);   // MenuState::Update
void func_0058F9DC(ppu_context*);   // HorizontalSlideMenu::setSelection(int)
void func_00591D0C(ppu_context*);   // HorizontalSlideMenu::addMenuItemTooltip(int, const char*)
void func_00593D98(ppu_context*);   // HorizontalSlideMenu::resetMenuItems()
void func_00594000(ppu_context*);   // HorizontalSlideMenu::addMenuItem(const char*)
void func_00596958(ppu_context*);   // HorizontalSlideMenu::appear()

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
constexpr int kExtras = 2, kSetup = 3, kGameWords = 4;               // the row of the game: PLAY, ONLINE, EXTRAS, SETUP
enum Page { kGame, kQuestion };                                      // what the row shows
const char* const kQuestionWords[] = {"QUIT GAME?", "NO", "YES"};
constexpr int kNo = 1, kYes = 2;

struct Word {
    std::string text, help;
    std::uint8_t flags[kItemFlagBytes];   // highlighted, and whether it can be chosen
};
struct {
    std::uint32_t state;        // the MainMenuState while the game is in it
    std::vector<int> game;      // for each word of the row its number in the row of the game
    int quit;                   // our last word, or -1
    std::vector<Word> words;    // its row while a page of ours is open
    Page open;
    bool released;              // the pad was let go since the page opened
} page;

int items(std::uint32_t menu) { return static_cast<int>((load(menu + kItemsEnd) - load(menu + kItems)) / kItemBytes); }
std::uint32_t item(std::uint32_t menu, int index) { return load(menu + kItems) + index * kItemBytes; }

void play(const ppu_context* context, Sound sound) {
    if (const std::uint32_t audio = load(kGuiAudio)) call(context, func_0047C518, {audio, sound});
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
void ask(const ppu_context* context, std::uint32_t menu) {
    page.words = words(menu);
    call(context, func_00593D98, {menu});
    for (const char* text : kQuestionWords) call(context, func_00594000, {menu, text});
    show(context, menu, kNo);
    page.open = kQuestion;
    page.released = false;
}
void close(const ppu_context* context, std::uint32_t menu) {
    fill(context, menu, page.words, page.quit);
    page.open = kGame;
}

// The number of a word in the row that the game knows: there, our words are missing.
int in_game(int selection) {
    return selection >= 0 && selection < static_cast<int>(page.game.size()) ? page.game[selection] : selection;
}
// The row with our words, out of the one that the game made.
std::vector<Word> arranged(const std::vector<Word>& game) {
    std::vector<Word> row = game;
    page.game.clear();
    for (int i = 0; i < static_cast<int>(game.size()); ++i) page.game.push_back(i);
    if (pc_options::enabled() && game.size() == kGameWords) {
        std::swap(row[kExtras], row[kSetup]);
        std::swap(page.game[kExtras], page.game[kSetup]);
        row[kExtras].text = "SETTINGS";
    }
    if (wreckreation::enabled()) {   // for the game it is ONLINE, until its choice acts
        row.insert(row.begin() + kWreckreation, {"WRECKREATION", "", {0, 0, 1}});
        page.game.insert(page.game.begin() + kWreckreation, kOnline);
    }
    page.quit = pc_options::enabled() ? static_cast<int>(row.size()) : -1;
    if (pc_options::enabled()) {
        row.push_back({"QUIT GAME", "", {0, 0, 1}});
        page.game.push_back(static_cast<int>(game.size()) - 1);
    }
    return row;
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
    page.open = kGame;
    std::fprintf(stderr, "[menu] the main menu opens\n");   // a test run that sees no picture waits for this
    if (wreckreation::enabled()) wreckreation_back_in_menu(context);
    fill(context, menu, arranged(words(menu)), selection);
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
        if (event != kAccept || selected != page.quit) {
            game_original_menu_handle_event(context);
            return;
        }
        play(context, kSoundAccept);
        ask(context, menu);
    } else if (!page.released && event != kBack) {
        // The press that opened the question, or a direction held since before it, chooses nothing here.
    } else if (event == kRight || event == kLeft) {
        // The question is only read, so its row ends at NO: the game draws a word that is switched off too dark.
        const bool at_end = selected == (event == kLeft ? kNo : kYes);
        if (!at_end || menu_travel::turns()) {
            if (at_end) context->gpr[4] = event == kLeft ? kRight : kLeft;
            game_original_menu_handle_event(context);
            return;
        }
    } else if (event == kAccept && selected == kYes) {
        play(context, kSoundAccept);
        pc_options::quit();
    } else if (event == kBack || event == kAccept) {
        play(context, kSoundBack);
        close(context, menu);
    }
    context->gpr[3] = kNothing;   // the clock that starts the demo waits while a page of ours is open
}

void motorstorm_race_made(ppu_context* context) {
    pc_options::set_race(true);
    game_original_race_made(context);
}
void motorstorm_race_gone(ppu_context* context) {
    pc_options::set_race(false);
    game_original_race_gone(context);
}
