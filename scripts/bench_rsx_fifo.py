#!/usr/bin/env python3
"""Micro-benchmark of the FIFO walker: ns per FIFO word of cellGcm_rsx_process_fifo.

Compiles vendor/ps3recomp/libs/video/cellGcmSys.c with
scripts/fixtures/bench_rsx_fifo.c and rsx_commands.c. The fixture holds the
word model of one fresh frame of the race (scripts/fixtures/bench_rsx_words.h)
as FIFO packets and stubs for the backend, so the time is the walker and the
decoder. The compile flags are those of cellGcmSys.c.obj in the build tree,
without MOTORSTORM_NATIVE_SHADOW_PASS.

Builds:
- A: the walker of the Git revision of --against. B: the worktree walker.
  Both link the worktree decoder.
Runs of one build: with the environment of the game (GCM_RECDBG unset, the
default).

Cases: mix low, mix high and mix wide (models of the words without a name),
known (the 24 counted methods) and zero (headers with a count of 0).
The builds alternate. Each value is the minimum of --reps runs.

Columns, in ns per FIFO word: A, B, cut (A - B). The checksum of each case
(the calls of the backend stubs and the end offset of the walker) must be
equal for the two builds, else the bench exits with 1.

The numbers are for one build on one host. They are not a frame time of the
game. Windows only. No game input.
"""
import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
PS3 = ROOT / 'vendor/ps3recomp'
VIDEO = PS3 / 'libs/video'
GCM = 'vendor/ps3recomp/libs/video/cellGcmSys.c'
FIXTURE = ROOT / 'scripts/fixtures/bench_rsx_fifo.c'
COMMANDS = VIDEO / 'rsx_commands.c'
SYNC = PS3 / 'runtime/memory/guest_read_sync.c'

FLAGS = ['/DWIN32', '/D_WINDOWS', '/std:c17', '-MD', '/clang:-fno-strict-aliasing', '/clang:-ffp-contract=off', '/UNDEBUG',
         '-fno-strict-aliasing', '-ffp-contract=off', '-msse4.1', '/clang:-O2', '/Ob2']
DEFINES = ['-DPPU_FM3=1', '-DPS3_ATOMIC_OBSERVATION=0', '-DPS3_EXECUTION_OBSERVATION=0',
           '-DPS3_SPURS_SCHEDULER_OBSERVATION=0', '-DSPU_FLOAT_FAST=1', '-DSPU_FLOAT_TRUST_SCOPE=1', '-DSPU_SIMD=1']
INCLUDES = [ROOT / 'src', PS3 / 'include', *[PS3 / 'libs' / name for name in (
    'system', 'filesystem', 'input', 'audio', 'video', 'network', 'spurs', 'sync', 'codec', 'font', 'misc')],
    PS3 / 'runtime/spu', PS3 / 'runtime', PS3 / 'runtime/memory']
SWITCHES = ['GCM_RECDBG', 'RSX_TRACE', 'RSX_METHOD_STATS', 'RSX_DECODE_TABLE', 'TCONST_DBG', 'SEQ_DBG', 'LOAD_DBG']
CASES = ['mix low', 'mix high', 'mix wide', 'known', 'zero']
RESULT = re.compile(r'ns_per_word=([0-9.]+) ms_per_frame=([0-9.]+) sink=(\d+)')
COUNTS = re.compile(r'fifo_words=(\d+) method_words=(\d+)')


def build(out, label, gcm_text):
    d = out / label
    d.mkdir()
    src = d / 'cellGcmSys.c'
    src.write_bytes(gcm_text)
    exe = d / 'bench_rsx_fifo.exe'
    from project import build_environment
    env = build_environment()
    cmd = [env['MV_CLANG'], '/nologo', *FLAGS, *DEFINES, *('/I' + str(p) for p in INCLUDES),
           '/DGCM_SOURCE="' + src.as_posix() + '"', str(FIXTURE), str(COMMANDS), str(SYNC),
           '/Fe' + str(exe), '/Fo' + str(d) + os.sep, '/link', '/OPT:REF']
    b = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=600)
    (d / 'build.log').write_text(b.stdout + b.stderr, encoding='utf-8')
    if b.returncode:
        return None, (b.stdout + b.stderr)[-2500:]
    return exe, ''


def run(exe, case):
    env = {k: v for k, v in os.environ.items() if k not in SWITCHES}
    r = subprocess.run([str(exe), *case.split()], capture_output=True, text=True, timeout=600, env=env, cwd=exe.parent)
    found = [m for m in RESULT.finditer(r.stdout)]
    if r.returncode or not found:
        return None, (r.stdout + r.stderr)[-800:]
    m = found[-1]
    counts = COUNTS.search(r.stdout[max(0, m.start() - 200):m.start()])
    if counts is None:
        return None, 'no word counts before the result line\n' + (r.stdout + r.stderr)[-800:]
    return {'ns': float(m.group(1)), 'ms': float(m.group(2)), 'sink': int(m.group(3)),
            'fifo_words': int(counts.group(1)), 'method_words': int(counts.group(2))}, ''


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--against', required=True, help='Git revision of build A')
    ap.add_argument('--reps', type=int, default=3)
    ap.add_argument('--keep', action='store_true', help='keep the build directory')
    args = ap.parse_args()
    if os.name != 'nt':
        print('bench_rsx_fifo: Windows only (clang-cl)')
        return 2
    sys.path.insert(0, str(ROOT / 'scripts'))
    a_text = subprocess.run(['git', 'show', f'{args.against}:{GCM}'], cwd=ROOT, capture_output=True, check=True).stdout
    b_text = (ROOT / GCM).read_bytes()
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ')
    out = Path(tempfile.mkdtemp(prefix='bench-rsx-fifo-' + stamp + '-', dir=ROOT / 'temp/checks'))
    result = {'against': args.against, 'reps': args.reps, 'flags': FLAGS, 'defines': DEFINES, 'cases': CASES,
              'sources': {'A': hashlib.sha256(a_text).hexdigest(), 'B': hashlib.sha256(b_text).hexdigest()},
              'builds': {}, 'rows': [], 'failed': False}
    builds = {}
    for label, text in (('A', a_text), ('B', b_text)):
        exe, err = build(out, label, text)
        result['builds'][label] = str(exe or err)
        if not exe:
            print(f'build {label} failed:\n{err}')
            result['failed'] = True
            break
        builds[label] = exe
    if not result['failed']:
        best = {label: {case: None for case in CASES} for label in builds}
        for rep in range(args.reps):
            order = ('A', 'B') if rep % 2 == 0 else ('B', 'A')
            for case in CASES:
                for label in order:
                    value, err = run(builds[label], case)
                    if value is None:
                        print(f'run {label} {case} failed:\n{err}')
                        result['failed'] = True
                        break
                    if best[label][case] is None or value['ns'] < best[label][case]['ns']:
                        best[label][case] = value
                if result['failed']:
                    break
            if result['failed']:
                break
        if not result['failed']:
            print('| case | FIFO words | method words | A | B | cut | sink |')
            print('|---|---:|---:|---:|---:|---:|---|')
            for case in CASES:
                a, b = best['A'][case], best['B'][case]
                equal = a['sink'] == b['sink'] and a['fifo_words'] == b['fifo_words']
                result['failed'] = result['failed'] or not equal
                row = {'case': case, 'fifo_words': a['fifo_words'], 'method_words': a['method_words'],
                       'a_ns': a['ns'], 'b_ns': b['ns'], 'cut_ns': round(a['ns'] - b['ns'], 2),
                       'a_ms': a['ms'], 'b_ms': b['ms'], 'sink_equal': equal}
                result['rows'].append(row)
                print(f"| {case} | {a['fifo_words']} | {a['method_words']} | {a['ns']:.2f} | {b['ns']:.2f} | {row['cut_ns']:+.2f} | {'equal' if equal else 'DIFFERENT'} |")
            result['out'] = str(out)
            (out / 'result.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
            print(f"result: {out / 'result.json'}")
            print(f"{'FAIL' if result['failed'] else 'PASS'} rsx fifo bench: {len(CASES)} cases, {len(builds)} builds")
    if not args.keep:
        for label in list(builds):
            shutil.rmtree(builds[label].parent, ignore_errors=True)
    return 1 if result['failed'] else 0


if __name__ == '__main__':
    sys.exit(main())
