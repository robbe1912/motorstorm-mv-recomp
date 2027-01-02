"""Compile the production render-target feedback decisions against authored draws."""
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from check_rsx_submit_draws import VIDEO, compile_c, function

SEP = '\n/* next production part */\n'
HELPERS = 'static int rt_feedback_copy_on(void)\n{'
TAKE = 'static void off_rt_snapshot_take(int slot)'
RECORD_END = '} D3D12DrawRecord;'
TEX_FIELDS = ('u32 raw;', 'int set;')
FIELDS = ('int tex_rt[16];', 'u32 fb_mask;', 'u32 fb_units;', 'u32 rt_off;', 'u32 rt_mrt[3];', 'u32 rt_w, rt_h;', 'u32 rt_fmt;', 'u32 paint_known;',
          'rsx_paint_box paint[RSX_PAINT_DRAW_BOXES];')
TRANSITION = 'static void off_rt_transition(int slot, D3D12_RESOURCE_STATES to)'
DETECT = 'int _fb = 0;\n        unsigned _fb_units = 0;'
DETECT_IF = 'if (rt_feedback_copy_on() && (dr->rt_off'
USE = 'ID3D12Resource* _src = s_d3d.off_rt[rt].res;'
USE_END = 'D3D12_DEFAULT_SHADER_4_COMPONENT_MAPPING);'
MISS_IF = 'if (rt_feedback_copy_on()) {'
CLEAR_IF = 'if (dr->is_clear) {'
FB_NOW = 'const u32 _fb_now = '
COUNTS = ('cpu_surface_written(', 'off_rt_painted(')   # the calls of the replay loop that count a write and tell its boxes
PARTS = ('OFFRT', 'TEX', 'RECORD', 'TRANSITION', 'HELPERS', 'DETECT', 'USE', 'MISS', 'CLEAR', 'DRAW')
# The states that run with a switch of their own.
SWITCHED = {'box: with the switch off': {'RSX_RT_FEEDBACK_BOXES': '0'}, 'box: with a debug switch': {'VP_PROBE': '1234'}}
UNTOLD = ('DBG_ZOOM', 'RSX_DBG_SCALE', 'RT_CLEARDBG', 'VP_BYPASS', 'VP_PROBE', 'VP_TESTTRI', 'VP_W_ONE')
FIXTURE = r'''#define _CRT_SECURE_NO_WARNINGS   /* the runtime build uses /wd4996 */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef uint32_t u32;
typedef uint64_t u64;
typedef int HRESULT;
typedef int DXGI_FORMAT;
typedef unsigned UINT;
#include "rsx_paint_boxes.h"   /* the production headers; the runner copies them next to the unit */
#include "rsx_surface_samples.h"
/* The part of the D3D12 surface that the feedback code uses. A resource is an
 * opaque pointer; the constants only have to differ from each other. */
typedef struct ID3D12Resource ID3D12Resource;
typedef struct ID3D12PipelineState ID3D12PipelineState;
typedef enum { D3D12_RESOURCE_STATE_RENDER_TARGET = 0x4, D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE = 0x40,
               D3D12_RESOURCE_STATE_COPY_DEST = 0x80, D3D12_RESOURCE_STATE_COPY_SOURCE = 0x800 } D3D12_RESOURCE_STATES;
typedef enum { D3D12_RESOURCE_BARRIER_TYPE_TRANSITION = 0 } D3D12_RESOURCE_BARRIER_TYPE;
typedef enum { D3D12_RESOURCE_BARRIER_FLAG_NONE = 0 } D3D12_RESOURCE_BARRIER_FLAGS;
typedef enum { D3D12_TEXTURE_LAYOUT_UNKNOWN = 0 } D3D12_TEXTURE_LAYOUT;
typedef enum { D3D12_RESOURCE_DIMENSION_TEXTURE2D = 4 } D3D12_RESOURCE_DIMENSION;
typedef enum { D3D12_HEAP_TYPE_DEFAULT = 1 } D3D12_HEAP_TYPE;
typedef enum { D3D12_HEAP_FLAG_NONE = 0 } D3D12_HEAP_FLAGS;
typedef struct { UINT Count, Quality; } DXGI_SAMPLE_DESC;
typedef struct {
    D3D12_RESOURCE_DIMENSION Dimension;
    u64 Width;
    UINT Height;
    uint16_t DepthOrArraySize, MipLevels;
    DXGI_FORMAT Format;
    DXGI_SAMPLE_DESC SampleDesc;
    D3D12_TEXTURE_LAYOUT Layout;
} D3D12_RESOURCE_DESC;
typedef struct { D3D12_HEAP_TYPE Type; } D3D12_HEAP_PROPERTIES;
typedef struct {
    ID3D12Resource* pResource;
    UINT Subresource;
    D3D12_RESOURCE_STATES StateBefore, StateAfter;
    D3D12_RESOURCE_BARRIER_FLAGS Flags;
} D3D12_RESOURCE_TRANSITION_BARRIER;
typedef struct {
    D3D12_RESOURCE_BARRIER_TYPE Type;
    D3D12_RESOURCE_BARRIER_FLAGS Flags;
    D3D12_RESOURCE_TRANSITION_BARRIER Transition;
} D3D12_RESOURCE_BARRIER;
typedef struct { UINT left, top, front, right, bottom, back; } D3D12_BOX;
typedef enum { D3D12_TEXTURE_COPY_TYPE_SUBRESOURCE_INDEX = 0 } D3D12_TEXTURE_COPY_TYPE;
typedef struct { ID3D12Resource* pResource; D3D12_TEXTURE_COPY_TYPE Type; UINT SubresourceIndex; } D3D12_TEXTURE_COPY_LOCATION;
#define D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES 0xffffffffu
#define FAILED(hr) ((hr) < 0)
#define D3D12_DEFAULT_SHADER_4_COMPONENT_MAPPING 0x1688u
#define E_OUTOFMEMORY ((HRESULT)-2147483634)      /* 0x8000000E */
static const int IID_ID3D12Resource = 0;          /* the code passes its address only */
@OFFRT@
typedef struct {
    struct {
@TEX@
    } tex[16];
@RECORD@
} D3D12DrawRecord;
#define POOL 8
#define OFFS(k) (0x1000u * (u32)((k) + 1))        /* raw RSX offset of pool slot k */
#define RES(k) ((ID3D12Resource*)(uintptr_t)(0x10000u + 0x100u * (u32)(k)))
typedef struct {
    HRESULT (*CreateCommittedResource)(void* self, const void* props, D3D12_HEAP_FLAGS flags, const void* desc,
                                       D3D12_RESOURCE_STATES state, const void* layout, const void* iid, void** out);
} DevVtbl;
typedef struct { const DevVtbl* lpVtbl; } Dev;
typedef struct {
    void (*ResourceBarrier)(void* self, UINT count, const D3D12_RESOURCE_BARRIER* barriers);
    void (*CopyResource)(void* self, ID3D12Resource* dst, ID3D12Resource* src);
    void (*CopyTextureRegion)(void* self, const D3D12_TEXTURE_COPY_LOCATION* dst, UINT x, UINT y, UINT z,
                              const D3D12_TEXTURE_COPY_LOCATION* src, const D3D12_BOX* box);
} CmdVtbl;
typedef struct { const CmdVtbl* lpVtbl; } Cmd;
static struct { Dev* device; Cmd* cmd_list; OffRT off_rt[POOL]; } s_d3d;
static HRESULT create_result;       /* HRESULT of every CreateCommittedResource */
static int create_calls, copy_calls;
static unsigned s_mask;             /* units the program of the record samples */
static ID3D12Resource* s_written;   /* resource of the last srv_write */
static ID3D12Resource *s_copy_dst, *s_copy_src;
static D3D12_RESOURCE_STATES s_copy_src_state;   /* tracked state of the copied target */
/* The states as the command list has them, whatever the backend tracks: of the target in slot k, and of its snapshot. */
static D3D12_RESOURCE_STATES s_real[POOL], s_real_snap[POOL];
static D3D12_RESOURCE_STATES* real_state(const ID3D12Resource* res) {
    for (int k = 0; k < POOL; k++) {
        if (res == RES(k)) return &s_real[k];
        if (res && res == s_d3d.off_rt[k].snap) return &s_real_snap[k];
    }
    fprintf(stderr, "a resource that nobody made\n");
    exit(4);
}
static HRESULT stub_create(void* self, const void* props, D3D12_HEAP_FLAGS flags, const void* desc,
                           D3D12_RESOURCE_STATES state, const void* layout, const void* iid, void** out) {
    const size_t slot = (size_t)((char*)out - (char*)s_d3d.off_rt) / sizeof(OffRT);
    (void)self; (void)props; (void)flags; (void)desc; (void)layout; (void)iid;
    create_calls++;
    *out = (ID3D12Resource*)(uintptr_t)(0x20000u + 0x100u * slot);   /* a failed call leaves a pointer behind too */
    s_real_snap[slot] = state;
    return create_result;
}
static void stub_barrier(void* self, UINT count, const D3D12_RESOURCE_BARRIER* barriers) {
    (void)self;
    for (UINT i = 0; i < count; i++) {
        const D3D12_RESOURCE_TRANSITION_BARRIER* t = &barriers[i].Transition;
        D3D12_RESOURCE_STATES* real = real_state(t->pResource);
        if (barriers[i].Type != D3D12_RESOURCE_BARRIER_TYPE_TRANSITION || t->Subresource != D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES ||
            t->StateBefore != *real || t->StateAfter == *real) {
            fprintf(stderr, "a barrier from %X to %X for a resource in %X\n", (unsigned)t->StateBefore, (unsigned)t->StateAfter, (unsigned)*real);
            exit(4);
        }
        *real = t->StateAfter;
    }
}
static void copy_states(const ID3D12Resource* dst, const ID3D12Resource* src) {
    if (*real_state(src) == D3D12_RESOURCE_STATE_COPY_SOURCE && *real_state(dst) == D3D12_RESOURCE_STATE_COPY_DEST) return;
    fprintf(stderr, "a copy from a resource in %X to one in %X\n", (unsigned)*real_state(src), (unsigned)*real_state(dst));
    exit(4);
}
/* The bytes of the target MAP and of its snapshot: the copies move them. */
enum { MAP = 5, SIDE = 1024 };
static uint8_t s_map[SIDE][SIDE], s_shot[SIDE][SIDE];
static int region_calls;
static u64 region_texels;
static void stub_region(void* self, const D3D12_TEXTURE_COPY_LOCATION* dst, UINT x, UINT y, UINT z,
                        const D3D12_TEXTURE_COPY_LOCATION* src, const D3D12_BOX* box) {
    (void)self;
    region_calls++;
    copy_states(dst->pResource, src->pResource);
    if (src->pResource != RES(MAP) || dst->pResource != s_d3d.off_rt[MAP].snap || src->SubresourceIndex || dst->SubresourceIndex ||
        z || box->front || box->back != 1u || s_d3d.off_rt[MAP].st != D3D12_RESOURCE_STATE_COPY_SOURCE ||
        box->left >= box->right || box->top >= box->bottom || box->right > SIDE || box->bottom > SIDE ||
        x + box->right - box->left > SIDE || y + box->bottom - box->top > SIDE) abort();
    for (UINT r = box->top; r < box->bottom; r++) memcpy(&s_shot[y + r - box->top][x], &s_map[r][box->left], box->right - box->left);
    region_texels += (u64)(box->right - box->left) * (box->bottom - box->top);
}
static void stub_copy(void* self, ID3D12Resource* dst, ID3D12Resource* src) {
    (void)self;
    copy_calls++;
    copy_states(dst, src);
    if (src == RES(MAP) && dst == s_d3d.off_rt[MAP].snap) memcpy(s_shot, s_map, sizeof s_shot);
    s_copy_dst = dst;
    s_copy_src = src;
    s_copy_src_state = (D3D12_RESOURCE_STATES)0;
    for (int k = 0; k < POOL; k++)
        if (s_d3d.off_rt[k].res == src) s_copy_src_state = s_d3d.off_rt[k].st;
}
static const DevVtbl s_dev_vtbl = { stub_create };
static const CmdVtbl s_cmd_vtbl = { stub_barrier, stub_copy, stub_region };
static Dev s_device = { &s_dev_vtbl };
static Cmd s_cmd = { &s_cmd_vtbl };
/* The backend functions that the production code calls, as plain models. */
static int off_rt_find(u32 off) {
    if (!off) return -1;
    for (int k = 0; k < POOL; k++)
        if (s_d3d.off_rt[k].res && s_d3d.off_rt[k].off == off) return k;
    return -1;
}
static unsigned guest_sampler_record_mask(const D3D12DrawRecord* dr) { (void)dr; return s_mask; }
static void cpu_surface_written(int primary, const int secondary[3]) {
    if (primary >= 0) s_d3d.off_rt[primary].gpu_generation++;
    for (int i = 0; i < 3; i++) if (secondary[i] >= 0) s_d3d.off_rt[secondary[i]].gpu_generation++;
}
static void srv_write(u32 heap_slot, ID3D12Resource* res, DXGI_FORMAT fmt, UINT mapping) {
    (void)heap_slot; (void)fmt; (void)mapping;
    s_written = res;
}
@TRANSITION@
@HELPERS@
/* The detection block of the pre-pass, where the record loop holds it. */
static void detect(D3D12DrawRecord* dr, int* fb, unsigned* fb_units) {
@DETECT@
    *fb = _fb;
    *fb_units = _fb_units;
}
static int s_fb;
/* The per-unit block of the pre-pass, for one unit that resolves to OffRT slot rt. */
static ID3D12Resource* use_run(D3D12DrawRecord* dr, int u) {
    const int _u = u, rt = dr->tex_rt[u];
    const u32 wslot = 64;
    int _fb;
    unsigned _fb_units;
    detect(dr, &_fb, &_fb_units);
    s_fb = _fb;
@USE@
    (void)rt; (void)_u; (void)wslot; (void)_fb; (void)_fb_units;   /* a mutant can drop their last use in the block */
    return _src;
}
/* The miss check of the replay loop, for the targets that are bound. */
static void replay(const D3D12DrawRecord* dr, int cur_rt, const int cur_m[3], ID3D12PipelineState* dpso,
                   u32 dsampler_mask) {
@MISS@
    (void)dr; (void)cur_rt; (void)cur_m; (void)dpso; (void)dsampler_mask;
}
/* The replay loop: what it does for the snapshots with a clear and with a draw, in its order. */
static void replay_clear(int cur_rt, const int cur_m[3]) {
@CLEAR@
    (void)cur_rt; (void)cur_m;
}
static void replay_draw(const D3D12DrawRecord* dr, int cur_rt, const int cur_m[3], ID3D12PipelineState* dpso,
                        ID3D12PipelineState* next_pso, u32 dsampler_mask) {
@DRAW@
    (void)dr; (void)cur_rt; (void)cur_m; (void)dpso; (void)next_pso; (void)dsampler_mask;
}
#define CHECK(cond) do { if (!(cond)) return #cond; } while (0)
static void reset(void) {
    memset(&s_d3d, 0, sizeof s_d3d);
    s_d3d.device = &s_device;
    s_d3d.cmd_list = &s_cmd;
    for (int k = 0; k < POOL; k++) {
        OffRT* r = &s_d3d.off_rt[k];
        r->res = RES(k);
        r->off = OFFS(k);
        r->w = 320u * (u32)(k + 1);
        r->h = 180u;
        r->dxgi = 87u;
        r->st = s_real[k] = D3D12_RESOURCE_STATE_RENDER_TARGET;
    }
    create_result = 0;
    create_calls = copy_calls = region_calls = 0;
    region_texels = 0;
    s_mask = 0;
    s_written = s_copy_dst = s_copy_src = NULL;
    s_copy_src_state = (D3D12_RESOURCE_STATES)0;
}
/* A record with its colour targets and no texture units. */
static void record(D3D12DrawRecord* dr, u32 rt_off, u32 m0, u32 m1, u32 m2) {
    memset(dr, 0, sizeof *dr);
    for (int u = 0; u < 16; u++) dr->tex_rt[u] = -1;
    dr->rt_off = rt_off;
    dr->rt_mrt[0] = m0; dr->rt_mrt[1] = m1; dr->rt_mrt[2] = m2;
    if (off_rt_find(rt_off) >= 0) { dr->rt_w = s_d3d.off_rt[off_rt_find(rt_off)].w; dr->rt_h = s_d3d.off_rt[off_rt_find(rt_off)].h; }
}
static void unit(D3D12DrawRecord* dr, int u, u32 raw) {
    dr->tex[u].raw = raw;
    dr->tex[u].set = 1;
    dr->tex_rt[u] = off_rt_find(raw);
}
static const char* switch_is(int want) {
    const int first = rt_feedback_copy_on();
    CHECK(first == want);
    CHECK(rt_feedback_copy_on() == first);
    return NULL;
}
static const char* st_switch_on(void) { return switch_is(1); }
static const char* st_switch_0(void) { return switch_is(0); }
static const char* st_switch_1(void) { return switch_is(1); }
static const char* st_target_rt_off(void) {
    D3D12DrawRecord dr;
    record(&dr, OFFS(2), 0, 0, 0);
    CHECK(off_rt_is_draw_target(&dr, 2) == 1);
    CHECK(off_rt_is_draw_target(&dr, 3) == 0);
    return NULL;
}
static const char* st_target_mrt(void) {
    D3D12DrawRecord dr;
    record(&dr, OFFS(1), OFFS(2), OFFS(3), OFFS(4));
    CHECK(off_rt_is_draw_target(&dr, 1) == 1 && off_rt_is_draw_target(&dr, 2) == 1);
    CHECK(off_rt_is_draw_target(&dr, 3) == 1 && off_rt_is_draw_target(&dr, 4) == 1);
    CHECK(off_rt_is_draw_target(&dr, 0) == 0);
    record(&dr, 0, OFFS(0), 0, OFFS(5));
    CHECK(off_rt_is_draw_target(&dr, 0) == 1 && off_rt_is_draw_target(&dr, 5) == 1);
    CHECK(off_rt_is_draw_target(&dr, 2) == 0);
    return NULL;
}
static const char* st_target_none(void) {
    D3D12DrawRecord dr;
    record(&dr, 0, 0, 0, 0);
    for (int k = 0; k < POOL; k++) CHECK(off_rt_is_draw_target(&dr, k) == 0);
    return NULL;
}
/* The detection block keeps the program mask in the record whatever it decides. */
static const char* detect_case(D3D12DrawRecord* dr, unsigned mask, int want_fb, unsigned want_units) {
    int fb = -1;
    unsigned units = 0xFFFFFFFFu;
    s_mask = mask;
    detect(dr, &fb, &units);
    CHECK(fb == want_fb);
    CHECK(units == want_units && dr->fb_units == want_units);
    CHECK(dr->fb_mask == 0);
    return NULL;
}
static const char* st_detect_own(void) {          /* unit 2 samples the primary target */
    D3D12DrawRecord dr;
    record(&dr, OFFS(1), 0, 0, 0);
    unit(&dr, 2, OFFS(1));
    return detect_case(&dr, 1u << 2, 1, 1u << 2);
}
static const char* st_detect_mrt(void) {          /* unit 9 samples the second MRT entry */
    D3D12DrawRecord dr;
    record(&dr, 0, 0, OFFS(3), 0);
    unit(&dr, 9, OFFS(3));
    return detect_case(&dr, 1u << 9, 1, 1u << 9);
}
static const char* st_detect_unit15(void) {
    D3D12DrawRecord dr;
    record(&dr, 0, 0, 0, OFFS(4));
    unit(&dr, 15, OFFS(4));
    return detect_case(&dr, 1u << 15, 1, 1u << 15);
}
static const char* st_detect_late(void) {         /* the target unit follows another sampled unit */
    D3D12DrawRecord dr;
    record(&dr, OFFS(1), 0, 0, 0);
    unit(&dr, 1, OFFS(7));
    unit(&dr, 6, OFFS(1));
    return detect_case(&dr, (1u << 1) | (1u << 6), 1, (1u << 1) | (1u << 6));
}
static const char* st_detect_unsampled(void) {    /* the unit is bound to the target, the program does not sample it */
    D3D12DrawRecord dr;
    record(&dr, OFFS(1), 0, 0, 0);
    unit(&dr, 2, OFFS(1));
    return detect_case(&dr, 1u << 3, 0, 1u << 3);
}
static const char* st_detect_unset(void) {        /* the program samples unit 2, but the unit is not set */
    D3D12DrawRecord dr;
    record(&dr, OFFS(1), 0, 0, 0);
    unit(&dr, 2, OFFS(1));
    dr.tex[2].set = 0;
    return detect_case(&dr, 1u << 2, 0, 1u << 2);
}
static const char* st_detect_other(void) {        /* unit 2 samples a target that the record does not draw */
    D3D12DrawRecord dr;
    record(&dr, OFFS(1), 0, 0, 0);
    unit(&dr, 2, OFFS(7));
    return detect_case(&dr, 1u << 2, 0, 1u << 2);
}
static const char* st_detect_no_target(void) {    /* the record draws to the back buffer */
    D3D12DrawRecord dr;
    record(&dr, 0, 0, 0, 0);
    unit(&dr, 2, OFFS(7));
    return detect_case(&dr, 1u << 2, 0, 0);
}
static const char* st_detect_switch_off(void) {   /* RSX_RT_FEEDBACK_COPY=0 */
    D3D12DrawRecord dr;
    record(&dr, OFFS(1), 0, 0, 0);
    unit(&dr, 2, OFFS(1));
    return detect_case(&dr, 1u << 2, 0, 0);
}
static const char* st_use_snapshot(void) {
    D3D12DrawRecord dr;
    OffRT* r = &s_d3d.off_rt[2];
    ID3D12Resource* src;
    record(&dr, OFFS(2), 0, 0, 0);
    unit(&dr, 2, OFFS(2));
    s_mask = 1u << 2;
    src = use_run(&dr, 2);
    CHECK(s_fb == 1);
    CHECK(r->snap != NULL && r->snap != r->res);
    CHECK(src == r->snap && s_written == r->snap);
    CHECK(dr.fb_mask == 1u << 2);
    return NULL;
}
static const char* st_use_unsampled(void) {       /* units 2 and 5 are bound to the target; only unit 2 is sampled */
    D3D12DrawRecord dr;
    ID3D12Resource* src;
    record(&dr, OFFS(2), 0, 0, 0);
    unit(&dr, 2, OFFS(2));
    unit(&dr, 5, OFFS(2));
    s_mask = 1u << 2;
    src = use_run(&dr, 5);
    CHECK(src == RES(2) && s_written == RES(2) && s_fb == 1);
    CHECK(dr.fb_mask == 0 && s_d3d.off_rt[2].snap == NULL);
    src = use_run(&dr, 2);
    CHECK(src != NULL && src == s_d3d.off_rt[2].snap && s_d3d.off_rt[2].snap != RES(2));
    CHECK(dr.fb_mask == 1u << 2);
    return NULL;
}
static const char* st_use_other(void) {           /* unit 3 samples a target that the record does not draw */
    D3D12DrawRecord dr;
    record(&dr, OFFS(2), 0, 0, 0);
    unit(&dr, 2, OFFS(2));
    unit(&dr, 3, OFFS(4));
    s_mask = (1u << 2) | (1u << 3);
    CHECK(use_run(&dr, 3) == RES(4));
    CHECK(s_written == RES(4) && s_fb == 1);
    CHECK(dr.fb_mask == 0 && s_d3d.off_rt[4].snap == NULL);
    return NULL;
}
static const char* st_use_failed(void) {          /* the creation of the snapshot fails */
    D3D12DrawRecord dr;
    record(&dr, OFFS(2), 0, 0, 0);
    unit(&dr, 2, OFFS(2));
    s_mask = 1u << 2;
    create_result = E_OUTOFMEMORY;
    CHECK(use_run(&dr, 2) == RES(2));
    CHECK(s_written == RES(2) && s_fb == 1);
    CHECK(dr.fb_mask == 0 && s_d3d.off_rt[2].snap == NULL);
    return NULL;
}
static const char* st_res_created(void) {
    ID3D12Resource* made = off_rt_snapshot_res(2);
    CHECK(made != NULL && made == s_d3d.off_rt[2].snap);
    CHECK(create_calls == 1 && s_d3d.off_rt[2].snap_st == D3D12_RESOURCE_STATE_COPY_DEST);
    CHECK(s_rt_feedback_stat_n == 1 && s_rt_feedback_stat[0].off == OFFS(2));
    CHECK(s_rt_feedback_stat[0].made == 1 && s_rt_feedback_stat[0].copies == 0);
    CHECK(off_rt_snapshot_res(2) == made);        /* the next ask is served from the slot */
    CHECK(create_calls == 1);
    return NULL;
}
static const char* st_res_failed(void) {
    ID3D12Resource* made;
    create_result = E_OUTOFMEMORY;
    CHECK(off_rt_snapshot_res(2) == NULL);
    CHECK(s_d3d.off_rt[2].snap == NULL);          /* the failed call left a pointer behind */
    CHECK((int)s_d3d.off_rt[2].snap_st == 0 && s_rt_feedback_stat_n == 0);
    CHECK(off_rt_snapshot_res(2) == NULL);        /* the next draw asks again */
    CHECK(create_calls == 2);
    create_result = 0;
    made = off_rt_snapshot_res(2);                /* a later success is served */
    CHECK(made != NULL && made == s_d3d.off_rt[2].snap);
    return NULL;
}
static const char* st_failed_capped(void) {
    create_result = E_OUTOFMEMORY;
    for (int i = 0; i < 20; i++) CHECK(off_rt_snapshot_res(2) == NULL);
    CHECK(create_calls == 20);
    return NULL;
}
static const char* st_made_capped(void) {
    for (int k = 0; k < POOL; k++) CHECK(off_rt_snapshot_res(k) != NULL);
    s_d3d.off_rt[0].snap = NULL;                  /* the surface left and came back */
    CHECK(off_rt_snapshot_res(0) != NULL);
    CHECK(create_calls == POOL + 1);
    CHECK(s_rt_feedback_stat_n == POOL && s_rt_feedback_stat[0].made == 2);
    return NULL;
}
static const char* st_take_without(void) {
    off_rt_snapshot_take(3);
    CHECK(copy_calls == 0);
    return NULL;
}
static const char* st_copy_per_target(void) {
    CHECK(off_rt_snapshot_res(0) != NULL && off_rt_snapshot_res(1) != NULL);
    for (int i = 0; i < 3; i++) { off_rt_snapshot_take(0); s_d3d.off_rt[0].gpu_generation++; }
    for (int i = 0; i < 2; i++) { off_rt_snapshot_take(1); s_d3d.off_rt[1].gpu_generation++; }
    CHECK(copy_calls == 5);
    CHECK(s_copy_dst == s_d3d.off_rt[1].snap && s_copy_src == RES(1));
    CHECK(s_copy_src_state == D3D12_RESOURCE_STATE_COPY_SOURCE);
    return NULL;
}
static const char* st_copy_print_rule(void) {
    CHECK(off_rt_snapshot_res(0) != NULL);
    for (int i = 0; i < 196609; i++) { off_rt_snapshot_take(0); s_d3d.off_rt[0].gpu_generation++; }   /* 3 * 65536 + 1 copies */
    CHECK(copy_calls == 196609);
    CHECK(s_d3d.off_rt[0].st == D3D12_RESOURCE_STATE_RENDER_TARGET);   /* the state of the target is restored */
    return NULL;
}
/* One miss: unit 3 samples OffRT slot 2, which is bound as the first MRT target. */
static void miss_setup(D3D12DrawRecord* dr, u32 fb_units, u32 fb_mask) {
    record(dr, OFFS(1), 0, 0, 0);
    unit(dr, 3, OFFS(2));
    dr->fb_units = fb_units;
    dr->fb_mask = fb_mask;
}
static const char* st_miss_no_pipeline(void) {
    D3D12DrawRecord dr;
    int cur_m[3] = {2, -1, -1};
    miss_setup(&dr, 1u << 3, 0);
    replay(&dr, -1, cur_m, NULL, 0);
    return NULL;
}
static const char* st_miss_pipeline(void) {
    D3D12DrawRecord dr;
    int cur_m[3] = {2, -1, -1};
    miss_setup(&dr, 1u << 3, 0);
    replay(&dr, -1, cur_m, (ID3D12PipelineState*)(uintptr_t)1, 1u << 3);
    return NULL;
}
static const char* st_miss_primary(void) {
    D3D12DrawRecord dr;
    int cur_m[3] = {-1, -1, -1};
    record(&dr, OFFS(1), 0, 0, 0);
    unit(&dr, 0, OFFS(1));
    dr.fb_units = 1u << 0;
    replay(&dr, 1, cur_m, NULL, 0);
    return NULL;
}
static const char* st_miss_capped(void) {
    D3D12DrawRecord dr;
    int cur_m[3] = {2, -1, -1};
    record(&dr, OFFS(1), 0, 0, 0);
    for (int u = 0; u < 6; u++) unit(&dr, u, OFFS(2));
    dr.fb_units = 0x3Fu;
    replay(&dr, -1, cur_m, NULL, 0);
    return NULL;
}
static const char* st_miss_below_pipeline(void) { /* the pipeline of the draw does not sample unit 3 */
    D3D12DrawRecord dr;
    int cur_m[3] = {2, -1, -1};
    miss_setup(&dr, 1u << 3, 0);
    replay(&dr, -1, cur_m, (ID3D12PipelineState*)(uintptr_t)1, 1u << 5);
    return NULL;
}
static const char* st_miss_outside_record(void) { /* the program mask of the record has no bit for unit 3 */
    D3D12DrawRecord dr;
    int cur_m[3] = {2, -1, -1};
    miss_setup(&dr, 1u << 5, 0);
    replay(&dr, -1, cur_m, NULL, 0);
    return NULL;
}
static const char* st_miss_with_snapshot(void) {
    D3D12DrawRecord dr;
    int cur_m[3] = {2, -1, -1};
    miss_setup(&dr, 1u << 3, 1u << 3);
    replay(&dr, -1, cur_m, NULL, 0);
    return NULL;
}
static const char* st_miss_other_target(void) {   /* the unit samples a target that is not bound */
    D3D12DrawRecord dr;
    int cur_m[3] = {2, -1, -1};
    record(&dr, OFFS(1), 0, 0, 0);
    unit(&dr, 3, OFFS(5));
    dr.fb_units = 1u << 3;
    replay(&dr, -1, cur_m, NULL, 0);
    return NULL;
}
static const char* st_miss_switch_off(void) {
    D3D12DrawRecord dr;
    int cur_m[3] = {2, -1, -1};
    miss_setup(&dr, 1u << 3, 0);
    replay(&dr, -1, cur_m, NULL, 0);
    return NULL;
}
/* One write of a draw into the target MAP: other bytes in each box, and the record that tells them, or does not. */
static void draw_boxes(const rsx_paint_box* boxes, u32 count, int told) {
    static uint8_t value;
    static D3D12DrawRecord dr;
    OffRT* r = &s_d3d.off_rt[MAP];
    u32 n = 0;
    record(&dr, OFFS(MAP), 0, 0, 0);
    value++;
    for (u32 i = 0; i < count; i++) {
        for (u32 y = boxes[i].y0; y < boxes[i].y1; y++) memset(&s_map[y][boxes[i].x0], value + (int)i, (size_t)(boxes[i].x1 - boxes[i].x0));
        rsx_paint_add(dr.paint, &n, RSX_PAINT_DRAW_BOXES, boxes[i]);
    }
    if (told) dr.paint_known = n + 1u;
    r->gpu_generation++;             /* as cpu_surface_written counts the write */
    off_rt_painted(r, &dr);
}
static int box_draw(u32 x0, u32 y0, u32 x1, u32 y1, int told) {
    const rsx_paint_box b = {(uint16_t)x0, (uint16_t)y0, (uint16_t)x1, (uint16_t)y1};
    draw_boxes(&b, 1, told);
    return 1;
}
static int box_start(void) {         /* a snapshot, and the first copy of it */
    for (int y = 0; y < SIDE; y++) for (int x = 0; x < SIDE; x++) { s_map[y][x] = (uint8_t)(x * 7 + y * 13); s_shot[y][x] = 0xEE; }
    s_d3d.off_rt[MAP].w = s_d3d.off_rt[MAP].h = SIDE;
    s_d3d.off_rt[MAP].gpu_generation = 40;   /* the target had writes before */
    if (!off_rt_snapshot_res(MAP)) return 0;
    off_rt_snapshot_take(MAP);
    return copy_calls == 1 && region_calls == 0;
}
static int box_equal(void) { return !memcmp(s_map, s_shot, sizeof s_map); }
static const char* st_box_marks(void) {           /* two marks far apart, and the next ones */
    CHECK(box_start() && box_equal());
    CHECK(box_draw(10, 20, 30, 50, 1) && box_draw(900, 1000, 910, 1024, 1));
    off_rt_snapshot_take(MAP);
    CHECK(box_equal() && copy_calls == 1 && region_calls == 2 && region_texels == 20 * 30 + 10 * 24);
    CHECK(s_d3d.off_rt[MAP].st == D3D12_RESOURCE_STATE_RENDER_TARGET && s_d3d.off_rt[MAP].snap_st == D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE);
    CHECK(box_draw(500, 500, 504, 501, 1));
    off_rt_snapshot_take(MAP);
    CHECK(box_equal() && copy_calls == 1 && region_calls == 3 && region_texels == 20 * 30 + 10 * 24 + 4);
    CHECK(s_rt_feedback_stat[0].copies == 3 && s_rt_feedback_stat[0].parts == 2 && s_rt_feedback_stat[0].same == 0);
    return NULL;
}
static const char* st_box_same(void) {            /* nobody wrote, or a draw that covers no pixel: no copy, and no barrier */
    CHECK(box_start());
    const u32 barriers = s_rt_barriers;
    off_rt_snapshot_take(MAP);
    draw_boxes(NULL, 0, 1);
    off_rt_snapshot_take(MAP);
    CHECK(box_equal() && copy_calls == 1 && region_calls == 0 && s_rt_feedback_stat[0].same == 2 && s_rt_barriers == barriers);
    CHECK(s_d3d.off_rt[MAP].st == D3D12_RESOURCE_STATE_RENDER_TARGET);
    return NULL;
}
static const char* st_box_untold(void) {          /* a clear, or a draw of another kind, between two marks */
    CHECK(box_start() && box_draw(1, 1, 9, 9, 1) && box_draw(300, 300, 700, 600, 0) && box_draw(20, 1, 29, 9, 1));
    off_rt_snapshot_take(MAP);
    CHECK(box_equal() && copy_calls == 2 && region_calls == 0);
    CHECK(box_draw(20, 1, 29, 9, 1));
    off_rt_snapshot_take(MAP);
    CHECK(box_equal() && copy_calls == 2 && region_calls == 1 && region_texels == 9 * 8);
    CHECK(box_draw(20, 1, 29, 9, 1));
    s_d3d.off_rt[MAP].gpu_generation++;           /* a write without a record of its own: a second colour target */
    off_rt_snapshot_take(MAP);
    CHECK(copy_calls == 3 && region_calls == 1);
    return NULL;
}
static const char* st_box_new_snapshot(void) {    /* the target went away: off_rt_drop. The new snapshot can have the old address */
    CHECK(box_start() && box_draw(1, 1, 9, 9, 1));
    s_d3d.off_rt[MAP].snap = NULL;
    s_d3d.off_rt[MAP].snap_of = NULL;
    memset(s_shot, 0xEE, sizeof s_shot);
    CHECK(off_rt_snapshot_res(MAP) != NULL);
    off_rt_snapshot_take(MAP);
    CHECK(box_equal() && copy_calls == 2 && region_calls == 0);
    return NULL;
}
static const char* st_box_off(void) {             /* RSX_RT_FEEDBACK_BOXES=0, and a debug switch that no record tells of */
    CHECK(box_start() && box_draw(1, 1, 9, 9, 1));
    off_rt_snapshot_take(MAP);
    off_rt_snapshot_take(MAP);
    CHECK(box_equal() && copy_calls == 3 && region_calls == 0);
    return NULL;
}
static u32 box_random(u32 limit) {
    static u32 seed = 12345u;
    seed = seed * 1664525u + 1013904223u;
    return (seed >> 8) % limit;
}
static const char* st_box_many(void) {            /* more marks than places in the lists, with all kinds of writes */
    int whole = 0, takes = 0;
    CHECK(box_start());
    for (int i = 0; i < 6000; i++) {
        rsx_paint_box b[9];
        u32 n = 0;
        const u32 want = box_random(10);
        while (n < want) {
            const u32 x = box_random(SIDE), y = box_random(SIDE);
            const u32 w = 1 + box_random(box_random(8) ? 20 : 300), h = 1 + box_random(box_random(8) ? 20 : 300);
            const rsx_paint_box m = {(uint16_t)x, (uint16_t)y, (uint16_t)(x + w > SIDE ? SIDE : x + w), (uint16_t)(y + h > SIDE ? SIDE : y + h)};
            b[n++] = m;
        }
        draw_boxes(b, n, box_random(50) != 0);
        if (box_random(3)) {
            const int before = copy_calls;
            off_rt_snapshot_take(MAP);
            takes++; whole += copy_calls != before;
            if (!box_equal()) return "the snapshot is the target after each copy";
        }
        CHECK(s_d3d.off_rt[MAP].paint_n <= RSX_PAINT_TARGET_BOXES);
    }
    CHECK(whole > 20 && whole < takes / 10 && region_calls < 6 * takes && region_texels < (u64)takes * SIDE * SIDE / 30);
    return NULL;
}
/* Records through the calls of the replay loop. The GPU runs a draw behind them: then the snapshot has to be the target. */
static void fill_box(rsx_paint_box b, uint8_t value) { for (u32 y = b.y0; y < b.y1; y++) memset(&s_map[y][b.x0], value, (size_t)(b.x1 - b.x0)); }
static rsx_paint_box random_box(void) {
    const u32 x = box_random(SIDE - 40), y = box_random(SIDE - 40);
    const rsx_paint_box b = {(uint16_t)x, (uint16_t)y, (uint16_t)(x + 1 + box_random(40)), (uint16_t)(y + 1 + box_random(40))};
    return b;
}
static const char* st_box_loop(void) {
    static const int none[3] = {-1, -1, -1}, second[3] = {MAP, -1, -1};
    ID3D12PipelineState* const own = (ID3D12PipelineState*)(uintptr_t)0x30000u, *const last_resort = (ID3D12PipelineState*)(uintptr_t)0x30100u;
    D3D12DrawRecord dr;
    int untold = 1, whole = 0, parts = 0;            /* the first copy is a whole one */
    CHECK(box_start());
    copy_calls = region_calls = 0;
    s_d3d.off_rt[MAP].snap_of = NULL;
    for (int i = 0; i < 4000; i++) {
        const u32 kind = box_random(40);
        const uint8_t value = (uint8_t)(i * 31 + 7);
        rsx_paint_box b = random_box();
        const int before = copy_calls;
        if (kind == 0) {                             /* a clear */
            replay_clear(MAP, none);
            memset(s_map, value, sizeof s_map);
            untold = 1;
            continue;
        }
        if (kind == 1) {                             /* another target, and the map as the second one */
            record(&dr, OFFS(2), OFFS(MAP), 0, 0);
            dr.paint[0] = random_box(); dr.paint_known = 2u;
            replay_draw(&dr, 2, second, own, own, 0);
            fill_box(b, value);
            untold = 1;
            continue;
        }
        record(&dr, OFFS(MAP), 0, 0, 0);
        unit(&dr, 0, OFFS(MAP));
        dr.fb_units = dr.fb_mask = 1u;
        dr.paint[0] = b; dr.paint_known = 2u;
        if (kind == 2) {                             /* a pipeline of last resort: the vertices are somewhere else */
            b = random_box();
            replay_draw(&dr, MAP, none, NULL, last_resort, 0);
        } else {
            if (kind == 3) { dr.rt_w = dr.rt_h = SIDE * 2u; b = random_box(); }   /* recorded for another size of the map */
            if (kind == 4) dr.paint_known = 0;       /* the painter did not know the draw */
            if (kind == 5) { static const u32 grids[3] = {3u, 4u, 9u}; dr.rt_fmt = 8u | grids[i % 3] << 12; b = random_box(); }   /* two samples, four, and no known grid */
            replay_draw(&dr, MAP, none, own, own, 1u);
        }
        if (!box_equal()) return "the snapshot is the target at each draw";
        CHECK((copy_calls != before) == untold);     /* a whole copy when it has to be, and only then */
        whole += untold; parts += !untold;
        untold = kind >= 2 && kind <= 5;
        fill_box(b, value);
        CHECK(s_real[MAP] == D3D12_RESOURCE_STATE_RENDER_TARGET && s_real_snap[MAP] == D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE);
    }
    CHECK(whole > 200 && parts > 2000);
    return NULL;
}
/* rsx_paint_add keeps each pixel and stays short. rsx_paint_box_of takes a pixel more on each side. */
static const char* st_box_list(void) {
    rsx_paint_box list[8];           /* more than the list may use */
    u32 n = 0;
    const rsx_paint_box a = {10, 10, 20, 20}, close = {22, 10, 30, 20}, far = {900, 900, 1000, 1000}, near_far = {0, 980, 10, 1020}, none = {5, 5, 5, 9}, flat = {5, 9, 9, 9};
    rsx_paint_add(list, &n, 3, none); rsx_paint_add(list, &n, 3, flat); CHECK(n == 0);
    rsx_paint_add(list, &n, 3, a); rsx_paint_add(list, &n, 3, close);
    CHECK(n == 1 && list[0].x0 == 10 && list[0].x1 == 30 && list[0].y0 == 10 && list[0].y1 == 20);
    rsx_paint_add(list, &n, 3, far); rsx_paint_add(list, &n, 3, near_far); CHECK(n == 3);
    const rsx_paint_box more = {890, 700, 895, 705};
    rsx_paint_add(list, &n, 3, more);
    CHECK(n == 3 && list[1].x0 == 890 && list[1].y0 == 700 && list[1].x1 == 1000 && list[1].y1 == 1000);
    CHECK(list[0].x1 == 30 && list[2].x1 == 10 && rsx_paint_area(list[1]) == 110 * 300);
    rsx_paint_box b = rsx_paint_box_of(10.25, 20.0, 30.0, 40.75, 100, 100);
    CHECK(b.x0 == 9 && b.y0 == 19 && b.x1 == 31 && b.y1 == 42);
    b = rsx_paint_box_of(-5.0, 0.5, 99.5, 200.0, 100, 90);
    CHECK(b.x0 == 0 && b.y0 == 0 && b.x1 == 100 && b.y1 == 90);
    b = rsx_paint_box_of(-9.0, 3.0, -2.0, 5.0, 100, 100); CHECK(b.x0 >= b.x1);
    b = rsx_paint_box_of(3.0, 120.0, 5.0, 130.0, 100, 100); CHECK(b.y0 >= b.y1);
    b = rsx_paint_box_of(4095.0, 4095.5, 4096.0, 4096.0, 4096, 4096); CHECK(b.x0 == 4094 && b.y0 == 4094 && b.x1 == 4096 && b.y1 == 4096);
    return NULL;
}
static const struct { const char* name; const char* (*run)(void); } STATES[] = {
    {"box: marks far apart", st_box_marks},
    {"box: no write", st_box_same},
    {"box: a write that does not tell", st_box_untold},
    {"box: a new snapshot", st_box_new_snapshot},
    {"box: with the switch off", st_box_off},
    {"box: with a debug switch", st_box_off},
    {"box: the replay loop", st_box_loop},
    {"box: many marks", st_box_many},
    {"box: the list", st_box_list},
    {"switch on by default", st_switch_on},
    {"switch 0 off", st_switch_0},
    {"switch 1 on", st_switch_1},
    {"rt_off is a draw target", st_target_rt_off},
    {"MRT entries are draw targets", st_target_mrt},
    {"no draw target", st_target_none},
    {"detect own target", st_detect_own},
    {"detect MRT target", st_detect_mrt},
    {"detect unit 15", st_detect_unit15},
    {"detect late unit", st_detect_late},
    {"detect unsampled unit", st_detect_unsampled},
    {"detect unset unit", st_detect_unset},
    {"detect other texture", st_detect_other},
    {"detect no draw target", st_detect_no_target},
    {"detect with the switch off", st_detect_switch_off},
    {"use snapshot", st_use_snapshot},
    {"use unsampled unit keeps direct binding", st_use_unsampled},
    {"use other target keeps direct binding", st_use_other},
    {"use after failed creation keeps direct binding", st_use_failed},
    {"snapshot created", st_res_created},
    {"snapshot creation failed", st_res_failed},
    {"failure log capped at eight", st_failed_capped},
    {"snapshot log capped at eight", st_made_capped},
    {"take without a snapshot", st_take_without},
    {"copy count per target", st_copy_per_target},
    {"copy count print rule", st_copy_print_rule},
    {"miss reported without a pipeline", st_miss_no_pipeline},
    {"miss reported with a sampling pipeline", st_miss_pipeline},
    {"miss reported on the primary target", st_miss_primary},
    {"miss report capped at four", st_miss_capped},
    {"miss silent below the pipeline mask", st_miss_below_pipeline},
    {"miss silent outside the record mask", st_miss_outside_record},
    {"miss silent with a snapshot", st_miss_with_snapshot},
    {"miss silent for another target", st_miss_other_target},
    {"miss silent with the switch off", st_miss_switch_off},
};
int main(int argc, char** argv) {
    const size_t n = sizeof STATES / sizeof *STATES;
    if (argc == 2 && !strcmp(argv[1], "--list")) {
        for (size_t i = 0; i < n; i++) puts(STATES[i].name);
        return 0;
    }
    if (argc != 2) {
        fprintf(stderr, "usage: %s STATE\n", argv[0]);
        return 2;
    }
    for (size_t i = 0; i < n; i++)
        if (!strcmp(argv[1], STATES[i].name)) {
            const char* failed;
            reset();
            failed = STATES[i].run();
            if (failed) {
                fprintf(stderr, "FAIL %s: %s\n", STATES[i].name, failed);
                return 1;
            }
            printf("ok %s\n", STATES[i].name);
            return 0;
        }
    fprintf(stderr, "FAIL unknown state %s\n", argv[1]);
    return 2;
}
'''


def off(k):
    """The raw RSX offset of pool slot k, as the log lines print it."""
    return f'0x{0x1000 * (k + 1):08X}'


def log(**want):
    """Counts of the `[RTFB]` line kinds in stderr: unit, target, made, failed. A kind that
    is not named must not appear. `exact` holds (line, count) pairs of exact lines."""
    needles = {'unit': '[RTFB] unit ', 'target': '[RTFB] target ', 'made': '[RTFB] snapshot for RT',
               'failed': '[RTFB] snapshot creation failed'}
    def check(err):
        for kind, needle in needles.items():
            got, wanted = err.count(needle), want.get(kind, 0)
            if got != wanted:
                return f'"{needle}" lines: {got}, wanted {wanted}'
        for line, count in want.get('exact', ()):
            if err.count(line) != count:
                return f'"{line}" lines: {err.count(line)}, wanted {count}'
        return None
    return check


def copies(*rows, **counts):
    """The `[RTFB] target` lines hold these (offset, made, copies) rows, in this order."""
    inner, pattern = log(target=len(rows), **counts), re.compile(r'\[RTFB\] target (0x[0-9A-F]+) \d+x\d+ made=(\d+) copies=(\d+)')
    def check(err):
        bad = inner(err)
        if bad:
            return bad
        got = [(o, int(m), int(c)) for o, m, c in pattern.findall(err)]
        if got != list(rows):
            first = next((i for i, (a, b) in enumerate(zip(got, rows)) if a != b), min(len(got), len(rows)))
            return f'{len(got)} target rows, wanted {len(rows)}; first difference at row {first}: {got[first:first + 1]}'
        return None
    return check


def report(unit, rt):
    """The exact miss line of a unit that samples OffRT slot rt while slot 1 is the target."""
    return f'[RTFB] unit {unit} samples bound RT {rt} without a snapshot (raw {off(2)}, rt_off {off(1)})'


PRINTED = [1 << p for p in range(17)] + [131072, 196608]   # a power of two to 65536, then each 65536th copy
FAILED_LINE = f'[RTFB] snapshot creation failed for RT 2 ({off(2)} 960x180, hr '
MADE_LINE = f'[RTFB] snapshot for RT 2 ({off(2)} 960x180)'
# name: (RSX_RT_FEEDBACK_COPY, None = unset; what stderr must hold)
STATES = {
    'box: marks far apart': (None, copies((off(5), 1, 1), (off(5), 1, 2), made=1)),
    'box: no write': (None, copies((off(5), 1, 1), made=1)),
    'box: a write that does not tell': (None, copies((off(5), 1, 1), (off(5), 1, 2), (off(5), 1, 4), made=1)),
    'box: a new snapshot': (None, copies((off(5), 1, 1), (off(5), 2, 2), made=2)),
    'box: with the switch off': (None, copies((off(5), 1, 1), (off(5), 1, 2), made=1)),
    'box: with a debug switch': (None, copies((off(5), 1, 1), (off(5), 1, 2), made=1)),
    'box: the replay loop': (None, copies(*[(off(5), 1, 1 << p) for p in range(12)], made=1)),
    'box: many marks': (None, copies(*[(off(5), 1, 1 << p) for p in range(12)], made=1)),
    'box: the list': (None, log()),
    'switch on by default': (None, log()),
    'switch 0 off': ('0', log()),
    'switch 1 on': ('1', log()),
    'rt_off is a draw target': (None, log()),
    'MRT entries are draw targets': (None, log()),
    'no draw target': (None, log()),
    'detect own target': (None, log()),
    'detect MRT target': (None, log()),
    'detect unit 15': (None, log()),
    'detect late unit': (None, log()),
    'detect unsampled unit': (None, log()),
    'detect unset unit': (None, log()),
    'detect other texture': (None, log()),
    'detect no draw target': (None, log()),
    'detect with the switch off': ('0', log()),
    'use snapshot': (None, log(made=1, exact=[(MADE_LINE, 1)])),
    'use unsampled unit keeps direct binding': (None, log(made=1)),
    'use other target keeps direct binding': (None, log()),
    'use after failed creation keeps direct binding': (None, log(failed=1, exact=[(FAILED_LINE, 1)])),
    'snapshot created': (None, log(made=1, exact=[(MADE_LINE, 1)])),
    'snapshot creation failed': (None, log(failed=2, made=1, exact=[(FAILED_LINE, 2)])),
    'failure log capped at eight': (None, log(failed=8)),
    'snapshot log capped at eight': (None, log(made=8)),
    'take without a snapshot': (None, log()),
    'copy count per target': (None, copies((off(0), 1, 1), (off(0), 1, 2), (off(1), 1, 1), (off(1), 1, 2), made=2)),
    'copy count print rule': (None, copies(*[(off(0), 1, n) for n in PRINTED], made=1)),
    'miss reported without a pipeline': (None, log(unit=1, exact=[(report(3, 2), 1)])),
    'miss reported with a sampling pipeline': (None, log(unit=1, exact=[(report(3, 2), 1)])),
    'miss reported on the primary target': (
        None, log(unit=1, exact=[(f'[RTFB] unit 0 samples bound RT 1 without a snapshot (raw {off(1)}, rt_off {off(1)})', 1)])),
    'miss report capped at four': (None, log(unit=4, exact=[(report(0, 2), 1), (report(3, 2), 1)])),
    'miss silent below the pipeline mask': (None, log()),
    'miss silent outside the record mask': (None, log()),
    'miss silent with a snapshot': (None, log()),
    'miss silent for another target': (None, log()),
    'miss silent with the switch off': ('0', log()),
}
CLEAR_COUNT = '                    cpu_surface_written(cur_rt,cur_m);\n'
DRAW_COUNT = '                cpu_surface_written(cur_rt,cur_m);\n'
DRAW_TELL = '                if (cur_rt >= 0 && next_pso == dpso) off_rt_painted(&s_d3d.off_rt[cur_rt], dr);\n'
BACK_TO_SHADER = ('    s_d3d.cmd_list->lpVtbl->ResourceBarrier(s_d3d.cmd_list, 1, &b);\n'
                  '    r->snap_st = D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE;\n')
# (name, production text, mutant text, the state that exposes it)
MUTANTS = (
    ('a write that does not tell is forgotten', 'if (!dr->paint_known || r->paint_writes', 'if (r->paint_writes', 'box: a write that does not tell'),
    ('boxes after a write that does not tell', ' || r->paint_writes + 1u != r->gpu_generation) return;', ') return;', 'box: a write that does not tell'),
    ('only the first box of a draw', 'i + 1u < dr->paint_known; i++', 'i + 1u < dr->paint_known && !i; i++', 'box: many marks'),
    ('a new snapshot gets a part', 'r->snap_of == r->snap && ', '', 'box: a new snapshot'),
    ('a write without a record is not seen', ' && r->paint_writes == r->gpu_generation;', ';', 'box: a write that does not tell'),
    ('the boxes stay for the next copy', '    r->paint_n = 0;\n', '', 'box: marks far apart'),
    ('the whole target each time', 'const int part = rt_feedback_boxes_on() && ', 'const int part = rt_feedback_boxes_on() < 0 && ', 'box: marks far apart'),
    ('the switch is not read', 'const int part = rt_feedback_boxes_on() && ', 'const int part = rt_feedback_boxes_on() >= 0 && ', 'box: with the switch off'),
    ('a copy without a write', '    if (part && !boxes) { st->same++; return; }', '    if (0) { st->same++; return; }', 'box: no write'),
    ('the pixels in the corner of the snapshot', '&to, p.x0, p.y0, 0, &from, &box);', '&to, 0, 0, 0, &from, &box);', 'box: marks far apart'),
    ('default off', '"RSX_RT_FEEDBACK_COPY"); on = !(e && e[0] == \'0\');', '"RSX_RT_FEEDBACK_COPY"); on = (e && e[0] != \'0\');', 'switch on by default'),
    ('boxes off by default', 'int value = !(e && e[0] == \'0\');', 'int value = e && e[0] != \'0\';', 'box: marks far apart'),
    ('boxes with a debug switch', '            if (getenv(untold[i])) value = 0;\n', '            (void)untold[i];\n', 'box: with a debug switch'),
    ('boxes of a record of another size', '    if (dr->rt_w != r->w || dr->rt_h != r->h) return;\n', '', 'box: the replay loop'),
    ('boxes of a target with a sample grid', ' || sx != 1u || sy != 1u) return;', ') return;', 'box: the replay loop'),
    ('a grid in the lines only', ' || sx != 1u || sy != 1u) return;', ' || sy != 1u) return;', 'box: the replay loop'),
    ('boxes of an unknown sample grid', '    if (!rsx_surface_sample_grid(dr->rt_fmt, &sx, &sy) || sx != 1u || sy != 1u) return;\n', '    if (rsx_surface_sample_grid(dr->rt_fmt, &sx, &sy) && (sx != 1u || sy != 1u)) return;\n', 'box: the replay loop'),
    ('boxes of a pipeline of last resort', 'if (cur_rt >= 0 && next_pso == dpso) off_rt_painted(', 'if (cur_rt >= 0) off_rt_painted(', 'box: the replay loop'),
    ('a draw is not counted', DRAW_COUNT + DRAW_TELL, DRAW_TELL, 'box: the replay loop'),
    ('the boxes come before the count', DRAW_COUNT + DRAW_TELL, DRAW_TELL + DRAW_COUNT, 'box: the replay loop'),
    ('the boxes are not told', DRAW_COUNT + DRAW_TELL, DRAW_COUNT, 'box: the replay loop'),
    ('a draw counts before its copy too', FB_NOW, DRAW_COUNT + FB_NOW, 'box: the replay loop'),
    ('a clear is not counted', CLEAR_COUNT, '', 'box: the replay loop'),
    ('no copy for the draw', '                        off_rt_snapshot_take(rt);\n', '', 'box: the replay loop'),
    ('the target is not made ready for a part', '    off_rt_transition(slot, D3D12_RESOURCE_STATE_COPY_SOURCE);\n',
     '    if (part) r->st = D3D12_RESOURCE_STATE_COPY_SOURCE; else off_rt_transition(slot, D3D12_RESOURCE_STATE_COPY_SOURCE);\n', 'box: marks far apart'),
    ('the snapshot is not made ready for a part', 'if (r->snap_st != D3D12_RESOURCE_STATE_COPY_DEST) {',
     'if (!part && r->snap_st != D3D12_RESOURCE_STATE_COPY_DEST) {', 'box: marks far apart'),
    ('the snapshot stays the end of a copy after a part', BACK_TO_SHADER, BACK_TO_SHADER.replace('s_d3d.cmd', 'if (!part) s_d3d.cmd', 1),
     'box: marks far apart'),
    ('is-draw-target without the MRT entries',
     '    for (int m = 0; m < 3; m++)\n        if (dr->rt_mrt[m] && off_rt_find(dr->rt_mrt[m]) == slot) return 1;\n',
     '', 'MRT entries are draw targets'),
    ('failed creation returns a resource', '        r->snap = NULL;\n', '        return r->snap;\n',
     'snapshot creation failed'),
    ('copy count print rule off by one', '!(st->copies & 65535)', '!((st->copies - 1) & 65535)',
     'copy count print rule'),
    ('detection without the program mask', '(_fb_units & (1u << _u)) && dr->tex[_u].set', 'dr->tex[_u].set',
     'detect unsampled unit'),
    ('unit use without the program mask',
     'if (_fb && (_fb_units & (1u << _u)) && off_rt_is_draw_target(dr, rt)) {', 'if (_fb && off_rt_is_draw_target(dr, rt)) {',
     'use unsampled unit keeps direct binding'),
    ('unit use without the draw-target test', ' && off_rt_is_draw_target(dr, rt)) {', ') {',
     'use other target keeps direct binding'),
    ('miss check without the program mask', '(dr->fb_units & (1u << _u)) && ', '', 'miss silent outside the record mask'),
    ('miss check without the pipeline mask', '(!dpso || (dsampler_mask & (1u << _u))) &&', '1 &&',
     'miss silent below the pipeline mask'),
)
# The same for rsx_paint_boxes.h.
HEADER_MUTANTS = (
    ('a join without an edge', 'a.x1 > b.x1 ? a.x1 : b.x1', 'a.x1', 'box: many marks'),
    ('a list without an end', '*count >= room || ', '*count >= 2u * room || ', 'box: the list'),
    ('any box takes the new one', 'least = more; best = i;', 'least = more;', 'box: the list'),
    ('each mark in a box of its own', ' || least <= rsx_paint_area(b) + RSX_PAINT_SPARE)', ')', 'box: the list'),
    ('an edge inside a pixel', '(double)(uint32_t)bottom < bottom ? (uint32_t)bottom + 1u : (uint32_t)bottom', '(uint32_t)bottom', 'box: the list'),
    ('no pixel more on each side', '    left -= 1.0; top -= 1.0; right += 1.0; bottom += 1.0;\n', '', 'box: the list'),
    ('a box outside of the target', '    if (right > (double)w) right = (double)w;\n', '    if (right > 2.0 * w) right = 2.0 * w;\n', 'box: the list'),
)


def block(text, first, last):
    """The production text from a unique anchor up to and including the next anchor."""
    assert text.count(first) == 1, first
    start = text.index(first)
    return text[start:text.index(last, start) + len(last)]


def decl(text, needle):
    """The one line of the record that declares the field, without its comment."""
    found = [line for line in text.splitlines() if needle in line]
    assert len(found) == 1, needle
    return found[0][:found[0].index(';') + 1]


def counts(text):
    """The statements of the replay loop that count a write or tell its boxes, with their places."""
    return [(match.start(), match.group()) for match in re.finditer(r'^ *(?:if \([^\n]*\) )?(?:%s)[^\n]*;\n' % '|'.join(map(re.escape, COUNTS)), text, re.M)]


def loop_parts(source, frame):
    """What the replay loop does for the snapshots: in its clear branch, and with a draw. In the order of the loop."""
    loop = source[source.index('if (!dr->is_vp) continue;\n                native_depth_keep_settle(dr);', frame):source.index('native_depth_begin(dr, next_pso);', frame)]
    clear = function(loop, CLEAR_IF)
    draw = loop[loop.index(clear) + len(clear):]
    take_at = draw.index(FB_NOW)
    take = draw[take_at:draw.index('if (_fb_now) {', take_at)] + function(draw[take_at:], 'if (_fb_now) {') + '\n'
    # A call in the lines before the clear branch or in the block of the copy would need a part of its own.
    assert not counts(loop[:loop.index(clear)]) and not counts(take)
    return (''.join(text for _, text in counts(clear)), ''.join(text for _, text in sorted([(take_at, take), *counts(draw)])))


def parts(source):
    """The production text of the decisions and of the data they read, in file order."""
    frame = source.index('static void render_frame(void)\n{')
    detect_at, use_at, miss_at = source.index(DETECT), source.index(USE), source.index('static int _miss = 0;')
    assert all(source.count(anchor) == 1 for anchor in (DETECT, 'static int _miss = 0;', DETECT_IF, MISS_IF))
    assert frame < detect_at < use_at < miss_at < source.index('off_rt_snapshot_take(rt);')
    assert source.index(HELPERS) < source.index('static int off_rt_is_draw_target(') < source.index('static ID3D12Resource* off_rt_snapshot_res(') < source.index(TAKE)
    record = source[source.rindex('typedef struct {', 0, source.index(RECORD_END)):source.index(RECORD_END)]
    tex = record[record.index('    struct {'):record.index('} tex[16];')]
    miss = function(source[source.rindex(MISS_IF, 0, miss_at):], MISS_IF)
    return (
        block(source, 'typedef struct {\n    ID3D12Resource*       res;', '} OffRT;'),
        '\n'.join(decl(tex, field) for field in TEX_FIELDS),
        '\n'.join(decl(record, field) for field in FIELDS),
        source[source.index('static u32 s_rt_barriers;\n'):source.index(TRANSITION) + len(function(source, TRANSITION))],
        source[source.index(HELPERS):source.index(TAKE) + len(function(source, TAKE))],
        source[detect_at:source.index(DETECT_IF) + len(function(source, DETECT_IF))],
        block(source, USE, USE_END),
        miss,
        *loop_parts(source, frame),
    )


def failure(name, result, check):
    """Why the run of one state is not as authored; None when it is."""
    if result.returncode != 0 or result.stdout.strip() != f'ok {name}':
        return f'exit {result.returncode}: {" ".join((result.stdout + result.stderr).split())}'
    return check(result.stderr)


def main():
    source = (VIDEO / 'rsx_d3d12_backend.c').read_text(encoding='utf-8')
    texts = parts(source)
    # A target that goes, and a count of the writes that starts anew, end the chain of the boxes.
    surface = (VIDEO / 'rsx_cpu_surface.inc').read_text(encoding='utf-8')
    for text, signature in ((source, 'static void off_rt_drop(int slot)\n'), (surface, 'static void cpu_surface_retire(OffRT *r)')):
        assert re.search(r'r->snap_of ?= ?NULL;', function(text, signature)), signature
    # Each name in the list of the debug switches is one that the backend reads.
    listed = re.findall(r'"(\w+)"', block(source, 'static const char* const untold[] = {', '};'))
    assert listed == list(UNTOLD), listed
    for name in UNTOLD:
        assert re.search(r'(?:getenv|rsx_env_once)\("%s"\)' % name, source), name
    with tempfile.TemporaryDirectory(prefix='rt-feedback-') as directory:
        out = Path(directory)
        exe = out / 'check.exe'
        def build(name, unit_texts):
            text = FIXTURE
            for placeholder, body in zip(PARTS, unit_texts):
                text = text.replace(f'@{placeholder}@', body)
            assert re.search(r'@[A-Z]+@', text) is None
            unit = out / (name + '.c')
            unit.write_text(text, encoding='utf-8')
            compile_c(unit, exe, out)
        def run(state, environment):
            env = os.environ.copy()
            for name in ('RSX_RT_FEEDBACK_COPY', 'RSX_RT_FEEDBACK_BOXES', *UNTOLD):
                env.pop(name, None)
            env.update(SWITCHED.get(state, {}))
            if environment is not None:
                env['RSX_RT_FEEDBACK_COPY'] = environment
            return subprocess.run([str(exe), state], capture_output=True, text=True, timeout=30, env=env)
        for name in ('rsx_paint_boxes.h', 'rsx_surface_samples.h'):
            shutil.copy(VIDEO / name, out / name)
        build('production', texts)
        listed = subprocess.run([str(exe), '--list'], capture_output=True, text=True, timeout=30).stdout.splitlines()
        if listed != list(STATES):
            raise RuntimeError(f'the fixture states {listed} are not the authored states {list(STATES)}')
        for name, (environment, check) in STATES.items():
            why = failure(name, run(name, environment), check)
            if why:
                raise RuntimeError(f'{name}: {why}')
            print(f'ok {name}')
        for i, (name, old, new, state) in enumerate(MUTANTS):
            joined = SEP.join(texts)
            assert joined.count(old) == 1, name
            build(f'mutant{i}', joined.replace(old, new).split(SEP))
            why = failure(state, run(state, STATES[state][0]), STATES[state][1])
            if why is None:
                raise RuntimeError(f'{name} mutant was not exposed by "{state}"')
            print(f'exposed: {name} ({why})')
        header = (VIDEO / 'rsx_paint_boxes.h').read_text(encoding='utf-8')
        for i, (name, old, new, state) in enumerate(HEADER_MUTANTS):
            assert header.count(old) == 1, name
            (out / 'rsx_paint_boxes.h').write_text(header.replace(old, new), encoding='utf-8')
            build(f'header{i}', texts)
            why = failure(state, run(state, STATES[state][0]), STATES[state][1])
            if why is None:
                raise RuntimeError(f'{name} mutant was not exposed by "{state}"')
            print(f'exposed: {name} ({why})')
    print(f'PASS: render-target feedback snapshot decisions hold in {len(STATES)} states; {len(MUTANTS) + len(HEADER_MUTANTS)} mutants exposed')


if __name__ == '__main__':
    main()
