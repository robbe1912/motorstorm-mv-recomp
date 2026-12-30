#!/usr/bin/env python3
"""Game-free checks for the constant slot reuse (RSX_CB_REUSE), the merge of
state-equal draws (RSX_DRAW_MERGE), the merge of draws at other vertex ranges
(RSX_SEG_MERGE) and the indirect draws of those ranges (RSX_SEG_INDIRECT).
Port of pull request 535 group F onto the batch ring of main: every switch is
off by default, the proof counts replace the pass timer of the pull request
(group G), and the join fast path of the native pass (group I) is not ported.

1. Audits the production text: the guest writer counts its constant writes,
   the three record sites go through vp_record_cb_reuse and vp_draw_merge,
   with the viewport of the new record before the merge test, every record
   site resets the segments of its record, each extra segment is one GPU draw
   through gpu_pso_draw, and the segment pool empties once per frame after
   its last draw; the argument ring has one segment per segment of the batch
   ring of main (vp_segments()).
2. Compiles the production record, merge helpers and the replay of the extra
   segments with an authored fixture: equal draws merge; one changed
   constant, the same bytes written again, the wrap of the write counter, a
   live fragment program, a feedback draw, an arena gap, an odd vertex count
   and each compared field keep the records apart; each switch, the debug
   camera, RSX_VP_RAW and the fallback projection change the result; the
   mode off (the five switches unset) keeps the records apart and writes
   the slot of each record; the argument ring holds the arguments of four
   segments (RSX_BATCHES_IN_FLIGHT=3).
3. The segment merge: the GPU draws of each record, as (StartVertexLocation,
   VertexCountPerInstance) per range, equal the guest draws of the record in
   their order. That list is the draw list of the path with RSX_SEG_MERGE=0.
   A record of one range makes the same D3D12 calls as before. A draw that
   reads a CPU surface, that the CPU deformation paints, that has an index
   buffer, or that comes with other constants or another viewport does not
   start a range.
4. Mutants of the production text must make the audit or the fixture fail.
No game input; no performance claim."""
import argparse
import os
import re
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
VIDEO = ROOT / 'vendor/ps3recomp/libs/video'
FIXTURE = ROOT / 'scripts/fixtures/rsx_draw_merge.c.in'
FIXTURES = sorted(name for name in ('rsx_triangle_capacity.c.in', 'rsx_vp_raw.c.in',
                                    'rsx_vertex_continuation_seams.c.in', 'rsx_deform_continuation_cases.c.in'))
PASS = 'PASS RSX constant slot reuse, draw merge and segment merge'
MERGE_BEGIN = '/* ---- Constant slot reuse and state-equal draw merge'
MERGE_END = '/* End of the constant slot reuse and the draw merge. */'
REPLAY_BEGIN = '                else if (dr->seg_count && seg_indirect_on() && vp_draw_args_ready()) {\n'
REPLAY_DRAW = '                    gpu_pso_draw(next_pso, seg_verts, seg_off / dr->vb_stride);\n'
REPLAY_END = 'native_depth_end(dr);'
OWN_DRAW = 'gpu_pso_draw(next_pso, dr->vertex_count, dr->vb_byte_offset / dr->vb_stride);'
INDIRECT = 'gpu_pso_draw_indirect(next_pso, n, s_draw_args_res, vp_draw_args_offset(first));'
ARG_RESET = '    s_draw_arg_count = 0;   /* their indirect arguments */\n'
MODES = ('default', 'no-reuse', 'no-merge', 'no-both', 'no-seg', 'off')
VARIANTS = ('none', 'zoom', 'raw', 'garbage', 'nofix', 'nob1', 'noind')
# The read of each switch of the port: a cached rsx_env_once, off by default.
SWITCH_ON = 'v = e ? atoi(e) != 0 : 0;'
PARITY_LINE = 's_d3d.vp_parity = (int)(((u32)s_d3d.vp_parity + 1u) % vp_segments());'
RING_WIDTH = '    bd.Width = (u64)vp_segments() * RSX_DRAW_ARGS_MAX * RSX_DRAW_ARG_BYTES;\n'
RESET = 'dr->seg_first = dr->seg_count = dr->seg_verts = 0;'
POOL_RESET = "    s_draw_seg_count = 0;   /* the extra segments of the frame's records */\n"
LOOP_HEAD = '            phase_draw_batch_begin();\n            for (u32 d = 0; d < s_d3d.draw_count && d < MAX_DRAWS; d++) {\n'
# The SRV table reuse of consecutive draws (RSX_SRV_REUSE, default on): the fixture compiles the
# compare of the texture slots with its helper. An inverted compare gives the next draw the SRV
# table of the draw before it when the textures differ (the defect of the first port, 2026-12-30).
CTZ_SIGNATURE = 'static unsigned rsx_ctz32(u32 x)\n'
SRV_SIGNATURE = 'static int srv_draw_tex_equal(const D3D12DrawRecord* a, const D3D12DrawRecord* b, u32 set_mask)\n'
SRV_EQUAL = '        if (memcmp(&a->tex[u], &b->tex[u], sizeof a->tex[u]) != 0) return 0;\n'

# name, part, old text, new text. Part: merge, replay or srv (the fixture compiles it).
MUTANTS = [
    ('srv-texture-compare-inverted', 'srv', SRV_EQUAL,
     '        if (!memcmp(&a->tex[u], &b->tex[u], sizeof a->tex[u])) return 0;\n'),
    ('merge-without-contiguity', 'merge',
     '    if (!contiguous && (!seg_merge_on() || s_draw_seg_count >= RSX_DRAW_SEGS_MAX))\n'
     '        return merge_refused(dr, MR_CONTIGUOUS);\n',
     '    if (!contiguous && s_draw_seg_count >= RSX_DRAW_SEGS_MAX)\n'
     '        return merge_refused(dr, MR_CONTIGUOUS);\n'),
    ('segment-pool-limit-ignored', 'merge',
     '!seg_merge_on() || s_draw_seg_count >= RSX_DRAW_SEGS_MAX))', '!seg_merge_on() || 0))'),
    ('segment-appended-to-record', 'merge',
     '    if (joined) {\n        pv->vertex_count += dr->vertex_count;\n',
     '    if (joined || !contiguous) {\n        pv->vertex_count += dr->vertex_count;\n'),
    ('wrong-segment-order', 'merge',
     '        if (!pv->seg_count) pv->seg_first = s_draw_seg_count;\n',
     '        pv->seg_first = s_draw_seg_count;\n'),
    ('lost-segment', 'merge',
     '        pv->seg_verts += dr->vertex_count;\n        pv->seg_count++;\n',
     '        pv->seg_verts += dr->vertex_count;\n'),
    ('segment-vertices-not-summed', 'merge',
     '        seg->vertex_count = dr->vertex_count;\n        pv->seg_verts += dr->vertex_count;\n',
     '        seg->vertex_count = dr->vertex_count;\n'),
    ('segment-offset-lost', 'merge',
     '        seg->vb_byte_offset = dr->vb_byte_offset; seg->vb_buf = dr->vb_buf;\n',
     '        seg->vb_byte_offset = 0; seg->vb_buf = dr->vb_buf;\n'),
    ('segment-buffer-lost', 'merge',
     '        seg->vb_byte_offset = dr->vb_byte_offset; seg->vb_buf = dr->vb_buf;\n',
     '        seg->vb_byte_offset = dr->vb_byte_offset; seg->vb_buf = 0;\n'),
    ('segment-ignores-cpu-surface', 'merge',
     '(!joined && ((dr->cpu_address[0] | dr->cpu_address[1] | dr->cpu_address[2] | dr->cpu_address[3]) ||',
     '(0 && ((dr->cpu_address[0] | dr->cpu_address[1] | dr->cpu_address[2] | dr->cpu_address[3]) ||'),
     ('segment-ignores-deformation', 'merge',
      '(deform_on() && s_deform.buffer)))) return merge_refused(dr, MR_CPU_SURFACE);',
      '0))) return merge_refused(dr, MR_CPU_SURFACE);'),
    ('stream-anchor-after-segment-merge', 'merge',
     's_d3d.merge_prev_draw = (primitive == RSX_PRIMITIVE_TRIANGLES && !pv->seg_count);',
     's_d3d.merge_prev_draw = (primitive == RSX_PRIMITIVE_TRIANGLES);'),
    ('extra-segment-not-drawn', 'replay', REPLAY_DRAW, ''),
    ('extra-segment-drawn-without-its-buffer', 'replay',
     '                    if (seg_loc != vbv.BufferLocation) {\n',
     '                    if (0 && seg_loc != vbv.BufferLocation) {\n'),
    ('extra-segment-drawn-with-the-record-count', 'replay',
     'gpu_pso_draw(next_pso, seg_verts, seg_off / dr->vb_stride);',
     'gpu_pso_draw(next_pso, dr->vertex_count, seg_off / dr->vb_stride);'),
    ('extra-draw-for-a-record-without-segments', 'replay',
     'for (u32 seg_i = 0; seg_i < dr->seg_count; seg_i++) {',
     'for (u32 seg_i = 0; seg_i <= dr->seg_count; seg_i++) {'),
    # RSX_SEG_INDIRECT: the argument ring and the indirect draws.
    ('argument-offset-not-a-multiple-of-16', 'merge',
     '    return ((u64)s_d3d.vp_parity * RSX_DRAW_ARGS_MAX + first) * RSX_DRAW_ARG_BYTES;\n',
     '    return ((u64)s_d3d.vp_parity * RSX_DRAW_ARGS_MAX + first) * 12u;\n'),
    ('argument-of-the-wrong-range', 'merge', 'arg[0] = verts; arg[1] = 1u; arg[2] = off / dr->vb_stride; arg[3] = 0u;',
     'arg[0] = verts; arg[1] = 1u; arg[2] = 0u; arg[3] = 0u;'),
    ('argument-without-vertex-count', 'merge', 'arg[0] = verts; arg[1] = 1u; arg[2] = off / dr->vb_stride; arg[3] = 0u;',
     'arg[0] = 1u; arg[1] = 1u; arg[2] = off / dr->vb_stride; arg[3] = 0u;'),
    ('argument-instance-not-one', 'merge', 'arg[0] = verts; arg[1] = 1u; arg[2] = off / dr->vb_stride; arg[3] = 0u;',
     'arg[0] = verts; arg[1] = 0u; arg[2] = off / dr->vb_stride; arg[3] = 0u;'),
    ('start-vertex-without-alignment', 'merge', '        if (off % dr->vb_stride) {\n', '        if (0) {\n'),
    ('argument-ring-limit-ignored', 'merge',
     ' || s_draw_arg_count >= RSX_DRAW_ARGS_MAX) return 0;\n    while (vp_seg_at(dr, at + n, &off, &range_buf, &verts) && range_buf == *buf &&\n'
     '           s_draw_arg_count + n < RSX_DRAW_ARGS_MAX) {\n',
     ') return 0;\n    while (vp_seg_at(dr, at + n, &off, &range_buf, &verts) && range_buf == *buf) {\n'),
    ('argument-ring-offset-of-one-segment', 'merge',
     '    return ((u64)s_d3d.vp_parity * RSX_DRAW_ARGS_MAX + first) * RSX_DRAW_ARG_BYTES;\n',
     '    return (u64)first * RSX_DRAW_ARG_BYTES;\n'),
    ('arguments-across-two-buffers', 'merge', 'while (vp_seg_at(dr, at + n, &off, &range_buf, &verts) && range_buf == *buf &&',
     'while (vp_seg_at(dr, at + n, &off, &range_buf, &verts) &&'),
    ('indirect-switch-ignored', 'merge',
     '    if (v < 0) { const char* e = rsx_env_once("RSX_SEG_INDIRECT"); v = e ? atoi(e) != 0 : 0; }\n',
     '    if (v < 0) v = 1;\n'),
    # The port is off by default: each switch that is on without a value must fail the mode off.
    ('indirect-on-by-default', 'merge', 'rsx_env_once("RSX_SEG_INDIRECT"); v = e ? atoi(e) != 0 : 0;',
     'rsx_env_once("RSX_SEG_INDIRECT"); v = e ? atoi(e) != 0 : 1;'),
    ('merge-on-by-default', 'merge', 'rsx_env_once("RSX_DRAW_MERGE"); v = e ? atoi(e) != 0 : 0;',
     'rsx_env_once("RSX_DRAW_MERGE"); v = e ? atoi(e) != 0 : 1;'),
    ('reuse-on-by-default', 'merge', 'rsx_env_once("RSX_CB_REUSE"); v = e ? atoi(e) != 0 : 0;',
     'rsx_env_once("RSX_CB_REUSE"); v = e ? atoi(e) != 0 : 1;'),
    ('segment-merge-on-by-default', 'merge', 'rsx_env_once("RSX_SEG_MERGE"); v = e ? atoi(e) != 0 : 0;',
     'rsx_env_once("RSX_SEG_MERGE"); v = e ? atoi(e) != 0 : 1;'),
    # The proof counts of the [SEGMENT] line.
    ('count-loses-merged-draws', 'merge', '    s_seg_stats.merged++;\n', ''),
    ('count-loses-reused-slots', 'merge', '        s_seg_stats.reused++;\n', ''),
    ('count-loses-segments', 'merge', '        pv->seg_count++;\n        s_seg_stats.segments++;\n', '        pv->seg_count++;\n'),
    ('count-loses-slot-copies', 'merge', '            s_seg_stats.copies++;\n', ''),
    # The argument ring of a parity is written again only after its draws: a reset inside the replay
    # reuses the arguments of a record before the GPU reads them.
     ('argument-range-reused-before-its-draw', 'replay',
      INDIRECT + '\n                            s_seg_stats.indirect++;\n',
      INDIRECT + '\n                            s_draw_arg_count = 0;\n                            s_seg_stats.indirect++;\n'),
    ('argument-count-not-advanced', 'replay', '                            s_draw_arg_count += n;\n', ''),
    ('wrong-argument-count', 'replay', INDIRECT,
     'gpu_pso_draw_indirect(next_pso, dr->seg_count, s_draw_args_res, vp_draw_args_offset(first));'),
    ('indirect-run-without-its-buffer-bind', 'replay',
     '                            vbv.StrideInBytes = dr->vb_stride;\n'
     '                            s_d3d.cmd_list->lpVtbl->IASetVertexBuffers(s_d3d.cmd_list, 0, 1, &vbv);\n'
     '                        }\n                        const u32 first = s_draw_arg_count;\n',
     '                            vbv.StrideInBytes = dr->vb_stride;\n'
     '                        }\n                        const u32 first = s_draw_arg_count;\n'),
    ('own-draw-twice', 'replay', '                    u32 run = 0;\n',
      '                    ' + OWN_DRAW + '\n                    u32 run = 0;\n'),
    ('run-without-arguments-drops-its-draw', 'replay',
     '                            gpu_pso_draw(next_pso, run_verts, run_off / dr->vb_stride);\n                            run++;\n',
     '                            run++;\n'),
    ('merge-without-constants', 'merge', '    s_cb_bank_ok = vp_bank_sync(st);\n    return s_cb_bank_ok;',
     '    s_cb_bank_ok = 1;\n    return s_cb_bank_ok;'),
    ('merge-keeps-unequal-slot', 'merge', '    if (!s_cb_bank_ok) return 0;\n', ''),
    ('write-counter-wrap-unseen', 'merge', '(int32_t)(st->vertex_constants_slot_seq[i] - s_cb_bank_seq) <= 0',
     'st->vertex_constants_slot_seq[i] <= s_cb_bank_seq'),
    ('bank-copy-skips-written-slot', 'merge',
     '        memcpy(s_cb_last_bank[i], st->vertex_constants[i], 16u);\n', ''),
    ('bank-store-skipped', 'merge', '                if (s_cb_bank_fresh) vp_bank_sync(st);\n                else vp_bank_store(st);\n',
     '                if (s_cb_bank_fresh) vp_bank_sync(st);\n'),
    ('bank-ok-stays-unequal', 'merge',
     '                else vp_bank_store(st);\n                s_cb_bank_ok = 1;\n',
     '                else vp_bank_store(st);\n'),
    ('bank-restart-unseen', 'merge', '!s_cb_bank_fresh || (int32_t)(st->vertex_constants_seq - s_cb_bank_seq) < 0',
     '!s_cb_bank_fresh'),
    ('bank-store-keeps-old-state', 'merge',
     '    memset(s_cb_last_bank + top, 0, (RSX_MAX_VERTEX_CONSTANTS - top) * 16u);\n', ''),
    ('merge-feedback-draw', 'merge', 'if (vp_draw_reads_own_target(dr)) return merge_refused(dr, MR_FEEDBACK);', ''),
    ('reuse-other-vertex-program', 'merge', 'if (pv->vs_idx != dr->vs_idx || !pv->cb_stable) return 0;',
     'if (!pv->cb_stable) return 0;'),
    ('reuse-live-program', 'merge', 'if (pv->vs_idx != dr->vs_idx || !pv->cb_stable) return 0;',
     'if (pv->vs_idx != dr->vs_idx) return 0;'),
    ('merge-odd-vertex-count', 'merge', 'if (tail_verts % 3u || dr->vertex_count % 3u) return merge_refused(dr, MR_TRIPLES);', ''),
    ('merge-other-samplers', 'merge', 'if (memcmp(pv->sampler, dr->sampler, sizeof dr->sampler)) ', 'if (0) '),
    ('merge-other-depth-stencil', 'merge', 'pv->blend_key != dr->blend_key || pv->ds_key != dr->ds_key ||',
     'pv->blend_key != dr->blend_key ||'),
    ('merge-across-viewport-change', 'merge', 'pv->zeta_off != dr->zeta_off || pv->vp_x != dr->vp_x || pv->vp_y != dr->vp_y ||',
     'pv->zeta_off != dr->zeta_off ||'),
    ('reuse-other-alpha-ref', 'merge', 'dr->alpha_ref_raw != pv->alpha_ref_raw || dr->rt_fmt != pv->rt_fmt ||',
     'dr->rt_fmt != pv->rt_fmt ||'),
    ('merge-other-alpha-ctl', 'merge', 'if (pv->fp_ctrl != dr->fp_ctrl || pv->alpha_ctl != dr->alpha_ctl) ', 'if (pv->fp_ctrl != dr->fp_ctrl) '),
    ('reuse-other-fog', 'merge', 'dr->fog_mode != pv->fog_mode || dr->fog_p0 != pv->fog_p0 || dr->fog_p1 != pv->fog_p1 ||', ''),
    ('reuse-other-depth-lane', 'merge',
     '    if (pv->vp_epilogue[0] != epilogue[0] || pv->vp_epilogue[1] != epilogue[1]) return 0;\n', ''),
    ('reuse-under-fallback-projection', 'merge',
     'if (!s_d3d.vp_cb_mapped || !cb_copy_is_plain() || cb_fallback_projection(st, vs_idx)) return 0;',
     'if (!s_d3d.vp_cb_mapped) return 0;'),
    ('merge-switch-ignored', 'merge', 'if (!draw_merge_on() || !s_d3d.draw_count) return 0;',
     'if (!s_d3d.draw_count) return 0;'),
    ('merge-only-triangles', 'merge', 'if (!draw_merge_on() || !s_d3d.draw_count) return 0;',
     'if (primitive != RSX_PRIMITIVE_TRIANGLES || !draw_merge_on() || !s_d3d.draw_count) return 0;'),
    ('reuse-switch-ignored', 'merge', 'if (cb_reuse_on() && st && pv && pv->is_vp && !pv->is_clear &&',
     'if (st && pv && pv->is_vp && !pv->is_clear &&'),
    ('merge-other-textures', 'merge', 'if (memcmp(pv->tex, dr->tex, sizeof dr->tex)) ', 'if (memcmp(pv->tex, dr->tex, 1u)) '),
    ('merge-other-cpu-surface', 'merge',
     'memcmp(pv->cpu_address, dr->cpu_address, sizeof dr->cpu_address) ||\n'
     '        memcmp(pv->cpu_pitch, dr->cpu_pitch, sizeof dr->cpu_pitch) ||\n',
     '0 ||\n'),
    ('merge-other-raster-state', 'merge', 'pv->cull != dr->cull || pv->bias_key != dr->bias_key || pv->cmask != dr->cmask ||',
     'pv->cull != dr->cull ||'),
    ('merge-other-stencil-reference', 'merge', 'pv->stencil_ref != dr->stencil_ref) return merge_refused(dr, MR_RASTER);', '0) return merge_refused(dr, MR_RASTER);'),
    ('merge-other-targets', 'merge', 'pv->rt_off != dr->rt_off || memcmp(pv->rt_mrt, dr->rt_mrt, sizeof dr->rt_mrt) ||', '0 ||'),
    ('merge-other-program-control', 'merge', 'if (pv->fp_ctrl != dr->fp_ctrl || pv->alpha_ctl != dr->alpha_ctl) ', 'if (pv->alpha_ctl != dr->alpha_ctl) '),
    ('reuse-other-program', 'merge', 'if (dr->fp_addr != pv->fp_addr || dr->fp_snap != pv->fp_snap ||', 'if (0 ||'),
    ('merge-other-textured-flag', 'merge', 'pv->textured != dr->textured) return merge_refused(dr, MR_LAYOUT);', '0) return merge_refused(dr, MR_LAYOUT);'),
    ('merge-into-clear', 'merge', '!st || !pv->is_vp || pv->is_clear || pv->topology != RSX_TOPOLOGY_TRIANGLES ||',
     '!st || !pv->is_vp || pv->topology != RSX_TOPOLOGY_TRIANGLES ||'),
    ('merge-into-indexed-record', 'merge', 'pv->index_count || dr->index_count) return merge_refused(dr, MR_RECORD);', '0) return merge_refused(dr, MR_RECORD);'),
    ('merge-draw-with-index-buffer', 'merge', 'pv->index_count || dr->index_count) return merge_refused(dr, MR_RECORD);',
     'pv->index_count) return merge_refused(dr, MR_RECORD);'),
    ('merge-into-other-draw-kind', 'merge', '!st || !pv->is_vp || pv->is_clear ||',
     '!st || pv->is_clear ||'),
    ('merge-draw-of-other-kind', 'merge', '!dr->is_vp || dr->is_clear || dr->topology != RSX_TOPOLOGY_TRIANGLES ||',
     'dr->topology != RSX_TOPOLOGY_TRIANGLES ||'),
    ('reuse-under-raw-descriptor', 'merge',
     'if (v < 0) v = !rsx_env_once("DBG_ZOOM") && !rsx_env_once("VP_FIXPROJ") && !vp_raw_on();',
     'if (v < 0) v = !rsx_env_once("DBG_ZOOM") && !rsx_env_once("VP_FIXPROJ");'),
    ('reuse-under-debug-camera', 'merge',
     'if (v < 0) v = !rsx_env_once("DBG_ZOOM") && !rsx_env_once("VP_FIXPROJ") && !vp_raw_on();',
     'if (v < 0) v = !rsx_env_once("VP_FIXPROJ") && !vp_raw_on();'),
     ('count-rule-4-as-rule-3', 'merge', '        return merge_refused(dr, MR_CONTIGUOUS);', '        return merge_refused(dr, MR_LAYOUT);'),
    ('count-rule-11-as-rule-10', 'merge', '!vp_cb_equal(pv, dr, st, dr->vs_idx)) return merge_refused(dr, MR_CONSTANTS);',
     '!vp_cb_equal(pv, dr, st, dr->vs_idx)) return merge_refused(dr, MR_FEEDBACK);'),
    ('count-rule-8-lost', 'merge', 'if (memcmp(pv->tex, dr->tex, sizeof dr->tex)) return merge_refused(dr, MR_RESOURCES);',
     'if (memcmp(pv->tex, dr->tex, sizeof dr->tex)) return 0;'),
    ('count-rule-1-lost', 'merge', 'pv->index_count || dr->index_count) return merge_refused(dr, MR_RECORD);',
     'pv->index_count || dr->index_count) return 0;'),
    ('count-rule-2-as-rule-1', 'merge', 'if (tail_verts % 3u || dr->vertex_count % 3u) return merge_refused(dr, MR_TRIPLES);',
     'if (tail_verts % 3u || dr->vertex_count % 3u) return merge_refused(dr, MR_RECORD);'),
    ('count-rule-9-as-rule-8', 'merge', 'memcmp(pv->cpu_pitch, dr->cpu_pitch, sizeof dr->cpu_pitch) ||\n',
     'memcmp(pv->cpu_pitch, dr->cpu_pitch, sizeof dr->cpu_pitch)) return merge_refused(dr, MR_RESOURCES);\n        if (0 ||\n'),
    ('count-sampler-as-cpu-surface', 'merge',
     'if (memcmp(pv->sampler, dr->sampler, sizeof dr->sampler)) return merge_refused(dr, MR_RESOURCES);',
     'if (memcmp(pv->sampler, dr->sampler, sizeof dr->sampler)) return merge_refused(dr, MR_CPU_SURFACE);'),
    ('count-rule-index-shifted', 'merge', '    s_seg_stats.refused[rule - 1]++;\n', '    s_seg_stats.refused[rule % MR_CONSTANTS]++;\n'),
    ('count-in-rule-one', 'merge', '    s_seg_stats.refused[rule - 1]++;\n', '    s_seg_stats.refused[0]++;\n'),
]

# name: [(old, new)] on the backend text. Each changed backend must fail the audit.
INDEXED_SITE = (
    '        ' + RESET + '\n'
    '        if (s_d3d.current_rsx_state) {\n'
    '            dr->vp_x = s_d3d.current_rsx_state->viewport_x;\n'
    '            dr->vp_y = s_d3d.current_rsx_state->viewport_y;\n'
    '            dr->vp_w = s_d3d.current_rsx_state->viewport_w;\n'
    '            dr->vp_h = s_d3d.current_rsx_state->viewport_h;\n'
    '        } else { dr->vp_x = dr->vp_y = dr->vp_w = dr->vp_h = 0; }\n'
    '        cpu_surface_capture(dr);\n'
    '        if (vp_draw_merge(dr, first, count, 1, primitive)) { vp_vs_unref(dr->vs_idx); return; }\n'
    '        rsx_deform_capture(dr, first, count, 1, primitive, 0);\n')
VIEWPORT = (INDEXED_SITE[INDEXED_SITE.index('        if (s_d3d.current_rsx_state) {\n'):
            INDEXED_SITE.index('        cpu_surface_capture(dr);\n')])
AUDIT_MUTANTS = [
    # The order of build 3: the viewport came after the merge test.
    ('viewport-behind-the-merge-test', [(INDEXED_SITE, INDEXED_SITE.replace(VIEWPORT, '') + VIEWPORT)]),
    ('viewport-of-new-record-lost', [(INDEXED_SITE, INDEXED_SITE.replace(VIEWPORT, ''))]),
    ('segments-kept-across-frames', [('                ' + RESET + '\n', '')]),
    ('fixed-function-record-keeps-segments', [(
        '        s_d3d.draws[s_d3d.draw_count].seg_first = s_d3d.draws[s_d3d.draw_count].seg_count =\n'
        '            s_d3d.draws[s_d3d.draw_count].seg_verts = 0;   /* record slots persist across frames */\n', '')]),
    ('segment-pool-never-empties', [(POOL_RESET, '')]),
    # A new frame writes its segments over the segments of the records of the
    # last frame before their draws.
    ('segment-pool-emptied-before-its-records-draw', [
        (POOL_RESET, ''),
        ('            phase_draw_batch_begin();\n            for (u32 d = 0; d < s_d3d.draw_count && d < MAX_DRAWS; d++) {\n',
         '            phase_draw_batch_begin();\n            s_draw_seg_count = 0;\n'
         '            for (u32 d = 0; d < s_d3d.draw_count && d < MAX_DRAWS; d++) {\n')]),
    ('stream-continuation-into-record-with-segments', [(
        'return pv->is_vp && !pv->seg_count && pv->topology == RSX_TOPOLOGY_TRIANGLES &&',
        'return pv->is_vp && pv->topology == RSX_TOPOLOGY_TRIANGLES &&')]),
    ('extra-segment-outside-the-depth-window', [(
        REPLAY_DRAW + '                }\n                }\n                native_depth_end(dr);\n',
        '                }\n                }\n                native_depth_end(dr);\n                ' + REPLAY_DRAW)]),
    ('extra-segment-loop-lost', [('                for (u32 seg_i = 0; seg_i < dr->seg_count; seg_i++) {\n', '')]),
    ('argument-ring-never-empties', [(ARG_RESET, '')]),
    ('argument-ring-emptied-before-its-draws', [(ARG_RESET, ''), (LOOP_HEAD, LOOP_HEAD.replace(
        '            for (u32 d', '            s_draw_arg_count = 0;\n            for (u32 d'))]),
    ('indirect-gate-ignores-the-segments', [(REPLAY_BEGIN,
        '                else if (seg_indirect_on() && vp_draw_args_ready()) {\n')]),
    ('indirect-adapter-without-hold', [(
        '    if (!rsx_gpu_reference_hold(gpu_pso_refs(), pso, &s_gpu_pso_ops)) {\n'
        '        fprintf(stderr, "[D3D12] Recorded PSO reference capacity exceeded or invalid pipeline\\n");\n'
        '        abort();\n    }\n    s_d3d.cmd_list->lpVtbl->ExecuteIndirect(',
        '    s_d3d.cmd_list->lpVtbl->ExecuteIndirect(')]),
    # vp_const_extent_on is outside the sections that the fixture compiles: the audit reads its default.
    ('const-extent-on-by-default', [('rsx_env_once("RSX_VP_CONST_EXTENT"); v = e ? atoi(e) != 0 : 0;',
                                     'rsx_env_once("RSX_VP_CONST_EXTENT"); v = e ? atoi(e) != 0 : 1;')]),
    ('indirect-adapter-holds-the-list-outside-the-ring', [(
        '     * each in-flight batch holds its own list, as for gpu_pso_draw. */\n'
        '    if (!rsx_gpu_reference_hold(gpu_pso_refs(), pso, &s_gpu_pso_ops)) {\n',
        '     * each in-flight batch holds its own list, as for gpu_pso_draw. */\n'
        '    if (!rsx_gpu_reference_hold(&s_gpu_pso_refs, pso, &s_gpu_pso_ops)) {\n')]),
    ('indirect-draw-outside-the-adapter', [(
        '    s_d3d.cmd_list->lpVtbl->ExecuteIndirect(s_d3d.cmd_list, s_draw_signature, count, args, offset, NULL, 0);',
        '    s_d3d.cmd_list->lpVtbl->DrawInstanced(s_d3d.cmd_list, count, 1, 0, 0);')]),
    ('signature-of-two-arguments', [('        sd.NumArgumentDescs = 1;\n', '        sd.NumArgumentDescs = 2;\n')]),
    ('signature-without-argument-descriptors', [('        sd.pArgumentDescs = &arg;\n', '')]),
    ('signature-stride-of-eight', [('        sd.ByteStride = RSX_DRAW_ARG_BYTES;\n', '        sd.ByteStride = 8u;\n')]),
    ('argument-ring-in-a-default-heap', [(
        'hp.Type = D3D12_HEAP_TYPE_UPLOAD;\n    D3D12_RESOURCE_DESC bd = {0};\n    bd.Dimension = D3D12_RESOURCE_DIMENSION_BUFFER;\n' + RING_WIDTH,
        'hp.Type = D3D12_HEAP_TYPE_DEFAULT;\n    D3D12_RESOURCE_DESC bd = {0};\n    bd.Dimension = D3D12_RESOURCE_DIMENSION_BUFFER;\n' + RING_WIDTH)]),
    ('argument-ring-of-one-segment', [(RING_WIDTH, '    bd.Width = RSX_DRAW_ARGS_MAX * RSX_DRAW_ARG_BYTES;\n')]),
    ('argument-ring-of-two-segments', [(RING_WIDTH, '    bd.Width = 2ull * RSX_DRAW_ARGS_MAX * RSX_DRAW_ARG_BYTES;\n')]),
    ('argument-ring-not-released', [(
        '    if (s_draw_signature) { s_draw_signature->lpVtbl->Release(s_draw_signature); s_draw_signature = NULL; }\n', '')]),
]


def section(text, begin, end):
    assert text.count(begin) == 1 and text.count(end) == 1, 'one block required: ' + begin
    return text[text.index(begin):text.index(end) + len(end)]


def function(text, signature):
    """The production function from its signature to the end of its body."""
    start = text.index(signature)
    return text[start:text.index('\n}\n', start) + 3]


def audit(backend, commands, header):
    writer = 'state->vertex_constants_slot_seq[slot] = ++state->vertex_constants_seq;'
    assert commands.count(writer) == 1 and \
        commands.index('state->vertex_constants[slot][lane] = f;') < commands.index(writer), \
        'the guest writer of the vertex constants counts each write'
    assert header.count('u32 vertex_constants_seq;') == 1 and \
        header.count('u32 vertex_constants_slot_seq[RSX_MAX_VERTEX_CONSTANTS];') == 1, \
        'rsx_state holds the write counter of the bank and of each slot'
    # The per-word path of the constants stores without a compare of the old bytes (issue 333):
    # the compare cost about 2.5 ns per constant word, 104,800 per fresh frame. The copy of the
    # bank compares the slots.
    assert 'vertex_constants_changed_seq' not in header + commands + backend + \
        FIXTURE.read_text(encoding='utf-8'), \
        'no write counter of the changed bytes: vp_bank_sync compares the slots'
    assert 'memcmp(&state->vertex_constants[slot][lane]' not in commands, \
        'the per-word path of the constants does not compare the old bytes'
    assert 'u32 vp_epilogue[2];' in backend and 'u8 cb_stable;' in backend, \
        'the record keeps the inputs of the viewport epilogue and the b1 origin of its slot'
    # The three record sites: QUADS VP and TRIANGLES of d3d12_draw_arrays, d3d12_draw_indexed.
    reuse = 'vp_record_cb_reuse(s_d3d.draw_count, dr);'
    assert backend.count(reuse) == 3, 'the three record sites take their constant slot through vp_record_cb_reuse'
    assert 'vp_record_cb(s_d3d.draw_count, dr->vs_idx, dr);' not in backend, \
        'no record site writes a constant slot without the reuse test'
    for call, number in (('if (vp_draw_merge(dr, first, count, 0, primitive)) { vp_vs_unref(dr->vs_idx); return; }', 2),
                         ('if (vp_draw_merge(dr, first, count, 1, primitive)) { vp_vs_unref(dr->vs_idx); return; }', 1)):
        assert backend.count(call) == number, 'each record site tests the merge: ' + call
        at = 0
        while True:
            at = backend.find(call, at)
            if at < 0:
                break
            before = backend[backend.rfind('cpu_surface_capture(dr);', 0, at):at]
            assert before.rstrip().endswith('cpu_surface_capture(dr);'), \
                'the merge test follows the CPU surface capture of the new record'
            assert backend[at + len(call):at + len(call) + 200].lstrip().startswith('rsx_deform_capture(dr, first, count,'), \
                'a separate record keeps its rsx_deform_capture'
            # The record site, from its record pointer to its constant slot.
            site = backend[backend.rfind('D3D12DrawRecord* dr = &s_d3d.draws[s_d3d.draw_count];', 0, at):
                           backend.index(reuse, at)]
            capture = site.index('cpu_surface_capture(dr);')
            for field in ('x', 'y', 'w', 'h'):
                line = 'dr->vp_%s = s_d3d.current_rsx_state->viewport_%s;' % (field, field)
                assert site.count(line) == 1 and site.index(line) < capture, \
                    'the viewport of the new record is set before the merge test compares it (rule 7)'
            assert site.count(RESET) == 1 and site.index(RESET) < capture, \
                'a new record starts without extra segments: record slots persist across frames'
            assert capture < site.index(call), 'capture, merge test, then the constant slot (the end of the site)'
            at += len(call)
    arrays = function(backend, 'static void d3d12_draw_arrays(')
    indexed = function(backend, 'static void d3d12_draw_indexed(')
    assert arrays.count(reuse) == 2 and indexed.count(reuse) == 1, 'two sites in d3d12_draw_arrays, one in d3d12_draw_indexed'
    merge = section(backend, MERGE_BEGIN, MERGE_END)
    assert 'getenv(' not in merge, 'the merge block reads its switches through rsx_env_once'
    assert 'rsx_deform_capture(pv, first, count, indexed, primitive, prior_vertices);' in merge and \
        'pv->vertex_count += dr->vertex_count;' in merge, 'a merged draw adds its vertices and its paint to the record'
    assert '!vp_cb_equal(pv, dr, st, dr->vs_idx)) return merge_refused(dr, MR_CONSTANTS);' in merge and \
        merge.index('!vp_cb_equal(pv, dr, st, dr->vs_idx)) return merge_refused(dr, MR_CONSTANTS);') < merge.index('pv->vertex_count += dr->vertex_count;'), \
        'a merge needs equal constant bytes before it changes the record'
    # Each refusal rule of vp_draw_merge counts, in the order of the tests.
    body = function(merge, 'static int vp_draw_merge(')
    counted = re.findall(r'merge_refused\(dr, (MR_[A-Z_]+)\);', body)
    assert counted == ['MR_RECORD', 'MR_TRIPLES', 'MR_LAYOUT', 'MR_CONTIGUOUS', 'MR_PROGRAM', 'MR_RASTER',
                       'MR_TARGETS', 'MR_RESOURCES', 'MR_CPU_SURFACE', 'MR_RESOURCES', 'MR_FEEDBACK', 'MR_CONSTANTS'], \
        'each refusal rule of vp_draw_merge counts once, in the order of the rules'
    assert body.count('return 0;') == 1 and body.count('merge_refused(dr, ') == 12 and \
        body.index('guest_sampler_record(dr);') < body.index('memcmp(pv->sampler, dr->sampler') and \
        body.index('vp_draw_reads_own_target(dr)') < body.index('vp_cb_equal(pv, dr, st, dr->vs_idx))'), \
        'only a draw that is not a candidate leaves vp_draw_merge without a count; the calls with an effect keep their order'
    assert 'RSX_PRIMITIVE' not in body.replace('RSX_PRIMITIVE_TRIANGLES && !pv->seg_count', ''), \
        'the guest primitive of the draw is not a condition of the merge'
    assert '    s_seg_stats.refused[rule - 1]++;\n' in function(merge, 'static int merge_refused('), \
        'a refusal counts under its rule, in the proof counts of the [SEGMENT] line'
    # Every switch of the port is read once and is off by default.
    reads = {'RSX_CB_REUSE': (merge, 'static int cb_reuse_on('), 'RSX_DRAW_MERGE': (merge, 'static int draw_merge_on('),
             'RSX_SEG_MERGE': (merge, 'static int seg_merge_on('), 'RSX_SEG_INDIRECT': (merge, 'static int seg_indirect_on('),
             'RSX_VP_CONST_EXTENT': (backend, 'static int vp_const_extent_on(')}
    for name, (text, signature) in reads.items():
        read = function(text, signature)
        assert read.count('rsx_env_once("%s")' % name) == 1 and SWITCH_ON in read and 'static int v = -1;' in read, \
            '%s is read once, cached, and defaults to off' % name
    assert merge.count(SWITCH_ON) == 4 and backend.count(SWITCH_ON) == 5, \
        'the backend holds five switch reads of the port, all off by default'
    # The proof counts of the port replace the pass timer of the pull request.
    assert merge.count('pass_profile_on') == 0 and merge.count('pass_of(') == 0 and \
        'pass_profile_on(' not in backend and 'pass_of(' not in backend, \
        'the pass timer (group G of the pull request) is not part of the port'
    stats = function(merge, 'static int seg_stats_on(')
    assert 'v = seg_indirect_on() || seg_merge_on() || cb_reuse_on() || draw_merge_on() || vp_const_extent_on();' in stats, \
        'the [SEGMENT] line is on when one of the five switches is on'
    reuse_fn = function(merge, 'static void vp_record_cb_reuse(')
    assert 'const int compare = cb_compare_on();' in reuse_fn and \
        reuse_fn.index('dr->cb_slot = slot;\n        vp_record_cb(slot, dr->vs_idx, dr);') < \
        reuse_fn.index('if (compare) {') and \
        'if (st) {\n        memcpy(dr->vp_epilogue' not in reuse_fn, \
        'with both switches off vp_record_cb_reuse writes the slot of the record and nothing else: the path of main'
    assert 'pv = compare && slot ? &s_d3d.draws[slot - 1u] : NULL;' in reuse_fn and \
        'if (compare && st) {' in reuse_fn and \
        reuse_fn.index('vp_record_cb(slot, dr->vs_idx, dr);\n') < reuse_fn.index('if (compare) {'), \
        'the compare of the previous record, the bank copy and the epilogue store need a switch; the slot write comes first'
    # RSX_SEG_MERGE.
    seg_on = function(merge, 'static int seg_merge_on(')
    assert 'rsx_env_once("RSX_SEG_MERGE")' in seg_on and SWITCH_ON in seg_on, \
        'RSX_SEG_MERGE is read once and defaults to off'
    assert merge.index('s_draw_seg_count >= RSX_DRAW_SEGS_MAX)') < merge.index('return merge_refused(dr, MR_CONTIGUOUS);'), \
        'a full segment pool refuses the draw before it changes a record'
    assert 'u32 seg_first, seg_count, seg_verts;' in backend and \
        '#define RSX_DRAW_SEGS_MAX' in merge and 'RSX_DRAWS_LIMIT' not in merge, \
        'the segment pool has its own size; the draw array does not grow'
    assert backend.count(RESET) == 3 and \
        backend.count('s_d3d.draws[s_d3d.draw_count].seg_first = s_d3d.draws[s_d3d.draw_count].seg_count =') == 2 and \
        'memset(dr, 0, sizeof(*dr));' in function(backend, 'static void record_surface_clear('), \
        'every record site resets the segments of its record: three vertex program sites, two fixed-function sites, the clear'
    triangle = function(backend, 'static int vp_triangle_can_merge(')
    assert 'return pv->is_vp && !pv->seg_count && pv->topology == RSX_TOPOLOGY_TRIANGLES &&' in triangle, \
        'a stream continuation appends to the record itself: it needs a record of one range'
    assert 's_d3d.merge_prev_draw = (primitive == RSX_PRIMITIVE_TRIANGLES && !pv->seg_count);' in body, \
        'a draw that made a range of the record, or a draw of another primitive, ends the stream'
    # The replay of the ranges of a record: the indirect path (RSX_SEG_INDIRECT) and the loop of draws.
    assert backend.count(REPLAY_BEGIN) == 1 and backend.count(OWN_DRAW) == 1 and \
        backend.count('if (dr->index_count)') == 1, 'one draw issue per record in render_frame'
    replay = backend[backend.index(REPLAY_BEGIN):backend.index(REPLAY_END, backend.index(REPLAY_BEGIN))]
    assert replay.count('for (u32 seg_i = 0; seg_i < dr->seg_count; seg_i++) {') == 1 and \
        replay.count('if (seg_loc != vbv.BufferLocation) {') == 1 and \
        replay.count('s_d3d.cmd_list->lpVtbl->IASetVertexBuffers(s_d3d.cmd_list, 0, 1, &vbv);') == 2 and \
        replay.count('vc_arena_view(seg_buf - 1, &seg_loc, &seg_size);') == 1 and \
        replay.count('vc_arena_view(run_buf - 1, &run_loc, &run_size);') == 1 and \
        replay.count('if (run_loc != vbv.BufferLocation) {') == 1, \
        'each path binds the vertex buffer of a range when its place changes'
    assert replay.count(INDIRECT) == 1 and replay.count('const u32 n = vp_seg_args(dr, run, &run_buf);') == 1 and \
        replay.count('s_draw_arg_count += n;') == 1 and replay.count('s_draw_arg_count = 0;') == 0 and \
        replay.count('const u32 first = s_draw_arg_count;') == 1 and \
        replay.index('const u32 first = s_draw_arg_count;') < replay.index(INDIRECT) < replay.index('run += n;\n'), \
        'the indirect path writes the arguments of a run of ranges in one buffer, then draws them with one ExecuteIndirect'
    assert replay.count('if (n) {') == 1 and \
        replay.index(INDIRECT) < replay.index('gpu_pso_draw(next_pso, run_verts, run_off / dr->vb_stride);\n') < replay.index('run++;\n'), \
        'a run without arguments (a full ring, or a start that is not a vertex) keeps one draw per range'
    frame = function(backend, 'static void render_frame(')
    seg_struct = backend[backend.rindex('typedef struct {', 0, backend.index('} RsxDrawSegment;')):backend.index('} RsxDrawSegment;')]
    assert 's_join_slots' not in backend and 'np_join' not in backend and 'vp_seg_cb_slot' not in backend and \
        'RSX_SEG_CB_RECORD' not in backend and 'cb_slot' not in function(merge, 'static int vp_seg_at(') + seg_struct, \
        'the join fast path of the native pass (group I of the pull request) is not part of the port'
    capacity = function(backend, 'static void ensure_draw_record_capacity(')
    assert 's_join_slots' not in capacity and \
        capacity.count('rsx_record_batch_room(&s_d3d.draw_count, MAX_DRAWS, NULL, submit_record_capacity_full)') == 1, \
        'the record capacity check is the one of main'
    slot_write = function(backend, 'static void vp_record_slot_write(')
    record_cb = function(backend, 'static void vp_record_cb(')
    assert 'guest_sampler_record(dr);\n    native_depth_clear(dr);\n    vp_record_slot_write(slot, vs_idx, dr);\n}' in record_cb and \
        'guest_sampler_record' not in slot_write and 'native_depth_clear' not in slot_write and \
        'memcpy(dst, st->vertex_constants, (size_t)n * 16u);' in slot_write, \
        'vp_record_cb keeps its two record steps and writes the slot through vp_record_slot_write'
    assert backend.count(REPLAY_DRAW) == 1 and \
        frame.index(REPLAY_BEGIN) < frame.index(OWN_DRAW) < frame.index(REPLAY_DRAW) < \
        frame.index(REPLAY_END, frame.index(REPLAY_BEGIN)), \
        'a record without extra segments keeps its DrawInstanced in the else branch; in the loop each extra segment is one gpu_pso_draw before the depth end'
    assert frame.count('s_draw_seg_count = 0;') == 1 and frame.count('s_draw_arg_count = 0;') == 1 and \
        frame.index(REPLAY_DRAW) < frame.index('s_d3d.draw_count = 0;') < frame.index('s_draw_seg_count = 0;') < \
        frame.index('s_draw_arg_count = 0;') < frame.index(PARITY_LINE), \
        'the segment pool and the argument ring empty once per frame: after the last draw, with the record array, before the parity advance of the batch ring of main'
    # The [SEGMENT] proof line of the port: once a second, only while a switch is on.
    assert frame.count('if (seg_stats_on()) {') == 1 and frame.count('fprintf(stderr, "[SEGMENT] ') == 1 and \
        'gcm_const_packets()' in frame, 'the proof line prints the counts of the port'
    for field in ('merged', 'segments', 'indirect', 'reused', 'copies'):
        assert 's_seg_stats.%s' % field in frame[frame.index('fprintf(stderr, "[SEGMENT] '):], \
            'the proof line names %s' % field
    assert 'vp_seg_at(' not in frame.replace('vp_seg_at(dr, seg_i + 1u, &seg_off, &seg_buf, &seg_verts);', '') \
        .replace('vp_seg_at(dr, run, &run_off, &run_buf, &run_verts);', ''), \
        'the replay reads the ranges of a record through vp_seg_at only'
    # RSX_SEG_INDIRECT: the argument ring, the signature and the ownership adapter.
    assert 'return ((u64)s_d3d.vp_parity * RSX_DRAW_ARGS_MAX + first) * RSX_DRAW_ARG_BYTES;' in \
        function(merge, 'static u64 vp_draw_args_offset(') and '#define RSX_DRAW_ARG_BYTES 16u' in merge and \
        '#define RSX_DRAW_ARGS_MAX' in merge and 'RSX_DRAWS_LIMIT' not in merge, \
        'the argument offset counts 16-byte arguments in the segment of the parity'
    # The batch ring of main: N batches in flight make N + 1 segments of every per-frame buffer.
    assert 'return rsx_batch_ring_segments(batch_ring_depth());' in function(backend, 'static u32 vp_segments(') and \
        'rsx_env_once("RSX_BATCHES_IN_FLIGHT")' in function(backend, 'static uint32_t batch_ring_depth(void)\n{'), \
        'vp_segments() is the segment count of the batch ring of main (RSX_BATCHES_IN_FLIGHT + 1)'
    args = function(merge, 'static u32 vp_seg_args(')
    assert 'if (off % dr->vb_stride) {' in args and 's_draw_arg_count + n < RSX_DRAW_ARGS_MAX' in args and \
        's_draw_arg_count >= RSX_DRAW_ARGS_MAX) return 0;' in args and 'range_buf == *buf &&' in args and \
        'arg[0] = verts; arg[1] = 1u; arg[2] = off / dr->vb_stride; arg[3] = 0u;' in args and \
        args.index('if (off % dr->vb_stride) {') < args.index('arg[0] = verts;'), \
        'an argument is (vertex count, 1, start vertex, 0) of a range with an integer start, in one buffer, inside the ring'
    indirect_on = function(merge, 'static int seg_indirect_on(')
    assert 'rsx_env_once("RSX_SEG_INDIRECT")' in indirect_on and SWITCH_ON in indirect_on, \
        'RSX_SEG_INDIRECT is read once and defaults to off'
    ready = function(backend, 'static int vp_draw_args_ready(')
    assert 'arg.Type = D3D12_INDIRECT_ARGUMENT_TYPE_DRAW;' in ready and 'sd.NumArgumentDescs = 1;' in ready and \
        'sd.pArgumentDescs = &arg;' in ready and 'CreateCommandSignature(s_d3d.device, &sd, NULL,' in ready and \
        'sd.ByteStride = RSX_DRAW_ARG_BYTES;' in ready and 'hp.Type = D3D12_HEAP_TYPE_UPLOAD;' in ready and \
        'D3D12_RESOURCE_STATE_GENERIC_READ' in ready and \
        ready.count(RING_WIDTH) == 1 and \
        ready.index('->CreateCommandSignature(') < ready.index('->CreateCommittedResource(') < ready.index('->Map(') < \
        ready.index('s_draw_args_res = resource;'), \
        'the signature is one draw of 16 bytes without a root signature; the ring is an upload heap with one segment per segment of the batch ring, in the generic read state, as the constant slots'
    adapter = function(backend, 'static void gpu_pso_draw_indirect(')
    assert backend.count('->ExecuteIndirect(') == adapter.count('->ExecuteIndirect(') == 1 and \
        'if (!rsx_gpu_reference_hold(gpu_pso_refs(), pso, &s_gpu_pso_ops)) {' in adapter and \
        adapter.index('rsx_gpu_reference_hold(') < adapter.index('->ExecuteIndirect('), \
        'every ExecuteIndirect goes through gpu_pso_draw_indirect, which holds the pipeline in the list of the batch ring of main, as gpu_pso_draw does'
    shutdown2 = function(backend, 'void rsx_d3d12_backend_shutdown(')
    assert 'if (s_draw_args_res) { s_draw_args_res->lpVtbl->Unmap(s_draw_args_res, 0, NULL);' in shutdown2 and \
        'if (s_draw_signature) { s_draw_signature->lpVtbl->Release(s_draw_signature); s_draw_signature = NULL; }' in shutdown2, \
        'shutdown releases the argument ring and the command signature'
    assert merge.count('if (cb_reuse_on() && st && pv && pv->is_vp && !pv->is_clear &&') == 1 and \
        merge.index('if (cb_reuse_on() && st && pv && pv->is_vp && !pv->is_clear &&') < merge.index('vp_cb_equal(pv, dr, st, dr->vs_idx)) {'), \
        'RSX_CB_REUSE gates the slot reuse; its record is a candidate only when a switch is on (compare)'
    record_cb = function(backend, 'static void vp_record_cb(')
    assert 'vp_record_cb_reuse' not in record_cb and 'vertex_constants_seq' not in record_cb, \
        'vp_record_cb stays the plain copy of the constants'
    assert 'vp_cb_mapped' not in function(merge, 'static int vp_bank_sync(') and \
        'vp_cb_mapped' not in function(merge, 'static void vp_bank_store('), \
        'the copy of the bank comes from the state and is compared in cached memory, never in the write-combined upload heap'
    assert merge.count('s_cb_bank_seq = st->vertex_constants_seq;') == 2, \
        'only vp_bank_store and vp_bank_sync move the write counter of the copy'
    assert function(merge, 'static int vp_bank_sync(').count(
        'memcmp(s_cb_last_bank[i], st->vertex_constants[i], 16u)') == 1, \
        'vp_bank_sync compares each slot written since the last update of the copy'
    # The guest writer counts its constant writes: the per-word path and the packet of the FIFO agree.
    assert commands.count('state->vertex_constants_slot_seq[slot] = ++state->vertex_constants_seq;') == 1 and \
        commands.count('state->vertex_constants_seq = seq0 + count;') == 1 and \
        'u32 vertex_constants_seq;' in header and 'u32 vertex_constants_slot_seq[RSX_MAX_VERTEX_CONSTANTS];' in header and \
        'int rsx_transform_constant_packet(rsx_state* state, u32 method, const u32* words, u32 count);' in header, \
        'the per-word decoder and the FIFO packet both count the writes of each constant slot'
    assert 'state->vertex_constants_slot_seq[slot] = ++state->vertex_constants_seq;' in commands and \
        commands.index('state->vertex_constants[slot][lane] = f;') < \
        commands.index('state->vertex_constants_slot_seq[slot] = ++state->vertex_constants_seq;'), \
        'the per-word store of a constant is followed by the count of the slot'
    for name in FIXTURES:
        text = (ROOT / 'scripts/fixtures' / name).read_text(encoding='utf-8')
        assert 'vp_record_cb_reuse(' in text and 'vp_draw_merge(' in text, \
            'the fixture that compiles the record sites stubs the merge helpers: ' + name


def source(backend, merge, replay, srv):
    record_start = backend.index('typedef struct {\n    u32 vb_byte_offset;')
    record = backend[record_start:backend.index('} D3D12DrawRecord;', record_start) + len('} D3D12DrawRecord;')]
    template = FIXTURE.read_text(encoding='utf-8')
    assert template.count('@SRV@') == 1, 'the fixture needs one @SRV@ placeholder'
    return (template.replace('@RECORD@', record).replace('@HELPERS@', merge).replace('@REPLAY@', replay)
            .replace('@SRV@', srv))


def compile(cc, env, out, name, text):
    src = out / (name + '.c')
    src.write_text(text, encoding='utf-8')
    exe = out / (name + ('.exe' if os.name == 'nt' else ''))
    includes = ['/I' + str(ROOT / 'vendor/ps3recomp/include'), '/I' + str(ROOT / 'vendor/ps3recomp/libs/video')]
    if Path(cc).name.lower() in ('clang-cl', 'clang-cl.exe', 'cl', 'cl.exe'):
        command = [cc, '/nologo', '/std:c11'] + includes + [str(src), '/Fe' + str(exe), '/Fo' + str(out / (name + '.obj'))]
    else:
        # gnu11: the fixture sets its switches with setenv and unsetenv (POSIX, outside ISO C11)
        command = [cc, '-std=gnu11'] + [flag.replace('/I', '-I') for flag in includes] + [str(src), '-o', str(exe)]
    result = subprocess.run(command, cwd=out, env=env, capture_output=True, text=True, timeout=300)
    if result.returncode:
        raise RuntimeError(name + ' did not compile:\n' + result.stdout + result.stderr)
    return exe


def run(exe, out, name, mode, variant):
    result = subprocess.run([str(exe), mode, variant], capture_output=True, text=True, timeout=60)
    return result.returncode == 0 and PASS in result.stdout, result.stdout + result.stderr


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cc', default=None)
    parser.add_argument('--skip-mutants', action='store_true')
    args = parser.parse_args()
    env = None
    if os.name == 'nt':
        from project import build_environment
        env = build_environment()
    cc = args.cc or (env['MV_CLANG'] if env else os.environ.get('CC', 'cc'))
    backend = (VIDEO / 'rsx_d3d12_backend.c').read_text(encoding='utf-8')
    commands = (VIDEO / 'rsx_commands.c').read_text(encoding='utf-8')
    header = (VIDEO / 'rsx_commands.h').read_text(encoding='utf-8')
    audit(backend, commands, header)
    merge = section(backend, MERGE_BEGIN, MERGE_END)
    replay = backend[backend.index(REPLAY_BEGIN):backend.index(REPLAY_END, backend.index(REPLAY_BEGIN))]
    srv = function(backend, CTZ_SIGNATURE) + '\n' + function(backend, SRV_SIGNATURE)
    failures = 0
    with tempfile.TemporaryDirectory(prefix='rsx_draw_merge_') as folder:
        out = Path(folder)
        exe = compile(cc, env, out, 'current', source(backend, merge, replay, srv))
        for mode in MODES:
            for variant in VARIANTS:
                ok, output = run(exe, out, 'current', mode, variant)
                if not ok:
                    failures += 1
                    print('FAIL %s %s\n%s' % (mode, variant, output))
        if not args.skip_mutants:
            for name, part, old, new in MUTANTS:
                texts = {'merge': merge, 'replay': replay, 'srv': srv}
                if texts[part].count(old) != 1:
                    raise RuntimeError('mutant control did not find its text once: ' + name)
                texts[part] = texts[part].replace(old, new)
                try:
                    exe = compile(cc, env, out, 'mutant', source(backend, texts['merge'], texts['replay'], texts['srv']))
                except RuntimeError as error:
                    failures += 1
                    print('MUTANT DID NOT COMPILE %s\n%s' % (name, error))
                    continue
                caught = []
                for mode in MODES:
                    for variant in VARIANTS:
                        ok, output = run(exe, out, 'mutant', mode, variant)
                        if not ok:
                            caught.append((mode, variant, output))
                if not caught:
                    failures += 1
                    print('MUTANT SURVIVED %s' % name)
                else:
                    mode, variant, output = caught[0]
                    # The first failure of the process output.
                    lines = output.strip().splitlines()
                    reason = next((line for line in lines if line.startswith('FAIL ')), lines[-1])
                    print('mutant %s: %s/%s: %s' % (name, mode, variant, reason))
            for name, changes in AUDIT_MUTANTS:
                texts = {'backend': backend, 'commands': commands}
                for change in changes:
                    part, old, new = change if len(change) == 3 else ('backend',) + change
                    if texts[part].count(old) != 1:
                        raise RuntimeError('audit mutant control did not find its text once: %s (%d)' % (name, texts[part].count(old)))
                    texts[part] = texts[part].replace(old, new)
                try:
                    audit(texts['backend'], texts['commands'], header)
                except AssertionError:
                    print('audit mutant %s: rejected' % name)
                else:
                    failures += 1
                    print('AUDIT MUTANT SURVIVED %s' % name)
    if failures:
        raise SystemExit('FAIL rsx_draw_merge: %d failure(s)' % failures)
    print(PASS + ': %d modes, %d mutants' % (
        len(MODES) * len(VARIANTS), 0 if args.skip_mutants else len(MUTANTS) + len(AUDIT_MUTANTS)))


if __name__ == '__main__':
    main()
