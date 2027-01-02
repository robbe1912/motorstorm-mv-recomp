// SETTINGS in the pause menu of an authored race, for src/motorstorm/pause_settings.cpp. No game data. The HUD, the race
// flow and the options of the player have the memory layout of the game; each stand-in of a game function does what the
// function does with it.
#include "motorstorm/pause_settings.h"
#include "motorstorm/trial_brushes.h"
#include "motorstorm/hud_place.h"
#include "pc_options.h"

#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <string>
#include <thread>
#include <vector>

void motorstorm_pause_event(ppu_context*);
void motorstorm_race_render(ppu_context*);

extern "C" thread_local void (*g_trampoline_fn)(void*);
thread_local void (*g_trampoline_fn)(void*) = nullptr;
extern "C" thread_local ppu_context* g_active_ctx;
thread_local ppu_context* g_active_ctx = nullptr;
static std::vector<std::uint8_t> memory(0x10200000);
extern "C" std::uint8_t* vm_base;
std::uint8_t* vm_base = memory.data();

namespace {
enum : std::uint32_t { STACK = 0x90000, TEXT = 0x8000, HUD = 0x20000, CONFIG = 0x21000, FLOW = 0x22000, MODE = 0x23000, PLAYER = 0x24000, BUTTONS = 0x25000,
                       AUDIO = 0x26000, CAMERA = 0x27000, GLOBALS = 0x28000, INFO = 0x29000, GUI = 0x2A000, ENTITIES = 0x30000, SCENE = 0x31000, OVERLAY = 0x32000, NODES = 0x33000, FONT = 77 };
enum : std::uint32_t { CURSOR = HUD + 0x690, SCREEN = HUD + 0x688, KIND = CONFIG + 0x10C, TRIAL_CURSOR = 0x10139F1C };
int bad;
bool on = true;                                  // MS_PC_OPTIONS
std::string events, sounds;                      // the buttons that the game gets; the sounds of the page
std::vector<std::string> chosen;                 // what the options get
struct Drawn { std::string what; int x, y, width, height; std::uint32_t colour; };
std::vector<Drawn> drawn;
bool sized;

std::uint32_t get(std::uint32_t a) { return std::uint32_t(memory[a]) << 24 | std::uint32_t(memory[a + 1]) << 16 | std::uint32_t(memory[a + 2]) << 8 | memory[a + 3]; }
void put(std::uint32_t a, std::uint32_t v) { for (int i = 0; i < 4; ++i) memory[a + i] = std::uint8_t(v >> (24 - 8 * i)); }
void putf(std::uint32_t a, float v) { std::uint32_t b; std::memcpy(&b, &v, 4); put(a, b); }
float getf(std::uint32_t a) { const std::uint32_t b = get(a); float v; std::memcpy(&v, &b, 4); return v; }
#define CHECK(x) do { if (!(x)) { std::fprintf(stderr, "FAIL line %d: %s\n", __LINE__, #x); ++bad; } } while (0)

ppu_context context(std::uint32_t r3, std::uint32_t r4) {
    ppu_context c{};
    c.gpr[1] = STACK; c.gpr[3] = r3; c.gpr[4] = r4;
    return c;
}
std::string letters(std::uint64_t at) { return reinterpret_cast<const char*>(&memory[std::uint32_t(at)]); }
std::string button(std::uint32_t at) { return letters(get(at + 0x18) > 15 ? get(at + 4) : at + 4).substr(0, get(at + 0x14)); }

// One button as the game posts it. A long name is elsewhere.
std::string press(const std::string& name, bool elsewhere = false) {
    events.clear(); sounds.clear();
    std::memset(&memory[TEXT], 0xCD, 0x80);
    const std::uint32_t at = elsewhere ? TEXT + 0x40 : TEXT + 4;
    if (elsewhere) put(TEXT + 4, at);
    std::memcpy(&memory[at], name.c_str(), name.size() + 1);
    put(TEXT + 0x14, std::uint32_t(name.size()));
    put(TEXT + 0x18, elsewhere ? 31 : 15);
    ppu_context c = context(HUD, TEXT);
    motorstorm_pause_event(&c);
    guest::complete_calls(&c);
    return events;
}
const std::vector<Drawn>& picture() {
    drawn.clear(); sized = false;
    ppu_context c = context(FLOW, INFO);
    motorstorm_race_render(&c);
    CHECK(!sized && !g_trampoline_fn);           // the metrics are those of the game again
    return drawn;
}
std::string words() {
    std::string all;
    for (const Drawn& d : drawn) if (d.what != "box") all += d.what + "|";
    return all;
}
std::string shown() {
    std::string all;
    for (int i = 0; i < 3; ++i) all += char('0' + memory[ENTITIES + 0x94u * std::uint32_t(i) + 0xC]);
    all += ' ';
    for (int i = 0; i < 3; ++i) all += char('0' + memory[NODES + 0x70u * std::uint32_t(i) + 0x50]);
    return all;
}
void race(std::uint32_t screen, std::uint32_t kind = 0) {
    put(SCREEN, 5); press("none");               // the menu of the last one is gone
    put(SCREEN, screen); put(KIND, kind); put(CURSOR, 0); put(TRIAL_CURSOR, 0);
}
struct Choice { const char* label; std::vector<std::string> values; int now; };
std::vector<Choice> options[3];
bool refuses;
}  // namespace

// The stand-ins.
namespace pc_options {
bool enabled() { return on; }
int count(Page page) { return int(options[page].size()); }
std::string label(Page page, int option) { return options[page][std::size_t(option)].label; }
std::vector<std::string> values(Page page, int option) { return options[page][std::size_t(option)].values; }
int current(Page page, int option) { return options[page][std::size_t(option)].now; }
void choose(Page page, int option, int value) {
    if (value < 0 || value >= int(values(page, option).size())) { CHECK(!"a value of the option"); return; }
    chosen.push_back(label(page, option) + "=" + values(page, option)[std::size_t(value)]);
    if (!refuses) options[page][std::size_t(option)].now = value;
}
}  // namespace pc_options

void game_original_osd_script_event(ppu_context* c) {
    const std::string name = button(std::uint32_t(c->gpr[4]));
    CHECK(c->gpr[3] == HUD);
    events += name;
    if (get(SCREEN) != 2) return;
    if (name == "start") put(SCREEN, 5);
    if (get(KIND) == 1) {
        if (name == "up") put(TRIAL_CURSOR, (get(TRIAL_CURSOR) + 4) % 5);
        if (name == "down") put(TRIAL_CURSOR, (get(TRIAL_CURSOR) + 1) % 5);
        return;
    }
    if (name == "up") put(CURSOR, (get(CURSOR) + 3) % 4);
    if (name == "down") put(CURSOR, (get(CURSOR) + 1) % 4);
    memory[ENTITIES + 0xC] = memory[ENTITIES + 0x94 + 0xC] = memory[NODES + 2 * 0x70 + 0x50] = 1;    // ShowPauseMenu
}
void game_original_race_render(ppu_context* c) { CHECK(c->gpr[3] == FLOW && c->gpr[4] == INFO); c->gpr[4] = 0; }
void func_00365DCC(ppu_context* c) { c->gpr[3] = memory[c->gpr[3] + 0x18]; }
void func_00365DD4(ppu_context* c) { memory[c->gpr[3] + 0x18] = std::uint8_t(c->gpr[4]); }
void func_00365E30(ppu_context* c) { putf(std::uint32_t(c->gpr[3] + 8 + 4 * c->gpr[4]), float(c->fpr[1])); }
void func_00455DC0(ppu_context* c) {
    CHECK(c->gpr[3] == BUTTONS);
    const std::string name = button(std::uint32_t(c->gpr[4]));
    const bool turned = memory[BUTTONS] != 0;    // a console of Japan
    c->gpr[3] = name == (turned ? "circle" : "cross") ? 1 : name == (turned ? "cross" : "circle") ? 2 : 0;
}
void func_0047C518(ppu_context* c) { CHECK(c->gpr[3] == AUDIO); sounds += char('0' + c->gpr[4]); }
void func_008C5458(ppu_context* c) { CHECK(c->gpr[3] == GUI && c->fpr[1] > 0.3 && c->fpr[1] < 1 && c->fpr[2] <= 0 && c->fpr[3] == 0); sized = true; }
void func_008C5490(ppu_context* c) { CHECK(c->gpr[3] == GUI); sized = false; }
static void draw(ppu_context* c, const std::string& what, std::uint32_t colour) {
    const std::uint32_t at = std::uint32_t(c->gpr[4]);
    CHECK(c->gpr[3] == GUI && !hud_place::flat_at_edges);
    drawn.push_back({what, int(get(at)), int(get(at + 4)), int(get(at + 8)), int(get(at + 12)), colour});
}
void func_008C6228(ppu_context* c) {
    CHECK(c->gpr[6] == FONT && c->gpr[8] <= 1 && c->gpr[9] == 1 && c->gpr[10] == 0 && sized);
    draw(c, letters(c->gpr[5]), get(std::uint32_t(c->gpr[7])));
}
void func_008DD388(ppu_context* c) { draw(c, "box", get(std::uint32_t(c->gpr[5]))); }

// The regular pause menu: SETTINGS stands below its four words.
static void regular() {
    race(2);
    CHECK(press("none") == "none" && picture().size() == 1 && words() == "Settings|" && pause_settings::word() == pause_settings::Word::kThere);
    CHECK(drawn[0].y + drawn[0].height / 2 == pause_settings::kWordLine + 4 && drawn[0].colour == 0xFFFFFFFF);
    for (int i = 1; i < 4; ++i) CHECK(press("down") == "down" && get(CURSOR) == unsigned(i) && sounds.empty());
    CHECK(press("down") == "none" && sounds == "0" && pause_settings::word() == pause_settings::Word::kChosen && get(CURSOR) == 0);
    CHECK(press("left") == "none" && press("square") == "none" && press("circle") == "none" && pause_settings::word() == pause_settings::Word::kChosen);
    CHECK(press("down") == "down" && get(CURSOR) == 0 && pause_settings::word() == pause_settings::Word::kThere);   // around
    CHECK(press("up") == "none" && sounds == "0" && pause_settings::word() == pause_settings::Word::kChosen);
    CHECK(press("up") == "up" && get(CURSOR) == 3 && press("up") == "up" && get(CURSOR) == 2);
    CHECK(press("cross") == "cross" && !pause_settings::page_open() && press("start") == "start");
    CHECK(picture().empty() && pause_settings::word() == pause_settings::Word::kAway);
    race(2); press("up");
    CHECK(press("start") == "start" && get(SCREEN) == 5);                     // also from the word
    race(2);
    CHECK(pause_settings::word() == pause_settings::Word::kThere);            // and the next pause begins at the first word
}

// The page: three pages, their options with values, and the way back.
static void page() {
    race(2); press("up");
    CHECK(press("cross") == "none" && sounds == "1" && pause_settings::page_open() && shown() == "101 110" && pause_settings::word() == pause_settings::Word::kAway);
    picture();
    CHECK(words() == "SETTINGS|PICTURE|AUDIO|CONTROLS|" && drawn[1].what == "box" && drawn[1].width == 190 && drawn[1].x == 545);
    CHECK(press("none") == "none" && shown() == "101 110" && sounds.empty() && press("right") == "none" && chosen.empty());
    CHECK(press("cross") == "none" && sounds == "1" && get(CURSOR) == 0);
    picture();
    CHECK(words() == "PICTURE|VSYNC|ON|<|FPS LIMIT|OFF|RESOLUTION|1080|");
    for (const Drawn& d : drawn) CHECK(d.x >= drawn[0].x && d.y >= drawn[0].y && d.x + d.width <= drawn[0].x + drawn[0].width && d.y + d.height <= 720);
    CHECK(drawn[0].what == "PICTURE" && drawn[0].y >= 0 && drawn[1].what == "box" && drawn[1].y == drawn[2].y);   // no panel: only the row of the cursor has a bar
    CHECK(drawn[1].width == 560 && drawn[1].x == 360);
    for (std::size_t i = 2; i < drawn.size(); ++i) CHECK(drawn[i].x >= drawn[1].x && drawn[i].x + drawn[i].width <= drawn[1].x + drawn[1].width);
    CHECK(press("cross") == "none" && sounds == "1" && chosen == std::vector<std::string>{"VSYNC=OFF"});     // a choice of two
    picture(); CHECK(words() == "PICTURE|VSYNC|OFF|>|FPS LIMIT|OFF|RESOLUTION|1080|");
    chosen.clear();
    CHECK(press("left") == "none" && sounds.empty() && chosen.empty());       // the end of the values
    CHECK(press("right") == "none" && sounds == "0" && chosen == std::vector<std::string>{"VSYNC=ON"});
    chosen.clear();
    CHECK(press("right") == "none" && sounds.empty() && chosen.empty());      // and the other end
    press("up");
    CHECK(sounds == "0" && picture().size() > 5 && words() == "PICTURE|VSYNC|ON|FPS LIMIT|OFF|RESOLUTION|1080|<|>|");
    press("cross"); CHECK(sounds.empty() && chosen.empty());
    refuses = true; press("right"); refuses = false;
    picture(); CHECK(chosen == std::vector<std::string>{"RESOLUTION=1440"} && words() == "PICTURE|VSYNC|ON|FPS LIMIT|OFF|RESOLUTION|1080|<|>|");
    chosen.clear();
    press("down"); press("down"); press("right"); CHECK(chosen == std::vector<std::string>{"FPS LIMIT=30"});
    chosen.clear();
    CHECK(press("circle") == "none" && sounds == "2" && pause_settings::page_open());
    picture(); CHECK(words() == "SETTINGS|PICTURE|AUDIO|CONTROLS|" && drawn[1].what == "box" && drawn[1].y == drawn[2].y);   // the cursor on PICTURE
    press("down"); press("cross");
    picture(); CHECK(words() == "AUDIO|EFFECTS|80%|<|>|MUSIC|30%|OUTPUT|A DEVICE WITH A NAME T..|");
    press("right"); CHECK(std::fabs(getf(PLAYER + 0xC) - 0.9f) < 1e-6f && getf(PLAYER + 8) == 0.3f && chosen.empty());
    press("down"); press("left"); CHECK(std::fabs(getf(PLAYER + 8) - 0.2f) < 1e-6f && std::fabs(getf(PLAYER + 0xC) - 0.9f) < 1e-6f);
    press("circle"); picture(); CHECK(drawn[2].what == "box" && drawn[3].what == "AUDIO" && drawn[2].y == drawn[3].y);
    press("down"); press("cross");
    picture(); CHECK(words() == "CONTROLS|DEADZONE|25%|<|>|INVERT CAMERA CONTROL|ON|");
    press("up"); press("cross"); CHECK(memory[PLAYER + 0x18] == 0); press("right"); CHECK(memory[PLAYER + 0x18] == 1 && chosen.empty());
    press("circle"); CHECK(press("circle") == "none" && sounds == "2" && !pause_settings::page_open() && shown() == "111 111");
    CHECK(pause_settings::word() == pause_settings::Word::kChosen && press("down") == "down" && get(CURSOR) == 0);
    press("up"); press("cross"); press("cross");
    CHECK(press("start") == "start" && get(SCREEN) == 5 && !pause_settings::page_open() && picture().empty());   // START goes on with the race
    memory[BUTTONS] = 1;
    race(2); press("up"); press("cross"); CHECK(!pause_settings::page_open()); press("circle"); CHECK(pause_settings::page_open());
    memory[BUTTONS] = 0;
    put(SCREEN, 3); CHECK(press("none") == "none" && !pause_settings::page_open());   // the race ends below the page
    put(0x10138D08, 0);                          // without the options of the player
    race(2); press("up"); press("cross"); press("down"); press("cross"); picture(); CHECK(words() == "AUDIO|OUTPUT|A DEVICE WITH A NAME T..|");
    put(0x10138D08, PLAYER);
}

// A button that stays down goes on by itself after a while.
static void held_button() {
    race(2); press("up"); press("cross"); press("down"); press("down"); press("cross");
    chosen.clear();
    press("right"); press("right_Held"); press("left_Held", true); press("right_Released");
    CHECK(chosen.size() == 1);
    std::this_thread::sleep_for(std::chrono::milliseconds(430));
    press("left_Held"); CHECK(chosen.size() == 1);
    press("right_Held", true); press("right_Held"); CHECK(chosen.size() == 2);
    std::this_thread::sleep_for(std::chrono::milliseconds(100));
    press("right_Held"); CHECK((chosen == std::vector<std::string>{"DEADZONE=50%", "DEADZONE=75%", "DEADZONE=100%"}));
    chosen.clear();
}

// The Time Trial draws five words of its own, and its cursor is elsewhere.
static void trial() {
    race(2, 1);
    for (std::uint32_t i = 0; i < 3; ++i) memory[ENTITIES + 0x94 * i + 0xC] = memory[NODES + 0x70 * i + 0x50] = 1;
    trial_brushes::begin(); trial_brushes::end(); trial_brushes::age = 2;
    CHECK(press("up") == "up" && get(TRIAL_CURSOR) == 4 && press("down") == "down");   // another mode with a menu of its own
    const auto menu = [] {
        trial_brushes::begin();
        for (int i = 0; i < 5; ++i) trial_brushes::add(264 + 48 * i, get(TRIAL_CURSOR) == unsigned(i));
        drawn.clear();
        ppu_context c = context(MODE, INFO);
        pause_settings::draw_trial_word(&c, GUI);
        trial_brushes::end();
        const trial_brushes::Line last = trial_brushes::lines.back();
        CHECK(trial_brushes::lines.size() == 6 && last.y == 504 && drawn.size() == 1 && words() == "Settings|" && drawn[0].y + drawn[0].height / 2 == 508);
        return last.chosen;
    };
    CHECK(!menu() && picture().empty() && pause_settings::word() == pause_settings::Word::kAway);
    for (int i = 1; i < 5; ++i) CHECK(press("down") == "down" && get(TRIAL_CURSOR) == unsigned(i) && !menu());
    CHECK(press("down") == "none" && sounds == "0" && get(TRIAL_CURSOR) > 5 && menu());
    for (int i = 0; i < 5; ++i) CHECK(!trial_brushes::lines[std::size_t(i)].chosen);
    CHECK(press("up") == "up" && get(TRIAL_CURSOR) == 4 && !menu() && press("down") == "none" && press("down") == "down" && get(TRIAL_CURSOR) == 0);
    menu(); CHECK(press("up") == "none" && menu() && press("cross") == "none" && pause_settings::page_open());
    trial_brushes::age = 2;                      // the mode does not draw its menu below the page
    CHECK(press("cross") == "none" && press("right") == "none" && shown() == "111 111" && picture().empty());
    drawn.clear(); ppu_context c = context(MODE, INFO); pause_settings::draw_page(&c, GUI);
    CHECK(words().compare(0, 14, "PICTURE|VSYNC|") == 0);
    press("circle"); press("circle"); menu();
    CHECK(!pause_settings::page_open() && press("start") == "start" && get(TRIAL_CURSOR) == 0);   // the mode keeps its cursor
    race(2, 1); menu(); trial_brushes::age = 2;
    CHECK(press("up") == "up" && get(TRIAL_CURSOR) == 4);                     // the menu went away two frames ago
    race(2, 1); menu(); memory[MODE + 0xB0C] = 1;
    CHECK(press("up") == "up" && get(TRIAL_CURSOR) == 4);                     // the buttons of the list of ghosts
    memory[MODE + 0xB0C] = 0;
    trial_brushes::begin(); drawn.clear(); pause_settings::draw_trial_word(&c, GUI); CHECK(drawn.empty() && trial_brushes::lines.empty());
    trial_brushes::age = 2;
}

// A page of twelve options stays in the 720 lines of the picture, and a short one stands where it did.
static void long_page() {
    const auto before = options[0];
    for (const int rows : {3, 12}) {
        options[0].assign(std::size_t(rows), {"ONE", {"OFF", "ON"}, 1});
        race(2); press("up"); press("cross"); press("cross");
        picture();
        CHECK(pause_settings::page_open() && !drawn.empty());
        if (drawn.empty()) return;
        CHECK(drawn[0].y >= 36 && (rows > 3 || drawn[0].y == 110));
        for (const Drawn& d : drawn) CHECK(d.y >= drawn[0].y && d.y + d.height <= 684 - 24);
        press("start");
    }
    for (const char* const name : {"12 LETTERS..", "THE NAME OF A DEVICE"}) {   // a long value gets a wider column and a shorter bar
        options[0] = {{"OUTPUT", {"OFF", name}, 1}};
        race(2); press("up"); press("cross"); press("cross");
        picture();
        CHECK(drawn.size() == 5 && drawn[1].width == (std::strlen(name) > 12 ? 500 : 560) && drawn[1].x + drawn[1].width / 2 == 640);
        CHECK(drawn[3].width == (std::strlen(name) > 12 ? 330 : 230) && drawn[2].width >= 150 && drawn[2].x + drawn[2].width == drawn[3].x);
        for (std::size_t i = 2; i < drawn.size(); ++i) CHECK(drawn[i].x >= drawn[1].x && drawn[i].x + drawn[i].width <= drawn[1].x + drawn[1].width);
        press("start");
    }
    options[0] = before;
}

// Where nobody has asked for it, nothing of it is there.
static void away() {
    for (const std::uint32_t screen : {0u, 1u, 3u, 4u, 5u}) {
        race(screen);
        CHECK(press("up") == "up" && press("cross") == "cross" && sounds.empty() && picture().empty());
    }
    on = false; race(2);
    CHECK(press("up") == "up" && get(CURSOR) == 3 && press("down") == "down" && sounds.empty() && picture().empty() && pause_settings::word() == pause_settings::Word::kAway);
    on = true;
    // The right stick moves the camera: the game shows no menu and takes no button but START.
    race(2); memory[CAMERA + 0x902] = 1;
    CHECK(press("up") == "up" && picture().empty());
    memory[CAMERA + 0x902] = 0; put(CURSOR, 0); press("up"); press("cross"); memory[CAMERA + 0x902] = 1;
    CHECK(pause_settings::page_open() && press("circle") == "none" && pause_settings::page_open() && picture().empty() && press("start") == "start" && !pause_settings::page_open());
    memory[CAMERA + 0x902] = 0;
    for (const std::uint32_t link : {std::uint32_t(HUD), std::uint32_t(SCENE + 0x4C)}) {   // nobody may look behind an empty pointer
        race(2); press("up");
        const std::uint32_t was = get(link);
        put(link, 0); put(0x4C, link == HUD ? std::uint32_t(OVERLAY) : 0u); memory[2 * 0x70 + 0x50] = 1;
        press("cross"); CHECK(pause_settings::page_open() && memory[2 * 0x70 + 0x50] == 1 && shown() == "101 111");
        put(link, was); put(0x4C, 0);
        press("start");
    }
    for (const std::uint32_t link : {0x10138D98u, 0x10138D48u}) {
        race(2);
        const std::uint32_t was = get(link);
        put(link, 0); CHECK(picture().empty() && pause_settings::word() == pause_settings::Word::kAway); put(link, was);
    }
    const std::uint32_t audio = get(0x10138D10), buttons = get(0x10138E00);
    put(0x10138D10, 0); race(2); CHECK(press("up") == "none" && sounds.empty());
    put(0x10138E00, 0); CHECK(press("cross") == "none" && !pause_settings::page_open());
    put(0x10138D10, audio); put(0x10138E00, buttons);
}

int main() {
    put(0x10138D98, HUD); put(0x10138D48, CONFIG); put(0x10138DA0, FLOW); put(0x10138D08, PLAYER); put(0x10138E00, BUTTONS); put(0x10138D10, AUDIO);
    put(0x10138E20, CAMERA); put(0x10138E40, GLOBALS); put(INFO, GUI); put(FLOW + 0x74, MODE); put(FLOW + 0x98, FONT);
    memory[GLOBALS + 0x6C] = 1;
    put(HUD + 0x664, ENTITIES); put(HUD + 0x668, ENTITIES + 3 * 0x94);
    put(HUD, SCENE); put(SCENE + 0x4C, OVERLAY); put(OVERLAY + 0x6C, NODES);
    // A text of the menu, a brush of the menu, a text of the race. A text is shown in its node, and its entity says 1 in any case.
    for (std::uint32_t i = 0; i < 3; ++i) { put(ENTITIES + 0x94 * i + 0x40, i < 2 ? 0x10 : 0x20); memory[ENTITIES + 0x94 * i + 0xC] = memory[NODES + 0x70 * i + 0x50] = 1; }
    put(ENTITIES + 0x44, 1); put(ENTITIES + 0x84, 2); put(ENTITIES + 2 * 0x94 + 0x44, 1);
    putf(PLAYER + 8, 0.3f); putf(PLAYER + 0xC, 0.78f); memory[PLAYER + 0x18] = 1;
    options[0] = {{"VSYNC", {"OFF", "ON"}, 1}, {"FPS LIMIT", {"OFF", "30", "60"}, 0}, {"RESOLUTION", {"720", "1080", "1440"}, 1}};
    options[1] = {{"OUTPUT", {"A DEVICE WITH A NAME THAT IS LONG"}, 0}};
    options[2] = {{"DEADZONE", {"0%", "25%", "50%", "75%", "100%"}, 1}};
    CHECK(pause_settings::event == motorstorm_pause_event);
    regular();
    page();
    held_button();
    trial();
    long_page(); away();
    if (bad) return 1;
    std::puts("pause settings: passed");
    return 0;
}
