"""The end of a run after its window closed: close_exit_tick of src/main.cpp, and the menu key of both windows.

Run: python scripts/check_window_close.py
"""
import os
from pathlib import Path
import re
import subprocess
import tempfile

from check_rsx_submit_draws import compile_c

ROOT = Path(__file__).resolve().parents[1]
MAIN = ROOT / 'src/main.cpp'
VIDEO = ROOT / 'vendor/ps3recomp/libs/video'
CALL = 'close_exit_tick(window_opened && !rsx_ok, GetTickCount64());'
KEY = re.compile(r'case WM_SYSCOMMAND:.*?if \(\(wp & 0xFFF0\) == SC_KEYMENU\) return 0;\s*break;', re.S)
PROGRAM = r'''#define _CRT_SECURE_NO_WARNINGS
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
static int ended, flushed;
static void pgo_profile_flush(void) { if (!ended) flushed++; }
#ifdef _WIN32
#define GetCurrentProcess() 0
#define TerminateProcess(process, status) ((void)(process), ended += (status) == 0 ? 1 : 100)
#else
#define _exit(status) (ended += (status) == 0 ? 1 : 100)
#endif
%s
int main(void) {
    for (unsigned long long t = 0; t < 100000; t += 500) close_exit_tick(0, t);
    if (ended) return 1;                          /* an open window never ends the run */
    close_exit_tick(1, 100000);
    close_exit_tick(1, 100001);
    close_exit_tick(1, 101999);
    if (ended) return 2;                          /* the grace period */
    close_exit_tick(1, 102000);
    return ended == 1 && flushed == 1 ? 0 : 3;    /* one end, after the profile */
}
'''
MUTANTS = {
    'an open window ends the run': ('if (!closed || state == 2) return;', 'if ((void)closed, state == 2) return;'),
    'no grace period': ('if (now_ms < end_ms) return;', '(void)end_ms;'),
    'never ends': ('if (now_ms < end_ms) return;', '(void)end_ms; return;'),
    'end moves with each tick': ('if (now_ms < end_ms) return;',
                                 'if (now_ms < end_ms) { end_ms = now_ms + CLOSE_EXIT_GRACE_MS; return; }'),
    'no profile': ('    pgo_profile_flush();\n', '    (void)pgo_profile_flush;\n'),
    'the switch is ignored': ('!strcmp(value, "0") ? 2 : 1', '!strcmp(value, "x") ? 2 : 1'),
}


def run(source, folder, name):
    """The status with the switch unset and with PS3_CLOSE_EXIT=0 (3 there: the run did not end)."""
    program = Path(folder) / f'{name}.c'
    program.write_text(PROGRAM % source, encoding='utf-8')
    exe = Path(folder) / f'{name}.exe'
    compile_c(program, exe, Path(folder))
    clean = {k: v for k, v in os.environ.items() if k != 'PS3_CLOSE_EXIT'}
    return tuple(subprocess.run([str(exe)], env=dict(clean, **extra), capture_output=True, timeout=30).returncode
                 for extra in ({}, {'PS3_CLOSE_EXIT': '0'}))


def main():
    text = MAIN.read_text(encoding='utf-8')
    start = text.index('#define CLOSE_EXIT_GRACE_MS')
    source = text[start:text.index('\n}\n', start) + 3]
    assert text.count(CALL) == 2, 'both frame loops end the run'
    assert 'const int window_opened = rsx_ok;' in text
    for name in ('rsx_d3d12_backend.c', 'rsx_null_backend.c'):
        assert KEY.search((VIDEO / name).read_text(encoding='utf-8')), f'{name}: ALT opens the window menu'
    with tempfile.TemporaryDirectory() as folder:
        assert run(source, folder, 'production') == (0, 3)
        for index, (name, (old, new)) in enumerate(MUTANTS.items()):
            assert source.count(old) == 1, name
            assert run(source.replace(old, new), folder, f'mutant{index}') != (0, 3), f'mutant survived: {name}'
    print(f'PASS window close: {len(MUTANTS)} mutants')


if __name__ == '__main__':
    main()
