/* Word model of one fresh frame of the race (issue 333): the 24 counted
 * methods of Deck run play-20261215T061501Z (14 lines of 94,601,216 words)
 * and the words without a name under one model. For bench_rsx_decode.c
 * (bench_rsx_decode.py).
 *
 * build_frame(model) appends one frame: low puts the words without a name at 0x1A00, high puts
 * them all at 0x1714, wide puts one word in two at an odd slot below 0x1E00.
 * build_known() appends one of the 24 counted methods only. */
#ifndef BENCH_RSX_WORDS_H
#define BENCH_RSX_WORDS_H

#include <stdlib.h>

#include "rsx_commands.h"

typedef struct { u32 method; u32 data; } word;

#define WORDS_PER_FRAME 298700u

typedef struct { u32 method; double count; } known;
/* ride2: words in 14 lines of 94,601,216 words */
static const known k_known[] = {
    {0x1714, 3998316}, {0x1EFC, 3090935}, {0x1F00, 3090935}, {0x1F04, 3090935},
    {0x1F08, 3090935}, {0x1F0C, 3090935}, {0x1808, 1860282}, {0x1824, 1557145},
    {0x1F10, 1478186}, {0x1F14, 1478186}, {0x1F18, 1478186}, {0x1F1C, 1478186},
    {0x1F20, 1478186}, {0x1F24, 1478186}, {0x1F28, 1478186}, {0x1F2C, 1478186},
    {0x1F30, 1478186}, {0x1F34, 1478185}, {0x1F38, 1478185}, {0x1F3C, 1478185},
    {0x0B80, 1096812}, {0x0B84, 1096812}, {0x0B88, 1096812}, {0x0B8C, 1209090},
};

static double per_frame(double c) { return c * (double)WORDS_PER_FRAME / 94601216.0; }

static u32 rng = 0x9E3779B9u;
static u32 rnd(void)
{
    rng ^= rng << 13; rng ^= rng >> 17; rng ^= rng << 5;
    return rng;
}

static word* g_words;
static u32 g_count;

static void push(u32 method, u32 data)
{
    g_words[g_count].method = method;
    g_words[g_count].data = data;
    ++g_count;
}

/* Build one frame. unknown_model: 0 low, 1 high, 2 wide. */
static void build_frame(int unknown_model)
{
    word* const words = g_words + g_count;     /* of this frame */
    const u32 start = g_count;
    double remaining[24];
    for (u32 i = 0; i < 24; i++) remaining[i] = per_frame(k_known[i].count);
    /* count 0x1EFC as the head of each constant group */
    const double loads = remaining[1];
    const double four = remaining[2] - remaining[8];     /* groups of 4 words */
    const double sixteen = remaining[8];                 /* groups of 16 words */
    for (double n = 0; n < sixteen; n++) {
        const u32 slot = rnd() % 300;
        push(0x1EFC, slot);
        for (u32 k = 0; k < 16; k++) push(0x1F00 + 4 * k, rnd());
    }
    for (double n = 0; n < four; n++) {
        push(0x1EFC, rnd() % 300);
        for (u32 k = 0; k < 4; k++) push(0x1F00 + 4 * k, rnd());
    }
    /* program: LOAD 0x1E9C; each group is 3 or 4 words */
    double p0 = remaining[20], p3 = remaining[23] - remaining[20];
    for (; p0 > 0; p0 -= 1) {
        push(0x1E9C, rnd() % 64);
        push(0x0B80, rnd()); push(0x0B84, rnd()); push(0x0B88, rnd());
    }
    for (; p3 > 0; p3 -= 1) push(0x0B8C, rnd());
    /* draws: begin, draw index array, end */
    double draws = remaining[7];
    for (; draws > 0; draws -= 1) {
        push(0x1808, 6);
        push(0x1824, (rnd() % 200) << 24 | (rnd() % 4096));
        push(0x1808, 0);
    }
    double w1714 = remaining[0];
    for (; w1714 > 0; w1714 -= 1) push(0x1714, rnd());
    /* unknown words: the rest of the frame */
    const u32 unknown = WORDS_PER_FRAME - (g_count - start);
    for (u32 i = 0; i < unknown; i++) {
        u32 m = 0x1A00 + 4 * (i & 15);
        if (unknown_model == 1) m = 0x1714;
        else if (unknown_model == 2) m = 0x0400 + 8 * (rnd() % 440);
        push(m, rnd());
    }
    /* shuffle the words in groups of four to keep some block structure */
    for (u32 i = (g_count - start) / 4; i > 1; i--) {
        const u32 j = rnd() % i;
        for (u32 k = 0; k < 4; k++) {
            word t = words[4 * (i - 1) + k];
            words[4 * (i - 1) + k] = words[4 * j + k];
            words[4 * j + k] = t;
        }
    }
}

static void build_known(void)
{
    word* const words = g_words + g_count;     /* of this frame */
    const u32 start = g_count;
    for (u32 i = 0; i < 24; i++) {
        const u32 n = (u32)(per_frame(k_known[i].count) + 0.5);
        for (u32 k = 0; k < n; k++) {
            u32 data = rnd();
            if (k_known[i].method == 0x1EFC) data = rnd() % 300;
            if (k_known[i].method == 0x1808) data = (k & 1) ? 0 : 6;
            g_words[g_count].method = k_known[i].method;
            g_words[g_count].data = data;
            ++g_count;
        }
    }
    for (u32 i = g_count - start; i > 1; i--) {
        const u32 j = rnd() % i;
        word t = words[i - 1]; words[i - 1] = words[j]; words[j] = t;
    }
}

#endif
