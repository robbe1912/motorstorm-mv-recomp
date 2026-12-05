"""Prove the capture stop marker with the actual producer block, launcher and replay controller.

The D3D12 capture producer reads RSX_CAP_STOP only when a scheduled capture is due. The replay
controller creates the marker when it stores its result. No game process starts.
"""
import ast
import copy
import datetime
import importlib.util
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from unittest.mock import patch

import check_rsx_capture_schedule
import menu_replay
from check_menu_replay import synthetic_bmp

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / 'vendor/ps3recomp/libs/video/rsx_d3d12_backend.c'
HEADER = ROOT / 'vendor/ps3recomp/libs/video/rsx_capture_schedule.h'
EVENT = ROOT / 'vendor/ps3recomp/libs/video/rsx_capture_event.c'
FIXTURE = ROOT / 'scripts/fixtures/rsx_capture_stop.c'
LAUNCHER = ROOT / 'scripts/run.py'
REPLAY = ROOT / 'scripts/menu_replay.py'
BLOCK_START = '    { const char* cap = rsx_env_once("RSX_CAP");\n'
BLOCK_END = '    if (phase_on()) s_phase.post += perf_now() - ph_post;\n'
STOP_TEST = 'if ((reason & RSX_CAPTURE_SCHEDULED) && stop &&'
STOP_WRITE = '            Path(stop_marker).touch()\n'
STOP_LINE = b'[rsx-cap] stopped: replay result present'
# scenario: the frame in the one stop line, or None when no stop line is due
SCENARIOS = {'periodic': 162, 'burst': 2, 'unconfigured': None}
PRODUCER_MUTANTS = [
    ('stop-test-missing', 'block',
     re.compile(r'(?s)        /\* The stop marker is read only.*?\n        }\n'), '', ('periodic', 'burst')),
    ('stop-test-every-frame', 'block', re.compile(re.escape(STOP_TEST)), 'if (stop &&', ('periodic', 'burst')),
    ('stop-not-latched', 'header', re.compile(re.escape('    s->stopped = 1;\n')), '', ('periodic',)),
    ('due-ignores-stop', 'header', re.compile(re.escape('!s->stopped && ')), '', ('periodic',)),
]


def producer_block(text):
    """The capture producer block of the actual backend."""
    assert text.count(BLOCK_START) == text.count(BLOCK_END) == 1, 'producer block anchors'
    start, end = text.index(BLOCK_START), text.index(BLOCK_END)
    assert start < end, 'producer block order'
    block = text[start:end]
    assert block.count(STOP_TEST) == 1 and 'GetFileAttributesA(stop)' in block, 'stop marker test missing'
    return block


def build(out, name, block, header):
    """Compile the fixture against one producer block and one selector header."""
    work = out / name
    work.mkdir()
    (work / 'rsx_capture_block.inc').write_text(block)
    (work / 'rsx_capture_schedule.h').write_text(header)
    exe = work / ('check.exe' if os.name == 'nt' else 'check')
    if os.name == 'nt':
        from project import build_environment
        env = build_environment()
        command = [env['MV_CLANG'], '/nologo', '/std:c17', '/TC', '/I' + str(work), '/I' + str(HEADER.parent),
                   str(FIXTURE), str(EVENT), '/Fe' + str(exe)]
    else:
        env = os.environ.copy()
        compiler = shutil.which(env.get('CC', 'cc'))
        if not compiler:
            raise SystemExit('A C17 compiler is required')
        command = [compiler, '-std=c17', '-I' + str(work), '-I' + str(HEADER.parent),
                   str(FIXTURE), str(EVENT), '-o', str(exe)]
    with (work / 'compile.log').open('wb') as log:
        built = subprocess.run(command, cwd=work, env=env, stdout=log, stderr=subprocess.STDOUT, timeout=120)
    if built.returncode:
        print((work / 'compile.log').read_text(errors='replace'))
        raise SystemExit('producer build failed: ' + name)
    return exe


def run(exe, scenario):
    code = None
    with (exe.parent / (scenario + '.log')).open('wb') as log:
        try:
            result = subprocess.run([str(exe), scenario], cwd=exe.parent, stdout=log,
                                    stderr=subprocess.STDOUT, timeout=15)
            code = result.returncode
        except subprocess.TimeoutExpired:
            code = 'timeout'
    return code, (exe.parent / (scenario + '.log')).read_bytes()


def accepted(state, scenario):
    code, output = state
    lines = [line for line in output.splitlines() if STOP_LINE in line]
    if code != 0 or b'PASS: captures=' not in output:
        return False
    frame = SCENARIOS[scenario]
    if frame is None:
        return not lines
    return len(lines) == 1 and lines[0].endswith(b'at frame=%d' % frame)


def producer_checks(out, block, header):
    actual = build(out, 'actual', block, header)
    for scenario in SCENARIOS:
        state = run(actual, scenario)
        assert accepted(state, scenario), ('actual producer', scenario, state[1].decode(errors='replace'))
    print('PASS: actual producer block reads the marker only on due scheduled captures, '
          'captures none after it, keeps a later burst and is unchanged without the variable')
    for name, source, expression, replacement, rejecting in PRODUCER_MUTANTS:
        changed, hits = expression.subn(replacement, block if source == 'block' else header)
        assert hits == 1, ('mutant anchor', name, hits)
        exe = build(out, name, changed if source == 'block' else block,
                    changed if source == 'header' else header)
        for scenario in rejecting:
            assert not accepted(run(exe, scenario), name), ('mutant accepted', name, scenario)
    print('PASS: producer mutants rejected: ' + ', '.join(mutant[0] for mutant in PRODUCER_MUTANTS))


def without_stop_variable(tree):
    """The launcher as it was before the marker: the variable is not passed."""
    old = copy.deepcopy(tree)

    def prune(drop):
        removed = 0
        for node in ast.walk(old):
            body = getattr(node, 'body', None)
            if isinstance(body, list):
                kept = [statement for statement in body if not drop(statement)]
                removed += len(body) - len(kept)
                node.body = kept
        return removed

    def is_stop_assignment(statement):
        target = statement.targets[0] if isinstance(statement, ast.Assign) and statement.targets else None
        return isinstance(target, ast.Subscript) and isinstance(target.slice, ast.Constant) \
            and target.slice.value == 'RSX_CAP_STOP'

    assert prune(is_stop_assignment) == 1, 'launcher stop variable not found'
    # The assignment is the only statement of its branch. The empty branch goes with it.
    assert prune(lambda statement: isinstance(statement, ast.If) and not statement.body) == 1, \
        'launcher stop branch not found'
    return old


def launcher_checks(out):
    tree = ast.parse(LAUNCHER.read_text())
    check_rsx_capture_schedule.screen_launch(tree, out / 'launcher')
    try:
        check_rsx_capture_schedule.screen_launch(without_stop_variable(tree), out / 'launcher-without-stop')
    except AssertionError as error:
        assert str(error) == 'stop marker not passed', error
    else:
        raise AssertionError('launcher without RSX_CAP_STOP accepted')
    print('PASS: launcher passes RSX_CAP_STOP as <run>/capture.stop only with --menu-replay, records it, '
          'and its form without the variable is rejected')


def replay_result(module, out, name, observed, capture):
    """Run the actual or a mutated replay controller until it stores one result."""
    root = out / name
    root.mkdir()
    target, other = root / 'target.bmp', root / 'other.bmp'
    synthetic_bmp(target, 58)
    synthetic_bmp(other, 10)
    profile = dict(schema=1, elf_sha256='synthetic identity',
                   steps=[dict(reference=str(other), roi=[0, 0, 80, 40], label='ticket',
                               mask=0x4000, polls=4, mode='pixels')],
                   target=dict(reference=str(target), roi=[0, 0, 80, 40], label='race', mode='pixels'))
    path = root / 'profile.json'
    path.write_text(json.dumps(profile))
    launch = {'elf_sha256': 'synthetic identity'}
    if capture:
        launch['environment'] = {'RSX_CAP_STOP': str(root / 'capture.stop')}
    result = None
    with patch.object(module, 'owned', return_value=launch), \
            patch.object(module, 'latest_frame', return_value=target if observed else None), \
            patch.object(module.time, 'sleep'):
        try:
            result = module.replay(root, path, timeout=.2)
        except TimeoutError:
            pass
    stored = json.loads((root / 'menu-replay.json').read_text())
    return result, stored, (root / 'capture.stop').exists()


def replay_checks(out):
    result, stored, marker = replay_result(menu_replay, out, 'observed', observed=True, capture=True)
    assert result['target_observed'] and stored['target_observed'] and marker, 'observed result left no marker'
    result, stored, marker = replay_result(menu_replay, out, 'failed', observed=False, capture=True)
    assert result is None and not stored['target_observed'] and 'target not reached' in stored['error'] and marker, \
        'failed result left no marker'
    assert not replay_result(menu_replay, out, 'no-capture', observed=True, capture=False)[2], \
        'marker without a capture'
    source = REPLAY.read_text()
    assert source.count(STOP_WRITE) == 1, 'stop marker write not found'
    path = out / 'menu_replay_without_marker.py'
    path.write_text(source.replace(STOP_WRITE, '            pass\n'))
    spec = importlib.util.spec_from_file_location('menu_replay_without_marker', path)
    mutant = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mutant)
    for name, observed in (('observed', True), ('failed', False)):
        assert not replay_result(mutant, out, name + '-without-marker', observed=observed, capture=True)[2], \
            'controller without the marker write still leaves the marker: ' + name
    print('PASS: replay controller writes the marker with an observed and a failed result, '
          'not without a capture; the form without the write is rejected')


def main():
    out = ROOT / 'temp/checks' / ('capture-stop-' + datetime.datetime.now(
        datetime.timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ'))
    out.mkdir(parents=True)
    producer_checks(out, producer_block(BACKEND.read_text()), HEADER.read_text())
    launcher_checks(out)
    replay_checks(out)


if __name__ == '__main__':
    main()
