/* The window position (WPOS) of a fragment program on a scaled target.
 *
 * WPOS counts the pixels of the title. A scaled target (rsx_res_scale.h) has
 * more or fewer pixels, so the position of the host is divided by the scale.
 * Few programs read WPOS. Only they get another text, and another pipeline
 * for each scale; all others stay the same on each target. */
#ifndef RSX_FP_WPOS_H
#define RSX_FP_WPOS_H
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include "rsx_res_scale.h"

/* 1 when an instruction of the program can read input 0, WPOS: a source is of
 * the type "input" (1), and the input field of the instruction is 0. A program
 * without an end in max_bytes counts as a reader. */
static inline int rsx_fp_reads_wpos(const uint8_t* ucode, uint32_t max_bytes)
{
    if (!ucode) return 0;
    for (uint32_t off = 0; off + 16u <= max_bytes;) {
        uint32_t w[4];
        for (unsigned i = 0; i < 4; i++) {   /* big-endian words with their halves swapped */
            const uint8_t* p = ucode + off + i * 4u;
            w[i] = ((uint32_t)p[2] << 24) | ((uint32_t)p[3] << 16) | ((uint32_t)p[0] << 8) | p[1];
        }
        const int branch = (w[2] >> 31) != 0;
        if (!branch && ((w[0] >> 13) & 15u) == 0 &&
            ((w[1] & 3u) == 1u || (w[2] & 3u) == 1u || (w[3] & 3u) == 1u)) return 1;
        off += 16u;
        if ((w[1] & 3u) == 2u || (w[2] & 3u) == 2u || (w[3] & 3u) == 2u) off += 16u;   /* an inline constant */
        if (w[0] & 1u) return 0;
    }
    return 1;
}

/* Divide each read of input.position in the text by the scale. The count of
 * reads, or -1 when the text does not fit. */
static inline int rsx_fp_apply_wpos_scale(char* hlsl, uint32_t hlsl_size, rsx_res_scale scale)
{
    static const char read[] = "input.position";
    char part[96];
    const int length = snprintf(part, sizeof part, "(input.position*float4(%u.0/%u.0,%u.0/%u.0,1,1))",
                                scale.x.den, scale.x.num, scale.y.den, scale.y.num);
    if (length < 0 || (size_t)length >= sizeof part) return -1;
    const size_t from = sizeof read - 1, to = (size_t)length;
    size_t used = strlen(hlsl) + 1;
    int count = 0;
    for (char* p = hlsl; (p = strstr(p, read)) != NULL; p += to) {
        if (used + to - from > hlsl_size) return -1;
        memmove(p + to, p + from, used - (size_t)(p - hlsl) - from);
        memcpy(p, part, to);
        used += to - from;
        count++;
    }
    return count;
}
#endif
