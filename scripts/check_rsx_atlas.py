"""The legacy atlas texture is uploaded for a batch that samples it, and for a
batch with no atlas resource for the size of the bound texture.

A bind of a B8 texture marks the atlas of the backend dirty. Only a record
without a vertex program samples it, so a race that binds one B8 texture per
frame paid two resource creations and a full copy per frame for nothing.

The bind, the walk over the records and the decision are the production text
(rsx_d3d12_backend.c, rsx_d3d12_atlas.h). They run against a model of the old
backend. Each mutant must fail. No game file is needed.

The count of the plan results is production text too (rsx_atlas_count). The
fixture reads the counters for one skip, one upload by a sampling record, one
upload without a resource and one keep, and it reads the line [ATLASUPLOAD].
"""
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VIDEO = ROOT / 'vendor/ps3recomp/libs/video'
sys.path.insert(0, str(ROOT / 'scripts'))


def between(text, start, end, with_end=False):
    assert text.count(start) == 1, f'{text.count(start)} places: {start}'
    at = text.index(start)
    stop = text.index(end, at)
    return text[at:stop + (len(end) if with_end else 0)]


def main():
    source = (VIDEO / 'rsx_d3d12_backend.c').read_text(encoding='utf-8')
    header = (VIDEO / 'rsx_d3d12_atlas.h').read_text(encoding='utf-8')
    template = (ROOT / 'scripts/fixtures/rsx_atlas.c.in').read_text(encoding='utf-8')
    uploaded = between(source, '                s_d3d.tex_ready = 1;\n', '\n                {')
    parts = {
        '@BIND@': between(source, '    if (base_fmt == 0x81 /* B8 */) {', 's_d3d.tex_bound = 0;\n    }\n', True),
        '@SAMPLED@': between(source, '        atlas_sampled |= ', '\n', True),
        '@DECISION@': between(source, '    int atlas = RSX_ATLAS_KEEP;', '    if (atlas == RSX_ATLAS_UPLOAD) {'),
        '@UPLOADED@': uploaded,
    }
    fixture = template
    for key, value in parts.items():
        assert fixture.count(key) == 1, key
        fixture = fixture.replace(key, value)
    # The pipelines must not choose by the upload itself.
    assert not re.search(r'tex_ready && s_d3d\.pipeline_state_vp\b', source), 'pipeline chosen by tex_ready'

    # name, text (the fixture or the header), old, new
    mutants = [
        ('upload without a sampling record', 'header', 'return sampled ? RSX_ATLAS_UPLOAD : RSX_ATLAS_SKIP;',
         'return RSX_ATLAS_UPLOAD;'),
        ('a skipped atlas is lost', 'header', '(bound || skipped) && (!ready || dirty)', 'bound && (!ready || dirty)'),
        ('a changed atlas stays old', 'header', '(!ready || dirty)', '(!ready)'),
        ('a vertex program samples it', 'header', 'return !is_vp && !is_clear && textured;', 'return !is_clear && textured;'),
        ('a clear samples it', 'header', 'return !is_vp && !is_clear && textured;', 'return !is_vp && textured;'),
        ('the skip is not kept', 'fixture', 'if (atlas == RSX_ATLAS_SKIP) s_d3d.tex_skipped = 1;', ''),
        ('a new size keeps the skip', 'fixture', '            s_d3d.tex_skipped = 0;\n        }', '        }'),
        ('the switch is lost', 'fixture', 'always || atlas_sampled', 'atlas_sampled'),
        ('a skip without a ready atlas', 'header', 'if (!ready) return RSX_ATLAS_UPLOAD;', ''),
        ('a keep counts as a skip', 'header', 'if (plan == RSX_ATLAS_SKIP) c->skipped++;', 'if (plan != RSX_ATLAS_UPLOAD) c->skipped++;'),
        ('an upload without a resource counts as a skip', 'header', 'if (plan == RSX_ATLAS_SKIP) c->skipped++;',
         'if (plan == RSX_ATLAS_SKIP || !ready) c->skipped++;'),
        ('an upload without a resource is not counted', 'header', 'if (!ready) c->no_resource++;', ''),
        ('the line comes for each batch', 'header', 'c->batches % 4096 == 0', '1'),
        ('the line never comes', 'header', 'c->skipped + c->uploaded == 1', 'c->skipped + c->uploaded == 0'),
    ]
    with tempfile.TemporaryDirectory(prefix='rsx-atlas-') as directory:
        out = Path(directory)

        def run(name, body, head):
            (out / 'rsx_d3d12_atlas.h').write_text(head, encoding='utf-8')
            unit = out / 'atlas.c'
            unit.write_text(body, encoding='utf-8')
            exe = out / f'{name}.exe'
            if os.name == 'nt':
                from project import build_environment
                env = build_environment()
                command = [env['MV_CLANG'], '/nologo', '/O1', '/W4', '/WX', '/clang:-Wno-unused-parameter', '/D_CRT_SECURE_NO_WARNINGS',
                           f'/I{out}', str(unit), f'/Fe{exe}']
            else:
                env = dict(os.environ)
                command = [env.get('CC', 'cc'), '-O1', '-Wall', '-Wextra', '-Wno-unused-parameter', '-Werror', f'-I{out}', str(unit), '-o', str(exe)]
            built = subprocess.run(command, cwd=out, env=env, capture_output=True, text=True, timeout=120)
            assert built.returncode == 0, f'{name}: {built.stdout}{built.stderr}'
            codes = []
            for always in ('0', '1'):
                game_env = {k: v for k, v in env.items() if k != 'RSX_ATLAS_ALWAYS'}
                if always == '1':
                    game_env['RSX_ATLAS_ALWAYS'] = '1'
                done = subprocess.run([str(exe), always], env=game_env, capture_output=True, text=True, timeout=60)
                codes.append((done.returncode, done.stdout))
            return codes

        actual = run('actual', fixture, header)
        assert all(code == 0 for code, _ in actual), actual
        for index, (name, where, old, new) in enumerate(mutants):
            text = header if where == 'header' else fixture
            assert text.count(old) == 1, f'{name}: {text.count(old)} places'
            changed = text.replace(old, new)
            codes = run(f'mutant{index}', fixture if where == 'header' else changed, changed if where == 'header' else header)
            assert any(code == 1 for code, _ in codes), f'mutant survived: {name}'
    print(f'PASS legacy atlas: upload for a sampling batch or for a new resource, same pictures and pipeline choice; '
          f'the [ATLASUPLOAD] counters skip, upload, no resource and keep; {len(mutants)} mutants fail')


if __name__ == '__main__':
    main()
