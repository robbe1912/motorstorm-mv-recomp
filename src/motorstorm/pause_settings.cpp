// SETTINGS in the pause menu of a race: the options of the PC version without a way back to the main menu (MS_PC_OPTIONS).
//
// The HUD of a race gets each button as a word ("up", "cross", "none") in OsdSystemComponent::onMsgPostScriptEvent, and its
// mode 2 is the pause menu. The Time Trial draws a menu of its own, and the HUD hands it the buttons on. So one place sees
// the buttons of both menus. Below the last word stands SETTINGS, and the cursor goes over it on its way around. While the
// cursor is on it or its page is open, the game gets "none" in place of the button.
//
// The page is drawn here with the 2D renderer of the game. The rows of the main menu (options_pages.cpp) need the states of
// the front end, and a race has none. MAPPING, PLAYLIST and MOTION SENSOR stay in the main menu for the same reason.
#include "pause_settings.h"

#include "guest_call.h"
#include "hud_place.h"
#include "pause_camera.h"
#include "trial_brushes.h"
#include "../pc_options.h"

#include <algorithm>
#include <chrono>
#include <cstdio>
#include <string>
#include <vector>

void motorstorm_pause_event(ppu_context*);
void game_original_osd_script_event(ppu_context*);   // OsdSystemComponent::onMsgPostScriptEvent(std::string)
void game_original_race_render(ppu_context*);   // GAMEFLOWMANAGER::Render(RenderCallbackInfo&)
void func_00365DCC(ppu_context*);   // PlayerOptions::InvertCamera()
void func_00365DD4(ppu_context*);   // PlayerOptions::SetInvertCamera(bool)
void func_00365E30(ppu_context*);   // PlayerOptions::SetVolume(AudioVolumes, float)
void func_00455DC0(ppu_context*);   // ClientHandler::MapButtonToFunction(std::string&): 1 accept, 2 back
void func_0047C518(ppu_context*);   // GUIAudio::PlaySound(GUISound)
void func_008C5458(ppu_context*);   // Common_GUI::SetTextMetrics(float size, float between, float)
void func_008C5490(ppu_context*);   // Common_GUI::ResetTextMetrics()
void func_008C6228(ppu_context*);   // Common_GUI::DrawText(const Rectangle&, const char*, int font, const Colour&, HorizontalAlignment, VerticalAlignment, bool)
void func_008DD388(ppu_context*);   // EVO_GUI::DrawFilledRectangle(const Rectangle&, const Colour&)

namespace {

using guest::call;
using guest::load;
using guest::store;

constexpr std::uint32_t kHud = 0x10138D98, kMode = 0x688, kPaused = 2, kCursor = 0x690;        // OsdSystemComponent
constexpr std::uint32_t kEntities = 0x664, kEntitiesEnd = 0x668, kEntity = 0x94, kShown = 0xC, kGroup = 0x40, kPauseGroup = 0x10;
constexpr std::uint32_t kKind = 0x44, kText = 1, kNode = 0x84;                                 // of an entity that is a text
constexpr std::uint32_t kOverlay = 0x4C, kNodes = 0x6C, kNodeSize = 0x70, kNodeShown = 0x50;   // of its scene: the texts
constexpr std::uint32_t kConfig = 0x10138D48, kRaceKind = 0x10C, kOwnMenu = 1;                 // 1: a mode like the Time Trial draws the menu
constexpr std::uint32_t kGameFlow = 0x10138DA0, kRaceMode = 0x74, kFont = 0x98;                // the font of the Time Trial too
constexpr std::uint32_t kTrialCursor = 0x10139F1C, kGhostList = 0xB0C;
constexpr std::uint32_t kPlayer = 0x10138D08, kVolumes = 0x8;                                  // PlayerOptions: two floats, 0 to 1
constexpr std::uint32_t kButtons = 0x10138E00, kGuiAudio = 0x10138D10;                         // ClientHandler, GUIAudio
constexpr std::uint32_t kStringText = 0x4, kStringLength = 0x14, kStringRoom = 0x18;
enum Sound { kSoundMove = 0, kSoundAccept = 1, kSoundBack = 2 };
enum Volume { kMusic = 0, kEffects = 1 };
enum Align { kLeftEdge = 0, kMiddle = 1 };

// The words of a menu: the place of its first one, of its last one, and one that the game marks nowhere while the cursor
// is on SETTINGS. The regular menu has no such place. Its first word loses its mark in trial_brushes.h.
struct Words { std::uint32_t cursor; int first, last, parked; };

enum class Press { kOther, kUp, kDown, kLeft, kRight, kAccept, kBack, kStart };

struct Row {
    enum Kind { kPage, kOption, kVolume, kInvert } kind;
    pc_options::Page page;
    int option;                        // or the volume
    std::string label;
    std::vector<std::string> values;
    int current;
};

struct {
    bool chosen = false, open = false;
    bool trial = false;                // it stands in the menu of the Time Trial
    int page = -1;                     // -1: the list of the pages
    int row = 0;
    std::vector<Row> rows;
} menu;

constexpr const char* kPages[] = {"PICTURE", "AUDIO", "CONTROLS"};

std::uint32_t player() { return load(kPlayer); }
float volume(int which) {
    const std::uint32_t bits = load(player() + kVolumes + 4 * static_cast<std::uint32_t>(which));
    float value;
    std::memcpy(&value, &bits, sizeof value);
    return value;
}
std::vector<std::string> tenths() {
    std::vector<std::string> out;
    for (int i = 0; i <= 10; ++i) out.push_back(std::to_string(10 * i) + "%");
    return out;
}

void play(const ppu_context* context, Sound sound) {
    if (const std::uint32_t audio = load(kGuiAudio)) call(context, func_0047C518, {audio, sound});
}

void show_page(const ppu_context* context, int page) {
    menu.page = page;
    menu.row = 0;
    menu.rows.clear();
    if (page < 0) {
        for (int i = 0; i < 3; ++i) menu.rows.push_back({Row::kPage, static_cast<pc_options::Page>(i), 0, kPages[i], {}, 0});
        return;
    }
    const auto which = static_cast<pc_options::Page>(page);
    if (which == pc_options::kAudio && player())
        for (const int v : {kEffects, kMusic})
            menu.rows.push_back({Row::kVolume, which, v, v == kEffects ? "EFFECTS" : "MUSIC", tenths(), std::clamp(static_cast<int>(volume(v) * 10.0f + 0.5f), 0, 10)});
    for (int i = 0; i < pc_options::count(which); ++i) {
        std::vector<std::string> values = pc_options::values(which, i);   // first: the devices of OUTPUT are those of this moment
        menu.rows.push_back({Row::kOption, which, i, pc_options::label(which, i), std::move(values), pc_options::current(which, i)});
    }
    if (which == pc_options::kControls && player())
        menu.rows.push_back({Row::kInvert, which, 0, "INVERT CAMERA CONTROL", {"OFF", "ON"}, static_cast<int>(call(context, func_00365DCC, {player()}) & 1)});
}

void choose(const ppu_context* context, Row& row, int value) {
    switch (row.kind) {
    case Row::kPage:
        return;
    case Row::kOption:
        pc_options::choose(row.page, row.option, value);
        row.current = pc_options::current(row.page, row.option);   // the run can refuse one
        return;
    case Row::kVolume: {
        ppu_context c = *context;
        c.fpr[1] = value / 10.0;
        call(&c, func_00365E30, {player(), row.option});
        break;
    }
    case Row::kInvert:
        call(context, func_00365DD4, {player(), value});
        break;
    }
    row.current = value;
}

void close() {
    menu.open = false;
    menu.rows.clear();
    menu.page = -1;
}

void press_on_page(const ppu_context* context, Press press) {
    const int rows = static_cast<int>(menu.rows.size());
    Row& row = menu.rows[static_cast<std::size_t>(menu.row)];
    const int values = static_cast<int>(row.values.size());
    switch (press) {
    case Press::kUp:
    case Press::kDown:
        menu.row = (menu.row + (press == Press::kUp ? rows - 1 : 1)) % rows;
        play(context, kSoundMove);
        return;
    case Press::kLeft:
    case Press::kRight: {
        const int next = row.current + (press == Press::kLeft ? -1 : 1);
        if (next < 0 || next >= values) return;
        choose(context, row, next);
        play(context, kSoundMove);
        return;
    }
    case Press::kAccept:
        if (row.kind == Row::kPage) show_page(context, row.page);
        else if (values == 2) choose(context, row, 1 - row.current);
        else return;   // left and right change the others
        play(context, kSoundAccept);
        return;
    case Press::kBack:
        play(context, kSoundBack);
        if (menu.page < 0) {
            close();
        } else {
            const int page = menu.page;
            show_page(context, -1);
            menu.row = page;
        }
        return;
    default:
        return;
    }
}

// A button that stays down goes on by itself: the dead zones have 21 values.
struct {
    Press press = Press::kOther;
    std::chrono::steady_clock::time_point next;
    void start(Press p) {
        press = p;
        next = std::chrono::steady_clock::now() + std::chrono::milliseconds(400);
    }
    bool again(Press p) {
        const auto now = std::chrono::steady_clock::now();
        if (p != press || now < next) return false;
        next = now + std::chrono::milliseconds(80);
        return true;
    }
} held;

Press press_of(const ppu_context* context, std::uint32_t text) {
    const std::string name = guest::string(text);
    constexpr struct { const char* name; Press press; } kNames[] = {
        {"up", Press::kUp}, {"down", Press::kDown}, {"left", Press::kLeft}, {"right", Press::kRight}, {"start", Press::kStart}};
    for (const auto& n : kNames) {
        if (name == n.name) {
            held.start(n.press);
            return n.press;
        }
        if (name == std::string(n.name) + "_Held" && n.press != Press::kStart && held.again(n.press)) return n.press;
    }
    const std::uint32_t buttons = load(kButtons);
    if (!buttons || (name != "cross" && name != "circle")) return Press::kOther;
    const std::uint32_t does = call(context, func_00455DC0, {buttons, text});
    return does == 1 ? Press::kAccept : does == 2 ? Press::kBack : Press::kOther;
}

// The game gets no button. The caller owns the text and throws it away afterwards.
void without_button(ppu_context* context, std::uint32_t text) {
    constexpr char kNone[] = "none";
    const std::uint32_t at = load(text + kStringRoom) > 15 ? load(text + kStringText) : text + kStringText;
    std::memcpy(vm_base + at, kNone, sizeof kNone);
    store(text + kStringLength, sizeof kNone - 1);
    game_original_osd_script_event(context);
}

// The words of the menu that is on the screen now. False: there is none that SETTINGS can join.
bool words_of(std::uint32_t hud, bool trial, Words& words) {
    if (!trial) {
        words = {hud + kCursor, 0, 3, 0};
        return true;
    }
    const std::uint32_t flow = load(kGameFlow), mode = flow ? load(flow + kRaceMode) : 0;
    if (!mode || vm_base[mode + kGhostList] || trial_brushes::age >= 2 || trial_brushes::lines.empty()) return false;
    words = {kTrialCursor, 0, 4, 9};
    return true;
}

// The game shows the words of its menu again with each button.
void hide_words(std::uint32_t hud) {
    const std::uint32_t scene = load(hud), overlay = scene ? load(scene + kOverlay) : 0;
    for (std::uint32_t entity = load(hud + kEntities), end = load(hud + kEntitiesEnd); entity != end; entity += kEntity) {
        if (!(load(entity + kGroup) & kPauseGroup)) continue;
        if (load(entity + kKind) != kText) vm_base[entity + kShown] = 0;
        else if (overlay) vm_base[load(overlay + kNodes) + load(entity + kNode) * kNodeSize + kNodeShown] = 0;
    }
}

void leave() {
    if (menu.trial && menu.chosen) store(kTrialCursor, 0);   // the mode keeps its cursor for the next pause
    close();
    menu.chosen = menu.trial = false;
}

struct Painter {
    const ppu_context* context;
    std::uint32_t gui;
    std::uint32_t font = load(load(kGameFlow) + kFont);

    std::uint32_t box(int x, int y, int width, int height, std::uint32_t colour) const {
        const std::uint32_t at = guest::room(context);
        const int sides[] = {x, y, width, height};
        for (int i = 0; i < 4; ++i) store(at + 4 * i, static_cast<std::uint32_t>(sides[i]));
        store(at + 16, colour);   // red, green, blue, alpha
        return at;
    }
    void fill(int x, int y, int width, int height, std::uint32_t colour) const {
        const std::uint32_t at = box(x, y, width, height, colour);
        call(context, func_008DD388, {gui, at, at + 16});
    }
    void size(double of_letters, double between) const {
        ppu_context c = *context;
        c.fpr[1] = of_letters;
        c.fpr[2] = between;
        c.fpr[3] = 0.0;
        call(&c, func_008C5458, {gui});
    }
    // In the middle of the height.
    void text(int x, int y, int width, int height, const std::string& words, std::uint32_t colour, Align align) const {
        const std::uint32_t at = box(x, y, width, height, colour);
        call(context, func_008C6228, {gui, at, words.c_str(), font, at + 16, align, 1, 0});
    }
    void done() const { call(context, func_008C5490, {gui}); }
};

constexpr std::uint32_t kWhite = 0xFFFFFFFF, kGrey = 0xB0B0B0FF, kYellow = 0xE0A818FF;

void draw_word(ppu_context* context, std::uint32_t gui, int line) {
    const Painter paint{context, gui};
    paint.size(0.65, -9.0);   // as the Time Trial writes its words
    paint.text(393, line - 44, 480, 96, "Settings", kWhite, kMiddle);
    paint.done();
}

// How wide the bar of the cursor is: as short as the texts allow, so that it hides little of the race. The page with the
// long names of audio devices has short words on the left.
int bar_width() {
    if (menu.page < 0) return 190;
    for (const Row& row : menu.rows) for (const std::string& value : row.values) if (value.size() > 12) return 500;
    return 560;
}
std::string short_of(const std::string& text) { return text.size() > 24 ? text.substr(0, 22) + ".." : text; }

}  // namespace

namespace pause_settings {

Word word() {
    const std::uint32_t hud = load(kHud), config = load(kConfig);
    if (!pc_options::enabled() || !hud || !config || load(hud + kMode) != kPaused || load(config + kRaceKind) == kOwnMenu || menu.open) return Word::kAway;
    return menu.chosen ? Word::kChosen : Word::kThere;
}
bool page_open() { return menu.open; }

// No panel behind it: a choice acts at once, and the player sees what it does.
void draw_page(ppu_context* context, std::uint32_t gui) {
    constexpr int kLeft = 240, kWidth = 800, kPitch = 42, kHead = 70, kArrow = 30;
    const int bar = bar_width(), left = kLeft + (kWidth - bar) / 2, value_width = bar == 500 ? 330 : 230, value = left + bar - value_width;
    const int rows = static_cast<int>(menu.rows.size()), height = kHead + rows * kPitch + 24;
    const int top = std::min(110, (720 - height) / 2);   // a long page goes up
    const Painter paint{context, gui};
    paint.size(0.6, -8.0);
    paint.text(kLeft, top, kWidth, kHead, menu.page < 0 ? "SETTINGS" : kPages[menu.page], kYellow, kMiddle);
    paint.size(0.45, -6.0);
    for (int i = 0; i < rows; ++i) {
        const Row& row = menu.rows[static_cast<std::size_t>(i)];
        const int y = top + kHead + i * kPitch;
        const bool here = i == menu.row;
        if (here) paint.fill(left, y, bar, kPitch, kYellow);
        const std::uint32_t colour = here ? kWhite : kGrey;
        if (row.kind == Row::kPage) {
            paint.text(kLeft, y, kWidth, kPitch, row.label, colour, kMiddle);
            continue;
        }
        paint.text(left + 20, y, value - left - 20, kPitch, row.label, colour, kLeftEdge);
        const int last = static_cast<int>(row.values.size()) - 1, current = std::clamp(row.current, 0, std::max(last, 0));
        paint.text(value, y, value_width, kPitch, last < 0 ? "" : short_of(row.values[static_cast<std::size_t>(current)]), colour, kMiddle);
        if (here && current > 0) paint.text(value, y, kArrow, kPitch, "<", colour, kMiddle);
        if (here && current < last) paint.text(value + value_width - kArrow, y, kArrow, kPitch, ">", colour, kMiddle);
    }
    paint.done();
}

void draw_trial_word(ppu_context* context, std::uint32_t gui) {
    if (!pc_options::enabled() || trial_brushes::lines.size() < 2) return;
    const int last = trial_brushes::lines.back().y, line = last + (last - trial_brushes::lines[trial_brushes::lines.size() - 2].y);
    trial_brushes::add(line, menu.trial && menu.chosen);
    draw_word(context, gui, line);
}

}  // namespace pause_settings

[[maybe_unused]] static const bool joined = (pause_settings::event = motorstorm_pause_event, true);

void motorstorm_pause_event(ppu_context* context) {
    const std::uint32_t hud = static_cast<std::uint32_t>(context->gpr[3]), text = static_cast<std::uint32_t>(context->gpr[4]), config = load(kConfig);
    if (!pc_options::enabled() || !config || load(hud + kMode) != kPaused) {
        leave();
        game_original_osd_script_event(context);
        return;
    }
    const bool trial = load(config + kRaceKind) == kOwnMenu;
    Words words{};
    const bool there = menu.open || words_of(hud, trial, words);
    const Press press = there ? press_of(context, text) : Press::kOther;
    if (!there || press == Press::kStart || (pause_camera::moved() && !menu.open)) {   // START ends the pause from everywhere
        if (press == Press::kStart) leave();
        game_original_osd_script_event(context);
        return;
    }
    if (menu.open) {
        if (!pause_camera::moved()) press_on_page(context, press);
        without_button(context, text);
        guest::complete_calls(context);
        if (menu.open && !trial) hide_words(hud);
        return;
    }
    const int cursor = static_cast<int>(load(words.cursor));
    if (menu.chosen) {
        if (press == Press::kUp || press == Press::kDown) {   // the game goes on from its other end
            menu.chosen = false;
            store(words.cursor, static_cast<std::uint32_t>(press == Press::kUp ? words.first : words.last));
            game_original_osd_script_event(context);
            return;
        }
        if (press == Press::kAccept) {
            menu.open = true;
            show_page(context, -1);
            play(context, kSoundAccept);
        }
    } else if ((press == Press::kDown && cursor == words.last) || (press == Press::kUp && cursor == words.first)) {
        menu.chosen = true;
        menu.trial = trial;
        store(words.cursor, static_cast<std::uint32_t>(words.parked));
        play(context, kSoundMove);
    } else {
        game_original_osd_script_event(context);
        return;
    }
    without_button(context, text);
    guest::complete_calls(context);
    if (menu.open && !trial) hide_words(hud);
}

void motorstorm_race_render(ppu_context* context) {
    const std::uint32_t info = static_cast<std::uint32_t>(context->gpr[4]);
    game_original_race_render(context);
    guest::complete_calls(context);
    const std::uint32_t hud = load(kHud), config = load(kConfig);
    if (!pc_options::enabled() || !hud || !config || load(hud + kMode) != kPaused || load(config + kRaceKind) == kOwnMenu || pause_camera::moved()) return;
    const hud_place::FlatAtEdges middle(false);
    if (menu.open) pause_settings::draw_page(context, load(info));
    else draw_word(context, load(info), pause_settings::kWordLine);
}
