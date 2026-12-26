"""SPU generated tree check: report a unit that is stale against its recorded minimum.

Run: python scripts/check_spu_tree.py [TREE]
     python scripts/check_spu_tree.py --self-test
TREE is a lifted SPU tree. Without TREE the check reads config/local.json:
key `spu_generated`, else `<generated>/spu`. The check reads text only. It
does not build, run the game or use the network.

Exit 0: every unit of the table is present and passes.
Exit 1: a unit of the table is missing or stale.
Exit 2: the tree or config/local.json is not found.

Stale means one of:
- the unit has fewer lifted functions than its minimum. A lifted function is
  one row of `spu_function_table[]` in the unit file `spu_recomp.c`. A stub
  for a target outside the unit is not a row and does not count.
- a required entry address of the unit is not a row.

The minimum of a unit is the function count of the reviewed tree of
2026-11-28. A higher count passes. Raise the minimum when a new reviewed
tree has more functions. A unit of the tree that is not in the table passes
with a note.

The table is `MINIMUM` below. Unit `spu_0001_at_00F06000` is the Havok image
`hkspursconstraint`. Its retained unit had 154 functions. The four job
entries 0x4080, 0x40C0, 0x7660 and 0x7BC0 were not lifted functions, so each
job went to the interpreter. The relift with `--auto-functions` has 910
functions. The split proof of that relift (0 defects) is the gate of the
carry; this check keeps the result in place.
"""
import argparse
import json
from pathlib import Path
import re
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / 'config/local.json'
UNIT_FILE = 'spu_recomp.c'
ROW = re.compile(r'^\s*\{ 0x([0-9A-Fa-f]+)u?, (\S+), "\2" \},?\s*$')

# Table: unit directory -> (minimum lifted functions, required entry addresses).
MINIMUM = {
    'flashATRAC': (89, ()),
    'flashATRAC_b2F780': (89, ()),
    'flashATRAC_b32880': (89, ()),
    'flashATRAC_b33880': (89, ()),
    'flashMP3': (174, ()),
    'jobmod_056ac0eea1a6_e12270': (917, ()),
    'jobmod_0b04db5f915b_e6230': (1584, ()),
    'jobmod_0c12886b2f86_e2100': (164, ()),
    'jobmod_16b664ad80c1_e7850': (312, ()),
    'jobmod_218cf6782924_ea9b0': (708, ()),
    'jobmod_3dfb7150a008_e12928': (953, ()),
    'jobmod_556b30b5e654_e12e20': (821, ()),
    'jobmod_8de1770ee613_e1cd40': (860, ()),
    'jobmod_9b7dc8fddc7c_e1540': (135, ()),
    'jobmod_b4196ba13cc2_eaf80': (501, ()),
    'mp3StereoJobCode': (1095, ()),
    'mp3SurroundJobCode': (792, ()),
    'mstream_dsp_dbg_compressor': (23, ()),
    'mstream_dsp_dbg_compressor_b2EF80': (23, ()),
    'mstream_dsp_dbg_reverb': (87, ()),
    'mstream_dsp_dbg_reverb_b2FD00': (87, (0x2FD90, 0x2FDA0, 0x30010)),
    'mstream_dsp_dbg_race_b2EF80': (7, (0x2F010, 0x2F078)),
    'spu_0000_at_00EDE500': (615, ()),
    'spu_0001_at_00F06000': (910, (0x4080, 0x7660)),
    'spu_0002_policy_10135e00': (189, ()),
}


def unit_rows(path):
    """Rows of the function table of one unit as (address, name). None when the file is not readable."""
    try:
        text = path.read_text(encoding='utf-8', errors='replace')
    except OSError:
        return None
    return [(int(m.group(1), 16), m.group(2)) for m in map(ROW.match, text.split('\n')) if m]


def check_tree(tree, table=MINIMUM):
    """Check one tree against one table. Return (report lines, problems)."""
    report, problems = [], []
    for unit, (minimum, entries) in sorted(table.items()):
        path = tree / unit / UNIT_FILE
        rows = unit_rows(path) if path.is_file() else None
        if rows is None:
            report.append(f'{unit}: MISSING')
            problems.append(f'{unit}: missing {UNIT_FILE}')
            continue
        state = 'ok'
        if len(rows) < minimum:
            state = 'STALE'
            problems.append(f'{unit}: {len(rows)} lifted functions, minimum {minimum}')
        addresses = {address for address, _ in rows}
        for entry in entries:
            if entry not in addresses:
                state = 'STALE'
                problems.append(f'{unit}: entry 0x{entry:X} is not a lifted function')
        need = ', entries ' + ', '.join(f'0x{entry:X}' for entry in entries) if entries else ''
        report.append(f'{unit}: {len(rows)} functions, minimum {minimum}{need}: {state}')
    known = set(table)
    for path in sorted(tree.glob('*/' + UNIT_FILE)):
        if path.parent.name not in known:
            report.append(f'{path.parent.name}: not in the table, no minimum')
    return report, problems


def default_tree():
    """Tree from config/local.json: key `spu_generated`, else `<generated>/spu`. Relative paths start at ROOT."""
    try:
        config = json.loads(CONFIG.read_text(encoding='utf-8'))
    except (OSError, ValueError) as error:
        raise SystemExit(f'config/local.json not readable: {error}')
    tree = Path(config.get('spu_generated', Path(config['generated']) / 'spu'))
    return tree if tree.is_absolute() else ROOT / tree


def self_test():
    """Authored trees under temp/self-tests: each defect must give exit 1, the sound trees exit 0."""
    table = {'unit_a': (3, ()), 'unit_b': (2, (0x20,))}
    base = ROOT / 'temp/self-tests/spu-tree'
    base.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix='authored-', dir=base))
    created = []

    def tree(name, units):
        root = folder / name
        for unit, addresses in units.items():
            folder_unit = root / unit
            folder_unit.mkdir(parents=True)
            created.append(folder_unit)
            lines = ['static const spu_func_entry spu_function_table[] = {']
            lines += [f'    {{ 0x{address:08X}u, {unit}_spu_func_{address:08X}, "{unit}_spu_func_{address:08X}" }},'
                      for address in addresses]
            lines.append('};')
            path = folder_unit / UNIT_FILE
            path.write_text('\n'.join(lines) + '\n', encoding='utf-8', newline='\n')
            created.append(path)
        created.append(root)
        return root

    def run(root):
        report, problems = check_tree(root, table)
        return problems, report

    failed = 0
    try:
        cases = [
            ('sound', tree('sound', {'unit_a': [0x10, 0x14, 0x18], 'unit_b': [0x20, 0x30]}), False, 0),
            ('more functions pass', tree('more', {'unit_a': [0x10, 0x14, 0x18, 0x1C], 'unit_b': [0x20, 0x30, 0x34]}), False, 0),
            ('fewer functions', tree('fewer', {'unit_a': [0x10, 0x14], 'unit_b': [0x20, 0x30]}), True, 1),
            ('entry absent', tree('entry', {'unit_a': [0x10, 0x14, 0x18], 'unit_b': [0x10, 0x30]}), True, 1),
            ('unit missing', tree('missing', {'unit_a': [0x10, 0x14, 0x18]}), True, 1),
            ('unknown unit passes', tree('unknown', {'unit_a': [0x10, 0x14, 0x18], 'unit_b': [0x20, 0x30],
                                                     'unit_new': [0x40]}), False, 0),
        ]
        for name, root, stale, count in cases:
            problems, report = run(root)
            ok = bool(problems) == stale and len(problems) == count
            if name == 'unknown unit passes' and not any('no minimum' in line for line in report):
                ok = False
            failed += not ok
            print(f'{"PASS" if ok else "FAIL"}: {name}: {problems}')
    finally:
        # Deepest paths first. Only the files and directories made above are removed.
        for path in sorted(created, key=lambda p: len(p.parts), reverse=True):
            path.rmdir() if path.is_dir() else path.unlink()
        folder.rmdir()
    print('PASS: authored SPU tree cases' if not failed else f'FAIL: {failed} case(s)')
    return 1 if failed else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('tree', nargs='?', type=Path, help='lifted SPU tree; default: key spu_generated of config/local.json')
    parser.add_argument('--self-test', action='store_true', help='check authored trees under temp/self-tests')
    args = parser.parse_args()
    if args.self_test:
        return self_test()
    tree = args.tree if args.tree is not None else default_tree()
    if not tree.is_dir():
        print(f'SPU tree not found: {tree}')
        return 2
    report, problems = check_tree(tree)
    print(f'SPU tree: {tree}')
    for line in report:
        print(line)
    if problems:
        print(f'FAIL: {len(problems)} stale or missing unit(s)')
        return 1
    print(f'PASS: {len(MINIMUM)} units; no unit is stale')
    return 0


if __name__ == '__main__':
    sys.exit(main())
