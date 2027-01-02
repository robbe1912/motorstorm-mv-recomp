/* Runs the production vertex helper threads next to a plain conversion
 * (scripts/check_rsx_vertex_worker.py). Array draws go through
 * vertex_worker_slot/push, indexed draws through vc_fill_queue of the backend. */
#ifdef _WIN32
#include <windows.h>
#else
#include "win32_compat.h"
#include <xmmintrin.h>
#define _aligned_malloc(size, align) aligned_alloc(align, size)
#endif
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "rsx_commands.h"
#include "rsx_index_strip.h"
#include "rsx_vertex_fetch.h"

#define GUEST_BYTES (4u << 20)   /* the vertex arrays */
#define INDEX_BYTES (4u << 20)   /* the indices behind them */
static u8 s_guest[GUEST_BYTES + INDEX_BYTES];
u8* vm_base = s_guest;
void (*g_rsx_before_progress)(int what);

u32 cellGcmResolveLocated(int local, u32 offset) { (void)local; return offset & (GUEST_BYTES - 1u); }
u32 cellGcmResolveOffset(u32 offset) { return cellGcmResolveLocated(0, offset); }
static double perf_now(void)
{
    LARGE_INTEGER t, f;
    QueryPerformanceCounter(&t);
    QueryPerformanceFrequency(&f);
    return (double)t.QuadPart / (double)f.QuadPart;
}

/* While the gate is closed a helper stops at the first fetch of its job, so
 * the queue fills up for certain. */
static _Atomic u32 s_gate;
static DWORD s_main_thread;
static void at_gate(void)
{
    if (GetCurrentThreadId() != s_main_thread) while (atomic_load(&s_gate)) Sleep(0);
}
#define rsx_fetch_vertex_plan(...) (at_gate(), (rsx_fetch_vertex_plan)(__VA_ARGS__))
#define rsx_fetch_vertex_plan_range(...) (at_gate(), (rsx_fetch_vertex_plan_range)(__VA_ARGS__))
#include "rsx_vertex_worker.inc"

enum { SLOTS = 4, MAX_COUNT = 800, DRAWS = 600, MAX_INDEX = 1500 };
/* What vc_fill_queue takes from the backend. */
typedef rsx_vertex_value VPSlot;
static const struct { u32 count; u8 slot[16]; } s_vp_layout = { SLOTS, { 0, 1, 2, 3 } };
static struct { rsx_index_strip cursor; } s_vc_io;
static u64 s_req_verts, s_req_draws;
#include "vc_fill_queue.inc"

static u32 s_random = 0x1234567u;
static u32 rnd(u32 n)
{
    s_random ^= s_random << 13; s_random ^= s_random >> 17; s_random ^= s_random << 5;
    return s_random % n;
}
static void fill_guest(void)
{
    /* Bytes that no vertex type turns into a NaN: high bytes of floats stay small. */
    for (u32 i = 0; i < GUEST_BYTES; i += 4) {
        const u32 v = rnd(0xFFFFFFFFu) & 0x3F7F3F7Fu;
        memcpy(s_guest + i, &v, 4);
    }
}

static void random_state(rsx_state* st, int live_type)
{
    static const u32 types[] = { 1, 2, 4, 5, 7 };
    memset(st, 0, sizeof *st);
    for (u32 a = 0; a < SLOTS; a++) {
        rsx_vertex_attrib* v = &st->vertex_attribs[a];
        v->enabled = 1;
        v->offset = rnd(1u << 20) * 2u;
        v->stride = 16u + 4u * rnd(8);
        v->size = 1u + rnd(4);
        v->type = types[rnd(5)];
        v->frequency = rnd(3) ? 0 : 4;
    }
    if (live_type) st->vertex_attribs[1].type = 0;
}

/* Fetch each source once. Check both triangles independently of the worker. */
static int check_quads(u32 width, u32 quads)
{
    static const u8 slots[16] = {0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15};
    static const u8 order[6] = {0, 1, 2, 0, 2, 3};
    RSX_VPLAN_ALIGN16 rsx_vertex_value src[13 * 4 * 16], dst[13 * 6 * 16];
    static rsx_state state;
    random_state(&state, 0);
    for (u32 a = SLOTS; a < width; ++a) {
        state.vertex_attribs[a] = state.vertex_attribs[0];
        state.vertex_attribs[a].offset += a * 4096;
    }
    rsx_vertex_fetch_plan plan;
    rsx_vertex_fetch_plan_init(&plan, &state, slots, width);
    rsx_fetch_vertex_plan_range(&plan, 3, quads * 4, width, src, 0);
    for (u32 pass = 0; pass <= (quads * 4 >= VW_MIN_VERTICES); ++pass) {
        memset(dst, 0xAA, sizeof dst);
        if (!pass) {
            if (vp_expand_quads(&plan, 3, quads, width, dst) != quads * 6) return 0;
        } else {
            VertexJob* job = vertex_worker_slot(quads * 4);
            if (!job) return 0;
            job->plan = plan;
            job->first = 3; job->count = quads * 4; job->nslots = width;
            job->kind = VW_QUADS; job->out = dst;
            const u32 target = atomic_load(&s_vw.tail) + 1u;
            vertex_worker_push(job);
            /* A drain can run the job here. Let the helper finish it instead. */
            if (atomic_load(&s_vw.tail) != target) return 0;
            const double deadline = perf_now() + 1.0;
            while (atomic_load(&s_vw.done) != target) {
                if (perf_now() >= deadline) return 0;
                Sleep(1);
            }
        }
        for (u32 i = 0; i < quads * 6; ++i) {
            const u32 index = 4 * (i / 6) + order[i % 6];
            if (memcmp(dst + i * width, src + index * width, width * sizeof *src)) return 0;
        }
    }
    return 1;
}

typedef struct {
    rsx_state state;
    rsx_vertex_value* out;
    rsx_vertex_value* want;
    u32 vertices, first, count;
    int kind, index32, restarts, begins;   /* begins: a new strip, not the rest of one */
    const u8* index;
} Draw;

#define ROOM ((size_t)3u * MAX_COUNT * SLOTS)
#define VALUES ((size_t)4u << 20)
static rsx_vertex_value* s_out;
static rsx_vertex_value* s_want;
static size_t s_used;
static u32 s_index_used;
static u32 s_stream[3 * MAX_COUNT];        /* all indices since the BEGIN */
static u32 s_stream_n;

static u8* put_index(u8* p, u32 v, int index32)
{
    if (index32) { *p++ = (u8)(v >> 24); *p++ = (u8)(v >> 16); }
    *p++ = (u8)(v >> 8);
    *p++ = (u8)v;
    return p;
}

/* An indexed draw and its vertices by the rule of the RSX, one fetch each:
 * triangle t of a strip has the indices t, t + 1, t + 2 with the first two
 * exchanged in every second one, a fan keeps its first index, the restart
 * index begins anew. The triangle belongs to the draw of its last index. */
static void make_indexed(Draw* d, const Draw* last)
{
    d->begins = d->kind == VW_LIST || !last || last->kind != d->kind || rnd(3) || s_stream_n > 2u * MAX_COUNT;
    if (d->begins) {
        s_stream_n = 0;
        d->index32 = rnd(4) == 0;
        d->restarts = rnd(3) != 0;
        d->state.restart_index = rnd(4) ? rnd(MAX_INDEX) : d->index32 ? 0xFFFFFFFFu : 0x10000u + rnd(MAX_INDEX);
    } else {
        d->index32 = last->index32;
        d->restarts = last->restarts;
        d->state.restart_index = last->state.restart_index;
    }
    u8* p = s_guest + GUEST_BYTES + s_index_used;
    const u32 begin = s_stream_n, restart = d->state.restart_index;
    d->index = p;
    for (u32 k = 0; k < d->count; k++) {
        u32 v = rnd(5) ? s_stream_n % MAX_INDEX : rnd(MAX_INDEX);
        if (d->restarts && restart < MAX_INDEX && rnd(12) == 0) v = restart;
        s_stream[s_stream_n++] = v;
        p = put_index(p, v, d->index32);
    }
    s_index_used += d->count * 4u;
    rsx_vertex_fetch_plan plan;
    rsx_vertex_fetch_plan_init(&plan, &d->state, s_vp_layout.slot, SLOTS);
    u32 start = d->kind == VW_LIST ? begin : 0u;
    for (u32 k = start; k < s_stream_n; k++) {
        u32 corner[3] = { s_stream[k], 0, 0 }, corners = 1;
        if (d->kind != VW_LIST) {
            if (d->restarts && s_stream[k] == restart) { start = k + 1u; continue; }
            if (k < begin || k - start < 2u) continue;
            const int turned = d->kind == VW_STRIP && ((k - start) & 1u);
            corner[0] = d->kind == VW_FAN ? s_stream[start] : s_stream[k - (turned ? 1u : 2u)];
            corner[1] = s_stream[k - (turned ? 2u : 1u)];
            corner[2] = s_stream[k];
            corners = 3;
        }
        for (u32 c = 0; c < corners; c++)
            rsx_fetch_vertex_plan(&plan, corner[c], SLOTS, d->want + (size_t)d->vertices++ * SLOTS);
    }
}

static void make_array(Draw* d)
{
    rsx_vertex_fetch_plan plan;
    rsx_vertex_fetch_plan_init(&plan, &d->state, s_vp_layout.slot, SLOTS);
    d->first = rnd(100);
    d->count &= ~3u;
    if (d->kind == VW_QUADS) d->vertices = vp_expand_quads(&plan, d->first, d->count / 4u, SLOTS, d->want);
    else {
        d->vertices = d->count;
        rsx_fetch_vertex_plan_range(&plan, d->first, d->count, SLOTS, d->want, 1);
    }
}

int main(void)
{
    static Draw draws[DRAWS];
    static rsx_state live;
    const char* const want_helpers = getenv("RSX_VERTEX_WORKER");
    u32 queued[5] = { 0 }, direct = 0, joined = 0, rounds = 0;
    s_main_thread = GetCurrentThreadId();
    if (!vertex_worker_on() || g_rsx_before_progress != vertex_worker_progress ||
        s_vw.helpers != (u32)atoi(want_helpers)) {
        fprintf(stderr, "FAIL %u helpers run, %s asked for\n", s_vw.helpers, want_helpers);
        return 1;
    }
    fill_guest();
    for (u32 width = 8; width <= 16; ++width)
        for (u32 quads = 4; quads <= 13; ++quads)
            if (!check_quads(width, quads)) {
                fprintf(stderr, "FAIL %u slots, %u quads\n", width, quads);
                return 1;
            }
    s_out = (rsx_vertex_value*)_aligned_malloc(VALUES * sizeof *s_out, 64);
    s_want = (rsx_vertex_value*)_aligned_malloc(VALUES * sizeof *s_want, 64);
    if (!s_out || !s_want) return 1;
    for (rounds = 0; rounds < 60u; rounds++) {
        const u32 most = rounds % 3u == 0u ? DRAWS : 1u + rnd(40);   /* more than the queue, or a few */
        u32 n = 0;
        fill_guest();
        s_used = 0; s_index_used = 0;
        while (n < most && s_used + ROOM <= VALUES) {
            Draw* d = &draws[n];
            random_state(&d->state, rnd(10) == 0);
            d->vertices = d->first = 0;
            d->count = VW_MIN_VERTICES + rnd(n % 8u ? 150u : MAX_COUNT - VW_MIN_VERTICES);
            d->kind = (int)rnd(5);
            d->out = s_out + s_used;
            d->want = s_want + s_used;
            if (d->kind >= VW_LIST) make_indexed(d, n && draws[n - 1u].kind >= VW_STRIP ? &draws[n - 1u] : NULL);
            else make_array(d);
            s_used += ((size_t)d->vertices * SLOTS + 3u) & ~(size_t)3u;
            n++;
        }
        memset(s_out, 0x5A, s_used * sizeof *s_out);
        atomic_store(&s_gate, most == DRAWS);
        for (u32 i = 0; i < n; i++) {
            const Draw* d = &draws[i];
            u32 emitted = d->vertices;
            int later = 0;
            live = d->state;
            if (d->kind >= VW_LIST) {
                if (d->begins) memset(&s_vc_io.cursor, 0, sizeof s_vc_io.cursor);
                else joined++;
                later = vc_fill_queue(&live, d->count, d->kind - VW_LIST, d->restarts, d->index,
                                      d->index32 ? 4u : 2u, d->out, &emitted);
                if (!later && d->kind != VW_LIST)      /* the caller converts and goes on with the strip */
                    (void)vp_strip_triangles(&s_vc_io.cursor, d->index, d->count, d->index32,
                                             d->kind == VW_FAN, d->restarts, d->state.restart_index);
            } else {
                VertexJob* job = vertex_worker_slot(d->count);
                if (job) {
                    rsx_vertex_fetch_plan_init(&job->plan, &live, s_vp_layout.slot, SLOTS);
                    job->first = d->first; job->count = d->count; job->nslots = SLOTS;
                    job->kind = d->kind; job->out = d->out;
                    vertex_worker_push(job);
                    later = 1;
                }
            }
            if (emitted != d->vertices) {
                fprintf(stderr, "FAIL round %u draw %u: %u vertices announced, %u wanted\n", rounds, i, emitted, d->vertices);
                return 1;
            }
            if (later) queued[d->kind]++;
            else {                                     /* the queue is full */
                memcpy(d->out, d->want, (size_t)d->vertices * SLOTS * sizeof *d->out);
                direct++;
            }
            memset(&live, 0, sizeof live);             /* the next draw sets its own state */
        }
        atomic_store(&s_gate, 0u);
        if (rounds % 4u == 1u) Sleep(20);              /* the helpers run all jobs and sleep */
        if (rounds % 4u == 1u && atomic_load(&s_vw.done) != atomic_load(&s_vw.tail)) {
            fprintf(stderr, "FAIL the helpers did not finish on their own\n");
            return 1;
        }
        g_rsx_before_progress(RSX_PROGRESS_LABEL);
        memset(s_guest, 0, sizeof s_guest);            /* the guest writes its arrays again */
        for (u32 i = 0; i < n; i++)
            if (memcmp(draws[i].out, draws[i].want, (size_t)draws[i].vertices * SLOTS * sizeof *draws[i].out)) {
                fprintf(stderr, "FAIL round %u draw %u of %u, kind %d, differs from the plain conversion\n",
                        rounds, i, n, draws[i].kind);
                return 1;
            }
    }
    for (u32 k = 0; k < 5u; k++)
        if (queued[k] < 200u) {
            fprintf(stderr, "FAIL only %u draws of kind %u were queued\n", queued[k], k);
            return 1;
        }
    if (direct < 1000u || !s_vw.direct || !s_vw.wakes || joined < 50u || !s_req_draws || !s_req_verts) {
        fprintf(stderr, "FAIL coverage direct=%u live=%llu wakes=%llu joined=%u\n", direct,
                (unsigned long long)s_vw.direct, (unsigned long long)s_vw.wakes, joined);
        return 1;
    }
    printf("PASS %u helpers, %u rounds: %u arrays, %u quads, %u lists, %u strips, %u fans queued, %u converted by the caller\n",
           s_vw.helpers, rounds, queued[0], queued[1], queued[2], queued[3], queued[4], direct);
    return 0;
}
