"""Compile actual draw callbacks with authored storage/submission adapters."""
import argparse
import os
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]

def expand(source, template):
    start = source.index('typedef struct {')
    end = source.index('} D3D12DrawRecord;', start) + len('} D3D12DrawRecord;')
    first = source.index('static void d3d12_draw_arrays(')
    last = source.index('static void d3d12_bind_texture(', first)
    # The RSX_STRIP_NATIVE switch reader (when present) stands before the merge test.
    helper = source.find('/* RSX_STRIP_NATIVE=1:')
    if helper < 0:
        helper = source.find('static int vp_triangle_can_merge(')
    functions = source[helper if helper >= 0 else first:last]
    layout = ''
    if 'vp_layout_begin(' in functions:
        # The production layout selection and reference return, not stubs.
        for signature in ('static void vp_vs_unref(', 'static void vp_layout_begin('):
            at = source.index(signature)
            layout += source[at:source.index('\n}\n', at) + 3]
    # The RSX_VP_IDXBUF switch reader (when present) is production code too.
    switch_at = source.find('/* RSX_VP_IDXBUF=1:')
    # The block ends at its blank line: the reader and the batch counters.
    switch = source[switch_at:source.index('\n\n', switch_at)] if switch_at >= 0 else ''
    template = (template.replace('@RECORD@', source[start:end]).replace('@HELPER@', '')
                .replace('@LAYOUT@', layout).replace('@CALLBACKS@', functions))
    return template.replace('@IDXBUF@', switch) if '@IDXBUF@' in template else template

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--cc', default=None)
    parser.add_argument('--baseline')
    args = parser.parse_args()
    env = None
    if os.name == 'nt':
        from project import build_environment
        env = build_environment()
    args.cc = args.cc or (env['MV_CLANG'] if env else os.environ.get('CC', 'cc'))
    current = (ROOT / 'vendor/ps3recomp/libs/video/rsx_d3d12_backend.c').read_text()
    cases = [('current', current, False, None)]
    # An unconditional capacity reservation restores the original ordering defect.
    import re
    mutant, substitutions = re.subn(r'    if \(![^\n]*vp_triangle_can_merge[^\n]*\n        ensure_draw_record_capacity\(\);', '    ensure_draw_record_capacity();', current)
    indexed_anchor = '    if (!can_merge_pre) {'
    if substitutions != 1 or mutant.count(indexed_anchor) != 1:
        raise RuntimeError('preflight control did not modify source')
    mutant = mutant.replace(indexed_anchor, '    if (1) {')
    cases.append(('reservation-before-merge', mutant, True, None))
    # A merge predicate without the index compare lets an indexed record and an
    # expanded upload share one record.
    compare = 'if (pv->index_count || index_count) return 0;\n'
    if current.count(compare) != 1:
        raise RuntimeError('preflight control did not find the index compare')
    cases.append(('merge-without-index-compare', current.replace(compare, '', 1), True, None))
    if args.baseline:
        # The baseline is the old backend with the fixture of the same revision:
        # the record layout of the two must agree.
        old, old_template = [subprocess.check_output(['git', 'show', args.baseline + ':' + path], cwd=ROOT).decode()
                             for path in ('vendor/ps3recomp/libs/video/rsx_d3d12_backend.c',
                                          'scripts/fixtures/rsx_triangle_capacity.c.in')]
        cases.append(('baseline', old, True, old_template))
    with tempfile.TemporaryDirectory(prefix='triangle-capacity-') as directory:
        out = Path(directory)
        for capacity in (4, 2048):
            for name, source, reject, template in cases:
                src = out / (name + '.c')
                exe = out / (name + ('.exe' if os.name == 'nt' else ''))
                src.write_text(expand(source, template or (ROOT / 'scripts/fixtures/rsx_triangle_capacity.c.in').read_text()))
                if Path(args.cc).name.lower() in ('clang-cl', 'clang-cl.exe', 'cl', 'cl.exe'):
                    command = [args.cc, '/nologo', '/std:c11', '/I' + str(ROOT / 'vendor/ps3recomp/include'), '/I' + str(ROOT / 'vendor/ps3recomp/libs/video'), '/DMAX_DRAWS=' + str(capacity), str(src), '/Fe' + str(exe), '/Fo' + str(out / (name + '.obj'))]
                else:
                    command = [args.cc, '-std=gnu11', '-I' + str(ROOT / 'vendor/ps3recomp/include'), '-I' + str(ROOT / 'vendor/ps3recomp/libs/video'), '-DMAX_DRAWS=' + str(capacity), str(src), '-o', str(exe)]
                subprocess.run(command, cwd=out, env=env, check=True, text=True, timeout=120)
                for indexed in (0, 1):
                    # Both strip forms: the switch off (today's bytes) and on.
                    for mode in ('off', 'on'):
                        run_env = dict(env if env is not None else os.environ)
                        run_env.pop('RSX_VP_IDXBUF', None)
                        if mode == 'on':
                            run_env['RSX_VP_IDXBUF'] = '1'
                        result = subprocess.run([str(exe), str(indexed)], capture_output=True, text=True, timeout=20, env=run_env)
                        if reject:
                            if result.returncode == 0 or 'FAIL' not in result.stderr:
                                raise RuntimeError(name + ' did not expose triangle loss: ' + result.stdout + result.stderr)
                        elif result.returncode or 'PASS exact triangle output' not in result.stdout:
                            raise RuntimeError(result.stdout + result.stderr)
                        print(f'{name}: capacity={capacity} indexed={indexed} idxbuf={mode} ' + ('expected rejection' if reject else 'PASS'))


if __name__ == '__main__':
    main()
