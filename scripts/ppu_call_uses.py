#!/usr/bin/env python3
"""Which context fields can someone still read at a call or at a return?

Whole-program analysis for the register promotion pass, the second half of
ppu_call_effects.py. For each lifted PPU function there are two sets:

  uses     fields that the function, or a function that it reaches, may read
           before it writes them. The caller must store these before the call.
  returns  fields that a caller may read after the function returned.

The condition register counts as eight fields, one per 4-bit field: a compare
writes one of them. The volatile ones (0, 1, 5, 6 and 7) do not live across a
call by the ABI, and the analysis proves it per function where it can.

`mfcr` reads the eight fields. A function that saves the condition register at
its entry does it for the fields 2, 3 and 4; the volatile fields of such a read
do not count as a use by the function. Inside the function they do.

A read of an unknown form counts as a use. A write of an unknown form does not
count as a write. A call that receives the context in another way (an indirect
call, a system call, a helper) and a pinned function read each field except the
volatile condition fields. Least fixpoints over the call graph.

Options (the levels 2 and 3 of --register-promotion-uses): saves, the stack slot
of a saved register has no reader; abi, an indirect call and a system call read
only what the ABI passes. A direct call has no such rule: the title's compiler
keeps values in volatile registers across calls of functions that it knows. The
junk build (poison) fills each field that is not stored, so a wrong
assumption shows at once.

Idea (whole-program use/mod sets): K2XPC tools/ppurecomp/regs.cpp. Own code.
"""
import collections
import gc
import heapq
import re

import ppu_call_effects as fx

ANY_RE = fx.ANY_RE
PLAIN_WRITE_RE = re.compile(r'^\s*ctx->(' + fx.FIELD + r')\s*=(?!=)')
SAVE_RE = fx.SAVE_RE
CR_READ_RE = re.compile(r'\(ctx->cr >> (\d+)\) & [0-9]')
CR_WRITE_RE = re.compile(r'ctx->cr = \(ctx->cr & (?:~\((0xFu?) << (\d+)\)|0x([0-9A-Fa-f]{8})u)\) \| ')
CONDITIONAL_RE = re.compile(r'\b(if|else|for|while|do|switch|case|default)\b')
COND = tuple('cr#%d' % i for i in range(8))        # index: shift / 4, so 0 is the guest field 7
SOFT = tuple('cr~%d' % i for i in range(8))        # read by mfcr only
VOLATILE = (0, 1, 2, 6, 7)                         # guest fields 7, 6, 5, 1, 0
# What a callee can read by the ABI: the stack, the TOC, the arguments, and what the call itself uses.
ARGUMENTS = (['gpr[%d]' % i for i in range(1, 13)] + ['fpr[%d]' % i for i in range(1, 14)] + ['vr[%d]' % i for i in range(2, 14)]
             + ['lr', 'ctr', 'fpscr', 'vscr'])
STACK_SAVE_RE = re.compile(r'^\s*vm_write64\(ctx->gpr\[1\] \+ -?0x[0-9A-F]+, ctx->gpr\[(\d+)\]\);\s*$')
HOST_FREE = (['gpr[0]'] + ['gpr[%d]' % i for i in range(5, 13)] + ['fpr[0]'] + ['fpr[%d]' % i for i in range(5, 14)]
             + ['vr[0]', 'vr[1]'] + ['vr[%d]' % i for i in range(3, 20)] + ['ctr', 'xer', 'lr'])


class Bits:
    def __init__(self):
        self.index = {}; self.private = 0
        self.cond = [self.bit(f) for f in COND]
        self.soft = [self.bit(f) for f in SOFT]
        self.cond_all = sum(self.cond)
        self.soft_all = sum(self.soft)
        self.volatile = sum(self.cond[i] for i in VOLATILE) | self.soft_all

    def bit(self, field):
        return 1 << self.index.setdefault(field, len(self.index))

    def copy(self, number):
        """The host variable _cs_N. It is no context field: no call reads it."""
        self.private |= self.bit('_cs_' + number)
        return self.bit('_cs_' + number)

    def names(self, mask):
        return {f for f, i in self.index.items() if mask >> i & 1}


def statement(text, bits):
    """(reads, writes) of one statement. A read before the write of the same statement stays a read."""
    if 'ctx' not in text:
        return 0, 0
    reads = writes = 0
    certain = not CONDITIONAL_RE.search(text)
    rest = text
    if 'ctx->cr' in text:
        def write(m):
            nonlocal writes
            if m.group(2) is not None:
                fields = [int(m.group(2)) // 4]
            else:
                keep = int(m.group(3), 16)
                fields = [i for i in range(8) if not keep >> (4 * i) & 15]
            if certain:
                for i in fields:
                    writes |= bits.cond[i] | bits.soft[i]
            return ' '
        def read(m):
            nonlocal reads
            reads |= bits.cond[int(m.group(1)) // 4]
            return ' '
        rest = CR_READ_RE.sub(read, CR_WRITE_RE.sub(write, text))
        if re.search(r'ctx->cr\b', rest):
            # The whole word: mfcr, or a form that this pass does not know.
            if re.match(r'^\s*ctx->gpr\[\d+\] = ctx->cr;\s*$', rest):
                for i in range(8):
                    reads |= bits.soft[i] if i in VOLATILE else bits.cond[i]
            elif certain and re.match(r'^\s*ctx->cr =(?!=)', rest) and rest.count('ctx->cr') == 1:
                writes |= bits.cond_all | bits.soft_all
            else:
                reads |= bits.cond_all
                writes &= ~(bits.cond_all | bits.soft_all)
            rest = re.sub(r'ctx->cr\b', ' ', rest)
    m = PLAIN_WRITE_RE.match(rest) if certain else None
    if m:
        writes |= bits.bit(m.group(1))
        rest = rest[m.end():]
    for f in ANY_RE.findall(rest):
        if f not in fx.HOST:
            reads |= bits.bit(f)
    return reads, writes


def split(text):
    """Statements of a line at depth 0. The rest after the last semicolon is one more."""
    out = []; depth = start = 0
    for i, ch in enumerate(text):
        if ch in '([{': depth += 1
        elif ch in ')]}': depth -= 1
        elif ch == ';' and not depth:
            out.append(text[start:i + 1]); start = i + 1
    if text[start:].strip(): out.append(text[start:])
    return out


def line_items(text, bits, abi=False):
    """The line as a list of ('s', reads, writes) and ('c', callee or None). A copy is ('m', from, to)."""
    items = []
    if not fx.BARE_RE.search(text):
        for s in split(text):
            r, w = statement(s, bits)
            if r or w: items.append(('s', r, w))
        return items
    for s in split(text):
        if not fx.BARE_RE.search(s):
            r, w = statement(s, bits)
            if r or w: items.append(('s', r, w))
            continue
        m = re.match(r'^\s*(func_[0-9A-Fa-f]{8})\(ctx\);\s*$', s)
        if m: items.append(('c', m.group(1)))
        elif abi and re.match(r'^\s*(?:ps3_indirect_call|lv2_syscall)\(ctx\);\s*$', s): items.append(('c', fx.INDIRECT))
        elif re.match(r'^\s*DRAIN_TRAMPOLINE\(ctx\);\s*$', s) and items and items[-1][0] == 'c' and items[-1][1]: pass
        else:
            r, _ = statement(s, bits)
            if r: items.append(('s', r, 0))
            items.append(('c', None))
    return items


def parse(lines, bits, saves=False, abi=False, seen=None):
    """The lines of one body as (items, exits, successors), or None for an unknown form.

    exits: '' for a plain return, a function name for a tail call, None for an unknown target."""
    text = [fx.STR_RE.sub(' ', s) if ('"' in s or '/*' in s or '//' in s) else s for s in lines]
    labels = {}
    for k, s in enumerate(text):
        m = fx.LABEL_RE.match(s)
        if m: labels[m.group(1)] = k
        if fx.HARD_RE.search(s) or s.lstrip().startswith('#') or s.count('{') != s.count('}') or fx.OPEN_RE.search(s): return None
    ops = []; entry = True; copied = set()              # copied: registers that still hold the value of the entry
    for k, s in enumerate(text):
        if entry and SAVE_RE.match(s):
            if saves: copied.add(SAVE_RE.match(s).group(3))
            # The copy is a value of its own. It reads the register only when someone reads it after the restore,
            # for example a tail call. A plain return after the restore gives the caller what the caller had.
            n = SAVE_RE.match(s).group(3)
            ops.append(([('m', bits.bit('gpr[%s]' % n), bits.copy(n))], (), (k + 1,))); continue
        m = fx.REST_RE.match(s)
        if m and m.group(1) == m.group(2):
            ops.append(([('m', bits.copy(m.group(1)), bits.bit('gpr[%s]' % m.group(1)))], (), (k + 1,))); continue
        if s.strip(): entry = False
        if copied:
            m = STACK_SAVE_RE.match(s)
            if m and m.group(1) in copied:
                # The slot of a saved register. The restore comes from the copy at entry, so the slot has no reader.
                ops.append(([('s', bits.bit('gpr[1]'), 0)], (), (k + 1,))); continue
            if fx.LABEL_RE.match(s) or fx.RET_RE.search(s) or fx.GOTO_RE.search(s): copied = set()
            else: copied -= {f[4:-1] for f in fx.WRITE_RE.findall(s) if f.startswith('gpr[')}
        exits = []; tails = fx.TAIL_RE.findall(s); nret = len(fx.RET_RE.findall(s))
        if 'g_trampoline_fn' in s and len(tails) != s.count('g_trampoline_fn'): return None
        if tails and not nret: return None
        if nret:
            exits = [t if t.startswith('func_') else None for t in tails]
            if nret > len(tails): exits.append('')
        succ = []
        for g in fx.GOTO_RE.findall(s):
            if g not in labels: return None
            succ.append(labels[g])
        t = s.strip()
        if not (t.startswith('return') or t.startswith('goto ') or re.match(r'\{ g_trampoline_fn = [^;]*; return; \}$', t)): succ.append(k + 1)
        items = seen.get(s) if seen is not None else None
        if items is None:
            items = tuple(line_items(s, bits, abi))
            if seen is not None: seen[s] = items
        ops.append((items, tuple(exits), tuple(succ)))
    return ops


def before(live, item):
    """The live fields before a statement. 's': it reads and writes. 'm': it copies one value."""
    if item[0] == 'm': return live & ~item[2] | (item[1] if live & item[2] else 0)
    return live & ~item[2] | item[1]


class Program:
    def __init__(self, texts, pinned=frozenset(), saves=False, abi=False):
        self.bits = Bits(); self.ops = {}; self.pinned = pinned
        self.callers = collections.defaultdict(set); loose = set(); seen = {}         # seen: many lines occur often
        for text in texts:
            for name, body in fx.functions(text):
                ops = None if name in pinned else parse(body, self.bits, saves, abi, seen)
                self.ops[name] = ops
                if ops is None: loose.update(re.findall(r'\bfunc_[0-9A-Fa-f]{8}\b', '\n'.join(body)))
                for items, exits, _ in ops or ():
                    for it in items:
                        if it[0] == 'c' and it[1]: self.callers[it[1]].add(name)
                    for e in exits:
                        if e: self.callers[e].add(name)
        self.known = (1 << len(self.bits.index)) - 1 & ~self.bits.private
        self.unknown = self.known & ~self.bits.volatile      # an unknown reader
        self.uses = {f: (self.unknown if ops is None else 0) for f, ops in self.ops.items()}
        arguments = 0
        for f in ARGUMENTS: arguments |= self.bits.bit(f)
        self.uses[fx.INDIRECT] = arguments
        self._solve_uses()
        host = 0
        for f in HOST_FREE: host |= self.bits.bit(f)
        self.host = self.unknown & ~host
        self.returns = {f: (self.unknown if ops is None else self.host) for f, ops in self.ops.items()}
        # A body of an unknown form can read anything after its calls.
        for f in loose & self.returns.keys(): self.returns[f] = self.known
        self._solve_returns()

    def live(self, name, at_return, visit=None):
        """Backward liveness of one body. at_return(exit) gives the fields that live at an exit."""
        ops = self.ops[name]; n = len(ops); state = [0] * (n + 1); state[n] = at_return('')
        preds = collections.defaultdict(list)
        for k, (_, _, succ) in enumerate(ops):
            for s in succ: preds[s].append(k)
        work = list(range(n)); queued = [True] * n
        while work:
            k = work.pop(); queued[k] = False
            items, exits, succ = ops[k]; out = 0
            for s in succ: out |= state[s]
            for e in exits: out |= at_return(e)
            live = out
            for it in reversed(items):
                if it[0] != 'c': live = before(live, it)
                else: live |= self.uses.get(it[1], self.unknown) if it[1] else self.unknown
            if live != state[k]:
                state[k] = live
                for p in preds[k]:
                    if not queued[p]: queued[p] = True; work.append(p)
        if visit:
            for k, (items, exits, succ) in enumerate(ops):
                out = 0
                for s in succ: out |= state[s]
                for e in exits: out |= at_return(e)
                visit(k, items, exits, out)
        return state

    def _callees_first(self):
        """The bodies, each after the bodies that it calls (cycles: any order)."""
        out = []; seen = set()
        callees = {f: sorted({it[1] for items, _, _ in ops for it in items if it[0] == 'c' and it[1] in self.ops}
                             | {e for _, exits, _ in ops for e in exits if e in self.ops}) for f, ops in self.ops.items() if ops is not None}
        for f in callees:
            if f in seen: continue
            seen.add(f); stack = [(f, iter(callees[f]))]
            while stack:
                g, rest = stack[-1]
                for h in rest:
                    if h in callees and h not in seen: seen.add(h); stack.append((h, iter(callees[h]))); break
                else: out.append(g); stack.pop()
        return out

    def _solve_uses(self):
        order = self._callees_first(); rank = {f: i for i, f in enumerate(order)}
        work = list(range(len(order))); queued = set(order)
        while work:
            f = order[heapq.heappop(work)]; queued.discard(f)
            state = self.live(f, lambda e: 0 if e == '' else self.unknown if e is None else self.uses.get(e, self.unknown))
            new = (state[0] if state else 0) & ~self.bits.soft_all
            if new & ~self.uses[f]:
                self.uses[f] |= new
                for c in self.callers[f]:
                    if self.ops[c] is not None and c not in queued: queued.add(c); heapq.heappush(work, rank[c])

    def exit_live(self, name):
        def at(e):
            r = self.returns[name]
            if e == '': return r
            return r | (self.unknown if e is None else self.uses.get(e, self.unknown))
        return at

    def _calls(self, name, at_return):
        """For each call of a body, in a fixed order: (callee or None, live after the call)."""
        found = []
        def visit(k, items, exits, out):
            live = out
            for it in reversed(items):
                if it[0] != 'c': live = before(live, it)
                else:
                    found.append((it[1], live))
                    live |= self.uses.get(it[1], self.unknown) if it[1] else self.unknown
        self.live(name, at_return, visit)
        return found

    def _solve_returns(self):
        # Each bit of the liveness is a path question of its own. So the live set after a call is A | (R & B), with R the live
        # set at the return of this body. Two passes, with R = 0 and with all bits, give A and B for every later R.
        edges = {}; everywhere = 0
        for f, ops in self.ops.items():
            if ops is None: continue
            tail = lambda e: 0 if e == '' else self.unknown if e is None else self.uses.get(e, self.unknown)
            least = self._calls(f, tail); most = self._calls(f, lambda e: self.known)
            both = collections.defaultdict(lambda: [0, 0])
            for (g, a), (_, b) in zip(least, most):
                pair = both[None if g == fx.INDIRECT else g]; pair[0] |= a; pair[1] |= b
            for _, exits, _ in ops:
                for e in exits:
                    if e != '': both[e][1] |= self.known             # the caller of f reads the result of the tail call
            edges[f] = [(g, a & ~self.bits.private, b & ~self.bits.private) for g, (a, b) in both.items()]
        work = collections.deque(edges); queued = set(work)
        def add(f, mask):
            if f in self.returns and mask & ~self.returns[f]:
                self.returns[f] |= mask
                if f in edges and f not in queued: queued.add(f); work.append(f)
        while work:
            f = work.popleft(); queued.discard(f); r = self.returns[f]; anyone = 0
            for g, a, b in edges[f]:
                if g is None: anyone |= a | r & b
                else: add(g, a | r & b)
            if anyone & ~everywhere:
                everywhere |= anyone
                for g in self.returns: add(g, everywhere)
        self.everywhere = everywhere

    def plan(self, name):
        """What the promotion pass needs for one body, or None for a body of an unknown form.

        (calls, exits, end): calls[line] = (read by the callee, read after the call), exits[line] = read
        after the function left on this line, end = the same for the end of the body. All are bit masks."""
        if self.ops.get(name) is None:
            return None
        calls = {}; exits_of = {}; at = self.exit_live(name)
        def visit(k, items, exits, out):
            here = [i for i, it in enumerate(items) if it[0] == 'c']
            if exits:
                mask = 0
                for e in exits: mask |= at(e)
                exits_of[k] = mask
            if not here: return
            if here[-1] - here[0] != len(here) - 1: calls[k] = None; return     # a statement between two calls
            after = out
            for it in reversed(items[here[-1] + 1:]): after = before(after, it)
            use = 0
            for i in here: use |= self.uses.get(items[i][1], self.unknown) if items[i][1] else self.unknown
            calls[k] = (use, after)
        self.live(name, at, visit)
        return calls, exits_of, at('')


class Plans:
    """The plans of each function, small enough to hand to the worker processes."""
    def __init__(self, texts, pinned=frozenset(), saves=False, abi=False, poison=False):
        self.poison = poison
        collect = gc.isenabled(); gc.disable()                # millions of small tuples, no cycles
        try: program = Program(texts, pinned, saves, abi)
        finally: collect and gc.enable()
        self.fields = [f if '#' not in f and '~' not in f else 'cr' for f in program.bits.index]
        self.plans = {name: program.plan(name) for name in program.ops}

    def names(self, mask):
        return {f for i, f in enumerate(self.fields) if mask >> i & 1}
