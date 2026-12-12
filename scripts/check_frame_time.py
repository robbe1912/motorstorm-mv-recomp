"""Check the frame-time natives with authored calls and a fake guest memory.

The wrapper of ApplicationProcessing sets the step mode of the TimeMode of the
main timer T1 to 1 before the original runs. It stores five 1/60 s words of the
TOC. Their value is 0x3C888889 * frame / baseline. frame is the host time
between two calls, stopped at the clamp of HavokUpdate. baseline is the fixed
step of the TimeMode. The wrapper also stores three 1/30 s words with the time
of T1 in the frame: frame x the time rate of TimeMode + 0x14, truncated to
microseconds and stopped at the clamp after the rate. One of them is the
accelerator ramp of GameVehicleSystem::ApplyInputs (0x651ABC).
On a fixed grid (MS_FIXED_STEP) the wrapper writes the time of the frame to
TimeMode + 0x00, and Timer::Step copies it. The time holds the time rate of
the mode, in the form of TimeMode::updateValues 0x672CC8: float32 rate x
float32 step, truncated to microseconds. The 1/30 s words hold the same time.
MS_DEATH_CAM_SLOWMO=0 sets the rate to 1.0 on a grid as on the measured step.
Each mutant of the script must fail one case.
With --elf ELF, the script also reads the game ELF. It decodes the twelve
instructions that load a 1/30 s or a 1/60 s constant, and it proves that only
the sites of a word reach that word through the TOC register.
The game ELF is a private input, so CI runs without --elf.
"""
import argparse
import array
import bisect
from collections import Counter, defaultdict
import hashlib
import json
import os
from pathlib import Path
import re
import struct
import subprocess

ROOT = Path(__file__).resolve().parents[1]

# The five ticker words, and the TOC of the main ELF. The ELF check derives the
# words again from the sites.
TICKER_WORDS = (0xE8A248, 0xE8D144, 0xE8D13C, 0xE88010, 0xE88348)
TOC = 0xE8A6C0
# The vehicle sub-step words of GOT, the lfs sites in applyActionPreUpdate,
# and their ELF constants: cap (0.01669449f), capped unit (0.00208681f),
# multiplier (479.2f).
SUBSTEP_CAP_WORD = 0xE915B0
SUBSTEP_CAP_SITE = 0x8A34E0
SUBSTEP_CAP_BITS = 0x3C88C2E2
SUBSTEP_UNIT_WORD = 0xE915B4
SUBSTEP_UNIT_BITS = 0x3B08C2E2
SUBSTEP_WORD = 0xE915B8
SUBSTEP_SITE = 0x8A36A4
SUBSTEP_BITS = 0x43EF999A
OTHER_TOC = 0xE9A128
# Instruction address, part of the symbol name, word of the TOC, guest constant.
# The last five sites read 1/60 s. The first seven read 1/30 s.
SITES = (
    (0x26DAC0, "16MotorStormRender23EvaluateWorldTransforms", 0xE87558, 0x3D088889),
    (0x6DCA50, "24WheelCommandListCallback14RenderPreamble", 0xE8F2B8, 0x3D088889),
    (0x6DD464, "24WheelCommandListCallback15DefaultCallback", 0xE8F2B8, 0x3D088889),
    (0x6DDAA4, "24WheelCommandListCallback17UnblendedCallback", 0xE8F2B8, 0x3D088889),
    (0x6DE0E8, "24WheelCommandListCallback15BlendedCallback", 0xE8F2B8, 0x3D088889),
    (0x6DE730, "24WheelCommandListCallback34UnblendedRenderCommandListCallback", 0xE8F2B8, 0x3D088889),
    (0x651ABC, "17GameVehicleSystem11ApplyInputs", 0xE8E314, 0x3D088889),
    (0x3EB098, "3evo6Ticker6update", 0xE8A248, 0x3C888889),
    (0x57C9C8, "3evo9GuiWidget10updateTime", 0xE8D144, 0x3C888889),
    (0x57C460, "3evo7GuiBack7process", 0xE8D13C, 0x3C888889),
    (0x2CAA70, "3dlc9GuiWidget10updateTime", 0xE88010, 0x3C888889),
    (0x2E46C8, "3dlc7GuiBack7process", 0xE88348, 0x3C888889),
)
# The words of the first seven sites, the readers of 1/30 s: three words. The
# wrapper writes the time of T1 in the frame, in seconds, into each.
SECOND_WORDS = (SITES[0][2], SITES[1][2], SITES[6][2])
# opcode: mnemonic of the D-form loads and stores, and of the forms that
# make an address from the TOC register.
D_FORM = {32: "lwz", 33: "lwzu", 34: "lbz", 35: "lbzu", 36: "stw", 37: "stwu", 38: "stb", 39: "stbu",
          40: "lhz", 41: "lhzu", 42: "lha", 43: "lhau", 44: "sth", 45: "sthu", 46: "lmw", 47: "stmw",
          48: "lfs", 49: "lfsu", 50: "lfd", 51: "lfdu", 52: "stfs", 53: "stfsu", 54: "stfd", 55: "stfdu",
          14: "addi", 12: "addic", 13: "addic.", 15: "addis"}
DOUBLE = {50, 51, 54, 55}  # lfd, lfdu, stfd, stfdu: 8 bytes
MULTIPLE = {46, 47}  # lmw, stmw: (32 - RT) * 4 bytes
# DS-form loads and stores: primary opcode 58 (ld=0, ldu=1, lwa=2) and 62 (std=0, stdu=1).
DS_FORM = {58, 62}
# opcode 56, 57, 60 and 61 are the paired-single loads and stores of the PPU.
# The displacement is not read here, so each one is an access without a displacement.
PSQ = {56, 57, 60, 61}
NO_INDEX = {597, 725}  # lswi and stswi hold a byte count in the field of the index register
LOAD_STORE = ("l", "st", "dcb", "icbi", "eciw", "ecow")



class Elf:
    """The sections, the function symbols, the descriptors and the words of a big-endian ELF64 file."""

    def __init__(self, path):
        assert array.array("I").itemsize == 4, "the words need a 32 bit unsigned array"
        self.data = d = Path(path).read_bytes()
        assert d[:6] == b"\x7fELF\x02\x02", f"{path} is not an ELF64 file in big-endian byte order"
        phoff, shoff = struct.unpack_from(">QQ", d, 32)
        phentsize, phnum, shentsize, shnum, shstrndx = struct.unpack_from(">HHHHH", d, 54)
        self.headers = [struct.unpack_from(">IIQQQQIIQQ", d, shoff + i * shentsize) for i in range(shnum)]
        header = self.headers[shstrndx]
        self.names = d[header[4]:header[4] + header[5]]
        self.loads = []
        for i in range(phnum):
            segment = struct.unpack_from(">IIQQQQQQ", d, phoff + i * phentsize)
            if segment[0] == 1:  # PT_LOAD
                self.loads.append(segment)

    def section(self, name):
        for header in self.headers:
            start = header[0]
            if self.names[start:self.names.index(b"\0", start)].decode() == name:
                return header
        raise AssertionError(f"{name} is not a section of the ELF")

    def read(self, address, size):
        for segment in self.loads:
            start = segment[3]
            if start <= address and address + size <= start + segment[5]:
                offset = segment[2] + address - start
                return self.data[offset:offset + size]
        raise AssertionError(f"0x{address:06X} is outside the file segments of the ELF")

    def word(self, address):
        return struct.unpack(">I", self.read(address, 4))[0]

    def words_range(self, address, size):
        words = array.array("I")
        words.frombytes(self.read(address, size & ~3))
        words.byteswap()
        return words

    def words(self, header):
        return self.words_range(header[3], header[5])

    def functions(self):
        """The starts of the function symbols with a size, and their names."""
        table = self.section(".symtab")
        strings = self.headers[table[6]]
        text = self.data[strings[4]:strings[4] + strings[5]]
        starts, names = [], {}
        for name, info, _, index, value, size in struct.iter_unpack(">IBBHQQ", self.data[table[4]:table[4] + table[5]]):
            if index and info & 0xF == 2 and size:
                starts.append(value)
                names[value] = text[name:text.index(b"\0", name)].decode("latin-1")
        return sorted(set(starts)), names

    def descriptors(self):
        """entry address -> TOC, from the descriptors of .opd: two words, entry and TOC."""
        section = self.section(".opd")
        return dict(struct.iter_unpack(">II", self.read(section[3], section[5] & ~7)))


def sign16(value):
    return value - 0x10000 if value >= 0x8000 else value


def decode_ds(word):
    """Return (mnemonic, signed_displacement, width) for a DS-form word."""
    opcode = word >> 26
    xo = word & 0x3
    disp = sign16(word & 0xFFFC)
    if opcode == 58:
        if xo == 2:
            return ("lwa", disp, 4)
        return ("ldu" if xo == 1 else "ld", disp, 8)
    return ("stdu" if xo == 1 else "std", disp, 8)


def touches_word(start, width, displacement):
    """Does an access of width bytes at start overlap the 4-byte word at displacement?"""
    return start < displacement + 4 and start + width > displacement


def reaches(hit, displacement):
    """Does a load or a store with the TOC as base register touch the word at the displacement?"""
    _, _, field, width = hit
    return touches_word(field, width, displacement)


ONE_STEP = 0x8000  # one addi step bridges at most this distance
WINDOW = 0x1000  # the tracking keeps an address within this distance of the word
# D-form instructions that make a new value in a register from rA and a 16-bit field. Each
# can move a TOC address, so the pass reports one that reads a kept address.
OTHER_ARITHMETIC = {7: "mulli", 8: "subfic", 24: "ori", 25: "oris", 26: "xori", 27: "xoris",
                    28: "andi.", 29: "andis."}
# X-form instructions that read a register and make no new value in a register: the result
# is a CR field, or none. Every other X-form instruction that reads a kept address makes a
# new value from it, or accesses memory through it, so the pass reports it.
SAFE_31 = {"cmpw", "cmpd", "cmplw", "cmpld", "tw", "td",
           "mtcrf", "mtocrf", "mtcr", "mtmsr", "mtmsrd", "mtsr", "mtsrin"}
MNEMONICS = {}
OPERANDS = {}


def near_values(kept, register, displacement):
    """The kept addresses of a register within WINDOW of the word."""
    return {value for value in kept.get(register, ()) if abs(value - displacement) <= WINDOW}


def root_offset(word):
    """The register and the offset from the TOC that an instruction gives, when it makes an
    address from r2: addi, addic, addic., addis, and mr (or rA, r2, r2). None otherwise."""
    opcode, rt, ra, rb = word >> 26, word >> 21 & 0x1F, word >> 16 & 0x1F, word >> 11 & 0x1F
    if opcode in (12, 13, 14) and ra == 2:
        return rt, sign16(word & 0xFFFF)
    if opcode == 15 and ra == 2:
        return rt, sign16(word & 0xFFFF) << 16
    if opcode == 31 and (word >> 1 & 0x3FF) == 444 and not word & 1 and rt == 2 and rb == 2:
        return ra, 0  # or rA, r2, r2: rA is in the RA field, r2 in the RT and RB fields
    return None


def mnemonic_of(decoder, word, address):
    """The mnemonic of one instruction, or None when the decoder is absent or does not know
    the instruction. Such an instruction can be a load or a store: the caller keeps it.
    The decode of a word does not depend on its address, so each word decodes once."""
    if word not in MNEMONICS:
        instruction = (next(decoder.disasm(word.to_bytes(4, "big"), address), None)
                       if decoder else None)
        MNEMONICS[word] = instruction.mnemonic if instruction else None
    return MNEMONICS[word]


def decode_operands(decoder, word, address):
    """The mnemonic and the numbers of the GPR operands of one X-form instruction, or
    (None, []) when the decoder is absent or does not know the instruction. The decoder
    must give the operands. Each word decodes once for each state of the decoder."""
    if decoder is None:
        return None, []
    key = (word, True)
    if key not in OPERANDS:
        import capstone
        mnemonic, registers = None, []
        instruction = next(decoder.disasm(word.to_bytes(4, "big"), address), None)
        if instruction is not None:
            mnemonic = instruction.mnemonic
            for operand in instruction.operands:
                if operand.type == capstone.CS_OP_REG:
                    name = decoder.reg_name(operand.reg) or ""
                    if name.startswith("r"):  # a GPR: not a VR, FPR, CR or SPR operand
                        registers.append(int(name[1:]))
        OPERANDS[key] = mnemonic, registers
    return OPERANDS[key]


def track(decoder, function, words, displacement):
    """One tracking pass along the address order of a function, for the word at `displacement`
    from the TOC. A register keeps each address from the TOC that an addi, addic, addis or mr
    gives it from r2 (a root, kept at any distance: one addi step from it can reach the word)
    and each address that an addi, addic, addis or mr gives it from such a register within
    WINDOW of the word. The sweeps stop when nothing changes (three at most), so a backward
    branch sees the end of the function. A definition of a register by another instruction is
    not a kill: the pass can report an access that runs with another value in the register,
    never miss one with a kept value. Returns the D and DS form accesses that reach the word,
    and the indexed or paired accesses through a register with a kept address within WINDOW
    of the word (their index can reach any word)."""
    kept, hits, unresolved, root_values = {2: {0}}, set(), set(), defaultdict(set)
    for _ in range(3):
        before = {reg: set(values) for reg, values in kept.items()}
        for index, word in enumerate(words):
            address, opcode, rt, ra, rb = (function + 4 * index, word >> 26, word >> 21 & 0x1F,
                                           word >> 16 & 0x1F, word >> 11 & 0x1F)
            # In a D-form instruction a base register of 0 is no base, and 2 is the TOC (scan 2).
            near = near_values(kept, ra, displacement) if ra > 2 else set()
            direct_form = opcode in D_FORM and opcode > 15
            copy = opcode == 31 and rt == rb and (word >> 1 & 0x3FF) == 444  # mr rA, rS
            if near and (direct_form or opcode in DS_FORM):
                if direct_form:
                    offset = sign16(word & 0xFFFF)
                    width = (32 - rt) * 4 if opcode in MULTIPLE else (8 if opcode in DOUBLE else 4)
                else:
                    _, offset, width = decode_ds(word)
                if any(touches_word(value + offset, width, displacement) for value in near):
                    hits.add(address)
            elif near and opcode in PSQ:
                unresolved.add((address, "paired single"))
            elif near and opcode in OTHER_ARITHMETIC:
                unresolved.add((address, OTHER_ARITHMETIC[opcode]))
            elif opcode == 31 and not copy and any(
                    near_values(kept, register, displacement) for register in {rt, ra, rb} - {2}):
                mnemonic, registers = decode_operands(decoder, word, address)
                if mnemonic is None:
                    unresolved.add((address, "undecoded"))
                elif (mnemonic.rstrip(".") not in SAFE_31
                      and any(near_values(kept, register, displacement) for register in registers)):
                    unresolved.add((address, mnemonic))
            root = root_offset(word)
            if root is not None:
                register, values = root[0], {root[1]}
                root_values[register].add(root[1])
            elif opcode in (12, 13, 14) and ra in kept:
                register, values = rt, {value + sign16(word & 0xFFFF) for value in kept[ra]}
            elif opcode == 15 and ra in kept:
                register, values = rt, {value + (sign16(word & 0xFFFF) << 16) for value in kept[ra]}
            elif copy and rt in kept:
                register, values = ra, kept[rt] | root_values[rt]
            else:
                continue
            # A root value stays whatever its distance: one addi step from it can reach the
            # word. Any other value stays only within WINDOW of the word, so the sets stay
            # small. The limit: a second step from a far value is not tracked.
            kept.setdefault(register, set()).update(
                value for value in values
                if abs(value - displacement) <= WINDOW or value in root_values[register])
        if kept == before:
            break
    return sorted(hits), sorted(unresolved)


def check_sites(path):
    """Decode the twelve sites and prove the readers of the words. Returns the ticker words."""
    import capstone

    decode = capstone.Cs(capstone.CS_ARCH_PPC, capstone.CS_MODE_64 | capstone.CS_MODE_BIG_ENDIAN)
    decode.detail = True
    elf = Elf(path)
    assert set(elf.descriptors().values()) == {TOC, OTHER_TOC}, "the descriptors hold other TOC values"
    starts, names = elf.functions()

    def owner(address):
        return starts[bisect.bisect_right(starts, address) - 1] if starts[0] <= address else None

    def decode_site(address, symbol, word, constant):
        """One site is one lfs through r2, and its word holds the constant."""
        instruction = next(decode.disasm(elf.read(address, 4), address), None)
        assert instruction is not None, f"0x{address:06X} does not decode"
        match = re.fullmatch(r"f\d+, (-?(?:0x[0-9a-f]+|\d+))\(r2\)", instruction.op_str)
        assert instruction.mnemonic == "lfs" and match, (
            f"0x{address:06X} is not lfs through r2: {instruction.mnemonic} {instruction.op_str}")
        assert TOC + int(match[1], 0) == word, (
            f"0x{address:06X} reads 0x{TOC + int(match[1], 0):06X}, not 0x{word:06X}")
        assert elf.word(word) == constant, (
            f"0x{word:06X} holds 0x{elf.word(word):08X}, not 0x{constant:08X}")
        assert symbol in names[owner(address)], f"0x{address:06X} is not in a symbol with {symbol}"

    # 1. Each site of the table.
    for site in SITES:
        decode_site(*site)
    print(f"PASS: {len(SITES)} sites of {Path(path).name} are lfs through r2 and read their constant")
    # 1b. The accelerator ramp adds the word: the next instruction is an fadds
    # of the loaded register, and the one after it stores the sum to +0x04.
    ramp = SITES[6][0]
    after = [next(decode.disasm(elf.read(ramp + 4 * i, 4), ramp + 4 * i)).op_str for i in (1, 2)]
    assert re.fullmatch(r"f\d+, f\d+, f\d+", after[0]) and re.fullmatch(r"f\d+, 4\(r\d+\)", after[1]), (
        f"0x{ramp + 4:06X} does not add the ramp word and store it to +0x04: {after}")
    print(f"PASS: 0x{ramp:06X} adds the word and stores it to +0x04")

    # 2. Each instruction of every executable PT_LOAD segment with r2 as a base register.
    # Non-SHF_EXECINSTR sections that share a PF_X PT_LOAD page (.eh_frame,
    # .gcc_except_table, .rodata.*) hold data, not instructions; unsectioned
    # bytes inside PF_X PT_LOAD remain in scope.
    non_exec_sections = [
        (header[3], header[3] + header[5])
        for header in elf.headers
        if header[5] > 0 and header[3] > 0 and not (header[2] & 0x4)
    ]

    def in_non_exec_section(va):
        return any(start <= va < end for start, end in non_exec_sections)

    hits, unknown, callers, roots = [], [], defaultdict(set), defaultdict(set)
    for segment in elf.loads:
        if not segment[1] & 1:  # PF_X
            continue
        seg_vaddr, seg_filesz = segment[3], segment[5]
        for index, word in enumerate(elf.words_range(seg_vaddr, seg_filesz)):
            address, opcode = seg_vaddr + 4 * index, word >> 26
            if in_non_exec_section(address):
                continue
            base = word >> 16 & 0x1F  # RA: the base register of the D, DS and W forms
            field = word & 0xFFFF
            root = root_offset(word) if starts[0] <= address else None  # before it: no function
            if root is not None:
                roots[owner(address)].add(root)
            if opcode in D_FORM and opcode > 15 and base == 2:
                displacement = sign16(field)
                rt = word >> 21 & 0x1F
                width = (32 - rt) * 4 if opcode in MULTIPLE else (8 if opcode in DOUBLE else 4)
                hits.append((address, D_FORM[opcode], displacement, width))
            elif opcode in DS_FORM and base == 2:
                mnemonic, displacement, width = decode_ds(word)
                hits.append((address, mnemonic, displacement, width))
            elif opcode in PSQ and base == 2:
                unknown.append((address, "paired single"))
            elif opcode == 31 and (base == 2 or (word >> 11 & 0x1F == 2 and word >> 1 & 0x3FF not in NO_INDEX)):
                mnemonic = mnemonic_of(decode, word, address)
                if mnemonic is None or mnemonic.startswith(LOAD_STORE):
                    unknown.append((address, mnemonic or "undecoded"))
            elif opcode in (16, 18):
                li = word & 0x3FFFFFC
                callers[owner(address + (li - 0x4000000 if li >= 0x2000000 else li))].add(owner(address))
    # An indexed access reaches any word: its address is not in the instruction.
    assert not unknown, ("unresolved indexed or paired load/store uses r2: "
                         f"{[f'0x{a:06X} {m}' for a, m in unknown[:24]]}")

    # 2b. A register that holds a TOC-relative address hides r2 from the access instruction:
    # addi r3, r2, 0x6EF0; addi r3, r3, 4; then lfs f0, -4(r3). For each word, each function
    # with a root less than 32 KiB from the word runs the tracking pass (see track): one
    # addi step can bridge that distance. Limit: a root farther away needs two steps.
    def function_end(function):
        following = bisect.bisect_right(starts, function)
        return starts[following] if following < len(starts) else next(
            segment[3] + segment[5] for segment in elf.loads
            if segment[3] <= function < segment[3] + segment[5])

    def function_words(function):
        return elf.words_range(function, function_end(function) - function)

    # The TOC of a function is the TOC of its descriptor, else the TOC of its callers.
    tocs = dict(elf.descriptors())
    changed = True
    while changed:
        changed = False
        for function, sources in callers.items():
            known = {tocs.get(source) for source in sources}
            if function not in tocs and len(known) == 1 and None not in known:
                tocs[function] = known.pop()
                changed = True

    def readers_of(word):
        """The instructions that reach the word, for each TOC of the ELF. A function without a
        TOC counts for both: the import stubs hold no such instruction."""
        readers = []
        for base in (TOC, OTHER_TOC):
            displacement = word - base
            for hit in hits:
                function = owner(hit[0])
                if function in tocs and tocs[function] != base:
                    continue
                if reaches(hit, displacement):
                    readers.append(hit[0])
            near = 0
            for function, function_roots in roots.items():
                if function in tocs and tocs[function] != base:
                    continue
                if not any(abs(offset - displacement) < ONE_STEP for _, offset in function_roots):
                    continue  # every root is more than one addi step from the word (limit)
                near += 1
                found, rest = track(decode, function, function_words(function), displacement)
                issues.extend(f"0x{word:06X} from TOC 0x{base:06X}, 0x{address:06X} {name}, "
                              f"function 0x{function:06X}" for address, name in rest)
                readers.extend(found)
            print(f"  0x{word:06X} from TOC 0x{base:06X}: {near} functions with a root less than "
                  f"32 KiB from the word tracked, {len(roots)} functions hold a root")
        return sorted(set(readers))

    # 3. Each word has the sites of the table as its only readers.
    expected = defaultdict(list)
    for address, _, word, _ in SITES:
        expected[word].append(address)
    assert set(expected) == {site[2] for site in SITES}, "two sites share a word in the table"
    issues = []
    for word, sites in expected.items():
        readers = readers_of(word)
        assert readers == sorted(sites), (
            f"0x{word:06X}: the readers are {[f'0x{a:06X}' for a in readers]}, "
            f"the sites are {[f'0x{a:06X}' for a in sorted(sites)]}")
    assert not issues, (f"{len(issues)} instructions read a kept TOC address in a way that the pass "
                        f"does not track: {dict(Counter(issue.split(', ')[1].rsplit(' ', 1)[1] for issue in issues))}, "
                        f"{issues[:40]}")
    print(f"PASS: each of the eight words has its sites as the only readers; {len(hits)} r2 instructions, "
          f"{len(tocs)} functions with a TOC, {len(roots)} functions with a root of a TOC-relative "
          f"address, each root less than 32 KiB from a word is tracked, and no instruction reads "
          f"a kept address in a way that the pass does not track")

    # 3b. The vehicle sub-step word GOT 0xE915B8: it lies in a section with
    # SHF_WRITE, it holds 479.2f, and its only reader with the TOC as base
    # register is the lfs at 0x8A36A4 of applyActionPreUpdate. So no other
    # instruction of the ELF writes the word.
    sections = [header for header in elf.headers
                if header[1] != 8 and header[3] <= SUBSTEP_WORD
                and SUBSTEP_WORD + 4 <= header[3] + header[5]]
    assert len(sections) == 1 and sections[0][2] & 1, (
        f"0x{SUBSTEP_WORD:06X} lies in {len(sections)} sections, or outside SHF_WRITE")
    assert elf.word(SUBSTEP_WORD) == SUBSTEP_BITS, (
        f"the word holds 0x{elf.word(SUBSTEP_WORD):08X}, not 0x{SUBSTEP_BITS:08X}")
    readers = readers_of(SUBSTEP_WORD)
    assert readers == [SUBSTEP_SITE], (
        f"0x{SUBSTEP_WORD:06X}: the readers are {[f'0x{a:06X}' for a in readers]}")
    instruction = next(decode.disasm(elf.read(SUBSTEP_SITE, 4), SUBSTEP_SITE))
    displacement = SUBSTEP_WORD - TOC
    assert (instruction.mnemonic, instruction.op_str[-len(f"{displacement:#x}(r2)"):]) == (
        "lfs", f"{displacement:#x}(r2)"), (
        f"0x{SUBSTEP_SITE:06X} is {instruction.mnemonic} {instruction.op_str}")
    assert readers_of(SUBSTEP_WORD + 4) != [SUBSTEP_SITE], "a wrong word passed"
    print(f"PASS: GOT 0x{SUBSTEP_WORD:06X} lies in SHF_WRITE, holds 0x{SUBSTEP_BITS:08X}, and its only reader "
          f"is the lfs at 0x{SUBSTEP_SITE:06X} of applyActionPreUpdate")

    # 3c. The vehicle sub-step cap word GOT 0xE915B0 and unit word 0xE915B4:
    # both lie in SHF_WRITE, hold 0x3C88C2E2 (0.01669449f) and 0x3B08C2E2
    # (0.00208681f), and the only reader of 0xE915B0 with r2 as base register
    # is the lfs at 0x8A34E0 of applyActionPreUpdate.
    for word_addr, word_bits in ((SUBSTEP_CAP_WORD, SUBSTEP_CAP_BITS), (SUBSTEP_UNIT_WORD, SUBSTEP_UNIT_BITS)):
        word_secs = [header for header in elf.headers
                     if header[1] != 8 and header[3] <= word_addr
                     and word_addr + 4 <= header[3] + header[5]]
        assert len(word_secs) == 1 and word_secs[0][2] & 1, (
            f"0x{word_addr:06X} lies in {len(word_secs)} sections, or outside SHF_WRITE")
        assert elf.word(word_addr) == word_bits, (
            f"0x{word_addr:06X} holds 0x{elf.word(word_addr):08X}, not 0x{word_bits:08X}")
    cap_readers = readers_of(SUBSTEP_CAP_WORD)
    assert cap_readers == [SUBSTEP_CAP_SITE], (
        f"0x{SUBSTEP_CAP_WORD:06X}: the readers are {[f'0x{a:06X}' for a in cap_readers]}")
    cap_insn = next(decode.disasm(elf.read(SUBSTEP_CAP_SITE, 4), SUBSTEP_CAP_SITE))
    cap_disp = SUBSTEP_CAP_WORD - TOC
    assert (cap_insn.mnemonic, cap_insn.op_str[-len(f"{cap_disp:#x}(r2)"):]) == (
        "lfs", f"{cap_disp:#x}(r2)"), (
        f"0x{SUBSTEP_CAP_SITE:06X} is {cap_insn.mnemonic} {cap_insn.op_str}")
    print(f"PASS: GOT 0x{SUBSTEP_CAP_WORD:06X} (0x{SUBSTEP_CAP_BITS:08X}) and 0x{SUBSTEP_UNIT_WORD:06X} "
          f"(0x{SUBSTEP_UNIT_BITS:08X}) lie in SHF_WRITE; only reader of 0x{SUBSTEP_CAP_WORD:06X} is "
          f"lfs at 0x{SUBSTEP_CAP_SITE:06X} of applyActionPreUpdate")

    # 4. No patch table changes a site: each site stays on its lfs.
    site_addresses = {site[0] for site in SITES}
    tables = sorted((ROOT / "scripts/analysis/patches").glob("*.json"))
    assert tables, "scripts/analysis/patches holds no table"
    for table in tables:
        for entry in json.loads(table.read_text(encoding="utf-8")):
            assert int(str(entry["address"]), 0) not in site_addresses, f"{table.name} patches a site"
    print(f"PASS: the {len(tables)} patch tables hold none of the {len(SITES)} sites")

    # 5. Three wrong tables must fail.
    last = SITES[-1]
    wrong = [(last[0], last[1], last[2] + 4, last[3], "a wrong word"),
             (last[0], last[1], last[2], 0x3D088889, "a wrong constant"),
             (last[0], "3evo6Ticker6update", last[2], last[3], "a wrong symbol")]
    for address, symbol, word, constant, message in wrong:
        try:
            decode_site(address, symbol, word, constant)
        except AssertionError:
            continue
        raise AssertionError(f"{message} of a site passed")
    without_last = [site[0] for site in SITES if site[2] == last[2] and site[0] != last[0]]
    assert readers_of(last[2]) != without_last, "a site that is missing from the table passed"
    print("PASS: a wrong word, a wrong constant, a wrong symbol and a missing site are rejected")
    return [site[2] for site in SITES[7:]]


def track_self_test():
    """The tracking pass on fifteen hand-made instructions: a root, a second addi step, a
    negative displacement, a copy of the TOC, an indexed access, a far root with one addi
    step, and a far root with two addi steps through far values (the limit)."""
    d_form, x_form, or_ = 48 << 26, 31 << 26, (31 << 26) | (444 << 1)
    words = [
        (14 << 26) | (3 << 21) | (2 << 16) | 0x6EF0,          # addi r3, r2, 0x6EF0
        (14 << 26) | (3 << 21) | (3 << 16) | 4,               # addi r3, r3, 4
        d_form | (3 << 16) | 0xFFFC,                          # lfs f0, -4(r3): reaches 0x6EF0
        d_form | (1 << 21) | (3 << 16),                       # lfs f1, 0(r3): reaches 0x6EF0 and 0x6EF4
        or_ | (2 << 21) | (4 << 16) | (2 << 11),              # mr r4, r2
        (14 << 26) | (4 << 21) | (4 << 16) | 0x6EF0,          # addi r4, r4, 0x6EF0
        (32 << 26) | (5 << 21) | (4 << 16),                   # lwz r5, 0(r4): reaches 0x6EF0
        x_form | (5 << 21) | (4 << 16) | (6 << 11) | (23 << 1),  # lwzx r5, r4, r6: unresolved
        (14 << 26) | (7 << 21) | (2 << 16) | 0x100,           # addi r7, r2, 0x100: a far root
        (14 << 26) | (7 << 21) | (7 << 16) | 0x6DF0,          # addi r7, r7, 0x6DF0: 0x6EF0
        d_form | (2 << 21) | (7 << 16),                       # lfs f2, 0(r7): reaches 0x6EF0
        (14 << 26) | (8 << 21) | (2 << 16) | 0x200,           # addi r8, r2, 0x200: a far root
        (14 << 26) | (8 << 21) | (8 << 16) | 0x3000,          # addi r8, r8, 0x3000: 0x3200, far
        (14 << 26) | (8 << 21) | (8 << 16) | 0x3CF0,          # addi r8, r8, 0x3CF0: 0x6EF0 on the path
        d_form | (3 << 21) | (8 << 16),                       # lfs f3, 0(r8): the limit, not a hit
    ]
    base = 0x1000
    assert root_offset(words[0]) == (3, 0x6EF0) and root_offset(words[4]) == (4, 0), "root offsets"
    assert root_offset(or_ | (2 << 21) | (4 << 16) | (5 << 11)) is None, "or r4, r2, r5 is not mr"
    hits, unresolved = track(None, base, words, 0x6EF0)
    assert hits == [base + 8, base + 12, base + 24, base + 40], hits
    assert unresolved == [(base + 28, "undecoded")], unresolved
    # The second sweep also reports lfs f0, -4(r3) for 0x6EF4: r3 can hold 0x6EF8 there in
    # the order of the addresses. The pass reports such an access and never misses one.
    hits, unresolved = track(None, base, words, 0x6EF4)
    assert hits == [base + 8, base + 12] and unresolved == [(base + 28, "undecoded")], (hits, unresolved)
    # With the decoder: the shift amount and the vector register of an instruction are not GPR
    # operands, a load through a kept address stays unresolved, and a compare is safe.
    try:
        import capstone
    except ModuleNotFoundError:
        print("PASS: the tracking pass reaches a word through addi, a second addi step, mr and one "
              "addi step from a far root, and reports an indexed access (decoder skipped: no capstone)")
        return
    decoder = capstone.Cs(capstone.CS_ARCH_PPC, capstone.CS_MODE_64 | capstone.CS_MODE_BIG_ENDIAN)
    decoder.detail = True

    def x(*fields):  # one X-form word from its RT, RA and RB fields and its opcode
        return x_form | (fields[0] << 21) | (fields[1] << 16) | (fields[2] << 11) | (fields[3] << 1)

    assert decode_operands(decoder, words[7], base) == ("lwzx", [5, 4, 6]), "lwzx operands"
    assert decode_operands(decoder, x(9, 4, 6, 824), base) == ("srawi", [4, 9]), \
        "the shift amount is not a register operand"
    assert decode_operands(decoder, x(2, 0, 11, 103), base) == ("lvx", [11]), \
        "a vector register is not a GPR operand"
    hits, unresolved = track(decoder, base, words, 0x6EF0)
    assert hits == [base + 8, base + 12, base + 24, base + 40] and unresolved == [(base + 28, "lwzx")], \
        (hits, unresolved)
    # A compare and a vector load through a kept address: the compare is safe, the load is
    # reported, also with a vector register in the RT field.
    root = (14 << 26) | (4 << 21) | (2 << 16) | 0x6EF0  # addi r4, r2, 0x6EF0
    hits, unresolved = track(decoder, base, [root, x(0, 4, 9, 0), x(2, 0, 4, 103)], 0x6EF0)
    assert not hits and unresolved == [(base + 8, "lvx")], (hits, unresolved)
    print("PASS: the tracking pass reaches a word through addi, a second addi step, mr and one "
          "addi step from a far root, and reports an indexed access")


def main():
    parser = argparse.ArgumentParser(description="Check the frame-time natives and their eight time words.")
    parser.add_argument("--elf", type=Path,
                        help="Also decode the twelve sites of this ELF and prove the readers of the eight words")
    args = parser.parse_args()
    track_self_test()
    words = list(TICKER_WORDS)
    if args.elf is not None:
        words = check_sites(args.elf)
    else:
        print("ELF sites: not compared. Pass --elf ELF for the twelve sites and the readers of the words.")
    out = ROOT / "build/self-tests/frame-time"
    out.mkdir(parents=True, exist_ok=True)
    (out / "ppu_recomp.h").write_text(
        "#pragma once\n#include <cstdint>\n"
        "struct ppu_context { std::uint64_t gpr[32]{}, lr{}; };\n"
        "std::uint8_t vm_read8(std::uint64_t address);\n"
        "std::uint32_t vm_read32(std::uint64_t address);\n"
        "std::uint64_t vm_read64(std::uint64_t address);\n"
        "void vm_write32(std::uint64_t address, std::uint32_t value);\n"
        "void vm_write64(std::uint64_t address, std::uint64_t value);\n"
        "",
    )
    text = (ROOT / "src/motorstorm/frame_time.cpp").read_text(encoding="utf-8")
    assert "substep_k=" in text, "the log names the sub-step word"
    assert all(f"0x{value:X}u" in text for value in (SUBSTEP_WORD, SUBSTEP_BITS)), (
        "the native names the sub-step word and the constant of the ELF")
    assert re.search(r"if \(vehicleSubsteps\(\)\) \{", text), "the write of the word follows the switch"
    env = os.environ.copy()
    if os.name == "nt":
        from project import build_environment

        env.update(build_environment())
    compiler = env.get("MV_CLANG") or env.get("CXX") or "c++"
    msvc = Path(compiler).name.lower() in {"cl", "cl.exe", "clang-cl", "clang-cl.exe"}
    native = ROOT / "src/motorstorm/frame_time.cpp"
    fixture = ROOT / "scripts/fixtures/frame_time_fixture.cpp"

    def command(source, exe, define):
        if msvc:
            flags = [
                "/nologo",
                "/std:c++17",
                "/EHsc",
                "/W4",
                "/WX",
                "/D_CRT_SECURE_NO_WARNINGS",
                f"/I{out}",
                *(f"/D{name}" for name in define),
                str(source),
                str(fixture),
                f"/Fe:{exe}",
                f"/Fo{out}{os.sep}",
            ]
        else:
            flags = [
                "-std=c++17",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-I",
                str(out),
                *(f"-D{name}" for name in define),
                str(source),
                str(fixture),
                "-o",
                str(exe),
            ]
        return [compiler, *flags]

    on = dict(env, MS_FRAME_TIME="1")
    on.pop("MS_FIXED_STEP", None)
    on.pop("MS_VEHICLE_SUBSTEPS", None)
    on.pop("MS_DYNAMIC_FPS", None)
    on.pop("MS_VEHICLE_SUBSTEP_UNCAP", None)
    # The death cam switch and log of frame_time.cpp have their own check.
    for name in ("MS_DEATH_CAM_LOG", "MS_DEATH_CAM_SLOWMO"):
        on.pop(name, None)
    fixed_on = dict(on, MS_FIXED_STEP="1")
    measured = dict(on, MS_FIXED_STEP="0")
    base = dict(on, MS_FRAME_TIME="0")
    # Build defines and (mode, environment) of each executable. The clock of the
    # fixture build makes the second boundary of the T1 log exact.
    variants = {
        "clock": (
            [],
            (
                ("countdown", on),
                ("transitions", on),
                ("frame-time", on),
                ("step", on),
                ("original", base),
            ),
        ),
        "fake-clock": (
            ["MOTORSTORM_FRAME_TIME_FIXTURE"],
            (
                ("fixed-step", fixed_on),
                ("fixed-step-slowmo", dict(fixed_on, MS_DEATH_CAM_SLOWMO="0")),
                ("grid-60", dict(on, MS_FIXED_STEP="60")),
                ("grid-240", dict(on, MS_FIXED_STEP="240")),
                ("grid-240-log", dict(on, MS_FIXED_STEP="240", MS_FRAME_TIME_LOG="1")),
                ("grid-invalid", dict(on, MS_FIXED_STEP="61")),
                ("t1-log", dict(fixed_on, MS_FRAME_TIME_LOG="1")),
                ("t1-log-original", dict(base, MS_FRAME_TIME_LOG="1")),
                ("t1-no-log", measured),
                ("t1-pace-log", dict(fixed_on, MS_FRAME_TIME_LOG="1")),
                ("substeps", dict(on, MS_VEHICLE_SUBSTEPS="8")),
                ("substeps-off", on),
                ("substeps-log", dict(on, MS_VEHICLE_SUBSTEPS="8", MS_FRAME_TIME_LOG="1")),
                ("substep-uncap", dict(on, MS_VEHICLE_SUBSTEP_UNCAP="1")),
                ("substep-uncap-off", on),
                ("dynamic-fps", dict(on, MS_DYNAMIC_FPS="1", MS_FRAME_TIME_LOG="1")),
                ("dynamic-fps-fixed-60", dict(on, MS_DYNAMIC_FPS="1", MS_FIXED_STEP="1")),
                ("substeps-off", dict(on, MS_DYNAMIC_FPS="1", MS_VEHICLE_SUBSTEPS="0")),
                ("substep-uncap-off", dict(on, MS_DYNAMIC_FPS="1", MS_VEHICLE_SUBSTEP_UNCAP="0")),
                ("scale", on),
            ),
        ),
    }

    def executable(label, variant):
        return out / f"{label}-{variant}{'.exe' if os.name == 'nt' else ''}"

    def check(source, variant, label):
        define, cases = variants[variant]
        exe = executable(label, variant)
        built_command = command(source, exe, define)
        built = subprocess.run(built_command, env=env, text=True, capture_output=True)
        (out / f"{label}-{variant}-build.log").write_text(
            built.stdout + built.stderr, encoding="utf-8"
        )
        assert built.returncode == 0, built.stdout + built.stderr
        failures, results = [], []
        for mode, environment in cases:
            arguments = [str(exe), mode]
            if mode in ("substeps-log", "dynamic-fps") or mode.startswith("t1-") or mode.startswith("grid-"):
                # These modes hold the stderr of the native in a file.
                arguments.append(str(out / f"{label}-{mode}.stderr"))
            if mode == "scale":
                arguments += [f"{word:X}" for word in words + list(SECOND_WORDS)]
            started = subprocess.run(
                arguments, env=environment, text=True, capture_output=True
            )
            text = started.stdout + started.stderr
            (out / f"{label}-{variant}-{mode}.log").write_text(text, encoding="utf-8")
            failures.append(started.returncode != 0)
            if label == "native":
                assert not failures[-1], text
                results.append(
                    dict(
                        variant=variant,
                        mode=mode,
                        returncode=started.returncode,
                        stdout=started.stdout,
                        stderr=started.stderr,
                    )
                )
        return failures, results, built_command

    results, commands = [], []
    for variant in variants:
        _, found, built_command = check(native, variant, "native")
        results += found
        commands.append(built_command)
    # Each switch alone: an unset MS_FRAME_TIME enables the wrappers, and a
    # value other than 0 or 1 stops the run with the name of the switch. A
    # value of MS_FIXED_STEP that is no grid is off: the grid-invalid case.
    unset = env.copy()
    unset.pop("MS_FRAME_TIME", None)
    assert subprocess.run(
        [str(executable("native", "clock")), "countdown"], env=unset, capture_output=True
    ).returncode == 0
    clock = [str(executable("native", "clock")), "countdown"]
    invalid_env = dict(env, MS_FRAME_TIME="1")
    fake = [str(executable("native", "fake-clock")), "t1-no-log", str(out / "invalid.stderr")]
    # MS_VEHICLE_SUBSTEPS throws on a value that is not 0 or 8: the run stops
    # with the name of the switch.
    for name, value, arguments, message in (
        ("MS_FRAME_TIME", "invalid", clock, "must be 0 or 1"),
        ("MS_FRAME_TIME_LOG", "invalid", fake, "must be 0 or 1"),
        ("MS_VEHICLE_SUBSTEPS", "7", fake, "must be 0 or 8"),
        ("MS_DYNAMIC_FPS", "2", fake, "must be 0 or 1"),
        ("MS_VEHICLE_SUBSTEP_UNCAP", "2", fake, "must be 0 or 1"),
    ):
        invalid = subprocess.run(
            arguments, env=dict(invalid_env, **{name: value}), capture_output=True
        )
        assert invalid.returncode != 0 and f"{name} {message}".encode() in invalid.stdout
    original = native.read_text(encoding="utf-8")
    # Each mutant must fail one case of its build.
    mutations = {
        "no-start-frame": (
            "clock",
            "const std::int64_t frames = 1 + elapsed * ticks / (secs * 1000000);",
            "const std::int64_t frames = elapsed * ticks / (secs * 1000000);",
        ),
        "frame-counter-difference": (
            "clock",
            "vm_read32(self + kFrameCounter) - static_cast<std::uint32_t>(frames)",
            "vm_read32(self + kFrameCounter) - static_cast<std::uint32_t>(frames * 0)",
        ),
        "start-without-load-state": (
            "clock",
            "if (before == kStateLoad && after == kStateCountdown) {",
            "if (before != kStateLoad && after == kStateCountdown) {",
        ),
        "other-state-keeps-countdown": (
            "clock",
            "if (after != kStateCountdown) {",
            "if (false) {",
        ),
        "ignored-original-mode": (
            "clock",
            '            throw std::runtime_error("MS_FRAME_TIME must be 0 or 1");\n'
            '        return !mode || std::strcmp(mode, "0") != 0;',
            '            throw std::runtime_error("MS_FRAME_TIME must be 0 or 1");\n'
            "        return true;",
        ),
        "first-call-stores": (
            "clock",
            "static thread_local bool lastValid = false;",
            "static thread_local bool lastValid = true;",
        ),
        "double-frame-time": (
            "fake-clock",
            "static_cast<double>(frameUs) * 1e-6",
            "static_cast<double>(frameUs) * 2e-6",
        ),
        "no-word-write": (
            "clock",
            "for (const auto word : kFrameTimeWords) vm_write32(word, bits);",
            "for (const auto word : kFrameTimeWords) (void)word;",
        ),
        "other-word": (
            "fake-clock",
            "0xE88010u, 0xE88348u};",
            "0xE88010u, 0xE8834Cu};",
        ),
        "other-guest-step": (
            "fake-clock",
            "constexpr std::uint32_t kTickerStepBits = 0x3C888889u;",
            "constexpr std::uint32_t kTickerStepBits = 0x3C88888Au;",
        ),
        "other-frame-clamp": (
            "fake-clock",
            "constexpr std::uint32_t kFrameClampBits = 0x3D50456Cu;",
            "constexpr std::uint32_t kFrameClampBits = 0x7F7FFFFFu;",
        ),
        "fixed-baseline": (
            "fake-clock",
            "static_cast<std::int64_t>(vm_read64(mode + kTimeModeStep))",
            "static_cast<std::int64_t>(vm_read64(mode + kTimeModeStep) * 0 + 16666)",
        ),
        "timer-step-as-mode": (
            "fake-clock",
            "constexpr std::uint32_t kTimerMode = 0x18u;",
            "constexpr std::uint32_t kTimerMode = 0x10u;",
        ),
        "step-mode-after-original": (
            "clock",
            "        forceMeasuredStep(mode);\n"
            "        game_original_application_processing(context);\n",
            "        game_original_application_processing(context);\n"
            "        forceMeasuredStep(mode);\n",
        ),
        "step-mode-fixed-step-count": (
            "clock",
            "        vm_write32(mode + kTimeModeStepMode, kStepModeMeasured);\n",
            "        vm_write32(mode + kTimeModeStepMode, kStepModeMeasured), "
            "vm_write32(mode + 0x18u, 1u);\n",
        ),
        "step-mode-other-field": (
            "clock",
            "constexpr std::uint32_t kTimeModeStepMode = 0x1Cu;",
            "constexpr std::uint32_t kTimeModeStepMode = 0x18u;",
        ),
        "step-mode-always-stores": (
            "clock",
            "    if (vm_read32(mode + kTimeModeStepMode) != kStepModeMeasured)\n",
            "    if (vm_read32(mode + kTimeModeStepMode) != 2 * kStepModeMeasured)\n",
        ),
        "step-mode-no-mode-guard": (
            "clock",
            "    if (!mode) {",
            "    if (false) {",
        ),
        "step-mode-no-globals-guard": (
            "clock",
            "return globals ? vm_read32(globals + kMainTimer + kTimerMode) : 0u;",
            "return vm_read32(globals + kMainTimer + kTimerMode);",
        ),
        "t1-log-total-field": (
            "fake-clock",
            "constexpr std::uint32_t kTimerStep = 0x10u;",
            "constexpr std::uint32_t kTimerStep = 0x08u;",
        ),
        "t1-log-first-line-early": (
            "fake-clock",
            "if (now - lineStart < std::chrono::seconds(1))",
            "if (now - lineStart < std::chrono::seconds(0))",
        ),
        "t1-log-read-before-original": (
            "fake-clock",
            "    game_original_application_processing(context);\n"
            "    vm_write64(mode + kTimeModeStep, savedModeStep);\n"
            "    // Frame pacing at the end of a 1-step frame. Account for the wall time\n"
            "    // spent inside ApplicationProcessing so we wait only the remaining part\n"
            "    // of the 1/60 s step, never a full step on top of the frame's own work.\n"
            "    if (pacing) {\n"
            "        const auto workUs = std::max<std::int64_t>(\n"
            "            0, std::chrono::duration_cast<std::chrono::microseconds>(hostTime() - now).count());\n"
            "        const auto waitUs = -accumulatorUs - workUs;\n"
            "        if (waitUs > 0) {\n"
            "            waitMicroseconds(waitUs);\n"
            "            accumulatorUs = 0;\n"
            "            last = hostTime();\n"
            "        }\n"
            "    }\n"
            "    if (log)\n"
            "        logMainTimer(steps, droppedUs);",
            "    if (log)\n"
            "        logMainTimer(steps, droppedUs);\n"
            "    game_original_application_processing(context);\n"
            "    vm_write64(mode + kTimeModeStep, savedModeStep);\n"
            "    if (pacing) {\n"
            "        const auto workUs = std::max<std::int64_t>(\n"
            "            0, std::chrono::duration_cast<std::chrono::microseconds>(hostTime() - now).count());\n"
            "        const auto waitUs = -accumulatorUs - workUs;\n"
            "        if (waitUs > 0) {\n"
            "            waitMicroseconds(waitUs);\n"
            "            accumulatorUs = 0;\n"
            "            last = hostTime();\n"
            "        }\n"
            "    }\n",
        ),
        "t1-log-ignored-log-mode": (
            "fake-clock",
            'const char* mode = std::getenv("MS_FRAME_TIME_LOG");',
            'const char* mode = "1";',
        ),
        "t1-log-no-reset": (
            "fake-clock",
            "    lineStart = now;\n    t1Us = 0;\n    calls = 0;\n    steps = 0;\n    droppedUs = 0;",
            "    lineStart = now;",
        ),
        "grid-60-no-cap": (
            "fake-clock",
            '{{"1", "60"}, 16667, 4, true},',
            '{{"1", "60"}, 16667, 100, true},',
        ),
        "fixed-step-no-pause-reset": (
            "fake-clock",
            "    if (paused) {\n        accumulatorUs = 0;",
            "    if (paused) {",
        ),
        "fixed-step-ignored-switch": (
            "fake-clock",
            "                    return &grid;",
            "                    return static_cast<const FixedGrid*>(nullptr);",
        ),
        "fixed-step-default-on": (
            "fake-clock",
            "        if (!mode)\n"
            "            return dynamicFps() ? &kFixedGrids[1] : static_cast<const FixedGrid*>(nullptr);\n"
            '        if (!std::strcmp(mode, "0"))\n'
            "            return static_cast<const FixedGrid*>(nullptr);",
            "        return &kFixedGrids[0];",
        ),
        # The grid of 240 Hz.
        "grid-240-wrong-step": (
            "fake-clock",
            '{{"240", ""}, 4167, 12, false},',
            '{{"240", ""}, 16667, 12, false},',
        ),
        "grid-240-wrong-name": (
            "fake-clock",
            '{{"240", ""}, 4167, 12, false},',
            '{{"241", ""}, 4167, 12, false},',
        ),
        "grid-240-no-cap": (
            "fake-clock",
            '{{"240", ""}, 4167, 12, false},',
            '{{"240", ""}, 4167, 48, false},',
        ),
        "grid-240-pacing": (
            "fake-clock",
            '{{"240", ""}, 4167, 12, false},',
            '{{"240", ""}, 4167, 12, true},',
        ),
        "grid-lost-remainder": (
            "fake-clock",
            "            accumulatorUs -= steps * grid->stepUs;",
            "            accumulatorUs = 0;",
        ),
        "grid-drop-not-counted": (
            "fake-clock",
            "            droppedUs = accumulatorUs - steps * grid->stepUs;",
            "            droppedUs = 0;",
        ),
        "fixed-step-no-pacing": (
            "fake-clock",
            "            pacing = grid->pacing && steps == 1 && accumulatorUs < 0;",
            "            pacing = false;",
        ),
        "fixed-step-pacing-after-two-steps": (
            "fake-clock",
            "            pacing = grid->pacing && steps == 1 && accumulatorUs < 0;",
            "            pacing = accumulatorUs < 0;",
        ),
        "fixed-step-pacing-keeps-debt": (
            "fake-clock",
            "            waitMicroseconds(waitUs);\n            accumulatorUs = 0;\n",
            "            waitMicroseconds(waitUs);\n",
        ),
        "fixed-step-pacing-keeps-frame-start": (
            "fake-clock",
            "            accumulatorUs = 0;\n            last = hostTime();",
            "            accumulatorUs = 0;",
        ),
        "fixed-step-pacing-ignores-work": (
            "fake-clock",
            "        const auto waitUs = -accumulatorUs - workUs;",
            "        (void)workUs; const auto waitUs = -accumulatorUs;",
        ),
        "t1-log-pace-field": (
            "fake-clock",
            '    pacedTotal += pacedUs;\n    pacedUs = 0;',
            '    pacedUs = 0;',
        ),
        "no-second-word-write": (
            "fake-clock",
            "for (const auto word : kFrameSecondWords) vm_write32(word, t1Bits);",
            "for (const auto word : kFrameSecondWords) (void)word;",
        ),
        "other-second-word": (
            "fake-clock",
            "0xE87558u, 0xE8F2B8u, 0xE8E314u};",
            "0xE87558u, 0xE8F2B8u, 0xE8E31Cu};",
        ),
        "second-word-with-baseline": (
            "fake-clock",
            "std::memcpy(&t1Bits, &t1, sizeof(t1Bits));",
            "std::memcpy(&t1Bits, &seconds, sizeof(t1Bits));\n    (void)t1;",
        ),
        "second-word-without-rate": (
            "fake-clock",
            "const float rate = mode ? rateOf(mode) : 1.0f;",
            "const float rate = 1.0f;",
        ),
        # The step mode cases run in the clock variant: a mode that is 0 must
        # cause no read through the null pointer.
        "second-word-rate-without-mode": (
            "clock",
            "const float rate = mode ? rateOf(mode) : 1.0f;",
            "const float rate = rateOf(mode);",
        ),
        "time-rate-wrong-offset": (
            "fake-clock",
            "constexpr std::uint32_t kTimeModeRate = 0x14u;",
            "constexpr std::uint32_t kTimeModeRate = 0x10u;",
        ),
        # The rate comes before the clamp (Timer::Step, then HavokUpdate).
        # Only the row over the clamp at the rate 0.2 tells the two orders apart.
        "second-word-rate-after-clamp": (
            "fake-clock",
            "    const auto t1Us =\n"
            "        static_cast<std::int64_t>(static_cast<double>(rate) * static_cast<double>(frameUs));\n"
            "    const float t1 = std::min(static_cast<float>(static_cast<double>(t1Us) * 1e-6), clamp);",
            "    const float t1 = frame * rate;",
        ),
        "second-word-without-truncation": (
            "fake-clock",
            "    const auto t1Us =\n"
            "        static_cast<std::int64_t>(static_cast<double>(rate) * static_cast<double>(frameUs));\n"
            "    const float t1 = std::min(static_cast<float>(static_cast<double>(t1Us) * 1e-6), clamp);",
            "    const float t1 = std::min(\n"
            "        static_cast<float>(static_cast<double>(rate) * static_cast<double>(frameUs) * 1e-6), clamp);",
        ),
        "fixed-step-words-one-step": (
            "fake-clock",
            "writeFrameWords(steps * grid->stepUs, mode, rate);",
            "writeFrameWords(grid->stepUs, mode, rate);",
        ),
        # The time of the frame on a grid holds the time rate, as the fixed
        # step of TimeMode::updateValues 0x672CC8 does. The rows at the rates
        # 0.2 and 0.7 tell the mutants apart: 0.7 x 16667 = 11666.9 gives
        # 11666.
        "fixed-step-words-without-rate": (
            "fake-clock",
            "writeFrameWords(steps * grid->stepUs, mode, rate);",
            "writeFrameWords(steps * grid->stepUs, mode, 1.0f);",
        ),
        # The zero factor keeps stepRate in use: the build stops on an unused
        # variable.
        "fixed-step-mode-without-rate": (
            "fake-clock",
            "fixedStepUs(steps * grid->stepUs, stepRate)",
            "fixedStepUs(steps * grid->stepUs, 1.0f + 0.0f * stepRate)",
        ),
        "fixed-step-mode-rounded": (
            "fake-clock",
            "    return static_cast<std::int64_t>(rate * static_cast<float>(frameUs));",
            "    return static_cast<std::int64_t>(rate * static_cast<float>(frameUs) + 0.5f);",
        ),
        # MS_DEATH_CAM_SLOWMO=0 on a grid: the wrapper stores the full rate,
        # and the step of T1 uses that rate.
        "fixed-step-slowmo-off": (
            "fake-clock",
            "    if (deathCamSlowMotionOff()) {\n        forceFullRate();\n"
            "        stepRate = rateOf(mode);\n    }\n",
            "    if (deathCamSlowMotionOff()) {\n        stepRate = rate;\n    }\n",
        ),
        "fixed-step-slowmo-entry-rate": (
            "fake-clock",
            "        stepRate = rateOf(mode);",
            "        stepRate = rate;",
        ),
        # The accelerator ramp word on its own: the fixture reads it with the
        # other 1/30 s words and counts the frames of the ramp on the fixed
        # step at the time rate 0.2.
        "ramp-word-not-in-table": (
            "fake-clock",
            "0xE87558u, 0xE8F2B8u, 0xE8E314u};",
            "0xE87558u, 0xE8F2B8u};",
        ),
        "ramp-word-without-rate": (
            "fake-clock",
            "for (const auto word : kFrameSecondWords) vm_write32(word, t1Bits);",
            "for (const auto word : kFrameSecondWords) vm_write32(word, t1Bits);\n"
            "    { std::uint32_t hostBits = 0; std::memcpy(&hostBits, &frame, sizeof(hostBits));\n"
            "      vm_write32(0xE8E314u, hostBits); }",
        ),
        # The time of the fixed step already holds the rate. A second product
        # for the ramp word alone gives three different words.
        "ramp-word-fixed-step-rate-twice": (
            "fake-clock",
            "writeFrameWords(steps * grid->stepUs, mode, rate);",
            "writeFrameWords(steps * grid->stepUs, mode, rate);\n"
            "        if (rate != 1.0f) {\n"
            "            const float scaled = std::min(\n"
            "                static_cast<float>(static_cast<double>(rate) *\n"
            "                                   static_cast<double>(steps * grid->stepUs) * 1e-6),\n"
            "                0.050847456f);\n"
            "            std::uint32_t scaledBits = 0;\n"
            "            std::memcpy(&scaledBits, &scaled, sizeof(scaledBits));\n"
            "            vm_write32(0xE8E314u, scaledBits);\n"
            "        }",
        ),
        # The vehicle sub-step word: GOT 0xE915B8.
        "substep-no-write": (
            "fake-clock",
            "        vm_write32(kSubstepWord, substep ? substep : kSubstepMultiplierBits);\n",
            "        (void)kSubstepWord;\n        (void)kSubstepMultiplierBits;\n        (void)substep;\n",
        ),
        "substep-write-when-off": (
            "fake-clock",
            "    if (vehicleSubsteps()) {\n        std::uint32_t substep = 0;",
            "    if (true) {\n        std::uint32_t substep = 0;",
        ),
        "substep-low-bound": (
            "fake-clock",
            "        if (0.014f < t1 && t1 < 0.028f) {",
            "        if (0.0167f < t1 && t1 < 0.028f) {",
        ),
        "substep-high-bound": (
            "fake-clock",
            "        if (0.014f < t1 && t1 < 0.028f) {",
            "        if (0.014f < t1 && t1 < 0.0208f) {",
        ),
        "substep-numerator-seven": (
            "fake-clock",
            "            const float forced = 7.5f / (0.5f * t1);",
            "            const float forced = 7.0f / (0.5f * t1);",
        ),
        # The window and the multiplier use the step of T1, not the frame of
        # the host. The two rows with the time rate 0.5 tell the two apart.
        "substep-host-frame": (
            "fake-clock",
            "        if (0.014f < t1 && t1 < 0.028f) {\n"
            "            const float forced = 7.5f / (0.5f * t1);",
            "        if (0.014f < frame && frame < 0.028f) {\n"
            "            const float forced = 7.5f / (0.5f * frame);",
        ),
        "substep-other-elf-constant": (
            "fake-clock",
            "constexpr std::uint32_t kSubstepMultiplierBits = 0x43EF999Au;",
            "constexpr std::uint32_t kSubstepMultiplierBits = 0x43EF999Bu;",
        ),
        "dynamic-fps-overwrites-fixed-step": (
            "fake-clock",
            "        const char* mode = std::getenv(\"MS_FIXED_STEP\");\n"
            "        if (!mode)\n"
            "            return dynamicFps() ? &kFixedGrids[1] : static_cast<const FixedGrid*>(nullptr);",
            "        const char* mode = std::getenv(\"MS_FIXED_STEP\");\n"
            "        if (dynamicFps())\n"
            "            return &kFixedGrids[1];\n"
            "        if (!mode)\n"
            "            return static_cast<const FixedGrid*>(nullptr);",
        ),
        "dynamic-fps-forgets-substep-word": (
            "fake-clock",
            "        return mode ? std::strcmp(mode, \"0\") != 0 : dynamicFps();\n"
            "    }();\n"
            "    return value;\n"
            "}\n\n"
            "// MS_VEHICLE_SUBSTEP_UNCAP=1",
            "        return mode && std::strcmp(mode, \"0\") != 0;\n"
            "    }();\n"
            "    return value;\n"
            "}\n\n"
            "// MS_VEHICLE_SUBSTEP_UNCAP=1",
        ),
        "dynamic-fps-forgets-cap-word": (
            "fake-clock",
            "        return mode ? std::strcmp(mode, \"0\") != 0 : dynamicFps();\n"
            "    }();\n"
            "    return value;\n"
            "}\n\n"
            "// GOT 0xE915B0.",
            "        return mode && std::strcmp(mode, \"0\") != 0;\n"
            "    }();\n"
            "    return value;\n"
            "}\n\n"
            "// GOT 0xE915B0.",
        ),
        "substep-uncap-on-by-default": (
            "fake-clock",
            "    if (!substepCapWritten && vehicleSubstepUncap()) {",
            "    if (!substepCapWritten && (vehicleSubstepUncap() || true)) {",
        ),
        "substep-uncap-writes-one-not-inf": (
            "fake-clock",
            "constexpr std::uint32_t kSubstepCapUncapBits = 0x7F800000u; // +inf",
            "constexpr std::uint32_t kSubstepCapUncapBits = 0x3F800000u; // 1.0f",
        ),
    }
    rejected = []
    for name, (variant, before, after) in mutations.items():
        assert original.count(before) == 1, name
        mutant = out / f"{name}.cpp"
        mutant.write_text(original.replace(before, after), encoding="utf-8")
        failures, _, _ = check(mutant, variant, name)
        assert any(failures), name
        rejected.append(name)
    report = dict(
        commands=commands,
        cases=results,
        mutants=rejected,
        sources={
            str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in (native, fixture)
        },
    )
    (out / "result.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    scale = next(case for case in results if case["mode"] == "scale")
    for line in scale["stdout"].splitlines():
        if line.startswith(("scale ", "ramp ")):
            print(line)
    grid = next(case for case in results if case["mode"] == "grid-240")
    for line in grid["stdout"].splitlines():
        if line.startswith("grid 240: "):
            print(line)
    print(
        "PASS native frame time: step mode of T1, countdown, ticker words by the mode "
        f"step, three 1/30 s words with the time of T1 in seconds, base arm, T1 rate log, "
        f"the grids of 60 Hz and 240 Hz with the time rate and {len(rejected)} mutants"
    )


if __name__ == "__main__":
    main()
