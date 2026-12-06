#!/usr/bin/env python3
"""cellFsFstat must not wait for the lock of the C runtime stream. Build the
production fd_alloc_file, fs_seek64, fs_tell64 and fs_file_size of ppu_fs.cpp
into scripts/fixtures/fs_fstat_size.c; reject three mutants."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess

root = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--compiler', default=os.environ.get('MV_CLANG') or os.environ.get('CC') or shutil.which('clang-cl' if os.name=='nt' else 'cc'))
args = parser.parse_args()
assert args.compiler, 'Set CC or --compiler'
out = root / 'build/self-tests/fs-fstat-size'
out.mkdir(parents=True, exist_ok=True)
env = {k:v for k,v in os.environ.items() if not k.startswith(('SPU_','SPURS_','YDKJ_','LBP_','GH3_'))}

source = (root / 'vendor/ps3recomp/runtime/ppu/ppu_fs.cpp').read_text(encoding='utf-8')

def cut(text, begin, end):
    assert text.count(begin) == 1, begin
    a = text.index(begin)
    b = text.index(end, a) + len(end)
    return text[a:b]

production = '\n'.join([
    cut(source, 'static intptr_t g_fd_handle[FS_MAX];\n', 'g_fd_handle[FS_MAX];\n'),
    cut(source, 'static int fd_alloc_file(FILE* f, const char* mode)\n{', '\n    return -1;\n}\n'),
    cut(source, '#if defined(_WIN32)\nstatic int fs_seek64', 'ftello(f); }\n#endif\n'),
    cut(source, 'static long long fs_file_size(int fd)\n{', '\n    return sz;\n}\n'),
]) + '\n'

# name: (edits (before, after, count), mode, message of the failure)
MUTANTS = {
    'seek-only': (
        [('if (g_fd_handle[fd] >= 0 && GetFileInformationByHandle', 'if (0 && GetFileInformationByHandle', 1),
         ('if (g_fd_handle[fd] >= 0 && fstat', 'if (0 && fstat', 1)],
        'locked', 'FAIL held-after-calls'),
    'handle-for-writable': (
        [('strpbrk(mode, "wa+") ? -1 : ', '', 2)],
        'writable', 'FAIL size: got 0, want 1000'),
    'no-seek-restore': (
        [('    fs_seek64(f, cur, SEEK_SET);\n    return sz;', '    return sz;', 1)],
        'no-handle', 'FAIL position: got %d, want 777' % 100003),
}
MODES = ('read-only', 'locked', 'writable', 'no-handle')

def build(name, text):
    directory = out / name
    directory.mkdir(exist_ok=True)
    (directory / 'fs_fstat_size.inc').write_text(text, encoding='utf-8')
    exe = directory / ('fixture.exe' if os.name == 'nt' else 'fixture')
    command = [args.compiler, str(root / 'scripts/fixtures/fs_fstat_size.c')]
    if os.name == 'nt':
        command += ['/nologo', '/std:c17', '/O2', '/UNDEBUG', '/D_CRT_SECURE_NO_WARNINGS',
                    '/I' + str(directory), '/Fo' + str(directory) + os.sep, '/Fe' + str(exe), '/link', '/OPT:REF']
    else:
        command += ['-std=gnu17', '-Wall', '-Wextra', '-O2', '-UNDEBUG', '-I' + str(directory), '-lpthread', '-o', str(exe)]
    (directory / 'command.json').write_text(json.dumps(command, indent=2), encoding='utf-8')
    r = subprocess.run(command, cwd=root, env=env, capture_output=True, text=True)
    (directory / 'build.log').write_text(r.stdout + r.stderr)
    assert r.returncode == 0, r.stdout + r.stderr
    return exe

def run(exe, mode):
    r = subprocess.run([str(exe), mode], cwd=exe.parent, env=env, capture_output=True, text=True, timeout=60)
    (exe.parent / (mode + '.log')).write_text(r.stdout + r.stderr)
    return r

exe = build('production', production)
for mode in MODES:
    r = run(exe, mode)
    assert r.returncode == 0 and ('PASS mode=%s' % mode) in r.stdout, mode + ': ' + r.stdout + r.stderr
for name, (edits, mode, message) in MUTANTS.items():
    text = production
    for before, after, count in edits:
        assert text.count(before) == count, (name, before)
        text = text.replace(before, after)
    exe = build(name, text)
    r = run(exe, mode)
    assert r.returncode != 0 and message in r.stdout, name + ': ' + r.stdout + r.stderr
print('PASS fs_fstat_size: the production fs_file_size gives the size without the lock of the stream; three mutants rejected')
