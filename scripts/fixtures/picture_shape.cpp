// The flat layer of an authored game for src/motorstorm/picture_shape.cpp. No game data: each stand-in of a game
// function does with the points what the function does with them.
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
// side, and it keeps the product of the matrices until somebody marks it as old.
namespace {
enum : std::uint32_t { CAMERA_AT = 0x10138E20, CAMERA = 0x20000, OBJECT = 0x21000, MESH = 0x21800, BOX = 0x21900, TECHNIQUE = 0x21A00,
                       EXECUTOR = 0x22000, SYSTEM = 0x22100, VIEW = 0x23000, TARGET = 0x23800, FONT = 0x24000, GLYPHS = 0x25000, WORLD = 0x28000 };
constexpr int WIDE = 1280, HIGH = 720;
constexpr double HALF_PAGE = 0.28755432574197687 * 16 / 9;   // at a distance of 1
struct Piece { double from, to; };           // of the object, on its x axis; y is from -0.5 to 0.5, z is 0
std::vector<Piece> pieces;
int times[WIDE], objects, texts, views;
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
    for (int i = 0; i < 3; ++i) memory[SYSTEM + 0x19 + i] = 1;
    const State before = now;
    const std::vector<std::uint8_t> view(memory.begin() + VIEW, memory.begin() + VIEW + 0x200);
    ppu_context c = context(OBJECT, EXECUTOR);
    c.lr = 0x778E78;
    g_active_ctx = &c;
    motorstorm_scene_object(&c);
    CHECK(g_active_ctx == &c && !(depth_writes && get(SYSTEM + 0x24)));   // the next object finds no technique that is bound already
    CHECK(!g_trampoline_fn && std::equal(view.begin(), view.end(), memory.begin() + VIEW));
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
    for (int i = 0; i < 3; ++i) CHECK(memory[SYSTEM + 0x19 + i] == (wide ? 1 : i < 2));   // the next draw makes the product again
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
void game_original_scene_object(ppu_context* c) {
    CHECK(c->gpr[1] == STACK && c->gpr[3] == OBJECT && c->gpr[4] == EXECUTOR);
    ++objects;
    if (leaves) throw 1;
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
                for (int l = 0; l < 4; ++l) kept[i][j] += number(OBJECT + 0x10, i, l) * now.matrix[l][j];
            }
    memory[SYSTEM + 0x1B] = 0;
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
}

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
        scenes(aspect, k, false);
        scenes(aspect, k, true);
    }
    CHECK(rects == 25 && points == 5 * (6 + 1 + 1 + 10));
    if (bad) return 1;
    std::puts("picture shape: passed");
    return 0;
}
