#!/usr/bin/env python3
"""Game-free checks for the pass timer (rsx_pass.csv), the constant slot reuse
(RSX_CB_REUSE), the merge of state-equal draws (RSX_DRAW_MERGE) and the merge
of draws at other vertex ranges (RSX_SEG_MERGE).

1. Audits the production text: the guest writer counts its constant writes,
   the three record sites go through vp_record_cb_reuse and vp_draw_merge,
   with the viewport of the new record before the merge test, the pass timer
   sits at the prep loop, the replay draw, the clear record, the batch end
   and the shutdown, the timed draw callbacks are registered, every record
   site resets the segments of its record, each extra segment is one GPU draw
   through gpu_pso_draw, and the segment pool empties once per frame after
   its last draw.
2. Compiles the production record, pass timer, merge helpers and the replay
   of the extra segments with an authored fixture: equal draws merge; one
   changed constant, the same bytes written again, the wrap of the write
   counter, a live fragment program, a feedback draw, an arena gap, an odd
   vertex count and each compared field keep the records apart; each switch,
   the debug camera, RSX_VP_RAW and the fallback projection change the
   result; rsx_pass.csv holds one row per pass and batch with one refusal
   column per rule of the merge and one column per primitive group; a pass
   CSV that can not open writes no row and keeps the one second report.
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
PASS = 'PASS RSX pass timer, constant slot reuse and draw merge'
PASS_BEGIN = '/* ---- Pass timer (rsx_pass.csv)'
PASS_END = '/* End of the pass timer. */'
MERGE_BEGIN = '/* ---- Constant slot reuse and state-equal draw merge'
MERGE_END = '/* End of the constant slot reuse and the draw merge. */'
JOIN_BEGIN = '/* ---- Group fast path of the native pass (issue 333): begin'
JOIN_END_FULL = '/* ---- Group fast path of the native pass (issue 333): end ---------------- */\n'
REPLAY_BEGIN = '                else if (dr->seg_count && seg_indirect_on() && vp_draw_args_ready()) {\n'
REPLAY_DRAW = '                    gpu_pso_draw(next_pso, seg_verts, seg_off / dr->vb_stride);\n'
REPLAY_END = 'native_depth_end(dr);'
OWN_DRAW = 'gpu_pso_draw(next_pso, dr->vertex_count, dr->vb_byte_offset / dr->vb_stride);'
INDIRECT = 'gpu_pso_draw_indirect(next_pso, n, s_draw_args_res, vp_draw_args_offset(first));'
ARG_RESET = '    s_draw_arg_count = 0;   /* their indirect arguments */\n'
MODES = ('default', 'no-reuse', 'no-merge', 'no-both', 'no-seg')
VARIANTS = ('none', 'zoom', 'raw', 'garbage', 'nofix', 'nob1', 'pass-off', 'nocsv', 'noind')
RESET = 'dr->seg_first = dr->seg_count = dr->seg_verts = 0;'
POOL_RESET = "    s_draw_seg_count = 0;   /* the extra segments of the frame's records */\n"
LOOP_HEAD = '            phase_draw_batch_begin();\n            for (u32 d = 0; d < s_d3d.draw_count && d < MAX_DRAWS; d++) {\n'

# name, part, old text, new text. Part: merge, pass or replay (the fixture compiles it).
MUTANTS = [
    # Group fast path of the native pass (issue 333): a joined draw is a range of the record of
    # its group with a constant slot of its own, above the slots of the records.
    ('join-range-without-its-own-slot', 'merge', '    seg->cb_slot = slot;\n', ''),
    ('join-writes-no-constants', 'merge', '    vp_record_slot_write(slot, pv->vs_idx, pv);\n', ''),
    ('join-ignores-the-host-draw', 'merge', '    if (pv->begin_epoch != host_epoch) return 0;\n', ''),
    ('join-slot-taken-from-the-records', 'merge',
     '    return MAX_DRAWS - 1u - s_join_slots++;', '    return s_join_slots++;'),
    ('join-slot-without-room-for-the-records', 'merge',
     'if (MAX_DRAWS - 1u - s_join_slots <= s_d3d.draw_count) return RSX_NO_CB_SLOT;',
     'if (MAX_DRAWS - 1u - s_join_slots < s_d3d.draw_count) return RSX_NO_CB_SLOT;'),
    ('join-skips-the-vertex-program-test', 'merge', '    if (!same_program) return 0;\n', ''),
    ('join-of-a-draw-that-reads-a-cpu-surface', 'merge',
     '    if (pv->cpu_address[0] | pv->cpu_address[1] | pv->cpu_address[2] | pv->cpu_address[3] ||\n'
     '        (deform_on() && s_deform.buffer)) return 0;\n',
     '    if (0) return 0;\n'),
    ('argument-run-crosses-a-range-with-other-constants', 'merge',
     '           vp_seg_cb_slot(dr, at + n) == vp_seg_cb_slot(dr, at) &&\n', ''),
    ('indirect-run-keeps-the-record-constants', 'replay', '                        if (run_slot != bound_slot) {',
     '                        if (0 && run_slot != bound_slot) {'),
    ('drawn-segment-keeps-the-record-constants', 'replay', '                    if (seg_slot != seg_bound_slot) {',
     '                    if (0 && seg_slot != seg_bound_slot) {'),
    ('replay-binds-only-b0-of-a-joined-range', 'replay',
     '                            if (s_d3d.vp_fpcb)\n'
     '                                s_d3d.cmd_list->lpVtbl->SetGraphicsRootConstantBufferView(s_d3d.cmd_list, 2,\n'
     '                                    vp_fpcb_gpu + (u64)run_slot * VP_FPCB_STRIDE);\n'
     '                            bound_slot = run_slot;\n',
     '                            bound_slot = run_slot;\n'),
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
     '        seg->vertex_count = dr->vertex_count;\n        seg->cb_slot = RSX_SEG_CB_RECORD;\n        pv->seg_verts += dr->vertex_count;\n',
     '        seg->vertex_count = dr->vertex_count;\n        seg->cb_slot = RSX_SEG_CB_RECORD;\n'),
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
     '           vp_seg_cb_slot(dr, at + n) == vp_seg_cb_slot(dr, at) &&\n'
     '           s_draw_arg_count + n < RSX_DRAW_ARGS_MAX) {\n',
     ') return 0;\n    while (vp_seg_at(dr, at + n, &off, &range_buf, &verts) && range_buf == *buf &&\n'
     '           vp_seg_cb_slot(dr, at + n) == vp_seg_cb_slot(dr, at)) {\n'),
    ('arguments-across-two-buffers', 'merge', 'while (vp_seg_at(dr, at + n, &off, &range_buf, &verts) && range_buf == *buf &&',
     'while (vp_seg_at(dr, at + n, &off, &range_buf, &verts) &&'),
    ('indirect-switch-ignored', 'merge', '    const char* e = rsx_env_once("RSX_SEG_INDIRECT");\n    return e ? atoi(e) != 0 : 1;\n',
     '    const char* e = rsx_env_once("RSX_SEG_INDIRECT");\n    return 1;\n'),
    # The argument ring of a parity is written again only after its draws: a reset inside the replay
    # reuses the arguments of a record before the GPU reads them.
     ('argument-range-reused-before-its-draw', 'replay',
      INDIRECT + '\n                            run += n;\n',
      INDIRECT + '\n                            s_draw_arg_count = 0;\n                            run += n;\n'),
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
    ('bank-store-skipped', 'merge', '            if (s_cb_bank_fresh) vp_bank_sync(st);\n            else vp_bank_store(st);\n',
     '            if (s_cb_bank_fresh) vp_bank_sync(st);\n'),
    ('bank-ok-stays-unequal', 'merge',
     '            else vp_bank_store(st);\n            s_cb_bank_ok = 1;\n',
     '            else vp_bank_store(st);\n'),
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
    ('merge-other-samplers', 'merge', 'if (!repeat && memcmp(pv->sampler, dr->sampler, sizeof dr->sampler)) ', 'if (0) '),
    ('merge-other-depth-stencil', 'merge', 'pv->blend_key != dr->blend_key || pv->ds_key != dr->ds_key ||',
     'pv->blend_key != dr->blend_key ||'),
    ('merge-across-viewport-change', 'merge', 'pv->zeta_off != dr->zeta_off || pv->vp_x != dr->vp_x || pv->vp_y != dr->vp_y ||',
     'pv->zeta_off != dr->zeta_off ||'),
    ('reuse-other-alpha-ref', 'merge', 'dr->alpha_ref_raw != pv->alpha_ref_raw || dr->rt_fmt != pv->rt_fmt ||',
     'dr->rt_fmt != pv->rt_fmt ||'),
    ('merge-other-alpha-ctl', 'merge', 'if (!repeat && (pv->fp_ctrl != dr->fp_ctrl || pv->alpha_ctl != dr->alpha_ctl)) ', 'if (pv->fp_ctrl != dr->fp_ctrl) '),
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
    ('merge-other-textures', 'merge', 'if (!repeat && memcmp(pv->tex, dr->tex, sizeof dr->tex)) ', 'if (memcmp(pv->tex, dr->tex, 1u)) '),
    ('merge-other-cpu-surface', 'merge',
     'memcmp(pv->cpu_address, dr->cpu_address, sizeof dr->cpu_address) ||\n'
     '        memcmp(pv->cpu_pitch, dr->cpu_pitch, sizeof dr->cpu_pitch) ||\n',
     '0 ||\n'),
    ('merge-other-raster-state', 'merge', 'pv->cull != dr->cull || pv->bias_key != dr->bias_key || pv->cmask != dr->cmask ||',
     'pv->cull != dr->cull ||'),
    ('merge-other-stencil-reference', 'merge', 'pv->stencil_ref != dr->stencil_ref)) return merge_refused(dr, MR_RASTER);', '0)) return merge_refused(dr, MR_RASTER);'),
    ('merge-other-targets', 'merge', 'pv->rt_off != dr->rt_off || memcmp(pv->rt_mrt, dr->rt_mrt, sizeof dr->rt_mrt) ||', '0 ||'),
    ('merge-other-program-control', 'merge', 'if (!repeat && (pv->fp_ctrl != dr->fp_ctrl || pv->alpha_ctl != dr->alpha_ctl)) ', 'if (pv->alpha_ctl != dr->alpha_ctl) '),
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
    ('pass-loses-guest-draws', 'pass', 'p->guest_draws++;', ''),
    ('pass-loses-merged-draws', 'merge', 'if (pass_profile_on()) pass_of(pv)->merged++;', ''),
    ('pass-loses-reused-slots', 'merge', 'if (pass_profile_on()) pass_of(dr)->reused++;', ''),
    ('pass-loses-replay-time', 'pass', 'if (s_pass_replay_t0 >= 0.0) p->replay += now - s_pass_replay_t0;', ''),
    ('pass-loses-capture-time', 'pass', 'p->capture += now - s_pass_capture_t0;', ''),
    ('pass-loses-prep-time', 'pass', 'pass_of(dr)->prep += seconds;', ''),
    ('pass-verts-lose-segments', 'pass', 'p->verts += dr->vertex_count + dr->seg_verts;', 'p->verts += dr->vertex_count;'),
    ('pass-primitive-not-counted', 'pass', 'if (primitive) p->prims[pass_prim_bucket(primitive)]++;', ''),
    ('pass-primitive-in-wrong-group', 'pass', '    case RSX_PRIMITIVE_QUADS: return 1;\n', '    case RSX_PRIMITIVE_QUADS: return 0;\n'),
    ('pass-report-without-a-row-limit', 'pass', '    if (n > PASS_REPORT_ROWS) n = PASS_REPORT_ROWS;\n', ''),
    ('pass-report-keeps-the-smallest-parts', 'pass',
     'if (c > b || (c == b && pick[j] < pick[best])) best = j;',
     'if (c < b || (c == b && pick[j] < pick[best])) best = j;'),
    ('pass-report-rows-out-of-table-order', 'pass',
     'for (u32 j = i + 1u; j < n; j++) if (pick[j] < pick[best]) best = j;',
     'for (u32 j = i + 1u; j < n; j++) if (pick[j] > pick[best]) best = j;'),
    ('pass-report-drops-the-overflow-row', 'pass',
     '    for (u32 i = 0; i < n + 1u; i++) {\n        const u32 k = i < n ? pick[i] : RSX_PASS_SLOTS;\n',
     '    for (u32 i = 0; i < n; i++) {\n        const u32 k = pick[i];\n'),
    ('pass-row-loses-primitives', 'pass', 'fprintf(s_pass_csv, ",%llu", (unsigned long long)p->prims[k]);',
     'fprintf(s_pass_csv, ",0");'),
    ('pass-sum-loses-primitives', 'pass', 'for (u32 k = 0; k < RSX_PASS_PRIMS; k++) t->prims[k] += p->prims[k];', ''),
    ('pass-row-of-next-frame', 'pass', '(unsigned long long)(s_d3d.frame_count - 1), GetCurrentThreadId(), now * 1000.0,',
     '(unsigned long long)(s_d3d.frame_count), GetCurrentThreadId(), now * 1000.0,'),
    ('pass-cpu-without-capture', 'pass', 'p->replay * 1000.0, (p->capture + p->prep + p->replay) * 1000.0);',
     'p->replay * 1000.0, (p->prep + p->replay) * 1000.0);'),
    ('pass-ignores-target-size', 'pass', 'key.rt3 = dr->rt_mrt[2]; key.zeta = dr->zeta_off; key.w = dr->rt_w; key.h = dr->rt_h;',
     'key.rt3 = dr->rt_mrt[2]; key.zeta = dr->zeta_off; key.w = 0; key.h = 0;'),
    ('pass-ignores-depth-target', 'pass', 'key.rt3 = dr->rt_mrt[2]; key.zeta = dr->zeta_off; key.w = dr->rt_w; key.h = dr->rt_h;',
     'key.rt3 = dr->rt_mrt[2]; key.zeta = 0; key.w = dr->rt_w; key.h = dr->rt_h;'),
    ('pass-report-keeps-sums', 'pass', '    memset(s_pass_sum, 0, sizeof s_pass_sum);\n    s_pass_sum_n = 0;\n}', '}'),
    ('pass-overflow-key-zero', 'pass',
     '    p->rt0 = RSX_PASS_OVERFLOW_KEY; p->rt1 = RSX_PASS_OVERFLOW_KEY; p->rt2 = RSX_PASS_OVERFLOW_KEY;\n'
     '    p->rt3 = RSX_PASS_OVERFLOW_KEY; p->zeta = RSX_PASS_OVERFLOW_KEY; p->w = RSX_PASS_OVERFLOW_KEY;\n'
     '    p->h = RSX_PASS_OVERFLOW_KEY;\n',
     '    p->rt0 = 0u; p->rt1 = 0u; p->rt2 = 0u;\n    p->rt3 = 0u; p->zeta = 0u; p->w = 0u;\n    p->h = 0u;\n'),
    ('pass-switch-ignored', 'pass', 'v = phase_on() && (e ? atoi(e) != 0 : 1);', 'v = 1;'),
    ('pass-batch-keeps-table', 'pass', '    s_pass_n = 0; s_pass_overflow = 0; s_pass_last = NULL;\n', ''),
    ('pass-capture-end-noted', 'pass', '    s_pass_capture_t0 = now;\n}\n/* SRV window', '}\n/* SRV window'),
     ('count-rule-4-as-rule-3', 'merge', '        return merge_refused(dr, MR_CONTIGUOUS);', '        return merge_refused(dr, MR_LAYOUT);'),
    ('count-rule-11-as-rule-10', 'merge', '!vp_cb_equal(pv, dr, st, dr->vs_idx)) return merge_refused(dr, MR_CONSTANTS);',
     '!vp_cb_equal(pv, dr, st, dr->vs_idx)) return merge_refused(dr, MR_FEEDBACK);'),
    ('count-rule-8-lost', 'merge', 'if (!repeat && memcmp(pv->tex, dr->tex, sizeof dr->tex)) return merge_refused(dr, MR_RESOURCES);',
     'if (!repeat && memcmp(pv->tex, dr->tex, sizeof dr->tex)) return 0;'),
    ('count-rule-1-lost', 'merge', 'pv->index_count || dr->index_count) return merge_refused(dr, MR_RECORD);',
     'pv->index_count || dr->index_count) return 0;'),
    ('count-rule-2-as-rule-1', 'merge', 'if (tail_verts % 3u || dr->vertex_count % 3u) return merge_refused(dr, MR_TRIPLES);',
     'if (tail_verts % 3u || dr->vertex_count % 3u) return merge_refused(dr, MR_RECORD);'),
    ('count-rule-9-as-rule-8', 'merge', 'memcmp(pv->cpu_pitch, dr->cpu_pitch, sizeof dr->cpu_pitch) ||\n',
     'memcmp(pv->cpu_pitch, dr->cpu_pitch, sizeof dr->cpu_pitch)) return merge_refused(dr, MR_RESOURCES);\n        if (0 ||\n'),
    ('count-sampler-as-cpu-surface', 'merge',
     'if (!repeat && memcmp(pv->sampler, dr->sampler, sizeof dr->sampler)) return merge_refused(dr, MR_RESOURCES);',
     'if (!repeat && memcmp(pv->sampler, dr->sampler, sizeof dr->sampler)) return merge_refused(dr, MR_CPU_SURFACE);'),
    ('count-rule-index-shifted', 'merge', 'pass_of(dr)->refused[rule - 1]++;', 'pass_of(dr)->refused[rule % RSX_MERGE_RULES]++;'),
    ('count-in-first-pass', 'merge', '    if (pass_profile_on()) pass_of(dr)->refused[rule - 1]++;',
     '    if (pass_profile_on()) s_pass[0].refused[rule - 1]++;'),
    ('pass-row-loses-refusals', 'pass', 'fprintf(s_pass_csv, ",%llu", (unsigned long long)p->refused[r]);',
     'fprintf(s_pass_csv, ",0");'),
    ('pass-csv-guard-ignored', 'pass', '\n        if (s_pass_csv) {\n', '\n        if (s_pass_csv || 1) {\n'),
    ('pass-null-csv-write', 'pass',
     "            fputc('\\n', s_pass_csv);\n        }\n",
     "        }\n        if (!s_pass_csv) fputc('\\n', s_pass_csv);\n"),
    ('pass-sum-loses-refusals', 'pass', 'for (u32 r = 0; r < RSX_MERGE_RULES; r++) t->refused[r] += p->refused[r];', ''),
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
    '        draw_repeat_keep(dr);\n'
    '    repeated_2: ;\n'
    '        cpu_surface_capture(dr);\n'
    '        if (vp_draw_merge(dr, first, count, 1, primitive)) { vp_vs_unref(dr->vs_idx); return; }\n'
    '        rsx_deform_capture(dr, first, count, 1, primitive, 0);\n')
VIEWPORT = (INDEXED_SITE[INDEXED_SITE.index('        if (s_d3d.current_rsx_state) {\n'):
            INDEXED_SITE.index('        draw_repeat_keep(dr);\n')])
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
    ('clear-counted-in-a-primitive-group', [(
        'if (pass_profile_on()) pass_capture_end(0);', 'if (pass_profile_on()) pass_capture_end(1);')]),
    ('draw-counted-in-no-primitive-group', [(
        '    d3d12_draw_indexed(ud, primitive, first, count);\n    pass_capture_end(primitive);',
        '    d3d12_draw_indexed(ud, primitive, first, count);\n    pass_capture_end(0);')]),
    ('report-loses-primitive-groups', [(
        '            " prim=%.0f/%.0f/%.0f/%.0f/%.0f\\n",\n', '            "\\n",\n')]),
    ('argument-ring-never-empties', [(ARG_RESET, '')]),
    ('argument-ring-emptied-before-its-draws', [(ARG_RESET, ''), (LOOP_HEAD, LOOP_HEAD.replace(
        '            for (u32 d', '            s_draw_arg_count = 0;\n            for (u32 d'))]),
    ('indirect-gate-ignores-the-segments', [(REPLAY_BEGIN,
        '                else if (seg_indirect_on() && vp_draw_args_ready()) {\n')]),
    ('indirect-adapter-without-hold', [(
        '    if (!rsx_gpu_reference_hold(&s_gpu_pso_refs, pso, &s_gpu_pso_ops)) {\n'
        '        fprintf(stderr, "[D3D12] Recorded PSO reference capacity exceeded or invalid pipeline\\n");\n'
        '        abort();\n    }\n    s_d3d.cmd_list->lpVtbl->ExecuteIndirect(',
        '    s_d3d.cmd_list->lpVtbl->ExecuteIndirect(')]),
    ('indirect-draw-outside-the-adapter', [(
        '    s_d3d.cmd_list->lpVtbl->ExecuteIndirect(s_d3d.cmd_list, s_draw_signature, count, args, offset, NULL, 0);',
        '    s_d3d.cmd_list->lpVtbl->DrawInstanced(s_d3d.cmd_list, count, 1, 0, 0);')]),
    ('signature-of-two-arguments', [('        sd.NumArgumentDescs = 1;\n', '        sd.NumArgumentDescs = 2;\n')]),
    ('signature-without-argument-descriptors', [('        sd.pArgumentDescs = &arg;\n', '')]),
    ('signature-stride-of-eight', [('        sd.ByteStride = RSX_DRAW_ARG_BYTES;\n', '        sd.ByteStride = 8u;\n')]),
    ('argument-ring-in-a-default-heap', [(
        'hp.Type = D3D12_HEAP_TYPE_UPLOAD;\n    D3D12_RESOURCE_DESC bd = {0};\n'
        '    bd.Dimension = D3D12_RESOURCE_DIMENSION_BUFFER;\n    bd.Width = 2ull * RSX_DRAW_ARGS_MAX',
        'hp.Type = D3D12_HEAP_TYPE_DEFAULT;\n    D3D12_RESOURCE_DESC bd = {0};\n'
        '    bd.Dimension = D3D12_RESOURCE_DIMENSION_BUFFER;\n    bd.Width = 2ull * RSX_DRAW_ARGS_MAX')]),
    ('argument-ring-of-one-parity', [('    bd.Width = 2ull * RSX_DRAW_ARGS_MAX * RSX_DRAW_ARG_BYTES;\n',
                                      '    bd.Width = RSX_DRAW_ARGS_MAX * RSX_DRAW_ARG_BYTES;\n')]),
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
    assert 'if (pass_profile_on()) pass_of(dr)->refused[rule - 1]++;' in function(merge, 'static int merge_refused('), \
        'a refusal counts in the pass of the refused draw, only under RSX_PASS_PROFILE'
    # RSX_SEG_MERGE.
    seg_on = function(merge, 'static int seg_merge_on(')
    assert 'rsx_env_once("RSX_SEG_MERGE")' in seg_on and 'v = e ? atoi(e) != 0 : 1;' in seg_on, \
        'RSX_SEG_MERGE is read once and defaults to on'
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
    # Group fast path of the native pass (issue 333): the join slots empty with the segment pool,
    # before the frame half changes; the records stop below them; a run of indirect arguments
    # stops at a range with other constants.
    assert frame.count('    s_draw_seg_count = 0;   /* the extra segments of the frame\'s records */\n'
                       '    s_join_slots = 0;       /* and the constant slots of their joined draws */\n') == 1 and \
        frame.index('    s_join_slots = 0;') < frame.index('s_d3d.vp_parity ^= 1;'), \
        'the join slots empty with the segment pool, before the frame half changes'
    capacity = function(backend, 'static void ensure_draw_record_capacity(')
    assert 'const u32 record_limit = MAX_DRAWS - s_join_slots;' in capacity and \
        capacity.count('rsx_record_batch_room(&s_d3d.draw_count, record_limit,') == 1, \
        'the records stop below the join slots'
    assert function(backend, 'static void ensure_draw_record_capacity(').index('const u32 record_limit') < \
        function(backend, 'static void ensure_draw_record_capacity(').index('cpu_surface_flush_recorded(0);'), \
        'the record limit is fixed before the drain of the capacity check'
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
        frame.index('s_draw_arg_count = 0;') < frame.index('s_d3d.vp_parity ^= 1;'), \
        'the segment pool and the argument ring empty once per frame: after the last draw, with the record array, before the parity flip'
    assert 'vp_seg_at(' not in frame.replace('vp_seg_at(dr, seg_i + 1u, &seg_off, &seg_buf, &seg_verts);', '') \
        .replace('vp_seg_at(dr, run, &run_off, &run_buf, &run_verts);', ''), \
        'the replay reads the ranges of a record through vp_seg_at only'
    # RSX_SEG_INDIRECT: the argument ring, the signature and the ownership adapter.
    assert 'return ((u64)s_d3d.vp_parity * RSX_DRAW_ARGS_MAX + first) * RSX_DRAW_ARG_BYTES;' in \
        function(merge, 'static u64 vp_draw_args_offset(') and '#define RSX_DRAW_ARG_BYTES 16u' in merge and \
        '#define RSX_DRAW_ARGS_MAX' in merge and 'RSX_DRAWS_LIMIT' not in merge, \
        'the argument offset counts 16-byte arguments in the half of the parity'
    args = function(merge, 'static u32 vp_seg_args(')
    assert 'if (off % dr->vb_stride) {' in args and 's_draw_arg_count + n < RSX_DRAW_ARGS_MAX' in args and \
        's_draw_arg_count >= RSX_DRAW_ARGS_MAX) return 0;' in args and 'range_buf == *buf &&' in args and \
        'arg[0] = verts; arg[1] = 1u; arg[2] = off / dr->vb_stride; arg[3] = 0u;' in args and \
        args.index('if (off % dr->vb_stride) {') < args.index('arg[0] = verts;'), \
        'an argument is (vertex count, 1, start vertex, 0) of a range with an integer start, in one buffer, inside the ring'
    indirect_on = function(merge, 'static int seg_indirect_on(')
    assert 'rsx_env_once("RSX_SEG_INDIRECT")' in indirect_on and 'return e ? atoi(e) != 0 : 1;' in indirect_on, \
        'RSX_SEG_INDIRECT is read once and defaults to on'
    ready = function(backend, 'static int vp_draw_args_ready(')
    assert 'arg.Type = D3D12_INDIRECT_ARGUMENT_TYPE_DRAW;' in ready and 'sd.NumArgumentDescs = 1;' in ready and \
        'sd.pArgumentDescs = &arg;' in ready and 'CreateCommandSignature(s_d3d.device, &sd, NULL,' in ready and \
        'sd.ByteStride = RSX_DRAW_ARG_BYTES;' in ready and 'hp.Type = D3D12_HEAP_TYPE_UPLOAD;' in ready and \
        'D3D12_RESOURCE_STATE_GENERIC_READ' in ready and \
        'bd.Width = 2ull * RSX_DRAW_ARGS_MAX * RSX_DRAW_ARG_BYTES;' in ready and \
        ready.index('->CreateCommandSignature(') < ready.index('->CreateCommittedResource(') < ready.index('->Map(') < \
        ready.index('s_draw_args_res = resource;'), \
        'the signature is one draw of 16 bytes without a root signature; the ring is a two-parity upload heap in the generic read state, as the constant slots'
    adapter = function(backend, 'static void gpu_pso_draw_indirect(')
    assert backend.count('->ExecuteIndirect(') == adapter.count('->ExecuteIndirect(') == 1 and \
        'if (!rsx_gpu_reference_hold(&s_gpu_pso_refs, pso, &s_gpu_pso_ops)) {' in adapter and \
        adapter.index('rsx_gpu_reference_hold(') < adapter.index('->ExecuteIndirect('), \
        'every ExecuteIndirect goes through gpu_pso_draw_indirect, which holds the pipeline as gpu_pso_draw does'
    shutdown2 = function(backend, 'void rsx_d3d12_backend_shutdown(')
    assert 'if (s_draw_args_res) { s_draw_args_res->lpVtbl->Unmap(s_draw_args_res, 0, NULL);' in shutdown2 and \
        'if (s_draw_signature) { s_draw_signature->lpVtbl->Release(s_draw_signature); s_draw_signature = NULL; }' in shutdown2, \
        'shutdown releases the argument ring and the command signature'
    # The pass timer.
    timer = section(backend, PASS_BEGIN, PASS_END)
    assert 'getenv(' not in timer, 'the pass timer reads its switches through rsx_env_once'
    assert 'v = phase_on() && (e ? atoi(e) != 0 : 1);' in function(timer, 'static int pass_profile_on('), \
        'RSX_PASS_PROFILE stops the pass timer; RSX_PHASE_STATS or RSX_PHASE_CSV must be on'
    for call in ('if (pass_profile_on()) pass_batch_write(now);', 'if (pass_profile_on()) pass_report(ms);',
                 'if (pass_profile_on()) pass_replay_draw(dr);', 'if (pass_profile_on()) pass_prep_add(dr, _ps1 - _sv0);',
                 'if (pass_profile_on()) s_pass_replay_t0 = ph_replay;'):
        assert frame.count(call) == 1, 'one call in render_frame: ' + call
    assert frame.index('if (pass_profile_on()) pass_batch_write(now);') < frame.index('#define PH_ADD(k)') and \
        frame.index('if (pass_profile_on()) pass_batch_write(now);') > frame.index('fprintf(s_phase_csv, "%llu,%lu,'), \
        'the pass rows follow the phase row of the batch'
    assert frame.index('if (pass_profile_on()) pass_replay_draw(dr);') > frame.index('if (phase_on()) { s_phase.draws++;'), \
        'the replay time of a record is noted at its draw'
    assert frame.index('pass_prep_add(dr, _ps1 - _sv0);') > frame.index('shader_prepare_draw(dr,shader_prefetch_pass);'), \
        'the prep time of a record covers its SRV window and its PSO lookup'
    assert '#define RSX_MERGE_RULES 11' in timer and 'u64 refused[RSX_MERGE_RULES];' in timer and \
        '#define RSX_PASS_PRIMS 5' in timer and 'u64 prims[RSX_PASS_PRIMS];' in timer and \
        '"mr1,mr2,mr3,mr4,mr5,mr6,mr7,mr8,mr9,mr10,mr11,"\n' \
        '                    "prim_triangles,prim_quads,prim_strips,prim_fans,prim_other\\n");' in timer and \
        'fprintf(s_pass_csv, ",%llu", (unsigned long long)p->refused[r]);' in timer and \
        'fprintf(s_pass_csv, ",%llu", (unsigned long long)p->prims[k]);' in timer and \
        'for (u32 k = 0; k < RSX_PASS_PRIMS; k++) t->prims[k] += p->prims[k];' in timer, \
        'rsx_pass.csv holds one refusal column per rule of the merge and one column per primitive group'
    assert 'if (primitive) p->prims[pass_prim_bucket(primitive)]++;' in function(timer, 'static void pass_capture_end(') and \
        function(timer, 'static void pass_capture_end(').startswith('static void pass_capture_end(u32 primitive)'), \
        'a draw counts in the group of its guest primitive; a clear in none'
    assert '#define RSX_PASS_SLOTS 64' in timer and '#define RSX_PASS_OVERFLOW_KEY 0xFFFFFFFFu' in timer, \
        'build 5: the table of the passes of a batch has 64 slots and names the key of the overflow row'
    wrapper = function(timer, 'static void pass_report(')
    assert wrapper.startswith('static void pass_report(double ms)') and wrapper.count('pass_report_to(stderr, ms);') == 1 and \
        'fprintf' not in wrapper, 'pass_report prints to the error stream and starts the sums again'
    to = function(timer, 'static void pass_report_to(')
    assert to.startswith('static void pass_report_to(FILE* out, double ms)') and 'fprintf(stderr' not in to and \
        to.count('k == RSX_PASS_SLOTS ? "overflow " : ""') == 1 and \
        'if (k == RSX_PASS_SLOTS) { keyed = *t; pass_overflow_key(&keyed); t = &keyed; }' in to, \
        'the line of the passes beyond the report table starts with the word overflow and prints the overflow key'
    assert 'if (!s_pass_overflow) pass_overflow_reset();' in function(timer, 'static RsxPassStats* pass_of(') and \
        function(timer, 'static void pass_batch_write(').count('    pass_overflow_reset();\n') == 1 and \
        'memset(&s_pass[RSX_PASS_SLOTS], 0, sizeof s_pass[RSX_PASS_SLOTS]);' not in timer, \
        'the row of the passes beyond the table has the overflow key at the first such pass and after each batch'
    overflow_key = function(timer, 'static void pass_overflow_key(')
    assert overflow_key.count('RSX_PASS_OVERFLOW_KEY') == 7 and 'memset' not in overflow_key and \
        'pass_report_to' not in overflow_key, \
        'pass_overflow_key sets the seven key fields and no count'
    report = to
    at = [report.index('(double)t->refused[%d] * ms' % r) for r in range(11)]
    at += [report.index('(double)t->prims[%d] * ms' % r) for r in range(5)]
    assert at == sorted(at) and report.count('%.0f') == 16 and report.count('prim=%.0f/%.0f/%.0f/%.0f/%.0f') == 1, \
        'the one second report prints the eleven refusal counts and the five primitive groups in order'
    assert 'if (cb_reuse_on() && st && pv && pv->is_vp && !pv->is_clear &&' in merge and \
        merge.index('if (cb_reuse_on() && st && pv && pv->is_vp && !pv->is_clear &&') < merge.index('vp_cb_equal(pv, dr, st, dr->vs_idx)) {'), \
        'RSX_CB_REUSE gates the slot reuse only'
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
    assert 'if (pass_profile_on()) pass_capture_end(0);' in function(backend, 'static void record_surface_clear('), \
        'a clear record ends a capture segment and counts in no primitive group'
    for name in ('d3d12_draw_arrays_timed', 'd3d12_draw_indexed_timed'):
        body = function(backend, 'static void ' + name + '(')
        assert body.count('pass_capture_end(primitive);') == 1 and \
            body.index('pass_capture_end(primitive);') > body.index('    d3d12_'), \
            'the timed draw callback notes its end after the production callback, with the guest primitive: ' + name
    assert backend.count('pass_capture_end();') == 0, 'no capture end without a primitive'
    init = function(backend, 'int rsx_d3d12_backend_init(u32 width, u32 height, const char* title)')
    slots_fixture = FIXTURE.read_text(encoding='utf-8')
    assert 'case_pass_slots(csv);' in slots_fixture and 'static void case_pass_slots(const char* csv)' in slots_fixture and \
        '[RSXPASS] overflow FFFFFFFF.' in slots_fixture and slots_fixture.count('for (u32 i = 0; i < 33; i++) {') == 2 and \
        slots_fixture.count('for (u32 i = 0; i <= RSX_PASS_SLOTS; i++) {') == 2, \
        'the fixture holds the case of build 5: 33 distinct passes have 33 rows, and the overflow row has its key'
    assert '#define PASS_REPORT_ROWS 12u' in backend and 's_pass_sum[40].capture = 4.0;' in slots_fixture and \
        'CHECK(lines == PASS_REPORT_ROWS + 1 && overflows == 1);' in slots_fixture, \
        'the [RSXPASS] report prints the 12 passes with the largest part of the frame and the overflow row'
    assert init.count('= pass_profile_on() ? d3d12_draw_arrays_timed : d3d12_draw_arrays;') == 1 and \
        init.count('= pass_profile_on() ? d3d12_draw_indexed_timed : d3d12_draw_indexed;') == 1, \
        'the backend registers the timed draw callbacks when the pass timer is on'
    shutdown = function(backend, 'void rsx_d3d12_backend_shutdown(')
    assert shutdown.count('fclose(s_pass_csv);') == 1 and \
        shutdown.index('fclose(s_phase_csv);') < shutdown.index('fclose(s_pass_csv);') < shutdown.index('fclose(s_draw_csv);'), \
        'shutdown closes the pass CSV next to the phase CSV'
    for name in FIXTURES:
        text = (ROOT / 'scripts/fixtures' / name).read_text(encoding='utf-8')
        assert 'vp_record_cb_reuse(' in text and 'vp_draw_merge(' in text, \
            'the fixture that compiles the record sites stubs the merge helpers: ' + name


def source(backend, merge, timer, replay):
    record_start = backend.index('typedef struct {\n    u32 vb_byte_offset;')
    record = backend[record_start:backend.index('} D3D12DrawRecord;', record_start) + len('} D3D12DrawRecord;')]
    template = FIXTURE.read_text(encoding='utf-8')
    return (template.replace('@RECORD@', record).replace('@PASS@', timer).replace('@HELPERS@', merge)
            .replace('@REPLAY@', replay)
            .replace('int32_t)(st->vertex_constants_slot_seq', 'int32_t)(st->vertex_constants_slot_seq'))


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
    csv = out / (name + '-' + mode + '-' + variant + '.csv')
    if variant == 'nocsv':
        # The directory does not exist, so the pass CSV can not open.
        csv = out / 'no-directory' / csv.name
    if csv.exists():
        csv.unlink()
    result = subprocess.run([str(exe), mode, str(csv), variant], capture_output=True, text=True, timeout=60)
    ok = result.returncode == 0 and PASS in result.stdout
    # The pass CSV cases need the merge and the reuse of the constant slot: the default mode and
    # the mode without the segment merge (its rows differ for that mode).
    expects_csv = mode in ('default', 'no-seg') and variant in ('none', 'nofix', 'nob1', 'noind')
    if not expects_csv and csv.exists():
        ok = False
        result.stderr += '\nFAIL unexpected CSV ' + csv.name + '\n'
    if expects_csv and not csv.exists():
        ok = False
        result.stderr += '\nFAIL the pass timer wrote no ' + csv.name + '\n'
    return ok, result.stdout + result.stderr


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
    # The group fast path of the native pass (issue 333) compiles with the merge helpers.
    merge = section(backend, MERGE_BEGIN, MERGE_END) + '\n' + section(backend, JOIN_BEGIN, JOIN_END_FULL)
    timer = section(backend, PASS_BEGIN, PASS_END)
    replay = backend[backend.index(REPLAY_BEGIN):backend.index(REPLAY_END, backend.index(REPLAY_BEGIN))]
    # The fault of the first build 3: the guard had no braces, so the rule columns
    # and the new line reached a pass CSV that could not open.
    guarded = timer[timer.index('\n        if (s_pass_csv) {\n') + 1:timer.index('        RsxPassStats* t = i == RSX_PASS_SLOTS')]
    rows = guarded.split('\n')
    MUTANTS.append(('pass-guard-holds-one-statement', 'pass', guarded,
                    '\n'.join([rows[0][:-2]] + rows[1:-2] + rows[-1:])))
    failures = 0
    with tempfile.TemporaryDirectory(prefix='rsx_draw_merge_') as folder:
        out = Path(folder)
        exe = compile(cc, env, out, 'current', source(backend, merge, timer, replay))
        for mode in MODES:
            for variant in VARIANTS:
                ok, output = run(exe, out, 'current', mode, variant)
                if not ok:
                    failures += 1
                    print('FAIL %s %s\n%s' % (mode, variant, output))
        if not args.skip_mutants:
            for name, part, old, new in MUTANTS:
                texts = {'merge': merge, 'pass': timer, 'replay': replay}
                if texts[part].count(old) != 1:
                    raise RuntimeError('mutant control did not find its text once: ' + name)
                texts[part] = texts[part].replace(old, new)
                try:
                    exe = compile(cc, env, out, 'mutant', source(backend, texts['merge'], texts['pass'], texts['replay']))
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
                    # The first failure of the process output, before the note about the pass CSV.
                    lines = output.strip().splitlines()
                    reason = next((line for line in lines if line.startswith('FAIL ') and 'pass timer wrote' not in line), lines[-1])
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
