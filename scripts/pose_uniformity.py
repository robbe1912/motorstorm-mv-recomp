"""Uniformity of the motion on the screen: the [pose] lines of a ride against its tick positions.

Usage:
  python scripts/pose_uniformity.py RUN [--max-move 50]
  python scripts/pose_uniformity.py --test

A run is a folder that holds native.err, or a file that holds the lines. The
log must hold the [pose] lines of MS_POSE_INTERPOLATION_LOG=1 and the [fidv]
lines of MS_FIDELITY_LOG=1. The tool reads the last block of the log, the
lines after the last countdown end marker. GO is the first tick at which the
median speed of the vehicles is above 0.2 m/s (scripts/fid_compare.py).

The tool reads the vehicles in the order of their slots. The slot of a
vehicle ID is its difference from 00F0C0FF. For each vehicle:
- display: the distance between the shown positions (px, py, pz of [pose])
  of two consecutive presents, f and f + 1, after GO. A distance above
  --max-move is a respawn or a teleport: the tool leaves it out and counts it.
- ticks: the distance between the positions of two consecutive [fidv] ticks
  after GO.
Each series gives its count, mean, standard deviation and coefficient of
variation, cv = sd / mean. The sd is the sample standard deviation. The cv
of the ticks is the reference. The cv of the display is the judder of the
screen. Without interpolation the display steps by the tick plan: 1, 2, 2
ticks per present gives about 0.28. With interpolation the display moves
with the wall time and its cv is near the cv of the present intervals.

Output: the present intervals of slot 0, one table with a row per vehicle,
then two verdict lines. The first verdict is the vehicle of slot 0. The
second verdict is the mean of the cv of each vehicle:
  uniformity: cv_display=<x> cv_ticks=<y>
  uniformity-all: cv_display=<x> cv_ticks=<y>
A display that moves with the wall time has the cv of the present intervals
as its floor.
Exit 0 when the tool ran. Exit 1 without [pose] lines after GO, without GO,
or when --test fails.
"""
import argparse
import math
from pathlib import Path
import re
import statistics
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from fid_compare import MARKER, go_tick, read  # noqa: E402

POSE = re.compile(rb'\[pose\] f=(\d+) i=(\d+) present_us=(\d+) ticks=(\d+) span=(\d+) alpha=([-\d.]+)'
                  rb' active=(\d+) w=(\d+) n=(\d+) px=([-\d.]+) py=([-\d.]+) pz=([-\d.]+)(?: a=([-\d.]+))?')
VEHICLE = re.compile(rb'\[fidv\] k=(\d+) id=([0-9A-F]+) px=([-\d.e]+) py=([-\d.e]+) pz=([-\d.e]+)')
ID_BASE = 0x00F0C0FF  # the vehicle ID of slot 0
DEFAULT_MAX_MOVE = 50.0  # m: a larger distance between two presents or two ticks is a respawn


def distance(a, b):
    return math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b)))


def stats(values):
    """(count, mean, sd, cv). The sd is the sample standard deviation."""
    count = len(values)
    if count < 2:
        return count, 0.0, 0.0, float('inf')
    mean = statistics.fmean(values)
    sd = statistics.stdev(values)
    return count, mean, sd, sd / mean if mean else float('inf')


def moves(points, max_move):
    """The distances between the neighbours of one series, and the count of
    the distances above `max_move`. A point is (key, position). Neighbours
    are points with keys n and n + 1."""
    kept, dropped = [], 0
    for (key, a), (next_key, b) in zip(points, points[1:]):
        if next_key != key + 1:
            continue
        d = distance(a, b)
        if d > max_move:
            dropped += 1
            continue
        kept.append(d)
    return kept, dropped


def last_block(path, blocks):
    """(presents, ticks, go) of the last block of the log. presents: slot to
    the list of (f, position, active) of the presents after GO. ticks: slot
    to {k: position} after GO. go is the k of GO, or None."""
    last = blocks[-1] if blocks else {}
    go = go_tick(last)
    presents = {}
    if go is not None:
        # The [pose] line holds no tick number. The presents after GO are the
        # [pose] lines of the last block that follow its [fidv] line of GO.
        with open(path, 'rb') as handle:
            markers = sum(1 for line in handle if line.startswith(MARKER))
        after_go = False
        with open(path, 'rb') as handle:
            for line in handle:
                if line.startswith(MARKER):
                    markers -= 1
                    continue
                if markers:
                    continue
                found = VEHICLE.match(line)
                if found:
                    if int(found.group(1)) == go:
                        after_go = True
                    continue
                found = POSE.match(line)
                if found and after_go:
                    slot = int(found.group(2))
                    presents.setdefault(slot, []).append(
                        (int(found.group(1)), (float(found.group(10)), float(found.group(11)),
                                               float(found.group(12))), int(found.group(3)),
                         int(found.group(7))))
    ticks = {}
    for k in sorted(last):
        if go is not None and k < go:
            continue
        for identifier, fields in last[k]['vehicles'].items():
            slot = int(identifier, 16) - ID_BASE
            ticks.setdefault(slot, {})[k] = tuple(float(fields[f]) for f in ('px', 'py', 'pz'))
    return presents, ticks, go


def mean_cv(rows, part):
    """The mean of the cv of one series (1 display, 2 ticks) over the vehicles
    with a finite cv."""
    values = [row[part][3] for row in rows if math.isfinite(row[part][3])]
    return statistics.fmean(values) if values else float('inf')


def uniformity(run, max_move):
    """(rows, verdict, verdict_all, go, presents, dropped, interval stats) or
    an error text. A row is (slot, display stats, tick stats, active presents).
    The verdict takes the vehicle of slot 0. The verdict of all vehicles is
    the mean of the cv of each vehicle."""
    blocks, path = read(run)
    presents, ticks, go = last_block(path, blocks)
    if go is None:
        return None, 'no GO in the last block: no tick with a median speed above 0.2 m/s'
    rows, dropped = [], 0
    for slot in sorted(presents):
        display, count = moves([(f, position) for f, position, _, _ in presents[slot]], max_move)
        dropped += count
        tick_series, count = moves(sorted(ticks.get(slot, {}).items()), max_move)
        dropped += count
        rows.append((slot, stats(display), stats(tick_series),
                     sum(1 for _, _, _, active in presents[slot] if active)))
    if not rows:
        return None, f'no [pose] line after GO (k={go}) in the last block'
    verdict = f'uniformity: cv_display={rows[0][1][3]:.4f} cv_ticks={rows[0][2][3]:.4f}'
    verdict_all = (f'uniformity-all: cv_display={mean_cv(rows, 1):.4f} '
                   f'cv_ticks={mean_cv(rows, 2):.4f}')
    # The present intervals of slot 0 (present_us of [pose]): the display of a
    # uniform motion moves with them, so their cv is the floor of the cv of the
    # display.
    intervals = [us for _, _, us, _ in presents[rows[0][0]]]
    return (rows, verdict, verdict_all, go, sum(len(v) for v in presents.values()), dropped,
            stats(intervals))


def table(rows, go, presents, dropped, max_move, interval):
    n, mean, sd, cv = interval
    return [f'block after the last marker: go={go} presents after GO={presents} '
            f'distances above {max_move:g} m left out={dropped}',
            f'present interval of slot 0: n={n} mean={mean / 1000:.3f} ms sd={sd / 1000:.3f} ms cv={cv:.4f}',
            ' slot  presents  active   disp_mean    disp_sd   disp_cv    ticks   tick_mean    tick_sd   tick_cv',
            *(f'{slot:5d}  {np:8d}  {active:6d}  {mean:10.4f}  {sd:9.4f}  {cv:9.4f}  {nt:7d}  {tmean:10.4f}'
              f'  {tsd:9.4f}  {tcv:9.4f}'
              for slot, (np, mean, sd, cv), (nt, tmean, tsd, tcv), active in rows)]


def render(run, result, max_move):
    rows, verdict, verdict_all, go, presents, dropped, interval = result
    return [f'run: {run}', *table(rows, go, presents, dropped, max_move, interval), verdict, verdict_all]


def synthetic(stepped, gap, teleport):
    """The lines of a test log. The vehicles move 1 m per tick after GO. GO
    is k = 5. The presents before GO hold junk. The block before the last
    marker holds junk. `stepped` shows the pose of the last tick with the
    plan 1, 2, 2. Without `stepped` the display moves 5/3 m per present.
    `gap` leaves out the present 30. `teleport` moves the display 100 m at
    the present 45."""
    lines = [b'[pose] f=900 i=0 present_us=0 ticks=1 span=1 alpha=0.5 active=0 w=0 n=0 px=77 py=77 pz=77',
             MARKER]
    for k in range(60):
        x = max(0, k - 5)
        speed = 0.0 if k < 5 else 1.0
        lines.append(f'[fidv] k={k} id=00F0C0FF px={x} py=0 pz=0 qx=0 qy=0 qz=0 qw=1 '
                     f'vx=0 vy={speed} vz=0 wx=0 wy=0 wz=0'.encode())
        if k < 5:
            lines.append(b'[pose] f=900 i=0 present_us=0 ticks=1 span=1 alpha=0.5 active=0 w=0 n=0 px=77 py=77 pz=77')
    plan, tick = (1, 2, 2), 0
    for f in range(1, 61):
        shown = tick if stepped else f * 1.625  # exact in binary: the cv of the smooth pose is 0
        if f == 30 and gap:
            continue
        if f == 45 and teleport:
            shown += 100
        lines.append(f'[pose] f={f} i=0 present_us=16667 ticks={plan[(f - 1) % 3]} span=1 alpha=0.5 '
                     f'active={int(not stepped)} w=0 n=0 px={shown} py=0 pz=0 a=0.5'.encode())
        tick += plan[(f - 1) % 3]
    return lines


def self_test(tmp):
    """The reader on two synthetic logs. Prints POSE_UNIFORMITY_TEST ok or FAILED."""
    def run(name, **options):
        path = tmp / f'test_{name}.log'
        path.write_bytes(b'\n'.join(synthetic(**options)) + b'\n')
        return uniformity(path, DEFAULT_MAX_MOVE)
    problems = []
    stepped = run('stepped', stepped=True, gap=True, teleport=True)
    smooth = run('smooth', stepped=False, gap=False, teleport=False)
    for name, result in (('stepped', stepped), ('smooth', smooth)):
        if result[0] is None:
            problems.append(f'{name}: {result[1]}')
    if not problems:
        (rows, verdict, verdict_all, go, presents, dropped, interval) = stepped
        (_, (n, mean, sd, cv), (m, tmean, tsd, tcv), active), = rows[:1]
        # 57 pairs of consecutive presents, 2 distances of the teleport: 55. The ticks 5..59
        # give 54 pairs. The steps 1, 2, 2 without the distances of the gap and of the teleport
        # give the expected cv of the display.
        plan = [1, 2, 2]
        steps = [plan[(f - 1) % 3] for f in range(1, 60) if f not in (29, 30, 44, 45)]
        expected = statistics.stdev(steps) / statistics.fmean(steps)
        if (go, n, m, dropped, active) != (5, 55, 54, 2, 0):
            problems.append(f'stepped: go {go}, display count {n}, tick count {m}, dropped {dropped}, active {active}')
        if abs(cv - expected) > 1e-9 or not 0.27 < cv < 0.30 or tcv > 1e-9:
            problems.append(f'stepped: cv_display {cv}, expected {expected}, cv_ticks {tcv}')
        (_, (n, mean, sd, cv), (m, tmean, tsd, tcv), active), = smooth[0][:1]
        if (n, m, active) != (59, 54, 60) or cv > 1e-12 or tcv > 1e-9:
            problems.append(f'smooth: counts {n} {m} active {active}, cv_display {cv}, cv_ticks {tcv}')
        verdict_wanted = f'uniformity: cv_display={expected:.4f} cv_ticks=0.0000'
        if verdict != verdict_wanted or verdict_all != verdict_wanted.replace('uniformity', 'uniformity-all', 1):
            problems.append(f'verdicts: {verdict!r} {verdict_all!r}')
    if problems:
        print('POSE_UNIFORMITY_TEST FAILED: ' + '; '.join(problems))
        return 1
    print(f'POSE_UNIFORMITY_TEST ok: cv_display of the stepped pose {expected:.4f}, of the smooth pose 0.0000, '
          'cv_ticks 0.0000, GO at k=5, gap and teleport left out')
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('run', nargs='?', help='a run folder with native.err, or a log file')
    parser.add_argument('--max-move', type=float, default=DEFAULT_MAX_MOVE,
                        help=f'a distance above this many meters between two presents or two ticks is a respawn; the tool leaves it out (default {DEFAULT_MAX_MOVE:g})')
    parser.add_argument('--test', action='store_true', help='run the test of the reader on synthetic logs')
    arguments = parser.parse_args()
    if arguments.test:
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            return self_test(Path(folder))
    if not arguments.run:
        parser.error('give a run, or --test')
    result = uniformity(arguments.run, arguments.max_move)
    if result[0] is None:
        print(result[1])
        return 1
    print('\n'.join(render(arguments.run, result, arguments.max_move)))
    return 0


if __name__ == '__main__':
    sys.exit(main())
