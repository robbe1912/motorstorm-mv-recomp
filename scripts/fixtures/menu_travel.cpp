// Held directions and rows without an end in an authored game, for src/motorstorm/menu_travel.cpp. No game data. The pad
// state and the two kinds of rows have the memory layout of the game, and each stand-in does what the function of the game does.
#include "ppu_recomp.h"
#include "motorstorm/menu_travel.h"
#include "motorstorm/options_pages.h"

#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <string>
#include <vector>

void motorstorm_gui_event(ppu_context*);
void motorstorm_row_right(ppu_context*);
void motorstorm_row_left(ppu_context*);
void motorstorm_page_row_input(ppu_context*);
void motorstorm_setup_event(ppu_context*);

struct Clock {
    using duration = std::chrono::milliseconds;
    using time_point = std::chrono::time_point<Clock, duration>;
    static time_point now();
};
static long long milliseconds = 50000;
Clock::time_point Clock::now() { return time_point(duration(milliseconds)); }

extern "C" thread_local void (*g_trampoline_fn)(void*);
thread_local void (*g_trampoline_fn)(void*) = nullptr;
extern "C" thread_local ppu_context* g_active_ctx;
thread_local ppu_context* g_active_ctx = nullptr;
static std::vector<std::uint8_t> memory(0x100000);
extern "C" std::uint8_t* vm_base;
std::uint8_t* vm_base = memory.data();

namespace {
enum : std::uint32_t { STACK = 0x90000, HANDLER = 0x10000, ROW = 0x20000, PAGE_ROW = 0x28000, WORDS = 0x30000, STATE = 0x40000 };
enum : std::uint32_t { RIGHT = 0, ACCEPT = 4, DOWN = 6, BACK = 8, UP = 0x35, LEFT = 0x3F, NOTHING = 0x30 };   // events
struct Layout { std::uint32_t words, chosen, closed; } const kRow{0x50, 0x60, 0x9E}, kPageRow{0x5C, 0x6C, 0xAA};
int bad;
#define CHECK(x) do { if (!(x)) { std::fprintf(stderr, "FAIL line %d: %s\n", __LINE__, #x); ++bad; } } while (0)

std::uint32_t get(std::uint32_t a) { return std::uint32_t(memory[a]) << 24 | std::uint32_t(memory[a + 1]) << 16 | std::uint32_t(memory[a + 2]) << 8 | memory[a + 3]; }
void put(std::uint32_t a, std::uint32_t v) { for (int i = 0; i < 4; ++i) memory[a + std::uint32_t(i)] = std::uint8_t(v >> (24 - 8 * i)); }
ppu_context context(std::uint32_t a, std::uint32_t b = 0) {
    ppu_context c{};
    c.gpr[1] = STACK; c.gpr[3] = a; c.gpr[4] = b;
    for (int r = 14; r < 32; ++r) c.gpr[r] = 0x1400u + unsigned(r);
    return c;
}
void clobber(ppu_context* c) { for (int r = 3; r <= 12; ++r) c->gpr[r] = 0xDEAD0000u + unsigned(r); }
void after(const ppu_context& c) {
    CHECK(!g_trampoline_fn && c.gpr[1] == STACK);
    for (int r = 14; r < 32; ++r) CHECK(c.gpr[r] == 0x1400u + unsigned(r));
}

// A row: a letter is a word that can be chosen, a dot one that cannot.
void fill(std::uint32_t row, const Layout& at, const std::string& words, int chosen, bool closed = false) {
    for (std::uint32_t i = 0; i < words.size(); ++i) { std::memset(&memory[WORDS + i * 0x4C], 0xEE, 0x4C); memory[WORDS + i * 0x4C + 0x42] = words[i] != '.'; }
    put(row + at.words, words.empty() ? 0u : std::uint32_t(WORDS)); put(row + at.words + 4, words.empty() ? 0u : WORDS + std::uint32_t(words.size()) * 0x4Cu);
    put(row + at.chosen, std::uint32_t(chosen)); memory[row + at.closed] = closed;
}
int moves, steps;   // slides of a row, calls of its step
std::uint32_t slide(std::uint32_t row, const Layout& at, bool right) {   // both copies of HorizontalSlideMenu
    ++steps;
    if (memory[row + at.closed]) return 0;
    const std::uint32_t begin = get(row + at.words); const int count = int((get(row + at.words + 4) - begin) / 0x4C);
    for (int i = int(get(row + at.chosen)) + (right ? 1 : -1); right ? i < count : i >= 0; i += right ? 1 : -1) {
        if (i < 0 || i >= count || !memory[begin + std::uint32_t(i) * 0x4C + 0x42]) continue;
        put(row + at.chosen, std::uint32_t(i)); ++moves;
        return 1;
    }
    return 0;
}
std::uint64_t answer;
void late_answer(void* c) { static_cast<ppu_context*>(c)->gpr[3] = answer; }
void leave(ppu_context* c, std::uint32_t result) { clobber(c); answer = result; g_trampoline_fn = late_answer; }   // the slide is a call in the last place
int plays, others;
std::vector<int> applied;   // the words that SETUP applied
}  // namespace

void game_original_row_right(ppu_context* c) { CHECK(c->gpr[1] == STACK); leave(c, slide(std::uint32_t(c->gpr[3]), kRow, true)); }
void game_original_row_left(ppu_context* c) { CHECK(c->gpr[1] == STACK); leave(c, slide(std::uint32_t(c->gpr[3]), kRow, false)); }
void game_original_page_row_input(ppu_context* c) {
    const std::uint32_t row = std::uint32_t(c->gpr[3]), event = std::uint32_t(c->gpr[4]);
    if (event == RIGHT || event == LEFT) leave(c, slide(row, kPageRow, event == RIGHT));
    else { ++others; clobber(c); c->gpr[3] = event == ACCEPT; }
}
void game_original_setup_event(ppu_context* c) {
    const std::uint32_t state = std::uint32_t(c->gpr[3]), event = std::uint32_t(c->gpr[4]), row = get(state + 0x78);
    const int count = row ? int((get(row + 0x54) - get(row + 0x50)) / 0x4C) : 0, chosen = row ? int(get(row + 0x60)) : 0;
    if (get(state + 0x84) == 0xFFFFFFFF && row && (event == RIGHT ? count - 1 > chosen : event == LEFT && chosen > 0)) {
        ++plays;
        ppu_context d = context(row); (event == RIGHT ? motorstorm_row_right : motorstorm_row_left)(&d);
        while (g_trampoline_fn) { const auto next = g_trampoline_fn; g_trampoline_fn = nullptr; next(&d); }
        applied.push_back(int(get(row + 0x60)));
    } else {
        ++others;
        if ((event != RIGHT && event != LEFT) || get(state + 0x84) != 0xFFFFFFFF) CHECK(chosen >= 0 && chosen < count);   // the word that acts
    }
    clobber(c); c->gpr[3] = NOTHING;
}
// The pages of the options (options_pages.cpp) come first. They keep an event, or move their own row with the step of this file.
enum { NOT_THEIRS, KEPT, MOVED } pages = NOT_THEIRS;
int asked;
bool options_pages_event(ppu_context* c, void (*original)(ppu_context*)) {
    ++asked;
    if (pages == MOVED) original(c);
    if (pages == KEPT) c->gpr[3] = NOTHING;
    return pages != NOT_THEIRS;
}
void game_original_gui_event(ppu_context* c) {
    CHECK(c->gpr[3] == HANDLER);
    const std::uint32_t number = get(HANDLER + 0x17C);
    clobber(c);
    c->gpr[3] = number == 1 ? ACCEPT : number == 2 ? BACK : number == 3 ? UP : number == 4 ? DOWN : number == 5 ? LEFT : number == 6 ? RIGHT : NOTHING;
}

namespace {
// One frame: the game notes the new button and all that are down, and asks for the event.
std::uint32_t frame(long long wait, int button, unsigned down) {
    milliseconds += wait;
    put(HANDLER + 0x17C, std::uint32_t(button));
    memory[HANDLER + 0x188] = 1; memory[HANDLER + 0x189] = 0xFF; memory[HANDLER + 0x18A] = std::uint8_t(down >> 8); memory[HANDLER + 0x18B] = std::uint8_t(down);
    ppu_context c = context(HANDLER); motorstorm_gui_event(&c); after(c);
    return std::uint32_t(c.gpr[3]);
}
std::uint32_t ask_again() { ppu_context c = context(HANDLER); motorstorm_gui_event(&c); after(c); return std::uint32_t(c.gpr[3]); }
int step(void (*function)(ppu_context*), std::uint32_t row, const Layout& at, std::uint32_t event = 0) {   // the chosen word, or -9 for another answer than the game's
    const int before = int(get(row + at.chosen)); moves = 0;
    ppu_context c = context(row, event); function(&c);
    while (g_trampoline_fn) { const auto next = g_trampoline_fn; g_trampoline_fn = nullptr; next(&c); }
    after(c);
    const int now = int(get(row + at.chosen));
    return std::uint32_t(c.gpr[3]) == (now != before) && moves == (now != before) ? now : -9;
}
int right(const std::string& words, int chosen, bool closed = false) { fill(ROW, kRow, words, chosen, closed); return step(motorstorm_row_right, ROW, kRow); }
int left(const std::string& words, int chosen, bool closed = false) { fill(ROW, kRow, words, chosen, closed); return step(motorstorm_row_left, ROW, kRow); }
int page_right(const std::string& words, int chosen) { fill(PAGE_ROW, kPageRow, words, chosen); return step(motorstorm_page_row_input, PAGE_ROW, kPageRow, RIGHT); }
int page_left(const std::string& words, int chosen) { fill(PAGE_ROW, kPageRow, words, chosen); return step(motorstorm_page_row_input, PAGE_ROW, kPageRow, LEFT); }
int setup(const std::string& words, int chosen, std::uint32_t event, std::uint32_t type = 0x10066828, std::uint32_t waits = 0xFFFFFFFF, bool closed = false) {
    fill(ROW, kRow, words, chosen, closed); put(STATE, type); put(STATE + 0x78, ROW); put(STATE + 0x84, waits); plays = others = moves = 0; applied.clear();
    ppu_context c = context(STATE, event); motorstorm_setup_event(&c); after(c);
    const int now = int(get(ROW + 0x60));
    CHECK(c.gpr[3] == NOTHING);
    if (now == chosen) CHECK(!plays && applied.empty() && !moves);                                     // no sound, no value, no slide
    else CHECK(plays == 1 && applied == std::vector<int>{now} && moves == 1);
    return now;
}

void off() {
    CHECK(!menu_travel::enabled() && !menu_travel::turns() && !menu_travel::held());
    CHECK(frame(0, 4, 0x4000) == DOWN);
    for (int i = 0; i < 40; ++i) CHECK(frame(50, 0, 0x4000) == NOTHING);
    steps = 0;
    CHECK(right("abc", 2) == 2 && left("abc", 0) == 0 && page_right("abc", 2) == 2 && page_left("abc", 0) == 0 && steps == 4);
    CHECK(setup("abc", 2, RIGHT) == 2 && setup("abc", 0, LEFT) == 0 && !plays);
    CHECK(right("abc", 0) == 1 && left("abc", 2) == 1 && setup("abc", 0, RIGHT) == 1);
    ppu_context c = context(ROW); fill(ROW, kRow, "abc", 0); motorstorm_row_right(&c); CHECK(g_trampoline_fn == late_answer); g_trampoline_fn = nullptr;   // left to the caller, as before
}

void held() {
    const struct { int number; unsigned bit; std::uint32_t event; } directions[] = {{3, 0x1000, UP}, {4, 0x4000, DOWN}, {5, 0x8000, LEFT}, {6, 0x2000, RIGHT}};
    for (const auto& d : directions) {
        CHECK(frame(1000, d.number, d.bit) == d.event && !menu_travel::held() && menu_travel::turns());
        CHECK(frame(399, 0, d.bit) == NOTHING && !menu_travel::held());
        CHECK(frame(1, 0, d.bit) == d.event && menu_travel::held() && !menu_travel::turns());
        CHECK(frame(119, 0, d.bit) == NOTHING && !menu_travel::held() && menu_travel::turns());
        CHECK(frame(1, 0, d.bit) == d.event && menu_travel::held());
        CHECK(frame(450, 0, d.bit) == d.event && frame(1, 0, d.bit) == NOTHING);         // one after a long frame
        CHECK(frame(118, 0, d.bit) == NOTHING && frame(1, 0, d.bit) == d.event);
        CHECK(frame(200, 0, 0) == NOTHING && frame(450, 0, 0) == NOTHING);               // let go
        CHECK(frame(450, 0, d.bit) == NOTHING && frame(450, 0, d.bit) == NOTHING);       // down again without a press: not ours
    }
    // A second question in the same frame gets the same answer and does not start the time anew.
    CHECK(frame(0, 4, 0x4000) == DOWN && ask_again() == DOWN && !menu_travel::held());
    CHECK(frame(400, 0, 0x4000) == DOWN && ask_again() == DOWN && menu_travel::held());
    CHECK(frame(120, 0, 0x4000) == DOWN && ask_again() == DOWN && menu_travel::held());
    // Another button ends it, and another direction takes over.
    CHECK(frame(10, 1, 0x4040) == ACCEPT && !menu_travel::held() && frame(450, 0, 0x4000) == NOTHING);
    CHECK(frame(10, 6, 0x6000) == RIGHT && frame(399, 0, 0x6000) == NOTHING && frame(1, 0, 0x6000) == RIGHT);
    CHECK(frame(500, 0, 0x4000) == NOTHING);                                             // the one from before is still down
    // Nobody asks while a race loads. The press after that is a new one.
    CHECK(frame(1000, 4, 0x4000) == DOWN && frame(3000, 4, 0x4000) == DOWN && frame(399, 0, 0x4000) == NOTHING && frame(1, 0, 0x4000) == DOWN);
    // The same after a repeated event, with the direction still down and with a new press of it.
    CHECK(frame(120, 0, 0x4000) == DOWN && menu_travel::held());
    CHECK(frame(3000, 0, 0x4000) == NOTHING && !menu_travel::held() && frame(399, 0, 0x4000) == NOTHING && frame(1, 0, 0x4000) == DOWN && menu_travel::held());
    CHECK(frame(3000, 4, 0x4000) == DOWN && !menu_travel::held() && menu_travel::turns() && frame(399, 0, 0x4000) == NOTHING && frame(1, 0, 0x4000) == DOWN);
    CHECK(menu_travel::held() && frame(10, 4, 0x4000) == DOWN && !menu_travel::held() && frame(399, 0, 0x4000) == NOTHING);   // a quick one
    // A button that is no direction gives one event.
    CHECK(frame(10, 1, 0x40) == ACCEPT && frame(450, 0, 0x40) == NOTHING && frame(10, 2, 0x20) == BACK && frame(450, 0, 0x20) == NOTHING);
}

void rows() {
    CHECK(frame(1000, 0, 0) == NOTHING);
    steps = 0;
    CHECK(right("abcd", 1) == 2 && left("abcd", 2) == 1 && steps == 2 && moves == 1);    // inside: as before, with one step
    CHECK(right("abcd", 3) == 0 && moves == 1 && left("abcd", 0) == 3 && moves == 1);
    CHECK(right(".bcd", 3) == 1 && left("abc.", 0) == 2);                                // words that cannot be chosen
    CHECK(right("ab..", 1) == 0 && left("..cd", 2) == 3 && right("a.c", 0) == 2);
    CHECK(right("a", 0) == 0 && left("a", 0) == 0 && right("..c..", 2) == 2 && left("..c..", 2) == 2);   // the only one
    CHECK(right("ab", 1) == 0 && left("ab", 0) == 1 && right("abc", 2) == 0 && left("abc", 0) == 2);
    CHECK(right("", 0) == 0 && left("", 0) == 0 && right("abc", 2, true) == 2 && left("abc", 0, true) == 0);
    CHECK(page_right("abcd", 3) == 0 && page_left("abcd", 0) == 3 && page_right("abcd", 0) == 1 && page_right("ab.", 1) == 0 && page_left("a", 0) == 0);
    others = steps = 0;
    fill(PAGE_ROW, kPageRow, "abc", 1);
    for (const std::uint32_t event : {ACCEPT, BACK, UP, DOWN, NOTHING}) { ppu_context c = context(PAGE_ROW, event); motorstorm_page_row_input(&c); after(c); CHECK(c.gpr[3] == (event == ACCEPT)); }
    CHECK(others == 5 && !steps && get(PAGE_ROW + 0x6C) == 1);
    // SETUP
    CHECK(setup("abc", 2, RIGHT) == 0 && plays == 1 && setup("abc", 0, LEFT) == 2 && plays == 1);
    CHECK(setup("abc", 1, RIGHT) == 2 && plays == 1 && setup("abc", 1, LEFT) == 0);
    CHECK(setup("ab.", 1, RIGHT) == 0 && setup(".bc", 1, LEFT) == 2 && setup(".bc", 2, RIGHT) == 1);
    CHECK(setup("abc", 2, ACCEPT) == 2 && others == 1 && setup("abc", 0, BACK) == 0 && setup("abc", 0, UP) == 0);
    for (const std::uint32_t loudness : {0x10066878u, 0x100668C8u}) CHECK(setup("abc", 2, RIGHT, loudness) == 2 && !plays && setup("abc", 0, LEFT, loudness) == 0 && !plays);
    CHECK(setup("abc", 2, RIGHT, 0x10066828, 5) == 2 && !plays && setup("abc", 2, RIGHT, 0x10066828, 0xFFFFFFFF, true) == 2 && !plays);
    CHECK(setup("..c", 2, RIGHT) == 2 && setup("a..", 0, LEFT) == 0 && setup("...", 2, RIGHT) == 2 && setup("..", 0, LEFT) == 0);   // no other word to go to
    CHECK(setup("a", 0, RIGHT) == 0 && !plays && setup("a", 0, LEFT) == 0 && !plays && setup("..c", 2, RIGHT) == 2);
    put(STATE + 0x78, 0); put(STATE + 0x84, 0xFFFFFFFF); ppu_context c = context(STATE, RIGHT); motorstorm_setup_event(&c); after(c);   // no row yet
    asked = 0;
    pages = KEPT; CHECK(setup("abc", 1, RIGHT) == 1 && !plays && !others && asked == 1);
    pages = MOVED; CHECK(setup("abc", 2, RIGHT) == 0 && plays == 1 && setup("abc", 0, RIGHT) == 1 && plays == 1 && asked == 3);
    pages = NOT_THEIRS;
    // A direction that stays pressed stops at the end.
    CHECK(frame(1000, 6, 0x2000) == RIGHT && right("abc", 2) == 0 && frame(400, 0, 0x2000) == RIGHT);
    steps = 0;
    CHECK(right("abc", 1) == 2 && right("abc", 2) == 2 && left("abc", 0) == 0 && page_right("abc", 2) == 2 && page_left("abc", 0) == 0 && steps == 5);
    CHECK(setup("abc", 2, RIGHT) == 2 && !plays && setup("abc", 0, LEFT) == 0 && setup("abc", 0, RIGHT) == 1);
    CHECK(frame(10, 0, 0) == NOTHING && right("abc", 2) == 0);
}
}  // namespace

int main(int argc, char** argv) {
    const std::string mode = argc == 2 ? argv[1] : "";
    if (mode == "travel-off") off();
    else if (mode == "travel-held") held();
    else if (mode == "travel-rows") rows();
    else return 2;
    if (bad) return 1;
    std::puts("menu travel: passed");
    return 0;
}
