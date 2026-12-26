"""Native kernel of the PVS job, entry 1 (0x43C0, the job main): issue 333.

Part A audits the texts of the patch: the contract PVS_BODY and its selection, the kernel, its header,
the adapter, the operations document and the workflow step.
Part B compiles a fixture: the real adapter, the tail of the real kernel with test doubles of the
blocks, and the lifted side of the job. The transform of the binding binds the job main of the fixture
unit. Each case runs one job and compares the counters lines.
Part C makes the syntax pass of the real kernel (C) and of the real adapter (C++).
Each mutant must fail Part A or Part B. Exit code 0: all pass. 1: a failure. No options.

Windows uses MV_CLANG (clang-cl) in the environment of project.build_environment(). Linux uses CC and
CXX (default cc and c++). Scratch files go to build/self-tests/pvs-body-entry.
"""
from __future__ import annotations

from dataclasses import replace
import hashlib
import importlib.util
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
if os.name == 'nt':
    sys.path.insert(0, str(ROOT / 'scripts'))
    import project

ADAPTER = ROOT / 'src/motorstorm/pvs_kernel_adapter.cpp'
KERNEL = ROOT / 'src/motorstorm/pvs_kernel.c'
HEADER = ROOT / 'src/motorstorm/pvs_kernel.h'
BINDING = ROOT / 'scripts/native_game_binding.py'
OPERATIONS = ROOT / 'docs/OPERATIONS.md'
WORKFLOW = ROOT / '.github/workflows/source-audit.yml'
RUNTIME = ROOT / 'vendor/ps3recomp/runtime/spu'
NATIVE = ROOT / 'src/motorstorm'
WORK = ROOT / 'build/self-tests/pvs-body-entry'

UNIT = 'jobmod_056ac0eea1a6_e12270'
JOB_MAIN = UNIT + '_spu_func_000043C0'
BODY_SHA = '3f6e05be35bababe3d62f73c32ffc369c752c5442157a2d916daaf8f7fdb4630'
ENTRY_FUNCTION = 'motorstorm_pvs_entry_000043C0'
SELECT = '    if args.native_pvs:\n        selected.extend((PVS_JOB, PVS_BODY))\n'
STEP_NAME = '      - name: Native PVS kernel entry 1 (the job main)\n'
STEP = STEP_NAME + '        run: python scripts/check_pvs_body_entry.py\n'
FIELDS = ('calls kernel returns stops stop_interrupt stop_defer stop_test stop_lifted stop_state stop_leaf '
          'compared fallbacks mismatches shadow_lifted leaves follows us_return us_interrupt us_lifted '
          'us_other us_refused wall_us').split()
CLOCK = 'MOTORSTORM_PVS_CLOCK_US()=fixture_clock_us()'
_SECURE = '/D_CRT_SECURE_NO_WARNINGS'   # the real build defines it for every target (CMakeLists.txt)
# The declaration of the clock of the fixture. The adapter of the fixture build reads it before its
# first line (a forced include): the real adapter file does not name the fixture.
CLOCK_HEADER = '''/* Clock of the fixture of scripts/check_pvs_body_entry.py. */
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif
uint64_t fixture_clock_us(void);
#ifdef __cplusplus
}
#endif
'''


# ---------------------------------------------------------------- Part A: the texts

def load_binding(source=None):
    """The binding script as a module: the file of the worktree, or a mutant text."""
    path = BINDING
    if source is not None:
        WORK.mkdir(parents=True, exist_ok=True)
        path = WORK / 'binding_mutant.py'
        path.write_text(source, encoding='utf-8')
    spec = importlib.util.spec_from_file_location('pvs_body_binding', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def held_addresses(text):
    start = text.index('static const uint32_t vu_keys[')
    end = text.index('};', start)
    return {int(v, 16) & 0xffff for v in re.findall(r'0x([0-9A-Fa-f]+)u', text[start:end])}


def audit_binding(binding, source):
    """The contract PVS_BODY, its selection with PVS_JOB, and the known contracts."""
    failures = []
    body = getattr(binding, 'PVS_BODY', None)
    if body is None:
        return ['PVS_BODY is missing']
    expected = (binding.PRODUCTION.elf_sha256, BODY_SHA, JOB_MAIN, 'game_original_pvs_43C0', ENTRY_FUNCTION,
                'spu_context', 'spu/' + UNIT, '', ())
    actual = (body.elf_sha256, body.body_sha256, body.symbol, body.original, body.native, body.context,
              body.directory, body.matcher, body.windows)
    if actual != expected:
        failures.append(f'PVS_BODY must be {expected}, found {actual}')
    job = binding.PVS_JOB
    if not job.matcher or not any(w[1] <= 0x43C0 < w[1] + w[2] for w in job.windows):
        failures.append('the windows of PVS_JOB must cover 0x43C0: entry 1 uses its matcher')
    if source.count(SELECT) != 1:
        failures.append('--native-pvs must select PVS_JOB and PVS_BODY together')
    if not re.search(r'\bPVS_JOB, PVS_BODY, DEPTH_OBSERVER\b', source):
        failures.append('PVS_BODY must stand after PVS_JOB in the known contracts')
    return failures


LIFTED_UNIT = 'build/*/native-world-input/spu/' + UNIT + '/spu_recomp.c'


def lifted_body_failure(source, binding, label):
    """The body of the job main of one lifted unit must hash to the body of PVS_BODY. The unit is
    the tree after the binding (the body is under the original of the contract; the symbol of the
    contract then names a forwarder of one line) or before it (the body is under the symbol).
    None when the body is the known one."""
    contract = binding.PVS_BODY
    for symbol in (contract.original, contract.symbol):
        try:
            match, end = binding.definition(source, symbol, contract.context)
        except ValueError:
            continue
        body = source[match.start():end].replace(b'\r\n', b'\n')
        if symbol == contract.original:
            body = body.replace(contract.original.encode(), contract.symbol.encode(), 1)
        digest = hashlib.sha256(body).hexdigest()
        if digest != contract.body_sha256:
            return (f'{label}: the body of the job main ({symbol}) hashes to {digest}; '
                    f'PVS_BODY names {contract.body_sha256}')
        return None
    return f'{label}: the definition of the job main is not in the unit ({contract.symbol} or {contract.original})'


def lifted_body_audit(binding):
    """The real lifted body of 0x43C0 against PVS_BODY.body_sha256, when a build tree of this
    checkout holds the unit. Without a build tree the generic case `body identity` of
    scripts/check_native_game_binding.py refuses a changed body on every transformed contract."""
    failures = []
    units = sorted(ROOT.glob(LIFTED_UNIT))
    if not units:
        print('pvs body entry: the lifted unit is not in this tree (no build tree); the generic case '
              'body identity of check_native_game_binding.py refuses a changed body')
    for unit in units:
        failure = lifted_body_failure(unit.read_bytes(), binding, str(unit.relative_to(ROOT)))
        if failure:
            failures.append(failure)
        else:
            print(f'pvs body entry: the lifted body of 0x43C0 in {unit.relative_to(ROOT)} is the body of PVS_BODY')
    return failures


def lifted_body_mutant(binding):
    """One byte added in the body of the lifted job main must be named."""
    failures = []
    contract = binding.PVS_BODY
    for unit in sorted(ROOT.glob(LIFTED_UNIT)):
        source = unit.read_bytes()
        if lifted_body_failure(source, binding, str(unit.relative_to(ROOT))):
            continue
        try:
            match, end = binding.definition(source, contract.original, contract.context)
        except ValueError:
            match, end = binding.definition(source, contract.symbol, contract.context)
        brace = source.index(b'{', match.start())
        edited = source[:brace] + b' ' + source[brace:]
        if lifted_body_failure(edited, binding, 'one byte added in the body') is None:
            failures.append('audit mutant survived: lifted body edit')
    return failures


def audit_kernel(text):
    failures = []
    for line in (
            '   1. 0x043C0  (motorstorm_pvs_entry_000043C0).',
            '    return (a == 0x04030u) || (a == 0x043C0u);',
            '    case 0x04030u: return vu_b_004030(ctx, s);\n    case 0x043C0u: return vu_b_0043C0(ctx, s);',
            'const MotorstormPvsExtent motorstorm_pvs_extents[2] = {{0x04030u}, {0x043C0u}};',
            'const uint32_t motorstorm_pvs_extent_count = 2;',
            'void motorstorm_pvs_entry_00004030(spu_context* ctx) { motorstorm_pvs_enter(ctx, 0u); }\n'
            'void motorstorm_pvs_entry_000043C0(spu_context* ctx) { motorstorm_pvs_enter(ctx, 1u); }',
            'static vu_status vu_b_0043C0(spu_context* ctx, MotorstormPvsState* s) {'):
        if text.count(line) != 1:
            failures.append(f'the kernel must hold one time: {line[:60]}')
    used = held_addresses(text)
    for address in (0x4030, 0x43C0):
        if address >> 2 not in used:
            failures.append(f'the kernel must hold 0x{address:04X}')
    for address in (0x4218, 0x4238):
        if address >> 2 in used:
            failures.append(f'the kernel must not hold 0x{address:04X}: the code reads and writes channels')
    return failures


def audit_header(text):
    failures = []
    for line in ('void motorstorm_pvs_entry_000043C0(spu_context* ctx);',
                 'uint32_t motorstorm_pvs_entry_count(void);',
                 'void motorstorm_pvs_entry_counters(uint32_t index, uint64_t out[7]);',
                 'void motorstorm_pvs_entry_exit_counters(uint32_t index, uint64_t out[7]);',
                 'void motorstorm_pvs_entry_stop_counters(uint32_t index, uint64_t out[MOTORSTORM_PVS_STOP_COUNT]);',
                 'void motorstorm_pvs_time_counters(uint32_t index, uint64_t out[6]);'):
        if text.count(line) != 1:
            failures.append(f'the header must declare one time: {line}')
    return failures


ADAPTER_LINES = (
    'void game_original_pvs_43C0(spu_context* ctx);',
    '    {0x4030u, game_original_pvs_4030, game_pvs_4030_code_matches},\n'
    '    {0x43C0u, game_original_pvs_43C0, game_pvs_4030_code_matches},',
    'static_assert(kEntryCount == 2);',
    'constexpr const char* kPrefix[kEntryCount] = {"[native-pvs] ", "[native-pvs] body "};',
    'std::atomic<uint64_t> g_calls[kEntryCount]',
    'StopSite g_stop_sites[kEntryCount][64] = {};',
    '    StopSite* const sites = g_stop_sites[index];',
    '    if (index >= kEntryCount) {',
    '    if (index >= motorstorm_pvs_extent_count) {\n        kEntries[index].original(ctx);\n',
    '    if (mode == MOTORSTORM_PVS_REFERENCE) {\n'
    '        kEntries[index].original(ctx); /* the reference mode: no kernel and no time counter */\n'
    '        return;\n'
    '    }\n'
    '    const uint64_t t0 = MOTORSTORM_PVS_CLOCK_US();',
    '        add_time(index, 4, t0); /* refused */',
    '        ran(ctx, state, index);\n        add_time(index, time_class(state), t0);',
    '    const bool compared = shadow(ctx, index, state);\n    add_time(index, 3, t0); /* a shadow run */',
    '    if (state.exit_kind == MOTORSTORM_PVS_EXIT_STOP && state.stop_reason == MOTORSTORM_PVS_STOP_INTERRUPT) return 1;',
    '    if (state.exit_kind == MOTORSTORM_PVS_EXIT_STOP && state.stop_reason == MOTORSTORM_PVS_STOP_LIFTED) return 2;',
    '"%sstop site=%05X reason=%s events=%03X count=%llu\\n", kPrefix[index], site.address,',
    '"%sstop sites=%u other=%llu\\n", kPrefix[index], n,',
    '    out[5] = elapsed_us();',
)
ADAPTER_BANNED = ('"PM service"', 'g_spu_pm_svc_on', 'report();', 'print_stop_sites();', 'note_stop(*ctx, state);')


def audit_adapter(text):
    failures = []
    for line in ADAPTER_LINES:
        if text.count(line) != 1:
            failures.append(f'the adapter must hold one time: {line[:64]}')
    for line in ADAPTER_BANNED:
        if line in text:
            failures.append(f'the adapter must not hold: {line}')
    if text.count('report(index);') != 2 or text.count('        ran(ctx, state, index);') != 1:
        failures.append('the native branch and the shadow branch must count the run and print the line of the entry')
    # The reference mode (mode 0) must not change: no clock read and no time counter before its return.
    enter = text[text.index('void enter(spu_context* ctx, uint32_t index) {'):]
    before = enter[:enter.index('    if (mode == MOTORSTORM_PVS_REFERENCE) {')]
    if any(part in before for part in ('CLOCK_US', 'note_wall(', 'add_time(')):
        failures.append('the reference mode must not read the clock or count time')
    return failures


def audit_documents(operations, workflow):
    failures = []
    for line in ('entry 0 and `[native-pvs] body calls=N ...` for', 'The PM\nservice (`SPU_PM_NATIVE_SVC=1`) does not refuse the kernel',
                 'us_refused=N wall_us=N`'):
        if operations.count(line) != 1:
            failures.append(f'docs/OPERATIONS.md must hold one time: {line[:50]}')
    # The step runs in both jobs. Its place is not a contract: each new check adds its step between
    # the vehicle step check and this one. The other kernel checks count their step the same way.
    if workflow.count(STEP) != 2:
        failures.append('source-audit.yml must run check_pvs_body_entry.py in both jobs')
    return failures


def audit(adapter, kernel, header, binding, binding_source, operations, workflow):
    return [*audit_binding(binding, binding_source), *audit_kernel(kernel), *audit_header(header),
            *audit_adapter(adapter), *audit_documents(operations, workflow)]


def changed(text, replacements, count=1):
    for old, new in replacements:
        assert text.count(old) == count, (text.count(old), old[:60])
        text = text.replace(old, new)
    return text


# A mutant is (name, file, old, new[, count]). Each must make the audit fail.
AUDIT_MUTANTS = (
    ('selection: --native-pvs binds PVS_JOB only', BINDING, SELECT,
     '    if args.native_pvs:\n        selected.append(PVS_JOB)\n'),
    ('selection: PVS_BODY is not a known contract', BINDING, 'PVS_JOB, PVS_BODY, DEPTH_OBSERVER', 'PVS_JOB, DEPTH_OBSERVER'),
    ('contract: PVS_BODY has a matcher', BINDING,
     "    'motorstorm_pvs_entry_000043C0', context='spu_context', directory='spu/jobmod_056ac0eea1a6_e12270')",
     "    'motorstorm_pvs_entry_000043C0', context='spu_context', directory='spu/jobmod_056ac0eea1a6_e12270', matcher='m')"),
    ('contract: the body identity is not the lifted job main', BINDING, BODY_SHA, '0' * 64),
    ('adapter: mixed objects run the lifted function of entry 0', ADAPTER,
     '    if (index >= motorstorm_pvs_extent_count) {\n        kEntries[index].original(ctx);\n',
     '    if (index >= motorstorm_pvs_extent_count) {\n        kEntries[0].original(ctx);\n'),
    ('kernel: entry 1 is not an entry of the kernel', KERNEL,
     '    return (a == 0x04030u) || (a == 0x043C0u);', '    return (a == 0x04030u);'),
    ('kernel: entry 1 starts at 0x4030', KERNEL, 'motorstorm_pvs_extents[2] = {{0x04030u}, {0x043C0u}};',
     'motorstorm_pvs_extents[2] = {{0x04030u}, {0x04030u}};'),
    ('kernel: one extent', KERNEL, 'motorstorm_pvs_extent_count = 2;', 'motorstorm_pvs_extent_count = 1;'),
    ('kernel: the entry function passes index 0', KERNEL,
     'void motorstorm_pvs_entry_000043C0(spu_context* ctx) { motorstorm_pvs_enter(ctx, 1u); }',
     'void motorstorm_pvs_entry_000043C0(spu_context* ctx) { motorstorm_pvs_enter(ctx, 0u); }'),
    ('kernel: vu_start sends 0x43C0 to another block', KERNEL,
     '    case 0x043C0u: return vu_b_0043C0(ctx, s);', '    case 0x043C0u: return vu_b_0042C8(ctx, s);'),
    ('header: the entry function is not declared', HEADER, 'void motorstorm_pvs_entry_000043C0(spu_context* ctx);', ''),
    ('adapter: the entry is not bound', ADAPTER,
     '    {0x43C0u, game_original_pvs_43C0, game_pvs_4030_code_matches}, /* the windows of entry 0 cover 0x43C0 */', ''),
    ('adapter: one entry', ADAPTER, 'static_assert(kEntryCount == 2);', 'static_assert(kEntryCount == 1);'),
    ('adapter: the PM service refuses again', ADAPTER,
     '    if (!spu_native_owned_run_ok(ctx, kEntries[index].address)) return "owned stop list";\n',
     '    if (g_spu_pm_svc_on) return "PM service";\n'
     '    if (!spu_native_owned_run_ok(ctx, kEntries[index].address)) return "owned stop list";\n'),
    ('adapter: the body line prints entry 0', ADAPTER, '        report(index); /* also at a hand-off',
     '        report(0); /* also at a hand-off'),
    ('adapter: no line after a native run', ADAPTER,
     '        report(index); /* also at a hand-off: the lifted drain goes on at ctx->pc */\n', ''),
    ('adapter: the run counts entry 0', ADAPTER, '        ran(ctx, state, index);', '        ran(ctx, state, 0);'),
    ('adapter: the counters are not per entry', ADAPTER, 'std::atomic<uint64_t> g_calls[kEntryCount]',
     'std::atomic<uint64_t> g_calls[1]'),
    ('adapter: the reference mode reads the clock', ADAPTER,
     '    if (mode == MOTORSTORM_PVS_REFERENCE) {\n        kEntries[index].original(ctx);',
     '    note_wall(MOTORSTORM_PVS_CLOCK_US());\n    if (mode == MOTORSTORM_PVS_REFERENCE) {\n        kEntries[index].original(ctx);'),
    ('adapter: the time of a stop goes to the class of the return', ADAPTER,
     'state.stop_reason == MOTORSTORM_PVS_STOP_INTERRUPT) return 1;', 'state.stop_reason == MOTORSTORM_PVS_STOP_INTERRUPT) return 0;'),
    ('adapter: the refusals have no time', ADAPTER, '        add_time(index, 4, t0); /* refused */\n', ''),
    ('adapter: the stop sites of entry 1 count in the table of entry 0', ADAPTER,
     '    StopSite* const sites = g_stop_sites[index];', '    StopSite* const sites = g_stop_sites[0];'),
    ('document: the body line is not documented', OPERATIONS, 'entry 0 and `[native-pvs] body calls=N ...` for',
     'entry 0.'),
    ('workflow: the check does not run', WORKFLOW, STEP, '', 2),
)


# ---------------------------------------------------------------- Part B: the fixture

FIXTURE_H = r'''#pragma once
/* Test state of the fixture of scripts/check_pvs_body_entry.py. The lifted unit, the kernel tail
   and the adapter are translation units of C and of C++. */
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif
extern uint64_t fixture_clock;      /* the clock of the time counters of the adapter, in microseconds */
extern int t_match;                 /* the code identity matcher of the binding answers yes (1) or no (0) */
extern int t_stop;                  /* 1: the job main stops inside the critical section. 0: it ends with a return */
extern int t_stop_reason;           /* the reason of that stop (MOTORSTORM_PVS_STOP_*) */
extern int t_entry0_interrupt;      /* entry 0 stops at 0x4118 on an interrupt (1) or at 0x4238 on lifted code (0) */
extern int t_lock, t_unlock, t_work; /* the critical section of the job main */
extern int t_lifted_body;           /* runs of the lifted job main */
extern int t_lifted_tail;           /* runs of the lifted code at 0x51D0 after a stop of the kernel */
extern int t_prologue_tail;         /* runs of the lifted code at 0x4118 after a stop of entry 0 */
extern int t_ch69;                  /* writes to channel 69 */
extern int t_job_runs;              /* runs of lifted 0x4238 */
uint64_t fixture_clock_us(void);
#ifdef __cplusplus
}
#endif
'''

UNIT_BEFORE = r'''/* The lifted side of the PVS job for scripts/check_pvs_body_entry.py: the lifted job main, lifted
   0x4238 and the lifted tails, with models of the runtime functions of the lifted path. The
   transform of the binding renames the job main and adds the entry wrapper (the bound build). The
   lifted statements follow the unit jobmod_056ac0eea1a6_e12270. */
#include "spu_helpers.h"
#include "pvs_fixture.h"
#include "pvs_kernel.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* The lifted name of the job main: the definition comes after lifted 0x4238, which calls it. The
   transform of the binding moves the lifted name to the entry wrapper at the end of the unit. */
void jobmod_056ac0eea1a6_e12270_spu_func_000043C0(spu_context* ctx);

void spu_wrch(spu_context* ctx, uint32_t channel, u128 value);
'''

JOB_MAIN_TEXT = r'''void jobmod_056ac0eea1a6_e12270_spu_func_000043C0(spu_context* ctx) {
    /* The job main 0x43C0: the critical section (lock, work, unlock), then the return. The work
       costs 11 microseconds of the clock. Lifted code inside the critical section (0x51D0) does the
       unlock: a stop there hands the code to that lifted code. */
    fixture_clock += 11;
    ++t_lifted_body;
    ++t_lock;
    ++t_work;
    if (t_stop_reason) {
        ctx->pc = 0x51D0u;
        g_spu_trampoline_fn = spu_indirect_branch;
        return;
    }
    ++t_unlock;
    ctx->pc = ctx->gpr[0]._u32[0] & 0x3ffffu; /* bi r0: the return address of the call in 0x4238 */
    g_spu_trampoline_fn = spu_indirect_branch;
    return;
}'''

UNIT_AFTER = r'''

/* ---- The test state ---- */
uint64_t fixture_clock = 0;
int t_match = 1, t_stop = 0, t_stop_reason = 0, t_entry0_interrupt = 0;
int t_lock = 0, t_unlock = 0, t_work = 0, t_lifted_body = 0, t_lifted_tail = 0, t_prologue_tail = 0;
int t_ch69 = 0, t_job_runs = 0;

uint64_t fixture_clock_us(void) { return fixture_clock; }

/* The switch readers of the runtime (spu_channels.c read the environment when a gate is clear).
   The fixture has one setting: owned jobs on, the observed pass and the image pass off. */
int spu_native_owned_enabled(void) { return 1; }
int spu_native_owned_observed(void) { return 0; }
int spu_native_owned_image(void) { return 0; }

static void fixture_lifted_4238(spu_context* ctx);

/* 0x51D0: lifted code inside the critical section of the job main, after a stop of the kernel. It
   unlocks and comes back at the return address of its frame, as the lifted job main does (bi r0:
   the link register is 0x4268, the statement after the call in 0x4238). */
static void fixture_lifted_51D0(spu_context* ctx) {
    ++t_lifted_tail;
    ++t_unlock;
    ctx->pc = 0x4268u;
    g_spu_trampoline_fn = spu_indirect_branch;
}

/* 0x4118: lifted code after the stop of entry 0 on a pending interrupt: the DMA GET of the arg
   block (0x41E0), the tag wait (0x4218), then the jump to 0x4238. */
static void fixture_lifted_4118(spu_context* ctx) {
    ++t_prologue_tail;
    ctx->pc = 0x4238u;
    g_spu_trampoline_fn = fixture_lifted_4238;
}

/* Lifted 0x4238 (unit lines 134 to 192): the link register goes to r80, one write to channel 69
   (line 184), the direct call of the job main in the bracket of a direct call (lines 186 to 190),
   then the statements at 0x4268 in the same lifted function: the second write to channel 69 (unit
   line 194) and the return of 0x4238 to the policy module (bi r0). The drain of the bracket comes
   back when the callee returns to 0x4268 by an indirect branch. A job main that does not come back
   at 0x4268 runs 0x4238 again: the fourth run is the error of the fixture. */
static void fixture_lifted_4238(spu_context* ctx) {
    ++t_job_runs;
    if (t_job_runs > 3) {
        fprintf(stderr, "FIXTURE lifted 0x4238 runs again: the job main does not return to 0x4268\n");
        abort();
    }
    ctx->gpr[80] = ctx->gpr[0];
    spu_wrch(ctx, 69u, spu_ila(0));
    {
        const int32_t _si = (int32_t)ctx->image_id;
        const uint32_t _sr = ctx->drain_ret_pc;
        ctx->gpr[0] = spu_link(0x4268);
        ctx->drain_ret_pc = 0x4268;
        ctx->host_depth++;
        jobmod_056ac0eea1a6_e12270_spu_func_000043C0(ctx);
        spu_drain_call(ctx, 0x4268);
        ctx->host_depth--;
        ctx->drain_ret_pc = _sr;
        ctx->image_id = _si;
    }
    /* 0x4268 */
    spu_wrch(ctx, 69u, spu_ila(0));
    ctx->gpr[0] = ctx->gpr[80];
    ctx->pc = ctx->gpr[0]._u32[0] & 0x3ffffu;
    g_spu_trampoline_fn = spu_indirect_branch;
}

/* Lifted 0x4030 of the reference mode (the original of entry 0): the prologue ends with the jump to
   0x4238. */
void game_original_pvs_4030(spu_context* ctx) {
    ctx->pc = 0x4238u;
    g_spu_trampoline_fn = fixture_lifted_4238;
}

/* ---- Models of the runtime functions of the lifted path ---- */
static void (*lift_of(uint32_t pc))(spu_context*) {
    switch (pc) {
        case 0x4118u: return fixture_lifted_4118;
        case 0x4238u: return fixture_lifted_4238;
        case 0x51D0u: return fixture_lifted_51D0;
        default: return 0;
    }
}

/* spu_indirect_branch (spu_channels.c): the resolver runs the lifted function at ctx->pc. */
void spu_indirect_branch(spu_context* ctx) {
    void (*fn)(spu_context*) = lift_of(ctx->pc & 0x3ffffu);
    if (!fn) {
        fprintf(stderr, "FIXTURE spu_indirect_branch: no lifted function at %05X\n", ctx->pc & 0x3ffffu);
        abort();
    }
    fn(ctx);
}

/* spu_drain_call (spu_drain.c): the fast return (1034 to 1053), then spu_drain_call_scoped_body_impl
   (699 to 1006): the loop over the trampolines (700 to 967), the return at the return address
   (968), and the resume at the lifted function of ctx->pc when the callee came back at another
   address (987 to 998). A job main that comes back at 0x4238 runs the caller from 0x4238 again. */
void spu_drain_call(spu_context* ctx, uint32_t return_pc) {
    const uint32_t ret = return_pc & 0x3ffffu;
    if ((ctx->host_depth < 512u) && (ctx->pc & 0x3ffffu) == ret &&
        (!g_spu_trampoline_fn || g_spu_trampoline_fn == spu_indirect_branch)) {
        g_spu_trampoline_fn = 0;
        ctx->drain_ret_pc = 0;
        return;
    }
    for (;;) {
        while (g_spu_trampoline_fn) {
            if (g_spu_trampoline_fn == spu_indirect_branch && (ctx->pc & 0x3ffffu) == ret) {
                g_spu_trampoline_fn = 0;
                ctx->drain_ret_pc = 0;
                return;
            }
            void (*fn)(spu_context*) = g_spu_trampoline_fn;
            g_spu_trampoline_fn = 0;
            if (!fn) fn = lift_of(ctx->pc & 0x3ffffu);
            if (!fn) {
                fprintf(stderr, "FIXTURE spu_drain_call: no lifted function at %05X\n", ctx->pc & 0x3ffffu);
                abort();
            }
            fn(ctx);
        }
        if ((ctx->pc & 0x3ffffu) == ret) {
            ctx->drain_ret_pc = 0;
            return;
        }
        if (!lift_of(ctx->pc & 0x3ffffu)) {
            fprintf(stderr, "FIXTURE spu_drain_call: no lifted function at %05X to resume\n", ctx->pc & 0x3ffffu);
            abort();
        }
        g_spu_trampoline_fn = spu_indirect_branch;   /* the resume at the lifted entry of ctx->pc */
    }
}

/* spu_wrch (spu_channels.c): counts the writes of channel 69. */
void spu_wrch(spu_context* ctx, uint32_t channel, u128 value) {
    (void)value;
    if (channel == 69u) ++t_ch69;
}

/* The code identity matcher of the binding: native_game_binding.py makes it for PVS_JOB (a memcmp
   of 0x12580 + 0xB0 bytes). The model holds the admission time of a call: 3 microseconds. */
int game_pvs_4030_code_matches(const spu_context* ctx) {
    (void)ctx;
    fixture_clock += 3;
    return t_match;
}

/* The symbols of the runtime that the adapter reaches: definitions of the fixture. */
SPU_THREAD_LOCAL void (*g_spu_trampoline_fn)(spu_context*) = 0;
int g_spu_ls_watch_n = -1;
int g_spu_job_dump = 0;
int g_spu_pm_svc_on = 0;
int spu_pm_svc_can_run(const spu_context* ctx, uint32_t pc) {
    (void)ctx;
    (void)pc;
    return 0;
}
void spu_job_dump_probe(const struct spu_context* ctx, uint32_t pc) {
    (void)ctx;
    (void)pc;
}
/* The inline functions of the runtime headers reach these two on Linux (the linker needs them). */
void spu_ls_watch_slow(uint32_t lsa, int is_write, const uint8_t* p, uint32_t pc, uint32_t lr) {
    (void)lsa; (void)is_write; (void)p; (void)pc; (void)lr;
}
void spu_pm_fill_note(spu_context* ctx, uint32_t lsa, const void* bytes16, const char* src) {
    (void)ctx; (void)lsa; (void)bytes16; (void)src;
}
void spu_lockline_lock(void) {}
void spu_lockline_unlock(void) {}

/* ---- The cases ---- */
static spu_context g_context;

/* One thread of a job: image 210 at 0x4000, the policy on, no probe, no interrupt. The policy
   module has called 0x4238 (link register 0x162BC). Each case starts from this state. */
static void fixture_thread(void) {
    memset(&g_context, 0, sizeof g_context);
    g_context.image_id = 210;
    g_context.ls = g_context.ls_store;
    g_context.status = SPU_STATUS_RUNNING;
    g_context.policy_mode = 1;
    g_context.event_mask = 0x7ffu;
    g_context.resident_code[0].image_id = 210;
    g_context.resident_code[0].lsa = 0x4000u;
    g_context.resident_code[0].size = 0x12580u;
    g_spu_admission = SPU_ADM_GATE;
    g_context.gpr[0] = spu_ila(0x162BCu);
    g_context.drain_ret_pc = 0x162BCu;
    g_context.host_depth = 1;
}

/* The bracket of the policy module: a direct call of lifted 0x4238, then its drain. The state of
   the context is that of the caller (fixture_thread, or a case that changes one field). */
static int run_job_state(void) {
    g_context.pc = 0x4238u;
    fixture_lifted_4238(&g_context);
    spu_drain_call(&g_context, 0x162BCu);
    g_context.host_depth = 0;
    return g_context.pc == 0x162BCu;
}

static int run_job(void) {
    fixture_thread();
    return run_job_state();
}

/* The bracket of the lifted drain around the entry function of the binding (0x4030). */
static int run_entry0(void) {
    fixture_thread();
    motorstorm_pvs_enter(&g_context, 0u);
    spu_drain_call(&g_context, 0x162BCu);
    g_context.host_depth = 0;
    return g_context.pc == 0x162BCu;
}

static int check(int condition, const char* what) {
    if (!condition) fprintf(stderr, "CASE FAIL %s\n", what);
    return condition;
}

static int counters(uint32_t index, unsigned at) {
    uint64_t out[7];
    motorstorm_pvs_entry_counters(index, out);
    return out[at] == 1;
}

static int exits(uint32_t index, unsigned at, uint64_t expected) {
    uint64_t out[7];
    motorstorm_pvs_entry_exit_counters(index, out);
    return out[at] == expected;
}

static int times(uint32_t index, unsigned at, uint64_t expected) {
    uint64_t out[6];
    motorstorm_pvs_time_counters(index, out);
    return out[at] == expected;
}

static int stops(uint32_t index, unsigned at, uint64_t expected) {
    uint64_t out[MOTORSTORM_PVS_STOP_COUNT];
    motorstorm_pvs_entry_stop_counters(index, out);
    return out[at] == expected;
}

/* The kernel runs the job main: one lock, one unlock, no lifted code of the job main. */
static int case_native(void) {
    int ok = run_job();
    ok &= check(t_ch69 == 2 && t_lock == 1 && t_unlock == 1 && t_work == 1, "one job main with the two channel writes of 0x4238");
    ok &= check(t_lifted_body == 0 && t_lifted_tail == 0 && t_prologue_tail == 0, "no lifted code of the job ran");
    ok &= check(motorstorm_pvs_entry_count() == 2, "two entries");
    ok &= check(counters(1, 0) && counters(1, 1) && !counters(1, 3) && !counters(1, 4), "entry 1: one call, one kernel run, no refusal, no stop");
    ok &= check(exits(1, MOTORSTORM_PVS_EXIT_RETURN, 1) && exits(1, MOTORSTORM_PVS_EXIT_STOP, 0), "the kernel run returned");
    ok &= check(times(1, 0, 14) && times(1, 5, 14), "the time of the return holds the admission and the job main");
    ok &= check(!counters(0, 0), "entry 0 has no call");
    return ok;
}

/* The kernel stops inside the critical section on an interrupt. The lifted code at 0x51D0 unlocks.
   The entry function does not run again. */
static int case_stop(void) {
    t_stop = 1;
    t_stop_reason = MOTORSTORM_PVS_STOP_INTERRUPT;
    int ok = run_job();
    ok &= check(t_ch69 == 2 && t_lock == 1 && t_unlock == 1 && t_lifted_tail == 1 && t_lifted_body == 0,
                "one lock, the lifted tail unlocks, the lifted job main does not run");
    ok &= check(counters(1, 0) && counters(1, 1) && counters(1, 4), "entry 1: one call, one kernel run, one stop");
    ok &= check(stops(1, MOTORSTORM_PVS_STOP_INTERRUPT, 1) && stops(1, MOTORSTORM_PVS_STOP_LIFTED, 0), "the stop has reason interrupt");
    ok &= check(exits(1, MOTORSTORM_PVS_EXIT_RETURN, 0) && exits(1, MOTORSTORM_PVS_EXIT_STOP, 1), "the exit is STOP");
    ok &= check(times(1, 1, 14) && times(1, 0, 0), "the time of the stop is in us_interrupt");
    return ok;
}

/* The reference mode (MS_NATIVE_PVS=0): the lifted job main runs. No counter of the kernel, no time. */
static int case_reference(void) {
    motorstorm_pvs_set_mode(MOTORSTORM_PVS_REFERENCE);
    int ok = run_job();
    ok &= check(t_ch69 == 2 && t_lock == 1 && t_unlock == 1 && t_lifted_body == 1, "the lifted job main ran one time");
    ok &= check(counters(1, 0) && !counters(1, 1) && !counters(1, 3), "entry 1: one call, no kernel run, no refusal");
    uint64_t out[6];
    motorstorm_pvs_time_counters(1, out);
    ok &= check(out[0] == 0 && out[1] == 0 && out[2] == 0 && out[3] == 0 && out[4] == 0 && out[5] == 0, "the reference mode has no time counter");
    return ok;
}

/* The admission refuses (the code identity): the lifted job main runs from its first statement. */
static int case_fallback(void) {
    t_match = 0;
    int ok = run_job();
    ok &= check(t_ch69 == 2 && t_lock == 1 && t_unlock == 1 && t_lifted_body == 1, "the lifted job main ran one time");
    ok &= check(counters(1, 0) && !counters(1, 1) && counters(1, 3), "entry 1: one call, no kernel run, one refusal");
    ok &= check(times(1, 4, 3) && times(1, 0, 0), "the time of the refusal holds the admission");
    return ok;
}

/* The shadow mode: the kernel runs on the copy, the lifted job main on the live context. */
static int case_shadow(void) {
    motorstorm_pvs_set_mode(MOTORSTORM_PVS_SHADOW);
    int ok = run_job();
    ok &= check(t_ch69 == 2 && t_lock == 2 && t_unlock == 2 && t_lifted_body == 1, "the kernel copy and the lifted code ran the job main");
    ok &= check(counters(1, 0) && counters(1, 1) && counters(1, 2) && !counters(1, 5) && !counters(1, 6),
                "entry 1: one call, one kernel run, one comparison, no mismatch, no stop before lifted code");
    ok &= check(times(1, 3, 25) && times(1, 0, 0), "the time of the shadow run is in us_other");
    return ok;
}

/* The path of the race: the run of entry 0 stops at 0x4238 (the tag wait is lifted), lifted 0x4238
   calls entry 1, and the kernel runs the job main. */
static int case_entry0(void) {
    int ok = run_entry0();
    ok &= check(t_ch69 == 2 && t_lock == 1 && t_unlock == 1 && t_lifted_body == 0 && t_prologue_tail == 0, "the job main ran in the kernel");
    ok &= check(counters(0, 0) && counters(0, 1) && counters(0, 4), "entry 0: one call, one kernel run, one stop");
    ok &= check(stops(0, MOTORSTORM_PVS_STOP_LIFTED, 1) && stops(0, MOTORSTORM_PVS_STOP_INTERRUPT, 0), "the stop of entry 0 has reason lifted");
    ok &= check(times(0, 2, 5), "the time of the stop of entry 0 is in us_lifted");
    ok &= check(counters(1, 0) && counters(1, 1) && !counters(1, 4) && times(1, 0, 14), "entry 1: one call, one return");
    return ok;
}

/* Entry 0 stops at 0x4118 on the pending event 002 (a DMA list stall notification). The lifted tail
   (0x4118 to 0x4238) runs, then entry 1. */
static int case_entry0_interrupt(void) {
    t_entry0_interrupt = 1;
    int ok = run_entry0();
    ok &= check(t_ch69 == 2 && t_prologue_tail == 1 && t_unlock == 1 && t_lifted_body == 0, "the lifted tail of the prologue ran, then the kernel ran the job main");
    ok &= check(stops(0, MOTORSTORM_PVS_STOP_INTERRUPT, 1) && stops(0, MOTORSTORM_PVS_STOP_LIFTED, 0), "the stop of entry 0 has reason interrupt");
    ok &= check(times(0, 1, 5) && times(0, 2, 0), "the time of the stop of entry 0 is in us_interrupt");
    ok &= check(counters(1, 1) && times(1, 0, 14), "entry 1: one kernel run that returned");
    return ok;
}

/* The Deck default: the PM service is on. The kernel must run. */
static int case_pm_service(void) {
    g_spu_pm_svc_on = 1;
    int ok = run_job();
    ok &= check(t_ch69 == 2 && t_unlock == 1 && t_lifted_body == 0, "the kernel ran the job main under the PM service");
    ok &= check(counters(1, 1) && !counters(1, 3), "entry 1: one kernel run, no refusal");
    return ok;
}

/* Entry 1 is refused by a pending event: the lifted job main runs from its first statement. */
static int case_pending_event(void) {
    fixture_thread();
    g_context.list_stall_mask = 1u; /* a parked list: the kernel is not exact for it */
    int ok = run_job_state();
    ok &= check(t_ch69 == 2 && t_lock == 1 && t_unlock == 1 && t_lifted_body == 1, "the lifted job main ran one time");
    ok &= check(counters(1, 0) && !counters(1, 1) && counters(1, 3), "entry 1: one call, no kernel run, one refusal");
    ok &= check(times(1, 4, 3) && times(1, 0, 0), "the time of the refusal holds the admission");
    return ok;
}

/* Mixed objects: the adapter holds two entries, the kernel object one extent. The lifted function
   of entry 1 runs. The lifted function of entry 0 does not run, and the kernel does not start. */
static int case_mixed(void) {
    int ok = run_job();
    ok &= check(t_ch69 == 2 && t_lock == 1 && t_unlock == 1 && t_lifted_body == 1, "the lifted job main ran one time");
    ok &= check(!counters(1, 0) && !counters(1, 1) && !counters(1, 3), "entry 1: no count, no kernel run, no refusal");
    ok &= check(!times(1, 4, 3) && !times(1, 0, 14), "entry 1: no time counter");
    ok &= check(!counters(0, 0), "entry 0 has no call");
    return ok;
}

int main(int argc, char** argv) {
    if (argc != 2) return 2;
    const char* name = argv[1];
    int ok;
    if (!strcmp(name, "native")) ok = case_native();
    else if (!strcmp(name, "stop")) ok = case_stop();
    else if (!strcmp(name, "reference")) ok = case_reference();
    else if (!strcmp(name, "fallback")) ok = case_fallback();
    else if (!strcmp(name, "shadow")) ok = case_shadow();
    else if (!strcmp(name, "entry0")) ok = case_entry0();
    else if (!strcmp(name, "entry0_interrupt")) ok = case_entry0_interrupt();
    else if (!strcmp(name, "pm_service")) ok = case_pm_service();
    else if (!strcmp(name, "pending_event")) ok = case_pending_event();
    else if (!strcmp(name, "mixed")) ok = case_mixed();
    else return 2;
    printf("CASE %s %s\n", name, ok ? "OK" : "FAIL");
    return ok ? 0 : 1;
}
'''

DOUBLES = r'''/* Test doubles of the kernel blocks and the tail of src/motorstorm/pvs_kernel.c (from vu_start to
   the end of the file) for scripts/check_pvs_body_entry.py. */
#include "pvs_kernel.h"
#include "pvs_fixture.h"
#ifdef PVS_FIXTURE_UNBOUND
#include <stdio.h>
#include <stdlib.h>
/* The mutant "the entry is not bound": the adapter names the original of entry 1, and the build
   did not make it. The call is the error. */
void game_original_pvs_43C0(spu_context* ctx) {
    (void)ctx;
    fprintf(stderr, "FIXTURE the unbound build called game_original_pvs_43C0\n");
    abort();
}
#endif

/* The kernel status values (pvs_kernel.c lines 45 to 46). */
enum { VU_NONE = 0, VU_RETURNED = 1, VU_EXIT = 2, VU_HANDED = 3 };
typedef int vu_status;

/* A return of the kernel inside the bracket of a lifted call: the state of the lifted return
   statement at host depth 1 (pc is the link register, no trampoline). */
static vu_status vu_return(spu_context* ctx, MotorstormPvsState* s) {
    ctx->pc = ctx->gpr[0]._u32[0] & 0x3ffffu;
    s->exit_kind = MOTORSTORM_PVS_EXIT_RETURN;
    return VU_EXIT;
}

/* A stop of the kernel at a jump to lifted code: the lifted drain goes on at `address`. */
static vu_status vu_stop(spu_context* ctx, MotorstormPvsState* s, uint32_t address, uint32_t reason) {
    ctx->pc = address;
    s->exit_kind = MOTORSTORM_PVS_EXIT_STOP;
    s->stop_reason = reason;
    s->bail_pc = address;
    g_spu_trampoline_fn = spu_indirect_branch;
    return VU_EXIT;
}

/* Entry 0, the job entry 0x4030: the prologue. The tag wait is lifted: the run stops at 0x4238
   (reason lifted), or at 0x4118 when the event 002 is pending (reason interrupt). The prologue
   costs 2 microseconds of the clock. */
static vu_status vu_b_004030(spu_context* ctx, MotorstormPvsState* s) {
    fixture_clock += 2;
    if (t_entry0_interrupt) {
        ctx->event_status = 0x2u;
        return vu_stop(ctx, s, 0x4118u, MOTORSTORM_PVS_STOP_INTERRUPT);
    }
    return vu_stop(ctx, s, 0x4238u, MOTORSTORM_PVS_STOP_LIFTED);
}

/* A block that returns at once: no lock, no work, no unlock. The mutant "the entry skips the
   unlock" sends 0x43C0 here. */
vu_status pvs_fixture_block_0042C8(spu_context* ctx, MotorstormPvsState* s) {
    fixture_clock += 1;
    return vu_return(ctx, s);
}

/* The job main 0x43C0: lock, work, unlock, return. A stop inside the critical section gives the
   code to lifted 0x51D0, which unlocks. */
static vu_status vu_b_0043C0(spu_context* ctx, MotorstormPvsState* s) {
    fixture_clock += 11;
    ++t_lock;
    ++t_work;
    if (t_stop) return vu_stop(ctx, s, 0x51D0u, (uint32_t)t_stop_reason);
    ++t_unlock;
    return vu_return(ctx, s);
}

/* ---- The tail of the kernel ---- */
'''

# (name, translation unit, old, new, cases): each must make at least one case fail.
FIXTURE_MUTANTS = (
    ('the entry is not bound', 'unbound', '', '', ('native',)),
    ('entry function passes index 0', 'doubles',
     'void motorstorm_pvs_entry_000043C0(spu_context* ctx) { motorstorm_pvs_enter(ctx, 1u); }',
     'void motorstorm_pvs_entry_000043C0(spu_context* ctx) { motorstorm_pvs_enter(ctx, 0u); }', ('native',)),
    ('entry 1 starts at 0x4030', 'doubles', 'motorstorm_pvs_extents[2] = {{0x04030u}, {0x043C0u}};',
     'motorstorm_pvs_extents[2] = {{0x04030u}, {0x04030u}};', ('native',)),
    ('entry skips the unlock', 'doubles', '    case 0x043C0u: return vu_b_0043C0(ctx, s);',
     '    case 0x043C0u: return pvs_fixture_block_0042C8(ctx, s);', ('native',)),
    ('job main returns to 0x4238: the channel writes run twice', 'doubles',
     '    ++t_unlock;\n    return vu_return(ctx, s);',
     "    ++t_unlock;\n    ctx->pc = 0x4238u;\n    s->exit_kind = MOTORSTORM_PVS_EXIT_RETURN;\n    return VU_EXIT;", ('native',)),
    ('the lifted entry runs after a complete native run', 'adapter',
     '        ran(ctx, state, index);\n        add_time(index, time_class(state), t0);',
     '        ran(ctx, state, index);\n        if (state.exit_kind == MOTORSTORM_PVS_EXIT_RETURN) kEntries[index].original(ctx);\n'
     '        add_time(index, time_class(state), t0);', ('native',)),
    ('the lifted entry runs again after a native stop', 'adapter',
     '        report(index); /* also at a hand-off',
     '        if (state.exit_kind == MOTORSTORM_PVS_EXIT_STOP) kEntries[index].original(ctx);\n        report(index); /* also at a hand-off',
     ('stop', 'entry0')),
    ('the run counts entry 0', 'adapter', '        ran(ctx, state, index);', '        ran(ctx, state, 0);', ('native',)),
    ('the body line prints entry 0', 'adapter', '        report(index); /* also at a hand-off',
     '        report(0); /* also at a hand-off', ('native',)),
    ('no line after a native run', 'adapter',
     '        report(index); /* also at a hand-off: the lifted drain goes on at ctx->pc */\n', '', ('native',)),
    ('the PM service refuses again', 'adapter',
     '    if (!spu_native_owned_run_ok(ctx, kEntries[index].address)) return "owned stop list";\n',
     '    if (g_spu_pm_svc_on) return "PM service";\n'
     '    if (!spu_native_owned_run_ok(ctx, kEntries[index].address)) return "owned stop list";\n', ('pm_service',)),
    ('the time of an interrupt stop goes to us_lifted', 'adapter',
     'state.stop_reason == MOTORSTORM_PVS_STOP_INTERRUPT) return 1;', 'state.stop_reason == MOTORSTORM_PVS_STOP_INTERRUPT) return 2;',
     ('stop',)),
    ('the refusals have no time', 'adapter', '        add_time(index, 4, t0); /* refused */\n', '', ('fallback',)),
    ('the reference mode starts the time counter', 'adapter', '    ++g_calls[index];\n',
     '    ++g_calls[index];\n    note_wall(MOTORSTORM_PVS_CLOCK_US());\n', ('reference',)),
    ('the reference mode runs the kernel', 'adapter', '    if (mode == MOTORSTORM_PVS_REFERENCE) {',
     '    if (mode == MOTORSTORM_PVS_SHADOW) {', ('reference',)),
    ('the stop sites of entry 1 count in the table of entry 0', 'adapter',
     '    StopSite* const sites = g_stop_sites[index];', '    StopSite* const sites = g_stop_sites[0];', ('stop',)),
)

CASES = ('native', 'stop', 'reference', 'fallback', 'pending_event', 'shadow', 'entry0', 'entry0_interrupt',
          'pm_service')   # mixed runs in a second build of the fixture (the kernel object with one extent)


def line(prefix, **values):
    return prefix + ' '.join(f'{name}={values.get(name, 0)}' for name in FIELDS)


def expected_lines(case):
    """The lines of stderr of a case, in order. All cases run with MS_NATIVE_PVS_STOP_LOG=1."""
    body = '[native-pvs] body '
    head = '[native-pvs] '
    none = 'stop sites=0 other=0'   # the stop log prints the count line when the table is empty
    if case == 'native' or case == 'pm_service':
        return [line(body, calls=1, kernel=1, returns=1, us_return=14, wall_us=14), body + none]
    if case == 'stop':
        return [line(body, calls=1, kernel=1, stops=1, stop_interrupt=1, us_interrupt=14, wall_us=14),
                body + 'stop site=051D0 reason=interrupt events=000 count=1', body + 'stop sites=1 other=0']
    reasons = {'fallback': 'code identity', 'pending_event': 'pending event'}
    if case in ('reference', 'fallback', 'pending_event'):
        return [] if case == 'reference' else [head + f'entry=043C0 fallback=1 reason={reasons[case]} pc=04238']
    if case == 'mixed':
        return []
    if case == 'shadow':
        return [line(body, calls=1, kernel=1, returns=1, compared=1, us_other=25, wall_us=25), body + none]
    job = line(body, calls=1, kernel=1, returns=1, us_return=14, wall_us=19)
    if case == 'entry0':
        return [line(head, calls=1, kernel=1, stops=1, stop_lifted=1, us_lifted=5, wall_us=5),
                head + 'stop site=04238 reason=lifted events=000 count=1', head + 'stop sites=1 other=0', job, body + none]
    return [line(head, calls=1, kernel=1, stops=1, stop_interrupt=1, us_interrupt=5, wall_us=5),
            head + 'stop site=04118 reason=interrupt events=002 count=1', head + 'stop sites=1 other=0', job, body + none]


# ---------------------------------------------------------------- compile and run

def toolchain():
    environment = os.environ.copy()
    if os.name == 'nt':
        environment.update(project.build_environment())
    for name in ('MS_NATIVE_PVS', 'MS_NATIVE_PVS_STOP_LOG', 'SPU_PM_NATIVE_SVC'):
        environment.pop(name, None)
    cxx = environment.get('MV_CXX') or environment.get('CXX') or 'c++'
    c = environment.get('MV_CLANG') or environment.get('CC') or ('cl' if os.name == 'nt' else 'cc')
    # The Windows build sets MV_CLANG (clang-cl) and no CXX. clang-cl compiles
    # C++ by file extension, so it is the C++ driver too.
    if os.name == 'nt' and not (environment.get('MV_CXX') or environment.get('CXX')):
        cxx = c
    names = {Path(c).name.lower(), Path(cxx).name.lower()}
    msvc = bool(names & {'cl', 'cl.exe', 'clang-cl', 'clang-cl.exe'})
    return environment, c, cxx, msvc


def includes(msvc, system=True):
    """The runtime headers are system headers (their warnings are not ours); pvs_kernel.h is ours."""
    result = []
    for directory in (RUNTIME,) if system else ():
        result += ['/clang:-isystem', f'/clang:{directory}'] if msvc else ['-isystem', str(directory)]
    for directory in (NATIVE, WORK):
        result += [f'/I{directory}'] if msvc else ['-I', str(directory)]
    return result


def compile_command(compiler, msvc, language, source, out, kind):
    """kind: unit (C, warnings are errors), kernel (C, the options of the real kernel: the generated
    kernel has an unused function), adapter (C++ with the options of the real adapter, warnings are
    errors), or syntax (the real file with the options of its real build, syntax only)."""
    command = [compiler, '/nologo', _SECURE] if msvc else [compiler]
    kernel = ['/std:c17', '/TC', '/O2', '/Ob2', '/arch:AVX2', '/w', '/bigobj', '/clang:-O2', '/clang:-mssse3'] if msvc else \
             ['-std=gnu17', '-O2', '-frounding-math', '-mssse3', '-Wall', '-Wextra', '-Wno-unused-parameter']
    adapter = ['/std:c++20', '/EHsc', '/O2', '/Ob2', '/W3', '/WX', '/wd4100', '/wd4244', '/wd4267', '/clang:-O2'] if msvc else \
              ['-std=gnu++20', '-O2', '-fexceptions', '-frounding-math', '-Wall', '-Wextra', '-Wno-unused-parameter', '-Werror']
    syntax = kind == 'syntax'
    if kind == 'kernel' or (syntax and language == 'c'):
        command += kernel
    elif language == 'c':
        command += ['/std:c17', '/TC', '/O2', '/W3', '/WX', '/wd4100'] if msvc else \
                   ['-std=gnu17', '-O2', '-Wall', '-Wextra', '-Wno-unused-parameter', '-Werror']
    elif syntax:
        command += adapter
    else:
        clock_header = WORK / 'pvs_clock_fixture.h'
        command += adapter + [f'/D{CLOCK}', f'/FI{clock_header}'] if msvc else \
                   [f'-D{CLOCK}', '-include', str(clock_header)]
    command += (['/Zs'] if msvc else ['-fsyntax-only']) if syntax else (
        [f'/Fo{out}', '/c'] if msvc else ['-c', '-o', str(out)])
    command += includes(msvc) + [str(source)]
    return command


def run(command, environment, timeout=600):
    done = subprocess.run(command, env=environment, capture_output=True, text=True, errors='replace', timeout=timeout)
    return done.returncode, done.stdout + done.stderr


def build(work, adapter, doubles, unit, environment, c, cxx, msvc, extra=()):
    """Compiles the three translation units and links. Returns (code, output, exe)."""
    for path in work.glob('*.obj' if msvc else '*.o'):
        path.unlink()
    objects = []
    for kind, compiler, language, source, name in (('unit', c, 'c', unit, 'unit'), ('kernel', c, 'c', doubles, 'doubles'),
                                                    ('adapter', cxx, 'c++', adapter, 'adapter')):
        out = work / (name + ('.obj' if msvc else '.o'))
        command = compile_command(compiler, msvc, language, source, out, kind)
        code, output = run([*command, *extra], environment)
        if code:
            return code, f'{name} failed:\n{" ".join(map(str, command))}\n{output}', None
        objects.append(out)
    exe = work / ('fixture.exe' if msvc else 'fixture')
    if exe.exists():
        exe.unlink()
    link = [cxx, '/nologo', *map(str, objects), f'/Fe:{exe}'] if msvc else [cxx, *map(str, objects), '-o', str(exe)]
    code, output = run(link, environment)
    if code:
        return code, f'link failed:\n{output}', None
    return 0, '', exe


# MS_NATIVE_PVS of each case. The adapter reads the variable one time. toolchain() removes an
# inherited value, so the environment of the check does not change the cases.
CASE_MODES = {'reference': '0', 'shadow': 'shadow'}


def case_result(exe, case, environment):
    child = dict(environment, MS_NATIVE_PVS_STOP_LOG='1', MS_NATIVE_PVS=CASE_MODES.get(case, '1'))
    done = subprocess.run([str(exe), case], env=child, capture_output=True, text=True, errors='replace', timeout=60)
    lines = done.stderr.splitlines()
    passed = done.returncode == 0 and lines == expected_lines(case)
    return passed, f'rc={done.returncode}\n' + '\n'.join(lines)


def kernel_tail(kernel):
    start = kernel.index('static vu_status vu_start(spu_context* ctx, MotorstormPvsState* s, uint32_t entry) {')
    return kernel[start:]


def fixture(work, texts, environment, c, cxx, msvc):
    """Part B. texts: (adapter, kernel, header). Returns the failures."""
    adapter, kernel, _ = texts
    work.mkdir(parents=True, exist_ok=True)
    (work / 'pvs_fixture.h').write_text(FIXTURE_H, encoding='utf-8')
    (work / 'pvs_clock_fixture.h').write_text(CLOCK_HEADER, encoding='utf-8')
    binding = load_binding()
    job_main = JOB_MAIN_TEXT.strip('\n').encode()
    contract = replace(binding.PVS_BODY, body_sha256=hashlib.sha256(job_main).hexdigest())
    plain = (UNIT_BEFORE + JOB_MAIN_TEXT + UNIT_AFTER).encode()
    bound = binding.transform(plain, contract)
    if bound.count(ENTRY_FUNCTION.encode()) != 2 or b'void game_original_pvs_43C0(spu_context* ctx) {' not in bound \
            or ENTRY_FUNCTION.encode() not in bound[bound.index(b'// Handwritten game entry'):]:
        return ['the transform of the binding did not bind the job main of the fixture unit']
    unit = work / 'unit.c'
    unit.write_bytes(bound)
    doubles = work / 'doubles.c'
    doubles.write_text(DOUBLES + kernel_tail(kernel), encoding='utf-8')
    code, output, exe = build(work, ADAPTER, doubles, unit, environment, c, cxx, msvc)
    if code:
        return [f'fixture build failed:\n{output}']
    failures = []
    for case in CASES:
        passed, output = case_result(exe, case, environment)
        if not passed:
            failures.append(f'case {case} failed (expected):\n' + '\n'.join(expected_lines(case)) + f'\ngot:\n{output}')
    # The mutants.
    mutants = work / 'mutants'
    mutants.mkdir(exist_ok=True)
    originals = {'adapter': ADAPTER.read_text(encoding='utf-8').replace('\r\n', '\n'),
                 'doubles': doubles.read_text(encoding='utf-8')}
    for name, tu, old, new, cases in FIXTURE_MUTANTS:
        if tu == 'unbound':
            unit.write_bytes(plain)
            code, output, exe = build(work, ADAPTER, doubles, unit, environment, c, cxx, msvc, extra=['/DPVS_FIXTURE_UNBOUND' if msvc else '-DPVS_FIXTURE_UNBOUND'])
            unit.write_bytes(bound)
        else:
            mutant = mutants / (tu + '.cpp' if tu == 'adapter' else tu + '.c')
            mutant.write_text(changed(originals[tu], [(old, new)]), encoding='utf-8')
            code, output, exe = build(work, mutant if tu == 'adapter' else ADAPTER, mutant if tu == 'doubles' else doubles,
                                      unit, environment, c, cxx, msvc)
        if code:
            failures.append(f'mutant {name} did not build:\n{output}')
            continue
        if all(case_result(exe, case, environment)[0] for case in cases):
            failures.append(f'mutant survived: {name}')
    # Mixed objects: the adapter holds two entries, the kernel object one extent. The case passes
    # with the guard of the adapter; the mutant that runs the lifted function of entry 0 must fail it.
    one_extent = mutants / 'doubles_one_extent.c'
    one_extent.write_text(changed(originals['doubles'],
                                  [('motorstorm_pvs_extent_count = 2;', 'motorstorm_pvs_extent_count = 1;')]),
                          encoding='utf-8')
    code, output, exe = build(work, ADAPTER, one_extent, unit, environment, c, cxx, msvc)
    if code:
        failures.append(f'the fixture with one extent did not build:\n{output}')
    else:
        passed, output = case_result(exe, 'mixed', environment)
        if not passed:
            failures.append(f'case mixed (the kernel object holds one extent) failed:\ngot:\n{output}')
    guard = '    if (index >= motorstorm_pvs_extent_count) {\n        kEntries[index].original(ctx);\n'
    mutant = mutants / 'mixed_objects.cpp'
    mutant.write_text(changed(originals['adapter'], [(guard, guard.replace('kEntries[index]', 'kEntries[0]'))]),
                      encoding='utf-8')
    code, output, exe = build(work, mutant, one_extent, unit, environment, c, cxx, msvc)
    if code:
        failures.append(f'the mutant of mixed objects did not build:\n{output}')
    elif case_result(exe, 'mixed', environment)[0]:
        failures.append('mutant survived: mixed objects run the lifted function of entry 0')
    return failures


def syntax(environment, c, cxx, msvc):
    """Part C: the syntax pass of the real kernel and of the real adapter."""
    failures = []
    for compiler, language, source, name in ((c, 'c', KERNEL, 'kernel'), (cxx, 'c++', ADAPTER, 'adapter')):
        code, output = run(compile_command(compiler, msvc, language, source, None, 'syntax'), environment)
        if code:
            failures.append(f'{name} syntax pass failed:\n{output}')
    return failures


def main():
    environment, c, cxx, msvc = toolchain()
    texts = (path.read_text(encoding='utf-8') for path in (ADAPTER, KERNEL, HEADER))
    adapter, kernel, header = (text.replace('\r\n', '\n') for text in texts)
    binding_source = BINDING.read_text(encoding='utf-8').replace('\r\n', '\n')
    operations = OPERATIONS.read_text(encoding='utf-8').replace('\r\n', '\n')
    workflow = WORKFLOW.read_text(encoding='utf-8').replace('\r\n', '\n')
    files = {BINDING: binding_source, KERNEL: kernel, HEADER: header, ADAPTER: adapter, OPERATIONS: operations, WORKFLOW: workflow}
    failures = audit(adapter, kernel, header, load_binding(), binding_source, operations, workflow)
    print(f'pvs body entry: audit {"OK" if not failures else "FAILED"}')
    for failure in failures:
        print('  ', failure)
    # Each audit mutant must fail the audit.
    for mutant in AUDIT_MUTANTS:
        name, path, old, new, *rest = mutant
        texts = dict(files)
        texts[path] = changed(texts[path], [(old, new)], rest[0] if rest else 1)
        binding = load_binding(texts[BINDING]) if path is BINDING else load_binding()
        found = audit(texts[ADAPTER], texts[KERNEL], texts[HEADER], binding, texts[BINDING], texts[OPERATIONS], texts[WORKFLOW])
        if not found:
            failures.append(f'audit mutant survived: {name}')
            print(f'  audit mutant survived: {name}')
    print(f'pvs body entry: {len(AUDIT_MUTANTS)} audit mutants rejected' if not any('survived' in f for f in failures) else '')
    lifted = lifted_body_audit(load_binding()) + lifted_body_mutant(load_binding())
    failures += lifted
    for failure in lifted:
        print('  ', failure)
    part_b = fixture(WORK, (adapter, kernel, header), environment, c, cxx, msvc)
    print(f'pvs body entry: fixture {"OK" if not part_b else "FAILED"} ({len(CASES)} cases and mixed objects, '
          f'{len(FIXTURE_MUTANTS) + 1} mutants)')
    failures += part_b
    part_c = syntax(environment, c, cxx, msvc)
    print(f'pvs body entry: syntax pass {"OK" if not part_c else "FAILED"}')
    failures += part_c
    for failure in part_b + part_c:
        print('  ', failure[:4000])
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
