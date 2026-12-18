/* Micro-benchmark of the FIFO walker of the vendored cellGcmSys.c: ns per
 * FIFO word of cellGcm_rsx_process_fifo.
 *
 * usage: bench_rsx_fifo <mix low|high|wide> | <known> | <zero>
 *
 * The word model of one fresh frame of the race (bench_rsx_words.h) becomes
 * FIFO packets: consecutive words with method = the method before + 4 share
 * one incrementing header (at most 2047 words), each other word gets a header
 * of its own. zero holds headers with a count of 0: the walker calls no
 * decoder. The backend is a set of stubs.
 *
 * Each case runs 20 passes over the stream; the result is the minimum. The
 * result line holds ns_per_word= (FIFO word), fifo_words=, method_words=,
 * ms_per_frame= (one frame of the model) and sink= (the calls of the backend
 * stubs and the end offset of the walker). The build has /UNDEBUG, so the
 * decoder prints its unknown-method lines before the result line. */
#define FIFO_HARNESS_REAL_DECODER 1
#include "rsx_fifo_harness.h"
#include "bench_rsx_words.h"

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

static u32* g_fifo;

/* Writes the packets of the word list into g_fifo. Returns the FIFO words. */
static u32 packetize(void)
{
    u32 n = 0, i = 0;
    while (i < g_count) {
        u32 run = 1;
        while (i + run < g_count && run < 2047u && g_words[i + run].method == g_words[i + run - 1].method + 4u) run++;
        g_fifo[n++] = (run << 18) | (g_words[i].method & 0x1FFCu);   /* type 0, subchannel 0 */
        for (u32 k = 0; k < run; k++) g_fifo[n++] = g_words[i + k].data;
        i += run;
    }
    return n;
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
    if (argc < 2) { fprintf(stdout, "usage: bench_rsx_fifo <mix low|high|wide> | <known> | <zero>\n"); return 2; }
    rsx_backend backend;
    memset(&backend, 0, sizeof backend);
    backend.set_render_target = stub_state; backend.set_viewport = stub_state;
    backend.set_blend = stub_state; backend.set_depth_stencil = stub_state;
    backend.set_color_mask = stub_state; backend.set_alpha_test = stub_state;
    backend.set_shader = stub_state; backend.set_vertex_attribs = stub_state;
    backend.draw_arrays = stub_draw_arrays; backend.draw_indexed = stub_draw_indexed;
    backend.bind_texture = stub_bind;
    rsx_set_backend(&backend);

    g_words = (word*)malloc(2000000u * sizeof(word));
    g_fifo = (u32*)malloc(4000000u * sizeof(u32));
    if (!g_words || !g_fifo) return 3;
    u32 frames = 8, fifo_n = 0;
    if (!strcmp(argv[1], "mix")) {
        /* eight frames with different shuffles: the branch predictor cannot learn one pattern */
        const int model = !strcmp(argv[2], "low") ? 0 : !strcmp(argv[2], "high") ? 1 : 2;
        for (u32 f = 0; f < frames; f++) { rng = 0x9E3779B9u * (f + 1); build_frame(model); }
    }
    else if (!strcmp(argv[1], "known")) {
        for (u32 f = 0; f < frames; f++) { rng = 0x51ED270Bu * (f + 1); build_known(); }
    }
    else if (!strcmp(argv[1], "zero")) {
        g_count = 0; frames = 1; fifo_n = 300000u;
        for (u32 i = 0; i < fifo_n; i++) g_fifo[i] = 0x40000000u | ((4u * i + 0x100u) & 0x1FFCu);
    } else return 2;
    if (!fifo_n) fifo_n = packetize();
    fifo_init();
    fifo_stream(g_fifo, fifo_n);

    double best = 1e300;
    for (int pass = 0; pass < 20; pass++) {
        s_fifo_getoff = 0;
        const double t0 = now_ms();
        const u32 calls = fifo_drain();
        const double ms = now_ms() - t0;
        if (s_fifo_getoff != fifo_put || calls >= FIFO_CALL_LIMIT) {
            fprintf(stdout, "FAIL the walker stops at io=%08X before put=%08X\n", s_fifo_getoff, fifo_put);
            return 1;
        }
        if (ms < best) best = ms;
    }
    const double words = (double)fifo_n;
    printf("%-9s fifo_words=%u method_words=%u ns_per_word=%.2f ms_per_frame=%.3f sink=%llu\n",
           argv[1], fifo_n / frames, g_count / frames,
           best * 1e6 / words, best / (double)frames,
           (unsigned long long)(g_sink + s_fifo_getoff));
    free(g_words);
    free(g_fifo);
    return 0;
}
