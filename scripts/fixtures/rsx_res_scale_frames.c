/* The scale of the render targets (rsx_res_scale.h) in frames of the complete
 * backend: each target is compared pixel by pixel with what the authored
 * geometry gives at the centre of that pixel. Arguments: the scale of the
 * picture and of the shadow map at the start (the text of RSX_RES_SCALE and
 * RSX_SHADOW_SCALE), and the two that the host chooses while the title runs.
 *
 * The passes stand in the order of a frame of the title. As there, a pass that
 * needs no colour target or no depth buffer of its own names one address for
 * both: the shadow map, the depth passes before and after the scene, the small
 * picture, the height map and the resolve. */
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
#define T_SHARED  0x03400000u   /* 512x512: with two depth buffers in a frame */
#define Z_OTHER   0x03500000u
#define T_LARGE   0x03600000u   /* 320x180, and a target of 64x64 with the same depth buffer */
#define Z_BOTH    0x03680000u
#define T_LITTLE  0x036C0000u

static rsx_res_scale S, H;      /* the picture, the shadow map */
static rsx_res_scale B = {1, 1};   /* the picture before the host chose S */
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
}

/* ---- the checks ---- */
static const u8* at(const Pic* p, u32 x, u32 y) { return p->px + (size_t)y * p->pitch + (size_t)x * p->bpp; }
static int size(const char* name, const Pic* p, u32 w, u32 h, rsx_res_scale s)
{
    const u32 pw = w * s.num / s.den, ph = h * s.num / s.den;
    if (p->px && p->w == pw && p->h == ph) return 1;
    FAIL("%s: %ux%u, want %ux%u", name, p->w, p->h, pw, ph);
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
    if (!size("scene", p, 360, 320, S)) return;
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
static void check_wpos(const Pic* p, u32 w, u32 h, rsx_res_scale s)
{
    if (!size("wpos", p, w, h, s)) return;
    const double k = (double)s.num / s.den;
    for (u32 y = 0; y < p->h; y++) for (u32 x = 0; x < p->w; x++) {
        const float* c = (const float*)at(p, x, y);
        if (!NEAR(c[0], (x + .5) / k, 1e-3) || !NEAR(c[1], (y + .5) / k, 1e-3) || c[3] != 1.0f)
            FAIL("wpos (%u,%u) = %g %g", x, y, c[0], c[1]);
    }
}
/* The texel of a nearest read at pos, in texels. 0: on the border of two. */
static int texel(double pos, u32* out) { *out = (u32)pos; return fabs(pos - floor(pos + .5)) > 1e-4; }
static void check_reads(const Pic* little, const Pic* depth, const Pic* alias, const Pic* lit, const Pic* scene)
{
    const rsx_res_scale one = {1, 1};
    if (size("small", little, 80, 45, one))
        for (u32 y = 0; y < 45; y++) for (u32 x = 0; x < 80; x++) {
            u32 sx, sy; if (!texel((x + .5) / 80 * scene->w, &sx) || !texel((y + .5) / 45 * scene->h, &sy)) continue;
            if (memcmp(at(little, x, y), at(scene, sx, sy), 3)) FAIL("little (%u,%u) is not the scene at (%u,%u)", x, y, sx, sy);
        }
    if (size("depth", depth, 200, 120, one))
        for (u32 y = 0; y < 120; y++) for (u32 x = 0; x < 200; x++) {
            u32 sx, sy; if (!texel((x + .5) / 200 * scene->w, &sx) || !texel((y + .5) / 120 * scene->h, &sy)) continue;
            const double d = depth_at((sx + .5) / scene->w * 2 - 1, 1 - (sy + .5) / scene->h * 2);
            if (d >= 0 && !NEAR(at(depth, x, y)[0], d * 255, 1)) FAIL("depth (%u,%u) = %u, want %.0f", x, y, at(depth, x, y)[0], d * 255);
        }
    if (size("alias", alias, 200, 120, one))   /* the packed copy has the size of the title */
        for (u32 y = 0; y < 120; y++) for (u32 x = 0; x < 200; x++) {
            u32 gx, gy; if (!texel((x + .5) / 200 * 360, &gx) || !texel((y + .5) / 120 * 320, &gy)) continue;
            const u32 sx = rsx_res_scale_pick_at(S, gx), sy = rsx_res_scale_pick_at(S, gy);
            const double d = depth_at((sx + .5) / scene->w * 2 - 1, 1 - (sy + .5) / scene->h * 2);
            if (d >= 0 && !NEAR(at(alias, x, y)[3], d * 256 - .5, 1.01)) FAIL("alias (%u,%u) = %u, want %.0f", x, y, at(alias, x, y)[3], d * 256);
        }
    if (size("lit", lit, 200, 120, one)) {
        const u32 n = 512u * H.num / H.den; u32 dark = 0;
        for (u32 y = 0; y < 120; y++) for (u32 x = 0; x < 200; x++) {
            u32 sx, sy; if (!texel((x + .5) / 200 * n, &sx) || !texel((y + .5) / 120 * n, &sy)) continue;
            const int s = side(g_shade, (sx + .5) / n * 2 - 1, 1 - (sy + .5) / n * 2);
            if (s >= 0 && !NEAR(at(lit, x, y)[0], s ? 102 : 255, 1)) FAIL("lit (%u,%u) = %u", x, y, at(lit, x, y)[0]);
            dark += s == 1;
        }
        if (dark < 1000) FAIL("lit: %u dark pixels", dark);
    }
}
static void check_picture(const Pic* resolve, const Pic* back, const Pic* scene)
{
    if (size("resolve", resolve, 180, 320, S))
        for (u32 y = 0; y < resolve->h; y++) for (u32 x = 0; x < resolve->w; x++)
            for (u32 c = 0; c < 3; c++)
                if (!NEAR(at(resolve, x, y)[c], (at(scene, 2 * x, y)[c] + at(scene, 2 * x + 1, y)[c]) / 2.0, 1.01)) FAIL("resolve (%u,%u)", x, y);
    if (size("back", back, DW, DH, S))
        for (u32 y = 0; y < back->h; y++) for (u32 x = 0; x < back->w; x++)
            for (u32 c = 0; c < 3; c++)
                if (!NEAR(at(back, x, y)[c], at(resolve, y, resolve->h - 1 - x)[c], 1)) FAIL("back (%u,%u)", x, y);
}
/* The pixel of the title whose colour a host pixel has: from the guest picture,
 * by way of the target that had the scale B. */
static u32 origin(u32 x, u32 side_length)
{
    const u32 g = rsx_res_scale_spread_at(S, x, side_length);
    return rsx_res_scale_spread_at(B, rsx_res_scale_pick_at(B, g), side_length);
}
static void check_fill(const Pic* p)
{
    if (!size("fill", p, DW, DH, S)) return;
    const double k = (double)S.num / S.den;
    for (u32 y = 0; y < p->h; y++) for (u32 x = 0; x < p->w; x++) {
        const double gx = (x + .5) / k, gy = (y + .5) / k; const u8* c = at(p, x, y);
        const u32 want = gx > 40 && gx < 140 && gy > 20 && gy < 80 ? 0xFFFFFFFFu : ramp(origin(x, DW), origin(y, DH));
        if (c[0] != (want >> 16 & 255) || c[1] != (want >> 8 & 255) || c[2] != (want & 255)) FAIL("fill (%u,%u) = %u %u %u", x, y, c[0], c[1], c[2]);
    }
}
/* The CPU reads the scene: one host pixel for each pixel of the title. */
static void check_guest(const Pic* scene, const char* how)
{
    for (u32 y = 0; y < 320; y++) for (u32 x = 0; x < 360; x++) {
        const u8* g = vm_base + LOCAL + T_SCENE + y * 1440u + x * 4u;
        const u8* h = at(scene, rsx_res_scale_pick_at(S, x), rsx_res_scale_pick_at(S, y));
        if (g[0] != h[3] || g[1] != h[0] || g[2] != h[1] || g[3] != h[2]) FAIL("%s: guest (%u,%u) = %02X%02X%02X%02X", how, x, y, g[0], g[1], g[2], g[3]);
    }
}

/* The scale of each target follows what it is, whatever address its depth buffer has. */
static void check_targets(void)
{
    const rsx_res_scale one = {1, 1};
    const struct { const char* name; u32 off; rsx_res_scale s; } want[] = {
        {"scene", T_SCENE, S}, {"depth pass", Z_SCENE, S}, {"resolve", T_RESOLVE, S}, {"shadow map", T_SHADOW, H},
        {"small", T_SMALL, one}, {"height map", T_HEIGHT, one}, {"lit", T_LIT, one} };
    for (u32 i = 0; i < sizeof want / sizeof want[0]; i++) {
        const int slot = off_rt_find(want[i].off);
        if (slot < 0) FAIL("%s: no target", want[i].name);
        else if (!rsx_res_scale_same(s_d3d.off_rt[slot].scale, want[i].s))
            FAIL("%s: scale %u/%u, want %u/%u", want[i].name, s_d3d.off_rt[slot].scale.num, s_d3d.off_rt[slot].scale.den, want[i].s.num, want[i].s.den);
    }
}
/* The depth buffer of the scaled picture has the size that its passes ask for, whatever it had before. That
 * of the shadow map has one size at each scale: the text of the programs that read it holds the size. */
static const rsx_d3d12_depth_surface* depth_buffer(u32 off)
{
    for (u32 i = 0; i < s_d3d.depth_cache.count; i++)
        if (s_d3d.depth_cache.surfaces[i].offset == off) return &s_d3d.depth_cache.surfaces[i];
    fprintf(stderr, "FAIL no depth buffer 0x%08X\n", off); exit(1);
}
static void check_depth_size(void)
{
    const rsx_d3d12_depth_surface* z = depth_buffer(Z_SCENE), *s = depth_buffer(T_SHADOW);
    const int on = rsx_res_scale_on(S);
    if (!rsx_res_scale_same(z->scale, S) || z->width != (on ? 360u : 2048u) || z->height != (on ? 320u : 2048u))
        FAIL("depth buffer of the scene: %ux%u pixels of the title at %u/%u", z->width, z->height, z->scale.num, z->scale.den);
    if (!rsx_res_scale_same(s->scale, H) || s->width != 2048 || s->height != 2048)
        FAIL("depth buffer of the shadow map: %ux%u pixels of the title at %u/%u", s->width, s->height, s->scale.num, s->scale.den);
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
        depth(0, 0); bench_present();
    }
    const int shared = off_rt_find(T_SHARED), large = off_rt_find(T_LARGE), little = off_rt_find(T_LITTLE);
    if (shared < 0 || large < 0 || little < 0) { FAIL("shared surfaces: a target is missing"); return; }
    if (!rsx_res_scale_same(s_d3d.off_rt[shared].scale, H) || !rsx_res_scale_same(depth_buffer(T_SHARED)->scale, H) ||
        !rsx_res_scale_same(depth_buffer(Z_OTHER)->scale, H)) FAIL("the target with two depth buffers has not the scale of the shadow map");
    if (!rsx_res_scale_same(s_d3d.off_rt[large].scale, S) || !rsx_res_scale_same(s_d3d.off_rt[little].scale, S) ||
        !rsx_res_scale_same(depth_buffer(Z_BOTH)->scale, S)) FAIL("the depth buffer of two targets has not the scale of the picture");
    const Pic p = grab_rt(T_SHARED);
    if (!size("shared", &p, 512, 512, H)) return;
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
    frame(); bench_present();
    const ID3D12Resource* const z = depth_buffer(Z_SCENE)->resource, *const s = depth_buffer(T_SHADOW)->resource;
    frame(); bench_present();
    if (depth_buffer(Z_SCENE)->resource != z || depth_buffer(T_SHADOW)->resource != s) FAIL("a frame makes a depth buffer again");
    const Pic scene = grab_rt(T_SCENE), wpos = grab_rt(T_WPOS), wpos1 = grab_rt(T_WPOS1), little = grab_rt(T_SMALL), dep = grab_rt(T_DEPTH), alias = grab_rt(T_ALIAS),
              lit = grab_rt(T_LIT), resolve = grab_rt(T_RESOLVE), fill = grab_rt(T_FILL), back = grab_back();
    const rsx_res_scale one = {1, 1};
    check_scene(&scene); check_wpos(&wpos, 360, 320, S); check_wpos(&wpos1, 200, 120, one); check_reads(&little, &dep, &alias, &lit, &scene); check_picture(&resolve, &back, &scene); check_fill(&fill); check_targets(); check_depth_size();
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
    printf("%s: picture %u/%u, shadow map %u/%u: %d failures\n", name, S.num, S.den, H.num, H.den, g_failed);
}

int main(int argc, char** argv)
{
    if (argc != 5 || rsx_res_scale_parse(argv[1], &S) < 0 || rsx_res_scale_parse(argv[2], &H) < 0) return 2;
    bench_start(DW, DH); build();
    for (u32 y = 0; y < DH; y++) for (u32 x = 0; x < DW; x++) be32(LOCAL + T_FILL + y * 1280u + x * 4u, ramp(x, y));
    round_of("start");
    shared_surfaces();
    if (rsx_d3d12_set_res_scale("1.3") != -1 || rsx_d3d12_set_shadow_scale("0") != -1) FAIL("a bad scale is taken");
    /* These two switches copy pixels of the title to the display: the start refuses a scale, and so does the change. */
    static const char* const copies[] = {"GCM_COMPOSITE_RT", "GCM_GUEST_FB"};
    for (int i = 0; i < 2; i++) {
        _putenv_s(copies[i], "0");
        if (rsx_d3d12_set_res_scale("2") != -1 || rsx_d3d12_set_res_scale("1") != 0) FAIL("%s: the change does not follow the start", copies[i]);
        _putenv_s(copies[i], "");
    }
    if (rsx_d3d12_set_res_scale(argv[3]) || rsx_d3d12_set_shadow_scale(argv[4])) return 2;
    B = S;
    rsx_res_scale_parse(argv[3], &S); rsx_res_scale_parse(argv[4], &H);
    round_of("changed"); shared_surfaces();
    return g_failed ? 1 : 0;
}
