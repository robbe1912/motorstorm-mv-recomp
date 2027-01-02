/* Micro-benchmark of the RSX method decoder: bench_rsx_decode.py (issue 333).
 *
 * Cost per word of rsx_process_method on the words of one fresh frame of the
 * race. The method counts come from the histogram of the Deck run
 * play-20261215T061501Z: the top 24 methods are 47.7 % of 298,700 words.
 * The other words have no known method, so the caller names a model for them:
 *   low  : all at 0x1A00 (the texture block of the ladder);
 *   high : all at 0x1714 (no handler: the word walks the whole ladder);
 *   wide : one word in two at an odd slot below 0x1E00 (many places of the
 *          ladder).
 * The stream holds groups of words in the order of the game (LOAD with its
 * constants, program LOAD with its words, begin, draw, end). A fixed
 * pseudo-random shuffle of the groups gives one frame. The backend callbacks
 * are empty stubs: the time is the decoder alone.
 *
 * Usage: bench_rsx_decode <mix low|high|wide> | <known> | <one 0xMETHOD DATA>
 * Output, one line: ns per word, ms per fresh frame (298,700 words) and a
 * checksum of the return codes and of the stubs. The checksum must be equal
 * for two builds of the decoder on the same case.
 *
 * The same exe also runs the drain of the FIFO on the same words, in
 * packets (issue 333): one address, one read and one call for each word
 * against rsx_fifo_block_read and rsx_process_block. The output line then
 * holds drain_word_ns, drain_word_ms, drain_block_ns, drain_block_ms,
 * block_calls and block_none. A decoder without rsx_process_block (a
 * revision before issue 333) builds with BENCH_NO_BLOCK and has no block
 * fields. */
#include "rsx_commands.h"

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <windows.h>

void ps3_ms(const char* key) { (void)key; }
void vm_write32(uint32_t a, uint32_t v) { (void)a; (void)v; }
uint32_t ppu_hle_inject_base = 0x00010000u;

static uint64_t g_sink;
static void stub_state(void* userdata, const rsx_state* state)
{
    (void)userdata;
    g_sink += state->primitive_type;
}
static void stub_draw_arrays(void* userdata, uint32_t primitive, uint32_t first, uint32_t count)
{
    (void)userdata;
    g_sink += primitive + first + count;
}
static void stub_draw_indexed(void* userdata, uint32_t primitive, uint32_t index_offset, uint32_t count)
{
    (void)userdata;
    g_sink += primitive + index_offset + count;
}
static void stub_bind(void* userdata, uint32_t unit, const rsx_texture_state* tex)
{
    (void)userdata;
    g_sink += unit + tex->dirty;
}

#include "bench_rsx_words.h"
#include "ps3emu/endian.h"
#include "rsx_fifo_block.h"

/* The drain of the FIFO on the same words, in packets. A packet is a run of
 * words with increasing methods (step 4) or with one method (step 0), of at
 * most 2047 words; each other word is a packet of one word. The data words
 * stand in guest memory in the byte order of the guest. The read sync is
 * off, as in the game: one load of its flag for each read. */
typedef struct { u32 start, count, step; } packet;
static packet* g_packets;
static u32 g_packet_count;
static uint32_t* g_guest;
static volatile long g_sync_any = 0;
#define IO_BASE 0x70000000u

static void build_packets(void)
{
    g_packets = (packet*)malloc(g_count * sizeof(packet));
    g_guest = (uint32_t*)malloc(g_count * 4u);
    if (!g_packets || !g_guest) exit(3);
    for (u32 i = 0; i < g_count;) {
        u32 j = i + 1, step = 4u;
        if (j >= g_count || g_words[j].method != g_words[i].method + 4u)
            step = (j < g_count && g_words[j].method == g_words[i].method) ? 0u : 4u;
        while (j < g_count && j - i < 2047u && g_words[j].method == g_words[i].method + step * (j - i)) j++;
        g_packets[g_packet_count].start = i;
        g_packets[g_packet_count].count = j - i;
        g_packets[g_packet_count].step = step;
        g_packet_count++;
        i = j;
    }
    for (u32 i = 0; i < g_count; i++) g_guest[i] = ps3_bswap32(g_words[i].data);
}

static uint32_t guest_read32(uint32_t index)
{
    uint32_t raw;
    if (g_sync_any) exit(4);
    memcpy(&raw, g_guest + index, 4);
    return ps3_bswap32(raw);
}


static double now_ms(void)
{
    LARGE_INTEGER f, c;
    QueryPerformanceFrequency(&f);
    QueryPerformanceCounter(&c);
    return (double)c.QuadPart * 1000.0 / (double)f.QuadPart;
}

int main(int argc, char** argv)
{
    if (argc < 2) { fprintf(stderr, "usage: bench_rsx_decode <mix low|high|wide> | <known> | <one 0xMETHOD DATA>\n"); return 2; }
    rsx_state state;
    rsx_state_init(&state);
    state.surface_dirty = state.viewport_dirty = state.blend_dirty = 0;
    state.depth_dirty = state.stencil_dirty = state.color_mask_dirty = 0;
    state.alpha_dirty = state.shader_dirty = state.vertex_dirty = state.texture_dirty = 0;
    rsx_backend backend;
    memset(&backend, 0, sizeof backend);
    backend.set_render_target = stub_state; backend.set_viewport = stub_state;
    backend.set_blend = stub_state; backend.set_depth_stencil = stub_state;
    backend.set_color_mask = stub_state; backend.set_alpha_test = stub_state;
    backend.set_shader = stub_state; backend.set_vertex_attribs = stub_state;
    backend.draw_arrays = stub_draw_arrays; backend.draw_indexed = stub_draw_indexed;
    backend.bind_texture = stub_bind;
    rsx_set_backend(&backend);

    g_words = (word*)malloc(8u * (WORDS_PER_FRAME + 64u) * sizeof(word));   /* eight frames, or 2,000,000 words of "one" */
    if (!g_words) return 3;
    u32 frames = 8;
    if (!strcmp(argv[1], "mix")) {
        /* eight frames with different shuffles: the branch predictor cannot learn one pattern */
        const int model = !strcmp(argv[2], "high") ? 1 : !strcmp(argv[2], "wide") ? 2 : 0;
        for (u32 f = 0; f < frames; f++) { rng = 0x9E3779B9u * (f + 1); build_frame(model); }
    }
    else if (!strcmp(argv[1], "known")) {
        for (u32 f = 0; f < frames; f++) { rng = 0x51ED270Bu * (f + 1); build_known(); }
    }
    else if (!strcmp(argv[1], "one")) {
        const u32 m = (u32)strtoul(argv[2], NULL, 0), d = (u32)strtoul(argv[3], NULL, 0);
        g_count = 2000000; frames = 1;
        for (u32 i = 0; i < g_count; i++) { g_words[i].method = m; g_words[i].data = d + i; }
    } else return 2;

    build_packets();
    u64 sum = 0;
    double best = 1e300;
    /* 20 passes: the minimum is stable to about 0.5 ns when the host is quiet */
    for (int pass = 0; pass < 20; pass++) {
        const double t0 = now_ms();
        u64 s = 0;
        for (u32 i = 0; i < g_count; i++)
            s += (u64)(unsigned)rsx_process_method(&state, g_words[i].method, g_words[i].data);
        const double ms = now_ms() - t0;
        sum = s;
        if (ms < best) best = ms;
    }
    /* The drain of the FIFO on the same words: one read for each word
     * against the block path. The minimum of 20 passes, as above. */
    double best_word = 1e300, best_block = 1e300;
    u64 calls = 0, nones = 0;
    for (int pass = 0; pass < 20; pass++) {
        const double t0 = now_ms();
        u64 s = 0;
        for (u32 p = 0; p < g_packet_count; p++) {
            const packet* k = &g_packets[p];
            for (u32 i = 0; i < k->count; i++)
                s += (u64)(unsigned)rsx_process_method(&state, g_words[k->start + i].method,
                                                       guest_read32(k->start + i));
        }
        const double ms = now_ms() - t0;
        sum = s;
        if (ms < best_word) best_word = ms;
    }
#ifndef BENCH_NO_BLOCK
    for (int pass = 0; pass < 20; pass++) {
        const double t0 = now_ms();
        u64 c = 0, total_none = 0;
        for (u32 p = 0; p < g_packet_count; p++) {
            const packet* k = &g_packets[p];
            u32 none;
            c += rsx_process_block(&state, g_words[k->start].method, k->step,
                                   (const unsigned char*)g_guest + k->start * 4u, k->count, &none);
            total_none += none;
        }
        const double ms = now_ms() - t0;
        if (ms < best_block) best_block = ms;
        calls = c;
        nones = total_none;
    }
#endif
    const double words = (double)g_count;
    printf("%-6s words=%u frames=%u ns_per_word=%.2f ms_per_frame=%.3f sink=%llu",
           argv[1], g_count / frames, frames,
           best * 1e6 / words, best * (double)WORDS_PER_FRAME / words, (unsigned long long)sum);
    printf(" drain_word_ns=%.2f drain_word_ms=%.3f",
           best_word * 1e6 / words, best_word * (double)WORDS_PER_FRAME / words);
#ifndef BENCH_NO_BLOCK
    printf(" drain_block_ns=%.2f drain_block_ms=%.3f block_calls=%llu block_none=%llu",
           best_block * 1e6 / words, best_block * (double)WORDS_PER_FRAME / words,
           (unsigned long long)calls, (unsigned long long)nones);
#endif
    printf("\n");
    free(g_words);
    return 0;
}
