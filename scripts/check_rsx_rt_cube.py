"""Check RSX_RT_CUBE: the production parser and face stride, and the rules of the cube binding (#537).

RSX_RT_CUBE=1 binds a cube unit whose six faces are offscreen targets as a TextureCube view of a
six-slice copy instead of a Texture2D view of face 0. rt_cube_on and rt_cube_stride are compiled from
rsx_d3d12_backend.c and run. The rest is checked in the source: the pre-pass takes the cube path only
for a cube unit with RSX_CUBE_TEX on and binds a cube view; rt_cube_get needs all six faces at one size
and format; rt_cube_refresh copies only changed faces, never a colour target of the draw, and leaves
the cube in the pixel shader state; the draw loop refreshes before the sampled targets transition;
a new cube in a shared heap (RSX_HEAP_POOL=1) gets all six faces at once.
Mutants of each rule must be exposed."""
import os
import re
import subprocess
import tempfile
from pathlib import Path
from check_rsx_submit_draws import VIDEO, compile_c, function

FIXTURE = r'''#include <stdio.h>
#include <stdlib.h>
typedef unsigned int u32;
enum { DXGI_FORMAT_R32G32B32A32_FLOAT = 2, DXGI_FORMAT_R16G16B16A16_FLOAT = 10, DXGI_FORMAT_R8G8B8A8_UNORM = 28 };
typedef struct { u32 w, h, dxgi; } OffRT;
@ON@
@STRIDE@
int main(int argc, char** argv) {
    if (argc > 1 && argv[1][0] == 's') {
        static const u32 cases[][3] = {{32, 32, 28}, {32, 32, 10}, {16, 16, 2}, {5, 3, 28}, {1, 1, 28}};
        for (unsigned i = 0; i < sizeof cases / sizeof cases[0]; i++) {
            OffRT r = {cases[i][0], cases[i][1], cases[i][2]};
            printf("%u ", rt_cube_stride(&r));
        }
        printf("\n");
        return 0;
    }
    int first = rt_cube_on(), second = rt_cube_on();
    if (first != second) return 3;   /* read once */
    printf("cube=%d\n", first);
    return 0;
}
'''
STRIDES = '4096 8192 4096 128 128'


def rules(source):
    """The rules of the cube binding; returns the list of broken ones."""
    broken = []
    pre = 'if (rt >= 0 && rt_cube_on() && dr->tex[_u].cube && cube_en) {'
    bind = ('srv_write_ex(wslot, s_rt_cube[_c].res, (DXGI_FORMAT)s_rt_cube[_c].dxgi,\n'
            '                                     D3D12_DEFAULT_SHADER_4_COMPONENT_MAPPING, 1);')
    old = 'if (rt >= 0) {\n                    dr->tex_rt[_u] = rt;\n                    ID3D12Resource* _src = s_d3d.off_rt[rt].res;'
    if source.count(pre) != 1 or bind not in source or source.find(pre) > source.find(old) or source.find(bind) > source.find(old):
        broken.append('pre-pass: cube path only for a cube unit, before the 2D binding, with a cube view')
    get = function(source, 'static int rt_cube_get(u32 off, int rt0)')
    if ('for (int f = 1; f < 6; f++)' not in get or 'if (face[f] < 0) return -1;' not in get or
            'if (r->w != r0->w || r->h != r0->h || r->dxgi != r0->dxgi) return -1;' not in get):
        broken.append('rt_cube_get needs six resident faces of one size and format')
    if 'td.DepthOrArraySize = 6;' not in get:
        broken.append('the cube resource has six slices')
    refresh = function(source, 'static void rt_cube_refresh(int c, int cur_rt, const int cur_m[3])')
    if 'if (slot < 0 || slot == cur_rt || slot == cur_m[0] || slot == cur_m[1] || slot == cur_m[2]) continue;' not in refresh:
        broken.append('a colour target of the draw is not copied')
    if 'if (e->face_res[f] == r->res && e->gen[f] == r->gpu_generation) continue;' not in refresh:
        broken.append('only changed faces are copied')
    copy = function(source, 'static void rt_cube_copy(RtCube* e, int f, int slot)\n{')
    if 'dst.SubresourceIndex = (UINT)f;' not in copy or 'rt_cube_copy(e, f, slot);' not in refresh:
        broken.append('face n goes to slice n')
    if not re.search(r'if \(placed\) \{[^}]*for \(int f = 0; f < 6; f\+\+\) rt_cube_copy\(e, f, face\[f\]\);', get):
        broken.append('a new cube in shared memory gets all six faces')
    if not refresh.rstrip().endswith('rt_cube_state(e, D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE);\n}'.rstrip()):
        broken.append('the cube ends in the pixel shader state')
    call = 'if (_c >= 0) rt_cube_refresh(_c, cur_rt, cur_m);'
    psr = ('                for (int _u = 0; _u < 16; _u++) {\n                    int rt = dr->tex_rt[_u];\n'
           '                    if (rt >= 0 && rt != cur_rt &&')
    if source.count(call) != 1 or psr not in source or source.find(call) > source.find(psr):
        broken.append('the draw refreshes before the sampled targets transition')
    return broken


def main():
    path = VIDEO / 'rsx_d3d12_backend.c'
    source = path.read_text(encoding='utf-8').replace('\r\n', '\n')
    on = function(source, 'static int rt_cube_on(void)')
    stride = function(source, 'static u32 rt_cube_stride(const OffRT* r)')
    with tempfile.TemporaryDirectory(prefix='rt-cube-') as directory:
        out = Path(directory); unit = out / 'test.c'; exe = out / 'test.exe'
        unit.write_text(FIXTURE.replace('@ON@', on).replace('@STRIDE@', stride))
        compile_c(unit, exe, out)
        values = {None: 0, '1': 1, '0': 0, '': 0, '11': 0, ' 1': 0, '1 ': 0, 'yes': 0, '2': 0}
        for value, want in values.items():
            env = dict(os.environ)
            env.pop('RSX_RT_CUBE', None)
            if value is not None:
                env['RSX_RT_CUBE'] = value
            r = subprocess.run([str(exe)], capture_output=True, text=True, timeout=10, env=env)
            if r.returncode != 0 or r.stdout.strip() != f'cube={want}':
                raise RuntimeError(f'{value!r}: {r.returncode} {r.stdout} {r.stderr}')
        r = subprocess.run([str(exe), 's'], capture_output=True, text=True, timeout=10)
        if r.returncode != 0 or r.stdout.strip() != STRIDES:
            raise RuntimeError(f'strides: {r.stdout!r}, want {STRIDES!r}')
    broken = rules(source)
    if broken:
        raise RuntimeError('broken: ' + '; '.join(broken))
    src = source
    mutants = {
        'not only cube units': src.replace('rt_cube_on() && dr->tex[_u].cube && cube_en)', 'rt_cube_on() && cube_en)', 1),
        '2D view': src.replace('D3D12_DEFAULT_SHADER_4_COMPONENT_MAPPING, 1);\n                        continue;',
                               'D3D12_DEFAULT_SHADER_4_COMPONENT_MAPPING, 0);\n                        continue;', 1),
        'missing face accepted': src.replace('        if (face[f] < 0) return -1;\n', '', 1),
        'mixed faces accepted': src.replace('if (r->w != r0->w || r->h != r0->h || r->dxgi != r0->dxgi) return -1;', '(void)r;', 1),
        'colour target copied': src.replace('if (slot < 0 || slot == cur_rt || slot == cur_m[0] || slot == cur_m[1] || slot == cur_m[2]) continue;',
                                            'if (slot < 0) continue;', 1),
        'every face copied': src.replace('if (e->face_res[f] == r->res && e->gen[f] == r->gpu_generation) continue;', '', 1),
        'one slice': src.replace('dst.SubresourceIndex = (UINT)f;', 'dst.SubresourceIndex = 0;', 1),
        'old bytes in a new cube': src.replace('for (int f = 0; f < 6; f++) rt_cube_copy(e, f, face[f]);', '', 1),
        'no refresh': src.replace('if (_c >= 0) rt_cube_refresh(_c, cur_rt, cur_m);', 'if (_c >= 0) (void)_c;', 1),
    }
    for name, mutant in mutants.items():
        if mutant == src:
            raise RuntimeError(f'mutant {name!r} did not apply')
        if not rules(mutant):
            raise RuntimeError(f'mutant {name!r} was not exposed')
    print(f'PASS: RSX_RT_CUBE parses {len(values)} values (only "1" is on, read once); face strides {STRIDES}; '
          f'the cube binding rules hold; {len(mutants)} mutants exposed')


if __name__ == '__main__':
    main()
