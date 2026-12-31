"""Check RSX_HEAP_POOL=1: textures and targets that share graphics heaps.

1. Any system: rsx_heap_map.h against a plain list of units, 60,000 random
   steps for each size of a heap, and changed copies that must fail.
2. Any system: the backend text. Each user of the pool records the change of the
   owner and writes every texel before the first use.
3. Windows: rsx_d3d12_heap_pool.inc on a real D3D12 device with the debug layer.
   Textures keep their own bytes when ranges are used again, ranges come back,
   the worker has an unused heap ready at any time, and nothing is left at the
   end. Changed copies must fail.
4. Windows: the actual texture upload, target creation, target snapshot and
   reflection cube of the backend on memory that holds the bytes of earlier
   resources, and the fill of a target by a clear.

No window, no game data, no performance claim.
Run: python scripts/check_rsx_heap_pool.py [--hardware]
"""
import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VENDOR = ROOT / 'vendor/ps3recomp'
VIDEO = VENDOR / 'libs/video'
FIXTURES = ROOT / 'scripts/fixtures'
WINDOWS = os.name == 'nt'

MAP_MUTANTS = {
    'overlapping ranges': ('while (end > at && !rsx_heap_map_is_taken(m, end - 1u)) end--;', 'end = at;'),
    'a free unit is skipped': ('if (end > at) { at = end; continue; }', 'if (end > at) { at = end + 1u; continue; }'),
    'the count of free units': ('m->free_units -= units;', 'm->free_units -= 1u;'),
    'a free unit comes back': ('for (uint32_t i = first; i < first + units; i++) if (!rsx_heap_map_is_taken(m, i)) return 0;\n', ''),
    'the size is rounded down': ('(bytes + RSX_HEAP_UNIT - 1u) / RSX_HEAP_UNIT', 'bytes / RSX_HEAP_UNIT'),
    'a size above the heap': ('bytes && bytes <= (uint64_t)most * RSX_HEAP_UNIT ?', 'bytes && most ?'),
    'the last range is not found': ('at + units <= m->units;', 'at + units < m->units;'),
    'a range after the end of a smaller heap': ('at + units <= m->units;', 'at + units <= RSX_HEAP_UNITS;'),
    'a heap larger than the map': ('units < RSX_HEAP_UNITS ? units : RSX_HEAP_UNITS;', 'units;'),
}
POOL_MUTANTS = {
    'all at the start of the heap': ('(u64)range->first * RSX_HEAP_UNIT, d, state', '(u64)0, d, state'),
    'the range comes back at once': (
        'hr = (*out)->lpVtbl->SetPrivateDataInterface(*out, &s_heap_pool_key, (IUnknown*)range);', 'hr = S_OK;'),
    'the range never comes back': (
        'if (SUCCEEDED(hr)) {\n                    heap_pool_range_release((IUnknown*)range);', 'if (SUCCEEDED(hr)) {'),
    'no heap from the worker': ('if (s_heap_pool.wake) SetEvent(s_heap_pool.wake); ', '(void)0; '),
    'no first heap from the worker': ('CreateEventA(NULL, FALSE, TRUE, NULL);', 'CreateEventA(NULL, FALSE, FALSE, NULL);'),
    'a heap for a resource that never fits': ('rsx_heap_map_units(need.SizeInBytes, s_heap_pool_units[kind])', 'rsx_heap_map_units(need.SizeInBytes, 4096u)'),
    'a depth target': ('if (hp->Type != D3D12_HEAP_TYPE_DEFAULT || (d->Flags & D3D12_RESOURCE_FLAG_ALLOW_DEPTH_STENCIL)) return -1;',
                       'if (hp->Type != D3D12_HEAP_TYPE_DEFAULT) return -1;'),
    'the switch': ('if (!e || strcmp(e, "1") != 0 || s_heap_pool.on) return;', 'if ((e && 0) || s_heap_pool.on) return;'),
    'a heap is left': ('heap->lpVtbl->Release(heap); }\n        s_heap_pool.count[kind] = 0;', '(void)heap; }\n        s_heap_pool.count[kind] = 0;'),
}
BACKEND_MUTANTS = {
    'no clear of an empty target': ('    if (!filled && (placed || cleared)) {', '    if (!filled && cleared) {'),
    'no clear of a uniform target': ('    if (!filled && (placed || cleared)) {', '    if (!filled && placed && !cleared) {'),
    'the color of the clear': ('color[i] = (float)texel[i] / 255.0f;', 'color[i] = (float)texel[3 - i] / 255.0f;'),
    'a float clear': ('for (unsigned i = 0; i < sizeof texel; i++) if (texel[i]) return 0;', ''),
    'old bytes in a new cube': ('for (int f = 0; f < 6; f++) rt_cube_copy(e, f, face[f]);', ''),
    'no snapshot': ('s_d3d.cmd_list->lpVtbl->CopyResource(s_d3d.cmd_list, r->snap, r->res);', ''),
}


def compiler():
    if WINDOWS:
        sys.path.insert(0, str(ROOT / 'scripts'))
        from project import build_environment
        os.environ.update(build_environment())
        cc = os.environ.get('MV_CLANG') or shutil.which('clang-cl')
    else:
        cc = os.environ.get('CC') or shutil.which('cc') or shutil.which('clang')
    if not cc:
        raise SystemExit('C compiler required')
    return cc


def build(cc, folder, source, extra=(), libs=()):
    """Compile `source` in `folder`, whose files shadow the production ones."""
    exe = folder / 'test.exe'
    if WINDOWS:
        cmd = [cc, '/nologo', '/TC', '/std:c17', '/O1', '/MDd', '/Gy', '/Gw', '/UNDEBUG', '/D_CRT_SECURE_NO_WARNINGS',
               '/clang:-fno-strict-aliasing', '/clang:-ffp-contract=off', '/I' + str(folder)]
        cmd += ['/I' + str(i) for i in (VIDEO, VENDOR / 'include', VENDOR / 'runtime/platform/win32')]
        cmd += [str(source), *map(str, extra), '/Fo' + str(folder) + '/', '/Fe' + str(exe)]
        cmd += ['/link', '/OPT:REF', '/INCREMENTAL:NO', *libs] if libs else []
    else:
        cmd = [cc, '-std=c11', '-O1', '-Wall', '-Wextra', '-Werror', '-I' + str(folder), '-I' + str(VIDEO),
               str(source), *map(str, extra), '-o', str(exe)]
    result = subprocess.run(cmd, cwd=folder, capture_output=True, text=True, errors='replace', timeout=300)
    assert result.returncode == 0, f'{source.name}: compilation failed\n{result.stdout}{result.stderr}'
    return exe


def run(exe, *args, env=None):
    values = {k: v for k, v in os.environ.items() if not k.startswith(('RSX_', 'RT_', 'TEX_'))}
    values.update(env or {})
    return subprocess.run([str(exe), *args], capture_output=True, text=True, errors='replace', timeout=300, env=values)


def once(text, old, new, name):
    assert text.count(old) == 1, f'{name}: the text to change occurs {text.count(old)} times'
    return text.replace(old, new)


def last(result):
    lines = [x for x in (result.stdout + result.stderr).splitlines() if x.strip()]
    return next((x for x in lines if x.startswith('FAIL') or 'validation severity' in x), lines[-1] if lines else f'exit {result.returncode}')[:150]


def check_map(cc, out):
    header = (VIDEO / 'rsx_heap_map.h').read_text(encoding='utf-8')

    def attempt(name, text):
        folder = out / ('map-' + re.sub(r'\W+', '-', name)); folder.mkdir()
        (folder / 'rsx_heap_map.h').write_text(text, encoding='utf-8')
        return run(build(cc, folder, FIXTURES / 'rsx_heap_map.c'))
    result = attempt('production', header)
    assert result.returncode == 0 and 'PASS heap map' in result.stdout, result.stdout + result.stderr
    print(result.stdout.strip())
    for name, (old, new) in MAP_MUTANTS.items():
        result = attempt(name, once(header, old, new, name))
        assert result.returncode != 0, f'heap map: the changed header passes: {name}'
        print(f'PASS rejected: {name} ({last(result)})')


def wiring(backend):
    """None, or what is wrong with the users of the pool."""
    clean = re.sub(r'/\*[\s\S]*?\*/', '', backend)
    if clean.count('heap_pool_create(') != 6:
        return f"heap_pool_create is used {clean.count('heap_pool_create(')} times, not 6"
    for resource in ('t->res', 'r->res', 'r->snap', 'e->res'):
        create = clean.find(f'&{resource}, &placed)')
        use = clean.find(f'heap_pool_first_use({resource});', create)
        if 'if (placed)' not in clean[create:use]:
            return f'{resource}: no change of the owner of a placed resource'
        if create < 0 or use < 0 or 'CopyTextureRegion' in clean[create:use]:
            return f'{resource}: no change of the owner before the first use'
    target = clean[clean.index('static int off_rt_get('):]
    target = target[:target.index('\n}\n')]
    if 'memset(mp, 0, (size_t)pitch * h);' not in target:
        return 'a rejected guest fill leaves old bytes'
    if not re.search(r'if \(!filled && \(placed \|\| cleared\)\) \{[^}]*ClearRenderTargetView', target):
        return 'a target without guest bytes keeps old bytes'
    if not re.search(r'if \(placed\) \{\s*heap_pool_first_use\(e->res\);\s*for \(int f = 0; f < 6; f\+\+\) rt_cube_copy', clean):
        return 'a new cube keeps old bytes'
    init, stop = clean.find('    heap_pool_init();'), clean.find('    heap_pool_shutdown();')
    if init < 0 or 'CreateDevice' in clean[init:clean.index('CreateCommandQueue(', init)]:
        return 'the pool does not start after the device'
    if stop < 0 or not re.match(r'\s*heap_pool_shutdown\(\);\s*if \(s_d3d\.device\)', clean[stop:]):
        return 'the pool does not end before the device'
    return None


def check_wiring(backend):
    problem = wiring(backend)
    assert problem is None, problem
    for name, old, new in (
            ('no change of the owner of a texture', 'if (placed) heap_pool_first_use(t->res);', ''),
            ('no change of the owner of a target', 'if (placed) heap_pool_first_use(r->res);', ''),
            ('old bytes after a rejected fill', 'memset(mp, 0, (size_t)pitch * h);', ''),
            ('no change of the owner of a snapshot', 'if (placed) heap_pool_first_use(r->snap);', ''),
            ('no clear of an empty target', *BACKEND_MUTANTS['no clear of an empty target']),
            ('old bytes in a new cube', *BACKEND_MUTANTS['old bytes in a new cube']),
            ('no end of the pool', '    heap_pool_shutdown();\n', '')):
        assert wiring(once(backend, old, new, name)), f'wiring: the changed backend passes: {name}'
    print('PASS backend wiring and 7 changed copies')


def check_device(cc, out, adapter):
    libs = ['dxguid.lib', 'd3d12.lib', 'dxgi.lib', 'd3dcompiler.lib']
    pool = (VIDEO / 'rsx_d3d12_heap_pool.inc').read_text(encoding='utf-8')
    backend = (VIDEO / 'rsx_d3d12_backend.c').read_text(encoding='utf-8')
    public, count = re.subn(r'(?m)^(int|void) (rsx_d3d12_backend_\w+\([^;]*;)', r'static \1 \2',
                            (VIDEO / 'rsx_d3d12_backend.h').read_text(encoding='utf-8'))
    assert count == 4, 'review the entry points of the backend'

    def attempt(name, text):
        folder = out / ('pool-' + re.sub(r'\W+', '-', name)); folder.mkdir()
        (folder / 'rsx_d3d12_heap_pool.inc').write_text(text, encoding='utf-8')
        return run(build(cc, folder, FIXTURES / 'rsx_heap_pool_gpu.c', libs=libs), adapter)

    def attempt_backend(name, text, *args, **env):
        folder = out / ('backend-' + re.sub(r'\W+', '-', name)); folder.mkdir()
        (folder / 'backend-static.c').write_text(text, encoding='utf-8')
        (folder / 'rsx_d3d12_backend.h').write_text(public, encoding='utf-8')
        exe = build(cc, folder, FIXTURES / 'rsx_heap_pool_backend.c', libs=libs,
                    extra=[VIDEO / name for name in ('rsx_texture_layout.c', 'rsx_fp_decompiler.c', 'rsx_vp_decompiler.c')])
        return run(exe, adapter, *args, env={'RSX_HEAP_POOL': '1', 'RSX_TEXTURE_RETENTION': '1', **env})

    result = attempt('production', pool)
    assert result.returncode == 0 and 'PASS heap pool' in result.stdout, result.stdout + result.stderr
    print(result.stdout.strip())
    layer = 'no debug layer' not in result.stdout
    for name, (old, new) in POOL_MUTANTS.items():
        if name == 'a depth target' and not layer:
            print('SKIP a depth target: only the debug layer reports it')
            continue
        result = attempt(name, once(pool, old, new, name))
        assert result.returncode != 0, f'heap pool: the changed file passes: {name}\n{result.stdout}'
        print(f'PASS rejected: {name} ({last(result)})')
    result = attempt_backend('production', backend)
    assert result.returncode == 0 and 'PASS backend' in result.stdout, result.stdout + result.stderr
    print(result.stdout.strip())
    result = attempt_backend('RSX_RT_FILL_CLEAR=0', backend, 'uploads', RSX_RT_FILL_CLEAR='0')
    assert result.returncode == 0 and 'PASS backend' in result.stdout, result.stdout + result.stderr
    print('PASS RSX_RT_FILL_CLEAR=0: every target has an upload buffer')
    for name, (old, new) in BACKEND_MUTANTS.items():
        result = attempt_backend(name, once(backend, old, new, name))
        assert result.returncode != 0, f'backend: the changed file passes: {name}\n{result.stdout}'
        print(f'PASS rejected: {name} ({last(result)})')


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--hardware', action='store_true', help='Windows: use the graphics card instead of WARP')
    args = parser.parse_args()
    cc = compiler()
    with tempfile.TemporaryDirectory(prefix='heap-pool-') as name:
        out = Path(name)
        check_map(cc, out)
        check_wiring((VIDEO / 'rsx_d3d12_backend.c').read_text(encoding='utf-8'))
        if WINDOWS:
            check_device(cc, out, 'hardware' if args.hardware else 'warp')
        else:
            print('SKIP the device tests: they need Windows')
    print('PASS check_rsx_heap_pool')


if __name__ == '__main__':
    main()
