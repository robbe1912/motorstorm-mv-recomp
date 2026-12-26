#!/usr/bin/env python3
"""Verify SSE4.1/SSSE3 vertex fetch bit-exactness against scalar reference and reject mutants."""
import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
VIDEO = ROOT / 'vendor/ps3recomp/libs/video'
INCLUDE = ROOT / 'vendor/ps3recomp/include'

TEST_C = r'''
#include "rsx_vertex_fetch.h"
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define GUEST_BYTES (4u << 20)
static u8 s_guest[GUEST_BYTES];
u8* vm_base = s_guest;

/* Non-linear MAIN IO map: page 0 -> page 2, page 1 -> page 0, page 2 -> page 3, page 3 -> page 1. */
static const u32 s_io_map[4] = { 2u, 0u, 3u, 1u };

u32 cellGcmResolveLocated(int location, u32 offset)
{
    if (location) return offset & (GUEST_BYTES - 1u);
    u32 page = (offset >> 20) & 3u;
    return (s_io_map[page] << 20) | (offset & 0xFFFFFu);
}

u32 cellGcmResolveOffset(u32 offset)
{
    return cellGcmResolveLocated(0, offset);
}

static void fail(const char* msg, u32 a, u32 b, u32 c, u32 got, u32 want)
{
    fprintf(stderr, "FAIL %s (a=%u b=%u c=%u got=0x%08X want=0x%08X)\n",
            msg, a, b, c, got, want);
    exit(1);
}

static u32 fbits(float f)
{
    u32 u;
    memcpy(&u, &f, 4);
    return u;
}

static void put_be16(u8* p, u16 v)
{
    p[0] = (u8)(v >> 8);
    p[1] = (u8)(v & 0xFFu);
}

static void put_be32(u8* p, u32 v)
{
    p[0] = (u8)(v >> 24);
    p[1] = (u8)(v >> 16);
    p[2] = (u8)(v >> 8);
    p[3] = (u8)(v & 0xFFu);
}

static void check_vec4(const char* tag, u32 idx, u32 n, const float got[4], const float want[4])
{
    for (u32 lane = 0; lane < 4u; ++lane) {
        u32 gb = fbits(got[lane]);
        u32 wb = fbits(want[lane]);
        if (gb != wb) fail(tag, idx, n, lane, gb, wb);
    }
}

static void init_const_regs(rsx_state* st)
{
    /* Distinct bit patterns including -0.0f and a NaN payload to verify exact lane preservation. */
    const u32 cbits[4] = { 0x80000000u, 0x3F800000u, 0x7FC12345u, 0xBF400000u };
    for (u32 a = 0; a < 16u; ++a) {
        for (u32 l = 0; l < 4u; ++l) {
            u32 b = cbits[l] ^ (a * 0x00010101u);
            if (l == 2) b = 0x7FC00000u | (a << 8) | 0x45u;
            memcpy(&st->vertex_data4f[a][l], &b, 4);
        }
    }
}

static void test_exhaustive_unorm8_uint8(int use_stream)
{
    rsx_state st;
    memset(&st, 0, sizeof st);
    init_const_regs(&st);
    const u32 off = 0x1000u;
    for (u32 v = 0; v < 256u; ++v) {
        s_guest[off + v * 5u + 0u] = (u8)v;
        s_guest[off + v * 5u + 1u] = (u8)((v * 37u + 11u) & 0xFFu);
        s_guest[off + v * 5u + 2u] = (u8)(255u - v);
        s_guest[off + v * 5u + 3u] = (u8)((v ^ 0xA5u) & 0xFFu);
        s_guest[off + v * 5u + 4u] = 0xEEu;
    }
    const u32 types[2] = { 4u, 7u };
    const char* names[2] = { "unorm8", "uint8" };
    for (u32 ti = 0; ti < 2u; ++ti) {
        for (u32 n = 1u; n <= 4u; ++n) {
            st.vertex_attribs[0].enabled = 1;
            st.vertex_attribs[0].offset = off; /* LOCAL */
            st.vertex_attribs[0].stride = 5u;  /* unaligned stride */
            st.vertex_attribs[0].size = n;
            st.vertex_attribs[0].type = types[ti];
            const u8 slots[1] = { 0 };
            rsx_vertex_fetch_plan plan;
            rsx_vertex_fetch_plan_init(&plan, &st, slots, 1u);
            RSX_VPLAN_ALIGN16 rsx_vertex_value out_simd[256];
            rsx_vertex_value out_scalar[256];
            plan.sse41 = (u8)rsx_vplan_sse41();
            rsx_fetch_vertex_plan_range(&plan, 0u, 256u, 1u, out_simd, use_stream);
            plan.sse41 = 0u;
            rsx_fetch_vertex_plan_range(&plan, 0u, 256u, 1u, out_scalar, 0);
            for (u32 v = 0; v < 256u; ++v) {
                float ref[4];
                rsx_fetch_attrib(&st, 0, v, ref);
                check_vec4(names[ti], v, n, out_simd[v].v, ref);
                check_vec4(names[ti], v, n, out_scalar[v].v, ref);
            }
        }
    }
}

static void test_exhaustive_s16(int use_stream)
{
    rsx_state st;
    memset(&st, 0, sizeof st);
    init_const_regs(&st);
    const u32 off = 0x4000u;
    const u32 count = 16384u; /* 16384 * 4 = 65536 all s16 values */
    for (u32 v = 0; v < count; ++v) {
        u8* p = s_guest + off + v * 9u; /* unaligned stride 9 */
        for (u32 c = 0; c < 4u; ++c) {
            u16 val = (u16)(v * 4u + c);
            put_be16(p + c * 2u, val);
        }
        p[8] = 0xCCu;
    }
    const u32 types[2] = { 1u, 5u };
    const char* names[2] = { "snorm16", "sint16" };
    for (u32 ti = 0; ti < 2u; ++ti) {
        for (u32 n = 1u; n <= 4u; ++n) {
            st.vertex_attribs[0].enabled = 1;
            st.vertex_attribs[0].offset = off;
            st.vertex_attribs[0].stride = 9u;
            st.vertex_attribs[0].size = n;
            st.vertex_attribs[0].type = types[ti];
            const u8 slots[1] = { 0 };
            rsx_vertex_fetch_plan plan;
            rsx_vertex_fetch_plan_init(&plan, &st, slots, 1u);
            rsx_vertex_value* out_simd = (rsx_vertex_value*)malloc(count * sizeof(rsx_vertex_value));
            if (!out_simd) exit(2);
            plan.sse41 = (u8)rsx_vplan_sse41();
            rsx_fetch_vertex_plan_range(&plan, 0u, count, 1u, out_simd, use_stream);
            for (u32 v = 0; v < count; ++v) {
                float ref[4];
                rsx_fetch_attrib(&st, 0, v, ref);
                check_vec4(names[ti], v, n, out_simd[v].v, ref);
            }
            free(out_simd);
        }
    }
}

static void test_exhaustive_f16(void)
{
    rsx_state st;
    memset(&st, 0, sizeof st);
    init_const_regs(&st);
    const u32 off = 0x50000u;
    const u32 count = 16384u; /* 16384 * 4 = 65536 all f16 patterns */
    for (u32 v = 0; v < count; ++v) {
        u8* p = s_guest + off + v * 9u;
        for (u32 c = 0; c < 4u; ++c) put_be16(p + c * 2u, (u16)(v * 4u + c));
        p[8] = 0x77u;
    }
    const int host_f16c = rsx_vplan_f16c();
    for (int f16c = 0; f16c <= host_f16c; ++f16c) {
        for (u32 n = 1u; n <= 4u; ++n) {
            st.vertex_attribs[0].enabled = 1;
            st.vertex_attribs[0].offset = off;
            st.vertex_attribs[0].stride = 9u;
            st.vertex_attribs[0].size = n;
            st.vertex_attribs[0].type = 3u;
            const u8 slots[1] = { 0 };
            rsx_vertex_fetch_plan plan;
            rsx_vertex_fetch_plan_init(&plan, &st, slots, 1u);
            rsx_vertex_value* out_simd = (rsx_vertex_value*)malloc(count * sizeof(rsx_vertex_value));
            rsx_vertex_value* out_scalar = (rsx_vertex_value*)malloc(count * sizeof(rsx_vertex_value));
            if (!out_simd || !out_scalar) exit(2);
            plan.f16c = (u8)f16c;
            plan.sse41 = (u8)rsx_vplan_sse41();
            rsx_fetch_vertex_plan_range(&plan, 0u, count, 1u, out_simd, 1);
            plan.sse41 = 0u;
            rsx_fetch_vertex_plan_range(&plan, 0u, count, 1u, out_scalar, 0);
            for (u32 v = 0; v < count; ++v) {
                check_vec4(f16c ? "f16-f16c" : "f16-int", v, n, out_simd[v].v, out_scalar[v].v);
            }
            free(out_simd);
            free(out_scalar);
        }
    }
}

static void test_f32_and_cmp(void)
{
    rsx_state st;
    memset(&st, 0, sizeof st);
    init_const_regs(&st);
    const u32 edge_f32[] = {
        0x00000000u, 0x80000000u, 0x3F800000u, 0xBF800000u,
        0x7F800000u, 0xFF800000u, 0x7FC00001u, 0x7F800001u,
        0xFFC12345u, 0x00000001u, 0x807FFFFFu, 0x7F7FFFFFu,
        0xFF7FFFFFu, 0x3EAAAAABu, 0xC3123456u, 0x00800000u
    };
    const u32 off = 0x100000u;
    const u32 count = 77u; /* non-multiple of 32 */
    for (u32 v = 0; v < count; ++v) {
        u8* p = s_guest + off + v * 19u; /* unaligned stride 19 */
        for (u32 c = 0; c < 4u; ++c) put_be32(p + c * 4u, edge_f32[(v * 3u + c) & 15u]);
        p[16] = 0xAAu; p[17] = 0xBBu; p[18] = 0xCCu;
    }
    for (u32 n = 1u; n <= 4u; ++n) {
        st.vertex_attribs[0].enabled = 1;
        st.vertex_attribs[0].offset = off;
        st.vertex_attribs[0].stride = 19u;
        st.vertex_attribs[0].size = n;
        st.vertex_attribs[0].type = 2u;
        const u8 slots[1] = { 0 };
        rsx_vertex_fetch_plan plan;
        rsx_vertex_fetch_plan_init(&plan, &st, slots, 1u);
        RSX_VPLAN_ALIGN16 rsx_vertex_value out_simd[77];
        plan.sse41 = (u8)rsx_vplan_sse41();
        rsx_fetch_vertex_plan_range(&plan, 0u, count, 1u, out_simd, 1);
        for (u32 v = 0; v < count; ++v) {
            float ref[4];
            rsx_fetch_attrib(&st, 0, v, ref);
            check_vec4("f32", v, n, out_simd[v].v, ref);
        }
    }
    /* CMP (type 6) */
    const u32 cmp_words[] = {
        0x00000000u, 0xFFFFFFFFu, 0x7FFFFFFFu, 0x80000000u,
        0x000003FFu, 0x00000400u, 0x001FF800u, 0x00200000u,
        0x7FC00000u, 0x80000000u, 0x12345678u, 0x9ABCDEF0u
    };
    const u32 cmp_n = (u32)(sizeof(cmp_words) / sizeof(cmp_words[0]));
    for (u32 v = 0; v < cmp_n; ++v) put_be32(s_guest + off + v * 7u, cmp_words[v]);
    st.vertex_attribs[0].offset = off;
    st.vertex_attribs[0].stride = 7u;
    st.vertex_attribs[0].size = 3u;
    st.vertex_attribs[0].type = 6u;
    const u8 slots[1] = { 0 };
    rsx_vertex_fetch_plan plan;
    rsx_vertex_fetch_plan_init(&plan, &st, slots, 1u);
    RSX_VPLAN_ALIGN16 rsx_vertex_value out_cmp[16];
    plan.sse41 = (u8)rsx_vplan_sse41();
    rsx_fetch_vertex_plan_range(&plan, 0u, cmp_n, 1u, out_cmp, 1);
    for (u32 v = 0; v < cmp_n; ++v) {
        float ref[4];
        rsx_fetch_attrib(&st, 0, v, ref);
        check_vec4("cmp", v, 3u, out_cmp[v].v, ref);
    }
}

static void test_page_crossing_freq_and_indexed(void)
{
    rsx_state st;
    memset(&st, 0, sizeof st);
    init_const_regs(&st);
    /* Fill all 4 MiB with distinct per-1-MiB-page bytes */
    for (u32 i = 0; i < GUEST_BYTES; ++i)
        s_guest[i] = (u8)((i * 131u + (i >> 12) * 17u + (i >> 20) * 53u) & 0xFFu);

    /* Multi-slot compact layout crossing a 1 MiB MAIN IO page boundary at 0x0FFFC0. */
    st.vertex_attribs[0].enabled = 1;
    st.vertex_attribs[0].offset = 0x80000000u | 0x0FFFC0u; /* MAIN page 0 -> crosses to page 1! */
    st.vertex_attribs[0].stride = 16u;
    st.vertex_attribs[0].size = 3u;
    st.vertex_attribs[0].type = 2u;

    st.vertex_attribs[2].enabled = 1;
    st.vertex_attribs[2].offset = 0x000200u; /* LOCAL, DIVIDE freq 3 */
    st.vertex_attribs[2].stride = 8u;
    st.vertex_attribs[2].size = 4u;
    st.vertex_attribs[2].type = 1u;
    st.vertex_attribs[2].frequency = 3u;

    st.vertex_attribs[5].enabled = 0; /* Disabled: must emit constant register */

    st.vertex_attribs[8].enabled = 1;
    st.vertex_attribs[8].offset = 0x000800u; /* LOCAL, MODULO freq 5 */
    st.vertex_attribs[8].stride = 4u;
    st.vertex_attribs[8].size = 2u;
    st.vertex_attribs[8].type = 4u;
    st.vertex_attribs[8].frequency = 5u;
    st.frequency_divider_op = 1u << 8;

    st.vertex_attribs[11].enabled = 1;
    st.vertex_attribs[11].offset = 0x001000u; /* Unknown type 0 -> rsx_fetch_attrib fallback */
    st.vertex_attribs[11].stride = 16u;
    st.vertex_attribs[11].size = 4u;
    st.vertex_attribs[11].type = 0u;

    const u8 layout[5] = { 0, 2, 5, 8, 11 };
    const u32 nslots = 5u;
    const u32 count = 70u;
    rsx_vertex_fetch_plan plan;
    rsx_vertex_fetch_plan_init(&plan, &st, layout, nslots);
    plan.sse41 = (u8)rsx_vplan_sse41();

    RSX_VPLAN_ALIGN16 rsx_vertex_value out_range[70 * 5];
    rsx_fetch_vertex_plan_range(&plan, 0u, count, nslots, out_range, 1);
    for (u32 v = 0; v < count; ++v) {
        for (u32 k = 0; k < nslots; ++k) {
            float ref[4];
            rsx_fetch_attrib(&st, layout[k], v, ref);
            check_vec4("page-freq-range", v, layout[k], out_range[v * nslots + k].v, ref);
        }
    }

    u32 indices[70];
    for (u32 i = 0; i < count; ++i) indices[i] = (i * 29u + 7u) % count;
    RSX_VPLAN_ALIGN16 rsx_vertex_value out_idx[70 * 5];
    rsx_fetch_vertex_plan_indices(&plan, indices, count, nslots, out_idx, 1);
    for (u32 i = 0; i < count; ++i) {
        for (u32 k = 0; k < nslots; ++k) {
            float ref[4];
            rsx_fetch_attrib(&st, layout[k], indices[i], ref);
            check_vec4("page-freq-idx", i, layout[k], out_idx[i * nslots + k].v, ref);
        }
    }
}

/* Divide and modulo streams at each start in a period, over more than one tile, with a constant slot
 * between them. Each value must equal the one of the reference fetch. */
static void test_frequency_runs(void)
{
    static const u32 freqs[] = { 1u, 2u, 3u, 4u, 5u, 7u, 16u, 31u, 32u, 33u, 36u, 64u, 100u, 1000u };
    static const u32 firsts[] = { 0u, 1u, 2u, 31u, 32u, 35u, 63u, 99u, 100u, 999u, 4097u, 0xFFFFFFFFu - 99u, 0xFFFFFFFFu - 40u };
    static const u32 counts[] = { 1u, 2u, 31u, 32u, 33u, 96u, 100u };
    static const u32 offsets[] = { 0x000200u, 0x80000000u | 0x0FFF00u, 0x0FFFF0u };
    rsx_state st;
    for (u32 i = 0; i < GUEST_BYTES; ++i)
        s_guest[i] = (u8)((i * 151u + (i >> 11) * 29u + (i >> 20) * 71u) & 0xFFu);
    const u8 layout[5] = { 1, 4, 6, 9, 12 };
    for (u32 type = 1u; type <= 7u; ++type)
    for (u32 fi = 0; fi < sizeof freqs / sizeof *freqs; ++fi)
    for (u32 oi = 0; oi < sizeof offsets / sizeof *offsets; ++oi) {
        memset(&st, 0, sizeof st);
        init_const_regs(&st);
        for (u32 k = 0; k < 4u; ++k) {
            const u32 a = layout[k == 2u ? 4u : k];
            st.vertex_attribs[a].enabled = 1;
            st.vertex_attribs[a].offset = offsets[oi] + k * 4u;
            st.vertex_attribs[a].stride = 12u + 4u * k;
            st.vertex_attribs[a].size = 1u + (k + type) % 4u;
            st.vertex_attribs[a].type = type;
            st.vertex_attribs[a].frequency = k == 3u ? 0u : freqs[fi];
        }
        st.frequency_divider_op = 1u << layout[1];
        rsx_vertex_fetch_plan plan;
        rsx_vertex_fetch_plan_init(&plan, &st, layout, 5u);
        for (u32 si = 0; si < sizeof firsts / sizeof *firsts; ++si)
        for (u32 ci = 0; ci < sizeof counts / sizeof *counts; ++ci)
        for (int form = 0; form < 4; ++form) {   /* bit 0: staged; bit 1: by index */
            RSX_VPLAN_ALIGN16 rsx_vertex_value out[100 * 5];
            u32 index[100];
            for (u32 v = 0; v < counts[ci]; ++v) index[v] = firsts[si] + v;
            memset(out, 0x5A, sizeof out);
            if (form & 2) rsx_fetch_vertex_plan_indices(&plan, index, counts[ci], 5u, out, form & 1);
            else rsx_fetch_vertex_plan_range(&plan, firsts[si], counts[ci], 5u, out, form & 1);
            for (u32 v = 0; v < counts[ci]; ++v)
                for (u32 k = 0; k < 5u; ++k) {
                    float ref[4];
                    rsx_fetch_attrib(&st, layout[k], firsts[si] + v, ref);
                    check_vec4("frequency-run", v, (type << 16) | (freqs[fi] << 4) | k, out[v * 5u + k].v, ref);
                }
        }
    }
}

int main(void)
{
    if (!rsx_vplan_sse41()) {
        fprintf(stderr, "NOTE: host CPU lacks SSE4.1; verifying scalar path only\n");
    }
    test_exhaustive_unorm8_uint8(1);
    test_exhaustive_unorm8_uint8(0);
    test_exhaustive_s16(1);
    test_exhaustive_f16();
    test_f32_and_cmp();
    test_page_crossing_freq_and_indexed();
    test_frequency_runs();
    printf("PASS rsx_vertex_simd (sse41=%d f16c=%d)\n", rsx_vplan_sse41(), rsx_vplan_f16c());
    return 0;
}
'''

MUTANTS = [
    ('bswap32-dropped',
     '__m128i v = _mm_shuffle_epi8(_mm_loadu_si128((const __m128i*)p), shuf32);',
     '__m128i v = _mm_loadu_si128((const __m128i*)p);'),
    ('unorm8-inexact',
     'const __m128 k_lo = _mm_set1_ps(0x1.010102p-16f);',
     'const __m128 k_lo = _mm_set1_ps(0.0f);'),
    ('snorm16-inexact',
     'const __m128 k_lo = _mm_set1_ps(0x1.0002p-30f);',
     'const __m128 k_lo = _mm_set1_ps(0.0f);'),
    ('f16-bias-wrong',
     '_mm_slli_epi32(_mm_add_epi32(exp, _mm_set1_epi32(112)), 23), man);',
     '_mm_slli_epi32(_mm_add_epi32(exp, _mm_set1_epi32(113)), 23), man);'),
    ('blend-const-dropped',
     '_mm_storeu_si128((__m128i*)o, _mm_blend_epi16(v, ci, 0xC0));',
     '_mm_storeu_si128((__m128i*)o, v);'),
    ('page-cross-unchecked',
     'if (!slot_freq && no_wrap && d_last < (u64)s->page_room && d_last >= d0) {',
     'if (!slot_freq && no_wrap && (d_last >= d0 || d_last < (u64)s->page_room)) {'),
    ('range-constants-once-without-staging', 'first + pos, n, layout_count, work,\n                                                   !use_stream || pos == 0);', 'first + pos, n, layout_count, work, pos == 0);'),
    ('range-constants-never-written', 'first + pos, n, layout_count, work,\n                                                   !use_stream || pos == 0);', 'first + pos, n, layout_count, work, 0);'),
    ('index-constants-once-without-staging', 'indices + pos, n, layout_count, work,\n                                                 !use_stream || pos == 0);', 'indices + pos, n, layout_count, work, pos == 0);'),
    ('index-constants-never-written', 'indices + pos, n, layout_count, work,\n                                                 !use_stream || pos == 0);', 'indices + pos, n, layout_count, work, 0);'),
    ('divide-full-first-run', 'u32 left = f - first % f;', 'u32 left = f;'),
    ('divide-run-too-short', '        left = f;\n', '        left = f - 1u ? f - 1u : 1u;\n'),
    ('divide-page-unchecked', 'ptrs[n] = (d < s->page_room)', 'ptrs[n] = (d < s->page_room + 0x100000u)'),
    ('modulo-restart-dropped', 'if (++ei == f) ei = 0;', '++ei;'),
    ('modulo-linear-over-restart', 'if (ei + (u64)tile_n <= f && ', 'if ('),
    ('modulo-linear-page-unchecked', ' && ((u64)ei + tile_n - 1u) * stride < s->page_room) {', ') {'),
    ('index-wrap-unchecked', '} else if (slot_freq && no_wrap) {', '} else if (slot_freq) {'),
]


def compile_and_run(out_dir, name, header_text, env, compiler, is_msvc):
    d = out_dir / name
    d.mkdir(parents=True, exist_ok=True)
    hdr = d / 'rsx_vertex_fetch.h'
    hdr.write_text(header_text, encoding='utf-8')
    src = d / 'test_simd.c'
    src.write_text(TEST_C, encoding='utf-8')
    fetch_c = VIDEO / 'rsx_vertex_fetch.c'
    exe = d / ('test_simd.exe' if os.name == 'nt' else 'test_simd')
    if is_msvc:
        cmd = [compiler, '/nologo', '/TC', '/std:c17', '/O2', '/W3',
               '/I' + str(d), '/I' + str(VIDEO), '/I' + str(INCLUDE),
               str(src), str(fetch_c),
               '/Fe:' + str(exe), '/Fo' + str(d) + os.sep]
    else:
        cmd = [compiler, '-std=c17', '-O2', '-Wall', '-Wextra', '-Werror',
               '-I' + str(d), '-I' + str(VIDEO), '-I' + str(INCLUDE),
               str(src), str(fetch_c), '-o', str(exe), '-lm']
    b = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=120)
    (d / 'build.log').write_text(b.stdout + b.stderr, encoding='utf-8')
    if b.returncode != 0:
        return dict(name=name, build=b.returncode, log=(b.stdout + b.stderr)[-2000:])
    r = subprocess.run([str(exe)], env=env, capture_output=True, text=True, timeout=60)
    return dict(name=name, build=0, run=r.returncode, out=(r.stdout + r.stderr).strip())


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--mutants', action='store_true')
    ap.add_argument('--cc', default=os.environ.get('CC'))
    args = ap.parse_args()
    env = os.environ.copy()
    is_msvc = False
    if os.name == 'nt' and not args.cc:
        from project import build_environment
        env = build_environment()
        compiler = env['MV_CLANG']
        is_msvc = True
    else:
        compiler = shutil.which(args.cc or 'cc')
        if not compiler:
            raise SystemExit('C compiler not found')
        is_msvc = Path(compiler).name.lower() in {'cl', 'cl.exe', 'clang-cl', 'clang-cl.exe'}

    header_path = VIDEO / 'rsx_vertex_fetch.h'
    header_text = header_path.read_text(encoding='utf-8').replace('\r\n', '\n')
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ')
    out_dir = ROOT / 'temp/checks' / ('rsx-vertex-simd-' + stamp)
    out_dir.mkdir(parents=True)

    res = compile_and_run(out_dir, 'actual', header_text, env, compiler, is_msvc)
    results = [res]
    ok = res.get('build') == 0 and res.get('run') == 0
    print(('PASS ' if ok else 'FAIL ') + 'actual: ' + str(res.get('out') or res.get('log', '')))
    if ok and args.mutants:
        for name, old, new in MUTANTS:
            if header_text.count(old) != 1:
                print(f'FAIL mutant {name}: anchor count={header_text.count(old)}')
                ok = False
                continue
            mr = compile_and_run(out_dir, 'mutant-' + name, header_text.replace(old, new, 1),
                                 env, compiler, is_msvc)
            results.append(mr)
            caught = mr.get('build') == 0 and mr.get('run') != 0
            print(f"{'PASS mutant caught' if caught else 'FAIL mutant NOT caught'} {name}: {mr.get('out') or mr.get('log', '')}")
            ok = ok and caught

    inputs = [header_path, VIDEO / 'rsx_vertex_fetch.c', VIDEO / 'rsx_vertex_decode_tables.h', Path(__file__)]
    (out_dir / 'result.json').write_text(json.dumps(dict(
        ok=ok, compiler=compiler, results=results,
        source_hashes={str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in inputs}
    ), indent=2), encoding='utf-8')
    print('Evidence:', out_dir)
    if not ok:
        sys.exit(1)


if __name__ == '__main__':
    main()
