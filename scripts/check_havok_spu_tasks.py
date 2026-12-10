"""Check the opt-in Havok SPU task count switch (--havok-spu-tasks).

Parts:
1. Launcher lines. Each line must occur once and in order. Mutants change one line.
2. Registration lines of the binding script, the CMake module, the build wrapper
   and the hook. Mutants change one line.
3. The hook with an inline fixture. The fixture stands in for the lifted guest
   function. Mutants change the hook source.
4. The identity of the hooked lifted body, and a syntax-only pass of the hook
   with the real generated header. Both need a lifted tree.
No game runs.

Run: python scripts/check_havok_spu_tasks.py [--generated <lifted tree>/ppu]
Without --generated, the script uses each lifted tree below build/generated.
"""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import check_havok_threads as shared  # noqa: E402
import native_game_binding as binding  # noqa: E402

LAUNCHER = ROOT / "scripts/run.py"
HOOK = ROOT / "src/motorstorm/havok_spu_tasks.cpp"
CMAKE = ROOT / "src/motorstorm/native_world.cmake"
BUILD = ROOT / "scripts/project.py"
SCRIPT = ROOT / "scripts/native_game_binding.py"
VENDOR = ROOT / "vendor/ps3recomp/include"

SYMBOL = "func_004F18A0"
ORIGINAL = "game_original_havok_system"
NATIVE = "motorstorm_havok_spu_tasks"
BODY_SHA256 = "271d4a5b2caf258f7c1fe0061c0a13c01f5cc38027bf19233da51e92e029704d"
VARIABLE = "MS_HAVOK_SPU_TASKS"
MESSAGE = "MS_HAVOK_SPU_TASKS must be 0 or 1..6"

# 1. Launcher lines.
ARGUMENT = "    ap.add_argument('--havok-spu-tasks',type=int,default=0,"
RANGE = ("    if not 0<=args.havok_spu_tasks<=6: raise SystemExit('Havok SPU task count must be 0 "
         "(game count) or 1..6; no process launched')")
GUARD = ("    if args.havok_spu_tasks:\n"
         "        identity=admitted['build_identity']\n"
         "        if not identity.get('havok_spu_tasks') or identity.get('sha256') != admitted['exe_sha256']:\n"
         "            raise SystemExit('Havok SPU task count above 0 requires a matching "
         "--havok-spu-tasks build; no process launched')")
SET = "    env['MS_HAVOK_SPU_TASKS']=str(args.havok_spu_tasks)"
RECORD = "    record['environment']['MS_HAVOK_SPU_TASKS'] = env['MS_HAVOK_SPU_TASKS']"
LAUNCHER_LINES = (("argument", ARGUMENT), ("range", RANGE), ("build guard", GUARD),
                  ("set", SET), ("record", RECORD))
LAUNCHER_MUTANTS = {
    "no-argument": (ARGUMENT, "    # removed\n"),
    "argument-default-six": ("'--havok-spu-tasks',type=int,default=0,",
                             "'--havok-spu-tasks',type=int,default=6,"),
    "no-range": (RANGE, ""),
    "range-to-sixty": ("if not 0<=args.havok_spu_tasks<=6:", "if not 0<=args.havok_spu_tasks<=60:"),
    "no-build-guard": (GUARD, "    pass"),
    "guard-off": (GUARD, GUARD.replace("    if args.havok_spu_tasks:", "    if False:")),
    "guard-other-flag": (GUARD, GUARD.replace("identity.get('havok_spu_tasks')",
                                              "identity.get('native_visibility')")),
    "guard-any-executable": (GUARD, GUARD.replace(
        " or identity.get('sha256') != admitted['exe_sha256']", "")),
    "no-set": (SET, ""),
    "set-inherited": (SET, "    env['MS_HAVOK_SPU_TASKS']=os.environ.get('MS_HAVOK_SPU_TASKS','0')"),
    "no-record": (RECORD, ""),
    "record-constant": (RECORD, "    record['environment']['MS_HAVOK_SPU_TASKS'] = '0'"),
}


def audit_launcher(text):
    """Each launcher line occurs once. The order is argument, range, guard, set, record."""
    places = []
    for name, line in LAUNCHER_LINES:
        assert text.count(line) == 1, f"launcher: {name} occurs {text.count(line)} times"
        places.append(text.index(line))
    assert places == sorted(places), "launcher: wrong order"


# 2. Registration lines.
CMAKE_OPTION = 'option(PORT_HAVOK_SPU_TASKS "Bind the opt-in Havok SPU task count switch" OFF)'
CMAKE_SKIP = " AND NOT PORT_HAVOK_SPU_TASKS"
CMAKE_BINDING_OPTION = "        list(APPEND binding_options --havok-spu-tasks)"
CMAKE_SOURCE = ('        list(APPEND baseline_sources '
                '"${MOTORSTORM_NATIVE_SOURCE_DIR}/havok_spu_tasks.cpp")')
BUILD_OPTION = "b.add_argument('--havok-spu-tasks',action='store_true'"
BUILD_REQUEST = ("havok_spu_tasks = args.havok_spu_tasks and "
                 "hashlib.sha256(c['elf'].read_bytes()).hexdigest() == PRODUCTION.elf_sha256")
BUILD_DEFINE = "f'-DPORT_HAVOK_SPU_TASKS={\"ON\" if havok_spu_tasks else \"OFF\"}',"
BUILD_FLAG = "identity['havok_spu_tasks']=havok_spu_tasks"
BUILD_RECORD = "or args.capture_jobs or havok_spu_tasks or memory_copy or frame_time:"
CONTRACT = ("HAVOK_SPU_TASKS = Contract(PRODUCTION.elf_sha256,\n"
            f"    '{BODY_SHA256}',\n"
            f"    '{SYMBOL}', '{ORIGINAL}', '{NATIVE}')")
KNOWN = "FRAME_TIME, HAVOK_SPU_TASKS, MENU_VIDEO,"
SCRIPT_OPTION = "parser.add_argument('--havok-spu-tasks', action='store_true')"
SCRIPT_SELECT = "        selected.append(HAVOK_SPU_TASKS)"
HOOK_ORIGINAL = f"void {ORIGINAL}(ppu_context*);"
HOOK_ENTRY = f"void {NATIVE}(ppu_context* context) {{"


def audit_registration(cmake, build, script, hook):
    """Each registration line occurs once. Both early returns of the CMake module know the option."""
    for name, text, line in (
        ("cmake option", cmake, CMAKE_OPTION),
        ("cmake binding option", cmake, CMAKE_BINDING_OPTION),
        ("cmake source", cmake, CMAKE_SOURCE),
        ("build option", build, BUILD_OPTION),
        ("build request", build, BUILD_REQUEST),
        ("build define", build, BUILD_DEFINE),
        ("build flag", build, BUILD_FLAG),
        ("build record", build, BUILD_RECORD),
        ("binding contract", script, CONTRACT),
        ("binding known list", script, KNOWN),
        ("binding option", script, SCRIPT_OPTION),
        ("binding select", script, SCRIPT_SELECT),
        ("hook original", hook, HOOK_ORIGINAL),
        ("hook entry", hook, HOOK_ENTRY),
    ):
        assert text.count(line) == 1, f"{name} occurs {text.count(line)} times"
    assert cmake.count(CMAKE_SKIP) == 2, f"cmake early returns: {cmake.count(CMAKE_SKIP)}"
    contract = binding.HAVOK_SPU_TASKS
    assert (contract.elf_sha256, contract.body_sha256, contract.symbol, contract.original,
            contract.native) == (binding.PRODUCTION.elf_sha256, BODY_SHA256, SYMBOL, ORIGINAL, NATIVE)


# The two early returns of the module. Each names every port option.
CHAIN_BIND = ("NOT PORT_NATIVE_WORLD_TRANSFORMS AND NOT PORT_NATIVE_JOB_WAIT"
              " AND NOT PORT_NATIVE_VISIBILITY AND NOT PORT_NATIVE_PCM_CUBIC"
              " AND NOT PORT_NATIVE_PARTICLE_RANDOM AND NOT PORT_NATIVE_PARTICLE_COLLISIONS"
              " AND NOT PORT_NATIVE_VEHICLE_UPDATE AND NOT PORT_NATIVE_PARTICLE_KERNEL"
              " AND NOT PORT_NATIVE_PVS AND NOT PORT_DEFORMATION_DEPTH_OBSERVER"
              " AND NOT PORT_QUEUE_CALL_OBSERVATION AND NOT PORT_NATIVE_MENU_BOOT"
              " AND NOT PORT_HAVOK_THREADS AND NOT PORT_NATIVE_VISIBILITY_BATCH"
              " AND NOT PORT_NATIVE_MEMORY_COPY AND NOT PORT_NATIVE_FRAME_TIME"
              " AND NOT PORT_HAVOK_SPU_TASKS)")
CHAIN_CONFIGURE = ("NOT PORT_NATIVE_WORLD_TRANSFORMS AND NOT PORT_NATIVE_COMPRESSOR_BLOCK"
                   " AND NOT PORT_NATIVE_JOB_WAIT AND NOT PORT_NATIVE_VISIBILITY"
                   " AND NOT PORT_NATIVE_PARTICLE_THRESHOLDS AND NOT PORT_NATIVE_PCM_CUBIC"
                   " AND NOT PORT_NATIVE_VEHICLE_UPDATE AND NOT PORT_NATIVE_PARTICLE_KERNEL"
                   " AND NOT PORT_NATIVE_PVS AND NOT PORT_DEFORMATION_DEPTH_OBSERVER"
                   " AND NOT PORT_QUEUE_CALL_OBSERVATION AND NOT PORT_NATIVE_MENU_BOOT"
                   " AND NOT PORT_HAVOK_THREADS AND NOT PORT_NATIVE_MEMORY_COPY"
                   " AND NOT PORT_NATIVE_FRAME_TIME AND NOT PORT_HAVOK_SPU_TASKS)")

REGISTRATION_MUTANTS = (
    ("cmake option default on", "cmake", (CMAKE_OPTION, CMAKE_OPTION.replace(" OFF)", " ON)"))),
    ("cmake bind step skips the option", "cmake",
     (CHAIN_BIND, CHAIN_BIND.replace(CMAKE_SKIP, ""))),
    ("cmake configure step skips the option", "cmake",
     (CHAIN_CONFIGURE, CHAIN_CONFIGURE.replace(CMAKE_SKIP, ""))),
    ("cmake without binding option", "cmake", (CMAKE_BINDING_OPTION, "")),
    ("cmake without source", "cmake", (CMAKE_SOURCE, "")),
    ("build without option", "build", (BUILD_OPTION, "b.add_argument('--spu-tasks',action='store_true'")),
    ("build binds any ELF", "build", (BUILD_REQUEST, "havok_spu_tasks = args.havok_spu_tasks")),
    ("build without define", "build", (BUILD_DEFINE, "")),
    ("build without identity flag", "build", (BUILD_FLAG, "")),
    ("build without binding record", "build", (BUILD_RECORD, "or args.capture_jobs or memory_copy or frame_time:")),
    ("binding of another function", "script", (CONTRACT, CONTRACT.replace(SYMBOL, "func_004F18E8"))),
    ("binding of another body", "script", (CONTRACT, CONTRACT.replace(BODY_SHA256, "0" * 64))),
    ("binding with another original", "script", (CONTRACT, CONTRACT.replace(ORIGINAL, "game_original_havok_world"))),
    ("binding with another entry", "script", (CONTRACT, CONTRACT.replace(NATIVE, "motorstorm_havok_tasks"))),
    ("binding not known", "script", (KNOWN, "FRAME_TIME, MENU_VIDEO,")),
    ("binding without option", "script", (SCRIPT_OPTION, "")),
    ("binding never selected", "script", (SCRIPT_SELECT, "")),
    ("hook without original", "hook", (HOOK_ORIGINAL, "")),
    ("hook with another entry", "hook", (HOOK_ENTRY, "void motorstorm_havok_tasks(ppu_context* context) {")),
)

# 3. The hook with the fixture.
HEADER = ("#pragma once\n#include <cstdint>\n"
          "struct ppu_context { std::uint64_t gpr[32]{}, lr{}; };\n"
          "std::uint32_t vm_read32(std::uint64_t address);\n"
          "void vm_write32(std::uint64_t address, std::uint32_t value);\n")
FIXTURE = r'''#include "ppu_recomp.h"
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <exception>
#include <string>

void motorstorm_havok_spu_tasks(ppu_context*);

namespace {
constexpr std::uint64_t count_address = 0x10066034;  // HavokSystem::NUM_SPU_THREADS
std::uint32_t count = 4;                             // value of the game
std::uint32_t zeros;                                 // array entries the constructor zeroes
int calls;
std::uint64_t seen;                                  // r3 at the call
}

// Stand-in for the lifted HavokSystem::HavokSystem 0x4F18A0. The guest reads
// the count through the TOC and zeroes count entries of two arrays (8 bytes per task).
// r3 is volatile. The stand-in clears it, as a real callee can.
void game_original_havok_system(ppu_context* context) {
    ++calls;
    seen = context->gpr[3];
    const std::uint32_t tasks = vm_read32(count_address);
    if (tasks > 6) std::abort();
    zeros = 2 * tasks;
    context->gpr[3] = 0;
}

std::uint32_t vm_read32(std::uint64_t address) {
    if (address != count_address) {
        std::fprintf(stderr, "FIXTURE bad read %llx\n", static_cast<unsigned long long>(address));
        std::abort();
    }
    return count;
}

void vm_write32(std::uint64_t address, std::uint32_t value) {
    if (address != count_address) {
        std::fprintf(stderr, "FIXTURE bad write %llx\n", static_cast<unsigned long long>(address));
        std::abort();
    }
    count = value;
}

int main() {
    ppu_context context{};
    context.gpr[3] = 0x1234;                          // this
    try {
        motorstorm_havok_spu_tasks(&context);
    } catch (const std::exception& error) {
        std::printf("calls=%d message=%s\n", calls, error.what());
        return 0;
    }
    std::printf("calls=%d this=%d zeros=%u\n", calls, seen == 0x1234, zeros);
    return 0;
}
'''
LINE = "[HAVOK_SPU_TASKS] game=%d set=%d count=%d\n"


def called(tasks):
    return f"calls=1 this=1 zeros={2 * tasks}\n"


REJECTED = f"calls=0 message={MESSAGE}\n"
CASES = {
    # name: (MS_HAVOK_SPU_TASKS or None, stdout, stderr)
    "game": (None, called(4), LINE % (4, 0, 4)),
    "game with text 0": ("0", called(4), LINE % (4, 0, 4)),
    "one": ("1", called(1), LINE % (4, 1, 1)),
    "four": ("4", called(4), LINE % (4, 4, 4)),
    "six": ("6", called(6), LINE % (4, 6, 6)),
}
for value in ("7", "-1", "abc", "", "4x", "0x4", "1.0"):
    CASES[f"reject {value or 'empty'}"] = (value, REJECTED, "")

HOOK_MUTANTS = {
    "count not applied": [("    if (set != 0) vm_write32(count_address, set);", "    (void)set;")],
    "zero overrides the game": [("    if (set != 0) vm_write32(count_address, set);",
                                "    vm_write32(count_address, set);")],
    "write after the call": [("    if (set != 0) vm_write32(count_address, set);",
                              "    game_original_havok_system(context);"),
                             ("    game_original_havok_system(context);\n"
                              "    // The lifted function ends",
                              "    if (set != 0) vm_write32(count_address, set);\n"
                              "    // The lifted function ends")],
    "address low": [("count_address = 0x10066034", "count_address = 0x10066030")],
    "limit sixty": [("count > static_cast<long>(task_limit)",
                    "count > static_cast<long>(task_limit + 54)")],
    "limit five": [("count > static_cast<long>(task_limit)",
                   "count > static_cast<long>(task_limit - 1)")],
    "zero text rejected": [('if (!text || std::strcmp(text, "0") == 0) return 0u;',
                           "if (!text) return 0u;")],
    "trailing text accepted": [("if (*end != '\\0' || count < 1", "if (count < 1")],
    "negative accepted": [("|| count < 1 ||", "||")],
    "original not called": [("    game_original_havok_system(context);", "    (void)context;")],
    "game not read": [("const std::uint32_t game = vm_read32(count_address);",
                       "const std::uint32_t game = 0u;")],
    "count not read": [("const std::uint32_t count = vm_read32(count_address);",
                        "const std::uint32_t count = game;")],
    "line repeats the game count": [('"[HAVOK_SPU_TASKS] game=%u set=%u count=%u\\n", game, set, count',
                                     '"[HAVOK_SPU_TASKS] game=%u set=%u count=%u\\n", game, set,'
                                     ' game + 0 * count')],
    "line on stdout": [('std::fprintf(stderr, "[HAVOK_SPU_TASKS]',
                        'std::fprintf(stdout, "[HAVOK_SPU_TASKS]')],
    "other variable": [(f'std::getenv("{VARIABLE}")', 'std::getenv("MS_HAVOK_SPU_TASK")')],
    "other message": [(f'"{MESSAGE}"', f'"{VARIABLE} must be 0..6"')],
}


def failing_cases(exe, environment):
    """Return the names of the cases that fail."""
    failed = []
    for name, (value, out, err) in CASES.items():
        child = dict(environment)
        child.pop(VARIABLE, None)
        if value is not None:
            child[VARIABLE] = value
        run = subprocess.run([str(exe)], env=child, capture_output=True, text=True, timeout=30)
        if (run.returncode, run.stdout, run.stderr) != (0, out, err):
            failed.append(name)
    return failed


# 4. Lifted trees.
def audit_body(tree):
    """One unit of the tree defines the function. Its body has the reference identity.
    The binding renames it and appends the entry."""
    units = []
    pattern = re.compile(rb"\bvoid\s+" + SYMBOL.encode() + rb"\s*\(\s*ppu_context\s*\*\s*ctx\s*\)\s*\{")
    for path in sorted(tree.glob("*.c*")):
        source = path.read_bytes()
        if not pattern.search(source):
            continue
        transformed = binding.transform(source, binding.HAVOK_SPU_TASKS)
        assert transformed.count(f"void {ORIGINAL}(ppu_context* ctx) {{".encode()) == 1, path
        assert transformed.count(
            f"void {SYMBOL}(ppu_context* ctx) {{ {NATIVE}(ctx); }}".encode()) == 1, path
        units.append(path.name)
    assert len(units) == 1, f"{tree}: {len(units)} units define {SYMBOL}"
    return units[0]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--generated", type=Path,
                        help="lifted tree, the directory that holds ppu_recomp.h")
    argument = parser.parse_args().generated
    out = ROOT / "build/self-tests/havok-spu-tasks"
    out.mkdir(parents=True, exist_ok=True)

    launcher = LAUNCHER.read_text(encoding="utf-8")
    audit_launcher(launcher)
    launcher_mutants = shared.rejects({"launcher": launcher}, lambda t: audit_launcher(t["launcher"]),
                                       [(name, "launcher", pair) for name, pair in LAUNCHER_MUTANTS.items()])

    texts = {"cmake": CMAKE.read_text(encoding="utf-8"), "build": BUILD.read_text(encoding="utf-8"),
             "script": SCRIPT.read_text(encoding="utf-8"), "hook": HOOK.read_text(encoding="utf-8")}
    audit_registration(texts["cmake"], texts["build"], texts["script"], texts["hook"])
    registration_mutants = shared.rejects(
        texts, lambda t: audit_registration(t["cmake"], t["build"], t["script"], t["hook"]),
        REGISTRATION_MUTANTS)

    environment, compiler, msvc = shared.toolchain()
    environment.pop(VARIABLE, None)
    (out / "ppu_recomp.h").write_text(HEADER, encoding="utf-8")
    fixture = out / "fixture.cpp"
    fixture.write_text(FIXTURE, encoding="utf-8")
    exe = out / ("fixture.exe" if os.name == "nt" else "fixture")
    command = shared.compile_command(compiler, msvc, out, exe, [out], [HOOK, fixture], False)
    build = subprocess.run(command, env=environment, capture_output=True, text=True)
    (out / "build.log").write_text(build.stdout + build.stderr, encoding="utf-8")
    assert build.returncode == 0, build.stdout + build.stderr
    assert failing_cases(exe, environment) == [], "hook fails a case"

    hook_mutants = []
    for name, replacements in HOOK_MUTANTS.items():
        mutant = out / "mutant.cpp"
        mutant.write_text(shared.changed(texts["hook"], replacements), encoding="utf-8")
        built = subprocess.run(shared.compile_command(compiler, msvc, out, exe, [out], [mutant, fixture], False),
                               env=environment, capture_output=True, text=True)
        assert built.returncode == 0, f"{name}: {built.stdout + built.stderr}"
        assert failing_cases(exe, environment), f"mutant survived: {name}"
        hook_mutants.append(name)

    trees = shared.lifted_trees(argument)
    units = [audit_body(tree) for tree in trees]
    for tree in trees:
        checked = subprocess.run(
            shared.compile_command(compiler, msvc, out, exe, [tree, VENDOR], [HOOK], True),
            env=environment, capture_output=True, text=True)
        assert checked.returncode == 0, f"{tree}: {checked.stdout + checked.stderr}"

    (out / "result.json").write_text(json.dumps(dict(
        commands=[command], cases=CASES, launcher_mutants=launcher_mutants,
        registration_mutants=registration_mutants, hook_mutants=hook_mutants,
        lifted_units=[str(tree / unit) for tree, unit in zip(trees, units)]), indent=2),
        encoding="utf-8")
    lifted = (f"lifted body and real-header syntax pass in {len(trees)} tree(s)"
              if trees else "no lifted tree: body identity and real-header syntax pass not run")
    print(f"PASS Havok SPU task count switch: {len(CASES)} cases, {len(LAUNCHER_MUTANTS)} launcher "
          f"mutants, {len(REGISTRATION_MUTANTS)} registration mutants, {len(HOOK_MUTANTS)} hook "
          f"mutants; {lifted}")


if __name__ == "__main__":
    main()
