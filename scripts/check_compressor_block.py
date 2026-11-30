#!/usr/bin/env python3
"""Checks the native compressor block leaf against the production interpreter.

The leaf (src/motorstorm/compressor_block_leaf.c) runs LS 0x2F078..0x2F340 of the mstream DSP
compressor (SPU lift image 20, LS base 0x2EF80). scripts/fixtures/compressor_block_fixture.c
runs the real prologue at 0x2F010 with a link to a STOP on two contexts: the interpreter with
the leaf in reference mode, and the interpreter with the leaf in native mode or in shadow mode.
It asserts equal run result, step count, last PC, budget flag, caller TLS queue, byte-equal whole
context, unchanged host FP control word, and the planned number of leaf executions. Cases cover
input shapes, loop counters, instruction budgets, legacy ceilings, dispatcher state guards,
resume at the leaf entry, a stop inside the extent, patched code words, self-modifying stores,
a link inside the extent and an off-lattice loop counter. Every case runs under 4 host rounding
modes.

Before the build it binds the committed files to the private image: the image sha256, the FNV-1a-64
of the PT_LOAD (the registered stage-probe fingerprint), the FNV-1a-64 and sha256 of the extent,
and the equality of the committed transcription with the output of scripts/spu/transcribe_spu_leaf.py
on that image. It also compiles the adapter. Then it rejects these mutants: kernel statements,
identity constant, step count, last PC, resume PC, every guard, the shadow comparison.

The check needs the private image: --image PATH, else
build/extracted/debug_dsp/mstream_dsp_dbg_compressor.pic (scripts/spu/lift_ms1_debug_dsp.py).
Without it it prints SKIP and returns 0. Windows with clang-cl (MV_CLANG) or Linux with gcc.
Exit code: 0 PASS, 1 a case or a mutant fails.

Usage: python scripts/check_compressor_block.py [--image PATH] [--compiler PATH]
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time

root = Path(__file__).resolve().parents[1]
spu = root / 'vendor/ps3recomp/runtime/spu'
kernel = root / 'src/motorstorm'
IMAGE_SHA256 = 'd12836c68f68a920f151dd45a4e1af1ec91db61d7547a0529d73e57711d0bb25'
PT_LOAD_FNV1A64 = 0x3F57764801E41780      # registered stage-probe fingerprint of lift image 20
BASE_LS, LOAD_LS, LOAD_SIZE = 0x2EF80, 0x2F000, 0xD00

parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
parser.add_argument('--image', default=os.environ.get('MV_COMPRESSOR_IMAGE'))
parser.add_argument('--compiler', default=os.environ.get('MV_CLANG') or os.environ.get('CC') or shutil.which('clang-cl' if os.name == 'nt' else 'cc'))
parser.add_argument('--out', default=root / 'build/self-tests/compressor-block')
args = parser.parse_args()
assert args.compiler, 'Set MV_CLANG, CC or --compiler'
image = Path(args.image) if args.image else root / 'build/extracted/debug_dsp/mstream_dsp_dbg_compressor.pic'
if not image.is_file():
    print('SKIP compressor block leaf: private image not found ' + str(image))
    sys.exit(0)
image = image.resolve()
out = Path(args.out)
out.mkdir(parents=True, exist_ok=True)
env = {k: v for k, v in os.environ.items() if not k.startswith(('SPU_', 'SPURS_', 'YDKJ_', 'LBP_', 'GH3_'))}
records = []


def fnv1a64(data):
    h = 1469598103934665603
    for x in data:
        h = ((h ^ x) * 1099511628211) & 0xFFFFFFFFFFFFFFFF
    return h


def constant(header, name):
    """Value text of one #define of the header: a hexadecimal number or a sha256 string."""
    found = re.search(r'^#define ' + name + r' (0x[0-9A-Fa-f]+u(?:ll)?|"[0-9a-f]{64}")$', header, re.M)
    assert found, 'missing constant ' + name
    return found.group(1).strip('"')


def number(text):
    return int(text.rstrip('ul'), 16)


# 1. The committed identity against the private image.
header = (kernel / 'compressor_block_leaf.h').read_text(encoding='utf-8')
begin = number(constant(header, 'COMPRESSOR_BLOCK_BEGIN_PC'))
end = number(constant(header, 'COMPRESSOR_BLOCK_END_PC'))
code_fnv = number(constant(header, 'COMPRESSOR_BLOCK_CODE_FNV1A64'))
pic = image.read_bytes()
assert pic[:6] == b'\x7fELF\x01\x02', 'image must be ELF32 big-endian'
assert hashlib.sha256(pic).hexdigest() == constant(header, 'COMPRESSOR_BLOCK_IMAGE_SHA256') == IMAGE_SHA256, 'image identity'
phoff = int.from_bytes(pic[0x1C:0x20], 'big')
phentsize, phnum = int.from_bytes(pic[0x2A:0x2C], 'big'), int.from_bytes(pic[0x2C:0x2E], 'big')
loads = [(int.from_bytes(pic[p:p + 4], 'big'), int.from_bytes(pic[p + 4:p + 8], 'big'),
          int.from_bytes(pic[p + 8:p + 12], 'big'), int.from_bytes(pic[p + 16:p + 20], 'big'))
         for p in range(phoff, phoff + phnum * phentsize, phentsize)]
load = [(off, vaddr, size) for kind, off, vaddr, size in loads if kind == 1 and size]
assert len(load) == 1, 'expected one PT_LOAD with data'
off, vaddr, size = load[0]
assert vaddr == 0x80 and size == LOAD_SIZE, 'unexpected primary PT_LOAD'
assert fnv1a64(pic[off:off + size]) == PT_LOAD_FNV1A64, 'PT_LOAD fingerprint'
extent_file = off + (begin - BASE_LS) - vaddr
extent = pic[extent_file:extent_file + (end - begin)]
assert len(extent) == end - begin and (begin - BASE_LS) >= vaddr and (end - BASE_LS) <= vaddr + size
assert fnv1a64(extent) == code_fnv, 'extent fingerprint'
assert hashlib.sha256(extent).hexdigest() == constant(header, 'COMPRESSOR_BLOCK_EXTENT_SHA256'), 'extent sha256'
identity = dict(
    image_sha256=IMAGE_SHA256, pt_load_ls=[hex(LOAD_LS), hex(LOAD_LS + size)], pt_load_fnv1a64=f'0x{PT_LOAD_FNV1A64:016X}',
    extent_ls=[hex(begin), hex(end)], extent_file_offset=extent_file, extent_bytes=len(extent),
    extent_fnv1a64=f'0x{code_fnv:016X}', extent_sha256=hashlib.sha256(extent).hexdigest())

# 2. The committed transcription is the output of the committed tool on that image.
transcribed = out / 'transcribed.inc'
tool = subprocess.run([sys.executable, str(root / 'scripts/spu/transcribe_spu_leaf.py'), str(image),
                       f'{BASE_LS:X}', f'{begin:X}', f'{end:X}', str(transcribed), 'COMPRESSOR_BLOCK', 'compressor_block'],
                      cwd=root, env=env, capture_output=True, text=True)
assert tool.returncode == 0, tool.stdout + tool.stderr
committed_body = (kernel / 'compressor_block_body.inc').read_text(encoding='utf-8')
assert transcribed.read_text(encoding='utf-8') == committed_body, 'compressor_block_body.inc differs from the transcription of the image'
records.append(dict(step='identity', exit=0, identity=identity, transcription_sha256=hashlib.sha256(committed_body.encode()).hexdigest()))

# Link the actual option readers; an adapter invocation is forbidden in this leaf fixture.
channels = (spu / 'spu_channels.c').read_text(encoding='utf-8')
a = channels.index('int spu_native_owned_enabled(void)'); b = channels.index('void spu_native_owned_interpret', a)
config = out / 'owned-config-boundary.c'
config.write_text('#include "spu_native_owned.h"\n#include <stdio.h>\n#include <stdlib.h>\n#include <string.h>\n#include <limits.h>\n' + channels[a:b] +
    'void spu_native_owned_interpret(spu_context* ctx) { (void)ctx; fputs("Unexpected owned adapter in leaf fixture\\n",stderr); abort(); }\n'
    'int g_spu_pm_svc_on=0;int spu_pm_svc_can_run(const spu_context* c,uint32_t pc){(void)c;(void)pc;fputs("unexpected policy service\\n",stderr);abort();}'
    'void spu_pm_svc_drain_done(spu_context* c,uint32_t r){(void)c;(void)r;fputs("unexpected policy service\\n",stderr);abort();}\n', encoding='utf-8')
dump = out / 'owned-job-dump.c'
dump.write_text('#include "spu_context.h"\n#include "spu_native_owned.h"\n#include "spu_job_dump.inc"\n', encoding='utf-8')


# Count real runtime environment reads without replacing getenv results.
reader = r'''
static atomic_uint leaf_test_env_reads;
unsigned leaf_test_environment_reads(void) { return atomic_load(&leaf_test_env_reads); }
static char* leaf_test_getenv(const char* name) {
    static const char* options[]={"SPU_LS_LOWREAD","SPU_LS_WATCH","SPU_SMC_WATCH",
        "SPU_PCHIST","SPU_TRACE_CALLS","SPU_BOUNDARY_DIR","SPU_CALLTRACE"};
    for(unsigned i=0;i<sizeof(options)/sizeof(options[0]);i++)
        if (!strcmp(name,options[i])) { atomic_fetch_add(&leaf_test_env_reads,1);break; }
    return getenv(name);
}
#define getenv leaf_test_getenv
'''
anchor = '/* Work descriptor for the next SYS_SPU_THREAD_STOP_RECEIVE_EVENT service'
source = (spu / 'spu_interp.c').read_text(encoding='utf-8')
assert source.count(anchor) == 1
production = out / 'instrumented-interpreter.c'
production.write_text(source.replace(anchor, reader + '\n' + anchor), encoding='utf-8')


def compile(command, log):
    command = [str(x) for x in command]
    r = subprocess.run(command, cwd=root, env=env, capture_output=True, text=True)
    log.write_text(r.stdout + r.stderr, encoding='utf-8')
    return r, command


UNITS = ('compressor_block_leaf.c', 'compressor_block_body.inc', 'compressor_block_leaf.h')

# Production compile options of the Debug build with clang-cl (build.ninja): the runtime units and
# the fixture use the options of the interpreter unit; the leaf uses the options of the vehicle
# kernel (src/motorstorm/native_world.cmake). The interpreter and the leaf share the float helper
# definitions, so the check keeps the production difference in optimization level and ISA.
DEFINES = ['-DPPU_FM3=1', '-DSPU_FLOAT_FAST=1', '-DSPU_SIMD=1']
if os.name == 'nt':
    RUNTIME = ['/nologo', '/std:c17', '/Gy', '/Gw', '/clang:-O1', '/Ob1', '/clang:-fno-strict-aliasing',
               '/clang:-ffp-contract=off', '/UNDEBUG', '/D_CRT_SECURE_NO_WARNINGS', '-msse4.1']
    KERNEL = ['/O2', '/Ob2', '/arch:AVX2', '/w', '/bigobj', '/clang:-O2', '/clang:-mssse3']
else:
    RUNTIME = ['-std=gnu17', '-O1', '-fno-strict-aliasing', '-ffp-contract=off', '-UNDEBUG', '-msse4.1']
    KERNEL = ['-O2', '-ffp-contract=off', '-frounding-math']


def object(source, options, directory, extra_includes=()):
    """Compiles one source to an object file in `directory`."""
    obj = directory / (source.stem + ('.obj' if os.name == 'nt' else '.o'))
    switch = '/I' if os.name == 'nt' else '-I'
    command = [args.compiler, *options, *DEFINES, *[switch + str(p) for p in (root / 'vendor/ps3recomp/include', spu, *extra_includes)],
               '/c', source, '/Fo' + str(obj)] if os.name == 'nt' else \
              [args.compiler, *options, *DEFINES, *[switch + str(p) for p in (root / 'vendor/ps3recomp/include', spu, *extra_includes)],
               '-c', source, '-o', obj]
    r, command = compile(command, directory / (source.stem + '.log'))
    assert r.returncode == 0, r.stdout + r.stderr
    return obj


def build(name, units):
    """units: text of compressor_block_leaf.c, compressor_block_body.inc and compressor_block_leaf.h."""
    directory = out / name
    directory.mkdir(exist_ok=True)
    for file_name, text in zip(UNITS, units):
        (directory / file_name).write_text(text, encoding='utf-8')
    runtime = [object(production, RUNTIME, directory),
               object(root / 'scripts/fixtures/compressor_block_fixture.c', RUNTIME, directory, [directory]),
               *(object(p, RUNTIME, directory) for p in (spu / 'spu_drain.c', spu / 'spu_float_simd.c', config, dump))]
    leaf_obj = object(directory / 'compressor_block_leaf.c', RUNTIME + KERNEL, directory)
    exe = directory / ('fixture.exe' if os.name == 'nt' else 'fixture')
    command = [args.compiler, *runtime, leaf_obj]
    command += ['/Fe' + str(exe), '/link', '/OPT:REF'] if os.name == 'nt' else ['-lpthread', '-lm', '-o', exe]
    r, command = compile(command, directory / 'build.log')
    assert r.returncode == 0, r.stdout + r.stderr
    return exe, command


def run(exe, mode):
    started = time.time()
    try:
        r = subprocess.run([str(exe), mode, str(image)], cwd=exe.parent, env=env, capture_output=True, text=True, timeout=120)
        code, stdout, stderr = r.returncode, r.stdout, r.stderr
    except subprocess.TimeoutExpired as failure:
        code, stdout, stderr = 'timeout', (failure.stdout or b'').decode(errors='replace'), (failure.stderr or b'').decode(errors='replace')
    (exe.parent / (mode + '.log')).write_text(stdout + stderr, encoding='utf-8')
    return code, stdout, stderr, round(time.time() - started, 2)


leaf = (kernel / 'compressor_block_leaf.c').read_text(encoding='utf-8')
body = committed_body
exe, command = build('production', (leaf, body, header))
records.append(dict(step='production build', exit=0, command=command))
for mode in ('normal', 'reference', 'shadow'):
    code, stdout, stderr, seconds = run(exe, mode)
    passed = [line for line in stdout.splitlines() if line.startswith('PASS ')]
    records.append(dict(step='production ' + mode, exit=code, seconds=seconds, pass_line=passed[:1], stderr_tail=stderr[-300:]))
    assert code == 0 and len(passed) == 1, stdout + stderr

# The adapter compiles against the kernel header.
adapter_dir = out / 'adapter'
adapter_dir.mkdir(exist_ok=True)
if os.name == 'nt':
    command = [args.compiler, '/nologo', '/std:c++17', '/EHsc', '/O2', '/UNDEBUG', '/D_CRT_SECURE_NO_WARNINGS',
               '/I' + str(root / 'vendor/ps3recomp/include'), '/I' + str(spu), '/I' + str(kernel),
               '/Fo' + str(adapter_dir) + os.sep, '/c', kernel / 'compressor_block_adapter.cpp']
else:
    command = [args.compiler, '-std=c++17', '-O2', '-I' + str(root / 'vendor/ps3recomp/include'), '-I' + str(spu), '-I' + str(kernel),
               '-c', kernel / 'compressor_block_adapter.cpp', '-o', adapter_dir / 'compressor_block_adapter.o']
r, command = compile(command, adapter_dir / 'build.log')
records.append(dict(step='adapter build', exit=r.returncode, command=command))
assert r.returncode == 0, r.stdout + r.stderr


def changed(text, before, after):
    assert text.count(before) == 1, (before, text.count(before))
    return text.replace(before, after)


# (name, unit, before, after): the text `before` of the unit becomes `after`.
KERNEL_MUTANTS = [
    ('swapped-selb-operands', 'body', 'g[12] = spu_selb(g[25], g[26], g[12]);', 'g[12] = spu_selb(g[26], g[25], g[12]);'),
    ('loop-counter-16', 'body', 'g[36] = spu_ai(g[36], 8u);', 'g[36] = spu_ai(g[36], 16u);'),
    ('accumulator-fm', 'body', 'g[37] = spu_fa(g[6], g[37]);', 'g[37] = spu_fm(g[6], g[37]);'),
    ('store-dropped', 'body', 'spu_ls_write128(c, g[21]._u32[0] + (uint32_t)(0x70), g[13]);', ';'),
    ('last-pc-lnop', 'body', '#define COMPRESSOR_BLOCK_LAST_PC 0x2F338u', '#define COMPRESSOR_BLOCK_LAST_PC 0x2F33Cu'),
    ('loop-condition-nz', 'body', '#define COMPRESSOR_BLOCK_LOOP_CONDITION (c->gpr[2]._u32[0] == 0u)',
     '#define COMPRESSOR_BLOCK_LOOP_CONDITION (c->gpr[2]._u32[0] != 0u)'),
    ('no-code-identity', 'leaf', '    if (!code_matches(c)) goto decline;', '    ;'),
    ('no-trip-count', 'leaf', '    if (!trip_count(c, &n)) goto decline;', '    n = 32u;'),
    ('no-smc-guard', 'leaf', '    if (stores_hit_code(c, n)) goto decline;', '    ;'),
    ('no-irq-guard', 'leaf', '    if (c->irq_saved) goto decline;', '    ;'),
    ('no-resume-guard', 'leaf', '    if (resume >= COMPRESSOR_BLOCK_BEGIN_PC && resume < COMPRESSOR_BLOCK_END_PC) goto decline;', '    ;'),
    ('no-pc-guard', 'leaf', '    if (c->pc != COMPRESSOR_BLOCK_BEGIN_PC) goto decline;', '    ;'),
    ('no-remaining-check', 'leaf', '    if (steps > remaining) goto decline;', '    ;'),
    ('steps-plus-one', 'leaf', '    plan->instructions = steps;', '    plan->instructions = steps + 1;'),
    ('steps-minus-one', 'leaf', '    plan->instructions = steps;', '    plan->instructions = steps - 1;'),
    ('resume-plus-four', 'leaf', '    plan->resume_pc = resume;', '    plan->resume_pc = resume + 4;'),
    ('shadow-ignores-difference', 'leaf', '    free(native); free(reference);\n    abort();\n}', '    free(native); free(reference);\n    return 1;\n}'),
]
IDENTITY_MUTANT = ('wrong-identity-constant', '0x27428AB310A9FC48ull', '0x27428AB310A9FC49ull')
DOCUMENTED_SURVIVORS = ('no-remaining-check', 'no-pc-guard')   # the dispatcher enforces both
results = []


def verdict(code, stderr):
    """(rejected, first line) of one mutant run. A rejection is a FAIL line, an abort with a failure
    line, a hang, or a DIFF line: a shadow comparison that reports a difference."""
    first = next((line for line in stderr.splitlines()
                  if line.startswith(('FAIL ', 'NATIVE_COMPRESSOR_BLOCK_', '[spu-native-leaf]'))), '')
    if code == 'timeout':
        return True, 'hang: the loop did not end'
    return (code == 1 and first.startswith('FAIL ')) or (code == 86 and first != '') \
        or 'NATIVE_COMPRESSOR_BLOCK_DIFF ' in stderr, first


def exercise(name, units, modes, must_abort=()):
    """Builds one mutant and runs `modes`. Runs in `must_abort` must end with the DIFF abort."""
    exe, _ = build('mutant-' + name, units)
    for mode in modes:
        code, stdout, stderr, seconds = run(exe, mode)
        rejected, first = verdict(code, stderr)
        results.append(dict(name=name, mode=mode, exit=code, rejected=rejected, expected=name not in DOCUMENTED_SURVIVORS,
                            abort_required=mode in must_abort, aborted=code == 86 and first.startswith('NATIVE_COMPRESSOR_BLOCK_DIFF'),
                            first=first, seconds=seconds))
        print(('REJECTED' if rejected else 'survives') + f' exit={code} {name} {mode}: {first[:150]}')


for name, unit, before, after in KERNEL_MUTANTS:
    units = {'leaf': leaf, 'body': body, 'header': header}
    units[unit] = changed(units[unit], before, after)
    if name == 'shadow-ignores-difference':
        # The comparison is tested with a kernel fault present: the shadow mode must report it.
        units['body'] = changed(units['body'], *KERNEL_MUTANTS[0][2:])
    modes = ('normal', 'shadow') if unit == 'body' or name == 'shadow-ignores-difference' else ('normal',)
    # A kernel fault must stop the shadow mode: the comparison prints the difference and aborts.
    exercise(name, (units['leaf'], units['body'], units['header']), modes, ('shadow',) if unit == 'body' else ())
exercise(IDENTITY_MUTANT[0], (leaf, body, changed(header, *IDENTITY_MUTANT[1:])), ('normal',))
records.append(dict(step='mutants', results=results))
(out / 'check_compressor_block.json').write_text(json.dumps(records, indent=2), encoding='utf-8')
wrong = [(r['name'], r['mode']) for r in results
         if r['rejected'] != r['expected'] or (r['abort_required'] and not r['aborted'])]
assert not wrong, 'mutants with the wrong outcome: ' + repr(wrong)
print(f'PASS compressor block leaf: identity bound to the private image, transcription equal, normal, reference and '
      f'shadow modes pass; {sum(r["rejected"] for r in results)} mutant runs rejected, '
      f'{sum(not r["expected"] for r in results)} documented survivors')
