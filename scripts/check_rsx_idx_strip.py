"""Check RSX_VP_IDXBUF: the index buffer strip upload against the expanded upload.

The fixture runs one authored strip mix through both production uploaders of
the backend and compares the triangles D3D12 draws: the expanded corners and
the corners that the index buffer decodes to must be the same packed vertex
bytes in the same order. Every mutant of the production text must make the
fixture fail.
"""
import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
VIDEO = ROOT / 'vendor/ps3recomp/libs/video'
HEADER = VIDEO / 'rsx_vp_layout.h'
FIXTURE = ROOT / 'scripts/fixtures/rsx_idx_strip.c.in'
PASS = 'PASS RSX_VP_IDXBUF: the index buffer strip upload draws the triangles of the expanded upload'
IDXBUF = 'static const rsx_vp_index_upload* upload_strip_vp_idxbuf('
MERGE = 'static int vp_triangle_can_merge('


def function(text, signature):
    """The production function from its signature to the end of its body."""
    start = text.index(signature)
    return text[start:text.index('\n}\n', start) + 3]


def scope(text, signature):
    """The byte range of a function, so a mutant stays inside that function."""
    start = text.index(signature)
    return start, text.index('\n}\n', start) + 3


def audit(text):
    """The record fill and the replay draw that the decode of the fixture mirrors."""
    indexed = function(text, 'static void d3d12_draw_indexed(')
    for line in ('rec = range->vertex_offset;', 'emitted = range->vertices;',
                 'dr->index_offset   = range ? range->index_offset : 0;',
                 'dr->index_count    = range ? range->index_count : 0;',
                 'dr->index_bytes    = range ? range->index_bytes : 0;'):
        assert line in indexed, 'the indexed draw fills the record from the index buffer upload: ' + line
    replay = function(text, 'static void gpu_pso_draw_indexed(')
    assert ('->DrawIndexedInstanced(s_d3d.cmd_list, dr->index_count, 1, 0,\n'
            '                                                 dr->vb_byte_offset / dr->vb_stride, 0);') in replay, \
        "the replay draws the index count of the record with the first stored vertex as base"
    assert 'half + dr->index_offset' in replay, 'the index buffer view starts at the index offset of the record'
    # The index buffer upload keeps the cursor and the restart rule of the expanded upload.
    body = function(text, IDXBUF)
    expanded = function(text, 'static u32 upload_strip_vp_indexed(')
    push = 'rsx_index_strip_push(&cursor, read_guest_index(state, first + k), fan,\n'
    expanded_push = 'rsx_index_strip_push(&s_vc_io.cursor, read_guest_index(state, first + k), fan,\n'
    assert body.count(push) == 1 and expanded.count(expanded_push) == 1
    assert 'state->restart_index_enable, state->restart_index,\n' in body
    assert 'if (owner != state || epoch != state->begin_epoch || previous_fan != fan) {' in body
    assert 'vp_put_vertex(state, &fetch_batch, triangle[v], out, o);\n                number = o++;' in body


# name, scope signature (None = the whole backend text), old text, new text
MUTANTS = [
    ('index-off-by-one', IDXBUF, 'number = o++;', 'number = ++o;'),
    ('restart-broken', IDXBUF, 'state->restart_index_enable, state->restart_index,',
     '0, state->restart_index,'),
    ('index-width-confusion', IDXBUF, 'if (index_bytes == 2u) ((uint16_t*)index_data)[n] = (uint16_t)number;',
     'if (index_bytes == 4u) ((uint16_t*)index_data)[n] = (uint16_t)number;'),
    ('index-store-width', IDXBUF, 'else ((uint32_t*)index_data)[n] = number;',
     'else ((uint16_t*)index_data)[n] = (uint16_t)number;'),
    ('winding-flipped', IDXBUF, '((state->index_array_dma >> 4) & 15u) != 1, triangle)) continue;',
     '((state->index_array_dma >> 4) & 15u) != 1, triangle)) continue;\n'
     '        { u32 swap = triangle[1]; triangle[1] = triangle[2]; triangle[2] = swap; }'),
    ('cursor-reset-each-call', IDXBUF, 'if (owner != state || epoch != state->begin_epoch || previous_fan != fan) {',
     'if (1) {'),
    ('merge-without-index-compare', MERGE, 'if (pv->index_count || index_count) return 0;\n', ''),
]
HEADER_MUTANTS = [
    ('width-rule-16-only', 'return (uint64_t)indices * 3u > 65536u ? 4u : 2u;', 'return 2u;'),
    ('width-rule-32-only', 'return (uint64_t)indices * 3u > 65536u ? 4u : 2u;', 'return 4u;'),
    ('vertex-start-unaligned', 'uint64_t vertex_offset = (index_offset + index_data + stride - 1) / stride * stride;',
     'uint64_t vertex_offset = index_offset + index_data;'),
]


def mutate(text, signature, old, new):
    if signature is None:
        assert text.count(old) == 1, 'mutant anchor must occur once: ' + old
        return text.replace(old, new)
    start, end = scope(text, signature)
    body = text[start:end]
    assert body.count(old) == 1, 'mutant anchor must occur once in the function: ' + old
    return text[:start] + body.replace(old, new) + text[end:]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=VIDEO / 'rsx_d3d12_backend.c')
    args = parser.parse_args()
    source = args.source.resolve()
    text = source.read_text(encoding='utf-8')
    audit(text)
    header = HEADER.read_text(encoding='utf-8')
    template = FIXTURE.read_text(encoding='utf-8')
    for placeholder in ('@RECORD@', '@FETCH_VERTEX_FUNCTION@', '@INDEXED_STRIP_FUNCTION@',
                        '@INDEX_BUFFER_FUNCTION@', '@MERGE@'):
        assert template.count(placeholder) == 1, placeholder
    record_end = text.index('} D3D12DrawRecord;') + len('} D3D12DrawRecord;')
    record = text[text.index('typedef struct {'):record_end]
    profile_start = text.index('/* RSX_VERTEX_PROFILE=1:')
    fetch_end = text.index('\n/* VTX_POS=', text.index('static void read_vp_vertex(', profile_start))
    # The block ends before VTX_POS and holds read_vp_vertex, read_vp_vertex_packed and vp_put_vertex.
    fetch = text[profile_start:fetch_end]
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ')
    out = ROOT / 'temp/checks' / ('rsx-idx-strip-' + stamp)
    out.mkdir(parents=True)
    fetch_source = VIDEO / 'rsx_vertex_fetch.c'
    include = ROOT / 'vendor/ps3recomp/include'
    env = os.environ.copy()
    if os.name == 'nt' and not env.get('CC'):
        from project import build_environment
        env = build_environment()
        compiler = env['MV_CLANG']
    else:
        compiler = env.get('CC', 'cc')
    # The form switch is not read by the extracted functions; the fixture calls both forms.
    env.pop('RSX_VP_IDXBUF', None)
    result = dict(game_inputs=False, mutants=[],
                  production_functions=['upload_strip_vp_indexed', 'upload_strip_vp_idxbuf', 'read_vp_vertex',
                                        'read_vp_vertex_packed', 'vp_put_vertex', 'vp_triangle_can_merge',
                                        'rsx_vp_index_layout', 'rsx_vp_index_bytes'],
                  source_hashes={str(p): hashlib.sha256(p.read_bytes()).hexdigest()
                                 for p in (source, HEADER, FIXTURE, fetch_source, Path(__file__))})

    def build_run(name, backend, layout_header):
        case = out / name
        case.mkdir()
        code = (template.replace('@RECORD@', record)
                .replace('@FETCH_VERTEX_FUNCTION@', fetch)
                .replace('@INDEXED_STRIP_FUNCTION@', function(backend, 'static u32 upload_strip_vp_indexed('))
                .replace('@INDEX_BUFFER_FUNCTION@', function(backend, IDXBUF))
                .replace('@MERGE@', function(backend, MERGE)))
        c, exe = case / 'check.c', case / ('check.exe' if os.name == 'nt' else 'check')
        # A mutated header sits next to the fixture: its quoted include wins.
        (case / 'rsx_vp_layout.h').write_text(layout_header, encoding='utf-8')
        c.write_text(code, encoding='utf-8')
        if os.name == 'nt':
            command = [compiler, '/nologo', '/O2', '/I' + str(include), '/I' + str(VIDEO),
                       str(c), str(fetch_source), '/Fe' + str(exe), '/Fo' + str(case) + os.sep]
        else:
            command = [compiler, '-std=c11', '-O2', '-I' + str(include), '-I' + str(VIDEO),
                       '-o', str(exe), str(c), str(fetch_source), '-lm']
        with (case / 'build.log').open('wb') as log:
            build = subprocess.run(command, env=env, stdout=log, stderr=subprocess.STDOUT, timeout=180)
        if build.returncode:
            print((case / 'build.log').read_text(encoding='utf-8', errors='replace'))
            return dict(case=name, build_returncode=build.returncode, returncode=None, output='')
        with (case / 'run.log').open('wb') as log:
            run = subprocess.run([str(exe)], env=env, stdout=log, stderr=subprocess.STDOUT, timeout=120)
        output = (case / 'run.log').read_text(encoding='utf-8', errors='replace')
        return dict(case=name, build_returncode=0, returncode=run.returncode, output=output)

    current = build_run('current', text, header)
    print(current['output'], end='')
    failed = current['build_returncode'] != 0 or current['returncode'] != 0 or PASS not in current['output']
    for name, signature, old, new in MUTANTS:
        case = build_run(name, mutate(text, signature, old, new), header)
        killed = case['returncode'] not in (None, 0) and 'FAIL' in case['output']
        result['mutants'].append(dict(name=name, killed=killed, returncode=case['returncode'],
                                      first_failure=next((line for line in case['output'].splitlines() if 'FAIL' in line), '')))
        print(f"mutant {name}: {'killed' if killed else 'SURVIVED'}")
        failed = failed or not killed
    for name, old, new in HEADER_MUTANTS:
        case = build_run(name, text, mutate(header, None, old, new))
        killed = case['returncode'] not in (None, 0) and 'FAIL' in case['output']
        result['mutants'].append(dict(name=name, killed=killed, returncode=case['returncode'],
                                      first_failure=next((line for line in case['output'].splitlines() if 'FAIL' in line), '')))
        print(f"mutant {name}: {'killed' if killed else 'SURVIVED'}")
        failed = failed or not killed
    (out / 'result.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    if failed:
        print('FAIL RSX_VP_IDXBUF index buffer check')
        print('Evidence:', out)
        return 1
    print(f'PASS: {len(MUTANTS) + len(HEADER_MUTANTS)} mutants killed')
    print('Evidence:', out)
    return 0


if __name__ == '__main__':
    sys.exit(main())
