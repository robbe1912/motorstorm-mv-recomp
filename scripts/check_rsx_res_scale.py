"""RSX_RES_SCALE and RSX_SHADOW_SCALE: render targets with more or fewer pixels than the title asked for.

1. The arithmetic of rsx_res_scale.h and the program scan of rsx_fp_wpos.h, on every host.
2. On Windows: frames of the complete backend on the software adapter (scripts/fixtures/rsx_res_scale_frames.c),
   at five pairs of scales, and again after the host chose another pair while the frames run. Each target is compared pixel by pixel with the authored geometry: the scene, the
   window position on a scaled and on an unscaled target, reads of colour, depth, packed depth and a shadow map,
   a target that reads itself, the final picture, the first fill from guest memory and both ways back to it.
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
# RSX_RES_SCALE and RSX_SHADOW_SCALE at the start, then the choice of the host while the title runs
SCALES = ((None, None, '2', '2'), ('1', '1', '0.5', '1'), ('1.5', '2', '3', '0.5'), ('3', '0.5', '1', '1'), ('0.5', '4', '1.25', '1.5'))

UNIT = r'''
#include <stdio.h>
#include <stdlib.h>
#include "rsx_res_scale.h"
#include "rsx_fp_wpos.h"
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
        {"1.5.0", -1, 1, 1}, {"10", -1, 1, 1}, {"200%", -1, 1, 1}, {"99999999999999999999", -1, 1, 1} };
    for (size_t i = 0; i < sizeof parse / sizeof parse[0]; i++) {
        rsx_res_scale s = {9, 9};
        const int result = rsx_res_scale_parse(parse[i].text, &s);
        if (result != parse[i].result || s.num != parse[i].num || s.den != parse[i].den) {
            fprintf(stderr, "FAIL parse \"%s\": %d %u/%u\n", parse[i].text ? parse[i].text : "(unset)", result, s.num, s.den);
            return 1;
        }
    }
    uint32_t seen = 0;
    for (uint32_t q = 2; q <= 16; q++) {
        char text[8]; rsx_res_scale s;
        snprintf(text, sizeof text, "%u.%02u", q / 4, q % 4 * 25);
        CHECK(rsx_res_scale_parse(text, &s) == 1 && s.num * 4 == q * s.den);
        CHECK(rsx_res_scale_quarters(s) == q && !(seen >> q & 1u)); seen |= 1u << q;
        CHECK(rsx_res_scale_on(s) == (q != 4) && rsx_res_scale_factor(s) == (float)q / 4.0f);
        CHECK(rsx_res_scale_px(s, 0) == 0);
        for (uint32_t v = 1; v <= 4096; v++) {
            const uint32_t p = rsx_res_scale_px(s, v), exact = v * q;   /* in quarters of a pixel */
            CHECK(p >= 1 && (p == 1 || (p * 4 <= exact + 2 && p * 4 + 2 > exact)));
            if (!(v & 3)) CHECK(p * 4 == exact);
        }
        for (uint32_t size = 1; size <= 200; size++)
            for (uint32_t v = 0; v < size; v++) {
                const uint32_t p = rsx_res_scale_pick_at(s, v);
                CHECK(p < rsx_res_scale_px(s, size));
                if (q >= 4) CHECK(rsx_res_scale_spread_at(s, p, size) == v);
            }
        for (uint32_t size = 4; size <= 64; size += 4)   /* every host pixel lies over its pixel of the title */
            for (uint32_t p = 0; p < rsx_res_scale_px(s, size); p++) {
                const uint32_t v = rsx_res_scale_spread_at(s, p, size), centre = (2 * p + 1) * 2;   /* in units of 1/(2q) */
                CHECK(v < size && v * q <= centre && centre < (v + 1) * q);
            }
        /* rows of 4-byte and 8-byte pixels, with room behind each row */
        for (uint32_t bpp = 4; bpp <= 8; bpp += 4) {
            enum { W = 12, HH = 8 };
            const uint32_t pw = rsx_res_scale_px(s, W), ph = rsx_res_scale_px(s, HH);
            const size_t gp = W * bpp + 8, hp = pw * bpp + 12;
            unsigned char* g = (unsigned char*)malloc(gp * HH), *h = (unsigned char*)calloc(ph, hp), *b = (unsigned char*)malloc(gp * HH);
            for (size_t i = 0; i < gp * HH; i++) { g[i] = (unsigned char)(i * 37 + i / 7); b[i] = 0xEE; }
            CHECK(rsx_res_scale_spread_rows(h, hp, g, gp, W, HH, bpp, s) == 0);
            for (uint32_t y = 0; y < ph; y++) for (uint32_t x = 0; x < pw; x++)
                CHECK(!memcmp(h + y * hp + x * bpp, g + rsx_res_scale_spread_at(s, y, HH) * gp + rsx_res_scale_spread_at(s, x, W) * bpp, bpp));
            for (uint32_t y = 0; y < ph; y++) for (size_t i = pw * bpp; i < hp; i++) CHECK(!h[y * hp + i]);
            CHECK(rsx_res_scale_pick_rows(b, gp, h, hp, W, HH, bpp, s) == 0);
            for (uint32_t y = 0; y < HH; y++) {
                for (uint32_t x = 0; x < W; x++)
                    CHECK(!memcmp(b + y * gp + x * bpp, h + rsx_res_scale_pick_at(s, y) * hp + rsx_res_scale_pick_at(s, x) * bpp, bpp));
                if (q >= 4) CHECK(!memcmp(b + y * gp, g + y * gp, W * bpp));
                for (size_t i = W * bpp; i < gp; i++) CHECK(b[y * gp + i] == 0xEE);
            }
            CHECK(rsx_res_scale_pick_rows(b, W * bpp - 1, h, hp, W, HH, bpp, s) == -1 && rsx_res_scale_pick_rows(b, gp, h, pw * bpp - 1, W, HH, bpp, s) == -1);
            CHECK(rsx_res_scale_spread_rows(h, pw * bpp - 1, g, gp, W, HH, bpp, s) == -1 && rsx_res_scale_spread_rows(h, hp, g, W * bpp - 1, W, HH, bpp, s) == -1);
            CHECK(rsx_res_scale_pick_rows(b, gp, h, hp, 0, HH, bpp, s) == -1 && rsx_res_scale_spread_rows(h, hp, NULL, gp, W, HH, bpp, s) == -1);
            free(g); free(h); free(b);
        }
    }
    const rsx_res_scale empty = {0, 0};
    CHECK(rsx_res_scale_px(empty, 7) == 7 && rsx_res_scale_px(empty, 0) == 0 && !rsx_res_scale_on(empty));
    CHECK(rsx_res_scale_floor(2.0f) == 2 && rsx_res_scale_floor(2.75f) == 2 && rsx_res_scale_floor(-0.5f) == -1);
    CHECK(rsx_res_scale_ceil(2.0f) == 2 && rsx_res_scale_ceil(2.25f) == 3 && rsx_res_scale_ceil(-0.5f) == 0);

    static const struct { uint32_t w, h; int yes; } picture[] = {
        {1280, 720, 1}, {720, 1280, 1}, {1440, 1280, 1}, {1280, 1440, 1}, {2560, 720, 1}, {2560, 1440, 1}, {720, 2560, 1},
        {640, 360, 0}, {320, 180, 0}, {720, 720, 0}, {1280, 1280, 0}, {1024, 1024, 0}, {2048, 2048, 0}, {4096, 4096, 0}, {1024, 720, 0},
        {1280, 1024, 0}, {512, 1024, 0}, {64, 64, 0}, {1280, 2048, 0}, {0, 0, 0} };
    for (size_t i = 0; i < sizeof picture / sizeof picture[0]; i++)
        if (rsx_res_scale_picture(picture[i].w, picture[i].h, 1280, 720) != picture[i].yes) {
            fprintf(stderr, "FAIL picture %ux%u\n", picture[i].w, picture[i].h);
            return 1;
        }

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
    static const char after[] = "r0 = ((input.position*float4(2.0/3.0,2.0/3.0,1,1))).xyzw; r1 = -(input.position*float4(2.0/3.0,2.0/3.0,1,1)).yxzw + input.tc0;";
    const rsx_res_scale s = {3, 2};
    char text[256];
    strcpy(text, before); CHECK(rsx_fp_apply_wpos_scale(text, sizeof text, s) == 2 && !strcmp(text, after));
    strcpy(text, before); CHECK(rsx_fp_apply_wpos_scale(text, sizeof after, s) == 2 && !strcmp(text, after));
    strcpy(text, before); CHECK(rsx_fp_apply_wpos_scale(text, sizeof after - 1, s) == -1);
    strcpy(text, "input.tc0"); CHECK(rsx_fp_apply_wpos_scale(text, sizeof text, s) == 0 && !strcmp(text, "input.tc0"));
    return 0;
}
'''

UNIT_MUTANTS = {
    'any two decimals': ('rsx_res_scale.h', ' || hundredths % 25u) return -1;', ') return -1;'),
    'no upper limit': ('rsx_res_scale.h', '|| hundredths > 400u ', ''),
    'a text behind the number': ('rsx_res_scale.h', "if (*p < '0' || *p > '9' || digits == 4 || (point && decimals == 2)) return -1;",
                                 "if (*p < '0' || *p > '9' || digits == 4 || (point && decimals == 2)) break;"),
    'not reduced': ('rsx_res_scale.h', 'while (!(s.num & 1u) && !(s.den & 1u))', 'while (0)'),
    'a size rounded down': ('rsx_res_scale.h', '((uint64_t)v * s.num * 2u + s.den) / ((uint64_t)s.den * 2u)', '((uint64_t)v * s.num) / s.den'),
    'the first pixel, not the centre': ('rsx_res_scale.h', '(((uint64_t)v * 2u + 1u) * s.num', '(((uint64_t)v * 2u) * s.num'),
    'a fill by the first pixel': ('rsx_res_scale.h', '((uint64_t)p * 2u + 1u) * s.den', '((uint64_t)p * 2u) * s.den'),
    'a square is a picture': ('rsx_res_scale.h', 'w_side && h_side && w != h;', 'w_side && h_side;'),
    'a shadow map of any shape': ('rsx_res_scale.h', 'colour == depth && w == h &&', 'colour == depth &&'),
    'a shadow map of any size': ('rsx_res_scale.h', ' && w >= 512u', ''),
    'a shadow map of any format': ('rsx_res_scale.h', ' && (format & 31u) == 8u;', ';'),
    'a shadow map with a colour target': ('rsx_res_scale.h', 'return colour == depth && ', 'return '),
    'one side is enough': ('rsx_res_scale.h', 'w_side && h_side &&', '(w_side || h_side) &&'),
    'only the first source': ('rsx_fp_wpos.h', '((w[1] & 3u) == 1u || (w[2] & 3u) == 1u || (w[3] & 3u) == 1u)', '(w[1] & 3u) == 1u'),
    'a constant read as code': ('rsx_fp_wpos.h', "off += 16u;   /* an inline constant */", ";"),
    'behind the end': ('rsx_fp_wpos.h', '        if (w[0] & 1u) return 0;\n', ''),
    'the first read only': ('rsx_fp_wpos.h', '        count++;\n', '        count++; break;\n'),
    'no limit of the text': ('rsx_fp_wpos.h', 'if (used + to - from > hlsl_size) return -1;', ''),
}

FRAME_MUTANTS = {
    'viewport in pixels of the title': ('rsx_d3d12_backend.c', 'dvp.TopLeftX *= k; dvp.TopLeftY *= k; dvp.Width *= k; dvp.Height *= k;', ''),
    'scissor in pixels of the title': ('rsx_d3d12_backend.c', '                        dsc.right = rsx_res_scale_ceil(dvp.TopLeftX + dvp.Width);\n', ''),
    'window position of the host': ('rsx_d3d12_backend.c', 'if (wpos && rsx_fp_apply_wpos_scale(', 'if (0 && rsx_fp_apply_wpos_scale('),
    'one pipeline for both window positions': ('rsx_d3d12_backend.c', 'if (wpos) alpha_key |= rsx_res_scale_quarters(wpos_scale) << 8;', ''),
    'depth without the scale': ('rsx_d3d12_backend.c', 'const rsx_res_scale scale = dr_scale(dr);\n        if', 'const rsx_res_scale scale = rsx_res_scale_one();\n        if'),
    'a depth buffer that keeps its old size': ('rsx_d3d12_depth.h', '        surface->width = surface->height = 0;', '        ;'),
    'shadow map without the scale': ('rsx_d3d12_backend.c', 'if (dr->scale_group == SCALE_SHADOW) return s_d3d.shadow_scale;', ''),
    'a shadow map wherever colour and depth have one address': ('rsx_res_scale.h', 'return colour == depth && w == h && w >= 512u && (format & 31u) == 8u;', 'return colour == depth;'),
    'the address decides before the size': ('rsx_d3d12_backend.c', 'if (!dr->rt_off || (rsx_res_scale_on(s_d3d.res_scale) &&', 'if (!dr->rt_off || (dr->rt_off != dr->zeta_off && rsx_res_scale_on(s_d3d.res_scale) &&'),
    'another program for each scale of the shadow map': ('rsx_d3d12_backend.c', 'if (!rsx_res_scale_on(scale) || dr->scale_group == SCALE_SHADOW) {', 'if (!rsx_res_scale_on(scale)) {'),
    'packed depth from the wrong pixel': ('rsx_d3d12_native_depth.inc', 'uint2 at=(p.xy*2+1)*scale.x/(scale.y*2);', 'uint2 at=p.xy;'),
    'first fill without the scale': ('rsx_d3d12_backend.c', 'if (rsx_res_scale_spread_rows(host, host_pitch, mp, pitch, w, h, bpp, scale))',
                                     'if (rsx_res_scale_spread_rows(host, host_pitch, mp, pitch, w, h, bpp, rsx_res_scale_one()))'),
    'snapshot in the size of the title': ('rsx_d3d12_backend.c', 'td.Width = off_rt_host_w(r); td.Height = off_rt_host_h(r);', 'td.Width = r->w; td.Height = r->h;'),
    'read-back of the first pixels': ('rsx_cpu_surface.inc', 'rsx_res_scale_pick_rows(one,row,mapped,pitch,width,r->h,bpp,scale)',
                                      'rsx_res_scale_pick_rows(one,row,mapped,pitch,width,r->h,bpp,rsx_res_scale_one())'),
    'a new scale without new display buffers': ('rsx_d3d12_backend.c', '        display_resize();\n', ''),
    'every target in the scale of the picture': ('rsx_d3d12_backend.c', '    if (dr->scale_group == SCALE_PICTURE) return', '    if (1) return'),
    'the draws of a colour target not together': ('rsx_d3d12_backend.c', 'of[n++] = scale_surface(&count, dr->rt_off, dr->rt_off ? dr->rt_w', 'of[n++] = scale_surface(&count, dr->rt_off ? dr->rt_off + d + 1u : 0u, dr->rt_off ? dr->rt_w'),
    'the draws of a depth buffer not together': ('rsx_d3d12_backend.c', 'if (depth) of[n++] =', 'if (0) of[n++] ='),
    'the last kind decides': ('rsx_d3d12_backend.c', 'if (s_scale_surface[other].kind > kind) kind = s_scale_surface[other].kind;', ''),
    'a change that the start refuses': ('rsx_d3d12_backend.c', ' && rsx_res_scale_on(scale) && !res_scale_allowed()) return -1;', ' && 0) return -1;'),
    'no way back to the size of the title': ('rsx_d3d12_backend.c', ' >= 0 && rsx_res_scale_on(scale) && !res_scale_allowed()', ' >= 0 && !res_scale_allowed()'),
}


def overlay(work, edit):
    """The compiler option that puts a file with one text replaced over the one of the video sources."""
    name, before, after = edit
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


def run_frames(environment, exe, work, scale, hardware=False, switches=None):
    picture, shadow, *chosen = scale
    env = {k: v for k, v in environment.items() if not k.startswith(('RSX_', 'CELLMARK_', 'GCM_', 'D3D12_'))}
    env.update(RSX_HEADLESS='1', RSX_DEPTH_TEXTURE='1', RSX_DEPTH_ALIAS='1', RSX_CPU_SURFACE_PREFETCH='01480000')
    if not hardware:
        env['RSX_D3D12_WARP'] = '1'
    if picture is not None:
        env['RSX_RES_SCALE'] = picture
    if shadow is not None:
        env['RSX_SHADOW_SCALE'] = shadow
    env.update(switches or {})
    result = subprocess.run([str(exe), picture or '', shadow or '', *chosen], cwd=work, env=env, capture_output=True, text=True, errors='replace', timeout=300)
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
            for header in ('rsx_res_scale.h', 'rsx_fp_wpos.h'):
                text = (VIDEO / header).read_text(encoding='utf-8')
                if header == edit[0]:
                    assert text.count(edit[1]) >= 1, name
                    text = text.replace(edit[1], edit[2], 1)
                (video / header).write_text(text, encoding='utf-8')
            assert unit(environment, work, video), 'accepted: ' + name
        frames = 'frames skipped (Windows only)'
        if os.name == 'nt':
            exe = build_frames(environment, root / 'frames')
            for scale in SCALES:
                failure = run_frames(environment, exe, root / 'frames', scale, args.hardware)
                assert not failure, f'{scale}:\n{failure}'
            for bad in ({'RSX_RES_SCALE': '1.3'}, {'RSX_SHADOW_SCALE': '8'}):   # the backend refuses to start
                failure = run_frames(environment, exe, root / 'frames', (None, None, '1', '1'), switches=bad)
                assert 'take a multiple of 0.25 from 0.5 to 4' in failure, (bad, failure)
            count = 0
            if not args.no_frame_mutants:
                def one(item):
                    index, (name, edit) = item
                    work = root / f'mutant{index}'
                    mutant = build_frames(environment, work, overlay(work, edit))
                    return name, any(run_frames(environment, mutant, work, scale) for scale in (SCALES[2], SCALES[0]))
                with ThreadPoolExecutor(4) as pool:
                    for name, caught in pool.map(one, enumerate(FRAME_MUTANTS.items())):
                        assert caught, 'accepted: ' + name
                        count += 1
            frames = f'frames at {len(SCALES)} pairs of scales, {count} broken backends rejected'
    print(f'PASS resolution scale: arithmetic and program scan, {len(UNIT_MUTANTS)} mutants rejected; {frames}')


if __name__ == '__main__':
    sys.exit(main())
