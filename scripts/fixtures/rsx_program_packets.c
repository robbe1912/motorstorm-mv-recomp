/* rsx_program_packets.c -- the vertex program packet against the per-word
 * path. Random packets go through rsx_transform_program_packet and through
 * rsx_process_method per word from the same start state. The two rsx_state
 * structs must be equal byte for byte, apart from the epoch: both paths take
 * it from one process-wide counter, so its step is compared. A refused packet
 * (return 0) must leave the state as it was.
 *
 * Argument "debug": RSX_METHOD_STATS is set by the caller, so the function
 * must refuse every packet. */
#include "rsx_commands.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* The decoder file needs these; the paths under test do not call them. */
void vm_write32(uint32_t a, uint32_t v) { (void)a; (void)v; abort(); }
void ps3_ms(const char* key) { (void)key; abort(); }
uint32_t ppu_hle_inject_base;

static rsx_state a, b, before;
static u32 words[64];
static u32 rng = 1u;
static u32 rnd(void)
{
    rng = rng * 1664525u + 1013904223u;
    return rng ^ (rng >> 13);
}
static int fails;
static void fail(const char* what, unsigned round, u32 method, u32 count)
{
    if (fails++ < 20) printf("FAIL %s round %u method 0x%04X count %u\n", what, round, method, count);
}

int main(int argc, char** argv)
{
    const int debug = argc > 1;
    const u32 size = (u32)sizeof a.vp_ucode;
    unsigned applied = 0, refused = 0, full = 0, exact = 0, range = 0, grew = 0, inside = 0;
    (void)argv;
    for (unsigned round = 0; round < 20000u; round++) {
        const u32 first = rnd() % 40u, count = 1u + rnd() % 36u;
        const u32 method = NV4097_SET_TRANSFORM_PROGRAM + first * 4u;
        memset(&a, (int)(rnd() & 0xFFu), sizeof a);
        a.vp_ucode_write = round % 3u == 0u ? size - 4u * (rnd() % 40u) : 4u * (rnd() % (size / 4u));
        a.vp_ucode_bytes = 4u * (rnd() % (size / 4u + 1u));
        a.vp_dirty = 0;
        for (u32 i = 0; i < count; i++) words[i] = rnd();
        b = a;
        before = a;
        const int r = rsx_transform_program_packet(&a, method, words, count);
        if (!r) {
            if (memcmp(&a, &before, sizeof a)) fail("a refused packet changed the state", round, method, count);
            refused++;
            if (first + count > 32u) range++;
            else if (before.vp_ucode_write + count * 4u > size) full++;
            else if (!debug) fail("refused a packet that fits", round, method, count);
            continue;
        }
        applied++;
        if (first + count > 32u) fail("applied a packet past the range", round, method, count);
        const u64 epoch = a.vp_ucode_epoch;
        for (u32 i = 0; i < count; i++) rsx_process_method(&b, method + i * 4u, words[i]);
        if (b.vp_ucode_epoch != epoch + count) fail("the epoch did not step by the words", round, method, count);
        b.vp_ucode_epoch = epoch;
        if (memcmp(&a, &b, sizeof a)) fail("state differs", round, method, count);
        if (a.vp_ucode_write == size) exact++;
        if (a.vp_ucode_bytes > before.vp_ucode_bytes) grew++; else inside++;
    }
    memset(&a, 0, sizeof a);
    before = a;
    if (rsx_transform_program_packet(&a, NV4097_SET_TRANSFORM_PROGRAM, words, 0u) ||
        rsx_transform_program_packet(&a, NV4097_SET_TRANSFORM_PROGRAM, words, 33u) ||
        rsx_transform_program_packet(&a, NV4097_SET_TRANSFORM_PROGRAM - 4u, words, 2u) ||
        rsx_transform_program_packet(&a, NV4097_SET_TRANSFORM_PROGRAM + 128u, words, 1u))
        fail("applied a packet outside the method range", 0u, 0u, 0u);
    if (memcmp(&a, &before, sizeof a)) fail("a refused packet changed the state (cases)", 0u, 0u, 0u);
    if (debug) {
        if (applied) fail("the debug switch did not stop the packet path", 0u, 0u, applied);
    } else if (applied < 5000u || range < 2000u || full < 500u || exact < 20u || grew < 500u || inside < 500u) {
        fail("a border was not reached", 0u, 0u, 0u);
    }
    printf("%s rsx program packets: %u applied (%u to the last byte, %u grew the store, %u inside it), "
           "%u refused (%u past the range, %u without room)\n",
           fails ? "FAIL" : "PASS", applied, exact, grew, inside, refused, range, full);
    return fails ? 1 : 0;
}
