/* Game-free drain of program, constant and other packets through the
 * production cellGcmSys.c and rsx_commands.c (check_rsx_program_packets.py).
 * The stream is authored. Prints one line: the words sent, the words of each
 * packet kind, the counters of the line [fifocnt], and a hash of the state
 * that the packets write. */
#define FIFO_HARNESS_REAL_DECODER 1
#include "rsx_fifo_harness.h"

static const rsx_state* seen;   /* the state of the drain is local to its function */
static void stub_state(void* userdata, const rsx_state* state) { (void)userdata; seen = state; }
static void stub_draw(void* userdata, uint32_t a, uint32_t b, uint32_t c) { (void)userdata; (void)a; (void)b; (void)c; }
static void stub_bind(void* userdata, uint32_t unit, const rsx_texture_state* tex) { (void)userdata; (void)unit; (void)tex; }

static u32 stream[8192], filled, sent, programs, constants, seed = 1u;

static u32 next(void) { seed = seed * 1664525u + 1013904223u; return seed >> 4; }

static void packet(u32 method, u32 count, int fixed, u32 value)
{
    stream[filled++] = (count << 18) | method;   /* increasing methods, subchannel 0 */
    for (u32 i = 0; i < count; i++) stream[filled++] = fixed ? value : next();
    sent += count;
}

static u64 hash(u64 h, const void* data, size_t size)
{
    const unsigned char* b = data;
    while (size--) h = (h ^ *b++) * 1099511628211ull;
    return h;
}

int main(void)
{
    static rsx_backend backend;
    backend.set_render_target = stub_state; backend.set_viewport = stub_state;
    backend.set_blend = stub_state; backend.set_depth_stencil = stub_state;
    backend.set_color_mask = stub_state; backend.set_alpha_test = stub_state;
    backend.set_shader = stub_state; backend.set_vertex_attribs = stub_state;
    backend.draw_arrays = stub_draw; backend.draw_indexed = stub_draw; backend.bind_texture = stub_bind;
    rsx_set_backend(&backend);
    fifo_init();
    for (u32 round = 0; round < 40; round++) {
        packet(NV4097_SET_TRANSFORM_PROGRAM_LOAD, 1, 1, 0);
        for (u32 k = 0; k < 3; k++) {
            const u32 n = 4u * (1u + next() % 8u);
            packet(NV4097_SET_TRANSFORM_PROGRAM, n, 0, 0);
            programs += n;
        }
        packet(NV4097_SET_TRANSFORM_CONSTANT_LOAD, 1, 1, next() % 400u);
        const u32 n = 4u * (1u + next() % 8u);
        packet(NV4097_SET_TRANSFORM_CONSTANT, n, 0, 0);
        constants += n;
        packet(0x0200, 1, 1, 0);      /* a method with a handler, in no packet kind */
        packet(0x0F00, 1, 1, 0);      /* a method without a handler */
    }
    packet(NV4097_SET_BEGIN_END, 1, 1, 5);   /* one draw shows the state to the backend */
    packet(NV4097_DRAW_ARRAYS, 1, 1, 0x02000000u);
    packet(NV4097_SET_BEGIN_END, 1, 1, 0);
    fifo_stream(stream, filled);
    if (!fifo_drain() || s_fifo_getoff != fifo_put) { printf("FAIL the drain does not reach the end\n"); return 1; }
    if (!seen) { printf("FAIL no state\n"); return 1; }
    u64 h = 1469598103934665603ull;
    h = hash(h, seen->vp_ucode, sizeof seen->vp_ucode);
    h = hash(h, &seen->vp_ucode_write, sizeof seen->vp_ucode_write);
    h = hash(h, &seen->vp_ucode_bytes, sizeof seen->vp_ucode_bytes);
    h = hash(h, &seen->vp_ucode_epoch, sizeof seen->vp_ucode_epoch);
    h = hash(h, seen->vertex_constants, sizeof seen->vertex_constants);
    printf("sent=%u programs=%u constants=%u words=%llu passed=%llu unknown=%llu calls=%llu state=%016llx\n",
           sent, programs, constants, s_fc_words, s_fc_passed, s_fc_unknown, s_fc_calls, (unsigned long long)h);
    return 0;
}
