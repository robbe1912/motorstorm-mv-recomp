/* Scripts/check_rsx_record_masks.py builds this unit around production text:
 * the mask fields and the texture unit of a draw record, the current texture
 * units, the record copy helper record_tex_copy, the render target copy
 * helper record_rt_copy and the mask compare record_mask_diff of the check
 * pass. The unit includes the production rsx_record_masks.h.
 *
 * One case per run: exe <case>. RSX_RECORD_MASKS selects the arm; the runner
 * runs each case in both arms. The record of the old path (arm 0) is the
 * reference for the record of the mask path (arm 1). A case ends with the line
 * PASS <case> masks=<arm>, or with a FAIL line and exit 1. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "rsx_depth_sample.h"
#include "rsx_record_masks.h"

typedef unsigned int u32;
typedef unsigned char u8;
typedef unsigned long long u64;

/* The parts of D3D12DrawRecord that the helpers read. */
typedef struct {
    int is_vp;
    int is_clear;
@MASKS@
@UNIT@
    rsx_depth_sample_view depth_view[16];
    int tex_rt[16];
} D3D12DrawRecord;

static struct {
@CUR@
} s_d3d;

@COPY@

@RTCOPY@

@DIFF@

static u64 seed = 0x9E3779B97F4A7C15ull;
static u32 rnd(void) { seed ^= seed << 13; seed ^= seed >> 7; seed ^= seed << 17; return (u32)(seed >> 32); }

/* The copy loop of the old path: the reference for the bytes of a record. */
static void reference_copy(D3D12DrawRecord* dr)
{
    for (int _u = 0; _u < 16; _u++) {
        dr->tex[_u].off = s_d3d.cur_texs[_u].off;
        dr->tex[_u].raw = s_d3d.cur_texs[_u].raw;
        dr->tex[_u].w = s_d3d.cur_texs[_u].w;
        dr->tex[_u].h = s_d3d.cur_texs[_u].h;
        dr->tex[_u].fmt = s_d3d.cur_texs[_u].fmt;
        dr->tex[_u].ctrl1 = s_d3d.cur_texs[_u].ctrl1;
        dr->tex[_u].cube = s_d3d.cur_texs[_u].cube;
        dr->tex[_u].mips = s_d3d.cur_texs[_u].mips;
        dr->tex[_u].depth = s_d3d.cur_texs[_u].depth;
        dr->tex[_u].set = s_d3d.cur_texs[_u].set;
        dr->tex_rt[_u]  = -1;
    }
}

/* Bit u of set_units: unit u is bound. A unit that is not bound is all zero,
 * as in the backend: cur_texs is static and the bind writes set last. */
static void fill_cur(u32 set_units)
{
    memset(s_d3d.cur_texs, 0, sizeof s_d3d.cur_texs);
    for (unsigned u = 0; u < 16; u++) {
        if (!((set_units >> u) & 1u)) continue;
        s_d3d.cur_texs[u].off = 1u + rnd() % 0x1000000u;
        s_d3d.cur_texs[u].raw = 1u + rnd() % 0x8000000u;
        s_d3d.cur_texs[u].w = 1u + rnd() % 2048u;
        s_d3d.cur_texs[u].h = 1u + rnd() % 1024u;
        s_d3d.cur_texs[u].fmt = rnd() & 0xFFu;
        s_d3d.cur_texs[u].ctrl1 = rnd();
        s_d3d.cur_texs[u].mips = 1u + rnd() % 16u;
        s_d3d.cur_texs[u].depth = 1u + rnd() % 4u;
        s_d3d.cur_texs[u].cube = (int)(rnd() & 1u);
        s_d3d.cur_texs[u].set = 1;
    }
}

static int all_zero_bytes(const void* p, size_t n)
{
    const unsigned char* b = (const unsigned char*)p;
    for (size_t i = 0; i < n; i++) if (b[i]) return 0;
    return 1;
}

static int unit_is_bound_state(const D3D12DrawRecord* dr, unsigned u)
{
    return dr->tex[u].off == s_d3d.cur_texs[u].off && dr->tex[u].raw == s_d3d.cur_texs[u].raw &&
           dr->tex[u].w == s_d3d.cur_texs[u].w && dr->tex[u].h == s_d3d.cur_texs[u].h &&
           dr->tex[u].fmt == s_d3d.cur_texs[u].fmt && dr->tex[u].ctrl1 == s_d3d.cur_texs[u].ctrl1 &&
           dr->tex[u].cube == s_d3d.cur_texs[u].cube && dr->tex[u].mips == s_d3d.cur_texs[u].mips &&
           dr->tex[u].depth == s_d3d.cur_texs[u].depth;
}

/* 0 when the record holds the bound units and no other, and its three masks
 * name its flags. One FAIL line for each defect. */
static unsigned check_record(const D3D12DrawRecord* dr, u32 set_units, const char* what)
{
    unsigned failures = 0;
    for (unsigned u = 0; u < 16; u++) {
        const int bound = (int)((set_units >> u) & 1u);
        if ((dr->tex[u].set != 0) != bound) {
            printf("FAIL %s: unit %u is %s in the record, the current state binds it %s\n", what, u,
                   dr->tex[u].set ? "set" : "unset", bound ? "set" : "unset");
            failures++;
        } else if (bound && !unit_is_bound_state(dr, u)) {
            printf("FAIL %s: unit %u differs from the current state\n", what, u);
            failures++;
        } else if (!bound && !all_zero_bytes(&dr->tex[u], sizeof dr->tex[u])) {
            printf("FAIL %s: unset unit %u is not zero\n", what, u);
            failures++;
        }
        if (dr->tex_rt[u] != -1) {
            printf("FAIL %s: tex_rt[%u] is %d, a new record sets -1\n", what, u, dr->tex_rt[u]);
            failures++;
        }
    }
    const u32 flags = rsx_record_flag_mask(&dr->tex[0].set, sizeof dr->tex[0], 16);
    if (dr->tex_set_mask != flags) {
        printf("FAIL %s: the set mask is 0x%04X, the flags name 0x%04X\n", what, dr->tex_set_mask, flags);
        failures++;
    }
    const u32 targets = rsx_record_rt_mask(dr->tex_rt, 16);
    if (dr->tex_rt_mask != targets) {
        printf("FAIL %s: the target mask is 0x%04X, the indices name 0x%04X\n", what, dr->tex_rt_mask, targets);
        failures++;
    }
    if (dr->depth_view_mask) {
        printf("FAIL %s: the mask of the depth views is 0x%04X, a new record has no view\n", what, dr->depth_view_mask);
        failures++;
    }
    if (record_mask_diff(dr)) {
        printf("FAIL %s: the check pass counts this record with a difference\n", what);
        failures++;
    }
    return failures;
}

/* A copy into records that are used again: the bytes equal the old path, and
 * the masks name the bound units only. */
static unsigned case_copy(void)
{
    static D3D12DrawRecord records[7];
    D3D12DrawRecord reference;
    const u32 patterns[7] = {0x000Fu, 0x0003u, 0x8001u, 0x0000u, 0xFFFFu, 0x00F0u, 0x0001u};
    unsigned failures = 0, t;
    for (t = 0; t < 400; t++) {
        const unsigned slot = t % 7;
        u32 units = patterns[slot];
        if (t >= 49 && !(t & 3)) units = rnd() & 0xFFFFu;
        fill_cur(units);
        memset(&reference, 0, sizeof reference);
        reference_copy(&reference);
        record_tex_copy(&records[slot]);
        if (memcmp(records[slot].tex, reference.tex, sizeof reference.tex)) {
            printf("FAIL copy: the record of slot %u differs from the old path\n", slot);
            failures++;
        }
        if (memcmp(records[slot].tex_rt, reference.tex_rt, sizeof reference.tex_rt)) {
            printf("FAIL copy: the targets of slot %u differ from the old path\n", slot);
            failures++;
        }
        failures += check_record(&records[slot], units, "copy");
        if (failures) break;
    }
    printf("PASS copy masks=%d rounds=%u\n", rsx_record_masks_on(), t);
    return failures;
}

/* A flag change after the copy, through the writer: the bit follows. */
static unsigned case_stale(void)
{
    static D3D12DrawRecord dr;
    unsigned failures = 0;
    memset(&dr, 0, sizeof dr);
    fill_cur(0x808Fu);
    record_tex_copy(&dr);
    failures += check_record(&dr, 0x808Fu, "stale");
    /* The same record again with two units: the bits of the first copy are gone. */
    fill_cur(0x0003u);
    record_tex_copy(&dr);
    failures += check_record(&dr, 0x0003u, "stale");
    rsx_record_flag_write(&dr.tex[1].set, &dr.tex_set_mask, 1, 0);
    if (dr.tex_set_mask != 0x0001u || dr.tex[1].set || record_mask_diff(&dr)) {
        puts("FAIL stale: a cleared unit keeps its mask bit");
        failures++;
    }
    rsx_record_flag_write(&dr.tex[1].set, &dr.tex_set_mask, 1, 1);
    if (dr.tex_set_mask != 0x0003u || dr.tex[1].set != 1 || record_mask_diff(&dr)) {
        puts("FAIL stale: a set unit has no mask bit");
        failures++;
    }
    rsx_record_flag_write(&dr.tex[8].set, &dr.tex_set_mask, 8, 1);
    if (dr.tex_set_mask != 0x0103u || dr.tex[8].set != 1 || record_mask_diff(&dr)) {
        puts("FAIL stale: a unit set after the copy has no mask bit");
        failures++;
    }
    printf("PASS stale masks=%d\n", rsx_record_masks_on());
    return failures;
}

/* The three writers against the mask of the flags (the reference). */
static unsigned case_writers(void)
{
    static D3D12DrawRecord dr;
    unsigned failures = 0;
    memset(&dr, 0, sizeof dr);
    fill_cur(0xFFFFu);
    record_tex_copy(&dr);
    for (int u = 15; u >= 0; u--) {
        rsx_record_flag_write(&dr.tex[u].set, &dr.tex_set_mask, (unsigned)u, 0);
        const u32 flags = rsx_record_flag_mask(&dr.tex[0].set, sizeof dr.tex[0], 16);
        if (dr.tex_set_mask != flags || dr.tex[u].set) {
            printf("FAIL writers: unit %d: the set mask is 0x%04X, the flags name 0x%04X\n", u, dr.tex_set_mask, flags);
            failures++;
        }
    }
    for (unsigned u = 0; u < 16; u++) {
        rsx_record_flag_write(&dr.tex[u].set, &dr.tex_set_mask, u, (int)(7 + u));
        if (dr.tex[u].set != 1) {
            printf("FAIL writers: unit %u: the flag is %d after a write of a nonzero value\n", u, dr.tex[u].set);
            failures++;
        }
        rsx_record_rt_write(&dr.tex_rt[u], &dr.tex_rt_mask, u, (int)u);
        if (dr.tex_rt[u] != (int)u) {
            printf("FAIL writers: unit %u: the target index is %d\n", u, dr.tex_rt[u]);
            failures++;
        }
        dr.depth_view[u].enabled = 1;
        rsx_record_depth_write(&dr.depth_view_mask, u, 1);
    }
    if (dr.tex_set_mask != 0xFFFFu) {
        printf("FAIL writers: the set mask is 0x%04X after 16 set units\n", dr.tex_set_mask);
        failures++;
    }
    if (dr.tex_rt_mask != rsx_record_rt_mask(dr.tex_rt, 16)) {
        printf("FAIL writers: the target mask is 0x%04X, the indices name 0x%04X\n", dr.tex_rt_mask, rsx_record_rt_mask(dr.tex_rt, 16));
        failures++;
    }
    const u32 views = rsx_record_flag_mask(&dr.depth_view[0].enabled, sizeof dr.depth_view[0], 16);
    if (dr.depth_view_mask != views) {
        printf("FAIL writers: the depth view mask is 0x%04X, the views name 0x%04X\n", dr.depth_view_mask, views);
        failures++;
    }
    if (record_mask_diff(&dr)) {
        puts("FAIL writers: the check pass counts a record with equal masks and flags");
        failures++;
    }
    for (unsigned u = 0; u < 16; u++) {
        rsx_record_rt_write(&dr.tex_rt[u], &dr.tex_rt_mask, u, -2);
        dr.depth_view[u].enabled = 0;
        rsx_record_depth_write(&dr.depth_view_mask, u, 0);
    }
    if (dr.tex_rt_mask || dr.depth_view_mask || record_mask_diff(&dr)) {
        printf("FAIL writers: masks stay after the clear: targets 0x%04X views 0x%04X\n", dr.tex_rt_mask, dr.depth_view_mask);
        failures++;
    }
    printf("PASS writers masks=%d\n", rsx_record_masks_on());
    return failures;
}

/* The memo path: the targets and their mask come from the source record. */
static unsigned case_memo(void)
{
    static D3D12DrawRecord source, target;
    unsigned failures = 0;
    memset(&source, 0, sizeof source);
    memset(&target, 0, sizeof target);
    for (unsigned u = 0; u < 16; u++) {
        rsx_record_rt_write(&source.tex_rt[u], &source.tex_rt_mask, u, -1);
        rsx_record_rt_write(&target.tex_rt[u], &target.tex_rt_mask, u, (int)u);
    }
    rsx_record_rt_write(&source.tex_rt[2], &source.tex_rt_mask, 2, 5);
    rsx_record_rt_write(&source.tex_rt[9], &source.tex_rt_mask, 9, 1);
    record_rt_copy(&target, &source);
    if (memcmp(target.tex_rt, source.tex_rt, sizeof target.tex_rt)) {
        puts("FAIL memo: the target indices differ from the source");
        failures++;
    }
    if (target.tex_rt_mask != source.tex_rt_mask) {
        printf("FAIL memo: the target mask is 0x%04X, the source mask is 0x%04X\n", target.tex_rt_mask, source.tex_rt_mask);
        failures++;
    }
    if (target.tex_rt_mask != 0x0204u || record_mask_diff(&target)) {
        printf("FAIL memo: the target mask is 0x%04X, the indices name 0x%04X\n", target.tex_rt_mask, rsx_record_rt_mask(target.tex_rt, 16));
        failures++;
    }
    printf("PASS memo masks=%d\n", rsx_record_masks_on());
    return failures;
}

/* The check pass with a planted difference: a writer that changes a flag and
 * not its mask bit. The compare must count each planted unit. */
static unsigned case_planted(void)
{
    static D3D12DrawRecord dr;
    unsigned failures = 0;
    memset(&dr, 0, sizeof dr);
    fill_cur(0x0021u);
    record_tex_copy(&dr);
    failures += check_record(&dr, 0x0021u, "planted");
    /* Three defective writers: the flag changes, the mask stays. */
    dr.tex[9].set = 1;
    unsigned differ = record_mask_diff(&dr);
    if (differ != 1) {
        printf("FAIL planted: the check pass reports %u with one set flag without its mask bit\n", differ);
        failures++;
    }
    dr.tex_rt[3] = 4;
    differ = record_mask_diff(&dr);
    if (differ != 2) {
        printf("FAIL planted: the check pass reports %u with a target index without its mask bit\n", differ);
        failures++;
    }
    dr.depth_view[6].enabled = 1;
    differ = record_mask_diff(&dr);
    if (differ != 3) {
        printf("FAIL planted: the check pass reports %u with an enabled depth view without its mask bit\n", differ);
        failures++;
    }
    /* The writers repair the record. */
    rsx_record_flag_write(&dr.tex[9].set, &dr.tex_set_mask, 9, 1);
    rsx_record_rt_write(&dr.tex_rt[3], &dr.tex_rt_mask, 3, 4);
    dr.depth_view[6].enabled = 0;
    rsx_record_depth_write(&dr.depth_view_mask, 6, 0);
    differ = record_mask_diff(&dr);
    if (differ) {
        printf("FAIL planted: the check pass reports %u after the writers repaired the record\n", differ);
        failures++;
    }
    printf("PASS planted masks=%d differ=3\n", rsx_record_masks_on());
    return failures;
}

/* The bound rule of the prefetch: the address is NULL, or it is the record
 * RSX_RECORD_PREFETCH_AHEAD ahead, inside the count and inside the capacity. */
static unsigned case_prefetch(void)
{
    static D3D12DrawRecord records[40];
    const size_t stride = sizeof(D3D12DrawRecord);
    const unsigned char* base = (const unsigned char*)records;
    const struct { uint32_t count, capacity; } runs[] = {{20u, 40u}, {40u, 40u}, {5u, 40u}, {9u, 40u}, {0u, 40u}, {12u, 16u}};
    unsigned failures = 0;
    for (unsigned r = 0; r < sizeof runs / sizeof runs[0]; r++) {
        const uint32_t count = runs[r].count, capacity = runs[r].capacity;
        for (uint32_t d = 0; d < capacity + 6u; d++) {
            const int inside = d < capacity && d + RSX_RECORD_PREFETCH_AHEAD < count && d + RSX_RECORD_PREFETCH_AHEAD < capacity;
            const void* address = rsx_record_prefetch_address(records, stride, count, capacity, d);
            const uint32_t at = rsx_record_prefetch_index(d, count, capacity);
            if (inside) {
                if (!address) {
                    printf("FAIL prefetch: record %u of %u in %u: the prefetch skips a record of the array\n", d, count, capacity);
                    failures++;
                } else if (address != base + (size_t)(d + RSX_RECORD_PREFETCH_AHEAD) * stride) {
                    printf("FAIL prefetch: record %u of %u in %u: the address is not the record %u ahead\n", d, count, capacity, RSX_RECORD_PREFETCH_AHEAD);
                    failures++;
                }
            } else if (address) {
                printf("FAIL prefetch: record %u of %u in %u: the prefetch names a record outside the array\n", d, count, capacity);
                failures++;
            }
            if ((address != NULL) != (at != RSX_RECORD_NO_INDEX)) {
                printf("FAIL prefetch: record %u of %u in %u: the index and the address disagree\n", d, count, capacity);
                failures++;
            }
        }
    }
    /* The prefetch itself over a full array: count = capacity = 40. */
    for (uint32_t d = 0; d < 40u; d++) rsx_record_prefetch(records, stride, 40u, 40u, d);
    printf("PASS prefetch masks=%d\n", rsx_record_masks_on());
    return failures;
}

int main(int argc, char** argv)
{
    const char* name = argc > 1 ? argv[1] : "";
    unsigned failures = 1;
    if (!strcmp(name, "copy")) failures = case_copy();
    else if (!strcmp(name, "stale")) failures = case_stale();
    else if (!strcmp(name, "writers")) failures = case_writers();
    else if (!strcmp(name, "memo")) failures = case_memo();
    else if (!strcmp(name, "planted")) failures = case_planted();
    else if (!strcmp(name, "prefetch")) failures = case_prefetch();
    else printf("FAIL unknown case %s\n", name);
    return failures ? 1 : 0;
}
