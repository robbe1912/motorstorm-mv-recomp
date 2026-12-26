#!/usr/bin/env python3
"""Game-free checks for the filtered marker wake (SPURS_MARKER_WAKE=2).

1. Audits scripts/run.py and the job wait adapter: the launcher accepts 0, 1 and 2, sets the
   switch only with --spurs-marker-wake 1 or 2 and records it; the adapter installs the hook
   with 1 or 2, publishes the waited marker of each wait before the owner of the job list,
   reads the marker and the counters of the waited job list in the hook, and signals only
   when the marker is complete on that view. Mutants must fail.
2. Compiles the production adapter in its Windows build with an authored fixture and the
   stand-in lift header of check_spurs_marker_wake.py (fallback time 200 ms). With 2: a
   commit that does not complete the waited marker does not wake the wait (with 1 it wakes:
   the churn of mode 1), a completing commit ends the wait at once, a completion before the
   wait needs no step, a commit during a poll does not make the next step rest on the
   fallback time, the fallback time ends a wait without a commit report, and a committing
   thread completes 20000 waits (10000 with the waiter blocked before the first commit, 10000
   with the first commit 0 to 12 us after the list reset) without a lost wait or a wrong
   result. A commit that lands in the window between the waiting flag and its re-check leaves
   the event set; the next step ends at once and polls once more. Each set bounds such second
   steps at 1 % of its waits. Nothing is installed without the switch. Mutants must fail.
No game input; no performance claim."""
import argparse
from pathlib import Path
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import project  # noqa: E402
import check_spurs_marker_wake as base  # noqa: E402

FILTER_VALUE = "2"
PLAIN_VALUE = "1"
PREFIX = "[job_marker_wake_filter] "
ERROR = "ORIGINAL fallback: SPURS_MARKER_WAKE must be 0, 1 or 2"
STALE_POLLS = 65       # 64 polls, then the step that the commit of the 64th poll ends at once
COMMITS = 10000
SCENARIOS = ("before", "wake", "lag", "stale", "fallback", "concurrent", "race")

LAUNCHER_WIRING = [
    (base.ARGUMENT + "choices=('0','1','2'),default='0',", 1),
    (base.POP, 1),
    (base.SET, 1),
    (base.RECORD, 1),
]
LAUNCHER_MUTANTS = [
    # name, text in scripts/run.py, replacement; the audit must reject each one
    # The anchor holds the option name: --pose-interp uses the same choices text.
    ('launcher-rejects-2', base.ARGUMENT + "choices=('0','1','2'),default='0',", base.ARGUMENT + "choices=('0','1'),default='0',"),
    ('launcher-sets-only-1', base.SET, "if args.spurs_marker_wake=='1':env['SPURS_MARKER_WAKE']='1'"),
]
PUBLISH = '        marker_wake_marker.store(marker, std::memory_order_relaxed);\n'
FILTER = ('    if (marker_wake_filtered() &&\n'
          '        !marker_wake_complete(owner, marker_wake_marker.load(std::memory_order_relaxed)))\n'
          '        return;\n')
ADAPTER_WIRING = [
    ('"SPURS_MARKER_WAKE must be 0, 1 or 2"', 1),
    ('        return mode && (!std::strcmp(mode, "1") || !std::strcmp(mode, "2"));\n', 1),
    ('bool marker_wake_filtered() {\n', 1),
    ('        return mode && !std::strcmp(mode, "2");\n', 1),
    ('bool marker_wake_complete(std::uint32_t owner, std::uint32_t marker) noexcept {\n', 1),
    ('    std::uint32_t minimum = vm_read16(owner + 18);\n', 1),
    ('    for (unsigned lane = 0; lane < 6 && minimum >= marker; ++lane) {\n', 1),
    ('        const auto value = vm_read16(owner + 20 + lane*2);\n', 1),
    ('    return minimum >= marker;\n', 1),
    ('    explicit MarkerWakeScope(std::uint32_t marker) : owns(marker_wake_on() && marker_wake_event &&\n', 1),
    (PUBLISH, 1),
    (FILTER, 1),
    ('    explicit MarkerWakeScope(std::uint32_t marker) : owns(marker_wake_on() && marker_wake_event &&\n'
     '        !marker_wake_claimed.test_and_set(std::memory_order_acquire)) {\n'
     '        if (!owns) return;\n'
     + PUBLISH, 1),
    ('            const MarkerWakeScope wake(marker);\n', 1),
    ('        if (marker_wake_wait(timer.handle)) marker_wake_wakes.fetch_add(1, std::memory_order_relaxed);\n', 1),
]
ADAPTER_AUDIT_MUTANTS = [
    # name, text in the adapter, replacement; the audit must reject each one
    ('marker-not-published', PUBLISH, ''),
    ('filter-not-in-hook', FILTER, ''),
    ('published-after-claim',
     '        if (!owns) return;\n' + PUBLISH, PUBLISH + '        if (!owns) return;\n'),
]
ON_PLAIN = '        return mode && (!std::strcmp(mode, "1") || !std::strcmp(mode, "2"));\n'
FILTERED = '        return mode && !std::strcmp(mode, "2");\n'
STEP = ('        if (marker_wake_wait(timer.handle)) marker_wake_wakes.fetch_add(1, std::memory_order_relaxed);\n')
ADAPTER_MUTANTS = [
    # name, text in the adapter, replacement, value of the check run; the fixture must reject each one
    ('filter-off', FILTER, '', FILTER_VALUE),
    ('filter-ignores-lanes', '    for (unsigned lane = 0; lane < 6 && minimum >= marker; ++lane) {\n',
     '    for (unsigned lane = 0; lane < 0 && minimum >= marker; ++lane) {\n', FILTER_VALUE),
    ('filter-stops-at-first-lane', '        if (value < minimum) minimum = value;\n', '', FILTER_VALUE),
    ('filter-marker-unpublished', PUBLISH, '', FILTER_VALUE),
    ('filter-mode-misread', FILTERED, '        return false;\n', FILTER_VALUE),
    ('filter-mode-any-value', FILTERED, '        return mode != nullptr;\n', PLAIN_VALUE),
    ('switch-rejects-2', ON_PLAIN, '        return mode && !std::strcmp(mode, "1");\n', FILTER_VALUE),
    ('switch-any-value', ON_PLAIN, '        return mode != nullptr;\n', "3"),
    ('hook-not-installed',
     '    MarkerWakeRegistration() { if (marker_wake_on()) g_spu_host_line_commit_hook = &marker_wake_commit; }\n',
     '    MarkerWakeRegistration() {}\n', FILTER_VALUE),
    ('wake-not-signaled',
     '    if (waiting) SetEvent(marker_wake_event);\n', '', FILTER_VALUE),
    ('wait-does-not-flag', '    marker_wake_waiting.store(true, std::memory_order_seq_cst);\n', '', FILTER_VALUE),
    ('commit-not-counted', '    marker_wake_generation.fetch_add(1, std::memory_order_seq_cst);\n', '', FILTER_VALUE),
    ('commit-during-poll-waits', '    if (now != seen) { seen = now; return true; }\n', '    seen = now;\n', FILTER_VALUE),
    ('fallback-missing',
     '    const DWORD wait = WaitForMultipleObjects(2, handles, FALSE, INFINITE);\n',
     '    const DWORD wait = WaitForSingleObject(marker_wake_event, INFINITE);\n', FILTER_VALUE),
    ('fallback-too-long', '    due.QuadPart = -10000LL * MOTORSTORM_JOB_WAIT_WAKE_FALLBACK_MS;',
     '    due.QuadPart = -10000LL * 10 * MOTORSTORM_JOB_WAIT_WAKE_FALLBACK_MS;', FILTER_VALUE),
    ('wakes-not-counted', STEP, '        marker_wake_wait(timer.handle);\n', FILTER_VALUE),
]


def audit(launcher, adapter):
    """Raise AssertionError when the launcher or the adapter is not wired."""
    for text, count in LAUNCHER_WIRING:
        assert launcher.count(text) == count, (count, launcher.count(text), text[:70])
    assert launcher.index(base.POP) < launcher.index(base.SET) < launcher.index(base.RECORD), \
        "the launcher clears, sets, records"
    for text, count in ADAPTER_WIRING:
        assert adapter.count(text) == count, (count, adapter.count(text), text[:70])
    assert adapter.count('    if (marker_wake_owned) marker_wake_owner.store(owner, std::memory_order_release);\n') == 1
    # The marker is published before the first poll publishes the owner: the hook reads the
    # marker after it reads a non-zero owner.
    assert adapter.index(PUBLISH) < adapter.index(
        '    if (marker_wake_owned) marker_wake_owner.store(owner, std::memory_order_release);\n'), \
        "marker published after owner"


def run(exe, environment, value):
    """Return the fixture records for one value of the switch, None for unset."""
    variables = {key: item for key, item in environment.items()
                 if key != base.SWITCH and not key.startswith("MS_NATIVE_JOB_WAIT")}
    if value is not None:
        variables[base.SWITCH] = value
    try:
        result = subprocess.run([str(exe)], capture_output=True, text=True, env=variables, timeout=20,
                                errors="replace")
    except subprocess.TimeoutExpired:
        raise AssertionError("the marker wait does not end with SPURS_MARKER_WAKE=%r" % value)
    assert result.returncode == 0, (value, result.returncode, result.stderr[-2000:])
    records = {"errors": result.stderr.count(ERROR), "installed": None, "wakes4": None}
    for line in result.stdout.splitlines():
        if not line.startswith(PREFIX):
            continue
        fields = dict(re.findall(r"(\w+)=(-?\w+)", line[len(PREFIX):]))
        if "scenario" in fields:
            name = fields.pop("scenario")
            records[name] = {field: int(item) for field, item in fields.items()}
        elif "installed" in fields:
            records["installed"] = int(fields["installed"])
    # The adapter prints its counters at the fourth call: before, wake, lag, stale.
    line = re.search(r"\[native-job-wait\] completed=4 polls=\d+ cooperations=\d+ fallbacks=\d+ wakes=(\d+)",
                     result.stderr)
    if line:
        records["wakes4"] = int(line.group(1))
    for name in SCENARIOS:
        assert name in records, (value, name, result.stdout[-2000:])
    return records


def check_complete(records):
    for name in SCENARIOS:
        assert records[name]["complete"] == 1, (name, records[name])


def check_fallback(records):
    assert records["fallback"]["polls"] == STALE_POLLS, records["fallback"]
    assert base.LATE <= records["fallback"]["elapsed"] < 3 * base.FALLBACK, records["fallback"]


def check_filter(records):
    """The rules of SPURS_MARKER_WAKE=2."""
    assert records["installed"] == 1 and records["errors"] == 0, records
    check_complete(records)
    # The marker is complete before the wait: one poll, no step.
    assert records["before"]["polls"] == 1 and records["before"]["elapsed"] < 15, records["before"]
    # A completing commit ends the wait at once: one step.
    for name in ("wake", "lag"):
        assert records[name]["polls"] == STALE_POLLS and 15 <= records[name]["elapsed"] < base.PROMPT, \
            (name, records[name])
    # A commit during a poll does not make the next step rest on the fallback time.
    assert records["stale"]["polls"] == STALE_POLLS and records["stale"]["elapsed"] < base.PROMPT, \
        records["stale"]
    check_fallback(records)
    # A committing thread: no lost wait, no wrong result.
    for name in ("concurrent", "race"):
        assert records[name]["lost"] == 0, (name, records[name])
        assert records[name]["polls"] <= COMMITS * STALE_POLLS, (name, records[name])
    # Second steps stay rare. A commit in the window between the waiting flag and its re-check
    # leaves the event set: the next step ends at once and polls once more. A commit that lands
    # before the entry of the step ends that step at once as well (a late waiter). Each is one
    # extra step per hit, bounded at 1 % of the waits of each set; no lost wait comes from it.
    for name in ("concurrent", "race"):
        assert records[name]["extra"] <= COMMITS // 100, (name, records[name])
    assert records["concurrent"]["polls"] >= COMMITS, records["concurrent"]
    # wake, lag and the step that the commit of the 64th poll of stale ends: three signals.
    assert records["wakes4"] == 3, records["wakes4"]


def check_plain(records):
    """The rules of SPURS_MARKER_WAKE=1: the commit that does not complete the marker wakes."""
    assert records["installed"] == 1 and records["errors"] == 0, records
    check_complete(records)
    assert records["wake"]["polls"] == STALE_POLLS and 15 <= records["wake"]["elapsed"] < base.PROMPT, \
        records["wake"]
    assert records["lag"]["polls"] == STALE_POLLS + 1 and 15 <= records["lag"]["elapsed"] < base.PROMPT, \
        records["lag"]
    assert records["stale"]["polls"] == STALE_POLLS and records["stale"]["elapsed"] < base.PROMPT, \
        records["stale"]
    check_fallback(records)
    for name in ("concurrent", "race"):
        assert records[name]["lost"] == 0, (name, records[name])
    assert records["concurrent"]["extra"] > 0, records["concurrent"]
    assert records["wakes4"] == 4, records["wakes4"]


def check_off(records):
    """The rules without the switch: nothing is installed and the timer step stays."""
    assert records["installed"] == 0 and records["errors"] == 0, records
    check_complete(records)
    assert records["before"]["polls"] == 1 and records["before"]["elapsed"] < 15, records["before"]
    for name in ("wake", "lag", "fallback"):
        assert records[name]["polls"] > STALE_POLLS and 15 <= records[name]["elapsed"] < base.PROMPT, \
            (name, records[name])
    assert records["stale"]["polls"] == STALE_POLLS and records["stale"]["elapsed"] < 15, records["stale"]
    for name in ("concurrent", "race"):
        assert records[name]["lost"] == 0, (name, records[name])
    assert records["wakes4"] == 0, records["wakes4"]


def check_bad(records):
    """A value that is not 0, 1 or 2 is a visible error: nothing is installed and no result."""
    assert records["installed"] == 0 and records["errors"] > 0, records
    for name in SCENARIOS:
        assert records[name]["complete"] == 0, (name, records[name])
    for name in ("before", "wake", "lag", "stale", "fallback"):
        assert records[name]["elapsed"] < 15, (name, records[name])


def verify(exe, environment):
    """All values of the switch."""
    for value in base.OFF_VALUES:
        check_off(run(exe, environment, value))
    for value in base.BAD_VALUES:
        check_bad(run(exe, environment, value))
    check_plain(run(exe, environment, PLAIN_VALUE))
    check_filter(run(exe, environment, FILTER_VALUE))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--launcher", type=Path, default=ROOT / "scripts/run.py")
    parser.add_argument("--adapter", type=Path, default=ROOT / "src/motorstorm/job_wait_adapter.cpp")
    parser.add_argument("--fixture", type=Path, default=ROOT / "scripts/fixtures/job_marker_wake_filter.cpp")
    parser.add_argument("--skip-mutants", action="store_true", help="only the audit and the actual adapter")
    args = parser.parse_args()
    launcher = args.launcher.read_text()
    adapter = args.adapter.read_text()
    fixture = args.fixture.resolve()
    audit(launcher, adapter)
    for name, before, after in LAUNCHER_MUTANTS:
        assert launcher.count(before) == 1, (name, before)
        try:
            audit(launcher.replace(before, after), adapter)
        except AssertionError:
            pass
        else:
            raise AssertionError("launcher mutant accepted: " + name)
    for name, before, after in ADAPTER_AUDIT_MUTANTS:
        assert adapter.count(before) == 1, (name, before)
        try:
            audit(launcher, adapter.replace(before, after))
        except AssertionError:
            pass
        else:
            raise AssertionError("adapter audit mutant accepted: " + name)
    environment = project.build_environment()
    with tempfile.TemporaryDirectory(prefix="spurs-marker-wake-filter-") as directory:
        root = Path(directory)
        exe = base.build(environment, root / "actual", adapter, fixture)
        check_filter(run(exe, environment, FILTER_VALUE))
        for value in base.OFF_VALUES:
            check_off(run(exe, environment, value))
        for value in base.BAD_VALUES:
            check_bad(run(exe, environment, value))
        check_plain(run(exe, environment, PLAIN_VALUE))
        rejected = 0
        if not args.skip_mutants:
            for name, before, after, value in ADAPTER_MUTANTS:
                assert adapter.count(before) == 1, (name, before)
                try:
                    check = {None: check_off, FILTER_VALUE: check_filter, PLAIN_VALUE: check_plain,
                             "3": check_bad}[value]
                    check(run(base.build(environment, root / name, adapter.replace(before, after), fixture),
                             environment, value))
                except AssertionError as error:
                    rejected += 1
                    print("rejected %s (SPURS_MARKER_WAKE=%s): %s" % (name, value, str(error)[:100]))
                else:
                    raise AssertionError("adapter mutant accepted: " + name)
    print("PASS filtered marker wake: no wake before the marker completes, wake at once, no stale wait, "
          "bounded fallback, %d concurrent waits with no lost wait and at most 1 %% second steps, nothing "
          "without the switch, mode 1 churn visible, launcher, %d launcher, %d adapter audit and %d "
          "adapter mutants rejected" % (2 * COMMITS, len(LAUNCHER_MUTANTS), len(ADAPTER_AUDIT_MUTANTS), rejected))


if __name__ == "__main__":
    main()
