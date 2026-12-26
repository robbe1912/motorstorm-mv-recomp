#!/usr/bin/env python3
"""Checks that the SPU kernels run directly on the context: vehicle_update.c (the vehicle update)
and particle_kernel.c (the particle kernel).

The kernels change the registers and the local store of the context in place. The entry copies
nothing and keeps no copy of 4 KB pages. This check holds that contract without the private game
inputs and without a generated SPU tree.

Text: X_write of each kernel is one store. A kernel file has no memcpy, memset, saved or dirty.
      run_kernel of each adapter copies nothing and allocates nothing. Each stop of a kernel is at
      a jump target: its statement tests the interrupt state at that address, or the stop is dead
      code after a jump to that address. A kernel holds no SPU state in a C local.
Code: the compiler makes X_write as one 16-byte store without a call. The code of a kernel has no
      call or jump to memcpy, memset or memmove.
Behavior: a small synthetic program stands in for the game code. The check builds it two times
      from one description: in the statement form of the kernel (with the real helper section and
      the real address entry of each kernel file) and in the form of the generated unit (one C
      function per block, trampolines, call brackets). It links the real adapters and the real SPU
      runtime. Each scenario runs the lifted entry and then the native entry from the same state.
      The two contexts must be equal, and both must equal the state that the scenario names. The
      counters of the entry name the path: completed, stop (the lifted code goes on at the stop
      address), resume (lifted code runs inside a call of the kernel), compare, fallback.
Mutants: each changes one statement. The behavior check must reject each one.
Benchmark: the copy-on-write store and the call frame of the earlier kernels against the direct
      store and the direct frame. The check prints the numbers. It tests only that the direct path
      is not slower.

Usage: python scripts/check_spu_kernel_direct.py [--only static,asm,behavior,mutants,bench] [--output DIR]
"""
import argparse
import os
import re
import shutil
import statistics
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SDK = ROOT / 'vendor/ps3recomp'
SPU = SDK / 'runtime/spu'
SOURCE = ROOT / 'src/motorstorm'
FIXTURE = ROOT / 'scripts/fixtures/spu_kernel_direct.c'
if os.name == 'nt':
    sys.path.insert(0, str(ROOT / 'scripts'))
    import project
    os.environ.update(project.build_environment())

# The runtime sources of scripts/check_spu_call_boundaries.py.
RUNTIME = [SPU / name for name in (
    'spu_channels.c', 'spu_drain.c', 'spu_lockstep.c', 'spu_coherency.c', 'spu_workload.c', 'spurs_policy.c',
    'spurs_job.c', 'spu_tsp_weak.c', 'spu_vm_pagemap.c', 'spurs_policy_blob_weak.c', 'spu_interp.c',
    'spu_float_simd.c', 'spu_task_lifecycle.c')]
PLATFORM = [SDK / name for name in (
    'runtime/platform/win32_compat.c', 'runtime/memory/guest_read_sync.c', 'runtime/diag/loadtime_trace.c',
    'runtime/platform/thread_name.c')]

KERNELS = [
    dict(name='vehicle', x='vu', X='VU', state='MotorstormVehicleState', source=SOURCE / 'vehicle_update.c',
         header=SOURCE / 'vehicle_update.h', adapter=SOURCE / 'vehicle_update_adapter.cpp', defines=(),
         entry='motorstorm_vehicle_update_entry', counters='motorstorm_vehicle_update_counters',
         original='game_original_vehicle_update', register='vehicle_register_lifted', image=90,
         mode='MS_NATIVE_VEHICLE_UPDATE',
         a=dict(ENTRY=0x11FE0, RETURN=0x20CE0, E2=0x12200, A=0x12300, RET_A=0x15000, B=0x12400, RET_B=0x15100,
                T0=0x13200, T1=0x13000, XCALL=0x13100, RET_XCALL=0x15040, OTHER=0x13300, IRQ=0x600)),
    dict(name='particle', x='pk', X='PK', state='MotorstormParticleState', source=SOURCE / 'particle_kernel.c',
         header=SOURCE / 'particle_kernel.h', adapter=SOURCE / 'particle_kernel_adapter.cpp',
         defines=('MOTORSTORM_PARTICLE_FIXTURE',), entry='motorstorm_particle_kernel_entry',
         counters='motorstorm_particle_kernel_counters', original='game_original_particle_commands',
          register='particle_register_lifted', image=91, mode='MS_NATIVE_PARTICLE_KERNEL',
          loops=dict(pk_box_loop='0x0A87C'),
         a=dict(ENTRY=0x12030, RETURN=0x15530, E2=0x12600, A=0x12700, RET_A=0x16000, B=0x12800, RET_B=0x16100,
                T0=0x13600, T1=0x13400, XCALL=0x13500, RET_XCALL=0x16040, OTHER=0x13700, IRQ=0x600)),
]

# The synthetic SPU program. The kernel holds the blocks ENTRY, E2, A and B. T0, T1, XCALL, OTHER
# and IRQ are lifted code only. Each caller loads its link register from the stack after its call.
# A stores r14 over the return address that the entry saved on the stack: r14 is the return address,
# or OTHER. So the entry returns to OTHER in that scenario.
#   ('store', (register, offset), register)   a store at the address of a register plus an offset
#   ('store_const', address, register)        a store at a constant address
#   ('load', register, (register, offset))    a load
#   ('add', register, value)                  register = register + value, in each of the 4 words
#   ('call', block)                           a call of a block that the kernel holds
#   ('icall_if', register, block)             a call of the address in r2 when register is not 0
#   ('jump_if', register, block, False)       a jump when register is not 0, to lifted code
#   ('jump', block, True)                     a jump to a block that the kernel holds
#   ('ret',)                                  the return to word 0 of r0
#   ('event_if', register, bit)               lifted code only: sets an event bit
#   ('link_return',)                          lifted code only: r0 is the return address of the entry
#   ('ack', bit), ('iret',)                   lifted code only: the interrupt handler ends
PORTED = [
    ('ENTRY', [
        ('store', ('r1', '-0x10'), 'r0'),
        ('add', 'r80', 1),
        ('call', 'A'), ('load', 'r0', ('r1', '-0x10')),
        ('add', 'r81', 3), ('store_const', 0x30000, 'r81'),
        ('jump_if', 'r10', 'T0', False),
        ('jump', 'E2', True)]),
    ('E2', [('add', 'r82', 5), ('load', 'r0', ('r1', '-0x10')), ('ret',)]),
    ('A', [
        ('store', ('r1', '-0x20'), 'r0'),
        ('add', 'r83', 7),
        ('icall_if', 'r11', 'XCALL'),
        ('add', 'r84', 9),
        ('call', 'B'), ('load', 'r0', ('r1', '-0x20')),
        ('add', 'r85', 11), ('store_const', 0x30010, 'r85'),
        ('store', ('r1', '-0x10'), 'r14'),
        ('ret',)]),
    ('B', [
        ('add', 'r86', 13),
        ('jump_if', 'r12', 'T1', False),
        ('add', 'r87', 15),
        ('ret',)]),
]
LIFTED_ONLY = [
    ('T0', [('add', 'r90', 0x10), ('store_const', 0x30020, 'r90'), ('jump', 'E2', True)]),
    ('T1', [('add', 'r91', 0x20), ('store_const', 0x30030, 'r91'), ('ret',)]),
    ('XCALL', [('add', 'r92', 0x30), ('store_const', 0x30040, 'r92'), ('event_if', 'r13', 2), ('ret',)]),
    ('OTHER', [('link_return',), ('ret',)]),
    ('IRQ', [('add', 'r93', 0x40), ('store_const', 0x30050, 'r93'), ('ack', 2), ('iret',)]),
]



def read(path):
    return Path(path).read_text(encoding='utf-8').replace('\r\n', '\n')


def write(path, text):
    Path(path).write_text(text, encoding='utf-8', newline='\n')


def function_body(text, signature):
    """The body of the function whose signature starts with `signature`, or None."""
    i = text.find(signature)
    if i < 0:
        return None
    a = text.index('{', i)
    depth = 0
    for j in range(a, len(text)):
        if text[j] == '{':
            depth += 1
        elif text[j] == '}':
            depth -= 1
            if depth == 0:
                return text[a + 1:j]
    return None


# ---------------------------------------------------------------- text of the kernels

def sections(kernel_text, k):
    """(helper section, ported functions, address entry with the entry function) of a kernel."""
    x, X, state = k['x'], k['X'], k['state']
    start = kernel_text.index('enum { %s_BAIL = 0, %s_RETURNED = 1 };' % (X, X))
    first = re.search(r'/\* LS 0x[0-9A-F]+,[^\n]*\*/\nstatic %s_status %s_b_[0-9A-F]+\(%s\* s\) \{\n'
                      % (x, x, state), kernel_text[start:])
    if not first:
        raise SystemExit('CHECK_ERROR %s: no ported function after the helper section' % k['name'])
    entry = re.search(r'static %s_status %s_enter\(%s\* s\) \{\n' % (x, x, state), kernel_text[start + first.start():])
    if not entry:
        raise SystemExit('CHECK_ERROR %s: no address entry' % k['name'])
    a = start + first.start()
    return kernel_text[start:a], kernel_text[a:a + entry.start()], kernel_text[a + entry.start():]


def bail_sites(functions, k):
    """Each stop of a kernel is at an address that the lifted path takes in the same way.
    jump:    The statement tests the interrupt state at the target of its jump. Then it jumps to a
             block of the kernel, or it stops at the target. The lifted path ends its block with
             pc = target and the trampoline of the target. The lifted code goes on there.
    address: An indirect jump. The kernel tests the state at the address of a register and enters
             by address. An address that it does not hold is a stop at that address.
    loop:    A jump to a hand-written block (k['loops']: function name and block address). The
             statement tests the state at the block address and enters the hand-written function.
    call:    A call of a function that the kernel does not hold. The kernel stops at the entry of
             the callee, and r0 holds the return address of the call. The lifted code runs from
             there to the return address, as the call bracket of the lifted path does (resume).
    stop:    The statement form of a jump that stops at lifted code.
    dead:    The stop after a statement that always returns: dead code.
    Returns (the count of each form, the count of interrupt tests, problems)."""
    x, X = k['x'], k['X']

    def same(p, q):
        return p == q or (p.startswith('0x') and q.startswith('0x') and int(p, 16) == int(q, 16))

    test = r'%s_INTR\(([^()]*)\)' % X
    stop = r'%s_bail\(s, ([^()]*)\)' % x
    # The target of a tail jump: a lifted block (pk_b_<address>), the address entry, or a
    # hand-written loop that the kernel table routes from its block address.
    loops = k.get('loops', {})
    jump = r'%s_TAIL return (?:(%s_b_([0-9A-F]+))|%s_enter|(%s))\(s\);' % (
        X, x, x, '|'.join(re.escape(n) for n in loops) or '(?!)')
    statement = r'(?:s->gpr\[\d+\] = spu_link\(0x[0-9A-F]+\); )?(?:if \([^\n{}]*\) )?'
    forms = [  # (name, the full statement)
        ('stop', re.compile(statement + r'\{ %s; return %s; \}' % (test, stop))),
        ('jump', re.compile(statement + r'\{ %s; %s \}' % (test, jump))),
        ('address', re.compile(r'\{ const uint32_t _(t|tg) = s->gpr\[\d+\]\._u32\[0\]( & 0x3ffffu)?; %s_INTR\(_\1\);'
                               r' s->pc = _\1; %s_TAIL return %s_enter\(s\); \}' % (X, X, x))),
        ('call', re.compile(r'%s_CALL\(%s, 0x([0-9A-F]+)\);' % (X, stop))),
        ('dead', re.compile(r'return %s;' % stop)),
    ]
    unconditional = re.compile(r'(?:return |goto |(?:s->gpr\[\d+\] = spu_link\(0x[0-9A-F]+\); )?\{ %s_INTR\()' % X)
    lines = functions.split('\n')
    counts = dict.fromkeys(('stop', 'jump', 'address', 'call', 'dead'), 0)
    problems, tests, previous = [], 0, None
    for i, line in enumerate(lines):
        text = line.strip()
        if not text:
            continue
        kind = next((name for name, form in forms if form.fullmatch(text)), None)
        if kind is None:
            if re.search(r'%s_INTR\(|%s_bail\(' % (X, x), text):
                problems.append('line %d: a stop or an interrupt test outside a jump statement: %s' % (i + 1, text))
            previous = text
            continue
        counts[kind] += 1
        targets, stops = re.findall(test, text), re.findall(stop, text)
        tests += len(targets)
        if kind == 'dead':
            # Dead code: the statement before always returns (a jump, a stop, a return or a goto).
            if previous is None or not unconditional.match(previous):
                problems.append('line %d: stop at %s follows a statement that can go on: %s'
                                % (i + 1, stops[0], text))
        elif kind == 'address':
            if targets != ['_' + re.match(r'\{ const uint32_t _(t|tg)', text).group(1)]:
                problems.append('line %d: the address entry tests another address: %s' % (i + 1, text))
        elif kind == 'call':
            # The lifted callee returns to word 0 of r0: r0 must hold the return address of the call.
            if previous != 's->gpr[0] = spu_link(0x%s);' % forms[3][1].fullmatch(text).group(2):
                problems.append('line %d: the call of lifted code does not set r0 before it: %s' % (i + 1, text))
        elif kind == 'stop':
            if len(targets) != 1 or not same(stops[0], targets[0]):
                problems.append('line %d: stop and test name different addresses: %s' % (i + 1, text))
        else:
            target = re.search(jump, text)
            name, loop = target.group(2), target.group(3)
            # A lifted block and its function name share the address; a hand-written loop has
            # the address of its entry in k['loops'].
            if len(targets) != 1 or (name and not same(targets[0], '0x' + name)) or \
                    (loop and not same(targets[0], loops[loop])):
                problems.append('line %d: jump and test name different addresses: %s' % (i + 1, text))
        previous = text
    return counts, tests, problems


def text_checks(k):
    """The text rules of one kernel, its header and its adapter. Returns (problems, stops, tests)."""
    x, X, state = k['x'], k['X'], k['state']
    kernel, header, adapter = read(k['source']), read(k['header']), read(k['adapter'])
    helpers, functions, tail = sections(kernel, k)
    problems = []
    # 1. The store.
    body = function_body(kernel, 'static inline void %s_write(%s* s, uint32_t lsa, u128 v)' % (x, state))
    if body is None:
        problems.append('%s_write not found' % x)
    elif [line for line in body.split('\n') if line.strip()] != \
            ['    spu_ls_store16(s->ls + (lsa & 0x3ffffu & ~0xfu), v);']:
        problems.append('%s_write is not one store:%s' % (x, body))
    # 2. No copy in the kernel or in its header.
    for label, text in (('kernel', kernel), ('header', header)):
        for n, line in enumerate(text.split('\n'), 1):
            for word in ('memcpy', 'memset', 'string.h', 'saved', 'dirty', 'calloc'):
                if word in line:
                    problems.append('%s line %d holds %s' % (label, n, word))
    # 3. The stop at a jump target, the resume of a stop inside a call, the entry function.
    for needle, count in (('if (_r != %s_RETURNED && !(s->resume && s->resume(s, (ret)))) return _r;' % X, 1),
                          ('if (s->defer || (ctx && ctx->int_enable && (*(const volatile uint32_t*)&ctx->event_status'
                           ' & ctx->event_mask)))', 1),
                          ('return %s_bail(s, address);' % x, 1),
                          ('s->bail_pc = 0;', 1), ('s->defer = 0;', 1)):
        if (helpers if needle.startswith(('if', 'return')) else tail).count(needle) != count:
            problems.append('the kernel does not hold `%s` exactly once' % needle)
    counts, tests, bad = bail_sites(functions, k)
    problems += bad
    # 4. The kernel holds no SPU state in a C local: only an address temporary.
    names = re.findall(r'\b(?:const )?(?:u128|uint32_t|uint64_t|int|unsigned|float|double) \*?([A-Za-z_]\w*) =',
                       functions)
    if set(names) - {'_t', '_tg'}:
        problems.append('the ported functions declare %s' % ', '.join(sorted(set(names) - {'_t', '_tg'})))
    for line in functions.split('\n'):
        m = re.search(r'\{ const uint32_t _(?:t|tg) = ([^;]*);', line)
        if m and not re.fullmatch(r's->gpr\[\d+\]\._u32\[0\]( & 0x3ffffu)?', m.group(1)):
            problems.append('an address temporary reads more than one register: %s' % line.strip())
            break
    # 5. The adapter: the state points at the context. The frame copies nothing.
    run = function_body(adapter, 'Run run_kernel(spu_context* ctx, const bool live)')
    for needle in ('state.gpr = ctx->gpr;', 'state.ls = ctx->ls;', 'state.ctx = ctx;',
                   'if (live) state.resume = resume;'):
        if run is None or run.count(needle) != 1:
            problems.append('run_kernel does not hold `%s` exactly once' % needle)
    if run and re.search(r'memcpy|memset|calloc|saved|dirty', run):
        problems.append('run_kernel copies or allocates')
    if re.search(r'calloc\(|state\.saved|->saved\b|\bdirty\b', adapter):
        problems.append('the adapter still has the copy of the local store')
    resume = function_body(adapter, 'int resume(%s* state, uint32_t ret)' % state)
    for needle in ('aim(ctx, state->bail_pc);', 'ctx->drain_ret_pc = ret;', 'ctx->host_depth = depth + 1;',
                   'spu_drain_call(ctx, ret);', 'ctx->host_depth = depth;', 'ctx->drain_ret_pc = drain;',
                   'spu_img_restore(ctx, image);', 'state->defer = ctx->irq_saved || ctx->irq_frame ? 1u : 0u;',
                   'state->pc = ctx->pc;'):
        if resume is None or resume.count(needle) != 1:
            problems.append('resume does not hold `%s` exactly once' % needle)
    if run and run.count('if (state.bail_pc) aim(ctx, state.bail_pc);') != 1:
        problems.append('run_kernel does not hand off at the stop address')
    if run and run.count('else ctx->pc = state.pc;') != 1:
        problems.append('run_kernel does not continue a return to another address')
    aim = function_body(adapter, 'void aim(spu_context* ctx, uint32_t address)')
    for needle in ('const spu_lifted_fn fn = spu_lifted_lookup(ctx, address);', 'ctx->pc = address;',
                   'g_spu_trampoline_fn = fn ? fn : spu_indirect_branch;'):
        if aim is None or aim.count(needle) != 1:
            problems.append('aim does not hold `%s` exactly once' % needle)
    entry = function_body(adapter, 'extern "C" void %s(spu_context* ctx) noexcept' % k['entry'])
    if entry is None or 'else if (run == Run::handed) ++g_stops;' not in entry or \
            'if (reason) %s(ctx);' % k['original'] not in entry:
        problems.append('%s does not count a stop, or runs the lifted entry without a reason' % k['entry'])
    return problems, counts, tests


# ---------------------------------------------------------------- the synthetic program

def render(statements, k, form):
    """The lines of one block of the synthetic program: form 'kernel' or 'lifted'."""
    x, X, a = k['x'], k['X'], k['a']
    s = 's' if form == 'kernel' else 'ctx'
    word = lambda r: '%s->gpr[%d]._u32[0]' % (s, int(r[1:]))
    reg = lambda r: '%s->gpr[%d]' % (s, int(r[1:]))
    kernel_fn = lambda b: '%s_b_%06X' % (x, a[b])
    lifted_fn = lambda b: '%s_lifted_%06X' % (k['name'], a[b])
    out = []
    for t in statements:
        kind = t[0]
        if kind == 'add':
            out.append('    %s = spu_ai(%s, %d);' % (reg(t[1]), reg(t[1]), t[2]))
        elif kind in ('store', 'store_const', 'load'):
            if kind == 'store_const':
                address, value = '0x%05X' % t[1], t[2]
            elif kind == 'store':
                address, value = '%s + %s' % (word(t[1][0]), t[1][1]), t[2]
            else:
                address, value = '%s + %s' % (word(t[2][0]), t[2][1]), t[1]
            if kind == 'load':
                out.append('    %s = %s;' % (reg(value), ('%s_read(s, %s)' % (x, address)) if form == 'kernel'
                                             else ('spu_ls_read128(ctx, %s)' % address)))
            else:
                out.append('    %s;' % (('%s_write(s, %s, %s)' % (x, address, reg(value))) if form == 'kernel'
                                        else ('spu_ls_write128(ctx, %s, %s)' % (address, reg(value)))))
        elif kind == 'call':
            ret = a['RET_' + t[1]]
            out.append('    %s = spu_link(0x%05X); %s' % (reg('r0'), ret, (
                '%s_CALL(%s(s), 0x%05X);' % (X, kernel_fn(t[1]), ret)) if form == 'kernel' else (
                'LIFTED_CALL(%s, 0x%05X);' % (lifted_fn(t[1]), ret))))
        elif kind == 'icall_if':
            ret = a['RET_' + t[2]]
            if form == 'kernel':
                out += ['    if (%s != 0) { const uint32_t _tg = %s;' % (word(t[1]), word('r2')),
                        '        %s = spu_link(0x%05X); s->pc = _tg; %s_CALL(%s_enter(s), 0x%05X); }'
                        % (reg('r0'), ret, X, x, ret)]
            else:
                out.append(
                    '    if (%s != 0) { uint32_t _tg = %s; %s = spu_link(0x%05X); int32_t _si = (int32_t)ctx->image_id;'
                    ' uint32_t _sr = ctx->drain_ret_pc; ctx->drain_ret_pc = 0x%05X; ctx->pc = _tg; ctx->host_depth++;'
                    ' spu_indirect_branch(ctx); spu_drain_call(ctx, 0x%05X); ctx->host_depth--; ctx->drain_ret_pc = _sr;'
                    ' spu_img_restore(ctx, _si); }' % (word(t[1]), word('r2'), reg('r0'), ret, ret, ret))
        elif kind == 'jump_if':
            out.append('    if (%s != 0) { %s' % (word(t[1]), (
                '%s_INTR(0x%05X); return %s_bail(s, 0x%05X); }' % (X, a[t[2]], x, a[t[2]])) if form == 'kernel'
                else ('ctx->pc = 0x%05X; g_spu_trampoline_fn = %s; return; }' % (a[t[2]], lifted_fn(t[2])))))
        elif kind == 'jump':
            if form == 'kernel':
                out += ['    { %s_INTR(0x%05X); %s_TAIL return %s(s); }' % (X, a[t[1]], X, kernel_fn(t[1])),
                        '    return %s_bail(s, 0x%05X);' % (x, a[t[1]])]
            else:
                out.append('    { ctx->pc = 0x%05X; g_spu_trampoline_fn = %s; return; }' % (a[t[1]], lifted_fn(t[1])))
        elif kind == 'ret':
            out.append('    return %s_ret(s, 0);' % x if form == 'kernel' else '    SPU_RET(ctx);')
        elif kind == 'link_return':
            out.append('    ctx->gpr[0] = spu_il(0x%05Xu);' % a['RETURN'])
        elif kind == 'event_if':
            out.append('    if (%s != 0) ctx->event_status |= %d;' % (word(t[1]), t[2]))
        elif kind == 'ack':
            out.append('    spu_wrch(ctx, SPU_WrEventAck, spu_link(%d));' % t[1])
        elif kind == 'iret':
            out.append('    ctx->int_enable = 1; ctx->pc = ctx->srr0; g_spu_trampoline_fn = spu_indirect_branch;'
                       ' return;')
        else:
            raise SystemExit('CHECK_ERROR unknown statement %s' % kind)
    return out


def kernel_table(addresses):
    """The address table of X_enter: keys (slot << 16) | (address >> 2), open addressing."""
    keys = [0xffffffff] * 2048
    for slot, address in enumerate(addresses):
        i = ((((address >> 2) * 2654435761) & 0xffffffff) >> 21)
        while keys[i] != 0xffffffff:
            i = (i + 1) & 2047
        keys[i] = (slot << 16) | (address >> 2)
    return keys


def generated(k):
    """The synthetic program of one kernel as (kernel source, lifted source)."""
    x, X, a, state = k['x'], k['X'], k['a'], k['state']
    helpers, _, tail = sections(read(k['source']), k)
    # The forward declarations of the ported functions are not a part of the synthetic program.
    helpers = ''.join(line + '\n' for line in helpers.split('\n')
                      if not re.match(r'static %s_status %s_b_[0-9A-F]+\(%s\* s\);$' % (x, x, state), line))
    held = [name for name, _ in PORTED]
    title = lambda name: 'entry function' if name == 'ENTRY' else 'lifted function'
    kernel = ['/* Generated by scripts/check_spu_kernel_direct.py: the synthetic program in the statement form of',
              '   %s. The helper section and the address entry are the text of that file. */' % k['source'].name,
              '#include "%s"' % k['header'].name, '#include "spu_helpers.h"', '', helpers, '']
    kernel += ['static %s_status %s_b_%06X(%s* s);' % (x, x, a[name], state) for name in held]
    for name, statements in PORTED:
        kernel += ['', '/* LS 0x%06X, %s */' % (a[name], title(name)),
                   'static %s_status %s_b_%06X(%s* s) {' % (x, x, a[name], state)]
        kernel += render(statements, k, 'kernel')
        kernel += ['}', '']
    keys = kernel_table([a[name] for name in held])
    kernel += ['static const uint32_t %s_keys[2048] = {%s};' % (x, ', '.join('0x%08Xu' % key for key in keys)),
               '', 'static const %s_fn %s_fns[%d] = {%s};' % (
                   x, x, len(held), ', '.join('%s_b_%06X' % (x, a[name]) for name in held)), '', tail]
    lifted = ['/* Generated by scripts/check_spu_kernel_direct.py: the synthetic program in the form of the',
              '   generated unit: one C function per block, trampolines and call brackets. */',
              '#include "spu_context.h"', '#include "spu_helpers.h"', '#include "spu_interp.h"', '',
              'void spu_wrch(spu_context* ctx, uint32_t channel, u128 value); /* spu_channels.c */',
              'void spu_register_function(uint32_t addr, void (*fn)(spu_context*)); /* spu_channels.c */',
              'void spu_begin_image(int image_id); /* spu_channels.c */', '',
              '/* The call bracket of the generated unit. */',
              '#define LIFTED_CALL(fn, ret) { int32_t _si = (int32_t)ctx->image_id; uint32_t _sr = ctx->drain_ret_pc; \\',
              '    ctx->drain_ret_pc = (ret); ctx->host_depth++; fn(ctx); spu_drain_call(ctx, (ret)); ctx->host_depth--; \\',
              '    ctx->drain_ret_pc = _sr; spu_img_restore(ctx, _si); }', '']
    lifted += ['static void %s_lifted_%06X(spu_context* ctx);' % (k['name'], a[name]) for name, _ in PORTED + LIFTED_ONLY]
    for name, statements in PORTED + LIFTED_ONLY:
        lifted += ['', '/* LS 0x%06X, %s */' % (a[name], title(name)),
                   'static void %s_lifted_%06X(spu_context* ctx) {' % (k['name'], a[name])]
        lifted += render(statements, k, 'lifted')
        lifted += ['}', '']
    lifted += ['/* The original of the adapter: the lifted entry. */',
               'void %s(spu_context* ctx) { %s_lifted_%06X(ctx); }' % (k['original'], k['name'], a['ENTRY']), '',
               'void %s(void) {' % k['register'], '    spu_begin_image(%d);' % k['image']]
    lifted += ['    spu_register_function(0x%05X, %s_lifted_%06X);' % (a[name], k['name'], a[name])
               for name, _ in PORTED + LIFTED_ONLY]
    lifted += ['}', '']
    return '\n'.join(kernel), '\n'.join(lifted)



def program_table():
    """direct_programs.h: the synthetic program of each kernel for the fixture."""
    lines = ['/* Generated by scripts/check_spu_kernel_direct.py. */', 'static const Program kPrograms[] = {']
    for k in KERNELS:
        a = k['a']
        lines += ['    {"%s", %d, 0x%05Xu, 0x%05Xu, 0x%05Xu, 0x%05Xu, 0x%05Xu, 0x%05Xu, 0x%05Xu, 0x%05Xu, %s, %s, %s, %s, "%s"},' % (
            k['name'], k['image'], a['ENTRY'], a['RETURN'], a['RET_A'], a['E2'], a['T1'], a['XCALL'], a['OTHER'], a['IRQ'],
            k['register'], k['original'], k['entry'], k['counters'], k['mode'])]
    lines += ['};', '']
    return '\n'.join(lines)


# ---------------------------------------------------------------- build and run


# The number of scenario rows of the fixture: the PASS line of the fixture must name all of them.
SCENARIOS = len(re.findall(r'^    \{(?:\d+|[A-Z0-9]+(?: \| [A-Z0-9]+)*), COUNTS\(', read(FIXTURE), re.M))

def compiler():
    if os.name == 'nt':
        cc = os.environ.get('MV_CLANG') or shutil.which('clang-cl')
        if not cc:
            raise SystemExit('clang-cl and the Visual Studio build environment are required')
    else:
        cc = os.environ.get('CC') or shutil.which('cc')
        if not cc:
            raise SystemExit('a C compiler is required')
    return cc


class Builder:
    def __init__(self, cc, out):
        self.cc, self.out = cc, out
        (out / 'log').mkdir(parents=True, exist_ok=True)
        self.includes = [SDK / 'include', SPU, SDK / 'runtime/platform', SOURCE, out]
        self.jobs = min(8, os.cpu_count() or 1)
        self.cxx = os.environ.get('CXX') or ('clang++' if 'clang' in cc else 'c++')

    def command(self, source, obj, language='c', strict=True, defines=(), asm=None):
        if os.name == 'nt':
            command = [self.cc, '/nologo', '/UNDEBUG', '/MDd', '/D_CRT_SECURE_NO_WARNINGS', '/O2', '/Ob2', '/bigobj',
                       '/clang:-fno-strict-aliasing', '/clang:-ffp-contract=off', '/clang:-mssse3',
                       '/DSPU_SIMD=1', '/DSPU_FLOAT_FAST=1']
            command += ['/TC', '/std:c17'] if language == 'c' else ['/TP', '/std:c++17', '/EHsc']
            if strict:
                command += ['/clang:-Wall', '/clang:-Wextra', '/clang:-Werror']
            command += ['/D' + d for d in defines] + ['/I' + str(p) for p in self.includes]
            if asm:
                command += ['/clang:-S', '/clang:-masm=intel', '/FA', '/Fa' + str(asm), str(source)]
            else:
                command += ['/c', str(source), '/Fo' + str(obj)]
        else:
            command = [self.cc, '-D_GNU_SOURCE', '-O2', '-UNDEBUG', '-fno-strict-aliasing', '-ffp-contract=off',
                       '-frounding-math', '-mssse3', '-DSPU_SIMD=1', '-DSPU_FLOAT_FAST=1']
            # The C++ build of the SDK headers with gcc needs the class-memaccess warning off: the
            # runtime clears types that have a constructor in C++. Clang does not know the option.
            command += ['-std=gnu17'] if language == 'c' else (
                ['-std=c++17'] if 'clang' in self.cc else ['-std=c++17', '-Wno-class-memaccess'])
            if strict:
                command += ['-Wall', '-Wextra', '-Werror']
            command += ['-D' + d for d in defines] + ['-I' + str(p) for p in self.includes]
            command += ['-S', '-masm=intel', str(source), '-o', str(asm)] if asm \
                else ['-c', str(source), '-o', str(obj)]
        return command

    def build(self, tasks):
        """Compiles (source, object or None, options) tasks in parallel. Stops at the first error."""
        def run(task):
            source, obj, options = task
            command = self.command(source, obj, **options)
            r = subprocess.run(command, capture_output=True, text=True, errors='replace', timeout=1800)
            (self.out / 'log' / (Path(obj or source).stem + '.txt')).write_text(
                ' '.join(command) + '\n' + r.stdout + r.stderr, encoding='utf-8')
            return None if r.returncode == 0 else '%s failed (%d):\n%s' % (
                Path(source).name, r.returncode, (r.stdout + r.stderr)[-6000:])

        with ThreadPoolExecutor(self.jobs) as pool:
            for problem in pool.map(run, tasks):
                if problem:
                    raise SystemExit('CHECK_ERROR compile ' + problem)

    def link(self, exe, objects):
        if os.name == 'nt':
            command = [self.cc] + [str(o) for o in objects] + ['/Fe' + str(exe), '/link', 'Synchronization.lib']
        else:
            command = [self.cxx] + [str(o) for o in objects] + ['-pthread', '-lm', '-o', str(exe)]
        r = subprocess.run(command, capture_output=True, text=True, errors='replace', timeout=900)
        (self.out / 'log' / (exe.stem + '.txt')).write_text(
            ' '.join(command) + '\n' + r.stdout + r.stderr, encoding='utf-8')
        if r.returncode:
            raise SystemExit('CHECK_ERROR link %s failed (%d):\n%s' % (exe.name, r.returncode,
                                                                       (r.stdout + r.stderr)[-6000:]))


# The timeout of one program run, in seconds. The mutant part uses a short one: a correct run
# takes less than a second, and a mutant can make a program loop.
RUN_TIMEOUT = 180


def run(exe, *args, timeout=None):
    """Runs one program of the check without the SPU variables of the environment."""
    timeout = RUN_TIMEOUT if timeout is None else timeout
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(('SPU_', 'SPURS_', 'YDKJ_', 'LBP_', 'GHX_', 'MS_NATIVE_'))}
    try:
        r = subprocess.run([str(Path(exe).resolve())] + list(args), capture_output=True, text=True, errors='replace',
                           timeout=timeout, env=env, cwd=str(exe.parent))
    except subprocess.TimeoutExpired:
        return -1, '', 'timeout after %d s' % timeout
    return r.returncode, r.stdout, r.stderr


def changed(name, text, patterns):
    """The text with each (pattern, replacement) of a mutant applied exactly once."""
    for pattern, replacement in patterns:
        text, n = re.subn(pattern, replacement, text)
        if n != 1:
            raise SystemExit('CHECK_ERROR mutant %s: %d matches of %s' % (name, n, pattern))
    return text


# ---------------------------------------------------------------- the check

class Check:
    def __init__(self, cc, out):
        self.out = out
        (out / 'obj').mkdir(parents=True, exist_ok=True)
        (out / 'build').mkdir(parents=True, exist_ok=True)
        self.b = Builder(cc, out)
        self.common = None

    def common_objects(self):
        """The objects that each behavior program shares: the runtime, the lifted code, the fixture."""
        if self.common is None:
            obj = self.out / 'obj'
            tasks = [(s, obj / (s.stem + '.o'), dict(strict=False)) for s in RUNTIME + PLATFORM]
            for k in KERNELS:
                kernel, lifted = generated(k)
                write(self.out / ('direct_%s_kernel.c' % k['name']), kernel)
                write(self.out / ('direct_%s_lifted.c' % k['name']), lifted)
                tasks.append((self.out / ('direct_%s_lifted.c' % k['name']),
                              obj / ('direct_%s_lifted.o' % k['name']), dict(strict=True)))
            write(self.out / 'direct_programs.h', program_table())
            tasks.append((FIXTURE, obj / 'spu_kernel_direct.o', dict(strict=True)))
            self.b.build(tasks)
            self.common = [t[1] for t in tasks]
        return self.common

    def program(self, k, edits=()):
        """Links the behavior program of kernel k. edits: [(name, target, [(pattern, replacement)])]."""
        label = '_'.join(name for name, _, _ in edits) or 'plain'
        common = self.common_objects()
        sources = {'kernel': read(self.out / ('direct_%s_kernel.c' % k['name'])),
                   'adapter': read(k['adapter'])}
        for name, target, patterns in edits:
            sources[target] = changed(name, sources[target], patterns)
        tasks = []
        for target, language in (('kernel', 'c'), ('adapter', 'cpp')):
            path = self.out / 'build' / ('%s_%s_%s.%s' % (k['name'], target, label, language))
            write(path, sources[target])
            tasks.append((path, self.out / 'obj' / ('%s_%s_%s.o' % (k['name'], target, label)),
                          dict(strict=True, language=language, defines=k['defines'] if language == 'cpp' else ())))
        # The fixture names the entry and the counters of both kernels. The program links one adapter.
        other = [o for o in KERNELS if o is not k][0]
        stub = self.out / 'build' / ('%s_other_%s.c' % (k['name'], label))
        write(stub, '/* Generated by scripts/check_spu_kernel_direct.py. */\n#include <stdint.h>\n'
                    '#include "spu_context.h"\nvoid %s(spu_context* ctx) { (void)ctx; }\n'
                    'void %s(uint64_t* out) { int i; for (i = 0; i < 6; ++i) out[i] = 0; }\n'
               % (other['entry'], other['counters']))
        tasks.append((stub, self.out / 'obj' / ('%s_other_%s.o' % (k['name'], label)), dict(strict=True)))
        self.b.build(tasks)
        exe = self.out / ('spu_kernel_direct_%s_%s.exe' % (k['name'], label))
        self.b.link(exe, common + [t[1] for t in tasks])
        return exe

    def behavior(self, exe, k, expect_pass, modes=('native', 'shadow', 'reference')):
        """Runs the modes of one behavior program. Returns the problems."""
        problems = []
        for mode in modes:
            code, stdout, stderr = run(exe, k['name'], mode)
            passed = 'PASS spu kernel direct behavior: %s %s, %d scenarios\n' % (k['name'], mode, SCENARIOS) in stdout
            if expect_pass and (code or not passed):
                problems.append('%s %s: exit %d\n%s%s' % (k['name'], mode, code, stdout[-3000:], stderr[-4000:]))
            if not expect_pass and (code == 0 or passed):
                problems.append('%s %s: the mutant passed' % (k['name'], mode))
        return problems

    def assembly(self, k):
        """Compiles the real kernel to assembly and checks its code. Returns the problems."""
        x, state = k['x'], k['state']
        source = self.out / ('asm_%s.c' % k['name'])
        write(source, '#include "%s"\n/* The compiler makes the helpers as standalone functions. */\n'
                       'void (*const direct_%s_write)(%s*, uint32_t, u128) = %s_write;\n'
                       'u128 (*const direct_%s_read)(%s*, uint32_t) = %s_read;\n'
                       % (k['source'].name, x, state, x, x, state, x))
        asm = self.out / ('%s.asm' % k['name'])
        self.b.build([(source, None, dict(strict=True, asm=asm))])
        return assembly_checks(read(asm), k)


def assembly_checks(text, k):
    x = k['x']
    problems = []
    copies = re.findall(r'^\s*(?:call|jmp)\s[^\n]*\b\w*mem(?:cpy|set|move)\w*', text, re.M)
    if copies:
        problems.append('the code of the kernel has %d calls or jumps to memcpy, memset or memmove' % len(copies))
    m = re.search(r'(?ms)^"?%s_write"?:[^\n]*\n(.*?)(?=^\s*(?:\.cfi_endproc|\.seh_endproc|# -- End function))' % x, text)
    if not m:
        return problems + ['%s_write is not a function of the assembly' % x]
    body = m.group(1)
    stores = re.findall(r'^\s*(v?mov[a-z0-9]*)\s+(?:[a-z]+ ptr )?(\[[^\]]*\]),', body, re.M | re.I)
    if len(stores) != 1 or stores[0][0].lower() not in (
            'movups', 'movaps', 'movdqu', 'movdqa', 'movntdq', 'vmovups', 'vmovaps', 'vmovdqu', 'vmovdqa',
            'vmovntdq') or re.match(r'\[(?:rsp|rbp)', stores[0][1]):
        problems.append('%s_write is not one 16-byte store to the local store: %s' % (x, stores))
    if re.search(r'^\s*(?:call|jmp)\s', body, re.M) or not re.search(r'^\s*ret', body, re.M):
        problems.append('%s_write has a call or a jump, or no return:%s' % (x, body))
    return problems


def mutants(k):
    """The mutants of one kernel: (name, target, [(pattern, replacement)])."""
    X, x, state = k['X'], k['x'], k['state']
    entry = 'MOTORSTORM_VEHICLE_ENTRY' if k['name'] == 'vehicle' else 'MOTORSTORM_PARTICLE_ENTRY'
    size = 'MOTORSTORM_VEHICLE_LS_SIZE' if k['name'] == 'vehicle' else 'MOTORSTORM_PARTICLE_LS_SIZE'
    state_line = r'    %s state\{\};\n' % state
    state_text = r'    %s state{};\n' % state  # the same line as the text of a replacement
    return [
        ('call_without_resume', 'kernel', [(
            r'if \(_r != %s_RETURNED && !\(s->resume && s->resume\(s, \(ret\)\)\)\) return _r;' % X,
            r'if (_r != %s_RETURNED) return _r;' % X)]),
        ('stop_address_plus_four', 'kernel', [(
            r'return %s_bail\(s, 0x%05X\);' % (x, k['a']['T0']), r'return %s_bail(s, 0x%05X);' % (x, k['a']['T0'] + 4))]),
        ('store_dropped', 'kernel', [(
            r'spu_ls_store16\(s->ls \+ \(lsa & 0x3ffffu & ~0xfu\), v\);', r'(void)s; (void)lsa; (void)v;')]),
        ('interrupt_test_dropped', 'kernel', [(r'ctx && ctx->int_enable &&', r'ctx && 0 &&')]),
        ('resume_at_return_address', 'adapter', [(r'aim\(ctx, state->bail_pc\);', r'aim(ctx, ret);')]),
        ('resume_keeps_stop_address', 'adapter', [(r'    state->pc = ctx->pc;\n    return 1;', r'    return 1;')]),
        ('handoff_without_pc', 'adapter', [(r'    ctx->pc = address;\n', r'')]),
        ('handoff_at_zero', 'adapter', [(
            r'if \(state\.bail_pc\) aim\(ctx, state\.bail_pc\);\n    else ctx->pc = state\.pc;',
            r'aim(ctx, state.bail_pc);')]),
        ('handoff_to_entry_function', 'adapter', [(
            r'spu_lifted_lookup\(ctx, address\);', r'spu_lifted_lookup(ctx, %s);' % entry)]),
        ('kernel_writes_register_copy', 'adapter', [(
            state_line, r'    static thread_local u128 copy_registers[128];\n' + state_text), (
            r'state\.gpr = ctx->gpr;',
            r'std::memcpy(copy_registers, ctx->gpr, sizeof copy_registers);\n    state.gpr = copy_registers;')]),
        ('kernel_writes_store_copy', 'adapter', [(
            state_line, r'    static thread_local uint8_t copy_store[%s];\n' % size + state_text), (
            r'state\.ls = ctx->ls;',
            r'std::memcpy(copy_store, ctx->ls, sizeof copy_store);\n    state.ls = copy_store;')]),
        ('stop_runs_lifted_entry_again', 'adapter', [(
            r'else if \(run == Run::handed\) \+\+g_stops;',
            r'else if (run == Run::handed) { ++g_stops; %s(ctx); }' % k['original'])]),
    ]


# ---------------------------------------------------------------- benchmark

BENCH = ROOT / 'scripts/fixtures/spu_kernel_direct_bench.c'


def benchmark(check):
    """Runs the benchmark. Returns the problems."""
    body = function_body(read(KERNELS[0]['source']),
                         'static inline void vu_write(MotorstormVehicleState* s, uint32_t lsa, u128 v)')
    # The store of vehicle_update.c for the benchmark fixture. StoreState has the fields that
    # the store reads.
    write(check.out / 'direct_store.h',
          '/* Generated by scripts/check_spu_kernel_direct.py: the store of vehicle_update.c. */\n'
          'static inline void direct_write(StoreState* s, uint32_t lsa, u128 v) {%s}\n'
          % body.replace('MotorstormVehicleState', 'StoreState'))
    obj = check.out / 'obj/spu_kernel_direct_bench.o'
    check.b.build([(BENCH, obj, dict(strict=True))])
    exe = check.out / 'spu_kernel_direct_bench.exe'
    check.b.link(exe, [obj])
    code, stdout, stderr = run(exe)
    if code or 'STORES different=0' not in stdout:
        return ['benchmark: exit %d\n%s%s' % (code, stdout[-2000:], stderr[-2000:])]
    problems, results = [], {}
    for line in stdout.split('\n'):
        m = re.match(r'BENCH round=(\d+) case=(.+) side=(cow|direct) ns=([\d.]+)', line)
        if m:
            results.setdefault((m.group(2), m.group(3)), []).append(float(m.group(4)))
    names = ('48 pages, 48 stores', '8 pages, 384 stores', '1 page, 48 stores', 'call frame')
    for name in names:
        cow, direct = results.get((name, 'cow'), []), results.get((name, 'direct'), [])
        if len(cow) < 5 or len(direct) < 5:
            problems.append('benchmark %s: %d and %d measurements' % (name, len(cow), len(direct)))
            continue
        a, b = statistics.median(cow), statistics.median(direct)
        print('BENCHMARK %s before: p50 %.2f ns (min %.2f, max %.2f); now: p50 %.2f ns (min %.2f, max %.2f);'
              ' now / before = %.3f' % (name + ':', a, min(cow), max(cow), b, min(direct), max(direct),
                                       b / a if a else 0.0))
        if b > a:
            problems.append('benchmark %s: the direct path is slower (p50 %.2f ns against %.2f ns)' % (name, b, a))
    print('BENCHMARK limit: one thread of the build machine, 9 rounds with alternating sides. The numbers '
          'are the store and the call frame without the work of a kernel. This is not a frame time.')
    return problems


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    global RUN_TIMEOUT
    parser.add_argument('--only', default='static,asm,behavior,mutants,bench',
                        help='the parts to run, comma separated')
    parser.add_argument('--output', default=str(ROOT / 'build/self-tests/spu-kernel-direct'))
    args = parser.parse_args()
    parts = [p for p in args.only.split(',') if p]
    unknown = [p for p in parts if p not in ('static', 'asm', 'behavior', 'mutants', 'bench')]
    if unknown:
        raise SystemExit('unknown part: %s' % ', '.join(unknown))
    out = Path(args.output)
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True, exist_ok=True)
    check = Check(compiler(), out)
    problems = []
    if 'static' in parts:
        for k in KERNELS:
            bad, counts, tests = text_checks(k)
            problems += ['%s: %s' % (k['name'], p) for p in bad[:20]]
            if len(bad) > 20:
                problems.append('%s: %d more problems' % (k['name'], len(bad) - 20))
            print('TEXT %s: %d jump statements (%d stop at lifted code, %d jump, %d enter by address), %d stops at '
                  'the entry of lifted code, %d dead stops, %d interrupt tests, %s'
                  % (k['name'], counts['stop'] + counts['jump'] + counts['address'], counts['stop'], counts['jump'],
                     counts['address'], counts['call'], counts['dead'], tests, 'ok' if not bad else '%d problems'
                     % len(bad)))
    if 'asm' in parts:
        with ThreadPoolExecutor(len(KERNELS)) as pool:
            for k, bad in zip(KERNELS, pool.map(check.assembly, KERNELS)):
                problems += ['%s: %s' % (k['name'], p) for p in bad]
                print('CODE %s: %s' % (k['name'], 'ok' if not bad else '; '.join(bad)))
    if 'behavior' in parts:
        for k in KERNELS:
            bad = check.behavior(check.program(k), k, expect_pass=True)
            problems += bad
            print('BEHAVIOR %s: %s' % (k['name'], 'ok, %d scenarios in 3 modes' % SCENARIOS if not bad else bad[0]))
    if 'mutants' in parts:
        RUN_TIMEOUT = 20
        rejected = 0
        for k in KERNELS:
            for name, target, patterns in mutants(k):
                try:
                    # Only the native mode must fail: the reference mode does not run the mutant, and
                    # the shadow mode keeps the result of the lifted code.
                    bad = check.behavior(check.program(k, [(name, target, patterns)]), k, expect_pass=False,
                                         modes=('native',))
                except SystemExit as error:
                    bad = [str(error)]
                problems += ['mutant %s %s: %s' % (k['name'], name, p) for p in bad]
                rejected += not bad
        print('MUTANTS %d of %d rejected' % (rejected, sum(len(mutants(k)) for k in KERNELS)))
        if rejected != sum(len(mutants(k)) for k in KERNELS):
            problems.append('%d mutants passed' % (sum(len(mutants(k)) for k in KERNELS) - rejected))
    if 'bench' in parts:
        problems += benchmark(check)
    for problem in problems:
        print('CHECK FAILED: ' + problem)
    if problems:
        return 1
    print('PASS spu kernel direct: %s' % ', '.join(parts))
    return 0


if __name__ == '__main__':
    sys.exit(main())
