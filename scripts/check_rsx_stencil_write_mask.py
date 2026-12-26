"""The guest stencil write mask (0x032C) reaches the D3D12 depth-stencil state.

Windows only. The check compiles the production code that carries the mask
with the fixture scripts/fixtures/rsx_stencil_write_mask.c.in and runs it:
  - vendor/ps3recomp/libs/video/rsx_commands.c: rsx_state_init (reset value
    0xFF) and the decode of NV4097_SET_STENCIL_MASK in the cold half of the
    method ladder (rsx_process_method_cold, the rest of rsx_process_method)
  - vendor/ps3recomp/libs/video/rsx_d3d12_backend.c: rsx_depth_stencil_key
    and the depth-stencil block of vp_get_fp_pso
The fixture runs the production rsx_state. It asserts the reset value, the
decode, the key bits, the key gate of the stencil test and StencilWriteMask of
the descriptor for each of the 256 masks.
Then the check builds the fixture again with one wrong line of the production
source at a time. Each wrong line is a mutant in a temporary copy of the
source text. The fixture must fail for each mutant.

Why this pattern fits: the mask is in inner blocks and static functions of
two large units that need the runtime. The fixture cannot link the units.
Text extraction puts the unchanged production text into one small unit, as
scripts/check_rsx_depth_contract.py does. The mutants show that the fixture
reads each production line of the contract, as scripts/check_sampler_pacing.py
does. A text comparison alone cannot show that the key and the descriptor
agree for each mask.

Compiler: --compiler, else MV_CLANG, else CC. Without a compiler on the
command line or in the environment, the check uses the clang-cl of Visual
Studio. Without a compiler the check prints SKIP and returns 0.
Exit code: 0 PASS, 1 FAIL or an error.
"""
import argparse
import os
import subprocess
import tempfile
from pathlib import Path

from check_rsx_depth_contract import VIDEO, function

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / 'scripts/fixtures/rsx_stencil_write_mask.c.in'
COMMANDS = VIDEO / 'rsx_commands.c'
BACKEND = VIDEO / 'rsx_d3d12_backend.c'

# The stencil methods stand in the cold half of the method ladder. The
# definition line is unique; the forward declaration of the function has no brace.
DECODE_FUNCTION = 'int rsx_process_method_cold(rsx_state* state, u32 method, u32 data)\n{'
DECODE_START = '    if (method == NV4097_SET_STENCIL_MASK) {\n'
DECODE_END = '    if (method == NV4097_SET_STENCIL_FUNC) {\n'
PSO_START = ('    pd.DepthStencilState.DepthEnable =\n'
             '        (ds_key & RSX_DSK_DEPTH_EN) ? TRUE : FALSE;\n')
PSO_END = '        pd.DepthStencilState.BackFace = *so;\n    }\n'

# (name, production file, correct text, wrong text)
MUTANTS = [
    ('pso-write-mask-hardcoded', BACKEND,
     'pd.DepthStencilState.StencilWriteMask =\n'
     '            (UINT8)~(UINT8)((ds_key & RSX_DSK_SWMASK_INV) >> 29);',
     'pd.DepthStencilState.StencilWriteMask = 0xFF;'),
    ('key-without-write-mask', BACKEND,
     '        k |= (u64)(~st->stencil_write_mask & 0xFFu) << 29;\n', '        ;\n'),
    ('key-write-mask-not-inverted', BACKEND,
     '~st->stencil_write_mask', 'st->stencil_write_mask'),
    ('key-write-mask-not-gated', BACKEND,
     '    if (st->stencil_test_enable)\n'
     '        k |= (u64)(~st->stencil_write_mask & 0xFFu) << 29;',
     '    k |= (u64)(~st->stencil_write_mask & 0xFFu) << 29;'),
    ('reset-write-mask-zero', COMMANDS,
     'state->stencil_write_mask = 0xFF;', 'state->stencil_write_mask = 0;'),
    ('decode-write-mask-hardcoded', COMMANDS,
     'state->stencil_write_mask = data & 0xFFu;',
     'state->stencil_write_mask = 0xFFu;'),
]


def block(source, start, end, inclusive):
    """The text of `source` between the only `start` and the only `end`.
    With `inclusive` the text ends after `end`, else before `end`."""
    assert source.count(start) == 1 and source.count(end) == 1, 'the anchors are not unique'
    first = source.index(start)
    last = source.index(end, first)
    return source[first:last + len(end) * inclusive]


def unit_source(commands, backend):
    """The fixture with the production blocks of the two sources."""
    keys = '\n'.join(line for line in backend.splitlines()
                     if line.startswith('#define RSX_DSK_'))
    blocks = {
        '@STATE_INIT@': function(commands, 'void rsx_state_init(rsx_state* state)'),
        '@DECODE@': block(function(commands, DECODE_FUNCTION), DECODE_START, DECODE_END, False),
        '@CMP_D3D@': function(backend, 'static D3D12_COMPARISON_FUNC rsx_cmp_d3d(u32 func)'),
        '@STENCIL_OP_D3D@': function(backend, 'static D3D12_STENCIL_OP rsx_stencil_op_d3d(u32 op)'),
        '@DEPTH_KEYS@': keys,
        '@DEPTH_STENCIL_KEY@': function(backend, 'static u64 rsx_depth_stencil_key(const rsx_state* st)'),
        '@PSO@': block(backend, PSO_START, PSO_END, True),
    }
    text = FIXTURE.read_text(encoding='utf-8')
    for name, body in blocks.items():
        text = text.replace(name, body)
    return text


def run_fixture(source, compiler, env, case):
    """Build `source` in `case` and run it. A build error stops the check."""
    unit, exe = case / 'stencil_write_mask.c', case / 'stencil_write_mask.exe'
    unit.write_text(source, encoding='utf-8')
    build = subprocess.run([compiler, '/nologo', '/D_CRT_SECURE_NO_WARNINGS',
                            '/I' + str(VIDEO), '/I' + str(ROOT / 'vendor/ps3recomp/include'),
                            str(unit), '/Fe' + str(exe), '/link', 'dxguid.lib'],
                           cwd=case, env=env, capture_output=True, text=True,
                           errors='replace', timeout=120)
    if build.returncode:
        raise SystemExit(f'FAIL stencil write mask: the build of case {case.name} fails\n'
                         f'{build.stdout}{build.stderr}')
    return subprocess.run([str(exe)], capture_output=True, text=True,
                          errors='replace', timeout=30)


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--compiler', help='clang-cl; default: MV_CLANG, CC, '
                        'or the clang-cl of Visual Studio')
    args = parser.parse_args()
    if os.name != 'nt':
        print('SKIP stencil write mask: the D3D12 backend is Windows only')
        return
    env = dict(os.environ)
    compiler = args.compiler or env.get('MV_CLANG') or env.get('CC')
    if not compiler:
        from project import build_environment
        try:
            env = build_environment()
        except SystemExit as missing:  # Visual Studio C++ or its LLVM is not installed
            print(f'SKIP stencil write mask: no compiler. {missing}')
            return
        compiler = env['MV_CLANG']

    sources = {source: source.read_text(encoding='utf-8') for source in (COMMANDS, BACKEND)}
    with tempfile.TemporaryDirectory(prefix='stencil-write-mask-') as directory:
        cases = Path(directory)
        (cases / 'actual').mkdir()
        result = run_fixture(unit_source(sources[COMMANDS], sources[BACKEND]),
                             compiler, env, cases / 'actual')
        if result.returncode:
            raise SystemExit(f'FAIL stencil write mask: the production tree fails\n'
                             f'{result.stdout}{result.stderr}')
        rejected = []
        for name, path, correct, wrong in MUTANTS:
            assert sources[path].count(correct) == 1, \
                f'{path.name}: the correct text of mutant {name} is in the source ' \
                f'{sources[path].count(correct)} times'
            texts = {**sources, path: sources[path].replace(correct, wrong)}
            case = cases / name
            case.mkdir()
            result = run_fixture(unit_source(texts[COMMANDS], texts[BACKEND]),
                                 compiler, env, case)
            if result.returncode == 0 or 'FAIL line' not in result.stderr:
                raise SystemExit(f'FAIL stencil write mask: mutant {name} is accepted\n'
                                 f'{result.stdout}{result.stderr}')
            rejected.append(name)
            print(f'REJECTED {name}: '
                  f'{next(line for line in result.stderr.splitlines() if line.startswith("FAIL line"))}')
    print('PASS stencil write mask: reset value, decode of 0x032C, PSO key and D3D12 '
          f'write mask; {len(rejected)} mutants rejected')


if __name__ == '__main__':
    main()
