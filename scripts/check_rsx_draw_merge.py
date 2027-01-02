#!/usr/bin/env python3
"""Game-free checks for the state-equal draw merge (RSX_DRAW_MERGE, on by
default; RSX_DRAW_MERGE=0 is the record path of main). Port of the draw merge
of pull request 535 group F (HammerD72) onto the batch ring of main.

1. Audits the production text: the guest writer counts its constant writes;
   the three record sites go through vp_record_cb_merge and vp_draw_merge,
   with the viewport of the new record before the merge test; each refusal
   rule of vp_draw_merge counts, in the order of the tests; the merge is on
   unless RSX_DRAW_MERGE is "0"; the [DRAWMERGE] line prints only with
   RSX_DRAWMERGE_LOG=1; no part of the other switches of the port is left.
2. Compiles the production record and merge helpers with an authored fixture:
   equal draws merge; one changed constant, the same bytes written again, the
   wrap of the write counter, a live fragment program, a feedback draw, a gap
   in the vertex range and each compared field keep the records apart; a
   refused constant compare stays refused until a new record writes its slot;
   the debug camera, RSX_VP_RAW and the fallback projection change the result.
   The mode off (RSX_DRAW_MERGE=0) keeps the records apart and writes the
   slot of each record. The mode unset (no switch in the environment) merges
   like the default: the merge is on by default.
3. Mutants of the production text must make the audit or the fixture fail.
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
PASS = 'PASS RSX draw merge'
MERGE_BEGIN = '/* ---- State-equal draw merge'
MERGE_END = '/* End of the state-equal draw merge. */'
OWN_DRAW = 'gpu_pso_draw(next_pso, dr->vertex_count, dr->vb_byte_offset / dr->vb_stride);'
MERGE_LAST = '!vp_cb_equal(pv, dr, st, dr->vs_idx)) return merge_refused(dr, MR_CONSTANTS);'
RULES = ['MR_RECORD', 'MR_TRIPLES', 'MR_LAYOUT', 'MR_CONTIGUOUS', 'MR_PROGRAM', 'MR_RASTER',
         'MR_TARGETS', 'MR_RESOURCES', 'MR_CPU_SURFACE', 'MR_RESOURCES', 'MR_FEEDBACK', 'MR_CONSTANTS']
RECORD = 'vp_record_cb_merge(s_d3d.draw_count, dr);'
MODES = ('default', 'off', 'unset')
VARIANTS = ('none', 'zoom', 'raw', 'garbage', 'nofix', 'nob1')
# The read of the switch: on unless the value is "0".
MERGE_ON = 'rsx_env_once("RSX_DRAW_MERGE"); v = !(e && !strcmp(e, "0"));'
LOG_READ = 'rsx_env_once("RSX_DRAWMERGE_LOG"); v = e ? atoi(e) != 0 : 0;'
PROOF_GATE = '    if (draw_merge_log_on()) {\n'
PROOF_LINE = 'fprintf(stderr, "[DRAWMERGE] '
PROOF_COUNTS = ('            memset(&s_merge_stats, 0, sizeof s_merge_stats);\n')
WRAPPER_HEAD = ('    const rsx_state* st = s_d3d.current_rsx_state;\n'
                '    dr->cb_slot = slot;\n'
                '    vp_record_cb(slot, dr->vs_idx, dr);\n'
                '    if (!draw_merge_on() || !st) return;\n')
# The proof counts a copy only under the condition that writes the slot: the
# early return of vp_record_cb, without the state test the wrapper made.
COPY_COUNT = '    if (s_d3d.vp_cb_mapped && slot < MAX_DRAWS) s_merge_stats.copies++;\n'
# Parts of the port without a Deck gain: no text of them stays on main.
REMOVED = ('RSX_SEG_MERGE', 'seg_merge_on', 'RSX_SEG_INDIRECT', 'seg_indirect_on', 'RSX_CB_REUSE',
           'cb_reuse_on', 'cb_compare_on', 'RSX_VP_CONST_EXTENT', 'vp_const_extent', 'vp_hlsl_const_extent',
           'c_extent', 'vp_record_slot_write', 'vp_record_cb_reuse', 'RsxDrawSegment', 'RsxSegStats',
           's_seg_stats', 's_draw_segs', 's_draw_seg_count', 's_draw_arg', 's_draw_args', 'vp_draw_args',
           'vp_seg_at', 'vp_seg_args', 'gpu_pso_draw_indirect', 's_draw_signature', 'RSX_DRAW_SEGS_MAX',
           'RSX_DRAW_ARGS', 'RSX_DRAW_ARG_BYTES', '[SEGMENT]', 'RSX_CONST_PACKET', 'const_packet',
           'RSX_METHOD_STATS', 'seg_first', 'seg_count', 'seg_verts', 'pass_profile_on', 'pass_of(',
           's_join_slots', 'np_join')
# The SRV table reuse of consecutive draws (RSX_SRV_REUSE, default on): the fixture compiles the
# compare of the texture slots with its helper. An inverted compare gives the next draw the SRV
# table of the draw before it when the textures differ (the defect of the first port, 2026-12-30).
CTZ_SIGNATURE = 'static unsigned rsx_ctz32(u32 x)\n'
SRV_SIGNATURE = 'static int srv_draw_tex_equal(const D3D12DrawRecord* a, const D3D12DrawRecord* b, u32 set_mask)\n'
SRV_EQUAL = '        if (memcmp(&a->tex[u], &b->tex[u], sizeof a->tex[u]) != 0) return 0;\n'

# name, part, old text, new text. Part: merge or srv (the fixture compiles it).
MUTANTS = [
    ('srv-texture-compare-inverted', 'srv', SRV_EQUAL,
     '        if (!memcmp(&a->tex[u], &b->tex[u], sizeof a->tex[u])) return 0;\n'),
    # The switch: on unless the value is "0".
    ('merge-off-by-default', 'merge', MERGE_ON, 'rsx_env_once("RSX_DRAW_MERGE"); v = e ? atoi(e) != 0 : 0;'),
    ('merge-switch-ignored', 'merge', MERGE_ON, 'rsx_env_once("RSX_DRAW_MERGE"); v = 1;'),
    # Rule 4: the vertices follow those of the previous record without a gap, in the same buffer.
    ('merge-without-contiguity', 'merge',
     '    if (pv->vb_buf != dr->vb_buf ||\n'
     '        (u64)pv->vb_byte_offset + (u64)pv->vertex_count * pv->vb_stride != dr->vb_byte_offset)\n'
     '        return merge_refused(dr, MR_CONTIGUOUS);\n',
     '    if (pv->vb_buf != dr->vb_buf)\n        return merge_refused(dr, MR_CONTIGUOUS);\n'),
    ('merge-across-buffers', 'merge', '    if (pv->vb_buf != dr->vb_buf ||\n', '    if (0 ||\n'),
    # Rule 1.
    ('merge-into-clear', 'merge', '!st || !pv->is_vp || pv->is_clear || pv->topology != RSX_TOPOLOGY_TRIANGLES ||',
     '!st || !pv->is_vp || pv->topology != RSX_TOPOLOGY_TRIANGLES ||'),
    ('merge-into-indexed-record', 'merge', 'pv->index_count || dr->index_count) return merge_refused(dr, MR_RECORD);',
     '0) return merge_refused(dr, MR_RECORD);'),
    ('merge-draw-with-index-buffer', 'merge', 'pv->index_count || dr->index_count) return merge_refused(dr, MR_RECORD);',
     'pv->index_count) return merge_refused(dr, MR_RECORD);'),
    ('merge-into-other-draw-kind', 'merge', '!st || !pv->is_vp || pv->is_clear ||', '!st || pv->is_clear ||'),
    ('merge-draw-of-other-kind', 'merge', '!dr->is_vp || dr->is_clear || dr->topology != RSX_TOPOLOGY_TRIANGLES ||',
     'dr->topology != RSX_TOPOLOGY_TRIANGLES ||'),
    ('merge-draw-with-other-topology', 'merge', '!dr->is_vp || dr->is_clear || dr->topology != RSX_TOPOLOGY_TRIANGLES ||',
     '!dr->is_vp || dr->is_clear ||'),
    # Rule 2.
    ('merge-odd-vertex-count', 'merge', 'if (pv->vertex_count % 3u || dr->vertex_count % 3u) return merge_refused(dr, MR_TRIPLES);', ''),
    # Rule 3.
    ('merge-other-stride', 'merge', 'if (pv->vb_stride != dr->vb_stride || pv->textured != dr->textured) ',
     'if (pv->textured != dr->textured) '),
    ('merge-other-textured-flag', 'merge', 'if (pv->vb_stride != dr->vb_stride || pv->textured != dr->textured) return merge_refused(dr, MR_LAYOUT);',
     'if (pv->vb_stride != dr->vb_stride) return merge_refused(dr, MR_LAYOUT);'),
    # Rule 5.
    ('merge-other-alpha-ctl', 'merge', 'if (pv->fp_ctrl != dr->fp_ctrl || pv->alpha_ctl != dr->alpha_ctl) ',
     'if (pv->fp_ctrl != dr->fp_ctrl) '),
    ('merge-other-program-control', 'merge', 'if (pv->fp_ctrl != dr->fp_ctrl || pv->alpha_ctl != dr->alpha_ctl) ',
     'if (pv->alpha_ctl != dr->alpha_ctl) '),
    # Rule 6.
    ('merge-other-raster-state', 'merge', 'if (pv->cull != dr->cull || pv->bias_key != dr->bias_key || pv->cmask != dr->cmask ||',
     'if (0 ||'),
    ('merge-other-depth-stencil', 'merge', 'pv->blend_key != dr->blend_key || pv->ds_key != dr->ds_key ||',
     'pv->blend_key != dr->blend_key ||'),
    ('merge-other-stencil-reference', 'merge', 'pv->stencil_ref != dr->stencil_ref) return merge_refused(dr, MR_RASTER);',
     '0) return merge_refused(dr, MR_RASTER);'),
    # Rule 7.
    ('merge-other-targets', 'merge', 'if (pv->rt_off != dr->rt_off || memcmp(pv->rt_mrt, dr->rt_mrt, sizeof dr->rt_mrt) ||',
     'if (0 ||'),
    ('merge-across-viewport-change', 'merge', 'pv->zeta_off != dr->zeta_off || pv->vp_x != dr->vp_x || pv->vp_y != dr->vp_y ||',
     'pv->zeta_off != dr->zeta_off ||'),
    ('merge-other-viewport-size', 'merge', 'pv->vp_w != dr->vp_w || pv->vp_h != dr->vp_h) return merge_refused(dr, MR_TARGETS);',
     '0) return merge_refused(dr, MR_TARGETS);'),
    # Rule 8.
    ('merge-other-textures', 'merge', 'if (memcmp(pv->tex, dr->tex, sizeof dr->tex)) ', 'if (memcmp(pv->tex, dr->tex, 1u)) '),
    ('merge-other-samplers', 'merge', 'if (memcmp(pv->sampler, dr->sampler, sizeof dr->sampler)) ', 'if (0) '),
    # Rule 9.
    ('merge-other-cpu-surface', 'merge',
     '    if (memcmp(pv->cpu_address, dr->cpu_address, sizeof dr->cpu_address) ||\n'
     '        memcmp(pv->cpu_pitch, dr->cpu_pitch, sizeof dr->cpu_pitch)) return merge_refused(dr, MR_CPU_SURFACE);\n',
     '    if (0) return merge_refused(dr, MR_CPU_SURFACE);\n'),
    # Rule 10.
    ('merge-feedback-draw', 'merge', 'if (vp_draw_reads_own_target(dr)) return merge_refused(dr, MR_FEEDBACK);', ''),
    # Rule 11: the programs and the constant bytes.
    ('merge-without-constants', 'merge', '    s_cb_bank_ok = vp_bank_sync(st);\n    return s_cb_bank_ok;',
     '    s_cb_bank_ok = 1;\n    return s_cb_bank_ok;'),
    # After a refused compare the copy holds the state, not the bytes of the last slot: the
    # next test refuses until a new record writes its slot (the guard of vp_cb_equal).
    ('bank-ok-guard-removed', 'merge', '    if (!s_cb_bank_ok) return 0;\n', ''),
    ('write-counter-wrap-unseen', 'merge', '(int32_t)(st->vertex_constants_slot_seq[i] - s_cb_bank_seq) <= 0',
     'st->vertex_constants_slot_seq[i] <= s_cb_bank_seq'),
    ('bank-block-one-counter-short', 'merge', 'for (u32 k = 0; k < 16u; k++)', 'for (u32 k = 0; k < 15u; k++)'),
    ('bank-block-first-counter-lost', 'merge', 'for (u32 k = 0; k < 16u; k++)', 'for (u32 k = 1; k < 16u; k++)'),
    ('bank-block-last-slot-lost', 'merge', 'for (u32 i = block; i < block + 16u && i < top; i++)', 'for (u32 i = block; i < block + 15u && i < top; i++)'),
    ('bank-last-block-lost', 'merge', 'for (u32 block = 0; block < top; block += 16u)', 'for (u32 block = 0; block + 16u < top; block += 16u)'),
    ('bank-block-wrap-unseen', 'merge', '(u32)((int32_t)(st->vertex_constants_slot_seq[block + k] - s_cb_bank_seq) > 0)',
     '(u32)(st->vertex_constants_slot_seq[block + k] > s_cb_bank_seq)'),
    ('bank-copy-skips-written-slot', 'merge',
     '        memcpy(s_cb_last_bank[i], st->vertex_constants[i], 16u);\n', ''),
    ('bank-store-skipped', 'merge', '    if (s_cb_bank_fresh) vp_bank_sync(st);\n    else vp_bank_store(st);\n',
     '    if (s_cb_bank_fresh) vp_bank_sync(st);\n'),
    ('bank-ok-stays-unequal', 'merge', '    else vp_bank_store(st);\n    s_cb_bank_ok = 1;\n',
     '    else vp_bank_store(st);\n'),
    ('bank-restart-unseen', 'merge', '!s_cb_bank_fresh || (int32_t)(st->vertex_constants_seq - s_cb_bank_seq) < 0',
     '!s_cb_bank_fresh'),
    ('bank-store-keeps-old-state', 'merge',
     '    memset(s_cb_last_bank + top, 0, (RSX_MAX_VERTEX_CONSTANTS - top) * 16u);\n', ''),
    ('record-skips-bank-ok', 'merge', '    s_cb_bank_ok = 1;\n', ''),
    ('record-keeps-unstable-slot', 'merge', '    dr->cb_stable = (u8)vp_b1_fixed(dr);\n', ''),
    ('record-skips-the-epilogue', 'merge',
     '    memcpy(dr->vp_epilogue, &st->viewport_scale[2], 4);\n'
     '    memcpy(dr->vp_epilogue + 1, &st->viewport_offset[2], 4);\n', ''),
    ('slot-write-behind-the-merge-gate', 'merge', WRAPPER_HEAD,
     '    const rsx_state* st = s_d3d.current_rsx_state;\n'
     '    if (!draw_merge_on() || !st) return;\n'
     '    dr->cb_slot = slot;\n    vp_record_cb(slot, dr->vs_idx, dr);\n'),
    ('merge-other-vertex-program', 'merge', 'if (pv->vs_idx != dr->vs_idx || !pv->cb_stable) return 0;',
     'if (!pv->cb_stable) return 0;'),
    ('merge-into-record-without-stable-slot', 'merge', 'if (pv->vs_idx != dr->vs_idx || !pv->cb_stable) return 0;',
     'if (pv->vs_idx != dr->vs_idx) return 0;'),
    ('merge-other-program', 'merge', 'if (dr->fp_addr != pv->fp_addr || dr->fp_snap != pv->fp_snap ||', 'if (0 ||'),
    ('merge-other-alpha-ref', 'merge', 'dr->alpha_ref_raw != pv->alpha_ref_raw || dr->rt_fmt != pv->rt_fmt ||',
     'dr->rt_fmt != pv->rt_fmt ||'),
    ('merge-other-fog', 'merge', 'dr->fog_mode != pv->fog_mode || dr->fog_p0 != pv->fog_p0 || dr->fog_p1 != pv->fog_p1 ||', ''),
    ('merge-other-depth-lane', 'merge',
     '    if (pv->vp_epilogue[0] != epilogue[0] || pv->vp_epilogue[1] != epilogue[1]) return 0;\n', ''),
    ('merge-under-fallback-projection', 'merge',
     'if (!s_d3d.vp_cb_mapped || !cb_copy_is_plain() || cb_fallback_projection(st, vs_idx)) return 0;',
     'if (!s_d3d.vp_cb_mapped) return 0;'),
    ('merge-only-triangles', 'merge', 'if (!draw_merge_on() || !s_d3d.draw_count) return 0;',
     'if (primitive != RSX_PRIMITIVE_TRIANGLES || !draw_merge_on() || !s_d3d.draw_count) return 0;'),
    ('merge-under-raw-descriptor', 'merge',
     'if (v < 0) v = !rsx_env_once("DBG_ZOOM") && !rsx_env_once("VP_FIXPROJ") && !vp_raw_on();',
     'if (v < 0) v = !rsx_env_once("DBG_ZOOM") && !rsx_env_once("VP_FIXPROJ");'),
    ('merge-under-debug-camera', 'merge',
     'if (v < 0) v = !rsx_env_once("DBG_ZOOM") && !rsx_env_once("VP_FIXPROJ") && !vp_raw_on();',
     'if (v < 0) v = !rsx_env_once("VP_FIXPROJ") && !vp_raw_on();'),
    # The merge changes the record and the stream anchor.
    ('merged-record-keeps-old-epoch', 'merge', '    pv->begin_epoch = dr->begin_epoch;\n', ''),
    ('merged-draw-keeps-the-stream-anchor', 'merge', '    s_d3d.merge_first_end = first + count;\n', ''),
    # The proof counts of the [DRAWMERGE] line.
    ('count-loses-merged-draws', 'merge', '    s_merge_stats.merged++;\n', ''),
    ('count-loses-slot-copies', 'merge', COPY_COUNT, ''),
    ('count-copies-without-a-slot', 'merge', COPY_COUNT, '    s_merge_stats.copies++;\n'),
    ('count-rule-4-as-rule-3', 'merge', '        return merge_refused(dr, MR_CONTIGUOUS);',
     '        return merge_refused(dr, MR_LAYOUT);'),
    ('count-rule-11-as-rule-10', 'merge', MERGE_LAST,
     '!vp_cb_equal(pv, dr, st, dr->vs_idx)) return merge_refused(dr, MR_FEEDBACK);'),
    ('count-rule-8-lost', 'merge', 'if (memcmp(pv->tex, dr->tex, sizeof dr->tex)) return merge_refused(dr, MR_RESOURCES);',
     'if (memcmp(pv->tex, dr->tex, sizeof dr->tex)) return 0;'),
    ('count-rule-1-lost', 'merge', 'pv->index_count || dr->index_count) return merge_refused(dr, MR_RECORD);',
     'pv->index_count || dr->index_count) return 0;'),
    ('count-rule-2-as-rule-1', 'merge', 'if (pv->vertex_count % 3u || dr->vertex_count % 3u) return merge_refused(dr, MR_TRIPLES);',
     'if (pv->vertex_count % 3u || dr->vertex_count % 3u) return merge_refused(dr, MR_RECORD);'),
    ('count-rule-9-as-rule-8', 'merge',
     'memcmp(pv->cpu_pitch, dr->cpu_pitch, sizeof dr->cpu_pitch)) return merge_refused(dr, MR_CPU_SURFACE);',
     'memcmp(pv->cpu_pitch, dr->cpu_pitch, sizeof dr->cpu_pitch)) return merge_refused(dr, MR_RESOURCES);'),
    ('count-sampler-as-cpu-surface', 'merge',
     'if (memcmp(pv->sampler, dr->sampler, sizeof dr->sampler)) return merge_refused(dr, MR_RESOURCES);',
     'if (memcmp(pv->sampler, dr->sampler, sizeof dr->sampler)) return merge_refused(dr, MR_CPU_SURFACE);'),
    ('count-rule-index-shifted', 'merge', '    s_merge_stats.refused[rule - 1]++;\n',
     '    s_merge_stats.refused[rule % MR_CONSTANTS]++;\n'),
    ('count-in-rule-one', 'merge', '    s_merge_stats.refused[rule - 1]++;\n', '    s_merge_stats.refused[0]++;\n'),
]

# The record site of d3d12_draw_indexed, from the viewport of the new record
# to its constant slot.
INDEXED_SITE = (
    '        if (s_d3d.current_rsx_state) {\n'
    '            dr->vp_x = s_d3d.current_rsx_state->viewport_x;\n'
    '            dr->vp_y = s_d3d.current_rsx_state->viewport_y;\n'
    '            dr->vp_w = s_d3d.current_rsx_state->viewport_w;\n'
    '            dr->vp_h = s_d3d.current_rsx_state->viewport_h;\n'
    '        } else { dr->vp_x = dr->vp_y = dr->vp_w = dr->vp_h = 0; }\n'
    '        cpu_surface_capture(dr);\n'
    '        if (vp_draw_merge(dr, first, count, 1, primitive)) { vp_vs_unref(dr->vs_idx); return; }\n'
    '        rsx_deform_capture(dr, first, count, 1, primitive, 0);\n'
    '        vp_record_cb_merge(s_d3d.draw_count, dr);\n')
VIEWPORT = INDEXED_SITE[:INDEXED_SITE.index('        cpu_surface_capture(dr);\n')]
INDEXED_TEST = '        if (vp_draw_merge(dr, first, count, 1, primitive)) { vp_vs_unref(dr->vs_idx); return; }\n'
PROOF_ARGS = '                    (unsigned long long)s_merge_stats.merged, (unsigned long long)s_merge_stats.copies,\n'

# name: [(old, new)] on the backend text. Each changed backend must fail the audit.
AUDIT_MUTANTS = [
    # The order of build 3: the viewport came after the merge test.
    ('viewport-behind-the-merge-test', [(INDEXED_SITE, INDEXED_SITE.replace(VIEWPORT, '') + VIEWPORT)]),
    ('viewport-of-new-record-lost', [(INDEXED_SITE, INDEXED_SITE.replace(VIEWPORT, ''))]),
    ('merge-test-lost-at-the-indexed-site', [(INDEXED_SITE, INDEXED_SITE.replace(INDEXED_TEST, ''))]),
    ('slot-written-outside-the-merge-wrapper', [(INDEXED_SITE, INDEXED_SITE.replace(
        '        vp_record_cb_merge(s_d3d.draw_count, dr);\n',
        '        dr->cb_slot = s_d3d.draw_count; vp_record_cb(s_d3d.draw_count, dr->vs_idx, dr);\n'))]),
    # The default path prints nothing: the proof line needs RSX_DRAWMERGE_LOG=1.
    ('proof-line-always-on', [(PROOF_GATE, '    if (1) {\n')]),
    ('proof-line-on-by-default', [(LOG_READ, LOG_READ.replace(': 0;', ': 1;'))]),
    ('proof-line-without-the-merged-count', [(PROOF_ARGS, PROOF_ARGS.replace(
        '(unsigned long long)s_merge_stats.merged, ', ''))]),
    ('proof-line-without-the-copies-count', [(PROOF_ARGS, PROOF_ARGS.replace(
        ' (unsigned long long)s_merge_stats.copies,', ''))]),
    ('proof-counts-never-cleared', [(PROOF_COUNTS, '')]),
    # The port has one lever on main: a text of a removed switch must not return.
    ('segment-switch-kept', [('static int draw_merge_on(void)\n',
                              'static int seg_merge_on(void) { return 0; }\nstatic int draw_merge_on(void)\n')]),
    ('other-switch-in-the-merge-block', [('static int draw_merge_on(void)\n',
                                         'static int vp_const_extent_on(void) { return 0; }\nstatic int draw_merge_on(void)\n')]),
    ('record-draw-issue-changed', [('                else\n                    ' + OWN_DRAW + '\n',
                                    '                else\n                    gpu_pso_draw(next_pso, dr->vertex_count + 1u, dr->vb_byte_offset / dr->vb_stride);\n')]),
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
    # the copy of the bank compares the slots.
    assert 'memcmp(&state->vertex_constants[slot][lane]' not in commands, \
        'the per-word path of the constants does not compare the old bytes'
    assert 'u32 vp_epilogue[2];' in backend and 'u8 cb_stable;' in backend, \
        'the record keeps the inputs of the viewport epilogue and the b1 origin of its slot'
    # The three record sites: QUADS VP and TRIANGLES of d3d12_draw_arrays, d3d12_draw_indexed.
    assert backend.count(RECORD) == 3, 'the three record sites take their constant slot through vp_record_cb_merge'
    assert 'vp_record_cb(s_d3d.draw_count, dr->vs_idx, dr);' not in backend, \
        'no record site writes a constant slot outside vp_record_cb_merge'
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
                           backend.index(RECORD, at)]
            capture = site.index('cpu_surface_capture(dr);')
            for field in ('x', 'y', 'w', 'h'):
                line = 'dr->vp_%s = s_d3d.current_rsx_state->viewport_%s;' % (field, field)
                assert site.count(line) == 1 and site.index(line) < capture, \
                    'the viewport of the new record is set before the merge test compares it (rule 7)'
            assert capture < site.index(call), 'capture, merge test, then the constant slot (the end of the site)'
            at += len(call)
    arrays = function(backend, 'static void d3d12_draw_arrays(')
    indexed = function(backend, 'static void d3d12_draw_indexed(')
    assert arrays.count(RECORD) == 2 and indexed.count(RECORD) == 1, \
        'two sites in d3d12_draw_arrays, one in d3d12_draw_indexed'
    assert backend.count('record_tex_copy(dr);') == 3, \
        'the texture units of the new record come from record_tex_copy at the three record sites'
    merge = section(backend, MERGE_BEGIN, MERGE_END)
    assert 'getenv(' not in merge, 'the merge block reads its switches through rsx_env_once'
    assert merge.count('rsx_env_once("RSX_') == 2, \
        'the merge block reads two switches: RSX_DRAW_MERGE and RSX_DRAWMERGE_LOG'
    body = function(merge, 'static int vp_draw_merge(')
    assert 'rsx_deform_capture(pv, first, count, indexed, primitive, prior_vertices);' in body and \
        'pv->vertex_count += dr->vertex_count;' in body and 'pv->begin_epoch = dr->begin_epoch;' in body, \
        'a merged draw adds its vertices, its begin epoch and its paint to the record'
    assert MERGE_LAST in merge and merge.index(MERGE_LAST) < merge.index('pv->vertex_count += dr->vertex_count;'), \
        'a merge needs equal constant bytes before it changes the record'
    # Each refusal rule of vp_draw_merge counts, in the order of the tests.
    counted = re.findall(r'merge_refused\(dr, (MR_[A-Z_]+)\);', body)
    assert counted == RULES, 'each refusal rule of vp_draw_merge counts once, in the order of the rules'
    assert body.count('return 0;') == 1 and body.count('merge_refused(dr, ') == len(RULES) and \
        body.index('guest_sampler_record(dr);') < body.index('memcmp(pv->sampler, dr->sampler') and \
        body.index('vp_draw_reads_own_target(dr)') < body.index('vp_cb_equal(pv, dr, st, dr->vs_idx))'), \
        'only a draw that is not a candidate leaves vp_draw_merge without a count; the calls with an effect keep their order'
    assert 'RSX_PRIMITIVE' not in body.replace('RSX_PRIMITIVE_TRIANGLES)', ''), \
        'the guest primitive of the draw is not a condition of the merge'
    assert 's_d3d.merge_prev_draw = (primitive == RSX_PRIMITIVE_TRIANGLES);' in body and \
        's_d3d.merge_first_end = first + count;' in body, \
        'a merged draw sets the stream anchor of the record, as a new record does'
    refused = function(merge, 'static int merge_refused(')
    assert '    (void)dr;\n    s_merge_stats.refused[rule - 1]++;\n    return 0;\n' in refused and \
        'if (' not in refused, 'a refusal counts under its rule, with or without the proof line'
    assert '    s_merge_stats.merged++;\n' in body, 'a merged draw counts'
    # The switch: on unless RSX_DRAW_MERGE is "0"; the proof line: off unless RSX_DRAWMERGE_LOG is set.
    on = function(merge, 'static int draw_merge_on(')
    assert on.count('rsx_env_once("RSX_DRAW_MERGE")') == 1 and MERGE_ON in on and 'static int v = -1;' in on, \
        'RSX_DRAW_MERGE is read once, cached, and the merge is on unless the value is "0"'
    log = function(merge, 'static int draw_merge_log_on(')
    assert log.count('rsx_env_once("RSX_DRAWMERGE_LOG")') == 1 and LOG_READ in log and 'static int v = -1;' in log, \
        'RSX_DRAWMERGE_LOG is read once, cached, and defaults to off'
    wrapper = function(merge, 'static void vp_record_cb_merge(')
    assert (WRAPPER_HEAD in wrapper and
            COPY_COUNT + '    dr->cb_stable = (u8)vp_b1_fixed(dr);\n' in wrapper and
            '    if (s_cb_bank_fresh) vp_bank_sync(st);\n    else vp_bank_store(st);\n    s_cb_bank_ok = 1;\n' in wrapper and
            ('    memcpy(dr->vp_epilogue, &st->viewport_scale[2], 4);\n'
             '    memcpy(dr->vp_epilogue + 1, &st->viewport_offset[2], 4);\n') in wrapper), \
        'the slot write comes first; the bank copy, cb_stable and the epilogue come with the merge only'
    record_cb = function(backend, 'static void vp_record_cb(')
    assert 'guest_sampler_record(dr);\n    native_depth_clear(dr);\n    const rsx_state* st = s_d3d.current_rsx_state;\n' in record_cb and \
        'vp_record_cb_merge' not in record_cb and 'vertex_constants_seq' not in record_cb, \
        'vp_record_cb is the plain copy of the constants of main'
    assert 'if (!s_d3d.vp_cb_mapped || !st || slot >= MAX_DRAWS) return;' in record_cb, \
        'the copy count of the wrapper follows the early return of vp_record_cb'
    # The replay and the stream continuation are those of main: one draw per record.
    assert backend.count(OWN_DRAW) == 1 and backend.count('if (dr->index_count)') == 1 and \
        backend.count('                else\n                    ' + OWN_DRAW + '\n') == 1, \
        'one draw issue per record in render_frame: the replay of main'
    assert backend.count(SRV_EQUAL) == 1, \
        'the SRV texture compare returns 0 on the first texture slot that differs'
    triangle = function(backend, 'static int vp_triangle_can_merge(')
    assert 'return pv->is_vp && pv->topology == RSX_TOPOLOGY_TRIANGLES &&' in triangle, \
        'a stream continuation appends to the record itself (the text of main)'
    capacity = function(backend, 'static void ensure_draw_record_capacity(')
    assert capacity.count('rsx_record_batch_room(&s_d3d.draw_count, MAX_DRAWS, NULL, submit_record_capacity_full)') == 1, \
        'the record capacity check is the one of main'
    assert 'vp_cb_mapped' not in function(merge, 'static int vp_bank_sync(') and \
        'vp_cb_mapped' not in function(merge, 'static void vp_bank_store('), \
        'the copy of the bank comes from the state and is compared in cached memory, never in the write-combined upload heap'
    assert merge.count('s_cb_bank_seq = st->vertex_constants_seq;') == 2, \
        'only vp_bank_store and vp_bank_sync move the write counter of the copy'
    assert function(merge, 'static int vp_bank_sync(').count(
        'memcmp(s_cb_last_bank[i], st->vertex_constants[i], 16u)') == 1, \
        'vp_bank_sync compares each slot written since the last update of the copy'
    # The [DRAWMERGE] proof line: once a second, only with RSX_DRAWMERGE_LOG=1.
    frame = function(backend, 'static void render_frame(')
    assert frame.count(PROOF_GATE) == 1 and frame.count(PROOF_LINE) == 1 and frame.count(PROOF_COUNTS) == 1, \
        'the proof line prints under its switch, once a second, and clears its counts'
    proof = frame[frame.index(PROOF_LINE):frame.index(PROOF_COUNTS) + len(PROOF_COUNTS)]
    assert 's_merge_stats.merged' in proof and 's_merge_stats.copies' in proof and \
        proof[:proof.index('fflush(stderr);')].count('s_merge_stats.refused[') == len(RULES) - 1, \
        'the proof line names merged, copies and one count per refusal rule'
    assert proof.index('fflush(stderr);') < proof.index(PROOF_COUNTS), \
        'the counts are those of the second: the line clears them after the print'
    # The port has one lever on main: no text of the removed parts stays.
    texts = backend + commands + header + FIXTURE.read_text(encoding='utf-8')
    for name in REMOVED:
        assert name not in texts, 'a part of the port without a Deck gain is still in the tree: ' + name
    for name in FIXTURES:
        text = (ROOT / 'scripts/fixtures' / name).read_text(encoding='utf-8')
        assert 'vp_record_cb_merge(' in text and 'vp_draw_merge(' in text and 'record_tex_copy(' in text, \
            'the fixture that compiles the record sites stubs the merge helpers: ' + name


def source(backend, merge, srv):
    record_start = backend.index('typedef struct {\n    u32 vb_byte_offset;')
    record = backend[record_start:backend.index('} D3D12DrawRecord;', record_start) + len('} D3D12DrawRecord;')]
    template = FIXTURE.read_text(encoding='utf-8')
    assert template.count('@SRV@') == 1, 'the fixture needs one @SRV@ placeholder'
    return template.replace('@RECORD@', record).replace('@HELPERS@', merge).replace('@SRV@', srv)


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


def run(exe, mode, variant):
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
    srv = function(backend, CTZ_SIGNATURE) + '\n' + function(backend, SRV_SIGNATURE)
    failures = 0
    with tempfile.TemporaryDirectory(prefix='rsx_draw_merge_') as folder:
        out = Path(folder)
        exe = compile(cc, env, out, 'current', source(backend, merge, srv))
        for mode in MODES:
            for variant in VARIANTS:
                ok, output = run(exe, mode, variant)
                if not ok:
                    failures += 1
                    print('FAIL %s %s\n%s' % (mode, variant, output))
        if not args.skip_mutants:
            for name, part, old, new in MUTANTS:
                texts = {'merge': merge, 'srv': srv}
                if texts[part].count(old) != 1:
                    raise RuntimeError('mutant control did not find its text once: ' + name)
                texts[part] = texts[part].replace(old, new)
                try:
                    exe = compile(cc, env, out, 'mutant', source(backend, texts['merge'], texts['srv']))
                except RuntimeError as error:
                    failures += 1
                    print('MUTANT DID NOT COMPILE %s\n%s' % (name, error))
                    continue
                caught = []
                for mode in MODES:
                    for variant in VARIANTS:
                        ok, output = run(exe, mode, variant)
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
