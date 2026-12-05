"""Prove the capture stop marker with the actual producer block of the D3D12 backend.

The producer reads RSX_CAP_STOP only when a scheduled capture is due. No game process starts.
"""
import datetime
import os
import re
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / 'vendor/ps3recomp/libs/video/rsx_d3d12_backend.c'
HEADER = ROOT / 'vendor/ps3recomp/libs/video/rsx_capture_schedule.h'
EVENT = ROOT / 'vendor/ps3recomp/libs/video/rsx_capture_event.c'
FIXTURE = ROOT / 'scripts/fixtures/rsx_capture_stop.c'
BLOCK_START = '    { const char* cap = rsx_env_once("RSX_CAP");\n'
BLOCK_END = '    if (phase_on()) s_phase.post += perf_now() - ph_post;\n'
STOP_TEST = 'if ((reason & RSX_CAPTURE_SCHEDULED) && stop &&'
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


def main():
    out = ROOT / 'temp/checks' / ('capture-stop-' + datetime.datetime.now(
        datetime.timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ'))
    out.mkdir(parents=True)
    producer_checks(out, producer_block(BACKEND.read_text()), HEADER.read_text())


if __name__ == '__main__':
    main()
