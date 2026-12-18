#!/usr/bin/env python3
"""Game-free checks for the spin part of the marker wait (MS_JOB_WAIT_SPIN_US).

1. Audits the job wait adapter, scripts/run.py and docs/OPERATIONS.md: the adapter reads the
   switch once, gives each marker wait a spin part only with the switch and prints one counter
   line per second of waits; the launcher sets the switch only with --job-wait-spin-us 1..60000
   and records it; the operations page names the switch. Mutants must fail.
2. Compiles the production adapter (Windows: clang-cl; other systems: the C++ compiler of the
   environment) with an authored fixture and a stand-in lift header. Without the switch no wait
   spins and no counter line prints. With the switch the first microseconds of each wait spin on
   the CPU in steps of 100 us and the wait then blocks on its timer path as before (Windows build:
   a commit of the waited job list ends a blocking step); a bad value makes each wait fall back to
   the guest wait; the counter line holds the counts and the times. Mutants of the adapter must
   fail.
No game input; no performance claim."""
import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import project  # noqa: E402

SWITCH = "MS_JOB_WAIT_SPIN_US"
ARGUMENT = "ap.add_argument('--job-wait-spin-us',"
POP = "env.pop('MS_JOB_WAIT_SPIN_US',None)"
SET = "if args.job_wait_spin_us!=0:env['MS_JOB_WAIT_SPIN_US']=str(args.job_wait_spin_us)"
RECORD = "if 'MS_JOB_WAIT_SPIN_US' in env:record['environment']['MS_JOB_WAIT_SPIN_US']=env['MS_JOB_WAIT_SPIN_US']"

PREFIX = "[job_wait_spin] "   # the record of the fixture
LINE = "[job-wait-spin] "     # the counter line of the adapter
OFF_VALUES = [None, "0"]
BAD_VALUES = ["x", "-1", "70000", "1x", " 1", ""]
ERROR = "ORIGINAL fallback: MS_JOB_WAIT_SPIN_US must be 0 or 1 to 60000"

# Each text must occur in src/motorstorm/job_wait_adapter.cpp exactly count times.
WIRING = [
    ('const char* spin = std::getenv("MS_JOB_WAIT_SPIN_US");\n', 1),
    ('                throw std::runtime_error("MS_JOB_WAIT_SPIN_US must be 0 or 1 to 60000");\n', 1),
    ('const SpinPart part(runtime->spin_us ? now_us() : 0, runtime->spin_us);\n', 1),
    ('    if (spin_step()) return;\n', 3),
    ('std::this_thread::sleep_for(std::chrono::microseconds(100));\n', 1),
    ('std::fprintf(stderr, "[job-wait-spin] spin_us=%llu waits=%llu steps=%llu spin_steps=%llu '
     'park_steps=%llu event_ends=%llu timer_ends=%llu timer_p50_us=%llu timer_p90_us=%llu '
     'wake_p50_us=%llu wake_p90_us=%llu waits_ge_1ms=%llu offcpu_p50_us=%llu offcpu_p90_us=%llu '
     'max_wait_us=%llu max_wait_thread=%llu spin_cpu_us=%llu\\n",\n', 1),
]
# name, text in the adapter, replacement; the audit must reject each one
AUDIT_MUTANTS = [
    ('switch-not-read', 'const char* spin = std::getenv("MS_JOB_WAIT_SPIN_US");\n', ''),
    ('spin-part-without-switch',
     'const SpinPart part(runtime->spin_us ? now_us() : 0, runtime->spin_us);\n',
     'const SpinPart part(now_us(), runtime->spin_us ? runtime->spin_us : 1);\n'),
    ('sleep-step-removed', 'std::this_thread::sleep_for(std::chrono::microseconds(100));\n', ''),
    ('line-renamed', 'std::fprintf(stderr, "[job-wait-spin] spin_us=', 'std::fprintf(stderr, "[spin] spin_us='),
]
# name, text in the adapter, replacement; the fixture must reject each one
ADAPTER_MUTANTS = [
    ('budget-not-applied', '    if (start >= until) return false;\n',
     '    if (!spin_until) return false;\n'),
    ('spin-never', '    if (spin_step()) return;\n', '    if (false) return;\n'),
    ('park-not-counted-timer', 'spin_park(park, false);\n', ''),
    ('park-not-counted-wake', 'spin_park(park, wait == WAIT_OBJECT_0);\n', ''),
    ('offcpu-not-blocked-time', '    if (spin_parked_us) bin_add(spin_stats.offcpu_bins, spin_parked_us);\n', ''),
    ('bad-value-accepted', '            if (!us || end != spin + std::strlen(spin) || us > 60000)\n',
     '            if (false)\n'),
    ('zero-value-spins', '        if (spin && std::strcmp(spin, "0")) {\n', '        if (spin) {\n'),
]


def audit(adapter, launcher, operations):
    """Raise AssertionError when the adapter, the launcher or the operations page is not wired."""
    for text, count in WIRING:
        assert adapter.count(text) == count, (count, adapter.count(text), text[:70])
    for text in (ARGUMENT, POP, SET, RECORD):
        assert launcher.count(text) == 1, "the launcher has one line: " + text
    assert launcher.index(POP) < launcher.index(SET) < launcher.index(RECORD), "the launcher clears, sets, records"
    for name in (SWITCH, "--job-wait-spin-us"):
        assert operations.count(name) >= 2, "the operations page names the switch twice: " + name


def build(environment, work, adapter, fixture):
    """Compile `adapter` with the fixture. Return the executable."""
    work.mkdir(parents=True, exist_ok=True)
    source = work / "job_wait_adapter.cpp"
    source.write_text(adapter)
    # The adapter registers the wait priority callback of the runtime: the fixture has no runtime.
    stub = work / "runtime_stub.cpp"
    stub.write_text('extern "C" void spurs_wait_priority_set(unsigned long long (*job_list)(void*), void* context)\n'
                    '{ (void)job_list; (void)context; }\n')
    # The lift header is generated and is not in the repository. The stand-in declares the three
    # names that the adapter uses in its production build.
    lift = work / "lift"
    lift.mkdir(parents=True, exist_ok=True)
    (lift / "ppu_recomp.h").write_text('#pragma once\n#include <cstdint>\n'
                                       'struct ppu_context { std::uint64_t gpr[32], ctr, lr; std::uint32_t cr; };\n'
                                       'std::uint32_t vm_read32(std::uint64_t);\n'
                                       'std::uint16_t vm_read16(std::uint64_t);\n')
    if os.name == "nt":
        exe = work / "fixture.exe"
        command = [environment["MV_CLANG"], "/nologo", "/std:c++17", "/O2", "/UNDEBUG", "/EHsc",
                   "/I" + str(lift), "/I" + str(ROOT / "src/motorstorm"),
                   "/I" + str(ROOT / "vendor/ps3recomp/include"),
                   str(source), str(ROOT / "src/motorstorm/job_wait.cpp"), str(stub), str(fixture),
                   "/Fo" + str(work) + os.sep, "/Fe" + str(exe)]
    else:
        exe = work / "fixture"
        compiler = environment.get("CXX") or shutil.which("c++")
        assert compiler, "Set CXX to the native compiler"
        command = [compiler, "-std=c++17", "-O2", "-UNDEBUG", "-pthread", "-I" + str(lift),
                   "-I" + str(ROOT / "src/motorstorm"), "-I" + str(ROOT / "vendor/ps3recomp/include"),
                   str(source), str(ROOT / "src/motorstorm/job_wait.cpp"), str(stub), str(fixture),
                   "-o", str(exe)]
    result = subprocess.run(command, cwd=work, env=environment, capture_output=True, text=True,
                            errors="replace", timeout=300)
    (work / "build.log").write_text(result.stdout + result.stderr)
    assert result.returncode == 0, result.stdout + result.stderr
    return exe


def run(exe, environment, value, scenario, wake=False):
    """Run one scenario of the fixture. Return its record, its counter lines and stderr."""
    variables = {key: item for key, item in environment.items()
                 if key != SWITCH and key != "SPURS_MARKER_WAKE" and not key.startswith("MS_NATIVE_JOB_WAIT")}
    if value is not None:
        variables[SWITCH] = value
    if wake:
        variables["SPURS_MARKER_WAKE"] = "1"
    try:
        result = subprocess.run([str(exe), scenario], capture_output=True, text=True, env=variables, timeout=120,
                                errors="replace")
    except subprocess.TimeoutExpired:
        raise AssertionError("the marker wait does not end with %s=%r in %s" % (SWITCH, value, scenario))
    assert result.returncode == 0, (scenario, value, result.returncode, result.stderr[-2000:])
    records = [dict(re.findall(r"(\w+)=(-?\w+)", line[len(PREFIX):]))
               for line in result.stdout.splitlines() if line.startswith(PREFIX)]
    lines = [{key: int(item) for key, item in re.findall(r"(\w+)=(\d+)", line[len(LINE):])}
             for line in result.stderr.splitlines() if line.startswith(LINE)]
    assert len(records) == 1, result.stdout
    return records[0], lines, result.stderr


def one_line(lines, scenario):
    assert len(lines) == 1, (scenario, lines)
    line = lines[0]
    for key in ("spin_us", "waits", "steps", "spin_steps", "park_steps", "event_ends", "timer_ends", "timer_p50_us",
                "timer_p90_us", "wake_p50_us", "wake_p90_us", "waits_ge_1ms", "offcpu_p50_us", "offcpu_p90_us",
                "max_wait_us", "max_wait_thread", "spin_cpu_us"):
        assert key in line, (scenario, key, line)
    assert line["steps"] == line["spin_steps"] + line["park_steps"], line
    return line


def verify(exe, environment):
    """Raise AssertionError when the fixture at exe breaks one rule."""
    windows = os.name == "nt"
    for value in OFF_VALUES:
        record, lines, err = run(exe, environment, value, "off")
        # Nothing changes without the switch: no counter line, no fallback, the timer path ends the wait.
        assert not lines and "ORIGINAL fallback" not in err, (value, err[-1500:])
        assert record["complete"] == "1" and record["waits"] == "1", (value, record)
        assert 22000 <= int(record["elapsed_us"]) <= 80000, (value, record)
    # A value outside 0 and 60000 is a visible error: each wait falls back to the guest wait.
    for value in BAD_VALUES:
        record, lines, err = run(exe, environment, value, "bad")
        assert not lines and err.count(ERROR) == 3, (value, err[-1500:])
        assert record["original"] == "3" and record["complete"] == "0", (value, record)
    # A short spin part, then the timer path: the wait blocks, and the line holds the blocked time.
    record, lines, _ = run(exe, environment, "2000", "spin_short")
    line = one_line(lines, "spin_short")
    assert record["complete"] == "1" and 22000 <= int(record["elapsed_us"]) <= 80000, record
    assert line["spin_us"] == 2000 and line["waits"] == 2, line              # the wait and the closing wait
    assert 5 <= line["spin_steps"] <= 21 and line["park_steps"] >= 1, line
    assert line["event_ends"] == 0 and line["timer_ends"] == line["park_steps"], line
    assert 100 <= line["timer_p50_us"] <= 5000 and line["timer_p90_us"] >= line["timer_p50_us"], line
    assert line["waits_ge_1ms"] == 1 and line["offcpu_p50_us"] >= 10000 and line["offcpu_p90_us"] >= 10000, line
    assert line["max_wait_us"] >= 22000 and line["spin_cpu_us"] >= 300, line
    # A spin part longer than the wait: every step runs on the CPU, nothing blocks.
    record, lines, _ = run(exe, environment, "60000", "spin_all")
    line = one_line(lines, "spin_all")
    assert record["complete"] == "1" and 22000 <= int(record["elapsed_us"]) <= 80000, record
    assert line["spin_steps"] >= 50 and line["park_steps"] == 0, line
    assert line["event_ends"] == 0 and line["timer_ends"] == 0 and line["spin_cpu_us"] >= 15000, line
    assert line["offcpu_p50_us"] == 0 and line["offcpu_p90_us"] == 0, line   # no wait blocked
    # Five waits: each wait gets its own spin part.
    record, lines, _ = run(exe, environment, "1000", "spin_twice")
    line = one_line(lines, "spin_twice")
    assert record["complete"] == "2" and line["waits"] == 3, (record, line)
    assert 5 <= line["spin_steps"] <= 21 and line["park_steps"] >= 2, line
    # A commit of the waited job list line ends a blocking step of the marker wake.
    record, lines, _ = run(exe, environment, "500", "spin_wake", wake=True)
    line = one_line(lines, "spin_wake")
    assert record["complete"] == "5" and line["waits"] == 6, (record, line)
    assert line["park_steps"] >= 1 and line["spin_steps"] >= 2, line
    if windows:
        assert line["event_ends"] >= 1 and 1 <= line["wake_p50_us"] <= 20000, line
    else:
        # The POSIX build has no marker wake: every step ends with the sleep.
        assert line["event_ends"] == 0, line


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adapter", type=Path, default=ROOT / "src/motorstorm/job_wait_adapter.cpp")
    parser.add_argument("--launcher", type=Path, default=ROOT / "scripts/run.py")
    parser.add_argument("--operations", type=Path, default=ROOT / "docs/OPERATIONS.md")
    parser.add_argument("--fixture", type=Path, default=ROOT / "scripts/fixtures/job_wait_spin.cpp")
    args = parser.parse_args()
    adapter = args.adapter.read_text(encoding="utf-8")
    launcher = args.launcher.read_text(encoding="utf-8")
    operations = args.operations.read_text(encoding="utf-8")
    audit(adapter, launcher, operations)
    mutants = [launcher.replace(line, "", 1) for line in (ARGUMENT, POP, SET, RECORD)]
    mutants.append(launcher.replace("if args.job_wait_spin_us!=0:", "if True:", 1))
    for index, changed in enumerate(mutants):
        try:
            audit(adapter, changed, operations)
        except AssertionError:
            pass
        else:
            raise AssertionError("launcher mutant %d accepted" % index)
    try:
        audit(adapter, launcher, operations.replace(SWITCH, "MS_JOB_WAIT_SPIN"))
    except AssertionError:
        pass
    else:
        raise AssertionError("operations page mutant accepted")
    for name, before, after in AUDIT_MUTANTS:
        assert adapter.count(before) == 1, (name, before)
        try:
            audit(adapter.replace(before, after), launcher, operations)
        except AssertionError:
            pass
        else:
            raise AssertionError("adapter audit mutant accepted: " + name)
    environment = project.build_environment()
    with tempfile.TemporaryDirectory(prefix="job-wait-spin-") as directory:
        root = Path(directory)
        verify(build(environment, root / "actual", adapter, args.fixture.resolve()), environment)
        windows_only = ('park-not-counted-wake',)   # POSIX has no event wake: every park ends by a sleep step
        for name, before, after in ADAPTER_MUTANTS:
            if name in windows_only and os.name != "nt": continue
            assert adapter.count(before) >= 1, (name, before)   # a mutant may change more than one site
            try:
                verify(build(environment, root / name, adapter.replace(before, after), args.fixture.resolve()), environment)
            except AssertionError:
                pass
            else:
                raise AssertionError("adapter mutant accepted: " + name)
    print("PASS marker wait spin: off by default, spin part then timer path, blocked time, event wake, bad value "
          "falls back, counter line; %d launcher, 1 page, %d adapter audit and %d adapter mutants rejected"
          % (len(mutants), len(AUDIT_MUTANTS), len(ADAPTER_MUTANTS)))


if __name__ == "__main__":
    main()
