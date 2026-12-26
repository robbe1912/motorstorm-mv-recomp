/* Runs the production vertex helper thread next to the direct conversion
 * (scripts/check_rsx_vertex_worker.py). */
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
#include "rsx_vertex_fetch.h"

#define GUEST_BYTES (4u << 20)
static u8 s_guest[GUEST_BYTES];
u8* vm_base = s_guest;
void (*g_rsx_before_progress)(int what);

u32 cellGcmResolveLocated(int local, u32 offset) { (void)local; return offset & (GUEST_BYTES - 1u); }
u32 cellGcmResolveOffset(u32 offset) { return cellGcmResolveLocated(0, offset); }
static const char* rsx_env_once(const char* name) { return getenv(name); }
static double perf_now(void)
{
    LARGE_INTEGER t, f;
    QueryPerformanceCounter(&t);
    QueryPerformanceFrequency(&f);
    return (double)t.QuadPart / (double)f.QuadPart;
}

#include "rsx_vertex_worker.inc"

enum { SLOTS = 4, MAX_VERTICES = 3000, DRAWS = 200 };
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

static rsx_state s_state;
static void random_state(int live_type)
{
    static const u32 types[] = { 1, 2, 4, 5, 7 };
    memset(&s_state, 0, sizeof s_state);
    for (u32 a = 0; a < SLOTS; a++) {
        rsx_vertex_attrib* v = &s_state.vertex_attribs[a];
        v->enabled = 1;
        v->offset = rnd(1u << 20) * 2u;
        v->stride = 16u + 4u * rnd(8);
        v->size = 1u + rnd(4);
        v->type = types[rnd(5)];
        v->frequency = rnd(3) ? 0 : 4;
    }
    if (live_type) s_state.vertex_attribs[1].type = 0;
}

typedef struct {
    rsx_vertex_value* out;
    rsx_vertex_value* want;
    rsx_state state;
    u32 values, first, count;
    int quads;
} Draw;

int main(void)
{
    static Draw draws[DRAWS];
    static const u8 slot[16] = { 0, 1, 2, 3 };
    u32 queued = 0, direct = 0, rounds = 0;
    if (!vertex_worker_on() || g_rsx_before_progress != vertex_worker_progress) {
        fprintf(stderr, "FAIL the helper is not on\n");
        return 1;
    }
    for (u32 i = 0; i < DRAWS; i++) {
        draws[i].out = (rsx_vertex_value*)_aligned_malloc(sizeof(rsx_vertex_value) * SLOTS * MAX_VERTICES * 2, 64);
        draws[i].want = (rsx_vertex_value*)_aligned_malloc(sizeof(rsx_vertex_value) * SLOTS * MAX_VERTICES * 2, 64);
        if (!draws[i].out || !draws[i].want) return 1;
    }
    for (rounds = 0; rounds < 60u; rounds++) {
        const u32 n = rounds % 3u == 0u ? DRAWS : 1u + rnd(40);   /* more than the ring, or a few */
        fill_guest();
        for (u32 i = 0; i < n; i++) {
            Draw* d = &draws[i];
            random_state(rnd(10) == 0);
            d->state = s_state;
            d->quads = rnd(3) == 0;
            d->first = rnd(100);
            d->count = (VW_MIN_VERTICES + rnd(MAX_VERTICES - VW_MIN_VERTICES)) & ~3u;
            d->values = SLOTS * (d->quads ? d->count / 4u * 6u : d->count);
            memset(d->out, 0x5A, d->values * sizeof *d->out);
            rsx_vertex_fetch_plan plan;
            rsx_vertex_fetch_plan_init(&plan, &s_state, slot, SLOTS);
            if (d->quads) (void)vp_expand_quads(&plan, d->first, d->count / 4u, SLOTS, d->want);
            else rsx_fetch_vertex_plan_range(&plan, d->first, d->count, SLOTS, d->want, 1);
        }
        for (u32 i = 0; i < n; i++) {
            Draw* d = &draws[i];
            VertexJob* job = vertex_worker_slot(d->count);
            if (!job) {                                /* the ring is full: the caller converts */
                memcpy(d->out, d->want, d->values * sizeof *d->out);
                direct++;
                continue;
            }
            s_state = d->state;
            rsx_vertex_fetch_plan_init(&job->plan, &s_state, slot, SLOTS);
            job->first = d->first; job->count = d->count; job->nslots = SLOTS;
            job->quads = d->quads; job->out = d->out;
            vertex_worker_push(job);
            queued++;
            memset(&s_state, 0, sizeof s_state);       /* the next draw sets its own state */
        }
        if (rounds % 4u == 1u) Sleep(20);          /* the helper runs all jobs and sleeps */
        if (rounds % 4u == 1u && atomic_load(&s_vw.done) != atomic_load(&s_vw.tail)) {
            fprintf(stderr, "FAIL the helper did not finish on its own\n");
            return 1;
        }
        g_rsx_before_progress(RSX_PROGRESS_LABEL);
        memset(s_guest, 0, GUEST_BYTES);           /* the guest writes its arrays again */
        for (u32 i = 0; i < n; i++)
            if (memcmp(draws[i].out, draws[i].want, draws[i].values * sizeof *draws[i].out)) {
                fprintf(stderr, "FAIL round %u draw %u of %u differs from the direct path\n", rounds, i, n);
                return 1;
            }
    }
    if (queued < 1000u || !direct || !s_vw.direct || !s_vw.wakes) {
        fprintf(stderr, "FAIL coverage queued=%u direct=%u live=%llu wakes=%llu\n", queued, direct,
                (unsigned long long)s_vw.direct, (unsigned long long)s_vw.wakes);
        return 1;
    }
    printf("PASS %u rounds, %u queued draws and %u direct draws give the bytes of the direct path\n",
           rounds, queued, direct);
    return 0;
}
