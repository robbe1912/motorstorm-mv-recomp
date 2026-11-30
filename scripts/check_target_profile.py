"""Checks of scripts/target_profile.py: the Steam Deck budget for a native run.

Run: python scripts/check_target_profile.py
"""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import psutil

sys.path.insert(0, str(Path(__file__).resolve().parent))
import target_profile as target

MACHINE_LOGICAL = psutil.cpu_count(logical=True) or 0

# Commits 64 MiB blocks until the list has 16 of them or the system refuses one.
ALLOCATE = '''
chunks = []
try:
    for index in range(16):
        chunk = bytearray(64 * 1024 * 1024); chunk[::4096] = bytes(len(chunk[::4096])); chunks.append(chunk)
except MemoryError:
    print('memory error'); raise SystemExit(0)
print('all allocated')
'''

# Four grandchildren turn for 1 second of wall time each; the sum of their CPU time is printed.
SPIN = '''
import subprocess, sys
code = "import time; end = time.perf_counter() + 1.0\\nwhile time.perf_counter() < end: pass\\nprint(round(time.process_time(), 2))"
children = [subprocess.Popen([sys.executable, '-c', code], stdout=subprocess.PIPE, text=True) for _ in range(4)]
print(round(sum(float(child.communicate()[0]) for child in children), 2))
'''

# Waits for the go file, then prints the number of processors the process may run on.
COUNT = '''
import ctypes, pathlib, sys, time
while not pathlib.Path(sys.argv[1]).exists(): time.sleep(0.01)
kernel = ctypes.WinDLL('kernel32', use_last_error=True)
kernel.GetCurrentProcess.restype = ctypes.c_size_t
kernel.GetProcessAffinityMask.argtypes = [ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t), ctypes.POINTER(ctypes.c_size_t)]
process, system = ctypes.c_size_t(), ctypes.c_size_t()
kernel.GetProcessAffinityMask(kernel.GetCurrentProcess(), ctypes.byref(process), ctypes.byref(system))
print(bin(process.value).count('1'))
'''


def run(code, *arguments, memory_bytes=None, cpu_share=None, affinity=None, go=None):
    """A child under the given limits; it returns its exit code, output and error text."""
    child = subprocess.Popen([sys.executable, '-c', code, *arguments], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    process = target.open_process(child.pid)
    try:
        limits = target.JobLimits(process, memory_bytes=memory_bytes, cpu_share_percent=cpu_share) if memory_bytes or cpu_share else None
        if affinity:
            psutil.Process(child.pid).cpu_affinity(affinity)
        if go:
            Path(go).write_text('go')
        out, err = child.communicate(timeout=60)
    finally:
        target.CloseHandle(process)
    if limits:
        limits.close()
    return child.returncode, out.strip(), err.strip()


class TopologyTests(unittest.TestCase):
    def test_machine_has_physical_cores_with_logical_processors(self):
        cores = target.logical_cores()
        self.assertGreaterEqual(len(cores), 1)
        self.assertEqual(sorted(bit for core in cores for bit in core), list(range(MACHINE_LOGICAL)))

    def test_stride_takes_both_halves_of_the_core_list(self):
        cores = [[2 * index, 2 * index + 1] for index in range(6)]
        self.assertEqual(target.choose_cores(cores, 4), [[0, 1], [6, 7], [2, 3], [8, 9]])
        self.assertEqual(target.choose_cores(cores, 1), [[0, 1]])
        self.assertEqual(sorted(target.choose_cores(cores, 9)), cores)

    def test_zero_cores_are_refused(self):
        with self.assertRaises(ValueError):
            target.choose_cores([[0], [1]], 0)

    def test_deck_share_is_the_thread_count_over_the_clock_scale(self):
        self.assertEqual(target.deck_cpu_share(12), 33)
        self.assertEqual(target.deck_cpu_share(12, threads=8, clock_scale=1.0), 67)
        self.assertEqual(target.deck_cpu_share(8), 50)

    def test_bad_clock_scale_is_refused(self):
        with self.assertRaises(ValueError):
            target.deck_cpu_share(12, clock_scale=0)

    def test_affinity_keeps_the_machine_processors_when_the_deck_has_more(self):
        self.assertEqual(target.deck_affinity([[0, 1], [2, 3]], 4), [0, 1, 2, 3])
        self.assertEqual(target.deck_affinity([[0, 1], [2, 3]], 4, machine_logical=4), [])


class JobTests(unittest.TestCase):
    def test_commit_limit_stops_allocation_of_the_child(self):
        self.assertEqual(run(ALLOCATE, memory_bytes=256 * 1024 * 1024)[:2], (0, 'memory error'))
        self.assertEqual(run(ALLOCATE)[:2], (0, 'all allocated'))

    def test_hard_cap_cuts_the_cpu_time_of_the_children(self):
        _, free, _ = run(SPIN)
        _, capped, _ = run(SPIN, cpu_share=5)
        free, capped = float(free), float(capped)
        self.assertGreaterEqual(capped, 0.1)
        self.assertLess(capped, 0.5 * free)

    def test_share_outside_one_to_hundred_is_refused_and_the_job_closes(self):
        child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])
        try:
            handles = psutil.Process().num_handles()
            process = target.open_process(child.pid)
            try:
                with self.assertRaises(ValueError) as raised:
                    target.JobLimits(process, cpu_share_percent=0)
                self.assertIn('1..100', str(raised.exception))
            finally:
                target.CloseHandle(process)
            self.assertEqual(psutil.Process().num_handles(), handles)
        finally:
            child.kill(); child.wait(timeout=10)

    def test_close_releases_the_job_handle_and_repeats(self):
        handles = psutil.Process().num_handles()
        process = target.open_process(psutil.Process().pid)
        try:
            limits = target.JobLimits(process, memory_bytes=8 << 30)
            self.assertEqual(psutil.Process().num_handles(), handles + 2)
            limits.close()
            self.assertIsNone(limits.handle)
            self.assertEqual(psutil.Process().num_handles(), handles + 1)
            limits.close()
        finally:
            target.CloseHandle(process)


class AffinityTests(unittest.TestCase):
    def test_child_runs_on_the_chosen_processors(self):
        processors = target.deck_affinity(target.logical_cores(), 4)
        self.assertEqual(len(processors), min(2 * target.DECK_CORES, MACHINE_LOGICAL))
        with tempfile.TemporaryDirectory() as directory:
            go = Path(directory) / 'go'
            self.assertEqual(run(COUNT, str(go), affinity=processors, go=go), (0, str(len(processors)), ''))



class BudgetTests(unittest.TestCase):
    def test_budget_limits_a_live_child_and_records_what_it_applied(self):
        machine = psutil.cpu_count(logical=True)
        with tempfile.TemporaryDirectory() as directory:
            go = Path(directory) / 'go'
            child = subprocess.Popen([sys.executable, '-c', COUNT, str(go)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            budget = target.DeckBudget(psutil.Process(child.pid))
            record = budget.record
            go.write_text('go')
            out, err = child.communicate(timeout=30)
            budget.close()
        self.assertEqual((child.returncode, err), (0, ''))
        self.assertEqual(record, {'profile': 'deck', 'cores': min(target.DECK_CORES, len(target.logical_cores())),
                                  'logical_processors': record['logical_processors'],
                                  'cpu_share_percent': target.deck_cpu_share(machine), 'memory_bytes': 8 << 30, 'machine_logical': machine})
        self.assertEqual(out.strip(), str(len(record['logical_processors']) or machine))

    def test_gpu_memory_of_a_process_is_a_count_or_absent(self):
        used = target.gpu_memory_bytes(psutil.Process().pid)
        if used is not None:
            self.assertGreaterEqual(used, 0)

if __name__ == '__main__':
    unittest.main()
