#!/usr/bin/env python3
"""Micro-benchmark of the RSX method decoder: ns per word of rsx_process_method.

Compiles vendor/ps3recomp/libs/video/rsx_commands.c with
scripts/fixtures/bench_rsx_decode.c. The fixture holds the word streams of one
fresh frame of the race and stubs for the backend, so the time is the decoder
alone. The compile flags are those of rsx_commands.c.obj in the build tree.

Builds:
- A: the decoder of the Git revision of --against. B: the worktree decoder.
- A build without the histogram test of each word ends in -nostats: that one
  line is a comment before the compile.

Runs of one build: with the environment of the game (RSX_DECODE_TABLE at its
default) and with RSX_DECODE_TABLE=0 (the ladder alone). The checksum of each
case must be equal for every build and run, else the bench exits with 1.

Cases: mix low, mix high and mix wide (models of the words without a name),
known (the 24 counted methods), and one repeated method for a hot method.
The builds alternate. Each value is the minimum of --reps runs.

Columns, in ns per word:
- A, B: the two builds with RSX_DECODE_TABLE at its default;
- cut: A - B;
- table: B with RSX_DECODE_TABLE=0 minus B;
- stats call form: A minus A-nostats;
- stats flag form: B minus B-nostats.

The fixture also runs the drain of the FIFO on the same words, in packets
(issue 333): one address, one read and one call for each word against
rsx_fifo_block_read and rsx_process_block. The second table holds the build B
with RSX_DECODE_TABLE at its default: drain word, drain block, the gain per
fresh frame, and the counts of the block path.

The numbers are for one build on one host. They are not a frame time of the
game. No game input.
"""
import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'vendor/ps3recomp/libs/video/rsx_commands.c'
FIXTURE = ROOT / 'scripts/fixtures/bench_rsx_decode.c'
# The flags of rsx_commands.c.obj in the build tree, without /Zi and /RTC1.
# /clang:-O2 /Ob2 comes last, so it sets the level.
FLAGS = ['/DWIN32', '/D_WINDOWS', '/std:c17', '-MD', '/clang:-O1', '/Ob1',
         '/clang:-fno-strict-aliasing', '/clang:-ffp-contract=off', '/UNDEBUG',
         '-fno-strict-aliasing', '-ffp-contract=off', '-msse4.1', '/clang:-O2', '/Ob2']
INCLUDES = [ROOT / part for part in ('vendor/ps3recomp/libs/video', 'vendor/ps3recomp/include',
                                     'vendor/ps3recomp/runtime', 'vendor/ps3recomp/runtime/memory')]
# The histogram test of each word: the form of the decode table, and the form before it.
STATS = ('if (s_method_stats) rsx_method_stats_word(method);',
         'if (rsx_method_stats_on()) rsx_method_stats_word(method);')
REMOVED = '/* bench: the histogram test of each word removed */'
# Environment names that change the path of the decoder.
SWITCHES = ('RSX_TRACE', 'RSX_METHOD_STATS', 'RSX_DECODE_TABLE', 'TCONST_DBG', 'SEQ_DBG', 'LOAD_DBG')
CASES = [('mix', 'low'), ('mix', 'high'), ('mix', 'wide'), ('known',),
         ('one', '0x1EFC', '5'), ('one', '0x1F00', '1065353216'),
         ('one', '0x1E9C', '0'), ('one', '0x0B80', '0'),
         ('one', '0x1808', '6'), ('one', '0x1824', '0x01000100'),
         ('one', '0x1714', '0'), ('one', '0x1A00', '0')]
RUNS = ('default', 'off')    # RSX_DECODE_TABLE at its default, and 0
RESULT = re.compile(r'ns_per_word=([0-9.]+) ms_per_frame=([0-9.]+) sink=([0-9]+)')
DRAIN = re.compile(r'drain_word_ns=([0-9.]+) drain_word_ms=([0-9.]+)'
                   r'(?: drain_block_ns=([0-9.]+) drain_block_ms=([0-9.]+) block_calls=([0-9]+) block_none=([0-9]+))?')


def file_of(revision, name):
    """A file of libs/video at a revision, or of the worktree. None when it is not there."""
    path = SOURCE.parent / name
    if revision is None:
        return path.read_bytes() if path.is_file() else None
    shown = subprocess.run(['git', 'show', revision + ':' + path.relative_to(ROOT).as_posix()], cwd=ROOT, capture_output=True)
    return shown.stdout if shown.returncode == 0 else None


def sources_of(revision):
    """rsx_commands.c and what it includes from its own folder, all of one revision."""
    files, open_names = {}, [SOURCE.name]
    while open_names:
        name = open_names.pop()
        text = file_of(revision, name)
        if name in files or text is None:
            continue   # a header of another folder
        files[name] = text
        open_names += [found.decode() for found in re.findall(rb'^[ \t]*#[ \t]*include[ \t]+"([^"/]+)"', text, re.M)]
    assert SOURCE.name in files, f'{revision}: no {SOURCE.name}'
    return files


def without_stats(text):
    """The source without the histogram test of each word. A revision before that test stays as it is."""
    lines = text.replace(b'\r\n', b'\n').splitlines(keepends=True)
    forms = [form.encode() for form in STATS]
    hits = [i for i, line in enumerate(lines) if line.strip() in forms]
    if not hits and b'rsx_method_stats' not in text:
        return text
    assert len(hits) == 1, 'the histogram test of each word: %d lines' % len(hits)
    lines[hits[0]] = b'    ' + REMOVED.encode() + b'\n'
    return b''.join(lines)


def build(env, out, name, files):
    folder = out / name
    folder.mkdir()
    for file, data in files.items():
        (folder / file).write_bytes(data)
    text = files[SOURCE.name]
    # A decoder without rsx_process_block (a revision before issue 333) has no block path.
    defines = [] if b'rsx_process_block' in text else ['/DBENCH_NO_BLOCK']
    objects = []
    for label, source in (('commands', folder / 'rsx_commands.c'), ('bench', FIXTURE)):
        obj = folder / (label + '.obj')
        command = ([env['MV_CLANG'], '/nologo', *FLAGS, *(defines if label == 'bench' else []),
                    *['-I' + str(path) for path in (folder, *INCLUDES)],
                    '/c', str(source), '/Fo' + str(obj)])
        result = subprocess.run(command, capture_output=True, text=True, errors='replace')
        # The MSVC tools print their errors on stdout.
        errors = [line for line in (result.stdout + result.stderr).splitlines() if 'error' in line]
        assert result.returncode == 0, 'compile %s %s: %s' % (name, label, errors[:3])
        objects.append(str(obj))
    exe = folder / (name + '.exe')
    command = [env['MV_CLANG'], '/nologo', *objects, '/Fe:' + str(exe), '/link']
    result = subprocess.run(command, capture_output=True, text=True, errors='replace')
    assert result.returncode == 0, 'link %s: %s' % (name, (result.stdout + result.stderr)[-600:])
    return exe


def run(env, exe, case, table):
    run_env = {key: value for key, value in env.items() if key not in SWITCHES}
    if table == 'off':
        run_env['RSX_DECODE_TABLE'] = '0'
    result = subprocess.run([str(exe), *case], cwd=exe.parent, env=run_env, capture_output=True,
                            text=True, errors='replace', timeout=300)
    assert result.returncode == 0, '%s %s: exit %d' % (exe.name, ' '.join(case), result.returncode)
    found = RESULT.search(result.stdout)
    assert found, '%s %s: no result line' % (exe.name, ' '.join(case))
    drain = DRAIN.search(result.stdout)
    assert drain, '%s %s: no drain fields' % (exe.name, ' '.join(case))
    return dict(ns=float(found[1]), ms=float(found[2]), sink=int(found[3]),
                word_ns=float(drain[1]), word_ms=float(drain[2]),
                block_ns=float(drain[3]) if drain[3] else None, block_ms=float(drain[4]) if drain[4] else None,
                calls=int(drain[5] or 0), none=int(drain[6] or 0))


def main():
    if os.name != 'nt':
        raise SystemExit('the bench needs clang-cl')
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--against', help='measure the worktree decoder against this Git revision')
    parser.add_argument('--reps', type=int, default=3, help='runs of each build and case (default 3)')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    sys.path.insert(0, str(ROOT / 'scripts'))
    from project import build_environment
    env = build_environment()
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ')
    out = (args.output or ROOT / 'temp/checks' / ('bench-rsx-decode-' + stamp)).resolve()
    out.mkdir(parents=True, exist_ok=False)

    sources = {'A': sources_of(args.against) if args.against else None, 'B': sources_of(None)}
    exes = {}
    for side, files in sources.items():
        if files is None:
            continue
        exes[side] = build(env, out, side, files)
        exes[side + '-nostats'] = build(env, out, side + '-nostats', {**files, SOURCE.name: without_stats(files[SOURCE.name])})

    # (build, run, case) -> the best of the repetitions
    best = {}
    for _ in range(args.reps):
        for case in CASES:
            for name, exe in exes.items():
                for table in RUNS:
                    got = run(env, exe, case, table)
                    key = (name, table, case)
                    if key not in best or got['ns'] < best[key]['ns']:
                        best[key] = got

    result = {'game_inputs': False, 'against': args.against, 'reps': args.reps, 'flags': FLAGS, 'cases': CASES,
              'sources': {side: {name: hashlib.sha256(data).hexdigest() for name, data in files.items()} for side, files in sources.items() if files},
              'builds': {name: str(exe.relative_to(ROOT)) for name, exe in exes.items()}, 'rows': [], 'failed': []}
    columns = ['A', 'B', 'cut', 'table', 'stats call form', 'stats flag form']
    print('| case | ' + ' | '.join(columns) + ' | sink |')
    print('|---|' + '---:|' * len(columns) + '---|')
    for case in CASES:
        # The two builds and their -nostats forms, with the table at its default.
        value = {}
        for name in exes:
            value[name] = best[(name, 'default', case)]['ns']
        if 'B' in exes:
            value['B off'] = best[('B', 'off', case)]['ns']
        sinks = {best[(name, table, case)]['sink'] for name in exes for table in RUNS
                 if (name, table, case) in best}
        row = dict(case=' '.join(case), **value)
        row['cut'] = value['A'] - value['B'] if 'A' in exes else None
        row['table'] = value.get('B off', value['B']) - value['B'] if 'B' in exes else None
        row['stats call form'] = value['A'] - value['A-nostats'] if 'A' in exes else None
        row['stats flag form'] = value['B'] - value['B-nostats'] if 'B' in exes else None
        row['sink'] = 'equal' if len(sinks) == 1 else 'DIFFER %s' % sorted(sinks)
        if len(sinks) != 1:
            result['failed'].append(row['case'])
        result['rows'].append(row)
        shown = ['%.2f' % value[side] if side in value else '' for side in ('A', 'B')]
        shown += ['%+.2f' % row[name] if row.get(name) is not None else '' for name in columns[2:]]
        print('| %s | %s | %s |' % (row['case'], ' | '.join(shown), row['sink']))
    # The drain of the FIFO on the same words (issue 333): one read for each
    # word against the block path, on the worktree decoder with the table on.
    block_rows = []
    for case in CASES:
        got = best[('B', 'default', case)]
        if got['block_ms'] is not None:
            row = dict(case=' '.join(case), word_ns=got['word_ns'], block_ns=got['block_ns'],
                       word_ms=got['word_ms'], block_ms=got['block_ms'], calls=got['calls'], none=got['none'])
            row['gain_ms'] = row['word_ms'] - row['block_ms']
            block_rows.append(row)
    if block_rows:
        columns = ['drain word ns', 'drain block ns', 'drain word ms/frame', 'drain block ms/frame', 'gain ms',
                   'calls', 'none']
        print('| case | ' + ' | '.join(columns) + ' |')
        print('|---|' + '---:|' * len(columns) + '---|')
        for row in block_rows:
            print('| %s | %.2f | %.2f | %.3f | %.3f | %+.3f | %d | %d |' % (
                row['case'], row['word_ns'], row['block_ns'], row['word_ms'], row['block_ms'], row['gain_ms'],
                row['calls'], row['none']))
    result['drain'] = block_rows
    (out / 'result.json').write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    print('result: %s' % (out / 'result.json'))
    if result['failed']:
        raise SystemExit('FAIL rsx decode bench: the checksum differs: %s' % ', '.join(result['failed']))
    print('PASS rsx decode bench: %d cases, %d builds' % (len(CASES), len(exes)))
    return 0


if __name__ == '__main__':
    sys.exit(main())
