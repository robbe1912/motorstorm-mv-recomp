#!/usr/bin/env python3
"""Transcribe one SPU function into C calls of the interpreter's own helpers.

Usage: python scripts/spu/transcribe_spu_leaf.py <image.pic> <base_ls> <begin_ls> <end_ls> <out.inc> <prefix> <fn_prefix>
Rules (the run stops when a rule fails; then transcribe by hand):
  - the extent holds straight-line code with exactly one backward conditional branch to the
    entry (the loop). That branch becomes a do/while in the kernel run function;
  - the exit is one `bi` register instruction; later words of the extent never execute;
  - each instruction maps through the table below. The table names the helper that the
    interpreter calls for the same opcode (vendor/ps3recomp/runtime/spu/spu_interp.c).
Operand order of RRR opcodes (selb, shufb, fma, fnms): the disassembler prints
$rc, $ra, $rb, $rt and the interpreter computes gpr[rc] = helper(gpr[ra], gpr[rb], gpr[rt]).
"""
import hashlib
import re
import struct
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / 'vendor/ps3recomp/tools'))
import spu_disasm  # noqa: E402

pic, base, begin, end, out, prefix, fn = sys.argv[1:8]
base, begin, end = int(base, 16), int(begin, 16), int(end, 16)
data = Path(pic).read_bytes()
assert data[:4] == b'\x7fELF' and data[4] == 1 and data[5] == 2, 'expect ELF32 big-endian'
e_phoff, = struct.unpack_from('>I', data, 0x1C)
e_phentsize, e_phnum = struct.unpack_from('>HH', data, 0x2A)


def file_offset(a):
    for i in range(e_phnum):
        p_type, p_offset, p_vaddr, _, p_filesz, _, _, _ = struct.unpack_from('>8I', data, e_phoff + i * e_phentsize)
        if p_type == 1 and p_vaddr <= a - base < p_vaddr + p_filesz:
            return p_offset + (a - base) - p_vaddr
    raise SystemExit(f'LS 0x{a:05X} is outside the PT_LOAD segments')


insns = spu_disasm.disassemble_spu(data[file_offset(begin):file_offset(end - 4) + 4], begin)
assert insns[-1].addr == end - 4

REG = re.compile(r'^\$r(\d+)$')
MEM = re.compile(r'^(-?(?:0x[0-9A-Fa-f]+|\d+))\(\$r(\d+)\)$')
IMM = re.compile(r'^-?(?:0x[0-9A-Fa-f]+|\d+)$')
RR = {'cgt': 'spu_cgt', 'clgt': 'spu_clgt', 'ceq': 'spu_ceq', 'fm': 'spu_fm', 'fa': 'spu_fa',
      'fs': 'spu_fs', 'fi': 'spu_fi', 'fcmgt': 'spu_fcmgt', 'fcmeq': 'spu_fcmeq', 'and': 'spu_and',
      'or': 'spu_or', 'xor': 'spu_xor', 'shlqby': 'spu_shlqby', 'rotqby': 'spu_rotqby'}
RRR = {'selb': 'spu_selb', 'shufb': 'spu_shufb', 'fma': 'spu_fma', 'fnms': 'spu_fnms', 'fms': 'spu_fms'}
RI = {'ai': 'spu_ai', 'ori': 'spu_ori', 'ceqi': 'spu_ceqi', 'cgti': 'spu_cgti', 'shlqbyi': 'spu_shlqbyi',
      'rotqbyi': 'spu_rotqbyi', 'cwd': 'spu_cwd'}
R1 = {'frest': 'spu_frest', 'frsqest': 'spu_frsqest'}
PURE_I = {'ilhu': 'spu_ilhu', 'il': 'spu_il', 'ila': 'spu_ila'}
MOD_I = {'iohl': 'spu_iohl'}
MEMOPS = {'lqd': 'spu_ls_read128', 'stqd': 'spu_ls_write128'}
NOOP = {'lnop', 'nop', 'hbr', 'hbra', 'hbrr', 'sync', 'dsync'}
LOOPS = {'brz': '== 0u', 'brnz': '!= 0u'}
CONTROL = ('br', 'bra', 'brsl', 'brasl', 'bisl', 'bisled', 'iret', 'brhz', 'brhnz',
           'biz', 'binz', 'bihz', 'bihnz')


def reg(tok):
    m = REG.match(tok)
    assert m, f'not a register operand: {tok}'
    return int(m.group(1))


def imm(tok):
    assert IMM.match(tok), f'not an immediate operand: {tok}'
    return f'{int(tok, 0)}u' if int(tok, 0) >= 0 else f'({int(tok, 0)})'


def split(ins):
    return [t.strip() for t in ins.operands.split(',')] if ins.operands else []


def statement(ins):
    """C statement of one non-control instruction, or None for a no-op."""
    m, ops = ins.mnemonic, split(ins)
    note = f' /* 0x{ins.addr:05X} {m} {ins.operands} */'
    if m in NOOP:
        return None
    if m in RR:
        return f'g[{reg(ops[0])}] = {RR[m]}(g[{reg(ops[1])}], g[{reg(ops[2])}]);{note}'
    if m in RRR:
        return f'g[{reg(ops[0])}] = {RRR[m]}(g[{reg(ops[1])}], g[{reg(ops[2])}], g[{reg(ops[3])}]);{note}'
    if m in RI:
        return f'g[{reg(ops[0])}] = {RI[m]}(g[{reg(ops[1])}], {imm(ops[2])});{note}'
    if m in R1:
        assert reg(ops[2]) == 0, f'{m} expects $r0 as third operand at 0x{ins.addr:05X}'
        return f'g[{reg(ops[0])}] = {R1[m]}(g[{reg(ops[1])}]);{note}'
    if m in PURE_I:
        return f'g[{reg(ops[0])}] = {PURE_I[m]}({imm(ops[1])});{note}'
    if m in MOD_I:
        return f'g[{reg(ops[0])}] = {MOD_I[m]}(g[{reg(ops[0])}], {imm(ops[1])});{note}'
    mm = MEM.match(ops[1]) if len(ops) == 2 else None
    if m in MEMOPS and mm:
        addr = f'g[{int(mm.group(2))}]._u32[0] + (uint32_t)({mm.group(1)})'
        if m == 'lqd':
            return f'g[{reg(ops[0])}] = {MEMOPS[m]}(c, {addr});{note}'
        return f'{MEMOPS[m]}(c, {addr}, g[{reg(ops[0])}]);{note}'
    raise SystemExit(f'0x{ins.addr:05X}: no table entry for {m} {ins.operands}; transcribe by hand')


# Control flow: one backward conditional branch to the entry, one bi at the end.
loops = [i for i, ins in enumerate(insns) if ins.mnemonic in LOOPS]
assert len(loops) == 1, f'expected exactly one loop branch, found {len(loops)}'
loop = insns[loops[0]]
assert int(split(loop)[1], 0) == begin, f'loop branch target is not the entry 0x{begin:05X}'
loop_reg = reg(split(loop)[0])
loop_cond = LOOPS[loop.mnemonic]
body = insns[:loops[0] + 1]
tail = insns[loops[0] + 1:]
exits = [i for i, ins in enumerate(tail) if ins.mnemonic == 'bi']
assert len(exits) == 1, 'exit must be exactly one bi'
exit_index = exits[0]
exit_ins = tail[exit_index]
assert reg(split(exit_ins)[0]) == 0, 'exit must be bi $r0 (link register)'
exit_code = tail[:exit_index]
never = tail[exit_index + 1:]
assert all(ins.mnemonic not in CONTROL for ins in body if ins is not loop), 'unexpected control flow in the loop body'
assert all(ins.mnemonic not in CONTROL for ins in exit_code), 'unexpected control flow in the exit'
assert all(ins.mnemonic in NOOP for ins in never), 'executable code after bi'
loop_steps = len(body)              # loop head..branch word inclusive, one guest step each
exit_steps = len(exit_code) + 1     # exit words plus the bi

lines = [f'/* Generated by scripts/spu/transcribe_spu_leaf.py from image sha256 {hashlib.sha256(data).hexdigest()}; do not edit.',
         f' * Review every line against the disassembly of LS [0x{begin:05X},0x{end:05X}). */',
         f'#define {prefix}_LOOP_REGISTER {loop_reg}u',
         f'#define {prefix}_LOOP_STEPS {loop_steps}u',
         f'#define {prefix}_EXIT_STEPS {exit_steps}u',
         f'#define {prefix}_LAST_PC 0x{exit_ins.addr:05X}u',
         f'#define {prefix}_LOOP_CONDITION (c->gpr[{loop_reg}]._u32[0] {loop_cond})',
         '',
         f'/* Loop body: LS 0x{begin:05X}..0x{loop.addr:05X}, {loop_steps} guest steps per iteration. */',
         f'static void {fn}_iteration(spu_context* c) {{',
         '    u128* g = c->gpr;',
         '    (void)g;']
for ins in body:
    if ins is loop:
        lines.append(f'    /* 0x{ins.addr:05X} {ins.mnemonic} {ins.operands}: do/while of {fn}_run */')
        continue
    s = statement(ins)
    lines.append(f'    /* 0x{ins.addr:05X} {ins.mnemonic} */' if s is None else '    ' + s)
lines += ['}',
          '',
          f'/* Exit: LS 0x{exit_code[0].addr:05X}..0x{exit_ins.addr:05X}, {exit_steps} guest steps. */',
          f'static void {fn}_exit(spu_context* c) {{',
          '    u128* g = c->gpr;',
          '    (void)g;']
for ins in exit_code:
    s = statement(ins)
    lines.append(f'    /* 0x{ins.addr:05X} {ins.mnemonic} */' if s is None else '    ' + s)
lines += [f'    /* 0x{exit_ins.addr:05X} bi {exit_ins.operands}: the caller sets pc = gpr[0]._u32[0] & 0x3FFFC */',
          '}']
if never:
    lines += ['', '/* Never executed words of the extent: '
              + ', '.join(f'0x{ins.addr:05X} {ins.mnemonic}' for ins in never) + ' */']
Path(out).write_text('\n'.join(lines) + '\n', encoding='utf-8')
print(f'{prefix}: LS [0x{begin:05X},0x{end:05X}) {len(insns)} words -> {out}')
print(f'{prefix}: loop body 0x{begin:05X}..0x{loop.addr:05X} = {loop_steps} steps, '
      f'exit 0x{exit_code[0].addr:05X}..0x{exit_ins.addr:05X} = {exit_steps} steps, never executed: {len(never)}')
