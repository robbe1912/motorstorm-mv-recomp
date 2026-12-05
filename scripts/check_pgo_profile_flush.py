"""Check the profile write of a --pgo-generate run.

The launcher ends a run with TerminateProcess, so the exit hook of the
profile runtime never runs. The frame clock of the game writes the raw
profile through src/pgo_profile_flush.h. The check compiles that header in
two forms: an ordinary build links without the profile runtime and returns 0,
and a generate build calls the profile runtime and returns 1. Each mutant of
the header and of src/main.cpp must be rejected. No game runs.

Run: python scripts/check_pgo_profile_flush.py
Requires a C compiler: CC, clang, gcc, cc, or clang-cl. Other systems print
SKIP and return 0.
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
GUARD = '#if defined(__LLVM_INSTR_PROFILE_GENERATE)'
EXTERN = 'extern int __llvm_profile_write_file(void);'
FLUSH = 'return __llvm_profile_write_file() == 0;'
DECL = GUARD + '\n' + EXTERN + '\n#endif\n'
BODY = GUARD + '\n    ' + FLUSH + '\n#else\n    return 0;\n#endif\n'
CALL = 'pgo_profile_flush();'
INCLUDE = '#include "pgo_profile_flush.h"'
PERIOD = 'qpf_li.QuadPart * PGO_PROFILE_FLUSH_SECONDS'

FIXTURE = '''#include "pgo_profile_flush.h"
#include <stdio.h>
#ifdef EXPECT_WRITE
extern int g_profile_writes;
#endif
int main(void)
{
    int r = pgo_profile_flush();
#ifdef EXPECT_WRITE
    printf("%d %d\\n", r, g_profile_writes);
#else
    printf("%d\\n", r);
#endif
    return 0;
}
'''
STUB = '''int g_profile_writes;
int __llvm_profile_write_file(void) { g_profile_writes++; return 0; }
'''


def compiler():
    """The C compiler with its flag forms: (command, define prefix, exe flag, object flag)."""
    for candidate in [os.environ.get('CC'), 'clang', 'gcc', 'cc', 'clang-cl']:
        if not candidate:
            continue
        path = shutil.which(candidate)
        if path:
            if 'clang-cl' in Path(path).name:
                return [path, '/nologo'], '/D', '/Fe', '/Fo'
            return [path, '-std=c11', '-Wall', '-Werror'], '-D', '-o', '-o'
    return None


def run(cc, sources, out, macros, work):
    """Compile the sources, link the executable and return its output, or LINK_ERROR."""
    command, define, exe_flag, obj_flag = cc
    objects = []
    for index, source in enumerate(sources):
        obj = work / f'unit{index}.obj'
        line = command + [obj_flag + str(obj)] + [define + macro for macro in macros] + ['-c', str(source)]
        subprocess.run(line, cwd=work, check=True, capture_output=True)
        objects.append(obj)
    subprocess.run(command + [exe_flag + str(out)] + [str(obj) for obj in objects],
                   cwd=work, check=True, capture_output=True)
    done = subprocess.run([str(out)], cwd=work, capture_output=True, text=True, timeout=60)
    return done.stdout.strip()


def forms(cc, work, header):
    """The outputs of the ordinary and the generate form of one header text."""
    (work / 'pgo_profile_flush.h').write_text(header)
    (work / 'fixture.c').write_text(FIXTURE)
    (work / 'stub.c').write_text(STUB)
    out = {}
    for name, sources, macros in [('plain', ['fixture.c'], []),
                                  ('generate', ['fixture.c', 'stub.c'], ['EXPECT_WRITE', '__LLVM_INSTR_PROFILE_GENERATE'])]:
        try:
            out[name] = run(cc, [work / source for source in sources], work / f'{name}.exe', macros, work)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
            out[name] = 'LINK_OR_RUN_ERROR'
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
        print('SKIP no C compiler')
        return 0
    header = HEADER.read_text()
    expect(DECL in header and BODY in header, 'src/pgo_profile_flush.h changed: adapt the mutants')
    main_text = MAIN.read_text()
    structure(main_text)
    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory)
        out = forms(cc, work, header)
        expect(out['plain'] == '0', f'ordinary build: expected 0 without the profile runtime, got {out}')
        expect(out['generate'] == '1 1', f'generate build: expected 1 1, got {out}')
        for name, text, form, wanted in [
            ('ordinary build calls the profile runtime', header.replace(DECL, EXTERN + '\n').replace(BODY, '    ' + FLUSH + '\n'), 'plain', '0'),
            ('generate branch skips the write', header.replace(FLUSH, 'return 1;'), 'generate', '1 1'),
            ('ordinary branch reports a write', header.replace(BODY, BODY.replace('return 0;', 'return 1;')), 'plain', '0'),
        ]:
            expect(text != header, f'mutant did not apply: {name}')
            out = forms(cc, work, text)
            expect(out[form] != wanted, f'mutant not rejected: {name} {out}')
            print(f'REJECT {name}: {out}')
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
