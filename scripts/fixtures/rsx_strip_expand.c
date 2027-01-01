/* Expansion of non-indexed strips and fans to a triangle list
 * (rsx_vplan_expand_strip) against one fetch per output vertex. */
#include "rsx_vertex_fetch.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

u8* vm_base;
u32 cellGcmResolveLocated(int location, u32 offset) { (void)location; return offset; }

enum { VM_BYTES = 1 << 20, MAX_VERTICES = 700, GUARD = 64 };
#define OUT_BYTES ((size_t)(MAX_VERTICES - 2) * 3u * 16u * 16u + 2u * GUARD)

static u32 s_random = 12345;
static u32 random_u32(void)
{
    s_random ^= s_random << 13; s_random ^= s_random >> 17; s_random ^= s_random << 5;
    return s_random;
}

static u32 reference(const rsx_vertex_fetch_plan* plan, u32 first, u32 count, u32 nslots, u8* out, int fan)
{
    u32 written = 0;
    for (u32 t = 0; t + 2u < count; ++t) {
        u32 index[3] = { fan ? 0u : t, t + 1u, t + 2u };
        if (!fan && (t & 1u)) { index[1] = t + 2u; index[2] = t + 1u; }
        for (int k = 0; k < 3; ++k, ++written) {
            RSX_VPLAN_ALIGN16 rsx_vertex_value vertex[16];
            rsx_fetch_vertex_plan_range(plan, first + index[k], 1u, nslots, vertex, 0);
            memcpy(out + (size_t)written * nslots * 16u, vertex, (size_t)nslots * 16u);
        }
    }
    return written;
}

static u8* align64(u8* p) { return (u8*)(((uintptr_t)p + 63u) & ~(uintptr_t)63u); }

int main(void)
{
    static const u32 edges[] = { 0, 1, 2, 3, 4, 5, 33, 34, 35, 36, 65, 66, 67, 68, 98, 99, MAX_VERTICES };
    static rsx_state state;
    u8 slot[16];
    u8* expected = align64(malloc(OUT_BYTES + 64)), *actual = align64(malloc(OUT_BYTES + 64));
    u32 strips = 0, fans = 0, unaligned = 0;
    vm_base = align64(malloc(VM_BYTES + 64));
    for (u32 i = 0; i < VM_BYTES; ++i) vm_base[i] = (u8)random_u32();
    for (u32 run = 0; run < 12000; ++run) {
        const u32 nslots = 1u + random_u32() % 16u, first = random_u32() % 1000u;
        const u32 edge = run % 4u == 0 ? edges[(run / 4u) % (sizeof edges / sizeof *edges)] : 3u + random_u32() % 120u;
        const int fan = (int)(random_u32() & 1u);
        const u32 shift = random_u32() % 4u == 0 ? 4u : 0u;   /* 4: no streaming stores */
        const size_t bytes = GUARD + shift + (edge > 2u ? (size_t)(edge - 2u) * 3u * nslots * 16u : 0u) + GUARD;
        memset(&state, 0, sizeof state);
        for (u32 k = 0; k < 16u; ++k) {
            rsx_vertex_attrib* attribute = &state.vertex_attribs[k];
            slot[k] = (u8)k;
            attribute->enabled = random_u32() % 4u != 0;
            attribute->type = (u8)(1u + random_u32() % 7u);
            attribute->size = (u8)(1u + random_u32() % 4u);
            attribute->stride = (u8)(4u + random_u32() % 60u);
            attribute->offset = random_u32() % 65536u;
            for (u32 c = 0; c < 4u; ++c) state.vertex_data4f[k][c] = (float)(random_u32() % 1000u) / 7.0f;
        }
        rsx_vertex_fetch_plan plan;
        rsx_vertex_fetch_plan_init(&plan, &state, slot, nslots);
        memset(expected, 0xCD, bytes); memset(actual, 0xCD, bytes);
        const u32 want = reference(&plan, first, edge, nslots, expected + GUARD + shift, fan);
        const u32 got = rsx_vplan_expand_strip(&plan, first, edge, nslots, (rsx_vertex_value*)(actual + GUARD + shift), fan);
        if (want != got || memcmp(expected, actual, bytes)) {
            printf("FAIL run=%u %s count=%u slots=%u shift=%u: %u vertices, expected %u\n",
                   run, fan ? "fan" : "strip", edge, nslots, shift, got, want);
            return 1;
        }
        if (fan) fans++; else strips++;
        unaligned += shift != 0;
    }
    printf("PASS %u strips, %u fans, %u to an unaligned buffer: equal bytes, guards kept\n", strips, fans, unaligned);
    return 0;
}
