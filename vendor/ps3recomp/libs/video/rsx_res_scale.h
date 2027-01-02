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
 * A scale has a ratio for each axis, because the pixels of a display of
 * another shape than the title's are not square for the title.
 *
 * Pure arithmetic: no D3D12, no Win32, no clock. */
#ifndef RSX_RES_SCALE_H
#define RSX_RES_SCALE_H
#include <stdint.h>
#include <stddef.h>
#include <string.h>

typedef struct { uint32_t num, den; } rsx_res_ratio;    /* host pixels num for pixels den of the title; 0/0 counts as 1/1 */
typedef struct { rsx_res_ratio x, y; } rsx_res_scale;   /* along a row, down a column */

static inline rsx_res_ratio rsx_res_ratio_of(uint64_t num, uint64_t den)   /* reduced */
{
    uint64_t a = num, b = den;
    while (b) { const uint64_t rest = a % b; a = b; b = rest; }
    const rsx_res_ratio r = {(uint32_t)(a ? num / a : 1u), (uint32_t)(a ? den / a : 1u)};
    return r;
}
static inline rsx_res_scale rsx_res_scale_even(rsx_res_ratio r) { const rsx_res_scale s = {r, r}; return s; }
static inline rsx_res_scale rsx_res_scale_one(void) { return rsx_res_scale_even(rsx_res_ratio_of(1, 1)); }
/* The scale of a target that lies on its side. */
static inline rsx_res_scale rsx_res_scale_turned(rsx_res_scale s) { const rsx_res_scale t = {s.y, s.x}; return t; }
static inline int rsx_res_scale_on(rsx_res_scale s) { return s.x.num != s.x.den || s.y.num != s.y.den; }
static inline int rsx_res_scale_same(rsx_res_scale a, rsx_res_scale b)
{ return a.x.num == b.x.num && a.x.den == b.x.den && a.y.num == b.y.num && a.y.den == b.y.den; }

/* "10/9": two numbers of up to four digits. 1: *out holds them, reduced. -1:
 * anything else, or less than a half or more than four; *out stays. */
static inline int rsx_res_ratio_parse(const char* text, rsx_res_ratio* out)
{
    uint32_t part[2] = {0, 0}, digits = 0;
    int side = 0;
    for (const char* p = text; *p; p++) {
        if (*p == '/' && !side && digits) { side = 1; digits = 0; continue; }
        if (*p < '0' || *p > '9' || ++digits > 4) return -1;
        part[side] = part[side] * 10u + (uint32_t)(*p - '0');
    }
    if (!part[1] || part[0] * 2u < part[1] || part[0] > part[1] * 4u) return -1;
    *out = rsx_res_ratio_of(part[0], part[1]);
    return 1;
}

/* "1", "1.5", "2", "0.75": a multiple of 0.25 from 0.5 to 4, so that the sides
 * of a display (multiples of 4) stay whole. "10/9": another ratio, for a screen
 * with other lines: 800 for the 720 of the title. 1: *out holds it, reduced.
 * 0: unset or empty, *out is one. -1: anything else, *out is one. */
static inline int rsx_res_scale_parse(const char* text, rsx_res_ratio* out)
{
    *out = rsx_res_ratio_of(1, 1);
    if (!text || !*text) return 0;
    if (strchr(text, '/')) return rsx_res_ratio_parse(text, out);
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
    *out = rsx_res_ratio_of(hundredths, 100u);
    return 1;
}

/* RSX_SHADOW_SCALE takes "off" too: the title draws nothing into its shadow maps, which its own module looks after. They
 * keep their size then. */
static inline const char* rsx_res_scale_shadow_text(const char* text) { return text && !strcmp(text, "off") ? "1" : text; }

/* A size of the title in host pixels: to the nearest pixel, at least one. */
static inline uint32_t rsx_res_scale_px(rsx_res_ratio r, uint32_t v)
{
    if (r.num == r.den) return v;
    const uint64_t p = ((uint64_t)v * r.num * 2u + r.den) / ((uint64_t)r.den * 2u);
    return v && !p ? 1u : (uint32_t)p;
}

/* The scissor of a viewport: every pixel that the viewport touches. */
static inline int32_t rsx_res_scale_floor(float edge) { const int32_t i = (int32_t)edge; return (float)i > edge ? i - 1 : i; }
static inline int32_t rsx_res_scale_ceil(float edge) { const int32_t i = (int32_t)edge; return (float)i < edge ? i + 1 : i; }

static inline float rsx_res_scale_factor(rsx_res_ratio r) { return r.den ? (float)r.num / (float)r.den : 1.0f; }

/* The scale in 24 bits, never 0: a part of a pipeline key. */
static inline uint32_t rsx_res_scale_key(rsx_res_scale s)
{
    const uint32_t word[4] = {s.x.num, s.x.den, s.y.num, s.y.den};
    uint32_t hash = 2166136261u;
    for (int i = 0; i < 16; i++) hash = (hash ^ (word[i / 4] >> i % 4 * 8 & 255u)) * 16777619u;
    hash = (hash >> 24 ^ hash) & 0xFFFFFFu;
    return hash ? hash : 1u;
}

/* A target of w x h on a display of dw x dh. 1: a part of the picture, as the
 * display shows it. 2: the same on its side. 0: no part of it. */
static inline int rsx_res_scale_picture(uint32_t w, uint32_t h, uint32_t dw, uint32_t dh)
{
    if ((w == dw || w == dw * 2u) && (h == dh || h == dh * 2u)) return 1;
    if ((w == dh || w == dh * 2u) && (h == dw || h == dw * 2u)) return 2;
    return 0;
}

/* The scale s of a target of the picture without the samples of the title: it draws two samples a pixel as two pixels
 * side by side, w for each `side` of the display. With half the host pixels each pair is one pixel. The pass of the
 * title that merges the pairs then reads this pixel twice, so the picture that follows is the same but for its edges. */
static inline rsx_res_scale rsx_res_scale_single(rsx_res_scale s, uint32_t w, uint32_t h, uint32_t side_w, uint32_t side_h)
{
    if (w == side_w * 2u) s.x = rsx_res_ratio_of(s.x.num, (uint64_t)s.x.den * 2u);
    if (h == side_h * 2u) s.y = rsx_res_ratio_of(s.y.num, (uint64_t)s.y.den * 2u);
    return s;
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

/* A side of size pixels of the title has host pixels. The copy to guest memory
 * takes, for each pixel of the title, the host pixel at its centre. The first
 * fill of a target gives each host pixel the pixel of the title under its
 * centre. A fill and a copy after it return the bytes. */
static inline uint32_t rsx_res_scale_pick_at(uint32_t size, uint32_t host, uint32_t v)
{
    return (uint32_t)(((uint64_t)v * 2u + 1u) * host / ((uint64_t)size * 2u));
}
static inline uint32_t rsx_res_scale_spread_at(uint32_t size, uint32_t host, uint32_t p)
{
    return (uint32_t)(((uint64_t)p * 2u + 1u) * size / ((uint64_t)host * 2u));
}

/* host: the target of w x h pixels of the title at the scale s, bpp bytes a
 * pixel. guest: the first copy_w pixels of each of its h rows, same bpp.
 * 0, or -1 when a row does not fit. */
static inline int rsx_res_scale_pick_rows(void* guest, size_t guest_pitch, const void* host, size_t host_pitch,
                                          uint32_t w, uint32_t copy_w, uint32_t h, uint32_t bpp, rsx_res_scale s)
{
    const uint32_t pw = rsx_res_scale_px(s.x, w), ph = rsx_res_scale_px(s.y, h);
    if (!guest || !host || !copy_w || copy_w > w || !h || !bpp || guest_pitch < (size_t)copy_w * bpp ||
        host_pitch < (size_t)pw * bpp) return -1;
    for (uint32_t y = 0; y < h; y++) {
        const unsigned char* from = (const unsigned char*)host + (size_t)rsx_res_scale_pick_at(h, ph, y) * host_pitch;
        unsigned char* to = (unsigned char*)guest + (size_t)y * guest_pitch;
        for (uint32_t x = 0; x < copy_w; x++)
            memcpy(to + (size_t)x * bpp, from + (size_t)rsx_res_scale_pick_at(w, pw, x) * bpp, bpp);
    }
    return 0;
}
static inline int rsx_res_scale_spread_rows(void* host, size_t host_pitch, const void* guest, size_t guest_pitch,
                                            uint32_t w, uint32_t h, uint32_t bpp, rsx_res_scale s)
{
    const uint32_t pw = rsx_res_scale_px(s.x, w), ph = rsx_res_scale_px(s.y, h);
    if (!guest || !host || !w || !h || !bpp || guest_pitch < (size_t)w * bpp ||
        host_pitch < (size_t)pw * bpp) return -1;
    for (uint32_t y = 0; y < ph; y++) {
        const unsigned char* from = (const unsigned char*)guest + (size_t)rsx_res_scale_spread_at(h, ph, y) * guest_pitch;
        unsigned char* to = (unsigned char*)host + (size_t)y * host_pitch;
        for (uint32_t x = 0; x < pw; x++)
            memcpy(to + (size_t)x * bpp, from + (size_t)rsx_res_scale_spread_at(w, pw, x) * bpp, bpp);
    }
    return 0;
}
#endif
