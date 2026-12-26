"""Relative motion of the shown bike, rider and camera: the [pose-nodes] and [pose-camera] lines of a ride.

Usage: python scripts/pose_relative.py RUN [--from S] [--to S]     python scripts/pose_relative.py --test

A run is a folder that holds native.err, or a file that holds the lines of
MS_POSE_INTERPOLATION_LOG=1. The tool takes the presents in which the vehicle
moves above 2 m/s. For each present it puts the position of the rider of the
first vehicle into the frame of this vehicle, and the position of the vehicle
that the camera follows into the frame of the camera. A picture with one
presentation time moves these points smoothly. The tool reports the
second difference of each series in millimetres (median, p95 and the count of
reversals above 10 mm on both sides). The rows:
  base    Character + 0x10 against the bike
  root    the scene root of the rider against the bike
  bike    the first vehicle on its own path
  view    the followed vehicle against the camera, as the player sees it. It
          is the vehicle with the smallest median distance to the camera.
"""
import argparse
import math
from pathlib import Path
import re
import sys

NODES = re.compile(r'\[pose-nodes\] f=(\d+) i=0 present_us=(\d+) .*? vr=(\S+) hw=(\S+) rr=(\S+) rs=(\S+)')
POSE = re.compile(r'\[pose\] f=(\d+) i=(\d+) .*? px=(\S+) py=(\S+) pz=(\S+)')
CAMERA = re.compile(r'\[pose-camera\] f=(\d+) present_us=\d+ record=\S+ cut=(\d) fov=(\S+) m=(\S+) root=(\S+) bone=(\S+)')


def matrix(text):
    """16 finite numbers, or None: a menu can log the matrix of an unset camera."""
    try:
        values = [float(v) for v in text.split(',')]
    except ValueError:
        return None
    return values if len(values) == 16 and all(map(math.isfinite, values)) else None


def inside(frame, point):
    """The point in the frame of a matrix with its axes in rows."""
    d = [point[i] - frame[12 + i] for i in range(3)]
    return [sum(d[k] * frame[row * 4 + k] for k in range(3)) for row in range(3)]


def read(lines):
    frames = {}
    for line in lines:
        match = NODES.search(line)
        if match:
            f = frames.setdefault(int(match[1]), {})
            f.update(us=int(match[2]), bike=matrix(match[4]) or matrix(match[3]), base=matrix(match[5]))
        match = POSE.search(line)
        if match:
            frames.setdefault(int(match[1]), {})[int(match[2])] = [float(match[i]) for i in (3, 4, 5)]
        match = CAMERA.search(line)
        if match:
            f = frames.setdefault(int(match[1]), {})
            f.update(cut=match[2] == '1', camera=matrix(match[4]), root=matrix(match[5]))
    return [(k, frames[k]) for k in sorted(frames)]


def second_differences(series):
    """|x[i+1] - 2 x[i] + x[i-1]| and the count of reversals above 10 mm on both sides."""
    out, reversals = [], 0
    for a, b, c in zip(series, series[1:], series[2:]):
        if a is None or b is None or c is None:
            continue
        out.append(sum((c[i] - 2 * b[i] + a[i]) ** 2 for i in range(3)) ** 0.5)
        reversals += any((b[i] - a[i]) * (c[i] - b[i]) < 0 and min(abs(b[i] - a[i]), abs(c[i] - b[i])) > 0.01
                         for i in range(3))
    return sorted(out), reversals


def followed(frames):
    """The index of the vehicle that the camera follows."""
    distance = {}
    for _, f in frames:
        for index in range(32):
            if index in f and f.get('camera') and not f.get('cut'):
                distance.setdefault(index, []).append(math.dist(f[index], f['camera'][12:15]))
    return min(distance, key=lambda index: sorted(distance[index])[len(distance[index]) // 2]) if distance else None


def moving(frames, position, start, stop):
    """One flag per present: the vehicle moves and the camera did not cut."""
    clock, past, out = 0.0, [], []
    for number, f in frames:
        clock += f.get('us', 0) / 1e6
        bike = position(f)
        # The speed over the last 0.25 s: without interpolation the shown bike
        # stands still between two ticks. A lost line starts a new window.
        past = [p for p in past if p[0] >= clock - 0.25] if bike and past and number == past[-1][2] + 1 else []
        speed = 0.0
        if bike:
            if past and clock - past[0][0] > 0.1:
                speed = math.dist(bike, past[0][1]) / (clock - past[0][0])
            past.append((clock, bike, number))
        out.append(2.0 < speed < 150.0 and start <= clock <= stop and not f.get('cut'))
    return out


def report(frames, start, stop):
    rows = {name: [] for name in ('base', 'root', 'bike', 'view')}
    for (_, f), use in zip(frames, moving(frames, lambda f: f['bike'][12:15] if f.get('bike') else None, start, stop)):
        for name in ('base', 'root'):
            rows[name].append(inside(f['bike'], f[name][12:15]) if use and f.get(name) else None)
        rows['bike'].append(f['bike'][12:15] if use else None)
    target = followed(frames)
    for (_, f), use in zip(frames, moving(frames, lambda f: f.get(target), start, stop)):
        rows['view'].append(inside(f['camera'], f[target]) if use and f.get('camera') else None)
    lines = {}
    for name, series in rows.items():
        values, reversals = second_differences(series)
        if values:
            lines[name] = (len(values), 1000 * values[len(values) // 2], 1000 * values[int(len(values) * .95)], reversals)
    return lines


def text(m, x, y=0.0):
    m = list(m)
    m[12], m[13] = x, y
    return ','.join(f'{v:.4f}' for v in m)


def test():
    unit = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]
    def ride(jitter):
        for f in range(200):
            x = 0.2 * f
            yield (f'[pose-nodes] f={f} i=0 present_us=10000 ticks=0 riders=1 vr={text(unit, x)} hw={text(unit, x)} '
                   f'rr={text(unit, x + jitter * (f % 2))} rs=- n=0')
            yield f'[pose] f={f} i=3 present_us=10000 px={x + jitter * (f % 2):.4f} py=0.0 pz=0.0 a=0.5'
            yield f'[pose] f={f} i=4 present_us=10000 px={x + 9:.4f} py=0.0 pz=0.0 a=0.5'
            yield (f'[pose-camera] f={f} present_us=10000 record=00000001 cut=0 fov=1.0 '
                   f'm={text(unit, x - 5)} root={text(unit, x, jitter * (f % 2))} bone=-')
    smooth, rough = (report(read(ride(j)), 0, 1e9) for j in (0.0, 0.1))
    assert smooth['base'][2] < 0.2 and smooth['root'][3] == 0 and smooth['view'][2] < 0.2, smooth
    assert abs(rough['base'][2] - 200) < 1 and rough['root'][3] > 180 and rough['view'][3] > 180, rough
    print('PASS pose relative')


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('run', nargs='?', type=Path)
    parser.add_argument('--from', dest='start', type=float, default=0.0, help='seconds of the log')
    parser.add_argument('--to', dest='stop', type=float, default=1e9)
    parser.add_argument('--test', action='store_true')
    arguments = parser.parse_args()
    if arguments.test:
        return test()
    path = arguments.run / 'native.err' if arguments.run.is_dir() else arguments.run
    with path.open(encoding='utf-8', errors='replace') as source:
        lines = report(read(source), arguments.start, arguments.stop)
    if not lines:
        sys.exit('No [pose-nodes] lines with a moving bike')
    print(f'{"":8}{"presents":>9}{"median mm":>11}{"p95 mm":>9}{"reversals":>11}')
    for name, (count, median, high, reversals) in lines.items():
        print(f'{name:8}{count:9}{median:11.1f}{high:9.1f}{reversals:11}')


if __name__ == '__main__':
    main()
