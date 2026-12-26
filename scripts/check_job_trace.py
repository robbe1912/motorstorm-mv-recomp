"""Check the binary job trace reader with a synthetic job_trace.bin

Parts:
1. A synthetic file with four threads: a PPU thread with two waits (one of the
   default caller, one of another caller) and three lanes. The reader must
   report the waits of the caller with the written durations and lane states.
2. Two mutants of the reader source must change the output: a wrong kind
   decode (commit and add_job swapped) and a dropped lane.
3. A file without the magic is refused.
4. The source list of the `--job-trace` build calls only the `game_original_*`
   symbol of the AddJob contract. The option binds no other contract, and no CI
   build has the private inputs that show a missing symbol at link.
5. The launcher creates the event file before the game starts, with the size of
   the reader layout. The reader reads the events of one slot with one read.
6. A file with a game thread of two roles: the thread kicks a lane between two
   waits, and its later events carry the kernel role. The reader selects the
   waits by kind and reports them. The reader that selects by role (the state
   before the fix) reports none: the negative control.
7. A compiled fixture of the lane hook: a kick keeps the role of its thread.
   The hook of the first version fails the fixture.
No game runs.

Run: python scripts/check_job_trace.py
"""

from pathlib import Path
import ast
import contextlib
import io
import os
import re
import struct
import subprocess
import sys
import tempfile
import types
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/analysis"))
import job_trace_read as reader  # noqa: E402

SOURCE = (ROOT / "scripts/analysis/job_trace_read.py").read_text(encoding="utf-8")
BITS = 4
FREQUENCY = 10_000_000
CALLER = 0x8AC670
OTHER_CALLER = 0x1234
WID = 5
ROW_0 = '   0      240.0       70.0       0.0        40.0'
ROW_1 = '   1      280.0        0.0      50.0         0.0'
ROW_2 = '   2      310.0       10.0       0.0         0.0'
CMAKE = (ROOT / "src/motorstorm/native_world.cmake").read_text(encoding="utf-8")
HOOK = ROOT / "src/motorstorm/job_trace.h"
ROLE_FIXTURE = ROOT / "scripts/fixtures/job_trace_role.cpp"
# argv[1] of the fixture: one line "kind role lane" per event of the thread.
ROLE_CASES = {
    "game": [f"{reader.WAIT_START} {reader.ROLE_PPU} 0", f"{reader.LANE_KICK} {reader.ROLE_PPU} 0",
             f"{reader.WAIT_END} {reader.ROLE_PPU} 0"],
    "coordinator": [f"{reader.LANE_PASS} {reader.ROLE_KERNEL} 0", f"{reader.LANE_KICK} {reader.ROLE_KERNEL} 0"],
    "lane": [f"{reader.LANE_RUN_BEGIN} {reader.ROLE_LANE + 3} 3", f"{reader.LANE_KICK} {reader.ROLE_LANE + 3} 0",
             f"{reader.LANE_POLL} {reader.ROLE_LANE + 3} 3"],
}
# The lane hook before the fix: a kick gives its thread the coordinator role.
KICK_CHANGES_ROLE = (
    "if (kind != kLaneKick) set_role(kind == kLanePass ? kRoleKernel : kRoleLane + lane, lane);",
    "set_role(kind == kLanePass || kind == kLaneKick ? kRoleKernel : kRoleLane + lane, lane);")
# The reader before the fix: the role of the thread selects the waits.
ROLE_FILTER = ("    for event in trace.events:\n        kind = event.kind\n",
               "    for event in trace.events:\n        kind, role, _ = decode(event.code)\n"
               "        if role != ROLE_PPU:\n            continue\n")


def event(t, kind, role, value=0, lane=0, flag=0):
    return (t, kind | (role << 8) | (lane << 16) | flag, value)


# (slot, count, dropped, role, lane, thread, state, events)
SLOTS = [
    (0, 4, 0, reader.ROLE_PPU, 0, 11, 1, [
        event(100, reader.WAIT_START, reader.ROLE_PPU, OTHER_CALLER),
        event(200, reader.WAIT_END, reader.ROLE_PPU, 100),
        event(1000, reader.WAIT_START, reader.ROLE_PPU, CALLER),
        event(5000, reader.WAIT_END, reader.ROLE_PPU, 4000)]),
    (1, 5, 0, reader.ROLE_LANE, 0, 12, 1, [
        event(1500, reader.LANE_RUN_BEGIN, reader.ROLE_LANE, WID << 16, 0),
        event(1600, reader.KERNEL_ENTER, reader.ROLE_LANE, 213),
        event(2000, reader.KERNEL_EXIT, reader.ROLE_LANE, 213),
        event(2100, reader.COMMIT, reader.ROLE_LANE, 0x100, 0, 0x80000000),
        event(2600, reader.LANE_RUN_END, reader.ROLE_LANE, 3)]),
    (2, 2, 0, reader.ROLE_LANE + 1, 1, 13, 1, [
        event(1700, reader.LANE_RUN_BEGIN, reader.ROLE_LANE + 1, 7 << 16, 1),
        event(2200, reader.LANE_RUN_END, reader.ROLE_LANE + 1, 1, 1)]),
    (3, 2, 0, reader.ROLE_LANE + 2, 2, 14, 1, [
        event(1800, reader.LANE_RUN_BEGIN, reader.ROLE_LANE + 2, WID << 16, 2),
        event(1900, reader.LANE_RUN_END, reader.ROLE_LANE + 2, 0, 2)]),
]
# The game thread (slot 0) kicks a lane between two waits. The lane hook of the
# first version gives the thread the kernel role at the kick: the header role
# of the slot and its later events carry role 2. The last wait has no wait_end.
MIXED = [
    (0, 6, 0, reader.ROLE_KERNEL, 0, 11, 1, [
        event(100, reader.WAIT_START, reader.ROLE_PPU, OTHER_CALLER),
        event(200, reader.WAIT_END, reader.ROLE_PPU, 100),
        event(300, reader.LANE_KICK, reader.ROLE_KERNEL, 0),
        event(1000, reader.WAIT_START, reader.ROLE_KERNEL, CALLER),
        event(5000, reader.WAIT_END, reader.ROLE_KERNEL, 4000),
        event(6000, reader.WAIT_START, reader.ROLE_KERNEL, CALLER)]),
    *SLOTS[1:],
]


def write_trace(path, mode="wb", slots=SLOTS):
    capacity = 1 << BITS
    with Path(path).open(mode) as file:
        header = bytearray(4096)
        struct.pack_into("<IIIIQI", header, 0, reader.MAGIC, 1, 16, 32, FREQUENCY, BITS)
        file.write(header)
        for slot, count, dropped, role, lane, thread, state, events in slots:
            file.seek(64 + slot * 64)
            file.write(struct.pack("<QQIIII", count, dropped, role, lane, thread, state))
            base = 4096 + slot * capacity * 16
            for index, (t, code, value) in enumerate(events):
                file.seek(base + index * 16)
                file.write(struct.pack("<QII", t, code, value))


def mutant(source, old, new):
    if source.count(old) != 1:
        raise AssertionError(f"mutant anchor count {source.count(old)} for {old!r}")
    return source.replace(old, new)


def load(source, name):
    module = types.ModuleType(name)
    module.__file__ = str(ROOT / "scripts/analysis/job_trace_read.py")
    exec(compile(source, module.__file__, "exec"), module.__dict__)
    return module


def render(module, path, *argv):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = module.main([str(path), *argv])
    assert code == 0, out.getvalue()
    return out.getvalue()


def toolchain():
    environment = os.environ.copy()
    if os.name == "nt":
        sys.path.insert(0, str(ROOT / "scripts"))
        try:
            import project
        finally:
            sys.path.remove(str(ROOT / "scripts"))
        environment.update(project.build_environment())
    compiler = environment.get("MV_CLANG") or environment.get("CXX") or "c++"
    name = Path(compiler).name.lower()
    return environment, compiler, name in {"cl", "cl.exe", "clang-cl", "clang-cl.exe"}


def build_role_fixture(out, environment, compiler, msvc, include):
    """Compile scripts/fixtures/job_trace_role.cpp. `include` holds the directories
    of job_trace.h in search order: the copy of a mutant comes first."""
    exe = out / ("job_trace_role.exe" if os.name == "nt" else "job_trace_role")
    if msvc:
        command = [compiler, "/nologo", "/std:c++17", "/W4", "/WX",
                   f"/Fo{out}{os.sep}", f"/Fe:{exe}", *(f"/I{directory}" for directory in include)]
    else:
        command = [compiler, "-std=c++17", "-Wall", "-Wextra", "-Werror", "-pthread", "-o", str(exe),
                   *(item for directory in include for item in ("-I", str(directory)))]
    built = subprocess.run([*command, str(ROLE_FIXTURE)], env=environment, capture_output=True, text=True)
    (out / "build.log").write_text(built.stdout + built.stderr, encoding="utf-8")
    assert built.returncode == 0, built.stdout + built.stderr
    return exe


def failed_role_cases(exe, environment):
    """Return the names of the role cases with another output."""
    return [name for name, lines in ROLE_CASES.items()
            if subprocess.run([str(exe), name], env=environment, capture_output=True, text=True,
                              timeout=30).stdout.splitlines() != lines]


def referenced_originals(cmake):
    """`game_original_*` symbols of the sources in the `elseif(PORT_JOB_TRACE)` branch."""
    match = re.search(r"elseif\(PORT_JOB_TRACE\)(.*?)\n    endif\(\)", cmake, re.S)
    if not match:
        raise AssertionError("no PORT_JOB_TRACE branch in native_world.cmake")
    names = set()
    for source in re.findall(r"/([A-Za-z0-9_]+\.cpp)\"\)", match.group(1)):
        text = (ROOT / "src/motorstorm" / source).read_text(encoding="utf-8")
        names |= set(re.findall(r"game_original_(\w+)", text))
    return names


class JobTrace(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.path = Path(cls.temp.name) / "job_trace.bin"
        write_trace(cls.path)
        cls.mixed_path = Path(cls.temp.name) / "mixed.bin"
        write_trace(cls.mixed_path, slots=MIXED)
        cls.lines = reader.render(reader.Trace(cls.path), CALLER)
        cls.text = "\n".join(cls.lines) + "\n"

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def test_kinds_and_header(self):
        self.assertIn("commit=1", self.text)
        self.assertIn("run_begin=3", self.lines)
        self.assertIn("run_end=3", self.text)
        self.assertIn("kernel_enter=1", self.text)
        self.assertIn("wait_start=2", self.text)
        self.assertIn("dropped=0", self.text)
        self.assertIn(f"frequency={FREQUENCY}", self.text)

    def test_wait_of_the_caller(self):
        text = self.text
        self.assertEqual(text.count("wait 1:"), 1)
        self.assertIn("duration_us=400.0 first_commit_us=110.0 commits=1 in_range=1 kernel_runs=1 waited_wid=5", text)
        self.assertIn("waits_of_caller=1", self.text)

    def test_lane_table(self):
        # idle starts at the first event of the lane inside the wait.
        self.assertIn("\n"+ROW_0+"\n", self.text)
        self.assertIn("\n"+ROW_1+"\n", self.text)
        self.assertIn("\n"+ROW_2+"\n", self.text)

    def test_last_and_other_caller(self):
        self.assertEqual(len(reader.wait_reports(reader.Trace(self.path), OTHER_CALLER)), 1)
        self.assertEqual(len(reader.wait_reports(reader.Trace(self.path), CALLER, 0)), 1)
        self.assertEqual(len(reader.wait_reports(reader.Trace(self.path), CALLER, last=1)), 1)
        self.assertEqual(reader.wait_reports(reader.Trace(self.path), CALLER, last=0)[0]["duration"], 4000)

    def test_mixed_role_thread_keeps_its_waits(self):
        # The kinds select the waits. The wait after the kick carries the kernel
        # role and gets the report of the same wait in the plain file.
        trace = reader.Trace(self.mixed_path)
        reports = reader.wait_reports(trace, CALLER)
        # Negative control: the open wait at 6000 has no wait_end and gives no report.
        self.assertEqual([report["duration"] for report in reports], [4000])
        self.assertEqual(reader.format_report(1, reports[0], trace.frequency),
                         reader.format_report(1, reader.wait_reports(reader.Trace(self.path), CALLER)[0], FREQUENCY))
        self.assertEqual(len(reader.wait_reports(trace, OTHER_CALLER)), 1)
        lines = reader.render(trace, CALLER)
        self.assertIn("waits_of_caller=1", lines)
        self.assertIn("kick=1", lines)

    def test_mutant_role_filter(self):
        # Negative control: the reader that selects the waits by role (before the
        # fix) reports no wait of the caller on the mixed file. On the plain file
        # it prints the reference output: that file cannot show the defect.
        old = load(mutant(SOURCE, *ROLE_FILTER), "mutant_role")
        self.assertEqual(render(old, self.path), self.text)
        self.assertIn("waits_of_caller=0", render(old, self.mixed_path))

    def test_mutant_wrong_kind_decode(self):
        changed = mutant(SOURCE, "COMMIT, ADD_JOB = 1, 2, 3, 4, 5, 6", "COMMIT, ADD_JOB = 1, 2, 3, 4, 6, 5")
        self.assertNotEqual(render(load(changed, "mutant_kind"), self.path), self.text)
        self.assertIn("commits=0", render(load(changed, "mutant_kind"), self.path))

    def test_mutant_dropped_lane(self):
        changed = mutant(SOURCE, "if event.lane is not None}", "if event.lane is not None and event.lane != 1}")
        output = render(load(changed, "mutant_lane"), self.path)
        self.assertNotIn("\n"+ROW_1+"\n", output)
        self.assertNotEqual(output, self.text)

    def test_refuses_other_file(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "other.bin"
            path.write_bytes(b"\0" * 4096)
            with self.assertRaises(ValueError):
                reader.Trace(path)
            out = io.StringIO()
            with contextlib.redirect_stderr(out), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(reader.main([str(path)]), 1)


class JobTraceBuild(unittest.TestCase):
    def test_sources_use_only_the_add_job_contract(self):
        self.assertEqual(referenced_originals(CMAKE), {"add_job"})

    def test_mutant_lifecycle_source(self):
        # The lifecycle unit also calls the reset and init contracts, which the
        # trace build does not bind: the link fails.
        changed = mutant(CMAKE, "job_add_job_trace.cpp", "job_queue_lifecycle.cpp")
        names = referenced_originals(changed)
        self.assertIn("queue_init", names)
        self.assertIn("queue_reset_multi", names)
        self.assertNotEqual(names, {"add_job"})


class JobTraceLauncher(unittest.TestCase):
    """The event file must exist before the game starts: the game opens it
    read-write and writes nothing when the file is missing."""

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(ROOT / "scripts"))
        try:
            import run as launcher
        finally:
            sys.path.remove(str(ROOT / "scripts"))
        cls.launcher = launcher
        cls.source = (ROOT / "scripts/run.py").read_text(encoding="utf-8")

    def test_creates_the_file_with_the_layout_size(self):
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp)
            path = out / "job_trace.bin"
            self.launcher.job_trace_create(out)
            self.assertEqual(path.stat().st_size, reader.file_bytes())
            self.launcher.job_trace_create(out)  # A complete file stays.
            self.assertEqual(path.stat().st_size, reader.file_bytes())
            with path.open("r+b") as file:
                file.truncate(10)
            self.launcher.job_trace_create(out)  # A file of another size is made again.
            self.assertEqual(path.stat().st_size, reader.file_bytes())

    def test_reader_reads_the_slots_of_the_full_file(self):
        with tempfile.TemporaryDirectory() as temp:
            small = Path(temp) / "small.bin"
            full = Path(temp) / "job_trace.bin"
            write_trace(small)
            self.launcher.job_trace_create(full.parent)
            write_trace(full, "r+b")
            self.assertEqual(full.stat().st_size, reader.file_bytes())
            trace = reader.Trace(full)
            self.assertEqual(len(trace.events), 13)
            self.assertEqual(reader.render(trace, CALLER), reader.render(reader.Trace(small), CALLER))
            with self.assertRaises(OSError):
                reader.Trace(Path(temp) / "missing.bin")
            data = small.read_bytes()
            cut = reader.HEADER_BYTES + 3 * (1 << BITS) * reader.EVENT_BYTES + reader.EVENT_BYTES
            small.write_bytes(data[:cut])  # The last slot loses its second event.
            with self.assertRaises(ValueError):
                reader.Trace(small)

    def assert_file_before_the_game(self, source):
        main = next(node for node in ast.parse(source).body
                    if isinstance(node, ast.FunctionDef) and node.name == "main")
        creates = [node for node in main.body if isinstance(node, ast.If) and any(
            isinstance(call, ast.Call) and isinstance(call.func, ast.Name)
            and call.func.id == "job_trace_create" for call in ast.walk(node))]
        launches = [index for index, node in enumerate(main.body) if any(
            isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
            and call.func.attr == "Popen" for call in ast.walk(node))]
        self.assertEqual(len(creates), 1)
        self.assertEqual(len(launches), 1)
        self.assertIn("profile_job_trace", ast.unparse(creates[0].test))
        self.assertLess(main.body.index(creates[0]), launches[0])

    def test_launcher_creates_the_file_before_the_game_starts(self):
        self.assert_file_before_the_game(self.source)

    def test_mutant_launcher_without_the_file(self):
        changed = mutant(self.source, "if args.profile_job_trace:job_trace_create(out)",
                         "if args.profile_job_trace:pass")
        with self.assertRaises(AssertionError):
            self.assert_file_before_the_game(changed)

    def test_mutant_launcher_with_another_guard(self):
        changed = mutant(self.source, "if args.profile_job_trace:job_trace_create(out)",
                         "if args.capture_jobs:job_trace_create(out)")
        with self.assertRaises(AssertionError):
            self.assert_file_before_the_game(changed)


class JobTraceHook(unittest.TestCase):
    """The lane hook keeps the role of a thread at a kick. The fixture compiles
    job_trace.h and prints the code word of each event of one thread."""

    def build(self, header=None):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        out = Path(temp.name)
        include = [HOOK.parent]
        if header is not None:
            (out / "mutant").mkdir()
            (out / "mutant" / HOOK.name).write_text(header, encoding="utf-8")
            include.insert(0, out / "mutant")
        environment, compiler, msvc = toolchain()
        return build_role_fixture(out, environment, compiler, msvc, include), environment

    def test_kick_keeps_the_role_of_the_thread(self):
        exe, environment = self.build()
        self.assertEqual(failed_role_cases(exe, environment), [])

    def test_mutant_kick_changes_the_role(self):
        # The hook of the first version gives each kicking thread the role of
        # the coordinator thread. The game thread then loses its waits.
        exe, environment = self.build(mutant(HOOK.read_text(encoding="utf-8"), *KICK_CHANGES_ROLE))
        self.assertEqual(failed_role_cases(exe, environment), ["game", "lane"])


if __name__ == "__main__":
    unittest.main()
