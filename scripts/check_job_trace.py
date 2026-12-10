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
No game runs.

Run: python scripts/check_job_trace.py
"""

from pathlib import Path
import contextlib
import io
import re
import struct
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


def write_trace(path):
    capacity = 1 << BITS
    with Path(path).open("wb") as file:
        header = bytearray(4096)
        struct.pack_into("<IIIIQI", header, 0, reader.MAGIC, 1, 16, 32, FREQUENCY, BITS)
        file.write(header)
        for slot, count, dropped, role, lane, thread, state, events in SLOTS:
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


if __name__ == "__main__":
    unittest.main()
