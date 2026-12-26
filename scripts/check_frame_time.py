"""Check the frame-time natives with authored calls and a fake guest memory.

The wrapper of ApplicationProcessing sets the step mode of the TimeMode of the
main timer T1 to 1 before the original runs. It stores five 1/60 s words of the
TOC. Their value is 0x3C888889 * frame / baseline. frame is the host time
between two calls, stopped at the clamp of HavokUpdate. baseline is the fixed
step of the TimeMode. The wrapper also stores three 1/30 s words with the time
of T1 in the frame: frame x the time rate of TimeMode + 0x14, truncated to
microseconds and stopped at the clamp after the rate. One of them is the
accelerator ramp of GameVehicleSystem::ApplyInputs (0x651ABC).
With a 30 Hz world clock the words cover up to eight ticks per frame.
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
from collections import Counter, defaultdict, deque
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

    def name(self, header):
        """The name of a section header."""
        start = header[0]
        return self.names[start:self.names.index(b"\0", start)].decode()

    def executable(self, address):
        """Does an executable PT_LOAD segment hold the address?"""
        return any(segment[1] & 1 and segment[3] <= address < segment[3] + segment[5]
                   for segment in self.loads)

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
        """The starts of the function symbols with a size that lie in an executable segment,
        and their names. A function of the ELFv1 ABI has a second symbol with size 8 at its
        descriptor in .opd: that symbol is not code, so it is not in the table."""
        table = self.section(".symtab")
        strings = self.headers[table[6]]
        text = self.data[strings[4]:strings[4] + strings[5]]
        starts, names = [], {}
        for name, info, _, index, value, size in struct.iter_unpack(">IBBHQQ", self.data[table[4]:table[4] + table[5]]):
            if index and info & 0xF == 2 and size and self.executable(value):
                starts.append(value)
                names[value] = text[name:text.index(b"\0", name)].decode("latin-1")
        return sorted(set(starts)), names

    def entry_point(self):
        """The 64-bit ELF header entry address (e_entry, the .opd descriptor of _start)."""
        return struct.unpack_from(">Q", self.data, 24)[0]

    def function_spans(self):
        """Map function symbol start -> exclusive end (start + max size) for sized code symbols."""
        table = self.section(".symtab")
        spans = {}
        for _, info, _, index, value, size in struct.iter_unpack(">IBBHQQ", self.data[table[4]:table[4] + table[5]]):
            if index and info & 0xF == 2 and size and self.executable(value):
                end = value + size
                if end > spans.get(value, 0):
                    spans[value] = end
        return spans

    def descriptors(self):
        """entry address -> TOC, from the descriptors of .opd: two words, entry and TOC."""
        section = self.section(".opd")
        assert section[5] % 8 == 0, f".opd size 0x{section[5]:X} is not a multiple of 8"
        tocs = {}
        for entry, toc in struct.iter_unpack(">II", self.read(section[3], section[5])):
            assert entry not in tocs or tocs[entry] == toc, (
                f".opd entry 0x{entry:06X} has conflicting TOCs "
                f"0x{tocs[entry]:06X} and 0x{toc:06X}")
            tocs[entry] = toc
        return tocs


def sign16(value):
    return value - 0x10000 if value >= 0x8000 else value


SCALAR_WIDTH = {34: 1, 35: 1, 38: 1, 39: 1, 40: 2, 41: 2, 42: 2, 43: 2, 44: 2, 45: 2}
UPDATE_D = {33, 35, 37, 39, 41, 43, 45, 49, 51, 53, 55}  # they write their address to the base


def d_width(opcode, rt):
    """The width in bytes of a D-form load or store."""
    if opcode in MULTIPLE:
        return (32 - rt) * 4
    if opcode in DOUBLE:
        return 8
    return SCALAR_WIDTH.get(opcode, 4)


def decode_ds(word):
    """Return (mnemonic, signed displacement, width) for a DS-form word. The width of a
    reserved form is 0."""
    opcode, selector = word >> 26, word & 3
    disp = sign16(word & 0xFFFC)
    if opcode == 58:
        if selector == 3:
            return "reserved", disp, 0
        return ("lwa" if selector == 2 else "ldu" if selector else "ld"), disp, 4 if selector == 2 else 8
    return ("stdu" if selector == 1 else "std"), disp, 8 if selector < 2 else 0


def branch_target(word, address):
    """The target of a direct branch, b or bc with or without LK. None for another
    instruction. The AA bit selects the absolute form; BD is a 16-bit byte displacement
    (bits 16..29 << 2) and LI is a 26-bit byte displacement (bits 6..29 << 2)."""
    opcode = word >> 26
    if opcode == 18:
        field, bits = word & 0x3FFFFFC, 26
    elif opcode == 16:
        field, bits = word & 0xFFFC, 16
    else:
        return None
    displacement = field - (1 << bits) if field >= 1 << bits - 1 else field
    return (displacement & 0xFFFFFFFFFFFFFFFF) if word & 2 else address + displacement


def touches_word(start, width, displacement):
    """Does an access of width bytes at start overlap the 4-byte word at displacement?"""
    return start < displacement + 4 and start + width > displacement


def reaches(hit, displacement):
    """Does a load or a store with the TOC as base register touch the word at the displacement?"""
    _, _, field, width = hit
    return touches_word(field, width, displacement)


BUDGET = 4_000_000  # instruction visits of one pass: a function that needs more is reported
MAX_VALUES = 64  # distinct TOC offsets tracked per register at one instruction before failing
# Forms that make a new value in a register from a GPR and that the pass does not follow. The
# value can be a TOC address, so the pass reports one that reads a register with a kept
# address: mulli, subfic, rotate/mask (M and MD/MDS forms: rlwimi, rlwinm, rlwnm=23, rldic*=30),
# ori, oris, xori, xoris, andi. and andis.
OTHER_ARITHMETIC = {7: "mulli", 8: "subfic", 20: "rlwimi", 21: "rlwinm", 23: "rlwnm", 30: "rldic",
                    24: "ori", 25: "oris", 26: "xori", 27: "xoris", 28: "andi.", 29: "andis."}
# D-form GPR loads (excluding FP loads 48..51 and stores) that unconditionally overwrite rT
# (or rT..r31 for lmw). Update forms do not kill rA when rT == rA (invalid ISA form).
D_GPR_LOADS = {32, 33, 34, 35, 40, 41, 42, 43, 46}
D_GPR_STORES = {36, 37, 38, 39, 44, 45, 62}  # store rS (field RT) to memory
# Opcodes that read no GPR as an address in an instruction that the pass reaches with them:
# tdi, twi, cmpli and cmpi (rA goes to a trap or a CR field), vector opcode 4 (AltiVec vector
# registers only on Cell PPU), branches and XL-form 19, and FP forms 59, 63.
# System call 17 (sc) is excluded because it consumes implicit ABI argument registers.
NO_GPR = {2, 3, 4, 10, 11, 16, 18, 19, 59, 63}
# X-form instructions that read GPRs and write no GPR (result is a CR field or none).
SAFE_31 = {"cmpw", "cmpd", "cmplw", "cmpld", "tw", "td",
           "mtcrf", "mtocrf", "mtcr", "mtmsr", "mtmsrd", "mtsr", "mtsrin"}
# X-form moves from SPR/CR/MSR/TB that read no GPR and unconditionally overwrite rT.
MF_SPR_CR = {"mflr", "mfctr", "mfxer", "mfspr", "mftb", "mfcr", "mfocrf", "mfmsr"}
VOLATILE_REGS = {0} | set(range(3, 13))
# Registers a callee may read without saving: volatile registers, stack pointer r1, and
# thread/SDA pointer r13.
CALL_ESCAPE_REGS = VOLATILE_REGS | {1, 13}
NOP_WORD = 0x60000000  # ori r0, r0, 0
LI_R2_0 = 0x38400000  # li r2, 0 (initial TOC setup in _start)
STD_R2_SAVE = 0xF8410028  # std r2, 0x28(r1) (ELFv1 ABI TOC save in linker cross-TOC stub)
# The state of the r1 dataflow of a function: the change of r1 since the entry of each path that
# reaches an instruction, or None when no modeled path reaches it. R1_OFFSET_UNKNOWN is the
# offset of a path with a write of r1 whose value the scan does not model.
# R1_OFFSET_ALLOCA is the offset of r1 after a dynamic stack allocation: at or below a
# framed offset of the same path.
R1_OFFSET_UNKNOWN = "r1"
R1_OFFSET_ALLOCA = "alloca"
# Tag for bounded-below open offsets `(R1_OFFSET_BELOW, cap)` with `cap < 0`, stating
# `r1 <= entry + cap`. A non-positive constant change of r1 keeps the bound, so a loop with
# a constant or dynamic stack allocation stays below `entry + cap`.
R1_OFFSET_BELOW = "below"
SLOT_ENTRY = frozenset({0})
SLOT_TOP = frozenset()  # no modeled path reaches the instruction
SLOT_BOTTOM = frozenset({0, R1_OFFSET_UNKNOWN})  # the iteration did not end
SLOT_OFFSET_LIMIT = 32
LD_R2_SAVE = 0xE8410028  # ld r2, 0x28(r1) (ELFv1 ABI TOC restore after call)
LWZ_R2_4_R2 = 0x80420004  # lwz r2, 4(r2) (_start descriptor TOC load)
BCTR = 0x4E800420  # bctr (indirect tail branch in .sceStub.text)
BCTRL = 0x4E800421  # bctrl (ELFv1 indirect call through function descriptor)
R1_STORE_WIDTH = {36: 4, 37: 4, 38: 1, 39: 1, 44: 2, 45: 2, 52: 4, 53: 4, 54: 8, 55: 8}
# Opcode-31 X-form stores: XO -> (byte_width, alignment_mask) or None for variable/cache-line
# stores (`stswx`, `stswi`, `dcbz`). Alignment mask accounts for EA masking on vector stores.
X_STORE_INFO = {
    135: (1, 0), 167: (2, 1), 199: (4, 3), 231: (16, 15), 487: (16, 15),  # stve*x, stvx, stvxl
    215: (1, 0), 247: (1, 0),                                              # stbx, stbux
    407: (2, 0), 439: (2, 0), 918: (2, 0),                                 # sthx, sthux, sthbrx
    150: (4, 0), 151: (4, 0), 183: (4, 0), 662: (4, 0),                    # stwcx., stwx, stwux, stwbrx
    663: (4, 0), 695: (4, 0), 983: (4, 0),                                 # stfsx, stfsux, stfiwx
    149: (8, 0), 181: (8, 0), 214: (8, 0), 727: (8, 0), 759: (8, 0),       # stdx, stdux, stdcx., stfdx, stfdux
    661: None, 725: None, 1014: None,                                      # stswx, stswi, dcbz
}
NORETURN_UNWIND = frozenset({"._Unwind_Resume", ".__cxa_rethrow", ".__cxa_call_unexpected"})
OPERANDS = {}
STATS = {"visits": 0}


def fields(word):
    """The opcode, the RT field (also rS), the RA field and the RB field of an instruction."""
    return word >> 26, word >> 21 & 0x1F, word >> 16 & 0x1F, word >> 11 & 0x1F


def copy_source(word):
    """The source register of a copy (or rA, rS, rS, with or without Rc: mr and mr.), else
    None. The destination is in the RA field."""
    opcode, rs, _, rb = fields(word)
    if opcode == 31 and (word >> 1 & 0x3FF) == 444 and rs == rb:
        return rs
    return None


def root_offset(word):
    """The register and the offset from the TOC that an instruction gives, when it makes an
    address from r2: addi, addic, addic., addis, and a copy of r2. None otherwise."""
    opcode, rt, ra, _ = fields(word)
    if opcode in (12, 13, 14) and ra == 2:
        return rt, sign16(word & 0xFFFF)
    if opcode == 15 and ra == 2:
        return rt, sign16(word & 0xFFFF) << 16
    if copy_source(word) == 2:
        return ra, 0  # or rA, r2, r2: rA is in the RA field, r2 in the RT and RB fields
    return None


def other_arith_io(word):
    """Return (source_registers, kill_register_or_None) for an OTHER_ARITHMETIC instruction."""
    opcode, rt, ra, rb = fields(word)
    if opcode == 20:  # rlwimi rA, rS, ...: reads rS and rA, inserts into rA
        return (rt, ra), None
    if opcode == 30:  # MD/MDS rotate-doubleword forms
        md, mds = (word >> 2) & 7, (word >> 1) & 0xF
        if md == 3:  # rldimi rA, rS, ...
            return (rt, ra), None
        if md in (0, 1, 2):  # rldicl, rldicr, rldic
            return (rt,), ra
        if mds in (8, 9):  # rldcl, rldcr
            return (rt, rb), ra
        return (rt, ra, rb), None
    if opcode in (7, 8):  # mulli, subfic: reads rA, writes rT
        return (ra,), rt
    if opcode == 23:  # rlwnm rA, rS, rB, ...: reads rS and rB, writes rA
        return (rt, rb), ra
    # rlwinm (21), ori/oris/xori/xoris/andi./andis. (24..29): reads rS, writes rA
    return (rt,), ra


def other_arith_write(word):
    """Return the destination GPR written by an OTHER_ARITHMETIC instruction."""
    opcode, rt, ra, _ = fields(word)
    return rt if opcode in (7, 8) else ra


def string_regs(rt, rb):
    """Return the GPRs read by stswi or written by lswi for (rT, NB=rb)."""
    nregs = ((32 if rb == 0 else rb) + 3) // 4
    return {(rt + k) % 32 for k in range(nregs)}


def falls_through(word):
    """Return True if instruction `word` can fall through to the next sequential word."""
    opcode = word >> 26
    if opcode == 18:
        return bool(word & 1)
    if opcode == 16:
        bo, lk = (word >> 21) & 0x1F, word & 1
        return bool(lk or (bo & 0x14) != 0x14)
    if opcode == 19:
        xo, bo, lk = (word >> 1) & 0x3FF, (word >> 21) & 0x1F, word & 1
        return not (xo in (16, 528) and not lk and (bo & 0x14) == 0x14)
    return True


def is_abi_opd_toc_load(word):
    """Return True for ELFv1 indirect-call descriptor TOC load `lwz r2, 4(rX)` (rX != r0, r2)."""
    opcode, rt, ra, _ = fields(word)
    return opcode == 32 and rt == 2 and ra not in (0, 2) and sign16(word & 0xFFFF) == 4


def unmodeled_r2_write(decoder, word, address):
    """Return a reason string if `word` writes r2 outside ELFv1 ABI TOC restores (`ld r2, 0x28(r1)`)
    and indirect-call descriptor loads (`lwz r2, 4(rX)`), else None."""
    if word == NOP_WORD or word == LD_R2_SAVE or is_abi_opd_toc_load(word):
        return None
    opcode, rt, ra, rb = fields(word)
    if opcode in (12, 13, 14, 15) and rt == 2:
        return f"{D_FORM[opcode]} into r2"
    if copy_source(word) is not None:
        return "mr into r2" if ra == 2 else None
    if opcode in OTHER_ARITHMETIC and other_arith_write(word) == 2:
        return f"{OTHER_ARITHMETIC[opcode]} into r2"
    if opcode in D_GPR_LOADS and (rt == 2 or (opcode == 46 and rt <= 2)):
        return f"{D_FORM[opcode]} into r2"
    if opcode in UPDATE_D and ra == 2:
        return f"update form {D_FORM[opcode]} on r2"
    if opcode in DS_FORM:
        mnemonic, _, width = decode_ds(word)
        if not width and (rt == 2 or ra == 2):
            return "reserved DS form on r2"
        if word & 3 == 1 and ra == 2:
            return f"update form {mnemonic} on r2"
        if opcode == 58 and rt == 2:
            return f"{mnemonic} into r2"
    if opcode == 31:
        xo = (word >> 1) & 0x3FF
        if xo == 597 and 2 in string_regs(rt, rb):
            return "lswi into r2"
        if xo == 533:
            return "lswx"
        if 2 in (rt, ra, rb):
            name, registers = decode_operands(decoder, word, address)
            if name is None:
                return "undecoded opcode-31 on r2"
            if name.rstrip(".") not in SAFE_31 and 2 in registers:
                return f"{name} on r2"
    return None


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
    """Flow-sensitive forward dataflow pass over the intra-procedural CFG of `words` for the
    word at `displacement` from the TOC. Seeds every instruction that computes a non-r2
    TOC-relative root and propagates exact TOC offset sets along direct branch and fallthrough
    edges with no distance window. Kills a register only on ISA-unconditional GPR overwrites
    whose inputs hold no kept address (so transfer functions stay monotone). Reports any
    kept-address use it cannot follow, any escape via store/call/return/tail-branch/bctr,
    value-set overflow past MAX_VALUES, or non-convergence past BUDGET visits."""
    n = len(words)
    end = function + 4 * n
    succ = [[] for _ in range(n)]
    for i, word in enumerate(words):
        pc = function + 4 * i
        opcode = word >> 26
        if opcode in (16, 18):
            target = branch_target(word, pc)
            if function <= target < end:
                succ[i].append((target - function) // 4)
        if i + 1 < n and falls_through(word):
            succ[i].append(i + 1)

    in_state = [{} for _ in range(n)]
    in_queue = [False] * n
    queue = deque()
    hits, unresolved = set(), set()

    def enqueue(index, out_map):
        if not out_map:
            return
        cur = in_state[index]
        changed = False
        for reg, vals in out_map.items():
            prev = cur.get(reg)
            if prev is None:
                if len(vals) > MAX_VALUES:
                    unresolved.add((function + 4 * index, f"more than {MAX_VALUES} kept offsets"))
                    continue
                cur[reg] = set(vals)
                changed = True
            elif not vals.issubset(prev):
                merged = prev | vals
                if len(merged) > MAX_VALUES:
                    unresolved.add((function + 4 * index, f"more than {MAX_VALUES} kept offsets"))
                    continue
                cur[reg] = merged
                changed = True
        if changed and not in_queue[index]:
            in_queue[index] = True
            queue.append(index)

    for i, word in enumerate(words):
        pc = function + 4 * i
        r2_issue = unmodeled_r2_write(decoder, word, pc)
        if r2_issue is not None:
            unresolved.add((pc, r2_issue))
        root = root_offset(word)
        if root is not None and root[0] != 2:
            in_queue[i] = True
            queue.append(i)

    visits = 0
    while queue:
        i = queue.popleft()
        in_queue[i] = False
        visits += 1
        if visits > BUDGET:
            unresolved.add((function, f"the pass did not finish in {BUDGET} instruction visits"))
            STATS["visits"] = max(STATS["visits"], visits)
            return sorted(hits), sorted(unresolved)
        word = words[i]
        pc = function + 4 * i
        opcode, rt, ra, rb = fields(word)
        st = dict(in_state[i])
        root = root_offset(word)
        if root is not None and root[0] != 2:
            st[root[0]] = {root[1]}
        elif word == NOP_WORD:
            pass
        elif opcode in (12, 13, 14, 15):
            # addi/addis with rA = 0 load an immediate (kill rT). addic/addic. read r0.
            if rt != 2:
                step = sign16(word & 0xFFFF) << (16 if opcode == 15 else 0)
                if (ra != 0 or opcode in (12, 13)) and ra in st:
                    st[rt] = {value + step for value in st[ra]}
                else:
                    st.pop(rt, None)
        elif (source := copy_source(word)) is not None:
            if ra != 2:
                if source in st:
                    st[ra] = set(st[source])
                else:
                    st.pop(ra, None)
        elif (opcode in D_FORM and opcode > 15) or opcode in DS_FORM or opcode in PSQ:
            # Check escape by storing a kept TOC address to memory.
            if opcode in D_GPR_STORES and rt in st:
                unresolved.add((pc, "store of kept address"))
            elif opcode == 47 and any(reg in st for reg in range(rt, 32)):
                unresolved.add((pc, "stmw of kept address"))
            # Check memory access through a kept base register (r1 or r3..r31; r0 is zero-base).
            if ra not in (0, 2) and ra in st:
                if opcode in PSQ:
                    unresolved.add((pc, "paired single"))
                elif opcode in DS_FORM:
                    _, offset, width = decode_ds(word)
                    if not width:
                        unresolved.add((pc, "reserved DS form"))
                    else:
                        effective = {value + offset for value in st[ra]}
                        if any(touches_word(start, width, displacement) for start in effective):
                            hits.add(pc)
                        if word & 3 == 1:
                            st[ra] = effective
                else:
                    offset, width = sign16(word & 0xFFFF), d_width(opcode, rt)
                    effective = {value + offset for value in st[ra]}
                    if any(touches_word(start, width, displacement) for start in effective):
                        hits.add(pc)
                    if opcode in UPDATE_D:
                        st[ra] = effective
            # A load through a kept base into r2 could load a crafted TOC address.
            if ra not in (0, 2) and ra in st and (
                (opcode in D_GPR_LOADS and (rt == 2 or (opcode == 46 and rt <= 2)))
                or (opcode == 58 and (word & 3) != 3 and rt == 2)
            ):
                unresolved.add((pc, "load r2 from kept address"))
            # Unconditional GPR load kills rT (never FP loads 48..51, never stores).
            if opcode in D_GPR_LOADS:
                if opcode == 46:  # lmw kills rT..r31 (excluding invalid r == rA)
                    for reg in range(rt, 32):
                        if reg != ra:
                            st.pop(reg, None)
                elif not (opcode in UPDATE_D and rt == ra):
                    st.pop(rt, None)
            elif opcode == 58 and (word & 3) != 3:  # ld, ldu, lwa
                if not ((word & 3) == 1 and rt == ra):
                    st.pop(rt, None)
        elif opcode in OTHER_ARITHMETIC:
            sources, dst = other_arith_io(word)
            if any(reg in st for reg in sources):
                unresolved.add((pc, OTHER_ARITHMETIC[opcode]))
            elif dst is not None:
                st.pop(dst, None)
        elif opcode == 17:
            if st:
                unresolved.add((pc, "sc with kept address"))
        elif opcode == 31:
            if st:
                xo = (word >> 1) & 0x3FF
                if xo == 725:  # stswi: implicit registers rT..(rT + ceil(NB/4) - 1) mod 32 plus rA
                    read_regs = string_regs(rt, rb)
                    if ra != 0:
                        read_regs.add(ra)
                    if any(reg in st for reg in read_regs):
                        unresolved.add((pc, "stswi"))
                elif xo == 661:  # stswx: dynamic XER count can read any GPR
                    unresolved.add((pc, "stswx"))
                elif xo == 597:  # lswi: reads rA if nonzero
                    if ra != 0 and ra in st:
                        unresolved.add((pc, "lswi"))
                elif xo == 533:  # lswx: dynamic XER count and base/index
                    unresolved.add((pc, "lswx"))
                else:
                    name, registers = decode_operands(decoder, word, pc)
                    if name is None:
                        if any(reg in st for reg in (rt, ra, rb)):
                            unresolved.add((pc, "undecoded"))
                    elif name.rstrip(".") in SAFE_31:
                        pass
                    elif name.rstrip(".") in MF_SPR_CR:
                        st.pop(rt, None)
                    elif any(reg in st for reg in registers):
                        unresolved.add((pc, name))
        elif opcode not in NO_GPR:
            if st:
                unresolved.add((pc, f"opcode {opcode}"))

        if st:
            # Check register escape across calls, returns, tail branches, bctr, and fallthrough.
            if opcode == 18:
                target = branch_target(word, pc)
                if (word & 1) and any(reg in CALL_ESCAPE_REGS for reg in st):
                    unresolved.add((pc, "call with volatile kept address"))
                elif not (word & 1) and not (function <= target < end):
                    unresolved.add((pc, "tail branch with kept address"))
            elif opcode == 16:
                target = branch_target(word, pc)
                if (word & 1) and any(reg in CALL_ESCAPE_REGS for reg in st):
                    unresolved.add((pc, "call with volatile kept address"))
                elif not (word & 1) and not (function <= target < end):
                    unresolved.add((pc, "tail branch with kept address"))
            elif opcode == 19:
                xo, lk = (word >> 1) & 0x3FF, word & 1
                if xo == 16 and not lk:
                    unresolved.add((pc, "return with kept address"))
                elif xo in (16, 528) and lk and any(reg in CALL_ESCAPE_REGS for reg in st):
                    unresolved.add((pc, "indirect call with volatile kept address"))
                elif xo == 528 and not lk:
                    unresolved.add((pc, "bctr with kept address"))
            if i + 1 == n and falls_through(word):
                unresolved.add((pc, "fallthrough with kept address"))
            for next_i in succ[i]:
                enqueue(next_i, st)
    STATS["visits"] = max(STATS["visits"], visits)
    return sorted(hits), sorted(unresolved)


def slot_store_end(word):
    """Exclusive upper offset relative to r1 when `word` is a D/DS/stmw store through r1
    overlapping [r1+0x28, r1+0x30) (including `std r2, 0x28(r1)` -> 0x30), else None."""
    if word is None:
        return None
    op, rt, ra, _ = fields(word)
    if ra != 1:
        return None
    if op in R1_STORE_WIDTH:
        lo = sign16(word & 0xFFFF)
        hi = lo + R1_STORE_WIDTH[op]
    elif op == 47:  # stmw
        lo = sign16(word & 0xFFFF)
        hi = lo + 4 * (32 - rt)
    elif op == 62 and (word & 3) < 2:  # std / stdu
        lo = sign16(word & 0xFFFC)
        hi = lo + 8
    else:
        return None
    return hi if lo < 0x30 and hi > 0x28 else None


def is_non_r2_slot_store(word):
    """True when `word` is a D/DS/stmw store through r1 overlapping [r1+0x28, r1+0x30) other
    than `std r2, 0x28(r1)`."""
    return word != STD_R2_SAVE and slot_store_end(word) is not None


def touches_r2(word):
    """Conservative check: True if `word` may read or write r2, execute a trap/syscall/op-19
    control transfer, or use an unmodeled string or paired-single instruction."""
    if word == NOP_WORD:
        return False
    if root_offset(word) is not None:
        return True
    op, rt, ra, rb = fields(word)
    if op in (17, 19):
        return True
    if op in (2, 3) and ra == 2:
        return True
    if op in D_FORM:
        if ra == 2:
            return True
        if op in (12, 13, 14, 15) and rt == 2:
            return True
        if op in D_GPR_LOADS and (rt == 2 or (op == 46 and rt <= 2)):
            return True
        if op in (36, 37, 38, 39, 44, 45, 47) and (rt == 2 or (op == 47 and rt <= 2)):
            return True
    elif op in DS_FORM:
        if ra == 2 or rt == 2:
            return True
    elif op in PSQ and ra == 2:
        return True
    elif op in OTHER_ARITHMETIC:
        srcs, _ = other_arith_io(word)
        if 2 in srcs or other_arith_write(word) == 2:
            return True
    elif op == 31:
        xo = (word >> 1) & 0x3FF
        if xo in (597, 725):
            if ra == 2 or 2 in string_regs(rt, rb):
                return True
        elif xo in (533, 661) or 2 in (rt, ra, rb):
            return True
    return False


# Opcode 31 forms by the GPR that they write. The destination of the arithmetic, move and
# load forms is the register of the RT field (bits 6 to 10). The destination of the logical
# and shift forms is the register of the RA field (bits 11 to 15).
GPR_RT_31 = frozenset({8, 9, 10, 11,                       # subfc, mulhdu, addc, mulhwu
                       19, 20, 21, 23, 26,                 # mfcr, lwarx, ldx, lwzx, cntlzw
                       40, 53, 55, 58,                     # subf, ldux, lwzux, cntlzd
                       73, 75, 84, 87, 104, 119, 122, 136,  # mulhd, mulhw, ldarx, lbzx, neg, lbzux,
                       138,                                # popcntb, subfe, adde
                       200, 202, 232, 233, 234, 235,       # subfze, addze, subfme, mulld, addme, mullw
                       265, 266, 267, 279,                 # modud, add, moduw, lhzx
                       311, 339, 341, 371, 373, 375, 378,  # lhzux, mfspr, lwax, mftb, lwaux, lhaux, popcntw
                       457, 459, 489, 491, 498, 506,       # divdu, divwu, divd, divw, prtyd, popcntd
                       508, 530, 534,                      # cmpb, prtyw, lwbrx
                       777, 779, 922, 954, 986})           # modsd, modsw, extsh, extsb, extsw
GPR_RA_31 = frozenset({24, 27, 28, 60, 124, 284, 316,     # slw, sld, and, andc, nor, eqv, xor
                       412, 444, 476, 536, 539,            # orc, or, nand, srw, srd
                       792, 794, 824, 826, 827, 890})      # sraw, srad, srawi, sradi, sraq
# X-form loads and stores with update: they add the index register to the base register (bits
# 11 to 15).
RA_UPDATE_31 = frozenset({53, 55, 119, 181, 183, 247, 311, 373, 375, 439})
# X-form floating-point loads and stores: bit 31 = 1 adds the index register to the base.
FP_UPDATE_31 = frozenset({503, 535, 567, 599, 631, 663, 695, 727, 759, 855})
# Opcode 31 forms that write no GPR: compares, traps, stores without update, cache and move
# instructions to the SPR, CR, MSR and SR, and the vector forms (their destination is a VSR).
NO_GPR_31 = frozenset({0, 4, 6, 32, 38, 54, 68, 71,        # cmp, tw, lvsl, cmpl, lvsr, dcbst, td, lvewx
                       86, 103, 135, 144, 146, 149,        # dcbf, lvx, stvebx, mtcrf, mtmsr, stdx
                       150, 151, 167, 178, 199, 210,       # stwcx., stwx, stvehx, mtmsrd, stvewx, mtsr
                       214, 215, 231, 242, 246,            # stdcx., stbx, stvx, mtsrin, dcbtst
                       274, 278, 306, 359, 402, 407,       # tlbiel, dcbt, tlbie, lvxl, slbmte, sthx
                       434, 438, 462, 467, 487, 566,       # slbie, ecowx, mtpmr, mtspr, stvxl, tlbsync
                       598, 660, 661, 662, 725,            # sync, stdbrx, stswx, stwbrx, stswi
                       854, 918, 982, 1014})               # eieio, sthbrx, icbi, dcbz


RT_DEST = (7, 8, 12, 13, 14, 15, 32, 33, 34, 35, 40, 41, 42, 43, 58)
RA_DEST = (20, 21, 23, 24, 25, 26, 27, 28, 29, 30)


def gpr_writes(word):
    """The GPRs that `word` writes. A form outside the tables counts as a write of the registers
    of the RT and RA fields. A system call changes no register of the scan."""
    opcode, rt, ra, rb = fields(word)
    if opcode == 58:  # ld/lwa write rT; ldu (bits 30..31 == 1) also writes rA
        return frozenset({rt} | ({ra} if (word & 3) == 1 else set()))
    if opcode in RT_DEST:
        return frozenset({rt} | ({ra} if opcode in UPDATE_D else set()))
    if opcode in RA_DEST or opcode in UPDATE_D:
        return frozenset({ra})
    if opcode == 46 or opcode == 56 and rt <= 1:  # lmw and lq load rT and the registers after it
        return frozenset(range(rt, 32))
    if opcode == 62:  # stdu rS, ds(rA) writes rA
        return frozenset({ra}) if word & 3 == 1 else frozenset()
    if opcode in (56, 57, 60, 61):  # psq_l and psq_st with update write rA
        return frozenset({ra})
    if opcode != 31:
        return frozenset()
    xo = (word >> 1) & 0x3FF
    if xo == 597:  # lswi loads NB bytes to rT and the registers after it
        return frozenset(string_regs(rt, rb))
    if xo == 533:  # lswx loads a number of bytes that the scan does not know
        return frozenset(range(rt, 32))
    if xo in GPR_RT_31:
        return frozenset({rt} | ({ra} if xo in RA_UPDATE_31 else set()))
    if xo in GPR_RA_31 or xo in RA_UPDATE_31:
        return frozenset({ra})
    if xo in FP_UPDATE_31:
        return frozenset({ra}) if word & 1 else frozenset()
    if xo in NO_GPR_31:
        return frozenset()
    return frozenset({rt, ra})


def writes_r1(word):
    """True when `word` writes r1."""
    return 1 in gpr_writes(word)


def r1_delta(word):
    """The change of r1 that `word` makes: an int for `addi r1, r1, d` (also addic and addis)
    and for `stdu rS, d(r1)`; R1_OFFSET_UNKNOWN for another write of r1; None when `word` does
    not write r1."""
    opcode, rt, ra, _ = fields(word)
    if ra == 1:
        if opcode in (12, 13, 14) and rt == 1:
            return sign16(word & 0xFFFF)
        if opcode == 15 and rt == 1:
            return sign16(word & 0xFFFF) << 16
        if opcode == 62 and (word & 3) == 1:
            return sign16(word & 0xFFFC)
    return R1_OFFSET_UNKNOWN if writes_r1(word) else None


M64 = (1 << 64) - 1


def sign64(value):
    """`value` as a signed 64-bit integer."""
    return value - (1 << 64) if value >> 63 else value


def rotate(value, shift, bits=64):
    """The rotate left of the low `bits` of `value` by `shift`."""
    limit = (1 << bits) - 1
    value &= limit
    return (value << shift | value >> (bits - shift)) & limit if shift else value


def rotate_mask(word):
    """(source, dest, shift, mask) of the rotate left with a constant mask (rldicl, rldicr,
    rldic, opcode 30). `mask` is an integer mask (bit 0 is the least significant bit). rldicl
    keeps the 64 - MB least significant bits, rldicr the ME + 1 most significant bits, and
    rldic the bits 63 - ME to 63 - SH. None for another instruction."""
    if (word >> 26) != 30:
        return None
    kind = (word >> 2) & 7
    shift = ((word >> 11) & 0x1F) | ((word >> 1) & 1) << 5
    bound = ((word >> 6) & 0x1F) | ((word >> 5) & 1) << 5
    high = M64 ^ ((1 << (63 - bound)) - 1)  # the ME + 1 most significant bits
    if kind == 0:  # rldicl keeps the IBM bits MB to 63
        mask = (1 << (64 - bound)) - 1
    elif kind == 1:  # rldicr keeps the IBM bits 0 to ME
        mask = high
    elif kind == 2 and bound >= shift:  # rldic keeps the IBM bits SH to ME
        mask = high & ((1 << (64 - shift)) - 1)
    else:
        return None
    return (word >> 21) & 0x1F, (word >> 16) & 0x1F, shift, mask


def rotate_mask_32(word):
    """(source, dest, shift, mask) of rlwinm (opcode 21). `mask` is an integer mask of the 32
    least significant bits and keeps the IBM bits MB to ME, or both ends when MB is above ME.
    None for another instruction."""
    if (word >> 26) != 21:
        return None
    mb, me = (word >> 6) & 0x1F, (word >> 1) & 0x1F
    if mb <= me:
        mask = ((1 << (me - mb + 1)) - 1) << (31 - me)
    else:
        mask = ((1 << (32 - mb)) - 1) | (((1 << (me + 1)) - 1) << (31 - me))
    return (word >> 21) & 0x1F, (word >> 16) & 0x1F, (word >> 11) & 0x1F, mask


NO_VALUE = (None, 0)  # no constant and no bit that is zero on each value


def value_at(reg, words, address, has_pred, depth=0):
    """(constant, bits that are zero) of GPR `reg` before the instruction at `address`, from the
    straight-line block of that instruction: (c, M64 ^ c) for an exact constant c, (None, z)
    when the bits z are zero on each value that the block makes. NO_VALUE when the block does
    not show the value. The block starts at the first instruction that another instruction
    enters by a branch (`has_pred`), ends at a branch, and holds at most 12 instructions. A
    path that enters at `address` itself does not come through the block: NO_VALUE."""
    if has_pred(address):
        return NO_VALUE
    walk = address - 4
    for _ in range(12):
        word = words.get(walk)
        if word is None or branch_target(word, walk) is not None or not falls_through(word):
            break
        first = has_pred(walk)
        if reg in gpr_writes(word):
            if depth < 4:
                return value_after(word, words, walk, has_pred, depth)
            break
        if first:
            break
        walk -= 4
    return NO_VALUE


def value_after(word, words, address, has_pred, depth):
    """value_at of the destination of `word`. `lwz`, a copy, `addi`, `addis`, `ori` with the
    register as its source, `rlwinm` and the rotate left with a constant mask give a constant
    or bits that are zero. The other forms give NO_VALUE."""
    opcode, rt, ra, rb = fields(word)

    def operand(reg):
        return value_at(reg, words, address, has_pred, depth + 1)

    def exact(value):
        value &= M64
        return value, M64 ^ value

    if opcode == 32:  # lwz loads 32 bits into a 64-bit register
        return None, M64 ^ 0xFFFFFFFF
    if opcode in (14, 15):  # addi and addis
        known = exact(0) if ra == 0 else operand(ra)
        step = sign16(word & 0xFFFF) << (16 if opcode == 15 else 0)
        if known[0] is not None:
            return exact(known[0] + step)
        return known if step == 0 else NO_VALUE
    if opcode == 24 and ra == rt:  # ori rA, rA, UI
        known = operand(ra)
        immediate = word & 0xFFFF
        if known[0] is not None:
            return exact(known[0] | immediate)
        return None, known[1] & (M64 ^ immediate)
    source = copy_source(word)
    if source is not None:
        return operand(source)
    if opcode == 31 and (word >> 1) & 0x3FF == 316 and rt == rb:  # xor rA, rS, rS -> 0
        return exact(0)
    if opcode == 31 and (word >> 1) & 0x3FF == 104:  # neg rT, rA preserves trailing zero bits
        known = operand(ra)
        if known[0] is not None:
            return exact(-known[0])
        return None, known[1] & ~(known[1] + 1) & M64
    if opcode == 21:  # rlwinm makes a 32-bit value in a 64-bit register
        known = operand(rt)
        _, _, shift, mask = rotate_mask_32(word)
        if known[0] is not None:
            return exact(rotate(known[0], shift, 32) & mask)
        return None, rotate(known[1], shift, 32) | 0xFFFFFFFF ^ mask | M64 ^ 0xFFFFFFFF
    turn = rotate_mask(word)
    if turn is not None:
        source, _, shift, mask = turn
        known = operand(source)
        if known[0] is not None:
            return exact(rotate(known[0], shift) & mask)
        return None, rotate(known[1], shift) | M64 ^ mask
    return NO_VALUE


def negated_source(reg, words, address, has_pred):
    """(address, source register) when the last instruction that wrote GPR `reg` in the
    straight-line block before `address` is `neg reg, source`. None otherwise."""
    if has_pred(address):
        return None
    walk = address - 4
    for _ in range(12):
        word = words.get(walk)
        if word is None or branch_target(word, walk) is not None or not falls_through(word):
            return None
        first = has_pred(walk)
        if reg in gpr_writes(word):
            if (not first and (word >> 26) == 31 and (word >> 1) & 0x3FF == 104
                    and (word >> 21) & 0x1F == reg):
                return walk, (word >> 16) & 0x1F
            return None
        if first:
            return None
        walk -= 4
    return None


def alloca_delta(words, address, has_pred):
    """The change of r1 by the instruction at `address`: r1_delta, except for `stdux rS, r1,
    rX` when the block shows the value of rX. When the block shows `neg rX, rY` and bit 63 of
    rY is zero, rX is not positive: r1 does not rise, and the store writes below the entry
    value of r1 (the idiom of a dynamic stack allocation). R1_OFFSET_ALLOCA then, or the exact
    change for an exact constant. R1_OFFSET_UNKNOWN when the block does not show the value."""
    word = words[address]
    change = r1_delta(word)
    if change is not R1_OFFSET_UNKNOWN:
        return change
    opcode, _, ra, x = fields(word)
    if ra != 1 or opcode != 31 or (word >> 1) & 0x3FF != 181 or x == 1:
        return change
    negated = negated_source(x, words, address, has_pred)
    if negated is not None:
        known = value_at(negated[1], words, negated[0], has_pred)
        if known[1] >> 63 & 1:
            return R1_OFFSET_ALLOCA if known[0] is None else -known[0]
    known = value_at(x, words, address, has_pred)
    if known[0] is not None:
        return sign64(known[0])
    return change


def is_below(offset):
    """True when `offset` is a bounded-below tuple `(R1_OFFSET_BELOW, cap)`."""
    return isinstance(offset, tuple) and offset[0] == R1_OFFSET_BELOW


def below_bound(offset):
    """The negative upper bound of a `below(offset)` element (int or `(R1_OFFSET_BELOW, cap)`)."""
    return offset[1] if is_below(offset) else offset


def below(offset):
    """True when `offset` states that r1 is strictly below its entry value."""
    return is_below(offset) or type(offset) is int and offset < 0


def slot_limit(offsets):
    """Collapse `offsets` when it holds R1_OFFSET_UNKNOWN, a bounded-below offset, or more
    than SLOT_OFFSET_LIMIT entries. When every entry is strictly below 0, collapse to one
    bounded-below offset `(R1_OFFSET_BELOW, max_bound)` keeping the tightest upper bound;
    otherwise collapse to `{R1_OFFSET_UNKNOWN}`."""
    if R1_OFFSET_UNKNOWN in offsets:
        return frozenset({R1_OFFSET_UNKNOWN})
    if len(offsets) > SLOT_OFFSET_LIMIT or any(is_below(offset) for offset in offsets):
        if offsets and all(below(offset) for offset in offsets):
            return frozenset({(R1_OFFSET_BELOW, max(below_bound(offset) for offset in offsets))})
        return frozenset({R1_OFFSET_UNKNOWN})
    return offsets


def slot_meet(left, right):
    """The offsets of both paths: None when neither path reaches."""
    if left is None:
        return right
    if right is None:
        return left
    return slot_limit(left | right)


def slot_step(delta, offsets):
    """The offsets after an instruction with the change of r1 `delta` (see r1_delta)."""
    if offsets is None or delta is None:
        return offsets
    if delta is R1_OFFSET_UNKNOWN:
        return frozenset({R1_OFFSET_UNKNOWN})
    if delta is R1_OFFSET_ALLOCA:
        if not offsets:
            return offsets
        if all(below(offset) for offset in offsets):
            return frozenset({(R1_OFFSET_BELOW, max(below_bound(offset) for offset in offsets))})
        return frozenset({R1_OFFSET_UNKNOWN})
    return slot_limit(frozenset(slot_shift(o, delta) for o in offsets))


def slot_shift(offset, delta):
    """The offset after a constant change `delta` of r1 (a number): a bounded-below offset
    keeps its upper bound on a non-positive shift and widens to R1_OFFSET_UNKNOWN otherwise."""
    if type(offset) is int:
        return offset + delta
    if is_below(offset) and delta <= 0:
        return offset
    return R1_OFFSET_UNKNOWN


def framed(offsets, hi=0x30):
    """True when on every modeled path r1 is strictly below its entry value and a store ending
    at `r1 + hi` lies at or below `entry + 0x28` (disjoint from `[entry+0x28, entry+0x30)`)."""
    return all(below(offset) and below_bound(offset) + hi <= 0x28 for offset in offsets)


def function_graph(function, end, word_at, in_non_exec):
    """The instructions of the function at `function` over [function, end) that lie in an
    executable section, and the `successors` of each, inside the function: the next
    instruction by fallthrough (not after an unconditional branch or return) and the target
    of a direct branch. An indirect branch has no target here."""
    words = {}
    for address in range(function, end, 4):
        if not in_non_exec(address):
            word = word_at(address)
            if word is not None:
                words[address] = word
    successors = {}
    for address, word in words.items():
        following = address + 4 if address + 4 in words else None
        opcode = word >> 26
        if opcode in (16, 18):
            target = branch_target(word, address)
            targets = [following] if falls_through(word) else []
            if opcode == 18 and not word & 1:
                targets = [target]
            elif opcode == 16 and target != following:
                targets.append(target)
        elif opcode == 19 and (word >> 1) & 0x3FF in (16, 528):
            targets = [following] if falls_through(word) else []  # bclr and bcctr
        else:
            targets = [following]
        successors[address] = [t for t in targets if t in words]
    return words, successors


def predecessors_of(successors):
    """The direct predecessors inside the function, by instruction: the instruction before an
    instruction that follows by fallthrough, and the source of a direct branch."""
    predecessors = defaultdict(list)
    for address, targets in successors.items():
        for target in targets:
            predecessors[target].append(address)
    return predecessors


def flow_shape(words, successors, entries):
    """(order, preds, jumps, inner) of a function for a forward dataflow. `order` sorts the
    instructions. `preds` holds the direct predecessors inside the function. `jumps` holds the
    indirect branches that are not unconditional returns (`bctr`, and a conditional `bclr`).
    `inner` holds the instructions that no path from an entry reaches with r1 at its entry
    value: an indirect branch with a frame lands only there."""
    order = sorted(words)
    preds = predecessors_of(successors)
    jumps = []
    outer = set()
    pending = list(entries)
    while pending:
        address = pending.pop()
        if address in outer or address not in words:
            continue
        outer.add(address)
        if r1_delta(words[address]) is None:
            pending.extend(successors[address])
    for address in order:
        word = words[address]
        extended, bo = (word >> 1) & 0x3FF, (word >> 21) & 0x1F
        if ((word >> 26) == 19 and not word & 1 and extended in (16, 528)
                and not (extended == 16 and (bo & 0x14) == 0x14)):
            jumps.append(address)
    return order, preds, jumps, frozenset(order) - outer


def function_entries(function, words, incoming, opd_entries=()):
    """The entries of the function at `function`: its first instruction, each unsized `.opd`
    entry inside its extent, and each instruction that a direct branch of another function
    reaches."""
    return ({function}
            | {entry for entry in opd_entries if entry in words}
            | {target for source, target, *_ in incoming if target in words and source not in words})


def landing_pads(order, successors, preds, entries):
    """Instructions that may serve as indirect-branch landing pads: rootless instructions
    (no direct predecessor and not a function entry) plus one seed per isolated cycle that no
    entry or rootless instruction reaches."""
    pads = {address for address in order if not preds[address] and address not in entries}
    reached = set(entries) | pads
    work = list(reached)
    while work:
        cur = work.pop()
        for nxt in successors.get(cur, ()):
            if nxt not in reached:
                reached.add(nxt)
                work.append(nxt)
    for address in order:
        if address not in reached:
            pads.add(address)
            reached.add(address)
            work = [address]
            while work:
                cur = work.pop()
                for nxt in successors.get(cur, ()):
                    if nxt not in reached:
                        reached.add(nxt)
                        work.append(nxt)
    return pads


def _spr_number(word):
    raw = (word >> 11) & 0x3FF
    return ((raw & 0x1F) << 5) | (raw >> 5)


def _is_mtspr(word, spr):
    return (word >> 26) == 31 and ((word >> 1) & 0x3FF) == 467 and _spr_number(word) == spr


def _is_mfspr(word, spr):
    return (word >> 26) == 31 and ((word >> 1) & 0x3FF) == 339 and _spr_number(word) == spr


def _const_meet(left, right):
    if left is None:
        return right
    if right is None:
        return left
    if left is True or right is True:
        return True
    merged = left | right
    return True if len(merged) > SLOT_OFFSET_LIMIT else merged


def reaching_constants(words, successors, entries, reg, block_start):
    """Forward dataflow of constant values of GPR `reg` (also tracking LR/CTR when `reg` reads
    them via `mflr`/`mfctr`). Returns `{address: None | True | frozenset[int]}` (None =
    unreached, True = unknown), or None if iteration does not converge."""
    order, preds, jumps, _ = flow_shape(words, successors, entries)
    pads = landing_pads(order, successors, preds, entries)
    uses_lr = any(_is_mfspr(w, 8) and ((w >> 21) & 31) == reg for w in words.values())
    uses_ctr = any(_is_mfspr(w, 9) and ((w >> 21) & 31) == reg for w in words.values())

    def eval_reg(src, address):
        val = value_at(src, words, address, block_start)
        return frozenset({val[0]}) if val[0] is not None else True

    def step(address, word, state):
        rv, lv, cv = state
        opcode, rt, ra, rb = fields(word)
        # A call is each branch with the link bit: `bl`, a `bc` with LK (`bcl`), and a `bclr`
        # or `bcctr` with LK (`bclrl`, `bcctrl`). The callee can change LR, CTR and the
        # volatile registers.
        is_call = ((opcode in (16, 18, 19) and (word & 1)) or word == BCTRL)
        # A `bc`, `bclr` or `bcctr` with BO bit 2 clear decrements CTR.
        decrements_ctr = ((opcode == 16 or (opcode == 19 and ((word >> 1) & 0x3FF) in (16, 528)))
                          and not (rt & 4))
        nlv, ncv = lv, cv
        if uses_lr:
            if is_call:
                nlv = True
            elif _is_mtspr(word, 8):
                nlv = rv if rt == reg else eval_reg(rt, address)
        if uses_ctr:
            if is_call or decrements_ctr:
                ncv = True
            elif _is_mtspr(word, 9):
                ncv = rv if rt == reg else eval_reg(rt, address)
        if is_call and reg in VOLATILE_REGS:
            nrv = True
        elif uses_lr and _is_mfspr(word, 8) and rt == reg:
            nrv = lv
        elif uses_ctr and _is_mfspr(word, 9) and rt == reg:
            nrv = cv
        elif reg not in gpr_writes(word):
            nrv = rv
        elif opcode == 14 and ra == 0 and rt == reg:
            nrv = frozenset({sign16(word & 0xFFFF) & M64})
        elif opcode == 15 and ra == 0 and rt == reg:
            nrv = frozenset({(sign16(word & 0xFFFF) << 16) & M64})
        elif opcode == 31 and ((word >> 1) & 0x3FF) == 316 and rt == rb and ra == reg:
            nrv = frozenset({0})
        elif opcode in (24, 25) and ra == rt == reg and rv is not True and rv is not None:
            add = (word & 0xFFFF) << (16 if opcode == 25 else 0)
            nrv = frozenset((v | add) & M64 for v in rv)
        elif opcode in (12, 14) and ra == reg and rt == reg and rv is not True and rv is not None:
            delta = sign16(word & 0xFFFF)
            nrv = frozenset((v + delta) & M64 for v in rv)
            if len(nrv) > SLOT_OFFSET_LIMIT:
                nrv = True
        else:
            nrv = True
        return nrv, nlv, ncv

    init_entry = (True, True, True)
    before = {}
    after = {}
    for _ in range(4096):
        changed = False
        hub = None
        for site in jumps:
            s = after.get(site)
            if s is None:
                continue
            hub = s if hub is None else (
                _const_meet(hub[0], s[0]), _const_meet(hub[1], s[1]), _const_meet(hub[2], s[2]))
        for address in order:
            st = init_entry if address in entries else None
            for predecessor in preds[address]:
                s = after.get(predecessor)
                if s is None:
                    continue
                st = s if st is None else (
                    _const_meet(st[0], s[0]), _const_meet(st[1], s[1]), _const_meet(st[2], s[2]))
            if address in pads and hub is not None:
                st = hub if st is None else (
                    _const_meet(st[0], hub[0]), _const_meet(st[1], hub[1]), _const_meet(st[2], hub[2]))
            if before.get(address, False) != st:
                before[address] = st
                changed = True
            after[address] = None if st is None else step(address, words[address], st)
        if not changed:
            return {address: (None if st is None else st[0]) for address, st in before.items()}
    return None


def restore_flow(function, words, successors, incoming, in_edges, decoder,
                 opd_entries=(), extra_slot_stores=()):
    """Forward dataflow of the TOC save slot in the function at `function`. Returns the state
    before each instruction: None when no modeled path reaches it, else the set of (stored,
    loads) pairs of the paths that reach it. Returns None when the iteration does not end.

    `stored` is True when a path passed a `std r2, 0x28(r1)` that stored the TOC of the entry,
    and no write of r1, no other store into the slot and no other write of r2 lies after it.
    `loads` is the number of ABI descriptor TOC loads on the path after the last restore
    `ld r2, 0x28(r1)`, up to 2. A `std r2, 0x28(r1)` stores the TOC of the entry only when
    `loads` is 0: a descriptor load without its restore switched r2 before. A call changes
    nothing: it preserves r1, the slot of the frame (rules R2 and R3) and the TOC (the rule of
    the descriptor loads). The paths are the direct branches inside the function and the
    fallthroughs. Each entry starts with (False, 0). The targets of an indirect branch are not
    known: the state of the indirect branches reaches the indirect landing pads (instructions
    with no direct predecessor and isolated cycles). Limit: a landing at an instruction that
    a direct path reaches is not modeled."""
    entries = function_entries(function, words, incoming, opd_entries)
    order, preds, jumps, _ = flow_shape(words, successors, entries)
    pads = landing_pads(order, successors, preds, entries)
    extra_kills = frozenset(extra_slot_stores)
    effects = {}
    for address in order:
        word = words[address]
        if word == STD_R2_SAVE or is_abi_opd_toc_load(word) or word == LD_R2_SAVE:
            effects[address] = None
        elif address in extra_kills or is_non_r2_slot_store(word) or r1_delta(word) is not None:
            effects[address] = False  # the slot does not hold the word of the store; r2 keeps
        else:
            effects[address] = True if unmodeled_r2_write(decoder, word, address) is not None else None
    before = dict.fromkeys(order)
    after = {}
    for _ in range(4096):
        changed = False
        hub = frozenset()
        for site in jumps:
            hub |= after.get(site, frozenset())
        for address in order:
            state = {(False, 0)} if address in entries else set()
            for predecessor in preds[address]:
                state |= after.get(predecessor, frozenset())
            if address in pads and hub:
                state |= hub
            state = frozenset(state)
            if state != before[address]:
                before[address] = state
                changed = True
            if not state:
                after[address] = state
                continue
            word, effect = words[address], effects[address]
            if word == STD_R2_SAVE:
                state = frozenset((loads == 0, loads) for _, loads in state)
            elif effect is None:
                if is_abi_opd_toc_load(word):
                    state = frozenset((stored, min(loads + 1, 2)) for stored, loads in state)
                elif word == LD_R2_SAVE:
                    state = frozenset((stored, 0) for stored, _ in state)
            elif effect:
                state = frozenset((False, 2) for _ in state)
            else:
                state = frozenset((False, loads) for _, loads in state)
            after[address] = state
        if not changed:
            return before
    return None


def sce_stub_issue(stub, word_at, in_non_exec):
    """True when the `.sceStub.text` stub at `stub` does not store r2 at 0x28(r1) before its
    last instruction with the r1 of its caller: the restore after `bl stub` loads that word."""
    walk = stub
    for _ in range(16):
        word = word_at(walk)
        if word is None or in_non_exec(walk):
            return True
        if word == STD_R2_SAVE:
            return False
        if (r1_delta(word) is not None or branch_target(word, walk) is not None
                or not falls_through(word)):
            return True
        walk += 4
    return True


def slot_flow(function, words, successors, incoming, opd_entries=()):
    """Forward dataflow of the change of r1 in the function at `function`, over its instructions
    `words` (function_graph) with the direct `successors` of each instruction.
    Returns the offsets before each instruction (None when no modeled path reaches it) and the
    offsets of an instruction that no path reaches: {0} when an indirect branch of the function
    runs at the entry value of r1, else SLOT_TOP. Returns (None, None) when the iteration does
    not end.

    Model. The paths are the direct branches inside the function and the fallthroughs. An
    indirect branch that is not an unconditional return (`bctr`, or a conditional `bclr`) that
    runs with a frame (r1 not at its entry value) lands inside the function. Its targets have
    r1 at that offset, so they are the instructions that a path from an entry reaches after a
    write of r1: the offsets of those branches reach each of them. An indirect branch at the
    entry value of r1 leaves the function (a return or a tail call), or lands at an instruction
    that no path reaches: such an instruction has the offsets {0}. A direct branch of another
    function into the function or an unsized `.opd` entry opens a second entry: its state starts
    at offset 0, because that entry runs with the r1 of its caller. A call changes no offsets."""
    if function not in words:
        return {}, SLOT_TOP
    entries = function_entries(function, words, incoming, opd_entries)
    order, preds, jumps, inner = flow_shape(words, successors, entries)

    def block_start(address):
        """True when `address` is a function entry or a direct branch target."""
        return address in entries or any(predecessor != address - 4 for predecessor in preds[address])

    deltas = {address: alloca_delta(words, address, block_start) for address in order}
    before = dict.fromkeys(order)
    after = {}
    for _ in range(4096):
        changed = False
        hub = zero = None
        for site in jumps:
            offsets = after.get(site)
            if offsets is None:
                continue
            if 0 in offsets or R1_OFFSET_UNKNOWN in offsets:
                zero = slot_meet(zero, SLOT_ENTRY)
            hub = slot_meet(hub, offsets - {0} or None)
        for address in order:
            offsets = SLOT_ENTRY if address in entries else None
            for predecessor in preds[address]:
                offsets = slot_meet(offsets, after.get(predecessor))
            if hub is not None and address in inner:
                offsets = slot_meet(offsets, hub)
            if offsets != before[address]:
                before[address] = offsets
                changed = True
            after[address] = slot_step(deltas[address], offsets)
        if not changed:
            return before, zero if zero is not None else SLOT_TOP
    return None, None


def verify_toc_flow(start_entry, start_init_verified, verified_stubs, direct_edges, in_edges,
                    starts, names, spans, tocs, exec_starts, sce_range,
                    word_at, in_non_exec, owner,
                    fn_end=None, ld_r2_sites=(), opd_toc_loads=(), slot_stores=(),
                    std_r2_sites=(), decoder=None, x_r1_stores=(), exec_ranges=()):
    """Verify complete direct-branch and fallthrough entry flow for _start TOC initialization,
    every accepted linker TOC-switch stub, unsized .opd entries, ABI TOC restores, descriptor
    TOC loads, and all direct branches across executable sections.
    Returns a list of (address, reason) violations."""
    issues = []
    if start_init_verified:
        for offset in (0, 4, 8, 12):
            if in_edges.get(start_entry + offset):
                issues.append((start_entry + offset, "direct branch into _start TOC init"))
        if start_entry not in exec_starts and not in_non_exec(start_entry - 4):
            prev_word = word_at(start_entry - 4)
            if prev_word is not None and falls_through(prev_word):
                issues.append((start_entry, "fallthrough into _start TOC init"))

    for pc, (expected_src, _, _) in verified_stubs.items():
        for offset, label in ((0, "stub addis"), (4, "stub addi"), (8, "stub tail branch")):
            if in_edges.get(pc + offset):
                issues.append((pc + offset, f"direct branch into {label}"))
        glue = pc - 4
        callers = in_edges.get(glue)
        if not callers:
            issues.append((glue, "TOC stub has no direct bl caller"))
        else:
            for src, _, op, lk, next_word in callers:
                if op != 18 or not lk:
                    issues.append((src, "non-bl branch to TOC stub"))
                elif tocs.get(owner(src)) != expected_src:
                    issues.append((src, "TOC stub caller TOC mismatch"))
                elif next_word != LD_R2_SAVE:
                    issues.append((src, "TOC stub bl missing ld r2, 0x28(r1)"))
        if glue not in exec_starts and not in_non_exec(glue - 4):
            prev_word = word_at(glue - 4)
            if prev_word is not None and falls_through(prev_word):
                prev_own = owner(glue - 4)
                call_word = word_at(glue - 8)
                ok_noreturn = False
                if (not in_edges.get(glue - 4)
                        and prev_word in (LD_R2_SAVE, NOP_WORD)
                        and prev_own is not None and spans.get(prev_own) == glue
                        and call_word is not None
                        and (call_word >> 26) == 18 and (call_word & 1)):
                    callee = branch_target(call_word, glue - 8)
                    if (callee + 4) in verified_stubs:
                        callee = verified_stubs[callee + 4][2]
                    if names.get(callee) in NORETURN_UNWIND:
                        ok_noreturn = True
                if not ok_noreturn:
                    issues.append((glue, "fallthrough into TOC stub"))

    sce_start, sce_end = sce_range
    for src, tgt, op, lk, next_word in direct_edges:
        if (src - 8) in verified_stubs:
            continue
        if (tgt + 4) in verified_stubs and op == 18 and lk:
            continue
        if sce_start <= tgt < sce_end:
            if op != 18 or not lk or next_word != LD_R2_SAVE:
                issues.append((src, "non-ABI branch to .sceStub.text"))
            continue
        if tocs.get(owner(src)) != tocs.get(owner(tgt)):
            issues.append((src, "cross-TOC direct branch outside stub"))

    for i in range(len(starts) - 1):
        fn, nxt = starts[i], starts[i + 1]
        # A fallthrough into `nxt` passes the word before it. That word lies in the sized span
        # of `fn` or in the gap after that span. The span end does not bound the check.
        if tocs.get(fn) == tocs.get(nxt) or in_non_exec(nxt - 4):
            continue
        last_word = word_at(nxt - 4)
        if last_word is not None and falls_through(last_word):
            issues.append((nxt - 4, "cross-TOC function fallthrough"))

    # Section fallthrough: the last word of any SHF_EXECINSTR section whose following bytes do
    # not lie in a SHF_EXECINSTR section must not fall through.
    exec_set = [(s, e) for s, e in exec_ranges if e > s]
    for sec_start, sec_end in sorted(exec_set):
        if any(s <= sec_end < e for s, e in exec_set):
            continue
        last_addr = sec_end - 4
        if last_addr < sec_start or in_non_exec(last_addr):
            continue
        last_word = word_at(last_addr)
        if last_word is not None and falls_through(last_word):
            issues.append((last_addr, "fallthrough past end of executable section"))

    # G2: no .opd entry may lie inside .sceStub.text or inside the TOC init of _start, and
    # every .opd entry outside the sized function symbols must lie inside an executable
    # function region whose owner holds the same TOC (and is seeded as a function entry for the
    # save-slot dataflows).
    start_set = set(starts)
    # The three instructions after the entry of _start set the TOC. A descriptor that points
    # into them opens the TOC init to an indirect call.
    start_init = {start_entry + offset for offset in (4, 8, 12)}
    opd_by_owner = defaultdict(list)
    for entry, toc in sorted(tocs.items()):
        if sce_start <= entry < sce_end:
            issues.append((entry, ".opd entry inside .sceStub.text"))
            continue
        if entry in start_set:
            continue
        if entry in start_init:
            issues.append((entry, ".opd entry inside _start TOC init"))
            continue
        own = owner(entry)
        if (entry & 3) or in_non_exec(entry) or word_at(entry) is None or own is None:
            issues.append((entry, "unsized .opd entry outside executable function region"))
        elif fn_end is not None and entry >= fn_end(own):
            issues.append((entry, "unsized .opd entry past owner function extent"))
        elif tocs.get(own) != toc:
            issues.append((entry, "unsized .opd entry TOC disagrees with owner region"))
        else:
            opd_by_owner[own].append(entry)

    # Every `ld r2, 0x28(r1)` must follow `bctrl`, `bl <verified stub>`, or `bl <.sceStub.text>`
    # with no direct branch landing on it, and its function must not clobber [r1+0x28, r1+0x30).
    ld_owners = set()
    for addr in ld_r2_sites:
        own = owner(addr)
        if own is not None:
            ld_owners.add(own)
        if in_edges.get(addr):
            issues.append((addr, "direct branch into ld r2, 0x28(r1)"))
        if addr in exec_starts or in_non_exec(addr - 4):
            issues.append((addr, "ld r2, 0x28(r1) not after TOC call or bctrl"))
            continue
        prev = word_at(addr - 4)
        if prev == BCTRL:
            continue
        ok_bl = False
        if prev is not None and (prev >> 26) == 18 and (prev & 1):
            tgt = branch_target(prev, addr - 4)
            if (tgt + 4) in verified_stubs or sce_start <= tgt < sce_end:
                ok_bl = True
        if not ok_bl:
            issues.append((addr, "ld r2, 0x28(r1) not after TOC call or bctrl"))
    for addr in slot_stores:
        if owner(addr) in ld_owners:
            issues.append((addr, "non-r2 store to TOC save slot in function with ld r2, 0x28(r1)"))

    # The save-slot rules. The word at 0x28(r1) is the TOC save slot of the frame of the
    # function that makes a call: the glues of the TOC stubs store r2 there, and a function
    # stores the TOC of its entry there before a call through a descriptor and loads it after.
    # R1: each restore loads the TOC of the function entry. After `bl` to a glue of a verified
    #     stub or to a `.sceStub.text` stub, the glue stored r2 there, and r2 is the TOC of the
    #     entry at the call: a descriptor TOC load changes r2 only inside its window to its own
    #     restore (the rule below). After `bctrl`, restore_flow proves that each path to the
    #     call passes the store of the function.
    #     Limit: an indirect branch that lands inside the block of a store and its restore is
    #     not modeled.
    # R2: each store through r1 into [r1+0x28, r1+0x30) lies in a frame of the function: r1
    #     changed since the entry on every path. The glues of the verified stubs are exempt.
    # R3: each `bl` to a TOC-switch glue runs with a frame: r1 changed since the entry on every
    #     path, so the glue stores into the frame of the caller and not into the frame above.
    # A store or a call that no path reaches is dead code when no indirect branch of the
    # function has a state.
    glue_stds = frozenset(pc - 4 for pc in verified_stubs)

    def is_switching(target):
        return (target + 4) in verified_stubs or sce_start <= target < sce_end

    incoming = defaultdict(list)
    for edge in direct_edges:
        incoming[owner(edge[1])].append(edge)
    graphs, flows, restores, consts, shapes = {}, {}, {}, {}, {}

    def graph(function):
        """The instructions and the successors of `function` (function_graph)."""
        if function not in graphs:
            graphs[function] = function_graph(function, fn_end(function), word_at, in_non_exec)
        return graphs[function]

    def fn_shape(function):
        if function not in shapes:
            words, successors = graph(function)
            entries = function_entries(function, words, incoming.get(function, ()),
                                       opd_by_owner.get(function, ()))
            _, preds, _, _ = flow_shape(words, successors, entries)
            block_start = lambda a, _p=preds, _e=entries: a in _e or any(p != a - 4 for p in _p[a])
            shapes[function] = (words, successors, entries, block_start)
        return shapes[function]

    def slot_state(function, address):
        """The offsets of r1 before `address` of `function`. SLOT_TOP when the scan has no
        function extent for the dataflow."""
        if fn_end is None:
            return SLOT_TOP
        if function not in flows:
            flows[function] = slot_flow(function, *graph(function), incoming.get(function, ()),
                                        opd_by_owner.get(function, ()))
        before, fallback = flows[function]
        if before is None:
            return SLOT_BOTTOM
        offsets = before.get(address)
        return fallback if offsets is None else offsets

    def in_function(addr):
        """(in a function that the rules cover, that function)."""
        own = owner(addr)
        return (fn_end is not None and own is not None and not sce_start <= addr < sce_end
                and addr < fn_end(own)), own

    # X-form stores through r1: prove non-overlap with [r1+0x28, r1+0x30) for any site in a
    # function with `ld r2, 0x28(r1)` or outside a frame; unproven sites count as slot stores.
    x_slot_stores = []
    x_slot_by_owner = defaultdict(list)

    def x_store_safe(function, addr, word):
        _, _, ra, rb = fields(word)
        xo = (word >> 1) & 0x3FF
        info = X_STORE_INFO.get(xo)
        if info is None:
            return False
        w_bytes, align = info
        if ra == 0 and rb == 1:
            return w_bytes <= 0x28
        if ra == 1 and rb == 1:
            return False
        words, successors, entries, block_start = fn_shape(function)
        if addr not in words:
            return False
        idx_reg = rb if ra == 1 else ra
        if xo == 181 and ra == 1:
            delta = alloca_delta(words, addr, block_start)
            if delta is R1_OFFSET_ALLOCA or (type(delta) is int and delta + w_bytes <= 0x28):
                return True
        val = value_at(idx_reg, words, addr, block_start)
        if val[0] is not None:
            v = sign64(val[0])
            if v + w_bytes <= 0x28 or v - align >= 0x30:
                return True
        elif align == 0 and w_bytes <= 8 and (val[1] & 0xF) == 0xF:
            return True
        key = (function, idx_reg)
        if key not in consts:
            consts[key] = reaching_constants(words, successors, entries, idx_reg, block_start)
        before = consts[key]
        if before is None:
            return False
        cset = before.get(addr)
        if cset is None:
            return True
        if cset is True:
            return False
        return all(sign64(v) + w_bytes <= 0x28 or sign64(v) - align >= 0x30 for v in cset)

    for addr in x_r1_stores:
        ok, own = in_function(addr)
        if not ok:
            if not (sce_start <= addr < sce_end):
                issues.append((addr, "X-form store through r1 outside function extent"))
            continue
        if own not in ld_owners and framed(slot_state(own, addr)):
            continue
        word = word_at(addr)
        if word is None or not x_store_safe(own, addr, word):
            x_slot_stores.append(addr)
            x_slot_by_owner[own].append(addr)
            if own in ld_owners:
                issues.append((addr, "non-r2 store to TOC save slot in function with ld r2, 0x28(r1)"))

    def restore_state(function):
        """The TOC save slot state before each instruction of `function` (restore_flow), or
        False when the iteration does not end."""
        if function not in restores:
            states = restore_flow(function, *graph(function), incoming.get(function, ()),
                                  in_edges, decoder, opd_by_owner.get(function, ()),
                                  x_slot_by_owner.get(function, ()))
            restores[function] = states if states is not None else False
        return restores[function]

    # R1: each path to the `bctrl` before a restore passes the store of the TOC of the entry,
    # and the restore after `bl` to a `.sceStub.text` stub has the store inside the stub.
    for addr in ld_r2_sites:
        ok, own = in_function(addr)
        if not ok:
            continue
        prev = word_at(addr - 4)
        if prev == BCTRL:
            states = restore_state(own)
            state = None if states is False else states.get(addr - 4)
            if states is False or state and not all(stored for stored, _ in state):
                issues.append((addr, "ld r2, 0x28(r1) without the entry TOC in the save slot"))
        elif prev is not None and (prev >> 26) == 18 and prev & 1:
            target = branch_target(prev, addr - 4)
            if (sce_start <= target < sce_end and (target + 4) not in verified_stubs
                    and sce_stub_issue(target, word_at, in_non_exec)):
                issues.append((addr, "ld r2, 0x28(r1) without the entry TOC in the save slot"))
    # R2 and R3: every path to a store into the slot, or to a call that lets a glue store into
    # it, runs inside a frame of the function (r1 strictly below entry so the store ends at or
    # below entry + 0x28).
    for addr in sorted(set(std_r2_sites) | set(slot_stores) | set(x_slot_stores)):
        ok, own = in_function(addr)
        if ok and addr not in glue_stds:
            hi = slot_store_end(word_at(addr)) or 0x30
            if not framed(slot_state(own, addr), hi):
                issues.append((addr, "store to TOC save slot outside the function frame"))
    for src, tgt, op, lk, next_word in direct_edges:
        if op == 18 and lk and is_switching(tgt):
            ok, own = in_function(src)
            if ok and not framed(slot_state(own, src)):
                issues.append((src, "call to TOC stub outside the function frame"))

    # Every `lwz r2, 4(rX)` descriptor TOC load must reach `bctrl; ld r2, 0x28(r1)` (directly or
    # via one unconditional `b` in the same function), or `bctr` inside `.sceStub.text`, with no
    # branch or `r2` use in between.
    for addr in opd_toc_loads:
        own = owner(addr)
        if own is None or (fn_end is not None and addr >= fn_end(own)):
            issues.append((addr, "lwz r2, 4(rX) outside function extent"))
            continue
        limit = fn_end(own) if fn_end is not None else None
        ok_load = False
        for step in range(1, 33):
            cur = addr + 4 * step
            if in_non_exec(cur) or owner(cur) != own or (limit is not None and cur >= limit):
                break
            w = word_at(cur)
            if w is None:
                break
            if w == BCTRL:
                nxt = cur + 4
                if (not in_non_exec(nxt) and owner(nxt) == own
                        and (limit is None or nxt < limit) and word_at(nxt) == LD_R2_SAVE):
                    ok_load = True
                break
            if w == BCTR and sce_start <= addr < sce_end:
                ok_load = True
                break
            if (w >> 26) == 18 and not (w & 1):
                tgt = branch_target(w, cur)
                if (tgt is not None and owner(tgt) == own and owner(tgt + 4) == own
                        and (limit is None or tgt + 4 < limit)
                        and not in_non_exec(tgt) and not in_non_exec(tgt + 4)
                        and word_at(tgt) == BCTRL and word_at(tgt + 4) == LD_R2_SAVE):
                    ok_load = True
                break
            if branch_target(w, cur) is not None or not falls_through(w) or touches_r2(w):
                break
        if not ok_load:
            issues.append((addr, "lwz r2, 4(rX) does not reach bctrl; ld r2, 0x28(r1)"))
    return issues


# Stated limit of the save-slot rules R2 and R3 (docs/OPERATIONS.md). A function with a
# dynamic stack allocation whose size the straight-line block does not give keeps the unknown
# offset of r1: `stdux rS, r1, rX` with a 64-bit size (a function argument or the result of a
# call), or the copy of the saved frame pointer back into r1 (`mr r1, r26`). Owner function:
# the stores into the slot and the calls to a TOC switch of the debug ELF. check_sites fails
# when the issues of an ELF and this table differ.
DYNAMIC_STACK_LIMIT = {
    0x3BCA84: (0x3BCC80, 0x3BCD14, 0x3BCD44),  # evo::EvoLabelTag::DrawText
    0xB52150: (0xB52208, 0xB52224, 0xB52264),  # SendDListRequest_
    0xB52718: (0xB5283C, 0xB52854, 0xB528AC, 0xB52904, 0xB52930, 0xB52964, 0xB5298C,
               0xB529E4, 0xB52A38, 0xB52B98, 0xB52C38),  # UpdateDList_
    0xB54858: (0xB54928, 0xB54944),  # sendException
    0xB54998: (0xB54A54, 0xB54A70),  # sendResult
    0xB5A948: (0xB5AA14, 0xB5AA44, 0xB5AABC),  # FlushField_
}
FRAME_ISSUES = frozenset({"store to TOC save slot outside the function frame",
                          "call to TOC stub outside the function frame"})


def dynamic_stack_limit(unknown, owner):
    """Split the issues of the TOC flow (`unknown`, (address, reason)) into the issues outside
    DYNAMIC_STACK_LIMIT and the listed sites with a frame reason. Fails when a listed site of
    `unknown` has another reason, or when the ELF has no issue at a listed site."""
    limited = []
    for address, reason in unknown:
        function = owner(address)
        if reason in FRAME_ISSUES and address in DYNAMIC_STACK_LIMIT.get(function, ()):
            limited.append((address, reason))
    listed = {address for sites in DYNAMIC_STACK_LIMIT.values() for address in sites}
    stale = sorted(f"0x{address:06X}" for address in listed - {address for address, _ in limited})
    assert not stale, f"DYNAMIC_STACK_LIMIT sites without a frame issue: {stale[:8]}"
    return [issue for issue in unknown if issue not in limited], limited


def check_sites(path):
    """Decode the twelve sites and prove the readers of the words. Returns the ticker words."""
    import capstone

    decode = capstone.Cs(capstone.CS_ARCH_PPC, capstone.CS_MODE_64 | capstone.CS_MODE_BIG_ENDIAN)
    decode.detail = True
    elf = Elf(path)
    tocs = dict(elf.descriptors())
    assert set(tocs.values()) == {TOC, OTHER_TOC}, "the descriptors hold other TOC values"
    starts, names = elf.functions()
    spans = elf.function_spans()
    opd_sec = elf.section(".opd")
    e_entry = elf.entry_point()
    assert (opd_sec[3] <= e_entry and e_entry + 8 <= opd_sec[3] + opd_sec[5]
            and (e_entry - opd_sec[3]) % 8 == 0), f"e_entry 0x{e_entry:06X} lies outside .opd"
    start_entry = elf.word(e_entry)
    start_toc = elf.word(e_entry + 4)
    assert start_toc in (TOC, OTHER_TOC) and tocs.get(start_entry) == start_toc, (
        f"e_entry descriptor (0x{start_entry:06X}, 0x{start_toc:06X}) disagrees with .opd")
    assert names.get(start_entry) == "._start", (
        f"e_entry 0x{start_entry:06X} symbol is {names.get(start_entry)!r}, not '._start'")
    max_span_end = []
    running_end = 0
    for start in starts:
        running_end = max(running_end, spans.get(start, start))
        max_span_end.append(running_end)
    start_set = set(starts)

    def owner(address):
        return starts[bisect.bisect_right(starts, address) - 1] if starts[0] <= address else None

    def in_function_span(address):
        index = bisect.bisect_right(starts, address) - 1
        return index >= 0 and address < max_span_end[index]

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
    # The sections without SHF_EXECINSTR that share a PF_X PT_LOAD (.eh_frame,
    # .gcc_except_table, .rodata.*) hold data, not instructions; step 2a states what the
    # scan proves about them. Unsectioned bytes inside PF_X PT_LOAD remain in scope.
    non_exec_sections = [
        (header[3], header[3] + header[5], elf.name(header))
        for header in elf.headers
        if header[5] > 0 and header[3] > 0 and not (header[2] & 0x4) and elf.executable(header[3])
    ]

    def in_non_exec_section(va):
        return any(start <= va < end for start, end, _ in non_exec_sections)

    toc_delta = OTHER_TOC - TOC  # +0xFA68 between the two .opd TOC values
    hi_pos = ((toc_delta + 0x8000) >> 16) & 0xFFFF
    lo_pos = (toc_delta - (sign16(hi_pos) << 16)) & 0xFFFF
    hi_neg = ((-toc_delta + 0x8000) >> 16) & 0xFFFF
    lo_neg = (-toc_delta - (sign16(hi_neg) << 16)) & 0xFFFF
    stub_hi_pos = (15 << 26) | (2 << 21) | (2 << 16) | hi_pos  # addis r2, r2, +1
    stub_lo_pos = (14 << 26) | (2 << 21) | (2 << 16) | lo_pos  # addi  r2, r2, -0x598
    stub_hi_neg = (15 << 26) | (2 << 21) | (2 << 16) | hi_neg  # addis r2, r2, -1
    stub_lo_neg = (14 << 26) | (2 << 21) | (2 << 16) | lo_neg  # addi  r2, r2, +0x598

    exec_ends = [header[3] + header[5] for header in elf.headers if header[2] & 0x4 and header[3]]
    exec_ends += [segment[3] + segment[5] for segment in elf.loads if segment[1] & 1]

    def function_end(function):
        """The start of the next function symbol, or the end of the executable section or the
        segment of the function: the last function does not run into the data that follows."""
        following = bisect.bisect_right(starts, function)
        end = min(end for end in exec_ends if function < end)
        return min(starts[following], end) if following < len(starts) else end

    hits, unknown, targets, roots = [], [], set(), defaultdict(set)
    direct_edges, in_edges = [], defaultdict(list)
    verified_stubs, start_init_verified = {}, False
    ld_r2_sites, opd_toc_loads, slot_stores, std_r2_sites, x_r1_stores = [], [], [], [], []
    for segment in elf.loads:
        if not segment[1] & 1:  # PF_X
            continue
        seg_vaddr, seg_filesz = segment[3], segment[5]
        seg_words = elf.words_range(seg_vaddr, seg_filesz)
        seg_n = len(seg_words)
        verified_start_init = set()
        for index, word in enumerate(seg_words):
            address = seg_vaddr + 4 * index
            if in_non_exec_section(address):
                continue
            opcode, rt, ra, rb = fields(word)
            field = word & 0xFFFF
            target = branch_target(word, address)
            if target is not None:
                targets.add(target)
                next_word = (seg_words[index + 1]
                             if index + 1 < seg_n and not in_non_exec_section(address + 4) else None)
                edge = (address, target, opcode, word & 1, next_word)
                direct_edges.append(edge)
                in_edges[target].append(edge)
            if word == STD_R2_SAVE:
                std_r2_sites.append(address)
            elif is_non_r2_slot_store(word):
                slot_stores.append(address)
            elif opcode == 31 and ((word >> 1) & 0x3FF) in X_STORE_INFO and (ra == 1 or rb == 1):
                x_r1_stores.append(address)
            if index in verified_start_init:
                continue
            # Verify _start's 4-instruction initial descriptor TOC load strictly at e_entry's
            # ._start function, loading e_entry's own descriptor TOC (matching tocs[start_entry]).
            if address == start_entry and word == LI_R2_0 and index + 3 < seg_n:
                w1, w2, w3 = seg_words[index + 1], seg_words[index + 2], seg_words[index + 3]
                if ((w1 >> 16) == ((25 << 10) | (2 << 5) | 2)
                        and (w2 >> 16) == ((24 << 10) | (2 << 5) | 2)
                        and w3 == LWZ_R2_4_R2):
                    desc_addr = ((w1 & 0xFFFF) << 16) | (w2 & 0xFFFF)
                    if desc_addr == e_entry and elf.word(desc_addr + 4) == start_toc:
                        verified_start_init.update((index + 1, index + 2, index + 3))
                        start_init_verified = True
                        continue
            # Check linker TOC-switch stubs: `std r2, 0x28(r1); addis; addi; b dst` outside every
            # function span and .opd entry, with dst holding the destination TOC. Entry paths and
            # caller TOCs are verified after the full direct-branch graph is collected.
            if word in (stub_hi_pos, stub_hi_neg):
                expected_lo = stub_lo_pos if word == stub_hi_pos else stub_lo_neg
                expected_src = TOC if word == stub_hi_pos else OTHER_TOC
                expected_dst = OTHER_TOC if word == stub_hi_pos else TOC
                dst = (branch_target(seg_words[index + 2], address + 8)
                       if index + 2 < seg_n and (seg_words[index + 2] >> 26) == 18
                       and not (seg_words[index + 2] & 1) else None)
                stub_slots = (address - 4, address, address + 4, address + 8)
                if (index > 0 and seg_words[index - 1] == STD_R2_SAVE
                        and index + 2 < seg_n and seg_words[index + 1] == expected_lo
                        and dst is not None and tocs.get(dst) == expected_dst
                        and not any(in_non_exec_section(slot) or slot in tocs
                                    or slot in start_set or in_function_span(slot)
                                    for slot in stub_slots)):
                    verified_stubs[address] = (expected_src, expected_dst, dst)
                    continue
                unknown.append((address, "unmatched addis r2"))
                continue
            if word in (stub_lo_pos, stub_lo_neg):
                if (address - 4) in verified_stubs:
                    continue
                unknown.append((address, "unmatched addi r2"))
                continue
            # Check roots from r2: non-r2 destinations go to CFG tracking; any other arithmetic
            # write to r2 (even from another register) is rejected.
            root = root_offset(word)
            if root is not None:
                if root[0] == 2:
                    unknown.append((address, "unrecognized r2 arithmetic"))
                else:
                    fn = owner(address)
                    if fn is None or address >= function_end(fn):
                        unknown.append((address, "root outside function extent"))
                    else:
                        roots[fn].add(root)
                continue
            if opcode in (12, 13, 14, 15) and rt == 2:
                unknown.append((address, f"{D_FORM[opcode]} into r2"))
                continue
            if copy_source(word) is not None and ra == 2:
                unknown.append((address, "mr into r2"))
                continue
            if opcode in D_FORM and opcode > 15:
                if ra == 2:
                    if opcode in UPDATE_D:
                        unknown.append((address, f"update form {D_FORM[opcode]} on r2"))
                    elif opcode in D_GPR_LOADS and (rt == 2 or (opcode == 46 and rt <= 2)):
                        unknown.append((address, f"{D_FORM[opcode]} into r2"))
                    else:
                        fn = owner(address)
                        if fn is None or address >= function_end(fn):
                            unknown.append((address, "direct r2 access outside function extent"))
                        else:
                            displacement = sign16(field)
                            width = d_width(opcode, rt)
                            hits.append((address, D_FORM[opcode], displacement, width))
                elif opcode in D_GPR_LOADS and (rt == 2 or (opcode == 46 and rt <= 2)):
                    if is_abi_opd_toc_load(word):
                        opd_toc_loads.append(address)
                    else:
                        unknown.append((address, f"{D_FORM[opcode]} into r2"))
            elif opcode in DS_FORM:
                mnemonic, displacement, width = decode_ds(word)
                if ra == 2:
                    if not width:
                        unknown.append((address, "reserved DS form"))
                    elif word & 3 == 1:
                        unknown.append((address, f"update form {mnemonic} on r2"))
                    elif opcode == 58 and rt == 2:
                        unknown.append((address, f"{mnemonic} into r2"))
                    else:
                        fn = owner(address)
                        if fn is None or address >= function_end(fn):
                            unknown.append((address, "direct r2 access outside function extent"))
                        else:
                            hits.append((address, mnemonic, displacement, width))
                elif opcode == 58 and rt == 2:
                    fn_name = names.get(owner(address), "")
                    is_unwind_or_longjmp = (word & 3 == 0 and (
                        fn_name == ".longjmp" or fn_name.startswith("._Unwind_")))
                    if not width:
                        unknown.append((address, "reserved DS form"))
                    elif word == LD_R2_SAVE:
                        ld_r2_sites.append(address)
                    elif not is_unwind_or_longjmp:
                        unknown.append((address, f"{mnemonic} into r2"))
            elif opcode in PSQ and ra == 2:
                unknown.append((address, "paired single"))
            elif opcode in OTHER_ARITHMETIC and word != NOP_WORD:
                sources, _ = other_arith_io(word)
                if 2 in sources or other_arith_write(word) == 2:
                    unknown.append((address, OTHER_ARITHMETIC[opcode]))
            elif opcode == 31:
                xo = (word >> 1) & 0x3FF
                if xo == 597:
                    if ra == 2 or 2 in string_regs(rt, rb):
                        unknown.append((address, "lswi on r2"))
                elif xo == 533:
                    unknown.append((address, "lswx"))
                elif xo == 725:
                    if ra == 2 or 2 in string_regs(rt, rb):
                        unknown.append((address, "stswi on r2"))
                elif xo == 661:
                    unknown.append((address, "stswx"))
                elif 2 in (rt, ra, rb):
                    mnemonic, gprs = decode_operands(decode, word, address)
                    if mnemonic is None:
                        unknown.append((address, "undecoded opcode-31"))
                    elif mnemonic.rstrip(".") not in SAFE_31 and 2 in gprs:
                        unknown.append((address, mnemonic))
    toc_stubs = len(verified_stubs)
    exec_ranges = [(header[3], header[3] + header[5])
                   for header in elf.headers if header[5] > 0 and (header[2] & 0x4) and header[3]]
    exec_starts = {start for start, _ in exec_ranges}
    sce_sec = elf.section(".sceStub.text")
    sce_range = (sce_sec[3], sce_sec[3] + sce_sec[5])

    def safe_word(addr):
        try:
            return elf.word(addr)
        except AssertionError:
            return None

    flow_issues = verify_toc_flow(
        start_entry, start_init_verified, verified_stubs, direct_edges, in_edges,
        starts, names, spans, tocs, exec_starts, sce_range,
        safe_word, in_non_exec_section, owner,
        fn_end=function_end, ld_r2_sites=ld_r2_sites,
        opd_toc_loads=opd_toc_loads, slot_stores=slot_stores, std_r2_sites=std_r2_sites,
        decoder=decode, x_r1_stores=x_r1_stores, exec_ranges=exec_ranges)
    unknown.extend(flow_issues)
    unknown, limited = dynamic_stack_limit(unknown, owner)
    assert not unknown, ("unresolved direct r2 use or TOC switch: "
                         f"{[f'0x{a:06X} {m}' for a, m in unknown[:24]]}")
    if limited:
        print(f"LIMIT: {len(limited)} stores and calls in {len(DYNAMIC_STACK_LIMIT)} functions with a "
              "dynamic stack allocation keep the unknown offset of r1 (DYNAMIC_STACK_LIMIT)")

    # 2a. The sections without SHF_EXECINSTR that lie in an executable segment: no function
    # symbol starts in them and no direct branch ends in them. An indirect branch into them
    # is a limit of the scan.
    inside = sorted(f"0x{start:06X}" for start in starts if in_non_exec_section(start))
    assert not inside, f"function symbols lie in a section without SHF_EXECINSTR: {inside[:8]}"
    landed = sorted(f"0x{target:06X}" for target in targets if in_non_exec_section(target))
    assert not landed, f"direct branches end in a section without SHF_EXECINSTR: {landed[:8]}"
    skipped = sum(end - start for start, end, _ in non_exec_sections)
    print(f"PASS: no function symbol and no direct branch ends in the {len(non_exec_sections)} sections without "
          f"SHF_EXECINSTR of the executable segments ({skipped} bytes: "
          f"{', '.join(name for _, _, name in non_exec_sections)}); an indirect branch into them is a limit")

    # 2b. Track every function that creates a non-r2 TOC-relative address across its full
    # intra-procedural CFG with no distance window.
    def function_words(function):
        return elf.words_range(function, function_end(function) - function)

    # The TOC of a function with an .opd descriptor is its descriptor TOC. A function without
    # one (or an instruction before starts[0]) counts for both .opd TOC values.
    STATS["visits"] = 0

    def readers_of(word, proof=True):
        """Bounded TOC-relative reader scan for `word` across both .opd TOCs. With `proof`,
        fails on any unresolved kept-address use, escape, value-set overflow, or budget hit."""
        readers, issues = [], []
        for base in (TOC, OTHER_TOC):
            displacement = word - base
            for hit in hits:
                function = owner(hit[0])
                if function in tocs and tocs[function] != base:
                    continue
                if reaches(hit, displacement):
                    readers.append(hit[0])
            tracked = 0
            for function in sorted(roots):
                if function in tocs and tocs[function] != base:
                    continue
                tracked += 1
                found, rest = track(decode, function, function_words(function), displacement)
                issues.extend(f"0x{word:06X} from TOC 0x{base:06X}, 0x{address:06X} {name}, "
                              f"function 0x{function:06X}" for address, name in rest)
                readers.extend(found)
            print(f"  0x{word:06X} from TOC 0x{base:06X}: {tracked} of {len(roots)} non-r2 root "
                  f"functions tracked (no distance window)")
        assert not issues or not proof, (
            f"0x{word:06X}: {len(issues)} unresolved TOC-derived uses or escapes: "
            f"{dict(Counter(issue.split(', ')[1].split(' ', 1)[1] for issue in issues))}, {issues[:40]}")
        return sorted(set(readers))

    # 3. Each word has the sites of the table as its only readers found by the bounded scan.
    expected = defaultdict(list)
    for address, _, word, _ in SITES:
        expected[word].append(address)
    assert set(expected) == {site[2] for site in SITES}, "two sites share a word in the table"
    for word, sites in expected.items():
        readers = readers_of(word)
        assert readers == sorted(sites), (
            f"0x{word:06X}: the readers are {[f'0x{a:06X}' for a in readers]}, "
            f"the sites are {[f'0x{a:06X}' for a in sorted(sites)]}")
    print(f"PASS: bounded TOC-relative scan finds only the table sites for the eight words: "
          f"{len(hits)} direct r2 accesses, {toc_stubs} verified linker TOC-switch stubs, "
          f"{len(tocs)} descriptor TOCs, {len(roots)} non-r2 root functions tracked over full "
          f"CFG (max {STATS['visits']} visits), 0 unresolved uses or escapes; "
          f"limits are in docs/OPERATIONS.md")

    # 3b. The vehicle sub-step word GOT 0xE915B8: lies in SHF_WRITE, holds 479.2f, and the
    # bounded TOC-relative scan finds only the lfs at 0x8A36A4 of applyActionPreUpdate.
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
    assert readers_of(SUBSTEP_WORD + 4, proof=False) != [SUBSTEP_SITE], "a wrong word passed"
    print(f"PASS: GOT 0x{SUBSTEP_WORD:06X} lies in SHF_WRITE, holds 0x{SUBSTEP_BITS:08X}, and the bounded "
          f"TOC-relative scan finds only the lfs at 0x{SUBSTEP_SITE:06X} of applyActionPreUpdate")

    # 3c. The vehicle sub-step cap word GOT 0xE915B0 and unit word 0xE915B4: both lie in
    # SHF_WRITE, hold 0x3C88C2E2 (0.01669449f) and 0x3B08C2E2 (0.00208681f), and the bounded
    # TOC-relative scan finds only the lfs at 0x8A34E0 of applyActionPreUpdate for 0xE915B0.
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
          f"(0x{SUBSTEP_UNIT_BITS:08X}) lie in SHF_WRITE; the bounded TOC-relative scan finds only "
          f"lfs at 0x{SUBSTEP_CAP_SITE:06X} of applyActionPreUpdate for 0x{SUBSTEP_CAP_WORD:06X}")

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
    """Verify the CFG tracking pass, direct branch decoder, kills, escapes, and X-form decoding
    on hand-made sequences, including every counterexample from PR #522 reviews."""
    d_form, x_form, or_ = 48 << 26, 31 << 26, (31 << 26) | (444 << 1)
    words = [
        (14 << 26) | (3 << 21) | (2 << 16) | 0x6EF0,          # addi r3, r2, 0x6EF0
        (14 << 26) | (3 << 21) | (3 << 16) | 4,               # addi r3, r3, 4 (now 0x6EF4)
        d_form | (3 << 16) | 0xFFFC,                          # lfs f0, -4(r3): reaches 0x6EF0
        d_form | (1 << 21) | (3 << 16),                       # lfs f1, 0(r3): reaches 0x6EF4
        or_ | (2 << 21) | (4 << 16) | (2 << 11),              # mr r4, r2
        (14 << 26) | (4 << 21) | (4 << 16) | 0x6EF0,          # addi r4, r4, 0x6EF0
        (32 << 26) | (5 << 21) | (4 << 16),                   # lwz r5, 0(r4): reaches 0x6EF0
        x_form | (5 << 21) | (4 << 16) | (6 << 11) | (23 << 1),  # lwzx r5, r4, r6: unresolved
        (14 << 26) | (7 << 21) | (2 << 16) | 0x100,           # addi r7, r2, 0x100: far root
        (14 << 26) | (7 << 21) | (7 << 16) | 0x6DF0,          # addi r7, r7, 0x6DF0: 0x6EF0
        d_form | (2 << 21) | (7 << 16),                       # lfs f2, 0(r7): reaches 0x6EF0
        (14 << 26) | (8 << 21) | (2 << 16) | 0x200,           # addi r8, r2, 0x200: far root
        (14 << 26) | (8 << 21) | (8 << 16) | 0x3000,          # addi r8, r8, 0x3000: 0x3200
        (14 << 26) | (8 << 21) | (8 << 16) | 0x3CF0,          # addi r8, r8, 0x3CF0: 0x6EF0
        d_form | (3 << 21) | (8 << 16),                       # lfs f3, 0(r8): reaches 0x6EF0 too
        (14 << 26) | (3 << 21), (14 << 26) | (4 << 21),       # li r3, 0; li r4, 0
        (14 << 26) | (7 << 21), (14 << 26) | (8 << 21),       # li r7, 0; li r8, 0
    ]
    base = 0x1000
    assert root_offset(words[0]) == (3, 0x6EF0) and root_offset(words[4]) == (4, 0), "root offsets"
    assert root_offset(or_ | (2 << 21) | (4 << 16) | (5 << 11)) is None, "or r4, r2, r5 is not mr"
    hits, unresolved = track(None, base, words, 0x6EF0)
    assert hits == [base + 8, base + 24, base + 40, base + 56], hits
    assert unresolved == [(base + 28, "undecoded")], unresolved
    hits, unresolved = track(None, base, words, 0x6EF4)
    assert hits == [base + 12] and unresolved == [(base + 28, "undecoded")], (hits, unresolved)

    def mr(destination, source, record=False):  # or destination, source, source
        return or_ | (source << 21) | (destination << 16) | (source << 11) | record

    def d_form_word(opcode, rt, ra, value):  # one D-form instruction from its three fields
        return (opcode << 26) | (rt << 21) | (ra << 16) | (value & 0xFFFF)

    def addi(destination, source, value, opcode=14):
        return d_form_word(opcode, destination, source, value)

    def access(opcode, rt, base_reg, value):  # a D-form load or store
        return d_form_word(opcode, rt, base_reg, value)

    def b_rel(offset, lk=False):  # unconditional relative branch (I-form)
        return (18 << 26) | (offset & 0x3FFFFFC) | int(lk)

    def kill(reg):  # li reg, 0
        return addi(reg, 0, 0)

    # 1. A copy of the TOC as the base of an access with a large displacement reaches the word.
    hits, unresolved = track(None, base, [mr(3, 2), access(48, 0, 3, 0x6EF0), kill(3)], 0x6EF0)
    assert hits == [base + 4] and not unresolved, (hits, unresolved)
    # 2. r1 is a valid base register.
    hits, unresolved = track(None, base, [addi(1, 2, 0x6EF0), access(48, 0, 1, 0), kill(1)], 0x6EF0)
    assert hits == [base + 4] and not unresolved, (hits, unresolved)
    # 3. mr. copies too.
    assert root_offset(mr(3, 2, True)) == (3, 0) and copy_source(mr(5, 3, True)) == 3
    hits, unresolved = track(None, base, [mr(3, 2, True), addi(3, 3, 0x6EF0), access(48, 0, 3, 0), kill(3)], 0x6EF0)
    assert hits == [base + 8] and not unresolved, (hits, unresolved)
    # 4. ori reads rS (RT field) and nop (ori r0, r0, 0) is safe even when r0 holds a kept value.
    words4 = [addi(3, 2, 0x6EF0), d_form_word(24, 3, 4, 0), access(48, 0, 4, 0), kill(3)]  # ori r4, r3, 0
    hits, unresolved = track(None, base, words4, 0x6EF0)
    assert not hits and unresolved == [(base + 4, "ori")], (hits, unresolved)
    assert track(None, base, [mr(0, 2), NOP_WORD, kill(0)], 0x6EF0) == ([], [])
    # 5. An update form propagates its effective address to its base (no false hit on itself).
    words5 = [addi(3, 2, 0x6EE8), access(33, 4, 3, 4), access(48, 0, 3, 4), kill(3)]
    hits, unresolved = track(None, base, words5, 0x6EF0)
    assert hits == [base + 8] and not unresolved, (hits, unresolved)
    # 6. A reverse-order branch chain converges through the CFG; a tiny budget or a loop hitting
    # MAX_VALUES fails rather than silently passing.
    chain = [
        access(48, 0, 6, 0), addi(6, 0, 0), b_rel(36),  # 0..2: hit, kill r6, jump to exit (index 11)
        mr(6, 5), b_rel(-16),                           # 3..4 -> 0
        mr(5, 4), b_rel(-12),                           # 5..6 -> 3
        mr(4, 3), b_rel(-12),                           # 7..8 -> 5
        addi(3, 2, 0x6EF0), b_rel(-12),                 # 9..10 -> 7
        kill(3), kill(4), kill(5),                      # 11..13: exit
    ]
    hits, unresolved = track(None, base, chain, 0x6EF0)
    assert hits == [base] and not unresolved, (hits, unresolved)
    global BUDGET
    saved, BUDGET = BUDGET, 4
    try:
        hits, unresolved = track(None, base, chain, 0x6EF0)
    finally:
        BUDGET = saved
    assert not hits and unresolved == [(base, "the pass did not finish in 4 instruction visits")], (hits, unresolved)
    loop = [addi(3, 2, 0x100), addi(3, 3, 4), b_rel(-4)]  # unbounded loop blows past MAX_VALUES
    _, unresolved = track(None, base, loop, 0x6EF0)
    assert unresolved == [(base + 4, f"more than {MAX_VALUES} kept offsets")], unresolved
    # 7. An indexed access through a far root is reported at any distance.
    lwzx = x_form | (5 << 21) | (3 << 16) | (6 << 11) | (23 << 1)
    hits, unresolved = track(None, base, [addi(3, 2, 0x100), lwzx, kill(3)], 0x6EF0)
    assert not hits and unresolved == [(base + 4, "undecoded")], (hits, unresolved)
    # 8. addi with rA = 0 loads an immediate (kills rT); addic reads r0.
    hits, unresolved = track(None, base, [mr(0, 2), addi(4, 0, 5), access(48, 0, 4, 5), kill(0)], 0x6EF0)
    assert not hits and not unresolved, (hits, unresolved)
    hits, unresolved = track(None, base, [mr(0, 2), addi(4, 0, 0x6EF0, 12), access(48, 0, 4, 0), kill(0), kill(4)], 0x6EF0)
    assert hits == [base + 8] and not unresolved, (hits, unresolved)
    # 9. Rotate forms: rlwinm (21), rlwimi (20 reads rS and rA), rlwnm (23 reads rS and rB).
    rotate = (21 << 26) | (3 << 21) | (4 << 16)  # rlwinm r4, r3, 0, 0, 31
    hits, unresolved = track(None, base, [addi(3, 2, 0x6EF0), rotate, access(48, 0, 4, 0), kill(3)], 0x6EF0)
    assert not hits and unresolved == [(base + 4, "rlwinm")], (hits, unresolved)
    rlwimi = (20 << 26) | (4 << 21) | (5 << 16)  # rlwimi r5, r4, ...: reads both r4 and r5
    assert track(None, base, [addi(5, 2, 0x6EF0), rlwimi, kill(5)], 0x6EF0)[1] == [(base + 4, "rlwimi")]
    rlwnm = (23 << 26) | (4 << 21) | (5 << 16) | (3 << 11)  # rlwnm r5, r4, r3: rS and rB
    assert track(None, base, [rlwnm], 0x6EF0)[1] == []
    assert track(None, base, [addi(3, 2, 0x6EF0), rlwnm, kill(3)], 0x6EF0)[1] == [(base + 4, "rlwnm")]
    assert track(None, base, [addi(4, 2, 0x6EF0), rlwnm, kill(4)], 0x6EF0)[1] == [(base + 4, "rlwnm")]
    assert track(None, base, [addi(5, 2, 0x6EF0), rlwnm], 0x6EF0)[1] == []  # rA is destination
    # 10. Reserved DS form rejected; exact kills (GPR load kills, FP load does not).
    reserved = (58 << 26) | (4 << 21) | (3 << 16) | 4 | 3
    hits, unresolved = track(None, base, [addi(3, 2, 0x6EE8), reserved, kill(3)], 0x6EF0)
    assert not hits and unresolved == [(base + 4, "reserved DS form")], (hits, unresolved)
    assert decode_ds(reserved)[2] == 0 and decode_ds((58 << 26) | 2)[0] == "lwa"
    assert track(None, base, [addi(3, 2, 0x6EF0), access(32, 3, 4, 0), lwzx], 0x6EF0) == ([], [])
    assert track(None, base, [addi(3, 2, 0x6EF0), access(48, 3, 4, 0), lwzx, kill(3)], 0x6EF0)[1] == [
        (base + 8, "undecoded")]
    # 11. Escapes: storing a kept address, returning/tail-branching/falling through with one,
    # calling with a volatile/r1/r13 kept register, implicit string stores, sc, or r2 writes
    # each report an unresolved entry.
    assert track(None, base, [addi(3, 2, 0x6EF0), access(36, 3, 1, 0), kill(3)], 0x6EF0)[1] == [
        (base + 4, "store of kept address")]
    blr = (19 << 26) | (20 << 21) | (16 << 1)
    bctr = (19 << 26) | (20 << 21) | (528 << 1)
    assert track(None, base, [addi(31, 2, 0x6EF0), blr], 0x6EF0)[1] == [(base + 4, "return with kept address")]
    assert track(None, base, [addi(31, 2, 0x6EF0), bctr], 0x6EF0)[1] == [(base + 4, "bctr with kept address")]
    assert track(None, base, [addi(31, 2, 0x6EF0), b_rel(0x100)], 0x6EF0)[1] == [
        (base + 4, "tail branch with kept address")]
    assert track(None, base, [addi(3, 2, 0x6EF0), b_rel(0x100, lk=True), kill(3)], 0x6EF0)[1] == [
        (base + 4, "call with volatile kept address")]
    assert track(None, base, [addi(1, 2, 0x6EF0), b_rel(0x100, lk=True), kill(1)], 0x6EF0)[1] == [
        (base + 4, "call with volatile kept address")]
    assert track(None, base, [addi(13, 2, 0x6EF0), b_rel(0x100, lk=True), kill(13)], 0x6EF0)[1] == [
        (base + 4, "call with volatile kept address")]
    assert track(None, base, [addi(31, 2, 0x6EF0), b_rel(0x100, lk=True), kill(31)], 0x6EF0) == ([], [])
    # N1: unmodeled r2 writes (arithmetic/logical from another register) are rejected.
    n1_arith = [addi(3, 2, 4), addi(2, 3, 0x6EEC), kill(3), access(48, 0, 2, 0)]
    assert track(None, base, n1_arith, 0x6EF0)[1] == [(base + 4, "addi into r2")]
    n1_ori = [d_form_word(24, 3, 2, 0x100)]  # ori r2, r3, 0x100
    assert track(None, base, n1_ori, 0x6EF0)[1] == [(base, "ori into r2")]
    # N2: live kept state falling off the end of the function range is reported.
    assert track(None, base, [addi(3, 2, 0x6EF0)], 0x6EF0)[1] == [(base, "fallthrough with kept address")]
    # N3: stswi implicit register range, stswx, and sc (opcode 17) are reported.
    stswi_r3_8 = x_form | (3 << 21) | (1 << 16) | (8 << 11) | (725 << 1)  # stswi r3, r1, 8 (r3, r4)
    assert track(None, base, [addi(4, 2, 0x6EF0), stswi_r3_8, kill(4)], 0x6EF0)[1] == [(base + 4, "stswi")]
    stswx_r3 = x_form | (3 << 21) | (1 << 16) | (5 << 11) | (661 << 1)
    assert track(None, base, [addi(20, 2, 0x6EF0), stswx_r3, kill(20)], 0x6EF0)[1] == [(base + 4, "stswx")]
    sc_word = (17 << 26) | 2
    assert track(None, base, [addi(3, 2, 0x6EF0), sc_word, kill(3)], 0x6EF0)[1] == [
        (base + 4, "sc with kept address")]
    # F1/F2: verify_toc_flow checks _start entry flow, stub interior/caller/restore/fallthrough,
    # and direct cross-TOC branches outside verified stubs.
    tf_starts = [0x10240, 0x20000, 0x30000]
    tf_names = {0x10240: "._start", 0x20000: ".caller", 0x30000: ".callee"}
    tf_spans = {0x10240: 0x10260, 0x20000: 0x20020, 0x30000: 0x30020}
    tf_tocs = {0x10240: TOC, 0x20000: TOC, 0x30000: OTHER_TOC}
    tf_stub = 0x20024  # glue at 0x20020 right after .caller ending in blr
    tf_stubs = {tf_stub: (TOC, OTHER_TOC, 0x30000)}
    tf_words = {0x2001C: 0x4E800020, 0x20020: STD_R2_SAVE}

    def tf_owner(addr):
        idx = bisect.bisect_right(tf_starts, addr) - 1
        return tf_starts[idx] if idx >= 0 else None

    tf_ends = {0x10240: 0x20000, 0x20000: 0x30000, 0x30000: 0x30100}

    def tf_check(edges, words_map=tf_words, start_ok=True, tocs=tf_tocs, non_exec=lambda _: False,
                 fn_end=None, ld_r2_sites=(), opd_toc_loads=(), slot_stores=(),
                 std_r2_sites=()):
        iedges = defaultdict(list)
        for edge in edges:
            iedges[edge[1]].append(edge)
        return verify_toc_flow(
            0x10240, start_ok, tf_stubs, edges, iedges, tf_starts, tf_names, tf_spans, tocs,
            {0x10240}, (0x40000, 0x40100), lambda a: words_map.get(a), non_exec, tf_owner,
            fn_end=fn_end or (lambda fn: tf_ends.get(fn, 0x50000)),
            ld_r2_sites=ld_r2_sites, opd_toc_loads=opd_toc_loads,
            slot_stores=slot_stores, std_r2_sites=std_r2_sites)

    good_bl = (0x20008, 0x20020, 18, 1, LD_R2_SAVE)
    good_tail = (0x2002C, 0x30000, 18, 0, None)
    assert tf_check([good_bl, good_tail]) == []
    # Branch into _start TOC init interior (F1)
    assert tf_check([good_bl, good_tail, (0x20004, 0x10244, 18, 0, None)]) == [
        (0x10244, "direct branch into _start TOC init")]
    # Branch into stub addi / tail (F2)
    assert tf_check([good_bl, good_tail, (0x20004, 0x20028, 18, 0, None)]) == [
        (0x20028, "direct branch into stub addi")]
    assert tf_check([good_bl, good_tail, (0x20004, 0x2002C, 18, 0, None)]) == [
        (0x2002C, "direct branch into stub tail branch")]
    # Non-bl branch, wrong caller TOC, or missing ld r2, 0x28(r1) after bl stub-4
    assert tf_check([(0x20008, 0x20020, 18, 0, LD_R2_SAVE), good_tail]) == [
        (0x20008, "non-bl branch to TOC stub")]
    assert tf_check([(0x30008, 0x20020, 18, 1, LD_R2_SAVE), good_tail]) == [
        (0x30008, "TOC stub caller TOC mismatch")]
    assert tf_check([(0x20008, 0x20020, 18, 1, NOP_WORD), good_tail]) == [
        (0x20008, "TOC stub bl missing ld r2, 0x28(r1)")]
    # Fallthrough into stub glue without noreturn unwind epilogue
    assert tf_check([good_bl, good_tail], words_map={0x2001C: NOP_WORD, 0x20020: STD_R2_SAVE}) == [
        (0x20020, "fallthrough into TOC stub")]
    # Direct cross-TOC branch outside a verified stub
    assert tf_check([good_bl, good_tail, (0x2000C, 0x30000, 18, 0, None)]) == [
        (0x2000C, "cross-TOC direct branch outside stub")]
    # G1: a fallthrough into a function of the other TOC is reported also when the word before
    # it lies in the gap after the sized span of the previous function.
    tf_gap = {**tf_words, 0x2FFFC: NOP_WORD}
    assert tf_check([good_bl, good_tail], words_map=tf_gap) == [
        (0x2FFFC, "cross-TOC function fallthrough")]
    assert tf_check([good_bl, good_tail], words_map={**tf_words, 0x2FFFC: 0x4E800020}) == []
    assert tf_check([good_bl, good_tail], words_map=tf_gap,
                    non_exec=lambda a: a == 0x2FFFC) == []
    assert tf_check([good_bl, good_tail], words_map=tf_gap,
                    tocs={0x10240: TOC, 0x20000: TOC, 0x30000: TOC}) == []
    # G2: unsized .opd entries must lie inside an executable owner region with the same TOC.
    assert tf_check([good_bl, good_tail],
                    words_map={**tf_words, 0x20040: NOP_WORD},
                    tocs={**tf_tocs, 0x20040: OTHER_TOC}) == [
        (0x20040, "unsized .opd entry TOC disagrees with owner region")]
    assert tf_check([good_bl, good_tail],
                    words_map={**tf_words, 0x20040: NOP_WORD},
                    tocs={**tf_tocs, 0x20040: TOC}) == []
    assert tf_check([good_bl, good_tail],
                    words_map={**tf_words, 0x30100: NOP_WORD},
                    tocs={**tf_tocs, 0x30100: OTHER_TOC}) == [
        (0x30100, "unsized .opd entry past owner function extent")]
    assert tf_check([good_bl, good_tail],
                    words_map={**tf_words, 0x20040: NOP_WORD},
                    tocs={**tf_tocs, 0x20040: TOC},
                    non_exec=lambda a: a == 0x20040) == [
        (0x20040, "unsized .opd entry outside executable function region")]
    # ABI TOC restore (ld r2, 0x28(r1)) and save-slot store checks.
    bl_to_stub = (18 << 26) | ((0x20020 - 0x20008) & 0x3FFFFFC) | 1
    assert tf_check([good_bl, good_tail],
                    words_map={**tf_words, 0x20008: bl_to_stub, 0x2000C: LD_R2_SAVE},
                    ld_r2_sites=[0x2000C]) == []
    assert tf_check([good_bl, good_tail, (0x20004, 0x2000C, 18, 0, None)],
                    words_map={**tf_words, 0x20008: bl_to_stub, 0x2000C: LD_R2_SAVE},
                    ld_r2_sites=[0x2000C]) == [
        (0x2000C, "direct branch into ld r2, 0x28(r1)")]
    assert tf_check([good_bl, good_tail],
                    words_map={**tf_words, 0x20008: NOP_WORD, 0x2000C: LD_R2_SAVE},
                    ld_r2_sites=[0x2000C]) == [
        (0x2000C, "ld r2, 0x28(r1) not after TOC call or bctrl")]
    # The save-slot rules R1 to R3 on straight-line code: a frame (stdu), the save of the entry
    # TOC, the call, the restore.
    stdu_40 = (62 << 26) | (1 << 21) | (1 << 16) | 0xFFC0 | 1  # stdu r1, -0x40(r1)
    addi_r1 = (14 << 26) | (1 << 21) | (1 << 16) | 0xFFE0  # addi r1, r1, -0x20
    lwz_r2_r10 = (32 << 26) | (2 << 21) | (10 << 16) | 4  # lwz r2, 4(r10): descriptor TOC
    # The stub of the harness needs a `bl` caller: each case keeps the call at 0x20040.
    bl_at = lambda at: (18 << 26) | (((0x20020 - at) & 0x3FFFFFC)) | 1  # bl 0x20020
    stub_call = {0x20040: stdu_40, 0x20044: STD_R2_SAVE, 0x20048: bl_at(0x20048), 0x2004C: LD_R2_SAVE}
    frame = {**stub_call, 0x20000: stdu_40, 0x20004: STD_R2_SAVE, 0x20008: BCTRL,
             0x2000C: LD_R2_SAVE}
    stub_edge = (0x20048, 0x20020, 18, 1, LD_R2_SAVE)
    frame_issue = (0x2000C, "ld r2, 0x28(r1) without the entry TOC in the save slot")
    assert tf_check([stub_edge, good_tail], words_map=frame, ld_r2_sites=[0x2000C]) == []
    # R1: a frame and a restore, but no save of the TOC
    assert tf_check([stub_edge, good_tail], words_map={**frame, 0x20004: NOP_WORD},
                    ld_r2_sites=[0x2000C]) == [frame_issue]
    # R1: the save is on one path only (a conditional branch skips it to the call)
    bc_skip = (16 << 26) | (4 << 21) | (2 << 2)  # bt: branch or fallthrough, to 0x2000C
    assert tf_check([stub_edge, good_tail],
                    words_map={**frame, 0x20004: bc_skip, 0x20008: STD_R2_SAVE, 0x2000C: BCTRL,
                               0x20010: LD_R2_SAVE},
                    ld_r2_sites=[0x20010]) == [
        (0x20010, "ld r2, 0x28(r1) without the entry TOC in the save slot")]
    # R1: r1 changes after the save, so the restore reads another word
    assert tf_check([stub_edge, good_tail],
                    words_map={**frame, 0x20008: addi_r1, 0x2000C: BCTRL, 0x20010: LD_R2_SAVE},
                    ld_r2_sites=[0x20010]) == [
        (0x20010, "ld r2, 0x28(r1) without the entry TOC in the save slot")]
    # R1: the save stores a switched TOC (a descriptor load came first)
    assert tf_check([stub_edge, good_tail],
                    words_map={**frame, 0x20000: stdu_40, 0x20004: lwz_r2_r10,
                               0x20008: STD_R2_SAVE, 0x2000C: BCTRL, 0x20010: LD_R2_SAVE},
                    ld_r2_sites=[0x20010]) == [
        (0x20010, "ld r2, 0x28(r1) without the entry TOC in the save slot")]
    # R1: a restore makes r2 the entry TOC again, so a second descriptor call is safe
    twice = {**stub_call, 0x20000: stdu_40, 0x20004: STD_R2_SAVE, 0x20008: BCTRL,
             0x2000C: LD_R2_SAVE, 0x20010: lwz_r2_r10, 0x20014: BCTRL, 0x20018: LD_R2_SAVE,
             0x2001C: 0x4E800020}
    assert tf_check([stub_edge, good_tail], words_map=twice,
                    ld_r2_sites=[0x2000C, 0x20018]) == []
    # R1 on paths: the store lies before a conditional branch, and each path to the call
    # passed it
    to_14 = (16 << 26) | (4 << 21) | (2 << 16) | 0x0C  # bt 0x20008 -> 0x20014
    assert tf_check([stub_edge, good_tail, (0x20008, 0x20014, 16, 0, NOP_WORD)],
                    words_map={**frame, 0x20008: to_14, 0x20014: BCTRL, 0x20018: LD_R2_SAVE},
                    ld_r2_sites=[0x20018]) == []
    # R1: the call lies in a loop and the store lies before the loop
    back = (18 << 26) | ((0x20008 - 0x20010) & 0x3FFFFFC)  # b 0x20008
    assert tf_check([stub_edge, good_tail, (0x20010, 0x20008, 18, 0, None)],
                    words_map={**frame, 0x20010: back}, ld_r2_sites=[0x2000C]) == []
    # R1: a write of r2 or another store into the slot lies between the store and the call
    r2_issue = (0x20010, "ld r2, 0x28(r1) without the entry TOC in the save slot")
    assert tf_check([stub_edge, good_tail],
                    words_map={**frame, 0x20008: (14 << 26) | (2 << 21) | (3 << 16),  # addi r2, r3, 0
                               0x2000C: BCTRL, 0x20010: LD_R2_SAVE},
                    ld_r2_sites=[0x20010]) == [r2_issue]
    assert tf_check([stub_edge, good_tail],
                    words_map={**frame, 0x20008: (36 << 26) | (3 << 21) | (1 << 16) | 0x2C,
                               0x2000C: BCTRL, 0x20010: LD_R2_SAVE},
                    ld_r2_sites=[0x20010], slot_stores=[0x20008])[-1:] == [r2_issue]
    # An unconditional return has no fallthrough: the restore of the frame does not flow
    # into code after the return (the loop back to the call does not lift the frame)
    addi_up = (14 << 26) | (1 << 21) | (1 << 16) | 0x40  # addi r1, r1, 0x40
    returned = {**stub_call, 0x20000: stdu_40, 0x20004: STD_R2_SAVE, 0x20008: BCTRL,
                0x2000C: LD_R2_SAVE, 0x20010: addi_up, 0x20014: 0x4E800020,  # blr
                0x20050: (18 << 26) | ((0x20008 - 0x20050) & 0x3FFFFFC)}
    assert tf_check([stub_edge, good_tail, (0x20050, 0x20008, 18, 0, None)],
                    words_map=returned) == []
    # R2: a store to the slot in a function without a frame writes the slot of the caller
    slot_issue = (0x20000, "store to TOC save slot outside the function frame")
    assert tf_check([stub_edge, good_tail],
                    words_map={**stub_call, 0x20000: STD_R2_SAVE, 0x20004: 0x4E800020},
                    std_r2_sites=[0x20000]) == [slot_issue]
    std_r6_slot = (62 << 26) | (6 << 21) | (1 << 16) | 0x28  # std r6, 0x28(r1)
    assert tf_check([stub_edge, good_tail], words_map={**stub_call, 0x20000: std_r6_slot},
                    slot_stores=[0x20000]) == [slot_issue]
    assert tf_check([stub_edge, good_tail],
                    words_map={**frame, 0x20000: stdu_40, 0x20004: STD_R2_SAVE},
                    std_r2_sites=[0x20004]) == []
    # R2: the callee of a verified stub without a frame stores into the slot of its caller
    # (the caller restores the TOC from that slot)
    assert tf_check([(0x20004, 0x20020, 18, 1, LD_R2_SAVE), good_tail],
                    words_map={**stub_call, 0x20000: stdu_40, 0x20004: bl_at(0x20004),
                               0x20008: LD_R2_SAVE, 0x30000: STD_R2_SAVE, 0x30004: 0x4E800020},
                    ld_r2_sites=[0x20008], std_r2_sites=[0x30000]) == [(0x30000, slot_issue[1])]
    # The stated limit of the dynamic stack allocation: only a listed site of its function with
    # a frame reason is a limit. A listed site without its issue fails.
    owners = {address: function for function, sites in DYNAMIC_STACK_LIMIT.items() for address in sites}
    owners[0x2000C] = 0x20000
    listed_issues = [(address, slot_issue[1]) for address in owners if address != 0x2000C]
    limited_site = listed_issues[0][0]
    other_issue = (0x2000C, slot_issue[1])

    def fails(call):
        try:
            call()
        except AssertionError:
            return True
        return False

    assert dynamic_stack_limit(listed_issues + [other_issue], owners.get) == ([other_issue], listed_issues)
    assert fails(lambda: dynamic_stack_limit([other_issue], owners.get))  # no issue at a listed site
    assert fails(lambda: dynamic_stack_limit([(limited_site, "lwz into r2")] + listed_issues[1:]
                                             + [other_issue], owners.get))
    assert fails(lambda: dynamic_stack_limit(listed_issues, {**owners, limited_site: 0x20000}.get))
    # The bounded-below lattice: many negative offsets keep the tightest negative upper bound,
    # positive or mixed offsets widen to unknown, and framed() checks `bound + hi <= 0x28`.
    below_64 = (R1_OFFSET_BELOW, -64)
    below_4 = (R1_OFFSET_BELOW, -4)
    assert slot_limit(frozenset({-64 - 256 * k for k in range(33)})) == frozenset({below_64})
    assert slot_limit(frozenset({64, 128} | set(range(1, 40)))) == frozenset({R1_OFFSET_UNKNOWN})
    assert slot_limit(frozenset(set(range(-40, 0)) | {1})) == frozenset({R1_OFFSET_UNKNOWN})
    assert slot_step(-0x100, frozenset({below_64})) == frozenset({below_64})
    assert slot_step(0x40, frozenset({below_64})) == frozenset({R1_OFFSET_UNKNOWN})
    assert slot_step(R1_OFFSET_ALLOCA, frozenset({-64})) == frozenset({below_64})
    assert slot_step(R1_OFFSET_ALLOCA, frozenset({-4})) == frozenset({below_4})
    assert slot_step(R1_OFFSET_ALLOCA, frozenset({0})) == frozenset({R1_OFFSET_UNKNOWN})
    assert slot_step(R1_OFFSET_ALLOCA, frozenset({64})) == frozenset({R1_OFFSET_UNKNOWN})
    assert framed(frozenset({-64, below_64}))
    assert not framed(frozenset({-4})) and not framed(frozenset({below_4}))
    assert not framed(frozenset({0x40}))  # positive r1 offset enters the caller frame
    assert not framed(frozenset({-8}), 0x38) and framed(frozenset({-16}), 0x38)
    # R2 rejects positive r1 offsets and partial -4 overlap
    addi_pos = (14 << 26) | (1 << 21) | (1 << 16) | 0x40  # addi r1, r1, +0x40
    stdu_m4 = (62 << 26) | (1 << 21) | (1 << 16) | ((-4) & 0xFFFC) | 1  # stdu r1, -4(r1)
    assert tf_check([stub_edge, good_tail],
                    words_map={**stub_call, 0x20000: addi_pos, 0x20004: STD_R2_SAVE},
                    std_r2_sites=[0x20004]) == [(0x20004, slot_issue[1])]
    assert tf_check([stub_edge, good_tail],
                    words_map={**stub_call, 0x20000: stdu_m4, 0x20004: STD_R2_SAVE},
                    std_r2_sites=[0x20004]) == [(0x20004, slot_issue[1])]
    # X-form stores through r1: safe constant index passes; colliding/unknown index fails R1/R2;
    # mtctr/mfctr index passes; rb==1 store fails unframed/ld-r2 and passes framed non-ld-r2;
    # dcbz fails; stdux with 16-byte aligned neg passes.
    li_r9_40 = (14 << 26) | (9 << 21) | 0x40
    li_r9_28 = (14 << 26) | (9 << 21) | 0x28
    stvx_r1_r9 = (31 << 26) | (0 << 21) | (1 << 16) | (9 << 11) | (231 << 1)
    mtctr_r9 = (31 << 26) | (9 << 21) | (9 << 16) | (467 << 1)
    mfctr_r10 = (31 << 26) | (10 << 21) | (9 << 16) | (339 << 1)
    stvx_r1_r10 = (31 << 26) | (0 << 21) | (1 << 16) | (10 << 11) | (231 << 1)
    stwx_r10_r1 = (31 << 26) | (0 << 21) | (10 << 16) | (1 << 11) | (151 << 1)
    dcbz_r1_r9 = (31 << 26) | (0 << 21) | (1 << 16) | (9 << 11) | (1014 << 1)
    assert verify_toc_flow(
        0x10000, True, {0x20024: (TOC, OTHER_TOC, 0x30000)}, [stub_edge, good_tail],
        {0x20020: [stub_edge], 0x30000: [good_tail]}, [0x10000, 0x20000, 0x30000],
        {0x10000: "._start"}, {0x10000: 0x10200, 0x20000: 0x20020, 0x30000: 0x30100},
        {0x10000: TOC, 0x20000: TOC, 0x30000: OTHER_TOC}, {0x10000}, (0x40000, 0x40100),
        {**stub_call, 0x20000: li_r9_40, 0x20004: stvx_r1_r9}.get, lambda a: False,
        lambda a: 0x10000 if a < 0x20000 else (0x20000 if a < 0x30000 else 0x30000),
        fn_end=lambda fn: {0x10000: 0x10200, 0x20000: 0x20020, 0x30000: 0x30100}[fn],
        x_r1_stores=[0x20004]) == []
    assert verify_toc_flow(
        0x10000, True, {0x20024: (TOC, OTHER_TOC, 0x30000)}, [stub_edge, good_tail],
        {0x20020: [stub_edge], 0x30000: [good_tail]}, [0x10000, 0x20000, 0x30000],
        {0x10000: "._start"}, {0x10000: 0x10200, 0x20000: 0x20020, 0x30000: 0x30100},
        {0x10000: TOC, 0x20000: TOC, 0x30000: OTHER_TOC}, {0x10000}, (0x40000, 0x40100),
        {**stub_call, 0x20000: li_r9_40, 0x20004: mtctr_r9, 0x20008: mfctr_r10,
         0x2000C: stvx_r1_r10}.get, lambda a: False,
        lambda a: 0x10000 if a < 0x20000 else (0x20000 if a < 0x30000 else 0x30000),
        fn_end=lambda fn: {0x10000: 0x10200, 0x20000: 0x20020, 0x30000: 0x30100}[fn],
        x_r1_stores=[0x2000C]) == []
    assert verify_toc_flow(
        0x10000, True, {0x20024: (TOC, OTHER_TOC, 0x30000)}, [stub_edge, good_tail],
        {0x20020: [stub_edge], 0x30000: [good_tail]}, [0x10000, 0x20000, 0x30000],
        {0x10000: "._start"}, {0x10000: 0x10200, 0x20000: 0x20020, 0x30000: 0x30100},
        {0x10000: TOC, 0x20000: TOC, 0x30000: OTHER_TOC}, {0x10000}, (0x40000, 0x40100),
        {**stub_call, 0x20000: li_r9_28, 0x20004: stvx_r1_r9}.get, lambda a: False,
        lambda a: 0x10000 if a < 0x20000 else (0x20000 if a < 0x30000 else 0x30000),
        fn_end=lambda fn: {0x10000: 0x10200, 0x20000: 0x20020, 0x30000: 0x30100}[fn],
        x_r1_stores=[0x20004]) == [(0x20004, slot_issue[1])]
    assert verify_toc_flow(
        0x10000, True, {0x20024: (TOC, OTHER_TOC, 0x30000)}, [stub_edge, good_tail],
        {0x20020: [stub_edge], 0x30000: [good_tail]}, [0x10000, 0x20000, 0x30000],
        {0x10000: "._start"}, {0x10000: 0x10200, 0x20000: 0x20020, 0x30000: 0x30100},
        {0x10000: TOC, 0x20000: TOC, 0x30000: OTHER_TOC}, {0x10000}, (0x40000, 0x40100),
        {**stub_call, 0x20000: stdu_40, 0x20004: STD_R2_SAVE, 0x20008: stwx_r10_r1,
         0x2000C: BCTRL, 0x20010: LD_R2_SAVE}.get, lambda a: False,
        lambda a: 0x10000 if a < 0x20000 else (0x20000 if a < 0x30000 else 0x30000),
        fn_end=lambda fn: {0x10000: 0x10200, 0x20000: 0x20020, 0x30000: 0x30100}[fn],
        ld_r2_sites=[0x20010], std_r2_sites=[0x20004], x_r1_stores=[0x20008]) == [
        (0x20008, "non-r2 store to TOC save slot in function with ld r2, 0x28(r1)"),
        (0x20010, "ld r2, 0x28(r1) without the entry TOC in the save slot")]
    assert verify_toc_flow(
        0x10000, True, {0x20024: (TOC, OTHER_TOC, 0x30000)}, [stub_edge, good_tail],
        {0x20020: [stub_edge], 0x30000: [good_tail]}, [0x10000, 0x20000, 0x30000],
        {0x10000: "._start"}, {0x10000: 0x10200, 0x20000: 0x20020, 0x30000: 0x30100},
        {0x10000: TOC, 0x20000: TOC, 0x30000: OTHER_TOC}, {0x10000}, (0x40000, 0x40100),
        {**stub_call, 0x20000: stdu_40, 0x20004: stwx_r10_r1}.get, lambda a: False,
        lambda a: 0x10000 if a < 0x20000 else (0x20000 if a < 0x30000 else 0x30000),
        fn_end=lambda fn: {0x10000: 0x10200, 0x20000: 0x20020, 0x30000: 0x30100}[fn],
        x_r1_stores=[0x20004]) == []
    assert verify_toc_flow(
        0x10000, True, {0x20024: (TOC, OTHER_TOC, 0x30000)}, [stub_edge, good_tail],
        {0x20020: [stub_edge], 0x30000: [good_tail]}, [0x10000, 0x20000, 0x30000],
        {0x10000: "._start"}, {0x10000: 0x10200, 0x20000: 0x20020, 0x30000: 0x30100},
        {0x10000: TOC, 0x20000: TOC, 0x30000: OTHER_TOC}, {0x10000}, (0x40000, 0x40100),
        {**stub_call, 0x20000: dcbz_r1_r9}.get, lambda a: False,
        lambda a: 0x10000 if a < 0x20000 else (0x20000 if a < 0x30000 else 0x30000),
        fn_end=lambda fn: {0x10000: 0x10200, 0x20000: 0x20020, 0x30000: 0x30100}[fn],
        x_r1_stores=[0x20000]) == [(0x20000, slot_issue[1])]
    # The same call for one more X-form store through r1 in .caller (0x20000).
    def x_store_issues(extra, stores):
        return verify_toc_flow(
            0x10000, True, {0x20024: (TOC, OTHER_TOC, 0x30000)}, [stub_edge, good_tail],
            {0x20020: [stub_edge], 0x30000: [good_tail]}, [0x10000, 0x20000, 0x30000],
            {0x10000: "._start"}, {0x10000: 0x10200, 0x20000: 0x20020, 0x30000: 0x30100},
            {0x10000: TOC, 0x20000: TOC, 0x30000: OTHER_TOC}, {0x10000}, (0x40000, 0x40100),
            {**stub_call, **extra}.get, lambda a: False,
            lambda a: 0x10000 if a < 0x20000 else (0x20000 if a < 0x30000 else 0x30000),
            fn_end=lambda fn: {0x10000: 0x10200, 0x20000: 0x20020, 0x30000: 0x30100}[fn],
            x_r1_stores=stores)

    slot_hit = [(0x20010, slot_issue[1])]
    li_r10_40 = (14 << 26) | (10 << 21) | 0x40
    li_r9_30 = (14 << 26) | (9 << 21) | 0x30
    stdx_r3_r1_r10 = (31 << 26) | (3 << 21) | (1 << 16) | (10 << 11) | (149 << 1)
    stdx_r3_r1_r9 = (31 << 26) | (3 << 21) | (1 << 16) | (9 << 11) | (149 << 1)
    stwx_r3_r1_r9 = (31 << 26) | (3 << 21) | (1 << 16) | (9 << 11) | (151 << 1)
    # BD and LI hold the byte displacement.
    bt_plus4 = (16 << 26) | (12 << 21) | 4  # no link bit: CTR stays
    btl_plus4 = bt_plus4 | 1  # conditional call to the next word
    bl_plus4 = (18 << 26) | 4 | 1  # call to the next word
    # A conditional call changes CTR: the index from mfctr after `btl` is unknown (E11). The
    # same words with `bt` pass.
    ctr_call = {0x20000: li_r9_40, 0x20004: mtctr_r9, 0x20008: btl_plus4,
                0x2000C: mfctr_r10, 0x20010: stdx_r3_r1_r10}
    assert x_store_issues(ctr_call, [0x20010]) == slot_hit
    assert x_store_issues({**ctr_call, 0x20008: bt_plus4}, [0x20010]) == []
    # A call makes a volatile index register unknown: after `btl` (E12) and after `bl` (E13).
    volatile_call = {0x20000: li_r10_40, 0x20004: NOP_WORD, 0x20008: btl_plus4,
                     0x2000C: NOP_WORD, 0x20010: stdx_r3_r1_r10}
    assert x_store_issues(volatile_call, [0x20010]) == slot_hit
    assert x_store_issues({**volatile_call, 0x20008: bl_plus4}, [0x20010]) == slot_hit
    assert x_store_issues({0x20000: li_r10_40, 0x20004: stdx_r3_r1_r10}, [0x20004]) == []
    # A branch that decrements CTR changes it: `bdnz` (opcode 16) and `bdzlr` (opcode 19).
    ctr_decrement = {0x20000: li_r9_40, 0x20004: mtctr_r9, 0x20008: (16 << 26) | (16 << 21) | 4,
                     0x2000C: mfctr_r10, 0x20010: stdx_r3_r1_r10}
    assert x_store_issues(ctr_decrement, [0x20010]) == slot_hit
    assert x_store_issues({**ctr_decrement, 0x20000: li_r9_30, 0x20008: (19 << 26) | (18 << 21) | (16 << 1)},
                          [0x20010]) == slot_hit
    # The alignment rule needs the four low bits of the index at zero: a multiple of 8 that is
    # not a multiple of 16 can hit the slot (E08). Four low bits at zero pass (E07).
    assert x_store_issues({0x20000: (21 << 26) | (3 << 21) | (9 << 16) | (3 << 11) | (28 << 1),
                           0x20004: stdx_r3_r1_r9}, [0x20004]) == [(0x20004, slot_issue[1])]
    assert x_store_issues({0x20000: (21 << 26) | (3 << 21) | (9 << 16) | (4 << 11) | (27 << 1),
                           0x20004: stdx_r3_r1_r9}, [0x20004]) == []
    # The exact index ends before the slot: a store of 4 bytes at 0x28 hits it (E18). The store
    # at 0x30 is the next slot.
    assert x_store_issues({0x20000: li_r9_28, 0x20004: stwx_r3_r1_r9}, [0x20004]) == [
        (0x20004, slot_issue[1])]
    assert x_store_issues({0x20000: li_r9_30, 0x20004: stwx_r3_r1_r9}, [0x20004]) == []
    # A store that only an indirect branch reaches has the state of that branch: the index
    # register is unknown there after a call.
    assert x_store_issues({0x20000: (18 << 26) | 8, 0x20004: stdx_r3_r1_r10,
                           0x20008: li_r10_40, 0x2000C: bl_plus4, 0x20010: BCTR},
                          [0x20004]) == [(0x20004, slot_issue[1])]
    # Section fallthrough, .opd inside .sceStub.text, and unsized .opd seeding into entries
    assert verify_toc_flow(
        0x10000, True, {0x20024: (TOC, OTHER_TOC, 0x30000)}, [stub_edge, good_tail],
        {0x20020: [stub_edge], 0x30000: [good_tail]}, [0x10000, 0x20000, 0x30000],
        {0x10000: "._start"}, {0x10000: 0x10200, 0x20000: 0x20020, 0x30000: 0x30100},
        {0x10000: TOC, 0x20000: TOC, 0x30000: OTHER_TOC}, {0x10000}, (0x40000, 0x40100),
        {**stub_call, 0x300FC: NOP_WORD}.get, lambda a: False,
        lambda a: 0x10000 if a < 0x20000 else (0x20000 if a < 0x30000 else 0x30000),
        fn_end=lambda fn: {0x10000: 0x10200, 0x20000: 0x20020, 0x30000: 0x30100}[fn],
        exec_ranges=[(0x30000, 0x30100)]) == [(0x300FC, "fallthrough past end of executable section")]
    assert verify_toc_flow(
        0x10000, True, {0x20024: (TOC, OTHER_TOC, 0x30000)}, [stub_edge, good_tail],
        {0x20020: [stub_edge], 0x30000: [good_tail]}, [0x10000, 0x20000, 0x30000],
        {0x10000: "._start"}, {0x10000: 0x10200, 0x20000: 0x20020, 0x30000: 0x30100},
        {0x10000: TOC, 0x20000: TOC, 0x30000: OTHER_TOC, 0x40010: TOC}, {0x10000}, (0x40000, 0x40100),
        stub_call.get, lambda a: False,
        lambda a: 0x10000 if a < 0x20000 else (0x20000 if a < 0x30000 else 0x30000),
        fn_end=lambda fn: {0x10000: 0x10200, 0x20000: 0x20020, 0x30000: 0x30100}[fn]) == [
        (0x40010, ".opd entry inside .sceStub.text")]
    # G2: an .opd entry inside the TOC init of _start is rejected at each of its three
    # instructions (E22). The entry of _start itself is a sized start and passes.
    for entry in (0x10244, 0x10248, 0x1024C):
        assert tf_check([good_bl, good_tail], tocs={**tf_tocs, entry: TOC}) == [
            (entry, ".opd entry inside _start TOC init")]
    assert tf_check([good_bl, good_tail]) == []
    assert verify_toc_flow(
        0x10000, True, {0x20024: (TOC, OTHER_TOC, 0x30000)}, [stub_edge, good_tail],
        {0x20020: [stub_edge], 0x30000: [good_tail]}, [0x10000, 0x20000, 0x30000],
        {0x10000: "._start"}, {0x10000: 0x10200, 0x20000: 0x20020, 0x30000: 0x30100},
        {0x10000: TOC, 0x20000: TOC, 0x20008: TOC, 0x30000: OTHER_TOC}, {0x10000}, (0x40000, 0x40100),
        {**stub_call, 0x20000: stdu_40, 0x20004: 0x4E800020, 0x20008: STD_R2_SAVE}.get, lambda a: False,
        lambda a: 0x10000 if a < 0x20000 else (0x20000 if a < 0x30000 else 0x30000),
        fn_end=lambda fn: {0x10000: 0x10200, 0x20000: 0x20020, 0x30000: 0x30100}[fn],
        std_r2_sites=[0x20008]) == [(0x20008, slot_issue[1])]
    # stdux with 16-byte aligned neg (rldicr ..., 0x3b; neg) cannot hit [r1+0x28, r1+0x30)
    rldicr_r0_16 = (30 << 26) | (0 << 21) | (0 << 16) | (0 << 11) | (27 << 6) | (1 << 5) | (1 << 2)
    neg_r0 = (31 << 26) | (0 << 21) | (0 << 16) | (104 << 1)
    stdux_r9_r1_r0 = (31 << 26) | (9 << 21) | (1 << 16) | (0 << 11) | (181 << 1)
    assert verify_toc_flow(
        0x10000, True, {0x20024: (TOC, OTHER_TOC, 0x30000)}, [stub_edge, good_tail],
        {0x20020: [stub_edge], 0x30000: [good_tail]}, [0x10000, 0x20000, 0x30000],
        {0x10000: "._start"}, {0x10000: 0x10200, 0x20000: 0x20020, 0x30000: 0x30100},
        {0x10000: TOC, 0x20000: TOC, 0x30000: OTHER_TOC}, {0x10000}, (0x40000, 0x40100),
        {**stub_call, 0x20000: stdu_40, 0x20004: rldicr_r0_16, 0x20008: neg_r0,
         0x2000C: stdux_r9_r1_r0, 0x20010: STD_R2_SAVE, 0x20014: BCTRL,
         0x20018: LD_R2_SAVE}.get, lambda a: False,
        lambda a: 0x10000 if a < 0x20000 else (0x20000 if a < 0x30000 else 0x30000),
        fn_end=lambda fn: {0x10000: 0x10200, 0x20000: 0x20020, 0x30000: 0x30100}[fn],
        ld_r2_sites=[0x20018], std_r2_sites=[0x20010], x_r1_stores=[0x2000C]) == [
        (0x20010, slot_issue[1])]
    # restore_flow landing-pad check: a back-edge-only block after a saved path is not
    # poisoned by an unsaved bctr hub on pass 1
    bc_to_18 = (16 << 26) | (12 << 21) | ((0x20018 - 0x20004) & 0xFFFC)
    b_to_0c = (18 << 26) | ((0x2000C - 0x2001C) & 0x3FFFFFC)
    assert verify_toc_flow(
        0x10000, True, {0x20024: (TOC, OTHER_TOC, 0x30000)}, [stub_edge, good_tail],
        {0x20020: [stub_edge], 0x30000: [good_tail]}, [0x10000, 0x20000, 0x30000],
        {0x10000: "._start"}, {0x10000: 0x10200, 0x20000: 0x20020, 0x30000: 0x30100},
        {0x10000: TOC, 0x20000: TOC, 0x30000: OTHER_TOC}, {0x10000}, (0x40000, 0x40100),
        {**stub_call, 0x20000: stdu_40, 0x20004: bc_to_18, 0x20008: BCTR,
         0x2000C: BCTRL, 0x20010: LD_R2_SAVE, 0x20014: 0x4E800020,
         0x20018: STD_R2_SAVE, 0x2001C: b_to_0c}.get, lambda a: False,
        lambda a: 0x10000 if a < 0x20000 else (0x20000 if a < 0x30000 else 0x30000),
        fn_end=lambda fn: {0x10000: 0x10200, 0x20000: 0x20020, 0x30000: 0x30100}[fn],
        ld_r2_sites=[0x20010], std_r2_sites=[0x20018]) == []
    # R3: a loop with a constant stack allocation in each pass keeps r1 inside the frame.
    alloca_loop = {**tf_words, 0x20000: stdu_40, 0x20004: STD_R2_SAVE,
                   0x20008: (62 << 26) | (1 << 16) | ((-0x100) & 0xFFFC) | 1,  # stdu r0, -0x100(r1)
                   0x2000C: (16 << 26) | (16 << 21) | (0xFFFF << 2),  # bdnz 0x20008
                   0x20010: bl_at(0x20010), 0x20014: LD_R2_SAVE, 0x20018: 0x4E800020}
    assert branch_target(alloca_loop[0x2000C], 0x2000C) == 0x20008 and falls_through(alloca_loop[0x2000C])
    assert r1_delta(alloca_loop[0x20008]) == -0x100
    assert tf_check([(0x20010, 0x20020, 18, 1, LD_R2_SAVE), good_tail], words_map=alloca_loop,
                    ld_r2_sites=[0x20014], std_r2_sites=[0x20004]) == []
    # R2: a second entry that another function opens into the function has the r1 of its caller
    second_entry = (0x10248, 0x20010, 18, 0, None)
    assert tf_check([stub_edge, good_tail, second_entry],
                    words_map={**frame, 0x20010: STD_R2_SAVE}, std_r2_sites=[0x20010]) == [
        (0x20010, "store to TOC save slot outside the function frame")]
    assert tf_check([stub_edge, good_tail, second_entry],
                    words_map={**frame, 0x20010: stdu_40, 0x20014: STD_R2_SAVE},
                    std_r2_sites=[0x20014]) == []
    # R3: a call to a TOC stub glue without a frame lets the glue store into the slot above
    frameless_bl = {0x20000: NOP_WORD, 0x20004: bl_at(0x20004), 0x20008: LD_R2_SAVE}
    assert tf_check([(0x20004, 0x20020, 18, 1, LD_R2_SAVE), good_tail],
                    words_map=frameless_bl, ld_r2_sites=[0x20008]) == [
        (0x20004, "call to TOC stub outside the function frame")]
    assert tf_check([(0x20004, 0x20020, 18, 1, LD_R2_SAVE), good_tail],
                    words_map={**stub_call, 0x20000: stdu_40, 0x20004: NOP_WORD,
                               0x20008: bl_at(0x20008), 0x2000C: LD_R2_SAVE},
                    ld_r2_sites=[0x2000C]) == []
    # An indirect branch with a frame lands at the instructions behind the push: the state of
    # the dispatch site reaches the call and the restore behind it (unsaved here: a violation;
    # saved: safe). The states with a frame do not reach the push itself.
    jump = {**stub_call, 0x20000: stdu_40, 0x20004: NOP_WORD, 0x20008: BCTR, 0x2000C: BCTRL,
            0x20010: LD_R2_SAVE}
    jump_issue = (0x20010, "ld r2, 0x28(r1) without the entry TOC in the save slot")
    assert tf_check([stub_edge, good_tail], words_map=jump, ld_r2_sites=[0x20010]) == [jump_issue]
    assert tf_check([stub_edge, good_tail], words_map={**jump, 0x20004: STD_R2_SAVE},
                    ld_r2_sites=[0x20010]) == []
    # A loop through the dispatch site ends: the state of the site does not grow per round
    loop = {**jump, 0x20004: STD_R2_SAVE, 0x20014: (18 << 26) | ((0x20008 - 0x20014) & 0x3FFFFFC)}
    assert tf_check([stub_edge, good_tail, (0x20014, 0x20008, 18, 0, BCTR)], words_map=loop,
                    ld_r2_sites=[0x20010]) == []
    # An indirect branch at the entry value of r1 is a return or a tail call: the states with a
    # frame do not pass it. An instruction that no path reaches behind it has the state at the
    # entry value of r1: a restore there is not saved, a store there writes the slot of the
    # caller, and a call to a stub there has no frame
    tail = {**stub_call, 0x20000: BCTR, 0x20004: BCTRL, 0x20008: LD_R2_SAVE}
    tail_issue = (0x20008, "ld r2, 0x28(r1) without the entry TOC in the save slot")
    call_issue = (0x20048, "call to TOC stub outside the function frame")
    assert tf_check([stub_edge, good_tail], words_map=tail, ld_r2_sites=[0x20008]) == [
        tail_issue, call_issue]
    assert tf_check([stub_edge, good_tail], words_map={**tail, 0x20004: STD_R2_SAVE},
                    std_r2_sites=[0x20004]) == [
        (0x20004, "store to TOC save slot outside the function frame"), call_issue]
    # An instruction that no path reaches is dead code when no indirect branch of the function
    # has a state: it is not executed, with or without an indirect branch in the dead block
    assert tf_check([stub_edge, good_tail], words_map={**frame, 0x20010: 0x4E800020,
                                                       0x20014: STD_R2_SAVE},
                    std_r2_sites=[0x20014]) == []
    assert tf_check([stub_edge, good_tail], words_map={**frame, 0x20010: 0x4E800020,
                                                       0x20014: BCTR, 0x20018: STD_R2_SAVE},
                    std_r2_sites=[0x20018]) == []
    assert not writes_r1(NOP_WORD) and not writes_r1(STD_R2_SAVE) and not writes_r1(BCTRL)
    assert writes_r1(stdu_40) and writes_r1(addi_r1) and writes_r1((58 << 26) | (1 << 21))
    assert writes_r1((31 << 26) | (1 << 21) | (8 << 11) | (33 << 1))  # mfspr r1, 8
    assert writes_r1((31 << 26) | (1 << 21) | (1 << 16) | (1 << 11) | (444 << 1))  # or r1, ...
    assert writes_r1((31 << 26) | (3 << 21) | (1 << 16) | (4 << 11) | (53 << 1))   # ldux r3, r1, r4
    assert writes_r1((31 << 26) | (3 << 21) | (1 << 16) | (4 << 11) | (373 << 1))  # lwaux r3, r1, r4
    assert writes_r1((31 << 26) | (3 << 21) | (1 << 16) | (4 << 11) | (375 << 1))  # lhaux r3, r1, r4
    assert writes_r1((31 << 26) | (3 << 21) | (1 << 16) | (4 << 11) | (181 << 1))  # stdux r3, r1, r4
    assert gpr_writes((33 << 26) | (3 << 21) | (1 << 16) | 4) == frozenset({3, 1})  # lwzu r3, 4(r1)
    assert gpr_writes((37 << 26) | (3 << 21) | (1 << 16) | 4) == frozenset({1})     # stwu r3, 4(r1)
    assert gpr_writes((55 << 26) | (3 << 21) | (1 << 16) | 8) == frozenset({1})     # stfdu f3, 8(r1)
    assert gpr_writes((58 << 26) | (3 << 21) | (1 << 16) | 9) == frozenset({3, 1})  # ldu r3, 8(r1)
    assert writes_r1((31 << 26) | (1 << 21) | (26 << 1))  # cntlzw r1, r3: RT field, not a named set
    assert writes_r1((31 << 26) | (0 << 21) | (3 << 16) | (5 << 11) | (533 << 1))  # lswx r0, r3, r5
    assert not writes_r1((31 << 26) | (4 << 21) | (3 << 16) | (5 << 11) | (533 << 1))  # lswx r4, r3, r5
    assert writes_r1((31 << 26) | (0 << 21) | (3 << 16) | (8 << 11) | (597 << 1))  # lswi r0, r3, 8
    assert not writes_r1((31 << 26) | (0 << 21) | (3 << 16) | (4 << 11) | (597 << 1))  # lswi r0, r3, 4
    stdu_r3 = (62 << 26) | (3 << 21) | (1 << 16) | 0x40 | 1  # stdu r3, 0x40(r1)
    assert writes_r1(stdu_r3) and r1_delta(stdu_r3) == 0x40 and r1_delta(stdu_40) == -0x40
    # DS-form bits 16..29 are already byte-aligned (word & 0xFFFC): stdu r1, -0x130(r1) is 0xF821FED1.
    assert r1_delta(0xF821FED1) == -0x130
    assert r1_delta(stdu_40) + r1_delta((14 << 26) | (1 << 21) | (1 << 16) | 0x40) == 0
    assert r1_delta(addi_r1) == -0x20
    assert r1_delta((14 << 26) | (1 << 21) | (3 << 16) | 0x10) == R1_OFFSET_UNKNOWN  # addi r1, r3, 0x10
    assert r1_delta((58 << 26) | (1 << 21) | (1 << 16)) == R1_OFFSET_UNKNOWN  # ld r1, 0(r1)
    assert r1_delta(NOP_WORD) is None and r1_delta(STD_R2_SAVE) is None
    assert not writes_r1((31 << 26) | (1 << 21) | (151 << 1))  # stwx r1, ...
    assert not writes_r1((31 << 26) | (1 << 21))  # cmpw cr0, r0, r1
    assert not writes_r1((11 << 26) | (1 << 21))  # cmpwi r1, 0
    assert r1_delta(stdu_40) == -0x40 and r1_delta(addi_r1) == -0x20
    assert r1_delta((14 << 26) | (1 << 21) | (1 << 16)) == 0
    assert r1_delta((58 << 26) | (1 << 21) | (1 << 16)) is R1_OFFSET_UNKNOWN
    assert r1_delta(BCTRL) is None
    assert not is_non_r2_slot_store(STD_R2_SAVE)
    assert is_non_r2_slot_store((62 << 26) | (6 << 21) | (1 << 16) | 0x28)  # std r6, 0x28(r1)
    assert is_non_r2_slot_store((36 << 26) | (3 << 21) | (1 << 16) | 0x2C)  # stw r3, 0x2C(r1)
    assert is_non_r2_slot_store((62 << 26) | (2 << 21) | (1 << 16) | 0x29)  # stdu r2, 0x28(r1)
    assert is_non_r2_slot_store((47 << 26) | (28 << 21) | (1 << 16) | 0x20)  # stmw r28, 0x20(r1)
    assert not is_non_r2_slot_store((62 << 26) | (0 << 21) | (1 << 16) | 0x20)  # std r0, 0x20(r1)
    # Descriptor TOC load (lwz r2, 4(rX)) straight-line window checks.
    lwz_r2 = (32 << 26) | (2 << 21) | (10 << 16) | 4
    b_to_14 = (18 << 26) | 8  # from 0x2000C -> 0x20014
    lwz_from_r2 = (32 << 26) | (3 << 21) | (2 << 16) | 0x10
    assert tf_check([good_bl, good_tail],
                    words_map={**tf_words, 0x20004: lwz_r2, 0x20008: NOP_WORD,
                               0x2000C: BCTRL, 0x20010: LD_R2_SAVE},
                    opd_toc_loads=[0x20004]) == []
    assert tf_check([good_bl, good_tail],
                    words_map={**tf_words, 0x20004: lwz_r2, 0x20008: NOP_WORD,
                               0x2000C: b_to_14, 0x20014: BCTRL, 0x20018: LD_R2_SAVE},
                    opd_toc_loads=[0x20004]) == []
    assert tf_check([good_bl, good_tail],
                    words_map={**tf_words, 0x20004: lwz_r2, 0x20008: lwz_from_r2,
                               0x2000C: BCTRL, 0x20010: LD_R2_SAVE},
                    opd_toc_loads=[0x20004]) == [
        (0x20004, "lwz r2, 4(rX) does not reach bctrl; ld r2, 0x28(r1)")]
    assert tf_check([good_bl, good_tail],
                    words_map={**tf_words, 0x20004: lwz_r2, 0x20008: BCTR},
                    opd_toc_loads=[0x20004]) == [
        (0x20004, "lwz r2, 4(rX) does not reach bctrl; ld r2, 0x28(r1)")]
    assert tf_check([good_bl, good_tail],
                    words_map={**tf_words, 0x20004: lwz_r2, 0x20008: BCTRL, 0x2000C: NOP_WORD},
                    opd_toc_loads=[0x20004]) == [
        (0x20004, "lwz r2, 4(rX) does not reach bctrl; ld r2, 0x28(r1)")]
    # 12. Direct branch targets: BD is a signed 16-bit byte offset, LI is a signed 26-bit byte
    # offset, and AA selects absolute addressing.
    assert branch_target((18 << 26) | 8, 0x1000) == 0x1008
    assert branch_target((18 << 26) | 0xFFC | 2, 0x1000) == 0xFFC
    assert branch_target((16 << 26) | (12 << 21) | (2 << 16) | 0xFFF0, 0x1000) == 0xFF0
    assert branch_target((16 << 26) | (12 << 21) | (2 << 16) | 0x0040 | 2, 0x1000) == 0x40
    assert branch_target(0, 0x1000) is None
    # With the decoder: shift amounts and vector registers are not GPR operands, a load through
    # a kept address stays unresolved, a compare is safe, and mflr kills rT without reading it.
    try:
        import capstone
    except ModuleNotFoundError:
        print("PASS: the CFG tracking pass handles arithmetic chains, kills, escapes, and branch "
              "decoding (decoder skipped: no capstone)")
        return
    decoder = capstone.Cs(capstone.CS_ARCH_PPC, capstone.CS_MODE_64 | capstone.CS_MODE_BIG_ENDIAN)
    decoder.detail = True

    def x(*xfields):  # one X-form word from its RT, RA and RB fields and its opcode
        return x_form | (xfields[0] << 21) | (xfields[1] << 16) | (xfields[2] << 11) | (xfields[3] << 1)

    assert decode_operands(decoder, words[7], base) == ("lwzx", [5, 4, 6]), "lwzx operands"
    assert decode_operands(decoder, x(9, 4, 6, 824), base) == ("srawi", [4, 9]), \
        "the shift amount is not a register operand"
    assert decode_operands(decoder, x(2, 0, 11, 103), base) == ("lvx", [11]), \
        "a vector register is not a GPR operand"
    # Verify our B-form branch decoder agrees with Capstone.
    beq_back = (16 << 26) | (12 << 21) | (2 << 16) | 0xFFF0
    cap_br = next(decoder.disasm(beq_back.to_bytes(4, "big"), 0x1000))
    assert cap_br.operands[-1].imm == branch_target(beq_back, 0x1000) == 0xFF0
    hits, unresolved = track(decoder, base, words, 0x6EF0)
    assert hits == [base + 8, base + 24, base + 40, base + 56] and unresolved == [(base + 28, "lwzx")], \
        (hits, unresolved)
    # Compare is safe, vector load through kept address is reported, mflr kills r0.
    root = (14 << 26) | (4 << 21) | (2 << 16) | 0x6EF0  # addi r4, r2, 0x6EF0
    hits, unresolved = track(decoder, base, [root, x(0, 4, 9, 0), x(2, 0, 4, 103), kill(4)], 0x6EF0)
    assert not hits and unresolved == [(base + 8, "lvx")], (hits, unresolved)
    mflr_r0 = (31 << 26) | (0 << 21) | (8 << 16) | (339 << 1)  # mflr r0
    assert track(decoder, base, [mr(0, 2), mflr_r0, access(48, 0, 0, 0)], 0x6EF0) == ([], [])
    # Verify N1, N3, and N4 with Capstone enabled too.
    assert track(decoder, base, n1_arith, 0x6EF0)[1] == [(base + 4, "addi into r2")]
    assert track(decoder, base, [addi(4, 2, 0x6EF0), stswi_r3_8, kill(4)], 0x6EF0)[1] == [(base + 4, "stswi")]
    assert track(decoder, base, [addi(3, 2, 0x6EF0), sc_word, kill(3)], 0x6EF0)[1] == [
        (base + 4, "sc with kept address")]
    assert track(decoder, base, [addi(1, 2, 0x6EF0), b_rel(0x100, lk=True), kill(1)], 0x6EF0)[1] == [
        (base + 4, "call with volatile kept address")]
    print("PASS: the CFG tracking pass handles arithmetic chains, kills, escapes, branch decoding, "
          "and Capstone X-form operands")


def value_self_test():
    """Verify the block value evaluator (rotate masks, value_at, alloca_delta) against a model
    that works on IBM bit strings, and on the idioms of the ELF."""
    def model(value, word):
        """The rotate and mask of one rlwinm or rldic* `word` on `value`. The string index is
        the IBM bit number."""
        opcode = word >> 26
        if opcode == 21:
            size, shift = 32, (word >> 11) & 0x1F
            low, high = (word >> 6) & 0x1F, (word >> 1) & 0x1F
        else:
            size = 64
            shift = ((word >> 11) & 0x1F) | ((word >> 1) & 1) << 5
            bound = ((word >> 6) & 0x1F) | ((word >> 5) & 1) << 5
            kind = (word >> 2) & 7
            low, high = ((bound, 63) if kind == 0 else (0, bound) if kind == 1
                         else (shift, bound))
        text = format(value & ((1 << size) - 1), f"0{size}b")
        turned = text[shift:] + text[:shift]
        if opcode == 21 and low > high:  # the mask keeps both ends
            keep = [bit >= low or bit <= high for bit in range(size)]
        else:
            keep = [low <= bit <= high for bit in range(size)]
        return int("".join(bit if ok else "0" for bit, ok in zip(turned, keep)), 2)

    # Words of the ELF: Archive::Read 0x36B80C to 0x36B818, UpdateDList_ 0xB527A0, and
    # two rlwinm words
    rldic_r9_20_59 = (30 << 26) | (9 << 21) | (9 << 16) | (20 << 11) | (27 << 6) | (1 << 5) | (2 << 2)
    turns = [(0x79290020, "clrldi r9, r9, 0x20"), (0x7929F824, "sldi r9, r9, 0x1f"),
             (0x79290EE6, "rldicr r9, r9, 0x21, 0x3b"), (0x786306E4, "rldicr r3, r3, 0, 0x3b"),
             (rldic_r9_20_59, "rldic r9, r9, 20, 59"), (0x54690DFC, "rlwinm r9, r3, 1, 0x17, 0x1e"),
             (0x5789103A, "slwi r9, r28, 2"),
             ((21 << 26) | (3 << 21) | (9 << 16) | (5 << 11) | (27 << 6) | (5 << 1),
              "rlwinm r9, r3, 5, 27, 5"),
             ((21 << 26) | (3 << 21) | (9 << 16) | (7 << 11) | (31 << 1), "rlwinm r9, r3, 7, 0, 31")]
    values = [0, 1, 0xF, 0x123456789ABCDEF0, 0xFFFFFFFFFFFFFFFF, 0x8000000000000000,
              0x07FFFFFFFFFFFFFFF, 0x12345678, 0x80000000, 0xFEDCBA9876543210]
    for word, *_ in turns:
        source, dest, shift, mask = rotate_mask_32(word) or rotate_mask(word)
        size = 32 if word >> 26 == 21 else 64
        assert source == (word >> 21) & 0x1F and dest == (word >> 16) & 0x1F
        for value in values:
            assert rotate(value, shift, size) & mask == model(value, word), (hex(word), hex(value))
    assert rotate_mask_32(0x79290020) is None and rotate_mask(0x54690DFC) is None
    straight = lambda address: False  # noqa: E731  (no branch target in the block)
    # A copy (`mr`) takes the value of the register in the RT and RB fields
    li_r3_5 = (14 << 26) | (3 << 21) | 5  # addi r3, r0, 5
    mr_r9_r3 = (31 << 26) | (3 << 21) | (9 << 16) | (3 << 11) | (444 << 1)
    or_r9_r3_r9 = (31 << 26) | (3 << 21) | (9 << 16) | (9 << 11) | (444 << 1)
    assert value_at(9, {0x1000: li_r3_5, 0x1004: mr_r9_r3}, 0x1008, straight) == (5, M64 ^ 5)
    assert value_at(9, {0x1000: li_r3_5, 0x1004: or_r9_r3_r9}, 0x1008, straight) == NO_VALUE
    assert value_at(9, {0x1004: mr_r9_r3}, 0x1008, straight) == NO_VALUE
    # A 32-bit load and an in-place rotate give the bits that are zero
    lwz_r9_r3 = (32 << 26) | (9 << 21) | (3 << 16)
    assert value_after(lwz_r9_r3, {0x1000: lwz_r9_r3}, 0x1000, straight, 0) == (None, M64 ^ 0xFFFFFFFF)
    clrrwi_r3_4 = (21 << 26) | (3 << 21) | (3 << 16) | (0 << 11) | (0 << 6) | (27 << 1)
    assert value_after(clrrwi_r3_4, {0x1000: clrrwi_r3_4}, 0x1000, straight, 0) == (
        None, M64 ^ 0xFFFFFFF0 | 0xF)
    assert value_after(0x54690DFC, {0x1000: 0x54690DFC}, 0x1000, straight, 0) == (
        None, M64 ^ 0x1FE)
    # The idiom of a dynamic stack allocation (Archive::Read 0x36B80C): a 32-bit size plus
    # 30, aligned to 16, is not negative, so its negation is not positive
    stdux_r0_r1_r9 = (31 << 26) | (0 << 21) | (1 << 16) | (9 << 11) | (181 << 1)
    alloc = {0x36B80C: 0x79290020, 0x36B810: 0x3929001E, 0x36B814: 0x7929F824,
             0x36B818: 0x79290EE6, 0x36B81C: 0x7D2900D0, 0x36B820: stdux_r0_r1_r9}
    assert value_at(9, alloc, 0x36B81C, straight)[1] >> 63 & 1 == 1
    assert alloca_delta(alloc, 0x36B820, straight) == R1_OFFSET_ALLOCA
    assert alloca_delta(alloc, 0x36B820, lambda address: address == 0x36B814) == R1_OFFSET_ALLOCA
    assert alloca_delta(alloc, 0x36B820, lambda address: address == 0x36B81C) == R1_OFFSET_UNKNOWN
    assert alloca_delta(alloc, 0x36B820, lambda address: address == 0x36B820) == R1_OFFSET_UNKNOWN
    # neg preserves trailing zero bits (16-byte aligned alloca); xor rA, rS, rS gives 0
    neg_r0 = (31 << 26) | (0 << 21) | (0 << 16) | (104 << 1)
    rldicr_16 = (30 << 26) | (0 << 21) | (0 << 16) | (0 << 11) | (27 << 6) | (1 << 5) | (1 << 2)  # ME=59
    xor_r7 = (31 << 26) | (7 << 21) | (7 << 16) | (7 << 11) | (316 << 1)
    assert (value_at(0, {0x2000: rldicr_16, 0x2004: neg_r0}, 0x2008, straight)[1] & 0xF) == 0xF
    assert value_at(7, {0x2000: xor_r7}, 0x2004, straight) == (0, M64)
    # An exact index gives the exact change (PatchManager::CopyFile 0x9380FC)
    copy_file = {0x1000: (15 << 26) | 0xFFFF,  # lis r0, -1
                 0x1004: (31 << 26) | (1 << 21) | (12 << 16) | (12 << 11) | (444 << 1),  # mr r12, r1
                 0x1008: (24 << 26) | 0x7F10,  # ori r0, r0, 0x7f10
                 0x100C: (31 << 26) | (1 << 21) | (1 << 16) | (181 << 1)}  # stdux r1, r1, r0
    assert alloca_delta(copy_file, 0x100C, straight) == -33008
    print(f"PASS: the block value evaluator agrees with the bit string model on {len(turns)} "
          "rotate forms and proves the allocation idioms")


# The physics fidelity test (docs/NATIVE_GAME.md): text mutants of the two
# headers. Each anchor must be in the header once; a case of the fixture must
# fail on every mutant.
PATTERN_HEADER_MUTANTS = (
    # The list does not cycle: every frame takes its first number.
    ("pattern-list-not-cycled", "    patternNext() = (patternNext() + 1) % pattern.count;\n", ""),
    # A 0 in the list plans frames without a tick.
    ("pattern-zero-accepted", "if (number < 1 || number > maxTicks || p.count == maxTicks * 8)",
     "if (number > maxTicks || p.count == maxTicks * 8)"),
    # A value above the cap of the plan.
    ("pattern-cap-ignored", "if (number < 1 || number > maxTicks || p.count == maxTicks * 8)",
     "if (number < 1 || number > 99 || p.count == maxTicks * 8)"),
    # The pattern runs on the measured step too.
    ("pattern-needs-no-clock",
     '        if (!wholeTickFrames())\n            throw std::runtime_error("MS_TICK_PATTERN needs '
     'MS_FRAME_TICKS=1");\n', ""),
    # The frame time is not the ticks times the tick time.
    ("pattern-frame-time-of-wall", "    plan.frameUs = patternFrameUs(plan.ticks);\n",
     "    plan.frameUs = patternFrameUs(plan.ticks) + (planCount() % 2);\n"),
    # The pattern drops time.
    ("pattern-drops-time", "    plan.frameUs = patternFrameUs(plan.ticks);\n",
     "    plan.frameUs = patternFrameUs(plan.ticks);\n    plan.droppedUs = 1;\n"),
    # The first tick is not one tick of the rate.
    ("pattern-first-seconds-of-wall", "    plan.firstSeconds = static_cast<float>(rate / hz);\n",
     "    plan.firstSeconds = static_cast<float>(2 * rate / hz);\n"),
    # The pattern also runs with the switch off.
    ("pattern-off-uses-list", "    if (const Pattern* pattern = tickPattern()) {\n",
     "    static const Pattern off = [] {\n        Pattern p;\n        p.count = 1;\n        p.ticks[0] = 1;\n"
     '        std::strcpy(p.text, "1");\n        return p;\n    }();\n'
     "    if (const Pattern* pattern = tickPattern() ? tickPattern() : &off) {\n"),
    # The switch of the fidelity log is ignored, or the log is always off.
    ("log-switch-ignored",
     '        const char* mode = std::getenv("MS_FIDELITY_LOG");\n'
     '        if (mode && std::strcmp(mode, "0") && std::strcmp(mode, "1"))\n'
     '            throw std::runtime_error("MS_FIDELITY_LOG must be 0 or 1");\n',
     '        const char* mode = "1";\n'),
    ("log-switch-off",
     '        return mode && std::strcmp(mode, "0") != 0;\n',
     "        return false;\n"),
    # Every plan prints the pattern line.
    ("pattern-line-every-plan",
     '    if (const Pattern* pattern = tickPattern()) {\n        if (planCount() == 1)\n',
     '    if (const Pattern* pattern = tickPattern()) {\n        if (planCount())\n'),
)
PLAN_CLOCK_LINES = [
    # The first read comes before the first plan of the list: no clock yet.
    "plan frame 1 a: off",
    # Three menu frames: the plan counts its frames, no race.
    "plan frame 1 b: f=1 r=0 k=-1 c=-1",
    "plan frame 2 a: f=1 r=0 k=-1 c=-1",
    "plan frame 2 b: f=2 r=0 k=-1 c=-1",
    "plan frame 3 a: f=2 r=0 k=-1 c=-1",
    "plan frame 3 b: f=3 r=0 k=-1 c=-1",
    "plan frame 4 a: f=3 r=0 k=-1 c=-1",
    # The start frame: the Havok entry counts the first tick of the countdown.
    "plan frame 4 b: f=4 r=1 k=-1 c=1",
    "plan frame 5 a: f=4 r=1 k=-1 c=1",
    "plan frame 5 b: f=5 r=1 k=-1 c=2",
    "plan frame 6 a: f=5 r=1 k=-1 c=2",
    "plan frame 6 b: f=6 r=1 k=-1 c=3",
    "plan frame 7 a: f=6 r=1 k=-1 c=3",
    "plan frame 7 b: f=7 r=1 k=-1 c=4",
    "plan frame 8 a: f=7 r=1 k=-1 c=4",
    "plan frame 8 b: f=8 r=1 k=-1 c=5",
    "plan frame 9 a: f=8 r=1 k=-1 c=5",
    "plan frame 9 b: f=9 r=1 k=-1 c=6",
    # The end frame: the counter of the race starts at 0, the entry counts one.
    "plan frame 10 a: f=9 r=1 k=-1 c=6",
    "plan frame 10 b: f=10 r=1 k=1 c=-1",
    "plan frame 11 a: f=10 r=1 k=1 c=-1",
    "plan frame 11 b: f=11 r=1 k=2 c=-1",
    "plan frame 12 a: f=11 r=1 k=2 c=-1",
    "plan frame 12 b: f=12 r=1 k=3 c=-1",
    # The restart: the second countdown belongs to race 2.
    "plan frame 13 a: f=12 r=1 k=3 c=-1",
    "plan frame 13 b: f=13 r=2 k=-1 c=1",
    "plan frame 14 a: f=13 r=2 k=-1 c=1",
    "plan frame 14 b: f=14 r=2 k=-1 c=2",
    "plan frame 15 a: f=14 r=2 k=-1 c=2",
    "plan frame 15 b: f=15 r=2 k=-1 c=3",
    "plan frame 16 a: f=15 r=2 k=-1 c=3",
    "plan frame 16 b: f=16 r=2 k=-1 c=4",
    "plan frame 17 a: f=16 r=2 k=-1 c=4",
    "plan frame 17 b: f=17 r=2 k=-1 c=5",
    "plan frame 18 a: f=17 r=2 k=-1 c=5",
    "plan frame 18 b: f=18 r=2 k=-1 c=6",
    "plan frame 19 a: f=18 r=2 k=-1 c=6",
    "plan frame 19 b: f=19 r=2 k=1 c=-1",
    "plan clock variant 0: 19 frames, 38 readings",
]
PLAN_CLOCK_OFF_LINES = [f"plan frame {frame} {point}: off" for frame in range(1, 20) for point in "ab"]
# The measured plan (no MS_TICK_PATTERN): the fixture takes frames of 25000 us
# and 70000 us. The plan of each frame, and the reading after the Havok entry
# of each frame (f, r, k, c). The first frame plans no tick and turns the clock
# on. The start frame of a countdown plans two ticks and counts one; the frame
# after it counts two, so c moves from 1 to 3. A frame without a tick holds c.
PLAN_CLOCK_MEASURED_PLAN = [0, 1, 1, 2, 1, 0, 1, 1, 1, 0, 1, 1, 2, 1, 0, 1, 1, 1, 0]
PLAN_CLOCK_MEASURED_AFTER = [
    (1, 0, -1, -1), (2, 0, -1, -1), (3, 0, -1, -1),
    (4, 1, -1, 1), (5, 1, -1, 3), (6, 1, -1, 4), (7, 1, -1, 4), (8, 1, -1, 5),
    (9, 1, -1, 6),
    (10, 1, 1, -1), (11, 1, 1, -1), (12, 1, 2, -1),
    (13, 2, -1, 1), (14, 2, -1, 3), (15, 2, -1, 4), (16, 2, -1, 4), (17, 2, -1, 5),
    (18, 2, -1, 6), (19, 2, 1, -1),
]
    # The reading before the plan of frame n + 1 equals the reading after
    # the Havok entry of frame n.
PLAN_CLOCK_MEASURED_LINES = ["plan frame 1 a: off"] + [
    line
    for frame, (f, r, k, c) in enumerate(PLAN_CLOCK_MEASURED_AFTER, start=1)
    for line in ((f"plan frame {frame} b: f={f} r={r} k={k} c={c}",
                  f"plan frame {frame + 1} a: f={f} r={r} k={k} c={c}") if frame < 19 else
                 (f"plan frame {frame} b: f={f} r={r} k={k} c={c}",))
] + ["plan clock variant 2: 19 frames, 38 readings "
      + " ".join(str(ticks) for ticks in PLAN_CLOCK_MEASURED_PLAN)]
FIDELITY_HEADER_MUTANTS = (
    # The id of a vehicle is not in the hash.
    ("fidelity-hash-skips-vehicle-id", "        fnv(h, &s.vehicles[i].id, sizeof s.vehicles[i].id);\n", ""),
    # Fewer digits: the compare of two runs is not exact.
    ("fidelity-six-digits", "qw=%.9g ", "qw=%.6g "),
    # Every orientation is the identity.
    ("fidelity-orientation-identity", "    const auto m = [rotation](unsigned row, unsigned column) { return rotation[3 * column + row]; };",
     "    const auto m = [rotation](unsigned row, unsigned column) {\n"
     "        return rotation[3 * column + row] == 12345.0f ? 0.0f : (row == column ? 1.0f : 0.0f);\n    };"),
    # The last vehicle is not in the line block.
    ("fidelity-last-vehicle-dropped",
     "    for (unsigned i = 0; i < s.vehicleCount && i < maxVehicles; ++i) {\n        const Vehicle& v = s.vehicles[i];",
     "    for (unsigned i = 0; i + 1 < s.vehicleCount && i < maxVehicles; ++i) {\n        const Vehicle& v = s.vehicles[i];"),
    # The camera line is not printed.
    ("fidelity-camera-line-dropped",
     '    if (s.camera) {\n        add(std::snprintf(out + used, size - used,\n                          "[fidc] k=%llu',
     '    if (!s.camera) {\n        add(std::snprintf(out + used, size - used,\n                          "[fidc] k=%llu'),
)


def fidelity_fixtures(out, env, compiler, msvc, include):
    """The two fixtures of the physics fidelity test:
    scripts/fixtures/physics_pattern.cpp with physics_clock.h (MS_TICK_PATTERN)
    and scripts/fixtures/fidelity_log.cpp with fidelity_log.h (the lines of
    MS_FIDELITY_LOG). Each runs with the source header, then with one text
    mutant of the header at a time. The copy of the header lies in a directory
    that the include path names before src/motorstorm. Returns the names of
    the rejected mutants."""
    import struct

    def f32(value):
        return struct.unpack("<f", struct.pack("<f", value))[0]

    def fnv(data):
        h = 0xcbf29ce484222325
        for byte in data:
            h = ((h ^ byte) * 0x100000001b3) & 0xFFFFFFFFFFFFFFFF
        return h

    def words(*values):
        return b"".join(struct.pack("<f", value) for value in values)

    # The sample of authored() of the fidelity fixture, as the header hashes it.
    expected = fnv(struct.pack("<I", 0x00F0C0FF) + words(0.1, -1234.5, 0.0) + words(0, 0, 0, f32(1 / 3))
                   + words(0, 0, 12.5) + words(0, 0, 0)
                   + struct.pack("<I", 0x00F0C100) + words(0, 0, 0) + words(0, 0, 0, 0) + words(0, 0, 0)
                   + words(-0.03125, 0, 0)
                   + struct.pack("<I", 0x00F0C0FF) + struct.pack("<I", 0x01020304)
                   + words(0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1.5)
                   + words(f32(100 / 3), 0, 0) + words(0, -1, 0))

    def flags(directories, sources, exe, work):
        if msvc:
            return [compiler, "/nologo", "/std:c++17", "/EHsc", "/W4", "/WX", "/D_CRT_SECURE_NO_WARNINGS",
                    *(f"/I{d}" for d in directories), *map(str, sources), f"/Fe:{exe}", f"/Fo{work}{os.sep}"]
        return [compiler, "-std=c++17", "-Wall", "-Wextra", "-Werror",
                *(part for d in directories for part in ("-I", str(d))), *map(str, sources), "-o", str(exe)]

    def build(work, directories, sources):
        work.mkdir(parents=True, exist_ok=True)
        exe = work / ("fixture.exe" if os.name == "nt" else "fixture")
        built = subprocess.run(flags(directories, sources, exe, work), env=env, capture_output=True, text=True)
        (work / "build.log").write_text(built.stdout + built.stderr, encoding="utf-8")
        assert built.returncode == 0, f"{work.name}: {built.stdout + built.stderr}"
        return exe

    def failures(exe, cases):
        bad = []
        for name, arguments, accepts in cases:
            run = subprocess.run([str(exe), name, *arguments], env=env, capture_output=True, text=True,
                                 timeout=120)
            if not accepts(run.returncode, run.stdout, run.stderr):
                bad.append(name)
        return bad

    def ok(code, stdout, stderr):
        return code == 0 and " ok\n" in stdout

    def one_line(code, stdout, stderr):
        return code == 0 and stderr.count("[physics] pattern=1,1,1,2") == 1

    def mutant(text, name, before, after):
        assert text.count(before) == 1, f"anchor of {name}: {text.count(before)} in the header"
        return text.replace(before, after)

    rejected = []
    for fixture, header, mutants, cases in (
        ("fidelity_log.cpp", "motorstorm/fidelity_log.h", FIDELITY_HEADER_MUTANTS,
         [(name, [f"{expected:016x}"] if name == "hash" else [], ok)
          for name in ("fields", "hash", "count", "quaternion", "buffer")]),
        ("physics_pattern.cpp", "physics_clock.h", PATTERN_HEADER_MUTANTS,
         [(name, [], one_line if name == "line" else ok)
          for name in ("one", "cycle", "switch-off", "zero", "nine", "needs-clock", "line",
                       "log-on", "log-off")]),
    ):
        text = (include / Path(header).name).read_text(encoding="utf-8")
        for name, before, after in [(None, None, None), *mutants]:
            work = out / Path(fixture).stem / ("source" if name is None else name)
            copy = work / header
            copy.parent.mkdir(parents=True, exist_ok=True)
            copy.write_text(text if name is None else mutant(text, name, before, after), encoding="utf-8")
            exe = build(work, [work, include], [ROOT / "scripts/fixtures" / fixture])
            bad = failures(exe, cases)
            assert bad if name else not bad, f"{fixture} {name}: fails {bad}"
            if name:
                rejected.append(name)
    return rejected


def main():
    parser = argparse.ArgumentParser(description="Check the frame-time natives and their eight time words.")
    parser.add_argument("--elf", type=Path,
                        help="Also decode the twelve sites of this ELF and prove the readers of the eight words")
    args = parser.parse_args()
    track_self_test()
    value_self_test()
    words = list(TICKER_WORDS)
    if args.elf is not None:
        words = check_sites(args.elf)
    else:
        print("ELF sites: not compared. Pass --elf ELF for the twelve sites and the readers of the words.")
    # The self-tests and a run with --elf can run at the same time: each has its own directory.
    out = ROOT / "build/self-tests" / ("frame-time-elf" if args.elf is not None else "frame-time")
    out.mkdir(parents=True, exist_ok=True)
    (out / "ppu_recomp.h").write_text(
        "#pragma once\n#include <cstdint>\n"
        "struct ppu_context { std::uint64_t gpr[32]{}, lr{}; };\n"
        "std::uint8_t vm_read8(std::uint64_t address);\n"
        "std::uint32_t vm_read32(std::uint64_t address);\n"
        "std::uint64_t vm_read64(std::uint64_t address);\n"
        "void vm_write8(std::uint64_t address, std::uint8_t value);\n"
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
                f"/I{native.parent}",
                f"/I{ROOT / 'vendor/ps3recomp/include'}",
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
                "-I",
                str(native.parent),
                *(f"-D{name}" for name in define),
                str(source),
                str(fixture),
                "-I",
                str(ROOT / "vendor/ps3recomp/include"),
                "-o",
                str(exe),
            ]
        return [compiler, *flags]

    on = dict(env, MS_FRAME_TIME="1", MS_PHYSICS_HZ="0")
    on.pop("MS_FIXED_STEP", None)
    on.pop("MS_FRAME_TICKS", None)
    on.pop("MS_VEHICLE_SUBSTEPS", None)
    on.pop("MS_DYNAMIC_FPS", None)
    on.pop("MS_VEHICLE_SUBSTEP_UNCAP", None)
    on.pop("MS_TICK_PATTERN", None)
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
                # MS_RNG_PIN_AT_COUNTDOWN: the seed at the countdown start.
                ("rng-pin", dict(on, MS_RNG_PIN_AT_COUNTDOWN="1")),
                ("rng-pin-off", on),
                ("transitions", on),
                ("frame-time", on),
                ("step", on),
                # One clock for all without the physics clock: no effect.
                ("step", dict(on, MS_FRAME_TICKS="1")),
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
                # An invalid value turns the fixed step off, also with the
                # preset: the explicit value keeps its priority.
                ("grid-invalid-preset", dict(on, MS_FIXED_STEP="61", MS_DYNAMIC_FPS="1")),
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
                # MS_FRAME_TICKS=0 with the clock: T1 holds the measured time and
                # the Havok wrapper owns its accumulator, the step of before.
                ("world-clock", dict(measured, MS_PHYSICS_HZ="30", MS_FRAME_TICKS="0")),
                # One clock for all: whole ticks of 1/30 s in T1 and in Havok. An
                # unset MS_FRAME_TICKS is 1 with the clock.
                ("whole-ticks", dict(measured, MS_PHYSICS_HZ="30")),
                ("whole-ticks-one", dict(measured, MS_PHYSICS_HZ="30", MS_FRAME_TICKS="1")),
                # The time rate of the mode scales the step of T1, or the
                # switch holds the rate at 1.0.
                ("whole-ticks-slowmo",
                 dict(measured, MS_PHYSICS_HZ="30", MS_FRAME_TICKS="1", MS_DEATH_CAM_SLOWMO="1")),
                ("whole-ticks-slowmo-off",
                 dict(measured, MS_PHYSICS_HZ="30", MS_FRAME_TICKS="1", MS_DEATH_CAM_SLOWMO="0")),
                # The countdown with MS_TICK_PATTERN: the timer of the game flow
                # manager takes the time of the plan, so the countdown ends
                # after a fixed number of calls and ticks for each wall time of
                # a frame. Without the pattern the countdown keeps the measured
                # time and the same stores.
                ("countdown-pattern",
                 dict(measured, MS_PHYSICS_HZ="30", MS_FRAME_TICKS="1", MS_TICK_PATTERN="1")),
                ("countdown-pattern-list",
                 dict(measured, MS_PHYSICS_HZ="30", MS_FRAME_TICKS="1", MS_TICK_PATTERN="1,2")),
                ("countdown-measured", dict(measured, MS_PHYSICS_HZ="30", MS_FRAME_TICKS="1")),
                # The plan clock of the pad (PAD_SCRIPT_CLOCK=plan): on from
                # the first planned frame, with the pattern of the list and
                # with the measured plan (no pattern), with the fidelity log;
                # off without the log, without the wrappers and without a plan
                # of the frames (MS_FRAME_TICKS=0).
                ("plan-clock", dict(measured, MS_PHYSICS_HZ="30", MS_FRAME_TICKS="1",
                                   MS_TICK_PATTERN="1", MS_FIDELITY_LOG="1")),
                ("plan-clock-measured", dict(measured, MS_PHYSICS_HZ="30", MS_FRAME_TICKS="1",
                                            MS_FIDELITY_LOG="1")),
                ("plan-clock-log-off", dict(measured, MS_PHYSICS_HZ="30", MS_FRAME_TICKS="1",
                                           MS_TICK_PATTERN="1")),
                ("plan-clock-no-plan", dict(measured, MS_PHYSICS_HZ="30", MS_FRAME_TICKS="0",
                                           MS_FIDELITY_LOG="1")),
                # MS_FRAME_TIME=0 cannot run with MS_PHYSICS_HZ=30 (the guard of the
                # wrapper), so the base arm keeps the clock of the measured time.
                ("plan-clock-base", dict(base, MS_FRAME_TICKS="1",
                                       MS_TICK_PATTERN="1", MS_FIDELITY_LOG="1")),
                ("plan-clock-log-off", dict(measured, MS_PHYSICS_HZ="30", MS_FRAME_TICKS="1",
                                           MS_TICK_PATTERN="1")),
                ("plan-clock-measured", dict(measured, MS_PHYSICS_HZ="30", MS_FRAME_TICKS="1",
                                            MS_FIDELITY_LOG="1")),
                # MS_FRAME_TIME=0 cannot run with MS_PHYSICS_HZ=30 (the guard of the
                # wrapper), so the base arm keeps the clock of the measured time.
                ("plan-clock-base", dict(base, MS_FRAME_TICKS="1",
                                       MS_TICK_PATTERN="1", MS_FIDELITY_LOG="1")),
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
    invalid_env = dict(on)
    fake = [str(executable("native", "fake-clock")), "t1-no-log", str(out / "invalid.stderr")]
    rng = [str(executable("native", "clock")), "rng-pin"]
    whole = [str(executable("native", "fake-clock")), "whole-ticks"]
    # MS_VEHICLE_SUBSTEPS throws on a value that is not 0 or 8: the run stops
    # with the name of the switch.
    for name, value, arguments, message in (
        ("MS_FRAME_TIME", "invalid", clock, "must be 0 or 1"),
        # The value is read with the physics clock off too: an unset value is 1
        # only with the clock.
        ("MS_FRAME_TICKS", "invalid", whole, "must be 0 or 1"),
        ("MS_FRAME_TIME_LOG", "invalid", fake, "must be 0 or 1"),
        ("MS_VEHICLE_SUBSTEPS", "7", fake, "must be 0 or 8"),
        ("MS_DYNAMIC_FPS", "2", fake, "must be 0 or 1"),
        ("MS_VEHICLE_SUBSTEP_UNCAP", "2", fake, "must be 0 or 1"),
        ("MS_RNG_PIN_AT_COUNTDOWN", "2", rng, "must be 0 or 1"),
    ):
        invalid = subprocess.run(
            arguments, env=dict(invalid_env, **{name: value}), capture_output=True
        )
        assert invalid.returncode != 0 and f"{name} {message}".encode() in invalid.stdout
    for name, value in (("MS_VEHICLE_SUBSTEPS", "8"), ("MS_VEHICLE_SUBSTEP_UNCAP", "1"),
                        ("MS_FIXED_STEP", "60"), ("MS_DYNAMIC_FPS", "1"), ("MS_FRAME_TIME", "0")):
        conflict = subprocess.run(
            [str(executable("native", "fake-clock")), "world-clock"],
            env=dict(on, MS_PHYSICS_HZ="30", **{name: value}), capture_output=True)
        assert conflict.returncode != 0 and b"MS_PHYSICS_HZ requires" in conflict.stdout, name
    original = native.read_text(encoding="utf-8")
    # The plan clock of the pad: the lines of the frames of the fixture.
    plan = next(case for case in results if case["mode"] == "plan-clock")
    assert plan["stdout"].split("PASS native frame time")[0].splitlines() == PLAN_CLOCK_LINES, plan["stdout"]
    assert "[dt5] rng pin" not in plan["stderr"], plan["stderr"]
    # The measured plan (no pattern) turns the clock on from its first planned
    # frame: every field has a value there.
    plan_measured = next(case for case in results if case["mode"] == "plan-clock-measured")
    assert plan_measured["stdout"].split("PASS native frame time")[0].splitlines() == (
        PLAN_CLOCK_MEASURED_LINES), plan_measured["stdout"]
    for mode in ("plan-clock-log-off", "plan-clock-no-plan", "plan-clock-base"):
        off = next(case for case in results if case["mode"] == mode)["stdout"]
        lines = off.split("PASS native frame time")[0].splitlines()
        assert lines[:-1] == PLAN_CLOCK_OFF_LINES and lines[-1].startswith("plan clock variant"), (
            mode, off)
    pin = next(case for case in results if case["mode"] == "rng-pin")["stderr"]
    seed = f"{79800000:016X}"
    assert pin.count(f"[dt5] rng pin race=1 seed={seed}") == 1, pin
    assert pin.count(f"[dt5] rng pin race=2 seed={seed}") == 1, pin
    assert "[dt5] rng pin" not in next(case for case in results if case["mode"] == "rng-pin-off")["stderr"]
    # Each mutant must fail one case of its build.
    # The hold of the intro (MS_LOAD_HOLD_TICKS) after the original call of the
    # game flow update. load_hold.h holds the rule; the mutants of the plan time
    # keep this block after the call.
    hold_block = (
        "    game_original_game_flow_update(context);\n"
        "    if (hold) {\n"
        "        const auto tick = static_cast<std::int64_t>(physics_clock::fidelityTick().load(relaxed));\n"
        "        const auto result = loadHold().after(kGuestMemory, self, saved, tick);\n"
        "        if (result.ended)\n"
        "            std::fprintf(stderr, load_hold::kLineFormat, static_cast<long long>(result.signalTick),\n"
        "                         static_cast<long long>(result.releaseTick),\n"
        "                         static_cast<long long>(result.heldTicks), result.state,\n"
        "                         static_cast<long long>(result.until), static_cast<long long>(result.entryTick));\n"
        "    }\n"
        "    if (!timed) return;\n"
    )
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
            "    chosen_step::current() = {};\n"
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
            "    chosen_step::current() = {};\n"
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
            "        static_cast<std::int64_t>(static_cast<double>(rate) * static_cast<double>(t1FrameUs));\n"
            "    const float t1 = std::min(static_cast<float>(static_cast<double>(t1Us) * 1e-6), clamp);",
            "    const float t1Frame =\n"
            "        std::min(static_cast<float>(static_cast<double>(t1FrameUs) * 1e-6), clamp);\n"
            "    const float t1 = t1Frame * rate;",
        ),
        "second-word-without-truncation": (
            "fake-clock",
            "    const auto t1Us =\n"
            "        static_cast<std::int64_t>(static_cast<double>(rate) * static_cast<double>(t1FrameUs));\n"
            "    const float t1 = std::min(static_cast<float>(static_cast<double>(t1Us) * 1e-6), clamp);",
            "    const float t1 = std::min(\n"
            "        static_cast<float>(static_cast<double>(rate) * static_cast<double>(t1FrameUs) * 1e-6), clamp);",
        ),
        "fixed-step-words-one-step": (
            "fake-clock",
            "writeFrameWords(steps * grid->stepUs, steps * grid->stepUs, mode, rate);",
            "writeFrameWords(grid->stepUs, grid->stepUs, mode, rate);",
        ),
        # The time of the frame on a grid holds the time rate, as the fixed
        # step of TimeMode::updateValues 0x672CC8 does. The rows at the rates
        # 0.2 and 0.7 tell the mutants apart: 0.7 x 16667 = 11666.9 gives
        # 11666.
        "fixed-step-words-without-rate": (
            "fake-clock",
            "writeFrameWords(steps * grid->stepUs, steps * grid->stepUs, mode, rate);",
            "writeFrameWords(steps * grid->stepUs, steps * grid->stepUs, mode, 1.0f);",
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
            "        stepRate = rateOf(mode);\n    }\n    // Timer::Step 0x673778 copies",
            "        stepRate = rate;\n    }\n    // Timer::Step 0x673778 copies",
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
            "writeFrameWords(steps * grid->stepUs, steps * grid->stepUs, mode, rate);",
            "writeFrameWords(steps * grid->stepUs, steps * grid->stepUs, mode, rate);\n"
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
        # The limits of the window are open: 14 ms and 28 ms get the constant of the ELF.
        "substep-window-includes-14-ms": (
            "fake-clock",
            "if (0.014f < t1 && t1 < 0.028f) {",
            "if (0.014f <= t1 && t1 < 0.028f) {",
        ),
        "substep-window-includes-28-ms": (
            "fake-clock",
            "if (0.014f < t1 && t1 < 0.028f) {",
            "if (0.014f < t1 && t1 <= 0.028f) {",
        ),
        # A paused frame steps T1 by 0 and stores the words with the time of
        # the host frame. Without the store the words hold the frame before
        # the pause.
        "pause-skips-frame-words": (
            "fake-clock",
            "        accumulatorUs = 0;\n"
            "        if (wholeTicks)\n"
            "            physics_clock::resetFrame();\n"
            "        if (lastValid) {\n"
            "            const auto frameUs =\n"
            "                std::chrono::duration_cast<std::chrono::microseconds>(now - last).count();\n"
            "            writeFrameWords(frameUs, frameUs, mode, rate);\n"
            "        }\n",
            "        accumulatorUs = 0;\n"
            "        if (wholeTicks)\n"
            "            physics_clock::resetFrame();\n"
            "        if (lastValid) {\n"
            "            const auto frameUs =\n"
            "                std::chrono::duration_cast<std::chrono::microseconds>(now - last).count();\n"
            "            (void)frameUs;\n"
            "        }\n",
        ),
        # An invalid MS_FIXED_STEP turns the fixed step off. With the preset
        # the measured step must stay: the explicit value keeps its priority.
        "ticks-without-the-chosen-step": (
            "fake-clock", "            chosen_step::current() = {mode, plan.frameUs};\n", ""),
        "ticks-keep-the-chosen-step": (
            "fake-clock",
            "        chosen_step::current() = {};\n        if (timed) {\n",
            "        if (timed) {\n"),
        "invalid-fixed-step-leaves-preset-grid": (
            "fake-clock",
            "                     mode);\n"
            "        return static_cast<const FixedGrid*>(nullptr);",
            "                     mode);\n"
            "        return dynamicFps() ? &kFixedGrids[1] : static_cast<const FixedGrid*>(nullptr);",
        ),
        # One clock for all (MS_FRAME_TICKS=1): the five ticker words keep the
        # measured step, the words of T1 take the time of the ticks, T1 steps
        # by that time, the mode is measured again after the call, and a pause
        # clears the clock.
        "whole-ticks-ticker-words-follow-ticks": (
            "fake-clock",
            "writeFrameWords(frameUs, plan.frameUs, mode, stepRate);",
            "writeFrameWords(plan.frameUs, plan.frameUs, mode, stepRate);",
        ),
        "whole-ticks-t1-words-follow-wall": (
            "fake-clock",
            "writeFrameWords(frameUs, plan.frameUs, mode, stepRate);",
            "writeFrameWords(frameUs, frameUs, mode, stepRate);",
        ),
        "whole-ticks-other-t1-step": (
            "fake-clock",
            "fixedStepUs(plan.frameUs, stepRate)",
            "fixedStepUs(plan.frameUs + 1000, stepRate)",
        ),
        "whole-ticks-unpause-keeps-step": (
            "fake-clock",
            "            vm_write64(timer + kTimerStep, 0);\n",
            "",
        ),
        "whole-ticks-unpause-keeps-sum": (
            "fake-clock",
            "            vm_write64(timer + kTimerSum, vm_read64(timer + kTimerSum) - vm_read64(timer + kTimerStep));\n",
            "            vm_write64(timer + kTimerSum, vm_read64(timer + kTimerSum));\n",
        ),
        "whole-ticks-unpause-not-seen": (
            "fake-clock",
            "if (wholeTicks && !vm_read8(globals + kMainTimer + kTimerPaused)) {",
            "if (false) {",
        ),
        "whole-ticks-no-pause-reset": (
            "fake-clock",
            "        if (wholeTicks)\n            physics_clock::resetFrame();\n",
            "",
        ),
        "whole-ticks-step-mode-stays-fixed": (
            "fake-clock",
            "            // plan (motorstorm_countdown_time).\n"
            "            forceMeasuredStep(mode);\n",
            "            // plan (motorstorm_countdown_time).\n",
        ),
        # The countdown with MS_TICK_PATTERN: the timer of the game flow
        # manager takes the time of the plan, only with the pattern, after
        # the call, not while the timer is paused, not before the first plan
        # of the thread, with the time rate of the mode, and the list of the
        # pattern starts again at the start of the countdown.
        "countdown-plan-time-removed": (
            "fake-clock",
            "    vm_write64(self + kTimerTotal, static_cast<std::uint64_t>(total - step + plan));\n"
            "    vm_write64(self + kFlowTimerStep, static_cast<std::uint64_t>(plan));\n",
            "    vm_write64(self + kTimerTotal, static_cast<std::uint64_t>(total));\n"
            "    vm_write64(self + kFlowTimerStep, static_cast<std::uint64_t>(step));\n",
        ),
        "countdown-plan-time-without-pattern": (
            "fake-clock",
            "physics_clock::wholeTickFrames() && physics_clock::tickPattern() != nullptr",
            "true",
        ),
        "countdown-plan-time-before-call": (
            "fake-clock",
            hold_block
            + "    // With MS_TICK_PATTERN the timer of the manager takes the time of the plan\n"
            "    // of the frame: the countdown ends after a fixed number of ticks.\n"
            "    const bool pattern = patternTime();\n"
            "    if (pattern) planTime(self);\n",
            "    if (patternTime()) planTime(self);\n"
            + hold_block
            + "    // With MS_TICK_PATTERN the timer of the manager takes the time of the plan\n"
            "    // of the frame: the countdown ends after a fixed number of ticks.\n"
            "    const bool pattern = patternTime();\n",
        ),
        "countdown-plan-time-paused": (
            "fake-clock",
            "    if (vm_read8(self + kFlowTimerPaused)) return;\n",
            "    if (vm_read8(self + kFlowTimerPaused) == 0xFF) return;\n",
        ),
        "countdown-plan-time-first-plan": (
            "fake-clock",
            "    if (plan <= 0) return;\n",
            "",
        ),
        "countdown-plan-time-ignores-rate": (
            "fake-clock",
            "rateOf(self + kFlowMode)",
            "rateOf(self + kFlowMode) * 0.5f + 0.5f",
        ),
        "countdown-pattern-list-not-reset": (
            "fake-clock",
            "        if (pattern) physics_clock::patternNext() = 0;\n",
            "",
        ),
        # The plan clock of the pad and the seed pin at the countdown start.
        "plan-clock-race-not-counted": (
            "fake-clock",
            "        planRace.fetch_add(1, relaxed);\n",
            "",
        ),
        "plan-clock-countdown-start-not-stored": (
            "fake-clock",
            "        countdownStartTick.store(\n"
            "            static_cast<std::int64_t>(physics_clock::fidelityTick().load(relaxed)));\n",
            "",
        ),
        "plan-clock-countdown-end-not-cleared": (
            "fake-clock",
            "        countdownStartTick.store(-1);\n",
            "",
        ),
        "plan-clock-frame-count-double": (
            "fake-clock",
            "            planFrames.fetch_add(1, relaxed);\n",
            "            planFrames.fetch_add(2, relaxed);\n",
        ),
        # The clock is on from the first planned frame, with a pattern and
        # with the measured plan: not before the first plan, not from the second.
        "plan-clock-ready-before-plan": (
            "fake-clock",
            "        const bool timed = lastValid;\n",
            "        const bool timed = lastValid;\n"
            "        planClockReady.store(true, relaxed);\n",
        ),
        "plan-clock-ready-after-second-plan": (
            "fake-clock",
            "            planClockReady.store(true, relaxed);\n",
            "            if (planFrames.load(relaxed) > 1) planClockReady.store(true, relaxed);\n",
        ),
        # Not only with a pattern, and not only without one.
        "plan-clock-needs-pattern": (
            "fake-clock",
            "            planClockReady.store(true, relaxed);\n",
            "            if (physics_clock::tickPattern()) planClockReady.store(true, relaxed);\n",
        ),
        "plan-clock-needs-measured-plan": (
            "fake-clock",
            "            planClockReady.store(true, relaxed);\n",
            "            if (!physics_clock::tickPattern()) planClockReady.store(true, relaxed);\n",
        ),
        # MS_FRAME_TICKS=0 plans no frame: the clock stays off there.
        "plan-clock-arms-without-a-plan": (
            "fake-clock",
            "        if (deathCamLogging())\n            logDeathCam();\n        return;\n    }\n"
            "    const auto globals = vm_read32(vm_read32(kGlobalVarsPointerSlot));\n",
            "        if (deathCamLogging())\n            logDeathCam();\n"
            "        planClockReady.store(true, relaxed);\n        return;\n    }\n"
            "    const auto globals = vm_read32(vm_read32(kGlobalVarsPointerSlot));\n",
        ),
        # The frame counter of the plan has a value with the measured plan too.
        "plan-clock-frames-only-with-pattern": (
            "fake-clock",
            "            planFrames.fetch_add(1, relaxed);\n",
            "            if (physics_clock::tickPattern()) planFrames.fetch_add(1, relaxed);\n",
        ),
        "plan-clock-needs-no-log": (
            "fake-clock",
            "    if (!planClockReady.load(relaxed) || !physics_clock::fidelityLogOn()) return -1;\n",
            "    if (!planClockReady.load(relaxed)) return -1;\n",
        ),
        "plan-clock-tick-before-first-race": (
            "fake-clock",
            "    out->race_tick = start < 0 && race > 0 ? tick : -1;\n",
            "    out->race_tick = start < 0 ? tick : -1;\n",
        ),
        "plan-clock-countdown-tick-off-by-one": (
            "fake-clock",
            "    out->countdown_tick = start < 0 ? -1 : tick - start;\n",
            "    out->countdown_tick = start < 0 ? -1 : tick - start + 1;\n",
        ),
        "plan-clock-frame-of-nothing": (
            "fake-clock",
            "    out->frame = static_cast<long long>(planFrames.load(relaxed));\n",
            "    out->frame = static_cast<long long>(planFrames.load(relaxed)) + planRace.load(relaxed);\n",
        ),
        # The seed pin at the countdown start.
        "rng-pin-words-swapped": (
            "clock",
            "    context->gpr[3] = kSeedPinBase & 0xFFFFFFFFull;\n"
            "    context->gpr[4] = kSeedPinBase >> 32;\n",
            "    context->gpr[3] = kSeedPinBase >> 32;\n"
            "    context->gpr[4] = kSeedPinBase & 0xFFFFFFFFull;\n",
        ),
        "rng-pin-other-seed": (
            "clock",
            "constexpr std::uint64_t kSeedPinBase = 79800000ull;\n",
            "constexpr std::uint64_t kSeedPinBase = 79800001ull;\n",
        ),
        # The TOC of the caller is not that of the game.
        "rng-pin-toc-of-caller": (
            "clock",
            "    context->gpr[2] = 0xE8A6C0ull;\n",
            "",
        ),
        "rng-pin-toc-not-restored": (
            "clock",
            "    context->gpr[2] = saved[0];\n",
            "",
        ),
        # The lifted caller reads its object through r3 after the call.
        "rng-pin-args-not-restored": (
            "clock",
            "    context->gpr[3] = saved[1];\n"
            "    context->gpr[4] = saved[2];\n"
            "    context->gpr[9] = saved[3];\n",
            "",
        ),
        "rng-pin-switch-ignored": (
            "clock",
            "            throw std::runtime_error(\"MS_RNG_PIN_AT_COUNTDOWN must be 0 or 1\");\n"
            "        return mode && std::strcmp(mode, \"0\") != 0;\n",
            "            throw std::runtime_error(\"MS_RNG_PIN_AT_COUNTDOWN must be 0 or 1\");\n"
            "        (void)mode;\n"
            "        return true;\n",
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
    # Mutants of the header. A copy of the native in the output directory
    # includes the mutated copy of the header that lies beside it.
    header = native.with_name("physics_clock.h")
    header_text = header.read_text(encoding="utf-8")
    for name, before, after in (
        # The cap: a frame above eight ticks keeps eight and drops the rest.
        ("whole-ticks-no-cap", "constexpr double limit = maxTicks * tick;",
         "constexpr double limit = 64 * tick;"),
        # MS_FRAME_TICKS=0 gives the measured T1 of the build without the fix.
        ("whole-ticks-switch-ignored",
         '        return mode ? std::strcmp(mode, "0") != 0 : enabled();\n',
         "        return enabled();\n"),
        # The sum of T1 follows the wall time: the partial tick carries.
        ("whole-ticks-drops-partial-tick", "    c.phase += remaining;\n", ""),
        # T1 is a whole multiple of the tick time.
        ("whole-ticks-frame-time-not-ticks",
         "    plan.frameUs = static_cast<std::int64_t>(plan.ticks) * tickUs;\n",
         "    plan.frameUs = static_cast<std::int64_t>(plan.ticks) * (tickUs + 1);\n"),
        ("whole-ticks-no-microsecond-carry",
         "    c.micro += plan.ticks * (tick / hz - tickUs);\n",
         "    c.micro += 0;\n"),
        ("whole-ticks-no-slack",
         "while (needed <= remaining + hz && plan.ticks < maxTicks)",
         "while (needed <= remaining && plan.ticks < maxTicks)"),
    ):
        assert header_text.count(before) == 1, name
        mutant = out / f"{name}.cpp"
        mutant.write_text(original, encoding="utf-8")
        (out / "physics_clock.h").write_text(header_text.replace(before, after), encoding="utf-8")
        try:
            failures, _, _ = check(mutant, "fake-clock", name)
        finally:
            (out / "physics_clock.h").unlink()
        assert any(failures), name
        rejected.append(name)
    # The physics fidelity test: MS_TICK_PATTERN and the lines of MS_FIDELITY_LOG.
    rejected.extend(fidelity_fixtures(out, env, compiler, msvc, native.parent))
    report = dict(
        commands=commands,
        cases=results,
        mutants=rejected,
        sources={
            str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in (native, header, fixture)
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
        "PASS native frame time: step mode of T1, countdown, countdown by the plan of "
        "MS_TICK_PATTERN, ticker words by the mode "
        f"step, three 1/30 s words with the time of T1 in seconds, base arm, T1 rate log, "
        "the grids of 60 Hz and 240 Hz with the time rate, whole ticks of T1 with "
        f"one clock for all, the fidelity fixtures of the tick pattern and the fidelity log, "
        "the plan clock of the pad and the seed pin at the countdown start, "
        f"and {len(rejected)} mutants"
    )


if __name__ == "__main__":
    main()
