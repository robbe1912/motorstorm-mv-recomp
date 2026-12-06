"""PPU instruction patches: the vendor lifter option and the tables of this game.

Part 1 runs the vendor lifter on 16 bytes of guest code. The patch list replaces
two instruction words after a check of the original word. Seven wrong lists stop
the lifter with a message that names `--patches`.
Part 1 also lifts instructions that have no `comment` attribute, as three
vendor tests do.
Part 2 loads each table of `scripts/analysis/patches/` with the loader of the
lifter. Capstone decodes each word. An entry that names its instructions
proves that `expect` is `was` and that `word` is `now`; a wrong `expect` and a
wrong `word` of each such entry are rejected. With `--elf ELF`, the ELF file
also holds `expect` at each address of its table `<ELF stem>.json`. The game
ELF is a private input, so CI runs without `--elf`.
"""
import argparse
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
import subprocess
import sys
import tempfile

import capstone

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / 'vendor' / 'ps3recomp' / 'tools'
LIFTER = TOOLS / 'ppu_lifter.py'
TABLES = ROOT / 'scripts' / 'analysis' / 'patches'
DISASM = capstone.Cs(capstone.CS_ARCH_PPC, capstone.CS_MODE_64 | capstone.CS_MODE_BIG_ENDIAN)
# li r6,0 ; li r8,2 ; nop ; blr
CODE = bytes.fromhex('38c0000039000002600000004e800020')
GOOD = [dict(address='0x10000', expect='0x38c00000', word='0x38c00001', name='step mode'),
        dict(address='0x10004', expect='0x39000002', word='0x39000001', name='fixed step')]
WRONG = {
    'other build': [dict(GOOD[0], expect='0x38c00001')],
    'outside the image': [dict(GOOD[0], address='0x20000')],
    'unaligned address': [dict(GOOD[0], address='0x10002')],
    'two entries for one address': GOOD + [dict(GOOD[1])],
    'no entry': [],
    'not a list': {'address': '0x10000'},
    'word too large': [dict(GOOD[0], word='0x138c00001')],
}


class Rejected(Exception):
    """A table does not hold its proof. The text names the entry and the field."""


def lift(root, with_patches):
    command = [sys.executable, str(LIFTER),
               str(root / 'code.bin'), '--raw', '--base', '0x10000',
               '--functions', str(root / 'functions.json'), '--jobs', '1',
               '--source-name', 'module.c', '--output', str(root / 'out'), '--single-file']
    if with_patches:
        command += ['--patches', str(root / 'patches.json')]
    return subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def lift_without_comment():
    """A caller that builds its instructions without `comment` is valid.

    Three fork tests do this with `SimpleNamespace` objects. The first form
    of the patch option stopped them with `AttributeError` in the fork CI.
    """
    spec = importlib.util.spec_from_file_location('ppu_lifter', LIFTER)
    assert spec and spec.loader
    lifter = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(lifter)
    insns = [SimpleNamespace(addr=0x10000, mnemonic='li', operands='r6, 0', raw=0x38C00000),
             SimpleNamespace(addr=0x10004, mnemonic='blr', operands='', raw=0x4E800020)]
    func = lifter.PPULifter().lift_function(insns, 0x10000, 0x10008)
    text = '\n'.join(func.body_lines)
    assert 'ctx->gpr[6] = (int64_t)(int32_t)(0);' in text, text
    assert '/* patch' not in text, text


def check_lifter():
    """Part 1: the lifter applies a correct list and stops on each wrong list."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / 'code.bin').write_bytes(CODE)
        (root / 'functions.json').write_text(
            json.dumps([{'start': '0x10000', 'end': '0x10010'}]))
        control = lift(root, False)
        assert control.returncode == 0, control.stderr
        text = (root / 'out' / 'module.c').read_text()
        assert 'ctx->gpr[6] = (int64_t)(int32_t)(0);' in text, text
        assert 'ctx->gpr[8] = (int64_t)(int32_t)(2);' in text, text
        assert '/* patch ' not in text, text
        (root / 'patches.json').write_text(json.dumps(GOOD))
        done = lift(root, True)
        assert done.returncode == 0, done.stderr
        assert 'patches: 2 instruction word(s) replaced' in done.stdout, done.stdout
        text = (root / 'out' / 'module.c').read_text()
        assert 'ctx->gpr[6] = (int64_t)(int32_t)(1);' in text, text
        assert 'ctx->gpr[8] = (int64_t)(int32_t)(1);' in text, text
        assert '/* patch step mode: was 0x38C00000 */' in text, text
        assert '/* patch fixed step: was 0x39000002 */' in text, text
        assert 'ctx->gpr[6] = (int64_t)(int32_t)(0);' not in text, text
        for name, entries in WRONG.items():
            (root / 'patches.json').write_text(json.dumps(entries))
            result = lift(root, True)
            assert result.returncode != 0, name
            assert '--patches' in result.stderr, (name, result.stderr)


def instruction(word):
    """The guest instruction of one 32-bit word, in the text of capstone."""
    decoded = list(DISASM.disasm(word.to_bytes(4, 'big'), 0))
    if len(decoded) != 1:
        raise Rejected(f'0x{word:08X} does not decode to one instruction')
    return f'{decoded[0].mnemonic} {decoded[0].op_str}'


def elf_words(path):
    """Read the instruction word at an address of the ELF file, as the lifter does."""
    sys.path.insert(0, str(TOOLS))
    from elf_parser import ELFFile, PT_LOAD
    elf = ELFFile(str(path))
    elf.load()
    byteorder = 'big' if elf.elf_header.big_endian else 'little'

    def read(address):
        for header in elf.program_headers:
            start = header.p_vaddr
            if header.p_type == PT_LOAD and start <= address and address + 4 <= start + header.p_filesz:
                data = elf.get_segment_data(elf.program_headers.index(header))
                return int.from_bytes(data[address - start:address - start + 4], byteorder)
        raise Rejected(f'0x{address:06X} is outside the file segments of {path.name}')
    return read


def prove(entry, word_at=None):
    """Prove one table entry. Rejected names the first field that does not hold."""
    site = f"0x{entry['address']:06X}"
    if ('was' in entry) != ('now' in entry):
        raise Rejected(f'{site}: was and now come together')
    for field, named in (('expect', entry.get('was')), ('word', entry.get('now'))):
        decoded = instruction(entry[field])
        if named is not None and decoded != named:
            raise Rejected(f"{site}: {field} 0x{entry[field]:08X} is `{decoded}`, not `{named}`")
    if entry['word'] == entry['expect']:
        raise Rejected(f'{site}: word equals expect')
    if word_at is not None and word_at(entry['address']) != entry['expect']:
        raise Rejected(f"{site}: the ELF holds 0x{word_at(entry['address']):08X}, "
                       f"not expect 0x{entry['expect']:08X}")


def check_tables(elf):
    """Part 2: each table loads with the loader of the lifter and each entry holds.

    Returns the decode line of each table, the number of rejected wrong fields
    and the number of entries compared with the ELF.
    """
    sys.path.insert(0, str(TOOLS))
    import ppu_lifter
    tables = sorted(TABLES.glob('*.json'))
    if not tables:
        raise Rejected(f'no table in {TABLES}')
    reports, rejected, compared = [], 0, 0
    for table in tables:
        # The loader of the lifter reads the four fields of a patch and drops the rest.
        raw = json.loads(table.read_text())
        loaded = ppu_lifter._load_patches(str(table))
        word_at = elf_words(elf) if elf is not None and table.stem == elf.stem else None
        lines = []
        for entry, named in zip(loaded, raw):
            entry = dict(entry, **{key: named[key] for key in ('was', 'now') if key in named})
            prove(entry, word_at)
            compared += word_at is not None
            lines.append(f"0x{entry['address']:06X} {instruction(entry['expect'])}"
                         f" -> {instruction(entry['word'])}")
            if 'was' not in entry:
                continue
            for field in ('expect', 'word'):
                mutant = dict(entry, **{field: entry[field] ^ 1})
                assert instruction(mutant[field]) != instruction(entry[field]), (table.name, entry)
                try:
                    prove(mutant, word_at)
                except Rejected:
                    rejected += 1
                else:
                    raise Rejected(f"0x{entry['address']:06X} of {table.name}: "
                                   f'the proof accepts a wrong {field}')
        reports.append(f'{table.stem} ({len(loaded)} entries): ' + '; '.join(lines))
    return reports, rejected, compared


def main():
    parser = argparse.ArgumentParser(description='PPU instruction patches: check the lifter option and the tables.')
    parser.add_argument('--elf', type=Path,
                        help='Also prove that this ELF holds expect at each address of its table <ELF stem>.json')
    args = parser.parse_args()
    check_lifter()
    lift_without_comment()
    try:
        reports, rejected, compared = check_tables(args.elf)
    except Rejected as rejected_entry:
        print(f'FAIL: {rejected_entry}', file=sys.stderr)
        return 1
    print('PASS: the lifter replaces two words and rejects seven wrong lists; '
          f'{rejected} wrong field(s) rejected; ' + ' | '.join(reports))
    print('PASS: lift_function takes instructions without a comment attribute')
    if args.elf is not None:
        print(f'PASS: {compared} word(s) of {args.elf.name} equal expect at the table addresses')
    else:
        print('ELF words: not compared. Pass --elf ELF for the word of each address.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
