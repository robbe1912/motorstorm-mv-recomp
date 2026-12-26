/* rsx_const_packets.c -- the transform constant packet against the per-word
 * path (issue 333). Random packets go through rsx_transform_constant_packet
 * and through rsx_process_method per word from the same start state. The
 * two rsx_state structs must be equal byte for byte. A packet that the
 * function refuses (return 0) must leave the state as it was.
 *
 * Argument "debug": RSX_METHOD_STATS is set by the caller, so the function
 * must refuse every packet (the per-word path prints and counts). */
#include "rsx_commands.h"

#include <stddef.h>

/* The packet function: the production text of rsx_commands.c, compiled from
 * the extracted section under this name (see check_rsx_const_packets.py). */
#define rsx_transform_constant_packet rsx_packet_under_test
int rsx_transform_constant_packet(rsx_state* state, u32 method, const u32* words, u32 count);

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* The decoder file needs these two; the packet and the per-word path do not call them. */
void vm_write32(uint32_t a, uint32_t v) { (void)a; (void)v; abort(); }
void ps3_ms(const char* key) { (void)key; abort(); }
uint32_t ppu_hle_inject_base;

static rsx_state a, b, before;
static u32 words[NV4097_SET_TRANSFORM_CONSTANT_DWORDS];

static u32 rng = 1u;
static u32 rnd(void)
{
    rng = rng * 1664525u + 1013904223u;
    return rng ^ (rng >> 13);
}

static int fails = 0;
static void fail(const char* what, unsigned round, u32 method, u32 count, int applied)
{
    if (fails < 20)
        printf("FAIL %s round %u method 0x%04X count %u applied %d\n", what, round, method, count, applied);
    fails++;
}

static void describe(const char* what, unsigned round, ptrdiff_t off)
{
    printf("%s round %u first byte %td: lo %u/%u hi %u/%u seq %u/%u dirty %u/%u load %u/%u\n",
           what, round, off, a.vertex_constants_lo, b.vertex_constants_lo, a.vertex_constants_hi,
           b.vertex_constants_hi, a.vertex_constants_seq, b.vertex_constants_seq, a.vertex_constants_dirty,
           b.vertex_constants_dirty, a.transform_constant_load, b.transform_constant_load);
}

static void start_state(unsigned round)
{
    const u32 pattern = rnd();
    memset(&a, 0, sizeof a);
    for (u32 i = 0; i < RSX_MAX_VERTEX_CONSTANTS * 4u; i++)
        memcpy(&a.vertex_constants[i >> 2][i & 3u], &pattern, 4);
    for (u32 i = 0; i < RSX_MAX_VERTEX_CONSTANTS; i++) a.vertex_constants_slot_seq[i] = rnd();
    /* One start in six loads past the last slot: the per-word path ignores those words. */
    a.transform_constant_load = (round % 6u == 0u) ? RSX_MAX_VERTEX_CONSTANTS - 1u + rnd() % 3u : rnd() % 48u;
    a.vertex_constants_seq = (round % 4u == 0u) ? 0xFFFFFFFFu - rnd() % 40u : rnd();
    a.vertex_constants_dirty = rnd() & 1u;
    a.vertex_constants_lo = rnd() % 600u;
    a.vertex_constants_hi = rnd() % 600u;
}

static const u32 floats[] = { 0u, 0x3F800000u, 0x80000000u, 0x7FC00000u, 0x7F800000u, 0x00800000u };

int main(int argc, char** argv)
{
    const int debug = argc > 1;
    unsigned applied = 0, refused = 0, changed_rounds = 0, same_rounds = 0, mid_start = 0, mid_end = 0;
    unsigned out_of_slot = 0, wrap_seq = 0, out_of_range = 0;
    for (unsigned round = 0; round < 40000u; round++) {
        start_state(round);
        const u32 first = rnd() % 40u;                 /* 32 inside the range, 8 past it */
        const u32 count = 1u + rnd() % 36u;
        const u32 method = NV4097_SET_TRANSFORM_CONSTANT + first * 4u;
        u32 changed_words = 0;
        for (u32 i = 0; i < count; i++) {
            const u32 reg = first + i;
            const u32 slot = a.transform_constant_load + (reg >> 2);
            const u32 pick = rnd() % 8u;
            /* Three in eight words hold the bytes that are there. */
            if (pick < 3u && reg < 32u && slot < RSX_MAX_VERTEX_CONSTANTS)
                memcpy(&words[i], &a.vertex_constants[slot][reg & 3u], 4);
            else if (pick == 7u)
                words[i] = floats[rnd() % 6u];
            else
                words[i] = rnd();
        }
        b = a;
        before = a;
        int r = rsx_transform_constant_packet(&a, method, words, count);
        for (u32 i = 0; i < count; i++) {
            const u32 reg = first + i;
            const u32 slot = b.transform_constant_load + (reg >> 2);
            if (slot < RSX_MAX_VERTEX_CONSTANTS && reg < 32u &&
                memcmp(&b.vertex_constants[slot][reg & 3u], &words[i], 4) != 0)
                changed_words++;
            if (reg < 32u) rsx_process_method(&b, method + i * 4u, words[i]);
        }
        /* Applied: the packet path equals the per-word path. Refused: the caller runs the per-word path (b). */
        if (r && memcmp(&a, &b, sizeof a) != 0) {
            const unsigned char* pa = (const unsigned char*)&a;
            const unsigned char* pb = (const unsigned char*)&b;
            ptrdiff_t off = 0;
            while (off < (ptrdiff_t)sizeof a && pa[off] == pb[off]) off++;
            describe("state differs", round, off);
            fail("state differs", round, method, count, r);
        }
        if (!r) {
            if (memcmp(&a, &before, sizeof a) != 0)
                fail("a refused packet changed the state", round, method, count, r);
            refused++;
            if (first + count > 32u) out_of_range++;
            if (first + count <= 32u) out_of_slot++;
        } else {
            if (first + count > 32u) fail("applied a packet past the range", round, method, count, r);
            applied++;
            if (changed_words) changed_rounds++; else same_rounds++;
            if (first & 3u) mid_start++;
            if ((first + count) & 3u) mid_end++;
            if (a.vertex_constants_seq < before.vertex_constants_seq) wrap_seq++;
        }
    }
    /* Packets that must be refused: no word, a count past the range, a method past the range. */
    start_state(1u);
    before = a;
    if (!debug && rsx_transform_constant_packet(&a, NV4097_SET_TRANSFORM_CONSTANT, words, 0u))
        fail("applied a packet without words", 0u, NV4097_SET_TRANSFORM_CONSTANT, 0u, 1);
    if (!debug && rsx_transform_constant_packet(&a, NV4097_SET_TRANSFORM_CONSTANT, words, 33u))
        fail("applied 33 words", 0u, NV4097_SET_TRANSFORM_CONSTANT, 33u, 1);
    if (!debug && rsx_transform_constant_packet(&a, NV4097_SET_TRANSFORM_CONSTANT + 4u, words, 32u))
        fail("applied a packet past the end of the range", 0u, NV4097_SET_TRANSFORM_CONSTANT + 4u, 32u, 1);
    if (!debug && rsx_transform_constant_packet(&a, NV4097_SET_TRANSFORM_CONSTANT_LOAD, words, 4u))
        fail("applied the load method", 0u, NV4097_SET_TRANSFORM_CONSTANT_LOAD, 4u, 1);
    if (memcmp(&a, &before, sizeof a) != 0) fail("a refused packet changed the state (cases)", 0u, 0u, 0u, 0);

    if (debug) {
        if (applied || fails) fail("the debug switch did not stop the packet path", 0u, 0u, 0u, (int)applied);
        printf("%s rsx const packets: debug switch stops the packet path (%u packets)\n", fails ? "FAIL" : "PASS", refused);
        return fails ? 1 : 0;
    }
    /* Coverage: each path of the function and each border must be reached. */
    if (applied < 10000u) fail("too few applied packets", 0u, 0u, 0u, (int)applied);
    if (refused < 5000u || out_of_slot < 100u || out_of_range < 1000u)
        fail("too few refused packets", 0u, 0u, 0u, (int)refused);
    if (changed_rounds < 5000u || same_rounds < 100u) fail("changed and same words not both covered", 0u, 0u, 0u, 0);
    if (mid_start < 1000u || mid_end < 1000u || wrap_seq < 300u)
        fail("a border was not reached", 0u, 0u, 0u, 0);
    printf("%s rsx const packets: %u applied, %u refused (%u out of the slots, %u out of the range), "
           "%u with changed words, %u with the same bytes, %u start and %u end inside a slot, %u counter wraps\n",
           fails ? "FAIL" : "PASS", applied, refused, out_of_slot, out_of_range, changed_rounds, same_rounds,
           mid_start, mid_end, wrap_seq);
    return fails ? 1 : 0;
}
