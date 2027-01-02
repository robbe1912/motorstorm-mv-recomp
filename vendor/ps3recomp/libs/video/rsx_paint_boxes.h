/* Which pixels of a colour target have changed: a short list of boxes that
 * covers every one of them, and some more.
 *
 * A draw that samples its own target reads a copy of it. The copy stays from
 * draw to draw, so it only needs the pixels that were written since the last
 * one. A few boxes are enough: each of the draws in question paints small
 * marks into a large map.
 *
 * Pure arithmetic: no D3D12, no Win32, no clock. */
#ifndef RSX_PAINT_BOXES_H
#define RSX_PAINT_BOXES_H
#include <stdint.h>

typedef struct { uint16_t x0, y0, x1, y1; } rsx_paint_box;   /* right and bottom are outside */
#define RSX_PAINT_DRAW_BOXES 6u      /* of one draw */
#define RSX_PAINT_TARGET_BOXES 16u   /* of a target since its last copy */
/* A box more costs a copy command. Up to so many pixels nobody needs are
 * cheaper than that. */
#define RSX_PAINT_SPARE 4096u

static inline uint32_t rsx_paint_area(rsx_paint_box b)
{ return (uint32_t)(b.x1 - b.x0) * (uint32_t)(b.y1 - b.y0); }

static inline rsx_paint_box rsx_paint_join(rsx_paint_box a, rsx_paint_box b)
{
    const rsx_paint_box r = { a.x0 < b.x0 ? a.x0 : b.x0, a.y0 < b.y0 ? a.y0 : b.y0,
                              a.x1 > b.x1 ? a.x1 : b.x1, a.y1 > b.y1 ? a.y1 : b.y1 };
    return r;
}

/* Adds a box to the list of *count boxes with places for `room`. The box that
 * grows the least takes it, when that costs little or no place is left. */
static inline void rsx_paint_add(rsx_paint_box* list, uint32_t* count, uint32_t room, rsx_paint_box b)
{
    uint32_t best = 0, least = UINT32_MAX;
    if (b.x0 >= b.x1 || b.y0 >= b.y1) return;
    for (uint32_t i = 0; i < *count; i++) {
        const uint32_t more = rsx_paint_area(rsx_paint_join(list[i], b)) - rsx_paint_area(list[i]);
        if (more < least) { least = more; best = i; }
    }
    if (*count && (*count >= room || least <= rsx_paint_area(b) + RSX_PAINT_SPARE)) list[best] = rsx_paint_join(list[best], b);
    else list[(*count)++] = b;
}

/* The box of the pixels with a centre in [left, right] x [top, bottom], one
 * more on each side for a host that rounds in another way, inside a target of
 * w x h (each at most 65535). Empty when nothing is inside. The four edges
 * are finite. */
static inline rsx_paint_box rsx_paint_box_of(double left, double top, double right, double bottom, uint32_t w, uint32_t h)
{
    rsx_paint_box b = {0, 0, 0, 0};
    left -= 1.0; top -= 1.0; right += 1.0; bottom += 1.0;
    if (left < 0.0) left = 0.0;
    if (top < 0.0) top = 0.0;
    if (right > (double)w) right = (double)w;
    if (bottom > (double)h) bottom = (double)h;
    if (right <= left || bottom <= top) return b;
    b.x0 = (uint16_t)left;
    b.y0 = (uint16_t)top;
    b.x1 = (uint16_t)((double)(uint32_t)right < right ? (uint32_t)right + 1u : (uint32_t)right);
    b.y1 = (uint16_t)((double)(uint32_t)bottom < bottom ? (uint32_t)bottom + 1u : (uint32_t)bottom);
    return b;
}
#endif
