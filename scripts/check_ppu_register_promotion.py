"""Check the register promotion pass of the lifted PPU units.

scripts/ppu_register_promotion.py gives each lifted PPU function a local copy
of the context. The pass must not change the behavior of the guest code.

Part 1 runs unit tests on synthetic lifted functions. A source mutant of the
module reintroduces one bug class. Each mutant must fail one unit test. The
synthetic unit also runs in the original form and in the promoted form. Both
forms must give the same result.
Part 2 is a differential fuzz. The original form and each promoted form of a
generated function run with the same start context. The observation hash and
the end context must be equal for the fixed pass. Each control of the fuzz must find failures.
The options --old and --old-resv run the fuzz with the fixed pass and one
control only.
Part 3 needs --tree DIR, a lifted PPU tree. The pass runs on each unit in
memory. The text outside the functions, the function sets, the pinned
functions and the statements of each function must stay equal. Without
--tree, the script uses the tree of config/local.json when that file exists.
CI has no tree, so the script prints a skip note there.
Part 4 needs --tree DIR and --size. Unit 003 compiles in the original form and
in the promoted form. The script prints the code size of each object.

Exit 0: each part passes or has a skip note. Exit 1: a part fails.
The unit tests use synthetic functions only. The script reads a real tree and
prints counts only. It writes only to its temporary directory.
"""
import argparse
import collections
import importlib.util
import json
import os
import random
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

import native_game_binding as binding
import ppu_register_promotion as promotion

ROOT = Path(__file__).resolve().parents[1]
MODULE = ROOT/'scripts/ppu_register_promotion.py'
SIZE_UNIT = 'ppu_recomp.cpp_003.cpp'

# Each control is one bug of the scratch pass. The pairs (before, after) change
# one rule of the module. The differential fuzz uses the same controls.
_CONTROLS = (
    ('old', 'No write-back at the return inside a line.', (
        ('            if w:', '            if False:'),)),
    ('old_tail', 'The write-back of the text after the calls comes before that text.', (
        ('            fs = set(dirty_in[k]) | writes[k]\n'
         '            out.extend(flush(fs))\n'
         '            n_flush += 1\n'
         '            n_flush_fields += len(fs)\n'
         '            out.append(lead + mid.strip())',
         '            fs = set(dirty_in[k]) | writes[k] | post[k]\n'
         '            out.extend(flush(fs))\n'
         '            n_flush += 1\n'
         '            n_flush_fields += len(fs)\n'
         '            out.append(lead + mid.strip())'),
        ('            dirty = set(dirty_in[k]) | writes[k] | post[k]',
         '            dirty = set(dirty_in[k]) | writes[k]'),
        ('            out.extend(flush(post[k]))', '            pass'),)),
    ('old_goto', 'The goto targets of a call line do not get the dirty set of the line.', (
        ('            succ.append(sorted({label_line[target] for target in targets}))',
         '            succ.append([])'),)),
    ('old_resv', 'The reservation fields stay in the local copy.', (
        ("HOST_FIELDS = frozenset(('reserve_addr', 'reserve_value', 'reserve_valid'))",
         'HOST_FIELDS = frozenset()'),)),
    ('pinned', 'A pinned function is promoted.', (
        ('            if name in keep_set:', '            if False:'),)),
    ('goto_set', 'A goto line drops the dirty set of its targets.', (
        ('            out.append(k + 1)\n'
         '            out.extend(label_line[target] for target in targets)\n',
         '            out.append(k + 1)\n'),)),
)
CONTROLS = collections.OrderedDict((name, pairs) for name, _, pairs in _CONTROLS)
REASONS = collections.OrderedDict((name, reason) for name, reason, _ in _CONTROLS)
# The controls of the differential fuzz.
FUZZ_CONTROLS = ('old', 'old_tail', 'old_goto', 'old_resv', 'goto_set')
SEEDS = (31, 32, 33, 34, 35, 36)
FUNCTIONS = 150     # generated functions of one seed
INPUTS = 40         # start contexts of each function
LEVELS = ('-O2', '-O0', '-O3')


def changed(text, replacements):
    """Apply each (before, after) pair. Each before text must occur exactly once."""
    for before, after in replacements:
        if text.count(before) != 1:
            raise AssertionError('anchor count %d: %r' % (text.count(before), before[:70]))
        text = text.replace(before, after)
    return text


def control_module(name, work):
    """A copy of the pass module with the change of one control."""
    path = work/('control_%s.py' % name)
    path.write_text(changed(MODULE.read_text(encoding='utf-8'), CONTROLS[name]), encoding='utf-8')
    spec = importlib.util.spec_from_file_location('control_' + name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    sys.modules[spec.name] = module
    return module


# --------------------------------------------------------------------------
# Part 1: unit tests
# --------------------------------------------------------------------------

PINNED = frozenset(('func_00000006',))
FIXTURE = (
    '#include "ppu_recomp.h"\n'
    # 1: a return inside a line
    'void func_00000001(ppu_context* ctx) {\n'
    '    ctx->gpr[1] = 5;\n'
    '    if (ctx->cr) { ctx->gpr[2] = 7; return; }\n'
    '    ctx->gpr[3] = 1;\n'
    '}\n'
    # 2: text after a call
    'void func_00000002(ppu_context* ctx) {\n'
    '    ctx->gpr[1] = 5;\n'
    '    callee(ctx); ctx->gpr[4] = ctx->gpr[4] + 1;\n'
    '    return;\n'
    '}\n'
    # 3: a goto before a call in one line
    'void func_00000003(ppu_context* ctx) {\n'
    '    ctx->gpr[1] = 5;\n'
    '    if (ctx->cr) goto lab; callee(ctx);\n'
    '    ctx->gpr[2] = 1;\n'
    'lab:\n'
    '    return;\n'
    '}\n'
    # 4: a goto line of its own
    'void func_00000004(ppu_context* ctx) {\n'
    '    ctx->gpr[1] = 5;\n'
    '    if (ctx->cr) goto lab;\n'
    '    ctx->gpr[2] = 1;\n'
    '    callee(ctx);\n'
    'lab:\n'
    '    return;\n'
    '}\n'
    # 5: a reservation field
    'void func_00000005(ppu_context* ctx) {\n'
    '    ctx->reserve_addr = (uint32_t)ctx->gpr[5];\n'
    '    ctx->gpr[6] = ctx->gpr[6] + 1;\n'
    '    if (ctx->reserve_addr == 0u) return;\n'
    '    ctx->gpr[7] = 2;\n'
    '}\n'
    # 6: a native binding replaces the body of this function
    'void func_00000006(ppu_context* ctx) {\n'
    '    ctx->gpr[8] = ctx->gpr[8] + 3;\n'
    '}\n'
    # 7: no context field
    'void func_00000007(ppu_context* ctx) {\n'
    '    return;\n'
    '}\n'
    # 8: a loop over more than one line
    'void func_00000008(ppu_context* ctx) {\n'
    '    ctx->gpr[1] = 5;\n'
    '    while (ctx->gpr[1] != 0u) {\n'
    '        ctx->gpr[1] = ctx->gpr[1] - 1u;\n'
    '    }\n'
    '}\n'
)
UNCHANGED_UNIT = (
    '#include "ppu_recomp.h"\n'
    'void func_00000007(ppu_context* ctx) {\n'
    '    return;\n'
    '}\n'
)
SKIPPED = {'pinned by the native binding': 1, 'no context field': 1,
           'loop or switch over more than one line': 1}
# The promoted form of each promoted function of the fixture.
EXPECTED = {
    'func_00000001': (
        'void func_00000001(ppu_context* ctx) {',
        '    ppu_context rpp_c;',
        '    rpp_c.cr = ctx->cr; rpp_c.gpr[1] = ctx->gpr[1]; rpp_c.gpr[2] = ctx->gpr[2];'
        ' rpp_c.gpr[3] = ctx->gpr[3]; /* rpp read-back */',
        '    rpp_c.gpr[1] = 5;',
        '    if (rpp_c.cr) { rpp_c.gpr[2] = 7; { ctx->gpr[1] = rpp_c.gpr[1]; ctx->gpr[2] = rpp_c.gpr[2];'
        ' /* rpp exit */ return;} }',
        '    rpp_c.gpr[3] = 1;',
        '    ctx->gpr[1] = rpp_c.gpr[1]; ctx->gpr[2] = rpp_c.gpr[2]; ctx->gpr[3] = rpp_c.gpr[3];'
        ' /* rpp write-back */',
        '}'),
    'func_00000002': (
        'void func_00000002(ppu_context* ctx) {',
        '    ppu_context rpp_c;',
        '    rpp_c.gpr[1] = ctx->gpr[1]; rpp_c.gpr[4] = ctx->gpr[4]; /* rpp read-back */',
        '    rpp_c.gpr[1] = 5;',
        '    ctx->gpr[1] = rpp_c.gpr[1]; /* rpp write-back */',
        '    callee(ctx);',
        '    rpp_c.gpr[1] = ctx->gpr[1]; rpp_c.gpr[4] = ctx->gpr[4]; /* rpp read-back */',
        '    rpp_c.gpr[4] = rpp_c.gpr[4] + 1;',
        '    ctx->gpr[4] = rpp_c.gpr[4]; /* rpp write-back */',
        '    return;',
        '}'),
    'func_00000003': (
        'void func_00000003(ppu_context* ctx) {',
        '    ppu_context rpp_c;',
        '    rpp_c.cr = ctx->cr; rpp_c.gpr[1] = ctx->gpr[1]; rpp_c.gpr[2] = ctx->gpr[2]; /* rpp read-back */',
        '    rpp_c.gpr[1] = 5;',
        '    if (rpp_c.cr) goto lab;',
        '    ctx->gpr[1] = rpp_c.gpr[1]; /* rpp write-back */',
        '    callee(ctx);',
        '    rpp_c.cr = ctx->cr; rpp_c.gpr[1] = ctx->gpr[1]; rpp_c.gpr[2] = ctx->gpr[2]; /* rpp read-back */',
        '    rpp_c.gpr[2] = 1;',
        'lab:',
        '    ctx->gpr[1] = rpp_c.gpr[1]; ctx->gpr[2] = rpp_c.gpr[2]; /* rpp write-back */',
        '    return;',
        '}'),
    'func_00000004': (
        'void func_00000004(ppu_context* ctx) {',
        '    ppu_context rpp_c;',
        '    rpp_c.cr = ctx->cr; rpp_c.gpr[1] = ctx->gpr[1]; rpp_c.gpr[2] = ctx->gpr[2]; /* rpp read-back */',
        '    rpp_c.gpr[1] = 5;',
        '    if (rpp_c.cr) goto lab;',
        '    rpp_c.gpr[2] = 1;',
        '    ctx->gpr[1] = rpp_c.gpr[1]; ctx->gpr[2] = rpp_c.gpr[2]; /* rpp write-back */',
        '    callee(ctx);',
        '    rpp_c.cr = ctx->cr; rpp_c.gpr[1] = ctx->gpr[1]; rpp_c.gpr[2] = ctx->gpr[2]; /* rpp read-back */',
        'lab:',
        '    ctx->gpr[1] = rpp_c.gpr[1]; /* rpp write-back */',
        '    return;',
        '}'),
    'func_00000005': (
        'void func_00000005(ppu_context* ctx) {',
        '    ppu_context rpp_c;',
        '    rpp_c.gpr[5] = ctx->gpr[5]; rpp_c.gpr[6] = ctx->gpr[6]; rpp_c.gpr[7] = ctx->gpr[7]; /* rpp read-back */',
        '    ctx->reserve_addr = (uint32_t)rpp_c.gpr[5];',
        '    rpp_c.gpr[6] = rpp_c.gpr[6] + 1;',
        '    if (ctx->reserve_addr == 0u) { ctx->gpr[6] = rpp_c.gpr[6]; /* rpp exit */ return;}',
        '    rpp_c.gpr[7] = 2;',
        '    ctx->gpr[6] = rpp_c.gpr[6]; ctx->gpr[7] = rpp_c.gpr[7]; /* rpp write-back */',
        '}'),
}

FIXTURE_HEADER = (
    '#pragma once\n'
    '#include <cstdint>\n'
    'struct ppu_context { uint64_t gpr[32]; uint32_t cr, reserve_addr; };\n')

FIXTURE_DRIVER = r'''
#include "ppu_recomp.h"
#include <cstdio>
#include <cstring>
static uint64_t h;
static void mix(uint64_t v) { h = (h ^ v) * 1099511628211ull; }
static void observe(ppu_context* c) {
    for (int i = 0; i < 32; i++) mix(c->gpr[i]);
    mix(c->cr);
    mix(c->reserve_addr);
}
static bool same(const ppu_context& a, const ppu_context& b) { return !memcmp(&a, &b, sizeof(a)); }
/* A helper of the runtime. It observes the context. It ends the reservation. */
void callee(ppu_context* c) { observe(c); c->gpr[9] = c->gpr[9] ^ 0x1234u; c->reserve_addr = 0xFFFFFFFFu; }
namespace original {
#include "fixture_original.cpp"
}
namespace promoted {
#include "fixture_promoted.cpp"
}
static ppu_context make(uint64_t seed) {
    ppu_context c;
    uint64_t s = seed * 0x9E3779B97F4A7C15ull + 12345;
    for (int i = 0; i < 32; i++) c.gpr[i] = s = s * 6364136223846793005ull + 1442695040888963407ull;
    c.cr = (uint32_t)seed;
    c.gpr[4] = seed & 0xFFu;
    /* One of three start contexts has the reservation address 0. */
    c.gpr[5] = seed % 3 == 0 ? 0u : c.gpr[5];
    c.reserve_addr = 0;
    return c;
}
static uint64_t bad;
#define CHECK(n) \
    for (uint64_t seed = 0; seed < 64; seed++) { \
        ppu_context a = make(seed), b = a; \
        h = 0xcbf29ce484222325ull; original::func_0000000##n(&a); uint64_t h1 = h; \
        h = 0xcbf29ce484222325ull; promoted::func_0000000##n(&b); \
        if (h1 != h || !same(a, b)) { bad++; std::printf("MISMATCH func_0000000%d seed=%llu\n", n, (unsigned long long)seed); } \
    }
int main() {
    CHECK(1) CHECK(2) CHECK(3) CHECK(4) CHECK(5) CHECK(6) CHECK(7) CHECK(8)
    std::printf("FIXTURE_RESULT bad=%llu\n", (unsigned long long)bad);
    return bad != 0;
}
'''


def function_slice(module, lines, name):
    """The lines of one function of a unit."""
    start = lines.index('void %s(ppu_context* ctx) {' % name)
    return lines[start:module.function_end(lines, start)]


def unit_tests(module):
    """Assert the promoted form of the synthetic unit. module is the pass or a control."""
    source = FIXTURE.encode()
    lines = FIXTURE.split('\n')
    promoted = module.promote_unit(source, PINNED).decode()
    result = promoted.split('\n')
    for name, expected in EXPECTED.items():
        assert function_slice(module, result, name) == list(expected), 'promoted form of ' + name
    for name in PINNED | {'func_00000007', 'func_00000008'}:
        assert function_slice(module, result, name) == function_slice(module, lines, name), 'changed form of ' + name
    # The reservation fields stay on the context. The include line stays.
    assert 'rpp_c.reserve_' not in promoted, 'reservation field in the local copy'
    assert promoted.count('ctx->reserve_addr') == FIXTURE.count('ctx->reserve_addr'), 'reservation field moved'
    assert result[0] == '#include "ppu_recomp.h"', 'text outside the functions changed'
    # The pass states each function that it does not promote.
    _, done, skipped, _ = module.promote_text(FIXTURE, PINNED)
    assert len(done) == len(EXPECTED) and dict(skipped) == SKIPPED, 'count of the promoted and skipped functions'
    # A unit that the pass does not change keeps its bytes.
    unchanged = UNCHANGED_UNIT.encode()
    assert module.promote_unit(unchanged, PINNED) is unchanged, 'unchanged unit got new bytes'
    # The line ending of the source stays.
    crlf = module.promote_unit(FIXTURE.replace('\n', '\r\n').encode(), PINNED)
    assert crlf == promoted.replace('\n', '\r\n').encode(), 'CRLF unit'


def toolchain():
    """The C++ compiler, its form and the environment. MV_CLANG or CXX wins.
    On Windows, clang-cl of the PATH or Visual Studio environment comes before
    clang++ so MSVC STL flags in CL apply. Otherwise clang++ or c++."""
    env = os.environ.copy()
    compiler = env.get('MV_CLANG') or env.get('CXX')
    if not compiler and os.name == 'nt':
        compiler = shutil.which('clang-cl', path=env.get('PATH'))
        if not compiler:
            import project
            env.update(project.build_environment())
            compiler = env.get('MV_CLANG') or shutil.which('clang-cl', path=env.get('PATH'))
    compiler = compiler or shutil.which('clang++') or shutil.which('c++')
    assert compiler, 'No C++ compiler: set MV_CLANG or CXX, or put clang-cl, clang++ or c++ on the PATH'
    msvc = Path(compiler).name.lower() in {'cl', 'cl.exe', 'clang-cl', 'clang-cl.exe'}
    return compiler, msvc, env


def compile_and_run(command, exe, env, work):
    """Compile, then run the program. Return (status, output). status is 0 when both steps succeed."""
    built = subprocess.run(command, env=env, cwd=work, capture_output=True, text=True)
    output = built.stdout + built.stderr
    if built.returncode:
        return built.returncode, output
    ran = subprocess.run([str(exe)], env=env, cwd=work, capture_output=True, text=True)
    return ran.returncode, output + ran.stdout + ran.stderr


def run_fixture(work, compiler, msvc, env):
    """Part 1: the original form and the promoted form of the fixture give the same result."""
    work.mkdir()
    (work/'ppu_recomp.h').write_text(FIXTURE_HEADER, encoding='utf-8')
    (work/'fixture_original.cpp').write_text(FIXTURE, encoding='utf-8')
    (work/'fixture_promoted.cpp').write_bytes(promotion.promote_unit(FIXTURE.encode(), PINNED))
    (work/'driver.cpp').write_text(FIXTURE_DRIVER, encoding='utf-8')
    exe = work/('fixture.exe' if msvc else 'fixture')
    if msvc:
        command = [compiler, '/nologo', '/std:c++17', '/O2', '/EHsc', '/D_CRT_SECURE_NO_WARNINGS',
                   '/I' + str(work), str(work/'driver.cpp'), '/Fo' + str(work) + os.sep, '/Fe:' + str(exe)]
    else:
        command = [compiler, '-std=c++17', '-O2', '-w', '-I', str(work), str(work/'driver.cpp'), '-o', str(exe)]
    status, output = compile_and_run(command, exe, env, work)
    assert status == 0 and 'FIXTURE_RESULT bad=0' in output, 'fixture forms differ or do not compile:\n' + output[-2000:]


# --------------------------------------------------------------------------
# Part 2: differential fuzz
# --------------------------------------------------------------------------

OPS = ['+', '-', '*', '&', '|', '^', '<<', '>>']

PRELUDE = r'''
#include <cstdint>
#include <cstdio>
#include <cstring>
struct ppu_context {
    uint64_t gpr[32];
    double fpr[32];
    uint32_t cr, lr, ctr, xer, fpscr, vscr, cia, thread_id, reserve_addr, reserve_value, reserve_valid;
};
typedef void (*fn_t)(void*);
static fn_t g_trampoline_fn;
static uint64_t h;
static void mix(uint64_t v) { h = (h ^ v) * 1099511628211ull; }
static void observe(ppu_context* c) {
    for (int i = 0; i < 32; i++) mix(c->gpr[i]);
    for (int i = 0; i < 32; i++) { uint64_t b; memcpy(&b, &c->fpr[i], 8); mix(b); }
    mix(c->cr); mix(c->lr); mix(c->ctr); mix(c->xer); mix(c->fpscr); mix(c->vscr);
    mix(c->cia); mix(c->thread_id); mix(c->reserve_addr); mix(c->reserve_value); mix(c->reserve_valid);
}
static bool same(const ppu_context& a, const ppu_context& b) {
    return !memcmp(a.gpr, b.gpr, sizeof a.gpr) && !memcmp(a.fpr, b.fpr, sizeof a.fpr)
        && a.cr == b.cr && a.lr == b.lr && a.ctr == b.ctr && a.xer == b.xer && a.fpscr == b.fpscr
        && a.vscr == b.vscr && a.cia == b.cia && a.thread_id == b.thread_id
        && a.reserve_addr == b.reserve_addr && a.reserve_value == b.reserve_value && a.reserve_valid == b.reserve_valid;
}
static uint64_t next(uint64_t& s) { return s = s * 6364136223846793005ull + 1442695040888963407ull; }
static ppu_context make_context(uint64_t seed) {
    ppu_context c;
    uint64_t s = seed * 0x9E3779B97F4A7C15ull + 12345;
    for (int i = 0; i < 32; i++) c.gpr[i] = next(s);
    for (int i = 0; i < 32; i++) c.fpr[i] = (double)(int64_t)(next(s) & 0xFFFull) + 0.25 * (double)(s >> 63);
    c.cr = (uint32_t)next(s);
    c.lr = (uint32_t)(next(s) >> 16);
    c.ctr = (uint32_t)(next(s) % 7u) + 1u;
    c.xer = (uint32_t)(next(s) >> 20);
    c.fpscr = 0; c.vscr = 0; c.cia = 0x1000u; c.thread_id = 1;
    c.reserve_addr = (next(s) & 1) ? 0xFFFFFFFFu : 0u; c.reserve_value = 0; c.reserve_valid = 0;
    return c;
}
static ppu_context* g_active_ctx;
static uint8_t fake_mem[64];
static void fake_reset() { for (int i = 0; i < 64; i++) fake_mem[i] = (uint8_t)(i * 37 + 11); }
static uint32_t fake_read32(uint64_t ea) { uint32_t v; memcpy(&v, fake_mem + (ea & 60u), 4); return v; }
/* The reservation check of the real ppu_stwcx32: it reads the active context. */
static int ppu_stwcx32(uint64_t ea, uint32_t expected, uint32_t val) {
    ppu_context* self = g_active_ctx;
    if (!self || self->reserve_addr != (uint32_t)ea) return 0;
    if (fake_read32(ea) != expected) return 0;
    memcpy(fake_mem + (ea & 60u), &val, 4);
    return 1;
}
static void observe_mem() { for (int i = 0; i < 64; i++) mix(fake_mem[i]); }
/* Another thread ends the reservation of this context. */
static void break_resv(ppu_context* c) { observe(c); c->reserve_addr = 0xFFFFFFFFu; }
#define DRAIN_TRAMPOLINE(c) do { if (g_trampoline_fn) { fn_t f = g_trampoline_fn; g_trampoline_fn = 0; f(c); } } while (0)
static uint64_t bad[SLOTS];
/* One promoted form of function Fn runs with the start context of the original
   form. The observation hash and the end context must be equal. */
template <int Fn, int Slot, typename F>
static void check(F fn, uint64_t& st, const ppu_context& a, uint64_t h0, uint64_t seed) {
    ppu_context b = make_context(seed);
    h = 0xcbf29ce484222325ull; g_trampoline_fn = 0; st = seed * 31 + 7; g_active_ctx = &b; fake_reset();
    fn(&b);
    observe(&b); observe_mem();
    if (h != h0 || !same(a, b)) {
        bad[Slot]++;
        if (bad[Slot] <= 3) std::printf("MISMATCH fn=%d form=%d seed=%llu\n", Fn, Slot, (unsigned long long)seed);
    }
}
'''

HELPERS = r'''
static uint64_t st_%(i)d;
static void tramp_%(i)d(void* p) {
    ppu_context* c = (ppu_context*)p;
    observe(c);
    c->gpr[%(k)d] ^= next(st_%(i)d);
    c->cr ^= (uint32_t)(st_%(i)d >> 32);
    c->lr = (uint32_t)st_%(i)d;
}
static void callee_%(i)d(ppu_context* c) {
    observe(c);
    c->gpr[%(j)d] = next(st_%(i)d);
    c->cr = c->cr ^ (uint32_t)(st_%(i)d >> 13);
    if ((st_%(i)d >> 50) & 1) c->reserve_addr ^= 0x5A5Au;
    if ((st_%(i)d >> 40) & 1) g_trampoline_fn = tramp_%(i)d;
}
static uint64_t hlp_%(i)d(ppu_context* c) {
    observe(c);
    c->gpr[%(j)d] = next(st_%(i)d);
    return c->gpr[%(k)d] ^ st_%(i)d;
}
'''

TEST = r'''
static void test_%(i)d(uint64_t seed0, int n) {
    for (int t = 0; t < n; t++) {
        uint64_t seed = seed0 + t;
        ppu_context a = make_context(seed);
        h = 0xcbf29ce484222325ull; g_trampoline_fn = 0; st_%(i)d = seed * 31 + 7; g_active_ctx = &a; fake_reset();
        f_%(i)d_orig(&a);
        observe(&a); observe_mem();
        uint64_t h0 = h;
        check<%(i)d, 0>(f_%(i)d, st_%(i)d, a, h0, seed);
%(checks)s    }
}
'''


def cond(rng):
    shift = rng.randrange(0, 29, 4)
    if rng.random() < 0.5:
        return 'if ((!((ctx->cr >> %d) & 2))) ' % shift
    return 'if (((ctx->cr >> %d) & 2)) ' % shift


def compare(rng):
    x, y = rng.sample(range(32), 2)
    shift = rng.randrange(0, 29, 4)
    form = rng.randrange(3)
    if form == 0:
        a, b = '(int64_t)ctx->gpr[%d]' % x, '(int64_t)ctx->gpr[%d]' % y
    elif form == 1:
        a, b = '(uint32_t)ctx->gpr[%d]' % x, '(uint64_t)%d' % rng.randrange(0, 1 << 20)
    else:
        a, b = '(int32_t)ctx->gpr[%d]' % x, '(int64_t)ctx->gpr[%d]' % y
    return ('{ int64_t a = %s; int64_t b = %s; uint32_t cr_val = (a < b) ? 8 : (a > b) ? 4 : 2; '
            'ctx->cr = (ctx->cr & ~(0xFu << %d)) | (cr_val << %d); }' % (a, b, shift, shift))


def gen_function(rng, idx):
    """The body lines of one generated function."""
    labels = ['loc_%d_%d' % (idx, k) for k in range(rng.randint(0, 4))]
    n_stmt = rng.randint(6, 40)
    n_tmp = 0
    label_slots = sorted(rng.sample(range(n_stmt), len(labels))) if labels else []
    lines = []
    for t in range(3):
        lines.append('    uint64_t t%d_%d;' % (idx, t))
    open_block = None                # statement index that closes the open if block
    back_label = None
    if rng.random() < 0.3:
        back_label = 'loop_%d' % idx
        lines.append('    int trip_%d = 0;' % idx)
        lines.append('    %s:' % back_label)
    for j in range(n_stmt):
        if open_block is not None and j >= open_block + rng.randint(1, 3):
            lines.append('    }')
            open_block = None
        while label_slots and label_slots[0] == j:
            lines.append('    %s:' % labels.pop(0))
            label_slots.pop(0)
        r = rng.random()
        a, b, c = (rng.randrange(32) for _ in range(3))
        if r < 0.26:
            if rng.random() < 0.15:
                lines.append('    ctx->gpr[%d] = ctx->gpr[%d] %s (ctx->gpr[%d] & 63u);'
                             % (a, b, rng.choice(['<<', '>>']), c))
            else:
                lines.append('    ctx->gpr[%d] = ctx->gpr[%d] %s ctx->gpr[%d];' % (a, b, rng.choice(OPS[:6]), c))
        elif r < 0.34:
            lines.append('    ctx->gpr[%d] = (int64_t)(int32_t)(ctx->gpr[%d] + 0x%X);' % (a, b, rng.randrange(1 << 16)))
        elif r < 0.44:
            lines.append('    ' + compare(rng))
        elif r < 0.50:
            lines.append('    ctx->fpr[%d] = ctx->fpr[%d] %s ctx->fpr[%d] + 0.5;' % (a, b, rng.choice(['+', '-', '*']), c))
        elif r < 0.57 and labels:
            lines.append('    %sgoto %s;' % (cond(rng), rng.choice(labels)))
        elif r < 0.60 and labels:
            lines.append('    goto %s;' % rng.choice(labels))
        elif r < 0.65:
            lines.append('    %sreturn;' % cond(rng))
        elif r < 0.68:
            lines.append('    return;')
        elif r < 0.73:
            if rng.random() < 0.5:
                lines.append('    { g_trampoline_fn = (void(*)(void*))tramp_%d; return; }' % idx)
            else:
                lines.append('    { ctx->gpr[%d] = ctx->gpr[%d] + 0x%X; g_trampoline_fn = (void(*)(void*))tramp_%d; return; }'
                             % (a, b, rng.randrange(1 << 12), idx))
        elif r < 0.83:
            form = rng.randrange(8)
            if form == 0:
                lines.append('    ctx->lr = 0x%08X; callee_%d(ctx); DRAIN_TRAMPOLINE(ctx);' % (rng.randrange(1 << 24), idx))
            elif form == 1 and labels and (idx + j) % 3 == 0:
                # A write and a forward goto before the call, in one line.
                # The choice reads no random number, so the other lines stay those of the scratch fuzz.
                lines.append('    ctx->gpr[%d] = ctx->gpr[%d] + 1u; if (((ctx->cr >> %d) & 2)) goto %s;'
                             ' callee_%d(ctx); DRAIN_TRAMPOLINE(ctx);'
                             % (a, b, ((idx + j) % 8) * 4, labels[0], idx))
            elif form == 1:
                lines.append('    callee_%d(ctx); DRAIN_TRAMPOLINE(ctx);' % idx)
            elif form == 2:
                lines.append('    ctx->lr = 0x%08X; callee_%d(ctx); DRAIN_TRAMPOLINE(ctx); ctx->gpr[%d] = ctx->gpr[%d] + ctx->gpr[%d];'
                             % (rng.randrange(1 << 24), idx, a, b, c))
            elif form == 3:
                lines.append('    callee_%d(ctx); ctx->gpr[%d] = ctx->gpr[%d]; %sreturn;' % (idx, a, b, cond(rng)))
            elif form == 4:
                lines.append('    %sreturn; callee_%d(ctx); DRAIN_TRAMPOLINE(ctx);' % (cond(rng), idx))
            elif form == 5:
                lines.append('    callee_%d(ctx); ctx->gpr[%d] = ctx->gpr[%d]; callee_%d(ctx); DRAIN_TRAMPOLINE(ctx);' % (idx, a, b, idx))
            elif form == 6:
                lines.append('    ctx->gpr[%d] = ctx->gpr[%d] + ctx->gpr[%d]; ctx->lr = 0x%08X; callee_%d(ctx);'
                             ' DRAIN_TRAMPOLINE(ctx); ctx->cr = ctx->cr ^ 0x%X;'
                             % (a, b, c, rng.randrange(1 << 24), idx, rng.randrange(1 << 28)))
            else:
                lines.append('    callee_%d(ctx); DRAIN_TRAMPOLINE(ctx); %s{ ctx->gpr[%d] = ctx->gpr[%d]; return; }'
                             % (idx, cond(rng), a, b))
        elif r < 0.87:
            lines.append('    t%d_%d = ctx->gpr[%d] + 0x%X;' % (idx, n_tmp % 3, b, rng.randrange(1 << 16)))
            lines.append('    ctx->gpr[%d] = t%d_%d;' % (a, idx, n_tmp % 3))
            n_tmp += 1
        elif r < 0.90:
            if open_block is None:
                lines.append('    %s{' % cond(rng))
                open_block = j + 1
        elif r < 0.93:
            lines.append('    while ((ctx->xer & 0x7u) != 0u) { ctx->xer = ctx->xer - 1u; ctx->gpr[%d] = ctx->gpr[%d] + ctx->gpr[%d]; }'
                         % (a, b, c))
        elif r < 0.95:
            lines.append('    ctx->gpr[%d] = hlp_%d(ctx);' % (a, idx))
        elif r < 0.965:
            lines.append('    { uint64_t ea = ctx->gpr[5] & 0x3Cu; ctx->gpr[%d] = fake_read32(ea); ctx->reserve_addr = (uint32_t)ea;'
                         ' ctx->reserve_value = ctx->gpr[%d]; }' % (b, b))
            if rng.random() < 0.7:
                lines.append('    { uint64_t ea = ctx->gpr[5] & 0x3Cu; int _sc = (ctx->reserve_addr == (uint32_t)ea) &&'
                             ' ppu_stwcx32(ea, (uint32_t)ctx->reserve_value, (uint32_t)(ctx->gpr[%d] + 1u));'
                             ' ctx->cr = (ctx->cr & ~(0xFu << 28)) | (_sc ? (2u << 28) : 0u); ctx->reserve_addr = 0u; }' % c)
        elif r < 0.98:
            lines.append('    { uint64_t ea = ctx->gpr[5] & 0x3Cu; int _sc = (ctx->reserve_addr == (uint32_t)ea) &&'
                         ' ppu_stwcx32(ea, (uint32_t)ctx->reserve_value, (uint32_t)(ctx->gpr[%d] + 1u));'
                         ' ctx->cr = (ctx->cr & ~(0xFu << 28)) | (_sc ? (2u << 28) : 0u); ctx->reserve_addr = 0u; }' % c)
        elif r < 0.985:
            lines.append('    break_resv(ctx);')
        else:
            lines.append('    if (((ctx->cr >> %d) & 2)) { ctx->gpr[%d] = ctx->gpr[%d] ^ 0x%X; return; }'
                         % (rng.randrange(0, 29, 4), a, b, rng.randrange(1 << 20)))
    if open_block is not None:
        lines.append('    }')
    while label_slots:
        lines.append('    %s:' % labels.pop(0))
        label_slots.pop(0)
    if back_label:
        lines.append('    ctx->ctr = ctx->ctr - 1u;')
        lines.append('    if (ctx->ctr != 0u && ++trip_%d < 64) goto %s;' % (idx, back_label))
    lines.append('    return;')
    return lines


def block(rows):
    """The text of a function from its lines."""
    return '\n'.join(rows) + '\n'


def fuzz_program(seed, modules):
    """The source of the differential program of one seed, the skipped functions by reason, and the kept functions."""
    names = tuple(modules)
    rng = random.Random(seed)
    text = [PRELUDE.replace('SLOTS', str(1 + len(names)))]
    tests = []
    kept = []
    skipped = collections.Counter()
    for idx in range(FUNCTIONS):
        body = gen_function(rng, idx)
        lines = ['void f_%d(ppu_context* ctx) {' % idx] + body + ['}']
        try:
            fixed, _ = promotion.promote_function(lines, 0, len(lines))
            promotion.roundtrip(lines, fixed)
        except promotion.Skip as error:
            skipped[str(error).split(':')[0]] += 1
            continue
        kept.append(idx)
        text.append(HELPERS % {'i': idx, 'j': rng.randrange(32), 'k': rng.randrange(32)})
        text.append(block(['void f_%d_orig(ppu_context* ctx) {' % idx] + body + ['}']))
        # The pass returns the whole function with its closing brace.
        text.append(block(fixed))
        checks = []
        for slot, name in enumerate(names, 1):
            try:
                form, _ = modules[name].promote_function(lines, 0, len(lines))
            except modules[name].Skip:
                form = fixed           # the control does not promote this function
            text.append(block(['void f_%d_%s(ppu_context* ctx) {' % (idx, name)] + form[1:]))
            checks.append('        check<%d, %d>(f_%d_%s, st_%d, a, h0, seed);\n' % (idx, slot, idx, name, idx))
        tests.append(TEST % {'i': idx, 'checks': ''.join(checks)})
    text.extend(tests)
    text.append('int main() {\n')
    for idx in kept:
        text.append('    test_%d(1000 * %d + 3, %d);\n' % (idx, idx, INPUTS))
    text.append('    std::printf("FUZZ_RESULT functions=%%d inputs=%%d bad=%%llu", %d, %d, (unsigned long long)bad[0]);\n'
                % (len(kept), INPUTS))
    for slot, name in enumerate(names, 1):
        text.append('    std::printf(" %s=%%llu", (unsigned long long)bad[%d]);\n' % (name, slot))
    text.append('    std::printf("\\n");\n    return bad[0] != 0;\n}\n')
    return ''.join(text), skipped, len(kept)


def fuzz(seed, work, compiler, msvc, env, modules):
    """Build and run the differential program of one seed. Return the bad count of each form."""
    source, skipped, kept = fuzz_program(seed, modules)
    path = work/('fuzz_%d.cpp' % seed)
    path.write_text(source, encoding='utf-8')
    exe = work/('fuzz_%d.exe' % seed if msvc else 'fuzz_%d' % seed)
    level = LEVELS[seed % 3]
    if msvc:
        command = [compiler, '/nologo', '/std:c++17', '/EHsc', '/w', '/O2' if level == '-O3' else '/' + level[1:],
                   str(path), '/Fo' + str(work) + os.sep, '/Fe:' + str(exe)]
    else:
        command = [compiler, '-std=c++17', '-w', level, str(path), '-o', str(exe)]
    status, output = compile_and_run(command, exe, env, work)
    found = re.search(r'^FUZZ_RESULT (.*)$', output, re.M)
    assert found, 'fuzz program of seed %d failed (exit %s):\n%s' % (seed, status, output[-4000:])
    counts = dict((name, int(value)) for name, value in (item.split('=') for item in found.group(1).split()))
    print('FUZZ seed=%d %s kept=%d source_kb=%d bad=%d controls=%s skipped=%s' % (
        seed, level, kept, len(source) // 1024, counts['bad'],
        {name: counts[name] for name in modules}, dict(skipped)), flush=True)
    return counts


def run_fuzz(work, compiler, msvc, env, controls):
    """Part 2: the fixed pass finds no difference. Each control finds differences."""
    modules = {name: control_module(name, work) for name in controls}
    totals = collections.Counter()
    functions = 0
    for seed in SEEDS:
        counts = fuzz(seed, work, compiler, msvc, env, modules)
        functions += counts.pop('functions')
        assert counts.pop('inputs') == INPUTS
        totals.update(counts)
    assert totals['bad'] == 0, 'the fixed pass changed the behavior: %d mismatches' % totals['bad']
    for name in controls:
        assert totals[name] > 0, 'the control finds no mismatch: ' + name
    print('PASS fuzz: seeds %d..%d, %d functions, %d start contexts each, fixed mismatches %d, control mismatches %s' % (
        SEEDS[0], SEEDS[-1], functions, INPUTS, totals['bad'], {name: totals[name] for name in controls}))


# --------------------------------------------------------------------------
# Part 3 and 4: a real tree
# --------------------------------------------------------------------------


def functions(module, lines):
    """Name -> (start, end) of each lifted function of a unit."""
    found = {}
    for start, line in enumerate(lines):
        if line.startswith('void func_') and line.rstrip().endswith('{'):
            found[line.split('(')[0].split()[1]] = (start, module.function_end(lines, start))
    return found


def outside(lines, spans):
    """The lines of a unit that are not part of a function."""
    inside = set()
    for start, end in spans.values():
        inside.update(range(start, end))
    return [line for index, line in enumerate(lines) if index not in inside]


def configured_tree():
    """The lifted PPU tree of config/local.json, or None when the file is absent."""
    path = ROOT/'config/local.json'
    if not path.exists():
        return None
    config = json.loads(path.read_text(encoding='utf-8'))
    return (ROOT/config['generated']/'ppu').resolve()


def code_size(path):
    """The bytes of code in an object file: the sum of the code sections."""
    data = path.read_bytes()
    if data[:4] == b'\x7fELF':
        # ELF64: each section header holds the flags and the size of the section.
        order = '<' if data[5] == 1 else '>'
        offset, = struct.unpack_from(order + 'Q', data, 0x28)
        entry, count = struct.unpack_from(order + 'HH', data, 0x3A)
        headers = [struct.unpack_from(order + 'IIQQQQ', data, offset + index*entry) for index in range(count)]
        return sum(header[5] for header in headers if header[2] & 0x4)      # SHF_EXECINSTR
    # COFF or /bigobj COFF: the section table follows the header. Long names are in the string table.
    sig1, sig2 = struct.unpack_from('<HH', data, 0)
    if sig1 == 0 and sig2 == 0xFFFF:
        sections, sym_off, sym_count = struct.unpack_from('<III', data, 44)
        first, strings = 56, sym_off + 20*sym_count
    else:
        sections, _, sym_off, sym_count, optional = struct.unpack_from('<HIIIH', data, 2)
        first, strings = 20 + optional, sym_off + 18*sym_count
    total = 0
    for index in range(sections):
        name, virtual, _, raw = struct.unpack_from('<8sIII', data, first + 40*index)
        name = name.rstrip(b'\0')
        if name.startswith(b'/'):
            begin = int(name[1:])
            name = data[strings + begin:data.index(b'\0', strings + begin)]
        total += (virtual or raw) if name.startswith(b'.text') else 0
    return total


def size_report(tree, promoted_text, work, compiler, msvc, env):
    """Part 4: compile unit 003 in both forms. Print the code size of each object."""
    source = (tree/SIZE_UNIT).read_bytes()
    text = source.decode('utf-8', errors='surrogateescape').replace('\r\n', '\n')
    vendor = ROOT/'vendor/ps3recomp'
    include = [tree, ROOT/'src', vendor/'include',
               *(vendor/'runtime'/name for name in ('ppu', 'spu', 'memory', 'syscalls', 'platform')), vendor/'libs/video']
    work.mkdir()
    for form, unit in (('original', text), ('promoted', promoted_text)):
        path = work/('unit003_%s.cpp' % form)
        path.write_text(unit, encoding='utf-8')
        obj = work/('unit003_%s.obj' % form if msvc else 'unit003_%s.o' % form)
        # The compile options of the lifted units of the real build, with their
        # default defines: the guest code at -O2, asserts on, AVX2.
        defines = ('PPU_FM3=1', 'SPU_SIMD=1', 'SPU_FLOAT_FAST=1', 'PS3_ATOMIC_OBSERVATION=0',
                   'PS3_EXECUTION_OBSERVATION=0', 'PS3_SPURS_SCHEDULER_OBSERVATION=0', '_CRT_SECURE_NO_WARNINGS')
        if msvc:
            command = [compiler, '/nologo', '-std:c++20', '/c', '/MD', '/O2', '/Ob2', '/UNDEBUG', '/w', '/bigobj',
                       '/arch:AVX2', '/clang:-fno-strict-aliasing', '/clang:-ffp-contract=off', '/EHs', '/EHc-',
                       '/Zc:__cplusplus', '/experimental:c11atomics']
            command += ['/I' + str(item) for item in include] + ['/D' + name for name in defines] + ['/Fo' + str(obj), str(path)]
        else:
            command = [compiler, '-std=c++20', '-c', '-O2', '-UNDEBUG', '-w', '-fno-strict-aliasing', '-ffp-contract=off',
                       '-mavx2', '-mfma']
            command += ['-I' + str(item) for item in include] + ['-D' + name for name in defines] + ['-o', str(obj), str(path)]
        built = subprocess.run(command, env=env, cwd=work, capture_output=True, text=True)
        assert built.returncode == 0, 'unit 003 does not compile in the %s form:\n%s' % (
            form, (built.stdout + built.stderr)[-4000:])
        print('SIZE %s %s code_bytes=%d' % (SIZE_UNIT, form, code_size(obj)), flush=True)


def verify_tree(tree, size, work, compiler, msvc, env):
    """Part 3 on each unit of the tree. Part 4 with size. Return the count of failed checks."""
    units = sorted(path for path in tree.iterdir()
                   if path.name.startswith('ppu_recomp.cpp_') and path.suffix == '.cpp')
    assert units, 'no unit ppu_recomp.cpp_*.cpp in %s' % tree
    declared = set(re.findall(r'^void (func_[0-9A-Fa-f]+)\(ppu_context\* ctx\);$', (tree/'ppu_recomp.h').read_text(encoding='utf-8'), re.M))
    # The build uses the same set: each PPU function that a native binding can replace.
    keep = binding.pinned_functions(binding.production_contracts())
    bad = 0
    defined = set()
    pinned = 0
    promoted = 0
    skipped = collections.Counter()
    promoted_text = None
    for unit in units:
        before = unit.read_bytes().decode('utf-8', errors='surrogateescape').replace('\r\n', '\n').split('\n')
        text, done, reasons, _ = promotion.promote_text('\n'.join(before), keep)
        after = text.split('\n')
        first, second = functions(promotion, before), functions(promotion, after)
        if set(first) != set(second):
            print('FUNCTION SET DIFFERS', unit.name, len(first), len(second))
            bad += 1
        if defined & set(first):
            print('FUNCTION DEFINED TWICE', unit.name)
            bad += 1
        defined |= set(first)
        if outside(before, first) != outside(after, second):
            print('TEXT OUTSIDE THE FUNCTIONS DIFFERS', unit.name)
            bad += 1
        for name, (start, end) in first.items():
            if name not in second:
                continue
            new_start, new_end = second[name]
            if name in keep:
                # A native binding replaces the body of a pinned function. The pass leaves the text.
                if before[start:end] == after[new_start:new_end]:
                    pinned += 1
                else:
                    print('PINNED FUNCTION DIFFERS', unit.name, name)
                    bad += 1
                continue
            try:
                promotion.roundtrip(before[start:end], after[new_start:new_end])
            except AssertionError as error:
                print('ROUNDTRIP FAILS', unit.name, name, str(error)[:150])
                bad += 1
        promoted += len(done)
        skipped.update(reasons)
        if unit.name == SIZE_UNIT:
            promoted_text = text
        print('VERIFY %s functions=%d promoted=%d call_lines=%d skipped=%s' % (
            unit.name, len(first), len(done), sum(item[2] for item in done), dict(reasons)), flush=True)
    # The header declares each function of the units once. The pass changes no name.
    if declared != defined:
        print('HEADER DIFFERS: declarations %d, definitions %d' % (len(declared), len(defined)))
        bad += 1
    print('VERIFY_TREE %s units=%d functions=%d promoted=%d pinned=%d of %d skipped=%s bad=%d' % (
        'PASS' if not bad else 'FAIL', len(units), len(defined), promoted, pinned, len(keep), dict(skipped), bad))
    if size:
        size_report(tree, promoted_text, work, compiler, msvc, env)
    return bad


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--tree', type=Path, help='lifted PPU tree (its ppu directory). Default: the tree of config/local.json.')
    parser.add_argument('--size', action='store_true', help='with --tree: compile unit 003 in both forms and print the code size')
    parser.add_argument('--old', action='store_true', help='run only the control without write-back at the returns inside a line')
    parser.add_argument('--old-resv', action='store_true', help='run only the control that caches the reservation fields')
    args = parser.parse_args()
    if args.size and not args.tree:
        parser.error('--size needs --tree')
    # A manual control runs the fuzz with the fixed pass and that control only.
    manual = tuple(name for name, flag in (('old', args.old), ('old_resv', args.old_resv)) if flag)
    compiler, msvc, env = toolchain()
    failed = 0
    with tempfile.TemporaryDirectory(prefix='register-promotion-') as temporary:
        work = Path(temporary)
        if not manual:
            unit_tests(promotion)
            run_fixture(work/'fixture', compiler, msvc, env)
            for name, reason in REASONS.items():
                try:
                    unit_tests(control_module(name, work))
                except AssertionError:
                    print('REJECTED %s: %s' % (name, reason))
                else:
                    raise AssertionError('control survived the unit tests: ' + name)
            print('PASS unit tests: %d functions have their expected form. The fixture gives the same result in both forms. %d controls are rejected.'
                  % (len(EXPECTED), len(CONTROLS)))
        fuzz_dir = work/'fuzz'
        fuzz_dir.mkdir()
        run_fuzz(fuzz_dir, compiler, msvc, env, manual or FUZZ_CONTROLS)
        tree = args.tree or configured_tree()
        if tree is None:
            print('SKIP real tree: no --tree and no config/local.json')
        else:
            failed += verify_tree(tree.resolve(), args.size, work/'size', compiler, msvc, env)
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
