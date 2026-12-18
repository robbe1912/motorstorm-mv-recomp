"""Check the vehicle step rate observers (--vehicle-step-log).

Parts:
1. Registration lines of the binding script, the CMake module, the build
   wrapper and the launcher. Mutants change one line.
2. The hook with an inline fixture. The eight lifted functions stand in as
   authored stubs and the fixture owns the clock. The cases cover the [vstep]
   counters, the 30 Hz clock and the [vtraj] trajectory line of
   MS_VEHICLE_TRAJECTORY. With MS_FRAME_TICKS=1, the entry of a frame runs the
   plan of the frame before (issue 333, the lost ticks). Mutants change the
   hook source and the header physics_clock.h.
3. The identity of the eight hooked lifted bodies, and a syntax-only pass of the
   hook with the real generated header. Both need a lifted tree.

Run: python scripts/check_vehicle_step_log.py [--generated <lifted tree>/ppu]
Without --generated, the script uses each lifted tree below build/generated.
No game runs.
"""

import argparse
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import native_game_binding as binding  # noqa: E402

LAUNCHER = ROOT / "scripts/run.py"
HOOK = ROOT / "src/motorstorm/vehicle_step_log.cpp"
UPDATE = ROOT / "src/motorstorm/update_per_tick.cpp"
CMAKE = ROOT / "src/motorstorm/native_world.cmake"
BUILD = ROOT / "scripts/project.py"
SCRIPT = ROOT / "scripts/native_game_binding.py"
VENDOR = ROOT / "vendor/ps3recomp/include"

# (symbol, original, native, sha256 of the lifted body)
FUNCTIONS = (
    ("func_004F0BF0", "game_original_havok_update", "motorstorm_observe_havok_update",
     "2806fc60f3259cf074c07e3594b86e7c7314aca0fe9d1eea14cad8a12269133f"),
    ("func_004F05D0", "game_original_havok_system_update", "motorstorm_observe_havok_system_update",
     "e685eca04f973ceadc1ea44403e2aaa45d560ccc2319b091887a2c85a2aaca38"),
    ("func_008A34BC", "game_original_action_pre_update", "motorstorm_observe_action_pre_update",
     "bd1ba5adabd555690e007f543ea1cd8be17f9453d6209b7664a0fb382a4024f4"),
    ("func_008A3CEC", "game_original_action_post_post_update",
     "motorstorm_observe_action_post_post_update",
     "4d4adb808d7a001c168528b10f1b95274df1c72025b64ee0dbc16e884b18b261"),
    ("func_00655258", "game_original_apply_car_action", "motorstorm_observe_apply_car_action",
     "6821016593f54f09ef57dfe4da0169da1d359fbd44453a97c663b01aa5f6a50a"),
    ("func_00655B2C", "game_original_apply_bike_action", "motorstorm_observe_apply_bike_action",
     "b8a763810be6b30ca011505f1eedd67e87bcc523b908a9db4e9db5fc2a0f504c"),
    ("func_0020AD84", "game_original_chase_update", "motorstorm_observe_chase_update",
     "e75586e7991912a0a3f072a7072f47381470071c9558cb3919e6c9ccc5987f50"),
    ("func_001F3060", "game_original_chase_init", "motorstorm_observe_chase_init",
     "97a0be1ef48aee7b45cbb1e38150d2ef979921dc8ece9f4ba1904976a10dfca9"),
    ("func_00338474", "game_original_apply_damage", "motorstorm_observe_apply_damage",
     "941f9678a037ff2e453c544bcfe9e6503f1752e7c9b622e011b26f328514a23f"),
    ("func_00335058", "game_original_level_damage", "motorstorm_observe_level_damage",
     "e2b76f7a35cdc88883e22a1da481dd97eacbd241d28425817fe1d30ba1deaf1b"),
     ("func_00152DB0", "game_original_kill_driver", "motorstorm_observe_kill_driver",
      "3f883c3c16cc49da8c75bf4cac736e175c8e6968bf248ab84174a59af5c42fa7"),
    ("func_00236920", "game_original_ik_fixup", "motorstorm_observe_ik_fixup",
     "6f50aa20e41dbd329a5ea5b0fba82c1116a6c56b54479a26ed7d2a068c7751bf"),
    ("func_0023D638", "game_original_do_arm_ik", "motorstorm_observe_do_arm_ik",
     "f49bc63b50f610e7f29286b1b3314b3238fea0455c69f0e0b8709da8b08449cc"),
    ("func_0023D070", "game_original_do_foot_ik", "motorstorm_observe_do_foot_ik",
     "ed2f636e765837c2924970ed8b34d59b8f5ec4f575f48d473063a76fb8bb9a4b"),
    ("func_006D73FC", "game_original_hierarchy_get", "motorstorm_observe_hierarchy_get",
     "acd5742ddc79bd1014fc1941ccc1eed1294e06b5bc5becfc4c30851bd05b9dff"),
    ("func_0085BEE0", "game_original_evaluate_hierarchy", "motorstorm_observe_evaluate_hierarchy",
     "5a8a4cbb3f31a711e79ae7d6df9b6ad47b16c19f2e21bdc703157d54bb15a04f"),
    ("func_00237FC4", "game_original_apply_ragdoll", "motorstorm_observe_apply_ragdoll",
     "7b52e7c6ca7103046dac0dfa764aaf14425f6468dbd40a882f023aab65eb8392"),
    ("func_009C140C", "game_original_transform_local_to_world", "motorstorm_observe_transform_local_to_world",
     "f57b870f1bb4487c24ed8335ea07a83b7b335bad6683acb0ae8b7b561a68e075"),
    ("func_004EBD10", "game_original_motorstorm_update", "motorstorm_update_per_tick",
     "ff6e78763c641c9b930b49a9d151a324378547a380704d494f944735f685228c"),
    ("func_002432B0", "game_original_ragdoll_feedback", "motorstorm_observe_ragdoll_feedback",
     "7a9f896bf1e7a9d4cb110230c046c960e5d7b8ee0cd5f7567a7edbce5f582807"),
    ("func_009A02E4", "game_original_drive_to_pose", "motorstorm_observe_drive_to_pose",
     "38680b3d246cffe55b02fe93953033fceeb7d23ead5310b740fb9ec0ba32d7f4"),
    # The ragdoll base of the player rider (issue 333, chain L): see the
    # contracts RAGDOLL_POSE_MODEL_SPACE, RAGDOLL_INSTANCE_POSE_MODEL_SPACE
    # and ANIMATED_UPDATE.
    ("func_009BF690", "game_original_pose_model_space", "motorstorm_observe_pose_model_space",
     "dc1af5cf35d8922b6ae5fae5d3c32f0552ca456c8f9e7688325fa3d6e0320c6a"),
    ("func_009A1F40", "game_original_ragdoll_pose_model_space", "motorstorm_observe_ragdoll_pose_model_space",
     "fdfd86d07125d62929470718d9df6235962f86f5b82ea6f07fa57a760e73692d"),
    ("func_005A6890", "game_original_animated_update", "motorstorm_observe_animated_update",
     "083271465a8daf13722311594da3623bec05436b12ee23ff65af51d45b35d86f"),
)
# The ragdoll drive with the tick as dt (candidate E of issue 333).
DT_FUNCTION = next(entry for entry in FUNCTIONS if entry[1] == "game_original_ragdoll_feedback")
# The ragdoll drive refreshed at each further tick (candidate D form 1).
DRIVE_FUNCTION = next(entry for entry in FUNCTIONS if entry[1] == "game_original_drive_to_pose")
VARIABLE = "MS_VEHICLE_STEP_LOG"
MESSAGE = "MS_VEHICLE_STEP_LOG must be 0 or 1"
TRAJECTORY_VARIABLE = "MS_VEHICLE_TRAJECTORY"

# 1. Launcher lines.
ARGUMENT = "    ap.add_argument('--vehicle-step-log',choices=('0','1'),default='0',"
GUARD = ("    if args.vehicle_step_log != '0':\n"
         "        identity=admitted['build_identity']\n"
         "        if not identity.get('vehicle_step_log') or identity.get('sha256') != admitted['exe_sha256']:\n"
         "            raise SystemExit('Vehicle step log requires a matching --vehicle-step-log "
         "build; no process launched')")
SET = "    env['MS_VEHICLE_STEP_LOG']=args.vehicle_step_log"
RECORD = "    record['environment']['MS_VEHICLE_STEP_LOG'] = env['MS_VEHICLE_STEP_LOG']"
LAUNCHER_MUTANTS = {
    "no-argument": (ARGUMENT, "    # removed\n"),
    "argument-default-one": ("'--vehicle-step-log',choices=('0','1'),default='0',",
                             "'--vehicle-step-log',choices=('0','1'),default='1',"),
    "no-guard": (GUARD, ""),
    "guard-of-another-build": ("identity.get('vehicle_step_log')", "identity.get('frame_time')"),
    "no-set": (SET, ""),
    "set-inherited": (SET, "    env['MS_VEHICLE_STEP_LOG']=os.environ.get('MS_VEHICLE_STEP_LOG','0')"),
    "no-record": (RECORD, ""),
}
# Registration lines of the binding script, the CMake module and the build wrapper.
CMAKE_OPTION = 'option(PORT_VEHICLE_STEP_LOG "Bind the vehicle step rate observers" OFF)'
# Both early returns of the CMake module name the option first.
CMAKE_SKIP = "if(NOT PORT_VEHICLE_STEP_LOG AND NOT PORT_NATIVE_WORLD_TRANSFORMS"
CMAKE_BINDING_OPTION = "        list(APPEND binding_options --vehicle-step-log)"
CMAKE_SOURCE = ('        list(APPEND baseline_sources '
                '"${MOTORSTORM_NATIVE_SOURCE_DIR}/vehicle_step_log.cpp")')
BUILD_OPTION = "b.add_argument('--vehicle-step-log',action='store_true'"
BUILD_REQUEST = ("vehicle_step_log = args.vehicle_step_log and "
                 "hashlib.sha256(c['elf'].read_bytes()).hexdigest() == PRODUCTION.elf_sha256")
BUILD_DEFINE = "f'-DPORT_VEHICLE_STEP_LOG={\"ON\" if vehicle_step_log else \"OFF\"}',"
BUILD_FLAG = "identity['vehicle_step_log']=vehicle_step_log"
BUILD_RECORD = "or args.native_pvs or args.vehicle_step_log or args.depth_observer"
KNOWN = "(*VEHICLE_STEP_OBSERVERS, PRODUCTION, JOB_WAIT"
SCRIPT_OPTION = "parser.add_argument('--vehicle-step-log', action='store_true',"
SCRIPT_SELECT = "        selected.extend(VEHICLE_STEP_OBSERVERS)"
DT_CONTRACT = "VEHICLE_STEP_OBSERVERS += (ARM_RAGDOLL_FEEDBACK,)"
DRIVE_CONTRACT = "VEHICLE_STEP_OBSERVERS += (ARM_DRIVE_TO_POSE,)"
REGISTRATION_MUTANTS = (
    ("cmake option default on", "cmake", (CMAKE_OPTION, CMAKE_OPTION.replace(" OFF)", " ON)"))),
    ("cmake steps skip the option", "cmake", (CMAKE_SKIP, "if(NOT PORT_NATIVE_WORLD_TRANSFORMS")),
    ("cmake without binding option", "cmake", (CMAKE_BINDING_OPTION, "")),
    ("cmake without source", "cmake", (CMAKE_SOURCE, "")),
    ("build without option", "build", (BUILD_OPTION, "b.add_argument('--step-log',action='store_true'")),
    ("build binds any ELF", "build", (BUILD_REQUEST, "vehicle_step_log = args.vehicle_step_log")),
    ("build without define", "build", (BUILD_DEFINE, "")),
    ("build without identity flag", "build", (BUILD_FLAG, "")),
    ("build without binding record", "build",
     (BUILD_RECORD, "or args.native_pvs or args.depth_observer")),
    ("binding not known", "script", (KNOWN, "(*VEHICLE_STEP_PRE_UPDATE, PRODUCTION, JOB_WAIT")),
    ("binding without option", "script", (SCRIPT_OPTION, "")),
    ("binding never selected", "script", (SCRIPT_SELECT, "")),
    # The ragdoll drive refreshed at each further tick (candidate D form 1 of issue 333).
    ("tick drive contract missing", "script", (DRIVE_CONTRACT, "")),
    ("tick drive contract after the entry", "script",
     (DRIVE_CONTRACT, ""), ("    main()", "    main()\n" + DRIVE_CONTRACT)),
    ("tick drive contract with another body sha", "script",
     ("    '38680b3d246cffe55b02fe93953033fceeb7d23ead5310b740fb9ec0ba32d7f4',\n    'func_009A02E4',",
      "    '38680b3d246cffe55b02fe93953033fceeb7d23ead5310b740fb9ec0ba32d7f5',\n    'func_009A02E4',")),
    ("tick drive hook without original", "hook", (f"void {DRIVE_FUNCTION[1]}(ppu_context*);", "")),
    ("tick drive hook with another entry", "hook", (f"void {DRIVE_FUNCTION[2]}(ppu_context* context) {{",
                                              "void motorstorm_count_drive_to_pose(ppu_context* context) {")),
    # The ragdoll drive with the tick as dt (candidate E of issue 333).
    ("ragdoll dt contract missing", "script", (DT_CONTRACT, "")),
    ("ragdoll dt contract after the entry", "script",
     (DT_CONTRACT, ""), ("    main()", "    main()\n" + DT_CONTRACT)),
    ("ragdoll dt contract with another body sha", "script",
     ("    '7a9f896bf1e7a9d4cb110230c046c960e5d7b8ee0cd5f7567a7edbce5f582807',\n    'func_002432B0',",
      "    '7a9f896bf1e7a9d4cb110230c046c960e5d7b8ee0cd5f7567a7edbce5f582808',\n    'func_002432B0',")),
    ("ragdoll dt hook without original", "hook", (f"void {DT_FUNCTION[1]}(ppu_context*);", "")),
    ("ragdoll dt hook with another entry", "hook", (f"void {DT_FUNCTION[2]}(ppu_context* context) {{",
                                              "void motorstorm_count_ragdoll_feedback(ppu_context* context) {")),
    ("hook without original", "hook", (f"void {FUNCTIONS[2][1]}(ppu_context*);", "")),
    ("hook with another entry", "hook", (f"void {FUNCTIONS[2][2]}(ppu_context* context) {{",
                                     "void motorstorm_count_pre_updates(ppu_context* context) {")),
)


def audit_launcher(text):
    """Each launcher line occurs once."""
    for name, line in (("argument", ARGUMENT), ("build guard", GUARD), ("set", SET),
                       ("record", RECORD)):
        assert text.count(line) == 1, f"{name} occurs {text.count(line)} times"


def audit_registration(cmake, build, script, hook):
    """Each registration line occurs once. Both early returns of the CMake module
    know the option. The contracts keep their identity."""
    for name, text, line in (
        ("cmake option", cmake, CMAKE_OPTION),
        ("cmake binding option", cmake, CMAKE_BINDING_OPTION),
        ("cmake source", cmake, CMAKE_SOURCE),
        ("build option", build, BUILD_OPTION),
        ("build request", build, BUILD_REQUEST),
        ("build define", build, BUILD_DEFINE),
        ("build flag", build, BUILD_FLAG),
        ("build record", build, BUILD_RECORD),
        ("binding known list", script, KNOWN),
        ("binding option", script, SCRIPT_OPTION),
        ("binding select", script, SCRIPT_SELECT),
    ):
        assert text.count(line) == 1, f"{name} occurs {text.count(line)} times"
    assert cmake.count(CMAKE_SKIP) == 2, f"cmake early returns: {cmake.count(CMAKE_SKIP)}"
    # The contract of the ragdoll drive with the tick as dt stands once, with
    # its body sha, before the program entry.
    assert script.count(DT_CONTRACT) == 1, f"ragdoll dt contract occurs {script.count(DT_CONTRACT)} times"
    _symbol, original, native, sha = DT_FUNCTION
    body = f"    '{sha}',\n    'func_002432B0', '{original}', '{native}')"
    assert script.count(body) == 1, "Reference body identity changed: ragdoll dt contract"
    assert script.find(DT_CONTRACT) < script.find("if __name__ == '__main__':"), \
        "ragdoll dt contract stands after the program entry"
    # The contract of the drive refreshed at each further tick stands once,
    # with its body sha, before the program entry.
    assert script.count(DRIVE_CONTRACT) == 1, f"tick drive contract occurs {script.count(DRIVE_CONTRACT)} times"
    _symbol, original, native, sha = DRIVE_FUNCTION
    body = f"    '{sha}',\n    'func_009A02E4', '{original}', '{native}')"
    assert script.count(body) == 1, "Reference body identity changed: tick drive contract"
    assert script.find(DRIVE_CONTRACT) < script.find("if __name__ == '__main__':"), \
        "tick drive contract stands after the program entry"
    observers = binding.VEHICLE_STEP_OBSERVERS
    assert tuple((c.symbol, c.original, c.native, c.body_sha256, c.elf_sha256)
                 for c in observers) == tuple(f + (binding.PRODUCTION.elf_sha256,) for f in FUNCTIONS)
    for _symbol, original, native, _sha in FUNCTIONS:
        # The hook of the game update per tick stands in its own module.
        text = UPDATE.read_text(encoding="utf-8") if native == "motorstorm_update_per_tick" else hook
        extra = {"game_original_havok_update": ", float tick_seconds",
                 "game_original_chase_update": ", unsigned chase_ticks, const physics_clock::ChaseInput* past",
                 "game_original_motorstorm_update": " context"}.get(original, "")
        # The hook of the game update per tick gets f1 of the call as dt.
        native_extra = {"motorstorm_update_per_tick": ", float dt"}.get(native, "")
        assert text.count(f"void {original}(ppu_context*{extra});") == 1, original
        assert text.count(f"void {native}(ppu_context* context{native_extra}) {{") == 1, native


def changed(text, replacements):
    for before, after in replacements:
        assert before in text, before
        text = text.replace(before, after)
    return text


def rejects(texts, audit, mutants):
    """Each mutant must fail the audit. The function returns the names of the
    rejected mutants."""
    names = []
    for name, key, *replacements in mutants:
        pairs = replacements if isinstance(replacements[0], tuple) else [tuple(replacements)]
        mutant = dict(texts)
        mutant[key] = changed(texts[key], pairs)
        assert mutant[key] != texts[key], name
        try:
            audit(mutant)
        except AssertionError:
            names.append(name)
        else:
            raise AssertionError(f"mutant survived: {name}")
    return names


# 2. The hook with the fixture.
HEADER = ("#pragma once\n#include <cstdint>\n"
          "struct Vector { float lanes[4]{}; };\n"
          "struct ppu_context { std::uint64_t gpr[32]{}; double fpr[32]{}; std::uint64_t lr{}; Vector vr[32]{}; };\n"
          "extern unsigned char* vm_base;\n"
          "std::uint32_t vm_read32(std::uint64_t address);\n"
          "std::uint64_t vm_read64(std::uint64_t address);\n"
          "std::uint8_t vm_read8(std::uint64_t address);\n"
          "void vm_write32(std::uint64_t address, std::uint32_t value);\n"
          "void vm_write64(std::uint64_t address, std::uint64_t value);\n")
FIXTURE = r'''#include "ppu_recomp.h"
#include "physics_clock.h"
#include "character_tick.h"
#include "transform_jobs.h"
#include <chrono>
#include <cstdint>
#include <cstring>

#include <cstdio>
#include <cstdlib>
#include <exception>

void motorstorm_observe_havok_update(ppu_context*);
void motorstorm_observe_havok_system_update(ppu_context*);
void motorstorm_observe_action_pre_update(ppu_context*);
void motorstorm_observe_action_post_post_update(ppu_context*);
void motorstorm_observe_apply_car_action(ppu_context*);
void motorstorm_observe_apply_bike_action(ppu_context*);
void motorstorm_observe_chase_update(ppu_context*);
void motorstorm_observe_chase_init(ppu_context*);
void motorstorm_observe_ik_fixup(ppu_context*);
void motorstorm_observe_do_arm_ik(ppu_context*);
void motorstorm_observe_do_foot_ik(ppu_context*);
void motorstorm_observe_hierarchy_get(ppu_context*);
void motorstorm_observe_evaluate_hierarchy(ppu_context*);
void motorstorm_observe_apply_ragdoll(ppu_context*);
void motorstorm_observe_transform_local_to_world(ppu_context*);
void motorstorm_observe_ragdoll_feedback(ppu_context*);
void motorstorm_observe_drive_to_pose(ppu_context*);
void motorstorm_observe_pose_model_space(ppu_context*);
void motorstorm_observe_ragdoll_pose_model_space(ppu_context*);
void motorstorm_observe_animated_update(ppu_context*);
void riderOf(std::uint32_t self);

namespace {
// One VehicleAction. The lifted applyActionPreUpdate writes the count at +0x0C.
std::uint32_t action[16];
// Calls of each lifted function: update, step, pre, velocity, car, bike.
int calls[6];
// Reads through vm_read32.
int reads;
// The count and unit that the stand-in of applyActionPreUpdate writes.
std::uint32_t pending;
std::uint32_t pendingUnit;
// The clock of the fixture: 400 ms for each call.
std::chrono::steady_clock::duration fixtureClock{};

// Events of one frame: steps, velocities, car and bike calls, then the
// (argument, count) pairs of applyActionPreUpdate. A negative argument ends
// the pairs.
struct Frame { int steps, velocities, cars, bikes; const double* dt; const int* count; };
const double a[] = {0.0167, 0.0167, 0.00813, -1.0};
const int an[] = {9, 9, 4};
const double b[] = {0.0086, 0.0085, -1.0};
const int bn[] = {5, 5};
const double d[] = {0.0167, -1.0};
const int dn[] = {12};
const Frame frames[] = {{1, 3, 2, 1, a, an}, {3, 2, 0, 2, b, bn}, {0, 0, 0, 0, nullptr, nullptr},
                        {9, 1, 0, 0, d, dn}, {1, 3, 2, 1, a, an}, {1, 3, 2, 1, a, an},
                        {3, 2, 0, 2, b, bn}};
// The frame that game_original_havok_update plays.
const Frame* current;
std::int64_t delta;
std::uint64_t sample = 10000000;
float rate = 1;
bool paused;
double integrated;
int ticks;
// The model of `previous` of physics_clock: the tick count of the plan of the
// last frame. The entry of a frame runs it. A pause drops it.
unsigned carried = 0;
// The guest memory of the trajectory test: g_pGameVehicleSystem at 0x3000, the
// race manager at 0x4000, the actions at 0x5000, the vehicle states at 0x6000
// and the bodies at 0x7000. Only the trajectory test maps it: the other tests
// stop on a read of this range.
std::uint32_t guest[0xC000 / 4];
bool guestMapped;
// The ragdoll base of the player rider (MS_VEHICLE_STEP_FIXTURE_TEST=ragdiag
// and =ragdiagarms). ragdiagOn: the test runs. ragdiagRound counts the
// ApplyRagdoll calls of the rider; each round writes its two base matrices.
// ragdiagForeign is 10 while a stand-in answers a call that is not one of the
// two calls of DoRagdollFeedback: its bones differ.
int ragdiagOn = 0, ragdiagRound = 0, ragdiagForeign = 0;
// The characters whose IKFixUp runs inside each world step of the stand-in
// of HavokUpdate. In the game, Character::Update 0x238814 runs inside
// HavokUpdate on the thread of the entry, before the tick line.
std::uint32_t stepRiders[8] = {};
unsigned stepRiderCount = 0;
void put(std::uint64_t address, std::uint32_t value) { guest[address / 4] = value; }
void putFloat(std::uint64_t address, float value) {
    std::uint32_t bits;
    std::memcpy(&bits, &value, sizeof(bits));
    put(address, bits);
}
}

unsigned char* vm_base = reinterpret_cast<unsigned char*>(guest);
constexpr unsigned chassis = 0xA000;
int views, boost, fov;
int updates;
float lastVelocity;
void vm_write32(unsigned offset, float value) {
    if (!offset) {
        ++updates;
        lastVelocity = value;
    } else if (value != lastVelocity + offset) {
        std::abort();
    }
}
// The hook writes the blend weight of the ragdoll through the real signature.
void vm_write32(std::uint64_t address, std::uint32_t value) { guest[address / 4] = value; }
// The extra call of the drive writes the back chain of its frame (8 bytes).
void vm_write64(std::uint64_t address, std::uint64_t value) {
    guest[address / 4] = static_cast<std::uint32_t>(value);
    guest[address / 4 + 1] = static_cast<std::uint32_t>(value >> 32);
}

// The chase body reads four fields of the chassis. Each tick writes them.
// The views start with the values of the last tick: with one clock for all,
// the entry of the first view frame runs no tick.
void writeChaseFields() {
    putFloat(chassis + 0x10, static_cast<float>(ticks));
    putFloat(chassis + 0x20, static_cast<float>(ticks + 1));
    putFloat(chassis + 0xD0, static_cast<float>(ticks + 2));
    putFloat(chassis + 0x100, static_cast<float>(ticks + 3));
}

// The stand-ins of the six physics functions count the calls. The stand-in of
// HavokUpdate plays the events of the frame. r3 and f1 are volatile: the
// stand-in of applyActionPreUpdate clears them, as a real callee can.
void game_original_havok_update(ppu_context* ctx, float seconds) {
    if (!current) {
        if (ctx->gpr[3] != 123 || !(seconds > 0 && seconds < .033334f)) std::abort();
        integrated += seconds;
        ++ticks;
        if (guestMapped) writeChaseFields();
        motorstorm_observe_havok_system_update(ctx);
        for (unsigned i = 0; i != stepRiderCount; ++i) riderOf(stepRiders[i]);
        ctx->gpr[3] = 0;
        return;
    }
    if (seconds != 0) std::abort();
    calls[0] += 1;
    for (int index = 0; index != current->steps; index += 1) {
        ppu_context context{};
        motorstorm_observe_havok_system_update(&context);
    }
    for (int index = 0; current->dt && current->dt[index] >= 0.0; index += 1) {
        ppu_context context{};
        context.gpr[3] = reinterpret_cast<std::uint64_t>(action);
        context.fpr[1] = current->dt[index];
        pending = static_cast<std::uint32_t>(current->count[index]);
        const float unit = static_cast<float>(current->dt[index] / static_cast<double>(current->count[index]));
        std::memcpy(&pendingUnit, &unit, sizeof(pendingUnit));
        motorstorm_observe_action_pre_update(&context);
    }
    for (int index = 0; index != current->velocities; index += 1) {
        ppu_context context{};
        motorstorm_observe_action_post_post_update(&context);
    }
    for (int index = 0; index != current->cars; index += 1) {
        ppu_context context{};
        motorstorm_observe_apply_car_action(&context);
    }
    for (int index = 0; index != current->bikes; index += 1) {
        ppu_context context{};
        motorstorm_observe_apply_bike_action(&context);
    }
}
void game_original_havok_system_update(ppu_context*) { calls[1] += 1; }
void game_original_action_pre_update(ppu_context* context) {
    calls[2] += 1;
    action[3] = pending;
    action[4] = pendingUnit;
    context->gpr[3] = 0;
    context->fpr[1] = 0.0;
}
void game_original_action_post_post_update(ppu_context*) { calls[3] += 1; }
void game_original_apply_car_action(ppu_context*) { calls[4] += 1; }
void game_original_apply_bike_action(ppu_context*) { calls[5] += 1; }

void game_original_chase_init(ppu_context* ctx) {
    if (ctx->gpr[3] != 0x8000 || ctx->fpr[13] != 235.5 || ctx->fpr[0] != 200) std::abort();
    ctx->gpr[3] = ctx->lr = 0;
    ctx->fpr[13] = ctx->fpr[0] = 0;
}
// The renamed bodies of the rider release observers. The fixture does not
// call the observers.
void game_original_apply_damage(ppu_context*) {}
void game_original_level_damage(ppu_context*) {}
void game_original_kill_driver(ppu_context*) {}
void ppu_vldf4(Vector* v, float* values) { std::memcpy(values, v->lanes, sizeof(v->lanes)); }
void ppu_vstf4(Vector* v, const float* values) { std::memcpy(v->lanes, values, sizeof(v->lanes)); }
void ppu_vx_madd(Vector* dst, Vector* a, Vector* b, Vector* c) {
    for (int i = 0; i < 4; ++i) dst->lanes[i] = a->lanes[i] * c->lanes[i] + b->lanes[i];
}
void func_0020AD84(ppu_context* ctx) {
    // The camera uses a different value from each field of the same tick.
    // A historical pass can change the filter but cannot present a view.
    if (ctx->gpr[5] == 42) {
        if (ctx->gpr[3] != 0x8000 || ctx->gpr[4] != 0x00F0C104 || ctx->lr != 99) std::abort();
        goto loc_0020AE4C;
loc_0020AE4C:
        std::memcpy(&ctx->vr[0], vm_base + chassis + 0x10, 16);
        if (lastVelocity && ctx->vr[0].lanes[0] != lastVelocity + 1) std::abort();
        goto loc_0020AEDC;
loc_0020AEDC:
        ctx->fpr[0] = ctx->vr[0].lanes[0];
        goto loc_0020AEE4;
loc_0020AEE4:
        vm_write32(0, ctx->vr[0].lanes[0]);
        goto loc_0020AE70;
loc_0020AE70:
        std::memcpy(&ctx->vr[0], vm_base + chassis + 0x20, 16);
        goto loc_0020AF28;
loc_0020AF28:
        vm_write32(1, ctx->vr[0].lanes[0]);
        goto loc_0020BB64;
loc_0020BB64:
        ++boost;
        goto loc_0020BC3C;
loc_0020BC3C:
        ctx->gpr[6] = 1;
        goto loc_0020BD7C;
loc_0020BD7C:
        ++fov;
loc_0020AFD4:
        if (!ctx->gpr[6]) std::abort();
        goto loc_0020B2CC;
loc_0020B2CC:
        std::memcpy(&ctx->vr[9], vm_base + chassis + 0xD0, 16);
        goto loc_0020AF34;
loc_0020AF34:
        vm_write32(2, ctx->vr[9].lanes[0]);
        goto loc_0020B3A8;
loc_0020B3A8:
        { auto bits = vm_read32(chassis + 0x100); float v; std::memcpy(&v, &bits, 4); ctx->fpr[0] = v; }
        goto loc_0020B1C4;
loc_0020B1C4:
        vm_write32(3, static_cast<float>(ctx->fpr[0]));
        goto loc_0020B1D4;
loc_0020B1D4:
        vm_write32(1, ctx->vr[0].lanes[0]);
        goto loc_0020B290;
loc_0020B290:
        vm_write32(2, ctx->vr[9].lanes[0]);
        goto loc_0020B34C;
loc_0020B34C:
        vm_write32(3, static_cast<float>(ctx->fpr[0]));
        goto loc_0020B398;
loc_0020B398:
        if (ctx->vr[11].lanes[0] > 200) goto loc_0020B97C;
        goto loc_0020B488;
loc_0020B488:
        vm_write32(1, ctx->vr[0].lanes[0]);
        goto loc_0020B494;
loc_0020B494:
        vm_write32(2, ctx->vr[9].lanes[0]);
        goto loc_0020B4AC;
loc_0020B4AC:
        vm_write32(3, static_cast<float>(ctx->fpr[0]));
        goto loc_0020B514;
loc_0020B514:
        vm_write32(1, ctx->vr[0].lanes[0]);
        ++views;
loc_0020B7AC:
        ctx->gpr[3] = ctx->gpr[4] = ctx->gpr[5] = ctx->lr = 0;
        return;
loc_0020B97C:
        std::abort();
    }
    ppu_vx_madd(&ctx->vr[11], &ctx->vr[11], &ctx->vr[31], &ctx->vr[7]);
    if (!ctx->lr) {
        if (ctx->vr[11].lanes[0] > 200) ctx->gpr[5] = 1;
        return;
    }
    if (ctx->gpr[4] != 0x00F0C104) std::abort();
    ctx->fpr[13] = 235.5;
    ctx->fpr[0] = 200;
    motorstorm_observe_chase_init(ctx);
    if (ctx->gpr[3] || ctx->lr || ctx->fpr[13] || ctx->fpr[0]) std::abort();
    ctx->gpr[4] = 0;
    putFloat(0x8390, 1.5f);
    putFloat(0x8394, -2.0f);
    putFloat(0x8398, 3.5f);
    putFloat(0x83D0, -4.25f);
    putFloat(0x83D4, 5.0f);
    putFloat(0x83D8, 6.125f);
    // The look target of the first frame. The [vcamf] line prints it at the
    // first chase call of the next frame.
    putFloat(0x83C0, 7.25f);
    putFloat(0x83C4, -8.5f);
    putFloat(0x83C8, 9.125f);
}
// `skipped`: with one clock for all, the call sits in a present that ran no
// tick. The wrapper returns at once and leaves the registers.
void chase(unsigned caller, bool skipped = false) {
    ppu_context ctx{};
    ctx.gpr[3] = 0x8000;
    ctx.gpr[4] = 0x00F0C104;
    ctx.lr = caller;
    motorstorm_observe_chase_update(&ctx);
    // The body clears r4.
    if (ctx.gpr[4] != (skipped ? 0x00F0C104u : 0u)) std::abort();
}

std::uint32_t vm_read32(std::uint64_t address) {
    if (address == 0x19C8) return 0x200;
    if (address == 0x200 || address == 0x1068) return 0x1000;
    if (address == 0x1014) {
        std::uint32_t bits;
        std::memcpy(&bits, &rate, sizeof(bits));
        return bits;
    }
    // The entries of the global offset table of HavokUpdate.
    if (address == 0x19BC) return 0x204;
    if (address == static_cast<std::uint64_t>(-0x6178)) return 0x208;
    // The step mode of the time mode, the flag object of HavokUpdate (TOC +
    // 0x1A0C) and the time scale (TOC + 0x3FD8, 1e-6f) of the [vskip] line.
    if (address == 0x101C) return 0;
    // The object of g_pCamera is absent: the [vcamf] line has no basis.
    if (address == 0x10138E10) return 0;
    if (address == 0x1A0C) return 0x5000;
    if (address == 0x3FD8) return 0x358637BD;
    if (guestMapped && address == 0x204) return 0x3000;
    if (guestMapped && address == 0x208) return 0x4000;
    if (guestMapped && address >= 0x3000u && address < 0xC000u) return guest[address / 4];
    const std::uint64_t base = reinterpret_cast<std::uint64_t>(action);
    if (address == base + 0x0C) {
        reads += 1;
        return action[3];
    }
    if (address == base + 0x10) {
        reads += 1;
        return action[4];
    }
    std::fprintf(stderr, "FIXTURE bad read %llx\n", static_cast<unsigned long long>(address));
    std::abort();
}

std::uint64_t vm_read64(std::uint64_t address) {
    if (address == 0x1050) return sample;
    // The fixed step of the time mode, in microseconds.
    if (address == 0x1000) return 33333;
    // The back chain of the scratch frame of a ragdoll diagnostic.
    if (ragdiagOn && guestMapped && address >= 0x3000u && address < 0xC000u)
        return static_cast<std::uint64_t>(guest[address / 4]) |
               static_cast<std::uint64_t>(guest[address / 4 + 1]) << 32;
    if (address != 0x1060) std::abort();
    return delta;
}
// 1 while the test of the ragdoll feedback per tick runs: its bytes are exact.
int perTickRound = 0;

std::uint8_t vm_read8(std::uint64_t address) {
    if (address == 0x106C) return paused;
    // The flag byte of HavokUpdate is not 0: the branch with one step.
    if (perTickRound && guestMapped && address >= 0x4000u && address < 0x5000u)
        return static_cast<std::uint8_t>(guest[address / 4] >> (8 * (address & 3)));
    if (address == 0x5000) return 1;
    if (guestMapped && address >= 0x3000u && address < 0xC000u)
        return static_cast<std::uint8_t>(guest[address / 4] & 0xFF);
    std::abort();
}

// The frame wrapper of frame_time.cpp plans the frame with the time rate that
// produced the step of T1. Timer::Step then gives T1 the time of the plan.
// With MS_FRAME_TICKS=1 the fixture does the same. Timer::Step runs after the
// present, so the game reads the step of T1 of the frame before. The hook
// must run exactly the ticks of the plan of the frame before: the entry of a
// frame does not take the plan of its own frame. With MS_FRAME_TICKS=0 the
// hook owns the accumulator and reads the step of T1.
// The stack pointer of the entry context of advance. The test ardrive sets
// it: the extra call of the drive writes its transform below the stack
// pointer of the entry.
std::uint64_t advanceStack = 0;
void advance(std::int64_t wallUs, double stepRate = 0, double frameSeconds = 0) {
    const double produced = stepRate ? stepRate : rate;
    const int before = ticks;
    ppu_context ctx{};
    ctx.gpr[1] = advanceStack;
    ctx.gpr[3] = 123;
    ctx.fpr[1] = frameSeconds;
    if (physics_clock::wholeTickFrames()) {
        const auto plan = physics_clock::planFrame(wallUs, produced);
        const auto step = static_cast<std::int64_t>(static_cast<double>(plan.frameUs) * produced);
        sample += step;
        delta = step;
        const unsigned expected = carried;
        carried = paused ? 0 : plan.ticks;
        motorstorm_observe_havok_update(&ctx);
        // A pause drops the plan of the frame and the plan of the frame before.
        if (!paused && ticks - before != static_cast<int>(expected)) std::abort();
        return;
    }
    sample += wallUs;
    delta = static_cast<std::int64_t>(static_cast<double>(wallUs) * produced);
    motorstorm_observe_havok_update(&ctx);
}
void motion(unsigned vehicle, float forward, float expected) {
    ppu_context ctx{};
    ctx.gpr[3] = 0x8000;
    ctx.gpr[4] = vehicle;
    ctx.vr[11] = {{forward, -forward, 0, 0}};
    ctx.vr[7] = {{60, 60, 60, 60}};
    motorstorm_observe_chase_update(&ctx);
    if (ctx.vr[11].lanes[0] != expected || ctx.vr[11].lanes[1] != -expected ||
        ctx.gpr[5] != static_cast<unsigned>(expected > 200)) std::abort();
}
// A chase call in a present without a tick, with one clock for all: the body
// does not run, so the registers of the body keep their values.
void noMotion(unsigned vehicle) {
    ppu_context ctx{};
    ctx.gpr[3] = 0x8000;
    ctx.gpr[4] = vehicle;
    ctx.vr[11] = {{4, -4, 0, 0}};
    ctx.vr[7] = {{60, 60, 60, 60}};
    motorstorm_observe_chase_update(&ctx);
    if (ctx.vr[11].lanes[0] != 4 || ctx.vr[11].lanes[1] != -4 || ctx.gpr[5] != 0) std::abort();
}
void clockTest() {
    // No guest camera memory mapped when tracing is off. With one clock for
    // all, no Havok entry ran before this call: the present holds no tick.
    chase(0x20B998, physics_clock::wholeTickFrames());
    // With one clock for all, the entry of each frame runs the plan of the
    // frame before: the first frame of a loop runs nothing, and a frame
    // without a tick at the end of a loop runs the plan of the last frame.
    // With the measured step, each frame runs its own time at once.
    const bool planned = physics_clock::wholeTickFrames();
    const int rates[] = {5, 30, 60, 5};
    for (int fps : rates) {
        int last = 0;
        for (int i = 1; i <= fps; ++i) {
            const int before = ticks;
            const int count = i * 30 / fps - (i - 1) * 30 / fps;
            advance(i * 1000000 / fps - (i - 1) * 1000000 / fps);
            if (ticks - before != (planned ? last : count)) std::abort();
            last = count;
        }
        if (planned) advance(0);
        if (ticks != 30 || calls[1] != 30 || integrated < .99999 || integrated > 1.00001)
            std::abort();
        ticks = calls[1] = 0;
        integrated = 0;
    }
    rate = .2f;
    for (int fps : rates) {
        for (int i = 1; i <= fps; ++i) {
            advance(i * 1000000 / fps - (i - 1) * 1000000 / fps);
            if (ticks != (planned ? i - 1 : i) * 30 / fps) std::abort();
        }
        if (planned) advance(0);
        if (ticks != 30 || integrated < .199999 || integrated > .200001) std::abort();
        ticks = 0;
        integrated = 0;
    }
    // Change the mode after the timer step, before the next world update.
    // The frame plans three ticks at the rate .2.
    rate = 1;
    advance(100000, .2f);
    sample += 500000; // No world updates while the scene changes.
    // With the measured step, the three ticks ran in their frame. With one
    // clock for all, the entry of this frame runs them with the rate of
    // their plan.
    advance(30000);
    if (ticks != 3 || integrated < .019999 || integrated > .020001) std::abort();
    ticks = 0;
    integrated = 0;
    if (planned) {
        advance(100000); // The plan of three ticks of this frame is pending at the pause.
        if (ticks || integrated) std::abort();
    }
    paused = true;
    advance(200000);
    paused = false;
    advance(10000);
    if (ticks) std::abort(); // The pause dropped the plan of the frame before it.
    rate = .2f;
    advance(100000);
    advance(0); // With one clock for all, this entry runs the three ticks at the rate .2.
    if (ticks != 3 || integrated < .02799 || integrated > .02801) std::abort();
    rate = 1;
    advance(20000);
    advance(500000);
    advance(13334); // With one clock for all, this entry runs the eight ticks of the frame before.
    advance(0);
    if (ticks != 12) std::abort();
    advance(33334);
    // The chase calls come at the end of consecutive frames. The frames run
    // 1, 3, 6, 6, 3, 3, 3, 0, 3 and 0 ticks. With one clock for all, a frame
    // runs the plan of the frame before: the frame times move one frame up.
    const std::int64_t chaseFrames[] = {planned ? 100000 : 33334, planned ? 200000 : 100000,
                                        200000, planned ? 100000 : 200000, 100000, 100000,
                                        planned ? 0 : 100000, planned ? 100000 : 0,
                                        planned ? 10000 : 100000, 0};
    advance(chaseFrames[0]);
    // With both steps the entry of this frame ran one tick: the chase body
    // runs. No last chase call exists after the pause, so the span is 1.
    motion(1, 1, 60);
    advance(chaseFrames[1]);
    // The entry ran the three ticks of the frame before with both steps: the
    // span is 3.
    motion(1, 3.5f, 70);
    advance(chaseFrames[2]);
    motion(1, 6, 60);
    advance(chaseFrames[3]);
    motion(1, 40, 400); // A large discontinuity still resets the camera.
    advance(chaseFrames[4]);
    motion(2, 4, 240); // New target.
    advance(chaseFrames[5]);
    advance(chaseFrames[6]);
    motion(2, 4, 240); // No chase call in the previous frame.
    advance(chaseFrames[7]);
    advance(chaseFrames[8]);
    motion(2, 4, 240); // Pause.
    advance(chaseFrames[9]);
    // No tick: with one clock for all, the chase body does not run.
    if (planned) noMotion(2); else motion(2, 4, 240);
    guestMapped = true;
    writeChaseFields();
    put(0x3000 + 5 * 0x58 + 0x0C, chassis);
    put(0x3000 + 5 * 0x58 + 0x10, 1);
    put(0x3000 + 5 * 0x58 + 0x18, 0x00F0C104);
    auto view = [](int us, int expected, bool cut = false) {
        advance(us);
        const int before = updates, shown = views;
        ppu_context ctx{};
        ctx.gpr[3] = 0x8000;
        ctx.gpr[4] = 0x00F0C104;
        ctx.gpr[5] = 42;
        ctx.lr = 99;
        put(0x86C4, cut);
        if (expected <= 1) lastVelocity = 0;
        if (!expected) ctx.vr[11].lanes[0] = 201;
        motorstorm_observe_chase_update(&ctx);
        // With one clock for all, a present without a tick runs no chase body.
        const int bodies = physics_clock::wholeTickFrames() && !expected ? 0 : 1;
        if (updates - before != expected || views != shown + bodies || boost != views || fov != views ||
            (expected && lastVelocity != ticks)) std::abort();
    };
    // The views start from a new clock. A pause resets the clock of the hook
    // (MS_FRAME_TICKS=0) and the clock of the plan (MS_FRAME_TICKS=1). A frame
    // without time resets only the first. The view of a frame sees the ticks
    // of its frame with the measured step. With one clock for all, it sees
    // the ticks that the entry of the frame ran: the plan of the frame
    // before. The frames plan 1, 6, 0, 1, 8, 6 and 6 ticks. The pause leaves
    // no last chase call. With one clock for all, the first view after it
    // runs no chase body: its present ran no tick. A view with 0 runs no
    // body, and the next view sees a span of 1.
    paused = true;
    advance(0);
    paused = false;
    advance(0);
    const int measured[] = {1, 6, 0, 1, 8, 1, 1}, entered[] = {0, 1, 6, 0, 1, 1, 1};
    const int* seen = planned ? entered : measured;
    view(33334, seen[0]);
    view(200000, seen[1]);
    view(16666, seen[2]);
    view(16667, seen[3]);
    view(266666, seen[4]);
    view(200000, seen[5], true);
    put(0x3000 + 5 * 0x58 + 0x10, 0);
    view(200000, seen[6]);
    std::puts("clock ok");
}

// Two vehicles with a body: a car in slot 0 and the bike of the player in
// slot 5. Slot 1 is inactive and keeps the action of slot 0, slot 7 is active
// without an action and slot 12 has an action without a body. Each value of
// the bodies is exact in binary, so each runtime prints the same text. Frame
// 1 holds steps 1 to 3. Frame 2 has no tick. Frame 3 holds step 4. With one
// clock for all, frame 2 holds steps 1 to 3 and frame 4 holds step 4.
void trajectoryTest() {
    const std::uint64_t system = 0x3000, car = 0x7000, bike = 0x7200;
    put(system + 0x08, 0x6000);
    put(system + 0x10, 1);
    put(system + 0x14, 0x5000);
    put(system + 0x18, 0x00F0C0FF);
    put(system + 0x58 + 0x14, 0x5000);
    put(system + 5 * 0x58 + 0x08, 0x6004);
    put(system + 5 * 0x58 + 0x10, 1);
    put(system + 5 * 0x58 + 0x14, 0x5100);
    put(system + 5 * 0x58 + 0x18, 0x00F0C104);
    put(system + 7 * 0x58 + 0x10, 1);
    put(system + 12 * 0x58 + 0x10, 1);
    put(system + 12 * 0x58 + 0x14, 0x5200);
    put(0x5000 + 0x08, static_cast<std::uint32_t>(car));
    put(0x5100 + 0x08, static_cast<std::uint32_t>(bike));
    put(0x6000, 2);
    put(0x6004, 1);
    // Position, the columns X, Y and Z of the rotation, linear velocity and
    // angular velocity of each body.
    const float carState[] = {1.5f, -2.25f, 300.125f, 1, 0, 0, 0, 1, 0, 0, 0, 1,
                              .5f, -.25f, 12.75f, .125f, -.5f, 2.5f};
    const float bikeState[] = {-40.75f, 3.5f, -1200.5f, 0, 0, 1, 0, 1, 0, -1, 0, 0,
                               1.25f, .75f, -8.5f, -.75f, .625f, -1.125f};
    for (std::uint64_t i = 0; i != 3; ++i) {
        putFloat(car + 0xE0 + 4 * i, carState[i]);
        putFloat(bike + 0xE0 + 4 * i, bikeState[i]);
        putFloat(car + 0x180 + 4 * i, carState[12 + i]);
        putFloat(bike + 0x180 + 4 * i, bikeState[12 + i]);
        putFloat(car + 0x190 + 4 * i, carState[15 + i]);
        putFloat(bike + 0x190 + 4 * i, bikeState[15 + i]);
        for (std::uint64_t column = 0; column != 3; ++column) {
            putFloat(car + 0xB0 + 0x10 * column + 4 * i, carState[3 + 3 * column + i]);
            putFloat(bike + 0xB0 + 0x10 * column + 4 * i, bikeState[3 + 3 * column + i]);
        }
    }
    // Two drivers. The player is the second.
    put(0x4000 + 4, 2);
    put(0x4000 + 0x66E0, 1);
    put(0x4000 + 0x10 + 0x450 + 0x7C, 0x00F0C104);
    put(0x801C, 0x9000);
    put(0x91C4, 17);
    guestMapped = true;
    advance(100000);
    // With one clock for all, the entry of frame 1 has no previous plan: the
    // chase call of frame 1 returns at once.
    chase(0x20B998, physics_clock::wholeTickFrames());
    advance(10000);
    chase(0x20B978);
    advance(23334);
    // One clock for all: each frame runs the plan of the frame before. Frame 4
    // plans nothing and runs the tick of frame 3.
    if (physics_clock::wholeTickFrames()) advance(0);
    if (ticks != 4 || calls[1] != 4) std::abort();
    std::puts("trajectory ok");
}

// The vehicles of the fidelity tests stand still with the identity rotation:
// the car (slot 0, id 00F0C0FF) and the bike (slot 5, id 00F0C104). Slot 7
// is active without an action; slot 12 has an action without a body. The
// race manager is at 0x4000.
void fidelityVehicles() {
    const std::uint64_t system = 0x3000, car = 0x7000, bike = 0x7200;
    put(system + 0x08, 0x6000);
    put(system + 0x10, 1);
    put(system + 0x14, 0x5000);
    put(system + 0x18, 0x00F0C0FF);
    put(system + 0x58 + 0x14, 0x5000);
    put(system + 5 * 0x58 + 0x08, 0x6004);
    put(system + 5 * 0x58 + 0x10, 1);
    put(system + 5 * 0x58 + 0x14, 0x5100);
    put(system + 5 * 0x58 + 0x18, 0x00F0C104);
    put(system + 7 * 0x58 + 0x10, 1);
    put(system + 12 * 0x58 + 0x10, 1);
    put(system + 12 * 0x58 + 0x14, 0x5200);
    put(0x5000 + 0x08, static_cast<std::uint32_t>(car));
    put(0x5100 + 0x08, static_cast<std::uint32_t>(bike));
    put(0x6000, 2);
    put(0x6004, 1);
    // Position, the identity rotation, linear velocity and angular velocity.
    const float carState[] = {1.5f, -2.25f, 300.125f, 1, 0, 0, 0, 1, 0, 0, 0, 1,
                              .5f, -.25f, 12.75f, .125f, -.5f, 2.5f};
    const float bikeState[] = {-40.75f, 3.5f, -1200.5f, 1, 0, 0, 0, 1, 0, 0, 0, 1,
                               1.25f, .75f, -8.5f, -.75f, .625f, -1.125f};
    for (std::uint64_t i = 0; i != 3; ++i) {
        putFloat(car + 0xE0 + 4 * i, carState[i]);
        putFloat(bike + 0xE0 + 4 * i, bikeState[i]);
        putFloat(car + 0x180 + 4 * i, carState[12 + i]);
        putFloat(bike + 0x180 + 4 * i, bikeState[12 + i]);
        putFloat(car + 0x190 + 4 * i, carState[15 + i]);
        putFloat(bike + 0x190 + 4 * i, bikeState[15 + i]);
        for (std::uint64_t column = 0; column != 3; ++column) {
            putFloat(car + 0xB0 + 0x10 * column + 4 * i, carState[3 + 3 * column + i]);
            putFloat(bike + 0xB0 + 0x10 * column + 4 * i, bikeState[3 + 3 * column + i]);
        }
    }
    // Two drivers. The player is the second.
    put(0x4000 + 4, 2);
    put(0x4000 + 0x66E0, 1);
    put(0x4000 + 0x10 + 0x450 + 0x7C, 0x00F0C104);
    put(0x801C, 0x9000);
    put(0x91C4, 17);
    guestMapped = true;
}

// The fidelity log (MS_FIDELITY_LOG=1) with the tick pattern MS_TICK_PATTERN=1
// (MS_VEHICLE_FIDELITY=1): each frame plans one tick, whatever its wall time.
// The frames 2, 3 and 4 run the tick of the frame before. The tick counter
// starts at 7. No IKFixUp and no chase update runs: no rider and no camera.
void fidelityTest() {
    fidelityVehicles();
    physics_clock::fidelityTick().store(7);
    // A wall time of 100000 us plans one tick, not three.
    advance(100000);
    advance(10000);
    advance(23334);
    advance(0);
    if (ticks != 3 || calls[1] != 3) std::abort();
    std::puts("fidelity ok");
}

// IKFixUp of one character. The arm IK of the lifted code stays off.
void riderOf(std::uint32_t self) {
    extern bool armPlaysArms;
    armPlaysArms = false;
    ppu_context ctx{};
    ctx.gpr[2] = 0; // The race manager of the fixture stands at TOC - 0x6178.
    ctx.gpr[3] = self;
    motorstorm_observe_ik_fixup(&ctx);
}

// The guest memory of the rider tests: the driver entries, the characters
// and the pose. Character +0x310 holds the EID of the vehicle of the rider.
// The driver entries of the race manager give the vehicleID: driver 0 has
// the EID 00020005 and rides the car; driver 1 has the EID 00020099 and
// rides the bike. The rider of the car is the character 0xB000, the rider of
// the bike 0xA000. The character 0xB800 has the EID 00020044: no driver
// entry has it.
void riderGuest() {
    put(0x4000 + 0x10 + 0x78, 0x00020005);
    put(0x4000 + 0x10 + 0x7C, 0x00F0C0FF);
    put(0x4000 + 0x10 + 0x450 + 0x78, 0x00020099);
    put(0x4000 + 0x10 + 0x450 + 0x7C, 0x00F0C104);
    put(0xB000 + 0x310, 0x00020005); // Character::SetAttachedVehicle stores the EID.
    put(0xA000 + 0x310, 0x00020099);
    put(0xB800 + 0x310, 0x00020044);
    put(0xB000 + 0x5C, 0x8500);
    put(0xA000 + 0x5C, 0x8500);
    put(0x8500 + 0x10, 0x8600);
    // The IK controllers 0x8400 and 0x8480 hold the mid bone and the end bone
    // of each arm.
    put(0xB000 + 0x34C, 0x8400);
    put(0xA000 + 0x34C, 0x8480);
    const std::uint32_t carBones[] = {20, 22, 24, 26}, bikeBones[] = {30, 32, 34, 36};
    for (unsigned arm = 0; arm != 2; ++arm) {
        put(0x8400 + 8 + 4 * arm, carBones[2 * arm]);
        put(0x8400 + 0x10 + 4 * arm, carBones[2 * arm + 1]);
        put(0x8480 + 8 + 4 * arm, bikeBones[2 * arm]);
        put(0x8480 + 0x10 + 4 * arm, bikeBones[2 * arm + 1]);
    }
    const float carPose[4][3] = {{1.25f, -2.5f, 3.75f}, {4.5f, 5.25f, -6.125f}, {7, 8, 9},
                                 {-.5f, .25f, -.125f}};
    const float bikePose[4][3] = {{10, 20, 30}, {40, 50, 60}, {-70, -80, -90}, {.1f, .2f, .3f}};
    for (unsigned bone = 0; bone != 4; ++bone) {
        for (unsigned c = 0; c != 3; ++c) {
            putFloat(0x8600 + 48 * carBones[bone] + 4 * c, carPose[bone][c]);
            putFloat(0x8600 + 48 * bikeBones[bone] + 4 * c, bikePose[bone][c]);
        }
    }
}

// The fidelity log with riders (MS_VEHICLE_FIDELITY=2).
// IKFixUp runs for the three characters in the frames 1 and 2 and for the
// third alone in frame 3. The entry of frame 2 runs the tick 7 with the
// riders of frame 1, the entry of frame 3 runs the tick 8 with the riders of
// frame 2 and the entry of frame 4 runs the tick 9 with the riders of frame
// 3. Ticks 8 and 9 print no rider.
void fidelityRiderTest() {
    fidelityVehicles();
    riderGuest();
    physics_clock::fidelityTick().store(7);
    riderOf(0xB000);
    riderOf(0xA000);
    riderOf(0xB800);
    advance(100000);
    riderOf(0xB000);
    riderOf(0xA000);
    riderOf(0xB800);
    advance(10000);
    riderOf(0xB800);
    advance(23334);
    advance(0);
    if (ticks != 3 || calls[1] != 3) std::abort();
    std::puts("fidelity riders ok");
}

// The fidelity log with the IK inside the world step (MS_VEHICLE_FIDELITY=3;
// =4 with MS_ARM_TRACE=1). IKFixUp runs inside each world step, before the
// tick line, as in the game. The third driver has the EID 00020077 and rides
// the vehicle 00F0C200, which is not in the batch of the log: its rider
// 0xB400 prints no line. Each of the ticks 7, 8 and 9 prints the rider of
// the car and the rider of the bike. With the arm trace on, the observer
// runs its arm path for the rider of the player (0xA000, the second driver)
// and prints the same lines: no arm IK runs, so no [arm] line.
void fidelityRiderStepTest() {
    fidelityVehicles();
    riderGuest();
    put(0x4000 + 4, 3);
    put(0x4000 + 0x10 + 2 * 0x450 + 0x78, 0x00020077);
    put(0x4000 + 0x10 + 2 * 0x450 + 0x7C, 0x00F0C200);
    put(0xB400 + 0x310, 0x00020077);
    physics_clock::fidelityTick().store(7);
    stepRiders[0] = 0xB000;
    stepRiders[1] = 0xA000;
    stepRiders[2] = 0xB400;
    stepRiders[3] = 0xB800;
    stepRiderCount = 4;
    advance(100000);
    advance(10000);
    advance(23334);
    advance(0);
    if (ticks != 3 || calls[1] != 3) std::abort();
    std::puts("fidelity riders in the step ok");
}

// One clock for all (MS_FRAME_TICKS=1): the hook takes the plan of the frame
// before. Frame 1 plans one tick. Its entry has no previous plan and runs no
// tick. Frame 2 plans nothing. Its entry runs the tick of frame 1. A second
// HavokUpdate in frame 2 runs no tick. Frame 3 finds no previous plan: the
// entry of frame 2 took it. Its entry runs no tick.
void secondUpdateTest() {
    physics_clock::resetFrame();
    carried = 0;
    const int before = ticks;
    ppu_context ctx{};
    ctx.gpr[3] = 123;
    advance(33334);
    if (ticks != before) std::abort();
    advance(0);
    if (ticks != before + 1) std::abort();
    motorstorm_observe_havok_update(&ctx);
    motorstorm_observe_havok_update(&ctx);
    if (ticks != before + 1) std::abort();
    advance(0);
    if (ticks != before + 1) std::abort();
    std::puts("one clock ok");
}


// The arm trace. The stand-ins of the IK read the guest memory that armTest
// maps: the player rides the vehicle 00F0C104, the Character is at 0xB000,
// the vehicle hierarchy at 0x8800, the IKController at 0x8400 and the pose at
// 0x8500 with its bones at 0x8600. The stand-in of IKFixUp plays one call of
// the player: the hierarchy getter, two legs, two arms and one lifted
// evaluation. The body of DoArmIK moves the first bone of the arm by one
// unit along x.
int hierarchyCalls = 0;
bool armPlaysArms = true;
void game_original_hierarchy_get(ppu_context* ctx) {
    ctx->gpr[3] = hierarchyCalls++ == 0 ? 0x8800 : 0x8884;
}
void game_original_evaluate_hierarchy(ppu_context*) {}
void game_original_do_foot_ik(ppu_context*) {}
// The stand-in of ApplyRagdoll moves the bones 3 to 9 by 0.25 along x and the
// second body to x = 11: the line prints the mid bones and the bodies before
// and after the body.
// The arm limit (MS_VEHICLE_STEP_FIXTURE_TEST=armlimit). The stand-in of
// ApplyRagdoll writes the blended local pose of three bones at 0x9340 from
// the table of the round and calls the observer of the transform with the
// return address of DoRagdollFeedback. Each round prints bone 1: the
// translation along x and the quaternion (y, w). The rounds are: 1 the first
// call; 2 and 3 limited calls; 4 a ragdoll countdown of 3; 5 and 6 limited (6
// gives the quaternion of the other hemisphere); 7 another state type; 8 the
// type back; 9 a gap of six ticks; 10 limited; 11 two bones; 12 three bones;
// 13 another controller; 14 the controller back; 15 another Character; 16 the
// call of the drive target (return address 0x002434CC); 17 a gap of ten
// frames of 100 ms; 18 blend 0; 19 blend 0.8 again, limited with the frame
// time 100 ms; 20 another Character after ten more frames. The second frame
// of the arm trace is at tick 13. The [armlim] lines print after rounds 17
// and 20.
int limitRound = 0;
int limitCount = 3;
std::uint64_t limitReturn = 0x002438EC;
// The pose of a round: translation x, quaternion y, quaternion w, sign of the quaternion.
const float limitTable[][4] = {
    {0.0f, 0.000000f, 1.000000f, 1.0f},
    {0.1f, 0.173648f, 0.984808f, 1.0f},
    {0.2f, 0.342020f, 0.939693f, 1.0f},
    {0.3f, 0.500000f, 0.866025f, 1.0f},
    {0.4f, 0.087156f, 0.996195f, 1.0f},
    {0.5f, 0.342020f, 0.939693f, -1.0f},
    {0.6f, 0.766044f, 0.642788f, 1.0f},
    {0.7f, 0.866025f, 0.500000f, 1.0f},
    {0.8f, 0.939693f, 0.342020f, 1.0f},
    {0.9f, 0.984808f, 0.173648f, 1.0f},
    {1.0f, 0.996195f, 0.087156f, 1.0f},
    {1.1f, 0.996195f, -0.087156f, 1.0f},
    {1.2f, 0.965926f, -0.258819f, 1.0f},
    {1.3f, 0.939693f, -0.342020f, 1.0f},
    {1.4f, 0.866025f, -0.500000f, 1.0f},
    {1.5f, 0.766044f, -0.642788f, 1.0f},
    {1.6f, 0.642788f, -0.766044f, 1.0f},
    {1.7f, 0.500000f, -0.866025f, 1.0f},
    {1.8f, 0.342020f, -0.939693f, 1.0f},
    {1.9f, 0.173648f, -0.984808f, 1.0f}};

// The stand-in of the call of DoRagdollFeedback at 0x2438EC: the blended pose of limitCount bones.
void limitBody() {
    const float* row = limitTable[limitRound - 1];
    for (int i = 0; i != 3; ++i) {
        const std::uint32_t bone = 0x9340 + 48 * i;
        putFloat(bone, row[0]);
        putFloat(bone + 4, static_cast<float>(i));
        putFloat(bone + 8, 0.0f);
        putFloat(bone + 0x10, 0.0f);
        putFloat(bone + 0x14, row[1] * row[3]);
        putFloat(bone + 0x18, 0.0f);
        putFloat(bone + 0x1C, row[2] * row[3]);
    }
    ppu_context world{};
    world.gpr[3] = static_cast<std::uint64_t>(limitCount);
    world.gpr[6] = 0x9340;
    world.lr = limitReturn;
    motorstorm_observe_transform_local_to_world(&world);
}
void game_original_transform_local_to_world(ppu_context*) {}
// The ragdoll feedback per tick (MS_VEHICLE_STEP_FIXTURE_TEST=armtick).
// perTickPose holds the pose of the round; the stand-in of ApplyRagdoll
// prints it at the call. The test sets perTickRound.
std::uint32_t perTickPose = 0x9F00;
float guestFloatAt(std::uint32_t address) {
    float value = 0.0f;
    const auto bits = vm_read32(address);
    std::memcpy(&value, &bits, 4);
    return value;
}
extern int dtRound, dtWrongController, dtRoundNumber;
// The two base matrices of the round of the ragdoll base test: r6 at 0x8000
// and r7 at 0x8040, 16 words each; word w is 0xA0000000 + 0x100 * m + w. The
// translation row of r6 is Tn = (10 + round, 20, 30); that of r7 is
// Tn + X * dt with X = (3, -1.5, 0). The last word of each row is 1.
void ragdiagMatrices(float dt) {
    const float now[3] = {10.0f + static_cast<float>(ragdiagRound), 20.0f, 30.0f}, x[3] = {3.0f, -1.5f, 0.0f};
    for (int w = 0; w != 16; ++w) {
        put(0x8000 + 4 * w, 0xA0000000u + static_cast<std::uint32_t>(w));
        put(0x8040 + 4 * w, 0xA0000100u + static_cast<std::uint32_t>(w));
    }
    for (int c = 0; c != 3; ++c) {
        putFloat(0x8030 + 4 * c, now[c]);
        putFloat(0x8070 + 4 * c, now[c] + x[c] * dt);
    }
    putFloat(0x803C, 1.0f);
    putFloat(0x807C, 1.0f);
}
void game_original_apply_ragdoll(ppu_context* ctx) {
    for (int b = 3; b != 10; ++b) putFloat(0x8600 + 48 * b, static_cast<float>(b) + 0.75f);
    putFloat(0x8F20, 11.0f);
    if (limitRound) limitBody();
    if (dtRound) {
        // DoRagdollFeedback gets the controller in r3 and the dt in f1. The
        // lifted ApplyRagdoll loads r3 from the field of the Character
        // (lwz r3, 0x350(r30)): r3 is the word at self + 0x350.
        ppu_context feedback{};
        feedback.gpr[3] = vm_read32(static_cast<std::uint32_t>(ctx->gpr[3]) + 0x350);
        if (dtWrongController && dtRoundNumber % 5 == 3) feedback.gpr[3] = 0x9500;
        feedback.fpr[1] = ctx->fpr[1];
        motorstorm_observe_ragdoll_feedback(&feedback);
        std::printf("[fa] self=%X dt=%.4f\n", static_cast<unsigned>(ctx->gpr[3]),
                    static_cast<double>(static_cast<float>(ctx->fpr[1])));
    }
    if (ragdiagOn) {
        // Character::Update 0x238814 calls AnimatedObject::Update 0x5A6890
        // with the Character in r3 and the dt in f1.
        ppu_context anim{};
        anim.gpr[2] = ctx->gpr[2];
        anim.gpr[3] = ctx->gpr[3];
        anim.fpr[1] = ctx->fpr[1];
        anim.lr = 0x00238978;
        motorstorm_observe_animated_update(&anim);
        // ApplyRagdoll 0x237FC4 calls DoRagdollFeedback at 0x2382BC: r3 the
        // controller ([self + 0x350]), r4 the pose ([self + 0x5C]), f1 the
        // dt, r6 the world matrix at self + 0x10, r7 the copy at sp + 0x120,
        // r1 the stack of ApplyRagdoll.
        const bool rider = static_cast<std::uint32_t>(ctx->gpr[3]) == 0xB000;
        if (rider) {
            ++ragdiagRound;
            ragdiagMatrices(static_cast<float>(ctx->fpr[1]));
        }
        // Round 4 of the rider: ApplyRagdoll takes its init branch and does
        // not call DoRagdollFeedback.
        if (!rider || ragdiagRound != 4) {
            ppu_context feedback{};
            feedback.gpr[2] = ctx->gpr[2];
            feedback.gpr[3] = vm_read32(static_cast<std::uint32_t>(ctx->gpr[3]) + 0x350);
            feedback.gpr[4] = vm_read32(static_cast<std::uint32_t>(ctx->gpr[3]) + 0x5C);
            feedback.gpr[1] = 0xBF00;
            feedback.gpr[6] = 0x8000;
            feedback.gpr[7] = 0x8040;
            feedback.fpr[1] = ctx->fpr[1];
            motorstorm_observe_ragdoll_feedback(&feedback);
            // After the call r1, r6 and r7 are those of the entry.
            std::printf("[rgx] r1=%llX r6=%X r7=%X\n", static_cast<unsigned long long>(feedback.gpr[1]),
                        static_cast<unsigned>(feedback.gpr[6]), static_cast<unsigned>(feedback.gpr[7]));
        }
    }
    if (!perTickRound) return;
    std::printf("[fb] self=%X toc=%X b=%d dt=%.4f pose=%.1f tick=%d\n",
                static_cast<unsigned>(ctx->gpr[3]), static_cast<unsigned>(ctx->gpr[2]),
                static_cast<int>(ctx->gpr[5] & 0xFF), static_cast<double>(static_cast<float>(ctx->fpr[1])),
                static_cast<double>(guestFloatAt(perTickPose)), ticks);
    // A callee changes the volatile registers and its arguments.
    ctx->gpr[2] = ctx->gpr[3] = ctx->gpr[4] = ctx->gpr[5] = 0;
    ctx->fpr[1] = 9.0;
}
// The ragdoll drive with the tick as dt (MS_VEHICLE_STEP_FIXTURE_TEST=ardt).
// dtRound makes the stand-in of ApplyRagdoll call the observer of
// DoRagdollFeedback with the controller of the character and its dt, then
// print the dt that ApplyRagdoll got. The test sets dtRound. With
// dtWrongController the rounds 3, 8, 13 and so on (dtRoundNumber) pass
// another controller: the observer must keep the frame dt there.
int dtRound = 0, dtWrongController = 0, dtRoundNumber = 0;
// The drive refreshed at each further tick (MS_VEHICLE_STEP_FIXTURE_TEST=ardrive).
// driveRound makes the stand-in of DoRagdollFeedback call the observer of
// driveToPose as the call at 0x243AD8 does: r3 is the word at controller +
// 0x18 (the driver), r6 points to a transform of 0x30 bytes, lr is 0x243ADC.
// The transform is 0x9400 in the guest memory: its first word is the number
// of the round plus one, the other words are 0. With driveWrongDriver the
// rounds 1, 5, 9 and so on pass another driver (0x9600). The test sets
// driveRound, driveRoundNumber and driveWrongDriver.
int driveRound = 0, driveWrongDriver = 0, driveSkipCall = 0, driveRoundNumber = 0;
// MS_VEHICLE_STEP_DRIVE_FRAME: the stand-in of driveToPose reads the frame of
// each extra call. checked: the extra calls. bad: the calls with a broken
// layout rule or with bytes that are not the saved bytes. driveSaved: the
// 0x30 bytes of the last natural call of the rider.
int driveFrame = 0, driveFrameChecked = 0, driveFrameBad = 0, driveNonFinite = 0;
std::uint32_t driveSaved[12] = {};
const std::uint32_t driveWorld = 0x9400;
void game_original_ragdoll_feedback(ppu_context* ctx) {
    const float dt = static_cast<float>(ctx->fpr[1]);
    std::printf("[fe] ctl=%X dt=%.4f\n", static_cast<unsigned>(ctx->gpr[3]), static_cast<double>(dt));
    if (ragdiagOn) {
        // The lifted callee builds its frame below r1 and stores its register
        // arguments in the linkage area of its caller (r1 + 0x08 to r1 + 0x28).
        const auto r1 = ctx->gpr[1];
        vm_write64(r1 - 0x250, r1);
        vm_write64(r1 + 0x08, 0x1111111111111111ull);
        vm_write64(r1 + 0x10, 0x2222222222222222ull);
        vm_write64(r1 + 0x18, ctx->gpr[3]);
        vm_write64(r1 + 0x20, ctx->gpr[4]);
        vm_write64(r1 + 0x28, ctx->gpr[2]);
        const auto r6 = static_cast<std::uint32_t>(ctx->gpr[6]), r7 = static_cast<std::uint32_t>(ctx->gpr[7]);
        std::printf("[rg] ctl=%X r1=%llX back=%llX r6=%X w6=%08X r7=%X w7=%08X row6=%.4f,%.4f,%.4f"
                    " row7=%.4f,%.4f,%.4f\n",
                    static_cast<unsigned>(ctx->gpr[3]), static_cast<unsigned long long>(r1),
                    static_cast<unsigned long long>(vm_read64(r1)), r6, vm_read32(r6), r7, vm_read32(r7),
                    static_cast<double>(guestFloatAt(r6 + 0x30)), static_cast<double>(guestFloatAt(r6 + 0x34)),
                    static_cast<double>(guestFloatAt(r6 + 0x38)), static_cast<double>(guestFloatAt(r7 + 0x30)),
                    static_cast<double>(guestFloatAt(r7 + 0x34)), static_cast<double>(guestFloatAt(r7 + 0x38)));
        // 0x2434DC: r3 the pose (r4 of the call). 0x243778: r3 the instance
        // ([controller + 0x14]), r4 the output array, r5 sp + 0xC0.
        const auto instance = vm_read32(static_cast<std::uint32_t>(ctx->gpr[3]) + 0x14);
        const auto pose = static_cast<std::uint32_t>(ctx->gpr[4]);
        ppu_context call{};
        call.gpr[2] = ctx->gpr[2];
        call.gpr[3] = pose;
        call.lr = 0x002434E0;
        motorstorm_observe_pose_model_space(&call);
        call.gpr[3] = instance;
        call.gpr[4] = 0x8250;
        call.gpr[5] = 0xB800;
        call.lr = 0x00243778;
        motorstorm_observe_ragdoll_pose_model_space(&call);
        // Four calls that are not the two of DoRagdollFeedback: another pose
        // at the return of the pose call, the pose of the rider from another
        // site, another instance at the return of the ragdoll pose call, and
        // the instance of the rider from another site. Their bones differ.
        ragdiagForeign = 10;
        call.gpr[3] = 0x8080;
        call.lr = 0x002434E0;
        motorstorm_observe_pose_model_space(&call);
        call.gpr[3] = pose;
        call.lr = 0;
        motorstorm_observe_pose_model_space(&call);
        call.gpr[3] = 0x9900;
        call.gpr[4] = 0x8250;
        call.lr = 0x00243778;
        motorstorm_observe_ragdoll_pose_model_space(&call);
        // The stand-in of the call before sets r4 to 0: the output array is set again.
        call.gpr[3] = instance;
        call.gpr[4] = 0x8250;
        call.lr = 0;
        motorstorm_observe_ragdoll_pose_model_space(&call);
        ragdiagForeign = 0;
    }
    if (driveRound) {
        ppu_context drive{};
        drive.lr = 0x00243ADC;
        drive.fpr[1] = dt;
        drive.gpr[2] = 0x70000;
        drive.gpr[3] = vm_read32(static_cast<std::uint32_t>(ctx->gpr[3]) + 0x18);
        if (driveWrongDriver && driveRoundNumber % 4 == 1) drive.gpr[3] = 0x9600;
        drive.gpr[4] = 0x1111;
        drive.gpr[5] = 0x2222;
        drive.gpr[7] = 0x3333;
        drive.gpr[6] = driveWorld;
        for (int i = 0; i != 12; ++i)
            putFloat(driveWorld + 4 * i, i ? 0.0f : static_cast<float>(driveRoundNumber + 1));
        // MS_VEHICLE_STEP_DRIVE_NAN: the rounds r % 4 == 1 hold inf in word 5
        // and NaN in word 9 of the transform.
        if (driveNonFinite && driveRoundNumber % 4 == 1) {
            put(driveWorld + 4 * 5, 0x7F800000u);
            put(driveWorld + 4 * 9, 0x7FC00000u);
        }
        motorstorm_observe_drive_to_pose(&drive);
    }
    // A callee changes the volatile registers.
    ctx->fpr[1] = 9.0;
}

// driveToPose reads r3, f1 and the 0x30 bytes at r6. extra: the call is not
// the call of DoRagdollFeedback (lr is not 0x243ADC). At the natural call of
// the rider (ctl 0x9200) it keeps the 0x30 bytes: each extra call must read
// them back.
// MS_VEHICLE_STEP_DRIVE_FRAME: the body of driveToPose reads the 0x30 bytes
// at r6 after it writes its frame, and after the import stub writes the
// linkage area of the callee. The extra call has a frame in the copy of the
// context. Read at the entry, with r1 = ctx->gpr[1]: the back chain [r1] is
// 16 byte aligned and above r1; the linkage area of the callee is free
// (r1 + 0x50 <= r6); the transform ends at the back chain at most
// (r6 + 0x30 <= back chain). Then the stores: r1 + 0x08, r1 + 0x10, r1 + 0x18
// and r1 + 0x28 (the TOC at 0x245E68), r1 - 0x1C (stw r0, 0xA4(r1) at
// 0x9A0308) and r1 - 0xC0 (the back chain slot of the frame of stdu at
// 0x9A02E4). Then the 12 words at r6 are the saved words. The natural calls
// of the fixture have no frame: the rule is read at the extra calls only.
void driveFrameRead(ppu_context* ctx, std::uint32_t world) {
    const auto r1 = ctx->gpr[1];
    const auto back = static_cast<std::uint64_t>(vm_read32(r1)) |
                      static_cast<std::uint64_t>(vm_read32(r1 + 4)) << 32;
    const std::uint64_t r6 = ctx->gpr[6];
    bool good = !(back & 0xF) && back > r1 && r1 + 0x50 <= r6 && r6 + 0x30 <= back;
    vm_write32(r1 + 0x08, 0x5A5A0008u);
    vm_write32(r1 + 0x10, 0x5A5A0010u);
    vm_write32(r1 + 0x18, 0x5A5A0018u);
    vm_write32(r1 + 0x28, 0x5A5A0028u);
    vm_write32(r1 - 0x1C, 0x5A5A0A04u);
    vm_write32(r1 - 0xC0, 0x5A5A0000u);
    for (int i = 0; i != 12; ++i) good = good && vm_read32(world + 4 * i) == driveSaved[i];
    ++driveFrameChecked;
    driveFrameBad += !good;
}
void game_original_drive_to_pose(ppu_context* ctx) {
    const auto world = static_cast<std::uint32_t>(ctx->gpr[6]);
    if (ctx->lr == 0x00243ADC && ctx->gpr[3] == 0x9200u)
        for (int i = 0; i != 12; ++i) driveSaved[i] = vm_read32(world + 4 * i);
    if (driveFrame && ctx->lr != 0x00243ADC) driveFrameRead(ctx, world);
    std::printf("[fd] ctl=%X dt=%.4f wf=%.3f,%.3f,%.3f r=%X,%X,%X extra=%d\n",
                static_cast<unsigned>(ctx->gpr[3]), static_cast<double>(static_cast<float>(ctx->fpr[1])),
                static_cast<double>(guestFloatAt(world)), static_cast<double>(guestFloatAt(world + 4)),
                static_cast<double>(guestFloatAt(world + 8)), static_cast<unsigned>(ctx->gpr[4]),
                static_cast<unsigned>(ctx->gpr[5]), static_cast<unsigned>(ctx->gpr[7]),
                ctx->lr == 0x00243ADC ? 0 : 1);
    // A callee changes the volatile registers.
    ctx->fpr[1] = 9.0;
    ctx->gpr[3] = ctx->gpr[6] = 0;
}

// The stand-ins of the ragdoll base test (ragdiag). hkPose::getPoseModelSpace
// 0x9BF690: r3 the pose; the body writes the model-space array of the pose
// (+0x10): hkTransform bones of 48 bytes with the translation at +0x10. The
// translation of the mid bones 3 and 8 is (bone + 0.25, round + foreign,
// -(bone + 0.25)).
void game_original_pose_model_space(ppu_context* ctx) {
    const auto transforms = vm_read32(static_cast<std::uint32_t>(ctx->gpr[3]) + 0x10);
    for (const int bone : {3, 8}) {
        putFloat(transforms + 48 * bone + 0x10, static_cast<float>(bone) + 0.25f);
        putFloat(transforms + 48 * bone + 0x14, static_cast<float>(ragdiagRound + ragdiagForeign));
        putFloat(transforms + 48 * bone + 0x18, -(static_cast<float>(bone) + 0.25f));
    }
    // A callee changes the volatile registers.
    ctx->gpr[3] = ctx->gpr[4] = 0;
}
// hkRagdollInstance::getPoseModelSpace 0x9A1F40: r3 the instance, r4 the
// output array of hkQsTransform with the translation at +0x00. The
// translation of the mid bones 3 and 8 is (bone + 0.125, -(round + foreign),
// 0.5).
void game_original_ragdoll_pose_model_space(ppu_context* ctx) {
    const auto output = static_cast<std::uint32_t>(ctx->gpr[4]);
    for (const int bone : {3, 8}) {
        putFloat(output + 48 * bone, static_cast<float>(bone) + 0.125f);
        putFloat(output + 48 * bone + 4, -static_cast<float>(ragdiagRound + ragdiagForeign));
        putFloat(output + 48 * bone + 8, 0.5f);
    }
    // A callee changes the volatile registers.
    ctx->gpr[3] = ctx->gpr[4] = 0;
}
// AnimatedObject::Update 0x5A6890: r3 the Character, f1 the dt.
void game_original_animated_update(ppu_context* ctx) {
    std::printf("[au] self=%X dt=%.4f\n", static_cast<unsigned>(ctx->gpr[3]),
                static_cast<double>(static_cast<float>(ctx->fpr[1])));
    // A callee changes the volatile registers.
    ctx->fpr[1] = 9.0;
    ctx->gpr[3] = 0;
}

void game_original_do_arm_ik(ppu_context* ctx) {
    const auto controller = static_cast<std::uint32_t>(ctx->gpr[3]);
    const int bone = static_cast<int>(vm_read32(controller + 4 * static_cast<std::uint32_t>(ctx->gpr[5])));
    putFloat(0x8600 + 48 * bone, static_cast<float>(bone) + 1.0f);
    // The body of the lifted DoArmIK changes register r4: the observer must not read it after.
    ctx->gpr[4] = 0;
}
void game_original_ik_fixup(ppu_context* outer) {
    ppu_context call{};
    call.gpr[2] = outer->gpr[2];
    // IKFixUp reads the hierarchy first; UpdatePosition asks for it too.
    call.lr = 0x002369F0;
    motorstorm_observe_hierarchy_get(&call);
    call.lr = 0x002341D8;
    motorstorm_observe_hierarchy_get(&call);
    if (!armPlaysArms) return;
    call.lr = 0;
    for (int leg = 0; leg != 2; ++leg) {
        call.gpr[3] = 0x8400;
        call.gpr[4] = 0x8500;
        call.gpr[5] = static_cast<std::uint64_t>(leg);
        call.gpr[6] = 0x8C40 + 0x10 * leg;
        motorstorm_observe_do_foot_ik(&call);
    }
    for (int arm = 0; arm != 2; ++arm) {
        call.gpr[3] = 0x8400;
        call.gpr[4] = 0x8500;
        call.gpr[5] = static_cast<std::uint64_t>(arm);
        call.gpr[6] = 0x8C00 + 0x20 * arm;
        call.gpr[7] = call.gpr[6] + 0x10;
        call.gpr[8] = static_cast<std::uint64_t>(1 - arm);
        call.gpr[9] = static_cast<std::uint64_t>(arm);
        motorstorm_observe_do_arm_ik(&call);
    }
    // A native evaluation and a lifted evaluation finish inside the call.
    motorstorm::jobs::native_thread.store(motorstorm::jobs::thread_hash());
    motorstorm::jobs::native_finished.fetch_add(1);
    motorstorm_observe_evaluate_hierarchy(&call);
}

// The arm trace: one line for the rider of the player. A rider of another
// vehicle and a call without an arm IK print nothing. Five native and two
// lifted evaluations finished before the call. With one clock for all, five
// Havok entries run before the IK: frame 1 plans three ticks and runs none;
// frame 2 plans three and runs three; frame 3 plans one and runs three;
// frame 4 plans none and runs one; frame 5 runs none and has the frame time
// 16.7 ms and one HavokSystem::Update. The thread of the IK is in frame 5
// at tick 7. The last entry that completed a tick is frame 4.
// The ragdoll: the controller at 0x9100 (active, countdown 3, blend 0.8
// toward 0.8 by 0.025), the instance at 0x9300 with three bodies at 0x8E00,
// 0x8E40 and 0x8E80, and the StateContext at 0x8AC0 with the type 2. The
// world matrix of the Character at +0x10 is the identity with the translation
// (1.5, -2, 3.5). The second body stands 3 cm from the middle of the upper
// arm 0 in the world, the third body 3 cm from the middle of the upper arm 1.
// The bone states: a map with the head 0x8D00, the root 0x8D20 (key 4,
// value 1) and its right node 0x8D40 (key 9, value 0).
// The guest memory of the arm tests: the rider of the player at 0xB000 with
// the ragdoll, the IK controller and the pose. The tests of the tick as dt
// of the ragdoll drive (below) use it too.
void armGuest();
void armTestBody();

void armTest() {
    guestMapped = true;
    if (physics_clock::wholeTickFrames()) {
        advance(100000);
        advance(100000);
        advance(33334);
        advance(0);
        advance(0, 0, 0.0167);
        if (ticks != 7) std::abort();
        ppu_context step{};
        motorstorm_observe_havok_system_update(&step);
    }
    armTestBody();
}

void armGuest() {
    put(0x4000 + 4, 1);
    put(0x4000 + 0x66E0, 0);
    put(0x4000 + 0x10 + 0x78, 0x00020005); // Driver 0: the EID of the vehicle of the player.
    put(0x4000 + 0x10 + 0x7C, 0x00F0C104); // Driver 0: the vehicleID of the player.
    put(0xB000 + 0x310, 0x00020005); // Character::SetAttachedVehicle stores the EID.
    // The ragdoll objects start at 0x9100: the world matrices end at 0x8ABC.
    put(0xB000 + 0x5C, 0x8500);
    put(0xB000 + 0x34C, 0x8400);
    put(0xB000 + 0x350, 0x9100);
    put(0xB000 + 0x360, 0x8AC0);
    put(0x9184, 3);
    put(0x918C, 1); // The fixture vm_read8 gives one byte for +0x8C and +0x8D.
    putFloat(0x91B4, 0.8f);
    putFloat(0x91B8, 0.8f);
    putFloat(0x91BC, 0.025f);
    put(0x9114, 0x9300);
    put(0x9308, 0x9200);
    put(0x9320, 0x9240);
    put(0x9250, 3);
    put(0x9200, 0x8E00);
    put(0x9204, 0x8E40);
    put(0x9208, 0x8E80);
    put(0x8AC4, 0x8AD0);
    put(0x8AD0, 2);
    for (unsigned r = 0; r != 3; ++r) putFloat(0xB000 + 0x10 + 0x10 * r + 4 * r, 1.0f);
    putFloat(0xB000 + 0x10 + 0x30, 1.5f);
    putFloat(0xB000 + 0x10 + 0x34, -2.0f);
    putFloat(0xB000 + 0x10 + 0x38, 3.5f);
    put(0x84F4, 0x8D00);
    put(0x8D14, 1);
    put(0x8D04, 0x8D20);
    put(0x8D20, 0x8D00);
    put(0x8D24, 0x8D00);
    put(0x8D28, 0x8D40);
    put(0x8D2C, 4);
    put(0x8D30, 1);
    put(0x8D40, 0x8D00);
    put(0x8D44, 0x8D20);
    put(0x8D48, 0x8D00);
    put(0x8D4C, 9);
    put(0x8D50, 0);
    put(0x8800 + 0x08, 6);
    put(0x8800 + 0x10, 0x8900);
    put(0x8800 + 0x1C, 1);
    put(0x8500 + 0x10, 0x8600);
    for (unsigned i = 0; i != 4; ++i) {
        put(0xB000 + 0xAC + 4 * i, 3 + i);
        putFloat(0x8900 + 0x40 * (3 + i) + 0x30, 100.5f + static_cast<float>(i));
        putFloat(0x8900 + 0x40 * (3 + i) + 0x34, 0.5f + static_cast<float>(i));
        putFloat(0x8900 + 0x40 * (3 + i) + 0x38, 0.25f);
    }
    const std::uint32_t characterMatrix[5] = {0x110, 0x150, 0x1D0, 0x250, 0x2D0};
    for (unsigned i = 0; i != 5; ++i) {
        putFloat(0xB000 + characterMatrix[i] + 0x30, 10.5f + static_cast<float>(i));
        putFloat(0xB000 + characterMatrix[i] + 0x34, 0.25f + static_cast<float>(i));
        putFloat(0xB000 + characterMatrix[i] + 0x38, -1.125f - static_cast<float>(i));
    }
    const int bone[2][4] = {{2, 3, 4, 5}, {7, 8, 9, 4096}};
    for (unsigned a = 0; a != 2; ++a) {
        for (unsigned i = 0; i != 4; ++i) put(0x8400 + 8 * i + 4 * a, static_cast<std::uint32_t>(bone[a][i]));
        putFloat(0x8400 + 0x20 + 4 * a, 0.75f + 0.25f * static_cast<float>(a));
    }
    for (int b = 2; b != 10; ++b) {
        putFloat(0x8600 + 48 * b, static_cast<float>(b) + 0.5f);
        putFloat(0x8600 + 48 * b + 4, static_cast<float>(2 * b));
        putFloat(0x8600 + 48 * b + 8, -static_cast<float>(b));
    }
    // The rotations of the mid bones 3 and 8.
    putFloat(0x8600 + 48 * 3 + 0x10, 0.5f);
    putFloat(0x8600 + 48 * 8 + 0x10, 0.25f);
    // Three guest floats x, x + 1 and x + 2 at an address.
    const auto vector = [](std::uint32_t address, float x) {
        for (unsigned c = 0; c != 3; ++c) putFloat(address + 4 * c, x + static_cast<float>(c));
    };
    vector(0x8C00, 200.25f);
    vector(0x8C10, 203.25f);
    vector(0x8C20, 206.25f);
    vector(0x8C30, 209.25f);
    vector(0x8C40, 300.5f);
    vector(0x8C50, 303.5f);
    // Body 1: 3 cm from the middle of the upper arm 0 (4, 7, -3.5) in the world.
    // Body 2: 20 m from the middle of the upper arm 1 (9, 17, -8.5) in the world,
    // so no body is within half a metre of arm 1 and its line shows rb=-1.
    putFloat(0x8F20, 5.53f);
    putFloat(0x8F24, 5.0f);
    putFloat(0x8F28, 0.0f);
    putFloat(0x8FC0, 0.25f);
    putFloat(0x8FC4, -0.5f);
    putFloat(0x8FC8, 0.75f);
    putFloat(0x8F60, 30.53f);
    putFloat(0x8F64, 15.0f);
    putFloat(0x8F68, -5.0f);
    putFloat(0x9000, -1.0f);
    putFloat(0x9004, 2.0f);
    putFloat(0x9008, -3.0f);
    motorstorm::jobs::native_thread.store(motorstorm::jobs::thread_hash());
    motorstorm::jobs::native_finished.store(5);
    motorstorm::jobs::lifted_thread.store(motorstorm::jobs::thread_hash());
    motorstorm::jobs::lifted_finished.store(2);
}

void armTestBody() {
    armGuest();
    ppu_context ctx{};
    ctx.gpr[2] = 0; // The race manager of the fixture stands at TOC - 0x6178.
    ctx.gpr[3] = 0xB000;
    // ApplyRagdoll runs in Character::Update before IKFixUp.
    ppu_context ragdollCall{};
    ragdollCall.gpr[3] = 0xB000;
    motorstorm_observe_apply_ragdoll(&ragdollCall);
    motorstorm_observe_ik_fixup(&ctx);
    put(0xB000 + 0x310, 0x00020099);
    motorstorm_observe_ik_fixup(&ctx);
    put(0xB000 + 0x310, 0x00020005);
    armPlaysArms = false;
    motorstorm_observe_ik_fixup(&ctx);
    // MS_ARM_RAGDOLL_BLEND_ZERO=1 wrote the three floats of the blend to 0.
    const char* zero = std::getenv("MS_ARM_RAGDOLL_BLEND_ZERO");
    const bool blend = vm_read32(0x91B4) == 0 && vm_read32(0x91B8) == 0 && vm_read32(0x91BC) == 0;
    if (blend != (zero && std::strcmp(zero, "1") == 0)) std::abort();
    std::puts("arm ok");
}

void armLimitTest() {
    guestMapped = true;
    advance(100000);
    advance(100000);
    advance(33334);
    advance(0);
    advance(0, 0, 0.0167);
    put(0x4000 + 4, 1);
    put(0x4000 + 0x66E0, 0);
    put(0x4000 + 0x10 + 0x78, 0x00020005); // Driver 0: the EID of the vehicle of the player.
    put(0x4000 + 0x10 + 0x7C, 0x00F0C104);
    put(0xB000 + 0x310, 0x00020005);
    put(0xA000 + 0x310, 0x00020099); // Another rider.
    put(0xB000 + 0x350, 0x9100);
    put(0xB000 + 0x360, 0x8AC0);
    put(0x9184, 0);
    put(0x918C, 1);
    putFloat(0x91B4, 0.8f);
    put(0x9500 + 0x8C, 1);
    putFloat(0x95B4, 0.8f);
    put(0x8AC4, 0x8AD0);
    put(0x8AD0, 2);
    // One guest float.
    const auto at = [](std::uint32_t address) {
        float value = 0.0f;
        const auto bits = vm_read32(address);
        std::memcpy(&value, &bits, 4);
        return value;
    };
    for (int round = 1; round != 21; ++round) {
        limitRound = round;
        limitCount = 3;
        limitReturn = 0x002438EC;
        ppu_context call{};
        call.gpr[2] = 0;
        call.gpr[3] = 0xB000;
        switch (round) {
            case 4: put(0x9184, 3); break;
            case 5: put(0x9184, 0); break;
            case 7: put(0x8AD0, 3); break;
            case 8: put(0x8AD0, 2); break;
            case 9: advance(100000); advance(100000); advance(0, 0, 0.0167); break;
            case 11: limitCount = 2; break;
            case 13: put(0xB000 + 0x350, 0x9500); break;
            case 14: put(0xB000 + 0x350, 0x9100); break;
            case 15: call.gpr[3] = 0xA000; break;
            case 16: limitReturn = 0x002434CC; break;
            case 17:
                for (int i = 0; i != 10; ++i) advance(100000, 0, 0.1);
                break;
            case 18: putFloat(0x91B4, 0.0f); break;
            case 19: putFloat(0x91B4, 0.8f); break;
            case 20:
                for (int i = 0; i != 10; ++i) advance(100000, 0, 0.1);
                call.gpr[3] = 0xA000;
                break;
            default: break;
        }
        motorstorm_observe_apply_ragdoll(&call);
        std::printf("[lim] r=%d x=%.3f q=%.3f,%.3f\n", round, at(0x9340 + 48), at(0x9340 + 48 + 0x14),
                    at(0x9340 + 48 + 0x1C));
    }
    std::puts("armlimit ok");
}

// The ragdoll feedback per tick (MS_VEHICLE_STEP_FIXTURE_TEST=armtick). Three
// Characters on the feedback path of ApplyRagdoll: B (0x4000, bool 0), A
// (0x4400, bool 1) and C (0x4800, bool 0), with another TOC each. B and C
// have a ragdoll controller without a driver; A has four control bones and
// the identity map. Each round is one frame: the flag change of the round,
// the pose, the plan and the Havok entry (advance), then the natural calls
// of the characters of the round in the order B, A, C with the frame time
// 0.05 s. With one clock for all the entry of round 1 runs no tick and the
// entry of round r runs the plan of round r - 1; with the measured clock it
// runs the ticks of its own frame time. The rounds: 1 the first calls; 4
// extra calls after the first of two ticks; 5 a frame without a tick after
// a frame with two ticks; 6 extra calls with the new pose; 7 and 8 A on the
// crash ragdoll and C without a call; 9 extra calls for B only (A has no
// record, C has a stale record); 10 no tick, A back; 12 extra calls for B
// and C (the record of A is stale); 13 B on the path of the velocity
// delta; 14 no tick; 15 extra calls for A and C; 16 B back; 17 no tick;
// 18 to 40 two ticks each. The stand-in of ApplyRagdoll prints self, TOC,
// bool, dt, the pose and the number of ticks so far.
const unsigned perTickWall[] = {33334, 33334, 66667, 1000, 66667, 33334, 33334, 66667, 1000, 33334, 66667, 33334, 1000, 66667, 33334, 1000, 66667, 66667, 66667, 66667, 66667, 66667, 66667, 66667, 66667, 66667, 66667, 66667, 66667, 66667, 66667, 66667, 66667, 66667, 66667, 66667, 66667, 66667, 66667, 66667};
const unsigned perTickCalls[] = {0x7, 0x7, 0x7, 0x7, 0x7, 0x7, 0x3, 0x3, 0x7, 0x7, 0x7, 0x7, 0x7, 0x7, 0x7, 0x7, 0x7, 0x7, 0x7, 0x7, 0x7, 0x7, 0x7, 0x7, 0x7, 0x7, 0x7, 0x7, 0x7, 0x7, 0x7, 0x7, 0x7, 0x7, 0x7, 0x7, 0x7, 0x7, 0x7, 0x7};
const unsigned perTickChange[] = {0, 0, 0, 0, 0, 0, 1, 0, 0, 2, 0, 0, 3, 0, 0, 4, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0};
const std::uint32_t perTickSelf[] = {0x4000, 0x4400, 0x4800};
const std::uint32_t perTickToc[] = {0x20000, 0x10000, 0x30000};
const std::uint32_t perTickController[] = {0x9500, 0x9100, 0x9900};

// One byte of the guest memory at its place in the word.
void putByte(std::uint64_t address, std::uint8_t value) {
    const unsigned shift = 8 * (address & 3);
    guest[address / 4] = (guest[address / 4] & ~(0xFFu << shift)) | (static_cast<std::uint32_t>(value) << shift);
}

void perTickTest() {
    guestMapped = true;
    for (int c = 0; c != 3; ++c) {
        putByte(perTickSelf[c] + 0x355, 1);
        put(perTickSelf[c] + 0x350, perTickController[c]);
    }
    // A: the driver of the rigid bodies, four control bones, the identity map.
    put(0x9100 + 0x18, 0x9200);
    put(0x9200, 0x9300);
    put(0x9200 + 0x18, 4);
    put(0x9200 + 0x24, 0);
    for (int i = 0; i != 4; ++i) {
        const std::uint32_t record = 0x9300 + 0x30 * i;
        putFloat(record + 0x04, 0.1f * (i + 1));
        putFloat(record + 0x08, 0.2f);
        putFloat(record + 0x0C, 0.3f);
        putFloat(record + 0x10, 0.4f);
        putFloat(record + 0x14, 1.0f);
        putFloat(record + 0x18, 0.5f);
        putFloat(record + 0x1C, 1.0f - 0.25f * i);
        putFloat(record + 0x20, 0.6f);
        putFloat(record + 0x24, 0.7f);
        putFloat(record + 0x28, 0.8f);
        putFloat(record + 0x2C, 0.9f);
    }
    for (int round = 1; round != 41; ++round) {
        perTickRound = round;
        switch (perTickChange[round - 1]) {
            case 1: putByte(perTickSelf[1] + 0x354, 1); break;
            case 2: putByte(perTickSelf[1] + 0x354, 0); break;
            case 3: putByte(perTickSelf[0] + 0x375, 1); break;
            case 4: putByte(perTickSelf[0] + 0x375, 0); break;
            default: break;
        }
        putFloat(perTickPose, static_cast<float>(round));
        advance(perTickWall[round - 1]);
        for (int c = 0; c != 3; ++c) {
            if (!(perTickCalls[round - 1] & (1u << c))) continue;
            ppu_context call{};
            call.gpr[2] = perTickToc[c];
            call.gpr[3] = perTickSelf[c];
            call.gpr[5] = c == 1;
            call.fpr[1] = 0.05;
            motorstorm_observe_apply_ragdoll(&call);
        }
    }
    std::puts("armtick ok");
}

// The guest memory of the dt tests (ardt, ardtcount and ablend): the rider
// of the player at 0xB000 and another character at 0xA000 with another
// vehicle and its controller 0x9900. The pose of the rider has 10 bones at
// the positions of the arm errors. The IK controller holds the bones start
// 2, mid 3, end 4 and next 5 of arm 0 and 7, 8, 9 and 4096 of arm 1.
void armDtGuest() {
    guestMapped = true;
    armGuest();
    armPlaysArms = false;
    put(0x8500 + 0x10, 0x8600);
    for (int b = 0; b != 10; ++b) {
        putFloat(0x8600 + 48 * b, static_cast<float>(b) + 0.5f);
        putFloat(0x8600 + 48 * b + 4, static_cast<float>(2 * b));
        putFloat(0x8600 + 48 * b + 8, -static_cast<float>(b));
    }
    put(0x8400 + 0x08, 3);
    put(0x8400 + 0x0C, 8);
    put(0x8400 + 0x10, 4);
    put(0x8400 + 0x14, 9);
    put(0xA000 + 0x310, 0x00020099); // Another vehicle: not the player.
    put(0xA000 + 0x350, 0x9900); // Its controller: the other character keeps the frame dt.
}

// The ragdoll drive with the tick as dt (MS_VEHICLE_STEP_FIXTURE_TEST=ardt).
// Each round is one frame: the Havok entry (advance), then ApplyRagdoll of
// the rider with the frame time, IKFixUp of the rider, then ApplyRagdoll of
// the other character. With one clock for all the entry of round r runs the
// plan of the entry before: the rounds have 3, 1, 0, 1, 2, 0 and 3 ticks;
// round 4 gives dt 0 to ApplyRagdoll. The stand-ins print the dt of the
// feedback call and the dt of ApplyRagdoll. The first advance warms the
// clock.
const unsigned dtWall[] = {33334, 0, 33334, 66667, 0, 100000, 33334};
const double dtFrame[] = {0.0333, 0.0667, 0.1, 0.0334, 0.0, 0.0333, 0.0667};
void armDtTest() {
    armDtGuest();
    dtRound = 1;
    ppu_context call{};
    call.gpr[2] = 0;
    ppu_context step{};
    step.gpr[2] = 0;
    step.gpr[3] = 0xB000;
    advance(100000);
    for (unsigned r = 0; r != 7; ++r) {
        advance(dtWall[r]);
        call.gpr[3] = 0xB000;
        call.fpr[1] = dtFrame[r];
        motorstorm_observe_apply_ragdoll(&call);
        motorstorm_observe_ik_fixup(&step);
        call.gpr[3] = 0xA000;
        call.fpr[1] = dtFrame[r];
        motorstorm_observe_apply_ragdoll(&call);
    }
    std::puts("ardt ok");
}

// The counters of the ragdoll drive with the tick as dt
// (MS_VEHICLE_STEP_FIXTURE_TEST=ardtcount): the test ardt with 60 rounds of
// one tick and the frame dt 0.0167. The tick is 3 in round 0 and r + 3 in
// round r: the game second changes in the rounds 27 and 57. In the rounds 3,
// 8, 13 and so on the stand-in passes another controller (0x9500) to the
// feedback of the rider.
void armDtCountTest() {
    armDtGuest();
    dtRound = 1;
    dtWrongController = 1;
    ppu_context call{};
    call.gpr[2] = 0;
    ppu_context step{};
    step.gpr[2] = 0;
    step.gpr[3] = 0xB000;
    advance(100000);
    for (int r = 0; r != 60; ++r) {
        dtRoundNumber = r;
        advance(33334);
        call.gpr[3] = 0xB000;
        call.fpr[1] = 0.0167;
        motorstorm_observe_apply_ragdoll(&call);
        motorstorm_observe_ik_fixup(&step);
        call.gpr[3] = 0xA000;
        motorstorm_observe_apply_ragdoll(&call);
    }
    std::puts("ardtcount ok");
}

// The ragdoll drive with the time of the ticks it acts on
// (MS_VEHICLE_STEP_FIXTURE_TEST=ardtplan). Each round is one frame: the
// Havok entry (advance with the wall time and the time rate of the round),
// ApplyRagdoll of the rider with the frame dt 0.0167, IKFixUp of the rider,
// then ApplyRagdoll of the other character. dtRound makes the stand-in of
// ApplyRagdoll call the observer of DoRagdollFeedback and print the dt of
// the feedback call; the test prints the ticks of the plan of the round
// after that call. The published tick is 3 after the warm-up and grows by
// the ticks of the plan of each round, so the game second changes in the
// rounds 22 and 47. The first 24 rounds are the rounds 0 to 23 of
// PLAN_ROUNDS of the script; then 38 rounds of the Deck follow.
const std::int64_t dtPlanWall[] = {41667, 41667, 41667, 41667, 16667, 16667, 16667, 16667, 10000, 10000,
                                   28000, 20000, 30000, 70000, 35000, 30000, 331, 400000, 41667,
                                   41667, 41667, 41667, 41667, 24998};
const double dtPlanRate[] = {1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 0.5, 0.5, 1, 1, 1,
                             0.5, 0.5, 0.5, 0.5, 1};
void armDtPlanTest() {
    armDtGuest();
    dtRound = 1;
    ppu_context call{};
    call.gpr[2] = 0;
    ppu_context step{};
    step.gpr[2] = 0;
    step.gpr[3] = 0xB000;
    advance(100000);
    const unsigned count = sizeof(dtPlanWall) / sizeof(dtPlanWall[0]) + 38;
    for (unsigned r = 0; r != count; ++r) {
        const bool tail = r >= sizeof(dtPlanWall) / sizeof(dtPlanWall[0]);
        advance(tail ? 41667 : dtPlanWall[r], tail ? 1.0 : dtPlanRate[r]);
        call.gpr[3] = 0xB000;
        call.fpr[1] = 0.0167;
        motorstorm_observe_apply_ragdoll(&call);
        std::printf("[fp] r=%u plan=%u\n", r, physics_clock::clock().plan.ticks);
        motorstorm_observe_ik_fixup(&step);
        call.gpr[3] = 0xA000;
        call.fpr[1] = 0.0167;
        motorstorm_observe_apply_ragdoll(&call);
    }
    std::puts("ardtplan ok");
}

// The drive refreshed at each further tick (MS_VEHICLE_STEP_FIXTURE_TEST=ardrive).
// The test ardt with the stand-in of DoRagdollFeedback calling the observer
// of driveToPose, then 50 rounds of one tick with the frame dt 0.0333. The
// driver of the rider is 0x9200 with four bones. After the calls of a round
// the test overwrites the transform in the guest memory (0x9400) with 77:
// the frame of DoRagdollFeedback is dead at the next line. The game second
// changes at the tick 60, in the round 56. The entry context has the stack
// pointer 0xB000: the extra call sets r1 to 0xAF70, writes the back chain
// 0xB000 there, and writes the saved transform at 0xAFD0 to 0xB000.
void armDriveTest() {
    armDtGuest();
    put(0x9100 + 0x18, 0x9200);
    put(0x9200 + 0x18, 4);
    put(0x9900 + 0x18, 0x9700);
    advanceStack = 0xB000;
    dtRound = 1;
    driveRound = 1;
    driveWrongDriver = std::getenv("MS_VEHICLE_STEP_DRIVE_WRONG") != nullptr;
    driveSkipCall = std::getenv("MS_VEHICLE_STEP_DRIVE_SKIP") != nullptr;
    driveFrame = std::getenv("MS_VEHICLE_STEP_DRIVE_FRAME") != nullptr;
    driveNonFinite = std::getenv("MS_VEHICLE_STEP_DRIVE_NAN") != nullptr;
    ppu_context call{};
    call.gpr[2] = 0;
    ppu_context step{};
    step.gpr[2] = 0;
    step.gpr[3] = 0xB000;
    advance(100000);
    for (int r = 0; r != 57; ++r) {
        driveRoundNumber = r;
        const double frame = r < 7 ? dtFrame[r] : 0.0333;
        advance(r < 7 ? dtWall[r] : 33334);
        // The skipped rounds of MS_VEHICLE_STEP_DRIVE_SKIP (r % 4 == 3) run
        // no ApplyRagdoll and no IKFixUp of the rider: the ticks of the entry
        // after such a round have no natural call of the line before.
        if (!driveSkipCall || r % 4 != 3) {
            call.gpr[3] = 0xB000;
            call.fpr[1] = frame;
            motorstorm_observe_apply_ragdoll(&call);
            motorstorm_observe_ik_fixup(&step);
        }
        call.gpr[3] = 0xA000;
        call.fpr[1] = frame;
        motorstorm_observe_apply_ragdoll(&call);
        putFloat(driveWorld, 77.0f);
    }
    if (driveFrame) std::printf("[fdr] checked=%d bad=%d\n", driveFrameChecked, driveFrameBad);
    std::puts("ardrive ok");
}

// The cap of the blend weight (MS_VEHICLE_STEP_FIXTURE_TEST=ablend). Each
// round sets the weight, the target and the step of the feedback of the two
// controllers (0x9100 of the rider of the player, 0x9900 of the other
// character): 0.3 in round 5, a step of 0.5 in round 7, 0.95 in round 9,
// else 0.8, 0.8 and 0.025. Then one Havok entry with one tick and
// ApplyRagdoll of the two characters. One [bl] line for each prints the
// three fields after the call.
void armBlendTest() {
    armDtGuest();
    ppu_context call{};
    call.gpr[2] = 0;
    advance(100000);
    for (int r = 0; r != 30; ++r) {
        for (const std::uint32_t controller : {0x9100u, 0x9900u}) {
            putFloat(controller + 0xB4, r == 5 ? 0.3f : r == 9 ? 0.95f : 0.8f);
            putFloat(controller + 0xB8, r == 5 ? 0.3f : r == 9 ? 0.95f : 0.8f);
            putFloat(controller + 0xBC, r == 7 ? 0.5f : 0.025f);
        }
        advance(33334);
        for (const std::uint32_t self : {0xB000u, 0xA000u}) {
            call.gpr[3] = self;
            call.fpr[1] = 0.0167;
            motorstorm_observe_apply_ragdoll(&call);
            const auto controller = vm_read32(self + 0x350);
            std::printf("[bl] self=%X w=%.3f t=%.3f s=%.3f\n", static_cast<unsigned>(self),
                        static_cast<double>(guestFloatAt(controller + 0xB4)),
                        static_cast<double>(guestFloatAt(controller + 0xB8)),
                        static_cast<double>(guestFloatAt(controller + 0xBC)));
        }
    }
    std::puts("ablend ok");
}

// The body of a tick of the ragdoll base test: CharacterSystem::Update runs
// the animation update, ApplyRagdoll and IKFixUp of the rider, then those of
// the other character at 0xA000.
void ragdiagTick(ppu_context* entry) {
    const double dt = entry->fpr[1];
    ppu_context call{}, step{};
    // The race manager of the fixture stands at TOC - 0x6178.
    call.gpr[2] = 0;
    step.gpr[2] = 0;
    for (const std::uint32_t self : {0xB000u, 0xA000u}) {
        call.gpr[3] = self;
        call.fpr[1] = dt;
        motorstorm_observe_apply_ragdoll(&call);
        step.gpr[3] = self;
        motorstorm_observe_ik_fixup(&step);
    }
}

// The ragdoll base of the player rider (MS_VEHICLE_STEP_FIXTURE_TEST=ragdiag
// and =ragdiagarms) with the character update per tick. Frame 0 has no
// capture: the natural call of the game captures the race site and runs the
// body at tick index 0 with dt 0. Frame 1 has two ticks: the rider runs at
// tick index 0 and at index 1; the call of the game does nothing. Frame 2
// has no tick: the natural call runs the body at index 0; the ApplyRagdoll
// of the rider takes its init branch there. The CharacterSystem is 0x3B00
// behind the cell at TOC + 0x18BC with TOC 0x2000; the game calls it at
// 0x004EBF04. The frame of ApplyRagdoll ends at 0xBF00;
// its back chain word holds 0xC000. With `arms` the IK plays and the [arm]
// line prints for the rider.
void ragdiagTest(bool arms) {
    armDtGuest();
    armPlaysArms = arms;
    put(0x8090, 0x80A0); // Another pose: its model-space array.
    put(0xA000 + 0x5C, 0x8080); // The pose of the other character is that pose.
    put(0x9100 + 0x14, 0x9300); // The hkRagdollInstance of the rider.
    put(0x9900 + 0x14, 0x9A00); // That of the other character.
    put(0xBF00, 0xC000);
    ppu_context race{};
    race.gpr[2] = 0x2000;
    race.gpr[3] = 0x3B00;
    race.gpr[5] = 1;
    race.lr = 0x004EBF04;
    put(0x38BC, 0x3A00);
    put(0x3A00, 0x3B00);
    ppu_context entry = race;
    ragdiagOn = 1;
    character_tick::frame();
    entry.fpr[1] = 0.0; // dt 0: no prediction; X is not finite.
    if (character_tick::skip(&race, ragdiagTick)) std::abort();
    ragdiagTick(&entry);
    character_tick::frame();
    character_tick::tick(&entry, 0.5f);
    character_tick::tick(&entry, 0.5f);
    // Two ticks ran: the call of the game does nothing.
    if (!character_tick::skip(&race, ragdiagTick)) std::abort();
    character_tick::frame();
    entry.fpr[1] = 0.5;
    if (character_tick::skip(&race, ragdiagTick)) std::abort();
    ragdiagTick(&entry);
    std::puts("ragdiag ok");
}

std::chrono::steady_clock::time_point motorstorm_vehicle_step_fixture_now() {
    fixtureClock += std::chrono::milliseconds(400);
    return std::chrono::steady_clock::time_point(fixtureClock);
}

int main() {
    try {
        // The arm trace of MS_VEHICLE_STEP_FIXTURE_TEST=arm.
        if (std::getenv("MS_VEHICLE_STEP_FIXTURE_TEST")) {
            if (std::strcmp(std::getenv("MS_VEHICLE_STEP_FIXTURE_TEST"), "armlimit") == 0)
                armLimitTest();
            else if (std::strcmp(std::getenv("MS_VEHICLE_STEP_FIXTURE_TEST"), "armtick") == 0)
                perTickTest();
            else if (std::strcmp(std::getenv("MS_VEHICLE_STEP_FIXTURE_TEST"), "ardt") == 0)
                armDtTest();
            else if (std::strcmp(std::getenv("MS_VEHICLE_STEP_FIXTURE_TEST"), "ardtcount") == 0)
                armDtCountTest();
            else if (std::strcmp(std::getenv("MS_VEHICLE_STEP_FIXTURE_TEST"), "ardtplan") == 0)
                armDtPlanTest();
            else if (std::strcmp(std::getenv("MS_VEHICLE_STEP_FIXTURE_TEST"), "ardrive") == 0)
                armDriveTest();
            else if (std::strcmp(std::getenv("MS_VEHICLE_STEP_FIXTURE_TEST"), "ablend") == 0)
                armBlendTest();
            else if (std::strcmp(std::getenv("MS_VEHICLE_STEP_FIXTURE_TEST"), "ragdiag") == 0)
                ragdiagTest(false);
            else if (std::strcmp(std::getenv("MS_VEHICLE_STEP_FIXTURE_TEST"), "ragdiagarms") == 0)
                ragdiagTest(true);
            else
                armTest();
            return 0;
        }
        // The other values of MS_VEHICLE_TRAJECTORY go through the hook.
        // The fidelity log of MS_VEHICLE_FIDELITY=1 goes through the hook.
        const char* fidelity = std::getenv("MS_VEHICLE_FIDELITY");
        if (fidelity && std::strcmp(fidelity, "1") == 0) {
            fidelityTest();
            return 0;
        }
        // The fidelity log with riders of MS_VEHICLE_FIDELITY=2 goes through the hook.
        if (fidelity && std::strcmp(fidelity, "2") == 0) {
            fidelityRiderTest();
            return 0;
        }
        // The fidelity log with the IK inside the world step of
        // MS_VEHICLE_FIDELITY=3 and =4 (MS_ARM_TRACE=1).
        if (fidelity && (!std::strcmp(fidelity, "3") || !std::strcmp(fidelity, "4"))) {
            fidelityRiderStepTest();
            return 0;
        }
        const char* trajectory = std::getenv("MS_VEHICLE_TRAJECTORY");
        if (trajectory && std::strcmp(trajectory, "1") == 0) {
            trajectoryTest();
            return 0;
        }
        if (std::getenv("MS_PHYSICS_HZ")) {
            clockTest();
            if (physics_clock::wholeTickFrames()) secondUpdateTest();
            return 0;
        }
        for (const Frame& frame : frames) {
            current = &frame;
            ppu_context context{};
            motorstorm_observe_havok_update(&context);
        }
    } catch (const std::exception& error) {
        std::printf("message=%s\n", error.what());
        return 0;
    }
    std::printf("calls=%d/%d/%d/%d/%d/%d reads=%d\n", calls[0], calls[1], calls[2], calls[3],
                calls[4], calls[5], reads);
    return 0;
}
'''
# Calls of update, step, pre, velocity, car and bike; reads of count and unit words.
CALLED = "calls=7/18/14/14/6/7 reads=0\n"
OBSERVED = "calls=7/18/14/14/6/7 reads=28\n"
# First line: frames 1 to 4 (A, B, C, D). Frame 1 starts the clock and its
# counts stay in the line.
LINE = ("[vstep] wall_us=1200000 frames=3 skip=1 substeps=1/1/0/1/0/0/0/1 pre=6 fixed=3 "
        "n=0/0/0/0/1/2/0/0/0/2/0/0/1/0 vel=6 chassis=5 car=2 bike=3 chassis_max_frame=3 "
        "pre_dt_ms=12.555/16.700 unit_ms=1.759/2.032 tid=N\n")
# Frames 5..7: A, A and B. The counters of the first line are reset.
# The entry without a step of the first line: frame C, the third entry. Its
# step of T1 is 0. The clock is off, so there is no plan.
SKIPPED = ("[vskip] entry=3 serial=0 plan=0 prev=0 left=0 frame_us=0 t1_us=0 t1_s=0 paused=0 "
           "mode=00001000 rate=1.000000 mode_step=33333 step_mode=0 flag_object=00005000 "
           "flag=1 lr=00000000 f1=0000000000000000 f1_f=0 construct=00000000 tid=N\n")
NEXT = ("[vstep] wall_us=1200000 frames=3 skip=0 substeps=0/2/0/1/0/0/0/0 pre=8 fixed=4 "
        "n=0/0/0/0/2/2/0/0/0/4/0/0/0/0 vel=8 chassis=8 car=4 bike=4 chassis_max_frame=3 "
        "pre_dt_ms=12.520/16.700 unit_ms=1.863/2.032 tid=N\n")
REJECTED = f"message={MESSAGE}\n"
# The clock of MS_PHYSICS_HZ=30: one line for the steps that the limit drops.
CLOCK = ("clock ok\n", "[physics] dropped_us=233333\n")
# One clock for all (MS_FRAME_TICKS unset or 1 with the clock): the same
# lines, then the second HavokUpdate of a frame.
ONE_CLOCK = ("clock ok\none clock ok\n", "[physics] dropped_us=233333\n")
# One step of the trajectory of MS_VEHICLE_TRAJECTORY=1 with the clock of
# 30 Hz. The identifier of the host thread is N.
STEP = ("[vtraj] f=%d k=%d step_ms=33.333 pl=00F0C104 n=2 "
        "id=00F0C0FF p=0 ty=2 pos=1.500,-2.250,300.125 "
        "rot=1.000,0.000,0.000,0.000,1.000,0.000,0.000,0.000,1.000 "
        "lin=0.500,-0.250,12.750 ang=0.125,-0.500,2.500 "
        "id=00F0C104 p=1 ty=1 pos=-40.750,3.500,-1200.500 "
        "rot=0.000,0.000,1.000,0.000,1.000,0.000,-1.000,0.000,0.000 "
        "lin=1.250,0.750,-8.500 ang=-0.750,0.625,-1.125 tid=N\n")
# Frame 2 has a camera update but no new physics tick.
CAMERA = ("[vcam] f=%d k=3 cam=00008000 id=00F0C104 mode=17 span=1 "
          "spring1=1.500,-2.000,3.500 spring2=-4.250,5.000,6.125 body=run tid=N\n")
# The line of frame 1 prints at the first chase call of frame 2. The fixture
# has no camera object, so the line has no basis.
FRAME_CAMERA = ("[vcamf] n=1 f=1 k0=3 k=3 calls=1 spring1=1.500,-2.000,3.500 "
                "spring2=-4.250,5.000,6.125 look=7.250,-8.500,9.125 tid=N\n")
TRAJECTORY = ("".join(STEP % (1, k) for k in range(1, 4))
              + "[vcam-init] f=1 k=3 cam=00008000 lr=0020B998 value=235.500 limit=200.000 tid=N\n"
              + CAMERA % 1
              + "[vcam-init] f=2 k=3 cam=00008000 lr=0020B978 value=0.000 limit=0.000 tid=N\n"
              + FRAME_CAMERA + CAMERA % 2 + STEP % (3, 4))
# One clock for all: the entry of frame 1 has no previous plan and runs no
# tick. The chase call of frame 1 runs no body: the line prints body=skip,
# and the chase body of the fixture did not write the springs. The entry of
# frame 2 runs the three ticks of frame 1. No last chase call exists, so the
# span of frame 2 is 1, and frame 1 has no frame line. The entry of frame 4
# runs the tick of frame 3.
ONE_CLOCK_SKIP_CAMERA = ("[vcam] f=1 k=0 cam=00008000 id=00F0C104 mode=17 span=1 "
                         "spring1=0.000,0.000,0.000 spring2=0.000,0.000,0.000 body=skip tid=N\n")
ONE_CLOCK_TRAJECTORY = (ONE_CLOCK_SKIP_CAMERA
                        + "".join(STEP % (2, k) for k in range(1, 4))
                        + "[vcam-init] f=2 k=3 cam=00008000 lr=0020B978 value=0.000 limit=0.000 tid=N\n"
                        + CAMERA % 2 + STEP % (4, 4))
TRAJECTORY_REJECTED = f"message={TRAJECTORY_VARIABLE} must be 0 or 1\n"
TRAJECTORY_CLOCK = f"message={TRAJECTORY_VARIABLE} needs MS_PHYSICS_HZ=30\n"
# The fidelity log with MS_TICK_PATTERN=1 (MS_VEHICLE_FIDELITY=1): the line
# of the pattern, then the tick line and one vehicle line per tick. The
# frames 2, 3 and 4 run one tick each. The tick counter starts at 7. The hash
# is FNV-1a 64 over the id and the 13 floats of each vehicle with a body.


def fidelity_fnv(data):
    value = 14695981039346656037
    for byte in data:
        value = ((value ^ byte) * 1099511628211) & 0xFFFFFFFFFFFFFFFF
    return value


FIDELITY_BYTES = struct.pack(
    "<I3f4f3f3fI3f4f3f3f", 0x00F0C0FF, 1.5, -2.25, 300.125, 0, 0, 0, 1, .5, -.25, 12.75, .125, -.5, 2.5,
    0x00F0C104, -40.75, 3.5, -1200.5, 0, 0, 0, 1, 1.25, .75, -8.5, -.75, .625, -1.125)
FIDELITY_HASH = fidelity_fnv(FIDELITY_BYTES)
FIDELITY_VEHICLES = (
    "[fidv] k=%d id=00F0C0FF px=1.5 py=-2.25 pz=300.125 qx=0 qy=0 qz=0 qw=1 "
    "vx=0.5 vy=-0.25 vz=12.75 wx=0.125 wy=-0.5 wz=2.5\n"
    "[fidv] k=%d id=00F0C104 px=-40.75 py=3.5 pz=-1200.5 qx=0 qy=0 qz=0 qw=1 "
    "vx=1.25 vy=0.75 vz=-8.5 wx=-0.75 wy=0.625 wz=-1.125\n")
FIDELITY = "[physics] pattern=1\n" + "".join(
    f"[fid] k={k} h={FIDELITY_HASH:016x}\n" + FIDELITY_VEHICLES % (k, k) for k in (7, 8, 9))
# The fidelity log with riders (MS_VEHICLE_FIDELITY=2): the tick 7 holds the
# rider of the car and the rider of the bike with the vehicleID of their
# driver entry, and their four bones (mid and end bone of arm 0, then of arm
# 1). The ticks 8 and 9 hold no rider.
RIDER_HASH = fidelity_fnv(FIDELITY_BYTES + struct.pack(
    "<II12fII12f", 0x00F0C0FF, 0xB000, 1.25, -2.5, 3.75, 4.5, 5.25, -6.125, 7, 8, 9, -.5, .25, -.125,
    0x00F0C104, 0xA000, 10, 20, 30, 40, 50, 60, -70, -80, -90, .1, .2, .3))
FIDELITY_RIDERS = (
    "[fidb] k=%d id=00F0C0FF ch=0000B000 b0=1.25,-2.5,3.75 b1=4.5,5.25,-6.125 b2=7,8,9 "
    "b3=-0.5,0.25,-0.125\n"
    "[fidb] k=%d id=00F0C104 ch=0000A000 b0=10,20,30 b1=40,50,60 b2=-70,-80,-90 "
    "b3=0.100000001,0.200000003,0.300000012\n")
FIDELITY_WITH_RIDERS = ("[physics] pattern=1\n"
                        + f"[fid] k=7 h={RIDER_HASH:016x}\n" + FIDELITY_VEHICLES % (7, 7)
                        + FIDELITY_RIDERS % (7, 7)
                        + "".join(f"[fid] k={k} h={FIDELITY_HASH:016x}\n" + FIDELITY_VEHICLES % (k, k)
                                  for k in (8, 9)))
# The fidelity log with the IK inside the world step (MS_VEHICLE_FIDELITY=3,
# and =4 with MS_ARM_TRACE=1): each of the ticks 7, 8 and 9 holds the rider
# of the car and the rider of the bike. The arm trace prints no [arm] line.
FIDELITY_RIDERS_IN_STEP = ("[physics] pattern=1\n" + "".join(
    f"[fid] k={k} h={RIDER_HASH:016x}\n" + FIDELITY_VEHICLES % (k, k) + FIDELITY_RIDERS % (k, k)
    for k in (7, 8, 9)))
# The arm trace of the fixture: one line for the rider of the player. Each
# thread hash (st, nt, lt) reads as T1, T2 and so on, in order of value.
ARM = ("[arm] f=5 k=7 hf=4 hk=7 tid=N st=T1 player=00020005 self=0000B000 h=00008800"
       " | L0=t=200.250,201.250,202.250 u=203.250,204.250,205.250 b=2,3,4,5 w=0.750 r8=1 r9=0"
       " pre=2.500,4.000,-2.000|3.750,6.000,-3.000|4.750,8.000,-4.000|5.750,10.000,-5.000"
       " post=3.000,4.000,-2.000|3.750,6.000,-3.000|4.750,8.000,-4.000|5.750,10.000,-5.000"
       " bs=-1,-1,1,-1 q=0.500,0.000,0.000,0.000"
       " | L1=t=206.250,207.250,208.250 u=209.250,210.250,211.250 b=7,8,9,4096 w=1.000 r8=0 r9=1"
       " pre=7.750,14.000,-7.000|8.750,16.000,-8.000|9.750,18.000,-9.000|0.000,0.000,0.000"
       " post=8.000,14.000,-7.000|8.750,16.000,-8.000|9.750,18.000,-9.000|0.000,0.000,0.000"
       " bs=-1,-1,0,-1 q=0.250,0.000,0.000,0.000"
       " | foot=300.500,301.500,302.500|303.500,304.500,305.500"
       " | nodes=3@100.500,0.500,0.250 4@101.500,1.500,0.250 5@102.500,2.500,0.250"
       " 6@0.000,0.000,0.000 hflag=1 | m110=10.500,0.250,-1.125 m150=11.500,1.250,-2.125"
       " m1D0=12.500,2.250,-3.125 m250=13.500,3.250,-4.125 m2D0=14.500,4.250,-5.125"
       " | jobs native=5 nt=T1 lifted=2 lt=T1 -> native=6 nt=T1 lifted=3 lt=T1"
       " | havok t=0 s=1 dtms=16.700"
       " | rag a=1 fb=1 cd=3 w=0.800 target=0.800 step=0.025 after=0.800 state=2"
       " | R0 pre=3.500,6.000,-3.000 post=3.750,6.000,-3.000 rb=1 d=0.030"
       " bp=5.530,5.000,0.000 bv=0.250,-0.500,0.750 ap=11.000,5.000,0.000 av=0.250,-0.500,0.750"
       " | R1 -\n")
ARM_ZERO = ARM.replace("step=0.025 after=0.800", "step=0.025 after=0.000")
# The dt tests of the fixture (MS_VEHICLE_STEP_FIXTURE_TEST=ardt and
# =ardtcount). Each round is one frame: ApplyRagdoll of the rider (controller
# 0x9100) with the frame dt, IKFixUp of the rider, then ApplyRagdoll of the
# other character (controller 0x9900). A round holds the frame dt, the ticks
# of the Havok entry, the frame f and the tick k of the [ardt] line. The
# stand-ins print the dt of the feedback call and the dt of ApplyRagdoll.
# With the switch on and ticks in the entry the feedback of the rider gets
# the tick dt (33.333 ms); the other rounds keep the frame dt.
DT_TEST = ((0.0333, 3, 2, 3), (0.0667, 1, 3, 4), (0.1, 0, 4, 4), (0.0334, 1, 5, 5), (0.0, 2, 6, 7),
           (0.0333, 0, 7, 7), (0.0667, 3, 8, 10))
# The counter test: 60 rounds with the frame dt 0.0167. The first round runs
# the three ticks of the plan of the warm-up, each other round one tick: the
# tick k is 3 in round 0 and r + 3 in round r. The rounds 3, 8, 13 and so on
# pass the controller 0x9500 to the feedback of both characters, with the
# switch on or off: the observer must keep the frame dt of the rider.
DT_COUNT_ROUNDS = tuple((0.0167, 3 if r == 0 else 1, r + 2, r + 3) for r in range(60))
DT_COUNT_WRONG = tuple(r for r in range(60) if r % 5 == 3)
COUNT_TEXT = ("starts=%d active_true=%d feedback_calls=%d pointer_mismatch=%d called_true=%d "
              "end_runs=%d line_prints=%d")


def count_line(counts, total):
    """One [ardtc] line: the counters of the second, then those of the ride."""
    return "[ardtc] " + COUNT_TEXT % counts + " total " + COUNT_TEXT % total + " tid=N\n"


def count_lines(traced):
    """The two counters lines of the counter test, each behind the number of
    [ardt] lines that print before it. The game second changes in the rounds
    27 and 57 (k = 30 and 60). The line prints at the end of the call of the
    rider of that round: the call already counts its start, its feedback call
    and its end. Its [ardt] line prints after it. `traced`: MS_ARM_TRACE=1
    prints the [ardt] lines; without the trace line_prints is 0."""
    first = (55, 28, 55, 5, 23, 23, 22 if traced else 0)
    second = (60, 30, 60, 6, 24, 24, 24 if traced else 0)
    return ((22, count_line(first, first)),
            (46, count_line(second, tuple(a + b for a, b in zip(first, second)))))


def dt_output(rounds, on, wrong=(), end="ardt ok\n", after=()):
    """stdout and stderr of a dt test. `on`: MS_ARM_RAGDOLL_DT_TICK=1. The
    rounds in `wrong` pass the controller 0x9500 to the feedback of the rider.
    `after`: (count, text) pairs; a text follows the count-th stderr line."""
    out = lines = ""
    following = dict(after)
    printed = 0
    for r, (dt, ticks, frame, tick) in enumerate(rounds):
        other = r in wrong
        ticked = on and not other and ticks
        feedback = "0.0333" if ticked else "%.4f" % dt
        controller = "9500" if other else "9100"
        out += f"[fe] ctl={controller} dt={feedback}\n[fa] self=B000 dt=%.4f\n" % dt
        out += "[fe] ctl=%s dt=%.4f\n[fa] self=A000 dt=%.4f\n" % ("9500" if other else "9900", dt, dt)
        if on and not other:
            lines += ("[ardt] f=%d k=%d hk=%d ticks=%d frame_dt=%.3f tick_dt=%.3f "
                      "err0=2449.490 err1=2449.490\n"
                      % (frame, tick, tick, ticks, dt * 1000, (1 / 30) * 1000 if ticks else dt * 1000))
            printed += 1
            lines += following.get(printed, "")
    return out + end, lines


ARDT_OUT, ARDT = dt_output(DT_TEST, True)
ARDT_OUT_OFF, ARDT_OFF = dt_output(DT_TEST, False)
ARDT_COUNT_OUT, ARDT_COUNT = dt_output(DT_COUNT_ROUNDS, True, DT_COUNT_WRONG, "ardtcount ok\n", count_lines(True))
ARDT_COUNT_OUT_OFF, ARDT_COUNT_OFF = dt_output(DT_COUNT_ROUNDS, False, DT_COUNT_WRONG, "ardtcount ok\n")
ARDT_COUNT_NOTRACE = "".join(line for _, line in count_lines(False))
# The dt plan test of the fixture (MS_VEHICLE_STEP_FIXTURE_TEST=ardtplan).
# Each round is one frame: ApplyRagdoll of the rider (controller 0x9100) with
# the frame dt 0.0167, IKFixUp of the rider, then ApplyRagdoll of the other
# character (controller 0x9900). With MS_ARM_RAGDOLL_DT_PLAN=1 the feedback
# of the rider gets the horizon of its command: the world time of the ticks
# of the plan of the frame. The stand-ins print the dt of the feedback call
# and the dt of ApplyRagdoll; the test prints the ticks of the plan. A round
# of PLAN_ROUNDS holds the ticks of its plan and the horizon in seconds. A
# round without a tick gets the horizon of the predicted plan of the next
# frame. Units of the clock: 1/30 microsecond, a tick is 1,000,000 units;
# the wall time in microseconds times 30 is the time of a frame.
def f32(value):
    """The value as a 32-bit float: the type of the horizon."""
    return struct.unpack("f", struct.pack("f", value))[0]


PLAN_UNITS = 30 * 1000000.0
PLAN_ONE = f32(1000000.0 / PLAN_UNITS)  # one tick at rate 1
PLAN_TICK_SLOW = f32(0.5 / 30)  # a later tick at rate 0.5


def plan_first(scaled, needed, rate):
    """firstSeconds of a plan: the world time from the state of the clock
    (`scaled` units) to the end of the first tick of the plan. `needed` is
    the units of that tick."""
    return f32((scaled + needed * rate) / PLAN_UNITS)


def plan_entry(ticks, first=PLAN_ONE, tick=PLAN_ONE):
    """The ticks of a plan and its horizon. A plan without a tick has the
    horizon of a plan of one tick: the predicted plan, or one tick."""
    return ticks, f32(first + ((ticks or 1) - 1) * tick)


PLAN_ROUNDS = (
    # 0-3. Four rounds of the Deck at 24 presents per second: 1, 1, 1, 2 ticks.
    [plan_entry(1)] * 3 + [plan_entry(2)]
    # 4-7. Four rounds of 60 presents per second: no tick and one tick by
    # turns. A round without a tick predicts one tick.
    + [plan_entry(0), plan_entry(1)] * 2
    # 8, 9. Two rounds of 10 ms: no tick, and the predicted plan has no tick.
    # The horizon is one tick, not 0.
    + [plan_entry(0), plan_entry(0)]
    # 10-13. Irregular: 28,000, 20,000, 30,000 and 70,000 us give 1, 1, 0 and
    # 3 ticks. The plan of 30,000 us has no tick and predicts one tick.
    + [plan_entry(1), plan_entry(1), plan_entry(0), plan_entry(3)]
    # 14, 15. Rate 0.5 (the death cam): 35,000 and 30,000 us. The first tick
    # starts in the time of rate 1. The plan of 30,000 us has no tick and
    # predicts one tick of 16.667 ms.
    + [plan_entry(1, plan_first(40080, 959920, 0.5), PLAN_TICK_SLOW),
       plan_entry(0, plan_first(495040, 9920, 0.5), PLAN_TICK_SLOW)]
    # 16-18. Rate 1: 331 us ends the tick; 400,000 us is a stall above the
    # cap (8 ticks, one [physics] dropped_us line); then one round of the Deck.
    + [plan_entry(1, plan_first(495040, 9920, 1.0)), plan_entry(8), plan_entry(1)]
    # 19-22. Rate 0.5: four rounds of the Deck, 1, 1, 2, 1 ticks. The first
    # tick starts in the time of rate 1.
    + [plan_entry(1, plan_first(250020, 749980, 0.5), PLAN_TICK_SLOW),
       plan_entry(1, plan_first(250015, 499970, 0.5), PLAN_TICK_SLOW),
       plan_entry(2, plan_first(375020, 249960, 0.5), PLAN_TICK_SLOW),
       plan_entry(1, plan_first(25, 999950, 0.5), PLAN_TICK_SLOW)]
    # 23. Rate 1: 24,998 us ends the tick.
    + [plan_entry(1, plan_first(125030, 749940, 1.0))]
    # 24-61. 38 rounds of the Deck: 1, 1, 1, 2 ticks.
    + ([plan_entry(1)] * 3 + [plan_entry(2)]) * 9 + [plan_entry(1)] * 2)
PLAN_COUNT_TEXT = ("calls=%d ticks1=%d ticks2=%d ticks0=%d horizon_ms_min=%.1f "
                   "horizon_ms_mean=%.1f horizon_ms_max=%.1f")


def plan_count(rounds):
    """The counters of the [ardtp] line over rounds: calls, calls with a plan
    of 1, 2 or 0 ticks, and the lowest, mean and highest horizon in ms. The
    mean is the sum in the order of the calls over the count."""
    ms = [horizon * 1000.0 for _, horizon in rounds]
    return (len(rounds), sum(1 for ticks, _ in rounds if ticks == 1), sum(1 for ticks, _ in rounds if ticks == 2),
            sum(1 for ticks, _ in rounds if ticks == 0), min(ms), sum(ms) / len(ms), max(ms))


def plan_output(on):
    """stdout of the dt plan test. `on`: MS_ARM_RAGDOLL_DT_PLAN=1."""
    out = ""
    for r, (ticks, horizon) in enumerate(PLAN_ROUNDS):
        out += "[fe] ctl=9100 dt=%.4f\n[fa] self=B000 dt=0.0167\n[fp] r=%d plan=%d\n" % (horizon if on else 0.0167, r, ticks)
        out += "[fe] ctl=9900 dt=0.0167\n[fa] self=A000 dt=0.0167\n"
    return out + "ardtplan ok\n"


PLAN_DROPPED = "[physics] dropped_us=133333\n"
PLAN_OUT_ON, PLAN_OUT_OFF = plan_output(True), plan_output(False)


def plan_line_ends():
    """The rounds in which the [ardtp] line prints. The published tick is 3
    after the warm-up; the entry of a round runs the plan of the round
    before, so at the call of the rider of round r the tick is 3 plus the
    ticks of the plans of the rounds 0 to r - 1. The line prints in the
    first round of each new game second of 30 ticks."""
    tick, second, ends = 3, 0, []
    for r, (ticks, _) in enumerate(PLAN_ROUNDS):
        if tick // 30 != second:
            second = tick // 30
            ends.append(r)
        tick += ticks
    return ends


PLAN_ENDS = plan_line_ends()
assert PLAN_ENDS == [22, 47], PLAN_ENDS
# The [ardtp] lines with the switch on: the counters of each game second,
# then the counters of the ride.
PLAN_LINES_ON = PLAN_DROPPED + "".join(
    "[ardtp] " + PLAN_COUNT_TEXT % plan_count(PLAN_ROUNDS[start:end + 1]) + " total " +
    PLAN_COUNT_TEXT % plan_count(PLAN_ROUNDS[:end + 1]) + " tid=N\n"
    for start, end in zip([0] + [e + 1 for e in PLAN_ENDS[:-1]], PLAN_ENDS))
PLAN_LINES_OFF = PLAN_DROPPED
# The drive refreshed at each further tick (MS_VEHICLE_STEP_FIXTURE_TEST=ardrive):
# the rounds of the dt test, then 50 rounds of one tick with the frame dt
# 0.0333. Each round: the Havok entry (it runs the plan of the entry before),
# then ApplyRagdoll of the rider, IKFixUp of the rider, then ApplyRagdoll of
# the other character. The stand-in of DoRagdollFeedback calls the observer
# of driveToPose with r3 = the word at controller + 0x18 and r6 = 0x9400.
# With the switch on the natural call of the rider gets the tick dt when the
# entry had a tick, and each tick from the second on of an entry that follows
# a natural call prints one [fd] line with the saved transform. The rounds
# in `wrong` pass another driver (0x9600) to the drive of the rider: the
# observer saves nothing there. The first entry (3 ticks) follows no natural
# call: saved_missing is 2. The entry of round 4 runs 2 ticks and the entry
# of round 6 runs 3 ticks. The game second changes at the tick 30 (end of
# round 26) and at the tick 60 (end of round 56): two [armtdrive] lines. The
# other character makes one call in each round, after the line of its second:
# other_calls is 26 and 30. lr_miss, bad_bones and bad_align stay 0.
DRIVE_ROUNDS = DT_TEST + tuple((0.0333, 1, 0, 0) for _ in range(50))
DRIVE_WRONG = tuple(r for r in range(len(DRIVE_ROUNDS)) if r % 4 == 1)
DRIVE_CALL = "[fd] ctl=%s dt=%s wf=%d.000,0.000,0.000 r=1111,2222,3333 extra=%d\n"
DRIVE_LINE = ("[armtdrive] calls=%d extra=%d frames_extra=%d ticks_in_extra=%d bones=%d "
              "pointer_mismatch=%d saved_missing=%d nonfinite=%d other_calls=%d lr_miss=%d bad_bones=%d "
              "bad_align=%d tid=N\n")


def drive_output(rounds, on, wrong=(), skip=(), frame=False, nonfinite=()):
    """stdout and stderr of the drive test. `on`: MS_ARM_RAGDOLL_TICK_DRIVE=1.
    The rounds in `wrong` pass the driver 0x9600 to the drive of the rider.
    The rounds in `skip` run no ApplyRagdoll of the rider. `frame`: the test
    MS_VEHICLE_STEP_DRIVE_FRAME; its [fdr] line counts the extra calls. The
    saved call of a round in `nonfinite` has a NaN or inf word: an extra call
    that would use it does not run."""
    out = ""
    tick = saved_tick = 0
    saved = None
    calls = extra = frames = ticks_extra = mismatch = missing = others = refused = 0
    lines = ""
    checked = 0
    for r, (dt, ticks, _frame, _tick) in enumerate(rounds):
        for index in range(ticks):
            tick += 1
            if not index or not on:
                continue
            if saved is None or tick != saved_tick + index + 1:
                missing += 1
                continue
            if saved in nonfinite:
                refused += 1  # a NaN or inf word in the saved transform
                continue
            out += DRIVE_CALL % ("9200", "0.0333", saved + 1, 1)
            extra += 1
            checked += 1
            if index == 1:
                frames += 1
                ticks_extra += ticks
        if on and tick and tick % 30 == 0:
            lines += DRIVE_LINE % (calls, extra, frames, ticks_extra, 4, mismatch, missing, refused, others, 0, 0, 0)
            calls = extra = frames = ticks_extra = mismatch = missing = others = refused = 0
        other = r in wrong
        if r not in skip:
            natural = "0.0333" if on and ticks else "%.4f" % dt
            out += "[fe] ctl=9100 dt=%s\n" % natural
            if other:
                mismatch += 1
            else:
                calls += 1
                saved, saved_tick = r, tick
            out += DRIVE_CALL % ("9600" if other else "9200", natural, r + 1, 0)
            out += "[fa] self=B000 dt=%.4f\n" % dt
        out += "[fe] ctl=9900 dt=%.4f\n" % dt
        out += DRIVE_CALL % ("9600" if other else "9700", "%.4f" % dt, r + 1, 0)
        out += "[fa] self=A000 dt=%.4f\n" % dt
        others += 1  # the other character made one call that is not from the rider
    if frame:
        out += "[fdr] checked=%d bad=0\n" % checked
    return out + "ardrive ok\n", lines


DRIVE_OUT, DRIVE = drive_output(DRIVE_ROUNDS, True)
DRIVE_OUT_OFF, DRIVE_OFF = drive_output(DRIVE_ROUNDS, False)
DRIVE_OUT_WRONG, DRIVE_WRONG_LINES = drive_output(DRIVE_ROUNDS, True, DRIVE_WRONG)
DRIVE_SKIP = tuple(r for r in range(57) if r % 4 == 3)
DRIVE_OUT_SKIP, DRIVE_SKIP_LINES = drive_output(DRIVE_ROUNDS, True, (), DRIVE_SKIP)
# The frame of the extra call (MS_VEHICLE_STEP_DRIVE_FRAME): the same lines,
# and one [fdr] line before `ardrive ok` with the three extra calls.
DRIVE_OUT_FRAME, DRIVE_FRAME = drive_output(DRIVE_ROUNDS, True, frame=True)
# The finite guard (MS_VEHICLE_STEP_DRIVE_NAN): the rounds r % 4 == 1 pass inf
# in word 5 and NaN in word 9. The saved call of round 5 is such a call: the
# two extra calls of the entry of round 6 do not run. extra is 1, nonfinite is
# 2, and the entry of round 6 has no frame_extra.
DRIVE_NAN_ROUNDS = tuple(r for r in range(len(DRIVE_ROUNDS)) if r % 4 == 1)
DRIVE_OUT_NAN, DRIVE_NAN = drive_output(DRIVE_ROUNDS, True, nonfinite=DRIVE_NAN_ROUNDS)
DRIVE_ENV = {"MS_VEHICLE_STEP_FIXTURE_TEST": "ardrive", "MS_FRAME_TICKS": "1", "MS_PHYSICS_HZ": "30"}
# The cap of the blend weight (MS_VEHICLE_STEP_FIXTURE_TEST=ablend): the
# game values of the weight, the target and the step of the two controllers
# in the 30 rounds of the test.
BLEND_ROUNDS = tuple((0.3, 0.3, 0.025) if r == 5 else (0.95, 0.95, 0.025) if r == 9 else
                     (0.8, 0.8, 0.5) if r == 7 else (0.8, 0.8, 0.025) for r in range(30))
# The [armblend] line: the cap, the calls of the rider of the player, the
# lowest and the highest weight before the cap and the calls with a value
# above the cap. The line prints at the end of the call of the rider of round
# 27 (k = 30), after the count of that call.
BLEND_LINES = {40: "[armblend] cap=40 calls=28 lowest=0.300 highest=0.950 capped=27 tid=N\n",
               20: "[armblend] cap=20 calls=28 lowest=0.300 highest=0.950 capped=28 tid=N\n"}
BLEND_ENV = {"MS_VEHICLE_STEP_FIXTURE_TEST": "ablend", "MS_PHYSICS_HZ": "30", "MS_FRAME_TICKS": "1"}
BLEND_REJECTED = "message=MS_ARM_RAGDOLL_BLEND must be a number from 0 to 100\n"


def blend_output(cap):
    """stdout of the blend test. `cap` None keeps the game values; a number is
    the cap in percent, for the rider of the player (0xB000) only."""
    out = ""
    for weight, target, step in BLEND_ROUNDS:
        game = (weight, target, step)
        held = game if cap is None else tuple(value if value <= cap / 100 else cap / 100 for value in game)
        for self, fields in (("B000", held), ("A000", game)):
            out += "[bl] self=%s w=%.3f t=%.3f s=%.3f\n" % ((self,) + fields)
    return out + "ablend ok\n"


BLEND_GAME = blend_output(None)
BLEND_OUT = {cap: blend_output(cap) for cap in BLEND_LINES}
DT_ENV = {"MS_VEHICLE_STEP_FIXTURE_TEST": "ardt", "MS_ARM_TRACE": "1", "MS_FRAME_TICKS": "1", "MS_PHYSICS_HZ": "30"}
DT_COUNT_ENV = dict(DT_ENV, MS_VEHICLE_STEP_FIXTURE_TEST="ardtcount", MS_ARM_RAGDOLL_DT_TICK="1")
# The ragdoll drive with the time of the ticks it acts on (MS_VEHICLE_STEP_FIXTURE_TEST=ardtplan).
PLAN_ENV = {"MS_VEHICLE_STEP_FIXTURE_TEST": "ardtplan", "MS_FRAME_TICKS": "1", "MS_PHYSICS_HZ": "30"}
# The ragdoll base of the player rider (issue 333, chain L). The fixture
# tests ragdiag (no IK) and ragdiagarms (the IK plays) with the character
# update per tick. Four ApplyRagdoll calls of the rider: round 1 is the
# natural call of frame 0 with dt 0; rounds 2 and 3 are tick index 0 and 1
# of frame 1; round 4 is the natural call of frame 2 without the call of
# DoRagdollFeedback. Each round has one call of the other character at
# 0xA000. [au]: the dt that AnimatedObject::Update gets. [rg]: the call of
# DoRagdollFeedback after the frame stores of its stand-in: r1, the back
# chain at r1, r6 and r7 with their first word, and the translation rows.
# [rgx]: r1, r6 and r7 after the call.
RAG_ENV = {"MS_FRAME_TICKS": "1", "MS_PHYSICS_HZ": "30", "MS_CHARACTER_PER_TICK": "1"}
# The same without the character update per tick.
RAG_NO_TICK = {key: value for key, value in RAG_ENV.items() if key != "MS_CHARACTER_PER_TICK"}
# Round 1 of the rider: dt 0, no prediction.
RAG_B1 = ("[au] self=B000 dt=0.0000\n[fe] ctl=9100 dt=0.0000\n[rg] ctl=9100 r1=BF00 back=C000 r6=8000"
          " w6=A0000000 r7=8040 w7=A0000100 row6=11.0000,20.0000,30.0000"
          " row7=11.0000,20.0000,30.0000\n[rgx] r1=BF00 r6=8000 r7=8040\n")
# Round 1 of the other character.
RAG_A1 = ("[au] self=A000 dt=0.0000\n[fe] ctl=9900 dt=0.0000\n[rg] ctl=9900 r1=BF00 back=C000 r6=8000"
          " w6=A0000000 r7=8040 w7=A0000100 row6=11.0000,20.0000,30.0000"
          " row7=11.0000,20.0000,30.0000\n[rgx] r1=BF00 r6=8000 r7=8040\n")
# Round 2 of the rider: tick index 0 of frame 1.
RAG_B2 = ("[au] self=B000 dt=0.5000\n[fe] ctl=9100 dt=0.5000\n[rg] ctl=9100 r1=BF00 back=C000 r6=8000"
          " w6=A0000000 r7=8040 w7=A0000100 row6=12.0000,20.0000,30.0000"
          " row7=13.5000,19.2500,30.0000\n[rgx] r1=BF00 r6=8000 r7=8040\n")
# Round 2 of the other character.
RAG_A2 = ("[au] self=A000 dt=0.5000\n[fe] ctl=9900 dt=0.5000\n[rg] ctl=9900 r1=BF00 back=C000 r6=8000"
          " w6=A0000000 r7=8040 w7=A0000100 row6=12.0000,20.0000,30.0000"
          " row7=13.5000,19.2500,30.0000\n[rgx] r1=BF00 r6=8000 r7=8040\n")
# Round 3 of the rider: tick index 1 of frame 1.
RAG_B3 = ("[au] self=B000 dt=0.5000\n[fe] ctl=9100 dt=0.5000\n[rg] ctl=9100 r1=BF00 back=C000 r6=8000"
          " w6=A0000000 r7=8040 w7=A0000100 row6=13.0000,20.0000,30.0000"
          " row7=14.5000,19.2500,30.0000\n[rgx] r1=BF00 r6=8000 r7=8040\n")
# Round 3 of the other character.
RAG_A3 = ("[au] self=A000 dt=0.5000\n[fe] ctl=9900 dt=0.5000\n[rg] ctl=9900 r1=BF00 back=C000 r6=8000"
          " w6=A0000000 r7=8040 w7=A0000100 row6=13.0000,20.0000,30.0000"
          " row7=14.5000,19.2500,30.0000\n[rgx] r1=BF00 r6=8000 r7=8040\n")
# Round 4 of the other character.
RAG_A4 = ("[au] self=A000 dt=0.5000\n[fe] ctl=9900 dt=0.5000\n[rg] ctl=9900 r1=BF00 back=C000 r6=8000"
          " w6=A0000000 r7=8040 w7=A0000100 row6=14.0000,20.0000,30.0000"
          " row7=15.5000,19.2500,30.0000\n[rgx] r1=BF00 r6=8000 r7=8040\n")
# Round 4 of the rider: ApplyRagdoll takes its init branch and does not call
# DoRagdollFeedback.
RAG_B4 = "[au] self=B000 dt=0.5000\n"
# Round 3 with MS_RAG_BASE_FIRST_TICK=1: the call gets the base of round 2
# from the scratch frame at 0xBE20 (the matrices at 0xBE80 and 0xBEC0, the
# back chain at 0xBE20); r1, r6 and r7 come back after the call.
RAG_B3_BASE = ("[au] self=B000 dt=0.5000\n[fe] ctl=9100 dt=0.5000\n[rg] ctl=9100 r1=BE20 back=BF00 r6=BE80"
               " w6=A0000000 r7=BEC0 w7=A0000100 row6=12.0000,20.0000,30.0000"
               " row7=13.5000,19.2500,30.0000\n[rgx] r1=BF00 r6=8000 r7=8040\n")
# Round 3 with MS_RAG_NEXT_NOW=1 (also with MS_RAG_BASE_FIRST_TICK=1: that
# switch runs last): r7 keeps the matrix of r7 with the translation row of
# r6.
RAG_B3_NEXT = ("[au] self=B000 dt=0.5000\n[fe] ctl=9100 dt=0.5000\n[rg] ctl=9100 r1=BE20 back=BF00 r6=BE80"
               " w6=A0000000 r7=BEC0 w7=A0000100 row6=13.0000,20.0000,30.0000"
               " row7=13.0000,20.0000,30.0000\n[rgx] r1=BF00 r6=8000 r7=8040\n")
# Round 3 with MS_RAG_ANIM_HOLD=1: the animation update runs with dt 0;
# ApplyRagdoll keeps dt 0.5.
RAG_B3_HOLD = ("[au] self=B000 dt=0.0000\n[fe] ctl=9100 dt=0.5000\n[rg] ctl=9100 r1=BF00 back=C000 r6=8000"
               " w6=A0000000 r7=8040 w7=A0000100 row6=13.0000,20.0000,30.0000"
               " row7=14.5000,19.2500,30.0000\n[rgx] r1=BF00 r6=8000 r7=8040\n")
# Round 3 with the three switches on.
RAG_B3_ALL = ("[au] self=B000 dt=0.0000\n[fe] ctl=9100 dt=0.5000\n[rg] ctl=9100 r1=BE20 back=BF00 r6=BE80"
              " w6=A0000000 r7=BEC0 w7=A0000100 row6=13.0000,20.0000,30.0000"
              " row7=13.0000,20.0000,30.0000\n[rgx] r1=BF00 r6=8000 r7=8040\n")
RAG_HEAD = RAG_B1 + RAG_A1 + RAG_B2 + RAG_A2
RAG_TAIL = RAG_A3 + RAG_B4 + RAG_A4 + "ragdiag ok\n"
# The [chartick] line of the first frame.
RAG_CHARTICK = ("[chartick] mode=on frames=1 ticks=0 calls=0 skipped=0 natural=0 stale=0 zero_dt=0"
                " syncs=0 sync_stale=0 sync_r3=00000000 sync_toc=00000000 sync_ref=00000000 self=00000000\n")
# The line of a switch that acts, once per session; the message of a switch
# without the character update per tick, and its [chartick] line.
RAG_ANNOUNCE = "[ragdiag] %s=1\n"
RAG_NEEDS_TICK = ("message=MS_RAG_BASE_FIRST_TICK, MS_RAG_NEXT_NOW and "
                  "MS_RAG_ANIM_HOLD need MS_CHARACTER_PER_TICK=1\n")
RAG_OFF = "[chartick] mode=off\n"
# The four [arm] lines of the ragdiagarms test at trace level 1. At level 2
# each line ends with its rg record (RAG_RECORDS): A and Rm are the mid bone
# of arm 0 in the model-space array of the pose and in the output array of
# hkRagdollInstance::getPoseModelSpace (A1 and Rm1: arm 1); Tn and Tx are
# the translation rows of r6 and r7; X = (Tx - Tn) / dt. The q field reads
# the same array as A: the stand-ins of the four foreign calls write
# round + 10 into it after the two calls of DoRagdollFeedback.
RAG_ARM = ("[arm] f=0 k=0 hf=0 hk=0 tid=N st=T1 player=00020005 self=0000B000 h=00008800"
           " | L0=t=200.250,201.250,202.250 u=203.250,204.250,205.250 b=2,3,4,5 w=0.750 r8=1 r9=0"
           " pre=2.500,4.000,-2.000|3.750,6.000,-3.000|4.750,8.000,-4.000|5.750,10.000,-5.000"
           " post=3.000,4.000,-2.000|3.750,6.000,-3.000|4.750,8.000,-4.000|5.750,10.000,-5.000"
           " bs=-1,-1,1,-1 q=3.250,11.000,-3.250,0.000 | L1=t=206.250,207.250,208.250"
           " u=209.250,210.250,211.250 b=7,8,9,4096 w=1.000 r8=0 r9=1"
           " pre=7.750,14.000,-7.000|8.750,16.000,-8.000|9.750,18.000,-9.000|0.000,0.000,0.000"
           " post=8.000,14.000,-7.000|8.750,16.000,-8.000|9.750,18.000,-9.000|0.000,0.000,0.000"
           " bs=-1,-1,0,-1 q=8.250,11.000,-8.250,0.000"
           " | foot=300.500,301.500,302.500|303.500,304.500,305.500 | nodes=3@100.500,0.500,0.250"
           " 4@101.500,1.500,0.250 5@102.500,2.500,0.250 6@0.000,0.000,0.000 hflag=1"
           " | m110=10.500,0.250,-1.125 m150=11.500,1.250,-2.125 m1D0=12.500,2.250,-3.125"
           " m250=13.500,3.250,-4.125 m2D0=14.500,4.250,-5.125 | jobs native=5 nt=T1 lifted=2 lt=T1 ->"
           " native=6 nt=T1 lifted=3 lt=T1 | havok t=0 s=0 dtms=0.000 | rag a=1 fb=1 cd=3 w=0.800"
           " target=0.800 step=0.025 after=0.800 state=2 | R0 pre=3.500,6.000,-3.000"
           " post=3.750,6.000,-3.000 rb=1 d=0.030 bp=5.530,5.000,0.000 bv=0.250,-0.500,0.750"
           " ap=11.000,5.000,0.000 av=0.250,-0.500,0.750 | R1 -",
           "[arm] f=0 k=0 hf=0 hk=0 tid=N st=T1 player=00020005 self=0000B000 h=00008884"
           " | L0=t=200.250,201.250,202.250 u=203.250,204.250,205.250 b=2,3,4,5 w=0.750 r8=1 r9=0"
           " pre=3.000,4.000,-2.000|3.750,6.000,-3.000|4.750,8.000,-4.000|5.750,10.000,-5.000"
           " post=3.000,4.000,-2.000|3.750,6.000,-3.000|4.750,8.000,-4.000|5.750,10.000,-5.000"
           " bs=-1,-1,1,-1 q=3.250,12.000,-3.250,0.000 | L1=t=206.250,207.250,208.250"
           " u=209.250,210.250,211.250 b=7,8,9,4096 w=1.000 r8=0 r9=1"
           " pre=7.750,14.000,-7.000|8.750,16.000,-8.000|9.750,18.000,-9.000|0.000,0.000,0.000"
           " post=8.000,14.000,-7.000|8.750,16.000,-8.000|9.750,18.000,-9.000|0.000,0.000,0.000"
           " bs=-1,-1,0,-1 q=8.250,12.000,-8.250,0.000"
           " | foot=300.500,301.500,302.500|303.500,304.500,305.500 | nodes=3@0.000,0.000,0.000"
           " 4@0.000,0.000,0.000 5@0.000,0.000,0.000 6@0.000,0.000,0.000 hflag=0"
           " | m110=10.500,0.250,-1.125 m150=11.500,1.250,-2.125 m1D0=12.500,2.250,-3.125"
           " m250=13.500,3.250,-4.125 m2D0=14.500,4.250,-5.125 | jobs native=7 nt=T1 lifted=4 lt=T1 ->"
           " native=8 nt=T1 lifted=5 lt=T1 | havok t=0 s=0 dtms=0.000 | rag a=1 fb=1 cd=3 w=0.800"
           " target=0.800 step=0.025 after=0.800 state=2 | R0 - | R1 -",
           "[arm] f=0 k=0 hf=0 hk=0 tid=N st=T1 player=00020005 self=0000B000 h=00008884"
           " | L0=t=200.250,201.250,202.250 u=203.250,204.250,205.250 b=2,3,4,5 w=0.750 r8=1 r9=0"
           " pre=3.000,4.000,-2.000|3.750,6.000,-3.000|4.750,8.000,-4.000|5.750,10.000,-5.000"
           " post=3.000,4.000,-2.000|3.750,6.000,-3.000|4.750,8.000,-4.000|5.750,10.000,-5.000"
           " bs=-1,-1,1,-1 q=3.250,13.000,-3.250,0.000 | L1=t=206.250,207.250,208.250"
           " u=209.250,210.250,211.250 b=7,8,9,4096 w=1.000 r8=0 r9=1"
           " pre=7.750,14.000,-7.000|8.750,16.000,-8.000|9.750,18.000,-9.000|0.000,0.000,0.000"
           " post=8.000,14.000,-7.000|8.750,16.000,-8.000|9.750,18.000,-9.000|0.000,0.000,0.000"
           " bs=-1,-1,0,-1 q=8.250,13.000,-8.250,0.000"
           " | foot=300.500,301.500,302.500|303.500,304.500,305.500 | nodes=3@0.000,0.000,0.000"
           " 4@0.000,0.000,0.000 5@0.000,0.000,0.000 6@0.000,0.000,0.000 hflag=0"
           " | m110=10.500,0.250,-1.125 m150=11.500,1.250,-2.125 m1D0=12.500,2.250,-3.125"
           " m250=13.500,3.250,-4.125 m2D0=14.500,4.250,-5.125 | jobs native=9 nt=T1 lifted=6 lt=T1 ->"
           " native=10 nt=T1 lifted=7 lt=T1 | havok t=0 s=0 dtms=0.000 | rag a=1 fb=1 cd=3 w=0.800"
           " target=0.800 step=0.025 after=0.800 state=2 | R0 - | R1 -",
           "[arm] f=0 k=0 hf=0 hk=0 tid=N st=T1 player=00020005 self=0000B000 h=00008884"
           " | L0=t=200.250,201.250,202.250 u=203.250,204.250,205.250 b=2,3,4,5 w=0.750 r8=1 r9=0"
           " pre=3.000,4.000,-2.000|3.750,6.000,-3.000|4.750,8.000,-4.000|5.750,10.000,-5.000"
           " post=3.000,4.000,-2.000|3.750,6.000,-3.000|4.750,8.000,-4.000|5.750,10.000,-5.000"
           " bs=-1,-1,1,-1 q=3.250,13.000,-3.250,0.000 | L1=t=206.250,207.250,208.250"
           " u=209.250,210.250,211.250 b=7,8,9,4096 w=1.000 r8=0 r9=1"
           " pre=7.750,14.000,-7.000|8.750,16.000,-8.000|9.750,18.000,-9.000|0.000,0.000,0.000"
           " post=8.000,14.000,-7.000|8.750,16.000,-8.000|9.750,18.000,-9.000|0.000,0.000,0.000"
           " bs=-1,-1,0,-1 q=8.250,13.000,-8.250,0.000"
           " | foot=300.500,301.500,302.500|303.500,304.500,305.500 | nodes=3@0.000,0.000,0.000"
           " 4@0.000,0.000,0.000 5@0.000,0.000,0.000 6@0.000,0.000,0.000 hflag=0"
           " | m110=10.500,0.250,-1.125 m150=11.500,1.250,-2.125 m1D0=12.500,2.250,-3.125"
           " m250=13.500,3.250,-4.125 m2D0=14.500,4.250,-5.125 | jobs native=11 nt=T1 lifted=8 lt=T1 ->"
           " native=12 nt=T1 lifted=9 lt=T1 | havok t=0 s=0 dtms=0.000 | rag a=1 fb=1 cd=3 w=0.800"
           " target=0.800 step=0.025 after=0.800 state=2 | R0 - | R1 -",
)
RAG_RECORDS = (" | rg A=3.250,1.000,-3.250 Rm=3.125,-1.000,0.500 Tn=11.0000,20.0000,30.0000"
               " Tx=11.0000,20.0000,30.0000 X=- A1=8.250,1.000,-8.250 Rm1=8.125,-1.000,0.500",
               " | rg A=3.250,2.000,-3.250 Rm=3.125,-2.000,0.500 Tn=12.0000,20.0000,30.0000"
               " Tx=13.5000,19.2500,30.0000 X=3.0000,-1.5000,0.0000 A1=8.250,2.000,-8.250"
               " Rm1=8.125,-2.000,0.500",
               " | rg A=3.250,3.000,-3.250 Rm=3.125,-3.000,0.500 Tn=13.0000,20.0000,30.0000"
               " Tx=14.5000,19.2500,30.0000 X=3.0000,-1.5000,0.0000 A1=8.250,3.000,-8.250"
               " Rm1=8.125,-3.000,0.500",
               " | rg -",
)
RAG_LEVEL1 = RAG_CHARTICK + "".join(line + "\n" for line in RAG_ARM)
RAG_LEVEL2 = RAG_CHARTICK + "".join(line + record + "\n"
                                    for line, record in zip(RAG_ARM, RAG_RECORDS))
CASES = {
    # name: (MS_VEHICLE_STEP_LOG or None, stdout, stderr, other environment)
    "unset": (None, CALLED, "", {}),
    "zero": ("0", CALLED, "", {}),
    "one": ("1", OBSERVED, SKIPPED + LINE + NEXT, {}),
    # MS_FRAME_TICKS=0: the hook owns the accumulator, the step of before.
    "clock, trajectory unset": (None, *CLOCK, {"MS_PHYSICS_HZ": "30", "MS_FRAME_TICKS": "0"}),
    "clock, trajectory zero": (None, *CLOCK,
                               {"MS_PHYSICS_HZ": "30", TRAJECTORY_VARIABLE: "0", "MS_FRAME_TICKS": "0"}),
    "trajectory": (None, "trajectory ok\n", TRAJECTORY,
                   {"MS_PHYSICS_HZ": "30", TRAJECTORY_VARIABLE: "1", "MS_FRAME_TICKS": "0"}),
    # One clock for all: MS_FRAME_TICKS is unset (1 with the clock) or 1.
    "one clock, switch unset": (None, *ONE_CLOCK, {"MS_PHYSICS_HZ": "30"}),
    "one clock, switch one": (None, *ONE_CLOCK, {"MS_PHYSICS_HZ": "30", "MS_FRAME_TICKS": "1"}),
    "one clock, trajectory zero": (None, *ONE_CLOCK,
                                   {"MS_PHYSICS_HZ": "30", TRAJECTORY_VARIABLE: "0"}),
    # The fidelity log with the tick pattern 1: every frame plans one tick.
    "fidelity log": (None, "fidelity ok\n", FIDELITY,
                     {"MS_VEHICLE_FIDELITY": "1", "MS_FIDELITY_LOG": "1", "MS_TICK_PATTERN": "1",
                      "MS_PHYSICS_HZ": "30", "MS_FRAME_TICKS": "1"}),
    "fidelity riders": (None, "fidelity riders ok\n", FIDELITY_WITH_RIDERS,
                        {"MS_VEHICLE_FIDELITY": "2", "MS_FIDELITY_LOG": "1", "MS_TICK_PATTERN": "1",
                         "MS_PHYSICS_HZ": "30", "MS_FRAME_TICKS": "1"}),
    # The IK runs inside each world step: the rider lines print in each tick,
    # with the arm trace off and on.
    "fidelity riders in the step": (None, "fidelity riders in the step ok\n", FIDELITY_RIDERS_IN_STEP,
                                    {"MS_VEHICLE_FIDELITY": "3", "MS_FIDELITY_LOG": "1",
                                     "MS_TICK_PATTERN": "1", "MS_PHYSICS_HZ": "30", "MS_FRAME_TICKS": "1"}),
    "fidelity riders, arm trace": (None, "fidelity riders in the step ok\n", FIDELITY_RIDERS_IN_STEP,
                                   {"MS_VEHICLE_FIDELITY": "4", "MS_FIDELITY_LOG": "1",
                                    "MS_TICK_PATTERN": "1", "MS_PHYSICS_HZ": "30", "MS_FRAME_TICKS": "1",
                                    "MS_ARM_TRACE": "1"}),
    "one clock, trajectory": (None, "trajectory ok\n", ONE_CLOCK_TRAJECTORY,
                              {"MS_PHYSICS_HZ": "30", TRAJECTORY_VARIABLE: "1"}),
    "trajectory without the clock": (None, TRAJECTORY_CLOCK, "", {TRAJECTORY_VARIABLE: "1"}),
    # The arm trace of the fixture (MS_VEHICLE_STEP_FIXTURE_TEST=arm).
    "arm trace": (None, "arm ok\n", ARM, {"MS_VEHICLE_STEP_FIXTURE_TEST": "arm", "MS_ARM_TRACE": "1",
                                          "MS_PHYSICS_HZ": "30", "MS_FRAME_TICKS": "1"}),
    "arm trace blend zero": (None, "arm ok\n", ARM_ZERO,
                             {"MS_VEHICLE_STEP_FIXTURE_TEST": "arm", "MS_ARM_TRACE": "1",
                              "MS_PHYSICS_HZ": "30", "MS_FRAME_TICKS": "1",
                              "MS_ARM_RAGDOLL_BLEND_ZERO": "1"}),
    "arm trace off": (None, "arm ok\n", "", {"MS_VEHICLE_STEP_FIXTURE_TEST": "arm",
                                             "MS_PHYSICS_HZ": "30", "MS_FRAME_TICKS": "1"}),
    # The arm limit of the fixture (MS_VEHICLE_STEP_FIXTURE_TEST=armlimit).
    "arm limit": (None, '[lim] r=1 x=0.000 q=0.000,1.000\n[lim] r=2 x=0.003 q=0.022,1.000\n[lim] r=3 x=0.007 q=0.043,0.999\n[lim] r=4 x=0.300 q=0.500,0.866\n[lim] r=5 x=0.303 q=0.481,0.876\n[lim] r=6 x=0.307 q=0.462,0.887\n[lim] r=7 x=0.600 q=0.766,0.643\n[lim] r=8 x=0.700 q=0.866,0.500\n[lim] r=9 x=0.800 q=0.940,0.342\n[lim] r=10 x=0.803 q=0.947,0.321\n[lim] r=11 x=1.000 q=0.996,0.087\n[lim] r=12 x=1.100 q=0.996,-0.087\n[lim] r=13 x=1.200 q=0.966,-0.259\n[lim] r=14 x=1.300 q=0.940,-0.342\n[lim] r=15 x=1.400 q=0.866,-0.500\n[lim] r=16 x=1.500 q=0.766,-0.643\n[lim] r=17 x=1.600 q=0.643,-0.766\n[lim] r=18 x=1.700 q=0.500,-0.866\n[lim] r=19 x=1.720 q=0.383,-0.924\n[lim] r=20 x=1.900 q=0.174,-0.985\narmlimit ok\n', '[armlim] lines=16 bones=44 clamped=15 pos_mm=196.7 rot_deg=50.0\n[armlim] lines=2 bones=6 clamped=3 pos_mm=100.0 rot_deg=20.0\n',
                  {"MS_VEHICLE_STEP_FIXTURE_TEST": "armlimit", "MS_ARM_RAGDOLL_POS_LIMIT": "0.2",
                   "MS_ARM_RAGDOLL_ROT_LIMIT": "150", "MS_PHYSICS_HZ": "30", "MS_FRAME_TICKS": "1"}),
    "arm limit off": (None, '[lim] r=1 x=0.000 q=0.000,1.000\n[lim] r=2 x=0.100 q=0.174,0.985\n[lim] r=3 x=0.200 q=0.342,0.940\n[lim] r=4 x=0.300 q=0.500,0.866\n[lim] r=5 x=0.400 q=0.087,0.996\n[lim] r=6 x=0.500 q=-0.342,-0.940\n[lim] r=7 x=0.600 q=0.766,0.643\n[lim] r=8 x=0.700 q=0.866,0.500\n[lim] r=9 x=0.800 q=0.940,0.342\n[lim] r=10 x=0.900 q=0.985,0.174\n[lim] r=11 x=1.000 q=0.996,0.087\n[lim] r=12 x=1.100 q=0.996,-0.087\n[lim] r=13 x=1.200 q=0.966,-0.259\n[lim] r=14 x=1.300 q=0.940,-0.342\n[lim] r=15 x=1.400 q=0.866,-0.500\n[lim] r=16 x=1.500 q=0.766,-0.643\n[lim] r=17 x=1.600 q=0.643,-0.766\n[lim] r=18 x=1.700 q=0.500,-0.866\n[lim] r=19 x=1.800 q=0.342,-0.940\n[lim] r=20 x=1.900 q=0.174,-0.985\narmlimit ok\n', "",
                      {"MS_VEHICLE_STEP_FIXTURE_TEST": "armlimit",
                       "MS_PHYSICS_HZ": "30", "MS_FRAME_TICKS": "1"}),
    # The ragdoll feedback per tick (MS_VEHICLE_STEP_FIXTURE_TEST=armtick).
    "arm per tick": (None, '[fb] self=4000 toc=20000 b=0 dt=0.0500 pose=1.0 tick=0\n[fb] self=4400 toc=10000 b=1 dt=0.0500 pose=1.0 tick=0\n[fb] self=4800 toc=30000 b=0 dt=0.0500 pose=1.0 tick=0\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=2.0 tick=1\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=2.0 tick=1\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=2.0 tick=1\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=3.0 tick=2\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=3.0 tick=2\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=3.0 tick=2\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=4.0 tick=3\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=4.0 tick=3\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=4.0 tick=3\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=4.0 tick=4\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=4.0 tick=4\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=4.0 tick=4\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=6.0 tick=5\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=6.0 tick=5\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=6.0 tick=5\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=6.0 tick=6\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=6.0 tick=6\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=6.0 tick=6\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=7.0 tick=7\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=7.0 tick=7\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=8.0 tick=8\n[fb] self=4400 toc=10000 b=1 dt=0.0500 pose=8.0 tick=8\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=9.0 tick=9\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=9.0 tick=10\n[fb] self=4400 toc=10000 b=1 dt=0.0500 pose=9.0 tick=10\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=9.0 tick=10\n[fb] self=4400 toc=10000 b=1 dt=0.0500 pose=10.0 tick=10\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=11.0 tick=11\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=11.0 tick=11\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=11.0 tick=11\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=12.0 tick=12\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=12.0 tick=12\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=12.0 tick=12\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=12.0 tick=13\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=12.0 tick=13\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=12.0 tick=13\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=13.0 tick=14\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=13.0 tick=14\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=13.0 tick=14\n[fb] self=4000 toc=20000 b=0 dt=0.0500 pose=14.0 tick=14\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=15.0 tick=15\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=15.0 tick=15\n[fb] self=4000 toc=20000 b=0 dt=0.0500 pose=15.0 tick=16\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=15.0 tick=16\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=15.0 tick=16\n[fb] self=4000 toc=20000 b=0 dt=0.0500 pose=16.0 tick=17\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=16.0 tick=17\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=16.0 tick=17\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=18.0 tick=18\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=18.0 tick=18\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=18.0 tick=18\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=18.0 tick=19\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=18.0 tick=19\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=18.0 tick=19\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=19.0 tick=20\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=19.0 tick=20\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=19.0 tick=20\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=19.0 tick=21\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=19.0 tick=21\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=19.0 tick=21\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=20.0 tick=22\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=20.0 tick=22\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=20.0 tick=22\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=20.0 tick=23\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=20.0 tick=23\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=20.0 tick=23\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=21.0 tick=24\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=21.0 tick=24\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=21.0 tick=24\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=21.0 tick=25\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=21.0 tick=25\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=21.0 tick=25\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=22.0 tick=26\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=22.0 tick=26\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=22.0 tick=26\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=22.0 tick=27\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=22.0 tick=27\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=22.0 tick=27\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=23.0 tick=28\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=23.0 tick=28\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=23.0 tick=28\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=23.0 tick=29\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=23.0 tick=29\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=23.0 tick=29\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=24.0 tick=30\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=24.0 tick=30\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=24.0 tick=30\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=24.0 tick=31\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=24.0 tick=31\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=24.0 tick=31\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=25.0 tick=32\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=25.0 tick=32\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=25.0 tick=32\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=25.0 tick=33\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=25.0 tick=33\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=25.0 tick=33\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=26.0 tick=34\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=26.0 tick=34\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=26.0 tick=34\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=26.0 tick=35\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=26.0 tick=35\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=26.0 tick=35\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=27.0 tick=36\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=27.0 tick=36\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=27.0 tick=36\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=27.0 tick=37\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=27.0 tick=37\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=27.0 tick=37\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=28.0 tick=38\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=28.0 tick=38\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=28.0 tick=38\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=28.0 tick=39\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=28.0 tick=39\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=28.0 tick=39\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=29.0 tick=40\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=29.0 tick=40\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=29.0 tick=40\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=29.0 tick=41\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=29.0 tick=41\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=29.0 tick=41\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=30.0 tick=42\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=30.0 tick=42\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=30.0 tick=42\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=30.0 tick=43\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=30.0 tick=43\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=30.0 tick=43\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=31.0 tick=44\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=31.0 tick=44\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=31.0 tick=44\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=31.0 tick=45\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=31.0 tick=45\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=31.0 tick=45\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=32.0 tick=46\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=32.0 tick=46\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=32.0 tick=46\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=32.0 tick=47\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=32.0 tick=47\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=32.0 tick=47\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=33.0 tick=48\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=33.0 tick=48\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=33.0 tick=48\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=33.0 tick=49\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=33.0 tick=49\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=33.0 tick=49\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=34.0 tick=50\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=34.0 tick=50\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=34.0 tick=50\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=34.0 tick=51\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=34.0 tick=51\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=34.0 tick=51\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=35.0 tick=52\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=35.0 tick=52\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=35.0 tick=52\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=35.0 tick=53\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=35.0 tick=53\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=35.0 tick=53\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=36.0 tick=54\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=36.0 tick=54\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=36.0 tick=54\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=36.0 tick=55\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=36.0 tick=55\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=36.0 tick=55\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=37.0 tick=56\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=37.0 tick=56\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=37.0 tick=56\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=37.0 tick=57\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=37.0 tick=57\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=37.0 tick=57\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=38.0 tick=58\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=38.0 tick=58\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=38.0 tick=58\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=38.0 tick=59\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=38.0 tick=59\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=38.0 tick=59\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=39.0 tick=60\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=39.0 tick=60\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=39.0 tick=60\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=39.0 tick=61\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=39.0 tick=61\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=39.0 tick=61\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=40.0 tick=62\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=40.0 tick=62\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=40.0 tick=62\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=40.0 tick=63\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=40.0 tick=63\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=40.0 tick=63\narmtick ok\n', '[armtick] calls=67 natural=57 skipped=10 extra=33 frames_extra=12 ticks=31 frames=19 max_ticks=2 gains count=4 bone0 c4=0.100 c8=0.200 cC=0.300 c10=0.400 c14=1.000 c18=0.500 w=1.000 c20=0.600 c24=0.700 c28=0.800 c2C=0.900 bone2 c4=0.300 c8=0.200 cC=0.300 c10=0.400 c14=1.000 c18=0.500 w=0.500 c20=0.600 c24=0.700 c28=0.800 c2C=0.900 tid=N\n[armtick] calls=45 natural=45 skipped=0 extra=45 frames_extra=15 ticks=30 frames=15 max_ticks=2 tid=N\n',
                  {"MS_VEHICLE_STEP_FIXTURE_TEST": "armtick", "MS_ARM_RAGDOLL_PER_TICK": "1",
                   "MS_PHYSICS_HZ": "30", "MS_FRAME_TICKS": "1"}),
    "arm per tick measured clock": (None, '[fb] self=4000 toc=20000 b=0 dt=0.0500 pose=1.0 tick=1\n[fb] self=4400 toc=10000 b=1 dt=0.0500 pose=1.0 tick=1\n[fb] self=4800 toc=30000 b=0 dt=0.0500 pose=1.0 tick=1\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=2.0 tick=2\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=2.0 tick=2\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=2.0 tick=2\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=3.0 tick=3\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=3.0 tick=3\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=3.0 tick=3\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=3.0 tick=4\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=3.0 tick=4\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=3.0 tick=4\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=5.0 tick=5\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=5.0 tick=5\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=5.0 tick=5\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=5.0 tick=6\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=5.0 tick=6\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=5.0 tick=6\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=6.0 tick=7\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=6.0 tick=7\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=6.0 tick=7\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=7.0 tick=8\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=7.0 tick=8\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=8.0 tick=9\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=8.0 tick=10\n[fb] self=4400 toc=10000 b=1 dt=0.0500 pose=8.0 tick=10\n[fb] self=4400 toc=10000 b=1 dt=0.0500 pose=9.0 tick=10\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=9.0 tick=10\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=10.0 tick=11\n[fb] self=4400 toc=10000 b=1 dt=0.0500 pose=10.0 tick=11\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=10.0 tick=11\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=11.0 tick=12\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=11.0 tick=12\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=11.0 tick=12\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=11.0 tick=13\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=11.0 tick=13\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=11.0 tick=13\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=12.0 tick=14\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=12.0 tick=14\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=12.0 tick=14\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=14.0 tick=15\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=14.0 tick=15\n[fb] self=4000 toc=20000 b=0 dt=0.0500 pose=14.0 tick=16\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=14.0 tick=16\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=14.0 tick=16\n[fb] self=4000 toc=20000 b=0 dt=0.0500 pose=15.0 tick=17\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=15.0 tick=17\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=15.0 tick=17\n[fb] self=4000 toc=20000 b=0 dt=0.0500 pose=16.0 tick=17\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=17.0 tick=18\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=17.0 tick=18\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=17.0 tick=18\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=17.0 tick=19\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=17.0 tick=19\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=17.0 tick=19\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=18.0 tick=20\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=18.0 tick=20\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=18.0 tick=20\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=18.0 tick=21\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=18.0 tick=21\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=18.0 tick=21\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=19.0 tick=22\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=19.0 tick=22\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=19.0 tick=22\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=19.0 tick=23\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=19.0 tick=23\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=19.0 tick=23\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=20.0 tick=24\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=20.0 tick=24\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=20.0 tick=24\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=20.0 tick=25\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=20.0 tick=25\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=20.0 tick=25\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=21.0 tick=26\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=21.0 tick=26\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=21.0 tick=26\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=21.0 tick=27\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=21.0 tick=27\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=21.0 tick=27\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=22.0 tick=28\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=22.0 tick=28\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=22.0 tick=28\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=22.0 tick=29\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=22.0 tick=29\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=22.0 tick=29\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=23.0 tick=30\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=23.0 tick=30\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=23.0 tick=30\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=23.0 tick=31\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=23.0 tick=31\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=23.0 tick=31\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=24.0 tick=32\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=24.0 tick=32\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=24.0 tick=32\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=24.0 tick=33\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=24.0 tick=33\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=24.0 tick=33\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=25.0 tick=34\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=25.0 tick=34\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=25.0 tick=34\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=25.0 tick=35\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=25.0 tick=35\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=25.0 tick=35\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=26.0 tick=36\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=26.0 tick=36\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=26.0 tick=36\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=26.0 tick=37\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=26.0 tick=37\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=26.0 tick=37\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=27.0 tick=38\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=27.0 tick=38\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=27.0 tick=38\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=27.0 tick=39\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=27.0 tick=39\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=27.0 tick=39\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=28.0 tick=40\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=28.0 tick=40\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=28.0 tick=40\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=28.0 tick=41\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=28.0 tick=41\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=28.0 tick=41\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=29.0 tick=42\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=29.0 tick=42\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=29.0 tick=42\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=29.0 tick=43\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=29.0 tick=43\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=29.0 tick=43\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=30.0 tick=44\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=30.0 tick=44\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=30.0 tick=44\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=30.0 tick=45\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=30.0 tick=45\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=30.0 tick=45\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=31.0 tick=46\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=31.0 tick=46\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=31.0 tick=46\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=31.0 tick=47\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=31.0 tick=47\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=31.0 tick=47\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=32.0 tick=48\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=32.0 tick=48\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=32.0 tick=48\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=32.0 tick=49\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=32.0 tick=49\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=32.0 tick=49\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=33.0 tick=50\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=33.0 tick=50\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=33.0 tick=50\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=33.0 tick=51\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=33.0 tick=51\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=33.0 tick=51\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=34.0 tick=52\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=34.0 tick=52\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=34.0 tick=52\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=34.0 tick=53\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=34.0 tick=53\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=34.0 tick=53\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=35.0 tick=54\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=35.0 tick=54\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=35.0 tick=54\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=35.0 tick=55\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=35.0 tick=55\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=35.0 tick=55\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=36.0 tick=56\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=36.0 tick=56\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=36.0 tick=56\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=36.0 tick=57\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=36.0 tick=57\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=36.0 tick=57\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=37.0 tick=58\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=37.0 tick=58\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=37.0 tick=58\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=37.0 tick=59\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=37.0 tick=59\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=37.0 tick=59\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=38.0 tick=60\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=38.0 tick=60\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=38.0 tick=60\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=38.0 tick=61\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=38.0 tick=61\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=38.0 tick=61\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=39.0 tick=62\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=39.0 tick=62\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=39.0 tick=62\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=39.0 tick=63\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=39.0 tick=63\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=39.0 tick=63\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=40.0 tick=64\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=40.0 tick=64\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=40.0 tick=64\n[fb] self=4000 toc=20000 b=0 dt=0.0333 pose=40.0 tick=65\n[fb] self=4400 toc=10000 b=1 dt=0.0333 pose=40.0 tick=65\n[fb] self=4800 toc=30000 b=0 dt=0.0333 pose=40.0 tick=65\narmtick ok\n', '[armtick] calls=64 natural=55 skipped=9 extra=33 frames_extra=12 ticks=31 frames=19 max_ticks=2 gains count=4 bone0 c4=0.100 c8=0.200 cC=0.300 c10=0.400 c14=1.000 c18=0.500 w=1.000 c20=0.600 c24=0.700 c28=0.800 c2C=0.900 bone2 c4=0.300 c8=0.200 cC=0.300 c10=0.400 c14=1.000 c18=0.500 w=0.500 c20=0.600 c24=0.700 c28=0.800 c2C=0.900 tid=N\n[armtick] calls=45 natural=45 skipped=0 extra=45 frames_extra=15 ticks=30 frames=15 max_ticks=2 tid=N\n',
                  {"MS_VEHICLE_STEP_FIXTURE_TEST": "armtick", "MS_ARM_RAGDOLL_PER_TICK": "1",
                   "MS_PHYSICS_HZ": "30", "MS_FRAME_TICKS": "0"}),
    "arm per tick off": (None, '[fb] self=4000 toc=20000 b=0 dt=0.0500 pose=1.0 tick=0\n[fb] self=4400 toc=10000 b=1 dt=0.0500 pose=1.0 tick=0\n[fb] self=4800 toc=30000 b=0 dt=0.0500 pose=1.0 tick=0\n[fb] self=4000 toc=20000 b=0 dt=0.0500 pose=2.0 tick=1\n[fb] self=4400 toc=10000 b=1 dt=0.0500 pose=2.0 tick=1\n[fb] self=4800 toc=30000 b=0 dt=0.0500 pose=2.0 tick=1\n[fb] self=4000 toc=20000 b=0 dt=0.0500 pose=3.0 tick=2\n[fb] self=4400 toc=10000 b=1 dt=0.0500 pose=3.0 tick=2\n[fb] self=4800 toc=30000 b=0 dt=0.0500 pose=3.0 tick=2\n[fb] self=4000 toc=20000 b=0 dt=0.0500 pose=4.0 tick=4\n[fb] self=4400 toc=10000 b=1 dt=0.0500 pose=4.0 tick=4\n[fb] self=4800 toc=30000 b=0 dt=0.0500 pose=4.0 tick=4\n[fb] self=4000 toc=20000 b=0 dt=0.0500 pose=5.0 tick=4\n[fb] self=4400 toc=10000 b=1 dt=0.0500 pose=5.0 tick=4\n[fb] self=4800 toc=30000 b=0 dt=0.0500 pose=5.0 tick=4\n[fb] self=4000 toc=20000 b=0 dt=0.0500 pose=6.0 tick=6\n[fb] self=4400 toc=10000 b=1 dt=0.0500 pose=6.0 tick=6\n[fb] self=4800 toc=30000 b=0 dt=0.0500 pose=6.0 tick=6\n[fb] self=4000 toc=20000 b=0 dt=0.0500 pose=7.0 tick=7\n[fb] self=4400 toc=10000 b=1 dt=0.0500 pose=7.0 tick=7\n[fb] self=4000 toc=20000 b=0 dt=0.0500 pose=8.0 tick=8\n[fb] self=4400 toc=10000 b=1 dt=0.0500 pose=8.0 tick=8\n[fb] self=4000 toc=20000 b=0 dt=0.0500 pose=9.0 tick=10\n[fb] self=4400 toc=10000 b=1 dt=0.0500 pose=9.0 tick=10\n[fb] self=4800 toc=30000 b=0 dt=0.0500 pose=9.0 tick=10\n[fb] self=4000 toc=20000 b=0 dt=0.0500 pose=10.0 tick=10\n[fb] self=4400 toc=10000 b=1 dt=0.0500 pose=10.0 tick=10\n[fb] self=4800 toc=30000 b=0 dt=0.0500 pose=10.0 tick=10\n[fb] self=4000 toc=20000 b=0 dt=0.0500 pose=11.0 tick=11\n[fb] self=4400 toc=10000 b=1 dt=0.0500 pose=11.0 tick=11\n[fb] self=4800 toc=30000 b=0 dt=0.0500 pose=11.0 tick=11\n[fb] self=4000 toc=20000 b=0 dt=0.0500 pose=12.0 tick=13\n[fb] self=4400 toc=10000 b=1 dt=0.0500 pose=12.0 tick=13\n[fb] self=4800 toc=30000 b=0 dt=0.0500 pose=12.0 tick=13\n[fb] self=4000 toc=20000 b=0 dt=0.0500 pose=13.0 tick=14\n[fb] self=4400 toc=10000 b=1 dt=0.0500 pose=13.0 tick=14\n[fb] self=4800 toc=30000 b=0 dt=0.0500 pose=13.0 tick=14\n[fb] self=4000 toc=20000 b=0 dt=0.0500 pose=14.0 tick=14\n[fb] self=4400 toc=10000 b=1 dt=0.0500 pose=14.0 tick=14\n[fb] self=4800 toc=30000 b=0 dt=0.0500 pose=14.0 tick=14\n[fb] self=4000 toc=20000 b=0 dt=0.0500 pose=15.0 tick=16\n[fb] self=4400 toc=10000 b=1 dt=0.0500 pose=15.0 tick=16\n[fb] self=4800 toc=30000 b=0 dt=0.0500 pose=15.0 tick=16\n[fb] self=4000 toc=20000 b=0 dt=0.0500 pose=16.0 tick=17\n[fb] self=4400 toc=10000 b=1 dt=0.0500 pose=16.0 tick=17\n[fb] self=4800 toc=30000 b=0 dt=0.0500 pose=16.0 tick=17\n[fb] self=4000 toc=20000 b=0 dt=0.0500 pose=17.0 tick=17\n[fb] self=4400 toc=10000 b=1 dt=0.0500 pose=17.0 tick=17\n[fb] self=4800 toc=30000 b=0 dt=0.0500 pose=17.0 tick=17\n[fb] self=4000 toc=20000 b=0 dt=0.0500 pose=18.0 tick=19\n[fb] self=4400 toc=10000 b=1 dt=0.0500 pose=18.0 tick=19\n[fb] self=4800 toc=30000 b=0 dt=0.0500 pose=18.0 tick=19\n[fb] self=4000 toc=20000 b=0 dt=0.0500 pose=19.0 tick=21\n[fb] self=4400 toc=10000 b=1 dt=0.0500 pose=19.0 tick=21\n[fb] self=4800 toc=30000 b=0 dt=0.0500 pose=19.0 tick=21\n[fb] self=4000 toc=20000 b=0 dt=0.0500 pose=20.0 tick=23\n[fb] self=4400 toc=10000 b=1 dt=0.0500 pose=20.0 tick=23\n[fb] self=4800 toc=30000 b=0 dt=0.0500 pose=20.0 tick=23\n[fb] self=4000 toc=20000 b=0 dt=0.0500 pose=21.0 tick=25\n[fb] self=4400 toc=10000 b=1 dt=0.0500 pose=21.0 tick=25\n[fb] self=4800 toc=30000 b=0 dt=0.0500 pose=21.0 tick=25\n[fb] self=4000 toc=20000 b=0 dt=0.0500 pose=22.0 tick=27\n[fb] self=4400 toc=10000 b=1 dt=0.0500 pose=22.0 tick=27\n[fb] self=4800 toc=30000 b=0 dt=0.0500 pose=22.0 tick=27\n[fb] self=4000 toc=20000 b=0 dt=0.0500 pose=23.0 tick=29\n[fb] self=4400 toc=10000 b=1 dt=0.0500 pose=23.0 tick=29\n[fb] self=4800 toc=30000 b=0 dt=0.0500 pose=23.0 tick=29\n[fb] self=4000 toc=20000 b=0 dt=0.0500 pose=24.0 tick=31\n[fb] self=4400 toc=10000 b=1 dt=0.0500 pose=24.0 tick=31\n[fb] self=4800 toc=30000 b=0 dt=0.0500 pose=24.0 tick=31\n[fb] self=4000 toc=20000 b=0 dt=0.0500 pose=25.0 tick=33\n[fb] self=4400 toc=10000 b=1 dt=0.0500 pose=25.0 tick=33\n[fb] self=4800 toc=30000 b=0 dt=0.0500 pose=25.0 tick=33\n[fb] self=4000 toc=20000 b=0 dt=0.0500 pose=26.0 tick=35\n[fb] self=4400 toc=10000 b=1 dt=0.0500 pose=26.0 tick=35\n[fb] self=4800 toc=30000 b=0 dt=0.0500 pose=26.0 tick=35\n[fb] self=4000 toc=20000 b=0 dt=0.0500 pose=27.0 tick=37\n[fb] self=4400 toc=10000 b=1 dt=0.0500 pose=27.0 tick=37\n[fb] self=4800 toc=30000 b=0 dt=0.0500 pose=27.0 tick=37\n[fb] self=4000 toc=20000 b=0 dt=0.0500 pose=28.0 tick=39\n[fb] self=4400 toc=10000 b=1 dt=0.0500 pose=28.0 tick=39\n[fb] self=4800 toc=30000 b=0 dt=0.0500 pose=28.0 tick=39\n[fb] self=4000 toc=20000 b=0 dt=0.0500 pose=29.0 tick=41\n[fb] self=4400 toc=10000 b=1 dt=0.0500 pose=29.0 tick=41\n[fb] self=4800 toc=30000 b=0 dt=0.0500 pose=29.0 tick=41\n[fb] self=4000 toc=20000 b=0 dt=0.0500 pose=30.0 tick=43\n[fb] self=4400 toc=10000 b=1 dt=0.0500 pose=30.0 tick=43\n[fb] self=4800 toc=30000 b=0 dt=0.0500 pose=30.0 tick=43\n[fb] self=4000 toc=20000 b=0 dt=0.0500 pose=31.0 tick=45\n[fb] self=4400 toc=10000 b=1 dt=0.0500 pose=31.0 tick=45\n[fb] self=4800 toc=30000 b=0 dt=0.0500 pose=31.0 tick=45\n[fb] self=4000 toc=20000 b=0 dt=0.0500 pose=32.0 tick=47\n[fb] self=4400 toc=10000 b=1 dt=0.0500 pose=32.0 tick=47\n[fb] self=4800 toc=30000 b=0 dt=0.0500 pose=32.0 tick=47\n[fb] self=4000 toc=20000 b=0 dt=0.0500 pose=33.0 tick=49\n[fb] self=4400 toc=10000 b=1 dt=0.0500 pose=33.0 tick=49\n[fb] self=4800 toc=30000 b=0 dt=0.0500 pose=33.0 tick=49\n[fb] self=4000 toc=20000 b=0 dt=0.0500 pose=34.0 tick=51\n[fb] self=4400 toc=10000 b=1 dt=0.0500 pose=34.0 tick=51\n[fb] self=4800 toc=30000 b=0 dt=0.0500 pose=34.0 tick=51\n[fb] self=4000 toc=20000 b=0 dt=0.0500 pose=35.0 tick=53\n[fb] self=4400 toc=10000 b=1 dt=0.0500 pose=35.0 tick=53\n[fb] self=4800 toc=30000 b=0 dt=0.0500 pose=35.0 tick=53\n[fb] self=4000 toc=20000 b=0 dt=0.0500 pose=36.0 tick=55\n[fb] self=4400 toc=10000 b=1 dt=0.0500 pose=36.0 tick=55\n[fb] self=4800 toc=30000 b=0 dt=0.0500 pose=36.0 tick=55\n[fb] self=4000 toc=20000 b=0 dt=0.0500 pose=37.0 tick=57\n[fb] self=4400 toc=10000 b=1 dt=0.0500 pose=37.0 tick=57\n[fb] self=4800 toc=30000 b=0 dt=0.0500 pose=37.0 tick=57\n[fb] self=4000 toc=20000 b=0 dt=0.0500 pose=38.0 tick=59\n[fb] self=4400 toc=10000 b=1 dt=0.0500 pose=38.0 tick=59\n[fb] self=4800 toc=30000 b=0 dt=0.0500 pose=38.0 tick=59\n[fb] self=4000 toc=20000 b=0 dt=0.0500 pose=39.0 tick=61\n[fb] self=4400 toc=10000 b=1 dt=0.0500 pose=39.0 tick=61\n[fb] self=4800 toc=30000 b=0 dt=0.0500 pose=39.0 tick=61\n[fb] self=4000 toc=20000 b=0 dt=0.0500 pose=40.0 tick=63\n[fb] self=4400 toc=10000 b=1 dt=0.0500 pose=40.0 tick=63\n[fb] self=4800 toc=30000 b=0 dt=0.0500 pose=40.0 tick=63\narmtick ok\n', "",
                      {"MS_VEHICLE_STEP_FIXTURE_TEST": "armtick",
                       "MS_PHYSICS_HZ": "30", "MS_FRAME_TICKS": "1"}),
    # The ragdoll drive with the tick as dt (MS_VEHICLE_STEP_FIXTURE_TEST=ardt).
    "arm dt tick": (None, ARDT_OUT, ARDT, dict(DT_ENV, MS_ARM_RAGDOLL_DT_TICK="1")),
    "arm dt tick off": (None, ARDT_OUT_OFF, ARDT_OFF, dict(DT_ENV, MS_ARM_RAGDOLL_DT_TICK="0")),
    "arm dt tick unset": (None, ARDT_OUT_OFF, ARDT_OFF, DT_ENV),
    "arm dt tick with per tick": (None, "message=MS_ARM_RAGDOLL_DT_TICK and "
                                  "MS_ARM_RAGDOLL_PER_TICK do not run together\n", "",
                                  dict(DT_ENV, MS_ARM_RAGDOLL_DT_TICK="1", MS_ARM_RAGDOLL_PER_TICK="1")),
    "arm dt tick two": (None, "message=MS_ARM_RAGDOLL_DT_TICK must be 0 or 1\n", "",
                        dict(DT_ENV, MS_ARM_RAGDOLL_DT_TICK="2")),
    # The ragdoll drive refreshed at each further tick (MS_VEHICLE_STEP_FIXTURE_TEST=ardrive).
    "arm tick drive": (None, DRIVE_OUT, DRIVE, dict(DRIVE_ENV, MS_ARM_RAGDOLL_TICK_DRIVE="1")),
    "arm tick drive frame": (None, DRIVE_OUT_FRAME, DRIVE_FRAME,
                             dict(DRIVE_ENV, MS_ARM_RAGDOLL_TICK_DRIVE="1", MS_VEHICLE_STEP_DRIVE_FRAME="1")),
    "arm tick drive non-finite": (None, DRIVE_OUT_NAN, DRIVE_NAN,
                                  dict(DRIVE_ENV, MS_ARM_RAGDOLL_TICK_DRIVE="1", MS_VEHICLE_STEP_DRIVE_NAN="1")),
    "arm tick drive off": (None, DRIVE_OUT_OFF, DRIVE_OFF, dict(DRIVE_ENV, MS_ARM_RAGDOLL_TICK_DRIVE="0")),
    "arm tick drive unset": (None, DRIVE_OUT_OFF, DRIVE_OFF, DRIVE_ENV),
    "arm tick drive other driver": (None, DRIVE_OUT_WRONG, DRIVE_WRONG_LINES,
                                    dict(DRIVE_ENV, MS_ARM_RAGDOLL_TICK_DRIVE="1",
                                         MS_VEHICLE_STEP_DRIVE_WRONG="1")),
    "arm tick drive skipped call": (None, DRIVE_OUT_SKIP, DRIVE_SKIP_LINES,
                                   dict(DRIVE_ENV, MS_ARM_RAGDOLL_TICK_DRIVE="1",
                                        MS_VEHICLE_STEP_DRIVE_SKIP="1")),
    "arm tick drive with per tick": (None, "message=MS_ARM_RAGDOLL_TICK_DRIVE and MS_ARM_RAGDOLL_PER_TICK "
                                     "do not run together\n", "",
                                     dict(DRIVE_ENV, MS_ARM_RAGDOLL_TICK_DRIVE="1",
                                          MS_ARM_RAGDOLL_PER_TICK="1")),
    "arm tick drive two": (None, "message=MS_ARM_RAGDOLL_TICK_DRIVE must be 0 or 1\n", "",
                           dict(DRIVE_ENV, MS_ARM_RAGDOLL_TICK_DRIVE="2")),
    # The counters of the dt path (MS_VEHICLE_STEP_FIXTURE_TEST=ardtcount).
    "arm dt counters": (None, ARDT_COUNT_OUT, ARDT_COUNT, DT_COUNT_ENV),
    "arm dt counters without the trace": (None, ARDT_COUNT_OUT, ARDT_COUNT_NOTRACE,
                                          {k: v for k, v in DT_COUNT_ENV.items() if k != "MS_ARM_TRACE"}),
    "arm dt counters off": (None, ARDT_COUNT_OUT_OFF, ARDT_COUNT_OFF,
                           dict(DT_COUNT_ENV, MS_ARM_RAGDOLL_DT_TICK="0")),
    # The ragdoll drive with the time of the ticks it acts on (MS_VEHICLE_STEP_FIXTURE_TEST=ardtplan).
    "arm dt plan": (None, PLAN_OUT_ON, PLAN_LINES_ON, dict(PLAN_ENV, MS_ARM_RAGDOLL_DT_PLAN="1")),
    "arm dt plan off": (None, PLAN_OUT_OFF, PLAN_LINES_OFF, dict(PLAN_ENV, MS_ARM_RAGDOLL_DT_PLAN="0")),
    "arm dt plan unset": (None, PLAN_OUT_OFF, PLAN_LINES_OFF, PLAN_ENV),
    "arm dt plan with tick switch": (None, "message=MS_ARM_RAGDOLL_DT_PLAN and MS_ARM_RAGDOLL_DT_TICK "
                                      "do not run together\n", "",
                                      dict(PLAN_ENV, MS_ARM_RAGDOLL_DT_PLAN="1", MS_ARM_RAGDOLL_DT_TICK="1")),
    "arm dt plan two": (None, "message=MS_ARM_RAGDOLL_DT_PLAN must be 0 or 1\n", "",
                        dict(PLAN_ENV, MS_ARM_RAGDOLL_DT_PLAN="2")),
    "arm dt plan without the clock": (None, "message=MS_ARM_RAGDOLL_DT_PLAN needs MS_FRAME_TICKS=1 and "
                                      "MS_PHYSICS_HZ=30\n", "",
                                      dict(PLAN_ENV, MS_ARM_RAGDOLL_DT_PLAN="1", MS_FRAME_TICKS="0")),
    # The cap of the blend weight (MS_VEHICLE_STEP_FIXTURE_TEST=ablend).
    "arm blend unset": (None, BLEND_GAME, "", BLEND_ENV),
    "arm blend empty": (None, BLEND_GAME, "", dict(BLEND_ENV, MS_ARM_RAGDOLL_BLEND="")),
    "arm blend 40": (None, BLEND_OUT[40], BLEND_LINES[40], dict(BLEND_ENV, MS_ARM_RAGDOLL_BLEND="40")),
    "arm blend 20": (None, BLEND_OUT[20], BLEND_LINES[20], dict(BLEND_ENV, MS_ARM_RAGDOLL_BLEND="20")),
    "arm blend 90": (None, BLEND_GAME, "", dict(BLEND_ENV, MS_ARM_RAGDOLL_BLEND="90")),
    "arm blend 40 with the trace": (None, BLEND_OUT[40], BLEND_LINES[40],
                                    dict(BLEND_ENV, MS_ARM_RAGDOLL_BLEND="40", MS_ARM_TRACE="1")),
    "arm blend with blend zero": (None, "message=MS_ARM_RAGDOLL_BLEND and MS_ARM_RAGDOLL_BLEND_ZERO "
                                  "do not run together\n", "",
                                  dict(BLEND_ENV, MS_ARM_RAGDOLL_BLEND="40", MS_ARM_RAGDOLL_BLEND_ZERO="1")),
    "arm blend text": (None, BLEND_REJECTED, "", dict(BLEND_ENV, MS_ARM_RAGDOLL_BLEND="abc")),
    "arm blend above 100": (None, BLEND_REJECTED, "", dict(BLEND_ENV, MS_ARM_RAGDOLL_BLEND="101")),
    # The ragdoll base of the player rider (issue 333, chain L).
    "ragdoll trace level 2": (None, RAG_HEAD + RAG_B3 + RAG_TAIL, RAG_LEVEL2,
                              dict(RAG_ENV, MS_VEHICLE_STEP_FIXTURE_TEST="ragdiagarms", MS_ARM_TRACE="2")),
    "ragdoll trace level 1": (None, RAG_HEAD + RAG_B3 + RAG_TAIL, RAG_LEVEL1,
                              dict(RAG_ENV, MS_VEHICLE_STEP_FIXTURE_TEST="ragdiagarms", MS_ARM_TRACE="1")),
    "ragdoll base of the first tick": (None, RAG_HEAD + RAG_B3_BASE + RAG_TAIL,
                                       RAG_CHARTICK + RAG_ANNOUNCE % "MS_RAG_BASE_FIRST_TICK",
                                       dict(RAG_ENV, MS_VEHICLE_STEP_FIXTURE_TEST="ragdiag",
                                            MS_RAG_BASE_FIRST_TICK="1")),
    "ragdoll base of the tick": (None, RAG_HEAD + RAG_B3_NEXT + RAG_TAIL,
                                 RAG_CHARTICK + RAG_ANNOUNCE % "MS_RAG_NEXT_NOW",
                                 dict(RAG_ENV, MS_VEHICLE_STEP_FIXTURE_TEST="ragdiag", MS_RAG_NEXT_NOW="1")),
    "ragdoll base of the tick after the first": (None, RAG_HEAD + RAG_B3_NEXT + RAG_TAIL,
                                                 RAG_CHARTICK + RAG_ANNOUNCE % "MS_RAG_BASE_FIRST_TICK"
                                                 + RAG_ANNOUNCE % "MS_RAG_NEXT_NOW",
                                                 dict(RAG_ENV, MS_VEHICLE_STEP_FIXTURE_TEST="ragdiag",
                                                      MS_RAG_BASE_FIRST_TICK="1", MS_RAG_NEXT_NOW="1")),
    "ragdoll animation hold": (None, RAG_HEAD + RAG_B3_HOLD + RAG_TAIL,
                               RAG_CHARTICK + RAG_ANNOUNCE % "MS_RAG_ANIM_HOLD",
                               dict(RAG_ENV, MS_VEHICLE_STEP_FIXTURE_TEST="ragdiag", MS_RAG_ANIM_HOLD="1")),
    "ragdoll switches with the trace": (
        None, RAG_HEAD + RAG_B3_ALL + RAG_TAIL,
        RAG_CHARTICK + "".join(RAG_ANNOUNCE % name for name in (
            "MS_RAG_ANIM_HOLD", "MS_RAG_BASE_FIRST_TICK", "MS_RAG_NEXT_NOW")) + RAG_LEVEL2[len(RAG_CHARTICK):],
        dict(RAG_ENV, MS_VEHICLE_STEP_FIXTURE_TEST="ragdiagarms", MS_ARM_TRACE="2", MS_RAG_BASE_FIRST_TICK="1",
             MS_RAG_NEXT_NOW="1", MS_RAG_ANIM_HOLD="1")),
    "ragdoll base switch two": (None, "message=MS_RAG_BASE_FIRST_TICK must be 0 or 1\n", RAG_CHARTICK,
                                dict(RAG_ENV, MS_VEHICLE_STEP_FIXTURE_TEST="ragdiag", MS_RAG_BASE_FIRST_TICK="2")),
    "ragdoll next switch text": (None, "message=MS_RAG_NEXT_NOW must be 0 or 1\n", RAG_CHARTICK,
                                 dict(RAG_ENV, MS_VEHICLE_STEP_FIXTURE_TEST="ragdiag", MS_RAG_NEXT_NOW="x")),
    "ragdoll hold switch empty": (None, "message=MS_RAG_ANIM_HOLD must be 0 or 1\n", RAG_CHARTICK,
                                  dict(RAG_ENV, MS_VEHICLE_STEP_FIXTURE_TEST="ragdiag", MS_RAG_ANIM_HOLD="")),
    "ragdoll trace level three": (None, "message=MS_ARM_TRACE must be 0, 1 or 2\n", RAG_CHARTICK,
                                  dict(RAG_ENV, MS_VEHICLE_STEP_FIXTURE_TEST="ragdiag", MS_ARM_TRACE="3")),
}
# A ragdoll diagnostic switch without the character update per tick.
for _switch in ("MS_RAG_BASE_FIRST_TICK", "MS_RAG_NEXT_NOW", "MS_RAG_ANIM_HOLD"):
    CASES[f"ragdoll switch without the tick: {_switch}"] = (
        None, RAG_NEEDS_TICK, RAG_OFF, dict(RAG_NO_TICK, MS_VEHICLE_STEP_FIXTURE_TEST="ragdiag", **{_switch: "1"}))
for label, value in (("two", "2"), ("true", "true"), ("empty", "")):
    CASES[f"reject {label}"] = (value, REJECTED, "", {})
    CASES[f"reject trajectory {label}"] = (None, TRAJECTORY_REJECTED, "", {TRAJECTORY_VARIABLE: value})
OFF_UPDATE = "    if (!log) return;\n"
OFF_PRE = ("    if (!logging()) {\n        game_original_action_pre_update(context);\n"
           "        return;\n    }\n")
HOOK_MUTANTS = {
    # The ragdoll drive with the tick as dt (MS_VEHICLE_STEP_FIXTURE_TEST=ardt).
    "ragdoll dt passes the frame time": [("    context->fpr[1] = dt.tickDt;\n", "")],
    "ragdoll dt reads the tick of the frame before": [
        ("void armRagdollDtEntry() { ragdollDt.ticks = 0; }", "void armRagdollDtEntry() {}")],
    "ragdoll dt changes a character that is not the player": [
        ("    dt.active = player && self && vm_read32(self + characterVehicle) == player;\n    dt.self = self;",
         "    (void)player;\n    dt.active = self != 0;\n    dt.self = self;")],
    "ragdoll dt changes the dt of ApplyRagdoll": [
        ("    context->fpr[1] = dt.tickDt;\n", ""),
        ("    dt.active = player && self && vm_read32(self + characterVehicle) == player;\n",
         "    dt.active = player && self && vm_read32(self + characterVehicle) == player;\n"
         "    context->fpr[1] = dt.ticks ? dt.seconds : context->fpr[1];\n")],
    "ragdoll dt with 0 ticks passes 0": [
        ("    dt.tickDt = dt.ticks ? dt.seconds : dt.frameDt;\n", "    dt.tickDt = dt.seconds;\n")],
    # The ragdoll drive with the time of the ticks it acts on (MS_VEHICLE_STEP_FIXTURE_TEST=ardtplan).
    "ragdoll dt plan passes the frame time": [("    context->fpr[1] = horizon;\n", "")],
    "ragdoll dt plan gives one tick": [
        ("    const float horizon = physics_clock::driveHorizonSeconds();\n",
         "    const auto& plan = physics_clock::clock().plan;\n"
         "    const float horizon = plan.ticks ? plan.firstSeconds : physics_clock::driveHorizonSeconds();\n")],
    "ragdoll dt plan changes a character that is not the player": [
        ("    if (!controller || context->gpr[3] != controller) return;\n", "    (void)controller;\n")],
    "ragdoll dt plan counts every plan as one tick": [
        ("    const unsigned ticks = physics_clock::clock().plan.ticks;\n",
         "    const unsigned ticks = 1;\n")],
    "ragdoll dt plan without a start": [("    if (armRagdollDtPlanOn()) armRagdollDtStart(context);\n", "")],
    "ragdoll dt plan line dropped": [("    if (armRagdollDtPlanOn()) armRagdollDtPlanCount();\n", ""),
                                     ("void armRagdollDtPlanCount() {\n", "[[maybe_unused]] void armRagdollDtPlanCount() {\n")],
    "ragdoll dt plan prints at the first call": [
        ("    const bool planFirst = counters.planSecond == ~std::uint64_t(0);\n", ""),
        ("    if (planFirst) return;\n", "")],
    # The ragdoll drive refreshed at each further tick (MS_VEHICLE_STEP_FIXTURE_TEST=ardrive).
    # The mutant leaves at each tick: on Linux the removal of the call alone
    # does not compile (-Werror=unused-but-set-variable).
    "tick drive without the extra call": [("    if (count == 1) return;", "    if (count) return;")],
    "tick drive gives the frame time to the extra call": [
        ("    call.fpr[1] = seconds;  // one tick\n", "    call.fpr[1] = drive.frameDt;  // one tick\n")],
    "tick drive keeps the frame time of the natural call": [
        ("    if (drive.ticks) context->fpr[1] = drive.tickSeconds;\n", "")],
    "tick drive without the copy": [(
        "    for (unsigned i = 0; i != ragdollDriveWords; ++i) drive.world[i] = vm_read32(world + 4 * i);\n",
        "    for (unsigned i = 0; i != ragdollDriveWords; ++i) drive.world[i] = 0;\n")],
    "tick drive calls at the first tick": [
        ("    if (count == 1) return;  // the first tick keeps the command of the line before\n", "")],
    "tick drive compares r3 with the address of the field": [
        ("driver != vm_read32(drive.controller + 0x18)", "driver != drive.controller + 0x18")],
    "tick drive calls with a stale target": [
        ("    if (!drive.saved || trajectoryTick != drive.tick + count) {\n", "    if (!drive.saved) {\n")],
    "tick drive prints no line": [(
        "    const bool report = drive.second != ~std::uint64_t(0);\n"
        "    drive.second = second;\n"
        "    if (!report) return;\n",
        "    drive.second = second;\n    return;\n")],
    # The frame of the extra call (MS_VEHICLE_STEP_DRIVE_FRAME) and its finite
    # guard (MS_VEHICLE_STEP_DRIVE_NAN). The first three mutants move the copy
    # into the frame of driveToPose, into the linkage area, or below the frame
    # without a back chain: the stand-in of driveToPose reads the rule.
    "tick drive buffer at r1 - 0x40": [(
        "        const auto entrySp = context->gpr[1];\n"
        "        const auto frame = (entrySp - 0x90) & ~std::uint64_t(0xF);\n"
        "        vm_write64(frame, entrySp);  // back chain\n"
        "        const auto buffer = static_cast<std::uint32_t>(frame + 0x60);  // 0x30 bytes\n",
        "        const auto buffer = static_cast<std::uint32_t>((context->gpr[1] - 0x40) & ~std::uint64_t(0xF));\n"),
        ("    call.gpr[1] = frame;\n", "")],
    "tick drive buffer in the linkage area": [
        ("frame + 0x60);  // 0x30 bytes", "frame + 0x10);  // 0x30 bytes")],
    "tick drive buffer at r1 - 0x100": [(
        "        const auto entrySp = context->gpr[1];\n"
        "        const auto frame = (entrySp - 0x90) & ~std::uint64_t(0xF);\n"
        "        vm_write64(frame, entrySp);  // back chain\n"
        "        const auto buffer = static_cast<std::uint32_t>(frame + 0x60);  // 0x30 bytes\n",
        "        const auto buffer = static_cast<std::uint32_t>((context->gpr[1] - 0x100) & ~std::uint64_t(0xF));\n"),
        ("    call.gpr[1] = frame;\n", "")],
    "tick drive without the finite guard": [("    } else if (!drive.finite) {\n", "    } else if (false) {\n")],
    # The controller of the feedback call and the counters of the path.
    "ragdoll dt compares r3 with the address of the field": [
        ("context->gpr[3] != controller", "context->gpr[3] != dt.self + characterRagdoll")],
    "ragdoll dt accepts another controller": [
        ("    if (!controller || context->gpr[3] != controller) {\n", "    if (!controller) {\n")],
    "ragdoll dt counters without the end of ApplyRagdoll": [
        ("    if (armRagdollDtTickOn()) armRagdollDtCount();\n", ""),
        ("void armRagdollDtCount() {\n", "[[maybe_unused]] void armRagdollDtCount() {\n")],
    "ragdoll dt counters print no line": [(
        "    const bool first = counters.second == ~std::uint64_t(0);\n"
        "    counters.second = second;\n"
        "    if (first) return;\n",
        "    counters.second = second;\n"
        "    return;\n")],
    "ragdoll dt counters print at the first call": [
        ("    const bool first = counters.second == ~std::uint64_t(0);\n", ""),
        ("    if (first) return;\n", "")],
    "ragdoll dt counters without the pointer mismatch": [
        ("        counters.pointerMismatch += dt.active;\n", "        counters.pointerMismatch += false;\n")],
    "ragdoll dt counters count an inactive character": [
        ("    counters.activeTrue += dt.active;\n", "    counters.activeTrue += 1;\n")],
    "ragdoll dt counters keep the counts of the second": [
        ("    counters.starts = counters.activeTrue = counters.feedbackCalls = counters.pointerMismatch = 0;\n", ""),
        ("    counters.calledTrue = counters.endRuns = counters.linePrints = 0;\n", "")],
    "ragdoll dt counters without the ride counts": [("    ++counters.allFeedbackCalls;\n", "")],
    "ragdoll dt counters without the line count": [(
        "    RagdollDtCounters& counters = ragdollDtCounters;\n"
        "    ++counters.linePrints;\n"
        "    ++counters.allLinePrints;\n", "")],
    # The cap of the blend weight (MS_ARM_RAGDOLL_BLEND).
    "blend cap without the switch": [("    if (armRagdollBlendCap() >= 0) {\n", "    if (true) {\n")],
    "blend cap of 80 and above acts": [
        ("        return value < 80 ? static_cast<int>(value) : -1;\n", "        return static_cast<int>(value);\n")],
    "blend cap takes a tenth": [
        ("    const float limit = armRagdollBlendCap() / 100.0f;\n", "    const float limit = armRagdollBlendCap() / 10.0f;\n")],
    "blend cap keeps the game values": [
        ("        const float held = value > limit ? limit : value;\n", "        const float held = value;\n")],
    "blend cap keeps the target": [
        ("    for (const std::uint32_t field : {0xB4u, 0xB8u, 0xBCu}) {\n",
         "    for (const std::uint32_t field : {0xB4u, 0xBCu}) {\n")],
    "blend cap keeps the step": [
        ("    for (const std::uint32_t field : {0xB4u, 0xB8u, 0xBCu}) {\n",
         "    for (const std::uint32_t field : {0xB4u, 0xB8u}) {\n")],
    "blend cap on a character that is not the player": [
        ("        if (player && self && vm_read32(self + characterVehicle) == player) armRagdollBlendStart(self);\n",
         "        if (player && self) armRagdollBlendStart(self);\n")],
    "blend cap runs with blend zero": [
        ("        if (value < 80 && armBlendZero())\n"
         "            throw std::runtime_error(\"MS_ARM_RAGDOLL_BLEND and MS_ARM_RAGDOLL_BLEND_ZERO do not run together\");\n",
         "")],
    "blend cap accepts a text": [
        ("        if (*mode < '0' || *mode > '9' || end == mode || *end || value < 0 || value > 100)\n",
         "        if (end != mode)\n")],
    "blend line prints no line": [
        ("    const bool first = blend.second == ~std::uint64_t(0);\n", ""),
        ("    if (first || !blend.calls) return;\n", "    if (blend.calls) return;\n")],
    "blend line prints at each call": [("    if (second == blend.second) return;\n", "")],
    "blend line without the capped calls": [("    blend.capped += capped;\n", "    blend.capped += false;\n")],
    "blend line without the lowest weight": [
        ("    blend.lowest = blend.calls == 1 ? weight : std::min(blend.lowest, weight);\n",
         "    blend.lowest = std::max(blend.lowest, weight);\n")],
    "blend line without the calls of the second": [("    ++blend.calls;\n", "")],
    "ragdoll dt line without the frame dt": [
        ("    dt.frameDt = static_cast<float>(context->fpr[1]);\n"
         "    dt.tickDt = dt.ticks ? dt.seconds : dt.frameDt;\n"
         "    context->fpr[1] = dt.tickDt;\n",
         "    dt.tickDt = dt.ticks ? dt.seconds : static_cast<float>(context->fpr[1]);\n"
         "    context->fpr[1] = dt.tickDt;\n"
         "    dt.frameDt = static_cast<float>(context->fpr[1]);\n")],
    "arm trace takes the vehicleID for the EID": [
        ("    const std::uint32_t player = playerEid(context);\n    armFrame.player = player;\n",
         "    const std::uint32_t player = playerVehicle(context);\n    armFrame.player = player;\n")],
    "arm trace reads the EID at the vehicleID": [
        ("driverEid = 0x10 + 0x78;", "driverEid = 0x10 + 0x7C;")],
    "ragdoll trace takes the vehicleID for the EID": [
        ("        const std::uint32_t player = playerEid(context);\n"
         "        if (player && self && vm_read32(self + characterVehicle) == player) {\n"
         "            frame = &ragdollFrame;\n",
         "        const std::uint32_t player = playerVehicle(context);\n"
         "        if (player && self && vm_read32(self + characterVehicle) == player) {\n"
         "            frame = &ragdollFrame;\n")],
    "arm trace reads the state of bone 0": [
        ("call->state[i] = boneState(controller, call->bone[i]);", "call->state[i] = boneState(controller, 0);")],
    "arm trace drops the rotation of the mid bone": [
        ("boneRotation + 4 * c);", "0 * (boneRotation + 4 * c));")],
    "arm trace drops the ticks of the entry": [
        ("entryFact.ticks = static_cast<unsigned>(trajectoryTick - entryFact.tickAtEntry);", "")],
    "arm trace drops the sub-steps of the entry": [
        ("    if (armTrace()) ++entryFact.substeps;\n", "")],
    "arm trace drops the frame time of the entry": [
        ("entryFact.dt = static_cast<float>(context->fpr[1]);", "entryFact.dt = 0.0f;")],
    "arm trace reads the ragdoll after the body only": [
        ("            readMidBones(self, ragdollFrame.before);\n"
         "            matchBodies(self, ragdollFrame);\n"
         "            sampleBodies(self, ragdollFrame, ragdollFrame.bodyBefore);\n", "")],
    "arm trace reads the ragdoll before the body only": [
        ("    readMidBones(frame->self, frame->after);\n"
         "    sampleBodies(frame->self, *frame, frame->bodyAfter);\n", "")],
    "arm trace drops the blend target": [
        ("ragdollFrame.blendTarget = guestFloat(ragdoll + 0xB8);", "ragdollFrame.blendTarget = 0.0f;")],
    "arm trace reads another word of the state type": [
        ("ragdollFrame.type = current ? guestInt(current) : -1;", "ragdollFrame.type = current ? guestInt(current + 4) : -1;")],
    "arm trace reads the chain after DoArmIK from r4": [
        ("    if (call) readBones(pose, call->bone, call->after[0]);\n",
         "    if (call) readBones(static_cast<std::uint32_t>(context->gpr[4]), call->bone, call->after[0]);\n")],
    "arm trace takes the nearest body without the limit": [
        ("        int best = -1;\n        float bestDistance = 0.5f;\n",
         "        int best = -1;\n        float bestDistance = 1e9f;\n"
         "        if (!armBody[0] && !armBody[1]) return;\n")],
    "arm blend zero without the switch": [("                if (armBlendZero())\n", "                if (true)\n")],
    "arm blend zero with the switch off": [
        ('std::getenv("MS_ARM_RAGDOLL_BLEND_ZERO");', '"1";')],
    'per tick with the switch off': [('            throw std::runtime_error("MS_ARM_RAGDOLL_PER_TICK must be 0 or 1");\n        return mode && std::strcmp(mode, "0") != 0;\n', '            throw std::runtime_error("MS_ARM_RAGDOLL_PER_TICK must be 0 or 1");\n        return true;\n')],
    'per tick keeps the frame time of the natural call': [('    if (record) context->fpr[1] = per.tickSeconds;\n', '    if (record && false) context->fpr[1] = per.tickSeconds;\n')],
    'per tick runs after the last tick': [('        if (armRagdollPerTickOn()) armRagdollPerTickTick(context, seconds, tick + 1 == plan.ticks);\n        // Only intermediate ticks need a copy. The view reads the last one live.\n        if (tick + 1 < plan.ticks)\n            saveChaseInput(context);\n', '        if (armRagdollPerTickOn()) armRagdollPerTickTick(context, seconds, false);\n        // Only intermediate ticks need a copy. The view reads the last one live.\n        if (tick + 1 < plan.ticks)\n            saveChaseInput(context);\n')],
    'per tick runs with a stale record': [('        if (!record.self || record.frame + 1 != per.tickedFrame) continue;\n', '        if (!record.self) continue;\n')],
    'per tick on the crash ragdoll path': [('    return vm_read8(self + 0x355) && vm_read32(self + characterRagdoll) && !vm_read8(self + 0x375) &&\n           !vm_read8(self + 0x354);\n', '    return vm_read8(self + 0x355) && vm_read32(self + characterRagdoll) && !vm_read8(self + 0x375) &&\n           true;\n')],
    'per tick on the path of the velocity delta': [('    return vm_read8(self + 0x355) && vm_read32(self + characterRagdoll) && !vm_read8(self + 0x375) &&\n           !vm_read8(self + 0x354);\n', '    return vm_read8(self + 0x355) && vm_read32(self + characterRagdoll) && true &&\n           !vm_read8(self + 0x354);\n')],
    'per tick runs the natural call of a frame without a tick': [('    if (record && record->tick == trajectoryTick) {\n', '    if (record && record->tick == trajectoryTick + 1) {\n')],
    'per tick gives the frame time to the extra call': [('        call.fpr[1] = seconds;\n', '        call.fpr[1] = 2.0f * seconds;\n')],
    'per tick prints no line': [('        appended(used, std::snprintf(line, sizeof(line),\n                                     "[armtick] calls=', '        if (per.calls == ~std::uint64_t(0)) appended(used, std::snprintf(line, sizeof(line),\n                                     "[armtick] calls=')],
    'per tick without the gains': [('        if (per.gains) {\n', '        if (per.gains && false) {\n')],
    'per tick prints the gains on each line': [('                    per.gains = false;\n', '                    per.gains = true;\n')],
    'per tick gains of a character without a driver': [('    if (!records || count <= 0 || count > 4096) return false;\n', '    if (!records || count <= 0 || count > 4096) { per.count = 0; return true; }\n')],
    'per tick reads c18 at c14': [('        for (unsigned c = 0; c != 11; ++c) per.gain[k][c] = guestFloat(record + 4 + 4 * c);\n', '        for (unsigned c = 0; c != 11; ++c)\n            per.gain[k][c] = guestFloat(record + 4 + 4 * (c == 5 ? 4 : c));\n')],
    'per tick keeps one character': [('constexpr unsigned ragdollCharacters = 16;\n', 'constexpr unsigned ragdollCharacters = 1;\n')],
    'per tick counts each tick as a frame': [('    if (!per.entryTicks++) {\n        ++per.tickedFrame;\n', '    ++per.entryTicks;\n    {\n        ++per.tickedFrame;\n')],
    'per tick loses the frame of the record': [('    record->frame = per.tickedFrame;\n', '    record->frame = 0;\n')],
    'per tick keeps the record of another path': [('        if (record) *record = RagdollCharacter{};\n', '')],
    'per tick without the measured clock': [('        if (armRagdollPerTickOn())\n            armRagdollPerTickTick(context, seconds, remaining + physics_clock::hz < tick);\n        // Only intermediate ticks need a copy. The view reads the last one live.\n        if (remaining + physics_clock::hz >= tick)\n            saveChaseInput(context);\n', '        if (armRagdollPerTickOn())\n            (void)seconds;\n        // Only intermediate ticks need a copy. The view reads the last one live.\n        if (remaining + physics_clock::hz >= tick)\n            saveChaseInput(context);\n')],
    'per tick drops the extra calls of the line': [('        ++per.extra;\n', '        per.extra += 0;\n')],
    'per tick extra call with the TOC of HavokUpdate': [('        call.gpr[2] = record.toc;\n', '        call.gpr[2] = context->gpr[2];\n')],
    'per tick extra call without the bool argument': [('        call.gpr[5] = record.flag;\n', '        call.gpr[5] = 0;\n')],
    'arm limit without the frame time of the entry': [('    if (armTrace() || armRagdollLimitOn()) {\n        entryFact = HavokEntry{};\n', '    if (armTrace()) {\n        entryFact = HavokEntry{};\n')],
    'arm limit without the position switch': [('    limit.position = rates[0];\n', '    limit.position = 0.0;\n')],
    'arm limit without the turn switch': [('    limit.rotation = rates[1];\n', '    limit.rotation = 0.0;\n')],
    'arm limit with the switches off': [('    limit.on = limit.position > 0.0 || limit.rotation > 0.0;\n', '    limit.on = true;\n')],
    'arm limit of another rider': [('    if (!player || !self || vm_read32(self + characterVehicle) != player) return;\n', '    if (!player || !self || vm_read32(self + characterVehicle) != player + 1) return;\n')],
    'arm limit at every call site': [('    if (context->lr == 0x002438ECu) armRagdollLimitPose(context);\n', '    armRagdollLimitPose(context);\n')],
    'arm limit ignores the countdown': [('    limit.fresh = countdown || !blend || gap || type != limit.type || controller != limit.controller;\n', '    limit.fresh = (countdown && false) || !blend || gap || type != limit.type || controller != limit.controller;\n')],
    'arm limit ignores the blend': [('    limit.fresh = countdown || !blend || gap || type != limit.type || controller != limit.controller;\n', '    limit.fresh = countdown || (!blend && false) || gap || type != limit.type || controller != limit.controller;\n')],
    'arm limit ignores the gap': [('    limit.fresh = countdown || !blend || gap || type != limit.type || controller != limit.controller;\n', '    limit.fresh = countdown || !blend || (gap && false) || type != limit.type || controller != limit.controller;\n')],
    'arm limit ignores the state type': [('    limit.fresh = countdown || !blend || gap || type != limit.type || controller != limit.controller;\n', '    limit.fresh = countdown || !blend || gap || (type != limit.type && false) || controller != limit.controller;\n')],
    'arm limit ignores the controller': [('    limit.fresh = countdown || !blend || gap || type != limit.type || controller != limit.controller;\n', '    limit.fresh = countdown || !blend || gap || type != limit.type || (controller != limit.controller && false);\n')],
    'arm limit ignores the count of bones': [('    if (limit.fresh || count != limit.count) {\n', '    if (limit.fresh) {\n')],
    'arm limit skips the translation': [('            if (position > 0.0 && length > position) {\n', '            if (position > 0.0 && length > position && false) {\n')],
    'arm limit skips the turn': [('            if (rotation > 0.0 && angle > rotation) {\n', '            if (rotation > 0.0 && angle > rotation && false) {\n')],
    'arm limit without the hemisphere choice': [('            if (dot < 0.0) {\n', '            if (dot < -2.0) {\n')],
    'arm limit keeps the pose of the frame before': [('            for (unsigned c = 0; c != 8; ++c) limit.bone[i][c] = value[c];\n', '            for (unsigned c = 0; c != 7; ++c) limit.bone[i][c] = limit.bone[i][c];\n')],
    'arm limit ignores the frame time': [('    limit.dt = static_cast<double>(entryFact.dt);\n', '    limit.dt = 1.0 / 30.0;\n')],
    'arm limit counts two calls': [('    ++limit.lines;\n', '    limit.lines += 2;\n')],
    'arm limit drops the bones of the line': [('    limit.bones += static_cast<std::uint64_t>(bones);\n', '    (void)bones;\n')],
    'arm limit drops the clamped bones of the line': [('                ++limit.clamped;\n', '')],
    'arm limit drops the largest translation': [('                if (length > limit.largestPosition) limit.largestPosition = length;\n', '')],
    'arm limit drops the largest angle': [('                if (degrees > limit.largestRotation) limit.largestRotation = degrees;\n', '                limit.largestRotation = degrees * 0.0;\n')],
    'arm limit prints a line at the first frame': [('    if (!report) return;\n', '    if (!report && false) return;\n')],
    'arm limit reads the array of the world transform': [('    const auto pose = static_cast<std::uint32_t>(context->gpr[6]);\n', '    const auto pose = static_cast<std::uint32_t>(context->gpr[5]);\n')],
    "arm trace on without the switch": [
        ("        if (!mode || !*mode || std::strcmp(mode, \"0\") == 0) return 0u;\n",
         "        if (!mode || !*mode || std::strcmp(mode, \"0\") == 0) return 1u;\n")],
    "arm trace of another rider": [
        ("    armFrame.active = player && self && vm_read32(self + characterVehicle) == player;\n",
         "    armFrame.active = player && self + characterVehicle;\n")],
    "arm trace prints a line without an arm IK": [
        ("    if (armFrame.active && (armFrame.call[0].ran || armFrame.call[1].ran)) armTraceLine(armFrame);\n",
         "    if (armFrame.active) armTraceLine(armFrame);\n")],
    "arm trace keeps the hierarchy of another caller": [
        ("    if (armTrace() && armFrame.active && context->lr == 0x002369F0u)\n",
         "    if (armTrace() && armFrame.active)\n")],
    "arm trace reads the bones after the body only": [
        ("        readBones(static_cast<std::uint32_t>(context->gpr[4]), call->bone, call->before[0]);\n", "")],
    "arm trace reads the bones before the body only": [
        ("    if (call) readBones(pose, call->bone, call->after[0]);\n", "")],
    "arm trace drops the native evaluations before the IK": [
        ("        armFrame.nativeBefore = motorstorm::jobs::native_finished.load(relaxed);\n",
         "        armFrame.nativeBefore = 0;\n")],
    "arm trace drops the lifted evaluations before the IK": [
        ("        armFrame.liftedBefore = motorstorm::jobs::lifted_finished.load(relaxed);\n",
         "        armFrame.liftedBefore = 0;\n")],
    "arm trace drops the native job thread before the IK": [
        ("        armFrame.nativeThreadBefore = motorstorm::jobs::native_thread.load(relaxed);\n",
         "        armFrame.nativeThreadBefore = 0;\n")],
    "arm trace drops the published tick": [
        ("        if (armTrace()) publishTick();\n",
         "        if (armTrace() && publishedTick.load(relaxed) == ~std::uint64_t(0)) publishTick();\n")],
    "arm trace prints the tick of its thread as the published tick": [
        ("        armFrame.publishedFrame = publishedFrame.load(relaxed);\n"
         "        armFrame.publishedTick = publishedTick.load(relaxed);\n",
         "        armFrame.publishedFrame = trajectoryFrame;\n"
         "        armFrame.publishedTick = trajectoryTick;\n")],
    "line on stdout": [("std::fprintf(stderr,\n                 \"[vstep]",
                        "std::fprintf(stdout,\n                 \"[vstep]")],
    "steps not counted": [("if (logging()) ++frame.substeps;", "")],
    "velocities not counted": [("if (logging()) counts.velocities.fetch_add(1, relaxed);", "")],
    "car calls off the chassis count": [("        ++frame.chassis;\n    }\n    game_original_apply_car_action",
                                        "    }\n    game_original_apply_car_action")],
    "frames not separated": [("frame = Frame{};", "")],
    "counters not reset": [("    return counter.exchange(T(0), relaxed);",
                            "    return counter.load(relaxed);")],
    "step without a step counted as frame": [("if (frame.substeps == 0)", "if (frame.chassis == 0)")],
    "largest chassis count dropped": [("raiseMax(counts.chassis_max, frame.chassis);",
                                       "counts.chassis_max.store(1, relaxed);")],
    "fixed limit moved": [("constexpr float fixed_limit = 0.01669449f;", "constexpr float fixed_limit = 0.0f;")],
    "another word read": [("vm_read32(action + count_offset)", "vm_read32(action + count_offset + 8)")],
    "action register read after the call": [("const std::uint64_t action = context->gpr[3];",
                                             "const std::uint64_t action = context->gpr[3] * 0;")],
    "last bucket closed": [(": size - 1]", ": 0]")],
    "mean over another count": [("dtSum / static_cast<double>(pre)", "dtSum / 4.0")],
    "update observed when off": [(OFF_UPDATE, "")],
    "count read when off": [(OFF_PRE, "")],
    "trajectory on when off": [("    const bool trace = trajectory();",
                               "    const bool trace = true;\n"
                               "    [[maybe_unused]] const bool switch_ = trajectory();")],
    "trajectory switch ignored": [('std::getenv("MS_VEHICLE_TRAJECTORY");',
                                   'std::getenv("MS_VEHICLE_TRAJECTORY_X");')],
    "trajectory accepts two": [('std::strcmp(mode, "1"))\n'
                               '            throw std::runtime_error("MS_VEHICLE_TRAJECTORY must be 0 or 1");',
                               'std::strcmp(mode, "2"))\n'
                               '            throw std::runtime_error("MS_VEHICLE_TRAJECTORY must be 0 or 1");')],
    "trajectory without the clock": [('        if (on && !physics_clock::enabled())\n'
                                      '            throw std::runtime_error("MS_VEHICLE_TRAJECTORY needs MS_PHYSICS_HZ=30");\n',
                                      '')],
    "trajectory frame not counted": [("++trajectoryFrame;", "trajectoryFrame += 0;")],
    "trajectory step not counted": [("++trajectoryTick;", "trajectoryTick += 0;")],
    "trajectory line on stdout": [("std::fwrite(line, 1, used, stderr);",
                                   "std::fwrite(line, 1, used, stdout);")],
    "trajectory reads an inactive slot": [("vm_read8(state + activeOffset) ? vm_read32(state + actionOffset) : 0;",
                                          "vm_read8(state + activeOffset) + 1 ? vm_read32(state + actionOffset) : 0;")],
    "trajectory reads a missing body": [("bodies[slot] = action ? vm_read32(action + actionBodyOffset) : 0;",
                                        "bodies[slot] = action ? vm_read32(action + actionBodyOffset) | 1 : 0;")],
    "trajectory stride moved": [("constexpr std::uint64_t slotStride = 0x58;",
                                 "constexpr std::uint64_t slotStride = 0x50;")],
    "trajectory race manager entry moved": [("constexpr std::uint64_t raceManagerSlot = 0x6178;",
                                            "constexpr std::uint64_t raceManagerSlot = 0x617C;")],
    "trajectory position moved": [("bodyRotation = 0xB0, bodyPosition = 0xE0;",
                                   "bodyRotation = 0xB0, bodyPosition = 0xE4;")],
    "trajectory rotation moved": [("bodyRotation = 0xB0, bodyPosition = 0xE0;",
                                   "bodyRotation = 0xB4, bodyPosition = 0xE0;")],
    "trajectory velocity moved": [("bodyLinear = 0x180, bodyAngular = 0x190;",
                                   "bodyLinear = 0x184, bodyAngular = 0x190;")],
    "trajectory angular velocity moved": [("bodyLinear = 0x180, bodyAngular = 0x190;",
                                          "bodyLinear = 0x180, bodyAngular = 0x194;")],
    "trajectory type moved": [("static_cast<std::int32_t>(vm_read32(vehicleState))",
                               "static_cast<std::int32_t>(vm_read32(vehicleState + 4))")],
    "trajectory player not marked": [("static_cast<unsigned>(id == playerId)",
                                      "static_cast<unsigned>(id == 0)")],
    # One clock for all: the hook runs the plan of the frame.
    "one clock runs one tick more": [("    for (unsigned tick = 0; tick < plan.ticks; ++tick) {",
                                      "    for (unsigned tick = 0; tick <= plan.ticks; ++tick) {")],
    # The bound is a division, not the literal 0: GCC -Wtype-limits rejects an
    # unsigned comparison with 0, and a mutant must fail by its behavior.
    "one clock runs no tick": [("    for (unsigned tick = 0; tick < plan.ticks; ++tick) {",
                                "    for (unsigned tick = 0; tick < plan.ticks / 1000000u; ++tick) {")],
    "one clock pause keeps the clock": [
         ("        physics_clock::resetFrame();\n        lastChase = {};\n        return;\n"
          "    }\n    const auto plan = physics_clock::takePrevious();",
         "        lastChase = {};\n        return;\n    }\n    const auto plan = physics_clock::takePrevious();")],
    "one clock frame without a tick not counted": [
        ("    // A frame without a tick is a frame too: the camera reads a span of zero.\n"
         "    ++trajectoryFrame;\n", "    // A frame without a tick is a frame too.\n")],
    "one clock copy after the last tick": [("        if (tick + 1 < plan.ticks)\n            saveChaseInput(context);",
                                            "        if (tick < plan.ticks)\n            saveChaseInput(context);")],
    # The entry of a frame runs the plan of the frame before (issue 333, the
    # lost ticks). The entry of its own frame must not run that plan.
    "hook reads the current plan": [("    const auto plan = physics_clock::takePrevious();",
                                    "    const auto plan = physics_clock::clock().plan;")],
    "skipped entry line dropped": [("        logSkippedEntry(entry, physics_clock::clock().previous.ticks);\n",
                                   "")],
    "skipped entry line behind a count": [
        ("    if (frame.substeps == 0) {\n        counts.skipped.fetch_add(1, relaxed);\n"
         "        logSkippedEntry(entry, physics_clock::clock().previous.ticks);\n",
         "    if (frame.substeps == 0) {\n        counts.skipped.fetch_add(1, relaxed);\n"
         "        if (counts.skipped.load(relaxed) == 2) "
         "logSkippedEntry(entry, physics_clock::clock().previous.ticks);\n")],
    "one clock first tick at the later rate": [("        const float seconds = tick ? plan.tickSeconds : plan.firstSeconds;\n"
                                               "        // The guest function returns void",
                                               "        const float seconds = plan.tickSeconds;\n"
                                               "        // The guest function returns void")],
    # The chase body runs only in a present with a tick (one clock for all).
    # The plan of the present is the plan of the frame before that the Havok
    # entry took, not the plan of the frame of the call.
    "chase body runs on 0 ticks": [
        ("    return presentPlan.frame == trajectoryFrame && presentPlan.ticks >= 1;",
         "    return presentPlan.frame == trajectoryFrame && presentPlan.ticks + 1u >= 1u;")],
    "chase body skips a present with a tick": [
        ("    return presentPlan.frame == trajectoryFrame && presentPlan.ticks >= 1;",
         "    return presentPlan.frame == trajectoryFrame && presentPlan.ticks >= 2;")],
    "chase reads the plan of its own frame": [
        ("    presentPlan = {trajectoryFrame, plan.ticks};",
         "    presentPlan = {trajectoryFrame, physics_clock::clock().plan.ticks};")],
    # The fidelity log (MS_VEHICLE_FIDELITY=1): the planned loop prints no tick.
    "fidelity prints no tick": [(
        "        if (armTrace()) publishTick();\n"
        "        if (physics_clock::fidelityLogOn()) fidelityTickLine(context);\n"
        "        if (armRagdollDtTickOn()) armRagdollDtTick(seconds);\n"
        "        if (armRagdollTickDriveOn()) armRagdollTickDriveTick(context, seconds, tick + 1 == plan.ticks);\n",
        "        if (armTrace()) publishTick();\n"
        "        if (armRagdollDtTickOn()) armRagdollDtTick(seconds);\n"
        "        if (armRagdollTickDriveOn()) armRagdollTickDriveTick(context, seconds, tick + 1 == plan.ticks);\n")],
    "fidelity tick number stays": [
        ("    s.tick = physics_clock::fidelityTick().fetch_add(1, relaxed);\n", "    s.tick = 0;\n")],
    "fidelity lists a vehicle without a body": [
        ("        if (!body) continue;\n        if (s.vehicleCount == fidelity_log::maxVehicles) break;\n",
         "        if (s.vehicleCount == fidelity_log::maxVehicles) break;\n")],
    "fidelity speed is the position": [
        ("        readPosition(static_cast<std::uint32_t>(body + bodyLinear), v.linear);\n",
         "        readPosition(static_cast<std::uint32_t>(body + bodyPosition), v.linear);\n")],
    "fidelity rotation is not read": [
        ("        fidelity_log::orientation(rotation, v.orientation);\n", "        (void)rotation;\n")],
    # The rider lines (MS_VEHICLE_FIDELITY=2): the word of the Character is an
    # EID; the driver entry with that EID gives the vehicleID.
    "fidelity rider compares the eid": [
        ("        const std::uint32_t vehicle = driverVehicleOfEid(context, rider.eid);\n",
         "        const std::uint32_t vehicle = rider.eid ? rider.eid : driverVehicleOfEid(context, rider.eid);\n")],
    "fidelity rider line names the eid": [
        ("        r.vehicle = vehicle;\n", "        r.vehicle = rider.eid;\n")],
    "fidelity rider takes driver zero": [
        ("        if (vm_read32(entry + driverEid) == eid) return vm_read32(entry + driverVehicle);\n",
         "        if (vm_read32(entry + driverEid) == eid) return vm_read32(manager + driverVehicle);\n")],
    "fidelity rider list keeps the frame": [
        ("    if (fidelityRiderFrame != trajectoryFrame) {\n        fidelityRiderFrame = trajectoryFrame;\n"
         "        fidelityRiderCount = 0;\n    }\n",
         "    if (fidelityRiderFrame != trajectoryFrame) fidelityRiderFrame = trajectoryFrame;\n")],
    "fidelity rider end bone is the mid bone": [
        ("            readPosition(transforms + boneBytes * static_cast<std::uint32_t>(end), position[2 * a + 1]);\n",
         "            readPosition(transforms + boneBytes * static_cast<std::uint32_t>(mid), position[2 * a + 1]);\n")],
    # The collection of the riders (MS_VEHICLE_FIDELITY=3, =4 with the arm
    # trace): it runs with the arm trace off and on, and the tick line reads
    # the list of the same step.
    "fidelity rider needs the arm trace off": [(
        "    if (physics_clock::fidelityLogOn()) fidelityRider(context);\n    if (!armTrace()) {\n",
        "    if (physics_clock::fidelityLogOn() && !armTrace()) fidelityRider(context);\n    if (!armTrace()) {\n")],
    "fidelity rider needs the arm trace": [(
        "    if (physics_clock::fidelityLogOn()) fidelityRider(context);\n    if (!armTrace()) {\n",
        "    if (physics_clock::fidelityLogOn() && armTrace()) fidelityRider(context);\n    if (!armTrace()) {\n")],
    "fidelity rider list cleared at the tick": [(
        "    fidelity_log::Sample& s = fidelitySample;\n    s = fidelity_log::Sample{};\n",
        "    fidelity_log::Sample& s = fidelitySample;\n    s = fidelity_log::Sample{};\n    fidelityRiderCount = 0;\n")],
    "fidelity rider needs no vehicle of the batch": [
        ("        if (!rides || s.riderCount == fidelity_log::maxRiders) continue;\n",
         "        if (s.riderCount == fidelity_log::maxRiders) continue;\n")],
    # The ragdoll base of the player rider (issue 333, chain L; the fixture
    # tests ragdiag and ragdiagarms).
    "ragdoll record prints at trace level 1": [
        ("    if (armTraceLevel() == 2) {\n        if (!ragdoll.active || !ragdoll.base) {",
         "    if (armTraceLevel() == 1) {\n        if (!ragdoll.active || !ragdoll.base) {")],
    "ragdoll record prints without the call of the feedback": [
        ("        if (!ragdoll.active || !ragdoll.base) {", "        if (!ragdoll.active) {")],
    "ragdoll trace takes any pose": [
        ("                         pose == vm_read32(ragdollFrame.self + characterPose);\n",
         "                         pose != 0;\n")],
    "ragdoll trace takes any call site of the pose": [
        ("    const bool capture = context->lr == feedbackPoseReturn && armTraceLevel() == 2 && ragdollFrame.inside &&\n",
         "    const bool capture = context->lr != feedbackPoseReturn + 1 && armTraceLevel() == 2 &&"
         " ragdollFrame.inside &&\n")],
    "ragdoll trace takes any instance": [
        ("                         instance && instance == ragdollInstance(ragdollFrame.self);\n",
         "                         instance != 0;\n")],
    "ragdoll trace takes any call site of the ragdoll pose": [
        ("    const bool capture = context->lr == feedbackRagdollPoseReturn && armTraceLevel() == 2 &&"
         " ragdollFrame.inside &&\n",
         "    const bool capture = context->lr != feedbackRagdollPoseReturn + 1 && armTraceLevel() == 2 &&"
         " ragdollFrame.inside &&\n")],
    "ragdoll trace drops the animation side": [
        ("    if (capture) readArmBones(vm_read32(pose + 0x10), modelTranslation, ragdollFrame.animation);\n",
         "    if (capture && pose == 0) readArmBones(vm_read32(pose + 0x10), modelTranslation, ragdollFrame.animation);\n")],
    "ragdoll trace drops the ragdoll side": [
        ("    if (capture) readArmBones(output, 0, ragdollFrame.ragdollPose);\n",
         "    if (capture && output == 0) readArmBones(output, 0, ragdollFrame.ragdollPose);\n")],
    "ragdoll trace reads the ragdoll pose at the transform offset": [
        ("    if (capture) readArmBones(output, 0, ragdollFrame.ragdollPose);\n",
         "    if (capture) readArmBones(output, modelTranslation, ragdollFrame.ragdollPose);\n")],
    "ragdoll trace reads the animation pose at the qs offset": [
        ("constexpr std::uint32_t modelTranslation = 0x10, feedbackPoseReturn = 0x002434E0,\n",
         "constexpr std::uint32_t modelTranslation = 0x0, feedbackPoseReturn = 0x002434E0,\n")],
    "ragdoll trace multiplies by dt": [
        ("            frame.velocity[c] = dt > 0.0f ? (frame.next[c] - frame.now[c]) / dt : std::nanf(\"\");\n",
         "            frame.velocity[c] = dt > 0.0f ? (frame.next[c] - frame.now[c]) * dt : std::nanf(\"\");\n")],
    "ragdoll trace reads the next row as now": [
        ("        readPosition(static_cast<std::uint32_t>(context->gpr[6]) + matrixRow, frame.now);\n",
         "        readPosition(static_cast<std::uint32_t>(context->gpr[7]) + matrixRow, frame.now);\n")],
    "ragdoll base of the first tick acts at the first tick too": [
        ("        if (index) {\n            if (ragdollBase.saved) {",
         "        if (true) {\n            if (ragdollBase.saved) {")],
    "ragdoll base of the first tick keeps the matrices of the tick": [
        ("                std::memcpy(now, ragdollBase.now, sizeof(now));\n"
         "                std::memcpy(next, ragdollBase.next, sizeof(next));\n", "")],
    "ragdoll base of the first tick saves no matrices": [
        ("            readMatrix(context->gpr[6], ragdollBase.now);\n"
         "            readMatrix(context->gpr[7], ragdollBase.next);\n", "")],
    "ragdoll base of the first tick writes no back chain": [
        ("        vm_write64(address, saved.r1);\n", "")],
    "ragdoll base of the first tick holds the matrices in the linkage area": [
        ("ragdollScratchNow = 0x60, ragdollScratchNext = 0xA0;",
         "ragdollScratchNow = 0x08, ragdollScratchNext = 0x48;")],
    "ragdoll diagnostic leaves r1 below its frame": [
        ("    if (saved.redirected) context->gpr[1] = saved.r1;\n", "")],
    "ragdoll diagnostic does not restore r6 and r7": [
        ("    context->gpr[6] = saved.r6;\n    context->gpr[7] = saved.r7;\n", "")],
    "ragdoll base of the tick keeps the prediction": [
        ("            for (unsigned w = 0; w != 4; ++w) next[matrixRowWord + w] = now[matrixRowWord + w];\n",
         "            next[matrixRowWord] = next[matrixRowWord];\n")],
    "ragdoll base of the tick acts at the first tick too": [
        ("        if (index) {\n            readMatrix(context->gpr[6], now);",
         "        if (true) {\n            readMatrix(context->gpr[6], now);")],
    "ragdoll animation hold acts at the first tick too": [
        ("        hold = character_tick::index() >= 1;\n", "        hold = true;\n")],
    "ragdoll animation hold acts for another character": [
        ("    if (switches.on[ragdollAnimHold] && context->lr == characterUpdateReturn && playerRider(context)) {\n",
         "    if (switches.on[ragdollAnimHold] && context->lr == characterUpdateReturn &&"
         " (playerRider(context) || context->gpr[3] != 0)) {\n")],
    "ragdoll base diagnostic acts for another character": [
        ("    if (!frame.active || controller != vm_read32(frame.self + characterRagdoll)) return false;\n",
         "    if (!frame.active || !controller) return false;\n")],
    "ragdoll diagnostic needs no character update per tick": [
        ("        if (parsed.any && !character_tick::on())\n",
         "        if (parsed.any && !ragdollDiagnosticNames[0][0])\n")],
    "ragdoll switch takes any value": [
        ("            if (mode && std::strcmp(mode, \"0\") && std::strcmp(mode, \"1\"))\n",
         "            if (mode && std::strcmp(mode, \"0\") && std::strcmp(mode, \"1\") == 2)\n")],
    "ragdoll trace takes level three": [
        ("        if (std::strcmp(mode, \"2\") == 0) return 2u;\n",
         "        if (std::strcmp(mode, \"2\") == 0 || mode[0] > '2') return 2u;\n")],
    "ragdoll diagnostic prints no line": [
        ("    std::fprintf(stderr, \"[ragdiag] %s=1\\n\", ragdollDiagnosticNames[diagnostic]);\n", "")],
    "ragdoll diagnostic prints a line at each evaluation": [
        ("    if (announced[diagnostic].exchange(true, std::memory_order_relaxed)) return;\n",
         "    (void)announced[diagnostic].exchange(true, std::memory_order_relaxed);\n")],
}


# The plan of the frame before lives in physics_clock.h. Each mutant must
# make at least one case fail.
CLOCK_MUTANTS = {
    "plan of the frame before not kept": [("    c.previous = c.plan;\n", "")],
    "entry takes the plan of the frame": [("    c.previous = c.plan;\n", "    c.previous = plan;\n")],
    "plan of the frame before not cleared": [("    clock().previous = FramePlan{};\n", "")],
    # The time of the ticks a command acts on (driveHorizonSeconds).
    "drive horizon of one tick": [("    if (plan.ticks) return horizonOf(plan);\n", "    if (plan.ticks) return plan.firstSeconds;\n")],
    "drive horizon without a prediction": [
        ("    Clock next = clock();\n    const FramePlan predicted = planClock(next, clock().lastWallUs, clock().lastRate);\n"
         "    if (predicted.ticks) return horizonOf(predicted);\n", "")],
    "drive horizon predicts on the clock": [("    Clock next = clock();\n", "    Clock& next = clock();\n")],
    "drive horizon of no tick is zero": [("    return static_cast<float>(1.0 / hz);\n", "    return 0.0f;\n")],
    # keepPlan takes the wall time: the mutant keeps the parameter in use.
    "plan clock keeps no wall time": [("    c.lastWallUs = wallUs;\n", "    c.lastWallUs = 0 * wallUs;\n")],
}


def toolchain():
    environment = os.environ.copy()
    if os.name == "nt":
        import project
        environment.update(project.build_environment())
    environment.pop(VARIABLE, None)
    environment.pop(TRAJECTORY_VARIABLE, None)
    environment.pop("MS_PHYSICS_HZ", None)
    environment.pop("MS_FRAME_TICKS", None)
    compiler = environment.get("MV_CLANG") or environment.get("CXX") or "c++"
    name = Path(compiler).name.lower()
    return environment, compiler, name in {"cl", "cl.exe", "clang-cl", "clang-cl.exe"}


def compile_command(compiler, msvc, work, exe, include, sources, syntax_only):
    if msvc:
        command = [compiler, "/nologo", "/std:c++17", "/EHsc", "/W4", "/WX", "/D_CRT_SECURE_NO_WARNINGS"]
        command += ["/Zs"] if syntax_only else [f"/Fo{work}{os.sep}", f"/Fe:{exe}", "/DMOTORSTORM_VEHICLE_STEP_FIXTURE=1"]
    else:
        command = [compiler, "-std=c++17", "-Wall", "-Wextra", "-Werror"]
        command += ["-fsyntax-only"] if syntax_only else ["-o", str(exe), "-DMOTORSTORM_VEHICLE_STEP_FIXTURE=1"]
    for directory in [*include, HOOK.parent, ROOT / "src"]:
        command += [f"/I{directory}"] if msvc else ["-I", str(directory)]
    return [*command, *map(str, sources)]


def thread_tokens(text):
    """The thread hashes of the [arm] line change with each run. Each distinct
    number reads as T1, T2 and so on, in order of first value. A 0 of a mutant
    is its own token."""
    seen = []

    def token(match):
        if match.group(2) not in seen:
            seen.append(match.group(2))
        return f" {match.group(1)}=T{seen.index(match.group(2)) + 1}"

    return re.sub(r" (st|nt|lt)=(\d+)", token, text)


def failing_cases(exe, environment):
    """Return the names of the cases that fail. The identifier of the host
    thread changes with each run: the comparison reads it as N."""
    failed = []
    for name, (value, out, err, other) in CASES.items():
        child = dict(environment)
        child.pop(VARIABLE, None)
        child.pop(TRAJECTORY_VARIABLE, None)
        child.pop("MS_PHYSICS_HZ", None)
        child.pop("MS_FRAME_TICKS", None)
        child.pop("MS_ARM_TRACE", None)
        child.pop("MS_CHARACTER_PER_TICK", None)
        child.pop("MS_RAG_BASE_FIRST_TICK", None)
        child.pop("MS_RAG_NEXT_NOW", None)
        child.pop("MS_RAG_ANIM_HOLD", None)
        child.pop("MS_VEHICLE_STEP_FIXTURE_TEST", None)
        child.pop("MS_VEHICLE_FIDELITY", None)
        child.pop("MS_FIDELITY_LOG", None)
        child.pop("MS_TICK_PATTERN", None)
        if value is not None:
            child[VARIABLE] = value
        child.update(other)
        run = subprocess.run([str(exe)], env=child, capture_output=True, text=True, timeout=30)
        error = re.sub(r" tid=\d+", " tid=N", run.stderr)
        error = thread_tokens(error)
        if (run.returncode, run.stdout, error) != (0, out, err):
            failed.append(name)
    return failed


# 3. Lifted trees.
def lifted_trees(argument):
    if argument:
        return [argument]
    return sorted(path.parent for path in (ROOT / "build/generated").glob("*/ppu/ppu_recomp.h"))


def audit_body(tree):
    """Each hooked body occurs in one unit of the tree and keeps its identity."""
    found = {symbol: [] for symbol, _original, _native, _sha in FUNCTIONS}
    patterns = {symbol: rb'\bvoid\s+' + symbol.encode() + rb'\s*\(\s*ppu_context\s*\*\s*ctx\s*\)\s*\{'
                for symbol in found}
    for unit in sorted(tree.glob("*.cpp")):
        source = unit.read_bytes()
        for symbol, pattern in patterns.items():
            if re.search(pattern, source):
                match, end = binding.definition(source, symbol)
                found[symbol].append((unit.name, hashlib.sha256(
                    source[match.start():end].replace(b'\r\n', b'\n')).hexdigest()))
    units = []
    for symbol, _original, _native, sha in FUNCTIONS:
        assert [item[1] for item in found[symbol]] == [sha], f"{symbol}: {found[symbol]} in {tree}"
        units.append(tree / found[symbol][0][0])
    return units


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--generated", type=Path,
                        help="lifted tree, the directory that holds ppu_recomp.h")
    argument = parser.parse_args().generated
    out = ROOT / "build/self-tests/vehicle-step-log"
    out.mkdir(parents=True, exist_ok=True)

    launcher = LAUNCHER.read_text(encoding="utf-8")
    audit_launcher(launcher)
    launcher_mutants = rejects({"launcher": launcher}, lambda t: audit_launcher(t["launcher"]),
                               [(name, "launcher", pair) for name, pair in LAUNCHER_MUTANTS.items()])

    texts = {"cmake": CMAKE.read_text(encoding="utf-8"), "build": BUILD.read_text(encoding="utf-8"),
             "script": SCRIPT.read_text(encoding="utf-8"), "hook": HOOK.read_text(encoding="utf-8")}
    audit_registration(texts["cmake"], texts["build"], texts["script"], texts["hook"])
    registration_mutants = rejects(
        texts, lambda t: audit_registration(t["cmake"], t["build"], t["script"], t["hook"]),
        REGISTRATION_MUTANTS)

    environment, compiler, msvc = toolchain()
    (out / "ppu_recomp.h").write_text(HEADER, encoding="utf-8")
    fixture = out / "fixture.cpp"
    source = FIXTURE.encode()
    match, end = binding.definition(source, binding.CHASE_UPDATE.symbol)
    contract = replace(binding.CHASE_UPDATE, body_sha256=hashlib.sha256(source[match.start():end]).hexdigest())
    fixture.write_bytes(binding.transform(source, contract))
    exe = out / ("fixture.exe" if os.name == "nt" else "fixture")
    command = compile_command(compiler, msvc, out, exe, [out], [HOOK, fixture], False)
    build = subprocess.run(command, env=environment, capture_output=True, text=True)
    (out / "build.log").write_text(build.stdout + build.stderr, encoding="utf-8")
    assert build.returncode == 0, build.stdout + build.stderr
    assert failing_cases(exe, environment) == [], "hook fails a case"

    hook_mutants = []
    for name, replacements in HOOK_MUTANTS.items():
        mutant = out / "mutant.cpp"
        mutant.write_text(changed(texts["hook"], replacements), encoding="utf-8")
        built = subprocess.run(compile_command(compiler, msvc, out, exe, [out], [mutant, fixture], False),
                               env=environment, capture_output=True, text=True)
        assert built.returncode == 0, f"{name}: {built.stdout + built.stderr}"
        assert failing_cases(exe, environment), f"mutant survived: {name}"
        hook_mutants.append(name)

    # The plan of the frame before lives in physics_clock.h. A clock mutant
    # builds the hook, the headers and the fixture from one directory: the
    # quoted include of each finds the mutant header. character_tick.h sits
    # beside physics_clock.h in the tree and includes it: its copy here makes
    # that include find the mutant header too.
    clock = (HOOK.parent / "physics_clock.h").read_text(encoding="utf-8")
    clock_out = out / "clock"
    clock_out.mkdir(exist_ok=True)
    (clock_out / "character_tick.h").write_bytes((HOOK.parent / "character_tick.h").read_bytes())
    (clock_out / "fixture.cpp").write_bytes(
        fixture.read_bytes().replace(b'#include "motorstorm/physics_clock.h"\n', b''))
    clock_mutants = []
    for name, replacements in CLOCK_MUTANTS.items():
        (clock_out / "physics_clock.h").write_text(changed(clock, replacements), encoding="utf-8")
        (clock_out / "mutant.cpp").write_text(texts["hook"], encoding="utf-8")
        built = subprocess.run(compile_command(compiler, msvc, clock_out, exe, [out],
                                               [clock_out / "mutant.cpp", clock_out / "fixture.cpp"], False),
                               env=environment, capture_output=True, text=True)
        assert built.returncode == 0, f"{name}: {built.stdout + built.stderr}"
        assert failing_cases(exe, environment), f"clock mutant survived: {name}"
        clock_mutants.append(name)
    (clock_out / "physics_clock.h").unlink()
    (clock_out / "character_tick.h").unlink()

    trees = lifted_trees(argument)
    units = [audit_body(tree) for tree in trees]
    for tree in trees:
        checked = subprocess.run(
            compile_command(compiler, msvc, out, exe, [tree, VENDOR], [HOOK], True),
            env=environment, capture_output=True, text=True)
        assert checked.returncode == 0, f"{tree}: {checked.stdout + checked.stderr}"

    (out / "result.json").write_text(json.dumps(dict(
        commands=[command], cases=CASES, launcher_mutants=launcher_mutants,
        registration_mutants=registration_mutants, hook_mutants=hook_mutants,
        clock_mutants=clock_mutants,
        lifted_units=[[str(unit) for unit in group] for group in units]), indent=2),
        encoding="utf-8")
    lifted = (f"lifted body and real-header syntax pass in {len(trees)} tree(s)"
              if trees else "no lifted tree: body identity and real-header syntax pass not run")
    print(f"PASS vehicle step rate observers: {len(CASES)} cases, {len(LAUNCHER_MUTANTS)} launcher "
          f"mutants, {len(REGISTRATION_MUTANTS)} registration mutants, {len(HOOK_MUTANTS)} hook "
          f"mutants, {len(CLOCK_MUTANTS)} clock mutants; {lifted}")


if __name__ == "__main__":
    main()
