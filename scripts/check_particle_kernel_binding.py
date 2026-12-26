"""Checks the build-time binding of the native particle kernel through the real lifted entry.

The wrapper that scripts/native_game_binding.py makes (the lifted name
jobmod_556b30b5e654_e12e20_spu_func_00012030) calls the native entry. The check binds a copy of the
generated unit with the real binder, compiles it with the flags of the game, and links it with the
runtime, the kernel, the adapter and scripts/fixtures/particle_kernel_binding.cpp. Each kernel pair
runs through the lifted function and through the wrapper from the same state. The whole context
before the drain of the call bracket and after it must be equal (outside the step counter), and both
results must equal the return state of the pair.

Cases: modes native and shadow (native runs = pairs, no difference), mode reference, a changed
code byte, and a stopped kernel (0 native runs). Each adapter mutant must be rejected.

Usage: python scripts/check_particle_kernel_binding.py
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import check_particle_kernel as base  # noqa: E402
import native_game_binding as binding  # noqa: E402
import project  # noqa: E402
from check_spu_pm_services import SDK, SPU  # noqa: E402

FIXTURES = base.FIXTURES
OUT = base.OUT / 'binding'
LIMIT = 180  # seconds for one run of a case
ZERO = ('differences_after_drain', 'trampoline_differences', 'pre_state_differences',
        'pair_differences', 'lifted_pair_mismatches')
# The kernel stops after a store to 0x1000 (the data area of the policy manager module: the lifted
# code of the extent does not write there). The store stays in the local store: the lifted code
# goes on at the stop address after a completed statement.
STOP_KERNEL = (base.KERNEL, r'(static pk_status pk_b_012030\(MotorstormParticleState\* s\) \{)',
               r'\1 pk_write(s, 0x1000, spu_il(1)); return pk_bail(s, 0x12034);')
# (name, file, pattern, replacement, arguments of the run). A wrong resume address, a kernel that
# works on a copy of the registers, a second run of the extent, a missing code identity check, and
# two that the design of this kernel makes possible: a wrong entry address (the entry is by
# address) and a trampoline that the native run leaves set.
MUTANTS = [
    ('wrong_resume_address', base.ADAPTER, r'ctx->pc = state\.gpr\[0\]\._u32\[0\];',
     r'ctx->pc = state.gpr[0]._u32[0] + 4;', ()),
    ('no_register_commit', base.ADAPTER, r'state\.gpr = ctx->gpr;',
     r'static thread_local u128 copy_registers[128]; std::memcpy(copy_registers, ctx->gpr, sizeof copy_registers);'
     r'\n    state.gpr = copy_registers;', ()),
    ('second_run', base.ADAPTER, r'if \(reason\) game_original_particle_commands\(ctx\);',
     'game_original_particle_commands(ctx);', ()),
    ('no_code_identity', base.ADAPTER, r'if \(!game_particle_kernel_code_matches\(ctx\)\) return R_CODE;', ';',
     ('--corrupt', '--expect-stopped')),
    ('wrong_entry', base.ADAPTER, r'motorstorm_particle_kernel\(&state, MOTORSTORM_PARTICLE_ENTRY\)',
     'motorstorm_particle_kernel(&state, 0x12128u)', ()),
    ('trampoline_set', base.ADAPTER, r'ctx->pc = state\.gpr\[0\]\._u32\[0\];',
     r'\g<0> g_spu_trampoline_fn = spu_indirect_branch;', ()),
    ('pm_service_refused', base.ADAPTER, r'if \(!ctx->policy_mode',
     r'if (g_spu_pm_svc_on) return R_PM; \g<0>', ('--pm-services',)),
]


def changed(file: Path, pattern: str, replacement: str) -> str:
    text, count = re.subn(pattern, replacement, file.read_text(encoding='utf-8'))
    if count != 1:
        raise RuntimeError('%s: the pattern occurs %d times' % (file.name, count))
    return text


def objects(jobs, env):
    base.compile_all(env, jobs)
    return [o for _, o, _ in jobs]


def build(name: str, adapter: str, kernel: str, shared: list, env) -> Path:
    out = OUT / name
    out.mkdir(parents=True, exist_ok=True)
    (out / 'adapter.cpp').write_text(adapter, encoding='utf-8', newline='\n')
    (out / 'particle_kernel.c').write_text(kernel, encoding='utf-8', newline='\n')
    own = objects([(out / 'adapter.cpp', out / 'adapter.obj', base.ADAPTER_FLAGS),
                   (out / 'particle_kernel.c', out / 'particle_kernel.obj', base.KERNEL_FLAGS)], env)
    exe = out / 'binding.exe'
    base.link(env, exe, shared + own)
    return exe


def run(exe: Path, mode: str, options: tuple, pairs: list, expected: int) -> list:
    """Runs one case. Returns the problems: an empty list when the case passes. A run that passes
    the time limit is a problem: a failure of a case, and a rejection of a mutant."""
    try:
        result = subprocess.run([str(exe), '--mode', mode, *options, *map(str, pairs)], cwd=exe.parent,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, errors='replace',
                                timeout=LIMIT)
    except subprocess.TimeoutExpired:
        print('  %-9s %-28s passed the time limit of %d s' % (mode, ' '.join(options) or '-', LIMIT), flush=True)
        return ['passed the time limit']
    line = next((l for l in result.stdout.splitlines() if l.startswith('BINDING ')), '')
    values = dict(re.findall(r'(\w+)=(\S+)', line))
    if not line:
        return ['no BINDING line', result.stdout[-600:], result.stderr[-600:]]
    problems = [key + '=' + values[key] for key in ZERO if int(values[key]) != 0]
    if int(values['native_runs']) != expected:
        problems.append('native runs %s, expected %d' % (values['native_runs'], expected))
    if result.returncode != 0 and not problems:
        problems.append('exit code %d' % result.returncode)
        problems.append(result.stderr[-400:])
    print('  %-9s %-28s native runs %-4s of %s pairs, %s' % (
        mode, ' '.join(options) or '-', values['native_runs'], values['pairs'],
        ' '.join('%s=%s' % (key, values[key]) for key in ZERO)), flush=True)
    return problems


def main() -> int:
    config_path = ROOT / 'config/local.json'
    if os.name != 'nt' or not config_path.exists():
        print('SKIP native particle kernel binding: needs Windows and config/local.json')
        return 0
    unit, elf = base.inputs()
    if not (unit / 'spu_recomp.c').exists() or not elf.exists():
        print('SKIP native particle kernel binding: needs the generated unit and the ELF')
        return 0
    # The collision pairs have the entry 0xA700, not the entry of the kernel. The plain check covers them.
    pair_files = [base.OUT / 'pairs' / ('job_%d.bin' % job) for job in base.JOBS]
    if not all(p.exists() for p in pair_files):
        base.generate()
        base.capture(unit, elf)
    kernel_contract = base.contract((unit / 'spu_recomp.c').read_bytes(), base.BODY_SHA256)
    if binding.digest(elf) != kernel_contract.elf_sha256:
        print('CHECK FAILED: the ELF is not the production ELF of the contract')
        return 1
    count = sum(p.stat().st_size // base.RECORD for p in pair_files)
    OUT.mkdir(parents=True, exist_ok=True)
    # The bound unit: the same transform as the build.
    bound = base.bind('binding', unit, elf, kernel_contract)
    env = project.build_environment()
    shared_dir = OUT / 'shared'
    shared = objects(base.runtime_jobs() + [
        # The binding context keeps the real SPU address alias (FIXTURE_REAL_SPU_ALIAS). The
        # runtime sources of the harness leave its file out, so the link needs it here.
        (SDK / 'runtime/syscalls/spu_ea_alias.c', shared_dir / 'spu_ea_alias.obj', base.C + base.COMMON),
        (FIXTURES / 'particle_kernel_binding.c', shared_dir / 'binding_context.obj', base.C + base.COMMON),
        (bound / 'spu_recomp.c', shared_dir / 'bound_unit.obj', base.LIFTED_PLAIN),
        (SPU / 'spu_dispatch_mt.c', shared_dir / 'spu_dispatch_mt.obj', base.C + base.COMMON),
        (FIXTURES / 'particle_kernel_binding.cpp', shared_dir / 'binding_main.obj', base.CXX + base.COMMON + base.FAST),
    ], env)
    failed = []
    adapter = base.ADAPTER.read_text(encoding='utf-8')
    kernel = base.KERNEL.read_text(encoding='utf-8')
    exe = build('base', adapter, kernel, shared, env)
    for mode, options, expected in (('native', (), count), ('shadow', (), count), ('reference', (), 0),
                                    ('native', ('--corrupt', '--expect-stopped'), 0),
                                    ('native', ('--pm-services',), count),
                                    ('shadow', ('--pm-services',), count),
                                    ('reference', ('--pm-services',), 0),
                                    ('native', ('--pm-services', '--corrupt', '--expect-stopped'), 0)):
        problems = run(exe, mode, options, pair_files, expected)
        if problems:
            failed.append('%s %s: %s' % (mode, ' '.join(options), '; '.join(problems)))
    stop = build('stop', adapter, changed(*STOP_KERNEL), shared, env)
    for options in (('--expect-stopped',), ('--pm-services', '--expect-stopped')):
        problems = run(stop, 'native', options, pair_files, 0)
        if problems:
            failed.append('stopped kernel %s: %s' % (' '.join(options), '; '.join(problems)))
    rejected = 0
    for name, file, pattern, replacement, options in MUTANTS:
        exe = build(name, changed(file, pattern, replacement), changed(*STOP_KERNEL) if name == 'no_restore' else kernel,
                    shared, env)
        problems = run(exe, 'native', options, pair_files, 0 if '--expect-stopped' in options else count)
        if problems:
            rejected += 1
            print('  mutant %s rejected: %s' % (name, '; '.join(problems)[:300]), flush=True)
        else:
            failed.append('mutant %s is NOT rejected' % name)
    if failed:
        print('CHECK FAILED: native particle kernel binding')
        for line in failed:
            print('  ' + line)
        return 1
    print('PASS native particle kernel binding: %d pairs, %d native runs in mode native and in mode shadow, '
          'the context after the drain equals the lifted context in all bytes outside the step counter, '
          'the state after a native run is the return address with no trampoline; reference mode, a changed '
          'code byte and a stopped kernel: 0 native runs; %d of %d adapter mutants rejected' % (
              count, count, rejected, len(MUTANTS)))
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except RuntimeError as error:
        print('CHECK FAILED: native particle kernel binding: %s' % error)
        sys.exit(1)
