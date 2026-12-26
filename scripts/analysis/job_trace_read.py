"""Read the binary job path trace (job_trace.bin) of a run, entirely offline.

Usage: job_trace_read.py JOB_TRACE_BIN [--caller 0x8AC670] [--last N]

Prints the count of each kind, then one block per wait of the caller:
duration, time to the first commit in the waited range, commits in the wait,
kernel runs in the wait, and a lane table. Each lane row splits the time of the
wait into idle, run with the waited workload, run with another workload and
vehicle kernel (time inside the native vehicle kernel).
"""
import argparse
from bisect import bisect_left
from collections import Counter
from pathlib import Path
import struct
import sys

MAGIC = 0x4A425431
HEADER_BYTES = 4096
RECORD_BASE = 64
RECORD_BYTES = 64
# Layout of the file that the game writes (src/motorstorm/job_trace.h): SLOTS
# slots of 2**EVENT_BITS events of EVENT_BYTES bytes after one header page. The
# launcher creates a file of this size before the game starts.
SLOTS, EVENT_BITS, EVENT_BYTES = 32, 22, 16

def file_bytes():
    """Size of the event file, in bytes."""
    return HEADER_BYTES + SLOTS * (1 << EVENT_BITS) * EVENT_BYTES

WAIT_START, WAIT_END, KERNEL_ENTER, KERNEL_EXIT, COMMIT, ADD_JOB = 1, 2, 3, 4, 5, 6
LANE_PICK, LANE_PICK_NONE, LANE_RUN_BEGIN, LANE_RUN_END, LANE_PARK = 10, 11, 12, 13, 14
LANE_WAKE, LANE_PASS, LANE_KICK, LANE_POLL = 15, 16, 17, 18
KINDS = {
    WAIT_START: 'wait_start', WAIT_END: 'wait_end', KERNEL_ENTER: 'kernel_enter',
    KERNEL_EXIT: 'kernel_exit', COMMIT: 'commit', ADD_JOB: 'add_job',
    LANE_PICK: 'pick', LANE_PICK_NONE: 'pick_none', LANE_RUN_BEGIN: 'run_begin',
    LANE_RUN_END: 'run_end', LANE_PARK: 'park', LANE_WAKE: 'wake', LANE_PASS: 'pass',
    LANE_KICK: 'kick', LANE_POLL: 'poll',
}
ROLE_PPU, ROLE_KERNEL, ROLE_LANE = 1, 2, 16
COMMIT_IN_RANGE = 0x80000000
STATES = ('idle', 'waited', 'other', 'vehicle')
US = 1e6


def decode(code):
    """Return (kind, role, lane): kind bits 0..7, role bits 8..15, lane bits 16..23."""
    return code & 0xFF, (code >> 8) & 0xFF, (code >> 16) & 0xFF


def lane_of(code):
    """Lane of one event: the lane bits, else the lane role of the thread."""
    kind, role, lane = decode(code)
    return lane if lane else role - ROLE_LANE if role >= ROLE_LANE else None


class Event:
    __slots__ = ('t', 'code', 'value')

    def __init__(self, t, code, value):
        self.t, self.code, self.value = t, code, value

    kind = property(lambda self: decode(self.code)[0])
    lane = property(lambda self: lane_of(self.code))
    wid = property(lambda self: self.value >> 16)


class Trace:
    """All kept events of all threads in time order, plus the header facts."""

    def __init__(self, path):
        self.events, self.lines, self.dropped = [], [], 0
        counts = Counter()
        with Path(path).open('rb') as file:
            data = file.read(HEADER_BYTES)
            if len(data) < HEADER_BYTES or struct.unpack_from('<I', data)[0] != MAGIC:
                raise ValueError(f'{path} is not a job_trace.bin file')
            version, event_size, slots = struct.unpack_from('<III', data, 4)
            bits = struct.unpack_from('<I', data, 24)[0]
            self.frequency = struct.unpack_from('<Q', data, 16)[0]
            if version != 1 or event_size != EVENT_BYTES or not self.frequency or not 0 < bits <= 24:
                raise ValueError(f'{path}: unsupported job_trace.bin header')
            capacity = 1 << bits
            for slot in range(slots):
                count, dropped, role, lane, thread, state = struct.unpack_from('<QQIIII', data, RECORD_BASE + slot * RECORD_BYTES)
                self.dropped += dropped
                if count or state:
                    self.lines.append(f'slot={slot} role={role} lane={lane} thread={thread} state={state} count={count} dropped={dropped}')
                start = max(0, count - capacity)
                base = HEADER_BYTES + slot * capacity * EVENT_BYTES
                # One read per slot: the event region of a slot, from its first kept event.
                file.seek(base + start * EVENT_BYTES)
                raw = file.read((count - start) * EVENT_BYTES)
                if len(raw) != (count - start) * EVENT_BYTES:
                    raise ValueError(f'{path}: slot {slot} ends inside the file')
                self.events.extend(Event(*fields) for fields in struct.iter_unpack('<QII', raw))
                counts[role] += count
        for role in sorted(role for role, count in counts.items() if count):
            self.lines.append(f'role={role} count={counts[role]}')
        self.lines.append(f'dropped={self.dropped}')
        self.events.sort(key=lambda event: event.t)
        self.times = [event.t for event in self.events]

    def between(self, begin, end):
        """Events with begin <= t < end."""
        return self.events[bisect_left(self.times, begin):bisect_left(self.times, end)]

    def kind_counts(self):
        return Counter(KINDS.get(event.kind, 'unknown') for event in self.events)


def waited_wid(events):
    """Workload of the run that holds the first commit in the waited range."""
    run = None
    for event in events:
        if event.kind == LANE_RUN_BEGIN:
            run = event.wid
        elif event.kind == COMMIT and event.code & COMMIT_IN_RANGE and run is not None:
            return run
    return None


def lane_table(events, end, wid):
    """Time per lane and state inside the event window [first event, end).
    `wid` is the waited workload. A kernel run on a lane counts as vehicle time
    and leaves the run columns."""
    lanes = sorted({event.lane for event in events if event.lane is not None})
    table = {lane: dict.fromkeys(STATES, 0) for lane in lanes}
    for lane in lanes:
        row = table[lane]
        run, vehicle, start = None, False, None
        for event in events + [Event(end, KERNEL_EXIT, 0)]:
            if event.lane not in (None, lane) or event.kind not in (LANE_RUN_BEGIN, LANE_RUN_END, KERNEL_ENTER, KERNEL_EXIT):
                continue
            if start is not None:
                if vehicle:
                    row['vehicle'] += event.t - start
                elif run is None:
                    row['idle'] += event.t - start
                else:
                    row['waited' if run == wid else 'other'] += event.t - start
            start = event.t
            if event.kind == LANE_RUN_BEGIN:
                run = event.wid
            elif event.kind == LANE_RUN_END:
                run = None
            elif event.kind == KERNEL_ENTER:
                vehicle = True
            elif event.kind == KERNEL_EXIT:
                vehicle = False
    return table


def wait_reports(trace, caller, last=0):
    """One report per completed wait of the caller, in time order.

    The kinds of the events select the waits, not the role of the thread. A
    game thread that kicked a lane had the kernel role in its later events
    (traces written before the kick kept the role of its thread)."""
    reports = []
    begin = None
    for event in trace.events:
        kind = event.kind
        if kind == WAIT_START and caller in (None, event.value):
            begin = event
        elif kind == WAIT_END and begin is not None:
            events = trace.between(begin.t, event.t)
            commits = [item for item in events if item.kind == COMMIT]
            wanted = [item for item in commits if item.code & COMMIT_IN_RANGE]
            wid = waited_wid(events)
            reports.append(dict(
                duration=event.value, first_commit=wanted[0].t - begin.t if wanted else None,
                commits=len(commits), wanted_commits=len(wanted),
                kernel_runs=sum(1 for item in events if item.kind == KERNEL_ENTER),
                waited_wid=wid, lanes=lane_table(events, event.t, wid)))
            begin = None
    return reports[-last:] if last else reports


def format_report(index, report, frequency):
    us = lambda ticks: 'none' if ticks is None else f'{ticks * US / frequency:.1f}'
    lines = [f'wait {index}: duration_us={us(report["duration"])} '
             f'first_commit_us={us(report["first_commit"])} commits={report["commits"]} '
             f'in_range={report["wanted_commits"]} kernel_runs={report["kernel_runs"]} '
             f'waited_wid={report["waited_wid"]}',
             f'{"lane":>4}  {"idle_us":>9}  {"waited_us":>9}  {"other_us":>8}  {"vehicle_us":>10}']
    for lane, states in sorted(report['lanes'].items()):
        lines.append(f'{lane:>4}  {us(states["idle"]):>9}  {us(states["waited"]):>9}  '
                     f'{us(states["other"]):>8}  {us(states["vehicle"]):>10}')
    return lines


def header_lines(trace):
    """Header facts: clock frequency, count per thread role, dropped events, count per kind."""
    return [f'frequency={trace.frequency}'] + trace.lines + [
        f'{name}={count}' for name, count in sorted(trace.kind_counts().items())]


def render(trace, caller, last=0):
    """All output lines of one trace."""
    lines = ['kinds:'] + header_lines(trace)
    reports = wait_reports(trace, caller, last)
    lines.append(f'waits_of_caller={len(reports)}')
    for index, report in enumerate(reports, 1):
        lines.append('')
        lines += format_report(index, report, trace.frequency)
    return lines


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('job_trace_bin', type=Path)
    parser.add_argument('--caller', default='0x8AC670', help='guest return address of the waited call')
    parser.add_argument('--last', type=int, default=0, help='only the last N waits of the caller')
    args = parser.parse_args(argv)
    try:
        trace = Trace(args.job_trace_bin)
        lines = render(trace, int(args.caller, 16), args.last)
    except (OSError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1
    print('\n'.join(lines))
    return 0


if __name__ == '__main__':
    sys.exit(main())
