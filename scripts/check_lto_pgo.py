"""Compile and link a C and C++ fixture with the actual ThinLTO and PGO build options.

The fixture uses the real option block of CMakeLists.txt and the real helper
src/lto_pgo.cmake with clang-cl, lld-link and llvm-profdata. The build wrapper
scripts/project.py and the launcher scripts/run.py run from their source
against an authored worktree. Each mutant of these four sources must be
rejected. No game runs.

Run: python scripts/check_lto_pgo.py (psutil from requirements.txt).
Requires Windows with the Visual Studio LLVM tools, CMake and Ninja. Other
systems print SKIP and return 0.
"""
from contextlib import ExitStack, redirect_stderr, redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch

import runtime_profile as profile

ROOT = Path(__file__).resolve().parents[1]
CURATED = 'void authored(void) { if (getenv("SPU_PM_INTERP")) return; }\n'
OFF = dict(mode='off', directory=None, profile_sha256=None)
# A C runtime unit, a C++ runtime unit, a native game unit, a lifted-style unit
# with per-source options, and the entry point. Both targets cross the C and
# the C++ unit through one static library.
RUNTIME = {'runtime.c': 'int c_add(int a, int b) { return a + b; }\n',
           'runtime_unit.cpp': 'extern "C" int c_add(int, int);\nint runtime_scale(int x) { return c_add(x, 2) * 5; }\n'}
GAME = {'game_unit.cpp': 'extern "C" int c_add(int, int);\nint game_scale(int x) { return c_add(x, 3) * 7; }\n',
        'lifted_guest.c': 'typedef int (*handler)(int);\nstatic int guest_leaf(int x) { return x * 11; }\n'
                          'int guest_dispatch(int x) { static handler table[1] = {guest_leaf}; return table[0](x); }\n',
        'main.cpp': '#include <cstdio>\nint game_scale(int);\nint runtime_scale(int);\nextern "C" int guest_dispatch(int);\n'
                    'int main(int argc, char**) { std::printf("%d\\n", game_scale(argc) + runtime_scale(argc) + guest_dispatch(argc)); return 0; }\n'}
# game_scale(1) is 28, runtime_scale(1) is 15 and guest_dispatch(1) is 11.
OUTPUT = ['54']
BODY = '''
add_subdirectory(sdk)
add_executable(authored_game main.cpp game_unit.cpp lifted_guest.c)
target_link_libraries(authored_game PRIVATE ps3recomp_runtime)
# A lifted-style unit keeps its per-source options; they come after the target options.
set_source_files_properties(lifted_guest.c PROPERTIES COMPILE_OPTIONS "/w;/bigobj;/clang:-O2;/Ob2;/arch:AVX2")
include("${CMAKE_CURRENT_SOURCE_DIR}/lto_pgo.cmake")
motorstorm_configure_lto_pgo(authored_game ps3recomp_runtime "${PORT_LTO_JOBS}")
# The check's window into the link step: lld-link saves the ThinLTO index when ThinLTO ran.
target_link_options(authored_game PRIVATE /lldsavetemps)
'''


def digest(data):
    return hashlib.sha256(data).hexdigest()


def same_path(left, right):
    return os.path.normcase(os.path.normpath(left)) == os.path.normcase(os.path.normpath(right))


def load(source, name):
    """A module namespace for the real or a mutant source of one script. Its main() is not called."""
    module = ModuleType(name)
    module.__file__ = str(ROOT / 'scripts' / f'{name}.py')
    exec(compile(source, module.__file__, 'exec'), module.__dict__)
    return module


class Worktree:
    """An authored worktree for the build wrapper and the launcher: an inert
    executable, a capability source and a configuration. Native process
    creation is intercepted."""

    def __init__(self, base):
        self.root = base / 'worktree'
        (self.root / 'build/native').mkdir(parents=True)
        (self.root / 'build/native/native-world-binding.json').write_text('{"authored":true}')  # the default native options read it
        (self.root / 'src').mkdir()
        for name in ('renderer_optimization', 'runtime_optimization', 'native_game_optimization', 'lto_pgo'):
            (self.root / f'src/{name}.cmake').write_text('# authored helper identity\n')
        self.cfg = {k: self.root / k for k in ('elf', 'ffmpeg', 'userdata', 'disc', 'generated')}
        self.cfg['elf'].write_bytes(b'authored target identity; no original program')
        source = self.root / 'vendor/ps3recomp'
        (source / profile.CAPABILITY_SOURCE).parent.mkdir(parents=True)
        (source / profile.CAPABILITY_SOURCE).write_text(CURATED)
        self.exe = self.root / 'build/native/ms1_recomp.exe'
        self.reached = []  # one entry for each read of the configuration

    def build(self, module, options, records=None, replaced_profile=None):
        """Run the build wrapper main() of `module`. The configure boundary
        writes the configure-step records from the command, unless `records`
        authors one. `replaced_profile` is a profile directory whose merged
        profile the build step replaces. Return (commands, identity)."""
        binary = self.exe.parent
        commands = []

        def boundary(command, *args, **kwargs):
            # The wrapper passes paths as Path objects in the command.
            command = [str(item) for item in command]
            commands.append(command)
            authored = records or {}
            if command[1] == '-S':
                (binary / 'renderer-optimization.json').write_text('{"enabled":false}')
                (binary / 'runtime-optimization.json').write_text('{"enabled":false}')
                (binary / 'native-game-optimization.json').write_text(authored.get('native-game-optimization.json',
                    '{"enabled":%s}' % ('true' if '-DPORT_OPTIMIZE_NATIVE_GAME=ON' in command else 'false')))
                (binary / 'crt.json').write_text(authored.get('crt.json',
                    '{"release":%s}' % ('true' if '-DPORT_RELEASE_CRT=ON' in command else 'false')))
                # The helper applies the mode and the directory of the command; the use mode hashes the profile.
                mode = next((item.partition('=')[2] for item in command if item.startswith('-DPORT_PGO_MODE=')), 'off')
                directory = next((item.partition('=')[2] for item in command if item.startswith('-DPORT_PGO_DIR=')), '')
                sha = digest((Path(directory) / 'default.profdata').read_bytes()) if mode == 'use' else None
                (binary / 'lto-pgo.json').write_text(authored.get('lto-pgo.json', json.dumps(
                    dict(lto='-DPORT_LTO=ON' in command, pgo=dict(mode=mode, directory=directory or None, profile_sha256=sha)))))
            if command[1] == '--build':
                self.exe.write_bytes(b'authored inert build output; never executed')
                if replaced_profile:
                    (Path(replaced_profile) / 'default.profdata').write_bytes(b'authored profile replaced during the build')

        def configuration():
            self.reached.append(True)
            return self.cfg

        # The authored trees are lifts of this checkout: stamp them so the lift gate (#424) passes.
        import lift_manifest
        for stage in ('ppu', 'spu'):
            (self.cfg['generated'] / stage).mkdir(parents=True, exist_ok=True)
            lift_manifest.write(self.cfg['generated'] / stage, lift_manifest.manifest(stage))
        with ExitStack() as stack:
            for name, value in (('ROOT', self.root), ('config', configuration),
                                ('build_environment', lambda: {}), ('logged_run', boundary)):
                stack.enter_context(patch.object(module, name, value))
            stack.enter_context(patch.object(module.subprocess, 'run'))  # the taskkill before a relink
            stack.enter_context(patch.object(sys, 'argv', ['project.py', 'build', '--jobs', '3', *options]))
            stack.enter_context(redirect_stdout(io.StringIO()))
            module.main()
        return commands, json.loads((binary / 'build_identity.json').read_text())

    def launch(self, module, inherited=None):
        """Run the launcher main() of `module` against the authored executable.
        `inherited` replaces the diagnostic variables of the host that this
        check names. Return (child environment, launch record)."""
        calls = []
        child = SimpleNamespace(pid=2147483647, returncode=0, poll=lambda: 0, terminate=Mock(), wait=Mock())

        def boundary(*args, **kwargs):
            calls.append((args, kwargs))
            return child

        with ExitStack() as stack:
            for obj, name, value in ((module, 'ROOT', self.root), (module, 'config', lambda: self.cfg),
                                     (module.psutil, 'process_iter', lambda *a: []),
                                     (module.psutil, 'disk_usage', lambda *a: SimpleNamespace(free=32 * 1024**3)),
                                     (module.psutil, 'Process', lambda *a: SimpleNamespace(create_time=lambda: 123.5)),
                                     (module.subprocess, 'Popen', boundary),
                                     (module.subprocess, 'STARTUPINFO', lambda: SimpleNamespace(dwFlags=0)),
                                     (module.subprocess, 'STARTF_USESHOWWINDOW', 1),
                                     (module.subprocess, 'CREATE_NO_WINDOW', 0)):
                stack.enter_context(patch.object(obj, name, value, create=True))
            stack.enter_context(patch('prune_runs.automatic'))
            stack.enter_context(patch('prune_latest_runs.automatic'))
            stack.enter_context(patch.object(sys, 'argv', ['run.py', '--seconds', '1']))
            stack.enter_context(patch.dict(os.environ))
            for key in ('LLVM_PROFILE_FILE', 'SPU_PM_INTERP', 'SPU_WP'):
                os.environ.pop(key, None)
            os.environ.update(inherited or {})
            stack.enter_context(redirect_stdout(io.StringIO()))
            module.main()
        assert len(calls) == 1, 'The launcher created no single owned process'
        records = list((self.root / 'temp/runs').glob('*/launch.json'))
        return calls[0][1]['env'], json.loads(max(records, key=lambda p: p.stat().st_mtime_ns).read_text())


def main():
    if os.name != 'nt':
        print('SKIP ThinLTO and PGO build options: requires Windows with the clang-cl, lld-link and llvm-profdata of Visual Studio LLVM.')
        return
    from project import build_environment
    env = build_environment()
    cc = env.get('MV_CLANG', '')
    tools = [cc, str(Path(cc).with_name('lld-link.exe')), str(Path(cc).with_name('llvm-profdata.exe'))]
    if (not all(Path(tool).is_file() for tool in tools)
            or not shutil.which('cmake', path=env.get('PATH')) or not shutil.which('ninja', path=env.get('PATH'))):
        raise SystemExit('Requires CMake, Ninja and the clang-cl, lld-link and llvm-profdata of Visual Studio LLVM')
    profdata = Path(tools[2])
    out = ROOT / 'temp/checks' / f'lto-pgo-{time.time_ns()}'
    out.mkdir(parents=True)
    fixture = out / 'source'
    (fixture / 'sdk').mkdir(parents=True)
    (fixture / 'sdk/CMakeLists.txt').write_text('add_library(ps3recomp_runtime STATIC runtime.c runtime_unit.cpp)\n')
    for directory, sources in ((fixture / 'sdk', RUNTIME), (fixture, GAME)):
        for name, text in sources.items():
            (directory / name).write_text(text)
    profile_dir = out / 'profiles'
    empty_dir = out / 'empty'
    empty_dir.mkdir()
    cmake_text = (ROOT / 'CMakeLists.txt').read_text()
    # The real option block and the real helper, wrapper and launcher sources.
    options_text = cmake_text[cmake_text.index('# ThinLTO and profile-guided optimization'):cmake_text.index('# PPU fast memory step 3')]
    helper_text = (ROOT / 'src/lto_pgo.cmake').read_text()
    project_text = (ROOT / 'scripts/project.py').read_text()
    run_text = (ROOT / 'scripts/run.py').read_text()
    report: dict = dict(qualification='Authored compile, link and run fixture with the actual options; not guest-numeric or performance proof.',
                  commands=[], results=[], sources={str(p.relative_to(ROOT)): digest(p.read_bytes()) for p in
                                                    (ROOT / 'CMakeLists.txt', ROOT / 'src/lto_pgo.cmake', ROOT / 'scripts/project.py', ROOT / 'scripts/run.py')})

    def run(cmd, success=True):
        p = subprocess.run(list(map(str, cmd)), env=env, capture_output=True, text=True, timeout=600)
        report['commands'].append(list(map(str, cmd)))
        report['results'].append(dict(returncode=p.returncode, stdout=p.stdout, stderr=p.stderr))
        (out / 'result.json').write_text(json.dumps(report, indent=2))
        if success and p.returncode:
            raise AssertionError(f'Command failed; see {out}/result.json')
        return p

    def configure(name, helper=None, options=None, flags=(), crt=None, success=True):
        """Configure the fixture with a helper and an option block (the real
        ones by default). Return (process, build directory)."""
        (fixture / 'lto_pgo.cmake').write_text(helper_text if helper is None else helper)
        (fixture / 'CMakeLists.txt').write_text('cmake_minimum_required(VERSION 3.20)\nproject(authored_lto_pgo C CXX)\n'
                                               + (options_text if options is None else options) + BODY)
        build = out / name
        command = ['cmake', '-S', fixture, '-B', build, '-G', 'Ninja', '-DCMAKE_BUILD_TYPE=Debug',
                   '-DCMAKE_EXPORT_COMPILE_COMMANDS=ON', f'-DCMAKE_C_COMPILER={cc}', f'-DCMAKE_CXX_COMPILER={cc}', *flags]
        if crt:
            command.append('-DCMAKE_MSVC_RUNTIME_LIBRARY=' + crt)
        return run(command, success), build

    def commands(build):
        rows = json.loads((build / 'compile_commands.json').read_text())
        return {Path(row['file']).resolve().relative_to(fixture.resolve()).as_posix(): row['command'] for row in rows}

    def ninja(build):
        return (build / 'build.ninja').read_text()

    def link(build):
        """The Ninja link statement of the executable with all its variables."""
        match = re.search(r'^build authored_game\.exe:.*\n(?:  .*\n)+', ninja(build), re.M)
        assert match, 'No link statement'
        return match.group(0)

    def objects(build):
        """The object files of the C and C++ compile statements."""
        return [build / path for path in re.findall(r'^build (\S+\.(?:obj|o)): C(?:XX)?_COMPILER', ninja(build), re.M)]

    def bitcode(path):
        return path.read_bytes()[:4] == b'BC\xc0\xde'

    def thinlto_ran(build):
        """Every object is bitcode and the link step wrote the ThinLTO index."""
        compiled = objects(build)
        return len(compiled) == len(RUNTIME) + len(GAME) and all(bitcode(p) for p in compiled) and (build / 'authored_game.exe.index.bc').is_file()

    MODE = dict(lto=['-DPORT_LTO=ON', '-DPORT_LTO_JOBS=3'],
                generate=['-DPORT_PGO_MODE=generate', f'-DPORT_PGO_DIR={profile_dir}'],
                use=['-DPORT_PGO_MODE=use', f'-DPORT_PGO_DIR={profile_dir}'])
    COMPILE = dict(lto='/clang:-flto=thin',
                  generate=('/clang:-fprofile-instr-generate', '/DMOTORSTORM_PGO_GENERATE=1'))
    baselines = {}

    def verify(lto, mode, build, plain):
        """Static checks of one configured fixture against the plain fixture
        built with the same CRT: record, compile commands and link statement."""
        baseline = baselines.setdefault(plain, commands(plain))
        record = json.loads((build / 'lto-pgo.json').read_text())
        assert record['lto'] is lto, ('Wrong lto record', record)
        pgo = record['pgo']
        assert pgo['mode'] == mode, ('Wrong pgo mode', record)
        added = [COMPILE['lto']] if lto else []
        if mode == 'off':
            assert pgo == OFF, ('The off mode carries a directory or a digest', record)
        else:
            assert same_path(pgo['directory'], profile_dir), ('Wrong pgo directory', record)
            assert pgo['profile_sha256'] == (digest((profile_dir / 'default.profdata').read_bytes()) if mode == 'use' else None), record
            added.extend(COMPILE['generate'] if mode == 'generate' else [f"/clang:-fprofile-instr-use={pgo['directory']}/default.profdata"])
        actual = commands(build)
        assert set(actual) == {'sdk/' + name for name in RUNTIME} | set(GAME), sorted(actual)
        for name, cmd in actual.items():
            # Every unit of both targets: exactly the requested flags are added.
            rest = cmd
            for flag in added:
                assert f' {flag} ' in cmd, ('Missing compile flag', flag, name, cmd)
                rest = rest.replace(f' {flag} ', ' ', 1)
            assert rest == baseline[name], ('More than the requested flags changed', name, cmd, baseline[name])
        block = link(build)
        assert ('/opt:lldltojobs=3' in block) is lto, ('Link statement and the ThinLTO job bound', block)
        assert ('clang_rt.profile-x86_64.lib' in block) is (mode == 'generate'), ('Link statement and the profile runtime', block)
        stripped = re.sub(r' -LIBPATH:\S*[\\/]lib[\\/]windows(?=\s|$)', '', block, count=1)
        assert stripped != block or mode != 'generate', ('The profile runtime is not linked by its path', block)
        stripped = stripped.replace(' /opt:lldltojobs=3', '').replace(' clang_rt.profile-x86_64.lib', '')
        # CMake writes one space between two libraries and no LINK_PATH line
        # for a link without a search path.
        lines = lambda text: [' '.join(line.split()) for line in text.splitlines() if line.split() != ['LINK_PATH', '=']]
        assert lines(stripped) == lines(link(plain)), ('More than the requested link options changed', block, link(plain))

    def execute(build, profile_file=None):
        """Build the fixture and run the executable once. The child has no
        LLVM_PROFILE_FILE unless `profile_file` is authored. Return the result."""
        run(['cmake', '--build', build, '--parallel', '2'])
        scratch = build / 'run'
        scratch.mkdir(exist_ok=True)
        child_env = {key: value for key, value in env.items() if key != 'LLVM_PROFILE_FILE'}
        if profile_file:
            child_env['LLVM_PROFILE_FILE'] = profile_file
        child = subprocess.Popen([str(build / 'authored_game.exe')], cwd=str(scratch), env=child_env,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        stdout, stderr = child.communicate(timeout=60)
        result = SimpleNamespace(pid=child.pid, code=child.returncode, stdout=stdout, stderr=stderr, scratch=scratch)
        report['results'].append(dict(returncode=child.returncode, stdout=stdout, stderr=stderr, executable=str(build / 'authored_game.exe')))
        (out / 'result.json').write_text(json.dumps(report, indent=2))
        return result

    def ran(result):
        assert result.code == 0 and result.stdout.split() == OUTPUT, ('The executable did not run', result)

    rejected, checks = [], 0
    # 1. The defaults: both options off. The executable runs and writes no profile.
    _, plain = configure('plain')
    baselines[plain] = commands(plain)
    verify(False, 'off', plain, plain)
    result = execute(plain)
    ran(result)
    assert not thinlto_ran(plain) and not list(result.scratch.glob('*.profraw')) and not list(profile_dir.glob('*.profraw'))
    checks += 1
    # 2. ThinLTO: every unit of both targets is bitcode, the link step runs ThinLTO, and the executable runs.
    _, build = configure('lto', flags=MODE['lto'])
    verify(True, 'off', build, plain)
    result = execute(build)
    ran(result)
    assert thinlto_ran(build), 'The compile flags or the link step did not apply ThinLTO'
    checks += 1
    # 3. PGO generate, with the Debug CRT and with the release CRT: each run writes one raw profile for its process id.
    _, plain_release = configure('plain-release-crt', crt='MultiThreadedDLL')
    baselines[plain_release] = commands(plain_release)
    for label, crt, reference in (('generate', None, plain), ('generate-release-crt', 'MultiThreadedDLL', plain_release)):
        _, build = configure(label, flags=MODE['generate'], crt=crt)
        verify(False, 'generate', build, reference)
        result = execute(build, str(profile_dir / '%p.profraw'))
        ran(result)
        assert (profile_dir / f"{result.pid}.profraw").stat().st_size > 0, 'No raw profile for the process id'
        assert not list(result.scratch.glob('*.profraw')) and not thinlto_ran(build)
    raw = sorted(profile_dir.glob('*.profraw'))
    assert len(raw) == 2, raw
    checks += 1
    # 4. The merge, then the use build: the compile commands carry the profile and the record its SHA-256.
    run([profdata, 'merge', '-o', profile_dir / 'default.profdata', *raw])
    def counted(merged, wanted):
        """Assert that the merged profile holds the function counts of
        `wanted`. A static function keeps its file name in the profile."""
        shown = run([profdata, 'show', '--counts', '--all-functions', merged]).stdout
        counts = {name: int(value) for name, value in re.findall(r'^  (.+):\n(?:    .*\n)*?    Function count: (\d+)$', shown, re.M)}
        assert {name: counts.get(name) for name in wanted} == wanted, shown

    # Each run calls c_add twice and each guest function once. The merged
    # counts are the sum of the two generate runs.
    counted(profile_dir / 'default.profdata', dict(c_add=4, **{'lifted_guest.c:guest_leaf': 2}, guest_dispatch=2))
    _, build = configure('use', flags=MODE['use'])
    verify(False, 'use', build, plain)
    result = execute(build)
    ran(result)
    assert not list(result.scratch.glob('*.profraw')) and not thinlto_ran(build), 'The use build still writes a profile or compiles bitcode'
    checks += 1
    # 5. ThinLTO with each PGO mode.
    _, build = configure('lto-use', flags=MODE['lto'] + MODE['use'])
    verify(True, 'use', build, plain)
    result = execute(build)
    ran(result)
    assert thinlto_ran(build) and not list(result.scratch.glob('*.profraw'))
    _, build = configure('lto-generate', flags=MODE['lto'] + MODE['generate'])
    verify(True, 'generate', build, plain)
    # The generate run of the ThinLTO build writes one raw profile that holds the same counts.
    lto_raw = out / 'profiles-lto'
    result = execute(build, str(lto_raw / '%p.profraw'))
    ran(result)
    assert thinlto_ran(build) and not list(result.scratch.glob('*.profraw'))
    raw = lto_raw / f"{result.pid}.profraw"
    assert raw.stat().st_size > 0 and [p.name for p in lto_raw.glob('*.profraw')] == [raw.name], 'No single raw profile for the process id'
    run([profdata, 'merge', '-o', lto_raw / 'default.profdata', raw])
    counted(lto_raw / 'default.profdata', dict(c_add=2, **{'lifted_guest.c:guest_leaf': 1}, guest_dispatch=1))
    checks += 1
    # 6. One build directory switches modes in the order of the wrapper: generate, use, off.
    #    The wrapper passes the complete option set each time, also an empty -DPORT_PGO_DIR=,
    #    so no earlier selection stays in the cache. The last build is the plain build and
    #    writes no profile.
    wrapper_form = dict(generate=['-DPORT_LTO=ON', '-DPORT_LTO_JOBS=3', '-DPORT_PGO_MODE=generate', f'-DPORT_PGO_DIR={profile_dir}'],
                        use=['-DPORT_LTO=ON', '-DPORT_LTO_JOBS=3', '-DPORT_PGO_MODE=use', f'-DPORT_PGO_DIR={profile_dir}'],
                        off=['-DPORT_LTO=OFF', '-DPORT_LTO_JOBS=3', '-DPORT_PGO_MODE=off', '-DPORT_PGO_DIR='])
    for mode in ('generate', 'use', 'off'):
        _, switched = configure('switched', flags=wrapper_form[mode])
        verify(mode != 'off', mode, switched, plain)
    result = execute(switched)
    ran(result)
    assert not any(bitcode(p) for p in objects(switched)) and not list(result.scratch.glob('*.profraw'))
    checks += 1

    # 7. The real helper and option block refuse invalid selections, and each mutant of them fails
    #    the same checks. A fresh build directory and explicit options each time: the cache of an
    #    earlier configure must not answer for the source under test.
    def selection(lto, mode):
        """The wrapper form of the options for one mode."""
        return [f'-DPORT_LTO={"ON" if lto else "OFF"}', '-DPORT_LTO_JOBS=3', f'-DPORT_PGO_MODE={mode}'] + (
            [f'-DPORT_PGO_DIR={profile_dir}'] if mode != 'off' else [])

    def must_fail(flags, message):
        def check(helper, options):
            process, _ = configure(f'refused-{time.time_ns()}', helper=helper, options=options, flags=flags, success=False)
            assert process.returncode != 0 and message in process.stdout + process.stderr, ('Configuration accepted', flags)
        return check

    def static(lto, mode, omit=()):
        """Every option is explicit, except the names in `omit`: the option block default supplies them."""
        flags = [flag for flag in selection(lto, mode) if not flag.startswith(omit)]

        def check(helper, options):
            _, build = configure(f'mutant-{time.time_ns()}', helper=helper, options=options, flags=flags)
            verify(lto, mode, build, plain)
        return check

    off = ['-DPORT_LTO=OFF', '-DPORT_LTO_JOBS=3']
    use_without_profile = off + ['-DPORT_PGO_MODE=use', f'-DPORT_PGO_DIR={empty_dir}']
    unknown_mode = off + ['-DPORT_PGO_MODE=both', f'-DPORT_PGO_DIR={profile_dir}']
    profile_guard = ('            if(NOT EXISTS "${profile}")\n'
                     '                message(FATAL_ERROR "PORT_PGO_MODE use requires ${profile}. Merge the raw profiles of a generate run: llvm-profdata merge -o <dir>/default.profdata <dir>/*.profraw")\n'
                     '            endif()\n')
    helper_mutants: dict = {
        'lto-compile-flag-missing': (helper_text.replace('set(compile_options /clang:-flto=thin)', 'set(compile_options "")'), static(True, 'off')),
        'lto-link-flag-missing': (helper_text.replace('            list(APPEND link_options "/opt:lldltojobs=${jobs}")\n', ''), static(True, 'off')),
        'lto-runtime-target-skipped': (helper_text.replace('foreach(target IN ITEMS "${game_target}" "${runtime_target}")', 'foreach(target IN ITEMS "${game_target}")'), static(True, 'off')),
        'pgo-generate-compile-flag-missing': (helper_text.replace('            list(APPEND compile_options /clang:-fprofile-instr-generate /DMOTORSTORM_PGO_GENERATE=1)\n', ''), static(False, 'generate')),
        'pgo-generate-macro-missing': (helper_text.replace(' /DMOTORSTORM_PGO_GENERATE=1)', ')'), static(False, 'generate')),
        'pgo-generate-link-runtime-missing': (helper_text.replace('            set(link_libraries clang_rt.profile-x86_64)\n', ''), static(False, 'generate')),
        'pgo-use-compile-flag-missing': (helper_text.replace('            list(APPEND compile_options "/clang:-fprofile-instr-use=${profile}")\n', ''), static(False, 'use')),
        'pgo-use-without-profile-accepted': (helper_text.replace(profile_guard, ''), must_fail(use_without_profile, 'PORT_PGO_MODE use requires')),
        'pgo-mode-unvalidated': (helper_text.replace('        elseif(NOT PORT_PGO_MODE STREQUAL "off")\n            message(FATAL_ERROR "PORT_PGO_MODE is off, generate or use, not ${PORT_PGO_MODE}")\n', ''), must_fail(unknown_mode, 'PORT_PGO_MODE is off, generate or use')),
        'lto-jobs-unvalidated': (helper_text.replace('            if(NOT jobs MATCHES "^[1-9][0-9]*$")\n                message(FATAL_ERROR "PORT_LTO_JOBS is a number above 0, not \'${jobs}\'")\n            endif()\n', ''),
                                 must_fail(['-DPORT_LTO=ON', '-DPORT_LTO_JOBS=0'], 'PORT_LTO_JOBS is a number above 0')),
    }
    option_mutants = {
        'lto-default-on': (options_text.replace('library as ThinLTO bitcode" OFF)', 'library as ThinLTO bitcode" ON)'), static(False, 'off', omit=('-DPORT_LTO',))),
        'generate-default-mode': (options_text.replace('set(PORT_PGO_MODE "off" CACHE STRING', 'set(PORT_PGO_MODE "generate" CACHE STRING'), static(False, 'off', omit=('-DPORT_PGO_MODE',))),
    }
    for label, (mutant, check) in helper_mutants.items():
        assert mutant != helper_text, label
        try:
            check(mutant, options_text)
        except Exception:  # any failure rejects a mutant; the real source passed the same checks above
            pass
        else:
            raise AssertionError('Accepted helper mutant ' + label)
        rejected.append(label)
        checks += 1
    for label, (mutant, check) in option_mutants.items():
        assert mutant != options_text, label
        try:
            check(helper_text, mutant)
        except Exception:
            pass
        else:
            raise AssertionError('Accepted option block mutant ' + label)
        rejected.append(label)
        checks += 1
    for label, flags, message in (('use-without-profile', use_without_profile, 'PORT_PGO_MODE use requires'),
                                  ('generate-without-directory', off + ['-DPORT_PGO_MODE=generate'], 'requires PORT_PGO_DIR'),
                                  ('unknown-mode', unknown_mode, 'PORT_PGO_MODE is off, generate or use'),
                                  ('lto-without-jobs', ['-DPORT_LTO=ON', '-DPORT_LTO_JOBS=none'], 'PORT_LTO_JOBS is a number above 0')):
        must_fail(flags, message)(helper_text, options_text)
        checks += 1

    # 8. The build wrapper and the launcher from their source, then each mutant of them.
    worktree = Worktree(out)
    generate_dir = worktree.root / 'generate'
    use_dir = worktree.root / 'use'
    profile_bytes = b'authored profile identity'

    def valid(module, options, **kwargs):
        """A build the wrapper must accept."""
        try:
            return worktree.build(module, options, **kwargs)
        except SystemExit as error:
            raise AssertionError(f'The build wrapper refused a valid build: {error}') from error

    def wrapper_policy(source):
        """The options, the identity and the guards of the build wrapper `source`."""
        module = load(source, 'project')
        shutil.rmtree(generate_dir, ignore_errors=True)
        shutil.rmtree(use_dir, ignore_errors=True)
        cases, identity = valid(module, [])
        assert identity['lto'] is False and identity['pgo'] == OFF, identity['pgo']
        assert identity['lto_pgo_helper_sha256'] == digest((worktree.root / 'src/lto_pgo.cmake').read_bytes())
        assert all(option in cases[0] for option in ('-DPORT_LTO=OFF', '-DPORT_LTO_JOBS=3', '-DPORT_PGO_MODE=off', '-DPORT_PGO_DIR=')), cases[0]
        cases, identity = valid(module, ['--lto'])
        assert identity['lto'] is True and identity['pgo'] == OFF, identity
        assert '-DPORT_LTO=ON' in cases[0] and '-DPORT_LTO_JOBS=3' in cases[0], cases[0]
        cases, identity = valid(module, ['--pgo-generate', str(generate_dir)])
        assert generate_dir.is_dir(), 'The raw profile directory of the generate build does not exist'
        assert identity['lto'] is False and identity['pgo'] == dict(mode='generate', directory=str(generate_dir.resolve()), profile_sha256=None), identity
        assert '-DPORT_PGO_MODE=generate' in cases[0] and f'-DPORT_PGO_DIR={generate_dir.resolve()}' in cases[0], cases[0]
        use_dir.mkdir()
        (use_dir / 'default.profdata').write_bytes(profile_bytes)
        cases, identity = valid(module, ['--pgo-use', str(use_dir)])
        assert identity['lto'] is False and identity['pgo'] == dict(mode='use', directory=str(use_dir.resolve()), profile_sha256=digest(profile_bytes)), identity
        cases, identity = valid(module, ['--lto', '--pgo-use', str(use_dir)])
        assert identity['lto'] is True and identity['pgo']['mode'] == 'use', identity
        # A record that disagrees with the request, and a profile that changes during the build.
        for options, lie in ((['--lto'], dict(lto=False, pgo=OFF)),
                             (['--pgo-use', str(use_dir)], dict(lto=False, pgo=dict(mode='generate', directory=str(use_dir), profile_sha256=None)))):
            try:
                worktree.build(module, options, records={'lto-pgo.json': json.dumps(lie)})
            except SystemExit as error:
                assert 'did not match the requested mode' in str(error), error
            else:
                raise AssertionError('Accepted a record that disagrees with the request')
        try:
            worktree.build(module, ['--pgo-use', str(use_dir)], replaced_profile=use_dir)
        except SystemExit as error:
            assert 'PGO profile changed during the build' in str(error), error
        else:
            raise AssertionError('Accepted a profile replaced during the build')
        # The guards stop the build before the configuration: exit code 2 and the reason on stderr.
        for options, message in ((['--pgo-generate', str(generate_dir), '--pgo-use', str(use_dir)], '--pgo-generate and --pgo-use exclude each other'),
                                 (['--pgo-use', str(worktree.root / 'missing')], '--pgo-use requires <dir>/default.profdata')):
            worktree.reached.clear()
            errors = io.StringIO()
            code = None
            try:
                with redirect_stderr(errors):
                    worktree.build(module, options)
            except SystemExit as error:
                code = error.code
            except OSError:
                pass  # Without its guard the build reads the profile that does not exist.
            assert code == 2 and message in errors.getvalue() and not worktree.reached, ('Missing or late guard: ' + message, code, errors.getvalue())

    def launcher_policy(source):
        """The LLVM_PROFILE_FILE policy of the launcher `source` over the identities of the three modes."""
        module = load(source, 'run')
        wrapper = load(project_text, 'project')
        inherited = {'LLVM_PROFILE_FILE': str(out / 'inherited.profraw'), 'SPU_PM_INTERP': '1'}
        shutil.rmtree(generate_dir, ignore_errors=True)
        shutil.rmtree(use_dir, ignore_errors=True)
        worktree.build(wrapper, [])
        for host in (None, inherited):
            env, record = worktree.launch(module, host)
            assert 'LLVM_PROFILE_FILE' not in env and 'LLVM_PROFILE_FILE' not in record['environment'], env.get('LLVM_PROFILE_FILE')
        worktree.build(wrapper, ['--pgo-generate', str(generate_dir)])
        env, record = worktree.launch(module, inherited)
        expected = str(Path(record['build_identity']['pgo']['directory']) / '%p.profraw')
        assert env.get('LLVM_PROFILE_FILE') == expected, env.get('LLVM_PROFILE_FILE')
        assert record['environment'].get('LLVM_PROFILE_FILE') == expected, record['environment'].get('LLVM_PROFILE_FILE')
        use_dir.mkdir()
        (use_dir / 'default.profdata').write_bytes(profile_bytes)
        worktree.build(wrapper, ['--pgo-use', str(use_dir)])
        env, record = worktree.launch(module, inherited)
        assert 'LLVM_PROFILE_FILE' not in env and 'LLVM_PROFILE_FILE' not in record['environment'], env.get('LLVM_PROFILE_FILE')

    wrapper_mutants = {
        'generate-and-use-together-accepted': project_text.replace(
            "    if args.cmd=='build' and args.pgo_generate and args.pgo_use:\n        ap.error('--pgo-generate and --pgo-use exclude each other')\n", ''),
        'use-without-profile-accepted': project_text.replace(
            "    if args.cmd=='build' and args.pgo_use and not (args.pgo_use/'default.profdata').is_file():\n"
            "        ap.error('--pgo-use requires <dir>/default.profdata; merge the raw profiles with llvm-profdata first')\n", ''),
        'lto-option-missing': project_text.replace("        command.append(f'-DPORT_LTO={\"ON\" if args.lto else \"OFF\"}')\n", ''),
        'lto-jobs-option-missing': project_text.replace("        command.append(f'-DPORT_LTO_JOBS={args.jobs}')\n", ''),
        'pgo-options-missing': project_text.replace(
            "        command.append(f'-DPORT_PGO_MODE={pgo_mode}')\n"
            "        command.append(f'-DPORT_PGO_DIR={pgo_dir.resolve() if pgo_dir else \"\"}')\n", ''),
        'generate-directory-not-created': project_text.replace("        if pgo_mode=='generate': pgo_dir.mkdir(parents=True,exist_ok=True)\n", ''),
        'lto-identity-constant': project_text.replace("        identity['lto']=lto_pgo['lto']\n", "        identity['lto']=False\n"),
        'pgo-identity-constant': project_text.replace("        identity['pgo']=lto_pgo['pgo']\n", "        identity['pgo']=dict(mode='off',directory=None,profile_sha256=None)\n"),
        'record-unverified': project_text.replace("            raise SystemExit('LTO/PGO build configuration did not match the requested mode')\n", '            pass\n'),
        'profile-change-unverified': project_text.replace(
            "            raise SystemExit('PGO profile changed during the build; rebuild before running')\n", '            pass\n'),
    }
    launcher_mutants = {
        'profile-file-not-set': run_text.replace(
            "        env['LLVM_PROFILE_FILE']=str(Path(admitted['build_identity']['pgo']['directory'])/'%p.profraw')\n", '        pass\n'),
        'inherited-profile-file-kept': run_text.replace("    env.pop('LLVM_PROFILE_FILE',None)\n", ''),
        'profile-file-set-for-every-build': run_text.replace(
            "    if (admitted['build_identity'].get('pgo') or {}).get('mode')=='generate':\n", '    if True:\n'),
    }
    for policy, original, mutants, kind in ((wrapper_policy, project_text, wrapper_mutants, 'build wrapper'), (launcher_policy, run_text, launcher_mutants, 'launcher')):
        policy(original)
        checks += 1
        for label, mutant in mutants.items():
            assert mutant != original, label
            try:
                policy(mutant)
            except Exception:  # any failure rejects a mutant; the real source passed the same policy above
                pass
            else:
                raise AssertionError(f'Accepted {kind} mutant ' + label)
            rejected.append(label)
            checks += 1
    report['passed'] = dict(compiler=cc, linker=tools[1], profdata=tools[2], checks=checks, mutants=rejected,
                            modes=['off', 'lto', 'generate', 'use', 'lto+generate', 'lto+use'])
    (out / 'result.json').write_text(json.dumps(report, indent=2))
    print(f'PASS ThinLTO and PGO build options: {checks} checks with clang-cl and lld-link, {len(rejected)} mutants rejected; results: {out}')


if __name__ == '__main__':
    main()
