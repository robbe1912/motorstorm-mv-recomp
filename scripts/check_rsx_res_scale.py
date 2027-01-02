"""RSX_RES_SCALE and RSX_SHADOW_SCALE: render targets with more or fewer pixels than the title asked for.
RSX_DISPLAY_MODE and RSX_ASPECT: the picture in a window of any size, in its own or another shape.

1. The arithmetic of rsx_res_scale.h and rsx_window_fit.h and the program scan of rsx_fp_wpos.h, on every host.
2. On Windows: frames of the complete backend on the software adapter (scripts/fixtures/rsx_res_scale_frames.c), at
   five pairs of scales and in fourteen windows, and again after the host or the user chose others while the frames run.
   Each target is compared pixel by pixel with the authored geometry: the scene, the window position on a scaled and on
   an unscaled target, reads of colour, depth, packed depth and a shadow map, a target that reads itself, the final
   picture, the window around it, the first fill from guest memory and both ways back to it. The same windows once
   more as real ones that stay hidden, in each display mode. The monitor never changes: stand-ins of the functions of
   DXGI that hand it out follow the documented rules, and take it away as Windows does.
3. Broken variants of the source must fail."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent.parent
VENDOR = ROOT / 'vendor/ps3recomp'
VIDEO = VENDOR / 'libs/video'
UNITS = ('rsx_commands.c', 'rsx_dispatch.c', 'rsx_fp_decompiler.c', 'rsx_vp_decompiler.c', 'rsx_texture_layout.c',
         'rsx_vertex_fetch.c', 'rsx_vertex_compact.c', 'rsx_fps_stats.c', 'rsx_capture_event.c')
# At the start, then the choice of the host and the user while the title runs, each time: RSX_RES_SCALE,
# RSX_SHADOW_SCALE, the client of a fitted window, RSX_ASPECT; and wanted: the pixels that the display of 320 x 180 is
# drawn with, and the picture in the window.
SCALES = (
    ((None, None, None, None, '320x180', '320x180+0+0'), ('2', '2', None, None, '640x360', '640x360+0+0')),
    (('1', '1', None, None, '320x180', '320x180+0+0'), ('0.5', '1', None, None, '160x90', '160x90+0+0')),
    (('1.5', '2', None, None, '480x270', '480x270+0+0'), ('3', '0.5', None, None, '960x540', '960x540+0+0')),
    (('3', '0.5', None, None, '960x540', '960x540+0+0'), ('1', '1', None, None, '320x180', '320x180+0+0')),
    (('0.5', '4', None, None, '160x90', '160x90+0+0'), ('1.25', '1.5', None, None, '400x225', '400x225+0+0')),
    (('2', 'off', None, None, '640x360', '640x360+0+0'), ('1', '2', None, None, '320x180', '320x180+0+0')),   # no shadows: the map keeps its size
    (('1', '2', None, None, '320x180', '320x180+0+0'), ('1.5', 'off', None, None, '480x270', '480x270+0+0')),
)
WINDOWS = (
    (('1', '1', '480x270', None, '320x180', '480x270+0+0'), ('2', '1', '320x180', None, '640x360', '320x180+0+0')),
    (('1', '2', '640x270', '21:9', '426x180', '640x270+0+0'), ('2', '1', '600x200', '16:9', '640x360', '356x200+122+0')),
    (('1.5', '1', '320x400', None, '480x270', '320x180+0+110'), ('0.75', '1', '1000x200', '32:9', '480x135', '711x200+144+0')),
    (('0.5', '1', '320x400', '21:9', '210x90', '320x137+0+131'), ('2', '0.5', '344x144', '21:9', '860x360', '344x144+0+0')),
    (('1', '1', '240x180', '4:3', '240x180', '240x180+0+0'), ('1.5', '2', '500x200', '16:10', '432x270', '320x200+90+0')),
    (('10/9', '1', '320x200', '16:10', '320x200', '320x200+0+0'), ('10/9', '1.5', '400x225', '16:9', '356x200', '400x225+0+0')),
    (('5/7', '1', '320x180', None, '230x129', '320x180+0+0'), ('7/9', '1', '400x225', '16:9', '248x140', '400x225+0+0')),
)

# RSX_POST_AA at the start, with the second scale, and alone after it.
AA = tuple({'RSX_POST_AA': start, 'BENCH_AA': later} for start, later in (('none', '0,none'), ('0', 'none,0'), ('none', 'none,none')))

UNIT = r'''
#include <stdio.h>
#include <stdlib.h>
#include "rsx_res_scale.h"
#include "rsx_fp_wpos.h"
#include "rsx_window_fit.h"
#define CHECK(c) do { if (!(c)) { fprintf(stderr, "FAIL line %d: %s\n", __LINE__, #c); return 1; } } while (0)

static void word(uint8_t* p, uint32_t w) { p[0] = (uint8_t)(w >> 8); p[1] = (uint8_t)w; p[2] = (uint8_t)(w >> 24); p[3] = (uint8_t)(w >> 16); }
static void op(uint8_t* p, uint32_t input, uint32_t a, uint32_t b, uint32_t c, int branch, int end)
{ word(p, (0x01u << 24) | (input << 13) | (end ? 1u : 0u)); word(p + 4, a); word(p + 8, b | (branch ? 0x80000000u : 0u)); word(p + 12, c); }

int main(void)
{
    static const struct { const char* text; int result; uint32_t num, den; } parse[] = {
        {NULL, 0, 1, 1}, {"", 0, 1, 1}, {"1", 1, 1, 1}, {"1.0", 1, 1, 1}, {"1.00", 1, 1, 1}, {"0.5", 1, 1, 2}, {"0.50", 1, 1, 2},
        {"0.75", 1, 3, 4}, {"1.25", 1, 5, 4}, {"1.5", 1, 3, 2}, {"1.75", 1, 7, 4}, {"2", 1, 2, 1}, {"2.5", 1, 5, 2}, {"3", 1, 3, 1},
        {"3.75", 1, 15, 4}, {"4", 1, 4, 1}, {"4.00", 1, 4, 1},
        {"0", -1, 1, 1}, {"0.25", -1, 1, 1}, {"0.49", -1, 1, 1}, {"4.25", -1, 1, 1}, {"1.3", -1, 1, 1}, {"1.51", -1, 1, 1}, {"-2", -1, 1, 1},
        {"1,5", -1, 1, 1}, {" 2", -1, 1, 1}, {"2 ", -1, 1, 1}, {"2x", -1, 1, 1}, {"1.", -1, 1, 1}, {".", -1, 1, 1}, {"1.500", -1, 1, 1},
        {"10/9", 1, 10, 9}, {"800/720", 1, 10, 9}, {"1/2", 1, 1, 2}, {"4/1", 1, 4, 1}, {"9999/9998", 1, 9999, 9998}, {"1/1", 1, 1, 1},
        {"1/3", -1, 1, 1}, {"9/2", -1, 1, 1}, {"0/1", -1, 1, 1}, {"1/0", -1, 1, 1}, {"0/0", -1, 1, 1}, {"10/", -1, 1, 1}, {"/9", -1, 1, 1}, {"/", -1, 1, 1},
        {"10/9/2", -1, 1, 1}, {"1.5/2", -1, 1, 1}, {"10000/9999", -1, 1, 1}, {"10 /9", -1, 1, 1}, {"10/9 ", -1, 1, 1},
        {"1.5.0", -1, 1, 1}, {"10", -1, 1, 1}, {"200%", -1, 1, 1}, {"99999999999999999999", -1, 1, 1} };
    for (size_t i = 0; i < sizeof parse / sizeof parse[0]; i++) {
        rsx_res_ratio s = {9, 9};
        const int result = rsx_res_scale_parse(parse[i].text, &s);
        if (result != parse[i].result || s.num != parse[i].num || s.den != parse[i].den) {
            fprintf(stderr, "FAIL parse \"%s\": %d %u/%u\n", parse[i].text ? parse[i].text : "(unset)", result, s.num, s.den);
            return 1;
        }
    }
    for (uint32_t q = 2; q <= 16; q++) {
        char text[8]; rsx_res_ratio s;
        snprintf(text, sizeof text, "%u.%02u", q / 4, q % 4 * 25);
        CHECK(rsx_res_scale_parse(text, &s) == 1 && s.num * 4 == q * s.den);
        CHECK(rsx_res_scale_on(rsx_res_scale_even(s)) == (q != 4) && rsx_res_scale_factor(s) == (float)q / 4.0f);
        CHECK(rsx_res_scale_px(s, 0) == 0);
        for (uint32_t v = 1; v <= 4096; v++) {
            const uint32_t p = rsx_res_scale_px(s, v), exact = v * q;   /* in quarters of a pixel */
            CHECK(p >= 1 && (p == 1 || (p * 4 <= exact + 2 && p * 4 + 2 > exact)));
            if (!(v & 3)) CHECK(p * 4 == exact);
        }
    }
    CHECK(rsx_res_ratio_of(3440, 1280).num == 43 && rsx_res_ratio_of(3440, 1280).den == 16 && rsx_res_ratio_of(0, 0).num == 1 && rsx_res_ratio_of(0, 0).den == 1);
    CHECK(rsx_res_ratio_of(4294967296ull, 8589934592ull).den == 2);
    /* a side of the title and the same side in host pixels, up and down */
    for (uint32_t size = 1; size <= 120; size++)
        for (uint32_t host = 1; host <= 300; host++) {
            for (uint32_t v = 0; v < size; v++) {
                const uint32_t p = rsx_res_scale_pick_at(size, host, v), centre = (2 * v + 1) * host;   /* of the pixel of the title, in 1/(2 size) host pixels */
                CHECK(p < host && 2 * size * p <= centre && centre < 2 * size * (p + 1));
                if (host >= size) CHECK(rsx_res_scale_spread_at(size, host, p) == v);
            }
            for (uint32_t p = 0; p < host; p++) {
                const uint32_t v = rsx_res_scale_spread_at(size, host, p), centre = (2 * p + 1) * size;
                CHECK(v < size && 2 * host * v <= centre && centre < 2 * host * (v + 1));
            }
        }
    /* rows of 4-byte and 8-byte pixels, with room behind each row, at every pair of scales */
    for (uint32_t qx = 2; qx <= 16; qx += 3) for (uint32_t qy = 3; qy <= 16; qy += 4) for (uint32_t bpp = 4; bpp <= 8; bpp += 4) {
        enum { COLUMNS = 12, PART = 9, ROWS = 8 };
        const rsx_res_scale s = {rsx_res_ratio_of(qx, 4), rsx_res_ratio_of(qy, 4)};
        const uint32_t pw = rsx_res_scale_px(s.x, COLUMNS), ph = rsx_res_scale_px(s.y, ROWS);
        const size_t gp = COLUMNS * bpp + 8, hp = pw * bpp + 12;
        unsigned char* g = (unsigned char*)malloc(gp * ROWS), *h = (unsigned char*)calloc(ph, hp), *b = (unsigned char*)malloc(gp * ROWS);
        for (size_t i = 0; i < gp * ROWS; i++) { g[i] = (unsigned char)(i * 37 + i / 7); b[i] = 0xEE; }
        CHECK(rsx_res_scale_spread_rows(h, hp, g, gp, COLUMNS, ROWS, bpp, s) == 0);
        for (uint32_t y = 0; y < ph; y++) for (uint32_t x = 0; x < pw; x++)
            CHECK(!memcmp(h + y * hp + x * bpp, g + rsx_res_scale_spread_at(ROWS, ph, y) * gp + rsx_res_scale_spread_at(COLUMNS, pw, x) * bpp, bpp));
        for (uint32_t y = 0; y < ph; y++) for (size_t i = pw * bpp; i < hp; i++) CHECK(!h[y * hp + i]);
        CHECK(rsx_res_scale_pick_rows(b, gp, h, hp, COLUMNS, PART, ROWS, bpp, s) == 0);   /* guest rows may be shorter than the target */
        for (uint32_t y = 0; y < ROWS; y++) {
            for (uint32_t x = 0; x < PART; x++)
                CHECK(!memcmp(b + y * gp + x * bpp, h + rsx_res_scale_pick_at(ROWS, ph, y) * hp + rsx_res_scale_pick_at(COLUMNS, pw, x) * bpp, bpp));
            if (qx >= 4 && qy >= 4) CHECK(!memcmp(b + y * gp, g + y * gp, PART * bpp));
            for (size_t i = PART * bpp; i < gp; i++) CHECK(b[y * gp + i] == 0xEE);
        }
        CHECK(rsx_res_scale_pick_rows(b, PART * bpp - 1, h, hp, COLUMNS, PART, ROWS, bpp, s) == -1 && rsx_res_scale_pick_rows(b, gp, h, pw * bpp - 1, COLUMNS, PART, ROWS, bpp, s) == -1);
        CHECK(rsx_res_scale_spread_rows(h, pw * bpp - 1, g, gp, COLUMNS, ROWS, bpp, s) == -1 && rsx_res_scale_spread_rows(h, hp, g, COLUMNS * bpp - 1, COLUMNS, ROWS, bpp, s) == -1);
        CHECK(rsx_res_scale_pick_rows(b, gp, h, hp, COLUMNS, 0, ROWS, bpp, s) == -1 && rsx_res_scale_pick_rows(b, gp, h, hp, PART, COLUMNS, ROWS, bpp, s) == -1);
        CHECK(rsx_res_scale_spread_rows(h, hp, NULL, gp, COLUMNS, ROWS, bpp, s) == -1);
        free(g); free(h); free(b);
    }
    const rsx_res_scale empty = {{0, 0}, {0, 0}}, tall = {{1, 1}, {5, 4}}, wide = {{43, 16}, {2, 1}};
    CHECK(rsx_res_scale_px(empty.x, 7) == 7 && rsx_res_scale_px(empty.y, 0) == 0 && !rsx_res_scale_on(empty) && rsx_res_scale_factor(empty.x) == 1.0f);
    CHECK(rsx_res_scale_on(tall) && rsx_res_scale_on(rsx_res_scale_turned(tall)) && !rsx_res_scale_on(rsx_res_scale_one()));
    CHECK(rsx_res_scale_same(rsx_res_scale_turned(rsx_res_scale_turned(wide)), wide) && !rsx_res_scale_same(rsx_res_scale_turned(wide), wide));
    CHECK(!rsx_res_scale_same(tall, rsx_res_scale_one()) && rsx_res_scale_turned(wide).y.num == 43);
    uint32_t keys[15 * 15], n = 0;   /* a pipeline for each pair of scales */
    for (uint32_t x = 2; x <= 16; x++) for (uint32_t y = 2; y <= 16; y++) {
        const rsx_res_scale s = {rsx_res_ratio_of(x, 4), rsx_res_ratio_of(y, 4)};
        keys[n] = rsx_res_scale_key(s);
        CHECK(keys[n] && keys[n] <= 0xFFFFFFu);
        for (uint32_t i = 0; i < n; i++) CHECK(keys[i] != keys[n]);
        n++;
    }
    CHECK(rsx_res_scale_floor(2.0f) == 2 && rsx_res_scale_floor(2.75f) == 2 && rsx_res_scale_floor(-0.5f) == -1);
    CHECK(rsx_res_scale_ceil(2.0f) == 2 && rsx_res_scale_ceil(2.25f) == 3 && rsx_res_scale_ceil(-0.5f) == 0);

    static const struct { uint32_t w, h; int yes; } picture[] = {   /* 2: on its side */
        {1280, 720, 1}, {720, 1280, 2}, {1440, 1280, 2}, {1280, 1440, 1}, {2560, 720, 1}, {2560, 1440, 1}, {720, 2560, 2}, {1440, 2560, 2},
        {1280, 2560, 0}, {720, 1440, 0},
        {640, 360, 0}, {320, 180, 0}, {720, 720, 0}, {1280, 1280, 0}, {1024, 1024, 0}, {2048, 2048, 0}, {4096, 4096, 0}, {1024, 720, 0},
        {1280, 1024, 0}, {512, 1024, 0}, {64, 64, 0}, {1280, 2048, 0}, {0, 0, 0} };
    for (size_t i = 0; i < sizeof picture / sizeof picture[0]; i++)
        if (rsx_res_scale_picture(picture[i].w, picture[i].h, 1280, 720) != picture[i].yes) {
            fprintf(stderr, "FAIL picture %ux%u\n", picture[i].w, picture[i].h);
            return 1;
        }

    /* Two samples a pixel as one: half the pixels of the doubled side, and nothing else. */
    static const struct { uint32_t w, h, sw, sh; rsx_res_scale from, want; } single[] = {
        {1440, 1280, 720, 1280, {{1, 1}, {1, 1}}, {{1, 2}, {1, 1}}}, {1440, 1280, 720, 1280, {{10, 9}, {10, 9}}, {{5, 9}, {10, 9}}},
        {1440, 1280, 720, 1280, {{2, 1}, {3, 2}}, {{1, 1}, {3, 2}}}, {2560, 1440, 1280, 720, {{3, 1}, {3, 1}}, {{3, 2}, {3, 2}}},
        {720, 1280, 720, 1280, {{3, 2}, {2, 1}}, {{3, 2}, {2, 1}}}, {1280, 1440, 1280, 720, {{1, 1}, {1, 1}}, {{1, 1}, {1, 2}}} };
    for (size_t i = 0; i < sizeof single / sizeof single[0]; i++)
        CHECK(rsx_res_scale_same(rsx_res_scale_single(single[i].from, single[i].w, single[i].h, single[i].sw, single[i].sh), single[i].want));

    /* Targets of the title whose colour and depth have one address, and a shadow map with a depth buffer of its own. */
    static const struct { uint32_t w, h, format, depth; int yes; } shadow[] = {
        {1024, 1024, 8, 1, 1}, {512, 512, 8, 1, 1}, {1024, 1024, 0x0A0A0128, 1, 1},
        {1440, 1280, 8, 1, 0}, {720, 1280, 8, 1, 0}, {512, 1024, 8, 1, 0}, {320, 180, 8, 1, 0}, {64, 64, 8, 1, 0}, {32, 32, 8, 1, 0}, {0, 0, 8, 1, 0},
        {4096, 4096, 9, 1, 0}, {1024, 1024, 9, 1, 0}, {1024, 1024, 11, 1, 0}, {1024, 1024, 8, 2, 0} };
    for (size_t i = 0; i < sizeof shadow / sizeof shadow[0]; i++)
        if (rsx_res_scale_shadow(shadow[i].w, shadow[i].h, shadow[i].format, 1, shadow[i].depth) != shadow[i].yes) {
            fprintf(stderr, "FAIL shadow map %ux%u format %u\n", shadow[i].w, shadow[i].h, shadow[i].format & 31u);
            return 1;
        }

    /* Sources: 0 a register, 1 the input, 2 an inline constant. Input 0 is WPOS. */
    uint8_t u[96];
    memset(u, 0, sizeof u); op(u, 0, 1, 0, 0, 0, 1); CHECK(rsx_fp_reads_wpos(u, sizeof u));
    memset(u, 0, sizeof u); op(u, 0, 0, 1, 0, 0, 1); CHECK(rsx_fp_reads_wpos(u, sizeof u));
    memset(u, 0, sizeof u); op(u, 0, 0, 0, 1, 0, 1); CHECK(rsx_fp_reads_wpos(u, sizeof u));
    memset(u, 0, sizeof u); op(u, 1, 1, 0, 0, 0, 1); CHECK(!rsx_fp_reads_wpos(u, sizeof u));      /* another input */
    memset(u, 0, sizeof u); op(u, 0, 0, 0, 0, 0, 1); CHECK(!rsx_fp_reads_wpos(u, sizeof u));      /* registers only */
    memset(u, 0, sizeof u); op(u, 0, 1, 0, 0, 1, 0); op(u + 16, 1, 1, 0, 0, 0, 1); CHECK(!rsx_fp_reads_wpos(u, sizeof u));   /* a branch */
    memset(u, 0, sizeof u); op(u, 4, 1, 2, 0, 0, 0); op(u + 16, 0, 1, 1, 1, 0, 0); op(u + 32, 4, 1, 0, 0, 0, 1);
    CHECK(!rsx_fp_reads_wpos(u, sizeof u));                                                       /* the words of a constant are no code */
    memset(u, 0, sizeof u); op(u, 4, 1, 0, 0, 0, 0); op(u + 16, 0, 1, 0, 0, 0, 1); CHECK(rsx_fp_reads_wpos(u, sizeof u));
    memset(u, 0, sizeof u); op(u, 4, 1, 0, 0, 0, 1); op(u + 16, 0, 1, 0, 0, 0, 1); CHECK(!rsx_fp_reads_wpos(u, sizeof u));    /* behind the end */
    memset(u, 0, sizeof u); op(u, 4, 1, 0, 0, 0, 0); CHECK(rsx_fp_reads_wpos(u, 16) && !rsx_fp_reads_wpos(NULL, 16));         /* no end */

    static const char before[] = "r0 = (input.position).xyzw; r1 = -input.position.yxzw + input.tc0;";
    static const char after[] = "r0 = ((input.position*float4(2.0/3.0,4.0/5.0,1,1))).xyzw; r1 = -(input.position*float4(2.0/3.0,4.0/5.0,1,1)).yxzw + input.tc0;";
    const rsx_res_scale s = {{3, 2}, {5, 4}};
    char text[256];
    strcpy(text, before); CHECK(rsx_fp_apply_wpos_scale(text, sizeof text, s) == 2 && !strcmp(text, after));
    strcpy(text, before); CHECK(rsx_fp_apply_wpos_scale(text, sizeof after, s) == 2 && !strcmp(text, after));
    strcpy(text, before); CHECK(rsx_fp_apply_wpos_scale(text, sizeof after - 1, s) == -1);
    strcpy(text, "input.tc0"); CHECK(rsx_fp_apply_wpos_scale(text, sizeof text, s) == 0 && !strcmp(text, "input.tc0"));

    /* ---- the picture in the window ---- */
    static const struct { const char* text; int result; uint32_t w, h; } shapes[] = {
        {NULL, 0, 0, 0}, {"", 0, 0, 0}, {"16:9", 1, 16, 9}, {"21:9", 1, 21, 9}, {"32:9", 1, 32, 9}, {"3440:1440", 1, 3440, 1440}, {"4:1", 1, 4, 1}, {"9999:5000", 1, 9999, 5000},
        {"16:10", 1, 16, 10}, {"4:3", 1, 4, 3}, {"5:4", 1, 5, 4}, {"6:5", -1, 0, 0}, {"1:1", -1, 0, 0}, {"9:16", -1, 0, 0}, {"41:10", -1, 0, 0}, {"0:0", -1, 0, 0}, {"1:0", -1, 0, 0}, {"21", -1, 0, 0}, {"21:", -1, 0, 0}, {":9", -1, 0, 0},
        {"21:9:1", -1, 0, 0}, {"21x9", -1, 0, 0}, {" 21:9", -1, 0, 0}, {"21:9 ", -1, 0, 0}, {"-21:-9", -1, 0, 0}, {"2.3:1", -1, 0, 0}, {"10000:5000", -1, 0, 0}, {"21:00009", -1, 0, 0} };
    for (size_t i = 0; i < sizeof shapes / sizeof shapes[0]; i++) {
        rsx_window_shape shape = {7, 7};
        const int result = rsx_window_shape_parse(shapes[i].text, &shape);
        if (result != shapes[i].result || shape.w != shapes[i].w || shape.h != shapes[i].h) {
            fprintf(stderr, "FAIL shape \"%s\": %d %u:%u\n", shapes[i].text ? shapes[i].text : "(unset)", result, shape.w, shape.h);
            return 1;
        }
    }
    static const struct { const char* text; int result; rsx_window_mode mode; } modes[] = {
        {NULL, 0, RSX_WINDOWED}, {"", 0, RSX_WINDOWED}, {"windowed", 1, RSX_WINDOWED}, {"borderless", 1, RSX_BORDERLESS}, {"exclusive", 1, RSX_EXCLUSIVE},
        {"fullscreen", -1, RSX_WINDOWED}, {"1", -1, RSX_WINDOWED}, {"Borderless", -1, RSX_WINDOWED}, {"exclusive ", -1, RSX_WINDOWED} };
    for (size_t i = 0; i < sizeof modes / sizeof modes[0]; i++) {
        rsx_window_mode mode = RSX_EXCLUSIVE;
        CHECK(rsx_window_mode_parse(modes[i].text, &mode) == modes[i].result && mode == modes[i].mode);
    }
    static const struct { uint32_t w, h, sw, sh, x, y, pw, ph; } fits[] = {
        {1280, 720, 1280, 720, 0, 0, 1280, 720}, {2560, 1440, 16, 9, 0, 0, 2560, 1440}, {3440, 1440, 16, 9, 440, 0, 2560, 1440},
        {2560, 1600, 16, 9, 0, 80, 2560, 1440}, {1024, 768, 16, 9, 0, 96, 1024, 576}, {1366, 768, 16, 9, 0, 0, 1366, 768},
        {3440, 1440, 21, 9, 0, 0, 3440, 1440}, {2560, 1080, 21, 9, 0, 0, 2560, 1080}, {3840, 1600, 21, 9, 0, 0, 3840, 1600}, {1680, 720, 21, 9, 0, 0, 1680, 720},
        {1920, 1080, 21, 9, 0, 128, 1920, 823}, {5120, 1440, 21, 9, 880, 0, 3360, 1440}, {5120, 1440, 32, 9, 0, 0, 5120, 1440}, {3440, 1440, 32, 9, 0, 236, 3440, 968},
        {3440, 1440, 4, 3, 760, 0, 1920, 1440}, {3440, 1440, 16, 10, 568, 0, 2304, 1440}, {2560, 1600, 16, 10, 0, 0, 2560, 1600}, {1280, 1024, 4, 3, 0, 32, 1280, 960},
        {1024, 768, 16, 10, 0, 64, 1024, 640}, {5, 5, 32, 9, 0, 2, 5, 1}, {1, 100, 4, 1, 0, 49, 1, 1} };
    for (size_t i = 0; i < sizeof fits / sizeof fits[0]; i++) {
        const rsx_window_shape shape = {fits[i].sw, fits[i].sh};
        const rsx_window_rect r = rsx_window_fit(fits[i].w, fits[i].h, shape);
        if (r.x != fits[i].x || r.y != fits[i].y || r.w != fits[i].pw || r.h != fits[i].ph) {
            fprintf(stderr, "FAIL fit %ux%u in %u:%u: %ux%u at %u,%u\n", fits[i].w, fits[i].h, shape.w, shape.h, r.w, r.h, r.x, r.y);
            return 1;
        }
    }
    CHECK(rsx_window_fit(0, 0, (rsx_window_shape){16, 9}).w == 0);
    for (uint32_t w = 1; w <= 700; w += 3) for (uint32_t h = 1; h <= 400; h++) for (int k = 0; k < 2; k++) {
        const rsx_window_shape shape = {k ? 21u : 16u, 9u};
        const rsx_window_rect r = rsx_window_fit(w, h, shape);
        CHECK(r.w >= 1 && r.h >= 1 && r.x + r.w <= w && r.y + r.h <= h && (r.w == w || r.h == h));
        CHECK(w - r.w - r.x - r.x <= 1u && h - r.h - r.y - r.y <= 1u);
        if (r.w != w || r.h != h) CHECK(r.w == 1 || r.h == 1 || (r.w * 9u <= r.h * shape.w + shape.w / 2u + 1u && r.w * 9u + shape.w / 2u + 1u >= r.h * shape.w));
    }
    static const struct { uint32_t lines, sw, sh, room_w, room_h, w, h; } clients[] = {
        {720, 21, 9, 3422, 1361, 1680, 720}, {720, 16, 9, 3422, 1361, 1280, 720}, {720, 32, 9, 1904, 1041, 1904, 536}, {720, 4, 3, 3422, 1361, 960, 720}, {720, 16, 10, 3422, 1361, 1152, 720}, {1080, 16, 9, 3000, 800, 1422, 800},
        {720, 1280, 720, 0, 720, 1280, 720}, {0, 16, 9, 100, 100, 2, 1}, {500, 16, 9, 1, 1, 1, 1} };
    for (size_t i = 0; i < sizeof clients / sizeof clients[0]; i++) {
        const rsx_window_rect r = rsx_window_client(clients[i].lines, (rsx_window_shape){clients[i].sw, clients[i].sh}, clients[i].room_w, clients[i].room_h);
        if (r.w != clients[i].w || r.h != clients[i].h) { fprintf(stderr, "FAIL client %u: %ux%u\n", (unsigned)i, r.w, r.h); return 1; }
    }
    CHECK(!rsx_window_shape_other((rsx_window_shape){0, 0}, 1280, 720) && !rsx_window_shape_other((rsx_window_shape){16, 9}, 1280, 720));
    CHECK(rsx_window_shape_other((rsx_window_shape){21, 9}, 1280, 720) && !rsx_window_shape_other((rsx_window_shape){1280, 720}, 1280, 720));
    CHECK(rsx_window_shape_other((rsx_window_shape){4, 3}, 1280, 720));
    static const struct { uint32_t num, den, w, h; int other; uint32_t columns, lines; } drawn[] = {
        {1, 1, 1920, 1440, 1, 960, 720}, {2, 1, 2304, 1440, 1, 2304, 1440}, {3, 2, 1152, 720, 1, 1728, 1080},
        {1, 1, 3440, 1440, 1, 1720, 720}, {2, 1, 3440, 1440, 1, 3440, 1440}, {3, 2, 3440, 1440, 1, 2580, 1080}, {1, 1, 2560, 1080, 1, 1706, 720},
        {2, 1, 5120, 1440, 1, 5120, 1440}, {1, 2, 3440, 1440, 1, 860, 360}, {2, 1, 2560, 1440, 0, 2560, 1440}, {2, 1, 1366, 768, 0, 2560, 1440}, {1, 1, 1, 2000, 1, 2, 720},
        {10, 9, 1280, 800, 1, 1280, 800}, {10, 9, 1280, 720, 0, 1422, 800}, {10, 9, 1920, 1080, 0, 1422, 800}, {4, 3, 1280, 720, 0, 1706, 960}, {3, 4, 640, 360, 0, 960, 540},
        {5, 7, 1280, 720, 0, 914, 514}, {5, 7, 1920, 1200, 1, 822, 514}, {7, 11, 1280, 720, 0, 814, 458}, {1, 2, 3440, 1440, 0, 640, 360} };
    for (size_t i = 0; i < sizeof drawn / sizeof drawn[0]; i++) {
        const rsx_window_rect r = {0, 0, drawn[i].w, drawn[i].h};
        const rsx_res_scale t = rsx_window_picture_scale(rsx_res_ratio_of(drawn[i].num, drawn[i].den), 1280, 720, r, drawn[i].other);
        const uint32_t columns = rsx_res_scale_px(t.x, 1280), lines = rsx_res_scale_px(t.y, 720);
        if (columns != drawn[i].columns || lines != drawn[i].lines || rsx_res_scale_px(t.x, 2560) != columns * 2 || rsx_res_scale_px(t.y, 1440) != lines * 2) {
            fprintf(stderr, "FAIL drawn %u: %ux%u\n", (unsigned)i, columns, lines);
            return 1;
        }
    }
    return 0;
}
'''

UNIT_MUTANTS = {
    'any two decimals': ('rsx_res_scale.h', ' || hundredths % 25u) return -1;', ') return -1;'),
    'no upper limit': ('rsx_res_scale.h', '|| hundredths > 400u ', ''),
    'a text behind the number': ('rsx_res_scale.h', "if (*p < '0' || *p > '9' || digits == 4 || (point && decimals == 2)) return -1;",
                                 "if (*p < '0' || *p > '9' || digits == 4 || (point && decimals == 2)) break;"),
    'a ratio of any size': ('rsx_res_scale.h', ' || part[0] > part[1] * 4u', ''),
    'a ratio near nothing': ('rsx_res_scale.h', 'part[0] * 2u < part[1] || ', ''),
    'a ratio of longer numbers': ('rsx_res_scale.h', "|| ++digits > 4) return -1;", "|| ++digits > 5) return -1;"),
    'a part of a line': ('rsx_window_fit.h', '    if (h) scale.y = rsx_res_ratio_of(lines, h);\n', ''),
    'half a column': ('rsx_window_fit.h', 'other || (uint64_t)w * res.num % res.den', 'other'),
    'not reduced': ('rsx_res_scale.h', 'while (b) { const uint64_t rest = a % b; a = b; b = rest; }', 'a = b = 1;'),
    'only the columns count': ('rsx_res_scale.h', 'return s.x.num != s.x.den || s.y.num != s.y.den;', 'return s.x.num != s.x.den;'),
    'turned is the same': ('rsx_res_scale.h', 't = {s.y, s.x};', 't = {s.x, s.y};'),
    'one key for both ways round': ('rsx_res_scale.h', 'hash = (hash ^ (word[i / 4] >> i % 4 * 8 & 255u)) * 16777619u;', 'hash += word[i / 4] >> i % 4 * 8 & 255u;'),
    'a size rounded down': ('rsx_res_scale.h', '((uint64_t)v * r.num * 2u + r.den) / ((uint64_t)r.den * 2u)', '((uint64_t)v * r.num) / r.den'),
    'the first pixel, not the centre': ('rsx_res_scale.h', '(((uint64_t)v * 2u + 1u) * host', '(((uint64_t)v * 2u) * host'),
    'a fill by the first pixel': ('rsx_res_scale.h', '(((uint64_t)p * 2u + 1u) * size', '(((uint64_t)p * 2u) * size'),
    'the scale of the short row': ('rsx_res_scale.h', 'rsx_res_scale_pick_at(w, pw, x)', 'rsx_res_scale_pick_at(copy_w, pw, x)'),
    'one side is enough': ('rsx_res_scale.h', '(w == dw || w == dw * 2u) && (h == dh || h == dh * 2u)', '(w == dw || w == dw * 2u || h == dh || h == dh * 2u)'),
    'one sample a pixel for every target': ('rsx_res_scale.h', 'if (w == side_w * 2u) s.x', 's.x'),
    'one sample a pixel only along a row': ('rsx_res_scale.h', '    if (h == side_h * 2u) s.y = rsx_res_ratio_of(s.y.num, (uint64_t)s.y.den * 2u);\n', ''),
    'a shadow map of any shape': ('rsx_res_scale.h', 'colour == depth && w == h &&', 'colour == depth &&'),
    'a shadow map of any size': ('rsx_res_scale.h', ' && w >= 512u', ''),
    'a shadow map of any format': ('rsx_res_scale.h', ' && (format & 31u) == 8u;', ';'),
    'a shadow map with a colour target': ('rsx_res_scale.h', 'return colour == depth && ', 'return '),
    'only the first source': ('rsx_fp_wpos.h', '((w[1] & 3u) == 1u || (w[2] & 3u) == 1u || (w[3] & 3u) == 1u)', '(w[1] & 3u) == 1u'),
    'a constant read as code': ('rsx_fp_wpos.h', "off += 16u;   /* an inline constant */", ";"),
    'behind the end': ('rsx_fp_wpos.h', '        if (w[0] & 1u) return 0;\n', ''),
    'the first read only': ('rsx_fp_wpos.h', '        count++;\n', '        count++; break;\n'),
    'no limit of the text': ('rsx_fp_wpos.h', 'if (used + to - from > hlsl_size) return -1;', ''),
    'a shape higher than wide': ('rsx_window_fit.h', 'part[0] * 4u < part[1] * 5u || ', ''),
    'a shape without a height': ('rsx_window_fit.h', 'if (!side || !part[1] || ', 'if (!side || '),
    'a screen sold as 21:9 with bars': ('rsx_window_fit.h', '< most * 3u) return r;', '< most * 1u) return r;'),
    'a wider window is always filled': ('rsx_window_fit.h', '< most * 3u) return r;', '< most * 30u) return r;'),
    'the picture at the edge': ('rsx_window_fit.h', 'r.x = (w - r.w) / 2u;', 'r.x = 0;'),
    'a window larger than the screen': ('rsx_window_fit.h', 'if (room_w && r.w > room_w) {', 'if (0) {'),
    'an odd number of columns': ('rsx_window_fit.h', '(num + den) / (den * 2u) * 2u;', '(num * 2u + den) / (den * 2u);'),
    'the picture without the shape': ('rsx_window_fit.h', 'if ((other || (uint64_t)w * res.num % res.den) && shown.w && shown.h) {', 'if (0) {'),
}

SCALED, FITTED, WIDE = SCALES[2], WINDOWS[1], WINDOWS[3]
REAL, REAL_END = [WINDOWS[0]], [WINDOWS[1]]   # in a real window; the first ends with a closed window, the second with the program
FRAME_MUTANTS = {
    'viewport in pixels of the title': ('rsx_d3d12_backend.c', 'dvp.TopLeftX *= kx; dvp.TopLeftY *= ky; dvp.Width *= kx; dvp.Height *= ky;', '', SCALED),
    'one factor for both sides of the viewport': ('rsx_d3d12_backend.c', 'ky = rsx_res_scale_factor(scale.y);', 'ky = kx;', FITTED),
    'scissor in pixels of the title': ('rsx_d3d12_backend.c', '                        dsc.right = rsx_res_scale_ceil(dvp.TopLeftX + dvp.Width);\n', '', SCALED),
    'window position of the host': ('rsx_d3d12_backend.c', 'if (wpos && rsx_fp_apply_wpos_scale(', 'if (0 && rsx_fp_apply_wpos_scale(', SCALED),
    'one pipeline for both window positions': ('rsx_d3d12_backend.c', 'if (wpos) alpha_key |= rsx_res_scale_key(wpos_scale) << 8;', '', SCALED),
    'depth without the scale': ('rsx_d3d12_backend.c', 'const rsx_res_scale scale = dr_scale(dr);\n        if', 'const rsx_res_scale scale = rsx_res_scale_one();\n        if', SCALED),
    'shadow map without the scale': ('rsx_d3d12_backend.c', 'case SCALE_SHADOW: return rsx_res_scale_even(s_d3d.shadow_scale);', '', SCALED),
    'packed depth from the wrong pixel': ('rsx_d3d12_native_depth.inc', 'uint2 at=(p.xy*2+1)*host/(size*2);', 'uint2 at=p.xy;', SCALED),
    'packed depth without the sizes': ('rsx_d3d12_native_depth.inc', 'rsx_res_scale_px(from->scale.x, from->width), rsx_res_scale_px(from->scale.y, from->height)}',
                                       'rsx_res_scale_px(from->scale.y, from->width), rsx_res_scale_px(from->scale.x, from->height)}', FITTED),
    'a shadow map wherever colour and depth have one address': ('rsx_res_scale.h', 'return colour == depth && w == h && w >= 512u && (format & 31u) == 8u;', 'return colour == depth;', SCALED),
    'the address decides before the size': ('rsx_d3d12_backend.c', '    if (rsx_res_scale_on(s_d3d.picture_scale) || s_d3d.single_sample) {', '    if (dr->rt_off != dr->zeta_off && rsx_res_scale_on(s_d3d.picture_scale)) {', SCALED),
    'no shadows refused at the start': ('rsx_d3d12_backend.c', 'rsx_res_scale_shadow_text(getenv("RSX_SHADOW_SCALE"))', 'getenv("RSX_SHADOW_SCALE")', SCALES[5]),
    'no shadows refused in the menu': ('rsx_d3d12_backend.c', 'scale_request(&s_shadow_scale_next, rsx_res_scale_shadow_text(text))', 'scale_request(&s_shadow_scale_next, text)', SCALES[6]),
    'no shadows in another size': ('rsx_res_scale.h', '"off") ? "1" : text', '"off") ? "2" : text', SCALES[5]),
    'another program for each scale of the shadow map': ('rsx_d3d12_backend.c', 'if (!rsx_res_scale_on(scale) || dr->scale_group == SCALE_SHADOW) {', 'if (!rsx_res_scale_on(scale)) {', SCALED),
    'first fill without the scale': ('rsx_d3d12_backend.c', 'if (rsx_res_scale_spread_rows(host, host_pitch, mp, pitch, w, h, bpp, scale))',
                                     'if (rsx_res_scale_spread_rows(host, host_pitch, mp, pitch, w, h, bpp, rsx_res_scale_one()))', SCALED),
    'snapshot in the size of the title': ('rsx_d3d12_backend.c', 'td.Width = off_rt_host_w(r); td.Height = off_rt_host_h(r);', 'td.Width = r->w; td.Height = r->h;', SCALED),
    'read-back of the first pixels': ('rsx_cpu_surface.inc', 'rsx_res_scale_pick_rows(one,row,mapped,pitch,r->w,width,r->h,bpp,scale)',
                                      'rsx_res_scale_pick_rows(one,row,mapped,pitch,r->w,width,r->h,bpp,rsx_res_scale_one())', SCALED),
    'a new scale without new display buffers': ('rsx_d3d12_backend.c', ')) display_resize();\n', ')) (void)0;\n', SCALED),
    'every target in the scale of the picture': ('rsx_d3d12_backend.c', '    return SCALE_TITLE;\n', '    return SCALE_PICTURE;\n', SCALED),
    'a target on its side in the scale of an upright one': ('rsx_d3d12_backend.c', 'group >= SCALE_PICTURE ? s_d3d.picture_scale : rsx_res_scale_turned(s_d3d.picture_scale);', 's_d3d.picture_scale;', FITTED),
    'one sample a pixel only with another scale': ('rsx_d3d12_backend.c', 'if (rsx_res_scale_on(s_d3d.picture_scale) || s_d3d.single_sample) {', 'if (rsx_res_scale_on(s_d3d.picture_scale)) {', SCALES[1], AA[0]),
    'the samples of the title all the same': ('rsx_d3d12_backend.c', 'if (!s_d3d.single_sample) return base + 3u;', 'return base + 3u;', SCALED, AA[0]),
    'one sample a pixel from the wrong side': ('rsx_d3d12_backend.c', '(h > (side == 1 ? s_d3d.height : s_d3d.width) ? 0u : 1u)', '(h > s_d3d.height ? 0u : 1u)', SCALED, AA[0]),
    'another smoothing not seen': ('rsx_d3d12_backend.c', ' || s_d3d.single_sample != post_aa_single()', '', SCALED, AA[1]),
    'another smoothing at the start only': ('rsx_d3d12_backend.c', '    s_d3d.single_sample = post_aa_single();\n    display_layout();', '    display_layout();', SCALED, AA[1]),
    'two samples decide for a target with one': ('rsx_d3d12_backend.c', 'return base + (w >', 'return base + 3u - (w >', SCALED, AA[0]),
    'a depth buffer that keeps its old size': ('rsx_d3d12_depth.h', '        surface->width = surface->height = 0;', '        ;', SCALES[0]),
    'the window in the scale of the picture': ('rsx_d3d12_backend.c', 'case SCALE_DISPLAY: return s_d3d.display_scale;', 'case SCALE_DISPLAY: return s_d3d.picture_scale;', WINDOWS[0]),
    'draws of the display in the scale of the picture': ('rsx_d3d12_backend.c', 's_d3d.off_rt[cur_rt].scale : s_d3d.display_scale;', 's_d3d.off_rt[cur_rt].scale : s_d3d.picture_scale;', FITTED),
    'a new size of the window without new buffers': ('rsx_d3d12_backend.c', ' || window_moved()) scale_apply();', ') scale_apply();', FITTED),
    'old pixels beside the picture': ('rsx_d3d12_window.inc', '    s_d3d.cmd_list->lpVtbl->ClearRenderTargetView(s_d3d.cmd_list, view, black, 0, NULL);\n', '', FITTED),
    'the picture in the corner': ('rsx_d3d12_window.inc', '&to, s_window.picture.x, s_window.picture.y, 0,', '&to, 0, 0, 0,', FITTED),
    'no copy to the window': ('rsx_d3d12_backend.c', '    if (s_present_this_frame) window_compose(fi);\n', '', FITTED),
    'asked for the monitor by a borderless window': ('rsx_d3d12_window.inc', 's_window.mode == RSX_EXCLUSIVE && s_d3d.swap_chain', 's_d3d.swap_chain', REAL),
    'asked for the monitor behind another window': ('rsx_d3d12_window.inc', ' &&\n           GetForegroundWindow() == s_d3d.hwnd;', ';', REAL),
    'asked again after a no': ('rsx_d3d12_window.inc', '    s_window.refused = !s_window.exclusive;\n', '', REAL),
    'never asked again': ('rsx_d3d12_backend.c', '        if (wp) s_window.refused = 0;\n', '', REAL),
    'old buffers in exclusive fullscreen': ('rsx_d3d12_backend.c', 'if (SUCCEEDED(hr) && window_take_monitor())', 'if (SUCCEEDED(hr) && window_take_monitor() && 0)', REAL),
    'a lost monitor not seen': ('rsx_d3d12_window.inc', '    if (s_window.exclusive) {\n        BOOL', '    if (0) {\n        BOOL', REAL),
    'a lost frame ends the game': ('rsx_d3d12_backend.c', '&& lost < 60) {', '&& lost < 0) {', REAL),
    'a normal window that keeps the monitor': ('rsx_d3d12_window.inc', '    if (mode != RSX_EXCLUSIVE && s_window.exclusive) {', '    if (0) {', REAL),
    'a shape that takes lines away for good': ('rsx_d3d12_window.inc', ' || h == s_window.own_lines) return;', ') return;', REAL),
    'the lines of a maximised window': ('rsx_d3d12_window.inc', 's_window.fullscreen || zoomed || ', 's_window.fullscreen || ', REAL),
    'the lines of a fullscreen window': ('rsx_d3d12_window.inc', 'if (s_window.fullscreen || zoomed || ', 'if (zoomed || ', REAL),
    'lines of the user not seen': ('rsx_d3d12_window.inc', '    s_window.lines = h;\n', '', REAL),
    'fullscreen in the size of the old monitor': ('rsx_d3d12_window.inc', '        window_cover();\n', '', REAL),
    'another resolution not seen': ('rsx_d3d12_backend.c', '    case WM_DISPLAYCHANGE:\n', '', REAL),
    'another monitor not seen': ('rsx_d3d12_backend.c', '    case WM_MOVE:\n', '', REAL),
    'a window that DXGI has is moved': ('rsx_d3d12_window.inc', '!s_window.fullscreen || s_window.exclusive || IsIconic(hwnd)', '!s_window.fullscreen || IsIconic(hwnd)', REAL),
    'closed in exclusive fullscreen': ('rsx_d3d12_backend.c', '        window_give_monitor();\n        DestroyWindow(hwnd);', '        DestroyWindow(hwnd);', REAL),
    'released in exclusive fullscreen': ('rsx_d3d12_backend.c', '{ window_give_monitor(); s_d3d.swap_chain->lpVtbl->Release', '{ s_d3d.swap_chain->lpVtbl->Release', REAL_END),
    'a camera that knows no shape': ('rsx_d3d12_window.inc', 'const float aspect = other ? (float)shown.w / (float)shown.h : 0.0f;', 'const float aspect = 0.0f;', WIDE),
    'the draws of a colour target not together': ('rsx_d3d12_backend.c', 'of[n++] = scale_surface(&count, dr->rt_off, dr->rt_off ? dr->rt_w', 'of[n++] = scale_surface(&count, dr->rt_off ? dr->rt_off + d + 1u : 0u, dr->rt_off ? dr->rt_w', SCALED),
    'the draws of a depth buffer not together': ('rsx_d3d12_backend.c', 'if (depth) of[n++] =', 'if (0) of[n++] =', SCALED),
    'the last kind decides': ('rsx_d3d12_backend.c', 'if (s_scale_surface[other].kind > kind) kind = s_scale_surface[other].kind;', '', SCALED),
    'a change that the start refuses': ('rsx_d3d12_backend.c', ' && scale.num != scale.den && !res_scale_allowed()) return -1;', ' && 0) return -1;', SCALED),
    'no way back to the size of the title': ('rsx_d3d12_backend.c', ' >= 0 && scale.num != scale.den && !res_scale_allowed()', ' >= 0 && !res_scale_allowed()', SCALED),
    'a window that the start refused': ('rsx_d3d12_window.inc', 'if (!s_window.fit || rsx_window_mode_parse', 'if (rsx_window_mode_parse', SCALED),
    'a shape that the start refused': ('rsx_d3d12_window.inc', 'if (!s_window.fit || rsx_window_shape_parse', 'if (rsx_window_shape_parse', SCALED),
}


def overlay(work, edit):
    """The compiler option that puts a file with one text replaced over the one of the video sources."""
    name, before, after, *_ = edit
    text = (VIDEO / name).read_text(encoding='utf-8').replace('\r\n', '\n')
    assert text.count(before) >= 1, (name, before)
    work.mkdir(parents=True, exist_ok=True)
    changed = work / name
    changed.write_text(text.replace(before, after, 1), encoding='utf-8')
    table = work / 'overlay.yaml'
    entry = {'name': name, 'type': 'file', 'external-contents': changed.as_posix()}
    table.write_text(json.dumps({'version': 0, 'case-sensitive': 'false', 'use-external-names': 'false',
                                 'roots': [{'name': VIDEO.as_posix(), 'type': 'directory', 'contents': [entry]}]}), encoding='utf-8')
    return ['/clang:-ivfsoverlay', f'/clang:{table.as_posix()}']


def unit(environment, work, video):
    work.mkdir(parents=True, exist_ok=True)
    source = work / 'unit.c'
    source.write_text(UNIT, encoding='utf-8')
    exe = work / ('unit.exe' if os.name == 'nt' else 'unit')
    command = ([environment['MV_CLANG'], '/nologo', '/TC', '/std:c17', '/O1', '/W4', '/WX', '/D_CRT_SECURE_NO_WARNINGS', f'/I{video}', str(source),
                f'/Fo{work}{os.sep}', f'/Fe{exe}'] if os.name == 'nt' else
               [environment.get('CC', 'cc'), '-std=c17', '-O1', '-Wall', '-Wextra', '-Werror', '-fsanitize=address,undefined', f'-I{video}', str(source), '-o', str(exe)])
    built = subprocess.run(command, env=environment, capture_output=True, text=True, errors='replace')
    if built.returncode:
        return 'compile: ' + (built.stdout + built.stderr)[-3000:]
    result = subprocess.run([str(exe)], capture_output=True, text=True, timeout=120)
    return '' if result.returncode == 0 else (result.stderr or f'exit {result.returncode}')


def build_frames(environment, work, options=(), fixture='rsx_res_scale_frames.c'):
    """The program of a fixture that includes rsx_frame_bench.h."""
    work.mkdir(parents=True, exist_ok=True)
    exe = work / 'frames.exe'
    includes = [VIDEO, VENDOR / 'include', VENDOR / 'runtime', VENDOR / 'libs', ROOT / 'scripts/fixtures', ROOT / 'src']
    command = [environment['MV_CLANG'], '/nologo', '/TC', '/std:c17', '/O2', '/arch:AVX2', '/D_CRT_SECURE_NO_WARNINGS', '/w',
               *options, *[f'/I{path}' for path in includes], str(ROOT / 'scripts/fixtures' / fixture),
               *[str(VIDEO / name) for name in UNITS], f'/Fo{work}{os.sep}', f'/Fe{exe}', '/link', 'd3d12.lib', 'dxgi.lib', 'dxguid.lib',
               'd3dcompiler.lib', 'user32.lib', 'gdi32.lib', 'bcrypt.lib', 'winmm.lib']
    built = subprocess.run(command, env=environment, capture_output=True, text=True, errors='replace')
    if built.returncode:
        raise RuntimeError((built.stdout + built.stderr)[-6000:])
    return exe


def run_frames(environment, exe, work, scale, hardware=False, switches=None, window=False):
    """'' when each picture is right. window: a real window that stays hidden, else no window at all."""
    start, later = scale
    env = {k: v for k, v in environment.items() if not k.startswith(('RSX_', 'CELLMARK_', 'GCM_', 'D3D12_'))}
    env.update(RSX_DEPTH_TEXTURE='1', RSX_DEPTH_ALIAS='1', RSX_CPU_SURFACE_PREFETCH='01480000', **({'RSX_VSYNC': '0'} if window else {'RSX_HEADLESS': '1'}))
    if not hardware:
        env['RSX_D3D12_WARP'] = '1'
    env.update({name: value for name, value in zip(('RSX_RES_SCALE', 'RSX_SHADOW_SCALE', None, 'RSX_ASPECT'), start) if name and value is not None})
    env.update(switches or {})
    arguments = [value if value is not None else '1' if index % 6 < 2 else '-' for index, value in enumerate((*start, *later))]
    result = subprocess.run([str(exe), *arguments], cwd=work, env=env, capture_output=True, text=True, errors='replace', timeout=300)
    if result.returncode == 0:
        return ''
    lines = [line for line in result.stderr.splitlines() if line.startswith('FAIL')]
    return '\n'.join(lines[:12]) or f'exit {result.returncode}: ' + result.stderr[-1500:]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--hardware', action='store_true', help='draw the frames on the graphics card')
    parser.add_argument('--no-frame-mutants', action='store_true', help='skip the broken variants of the backend')
    args = parser.parse_args()
    import project
    environment = project.build_environment()
    with tempfile.TemporaryDirectory(prefix='rsx-res-scale-', ignore_cleanup_errors=True) as directory:
        root = Path(directory)
        failure = unit(environment, root / 'unit', VIDEO)
        assert not failure, failure
        for index, (name, edit) in enumerate(UNIT_MUTANTS.items()):
            work = root / f'unit{index}'
            video = work / 'video'
            video.mkdir(parents=True)
            for header in ('rsx_res_scale.h', 'rsx_fp_wpos.h', 'rsx_window_fit.h'):
                text = (VIDEO / header).read_text(encoding='utf-8')
                if header == edit[0]:
                    assert text.count(edit[1]) >= 1, name
                    text = text.replace(edit[1], edit[2], 1)
                (video / header).write_text(text, encoding='utf-8')
            assert unit(environment, work, video), 'accepted: ' + name
        frames = 'frames skipped (Windows only)'
        if os.name == 'nt':
            exe = build_frames(environment, root / 'frames')
            for scale in SCALES + WINDOWS:
                failure = run_frames(environment, exe, root / 'frames', scale, args.hardware)
                assert not failure, f'{scale}:\n{failure}'
            for choice in AA:
                for scale in (*SCALES, FITTED, WIDE):
                    failure = run_frames(environment, exe, root / 'frames', scale, args.hardware, switches=choice)
                    assert not failure, f'{choice}, {scale}:\n{failure}'
            for bad, why in (({'RSX_RES_SCALE': '1.3'}, 'take a multiple of 0.25 from 0.5 to 4'), ({'RSX_SHADOW_SCALE': '8'}, 'take a multiple of 0.25 from 0.5 to 4'), ({'RSX_RES_SCALE': 'off'}, 'take a multiple of 0.25 from 0.5 to 4'),
                             ({'RSX_ASPECT': '1:1'}, 'takes a shape from 5:4 to 4:1'), ({'RSX_DISPLAY_MODE': 'fullscreen'}, 'takes windowed, borderless or exclusive')):   # the backend refuses to start
                failure = run_frames(environment, exe, root / 'frames', SCALES[0], switches=bad)
                assert why in failure, (bad, failure)
            real = 'real windows'
            for scale in (SCALES[0], *WINDOWS):
                failure = run_frames(environment, exe, root / 'frames', scale, args.hardware, window=True)
                if failure.startswith('exit 4'):   # a machine without a desktop has no window or no swap chain
                    real = 'no real windows here: ' + failure.splitlines()[-1]
                    break
                assert not failure, f'in a window, {scale}:\n{failure}'
            count = 0
            if not args.no_frame_mutants:
                def one(item):
                    index, (name, edit) = item
                    work = root / f'mutant{index}'
                    mutant = build_frames(environment, work, overlay(work, edit))
                    scale, window = (edit[3][0], True) if isinstance(edit[3], list) else (edit[3], False)
                    return name, run_frames(environment, mutant, work, scale, switches=edit[4] if len(edit) > 4 else None, window=window)
                chosen = [(index, item) for index, item in enumerate(FRAME_MUTANTS.items()) if not isinstance(item[1][3], list) or real == 'real windows']
                with ThreadPoolExecutor(4) as pool:
                    for name, caught in pool.map(one, chosen):
                        assert caught, 'accepted: ' + name
                        count += 1
            frames = f'frames at {len(SCALES)} pairs of scales and in {2 * len(WINDOWS)} windows, {real}, {count} broken backends rejected'
    print(f'PASS resolution scale: arithmetic and program scan, {len(UNIT_MUTANTS)} mutants rejected; {frames}')


if __name__ == '__main__':
    sys.exit(main())
