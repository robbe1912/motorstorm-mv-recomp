#!/usr/bin/env python3
"""Checks the native vehicle avoidance force adapter (DRIVER::GetVehicleToAINodeAvoidanceForce).

1. Wiring: the binding contract, the CMake option, the build flag, the launcher
   flag, the identity key, the environment record and the workflow steps.
2. Identity: the pinned body identity is the identity of the lifted body. With a
   lifted tree, scripts/native_game_binding.py accepts the unit for the contract
   and refuses a changed pin.
3. The fixture: parity with the reference, each guard, the fallback, mode 0, mode 1
   and the shadow report, with PPU_FM4=1 and PPU_FM4=0. With a lifted tree, the
   reference is the lifted body of the tree. Without one, it is the authored model
   of the fixture.
4. Mutants: the adapter and the wiring must reject each one.

Static check. No game runs.
"""
import argparse
import ast
import hashlib
import importlib.util
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ADAPTER = ROOT / 'src/motorstorm/vehicle_avoidance_force.cpp'
FIXTURE = ROOT / 'scripts/fixtures/vehicle_avoidance_force_fixture.cpp'
FIXTURE_DIR = ROOT / 'scripts/fixtures'
LIFTER = ROOT / 'vendor/ps3recomp/tools/ppu_lifter.py'
BINDING = ROOT / 'scripts/native_game_binding.py'
CMAKE = ROOT / 'src/motorstorm/native_world.cmake'
PROJECT = ROOT / 'scripts/project.py'
RUN = ROOT / 'scripts/run.py'
WORKFLOW = ROOT / '.github/workflows/source-audit.yml'
OPERATIONS = ROOT / 'docs/OPERATIONS.md'

SYMBOL = 'func_000741D0'
ORIGINAL = 'game_original_vehicle_avoidance_force'
NATIVE = 'motorstorm_vehicle_avoidance_force'
BODY_SHA256 = 'ac69c69d52fad05d07beecb2123a6b420844dab0afb14aa06b21de06e698190e'
VARIABLE = 'MS_NATIVE_VEHICLE_AVOIDANCE'
IDENTITY = 'native_vehicle_avoidance'
CONTRACT = 'VEHICLE_AVOIDANCE_FORCE'
UNIT = 'ppu_recomp.cpp_000.cpp'
# The lifted callees of the body. They stay lifted in the game build.
CALLEES = ('func_001098A8', 'func_00108914', 'func_001088CC', 'func_00108B08', 'func_000737F4')
REFUSED = 'Reference body identity changed; verify it before binding'
REPORT = '[native-vehicle-avoidance] completed='

CONTRACT_TEXT = (
    "VEHICLE_AVOIDANCE_FORCE = Contract(PRODUCTION.elf_sha256,\n"
    f"    '{BODY_SHA256}',\n"
    "    'func_000741D0', 'game_original_vehicle_avoidance_force',\n"
    "    'motorstorm_vehicle_avoidance_force')"
)

# (label, path, needle). Each needle must occur in the file. The chain needle
# must occur twice: once per early-return chain of the CMake file.
WIRING_PINS = (
    ('contract', BINDING, CONTRACT_TEXT),
    ('known contracts', BINDING, 'FRAME_TIME, VEHICLE_AVOIDANCE_FORCE, MENU_VIDEO,'),
    ('binding flag', BINDING, "parser.add_argument('--native-vehicle-avoidance', action='store_true',"),
    ('binding selection', BINDING, 'if args.native_vehicle_avoidance:\n        selected.append(VEHICLE_AVOIDANCE_FORCE)'),
    ('cmake option', CMAKE, 'option(PORT_NATIVE_VEHICLE_AVOIDANCE'),
    ('cmake chains', CMAKE, 'if(NOT PORT_NATIVE_VEHICLE_AVOIDANCE AND NOT PORT_NATIVE_WORLD_TRANSFORMS'),
    ('cmake binding flag', CMAKE, 'list(APPEND binding_options --native-vehicle-avoidance)'),
    ('cmake source', CMAKE, '"${MOTORSTORM_NATIVE_SOURCE_DIR}/vehicle_avoidance_force.cpp"'),
    ('project flag', PROJECT, "b.add_argument('--native-vehicle-avoidance',action='store_true',"),
    ('project gate', PROJECT, "vehicle_avoidance = args.native_vehicle_avoidance and "
                              "hashlib.sha256(c['elf'].read_bytes()).hexdigest() == PRODUCTION.elf_sha256"),
    ('project define', PROJECT, "f'-DPORT_NATIVE_VEHICLE_AVOIDANCE={\"ON\" if vehicle_avoidance else \"OFF\"}',"),
    ('project identity', PROJECT, f"identity['{IDENTITY}']=vehicle_avoidance"),
    ('project record', PROJECT, 'or args.depth_observer or vehicle_avoidance or args.capture_jobs or memory_copy or frame_time:'),
    ('run flag', RUN, "ap.add_argument('--native-vehicle-avoidance',choices=('0','1','shadow'),default='0',"),
    ('run guard', RUN, f"(args.{IDENTITY},'{IDENTITY}','Vehicle avoidance'),"),
    ('run identity', RUN, "if not identity.get(flag) or identity.get('sha256') != admitted['exe_sha256']:"),
    ('run environment', RUN, "env['MS_NATIVE_VEHICLE_AVOIDANCE']=args.native_vehicle_avoidance"),
    ('run record', RUN, "record['environment']['MS_NATIVE_VEHICLE_AVOIDANCE'] = env['MS_NATIVE_VEHICLE_AVOIDANCE']"),
    ('workflow audit', WORKFLOW, 'run: python scripts/check_vehicle_avoidance_force.py'),
    ('operations doc', OPERATIONS, '--native-vehicle-avoidance {0,1,shadow}'),
)
TWICE = {'cmake chains', 'workflow audit'}

# (name, old, new, fast memory builds, modes). `old` must occur once.
MUTANTS = (
    ('max-operand-order',
     'select(minmax(sum, high, 1), high, mask)', 'select(minmax(high, sum, 1), high, mask)', (1,), ('1',)),
    ('min-operand-order',
     'select(minmax(sum, low, 0), low, mask)', 'select(minmax(low, sum, 0), low, mask)', (1,), ('1',)),
    ('max-tie-takes-previous',
     'max ? _mm_andnot_ps(x_neg, _mm_castsi128_ps(_mm_set1_epi32(-1))) : x_neg', 'max ? x_neg : x_neg',
     (1,), ('1',)),
    ('min-tie-takes-new',
     'max ? _mm_andnot_ps(x_neg, _mm_castsi128_ps(_mm_set1_epi32(-1))) : x_neg',
     'max ? _mm_andnot_ps(x_neg, _mm_castsi128_ps(_mm_set1_epi32(-1))) : '
     '_mm_andnot_ps(x_neg, _mm_castsi128_ps(_mm_set1_epi32(-1)))', (1,), ('1',)),
    ('nan-keeps-other-operand',
     'return _mm_or_ps(_mm_andnot_ps(xn, r), _mm_and_ps(xn, _mm_or_ps(x, quiet)));', '(void)xn; return r;', (1,), ('1',)),
    ('nan-loses-quiet-bit',
     'r = _mm_or_ps(_mm_andnot_ps(yn, r), _mm_and_ps(yn, _mm_or_ps(y, quiet)));',
     'r = _mm_or_ps(_mm_andnot_ps(yn, r), _mm_and_ps(yn, y));', (1,), ('1',)),
    ('madd-fused',
     'return _mm_add_ps(_mm_mul_ps(a, c), b);',
     '{ const __m128d lo = _mm_cvtps_pd(a), hi = _mm_cvtps_pd(_mm_shuffle_ps(a, a, _MM_SHUFFLE(3, 2, 3, 2)));'
     ' const __m128d cl = _mm_cvtps_pd(c), ch = _mm_cvtps_pd(_mm_shuffle_ps(c, c, _MM_SHUFFLE(3, 2, 3, 2)));'
     ' const __m128d bl = _mm_cvtps_pd(b), bh = _mm_cvtps_pd(_mm_shuffle_ps(b, b, _MM_SHUFFLE(3, 2, 3, 2)));'
     ' return _mm_movelh_ps(_mm_cvtpd_ps(_mm_add_pd(_mm_mul_pd(lo, cl), bl)),'
     ' _mm_cvtpd_ps(_mm_add_pd(_mm_mul_pd(hi, ch), bh))); }',
     (1,), ('1',)),
    ('drop-enabled-test',
     'if (rd8(node + 0x154) == 0) return Step::next;', 'if (false && rd8(node + 0x154) == 0) return Step::next;',
     (1,), ('1',)),
    ('drop-type-test',
     'if (static_cast<std::int32_t>(static_cast<std::uint32_t>(ctx->gpr[3])) != 2) return Step::next;',
     'if (false && static_cast<std::int32_t>(static_cast<std::uint32_t>(ctx->gpr[3])) != 2) return Step::next;',
     (1,), ('1',)),
    ('drop-height-test',
     'if (!(lfs(sp + 0xD0) > limit)) return Step::next;', 'if (false && !(lfs(sp + 0xD0) > limit)) return Step::next;',
     (1,), ('1',)),
    ('nan-max-x-rejects',
     'if (lfs(sp + 0x160) < high_limit) return Step::next;',
     'if (!(lfs(sp + 0x160) >= high_limit)) return Step::next;', (1,), ('1',)),
    ('nan-min-x-rejects',
     'if (lfs(sp + 0x140) > low_limit) return Step::next;',
     'if (!(lfs(sp + 0x140) <= low_limit)) return Step::next;', (1,), ('1',)),
    ('center-equal-is-high',
     'if (center > limit) force_pointer = rd32(toc - 0x70E8);', 'if (center >= limit) force_pointer = rd32(toc - 0x70E8);',
     (1,), ('1',)),
    ('stale-bound-ignored',
     'V high = load(sp + 0x1B0);', 'V high = _mm_setzero_ps();', (1,), ('1',)),
    # The shifted bound keeps the constant used, so that the mutant compiles under -Werror.
    ('class-list-overflow-ignored',
     'entries > kMaxClassList', 'entries > (kMaxClassList << 26)', (1,), ('1',)),
    ('drop-fpr1-return',
     'ctx->fpr[1] = lfs(sp + 0x330);', '(void)lfs(sp + 0x330);', (1,), ('1',)),
    ('fatal-entry-native',
     'if (manager == 0) return false;', 'if (false && manager == 0) return false;', (1,), ('1',)),
    ('fatal-loop-line',
     'wr32(sp + 0x78, 0x2Du);', 'wr32(sp + 0x78, 0x2Cu);', (1,), ('1',)),
    ('drop-fallback',
     '        s.fallbacks.fetch_add(1, std::memory_order_relaxed);\n'
     '        restore(entry, ctx);\n'
     '        game_original_vehicle_avoidance_force(ctx);\n',
     '        return;\n', (1,), ('1',)),
    ('invalid-value-is-native',
     'if (present && value == "1") {', 'if (present && value != "0") {',
     (1,), ('2',)),
    ('drop-power-of-two-report',
     'if ((completed & (completed - 1)) == 0) {', 'if (false && (completed & (completed - 1)) == 0) {',
     (1,), ('shadow',)),
    ('drop-exit-report',
     'std::atexit(report_at_exit);', '', (1,), ('shadow',)),
    ('drop-page-kind-guard',
     'if (ppu_fm_kind[page]) return false;', 'if (false && ppu_fm_kind[page]) return false;', (1,), ('1',)),
    ('drop-alias-window-guard',
     'if (ea < 0x50000000u && end > 0x45000000u) return false;',
     'if (false && ea < 0x50000000u && end > 0x45000000u) return false;', (1,), ('1',)),
    ('drop-frame-overlap-guard',
     'return !overlaps(ea, n, sp, kFrameBytes) && plain(ea, n, false);',
     'return !(false && overlaps(ea, n, sp, kFrameBytes)) && plain(ea, n, false);', (1,), ('1',)),
    ('drop-coherency-guard',
     'if (store && g_spu_coh_armed) {', 'if (false && store && g_spu_coh_armed) {', (0,), ('1',)),
)


def binding_module(text=None):
    if text is None:
        spec = importlib.util.spec_from_file_location('native_game_binding', BINDING)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    module = type(sys)('native_game_binding_mutant')
    module.__file__ = str(BINDING)
    exec(compile(text, str(BINDING), 'exec'), module.__dict__)
    return module


def audit_binding(text):
    module = binding_module(text)
    contract = getattr(module, CONTRACT, None)
    assert contract is not None, f'{BINDING.name} does not define {CONTRACT}'
    assert contract.elf_sha256 == module.PRODUCTION.elf_sha256, 'the contract must use the production ELF identity'
    assert contract.body_sha256 == BODY_SHA256, 'the contract pins another body identity'
    assert (contract.symbol, contract.original, contract.native) == (SYMBOL, ORIGINAL, NATIVE), 'the contract names other symbols'
    assert (contract.context, contract.directory) == ('ppu_context', 'ppu'), 'the contract must bind a PPU unit'
    assert not contract.matcher and not contract.windows and not contract.byte_observer, 'the contract needs no windows'
    return contract


def audit_wiring(texts):
    for label, path, needle in WIRING_PINS:
        count = texts[path].count(needle)
        assert count >= 1, f'{path.name}: missing "{label}"'
        assert label not in TWICE or count >= 2, f'{path.name}: "{label}" must occur twice'


RUN_FLAG = "ap.add_argument('--native-vehicle-avoidance',choices=('0','1','shadow'),default='0',"


def wiring_mutants():
    out = [(label, path, needle, '') for label, path, needle in WIRING_PINS]
    return out + [
        ('contract other lift', BINDING, CONTRACT_TEXT, CONTRACT_TEXT.replace(BODY_SHA256, '0' * 64)),
        ('contract other symbol', BINDING, CONTRACT_TEXT, CONTRACT_TEXT.replace(SYMBOL, 'func_000741D4')),
        ('contract other entry', BINDING, CONTRACT_TEXT, CONTRACT_TEXT.replace(NATIVE, 'motorstorm_other')),
        ('one cmake chain', CMAKE, 'if(NOT PORT_NATIVE_VEHICLE_AVOIDANCE AND NOT PORT_NATIVE_WORLD_TRANSFORMS',
         'if(NOT PORT_NATIVE_WORLD_TRANSFORMS'),
        ('run flag without shadow', RUN, RUN_FLAG, RUN_FLAG.replace("('0','1','shadow')", "('0','1')")),
        ('run flag default on', RUN, RUN_FLAG, RUN_FLAG.replace("default='0'", "default='1'")),
    ]


def fails(action):
    try:
        action()
    except (AssertionError, ValueError):
        return True
    return False


def rejects(mutants, texts):
    """Each mutant must fail the wiring pins or the contract audit."""
    accepted = []
    for name, path, old, new in mutants:
        assert texts[path].count(old) >= 1, f'mutant {name}: its text is not in {path.name}'
        changed = dict(texts)
        changed[path] = texts[path].replace(old, new)
        if not fails(lambda: audit_wiring(changed)) and not fails(lambda: audit_binding(changed[BINDING])):
            accepted.append(name)
    assert not accepted, f'accepted mutants: {", ".join(accepted)}'


def vendor_helpers():
    """The float, vector and rotate helpers that the lifter writes into each lifted unit."""
    module = ast.parse(LIFTER.read_text(encoding='utf-8'))
    preamble = next(ast.literal_eval(node.value) for node in module.body if isinstance(node, ast.Assign)
                    and any(isinstance(target, ast.Name) and target.id == 'SOURCE_PREAMBLE' for target in node.targets))
    arithmetic = preamble[preamble.index('/* PPC FP NaN semantics'):preamble.index('/* The guest timebase')].rstrip('\n')
    rotates = []
    for node in ast.walk(module):
        if isinstance(node, ast.FunctionDef) and node.name == '_preamble_lines':
            rotates.extend(call.args[0].value for call in ast.walk(node)
                           if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
                           and call.func.attr == 'append' and call.args and isinstance(call.args[0], ast.Constant)
                           and isinstance(call.args[0].value, str))
    assert any('ppc_rlwinm' in line for line in rotates), 'the lifter holds no rotate helpers'
    return arithmetic, rotates

def audit_tree(tree, binding, contract, arithmetic, rotates):
    """One unit of the tree defines the body with the pinned identity. The binding renames the body and appends the wrapper. A changed pin is refused. The unit holds the helpers of the lifter."""
    unit = tree / UNIT
    assert unit.is_file(), f'{tree}: no {UNIT}'
    source = unit.read_bytes()
    for symbol in (SYMBOL, *CALLEES):
        binding.definition(source, symbol)
    changed = binding.transform(source, contract)
    assert changed.count(f'void {ORIGINAL}(ppu_context* ctx) {{'.encode()) == 1, 'the binding must rename one body'
    assert changed.count(f'void {SYMBOL}(ppu_context* ctx) {{ {NATIVE}(ctx); }}'.encode()) == 1, 'the binding must append the wrapper'
    assert fails(lambda: binding.transform(source, replace(contract, body_sha256='0' * 64))), 'the binding must refuse a changed pin'
    text = source.replace(b'\r\n', b'\n')
    assert arithmetic.encode() in text, f'{unit.name} does not hold the float and vector helpers of the lifter'
    assert '\n'.join(rotates).encode() in text, f'{unit.name} does not hold the rotate helpers of the lifter'


def lifted_sources(tree, binding, contract):
    """The lifted target as lifted_target and the lifted callees as lifted_<name>."""
    source = (tree / UNIT).read_bytes()
    parts = ['/* Lifted bodies of the tree. The check writes this file into its temporary directory. */\n']
    for symbol, name in ((contract.symbol, 'lifted_target'), *((callee, 'lifted_' + callee) for callee in CALLEES)):
        match, end = binding.definition(source, symbol)
        body = source[match.start():end].replace(b'\r\n', b'\n').decode('latin-1')
        head = f'void {symbol}(ppu_context* ctx) {{'
        assert body.startswith(head), f'{symbol}: unexpected body start'
        parts.append(body.replace(head, f'void {name}(ppu_context* ctx) {{', 1))
    return '\n\n'.join(parts) + '\n'


def pick_compiler():
    """MV_CLANG, then CXX, then clang-cl (c++) of the PATH."""
    compiler = os.environ.get('MV_CLANG') or os.environ.get('CXX') or shutil.which('clang-cl' if os.name == 'nt' else 'c++')
    if not compiler:
        raise AssertionError('Set MV_CLANG or CXX to the native compiler')
    return compiler


def is_msvc_style(compiler):
    return Path(compiler).name.lower() in {'cl', 'cl.exe', 'clang-cl', 'clang-cl.exe'}


def is_clang(compiler):
    return 'clang' in Path(compiler).name.lower()


# The adapter and the lifted bodies pun between float, integer and vector
# views of one object. The game build compiles them without strict aliasing and
# without float contraction.
def code_model(compiler, msvc):
    if msvc:
        return ['/clang:-fno-strict-aliasing', '/clang:-ffp-contract=off'] if is_clang(compiler) else []
    return ['-fno-strict-aliasing', '-ffp-contract=off']


def compile_fixture(compiler, work, name, fm4, lifted, sanitize, adapter):
    msvc = is_msvc_style(compiler)
    exe = work / (name + ('.exe' if os.name == 'nt' else ''))
    if msvc:
        command = [compiler, '/nologo', '/std:c++20', '/O2', '/W4', '/WX', '/EHsc', '/D_CRT_SECURE_NO_WARNINGS',
                   f'/Fo{work}{os.sep}', f'/Fe:{exe}']
    else:
        command = [compiler, '-std=c++20', '-O2', '-Wall', '-Wextra', '-Werror', '-o', str(exe)]
        if sanitize:
            command += ['-fsanitize=address,undefined', '-fno-omit-frame-pointer']
    command += code_model(compiler, msvc)
    defines = ['MOTORSTORM_VEHICLE_AVOIDANCE_FIXTURE=1', f'PPU_FM4={fm4}']
    if lifted:
        defines.append('MOTORSTORM_VEHICLE_AVOIDANCE_LIFTED=1')
    for define in defines:
        command += [f'/D{define}'] if msvc else [f'-D{define}']
    for directory in (FIXTURE_DIR, work):
        command += [f'/I{directory}'] if msvc else ['-I', str(directory)]
    command += [str(adapter), str(FIXTURE)]
    done = subprocess.run(command, cwd=str(work), capture_output=True, text=True)
    assert done.returncode == 0, f'compile of {name} failed\n{" ".join(command)}\n{done.stdout[-3000:]}{done.stderr[-3000:]}'
    return exe


def run_fixture(exe, mode):
    """Runs the fixture with the launcher environment of one mode. Returns (exit code, stdout, stderr)."""
    environment = {key: value for key, value in os.environ.items() if key != VARIABLE}
    environment[VARIABLE] = mode
    done = subprocess.run([str(exe), mode], env=environment, capture_output=True, text=True, timeout=900, errors='replace')
    return done.returncode, done.stdout, done.stderr


REPORT_LINE = re.compile(r'(\d+) compared=(\d+) fallbacks=(\d+) mismatches=(\d+)')


def reports(stderr):
    out = []
    for line in stderr.splitlines():
        if not line.startswith(REPORT):
            continue
        found = REPORT_LINE.fullmatch(line[len(REPORT):])
        assert found, f'a report line is not complete: {line!r}'
        out.append(dict(zip(('completed', 'compared', 'fallbacks', 'mismatches'), map(int, found.groups()))))
    return out


def audit_run(mode, code, out, err):
    """The fixture passed in this mode and the adapter reported what the mode demands."""
    assert code == 0, f'mode {mode}: exit code {code}\n{out[-2000:]}\n{err[-2000:]}'
    ok = re.search(r'^OK mode=(\S+) lifted=(\d) PPU_FM4=(\d) tests=(\d+) fallbacks=(\d+)$', out, re.M)
    assert ok and ok.group(1) == mode, f'mode {mode}: no OK line\n{out[-2000:]}\n{err[-2000:]}'
    tests, fallbacks = int(ok.group(4)), int(ok.group(5))
    lines = reports(err)
    assert 'mismatch=' not in err, f'mode {mode}: a shadow comparison failed\n{err[-2000:]}'
    if mode in ('0', '2'):
        assert not lines, f'mode {mode}: the adapter reported in reference mode: {lines[-2:]}'
        messages = err.count('is not 0, 1 or shadow')
        assert messages == (1 if mode == '2' else 0), f'mode {mode}: {messages} messages for an invalid value'
        return
    assert lines and lines[-1]['completed'] == tests, f'mode {mode}: the exit report must count {tests} calls: {lines[-2:]}'
    final = lines[-1]
    assert final['fallbacks'] == fallbacks, f'mode {mode}: {fallbacks} fallbacks expected, the report counts {final}'
    assert final['compared'] == (0 if mode == '1' else tests - fallbacks), f'mode {mode}: unexpected report {final}'
    powers = [1 << k for k in range(tests.bit_length()) if (1 << k) <= tests]
    assert [line['completed'] for line in lines[:-1]] == powers, f'mode {mode}: reports must come at each power of two'


def check_adapter_mutants(compiler, work, sanitize, adapter_text):
    """Each mutant of the adapter must fail its run."""
    accepted = []
    for name, old, new, builds, modes in MUTANTS:
        assert adapter_text.count(old) == 1, f'mutant {name}: its text occurs {adapter_text.count(old)} times'
        mutant = work / f'mutant_{name.replace("-", "_")}.cpp'
        mutant.write_text(adapter_text.replace(old, new), encoding='utf-8')
        refused = False
        for fm4 in builds:
            exe = compile_fixture(compiler, work, f'mutant_{name}_fm4_{fm4}', fm4, False, sanitize, mutant)
            for mode in modes:
                if fails(lambda: audit_run(mode, *run_fixture(exe, mode))):
                    refused = True
        if not refused:
            accepted.append(name)
    assert not accepted, f'accepted adapter mutants: {", ".join(accepted)}'


def real_header_compile(compiler, tree, work, fm4):
    """The adapter alone against the lifted header of the tree, as the game build compiles it."""
    msvc = is_msvc_style(compiler)
    obj = work / (f'adapter_real_header_fm4_{fm4}' + ('.obj' if msvc else '.o'))
    if msvc:
        command = [compiler, '/nologo', '/std:c++20', '/O2', '/EHsc', '/W4', '/WX', '/c', f'/Fo{obj}', f'/DPPU_FM4={fm4}']
    else:
        command = [compiler, '-std=c++20', '-O2', '-Wall', '-Wextra', '-Werror', '-c', '-o', str(obj), f'-DPPU_FM4={fm4}']
    command += code_model(compiler, msvc)
    command += [f'/I{tree}', f'/imsvc{ROOT / "vendor/ps3recomp/include"}'] if msvc else [
        '-I', str(tree), '-isystem', str(ROOT / 'vendor/ps3recomp/include')]
    done = subprocess.run([*command, str(ADAPTER)], cwd=str(work), capture_output=True, text=True)
    assert done.returncode == 0, f'compile against {tree} failed\n{" ".join(command)}\n{done.stdout[-3000:]}{done.stderr[-3000:]}'


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--tree', type=Path, action='append',
                        help='lifted tree, the directory that holds ppu_recomp.h; repeat it for more trees')
    parser.add_argument('--sanitize', action='store_true',
                        help='build the fixture with the address and undefined behavior sanitizers')
    args = parser.parse_args()
    trees = args.tree or sorted(path.parent for path in (ROOT / 'build/generated').glob('*/ppu/ppu_recomp.h'))
    failed = []

    def step(name, action):
        try:
            action()
        except AssertionError as error:
            failed.append(name)
            print(f'FAIL {name}: {error}')
        else:
            print(f'PASS {name}')

    texts = {path: path.read_text(encoding='utf-8') for path in (BINDING, CMAKE, PROJECT, RUN, WORKFLOW, OPERATIONS)}
    step('wiring', lambda: audit_wiring(texts))
    step('contract', lambda: audit_binding(texts[BINDING]))
    step('wiring mutants', lambda: rejects(wiring_mutants(), texts))
    binding = binding_module()
    contract = audit_binding(texts[BINDING])
    helpers = {}
    step('vendor helpers', lambda: helpers.update(zip(('arithmetic', 'rotates'), vendor_helpers())))
    for tree in trees:
        step(f'tree {tree.parent.name}', lambda tree=tree: helpers and audit_tree(
            tree, binding, contract, helpers['arithmetic'], helpers['rotates']))

    compiler = pick_compiler()
    with tempfile.TemporaryDirectory(prefix='vehicle-avoidance-') as directory:
        work = Path(directory)
        if helpers:
            (work / 'vendor_helpers.inc').write_text(
                '/* Extracted from vendor/ps3recomp/tools/ppu_lifter.py by the check. */\n' + helpers['arithmetic']
                + '\n/* Rotate helpers. */\n' + '\n'.join(helpers['rotates']) + '\n', encoding='utf-8')
        lifted = bool(trees)
        if lifted:
            (work / 'lifted_bodies.inc').write_bytes(lifted_sources(trees[0], binding, contract).encode('latin-1'))
        for fm4 in (1, 0):
            for use_lifted in ((False, True) if lifted else (False,)):
                name = f'fixture PPU_FM4={fm4} lifted={int(use_lifted)}'
                built = {}

                def build(use_lifted=use_lifted, fm4=fm4, name=name, built=built):
                    assert helpers, 'no vendor helpers'
                    built['exe'] = compile_fixture(compiler, work, name.replace(' ', '_').replace('=', ''), fm4, use_lifted,
                                                   args.sanitize, ADAPTER)

                step(f'compile {name}', build)
                for mode in ('0', '1', '2', 'shadow'):

                    def run(mode=mode, built=built):
                        assert 'exe' in built, 'the fixture did not compile'
                        audit_run(mode, *run_fixture(built['exe'], mode))

                    step(f'{name} mode {mode}', run)
        step('adapter mutants', lambda: check_adapter_mutants(compiler, work, args.sanitize, ADAPTER.read_text(encoding='utf-8')))
        for tree in trees:
            for fm4 in (1, 0):
                step(f'real header {tree.parent.name} PPU_FM4={fm4}',
                     lambda tree=tree, fm4=fm4: real_header_compile(compiler, tree, work, fm4))
    print(f'{"FAILED" if failed else "PASSED"}: {len(failed)} failed steps' + (f': {", ".join(failed)}' if failed else ''))
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
