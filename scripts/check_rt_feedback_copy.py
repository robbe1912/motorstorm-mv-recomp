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
FIELDS = ('int tex_rt[16];', 'u32 tex_rt_mask;', 'u32 fb_mask;', 'u32 fb_units;', 'u32 rt_off;', 'u32 rt_mrt[3];',
          'u32 tex_set_mask;')
ARMS = (0, 1)   # RSX_RECORD_MASKS: the old loops, then the masks of the record
DETECT = 'int _fb = 0;\n        unsigned _fb_units = 0;'
DETECT_IF = 'if (rt_feedback_copy_on() && (dr->rt_off'
USE = 'ID3D12Resource* _src = s_d3d.off_rt[rt].res;'
USE_END = 'D3D12_DEFAULT_SHADER_4_COMPONENT_MAPPING);'
MISS_IF = 'if (rt_feedback_copy_on()) {'
PARTS = ('OFFRT', 'TEX', 'RECORD', 'HELPERS', 'DETECT', 'USE', 'MISS')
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
#include "rsx_record_masks.h"   /* the production header; the runner copies it next to the unit */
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
} CmdVtbl;
typedef struct { const CmdVtbl* lpVtbl; } Cmd;
static struct { Dev* device; Cmd* cmd_list; OffRT off_rt[POOL]; } s_d3d;
/* The bit index of the lowest set bit, in the form of the backend (rsx_ctz32). */
static unsigned rsx_ctz32(u32 x) { unsigned i = 0; while (!(x & 1u)) { x >>= 1; ++i; } return i; }
static HRESULT create_result;       /* HRESULT of every CreateCommittedResource */
static int create_calls, copy_calls;
static unsigned s_mask;             /* units the program of the record samples */
static ID3D12Resource* s_written;   /* resource of the last srv_write */
static ID3D12Resource *s_copy_dst, *s_copy_src;
static D3D12_RESOURCE_STATES s_copy_src_state;   /* tracked state of the copied target */
static HRESULT stub_create(void* self, const void* props, D3D12_HEAP_FLAGS flags, const void* desc,
                           D3D12_RESOURCE_STATES state, const void* layout, const void* iid, void** out) {
    (void)self; (void)props; (void)flags; (void)desc; (void)state; (void)layout; (void)iid;
    create_calls++;
    *out = (ID3D12Resource*)(uintptr_t)0x20000u;   /* a failed call leaves a pointer behind too */
    return create_result;
}
static void stub_barrier(void* self, UINT count, const D3D12_RESOURCE_BARRIER* barriers) {
    (void)self; (void)count; (void)barriers;
}
static void stub_copy(void* self, ID3D12Resource* dst, ID3D12Resource* src) {
    (void)self;
    copy_calls++;
    s_copy_dst = dst;
    s_copy_src = src;
    s_copy_src_state = (D3D12_RESOURCE_STATES)0;
    for (int k = 0; k < POOL; k++)
        if (s_d3d.off_rt[k].res == src) s_copy_src_state = s_d3d.off_rt[k].st;
}
static const DevVtbl s_dev_vtbl = { stub_create };
static const CmdVtbl s_cmd_vtbl = { stub_barrier, stub_copy };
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
static void off_rt_transition(int slot, D3D12_RESOURCE_STATES to) {
    s_d3d.off_rt[slot].st = to;      /* the production helper ends with the tracked state */
}
static void srv_write(u32 heap_slot, ID3D12Resource* res, DXGI_FORMAT fmt, UINT mapping) {
    (void)heap_slot; (void)fmt; (void)mapping;
    s_written = res;
}
@HELPERS@
/* The detection block of the pre-pass, where the record loop holds it. */
static void detect(D3D12DrawRecord* dr, int* fb, unsigned* fb_units) {
    const int _repeat = 0;   /* RSX_DRAW_REPEAT=0 */
@DETECT@
    *fb = _fb;
    *fb_units = _fb_units;
}
static int s_fb;
static void fixture_target_slots(const D3D12DrawRecord* dr, int targets[4]) {
    targets[0] = off_rt_find(dr->rt_off);
    for (int i = 0; i < 3; i++) targets[i + 1] = off_rt_find(dr->rt_mrt[i]);
}
/* The per-unit block of the pre-pass, for one unit that resolves to OffRT slot rt. */
static ID3D12Resource* use_run(D3D12DrawRecord* dr, int u) {
    const int _u = u, rt = dr->tex_rt[u], _d = 0;
    int s_batch_color_slots[1][4];
    fixture_target_slots(dr, s_batch_color_slots[0]);
    const u32 wslot = 64;
    int _fb;
    unsigned _fb_units;
    detect(dr, &_fb, &_fb_units);
    s_fb = _fb;
@USE@
    (void)rt; (void)_u; (void)_d; (void)wslot; (void)_fb; (void)_fb_units;
    return _src;
}
/* The miss check of the replay loop, for the targets that are bound. */
static void replay(const D3D12DrawRecord* dr, int cur_rt, const int cur_m[3], ID3D12PipelineState* dpso,
                   u32 dsampler_mask) {
@MISS@
    (void)dr; (void)cur_rt; (void)cur_m; (void)dpso; (void)dsampler_mask;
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
        r->st = D3D12_RESOURCE_STATE_RENDER_TARGET;
    }
    create_result = 0;
    create_calls = copy_calls = 0;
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
}
static void unit(D3D12DrawRecord* dr, int u, u32 raw) {
    dr->tex[u].raw = raw;
    rsx_record_flag_write(&dr->tex[u].set, &dr->tex_set_mask, (unsigned)u, 1);   /* the writers keep the masks */
    rsx_record_rt_write(&dr->tex_rt[u], &dr->tex_rt_mask, (unsigned)u, off_rt_find(raw));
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
    const int targets[4] = {2, -1, -1, -1};
    CHECK(off_rt_is_draw_target(targets, 2) == 1);
    CHECK(off_rt_is_draw_target(targets, 3) == 0);
    return NULL;
}
static const char* st_target_mrt(void) {
    const int dense[4] = {1, 2, 3, 4};
    const int sparse[4] = {-1, 0, -1, 5};
    CHECK(off_rt_is_draw_target(dense, 1) && off_rt_is_draw_target(dense, 2));
    CHECK(off_rt_is_draw_target(dense, 3) && off_rt_is_draw_target(dense, 4));
    CHECK(!off_rt_is_draw_target(dense, 0));
    CHECK(off_rt_is_draw_target(sparse, 0) && off_rt_is_draw_target(sparse, 5));
    CHECK(!off_rt_is_draw_target(sparse, 2));
    return NULL;
}
static const char* st_target_none(void) {
    const int targets[4] = {-1, -1, -1, -1};
    for (int k = 0; k < POOL; k++) CHECK(!off_rt_is_draw_target(targets, k));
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
    rsx_record_flag_write(&dr.tex[2].set, &dr.tex_set_mask, 2, 0);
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
    off_rt_snapshot_take(0); off_rt_snapshot_take(0); off_rt_snapshot_take(0);
    off_rt_snapshot_take(1); off_rt_snapshot_take(1);
    CHECK(copy_calls == 5);
    CHECK(s_copy_dst == s_d3d.off_rt[1].snap && s_copy_src == RES(1));
    CHECK(s_copy_src_state == D3D12_RESOURCE_STATE_COPY_SOURCE);
    return NULL;
}
static const char* st_copy_print_rule(void) {
    CHECK(off_rt_snapshot_res(0) != NULL);
    for (int i = 0; i < 196609; i++) off_rt_snapshot_take(0);   /* 3 * 65536 + 1 copies */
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
static const struct { const char* name; const char* (*run)(void); } STATES[] = {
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
# (name, production text, mutant text, the state that exposes it)
MUTANTS = (
    ('default off', "on = !(e && e[0] == '0');", "on = (e && e[0] != '0');", 'switch on by default'),
    ('is-draw-target without the MRT entries',
     '    for (int m = 1; m < 4; m++)\n        if (targets[m] == slot) return 1;\n',
     '', 'MRT entries are draw targets'),
    ('failed creation returns a resource', '        r->snap = NULL;\n', '        return r->snap;\n',
     'snapshot creation failed'),
    ('copy count print rule off by one', '!(st->copies & 65535)', '!((st->copies - 1) & 65535)',
     'copy count print rule'),
    ('detection without the program mask', '(_fb_units & (1u << _u)) && dr->tex[_u].set', 'dr->tex[_u].set',
     'detect unsampled unit'),
    ('unit use without the program mask',
     'if (_fb && (_fb_units & (1u << _u)) && off_rt_is_draw_target(s_batch_color_slots[_d], rt)) {',
     'if (_fb && off_rt_is_draw_target(s_batch_color_slots[_d], rt)) {',
     'use unsampled unit keeps direct binding'),
    ('unit use without the draw-target test', ' && off_rt_is_draw_target(s_batch_color_slots[_d], rt)) {', ') {',
     'use other target keeps direct binding'),
    ('miss check without the program mask', '(dr->fb_units & (1u << _u)) && ', '', 'miss silent outside the record mask'),
    ('miss check without the pipeline mask', '(!dpso || (dsampler_mask & (1u << _u))) &&', '1 &&',
     'miss silent below the pipeline mask'),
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
        source[source.index(HELPERS):source.index(TAKE) + len(function(source, TAKE))],
        source[detect_at:source.index(DETECT_IF) + len(function(source, DETECT_IF))],
        block(source, USE, USE_END),
        miss,
    )


def failure(name, result, check):
    """Why the run of one state is not as authored; None when it is."""
    if result.returncode != 0 or result.stdout.strip() != f'ok {name}':
        return f'exit {result.returncode}: {" ".join((result.stdout + result.stderr).split())}'
    return check(result.stderr)


def main():
    source = (VIDEO / 'rsx_d3d12_backend.c').read_text(encoding='utf-8')
    texts = parts(source)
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
        for header in ('rsx_record_masks.h', 'rsx_env_once.h'):
            shutil.copy(VIDEO / header, out / header)
        def run(state, environment, arm=None):
            env = os.environ.copy()
            env.pop('RSX_RT_FEEDBACK_COPY', None)
            env.pop('RSX_RECORD_MASKS', None)
            if environment is not None:
                env['RSX_RT_FEEDBACK_COPY'] = environment
            if arm is not None:
                env['RSX_RECORD_MASKS'] = str(arm)
            return subprocess.run([str(exe), state], capture_output=True, text=True, timeout=30, env=env)
        build('production', texts)
        listed = subprocess.run([str(exe), '--list'], capture_output=True, text=True, timeout=30).stdout.splitlines()
        if listed != list(STATES):
            raise RuntimeError(f'the fixture states {listed} are not the authored states {list(STATES)}')
        # Each state in both arms: the old loops (RSX_RECORD_MASKS=0) are the
        # reference for the mask arm.
        for name, (environment, check) in STATES.items():
            for arm in ARMS:
                why = failure(name, run(name, environment, arm), check)
                if why:
                    raise RuntimeError(f'{name} (masks={arm}): {why}')
            print(f'ok {name} in both arms')
        for i, (name, old, new, state) in enumerate(MUTANTS):
            joined = SEP.join(texts)
            assert joined.count(old) == 1, name
            build(f'mutant{i}', joined.replace(old, new).split(SEP))
            whys = [why for why in (failure(state, run(state, STATES[state][0], arm), STATES[state][1]) for arm in ARMS)
                    if why]
            if not whys:
                raise RuntimeError(f'{name} mutant was not exposed by "{state}"')
            print(f'exposed: {name} ({whys[0]})')
    print(f'PASS: render-target feedback snapshot decisions hold in {len(STATES)} states in both arms; '
          f'{len(MUTANTS)} mutants exposed')


if __name__ == '__main__':
    main()
