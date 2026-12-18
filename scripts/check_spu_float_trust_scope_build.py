"""Check the build switch of SPU_FLOAT_TRUST_SCOPE without game inputs.

Checked: the root CMakeLists.txt defines SPU_FLOAT_TRUST_SCOPE=1 for its
directory only when PORT_SPU_FLOAT_TRUST_SCOPE is 1, before the first
include, subdirectory and target. At the default (0) and at 0 the root file
adds no definition, so no compile command changes. No other CMake source
names the macro. A model with the block of the root file holds three units
that include the real headers spu_float_simd.h and spu_helpers.h: a unit of
the executable (the lifted SPU units), a unit of an object library of an
included file of the root directory (the native sources) and a unit of a
library of a subdirectory (the runtime). For the default, 0 and 1 the model
reads the compile command of each unit and compiles the unit with that
command: none, none, then one definition of 1 in every unit. The two
headers hold always_inline functions: a program that mixes the two states
holds two definitions of one function.
scripts/project.py build takes --spu-float-trust-scope 0 or 1, passes
PORT_SPU_FLOAT_TRUST_SCOPE and records spu_float_trust_scope in the build
identity. The launch record holds the key. Five planted mutants fail."""
from pathlib import Path
from types import SimpleNamespace
import ast, json, os, re, shutil, subprocess, sys, time

ROOT = Path(__file__).resolve().parents[1]
VENDOR = ROOT / 'vendor/ps3recomp'
OPTION = 'option(PORT_SPU_FLOAT_TRUST_SCOPE "SPU float fast forms trust the mode of a float scope" OFF)\n'
DEFINITIONS = 'if(PORT_SPU_FLOAT_TRUST_SCOPE)\n    add_compile_definitions(SPU_FLOAT_TRUST_SCOPE=1)\nendif()\n'
COMMENT = '# SPU_FLOAT_TRUST_SCOPE selects'
SCOPES = ('include("${CMAKE_CURRENT_SOURCE_DIR}/', 'add_subdirectory(', 'add_executable(', 'target_compile_definitions(')
RECORD = "record['spu_float_trust_scope']=admitted['build_identity'].get('spu_float_trust_scope')\n"
INCLUDES = ('include', 'runtime', 'runtime/spu')
TAIL = ('\ninclude("${CMAKE_CURRENT_SOURCE_DIR}/world.cmake")\nadd_subdirectory(sdk)\n'
        'add_executable(model lifted_spu.c)\ntarget_link_libraries(model PRIVATE ps3recomp_runtime)\n')
UNITS = {'lifted_spu.c': '#include "spu_helpers.h"\nint lifted_spu(int x){return x;}\nint main(void){return 0;}\n',
         'native.c': '#include "spu_float_simd.h"\nint native(int x){return x;}\n',
         'sdk/runtime.c': '#include "spu_helpers.h"\nint runtime(int x){return x;}\n'}
MACRO = r'SPU_FLOAT_TRUST_SCOPE=(\d+)'
RUNTIME_ONLY = '\ntarget_compile_definitions(ps3recomp_runtime PRIVATE SPU_FLOAT_TRUST_SCOPE=1)\n'


def cmake_sources():
    """Every CMake source of the tree: the root file and each file below the other folders."""
    files = []
    for folder, dirs, names in os.walk(ROOT):
        dirs[:] = sorted(d for d in dirs if d not in {'.git', 'build', 'temp', 'game'} and not os.path.isjunction(Path(folder) / d))
        files += [Path(folder) / name for name in names if name == 'CMakeLists.txt' or name.endswith('.cmake')]
    return [(path, path.read_text(encoding='utf-8').replace('\r\n', '\n')) for path in sorted(files)]


def block_first(candidate, tail):
    return candidate + tail


def tail_first(candidate, tail):
    """The block after the targets of the model."""
    return tail + candidate


def runtime_only(candidate, tail):
    """The definition on the runtime target only."""
    return tail + RUNTIME_ONLY


def includers():
    """The source files of the tree that include one of the two headers."""
    pattern = re.compile(r'^#\s*include\s+"(?:spu_float_simd|spu_helpers)\.h"', re.M)
    found = []
    for folder, dirs, names in os.walk(ROOT):
        dirs[:] = sorted(d for d in dirs if d not in {'.git', 'build', 'temp', 'game'} and not os.path.isjunction(Path(folder) / d))
        found += [Path(folder) / name for name in names if name.endswith(('.c', '.h', '.cpp', '.hpp', '.inc'))
                  and pattern.search((Path(folder) / name).read_text(encoding='utf-8', errors='replace'))]
    return sorted(found)


def audit(text, sources):
    text = text.replace('\r\n', '\n')
    code = '\n'.join(line for line in text.split('\n') if not line.startswith('#'))
    assert text.count(OPTION) == 1, 'the option PORT_SPU_FLOAT_TRUST_SCOPE exists once and is off by default'
    assert text.count(DEFINITIONS) == 1, 'the option defines SPU_FLOAT_TRUST_SCOPE=1 only when it is on'
    assert 'SPU_FLOAT_TRUST_SCOPE=0' not in code, 'the default and 0 add no definition: a definition of 0 changes every compile command'
    assert text.index(OPTION) < min(text.index(key) for key in SCOPES), (
        'the root directory defines the value before its first include, subdirectory and target')
    assert code.count('SPU_FLOAT_TRUST_SCOPE=1') == 1, 'a second definition of SPU_FLOAT_TRUST_SCOPE=1'
    for path, other in sources:
        assert 'SPU_FLOAT_TRUST_SCOPE' not in other, 'a file beside the root file names the macro: ' + path.relative_to(ROOT).as_posix()


def main():
    env = os.environ.copy()
    if os.name == 'nt':
        from project import build_environment
        env = build_environment()
    cc = env.get('MV_CLANG') or shutil.which('clang') or shutil.which('cc')
    if not cc or not shutil.which('cmake', path=env.get('PATH')) or not shutil.which('ninja', path=env.get('PATH')):
        raise SystemExit('Requires CMake, Ninja and a C compiler')
    msvc = os.name == 'nt'
    head = 'cmake_minimum_required(VERSION 3.20)\nproject(trust_scope_model C)\ninclude_directories(' + ' '.join(
        '"' + (VENDOR / part).as_posix() + '"' for part in INCLUDES) + ')\n'
    includes = [('/I' if msvc else '-I') + str(VENDOR / part) for part in INCLUDES]
    out = ROOT / 'temp/checks' / f'spu-float-trust-scope-build-{time.time_ns()}'
    fixture = out / 'source'
    (fixture / 'sdk').mkdir(parents=True)
    for name, text in UNITS.items():
        (fixture / name).write_text(text, encoding='utf-8')
    (fixture / 'world.cmake').write_text('add_library(native_world OBJECT native.c)\n')
    (fixture / 'sdk/CMakeLists.txt').write_text('add_library(ps3recomp_runtime STATIC runtime.c)\n')
    sources = cmake_sources()
    text = dict((path, other) for path, other in sources if path == ROOT / 'CMakeLists.txt')[ROOT / 'CMakeLists.txt']
    block = text[text.index(COMMENT):text.index(DEFINITIONS) + len(DEFINITIONS)]
    report: dict = dict(game_inputs=False, mutants={}, models={}, includers=[p.relative_to(ROOT).as_posix() for p in includers()])
    assert report['includers'], 'the tree holds sources that include the two headers'

    def run(command, timeout=300):
        return subprocess.run(list(map(str, command)), env=env, capture_output=True, text=True, timeout=timeout)

    def model(candidate, value, label, layout=block_first):
        """Configure the model with one block, one layout and one cache value; each unit gets the value once, then compiles."""
        (fixture / 'CMakeLists.txt').write_text(head + layout(candidate, TAIL))
        build = out / ('build-' + label)
        command = ['cmake', '-S', fixture, '-B', build, '-G', 'Ninja', '-DCMAKE_BUILD_TYPE=Debug',
                   '-DCMAKE_EXPORT_COMPILE_COMMANDS=ON', f'-DCMAKE_C_COMPILER={cc}']
        if value is not None:
            command.append('-DPORT_SPU_FLOAT_TRUST_SCOPE=' + value)
        p = run(command)
        assert p.returncode == 0, 'configure failed:\n' + p.stdout + p.stderr
        rows = {Path(row['file']).relative_to(fixture).as_posix(): re.findall(MACRO, row['command']) for row in
                json.loads((build / 'compile_commands.json').read_text())}
        want = [value] if value == '1' else []
        assert rows == {name: want for name in UNITS}, f'every unit that includes the headers holds one definition {want}: {rows}'
        for name in UNITS:
            obj = build / (name.replace('/', '_') + '.obj')
            defines = [('/D' if msvc else '-D') + 'SPU_FLOAT_TRUST_SCOPE=' + v for v in want]
            command = ([cc, '/nologo', '/c', '/std:c17', '/D_CRT_SECURE_NO_WARNINGS', *includes, *defines, fixture / name, '/Fo' + str(obj)]
                       if msvc else [cc, '-std=gnu17', *includes, *defines, '-c', fixture / name, '-o', obj])
            p = run(command)
            assert p.returncode == 0, f'{name} does not compile with its definition {want}:\n' + p.stdout + p.stderr
        return rows

    def gate_audit(root_text, value, label, layout):
        audit(root_text, others)

    def gate_model(block_text, value, label, layout):
        model(block_text, value, 'mutant-' + label, layout)

    def rejected(label, root_text, block_text, value, layout):
        """The text rule on the root file and the model must each reject the mutant on their own."""
        caught: dict = {}
        for gate, argument in ((gate_audit, root_text), (gate_model, block_text)):
            try:
                gate(argument, value, label, layout)
            except AssertionError as exc:
                caught[gate.__name__] = str(exc).split('\n')[0]
        assert caught.keys() == {'gate_audit', 'gate_model'}, f'mutant {label} accepted by a gate: {sorted(caught)}'
        assert 'configure failed' not in caught['gate_model'], f'mutant {label}: the model must configure: {caught["gate_model"]}'
        report['mutants'][label] = caught
        print(f'PASS mutant {label} rejected by the text rule and by the model: {caught["gate_model"]}')

    others = [(path, other) for path, other in sources if path != ROOT / 'CMakeLists.txt']
    audit(text, others)
    print('PASS audit: the root file defines SPU_FLOAT_TRUST_SCOPE=1 only when the option is 1, before the first include, subdirectory and target')
    for value, label in ((None, 'default'), ('0', 'off'), ('1', 'on')):
        report['models'][label] = model(block, value, label)['lifted_spu.c']
    print(f'PASS model: {len(report["includers"])} sources of the tree include the headers; three units of three target kinds hold no definition at the default and at 0, and SPU_FLOAT_TRUST_SCOPE=1 at 1')
    swapped = DEFINITIONS.replace('TRUST_SCOPE=1', 'TRUST_SCOPE=0')
    zero_on = DEFINITIONS.replace('endif()\n', 'else()\n    add_compile_definitions(SPU_FLOAT_TRUST_SCOPE=0)\nendif()\n')
    option_on = OPTION.replace(' OFF)', ' ON)')
    without_block = text.replace(block, '', 1)
    # One row per mutant: the root file for the text rule, the block and the layout for the model.
    for label, root_text, block_text, value, layout in (
            ('values-swapped', text.replace(DEFINITIONS, swapped), block.replace(DEFINITIONS, swapped), '1', block_first),
            ('off-adds-zero', text.replace(DEFINITIONS, zero_on), block.replace(DEFINITIONS, zero_on), '0', block_first),
            ('default-on', text.replace(OPTION, option_on), block.replace(OPTION, option_on), None, block_first),
            ('definition-after-the-targets', without_block + block, block, '1', tail_first),
            ('definition-on-one-target-only', without_block + RUNTIME_ONLY, '', '1', runtime_only)):
        assert root_text != text and (block_text != block or layout is not block_first), label
        rejected(label, root_text, block_text, value, layout)

    # Execute only the actual statements of project.py; no configure, no build, no process.
    tree = ast.parse((ROOT / 'scripts/project.py').read_text(encoding='utf-8'))
    nodes: list[ast.stmt] = [n for n in ast.walk(tree) if isinstance(n, (ast.Expr, ast.Assign)) and 'spu_float_trust_scope' in ast.unparse(n)]
    assert len(nodes) == 2, 'project.py uses the option in the CMake command and in the build identity'
    for value in ('0', '1'):
        ns = dict(command=[], identity={}, args=SimpleNamespace(spu_float_trust_scope=value))
        exec(compile(ast.Module(body=nodes, type_ignores=[]), 'actual-option', 'exec'), ns)
        assert ns['command'] == ['-DPORT_SPU_FLOAT_TRUST_SCOPE=' + value], ns['command']
        assert ns['identity'] == {'spu_float_trust_scope': int(value)}, ns['identity']
    p = run([sys.executable, ROOT / 'scripts/project.py', 'build', '--spu-float-trust-scope', '2'])
    assert p.returncode == 2 and 'invalid choice' in p.stderr, p.stderr[-600:]
    p = run([sys.executable, ROOT / 'scripts/project.py', 'build', '--help'])
    assert p.returncode == 0 and '[--spu-float-trust-scope {0,1}]' in p.stdout, p.stdout[-600:]
    assert (ROOT / 'scripts/run.py').read_text(encoding='utf-8').replace('\r\n', '\n').count(RECORD) == 1, (
        'the launch record holds spu_float_trust_scope')
    print('PASS option: CMake command, build identity, refused value 2, default on the help page, launch record')
    (out / 'result.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print('PASS SPU_FLOAT_TRUST_SCOPE build switch: no definition at the default, one definition for every unit at 1, 5 mutants rejected:', out)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
