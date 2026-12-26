/* rsx_fifo_run.c -- the run of FIFO packets (RSX_FIFO_RUN) against the
 * decoder of one word at a time.
 *
 * One command stream goes through both. The reference walker calls
 * rsx_process_method for each word. The other walker calls rsx_fifo_run for
 * each 4 KiB page and does the words that the run leaves, as the drain does.
 * At each draw and each clear the two must agree on:
 *   - the state, apart from the dirty flags and the write counters;
 *   - what the backend callbacks bound since the start (a dropped packet
 *     raises no dirty flag, so a wrong drop leaves an old binding).
 * In the run path, two draws with one value of a counter must have the same
 * bytes behind it: g_rsx_state_generation (the part a draw record keeps),
 * vertex_constants_seq with the slot counters, and vp_ucode_epoch.
 *
 * Without an argument: random streams from small value sets, so that many
 * packets repeat. With a file of big-endian words: that stream. "time" after
 * the file: the time of both walkers. */
#include "rsx_commands.h"
#include "rsx_fifo_block.h"

#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

static unsigned labels;
void vm_write32(uint32_t a, uint32_t v) { (void)a; (void)v; labels++; }
void ps3_ms(const char* key) { (void)key; }
uint32_t ppu_hle_inject_base;

typedef struct {
    rsx_texture_state tex[RSX_MAX_TEXTURES];
    u32 shader, clip, blend, depth, mask, alpha, viewport, attrib[RSX_MAX_VERTEX_ATTRIBS];
} Bound;
typedef struct { u64 state, bound; u32 kind, first, count; } Row;
enum { ROWS = 1 << 20 };
static Row* rows[2];
static u32 row_count[2];
static Bound bound[2];
static int side, timing, fails;
static rsx_state states[2];
static unsigned same_generation, same_constants, same_program;

static u64 hash_bytes(const void* p, size_t n, u64 h)
{
    const u8* b = (const u8*)p;
    for (; n >= 8; n -= 8, b += 8) { u64 v; memcpy(&v, b, 8); h = (h ^ v) * 0x9E3779B97F4A7C15ull; h ^= h >> 29; }
    for (; n; n--, b++) h = (h ^ *b) * 0x100000001B3ull;
    return h;
}
static void normal(rsx_state* s)
{
    for (u32 i = 0; i < RSX_MAX_TEXTURES; i++) s->textures[i].dirty = 0;
    for (u32 i = 0; i < RSX_MAX_VERTEX_TEXTURES; i++) s->vertex_textures[i].dirty = 0;
    s->color_mask_dirty = s->alpha_dirty = s->shader_dirty = s->vp_dirty = s->vertex_constants_dirty = 0;
    s->surface_dirty = s->viewport_dirty = s->blend_dirty = s->depth_dirty = s->stencil_dirty = 0;
    s->texture_dirty = s->vertex_dirty = 0;
}
/* The part of the state that a draw record keeps. */
static void record_part(rsx_state* s)
{
    normal(s);
    memset(s->vertex_attribs, 0, sizeof s->vertex_attribs);
    memset(s->vertex_constants, 0, sizeof s->vertex_constants);
    memset(s->vertex_constants_slot_seq, 0, sizeof s->vertex_constants_slot_seq);
    memset(s->vp_ucode, 0, sizeof s->vp_ucode);
    s->vertex_constants_lo = s->vertex_constants_hi = s->vertex_constants_seq = 0;
    s->vp_ucode_write = s->vp_ucode_bytes = 0; s->vp_ucode_epoch = 0;
    s->transform_program_load = s->transform_program_start = s->transform_constant_load = 0;
    s->index_array_offset = s->index_array_dma = 0;
    s->begin_epoch = s->primitive_type = 0; s->in_begin_end = 0;
}
static void counters(const rsx_state* st)
{
    static rsx_state last, a, b;
    static u32 generation;
    static int have;
    if (have) {
        if (generation == g_rsx_state_generation) {
            a = last; b = *st;
            record_part(&a); record_part(&b);
            if (memcmp(&a, &b, sizeof a) && fails++ < 20) printf("FAIL the generation hides a change\n");
            same_generation++;
        }
        for (u32 i = 0; i < RSX_MAX_VERTEX_CONSTANTS; i++)
            if ((int32_t)(st->vertex_constants_slot_seq[i] - last.vertex_constants_seq) <= 0 &&
                memcmp(st->vertex_constants[i], last.vertex_constants[i], 16) && fails++ < 20)
                printf("FAIL constant slot %u changed without its counter\n", i);
        if (st->vertex_constants_seq == last.vertex_constants_seq) same_constants++;
        if (st->vp_ucode_epoch == last.vp_ucode_epoch) {
            if ((memcmp(st->vp_ucode, last.vp_ucode, sizeof st->vp_ucode) || st->vp_ucode_bytes != last.vp_ucode_bytes) &&
                fails++ < 20) printf("FAIL the microcode changed without its epoch\n");
            same_program++;
        }
    }
    last = *st; generation = g_rsx_state_generation; have = 1;
}
static void row(u32 kind, u32 first, u32 count)
{
    static rsx_state copy;
    if (timing) { row_count[side]++; return; }
    if (row_count[side] == ROWS) { printf("FAIL too many draws\n"); exit(1); }
    if (side) counters(&states[1]);
    copy = states[side];
    normal(&copy);
    copy.vertex_constants_seq = 0; copy.vp_ucode_epoch = 0;
    memset(copy.vertex_constants_slot_seq, 0, sizeof copy.vertex_constants_slot_seq);
    Row* r = &rows[side][row_count[side]++];
    r->state = hash_bytes(&copy, sizeof copy, 1); r->bound = hash_bytes(&bound[side], sizeof(Bound), 2);
    r->kind = kind; r->first = first; r->count = count;
}
static void on_target(void* u, const rsx_state* s) { (void)u; bound[side].clip = s->surface_clip_w ^ s->surface_color_offset[0] ^ s->surface_zeta_offset * 3u; }
static void on_viewport(void* u, const rsx_state* s) { (void)u; bound[side].viewport = s->viewport_w ^ s->viewport_y << 8; }
static void on_blend(void* u, const rsx_state* s) { (void)u; bound[side].blend = s->blend_sfactor ^ s->blend_dfactor << 4 ^ (u32)s->blend_enable; }
static void on_depth(void* u, const rsx_state* s) { (void)u; bound[side].depth = s->depth_func ^ s->stencil_func << 5 ^ s->stencil_ref << 9 ^ (u32)s->depth_mask; }
static void on_mask(void* u, const rsx_state* s) { (void)u; bound[side].mask = s->color_mask ^ s->color_mask_mrt << 1; }
static void on_alpha(void* u, const rsx_state* s) { (void)u; bound[side].alpha = s->alpha_ref ^ s->alpha_func << 8; }
static void on_shader(void* u, const rsx_state* s) { (void)u; bound[side].shader = s->shader_program ^ s->shader_control << 7; }
static void on_vertex(void* u, const rsx_state* s) { (void)u; for (u32 i = 0; i < RSX_MAX_VERTEX_ATTRIBS; i++) bound[side].attrib[i] = s->vertex_attribs[i].format ^ s->vertex_attribs[i].offset * 5u; }
static void on_texture(void* u, u32 unit, const rsx_texture_state* t) { (void)u; bound[side].tex[unit] = *t; bound[side].tex[unit].dirty = 0; }
static void on_arrays(void* u, u32 p, u32 f, u32 c) { (void)u; row(p, f, c); }
static void on_indexed(void* u, u32 p, u32 f, u32 c) { (void)u; row(p | 0x100u, f, c); }
static void on_clear(void* u, u32 flags, u32 color, float d, u8 s) { (void)u; (void)color; (void)d; (void)s; row(0x200u, flags, 0); }

static unsigned char* stream;
static u32 stream_bytes, runs, left_words;

static u32 at(u32 off) { return rsx_fifo_block_word(stream + off); }
/* One word or packet, a word at a time. Returns the next offset. */
static u32 step(rsx_state* st, u32 off, int run)
{
    const u32 w = at(off), type = w >> 29, count = (w >> 18) & 0x7FFu, method = w & 0x1FFCu, subch = (w >> 13) & 7u;
    if ((type != 0 && type != 2) || (w & 3u) || w == 0x00020000u) return off + 4u;
    if (off + 4u + count * 4u > stream_bytes) return stream_bytes;
    if (run && subch < 2u) rsx_fifo_run_forget(method, type == 0 ? count : 1u);
    if (subch == 0)
        for (u32 i = 0; i < count; i++) rsx_process_method(st, type == 0 ? method + i * 4u : method, at(off + 4u + i * 4u));
    return off + 4u + count * 4u;
}
static void walk(int which)
{
    side = which;
    rsx_state* st = &states[which];
    u32 off = 0;
    int budget = 0x7FFFFFFF;
    while (off < stream_bytes) {
        if (which) {
            const u32 end = ((off | 0xFFFu) + 1u) < stream_bytes ? (off | 0xFFFu) + 1u : stream_bytes;
            u32 published = off;
            /* The page alone: other bytes follow it, as another mapping would give. */
            static unsigned char page[0x1000u + 4u * 0x800u];
            memset(page, 0xA5, sizeof page);
            memcpy(page + (off & 0xFFFu), stream + off, end - off);
            const u32 next = rsx_fifo_run(st, page + (off & 0xFFFu), off, end, stream_bytes, &budget, &published);
            if (published < off || published > next) { printf("FAIL the published offset left the run\n"); exit(1); }
            runs++;
            if (next != off) { off = next; continue; }
            left_words++;
        }
        off = step(st, off, which);
    }
}
static u32 rng = 7u;
static u32 rnd(void) { rng = rng * 1664525u + 1013904223u; return rng ^ (rng >> 15); }
static void put(u32* o, u32 v) { const u8 b[4] = { (u8)(v >> 24), (u8)(v >> 16), (u8)(v >> 8), (u8)v }; memcpy(stream + *o, b, 4); *o += 4; }
static void make(u32 bytes)
{
    /* First register, words. The last rows are the traps. */
    static const u32 regs[][2] = {
        {0x0200,3},{0x0208,1},{0x0210,2},{0x0214,1},{0x0220,1},{0x0194,1},{0x018C,1},{0x0280,4},{0x0A00,2},{0x0A20,8},
        {0x0324,1},{0x0370,1},{0x0304,3},{0x08CC,3},{0x1D8C,2},{0x0310,3},{0x036C,1},{0x0320,1},{0x0A6C,3},{0x0A68,1},
        {0x0A78,2},{0x0328,1},{0x032C,4},{0x033C,3},{0x183C,1},{0x1830,1},{0x1834,1},{0x08E4,1},{0x1D60,1},{0x1FF0,2},{0x1FF8,1},
        {0x1DAC,2},{0x181C,2},{0x08C0,2},{0x1680,4},{0x16A0,3},{0x1740,16},{0x1748,1},{0x1A00,8},{0x1A20,8},{0x1A40,4},
        {0x1A08,1},{0x1840,4},{0x0900,8},{0x1FC0,1},{0x1EA0,1},{0x1E9C,1},{0x1714,1},{0x0B40,10},
        {0x1C00,4},{0x1C30,4},{0x1880,2},{0x1900,1},{0x1940,1},{0x1980,2},{0x1D6C,2},{0x1D74,1},{0x0394,2},
        {0x0A10,30},{0x02F0,30},{0x17F0,1},{0x1EF8,8} };
    u32 o = 0;
    while (o + 4u * 60u < bytes) {
        const u32 k = rnd() % 100u, vary = rnd() % 4u ? 1u : 3u;
        if (k < 48) {
            const u32 i = rnd() % (sizeof regs / sizeof regs[0]);
            u32 n = regs[i][1], m = regs[i][0];
            if (rnd() % 8u == 0) { const u32 cut = rnd() % n; m += cut * 4u; n -= cut; }
            put(&o, (n << 18) | m);
            for (u32 j = 0; j < n; j++) put(&o, 0x01020304u * (1u + rnd() % vary) + ((m >> 2) + j) % 5u);
        } else if (k < 64) {
            const u32 n = (rnd() % 3u ? 4u * (1u + rnd() % 8u) : 1u + rnd() % 32u), load = rnd() % 3u ? 4u * (rnd() % 8u) : 500u + rnd() % 14u;
            put(&o, ((n + 1u) << 18) | 0x1EFCu); put(&o, load);
            for (u32 j = 0; j < n; j++) put(&o, 0x3F800000u + (rnd() % vary) * 0x1000u + j);
        } else if (k < 68) {
            const u32 n = 1u + rnd() % 32u;
            put(&o, (n << 18) | 0x1F00u); for (u32 j = 0; j < n; j++) put(&o, 0x3F800000u + j);
        } else if (k < 78) {
            const u32 n = rnd() % 2u ? 32u : 4u * (1u + rnd() % 8u);
            put(&o, (1u << 18) | 0x1E9Cu); put(&o, rnd() % 5u ? 0u : 1020u);
            put(&o, (n << 18) | 0x0B80u); for (u32 j = 0; j < n; j++) put(&o, 0x40000000u + (rnd() % vary) * 7u + j);
        } else if (k < 95) {
            put(&o, (1u << 18) | 0x1808u); put(&o, 5u);
            const u32 n = 1u + rnd() % 3u;
            if (rnd() % 4u) { put(&o, 0x40000000u | (n << 18) | 0x1824u); for (u32 j = 0; j < n; j++) put(&o, (rnd() % 255u) << 24 | j * 256u); }
            else { put(&o, 0x40000000u | (n << 18) | 0x1814u); for (u32 j = 0; j < n; j++) put(&o, 0x20000000u | j); }
            put(&o, (1u << 18) | 0x1808u); put(&o, 0u);
        } else if (k == 95) { put(&o, (1u << 18) | 0x1D94u); put(&o, 0xF3u); }
        else if (k == 96) { put(&o, (2u << 18) | (3u << 13) | 0x0310u); put(&o, rnd()); put(&o, rnd()); }
        else if (k == 97) { put(&o, 0xFEAD0001u); put(&o, 0u); }
        else if (k == 98) { put(&o, (1u << 18) | 0x0050u); put(&o, rnd()); put(&o, (1u << 18) | 0x0064u); put(&o, 16u); }
        else { put(&o, 0x40000000u | (3u << 18) | 0x0B80u); put(&o, 1u); put(&o, 2u); put(&o, 3u); }
    }
    while (o < bytes) put(&o, 0u);
}
static void compare(const char* what, unsigned round)
{
    if (row_count[0] != row_count[1]) { if (fails++ < 20) printf("FAIL %s %u: %u draws, %u in the run\n", what, round, row_count[0], row_count[1]); return; }
    for (u32 i = 0; i < row_count[0]; i++) {
        const Row *a = &rows[0][i], *b = &rows[1][i];
        if (a->state == b->state && a->bound == b->bound && a->kind == b->kind && a->first == b->first && a->count == b->count) continue;
        if (fails++ < 20) printf("FAIL %s %u, draw %u of %u: %s differs\n", what, round, i, row_count[0],
                                 a->state != b->state ? "the state" : a->bound != b->bound ? "a binding" : "the draw");
        return;
    }
}
int main(int argc, char** argv)
{
    static rsx_backend backend;
    backend.set_render_target = on_target; backend.set_viewport = on_viewport; backend.set_blend = on_blend;
    backend.set_depth_stencil = on_depth; backend.set_color_mask = on_mask; backend.set_alpha_test = on_alpha;
    backend.set_shader = on_shader; backend.set_vertex_attribs = on_vertex; backend.bind_texture = on_texture;
    backend.draw_arrays = on_arrays; backend.draw_indexed = on_indexed; backend.clear = on_clear;
    rsx_set_backend(&backend);
    for (int i = 0; i < 2; i++) { rows[i] = (Row*)calloc(ROWS, sizeof(Row)); rsx_state_init(&states[i]); }
    if (!rsx_fifo_run_on()) { printf("FAIL the switch is off\n"); return 1; }
    unsigned draws = 0;
    if (argc > 1) {
        FILE* f = fopen(argv[1], "rb");
        if (!f) return 2;
        fseek(f, 0, SEEK_END); stream_bytes = (u32)ftell(f) & ~3u; fseek(f, 0, SEEK_SET);
        stream = (unsigned char*)malloc(stream_bytes);
        if (fread(stream, 1, stream_bytes, f) != stream_bytes) return 2;
        fclose(f);
        if (argc > 2) {
            timing = 1;
            for (int which = 0; which < 2; which++) {
                walk(which);
                const clock_t t = clock();
                for (int i = 0; i < 200; i++) walk(which);
                printf("%s: %.3f ms\n", which ? "run" : "words", (double)(clock() - t) * 1000.0 / CLOCKS_PER_SEC / 200.0);
            }
            return 0;
        }
        for (unsigned i = 0; i < 3u; i++) { row_count[0] = row_count[1] = 0; walk(0); walk(1); compare("file, pass", i); draws += row_count[0]; }
    } else {
        stream_bytes = 256u * 1024u;
        stream = (unsigned char*)malloc(stream_bytes);
        for (unsigned i = 0; i < 40u; i++) {
            make(stream_bytes);
            row_count[0] = row_count[1] = 0; walk(0); walk(1); compare("random stream", i); draws += row_count[0];
            rsx_fifo_run_reset((int)(i & 1u));
        }
        if (same_generation < 200u || same_constants < 200u || same_program < 200u) { printf("FAIL the streams repeat too little: %u %u %u\n", same_generation, same_constants, same_program); fails++; }
    }
    if (fails) return 1;
    printf("PASS: %u draws; equal to the draw before: %u state, %u constants, %u program; %u runs, %u words or packets left to the drain\n",
           draws, same_generation, same_constants, same_program, runs, left_words);
    return 0;
}
