#!/usr/bin/env python3
"""Game-free checks for the pinned guest time base (PS3_TIMEBASE_PIN).

vendor/ps3recomp/runtime/syscalls/sys_timer.c holds the guest clock
(ppu_timebase_now: every lifted mftb site reads it). With PS3_TIMEBASE_PIN=1
a read before the first guest frame returns LV2_TIMEBASE_PIN_BASE. A title
that seeds from the clock in main then gets the same seed in every run. The
host frame clock reports each guest frame it takes for present with
lv2_timebase_frame(), from cellGcm_take_flip_pending_synced in
vendor/ps3recomp/libs/video/cellGcmSys.c. The first read after that frame
anchors the host clock and prints one line. A later read returns the base
plus the host time since that anchor. Off: the host clock.

1. Audits the pin block of sys_timer.c, the header and the hook call: the
   block reads the switch once, the guest clock reads one
   QueryPerformanceCounter, the header declares the hook, and
   cellGcm_take_flip_pending_synced calls the hook once, after the take.
   Mutants must fail.
2. Compiles the block with a fixture that redirects the host clock
   (QueryPerformanceCounter on Windows, clock_gettime on other systems).
   Every mode is its own process with a controlled environment and its own
   host clock. On, in two instances with different host clocks: the same
   values, the base before the first frame, a value that grows with the host
   clock after the frame, a base that is not 0 with a low word that is not 0,
   and one line at the first read after the frame. Off (unset, 0, another
   value): the host clock and no line. Mutants must fail.
3. Compiles sys_timer.c with a syntax-only pass.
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
HEADER = "runtime/syscalls/sys_timer.h"
GCM = "libs/video/cellGcmSys.c"
SWITCH = "PS3_TIMEBASE_PIN"
LINE = "[TIMEBASE_PIN] "
PREFIX = "[TIMEBASE_PIN_FIXTURE] "

# The pin block of sys_timer.c runs from its comment to the next function of
# the file. Each text must occur in sys_timer.c exactly once.
START = "/* PS3_TIMEBASE_PIN=1: the guest clock returns LV2_TIMEBASE_PIN_BASE"
END = "static void write_be32("
SWITCH_READ = 'getenv("' + SWITCH + '")'
ANCHOR = "    if (!t0) t0 = now.QuadPart;   /* benign race: same anchor either way */"
# The host takes a guest frame for present in this function of cellGcmSys.c.
TAKE = "int cellGcm_take_flip_pending_synced(void)"
PEEK = "int cellGcm_peek_flip_pending_synced(void)"
HOOK_CALL = "    lv2_timebase_frame();"
HOOK_TAKE = "if (!atomic_exchange(&s_flip_pending, 0)) {"
HOOK_DECLARE = "void lv2_timebase_frame(void);"

FREQ = 79800000          # PS3_TIMEBASE_FREQ, sys_timer.h
# The host clock of an instance at its start, in seconds.
START_A = 12345
START_B = 987654321
# The modes. The environment holds the switch value of the mode.
ON_A = ("on_a", {SWITCH: "1"}, START_A)
ON_B = ("on_b", {SWITCH: "1"}, START_B)
OFF_UNSET = ("off_unset", {}, START_A)
OFF_ZERO = ("off_zero", {SWITCH: "0"}, START_A)
OFF_TEXT = ("off_text", {SWITCH: "on"}, START_A)
MODES = (ON_A, ON_B, OFF_UNSET, OFF_ZERO, OFF_TEXT)

# One mutant per rule: name, text to replace, replacement. Each is applied to
# the pristine source. The sys_timer.c mutants are in platform-independent
# text, so the fixture rejects them on every system.
MUTANTS = [
    # The base must be off by default.
    ("pin-on-by-default",
     "    state = (e && e[0] == '1' && e[1] == '\\0') ? 1 : 0;",
     "    state = (e && e[0] == '1' && e[1] == '\\0') ? 1 : 1;"),
    # Only the value 1 pins.
    ("pin-any-value",
     "    state = (e && e[0] == '1' && e[1] == '\\0') ? 1 : 0;",
     "    state = e && e[0] ? 1 : 0;"),
    # The base is never 0.
    ("base-zero",
     "#define LV2_TIMEBASE_PIN_BASE  (1ull * PS3_TIMEBASE_FREQ)",
     "#define LV2_TIMEBASE_PIN_BASE  (0ull * PS3_TIMEBASE_FREQ)"),
    # The base does not stay fixed after the first frame.
    ("base-stays-fixed",
     "    return since;",
     "    return host;"),
    # The first frame starts the clock.
    ("frame-ignored",
     "    if (pin && !atomic_load(&s_timebase_frame)) return LV2_TIMEBASE_PIN_BASE;",
     "    if (pin) return LV2_TIMEBASE_PIN_BASE;"),
    # One line, at the first read after the frame.
    ("line-every-read",
     '        fprintf(stderr, "[TIMEBASE_PIN] PS3_TIMEBASE_PIN=1 base=%llu\\n", (unsigned long long)LV2_TIMEBASE_PIN_BASE);\n'
     "    }\n"
     "    return since;",
     "    }\n"
     '    fprintf(stderr, "[TIMEBASE_PIN] PS3_TIMEBASE_PIN=1 base=%llu\\n", (unsigned long long)LV2_TIMEBASE_PIN_BASE);\n'
     "    return since;"),
    ("line-never",
     '        fprintf(stderr, "[TIMEBASE_PIN] PS3_TIMEBASE_PIN=1 base=%llu\\n", (unsigned long long)LV2_TIMEBASE_PIN_BASE);\n',
     ""),
    # The guest clock reads one host clock per call.
    ("extra-clock-read",
     ANCHOR,
     "    QueryPerformanceCounter(&now);\n" + ANCHOR),
]
# Mutants of the hook call in cellGcmSys.c. The audit rejects them; the
# fixture does not compile cellGcmSys.c.
GCM_MUTANTS = [
    ("hook-removed", HOOK_CALL + "\n", ""),
]

# The pin block of sys_timer.c is inserted at BLOCK. The host clock is a
# counter that only the fixture moves.
FIXTURE = r'''
#ifdef _WIN32
#include <windows.h>
#else
#include <time.h>
#endif
#include <stdio.h>
#include <stdint.h>
#include <stdatomic.h>
#include <stdlib.h>

#ifdef _WIN32
#define TICKS_PER_SECOND 10000000ull      /* QPC ticks of 100 ns */
static uint64_t g_host;
/* The clock statics of sys_timer.c. In the file they are above the pin block. */
static LARGE_INTEGER s_qpc_freq;
static int s_qpc_init;
static void ensure_qpc_init(void) { s_qpc_init = 1; s_qpc_freq.QuadPart = (LONGLONG)TICKS_PER_SECOND; }
static BOOL WINAPI fixture_qpc(LARGE_INTEGER* out) { out->QuadPart = (LONGLONG)g_host; return TRUE; }
#define QueryPerformanceCounter(p) fixture_qpc(p)
#else
#define TICKS_PER_SECOND 1000000000ull   /* CLOCK_MONOTONIC: nanoseconds */
static uint64_t g_host;
static int fixture_clock_gettime(clockid_t clock, struct timespec* ts)
{
    (void)clock;
    ts->tv_sec = (time_t)(g_host / TICKS_PER_SECOND);
    ts->tv_nsec = (long)(g_host % TICKS_PER_SECOND);
    return 0;
}
#define clock_gettime(c, t) fixture_clock_gettime(c, t)
#endif

#define PS3_TIMEBASE_FREQ 79800000ULL     /* sys_timer.h */
/* ---- the pin block of sys_timer.c ---- */
@BLOCK@
/* ---- end of the pin block ---- */

#define PREFIX "[TIMEBASE_PIN_FIXTURE] "

/* Moves the host clock and reads the guest clock. n is the number of the read. */
static void read_clock(int n, uint64_t seconds)
{
    g_host += seconds * TICKS_PER_SECOND;
    uint64_t value = ppu_timebase_now();
    printf(PREFIX "read n=%d host=%llu value=%llu\n", n, (unsigned long long)g_host,
           (unsigned long long)value);
}

int main(int argc, char** argv)
{
    if (argc != 2) return 2;
    g_host = strtoull(argv[1], NULL, 10) * TICKS_PER_SECOND;
    printf(PREFIX "host ticks_per_s=%llu base=%llu low=%u\n", (unsigned long long)TICKS_PER_SECOND,
           (unsigned long long)LV2_TIMEBASE_PIN_BASE,
           (unsigned)(LV2_TIMEBASE_PIN_BASE & 0xffffffffull));
    /* The seed read of a title in main: before the first guest frame. */
    read_clock(1, 0);
    read_clock(2, 2);
    lv2_timebase_frame();      /* the host takes the first guest frame */
    read_clock(3, 3);          /* the first read after the frame */
    read_clock(4, 1);
    lv2_timebase_frame();      /* a later frame: the clock keeps its anchor */
    read_clock(5, 1);
    g_host += TICKS_PER_SECOND / 1000000ull;   /* one microsecond */
    read_clock(6, 0);
    return 0;
}
'''


def index_of(text, needle):
    """The offset of `needle` in `text`, or AssertionError."""
    assert needle in text, "missing: " + needle[:60]
    return text.index(needle)


def block_of(source):
    """The pin block of sys_timer.c: the switch state, the hook and the guest clock."""
    assert source.count(START) == 1, ("pin block start", source.count(START))
    return source[index_of(source, START):index_of(source, END)]


def audit(source, header, gcm):
    """Raise AssertionError when the pin block, the header or the hook call breaks one rule."""
    block = block_of(source)
    clock = block[index_of(block, "uint64_t ppu_timebase_now(void)"):]
    assert clock.count("QueryPerformanceCounter") == 1, "the guest timebase reads one QPC"
    assert clock.count("clock_gettime") == 1, "the guest timebase reads one monotonic clock"
    assert block.count(SWITCH_READ) == 1, "the pin block reads the switch once"
    assert block.count("#define LV2_TIMEBASE_PIN_BASE ") == 1, "one base"
    assert index_of(block, "static int timebase_pinned(void)") < index_of(block, "void lv2_timebase_frame(void)") \
        < index_of(block, "uint64_t ppu_timebase_now(void)"), "state, hook, then the guest clock"
    assert header.count(HOOK_DECLARE) == 1, "sys_timer.h declares the hook once"
    assert gcm.count(TAKE) == 1 and gcm.count(PEEK) == 1, "one take, one peek"
    take = gcm[index_of(gcm, TAKE):index_of(gcm, PEEK)]
    assert take.count(HOOK_CALL) == 1, "the take calls the hook once"
    assert index_of(take, HOOK_CALL) > index_of(take, HOOK_TAKE), "the hook call is after the take"


def compiler(environment):
    """The compile command of the fixture: clang-cl of the VS environment, else the system cc."""
    if "MV_CLANG" in environment:
        return [environment["MV_CLANG"], "/nologo", "/O2", "/std:c11", "/experimental:c11atomics",
                "/clang:-std=c17", "/clang:-Wno-everything", "/D_CRT_SECURE_NO_WARNINGS"]
    return ["cc", "-std=gnu17", "-O2", "-w"]


def build(environment, work, block):
    """Compile the fixture with `block` in place of its pin block. Return the exe."""
    work.mkdir(parents=True, exist_ok=True)
    source = work / "harness.c"
    source.write_text(FIXTURE.replace("@BLOCK@", block))
    exe = work / ("harness.exe" if os.name == "nt" else "harness")
    command = compiler(environment)
    if os.name == "nt":
        command += [str(source), "/Fo" + str(work) + os.sep, "/Fe" + str(exe)]
    else:
        command += [str(source), "-o", str(exe)]
    result = subprocess.run(command, cwd=work, env=environment, capture_output=True, text=True,
                            errors="replace", timeout=300)
    assert result.returncode == 0, result.stdout + result.stderr
    return exe


def run_mode(exe, environment, mode):
    """Run one mode of the fixture. Return (records by kind, switch lines of stderr)."""
    name, switch, start = mode
    env = {k: v for k, v in environment.items() if k != SWITCH}
    env.update(switch)
    result = subprocess.run([str(exe), str(start)], capture_output=True, text=True, env=env, timeout=60)
    assert result.returncode == 0, (name, result.returncode, result.stderr[-2000:])
    assert all(line.startswith(LINE) for line in result.stderr.splitlines()), (name, result.stderr[-2000:])
    records = {}
    for line in result.stdout.splitlines():
        if line.startswith(PREFIX):
            kind, _, fields = line[len(PREFIX):].partition(" ")
            records.setdefault(kind, []).append(dict(re.findall(r"(\w+)=(\w+)", fields)))
    return records, [line for line in result.stderr.splitlines() if line.startswith(LINE)]


def verify_modes(runs):
    """Raise AssertionError when the runs of the five modes break one rule.

    runs maps the mode name to (records, switch lines).
    """
    on_a, on_b = runs["on_a"], runs["on_b"]
    host_a, = on_a[0]["host"]
    host_b, = on_b[0]["host"]
    ticks = int(host_a["ticks_per_s"])
    assert int(host_b["ticks_per_s"]) == ticks, "one host clock unit"
    base = int(host_a["base"])
    # (d) The base is never 0, and its low word is not 0: GetHiResTime_Ticks
    # of MotorStorm reads again while the low word is 0.
    assert base != 0 and int(host_a["low"]) != 0, ("base is 0", host_a)
    assert int(host_b["base"]) == base, "one base"
    freq = FREQ
    micro = freq * (ticks // 1000000) // ticks     # the time base ticks of one microsecond
    assert micro > 0, ticks
    values = {}
    for name in ("on_a", "on_b"):
        records, lines = runs[name]
        reads = records["read"]
        assert [fields["n"] for fields in reads] == [str(n) for n in range(1, 7)], (name, reads)
        values[name] = [int(fields["value"]) for fields in reads]
        hosts = [int(fields["host"]) for fields in reads]
        # The fixture moved the host clock: 3 s, 6 s, 7 s, 8 s and one microsecond past the start.
        start = START_A if name == "on_a" else START_B
        assert hosts[:5] == [(start + past) * ticks for past in (0, 2, 5, 6, 7)], (name, hosts)
        assert hosts[5] == hosts[4] + ticks // 1000000, (name, hosts)
        # (a) The base before the first frame and at the first read after it. (c) The value
        # grows with the host clock after the frame. A later frame keeps the anchor.
        assert values[name][:3] == [base] * 3, ("the base until the first frame", name, values[name])
        assert values[name][3:5] == [base + freq, base + 2 * freq], ("the clock moves after the frame", name, values[name])
        assert values[name][5] == base + 2 * freq + micro, ("the clock grows with time", name, values[name])
        # One line at the first read after the frame: the switch name and the base.
        assert lines == ["[TIMEBASE_PIN] PS3_TIMEBASE_PIN=1 base=%d" % base], ("one line", name, lines)
    # (a) Two instances with different host clocks give the same values.
    assert [int(r["host"]) for r in on_a[0]["read"]] != [int(r["host"]) for r in on_b[0]["read"]], "the host clocks differ"
    assert values["on_a"] == values["on_b"], ("the same values for different host clocks", values)
    # (b) Off: the value is the host clock, and the switch prints no line.
    for name in ("off_unset", "off_zero", "off_text"):
        records, lines = runs[name]
        values[name] = [int(fields["value"]) for fields in records["read"]]
        steps = [b - a for a, b in zip(values[name], values[name][1:])]
        assert steps == [2 * freq, 3 * freq, freq, freq, micro], ("the host clock", name, values[name])
        assert lines == [], ("no line", name, lines)


def verify(source, environment, work):
    """Build the fixture on `source` and run the five modes. Raise AssertionError on a rule break."""
    exe = build(environment, work, block_of(source))
    verify_modes({mode[0]: run_mode(exe, environment, mode) for mode in MODES})


def syntax_only(environment, path):
    """Compile sys_timer.c with a syntax-only pass. On Linux the pass has the warning
    flags of the build (vendor/ps3recomp/CMakeLists.txt), and the pin block must not warn."""
    include = "/I" if os.name == "nt" else "-I"
    if os.name == "nt":
        command = compiler(environment) + ["/Zs", "-Wno-everything"]
    else:
        command = ["cc", "-std=gnu17", "-fsyntax-only", "-Wall", "-Wextra", "-Wno-unused-parameter"]
    for part in ("include", "libs/video", "runtime/ppu", "runtime/spu", "runtime/memory",
                 "runtime/syscalls", "runtime/platform"):
        command += [include + str(path.parents[2] / part)]
    command.append(str(path.resolve()))
    result = subprocess.run(command, cwd=ROOT, env=environment, capture_output=True, text=True,
                            errors="replace", timeout=300)
    assert result.returncode == 0, result.stdout + result.stderr
    if os.name != "nt":
        text = path.read_text()
        first = text[:index_of(text, START)].count("\n") + 1
        last = text[:index_of(text, END)].count("\n") + 1
        lines = [int(n) for n in re.findall(re.escape(path.name) + r":(\d+):", result.stderr)]
        assert not [n for n in lines if first <= n <= last], ("the pin block warns", result.stderr[-2000:])


def rejected(action):
    """None when `action` passes, else the first line of the rule that it breaks."""
    try:
        action()
    except AssertionError as exc:
        return str(exc.args[0] if exc.args else "assertion").splitlines()[0][:100]
    except subprocess.TimeoutExpired:
        return "the fixture did not return"
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vendor", type=Path, default=ROOT / "vendor/ps3recomp")
    args = parser.parse_args()
    source = (args.vendor / PATH).read_text()
    header = (args.vendor / HEADER).read_text()
    gcm = (args.vendor / GCM).read_text()
    environment = project.build_environment()
    audit(source, header, gcm)
    verify(source, environment, Path(tempfile.mkdtemp(prefix="timebase-pin-")) / "actual")
    by_audit = by_fixture = 0
    for name, old, new in MUTANTS:
        assert source.count(old) == 1, (name, old)
        changed = source.replace(old, new)
        work = Path(tempfile.mkdtemp(prefix="timebase-pin-")) / name
        audited = rejected(lambda: audit(changed, header, gcm))
        fixed = rejected(lambda: verify(changed, environment, work))
        assert audited or fixed, "mutant accepted: " + name
        by_audit += audited is not None
        by_fixture += fixed is not None
        print("mutant %s: rejected by %s" % (name, "; ".join(
            "%s (%s)" % (part, why) for part, why in (("the audit", audited), ("the fixture", fixed)) if why is not None)
            or "nothing"))
    for name, old, new in GCM_MUTANTS:
        assert gcm.count(old) == 1, (name, old)
        why = rejected(lambda: audit(source, header, gcm.replace(old, new)))
        assert why is not None, "mutant accepted: " + name
        by_audit += 1
        print("mutant %s: rejected by the audit (%s)" % (name, why))
    syntax_only(environment, args.vendor / PATH)
    print("PASS pinned guest time base: base until the first guest frame, one line, the clock moves "
          "on; off: the host clock; %d of %d mutants by the audit, %d by the fixture, syntax-only "
          "sys_timer.c" % (by_audit, len(MUTANTS) + len(GCM_MUTANTS), by_fixture))


if __name__ == "__main__":
    main()
