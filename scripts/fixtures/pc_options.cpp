// The main menu of an authored game for src/motorstorm/pc_options_menu.cpp and src/pc_options.cpp.
// No game data. The row of words has the memory layout of evo::HorizontalSlideMenu; each stand-in of
// a game function does what the function does with it.
#include "ppu_recomp.h"
#include "motorstorm/hud_place.h"
#include "motorstorm/menu_travel.h"
#include "motorstorm/wreckreation_menu.h"
#include "pc_options.h"
#include "wreckreation.h"

#include <algorithm>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <string>
#include <vector>

void motorstorm_main_menu_entry(ppu_context*);
void motorstorm_main_menu_exit(ppu_context*);
void motorstorm_main_menu_update(ppu_context*);
void motorstorm_main_menu_accept(ppu_context*);
void motorstorm_menu_handle_event(ppu_context*);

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
std::vector<std::string> scales;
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
// The row of the options: the first two as given, the others at their presets.
const std::string kWindow = "|DISPLAY MODE WINDOWED|ASPECT RATIO 16:9|HUD MIDDLE", kWindowFile = "display_mode=windowed\naspect_ratio=16:9\nhud=middle\n";
std::string row_of(const char* first) { return std::string(first) + "|RESOLUTION 720|SHADOWS NORMAL|ANTI-ALIASING NONE" + kWindow; }
std::string file_of(const char* first) { return std::string(first) + "resolution=1\nshadows=1\nanti_aliasing=none\n" + kWindowFile; }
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
void func_00596958(ppu_context* c) { const std::uint64_t row = c->gpr[3]; clobber(c); c->gpr[3] = row; g_trampoline_fn = later; }   // ends with a tail call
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
extern "C" int rsx_d3d12_set_post_aa(const char* text) { scales.push_back(std::string("edges ") + text); return 0; }
extern "C" void rsx_d3d12_allow_window_change(void) { ++window_allowed; }
extern "C" int rsx_d3d12_set_display_mode(const char* text) { scales.push_back(std::string("mode ") + text); return 0; }
extern "C" int rsx_d3d12_set_aspect(const char* text) { scales.push_back(std::string("shape ") + text); return 0; }
extern "C" void rsx_d3d12_close_window(void) { ++closed; }

static void set_up() {
    put(STATE + MENU, 0);
    put(OTHER + MENU, OTHER_ROW);
    put(OTHER + CHOICE, 0xFFFFFFFFu);
    put(0x10138D10, AUDIO);
    put(0x10138E00, CLIENT);
    pc_options::load();
}

// Without MS_PC_OPTIONS the menu is the one of the game.
static void off() {
    CHECK(!pc_options::enabled() && !allowed && !window_allowed);
    CHECK(!std::strcmp(variable("RSX_VSYNC"), "unset") && !std::strcmp(variable("GCM_FLIP_LIMIT_FPS"), "unset"));
    CHECK(!std::strcmp(variable("RSX_RES_SCALE"), "unset") && !std::strcmp(variable("RSX_SHADOW_SCALE"), "unset"));
    CHECK(!std::strcmp(variable("RSX_POST_AA"), "unset"));
    CHECK(!std::strcmp(variable("RSX_DISPLAY_MODE"), "unset") && !std::strcmp(variable("RSX_ASPECT"), "unset"));
    CHECK(!std::strcmp(variable("MS_HUD_PLACE"), "unset"));
    enter(); update();
    CHECK(words(ROW) == GAME && original_updates == 1);
    CHECK(event(4) == 0x30 && original_events == 1 && get(STATE + CHOICE) == 0x28);
    leave();
    CHECK(exits == 1);
}

static void menu(const char* file) {
    CHECK(pc_options::enabled() && allowed == 1 && window_allowed == 1);
    CHECK(!std::strcmp(variable("RSX_VSYNC"), "1") && !std::strcmp(variable("GCM_FLIP_LIMIT_FPS"), "0"));   // the presets
    CHECK(!std::strcmp(variable("RSX_RES_SCALE"), "1") && !std::strcmp(variable("RSX_SHADOW_SCALE"), "1"));
    CHECK(!std::strcmp(variable("RSX_POST_AA"), "none"));
    CHECK(!std::strcmp(variable("RSX_DISPLAY_MODE"), "windowed") && !std::strcmp(variable("RSX_ASPECT"), "16:9"));
    CHECK(!std::strcmp(variable("MS_HUD_PLACE"), "middle") && !hud_place::edges());
    enter();
    CHECK(words(ROW) == std::string(GAME) + "|PC OPTIONS|QUIT TO DESKTOP");
    update();
    CHECK(original_updates == 1 && !base_updates);
    // Another menu of the game, and the words of the game, work as before.
    add(OTHER_ROW, "BACK");
    put(OTHER_ROW + SELECTED, 4);
    CHECK(event(4, OTHER) == 0x30 && original_events == 1 && get(OTHER + CHOICE) == 0x28);
    put(OTHER + CHOICE, 0xFFFFFFFFu);
    for (int i = 0; i < 3; ++i) event(0);                              // ONLINE is off: three steps to the end
    CHECK(get(ROW + SELECTED) == 4 && original_events == 4);
    CHECK(event(0x30) == 0x2A && original_events == 5);               // the demo of the game
    // A choice that waits for its moment goes on, on our word too.
    put(STATE + CHOICE, 5);
    CHECK(event(4) == 0x30 && original_events == 6 && get(STATE + CHOICE) == 4 && sounds.empty());
    put(STATE + CHOICE, 0xFFFFFFFFu);
    // Open.
    CHECK(event(4) == 0x30 && original_events == 6);
    CHECK(words(ROW) == row_of("VSYNC ON|FPS LIMIT OFF") && get(ROW + SELECTED) == 0 && appears == 1);
    CHECK((sounds == std::vector<int>{1}) && get(STATE + CHOICE) == 0xFFFFFFFFu);
    update();
    CHECK(original_updates == 1 && base_updates == 1);
    CHECK(event(0x30) == 0x30 && original_events == 6);               // no demo while the options are open
    CHECK(event(4) == 0x30 && words(ROW) == row_of("VSYNC OFF|FPS LIMIT OFF") && (syncs == std::vector<int>{0}) && limits.empty());
    CHECK(content(file) == file_of("vsync=0\nfps_limit=0\n"));
    CHECK(event(0) == 0x30 && get(ROW + SELECTED) == 1 && original_events == 7);
    event(4); event(4);
    CHECK(words(ROW) == row_of("VSYNC OFF|FPS LIMIT 60") && (limits == std::vector<int>{30, 60}) && syncs.size() == 1);
    CHECK(content(file) == file_of("vsync=0\nfps_limit=60\n"));
    for (int i = 0; i < 5; ++i) event(4);
    CHECK((limits == std::vector<int>{30, 60, 90, 120, 144, 165, 0}));
    CHECK(event(0x3F) == 0x30 && get(ROW + SELECTED) == 0);
    event(4);
    CHECK((syncs == std::vector<int>{0, 1}) && content(file) == file_of("vsync=1\nfps_limit=0\n"));
    // The size of the picture and of the shadow maps.
    event(0); event(0);
    CHECK(get(ROW + SELECTED) == 2 && scales.empty());
    event(4);
    CHECK(words(ROW) == "VSYNC ON|FPS LIMIT OFF|RESOLUTION 800|SHADOWS NORMAL|ANTI-ALIASING NONE" + kWindow);
    CHECK(content(file) == "vsync=1\nfps_limit=0\nresolution=10/9\nshadows=1\nanti_aliasing=none\n" + kWindowFile);
    event(4); event(4); event(4); event(4);
    event(0); event(4); event(4);
    CHECK(words(ROW) == "VSYNC ON|FPS LIMIT OFF|RESOLUTION 720|SHADOWS ULTRA|ANTI-ALIASING NONE" + kWindow);
    CHECK((scales == std::vector<std::string>{"picture 10/9", "picture 1.5", "picture 2", "picture 3", "picture 1", "shadows 2", "shadows 4"}));
    CHECK(content(file) == "vsync=1\nfps_limit=0\nresolution=1\nshadows=4\nanti_aliasing=none\n" + kWindowFile);
    event(4);
    CHECK(scales.back() == "shadows 1" && syncs.size() == 2 && limits.size() == 7);
    event(0);
    const struct { const char *name, *value; } edges[] = {{"MSAA", "0"}, {"MSAA + FXAA", "fxaa"}, {"FXAA", "fxaa-only"}, {"NONE", "none"}};
    for (const auto& edge : edges) {
        event(4);
        CHECK(words(ROW) == std::string("VSYNC ON|FPS LIMIT OFF|RESOLUTION 720|SHADOWS NORMAL|ANTI-ALIASING ") + edge.name + kWindow && scales.back() == std::string("edges ") + edge.value);
        CHECK(content(file) == std::string("vsync=1\nfps_limit=0\nresolution=1\nshadows=1\nanti_aliasing=") + edge.value + "\n" + kWindowFile && get(ROW + SELECTED) == 4);
    }
    // The window, and the shape of the picture.
    event(0); event(4);
    CHECK(get(ROW + SELECTED) == 5 && scales.back() == "mode borderless");
    event(4);
    CHECK(scales.back() == "mode exclusive");
    event(4);
    CHECK(scales.back() == "mode windowed");
    event(0); event(4); event(4);
    CHECK(words(ROW) == "VSYNC ON|FPS LIMIT OFF|RESOLUTION 720|SHADOWS NORMAL|ANTI-ALIASING NONE|DISPLAY MODE WINDOWED|ASPECT RATIO 32:9|HUD MIDDLE");
    CHECK(scales.back() == "shape 32:9" && scales[scales.size() - 2] == "shape 21:9");
    CHECK(content(file) == "vsync=1\nfps_limit=0\nresolution=1\nshadows=1\nanti_aliasing=none\ndisplay_mode=windowed\naspect_ratio=32:9\nhud=middle\n");
    event(4); event(4); event(4);
    CHECK(scales.back() == "shape 16:9" && scales[scales.size() - 2] == "shape 16:10" && scales[scales.size() - 3] == "shape 4:3");
    // The place of the HUD.
    event(0); event(4);
    CHECK(get(ROW + SELECTED) == 7 && hud_place::edges() && scales.back() == "shape 16:9");
    CHECK(words(ROW) == "VSYNC ON|FPS LIMIT OFF|RESOLUTION 720|SHADOWS NORMAL|ANTI-ALIASING NONE|DISPLAY MODE WINDOWED|ASPECT RATIO 16:9|HUD EDGES");
    CHECK(content(file) == "vsync=1\nfps_limit=0\nresolution=1\nshadows=1\nanti_aliasing=none\ndisplay_mode=windowed\naspect_ratio=16:9\nhud=edges\n");
    event(4);
    CHECK(!hud_place::edges());
    CHECK(event(4, OTHER) == 0x30 && get(OTHER + CHOICE) == 0x28);     // the other menu is not ours
    CHECK(event(1) == 0x30 && words(ROW) == row_of("VSYNC ON|FPS LIMIT OFF"));
    // Back: the same words, help texts and states, on our word.
    CHECK(event(8) == 0x30 && words(ROW) == std::string(GAME) + "|PC OPTIONS|QUIT TO DESKTOP" && get(ROW + SELECTED) == 4 && appears == 2);
    CHECK(sounds.back() == 2 && sounds.size() == 33);
    update();
    CHECK(original_updates == 2 && base_updates == 1);
    const int before = original_events;
    event(0x3F);
    CHECK(get(ROW + SELECTED) == 3 && event(4) == 0x30 && get(STATE + CHOICE) == 0x28 && original_events == before + 2);
    CHECK(sounds.size() == 33);
    // Out of the menu with the options open, and in again.
    put(STATE + CHOICE, 0xFFFFFFFFu);
    put(ROW + SELECTED, 4);
    event(4);
    CHECK(words(ROW) == row_of("VSYNC ON|FPS LIMIT OFF"));
    leave();
    CHECK(exits == 1);
    put(ROW + SELECTED, 4);
    const int now = original_events;
    event(4);
    CHECK(original_events == now + 1);
    appears = 0;
    enter();
    CHECK(words(ROW) == std::string(GAME) + "|PC OPTIONS|QUIT TO DESKTOP");
    CHECK(placed == 3 && get(ROW + SELECTED) == 4 && appears == 1);    // the game has no word behind the fourth
    update();
    CHECK(original_updates == 3);
}

// QUIT TO DESKTOP asks first, and only YES closes the window.
static void question() {
    const std::string all = std::string(GAME) + "|PC OPTIONS|QUIT TO DESKTOP", asks = "QUIT TO DESKTOP?|NO|YES";
    enter();
    CHECK(words(ROW) == all);
    for (int i = 0; i < 4; ++i) event(0);
    CHECK(get(ROW + SELECTED) == 5 && original_events == 4 && sounds.empty());
    CHECK(event(4) == 0x30 && original_events == 4 && words(ROW) == asks && get(ROW + SELECTED) == 1 && appears == 1);
    CHECK((sounds == std::vector<int>{1}) && !closed && get(STATE + CHOICE) == 0xFFFFFFFFu);
    // The accept button is still down, and a direction held since before the question gives its event again.
    CHECK(event(0) == 0x30 && event(4) == 0x30 && get(ROW + SELECTED) == 1 && words(ROW) == asks);
    put(CLIENT + DOWN, 0x0040); update();
    CHECK(event(0) == 0x30 && event(4) == 0x30 && get(ROW + SELECTED) == 1);
    put(CLIENT + DOWN, 0x2000); update();
    CHECK(event(0) == 0x30 && event(4) == 0x30 && get(ROW + SELECTED) == 1);
    CHECK(words(ROW) == asks && !closed && original_events == 4 && (sounds == std::vector<int>{1}));
    put(CLIENT + DOWN, 0x00010200); update();                          // another button, and the upper half: no matter
    CHECK(!original_updates && base_updates == 3);
    CHECK(event(0x30) == 0x30 && original_events == 4);               // no demo while the question stands
    CHECK(event(0x3F) == 0x30 && get(ROW + SELECTED) == 1);           // left of NO is only the question
    CHECK(event(0) == 0x30 && get(ROW + SELECTED) == 2 && event(0) == 0x30 && get(ROW + SELECTED) == 2);
    CHECK(event(0x3F) == 0x30 && get(ROW + SELECTED) == 1 && !closed);
    around = true;                                                    // from one answer to the other, and never to the question
    CHECK(event(0x3F) == 0x30 && get(ROW + SELECTED) == 2 && event(0) == 0x30 && get(ROW + SELECTED) == 1);
    CHECK(event(0) == 0x30 && get(ROW + SELECTED) == 2 && event(0x3F) == 0x30 && get(ROW + SELECTED) == 1 && !closed);
    around = false;
    // NO, and the back button, bring the words of the game back.
    CHECK(event(4) == 0x30 && words(ROW) == all && get(ROW + SELECTED) == 5 && !closed);
    CHECK((sounds == std::vector<int>{1, 2}) && appears == 2);
    event(4);                                                          // held again: only the back button acts
    CHECK(event(0) == 0x30 && get(ROW + SELECTED) == 1);
    CHECK(event(8) == 0x30 && words(ROW) == all && get(ROW + SELECTED) == 5 && !closed);
    event(4); update(); event(0);
    CHECK(words(ROW) == asks && get(ROW + SELECTED) == 2);
    CHECK(event(8) == 0x30 && words(ROW) == all && get(ROW + SELECTED) == 5 && !closed);
    CHECK((sounds == std::vector<int>{1, 2, 1, 2, 1, 2}));
    // The other word still opens the options, and its back button goes to it.
    event(0x3F); event(4);
    CHECK(words(ROW) == row_of("VSYNC ON|FPS LIMIT OFF") && get(ROW + SELECTED) == 0);
    event(8);
    CHECK(words(ROW) == all && get(ROW + SELECTED) == 4);
    // YES.
    put(0x10138E00, 0);                                               // without a pad nothing can be held
    event(0); event(4); update(); event(0);
    CHECK(event(4) == 0x30 && closed == 1 && words(ROW) == asks);
    CHECK((sounds == std::vector<int>{1, 2, 1, 2, 1, 2, 1, 2, 1, 1}));
    CHECK(scales.empty() && syncs.empty() && limits.empty());
    // Out of the menu with the question open, and in again.
    leave();
    enter();
    CHECK(words(ROW) == all && exits == 1);
    update();
    CHECK(original_updates == 1);
}

// WRECKREATION stands behind PLAY. The game counts without it.
static std::uint32_t choose() {   // the accept button, and the calls until the choice acts
    CHECK(event(4) == 0x30 && get(STATE + CHOICE) == 0x28);
    std::uint32_t out = 0x30;
    for (int i = 0; i < 0x28; ++i) { CHECK(out == 0x30); out = event(0x30); }
    CHECK(get(STATE + CHOICE) == 0xFFFFFFFFu);
    return out;
}
static void wreckreation_word(bool alone) {
    const char* const all = "PLAY(Race now)|WRECKREATION|ONLINE-|EXTRAS|SETUP(A help text of more than fifteen letters)";
    const std::string row = std::string(all) + (alone ? "" : "|PC OPTIONS|QUIT TO DESKTOP");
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
    CHECK(get(ROW + SELECTED) == 3 && choose() == 0x39);
    event(0);
    CHECK(get(ROW + SELECTED) == 4 && choose() == 0x34 && left_for_wreck == 1 && get(ROW + SELECTED) == 4);
    put(ROW + SELECTED, 2);                                            // ONLINE, as if the console had a network
    CHECK(choose() == 0x1C && get(ROW + SELECTED) == 2);
    CHECK((looked_up == std::vector<int>{0, 2, 3, 1}));                // WRECKREATION has no event in the list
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
    CHECK(placed == 3 && get(ROW + SELECTED) == 4 && words(ROW) == row);
    if (alone) { event(0); CHECK(get(ROW + SELECTED) == 4); return; }
    // Our other words are still there, and the options still go back to theirs.
    event(0);
    CHECK(get(ROW + SELECTED) == 5 && event(4) == 0x30 && words(ROW) == row_of("VSYNC ON|FPS LIMIT OFF"));
    CHECK(event(8) == 0x30 && words(ROW) == row && get(ROW + SELECTED) == 5);
    event(0); event(4);
    CHECK(words(ROW) == "QUIT TO DESKTOP?|NO|YES" && event(8) == 0x30 && words(ROW) == row && get(ROW + SELECTED) == 6);
    leave(); enter();
    CHECK(placed == 3 && get(ROW + SELECTED) == 6 && words(ROW) == row);
}

// The file of an earlier run, with lines that do not belong there.
static void file_state() {
    CHECK(!std::strcmp(variable("RSX_VSYNC"), "0") && !std::strcmp(variable("GCM_FLIP_LIMIT_FPS"), "120"));
    enter();
    put(ROW + SELECTED, 4);
    event(4);
    CHECK(!std::strcmp(variable("RSX_RES_SCALE"), "1.5") && !std::strcmp(variable("RSX_SHADOW_SCALE"), "1"));
    CHECK(words(ROW) == "VSYNC OFF|FPS LIMIT 120|RESOLUTION 1080|SHADOWS NORMAL|ANTI-ALIASING NONE|DISPLAY MODE WINDOWED|ASPECT RATIO 21:9|HUD EDGES");
    CHECK(!std::strcmp(variable("MS_HUD_PLACE"), "edges") && hud_place::edges());
    CHECK(syncs.empty() && limits.empty() && scales.empty());
}

// The 800 lines of a Steam Deck are a ratio in the file.
static void file_ratio(const char* file) {
    CHECK(!std::strcmp(variable("RSX_RES_SCALE"), "10/9"));
    enter();
    put(ROW + SELECTED, 4);
    event(4);
    CHECK(words(ROW) == "VSYNC ON|FPS LIMIT OFF|RESOLUTION 800|SHADOWS NORMAL|ANTI-ALIASING NONE" + kWindow && scales.empty());
    event(4);
    CHECK(content(file) == "vsync=0\nfps_limit=0\nresolution=10/9\nshadows=1\nanti_aliasing=none\n" + kWindowFile);
}

// The launcher wins over the file, also with a value that the menu does not have.
// The file keeps what the player chose: a value of the launcher never gets there.
static void launcher(const char* file) {
    CHECK(!std::strcmp(variable("RSX_VSYNC"), "0") && !std::strcmp(variable("GCM_FLIP_LIMIT_FPS"), "100"));
    enter();
    put(ROW + SELECTED, 4);
    event(4);
    CHECK(words(ROW) == "VSYNC OFF|FPS LIMIT 100|RESOLUTION 1.25|SHADOWS NORMAL|ANTI-ALIASING NONE" + kWindow);
    event(0); event(4);
    CHECK(words(ROW) == "VSYNC OFF|FPS LIMIT OFF|RESOLUTION 1.25|SHADOWS NORMAL|ANTI-ALIASING NONE" + kWindow && (limits == std::vector<int>{0}));
    CHECK(content(file) == file_of("vsync=1\nfps_limit=0\n"));
    // A value that this run cannot have is neither shown nor written: the next one comes.
    const auto shown = [](const char* text) { return words(ROW).find(text) != std::string::npos; };
    const auto kept = [file](const char* text) { return content(file).find(text) != std::string::npos; };
    event(0);
    refused = "1 10/9 1.5 2 3 ";
    event(4);
    CHECK(shown("|RESOLUTION 1.25|") && scales.empty() && kept("\nresolution=1\n"));
    refused = "1 10/9 2 3 ";
    event(4);
    CHECK(shown("|RESOLUTION 1080|") && (scales == std::vector<std::string>{"picture 1.5"}) && kept("\nresolution=1.5\n"));
    event(4);                                                          // the only one left: nothing to do
    CHECK(shown("|RESOLUTION 1080|") && scales.size() == 1);
}
static void launcher_limit(const char* file) {
    enter();
    put(ROW + SELECTED, 4);
    event(4); event(4);
    CHECK(words(ROW) == "VSYNC ON|FPS LIMIT 100|RESOLUTION 1.25|SHADOWS NORMAL|ANTI-ALIASING NONE" + kWindow && (syncs == std::vector<int>{1}) && limits.empty());
    CHECK(content(file) == file_of("vsync=1\nfps_limit=60\n"));
}

// A folder that does not exist: the choice holds for the run.
static void read_only() {
    enter();
    put(ROW + SELECTED, 4);
    event(4); event(4);
    CHECK(words(ROW) == row_of("VSYNC OFF|FPS LIMIT OFF") && (syncs == std::vector<int>{0}));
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
    enter();
    put(ROW + SELECTED, 4);
    event(4); event(4);
    CHECK(words(ROW) == row_of("VSYNC OFF|FPS LIMIT 60"));
    CHECK(!std::filesystem::exists(fresh));
#ifdef _WIN32
    std::fclose(reader);
#else
    CHECK(std::filesystem::remove(file));                   // the folder is still there
    std::filesystem::rename(aside, file);
#endif
    CHECK(content(file) == old);
    event(4);
    CHECK(words(ROW) == row_of("VSYNC ON|FPS LIMIT 60") && content(file) == file_of("vsync=1\nfps_limit=60\n"));
}

int main(int argc, char** argv) {
    if (argc != 3) return 2;
    const std::string mode = argv[1];
    wreck = mode.rfind("wreckreation", 0) == 0;
    set_up();
    if (mode == "off") off();
    else if (mode == "menu") menu(argv[2]);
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
