// The options page of WRECKREATION (MS_WRECKREATION, src/wreckreation.h).
//
// The game still has the pages of a mode with this name: options, class and vehicle,
// and a page that loads a race and comes back after it. Nothing in the game leads to
// them. The word in the main menu (pc_options_menu.cpp) sends the event of that mode.
//
// The options page is a heading and a row of words, dlc::HorizontalSlideMenu. This file
// gives the row its own words. Left and right go through them, up and down change the
// value of a word, and the accept button takes the next value or opens what is behind
// the word. The help line under a word shows its value: a word itself keeps its width
// when its text changes, so the texts of the row stay as they are. A panel above the row
// shows all values at once, like the page of the old online races did.
//
// PageManager::HandleEvent gives an event to the row first, which calls ItemSelected or
// CancelSelected, and then to the page. The two only take a note, and the page acts,
// because the row still reads its words after such a call.
#include "guest_call.h"
#include "menu_travel.h"
#include "wreckreation_menu.h"
#include "../wreckreation.h"

#include <string>

void game_original_wreck_menu_items(ppu_context*);        // WreckreationMenuHandler::AddMenuItems(HorizontalSlideMenu&)
void game_original_wreck_item_selected(ppu_context*);     // WreckreationMenuHandler::ItemSelected(int, MenuCollection&)
void game_original_wreck_cancel_selected(ppu_context*);   // WreckreationMenuHandler::CancelSelected(MenuCollection&)
void game_original_wreck_page_event(ppu_context*);        // DLC_WreckreationMenu::HandleEvent(Event)
void game_original_page_render(ppu_context*);             // PageManager::Render(RenderCallbackInfo&)
void func_002C63DC(ppu_context*);   // PageManager::Show(DLCPage, const PageParams*)
void func_002DF090(ppu_context*);   // operator new(size)
void func_002DF7B8(ppu_context*);   // DLC_VehicleSelectParams::DLC_VehicleSelectParams()
void func_002E34C4(ppu_context*);   // DLC_VehicleSelectParams::AllowClass(int)
void func_002E61B0(ppu_context*);   // HorizontalSlideMenu::setSelection(int)
void func_002E6B74(ppu_context*);   // HorizontalSlideMenu::highlight(int, bool only)
void func_002E6C0C(ppu_context*);   // HorizontalSlideMenu::disable(int, bool)
void func_002EA218(ppu_context*);   // HorizontalSlideMenu::addMenuItemTooltip(int, const char*)
void func_002EAE34(ppu_context*);   // HorizontalSlideMenu::resetMenuItems()
void func_002EB5D4(ppu_context*);   // HorizontalSlideMenu::addMenuItem(const char*)
void func_003571F0(ppu_context*);   // Organiser::SetPlayerVehicleFilename(const char*)
void func_00357B60(ppu_context*);   // Organiser::GetCharacterRecord(const char*, const CharacterRecord**)
void func_0047C518(ppu_context*);   // GUIAudio::PlaySound(GUISound)
void func_0048744C(ppu_context*);   // GuiSystemComponent::GetTextStringForDatabaseId(int)
void func_008C640C(ppu_context*);   // Common_GUI::DrawText(const Position&, const char*, int style, const Colour&, HorizontalAlignment, VerticalAlignment)
void func_008DD388(ppu_context*);   // EVO_GUI::DrawFilledRectangle(const Rectangle&, const Colour&)

namespace {

using guest::call;
using guest::load;
using guest::store;

constexpr std::uint32_t kPageManager = 0x10138CD0, kGuiAudio = 0x10138D10, kOrganiser = 0x10138D18, kGuiSystem = 0x10138D90;
constexpr std::uint32_t kPageShown = 0x28, kPages = 0xC, kWidgets = 0x4;               // PageManager; its GuiWidgetManager begins with the render info
constexpr std::uint32_t kPageMenus = 0x68, kMenuHandler = 0x7C, kHandlerRow = 0x14;   // the page, its MenuCollection, the handler in it, the row
constexpr std::uint32_t kSelection = 0x6C, kTextStyle = 0xD0;                         // the row
constexpr std::uint32_t kPlayerVehicle = 0x30, kRecordVehicle = 0xC;                  // Organiser: its name; CharacterRecord: the name to show
constexpr std::uint32_t kParamsBytes = 0x18, kAfterCancel = 0x4, kAfterChoice = 0x8;  // DLC_VehicleSelectParams: the next pages
constexpr int kVehiclePage = 3, kOptionsPage = 4;
constexpr unsigned kTextOff = 1581, kTextOn = 1582, kTextClass = 712, kTextAllClasses = 817;
enum Event { kAccept = 4, kDown = 6, kNothing = 0x30, kUp = 0x35 };
enum Sound { kSoundMove = 0, kSoundNo = 3 };

enum Special { kStart = -1, kClassList = -2, kVehicle = -3, kTrial = -4 };
const struct Entry {
    const char* word;
    int option;   // wreckreation::Option, or a Special
} kEntries[] = {
    {"START RACE", kStart},
    {"TIME TRIAL", kTrial},
    {"TRACK", wreckreation::kTrack},
    {"TIME OF DAY", wreckreation::kTime},
    {"LAPS", wreckreation::kLaps},
    {"CLASSES", kClassList},
    {"RIVALS MIN", wreckreation::kLeast},
    {"RIVALS MAX", wreckreation::kMost},
    {"CATCH UP", wreckreation::kCatchUp},   // the letters of the row have no hyphen
    {"VEHICLE", kVehicle},
};
constexpr int kCount = static_cast<int>(sizeof kEntries / sizeof *kEntries);

// The panel, in the 1280 x 720 of the menus. A colour is red, green, blue, alpha.
struct Line {
    const char* name;
    int option;   // the word of the row that it belongs to
    int second;   // another one
} const kLines[] = {
    {"TRACK", wreckreation::kTrack, wreckreation::kTrack},
    {"TIME OF DAY", wreckreation::kTime, wreckreation::kTime},
    {"LAPS", wreckreation::kLaps, wreckreation::kLaps},
    {"CLASSES", kClassList, kClassList},
    {"RIVALS", wreckreation::kLeast, wreckreation::kMost},
    {"CATCH UP", wreckreation::kCatchUp, wreckreation::kCatchUp},
    {"VEHICLE", kVehicle, kVehicle},
};
constexpr int kLineCount = static_cast<int>(sizeof kLines / sizeof *kLines);
constexpr int kPanelTop = 246, kLineStep = 32, kBarHeight = 26, kNamesEnd = 600, kValuesBegin = 640;
constexpr std::uint32_t kBarColour = 0x00000078, kTextColour = 0xFFFFFFFF, kChosenColour = 0xFFC828FF;
enum Align { kLeft, kCentre, kRight };

int entry(int option) {
    int i = 0;
    while (kEntries[i].option != option) ++i;
    return i;
}

struct {
    std::string values[kLineCount];   // of the panel
    int pressed = -1;   // the word that the accept button has chosen
    bool back;          // the back button in the list of classes
    bool classes;       // the row shows the classes
    bool choosing;      // the vehicle page is open
} page;

std::string game_text(const ppu_context* context, unsigned number) {
    const std::uint32_t system = load(kGuiSystem), text = system ? call(context, func_0048744C, {system, number}) : 0;
    return text ? guest::chars(text) : "";
}
void play(const ppu_context* context, Sound sound) {
    if (const std::uint32_t audio = load(kGuiAudio)) call(context, func_0047C518, {audio, sound});
}

std::string vehicle_name(const ppu_context* context, const std::string& vehicle) {
    if (vehicle.empty() || !call(context, func_00357B60, {load(kOrganiser), vehicle.c_str(), guest::room(context)})) return "NONE";
    return guest::chars(load(load(guest::room(context)) + kRecordVehicle));
}
std::string class_names(const ppu_context* context, unsigned classes) {
    const unsigned all = (1u << wreckreation::kClasses) - 1u, missing = all & ~classes;
    if (!missing) return game_text(context, kTextAllClasses);
    if (!(missing & (missing - 1)))   // six names are too long for a line
        for (int i = 0; i < wreckreation::kClasses; ++i) if (missing >> i & 1) return "ALL BUT " + game_text(context, kTextClass + i);
    std::string out;
    for (int i = 0; i < wreckreation::kClasses; ++i)
        if (classes >> i & 1) out += (out.empty() ? "" : " / ") + game_text(context, kTextClass + i);
    return out;
}
std::string value(const ppu_context* context, int option) {
    const wreckreation::Choice w = wreckreation::choice();
    switch (option) {
    case wreckreation::kTrack: return game_text(context, w.track_text);
    case wreckreation::kTime: return game_text(context, w.sky_text);
    case wreckreation::kLaps: return std::to_string(w.laps);
    case wreckreation::kLeast: return std::to_string(w.least);
    case wreckreation::kMost: return std::to_string(w.most);
    case wreckreation::kCatchUp: return game_text(context, w.catch_up ? kTextOn : kTextOff);
    case kClassList: return class_names(context, w.classes);
    case kVehicle: return vehicle_name(context, w.vehicle);
    default: return game_text(context, w.track_text) + " / " + game_text(context, w.sky_text) + " / " + vehicle_name(context, w.vehicle);
    }
}
void show_values(const ppu_context* context, std::uint32_t row) {
    if (!page.classes) for (int i = 0; i < kCount; ++i) call(context, func_002EA218, {row, i, value(context, kEntries[i].option).c_str()});
    for (int i = 0; i < kLineCount; ++i) {
        page.values[i] = value(context, kLines[i].option);
        if (kLines[i].second != kLines[i].option && value(context, kLines[i].second) != page.values[i]) page.values[i] += " TO " + value(context, kLines[i].second);
    }
}
void show_options(const ppu_context* context, std::uint32_t row, int cursor) {
    page.classes = false;
    for (const Entry& e : kEntries) call(context, func_002EB5D4, {row, e.word});
    show_values(context, row);
    call(context, func_002E61B0, {row, cursor});
}
// An allowed class is a highlighted word. One that the track does not know cannot be chosen.
void show_classes(const ppu_context* context, std::uint32_t row, int cursor) {
    page.classes = true;
    const unsigned classes = wreckreation::choice().classes;
    for (int i = 0; i < wreckreation::kClasses; ++i) {
        const bool allowed = classes >> i & 1;
        call(context, func_002EB5D4, {row, game_text(context, kTextClass + i).c_str()});
        call(context, func_002EA218, {row, i, game_text(context, allowed ? kTextOn : kTextOff).c_str()});
        if (allowed) call(context, func_002E6B74, {row, i, 0});
        if (!wreckreation::known(i)) call(context, func_002E6C0C, {row, i, 1});
    }
    show_values(context, row);
    call(context, func_002E61B0, {row, cursor});
}

// The texts of the game have a shadow two pixels below them.
void draw_text(const ppu_context* context, std::uint32_t renderer, std::uint32_t style, int x, int y, const std::string& text, std::uint32_t colour, Align align) {
    const std::uint32_t position = guest::room(context), paint = position + 8;
    for (const int shadow : {2, 0}) {
        store(position, static_cast<std::uint32_t>(x + shadow));
        store(position + 4, static_cast<std::uint32_t>(y + shadow));
        store(paint, shadow ? colour & 0xFF : colour);
        call(context, func_008C640C, {renderer, position, text.c_str(), style, paint, align, kCentre});
    }
}
void draw_panel(const ppu_context* context, std::uint32_t renderer, std::uint32_t row) {
    const int selected = static_cast<int>(load(row + kSelection));
    const int option = page.classes ? static_cast<int>(kClassList) : selected >= 0 && selected < kCount ? kEntries[selected].option : static_cast<int>(kStart);
    const std::uint32_t style = load(row + kTextStyle), box = guest::room(context), paint = box + 16;
    for (int i = 0; i < kLineCount; ++i) {
        const int top = kPanelTop + i * kLineStep, middle = top + kBarHeight / 2;
        store(box, 0);
        store(box + 4, static_cast<std::uint32_t>(top));
        store(box + 8, 1280);
        store(box + 12, kBarHeight);
        store(paint, kBarColour);
        call(context, func_008DD388, {renderer, box, paint});
        const std::uint32_t colour = option == kLines[i].option || option == kLines[i].second ? kChosenColour : kTextColour;
        draw_text(context, renderer, style, kNamesEnd, middle, kLines[i].name, colour, kRight);
        draw_text(context, renderer, style, kValuesBegin, middle, page.values[i], colour, kLeft);
    }
}
// The row of a page, 0 while it has none yet.
std::uint32_t row_of(std::uint32_t options) {
    const std::uint32_t menus = load(options + kPageMenus), handler = menus ? load(menus + kMenuHandler) : 0;
    return handler ? load(handler + kHandlerRow) : 0;
}

// The page of the game for class and vehicle. It leaves the choice where the festival leaves its own.
void open_vehicles(const ppu_context* context) {
    const wreckreation::Choice w = wreckreation::choice();
    call(context, func_003571F0, {load(kOrganiser), w.vehicle.c_str()});
    const std::uint32_t params = call(context, func_002DF090, {kParamsBytes});
    call(context, func_002DF7B8, {params});
    for (int i = 0; i < wreckreation::kClasses; ++i) if (w.classes >> i & 1) call(context, func_002E34C4, {params, i});
    store(params + kAfterCancel, kOptionsPage);
    store(params + kAfterChoice, kOptionsPage);
    call(context, func_002C63DC, {load(kPageManager), kVehiclePage, params});
    page.choosing = true;
}

bool change(const ppu_context* context, std::uint32_t row, int option, int step, bool around) {
    const bool changed = wreckreation::change(static_cast<wreckreation::Option>(option), step, around);
    if (changed) show_values(context, row);   // a track has its own times of day and classes, and the two limits of the rivals move each other
    return changed;
}
void accept(const ppu_context* context, std::uint32_t row, int option) {
    switch (option) {
    case kClassList:
        call(context, func_002EAE34, {row});
        show_classes(context, row, 0);
        break;
    case kStart:
    case kTrial:
        if (option == kStart ? wreckreation_start(context) : wreckreation_time_trial(context)) break;
        play(context, kSoundNo);
        open_vehicles(context);
        break;
    case kVehicle:
        open_vehicles(context);
        break;
    default:   // the row has played the sound of the accept button
        if (!change(context, row, option, 1, true)) play(context, kSoundNo);
    }
}

}  // namespace

// The page is new after the main menu and after a race.
void motorstorm_wreck_menu_items(ppu_context* context) {
    if (!wreckreation::enabled()) {
        game_original_wreck_menu_items(context);
        return;
    }
    page.choosing = page.back = false;
    page.pressed = -1;
    show_options(context, static_cast<std::uint32_t>(context->gpr[4]), entry(kStart));
}

void motorstorm_wreck_item_selected(ppu_context* context) {
    if (wreckreation::enabled()) page.pressed = static_cast<int>(context->gpr[4]);
    else game_original_wreck_item_selected(context);
}

void motorstorm_wreck_cancel_selected(ppu_context* context) {
    if (page.classes) page.back = true;
    else game_original_wreck_cancel_selected(context);
}

void motorstorm_wreck_page_event(ppu_context* context) {
    const std::uint32_t row = row_of(static_cast<std::uint32_t>(context->gpr[3]));
    const std::uint32_t event = static_cast<std::uint32_t>(context->gpr[4]);
    if (!wreckreation::enabled() || !row) {
        game_original_wreck_page_event(context);
        return;
    }
    const int pressed = page.pressed, selected = static_cast<int>(load(row + kSelection));
    const bool back = page.back;
    page.pressed = -1;
    page.back = false;
    if (page.choosing) {   // back from the vehicle page: this page was only hidden
        page.choosing = false;
        wreckreation::choose_vehicle(guest::chars(load(kOrganiser) + kPlayerVehicle));
        show_values(context, row);
    }
    if (page.classes) {
        if (back || pressed >= 0) {
            if (pressed >= 0 && !wreckreation::toggle(pressed)) play(context, kSoundNo);   // the last class stays
            call(context, func_002EAE34, {row});
            if (back) show_options(context, row, entry(kClassList));
            else show_classes(context, row, pressed);
        }
    } else if (pressed >= 0 && pressed < kCount) {
        accept(context, row, kEntries[pressed].option);
    } else if ((event == kUp || event == kDown) && selected >= 0 && selected < kCount && kEntries[selected].option >= 0) {
        const int option = kEntries[selected].option;
        if (!menu_travel::held() || option != wreckreation::kCatchUp) {   // on and off would only flicker
            const bool changed = change(context, row, option, event == kUp ? 1 : -1, menu_travel::turns());
            if (changed || !menu_travel::held()) play(context, changed ? kSoundMove : kSoundNo);
        }
    } else if (event != kAccept) {
        game_original_wreck_page_event(context);   // the back button leads to the main menu
        return;
    }
    context->gpr[3] = kNothing;
}

// The pages are widgets, and their manager draws them all. The panel comes on top.
void motorstorm_page_render(ppu_context* context) {
    const std::uint32_t pages = static_cast<std::uint32_t>(context->gpr[3]);
    game_original_page_render(context);
    if (!wreckreation::enabled() || load(pages + kPageShown) != static_cast<std::uint32_t>(kOptionsPage)) return;
    guest::complete_calls(context);
    const std::uint32_t options = load(pages + kPages + 4 * kOptionsPage), row = options ? row_of(options) : 0;
    if (row) draw_panel(context, load(load(load(pages + kWidgets))), row);   // the first word of the info is the renderer
}
