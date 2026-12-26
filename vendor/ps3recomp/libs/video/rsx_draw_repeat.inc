/* rsx_draw_repeat.inc -- part of rsx_d3d12_backend.c.
 *
 * RSX_DRAW_REPEAT=1: a draw whose state equals that of the draw before takes
 * the prepared fields of its record from a kept record. In MotorStorm 55 to
 * 85 percent of the draws change nothing but vertex constants and vertices.
 *
 * The test is one counter: g_rsx_state_generation (rsx_commands.c) rises with
 * each word that can change such a field. With RSX_FIFO_RUN the words that
 * write an equal value do not reach it; without it nearly every draw raises
 * it, and nothing is reused.
 *
 * What is reused:
 *   - the record fields from the state: program, keys, targets, viewport,
 *     texture units and samplers. Not the CPU surface capture, which has
 *     effects of its own, and not the vertices and the constants;
 *   - the snapshot of the fragment program, unless a transfer class wrote
 *     guest memory in between (g_rsx_transfer_generation): then its bytes
 *     are compared again, because the title patches constants in place;
 *   - state_id: equal ids mean equal fields. The merge test skips their
 *     compares, and the batch preparation takes the pins, the descriptor
 *     table and the pipeline of the record before.
 *
 * The kept record ends with the batch (s_fp_snap_batch).
 *
 * RSX_DRAW_REPEAT=2 checks: every field is prepared in full and compared with
 * the kept one, the pipeline too. One [drawrepeat] line each 600 batches.
 * RSX_DRAW_REPEAT=0 (default): each record is prepared in full. */

static struct {
    const rsx_state* st;
    u32 generation, transfers, batch, last_id;
    int check;          /* mode 2: this record must equal the kept one */
    D3D12DrawRecord r;
} s_repeat;
static unsigned long long s_repeat_records, s_repeat_hits, s_repeat_wrong, s_repeat_pso_hits, s_repeat_pso_wrong;

static int draw_repeat_mode(void)
{
    static int v = -1;
    if (v < 0) {
        const char* e = getenv("RSX_DRAW_REPEAT");
        v = e && (e[0] == '1' || e[0] == '2') && !e[1] ? e[0] - '0' : 0;
        /* The feedback of these switches comes from each record. */
        if (v && (getenv("BLENDDBG") || getenv("RT_SEQDBG") || getenv("RT_OFFDBG"))) v = 0;
        if (v) fprintf(stderr, "[drawrepeat] mode %d\n", v);
    }
    return v;
}
/* The fields in runs of the struct: program and fog, raster to samplers. */
#define REPEAT_RUN(from, to) offsetof(D3D12DrawRecord, from), offsetof(D3D12DrawRecord, to) - offsetof(D3D12DrawRecord, from)
static const struct { size_t at, bytes; } s_repeat_runs[] = {
    { REPEAT_RUN(fp_addr, fp_const_n) },
    { REPEAT_RUN(fp_snap, begin_epoch) },
    { REPEAT_RUN(cull, depth_view) },          /* cull, bias, masks, tex[], sampler[] */
    { REPEAT_RUN(blend, rt_off) },             /* blend, depth and stencil keys */
    { REPEAT_RUN(rt_off, depth_slot) },        /* target and depth offsets */
    { REPEAT_RUN(rt_mrt, is_clear) },          /* targets, sizes, format, viewport */
};
#define REPEAT_RUNS (sizeof s_repeat_runs / sizeof s_repeat_runs[0])

/* Takes the kept fields for the new record dr. Returns 0 when the state is
 * another one: the caller prepares the fields and calls draw_repeat_keep. */
static int draw_repeat_take(D3D12DrawRecord* dr, int vs_idx)
{
    const rsx_state* st = s_d3d.current_rsx_state;
    dr->state_id = 0;
    if (!draw_repeat_mode() || !st) return 0;
    s_repeat_records++;
    if (s_repeat.st != st || s_repeat.generation != g_rsx_state_generation ||
        s_repeat.batch != s_fp_snap_batch) return 0;
    if (s_repeat.transfers != g_rsx_transfer_generation) {
        const u32 snap = vp_fp_snap_for(s_repeat.r.fp_addr);
        s_repeat.transfers = g_rsx_transfer_generation;
        if (snap != s_repeat.r.fp_snap) {
            s_repeat.r.fp_snap = snap;
            if (!++s_repeat.last_id) s_repeat.last_id = 1u;
            s_repeat.r.state_id = s_repeat.last_id;
        }
    }
    s_repeat_hits++;
    if (draw_repeat_mode() == 2) { s_repeat.check = 1; return 0; }
    for (u32 i = 0; i < REPEAT_RUNS; i++)
        memcpy((char*)dr + s_repeat_runs[i].at, (const char*)&s_repeat.r + s_repeat_runs[i].at, s_repeat_runs[i].bytes);
    dr->textured = s_repeat.r.textured;
    dr->tex_set_mask = s_repeat.r.tex_set_mask;
    memset(dr->tex_rt, 0xFF, sizeof dr->tex_rt);   /* -1: no target */
    dr->tex_rt_mask = 0;
    dr->is_vp = 1;
    dr->is_clear = 0;
    dr->tex_slot = -1;
    dr->begin_epoch = st->begin_epoch;
    dr->vs_idx = vs_idx;
    dr->vb_stride = s_vp_layout.stride;
    dr->seg_first = dr->seg_count = dr->seg_verts = 0;
    dr->state_id = s_repeat.r.state_id;
    return 1;
}
/* The caller prepared the fields of dr: keep them for the next draw. */
static void draw_repeat_keep(D3D12DrawRecord* dr)
{
    if (!draw_repeat_mode() || !s_d3d.current_rsx_state) return;
    guest_sampler_record(dr);
    if (s_repeat.check) {
        s_repeat.check = 0;
        int equal = dr->textured == s_repeat.r.textured && dr->tex_set_mask == s_repeat.r.tex_set_mask;
        u32 at = 99u;
        for (u32 i = 0; i < REPEAT_RUNS; i++)
            if (memcmp((char*)dr + s_repeat_runs[i].at, (const char*)&s_repeat.r + s_repeat_runs[i].at, s_repeat_runs[i].bytes)) {
                equal = 0; at = i;
            }
        if (equal) { dr->state_id = s_repeat.r.state_id; return; }
        if (++s_repeat_wrong <= 32ull)
            fprintf(stderr, "[drawrepeat] WRONG: run %u, fp 0x%08X snap %u/%u, target 0x%08X/0x%08X\n", at,
                    dr->fp_addr, dr->fp_snap, s_repeat.r.fp_snap, dr->rt_off, s_repeat.r.rt_off);
    }
    if (!++s_repeat.last_id) s_repeat.last_id = 1u;
    dr->state_id = s_repeat.last_id;
    s_repeat.r = *dr;
    s_repeat.st = s_d3d.current_rsx_state;
    s_repeat.generation = g_rsx_state_generation;
    s_repeat.transfers = g_rsx_transfer_generation;
    s_repeat.batch = s_fp_snap_batch;
}
/* 1 when the two records have the same prepared state. */
static inline int draw_repeat_same(const D3D12DrawRecord* a, const D3D12DrawRecord* b)
{
    return a->state_id && a->state_id == b->state_id && a->is_vp && b->is_vp;
}
static void draw_repeat_batch(void)
{
    static u32 batches;
    if (draw_repeat_mode() != 2 || ++batches % 600u) return;
    fprintf(stderr, "[drawrepeat] batches=%u records=%llu hits=%llu wrong=%llu pso_hits=%llu pso_wrong=%llu\n",
            batches, s_repeat_records, s_repeat_hits, s_repeat_wrong, s_repeat_pso_hits, s_repeat_pso_wrong);
}
