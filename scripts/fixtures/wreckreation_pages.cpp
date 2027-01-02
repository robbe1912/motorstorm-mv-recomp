// The options page and the race of WRECKREATION in an authored game, for src/motorstorm/wreckreation_page.cpp and
// wreckreation_race.cpp. No game data. The row of words, the organiser and the page manager have the memory layout of the
// game; each stand-in of a game function does what the function does with it.
#include "ppu_recomp.h"
#include "motorstorm/ghost_effects.h"
#include "motorstorm/ghost_volumes.h"
#include "motorstorm/hud_place.h"
#include "motorstorm/menu_travel.h"
#include "motorstorm/pause_settings.h"
#include "motorstorm/trial_brushes.h"
#include "motorstorm/wreckreation_menu.h"
#include "wreckreation.h"

#include <algorithm>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <functional>
#include <map>
#include <string>
#include <vector>

void motorstorm_wreck_menu_items(ppu_context*);
void motorstorm_wreck_item_selected(ppu_context*);
void motorstorm_wreck_cancel_selected(ppu_context*);
void motorstorm_wreck_page_event(ppu_context*);
void motorstorm_page_render(ppu_context*);
void motorstorm_race_info(ppu_context*);
void motorstorm_race_grid(ppu_context*);
void motorstorm_event_file(ppu_context*);
void motorstorm_loading_picture(ppu_context*);
void motorstorm_vehicle_liveries(ppu_context*);
void motorstorm_flocking_response(ppu_context*);
void motorstorm_trial_pause(ppu_context*);
void motorstorm_trial_ghosts(ppu_context*);
void motorstorm_draw_bitmap(ppu_context*);
void motorstorm_create_player(ppu_context*);
void motorstorm_trial_execute(ppu_context*);
void motorstorm_world_update(ppu_context*);
void motorstorm_ghost_turn(ppu_context*);
void motorstorm_render_world(ppu_context*);
void motorstorm_shadow_list(ppu_context*);
void motorstorm_world_transforms(ppu_context*);
void motorstorm_view_execute(ppu_context*);
void motorstorm_engine_sound(ppu_context*);
void motorstorm_tyre_sound(ppu_context*);
void motorstorm_wheel_effect(ppu_context*);
void motorstorm_effect(ppu_context*);
void motorstorm_hit_event(ppu_context*);
void motorstorm_box_debris(ppu_context*);
void motorstorm_hit_sound(ppu_context*);
void motorstorm_dark_patches(ppu_context*);

extern "C" thread_local void (*g_trampoline_fn)(void*);
thread_local void (*g_trampoline_fn)(void*) = nullptr;
extern "C" thread_local ppu_context* g_active_ctx;
thread_local ppu_context* g_active_ctx = nullptr;
static std::vector<std::uint8_t> memory(0x10200000);
extern "C" std::uint8_t* vm_base;
std::uint8_t* vm_base = memory.data();

static enum { STEP, AROUND, HELD } press;   // MS_MENU_TRAVEL: without it; a new press; a direction that stays pressed
namespace menu_travel {
bool enabled() { return press != STEP; }
bool held() { return press == HELD; }
bool turns() { return press == AROUND; }
}  // namespace menu_travel

namespace {
enum : std::uint32_t { BEGIN = 0x5C, END = 0x60, SELECTED = 0x6C, ITEM = 0x4C, HELP = 0x1C, MARKED = 0x41, ON = 0x42 };   // dlc::HorizontalSlideMenu
enum : std::uint32_t { STACK = 0x90000, HEAP = 0x100000, AUDIO = 0x8000, TEXTS = 0x8100, ORGANISER = 0x20000, PAGES = 0x30000,
                       STATES = 0x40000, PAGE = 0x50000, MENUS = 0x51000, HANDLER = 0x52000, ROW = 0x53000,
                       WIDGETS = 0x54000, RENDER_INFO = 0x55000, RENDERER = 0x56000, STYLE = 9, DRIVER = 0x60000, DRIVER_STATE = 0x61000 };
enum : std::uint32_t { FESTIVAL_PICTURE = 0x1013BB8C, PAGE_PICTURE = 0x10139EF4 };
std::uint32_t heap = HEAP;
int bad;
std::vector<int> sounds;
std::vector<std::string> calls;                                      // the originals, and the pages that the game shows
struct Shown { int page, cancel, done; std::vector<int> classes; std::uint32_t table; };
std::vector<Shown> shown;
struct Text { int x, y; std::string text; std::uint32_t colour; int align; };
std::vector<Text> texts;
std::vector<std::vector<std::uint32_t>> bars;                        // x, y, width, height, colour
struct Race { std::uint32_t track, laps, event, state; std::string sky, vehicle; std::vector<std::string> grid; };
std::vector<Race> races;
struct Trial { std::string world, sky, vehicle; };
std::vector<Trial> trials;

std::uint32_t get(std::uint32_t a) { return std::uint32_t(memory[a]) << 24 | std::uint32_t(memory[a + 1]) << 16 | std::uint32_t(memory[a + 2]) << 8 | memory[a + 3]; }
void put(std::uint32_t a, std::uint32_t v) { for (int i = 0; i < 4; ++i) memory[a + i] = std::uint8_t(v >> (24 - 8 * i)); }
#define CHECK(x) do { if (!(x)) { std::fprintf(stderr, "FAIL line %d: %s\n", __LINE__, #x); ++bad; } } while (0)

std::uint32_t take(std::uint32_t bytes) { const std::uint32_t at = heap; heap += (bytes + 15) & ~15u; return at; }
std::uint32_t put_text(const std::string& text) { const std::uint32_t at = take(std::uint32_t(text.size()) + 1); std::memcpy(&memory[at], text.c_str(), text.size() + 1); return at; }
std::string letters(std::uint64_t address) { return reinterpret_cast<const char*>(&memory[std::uint32_t(address)]); }
void put_string(std::uint32_t at, const std::string& text) {      // up to 15 letters inside, else a pointer
    const bool inside = text.size() < 16;
    if (inside) std::memcpy(&memory[at + 4], text.c_str(), text.size() + 1);
    else put(at + 4, put_text(text));
    put(at + 0x14, std::uint32_t(text.size()));
    put(at + 0x18, inside ? 15 : std::uint32_t(text.size()) | 15);
}
std::string get_string(std::uint32_t at) { return letters(get(at + 0x18) > 15 ? get(at + 4) : at + 4).substr(0, get(at + 0x14)); }
int size() { return int((get(ROW + END) - get(ROW + BEGIN)) / ITEM); }
std::uint32_t item(int i) { return get(ROW + BEGIN) + std::uint32_t(i) * ITEM; }
std::string words() {
    std::string all;
    for (int i = 0; i < size(); ++i) all += (i ? "|" : "") + std::string(memory[item(i) + ON] ? "" : "-") + (memory[item(i) + MARKED] ? "+" : "") + get_string(item(i));
    return all;
}
std::string help(int i) { return get_string(item(i) + HELP); }

// A function of the game may use every register that belongs to nobody, and the frame below its caller.
std::uint32_t caller_sp;
void clobber(ppu_context* c) {
    CHECK(c->gpr[1] < caller_sp && c->gpr[1] >= caller_sp - 0x1000 && c->gpr[2] == 0x77);
    for (int r = 3; r <= 12; ++r) c->gpr[r] = 0xDEAD0000u + r;
    const std::uint32_t sp = std::uint32_t(c->gpr[1]);
    put(sp + 0x10, 0x1111);                                          // the link register of the caller's frame
    for (std::uint32_t a = 0x30; a < 0x70; a += 4) put(sp + a, 0x2222);   // the save area of the parameters
    for (std::uint32_t a = 4; a < 0x400; a += 4) put(sp - a, 0x3333);
}
ppu_context context(std::uint32_t a = 0, std::uint32_t b = 0, std::uint32_t c = 0) {
    ppu_context x{};
    x.gpr[1] = caller_sp = STACK;
    x.gpr[2] = 0x77;
    x.gpr[3] = a; x.gpr[4] = b; x.gpr[5] = c;
    std::memset(&memory[STACK], 0xC3, 0x400);   // the frames of the callers
    return x;
}
bool mode_draws;                                                     // the pause menu or the list of ghosts: in the middle
void after() {
    CHECK(std::all_of(&memory[STACK], &memory[STACK + 0x400], [](std::uint8_t b) { return b == 0xC3; }));
    CHECK(!g_trampoline_fn && hud_place::flat_at_edges != mode_draws);
}
void original(const char* name, ppu_context* c) { calls.push_back(name); CHECK(c->gpr[1] == STACK); }

void open_page() {   // PageManager makes the page, and MenuCollection::process fills the row
    put(PAGES + 0x28, 4); put(PAGE + 0x68, MENUS); put(MENUS + 0x7C, HANDLER); put(HANDLER + 0x14, 0);
    put(ROW + BEGIN, 0); put(ROW + END, 0); put(ROW + SELECTED, 0);
    ppu_context c = context(HANDLER, ROW); motorstorm_wreck_menu_items(&c); after();
    put(HANDLER + 0x14, ROW);
}
// PageManager::HandleEvent: the row first, then the page.
std::uint32_t event(int code) {
    const int chosen = int(get(ROW + SELECTED));
    if (code == 0 || code == 0x3F) {
        for (int i = chosen + (code ? -1 : 1); i >= 0 && i < size(); i += code ? -1 : 1) if (memory[item(i) + ON]) { put(ROW + SELECTED, std::uint32_t(i)); break; }
    } else if (code == 4 && memory[item(chosen) + ON]) {
        ppu_context c = context(HANDLER, std::uint32_t(chosen), MENUS); motorstorm_wreck_item_selected(&c); after();
    } else if (code == 8) {
        ppu_context c = context(HANDLER, MENUS); motorstorm_wreck_cancel_selected(&c); after();
    }
    ppu_context c = context(PAGE, std::uint32_t(code)); motorstorm_wreck_page_event(&c); after();
    return std::uint32_t(c.gpr[3]);
}
void go(int to) { put(ROW + SELECTED, std::uint32_t(to)); }
enum { NOTHING = 0x30, UP = 0x35, DOWN = 6, LEFT = 0x3F, RIGHT = 0, CROSS = 4, CIRCLE = 8 };
enum { START_RACE, TIME_TRIAL, TRACK, TIME, LAPS, CLASSES, LEAST, MOST, CATCH_UP, VEHICLE };
const std::string kWords = "START RACE|TIME TRIAL|TRACK|TIME OF DAY|LAPS|CLASSES|RIVALS MIN|RIVALS MAX|CATCH UP|VEHICLE";

const char* const kVehicles[] = {"bike01_LV01", "bike02_LV02", "atv01_LV03", "buggy01_LV01", "rallycar01_LV01", "racetruck01_LV01",
                                 "mudplugger01_LV01", "mudplugger02_LV02", "bigrig01_LV02"};
std::string content(const char* path) {
    std::string all;
    if (std::FILE* f = std::fopen(path, "rb")) { char b[512]; all.assign(b, std::fread(b, 1, sizeof b, f)); std::fclose(f); }
    return all;
}
}  // namespace

// The functions of the game.
void game_original_wreck_menu_items(ppu_context* c) { original("items", c); CHECK(c->gpr[3] == HANDLER && c->gpr[4] == ROW); }
void game_original_wreck_item_selected(ppu_context* c) { original("selected", c); }
void game_original_wreck_cancel_selected(ppu_context* c) { original("cancel", c); CHECK(c->gpr[4] == MENUS); }
void game_original_wreck_page_event(ppu_context* c) { original("event", c); CHECK(c->gpr[3] == PAGE); c->gpr[3] = c->gpr[4] == CIRCLE ? 0x31 : c->gpr[4]; }
void game_original_page_render(ppu_context* c) { original("render", c); CHECK(c->gpr[3] == PAGES && texts.empty()); for (int r = 3; r <= 12; ++r) c->gpr[r] = 0xBAD; }
void func_008C640C(ppu_context* c) {
    CHECK(c->gpr[3] == RENDERER && c->gpr[6] == STYLE && c->gpr[9] == 1);
    const std::uint32_t at = std::uint32_t(c->gpr[4]), paint = std::uint32_t(c->gpr[7]);
    CHECK(at >= c->gpr[1] + 0x70 && at + 8 <= STACK && paint >= c->gpr[1] + 0x70 && paint + 4 <= STACK && (paint >= at + 8 || paint + 4 <= at));
    texts.push_back({int(get(at)), int(get(at + 4)), letters(c->gpr[5]), get(paint), int(c->gpr[8])});
    clobber(c);
}
void func_008DD388(ppu_context* c) {
    CHECK(c->gpr[3] == RENDERER);
    const std::uint32_t at = std::uint32_t(c->gpr[4]);
    bars.push_back({get(at), get(at + 4), get(at + 8), get(at + 12), get(std::uint32_t(c->gpr[5]))});
    clobber(c);
}
void game_original_race_info(ppu_context* c) { original("info", c); c->gpr[3] = 0; }
void game_original_race_grid(ppu_context* c) { original("grid", c); c->gpr[3] = 0x1234; }
std::string event_path;
void game_original_event_file(ppu_context* c) { original("file", c); event_path = get_string(std::uint32_t(c->gpr[3])); }
std::string seen_picture;
void picture_changes(void* c) { put_string(PAGE_PICTURE, "Loading_Screen_new.dds"); static_cast<ppu_context*>(c)->gpr[3] = 0; }
void game_original_loading_picture(ppu_context* c) { original("picture", c); seen_picture = get_string(PAGE_PICTURE); g_trampoline_fn = picture_changes; }
std::uint64_t all_liveries;
void game_original_vehicle_liveries(ppu_context* c) { original("liveries", c); all_liveries = c->gpr[8]; }
// The Time Trial draws with the pictures that it has.
constexpr std::uint32_t MODE = 0x70000, PLACE = 0x71000, PAINT = 0x71020;
const std::pair<std::uint32_t, std::vector<std::uint32_t>> kPlaces[] = {   // a picture of the mode, and where it draws it
    {0x548, {400, 216, 480, 96}}, {0x54C, {400, 264, 480, 96}}, {0xAD4, {100, 50, 40, 40}}, {0xAD8, {60, 40, 300, 50}}, {0xADC, {760, 570, 50, 50}},
    {0xAE0, {370, 570, 50, 50}}, {0x544, {400, 312, 480, 96}}, {0x53C, {400, 312, 480, 96}}, {0x540, {400, 218, 480, 96}}};
constexpr std::size_t kPlaceCount = std::size(kPlaces);
std::vector<std::uint32_t> drawn;                                    // the numbers that reach the renderer of the game
void game_original_draw_bitmap(ppu_context* c) { drawn.push_back(std::uint32_t(c->gpr[5])); CHECK(c->gpr[3] == RENDERER); }
std::vector<std::vector<std::uint32_t>> bars_of[kPlaceCount];
std::function<void()> meanwhile;                                     // what the player does while the mode draws
std::uint32_t seen_alpha;                                            // of the whole interface
bool throws_inside, draws = true;
bool page_of_settings;                                               // SETTINGS is open in the pause menu
std::string settings_drawn;
std::uint32_t mode_now = MODE;
int seen_menu;                                                       // the byte "there is a pause menu" while the mode draws
void draw_mode(ppu_context* c) {
    CHECK(c->gpr[3] == mode_now && c->gpr[4] == RENDER_INFO && !hud_place::flat_at_edges);
    seen_menu = memory[mode_now + 0xB0D]; seen_alpha = get(RENDERER + 0x1C); mode_draws = true;
    if (meanwhile) meanwhile();
    for (std::size_t i = 0; i < kPlaceCount && draws; ++i) {
        for (std::uint32_t k = 0; k < 4; ++k) put(PLACE + 4 * k, kPlaces[i].second[k]);
        put(PAINT, 0xFFFFFFFF);
        ppu_context d = context(RENDERER, PLACE, get(mode_now + kPlaces[i].first)); d.gpr[6] = PAINT;
        bars.clear(); motorstorm_draw_bitmap(&d); after(); bars_of[i] = bars;
        for (std::uint32_t k = 0; k < 4; ++k) CHECK(get(PLACE + 4 * k) == kPlaces[i].second[k]);
    }
    mode_draws = false;
    if (throws_inside) throw 1;
}
void tail_of_mode(void*) { CHECK(get(mode_now + 0x548) != 0xFFFFFFFFu && memory[mode_now + 0xB0D] == seen_menu); drawn.push_back(0x7A11); }
void game_original_trial_pause(ppu_context* c) { original("pause", c); draw_mode(c); g_trampoline_fn = tail_of_mode; }
void game_original_trial_ghosts(ppu_context* c) { original("ghosts", c); draw_mode(c); }
bool settings_call(ppu_context* c, std::uint32_t gui) { return c->gpr[1] == STACK && gui == RENDERER && !hud_place::flat_at_edges; }
// The ghosts of the Time Trial, one of each class: what Config::Execute, TimeAttack::execute and turnGhostOff do with them.
constexpr std::uint32_t GHOSTS = 0x1013A7A0, GHOST_VEHICLES = 0x100658C0, BEST_LAPS = 0x1013A12C, LAPS_TABLE = 0x76000, TRACK_OF_TRIAL = 2;
struct Ghost { std::uint32_t id; std::string vehicle; bool visible; };
std::vector<Ghost> ghosts;                                           // the vehicles that exist
std::uint32_t ghost_name, other_name;
std::uint32_t lap(int i) { return LAPS_TABLE + TRACK_OF_TRIAL * 0x7B0 + std::uint32_t(i) * 0x5C; }
std::uint32_t slot(int i) { return get(GHOSTS + 4 * std::uint32_t(i)); }
Ghost& ghost_with(std::uint32_t id) {
    for (Ghost& g : ghosts) if (g.id == id) return g;
    std::printf("no vehicle %X\n", id);
    std::exit(1);
}
bool of_trial;                                                       // the race is our Time Trial, else each tail call is left to the caller
void finish(ppu_context* c) {
    CHECK(!g_trampoline_fn == of_trial);
    while (g_trampoline_fn) { const auto next = g_trampoline_fn; g_trampoline_fn = nullptr; next(c); }
    after();
}
void number_of_player(void* c) { static_cast<ppu_context*>(c)->gpr[3] = ghosts.back().id; }
void game_original_create_player(ppu_context* c) {
    original("player", c);
    ghosts.push_back({0x30000 + std::uint32_t(ghosts.size()), letters(c->gpr[7]), true});
    for (int r = 3; r <= 12; ++r) c->gpr[r] = 0xDEAD0000u + unsigned(r);
    g_trampoline_fn = number_of_player;
}
std::uint32_t create(std::uint32_t name, std::uint32_t vehicle, bool ghost = true) {
    ppu_context c = context(0x74000, 0, name); c.gpr[7] = vehicle;
    const bool ours = of_trial; of_trial = ours && ghost;
    motorstorm_create_player(&c); finish(&c);
    of_trial = ours;
    ghost_with(std::uint32_t(c.gpr[3])).visible = false;             // the game hides it until the start
    return std::uint32_t(c.gpr[3]);
}
void rest_of_execute(void*) { for (Ghost& g : ghosts) g.visible = true; }   // SetInvincibleGhost shows each of them
void game_original_trial_execute(ppu_context* c) {
    original("execute", c);
    for (int r = 3; r <= 12; ++r) c->gpr[r] = 0xDEAD0000u + unsigned(r);
    g_trampoline_fn = rest_of_execute;
}
void func_00306F24(ppu_context* c) { CHECK(c->gpr[3] == MODE && c->gpr[4] < 7); ghost_with(slot(int(c->gpr[4]))).visible = false; clobber(c); }
// The pictures of the race: vehicles in their table, each with a list of parts, its boost, its sounds and its rider.
constexpr std::uint32_t CARS = 0x72000, CAR_TABLE = 0x72100, RENDER = 0x77000, SHADOWS = 0x77800, LISTS = 0x78000, VIEW = 0x78800, PEOPLE = 0x79000,
                        SOUNDS = 0x7A000;
struct Car { std::uint32_t number, at, list, instance; };
std::vector<Car> cars;
std::vector<std::string> seen;                                       // what the functions of the game do in a frame
std::uint32_t car(std::uint32_t number) { for (const Car& one : cars) if (one.number == number) return one.at; return 0; }
int tables_asked;
void func_006266C8(ppu_context* c) { ++tables_asked; CHECK(c->gpr[3] == CARS); clobber(c); c->gpr[3] = CAR_TABLE; }
void func_00629048(ppu_context* c) { CHECK(c->gpr[3] == CAR_TABLE); const std::uint32_t found = car(std::uint32_t(c->gpr[4])); clobber(c); c->gpr[3] = found; }
void func_008B0D44(ppu_context* c) { CHECK(c->gpr[3] == SOUNDS); seen.push_back("engine rests " + std::to_string(c->gpr[4] - 0xF0C0FF)); clobber(c); }
void func_0088E658(ppu_context* c) { CHECK(c->gpr[3] == SOUNDS); seen.push_back("tyres rest " + std::to_string(c->gpr[4] - 0xF0C0FF)); clobber(c); }
void late(void* c) { (*static_cast<std::function<void()>*>(static_cast<void*>(&meanwhile)))(); static_cast<ppu_context*>(c)->gpr[3] = 0; }
void frame_part(const char* name, ppu_context* c) {                  // it ends in another function, and there the work is
    original(name, c);
    if (throws_inside) throw 1;
    if (meanwhile) g_trampoline_fn = late;
}
void game_original_world_update(ppu_context* c) { frame_part("update", c); CHECK(c->gpr[3] == RENDER); }
void game_original_continual_effects(ppu_context* c) { frame_part("turn", c); }
void game_original_render_world(ppu_context* c) { frame_part("world", c); CHECK(c->gpr[3] == RENDER); }
void game_original_shadow_list(ppu_context* c) { frame_part("shadows", c); CHECK(c->gpr[3] == SHADOWS); }
void game_original_world_transforms(ppu_context* c) { frame_part("transforms", c); CHECK(c->gpr[3] == RENDER); }
void game_original_hit_event(ppu_context* c) { frame_part("hit", c); }
void game_original_view_execute(ppu_context* c) { seen.push_back("part " + std::to_string(c->gpr[4])); }
void game_original_engine_sound(ppu_context* c) { seen.push_back("engine " + std::to_string(get(std::uint32_t(c->gpr[4])))); }
void game_original_tyre_sound(ppu_context* c) { seen.push_back("tyres " + std::to_string(c->gpr[4] - 0xF0C0FF)); }
void game_original_wheel_effect(ppu_context*) { seen.push_back("wheel"); }
void game_original_effect(ppu_context*) { seen.push_back("effect"); }
void game_original_box_debris(ppu_context*) { seen.push_back("debris"); }
void game_original_hit_sound(ppu_context*) { seen.push_back("bang"); }
// The dark patches: a table with a word in front, three words for each volume, and the count.
constexpr std::uint32_t VOLUMES = 0x101A9260;
void game_original_dark_patches(ppu_context*) {
    for (std::uint32_t i = 0; i < get(VOLUMES + 0x5A4); ++i) {
        const std::uint32_t at = VOLUMES + 4 + 12 * i;
        CHECK(get(at + 4) == get(at) + 1 && get(at + 8) == get(at) + 2);
        seen.push_back("dark " + std::to_string(get(at) - 0x5000));
    }
    CHECK(get(VOLUMES) == 0x77 && get(VOLUMES + 0x5A8) == 0x99);     // what stands in front of the table and behind it
}
int pull;                                                            // what the rubber band answers
void game_original_flocking_response(ppu_context* c) {
    original("band", c);
    put(DRIVER_STATE + 0x94, 0x3F400000); put(DRIVER_STATE + 0xBC, 0x41C80000); put(std::uint32_t(c->gpr[7]), 0);
    for (int r = 4; r <= 12; ++r) c->gpr[r] = 0xBAD;
    c->gpr[3] = std::uint64_t(pull);
}
int released;
void func_00151C60(ppu_context* c) { CHECK(c->gpr[3] == DRIVER_STATE && !c->gpr[4]); memory[DRIVER_STATE + 4] = 0; clobber(c); ++released; }
void func_00031BA8(ppu_context* c) {
    CHECK(!c->gpr[5] && std::uint32_t(c->gpr[6]) == 0xFFFFFFFFu);
    const std::uint32_t to = std::uint32_t(c->gpr[3]); const std::string t = get_string(std::uint32_t(c->gpr[4])); clobber(c); put_string(to, t);
}
void func_0047C518(ppu_context* c) { CHECK(c->gpr[3] == AUDIO); const int s = int(c->gpr[4]); clobber(c); sounds.push_back(s); }
std::string long_text;
void func_0048744C(ppu_context* c) { CHECK(c->gpr[3] == TEXTS); const std::string t = "T" + std::to_string(int(c->gpr[4])) + long_text; clobber(c); c->gpr[3] = put_text(t); }
void func_002EAE34(ppu_context* c) {
    CHECK(c->gpr[3] == ROW);
    if (size()) std::memset(&memory[get(ROW + BEGIN)], 0xEE, std::size_t(size()) * ITEM);
    put(ROW + BEGIN, 0); put(ROW + END, 0);
    clobber(c);
}
void func_002EB5D4(ppu_context* c) {
    CHECK(c->gpr[3] == ROW);
    const std::string text = letters(c->gpr[4]);
    clobber(c);
    const int count = size();
    const std::uint32_t fresh = take(std::uint32_t(count + 1) * ITEM);   // the vector moves to a new place each time
    if (count) { std::memcpy(&memory[fresh], &memory[get(ROW + BEGIN)], std::size_t(count) * ITEM); std::memset(&memory[get(ROW + BEGIN)], 0xEE, std::size_t(count) * ITEM); }
    put(ROW + BEGIN, fresh); put(ROW + END, fresh + std::uint32_t(count + 1) * ITEM);
    std::memset(&memory[item(count)], 0, ITEM);
    put_string(item(count), text); put_string(item(count) + HELP, ""); memory[item(count) + ON] = 1;
}
void func_002EA218(ppu_context* c) { const int i = int(c->gpr[4]); const std::string t = letters(c->gpr[5]); clobber(c); CHECK(i < size()); put_string(item(i) + HELP, t); }
void func_002E61B0(ppu_context* c) { const std::uint32_t i = std::uint32_t(c->gpr[4]); clobber(c); put(ROW + SELECTED, i); }
void func_002E6B74(ppu_context* c) { const int i = int(c->gpr[4]); const bool only = c->gpr[5] != 0; clobber(c); if (only) for (int k = 0; k < size(); ++k) memory[item(k) + MARKED] = 0; memory[item(i) + MARKED] = 1; }
void func_002E6C0C(ppu_context* c) { const int i = int(c->gpr[4]); const bool off = c->gpr[5] != 0; clobber(c); memory[item(i) + ON] = !off; }
void func_002DF090(ppu_context* c) { const std::uint32_t bytes = std::uint32_t(c->gpr[3]); clobber(c); c->gpr[3] = take(bytes); std::memset(&memory[std::uint32_t(c->gpr[3])], 0xAB, bytes); }
std::vector<int> allowed;
void func_002DF7B8(ppu_context* c) { const std::uint32_t p = std::uint32_t(c->gpr[3]); clobber(c); put(p, 0x10063218); put(p + 4, 0xFFFFFFFFu); put(p + 8, 0xFFFFFFFFu); put(p + 0x14, 0); allowed.clear(); }
void func_002E34C4(ppu_context* c) { const int number = int(c->gpr[4]); clobber(c); allowed.push_back(number); }
void func_002C63DC(ppu_context* c) {
    CHECK(c->gpr[3] == PAGES);
    const std::uint32_t p = std::uint32_t(c->gpr[5]); const int number = int(c->gpr[4]);
    clobber(c);
    shown.push_back({number, int(get(p + 4)), int(get(p + 8)), number == 3 ? allowed : std::vector<int>{}, get(p)});
    put(PAGES + 0x28, std::uint32_t(number));                        // the change comes at the end of the tick
    put(PAGES + 0x38, p);
}
// DLC_TimeTrial::HandleEvent: a page with a world starts the race when the player has a vehicle, whatever the event is.
void func_002E17AC(ppu_context* c) {
    const std::uint32_t at = std::uint32_t(c->gpr[3]);
    CHECK(at >= c->gpr[1] + 0x70 && at + 0x74 <= STACK && get(at + 0x58) == PAGES && c->gpr[4] == NOTHING);
    trials.push_back({letters(get(at + 0x6C)), letters(get(at + 0x70)), letters(ORGANISER + 0x30)});
    for (std::uint32_t i = 0; i < 7; ++i) { CHECK(get(0x1013A7A0 + 4 * i) == 0xFFFFFFFFu); put(0x1013A7A0 + 4 * i, 0x20005 + i); }   // the ghosts of this race
    clobber(c);
    CHECK(letters(get(at + 0x6C)) == trials.back().world);           // the function still reads its page after other calls
    const std::uint32_t p = take(0xC);
    put(p, 0x10063168); put(p + 4, 0xFFFFFFFFu); put(p + 8, 6);
    shown.push_back({2, -1, 6, {}, 0x10063168});
    put(PAGES + 0x28, 2); put(PAGES + 0x38, p);
}
void func_003571F0(ppu_context* c) { CHECK(c->gpr[3] == ORGANISER); const std::string t = letters(c->gpr[4]); clobber(c); std::memcpy(&memory[ORGANISER + 0x30], t.c_str(), t.size() + 1); }
std::map<std::string, std::uint32_t> records;
void func_00357B60(ppu_context* c) {
    CHECK(c->gpr[3] == ORGANISER);
    const std::string id = letters(c->gpr[4]); const std::uint32_t out = std::uint32_t(c->gpr[5]);
    CHECK(out >= c->gpr[1] + 0x70 && out + 4 <= STACK);              // not in the save areas
    clobber(c);
    const auto found = records.find(id);
    put(out, found == records.end() ? records.begin()->second : found->second);   // an unknown name gives the first record
    c->gpr[3] = found != records.end();
}
// LoadGameState::SetupGame: asks for the description of the race and then for its grid.
void func_00517060(ppu_context* c) {
    const std::uint32_t sp = std::uint32_t(c->gpr[1]), state = std::uint32_t(c->gpr[3]);
    ppu_context info{}, grid{};
    info.gpr[1] = grid.gpr[1] = sp - 0x100; info.gpr[2] = grid.gpr[2] = 0x77; info.gpr[3] = state;
    motorstorm_race_info(&info);
    const std::uint32_t r = std::uint32_t(info.gpr[3]);
    grid.gpr[3] = ORGANISER; grid.gpr[4] = get(r + 0x14);
    motorstorm_race_grid(&grid);
    const std::uint32_t g = std::uint32_t(grid.gpr[3]);
    Race race{get(r), get(r + 0xC), get(r + 0x14), state, letters(get(r + 0x20)), letters(ORGANISER + 0x30), {}};
    for (std::uint32_t i = 0; i < get(g + 0xA8); ++i) { race.grid.push_back(letters(get(g + 8 * i))); CHECK(!get(g + 8 * i + 4)); }
    for (std::uint32_t i = get(g + 0xA8); i < 21; ++i) CHECK(letters(get(g + 8 * i)) == "none");
    races.push_back(race);
    if (std::getenv("WRECK_THROW")) throw 1;
    clobber(c);
}

namespace {
void set_up() {
    put(0x10138CD0, PAGES); put(0x10138D10, AUDIO); put(0x10138D18, ORGANISER); put(0x10138D90, TEXTS); put(0x10139F14, STATES + 0x29B0);
    put(PAGES + 0x28, 0xFFFFFFFFu);
    put(ORGANISER + 4, 1); put(ORGANISER + 8, 0x7777); put(ORGANISER + 0xC, 2); put(ORGANISER + 0x2C, 5);
    std::memcpy(&memory[ORGANISER + 0x30], "racetruck01_LV01", 17);
    int n = 0;
    for (const char* v : kVehicles) { const std::uint32_t r = take(0x10); put(r, put_text(v)); put(r + 0xC, put_text("Name " + std::to_string(++n))); records[v] = r; }
    // Tickets: 0x40 bytes a row, the description of the race at 0x18.
    const struct { std::uint32_t track, laps, event; const char* sky; } rows[] = {
        {0, 2, 1, "3Dsky_grizzly_morning_clouds"}, {1, 3, 7, "3Dsky_coyote_morning_clouds"}, {1, 3, 9, "3Dsky_coyote_morning_clouds"}, {1, 2, 12, "3Dsky_coyote_night"}, {2, 3, 4, "3Dsky_mudpool_clear"}};
    const std::uint32_t tickets = take(std::uint32_t(std::size(rows)) * 0x40);
    std::uint32_t at = tickets;
    for (const auto& row : rows) { put(at + 0x18, row.track); put(at + 0x1C, 0x55); put(at + 0x24, row.laps); put(at + 0x2C, row.event); put(at + 0x38, put_text(row.sky)); at += 0x40; }
    put(ORGANISER + 0x138, tickets); put(ORGANISER + 0x13C, at);
    // Grids: rows of 21 names.
    const std::uint32_t grids = take(2 * 21 * 4);
    for (int r = 0; r < 2; ++r)
        for (int i = 0; i < 21; ++i) {
            const int v = r * 5 + i;
            put(grids + std::uint32_t(r * 21 + i) * 4, put_text(i < 5 && v < int(std::size(kVehicles)) ? kVehicles[v] : i == 5 ? "player" : "none"));
        }
    put(ORGANISER + 0x1B0, grids); put(ORGANISER + 0x1B4, grids + 2 * 21 * 4);
    put_string(FESTIVAL_PICTURE, "Loading_Screen_02.dds"); put_string(PAGE_PICTURE, "osd_loading_bg.dds");
    put(DRIVER + 0x25C, DRIVER_STATE);
    const char* const worlds[] = {"grizzly", "coyoterage", "mudpool", "rockhopper", "tenderiser", "dustdevil", "sidewindergulch", "raingodmesa"};
    for (std::uint32_t i = 0; i < 8; ++i) put(0x100663B8 + 4 * i, put_text(worlds[i]));
    put(PAGES + 4, WIDGETS); put(WIDGETS, RENDER_INFO); put(RENDER_INFO, RENDERER); put(PAGES + 0xC + 4 * 4, PAGE); put(ROW + 0xD0, STYLE);
    wreckreation::load();
}

// A frame without our Time Trial: every function is the one of the game, and nobody looks for ghosts.
struct Bodies { std::uint32_t player, ghost, wall, wall_with_number, bare; } bodies;
std::string at_once(void (*function)(ppu_context*), std::uint32_t a, std::uint32_t b = 0, std::uint32_t d = 0) {
    seen.clear();
    ppu_context c = context(a, b, d); function(&c); after();
    std::string all;
    for (const std::string& one : seen) all += (all.empty() ? "" : ", ") + one;
    return all;
}
std::string dark_patches(const std::vector<std::uint32_t>& instances) {
    std::uint32_t at = VOLUMES + 4;
    put(VOLUMES, 0x77); put(VOLUMES + 0x5A8, 0x99);
    for (const std::uint32_t one : instances) { put(at, one); put(at + 4, one + 1); put(at + 8, one + 2); at += 12; }
    put(VOLUMES + 0x5A4, static_cast<std::uint32_t>(instances.size()));
    return at_once(motorstorm_dark_patches, 0);
}
std::uint32_t pair_at(std::uint32_t offset, std::uint32_t first, std::uint32_t second) { const std::uint32_t at = take(0x40); put(at + offset, first); put(at + offset + 4, second); return at; }
void make_race() {
    const auto body = [](std::uint32_t number, std::uint32_t type, bool with_number = true) {
        const std::uint32_t at = take(0x60), all = take(0x40); std::uint32_t count = 0;
        const auto add = [&](std::uint32_t key, std::uint32_t value) { put(all + 0x10 * count, key); put(all + 0x10 * count + 0xC, value); ++count; };
        add(7, 0x20005); if (with_number) add(0, number); add(1, type);
        put(at + 0x4C, all); put(at + 0x50, count);
        return at;
    };
    put(0x10138EF0, CARS); put(0x10138E78, PEOPLE); put(SHADOWS + 4, RENDER); put(VIEW + 0x410, 1);
    put(RENDER + 0x180, take(4)); put(get(RENDER + 0x180), LISTS);
    for (std::uint32_t i = 0; i < 16; ++i) put(RENDER + 0x32C + 4 * i, 0xFFFFFFFFu);
    cars.clear();
    const std::uint32_t people = take(6 * 4), numbers = take(6 * 4);
    std::uint32_t i = 0;
    for (const std::uint32_t number : {0x20001u, 0x20005u, 0x20006u, 0x20009u}) {   // the player, two ghosts, and another vehicle
        const std::uint32_t at = take(0x600), shape = take(0x400), views = take(8), instance = 0x5000 + i, person = take(0x400);
        std::memset(&memory[at], 0, 0x600); std::memset(&memory[shape], 0, 0x400);
        put(at + 0x2C, number); put(at + 0xEC, 0xF0C0FF + i); put(at + 0x130, shape); put(shape + 0x314, instance); put(at + 0x51C, 0x3E19999A); memory[at + 0x438] = 1;
        const std::uint32_t list = take(0x100);
        put(list + 0x80, views); put(views, 0x100 * i + 0x10000); put(views + 4, 0x100 * i + 0x20000);
        put(LISTS + 4 * (2 + i), list); put(RENDER + 0x32C + 4 * i, number);
        put(person + 0x310, number); put(person + 0x90, 0x6000 + i); put(people + 4 * i, i == 3 ? 0 : person);
        put(numbers + 4 * i, number);
        cars.push_back({number, at, list, instance}); ++i;
    }
    put(PEOPLE + 0x18, people); put(PEOPLE + 0x1C, people + 4 * i); put(RENDER + 0x15C, numbers); put(RENDER + 0x160, numbers + 4 * i);
    put(0x310, 0x20006); put(0x90, 0x6666);                          // nobody may look behind an empty pointer
    bodies = {body(0x20001, 1), body(0x20006, 1), body(0x20006, 2), body(0x20005, 2), body(0, 1, false)};
}
std::vector<std::uint32_t> all_at(std::uint32_t from, std::uint32_t to) { std::vector<std::uint32_t> out; for (; from < to; from += 4) out.push_back(get(from)); return out; }
std::vector<std::uint32_t> places() { return all_at(RENDER + 0x32C, RENDER + 0x32C + 4 * 4); }
std::vector<std::uint32_t> effect_cars() { return all_at(get(RENDER + 0x15C), get(RENDER + 0x160)); }
std::string boosts() { std::string all; for (const Car& one : cars) all += char('0' + memory[one.at + 0x438]); return all; }
std::string drawn_cars() {                                           // both parts of each vehicle, in this view
    std::string all;
    for (std::uint32_t i = 0; i < cars.size(); ++i) {
        const std::uint32_t own = 0x100 * i + 0x20000; const std::size_t before = seen.size();
        for (const std::uint32_t part : {own + 0x30, own + 0xA0}) { ppu_context c = context(VIEW, part); motorstorm_view_execute(&c); after(); }
        all += char('0' + (seen.size() - before));
    }
    return all;
}
const std::vector<std::uint32_t> kAll = {0x20001, 0x20005, 0x20006, 0x20009};
struct Frame { std::string cars, boosts; std::vector<std::uint32_t> shadows, effects; };
Frame frame() {
    Frame f;
    const auto pass = [](void (*function)(ppu_context*), std::uint32_t object) {
        ppu_context c = context(object); function(&c);
        if (g_trampoline_fn) { const auto next = g_trampoline_fn; g_trampoline_fn = nullptr; next(&c); }
        after();
    };
    pass(motorstorm_world_update, RENDER);
    meanwhile = [&f] { f.cars = drawn_cars(); }; pass(motorstorm_render_world, RENDER);
    meanwhile = [&f] { f.shadows = places(); }; pass(motorstorm_shadow_list, SHADOWS);
    meanwhile = [&f] { f.effects = effect_cars(); f.boosts = boosts(); }; pass(motorstorm_world_transforms, RENDER);
    meanwhile = nullptr;
    CHECK(places() == kAll && effect_cars() == kAll && boosts() == "1111" && drawn_cars() == "2222");
    return f;
}
void frames_of_game() {
    make_race();
    for (std::uint32_t i = 0; i < 7; ++i) put(0x1013A7A0 + 4 * i, 0x20005 + i);
    for (const Car& one : cars) put(one.at + 0x51C, 0);
    const int asked = tables_asked;
    const Frame f = frame();
    CHECK(wreckreation::enabled() || tables_asked == asked);           // without the switch nobody looks for ghosts
    CHECK(f.cars == "2222" && f.shadows == kAll && f.effects == kAll && f.boosts == "1111");
    for (const auto& one : ghost_volumes::instances) CHECK(!one.load());
    for (const std::uint32_t one : ghost_effects::numbers) CHECK(!one);
    for (const Car& one : cars) CHECK(!memory[one.at + 0xE6]);
    const std::uint32_t who = take(4);
    put(who, 2);
    CHECK(at_once(motorstorm_engine_sound, SOUNDS, who) == "engine 2" && at_once(motorstorm_tyre_sound, SOUNDS, 0xF0C0FF + 2) == "tyres 2");
    ghost_effects::turn_of_ghost = true;                             // from a race before
    CHECK(at_once(motorstorm_wheel_effect, 0) == "wheel" && at_once(motorstorm_effect, 0) == "effect");
    ghost_effects::turn_of_ghost = false;
    CHECK(at_once(motorstorm_box_debris, car(0x20006)) == "debris" && at_once(motorstorm_hit_sound, 0, 0, pair_at(0xC, bodies.ghost, bodies.ghost)) == "bang");
    meanwhile = [] { ppu_context c = context(); motorstorm_effect(&c); };
    CHECK(at_once(motorstorm_hit_event, 0, pair_at(0x28, bodies.ghost, bodies.ghost)) == "effect");
    meanwhile = nullptr;
}

// Without MS_WRECKREATION each function is the one of the game.
void off() {
    ppu_context c = context(HANDLER, ROW); motorstorm_wreck_menu_items(&c); after();
    c = context(HANDLER, 1, MENUS); motorstorm_wreck_item_selected(&c); after();
    c = context(HANDLER, MENUS); motorstorm_wreck_cancel_selected(&c); after();
    put(PAGE + 0x68, MENUS); put(MENUS + 0x7C, HANDLER); put(HANDLER + 0x14, ROW); put(ROW + SELECTED, TRACK);
    c = context(PAGE, UP); motorstorm_wreck_page_event(&c); after(); CHECK(c.gpr[3] == UP);
    c = context(1); motorstorm_race_info(&c); after(); CHECK(!c.gpr[3]);
    c = context(ORGANISER, 3); motorstorm_race_grid(&c); after(); CHECK(c.gpr[3] == 0x1234);
    put(ORGANISER + 4, 2); put(PAGES + 0x28, 2);
    const std::uint32_t path = take(0x20); put_string(path, "data\\events\\00.rac");
    c = context(path); motorstorm_event_file(&c); after(); CHECK(event_path == "data\\events\\00.rac");
    c = context(PAGE); motorstorm_loading_picture(&c); CHECK(seen_picture == "osd_loading_bg.dds" && g_trampoline_fn); g_trampoline_fn = nullptr; after();
    put(PAGES + 0x28, 3);
    c = context(ORGANISER); motorstorm_vehicle_liveries(&c); after(); CHECK(!all_liveries);
    put(PAGES + 0x28, 4);
    c = context(PAGES, 0x1234); motorstorm_page_render(&c); after(); CHECK(texts.empty() && bars.empty());
    put(PAGES + 0x28, 2); pull = 2;
    c = context(DRIVER); c.gpr[7] = DRIVER + 0x23C; motorstorm_flocking_response(&c); after(); CHECK(c.gpr[3] == 2 && !released);
    for (const auto& place : kPlaces) put(MODE + place.first, 0xFFFFFFFFu);
    c = context(MODE, RENDER_INFO); motorstorm_trial_ghosts(&c); after(); CHECK(drawn == std::vector<std::uint32_t>(kPlaceCount, 0xFFFFFFFFu));
    put(0x10138D98, 0x73000); put(0x73688, 4); memory[MODE + 0xB0D] = 1;
    drawn.clear();   // the question changes nothing without the switch, and the tail is left to the caller
    c = context(MODE, RENDER_INFO); motorstorm_trial_pause(&c); CHECK(seen_menu == 1 && g_trampoline_fn == tail_of_mode); g_trampoline_fn = nullptr; after();
    c = context(1, 0, put_text("GHOST")); c.gpr[7] = put_text("bike01_LV01"); motorstorm_create_player(&c); CHECK(g_trampoline_fn == number_of_player); g_trampoline_fn = nullptr; after();
    c = context(MODE); motorstorm_trial_execute(&c); CHECK(g_trampoline_fn == rest_of_execute); g_trampoline_fn = nullptr; after();
    CHECK((calls == std::vector<std::string>{"items", "selected", "cancel", "event", "info", "grid", "file", "picture", "liveries", "render", "band", "ghosts", "pause", "player", "execute"}));
    frames_of_game();
}

void options() {
    open_page();
    CHECK(words() == kWords && get(ROW + SELECTED) == START_RACE && calls.empty());
    CHECK(help(TRACK) == "T1528" && help(TIME) == "T1517" && help(LAPS) == "3" && help(CLASSES) == "T817" && help(LEAST) == "11");
    CHECK(help(MOST) == "14" && help(CATCH_UP) == "T1582" && help(VEHICLE) == "NONE" && help(START_RACE) == "T1528 / T1517 / NONE");
    // Up and down stop at the ends, the accept button goes round. The row plays its own sound for the accept button.
    go(LAPS);
    CHECK(event(UP) == NOTHING && help(LAPS) == "4" && event(UP) == NOTHING && help(LAPS) == "5" && (sounds == std::vector<int>{0, 0}));
    CHECK(event(UP) == NOTHING && help(LAPS) == "5" && sounds.back() == 3);
    CHECK(event(CROSS) == NOTHING && help(LAPS) == "1" && sounds.size() == 3);
    CHECK(event(DOWN) == NOTHING && help(LAPS) == "1" && sounds.size() == 4 && sounds.back() == 3);
    CHECK(words() == kWords && get(ROW + SELECTED) == LAPS && event(NOTHING) == NOTHING && calls == std::vector<std::string>{"event"});
    calls.clear();
    // A new track brings its own time of day and classes.
    go(TRACK);
    event(UP);
    CHECK(help(TRACK) == "T1533" && help(CLASSES) == "T712 / T713 / T714 / T717 / T718" && help(START_RACE) == "T1533 / T1517 / NONE");
    event(DOWN);
    CHECK(help(TRACK) == "T1528" && help(CLASSES) == "T817");
    go(MOST);
    for (int i = 0; i < 4; ++i) event(DOWN);
    CHECK(help(MOST) == "10" && help(LEAST) == "10");
    go(CATCH_UP); event(CROSS);
    CHECK(help(CATCH_UP) == "T1581");
    event(CROSS);
    // Up and down do nothing on a word without a value.
    sounds.clear();
    for (const int w : {START_RACE, TIME_TRIAL, CLASSES, VEHICLE}) { go(w); CHECK(event(UP) == UP && event(DOWN) == DOWN); }
    CHECK(sounds.empty() && shown.empty() && words() == kWords);
    calls.clear();
    // The accept button on a word that cannot be chosen: the row does not tell the page.
    ppu_context c = context(PAGE, CROSS); motorstorm_wreck_page_event(&c); after();
    CHECK(c.gpr[3] == NOTHING && calls.empty());
    // A text that is longer than its room does not reach the frames of the callers.
    long_text = std::string(2000, 'x');
    go(TRACK); event(UP); event(DOWN);
    CHECK(help(TRACK).size() > 100);
    long_text.clear();
    // The back button leads to the main menu.
    CHECK(event(CIRCLE) == 0x31 && (calls == std::vector<std::string>{"cancel", "event"}));
}

// Up and down on a value with MS_MENU_TRAVEL.
void travel() {
    open_page(); go(LAPS); press = AROUND;
    CHECK(event(UP) == NOTHING && event(UP) == NOTHING && help(LAPS) == "5" && event(UP) == NOTHING && help(LAPS) == "1");
    CHECK(event(DOWN) == NOTHING && help(LAPS) == "5" && event(DOWN) == NOTHING && help(LAPS) == "4" && (sounds == std::vector<int>{0, 0, 0, 0, 0}));
    press = HELD; sounds.clear();
    CHECK(event(UP) == NOTHING && help(LAPS) == "5" && (sounds == std::vector<int>{0}));
    CHECK(event(UP) == NOTHING && event(UP) == NOTHING && help(LAPS) == "5" && sounds.size() == 1);   // it stands at the end, without a sound for each step
    for (int i = 0; i < 6; ++i) event(DOWN);
    CHECK(help(LAPS) == "1" && sounds.size() == 5);
    go(CATCH_UP); const std::string before = help(CATCH_UP); sounds.clear();
    CHECK(event(UP) == NOTHING && event(DOWN) == NOTHING && help(CATCH_UP) == before && sounds.empty());
    press = AROUND;
    CHECK(event(UP) == NOTHING && help(CATCH_UP) != before && event(UP) == NOTHING && help(CATCH_UP) == before && sounds.size() == 2);
    press = STEP;
}

// The panel shows all values, and the line of the chosen word in another colour.
std::string panel(std::string& chosen) {
    texts.clear(); bars.clear(); calls.clear(); chosen.clear();
    ppu_context c = context(PAGES, 0x1234); motorstorm_page_render(&c); after();
    CHECK(calls == std::vector<std::string>{"render"});
    std::string all;
    CHECK(texts.size() == 4 * bars.size());
    for (std::size_t i = 0; i < bars.size(); ++i) {
        const Text* const t = &texts[4 * i];                         // the name and the value, each behind its shadow
        CHECK(bars[i][0] == 0 && bars[i][2] == 1280 && int(bars[i][1]) < t[1].y && t[1].y < int(bars[i][1] + bars[i][3]) && (bars[i][4] >> 8) == 0 && (bars[i][4] & 0xFF));
        CHECK(!i || bars[i][1] >= bars[i - 1][1] + bars[i - 1][3]);
        for (int k = 0; k < 4; k += 2) {
            CHECK(t[k].text == t[k + 1].text && t[k].x == t[k + 1].x + 2 && t[k].y == t[k + 1].y + 2 && t[k].colour == 0xFF && t[k + 1].colour == t[1].colour);
            CHECK(t[k].align == (k ? 0 : 2) && t[k + 1].align == t[k].align);
        }
        CHECK(t[1].x < t[3].x && t[1].y == t[3].y);
        all += (i ? "|" : "") + t[1].text + "=" + t[3].text;
        if (t[1].colour != 0xFFFFFFFF) chosen += t[1].text;
    }
    return all;
}
void panels() {
    std::string chosen;
    CHECK(panel(chosen).empty());                                    // no page yet
    open_page();
    CHECK(panel(chosen) == "TRACK=T1528|TIME OF DAY=T1517|LAPS=3|CLASSES=T817|RIVALS=11 TO 14|CATCH UP=T1582|VEHICLE=NONE" && chosen.empty());
    CHECK(bars.front()[1] > 150 && bars.back()[1] + bars.back()[3] < 560);   // between the heading and the row
    const std::pair<int, const char*> lines[] = {{TRACK, "TRACK"}, {TIME, "TIME OF DAY"}, {LAPS, "LAPS"}, {CLASSES, "CLASSES"}, {LEAST, "RIVALS"},
                                                 {MOST, "RIVALS"}, {CATCH_UP, "CATCH UP"}, {VEHICLE, "VEHICLE"}};
    for (const auto& line : lines) { go(line.first); panel(chosen); CHECK(chosen == line.second); }
    go(LAPS); event(UP); go(MOST); for (int i = 0; i < 3; ++i) event(DOWN);
    CHECK(panel(chosen) == "TRACK=T1528|TIME OF DAY=T1517|LAPS=4|CLASSES=T817|RIVALS=11|CATCH UP=T1582|VEHICLE=NONE");
    // It stays while the classes are open, and shows what is left of them.
    go(CLASSES); event(CROSS); event(CROSS);
    CHECK(panel(chosen).find("|CLASSES=ALL BUT T712|") != std::string::npos && chosen == "CLASSES");
    event(RIGHT); event(CROSS);
    CHECK(panel(chosen).find("|CLASSES=T714 / T715 / T716 / T717 / T718|") != std::string::npos && chosen == "CLASSES");
    CHECK(help(0) == "T1581" && help(2) == "T1582");                 // the help lines of the list are its own
    event(CIRCLE);
    CHECK(panel(chosen).find("|CLASSES=T714 / T715 / T716 / T717 / T718|") != std::string::npos);
    // Another page is shown, or the row is not there yet.
    for (const std::uint32_t other : {3u, 2u, 6u, 0xFFFFFFFFu}) { put(PAGES + 0x28, other); CHECK(panel(chosen).empty()); }
    put(PAGES + 0x28, 4); put(HANDLER + 0x14, 0);
    CHECK(panel(chosen).empty());
}

void classes() {
    open_page();
    go(TRACK); event(UP);                                            // the Mudpool: no rally car and no racing truck
    go(CLASSES);
    CHECK(event(CROSS) == NOTHING && words() == "+T712|+T713|+T714|-T715|-T716|+T717|+T718" && get(ROW + SELECTED) == 0);
    CHECK(help(0) == "T1582" && help(3) == "T1581");
    CHECK(event(UP) == NOTHING && words() == "+T712|+T713|+T714|-T715|-T716|+T717|+T718");
    CHECK(event(CROSS) == NOTHING && words() == "T712|+T713|+T714|-T715|-T716|+T717|+T718" && help(0) == "T1581" && get(ROW + SELECTED) == 0);
    for (int i = 0; i < 3; ++i) { event(RIGHT); if (i) event(CROSS); }   // buggy and mudplugger
    CHECK(get(ROW + SELECTED) == 5 && words() == "T712|+T713|T714|-T715|-T716|T717|+T718");
    event(RIGHT); event(CROSS);
    CHECK(words() == "T712|+T713|T714|-T715|-T716|T717|T718" && get(ROW + SELECTED) == 6 && sounds.size() == 1);
    go(1); event(CROSS);                                             // the last one stays
    CHECK(words() == "T712|+T713|T714|-T715|-T716|T717|T718" && sounds.size() == 2 && sounds.back() == 3);
    // Back to the options, on the same word, and the page stays.
    CHECK(event(CIRCLE) == NOTHING && words() == kWords && get(ROW + SELECTED) == CLASSES && help(CLASSES) == "T713" && calls.empty());
    CHECK(event(CIRCLE) == 0x31);
    // The list was open when the page went away.
    go(CLASSES); event(CROSS);
    calls.clear();
    open_page();
    CHECK(words() == kWords && event(CIRCLE) == 0x31 && calls.size() == 2);
}

void vehicle(const char* file) {
    open_page();
    go(VEHICLE);
    CHECK(event(CROSS) == NOTHING && shown.size() == 1 && shown[0].page == 3 && shown[0].cancel == 4 && shown[0].done == 4);
    CHECK((shown[0].classes == std::vector<int>{0, 1, 2, 3, 4, 5, 6}) && shown[0].table == 0x10063218 && letters(ORGANISER + 0x30).empty());
    // All liveries are open there, and only there.
    put(ORGANISER + 4, 2);
    ppu_context c = context(ORGANISER); motorstorm_vehicle_liveries(&c); after(); CHECK(all_liveries == 1);
    put(ORGANISER + 4, 1);
    c = context(ORGANISER); motorstorm_vehicle_liveries(&c); after(); CHECK(!all_liveries);
    put(ORGANISER + 4, 2); put(PAGES + 0x28, 4);
    c = context(ORGANISER); motorstorm_vehicle_liveries(&c); after(); CHECK(!all_liveries);
    // Cancelled: still none. The page was only hidden, so its row is the same.
    CHECK(event(NOTHING) == NOTHING && help(VEHICLE) == "NONE" && get(ROW + SELECTED) == VEHICLE && words() == kWords);
    event(CROSS);
    std::memcpy(&memory[ORGANISER + 0x30], "mudplugger02_LV02", 18);
    CHECK(event(NOTHING) == NOTHING && help(VEHICLE) == "Name 8" && help(START_RACE) == "T1528 / T1517 / Name 8");
    CHECK(content(file).find("vehicle=mudplugger02_LV02\n") != std::string::npos && get(ROW + SELECTED) == VEHICLE);
    // The festival's own vehicle never gets here, also when the vehicle page was left for the demo of the game.
    std::memcpy(&memory[ORGANISER + 0x30], "bike01_LV01", 12);
    event(NOTHING);
    CHECK(help(VEHICLE) == "Name 8");
    event(CROSS);
    std::memcpy(&memory[ORGANISER + 0x30], "bike01_LV01", 12);
    open_page(); event(NOTHING);
    CHECK(help(VEHICLE) == "Name 8" && get(ROW + SELECTED) == START_RACE);
    go(VEHICLE); event(CROSS);
    CHECK(letters(ORGANISER + 0x30) == "mudplugger02_LV02");         // the page starts on the choice
    // Only the allowed classes: the Mudpool has no rally cars and no racing trucks.
    open_page();
    go(TRACK); event(UP); go(VEHICLE); event(CROSS);
    CHECK((shown.back().classes == std::vector<int>{0, 1, 2, 5, 6}));
}

void race(bool throws) {
    open_page();
    // Without a vehicle the page for it opens.
    CHECK(event(CROSS) == NOTHING && races.empty() && shown.size() == 1 && shown[0].page == 3 && sounds == std::vector<int>{3});
    std::memcpy(&memory[ORGANISER + 0x30], "bike02_LV02", 12);
    put(ORGANISER + 4, 2);
    event(NOTHING);
    CHECK(get(ROW + SELECTED) == START_RACE && help(VEHICLE) == "Name 2");
    go(LAPS); event(UP); go(LEAST);
    for (int i = 0; i < 6; ++i) event(DOWN);
    go(MOST);
    for (int i = 0; i < 9; ++i) event(DOWN);
    CHECK(help(LEAST) == "5" && help(MOST) == "5");
    go(START_RACE);
    shown.clear(); sounds.clear();
    std::memcpy(&memory[ORGANISER + 0x30], "atv01_LV03", 11);         // the last one that the festival used
    std::memset(&memory[ORGANISER + 0x2D0], 0xAB, 0xAC);
    if (throws) {
        bool thrown = false;
        try { event(CROSS); } catch (int) { thrown = true; }
        CHECK(thrown);
        ppu_context c = context(1); motorstorm_race_info(&c); after(); CHECK(!c.gpr[3] && calls.back() == "info");
        return;
    }
    CHECK(event(CROSS) == NOTHING && races.size() == 1 && shown.size() == 1 && sounds.empty());
    CHECK(shown[0].page == 2 && shown[0].cancel == -1 && shown[0].done == 4 && shown[0].table == 0x10063168);
    const Race& r = races[0];
    CHECK(r.track == 1 && r.laps == 4 && r.event == 7 && r.sky == "3Dsky_coyote_morning_clouds" && r.vehicle == "bike02_LV02" && r.state == STATES + 0xD0);
    CHECK(r.grid.size() == 6 && r.grid.back() == "player");
    for (std::size_t i = 0; i + 1 < r.grid.size(); ++i) {
        CHECK(records.count(r.grid[i]) && r.grid[i] != "bike02_LV02");
        for (std::size_t k = 0; k < i; ++k) CHECK(r.grid[k] != r.grid[i]);
    }
    CHECK(get(get(ORGANISER + 0x138) + 0x40 + 0x24) == 3);           // the ticket itself keeps its laps
    // Another race with more rivals than there are: each vehicle of the eight once, and nothing of the first grid.
    open_page();
    go(LEAST);
    for (int i = 0; i < 9; ++i) event(UP);
    go(START_RACE);
    CHECK(event(CROSS) == NOTHING && races.size() == 2 && races[1].grid.size() == 9 && races[1].grid.back() == "player");
    CHECK(std::count(races[1].grid.begin(), races[1].grid.end(), "player") == 1);
    // The bike is not allowed any more: no race, but the page for another vehicle.
    open_page();
    go(CLASSES); event(CROSS); event(CROSS); event(CIRCLE); go(START_RACE);
    CHECK(event(CROSS) == NOTHING && races.size() == 2 && shown.back().page == 3);
    put(PAGES + 0x28, 2);
    // The setup of another race asks the game.
    ppu_context c = context(1); motorstorm_race_info(&c); after(); CHECK(!c.gpr[3]);
    c = context(ORGANISER, 3); motorstorm_race_grid(&c); after(); CHECK(c.gpr[3] == 0x1234);
    // The file of the event.
    const std::uint32_t path = take(0x20);
    put_string(path, "data\\events\\00.rac"); c = context(path); motorstorm_event_file(&c); after(); CHECK(event_path == "data\\events\\24.rac");
    put_string(path, "data\\events\\17.rac"); c = context(path); motorstorm_event_file(&c); after(); CHECK(event_path == "data\\events\\17.rac");
    put_string(path, "data\\events\\00.rac"); put(PAGES + 0x28, 6); c = context(path); motorstorm_event_file(&c); after(); CHECK(event_path == "data\\events\\00.rac");
    put(PAGES + 0x28, 2); put(ORGANISER + 4, 1); c = context(path); motorstorm_event_file(&c); after(); CHECK(event_path == "data\\events\\00.rac");
    put(ORGANISER + 4, 2);
    // The picture of the festival is in the scene, and afterwards both know the new one.
    c = context(PAGE); motorstorm_loading_picture(&c); after();
    CHECK(seen_picture == "Loading_Screen_02.dds" && get_string(FESTIVAL_PICTURE) == "Loading_Screen_new.dds" && get_string(PAGE_PICTURE) == "Loading_Screen_new.dds");
}

// The Time Trial of the game, on the chosen track and with the chosen vehicle.
void trial() {
    const std::uint32_t path = take(0x20);
    const auto file = [path] { put_string(path, "data\\events\\00.rac"); ppu_context c = context(path); motorstorm_event_file(&c); after(); return event_path; };
    open_page();
    go(TIME_TRIAL);
    CHECK(help(TIME_TRIAL) == "T1528 / T1517 / NONE");
    // Without a vehicle the page for it opens.
    CHECK(event(CROSS) == NOTHING && trials.empty() && races.empty() && shown.size() == 1 && shown[0].page == 3 && sounds == std::vector<int>{3});
    std::memcpy(&memory[ORGANISER + 0x30], "bike02_LV02", 12);
    put(ORGANISER + 4, 2);
    event(NOTHING);
    CHECK(get(ROW + SELECTED) == TIME_TRIAL && help(VEHICLE) == "Name 2");
    go(CATCH_UP); event(CROSS);
    std::memcpy(&memory[ORGANISER + 0x30], "atv01_LV03", 11);        // the last one that the festival used
    go(TIME_TRIAL);
    CHECK(event(CROSS) == NOTHING && trials.size() == 1 && races.empty() && shown.size() == 2 && shown[1].page == 2);
    CHECK(trials[0].world == "coyoterage" && trials[0].sky == "3Dsky_coyote_morning_clouds" && trials[0].vehicle == "bike02_LV02");
    CHECK(get(get(PAGES + 0x38) + 8) == 4 && get(get(PAGES + 0x38) + 4) == 0xFFFFFFFFu);   // back to these options
    // It is the race of the game: nothing of the own race is in it.
    CHECK(file() == "data\\events\\00.rac");
    pull = 2;
    ppu_context c = context(DRIVER); c.gpr[7] = DRIVER + 0x23C; motorstorm_flocking_response(&c); after(); CHECK(c.gpr[3] == 2);
    // Another track and time.
    open_page();
    go(TRACK); event(DOWN); go(TIME_TRIAL); event(CROSS);
    CHECK(trials.size() == 2 && trials[1].world == "grizzly" && trials[1].sky == "3Dsky_grizzly_morning_clouds");
    open_page();
    go(TRACK); event(UP); go(TIME); for (int i = 0; i < 5; ++i) event(UP); go(TIME_TRIAL); event(CROSS);
    CHECK(trials.size() == 3 && trials[2].world == "coyoterage" && trials[2].sky == "3Dsky_coyote_night");
    // The next own race is one again.
    open_page();
    go(START_RACE); event(CROSS);
    CHECK(trials.size() == 3 && races.size() == 1 && file() == "data\\events\\24.rac");
}

// The Time Trial has a ghost for each lap and one of the player's class, and shows those that drive a lap.
void load_ghosts(int own) {                                          // Config::Execute
    ghosts.clear();
    for (int i = 0; i < 7; ++i) put(GHOSTS + 4 * std::uint32_t(i), get(lap(i) + 0x74) ? create(ghost_name, lap(i) + 0x34) : 0xFFFFFFFFu);
    if (slot(own) == 0xFFFFFFFFu) put(GHOSTS + 4 * std::uint32_t(own), create(ghost_name, put_text("the player's")));
    for (int i = 0; i < 7; ++i) if (slot(i) == 0xFFFFFFFFu) put(GHOSTS + 4 * std::uint32_t(i), create(ghost_name, get(GHOST_VEHICLES + 4 * std::uint32_t(i))));
}
std::string seen_ghosts() {                                          // after a frame of the race
    ppu_context c = context(MODE); motorstorm_trial_execute(&c); finish(&c);
    std::string all;
    for (const Ghost& g : ghosts) if (g.visible) all += (all.empty() ? "" : " ") + g.vehicle;
    return all;
}
void ghost_vehicles() {
    ghost_name = put_text("GHOST"); other_name = put_text("PLAYER");
    for (int i = 0; i < 7; ++i) {
        put(GHOST_VEHICLES + 4 * std::uint32_t(i), put_text("class " + std::to_string(i)));
        const std::string best = "lap " + std::to_string(i);
        std::memcpy(&memory[lap(i) + 0x34], best.c_str(), best.size() + 1);
    }
    put(BEST_LAPS, LAPS_TABLE); put(MODE + 0xAC8, TRACK_OF_TRIAL);
    const auto best = [](int i, bool on = true) { put(lap(i) + 0x74, 0x5000); put(lap(i) + 0x7C, on); };
    const auto names = [] { std::string all; for (const Ghost& g : ghosts) all += (all.empty() ? "" : " ") + g.vehicle; return all; };
    // Not our Time Trial: the game does it alone, also with the same names.
    CHECK(create(ghost_name, get(GHOST_VEHICLES)) == 0x30000 && create(ghost_name, get(GHOST_VEHICLES)) == 0x30001 && seen_ghosts() == "class 0 class 0");
    std::memcpy(&memory[ORGANISER + 0x30], "bike02_LV02", 12);
    wreckreation::choose_vehicle("bike02_LV02");
    ppu_context c = context(); CHECK(wreckreation_time_trial(&c)); after();
    of_trial = true;
    // No lap at all: one ghost for all places, and nobody sees it.
    load_ghosts(2);
    CHECK(names() == "the player's" && seen_ghosts().empty());
    for (int i = 0; i < 7; ++i) CHECK(slot(i) == ghosts[0].id);
    put(lap(2) + 0x7C, 1); CHECK(seen_ghosts().empty());             // switched on, but there is no way to drive
    // The first lap of the player.
    best(2); CHECK(seen_ghosts() == "the player's");
    put(lap(2) + 0x7C, 0); CHECK(seen_ghosts().empty());             // switched off in the list
    // Laps of other classes.
    best(0); best(4); best(5, false);
    load_ghosts(2);
    CHECK(names() == "lap 0 lap 2 lap 4 lap 5" && seen_ghosts() == "lap 0 lap 4");
    for (int i : {1, 3, 6}) CHECK(slot(i) == ghosts.back().id);
    put(lap(4) + 0x7C, 0); put(lap(5) + 0x7C, 1); CHECK(seen_ghosts() == "lap 0 lap 5");
    // Another vehicle in that race is no ghost.
    CHECK(create(other_name, get(GHOST_VEHICLES + 4), false) == ghosts.back().id && ghosts.size() == 5);
    // An empty place that the game leaves empty.
    put(GHOSTS + 4 * 6, 0xFFFFFFFFu); CHECK(seen_ghosts() == "lap 0 lap 5 class 1");
    // A track that is not in the table.
    put(MODE + 0xAC8, 0xFFFFFFFFu); CHECK(seen_ghosts() == "lap 0 lap 2 lap 4 lap 5 class 1"); put(MODE + 0xAC8, TRACK_OF_TRIAL);
    // The next Time Trial begins with an empty list: the first vehicle for an empty place is a real one.
    c = context(); CHECK(wreckreation_time_trial(&c)); after();
    ghosts.clear(); for (std::uint32_t i = 0; i < 7; ++i) put(GHOSTS + 4 * i, 0xFFFFFFFFu);
    CHECK(create(ghost_name, get(GHOST_VEHICLES + 4 * 3)) == 0x30000 && names() == "class 3");
    CHECK(create(ghost_name, get(GHOST_VEHICLES + 4 * 4)) == 0x30000 && names() == "class 3");
}

// The ghosts of our Time Trial: one that is switched off is away, and none has a sound, a shadow or effects.
void begin_trial() {
    wreckreation::choose_vehicle("bike02_LV02");
    ppu_context c = context(); CHECK(wreckreation_time_trial(&c)); after();
    for (std::uint32_t i = 0; i < 7; ++i) put(GHOSTS + 4 * i, i == 6 ? 0xFFFFFFFFu : i ? 0x20006 : 0x20005);
}
void quiet_ghosts() {
    std::memcpy(&memory[ORGANISER + 0x30], "bike02_LV02", 12);
    frames_of_game();                                                // the switch alone changes nothing
    make_race();
    begin_trial();
    // The very first update: the game comes to the sounds and the effects of each vehicle in it, before it draws anything.
    const std::uint32_t who = take(4);
    const auto sounds_of = [who](std::uint32_t i) { put(who, i); return at_once(motorstorm_engine_sound, SOUNDS, who) + "; " + at_once(motorstorm_tyre_sound, SOUNDS, 0xF0C0FF + i); };
    std::string first;
    const auto turn_of = [&first](std::uint32_t number) {             // the effects of a build without the frame time
        const auto before = meanwhile;
        std::string effects;
        meanwhile = [&effects] { effects = at_once(motorstorm_effect, 0); };
        ppu_context turn = context(car(number)); motorstorm_ghost_turn(&turn); after();
        meanwhile = before;
        return effects + at_once(motorstorm_wheel_effect, 0);
    };
    std::function<void()> update = [&] { first = sounds_of(1) + "; " + sounds_of(0); };
    meanwhile = [&update] { update(); };
    ppu_context u = context(RENDER); motorstorm_world_update(&u);
    if (g_trampoline_fn) { const auto next = g_trampoline_fn; g_trampoline_fn = nullptr; next(&u); }
    after();
    meanwhile = nullptr;
    CHECK(first == "engine rests 1; tyres rest 1; engine 0; tyres 0");
    CHECK(turn_of(0x20005).empty() && turn_of(0x20001) == "effectwheel" && turn_of(0x20006).empty() && turn_of(0x20009) == "effectwheel");
    // The first frame takes the flames of both ghosts away, and after that they are not in the list at all.
    Frame f = frame();
    CHECK(f.cars == "2222" && f.boosts == "1001" && f.effects == kAll && (f.shadows == std::vector<std::uint32_t>{0x20001, 0xFFFFFFFF, 0xFFFFFFFF, 0x20009}));
    f = frame();
    CHECK(f.cars == "2222" && f.boosts == "1111" && (f.effects == std::vector<std::uint32_t>{0x20001, 0x20009}));
    for (const Car& one : cars) CHECK(memory[one.at + 0xE6] == (one.number == 0x20005 || one.number == 0x20006));   // no wait for the boost
    // Their instances and those of their riders have no dark patch.
    const std::uint32_t instances[] = {0x5001, 0x5002, 0x5002, 0x5002, 0x5002, 0x5002, 0, 0x6001, 0x6002};
    for (std::size_t i = 0; i < ghost_volumes::instances.size(); ++i) CHECK(ghost_volumes::instances[i].load() == (i < 9 ? instances[i] : 0));
    CHECK(ghost_volumes::left_out(0x5001) && ghost_volumes::left_out(0x6002) && !ghost_volumes::left_out(0x5000) && !ghost_volumes::left_out(0x6000) && !ghost_volumes::left_out(0));
    CHECK(dark_patches({0x5000, 0x5001, 0x5003, 0x6001, 0x6002, 0x6004}) == "dark 0, dark 3, dark 4100");
    CHECK(dark_patches({0x5001, 0x5002}).empty() && dark_patches({0x5000}) == "dark 0" && dark_patches({}).empty());
    // A full table: 120 places, 30 of them of the ghosts, the last one too.
    std::vector<std::uint32_t> full;
    std::string left;
    for (std::uint32_t i = 0; i < 120; ++i) {
        full.push_back(i % 4 == 3 ? (i % 8 == 3 ? 0x5001 : 0x6002) : 0x5100 + i);
        if (i % 4 != 3) left += (left.empty() ? "dark " : ", dark ") + std::to_string(0x100 + i);
    }
    CHECK(dark_patches(full) == left && get(VOLUMES + 0x5A4) == 90);
    full.assign(120, 0x5000);
    dark_patches(full);
    CHECK(get(VOLUMES + 0x5A4) == 120);
    CHECK((ghost_effects::numbers == std::array<std::uint32_t, 7>{0x20005, 0x20006, 0x20006, 0x20006, 0x20006, 0x20006, 0}));
    // Switched off in the list: the game sets the visibility to 0, or to -0. The vehicle of the player is always there.
    put(car(0x20006) + 0x51C, 0); put(car(0x20001) + 0x51C, 0); put(car(0x20009) + 0x51C, 0);
    CHECK(frame().cars == "2202");
    put(car(0x20005) + 0x51C, 0x80000000);
    CHECK(frame().cars == "2002");
    put(car(0x20005) + 0x51C, 0x3E19999A); put(car(0x20006) + 0x51C, 0x3E19999A);
    // Sounds: a ghost is put to rest once. The sound systems count the vehicles in their own way.
    CHECK(sounds_of(1) == "; " && sounds_of(2) == "engine rests 2; tyres rest 2" && sounds_of(2) == "; ");
    CHECK(sounds_of(0) == "engine 0; tyres 0" && sounds_of(3) == "engine 3; tyres 3" && frame().cars == "2222" && sounds_of(1) == "; ");
    // Effects: the wheels in the turn of a ghost, the hits of its body, and the parts that it loses.
    CHECK(ghost_effects::begin_turn(0x20005) && at_once(motorstorm_wheel_effect, 0).empty());
    CHECK(!ghost_effects::begin_turn(0x20001) && at_once(motorstorm_wheel_effect, 0) == "wheel");
    CHECK(at_once(motorstorm_box_debris, car(0x20005)).empty() && at_once(motorstorm_box_debris, car(0x20001)) == "debris");
    const struct { std::uint32_t first, second; bool ghost; } hits[] = {{bodies.ghost, bodies.wall, true}, {bodies.wall, bodies.ghost, true}, {bodies.ghost, 0, true}, {0, bodies.ghost, true},
        {bodies.player, bodies.wall, false}, {bodies.wall_with_number, bodies.player, false}, {bodies.bare, 0, false}, {0, 0, false}};
    for (const auto& hit : hits) {
        meanwhile = [] { ppu_context c = context(); motorstorm_effect(&c); };
        CHECK(at_once(motorstorm_hit_event, 0, pair_at(0x28, hit.first, hit.second)) == (hit.ghost ? "" : "effect"));
        meanwhile = nullptr;
        CHECK(at_once(motorstorm_hit_sound, 0, 0, pair_at(0xC, hit.first, hit.second)) == (hit.ghost ? "" : "bang") && at_once(motorstorm_effect, 0) == "effect");
    }
    // An error in a function of the game: all of it is back.
    throws_inside = true;
    put(car(0x20006) + 0x51C, 0);
    const std::uint32_t hit = pair_at(0x28, bodies.ghost, 0);
    const std::pair<void (*)(ppu_context*), std::uint32_t> parts[] = {{motorstorm_render_world, RENDER}, {motorstorm_shadow_list, SHADOWS}, {motorstorm_world_transforms, RENDER}, {motorstorm_hit_event, 0}};
    for (const auto& part : parts) {
        bool thrown = false;
        ppu_context c = context(part.second, hit); try { part.first(&c); } catch (int) { thrown = true; }
        CHECK(thrown && places() == kAll && effect_cars() == kAll && boosts() == "1111" && drawn_cars() == "2222" && at_once(motorstorm_effect, 0) == "effect");
    }
    throws_inside = false;
    // A ghost whose vehicle is gone, and no vehicles at all.
    const Car gone = cars[2];
    cars.erase(cars.begin() + 2);
    ppu_context c = context(RENDER); motorstorm_world_update(&c); after();
    CHECK(!ghost_volumes::instances[1].load() && ghost_volumes::instances[7].load() == 0x6001 && !ghost_volumes::instances[8].load() && !ghost_effects::numbers[1]);
    std::vector<std::uint32_t> kept;
    meanwhile = [&kept] { kept = effect_cars(); };
    c = context(RENDER); motorstorm_world_transforms(&c); after();
    CHECK((kept == std::vector<std::uint32_t>{0x20001, 0x20006, 0x20009}));
    meanwhile = nullptr;
    cars.insert(cars.begin() + 2, gone);
    put(0x10138EF0, 0);
    c = context(RENDER); motorstorm_world_update(&c); after();
    for (const auto& part : parts) { c = context(part.second, hit); part.first(&c); after(); }
    for (const auto& one : ghost_volumes::instances) CHECK(!one.load());
    put(0x10138EF0, CARS); put(car(0x20006) + 0x51C, 0x3E19999A);
    // The same numbers with new vehicles are put to rest again.
    c = context(RENDER); motorstorm_world_update(&c); after();
    CHECK(sounds_of(1) == "engine rests 1; tyres rest 1" && sounds_of(1) == "; ");
    // The next race against the AI is one of the game.
    open_page(); go(START_RACE); event(CROSS);
    CHECK(races.size() == 1 && sounds_of(1) == "engine 1; tyres 1");    // also before its first picture
    frames_of_game();
}

// Pictures that are not on the disc get simple ones in the same place.
void pictures() {
    const auto inside = [](int i) {
        const std::vector<std::uint32_t>& p = kPlaces[i].second;
        return std::all_of(bars_of[i].begin(), bars_of[i].end(), [&p](const std::vector<std::uint32_t>& b) {
            return b[0] >= p[0] && b[1] >= p[1] && b[0] + b[2] <= p[0] + p[2] && b[1] + b[3] <= p[1] + p[3] && int(b[2]) > 0 && int(b[3]) > 0 && (b[4] & 0xFF); });
    };
    const auto missing = [] { return std::all_of(std::begin(kPlaces), std::end(kPlaces), [](const auto& place) { return get(MODE + place.first) == 0xFFFFFFFFu; }); };
    for (const auto& place : kPlaces) put(MODE + place.first, 0xFFFFFFFFu);
    // The words of the pause menu have the brushes of the regular one (trial_brushes.h), so here their places are only noted.
    ppu_context c = context(MODE, RENDER_INFO); motorstorm_trial_pause(&c); after();
    CHECK(calls == std::vector<std::string>{"pause"} && missing() && (drawn == std::vector<std::uint32_t>{0xFFFFFFFFu, 0x7A11}));
    CHECK(bars_of[0].empty() && bars_of[1].empty() && bars_of[7].empty() && bars_of[8].empty() && bars_of[2].size() > 6);
    const auto lines = [] { std::string all; for (const auto& line : trial_brushes::lines) all += std::to_string(line.y) + (line.chosen ? "+ " : "- "); return all; };
    CHECK(lines() == "264+ 312+ 360- " && !trial_brushes::age);      // two brushes at one word are one, and the chosen one wins
    trial_brushes::add(371, true); trial_brushes::add(372, false); trial_brushes::add(353, true);
    CHECK(lines() == "264+ 312+ 360+ 371+ ");
    // The list of the ghosts has simple ones.
    calls.clear(); drawn.clear(); trial_brushes::age = 2;
    c = context(MODE, RENDER_INFO); motorstorm_trial_ghosts(&c); after();
    CHECK(calls == std::vector<std::string>{"ghosts"} && missing() && trial_brushes::age == 2 && lines() == "264+ 312+ 360+ 371+ ");
    CHECK((drawn == std::vector<std::uint32_t>{0xFFFFFFFFu}));
    const std::size_t counts[] = {1, 1, 0, 1, 0, 4, 0, 0, 0};        // the brush of a word that is not chosen stays away
    for (int i = 0; i < int(kPlaceCount); ++i) { CHECK(inside(i)); if (i != 2 && i != 4) CHECK(bars_of[i].size() == counts[i]); }
    CHECK(bars_of[2].size() > 6 && bars_of[4].size() > 10);
    // The tick goes down to the right for a third of its width, then up to the right.
    const std::vector<std::vector<std::uint32_t>>& tick = bars_of[2];
    const std::size_t turn = std::size_t(std::max_element(tick.begin(), tick.end(), [](const auto& a, const auto& b) { return a[1] < b[1]; }) - tick.begin());
    CHECK(turn >= 2 && turn <= tick.size() / 2);
    for (std::size_t i = 1; i < tick.size(); ++i) CHECK(tick[i][0] > tick[i - 1][0] && (i <= turn ? tick[i][1] > tick[i - 1][1] : tick[i][1] < tick[i - 1][1]));
    CHECK(tick.back()[1] < tick[0][1]);
    CHECK(bars_of[0][0][1] + bars_of[0][0][3] / 2 == 264 && bars_of[1][0][1] + bars_of[1][0][3] / 2 == 312 && bars_of[0][0][3] == 36);   // on the line of the word
    CHECK(bars_of[3][0] == (std::vector<std::uint32_t>{60, 40, 300, 50, 0x60}));
    std::vector<std::uint32_t> low = bars_of[4][0], high = bars_of[4][0];   // both strokes go from one end to the other
    for (const auto& b : bars_of[4]) { if (b[1] < low[1]) low = b; if (b[1] > high[1]) high = b; }
    CHECK(low[1] - 570 < 12 && 620 - high[1] - high[3] < 13);
    // A picture that is there stays the one of the game.
    drawn.clear(); put(MODE + 0xAD4, 77);
    c = context(MODE, RENDER_INFO); motorstorm_trial_ghosts(&c); after();
    CHECK((drawn == std::vector<std::uint32_t>{77, 0xFFFFFFFFu}) && bars_of[2].empty() && get(MODE + 0xAD4) == 77);
    put(MODE + 0xAD4, 0xFFFFFFFFu); CHECK(missing());
    throws_inside = true;
    bool thrown = false;
    c = context(MODE, RENDER_INFO); try { motorstorm_trial_ghosts(&c); } catch (int) { thrown = true; }
    CHECK(thrown && missing());
}

// The pause menu of the Time Trial is away while the game asks whether to quit.
void question() {
    constexpr std::uint32_t SCREEN = 0x73000, OTHER = MODE + 0x4000;
    const auto menu = [](std::uint32_t mode = MODE) {
        mode_now = mode; seen_menu = -1;
        ppu_context c = context(mode, RENDER_INFO); motorstorm_trial_pause(&c); after();
        CHECK(memory[mode + 0xB0B] == 7 && memory[mode + 0xB0D] == 1 && memory[mode + 0xB0E] == 8);
        return seen_menu;
    };
    const auto shows = [](std::uint32_t what) { put(SCREEN + 0x688, what); };
    for (const std::uint32_t mode : {MODE, OTHER}) {
        for (const auto& place : kPlaces) put(mode + place.first, 0xFFFFFFFFu);
        memory[mode + 0xB0B] = 7; memory[mode + 0xB0D] = 1; memory[mode + 0xB0E] = 8;
    }
    put(0x688, 4); CHECK(menu() == 1);                   // no race screen
    put(0x10138D98, SCREEN);
    for (const std::uint32_t other : {0, 1, 2, 5, 6}) { shows(other); CHECK(menu() == 1); }
    shows(2); CHECK(menu() == 1);
    shows(3); CHECK(menu() == 0);                        // the question opens, then it is there
    shows(4); CHECK(menu() == 0 && menu() == 0);
    shows(2); CHECK(menu() == 0);                        // the press that answers is not one for the menu
    CHECK(menu() == 1 && menu() == 1);
    shows(4); CHECK(menu() == 0);                        // quit: the next trial has a menu at once
    shows(2); CHECK(menu(OTHER) == 1 && menu(OTHER) == 1);
    shows(3); throws_inside = true;
    bool thrown = false;
    mode_now = MODE; ppu_context c = context(MODE, RENDER_INFO); try { motorstorm_trial_pause(&c); } catch (int) { thrown = true; }
    CHECK(thrown && seen_menu == 0 && memory[MODE + 0xB0D] == 1);
    throws_inside = false;
    c = context(MODE, RENDER_INFO); motorstorm_trial_ghosts(&c); after(); CHECK(seen_menu == 1);   // the list of ghosts is no menu
}

// The mode reads its buttons without a sound, and here it has the sounds of the regular pause menu. The menu and the list
// are out of the picture while the right stick moves the camera.
void menu_sounds() {
    constexpr std::uint32_t PRESSED = MODE + 0x14, LIST = MODE + 0xB0C, CURSOR = 0x10139F1C, COLUMN = 0x1013A004, LINE = 0x1013A000;
    for (const auto& place : kPlaces) put(MODE + place.first, 0xFFFFFFFFu);
    memory[MODE + 0xB0D] = 1;
    const auto heard = [](void (*function)(ppu_context*), std::uint32_t buttons, std::uint32_t moved) {
        sounds.clear(); put(PRESSED, buttons);
        if (moved) meanwhile = [moved] { put(moved, get(moved) + 1); };
        ppu_context c = context(MODE, RENDER_INFO); function(&c); after();
        meanwhile = nullptr;
        std::string all;
        for (const int one : sounds) all += char('0' + one);
        return all;
    };
    CHECK(heard(motorstorm_trial_pause, 0, 0).empty() && heard(motorstorm_trial_pause, 0, CURSOR) == "0" && heard(motorstorm_trial_pause, 0x10, 0) == "1");
    CHECK(heard(motorstorm_trial_pause, 0x10, CURSOR) == "1" && heard(motorstorm_trial_pause, 0x20, 0).empty() && heard(motorstorm_trial_pause, 0x4F, 0).empty());
    draws = false;                                                   // no menu: the buttons drive
    CHECK(heard(motorstorm_trial_pause, 0x10, 0).empty() && heard(motorstorm_trial_pause, 0, CURSOR).empty() && trial_brushes::lines.empty());
    memory[LIST] = 1;                                                // the list of the ghosts is open: another button chooses there too
    CHECK(heard(motorstorm_trial_pause, 0, COLUMN) == "0" && heard(motorstorm_trial_pause, 0, LINE) == "0" && heard(motorstorm_trial_pause, 0x20, 0) == "1");
    CHECK(heard(motorstorm_trial_pause, 0x10, 0) == "1" && heard(motorstorm_trial_pause, 0, 0).empty() && heard(motorstorm_trial_ghosts, 0x10, COLUMN).empty());
    draws = true;
    heard(motorstorm_trial_pause, 0, 0);
    CHECK(bars_of[0].size() == 1);                                   // the list has its own bar, also in place of the menu
    memory[LIST] = 0;
    put(0x10138D10, 0); CHECK(heard(motorstorm_trial_pause, 0x10, 0).empty()); put(0x10138D10, AUDIO);

    // SETTINGS has a word below those of the mode, and its page stands in place of the menu.
    const auto settings = [&] { settings_drawn.clear(); calls.clear(); const std::string all = heard(motorstorm_trial_pause, 0x10, 0); return settings_drawn + "/" + all + (calls.empty() ? "" : "/" + calls.back()); };
    CHECK(settings() == "word/1/pause");
    draws = false; CHECK(settings() == "//pause"); draws = true;
    memory[LIST] = 1; CHECK(settings() == "/1/pause"); memory[LIST] = 0;
    settings_drawn.clear(); heard(motorstorm_trial_ghosts, 0, 0); CHECK(settings_drawn.empty());
    page_of_settings = true; CHECK(settings() == "page/"); page_of_settings = false;

    constexpr std::uint32_t CAMERA = 0x7B000, GLOBALS = 0x7C000, ALPHA = RENDERER + 0x1C, FULL = 0x3F800000;
    const auto alpha = [](void (*function)(ppu_context*)) {
        seen_alpha = 0x55; ppu_context c = context(MODE, RENDER_INFO); function(&c); after();
        CHECK(get(ALPHA) == FULL);
        return seen_alpha;
    };
    put(ALPHA, FULL);
    for (const auto function : {motorstorm_trial_pause, motorstorm_trial_ghosts}) {
        put(0x10138E20, CAMERA); put(0x10138E40, GLOBALS); put(CAMERA + 0x954, 0); memory[CAMERA + 0x902] = 0; memory[GLOBALS + 0x6C] = 1;
        CHECK(alpha(function) == FULL);
        put(CAMERA + 0x954, 1); CHECK(alpha(function) == 0);         // only the scene
        memory[GLOBALS + 0x6C] = 0; CHECK(alpha(function) == FULL);  // no pause: the other cameras of the race have a HUD
        memory[GLOBALS + 0x6C] = 1; put(CAMERA + 0x954, 2); CHECK(alpha(function) == FULL);
        memory[CAMERA + 0x902] = 1; CHECK(alpha(function) == 0);     // it moves
        throws_inside = true;
        bool thrown = false;
        ppu_context c = context(MODE, RENDER_INFO); try { function(&c); } catch (int) { thrown = true; }
        throws_inside = false;
        CHECK(thrown && get(ALPHA) == FULL);
        put(0x10138E20, 0); put(0x902, 0x01010101); CHECK(alpha(function) == FULL); put(0x902, 0);
        put(0x10138E20, CAMERA); put(0x10138E40, 0); memory[0x6C] = 1; CHECK(alpha(function) == FULL); memory[0x6C] = 0;
    }
}

void catch_up() {
    const auto band = [](int answer) {
        pull = answer; released = 0;
        put(DRIVER_STATE + 0x94, 0x11); put(DRIVER_STATE + 0xBC, 0x42200000); put(DRIVER + 0x23C, 0x22); memory[DRIVER_STATE + 4] = 1;
        ppu_context c = context(DRIVER); c.gpr[7] = DRIVER + 0x23C; motorstorm_flocking_response(&c); after();
        return int(c.gpr[3]);
    };
    const auto of_game = [] { return get(DRIVER_STATE + 0x94) == 0x3F400000 && get(DRIVER_STATE + 0xBC) == 0x41C80000 && !get(DRIVER + 0x23C) && !released; };
    open_page();
    put(ORGANISER + 4, 2); put(PAGES + 0x28, 2);
    CHECK(band(2) == 2 && of_game());                                // on
    put(PAGES + 0x28, 4); go(CATCH_UP); event(CROSS); put(PAGES + 0x28, 2);
    CHECK(band(0) == 0 && of_game());                                // no player yet
    for (const int answer : {1, 2, 3}) {
        CHECK(band(answer) == 0 && !get(DRIVER_STATE + 0x94) && get(DRIVER_STATE + 0xBC) == 0x42200000 && get(DRIVER + 0x23C) == 0x3F800000);
        CHECK(released == 1 && !memory[DRIVER_STATE + 4]);
    }
    memory[DRIVER_STATE + 4] = 0; released = 0; pull = 2;
    ppu_context c = context(DRIVER); c.gpr[7] = DRIVER + 0x23C; motorstorm_flocking_response(&c); after(); CHECK(!released);
    put(ORGANISER + 4, 1); CHECK(band(3) == 3 && of_game());         // a race of the festival
    put(ORGANISER + 4, 2); put(PAGES + 0x28, 6); CHECK(band(3) == 3 && of_game());
}

// The ticket and the vehicle of the festival are there again.
void festival() {
    ppu_context c = context();
    wreckreation_back_in_menu(&c); after();
    CHECK(get(ORGANISER + 4) == 1 && letters(ORGANISER + 0x30) == "racetruck01_LV01");
    wreckreation_leave_menu();
    put(ORGANISER + 4, 2); put(ORGANISER + 8, 0); put(ORGANISER + 0xC, 0xFFFFFFFFu); put(ORGANISER + 0x2C, 0);
    std::memcpy(&memory[ORGANISER + 0x30], "bike02_LV02", 12);
    c = context(); wreckreation_back_in_menu(&c); after();
    CHECK(get(ORGANISER + 4) == 1 && get(ORGANISER + 8) == 0x7777 && get(ORGANISER + 0xC) == 2 && get(ORGANISER + 0x2C) == 5 && letters(ORGANISER + 0x30) == "racetruck01_LV01");
    put(ORGANISER + 8, 0x8888);                                      // only once
    c = context(); wreckreation_back_in_menu(&c); after();
    CHECK(get(ORGANISER + 8) == 0x8888);
}
}  // namespace

bool pause_settings::page_open() { return page_of_settings; }
void pause_settings::draw_page(ppu_context* c, std::uint32_t gui) { CHECK(settings_call(c, gui)); settings_drawn += "page"; }
void pause_settings::draw_trial_word(ppu_context* c, std::uint32_t gui) { CHECK(settings_call(c, gui) && !mode_draws); settings_drawn += "word"; }
pause_settings::Word pause_settings::word() { return Word::kAway; }

int main(int argc, char** argv) {
    if (argc != 3) return 2;
    set_up();
    hud_place::flat_at_edges = true;                                 // while the lists of the Time Trial are drawn
    const std::string mode = argv[1];
    if (mode == "pages-off") off();
    else if (mode == "pages-options") options();
    else if (mode == "pages-travel") travel();
    else if (mode == "pages-panel") panels();
    else if (mode == "pages-classes") classes();
    else if (mode == "pages-vehicle") vehicle(argv[2]);
    else if (mode == "pages-race") race(false);
    else if (mode == "pages-throw") race(true);
    else if (mode == "pages-trial") trial();
    else if (mode == "pages-ghosts") ghost_vehicles();
    else if (mode == "pages-pictures") pictures();
    else if (mode == "pages-quiet") quiet_ghosts();
    else if (mode == "pages-sounds") menu_sounds();
    else if (mode == "pages-question") question();
    else if (mode == "pages-catch-up") catch_up();
    else if (mode == "pages-festival") festival();
    else return 2;
    CHECK(hud_place::flat_at_edges);
    if (bad) return 1;
    std::puts("wreckreation: passed");
    return 0;
}
