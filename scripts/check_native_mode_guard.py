"""Exercise actual launcher mode parsing, build admission and inherited overrides.

Executes only selected AST statements; no config, process or PAD action runs.
The nine Cartesian mode flags cost 2^(N+1) * 3^N cases, so a flag that shares
the guard loop but not the product (--native-compressor-block) runs in its own
pass: 0/shadow/1 against the build capability and the inherited override.
"""
import argparse
import ast
import contextlib
import copy
import hashlib
import io
from itertools import product
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace


def main():
    root = Path(__file__).resolve().parents[1]
    body = next(n for n in ast.parse((root/'scripts/run.py').read_text()).body
                if isinstance(n, ast.FunctionDef) and n.name == 'main').body
    # The mode flags of one Cartesian product. Its case count is
    # 2^(N+1) * 3^N, so a tenth flag would multiply this check by 6.
    # --native-compressor-block is a mode flag of the same guard loop, but it
    # is exercised by its own pass below (compressor_flag).
    flags = {'--native-pcm-cubic', '--native-visibility', '--native-visibility-batch',
             '--native-particle-thresholds', '--native-particle-collisions', '--native-particle-random',
             '--native-vehicle-update', '--native-particle-kernel', '--native-pvs'}
    compressor_flag = '--native-compressor-block'
    init = next(n for n in body if isinstance(n, ast.Assign)
                and isinstance(n.targets[0], ast.Name) and n.targets[0].id == 'ap')
    arguments = [n for n in body if isinstance(n, ast.Expr)
                 and isinstance(n.value, ast.Call) and n.value.args
                 and isinstance(n.value.args[0], ast.Constant)
                 and n.value.args[0].value in flags | {compressor_flag}]
    assert len(arguments) == len(flags) + 1
    depth_argument = next(n for n in body if isinstance(n, ast.Expr)
                          and isinstance(n.value, ast.Call) and n.value.args
                          and isinstance(n.value.args[0], ast.Constant)
                          and n.value.args[0].value == '--depth-observer')
    guard = next(n for n in body if isinstance(n, ast.For)
                 and ast.unparse(n.target) == '(selected, flag, description)')
    environment = [n for n in body if isinstance(n, ast.Assign)
                   and ast.unparse(n.targets[0]) in
                   ('env', "env['MS_NATIVE_PCM_CUBIC']", "env['MS_NATIVE_PARTICLE_THRESHOLDS']", "env['MS_NATIVE_PARTICLE_COLLISIONS']", "env['MS_NATIVE_VEHICLE_UPDATE']", "env['MS_NATIVE_VISIBILITY']",
                    "env['MS_NATIVE_VISIBILITY_BATCH']", "env['MS_NATIVE_PARTICLE_RANDOM']",
                    "env['MS_NATIVE_PARTICLE_KERNEL']", "env['MS_NATIVE_PVS']")]
    # The compressor block gets its own pass, so its environment statement is
    # taken out of the product list and paired with the `env` initializer.
    compressor_environment = next(n for n in body if isinstance(n, ast.Assign)
                                  and ast.unparse(n.targets[0]) == "env['MS_NATIVE_COMPRESSOR_BLOCK']")
    depth_guard = next(n for n in body if isinstance(n, ast.If)
                       and ast.unparse(n.test) == 'args.depth_observer')
    depth_environment = next(n for n in body if isinstance(n, ast.Assign)
                             and ast.unparse(n.targets[0]) == "env['MS_DEPTH_OBSERVER']")

    def execute(nodes, namespace):
        tree = ast.fix_missing_locations(ast.Module(body=copy.deepcopy(nodes), type_ignores=[]))
        exec(compile(tree, str(root/'scripts/run.py'), 'exec'), namespace)

    count = 0
    out = root/'temp/checks'
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='native-mode-guard-', dir=out) as directory:
        sandbox = Path(directory)
        assert sandbox.resolve().parent == out.resolve()
        native = sandbox/'build/native'
        native.mkdir(parents=True)
        exe = native/'authored-guard-input.bin'
        exe.write_bytes(b'Only hash admission is tested; never executed.')
        digest = hashlib.sha256(exe.read_bytes()).hexdigest()

        def program(nodes):
            tree = ast.fix_missing_locations(ast.Module(body=copy.deepcopy(nodes), type_ignores=[]))
            return compile(tree, str(root/'scripts/run.py'), 'exec')

        # One parser for all candidates: parsing does not change it.
        namespace = dict(argparse=argparse, __doc__=__doc__)
        exec(program([init, *arguments]), namespace)
        parser = namespace['ap']
        # The parsed modes depend on the mode combination only. A candidate and
        # a build combination do not change them. The guard and the environment
        # statements read `args` and do not change it.
        parsed_by_flags = {}

        def modes_of(selected_flags):
            """Every mode combination of those flags, parsed once per subset.

            A combination also gets the mask of the flags it selects, so the
            inner loop needs one integer compare per case, not one per flag.
            """
            selected_order = tuple(sorted(selected_flags))
            if selected_order not in parsed_by_flags:
                selected_keys = tuple(flag[2:].replace('-', '_') for flag in selected_order)
                combinations = list(product(('0', 'shadow', '1'), repeat=len(selected_keys)))
                # (modes, mask of the selected flags, parsed args) per combination.
                parsed_by_flags[selected_order] = (selected_order, selected_keys, [
                    (modes, sum(1 << i for i, mode in enumerate(modes) if mode != '0'),
                     parser.parse_args([item for pair in zip(selected_order, modes)
                                        for item in pair]))
                    for modes in combinations])
            return parsed_by_flags[selected_order]

        # The guard loop knows every mode flag, so a flag a pass does not parse
        # keeps its default '0' and needs no build capability. Each pass takes
        # its own subset: the case count of a pass is 2^(N+1) * 3^N in its own
        # flags, so a flag tested alone costs 24 cases instead of a factor 6 on
        # the nine-flag product.
        def cases(selected_guard, selected_environment, selected_flags):
            nonlocal count
            pass_order, pass_keys, pass_cases = modes_of(selected_flags)
            admission = program([selected_guard, *selected_environment])
            # No mode selects this value: a missing override differs in every case.
            inherited = {'MS_' + key.upper(): 'inherited' for key in pass_keys}
            for bits in product((False, True), repeat=len(pass_keys) + 1):
                built, stale = bits[:-1], bits[-1]
                metadata = dict(zip(pass_keys, built), sha256='stale' if stale else digest)
                (native/'build_identity.json').write_text(json.dumps(metadata))
                # run.py admits the selected executable's adjacent record
                # first; the guard reads that admitted record.
                record = dict(build_identity=json.loads((native/'build_identity.json').read_text()),
                              exe_sha256=digest)
                # The flags whose selected mode the build must support.
                need = sum(1 << i for i, capable in enumerate(built)
                           if capable and not stale) ^ ((1 << len(pass_keys)) - 1)
                # One namespace for the whole build combination: the statements
                # under test read `os.environ` and build a fresh `env` on every
                # run, and only `args` changes between mode combinations.
                ns = dict(admitted=record, args=None, os=SimpleNamespace(environ=inherited))
                for modes, mask, ns['args'] in pass_cases:
                    try:
                        exec(admission, ns)
                        accepted = True
                    except SystemExit as error:
                        assert 'matching --native-' in str(error)
                        accepted = False
                    if accepted != (not mask & need):
                        raise AssertionError((dict(zip(pass_order, modes)), metadata, accepted))
                    if accepted:
                        assert all(ns['env']['MS_' + key.upper()] == mode
                                   for key, mode in zip(pass_keys, modes))
                    count += 1
            for flag in sorted(selected_flags):
                invalid_modes = ['2', 'yes', '-1']
                for invalid in invalid_modes:
                    with contextlib.redirect_stderr(io.StringIO()):
                        try:
                            parser.parse_args([flag, invalid])
                        except SystemExit as error:
                            assert error.code == 2
                        else:
                            raise AssertionError('Invalid mode accepted')

        cases(guard, environment, flags)
        admitted_cases = count

        # The pre-test and the native batch share a build flag but cannot run together.
        reject_argument = next(n for n in body if isinstance(n, ast.Expr)
                               and isinstance(n.value, ast.Call) and n.value.args
                               and isinstance(n.value.args[0], ast.Constant)
                               and n.value.args[0].value == '--particle-box-reject')
        reject_guard = next(n for n in body if isinstance(n, ast.If)
                            and ast.unparse(n.test) == "args.particle_box_reject != '0'")
        reject_setting = next(n for n in body if isinstance(n, ast.Assign)
                              and ast.unparse(n.targets[0]) == "env['MS_PARTICLE_BOX_REJECT']")
        reject_program = program([guard, reject_guard, reject_setting])
        execute([reject_argument], namespace)
        for reject, batch in product(('0', 'shadow', '1'), repeat=2):
            args = parser.parse_args(['--native-particle-collisions', batch] +
                                     (['--particle-box-reject', reject] if reject != '0' else []))
            for built, stale in product((False, True), repeat=2):
                record = dict(native_particle_collisions=built, sha256='stale' if stale else digest)
                ns = dict(args=args, env={'MS_PARTICLE_BOX_REJECT': 'inherited'},
                          admitted=dict(build_identity=record, exe_sha256=digest))
                try:
                    exec(reject_program, ns)
                except SystemExit as error:
                    assert '--native-particle-collisions' in str(error)
                    accepted = False
                else:
                    assert ns['env']['MS_PARTICLE_BOX_REJECT'] == reject
                    accepted = True
                active = (reject != '0') + (batch != '0')
                assert accepted == (active == 0 or active == 1 and built and not stale), (args, record)

        # The compressor block owns a dedicated pass: the same guard and the
        # same build admission for 0/shadow/1 against built False/True and a
        # stale hash, plus the mutants of its own two statements.
        compressor_environment_only = [n for n in environment
                                       if ast.unparse(n.targets[0]) == 'env']
        assert len(compressor_environment_only) == 1
        compressor_setting = compressor_environment_only + [compressor_environment]
        cases(guard, compressor_setting, {compressor_flag})
        compressor_cases = count - admitted_cases
        # Without its tuple the guard loop never admits the compressor port, so
        # a selected mode passes against a build that does not have the port.
        compressor_admission_mutant = ast.parse(ast.unparse(guard).replace(
            ", (args.native_compressor_block, 'native_compressor_block', "
            "'Compressor block')", '', 1)).body[0]
        assert 'native_compressor_block' not in ast.unparse(compressor_admission_mutant)
        mutant = ast.parse(ast.unparse(guard).replace('not identity.get(flag) or ', '', 1)).body[0]
        for label, candidate, setting in [
                ('compressor admission skipped', compressor_admission_mutant, compressor_setting),
                ('compressor capability ignored', mutant, compressor_setting),
                ('inherited compressor block', guard, compressor_environment_only)]:
            try:
                cases(candidate, setting, {compressor_flag})
            except (AssertionError, KeyError):
                pass
            else:
                raise AssertionError('Accepted actual-source mutant: '+label)

        def without(name):
            return [n for n in environment if ast.unparse(n.targets[0]) != f"env['{name}']"]

        for label, candidate, env in [
                ('missing build flag', mutant, environment),
                ('inherited visibility', guard, without('MS_NATIVE_VISIBILITY')),
                ('inherited particle thresholds', guard, without('MS_NATIVE_PARTICLE_THRESHOLDS')),
                ('inherited particle collisions', guard, without('MS_NATIVE_PARTICLE_COLLISIONS')),
                ('inherited visibility batch', guard, without('MS_NATIVE_VISIBILITY_BATCH')),
                ('inherited vehicle update', guard, without('MS_NATIVE_VEHICLE_UPDATE')),
                ('inherited particle kernel', guard, without('MS_NATIVE_PARTICLE_KERNEL')),
                ('inherited PVS job kernel', guard, without('MS_NATIVE_PVS'))]:
            try:
                cases(candidate, env, flags)
            except (AssertionError, KeyError):
                pass
            else:
                raise AssertionError('Accepted actual-source mutant: '+label)
        for selected in (False, True):
            for built, stale in ((False, False), (True, False), (True, True)):
                metadata = dict(depth_observer=built, sha256='stale' if stale else digest)
                (native/'build_identity.json').write_text(json.dumps(metadata))
                ns = dict(argparse=argparse, __doc__=__doc__, ROOT=sandbox, exe=exe,
                          hashlib=hashlib, json=json,
                          os=SimpleNamespace(environ={'MS_DEPTH_OBSERVER':'1'}))
                ns['admitted'] = dict(
                    build_identity=json.loads((native/'build_identity.json').read_text()),
                    exe_sha256=digest)
                execute([init, depth_argument], ns)
                ns['args'] = ns['ap'].parse_args(['--depth-observer'] if selected else [])
                ns['env'] = {}
                try:
                    execute([depth_guard, depth_environment], ns)
                    admitted = True
                except SystemExit as error:
                    assert 'matching --depth-observer build' in str(error)
                    admitted = False
                assert admitted == (not selected or built and not stale), (selected, metadata, admitted)
                if admitted:
                    assert ns['env']['MS_DEPTH_OBSERVER'] == ('1' if selected else '0')
                count += 1
        mutant = copy.deepcopy(depth_guard)
        missing_build_guard = next(n for n in ast.walk(mutant) if isinstance(n, ast.If)
                                   and "identity.get('depth_observer')" in ast.unparse(n.test))
        missing_build_guard.test = ast.Constant(value=False)
        try:
            metadata = dict(depth_observer=False, sha256=digest)
            (native/'build_identity.json').write_text(json.dumps(metadata))
            ns = dict(argparse=argparse, __doc__=__doc__, ROOT=sandbox, exe=exe,
                      hashlib=hashlib, json=json, os=SimpleNamespace(environ={}))
            ns['admitted'] = dict(build_identity=metadata, exe_sha256=digest)
            execute([init, depth_argument], ns)
            ns['args'] = ns['ap'].parse_args(['--depth-observer'])
            execute([mutant], ns)
        except SystemExit:
            raise AssertionError('Rejected missing observer build after removing its admission guard')
        native_argument = next(n for n in body if isinstance(n, ast.Expr)
                               and isinstance(n.value, ast.Call) and n.value.args
                               and isinstance(n.value.args[0], ast.Constant)
                               and n.value.args[0].value == '--native-depth')
        native_guard = next(n for n in body if isinstance(n, ast.If)
                            and ast.unparse(n.test) == "args.native_depth != '0'")
        native_environment = next(n for n in body if isinstance(n, ast.Assign)
                                  and ast.unparse(n.targets[0]) == "env['MS_NATIVE_DEPTH']")

        def native_cases(candidate, setting):
            for mode in ('0', '1'):
                for observer in (False, True):
                    for built in (False, True):
                        for stale in (False, True):
                            (native/'build_identity.json').write_text(json.dumps(dict(
                                depth_observer=True, native_depth_query=built,
                                sha256='stale' if stale else digest)))
                            ns = dict(argparse=argparse, __doc__=__doc__, ROOT=sandbox,
                                      exe=exe, hashlib=hashlib, json=json,
                                      env={'MS_NATIVE_DEPTH': '1'})
                            ns['admitted'] = dict(
                                build_identity=json.loads((native/'build_identity.json').read_text()),
                                exe_sha256=digest)
                            execute([init, depth_argument, native_argument], ns)
                            argv = ['--native-depth', mode] + (['--depth-observer'] if observer else [])
                            ns['args'] = ns['ap'].parse_args(argv)
                            try:
                                execute([candidate, *setting], ns)
                                admitted = True
                            except SystemExit as error:
                                assert 'Native depth requires' in str(error)
                                admitted = False
                            assert admitted == (mode == '0' or observer and built and not stale)
                            if admitted:
                                assert ns['env']['MS_NATIVE_DEPTH'] == mode

        native_cases(native_guard, [native_environment])
        missing_flag = ast.parse(ast.unparse(native_guard).replace(
            "not identity.get('native_depth_query') or ", '', 1)).body[0]
        for candidate, setting in ((missing_flag, [native_environment]), (native_guard, [])):
            try:
                native_cases(candidate, setting)
            except AssertionError:
                pass
            else:
                raise AssertionError('Native depth admission mutant escaped')
    print(f'PASS native-mode admission; {admitted_cases} mode combinations, '
          f'{compressor_cases} compressor-block combinations, 16 native-query '
          f'combinations, unsafe mutants rejected')


if __name__ == '__main__':
    main()
