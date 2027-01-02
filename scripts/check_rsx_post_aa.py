"""RSX_POST_AA=fxaa or smaa: the finished picture goes to the display with smooth edges, and nothing else changes.

On Windows, frames of the complete backend on the software adapter (scripts/fixtures/rsx_post_aa_frames.c): white
blades on black. The pixels at the edges must come closer to the true share of white, all others keep their value, a
HUD of single pixels stays sharp, another pass reads the picture as it was drawn, and one state of the picture costs
one pass. Also when the picture changes between two reads, when the host turns the filter off and on, and at other
scales of the picture. The files of SMAA are the published ones. Broken variants of the source must fail."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import check_rsx_res_scale as frames

INC, BACKEND = 'rsx_post_aa.inc', 'rsx_d3d12_backend.c'
MUTANTS = {
    'every pass reads the smoothed copy': (INC, 'if (!srv_draw_smooths(dr)) return 0;', 'if (!s_post_aa_batch) return 0;'),
    'a pass for each read': (INC, '        if (e->gen == r->gpu_generation) continue;\n', ''),
    'the copy of the first state': (INC, 'if (e->gen == r->gpu_generation) continue;', 'if (e->gen != ~0ull) continue;'),
    'the pipeline of the draw is lost': (INC, 'if (passes) s_d3d.cmd_list->lpVtbl->SetPipelineState(s_d3d.cmd_list, graphics);', '(void)graphics;'),
    'the size of the title': (INC, 'const u32 w = off_rt_host_w(r), h = off_rt_host_h(r);', 'const u32 w = r->w, h = r->h;'),
    'the views of a target that is gone': (INC, 'if (s_post_aa[i].src == target) s_post_aa[i].src = NULL;', '(void)target;'),
    'a target goes without a word': (BACKEND, '    post_aa_forget(r->res);\n', ''),
    'on for every value': (INC, "if (!text || !*text || !strcmp(text, \"0\")) return 0;", ''),
    'one table for the display and another pass': (BACKEND, '    if (srv_draw_smooths(a) != srv_draw_smooths(b)) return 0;\n', ''),
    'a shared table without the pass': (BACKEND, '                    dr->aa_mask = _pdr->aa_mask;\n', ''),
    'a colour output as a finished picture': (BACKEND, ' && !dr->rt_mrt[0] && !dr->rt_mrt[1] && !dr->rt_mrt[2];', ';'),
    'the switch never read': (INC, '    s_post_aa_batch = post_aa_on();\n', ''),
    'the edge on the wrong side': (INC, 'if (g1 >= g2) { across = -across;', 'if (g1 < g2) { across = -across;'),
    'no search along the edge': (INC, 'for (int i = 2; i < STEPS && !(r1 && r2); i++)', 'for (int i = STEPS; i < STEPS; i++)'),
    'smaa without its tables': (INC, '        if (smaa) smaa_fill();\n', ''),
    'the tables with the rows of the source': (INC, 'memcpy(p + (size_t)y * smaa_table_row(i),', 'memcpy(p + (size_t)y * k_smaa_table[i].pitch,'),
    'smaa without the blend': (INC, '            post_aa_pass(e, s_smaa.pso[2]);\n', ''),
    'smaa without the edges': (INC, 'for (int k = 0; k < 2; k++) {\n                post_aa_pass', 'for (int k = 1; k < 2; k++) {\n                post_aa_pass'),
    'the steps of smaa keep their size': (INC, 'for (int i = 0; i < 3; i++) if (*all[i])', 'for (int i = 0; i < 1; i++) if (*all[i])'),
    'the copy of the other filter': (INC, 'e->filter = s_post_aa_batch; e->gen = ~0ull;', 'e->filter = s_post_aa_batch;'),
    'smaa-only with two samples': (INC, 'return POST_AA_SMAA | POST_AA_SINGLE;', 'return POST_AA_SMAA;'),
    'smaa reads the nearest pixel': (INC, '"#define SMAASampleLevelZero(tex, coord) tex.SampleLevel(LinearSampler,', '"#define SMAASampleLevelZero(tex, coord) tex.SampleLevel(PointSampler,'),
}


def one_read(backend, inc):
    """The host changes the switch on another thread: one read for each batch, and every decision uses its value."""
    begin = inc.index('static void post_aa_batch_begin(void)')
    body = inc[begin:inc.index('\n}\n', begin)]
    assert body.count('s_post_aa_batch = post_aa_on();') == 1, 'the batch does not take the switch'
    assert (backend + inc).count('post_aa_on()') == 1, 'the switch is read again within a batch'
    assert (backend + inc).count('s_post_aa_batch = ') == 1, 'the switch of the batch changes within it'
    decide = backend.index('post_aa_batch_begin();')
    assert decide < backend.index('srv_draw_memo_begin_batch();', decide) < backend.index('post_aa_reads(dr, rt)'), 'decided before the read'


def third_party():
    """The files of SMAA are the published ones, and the renderer compiles the text of SMAA.hlsl."""
    folder = frames.VENDOR / 'third_party/smaa'
    for entry in json.loads((folder / 'source.json').read_text(encoding='utf-8'))['upstream_files']:
        text = (folder / entry['path']).read_bytes().replace(b'\r\n', b'\n')   # Git can change the ends of the lines
        assert entry['sha256'] in [hashlib.sha256(text.replace(b'\n', end)).hexdigest() for end in (b'\n', b'\r\n')], \
            entry['path'] + ' is not the published file'
    subprocess.run([sys.executable, str(folder / 'gen_smaa_hlsl.py'), '--check'], check=True)


def run(environment, exe, work, value, hardware=False):
    env = {k: v for k, v in environment.items() if not k.startswith(('RSX_', 'CELLMARK_', 'GCM_', 'D3D12_'))}
    env.update(RSX_HEADLESS='1')
    if not hardware:
        env['RSX_D3D12_WARP'] = '1'
    if value is not None:
        env['RSX_POST_AA'] = value
    result = subprocess.run([str(exe), value if value in ('fxaa', 'smaa') else 'off'], cwd=work, env=env, capture_output=True, text=True, errors='replace', timeout=300)
    notes = [line for line in result.stderr.splitlines() if line.startswith(('[bench]', '[POSTAA]'))]
    if result.returncode == 0:
        return '', notes
    lines = [line for line in result.stderr.splitlines() if line.startswith('FAIL')]
    return '\n'.join(lines[:12]) or f'exit {result.returncode}: ' + result.stderr[-1500:], notes


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--hardware', action='store_true', help='draw the frames on the graphics card')
    parser.add_argument('--no-mutants', action='store_true')
    parser.add_argument('--verbose', action='store_true', help='print the errors at the edges')
    args = parser.parse_args()
    backend, inc = ((frames.VIDEO / name).read_text(encoding='utf-8') for name in (BACKEND, INC))
    one_read(backend, inc)
    third_party()
    for broken in ((backend.replace('return s_post_aa_batch &&', 'return post_aa_on() &&'), inc),
                   (backend, inc.replace('    s_post_aa_batch = post_aa_on();\n', '')),
                   (backend.replace('    post_aa_batch_begin();\n', ''), inc)):
        assert broken != (backend, inc)
        try:
            one_read(*broken)
        except (AssertionError, ValueError):
            continue
        raise AssertionError('accepted: the switch is not read once for each batch')
    if os.name != 'nt':
        print('SKIP post-process anti-aliasing: the D3D12 backend is for Windows')
        return 0
    import project
    environment = project.build_environment()
    fixture = 'rsx_post_aa_frames.c'
    with tempfile.TemporaryDirectory(prefix='rsx-post-aa-', ignore_cleanup_errors=True) as directory:
        root = Path(directory)
        exe = frames.build_frames(environment, root / 'frames', fixture=fixture)
        for value in (None, '0', 'fxaa', 'smaa', 'smaa4x'):
            failure, notes = run(environment, exe, root / 'frames', value, args.hardware)
            if args.verbose:
                print(value, *notes, sep='\n  ')
            assert not failure, f'RSX_POST_AA={value}:\n{failure}'
            assert (value == 'smaa4x') == any('must be 0, none, fxaa, fxaa-only, smaa or smaa-only' in line for line in notes), (value, notes)
        count = 0
        if not args.no_mutants:
            def one(item):
                index, (name, edit) = item
                work = root / f'mutant{index}'
                mutant = frames.build_frames(environment, work, frames.overlay(work, edit), fixture)
                return name, any(run(environment, mutant, work, value)[0] for value in ('fxaa', 'smaa', None))
            with ThreadPoolExecutor(4) as pool:
                for name, caught in pool.map(one, enumerate(MUTANTS.items())):
                    assert caught, 'accepted: ' + name
                    count += 1
    print(f'PASS post-process anti-aliasing: edges, flat pixels, HUD, other passes, switches and scales; {count} broken variants rejected')
    return 0


if __name__ == '__main__':
    sys.exit(main())
