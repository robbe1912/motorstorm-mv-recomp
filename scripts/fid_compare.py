"""Compares two fidelity logs of the physics (the [fid] lines of MS_FIDELITY_LOG=1).

Usage:
  python scripts/fid_compare.py RUN_A RUN_B [--align go|countdown|block]
                                      [--pos-m 0.001] [--speed-m 0.001] [--deg 0.01]
                                      [--dead-m 0.002 0.01] [--brief] [--json FILE]
  python scripts/fid_compare.py RUN [--jitter-only] [--dead-m 0.002 0.01]
  python scripts/fid_compare.py --test

A run is a folder that holds native.err, or a file that holds the lines. The
log holds positions in meters and speeds in meters per second.
A session holds more than one race: k restarts at each [dt5] countdown end
marker. The tool uses the last block of the log (the ticks after the last
marker) and aligns the two runs:
  go         k = 0 at GO. GO is the first tick of the last block at which the
             median speed of the vehicles is above 0.2 m/s. The ticks before
             GO keep negative numbers: the block before the last block comes
             first.
  countdown  k = 0 at the countdown end before the race. The ticks of the
             race follow the ticks of that block.
  block      k as logged in the last block.
The compare of two runs gives, per field group, the maximum and the mean
absolute difference, the first tick above a limit and the count of the ticks
that are equal: vehicle position in m, vehicle speed in m/s, vehicle
orientation in degrees (the angle between the two quaternions), rider bones
in m, the chase camera in m.
The chaos report of a pair gives the largest difference over the 80 ticks
before GO, the difference over the 10 ticks before GO, the position
difference of each vehicle at GO, the growth of the mean difference per tick
(least squares of log10 over GO+3 to GO+30), the ratio from one tick to the
next after GO, and the first ticks at which the mean difference passes
0.01 m, 0.1 m and 1 m.
Per run, one jitter summary line and one jitter table per dead band: the
sign reversals of the second difference per 100 ticks for each vehicle
position component and each rider bone component, in meters.
Exit 0 when the tool ran, 1 when a run has no [fid] line or when --test
fails.
"""
import argparse
import json
import math
from pathlib import Path
import re
import statistics
import sys

LINE = re.compile(rb'^\[(fid|fidv|fidb|fidc)\] (.*)$')
FIELD = re.compile(r'(\w+)=([^ ]+)')
MARKER = b'[dt5] countdown end'
GO_SPEED = 0.2  # m/s: the median speed of the vehicles at GO
POSITION = ('px', 'py', 'pz')
# group, kind, fields, scale to the unit of the report (None: a quaternion), limit option
GROUPS = [
    ('vehicle position (m)', 'vehicles', POSITION, 1.0, 'pos_m'),
    ('vehicle speed (m/s)', 'vehicles', ('vx', 'vy', 'vz'), 1.0, 'speed_m'),
    ('vehicle orientation (deg)', 'vehicles', ('qx', 'qy', 'qz', 'qw'), None, 'deg'),
    ('rider bones (m)', 'riders', ('b0', 'b1', 'b2', 'b3'), 1.0, 'pos_m'),
    ('camera (m)', 'camera', ('px', 'py', 'pz', 'dx', 'dy', 'dz'), 1.0, 'pos_m'),
]
CHAOS_LIMITS = (0.01, 0.1, 1.0)  # m
SPAWN_TICKS = 80  # ticks before GO of the largest difference
PRE_TICKS = 10  # ticks before GO of the settled difference
GROWTH_WINDOW = (3, 30)  # ticks after GO of the growth fit
RATIO_TICKS = 10  # per-tick ratios of the mean difference after GO


def blocks_of(lines):
    """The blocks of one log, each {k: tick}. A tick is dict(hash, vehicles,
    riders, camera). A block starts at each countdown end marker: k restarts
    at 0 there."""
    blocks, current = [], {}
    for line in lines:
        if line.startswith(MARKER):
            if current:
                blocks.append(current)
            current = {}
            continue
        m = LINE.match(line.rstrip(b'\r\n'))
        if not m:
            continue
        kind, rest = m.group(1).decode('ascii'), m.group(2).decode('ascii', 'replace')
        fields = dict(FIELD.findall(rest))
        k = int(fields.pop('k'))
        tick = current.setdefault(k, dict(hash=None, vehicles={}, riders={}, camera=None))
        if kind == 'fid':
            tick['hash'] = fields.get('h')
        elif kind == 'fidv':
            tick['vehicles'][fields.pop('id')] = fields
        elif kind == 'fidb':
            tick['riders'][fields.pop('id')] = fields
        else:
            tick['camera'] = fields
    if current:
        blocks.append(current)
    return blocks


def read(path):
    """(blocks, path of the file)."""
    path = Path(path)
    if path.is_dir():
        found = [path / 'native.err', *sorted(path.glob('*/native.err'))]
        path = next((p for p in found if p.is_file()), None)
        if path is None:
            raise SystemExit(f'fid_compare: no native.err under {path}')
    with open(path, 'rb') as f:
        return blocks_of(f), path


def go_tick(block):
    """The k of GO in a block: the first tick at which the median speed of the
    vehicles is above GO_SPEED. None without such a tick."""
    for k in sorted(block):
        speeds = sorted(math.sqrt(sum(float(v[f]) ** 2 for f in ('vx', 'vy', 'vz')))
                        for v in block[k]['vehicles'].values())
        if speeds and statistics.median(speeds) > GO_SPEED:
            return k
    return None


def align(blocks, mode):
    """(ticks by k, GO). GO is the k of GO in the result: 0 in the mode go,
    the k of the countdown line in the mode countdown, the k of the last
    block in the mode block. None when the last block has no GO. Without a
    block: ({}, None)."""
    if not blocks:
        return {}, None
    last = blocks[-1]
    before = blocks[-2] if len(blocks) > 1 else {}
    offset = max(before) + 1 if before else 0
    if mode == 'block':
        ticks = dict(last)
    else:
        ticks = {**before, **{k + offset: tick for k, tick in last.items()}}
    go = go_tick(last)
    if go is None:
        return ticks, None
    if mode == 'go':
        return {k - go - offset: tick for k, tick in ticks.items()}, 0
    return ticks, go + (offset if mode == 'countdown' else 0)


def vector_diff(a, b, scale):
    """The absolute differences of the components of one field, in the unit of the report."""
    return [abs(float(x) - float(y)) * scale for x, y in zip(a.split(','), b.split(','))]


def quaternion_angle(a, b):
    """The angle between two orientations, in degrees."""
    dot = sum(abs(float(x) * float(y)) for x, y in zip(a.split(','), b.split(',')))
    return math.degrees(2.0 * math.acos(min(1.0, dot)))


def part(tick, kind):
    """The items of one group of a tick: {id: fields}."""
    if kind == 'camera':
        return {'camera': tick['camera']} if tick['camera'] is not None else {}
    return tick[kind]


def compare(a, b, limits):
    """The report of run a against run b."""
    ka, kb = sorted(a), sorted(b)
    common = sorted(set(ka) & set(kb))
    report: dict = dict(ticks_a=len(ka), ticks_b=len(kb), common=len(common),
                  missing_a=sorted(set(kb) - set(ka)), missing_b=sorted(set(ka) - set(kb)),
                  equal_ticks=sum(1 for k in common if a[k] == b[k]),
                  hash_equal=sum(1 for k in common if a[k]['hash'] == b[k]['hash']), groups=[])
    for name, kind, fields, scale, option in GROUPS:
        limit = limits[option]
        rows, tick_equal = {}, []
        for k in common:
            left, right = part(a[k], kind), part(b[k], kind)
            same_tick = left.keys() == right.keys()
            for key in left:  # the log order, not the order of a set of hashed ids
                if key not in right:
                    continue
                row = rows.setdefault(key, dict(id=key, max=0.0, sum=0.0, count=0, first=None, equal=0))
                present = [field for field in fields if field in left[key] and field in right[key]]
                same = len(present) == len(fields) and all(left[key][field] == right[key][field]
                                                           for field in fields)
                if scale is None:
                    # One value for the four fields: the angle between the quaternions.
                    pairs = ([('orientation', quaternion_angle(','.join(left[key][f] for f in fields),
                                                   ','.join(right[key][f] for f in fields)))]
                             if len(present) == len(fields) else [])
                else:
                    pairs = [(field, value) for field in present
                             for value in vector_diff(left[key][field], right[key][field], scale)]
                for field, value in pairs:
                    row['sum'] += value
                    row['count'] += 1
                    row['max'] = max(row['max'], value)
                    if value > limit and row['first'] is None:
                        row['first'] = dict(k=k, id=key, field=field, value=value)
                row['equal'] += same
                same_tick = same_tick and same
            tick_equal.append(same_tick)
        for row in rows.values():
            row['mean'] = row['sum'] / row['count'] if row['count'] else 0.0
        count = sum(r['count'] for r in rows.values())
        whole = dict(id='all', max=max((r['max'] for r in rows.values()), default=0.0),
                     count=sum(r['count'] for r in rows.values()),
                     mean=sum(r['sum'] for r in rows.values()) / count if count else 0.0,
                     first=min((r['first'] for r in rows.values() if r['first']),
                               key=lambda f: (f['k'], -f['value'], f['id']), default=None),
                     equal=sum(tick_equal))
        report['groups'].append(dict(group=name, limit=limit, all=whole, ids=[rows[i] for i in sorted(rows)]))
    return report


def distances(ta, tb):
    """{vehicle id: |pa - pb| in m} for the vehicles of two ticks."""
    return {vid: math.sqrt(sum((float(va[f]) - float(tb['vehicles'][vid][f])) ** 2 for f in POSITION))
            for vid, va in ta['vehicles'].items() if vid in tb['vehicles']}


def chaos(a, b, ref_a, ref_b):
    """The chaos report of two aligned lines. ref_a and ref_b are the k of GO
    in each line. A window of n ticks before GO covers the ticks k in
    [-n, -1] of the reference."""
    def pair(k):
        ta, tb = a.get(ref_a + k), b.get(ref_b + k)
        return distances(ta, tb) if ta is not None and tb is not None else None

    spawn = [(v, k, vid) for k in range(-SPAWN_TICKS, 0) for d in [pair(k)] if d for vid, v in d.items()]
    pre = [(v, k, vid) for k in range(-PRE_TICKS, 0) for d in [pair(k)] if d for vid, v in d.items()]
    at_go = pair(0) or {}
    means = {}
    span = max(max(a) - ref_a, max(b) - ref_b)
    for k in range(0, span + 1):
        d = pair(k)
        if d:
            means[k] = statistics.fmean(d.values())
    xs = [k for k in range(GROWTH_WINDOW[0], GROWTH_WINDOW[1] + 1) if k in means and means[k] > 0.0]
    factor = None
    if len(xs) >= 2:
        ys = [math.log10(means[k]) for k in xs]
        mx, my = statistics.fmean(xs), statistics.fmean(ys)
        slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sum((x - mx) ** 2 for x in xs)
        factor = 10.0 ** slope
    first = {}
    for limit in CHAOS_LIMITS:
        first[limit] = next((k for k in sorted(means) if means[k] > limit), None)
    ratios = [means[k + 1] / means[k] if k in means and k + 1 in means and means[k] > 0.0 else None
              for k in range(RATIO_TICKS)]

    def window(pairs):
        """The largest difference of a window of ticks, the tick and the
        vehicle of the largest difference, the mean of all differences and
        the count of the ticks."""
        top = max(pairs, default=(0.0, None, None))
        return dict(max=top[0], k=top[1], id=top[2],
                    mean=statistics.fmean(v for v, _, _ in pairs) if pairs else 0.0,
                    ticks=len({k for _, k, _ in pairs}))

    return dict(reference_a=ref_a, reference_b=ref_b, pre=window(pre), spawn=window(spawn), ratios=ratios,
                at_go=dict(mean=statistics.fmean(at_go.values()) if at_go else 0.0,
                           max=max(at_go.values(), default=0.0), vehicles=at_go),
                growth=dict(factor=factor, ticks=len(xs)),
                first={str(limit): k for limit, k in first.items()}, means=means)


def reversals(values, dead):
    """The count of sign reversals of the second difference of a series in
    meters. Only second differences above the dead band take part."""
    signs = []
    for i in range(1, len(values) - 1):
        d = values[i + 1] - 2.0 * values[i] + values[i - 1]
        if abs(d) > dead:
            signs.append(d > 0)
    return sum(1 for x, y in zip(signs, signs[1:]) if x != y)


def jitter(ticks, dead):
    """The jitter table of one run. A series is one component of the position
    of a vehicle or of one bone of a rider. The second difference needs three
    ticks in a row: a gap in k starts a new run. per_100 is per 100 triples."""
    series = {}
    for k in sorted(ticks):
        for key, fields in ticks[k]['vehicles'].items():
            for field in POSITION:
                series.setdefault(('vehicle', key, field), {})[k] = float(fields[field])
        for key, fields in ticks[k]['riders'].items():
            for bone in ('b0', 'b1', 'b2', 'b3'):
                for c, axis in enumerate('xyz'):
                    series.setdefault(('rider', key, bone + axis), {})[k] = float(fields[bone].split(',')[c])
    table = []
    for (kind, key, name), points in sorted(series.items()):
        rev, triples, run = 0, 0, []
        for k in sorted(points):
            if run and k != run[-1] + 1:
                rev += reversals([points[q] for q in run], dead)
                triples += max(len(run) - 2, 0)
                run = []
            run.append(k)
        rev += reversals([points[q] for q in run], dead)
        triples += max(len(run) - 2, 0)
        table.append(dict(kind=kind, id=key, component=name, reversals=rev, triples=triples,
                          per_100=rev * 100.0 / triples if triples else 0.0))
    return table


def jitter_summary(table):
    """(series, reversals, per 100) of a jitter table."""
    triples = sum(r['triples'] for r in table)
    rev = sum(r['reversals'] for r in table)
    return dict(series=len(table), reversals=rev, triples=triples,
                per_100=rev * 100.0 / triples if triples else 0.0)


def summary_line(label, ticks, deads, summaries):
    parts = [f"FID_JITTER run={label} ticks={len(ticks)}"]
    for dead, whole in zip(deads, summaries):
        parts.append(f"dead_m={dead:g} series={whole['series']} reversals={whole['reversals']} "
                     f"per100={whole['per_100']:.2f}")
    return ' | '.join(parts)


def table_lines(label, per_run, deads):
    """The detailed jitter tables of one run, one per dead band."""
    out = []
    for dead, table in zip(deads, per_run):
        out.append(f"JITTER {label}: sign reversals of the second difference per 100 ticks, "
                   f"dead band {dead:g} m")
        out.append(f"{'kind':8} {'id':10} {'component':10} {'reversals':>9} {'triples':>8} {'per 100':>9}")
        for row in table:
            out.append(f"{row['kind']:8} {row['id']:10} {row['component']:10} {row['reversals']:9d} "
                       f"{row['triples']:8d} {row['per_100']:9.2f}")
    return out


def render(report, chaos_report, labels, deads, tables, go, brief=False):
    out = [f"FID_COMPARE ticks a={report['ticks_a']} b={report['ticks_b']} common={report['common']} "
           f"equal={report['equal_ticks']} hash_equal={report['hash_equal']} go_a={go[0]} go_b={go[1]}",
           f"missing in a: {len(report['missing_a'])} ticks, first {report['missing_a'][:10]}",
           f"missing in b: {len(report['missing_b'])} ticks, first {report['missing_b'][:10]}",
           f"{'group':26} {'id':10} {'pairs':>5} {'max':>12} {'mean':>12}  first above the limit            equal ticks"]
    for g in report['groups']:
        for row in [g['all']] + g['ids']:
            first = 'none' if row['first'] is None else (
                f"k={row['first']['k']} id={row['first']['id']} {row['first']['field']} {row['first']['value']:.6g}")
            out.append(f"{g['group']:26} {row['id']:10} {row['count']:5} {row['max']:12.6f} {row['mean']:12.6f}  "
                       f"{first + ' (' + format(g['limit'], 'g') + ')':38} {row['equal']}")
    c = chaos_report
    found = go[0] is not None and go[1] is not None
    reference = ('GO: the first tick after the last countdown end with median vehicle speed above '
                 f'{GO_SPEED:g} m/s' if found else 'k = 0 of the alignment (the tool found no GO in a run)')
    spawn = c['spawn']
    where = f" at k={spawn['k']} (vehicle {spawn['id']})" if spawn['ticks'] else ''
    out.append(f"CHAOS reference: {reference}")
    out.append(f"  largest difference over the {SPAWN_TICKS} ticks before GO: {spawn['max']:.6g} m{where}, "
               f"mean {spawn['mean']:.6g} m, {spawn['ticks']} ticks")
    pre = c['pre']
    where = f" at k={pre['k']} (vehicle {pre['id']})" if pre['ticks'] else ''
    out.append(f"  settled difference over the {PRE_TICKS} ticks before GO: largest {pre['max']:.6g} m{where}, "
               f"mean {pre['mean']:.6g} m, {pre['ticks']} ticks")
    vehicles = ', '.join(f"{vid} {v:.6g} m" for vid, v in sorted(c['at_go']['vehicles'].items()))
    out.append(f"  position difference at GO: mean {c['at_go']['mean']:.6g} m, max {c['at_go']['max']:.6g} m")
    out.append(f"  per vehicle at GO: {vehicles or 'none'}")
    growth = c['growth']
    factor = f"{growth['factor']:.4f} per tick" if growth['factor'] is not None else 'none'
    out.append(f"  growth of the mean difference: {factor} (least squares of log10 over GO+"
               f"{GROWTH_WINDOW[0]}..GO+{GROWTH_WINDOW[1]}, {growth['ticks']} ticks)")
    ratios = ', '.join('none' if r is None else f"{r:.3g}" for r in c['ratios'])
    out.append(f"  ratio of the mean difference from one tick to the next, GO+0..GO+{RATIO_TICKS}: {ratios}")
    passed = ', '.join(f"{float(limit):g} m at "
                       f"{'GO+' + str(k) if k is not None else 'never'}" for limit, k in c['first'].items())
    out.append(f"  the mean difference passes {passed}")
    if not brief:
        for label, per_run in zip(labels, tables):
            out += table_lines(label, per_run, deads)
    identical = (report['common'] > 0 and report['equal_ticks'] == report['common']
                 and not report['missing_a'] and not report['missing_b'])
    out.append(f"FID_VERDICT {'identical' if identical else 'different'} common={report['common']} "
               f"equal={report['equal_ticks']}")
    return '\n'.join(out)


def block_text(count, speed=0.0, offset=None, peak=0.0, peaks=(), drop=()):
    """The lines of one block of count ticks: two vehicles, one rider, the
    camera. speed is the speed of both vehicles in m/s, or a function of k.
    offset(k) adds a value in m to px of every vehicle."""
    out = []
    for k in range(count):
        if k in drop:
            continue
        x = 100.0 + 0.5 * k + (offset(k) if offset else 0.0)
        v = speed(k) if callable(speed) else speed
        out.append(f'[fid] k={k} h={k * 2654435761 % (1 << 64):016x}')
        for i, vid in enumerate(('00F0C0FF', '00F0C100')):
            out.append(f'[fidv] k={k} id={vid} px={x + 10 * i:.9g} py=2 pz=-3 qx=0 qy=0 qz=0 qw=1 '
                       f'vx=0 vy={v:.9g} vz=0 wx=0 wy=0 wz=0')
        bone = peak if k in peaks else 0.0
        out.append(f'[fidb] k={k} id=00F0C0FF ch=01020304 b0=0,0,0 b1={bone:.9g},0,0 b2=0,0,0 b3=0,0,0')
        out.append(f'[fidc] k={k} px=1 py=2 pz=3 dx=0 dy=0 dz=1')
    return out


def log_text(*blocks):
    """The lines of a log with one or more blocks. A countdown end marker
    stands between two blocks."""
    lines = []
    for i, block in enumerate(blocks):
        if i:
            lines.append('[dt5] countdown end frames=1 us=-544560 wall_ms=3013')
        lines += block
    return [line.encode() + b'\n' for line in lines]


def chaos_text(offset):
    """A log of two blocks for the chaos report: 100 ticks of the countdown,
    then 60 ticks of the race. Both vehicles run at 0.5 m/s from tick 4 of the
    race, so GO is tick 104 of the line. offset(k) adds a value in m to px, k
    being the tick of the line (the race block starts at 100)."""
    return log_text(block_text(100, offset=offset),
                    block_text(60, speed=lambda k: 0.0 if k < 4 else 0.5, offset=lambda k: offset(k + 100)))


def self_test(limits, deads):
    """The cases with authored logs. Returns the failed checks."""
    failed = []

    def check(name, ok):
        if not ok:
            failed.append(name)

    a, _ = align(blocks_of(log_text(block_text(10))), 'block')
    b, _ = align(blocks_of(log_text(block_text(10))), 'block')
    r = compare(a, b, limits)
    check('identical logs give zero everywhere',
          all(g['all']['max'] == 0.0 and g['all']['mean'] == 0.0 and g['all']['first'] is None and g['all']['equal'] == 10
              for g in r['groups']) and r['equal_ticks'] == 10 and r['hash_equal'] == 10)
    tables = ([jitter(a, d) for d in deads], [jitter(b, d) for d in deads])
    text = render(r, chaos(a, b, 0, 0), ('a', 'b'), deads, tables, (None, None))
    check('identical logs: the verdict is identical', 'FID_VERDICT identical' in text)
    changed, _ = align(blocks_of(log_text(block_text(10, offset=lambda k: 0.002 if k == 5 else 0.0))), 'block')
    r = compare(a, changed, limits)
    group = next(g for g in r['groups'] if g['group'].startswith('vehicle position'))
    first = group['all']['first']
    check('one changed float names its k, id and field',
          first is not None and (first['k'], first['id'], first['field']) == (5, '00F0C0FF', 'px')
          and abs(first['value'] - 0.002) < 1e-9 and group['all']['equal'] == 9
          and all(g['all']['max'] == 0.0 for g in r['groups'] if g is not group))
    dropped, _ = align(blocks_of(log_text(block_text(10, drop=(3,)))), 'block')
    r = compare(a, dropped, limits)
    check('a missing tick names the k', r['missing_b'] == [3] and r['common'] == 9)
    check('dead band: second differences of 1.5 mm give no reversal at 2 mm and two reversals at 0',
          reversals([0, 0, 0.00075, 0, 0.00075, 0], 0.002) == 0
          and reversals([0, 0, 0.00075, 0, 0.00075, 0], 0.0) == 3
          and reversals([0, 0, 0.0015, 0, 0.0015, 0], 0.002) == 2)
    flat, _ = align(blocks_of(log_text(block_text(10))), 'block')
    zigzag, _ = align(blocks_of(log_text(block_text(10, peak=0.003, peaks=(2, 4, 6, 8)))), 'block')
    row = lambda table: next(x for x in table if x['kind'] == 'rider' and x['component'] == 'b1x')  # noqa: E731
    check('two self-made logs: 0 and 7 reversals at 2 mm, 0 at 10 mm',
          row(jitter(flat, 0.002))['reversals'] == 0 and row(jitter(zigzag, 0.002))['reversals'] == 7
          and row(jitter(zigzag, 0.002))['triples'] == 8 and row(jitter(zigzag, 0.01))['reversals'] == 0)
    summary = summary_line('a', zigzag, (0.002, 0.01), [jitter_summary(jitter(zigzag, 0.002)),
                                                       jitter_summary(jitter(zigzag, 0.01))])
    check('the jitter summary line names both dead bands',
          'dead_m=0.002' in summary and 'reversals=7' in summary and 'dead_m=0.01' in summary
          and summary.endswith('reversals=0 per100=0.00'))
    # Chaos: the difference is 2 mm before GO and grows 1.8 times per tick.
    base = chaos_text(lambda k: 0.0)
    grown = chaos_text(lambda k: 0.002 if k < 104 else 0.001 * 1.8 ** (k - 104))
    ca, cb = blocks_of(base), blocks_of(grown)
    la, ga = align(ca, 'countdown')
    _, gb = align(cb, 'countdown')
    check('countdown alignment: the race follows the countdown block and GO is tick 104',
          len(la) == 160 and min(la) == 0 and ga == 104 and gb == 104)
    ma, gma = align(ca, 'go')
    mb, gmb = align(cb, 'go')
    check('go alignment: k = 0 at GO, the ticks before GO are negative',
          len(ma) == 160 and min(ma) == -104 and gma == 0 and gmb == 0)
    last, gl = align(ca, 'block')
    check('block alignment uses the last block only', len(last) == 60 and min(last) == 0 and gl == 4)
    c = chaos(ma, mb, 0, 0)
    check('chaos: spawn offset 2 mm over 80 ticks, 1 mm at GO, growth 1.8, first ticks GO+4, GO+8, GO+12',
          abs(c['spawn']['max'] - 0.002) < 1e-12 and c['spawn']['ticks'] == 80
          and abs(c['at_go']['mean'] - 0.001) < 1e-12 and c['at_go']['vehicles'] == {'00F0C0FF': c['at_go']['mean'],
                                                                                       '00F0C100': c['at_go']['mean']}
          and abs(c['growth']['factor'] - 1.8) < 1e-4 and c['growth']['ticks'] == 28
          and c['first'] == {'0.01': 4, '0.1': 8, '1.0': 12}
          and abs(c['pre']['max'] - 0.002) < 1e-12 and c['pre']['ticks'] == 10
          and all(abs(r - 1.8) < 1e-3 for r in c['ratios']))
    print('FID_TEST ' + ('ok: identical, changed float, missing tick, dead band, reversal count, '
                         'jitter summary, countdown alignment, go alignment, block alignment, chaos'
                         if not failed else 'FAILED: ' + ', '.join(failed)))
    return failed


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('runs', nargs='*', type=Path, help='two run folders or two files (one with --jitter-only)')
    parser.add_argument('--align', choices=('go', 'countdown', 'block'), default='go',
                        help='k = 0 at GO (default), at the countdown end before the race, or as logged')
    parser.add_argument('--pos-m', type=float, default=0.001, help='limit of a position difference in m')
    parser.add_argument('--speed-m', type=float, default=0.001, help='limit of a speed difference in m/s')
    parser.add_argument('--deg', type=float, default=0.01, help='limit of an orientation difference in degrees')
    parser.add_argument('--dead-m', type=float, nargs='+', default=[0.002, 0.01],
                        help='dead bands of the jitter tables in m')
    parser.add_argument('--jitter-only', action='store_true', help='only the jitter lines of one or two runs')
    parser.add_argument('--brief', action='store_true', help='no detailed jitter tables')
    parser.add_argument('--json', type=Path, help='write the report to this file')
    parser.add_argument('--test', action='store_true', help='run the cases with authored logs')
    args = parser.parse_args()
    limits = dict(pos_m=args.pos_m, speed_m=args.speed_m, deg=args.deg)
    deads = sorted(args.dead_m)
    if args.test:
        return 1 if self_test(limits, deads) else 0
    wanted = (1, 2) if args.jitter_only else (2,)
    if len(args.runs) not in wanted:
        parser.error('two runs' if not args.jitter_only else 'one or two runs')
    loaded = [read(run) for run in args.runs]
    if any(not blocks for blocks, _ in loaded):
        print('fid_compare: a run has no [fid] line', file=sys.stderr)
        return 1
    labels = ('a', 'b')[:len(loaded)]
    # go: the k of GO in the aligned line of each run (0 in the mode go).
    lines, go = [], []
    for blocks, _ in loaded:
        ticks, found = align(blocks, args.align)
        lines.append(ticks)
        go.append(found)
    tables = [[jitter(ticks, dead) for dead in deads] for ticks in lines]
    summary_lines = [summary_line(label, ticks, deads, [jitter_summary(table) for table in per_run])
                     for label, ticks, per_run in zip(labels, lines, tables)]
    print('\n'.join(summary_lines))
    if args.jitter_only:
        for label, per_run in zip(labels, tables):
            print('\n'.join(table_lines(label, per_run, deads)))
        return 0
    a, b = lines
    report = compare(a, b, limits)
    chaos_report = chaos(a, b, go[0] or 0, go[1] or 0)
    print(f"fid_compare: a={loaded[0][1]} (blocks {len(loaded[0][0])}, last block {len(loaded[0][0][-1])} ticks) "
          f"b={loaded[1][1]} (blocks {len(loaded[1][0])}, last block {len(loaded[1][0][-1])} ticks) "
          f"align={args.align}")
    print(render(report, chaos_report, labels, deads, tables, go, args.brief))
    if args.json:
        args.json.write_text(json.dumps(dict(report=report, chaos=chaos_report,
                                            jitter_a=tables[0], jitter_b=tables[1]), indent=2),
                             encoding='utf-8')
    return 0


if __name__ == '__main__':
    sys.exit(main())
