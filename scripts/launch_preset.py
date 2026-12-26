"""Measured launch presets of scripts/run.py.

A preset holds the launcher options of the measured race runs (docs/research/RIDE_FRAME_BUDGET.md,
section "Launcher options"). An option that the command line gives keeps the value of the user,
also when that value equals the default of the option. The launcher marks the options of the
selected preset with the sentinel NOT_GIVEN before it parses the command line (`mark`), resolves
the sentinel after the parse (`resolve`) and applies the preset after it admitted the selected
executable (`apply`).

`BUILD_ADMITTED` maps the options that need a selected build with the matching capability to the
key of the build identity record. `apply` leaves such an option off when the selected executable
does not have the capability and returns the names of the options that stayed off. run.py then
admits each with its own check, so an executable whose record names the capability but whose bytes
differ still stops the launch.

`SWITCHES` holds the RSX_ switches of each preset, in table order: `RSX_DEFORM_TARGETS=00A80500`,
`RSX_DEFORM_BUFFER=1` and `RSX_VP_COMPACT=1`. `apply` appends each switch to the list of
`--rsx-switch` after it set the options. A switch that the command line gives with the same key
(the part before `=`) keeps the value of the user, and the preset appends no switch for that key.
The switches of the user stay first. run.py validates the appended switches with the loop that
validates the switches of the command line.
"""
import argparse
import sys

NOT_GIVEN=object()

PRESETS={'race':{
    'vsync':'0',
    'd3d12_debug':'0',
    'submit_draws':1024,
    'drain_overlap':'1',
    'prompt_flip':True,
    'texture_retention':'1',
    'texture_watch':'1',
    'vertex_cache':'1',
    'cpu_surface_fast':'1',
    'cpu_surface_snapshot_fast':'1',
    'surface_prefetch':'1',
    'eager_surface_submit':'1',
    'spurs_kernel_notify':'1',
    'spurs_wait_priority':'1',
    'spurs_marker_wake':'1',
    'spurs_lanes':'6',
    'spu_task_pool':'1',
    'native_owned_jobs':True,
    'jobmod_header_fnv':True,
    'pm_native_services':True,
    'native_policy_pass':True,
    'native_particle_thresholds':'1',
    'native_particle_collisions':'1',
    'native_particle_random':'1',
    'native_vehicle_update':'1',
    'native_particle_kernel':'1',
    'native_visibility_batch':'1',
    'depth_observer':True,
    'native_depth':'1',
}}

# The RSX_ switches of the preset, in table order. The key of a switch is the part before '='.
SWITCHES={'race':('RSX_DEFORM_TARGETS=00A80500','RSX_DEFORM_BUFFER=1','RSX_VP_COMPACT=1')}

BUILD_ADMITTED={
    'native_particle_thresholds':'native_particle_thresholds',
    'native_particle_collisions':'native_particle_collisions',
    'native_particle_random':'native_particle_random',
    'native_vehicle_update':'native_vehicle_update',
    'native_particle_kernel':'native_particle_kernel',
    'native_visibility_batch':'native_visibility_batch',
    'depth_observer':'depth_observer',
    'native_depth':'native_depth_query',
}

# An option that needs another option stays off when that other option stays off.
REQUIRES={'native_depth':'depth_observer'}


def chosen():
    """The name of the preset of the command line of the process, or None."""
    parser=argparse.ArgumentParser(add_help=False)
    parser.add_argument('--preset')
    return parser.parse_known_args(sys.argv[1:])[0].preset


def mark(parser,preset):
    """Gives each option of the preset the sentinel default. Returns the true defaults."""
    defaults={}
    for name in PRESETS[preset]:
        defaults[name]=parser.get_default(name)
        parser.set_defaults(**{name:NOT_GIVEN})
    return defaults


def resolve(args,defaults):
    """Puts each true default back where the sentinel is. Returns the names of the options that
    the command line gives."""
    given=set()
    for name,default in defaults.items():
        if getattr(args,name) is NOT_GIVEN:setattr(args,name,default)
        else:given.add(name)
    return given


def apply(args,given,identity,preset):
    """Set the preset values on `args`; an option in `given` keeps its value. Appends each switch
    of `SWITCHES.get(preset, ())` whose key the command line does not give. Returns the names of
    the preset options that stayed off: their build capability is absent, or their required option
    stayed off. A switch never stays off."""
    stayed_off=[]
    for name,value in PRESETS[preset].items():
        if name in given:continue
        key=BUILD_ADMITTED.get(name)
        if key is not None and identity.get(key) is not True:
            stayed_off.append(name)
            continue
        need=REQUIRES.get(name)
        if need is not None and getattr(args,need) in (False,'0',None):
            stayed_off.append(name)
            continue
        setattr(args,name,value)
    given_keys={switch.partition('=')[0] for switch in args.rsx_switch}
    added=[switch for switch in SWITCHES.get(preset,()) if switch.partition('=')[0] not in given_keys]
    args.rsx_switch=[*args.rsx_switch,*added]
    return stayed_off


# Options of "project.py build --preset race": the build for the launch preset of the same name.
# project.py gives each option the default None (= the command line does not give the option).
BUILD={'race':{
    'optimize':True,'optimize_renderer':True,'optimize_guest':True,'optimize_runtime':True,
    'optimize_native_game':True,'release_crt':True,
    'native_particle_thresholds':True,'native_particle_collisions':True,'native_particle_random':True,
    'native_vehicle_update':True,'native_particle_kernel':True,'native_visibility_batch':True,
    'depth_observer':True,
}}


def mark_build(parser,name):
    """Gives each option of the build preset the default None. Returns the former defaults. Fails
    when the parser has no option of the preset."""
    table=BUILD[name]; former={}
    for action in parser._actions:
        if action.dest in table:
            former[action.dest]=action.default; action.default=None
    if former.keys()!=table.keys(): raise KeyError(f'build preset {name} has no option {sorted(table.keys()-former.keys())}')
    return former


def fill_build(args,name):
    """Sets each option of the build preset that the command line does not give."""
    for option,value in BUILD[name].items():
        if getattr(args,option) is None: setattr(args,option,value)


def unmark_build(args,former):
    """Puts the former default back into each option that the command line does not give."""
    for option,value in former.items():
        if getattr(args,option) is None: setattr(args,option,value)
