/* The scale of the render targets (rsx_res_scale.h) and the picture in the
 * window (rsx_window_fit.h) in frames of the complete backend: each target is
 * compared pixel by pixel with what the authored geometry gives at the centre
 * of that pixel.
 *
 * Arguments, for the start and again for what the host and the user choose
 * while the title runs:
 *   <picture> <shadow> <window> <shape> <drawn> <shown>
 *   picture, shadow   the text of RSX_RES_SCALE and RSX_SHADOW_SCALE
 *   window            <w>x<h>, its client; "-": the window is not fitted
 *   shape             <w>:<h>, the text of RSX_ASPECT; "-": not chosen yet
 *   drawn             <w>x<h>, wanted: the pixels of a target with the size of the display
 *   shown             <w>x<h>+<x>+<y>, wanted: the picture in the window
 * BENCH_AA=<a>,<b>: RSX_POST_AA for the second group, and then alone for a third round.
 * Without RSX_HEADLESS the program makes a window, but never shows it.
 *
 * The passes stand in the order of a frame of the title. As there, a pass that
 * needs no colour target or no depth buffer of its own names one address for
 * both: the shadow map, the depth passes before and after the scene, the small
 * picture, the height map and the resolve. */
#include <windows.h>
#undef WS_VISIBLE
#define WS_VISIBLE 0L
static BOOL bench_show(HWND window, int how) { (void)window; (void)how; return FALSE; }
#define ShowWindow bench_show
static BOOL bench_placement(HWND window, const WINDOWPLACEMENT* p) { WINDOWPLACEMENT hidden = *p; hidden.showCmd = SW_HIDE; return SetWindowPlacement(window, &hidden); }
#define SetWindowPlacement bench_placement
static HWND g_front;            /* the window that Windows calls the foreground */
static HWND bench_foreground(void) { return g_front; }
#define GetForegroundWindow bench_foreground
static RECT g_screen;           /* the monitor and its work area, when it is not the real one; else empty */
static BOOL bench_monitor(HMONITOR monitor, MONITORINFO* info)
{ if (!GetMonitorInfoA(monitor, info)) return FALSE; if (g_screen.right) info->rcMonitor = info->rcWork = g_screen; return TRUE; }
#define GetMonitorInfoA bench_monitor
#include "rsx_frame_bench.h"

#define DW 320u                 /* the display of the title */
#define DH 180u
#define T_SCENE   0x01480000u   /* 360x320: the picture on its side, two samples a pixel */
#define Z_SCENE   0x00D00000u
#define T_RESOLVE 0x02000000u   /* 180x320: the picture on its side */
#define T_WPOS    0x02400000u   /* 360x320, four floats a pixel */
#define T_SMALL   0x02A00000u   /* 80x45: not a part of the picture */
#define T_DEPTH   0x02A40000u   /* 200x120: reads the depth of the scene */
#define T_ALIAS   0x02A80000u   /* 200x120: reads it as packed colour */
#define T_SHADOW  0x03000000u   /* 512x512 */
#define T_HEIGHT  0x03200000u   /* 1024x1024, one byte a pixel: a height map */
#define T_LIT     0x02C40000u   /* 200x120: reads the shadow map */
#define T_FILL    0x02D00000u   /* 320x180: guest memory, and a draw to a part of it */
#define T_WPOS1   0x02E00000u   /* 200x120, four floats a pixel: the program of T_WPOS */
#define Z_DISPLAY 0x02F00000u   /* the depth buffer of the display */
#define T_SHARED  0x03400000u   /* 512x512: with two depth buffers in a frame */
#define Z_OTHER   0x03500000u
#define T_LARGE   0x03600000u   /* 320x180, and a target of 64x64 with the same depth buffer */
#define Z_BOTH    0x03680000u
#define T_LITTLE  0x036C0000u
#define T_PAIRS   0x03700000u   /* 640x180, two samples a pixel: and with that depth buffer too */

typedef struct { u32 w, h, x, y; } Size;
static Size P;                  /* the pixels of a target with the size of the display */
static Size B = {DW, DH};       /* the same before the host chose P */
static Size W, R;               /* the window, and the picture in it */
static u32 H;                   /* the side of the shadow map */
static u32 g_samples = 2;       /* the pixels of the scene for a pixel of the picture: 1 with RSX_POST_AA=none */
static int g_failed;
#define FAIL(...) do { if (g_failed++ < 12) { fprintf(stderr, "FAIL "); fprintf(stderr, __VA_ARGS__); fputc('\n', stderr); } } while (0)
#define NEAR(a, b, d) (fabs((double)(a) - (double)(b)) <= (d))

/* ---- the authored geometry ---- */
#define SPOKES 40
static V g_spoke[SPOKES * 3], g_shade[3];
/* Only the depth passes draw these two, nearer than the scene: the first hides
 * the scene, the second comes too late for it. A quad behind the wall, drawn
 * after both, never shows. */
#define Z_NEAR 0.05f
static V g_first[3], g_second[3];
static u32 g_first_at, g_second_at, g_behind;
static void triangle(V* t, float ax, float ay, float bx, float by, float cx, float cy, float z)
{
    const float p[3][2] = { {ax, ay}, {bx, by}, {cx, cy} };
    for (int i = 0; i < 3; i++) t[i] = (V){ { p[i][0], p[i][1], z, 1 }, { 1, 1, 0, 1 }, {0} };
}
static const float k_quad[6][2] = { {-1,-1},{1,-1},{1,1},{-1,-1},{1,1},{-1,1} };
static u32 g_wall, g_quad, g_turn, g_white, g_shade_at;
static void build(void)
{
    static V v[6 + SPOKES * 3]; u32 n = 0; V s[6];
    /* A wall with a colour ramp, whose depth rises with x, and thin spokes in front of it. */
    for (int i = 0; i < 6; i++) {
        const float u = k_quad[i][0] * .5f + .5f, w = k_quad[i][1] * .5f + .5f;
        v[n++] = (V){ { k_quad[i][0], k_quad[i][1], 0.2f + 0.6f * u, 1 }, { u, w, 0.25f, 1 }, {0} };
    }
    for (int i = 0; i < SPOKES; i++) {
        const float a = 6.2831853f * (float)i / SPOKES + 0.013f, r = 0.9f, d = 0.0045f, z = 0.1f, g = (float)(i & 1);
        g_spoke[i * 3 + 0] = (V){ { 0, 0, z, 1 }, { 1, g, 1, 1 }, {0} };
        g_spoke[i * 3 + 1] = (V){ { r * cosf(a) - d * sinf(a), r * sinf(a) + d * cosf(a), z, 1 }, { 1, g, 1, 1 }, {0} };
        g_spoke[i * 3 + 2] = (V){ { r * cosf(a) + d * sinf(a), r * sinf(a) - d * cosf(a), z, 1 }, { 1, g, 1, 1 }, {0} };
    }
    memcpy(v + n, g_spoke, sizeof g_spoke); g_wall = mesh(v, n + SPOKES * 3);
    for (int i = 0; i < 6; i++) s[i] = (V){ { k_quad[i][0], k_quad[i][1], 0, 1 }, { 1, 1, 1, 1 }, { k_quad[i][0] * .5f + .5f, .5f - k_quad[i][1] * .5f, 0, 1 } };
    g_quad = mesh(s, 6); g_white = g_quad;
    /* The final image turns the picture upright. */
    for (int i = 0; i < 6; i++) s[i] = (V){ { k_quad[i][0], k_quad[i][1], 0, 1 }, { 1, 1, 1, 1 }, { .5f - k_quad[i][1] * .5f, .5f - k_quad[i][0] * .5f, 0, 1 } };
    g_turn = mesh(s, 6);
    g_shade[0] = (V){ { -0.71f, -0.63f, 0.4f, 1 }, { 1, 1, 0, 1 }, {0} };
    g_shade[1] = (V){ { 0.83f, -0.52f, 0.4f, 1 }, { 1, 1, 0, 1 }, {0} };
    g_shade[2] = (V){ { 0.12f, 0.91f, 0.4f, 1 }, { 1, 1, 0, 1 }, {0} };
    g_shade_at = mesh(g_shade, 3);
    triangle(g_first, -.81f, -.57f, -.23f, -.71f, -.37f, -.11f, Z_NEAR); g_first_at = mesh(g_first, 3);
    triangle(g_second, .27f, .13f, .79f, .31f, .41f, .77f, Z_NEAR); g_second_at = mesh(g_second, 3);
    for (int i = 0; i < 6; i++) s[i] = (V){ { k_quad[i][0], k_quad[i][1], 0.95f, 1 }, { 0, 1, 1, 1 }, {0} };
    g_behind = mesh(s, 6);
}
/* Side of (x, y) of the triangle t: 1 inside, 0 outside, -1 too close to an edge to say. */
static int side(const V* t, double x, double y)
{
    double e[3]; int neg = 0, pos = 0;
    for (int i = 0; i < 3; i++) {
        const float* a = t[i].p, *b = t[(i + 1) % 3].p;
        const double dx = b[0] - a[0], dy = b[1] - a[1];
        e[i] = (dx * (y - a[1]) - dy * (x - a[0])) / sqrt(dx * dx + dy * dy);
        if (fabs(e[i]) < 2e-4) return -1;
        if (e[i] < 0) neg = 1; else pos = 1;
    }
    return !(neg && pos);
}

static u32 ramp(u32 x, u32 y) { return 0xFF000000u | ((x * 7u & 255u) << 16) | ((y * 5u & 255u) << 8) | ((x + y) & 255u); }

static void clear_part(u32 argb, u32 bits)
{ m(NV4097_SET_COLOR_CLEAR_VALUE, argb); m(NV4097_SET_ZSTENCIL_CLEAR_VALUE, 0xFFFFFF00u); m(NV4097_CLEAR_SURFACE, bits); }
static void depth_only(u32 at) { m(NV4097_SET_COLOR_MASK, 0); draw(at, 3, FP_COL); m(NV4097_SET_COLOR_MASK, 0x01010101u); }

static void frame(void)
{
    target(T_SHADOW, 512, 512, 8, 0, 2048, T_SHADOW); clear(0xFF000000u, 0xFFFFFF00u, 0xF3u); depth(1, 1); depth_only(g_shade_at);
    target(Z_SCENE, 180, 320, 8, 3, 1440, Z_SCENE); clear_part(0, 0x03u); depth_only(g_first_at);
    target(T_SCENE, 180, 320, 8, 3, 1440, Z_SCENE); clear_part(0xFF000000u, 0xF0u); draw(g_wall, 6 + SPOKES * 3, FP_COL);
    target(Z_SCENE, 180, 320, 8, 3, 1440, Z_SCENE); depth_only(g_second_at);
    target(T_SCENE, 180, 320, 8, 3, 1440, Z_SCENE); draw(g_behind, 6, FP_COL);
    depth(0, 0);
    target(T_HEIGHT, 1024, 1024, 9, 0, 1024, T_HEIGHT); draw(g_quad, 6, FP_COL);
    target(T_WPOS, 180, 320, 12, 3, 5760, 0); draw(g_quad, 6, FP_WPOS);
    target(T_WPOS1, 200, 120, 12, 0, 3200, 0); draw(g_quad, 6, FP_WPOS);
    target(T_SMALL, 80, 45, 8, 0, 320, T_SMALL); texture(T_SCENE, 360, 320, 0xA5, 1440, 0, 0); draw(g_quad, 6, FP_TEX);
    target(T_DEPTH, 200, 120, 8, 0, 800, 0); texture(Z_SCENE, 360, 320, 0xB0, 1440, 0, 0); draw(g_quad, 6, FP_TEX);
    target(T_ALIAS, 200, 120, 8, 0, 800, 0); texture(Z_SCENE, 360, 320, 0xA5, 1440, 0, 0); draw(g_quad, 6, FP_TEX);
    target(T_LIT, 200, 120, 8, 0, 800, 0); texture(T_SHADOW, 512, 512, 0xB0, 2048, 0, 0); draw(g_quad, 6, FP_TEX);
    target(T_RESOLVE, 180, 320, 8, 0, 720, T_RESOLVE); texture(T_SCENE, 360, 320, 0xA5, 1440, 1, 0); draw(g_quad, 6, FP_TEX);
    texture(T_RESOLVE, 180, 320, 0xA5, 720, 0, 0); draw(g_quad, 6, FP_TEX);   /* each pixel reads itself */
    target(T_FILL, DW, DH, 8, 0, 1280, 0);
    m(NV4097_SET_VIEWPORT_HORIZONTAL, (100u << 16) | 40u); m(NV4097_SET_VIEWPORT_VERTICAL, (60u << 16) | 20u); draw(g_white, 6, FP_COL);
    target(0, DW, DH, 8, 0, 1280, 0); texture(T_RESOLVE, 180, 320, 0xA5, 720, 1, 0); draw(g_turn, 6, FP_TEX);
    /* On the display itself: the window position in its first corner, and a depth test in the last one. A clear there
     * would begin the next frame; a new depth buffer is far everywhere. */
    m(NV4097_SET_VIEWPORT_HORIZONTAL, 4u << 16); m(NV4097_SET_VIEWPORT_VERTICAL, 4u << 16); draw(g_quad, 6, FP_WPOS);
    m(NV4097_SET_SURFACE_ZETA_OFFSET, Z_DISPLAY); depth(1, 1);
    m(NV4097_SET_VIEWPORT_HORIZONTAL, (20u << 16) | 300u); m(NV4097_SET_VIEWPORT_VERTICAL, (20u << 16) | 160u); draw(g_shade_at, 3, FP_COL);
    depth(0, 0);
}

/* ---- the checks ---- */
static const u8* at(const Pic* p, u32 x, u32 y) { return p->px + (size_t)y * p->pitch + (size_t)x * p->bpp; }
static int size(const char* name, const Pic* p, u32 w, u32 h)
{
    if (p->px && p->w == w && p->h == h) return 1;
    FAIL("%s: %ux%u, want %ux%u", name, p->w, p->h, w, h);
    return 0;
}
/* 0 wall, 1 spoke, 2 nothing, -1 cannot say; NDC of the pixel centre. */
static int scene_at(double x, double y, int* green)
{
    const int hidden = side(g_first, x, y);
    if (hidden) return hidden < 0 ? -1 : 2;
    if (x * x + y * y < 0.03) return -1;          /* the spokes cross here */
    for (int i = 0; i < SPOKES; i++) {
        const int s = side(g_spoke + i * 3, x, y);
        if (s < 0) return -1;
        if (s) { *green = i & 1; return 1; }
    }
    return 0;
}
/* The depth there, or -1. */
static double depth_at(double x, double y)
{
    const int first = side(g_first, x, y), second = side(g_second, x, y); int g;
    if (first < 0 || second < 0) return -1;
    if (first || second) return Z_NEAR;
    const int s = scene_at(x, y, &g);
    return s < 0 ? -1 : s ? 0.1 : 0.5 + 0.3 * x;
}
static void check_scene(const Pic* p)
{
    if (!size("scene", p, g_samples * P.h, P.w)) return;
    u32 spokes = 0, unknown = 0, hidden = 0;
    for (u32 y = 0; y < p->h; y++) for (u32 x = 0; x < p->w; x++) {
        const double u = (x + .5) / p->w, w = 1 - (y + .5) / p->h; int g = 0;
        const int s = scene_at(u * 2 - 1, w * 2 - 1, &g); const u8* c = at(p, x, y);
        if (s < 0) { unknown++; continue; }
        spokes += s == 1; hidden += s == 2;
        const int ok = s == 2 ? !c[0] && !c[1] && !c[2] : s ? c[0] == 255 && c[1] == (g ? 255 : 0) && c[2] == 255
                              : NEAR(c[0], u * 255, 1) && NEAR(c[1], w * 255, 1) && NEAR(c[2], 64, 1);
        if (!ok) FAIL("scene (%u,%u) = %u %u %u, %s", x, y, c[0], c[1], c[2], s == 2 ? "the first depth pass hides it" : s ? "a spoke is here" : "the wall is here");
    }
    if (spokes < 200 || hidden < 200 || unknown > p->w * p->h / 10u) FAIL("scene: %u spoke pixels, %u hidden, %u unknown", spokes, hidden, unknown);
}
static void check_wpos(const Pic* p, u32 w, u32 h, u32 host_w, u32 host_h)
{
    if (!size("wpos", p, host_w, host_h)) return;
    const double kx = (double)host_w / w, ky = (double)host_h / h;
    for (u32 y = 0; y < p->h; y++) for (u32 x = 0; x < p->w; x++) {
        const float* c = (const float*)at(p, x, y);
        if (!NEAR(c[0], (x + .5) / kx, 1e-3) || !NEAR(c[1], (y + .5) / ky, 1e-3) || c[3] != 1.0f)
            FAIL("wpos (%u,%u) = %g %g", x, y, c[0], c[1]);
    }
}
/* The texel of a nearest read at pos, in texels. 0: on the border of two. */
static int texel(double pos, u32* out) { *out = (u32)pos; return fabs(pos - floor(pos + .5)) > 1e-4; }
static void check_reads(const Pic* little, const Pic* depth, const Pic* alias, const Pic* lit, const Pic* scene)
{
    if (size("small", little, 80, 45))
        for (u32 y = 0; y < 45; y++) for (u32 x = 0; x < 80; x++) {
            u32 sx, sy; if (!texel((x + .5) / 80 * scene->w, &sx) || !texel((y + .5) / 45 * scene->h, &sy)) continue;
            if (memcmp(at(little, x, y), at(scene, sx, sy), 3)) FAIL("little (%u,%u) is not the scene at (%u,%u)", x, y, sx, sy);
        }
    if (size("depth", depth, 200, 120))
        for (u32 y = 0; y < 120; y++) for (u32 x = 0; x < 200; x++) {
            u32 sx, sy; if (!texel((x + .5) / 200 * scene->w, &sx) || !texel((y + .5) / 120 * scene->h, &sy)) continue;
            const double d = depth_at((sx + .5) / scene->w * 2 - 1, 1 - (sy + .5) / scene->h * 2);
            if (d >= 0 && !NEAR(at(depth, x, y)[0], d * 255, 1)) FAIL("depth (%u,%u) = %u, want %.0f", x, y, at(depth, x, y)[0], d * 255);
        }
    if (size("alias", alias, 200, 120))   /* the packed copy has the size of the title */
        for (u32 y = 0; y < 120; y++) for (u32 x = 0; x < 200; x++) {
            u32 gx, gy; if (!texel((x + .5) / 200 * 360, &gx) || !texel((y + .5) / 120 * 320, &gy)) continue;
            const u32 sx = rsx_res_scale_pick_at(360, scene->w, gx), sy = rsx_res_scale_pick_at(320, scene->h, gy);
            const double d = depth_at((sx + .5) / scene->w * 2 - 1, 1 - (sy + .5) / scene->h * 2);
            if (d >= 0 && !NEAR(at(alias, x, y)[3], d * 256 - .5, 1.01)) FAIL("alias (%u,%u) = %u, want %.0f", x, y, at(alias, x, y)[3], d * 256);
        }
    if (size("lit", lit, 200, 120)) {
        const u32 n = H; u32 dark = 0;
        for (u32 y = 0; y < 120; y++) for (u32 x = 0; x < 200; x++) {
            u32 sx, sy; if (!texel((x + .5) / 200 * n, &sx) || !texel((y + .5) / 120 * n, &sy)) continue;
            const int s = side(g_shade, (sx + .5) / n * 2 - 1, 1 - (sy + .5) / n * 2);
            if (s >= 0 && !NEAR(at(lit, x, y)[0], s ? 102 : 255, 1)) FAIL("lit (%u,%u) = %u", x, y, at(lit, x, y)[0]);
            dark += s == 1;
        }
        if (dark < 1000) FAIL("lit: %u dark pixels", dark);
    }
}
/* A linear read between the texels, to the edge. u and v count texels. */
static double mix(const Pic* p, double u, double v, u32 c)
{
    const double x = u - .5, y = v - .5, fx = x - floor(x), fy = y - floor(y);
    const int x0 = (int)floor(x), y0 = (int)floor(y), w = (int)p->w - 1, h = (int)p->h - 1;
#define TEXEL(i, j) (double)at(p, (u32)((i) < 0 ? 0 : (i) > w ? w : (i)), (u32)((j) < 0 ? 0 : (j) > h ? h : (j)))[c]
    return (TEXEL(x0, y0) * (1 - fx) + TEXEL(x0 + 1, y0) * fx) * (1 - fy) + (TEXEL(x0, y0 + 1) * (1 - fx) + TEXEL(x0 + 1, y0 + 1) * fx) * fy;
#undef TEXEL
}
/* The display buffer, and the picture in the middle of a black window. */
static void check_window(const Pic* window, const Pic* back)
{
    if (R.w == W.w && R.h == W.h) { if (window->px) FAIL("a filled window has buffers beside the display buffers"); return; }
    if (!size("window", window, W.w, W.h)) return;
    for (u32 y = 0; y < W.h; y++) for (u32 x = 0; x < W.w; x++) {
        const int in = x >= R.x && x < R.x + R.w && y >= R.y && y < R.y + R.h;
        const u8* c = at(window, x, y), black[3] = {0}, *want = in ? at(back, x - R.x, y - R.y) : black;
        if (memcmp(c, want, 3)) FAIL("window (%u,%u) = %u %u %u, %s", x, y, c[0], c[1], c[2], in ? "not the picture" : "not black");
    }
}
static void check_picture(const Pic* resolve, const Pic* back, const Pic* scene)
{
    if (size("resolve", resolve, P.h, P.w))
        for (u32 y = 0; y < resolve->h; y++) for (u32 x = 0; x < resolve->w; x++)
            for (u32 c = 0; c < 3; c++)
                if (!NEAR(at(resolve, x, y)[c], (at(scene, g_samples * x, y)[c] + at(scene, g_samples * x + g_samples - 1, y)[c]) / 2.0, 1.01)) FAIL("resolve (%u,%u)", x, y);
    if (size("back", back, R.w, R.h))   /* the last draw reads the picture with a linear filter */
        for (u32 y = 0; y < back->h; y++) for (u32 x = 0; x < back->w; x++) {
            const double gx = (x + .5) * DW / back->w, gy = (y + .5) * DH / back->h; const u8* const p = at(back, x, y);
            if (gx < 4 && gy < 4) {
                if (x >= 4 * back->w / DW || y >= 4 * back->h / DH) continue;   /* D3D12 cuts a viewport to whole pixels */
                if (!NEAR(p[0], fmin(gx, 1) * 255, 1) || !NEAR(p[1], fmin(gy, 1) * 255, 1)) FAIL("back: window position (%u,%u) = %u %u", x, y, p[0], p[1]);
                continue;
            }
            const int s = gx >= 300 && gy >= 160 ? side(g_shade, (gx - 300) / 10 - 1, 1 - (gy - 160) / 10) : 0;
            if (s && s != 1) continue;
            if (s) { if (p[0] != 255 || p[1] != 255 || p[2] != 0) FAIL("back: depth test (%u,%u) = %u %u %u", x, y, p[0], p[1], p[2]); continue; }
            for (u32 c = 0; c < 3; c++) {
                const double want = mix(resolve, (y + .5) / back->h * resolve->w, (1 - (x + .5) / back->w) * resolve->h, c);
                if (!NEAR(p[c], want, 2)) FAIL("back (%u,%u)[%u] = %u, want %.2f", x, y, c, p[c], want);
            }
        }
}
/* The pixel of the title whose colour a host pixel has: from the guest picture,
 * by way of the target that had the size B. */
static u32 origin(u32 x, u32 side_length, u32 now, u32 before)
{
    const u32 g = rsx_res_scale_spread_at(side_length, now, x);
    return rsx_res_scale_spread_at(side_length, before, rsx_res_scale_pick_at(side_length, before, g));
}
static void check_fill(const Pic* p)
{
    if (!size("fill", p, P.w, P.h)) return;
    const double kx = (double)P.w / DW, ky = (double)P.h / DH;
    for (u32 y = 0; y < p->h; y++) for (u32 x = 0; x < p->w; x++) {
        const double gx = (x + .5) / kx, gy = (y + .5) / ky; const u8* c = at(p, x, y);
        if ((gx < 140 && x >= 140 * p->w / DW) || (gy < 80 && y >= 80 * p->h / DH)) continue;   /* D3D12 cuts a viewport to whole pixels */
        const u32 want = gx >= 40 && gx < 140 && gy >= 20 && gy < 80 ? 0xFFFFFFFFu : ramp(origin(x, DW, P.w, B.w), origin(y, DH, P.h, B.h));
        if (c[0] != (want >> 16 & 255) || c[1] != (want >> 8 & 255) || c[2] != (want & 255)) FAIL("fill (%u,%u) = %u %u %u", x, y, c[0], c[1], c[2]);
    }
}
/* The CPU reads the scene: one host pixel for each pixel of the title. */
static void check_guest(const Pic* scene, const char* how)
{
    for (u32 y = 0; y < 320; y++) for (u32 x = 0; x < 360; x++) {
        const u8* g = vm_base + LOCAL + T_SCENE + y * 1440u + x * 4u;
        const u8* h = at(scene, rsx_res_scale_pick_at(360, scene->w, x), rsx_res_scale_pick_at(320, scene->h, y));
        if (g[0] != h[3] || g[1] != h[0] || g[2] != h[1] || g[3] != h[2]) FAIL("%s: guest (%u,%u) = %02X%02X%02X%02X", how, x, y, g[0], g[1], g[2], g[3]);
    }
}

/* The size of each target follows what it is, whatever address its depth buffer has. */
static void check_targets(void)
{
    const struct { const char* name; u32 off, w, h; } want[] = {
        {"scene", T_SCENE, g_samples * P.h, P.w}, {"depth pass", Z_SCENE, g_samples * P.h, P.w}, {"resolve", T_RESOLVE, P.h, P.w}, {"shadow map", T_SHADOW, H, H},
        {"small", T_SMALL, 80, 45}, {"height map", T_HEIGHT, 1024, 1024}, {"lit", T_LIT, 200, 120} };
    for (u32 i = 0; i < sizeof want / sizeof want[0]; i++) {
        const int slot = off_rt_find(want[i].off);
        if (slot < 0) { FAIL("%s: no target", want[i].name); continue; }
        const OffRT* r = &s_d3d.off_rt[slot];
        if (off_rt_host_w(r) != want[i].w || off_rt_host_h(r) != want[i].h) FAIL("%s: %ux%u, want %ux%u", want[i].name, off_rt_host_w(r), off_rt_host_h(r), want[i].w, want[i].h);
    }
}
static const rsx_d3d12_depth_surface* depth_buffer(u32 off)
{
    for (u32 i = 0; i < s_d3d.depth_cache.count; i++)
        if (s_d3d.depth_cache.surfaces[i].offset == off) return &s_d3d.depth_cache.surfaces[i];
    fprintf(stderr, "FAIL no depth buffer 0x%08X\n", off); exit(1);
}
/* The depth buffer of the display has the pixels of the display, and that of the scene those of the scene, whatever
 * they had before. That of the shadow map has one size in pixels of the title at each scale: the text of the
 * programs that read it holds the size. */
static void check_depth_size(void)
{
    const rsx_d3d12_depth_surface* const z = depth_buffer(Z_SCENE), *const s = depth_buffer(T_SHADOW), *const d = depth_buffer(Z_DISPLAY);
    D3D12_RESOURCE_DESC a; z->resource->lpVtbl->GetDesc(z->resource, &a);
    if (rsx_res_scale_on(z->scale) ? a.Width != g_samples * P.h || a.Height != P.w : a.Width != 2048 || a.Height != 2048 || P.w != DW || P.h != DH)
        FAIL("the depth buffer of the scene: %ux%u", (u32)a.Width, a.Height);
    d->resource->lpVtbl->GetDesc(d->resource, &a);
    if (rsx_res_scale_on(d->scale) && (a.Width != R.w || a.Height != R.h)) FAIL("the depth buffer of the display: %ux%u, want %ux%u", (u32)a.Width, a.Height, R.w, R.h);
    s->resource->lpVtbl->GetDesc(s->resource, &a);
    if (s->width != 2048 || s->height != 2048 || a.Width != 4 * H || a.Height != 4 * H)
        FAIL("the depth buffer of the shadow map: %ux%u pixels of the title, %ux%u", s->width, s->height, (u32)a.Width, a.Height);
}

/* The buffer that the window shows next holds something from before. */
static void stain(void)
{
    const u32 i = s_d3d.frame_index;   /* the only one that a swap chain lets us write */
    static const float magenta[4] = {1, 0, 1, 1};
    ID3D12CommandAllocator* al = NULL; ID3D12GraphicsCommandList* cl = NULL; ID3D12Device* const dev = s_d3d.device;
    if (!s_window.buffers[i]) return;
    if (FAILED(dev->lpVtbl->CreateCommandAllocator(dev, D3D12_COMMAND_LIST_TYPE_DIRECT, &IID_ID3D12CommandAllocator, (void**)&al)) ||
        FAILED(dev->lpVtbl->CreateCommandList(dev, 0, D3D12_COMMAND_LIST_TYPE_DIRECT, al, NULL, &IID_ID3D12GraphicsCommandList, (void**)&cl))) exit(2);
    D3D12_CPU_DESCRIPTOR_HANDLE view; s_d3d.rtv_heap->lpVtbl->GetCPUDescriptorHandleForHeapStart(s_d3d.rtv_heap, &view);
    view.ptr += (SIZE_T)s_d3d.rtv_descriptor_size * (FRAME_COUNT + i);
    D3D12_RESOURCE_BARRIER b = {0}; b.Transition.pResource = s_window.buffers[i]; b.Transition.Subresource = 0xFFFFFFFFu;
    b.Transition.StateBefore = D3D12_RESOURCE_STATE_PRESENT; b.Transition.StateAfter = D3D12_RESOURCE_STATE_RENDER_TARGET; cl->lpVtbl->ResourceBarrier(cl, 1, &b);
    cl->lpVtbl->ClearRenderTargetView(cl, view, magenta, 0, NULL);
    b.Transition.StateBefore = D3D12_RESOURCE_STATE_RENDER_TARGET; b.Transition.StateAfter = D3D12_RESOURCE_STATE_PRESENT; cl->lpVtbl->ResourceBarrier(cl, 1, &b);
    cl->lpVtbl->Close(cl);
    ID3D12CommandList* ls[] = { (ID3D12CommandList*)cl };
    s_d3d.cmd_queue->lpVtbl->ExecuteCommandLists(s_d3d.cmd_queue, 1, ls); wait_for_gpu_required();
    cl->lpVtbl->Release(cl); al->lpVtbl->Release(al);
}

/* One colour target with its own address as depth buffer, and then with another one: by itself the first
 * draw is a shadow map and the second is not. And one depth buffer for a target of the picture and a small
 * one. Each surface keeps one resource, and the draws before the second use stay. */
static void shared_surfaces(void)
{
    for (int again = 0; again < 2; again++) {
        target(T_SHARED, 512, 512, 8, 0, 2048, T_SHARED); clear(0xFF000000u, 0xFFFFFF00u, 0xF3u); depth(1, 1); draw(g_shade_at, 3, FP_COL);
        target(T_SHARED, 512, 512, 8, 0, 2048, Z_OTHER); draw(g_first_at, 3, FP_COL);
        target(T_LARGE, DW, DH, 8, 0, 1280, Z_BOTH); clear(0xFF000000u, 0xFFFFFF00u, 0xF3u); draw(g_shade_at, 3, FP_COL);
        target(T_LITTLE, 64, 64, 8, 0, 256, Z_BOTH); clear_part(0xFF000000u, 0xF0u); draw(g_first_at, 3, FP_COL);
        target(T_PAIRS, DW, DH, 8, 3, 2560, Z_BOTH); clear_part(0xFF000000u, 0xF0u); draw(g_first_at, 3, FP_COL);
        depth(0, 0); bench_present();
    }
    const int shared = off_rt_find(T_SHARED), large = off_rt_find(T_LARGE), little = off_rt_find(T_LITTLE), pairs = off_rt_find(T_PAIRS);
    if (shared < 0 || large < 0 || little < 0 || pairs < 0) { FAIL("shared surfaces: a target is missing"); return; }
    const rsx_res_scale map = s_d3d.off_rt[shared].scale, all = s_d3d.off_rt[large].scale;
    if (rsx_res_scale_px(map.x, 512) != H || rsx_res_scale_px(map.y, 512) != H || !rsx_res_scale_same(depth_buffer(T_SHARED)->scale, map) ||
        !rsx_res_scale_same(depth_buffer(Z_OTHER)->scale, map)) FAIL("the target with two depth buffers has not the scale of the shadow map");
    if (rsx_res_scale_px(all.x, DW) != P.w || rsx_res_scale_px(all.y, DH) != P.h || !rsx_res_scale_same(s_d3d.off_rt[little].scale, all) || !rsx_res_scale_same(s_d3d.off_rt[pairs].scale, all) ||
        !rsx_res_scale_same(depth_buffer(Z_BOTH)->scale, all)) FAIL("the depth buffer of three targets has not the scale of the picture");
    const Pic p = grab_rt(T_SHARED);
    if (!size("shared", &p, H, H)) return;
    u32 first = 0, second = 0;
    for (u32 y = 0; y < p.h; y++) for (u32 x = 0; x < p.w; x++) {
        const double u = (x + .5) / p.w * 2 - 1, v = 1 - (y + .5) / p.h * 2; const u8* c = at(&p, x, y);
        const int a = side(g_shade, u, v), b = side(g_first, u, v), drawn = c[0] || c[1] || c[2];
        if (a < 0 || b < 0) continue;
        if (drawn != (a || b)) FAIL("shared (%u,%u) = %u %u %u", x, y, c[0], c[1], c[2]);
        first += a && !b; second += b && !a;
    }
    if (first < 200 || second < 200) FAIL("shared: %u pixels of the first draw alone, %u of the second", first, second);
}

static void round_of(const char* name)
{
    frame(); bench_present(); stain();
    const ID3D12Resource* const z = depth_buffer(Z_SCENE)->resource, *const s = depth_buffer(T_SHADOW)->resource;
    frame(); bench_present();
    if (depth_buffer(Z_SCENE)->resource != z || depth_buffer(T_SHADOW)->resource != s) FAIL("a frame makes a depth buffer again");
    const Pic scene = grab_rt(T_SCENE), wpos = grab_rt(T_WPOS), wpos1 = grab_rt(T_WPOS1), little = grab_rt(T_SMALL), dep = grab_rt(T_DEPTH), alias = grab_rt(T_ALIAS),
              lit = grab_rt(T_LIT), resolve = grab_rt(T_RESOLVE), fill = grab_rt(T_FILL), back = grab_back(), window = grab_window();
    check_scene(&scene); check_wpos(&wpos, 360, 320, g_samples * P.h, P.w); check_wpos(&wpos1, 200, 120, 200, 120); check_window(&window, &back); check_targets(); check_depth_size(); check_reads(&little, &dep, &alias, &lit, &scene); check_picture(&resolve, &back, &scene); check_fill(&fill);
    /* The CPU reads the scene. That read asks for a copy ahead of the next one
     * (RSX_CPU_SURFACE_PREFETCH). */
    memset(vm_base + LOCAL + T_SCENE, 0, 1440u * 320u);
    cpu_surface_read(LOCAL + T_SCENE, 4); check_guest(&scene, "copy");
    const u64 used = s_cpu_surface_prefetch_count ? s_cpu_surface_prefetch[0].used : 0;
    frame(); bench_present();
    memset(vm_base + LOCAL + T_SCENE, 0, 1440u * 320u);
    cpu_surface_read(LOCAL + T_SCENE, 4); check_guest(&scene, "prefetch");
    if (!s_cpu_surface_prefetch_count || s_cpu_surface_prefetch[0].used == used) FAIL("the copy ahead was not used");
    const char* dir = getenv("BENCH_PICTURES");
    if (dir) {
        const struct { const char* n; const Pic* p; u32 f; } o[] = { {"scene", &scene, 28}, {"small", &little, 28}, {"depth", &dep, 28}, {"alias", &alias, 28},
            {"lit", &lit, 28}, {"resolve", &resolve, 28}, {"fill", &fill, 28}, {"back", &back, 28} };
        for (u32 i = 0; i < sizeof o / sizeof o[0]; i++) if (o[i].p->px) { char f[512]; snprintf(f, sizeof f, "%s/%s-%s.bmp", dir, name, o[i].n); cap_write_bmp(f, o[i].p->px, o[i].p->w, o[i].p->h, o[i].p->pitch, o[i].f); }
    }
    printf("%s: display drawn as %ux%u, shadow map %u, window %ux%u, picture %ux%u+%u+%u: %d failures\n",
           name, P.w, P.h, H, W.w, W.h, R.w, R.h, R.x, R.y, g_failed);
}

/* What the test wants after one group of arguments. */
static int wanted(char** a)
{
    B = P.w ? P : B;
    W = (Size){0};
    H = (u32)(512 * (strcmp(a[1], "off") ? atof(a[1]) : 1) + .5);
    if (sscanf(a[4], "%ux%u", &P.w, &P.h) != 2 || sscanf(a[5], "%ux%u+%u+%u", &R.w, &R.h, &R.x, &R.y) != 4) return 0;
    if (!strcmp(a[2], "-")) W = R;   /* DXGI fits the picture into the window */
    else if (sscanf(a[2], "%ux%u", &W.w, &W.h) != 2) return 0;
    return 1;
}
/* The user gives the client of the window this size. */
static void client(u32 w, u32 h)
{
    if (!s_d3d.hwnd) { s_window.client_w = w; s_window.client_h = h; return; }
    RECT window, inside; GetWindowRect(s_d3d.hwnd, &window); GetClientRect(s_d3d.hwnd, &inside);
    SetWindowPos(s_d3d.hwnd, NULL, 0, 0, (int)w + window.right - window.left - inside.right, (int)h + window.bottom - window.top - inside.bottom,
                 SWP_NOMOVE | SWP_NOZORDER | SWP_NOACTIVATE);
    GetClientRect(s_d3d.hwnd, &inside);
    if ((u32)inside.right != w || (u32)inside.bottom != h) FAIL("the client is %ldx%ld, not %ux%u", inside.right, inside.bottom, w, h);
}

/* ---- a real window: over its monitor, and back ---- */
static int g_monitor;           /* the swap chain has the monitor (never the real one) */
static int g_old_buffers;       /* DXGI wants ResizeBuffers before the next Present */
static int g_refuse, g_asked;   /* DXGI says no; how often it was asked */
static int g_late;              /* the monitor goes away between the last check and the Present */
static unsigned g_shown, g_lost;
static union { IDXGISwapChain3Vtbl named; void* all[160]; } g_dxgi;   /* DXGI calls entries of its own behind the named ones */
static const IDXGISwapChain3Vtbl* g_real;
static HRESULT STDMETHODCALLTYPE dxgi_set_state(IDXGISwapChain3* sc, BOOL on, IDXGIOutput* target)
{
    (void)sc; RECT client; GetClientRect(s_d3d.hwnd, &client);
    if (target || (u32)client.right != W.w || (u32)client.bottom != W.h) FAIL("SetFullscreenState(%d) with a window of %ldx%ld", on, client.right, client.bottom);
    if (on) { g_asked++; if (g_refuse || !g_front) return DXGI_ERROR_NOT_CURRENTLY_AVAILABLE; }
    g_monitor = on; g_old_buffers = 1;
    return S_OK;
}
static HRESULT STDMETHODCALLTYPE dxgi_get_state(IDXGISwapChain3* sc, BOOL* on, IDXGIOutput** target) { (void)sc; if (target) *target = NULL; *on = g_monitor; return S_OK; }
static HRESULT STDMETHODCALLTYPE dxgi_resize(IDXGISwapChain3* sc, UINT n, UINT w, UINT h, DXGI_FORMAT format, UINT flags) { g_old_buffers = 0; return g_real->ResizeBuffers(sc, n, w, h, format, flags); }
static HRESULT STDMETHODCALLTYPE dxgi_present(IDXGISwapChain3* sc, UINT interval, UINT flags)
{
    if (g_late) { g_late = g_monitor = 0; g_old_buffers = 1; }
    if (g_old_buffers) { g_lost++; return DXGI_ERROR_INVALID_CALL; }
    if (g_monitor && (flags & DXGI_PRESENT_ALLOW_TEARING)) { FAIL("tearing asked for in exclusive fullscreen"); return DXGI_ERROR_INVALID_CALL; }
    g_shown++;
    return g_real->Present(sc, interval, flags);
}
static ULONG STDMETHODCALLTYPE dxgi_release(IDXGISwapChain3* sc)   /* DXGI calls it for itself too */
{
    const ULONG left = g_real->Release(sc);
    if (!left && g_monitor) FAIL("the swap chain is released in exclusive fullscreen");
    return left;
}

static void mode(const char* text) { if (rsx_d3d12_set_display_mode(text)) FAIL("no mode: %s", text); window_service(); }
static void shows(const char* what, unsigned shown, unsigned lost, int monitor)
{
    const unsigned s = g_shown, l = g_lost;
    frame(); bench_present();
    if (g_shown - s != shown || g_lost - l != lost || g_monitor != monitor || s_window.exclusive != monitor)
        FAIL("%s: %u shown, %u lost, monitor %d (known %d)", what, g_shown - s, g_lost - l, g_monitor, s_window.exclusive);
    const Pic back = grab_back(), scene = grab_rt(T_SCENE);
    size(what, &back, R.w, R.h); size(what, &scene, g_samples * P.h, P.w); check_depth_size();
}
/* A frame in a fullscreen window of w x h. */
static void expect(u32 w, u32 h)
{
    W = (Size){ w, h };
    if (s_window.client_w != W.w || s_window.client_h != W.h) FAIL("fullscreen: %ux%u on a monitor of %ux%u", s_window.client_w, s_window.client_h, W.w, W.h);
    const rsx_window_rect r = rsx_window_fit(W.w, W.h, window_shape()); R = (Size){ r.w, r.h, r.x, r.y }; B = P;
    const rsx_res_scale s = rsx_window_picture_scale(s_d3d.res_scale, DW, DH, r, rsx_window_shape_other(s_window.shape, DW, DH));
    P.w = rsx_res_scale_px(s.x, DW); P.h = rsx_res_scale_px(s.y, DH);
}
static void screen(LONG x, LONG y, LONG w, LONG h) { g_screen = (RECT){ x, y, x + w, y + h }; }
static void covers(const char* what)
{
    RECT window; window_service(); GetWindowRect(s_d3d.hwnd, &window);
    if (!EqualRect(&window, &g_screen)) FAIL("%s: the window is at %ld,%ld to %ld,%ld", what, window.left, window.top, window.right, window.bottom);
    window_service(); if (s_window.check) FAIL("%s: the window finds no rest", what);   /* its own move set the mark once more */
    expect((u32)(g_screen.right - g_screen.left), (u32)(g_screen.bottom - g_screen.top)); shows(what, 1, 0, 0);
}
static void real_window(void)
{
    const Size window = W; const HWND hwnd = s_d3d.hwnd; MONITORINFO monitor; monitor.cbSize = sizeof monitor;
    GetMonitorInfoA(MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST), &monitor);
    g_real = s_d3d.swap_chain->lpVtbl; memcpy(g_dxgi.all, g_real, sizeof g_dxgi.all);
    g_dxgi.named.SetFullscreenState = dxgi_set_state; g_dxgi.named.GetFullscreenState = dxgi_get_state; g_dxgi.named.ResizeBuffers = dxgi_resize;
    g_dxgi.named.Present = dxgi_present; g_dxgi.named.Release = dxgi_release;
    s_d3d.swap_chain->lpVtbl = &g_dxgi.named;
    if (rsx_d3d12_set_display_mode("fullscreen") != -1) FAIL("a bad mode is taken");
    /* borderless */
    mode("borderless");
    const RECT real = monitor.rcMonitor;
    expect((u32)(real.right - real.left), (u32)(real.bottom - real.top));
    if (GetWindowLongPtrA(hwnd, GWL_STYLE) & WS_CAPTION) FAIL("borderless: a window with a caption");
    g_front = hwnd;
    shows("borderless", 1, 0, 0);
    { const Pic back = grab_back(), shown = grab_window(); check_window(&shown, &back); }
    /* The monitor gets another resolution. The user moves the window to a second one. The first comes back. */
    screen(0, 0, 1024, 576); SendMessageA(hwnd, WM_DISPLAYCHANGE, 32, MAKELPARAM(1024, 576)); covers("another resolution");
    screen(200, 100, 800, 600); SetWindowPos(hwnd, NULL, 240, 120, 0, 0, SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE); covers("another monitor");
    g_screen = real; SendMessageA(hwnd, WM_DISPLAYCHANGE, 32, 0); covers("the first monitor again"); g_screen = (RECT){0};
    if (g_asked) FAIL("a borderless window asks for the monitor");
    /* exclusive, given at once */
    mode("exclusive"); shows("exclusive", 1, 0, 1); shows("exclusive again", 1, 0, 1);
    if (g_asked != 1) FAIL("asked %d times for one monitor", g_asked);
    screen(0, 0, 640, 480); SendMessageA(hwnd, WM_DISPLAYCHANGE, 32, 0); window_service(); g_screen = (RECT){0};
    if (s_window.client_w != W.w || s_window.client_h != W.h) FAIL("exclusive: the window is changed to %ux%u", s_window.client_w, s_window.client_h);
    /* The user turns to another window, and comes back. */
    g_front = NULL; g_monitor = 0; g_old_buffers = 1; shows("another window", 1, 0, 0); shows("another window still", 1, 0, 0);
    g_front = hwnd; shows("back", 1, 0, 1);
    /* DXGI takes the monitor after the check: one frame is lost, not the game. */
    g_late = 1; g_front = NULL; { const unsigned l = g_lost; frame(); bench_present(); if (g_lost != l + 1) FAIL("the late loss was not seen"); }
    shows("after a lost frame", 1, 0, 0);
    /* DXGI says no: once, until the window is activated again. */
    g_front = hwnd; g_refuse = 1; g_asked = 0; for (int i = 0; i < 3; i++) shows("refused", 1, 0, 0);
    if (g_asked != 1) FAIL("asked %d times after a no", g_asked);
    g_refuse = 0; SendMessageA(hwnd, WM_ACTIVATEAPP, FALSE, 0); shows("refused still", 1, 0, 0);
    SendMessageA(hwnd, WM_ACTIVATEAPP, TRUE, 0); shows("asked again", 1, 0, 1);
    /* To borderless and to a normal window of the size it had. */
    mode("borderless"); if (g_monitor) FAIL("borderless keeps the monitor");
    shows("borderless again", 1, 0, 0);
    mode("exclusive"); shows("exclusive for the last time", 1, 0, 1);
    mode("windowed"); if (g_monitor) FAIL("a normal window keeps the monitor");
    if (s_window.client_w != window.w || s_window.client_h != window.h) FAIL("back to a window: %ux%u, not %ux%u", s_window.client_w, s_window.client_h, window.w, window.h);
    if (!(GetWindowLongPtrA(hwnd, GWL_STYLE) & WS_CAPTION)) FAIL("back to a window: no caption");
    /* The user takes another shape: the window follows, now and after fullscreen. */
    rsx_d3d12_set_aspect("16:9"); window_service(); client(480, 270);
    rsx_d3d12_set_aspect("32:9"); window_service();
    if (s_window.client_w != 960 || s_window.client_h != 270) FAIL("a window of 32:9: %ux%u", s_window.client_w, s_window.client_h);
    mode("borderless"); rsx_d3d12_set_aspect("16:9"); window_service();
    if (s_window.client_w != W.w || s_window.client_h != W.h) FAIL("fullscreen in another shape: %ux%u", s_window.client_w, s_window.client_h);
    mode("windowed");
    if (s_window.client_w != 480 || s_window.client_h != 270) FAIL("back in another shape: %ux%u", s_window.client_w, s_window.client_h);
    /* A monitor too narrow for a shape: fewer lines, and the next shape gets the chosen ones back, also when the
     * window was maximised or fullscreen for a while. */
    screen(0, 0, 700, 500); rsx_d3d12_set_aspect("32:9"); window_service();
    const u32 less_w = s_window.client_w, less_h = s_window.client_h;
    if (less_w > 700 || less_h > 197 || !NEAR(less_w * 9.0 / 32, less_h, 1)) FAIL("32:9 on a narrow monitor: %ux%u", less_w, less_h);
    SendMessageA(hwnd, WM_SIZE, SIZE_MAXIMIZED, MAKELPARAM(700, 460)); SendMessageA(hwnd, WM_SIZE, SIZE_RESTORED, MAKELPARAM(less_w, less_h));
    mode("borderless"); mode("windowed");
    if (s_window.client_w != less_w || s_window.client_h != less_h) FAIL("32:9 after fullscreen: %ux%u", s_window.client_w, s_window.client_h);
    rsx_d3d12_set_aspect("16:9"); window_service();
    if (s_window.client_w != 480 || s_window.client_h != 270) FAIL("the chosen lines are lost: %ux%u", s_window.client_w, s_window.client_h);
    /* Lines that the user chose in the narrow shape hold. */
    rsx_d3d12_set_aspect("32:9"); window_service(); client(600, 150);
    rsx_d3d12_set_aspect("16:9"); window_service();
    if (s_window.client_w != 267 || s_window.client_h != 150) FAIL("the new lines are lost: %ux%u", s_window.client_w, s_window.client_h);
    g_screen = (RECT){0};
    /* The end, in exclusive fullscreen: the user closes the window, or the program ends. */
    mode("exclusive"); frame(); bench_present(); if (!g_monitor) FAIL("no monitor at the end");
    if (window.w == window.h * 16 / 9) {
        SendMessageA(hwnd, WM_CLOSE, 0, 0);
        if (g_monitor || !s_d3d.window_closed || IsWindow(hwnd)) FAIL("the closed window keeps the monitor");
    } else {
        rsx_d3d12_backend_shutdown();
        if (g_monitor || s_d3d.swap_chain) FAIL("the program ends and keeps the monitor");
    }
    printf("real window on a monitor of %ux%u: %d failures\n", W.w, W.h, g_failed);
}

static void samples(const char* text) { g_samples = text && !strncmp(text, "none", 4) ? 1 : 2; }
int main(int argc, char** argv)
{
    char aa[2][8] = {{0}}; const char* const choices = getenv("BENCH_AA");
    if (choices && sscanf(choices, "%7[^,],%7s", aa[0], aa[1]) != 2) return 2;
    samples(getenv("RSX_POST_AA"));
    char** const now = argv + 1, **const later = argv + 7;
    if (argc != 13 || !wanted(now)) return 2;
    if (strcmp(now[2], "-") && !strcmp(now[3], "-")) rsx_d3d12_allow_window_change();   /* else RSX_ASPECT is set */
    bench_start(DW, DH); build();
    for (u32 y = 0; y < DH; y++) for (u32 x = 0; x < DW; x++) be32(LOCAL + T_FILL + y * 1280u + x * 4u, ramp(x, y));
    if (strcmp(now[2], "-")) client(W.w, W.h);
    round_of("start");
    shared_surfaces();
    if (rsx_d3d12_set_res_scale("1.3") != -1 || rsx_d3d12_set_res_scale("off") != -1 || rsx_d3d12_set_shadow_scale("0") != -1 || rsx_d3d12_set_aspect("1:1") != -1) FAIL("a bad value is taken");
    /* These two switches copy pixels of the title to the display: the start refuses a scale, and so does the change. */
    static const char* const copies[] = {"GCM_COMPOSITE_RT", "GCM_GUEST_FB"};
    for (int i = 0; i < 2; i++) {
        _putenv_s(copies[i], "0");
        if (rsx_d3d12_set_res_scale("2") != -1 || rsx_d3d12_set_res_scale("1") != 0) FAIL("%s: the change does not follow the start", copies[i]);
        _putenv_s(copies[i], "");
    }
    const int fit = s_window.fit;
    s_window.fit = 0;                                     /* the start does this with the two switches */
    if (rsx_d3d12_set_display_mode("borderless") != -1 || rsx_d3d12_set_aspect("21:9") != -1) FAIL("a window that the start refused");
    s_window.fit = fit;
    if (rsx_d3d12_set_res_scale(later[0]) || rsx_d3d12_set_shadow_scale(later[1]) || !wanted(later)) return 2;
    if (strcmp(later[3], "-") && rsx_d3d12_set_aspect(later[3])) return 2;
    window_service();
    if (strcmp(later[2], "-")) client(W.w, W.h);
    if (choices) { if (rsx_d3d12_set_post_aa(aa[0])) return 2; samples(aa[0]); }
    round_of("changed");
    shared_surfaces();
    if (choices) { if (rsx_d3d12_set_post_aa(aa[1])) return 2; samples(aa[1]); round_of("another smoothing"); shared_surfaces(); }
    /* the shape of the title: the picture, or what the window shows of it when a ratio makes odd columns */
    const int same = P.w * DH == P.h * DW || R.w * DH == R.h * DW;
    const float aspect = rsx_d3d12_picture_aspect(), want = same ? 0.0f : (float)R.w / (float)R.h;
    if (aspect != want) FAIL("the camera of the title gets %g, want %g", aspect, want);
    if (s_d3d.hwnd && s_window.fit) real_window();
    return g_failed ? 1 : 0;
}
