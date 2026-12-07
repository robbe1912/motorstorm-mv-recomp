#!/usr/bin/env python3
"""Game-free checks for the SPURS lane hold (SPURS_LANE_HOLD=1).

1. Audits the vendor copy and scripts/run.py: the scan of a free lane refuses
   another workload while the rule holds the lane, before the check for
   demand, the coordinator prints the counters after the registry lock, and
   the launcher sets the switch only with --spurs-lane-hold 1 and
   --spurs-wait-priority 1 and records it. Mutants must fail.
2. Compiles the production header with an authored harness: switch value, the
   rule for one to six lanes, counters and the line. Mutants of the header
   must fail.
3. Compiles vendor/ps3recomp/libs/spurs/cellSpurs.c with a syntax-only
   clang-cl pass, with the rule compiled in and with it compiled out.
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

SWITCH = "SPURS_LANE_HOLD"
ARGUMENT = "ap.add_argument('--spurs-lane-hold',"
POP = "env.pop('SPURS_LANE_HOLD',None)"
SET = "if args.spurs_lane_hold=='1':env['SPURS_LANE_HOLD']='1'"
RECORD = "if 'SPURS_LANE_HOLD' in env:record['environment']['SPURS_LANE_HOLD']=env['SPURS_LANE_HOLD']"
# The rule reads the waited workload through the callback of SPURS_WAIT_PRIORITY.
NEEDS = ("if args.spurs_lane_hold=='1' and args.spurs_wait_priority!='1': "
         "raise SystemExit('SPURS lane hold requires --spurs-wait-priority 1')")

PREFIX = "[lane_hold] "
LINE = "[SPURS_LANE_HOLD] "
OFF_VALUES = [None, "0", "true", "11", "1 ", " 1", "01", "on"]
ON_VALUE = "1"
LINES = [LINE + "holds=2 blocked_jobs=1", LINE + "holds=3 blocked_jobs=1", LINE + "holds=3 blocked_jobs=1"]
# With the switch on. Other work on all lanes but one holds the free lane,
# in an instance of six, five, four, three or two lanes.
ON = {"on": "1", "free": "1", "four": "0", "none": "0", "beside": "0", "beside_full": "1",
      "no_wait": "0", "no_wait_here": "0", "lane_without_priority": "0", "one": "0", "two": "1",
      "two_free": "0", "three": "1", "three_one": "0", "four_lanes": "1", "five": "1", "above": "0",
      "held": "6"}
# Without the switch every record is 0.
OFF = dict.fromkeys(ON, "0")

HOLD_BLOCK = ('        if ((int)wid != wanted && spurs_lane_hold(si, wanted, wanted_here)) {\n'
              '            spurs_lane_hold_block();\n'
              '            continue;\n'
              '        }\n')
# Each text must occur in libs/spurs/cellSpurs.c exactly count times.
WIRING = [
    # The header comes after struct SpursInst: the rule reads the lanes of the instance.
    ('#include "spurs_lane_hold.h"', 1),
    ('    int wanted_here = 0;   /* the wanted workload can run on this lane when it has demand */\n', 1),
    # The rule needs the wanted workload of SPURS_WAIT_PRIORITY: the two call sites stay.
    ('spurs_wait_priority_workload(', 2),
    ('    if (wanted >= 0) spurs_wait_priority_wait();\n', 1),
    # The rule comes after the check for demand and before the assignment of
    # the lane: no job and no poll of another workload runs on a held lane.
    # The wanted workload passes.
    ('        if ((int)wid == wanted) wanted_here = 1;', 1),
    ('            continue;\n#if PS3_SPURS_LANE_HOLD\n'
     '        /* SPURS_LANE_HOLD=1: the lane stays free for the wanted workload while\n'
     '         * the other workloads hold the other lanes. No job and no poll of\n'
     '         * another workload runs on it. */\n'
     + HOLD_BLOCK + '#endif\n'
     '        slot->fn = pm->fn; slot->image_id = pm->image_id;\n', 1),
    ('    if (spurs_lane_hold(si, wanted, wanted_here)) spurs_lane_hold_wait();\n', 1),
    ('        ReleaseSRWLockExclusive(&s_workload_registry_lock);\n'
     '        spurs_wait_priority_report(GetTickCount());\n'
     '#if PS3_SPURS_LANE_HOLD\n'
     '        spurs_lane_hold_report(GetTickCount());\n'
     '#endif\n', 1),
    # Each of the five pieces of the rule compiles out with PS3_SPURS_LANE_HOLD=0.
    ('#if PS3_SPURS_LANE_HOLD\n', 5),
]
# Each text must occur in libs/spurs/spurs_lane_hold.h exactly one time.
HEADER_WIRING = [
    ('#ifndef PS3_SPURS_LANE_HOLD\n#define PS3_SPURS_LANE_HOLD 1\n#endif\n', 1),
    ('#if PS3_SPURS_LANE_HOLD\n\n#define SPURS_LANE_HOLD_LINE_MS 1000\n', 1),
    ('static int spurs_lane_hold(struct SpursInst *si, int wanted, int wanted_here)\n', 1),
    ('    if (spurs_lane_hold_on() || now_ms', 0),
]
SOURCE_MUTANTS = [
    # name, text in libs/spurs/cellSpurs.c, replacement
    ('header-not-included', '#include "spurs_lane_hold.h"', '#include "spurs_lane_hold_off.h"'),
    ('hold-check-lost', HOLD_BLOCK,
     '        if ((int)wid != wanted && 0 && spurs_lane_hold(si, wanted, wanted_here)) {\n'
     '            spurs_lane_hold_block();\n'
     '            continue;\n'
     '        }\n'),
    ('waited-workload-held', HOLD_BLOCK,
     '        if (spurs_lane_hold(si, wanted, wanted_here)) {\n'
     '            spurs_lane_hold_block();\n'
     '            continue;\n'
     '        }\n'),
    ('blocks-not-counted', HOLD_BLOCK,
     '        if ((int)wid != wanted && spurs_lane_hold(si, wanted, wanted_here)) {\n'
     '            continue;\n'
     '        }\n'),
    ('eligibility-lost', '        if ((int)wid == wanted) wanted_here = 1;', '        if (0) wanted_here = 1;'),
    ('holds-not-counted', '    if (spurs_lane_hold(si, wanted, wanted_here)) spurs_lane_hold_wait();\n',
     '    (void)spurs_lane_hold(si, wanted, wanted_here);\n'),
    ('report-missing', '        spurs_lane_hold_report(GetTickCount());\n', ''),
    ('report-under-registry-lock',
     '        ReleaseSRWLockExclusive(&s_workload_registry_lock);\n'
     '        spurs_wait_priority_report(GetTickCount());\n',
     '        spurs_wait_priority_report(GetTickCount());\n'
     '        spurs_lane_hold_report(GetTickCount());\n'
     '        ReleaseSRWLockExclusive(&s_workload_registry_lock);\n'),
    ('rule-cannot-compile-out', '#if PS3_SPURS_LANE_HOLD\n    int wanted_here', '#if 1\n    int wanted_here'),
]
HEADER_MUTANTS = [
    # name, text in the header, replacement
    ('switch-any-value', "v = e && e[0] == '1' && !e[1];", 'v = e && e[0];'),
    ('switch-prefix', "v = e && e[0] == '1' && !e[1];", "v = e && e[0] == '1';"),
    ('switch-always-off', "v = e && e[0] == '1' && !e[1];", 'v = 0;'),
    ('lane-without-priority-held', ' || !wanted_here', ''),
    ('waited-lanes-counted', 'others += si->slots[sn].busy && (int)si->slots[sn].wid != wanted;',
     'others += si->slots[sn].busy;'),
    ('limit-too-large', 'return others >= si->nspus - 1;', 'return others >= si->nspus;'),
    ('limit-too-small', 'return others >= si->nspus - 1;', 'return others + 1 >= si->nspus - 1;'),
    ('one-lane-held', ' || si->nspus < 2', ''),
    ('hold-without-wait', ' || wanted < 0', ''),
    ('lanes-above-count-ignored', 'sn < si->nspus; sn++', 'sn < 6; sn++'),
    ('holds-not-counted', '    s_lane_hold_holds++;\n', ''),
    ('blocks-not-counted', '    s_lane_hold_blocked++;\n', ''),
    ('report-each-pass', 'now_ms - s_lane_hold_last_line < SPURS_LANE_HOLD_LINE_MS', '0'),
    ('report-without-switch', '    if (!spurs_lane_hold_on() || now_ms', '    if (now_ms'),
    ('report-one-line-per-two-seconds', '#define SPURS_LANE_HOLD_LINE_MS 1000',
     '#define SPURS_LANE_HOLD_LINE_MS 2000'),
    ('report-counts-swapped',
     '(unsigned long long)s_lane_hold_holds, (unsigned long long)s_lane_hold_blocked);',
     '(unsigned long long)s_lane_hold_blocked, (unsigned long long)s_lane_hold_holds);'),
]


def audit(source, header, launcher):
    """Raise AssertionError when the scan, the header or the launcher is not wired."""
    for text in (ARGUMENT, POP, SET, RECORD, NEEDS):
        assert launcher.count(text) == 1, "the launcher has one line: " + text
    assert launcher.index(POP) < launcher.index(SET) < launcher.index(RECORD), "the launcher clears, sets, records"
    assert launcher.index(ARGUMENT) < launcher.index(NEEDS), "the option comes before its check"
    for text, count in WIRING:
        assert source.count(text) == count, (count, source.count(text), text[:70])
    for text, count in HEADER_WIRING:
        assert header.count(text) == count, (count, header.count(text), text[:70])


def build(environment, work, header, harness):
    """Compile the harness with `header` in a tree that has the layout of the vendor copy."""
    (work / "tests").mkdir(parents=True, exist_ok=True)
    (work / "libs/spurs").mkdir(parents=True, exist_ok=True)
    (work / "libs/spurs/spurs_lane_hold.h").write_text(header)
    source = work / "tests" / harness.name
    source.write_text(harness.read_text())
    exe = work / "harness.exe"
    command = [environment["MV_CLANG"], "/nologo", "/O2", "/clang:-Wno-everything", str(source),
               "/Fo" + str(work) + os.sep, "/Fe" + str(exe)]
    result = subprocess.run(command, cwd=work, env=environment, capture_output=True, text=True,
                            errors="replace", timeout=300)
    assert result.returncode == 0, result.stdout + result.stderr
    return exe


def run(exe, environment, value):
    """Return the harness result for one value of the switch, None for unset, and its records."""
    variables = {key: item for key, item in environment.items() if key != SWITCH}
    if value is not None:
        variables[SWITCH] = value
    result = subprocess.run([str(exe)], capture_output=True, text=True, env=variables, timeout=30,
                            errors="replace")
    records = {}
    for line in result.stdout.splitlines():
        if line.startswith(PREFIX):
            records.update(dict(re.findall(r"(\w+)=(-?\w+)", line[len(PREFIX):])))
    lines = [line for line in result.stderr.splitlines() if line.startswith(LINE)]
    return result, records, lines


def verify(exe, environment):
    """Raise AssertionError when the harness at exe breaks one rule."""
    for value in OFF_VALUES:
        result, records, lines = run(exe, environment, value)
        assert result.returncode == 0 and not result.stderr, (value, result.stderr[-2000:])
        # The rule holds nothing without the switch, and nothing prints.
        assert records == OFF, (value, records)
    result, records, lines = run(exe, environment, ON_VALUE)
    assert result.returncode == 0, (result.returncode, result.stderr[-2000:])
    assert records == ON, records
    # The counters print at most one line per second, and only with the switch.
    assert lines == LINES, lines
    assert [line for line in result.stderr.splitlines() if not line.startswith(LINE)] == [], result.stderr


def syntax_only(environment, path, defines=()):
    command = [environment["MV_CLANG"], "/nologo", "/Zs", "/std:c11", "/experimental:c11atomics",
               "/clang:-std=c17", "/D_CRT_SECURE_NO_WARNINGS", "-Wno-everything", *defines]
    command += ["/I" + str(path.parents[2] / part)
                for part in ("include", "libs/video", "runtime/ppu", "runtime/spu", "runtime/memory",
                             "runtime/syscalls", "runtime/platform")]
    command.append(str(path.resolve()))
    result = subprocess.run(command, cwd=ROOT, env=environment, capture_output=True, text=True,
                            errors="replace", timeout=300)
    assert result.returncode == 0, result.stdout + result.stderr


def object_file(environment, source, work, defines=()):
    """Compile one cellSpurs.c to an object file, with the include paths of the production build."""
    work.mkdir(parents=True, exist_ok=True)
    command = [environment["MV_CLANG"], "/nologo", "/O2", "/DNDEBUG", "/experimental:c11atomics",
               "/clang:-std=c17", "/D_CRT_SECURE_NO_WARNINGS", "-Wno-everything", *defines, "/c"]
    command += ["/I" + str(ROOT / "vendor/ps3recomp" / part)
                for part in ("include", "libs/video", "libs/spurs", "runtime/ppu", "runtime/spu",
                             "runtime/memory", "runtime/syscalls", "runtime/platform")]
    command += ["/Fo" + str(work / "cellSpurs.obj"), str(source.resolve())]
    result = subprocess.run(command, cwd=work, env=environment, capture_output=True, text=True,
                            errors="replace", timeout=600)
    assert result.returncode == 0, result.stdout + result.stderr
    # A COFF object starts with the time of its compile: bytes 4 to 7 differ.
    data = (work / "cellSpurs.obj").read_bytes()
    return data[:4] + b"\0\0\0\0" + data[8:]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vendor", type=Path, default=ROOT / "vendor/ps3recomp")
    parser.add_argument("--launcher", type=Path, default=ROOT / "scripts/run.py")
    parser.add_argument("--harness", type=Path, default=ROOT / "scripts/fixtures/spurs_lane_hold_harness.c")
    parser.add_argument("--base", type=Path,
                        help="cellSpurs.c of a revision without the rule: its object must equal the "
                             "object of this tree with the rule compiled out")
    args = parser.parse_args()
    spurs = args.vendor / "libs/spurs"
    launcher = args.launcher.read_text()
    source = (spurs / "cellSpurs.c").read_text()
    header = (spurs / "spurs_lane_hold.h").read_text()
    audit(source, header, launcher)
    lines = (ARGUMENT, POP, SET, RECORD, NEEDS)
    mutants = [launcher.replace(line, "", 1) for line in lines]
    mutants.append(launcher.replace("if args.spurs_lane_hold=='1':env[", "if True:env[", 1))
    mutants.append(launcher.replace("args.spurs_wait_priority!='1'", "args.spurs_wait_priority=='1'", 1))
    for index, changed in enumerate(mutants):
        try:
            audit(source, header, changed)
        except AssertionError:
            pass
        else:
            raise AssertionError("launcher mutant %d accepted" % index)
    for name, before, after in SOURCE_MUTANTS:
        assert source.count(before) == 1, (name, before)
        try:
            audit(source.replace(before, after), header, launcher)
        except AssertionError:
            pass
        else:
            raise AssertionError("source mutant accepted: " + name)
    environment = project.build_environment()
    with tempfile.TemporaryDirectory(prefix="spurs-lane-hold-") as directory:
        root = Path(directory)
        verify(build(environment, root / "actual", header, args.harness), environment)
        for name, anchor, replacement in HEADER_MUTANTS:
            try:
                verify(build(environment, root / name, header.replace(anchor, replacement), args.harness),
                       environment)
            except AssertionError:
                pass
            else:
                raise AssertionError("header mutant accepted: " + name)
        compiled_out = ("/DPS3_SPURS_LANE_HOLD=0",)
        if os.name == "nt":
            syntax_only(environment, spurs / "cellSpurs.c")
            syntax_only(environment, spurs / "cellSpurs.c", compiled_out)
        if args.base is not None:
            # Without the rule compiled in, the production unit is the unit of the base revision.
            # Both texts compile from one path with one line ending, so that only the rule can differ.
            unit = root / "libs/spurs/cellSpurs.c"
            unit.parent.mkdir(parents=True)
            unit.write_text((spurs / "cellSpurs.c").read_text(), newline="\n")
            actual = object_file(environment, unit, root / "compiled-out", compiled_out)
            unit.write_text(args.base.read_text(), newline="\n")
            base = object_file(environment, unit, root / "base")
            assert actual == base, "the object with the rule compiled out differs from the base object"
    print("PASS actual lane hold: switch, held lane for one to six lanes, counters, scan wiring, "
          "launcher, %d launcher, %d source and %d header mutants rejected%s%s"
          % (len(mutants), len(SOURCE_MUTANTS), len(HEADER_MUTANTS),
             ", syntax-only cellSpurs with the rule compiled in and compiled out" if os.name == "nt" else "",
             ", object equal to the base with the rule compiled out" if args.base is not None else ""))


if __name__ == "__main__":
    main()
