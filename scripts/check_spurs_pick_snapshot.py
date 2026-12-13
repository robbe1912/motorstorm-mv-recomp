#!/usr/bin/env python3
"""Check the SPURS pick snapshot scan against the old scan.

1. Audits vendor/ps3recomp/libs/spurs/cellSpurs.c. The two scans, the two switches, the cache
   of the wanted workload with the epoch of the workload registry, and the coordinator pass
   that plans the picks without the registry lock occur once each. The snapshot scan reads no
   guest memory. Mutants must fail.
2. Compiles the production cellSpurs.c with scripts/fixtures/spurs_pick_snapshot.c. The picks,
   the cursor, the contention, the backoff, the signal bits and the SPURS_WAIT_PRIORITY
   counters of the snapshot pass, of one snapshot by lane, and of the old scan must equal a
   reference of the old scan on 33 table states and on 100000 random states, with
   SPURS_PICK_SNAPSHOT unset, 1 and 0. SPURS_PICK_STATS=1 prints one line for 512 passes.
   Mutants of the scan must fail.
--time also prints the median microseconds of a pass: the old scan against the snapshot scan.
No game input; no performance claim."""
import argparse
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from project import ROOT, build_environment  # noqa: E402
from check_spurs_wakes import compile_fixture  # noqa: E402

STATS_LINE = re.compile(r"^\[SPURS_PICK\] passes=(\d+) snapshot_us=(\d+) scan_us=(\d+) "
                        r"picks=(\d+) none=(\d+)$", re.M)
TIME_LINE = re.compile(r"^TIME (\S+) +old_us=(\d+\.\d+) snapshot_us=(\d+\.\d+)$", re.M)
ROWS = "PASS 33 rows of the state table: 16 workloads, 6 lanes"
RANDOM = "PASS 100000 random states"
# The table, then the random states. The fixture argument is the expected value of the switch.
RUNS = [({}, "1"), ({"SPURS_PICK_SNAPSHOT": "1"}, "1"), ({"SPURS_PICK_SNAPSHOT": "0"}, "0")]

# Each text must occur in libs/spurs/cellSpurs.c exactly count times.
WIRING = [
    # The header keeps its scan of the job lists under the name of the cache.
    ('#define spurs_wait_priority_workload spurs_wait_priority_workload_scan\n', 1),
    ('#include "spurs_wait_priority.h"', 1),
    ('#undef spurs_wait_priority_workload\n', 1),
    ('    u32 wanted_epoch;\n    int wanted_wid;\n    u64 wanted_list;\n', 1),
    ('static u32 s_workload_registry_epoch;\n', 1),
    # Add workload, remove workload, retire instance: each change of the registry.
    ('s_workload_registry_epoch++;\n', 3),
    # The two switches.
    ('getenv("SPURS_PICK_SNAPSHOT")', 1),
    ('getenv("SPURS_PICK_STATS")', 1),
    # The snapshot pass of the coordinator plans the picks without the registry lock.
    ('        if (free_lanes && spurs_pick_snapshot_on()) {\n', 1),
    ('            spurs_snapshot(si, &snap, free_lanes);\n'
     '            ReleaseSRWLockExclusive(&s_workload_registry_lock);\n', 1),
    ('                if (spurs_pick(si, slot, wanted, mode, &snap\n', 1),
    ('            spurs_pick_pass_end(&snap);\n'
     '            AcquireSRWLockExclusive(&s_workload_registry_lock);\n', 1),
    ('                    spurs_consume_snap(si, &si->slots[sn], &snap, wanted\n', 1),
    # The old scan of the coordinator and the self-pick of a worker consume under the lock.
    ('                if (spurs_pick(si, slot, wanted, mode, NULL\n', 1),
    ('                const int got = spurs_pick(si, slot, wanted, SPURS_PICK_SELF, NULL\n', 1),
]
# The functions in this order: the helper, the snapshot, the scan, the consume, the old scan,
# the entry point of the two scans, the cache.
ORDER = [
    "static int spurs_pick_deferred(",
    "static void spurs_snapshot(",
    "static void spurs_scan_snapshot(",
    "static int spurs_consume(",
    "static int spurs_pick_legacy(",
    "static int spurs_pick(struct SpursInst* si, struct SpursPmSlot* slot, int wanted, int mode,\n",
    "static int spurs_wait_priority_workload(uint64_t list, spurs_wait_priority_data_fn data, void *ctx)\n",
]
NO_GUEST_READ = ("static void spurs_scan_snapshot(", "static void spurs_pick_pass_end(")
# name, text in libs/spurs/cellSpurs.c, replacement, number of occurrences of the text
SOURCE_MUTANTS = [
    ("cache-of-no-instance", "    u32 wanted_epoch;\n    int wanted_wid;\n    u64 wanted_list;\n", "", 1),
    ("registry-has-no-epoch", "s_workload_registry_epoch++;\n", "", 3),
    ("add-workload-keeps-cache",
     "            s_workloads[i].readyCount = 0;\n            s_workload_registry_epoch++;\n",
     "            s_workloads[i].readyCount = 0;\n", 1),
    ("remove-workload-keeps-cache",
     "    s_workloads[wid].in_use = 0;\n    s_workload_registry_epoch++;\n",
     "    s_workloads[wid].in_use = 0;\n", 1),
    ("coordinator-never-snapshots",
     "        if (free_lanes && spurs_pick_snapshot_on()) {\n", "        if (0) {\n", 1),
    ("scans-under-registry-lock",
     "            spurs_snapshot(si, &snap, free_lanes);\n"
     "            ReleaseSRWLockExclusive(&s_workload_registry_lock);\n",
     "            spurs_snapshot(si, &snap, free_lanes);\n", 1),
    ("consume-outside-registry-lock",
     "            spurs_pick_pass_end(&snap);\n"
     "            AcquireSRWLockExclusive(&s_workload_registry_lock);\n",
     "            spurs_pick_pass_end(&snap);\n", 1),
    ("self-pick-missing",
     "                const int got = spurs_pick(si, slot, wanted, SPURS_PICK_SELF, NULL\n", "", 1),
    ("snapshot-reads-in-scan",
     "        if (!(s->lanes[wid] & (1u << sn)))\n", "        if (!vm_read8(0))\n", 1),
]
# name, text, replacement, fixture arguments, environment, text of the failure on stderr
SCAN_MUTANTS = [
    ("snapshot-signal-not-cleared",
     "        s->signal &= ~(0x8000u >> wid);\n", "", ["1"], {}, "FAIL signal-one-lane"),
    ("snapshot-order-wanted-last",
     "        int at = spurs_wait_priority_at(wanted, &cursor, checked);\n",
     "        int at = spurs_wait_priority_at(-1, &cursor, checked);\n", ["1"], {}, "FAIL wanted-first"),
    ("snapshot-ignores-lane-priority",
     "        if (!(s->lanes[wid] & (1u << sn)))\n"
     "            continue; /* priority zero makes this physical lane ineligible */\n",
     "", ["1"], {}, "FAIL priority-zero-lanes"),
    ("snapshot-ignores-contention",
     "        u32 maxcont = s->maxcont[wid];\n"
     "        if (!maxcont || si->active[wid] >= maxcont) continue;\n",
     "        u32 maxcont = s->maxcont[wid];\n        if (!maxcont) continue;\n",
     ["1"], {}, "FAIL kick-one-lane"),
    ("snapshot-unkicked-admitted",
     "        if (spurs_pick_deferred(si, wid, kicked, mode)) continue;\n"
     "        si->active[wid]++;\n        s->signal",
     "        if (spurs_pick_deferred(si, wid, 1, mode)) continue;\n"
     "        si->active[wid]++;\n        s->signal",
     ["1"], {}, "FAIL kick-nothing"),
    ("snapshot-backoff-kept",
     "        int kicked = s->ready[wid] || (s->signal & (0x8000u >> wid));\n"
     "        if (kicked) si->idle[wid] = 0;\n",
     "        int kicked = s->ready[wid] || (s->signal & (0x8000u >> wid));\n",
     ["1"], {}, "FAIL self-signal-then-idle"),
    ("snapshot-cursor-not-stored",
     "    si->cursor = cursor;\n    if (s->t1) {\n", "    if (s->t1) {\n", ["1"], {}, "FAIL kick-one-lane"),
    ("snapshot-workload-of-other-instance",
     "        if (!s_workloads[wid].in_use || s_workloads[wid].spurs_ea != ea) continue;\n"
     "        s->listed[wid] = 1;\n",
     "        if (!s_workloads[wid].in_use) continue;\n        s->listed[wid] = 1;\n",
     ["1"], {}, "FAIL kick-round-robin"),
    ("snapshot-policy-not-lifted",
     "        if (!s->fn[wid]) continue;\n", "", ["1"], {}, "FAIL not-lifted"),
    ("wanted-cache-stale",
     "    if (si && si->wanted_epoch == epoch && si->wanted_list == list)\n",
     "    if (si && si->wanted_list == list)\n", ["1"], {}, "FAIL random state"),
    ("switch-zero-ignored",
     "        r = !(e && e[0] == '0' && e[1] == '\\0');\n", "        (void)e; r = 1;\n", ["0"], {},
     "spurs_pick_snapshot_on() == expected"),
    ("stats-line-missing",
     "    if (s->t1) spurs_pick_report();\n",
     "    if (s->t1 && s->pick[0] < -1) spurs_pick_report();\n", ["1", "stats"],
     {"SPURS_PICK_STATS": "1"}, "s_pick_none == 0"),
]


def body(source, start, end):
    """The text of one function: from its signature to the start of the next function."""
    first = source.index(start)
    return source[first:source.index(end, first)]


def audit(source):
    for text, count in WIRING:
        assert source.count(text) == count, f"{text!r} occurs {source.count(text)} times, expected {count}"
    positions = [source.index(name) for name in ORDER]
    assert positions == sorted(positions), "the functions of the pick are not in order"
    scan = body(source, *NO_GUEST_READ)
    assert "vm_read" not in scan and "vm_base" not in scan, "the snapshot scan reads guest memory"


def rejects(check, text):
    try:
        check(text)
    except AssertionError:
        return True
    return False


def run_fixture(exe, env, arguments, extra_env):
    run_env = dict(env)
    run_env.update(extra_env)
    result = subprocess.run([str(exe), *arguments], env=run_env, cwd=exe.parent,
                            capture_output=True, text=True, timeout=120)
    (exe.parent / ("run-" + "-".join(arguments) + ".log")).write_text(
        result.stdout + result.stderr, encoding="utf-8")
    return result


def verify(exe, env):
    """The production runs. Returns the fields of the stats line."""
    for settings, switch in RUNS:
        ran = run_fixture(exe, env, [switch], {"SPURS_WAIT_PRIORITY": "1", **settings})
        assert (ran.returncode == 0 and ROWS in ran.stdout and RANDOM in ran.stdout
                and f"SPURS_PICK_SNAPSHOT switch {switch}" in ran.stdout
                and "[SPURS_PICK]" not in ran.stderr), (
            f"the run with SPURS_PICK_SNAPSHOT={switch} failed (rc={ran.returncode}):\n"
            f"stdout={ran.stdout[-1500:]}\nstderr={ran.stderr[-2500:]}")
    ran = run_fixture(exe, env, ["1", "stats"], {"SPURS_WAIT_PRIORITY": "1", "SPURS_PICK_STATS": "1"})
    lines = STATS_LINE.findall(ran.stderr)
    assert (ran.returncode == 0 and len(lines) == 1 and lines[0][0] == "512"
            and lines[0][3:] == ("0", "3072")), (
        f"the run with SPURS_PICK_STATS=1 failed (rc={ran.returncode}):\n"
        f"stdout={ran.stdout[-1500:]}\nstderr={ran.stderr[-2500:]}")
    return lines[0]


def main():
    build_env = build_environment()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mutants", action="store_true",
                        help="Accepted for compatibility; mutants always run")
    parser.add_argument("--time", action="store_true",
                        help="also time the old scan against the snapshot scan")
    parser.add_argument("--runtime", type=Path, default=ROOT / "vendor/ps3recomp")
    parser.add_argument("--output", type=Path, default=ROOT / "build/self-tests/spurs-pick-snapshot")
    parser.add_argument(
        "--compiler",
        default=os.environ.get("CC") or (
            build_env.get("MV_CLANG", "clang-cl") if os.name == "nt" else build_env.get("CC", "cc")
        ),
    )
    args = parser.parse_args()
    root = args.runtime.resolve()
    out = args.output.resolve()
    fixture = (ROOT / "scripts/fixtures/spurs_pick_snapshot.c").resolve()
    env = {
        k: v for k, v in build_env.items()
        if not k.startswith(("SPU_", "SPURS_", "YDKJ_", "LBP_", "GH3_"))
    }

    source = (root / "libs/spurs/cellSpurs.c").read_text(encoding="utf-8")
    audit(source)
    for name, before, after, count in SOURCE_MUTANTS:
        assert source.count(before) == count, f"wiring mutant {name}: anchor count={source.count(before)}"
        assert rejects(audit, source.replace(before, after)), f"wiring mutant {name} escaped"
    print(f"PASS {len(SOURCE_MUTANTS)} wiring mutants rejected")

    exe = compile_fixture(args.compiler, root, fixture, out / "actual", env)
    passes, snapshot_us, scan_us, picks, none = verify(exe, env)
    print("PASS equal picks of the old scan, the snapshot pass and one snapshot by lane: "
          "33 table rows and 100000 random states, SPURS_PICK_SNAPSHOT unset, 1 and 0")
    print(f"PASS SPURS_PICK_STATS=1 prints one line for 512 passes: passes={passes} "
          f"snapshot_us={snapshot_us} scan_us={scan_us} picks={picks} none={none}")

    for name, before, after, arguments, extra_env, expected in SCAN_MUTANTS:
        assert source.count(before) == 1, f"scan mutant {name}: anchor count={source.count(before)}"
        mutant_dir = out / name
        (mutant_dir / "libs/spurs").mkdir(parents=True, exist_ok=True)
        for hdr in (root / "libs/spurs").glob("*.h"):
            shutil.copy2(hdr, mutant_dir / "libs/spurs" / hdr.name)
        (mutant_dir / "libs/spurs/cellSpurs.c").write_text(
            source.replace(before, after, 1), encoding="utf-8"
        )
        m_exe = compile_fixture(args.compiler, root, fixture, mutant_dir, env,
                                extra_includes=[mutant_dir / "libs/spurs"])
        ran = run_fixture(m_exe, env, arguments, {"SPURS_WAIT_PRIORITY": "1", **extra_env})
        assert ran.returncode != 0 and expected in ran.stderr, (
            f"mutant {name} escaped (rc={ran.returncode}):\nstdout={ran.stdout}\nstderr={ran.stderr}"
        )
        print(f"PASS scan mutant {name} rejected: {expected}")

    if args.time:
        ran = run_fixture(exe, env, ["1", "time"], {"SPURS_WAIT_PRIORITY": "1"})
        times = TIME_LINE.findall(ran.stdout)
        assert ran.returncode == 0 and len(times) == 3, ran.stdout + ran.stderr[-2000:]
        for what, old, snapshot in times:
            print(f"TIME {what:<20} old pass {float(old):6.2f} us   "
                  f"snapshot pass {float(snapshot):6.2f} us   median by pass")

    print(
        f"PASS SPURS pick snapshot on {platform.system()}: equal picks of the old scan and the "
        f"snapshot scan, SPURS_PICK_SNAPSHOT=0, SPURS_PICK_STATS=1, {len(SOURCE_MUTANTS)} wiring "
        f"mutants and {len(SCAN_MUTANTS)} scan mutants rejected"
    )


if __name__ == "__main__":
    main()
