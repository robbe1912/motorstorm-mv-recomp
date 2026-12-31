"""Check the CPU deformation buffer (#346): its switches, the read paths it owns and the sampler path of the game.

The runtime fixture compiles the production switch code, the record lookup and the two public read functions next to
a model of the backend names. The query fixture compiles the production read block of deformation_query.cpp with the
production depth sampler and authored read services. Text checks hold the switch wiring of the backend and of the
game. The vendor backend compiles syntax-only on Windows. Mutants of the production text must fail."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = "libs/video/"
BACKEND, CPU_SURFACE, DEFORM, HEADER = (RUNTIME + name for name in (
    "rsx_d3d12_backend.c", "rsx_cpu_surface.inc", "rsx_deform_surface.inc", "rsx_deform_surface.h"))
QUERY = "src/motorstorm/deformation_query.cpp"

LIMITS = "#ifndef RSX_DEFORM_TARGETS_MAX"
PIXEL = "/* ---- the pixel operation of a paint draw (section B)"
CAPTURE = " * A. Capture: the inputs of the paint draws."
RECORD = "/* RSX_DEFORM_DUMP: one painted texel"
RECORD_GET = "/* Renderer thread. The record of the target of dr."
SAMPLE = "int rsx_deform_sample(uint32_t address, const uint32_t offsets[4], unsigned char out[4])"
SAMPLE_WAIT = "/* ---- the wait of a read for the end of a paint"
WHEEL_STATICS = "static _Atomic u64 s_deform_wheel_frame, s_deform_wheel_frames;"
WHEEL = "void rsx_deform_wheel_log(uint32_t address, uint32_t offset, const char* level,"
TIME = "static double deform_time_ms(void)"
DEFORM_INIT = "static void rsx_deform_init(void)"
BATCH = "static void rsx_deform_batch_end(void)"
BLOCK_START = "    patch = {{}, plan.x_fraction, plan.y_fraction};"
BLOCK_END = "    result = motorstorm::game::sample_deformation_depth(patch, mode);"
CPU_BRANCH = "    if (deform == 1 && cpu_count == 4) {"
ELSE_BRANCH = "    } else {"
TRUE_SIZE = "if (!rsx_deform_true_size(raw) && (!w || w > 2048 || !h || h > 2048)) { w = 0; h = 0; }"
AUTO_NOTE = ("rsx_deform_note_target(raw, st->surface_format, st->surface_color_pitch[sel],\n"
             "                           st->surface_clip_w, st->surface_clip_h);")
OWNED = "s_cpu_surface_deform.owned&&s_cpu_surface_deform.owned(r->off)"
WRITTEN = "cpu_surface_written(cur_rt,cur_m);if(dr->cpu_painted)cpu_surface_painted(cur_rt);"
PROTOTYPES = (
    r"int\s+rsx_deform_mode\s*\(\s*void\s*\)\s*;",
    r"int\s+rsx_deform_sample\s*\(\s*uint32_t\s+\w+\s*,\s*const\s+uint32_t\s+\w+\s*\[\s*4\s*\]\s*,\s*unsigned\s+char\s+\w+\s*\[\s*4\s*\]\s*\)\s*;",
    r"void\s+rsx_deform_wheel_log\s*\(\s*uint32_t\s+\w+\s*,\s*uint32_t\s+\w+\s*,\s*const\s+char\s*\*\s*\w+\s*,\s*"
    r"const\s+unsigned\s+char\s+\w+\s*\[\s*4\s*\]\s*,\s*const\s+unsigned\s+char\s+\w+\s*\[\s*4\s*\]\s*\)\s*;",
    r"void\s+rsx_deform_yield\s*\(\s*void\s*\)\s*;",
)


def function(source, start):
    """One production function, from its definition to its closing brace. A
    declaration that ends with a semicolon is not the definition."""
    first, brace = source.find(start), -1
    while first >= 0:
        brace, semi = source.find("{", first), source.find(";", first)
        if semi < 0 or 0 <= brace < semi:
            break
        first = source.find(start, first + len(start))
    assert first >= 0 and brace >= 0, "missing production function " + start
    depth, end = 1, brace + 1
    while depth:
        depth += (source[end] == "{") - (source[end] == "}")
        end += 1
    return source[first:end]


def block(query):
    """The read block of the production query: from the patch to the result."""
    assert query.count(BLOCK_START) == 1 and query.count(BLOCK_END) == 1, "the read block of the query moved"
    return query[query.index(BLOCK_START):query.index(BLOCK_END) + len(BLOCK_END)]


def wiring(backend, cpu, deform, header, query):
    """Order and hooks that the models cannot run. Each assertion names the rule."""
    assert backend.count('#include "rsx_deform_surface.inc"') == 1, "one include of the deform file"
    assert backend.index('#include "rsx_cpu_surface.inc"') < backend.index('#include "rsx_deform_surface.inc"'), \
        "the deform file follows rsx_cpu_surface.inc, whose names it uses"
    sites = ([(m.start(), "cpu") for m in re.finditer(r"cpu_surface_capture\(dr\);", backend)]
             + [(m.start(), "deform") for m in re.finditer(r"rsx_deform_capture\(dr, ", backend)])
    assert [kind for _, kind in sorted(sites)] == ["cpu", "deform"] * 4, \
        "each of the four record sites calls rsx_deform_capture after cpu_surface_capture"
    assert re.search(r"cpu_surface_init\(\);\s*rsx_deform_init\(\);", backend), "rsx_deform_init runs after cpu_surface_init"
    assert re.search(r"cpu_surface_frame_complete\(\);\s*rsx_deform_batch_end\(\);", backend), \
        "rsx_deform_batch_end runs after cpu_surface_frame_complete"
    assert TRUE_SIZE in function(backend, "static u32 current_rt_off("), \
        "only a target of the buffer keeps a clip size above 2048"
    rt_off = function(backend, "static u32 current_rt_off(")
    assert rt_off.count(AUTO_NOTE) == 1 and rt_off.index(AUTO_NOTE) < rt_off.index(TRUE_SIZE), \
        "RSX_DEFORM_TARGETS=auto sees each colour target before its size is chosen"
    expected = {
        "cpu_surface_fast_request": "if(s_cpu_surface_deform.serve&&s_cpu_surface_deform.serve(address,bytes))return 1;",
        "cpu_surface_read": "if(s_cpu_surface_deform.serve&&s_cpu_surface_deform.serve(address,bytes))return;",
        "cpu_surface_view_update": OWNED, "cpu_surface_copy": OWNED, "cpu_surface_snapshot": OWNED,
        "cpu_surface_snapshot_clear": "if(s_cpu_surface_deform.sequence)sequences+=s_cpu_surface_deform.sequence();",
        "cpu_surface_forget": "if(s_cpu_surface_deform.given)s_cpu_surface_deform.given(address,bytes);",
    }
    for name, text in expected.items():
        start = ("static int " if name in ("cpu_surface_fast_request", "cpu_surface_snapshot", "cpu_surface_snapshot_clear")
                 else "static void ") + name + "("
        assert text in function(cpu, start), name + " asks the deform hooks"
    init = function(deform, DEFORM_INIT)
    for hook in ("serve = rsx_deform_serve_range;", "owned = rsx_deform_owned;", "sequence = rsx_deform_sequence;",
                 "drawn = rsx_deform_target_drawn;", "given = rsx_deform_given;"):
        assert "s_cpu_surface_deform." + hook in init, "rsx_deform_init installs " + hook
    assert backend.count(WRITTEN) == backend.count("cpu_surface_written(") == 2, \
        "the clear and the draw of a target both tell whether the CPU buffer has that write"
    assert "atexit(deform_row_stats_print);" in init, \
        "rsx_deform_init prints the count line of the row reads at the end of the process"
    assert "deform_shadow_compare(&s_deform_surface[i])" in function(deform, BATCH), "the batch hook compares each target"
    compare = function(deform, "static void deform_shadow_compare(")
    empty = "!atomic_load_explicit(&s->sequence, memory_order_relaxed)"
    assert empty in compare and compare.index(empty) < compare.index("deform_off_rt("), \
        "the shadow compare skips an empty record: a start would make it live with the binding of a target that is gone"
    assert "static RsxDeformConfig s_deform = { -1, 0, { 0 }, 0, 0, 0, 0, 0, 0, 300, 0, 0, 0 };" in deform, \
        "every switch is off by default"
    for prototype in PROTOTYPES:
        assert re.search(prototype, header), "missing prototype " + prototype
    assert query.count('#include "rsx_deform_surface.h"') == 1, "the query includes the public header"
    text = block(query)
    assert text.count(CPU_BRANCH) == 1 and text.count(ELSE_BRANCH) == 1, "the query has one CPU branch"
    cpu_branch = text[text.index(CPU_BRANCH):text.index(ELSE_BRANCH)]
    rest = text[text.index(ELSE_BRANCH):]
    assert text.index("rsx_deform_sample(") < text.index("vm_read_snapshot("), "the query asks the CPU buffer first"
    assert "vm_read_snapshot(" not in cpu_branch and "patch.samples[index] = cpu[index];" in cpu_branch, \
        "the CPU branch reads no GPU surface"
    assert rest.index("vm_read_snapshot(") < rest.index("vm_read8(") < rest.index("rsx_deform_wheel_log("), \
        "the other branch reads the GPU, with the scalar fallback, and logs after the read"
    assert query.count("report(true, snapshot, from_cpu);") == 1 and query.count("++counts.cpu;") == 1, \
        "the query counts the reads it serves from the CPU buffer"


RUNTIME_FIXTURE = r'''/* Model of the backend names for the switches and the read paths of the CPU
 * deformation buffer. The production text follows the marker. */
#ifndef _WIN32
#define _GNU_SOURCE   /* setenv with -std=c11 */
#endif
#include <math.h>
#include <stdarg.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef uint8_t u8;
typedef uint32_t u32;
typedef uint64_t u64;

#include "rsx_deform_surface.h"
#include "rsx_surface_readback.h"
#include "rsx_surface_samples.h"

uint8_t* vm_base;
static void (*s_base_tick)(void);    /* runs at each use of the guest base: the renderer works between two loads of a read */
static uint8_t* guest_base(void) { if (s_base_tick) s_base_tick(); return vm_base; }
#define vm_base (guest_base())
typedef struct { u64 gpu_generation, cpu_generation, gpu_fence; int views; } OffRT;
/* The words of a draw and of the state that cpu_surface_capture reads. */
typedef struct { u32 rt_off, rt_mrt[3], rt_w, rt_h, rt_fmt, cpu_address[4], cpu_pitch[4]; } D3D12DrawRecord;
typedef struct {
    u32 color_target, surface_format, surface_clip_x, surface_clip_y, surface_clip_w, surface_clip_h;
    u32 surface_color_dma[4], surface_color_offset[4], surface_color_pitch[4];
} rsx_state;
static struct { u64 frame_count; OffRT off_rt[4]; const rsx_state* current_rsx_state; } s_d3d;
static struct { int on; u64 ran; } s_rsx_flip_fence_nonblock, s_rsx_flip_service_boundary;
#define RSX_FLIP_WRITER_PENDING UINT64_MAX
#define CELL_GCM_CONTEXT_DMA_MEMORY_FRAME_BUFFER 0xFEED0000u
#define CELL_GCM_CONTEXT_DMA_MEMORY_HOST_BUFFER 0xFEED0001u
u32 cellGcmResolveLocated(int local, u32 offset) { (void)local; return offset; }
static int s_cpu_surface_mark_memo;
static int rsx_read_sync_memo_mark(int* memo, u32 address, u64 bytes) { (void)memo; (void)address; (void)bytes; return 0; }
static void cpu_surface_eager_note(u32 offset, u32 address) { (void)offset; (void)address; }
static void cpu_surface_service_ready(void) {}
static u32 s_pending[8], s_pending_n;     /* the targets that a read waits for */
static void cpu_surface_pending_add(u32 address, u32 pitch, u32 height)
{
    (void)height;
    if (address && address != 0xffffffffu && pitch) s_pending[s_pending_n++ & 7u] = address;
}
static void cpu_surface_view_update(OffRT* r) { r->views++; }
static double s_now = 10.0005;   /* seconds of the performance clock */
static double s_step;            /* the step of the clock at each read (0: the clock stands) */
static void (*s_clock_tick)(void);   /* runs at each read of the clock */
static unsigned s_yields;        /* calls of the yield hook of the backend */
static double perf_now(void) { s_now += s_step; if (s_clock_tick) s_clock_tick(); return s_now; }
void rsx_deform_yield(void) { s_yields++; }
static char log_text[8192];
static int test_fprintf(FILE* file, const char* format, ...);
#define fprintf test_fprintf
/* PRODUCTION */
#undef fprintf
#undef vm_base

static int test_fprintf(FILE* file, const char* format, ...)
{
    size_t used = strlen(log_text);
    va_list args;
    va_start(args, format);
    int count = vsnprintf(log_text + used, sizeof log_text - used, format, args);
    va_end(args);
    (void)file;
    return count;
}

enum { BASE = 0x100000, PITCH = 64, ROWS = 32, MIP = BASE + PITCH * ROWS };
static unsigned char memory[BASE + PITCH * ROWS + 256];
static unsigned char private_image[PITCH * ROWS], private_mip[PITCH / 2];

#define CHECK(...) \
    do { if (!(__VA_ARGS__)) { printf("FAIL %d: %s\n", __LINE__, #__VA_ARGS__); return 1; } } while (0)

static void set_switch(const char* name, const char* value)
{
#ifdef _WIN32
    _putenv_s(name, value);
#else
    setenv(name, value, 1);
#endif
}

/* Reads the switches again. An empty value removes the switch. */
static void configure(const char* targets, const char* buffer, const char* shadow, const char* capture)
{
    set_switch("RSX_DEFORM_TARGETS", targets);
    set_switch("RSX_DEFORM_BUFFER", buffer);
    set_switch("RSX_DEFORM_SHADOW", shadow);
    set_switch("RSX_DEFORM_CAPTURE", capture);
    set_switch("RSX_DEFORM_LOG", "3");
    memset(&s_deform, 0, sizeof s_deform);
    s_deform.config_state = -1;
    s_deform.log_frames = 300;
    memset(s_deform_surface, 0, sizeof s_deform_surface);
    atomic_store(&s_deform_changes, 0);      /* a new process */
    s_deform_uses = 0;
    s_base_tick = NULL;
    log_text[0] = 0;
    s_d3d.frame_count = 7;
    s_now = 10.0005;
    s_step = 0;
    s_clock_tick = NULL;
    s_yields = 0;
}

/* A published record of the listed target: 64 x 32 texels, then row 0 of
 * level 1 with 32 texels. */
static RsxDeformSurface* bind(void)
{
    RsxDeformSurface* s = &s_deform_surface[0];
    s->offset = 0x00A80500;
    s->guest_address = BASE;
    s->pitch = PITCH;
    s->width = PITCH;
    s->height = ROWS;
    s->mip_address = MIP;
    s->mip_width = PITCH / 2;
    deform_change_begin(s);
    deform_change_end(s);
    if (atomic_load(&s->sequence) & 1) {      /* every read of it would wait for the end of a change */
        printf("FAIL: the number of a record is odd after its change\n");
        exit(1);
    }
    return s;
}

/* The renderer, between the image pointer and the bounds of a read: the track
 * ends, and the next one has its map two rows before the old one. */
static int s_base_ticks_left;
static void next_track(void)
{
    if (--s_base_ticks_left > 0) return;
    s_base_tick = NULL;
    deform_record_empty(&s_deform_surface[0]);
    bind();
    s_deform_surface[0].guest_address = BASE - 2 * PITCH;
    s_deform_surface[0].mip_address = MIP - 2 * PITCH;
}

/* A recorded B8 target. */
static int drawn(u32 address, u32 pitch, u32 rows)
{
    return rsx_deform_target_drawn(address, pitch, pitch, rows, 0x149);
}
/* A recorded draw to the outputs that color_target selects, of the four that the state has. */
static void record(rsx_state* st, u32 color_target)
{
    D3D12DrawRecord dr;
    memset(&dr, 0, sizeof dr);
    st->color_target = color_target;
    dr.rt_off = st->surface_color_offset[color_target == 2];
    dr.rt_mrt[0] = color_target >= 0x13 ? st->surface_color_offset[1] : 0;
    dr.rt_mrt[1] = color_target >= 0x17 ? st->surface_color_offset[2] : 0;
    dr.rt_w = st->surface_clip_w;
    dr.rt_h = st->surface_clip_h;
    dr.rt_fmt = st->surface_format;
    s_d3d.current_rsx_state = st;
    s_pending_n = 0;
    cpu_surface_capture(&dr);
}
static int pending(u32 address)
{
    for (u32 i = 0; i < s_pending_n; i++) if (s_pending[i] == address) return 1;
    return 0;
}

/* The end of a change of the record: after s_ticks_left reads of the clock.
 * The renderer paints or rebinds the record in that time. */
static RsxDeformSurface* s_changing;
static int s_ticks_left;
static void finish_change(void)
{
    if (--s_ticks_left > 0) return;
    atomic_store(&s_changing->sequence, 4);
    s_clock_tick = NULL;
}

/* Another surface takes the record in that time. */
static void end_record(void)
{
    if (--s_ticks_left > 0) return;
    s_changing->guest_address = BASE + PITCH;
    atomic_store(&s_changing->sequence, 4);
    s_clock_tick = NULL;
}

static int row_lines(void)
{
    int lines = 0;
    for (const char* p = log_text; (p = strstr(p, "[DEFORMROW]")) != NULL; p++) lines++;
    return lines;
}

int main(void)
{
    unsigned char out[4] = { 9, 9, 9, 9 };
    const unsigned char other[4] = { 1, 2, 3, 4 };
    const uint32_t offsets[4] = { 0, 1, PITCH, PITCH + 1 };
    const uint32_t bottom[4] = { (ROWS - 1) * PITCH, (ROWS - 1) * PITCH + 1, ROWS * PITCH, ROWS * PITCH + 1 };
    const uint32_t last_texel[4] = { (ROWS - 1) * PITCH + 31, (ROWS - 1) * PITCH + 31 + 1, ROWS * PITCH + 31, ROWS * PITCH + 31 + 1 };
    const uint32_t padding[4] = { (ROWS - 1) * PITCH + 40, (ROWS - 1) * PITCH + 40 + 1, ROWS * PITCH + 40, ROWS * PITCH + 40 + 1 };
    const uint32_t corner[4] = { (ROWS - 1) * PITCH + 63, (ROWS - 1) * PITCH + 63 + 1, ROWS * PITCH + 63, ROWS * PITCH + 63 + 1 };
    vm_base = memory;
    for (size_t i = 0; i < sizeof memory; i++) memory[i] = (unsigned char)(i * 7 + 3);

    /* Every switch off: no read path changes. */
    configure("", "", "", "");
    bind();
    CHECK(deform_on() == 0 && rsx_deform_mode() == 0);
    CHECK(rsx_deform_serve_range(BASE, 4) == 0 && rsx_deform_owned(0x00A80500) == 0);
    CHECK(rsx_deform_true_size(0x00A80500) == 0 && rsx_deform_sequence() == 0);
    CHECK(rsx_deform_sample(BASE, offsets, out) == 0 && out[0] == 9);
    rsx_deform_wheel_log(BASE, 0, "point", out, other);
    CHECK(log_text[0] == 0);
    printf("PASS switches off: the read paths are as they were\n");

    /* A listed target with the capture only, or a buffer switch of "0", or the
     * shadow switch without the buffer. */
    configure("00A80500", "", "", "1");
    CHECK(deform_on() == 1 && rsx_deform_true_size(0x00A80500) == 0 && rsx_deform_mode() == 0);
    configure("00A80500", "0", "1", "");
    CHECK(rsx_deform_mode() == 0 && rsx_deform_true_size(0x00A80500) == 0);
    printf("PASS capture only: no buffer, no shadow\n");

    /* RSX_DEFORM_TARGETS=auto: the set-up of a square B8 colour target of 1024
     * to 4096 texels lists its offset; any other target stays off, a listed
     * offset is not listed twice, and a full list gives the oldest place. */
    configure("auto", "1", "", "");
    CHECK(deform_on() == 1 && rsx_deform_mode() == 1 && s_deform.n_offsets == 0);
    CHECK(rsx_deform_true_size(0x00A7AF80) == 0);
    rsx_deform_note_target(0x00A7AF80, 0x148, 4096, 4096, 4096);    /* A8R8G8B8 layout */
    rsx_deform_note_target(0x00A7AF80, 0x149, 2048, 4096, 4096);    /* other pitch */
    rsx_deform_note_target(0x00A7AF80, 0x149, 8192, 8192, 8192);
    rsx_deform_note_target(0x010AA180, 0x149, 2048, 1024, 1024);    /* level 1 of 00CAA180 */
    rsx_deform_note_target(0x01A80500, 0x149, 4096, 2048, 2048);    /* level 1 of 00A80500 */
    rsx_deform_note_target(0x00A7AF80, 0x149, 512, 512, 512);       /* small, no power of two */
    rsx_deform_note_target(0x00A7AF80, 0x149, 1536, 1536, 1536);
    rsx_deform_note_target(0x00A7AF80, 0x149, 4096, 2048, 4096);    /* other clip */
    rsx_deform_note_target(0x00A7AF80, 0x149, 4096, 4096, 2048);
    rsx_deform_note_target(0, 0x149, 4096, 4096, 4096);
    CHECK(s_deform.n_offsets == 0 && log_text[0] == 0);
    rsx_deform_note_target(0x00A7AF80, 0x149, 4096, 4096, 4096);    /* Coyote Rage */
    CHECK(s_deform.n_offsets == 1 && s_deform.offsets[0] == 0x00A7AF80);
    CHECK(rsx_deform_true_size(0x00A7AF80) == 1 && rsx_deform_true_size(0x00A80500) == 0);
    CHECK(strstr(log_text, "[DEFORM] auto: target 0 at offset 00A7AF80, 4096x4096\n") == log_text);
    rsx_deform_note_target(0x00A7AF80, 0x149, 4096, 4096, 4096);
    CHECK(s_deform.n_offsets == 1);
    rsx_deform_note_target(0x00A80500, 0x009, 4096, 4096, 4096);    /* the first festival race */
    CHECK(s_deform.n_offsets == 2 && rsx_deform_true_size(0x00A80500) == 1);
    rsx_deform_note_target(0x00CAA180, 0x149, 2048, 2048, 2048);    /* the three of Mudpool */
    rsx_deform_note_target(0x00AA1580, 0x149, 1024, 1024, 1024);
    rsx_deform_note_target(0x014B4900, 0x149, 1024, 1024, 1024);
    CHECK(s_deform.n_offsets == 5 && rsx_deform_true_size(0x00CAA180) == 1 && rsx_deform_true_size(0x014B4900) == 1);
    /* A full list: the place without a paint for the longest time, empty. The
     * offsets of the text stay. */
    configure("00A80500, auto", "1", "", "");
    CHECK(deform_on() == 1);
    for (u32 i = 1; i < RSX_DEFORM_TARGETS_MAX; i++) {
        s_d3d.frame_count = 100 + i;
        rsx_deform_note_target(0x01000000 * i, 0x149, 4096, 4096, 4096);
    }
    CHECK(s_deform.n_offsets == (int)RSX_DEFORM_TARGETS_MAX);
    s_d3d.frame_count = 0;                                         /* the backend counts the frames of each second anew */
    deform_slot_used(1);                                           /* painted later than place 2 */
    s_deform_surface[2].guest_address = BASE;
    s_deform_surface[2].mip_address = MIP;
    atomic_store(&s_deform_surface[2].sequence, 8);
    CHECK(rsx_deform_owned(0x02000000) == 1);
    rsx_deform_note_target(0x00D00000, 0x149, 4096, 4096, 4096);
    CHECK(s_deform.n_offsets == (int)RSX_DEFORM_TARGETS_MAX && s_deform.offsets[2] == 0x00D00000);
    /* The place is empty by its sequence. Its record keeps its binding: a
     * read of the game thread that loaded the sequence before the change
     * reads inside the copy of the old binding. */
    CHECK(rsx_deform_owned(0x00D00000) == 0 && atomic_load(&s_deform_surface[2].sequence) == 0);
    CHECK(s_deform_surface[2].guest_address == BASE && s_deform_surface[2].mip_address == MIP);
    rsx_deform_note_target(0x00E00000, 0x149, 4096, 4096, 4096);
    CHECK(s_deform.offsets[3] == 0x00E00000 && s_deform.offsets[0] == 0x00A80500);
    configure("1,2,3,4,5,6,7,8,auto", "1", "", "");
    CHECK(deform_on() == 1 && s_deform.n_offsets == (int)RSX_DEFORM_TARGETS_MAX);
    s_deform.auto_find = 1;
    rsx_deform_note_target(0x00D00000, 0x149, 4096, 4096, 4096);
    rsx_deform_note_target(0x00E00000, 0x149, 4096, 4096, 4096);
    CHECK(rsx_deform_true_size(0x00D00000) == 0);
    CHECK(strstr(log_text, "[DEFORM] auto: target list full (8), offset 00D00000 not listed\n") == log_text
          && strstr(log_text + 1, "[DEFORM] auto") == NULL);
    configure("00A80500, auto", "1", "", "");
    CHECK(deform_on() == 1 && s_deform.n_offsets == 1 && s_deform.auto_find == 1);
    rsx_deform_note_target(0x00A7AF80, 0x149, 4096, 4096, 4096);
    CHECK(s_deform.n_offsets == 2 && s_deform.offsets[1] == 0x00A7AF80);
    configure("00A80500", "1", "", "");
    rsx_deform_note_target(0x00A7AF80, 0x149, 4096, 4096, 4096);    /* no auto in the list */
    CHECK(s_deform.n_offsets == 1 && rsx_deform_true_size(0x00A7AF80) == 0);
    configure("auto", "", "", "");
    rsx_deform_note_target(0x00A7AF80, 0x149, 4096, 4096, 4096);    /* no buffer, no capture */
    CHECK(deform_on() == 0 && s_deform.n_offsets == 0);
    printf("PASS auto: the square B8 targets of each track are listed once at their set-up, others are not, "
           "a full list gives its oldest place\n");

    /* The next track: a record that shares bytes with the new one is empty. */
    configure("00A80500,00AA1580,00F00000,00F10000", "1", "", "");
    CHECK(deform_on() == 1);
    bind();
    s_deform_surface[0].level = (const void*)1;                    /* the GPU surface of the last start */
    for (int i = 1; i < 4; i++) {
        RsxDeformSurface* t = &s_deform_surface[i];
        *t = s_deform_surface[0];
        t->offset = s_deform.offsets[i];
        t->guest_address = i == 1 ? BASE + PITCH : i == 2 ? MIP + PITCH / 2 : BASE - PITCH * ROWS - PITCH / 2;
        t->mip_address = t->guest_address + PITCH * ROWS;
    }
    log_text[0] = 0;
    CHECK(rsx_deform_sample(BASE + PITCH, offsets, out) == 0);     /* the old record holds the address too */
    deform_records_replaced(&s_deform_surface[1]);
    CHECK(rsx_deform_owned(0x00A80500) == 0 && rsx_deform_owned(0x00AA1580) == 1);
    /* The sequence says that the record is empty. The binding and the size
     * stay, and it names no GPU surface. */
    CHECK(atomic_load(&s_deform_surface[0].sequence) == 0);
    CHECK(s_deform_surface[0].guest_address == BASE && s_deform_surface[0].mip_address == MIP
          && s_deform_surface[0].level == NULL && s_deform_surface[0].pitch == PITCH
          && s_deform_surface[0].width == PITCH && s_deform_surface[0].height == ROWS
          && s_deform_surface[0].mip_width == PITCH / 2);
    CHECK(rsx_deform_sample(BASE + PITCH, offsets, out) == 4 && out[0] == memory[BASE + PITCH]);
    CHECK(rsx_deform_sample(BASE, offsets, out) == 0 && rsx_deform_serve_range(BASE, 4) == 0);
    CHECK(strstr(log_text, "[DEFORM] target 00AA1580 replaces 00A80500\n"));
    CHECK(rsx_deform_owned(0x00F00000) == 0);                      /* it begins inside of the new record */
    bind();
    for (int i = 1; i < 4; i++) atomic_store(&s_deform_surface[i].sequence, i == 1 ? 0 : 2);
    s_deform_surface[2].guest_address = MIP + PITCH / 2;
    s_deform_surface[2].mip_address = MIP + PITCH / 2 + PITCH * ROWS;
    deform_records_replaced(&s_deform_surface[0]);                 /* neighbours without a shared byte stay */
    CHECK(rsx_deform_owned(0x00F00000) == 1 && rsx_deform_owned(0x00F10000) == 1 && rsx_deform_owned(0x00A80500) == 1);
    printf("PASS next track: the records under a new target are empty, their neighbours stay\n");

    /* What the map of a track leaves behind. The GPU surface has the same
     * writes as guest memory, so nothing of it lands over the data of the
     * next track. A write that no CPU buffer has lands as before. */
    {
        const int none[3] = { -1, -1, -1 }, others[3] = { 1, -1, 2 };
        OffRT* r = s_d3d.off_rt;
        memset(r, 0, sizeof s_d3d.off_rt);
        for (int i = 0; i < 3; i++) { cpu_surface_written(0, others); cpu_surface_painted(0); }
        CHECK(r[0].gpu_generation == 3 && r[0].cpu_generation == 3 && r[0].views == 6);
        CHECK(r[1].gpu_generation == 3 && r[1].cpu_generation == 0 && r[2].cpu_generation == 0 && r[3].views == 0);
        cpu_surface_painted(-1);
        cpu_surface_written(0, none);
        CHECK(r[0].gpu_generation == 4 && r[0].cpu_generation == 3);
    }
    /* Another target in the memory of a map ends its record. The map itself,
     * its level 1 and the neighbours do not. */
    configure("00A80500", "1", "", "");
    CHECK(deform_on() == 1);
    bind();
    log_text[0] = 0;
    CHECK(drawn(BASE, PITCH, ROWS) == 1);
    CHECK(drawn(MIP, PITCH, ROWS / 2) == 0 && drawn(MIP + 4096, 64, 1) == 0);
    CHECK(drawn(BASE - 64, 64, 1) == 0 && drawn(0, 0x200000, 1) == 0 && drawn(0xffffffffu, 64, 1) == 0 && drawn(BASE + 64, 0, 9) == 0);
    CHECK(rsx_deform_owned(0x00A80500) == 1 && log_text[0] == 0);
    CHECK(drawn(BASE - 64, 65, 1) == 0 && rsx_deform_owned(0x00A80500) == 0);
    CHECK(strcmp(log_text, "[DEFORM] target 00A80500 ends: another target at 000FFFC0\n") == 0);
    CHECK(drawn(BASE, PITCH, ROWS) == 0);                          /* an empty record holds nothing */
    bind();
    CHECK(drawn(MIP - 1, 1, 1) == 0 && rsx_deform_owned(0x00A80500) == 0);
    bind();
    CHECK(drawn(BASE - 64, 0x10000, 0x10000) == 0 && rsx_deform_owned(0x00A80500) == 0);   /* 4 GiB */
    /* The address alone does not make a target the map: a draw with another
     * format, pitch or size is not painted, and a read has to wait for it. */
    {
        const u32 others[4][4] = { { PITCH, PITCH, ROWS, 0x148 }, { PITCH * 2, PITCH, ROWS, 0x149 },
                                   { PITCH, PITCH / 2, ROWS, 0x149 }, { PITCH, PITCH, ROWS / 2, 0x149 } };
        for (int i = 0; i < 4; i++) {
            bind();
            CHECK(rsx_deform_target_drawn(BASE, others[i][0], others[i][1], others[i][2], others[i][3]) == 0);
            CHECK(rsx_deform_owned(0x00A80500) == 0);
        }
    }
    /* Only an output that a draw writes ends a map. The state keeps the
     * outputs of earlier passes: the second one here is in the map. */
    s_cpu_surface_deform.drawn = rsx_deform_target_drawn;
    {
        rsx_state st = { 1, 0x148, 0, 0, 16, 4,
                         { CELL_GCM_CONTEXT_DMA_MEMORY_FRAME_BUFFER, CELL_GCM_CONTEXT_DMA_MEMORY_FRAME_BUFFER,
                           CELL_GCM_CONTEXT_DMA_MEMORY_HOST_BUFFER, 0 },
                         { BASE + 0x8000, BASE + 64, BASE + 0x9000, 0 }, { 64, 64, 64, 0 } };
        bind();
        record(&st, 1);
        CHECK(rsx_deform_owned(0x00A80500) == 1);                  /* A only */
        CHECK(pending(BASE + 0x8000) && pending(BASE + 64) && pending(BASE + 0x9000));
        record(&st, 0x13);
        CHECK(rsx_deform_owned(0x00A80500) == 0 && pending(BASE + 64));   /* A and B */
        bind();
        record(&st, 2);
        CHECK(rsx_deform_owned(0x00A80500) == 0);                  /* B only */
        st.surface_color_offset[1] = BASE + 0xA000;
        st.surface_color_offset[2] = BASE + 64;
        bind();
        record(&st, 0x13);
        CHECK(rsx_deform_owned(0x00A80500) == 1);
        record(&st, 0x17);
        CHECK(rsx_deform_owned(0x00A80500) == 0);
        /* The map itself: no read waits. The same address with another format: a read waits. */
        st.surface_color_offset[0] = BASE;
        st.surface_color_offset[2] = BASE + 0x9000;
        st.surface_color_pitch[0] = st.surface_clip_w = PITCH;
        st.surface_clip_h = ROWS;
        st.surface_format = 0x149;
        bind();
        record(&st, 1);
        CHECK(rsx_deform_owned(0x00A80500) == 1 && !pending(BASE));
        st.surface_format = 0x148;
        record(&st, 1);
        CHECK(rsx_deform_owned(0x00A80500) == 0 && pending(BASE));
        s_d3d.current_rsx_state = NULL;
    }
    configure("00A80500", "1", "1", "");                           /* the shadow mode keeps the GPU path */
    CHECK(deform_on() == 1);
    bind();
    CHECK(drawn(BASE, PITCH, ROWS) == 0 && drawn(BASE + 64, 64, 1) == 0);
    CHECK(atomic_load(&s_deform_surface[0].sequence) == 2);
    printf("PASS end of a map: it leaves nothing to land, and another target that a draw writes in its memory ends it\n");

    /* The mode on: the reads take their bytes from the CPU buffer. */
    configure("00A80500", "1", "", "");
    CHECK(deform_on() == 1 && rsx_deform_mode() == 1);
    RsxDeformSurface* s = bind();
    CHECK(rsx_deform_true_size(0x00A80500) == 1 && rsx_deform_true_size(0x01A80500) == 0);
    CHECK(rsx_deform_owned(0x00A80500) == 1 && rsx_deform_owned(0x01A80500) == 0);
    CHECK(rsx_deform_serve_range(BASE, 4) == 1 && rsx_deform_serve_range(MIP, 32) == 1);
    CHECK(rsx_deform_serve_range(BASE - 1, 2) == 0 && rsx_deform_serve_range(MIP + 32, 1) == 0);
    CHECK(rsx_deform_serve_range(BASE + (ROWS - 1) * PITCH, PITCH + 1) == 0);
    CHECK(rsx_deform_sequence() == 2);
    CHECK(rsx_deform_sample(BASE, offsets, out) == 4);
    CHECK(out[0] == memory[BASE] && out[1] == memory[BASE + 1]);
    CHECK(out[2] == memory[BASE + PITCH] && out[3] == memory[BASE + PITCH + 1]);
    CHECK(rsx_deform_sample(BASE, bottom, out) == 4);
    CHECK(out[2] == memory[MIP] && out[3] == memory[MIP + 1]);
    /* The right half of the last row: the lower bytes are behind the texels
     * of row 0 of level 1, and the first one can be its last texel. */
    CHECK(rsx_deform_sample(BASE, last_texel, out) == 4);
    CHECK(out[2] == memory[MIP + PITCH / 2 - 1] && out[3] == memory[MIP + PITCH / 2]);
    CHECK(rsx_deform_sample(BASE, padding, out) == 4);
    CHECK(out[0] == memory[BASE + (ROWS - 1) * PITCH + 40]);
    CHECK(out[2] == memory[MIP + 40] && out[3] == memory[MIP + 41]);
    /* Row 1 of level 1 is not in the buffer. */
    CHECK(rsx_deform_sample(BASE, corner, out) == 3);
    /* The count line of the reads from there: rows counts the reads,
     * from_cpu those of the buffer mode with four bytes. It prints at
     * the first read and at the end of the process. */
    CHECK(atomic_load(&s_deform_row_reads) == 3 && atomic_load(&s_deform_row_from_cpu) == 2);
    CHECK(strstr(log_text, "[DEFORMROW] rows=1 from_cpu=1\n"));
    deform_row_stats_print();
    CHECK(strstr(log_text, "[DEFORMROW] rows=3 from_cpu=2\n"));
    CHECK(rsx_deform_sample(BASE + 1, offsets, out) == 0);
    /* The renderer changes the record now. The read waits for the end of
     * the change and takes the bytes. A change past the bound gives 0 and
     * writes nothing: the game reads the GPU surface then. */
    atomic_store(&s->sequence, 3);
    CHECK(rsx_deform_serve_range(BASE, 4) == 0 && rsx_deform_owned(0x00A80500) == 1);
    s_changing = s;
    s_ticks_left = 40;
    memory[BASE + PITCH + 1] = 0xA7;    /* the paint wrote one byte */
    s_clock_tick = finish_change;
    s_step = 0.001;
    out[0] = 9;
    CHECK(rsx_deform_sample(BASE, offsets, out) == 4);
    CHECK(out[0] == memory[BASE] && out[1] == memory[BASE + 1]);
    CHECK(out[2] == memory[BASE + PITCH] && out[3] == 0xA7);
    CHECK(s_yields > 0);
    CHECK(strstr(log_text, "[DEFORM_SAMPLE] waits=1 timeouts=0 wait_us_max="));
    atomic_store(&s->sequence, 3);
    s_clock_tick = NULL;
    s_step = 0.020;                     /* the bound of 50 ms comes after three reads */
    out[0] = 9;
    CHECK(rsx_deform_sample(BASE, offsets, out) == 0 && out[0] == 9);
    log_text[0] = 0;
    s_step = 0;
    atomic_store(&s->sequence, 4);
    rsx_deform_wheel_log(BASE, 0, "point", out, other);
    CHECK(log_text[0] == 0);
    /* The count line prints at the first read and then at each 1024th read:
     * at read 1024, not one read later. A new process starts at the count 0. */
    atomic_store(&s_deform_row_reads, 0);
    atomic_store(&s_deform_row_from_cpu, 0);
    log_text[0] = 0;
    for (int read = 1; read <= 1024; read++) CHECK(rsx_deform_sample(BASE, padding, out) == 4);
    CHECK(strstr(log_text, "[DEFORMROW] rows=1 from_cpu=1\n")
          && strstr(log_text, "[DEFORMROW] rows=1024 from_cpu=1024\n") && row_lines() == 2);
    CHECK(rsx_deform_sample(BASE, padding, out) == 4);     /* read 1025 prints no line */
    CHECK(row_lines() == 2 && strstr(log_text, "rows=1025") == NULL);
    for (int read = 1026; read <= 2048; read++) CHECK(rsx_deform_sample(BASE, padding, out) == 4);
    CHECK(strstr(log_text, "[DEFORMROW] rows=2048 from_cpu=2048\n") && row_lines() == 3);
    CHECK(atomic_load(&s_deform_row_reads) == 2048 && atomic_load(&s_deform_row_from_cpu) == 2048);
    printf("PASS count line at reads 1, 1024 and 2048: [DEFORMROW] rows=1 from_cpu=1; "
           "[DEFORMROW] rows=1024 from_cpu=1024; [DEFORMROW] rows=2048 from_cpu=2048\n");
    printf("PASS mode on: level 0 and row 0 of level 1 served, the count line of the row reads, "
           "a changing record ends the wait, the bound gives 0, no wheel line\n");

    /* A record that goes while a read waits gives no bytes. */
    configure("00A80500", "1", "", "");
    CHECK(deform_on() == 1);
    s_changing = bind();
    atomic_store(&s_changing->sequence, 3);
    s_ticks_left = 5;
    s_clock_tick = end_record;
    s_step = 0.001;
    out[0] = 9;
    CHECK(rsx_deform_sample(BASE, offsets, out) == 0 && out[0] == 9);
    s_clock_tick = NULL;

    /* A read has the image pointer of a record, then the renderer ends it and
     * binds the map of the next track, then the read takes the bounds. The
     * new record must not have the number of the old one. */
    configure("00A80500", "1", "", "");
    CHECK(deform_on() == 1);
    bind();
    s_base_ticks_left = 2;             /* the first use is the image, the second row 0 of level 1 */
    s_base_tick = next_track;
    CHECK(rsx_deform_sample(BASE, offsets, out) == 0);
    CHECK(s_base_tick == NULL && s_deform_surface[0].guest_address == BASE - 2 * PITCH);
    /* Each end counts as a change for a snapshot, and a number is odd only during a change. */
    configure("00A80500", "1", "", "");
    CHECK(deform_on() == 1);
    for (u64 last = 0, number, i = 0; i < 6; i++, last = number) {
        number = atomic_load(&bind()->sequence);
        CHECK(number > last && !(number & 1) && rsx_deform_sequence() == number);
        if (i & 1) deform_record_empty(&s_deform_surface[0]);
        CHECK((rsx_deform_sequence() > number) == (i & 1));
    }
    printf("PASS numbers: no record gets the number of an earlier change, an end counts for a snapshot\n");

    /* Memory with a new owner: the record that begins in the block ends, so
     * the reads take the GPU path. A block before or behind that byte ends
     * nothing. */
    s = bind();
    const u64 before = rsx_deform_sequence();
    rsx_deform_given(BASE - 64, 64);
    rsx_deform_given(BASE + 1, PITCH * ROWS);
    CHECK(rsx_deform_serve_range(BASE, 4) == 1 && rsx_deform_owned(0x00A80500) == 1 && rsx_deform_sequence() == before);
    rsx_deform_given(BASE - 64, 65);
    CHECK(rsx_deform_serve_range(BASE, 4) == 0 && rsx_deform_owned(0x00A80500) == 0 && rsx_deform_sequence() > before);
    CHECK(rsx_deform_sample(BASE, offsets, out) == 0);
    printf("PASS memory with a new owner: the record that begins in the block ends, no other\n");

    /* The shadow mode: the game reads the GPU bytes, the sample reads the
     * private copy, and the wheel line stops after RSX_DEFORM_LOG frames. */
    configure("00A80500", "1", "1", "");
    CHECK(rsx_deform_mode() == 2);
    s = bind();
    memset(private_image, 0x5A, sizeof private_image);
    memset(private_mip, 0xC3, sizeof private_mip);
    for (int k = 0; k < RSX_DEFORM_OP_COUNT; k++) s->ops[k] = private_image;
    s->mip = private_mip;
    CHECK(rsx_deform_serve_range(BASE, 4) == 0 && rsx_deform_owned(0x00A80500) == 0);
    CHECK(rsx_deform_sequence() == 0 && rsx_deform_true_size(0x00A80500) == 1);
    CHECK(rsx_deform_sample(BASE, bottom, out) == 4);
    CHECK(out[0] == 0x5A && out[1] == 0x5A && out[2] == 0xC3 && out[3] == 0xC3);
    unsigned char rest[4];
    /* A read of the shadow mode with four padding bytes counts in rows
     * only. The game reads a snapshot there, so from_cpu stays at 0. */
    atomic_store(&s_deform_row_reads, 0);
    atomic_store(&s_deform_row_from_cpu, 0);
    CHECK(rsx_deform_sample(BASE, padding, rest) == 4);
    CHECK(rest[0] == 0x5A && rest[2] == memory[MIP + 40] && rest[3] == memory[MIP + 41]);
    CHECK(atomic_load(&s_deform_row_reads) == 1 && atomic_load(&s_deform_row_from_cpu) == 0);
    CHECK(strcmp(log_text, "[DEFORMROW] rows=1 from_cpu=0\n") == 0);
    printf("PASS shadow mode: a read with four padding bytes counts in rows only: [DEFORMROW] rows=1 from_cpu=0\n");
    log_text[0] = 0;                          /* the count line is checked above */
    rsx_deform_wheel_log(BASE, 0, "point", out, other);
    CHECK(log_text[0] == 0);      /* no compare found painted texels yet */
    atomic_store(&s->compared, 1);
    for (u64 frame = 0; frame < 6; frame++) {
        s_d3d.frame_count = 10 + frame;
        for (int read = 0; read < 5; read++) rsx_deform_wheel_log(BASE, 3 * PITCH + 5, "bilinear", out, other);
    }
    CHECK(strstr(log_text, "[DEFORM_WHEEL] frame=10 x=5 y=3 level=bilinear cpu=5A5AC3C3 gpu=01020304 t_ms=10000.500\n")
          == log_text);
    int lines = 0;
    for (const char* p = log_text; (p = strchr(p, '\n')) != NULL; p++) lines++;
    CHECK(lines == 15);
    printf("PASS shadow mode: GPU read paths kept, private copy sampled, wheel line bounded, timed, after a compare\n");
    return 0;
}
'''

QUERY_FIXTURE = r'''/* Model of the read services for the production read block of the game. The
 * production block and the production depth sampler give the result. */
#include "deformation_depth.h"
#include "ps3emu/guest_read_sync.h"

#include <cmath>
#include <cstdint>
#include <cstdio>
#include <string>
#include <stdexcept>

/* The services of the runtime. Their models follow below. */
int rsx_deform_mode();
int rsx_deform_sample(std::uint32_t, const std::uint32_t[4], unsigned char[4]);
std::uint8_t vm_read8(std::uint64_t);
void rsx_deform_wheel_log(std::uint32_t address, std::uint32_t offset, const char *level,
                          const unsigned char cpu[4], const unsigned char gpu[4]);

namespace {
constexpr std::uint32_t BASE = 0x1000u;
int buffer_mode, sample_count, snapshot_status, snapshot_calls, scalar_calls;
std::string wheel, order;
const unsigned char cpu_bytes[4] = {0xA1, 0xA2, 0xA3, 0xA4};

unsigned char gpu_byte(std::uint32_t address) {
  return static_cast<unsigned char>(((address - BASE) * 17u + 0x11u) & 0xFFu);
}

std::string hex4(const unsigned char *bytes) {
  char text[9];
  std::snprintf(text, sizeof text, "%02x%02x%02x%02x", bytes[0], bytes[1], bytes[2], bytes[3]);
  return text;
}

struct Outcome {
  float result;
  bool from_cpu, snapshot;
  int snapshot_calls, scalar_calls;
  std::string wheel, order;
};

Outcome run(int mode_value, int count, int status,
            motorstorm::game::DepthSampleMode sample_mode) {
  buffer_mode = mode_value;
  sample_count = count;
  snapshot_status = status;
  snapshot_calls = scalar_calls = 0;
  wheel.clear();
  order.clear();
  motorstorm::game::DepthPatch patch{};
  motorstorm::game::DepthSampleMode mode = sample_mode;
  motorstorm::game::DeformationDepthPlan plan{};
  plan.byte_offsets = {0, 1, 64, 65};
  plan.x_fraction = plan.y_fraction = 0.25f;
  std::uint32_t base = BASE;
  VmReadSnapshotRange ranges[4]{};
  for (unsigned index = 0; index != 4; ++index)
    ranges[index] = {base + static_cast<std::uint32_t>(plan.byte_offsets[index]), 1,
                     index};
  double result = 0.0;
  bool snapshot = false, from_cpu = false;
/* PRODUCTION_BLOCK */
  return {static_cast<float>(result), from_cpu, snapshot, snapshot_calls,
          scalar_calls, wheel, order};
}

float depth_of(const unsigned char *bytes, motorstorm::game::DepthSampleMode sample_mode) {
  motorstorm::game::DepthPatch patch{{bytes[0], bytes[1], bytes[2], bytes[3]}, 0.25f, 0.25f};
  return motorstorm::game::sample_deformation_depth(patch, sample_mode);
}
} // namespace

int rsx_deform_mode() { return buffer_mode; }

int rsx_deform_sample(std::uint32_t, const std::uint32_t[4], unsigned char out[4]) {
  if (!sample_count)
    return sample_count;
  for (int index = 0; index < sample_count; ++index)
    out[index] = cpu_bytes[index];
  return sample_count;
}

extern "C" int vm_read_snapshot(const VmReadSnapshotRange *ranges, std::uint32_t count,
                                void *destination, std::uint32_t) {
  ++snapshot_calls;
  if (snapshot_status != VM_READ_SNAPSHOT_OK)
    return snapshot_status;
  auto *out = static_cast<unsigned char *>(destination);
  for (std::uint32_t index = 0; index < count; ++index)
    out[ranges[index].output_offset] = gpu_byte(ranges[index].address);
  return VM_READ_SNAPSHOT_OK;
}

std::uint8_t vm_read8(std::uint64_t address) {
  const std::uint64_t index = address - BASE;
  order += index == 0 ? "0" : index == 1 ? "1" : index == 64 ? "2" : "3";
  ++scalar_calls;
  return gpu_byte(static_cast<std::uint32_t>(address));
}

void rsx_deform_wheel_log(std::uint32_t address, std::uint32_t offset, const char *level,
                          const unsigned char cpu[4], const unsigned char gpu[4]) {
  char text[160];
  std::snprintf(text, sizeof text,
                "[DEFORM_WHEEL] address=%08x offset=%u level=%s cpu=%s gpu=%s", address,
                offset, level, hex4(cpu).c_str(), hex4(gpu).c_str());
  wheel = text;
}

#define CHECK(condition) \
  do { \
    if (!(condition)) { \
      std::printf("FAIL %d: %s\n", __LINE__, #condition); \
      return 1; \
    } \
  } while (0)

int main() {
  using motorstorm::game::DepthSampleMode;
  const auto point = DepthSampleMode::point;
  const auto bilinear = DepthSampleMode::bilinear;
  const unsigned char gpu[4] = {gpu_byte(BASE), gpu_byte(BASE + 1), gpu_byte(BASE + 64),
                                gpu_byte(BASE + 65)};
  const auto gpu_depth = [&] { return depth_of(gpu, bilinear); };
  Outcome o;

  /* The buffer is off: the readback path gives the bytes. */
  o = run(0, 0, VM_READ_SNAPSHOT_OK, bilinear);
  CHECK(o.snapshot_calls == 1 && o.scalar_calls == 0 && !o.from_cpu && o.snapshot);
  CHECK(o.result == gpu_depth() && o.wheel.empty());
  std::printf("PASS buffer off: the readback path\n");

  /* The mode on: the CPU bytes are the result. The query reads no GPU surface. */
  o = run(1, 4, VM_READ_SNAPSHOT_OK, bilinear);
  CHECK(o.snapshot_calls == 0 && o.scalar_calls == 0 && o.from_cpu && !o.snapshot);
  CHECK(o.result == depth_of(cpu_bytes, bilinear) && o.wheel.empty());
  /* The buffer does not hold the four bytes: the readback path. */
  o = run(1, 3, VM_READ_SNAPSHOT_OK, bilinear);
  CHECK(o.snapshot_calls == 1 && !o.from_cpu && o.result == gpu_depth() && o.wheel.empty());
  std::printf("PASS mode on: the CPU bytes, or the readback path without them\n");

  /* The shadow mode: the readback path is the result, the line holds both. */
  o = run(2, 4, VM_READ_SNAPSHOT_OK, point);
  const std::string line = "[DEFORM_WHEEL] address=00001000 offset=0 level=point cpu=a1a2a3a4 gpu=";
  CHECK(o.snapshot_calls == 1 && !o.from_cpu && o.snapshot);
  CHECK(o.result == depth_of(gpu, point) && o.wheel == line + hex4(gpu));
  o = run(2, 4, VM_READ_SNAPSHOT_UNAVAILABLE, point);
  CHECK(o.scalar_calls == 4 && o.order == "0132" && !o.snapshot);
  CHECK(o.result == depth_of(gpu, point) && o.wheel == line + hex4(gpu));
  o = run(2, 4, VM_READ_SNAPSHOT_OK, bilinear);
  CHECK(o.wheel == "[DEFORM_WHEEL] address=00001000 offset=0 level=bilinear cpu=a1a2a3a4 gpu=" + hex4(gpu));
  o = run(2, 3, VM_READ_SNAPSHOT_OK, point);
  CHECK(o.snapshot_calls == 1 && o.wheel.empty());
  std::printf("PASS shadow mode: the GPU bytes are the result, the wheel line holds both\n");
  return 0;
}
'''

# (name, production text, changed text). Each changed text must fail a fixture.
RUNTIME_MUTANTS = [
    ("buffer-on-for-zero", '    return value && *value && strcmp(value, "0") != 0;', '    return value != NULL;'),
    ("buffer-on-without-switch", 's_deform.buffer = deform_switch("RSX_DEFORM_BUFFER");', "s_deform.buffer = 1;"),
    ("true-size-without-buffer", "    return deform_on() && s_deform.buffer && deform_listed(offset);",
     "    return deform_on() && deform_listed(offset);"),
    ("shadow-serves-the-gpu-path", "return deform_on() && s_deform.buffer && !s_deform.shadow;",
     "return deform_on() && s_deform.buffer;"),
    ("serve-while-changing", "if (!sequence || (sequence & 1) || !deform_surface_holds(s, address, bytes)) continue;",
     "if (!sequence || !deform_surface_holds(s, address, bytes)) continue;"),
    ("serve-below-the-base", "(u64)address >= begin && (u64)address + bytes <= end)",
     "(u64)address + bytes <= end)"),
    ("mode-reports-on-in-shadow", "return !deform_on() || !s_deform.buffer ? 0 : s_deform.shadow ? 2 : 1;",
     "return !deform_on() || !s_deform.buffer ? 0 : 1;"),
    ("shadow-sample-reads-guest", "    return s->ops[0] ? s->ops[s_deform.op] : vm_base + s->guest_address;",
     "    return vm_base + s->guest_address;"),
    ("sample-skips-mip-row",
     "            else if (at >= mip_begin && at < mip_end) out[count++] = mip[at - mip_begin];\n", ""),
    ("sample-skips-the-padding",
     "            else if (at >= mip_end && at < mip_begin + s->pitch) {\n"
     "                out[count++] = vm_base[at];\n                from_row++;\n            }\n", ""),
    ("padding-from-the-texels", "out[count++] = vm_base[at];", "out[count++] = mip[(at - mip_begin) % s->mip_width];"),
    ("padding-into-row-1", "at < mip_begin + s->pitch)", "at < mip_begin + 2 * (u64)s->pitch)"),
    ("row-counts-every-read", "        if (from_row) {\n", "        if (from_row || 1) {\n"),
    ("row-four-bytes-not-counted",
     "            if (mode == 1 && count == 4)\n"
     "                atomic_fetch_add_explicit(&s_deform_row_from_cpu, 1, memory_order_relaxed);\n", ""),
    ("row-line-not-at-the-first-read",
     "            u64 reads = atomic_fetch_add_explicit(&s_deform_row_reads, 1, memory_order_relaxed) + 1;\n",
     "            u64 reads = atomic_fetch_add_explicit(&s_deform_row_reads, 1, memory_order_relaxed);\n"),
    ("row-counts-the-shadow-mode",
     "            if (mode == 1 && count == 4)\n", "            if (count == 4)\n"),
    ("row-line-one-read-late",
     "            if (reads == 1 || reads % 1024 == 0) deform_row_stats_print();\n",
     "            if ((reads & 1023) == 1) deform_row_stats_print();\n"),
    ("row-line-swaps-its-counts",
     "            (unsigned long long)atomic_load_explicit(&s_deform_row_reads, memory_order_relaxed),\n"
     "            (unsigned long long)atomic_load_explicit(&s_deform_row_from_cpu, memory_order_relaxed));",
     "            (unsigned long long)atomic_load_explicit(&s_deform_row_from_cpu, memory_order_relaxed),\n"
     "            (unsigned long long)atomic_load_explicit(&s_deform_row_reads, memory_order_relaxed));"),
    ("wheel-line-in-mode-on", "    if (rsx_deform_mode() != 2) return;", "    if (rsx_deform_mode() != 1) return;"),
    ("wheel-line-unbounded",
     "    if (atomic_load_explicit(&s_deform_wheel_frames, memory_order_relaxed) > s_deform.log_frames) return;",
     "    if (atomic_load_explicit(&s_deform_wheel_frames, memory_order_relaxed) > 1000000) return;"),
    ("first-call-reads-off", "            st = s_deform.any ? 2 : 0;\n", ""),
    ("wheel-line-swaps-x-and-y", "(unsigned long long)frame, offset % pitch, offset / pitch,",
     "(unsigned long long)frame, offset / pitch, offset % pitch,"),
    ("time-in-seconds", "    return perf_now() * 1000.0;", "    return perf_now();"),
    ("wheel-before-compare", "if (!s || !atomic_load_explicit(&s->compared, memory_order_relaxed)) return;",
     "if (!s) return;"),
    ("sample-does-not-wait",
     "            if (mode != 1) continue;\n            sequence = deform_sequence_even(s);",
     "            if (mode != 1) continue;"),
    ("sample-finds-no-changing-record", "    if (!s && mode == 1) s = deform_surface_changing(address);",
     "    if (!s && mode == 1) s = NULL;"),
    ("wait-bound-returns-the-changing-record",
     "    while ((sequence = atomic_load_explicit(&s->sequence, memory_order_acquire)) & 1) {",
     "    while (((sequence = atomic_load_explicit(&s->sequence, memory_order_acquire)) & 1)\n"
     "           && perf_now() - start < RSX_DEFORM_SAMPLE_WAIT_S) {"),
    ("wait-bound-at-once", "        if (perf_now() - start >= RSX_DEFORM_SAMPLE_WAIT_S) {",
     "        if (perf_now() - start >= 0.0) {"),
    ("wait-without-yield", "        rsx_deform_yield();\n", ""),
    ("auto-word-ignored", "            *auto_find = 1;\n", ""),
    ("auto-off-without-offsets", "if (!s_deform.n_offsets && !s_deform.auto_find) return;", "if (!s_deform.n_offsets) return;"),
    ("auto-any-layout", "(format & 0x1Fu) == 0x09u && ", ""),
    ("auto-short-pitch", "pitch == clip_w", "pitch <= clip_w"),
    ("auto-lists-level-1", "pitch == clip_w", "pitch >= clip_w"),
    ("auto-long-pitch", " && pitch <= 4096u;", ";"),
    ("auto-not-square", " && clip_w == clip_h", ""),
    ("auto-small", "clip_w >= 1024u", "clip_w >= 512u"),
    ("auto-any-size", "\n        && !(clip_w & (clip_w - 1u))", "\n       "),
    ("auto-only-4096", "clip_w >= 1024u", "clip_w >= 4096u"),
    ("reuse-the-newest", "s_deform_surface[i].used < s_deform_surface[slot].used", "s_deform_surface[i].used > s_deform_surface[slot].used"),
    ("reuse-an-offset-of-the-text", "for (int i = s_deform.n_fixed; i <", "for (int i = 0; i <"),
    ("reuse-keeps-the-record", "    if (slot >= 0) deform_record_empty(&s_deform_surface[slot]);\n", ""),
    ("listing-without-its-age", "    deform_slot_used(n);\n", ""),
    ("the-frame-count-is-the-age", "s_deform_surface[slot].used = ++s_deform_uses;", "s_deform_surface[slot].used = s_d3d.frame_count;"),
    ("next-track-keeps-the-records", "        deform_record_empty(other);\n", ""),
    ("next-track-empties-itself", "if (other == s || !atomic", "if (!atomic"),
    ("next-track-empties-the-next", "other->guest_address >= end", "other->guest_address > end"),
    ("next-track-empties-the-one-before", "other->mip_width <= begin", "other->mip_width < begin"),
    ("next-track-empties-one-side", "if (other->guest_address >= end ||", "if (other->guest_address >= begin ||"),
    ("empty-clears-the-binding",
     "    atomic_store_explicit(&s->sequence, 0, memory_order_release);",
     "    s->guest_address = s->mip_address = 0;\n"
     "    atomic_store_explicit(&s->sequence, 0, memory_order_release);"),
    ("the-numbers-start-again-after-an-end", "    (void)deform_changes_add(2);",
     "    atomic_store_explicit(&s_deform_changes, 0, memory_order_relaxed);"),
    ("an-end-is-no-change", "    (void)deform_changes_add(2);", ""),
    ("an-end-turns-the-parity", "    (void)deform_changes_add(2);", "    (void)deform_changes_add(1);"),
    ("painted-write-stays-pending", "r->cpu_generation=r->gpu_generation;cpu_surface_view_update(r);", "cpu_surface_view_update(r);"),
    ("painted-write-without-its-view", "r->cpu_generation=r->gpu_generation;cpu_surface_view_update(r);", "r->cpu_generation=r->gpu_generation;"),
    ("each-write-counts-as-painted", "OffRT *r=&s_d3d.off_rt[primary];\n    r->cpu_generation", "OffRT *r=s_d3d.off_rt;r[1]=r[primary];r[1]"
     ".cpu_generation=r[1].gpu_generation;\n    r->cpu_generation"),
    ("another-target-keeps-the-record", "s->offset, address);\n        deform_record_empty(s);\n", "s->offset, address);\n"),
    ("the-map-ends-itself", "        if (deform_same_target(s, address, pitch, width, height, format)) return 1;\n", ""),
    ("another-format-is-the-map", "\n        && rsx_surface_readback_bpp(format) == 1;", ";"),
    ("another-pitch-is-the-map", " && s->pitch == pitch", ""),
    ("another-width-is-the-map", " && s->width == width", ""),
    ("another-height-is-the-map", " && s->height == height", ""),
    ("an-output-without-a-draw-ends-the-map", "if((!i || draw->rt_mrt[i-1]) && s_cpu_surface_deform", "if(s_cpu_surface_deform"),
    ("only-the-first-output-ends-a-map", "if((!i || draw->rt_mrt[i-1]) && s_cpu_surface_deform", "if(!i && s_cpu_surface_deform"),
    ("the-first-output-ends-no-map", "if((!i || draw->rt_mrt[i-1]) && s_cpu_surface_deform", "if(i && draw->rt_mrt[i-1] && s_cpu_surface_deform"),
    ("no-target-is-at-address-0", "!deform_buffer_on() || !address || ", "!deform_buffer_on() || "),
    ("level-1-ends-the-map", "if (address >= s->mip_address ||", "if (address > s->mip_address ||"),
    ("the-neighbour-before-ends-the-map", "(u64)address + bytes <= s->guest_address) continue;", "(u64)address + bytes < s->guest_address) continue;"),
    ("a-long-target-wraps", "(u64)address + bytes <= s->guest_address) continue;", "(u32)(address + bytes) <= s->guest_address) continue;"),
    ("the-shadow-mode-takes-the-target", "if (!deform_buffer_on() || !address || ", "if (!address || "),
    ("read-of-a-record-that-went", "if (!sequence || s->guest_address != address) return 0;", "if (!sequence) return 0;"),
    ("read-after-the-bound", "if (!sequence || s->guest_address != address) return 0;", "if (s->guest_address != address) return 0;"),
    ("auto-lists-twice", "    if (deform_listed(offset)) return 1;\n", ""),
    ("auto-without-limit", "    if (n >= (int)RSX_DEFORM_TARGETS_MAX) n = deform_slot_reuse();", "    if (n >= 64) n = deform_slot_reuse();"),
    ("auto-without-switch", "    if (!s_deform.auto_find || !offset) return 0;", "    if (!offset) return 0;"),
    ("given-ends-a-record-before-the-block",
     "        if (s_deform_surface[i].guest_address >= address\n            && (u64)s_deform_surface[i]",
     "        if ((u64)s_deform_surface[i]"),
    ("given-ends-a-record-behind-the-block", "guest_address < (u64)address + bytes)", "guest_address <= (u64)address + bytes)"),
    ("given-ends-nothing", "            deform_record_empty(&s_deform_surface[i]);\n}\n", "            (void)0;\n}\n"),
]
QUERY_MUTANTS = [
    ("cpu-path-ignored", CPU_BRANCH, "    if (false) {"),
    ("partial-cpu-bytes-used", "deform == 1 && cpu_count == 4) {", "deform == 1) {"),
    ("cpu-bytes-copied-wrong", "patch.samples[index] = cpu[index];", "patch.samples[index] = cpu[3 - index];"),
    ("offsets-reversed", "offsets[index] = static_cast<std::uint32_t>(plan.byte_offsets[index]);",
     "offsets[index] = static_cast<std::uint32_t>(plan.byte_offsets[3 - index]);"),
    ("shadow-uses-cpu-bytes", CPU_BRANCH, "    if (deform >= 1 && cpu_count == 4) {"),
    ("wheel-line-without-cpu-bytes", "if (deform == 2 && cpu_count == 4)", "if (deform == 2 && cpu_count > 0)"),
    ("wheel-level-swapped", '                                 ? "bilinear"\n                                 : "point",',
     '                                 ? "point"\n                                 : "bilinear",'),
]
WIRING_MUTANTS = [
    ("backend-without-batch-hook", {"backend": lambda text: text.replace("    rsx_deform_batch_end();\n", "")}),
    ("batch-hook-before-frame-complete",
     {"backend": lambda text: text.replace("cpu_surface_frame_complete();\n    rsx_deform_batch_end();",
                                           "rsx_deform_batch_end();\n    cpu_surface_frame_complete();")}),
    ("backend-without-true-size", {"backend": lambda text: text.replace(TRUE_SIZE, TRUE_SIZE.replace("!rsx_deform_true_size(raw) && ", ""))}),
    ("backend-without-auto-note", {"backend": lambda text: text.replace(AUTO_NOTE, "")}),
    ("init-without-serve-hook",
     {"deform": lambda text: text.replace("    s_cpu_surface_deform.serve = rsx_deform_serve_range;\n", "")}),
    ("init-without-drawn-hook",
     {"deform": lambda text: text.replace("    s_cpu_surface_deform.drawn = rsx_deform_target_drawn;\n", "")}),
    ("a-write-without-its-paint",
     {"backend": lambda text: text.replace(WRITTEN, WRITTEN[:WRITTEN.index("if(dr")], 1)}),
    ("init-without-given-hook",
     {"deform": lambda text: text.replace("    s_cpu_surface_deform.given = rsx_deform_given;\n", "")}),
    ("init-without-row-line",
     {"deform": lambda text: text.replace("    atexit(deform_row_stats_print);\n", "")}),
    ("copy-ignores-owned",
     {"cpu": lambda text: text.replace(function(text, "static void cpu_surface_copy("),
                                       function(text, "static void cpu_surface_copy(").replace(OWNED + ")return;", ""))}),
    ("buffer-on-by-default",
     {"deform": lambda text: text.replace("static RsxDeformConfig s_deform = { -1, 0, { 0 }, 0, 0, 0, 0, 0, 0, 300, 0, 0, 0 };",
                                          "static RsxDeformConfig s_deform = { -1, 0, { 0 }, 0, 0, 1, 0, 0, 0, 300, 0, 0 };")}),
    ("header-without-sample-prototype",
     {"header": lambda text: re.sub(r"int\s+rsx_deform_sample\s*\([^;]*;\s*", "", text, flags=re.S)}),
    ("query-without-header", {"query": lambda text: text.replace('#include "rsx_deform_surface.h"\n', "")}),
    ("cpu-reads-not-counted", {"query": lambda text: text.replace("report(true, snapshot, from_cpu);", "report(true, snapshot);")}),
    ("header-without-yield-prototype",
     {"header": lambda text: re.sub(r"void\s+rsx_deform_yield\s*\(\s*void\s*\)\s*;", "", text)}),
    ("compare-of-an-empty-record",
     {"deform": lambda text: text.replace(
         "    if (!s->ops[0] || !atomic_load_explicit(&s->sequence, memory_order_relaxed)\n"
         "        || s->compare_frames >= s_deform.log_frames) return;",
         "    if (!s->ops[0] || s->compare_frames >= s_deform.log_frames) return;")}),
]


def runtime_text(deform, cpu):
    """The production text of the runtime fixture: the limits, the pixel operations with the switches, the record
    lookup, the wait of a read, the two public read functions, what a write of a target leaves to land, and the
    outputs that a recorded draw tells to the records."""
    for marker in (LIMITS, PIXEL, CAPTURE, RECORD, RECORD_GET, SAMPLE_WAIT, SAMPLE, WHEEL_STATICS, TIME, WHEEL):
        assert deform.count(marker) == 1, marker
    statics = deform[deform.index(WHEEL_STATICS):deform.index("\n", deform.index(WHEEL_STATICS))]
    hooks_end = cpu.index("} s_cpu_surface_deform;") + len("} s_cpu_surface_deform;")
    return "\n\n".join([
        cpu[cpu.rindex("static struct {", 0, hooks_end):hooks_end],
        deform[deform.index(LIMITS):deform.index(PIXEL)],
        deform[deform.index(PIXEL):deform.rindex("/*", 0, deform.index(CAPTURE))],
        deform[deform.index(RECORD):deform.index(RECORD_GET)],
        statics, function(deform, TIME), deform[deform.index(SAMPLE_WAIT):deform.index(SAMPLE)],
        function(deform, SAMPLE), function(deform, WHEEL),
        function(cpu, "static void cpu_surface_written("), function(cpu, "static void cpu_surface_painted("),
        function(cpu, "static u32 cpu_surface_recorded_height("), function(cpu, "static void cpu_surface_capture(")])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler")
    parser.add_argument("--vendor", type=Path, default=ROOT / "vendor/ps3recomp", help="folder of the runtime source")
    parser.add_argument("--output", type=Path, help="folder for the composed programs and result.json")
    args = parser.parse_args()
    if os.name == "nt":
        from project import build_environment

        os.environ.update(build_environment())
    vendor = args.vendor
    paths = {name: vendor / name for name in (BACKEND, CPU_SURFACE, DEFORM, HEADER)}
    paths["query"] = ROOT / QUERY
    texts = {name: path.read_text(encoding="utf-8") for name, path in paths.items()}
    out = args.output or ROOT / "build/self-tests/deform-cpu-buffer"
    out.mkdir(parents=True, exist_ok=True)
    report = {
        "qualification": "Production switch code, record lookup, public read functions and the read block of the "
                         "query with authored services. The painter and the shadow comparison run in the fork check "
                         "tests/check_rsx_deform_surface.py. The GPU comparison needs a game run.",
        "source_sha256": {str(path.relative_to(ROOT)) if path.is_relative_to(ROOT) else str(path):
                          hashlib.sha256(path.read_bytes()).hexdigest() for path in paths.values()},
        "commands": [], "mutants_rejected": [], "wiring_mutants_rejected": [],
    }

    def save():
        (out / "result.json").write_text(json.dumps(report, indent=2), encoding="utf-8")

    compiler = (args.compiler or os.environ.get("MV_CLANG") or os.environ.get("CC")
                or shutil.which("clang-cl") or shutil.which("clang") or shutil.which("cc"))
    assert compiler, "No C compiler found; pass --compiler"
    msvc = Path(compiler).name.lower() in ("cl", "cl.exe", "clang-cl", "clang-cl.exe")
    cxx = compiler if msvc else os.environ.get("CXX") or shutil.which("clang++") or shutil.which("g++") or compiler

    def run(label, kind, text):
        """None when the composed program passes, else the reason it fails."""
        folder = out / label
        folder.mkdir(exist_ok=True)
        c = folder / ("check.c" if kind == "runtime" else "check.cpp")
        if kind == "runtime":
            text = RUNTIME_FIXTURE.replace("/* PRODUCTION */",
                                           runtime_text(texts[DEFORM], texts[CPU_SURFACE]) if text is None else text)
        else:
            source = texts["query"] if text is None else text
            text = QUERY_FIXTURE.replace("/* PRODUCTION_BLOCK */", block(source))
        c.write_text(text, encoding="utf-8")
        exe = folder / ("check.exe" if os.name == "nt" else "check")
        video, include = vendor / "libs/video", vendor / "include"
        if kind == "runtime":
            if msvc:
                cmd = [compiler, "/nologo", "/O2", "/std:c11", "/experimental:c11atomics", "/clang:-std=c17",
                       "/I" + str(video), "/I" + str(include), str(c), "/Fo" + str(folder) + os.sep, "/Fe" + str(exe)]
            else:
                cmd = [compiler, "-std=c11", "-O2", "-I" + str(video), "-I" + str(include), str(c), "-o", str(exe), "-lm"]
        else:
            depth = ROOT / "src/motorstorm/deformation_depth.cpp"
            if msvc:
                cmd = [compiler, "/nologo", "/std:c++20", "/O2", "/EHsc", "/W4", "/D_CRT_SECURE_NO_WARNINGS",
                       "/I" + str(include), "/I" + str(ROOT / "src/motorstorm"), str(c), str(depth),
                       "/Fo" + str(folder) + os.sep, "/Fe" + str(exe)]
            else:
                cmd = [cxx, "-std=c++20", "-O2", "-I" + str(include), "-I" + str(ROOT / "src/motorstorm"),
                       str(c), str(depth), "-o", str(exe)]
        built = subprocess.run(cmd, capture_output=True, text=True)
        (folder / "build.log").write_text(built.stdout + built.stderr, encoding="utf-8")
        report["commands"].append({"name": label, "command": cmd, "returncode": built.returncode, "kind": "build"})
        save()
        assert built.returncode == 0, label + " does not build: " + (built.stdout + built.stderr).strip()[-900:]
        done = subprocess.run([str(exe)], capture_output=True, text=True, timeout=300)
        (folder / "run.log").write_text(done.stdout + done.stderr, encoding="utf-8")
        report["commands"].append({"name": label, "returncode": done.returncode, "kind": "run"})
        save()
        if done.returncode:
            fails = [line for line in done.stdout.splitlines() if line.startswith("FAIL")]
            return "exit %d: %s" % (done.returncode, fails[-1] if fails else done.stderr.strip()[-200:])
        if "PASS" not in done.stdout:
            return "no PASS line"
        return None

    wiring(texts[BACKEND], texts[CPU_SURFACE], texts[DEFORM], texts[HEADER], texts["query"])
    print("PASS wiring: record sites, init, batch hook, true size, deform hooks in the read paths, "
          "switches off by default, prototypes, query order")

    actual = runtime_text(texts[DEFORM], texts[CPU_SURFACE])
    failure = run("runtime", "runtime", actual)
    assert failure is None, "runtime: " + failure
    print((out / "runtime" / "run.log").read_text(encoding="utf-8").strip().replace("\n", "; "))
    for name, before, after in RUNTIME_MUTANTS:
        assert actual.count(before) == 1, name
        failure = run("mutant-runtime-" + name, "runtime", actual.replace(before, after))
        assert failure is not None, "mutant survived: " + name
        report["mutants_rejected"].append(name)
        print("PASS mutant " + name + " rejected: " + failure)

    failure = run("query", "query", None)
    assert failure is None, "query: " + failure
    print((out / "query" / "run.log").read_text(encoding="utf-8").strip().replace("\n", "; "))
    for name, before, after in QUERY_MUTANTS:
        assert texts["query"].count(before) == 1, name
        changed = texts["query"].replace(before, after)
        assert changed != texts["query"], name
        failure = run("mutant-query-" + name, "query", changed)
        assert failure is not None, "mutant survived: " + name
        report["mutants_rejected"].append(name)
        print("PASS mutant " + name + " rejected: " + failure)

    keys = {"backend": BACKEND, "cpu": CPU_SURFACE, "deform": DEFORM, "header": HEADER, "query": "query"}
    for name, changes in WIRING_MUTANTS:
        changed = {key: texts[path] for key, path in keys.items()}
        for where, change in changes.items():
            changed[where] = change(changed[where])
            assert changed[where] != texts[keys[where]], (name, where)
        try:
            wiring(changed["backend"], changed["cpu"], changed["deform"], changed["header"], changed["query"])
        except AssertionError as exc:
            report["wiring_mutants_rejected"].append(name)
            print("PASS wiring mutant " + name + " rejected: " + str(exc))
            continue
        raise AssertionError("wiring mutant survived: " + name)

    if os.name == "nt":
        includes = [vendor / part for part in ("include", "libs/video", "runtime/ppu", "runtime/spu", "runtime/memory",
                                               "runtime/syscalls", "runtime/platform")]
        cmd = [compiler, "/nologo", "/Zs", "/std:c11", "/experimental:c11atomics", "/clang:-std=c17",
               "/D_CRT_SECURE_NO_WARNINGS", "-Wno-everything", *["/I" + str(p) for p in includes],
               str(vendor / BACKEND)]
        syntax = subprocess.run(cmd, capture_output=True, text=True)
        report["commands"].append({"name": "syntax", "command": cmd, "returncode": syntax.returncode, "kind": "build"})
        save()
        assert syntax.returncode == 0, "backend syntax: " + (syntax.stdout + syntax.stderr).strip()[-400:]
        print("PASS the backend compiles syntax-only with the deform file and the header")
    else:
        print("SKIP the backend syntax check: it needs the Windows toolchain")

    save()
    report["passed"] = True
    print("PASS: CPU deformation buffer, switches, read paths and game sampler path ("
          + str(len(RUNTIME_MUTANTS)) + " runtime, " + str(len(QUERY_MUTANTS)) + " query and "
          + str(len(WIRING_MUTANTS)) + " wiring mutants rejected)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
