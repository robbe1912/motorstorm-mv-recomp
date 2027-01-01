/* The scale of the render targets: RSX_RES_SCALE and RSX_SHADOW_SCALE.
 *
 * The title keeps its sizes. Its registers, its texture sizes and its memory
 * know nothing of the scale; only the host resource of a scaled target is
 * larger. What is given in pixels follows the target: the viewport, the
 * scissor, the window position that a fragment program reads, and the copies
 * between the target and guest memory. Texture coordinates need no change:
 * they are fractions of the texture.
 *
 * Two groups of targets have a scale each:
 *   - the picture: the display buffer and each target with the sides of the
 *     display, also turned by 90 degrees, also with two samples a pixel;
 *   - the shadow maps.
 * All others keep the size of the title: blur and exposure chains, whose
 * programs step in texels, height maps, and the surfaces that the title reads
 * back. Passes that share a depth buffer need one scale, so the size of the
 * picture decides first.
 *
 * Pure arithmetic: no D3D12, no Win32, no clock. */
#ifndef RSX_RES_SCALE_H
#define RSX_RES_SCALE_H
#include <stdint.h>
#include <stddef.h>
#include <string.h>

typedef struct { uint32_t num, den; } rsx_res_scale;   /* host pixels num for guest pixels den */

static inline rsx_res_scale rsx_res_scale_one(void) { rsx_res_scale s = {1u, 1u}; return s; }
static inline int rsx_res_scale_on(rsx_res_scale s) { return s.num != s.den; }
static inline int rsx_res_scale_same(rsx_res_scale a, rsx_res_scale b) { return a.num == b.num && a.den == b.den; }

/* A scale of q / 4, reduced. */
static inline rsx_res_scale rsx_res_scale_of(uint32_t q)
{
    rsx_res_scale s = {q, 4u};
    while (!(s.num & 1u) && !(s.den & 1u)) { s.num /= 2u; s.den /= 2u; }
    return s;
}

/* "1", "1.5", "2", "0.75": a multiple of 0.25 from 0.5 to 4, so that the sides
 * of a display (multiples of 4) stay whole. 1: *out holds it, reduced.
 * 0: unset or empty, *out is one. -1: anything else, *out is one. */
static inline int rsx_res_scale_parse(const char* text, rsx_res_scale* out)
{
    *out = rsx_res_scale_one();
    if (!text || !*text) return 0;
    uint32_t hundredths = 0, digits = 0, decimals = 0;
    int point = 0;
    for (const char* p = text; *p; p++) {
        if (*p == '.' && !point) { point = 1; continue; }
        if (*p < '0' || *p > '9' || digits == 4 || (point && decimals == 2)) return -1;
        hundredths = hundredths * 10u + (uint32_t)(*p - '0');
        digits++;
        decimals += (uint32_t)point;
    }
    if (!digits || (point && !decimals)) return -1;
    for (; decimals < 2; decimals++) hundredths *= 10u;
    if (hundredths < 50u || hundredths > 400u || hundredths % 25u) return -1;
    *out = rsx_res_scale_of(hundredths / 25u);
    return 1;
}

/* A size of the title in host pixels: to the nearest pixel, at least one. A
 * record that nobody has filled yet (0/0) counts as one. */
static inline uint32_t rsx_res_scale_px(rsx_res_scale s, uint32_t v)
{
    if (!rsx_res_scale_on(s)) return v;
    const uint64_t p = ((uint64_t)v * s.num * 2u + s.den) / ((uint64_t)s.den * 2u);
    return v && !p ? 1u : (uint32_t)p;
}

/* The scissor of a viewport: every pixel that the viewport touches. */
static inline int32_t rsx_res_scale_floor(float edge) { const int32_t i = (int32_t)edge; return (float)i > edge ? i - 1 : i; }
static inline int32_t rsx_res_scale_ceil(float edge) { const int32_t i = (int32_t)edge; return (float)i < edge ? i + 1 : i; }

static inline float rsx_res_scale_factor(rsx_res_scale s) { return (float)s.num / (float)s.den; }

/* The scale in quarters, 2 to 16: a part of a pipeline key. */
static inline uint32_t rsx_res_scale_quarters(rsx_res_scale s) { return s.num * 4u / s.den; }

/* 1 for a target of the picture on a display of dw x dh. */
static inline int rsx_res_scale_picture(uint32_t w, uint32_t h, uint32_t dw, uint32_t dh)
{
    const int w_side = w == dw || w == dh || w == dw * 2u || w == dh * 2u;
    const int h_side = h == dw || h == dh || h == dw * 2u || h == dh * 2u;
    return w_side && h_side && w != h;
}

/* 1 for a shadow map. Its passes draw depth only and name the depth buffer as
 * their colour target too. So do a depth pass ahead of the scene and passes
 * that use no depth buffer at all (blur chains, height maps, the resolve of the
 * picture), so a shadow map is also a square of 512 pixels or more, and its
 * colour format has the four bytes a pixel of its depth. */
static inline int rsx_res_scale_shadow(uint32_t w, uint32_t h, uint32_t format, uint32_t colour, uint32_t depth)
{
    return colour == depth && w == h && w >= 512u && (format & 31u) == 8u;   /* A8R8G8B8 */
}

/* The copy to guest memory takes, for each pixel of the title, the host pixel
 * at its centre. The first fill of a target gives each host pixel the pixel of
 * the title under its centre. A fill and a copy after it return the bytes. */
static inline uint32_t rsx_res_scale_pick_at(rsx_res_scale s, uint32_t v)
{
    return (uint32_t)(((uint64_t)v * 2u + 1u) * s.num / ((uint64_t)s.den * 2u));
}
static inline uint32_t rsx_res_scale_spread_at(rsx_res_scale s, uint32_t p, uint32_t size)
{
    const uint64_t v = ((uint64_t)p * 2u + 1u) * s.den / ((uint64_t)s.num * 2u);
    return v < size ? (uint32_t)v : size - 1u;
}

/* host: rsx_res_scale_px(w) x rsx_res_scale_px(h) pixels of bpp bytes.
 * guest: w x h pixels of the same bpp. 0, or -1 when a row does not fit. */
static inline int rsx_res_scale_pick_rows(void* guest, size_t guest_pitch, const void* host, size_t host_pitch,
                                          uint32_t w, uint32_t h, uint32_t bpp, rsx_res_scale s)
{
    if (!guest || !host || !w || !h || !bpp || guest_pitch < (size_t)w * bpp ||
        host_pitch < (size_t)rsx_res_scale_px(s, w) * bpp) return -1;
    for (uint32_t y = 0; y < h; y++) {
        const unsigned char* from = (const unsigned char*)host + (size_t)rsx_res_scale_pick_at(s, y) * host_pitch;
        unsigned char* to = (unsigned char*)guest + (size_t)y * guest_pitch;
        for (uint32_t x = 0; x < w; x++)
            memcpy(to + (size_t)x * bpp, from + (size_t)rsx_res_scale_pick_at(s, x) * bpp, bpp);
    }
    return 0;
}
static inline int rsx_res_scale_spread_rows(void* host, size_t host_pitch, const void* guest, size_t guest_pitch,
                                            uint32_t w, uint32_t h, uint32_t bpp, rsx_res_scale s)
{
    const uint32_t pw = rsx_res_scale_px(s, w), ph = rsx_res_scale_px(s, h);
    if (!guest || !host || !w || !h || !bpp || guest_pitch < (size_t)w * bpp ||
        host_pitch < (size_t)pw * bpp) return -1;
    for (uint32_t y = 0; y < ph; y++) {
        const unsigned char* from = (const unsigned char*)guest + (size_t)rsx_res_scale_spread_at(s, y, h) * guest_pitch;
        unsigned char* to = (unsigned char*)host + (size_t)y * host_pitch;
        for (uint32_t x = 0; x < pw; x++)
            memcpy(to + (size_t)x * bpp, from + (size_t)rsx_res_scale_spread_at(s, x, w) * bpp, bpp);
    }
    return 0;
}
#endif
