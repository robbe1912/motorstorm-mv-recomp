// The options page and the race of WRECKREATION in an authored game, for src/motorstorm/wreckreation_page.cpp and
// wreckreation_race.cpp. No game data. The row of words, the organiser and the page manager have the memory layout of the
// game; each stand-in of a game function does what the function does with it.
#include "ppu_recomp.h"
#include "motorstorm/wreckreation_menu.h"
#include "wreckreation.h"

#include <algorithm>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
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

extern "C" thread_local void (*g_trampoline_fn)(void*);
thread_local void (*g_trampoline_fn)(void*) = nullptr;
extern "C" thread_local ppu_context* g_active_ctx;
thread_local ppu_context* g_active_ctx = nullptr;
static std::vector<std::uint8_t> memory(0x10200000);
extern "C" std::uint8_t* vm_base;
std::uint8_t* vm_base = memory.data();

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
void after() {
    CHECK(std::all_of(&memory[STACK], &memory[STACK + 0x400], [](std::uint8_t b) { return b == 0xC3; }));
    CHECK(!g_trampoline_fn);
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
enum { START_RACE, TRACK, TIME, LAPS, CLASSES, LEAST, MOST, CATCH_UP, VEHICLE };
const std::string kWords = "START RACE|TRACK|TIME OF DAY|LAPS|CLASSES|RIVALS MIN|RIVALS MAX|CATCH UP|VEHICLE";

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
    put(PAGES + 4, WIDGETS); put(WIDGETS, RENDER_INFO); put(RENDER_INFO, RENDERER); put(PAGES + 0xC + 4 * 4, PAGE); put(ROW + 0xD0, STYLE);
    wreckreation::load();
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
    CHECK((calls == std::vector<std::string>{"items", "selected", "cancel", "event", "info", "grid", "file", "picture", "liveries", "render", "band"}));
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
    for (const int w : {START_RACE, CLASSES, VEHICLE}) { go(w); CHECK(event(UP) == UP && event(DOWN) == DOWN); }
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

int main(int argc, char** argv) {
    if (argc != 3) return 2;
    set_up();
    const std::string mode = argv[1];
    if (mode == "pages-off") off();
    else if (mode == "pages-options") options();
    else if (mode == "pages-panel") panels();
    else if (mode == "pages-classes") classes();
    else if (mode == "pages-vehicle") vehicle(argv[2]);
    else if (mode == "pages-race") race(false);
    else if (mode == "pages-throw") race(true);
    else if (mode == "pages-catch-up") catch_up();
    else if (mode == "pages-festival") festival();
    else return 2;
    if (bad) return 1;
    std::puts("wreckreation: passed");
    return 0;
}
