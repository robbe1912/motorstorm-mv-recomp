#!/usr/bin/env python3
"""Which context fields can a call to each lifted PPU function change?

Whole-program analysis for the register promotion pass. For each function the
summary is (mod, delta): `mod` holds the fields that may differ from their entry
value when the call and its trampoline chain are over; `delta` is the constant
change of the stack pointer, or None when it is not a proven constant.

A field is unchanged when every way out leaves the entry value in it: it was
never written, or the last write is the restore from the _cs_N copy that the
lifter takes at entry. Least fixpoint over the call graph; a function without a
summary yet does not return yet. Anything else that receives the context
(indirect calls, system calls, helpers), a pinned function and a function of an
unknown form changes every field.

Idea (whole-program use/mod sets): K2XPC tools/ppurecomp/regs.cpp. Own code.
"""
import collections, re, sys, time
from pathlib import Path

FIELD = r'(?:[A-Za-z_][A-Za-z_0-9]*(?:\[\d+\])?)'
WRITE_RE = re.compile(r'ctx->(' + FIELD + r')(?:\.[A-Za-z_][A-Za-z_0-9]*|\[[^\]]*\])*\s*(?:\+\+|--|(?:[+\-*/%&|^]|<<|>>)?=(?!=))')
ADDR_RE = re.compile(r'&\s*ctx->(' + FIELD + r')')
ANY_RE = re.compile(r'ctx->(' + FIELD + r')')
OPEN_RE = re.compile(r'ctx->(?:gpr|fpr|vr)(?!\[\d+\])')
BARE_RE = re.compile(r'\bctx\b(?!\s*->)')
CALL_RE = re.compile(r'\b(func_[0-9A-F]{8})\(ctx\);\s*DRAIN_TRAMPOLINE\(ctx\);')
TAIL_RE = re.compile(r'g_trampoline_fn\s*=\s*(?:\(void\s*\(\*\)\(void\*\)\)\s*)?(\w+)\s*;')
SAVE_RE = re.compile(r'^\s*uint64_t (_cs_(\d+)) = ctx->gpr\[(\d+)\];\s*$')
REST_RE = re.compile(r'^\s*ctx->gpr\[(\d+)\] = _cs_(\d+);\s*$')
R1A_RE = re.compile(r'ctx->gpr\[1\] \+= (-?0x[0-9A-F]+);\s*$')
R1B_RE = re.compile(r'^\s*ctx->gpr\[1\] = ctx->gpr\[1\] \+ \(int64_t\)\((-?0x[0-9A-F]+)\);\s*$')
LABEL_RE = re.compile(r'^\s*([A-Za-z_]\w*):\s*$')
GOTO_RE = re.compile(r'\bgoto\s+(\w+)\s*;')
HARD_RE = re.compile(r'\b(try|catch|throw|setjmp|longjmp|break|continue)\b')
STR_RE = re.compile(r'"(?:\\.|[^"\\])*"|/\*.*?\*/|//[^\n]*')
RET_RE = re.compile(r'\breturn\b')
INDIRECT_RE = re.compile(r'\bps3_indirect_call\(ctx\);\s*DRAIN_TRAMPOLINE\(ctx\);')
INDIRECT = '?'                                      # the callee of an indirect call that follows the ABI
# What the ABI lets a callee change (the TOC register too: the target can be in another module).
VOLATILE = (['gpr[%d]' % i for i in (0, *range(2, 13))] + ['fpr[%d]' % i for i in range(14)] + ['vr[%d]' % i for i in range(20)]
            + ['cr', 'lr', 'ctr', 'xer', 'fpscr', 'vscr'])
HOST = {'reserve_addr', 'reserve_value', 'reserve_valid'}
R1 = 'gpr[1]'


class Names:
    def __init__(self): self.i = {}
    def bit(self, f): return 1 << self.i.setdefault(f, len(self.i))


def parse(lines, names, abi=False):
    """Return the operations of one function, or None for an unknown form.

    ops[k] = (kill mask, restore mask, r1 step or None or 'bad', callees or None for unknown,
              exits: list of tail names / '' for plain return / None unknown, successors)"""
    n = len(lines); labels = {}; ops = []; saves = set(); entry = True
    text = [STR_RE.sub(' ', s) if ('"' in s or '/*' in s or '//' in s) else s for s in lines]
    for k, s in enumerate(text):
        m = LABEL_RE.match(s)
        if m: labels[m.group(1)] = k
        if HARD_RE.search(s) or s.lstrip().startswith('#') or s.count('{') != s.count('}'): return None
    for k, s in enumerate(text):
        m = SAVE_RE.match(s)
        if m:
            if not entry or m.group(2) != m.group(3): return None
            saves.add(int(m.group(2))); ops.append((0, 0, 0, (), (), (k + 1,))); continue
        if s.strip(): entry = False
        kill = rest = 0; step = 0; callees = ()
        m = REST_RE.match(s)
        if m and m.group(1) == m.group(2) and int(m.group(1)) in saves: rest = names.bit('gpr[%s]' % m.group(1))
        elif 'ctx' in s:
            if OPEN_RE.search(s): return None
            w = set(WRITE_RE.findall(s)) | set(ADDR_RE.findall(s))
            if R1 in w:
                m = R1B_RE.match(s) or (R1A_RE.search(s) if s.count('ctx->gpr[1] ') >= 1 and len(re.findall(r'ctx->gpr\[1\]\s*(?:[+\-*/&|^]?=)(?!=)', s)) == 1 else None)
                step = int(m.group(1), 16) if m and not re.search(r'\bif\b', s) else 'bad'
                w.discard(R1)
            for f in w - HOST: kill |= names.bit(f)
        calls = CALL_RE.findall(s)
        left = CALL_RE.sub(' ', s)
        if abi and INDIRECT_RE.search(left):
            calls.append(INDIRECT); left = INDIRECT_RE.sub(' ', left)
        unknown = bool(BARE_RE.search(left))
        callees = None if unknown else tuple(calls)
        exits = []; tails = TAIL_RE.findall(s); nret = len(RET_RE.findall(s))
        if 'g_trampoline_fn' in s and len(tails) != s.count('g_trampoline_fn'): return None
        if nret:
            exits = [t if t.startswith('func_') else None for t in tails]
            if unknown: exits.append(None)
            elif nret > len(tails): exits.append('')
        elif tails: return None
        t = s.strip(); succ = []
        gotos = GOTO_RE.findall(s)
        for g in gotos:
            if g not in labels: return None
            succ.append(labels[g])
        plain_ret = t.startswith('return') or re.match(r'\{ g_trampoline_fn = [^;]*; return; \}$', t)
        plain_goto = t.startswith('goto ')
        if not (plain_ret or plain_goto): succ.append(k + 1)
        ops.append((kill, rest, step, callees, tuple(exits), tuple(succ)))
    return ops


ALL = -1
BAD = 'bad'


def solve(ops, mods):
    """One pass over a function with the current summaries. Returns a summary or None (no way out yet)."""
    n = len(ops); state = [None] * (n + 1); state[0] = (0, 0); work = [0]; out = None
    def join(a, b):
        if a is None: return b
        return (a[0] | b[0], a[1] if a[1] == b[1] else BAD)
    while work:
        k = work.pop()
        if k >= n: continue
        mod, off = state[k]; kill, rest, step, callees, exits, succ = ops[k]
        mod |= kill
        if step == BAD: off = BAD
        elif off != BAD: off += step
        if callees is None: mod = ALL; off = BAD
        else:
            dead = False
            for c in callees:
                m = mods.get(c, (ALL, BAD))
                if m is None: dead = True; break
                mod |= m[0]; off = BAD if BAD in (off, m[1]) else off + m[1]
            if dead: continue
        if rest: mod &= ~rest
        for e in exits:
            if e == '': out = join(out, (mod, off))
            elif e is None: out = join(out, (ALL, BAD))
            else:
                m = mods.get(e, (ALL, BAD))
                if m is not None: out = join(out, (mod | m[0], BAD if BAD in (off, m[1]) else off + m[1]))
        for t in succ:
            new = join(state[t], (mod, off))
            if new != state[t]: state[t] = new; work.append(t)
    if state[n] is not None: out = join(out, state[n])
    return out


def functions(text):
    lines = text.split('\n'); k = 0; n = len(lines)
    while k < n:
        if lines[k].startswith('void func_') and lines[k].rstrip().endswith('{'):
            e = k + 1
            while e < n and lines[e].rstrip() != '}': e += 1
            yield lines[k].split('(')[0].split()[1], lines[k + 1:e]
            k = e
        k += 1


def analyse(units, pinned=frozenset(), names=None, abi=False):
    names = names or Names(); prog = {}; users = collections.defaultdict(set); forms = 0
    for u in units:
        for name, body in functions(u):
            ops = None if name in pinned else parse(body, names, abi)
            prog[name] = ops
            if ops is None: forms += 1; continue
            for o in ops:
                for c in (o[3] or ()): users[c].add(name)
                for c in o[4]:
                    if c: users[c].add(name)
    mods = {f: ((ALL, BAD) if ops is None else None) for f, ops in prog.items()}
    if abi: mods[INDIRECT] = (sum(names.bit(f) for f in VOLATILE), 0)
    work = collections.deque(f for f, ops in prog.items() if ops is not None); queued = set(work); steps = 0
    while work:
        f = work.popleft(); queued.discard(f); steps += 1
        new = solve(prog[f], mods)
        if new != mods[f]:
            mods[f] = new
            for u in users[f]:
                if prog[u] is not None and u not in queued: queued.add(u); work.append(u)
    return mods, names, prog, forms, steps


def call_effects(texts, pinned=frozenset(), abi=False):
    """name -> None (a call can change every field) or the fields that it can change.

    abi: an indirect call changes the volatile registers of the ABI only; its summary has the name '?'."""
    mods, names, prog, _, _ = analyse(texts, pinned, abi=abi)
    fields = list(names.i)
    out = {}
    for name, summary in mods.items():
        if summary is None or summary[0] < 0:
            out[name] = None
            continue
        changed = {f for i, f in enumerate(fields) if summary[0] >> i & 1}
        if summary[1] != 0:
            changed.add(R1)
        out[name] = frozenset(changed)
    return out
