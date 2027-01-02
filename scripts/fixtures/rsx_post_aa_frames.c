/* RSX_POST_AA in frames of the complete backend: the finished picture goes to
 * the display smoothed, and nothing else changes. Argument: the filter (fxaa or
 * smaa), or "off" when the switch must do nothing. */
#include "rsx_frame_bench.h"

#define DW 320u                 /* the display of the title */
#define DH 180u
#define T_PICTURE 0x02000000u   /* 180x320: the finished picture on its side */
#define T_OTHER   0x02A00000u   /* 200x120: a pass that reads the picture too */
#define T_HUD     0x02B00000u   /* 64x64: a texture of the HUD, drawn by the title */
#define T_SECOND  0x02C00000u   /* 320x180: a colour output beside the display */

static int g_failed;
#define FAIL(...) do { if (g_failed++ < 12) { fprintf(stderr, "FAIL "); fprintf(stderr, __VA_ARGS__); fputc('\n', stderr); } } while (0)

#define BLADES 24
static V g_blade[BLADES * 3];
static const float k_quad[6][2] = { {-1,-1},{1,-1},{1,1},{-1,-1},{1,1},{-1,1} };
static u32 g_scene, g_turn, g_quad, g_dot, g_scene2;
static void build(void)
{
    /* White blades on black: long edges at many angles. A second picture is the first one turned a little. */
    static V v[6 + BLADES * 3]; V s[6];
    for (int turn = 0; turn < 2; turn++) {
        u32 n = 0;
        for (int i = 0; i < 6; i++) v[n++] = (V){ { k_quad[i][0], k_quad[i][1], 0, 1 }, { 0, 0, 0, 1 }, {0} };
        for (int i = 0; i < BLADES; i++) {
            const float a = 6.2831853f * (float)i / BLADES + 0.05f + 0.1f * (float)turn, r = 0.95f, d = 0.055f;
            g_blade[i * 3 + 0] = (V){ { 0.25f * cosf(a), 0.25f * sinf(a), 0, 1 }, { 1, 1, 1, 1 }, {0} };
            g_blade[i * 3 + 1] = (V){ { r * cosf(a) - d * sinf(a), r * sinf(a) + d * cosf(a), 0, 1 }, { 1, 1, 1, 1 }, {0} };
            g_blade[i * 3 + 2] = (V){ { r * cosf(a) + d * sinf(a), r * sinf(a) - d * cosf(a), 0, 1 }, { 1, 1, 1, 1 }, {0} };
        }
        memcpy(v + n, g_blade, sizeof g_blade);
        if (turn) g_scene2 = mesh(v, 6 + BLADES * 3); else g_scene = mesh(v, 6 + BLADES * 3);
    }
    for (int i = 0; i < 6; i++) s[i] = (V){ { k_quad[i][0], k_quad[i][1], 0, 1 }, { 1, 1, 1, 1 }, { .5f - k_quad[i][1] * .5f, .5f - k_quad[i][0] * .5f, 0, 1 } };
    g_turn = mesh(s, 6);        /* turns the picture upright */
    for (int i = 0; i < 6; i++) s[i] = (V){ { k_quad[i][0], k_quad[i][1], 0, 1 }, { 1, 1, 1, 1 }, { k_quad[i][0] * .5f + .5f, .5f - k_quad[i][1] * .5f, 0, 1 } };
    g_quad = mesh(s, 6);
    /* A HUD element: a checkerboard of single pixels of the title, 32 x 32 of them at (16, 16). */
    for (int i = 0; i < 6; i++) {
        const float u = k_quad[i][0] * .5f + .5f, w = k_quad[i][1] * .5f + .5f;
        s[i] = (V){ { (16 + 32 * u) / DW * 2 - 1, 1 - (16 + 32 * w) / DH * 2, 0, 1 }, { 1, 1, 1, 1 }, { u, w, 0, 1 } };
    }
    g_dot = mesh(s, 6);
}
static void picture(u32 scene) { target(T_PICTURE, 180, 320, 8, 0, 720, 0); depth(0, 0); draw(scene, 6 + BLADES * 3, FP_COL); }
static void show(void) { target(0, DW, DH, 8, 0, 1280, 0); depth(0, 0); texture(T_PICTURE, 180, 320, 0xA5, 720, 1, 0); draw(g_turn, 6, FP_TEX); }
static void other(void) { target(T_OTHER, 200, 120, 8, 0, 800, 0); texture(T_PICTURE, 180, 320, 0xA5, 720, 0, 0); draw(g_quad, 6, FP_TEX); }
static void hud(void) { target(0, DW, DH, 8, 0, 1280, 0); texture(T_HUD, 32, 32, 0xA5, 128, 0, 0); draw(g_dot, 6, FP_TEX); }

static const u8* at(const Pic* p, u32 x, u32 y) { return p->px + (size_t)y * p->pitch + (size_t)x * p->bpp; }
/* The share of white of the pixel (x, y) of the picture: 16 x 16 points. */
static double covered(u32 x, u32 y, u32 w, u32 h)
{
    int white = 0;
    for (int j = 0; j < 16; j++) for (int i = 0; i < 16; i++) {
        const double px = (x + (i + .5) / 16) / w * 2 - 1, py = 1 - (y + (j + .5) / 16) / h * 2;
        for (int b = 0; b < BLADES; b++) {
            const V* t = g_blade + b * 3; int neg = 0, pos = 0;
            for (int e = 0; e < 3; e++) {
                const float* a = t[e].p, *c = t[(e + 1) % 3].p;
                if ((c[0] - a[0]) * (py - a[1]) - (c[1] - a[1]) * (px - a[0]) < 0) neg = 1; else pos = 1;
            }
            if (!(neg && pos)) { white++; break; }
        }
    }
    return white / 256.0;
}
static void check(const char* name, const Pic* back, const Pic* pic, const Pic* oth, int on)
{
    double raw = 0, seen = 0; u32 changed = 0, edges = 0;
    for (u32 y = 0; y < pic->h; y++) for (u32 x = 0; x < pic->w; x++) {
        const u32 bx = pic->h - 1 - y, by = x;            /* the display shows the picture turned */
        const u32 hx = bx * DW / back->w, hy = by * DH / back->h;
        if (hx >= 16 && hx < 48 && hy >= 16 && hy < 48) continue;          /* the HUD */
        const int p = at(pic, x, y)[0], b = at(back, bx, by)[0];
        if (p != 0 && p != 255) FAIL("%s: the picture itself has a grey pixel (%u,%u) = %d", name, x, y, p);
        if (x < 1 || y < 1 || x + 1 >= pic->w || y + 1 >= pic->h) continue;
        int same = 1;
        for (int j = -1; j <= 1; j++) for (int i = -1; i <= 1; i++) same &= at(pic, (u32)((int)x + i), (u32)((int)y + j))[0] == p;
        if (same && b != p) FAIL("%s: a flat pixel (%u,%u) changed: %d is %d", name, x, y, p, b);
        if (same) continue;
        edges++;
        changed += b != p;
        const double want = covered(x, y, pic->w, pic->h);
        raw += (p / 255.0 - want) * (p / 255.0 - want); seen += (b / 255.0 - want) * (b / 255.0 - want);
    }
    fprintf(stderr, "[bench] %s: %u edge pixels, %u changed, error %.1f before, %.1f after\n", name, edges, changed, raw, seen);
    if (edges < 3000) FAIL("%s: %u edge pixels", name, edges);
    const double limit = s_post_aa_switch & POST_AA_SMAA ? 0.2 : 0.3;
    if (on ? seen > raw * limit || changed < edges / 3 : changed != 0) FAIL("%s: the edges: error %.1f before, %.1f after, %u changed", name, raw, seen, changed);
    for (u32 y = 16 * back->h / DH; y < 48 * back->h / DH; y++) for (u32 x = 16 * back->w / DW; x < 48 * back->w / DW; x++) {
        const double u = (x + .5) * DW / back->w, w = (y + .5) * DH / back->h;
        if (fabs(u - floor(u + .5)) < 1e-4 || fabs(w - floor(w + .5)) < 1e-4) continue;   /* on the border of two texels */
        const u32 tx = (u32)u - 16, ty = (u32)w - 16;
        if (at(back, x, y)[0] != ((tx + ty) & 1 ? 255 : 0)) FAIL("%s: HUD (%u,%u) = %d", name, x, y, at(back, x, y)[0]);
    }
    for (u32 y = 0; y < 120; y++) for (u32 x = 0; x < 200; x++) if (at(oth, x, y)[0] != 0 && at(oth, x, y)[0] != 255)
        FAIL("%s: another pass reads a smoothed pixel (%u,%u) = %d", name, x, y, at(oth, x, y)[0]);
}

static void one(const char* name, u32 scene, int on, u32 passes)
{
    const u64 before = s_post_aa_passes;
    picture(scene); other(); show(); hud(); bench_present();
    const Pic back = grab_back(), pic = grab_rt(T_PICTURE), oth = grab_rt(T_OTHER);
    /* g_blade holds the second picture: build() leaves it there. */
    if (scene == g_scene2) check(name, &back, &pic, &oth, on);
    if (s_post_aa_passes - before != passes) FAIL("%s: %llu passes, want %u", name, (unsigned long long)(s_post_aa_passes - before), passes);
    const char* dir = getenv("BENCH_PICTURES");
    if (dir) { char f[512]; snprintf(f, sizeof f, "%s/%s.bmp", dir, name); cap_write_bmp(f, back.px, back.w, back.h, back.pitch, 28); }
}
int main(int argc, char** argv)
{
    if (argc != 2) return 2;
    const int on = strcmp(argv[1], "off") != 0;
    bench_start(DW, DH); build();
    for (u32 y = 0; y < 32; y++) for (u32 x = 0; x < 32; x++) be32(LOCAL + T_HUD + y * 128u + x * 4u, (x + y) & 1 ? 0xFFFFFFFFu : 0xFF000000u);
    /* The first batch: draws with the same textures share one table (later batches have small viewports, which
     * turns that off). Another pass reads the picture as it was drawn, and a clear between two reads counts as a change. */
    u64 before = s_post_aa_passes;
    picture(g_scene2); other(); show(); target(T_PICTURE, 180, 320, 8, 0, 720, 0); clear(0xFF404040u, 0xFFFFFF00u, 0xF3u); show(); bench_present();
    {
        const Pic back = grab_back(), oth = grab_rt(T_OTHER);
        if (at(&back, 200, 100)[0] != 0x40) FAIL("a clear between two reads: %d on the display", at(&back, 200, 100)[0]);
        for (u32 y = 0; y < 120; y++) for (u32 x = 0; x < 200; x++) if (at(&oth, x, y)[0] != 0 && at(&oth, x, y)[0] != 255)
            FAIL("shared table: another pass reads a smoothed pixel (%u,%u)", x, y);
    }
    if (s_post_aa_passes - before != (on ? 2u : 0u)) FAIL("a clear: %llu passes", (unsigned long long)(s_post_aa_passes - before));
    one("first", g_scene, on, on ? 1 : 0);
    one("second", g_scene2, on, on ? 1 : 0);
    /* Two reads of one state of the picture: one pass. The HUD between them keeps the draw merge from making them one. */
    before = s_post_aa_passes;
    picture(g_scene2); show(); hud(); show(); hud(); bench_present();
    if (s_post_aa_passes - before != (on ? 1u : 0u)) FAIL("two reads: %llu passes", (unsigned long long)(s_post_aa_passes - before));
    /* The picture changes between two reads: two passes, and the display shows the second one. */
    before = s_post_aa_passes;
    picture(g_scene); show(); picture(g_scene2); other(); show(); hud(); bench_present();
    { const Pic back = grab_back(), pic = grab_rt(T_PICTURE), oth = grab_rt(T_OTHER); check("changed", &back, &pic, &oth, on); }
    if (s_post_aa_passes - before != (on ? 2u : 0u)) FAIL("a change: %llu passes", (unsigned long long)(s_post_aa_passes - before));
    /* A draw with a second colour output that it reads: that one is no finished picture. It stays a target. (The
     * texture is named on its side: one with the sides of the display reads the copy of the display.) */
    before = s_post_aa_passes;
    picture(g_scene2); target(T_SECOND, DW, DH, 8, 0, 1280, 0); clear(0xFF404040u, 0xFFFFFF00u, 0xF3u);
    target(0, DW, DH, 8, 0, 1280, 0); m(NV4097_SET_SURFACE_COLOR_BOFFSET, T_SECOND); m(NV4097_SET_SURFACE_PITCH_B, 1280); m(NV4097_SET_SURFACE_COLOR_TARGET, 0x13);
    texture(T_SECOND, DH, DW, 0xA5, 1280, 0, 0); draw(g_quad, 6, FP_TEX); bench_present();
    {
        const Pic back = grab_back(), second = grab_rt(T_SECOND);
        if (at(&back, 200, 100)[0] != 0x40) FAIL("a second output: %d on the display", at(&back, 200, 100)[0]);
        if (!second.px || second.w != back.w) FAIL("a second output: no target");
    }
    if (s_post_aa_passes != before) FAIL("a second output: %llu passes", (unsigned long long)(s_post_aa_passes - before));
    /* The host turns it off and on, and changes the size of the picture. */
    const char *filter = strcmp(argv[1], "smaa") ? "fxaa" : "smaa", *second = strcmp(argv[1], "smaa") ? "smaa" : "fxaa";
    if (rsx_d3d12_set_post_aa("smaa4x") != -1) FAIL("an unknown filter is taken");
    rsx_d3d12_set_post_aa("0"); one("host off", g_scene2, 0, 0);
    rsx_d3d12_set_post_aa(filter); one("host on", g_scene2, 1, 1);
    /* The other filter takes over the same picture, and gives it back. */
    rsx_d3d12_set_post_aa(second); one("other filter", g_scene2, 1, 1);
    rsx_d3d12_set_post_aa(filter); one("first filter", g_scene2, 1, 1);
    /* Also on a picture that stands still: the copy of the other filter is not shown again. */
    before = s_post_aa_passes;
    rsx_d3d12_set_post_aa(second); show(); hud(); bench_present(); show(); hud(); bench_present();
    if (s_post_aa_passes - before != 1) FAIL("a picture that stands still: %llu passes", (unsigned long long)(s_post_aa_passes - before));
    rsx_d3d12_set_post_aa(filter);
    static const struct { const char* text; int value; } choices[] = { {"0", 0}, {"none", 2}, {"fxaa", 1}, {"fxaa-only", 3}, {"smaa", 4}, {"smaa-only", 6} };
    for (int i = 0; i < 6; i++) if (post_aa_parse(choices[i].text) != choices[i].value) FAIL("RSX_POST_AA=%s is %d", choices[i].text, post_aa_parse(choices[i].text));
    rsx_d3d12_set_res_scale("1.5"); one("larger", g_scene2, 1, 1);
    rsx_d3d12_set_res_scale("0.75"); one("smaller", g_scene2, 1, 1);
    /* The target of the picture is made again and nobody shows it: its copy must not wait for the next
     * resource at the old address. The old targets stay alive here, so that no new one can have their address. */
    ID3D12Resource* old[256]; unsigned olds = 0;
    for (int k = 0; k < s_d3d.off_rt_cap && olds < 256; k++) if (s_d3d.off_rt[k].res) {
        old[olds] = s_d3d.off_rt[k].res; old[olds]->lpVtbl->AddRef(old[olds]); olds++;
    }
    rsx_d3d12_set_res_scale("2"); picture(g_scene2); other(); hud(); bench_present();
    for (unsigned i = 0; i < POST_AA_CAPACITY; i++) {
        int live = !s_post_aa[i].src;
        for (int k = 0; k < s_d3d.off_rt_cap; k++) live |= s_d3d.off_rt[k].res == s_post_aa[i].src;
        if (!live) FAIL("copy %u names a target that is gone", i);
    }
    while (olds) { olds--; old[olds]->lpVtbl->Release(old[olds]); }
    one("twice", g_scene2, 1, 1);
    printf("%s: %d failures\n", argv[1], g_failed);
    return g_failed ? 1 : 0;
}
