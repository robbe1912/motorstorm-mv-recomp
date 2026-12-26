"""Check the vehicle step rate observers (--vehicle-step-log).

Parts:
1. Registration lines of the binding script, the CMake module, the build
   wrapper and the launcher. Mutants change one line.
2. The hook with an inline fixture. The six lifted functions stand in as
   authored stubs and the fixture owns the clock. Mutants change the hook
   source.
3. The identity of the six hooked lifted bodies, and a syntax-only pass of the
   hook with the real generated header. Both need a lifted tree.

Run: python scripts/check_vehicle_step_log.py [--generated <lifted tree>/ppu]
Without --generated, the script uses each lifted tree below build/generated.
No game runs.
"""

import argparse
import ast
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import native_game_binding as binding  # noqa: E402

LAUNCHER = ROOT / "scripts/run.py"
HOOK = ROOT / "src/motorstorm/vehicle_step_log.cpp"
CMAKE = ROOT / "src/motorstorm/native_world.cmake"
BUILD = ROOT / "scripts/project.py"
SCRIPT = ROOT / "scripts/native_game_binding.py"
VENDOR = ROOT / "vendor/ps3recomp/include"

# (symbol, original, native, sha256 of the lifted body)
FUNCTIONS = (
    ("func_004F0BF0", "game_original_havok_update", "motorstorm_observe_havok_update",
     "0568fc562eb761b591ad6dbd6a75bd6a495f8a8c3d0d7d4b71de4ebabd1ef2a5"),
    ("func_004F05D0", "game_original_havok_system_update", "motorstorm_observe_havok_system_update",
     "65f37d10d31738e52984aab5e4108e9cc43ea04671acb670795f4e06b1419dab"),
    ("func_008A34BC", "game_original_action_pre_update", "motorstorm_observe_action_pre_update",
     "2a3cad3dc9b47ffe723d6fa135f0f92b25a4f6af2a507c3360974a1afaa111d8"),
    ("func_008A3CEC", "game_original_action_post_post_update",
     "motorstorm_observe_action_post_post_update",
     "f42db138711d9a27ff00d4218949ae9cb9fcfb9f1c6b613cb0c1f83d35d1bd27"),
    ("func_00655258", "game_original_apply_car_action", "motorstorm_observe_apply_car_action",
     "41f2f6cf9c93332e11fffb1f82b90524582ed27b32e93eb22175a0b23eb1f152"),
    ("func_00655B2C", "game_original_apply_bike_action", "motorstorm_observe_apply_bike_action",
     "8170e84c8028fc4ec03216e4595880dc9d5dc384048560caf36fa090eb875151"),
)
VARIABLE = "MS_VEHICLE_STEP_LOG"
MESSAGE = "MS_VEHICLE_STEP_LOG must be 0 or 1"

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
BUILD_RECORD = "or args.vehicle_step_log"
KNOWN = "(*VEHICLE_STEP_OBSERVERS, PRODUCTION, JOB_WAIT"
SCRIPT_OPTION = "parser.add_argument('--vehicle-step-log', action='store_true',"
SCRIPT_SELECT = "        selected.extend(VEHICLE_STEP_OBSERVERS)"
REGISTRATION_MUTANTS = (
    ("cmake option default on", "cmake", (CMAKE_OPTION, CMAKE_OPTION.replace(" OFF)", " ON)"))),
    ("cmake steps skip the option", "cmake", (CMAKE_SKIP, "if(NOT PORT_NATIVE_WORLD_TRANSFORMS")),
    ("cmake without binding option", "cmake", (CMAKE_BINDING_OPTION, "")),
    ("cmake without source", "cmake", (CMAKE_SOURCE, "")),
    ("build without option", "build", (BUILD_OPTION, "b.add_argument('--step-log',action='store_true'")),
    ("build binds any ELF", "build", (BUILD_REQUEST, "vehicle_step_log = args.vehicle_step_log")),
    ("build without define", "build", (BUILD_DEFINE, "")),
    ("build without identity flag", "build", (BUILD_FLAG, "")),
    ("build without binding record", "build", (BUILD_RECORD, "")),
    ("binding not known", "script", (KNOWN, "(*VEHICLE_STEP_PRE_UPDATE, PRODUCTION, JOB_WAIT")),
    ("binding without option", "script", (SCRIPT_OPTION, "")),
    ("binding never selected", "script", (SCRIPT_SELECT, "")),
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
    know the option. The six contracts keep their identity."""
    for name, text, line in (
        ("cmake option", cmake, CMAKE_OPTION),
        ("cmake binding option", cmake, CMAKE_BINDING_OPTION),
        ("cmake source", cmake, CMAKE_SOURCE),
        ("build option", build, BUILD_OPTION),
        ("build request", build, BUILD_REQUEST),
        ("build define", build, BUILD_DEFINE),
        ("build flag", build, BUILD_FLAG),
        ("binding known list", script, KNOWN),
        ("binding option", script, SCRIPT_OPTION),
        ("binding select", script, SCRIPT_SELECT),
    ):
        assert text.count(line) == 1, f"{name} occurs {text.count(line)} times"
    assert cmake.count(CMAKE_SKIP) == 2, f"cmake early returns: {cmake.count(CMAKE_SKIP)}"
    # The observer alone must request the binding record. Other flags can move.
    guards = [node.test for node in ast.walk(ast.parse(build)) if isinstance(node, ast.If)
              and any(isinstance(stmt, ast.Assign) and any(
                  ast.unparse(target) == "identity['native_world_binding']" for target in stmt.targets)
                      for stmt in node.body)]
    assert len(guards) == 1, "expected one native world binding record"
    guard = guards[0]
    assert isinstance(guard, ast.BoolOp) and isinstance(guard.op, ast.Or)
    assert sum(ast.unparse(term) == "args.vehicle_step_log" for term in guard.values) == 1, "build record"
    observers = binding.VEHICLE_STEP_OBSERVERS
    assert tuple((c.symbol, c.original, c.native, c.body_sha256, c.elf_sha256)
                 for c in observers) == tuple(f + (binding.PRODUCTION.elf_sha256,) for f in FUNCTIONS)
    for _symbol, original, native, _sha in FUNCTIONS:
        assert hook.count(f"void {original}(ppu_context*);") == 1, original
        assert hook.count(f"void {native}(ppu_context* context) {{") == 1, native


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
          "struct ppu_context { std::uint64_t gpr[32]{}; double fpr[32]{}; std::uint64_t lr{}; };\n"
          "std::uint32_t vm_read32(std::uint64_t address);\n")
FIXTURE = r'''#include "ppu_recomp.h"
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
}

// The stand-ins of the six lifted functions count the calls. The stand-in of
// HavokUpdate plays the events of the frame. r3 and f1 are volatile: the
// stand-in of applyActionPreUpdate clears them, as a real callee can.
void game_original_havok_update(ppu_context*) {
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

std::uint32_t vm_read32(std::uint64_t address) {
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

std::chrono::steady_clock::time_point motorstorm_vehicle_step_fixture_now() {
    fixtureClock += std::chrono::milliseconds(400);
    return std::chrono::steady_clock::time_point(fixtureClock);
}

int main() {
    try {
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
NEXT = ("[vstep] wall_us=1200000 frames=3 skip=0 substeps=0/2/0/1/0/0/0/0 pre=8 fixed=4 "
        "n=0/0/0/0/2/2/0/0/0/4/0/0/0/0 vel=8 chassis=8 car=4 bike=4 chassis_max_frame=3 "
        "pre_dt_ms=12.520/16.700 unit_ms=1.863/2.032 tid=N\n")
REJECTED = f"message={MESSAGE}\n"
CASES = {
    # name: (MS_VEHICLE_STEP_LOG or None, stdout, stderr)
    "unset": (None, CALLED, ""),
    "zero": ("0", CALLED, ""),
    "one": ("1", OBSERVED, LINE + NEXT),
}
for label, value in (("two", "2"), ("true", "true"), ("empty", "")):
    CASES[f"reject {label}"] = (value, REJECTED, "")
OFF_UPDATE = ("    if (!logging()) {\n        game_original_havok_update(context);\n"
              "        return;\n    }\n")
OFF_PRE = ("    if (!logging()) {\n        game_original_action_pre_update(context);\n"
           "        return;\n    }\n")
HOOK_MUTANTS = {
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
}


def toolchain():
    environment = os.environ.copy()
    if os.name == "nt":
        import project
        environment.update(project.build_environment())
    environment.pop(VARIABLE, None)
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
    for directory in include:
        command += [f"/I{directory}"] if msvc else ["-I", str(directory)]
    return [*command, *map(str, sources)]


def failing_cases(exe, environment):
    """Return the names of the cases that fail. The identifier of the host
    thread changes with each run: the comparison reads it as N."""
    failed = []
    for name, (value, out, err) in CASES.items():
        child = dict(environment)
        child.pop(VARIABLE, None)
        if value is not None:
            child[VARIABLE] = value
        run = subprocess.run([str(exe)], env=child, capture_output=True, text=True, timeout=30)
        error = re.sub(r" tid=\d+", " tid=N", run.stderr)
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
    fixture.write_text(FIXTURE, encoding="utf-8")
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
        lifted_units=[[str(unit) for unit in group] for group in units]), indent=2),
        encoding="utf-8")
    lifted = (f"lifted body and real-header syntax pass in {len(trees)} tree(s)"
              if trees else "no lifted tree: body identity and real-header syntax pass not run")
    print(f"PASS vehicle step rate observers: {len(CASES)} cases, {len(LAUNCHER_MUTANTS)} launcher "
          f"mutants, {len(REGISTRATION_MUTANTS)} registration mutants, {len(HOOK_MUTANTS)} hook "
          f"mutants; {lifted}")


if __name__ == "__main__":
    main()
