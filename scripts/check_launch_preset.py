#!/usr/bin/env python3
"""Game-free checks of the measured launch preset (--preset race).

1. Audits scripts/run.py: the import, the option, the sentinel marks around the parse of the
   command line, the apply call after the admission of the selected executable and before the
   admission loop of the native modes, and the two fields of the launch record. Each text must
   occur exactly once and in this order. Mutants must fail.
2. Builds the actual argument parser of run.py from its add_argument calls and runs the
   production functions on authored command lines: the preset table is the measured one, every
   option of the preset exists, an option of the command line keeps its value (also a value that
   equals the default), an option that needs a build capability stays off without the capability,
   the native depth query stays off without its observer, and each of these cases names the
   option that stayed off.
3. Mutants of scripts/launch_preset.py must fail the states of part 2.
No game input; no performance claim."""
import argparse
import ast
from pathlib import Path
import sys
import types

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import launch_preset  # noqa: E402
from native_resource_guard import commit_reserve, physical_reserve  # noqa: E402
from runtime_profile import PROFILES  # noqa: E402

IMPORT = "from launch_preset import PRESETS, chosen, mark, resolve, apply as apply_preset"
OPTION = "ap.add_argument('--preset',choices=tuple(PRESETS),"
MARK = "    if chosen() in PRESETS:preset_defaults=mark(ap,chosen())\n"
PARSE = "    args=ap.parse_args()\n"
RESOLVE = "    preset_given=resolve(args,preset_defaults)\n"
ADMIT = "    except (OSError,ValueError) as error: raise SystemExit(str(error))"
CALL = ("    if args.preset:\n"
        "        preset_skipped=apply_preset(args,preset_given,admitted['build_identity'],args.preset)\n")
NATIVE_LOOP = "for selected,flag,description in ((args.native_pcm_cubic"
RECORD_PRESET = "record['preset']=args.preset"
RECORD_SKIPPED = "record['preset_skipped']=preset_skipped"
# Each text must occur in scripts/run.py exactly once, in this order.
WIRING = [IMPORT, OPTION, MARK, PARSE, RESOLVE, ADMIT, CALL, NATIVE_LOOP, RECORD_PRESET, RECORD_SKIPPED]

EXPECTED = {
    'vsync': '0', 'd3d12_debug': '0', 'submit_draws': 1024, 'drain_overlap': '1', 'prompt_flip': True,
    'texture_retention': '1', 'texture_watch': '1', 'vertex_cache': '1',
    'cpu_surface_fast': '1', 'cpu_surface_snapshot_fast': '1', 'surface_prefetch': '1',
    'eager_surface_submit': '1', 'spurs_kernel_notify': '1', 'spurs_wait_priority': '1',
    'spurs_marker_wake': '1', 'spurs_lanes': '6', 'spu_task_pool': '1',
    'native_owned_jobs': True, 'jobmod_header_fnv': True, 'pm_native_services': True,
    'native_policy_pass': True, 'native_particle_thresholds': '1', 'native_particle_collisions': '1',
    'native_particle_random': '1', 'native_vehicle_update': '1', 'native_particle_kernel': '1',
    'native_visibility_batch': '1', 'depth_observer': True, 'native_depth': '1',
}

LAUNCHER_MUTANTS = [
    # (name, old, new)
    ("import-lost", IMPORT + "\n", ""),
    ("option-lost", OPTION, "ap.add_argument('--preset',choices=('none',),"),
    ("options-not-marked", MARK, ""),
    ("resolve-lost",
     RESOLVE + "    if args.profile_renderer_draws",
     "    if args.profile_renderer_draws"),
    ("apply-lost", CALL, ""),
    ("apply-without-preset", "    if args.preset:\n        preset_skipped=apply_preset(",
     "    if True:\n        preset_skipped=apply_preset("),
    ("apply-before-admission",
     "    try: admitted=admit_execution_profile(args.execution_profile,exe,elf_sha256)\n" + ADMIT + "\n    preset_skipped=[]\n" + CALL,
     CALL + "    try: admitted=admit_execution_profile(args.execution_profile,exe,elf_sha256)\n" + ADMIT + "\n    preset_skipped=[]\n"),
    ("apply-after-native-loop",
     CALL,
     "    for selected,flag,description in ((args.native_pcm_cubic,'native_pcm_cubic','PCM DSP'),:\n        pass\n" + CALL),
    ("apply-without-build-record",
     "apply_preset(args,preset_given,admitted['build_identity'],args.preset)",
     "apply_preset(args,preset_given,{},args.preset)"),
    ("given-options-overridden",
     "apply_preset(args,preset_given,admitted['build_identity'],args.preset)",
     "apply_preset(args,set(),admitted['build_identity'],args.preset)"),
    ("record-preset-lost", RECORD_PRESET + "\n", ""),
    ("record-skipped-lost", RECORD_SKIPPED + "\n", ""),
]

MODULE_MUTANTS = [
    ("table-changed", "'submit_draws':1024,", "'submit_draws':0,"),
    ("given-option-overridden", "        if name in given:continue\n", "        if False:continue\n"),
    ("capability-not-tested", "        if key is not None and identity.get(key) is not True:\n", "        if False:\n"),
    ("false-capability-admitted", "identity.get(key) is not True:", "identity.get(key) is None:"),
    ("requirement-not-tested",
     "        if need is not None and getattr(args,need) in (False,'0',None):\n", "        if False:\n"),
    ("stayed-off-not-named", "            stayed_off.append(name)\n            continue\n        need=",
     "            continue\n        need="),
    ("stayed-off-not-returned", "    return stayed_off\n", "    return []\n"),
    ("given-option-not-recognized", "        else:given.add(name)\n", "        else:pass\n"),
    ("default-not-restored", "        if getattr(args,name) is NOT_GIVEN:setattr(args,name,default)\n", ""),
]

STATES = 5


def audit(source):
    """The preset wiring of one run.py text."""
    positions = []
    for text in WIRING:
        count = source.count(text)
        assert count == 1, 'run.py holds the preset wiring text %r %d times' % (text[:60], count)
        positions.append(source.index(text))
    assert positions == sorted(positions), 'the preset wiring of run.py is out of order'


def launcher(source):
    """The argument parser of one run.py text, built from its own add_argument calls."""
    tree = ast.parse(source)
    main = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'main')
    parser = argparse.ArgumentParser()
    # The option groups of run.py share the option namespace of the parser.
    namespace = {'argparse': argparse, 'Path': Path, 'PROFILES': PROFILES, 'PRESETS': launch_preset.PRESETS,
                 'ap': parser, 'capture': parser, 'target': parser,
                 'commit_reserve': commit_reserve, 'physical_reserve': physical_reserve}
    for node in ast.walk(main):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == 'add_argument' and node.args
                and isinstance(node.args[0], ast.Constant)
                and str(node.args[0].value).startswith('--')):
            exec(compile(ast.Expression(node), 'run.py add_argument', 'eval'), namespace)
    return parser


def command(module, source, words):
    """The launcher path of one command line: mark, parse, resolve. Returns the parsed options and
    the names of the options that the command line gives."""
    parser = launcher(source)
    defaults = module.mark(parser, 'race')
    args = parser.parse_args(words)
    return args, module.resolve(args, defaults)


def module_from_source(text):
    module = types.ModuleType('launch_preset_mutant')
    exec(compile(text, 'launch_preset.py', 'exec'), module.__dict__)
    return module


def behaviour(module, source):
    """The production functions on authored command lines."""
    full = {key: True for key in module.BUILD_ADMITTED.values()}
    assert module.PRESETS['race'] == EXPECTED, 'the preset table differs from the measured table'
    assert set(module.BUILD_ADMITTED) <= set(module.PRESETS['race']), 'a build option is not in the preset'
    assert set(module.REQUIRES) <= set(module.PRESETS['race']), 'a dependent option is not in the preset'
    for name in module.PRESETS['race']:
        assert any(action.dest == name for action in launcher(source)._actions), 'the launcher has no option ' + name
    plain = launcher(source).parse_args([])
    # 1. Command line with the preset only: every option gets the preset value.
    args, given = command(module, source, ['--preset', 'race'])
    assert given == set(), 'options are named as given: %r' % sorted(given)
    skipped = module.apply(args, given, full, 'race')
    assert skipped == [], 'options stayed off with every capability: %r' % skipped
    for name, value in module.PRESETS['race'].items():
        assert getattr(args, name) == value, 'the preset did not set ' + name
    # 2. An option of the command line keeps its value, also a value that equals the default.
    explicit = {'--vsync': ['--vsync', '1'], '--d3d12-debug': ['--d3d12-debug', '1'],
                '--submit-draws': ['--submit-draws', '256'], '--drain-overlap': ['--drain-overlap', '0'],
                '--texture-watch': ['--texture-watch', 'verify'], '--vertex-cache': ['--vertex-cache', '0'],
                '--spurs-lanes': ['--spurs-lanes', '4'], '--spurs-marker-wake': ['--spurs-marker-wake', '2'],
                '--native-depth': ['--native-depth', '0'],
                '--native-vehicle-update': ['--native-vehicle-update', 'shadow']}
    for name, words in explicit.items():
        option = name[2:].replace('-', '_')
        args, given = command(module, source, ['--preset', 'race'] + words)
        wanted = getattr(args, option)
        skipped = module.apply(args, given, full, 'race')
        assert getattr(args, option) == wanted, 'the preset overrode ' + name
        assert option in given and option not in skipped, 'an option of the command line is not named as given: ' + name
    # 3. Without a build capability the option stays at its default and is named.
    for name, key in module.BUILD_ADMITTED.items():
        default = getattr(plain, name)
        rest = {k: v for k, v in full.items() if k != key}
        for absent in ({}, {key: None}, {key: False}):
            args, given = command(module, source, ['--preset', 'race'])
            skipped = module.apply(args, given, dict(rest, **absent), 'race')
            assert getattr(args, name) == default, name + ' is on without the capability ' + key
            assert name in skipped, name + ' stayed off and is not named'
    # 4. The native depth query needs its observer: without the observer both stay off.
    args, given = command(module, source, ['--preset', 'race'])
    skipped = module.apply(args, given, dict(full, depth_observer=None), 'race')
    assert args.depth_observer is False and args.native_depth == '0', 'the depth query is on without its observer'
    assert 'depth_observer' in skipped and 'native_depth' in skipped, 'the depth options are not named'
    # 5. The observer of the command line admits the query when the build holds the query.
    args, given = command(module, source, ['--preset', 'race', '--depth-observer'])
    skipped = module.apply(args, given, dict(full, depth_observer=None), 'race')
    assert args.depth_observer is True and args.native_depth == '1', 'the depth query stayed off with the observer of the command line'
    assert skipped == [], skipped


def smoke():
    """The real entry point of the launcher with the preset: it reaches an option validation of
    run.py that needs no game file, and stops with its own message."""
    import subprocess
    run = subprocess.run([sys.executable, str(ROOT / 'scripts/run.py'), '--preset', 'race',
                          '--texture-watch', '1', '--texture-retention', '0'],
                         cwd=str(ROOT), capture_output=True, text=True)
    assert run.returncode == 1, 'the launcher stopped with code %r' % run.returncode
    assert 'Texture watch needs --texture-retention 1' in run.stderr, 'the launcher did not reach its validation'
    assert 'Traceback' not in run.stderr, run.stderr[-600:]


def main():
    source = (ROOT / 'scripts/run.py').read_text(encoding='utf-8')
    module_source = (ROOT / 'scripts/launch_preset.py').read_text(encoding='utf-8')
    audit(source)
    behaviour(launch_preset, source)
    smoke()
    for name, old, new in LAUNCHER_MUTANTS:
        assert source.count(old) == 1, 'launcher mutant %s has no anchor' % name
        try:
            audit(source.replace(old, new, 1))
        except AssertionError:
            continue
        raise AssertionError('accepted launcher mutant ' + name)
    for name, old, new in MODULE_MUTANTS:
        assert module_source.count(old) == 1, 'module mutant %s has no anchor' % name
        try:
            behaviour(module_from_source(module_source.replace(old, new, 1)), source)
        except Exception:  # every failure of the behaviour states rejects the mutant
            continue
        raise AssertionError('accepted module mutant ' + name)
    print('PASS: launch preset wiring, %d states, %d launcher mutants and %d module mutants rejected' % (
        STATES, len(LAUNCHER_MUTANTS), len(MODULE_MUTANTS)))


if __name__ == '__main__':
    main()
