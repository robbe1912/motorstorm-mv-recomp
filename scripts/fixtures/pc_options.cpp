// The main menu and the pages of SETUP of an authored game for src/motorstorm/pc_options_menu.cpp,
// src/motorstorm/options_pages.cpp and src/pc_options.cpp. No game data. The rows of words have the memory layout of
// evo::HorizontalSlideMenu, and the pages that of ToolboxState; each stand-in of a game function does what the function
// does with them.
#include "ppu_recomp.h"
#include "motorstorm/camera_motion.h"
#include "motorstorm/hud_place.h"
#include "motorstorm/shadow_distance.h"
#include "motorstorm/shadow_switch.h"
#include "motorstorm/menu_travel.h"
#include "motorstorm/options_pages.h"
#include "motorstorm/wreckreation_menu.h"
#include "pc_options.h"
#include "wreckreation.h"

#include <algorithm>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <map>
#include <string>
#include <vector>

void motorstorm_main_menu_entry(ppu_context*);
void motorstorm_main_menu_exit(ppu_context*);
void motorstorm_main_menu_update(ppu_context*);
void motorstorm_main_menu_accept(ppu_context*);
void motorstorm_menu_handle_event(ppu_context*);
void motorstorm_race_made(ppu_context*);
void motorstorm_race_gone(ppu_context*);
void motorstorm_setup_page(ppu_context*);
void motorstorm_setup_audio(ppu_context*);
void motorstorm_setup_controls(ppu_context*);
void motorstorm_setup_render(ppu_context*);
void motorstorm_setup_end(ppu_context*);

extern "C" thread_local void (*g_trampoline_fn)(void*);
thread_local void (*g_trampoline_fn)(void*) = nullptr;
extern "C" thread_local ppu_context* g_active_ctx;
thread_local ppu_context* g_active_ctx = nullptr;
static std::vector<std::uint8_t> memory(0x10200000);
extern "C" std::uint8_t* vm_base;
std::uint8_t* vm_base = memory.data();

static bool around;   // MS_MENU_TRAVEL: a new press goes on at the other end of a row
namespace menu_travel {
bool enabled() { return around; }
bool held() { return !around; }
bool turns() { return around; }
}  // namespace menu_travel

namespace {
enum : std::uint32_t { MENU = 0x44, CHOICE = 0x70, ACTIVE = 0x74, BEGIN = 0x50, END = 0x54, SELECTED = 0x60, ITEM = 0x4C, HELP = 0x1C, ON = 0x42, DOWN = 0x188 };
enum : std::uint32_t { STATE = 0x4000, ROW = 0x5000, OTHER = 0x6000, OTHER_ROW = 0x7000, AUDIO = 0x8000, CLIENT = 0x9000, STACK = 0x90000, HEAP = 0x100000 };
std::uint32_t heap = HEAP;
int bad, original_events, original_updates, base_updates, exits, appears;
std::vector<int> sounds, limits, syncs, looked_up;   // looked_up: the places in the list of the game that the first accept read
std::vector<std::string> scales, outputs;
int allowed, window_allowed, closed;
bool wreck;                         // MS_WRECKREATION
int left_for_wreck, back_from_wreck;
std::uint8_t online;                // whether the service is there
int placed = -1;                    // the word on which the game places its own row

std::uint32_t get(std::uint32_t a) { return std::uint32_t(memory[a]) << 24 | std::uint32_t(memory[a + 1]) << 16 | std::uint32_t(memory[a + 2]) << 8 | memory[a + 3]; }
void put(std::uint32_t a, std::uint32_t v) { for (int i = 0; i < 4; ++i) memory[a + i] = std::uint8_t(v >> (24 - 8 * i)); }
#define CHECK(x) do { if (!(x)) { std::fprintf(stderr, "FAIL line %d: %s\n", __LINE__, #x); ++bad; } } while (0)

std::uint32_t take(std::uint32_t bytes) { const std::uint32_t at = heap; heap += (bytes + 15) & ~15u; return at; }
void put_string(std::uint32_t at, const std::string& text) {      // up to 15 letters inside, else a pointer
    const bool inside = text.size() < 16;
    std::uint32_t to = at + 4;
    if (!inside) { to = take(std::uint32_t(text.size()) + 1); put(at + 4, to); }
    std::memcpy(&memory[to], text.c_str(), text.size() + 1);
    put(at + 0x14, std::uint32_t(text.size()));
    put(at + 0x18, inside ? 15 : std::uint32_t(text.size()) | 15);
}
std::string get_string(std::uint32_t at) {
    const std::uint32_t from = get(at + 0x18) > 15 ? get(at + 4) : at + 4;
    return std::string(reinterpret_cast<const char*>(&memory[from]), get(at + 0x14));
}
int size(std::uint32_t row) { return int((get(row + END) - get(row + BEGIN)) / ITEM); }
std::uint32_t item(std::uint32_t row, int i) { return get(row + BEGIN) + std::uint32_t(i) * ITEM; }
std::string words(std::uint32_t row) {
    std::string all;
    for (int i = 0; i < size(row); ++i)
        all += (i ? "|" : "") + get_string(item(row, i)) + (memory[item(row, i) + ON] ? "" : "-") +
               (get_string(item(row, i) + HELP).empty() ? "" : "(" + get_string(item(row, i) + HELP) + ")");
    return all;
}

// A function of the game may use every register that belongs to nobody, and the frame below its caller.
std::uint32_t caller_sp;
ppu_context outside;   // the registers of the game around the menu
void clobber(ppu_context* c) {
    g_active_ctx = c;   // as a function that calls through a pointer does
    CHECK(c->gpr[1] < caller_sp && c->gpr[1] >= caller_sp - 0x1000);
    for (int r = 4; r <= 12; ++r) c->gpr[r] = 0xDEAD0000u + r;
    const std::uint32_t sp = std::uint32_t(c->gpr[1]);
    put(sp + 0x10, 0x1111);                                          // the link register of the caller's frame
    for (std::uint32_t a = 0x30; a < 0x70; a += 4) put(sp + a, 0x2222);   // the save area of the parameters
    for (std::uint32_t a = 4; a < 0x400; a += 4) put(sp - a, 0x3333);
}
void add(std::uint32_t row, const std::string& text) {
    // The vector moves to a new place each time.
    const int count = size(row);
    const std::uint32_t fresh = take(std::uint32_t(count + 1) * ITEM);
    if (count) std::memcpy(&memory[fresh], &memory[get(row + BEGIN)], std::size_t(count) * ITEM);
    if (count) std::memset(&memory[get(row + BEGIN)], 0xEE, std::size_t(count) * ITEM);
    put(row + BEGIN, fresh);
    put(row + END, fresh + std::uint32_t(count + 1) * ITEM);
    const std::uint32_t it = item(row, count);
    std::memset(&memory[it], 0, ITEM);
    put_string(it, text);
    put_string(it + HELP, "");
    memory[it + ON] = 1;
}
void step(std::uint32_t row, int direction) {                         // to the next word that is on
    for (int i = int(get(row + SELECTED)) + direction; i >= 0 && i < size(row); i += direction)
        if (memory[item(row, i) + ON]) { put(row + SELECTED, std::uint32_t(i)); return; }
}
std::string letters(std::uint64_t address) { return reinterpret_cast<const char*>(&memory[std::uint32_t(address)]); }
void later(void* c) { appears += static_cast<ppu_context*>(c)->gpr[3] == ROW; }

// The pages of SETUP. Each state has a row in a group with its own name, and the manager keeps one row for each name.
enum : std::uint32_t { FIRST = 0xA000, SOUND = 0xB000, PAD = 0xC000, MANAGER = 0xD000, INFO = 0xE000 };
enum : std::uint32_t { NAME = 0x24, OWN = 0x78, WAITS = 0x84, NONE = 0xFFFFFFFF };                         // a state
enum : std::uint32_t { ITS_MANAGER = 0x8, GROUP = 0x28, MIDDLE = 0x74, LEVEL = 0x78, BETWEEN = 0x80, LOOK = 0x88, GONE = 0x9C, MARK = 0x41 };
std::map<std::string, std::uint32_t> groups;
std::vector<std::string> ended, drawn;
int setup_events, picked = -1;
void answer_later(void* c) { static_cast<ppu_context*>(c)->gpr[3] = 0x30; }

ppu_context context(std::uint32_t object, std::uint32_t argument = 0) {
    ppu_context c{};
    c.gpr[1] = caller_sp = STACK;
    g_active_ctx = &outside;
    c.gpr[2] = 0x77;
    c.gpr[3] = object;
    c.gpr[4] = argument;
    std::memset(&memory[STACK], 0xC3, 0x400);   // the frames of the callers
    return c;
}
void after() {
    CHECK(std::all_of(&memory[STACK], &memory[STACK + 0x400], [](std::uint8_t b) { return b == 0xC3; }));
    CHECK(!g_trampoline_fn && g_active_ctx == &outside);
}
std::uint32_t event(int code, std::uint32_t state = STATE) {
    ppu_context c = context(state, std::uint32_t(code));
    motorstorm_menu_handle_event(&c);
    after();
    return std::uint32_t(c.gpr[3]);
}
void enter() { ppu_context c = context(STATE); motorstorm_main_menu_entry(&c); after(); }
void update() { ppu_context c = context(STATE); motorstorm_main_menu_update(&c); after(); }
void leave() { ppu_context c = context(STATE); motorstorm_main_menu_exit(&c); after(); }
std::string content(const char* path) {
    std::string all;
    if (std::FILE* f = std::fopen(path, "rb")) { char b[256]; all.assign(b, std::fread(b, 1, sizeof b, f)); std::fclose(f); }
    return all;
}
const char* variable(const char* name) { const char* v = std::getenv(name); return v ? v : "unset"; }
const char* const GAME = "PLAY(Race now)|ONLINE-|EXTRAS|SETUP(A help text of more than fifteen letters)";
const char* const OURS = "PLAY(Race now)|ONLINE-|SETTINGS(A help text of more than fifteen letters)|EXTRAS|QUIT GAME";
const char* const ASKS = "QUIT GAME?|NO|YES";
enum { VSYNC, FPS_LIMIT, RESOLUTION, SHADOWS, REACH, FILTER, SMOOTH, MODE, SHAPE, HUD, BLUR, SHAKE };   // the page PICTURE
using pc_options::kAudio;
using pc_options::kControls;
using pc_options::kPicture;
// What the file has with the presets, but for the lines that are given.
std::string file_of(std::map<std::string, std::string> other = {}) {
    std::string all;
    for (const auto& [key, preset] : std::vector<std::pair<std::string, std::string>>{
             {"vsync", "1"}, {"fps_limit", "0"}, {"resolution", "1"}, {"shadows", "1"}, {"shadow_distance", "100"}, {"texture_filter", "1"}, {"anti_aliasing", "none"}, {"display_mode", "windowed"},
             {"aspect_ratio", "16:9"}, {"hud", "middle"}, {"motion_blur", "1"}, {"screen_shake", "1"}, {"deadzone_left", "25"}, {"deadzone_right", "25"}, {"output", ""}}) {
        const auto found = other.find(key);
        const std::string value = found == other.end() ? preset : found->second;
        if (key != "output" || !value.empty()) all += key + "=" + value + "\n";
    }
    return all;
}
}  // namespace

// The functions of the game.
void game_original_main_menu_entry(ppu_context* c) {
    if (!get(std::uint32_t(c->gpr[3]) + MENU)) put(std::uint32_t(c->gpr[3]) + MENU, ROW);   // made at the first visit
    const std::uint32_t row = get(std::uint32_t(c->gpr[3]) + MENU);
    put(row + BEGIN, 0); put(row + END, 0);
    for (const char* w : {"PLAY", "ONLINE", "EXTRAS", "SETUP"}) add(row, w);
    put_string(item(row, 0) + HELP, "Race now");
    put_string(item(row, 3) + HELP, "A help text of more than fifteen letters");
    memory[item(row, 1) + ON] = 0;
    placed = int(get(row + SELECTED));                                 // the row remembers its word
    memory[std::uint32_t(c->gpr[3]) + ACTIVE] = 1;
    put(std::uint32_t(c->gpr[3]) + CHOICE, 0xFFFFFFFFu);
    for (int r = 3; r <= 12; ++r) c->gpr[r] = 0xBAD;
}
void game_original_main_menu_exit(ppu_context* c) { ++exits; memory[std::uint32_t(c->gpr[3]) + ACTIVE] = 0; }
void game_original_main_menu_update(ppu_context* c) {
    ++original_updates;
    if (memory[std::uint32_t(c->gpr[3]) + ACTIVE]) memory[item(get(std::uint32_t(c->gpr[3]) + MENU), 1) + ON] = online;
}
void func_005354CC(ppu_context* c) { ++base_updates; CHECK(c->gpr[3] == STATE); }
// Looks up the event of the chosen word, in the list of the four words. The last part of it reads the selection.
void game_original_main_menu_accept(ppu_context* c) {
    CHECK(c->gpr[3] == STATE);
    g_trampoline_fn = [](void*) {
        const std::uint32_t chosen = get(get(STATE + MENU) + SELECTED);
        CHECK(chosen < 4);
        looked_up.push_back(int(chosen));
    };
}
void game_original_menu_handle_event(ppu_context* c) {
    const std::uint32_t state = std::uint32_t(c->gpr[3]), row = get(state + MENU);
    const int chosen_word = int(get(row + SELECTED));
    ++original_events;
    if (get(state + CHOICE) != 0xFFFFFFFFu) {                          // the event of a choice comes from a list of the four words
        put(state + CHOICE, get(state + CHOICE) - 1);
        const std::uint32_t events[] = {0x1F, 0x1C, 0x39, 0x34}, chosen = get(row + SELECTED);
        const bool now = get(state + CHOICE) == 0;
        if (now) put(state + CHOICE, 0xFFFFFFFFu);
        c->gpr[3] = !now ? 0x30 : chosen < 4 ? events[chosen] : 0xBAD;
        return;
    }
    switch (std::uint32_t(c->gpr[4])) {
    case 0: step(row, 1); break;
    case 0x3F: step(row, -1); break;
    case 4:
        put(state + CHOICE, 0x28);
        if (state == STATE && memory[STATE + ACTIVE]) {                 // the virtual function of the main menu
            ppu_context accept = *c;
            accept.gpr[4] = 0xBAD;
            motorstorm_main_menu_accept(&accept);
            if (g_trampoline_fn) { const auto next = g_trampoline_fn; g_trampoline_fn = nullptr; next(&accept); }   // the caller completes it
            CHECK(!g_trampoline_fn && get(row + SELECTED) == std::uint32_t(chosen_word));
        }
        break;
    case 0x30: c->gpr[3] = 0x2A; return;                               // idle for long: the demo starts
    }
    c->gpr[3] = 0x30;
}
void func_0047C518(ppu_context* c) { CHECK(c->gpr[3] == AUDIO); const int s = int(c->gpr[4]); clobber(c); sounds.push_back(s); }
void func_0058F9DC(ppu_context* c) { put(std::uint32_t(c->gpr[3]) + SELECTED, std::uint32_t(c->gpr[4])); clobber(c); }
void func_00593D98(ppu_context* c) {
    const std::uint32_t row = std::uint32_t(c->gpr[3]);
    if (size(row)) std::memset(&memory[get(row + BEGIN)], 0xEE, std::size_t(size(row)) * ITEM);
    put(row + BEGIN, 0); put(row + END, 0);
    clobber(c);
}
void func_00594000(ppu_context* c) { const std::uint32_t row = std::uint32_t(c->gpr[3]); const std::string t = letters(c->gpr[4]); clobber(c); add(row, t); }
void func_00591D0C(ppu_context* c) { const std::uint32_t it = item(std::uint32_t(c->gpr[3]), int(c->gpr[4])); const std::string t = letters(c->gpr[5]); clobber(c); put_string(it + HELP, t); }
void func_005978B0(ppu_context* c) { const std::uint32_t it = item(std::uint32_t(c->gpr[3]), int(c->gpr[4])); const std::string t = letters(c->gpr[5]); clobber(c); put_string(it, t); }
void func_00596958(ppu_context* c) {
    const std::uint64_t row = c->gpr[3];
    memory[std::uint32_t(row) + GONE] = 0;
    clobber(c);
    c->gpr[3] = row;
    g_trampoline_fn = later;   // ends with a tail call
}
void func_00590220(ppu_context* c) { memory[std::uint32_t(c->gpr[3]) + GONE] = 1; clobber(c); }
void func_0058F95C(ppu_context* c) { put(std::uint32_t(c->gpr[3]) + LOOK, std::uint32_t(c->gpr[4])); clobber(c); }
void func_005903D4(ppu_context* c) {   // of all words only this one
    const std::uint32_t row = std::uint32_t(c->gpr[3]); const int chosen = int(c->gpr[4]);
    CHECK(c->gpr[5] == 1);
    for (int i = 0; i < size(row); ++i) memory[item(row, i) + MARK] = i == chosen;
    clobber(c);
}
void func_00543418(ppu_context* c) {
    const std::uint32_t state = std::uint32_t(c->gpr[3]);
    if (!get(state + OWN)) {
        const std::string name = get_string(state + NAME);
        std::uint32_t& row = groups[name];
        if (!row) {
            row = take(0x100);
            std::memset(&memory[row], 0, 0x100);
            put(row + ITS_MANAGER, MANAGER);
            put_string(row + GROUP, name);
        }
        put(state + OWN, row);
    }
    clobber(c);
}
void func_0054E578(ppu_context* c) { put(get(std::uint32_t(c->gpr[3]) + OWN) + LEVEL, std::uint32_t(c->gpr[4])); clobber(c); }
void func_0057D340(ppu_context* c) { CHECK(c->gpr[3] == MANAGER); ended.push_back(get_string(std::uint32_t(c->gpr[4]))); clobber(c); }
void func_005816DC(ppu_context* c) {
    CHECK(c->gpr[3] == MANAGER);
    const std::string name = get_string(std::uint32_t(c->gpr[4]));
    CHECK(groups.count(name) == 1 && !ended.empty() && ended.back() == name);
    std::memset(&memory[groups[name]], 0xEE, 0x100);
    groups.erase(name);
    clobber(c);
}
void func_0057D50C(ppu_context* c) { CHECK(c->gpr[3] == MANAGER); drawn.push_back("process " + get_string(std::uint32_t(c->gpr[4]))); clobber(c); }
void func_00580FEC(ppu_context* c) { CHECK(c->gpr[3] == MANAGER); drawn.push_back("render " + get_string(std::uint32_t(c->gpr[4]))); clobber(c); }

// The states of SETUP: the words of the game, and the event of a choice after some frames.
static void game_page(ppu_context* c, std::initializer_list<const char*> texts) {
    const std::uint32_t state = std::uint32_t(c->gpr[3]);
    ppu_context own = *c;
    own.gpr[1] -= 0x200;
    func_00543418(&own);
    g_active_ctx = &outside;   // the game has one set of registers for both
    const std::uint32_t row = get(state + OWN);
    put(row + BEGIN, 0); put(row + END, 0);
    for (const char* text : texts) add(row, text);
    put(row + SELECTED, 0);
    put(row + MIDDLE, 0x1234); put(row + BETWEEN, 0x5678);
    put(state + WAITS, NONE);
    for (int r = 3; r <= 12; ++r) c->gpr[r] = 0xBAD;
}
void game_original_setup_page(ppu_context* c) { game_page(c, {"SOUND", "CONTROLLER"}); }
void game_original_setup_audio(ppu_context* c) { game_page(c, {"SOUND VOLUME", "MUSIC VOLUME", "MUSIC PLAYLIST"}); }
void game_original_setup_controls(ppu_context* c) { game_page(c, {"CONFIGURATION", "INVERT CAMERA CONTROL", "MOTION SENSOR"}); }
void game_original_setup_render(ppu_context* c) { CHECK(c->gpr[4] == INFO); drawn.push_back("game"); for (int r = 3; r <= 12; ++r) c->gpr[r] = 0xBAD; }
void game_original_setup_end(ppu_context* c) {
    const std::uint32_t state = std::uint32_t(c->gpr[3]);
    groups.erase(get_string(state + NAME));
    put(state + OWN, 0);
    for (int r = 3; r <= 12; ++r) c->gpr[r] = 0xBAD;
}
static void game_setup_event(ppu_context* c) {
    const std::uint32_t state = std::uint32_t(c->gpr[3]), code = std::uint32_t(c->gpr[4]), row = get(state + OWN);
    ++setup_events;
    if (get(state + WAITS) != NONE) {
        put(state + WAITS, get(state + WAITS) - 1);
        if (!get(state + WAITS)) { put(state + WAITS, NONE); c->gpr[3] = 0x2F; } else c->gpr[3] = 0x30;
        return;
    }
    if (code == 0) step(row, 1);
    if (code == 0x3F) step(row, -1);
    if (code == 4) { picked = int(get(row + SELECTED)); put(state + WAITS, 3); }
    for (int r = 3; r <= 12; ++r) c->gpr[r] = 0xBAD;
    g_trampoline_fn = answer_later;
}
static int races, race_ends;
void game_original_race_made(ppu_context*) { ++races; }
void game_original_race_gone(ppu_context*) { ++race_ends; }
// The pages of WRECKREATION.
bool wreckreation::enabled() { return wreck; }
void wreckreation_leave_menu() { ++left_for_wreck; }
void wreckreation_back_in_menu(const ppu_context* c) { ++back_from_wreck; CHECK(c->gpr[1] == STACK); }
// The runtime.
extern "C" void cellGcm_set_flip_limit_fps(unsigned fps) { limits.push_back(int(fps)); }
extern "C" void rsx_d3d12_set_vsync(int on) { syncs.push_back(on); }
extern "C" void rsx_d3d12_allow_vsync_change(void) { ++allowed; }
static std::string refused;   // the scales that this run cannot have, with a space behind each
extern "C" int rsx_d3d12_set_res_scale(const char* text) {
    if (refused.find(std::string(text) + " ") != std::string::npos) return -1;
    scales.push_back(std::string("picture ") + text); return 0;
}
extern "C" int rsx_d3d12_set_shadow_scale(const char* text) { scales.push_back(std::string("shadows ") + text); return 0; }
extern "C" int rsx_d3d12_set_anisotropy(const char* text) { scales.push_back(std::string("filter ") + text); return 0; }
extern "C" int rsx_d3d12_set_post_aa(const char* text) { scales.push_back(std::string("edges ") + text); return 0; }
extern "C" void rsx_d3d12_allow_window_change(void) { ++window_allowed; }
extern "C" int rsx_d3d12_set_display_mode(const char* text) { scales.push_back(std::string("mode ") + text); return 0; }
extern "C" int rsx_d3d12_set_aspect(const char* text) { scales.push_back(std::string("shape ") + text); return 0; }
extern "C" void rsx_d3d12_close_window(void) { ++closed; }
extern "C" void cellPad_set_stick_deadzone(int right, int percent) { scales.push_back((right ? "right " : "left ") + std::to_string(percent)); }
typedef struct { char id[128]; char name[128]; } CellAudioOutputName;
static int devices = 3;
extern "C" int cellAudio_list_outputs(CellAudioOutputName* list, int max) {
    const char* const all[][2] = {{"id-1", "Speakers (Caf\xC3\xA9)"}, {"id-2", "\xE9\x9F\xB3"}, {"id-3", "A device with a name of more than forty letters"}};
    CHECK(max >= devices);
    for (int i = 0; i < devices; ++i) { std::strcpy(list[i].id, all[i][0]); std::strcpy(list[i].name, all[i][1]); }
    return devices;
}
extern "C" void cellAudio_choose_output(const char* id) { outputs.push_back(id); }

static void set_up() {
    put(STATE + MENU, 0);
    put(OTHER + MENU, OTHER_ROW);
    put(OTHER + CHOICE, 0xFFFFFFFFu);
    put(0x10138D10, AUDIO);
    put(0x10138E00, CLIENT);
    pc_options::load();
}

// The states of SETUP get their events through menu_travel.cpp, which asks the pages first.
static std::uint32_t setup(std::uint32_t state, int code) {
    ppu_context c = context(state, std::uint32_t(code));
    if (!options_pages_event(&c, game_setup_event)) {
        CHECK(c.gpr[3] == state && c.gpr[4] == std::uint32_t(code) && !g_trampoline_fn);
        game_setup_event(&c);
        while (g_trampoline_fn) { const auto next = g_trampoline_fn; g_trampoline_fn = nullptr; next(&c); }
    }
    after();
    return std::uint32_t(c.gpr[3]);
}
static void show_page(void (*function)(ppu_context*), std::uint32_t state) { ppu_context c = context(state); function(&c); after(); }
static std::vector<std::string> picture(std::uint32_t state) {
    drawn.clear();
    ppu_context c = context(state, INFO);
    motorstorm_setup_render(&c);
    after();
    return drawn;
}
static void race(bool there) { ppu_context c = context(0x9000); (there ? motorstorm_race_made : motorstorm_race_gone)(&c); }
static std::string now(pc_options::Page page, int option) { return pc_options::values(page, option)[std::size_t(pc_options::current(page, option))]; }

// Without MS_PC_OPTIONS the menu is the one of the game.
static void off() {
    CHECK(!pc_options::enabled() && !allowed && !window_allowed && limits.empty());
    for (const char* name : {"RSX_VSYNC", "GCM_FLIP_LIMIT_FPS", "RSX_RES_SCALE", "RSX_SHADOW_SCALE", "MS_SHADOW_DISTANCE", "RSX_ANISO", "RSX_POST_AA", "RSX_DISPLAY_MODE", "RSX_ASPECT", "MS_HUD_PLACE", "MS_MOTION_BLUR", "MS_SCREEN_SHAKE",
                             "PAD_DEADZONE_LEFT", "PAD_DEADZONE_RIGHT", "AUDIO_OUTPUT"}) CHECK(!std::strcmp(variable(name), "unset"));
    enter(); update();
    CHECK(words(ROW) == GAME && original_updates == 1 && !appears);
    CHECK(event(4) == 0x30 && original_events == 1 && get(STATE + CHOICE) == 0x28);
    leave();
    CHECK(exits == 1);
    race(true); race(false);
    CHECK(races == 1 && race_ends == 1 && limits.empty());
    show_page(motorstorm_setup_page, FIRST); show_page(motorstorm_setup_audio, SOUND); show_page(motorstorm_setup_controls, PAD);
    CHECK(words(get(FIRST + OWN)) == "SOUND|CONTROLLER" && words(get(SOUND + OWN)) == "SOUND VOLUME|MUSIC VOLUME|MUSIC PLAYLIST");
    CHECK(words(get(PAD + OWN)) == "CONFIGURATION|INVERT CAMERA CONTROL|MOTION SENSOR");
    CHECK(setup(FIRST, 4) == 0x30 && picked == 0 && setup_events == 1 && sounds.empty());
    CHECK((picture(FIRST) == std::vector<std::string>{"game"}));
    show_page(motorstorm_setup_end, FIRST);
    CHECK(ended.empty() && !get(FIRST + OWN));
}

static std::uint32_t choose() {   // the accept button, and the calls until the choice acts
    CHECK(event(4) == 0x30 && get(STATE + CHOICE) == 0x28);
    std::uint32_t out = 0x30;
    for (int i = 0; i < 0x28; ++i) { CHECK(out == 0x30); out = event(0x30); }
    CHECK(get(STATE + CHOICE) == 0xFFFFFFFFu);
    return out;
}

// SETTINGS stands in front of EXTRAS, and QUIT GAME is the last word. The game still knows its own order.
static void menu() {
    enter();
    CHECK(words(ROW) == OURS && get(ROW + SELECTED) == 0 && appears == 1);
    update();
    CHECK(original_updates == 1 && !base_updates);
    // Another menu of the game works as before.
    add(OTHER_ROW, "BACK");
    put(OTHER_ROW + SELECTED, 4);
    CHECK(event(4, OTHER) == 0x30 && original_events == 1 && get(OTHER + CHOICE) == 0x28);
    put(OTHER + CHOICE, 0xFFFFFFFFu);
    CHECK(event(0x30) == 0x2A && original_events == 2 && sounds.empty());      // the demo of the game
    CHECK(choose() == 0x1F && get(ROW + SELECTED) == 0);
    event(0);                                                                   // ONLINE is off
    CHECK(get(ROW + SELECTED) == 2 && choose() == 0x34 && get(ROW + SELECTED) == 2);
    leave(); enter();
    CHECK(words(ROW) == OURS && placed == 3 && get(ROW + SELECTED) == 2 && exits == 1);
    event(0);
    CHECK(get(ROW + SELECTED) == 3 && choose() == 0x39 && get(ROW + SELECTED) == 3);
    leave(); enter();
    CHECK(words(ROW) == OURS && placed == 2 && get(ROW + SELECTED) == 3);
    // A choice that waits for its moment goes on, on our word too.
    put(ROW + SELECTED, 4);
    put(STATE + CHOICE, 5);
    const int before = original_events;
    CHECK(event(4) == 0x30 && original_events == before + 1 && get(STATE + CHOICE) == 4 && sounds.empty() && words(ROW) == OURS);
    // After the exit the menu is no longer ours.
    put(STATE + CHOICE, 0xFFFFFFFFu);
    leave();
    event(4);
    CHECK(original_events == before + 2 && get(STATE + CHOICE) == 0x28 && sounds.empty());
    appears = 0;
    enter();
    CHECK(words(ROW) == OURS && placed == 3 && get(ROW + SELECTED) == 4 && appears == 1);    // the game has no word behind the fourth
    CHECK(event(0) == 0x30 && words(ROW) == OURS && sounds.empty());           // only the accept button opens the question
}

// QUIT GAME asks first, and only YES closes the window.
static void question() {
    enter();
    for (int i = 0; i < 3; ++i) event(0);
    CHECK(get(ROW + SELECTED) == 4 && original_events == 3 && sounds.empty());
    appears = 0;
    CHECK(event(4) == 0x30 && original_events == 3 && words(ROW) == ASKS && get(ROW + SELECTED) == 1 && appears == 1);
    CHECK((sounds == std::vector<int>{1}) && !closed && get(STATE + CHOICE) == 0xFFFFFFFFu);
    // The accept button is still down, and a direction held since before the question gives its event again.
    CHECK(event(0) == 0x30 && event(4) == 0x30 && get(ROW + SELECTED) == 1 && words(ROW) == ASKS);
    put(CLIENT + DOWN, 0x0040); update();
    CHECK(event(0) == 0x30 && event(4) == 0x30 && get(ROW + SELECTED) == 1);
    put(CLIENT + DOWN, 0x2000); update();
    CHECK(event(0) == 0x30 && event(4) == 0x30 && get(ROW + SELECTED) == 1);
    CHECK(words(ROW) == ASKS && !closed && original_events == 3 && (sounds == std::vector<int>{1}));
    put(CLIENT + DOWN, 0x00010200); update();                          // another button, and the upper half: no matter
    CHECK(!original_updates && base_updates == 3);
    CHECK(event(0x30) == 0x30 && original_events == 3);               // no demo while the question stands
    CHECK(event(4, OTHER) == 0x30 && original_events == 4 && words(ROW) == ASKS);   // the other menu is not ours
    CHECK(event(0x3F) == 0x30 && get(ROW + SELECTED) == 1);           // left of NO is only the question
    CHECK(event(0) == 0x30 && get(ROW + SELECTED) == 2 && event(0) == 0x30 && get(ROW + SELECTED) == 2);
    CHECK(event(0x3F) == 0x30 && get(ROW + SELECTED) == 1 && !closed);
    around = true;                                                    // from one answer to the other, and never to the question
    CHECK(event(0x3F) == 0x30 && get(ROW + SELECTED) == 2 && event(0) == 0x30 && get(ROW + SELECTED) == 1);
    CHECK(event(0) == 0x30 && get(ROW + SELECTED) == 2 && event(0x3F) == 0x30 && get(ROW + SELECTED) == 1 && !closed);
    around = false;
    // NO, and the back button, bring the words of the game back: the same texts, help texts and states, on our word.
    CHECK(event(4) == 0x30 && words(ROW) == OURS && get(ROW + SELECTED) == 4 && !closed);
    CHECK((sounds == std::vector<int>{1, 2}) && appears == 2);
    event(4);                                                          // held again: only the back button acts
    CHECK(event(0) == 0x30 && get(ROW + SELECTED) == 1);
    CHECK(event(8) == 0x30 && words(ROW) == OURS && get(ROW + SELECTED) == 4 && !closed);
    event(4); update(); event(0);
    CHECK(words(ROW) == ASKS && get(ROW + SELECTED) == 2);
    CHECK(event(8) == 0x30 && words(ROW) == OURS && get(ROW + SELECTED) == 4 && !closed);
    CHECK((sounds == std::vector<int>{1, 2, 1, 2, 1, 2}));
    update();
    CHECK(original_updates == 1);
    // YES.
    put(0x10138E00, 0);                                               // without a pad nothing can be held
    event(4); update(); event(0);
    CHECK(event(4) == 0x30 && closed == 1 && words(ROW) == ASKS);
    CHECK((sounds == std::vector<int>{1, 2, 1, 2, 1, 2, 1, 1}));
    CHECK(scales.empty() && syncs.empty() && (limits == std::vector<int>{0}));
    // Out of the menu with the question open, and in again.
    leave();
    enter();
    CHECK(words(ROW) == OURS && exits == 1);
    update();
    CHECK(original_updates == 2);
}

// WRECKREATION stands behind PLAY. The game counts without it.
static void wreckreation_word(bool alone) {
    const std::string row = alone ? "PLAY(Race now)|WRECKREATION|ONLINE-|EXTRAS|SETUP(A help text of more than fifteen letters)"
                                  : "PLAY(Race now)|WRECKREATION|ONLINE-|SETTINGS(A help text of more than fifteen letters)|EXTRAS|QUIT GAME";
    const std::uint32_t third = alone ? 0x39 : 0x34, fourth = alone ? 0x34 : 0x39;
    CHECK(pc_options::enabled() == !alone);
    enter();
    CHECK(words(ROW) == row && get(ROW + SELECTED) == 0 && back_from_wreck == 1 && !left_for_wreck);
    update();
    CHECK(words(ROW) == row);
    online = 1;
    update();
    CHECK(words(ROW).find("|WRECKREATION|ONLINE|") != std::string::npos);
    online = 0;
    update();
    CHECK(words(ROW) == row);
    // Each word of the game sends its own event, and ours that of the hidden mode.
    CHECK(choose() == 0x1F && !left_for_wreck);
    event(0);
    CHECK(get(ROW + SELECTED) == 1 && choose() == 0x22 && left_for_wreck == 1 && get(ROW + SELECTED) == 1);
    event(0);
    CHECK(get(ROW + SELECTED) == 3 && choose() == third);
    event(0);
    CHECK(get(ROW + SELECTED) == 4 && choose() == fourth && left_for_wreck == 1 && get(ROW + SELECTED) == 4);
    put(ROW + SELECTED, 2);                                            // ONLINE, as if the console had a network
    CHECK(choose() == 0x1C && get(ROW + SELECTED) == 2);
    CHECK((looked_up == (alone ? std::vector<int>{0, 2, 3, 1} : std::vector<int>{0, 3, 2, 1})));                // WRECKREATION has no event in the list
    put(ROW + SELECTED, 4);
    // Away, and back on the same word.
    put(ROW + SELECTED, 1);
    leave();
    const int updates = original_updates;
    std::memset(&memory[get(ROW + BEGIN)], 0xEE, 8);
    const std::uint8_t sample = memory[item(ROW, 2) + ON] = 0x5A;
    update();
    CHECK(original_updates == updates + 1 && memory[item(ROW, 2) + ON] == sample);
    enter();
    CHECK(words(ROW) == row && placed == 1 && get(ROW + SELECTED) == 1 && back_from_wreck == 2);
    put(ROW + SELECTED, 4);
    leave(); enter();
    CHECK(placed == (alone ? 3 : 2) && get(ROW + SELECTED) == 4 && words(ROW) == row);
    event(0);
    if (alone) { CHECK(get(ROW + SELECTED) == 4 && limits.empty()); return; }
    // Our last word is still there, and its question goes back to it.
    CHECK(get(ROW + SELECTED) == 5 && event(4) == 0x30 && words(ROW) == ASKS && event(8) == 0x30 && words(ROW) == row && get(ROW + SELECTED) == 5);
    leave(); enter();
    CHECK(placed == 3 && get(ROW + SELECTED) == 5 && words(ROW) == row);
}

// The options themselves: the game changes at once, and the file is written.
static void options(const char* file) {
    CHECK(pc_options::enabled() && allowed == 1 && window_allowed == 1 && (limits == std::vector<int>{0}));
    const char* const presets[][2] = {{"RSX_VSYNC", "1"}, {"GCM_FLIP_LIMIT_FPS", "0"}, {"RSX_RES_SCALE", "1"}, {"RSX_SHADOW_SCALE", "1"}, {"MS_SHADOW_DISTANCE", "100"}, {"RSX_ANISO", "1"}, {"RSX_POST_AA", "none"},
        {"RSX_DISPLAY_MODE", "windowed"}, {"RSX_ASPECT", "16:9"}, {"MS_HUD_PLACE", "middle"}, {"MS_MOTION_BLUR", "1"}, {"MS_SCREEN_SHAKE", "1"}, {"PAD_DEADZONE_LEFT", "25"}, {"PAD_DEADZONE_RIGHT", "25"}, {"AUDIO_OUTPUT", "unset"}};
    for (const auto& preset : presets) CHECK(!std::strcmp(variable(preset[0]), preset[1]));
    CHECK(pc_options::count(kPicture) == 12 && pc_options::count(kAudio) == 1 && pc_options::count(kControls) == 2 && !hud_place::edges());
    const char* const labels[] = {"VSYNC ON", "FPS LIMIT", "RESOLUTION", "SHADOWS", "SHADOW DISTANCE", "TEXTURE FILTER", "ANTI-ALIASING", "DISPLAY MODE", "ASPECT RATIO", "HUD MIDDLE", "MOTION BLUR ON", "SCREEN SHAKE ON"};
    for (int i = 0; i < 12; ++i) CHECK(pc_options::word(kPicture, i) == labels[i] && pc_options::two(kPicture, i) == (i == VSYNC || i >= HUD));
    CHECK(pc_options::word(kControls, 0) == "LEFT STICK DEADZONE" && pc_options::word(kControls, 1) == "RIGHT STICK DEADZONE" && !pc_options::two(kControls, 0));
    CHECK(pc_options::word(kAudio, 0) == "OUTPUT" && !pc_options::two(kAudio, 0));
    pc_options::choose(kPicture, VSYNC, 0);
    CHECK((syncs == std::vector<int>{0}) && pc_options::word(kPicture, VSYNC) == "VSYNC OFF" && content(file) == file_of({{"vsync", "0"}}));
    pc_options::choose(kPicture, VSYNC, 1);
    CHECK((syncs == std::vector<int>{0, 1}) && content(file) == file_of() && scales.empty());
    // Each value of the others, as the menu and as the file name it.
    const struct { pc_options::Page page; int option; const char *key, *call; std::vector<std::pair<std::string, std::string>> values; } all[] = {
        {kPicture, RESOLUTION, "resolution", "picture ", {{"720", "1"}, {"800", "10/9"}, {"1080", "1.5"}, {"1440", "2"}, {"2160", "3"}}},
        {kPicture, SHADOWS, "shadows", "shadows ", {{"OFF", "off"}, {"NORMAL", "1"}, {"HIGH", "2"}, {"ULTRA", "4"}}},
        {kPicture, FILTER, "texture_filter", "filter ", {{"NORMAL", "1"}, {"4X", "4"}, {"8X", "8"}, {"16X", "16"}}},
        {kPicture, SMOOTH, "anti_aliasing", "edges ", {{"NONE", "none"}, {"MSAA", "0"}, {"MSAA + FXAA", "fxaa"}, {"MSAA + SMAA", "smaa"}, {"FXAA", "fxaa-only"}, {"SMAA", "smaa-only"}}},
        {kPicture, MODE, "display_mode", "mode ", {{"WINDOWED", "windowed"}, {"BORDERLESS", "borderless"}, {"EXCLUSIVE", "exclusive"}}},
        {kPicture, SHAPE, "aspect_ratio", "shape ", {{"4:3", "4:3"}, {"16:10", "16:10"}, {"16:9", "16:9"}, {"21:9", "21:9"}, {"32:9", "32:9"}}},
    };
    for (const auto& one : all) {
        const std::vector<std::string> names = pc_options::values(one.page, one.option);
        const int preset = pc_options::current(one.page, one.option);
        CHECK(names.size() == one.values.size());
        for (std::size_t i = 0; i < names.size(); ++i) {
            pc_options::choose(one.page, one.option, int(i));
            CHECK(names[i] == one.values[i].first && now(one.page, one.option) == names[i] && shadow_switch::on() == (names[i] != "OFF") && scales.back() == one.call + one.values[i].second);
            CHECK(content(file) == file_of({{one.key, one.values[i].second}}));
        }
        pc_options::choose(one.page, one.option, preset);
        CHECK(content(file) == file_of());
    }
    CHECK((pc_options::values(kPicture, REACH) == std::vector<std::string>{"100%", "200%", "400%", "1000%"}) && now(kPicture, REACH) == "100%");
    for (const int i : {3, 2, 1, 0}) {
        const std::string name = pc_options::values(kPicture, REACH)[std::size_t(i)], value = name.substr(0, name.size() - 1);
        pc_options::choose(kPicture, REACH, i);
        CHECK(shadow_distance::percent() == std::stoi(value) && now(kPicture, REACH) == name && content(file) == file_of({{"shadow_distance", value}}));
    }
    const char* const keys[] = {"deadzone_left", "deadzone_right"};
    for (int stick = 0; stick < 2; ++stick) {
        const std::vector<std::string> parts = pc_options::values(kControls, stick);
        CHECK(parts.size() == 21 && now(kControls, stick) == "25%");
        for (int i = 0; i < 21; ++i) {
            const std::string part = std::to_string(5 * i);
            pc_options::choose(kControls, stick, i);
            CHECK(parts[std::size_t(i)] == part + "%" && scales.back() == (stick ? "right " : "left ") + part && content(file) == file_of({{keys[stick], part}}));
        }
        pc_options::choose(kControls, stick, 5);
    }
    pc_options::choose(kPicture, HUD, 1);
    CHECK(hud_place::edges() && pc_options::word(kPicture, HUD) == "HUD EDGES" && content(file) == file_of({{"hud", "edges"}}));
    pc_options::choose(kPicture, BLUR, 0);
    CHECK(!camera_motion::blur.on() && camera_motion::shake.on() && pc_options::word(kPicture, BLUR) == "MOTION BLUR OFF" &&
          content(file) == file_of({{"hud", "edges"}, {"motion_blur", "0"}}));
    pc_options::choose(kPicture, BLUR, 1);
    pc_options::choose(kPicture, SHAKE, 0);
    CHECK(camera_motion::blur.on() && !camera_motion::shake.on() && content(file) == file_of({{"hud", "edges"}, {"screen_shake", "0"}}));
    pc_options::choose(kPicture, SHAKE, 1);
    CHECK(camera_motion::shake.on());
    pc_options::choose(kPicture, HUD, 0);
    CHECK(!hud_place::edges() && (limits == std::vector<int>{0}) && syncs.size() == 2 && outputs.empty());
}

// The limit holds in a race. The menus go on by 1/60 s in each frame, so they keep 60.
static void limit() {
    CHECK((pc_options::values(kPicture, FPS_LIMIT) == std::vector<std::string>{"OFF", "30", "60", "90", "120", "144", "165"}));
    CHECK((limits == std::vector<int>{60}) && now(kPicture, FPS_LIMIT) == "30" && !std::strcmp(variable("GCM_FLIP_LIMIT_FPS"), "30"));   // from the file
    race(true);
    CHECK(limits.back() == 30 && races == 1);
    pc_options::choose(kPicture, FPS_LIMIT, 0);
    CHECK(limits.back() == 0);
    race(false);
    CHECK(limits.back() == 0 && race_ends == 1);
    const int menus[] = {0, 60, 60, 90, 120, 144, 165}, races_of[] = {0, 30, 60, 90, 120, 144, 165};
    for (int i = 0; i < 7; ++i) {
        pc_options::choose(kPicture, FPS_LIMIT, i);
        CHECK(limits.back() == menus[i]);
        race(true);
        CHECK(limits.back() == races_of[i]);
        race(false);
        CHECK(limits.back() == menus[i]);
    }
}

// The pages: the options stand in rows above the one of the game, and the state of the game stays the same.
static std::uint32_t above(std::uint32_t state, int level) {
    char name[16];
    std::snprintf(name, sizeof name, "PC%08X%d", unsigned(state), level);
    return groups.count(name) ? groups[name] : 0;
}
static int marked(std::uint32_t row) {
    int found = -1;
    for (int i = 0; i < size(row); ++i) if (memory[item(row, i) + MARK]) found = found == -1 ? i : -2;
    return found;
}
static void pages(const char* file) {
    show_page(motorstorm_setup_page, FIRST);
    const std::uint32_t first = get(FIRST + OWN);
    CHECK(words(first) == "PICTURE|AUDIO|CONTROLS" && get(first + SELECTED) == 0 && groups.size() == 1);
    CHECK((picture(FIRST) == std::vector<std::string>{"game"}));
    // PICTURE opens the row of the options.
    CHECK(setup(FIRST, 4) == 0x30 && !setup_events && (sounds == std::vector<int>{1}));
    const std::uint32_t list = above(FIRST, 1);
    CHECK(list && list != first && groups.size() == 2 && get(FIRST + OWN) == first && get_string(FIRST + NAME) == "the page of the first state");
    CHECK(words(list) == "VSYNC ON|FPS LIMIT|RESOLUTION|SHADOWS|SHADOW DISTANCE|TEXTURE FILTER|ANTI-ALIASING|DISPLAY MODE|ASPECT RATIO|HUD MIDDLE|MOTION BLUR ON|SCREEN SHAKE ON");
    CHECK(get(list + LEVEL) == 1 && get(list + LOOK) == 0 && !memory[list + GONE] && get(list + SELECTED) == 0 && marked(list) == -1);
    CHECK(get(first + LOOK) == 2 && get(list + MIDDLE) == 0x1234 && get(list + BETWEEN) == 0x5678 && words(first) == "PICTURE|AUDIO|CONTROLS");
    CHECK((picture(FIRST) == std::vector<std::string>{"game", "process PC0000A0001", "render PC0000A0001"}) && (picture(SOUND) == std::vector<std::string>{"game"}));
    // A choice of two changes at once, in its place.
    CHECK(setup(FIRST, 4) == 0x30 && words(list).rfind("VSYNC OFF|FPS LIMIT|", 0) == 0 && (syncs == std::vector<int>{0}) && content(file) == file_of({{"vsync", "0"}}));
    CHECK(setup(FIRST, 4) == 0x30 && words(list).rfind("VSYNC ON|FPS LIMIT|", 0) == 0 && !above(FIRST, 2) && sounds.size() == 3);
    // The others open their values. The game moves the row that is open.
    CHECK(setup(FIRST, 0) == 0x30 && setup_events == 1 && get(list + SELECTED) == 1 && get(first + SELECTED) == 0 && get(FIRST + OWN) == first);
    CHECK(setup(FIRST, 0) == 0x30 && setup(FIRST, 4) == 0x30 && sounds.size() == 4);
    const std::uint32_t values = above(FIRST, 2);
    CHECK(values && words(values) == "720|800|1080|1440|2160" && get(values + SELECTED) == 0 && marked(values) == 0 && get(values + LEVEL) == 2);
    CHECK(get(values + LOOK) == 0 && get(list + LOOK) == 2 && get(first + LOOK) == 2 && picture(FIRST).size() == 5);
    CHECK(setup(FIRST, 0) == 0x30 && setup(FIRST, 0) == 0x30 && setup(FIRST, 0x3F) == 0x30 && get(values + SELECTED) == 1 && get(list + SELECTED) == 2 && scales.empty());
    CHECK(setup(FIRST, 0x30) == 0x30 && setup(FIRST, 6) == 0x30 && setup_events == 5 && !memory[values + GONE]);
    CHECK(setup(FIRST, 4) == 0x30 && (scales == std::vector<std::string>{"picture 10/9"}) && content(file) == file_of({{"resolution", "10/9"}}));
    CHECK(memory[values + GONE] && !memory[list + GONE] && get(list + LOOK) == 0 && get(first + LOOK) == 2 && get(list + SELECTED) == 2);
    // Once more: the row starts on the value, and the back button changes nothing.
    CHECK(setup(FIRST, 4) == 0x30 && above(FIRST, 2) == values && !memory[values + GONE] && get(values + SELECTED) == 1 && marked(values) == 1 && groups.size() == 3);
    const std::size_t heard = sounds.size();
    CHECK(setup(FIRST, 0) == 0x30 && setup(FIRST, 8) == 0x30 && memory[values + GONE] && scales.size() == 1 && sounds.size() == heard + 1 && sounds.back() == 2);
    setup(FIRST, 0); setup(FIRST, 4);
    CHECK(words(values) == "OFF|NORMAL|HIGH|ULTRA" && get(values + SELECTED) == 1);
    setup(FIRST, 8);
    CHECK(setup(FIRST, 8) == 0x30 && memory[list + GONE] && get(first + LOOK) == 0 && sounds.back() == 2);
    // The words of the game: it counts without ours.
    const int before = setup_events;
    CHECK(setup(FIRST, 0) == 0x30 && get(first + SELECTED) == 1 && setup(FIRST, 4) == 0x30 && picked == 0 && get(first + SELECTED) == 1 && get(FIRST + WAITS) == 3);
    CHECK(setup(FIRST, 4) == 0x30 && setup(FIRST, 4) == 0x30 && setup(FIRST, 4) == 0x2F && setup_events == before + 5 && memory[list + GONE]);
    CHECK(setup(FIRST, 0) == 0x30 && setup(FIRST, 4) == 0x30 && picked == 1 && get(first + SELECTED) == 2);
    put(FIRST + WAITS, NONE);
    CHECK(setup(FIRST, 8) == 0x30 && setup_events == before + 8);
    put(first + SELECTED, 0);
    put(FIRST + WAITS, 2);
    CHECK(setup(FIRST, 4) == 0x30 && setup_events == before + 9 && memory[list + GONE]);   // a choice of the game waits
    put(FIRST + WAITS, NONE);

    // AUDIO: OUTPUT is behind the words of the game.
    show_page(motorstorm_setup_audio, SOUND);
    const std::uint32_t sound = get(SOUND + OWN);
    CHECK(words(sound) == "EFFECTS|MUSIC|PLAYLIST|OUTPUT");
    for (int i = 0; i < 3; ++i) {
        CHECK(setup(SOUND, 4) == 0x30 && picked == i && get(SOUND + WAITS) == 3);
        put(SOUND + WAITS, NONE);
        setup(SOUND, 0);
    }
    CHECK(get(sound + SELECTED) == 3 && setup(SOUND, 4) == 0x30 && get(SOUND + WAITS) == NONE);
    const std::uint32_t outs = above(SOUND, 2);
    CHECK(outs && words(outs) == "DEFAULT|SPEAKERS (CAF)|DEVICE|A DEVICE WITH A NAME OF MORE THAN FORTY " && get(outs + SELECTED) == 0 && get(sound + LOOK) == 2);
    CHECK(get(outs + LEVEL) == 2 && picture(SOUND).size() == 3 && picture(FIRST).size() == 5);
    setup(SOUND, 0); setup(SOUND, 0);
    CHECK(get(sound + SELECTED) == 3 && setup(SOUND, 4) == 0x30 && (outputs == std::vector<std::string>{"id-2"}) && memory[outs + GONE] && get(sound + LOOK) == 0);
    CHECK(content(file) == file_of({{"resolution", "10/9"}, {"output", "id-2"}}));
    setup(SOUND, 4);
    CHECK(get(outs + SELECTED) == 2 && marked(outs) == 2);
    setup(SOUND, 8);
    CHECK(memory[outs + GONE] && setup(SOUND, 0x3F) == 0x30 && get(sound + SELECTED) == 2);   // the row of the game again
    setup(SOUND, 0);
    devices = 1;                                                       // the device is gone: the sound is at the default one
    setup(SOUND, 4);
    CHECK(words(outs) == "DEFAULT|SPEAKERS (CAF)" && get(outs + SELECTED) == 0 && setup(SOUND, 4) == 0x30 && outputs.back().empty());
    CHECK(content(file) == file_of({{"resolution", "10/9"}}));

    // CONTROLS: the dead zones stand in front of the words of the game.
    show_page(motorstorm_setup_controls, PAD);
    const std::uint32_t controls = get(PAD + OWN);
    CHECK(words(controls) == "LEFT STICK DEADZONE|RIGHT STICK DEADZONE|MAPPING|INVERT CAMERA CONTROL|MOTION SENSOR");
    setup(PAD, 0); setup(PAD, 4);
    const std::uint32_t parts = above(PAD, 2);
    CHECK(parts && size(parts) == 21 && get(parts + SELECTED) == 5 && marked(parts) == 5);
    setup(PAD, 0x3F);
    CHECK(setup(PAD, 4) == 0x30 && scales.back() == "right 20" && get(controls + SELECTED) == 1);
    for (int i = 0; i < 3; ++i) {
        setup(PAD, 0);
        CHECK(setup(PAD, 4) == 0x30 && picked == i && get(controls + SELECTED) == std::uint32_t(i + 2));
        put(PAD + WAITS, NONE);
    }

    // The end of a state takes its rows away, and those of the others stay.
    CHECK(groups.size() == 7);
    show_page(motorstorm_setup_end, FIRST);
    CHECK((ended == std::vector<std::string>{"PC0000A0001", "PC0000A0002"}) && groups.size() == 4 && above(SOUND, 2) == outs && above(PAD, 2) == parts);
    CHECK(setup(OTHER, 0x30) == 0x30);
    put(FIRST + OWN, first);                                           // a state without its page is not ours
    put(FIRST + WAITS, NONE);
    put(first + SELECTED, 0);
    CHECK(setup(FIRST, 4) == 0x30 && picked == 0 && groups.size() == 4);
    put(FIRST + OWN, 0);
    // And in again. The end with a row open, and a page that the game fills anew, leave nothing open.
    show_page(motorstorm_setup_page, FIRST);
    setup(FIRST, 4);
    CHECK(above(FIRST, 1) && words(above(FIRST, 1)).rfind("VSYNC ON|", 0) == 0);
    setup(FIRST, 0); setup(FIRST, 4);
    show_page(motorstorm_setup_page, FIRST);
    CHECK(setup(FIRST, 0) == 0x30 && get(get(FIRST + OWN) + SELECTED) == 1);
    put(get(FIRST + OWN) + SELECTED, 0);
    setup(FIRST, 4);
    CHECK(get(above(FIRST, 1) + LOOK) == 0);
    setup(FIRST, 8);
    setup(FIRST, 4);
    show_page(motorstorm_setup_end, FIRST);
    show_page(motorstorm_setup_end, SOUND);
    show_page(motorstorm_setup_end, PAD);
    CHECK(groups.empty() && picture(FIRST).size() == 1);
}

// The file of an earlier run, with lines that do not belong there.
static void file_state() {
    CHECK(!std::strcmp(variable("RSX_VSYNC"), "0") && !std::strcmp(variable("GCM_FLIP_LIMIT_FPS"), "120"));
    CHECK(!std::strcmp(variable("RSX_RES_SCALE"), "1.5") && !std::strcmp(variable("RSX_SHADOW_SCALE"), "1"));
    CHECK(!std::strcmp(variable("MS_HUD_PLACE"), "edges") && hud_place::edges() && !std::strcmp(variable("RSX_ASPECT"), "21:9"));
    CHECK(!std::strcmp(variable("PAD_DEADZONE_LEFT"), "40") && !std::strcmp(variable("PAD_DEADZONE_RIGHT"), "25") && !std::strcmp(variable("AUDIO_OUTPUT"), "id-1"));
    CHECK(pc_options::word(kPicture, VSYNC) == "VSYNC OFF" && now(kPicture, FPS_LIMIT) == "120" && now(kPicture, RESOLUTION) == "1080");
    CHECK(now(kPicture, SHAPE) == "21:9" && pc_options::word(kPicture, HUD) == "HUD EDGES" && now(kControls, 0) == "40%" && now(kAudio, 0) == "SPEAKERS (CAF)");
    CHECK(!camera_motion::blur.on() && camera_motion::shake.on() && now(kPicture, FILTER) == "8X" && !std::strcmp(variable("RSX_ANISO"), "8"));
    CHECK(now(kPicture, REACH) == "400%" && shadow_distance::percent() == 400);
    CHECK(syncs.empty() && scales.empty() && outputs.empty() && (limits == std::vector<int>{120}));
}

// The 800 lines of a Steam Deck are a ratio in the file.
static void file_ratio(const char* file) {
    CHECK(!std::strcmp(variable("RSX_RES_SCALE"), "10/9") && now(kPicture, RESOLUTION) == "800" && scales.empty());
    pc_options::choose(kPicture, VSYNC, 0);
    CHECK(content(file) == file_of({{"vsync", "0"}, {"resolution", "10/9"}}));
}

// The launcher wins over the file, also with a value that the menu does not have.
// The file keeps what the player chose: a value of the launcher never gets there.
static void launcher(const char* file) {
    CHECK(!std::strcmp(variable("RSX_VSYNC"), "0") && !std::strcmp(variable("GCM_FLIP_LIMIT_FPS"), "100") && !std::strcmp(variable("AUDIO_OUTPUT"), "other"));
    CHECK(pc_options::word(kPicture, VSYNC) == "VSYNC OFF" && pc_options::word(kPicture, HUD) == "HUD nowhere" && (limits == std::vector<int>{100}));
    CHECK(pc_options::current(kPicture, RESOLUTION) == 0);
    pc_options::choose(kPicture, FPS_LIMIT, 0);
    CHECK(limits.back() == 0 && content(file) == file_of({{"output", "id-1"}}));
    pc_options::choose(kPicture, VSYNC, 1);
    CHECK((syncs == std::vector<int>{1}) && content(file) == file_of({{"output", "id-1"}}));
    // A value that this run cannot have is neither shown nor written.
    const std::size_t before = scales.size();
    refused = "1.5 ";
    pc_options::choose(kPicture, RESOLUTION, 2);
    CHECK(pc_options::current(kPicture, RESOLUTION) == 0 && scales.size() == before && content(file) == file_of({{"output", "id-1"}}));
    pc_options::choose(kPicture, RESOLUTION, 3);
    CHECK(now(kPicture, RESOLUTION) == "1440" && scales.back() == "picture 2" && content(file) == file_of({{"resolution", "2"}, {"output", "id-1"}}));
    pc_options::choose(kPicture, RESOLUTION, 2);
    CHECK(now(kPicture, RESOLUTION) == "1440" && scales.size() == before + 1 && content(file) == file_of({{"resolution", "2"}, {"output", "id-1"}}));
}
static void launcher_limit(const char* file) {
    pc_options::choose(kPicture, VSYNC, 0);
    CHECK((limits == std::vector<int>{100}) && content(file) == file_of({{"vsync", "0"}, {"fps_limit", "60"}, {"output", "id-1"}}));
}

// A folder that does not exist: the choice holds for the run.
static void read_only() {
    pc_options::choose(kPicture, VSYNC, 0);
    CHECK((syncs == std::vector<int>{0}) && pc_options::word(kPicture, VSYNC) == "VSYNC OFF");
}

// The new file is written, but it cannot take the place of the old one: nothing is left over, and the next choice is saved again.
static void blocked(const char* file) {
    const std::string old = content(file), fresh = file + std::string(".new");
#ifdef _WIN32
    std::FILE* const reader = std::fopen(file, "rb");       // Windows replaces no file that is open like this
    CHECK(reader != nullptr);
#else
    const std::string aside = file + std::string(".old");
    std::filesystem::rename(file, aside);
    std::filesystem::create_directory(file);                // elsewhere no file takes the place of a folder
#endif
    pc_options::choose(kPicture, VSYNC, 0);
    CHECK(pc_options::word(kPicture, VSYNC) == "VSYNC OFF");
    CHECK(!std::filesystem::exists(fresh));
#ifdef _WIN32
    std::fclose(reader);
#else
    CHECK(std::filesystem::remove(file));                   // the folder is still there
    std::filesystem::rename(aside, file);
#endif
    CHECK(content(file) == old);
    pc_options::choose(kPicture, VSYNC, 1);
    CHECK(pc_options::word(kPicture, VSYNC) == "VSYNC ON" && content(file) == file_of({{"fps_limit", "60"}}));
}

int main(int argc, char** argv) {
    if (argc != 3) return 2;
    const std::string mode = argv[1];
    wreck = mode.rfind("wreckreation", 0) == 0;
    set_up();
    put_string(FIRST + NAME, "the page of the first state");
    put_string(SOUND + NAME, "sound");
    put_string(PAD + NAME, "pad");
    if (mode == "off") off();
    else if (mode == "menu") menu();
    else if (mode == "options") options(argv[2]);
    else if (mode == "limit") limit();
    else if (mode == "pages") pages(argv[2]);
    else if (mode == "file") file_state();
    else if (mode == "file-ratio") file_ratio(argv[2]);
    else if (mode == "launcher") launcher(argv[2]);
    else if (mode == "launcher-limit") launcher_limit(argv[2]);
    else if (mode == "read-only") read_only();
    else if (mode == "question") question();
    else if (wreck) wreckreation_word(mode == "wreckreation-only");
    else if (mode == "blocked") blocked(argv[2]);
    else return 2;
    if (bad) return 1;
    std::puts("pc options: passed");
    return 0;
}
