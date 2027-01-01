// PC OPTIONS in the main menu, behind SETUP (MS_PC_OPTIONS, src/pc_options.h).
//
// The main menu of the game is one row of words, evo::HorizontalSlideMenu. The
// game fills it from text each time it enters the state MainMenuState. This
// file adds one word. The accept button on it fills the row with the options
// instead, the accept button on an option takes its next value, and the back
// button brings the words of the game back. The state of the game stays
// MainMenuState all the time: MenuState::HandleEvent gives its answer to the
// state machine, and "nothing" (0x30) starts no transition.
#include "ppu_recomp.h"
#include "../pc_options.h"

#include <cstdint>
#include <cstring>
#include <string>
#include <vector>

extern "C" thread_local void (*g_trampoline_fn)(void*);
extern "C" uint8_t* vm_base;

void game_original_main_menu_entry(ppu_context*);      // MainMenuState::EntryAction
void game_original_main_menu_exit(ppu_context*);       // MainMenuState::ExitAction
void game_original_main_menu_update(ppu_context*);     // MainMenuState::Update
void game_original_menu_handle_event(ppu_context*);    // MenuState::HandleEvent, all menus
void func_0047C518(ppu_context*);   // GUIAudio::PlaySound(GUISound)
void func_005354CC(ppu_context*);   // MenuState::Update
void func_0058F9DC(ppu_context*);   // HorizontalSlideMenu::setSelection(int)
void func_00591D0C(ppu_context*);   // HorizontalSlideMenu::addMenuItemTooltip(int, const char*)
void func_00593D98(ppu_context*);   // HorizontalSlideMenu::resetMenuItems()
void func_00594000(ppu_context*);   // HorizontalSlideMenu::addMenuItem(const char*)
void func_00596958(ppu_context*);   // HorizontalSlideMenu::appear()
void func_005978B0(ppu_context*);   // HorizontalSlideMenu::setMenuItemText(int, const char*)

namespace {

constexpr std::uint32_t kGuiAudio = 0x10138D10;                      // g_pGUIAudio
constexpr std::uint32_t kMenu = 0x44, kChoice = 0x70;                // MenuState: the row; calls until a choice acts, -1: none
constexpr std::uint32_t kItems = 0x50, kItemsEnd = 0x54, kSelection = 0x60;   // the row: vector of items, the selected one
constexpr std::uint32_t kItemBytes = 0x4C, kItemHelp = 0x1C, kItemFlags = 0x40, kItemFlagBytes = 3;   // an item: two std::string first
constexpr std::uint32_t kTextInside = 0x4, kTextLength = 0x14, kTextRoom = 0x18;
constexpr std::uint32_t kFrame = 0x200, kFrameText = 0x100;          // our stack frame, and the text in it
enum Event { kRight = 0, kAccept = 4, kBack = 8, kNothing = 0x30, kLeft = 0x3F };
enum Sound { kSoundAccept = 1, kSoundBack = 2 };

struct Word {
    std::string text, help;
    std::uint8_t flags[kItemFlagBytes];   // highlighted, and whether it can be chosen
};
struct {
    std::uint32_t state;        // the MainMenuState while the game is in it
    int own;                    // our word in its row
    std::vector<Word> words;    // its row while the options are open
    bool open;
} page;

std::uint32_t load(std::uint32_t address) {
    const std::uint8_t* const p = vm_base + address;
    return std::uint32_t(p[0]) << 24 | std::uint32_t(p[1]) << 16 | std::uint32_t(p[2]) << 8 | p[3];
}
void store(std::uint32_t address, std::uint32_t value) {
    for (int i = 0; i < 4; ++i) vm_base[address + i] = static_cast<std::uint8_t>(value >> (24 - 8 * i));
}
int items(std::uint32_t menu) { return static_cast<int>((load(menu + kItemsEnd) - load(menu + kItems)) / kItemBytes); }

void complete_calls(ppu_context* context) {
    while (g_trampoline_fn) {
        const auto next = g_trampoline_fn;
        g_trampoline_fn = nullptr;
        next(context);
    }
}
// Calls a function of the game in a frame of its own below the frame of the caller.
void call(const ppu_context* context, void (*function)(ppu_context*), std::uint32_t object, std::uint32_t argument = 0,
          const char* text = nullptr, int text_register = 4) {
    ppu_context c = *context;
    const std::uint32_t frame = static_cast<std::uint32_t>(context->gpr[1]) - kFrame;
    store(frame, 0);
    store(frame + 4, static_cast<std::uint32_t>(context->gpr[1]));
    c.gpr[1] = frame;
    c.gpr[3] = object;
    c.gpr[4] = argument;
    if (text) {
        std::strncpy(reinterpret_cast<char*>(vm_base + frame + kFrameText), text, kFrame - kFrameText - 1);
        vm_base[frame + kFrame - 1] = 0;
        c.gpr[text_register] = frame + kFrameText;
    }
    function(&c);
    complete_calls(&c);
}
void play(const ppu_context* context, Sound sound) {
    if (const std::uint32_t audio = load(kGuiAudio)) call(context, func_0047C518, audio, sound);
}
std::string option_text(int option) {
    char out[64];
    pc_options::text(option, out, sizeof out);
    return out;
}

std::string text_of(std::uint32_t string) {
    const std::uint32_t at = load(string + kTextRoom) > 15 ? load(string + kTextInside) : string + kTextInside;
    return std::string(reinterpret_cast<const char*>(vm_base + at), load(string + kTextLength));
}
Word word(std::uint32_t item) {
    Word w{text_of(item), text_of(item + kItemHelp), {}};
    std::memcpy(w.flags, vm_base + item + kItemFlags, sizeof w.flags);
    return w;
}
void show(const ppu_context* context, std::uint32_t menu, int selection) {
    call(context, func_0058F9DC, menu, static_cast<std::uint32_t>(selection));
    call(context, func_00596958, menu);
}
void open(const ppu_context* context, std::uint32_t menu) {
    page.words.clear();
    for (int i = 0; i < items(menu); ++i) page.words.push_back(word(load(menu + kItems) + i * kItemBytes));
    call(context, func_00593D98, menu);
    for (int i = 0; i < pc_options::count(); ++i) call(context, func_00594000, menu, 0, option_text(i).c_str());
    show(context, menu, 0);
    page.open = true;
}
void close(const ppu_context* context, std::uint32_t menu) {
    call(context, func_00593D98, menu);
    for (const Word& w : page.words) {
        call(context, func_00594000, menu, 0, w.text.c_str());
        if (!w.help.empty()) call(context, func_00591D0C, menu, static_cast<std::uint32_t>(items(menu) - 1), w.help.c_str(), 5);
        std::memcpy(vm_base + load(menu + kItemsEnd) - kItemBytes + kItemFlags, w.flags, sizeof w.flags);
    }
    show(context, menu, page.own);
    page.open = false;
}

}  // namespace

void motorstorm_main_menu_entry(ppu_context* context) {
    const std::uint32_t state = static_cast<std::uint32_t>(context->gpr[3]);
    game_original_main_menu_entry(context);
    if (!pc_options::enabled()) return;
    complete_calls(context);
    const std::uint32_t menu = load(state + kMenu);
    page.state = state;
    page.own = items(menu);
    page.open = false;
    call(context, func_00594000, menu, 0, "PC OPTIONS");
}

void motorstorm_main_menu_exit(ppu_context* context) {
    page.state = 0;
    page.open = false;
    game_original_main_menu_exit(context);
}

// The update of the main menu switches its second word (ONLINE) on and off in each frame.
void motorstorm_main_menu_update(ppu_context* context) {
    if (page.open && page.state == static_cast<std::uint32_t>(context->gpr[3])) func_005354CC(context);
    else game_original_main_menu_update(context);
}

void motorstorm_menu_handle_event(ppu_context* context) {
    const std::uint32_t state = static_cast<std::uint32_t>(context->gpr[3]);
    const std::uint32_t event = static_cast<std::uint32_t>(context->gpr[4]);
    // A choice of the game that waits for its moment goes on.
    if (!page.state || state != page.state || load(state + kChoice) != 0xFFFFFFFFu) {
        game_original_menu_handle_event(context);
        return;
    }
    const std::uint32_t menu = load(state + kMenu);
    const int selected = static_cast<int>(load(menu + kSelection));
    if (!page.open) {
        if (event != kAccept || selected != page.own) {
            game_original_menu_handle_event(context);
            return;
        }
        play(context, kSoundAccept);
        open(context, menu);
    } else if (event == kRight || event == kLeft) {
        game_original_menu_handle_event(context);
        return;
    } else if (event == kAccept && selected >= 0 && selected < pc_options::count()) {
        play(context, kSoundAccept);
        pc_options::next(selected);
        call(context, func_005978B0, menu, static_cast<std::uint32_t>(selected), option_text(selected).c_str(), 5);
    } else if (event == kBack) {
        play(context, kSoundBack);
        close(context, menu);
    }
    context->gpr[3] = kNothing;   // the clock that starts the demo waits while the options are open
}
