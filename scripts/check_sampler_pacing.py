"""The sampling profiler keeps its interval and its dump holds to its format.

Windows only. The check builds scripts/fixtures/sampler_pacing.c against
vendor/ps3recomp/runtime/ppu/ppu_sampler.h, the engine of the profiler, and
runs it. With --mutants it also rebuilds the fixture with one wrong line of
the engine at a time. Each changed build must fail.
The timer of the sampler fires late on a busy host. Before each run the check
waits up to QUIET_WAIT seconds for a host where the processes use less than
QUIET_LIMIT per mille of the processor time.
"""
import argparse
import ctypes
import hashlib
import json
import os
import re
import subprocess
import time
from ctypes import wintypes
from pathlib import Path

root = Path(__file__).resolve().parents[1]
header = root / 'vendor/ps3recomp/runtime/ppu/ppu_sampler.h'
fixture = root / 'scripts/fixtures/sampler_pacing.c'
# One line of the dump. The name is the rest of the line and is never empty.
LINE = re.compile(r'^t_us=\d+ tid=\d+ gt=\d+ pc=0x[0-9A-F]{16} '
                  r'kind=(guest|host|ntdll|other) name=.+$')

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--mutants', action='store_true',
                    help='also rebuild with one wrong line of the engine at a time')
args = parser.parse_args()
if os.name != 'nt':
    print('SKIP: the sampling profiler is Windows only')
    raise SystemExit(0)

from project import build_environment
os.environ.update(build_environment())
compiler = os.environ.get('MV_CLANG') or os.environ.get('CXX') or 'clang-cl'

out = root / 'temp/checks' / f'sampler-pacing-{time.time_ns()}'
out.mkdir(parents=True)
env = {k: v for k, v in os.environ.items() if not k.startswith('PS3_SAMPLE')}
report = {'mutants': [], 'commands': [], 'dump_lines': 0}
QUIET_LIMIT = 300      # per mille of the processor time of the host
QUIET_WAIT = 600       # seconds


def system_times():
    """Idle time and total time of the processors of the host, in 100 ns since the start of the system."""
    times = [wintypes.FILETIME() for _ in range(3)]
    assert ctypes.windll.kernel32.GetSystemTimes(*(ctypes.byref(t) for t in times))
    idle, kernel, user = ((t.dwHighDateTime << 32) | t.dwLowDateTime for t in times)
    return idle, kernel + user


def wait_quiet_host():
    """Waits for a host where the other processes leave processors free. The
    timer of the sampler fires late on a busy host. Returns the load of the
    host in per mille. It returns also when the host stays busy for
    QUIET_WAIT seconds."""
    start = time.monotonic()
    announce = True
    while True:
        idle, total = system_times()
        time.sleep(1.0)
        idle_now, total_now = system_times()
        busy = (total_now - total - (idle_now - idle)) * 1000 // (total_now - total)
        if busy <= QUIET_LIMIT or time.monotonic() - start >= QUIET_WAIT:
            return busy
        if announce:
            print(f'WAIT: the host is {busy} per mille busy, the limit is {QUIET_LIMIT}')
            announce = False


def read_header():
    """The engine header as it is on disk, with its line ends."""
    with open(header, encoding='utf-8', newline='') as f:
        return f.read()


def write_header(text):
    """Writes the engine header without a change of its line ends."""
    with open(header, 'w', encoding='utf-8', newline='') as f:
        f.write(text)


def build(binary, log):
    """Builds the fixture against the engine header as it is now."""
    command = [compiler, '/nologo', '/TC', '/O1', '/UNDEBUG', '/W3',
               '/I' + str(header.parent), str(fixture),
               '/Fe' + str(binary), '/Fo' + str(out) + '/']
    built = subprocess.run(command, capture_output=True, text=True, timeout=300, env=env)
    log.write_text(built.stdout + built.stderr, encoding='utf-8')
    return built.returncode


def run(binary, log):
    """Runs the fixture on a quiet host. Returns its exit code, or 'timeout'
    when it does not end."""
    host = wait_quiet_host()
    try:
        ran = subprocess.run([str(binary), str(out)], capture_output=True, text=True,
                             timeout=60, cwd=out, env=env)
        text = ran.stdout + ran.stderr
        code = ran.returncode
    except subprocess.TimeoutExpired:
        text = 'timeout after 60 s'
        code = 'timeout'
    log.write_text(f'host {host} per mille busy\n' + text, encoding='utf-8')
    return code


def check_dumps():
    """Every line of each dump file is one record of the fixture."""
    lines = 0
    for dump in sorted(out.glob('dump-*.txt')):
        for line in dump.read_text(encoding='utf-8').splitlines():
            assert LINE.match(line), f'{dump.name}: {line}'
            lines += 1
    assert lines, 'no dump file'
    return lines


exposed = read_header()
(out / 'inputs.json').write_text(json.dumps(
    {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in (header, fixture)}, indent=2),
    encoding='utf-8')

built = build(out / 'sampler-pacing.exe', out / 'build.log')
assert built == 0, (out / 'build.log').read_text(encoding='utf-8')
code = run(out / 'sampler-pacing.exe', out / 'run.log')
print((out / 'run.log').read_text(encoding='utf-8'))
assert code == 0, f'exit code {code}'
report['commands'].append({'command': 'build and run', 'build': built, 'run': code})
report['dump_lines'] = check_dumps()

if args.mutants:
    # Each value is (correct text, wrong text) of the engine header. The wrong
    # text is one mistake that the fixture must reject.
    frequency = '(uint64_t)pacer->frequency'
    variants = {
        # The old pacing: sleep for the period in ms, rounded up.
        'sleep-pacing': (
            '    WaitForSingleObject(pacer->timer, INFINITE);\n',
            '    Sleep((DWORD)(pacer->step * 1000u / ' + frequency +
            ' + ((pacer->step * 1000u % ' + frequency + ' || pacer->step_rest) ? 1u : 0u)));\n'),
        # Each wait starts at the end of the round: the round time adds to the period.
        'pacing-from-round-end': (
            '    QueryPerformanceCounter(&tick);\n    do {\n',
            '    QueryPerformanceCounter(&tick);\n    pacer->next = tick.QuadPart;\n    do {\n'),
        # A late round gets a due time in the past.
        'pacing-without-grid': (
            '    } while (pacer->next <= tick.QuadPart);\n',
            '    } while (0);\n'),
        'missing-flush': (
            '            ps3_sampler_dump_flush(&dump);\n', ''),
        'flush-noop': (
            '    if (dump->file) fflush(dump->file);\n', '    (void)dump;\n'),
        'dump-always-on-config': (
            '    if (!dump || !*dump) dump = NULL;\n',
            '    if (!dump || !*dump) dump = "sampler-dump.txt";\n'),
        'dump-always-on-run': (
            '    dump_on = ps3_sampler_dump_open(&dump, config->dump_path);\n',
            '    dump_on = ps3_sampler_dump_open(&dump, config->dump_path[0] ? config->dump_path : "sampler-dump.txt");\n'),
        'profiler-always-on': (
            '    if (!sample) return 0;\n', '    if (!sample) sample = "5";\n'),
        'record-time-in-ms': (
            '            (unsigned long long)t_us, (unsigned long)host_tid,\n',
            '            (unsigned long long)(t_us / 1000u), (unsigned long)host_tid,\n'),
        'record-guest-tid-is-host-tid': (
            '            (unsigned long long)sample->guest_tid, (unsigned long long)sample->pc,\n',
            '            (unsigned long long)host_tid, (unsigned long long)sample->pc,\n'),
        'record-pc-decimal': (
            'pc=0x%016llX', 'pc=%llu'),
        'record-kind-fixed': (
            '            ps3_sampler_kind_name[sample->kind]);\n',
            '            "guest");\n'),
        'record-name-fixed': (
            '    fprintf(dump->file, "name=%s", sample->name);\n',
            '    fprintf(dump->file, "name=-");\n'),
        'chain-switch-ignored': (
            '    config->chain_frames = chain ? (unsigned)atoi(chain) : 0;\n',
            '    config->chain_frames = 0;\n'),
        'chain-without-switch': (
            '    const unsigned chain_frames = config->chain_frames;\n',
            '    const unsigned chain_frames = config->chain_frames ? config->chain_frames : 8;\n'),
        'chain-first-caller-only': (
            '    while (n < max_frames) {\n',
            '    while (n < 1) {\n'),
        'chain-caller-is-leaf': (
            '        chain[n++] = ctx.Rip;\n',
            '        chain[n++] = context->Rip;\n'),
        'chain-copy-result-is-entry-count': (
            '                work->chain_n[i] = copied > 0 ? 0 : -1;\n',
            '                work->chain_n[i] = copied;\n'),
        'record-main-module-is-other': (
            '    if (module == (HMODULE)GetModuleHandleA(NULL)) sample->kind = PS3_SAMPLER_HOST;\n',
            '    if (0) sample->kind = PS3_SAMPLER_HOST;\n'),
        'record-ntdll-is-other': (
            '    else if (_stricmp(base, "ntdll.dll") == 0) sample->kind = PS3_SAMPLER_NTDLL;\n',
            '    else if (0) sample->kind = PS3_SAMPLER_NTDLL;\n'),
        'record-guest-kind-lost': (
            '                sample.kind = PS3_SAMPLER_GUEST;\n',
            '                sample.kind = PS3_SAMPLER_OTHER;\n'),
        'record-bucket-lost': (
            '             (unsigned long long)((pc - (uint64_t)module) & ~(uint64_t)15));\n',
            '             (unsigned long long)((pc - (uint64_t)module) & ~(uint64_t)0));\n'),
    }
    for label, (old, new) in variants.items():
        assert exposed.count(old) == 1, f'{label}: the correct text is in the header {exposed.count(old)} times'
        write_header(exposed.replace(old, new))
        try:
            binary = out / f'mutant-{label}.exe'
            built = build(binary, out / f'{label}-build.log')
            assert built == 0, label + '\n' + (out / f'{label}-build.log').read_text(encoding='utf-8')
            code = run(binary, out / f'{label}-run.log')
        finally:
            write_header(exposed)
        assert code != 0, f'{label}: the mutant exits with code {code}'
        assert read_header() == exposed, 'the engine header is not back'
        report['mutants'].append(label)
        report['commands'].append({'command': label, 'build': built, 'run': code})
    assert header.read_text(encoding='utf-8') == exposed, 'the engine header is not back'

report['exe_sha256'] = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                        for p in out.glob('*.exe')}
(out / 'result.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
print(f'PASS sampler pacing: {report["dump_lines"]} dump lines' +
      (f', {len(report["mutants"])} mutants rejected' if args.mutants else ''))
print(out)
