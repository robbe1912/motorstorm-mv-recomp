"""Checks the build-time binding of the native kernel of the PVS job through the real lifted entry
of SPU image 210 (jobmod_056ac0eea1a6_e12270).

scripts/native_game_binding.py renames the lifted functions jobmod_056ac0eea1a6_e12270_spu_func_00004030
and jobmod_056ac0eea1a6_e12270_spu_func_000043C0 to game_original_pvs_4030 and game_original_pvs_43c0.
Each lifted name becomes a wrapper of motorstorm_pvs_entry_00004030 or motorstorm_pvs_entry_000043C0.
This check applies the same script, with the contract of the visibility batch and the contracts of
the kernel entries, to the generated unit on a private tree. It compiles the unit with the SPU
runtime, the adapter, the kernel and the visibility batch (the engines of temp/pvskernel/k5_build.py).

It replays the complete dumped jobs (temp/jobdump/pvs-race) from the entry of the job to its
return address. The replay engine compares every job with its dump: exit points, DMA records,
PUT bytes, guest memory and the local store. The dump holds the commands of the lifted path.
It runs five passes:
  native          the kernel runs. Kernel runs must be more than 0. The kernel must return from
                  the job main and must go on natively after lifted code. Every job must equal
                  its dump.
  control         the kernel runs, and a test hook stops it at 0x4208. That is after a lifted leaf
                  that sends a DMA GET with channel writes. The kernel must hand the code to the
                  lifted drain at the stop address. Every job must equal its dump.
  restart mutant  the control on an adapter mutant. The mutant puts the local store of the entry
                  back and runs the lifted entry again after the stop. Every stopped job must
                  differ from its dump. The check must reject the mutant.
  shadow          the kernel runs on a private copy of the context, the lifted code on the live
                  context. The kernel copy stops before the first lifted code. Every job must
                  equal its dump.
  shadow control  mode shadow, and the test hook stops the kernel copy at 0x4098.

The check needs local inputs: config/local.json (key elf), the generated lifted unit, the runtime
objects of temp/pvs/p2_build and the dumped jobs. Windows with clang-cl only.

The first part needs no local input. It audits the identity windows of PVS_JOB and PVS_REENTRY and
the source pins of the two entries and return-address guards, and rejects each mutant. --self-test
runs that part only.

Usage: python scripts/check_pvs_kernel_binding.py [--jobs N] [--chunk N] [--parallel N] [--build] [--self-test]
"""
import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
sys.path.insert(0, str(ROOT / 'temp/pvskernel'))
import native_game_binding as binding  # noqa: E402

BINDING = ROOT / 'scripts/native_game_binding.py'
KERNEL_C = ROOT / 'src/motorstorm/pvs_kernel.c'
KERNEL_H = ROOT / 'src/motorstorm/pvs_kernel.h'
ADAPTER = ROOT / 'src/motorstorm/pvs_kernel_adapter.cpp'
# The staged image of SPU image 210 in the local store.
IMAGE_BASE, IMAGE_END = 0x4000, 0x16660
# The mutable 16-byte slot of the module, and the two words the job writes while it runs: the
# arg-block pointer and the status flag. A window over one of them breaks the code identity from
# the second job on. The adapter then refuses every later job and the kernel never runs.
SLOT_BASE, SLOT_END = 0x16580, 0x16590
RUNTIME_DATA = (('arg-block pointer', 0x16640), ('status flag', 0x16650))
EXPECTED_ENTRIES = (0x04030, 0x043C0)
PVS_CONTRACTS = ('PVS_JOB', 'PVS_REENTRY')
# The windows line of the contract. Each PVS contract block holds it once.
PVS_WINDOWS_LINE = '    windows=((0xf76f80, 0x4000, 0x12580), (0xf89510, 0x16590, 0xb0)))\n'
PVS_WINDOW_MUTANTS = {
    'window-runtime-data': ('PVS_JOB', '    windows=((0xf76f80, 0x4000, 0x12660),))\n'),
    'window-mutable-slot': ('PVS_JOB', '    windows=((0xf76f80, 0x4000, 0x12590),))\n'),
    'reentry-window-runtime-data': ('PVS_REENTRY', '    windows=((0xf76f80, 0x4000, 0x12660),))\n'),
    'reentry-window-mutable-slot': ('PVS_REENTRY', '    windows=((0xf76f80, 0x4000, 0x12590),))\n'),
}
# Mutants of the two-entry wiring and return-address guards. Each entry is (file_key, old, new).
PVS_SOURCE_MUTANTS = {
    'extents-single': (
        'kernel_c',
        'const MotorstormPvsExtent motorstorm_pvs_extents[2] = {{0x04030u}, {0x043C0u}};\n'
        'const uint32_t motorstorm_pvs_extent_count = 2;',
        'const MotorstormPvsExtent motorstorm_pvs_extents[1] = {{0x04030u}};\n'
        'const uint32_t motorstorm_pvs_extent_count = 1;',
    ),
    'entry-wrapper-index': (
        'kernel_c',
        'void motorstorm_pvs_entry_000043C0(spu_context* ctx) { motorstorm_pvs_enter(ctx, 1u); }',
        'void motorstorm_pvs_entry_000043C0(spu_context* ctx) { motorstorm_pvs_enter(ctx, 0u); }',
    ),
    'entry-header-missing': (
        'kernel_h',
        'void motorstorm_pvs_entry_000043C0(spu_context* ctx);\n',
        '',
    ),
    'vu-start-single': (
        'kernel_c',
        '    case 0x043C0u: return vu_b_0043C0(ctx, s);\n',
        '',
    ),
    'vu-is-entry-single': (
        'kernel_c',
        '    return (a == 0x04030u) || (a == 0x043C0u);',
        '    return (a == 0x04030u);',
    ),
    'kentries-single': (
        'adapter',
        '    {0x43C0u, game_original_pvs_43c0, game_pvs_43c0_code_matches},\n',
        '',
    ),
    'vu-ret-unconditional-trampoline': (
        'kernel_c',
        '        if (ctx->host_depth == 0) g_spu_trampoline_fn = spu_indirect_branch;',
        '        g_spu_trampoline_fn = spu_indirect_branch;',
    ),
    'shadow-ret-unconditional-trampoline': (
        'adapter',
        '    if (state.exit_kind == MOTORSTORM_PVS_EXIT_RETURN && ctx->host_depth == 0)',
        '    if (state.exit_kind == MOTORSTORM_PVS_EXIT_RETURN)',
    ),
    'vu-leaf-run-no-ret-guard': (
        'kernel_c',
        'static vu_status vu_leaf_run(spu_context* ctx, MotorstormPvsState* s) {\n'
        '    const uint32_t a = ctx->pc & 0x3ffffu;\n'
        '    if ((g_spu_trampoline_fn == spu_indirect_branch || s->owned) && a == (s->ret & 0x3ffffu)) {\n'
        '        g_spu_trampoline_fn = 0;    /* the lifted drain returns to its caller */\n'
        '        return vu_left(s, MOTORSTORM_PVS_EXIT_DONE);\n'
        '    }\n',
        'static vu_status vu_leaf_run(spu_context* ctx, MotorstormPvsState* s) {\n'
        '    const uint32_t a = ctx->pc & 0x3ffffu;\n',
    ),
    'vu-leaf-run-owned-only': (
        'kernel_c',
        'static vu_status vu_leaf_run(spu_context* ctx, MotorstormPvsState* s) {\n'
        '    const uint32_t a = ctx->pc & 0x3ffffu;\n'
        '    if ((g_spu_trampoline_fn == spu_indirect_branch || s->owned) && a == (s->ret & 0x3ffffu)) {',
        'static vu_status vu_leaf_run(spu_context* ctx, MotorstormPvsState* s) {\n'
        '    const uint32_t a = ctx->pc & 0x3ffffu;\n'
        '    if (s->owned && a == (s->ret & 0x3ffffu)) {',
    ),
    'vu-out-owned-only': (
        'kernel_c',
        '    if ((target) == (ret) && (s->owned || !spu_lifted_lookup(ctx, (target) & 0x3ffffu))) { \\\n'
        '        ctx->pc = (target); return vu_left(s, MOTORSTORM_PVS_EXIT_DONE); \\\n'
        '    } \\',
        '    if (s->owned && (target) == (ret)) { ctx->pc = (target); return vu_left(s, MOTORSTORM_PVS_EXIT_DONE); } \\',
    ),
    'binding-single-entry': (
        'binding',
        '    if args.native_pvs:\n        selected.extend((PVS_JOB, PVS_REENTRY))',
        '    if args.native_pvs:\n        selected.append(PVS_JOB)',
    ),
}
WINDOW = re.compile(r'\(\s*(0x[0-9a-f]+)\s*,\s*(0x[0-9a-f]+)\s*,\s*(0x[0-9a-f]+)\s*\)')


def pvs_block(source, contract_name='PVS_JOB'):
    """The source text of one PVS contract declaration."""
    match = re.search(rf'\b{re.escape(contract_name)} = Contract\(.*?windows=\(.*?\n', source, re.S)
    assert match, f'{contract_name} contract not found'
    return match.group(0)


def mutant_source(source, name):
    """The binding script with the identity windows of one PVS contract replaced by one mutant."""
    contract_name, replacement = PVS_WINDOW_MUTANTS[name]
    block = pvs_block(source, contract_name)
    assert block.count(PVS_WINDOWS_LINE) == 1, f'the windows line of {contract_name} changed shape'
    assert source.count(block) == 1, f'the block of {contract_name} is not unique'
    return source.replace(block, block.replace(PVS_WINDOWS_LINE, replacement))


def audit_pvs_window(source, contract_name='PVS_JOB'):
    """Every identity window of one PVS contract lies inside the staged image and holds code or
    constant data only: no runtime word and no part of the mutable slot. Returns the parsed windows."""
    windows = tuple(tuple(int(value, 16) for value in group) for group in WINDOW.findall(pvs_block(source, contract_name)))
    assert windows, f'{contract_name} declares no identity window'
    for _, address, count in windows:
        span = f'0x{address:x} + 0x{count:x}'
        assert IMAGE_BASE <= address and address + count <= IMAGE_END, (
            f'{contract_name}: {span} leaves the staged image [0x{IMAGE_BASE:x}, 0x{IMAGE_END:x})')
        for what, data in RUNTIME_DATA:
            assert not address <= data < address + count, f'{contract_name}: {span} covers the {what} 0x{data:x}'
        assert address + count <= SLOT_BASE or address >= SLOT_END, (
            f'{contract_name}: {span} covers the mutable slot [0x{SLOT_BASE:x}, 0x{SLOT_END:x})')
    return windows


def audit_window():
    """The PVS contracts of the tree pass the audit, and each window mutant fails it."""
    source = BINDING.read_text(encoding='utf-8')
    parsed = {}
    for contract_name in PVS_CONTRACTS:
        windows = audit_pvs_window(source, contract_name)
        contract = getattr(binding, contract_name)
        assert windows == contract.windows, f'{contract_name}: parsed {windows} != contract {contract.windows}'
        parsed[contract_name] = windows
    assert parsed['PVS_REENTRY'] == parsed['PVS_JOB'], (
        f"PVS_REENTRY windows {parsed['PVS_REENTRY']} != PVS_JOB windows {parsed['PVS_JOB']}")
    for name in sorted(PVS_WINDOW_MUTANTS):
        contract_name, _ = PVS_WINDOW_MUTANTS[name]
        mutated = mutant_source(source, name)
        try:
            audit_pvs_window(mutated, contract_name)
        except AssertionError as error:
            print('PVS_WINDOW_MUTANT_REJECTED', name, str(error))
        else:
            raise AssertionError(f'mutant survived: {name}')
    return parsed['PVS_JOB']


def c_function_body(source, signature_pattern, name):
    """The brace-delimited body of one C/C++ function."""
    match = re.search(signature_pattern + r'\s*\{', source)
    assert match, f'{name} definition not found'
    depth, index = 1, match.end()
    while index < len(source) and depth:
        char = source[index]
        if char == '{':
            depth += 1
        elif char == '}':
            depth -= 1
        index += 1
    assert depth == 0, f'{name} body is not closed'
    return source[match.end():index - 1]


def c_macro_body(source, name):
    """The replacement body of one backslash-continued C macro."""
    match = re.search(rf'(?m)^#define\s+{re.escape(name)}\([^\n]*\)((?:[^\n]*\\\r?\n)*[^\n]*)', source)
    assert match, f'{name} macro not found'
    return re.sub(r'\\\r?\n', ' ', match.group(1))


def audit_pvs_sources(sources):
    """Audit the two-entry source pins and return-address guards across kernel, adapter, and binding."""
    kernel_c = sources['kernel_c']
    kernel_h = sources['kernel_h']
    adapter = sources['adapter']
    binding_source = sources['binding']

    # 1. Two extents in pvs_kernel.c.
    extents_match = re.search(
        r'const\s+MotorstormPvsExtent\s+motorstorm_pvs_extents\s*\[\s*(\d+)\s*\]\s*=\s*\{([^;]+)\}\s*;',
        kernel_c,
    )
    assert extents_match, 'motorstorm_pvs_extents definition not found'
    declared_len = int(extents_match.group(1))
    extents = tuple(int(value, 16) for value in re.findall(r'\{\s*(0x[0-9A-Fa-f]+)u\s*\}', extents_match.group(2)))
    count_match = re.search(r'const\s+uint32_t\s+motorstorm_pvs_extent_count\s*=\s*(\d+)\s*;', kernel_c)
    assert count_match, 'motorstorm_pvs_extent_count definition not found'
    extent_count = int(count_match.group(1))
    assert declared_len == len(EXPECTED_ENTRIES) and extents == EXPECTED_ENTRIES and extent_count == len(EXPECTED_ENTRIES), (
        f'motorstorm_pvs_extents mismatch: len={declared_len} '
        f'extents={[f"0x{a:05X}" for a in extents]} count={extent_count}')

    # 2. Entry wrappers in pvs_kernel.c and declarations in pvs_kernel.h.
    for index, address in enumerate(EXPECTED_ENTRIES):
        symbol = f'motorstorm_pvs_entry_{address:08X}'
        wrapper_re = rf'void\s+{symbol}\s*\(\s*spu_context\*\s*ctx\s*\)\s*\{{\s*motorstorm_pvs_enter\s*\(\s*ctx\s*,\s*{index}u\s*\)\s*;\s*\}}'
        assert re.search(wrapper_re, kernel_c), f'{symbol} wrapper missing or wrong index {index}'
        decl_re = rf'void\s+{symbol}\s*\(\s*spu_context\*\s*ctx\s*\)\s*;'
        assert re.search(decl_re, kernel_h), f'{symbol} declaration missing in pvs_kernel.h'

    # 3. Two vu_start cases in pvs_kernel.c.
    vu_start_body = c_function_body(kernel_c, r'static\s+vu_status\s+vu_start\s*\([^)]*\)', 'vu_start')
    start_cases = tuple(
        (int(addr, 16), callee)
        for addr, callee in re.findall(r'case\s+(0x[0-9A-Fa-f]+)u\s*:\s*return\s+(vu_b_[0-9A-Fa-f]+)\s*\(\s*ctx\s*,\s*s\s*\)\s*;', vu_start_body)
    )
    expected_cases = tuple((addr, f'vu_b_{addr:06X}') for addr in EXPECTED_ENTRIES)
    assert start_cases == expected_cases, (
        f'vu_start cases {[(f"0x{a:05X}", fn) for a, fn in start_cases]} '
        f'!= expected {[(f"0x{a:05X}", fn) for a, fn in expected_cases]}')

    # 4. vu_is_entry covers both entries in pvs_kernel.c.
    vu_is_entry_body = c_function_body(kernel_c, r'static\s+inline\s+int\s+vu_is_entry\s*\([^)]*\)', 'vu_is_entry')
    entry_checks = tuple(int(addr, 16) for addr in re.findall(r'a\s*==\s*(0x[0-9A-Fa-f]+)u', vu_is_entry_body))
    assert entry_checks == EXPECTED_ENTRIES, (
        f'vu_is_entry checks {[f"0x{a:05X}" for a in entry_checks]} '
        f'!= expected {[f"0x{a:05X}" for a in EXPECTED_ENTRIES]}')

    # 5. Two kEntries rows in pvs_kernel_adapter.cpp matching the contracts.
    kentries_match = re.search(r'const\s+Entry\s+kEntries\s*\[\s*\]\s*=\s*\{(.*?)\}\s*;', adapter, re.S)
    assert kentries_match, 'kEntries table not found'
    kentries = tuple(
        (int(addr, 16), original, matcher)
        for addr, original, matcher in re.findall(r'\{\s*(0x[0-9A-Fa-f]+)u\s*,\s*(\w+)\s*,\s*(\w+)\s*\}', kentries_match.group(1))
    )
    expected_kentries = (
        (0x04030, binding.PVS_JOB.original, binding.PVS_JOB.matcher),
        (0x043C0, binding.PVS_REENTRY.original, binding.PVS_REENTRY.matcher),
    )
    assert kentries == expected_kentries, (
        f'kEntries rows {[(f"0x{a:05X}", o, m) for a, o, m in kentries]} '
        f'!= expected {[(f"0x{a:05X}", o, m) for a, o, m in expected_kentries]}')

    # 6. vu_ret sets spu_indirect_branch only when host_depth == 0.
    vu_ret_body = c_function_body(kernel_c, r'static\s+inline\s+vu_status\s+vu_ret\s*\([^)]*\)', 'vu_ret')
    assert re.search(
        r'if\s*\(\s*ctx->host_depth\s*==\s*0\s*\)\s*g_spu_trampoline_fn\s*=\s*spu_indirect_branch\s*;',
        vu_ret_body,
    ), 'vu_ret must guard g_spu_trampoline_fn = spu_indirect_branch on ctx->host_depth == 0'

    # 7. shadow() re-arms spu_indirect_branch only when host_depth == 0.
    shadow_body = c_function_body(adapter, r'bool\s+shadow\s*\([^)]*\)', 'shadow')
    assert re.search(
        r'if\s*\(\s*state\.exit_kind\s*==\s*MOTORSTORM_PVS_EXIT_RETURN\s*&&\s*ctx->host_depth\s*==\s*0\s*\)\s*'
        r'g_spu_trampoline_fn\s*=\s*spu_indirect_branch\s*;',
        shadow_body,
    ), 'shadow must guard g_spu_trampoline_fn = spu_indirect_branch on ctx->host_depth == 0'

    # 8. vu_leaf_run guards return address with DONE for both policies before calling fn(ctx).
    vu_leaf_run_body = c_function_body(kernel_c, r'static\s+vu_status\s+vu_leaf_run\s*\([^)]*\)', 'vu_leaf_run')
    call_pos = vu_leaf_run_body.find('fn(ctx);')
    assert call_pos != -1, 'vu_leaf_run missing fn(ctx); call'
    leaf_prefix = vu_leaf_run_body[:call_pos]
    leaf_guard = re.search(
        r'if\s*\(([^\n]*a\s*==\s*\(\s*s->ret\s*&\s*0x3ffffu\s*\))\)\s*\{\s*'
        r'g_spu_trampoline_fn\s*=\s*0\s*;[^}]*return\s+vu_left\s*\(\s*s\s*,\s*MOTORSTORM_PVS_EXIT_DONE\s*\)\s*;\s*\}',
        leaf_prefix,
        re.S,
    )

    assert leaf_guard, 'vu_leaf_run missing return-address DONE guard before fn(ctx)'
    assert 'g_spu_trampoline_fn == spu_indirect_branch' in leaf_guard.group(1), (
        'vu_leaf_run return-address guard must cover g_spu_trampoline_fn == spu_indirect_branch for both policies')

    # 9. VU_OUT guards return address with DONE for both policies before vu_leaf_run / vu_out.
    vu_out_body = c_macro_body(kernel_c, 'VU_OUT')
    dispatch_pos = vu_out_body.find('vu_leaf_run')
    assert dispatch_pos != -1, 'VU_OUT missing vu_leaf_run dispatch'
    vu_out_prefix = vu_out_body[:dispatch_pos]
    assert re.search(
        r'if\s*\(\s*\(target\)\s*==\s*\(ret\)\s*&&\s*\(\s*s->owned\s*\|\|\s*'
        r'!spu_lifted_lookup\s*\(\s*ctx\s*,\s*\(target\)\s*&\s*0x3ffffu\s*\)\s*\)\s*\)\s*\{\s*'
        r'ctx->pc\s*=\s*\(target\)\s*;\s*return\s+vu_left\s*\(\s*s\s*,\s*MOTORSTORM_PVS_EXIT_DONE\s*\)\s*;\s*\}',
        vu_out_prefix,
    ), 'VU_OUT must exit DONE on target == ret when s->owned or spu_lifted_lookup is null'

    # 10. --native-pvs selects both PVS_JOB and PVS_REENTRY in scripts/native_game_binding.py.
    assert re.search(
        r'if\s+args\.native_pvs:\s*\n\s*selected\.extend\(\(\s*PVS_JOB\s*,\s*PVS_REENTRY\s*\)\)',
        binding_source,
    ), '--native-pvs must select both PVS_JOB and PVS_REENTRY'


def mutant_sources(sources, name):
    """Apply one source pin mutant and assert the target snippet existed uniquely."""
    key, old, new = PVS_SOURCE_MUTANTS[name]
    text = sources[key]
    assert text.count(old) == 1, f'mutant anchor for {name} not unique in {key} (count={text.count(old)})'
    mutated = dict(sources)
    mutated[key] = text.replace(old, new, 1)
    return mutated


def audit_sources():
    """The tree sources pass every pin and guard audit, and each source mutant is rejected."""
    sources = {
        'kernel_c': KERNEL_C.read_text(encoding='utf-8'),
        'kernel_h': KERNEL_H.read_text(encoding='utf-8'),
        'adapter': ADAPTER.read_text(encoding='utf-8'),
        'binding': BINDING.read_text(encoding='utf-8'),
    }
    audit_pvs_sources(sources)
    for name in sorted(PVS_SOURCE_MUTANTS):
        mutated = mutant_sources(sources, name)
        try:
            audit_pvs_sources(mutated)
        except AssertionError as error:
            print('PVS_SOURCE_MUTANT_REJECTED', name, str(error))
        else:
            raise AssertionError(f'mutant survived: {name}')


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--jobs', type=int, default=100000, help='number of complete jobs (default: all)')
    parser.add_argument('--chunk', type=int, default=25, help='jobs per engine process')
    parser.add_argument('--parallel', type=int, default=3)
    parser.add_argument('--build', action='store_true', help='compile the engine before the check')
    parser.add_argument('--self-test', action='store_true', help='audit the identity windows, source pins, and guards and stop')
    args = parser.parse_args(argv)
    windows = audit_window()
    print('PVS_WINDOW_CHECK', 'PASS',
          ' '.join(f'0x{address:x}+0x{count:x}' for _, address, count in windows))
    audit_sources()
    print('PVS_SOURCE_PIN_CHECK', 'PASS',
          ' '.join(f'0x{address:05X}' for address in EXPECTED_ENTRIES))
    if args.self_test:
        print('PVS_KERNEL_BINDING_CHECK', 'PASS')
        return 0

    import k5_build  # noqa: E402
    k5_build.generate()
    engines = ROOT / 'temp/pvskernel/build'
    names = ('check', 'check-restart')
    if args.build or not all((engines / name / (name + '.exe')).exists() for name in names):
        args.engines, args.force = ','.join(names), ''
        k5_build.build(args)
    ok = k5_build.binding_check(args)
    print('PVS_KERNEL_BINDING_CHECK', 'PASS' if ok else 'FAIL')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
