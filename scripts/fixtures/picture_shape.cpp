// The flat layer of an authored game for src/motorstorm/picture_shape.cpp. No game data: each stand-in of a game
// function does with the points what the function does with them.
#include "motorstorm/hud_place.h"
#include "motorstorm/pause_settings.h"
#include "motorstorm/trial_brushes.h"
#include "ppu_recomp.h"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <vector>

void motorstorm_sys_aspect_ratio(ppu_context*);
void motorstorm_prim2d_point(ppu_context*);
void motorstorm_prim2d_rect(ppu_context*);
void motorstorm_prim2d_scissor(ppu_context*);
void motorstorm_prim2d_corners(ppu_context*);
void motorstorm_scene_object(ppu_context*);
void motorstorm_scene_text(ppu_context*);
void motorstorm_hud_parts(ppu_context*);
void motorstorm_hud_text(ppu_context*);
void motorstorm_hud_lines(ppu_context*);
void motorstorm_trial_lists(ppu_context*);
void motorstorm_mode_bar(ppu_context*);

extern "C" thread_local void (*g_trampoline_fn)(void*);
thread_local void (*g_trampoline_fn)(void*) = nullptr;
extern "C" PPU_THREAD_LOCAL ppu_context* g_active_ctx;
PPU_THREAD_LOCAL ppu_context* g_active_ctx = nullptr;
static std::vector<std::uint8_t> memory(0x10200000);
extern "C" std::uint8_t* vm_base;
std::uint8_t* vm_base = memory.data();
static float host_aspect;   // what the renderer says
extern "C" float rsx_d3d12_picture_aspect(void) { return host_aspect; }

namespace {
enum : std::uint32_t { MANAGER_AT = 0x10138D50, MANAGER = 0x4000, INTERFACE = 0x5000, MUD = 0x6000, A = 0x7000, B = 0x7010, STACK = 0x90000 };
int bad;
#define CHECK(x) do { if (!(x)) { std::fprintf(stderr, "FAIL line %d at %g: %s\n", __LINE__, double(host_aspect), #x); ++bad; } } while (0)
bool near(double a, double b) { return std::fabs(a - b) < 2e-6; }

void put(std::uint32_t a, std::uint32_t v) { for (int i = 0; i < 4; ++i) memory[a + i] = std::uint8_t(v >> (24 - 8 * i)); }
std::uint32_t get(std::uint32_t a) { return std::uint32_t(memory[a]) << 24 | std::uint32_t(memory[a + 1]) << 16 | std::uint32_t(memory[a + 2]) << 8 | memory[a + 3]; }
void putf(std::uint32_t a, float v) { std::uint32_t w; std::memcpy(&w, &v, 4); put(a, w); }
float getf(std::uint32_t a) { const std::uint32_t w = get(a); float v; std::memcpy(&v, &w, 4); return v; }
void put4(std::uint32_t a, float x, float y, float z = 0, float w = 1) { putf(a, x); putf(a + 4, y); putf(a + 8, z); putf(a + 12, w); }

float tv = 16.0f / 9.0f;              // what the game reads from the console
struct Box { float x0, y0, x1, y1; } box;
float window[4], corner[4];
int points, rects;

ppu_context context(std::uint32_t object, std::uint32_t first = 0, std::uint32_t second = 0) {
    ppu_context c{};
    c.gpr[1] = STACK;
    c.gpr[3] = object;
    c.gpr[4] = first;
    c.gpr[5] = second;
    return c;
}
void rect_end(void* p) {              // the last part of DrawRect comes by way of a tail call
    ppu_context c = *static_cast<ppu_context*>(p);
    c.gpr[4] = std::uint32_t(c.gpr[1]) - 0x20;
    motorstorm_prim2d_point(&c);
    box = {getf(std::uint32_t(c.gpr[1]) - 0x40), getf(std::uint32_t(c.gpr[1]) - 0x3C), getf(std::uint32_t(c.gpr[1]) - 0x20), getf(std::uint32_t(c.gpr[1]) - 0x1C)};
}
void corners_end(void* p) {
    const ppu_context* c = static_cast<ppu_context*>(p);
    for (int i = 0; i < 4; ++i) corner[i] = getf(std::uint32_t(c->gpr[4 + i]));
}

float point(std::uint32_t prim, float x, float y = 90) {
    put4(A, x, y, 0.25f, 0.5f);
    ppu_context c = context(prim, A);
    motorstorm_prim2d_point(&c);
    CHECK(near(getf(A + 4), y / 360.0 - 1) && getf(A + 8) == 0.25f && getf(A + 12) == 0.5f);
    return getf(A);
}
Box rect(std::uint32_t prim, float x0, float x1) {
    put4(A, x0, 10);
    put4(B, x1, 20);
    ppu_context c = context(prim, A, B);
    motorstorm_prim2d_rect(&c);
    CHECK(!g_trampoline_fn && getf(A) == x0 && getf(B) == x1);
    return box;
}
void scissor(std::uint32_t prim, float x, float y, float w, float h) {
    ppu_context c = context(prim);
    c.fpr[1] = x; c.fpr[2] = y; c.fpr[3] = w; c.fpr[4] = h;
    motorstorm_prim2d_scissor(&c);
}
}  // namespace

// The functions of the game.
void game_original_sys_aspect_ratio(ppu_context* c) { c->fpr[1] = tv; }
void game_original_prim2d_point(ppu_context* c) {
    const std::uint32_t prim = std::uint32_t(c->gpr[3]), p = std::uint32_t(c->gpr[4]);
    ++points;
    putf(p, (getf(p) * getf(prim + 0x44) - 0.5f) * 2);
    putf(p + 4, (getf(p + 4) * getf(prim + 0x48) - 0.5f) * 2);
    c->gpr[3] = c->gpr[4] = 0xDEAD;
}
void game_original_prim2d_rect(ppu_context* c) {
    const std::uint32_t prim = std::uint32_t(c->gpr[3]), a = std::uint32_t(c->gpr[4]), b = std::uint32_t(c->gpr[5]), sp = std::uint32_t(c->gpr[1]);
    ++rects;
    put4(sp - 0x40, getf(a), getf(a + 4));
    put4(sp - 0x20, getf(b) + 1, getf(b + 4) + 1);   // the last pixel is a part of the box
    c->gpr[4] = sp - 0x40;
    motorstorm_prim2d_point(c);                      // calls inside the game reach the module too
    c->gpr[3] = prim;
    g_trampoline_fn = rect_end;
}
void game_original_prim2d_scissor(ppu_context* c) { for (int i = 0; i < 4; ++i) window[i] = float(c->fpr[1 + i]); }
void game_original_prim2d_corners(ppu_context*) { g_trampoline_fn = corners_end; }

// The scenes. The renderer of this game counts how often each column of its picture is drawn. Its target may lie on its
// side. It gets a copy of the matrix of an object before the object draws itself, and it keeps the product of the
// matrices until somebody marks it as old, for itself and for the technique that is bound.
namespace {
enum : std::uint32_t { CAMERA_AT = 0x10138E20, CAMERA = 0x20000, OBJECT = 0x21000, MESH = 0x21800, BOX = 0x21900, TECHNIQUE = 0x21A00,
                       EXECUTOR = 0x22000, SYSTEM = 0x22100, VIEW = 0x23000, TARGET = 0x23800, FONT = 0x24000, GLYPHS = 0x25000, WORLD = 0x28000 };
constexpr int WIDE = 1280, HIGH = 720;
constexpr double HALF_PAGE = 0.28755432574197687 * 16 / 9;   // at a distance of 1
struct Piece { double from, to; };           // of the object, on its x axis; y is from -0.5 to 0.5, z is 0
std::vector<Piece> pieces;
int times[WIDE], objects, texts, views;
float text_place;                            // the x of the last text that was drawn
bool depth_writes;                           // a view switches them on, a technique that is bound anew switches them off
double look[WIDE], end_of_page;              // the place of the object that a column shows; the one at the edge of the page
struct State { std::uint32_t first, count; double matrix[4][4]; } now;   // the columns, and the view with its projection
bool leaves;                                 // the game jumps out of the drawing of an object
double kept[4][4];                           // the product with the matrix of the object

double number(std::uint32_t matrix, int row, int column) { return getf(matrix + 16 * row + 4 * column); }
void set_view() {
    depth_writes = true;
    const std::uint32_t target = get(VIEW + 8);
    const bool turned = memory[target + 0x68] != 0;
    now.first = get(VIEW + (turned ? 0x20 : 0x1C));
    now.count = get(VIEW + (turned ? 0x28 : 0x24));
    CHECK(get(VIEW + (turned ? 0x1C : 0x20)) == 0 && get(VIEW + (turned ? 0x24 : 0x28)) == HIGH);
    CHECK(now.count > 0 && now.count <= WIDE && now.first <= WIDE - now.count);
    if (now.count > WIDE) now.count = 0;
    for (int i = 0; i < 4; ++i) {
        double seen[4];                      // the camera looks along -z and does not turn
        for (int j = 0; j < 4; ++j)
            seen[j] = i < 3 ? number(VIEW + 0xF0, i, j)
                            : number(VIEW + 0xF0, 3, j) - getf(CAMERA + 0x850) * number(VIEW + 0xF0, 0, j) - getf(CAMERA + 0x854) * number(VIEW + 0xF0, 1, j)
                              - getf(CAMERA + 0x858) * number(VIEW + 0xF0, 2, j);
        now.matrix[i][0] = turned ? seen[1] : seen[0];
        now.matrix[i][1] = turned ? -seen[0] : seen[1];
        now.matrix[i][2] = seen[2];
        now.matrix[i][3] = seen[3];
    }
}
void view_end(void*) { set_view(); }
void place(std::uint32_t matrix, float scale, float x, float y, float z, bool upright = false) {
    for (int i = 0; i < 16; ++i) putf(matrix + 4 * i, 0);
    putf(matrix + (upright ? 4 : 0), scale);
    putf(matrix + (upright ? 16 : 20), upright ? -scale : scale);
    putf(matrix + 40, scale);
    put4(matrix + 48, x, y, z);
}
// An object of these pieces, whose box goes from the first to the last. With textures: 0 is one colour.
void object(std::vector<Piece> list, int textures, float x, float z, float scale = 2) {
    pieces = list;
    place(OBJECT + 0x10, scale, x, 0, z);
    put(OBJECT + 0x70, TECHNIQUE);
    put(OBJECT + 0xD0, MESH);
    put(MESH + 0xB0, BOX);
    put4(BOX + 0x10, float((list.front().from + list.back().to) / 2), 0, 0);
    put4(BOX + 0x20, float((list.back().to - list.front().from) / 2), 0.5f, 0, 0);
    put(TECHNIQUE + 0xD0, 0x7777000);
    put(TECHNIQUE + 0xD4, 0x7777000 + 0x40 * textures);
}
double page(double at, double z) { return at * (15.538 - z) * HALF_PAGE; }   // a place on the page, in the scene
// Draws the object. How often each column was drawn is in times.
ppu_context show() {
    std::memset(times, 0, sizeof times);
    objects = views = 0;
    set_view();                              // the game sets the view for the list and the matrix for each object
    put(SYSTEM + 0x24, 0);
    std::copy_n(memory.begin() + OBJECT + 0x10, 0x40, memory.begin() + SYSTEM + 0x30);
    for (int i = 0; i < 3; ++i) memory[SYSTEM + 0x19 + i] = 1;
    const State before = now;
    const std::vector<std::uint8_t> view(memory.begin() + VIEW, memory.begin() + VIEW + 0x200);
    ppu_context c = context(OBJECT, EXECUTOR);
    c.lr = 0x778E78;
    g_active_ctx = &c;
    motorstorm_scene_object(&c);
    if (g_trampoline_fn) { const auto next = g_trampoline_fn; g_trampoline_fn = nullptr; next(&c); }   // the caller completes it
    CHECK(g_active_ctx == &c && !(depth_writes && get(SYSTEM + 0x24)));   // the next object finds no technique that is bound already
    CHECK(!g_trampoline_fn && std::equal(view.begin(), view.end(), memory.begin() + VIEW));
    CHECK(std::equal(memory.begin() + OBJECT + 0x10, memory.begin() + OBJECT + 0x50, memory.begin() + SYSTEM + 0x30));   // the copy is as before
    CHECK(!std::memcmp(&before, &now, sizeof now) && c.gpr[1] == STACK && c.lr == 0x778E78);
    return c;
}
// Each column once where the object has a piece at this place of the page, else never. Close to an edge anything goes.
void drawn(double k, bool out, const std::vector<Piece>& want) {
    int bad_columns = 0;
    for (int i = 0; i < WIDE; ++i) {
        const double at = ((i + 0.5) * 2 / WIDE - 1) / k;
        bool in = false, close = false;
        for (const Piece& p : want) {
            in |= at >= p.from && at <= p.to;
            close |= std::fabs(at - p.from) < 2e-3 || std::fabs(at - p.to) < 2e-3;
        }
        if (out && std::fabs(at) >= 0.95) { in = true; close = false; }
        if (!close && times[i] != (in ? 1 : 0)) ++bad_columns;
        const double seen = look[i] / end_of_page * (at < 0 ? -1 : 1);   // beside the page: the last tenth of the bar, from the inside to the outside
        if (out && std::fabs(at) > 1.002 && (seen < 0.9 || seen > 1 || (i > 0 && look[i] < look[i - 1]))) ++bad_columns;
    }
    CHECK(bad_columns == 0);
}
// A text of three glyphs behind others. True when it is drawn.
bool text(float left, float right, float scale, bool scene = true, int glyphs = 3) {
    const std::uint32_t before = GLYPHS + 2 * 0x50, end = before + std::uint32_t(glyphs) * 0x50;
    for (int i = 0; i < 3; ++i) {
        const float a = left + (right - left) * float(i) / 3, b = left + (right - left) * float(i + 1) / 3;
        const float corner[4][2] = {{a, 5}, {a, -7}, {b, -7}, {b, 5}};
        for (int j = 0; j < 4; ++j) {
            const std::uint32_t at = before + 0x50u * i + 0x14u * j;
            putf(at, corner[j][0]); putf(at + 4, corner[j][1]); putf(at + 8, 9000); putf(at + 12, -9000); put(at + 16, 0xFFFFFFFF);
        }
    }
    put(FONT + 0x6C, end);
    texts = 0;
    ppu_context c = context(FONT, FONT + (scene ? 0x88 : 0x78), std::uint32_t(glyphs));
    c.gpr[8] = WORLD;
    c.fpr[1] = scale;
    motorstorm_scene_text(&c);
    if (g_trampoline_fn) { const auto next = g_trampoline_fn; g_trampoline_fn = nullptr; next(&c); }   // the caller completes it
    CHECK(texts <= 1 && get(FONT + 0x6C) == (texts ? end : before));   // the next text begins where a missing one did
    return texts == 1;
}
void scenes(float aspect, double k, bool turned) {
    const bool wide = k < 1;
    const double cot = 1 / 0.28755432574197687, shape = wide ? aspect : 16.0 / 9;   // in a narrower picture the menus stay 16:9 between bars
    put(CAMERA_AT, CAMERA);
    put4(CAMERA + 0x850, 0.25f, 0.5f, 15.538f);
    put(EXECUTOR + 8, SYSTEM);
    put(SYSTEM + 0x10, VIEW);
    put(VIEW + 4, SYSTEM);
    put(VIEW + 8, TARGET);
    memory[TARGET + 0x68] = turned;
    put(VIEW + 0x1C, 0); put(VIEW + 0x20, 0);
    put(VIEW + (turned ? 0x28 : 0x24), WIDE); put(VIEW + (turned ? 0x24 : 0x28), HIGH);
    for (int i = 0; i < 16; ++i) putf(VIEW + 0xF0 + 4 * i, 0);
    putf(VIEW + 0xF0, float(cot / shape)); putf(VIEW + 0xF0 + 20, float(cot)); putf(VIEW + 0xF0 + 40, -1.002f); putf(VIEW + 0xF0 + 44, -1); putf(VIEW + 0xF0 + 56, -2.002f);
    const auto at = [&](double from, double to, double z) { end_of_page = page(1, z) / 2; return Piece{page(from, z) / 2, page(to, z) / 2}; };
    // Nobody may look behind an empty pointer.
    put4(0x850, 0.25f, 0.5f, 15.538f);
    put(0xB0, BOX);
    // A bar, and one with a hole for the logo: to the edges of the picture, and the hole stays where it is.
    object({at(-1.007, 1.007, -0.5)}, 0, 0.25f, -0.5f);
    show();
    drawn(k, wide, {{-1.007, 1.007}});
    CHECK(objects == (wide ? 3 : 1) && views == (wide ? 4 : 0));
    object({at(-1.019, -0.51, 0.15), at(0.5, 1.007, 0.15)}, 0, 0.25f, 0.15f);
    show();
    drawn(k, wide, {{-1.019, -0.51}, {0.5, 1.007}});
    for (int i = 0; i < 3; ++i) CHECK(memory[SYSTEM + 0x19 + i] == (wide ? 1 : 0));   // the next draw makes the products again
    // The same with a texture (the logo), and one colour over a part of the page only: as they are.
    object({at(-1.097, 1.088, 0.5)}, 1, 0.25f, 0.5f);
    show();
    drawn(k, false, {{-1.097, 1.088}});
    CHECK(objects == 1 && views == 0);
    object({at(-0.825, 0.825, 0)}, 0, 0.25f, 0);
    show();
    drawn(k, false, {{-0.825, 0.825}});
    object({at(-2.9, 0.4, 0)}, 0, 0.25f, 0);
    show();
    drawn(k, false, {{-2.9, 0.4}});
    object({at(-0.9, 1.5, 0)}, 0, 0.25f, 0);
    show();
    drawn(k, false, {{-0.9, 1.5}});
    // Beside the page: not drawn in a wider picture. Over its edge: whole.
    for (const Piece& p : {Piece{-1.41, -1.13}, Piece{-1.245, -1.002}, Piece{1.003, 1.156}, Piece{1.32, 1.70}}) {
        object({at(p.from, p.to, -1)}, 1, 0.25f, -1);
        show();
        CHECK(objects == (wide ? 0 : 1) && views == 0);
    }
    for (const Piece& p : {Piece{-1.41, -0.99}, Piece{0.99, 1.70}, Piece{-0.2, 0.3}}) {
        object({at(p.from, p.to, -1)}, 1, 0.25f, -1);
        show();
        drawn(k, false, {p});
        CHECK(objects == 1);
    }
    // Turned away from the camera: its far end is beside the page, its near end is not.
    object({{-1, 1}}, 1, 9.75f, 0);
    putf(OBJECT + 0x10, 1); putf(OBJECT + 0x18, 5);
    show();
    CHECK(objects == 1);
    object({{-1, 1}}, 1, 12.0f, 0);
    putf(OBJECT + 0x10, 1); putf(OBJECT + 0x18, 5);
    show();
    CHECK(objects == (wide ? 0 : 1));
    // Behind the camera, in part or as a whole; without a box; before the game has its camera: as the game does it.
    for (const float z : {15.4f, 17.0f}) {
        object({{-1, 1}}, 1, 40, z);
        putf(OBJECT + 0x18, 0.5f);
        show();
        CHECK(objects == 1);
    }
    for (const std::uint32_t link : {std::uint32_t(OBJECT + 0xD0), std::uint32_t(MESH + 0xB0), std::uint32_t(CAMERA_AT)}) {
        object({at(1.32, 1.70, 0)}, 1, 0.25f, 0);
        const std::uint32_t held = get(link);
        put(link, 0);
        show();
        CHECK(objects == 1);
        put(link, held);
    }
    object({at(-1.007, 1.007, 0)}, 0, 0.25f, 0);
    put(OBJECT + 0x70, 0);
    show();
    CHECK(objects == 1 && views == 0);
    if (wide) {                              // out of a part of a bar: the view of the game is as before, and nothing of the game runs on the way out
        object({at(-1.007, 1.007, 0)}, 0, 0.25f, 0);
        const std::vector<std::uint8_t> view(memory.begin() + VIEW, memory.begin() + VIEW + 0x200);
        ppu_context c = context(OBJECT, EXECUTOR);
        bool out = false;
        views = 0;
        leaves = true;
        try { motorstorm_scene_object(&c); } catch (int) { out = true; }
        leaves = false;
        CHECK(out && views == 1 && std::equal(view.begin(), view.end(), memory.begin() + VIEW));
    }
    // Texts: their glyphs count in pixels, a scale makes places in the scene out of them.
    const float edge = float(page(1, -2));
    place(WORLD, 1, 0.25f, 0.5f, -2);
    CHECK(text(-40, 40, 0.01f) && text(edge * 100 - 3, edge * 100 + 90, 0.01f) && text(-edge * 100 - 90, -edge * 100 + 3, 0.01f));
    CHECK(text(edge * 100 + 3, edge * 100 + 90, 0.01f) == !wide && text(-edge * 100 - 90, -edge * 100 - 3, 0.01f) == !wide);
    CHECK(text(edge * 100 + 3, edge * 100 + 90, 0.01f, false) && text(edge * 100 + 3, edge * 100 + 90, 0.01f, true, 0));   // of another technique; empty
    place(WORLD, 1, 0.25f + edge, 0.5f, -2);
    CHECK(text(0.5f, 30, 0.01f) == !wide && text(-30, -0.5f, 0.01f) && text(-0.5f, 30, 0.01f));
    place(WORLD, 1, 0.25f + edge + 0.2f, 0.5f, -2, true);   // written upwards: it is only as wide as a line
    CHECK(text(-900, 900, 0.01f) == !wide);
    place(WORLD, 1, 0.25f + edge + 0.04f, 0.5f, -2, true);
    CHECK(text(-900, 900, 0.01f));
    place(WORLD, 1, 0.25f + edge + 0.06f, 0.5f, -2, true);   // 0.05 to the left and 0.07 to the right of its line
    CHECK(text(-900, 900, 0.01f) == !wide);
}

// The HUD of a race: a list of parts, each a picture or a text of its scene, each in a group.
enum : std::uint32_t { HUD_AT = 0x10138D98, HUD = 0x30000, HUD_SCENE = 0x31000, OTHER_SCENE = 0x31400, LIST = 0x31800, RESOURCE = 0x32000,
                       TEXTS = 0x33000, ENTITIES = 0x34000, LONG_STRING = 0x36000, ELSEWHERE = 0x37000 };
struct Part { std::uint32_t kind, group; int side; };
const std::vector<Part> parts = {
    {1, 0x100000, -1}, {1, 0x20, 1}, {1, 0x80, 0}, {1, 0, 0}, {1, 0x2, 1}, {1, 0x4, 1}, {1, 0x10, 0}, {1, 0x8, -1}, {1, 0x80000, 0}, {1, 0x200000, 1},
    {2, 0x2, 0}, {2, 0x8, 0},                 // the third kind are the movements
    {0, 0x20000, 0}, {0, 0x8, -1}, {0, 0x1, 0}, {0, 0x100000, -1}, {0, 0, 0}, {0, 0x4, 1}, {0, 0x2, 1}, {0, 0x10, 0}, {0, 0x20, 1}};
int text_of(std::size_t part) { return int(part * 3 % 10); }   // the entities of the texts name them in another order
double hud_shift;                            // of the picture against the page, for the right side; 0 when the HUD stays in the middle
int lines;
bool hud_leaves, text_leaves;
int pushes;                                  // texts since a line of the HUD began
double left_at;                              // where the picture was that a jump left
std::size_t jump_from;
void (*jump_way)(ppu_context*);               // the text jump_from of the HUD is drawn with this one, and jumps out
std::string pictures_shown;                  // while the game collects its HUD, 1 for each picture that is shown
std::uint32_t string_of(int text) {
    const std::uint32_t at = TEXTS + 0x70u * std::uint32_t(text);
    const bool is_long = text % 2 != 0;
    put(at + 0x1C, is_long ? 31 : 15);
    put(at + 8, is_long ? LONG_STRING + 0x40u * std::uint32_t(text) : 0x30303A30);
    return is_long ? LONG_STRING + 0x40u * std::uint32_t(text) : at + 8;
}
void hud(double k, bool edges) {
    const bool wide = k < 1;
    hud_place::choose(edges ? "edges" : "middle");
    hud_shift = wide && edges ? 1 / k - 1 : 0;
    put(HUD_AT, HUD);
    put(HUD, HUD_SCENE);
    put(HUD + 0x664, ENTITIES);
    put(HUD + 0x668, ENTITIES + 0x94u * std::uint32_t(parts.size()));
    put(HUD_SCENE + 0x30, LIST);
    put(HUD_SCENE + 0x34, LIST + 4 * 9);
    put(HUD_SCENE + 0x4C, RESOURCE);
    put(RESOURCE + 0x6C, TEXTS);
    put(0, HUD_SCENE);                       // nobody may look behind an empty pointer
    int picture = 0;
    for (std::size_t i = 0; i < parts.size(); ++i) {
        const std::uint32_t entity = ENTITIES + 0x94u * std::uint32_t(i);
        put(entity + 0x40, parts[i].group);
        put(entity + 0x44, parts[i].kind);
        put(entity + 0x84, std::uint32_t(text_of(parts[i].kind == 1 ? i : 2)));
    }
    const auto at = [](double from, double to, double z) { return Piece{page(from, z) / 2, page(to, z) / 2}; };
    const auto collect = [] { ppu_context c = context(HUD); c.gpr[1] = STACK; motorstorm_hud_parts(&c); CHECK(!g_trampoline_fn); };
    for (const Part& part : parts) {
        if (part.kind) continue;
        for (int i = 0; i < 9; ++i) put(LIST + 4 * std::uint32_t(i), i == picture ? std::uint32_t(OBJECT) : ELSEWHERE + 0x100u * std::uint32_t(i));
        lines = 0;
        collect();
        CHECK(lines == 10);
        const double move = part.side * hud_shift;
        memory[TECHNIQUE + 0x29] = memory[0x29] = 0;
        object({at(0.52, 1.28, -1)}, 1, 0.25f, -1);   // the last part of it is cut off by the edge, on the page and at the edge
        show();
        drawn(k, false, {{0.52 + move, 1.28 + move}});
        CHECK(objects == 1 && views == 0 && getf(OBJECT + 0x40) == 0.25f);
        if (move != 0) {                     // both products are old again: the next thing must not take the place of this one
            CHECK(memory[SYSTEM + 0x19] == 1 && memory[SYSTEM + 0x1A] == 1 && memory[SYSTEM + 0x1B] == 1);
            CHECK(memory[TECHNIQUE + 0x29] == 1);
        }
        put(OBJECT + 0x70, 0);               // without a technique
        show();
        drawn(k, false, {{0.52 + move, 1.28 + move}});
        CHECK(memory[0x29] == 0);
        object({at(-0.8, -0.3, 2)}, 0, 0.25f, 2);
        show();
        drawn(k, false, {{-0.8 + move, -0.3 + move}});
        object({at(1.1, 1.3, -1)}, 1, 0.25f, -1);     // it waits beside the page
        show();
        CHECK(objects == (wide ? 0 : 1));
        object({at(0.52, 0.9, -1)}, 1, 0.25f, -1);
        // The game threw its HUD away, or took another scene: this object is not a part of it any more.
        for (const std::uint32_t link : {std::uint32_t(HUD_AT), std::uint32_t(HUD), std::uint32_t(LIST + 4 * std::uint32_t(picture))}) {
            const std::uint32_t held = get(link);
            put(link, link == HUD ? std::uint32_t(OTHER_SCENE) : 0);
            show();
            drawn(k, false, {{0.52, 0.9}});
            put(link, held);
        }
        // Its scene has fewer pictures than the list of the HUD names.
        put(HUD_SCENE + 0x34, LIST + 4 * std::uint32_t(picture));
        lines = -1;
        collect();
        show();
        drawn(k, false, {{0.52, 0.9}});
        put(HUD_SCENE + 0x34, LIST + 4 * 9);
        // A HUD without a scene, or whose scene has no texts yet.
        put(0x4C, RESOURCE);
        put(0x34, 4 * 9);
        put(0x6C, TEXTS);
        for (const std::uint32_t link : {std::uint32_t(HUD), std::uint32_t(HUD_SCENE + 0x4C)}) {
            const std::uint32_t held = get(link), low = get(4 * std::uint32_t(picture));
            put(link, 0);
            put(4 * std::uint32_t(picture), OBJECT);
            collect();
            show();
            drawn(k, false, {{0.52, 0.9}});
            put(4 * std::uint32_t(picture), low);
            put(link, held);
        }
        lines = -1;
        collect();
        ++picture;
    }
    // A jump out of a picture, and out of a text on each way: the matrix has the words of the game again.
    for (std::size_t i = 0, number = 0; i < parts.size(); ++i) {
        if (parts[i].kind) continue;
        for (int j = 0; j < 9; ++j) put(LIST + 4 * std::uint32_t(j), j == int(number) ? std::uint32_t(OBJECT) : ELSEWHERE + 0x100u * std::uint32_t(j));
        ++number;
        lines = -1;
        collect();
        object({at(0.52, 0.9, -1)}, 1, 0.25f, -1);
        std::copy_n(memory.begin() + OBJECT + 0x10, 0x40, memory.begin() + SYSTEM + 0x30);
        std::vector<std::uint8_t> before(&memory[SYSTEM + 0x30], &memory[SYSTEM + 0x70]);
        bool left = false;
        leaves = true;
        ppu_context c = context(OBJECT, EXECUTOR);
        try { motorstorm_scene_object(&c); } catch (int) { left = true; }
        leaves = false;
        CHECK(left && std::fabs(left_at - (0.25f + parts[i].side * page(hud_shift, -1))) < 2e-5);
        CHECK(!std::memcmp(before.data(), &memory[SYSTEM + 0x30], before.size()));
    }
    for (std::size_t i = 0; i < parts.size(); ++i)
        for (const auto way : {motorstorm_hud_text, motorstorm_hud_lines}) {
            if (parts[i].kind != 1) continue;
            bool left = false;
            text_leaves = true;
            jump_from = i;
            jump_way = way;
            ppu_context c = context(HUD);
            try { motorstorm_hud_parts(&c); } catch (int) { left = true; }
            text_leaves = false;
            jump_way = nullptr;
            CHECK(left && std::fabs(text_place - (0.5f + parts[i].side * page(hud_shift, -1))) < 2e-5 && getf(WORLD + 0x30) == 0.5f);
            CHECK(text(-40, 40, 0.01f) && text_place == 0.5f);   // the next text is no part of the HUD
        }
    // One that ends with a jump.
    hud_leaves = true;
    bool out = false;
    ppu_context c = context(HUD);
    try { motorstorm_hud_parts(&c); } catch (int) { out = true; }
    hud_leaves = false;
    CHECK(out);
    // The same string in a menu later: it is a text like any other.
    place(WORLD, 1, 0.25f, 0.5f, -2);
    c = context(FONT, string_of(text_of(0)));
    lines = -1;
    motorstorm_hud_text(&c);
    CHECK(!g_trampoline_fn && text_place == 0.25f);
    CHECK(text(-40, 40, 0.01f) && text_place == 0.25f);
    put(HUD_AT, 0);                          // the race is over
    put(0, 0);
}
}  // namespace

void func_0079F320(ppu_context* c) {
    CHECK(c->gpr[3] == SYSTEM && get(std::uint32_t(c->gpr[4])) == VIEW && c->gpr[1] < STACK && c->gpr[1] % 16 == 0 && get(std::uint32_t(c->gpr[1]) + 4) == STACK);
    ++views;
    g_active_ctx = c;
    c->gpr[1] = c->gpr[3] = c->gpr[4] = c->lr = 0xDEAD;
    g_trampoline_fn = view_end;              // the last part of it comes by way of a tail call
}
void func_007BC87C(ppu_context* c) {
    CHECK(c->gpr[3] && c->gpr[3] == get(SYSTEM + 0x24) && c->gpr[1] < STACK && c->gpr[1] % 16 == 0 && get(std::uint32_t(c->gpr[1]) + 4) == STACK);
    g_active_ctx = c;
    c->gpr[1] = c->gpr[3] = c->gpr[4] = c->lr = 0xDEAD;
}
static void object_end(void*);
void game_original_scene_object(ppu_context* c) {
    CHECK(c->gpr[1] == STACK && c->gpr[3] == OBJECT && c->gpr[4] == EXECUTOR);
    ++objects;
    if (leaves) {
        left_at = getf(SYSTEM + 0x60);
        throw 1;
    }
    g_trampoline_fn = object_end;            // the last part of it reads the matrices
}
std::vector<double> heights;                 // of each object that was drawn
void object_end(void* context) {
    heights.push_back(number(SYSTEM + 0x30, 3, 1));
    ppu_context* const c = static_cast<ppu_context*>(context);
    g_active_ctx = c;
    if (const std::uint32_t technique = get(OBJECT + 0x70)) {
        if (get(SYSTEM + 0x24) != technique) depth_writes = false;
        put(SYSTEM + 0x24, technique);
        CHECK(!depth_writes);
    }
    if (memory[SYSTEM + 0x1B])
        for (int i = 0; i < 4; ++i)
            for (int j = 0; j < 4; ++j) {
                kept[i][j] = 0;
                for (int l = 0; l < 4; ++l) kept[i][j] += number(SYSTEM + 0x30, i, l) * now.matrix[l][j];
            }
    for (int i = 0; i < 3; ++i) memory[SYSTEM + 0x19 + i] = 0;
    if (const std::uint32_t technique = get(SYSTEM + 0x24)) memory[technique + 0x29] = 0;
    for (const Piece& p : pieces) {
        double end[2];
        for (int i = 0; i < 2; ++i) {
            const double x = i ? p.to : p.from, w = x * kept[0][3] + kept[3][3];
            end[i] = (memory[TARGET + 0x68] ? -(x * kept[0][1] + kept[3][1]) : x * kept[0][0] + kept[3][0]) / w;
        }
        for (std::uint32_t i = 0; i < now.count; ++i) {
            const double at = (i + 0.5) * 2 / now.count - 1;
            if (!(at >= end[0] && at < end[1] && now.first + i < WIDE)) continue;
            ++times[now.first + i];
            look[now.first + i] = p.from + (at - end[0]) / (end[1] - end[0]) * (p.to - p.from);
        }
    }
    c->gpr[3] = c->gpr[4] = 0xDEAD;
}
void game_original_scene_text(ppu_context* c) {
    CHECK(c->gpr[1] == STACK && c->gpr[3] == FONT && c->gpr[8] == WORLD);
    ++texts;
    ++pushes;
    if (text_leaves) {
        text_place = getf(WORLD + 0x30);
        throw 1;
    }
    g_trampoline_fn = [](void*) { text_place = getf(WORLD + 0x30); };   // the last part of it reads the matrix
}
// Draws all texts of its scene, with a matrix of its own for each.
void game_original_hud_parts(ppu_context* c) {
    CHECK(c->gpr[1] == STACK && c->gpr[3] == HUD);
    g_trampoline_fn = [](void*) {
        if (jump_way) {
            place(WORLD, 1, 0.5f, 0.5f, -1);
            ppu_context line = context(FONT, string_of(text_of(jump_from)));
            jump_way(&line);
        }
        for (std::size_t i = 0; i < parts.size() && lines >= 0; ++i) {
            if (parts[i].kind != 1) continue;
            const float z = i % 2 ? -1.0f : 1.5f, x = float(i) * 0.1f;
            place(WORLD, 1, x, 0.5f, z);
            ppu_context line = context(FONT, string_of(text_of(i)));
            pushes = 0;
            const bool several = i % 3 == 1;          // the left ones and the right ones come on both ways
            (several ? motorstorm_hud_lines : motorstorm_hud_text)(&line);
            CHECK(pushes == (several ? 2 : 1));
            CHECK(!g_trampoline_fn && std::fabs(text_place - (x + parts[i].side * page(hud_shift, z))) < 2e-5 && getf(WORLD + 0x30) == x);
            ++lines;
        }
        place(WORLD, 1, 1, 0.5f, 0);
        CHECK(text(-40, 40, 0.01f) && text_place == 1);   // a text that comes without a line of the HUD
        pictures_shown.clear();
        for (std::size_t i = 0; i < parts.size(); ++i) if (!parts[i].kind) pictures_shown += char('0' + memory[ENTITIES + 0x94u * std::uint32_t(i) + 0xC]);
        if (hud_leaves) throw 1;
    };
}
void game_original_hud_text(ppu_context* c) {
    CHECK(c->gpr[3] == FONT);
    g_trampoline_fn = [](void*) { CHECK(text(-40, 40, 0.01f)); };
}
void game_original_hud_lines(ppu_context* c) {
    CHECK(c->gpr[3] == FONT);
    CHECK(text(-40, 40, 0.01f));
    g_trampoline_fn = [](void*) { CHECK(text(-40, 40, 0.01f)); };
}

// The Time Trial: a list in each half, and the bar of the track between them.
namespace {
double list_part, list_out;                  // of the picture; how far a list stands beside the page
bool trial_leaves, in_picture = true;
constexpr std::uint32_t GUI = 0x39000, INFO = 0x39100, GLOBALS = 0x39200, ALPHA = GUI + 0x1C;
void two_lists() {
    for (const float x : {40.0f, 300.0f, 800.0f, 1270.0f})
        CHECK(near(point(INTERFACE, x), (x / 640 - 1) * list_part + (x < 640 ? -list_out : list_out)) && near(point(MUD, x), x / 640 - 1));
    scissor(INTERFACE, 50, 11, 200, 22);
    CHECK(std::fabs(window[0] - (640 - 590 * list_part - 640 * list_out)) < 1e-3 && std::fabs(window[2] - 200 * list_part) < 1e-3);
    scissor(INTERFACE, 700, 11, 400, 22);
    CHECK(std::fabs(window[0] - (640 + 60 * list_part + 640 * list_out)) < 1e-3 && std::fabs(window[2] - 400 * list_part) < 1e-3);
    scissor(INTERFACE, 0, 0, 1280, 720);
    CHECK(window[0] == 0 && window[2] == 1280);
}
void one_bar() {
    for (const float x : {440.0f, 850.0f}) CHECK(near(point(INTERFACE, x), (x / 640 - 1) * list_part));
}
}  // namespace
void game_original_mode_bar(ppu_context*) { g_trampoline_fn = [](void*) { one_bar(); }; }
void game_original_trial_lists(ppu_context*) {
    CHECK(getf(ALPHA) == (in_picture ? 0.5f : 0.0f));
    two_lists();
    ppu_context c = context(0);
    motorstorm_mode_bar(&c);
    CHECK(!g_trampoline_fn);
    if (trial_leaves) throw 1;
    g_trampoline_fn = [](void*) { two_lists(); CHECK(getf(ALPHA) == (in_picture ? 0.5f : 0.0f)); };
}

// The brushes of the regular pause menu, behind the words of the Time Trial.
static pause_settings::Word settings = pause_settings::Word::kAway;
pause_settings::Word pause_settings::word() { return settings; }
namespace {
void brushes() {
    const char* const names[] = {"pause_continue_mud", "pause_continue_highlight", "pause_restart_mud", "pause_restart_highlight", "pause_quit_mud",
                                 "pause_quit_highlight", "pause_tilt_mud", "other_mud", "pause_tilt_highlight"};
    constexpr std::uint32_t LETTERS = 0x38000;
    std::uint32_t picture = 0;
    for (std::size_t i = 0; i < parts.size(); ++i) {
        const std::uint32_t entity = ENTITIES + 0x94u * std::uint32_t(i);
        const std::size_t length = parts[i].kind ? 0 : std::strlen(names[picture]);
        memory[entity + 0xC] = picture == 7;
        put(entity + 0x78, std::uint32_t(length)); put(entity + 0x7C, length > 15 ? 31 : 15);
        if (parts[i].kind) continue;
        const std::uint32_t at = length > 15 ? LETTERS + 0x40 * picture : entity + 0x68;
        if (length > 15) put(entity + 0x68, at);
        std::memcpy(&memory[at], names[picture], length + 1);
        put(LIST + 4 * picture, ELSEWHERE + 0x100 * picture);
        ++picture;
    }
    put(HUD_AT, HUD);
    lines = -1;
    const auto collect = [] { ppu_context c = context(HUD); motorstorm_hud_parts(&c); CHECK(!g_trampoline_fn); return pictures_shown; };
    const auto wanted = [] {
        std::string all;
        for (const auto& one : trial_brushes::brushes) all += std::to_string((one.object - ELSEWHERE) / 0x100) + ":" + std::to_string(one.down) + " ";
        return all;
    };
    const auto menu = [](std::initializer_list<trial_brushes::Line> words) { trial_brushes::begin(); for (const auto& word : words) trial_brushes::add(word.y, word.chosen); trial_brushes::end(); };
    const std::string without = "000000010";
    CHECK(collect() == without && wanted().empty());                  // no pause menu
    menu({{200, false}, {250, true}, {300, false}, {350, false}, {400, true}, {450, true}, {500, true}});   // one word more than there are brushes for
    CHECK(collect() == "100110011" && wanted() == "0:-90 0:10 3:-90 3:110 4:-39 8:-39 ");
    CHECK(collect() == "100110011" && collect() == without && wanted().empty());   // the menu is gone
    for (std::size_t i = 0, n = 0; i < parts.size(); ++i) if (!parts[i].kind) CHECK(memory[ENTITIES + 0x94u * std::uint32_t(i) + 0xC] == (n++ == 7));   // as the game had them
    menu({});
    CHECK(collect() == without && wanted().empty());
    menu({{290, true}});
    memory[ENTITIES + 0x94u * 13 + 0xC] = 1;                         // one that the game shows itself stays
    menu({{290, true}});
    CHECK(collect() == "010000010" && collect() == "010000010" && collect() == "010000010");
    memory[ENTITIES + 0x94u * 13 + 0xC] = 0;
    menu({{290, true}});
    trial_brushes::age = 2;
    // SETTINGS in the regular menu has the brown brush of the second word, wherever the cursor is.
    settings = pause_settings::Word::kThere;
    const std::uint32_t shown = ENTITIES + 0xC;
    std::uint32_t second = 0;
    for (std::size_t i = 0, n = 0; i < parts.size(); ++i) if (!parts[i].kind && n++ == 2) second = shown + 0x94u * std::uint32_t(i);
    const auto at = [&](std::uint32_t cursor) { put(HUD + 0x690, cursor); const std::string pictures = collect(); return pictures + " " + wanted(); };
    CHECK(at(1) == "001000010 2:146 ");                                // the game does not show it behind the word with the cursor
    CHECK(memory[second] == 0);
    memory[second] = 1;                                                // a brush of its own word too
    for (const std::uint32_t cursor : {0u, 2u, 3u, 9u}) CHECK(at(cursor) == "001000010 2:0 2:146 " && memory[second] == 1);
    memory[second] = 0;
    settings = pause_settings::Word::kChosen;                         // yellow, of the first word, and that one has its brown brush
    CHECK(at(0) == "110000010 1:196 ");
    for (std::size_t i = 0, n = 0; i < parts.size(); ++i) if (!parts[i].kind) CHECK(memory[ENTITIES + 0x94u * std::uint32_t(i) + 0xC] == (n++ == 7));
    settings = pause_settings::Word::kAway;
    CHECK(at(0) == without + " ");
    menu({{290, true}});
    put(0, HUD_SCENE); put(0x664, ENTITIES); put(0x668, get(HUD + 0x668));   // nobody may look behind an empty pointer
    for (const std::uint32_t link : {std::uint32_t(HUD_AT), std::uint32_t(HUD)}) {
        const std::uint32_t held = get(link);
        put(link, 0); CHECK(collect() == without && wanted().empty()); put(link, held);
        trial_brushes::end();
    }
    put(0, 0); put(0x664, 0); put(0x668, 0);
    hud_leaves = true;
    bool out = false;
    ppu_context c = context(HUD);
    try { motorstorm_hud_parts(&c); } catch (int) { out = true; }
    hud_leaves = false;
    CHECK(out && pictures_shown == "010000010" && memory[ENTITIES + 0x94u * 13 + 0xC] == 0);
    // The drawing: once for each word, as far down as the word stands below that of the regular menu.
    object({{0.1, 0.2}}, 1, 0, -1);
    trial_brushes::brushes = {{OBJECT, -90}, {ELSEWHERE, 50}, {OBJECT, 10}};
    memory[TECHNIQUE + 0x29] = 0;
    heights.clear();
    show();
    const double line = 2.0 / HIGH * 0.28755433 * (getf(CAMERA + 0x858) + 1);
    CHECK(objects == 2 && heights.size() == 2 && std::fabs(heights[0] - 90 * line) < 1e-5 && std::fabs(heights[1] + 10 * line) < 1e-5);
    for (int i = 0; i < 3; ++i) CHECK(memory[SYSTEM + 0x19 + i] == 1);   // the products with the moved matrix are old
    CHECK(memory[TECHNIQUE + 0x29] == 1);
    leaves = true; out = false;
    std::copy_n(memory.begin() + OBJECT + 0x10, 0x40, memory.begin() + SYSTEM + 0x30);
    c = context(OBJECT, EXECUTOR);
    try { motorstorm_scene_object(&c); } catch (int) { out = true; }
    leaves = false;
    CHECK(out && std::equal(memory.begin() + OBJECT + 0x10, memory.begin() + OBJECT + 0x50, memory.begin() + SYSTEM + 0x30));
    trial_brushes::brushes.clear();
    heights.clear();
    show();
    CHECK(objects == 1 && heights.size() == 1 && heights[0] == 0);
    trial_brushes::age = 2;
    for (std::size_t i = 0; i < parts.size(); ++i) std::memset(&memory[ENTITIES + 0x94u * std::uint32_t(i) + 0xC], 0, 1);
    put(HUD_AT, 0);
}
}  // namespace

int main() {
    put(MANAGER_AT, MANAGER);
    put(MANAGER + 0x18, INTERFACE);
    put(0x18, INTERFACE);                            // nobody may look behind an empty pointer
    for (const std::uint32_t prim : {INTERFACE, MUD}) { putf(prim + 0x44, 1.0f / 1280); putf(prim + 0x48, 1.0f / 720); }
    for (const float aspect : {0.0f, 4.0f / 3.0f, 1.6f, 43.0f / 18.0f, 32.0f / 9.0f}) {   // 0: the picture has the shape of the game
        host_aspect = aspect;
        const bool wide = aspect > 1.8f;
        const double k = wide ? 16.0 / 9.0 / aspect : 1.0;
        // The camera: the shape of the picture, or what the console says.
        for (const float set : {16.0f / 9.0f, 4.0f / 3.0f}) {
            tv = set;
            ppu_context c = context(0);
            motorstorm_sys_aspect_ratio(&c);
            CHECK(float(c.fpr[1]) == (aspect > 0 ? aspect : set));
        }
        // Points of the interface: in the middle of the picture. Points in a texture (the mud) stay.
        CHECK(near(point(INTERFACE, 640), 0) && near(point(INTERFACE, 0), -k) && near(point(INTERFACE, 1280), k) && near(point(INTERFACE, 960), k / 2));
        CHECK(near(point(MUD, 0), -1) && near(point(MUD, 960), 0.5));
        put(MANAGER_AT, 0);
        CHECK(near(point(INTERFACE, 0), -1));        // before the game has its manager
        put(MANAGER_AT, MANAGER);
        // Boxes: one over the whole width stays whole.
        Box b = rect(INTERFACE, 0, 1279);
        CHECK(near(b.x0, -1) && near(b.x1, 1) && near(b.y0, 10 / 360.0 - 1) && near(b.y1, 21 / 360.0 - 1));
        CHECK(near(point(INTERFACE, 0), -k));        // and the next one is a normal one
        b = rect(INTERFACE, -20, 1300);
        CHECK(near(b.x0, -20 / 640.0 - 1) && near(b.x1, 1301 / 640.0 - 1));
        b = rect(INTERFACE, 0, 319);
        CHECK(near(b.x0, -k) && near(b.x1, -k / 2));
        b = rect(INTERFACE, 960, 1279);
        CHECK(near(b.x0, k / 2) && near(b.x1, k));
        b = rect(MUD, 0, 319);
        CHECK(near(b.x0, -1) && near(b.x1, -0.5));
        // The window for the texts: open stays open.
        scissor(INTERFACE, 0, 0, 1280, 720);
        CHECK(window[0] == 0 && window[1] == 0 && window[2] == 1280 && window[3] == 720);
        scissor(INTERFACE, 320, 11, 640, 22);
        CHECK(std::fabs(window[0] - (640 - 320 * k)) < 1e-3 && window[1] == 11 && std::fabs(window[2] - 640 * k) < 1e-3 && window[3] == 22);
        scissor(INTERFACE, 0, 0, 640, 720);
        CHECK(std::fabs(window[0] - (640 - 640 * k)) < 1e-3 && std::fabs(window[2] - 640 * k) < 1e-3);
        scissor(MUD, 320, 11, 640, 22);
        CHECK(window[0] == 320 && window[2] == 640);
        // A video: its corners, and the memory of the caller as before.
        const float x[4] = {1, 1, -1, -1};
        ppu_context c = context(MUD);
        for (int i = 0; i < 4; ++i) { put4(0x7100 + 16 * i, x[i], i & 1 ? 1.0f : -1.0f); c.gpr[4 + i] = 0x7100u + 16 * i; }
        motorstorm_prim2d_corners(&c);
        if (!wide && g_trampoline_fn) { const auto next = g_trampoline_fn; g_trampoline_fn = nullptr; next(&c); }   // the caller completes it
        CHECK(!g_trampoline_fn);
        for (int i = 0; i < 4; ++i) CHECK(near(corner[i], x[i] * k) && getf(0x7100 + 16 * i) == x[i]);
        for (const bool edges : {false, true}) {
            hud_place::choose(edges ? "edges" : "middle");
            scenes(aspect, k, false);
            hud(k, edges);
            const int counted = points;
            list_part = k;
            list_out = edges ? 1 - k : 0;
            hud_place::choose(edges ? "edges" : "middle");
            put(INFO, GUI); putf(ALPHA, 0.5f);
            ppu_context t = context(0, INFO);
            motorstorm_trial_lists(&t);
            CHECK(!g_trampoline_fn);
            // The right stick moves the camera in the pause: the lists are out of the picture.
            const std::uint32_t camera = get(CAMERA_AT);
            CHECK(camera == CAMERA);
            put(0x10138E40, GLOBALS); memory[GLOBALS + 0x6C] = 1; memory[CAMERA + 0x902] = 1; in_picture = false;
            motorstorm_trial_lists(&t);
            CHECK(getf(ALPHA) == 0.5f);
            memory[CAMERA + 0x902] = 0; in_picture = true;
            one_bar();                       // the next thing on the flat layer
            trial_leaves = true;
            bool out = false;
            try { motorstorm_trial_lists(&t); } catch (int) { out = true; }
            trial_leaves = false;
            CHECK(out);
            one_bar();
            points = counted;
            brushes();
            hud(k, edges);                   // the next scenes find what the HUD left behind
            scenes(aspect, k, true);
        }
    }
    CHECK(rects == 25 && points == 5 * (6 + 1 + 1 + 10));
    // The choice at the start: MS_HUD_PLACE, once.
    const auto start = [](const char* value) {
        static char line[64];
        std::snprintf(line, sizeof line, "MS_HUD_PLACE=%s", value);
#ifdef _WIN32
        _putenv(line);
#else
        putenv(line);
#endif
        hud_place::at_edges = -1;
        return hud_place::edges();
    };
    CHECK(start("edges") && !start("middle") && !start("left") && !start(""));
    hud_place::choose("edges");
    CHECK(hud_place::edges());
    hud_place::choose("middle");
    CHECK(!hud_place::edges());
    if (bad) return 1;
    std::puts("picture shape: passed");
    return 0;
}
