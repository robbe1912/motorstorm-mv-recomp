#!/usr/bin/env python3
"""Writes copies of lifted SPU units whose block jumps use SPU_HOP (runtime/spu/spu_context.h).

The lifter writes a jump to another block with a known target as

    { ctx->pc = 0x12388; g_spu_trampoline_fn = <unit>_spu_func_00012388; return; }

and the drain loop calls the target. The copy says `{ SPU_HOP(ctx, 0x12388, <unit>_spu_func_00012388); }`:
the same state, and a tail call while the run has an open range. Nothing else of a unit changes. A jump
whose target is read from a register keeps its form.

Usage: spu_direct_hops.py --output DIR --report FILE --skip NAME[,NAME...] UNIT.c [UNIT.c ...]
The report holds one line for each copied unit: "<original>|<copy>|<number of jumps>".
"""
import argparse
import re
from pathlib import Path

JUMP = re.compile(r'ctx->pc = (0x[0-9A-Fa-f]+); g_spu_trampoline_fn = (\w+_spu_func_[0-9A-F]{8}|spu_func_[0-9A-F]{8}); return;')
QUEUE = re.compile(r'g_spu_trampoline_fn = (?!spu_indirect_branch;)')


def convert(text):
    """The text with SPU_HOP, and the number of jumps. A queued target in another form is an error."""
    def one(match):
        pc, target = match.group(1), match.group(2)
        if int(pc, 16) != int(target[-8:], 16):
            raise ValueError(f'the jump to {pc} queues {target}')
        return f'SPU_HOP(ctx, {pc}, {target});'
    result, count = JUMP.subn(one, text)
    left = QUEUE.search(result)
    if left:
        line = result.count('\n', 0, left.start()) + 1
        raise ValueError(f'line {line} queues a target in an unknown form')
    return result, count


def restore(text):
    """The inverse of convert."""
    return re.sub(r'SPU_HOP\(ctx, (0x[0-9A-Fa-f]+), (\w+)\);',
                  r'ctx->pc = \1; g_spu_trampoline_fn = \2; return;', text)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--report', type=Path, required=True)
    parser.add_argument('--skip', default='', help='directory names of units that keep their jumps')
    parser.add_argument('units', nargs='+', type=Path)
    args = parser.parse_args()
    skip = {name for name in args.skip.split(',') if name}
    names = {unit.parent.name for unit in args.units}
    if skip - names:
        raise SystemExit('unknown unit in --skip: ' + ', '.join(sorted(skip - names)))
    lines = []
    for unit in args.units:
        name = unit.parent.name
        if name in skip:
            continue
        with open(unit, encoding='utf-8', newline='') as file:
            text = file.read()
        try:
            changed, count = convert(text)
        except ValueError as error:
            raise SystemExit(f'{unit}: {error}')
        if restore(changed) != text:
            raise SystemExit(f'{unit}: the copy differs in more than its jumps')
        if not count:
            continue
        target = args.output / name
        target.mkdir(parents=True, exist_ok=True)
        for source, data in ((target / 'spu_recomp.h', (unit.parent / 'spu_recomp.h').read_bytes()),
                             (target / unit.name, changed.encode('utf-8'))):
            # An unchanged file keeps its time stamp: no new compile.
            if not source.exists() or source.read_bytes() != data:
                source.write_bytes(data)
        lines.append(f'{unit.as_posix()}|{(target / unit.name).as_posix()}|{count}')
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(''.join(line + '\n' for line in lines), encoding='utf-8')
    print(f'direct hops: {sum(int(line.rsplit("|", 1)[1]) for line in lines)} jumps in {len(lines)} units')


if __name__ == '__main__':
    main()
