"""Check the build-time ``__restrict`` on the context parameter of the lifted PPU units.

``python scripts/project.py build --ppu-restrict`` makes ``native_game_binding.py`` rewrite the
definition ``ppu_context* ctx)`` of every lifted unit below ``ppu`` in the build copy. The tree
that the lifter wrote stays as it is. The check needs no compiler and no game input.

Cases on an authored tree (one header, one text file, two PPU units, one SPU unit, a dummy ELF):
  restrict-on         the flag rewrites every PPU unit and nothing else; the manifest names the units
  idempotent          a second preparation writes nothing
  flag-off-restores   a preparation without the flag brings the units back to the lifted text
  stale-edit          an edit of a copy that is not the restriction fails before any write
  no-ppu-units        the flag on a tree without lifted PPU units fails
  undo                the restriction reverses on each authored text, and it is idempotent
Each mutant changes one text of a private copy of the binding script. The check needs a case
that fails for every mutant. A static audit reads the wiring in the CMake module, the build
script and the binding script.
"""
import argparse
import importlib.util
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BINDING = ROOT / 'scripts/native_game_binding.py'
CMAKE = ROOT / 'src/motorstorm/native_world.cmake'
PROJECT = ROOT / 'scripts/project.py'
MEMORY_COPY = ROOT / 'scripts/check_native_memory_copy.py'

HEADER = b'#pragma once\ntypedef struct ppu_context { unsigned long long gpr[32]; } ppu_context;\n'
NOTES = b'ppu_context* ctx) in a note\n'
UNIT_A = (b'#include "ppu_recomp.h"\n'
          b'void func_A(ppu_context* ctx) { ctx->gpr[3] = 0; }\n'
          b'void func_B(ppu_context* ctx) { ctx->gpr[4] = ctx->gpr[3]; }\n')
UNIT_B = b'void func_C(ppu_context* ctx) { ctx->gpr[5] = 1; }\n'
SPU_UNIT = b'void spu_func(spu_context* ctx) { }\n'
ELF = b'authored dummy ELF for the binding check\n'
ORIGINAL = b'ppu_context* ctx)'
RESTRICTED = b'ppu_context* __restrict ctx)'


def load(path=None):
    spec = importlib.util.spec_from_file_location('checked_binding', path or BINDING)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def tree(root, with_ppu=True):
    (root / 'ppu').mkdir(parents=True)
    (root / 'ppu/ppu_recomp.h').write_bytes(HEADER)
    (root / 'ppu/notes.txt').write_bytes(NOTES)
    if with_ppu:
        (root / 'ppu/a.cpp').write_bytes(UNIT_A)
        (root / 'ppu/b.cpp').write_bytes(UNIT_B)
    (root / 'spu').mkdir()
    (root / 'spu/s.c').write_bytes(SPU_UNIT)


def run(module, generated, output, elf, manifest, restrict):
    return module.prepare(generated, output, elf, manifest, contracts=[], ppu_restrict=restrict)


def expect_error(call, text):
    try:
        call()
    except ValueError as error:
        assert text in str(error), error
        return
    raise AssertionError(f'no error; expected: {text}')


def case_restrict_on(module, work):
    tree(work / 'gen')
    elf = work / 'game.elf'
    elf.write_bytes(ELF)
    result = run(module, work / 'gen', work / 'out', elf, work / 'manifest.json', True)
    assert (work / 'out/ppu/a.cpp').read_bytes() == UNIT_A.replace(ORIGINAL, RESTRICTED), 'a.cpp is not restricted'
    assert (work / 'out/ppu/b.cpp').read_bytes() == UNIT_B.replace(ORIGINAL, RESTRICTED), 'b.cpp is not restricted'
    assert (work / 'out/ppu/ppu_recomp.h').read_bytes() == HEADER, 'the header changed'
    assert (work / 'out/ppu/notes.txt').read_bytes() == NOTES, 'the text file changed'
    assert (work / 'out/spu/s.c').read_bytes() == SPU_UNIT, 'the SPU unit changed'
    assert (work / 'gen/ppu/a.cpp').read_bytes() == UNIT_A, 'the lifted tree changed'
    assert result['bindings'] == [], result['bindings']
    assert result['ppu_restrict'] is True, result['ppu_restrict']
    assert result['ppu_restrict_units'] == ['ppu/a.cpp', 'ppu/b.cpp'], result['ppu_restrict_units']
    manifest = json.loads((work / 'manifest.json').read_text())
    assert manifest['ppu_restrict'] is True and manifest['bindings'] == [], 'manifest is not the result'
    return work / 'out', elf


def case_idempotent(module, work):
    out, elf = case_restrict_on(module, work)
    before = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in sorted(out.rglob('*')) if p.is_file()}
    result = run(module, work / 'gen', out, elf, work / 'manifest.json', True)
    for path, (data, mtime) in before.items():
        assert path.read_bytes() == data, f'second preparation changed {path.name}'
        assert path.stat().st_mtime_ns == mtime, f'second preparation wrote {path.name}'
    assert result['ppu_restrict'] is True, result['ppu_restrict']


def case_flag_off_restores(module, work):
    out, elf = case_restrict_on(module, work)
    result = run(module, work / 'gen', out, elf, work / 'manifest.json', False)
    assert (out / 'ppu/a.cpp').read_bytes() == UNIT_A, 'the flag off did not restore a.cpp'
    assert (out / 'ppu/b.cpp').read_bytes() == UNIT_B, 'the flag off did not restore b.cpp'
    assert result['ppu_restrict'] is False, result['ppu_restrict']
    assert json.loads((work / 'manifest.json').read_text())['ppu_restrict'] is False, 'manifest still restricted'


def case_stale_edit(module, work):
    out, elf = case_restrict_on(module, work)
    edited = out / 'ppu/a.cpp'
    edited.write_bytes(edited.read_bytes().replace(b'ctx->gpr[4] = ctx->gpr[3]', b'ctx->gpr[4] = ctx->gpr[5]'))
    keep = (out / 'ppu/b.cpp').read_bytes()
    expect_error(lambda: run(module, work / 'gen', out, elf, work / 'manifest.json', True), 'changed or stale')
    assert edited.read_bytes().endswith(b'ctx->gpr[5]; }\n'), 'the check wrote the edited unit'
    assert (out / 'ppu/b.cpp').read_bytes() == keep, 'the check wrote another unit'


def case_no_ppu_units(module, work):
    tree(work / 'gen', with_ppu=False)
    elf = work / 'game.elf'
    elf.write_bytes(ELF)
    expect_error(lambda: run(module, work / 'gen', work / 'out', elf, work / 'manifest.json', True),
                 'lifted PPU units')


def case_undo(module, work):
    texts = [b'', ORIGINAL, b'void f(ppu_context* ctx) { }\n', UNIT_A + UNIT_B, RESTRICTED,
             b'ppu_context* ctx ) ppu_context*ctx)', RESTRICTED + ORIGINAL, NOTES]
    for text in texts:
        once = module.restrict_ppu(text)
        assert module.restrict_ppu(once) == once, 'the restriction is not idempotent'
        assert module.unrestrict_ppu(once) == text.replace(RESTRICTED, ORIGINAL), 'the restriction does not reverse'
    assert module.restrict_ppu(b'void f(spu_context* ctx) { }') == b'void f(spu_context* ctx) { }', 'spu context touched'


CASES = ('restrict-on', 'idempotent', 'flag-off-restores', 'stale-edit', 'no-ppu-units', 'undo')
RUNNERS = {'restrict-on': case_restrict_on, 'idempotent': case_idempotent, 'flag-off-restores': case_flag_off_restores,
           'stale-edit': case_stale_edit, 'no-ppu-units': case_no_ppu_units, 'undo': case_undo}


def cases(module, work, names):
    for name in names:
        directory = work / name
        directory.mkdir(parents=True)
        RUNNERS[name](module, directory)


WIRING = (
    (CMAKE, 'option(PORT_PPU_RESTRICT "__restrict on the context parameter of every lifted PPU unit in the build copy" OFF)'),
    (CMAKE, 'AND NOT PORT_NATIVE_FRAME_TIME AND NOT PORT_PPU_RESTRICT)'),
    (CMAKE, 'list(APPEND binding_options --ppu-restrict)'),
    (CMAKE, 'string(JSON restrict_count LENGTH "${binding}" ppu_restrict_units)'),
    (CMAKE, 'set(copied "${CMAKE_BINARY_DIR}/native-world-input/${relative}")'),
    (PROJECT, "b.add_argument('--ppu-restrict',action=argparse.BooleanOptionalAction,default=False,"),
    (PROJECT, 'f\'-DPORT_PPU_RESTRICT={"ON" if args.ppu_restrict else "OFF"}\','),
    (PROJECT, "identity['ppu_restrict']=args.ppu_restrict"),
    (PROJECT, 'or args.native_pvs or args.ppu_restrict or args.depth_observer'),
    (BINDING, "parser.add_argument('--ppu-restrict', action='store_true',"),
    (BINDING, 'spu_generated=args.spu_generated, ppu_restrict=args.ppu_restrict)'),
    (BINDING, "if not selected and not args.ppu_restrict:"),
    (MEMORY_COPY, '" AND NOT PORT_NATIVE_FRAME_TIME AND NOT PORT_PPU_RESTRICT)"'),
)

UNITS = "entry.parts[:1] == ('ppu',) and entry.suffix in {'.c', '.cpp'}"
APPLY = '        if ppu_restrict:\n            expected = restrict_ppu(expected)'
GUARD = ("    if ppu_restrict and not ppu_units:\n"
         "        raise ValueError('Expected the lifted PPU units below ppu for the context restriction')")
MUTANTS = {
    'verify-blind': ('if actual not in {expected, sha, *allowed.get(entry, ())}:', 'if False:', 'stale-edit'),
    'identity-of-copy-text': ('actual = hashlib.sha256(unrestrict_ppu(destination.read_bytes())).hexdigest()',
                              'actual = hashlib.sha256(destination.read_bytes()).hexdigest()', 'idempotent'),
    'restore-ignores-flag': (APPLY, '        expected = restrict_ppu(expected)', 'flag-off-restores'),
    'restrict-never-applied': (APPLY, '        if False:\n            expected = restrict_ppu(expected)', 'restrict-on'),
    'units-are-every-source': (UNITS, "entry.suffix in {'.c', '.cpp'}", 'restrict-on'),
    'units-include-headers': (UNITS, "entry.parts[:1] == ('ppu',) and entry.suffix in {'.c', '.cpp', '.h'}", 'restrict-on'),
    'units-include-non-sources': (UNITS, "entry.parts[:1] == ('ppu',) and entry.suffix in {'.c', '.cpp', '.txt'}",
                                  'restrict-on'),
    'no-unit-guard': (GUARD, "    if False:\n" + GUARD.split('\n')[1], 'no-ppu-units'),
    'undo-wrong': ('    return source.replace(RESTRICT_TO, RESTRICT_FROM)', '    return source', 'undo'),
}


def audit():
    for path, text in WIRING:
        source = path.read_text(encoding='utf-8')
        assert source.count(text) == 1, f'{path.name}: expected exactly one copy of: {text[:70]}'
    print(f'PASS wiring: {len(WIRING)} texts in {len({p for p, _ in WIRING})} files')


def mutate(name, work):
    old, new, case = MUTANTS[name]
    source = BINDING.read_text(encoding='utf-8')
    if source.count(old) < 1:
        print(f'FAIL {name}: text not found in the binding script')
        return False
    directory = work / name
    directory.mkdir(parents=True)
    private = directory / BINDING.name
    private.write_text(source.replace(old, new), encoding='utf-8')
    try:
        cases(load(private), directory / 'case', (case,))
    except (AssertionError, ValueError) as error:
        print(f'REJECTED {name}: {case}: {str(error)[:110]}')
        return True
    print(f'ACCEPTED {name}: the case {case} passed with the mutant')
    return False


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--mutant', action='store_true', help='run the mutants only')
    args = ap.parse_args()
    with tempfile.TemporaryDirectory(prefix='ppu-restrict-') as temporary:
        work = Path(temporary)
        if not args.mutant:
            audit()
            cases(load(), work / 'base', CASES)
            print('PASS cases:', ', '.join(CASES))
        rejected = [name for name in MUTANTS if mutate(name, work / 'mutants')]
    print(f'PASS mutants: {len(rejected)} of {len(MUTANTS)} rejected' if args.mutant
          else f'PASS ppu restrict: {len(CASES)} cases, {len(rejected)} of {len(MUTANTS)} mutants rejected')
    return 0 if len(rejected) == len(MUTANTS) else 1


if __name__ == '__main__':
    sys.exit(main())
