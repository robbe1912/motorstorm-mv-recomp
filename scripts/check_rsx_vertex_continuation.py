"""Check captured indexed packets through production CPU draw functions.

This test does not compile D3D12 or run the game. It uses real conversion,
cache lookup, layout alignment and two-parity preservation. The seams model
shader selection, GPU retirement, sampler equality and capacity submission.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess

ROOT = Path(__file__).resolve().parent
VIDEO = ROOT.parent / 'vendor/ps3recomp/libs/video'
INCLUDE = ROOT.parent / 'vendor/ps3recomp/include'
if not VIDEO.is_dir():
    VIDEO = INCLUDE = ROOT
FIXTURES = ROOT / 'fixtures' if (ROOT / 'fixtures').is_dir() else ROOT


def function(source, signature):
    start = source.index(signature)
    while source.find(';', start) < source.find('{', start):
        start = source.index(signature, start + len(signature))
    end = source.index('\n}\n', start) + 3
    return source[start:end]


def arena_seam(backend):
    """RSX_VC_CACHE_GPU_UPLOAD's heap choice has its own check (check_rsx_vc_cache_gpu_upload.py);
    here the arenas come from the fixture's upload seam, as before that switch."""
    if 'static int vc_arena_allocate(' not in backend:
        return []
    return ['static int vc_arena_allocate(u32 bytes, rsx_upload_buffer* b) '
            '{ return vp_upload_allocate(NULL, bytes, b); }']


def worker_seam(backend):
    """The vertex helper thread has its own check (check_rsx_vertex_worker.py); here each draw is converted at once."""
    if 'vertex_worker_slot(' not in backend:
        return []
    return ['typedef struct { rsx_vertex_fetch_plan plan; u32 first, count, nslots; int quads; '
            'rsx_vertex_value* out; } VertexJob;\n'
            'static VertexJob* vertex_worker_slot(u32 vertices) { (void)vertices; return NULL; }\n'
            'static void vertex_worker_push(VertexJob* job) { (void)job; }']


def drain_seam(backend):
    """vc_join_run waits for the helper; no job is ever queued here."""
    if 'vertex_worker_drain(VW_READ)' not in backend:
        return []
    return ['enum { VW_READ = 6 };\nstatic void vertex_worker_drain(int site) { (void)site; }']


def unit(backend, baseline=None):
    record_start = backend.index('typedef struct {\n    u32 vb_byte_offset;')
    record_end = backend.index('} D3D12DrawRecord;', record_start) + len('} D3D12DrawRecord;')
    decl_start = backend.index('enum { VC_N')
    decl_end = backend.index('static void vc_arena_view(', decl_start)
    parts = [(FIXTURES / 'rsx_vertex_continuation_prelude.c.in').read_text(), backend[record_start:record_end],
             (FIXTURES / 'rsx_vertex_continuation_seams.c.in').read_text()]
    profile_start = backend.index('/* RSX_VERTEX_PROFILE=1:')
    profile = backend[profile_start:backend.index('static void rsx_vertex_profile_finish(', profile_start)]
    parts += [profile, 'static struct { VPSlot* dst; u64 room; rsx_index_strip cursor; const rsx_state* owner; u32 epoch; int fan; } s_vc_io;']
    parts += drain_seam(backend)
    signatures = ['static void vp_upload_reserve_bytes(', 'static void vp_upload_reserve(',
                  'static void vp_vs_unref(', 'static void vp_layout_begin(',
                  'static u32 rsx_record_color_masks(', 'static u32 rsx_cull_key(',
                  'static u64 rsx_polygon_offset_key(', 'static int vtx_pos_cap(',
                  'static void read_vp_vertex(', 'static void read_vp_vertex_packed(',
                  'static void vp_put_vertex(', 'static u32 index_array_base(',
                  'static u32 read_guest_index(']
    parts += [function(backend, sig) for sig in signatures]
    parts += [function(backend, 'static u32 upload_tris_vp_indexed('),
              function(backend, 'static u32 upload_strip_vp_indexed('), backend[decl_start:decl_end]]
    parts += arena_seam(backend)
    cache_helpers = ['static int vc_enabled(void)\n{', 'static u32 vc_ring(', 'static u32 vc_upload(']
    cache_helpers += (['static void vc_join_run('] if 'static void vc_join_run(' in backend else
                      ['static int vc_reemit_run(', 'static void vc_note_record('])
    parts += [function(backend, sig) for sig in cache_helpers]
    draw_source = baseline if baseline is not None else backend
    parts += [function(draw_source, 'static int vp_triangle_can_merge('),
              function(draw_source, 'static void d3d12_draw_indexed('),
              (FIXTURES / 'rsx_vertex_continuation_cases.c.in').read_text()]
    return '\n\n'.join(parts)


# Broken versions of deform_brush_get: the name, the text, the changed text, and the line of the brush cases that it has to fail with.
BRUSH_MUTANTS = [
    ('guest bytes never compared', 'if (b->key != key || b->frame != frame) {', 'if (b->key != key) {',
     'the second track is stamped with the brush of the first'),
    ('compared at each use', 'if (b->key != key || b->frame != frame) {', 'if (1) {',
     'not one comparison in each later frame'),
    ('frame not noted after the comparison', '            b->frame = frame;\n            return b;\n',
     '            return b;\n', 'not one comparison in each later frame'),
    ('the frame count is the note', 'const u64 key = deform_brush_key(t), frame = s_deform_batch;',
     'const u64 key = deform_brush_key(t), frame = s_d3d.frame_count;',
     'the first use in the next batch does not compare when the frame count repeats'),
    ('decoded in each frame', 'if (b->key == key && memcmp(b->raw, guest, raw_bytes) == 0) {', 'if (0) {',
     'the same bytes are decoded again'),
    ('comparison without the row pitch', 'memcmp(b->raw, guest, raw_bytes)', 'memcmp(b->raw, guest, texels)',
     'the last row of a brush with a pitch is not compared'),
    ('last row read to its full pitch', '(size_t)layout.row_bytes * (height - 1u) + width;', '(size_t)layout.row_bytes * height;',
     'the bytes behind the last texel count'),
]


# Broken versions of the painter's rules: the name, the text, the changed text, and the line of the cases that it has to fail with.
SKIPPED, AGE = 'FAIL painter: ', 'a later paint does not make a place younger'
PAINTER_MUTANTS = [
    *((f'a skipped draw counts as painted ({what})', f'{line}\n        return 0;', f'{line}\n        return 1;',
       SKIPPED + 'a draw that is not painted counts as painted') for what, line in [
           ('no triangles', 'deform_skip(s, 0, "the primitive type is not triangles");'),
           ('no array', 'deform_skip(s, 1, "attr 0 or attr 3 has no array");'),
           ('no brush', 'deform_skip(s, 2, "tex[1] is not a texture the painter can decode");')]),
    ('the painter reports nothing', '    return painted;\n', '    return 1;\n',
     SKIPPED + 'a draw that is not painted counts as painted'),
    ('the record goes on', '        deform_record_empty(s);\n        s->behind = 1;\n', '        s->behind = 1;\n',
     SKIPPED + 'the record goes on without the draw'),
    ('the next draw is painted', 'if (!s || (s->behind && !dr->is_clear)) return 0;', 'if (!s) return 0;',
     SKIPPED + 'a paint covers bytes that guest memory does not have'),
    ('a clear is not painted either', 'if (!s || (s->behind && !dr->is_clear)) return 0;', 'if (!s || s->behind) return 0;',
     SKIPPED + 'a clear does not start the record again'),
    ('no draw after the clear', '    int painted = 1;\n    s->behind = 0;\n', '    int painted = 1;\n',
     SKIPPED + 'no paint after the clear'),
    ('no read waits', '        cpu_surface_pending_add(dr->cpu_address[0], dr->cpu_pitch[0], dr->rt_h);   /* a read waits for this draw */\n', '',
     SKIPPED + 'no read waits for the draw'),
    ('the shadow mode follows the rule', '    if (s_deform.shadow) return 0;\n', '',
     SKIPPED + 'the shadow mode marks a draw as painted'),
    ('the frame count is the age', '    s->used = ++s_deform_uses;\n', '    s->used = s_d3d.frame_count;\n', SKIPPED + AGE),
    ('a record keeps the paint of its slot', 'dr->cpu_painted = s_deform.buffer && deform_paint(dr, first, count, indexed, primitive, prior_vertices);',
     'if (s_deform.buffer && deform_paint(dr, first, count, indexed, primitive, prior_vertices)) dr->cpu_painted = 1;',
     SKIPPED + 'a draw that is not painted counts as painted'),
]


def deform_unit(backend, deform):
    record_start = backend.index('typedef struct {\n    u32 vb_byte_offset;')
    record_end = backend.index('} D3D12DrawRecord;', record_start) + len('} D3D12DrawRecord;')
    decl_start = backend.index('enum { VC_N')
    decl_end = backend.index('static void vc_arena_view(', decl_start)
    profile_start = backend.index('/* RSX_VERTEX_PROFILE=1:')
    profile = backend[profile_start:backend.index('static void rsx_vertex_profile_finish(', profile_start)]
    vc_helpers = ['static void vp_upload_reserve_bytes(', 'static void vp_upload_reserve(',
                  'static void vp_vs_unref(', 'static void vp_layout_begin(',
                  'static u32 rsx_record_color_masks(', 'static u32 rsx_cull_key(',
                  'static u64 rsx_polygon_offset_key(', 'static int vtx_pos_cap(',
                  'static void read_vp_vertex(', 'static void read_vp_vertex_packed(',
                  'static void vp_put_vertex(', 'static u32 index_array_base(',
                  'static u32 read_guest_index(', 'static u32 upload_tris_vp(',
                  'static u32 upload_tris_vp_indexed(', 'static u32 upload_strip_vp_indexed(']
    deform_head = deform[deform.index('#ifndef RSX_DEFORM_TARGETS_MAX'):
                         deform.index('/* ---------------------------------------------------------------------------\n * A. Capture:')]
    deform_cap_types = deform[deform.index('enum { DEFORM_CAPTURE_DRAWS'):
                              deform.index('/* Opens one capture file')]
    deform_paint_sec = deform[deform.index('/* RSX_DEFORM_DUMP: one painted texel'):
                              deform.index('/* ---------------------------------------------------------------------------\n * C. The shadow comparison.')]
    production = [
        deform_head,
        deform_cap_types,
        function(deform, 'static u32 deform_guest_index('),
        deform_paint_sec,
        function(deform, 'static void rsx_deform_capture('),
        '/* The shadow comparison (section C) is not in this unit. */\n'
        'static void deform_shadow_compare(RsxDeformSurface* s) { (void)s; }',
        function(deform, 'static void rsx_deform_batch_end(void)'),
        profile,
        'static struct { VPSlot* dst; u64 room; rsx_index_strip cursor; const rsx_state* owner; u32 epoch; int fan; } s_vc_io;',
        *drain_seam(backend),
        *worker_seam(backend),
        *[function(backend, sig) for sig in vc_helpers],
        backend[decl_start:decl_end],
        *arena_seam(backend),
        function(backend, 'static int vc_enabled(void)\n{'),
        function(backend, 'static u32 vc_ring('),
        function(backend, 'static u32 vc_upload('),
        function(backend, 'static void vc_join_run('),
        function(backend, 'static u32 vc_ring_arrays('),
        function(backend, 'static u32 vc_upload_arrays('),
        function(backend, 'static int vp_triangle_can_merge('),
        function(backend, 'static void d3d12_draw_arrays('),
        function(backend, 'static void d3d12_draw_indexed('),
    ]
    template = (FIXTURES / 'rsx_deform_continuation_cases.c.in').read_text(encoding='utf-8')
    return (template
            .replace('@PRELUDE@', (FIXTURES / 'rsx_vertex_continuation_prelude.c.in').read_text(encoding='utf-8'))
            .replace('@RECORD@', backend[record_start:record_end])
            .replace('@PRODUCTION@', '\n\n'.join(production)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    default_backend = ROOT / 'backend.c' if (ROOT / 'backend.c').is_file() else VIDEO / 'rsx_d3d12_backend.c'
    parser.add_argument('--backend', type=Path, default=default_backend)
    parser.add_argument('--baseline', type=Path)
    parser.add_argument('--pr-head', type=Path)
    parser.add_argument('--out', type=Path, default=ROOT.parent / 'temp/checks/rsx-vertex-continuation')
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    backend = args.backend.read_text(encoding='utf-8').replace('\r\n', '\n')
    report = {'backend': str(args.backend), 'sha256': hashlib.sha256(args.backend.read_bytes()).hexdigest(),
              'cases': [], 'baseline_characterization': []}
    inputs = [Path(__file__), args.backend, VIDEO / 'rsx_vertex_fetch.c', VIDEO / 'rsx_vertex_fetch.h',
              VIDEO / 'rsx_commands.h', VIDEO / 'rsx_index_strip.h', VIDEO / 'rsx_vp_layout.h',
              VIDEO / 'rsx_upload_buffer.h', VIDEO / 'rsx_record_batch.h', VIDEO / 'rsx_mrt_masks.h',
              VIDEO / 'rsx_vertex_decode_tables.h', VIDEO / 'third_party/xxhash/xxhash.h',
              INCLUDE / 'ps3emu/ps3types.h', INCLUDE / 'ps3emu/error_codes.h', INCLUDE / 'ps3emu/endian.h',
              VIDEO / 'rsx_deform_surface.inc', VIDEO / 'rsx_deform_surface.h',
              VIDEO / 'rsx_surface_readback.h', VIDEO / 'rsx_texture_layout.c', VIDEO / 'rsx_texture_layout.h',
              FIXTURES / 'rsx_deform_continuation_cases.c.in',
              *(FIXTURES / f'rsx_vertex_continuation_{part}.c.in' for part in ['prelude', 'seams', 'cases'])]
    report['source_hashes'] = {str(path): hashlib.sha256(path.read_bytes()).hexdigest() for path in inputs}
    env = os.environ.copy()
    use_clang_cl = False
    if os.name == 'nt' and not env.get('CC'):
        try:
            from project import build_environment
            env = build_environment()
            compiler = env['MV_CLANG']
            use_clang_cl = True
        except Exception:
            compiler = shutil.which('clang') or shutil.which('cc')
    else:
        compiler = env.get('CC') or shutil.which('clang') or shutil.which('cc')
    if not compiler:
        raise SystemExit('A C compiler is required')

    def build(name, source, extra_sources=()):
        cfile = args.out / (name + '.c')
        exe = args.out / (name + ('.exe' if os.name == 'nt' else ''))
        cfile.write_text(source, encoding='utf-8')
        srcs = [str(cfile), str(VIDEO / 'rsx_vertex_fetch.c'), *(str(s) for s in extra_sources)]
        if use_clang_cl:
            command = [compiler, '/nologo', '/O1', '/I' + str(VIDEO), '/I' + str(INCLUDE),
                       *srcs, '/Fe' + str(exe), '/Fo' + str(args.out) + os.sep]
        else:
            command = [compiler, '-std=c11', '-O1', '-g', '-I' + str(VIDEO), '-I' + str(INCLUDE),
                       *srcs, '-o', str(exe), '-lm']
        result = subprocess.run(command, env=env, capture_output=True, text=True, timeout=60)
        (args.out / (name + '-build.log')).write_text(result.stdout + result.stderr, encoding='utf-8')
        report[name + '_build'] = {'command': command, 'returncode': result.returncode}
        if result.returncode:
            print(result.stdout + result.stderr)
            raise SystemExit(result.returncode)
        return exe
    def run(exe, case):
        result = subprocess.run([str(exe), *map(str, case)], capture_output=True, text=True, timeout=3)
        return {'case': case, 'returncode': result.returncode, 'stdout': result.stdout, 'stderr': result.stderr}

    exe = build('continuation', unit(backend))
    cases = []
    # Changed old bytes and current bytes must both retain their packet values.
    # Exercise a warmed hit with a gap, arena exhaustion, and contiguous fills.
    for placement in ['hit', 'full', 'contiguous']:
        for change in ['unchanged', 'source', 'constant', 'index']:
            for cache in [0, 1]:
                for parity in [0, 1]:
                    cases.append([placement, change, cache, parity, 0, 0])
    # Force growth inside the join, on either parity. Repeat at record capacity.
    for placement in ['hit', 'full']:
        for parity in [0, 1]:
            for fullrecords in [0, 1]:
                cases.append([placement, 'constant', 1, parity, 1, fullrecords])
    for change in ['begin', 'vs', 'layout', 'sampler', 'cull', 'mask', 'bias', 'zeta', 'fp']:
        for cache in [0, 1]:
            for fullrecords in [0, 1]:
                cases.append(['hit', change, cache, 1, 0, fullrecords])
    for case in cases:
        row = run(exe, case)
        report['cases'].append(row)
        if row['returncode']:
            print('FAIL', case, row['stdout'], row['stderr'])
    deform_src = (VIDEO / 'rsx_deform_surface.inc').read_text(encoding='utf-8').replace('\r\n', '\n')
    deform_exe = build('deform-continuation', deform_unit(backend, deform_src),
                       extra_sources=(VIDEO / 'rsx_texture_layout.c',))
    deform_row = run(deform_exe, [])
    report['deform_continuation'] = deform_row
    if deform_row['returncode']:
        print('FAIL deform-continuation', deform_row['stdout'], deform_row['stderr'])
    else:
        print(deform_row['stdout'].strip())
    for kind, mutants, prefix in [('brush', BRUSH_MUTANTS, 'FAIL brush: '), ('painter', PAINTER_MUTANTS, '')]:
        rows = report[f'{kind}_mutants'] = []
        for index, (name, old, new, reason) in enumerate(mutants):
            if deform_src.count(old) != 1:
                raise SystemExit(f'broken {kind} version "{name}": its text is not in the source once')
            mutant = build(f'deform-{kind}-mutant-{index}', deform_unit(backend, deform_src.replace(old, new)),
                           extra_sources=(VIDEO / 'rsx_texture_layout.c',))
            row = run(mutant, [])
            rows.append({'name': name, 'reason': reason, **row})
            if not row['returncode'] or f'{prefix}{reason}\n' not in row['stderr']:
                raise SystemExit(f'broken {kind} version "{name}" does not fail with: {reason}; {row["stderr"][-300:]}')
        print(f'PASS: {len(mutants)} broken {kind} versions rejected, each with the line that names its fault')
    if args.baseline:
        baseline = args.baseline.read_text(encoding='utf-8').replace('\r\n', '\n')
        report['baseline_sha256'] = hashlib.sha256(args.baseline.read_bytes()).hexdigest()
        old = build('baseline-merge', unit(backend, baseline))
        # These are negative diagnostics, not passing regression requirements.
        # They ask each source to keep distinct state in two records.
        for name in ['alpha', 'fpctrl', 'viewport', 'depth', 'target']:
            case = ['contiguous', name, 0, 0, 0, 0]
            for label, executable in [('base', old), ('corrected', exe)]:
                row = run(executable, case)
                row['source'] = label
                report['baseline_characterization'].append(row)
                print('BASELINE-DIAGNOSTIC', label, name, 'exit', row['returncode'])
        if args.pr_head:
            original = build('pr-head', unit(args.pr_head.read_text(encoding='utf-8').replace('\r\n', '\n')))
            report['pr_head_sha256'] = hashlib.sha256(args.pr_head.read_bytes()).hexdigest()
            for name in ['vs', 'layout']:
                for enabled in [0, 1]:
                    case = ['contiguous', name, enabled, 0, 0, 0]
                    for label, executable in [('base', old), ('pr-head', original), ('corrected', exe)]:
                        row = run(executable, case)
                        row['source'] = label
                        report['state_comparison'].append(row)
                        print('STATE-COMPARISON', label, name, 'cache', enabled, 'exit', row['returncode'])
    (args.out / 'results.json').write_text(json.dumps(report, indent=2))
    failed = sum(row['returncode'] != 0 for row in report['cases']) + (1 if deform_row['returncode'] else 0)
    print(f'continuation cases={len(cases)} failed={failed}')
    print('Limits: CPU record bytes and deform CPU painter only; authored watch, shader, sampler and submission adapters; no GPU or game run.')
    return bool(failed)


if __name__ == '__main__':
    raise SystemExit(main())
