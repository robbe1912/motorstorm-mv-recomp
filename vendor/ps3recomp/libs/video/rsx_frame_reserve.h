/* GCM_FLIP_LIMIT_RESERVE=<1 to 3>: finished frames wait for their turn.
 *
 * GCM_FLIP_LIMIT_FPS=N alone holds a frame that comes early, and nothing helps
 * a frame that comes late: the title starts its next frame only when the screen
 * gets this one, so one slow frame is one frame that stays too long. On a Steam
 * Deck a race needs 25 ms a frame on average and more than 33 ms for 3 % of the
 * frames, and each of them was visible at 30 frames a second.
 *
 * With the reserve the title may be ahead. When the refresh rate of the screen
 * is 1 to 4 times N, each frame is shown for that many refreshes, and up to so
 * many finished frames wait in the queue of the swap chain. The limit then holds
 * the title only while that queue is full. A slow frame uses up the reserve, and
 * the screen shows an even picture as long as the mean is below 1 / N s. The
 * price is the time that a frame waits: at most the reserve times 1 / N s more
 * between the pad and the screen.
 *
 * This file holds the parts without DXGI: which rates have a reserve, the
 * count of the turns that came without a new frame, and the signs of a screen
 * that runs at another rate than it reports. */
#ifndef RSX_FRAME_RESERVE_H
#define RSX_FRAME_RESERVE_H
#include <stdint.h>

#define RSX_RESERVE_MOST 3u       /* finished frames that may wait */
#define RSX_RESERVE_INTERVALS 4u  /* the longest sync interval of a DXGI present */

/* The value of the switch: 0 when it is not set or 0, 1 to 3, or -1. */
static inline int rsx_reserve_parse(const char* value)
{
    if (!value || !value[0] || (value[0] == '0' && !value[1])) return 0;
    if (value[1] || value[0] < '1' || value[0] > '0' + (int)RSX_RESERVE_MOST) return -1;
    return value[0] - '0';
}

/* The refreshes that show one frame at `fps` frames a second on a screen with
 * `refresh` Hz, or 0 when no whole number from 1 to 4 comes within 2 %.
 * Windows tells whole Hz: 59.94 Hz is 59 or 60. */
static inline unsigned rsx_reserve_interval(unsigned refresh, unsigned fps)
{
    const unsigned n = fps ? (refresh + fps / 2u) / fps : 0u;
    if (n < 1u || n > RSX_RESERVE_INTERVALS) return 0;
    const unsigned shown = n * fps, off = refresh > shown ? refresh - shown : shown - refresh;
    return off * 50u <= shown ? n : 0u;
}

/* The turns of the screen, from the times at which the frames went into the
 * queue: a frame is shown one period after the frame before it, or when it
 * comes, if that is later. Such a turn had no new frame. */
typedef struct {
    uint64_t turn_ns;     /* the turn of the last frame */
    uint64_t period_ns;
    uint64_t frames, late;
    unsigned full;        /* so many frames in a row had to wait for their place */
    uint64_t full_from_ns, full_last_ns;   /* the first of them, and the last frame */
    int doubts;           /* spans in a row with another rate: more than 0 faster, less slower */
} rsx_reserve_turns;

#define RSX_RESERVE_LATE_NS 1000000ull       /* a refresh takes longer than this to miss */
#define RSX_RESERVE_PAUSE_NS 1000000000ull   /* a load or a menu, not a late frame */

/* Returns 1 for a late frame. */
static inline int rsx_reserve_frame(rsx_reserve_turns* t, uint64_t now_ns, uint64_t period_ns)
{
    const uint64_t turn = t->turn_ns + period_ns;
    const int first = !t->frames || t->period_ns != period_ns || now_ns > turn + RSX_RESERVE_PAUSE_NS;
    const int late = !first && now_ns > turn + RSX_RESERVE_LATE_NS;
    t->turn_ns = first || now_ns > turn ? now_ns : turn;
    if (t->period_ns != period_ns) t->full = 0, t->doubts = 0;
    t->period_ns = period_ns;
    t->frames++;
    t->late += (uint64_t)late;
    return late;
}

/* A compositor can report one refresh rate and show the frames at another. The
 * reserve would then run the title too fast or too slow, because the swap chain
 * sets the pace. The rate shows while the title is ahead: each frame `waited`
 * for its place then, and a place gets free when the screen takes a frame. So
 * RSX_RESERVE_SPAN such frames in a row take as many turns of the screen. Less
 * than 24 of 25 parts of that time is a faster screen, more than 26 a slower
 * one: 114 Hz for 120, but not 143.86 Hz for 144. Returns 1 for faster and -1 for slower when RSX_RESERVE_DOUBTS spans
 * in a row say the same, else 0.
 *
 * One span is not enough: vkd3d-proton takes the first nine frames after a pause
 * at one refresh each, whatever interval they have, and keeps the pace after that.
 * And a screen of 59.94 Hz that reports 60, or one of 90.06 Hz that reports 90,
 * runs at its rate.
 *
 * To be called after rsx_reserve_frame. It also brings the turn back to the
 * screen: a frame that waited is shown after those in the queue, `reserve`
 * periods from now at most. Without that the small difference between the two
 * clocks would add up, and a late frame would pass for one in time. */
#define RSX_RESERVE_SPAN 30u
#define RSX_RESERVE_DOUBTS 4
static inline int rsx_reserve_wrong_rate(rsx_reserve_turns* t, uint64_t now_ns, unsigned reserve, int waited)
{
    const uint64_t most = now_ns + reserve * t->period_ns, since = now_ns - t->full_last_ns;
    t->full_last_ns = now_ns;
    if (!waited) { t->full = 0; t->doubts = 0; return 0; }
    if (t->turn_ns > most) t->turn_ns = most;
    /* The first of a span. The machine can also have slept, or its screen. */
    if (!t->full || since > RSX_RESERVE_INTERVALS * t->period_ns) {
        t->full = 1;
        t->full_from_ns = now_ns;
        return 0;
    }
    if (t->full++ < RSX_RESERVE_SPAN) return 0;
    const uint64_t took = now_ns - t->full_from_ns, due = RSX_RESERVE_SPAN * t->period_ns;
    t->full = 1;
    t->full_from_ns = now_ns;
    const int rate = took * 25u < due * 24u ? 1 : took * 25u > due * 26u ? -1 : 0;
    t->doubts = rate && (t->doubts > 0) == (rate > 0) ? t->doubts + rate : rate;
    return t->doubts >= RSX_RESERVE_DOUBTS || t->doubts <= -RSX_RESERVE_DOUBTS ? rate : 0;
}
#endif
