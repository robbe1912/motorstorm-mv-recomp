"""Check the profile write of a --pgo-generate run.

The launcher ends a run with TerminateProcess, so the exit hook of the
profile runtime never runs. The frame clock of the game writes the raw
profile through src/pgo_profile_flush.h. The check compiles that header with
the real instrumentation option of clang or clang-cl: an ordinary build links
without the profile runtime and returns 0, and a generate build returns 1 and
leaves a non-empty raw profile after _exit, which skips the exit hook. The
consumer is C and C++: src/main.cpp is C++, so the declaration needs C
linkage. Each mutant of the header and of src/main.cpp must be rejected. No
game runs.

Run: python scripts/check_pgo_profile_flush.py
Requires clang or clang-cl. Other systems print SKIP and return 0.
"""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
HEADER = ROOT / 'src' / 'pgo_profile_flush.h'
MAIN = ROOT / 'src' / 'main.cpp'
GUARD = '#if defined(MOTORSTORM_PGO_GENERATE) && MOTORSTORM_PGO_GENERATE'
DECL = (GUARD + '\n#ifdef __cplusplus\nextern "C" {\n#endif\n'
        '/* C linkage: src/main.cpp is C++. The profile runtime defines the C symbol;\n'
        ' * a C++ declaration makes the link fail on the mangled name. */\n'
        'extern int __llvm_profile_write_file(void);\n#ifdef __cplusplus\n}\n#endif\n#endif\n')
CXX_OPEN = '#ifdef __cplusplus\nextern "C" {\n#endif\n'
BODY = GUARD + '\n    return __llvm_profile_write_file() == 0;\n#else\n    return 0;\n#endif\n'
CMAKE_LINE = 'list(APPEND compile_options /clang:-fprofile-instr-generate /DMOTORSTORM_PGO_GENERATE=1)'
CALL = 'pgo_profile_flush();'
INCLUDE = '#include "pgo_profile_flush.h"'
PERIOD = 'qpf_li.QuadPart * PGO_PROFILE_FLUSH_SECONDS'

FIXTURE = '''#include "pgo_profile_flush.h"
#include <stdio.h>
#ifdef EXPECT_WRITE
#ifdef _WIN32
#include <stdlib.h>
#else
#include <unistd.h>
#endif
int main(void)
{
    int r = pgo_profile_flush();
    printf("%d\\n", r);
    fflush(stdout);
    _exit(0);  /* skips the exit hook of the profile runtime */
}
#else
int main(void)
{
    printf("%d\\n", pgo_profile_flush());
    return 0;
}
#endif
'''


def compiler():
    """The clang compiler with its flag forms: (command, define prefix, exe flag, object flag)."""
    for candidate in [os.environ.get('CC'), 'clang', 'clang-cl']:
        if not candidate or 'clang' not in Path(candidate).name:
            continue
        path = shutil.which(candidate)
        if path:
            if 'clang-cl' in Path(path).name:
                return [path, '/nologo'], '/D', '/Fe', '/Fo', '/clang:-fprofile-instr-generate'
            return [path, '-std=c11', '-Wall', '-Werror'], '-D', '-o', '-o', '-fprofile-instr-generate'
    return None


def run(cc, sources, out, macros, work):
    """Compile, link and run one fixture form. Returns (output, error text)."""
    command, define, exe_flag, obj_flag, generate = cc
    objects = []
    errors = []
    for index, source in enumerate(sources):
        obj = work / f'unit{index}.obj'
        unit = list(command)
        if source.suffix == '.cpp' and '-std=c11' in unit:
            unit[unit.index('-std=c11')] = '-std=c++17'  # the clang driver: the fixture as C++
        line = unit + [obj_flag + str(obj)] + [define + macro for macro in macros] + ['-c', str(source)]
        if 'EXPECT_WRITE' in macros:
            line.append(generate)
            line.append(define + 'MOTORSTORM_PGO_GENERATE=1')
        done = subprocess.run(line, cwd=work, capture_output=True, text=True)
        if done.returncode:
            errors.append(done.stderr[-300:])
        objects.append(obj)
    link = command + [exe_flag + str(out)] + [str(obj) for obj in objects]
    if 'EXPECT_WRITE' in macros and len(generate) and not generate.startswith('/'):
        link.append(generate)  # the clang driver links the profile runtime
    if 'EXPECT_WRITE' in macros and 'clang-cl' in command[0]:
        resource = subprocess.run(command[:1] + ['/clang:-print-resource-dir'], capture_output=True, text=True).stdout.strip()
        link.append(f'{resource}/lib/windows/clang_rt.profile-x86_64.lib')
    done = subprocess.run(link, cwd=work, capture_output=True, text=True)
    if done.returncode:
        errors.append(done.stderr[-300:])
    if errors:
        return 'BUILD_ERROR', ' '.join(errors)
    env = dict(os.environ, LLVM_PROFILE_FILE=str(work / '%p.profraw'))
    try:
        done = subprocess.run([str(out)], cwd=work, env=env, capture_output=True, text=True, timeout=60)
    except subprocess.TimeoutExpired:
        return 'RUN_TIMEOUT', ''
    return done.stdout.strip(), done.stderr[-300:]


def forms(cc, work, header, suffix='c'):
    """The outputs of the ordinary and the generate form of one header text.
    The consumer is fixture.c, or fixture.cpp for suffix 'cpp'."""
    (work / 'pgo_profile_flush.h').write_text(header)
    fixture = work / f'fixture.{suffix}'
    fixture.write_text(FIXTURE)
    out = {}
    for name, macros in [('plain', []), ('generate', ['EXPECT_WRITE'])]:
        for old in work.glob('*.profraw'):
            old.unlink()
        output, error = run(cc, [fixture], work / f'{name}.exe', macros, work)
        if name == 'generate' and output == '1':
            sizes = [old.stat().st_size for old in work.glob('*.profraw')]
            output = '1' if sizes and min(sizes) > 0 else '1 NO_PROFILE'
        out[name] = output
        out[name + '_error'] = error
    return out


def structure(main_text):
    """The frame clock includes the header, keeps the period and calls the flush."""
    if INCLUDE not in main_text:
        raise SystemExit('src/main.cpp does not include src/pgo_profile_flush.h')
    start = main_text.index('static DWORD WINAPI frame_clock(')
    body = main_text[start:main_text.index('\n}\n', start)]
    if CALL not in body:
        raise SystemExit('frame_clock does not call pgo_profile_flush()')
    if body.count(PERIOD) != 2:
        raise SystemExit('frame_clock must use PGO_PROFILE_FLUSH_SECONDS for the first and the next write')


def expect(condition, message):
    if not condition:
        raise SystemExit(f'FAIL {message}')


def main():
    cc = compiler()
    if not cc:
        print('SKIP no clang compiler')
        return 0
    header = HEADER.read_text()
    expect(DECL in header and BODY in header, 'src/pgo_profile_flush.h changed: adapt the mutants')
    cmake = (ROOT / 'src' / 'lto_pgo.cmake').read_text()

    def cmake_ok(text):
        return CMAKE_LINE in text

    expect(cmake_ok(cmake), 'src/lto_pgo.cmake must define MOTORSTORM_PGO_GENERATE with the instrumentation option')
    without = cmake.replace(CMAKE_LINE, 'list(APPEND compile_options /clang:-fprofile-instr-generate)')
    expect(without != cmake and not cmake_ok(without), 'mutant not rejected: cmake option without the macro')
    print('REJECT cmake option without the macro')
    main_text = MAIN.read_text()
    structure(main_text)
    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory)
        out = forms(cc, work, header)
        expect(out['plain'] == '0', f'ordinary build: expected 0 without the profile runtime, got {out}')
        if out['generate'] == 'BUILD_ERROR' and 'clang_rt.profile' in out['generate_error']:
            print(f'SKIP {cc[0][0]} has no profile runtime; the ordinary form passed')
            return 0
        expect(out['generate'] == '1', f'generate build: expected 1 and a raw profile after _exit, got {out}')
        cxx = forms(cc, work, header, 'cpp')
        expect(cxx['plain'] == '0' and cxx['generate'] == '1', f'C++ consumer: expected 0 and 1 with a raw profile, got {cxx}')
        no_c_linkage = header.replace(CXX_OPEN, '').replace('\n#ifdef __cplusplus\n}\n#endif\n#endif\n', '\n#endif\n')
        expect(no_c_linkage != header, 'mutant did not apply: declaration without C linkage')
        cxx = forms(cc, work, no_c_linkage, 'cpp')
        expect(cxx['generate'] != '1', f'mutant not rejected: declaration without C linkage {cxx}')
        print(f'REJECT declaration without C linkage in C++: plain={cxx["plain"]} generate={cxx["generate"]}')
        for name, text, form, wanted in [
            ('ordinary build calls the profile runtime', header.replace(DECL, 'extern int __llvm_profile_write_file(void);\n').replace(BODY, '    return __llvm_profile_write_file() == 0;\n'), 'plain', '0'),
            ('generate branch is not compiled in', header.replace(GUARD, '#if 0'), 'generate', '1'),
            ('generate branch skips the write', header.replace(BODY, BODY.replace('return __llvm_profile_write_file() == 0;', 'return 1;')), 'generate', '1'),
            ('ordinary branch reports a write', header.replace(BODY, BODY.replace('return 0;', 'return 1;')), 'plain', '0'),
        ]:
            expect(text != header, f'mutant did not apply: {name}')
            out = forms(cc, work, text)
            expect(out[form] != wanted, f'mutant not rejected: {name} {out}')
            print(f'REJECT {name}: plain={out["plain"]} generate={out["generate"]}')
        for name, text in [
            ('frame clock without the flush', main_text.replace(CALL, ';')),
            ('frame clock with another period', main_text.replace(PERIOD, 'qpf_li.QuadPart * 1', 1)),
            ('frame clock without the header', main_text.replace(INCLUDE, '')),
        ]:
            expect(text != main_text, f'mutant did not apply: {name}')
            try:
                structure(text)
            except SystemExit as failure:
                print(f'REJECT {name}: {failure}')
            else:
                raise SystemExit(f'FAIL mutant not rejected: {name}')
    print(f'PASS pgo_profile_flush compiler={cc[0][0]}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
