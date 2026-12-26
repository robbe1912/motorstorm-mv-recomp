"""Execute the actual guest sampler decoder, table owner and retirement adapter.

Compiles the production rsx_d3d12_guest_sampler.h and
rsx_d3d12_sampler_tables.inc, plus vp_upload_retire extracted from the backend,
against authored owner-tagged COM objects (scripts/fixtures). Covers checked
retirement (device error, incomplete fence, removed sentinel), shutdown and
re-initialization on a new device, the compiled pixel-shader sampler mask for
tables and draw merging, the previous-bind memo (same inputs, same table; the
memo dies with a retirement and with a shutdown), and live mutants of each fix.
Each run is made in both arms (RSX_RECORD_MASKS=0 and 1); the output of the
old arm is the reference.
"""
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
VIDEO = ROOT / 'vendor/ps3recomp/libs/video'
FIX = ROOT / 'scripts/fixtures'
INC = 'rsx_d3d12_sampler_tables.inc'
ARMS = (0, 1)   # RSX_RECORD_MASKS: the old loops, then the masks of the record


def function(source, signature):
    start = source.index(signature)
    opening = source.index('{', start)
    clean = re.sub(r'/\*[\s\S]*?\*/|//[^\n]*|"(?:\\.|[^"\\])*"',
                   lambda match: ' ' * len(match[0]), source)
    depth, end = 1, opening + 1
    while depth:
        depth += (clean[end] == '{') - (clean[end] == '}')
        end += 1
    return source[start:end]


def source_checks(source):
    render = function(source, 'static void render_frame(')
    assert render.index('gpu_pso_retire();') < render.index('guest_sampler_retire();') \
        < render.index('phase_gpu_collect();'), 'retire sampler tables after checked PSO retirement'
    assert 'guest_sampler_bind(dr, dpso ? dsampler_mask : 0u)' in render, \
        'bind with the active compiled pixel-shader sampler mask'
    assert render.index('dsampler_mask = s_pso_sampler_mask;') < render.index('guest_sampler_bind('), \
        'capture the mask from this draw\'s vp_get_fp_pso result'
    shutdown = function(source, 'void rsx_d3d12_backend_shutdown(')
    assert shutdown.index('gpu_working_sets_release();') < shutdown.index('guest_sampler_shutdown();'), \
        'shutdown releases sampler owners after checked working-set retirement'
    start = source.index('static ID3D12PipelineState* vp_get_fp_pso(int vs_idx')
    pso = source[start:source.index('\n}\n', start)]   # char literals defeat brace matching
    assert 'key.sampler_mask = rsx_guest_sampler_mask(hlsl);' in pso
    assert 'guest_sampler_note_mask(key.ucode_hash, key.sampler_mask);' in pso
    assert 's_pso_sampler_mask = e->pso ? e->sampler_mask : 0;' in pso
    merge = function(source, 'static int vp_triangle_can_merge(')
    assert 'guest_sampler_matches(pv)' in merge
    assert 'rsx_guest_sampler_regs sampler[16];' in source and 'u32 fp_snap;' in source
    assert 'u32 sampler_mask;' in source and '#define VP_FPSNAP_MAX 512' in source
    # Static samplers are gone: every VP draw binds a root-parameter-3 table.
    assert 'rd.NumStaticSamplers = 0;' in source and 'rp[3].ParameterType = D3D12_ROOT_PARAMETER_TYPE_DESCRIPTOR_TABLE;' in source


def main():
    source = (VIDEO / 'rsx_d3d12_backend.c').read_text(encoding='utf-8')
    source_checks(source)
    retire = function(source, 'static int vp_upload_retire(')
    template = (FIX / 'rsx_sampler_tables.c.in').read_text(encoding='utf-8')
    unit_text = template.replace('@VP_UPLOAD_RETIRE@', retire)
    inc = (VIDEO / INC).read_text(encoding='utf-8')
    env = os.environ.copy()
    if os.name == 'nt':
        from project import build_environment
        env = build_environment()
    with tempfile.TemporaryDirectory(prefix='rsx-sampler-tables-') as directory:
        out = Path(directory)

        def build(name, inc_text):
            include = out / (name + '-src')
            include.mkdir()
            shutil.copy(FIX / 'rsx_sampler_d3d12_mock.h', include / 'd3d12.h')
            shutil.copy(VIDEO / 'rsx_d3d12_guest_sampler.h', include / 'rsx_d3d12_guest_sampler.h')
            shutil.copy(VIDEO / 'rsx_depth_sample.h', include / 'rsx_depth_sample.h')
            shutil.copy(VIDEO / 'rsx_bytes.h', include / 'rsx_bytes.h')
            shutil.copy(VIDEO / 'rsx_record_masks.h', include / 'rsx_record_masks.h')
            shutil.copy(VIDEO / 'rsx_env_once.h', include / 'rsx_env_once.h')
            (include / INC).write_text(inc_text, encoding='utf-8')
            unit = include / 'test.c'
            unit.write_text(unit_text, encoding='utf-8')
            exe = out / (name + ('.exe' if os.name == 'nt' else ''))
            if os.name == 'nt':
                command = [env['MV_CLANG'], '/nologo', '/D_CRT_SECURE_NO_WARNINGS', '/I' + str(include), str(unit),
                           '/Fe' + str(exe), '/Fo' + str(include) + os.sep]
            else:
                command = [env.get('CC', 'cc'), '-std=c11', '-Wall', '-Wextra', '-Werror',
                           '-Wno-unused-function', '-I' + str(include), str(unit), '-o', str(exe)]
            subprocess.run(command, cwd=out, env=env, check=True, timeout=60)
            return exe

        def run(exe, args=(), arm=0):
            arm_env = dict(env, RSX_RECORD_MASKS=str(arm))
            return subprocess.run([str(exe), *args], capture_output=True, text=True, timeout=15, env=arm_env)

        actual = build('actual', inc)
        for args in [[], ['device'], ['incomplete'], ['removed-sentinel'], ['shutdown-failed']]:
            outputs = []
            for arm in ARMS:
                result = run(actual, args, arm)
                assert result.returncode == 0 and 'failures=0' in result.stdout, (args, arm, result)
                outputs.append(result.stdout)
            assert outputs[0] == outputs[1], (args, 'the two arms differ')
            print('actual', ' '.join(args) or 'default', result.stdout.strip().splitlines()[-1], 'in both arms')

        # Each review finding, reintroduced into the production include, must fail.
        mutants = [
            ('unchecked-retire', '    if (!vp_upload_retire(NULL)) {', '    if (0) {',
             ['incomplete'], 'failed retirement keeps overflow heaps'),
            ('unchecked-retire-device', '    if (!vp_upload_retire(NULL)) {', '    if (0) {',
             ['device'], 'failed retirement keeps overflow heaps'),
            ('every-bound-unit', 'rsx_guest_sampler_table(dr->sampler, set, mask,',
             'rsx_guest_sampler_table(dr->sampler, set, mask | 0xFFFFu,', [],
             'unused unit changes create no sampler identities'),
            ('merge-every-unit', '        if (!(mask & (1u << u))) continue;\n', '        (void)mask;\n', [],
             'unsampled unit change does not split a merge'),
            ('merge-disabled-units', '        if (!rsx_guest_sampler_same(&dr->sampler[u], &now)) return 0;',
             '        if (memcmp(&dr->sampler[u], &now, sizeof now)) return 0;', [],
             'unit disabled on both sides does not split a merge'),
            ('shutdown-keeps-owners', '    s_sampler_base = s_sampler_overflow = NULL;\n', '', [],
             'shutdown clears every owner'),
            ('shutdown-releases-unchecked', '            if (retired && h->heap) h->heap->lpVtbl->Release(h->heap);',
             '            if (h->heap) h->heap->lpVtbl->Release(h->heap);', ['shutdown-failed'],
             'failed shutdown retirement never releases heaps'),
            ('memo-ignores-depth',
             '        (!mask || (s_sampler_memo.depth_mask == dmask &&\n'
             '                   (!dmask || rsx_bytes_equal(s_sampler_memo.depth, dr->depth_view, sizeof s_sampler_memo.depth))))) {',
             '        1) {', [], 'a changed depth view is not served from the memo'),

            ('memo-ignores-mask', 's_sampler_memo.valid && s_sampler_memo.mask == mask &&', 's_sampler_memo.valid &&',
             [], 'the fallback mask is not served from the memo'),
            ('memo-ignores-set', '        rsx_bytes_equal(s_sampler_memo.set, set, sizeof set) &&\n', '', [],
             'a cleared unit is not served from the memo'),
            ('memo-ignores-registers',
             '        rsx_bytes_equal(s_sampler_memo.sampler, dr->sampler, sizeof s_sampler_memo.sampler) &&\n', '', [],
             'sampled unit change is kept'),
            ('memo-outlives-retirement', '    s_sampler_memo.valid = 0;   /* the base heap can restart at slot 0 */\n',
             '', [], 'the table is created again at slot 0 after a retirement'),
            ('memo-outlives-shutdown', '    s_sampler_memo.valid = 0;\n    s_sampler_guest_units = s_sampler_tables_made = 0;',
             '    s_sampler_guest_units = s_sampler_tables_made = 0;', [], 'shutdown clears the previous-bind memo'),
        ]
        # name, old, new, arguments, the words of the FAIL line, the arms that must fail
        mutants = [(*mutant, ARMS) for mutant in mutants]
        # The mask arm of the bind: it reads the masks of the record. Arm 1 only.
        mutants += [
            ('mask-arm-set-bit-of-the-next-unit', 'set[u] = (int)((dr->tex_set_mask >> u) & 1u);',
             'set[u] = (int)((dr->tex_set_mask >> ((u + 1u) & 15u)) & 1u);', [],
             'a cleared unit is not served from the memo', (1,)),
            ('mask-arm-without-the-depth-mask', 'dmask = mask & dr->depth_view_mask;', 'dmask = 0;', [],
             'a changed depth view is not served from the memo', (1,)),
        ]
        for name, before, after, args, failure, arms in mutants:
            assert inc.count(before) == 1, name
            exe = build(name, inc.replace(before, after))
            for arm in ARMS:
                result = run(exe, args, arm)
                assert (result.returncode != 0 and 'FAIL ' + failure in result.stdout) or arm not in arms, (name, arm, result)
                if arm in arms:
                    print('mutant', name, f'caught in masks={arm}:', failure)
    print(f'PASS: sampler decoder, compiled-PS mask, checked retirement, shutdown/re-init and mutants '
          f'({len(mutants)} mutants) in both arms')


if __name__ == '__main__':
    main()
