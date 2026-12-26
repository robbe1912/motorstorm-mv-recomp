"""Check MS_CHARACTER_PER_TICK (candidate I of issue 333, the rider arm pulses)
and MS_CHARACTER_SYNC_PER_TICK (candidate I3, the sync before each per-tick
character update).

1. src/motorstorm/character_tick.h with scripts/fixtures/character_tick_fixture.cpp
   and a stand-in of ppu_recomp.h. The modes are off, off with 0, on, on with
   the sync, the sync without the switch and the rejected values. The mutants
   of the header must fail a mode.
2. The text audits: the hooks of the call of the game and of the sync of the
   game in src/motorstorm/pose_interpolation.cpp, the launcher lines of
   scripts/run.py and the call sites of src/motorstorm/vehicle_step_log.cpp.
   The mutants of each must fail its audit. The call site audit checks the
   model of the call sites while they are pending (the include is not in the
   file), and the file from the include on.
3. With --generated, the header compiles alone against the lifted tree, and
   the three lifted bodies of the sync hold no reservation and no job.

Run: python scripts/check_character_tick.py [--generated DIR]
"""
import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
VENDOR = ROOT / "vendor/ps3recomp/include"
MODULE = ROOT / "src/motorstorm/character_tick.h"
POSE = ROOT / "src/motorstorm/pose_interpolation.cpp"
STEP = ROOT / "src/motorstorm/vehicle_step_log.cpp"
LAUNCHER = ROOT / "scripts/run.py"
FIXTURE = ROOT / "scripts/fixtures/character_tick_fixture.cpp"

VARIABLE = "MS_CHARACTER_PER_TICK"
VALUE_MESSAGE = "MS_CHARACTER_PER_TICK must be 0 or 1"
SYNC_VARIABLE = "MS_CHARACTER_SYNC_PER_TICK"
SYNC_VALUE_MESSAGE = "MS_CHARACTER_SYNC_PER_TICK must be 0 or 1"
NEEDS_MESSAGE = "MS_CHARACTER_PER_TICK needs MS_FRAME_TICKS=1 and MS_PHYSICS_HZ=30"
CLOCK = {"MS_PHYSICS_HZ": "30", "MS_FRAME_TICKS": "1"}
# The value of the environment and the stdout of the fixture.
MODES = {
    "off": ({}, "mode=off sync=off\nPASS\n"),
    "off with 0": ({VARIABLE: "0"}, "mode=off sync=off\nPASS\n"),
    "on": ({VARIABLE: "1"}, "mode=on sync=off\nPASS\n"),
    "on with the sync": ({VARIABLE: "1", SYNC_VARIABLE: "1"}, "mode=on sync=on\nPASS\n"),
    "on with sync 0": ({VARIABLE: "1", SYNC_VARIABLE: "0"}, "mode=on sync=off\nPASS\n"),
    "sync without the switch": ({SYNC_VARIABLE: "1"}, "mode=off sync=off\nPASS\n"),
    "reject sync value 2": ({SYNC_VARIABLE: "2"}, f"X message={SYNC_VALUE_MESSAGE}\n"),
    "reject sync empty value": ({SYNC_VARIABLE: ""}, f"X message={SYNC_VALUE_MESSAGE}\n"),
    "reject value 2": ({VARIABLE: "2"}, f"X message={VALUE_MESSAGE}\n"),
    "reject empty value": ({VARIABLE: ""}, f"X message={VALUE_MESSAGE}\n"),
    "reject frame ticks 0": ({VARIABLE: "1", "MS_FRAME_TICKS": "0"}, f"X message={NEEDS_MESSAGE}\n"),
    "reject physics rate 0": ({VARIABLE: "1", "MS_PHYSICS_HZ": "0"}, f"X message={NEEDS_MESSAGE}\n"),
}
# The stand-in of the generated header: the context and the guest read of the module.
HEADER = ("#pragma once\n#include <cstdint>\n"
          "struct ppu_context { std::uint64_t gpr[32]{}, lr{}; double fpr[32]{}; };\n"
          "std::uint32_t vm_read32(std::uint32_t address);\n")

# 1. The header. Each mutant replaces `count` copies of a text.
MODULE_MUTANTS = [
    ("switch on without a value",
     [('const bool on = mode && std::strcmp(mode, "0") != 0;',
       'const bool on = !mode || std::strcmp(mode, "0") != 0;', 1)]),
    ("value 2 accepted",
     [('if (mode && std::strcmp(mode, "0") && std::strcmp(mode, "1"))', "if (false)", 1)]),
    ("switch without the clock",
     [("if (on && !physics_clock::wholeTickFrames())", "if (false)", 1)]),
    ("tick before the first capture", [("    if (!s.captured) return;\n", "", 1)]),
    ("tick keeps the frame time", [("    context->fpr[1] = seconds;\n", "", 1)]),
    ("tick keeps the stack of the call", [("    context->gpr[1] = r1;\n", "    (void)r1;\n", 1)]),
    ("tick keeps r2 of the call", [("    context->gpr[2] = r2;\n", "    (void)r2;\n", 1)]),
    ("tick keeps r3 of the call", [("    context->gpr[3] = r3;\n", "    (void)r3;\n", 1)]),
    ("tick keeps lr of the call", [("    context->lr = lr;\n", "    (void)lr;\n", 1)]),
    ("tick keeps f1 of the call", [("    context->fpr[1] = f1;\n", "    (void)f1;\n", 1)]),
    ("tick runs twice", [("    s.body(context);\n", "    s.body(context);\n    s.body(context);\n", 1)]),
    ("tick counts a tick without a call",
     [("        ++s.stale;\n", "        ++s.stale;\n        ++s.updates;\n", 1)]),
    ("tick calls with a zero dt", [("if (!(seconds > 0.0f))", "if (false)", 1)]),
    ("tick keeps a stale capture",
     [("if (vm_read32(vm_read32(s.toc + system_cell)) != s.self)", "if (false)", 1)]),
    ("natural call captures no body", [("    s.body = body;\n", "    (void)body;\n", 1)]),
    ("capture keeps the old character system",
     [("    s.self = static_cast<std::uint32_t>(context->gpr[3]);\n", "", 1)]),
    ("natural call skipped without a tick", [("    if (!s.updates) {\n", "    if (false) {\n", 1)]),
    ("viewer call skipped",
     [("if (static_cast<std::uint32_t>(context->lr) != race_site) return false;",
       "if (false) return false;", 1)]),
    ("entry keeps the count of the frame before",
     [("    s.updates = 0;\n    ++s.frames;\n", "    ++s.frames;\n", 1)]),
    ("line prints ticks as calls",
     [("s.frames, s.ticks, s.calls, s.skipped, s.natural, s.stale, s.zero,",
       "s.frames, s.ticks, s.ticks, s.skipped, s.natural, s.stale, s.zero,", 1)]),
    ("line prints calls as syncs", [("s.syncs, s.sync_stale}", "s.calls, s.sync_stale}", 1)]),
    ("line prints zero ticks as sync stale", [("s.syncs, s.sync_stale}", "s.syncs, s.zero}", 1)]),
    # The sync per tick.
    ("sync after the character update",
     [("    if (sync_on()) sync(context);\n", "", 1),
      ("    ++s.updates;\n", "    ++s.updates;\n    if (sync_on()) sync(context);\n", 1)]),
    ("sync before the checks of the tick",
     [("    if (sync_on()) sync(context);\n", "", 1),
      ("    ++s.ticks;\n", "    ++s.ticks;\n    if (sync_on()) sync(context);\n", 1)]),
    ("sync without a capture", [("    if (!s.sync.captured) return;\n", "", 1)]),
    ("sync with the switch off", [("    if (sync_on()) sync(context);\n", "    sync(context);\n", 1)]),
    ("sync keeps the stack of the call", [("    context->gpr[1] = stack;\n", "    (void)stack;\n", 1)]),
    ("sync keeps r2 of the call", [("    context->gpr[2] = toc;\n", "    (void)toc;\n", 1)]),
    ("sync keeps r3 of the call", [("    context->gpr[3] = self;\n", "    (void)self;\n", 1)]),
    ("sync keeps lr of the call", [("    context->lr = link;\n", "    (void)link;\n", 1)]),
    ("sync keeps f1 of the call", [("    context->fpr[1] = dt;\n", "    (void)dt;\n", 1)]),
    ("sync runs twice", [("    s.sync.body(context);\n", "    s.sync.body(context);\n    s.sync.body(context);\n", 1)]),
    ("sync calls the TOC as the instance", [("    context->gpr[3] = s.sync.self;\n", "    context->gpr[3] = s.sync.toc;\n", 1)]),
    ("sync counts a tick without a sync", [("        ++s.sync_stale;\n", "        ++s.sync_stale;\n        ++s.syncs;\n", 1)]),
    ("sync drops a stale capture",
     [("        ++s.sync_stale;\n", "        ++s.sync_stale;\n        s.sync.captured = false;\n", 1)]),
    ("sync has no age limit",
     [("if (!s.sync.body || s.frames - s.sync.frame > sync_age) {", "if (!s.sync.body || s.frames - s.sync.frame > sync_age + 1) {", 1)]),
    # The guard of commit e377aa96: it read the word after the cell of the
    # ModuleManager, so every tick of a ride was stale.
    ("sync tests the address of the game",
     [("if (!s.sync.body || s.frames - s.sync.frame > sync_age) {",
       "if (!s.sync.body || vm_read32(vm_read32(s.sync.toc + module_cell) + 4) != s.sync.self\n"
       "        || s.frames - s.sync.frame > sync_age) {", 1)]),
    ("capture keeps the old frame", [("    s.sync.frame = s.frames;\n", "", 1)]),
    ("capture keeps no body", [("    s.sync.body = body;\n", "    s.sync.body = nullptr;\n    (void)body;\n", 1)]),
    ("capture reads the cell as the reference",
     [("        if (manager) reference = vm_read32(manager + 4);\n", "        if (manager) reference = vm_read32(cell + 4);\n", 1)]),
    ("capture reads the instance as the reference",
     [("    s.sync.reference = reference;\n",
       "    (void)reference;\n    s.sync.reference = static_cast<std::uint32_t>(context->gpr[3]);\n", 1)]),
    ("line prints r3 as the reference",
     [("static_cast<unsigned>(s.sync.toc), static_cast<unsigned>(s.sync.reference),",
       "static_cast<unsigned>(s.sync.toc), static_cast<unsigned>(s.sync.self),", 1)]),
    ("sync without the character switch",
     [("    static const bool value = sync_wanted() && on();\n", "    static const bool value = sync_wanted();\n", 1)]),
    ("sync switch on without a value",
     [('        return asked && std::strcmp(asked, "0") != 0;', '        return !asked || std::strcmp(asked, "0") != 0;', 1)]),
    ("sync value 2 accepted",
     [('if (asked && std::strcmp(asked, "0") && std::strcmp(asked, "1"))', "if (false)", 1)]),
    ("sync ignored line per frame",
     [("        if (sync_wanted() && !s.sync_ignored) {\n", "        if (sync_wanted()) {\n", 1)]),
    ("sync ignored line without the switch",
     [("        if (sync_wanted() && !s.sync_ignored) {\n", "        if (!s.sync_ignored) {\n", 1)]),
    ("capture keeps the old instance",
     [("    s.sync.self = static_cast<std::uint32_t>(context->gpr[3]);\n", "", 1)]),
    ("capture keeps the old TOC", [("    s.sync.toc = static_cast<std::uint32_t>(context->gpr[2]);\n", "", 1)]),
    ("capture keeps the old body", [("    s.sync.body = body;\n", "    (void)body;\n", 1)]),
    ("off line per call",
     [('        if (s.announced) return;\n        std::fprintf(stderr, "[chartick] mode=off\\n");',
       '        std::fprintf(stderr, "[chartick] mode=off\\n");', 1)]),
]

# 2. The hook of the call of the game.
HOOK_INCLUDE = '#include "character_tick.h"\n'
HOOK_SKIP = ("    if (character_tick::skip(ctx, game_original_pose_character_update)) {\n"
             "        if (presenting()) capture_trees(state());\n        return;\n    }\n")
HOOK = ("// CharacterSystem::Update 0x005BB7A4.\n"
        "void motorstorm_pose_character_update(ppu_context* ctx) {\n"
        "    // MS_CHARACTER_PER_TICK=1: the tick loop of the frame ran the character update.\n"
        + HOOK_SKIP +
        "    const bool track = tracking();\n"
        "    if (track) character_started.fetch_add(1, std::memory_order_relaxed);\n")
HOOK_MUTANTS = [
    ("hook without the skip", [(HOOK_SKIP, "", 1)]),
    ("hook skips after the window",
     [(HOOK_SKIP + "    const bool track = tracking();\n", "    const bool track = tracking();\n", 1),
      ("    run_window(ctx, character_bit, false, game_original_pose_character_update);\n",
       "    run_window(ctx, character_bit, false, game_original_pose_character_update);\n" + HOOK_SKIP, 1)]),
    ("hook skips with another body",
     [(HOOK_SKIP, HOOK_SKIP.replace("character_update", "camera_update"), 1)]),
    ("hook without the include", [(HOOK_INCLUDE, "", 1)]),
]

# The hook of the sync of the game and the function that the tick loop runs.
SYNC_CAPTURE = "    character_tick::capture_sync(ctx, pose_tick_sync);\n"
TICK_SYNC = ("// MotorStormRender::SyncWorldTransforms for the tick loop (character_tick.h,\n"
             "// MS_CHARACTER_SYNC_PER_TICK=1). The final restore of a pending evaluate window\n"
             "// comes first, as in the hook of the sync of the game: the lifted sync reads the\n"
             "// hierarchy nodes, and they hold the true pose after the restore. The module\n"
             "// counts no sync for this call: its syncs stay the syncs of the game.\n"
             "void pose_tick_sync(ppu_context* ctx) {\n"
             "    if (tracking()) {\n"
             "        State& s = state();\n"
             "        if (s.hierarchy_pending) final_restore(s, ctx);\n"
             "    }\n"
             "    game_original_pose_sync(ctx);\n"
             "}\n")
SYNC_HOOK = ("// MotorStormRender::SyncWorldTransforms 0x0026C4F8. Start and end of the pose\n"
             "// sync of the frame.\n"
             "void motorstorm_pose_sync(ppu_context* ctx) {\n"
             "    // MS_CHARACTER_SYNC_PER_TICK=1: the tick loop runs the sync before each\n"
             "    // character update of a tick, through pose_tick_sync.\n"
             + SYNC_CAPTURE +
             "    if (!tracking()) {\n")
SYNC_HOOK_MUTANTS = [
    ("sync hook without the capture", [(SYNC_CAPTURE, "", 1)]),
    ("sync hook captures after the tracking test",
     [(SYNC_CAPTURE + "    if (!tracking()) {\n", "    if (!tracking()) {\n", 1),
      ("    State& s = state();\n    if (s.hierarchy_pending) final_restore(s, ctx);\n"
       "    begin_sync(s, steady_us());\n",
       "    State& s = state();\n" + SYNC_CAPTURE +
       "    if (s.hierarchy_pending) final_restore(s, ctx);\n    begin_sync(s, steady_us());\n", 1)]),
    ("sync hook captures the lifted body",
     [(SYNC_CAPTURE, SYNC_CAPTURE.replace("pose_tick_sync", "game_original_pose_sync"), 1)]),
    ("tick sync without the restore",
     [("        if (s.hierarchy_pending) final_restore(s, ctx);\n    }\n    game_original_pose_sync(ctx);\n",
       "    }\n    game_original_pose_sync(ctx);\n", 1)]),
    ("tick sync without the tracking test",
     [("    if (tracking()) {\n        State& s = state();\n", "    {\n        State& s = state();\n", 1)]),
    ("tick sync without the lifted body",
     [("    }\n    game_original_pose_sync(ctx);\n}\n", "    }\n}\n", 1)]),
]

# The launcher.
FLAG = "    ap.add_argument('--character-per-tick',"
NEEDS = ("    if args.character_per_tick != '0' and (args.physics_hz != '30' or args.frame_ticks != '1'):\n"
         "        raise SystemExit('Character update per tick requires --physics-hz 30 with --frame-ticks 1; "
         "no process launched')\n")
CONFLICT = ("    if args.character_per_tick != '0' and (args.arm_ragdoll_dt_tick != '0' or args.arm_ragdoll_dt_plan != '0'\n"
            "                                           or args.arm_ragdoll_tick_drive != '0'):\n"
            "        raise SystemExit('Character update per tick does not run together with --arm-ragdoll-dt-tick 1, "
            "--arm-ragdoll-dt-plan 1 or --arm-ragdoll-tick-drive 1; no process launched')\n")
ENV = "    env['MS_CHARACTER_PER_TICK']=args.character_per_tick\n"
RECORD = "    record['environment']['MS_CHARACTER_PER_TICK'] = env['MS_CHARACTER_PER_TICK']\n"
SYNC_FLAG = "    ap.add_argument('--character-sync-per-tick',"
SYNC_NEEDS = ("    if args.character_sync_per_tick != '0' and args.character_per_tick != '1':\n"
              "        raise SystemExit('Character sync per tick requires --character-per-tick 1; no process launched')\n")
SYNC_ENV = "    env['MS_CHARACTER_SYNC_PER_TICK']=args.character_sync_per_tick\n"
SYNC_RECORD = "    record['environment']['MS_CHARACTER_SYNC_PER_TICK'] = env['MS_CHARACTER_SYNC_PER_TICK']\n"
LAUNCHER_MUTANTS = [
    ("launcher switch on by default",
     [(FLAG + "choices=('0','1'),default='0',", FLAG + "choices=('0','1'),default='1',", 1)]),
    ("launcher without the clock guard", [(NEEDS, "", 1)]),
    ("launcher without the conflict guard", [(CONFLICT, "", 1)]),
    ("launcher without the environment line", [(ENV, "", 1)]),
    ("launcher sets another switch",
     [(ENV, "    env['MS_CHARACTER_PER_TICK']=args.arm_ragdoll_dt_tick\n", 1)]),
    ("launcher without the record line", [(RECORD, "", 1)]),
    ("launcher sync on by default",
     [(SYNC_FLAG + "choices=('0','1'),default='0',", SYNC_FLAG + "choices=('0','1'),default='1',", 1)]),
    ("launcher without the sync guard", [(SYNC_NEEDS, "", 1)]),
    ("launcher sync guard on the clock",
     [(SYNC_NEEDS, SYNC_NEEDS.replace("args.character_per_tick != '1'", "args.physics_hz != '30'"), 1)]),
    ("launcher sync without the environment line", [(SYNC_ENV, "", 1)]),
    ("launcher sync sets another switch",
     [(SYNC_ENV, "    env['MS_CHARACTER_SYNC_PER_TICK']=args.character_per_tick\n", 1)]),
    ("launcher sync without the record line", [(SYNC_RECORD, "", 1)]),
]


def audit_launcher(text):
    """The launcher holds the two options, their guards, the environment lines and the records."""
    for name, wanted in (("option", FLAG), ("clock guard", NEEDS), ("conflict guard", CONFLICT),
                         ("environment line", ENV), ("record line", RECORD), ("sync option", SYNC_FLAG),
                         ("sync guard", SYNC_NEEDS), ("sync environment line", SYNC_ENV),
                         ("sync record line", SYNC_RECORD)):
        assert text.count(wanted) == 1, f"launcher: {name} is not there once"
    for option, variable in ((FLAG, VARIABLE), (SYNC_FLAG, SYNC_VARIABLE)):
        help_line = [line for line in text.splitlines(True) if line.startswith(option)]
        assert "choices=('0','1'),default='0'," in help_line[0], "launcher: the option takes 0 or 1 and is off"
        assert variable in help_line[0] or "[chartick]" in help_line[0], "launcher: the help names the line"


def audit_hook(text):
    """The call of the game skips first, with the lifted body of CharacterSystem::Update."""
    assert text.count(HOOK_INCLUDE) == 1, "pose_interpolation.cpp: no include of character_tick.h"
    assert text.count(HOOK) == 1, "pose_interpolation.cpp: the hook of CharacterSystem::Update changed"


def audit_sync_hook(text):
    """The hook of the sync of the game captures pose_tick_sync: the final restore, then the lifted body."""
    assert text.count(TICK_SYNC) == 1, "pose_interpolation.cpp: pose_tick_sync changed"
    assert text.count(SYNC_HOOK) == 1, "pose_interpolation.cpp: the hook of the sync of the game changed"


# The lifted bodies that the sync runs: the sync and its two record hooks. The
# lifter emits ctx->reserve_addr and ppu_stwcx32 for a reservation instruction.
SYNC_BODIES = ("game_original_pose_sync", "game_original_pose_rider_sync", "game_original_pose_vehicle_sync")


def audit_lifted_sync(tree):
    """Each lifted body of the sync is there once and holds no reservation and no job."""
    found = dict.fromkeys(SYNC_BODIES, 0)
    for unit in sorted(tree.glob("ppu_recomp.cpp_*.cpp")):
        text = unit.read_text(encoding="utf-8", errors="replace")
        for name in SYNC_BODIES:
            for match in re.finditer(r"^void\s+" + name + r"\s*\(\s*ppu_context\s*\*\s*ctx\s*\)\s*\{\n(.*?)^\}",
                                     text, re.S | re.M):
                found[name] += 1
                body = match.group(1).replace("\r", "")
                for word in ("reserve_addr", "ppu_stwcx32", "ppu_stdcx64", "AddJob"):
                    assert word not in body, f"{unit.name}: {name} holds {word}"
    assert all(count == 1 for count in found.values()), f"lifted bodies of the sync: {found}"


# The call sites of vehicle_step_log.cpp.
STEP_INCLUDE = '#include "character_tick.h"\n'
STEP_ENTRY = "    character_tick::frame();\n"
STEP_TICK = "        character_tick::tick(context, seconds);\n"
INCLUDE_ANCHOR = '#include "physics_clock.h"\n'
ENTRY_ANCHOR = "    if (physics_clock::enabled())\n        advanceWorld(context, trace);\n"
TICK_ANCHOR = "        game_original_havok_update(context, seconds);\n"


def with_call_sites(text):
    """The text of vehicle_step_log.cpp with the lines of the patch."""
    assert text.count(INCLUDE_ANCHOR) == 1, "vehicle_step_log.cpp: the include anchor moved"
    text = text.replace(INCLUDE_ANCHOR, INCLUDE_ANCHOR + STEP_INCLUDE)
    assert text.count(ENTRY_ANCHOR) == 1, "vehicle_step_log.cpp: the entry anchor moved"
    text = text.replace(ENTRY_ANCHOR, STEP_ENTRY + ENTRY_ANCHOR)
    assert text.count(TICK_ANCHOR) == 2, "vehicle_step_log.cpp: the two tick anchors moved"
    return text.replace(TICK_ANCHOR, TICK_ANCHOR + STEP_TICK)


def audit_call_sites(text):
    """The include, the entry and the two tick loops of vehicle_step_log.cpp.
    `pending` while the patch is not applied: then no line of it is in the file."""
    if STEP_INCLUDE not in text:
        assert STEP_ENTRY not in text and STEP_TICK not in text, \
            "vehicle_step_log.cpp: a call site without the include"
        return "pending"
    assert text.count(STEP_INCLUDE) == 1, "vehicle_step_log.cpp: the include is not there once"
    assert text.count(STEP_ENTRY + ENTRY_ANCHOR) == 1, \
        "vehicle_step_log.cpp: the entry line is not before the tick loops"
    assert text.count(TICK_ANCHOR + STEP_TICK) == 2, \
        "vehicle_step_log.cpp: the tick line is not after each Havok step"
    assert text.count(STEP_TICK) == 2 and text.count(STEP_ENTRY) == 1, \
        "vehicle_step_log.cpp: a call site line is there more than once"
    return "applied"


CALL_SITE_MUTANTS = [
    ("call site without the per-tick call", [(TICK_ANCHOR + STEP_TICK, TICK_ANCHOR, 2)]),
    ("call site in one loop", [(TICK_ANCHOR + STEP_TICK, TICK_ANCHOR, 1)]),
    ("call site without the entry", [(STEP_ENTRY, "", 1)]),
    ("call site after the tick readers",
     [(TICK_ANCHOR + STEP_TICK + "        ++trajectoryTick;\n",
       TICK_ANCHOR + "        ++trajectoryTick;\n" + STEP_TICK, 2)]),
    ("call site after the tick loops", [(STEP_ENTRY + ENTRY_ANCHOR, ENTRY_ANCHOR + STEP_ENTRY, 1)]),
]


def audit_pose_header(text):
    """The stand-in of the pose check has fpr: the module of the character tick reads and writes f1."""
    assert "double fpr[32]{}; };" in text, "check_pose_interpolation.py: the stand-in context has no fpr"


def changed(text, replacements):
    """The text with each (old, new, count) replacement."""
    for old, new, count in replacements:
        assert text.count(old) == count, f"mutant text is not there {count} times: {old[:60]!r}"
        text = text.replace(old, new)
    return text


def rejected(action):
    """None when the action passes, else why it failed."""
    try:
        action()
    except AssertionError as error:
        return str(error) or "assertion"
    except subprocess.TimeoutExpired:
        return "the fixture did not return"
    return None


def rejects(text, audit, mutants):
    """The names of the mutants that fail the audit. A surviving mutant stops the check."""
    names = []
    for name, replacements in mutants:
        why = rejected(lambda: audit(changed(text, replacements)))
        assert why, f"mutant accepted: {name}"
        names.append(name)
    return names


def toolchain():
    """The build environment, the C++ compiler, and whether it is clang-cl."""
    environment = dict(os.environ)
    msvc = os.name == "nt"
    if msvc:
        import project
        environment.update(project.build_environment())
        compiler = environment.get("MV_CLANG") or environment.get("CXX") or "clang-cl"
        return environment, compiler, True
    return environment, environment.get("CXX", "c++"), False


def compile_command(compiler, msvc, work, exe, include, sources, syntax_only):
    """The compile line of the fixture, or the syntax check of the sources."""
    if msvc:
        command = [compiler, "/nologo", "/std:c++17", "/EHsc", "/W4", "/WX", "/D_CRT_SECURE_NO_WARNINGS"]
        command += [f"/I{path}" for path in include]
        command += ["/Zs"] if syntax_only else [f"/Fo{work}{os.sep}", f"/Fe:{exe}"]
    else:
        command = [compiler, "-std=c++17", "-Wall", "-Wextra", "-Werror"]
        command += [f"-I{path}" for path in include]
        command += ["-fsyntax-only"] if syntax_only else ["-o", str(exe)]
    return command + [str(source) for source in sources]


def run_mode(exe, environment, mode):
    """The problem of one mode, or None."""
    values, expected = MODES[mode]
    child = {key: value for key, value in environment.items()
             if key not in (VARIABLE, SYNC_VARIABLE, "MS_FRAME_TICKS", "MS_PHYSICS_HZ")}
    child.update(CLOCK)
    child.update(values)
    try:
        run = subprocess.run([str(exe), str(exe.with_suffix(".stderr"))], env=child, capture_output=True,
                             text=True, timeout=60)
    except subprocess.TimeoutExpired:
        return "the fixture did not return"
    if run.returncode != 0:
        return f"exit {run.returncode}: {(run.stdout + run.stderr)[-300:]}"
    if run.stdout != expected:
        return f"stdout {run.stdout[-400:]!r} stderr {run.stderr[-200:]!r}"
    return None


def failing_modes(exe, environment):
    """The names of the modes that fail."""
    return {mode: problem for mode in MODES if (problem := run_mode(exe, environment, mode))}


def lifted_trees(argument):
    if argument:
        return [argument.resolve()]
    return sorted(path.parent.resolve() for path in (ROOT / "build/generated").glob("*/ppu/ppu_recomp.h"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--generated", type=Path, help="lifted tree, the directory that holds ppu_recomp.h")
    argument = parser.parse_args().generated
    out = ROOT / "build/self-tests/character-tick"
    out.mkdir(parents=True, exist_ok=True)

    environment, compiler, msvc = toolchain()
    (out / "ppu_recomp.h").write_text(HEADER, encoding="utf-8")
    exe = out / ("fixture.exe" if os.name == "nt" else "fixture")
    include = [out, ROOT / "src/motorstorm"]

    def build(sources, log, paths, syntax_only=False):
        command = compile_command(compiler, msvc, out, exe, paths, sources, syntax_only)
        built = subprocess.run(command, env=environment, capture_output=True, text=True, timeout=300)
        (out / log).write_text(command[0] + "\n" + built.stdout + built.stderr, encoding="utf-8")
        assert built.returncode == 0, f"{log}: exit {built.returncode}: {built.stdout + built.stderr}"

    module = MODULE.read_text(encoding="utf-8")
    build([FIXTURE], "build.log", include)
    problems = failing_modes(exe, environment)
    assert not problems, problems
    scenarios = len(re.findall(r'\brun\("', FIXTURE.read_text(encoding="utf-8")))

    module_mutants = []
    for name, replacements in MODULE_MUTANTS:
        mutant = out / "mutant"
        mutant.mkdir(exist_ok=True)
        (mutant / MODULE.name).write_text(changed(module, replacements), encoding="utf-8")
        build([FIXTURE], "mutant.log", [mutant, *include])
        failed = failing_modes(exe, environment)
        assert failed, f"mutant accepted: {name}"
        module_mutants.append(name)

    pose = POSE.read_text(encoding="utf-8")
    hook_mutants = rejects(pose, audit_hook, HOOK_MUTANTS)
    sync_hook_mutants = rejects(pose, audit_sync_hook, SYNC_HOOK_MUTANTS)
    launcher_mutants = rejects(LAUNCHER.read_text(encoding="utf-8"), audit_launcher, LAUNCHER_MUTANTS)
    step_text = STEP.read_text(encoding="utf-8")
    call_sites = audit_call_sites(step_text)
    model = step_text if call_sites == "applied" else with_call_sites(step_text)
    assert audit_call_sites(model) == "applied"
    site_mutants = rejects(model, audit_call_sites, CALL_SITE_MUTANTS)
    audit_pose_header((ROOT / "scripts/check_pose_interpolation.py").read_text(encoding="utf-8"))

    trees = lifted_trees(argument)
    # Its own directory: the quoted include of ppu_recomp.h must not find the stand-in of `out`.
    alone = out / "alone" / "alone.cpp"
    alone.parent.mkdir(exist_ok=True)
    alone.write_text('#include "character_tick.h"\n', encoding="utf-8")
    for tree in trees:
        build([alone], "syntax.log", [tree, VENDOR, ROOT / "src/motorstorm"], True)
        audit_lifted_sync(tree)
    result = {"modes": list(MODES), "scenarios": scenarios, "module mutants": module_mutants,
              "hook mutants": hook_mutants, "sync hook mutants": sync_hook_mutants,
              "launcher mutants": launcher_mutants, "call site mutants": site_mutants, "call sites": call_sites,
              "lifted trees": [str(tree) for tree in trees]}
    (out / "result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(f"PASS character tick: {len(MODES)} modes, {scenarios} scenarios, {len(module_mutants)} module mutants, "
          f"{len(hook_mutants)} hook mutants, {len(sync_hook_mutants)} sync hook mutants, "
          f"{len(launcher_mutants)} launcher mutants, "
          f"{len(site_mutants)} call site mutants, call sites {call_sites}, {len(trees)} lifted trees")


if __name__ == "__main__":
    main()
