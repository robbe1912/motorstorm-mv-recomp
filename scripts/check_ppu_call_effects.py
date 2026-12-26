#!/usr/bin/env python3
"""Check the call effects of the register promotion pass.

scripts/ppu_call_effects.py finds the context fields that a call to each lifted
PPU function can change. The promotion pass then reads back only these fields
after a direct call.

Part 1 compares the summaries of small synthetic functions with the expected
sets. Part 2 generates programs of functions that call each other, with saved
registers, stack frames, tail calls, indirect calls, recursion and early
returns. The original form and the promoted form of each program must end with
the same context, the same memory and the same state at each indirect call.
Controls put one bug class back into the analysis; each must fail part 2.

Exit 0: each part passes. The functions are synthetic. No game file is read.
"""
import importlib.util
import random
import re
import sys
import tempfile
from pathlib import Path

import ppu_call_effects as effects
import ppu_register_promotion as promotion
from check_ppu_register_promotion import changed, compile_and_run, toolchain

ROOT = Path(__file__).resolve().parents[1]
SEEDS = range(41, 47)
FUNCTIONS = 60
INPUTS = 60

UNITS = '''
void func_00000001(ppu_context* ctx) {
        uint64_t _cs_31 = ctx->gpr[31];
        vm_write64(ctx->gpr[1] + -0x80, ctx->gpr[1]); ctx->gpr[1] += -0x80;
        ctx->gpr[31] = ctx->gpr[3] | ctx->gpr[3];
        ctx->lr = 0x00000010; func_00000002(ctx); DRAIN_TRAMPOLINE(ctx);
        if (((ctx->cr >> 0) & 2)) goto loc_1;
        ctx->gpr[3] = ctx->gpr[31];
loc_1:
        ctx->gpr[31] = _cs_31;
        ctx->gpr[1] = ctx->gpr[1] + (int64_t)(0x80);
        return;
}
void func_00000002(ppu_context* ctx) {
        ctx->gpr[4] = ctx->gpr[3] + (int64_t)(4);
        { g_trampoline_fn = (void(*)(void*))func_00000003; return; }
}
void func_00000003(ppu_context* ctx) {
        ctx->gpr[30] = 1;
        return;
}
void func_00000004(ppu_context* ctx) {
        ps3_indirect_call(ctx); DRAIN_TRAMPOLINE(ctx);
        return;
}
void func_00000005(ppu_context* ctx) {
        ctx->lr = 0x00000010; func_00000005(ctx); DRAIN_TRAMPOLINE(ctx);
        return;
}
void func_00000006(ppu_context* ctx) {
        ctx->gpr[5] = 1;
        if (((ctx->cr >> 0) & 2)) { g_trampoline_fn = (void(*)(void*))func_00000006; return; }
        ctx->gpr[7] = 1;
        return;
}
void func_00000007(ppu_context* ctx) {
        uint64_t _cs_31 = ctx->gpr[31];
        ctx->gpr[31] = 5;
        if (((ctx->cr >> 0) & 2)) return;
        ctx->gpr[31] = _cs_31;
        return;
}
void func_00000008(ppu_context* ctx) {
        ctx->gpr[1] += -0x80;
        { g_trampoline_fn = (void(*)(void*))func_00000009; return; }
}
void func_00000009(ppu_context* ctx) {
        ctx->gpr[1] = ctx->gpr[1] + (int64_t)(0x80);
        return;
}
void func_0000000A(ppu_context* ctx) {
        if (ctx->cr) {
        ctx->gpr[9] = 1;
        }
        return;
}
void func_0000000B(ppu_context* ctx) {
        ctx->gpr[9] = 1;
        return;
}
'''
PINNED = frozenset(('func_0000000B',))
# None: a call can change every field.
EXPECTED = {1: 'gpr[3] gpr[4] gpr[30] lr', 2: 'gpr[4] gpr[30]', 3: 'gpr[30]', 4: None, 5: None, 6: 'gpr[5] gpr[7]',
            7: 'gpr[31]', 8: '', 9: 'gpr[1]', 10: None, 11: None}

CONTROLS = {
    'early_return': (("            if e == '': out = join(out, (mod, off))",
                      "            if e == '': out = join(out, (0, off))"),),
    'callee_writes': (('                mod |= m[0]; off =', '                off ='),),
    'tail_writes': (('out = join(out, (mod | m[0], BAD if', 'out = join(out, (mod, BAD if'),),
    'indirect': (('        if callees is None: mod = ALL; off = BAD\n', '        if callees is None: pass\n'),),
    'stack': (("        if summary[1] != 0:\n", "        if False:\n"),),
}

PRELUDE = r'''
#include <cstdint>
#include <cstdio>
#include <cstring>
struct ppu_context { uint64_t gpr[32]; uint32_t cr, lr, ctr, reserve_addr; };
typedef void (*fn_t)(void*);
static fn_t g_trampoline_fn;
static uint64_t h, mem[512];
static int fuel;
static bool out_of_fuel() { return --fuel < 0; }
static void mix(uint64_t v) { h = (h ^ v) * 1099511628211ull; }
static void observe(const ppu_context* c) { for (int i = 0; i < 32; i++) mix(c->gpr[i]); mix(c->cr); mix(c->lr); mix(c->ctr); }
static void vm_write64(uint64_t ea, uint64_t v) { mem[(ea >> 3) & 511] = v; }
static uint64_t vm_read64(uint64_t ea) { return mem[(ea >> 3) & 511]; }
static fn_t* table;
static void ps3_indirect_call(ppu_context* c) { observe(c); if (out_of_fuel()) return; table[c->gpr[12] % COUNT](c); }
#define DRAIN_TRAMPOLINE(c) do { while (g_trampoline_fn) { fn_t f = g_trampoline_fn; g_trampoline_fn = 0; f(c); } } while (0)
static uint64_t next(uint64_t& s) { return s = s * 6364136223846793005ull + 1442695040888963407ull; }
static uint64_t run(fn_t* t, int f, uint64_t seed) {
    ppu_context c; memset(&c, 0, sizeof c); uint64_t s = seed;
    for (int i = 0; i < 32; i++) c.gpr[i] = next(s) >> 7;
    c.cr = (uint32_t)(next(s) >> 9); c.lr = 1; c.ctr = 5; memset(mem, 0, sizeof mem);
    h = 0xcbf29ce484222325ull; fuel = 300; table = t; g_trampoline_fn = 0;
    t[f](&c); DRAIN_TRAMPOLINE(&c); observe(&c); for (uint64_t v : mem) mix(v);
    return h;
}
'''


def summaries(module):
    found = module.call_effects([UNITS], PINNED)
    for number, want in EXPECTED.items():
        got = found['func_%08X' % number]
        want = None if want is None else frozenset(want.split())
        assert got == want, 'function %d: %s, expected %s' % (number, got, want)


def program(rng):
    """The text of one unit of functions that call each other."""
    text = []
    name = lambda: 'func_%08X' % rng.randrange(FUNCTIONS)
    reg = lambda: rng.choice([0, *range(3, 13), *range(24, 32)])
    for number in range(FUNCTIONS):
        saved = sorted(rng.sample(range(24, 32), rng.randint(0, 5)))
        frame = rng.choice((0, 0x40, 0x80))
        body = ['        uint64_t _cs_%d = ctx->gpr[%d];' % (r, r) for r in saved]
        body.append('        if (out_of_fuel()) return;')
        if frame:
            body.append('        vm_write64(ctx->gpr[1] + -0x%X, ctx->gpr[1]); ctx->gpr[1] += -0x%X;' % (frame, frame))
        close = ['        ctx->gpr[%d] = _cs_%d;' % (r, r) for r in saved if rng.random() > 0.05]
        if frame:
            close.append('        ctx->gpr[1] = ctx->gpr[1] + (int64_t)(0x%X);' % frame)
        test = lambda: 'if (((ctx->cr >> %d) & 2))' % rng.randrange(0, 29, 4)
        for step in range(rng.randint(3, 16)):
            r = rng.random()
            if r < 0.40:
                body.append('        ctx->gpr[%d] = ctx->gpr[%d] %s ctx->gpr[%d];' % (reg(), reg(), rng.choice('+-^|'), reg()))
            elif r < 0.50:
                body.append('        ctx->cr = (uint32_t)(ctx->gpr[%d] >> %d);' % (reg(), rng.randrange(9)))
            elif r < 0.58:
                body.append('        vm_write64(ctx->gpr[1] + 0x%X, ctx->gpr[%d]);' % (8 * rng.randrange(8), reg()))
            elif r < 0.64:
                body.append('        ctx->gpr[%d] = vm_read64(ctx->gpr[1] + 0x%X);' % (reg(), 8 * rng.randrange(8)))
            elif r < 0.84:
                body.append('        ctx->lr = 0x%08X; %s(ctx); DRAIN_TRAMPOLINE(ctx);' % (rng.randrange(1 << 24), name()))
            elif r < 0.88:
                body.append('        ctx->lr = 0x%08X; ps3_indirect_call(ctx); DRAIN_TRAMPOLINE(ctx);' % rng.randrange(1 << 24))
            elif r < 0.92:
                body.append('        %s { g_trampoline_fn = (void(*)(void*))%s; return; }' % (test(), name()))
            elif r < 0.95:
                body.append('        %s return;' % test())
            else:
                body.append('        %s goto loc_%d;' % (test(), number))
        body.append('loc_%d:' % number)
        body.extend(close)
        body.append('        return;' if rng.random() < 0.7 else '        { g_trampoline_fn = (void(*)(void*))%s; return; }' % name())
        text.append('void func_%08X(ppu_context* ctx) {\n%s\n}\n' % (number, '\n'.join(body)))
    return ''.join(text)


def differential(seed, modules, work, compiler, msvc, env):
    """Mismatches of the promoted form with the effects of each module, and the dropped read-backs."""
    unit = program(random.Random(seed))
    forms = {'original': unit}
    for name, module in modules.items():
        forms[name] = promotion.promote_text(unit, effects=module.call_effects([unit]))[0]
    count = lambda text: sum(line.count('ctx->') for line in text.split('\n') if 'rpp read-back' in line)
    dropped = count(promotion.promote_text(unit)[0]) - count(forms['fixed'])
    names = ['func_%08X' % n for n in range(FUNCTIONS)]
    source = [PRELUDE.replace('COUNT', str(FUNCTIONS))]
    for name, text in forms.items():
        source.append('namespace %s {\n%s\n%s\nstatic fn_t all[] = {%s};\n}\n' % (
            name, '\n'.join('void %s(ppu_context* ctx);' % n for n in names),
            text.replace('(void(*)(void*))func_', '(fn_t)func_'), ', '.join('(fn_t)' + n for n in names)))
    source.append('int main() {\n    unsigned bad[%d] = {};\n    for (int f = 0; f < %d; f++) for (int i = 0; i < %d; i++) {\n'
                  '        uint64_t seed = f * 1000003ull + i * 7919ull + 17, want = run(original::all, f, seed);\n' % (len(modules), FUNCTIONS, INPUTS))
    for slot, name in enumerate(modules):
        source.append('        bad[%d] += run(%s::all, f, seed) != want;\n' % (slot, name))
    source.append('    }\n')
    for slot, name in enumerate(modules):
        source.append('    std::printf("BAD %s=%%u\\n", bad[%d]);\n' % (name, slot))
    source.append('    return 0;\n}\n')
    path = work/('calls_%d.cpp' % seed)
    path.write_text(''.join(source), encoding='utf-8')
    exe = work/('calls_%d.exe' % seed if msvc else 'calls_%d' % seed)
    command = ([compiler, '/nologo', '/std:c++17', '/EHsc', '/w', '/O2', str(path), '/Fo' + str(work) + '\\', '/Fe:' + str(exe)] if msvc
               else [compiler, '-std=c++17', '-w', '-O2', str(path), '-o', str(exe)])
    status, output = compile_and_run(command, exe, env, work)
    found = {name: int(value) for name, value in re.findall(r'^BAD (\w+)=(\d+)', output, re.M)}
    assert status == 0 and set(found) == set(modules), 'program of seed %d failed (exit %s):\n%s' % (seed, status, output[-3000:])
    return found, dropped


def main():
    summaries(effects)
    compiler, msvc, env = toolchain()
    with tempfile.TemporaryDirectory(prefix='call-effects-') as temporary:
        work = Path(temporary)
        modules = {'fixed': effects}
        source = (ROOT/'scripts/ppu_call_effects.py').read_text(encoding='utf-8')
        for name, pairs in CONTROLS.items():
            path = work/('control_%s.py' % name)
            path.write_text(changed(source, pairs), encoding='utf-8')
            spec = importlib.util.spec_from_file_location('control_' + name, path)
            modules[name] = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(modules[name])
        totals = dict.fromkeys(modules, 0)
        dropped = 0
        for seed in SEEDS:
            found, less = differential(seed, modules, work, compiler, msvc, env)
            dropped += less
            for name, value in found.items():
                totals[name] += value
    assert totals.pop('fixed') == 0, 'the promoted form with call effects changed the behavior'
    assert dropped > 0, 'the call effects dropped no read-back'
    assert all(totals.values()), 'a control finds no mismatch: %s' % totals
    print('PASS call effects: %d summaries, %d programs of %d functions, %d start contexts each, %d read-backs dropped, control mismatches %s'
          % (len(EXPECTED), len(SEEDS), FUNCTIONS, INPUTS, dropped, totals))
    return 0


if __name__ == '__main__':
    sys.exit(main())
