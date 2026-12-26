"""Lift manifest gate (#424), without the game.

Part 1 runs scripts/lift_manifest.py on a fake checkout: a fresh lift passes;
a changed lifter file, a required missing manifest, a manifest of the other
stage and a changed PPU patch table each give a problem that names the cause; the tree
comparison of --stamp-existing ignores lift.json and finds changed, missing
and extra files.
Part 2 drives scripts/project.py with a fake configuration, the lifter and
CMake replaced by recorders:
  - generate writes lift.json into the new tree;
  - generate --stamp-existing stamps an equal tree and refuses a different one;
  - build warns and continues on an unstamped tree by default;
  - build stops on an unstamped tree with --require-lift-manifest;
  - build stops on a stale tree and names both lifter hashes;
  - build --allow-stale-lift reaches CMake and records the tree hashes.
Part 3 hashes the lifter files of this checkout, so a renamed tool fails here.
"""
import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import lift_manifest  # noqa: E402
import project  # noqa: E402

FAILS = []


def check(cond, what):
    print(('ok   ' if cond else 'FAIL ') + what)
    if not cond:
        FAILS.append(what)


def fake_checkout(base):
    root = Path(base) / 'checkout'
    for stage in lift_manifest.STAGE_FILES:
        for rel in lift_manifest.STAGE_FILES[stage]:
            path = root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(f'# {rel}\n', encoding='utf-8')
    return root


def tree(base, name, files):
    path = Path(base) / name
    path.mkdir(parents=True)
    for rel, text in files.items():
        (path / rel).parent.mkdir(parents=True, exist_ok=True)
        (path / rel).write_text(text, encoding='utf-8')
    return path


def part1(base):
    root = fake_checkout(base)
    table = Path(base) / 'EBOOT_X.json'
    table.write_text('{"patches": []}\n', encoding='utf-8')
    ppu = tree(base, 'ppu', {'ppu_recomp.cpp_000.cpp': 'a'})
    spu = tree(base, 'spu', {'spu_workloads.c': 'b'})
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        found = lift_manifest.problems(ppu, 'ppu', patches=table, root=root)
    check(found == [] and len(out.getvalue().splitlines()) == 1
          and 'Warning: PPU tree' in out.getvalue() and 'no lift.json' in out.getvalue(),
          'missing manifest: one warning by default')
    check(lift_manifest.problems(ppu, 'ppu', patches=table, root=root, require_manifest=True)[0].find('--stamp-existing') > 0,
          'required missing manifest: the problem names --stamp-existing')
    lift_manifest.write(ppu, lift_manifest.manifest('ppu', patches=table, root=root))
    lift_manifest.write(spu, lift_manifest.manifest('spu', root=root))
    check(lift_manifest.problems(ppu, 'ppu', patches=table, root=root) == [], 'fresh PPU lift: no problem')
    check(lift_manifest.problems(spu, 'spu', root=root) == [], 'fresh SPU lift: no problem')
    for stage, rel in (('ppu', 'scripts/analysis/debug_elf_functions.py'),
                       ('spu', 'scripts/spu/jobmod_extra_funcs.json')):
        path = root / rel
        original = path.read_text(encoding='utf-8')
        path.write_text(original + '# changed\n', encoding='utf-8')
        found = lift_manifest.problems(ppu if stage == 'ppu' else spu, stage,
                                       patches=table if stage == 'ppu' else None, root=root)
        check(len(found) == 1 and rel in found[0], f'changed {rel}: the {stage.upper()} tree is stale')
        path.write_text(original, encoding='utf-8')
    old = lift_manifest.read(ppu)['lifter_sha256']
    lifter = root / 'vendor/ps3recomp/tools/ppu_lifter.py'
    lifter.write_text(lifter.read_text(encoding='utf-8') + '# changed\n', encoding='utf-8')
    found = lift_manifest.problems(ppu, 'ppu', patches=table, root=root)
    new = lift_manifest.lifter_digest(lift_manifest.lifter_hashes('ppu', root))
    check(len(found) == 1 and 'ppu_lifter.py' in found[0] and old[:16] in found[0] and new[:16] in found[0],
          'changed PPU lifter: one problem with the file and both hashes')
    check(lift_manifest.problems(spu, 'spu', root=root) == [], 'changed PPU lifter: the SPU tree stays valid')
    disasm = root / 'vendor/ps3recomp/tools/spu_disasm.py'
    disasm.write_text('# changed\n', encoding='utf-8')
    found = lift_manifest.problems(spu, 'spu', root=root)
    check(len(found) == 1 and 'spu_disasm.py' in found[0], 'changed SPU disassembler: the SPU tree is stale')
    lift_manifest.write(ppu, lift_manifest.manifest('ppu', patches=table, root=root))
    check(lift_manifest.problems(ppu, 'ppu', patches=None, root=root)[0].startswith('PPU tree'),
          'patch table dropped since the lift: problem')
    table.write_text('{"patches": [1]}\n', encoding='utf-8')
    check(len(lift_manifest.problems(ppu, 'ppu', patches=table, root=root)) == 1, 'patch table changed since the lift: problem')
    check('expected ppu' in lift_manifest.problems(spu, 'ppu', root=root)[0], 'SPU manifest read as PPU: problem')
    other = tree(base, 'ppu2', {'ppu_recomp.cpp_000.cpp': 'a'})
    check(lift_manifest.same_tree(ppu, other) == [], 'same_tree ignores lift.json')
    (other / 'ppu_recomp.cpp_000.cpp').write_text('c', encoding='utf-8')
    (other / 'extra.cpp').write_text('d', encoding='utf-8')
    check(lift_manifest.same_tree(ppu, other) == ['extra.cpp', 'ppu_recomp.cpp_000.cpp'], 'same_tree finds extra and changed files')


# The real runtime sources: the build reads their identity before CMake.
BUILD = ['build', '--ps3recomp-dir', str(ROOT / 'vendor/ps3recomp')]


class CMakeReached(Exception):
    pass


def run_project(argv, config):
    """Run project.main with a fake configuration; returns (exit message or None, CMake calls, lifter calls, output)."""
    cmake, lifts = [], []

    def fake_run(args, **kwargs):
        args = [str(x) for x in args]
        lifts.append(args)
        # The two lifting steps write their tree; the others only make inputs.
        if len(args) > 1 and Path(args[1]).name in ('ppu_lifter.py', 'lift_ms1_jobmods.py'):
            out = Path(args[args.index('--output' if '--output' in args else '--out') + 1])
            out.mkdir(parents=True, exist_ok=True)
            (out / 'unit.c').write_text(config['lift_text'], encoding='utf-8')

    def fake_logged_run(args, log_path, **kwargs):
        cmake.append([str(x) for x in args])
        raise CMakeReached()

    real_run = project.subprocess.run

    def no_taskkill(args, *a, **k):
        # build ends any running game before the relink; never here.
        return None if args and str(args[0]) == 'taskkill' else real_run(args, *a, **k)

    out = io.StringIO()
    message = None
    with mock.patch.object(project, 'config', lambda: config['c']), \
         mock.patch.object(project, 'ROOT', config['root']), \
         mock.patch.object(project, 'run', fake_run), \
         mock.patch.object(project, 'logged_run', fake_logged_run), \
         mock.patch.object(project, 'build_environment', lambda: {}), \
         mock.patch.object(project.subprocess, 'run', no_taskkill), \
         mock.patch.object(sys, 'argv', ['project.py'] + argv), \
         contextlib.redirect_stdout(out):
        try:
            project.main()
        except SystemExit as stop:
            message = str(stop)
        except CMakeReached:
            message = None
    return message, cmake, lifts, out.getvalue()


def part2(base):
    root = Path(base) / 'project'
    (root / 'temp').mkdir(parents=True)
    elf = Path(base) / 'EBOOT_TEST.elf'
    elf.write_bytes(b'\x7fELF not a game')
    generated = root / 'generated'
    c = {'elf': elf, 'generated': generated, 'ffmpeg': root, 'keys': root}
    config = {'c': c, 'root': root, 'lift_text': 'lifted A'}
    message, cmake, lifts, _ = run_project(['generate', '--stage', 'ppu'], config)
    ppu = generated / 'ppu'
    record = lift_manifest.read(ppu)
    check(message is None and record is not None and record['stage'] == 'ppu'
          and record['lifter_sha256'] == lift_manifest.lifter_digest(lift_manifest.lifter_hashes('ppu')),
          'generate --stage ppu writes lift.json of this lifter')
    message, *_ = run_project(['generate', '--stage', 'spu'], config)
    check(message is None and lift_manifest.read(generated / 'spu')['stage'] == 'spu', 'generate --stage spu writes lift.json')
    message, *_ = run_project(['generate', '--stage', 'ppu'], config)
    check(message is not None and 'Existing lift preserved' in message, 'generate keeps an existing tree')

    (ppu / lift_manifest.NAME).rename(Path(base) / 'ppu-lift.json')
    message, cmake, _, out = run_project(BUILD, config)
    warnings = [line for line in out.splitlines() if line.startswith('Warning:')]
    check(message is None and len(cmake) == 1 and len(warnings) == 1
          and 'PPU tree' in warnings[0] and 'no lift.json' in warnings[0],
          'build of an unstamped PPU tree warns once and reaches CMake')
    for flags in (['--require-lift-manifest'], ['--require-lift-manifest', '--allow-stale-lift']):
        message, cmake, _, _ = run_project(BUILD + flags, config)
        check(message is not None and 'no lift.json' in message and cmake == [],
              'required missing PPU manifest stops before CMake: ' + ' '.join(flags))
    spu = generated / 'spu'
    saved_spu = Path(base) / 'spu-lift.json'
    (spu / lift_manifest.NAME).rename(saved_spu)
    message, cmake, _, out = run_project(BUILD, config)
    warnings = [line for line in out.splitlines() if line.startswith('Warning:')]
    check(message is None and len(cmake) == 1 and len(warnings) == 2
          and all('no lift.json' in line for line in warnings),
          'build with both manifests absent warns once per stage and reaches CMake')
    message, cmake, _, _ = run_project(BUILD + ['--require-lift-manifest'], config)
    check(message is not None and 'SPU tree' in message and cmake == [],
          'required missing SPU manifest stops before CMake')
    saved_spu.rename(spu / lift_manifest.NAME)
    config['lift_text'] = 'lifted B'
    message, *_ = run_project(['generate', '--stage', 'ppu', '--stamp-existing'], config)
    check(message is not None and 'not stamped' in message and lift_manifest.read(ppu) is None,
          '--stamp-existing refuses a tree that differs from a new lift')
    config['lift_text'] = 'lifted A'
    message, *_ = run_project(['generate', '--stage', 'ppu', '--stamp-existing'], config)
    check(message is None and lift_manifest.read(ppu) is not None, '--stamp-existing stamps an equal tree')
    stamps = sorted(p.name for p in (root / 'temp').iterdir())
    check(len(stamps) == 2 and all(p.startswith('lift-stamp-ppu-') for p in stamps), '--stamp-existing lifts into temp/')

    stale = lift_manifest.read(ppu)
    stale['lifter_sha256'] = '0' * 64
    stale['lifter_files'] = {rel: '0' * 64 for rel in stale['lifter_files']}
    (ppu / lift_manifest.NAME).write_text(json.dumps(stale), encoding='utf-8')
    message, cmake, _, _ = run_project(BUILD, config)
    now = lift_manifest.lifter_digest(lift_manifest.lifter_hashes('ppu'))
    check(message is not None and '0000000000000000' in message and now[:16] in message and cmake == [],
          'build stops before CMake on a stale PPU tree and names both lifter hashes')
    message, cmake, _, out = run_project(BUILD + ['--allow-stale-lift'], config)
    check(message is None and len(cmake) == 1 and 'Allowed stale lift' in out, 'build --allow-stale-lift reaches CMake')

    lift_manifest.write(ppu, lift_manifest.manifest('ppu', elf=elf))
    message, cmake, _, _ = run_project(BUILD, config)
    check(message is None and len(cmake) == 1, 'build of fresh PPU and SPU trees reaches CMake')
    identity = project.lift_manifest.identity(ppu, 'ppu')
    check(identity['lifter_sha256'] == now and identity['elf_sha256'] is not None, 'identity fields of a tree')


def part3():
    for stage in lift_manifest.STAGE_FILES:
        hashes = lift_manifest.lifter_hashes(stage)
        check(len(hashes) == len(lift_manifest.STAGE_FILES[stage]), f'{stage}: every lifter file of this checkout exists')
    source = (ROOT / 'scripts/project.py').read_text(encoding='utf-8')
    check(source.index('lift_manifest.problems(') < source.index("logged_run(command,logs/'configure.log'"),
          'project.py: the gate runs before the configure step')
    check("identity['lift']=" in source, 'project.py: the build identity records the lift')


def main():
    with tempfile.TemporaryDirectory() as base:
        part1(base)
        part2(base)
    part3()
    if FAILS:
        raise SystemExit(f'{len(FAILS)} check(s) failed')
    print('lift manifest checks passed')


if __name__ == '__main__':
    main()
