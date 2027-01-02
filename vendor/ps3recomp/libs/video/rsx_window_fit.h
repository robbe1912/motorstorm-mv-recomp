/* Where the picture goes in the window, and how many pixels it is drawn with.
 *
 * The picture has a shape: the one of the title's display, or another one that
 * the user chose. The window has any size. The picture takes the largest
 * rectangle of its shape, centred; the rest of the window is black. A window
 * that misses the shape by less than 3 % is filled: the screens sold as 21:9
 * have 64:27, 43:18 or 12:5.
 *
 * Pure arithmetic: no D3D12, no Win32, no clock. */
#ifndef RSX_WINDOW_FIT_H
#define RSX_WINDOW_FIT_H
#include <stdint.h>
#include "rsx_res_scale.h"

typedef struct { uint32_t w, h; } rsx_window_shape;        /* 0:0 is the shape of the title's display */
typedef struct { uint32_t x, y, w, h; } rsx_window_rect;
typedef enum { RSX_WINDOWED, RSX_BORDERLESS, RSX_EXCLUSIVE } rsx_window_mode;

/* 1: *out holds the mode. 0: unset or empty, *out is RSX_WINDOWED. -1: anything
 * else, *out is RSX_WINDOWED. */
static inline int rsx_window_mode_parse(const char* text, rsx_window_mode* out)
{
    static const char* const names[] = {"windowed", "borderless", "exclusive"};
    *out = RSX_WINDOWED;
    if (!text || !*text) return 0;
    for (int i = 0; i < 3; i++)
        if (!strcmp(text, names[i])) { *out = (rsx_window_mode)i; return 1; }
    return -1;
}

/* "21:9": a shape from 5:4 to 4:1, each number at most 9999. 1: *out holds it.
 * 0: unset or empty, *out is 0:0. -1: anything else, *out is 0:0. */
static inline int rsx_window_shape_parse(const char* text, rsx_window_shape* out)
{
    uint32_t part[2] = {0, 0}, digits = 0;
    int side = 0;
    out->w = out->h = 0;
    if (!text || !*text) return 0;
    for (const char* p = text; *p; p++) {
        if (*p == ':' && !side && digits) { side = 1; digits = 0; continue; }
        if (*p < '0' || *p > '9' || ++digits > 4) return -1;
        part[side] = part[side] * 10u + (uint32_t)(*p - '0');
    }
    if (!side || !part[1] || part[0] * 4u < part[1] * 5u || part[0] > part[1] * 4u) return -1;
    out->w = part[0];
    out->h = part[1];
    return 1;
}

/* 1 when the shape is another one than that of a display of w x h. */
static inline int rsx_window_shape_other(rsx_window_shape shape, uint32_t w, uint32_t h)
{
    return shape.h && shape.w * h != shape.h * w;
}

static inline uint32_t rsx_window_part(uint32_t length, uint32_t num, uint32_t den)   /* to the nearest pixel, at least one */
{
    const uint64_t part = ((uint64_t)length * num * 2u + den) / ((uint64_t)den * 2u);
    return part ? (uint32_t)part : 1u;
}

/* The picture of the shape in a window of w x h. */
static inline rsx_window_rect rsx_window_fit(uint32_t w, uint32_t h, rsx_window_shape shape)
{
    rsx_window_rect r = {0, 0, w, h};
    const uint64_t window = (uint64_t)w * shape.h, picture = (uint64_t)h * shape.w;
    const uint64_t most = window > picture ? window : picture, less = window > picture ? picture : window;
    if (!most || (most - less) * 100u < most * 3u) return r;
    if (window > picture) r.w = rsx_window_part(h, shape.w, shape.h);
    else r.h = rsx_window_part(w, shape.h, shape.w);
    r.x = (w - r.w) / 2u;
    r.y = (h - r.h) / 2u;
    return r;
}

/* The client of a window with the shape at `lines` lines, or smaller: at most
 * room_w x room_h. */
static inline rsx_window_rect rsx_window_client(uint32_t lines, rsx_window_shape shape, uint32_t room_w, uint32_t room_h)
{
    rsx_window_rect r = {0, 0, 0, lines < room_h ? lines : room_h};
    if (!r.h) r.h = 1;
    r.w = rsx_window_part(r.h, shape.w, shape.h);
    if (room_w && r.w > room_w) {
        r.w = room_w;
        r.h = rsx_window_part(room_w, shape.h, shape.w);
    }
    return r;
}

/* The scale of a target of the picture. The lines of the title's display of
 * w x h get the factor res, to the nearest whole line: each target takes its
 * size from that number of lines, so the one with two samples a pixel has
 * exactly twice as many as the one it is resolved to. The columns get the
 * factor too, or, in a picture of another shape and where that is no whole
 * number, as many as make the pixels square in the rectangle that the window
 * shows: an even number, for the same reason. */
static inline rsx_res_scale rsx_window_picture_scale(rsx_res_ratio res, uint32_t w, uint32_t h, rsx_window_rect shown, int other)
{
    rsx_res_scale scale = rsx_res_scale_even(res);
    const uint32_t lines = rsx_res_scale_px(res, h);
    if (h) scale.y = rsx_res_ratio_of(lines, h);
    if ((other || (uint64_t)w * res.num % res.den) && shown.w && shown.h) {
        const uint64_t num = (uint64_t)lines * shown.w, den = shown.h;
        const uint64_t columns = (num + den) / (den * 2u) * 2u;
        scale.x = rsx_res_ratio_of(columns ? columns : 2u, w);
    }
    return scale;
}
#endif
