"""Checks the build-time binding of the native kernel of the PVS job through the real lifted entry
of SPU image 210 (jobmod_056ac0eea1a6_e12270).

scripts/native_game_binding.py renames the lifted function jobmod_056ac0eea1a6_e12270_spu_func_00004030
to game_original_pvs_4030. The lifted name becomes a wrapper of motorstorm_pvs_entry_00004030.
This check applies the same script, with the contract of the visibility batch and the contract of
the kernel entry, to the generated unit on a private tree. It compiles the unit with the SPU
runtime, the adapter, the kernel and the visibility batch (the engines of temp/pvskernel/k5_build.py).

It replays the complete dumped jobs (temp/jobdump/pvs-race) from the entry of the job to its
return address. The replay engine compares every job with its dump: exit points, DMA records,
PUT bytes, guest memory and the local store. The dump holds the commands of the lifted path.
It runs five passes:
  native          the kernel runs. Kernel runs must be more than 0. The kernel must return from
                  the job main and must go on natively after lifted code. Every job must equal
                  its dump.
  control         the kernel runs, and a test hook stops it at 0x4208. That is after a lifted leaf
                  that sends a DMA GET with channel writes. The kernel must hand the code to the
                  lifted drain at the stop address. Every job must equal its dump.
  restart mutant  the control on an adapter mutant. The mutant puts the local store of the entry
                  back and runs the lifted entry again after the stop. Every stopped job must
                  differ from its dump. The check must reject the mutant.
  shadow          the kernel runs on a private copy of the context, the lifted code on the live
                  context. The kernel copy stops before the first lifted code. Every job must
                  equal its dump.
  shadow control  mode shadow, and the test hook stops the kernel copy at 0x4098.

The check needs local inputs: config/local.json (key elf), the generated lifted unit, the runtime
objects of temp/pvs/p2_build and the dumped jobs. Windows with clang-cl only.

The first part needs no local input. It audits the identity windows of the PVS_JOB contract of
scripts/native_game_binding.py and rejects each window mutant. --self-test runs that part only.

Usage: python scripts/check_pvs_kernel_binding.py [--jobs N] [--chunk N] [--parallel N] [--build] [--self-test]
"""
import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
sys.path.insert(0, str(ROOT / 'temp/pvskernel'))
import native_game_binding as binding  # noqa: E402

BINDING = ROOT / 'scripts/native_game_binding.py'
# The staged image of SPU image 210 in the local store.
IMAGE_BASE, IMAGE_END = 0x4000, 0x16660
# The mutable 16-byte slot of the module, and the two words the job writes while it runs: the
# arg-block pointer and the status flag. A window over one of them breaks the code identity from
# the second job on. The adapter then refuses every later job and the kernel never runs.
SLOT_BASE, SLOT_END = 0x16580, 0x16590
RUNTIME_DATA = (('arg-block pointer', 0x16640), ('status flag', 0x16650))
# The windows line of the contract. The block of PVS_JOB holds it once.
PVS_WINDOWS_LINE = '    windows=((0xf76f80, 0x4000, 0x12580), (0xf89510, 0x16590, 0xb0)))\n'
PVS_WINDOW_MUTANTS = {
    'window-runtime-data': '    windows=((0xf76f80, 0x4000, 0x12660),))\n',
    'window-mutable-slot': '    windows=((0xf76f80, 0x4000, 0x12590),))\n',
}
WINDOW = re.compile(r'\(\s*(0x[0-9a-f]+)\s*,\s*(0x[0-9a-f]+)\s*,\s*(0x[0-9a-f]+)\s*\)')


def pvs_block(source):
    """The source text of the PVS_JOB contract declaration."""
    match = re.search(r'PVS_JOB = Contract\(.*?windows=\(.*?\n', source, re.S)
    assert match, 'PVS_JOB contract not found'
    return match.group(0)


def mutant_source(source, name):
    """The binding script with the identity windows of PVS_JOB replaced by one mutant."""
    block = pvs_block(source)
    assert block.count(PVS_WINDOWS_LINE) == 1, 'the windows line of PVS_JOB changed shape'
    assert source.count(block) == 1, 'the block of PVS_JOB is not unique'
    return source.replace(block, block.replace(PVS_WINDOWS_LINE, PVS_WINDOW_MUTANTS[name]))


def audit_pvs_window(source):
    """Every identity window of PVS_JOB lies inside the staged image and holds code or constant
    data only: no runtime word and no part of the mutable slot. Returns the parsed windows."""
    windows = tuple(tuple(int(value, 16) for value in group) for group in WINDOW.findall(pvs_block(source)))
    assert windows, 'PVS_JOB declares no identity window'
    for _, address, count in windows:
        span = f'0x{address:x} + 0x{count:x}'
        assert IMAGE_BASE <= address and address + count <= IMAGE_END, (
            f'{span} leaves the staged image [0x{IMAGE_BASE:x}, 0x{IMAGE_END:x})')
        for what, data in RUNTIME_DATA:
            assert not address <= data < address + count, f'{span} covers the {what} 0x{data:x}'
        assert address + count <= SLOT_BASE or address >= SLOT_END, (
            f'{span} covers the mutable slot [0x{SLOT_BASE:x}, 0x{SLOT_END:x})')
    return windows


def audit_window():
    """The contract of the tree passes the audit, and each window mutant fails it."""
    source = BINDING.read_text(encoding='utf-8')
    windows = audit_pvs_window(source)
    assert windows == binding.PVS_JOB.windows, f'parsed {windows} != contract {binding.PVS_JOB.windows}'
    for name in sorted(PVS_WINDOW_MUTANTS):
        try:
            audit_pvs_window(mutant_source(source, name))
        except AssertionError as error:
            print('PVS_WINDOW_MUTANT_REJECTED', name, str(error))
        else:
            raise AssertionError(f'mutant survived: {name}')
    return windows


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--jobs', type=int, default=100000, help='number of complete jobs (default: all)')
    parser.add_argument('--chunk', type=int, default=25, help='jobs per engine process')
    parser.add_argument('--parallel', type=int, default=3)
    parser.add_argument('--build', action='store_true', help='compile the engine before the check')
    parser.add_argument('--self-test', action='store_true', help='audit the identity windows and stop')
    args = parser.parse_args(argv)
    windows = audit_window()
    print('PVS_WINDOW_CHECK', 'PASS',
          ' '.join(f'0x{address:x}+0x{count:x}' for _, address, count in windows))
    if args.self_test:
        print('PVS_KERNEL_BINDING_CHECK', 'PASS')
        return 0
    import k5_build  # noqa: E402
    k5_build.generate()
    engines = ROOT / 'temp/pvskernel/build'
    names = ('check', 'check-restart')
    if args.build or not all((engines / name / (name + '.exe')).exists() for name in names):
        args.engines, args.force = ','.join(names), ''
        k5_build.build(args)
    ok = k5_build.binding_check(args)
    print('PVS_KERNEL_BINDING_CHECK', 'PASS' if ok else 'FAIL')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
