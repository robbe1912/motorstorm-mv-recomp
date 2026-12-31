/* Draws one scene through the production D3D12 backend (headless) and writes
 * the pixels of the display target. scripts/check_rsx_strip_native.py runs it
 * with RSX_STRIP_NATIVE=0 and =1 and compares the pixels.
 *
 * The scene has a 126-vertex strip in a wave, a 4-vertex strip, a fan, a
 * triangle list between two strips, a 9-vertex strip and a 12-vertex strip with
 * the state of the strip before it. Back faces are
 * culled, so a triangle with the wrong winding leaves a hole. Each vertex has
 * its own colour, so a vertex in the wrong corner changes pixels. */
#include "rsx_d3d12_backend.c"
#include "rsx_commands.h"

uint8_t* vm_base;
char g_rsx_title_base[128];
int cellGcmOffsetIsDisplay(u32 offset) { (void)offset; return 1; }
u32 cellGcmResolveOffset(u32 offset) { return offset; }
u32 cellGcmResolveIO(u32 offset) { return offset; }
u32 cellGcmResolveLocated(int local, u32 offset) { (void)local; return offset; }

#define CHECK(cond) do { if (!(cond)) { \
    fprintf(stderr, "CHECK failed at line %d: %s\n", __LINE__, #cond); return 1; } } while (0)

enum { WIDTH = 256, HEIGHT = 128, VERTICES = 0x10000, STRIDE = 32, PROGRAM = 0x1000 };
static rsx_state g_state;
static u32 g_vertices;

static void put_float(u32 at, float value)
{
    u32 word; memcpy(&word, &value, 4);
    vm_base[at] = (u8)(word >> 24); vm_base[at + 1] = (u8)(word >> 16);
    vm_base[at + 2] = (u8)(word >> 8); vm_base[at + 3] = (u8)word;
}
static void vertex(float x, float y)
{
    const u32 at = VERTICES + g_vertices * STRIDE, n = g_vertices++;
    put_float(at, x); put_float(at + 4, y); put_float(at + 8, 0.5f); put_float(at + 12, 1.0f);
    put_float(at + 16, (float)((n * 37u) % 97u) / 96.0f);
    put_float(at + 20, (float)((n * 53u) % 89u) / 88.0f);
    put_float(at + 24, (float)((n * 71u) % 83u) / 82.0f);
    put_float(at + 28, 1.0f);
}
/* A fragment program word in guest memory: big-endian, half words swapped. */
static void put_fp_word(u32 at, u32 w)
{
    vm_base[at] = (u8)(w >> 8); vm_base[at + 1] = (u8)w;
    vm_base[at + 2] = (u8)(w >> 24); vm_base[at + 3] = (u8)(w >> 16);
}
/* One draw in a BEGIN/END of its own. */
static void draw(u32 primitive, u32 first, u32 count)
{
    g_state.begin_epoch++;
    g_state.primitive_type = primitive;
    s_d3d.current_rsx_state = &g_state;
    d3d12_draw_arrays(&s_d3d, primitive, first, count);
}

int main(int argc, char** argv)
{
    CHECK(argc == 2);
    const int native = atoi(argv[1]);
    vm_base = (uint8_t*)calloc(1, 1u << 20);
    CHECK(vm_base);
    CHECK(rsx_d3d12_backend_init(WIDTH, HEIGHT, "strip-native") == 0);
    rsx_state_init(&g_state);
    /* MOV o[HPOS], v[0]; MOV o[COL0], v[3]; end. */
    static const u32 program[8] = { 0x401F9C6Cu, 0x0040000Du, 0x8106C083u, 0x6041FF80u,
                                    0x401F9C6Cu, 0x0040030Du, 0x8106C083u, 0x6041FF85u };
    memcpy(g_state.vp_ucode, program, sizeof program);
    g_state.vp_ucode_bytes = sizeof program;
    g_state.vp_ucode_epoch = 1;
    /* MOV r0, f[COL0]; end. */
    put_fp_word(PROGRAM, 1u | (15u << 9) | (1u << 13) | (1u << 24));
    put_fp_word(PROGRAM + 4, 1u | (0xE4u << 9) | (7u << 18) | (0xE4u << 21));
    g_state.shader_program = PROGRAM;
    g_state.shader_control = 0x40;
    g_state.color_mask = 0x01010101u;
    g_state.color_target = 1;
    g_state.surface_format = 8;
    g_state.surface_clip_w = WIDTH; g_state.surface_clip_h = HEIGHT;
    g_state.viewport_w = WIDTH; g_state.viewport_h = HEIGHT;
    g_state.viewport_scale[0] = WIDTH / 2.0f; g_state.viewport_scale[1] = HEIGHT / -2.0f;
    g_state.viewport_scale[2] = 0.5f; g_state.viewport_scale[3] = 0.0f;
    g_state.viewport_offset[0] = WIDTH / 2.0f; g_state.viewport_offset[1] = HEIGHT / 2.0f;
    g_state.viewport_offset[2] = 0.5f; g_state.viewport_offset[3] = 0.0f;
    g_state.cull_face_enable = 1;
    g_state.cull_face = 0x0405;
    g_state.front_face = 0x0900;   /* clockwise in window space */
    for (u32 a = 0; a < 4; a += 3) {
        g_state.vertex_attribs[a].enabled = 1;
        g_state.vertex_attribs[a].offset = VERTICES + (a ? 16 : 0);
        g_state.vertex_attribs[a].stride = STRIDE;
        g_state.vertex_attribs[a].size = 4;
        g_state.vertex_attribs[a].type = 2;
    }
    for (u32 v = 0; v < 126; v++) {                      /* 0: the long strip */
        const float x = -0.95f + 1.9f * (float)(v / 2) / 62.0f;
        vertex(x, 0.55f + 0.15f * sinf(x * 9.0f) + (v & 1 ? 0.0f : -0.25f));
    }
    for (u32 v = 0; v < 4; v++)                          /* 126: the short strip */
        vertex(-0.9f + 0.3f * (float)(v / 2), v & 1 ? 0.0f : -0.3f);
    vertex(-0.2f, -0.2f);                                /* 130: the fan */
    for (u32 v = 0; v < 6; v++)
        vertex(-0.2f + 0.25f * cosf(-(float)v), -0.2f + 0.25f * sinf(-(float)v));
    vertex(0.3f, -0.3f); vertex(0.4f, 0.0f); vertex(0.5f, -0.3f);   /* 137: the list */
    vertex(0.5f, -0.3f); vertex(0.6f, 0.0f); vertex(0.7f, -0.3f);
    for (u32 v = 0; v < 9; v++)                          /* 143: an odd vertex count */
        vertex(-0.9f + 0.4f * (float)(v / 2), v & 1 ? -0.6f : -0.9f);
    for (u32 v = 0; v < 12; v++)                         /* 152: the same state again */
        vertex(0.1f + 0.15f * (float)(v / 2), v & 1 ? 0.95f : 0.8f);

    for (int frame = 0; frame < 3; frame++) {
        d3d12_clear(&s_d3d, 0xF0, 0xFF101820u, 1.0f, 0);
        draw(6, 0, 126); draw(6, 126, 4); draw(7, 130, 7);
        draw(5, 137, 6); draw(6, 143, 9); draw(6, 152, 12);
        if (frame == 2) {
            u32 strips = 0, verts = 0;
            for (u32 d = 0; d < s_d3d.draw_count; d++) {
                if (!s_d3d.draws[d].is_vp || s_d3d.draws[d].is_clear) continue;
                strips += s_d3d.draws[d].topology == RSX_TOPOLOGY_TRIANGLE_STRIP;
                verts += s_d3d.draws[d].vertex_count;
            }
            fprintf(stderr, "strip records %u, vertices %u\n", strips, verts);
            CHECK(strips == (native ? 3u : 0u));
            CHECK(verts == 6u + 15u + 6u + (native ? 126u + 9u + 12u : 372u + 21u + 30u));
        }
        rsx_d3d12_backend_present();
    }
    rsx_d3d12_backend_shutdown();
    return 0;
}
