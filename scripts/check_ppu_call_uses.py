#!/usr/bin/env python3
"""Check the call uses of the register promotion pass.

scripts/ppu_call_uses.py finds the context fields that someone can still read
at a call and at a return. The promotion pass then stores only these fields.

The check generates programs of functions that call each other (the generator
of check_ppu_call_effects.py, with compares of one condition field, mfcr and
mtcrf). The original form and the promoted form of each program must give the
same memory, the same state at each indirect call and the same result. The
volatile condition fields are outside the comparison at an indirect call, and
the volatile registers at the end: the ABI gives them no value there. Controls
put one bug class back into the analysis or into the pass; each must fail.

Exit 0: each part passes. The functions are synthetic. No game file is read.
"""
import importlib.util
import random
import re
import sys
import tempfile
from pathlib import Path

import check_ppu_call_effects as base
import ppu_call_effects as effects
import ppu_call_uses as uses
import ppu_register_promotion as promotion
from check_ppu_register_promotion import changed, compile_and_run, toolchain

ROOT = Path(__file__).resolve().parents[1]
SEEDS = range(141, 147)
FUNCTIONS, INPUTS = base.FUNCTIONS, base.INPUTS

UNITS = '''
void func_00000001(ppu_context* ctx) {
        uint64_t _cs_31 = ctx->gpr[31];
        ctx->gpr[31] = ctx->gpr[3] | ctx->gpr[3];
        ctx->lr = 0x00000010; func_00000002(ctx); DRAIN_TRAMPOLINE(ctx);
        COMPARE(3, 28)
        if (((ctx->cr >> 28) & 2)) goto loc_1;
        ctx->gpr[3] = ctx->gpr[31];
loc_1:
        ctx->gpr[31] = _cs_31;
        return;
}
void func_00000002(ppu_context* ctx) {
        ctx->gpr[4] = ctx->gpr[3] + ctx->gpr[9];
        return;
}
void func_00000003(ppu_context* ctx) {
        if (((ctx->cr >> 0) & 2)) { g_trampoline_fn = (void(*)(void*))func_00000002; return; }
        return;
}
void func_00000004(ppu_context* ctx) {
        ctx->gpr[12] = ctx->cr;
        COMPARE(5, 16)
        return;
}
void func_00000005(ppu_context* ctx) {
        if (ctx->gpr[6]) ctx->gpr[7] = 1;
        ctx->gpr[8] = ctx->gpr[7];
        return;
}
'''
UNKNOWN = '''
void func_00000006(ppu_context* ctx) {
        while (ctx->gpr[3]) {
        ctx->lr = 0x00000010; func_00000002(ctx); DRAIN_TRAMPOLINE(ctx);
        break;
        }
        return;
}
'''
# Pairs of a caller and a callee for the rules that a random program seldom needs. Empty bodies follow.
CASES = '''
void func_00000000(ppu_context* ctx) {
        COMPARE(3, 12)
        ctx->lr = 0x00000010; func_00000001(ctx); DRAIN_TRAMPOLINE(ctx);
        ctx->cr = (uint32_t)(ctx->gpr[4] >> 3);
        return;
}
void func_00000001(ppu_context* ctx) {
        ctx->gpr[5] = ctx->cr;
        ctx->gpr[3] = ctx->gpr[5] & 0xFFF000;
        return;
}
void func_00000002(ppu_context* ctx) {
        COMPARE(3, 12)
        ctx->lr = 0x00000010; func_00000003(ctx); DRAIN_TRAMPOLINE(ctx);
        ctx->cr = (uint32_t)(ctx->gpr[4] >> 3);
        return;
}
void func_00000003(ppu_context* ctx) {
        COMPARE(4, 16)
        if (((ctx->cr >> 12) & 8)) goto loc_3;
        ctx->gpr[3] = ctx->gpr[4];
loc_3:
        return;
}
void func_00000004(ppu_context* ctx) {
        ctx->gpr[5] = ctx->gpr[3] + ctx->gpr[4];
        ctx->lr = 0x00000010; func_00000005(ctx); DRAIN_TRAMPOLINE(ctx);
        return;
}
void func_00000005(ppu_context* ctx) {
        if (ctx->gpr[4] & 4) ctx->gpr[5] = 9;
        ctx->gpr[3] = ctx->gpr[5];
        return;
}
void func_00000006(ppu_context* ctx) {
        uint64_t _cs_31 = ctx->gpr[31];
        if (((ctx->cr >> 12) & 2)) goto loc_6;
        ctx->gpr[31] = ctx->gpr[3];
        goto loc_7;
loc_6:
        ctx->gpr[31] = ctx->gpr[4];
        ctx->gpr[4] = ctx->gpr[31];
        ctx->gpr[31] = _cs_31;
loc_7:
        return;
}
'''
EXPECTED = {1: 'gpr[3] gpr[9]', 2: 'gpr[3] gpr[9]', 3: 'cr#0 gpr[3] gpr[9]', 4: 'cr#3 cr#4 cr#5 gpr[5]', 5: 'gpr[6] gpr[7]'}


def compare(register, shift):
    return ('{ int64_t a = (int64_t)ctx->gpr[%d]; int64_t b = (int64_t)0; uint32_t cr_val = (a < b) ? 8 : (a > b) ? 4 : 2; '
            'ctx->cr = (ctx->cr & ~(0xFu << %d)) | (cr_val << %d); }' % (register, shift, shift))


def expand(text):
    return re.sub(r'COMPARE\((\d+), (\d+)\)', lambda m: compare(int(m[1]), int(m[2])), text)


USES = {
    'copy_not_read': (("(item[1] if live & item[2] else 0)", "0"),),
    'callee_reads': (("            for i in here: use |= self.uses.get(items[i][1], self.unknown) if items[i][1] else self.unknown\n", ""),),
    'read_after_call': (("            for it in reversed(items[here[-1] + 1:]): after = before(after, it)\n", "            after = 0\n"),),
    'tail_reads': (("            return r | (self.unknown if e is None else self.uses.get(e, self.unknown))\n", "            return r\n"),),
    'conditional_write': (("    certain = not CONDITIONAL_RE.search(text)\n", "    certain = True\n"),
                          ("r'^\\s*ctx->(' + fx.FIELD", "r'^\\s*(?:if \\(.*?\\) )?ctx->(' + fx.FIELD")),
    'compare_writes_all': (("                    writes |= bits.cond[i] | bits.soft[i]\n", "                    writes |= bits.cond_all\n"),),
    'indirect_reads': (("        self.unknown = self.known & ~self.bits.volatile ", "        self.unknown = 0 "),),
    'caller_reads': (("                else: add(g, a | r & b)\n", "                else: pass\n"),),
    'mfcr': (("                    reads |= bits.soft[i] if i in VOLATILE else bits.cond[i]\n", "                    pass\n"),),
}
PASS = {
    'restore_after_store': (("            saved -= needed(dirty_in[k] | writes[k], stores)\n", ""),),
    'restore_after_callee': (("            saved -= changed_ or set()\n", ""),),
    'restore_on_one_path': (("entry_in[target] & held\n", "entry_in[target] | held\n"),),
    'kept_lost': (("            if kinds[k] == 'escape' and not kept(k) <= dirty_in[k + 1]:\n", "            if False:\n"),),
    'reload_over_kept': (("            stores = use | (after_ if changed_ is None else after_ & changed_)\n", "            stores = use\n"),),
}


def program(rng):
    """The generator of the call effects check with the condition forms of the lifter."""
    lines = []
    for line in base.program(rng).split('\n'):
        m = re.match(r'^        ctx->cr = \(uint32_t\)\(ctx->gpr\[(\d+)\]', line)
        shift = rng.randrange(0, 29, 4)
        if m and rng.random() < 0.85:
            lines.append('        ' + compare(int(m[1]), shift))
            if rng.random() < 0.3:
                r = rng.choice([0, *range(3, 13), *range(24, 32)])
                lines.append('        ctx->gpr[%d] = ctx->cr;' % r)
                lines.append('        ctx->gpr[%d] = ctx->gpr[%d] & 0x%X;' % (r, r, 0xFFF000 | 15 << shift))
        elif m and rng.random() < 0.5:
            lines.append('        ctx->cr = (ctx->cr & 0x%08Xu) | ((uint32_t)ctx->gpr[%s] & 0x%Xu);'
                         % (0xFFFFFFFF & ~(15 << shift), m[1], 15 << shift))
        else:
            lines.append(line)
            m = re.match(r'^        ctx->gpr\[(\d+)\] = (ctx->gpr\[\d+\]) [-+^|]', line)
            if m and rng.random() < 0.1:
                lines.append('        if (%s & 4) ctx->gpr[%s] = 9;' % (m[2], m[1]))
    return '\n'.join(lines)


PRELUDE = (base.PRELUDE
           .replace('mix(c->cr); mix(c->lr); mix(c->ctr); }', 'mix(c->cr & 0xFFF000u); mix(c->lr); mix(c->ctr); }\n'
                    'static void observe_end(const ppu_context* c) { for (int i = 1; i < 32; i++) if (i < 5 || i > 12) mix(c->gpr[i]); mix(c->cr & 0xFFF000u); }')
           # The analysis assumes that no target of an indirect call reads a volatile condition field at its entry.
           .replace('ps3_indirect_call(ppu_context* c) { ', 'ps3_indirect_call(ppu_context* c) { c->cr &= 0xFFF000u; ')
           .replace('DRAIN_TRAMPOLINE(&c); observe(&c);', 'DRAIN_TRAMPOLINE(&c); observe_end(&c);'))
# By the ABI the callee of an indirect call reads its arguments. The slots of the saved registers (bit 60) have no reader.
PRELUDE_ABI = (PRELUDE.replace('{ for (int i = 0; i < 32; i++) mix(c->gpr[i]); mix(c->cr & 0xFFF000u); mix(c->lr)', '{ for (int i = 1; i < 13; i++) mix(c->gpr[i]); mix(c->lr)')
               .replace('vm_write64(uint64_t ea, uint64_t v) { ', 'vm_write64(uint64_t ea, uint64_t v) { if (ea >> 60 & 1) return; ')
               .replace('    t[f](&c); DRAIN_TRAMPOLINE(&c);', '    c.gpr[1] = 0x100000 + (c.gpr[1] & 0xFF0);\n    t[f](&c); DRAIN_TRAMPOLINE(&c);'))


def conform(unit):
    """The same program with functions that follow the ABI: a function changes only the nonvolatile
    registers that it saves, restores them on each way out, and reads no value the ABI does not give it."""
    out = []
    for body in re.split(r'(?=^void func_)', unit, flags=re.M):
        if not body.startswith('void func_'):
            out.append(body); continue
        saved = re.findall(r'uint64_t _cs_(\d+) =', body)
        body = re.sub(r'ctx->gpr\[(2[4-9]|3[01])\]', lambda m: m[0] if m[1] in saved else 'ctx->gpr[%d]' % (int(m[1]) - 21), body)
        label = re.search(r'^(loc_\d+):', body, re.M)[1]
        head, tail = body.split(label + ':\n')
        head = re.sub(r'\{ g_trampoline_fn = [^;]*; return; \}', 'goto %s;' % label, head)
        first, rest = head.split('if (out_of_fuel()) return;\n')
        rest = rest.replace(' return;', ' goto %s;' % label)
        # The compiler of the console stores the saved registers in the frame.
        begin = ''.join('        vm_write64(ctx->gpr[1] + 0x%X, ctx->gpr[%s]);\n' % ((1 << 60) + 8 * i, n) for i, n in enumerate(saved))
        begin += ''.join('        ctx->gpr[%s] = ctx->gpr[3] ^ ctx->gpr[%d];\n' % (n, 4 + i) for i, n in enumerate(saved))
        begin += '        ctx->gpr[0] = ctx->lr;\n        ctx->cr = (uint32_t)(ctx->gpr[4] >> 3);\n'
        # After an indirect call the other volatile registers and condition fields have no defined value.
        again = '        ctx->gpr[0] = ctx->gpr[3] + 1; ctx->cr = (ctx->cr & 0xFFF000u) | ((uint32_t)ctx->gpr[3] & ~0xFFF000u);\n'
        again += ''.join('        ctx->gpr[%d] = ctx->gpr[3] * %d;\n' % (n, 2 * n + 1) for n in range(5, 13))
        rest = re.sub(r'(ps3_indirect_call\(ctx\);[^\n]*\n)', lambda m: m[1] + again, rest)
        tail = re.sub(r'^        ctx->gpr\[\d+\] = _cs_\d+;\n', '', tail, flags=re.M)
        tail = ''.join('        ctx->gpr[%s] = _cs_%s;\n' % (n, n) for n in saved) + tail
        out.append(first + 'if (out_of_fuel()) return;\n' + begin + rest + label + ':\n' + tail)
    return ''.join(out)


def module(work, name, source, pairs):
    path = work/('control_%s.py' % name)
    path.write_text(changed(source, pairs), encoding='utf-8')
    spec = importlib.util.spec_from_file_location('control_' + name, path)
    found = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(found)
    return found


def count(text):
    return sum(line.count('ctx->') for line in text.split('\n') if 'rpp write-back' in line or 'rpp exit' in line)


def cases():
    return expand(CASES) + ''.join('void func_%08X(ppu_context* ctx) {\n        return;\n}\n' % n for n in range(7, FUNCTIONS))


def differential(seed, forms_of, work, compiler, msvc, env, abi):
    unit = cases() if seed is None else program(random.Random(seed))
    if abi: unit = conform(unit)
    changes = effects.call_effects([unit], abi=abi)
    steps = {'saves': True, 'abi': True} if abi else {}
    forms = {'original': unit}
    for name, (analysis, form) in forms_of.items():
        forms[name] = form.promote_text(unit, effects=changes, uses=analysis.Plans([unit], poison=name == 'junk', **steps))[0]
    dropped = count(promotion.promote_text(unit, effects=changes)[0]) - count(forms['fixed'])
    names = ['func_%08X' % n for n in range(FUNCTIONS)]
    source = [(PRELUDE_ABI if abi else PRELUDE).replace('COUNT', str(FUNCTIONS))]
    for name, text in forms.items():
        source.append('namespace %s {\n%s\n%s\nstatic fn_t all[] = {%s};\n}\n' % (
            name, '\n'.join('void %s(ppu_context* ctx);' % n for n in names),
            text.replace('(void(*)(void*))func_', '(fn_t)func_'), ', '.join('(fn_t)' + n for n in names)))
    source.append('int main() {\n    unsigned bad[%d] = {};\n    for (int f = 0; f < %d; f++) for (int i = 0; i < %d; i++) {\n'
                  '        uint64_t seed = f * 1000003ull + i * 7919ull + 17, want = run(original::all, f, seed);\n' % (len(forms_of), FUNCTIONS, INPUTS))
    for slot, name in enumerate(forms_of):
        source.append('        bad[%d] += run(%s::all, f, seed) != want;\n' % (slot, name))
    source.append('    }\n')
    for slot, name in enumerate(forms_of):
        source.append('    std::printf("BAD %s=%%u\\n", bad[%d]);\n' % (name, slot))
    source.append('    return 0;\n}\n')
    path = work/('uses_%s_%d.cpp' % (seed, abi))
    path.write_text(''.join(source), encoding='utf-8')
    exe = work/('uses_%s_%d.exe' % (seed, abi) if msvc else 'uses_%s_%d' % (seed, abi))
    command = ([compiler, '/nologo', '/std:c++17', '/EHsc', '/w', '/O2', str(path), '/Fo' + str(work) + '\\', '/Fe:' + str(exe)] if msvc
               else [compiler, '-std=c++17', '-w', '-O2', str(path), '-o', str(exe)])
    status, output = compile_and_run(command, exe, env, work)
    found = {name: int(value) for name, value in re.findall(r'^BAD (\w+)=(\d+)', output, re.M)}
    assert status == 0 and set(found) == set(forms_of), 'program of seed %s failed (exit %s):\n%s' % (seed, status, output[-3000:])
    return found, dropped


def main():
    found = uses.Program([expand(UNITS)])
    for number, want in EXPECTED.items():
        got = found.bits.names(found.uses['func_%08X' % number])
        assert got == set(want.split()), 'function %d: %s, expected %s' % (number, sorted(got), want)
    # A function that only a body of an unknown form calls: each field can be read after its return.
    loose = uses.Program([expand(UNITS) + UNKNOWN])
    assert loose.ops['func_00000006'] is None and loose.returns['func_00000002'] == loose.known != found.returns['func_00000002']
    compiler, msvc, env = toolchain()
    with tempfile.TemporaryDirectory(prefix='call-uses-') as temporary:
        work = Path(temporary)
        source = (ROOT/'scripts/ppu_call_uses.py').read_text(encoding='utf-8')
        form = (ROOT/'scripts/ppu_register_promotion.py').read_text(encoding='utf-8')
        forms = {'fixed': (uses, promotion)}
        forms['junk'] = (uses, promotion)
        for name, pairs in USES.items(): forms[name] = (module(work, name, source, pairs), promotion)
        for name, pairs in PASS.items(): forms[name] = (uses, module(work, name, form, pairs))
        totals = dict.fromkeys(forms, 0); dropped = [0, 0]
        for abi in (False, True):
            for seed in SEEDS if abi else (None, *SEEDS):
                bad, less = differential(seed, forms, work, compiler, msvc, env, abi)
                for name in ('fixed', 'junk'):
                    assert bad[name] == 0, 'the %s form with call uses changed the behavior: seed %s, ABI %s' % (name, seed, abi)
                dropped[abi] += less
                for name, value in bad.items(): totals[name] += value
    totals.pop('fixed'); totals.pop('junk')
    assert all(dropped), 'the call uses dropped no write-back'
    assert all(totals.values()), 'a control finds no mismatch: %s' % totals
    print('PASS call uses: %d summaries, %d programs of %d functions, %d start contexts each, stores dropped %s, control mismatches %s'
          % (len(EXPECTED), 2 * len(SEEDS) + 1, FUNCTIONS, INPUTS, dropped, totals))
    return 0


if __name__ == '__main__':
    sys.exit(main())
