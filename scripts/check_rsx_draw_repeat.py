"""Reused draw records (RSX_DRAW_REPEAT) against records prepared in full.

1. Audit: the three record sites of the backend ask for the kept record before
   they read the state, keep the prepared record before the capture of the CPU
   surface, and prepare the same fields.
2. The production record, rsx_draw_repeat.inc and draw_repeat_pso run with an
   authored state source over random draws, state changes, transfers and batch
   ends. The fields come from the text of the record sites, so a new field that
   no run of rsx_draw_repeat.inc holds fails here. Each record must equal one
   prepared in full, and equal ids must mean equal fields, in modes 1 and 2.
3. A state that changes without its counter must fail in mode 1 and be counted
   in mode 2. Mutants of the production text must fail.
No game input; no performance claim."""
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
VIDEO = ROOT / 'vendor/ps3recomp/libs/video'
FIXTURE = ROOT / 'scripts/fixtures/rsx_draw_repeat.c.in'
# Set for each draw, also when the record is reused.
OWN = {'begin_epoch', 'vs_idx', 'vb_stride', 'seg_first', 'seg_count', 'seg_verts', 'is_clear', 'tex_slot'}
# Written by the functions that a record site calls.
CALLED = {'current_rt_off(&dr->rt_w, &dr->rt_h, dr->rt_mrt)': ['rt_w', 'rt_h', 'rt_mrt'],
          'record_tex_copy(dr)': ['tex', 'tex_set_mask']}
MUTANTS = [
    ('blend fields not copied', '    { REPEAT_RUN(blend, rt_off) },', '    //'),
    ('viewport fields not copied', 'REPEAT_RUN(rt_mrt, is_clear)', 'REPEAT_RUN(rt_mrt, vp_x)'),
    ('state counter ignored', 's_repeat.generation != g_rsx_state_generation ||', ''),
    ('batch ignored', 's_repeat.batch != s_fp_snap_batch', '0'),
    ('transfer ignored', 'if (s_repeat.transfers != g_rsx_transfer_generation) {', 'if (0) {'),
    ('other program bytes under the old id', 's_repeat.r.state_id = s_repeat.last_id;', ''),
    ('vertex program of the kept record', 'st->begin_epoch;\n    dr->vs_idx = vs_idx;', 'st->begin_epoch;\n    dr->vs_idx = s_repeat.r.vs_idx + 0 * vs_idx;'),
    ('one id for all states', '    if (!++s_repeat.last_id) s_repeat.last_id = 1u;\n    dr->state_id', '    s_repeat.last_id = 1u;\n    dr->state_id'),
    ('target units of an older record', 'memset(dr->tex_rt, 0xFF, sizeof dr->tex_rt);', ''),
    ('pipeline of another vertex program', 'dr->vs_idx == pv->vs_idx && ', ''),
    ('pipeline with repaired constants', 'from->plain && ', ''),
    ('pipeline that left the store', 'from->evict_gen == s_vp_fp_evictions &&', ''),
]


def block(text, end):
    """The typedef that ends with end."""
    stop = text.index(end) + len(end)
    return text[text.rindex('typedef struct {', 0, stop):stop]


def audit(backend):
    sites = re.findall(r'if \(draw_repeat_take\(dr, vs_idx\)\) \{ vs_idx = -1; goto repeated_(\d); \}\n(.*?)\n\s*draw_repeat_keep\(dr\);'
                       r'\n\s*repeated_\1: ;\n\s*cpu_surface_capture\(dr\);', backend, re.S)
    assert len(sites) == 3, 'three record sites take and keep the record, %d found' % len(sites)
    assert backend.count('draw_repeat_take(') == backend.count('draw_repeat_keep(dr);') == 3
    fields = []
    for _, body in sites:
        found = list(dict.fromkeys(re.findall(r'dr->(\w+)\s*=(?!=)', body)))
        for call, names in CALLED.items():
            assert call in body, call
            found += names
        assert OWN <= set(found), OWN - set(found)
        fields.append([f for f in found if f not in OWN and f != 'fp_snap'])
    assert set(fields[0]) == set(fields[1]) == set(fields[2]), 'the record sites prepare the same fields'
    return sorted(fields[0])


def fill(fixture, parts):
    for name, text in parts.items():
        assert fixture.count('@%s@' % name) == 1, name
        fixture = fixture.replace('@%s@' % name, text)
    return fixture


def build(env, work, text):
    source, exe = work / 'repeat.c', work / 'repeat.exe'
    source.write_text(text, encoding='utf-8', newline='\n')
    built = subprocess.run([env['MV_CLANG'], '/nologo', '/D_CRT_SECURE_NO_WARNINGS', '/W3', '/WX', '/O1', '/clang:-Wno-unused-function',
                            f'/I{VIDEO}', f'/I{ROOT / "vendor/ps3recomp/include"}', str(source), f'/Fe{exe}'],
                           cwd=work, env=env, capture_output=True, text=True, errors='replace', timeout=240)
    assert built.returncode == 0, (built.stdout + built.stderr)[-3000:]
    return exe


def run(env, exe, mode, case):
    ran = subprocess.run([str(exe), case], cwd=exe.parent, env={**env, 'RSX_DRAW_REPEAT': mode}, capture_output=True,
                         text=True, errors='replace', timeout=240)
    return ran.returncode, ran.stdout, ran.stderr


def main():
    if os.name != 'nt':
        raise SystemExit('the check needs clang-cl')
    sys.path.insert(0, str(ROOT / 'scripts'))
    from project import build_environment
    env = {k: v for k, v in build_environment().items() if not k.startswith(('RSX_', 'RT_', 'BLENDDBG'))}
    backend = (VIDEO / 'rsx_d3d12_backend.c').read_text(encoding='utf-8')
    fields = audit(backend)
    at = backend.index('static int draw_repeat_pso(u32 d)')
    text = fill(FIXTURE.read_text(encoding='utf-8'), {
        'SHARED': ' '.join('X(%s)' % f for f in fields),
        'RECORD': block(backend, '} D3D12DrawRecord;'),
        'PSO_CACHE': block(backend, '} DrawPSOCache;'),
        'REPEAT': (VIDEO / 'rsx_draw_repeat.inc').read_text(encoding='utf-8'),
        'PSO': backend[at:backend.index('\n}\n', at) + 3],
    })
    with tempfile.TemporaryDirectory(prefix='rsx-draw-repeat-') as directory:
        work = Path(directory)
        exe = build(env, work, text)
        for mode in '12':
            code, out, err = run(env, exe, mode, 'ok')
            assert code == 0 and 'WRONG' not in err, (out + err)[-3000:]
            print('mode %s: %d fields, %s' % (mode, len(fields), out.strip()))
        assert run(env, exe, '1', 'silent')[0], 'a state change without its counter is accepted'
        assert '[drawrepeat] WRONG' in run(env, exe, '2', 'silent')[2], 'mode 2 does not see a state change without its counter'
        for name, old, new in MUTANTS:
            assert text.count(old) == 1, (name, text.count(old))
            code, out, _ = run(env, build(env, work, text.replace(old, new)), '1', 'ok')
            assert code, 'mutant accepted: ' + name
            print('rejected: %s: %s' % (name, out.strip().splitlines()[-1] if out.strip() else 'exit %d' % code))
    print('PASS: reused draw records, %d mutants rejected' % len(MUTANTS))


if __name__ == '__main__':
    main()
