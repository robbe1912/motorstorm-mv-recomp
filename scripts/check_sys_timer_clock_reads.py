#!/usr/bin/env python3
"""Game-free checks for the clock reads of the sub-millisecond sleep spin.

vendor/ps3recomp/runtime/syscalls/sys_timer.c holds the busy tail of
sys_timer_usleep under 1 ms (lv2_spin_usec), its TSC calibration, and the two
deadline helpers of the timed syscalls (lv2_usec_deadline, lv2_deadline_passed).

1. Audits the clock section of sys_timer.c: the spin reads no clock before its
   invariant-TSC test, the invariant-TSC loop polls no clock, the fallback
   polls QPC from a start read, the calibration is never reset, the sleep
   clock holds exactly six QueryPerformanceCounter calls, the guest time warp
   holds two, and the guest timebase reads one. Mutants must fail.
2. Compiles that section with an authored fixture that redirects
   QueryPerformanceCounter and QueryPerformanceFrequency to counting
   functions. The invariant-TSC path reads 0 QPC for every sleep length, the
   fallback reads its start and then polls, the first call calibrates, and no
   path returns before the sleep length has passed. Mutants must fail.
3. Compiles sys_timer.c with a syntax-only clang-cl pass.
No game input; no performance claim."""
import argparse
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import project  # noqa: E402

PATH = "runtime/syscalls/sys_timer.c"
PREFIX = "[SYS_TIMER_CLOCK_READS] "

# The clock section runs from the QPC statics to the end of the Windows block
# that holds lv2_spin_usec. The non-Windows warp stubs follow that block. Each
# text must occur in sys_timer.c exactly once.
START = "static LARGE_INTEGER s_qpc_freq;"
END = "#endif\n#ifndef _WIN32\n/* The warp is Windows-only"
SPIN = "void lv2_spin_usec(uint64_t usec)"
RATIO_TEST = "if (ratio > 0) {"
FALLBACK = "/* No invariant TSC: poll QPC to a QPC deadline. */"
# Calibration start and poll, lv2_usec_deadline, lv2_deadline_passed, fallback start and poll.
SECTION_READS = 6
# The guest time warp (GUEST_TIME_WARP) sits in the same section, between the
# QPC init and the deadline helpers. It reads the clock twice: the anchor of
# its first read, and the end of the warp.
WARP_START = "static volatile LONG     s_warp_n = -1;"
WARP_END = "int64_t lv2_usec_deadline(uint64_t usec)"
WARP_READS = 2

SLEEPS = (1, 10, 30, 200, 500, 999)
FALLBACK_SLEEPS = (30, 200, 999)
TOLERANCE_NS = 200      # two QPC ticks at 10 MHz
LOAD_NS = 20000000      # a preempted fixture may lose one slice

# One mutant per rule: name, text to replace, replacement. Each is applied to
# the pristine source.
MUTANTS = [
    ("early-read",
     "    const LONGLONG ratio = tsc_per_qpc();\n    if (ratio > 0) {",
     "    LARGE_INTEGER qpc_start;\n    QueryPerformanceCounter(&qpc_start);\n"
     "    const LONGLONG ratio = tsc_per_qpc();\n    if (ratio > 0) {"),
    ("poll-in-tsc-loop",
     "        while ((long long)(__rdtsc() - deadline) < 0) YieldProcessor();",
     "        while ((long long)(__rdtsc() - deadline) < 0) { LARGE_INTEGER q; "
     "QueryPerformanceCounter(&q); YieldProcessor(); }"),
    ("fallback-without-start",
     "    LARGE_INTEGER qpc_now;\n    QueryPerformanceCounter(&qpc_now);\n"
     "    const int64_t qpc_deadline = qpc_now.QuadPart + (int64_t)qpc_ticks;",
     "    LARGE_INTEGER qpc_now; qpc_now.QuadPart = 0;\n"
     "    const int64_t qpc_deadline = qpc_now.QuadPart + (int64_t)qpc_ticks;"),
    ("no-tsc-spin",
     "        while ((long long)(__rdtsc() - deadline) < 0) YieldProcessor();",
     "        ;"),
    ("recalibrate",
     "    const LONGLONG ratio = tsc_per_qpc();\n    if (ratio > 0) {",
     "    s_tsc_per_qpc = 0;\n    const LONGLONG ratio = tsc_per_qpc();\n    if (ratio > 0) {"),
    ("ratio-ignored",
     "    if (ratio > 0) {",
     "    if (ratio <= 0) {"),
    ("ticks-in-qpc-units",
     "        const unsigned __int64 deadline = __rdtsc() + ticks;",
     "        const unsigned __int64 deadline = __rdtsc() + qpc_ticks;"),
    ("spin-skipped",
     "    const LONGLONG ratio = tsc_per_qpc();\n    if (ratio > 0) {",
     "    return;\n    const LONGLONG ratio = tsc_per_qpc();\n    if (ratio > 0) {"),
    ("warp-extra-read",
     "    if (n > 1) return s_warp_t0 + (real - s_warp_t0) * (LONGLONG)n;",
     "    LARGE_INTEGER extra; QueryPerformanceCounter(&extra);\n"
     "    if (n > 1) return s_warp_t0 + (real - s_warp_t0) * (LONGLONG)n;"),
    ("timebase-extra-read",
     "    if (!t0) t0 = now.QuadPart;   /* benign race: same anchor either way */",
     "    QueryPerformanceCounter(&now);\n"
     "    if (!t0) t0 = now.QuadPart;   /* benign race: same anchor either way */"),
]

# The clock section of sys_timer.c is inserted at SECTION. Every clock call of
# the section then goes through the counting functions.
FIXTURE = r'''
#include <windows.h>
#include <intrin.h>
#include <stdint.h>
#include <stdio.h>

#define PREFIX "[SYS_TIMER_CLOCK_READS] "

static long g_qpc_calls;
static long g_qpf_calls;

static BOOL WINAPI count_qpc(LARGE_INTEGER* out)
{
    ++g_qpc_calls;
    return (QueryPerformanceCounter)(out);
}

static BOOL WINAPI count_qpf(LARGE_INTEGER* out)
{
    ++g_qpf_calls;
    return (QueryPerformanceFrequency)(out);
}

#define QueryPerformanceCounter(p) count_qpc(p)
#define QueryPerformanceFrequency(p) count_qpf(p)
/* ---- the clock section of sys_timer.c ---- */
@SECTION@
/* ---- end of the clock section ---- */
#undef QueryPerformanceCounter
#undef QueryPerformanceFrequency

static LONGLONG g_frequency;

static LONGLONG now_ticks(void)
{
    LARGE_INTEGER now;
    (QueryPerformanceCounter)(&now);
    return now.QuadPart;
}

static LONGLONG elapsed_ns(LONGLONG start)
{
    return (now_ticks() - start) * 1000000000ll / g_frequency;
}

static void spin_case(const char* kind, unsigned long long usec)
{
    LONGLONG start;
    g_qpc_calls = 0;
    g_qpf_calls = 0;
    start = now_ticks();
    lv2_spin_usec(usec);
    printf(PREFIX "%s usec=%llu qpc=%ld qpf=%ld elapsed_ns=%lld\n",
           kind, usec, g_qpc_calls, g_qpf_calls, elapsed_ns(start));
}

int main(void)
{
    int info[4];
    LARGE_INTEGER frequency;
    LONGLONG saved;
    int64_t deadline;
    long reads, polls, future, past;
    unsigned i;
    const unsigned long long sleeps[] = {1, 10, 30, 200, 500, 999};
    const unsigned long long fallbacks[] = {30, 200, 999};
    (QueryPerformanceFrequency)(&frequency);
    g_frequency = frequency.QuadPart;
    __cpuid(info, 0x80000007);
    printf(PREFIX "host invariant=%d frequency=%lld\n",
           (info[3] & (1 << 8)) != 0, g_frequency);

    /* 1. The first call calibrates, then sleeps. */
    s_qpc_init = 1;
    s_qpc_freq.QuadPart = g_frequency;
    s_tsc_per_qpc = 0;
    g_qpc_calls = 0;
    g_qpf_calls = 0;
    {
        LONGLONG start = now_ticks();
        lv2_spin_usec(30);
        printf(PREFIX "first qpc=%ld qpf=%ld elapsed_ns=%lld ratio=%lld\n",
               g_qpc_calls, g_qpf_calls, elapsed_ns(start), s_tsc_per_qpc);
    }
    /* 2. The invariant-TSC path reads no clock. */
    for (i = 0; i < sizeof sleeps / sizeof sleeps[0]; i++)
        spin_case("tsc", sleeps[i]);

    /* 3. The fallback path: no invariant TSC. */
    saved = s_tsc_per_qpc;
    s_tsc_per_qpc = -1;
    for (i = 0; i < sizeof fallbacks / sizeof fallbacks[0]; i++)
        spin_case("fallback", fallbacks[i]);
    s_tsc_per_qpc = saved;

    /* 4. The calibration stays: a later call reads no clock. */
    spin_case("later", 30);

    /* 5. The deadline helpers: one read each. */
    g_qpc_calls = 0;
    deadline = lv2_usec_deadline(1000);
    reads = g_qpc_calls;
    g_qpc_calls = 0;
    future = lv2_deadline_passed(deadline);
    polls = g_qpc_calls;
    g_qpc_calls = 0;
    past = lv2_deadline_passed(now_ticks() - 1);
    printf(PREFIX "deadline read=%ld future=%ld read_again=%ld past=%d\n",
           reads, future, polls, past);
    return 0;
}
'''


def index_of(text, needle):
    """The offset of `needle` in `text`, or AssertionError."""
    assert needle in text, "missing: " + needle[:60]
    return text.index(needle)


def section_of(source):
    """The clock section of sys_timer.c: statics, warp, deadline helpers, calibration, spin."""
    assert source.count(START) == 1, ("clock section start", source.count(START))
    assert source.count(END) == 1, ("clock section end", source.count(END))
    return source[index_of(source, START):index_of(source, END)]


def audit(source):
    """Raise AssertionError when the clock section or the guest timebase breaks one rule."""
    section = section_of(source)
    start, end = index_of(section, WARP_START), index_of(section, WARP_END)
    warp = section[start:end]
    assert warp.count(SPIN) == 0, "the warp holds no spin"
    assert warp.count("QueryPerformanceCounter") == WARP_READS, \
        ("clock reads in the warp", warp.count("QueryPerformanceCounter"))
    # The sleep clock: the section without the warp block.
    clock = section[:start] + section[end:]
    assert clock.count(SPIN) == 1, "one spin"
    spin = clock[index_of(clock, SPIN):]
    head = spin[:index_of(spin, RATIO_TEST)]
    assert "QueryPerformanceCounter" not in head, "the spin reads no clock before the TSC test"
    tsc = spin[index_of(spin, RATIO_TEST):index_of(spin, FALLBACK)]
    assert "QueryPerformanceCounter" not in tsc, "the TSC loop polls no clock"
    assert "__rdtsc()" in tsc and "YieldProcessor()" in tsc and "return;" in tsc, \
        "the TSC path stays a busy tail that returns"
    tail = spin[index_of(spin, FALLBACK):]
    assert tail.count("QueryPerformanceCounter") == 2, "the fallback reads its start and polls"
    assert "SwitchToThread()" in tail, "the fallback yields"
    assert "s_tsc_per_qpc = 0" not in spin, "the spin does not reset the calibration"
    assert clock.count("QueryPerformanceCounter") == SECTION_READS, \
        ("clock reads outside the warp", clock.count("QueryPerformanceCounter"))
    # The guest clock (mftb/mftbu) costs one QPC read per call.
    timebase = source[index_of(source, "uint64_t ppu_timebase_now(void)"):]
    timebase = timebase[:index_of(timebase, "static void write_be32(")]
    assert timebase.count("QueryPerformanceCounter") == 1, "the guest timebase reads one QPC"


def build(environment, work, section):
    """Compile the fixture with `section` between its counting clock and its tail."""
    work.mkdir(parents=True, exist_ok=True)
    source = work / "harness.c"
    source.write_text(FIXTURE.replace("@SECTION@", section))
    exe = work / "harness.exe"
    command = [environment["MV_CLANG"], "/nologo", "/O2", "/clang:-Wno-everything", str(source),
               "/Fo" + str(work) + os.sep, "/Fe" + str(exe)]
    result = subprocess.run(command, cwd=work, env=environment, capture_output=True, text=True,
                            errors="replace", timeout=300)
    assert result.returncode == 0, result.stdout + result.stderr
    return exe


def run(exe, environment):
    """Return the fixture result and its records as (kind, fields) pairs."""
    result = subprocess.run([str(exe)], capture_output=True, text=True, env=environment, timeout=30)
    records = []
    for line in result.stdout.splitlines():
        if line.startswith(PREFIX):
            kind, _, fields = line[len(PREFIX):].partition(" ")
            records.append((kind, dict(re.findall(r"(\w+)=(\w+)", fields))))
    return result, records


def of_kind(records, kind):
    return [fields for name, fields in records if name == kind]


def verify(exe, environment):
    """Raise AssertionError when the fixture at exe breaks one rule."""
    result, records = run(exe, environment)
    assert result.returncode == 0 and not result.stderr, (result.returncode, result.stderr[-2000:])
    host, = of_kind(records, "host")
    assert host["invariant"] == "1", "the host has no invariant TSC: the TSC path cannot run here"
    first, = of_kind(records, "first")
    # Calibration: the start read and the 2 ms poll. Then the 30 us sleep.
    assert int(first["ratio"]) > 0 and int(first["qpc"]) >= 3, first
    assert int(first["elapsed_ns"]) >= 30000 - TOLERANCE_NS, first

    # The invariant-TSC path reads no clock for any sleep length, and is never early.
    tsc = of_kind(records, "tsc")
    assert [fields["usec"] for fields in tsc] == [str(usec) for usec in SLEEPS], tsc
    for fields in tsc:
        assert (fields["qpc"], fields["qpf"]) == ("0", "0"), fields
        assert int(fields["elapsed_ns"]) >= int(fields["usec"]) * 1000 - TOLERANCE_NS, fields
        assert int(fields["elapsed_ns"]) < int(fields["usec"]) * 1000 + LOAD_NS, fields

    # The fallback reads its start, then polls; it is never early.
    fallback = of_kind(records, "fallback")
    assert [fields["usec"] for fields in fallback] == [str(usec) for usec in FALLBACK_SLEEPS], fallback
    for fields in fallback:
        assert int(fields["qpc"]) >= 2 and fields["qpf"] == "0", fields
        assert int(fields["elapsed_ns"]) >= int(fields["usec"]) * 1000 - TOLERANCE_NS, fields
        assert int(fields["elapsed_ns"]) < int(fields["usec"]) * 1000 + LOAD_NS, fields

    # The calibration stays.
    later, = of_kind(records, "later")
    assert (later["qpc"], later["qpf"]) == ("0", "0"), later

    # The deadline helpers: one read each.
    deadline, = of_kind(records, "deadline")
    assert (deadline["read"], deadline["future"], deadline["read_again"], deadline["past"]) == \
        ("1", "0", "1", "1"), deadline


def syntax_only(environment, path):
    command = [environment["MV_CLANG"], "/nologo", "/Zs", "/std:c11", "/experimental:c11atomics",
               "/clang:-std=c17", "/D_CRT_SECURE_NO_WARNINGS", "-Wno-everything"]
    command += ["/I" + str(path.parents[2] / part)
                for part in ("include", "libs/video", "runtime/ppu", "runtime/spu", "runtime/memory",
                             "runtime/syscalls", "runtime/platform")]
    command.append(str(path.resolve()))
    result = subprocess.run(command, cwd=ROOT, env=environment, capture_output=True, text=True,
                            errors="replace", timeout=300)
    assert result.returncode == 0, result.stdout + result.stderr


def rejected(action):
    """True when `action` fails an assertion or its fixture does not return."""
    try:
        action()
    except (AssertionError, subprocess.TimeoutExpired):
        return True
    return False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vendor", type=Path, default=ROOT / "vendor/ps3recomp")
    args = parser.parse_args()
    source = (args.vendor / PATH).read_text()
    audit(source)
    environment = project.build_environment()
    # The fixture tests the real-time sleep. The warp adds its anchor read to
    # the first call of a deadline helper.
    environment.pop("GUEST_TIME_WARP", None)
    audit_count = fixture_count = 0
    with tempfile.TemporaryDirectory(prefix="sys-timer-clock-reads-") as directory:
        root = Path(directory)
        verify(build(environment, root / "actual", section_of(source)), environment)
        for name, anchor, replacement in MUTANTS:
            assert source.count(anchor) == 1, (name, anchor)
            changed = source.replace(anchor, replacement)
            by_audit = rejected(lambda: audit(changed))
            by_fixture = rejected(lambda: verify(build(environment, root / name, section_of(changed)),
                                                 environment))
            assert by_audit or by_fixture, "mutant accepted: " + name
            audit_count += by_audit
            fixture_count += by_fixture
    if os.name == "nt":
        syntax_only(environment, args.vendor / PATH)
    print("PASS actual sleep spin: TSC path 0 QPC, fallback start and poll, calibration once, "
          "never early, warp two reads, deadline helpers one read, timebase one read; %d of %d "
          "mutants by the audit, %d by the fixture, syntax-only sys_timer"
          % (audit_count, len(MUTANTS), fixture_count))


if __name__ == "__main__":
    main()
