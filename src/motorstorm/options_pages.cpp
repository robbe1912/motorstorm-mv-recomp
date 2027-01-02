// SETTINGS in the main menu: PICTURE, AUDIO and CONTROLS (MS_PC_OPTIONS, src/pc_options.h).
//
// SETTINGS is the SETUP of the game with other words. SETUP is a stack of rows, one above the other. Each row belongs to
// a state, ToolboxState, and the row of the page before it stays below, with all its words dark but the chosen one. The
// game fills a row in setupMenu(), and HandleEvent() gives the event of the chosen word to the state machine.
//
// The first page gets the word PICTURE, and the pages AUDIO and CONTROLS get the options of the PC version next to their
// own words. The game has no states for these. So their rows are made here, by the same functions of the game. The game
// keeps one row for each name of a group and draws the group of a state in ToolboxState::Render. So each row of ours has
// a group of its own, and it is drawn and removed right after the row of its state.
#include "guest_call.h"
#include "options_pages.h"
#include "../pc_options.h"

#include <cstdint>
#include <cstdio>
#include <cstring>
#include <string>
#include <vector>

void game_original_setup_page(ppu_context*);      // ToolboxMenuState::setupMenu(): the first page
void game_original_setup_audio(ppu_context*);     // AudioMenuState::setupMenu()
void game_original_setup_controls(ppu_context*);  // ControllerOptionsMenuState::setupMenu()
void game_original_setup_render(ppu_context*);    // ToolboxState::Render(RenderCallbackInfo&)
void game_original_setup_end(ppu_context*);       // ToolboxState::UnInitialise(RenderCallbackInfo&)
void func_0047C518(ppu_context*);   // GUIAudio::PlaySound(GUISound)
void func_00543418(ppu_context*);   // ToolboxState::getMenu(): makes the row if there is none
void func_0054E578(ppu_context*);   // ToolboxState::setMenuLevel(int): the height of its row
void func_0057D340(ppu_context*);   // GuiWidgetManager::unInitialiseWidgets(const std::string& group)
void func_0057D50C(ppu_context*);   // GuiWidgetManager::processWidgets(const std::string&)
void func_00580FEC(ppu_context*);   // GuiWidgetManager::renderWidgets(const std::string&)
void func_005816DC(ppu_context*);   // GuiWidgetManager::removeWidgetGroup(const std::string&)
void func_0058F95C(ppu_context*);   // HorizontalSlideMenu::setState(State)
void func_0058F9DC(ppu_context*);   // HorizontalSlideMenu::setSelection(int)
void func_00590220(ppu_context*);   // HorizontalSlideMenu::disapear()
void func_005903D4(ppu_context*);   // HorizontalSlideMenu::highlight(int, bool)
void func_00593D98(ppu_context*);   // HorizontalSlideMenu::resetMenuItems()
void func_00594000(ppu_context*);   // HorizontalSlideMenu::addMenuItem(const char*)
void func_00596958(ppu_context*);   // HorizontalSlideMenu::appear()
void func_005978B0(ppu_context*);   // HorizontalSlideMenu::setMenuItemText(int, const char*)

namespace {

using guest::call;
using guest::load;
using guest::store;

constexpr std::uint32_t kGuiAudio = 0x10138D10;                                       // g_pGUIAudio
constexpr std::uint32_t kRow = 0x78, kWaits = 0x84, kNoWait = 0xFFFFFFFF;             // ToolboxState: its row; frames until a choice acts
constexpr std::uint32_t kStateGroup = 0x24;                                           // ToolboxState: std::string, the group of its row
constexpr std::uint32_t kManager = 0x8, kGroup = 0x28;                                // a row: the GuiWidgetManager, its group
constexpr std::uint32_t kStringBytes = 0x1C, kStringText = 0x4, kStringLength = 0x14, kStringRoom = 0x18;
constexpr std::uint32_t kSelection = 0x60;                                            // the row
constexpr std::uint32_t kMiddle = 0x74, kBetween = 0x80;                              // its middle on the screen, the room between two words
enum Event { kRight = 0, kAccept = 4, kBack = 8, kNothing = 0x30, kLeft = 0x3F };
enum Sound { kSoundAccept = 1, kSoundBack = 2 };
enum RowState { kActive = 0, kBelow = 2 };                                            // kBelow: only the chosen word is bright

struct Page {
    std::uint32_t state;        // the state of the game that shows it, or 0
    pc_options::Page options;
    int first, count, level;    // the place of our first word, how many are ours, and the row above the page
};
Page pages[] = {{0, pc_options::kPicture, 0, 1, 1}, {0, pc_options::kAudio, 3, 1, 2}, {0, pc_options::kControls, 0, 2, 2}};
Page& root = pages[0];

struct Own { std::uint32_t state; int level; std::uint32_t row; };
std::vector<Own> made;          // a row stays for its next use, as those of the game do
struct {
    Page* page;                 // the page with rows of ours above it, or null
    std::uint32_t list, values; // the options (PICTURE only) and the values of one; 0: closed
    int option;
} open;

int selection(std::uint32_t row) { return static_cast<int>(load(row + kSelection)); }
void play(const ppu_context* context, Sound sound) {
    if (const std::uint32_t audio = load(kGuiAudio)) call(context, func_0047C518, {audio, sound});
}
void fill(const ppu_context* context, std::uint32_t row, const std::vector<std::string>& words) {
    call(context, func_00593D98, {row});
    for (const std::string& w : words) call(context, func_00594000, {row, w.c_str()});
    call(context, func_0058F9DC, {row, 0});
}

// The functions of a state work on its own row. This lends them another one.
struct Lent {
    Lent(std::uint32_t state, std::uint32_t row) : place(state + kRow), own(load(place)) { store(place, row); }
    ~Lent() { store(place, own); }
    Lent(const Lent&) = delete;
    std::uint32_t place, own;
};

// A short std::string of the game.
void put_string(std::uint32_t address, const std::string& text) {
    std::memset(vm_base + address, 0, kStringBytes);
    std::memcpy(vm_base + address + kStringText, text.data(), text.size());
    store(address + kStringLength, static_cast<std::uint32_t>(text.size()));
    store(address + kStringRoom, 15);
}
// The state makes a row in the group of its name, so it has another name for a moment.
std::uint32_t make_row(const ppu_context* context, std::uint32_t state, int level) {
    char group[16];
    std::snprintf(group, sizeof group, "PC%08X%d", static_cast<unsigned>(state), level);
    std::uint8_t name[kStringBytes];
    std::memcpy(name, vm_base + state + kStateGroup, sizeof name);
    put_string(state + kStateGroup, group);
    call(context, func_00543418, {state});
    std::memcpy(vm_base + state + kStateGroup, name, sizeof name);
    return load(state + kRow);
}

std::uint32_t show(const ppu_context* context, std::uint32_t state, int level, const std::vector<std::string>& words, int chosen, bool mark) {
    std::uint32_t row = 0;
    for (const Own& o : made) if (o.state == state && o.level == level) row = o.row;
    const bool fresh = !row;
    {
        const Lent lent(state, row);
        if (fresh) row = make_row(context, state, level);
        call(context, func_0054E578, {state, level});
    }
    if (fresh) made.push_back({state, level, row});
    fill(context, row, words);
    const std::uint32_t own = load(state + kRow);
    store(row + kMiddle, load(own + kMiddle));
    store(row + kBetween, load(own + kBetween));
    call(context, func_0058F9DC, {row, chosen});
    if (mark) call(context, func_005903D4, {row, chosen, 1});
    call(context, func_0058F95C, {row, kActive});
    call(context, func_00596958, {row});
    return row;
}

std::uint32_t below() { return open.list ? open.list : load(open.page->state + kRow); }   // the row under the values
void show_values(const ppu_context* context, int option) {
    const int level = open.page->level + (open.list ? 1 : 0);
    const std::vector<std::string> words = pc_options::values(open.page->options, option);
    open.option = option;
    open.values = show(context, open.page->state, level, words, pc_options::current(open.page->options, option), true);
    call(context, func_0058F95C, {below(), kBelow});
}
void hide_values(const ppu_context* context) {
    call(context, func_00590220, {open.values});
    call(context, func_0058F95C, {below(), kActive});
    open.values = 0;
    if (!open.list) open.page = nullptr;
}
void show_list(const ppu_context* context) {
    std::vector<std::string> words;
    for (int i = 0; i < pc_options::count(root.options); ++i) words.push_back(pc_options::word(root.options, i));
    open.page = &root;
    open.list = show(context, root.state, root.level, words, 0, false);
    call(context, func_0058F95C, {load(root.state + kRow), kBelow});
}
void hide_list(const ppu_context* context) {
    call(context, func_00590220, {open.list});
    call(context, func_0058F95C, {load(root.state + kRow), kActive});
    open.list = 0;
    open.page = nullptr;
}

void accept(const ppu_context* context) {
    play(context, kSoundAccept);
    if (open.values) {
        pc_options::choose(open.page->options, open.option, selection(open.values));
        hide_values(context);
        return;
    }
    const int option = selection(open.list);
    if (pc_options::two(root.options, option)) {
        pc_options::choose(root.options, option, 1 - pc_options::current(root.options, option));
        call(context, func_005978B0, {open.list, option, pc_options::word(root.options, option).c_str()});
    } else {
        show_values(context, option);
    }
}

void page_filled(ppu_context* context, Page& page, std::uint32_t state) {
    guest::complete_calls(context);
    page.state = state;
    open = {};
}

}  // namespace

bool options_pages_event(ppu_context* context, void (*original)(ppu_context*)) {
    const std::uint32_t state = static_cast<std::uint32_t>(context->gpr[3]), event = static_cast<std::uint32_t>(context->gpr[4]);
    if (!pc_options::enabled()) return false;
    Page* page = nullptr;
    for (Page& p : pages) if (p.state && p.state == state) page = &p;
    if (!page || load(state + kWaits) != kNoWait) return false;

    if (open.page == page) {
        if (event == kRight || event == kLeft) {
            const Lent lent(state, open.values ? open.values : open.list);
            original(context);
            guest::complete_calls(context);
            return true;
        }
        if (event == kAccept) {
            accept(context);
        } else if (event == kBack) {
            play(context, kSoundBack);
            if (open.values) hide_values(context);
            else hide_list(context);
        }
        context->gpr[3] = kNothing;
        return true;
    }

    const std::uint32_t row = load(state + kRow);
    if (event != kAccept || !row) return false;
    const int chosen = selection(row);
    if (chosen < page->first) return false;
    if (chosen >= page->first + page->count) {   // the game counts its words without ours
        store(row + kSelection, static_cast<std::uint32_t>(chosen - page->count));
        original(context);
        guest::complete_calls(context);
        store(row + kSelection, static_cast<std::uint32_t>(chosen));
        return true;
    }
    play(context, kSoundAccept);
    if (page == &root) {
        show_list(context);
    } else {
        open.page = page;
        show_values(context, chosen - page->first);
    }
    context->gpr[3] = kNothing;
    return true;
}

void motorstorm_setup_page(ppu_context* context) {
    const std::uint32_t state = static_cast<std::uint32_t>(context->gpr[3]);
    game_original_setup_page(context);
    if (!pc_options::enabled()) return;
    page_filled(context, root, state);
    fill(context, load(state + kRow), {"PICTURE", "AUDIO", "CONTROLS"});
}
void motorstorm_setup_audio(ppu_context* context) {
    const std::uint32_t state = static_cast<std::uint32_t>(context->gpr[3]);
    game_original_setup_audio(context);
    if (!pc_options::enabled()) return;
    page_filled(context, pages[1], state);
    fill(context, load(state + kRow), {"EFFECTS", "MUSIC", "PLAYLIST", pc_options::word(pc_options::kAudio, 0)});
}
void motorstorm_setup_controls(ppu_context* context) {
    const std::uint32_t state = static_cast<std::uint32_t>(context->gpr[3]);
    game_original_setup_controls(context);
    if (!pc_options::enabled()) return;
    page_filled(context, pages[2], state);
    fill(context, load(state + kRow), {pc_options::word(pc_options::kControls, 0), pc_options::word(pc_options::kControls, 1), "MAPPING",
                                       "INVERT CAMERA CONTROL", "MOTION SENSOR"});
}

void motorstorm_setup_render(ppu_context* context) {
    const std::uint32_t state = static_cast<std::uint32_t>(context->gpr[3]);
    game_original_setup_render(context);
    if (made.empty()) return;
    guest::complete_calls(context);
    for (const Own& o : made) {
        if (o.state != state) continue;
        const std::uint32_t manager = load(o.row + kManager);
        call(context, func_0057D50C, {manager, o.row + kGroup});
        call(context, func_00580FEC, {manager, o.row + kGroup});
    }
}

void motorstorm_setup_end(ppu_context* context) {
    const std::uint32_t state = static_cast<std::uint32_t>(context->gpr[3]);
    game_original_setup_end(context);
    guest::complete_calls(context);
    for (std::size_t i = 0; i < made.size();) {
        if (made[i].state != state) {
            ++i;
            continue;
        }
        const std::uint32_t manager = load(made[i].row + kManager), name = guest::room(context);
        const std::string group = guest::string(made[i].row + kGroup);   // the row goes, and its own string with it
        for (const auto function : {func_0057D340, func_005816DC}) {
            put_string(name, group);
            call(context, function, {manager, name});
        }
        made.erase(made.begin() + static_cast<std::ptrdiff_t>(i));
    }
    for (Page& p : pages) if (p.state == state) p.state = 0;
    if (open.page && !open.page->state) open = {};
}
