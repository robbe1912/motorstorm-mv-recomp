#!/usr/bin/env python3
"""Game-free checks of the measured presets (--preset race) of the launcher and of the build.

1. Audits scripts/run.py: the import, the option, the sentinel marks around the parse of the
   command line, the apply call after the admission of the selected executable and before the
   admission loop of the native modes and the validation loop of --rsx-switch, and the two fields
   of the launch record. Each text must occur exactly once and in this order. Mutants must fail.
2. Builds the actual argument parser of run.py from its add_argument calls and runs the
   production functions on authored command lines: the preset table is the measured one, every
   option of the preset exists, an option of the command line keeps its value (also a value that
   equals the default), an option that needs a build capability stays off without the capability,
   the native depth query stays off without its observer, and each of these cases names the
   option that stayed off. The RSX_ switch table is the measured one: without a switch on the
   command line the preset appends its three switches in table order, also without a build
   capability; a switch of the command line with the key of a preset switch keeps its value and
   the preset appends its other switches; a switch with another key stays first; without the
   preset the command line keeps its switches.
3. Mutants of scripts/launch_preset.py must fail the states of part 2.
4. Audits the build preset of scripts/project.py: the import, the option, the mark before the
   parse, the fill after the parse and the field of the build identity. Runs the parser statements
   of its entry point on authored command lines: the table is the measured build, an option of
   the command line keeps its value, a build without the preset keeps each default, a missing
   required option stops the build, a parser without an option of the preset fails. Mutants of
   project.py and of the module must fail.
5. Starts the real run.py in a second process, twice. The first command line stops at an option
   validation before apply. The second stops at an option validation after apply: the parsed
   options at that stop hold the three switches of the preset.
No game input; no process creation; no performance claim."""
import argparse
import ast
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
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
# The validation loop of --rsx-switch: the appended switches of the preset pass it.
SWITCH_LOOP = "    for switch in args.rsx_switch:\n"
RECORD_PRESET = "record['preset']=args.preset"
RECORD_SKIPPED = "record['preset_skipped']=preset_skipped"
# Each text must occur in scripts/run.py exactly once, in this order.
WIRING = [IMPORT, OPTION, MARK, PARSE, RESOLVE, ADMIT, CALL, NATIVE_LOOP, SWITCH_LOOP, RECORD_PRESET, RECORD_SKIPPED]
PROJECT_IMPORT = "from launch_preset import BUILD as BUILD_PRESETS, fill_build, mark_build, unmark_build\n"
PROJECT_OPTION = "    b.add_argument('--preset',choices=tuple(BUILD_PRESETS),"
PROJECT_MARK = "    if len(sys.argv)>1 and sys.argv[1]=='build': former=mark_build(b,'race')\n"
PROJECT_FILL = "    if args.cmd=='build': fill_build(args,args.preset) if args.preset else unmark_build(args,former)\n"
PROJECT_RECORD = "        identity['build_preset']=args.preset\n"
# Each text must occur in scripts/project.py exactly once, in this order, with PARSE between the
# mark and the fill.
PROJECT_WIRING = [PROJECT_IMPORT, PROJECT_OPTION, PROJECT_MARK, PARSE, PROJECT_FILL, PROJECT_RECORD]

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
# The RSX_ switches of the preset, in table order.
EXPECTED_SWITCHES = ('RSX_DEFORM_TARGETS=00A80500', 'RSX_DEFORM_BUFFER=1', 'RSX_VP_COMPACT=1')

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
    ("switch-validation-before-apply", CALL, SWITCH_LOOP + "        pass\n" + CALL),
]

# The switch table of the module and the two lines of apply that append the switches.
SWITCH_TABLE = "SWITCHES={'race':('RSX_DEFORM_TARGETS=00A80500','RSX_DEFORM_BUFFER=1','RSX_VP_COMPACT=1')}"
SWITCH_KEYS = "    given_keys={switch.partition('=')[0] for switch in args.rsx_switch}\n"
SWITCH_APPEND = ("    args.rsx_switch.extend(switch for switch in SWITCHES[preset] "
                 "if switch.partition('=')[0] not in given_keys)\n")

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
    # The RSX_ switches of the preset.
    ("switch-removed", SWITCH_TABLE, SWITCH_TABLE.replace(",'RSX_VP_COMPACT=1'", "")),
    ("switch-value-changed", "'RSX_DEFORM_BUFFER=1'", "'RSX_DEFORM_BUFFER=0'"),
    ("switch-whole-compare",
     "if switch.partition('=')[0] not in given_keys", "if switch not in args.rsx_switch"),
    ("switch-overrides-user", SWITCH_APPEND,
     "    args.rsx_switch[:]=[dict((preset.partition('=')[0],preset) for preset in SWITCHES[preset]).get("
     "switch.partition('=')[0],switch) for switch in args.rsx_switch]\n" + SWITCH_APPEND),
    ("switch-drops-user", SWITCH_APPEND, "    args.rsx_switch[:]=SWITCHES[preset]\n"),
    ("switch-block-removed", SWITCH_KEYS + SWITCH_APPEND, ""),
]

FILL_BODY = ("def fill_build(args,name):\n"
             "    \"\"\"Sets each option of the build preset that the command line does not give.\"\"\"\n"
             "    for option,value in BUILD[name].items():\n"
             "        if getattr(args,option) is None: setattr(args,option,value)\n")
UNMARK_BODY = ("def unmark_build(args,former):\n"
               "    \"\"\"Puts the former default back into each option that the command line does not give.\"\"\"\n"
               "    for option,value in former.items():\n"
               "        if getattr(args,option) is None: setattr(args,option,value)\n")
MARK_DEFAULT = "            former[action.dest]=action.default; action.default=None\n"
MARK_COMPLETE = ("    if former.keys()!=table.keys(): raise KeyError("
                 "f'build preset {name} has no option {sorted(table.keys()-former.keys())}')\n")
BUILD_MODULE_MUTANTS = [
    ("build-table-changed", "    'depth_observer':True,\n}}", "    'depth_observer':False,\n}}"),
    ("build-given-option-overridden", FILL_BODY, FILL_BODY.replace(
        "        if getattr(args,option) is None: ", "        if True: ")),
    ("build-mark-keeps-default", MARK_DEFAULT, "            former[action.dest]=action.default\n"),
    ("build-former-default-lost", MARK_DEFAULT, "            action.default=None\n"),
    ("build-missing-option-accepted", MARK_COMPLETE, ""),
    ("build-default-not-restored", UNMARK_BODY, UNMARK_BODY.replace(
        "    for option,value in former.items():\n        if getattr(args,option) is None: "
        "setattr(args,option,value)\n", "    pass\n")),
]

STATES = 9
BUILD_STATES = 5
EXPECTED_BUILD = ('optimize', 'optimize_renderer', 'optimize_guest', 'optimize_runtime',
                  'optimize_native_game', 'release_crt', 'native_particle_thresholds',
                  'native_particle_collisions', 'native_particle_random', 'native_vehicle_update',
                  'native_particle_kernel', 'native_visibility_batch', 'depth_observer')
# The command line of the second smoke. --cpu-surface-stale gets a value that its validation of
# run.py rejects; that validation stands after the apply call.
SMOKE_STOP = ['--cpu-surface-stale', 'zz']
# The second smoke starts the real run.py in a second process through this driver. The driver
# gives the launcher an owned root with an authored ELF, an authored executable and its build
# record without a native capability. It stops the check of run.py for a running game process (a
# measurement chain can own the host) and blocks the process creation. At the stop it writes the
# parsed options of the main frame of run.py.
SMOKE_DRIVER = '''
import json, runpy, subprocess, sys
from pathlib import Path
scripts, root, observed = sys.argv[1:4]
sys.path.insert(0, scripts)
import project, psutil
project.ROOT = Path(root)
project.config = lambda: {name: Path(root, name) for name in ('elf', 'ffmpeg', 'userdata', 'disc', 'generated')}
psutil.process_iter = lambda *a, **k: []
def no_process(*a, **k): raise SystemExit('the smoke reached the process creation')
subprocess.Popen = no_process
sys.argv = ['run.py'] + sys.argv[4:]
try: runpy.run_path(str(Path(scripts, 'run.py')), run_name='__main__')
except SystemExit as stop:
    trace = stop.__traceback__
    while trace is not None and (trace.tb_frame.f_code.co_name != 'main'
                                 or Path(trace.tb_frame.f_code.co_filename).name != 'run.py'):
        trace = trace.tb_next
    state = trace.tb_frame.f_locals  # the locals of main: args, and preset_skipped after the apply call
    Path(observed).write_text(json.dumps(dict(vars(state['args']), preset_skipped=state['preset_skipped']),
                                         default=repr))
    sys.exit(stop.code)
'''


def audit(source, wiring):
    """The preset wiring of one launcher text."""
    positions = []
    for text in wiring:
        count = source.count(text)
        assert count == 1, 'the text %r occurs %d times' % (text[:60], count)
        positions.append(source.index(text))
    assert positions == sorted(positions), 'the preset wiring is out of order'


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



def build_command(source, words, module=launch_preset, drop=None):
    """The parser statements of the entry point of one project.py text, up to the fill after the
    parse, on one command line. `drop` removes the parser statement that holds that text."""
    tree = ast.parse(source)
    main = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'main')
    parse = next(i for i, node in enumerate(main.body) if isinstance(node, ast.Assign)
                 and getattr(node.targets[0], 'id', None) == 'args')
    body = main.body[:parse + 2]
    if drop is not None:
        body = [node for node in body if drop not in ast.unparse(node)]
    namespace = {'argparse': argparse, 'Path': Path, 'BUILD_PRESETS': module.BUILD, '__doc__': '',
                 'mark_build': module.mark_build, 'fill_build': module.fill_build,
                 'unmark_build': module.unmark_build, 'sys': sys}
    argv, stderr = sys.argv, sys.stderr
    sys.argv, sys.stderr = ['project.py'] + words, io.StringIO()
    try:
        exec(compile(ast.fix_missing_locations(ast.Module(body=body, type_ignores=[])), 'project.py main', 'exec'),
             namespace)
    finally:
        sys.argv, sys.stderr = argv, stderr
    return namespace['args']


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
    # 6. The command line gives no switch: the preset appends its three switches in table order,
    #    also when the build has no capability. A switch never stays off.
    table = module.SWITCHES['race']
    assert module.SWITCHES == {'race': EXPECTED_SWITCHES}, 'the switch table differs from the measured table'
    args, given = command(module, source, ['--preset', 'race'])
    skipped = module.apply(args, given, {}, 'race')
    assert args.rsx_switch == list(table), 'the preset did not append its switches: %r' % args.rsx_switch
    assert skipped and 'rsx_switch' not in skipped, 'a switch stayed off: %r' % skipped
    # 7. A switch of the command line with the key of a preset switch keeps its value. The preset
    #    appends its other switches and no switch with that key.
    for switch in table:
        key = switch.partition('=')[0]
        args, given = command(module, source, ['--preset', 'race', '--rsx-switch', key + '=other'])
        module.apply(args, given, full, 'race')
        assert args.rsx_switch == [key + '=other'] + [other for other in table if other != switch], \
            'the preset changed the switch of the command line ' + key + ': %r' % args.rsx_switch
    # 8. A switch of the command line with another key stays first; the three switches follow.
    args, given = command(module, source, ['--preset', 'race', '--rsx-switch', 'RSX_NO_BATCH_RETIRE=1',
                                           '--rsx-switch', 'RSX_VP_COMPACT=0'])
    module.apply(args, given, full, 'race')
    assert args.rsx_switch == ['RSX_NO_BATCH_RETIRE=1', 'RSX_VP_COMPACT=0'] + list(table[:2]), \
        'the switches of the command line do not stay first: %r' % args.rsx_switch
    # 9. Without the preset the command line keeps its switches: run.py marks and applies nothing.
    for given_switches in ([], ['RSX_NO_BATCH_RETIRE=1'], ['RSX_DEFORM_BUFFER=0', 'RSX_VP_COMPACT=0']):
        words = [part for switch in given_switches for part in ('--rsx-switch', switch)]
        assert launcher(source).parse_args(words).rsx_switch == given_switches, \
            'the launcher changed the switches without the preset'



def build_behaviour(source, module=launch_preset):
    """The build preset on authored command lines of project.py."""
    preset = module.BUILD['race']
    assert preset == dict.fromkeys(EXPECTED_BUILD, True), 'the build table differs from the measured build'
    # 1. The preset alone sets each option of the table; the other options keep their defaults.
    args = build_command(source, ['build', '--preset', 'race'], module)
    for name, value in preset.items():
        assert getattr(args, name) == value, 'the build preset did not set ' + name
    for name in ('native_pvs', 'havok_threads', 'native_visibility', 'lto', 'native_memory_copy', 'capture_jobs'):
        assert getattr(args, name) is False, name + ' is on with the preset'
    assert args.ppu_fastmem3 == '1' and args.build_dir is None, 'the preset changed an option outside the table'
    # 2. An option of the command line keeps its value.
    args = build_command(source, ['build', '--preset', 'race', '--no-native-vehicle-update',
                                  '--no-native-particle-collisions'], module)
    assert args.native_vehicle_update is False and args.native_particle_collisions is False, \
        'the build preset overrode a given option'
    assert args.optimize is True and args.native_particle_kernel is True, 'the build preset skipped an option'
    # 3. Without the preset every option keeps its default.
    for words in (['build'], ['build', '--native-vehicle-update']):
        args = build_command(source, words, module)
        for name in preset:
            assert getattr(args, name) in (True, False), name + ' is None without the preset'
    args = build_command(source, ['build'], module)
    assert not any(getattr(args, name) for name in preset), 'a build without the preset has a preset option on'
    args = build_command(source, ['build', '--native-vehicle-update'], module)
    assert args.native_vehicle_update is True and args.optimize is False, 'a build without the preset lost its option'
    # 4. An option that the command line takes away stops the build.
    try:
        build_command(source, ['build', '--preset', 'race', '--optimize-renderer', '--no-optimize'], module)
    except SystemExit as stop:
        assert stop.code == 2, stop.code
    else:
        raise AssertionError('--no-optimize with --preset race did not stop the build')
    # 5. A parser without an option of the preset fails.
    try:
        build_command(source, ['build', '--preset', 'race'], module, drop="'--depth-observer'")
    except KeyError:
        pass
    else:
        raise AssertionError('the build preset accepted a parser without --depth-observer')


def rejects(name, check, *arguments):
    """One check of one mutant: each failure rejects the mutant."""
    try:
        check(*arguments)
    except (Exception, SystemExit):  # every failure of the behaviour states rejects the mutant
        return
    raise AssertionError('accepted mutant ' + name)

def smoke():
    """The real entry point of the launcher with the preset, in a second process. Each command
    line reaches an option validation of run.py that needs no game file, and stops with its own
    message. The first command line stops before apply. The second stops after apply; the parsed
    options at that stop hold the three switches of the preset."""
    import subprocess
    run = subprocess.run([sys.executable, str(ROOT / 'scripts/run.py'), '--preset', 'race',
                          '--texture-watch', '1', '--texture-retention', '0'],
                         cwd=str(ROOT), capture_output=True, text=True)
    assert run.returncode == 1, 'the launcher stopped with code %r' % run.returncode
    assert 'Texture watch needs --texture-retention 1' in run.stderr, 'the launcher did not reach its validation'
    assert 'Traceback' not in run.stderr, run.stderr[-600:]
    base = ROOT / 'temp/self-tests/launch-preset'
    base.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='authored-', dir=base) as owned:
        root = Path(owned)
        exe = root / 'build/native/ms1_recomp.exe'
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b'authored inert executable identity; never executed')
        (root / 'elf').write_bytes(b'authored target identity; no original program')
        (exe.parent / 'build_identity.json').write_text(json.dumps(dict(
            sha256=hashlib.sha256(exe.read_bytes()).hexdigest(),
            elf_sha256=hashlib.sha256((root / 'elf').read_bytes()).hexdigest(), ps3recomp_dir='authored',
            runtime_capabilities={'policy_interpreter': True})), encoding='utf-8')
        observed = root / 'observed.json'
        run = subprocess.run([sys.executable, '-c', SMOKE_DRIVER, str(ROOT / 'scripts'), str(root),
                              str(observed), '--preset', 'race', *SMOKE_STOP],
                             cwd=str(root), capture_output=True, text=True)
        text = observed.read_text() if observed.is_file() else ''
    assert run.returncode == 1, 'the launcher stopped with code %r' % run.returncode
    assert '--cpu-surface-stale takes up to 4 distinct RSX offsets' in run.stderr, \
        'the launcher did not reach the validation after apply: ' + run.stderr[-600:]
    assert 'Traceback' not in run.stderr, run.stderr[-600:]
    assert text, 'the driver did not observe the options of the launcher'
    args = json.loads(text)
    assert args['preset'] == 'race' and args['rsx_switch'] == list(EXPECTED_SWITCHES), \
        'the real launcher does not hold the switches of the preset: %r' % args['rsx_switch']
    # apply names the options that stayed off with a build record without a native capability.
    assert sorted(args['preset_skipped']) == sorted(launch_preset.BUILD_ADMITTED), \
        'the stop does not stand after apply: %r' % args['preset_skipped']


def main():
    source = (ROOT / 'scripts/run.py').read_text(encoding='utf-8')
    project_source = (ROOT / 'scripts/project.py').read_text(encoding='utf-8')
    module_source = (ROOT / 'scripts/launch_preset.py').read_text(encoding='utf-8')
    audit(source, WIRING)
    behaviour(launch_preset, source)
    smoke()
    audit(project_source, PROJECT_WIRING)
    build_behaviour(project_source)
    for name, old, new in LAUNCHER_MUTANTS:
        assert source.count(old) == 1, 'launcher mutant %s has no anchor' % name
        rejects(name, audit, source.replace(old, new, 1), WIRING)
    for name, text in zip(('project-import-lost', 'project-option-lost', 'project-mark-lost',
                           'project-fill-lost', 'project-record-lost'), PROJECT_WIRING):
        rejects(name, audit, project_source.replace(text, '', 1), PROJECT_WIRING)
    for mutants, check, arguments in ((MODULE_MUTANTS, behaviour, (source,)),
                                      (BUILD_MODULE_MUTANTS, build_behaviour, (project_source,))):
        for name, old, new in mutants:
            assert module_source.count(old) == 1, 'module mutant %s has no anchor' % name
            try:
                mutant = module_from_source(module_source.replace(old, new, 1))
            except SyntaxError:  # a mutant that does not compile is rejected
                continue
            rejects(name, check, *arguments, mutant)
    print('PASS: launch preset wiring, %d states, %d launcher mutants and %d module mutants rejected; '
          'build preset wiring, %d states, %d project mutants and %d module mutants rejected' % (
              STATES, len(LAUNCHER_MUTANTS), len(MODULE_MUTANTS), BUILD_STATES,
              len(PROJECT_WIRING), len(BUILD_MODULE_MUTANTS)))


if __name__ == '__main__':
    main()
