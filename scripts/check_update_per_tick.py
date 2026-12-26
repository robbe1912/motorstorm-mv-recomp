"""Check MS_UPDATE_PER_TICK (issue 333: the game update once per tick).

1. src/motorstorm/update_per_tick.h and update_per_tick.cpp with
   scripts/fixtures/update_per_tick_fixture.cpp (C++): the modes off, off with
   0, two ticks (two passes with the time of one tick each, the first pass
   with firstSeconds, the one-tick plan for the Havok entry, publication
   once), a plan without a tick, a paused game, a time rate of 0, no
   GlobalVars, the load of a level (the state Load of the game flow with a
   plan of two ticks: the plain body, as build cand30 needed), the race window
   (the countdown and the race loop; Load, the state after the race and a
   construct without a flow manager do not), the construct of each pass (the
   stand-in of the lifted update leaves the r3 of its last call, as the lifted
   body does: builds cand30 and cand32 called NULL at lr 0x004F0CD4 in the
   second pass of a frame), the [update] line of a frame of two ticks, the
   line of the plain body with the state of the last call, the line off, and
   the rejected values and combinations. A bad mode prints one `X message=`
   line.
2. The mutants of the header and of the module: each text mutant must fail the
   audit, and the built mutant must fail a mode or fail to build. A surviving
   mutant stops the check.
3. The call sites in the host files: vehicle_step_log.cpp (the Havok entry of
   a pass, the frame bookkeeping, the chase camera), pose_interpolation.cpp
   (the counters), frame_time.cpp (the timer of the game flow, one tick per
   pass), physics_clock.h, native_world.cmake, scripts/native_game_binding.py
   (the row of 0x004EBD10 and its wrapper), scripts/run.py (the launcher) and
   .github/workflows/source-audit.yml (the step in both jobs). The mutants of
   the call sites must fail the audit.
4. The words of the time of T1 and the state word of the game flow of the
   module equal the words of frame_time.cpp.
5. With --generated: the header and the module compile with the real
   ppu_recomp.h, the three host files pass the syntax check, and the sha256 of
   the lifted body func_004EBD10 equals the sha256 of the binding row.

Run: python scripts/check_update_per_tick.py [--generated DIR]
"""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src/motorstorm"
VENDOR = ROOT / "vendor/ps3recomp/include"
HEADER = SRC / "update_per_tick.h"
MODULE = SRC / "update_per_tick.cpp"
CLOCK = SRC / "physics_clock.h"
STEP = SRC / "vehicle_step_log.cpp"
POSE = SRC / "pose_interpolation.cpp"
FRAME = SRC / "frame_time.cpp"
CMAKE = SRC / "native_world.cmake"
BINDING = ROOT / "scripts/native_game_binding.py"
LAUNCHER = ROOT / "scripts/run.py"
WORKFLOW = ROOT / ".github/workflows/source-audit.yml"
FIXTURE = ROOT / "scripts/fixtures/update_per_tick_fixture.cpp"
BODY = "ff6e78763c641c9b930b49a9d151a324378547a380704d494f944735f685228c"

VARIABLE = "MS_UPDATE_PER_TICK"
LOG_VARIABLE = "MS_UPDATE_LOG"
CASE = "UPT_CASE"
ENVIRONMENT = {"MS_FRAME_TICKS": "1", "MS_PHYSICS_HZ": "30"}
STRIPPED = (VARIABLE, LOG_VARIABLE, CASE, "MS_FRAME_TICKS", "MS_PHYSICS_HZ",
            "MS_CHARACTER_PER_TICK", "MS_CHARACTER_SYNC_PER_TICK", "MS_ARM_RAGDOLL_DT_TICK",
            "MS_ARM_RAGDOLL_DT_PLAN", "MS_ARM_RAGDOLL_TICK_DRIVE", "MS_ARM_RAGDOLL_PER_TICK")
VALUE_MESSAGE = "MS_UPDATE_PER_TICK must be 0 or 1"
NEEDS_MESSAGE = "MS_UPDATE_PER_TICK needs MS_FRAME_TICKS=1 and MS_PHYSICS_HZ=30"
LOG_MESSAGE = "MS_UPDATE_LOG must be 0 or 1"
CONFLICT_MESSAGE = ("MS_UPDATE_PER_TICK does not run together with MS_CHARACTER_PER_TICK=1, "
                    "MS_CHARACTER_SYNC_PER_TICK=1, MS_ARM_RAGDOLL_DT_TICK=1, MS_ARM_RAGDOLL_DT_PLAN=1, "
                    "MS_ARM_RAGDOLL_TICK_DRIVE=1 or MS_ARM_RAGDOLL_PER_TICK=1")
# The lines of the loop: rate is in thousandths, pass is -1 after the loop, and
# the state of the game flow is the race (14). Three frames hold four passes
# in the first second; one frame holds two passes in the second. argfix counts
# the passes after the first of a frame: the wrapper sets their r3.
LINE_4 = ("[update] passes=4 ticks=4 havok=4 sync=4 char=4 cam=4 flow=4 publish=3 tid=7 "
          "loops=3 fallback=0 paused=0 rate=1000 prev_ticks=1 pass=-1 flow_state=14 argfix=1 presses=0\n")
LINE_2 = ("[update] passes=2 ticks=2 havok=2 sync=2 char=2 cam=2 flow=2 publish=1 tid=7 "
          "loops=1 fallback=0 paused=0 rate=1000 prev_ticks=2 pass=-1 flow_state=14 argfix=1 presses=0\n")
# The lines of the plain body in the state Load (12): three frames, then one
# frame of a paused game. The plain body runs once per frame: no argfix.
LINE_FALLBACK = ("[update] passes=3 ticks=0 havok=3 sync=3 char=3 cam=3 flow=3 publish=0 tid=7 "
                 "loops=0 fallback=3 paused=0 rate=1000 prev_ticks=2 pass=-1 flow_state=12 argfix=0 presses=0\n")
LINE_FALLBACK_PAUSED = ("[update] passes=1 ticks=0 havok=1 sync=1 char=1 cam=1 flow=1 publish=0 tid=7 "
                        "loops=0 fallback=1 paused=1 rate=1000 prev_ticks=3 pass=-1 flow_state=12 argfix=0 presses=0\n")
# The line of the construct of each pass: a frame of three ticks in the first
# second (two passes after the first), then a frame of two ticks (one).
LINE_ARGUMENT = ("[update] passes=5 ticks=5 havok=5 sync=5 char=5 cam=5 flow=5 publish=2 tid=7 "
                 "loops=2 fallback=0 paused=0 rate=1000 prev_ticks=2 pass=-1 flow_state=14 argfix=3 presses=0\n")
# The line of the button presses: four presses waited for a tick.
LINE_PRESS = ("[update] passes=22 ticks=13 havok=0 sync=0 char=0 cam=0 flow=0 publish=10 tid=7 "
              "loops=10 fallback=9 paused=0 rate=1000 prev_ticks=1 pass=-1 flow_state=14 argfix=3 presses=4\n")
ON = {VARIABLE: "1"}

MODES = {
    "off": ({CASE: "off"}, "PASS\n"),
    "off with 0": ({CASE: "off", VARIABLE: "0"}, "PASS\n"),
    "two ticks": ({CASE: "two", **ON}, "PASS\n"),
    "construct of a pass": ({CASE: "argument", **ON, LOG_VARIABLE: "1"}, LINE_ARGUMENT + "PASS\n"),
    "zero ticks": ({CASE: "zero", **ON, LOG_VARIABLE: "1"}, "PASS\n"),
    "paused": ({CASE: "paused", **ON}, "PASS\n"),
    "rate 0": ({CASE: "rate0", **ON}, "PASS\n"),
    "no globals": ({CASE: "noglobals", **ON}, "PASS\n"),
    "load": ({CASE: "load", **ON}, "PASS\n"),
    "race window": ({CASE: "window", **ON}, "PASS\n"),
    "press": ({CASE: "press", **ON, LOG_VARIABLE: "1"}, LINE_PRESS + "PASS\n"),
    "line": ({CASE: "line", **ON, LOG_VARIABLE: "1"}, LINE_4 + LINE_2 + "PASS\n"),
    "fallback line": ({CASE: "fallline", **ON, LOG_VARIABLE: "1"},
                      LINE_FALLBACK + LINE_FALLBACK_PAUSED + "PASS\n"),
    "line off": ({CASE: "line", **ON}, "PASS\n"),
    "bad value": ({CASE: "on", VARIABLE: "2"}, f"X message={VALUE_MESSAGE}\n"),
    "bad log value": ({CASE: "log", **ON, LOG_VARIABLE: "2"}, f"X message={LOG_MESSAGE}\n"),
    "measured step": ({CASE: "on", **ON, "MS_FRAME_TICKS": "0"}, f"X message={NEEDS_MESSAGE}\n"),
    "60 Hz": ({CASE: "on", **ON, "MS_PHYSICS_HZ": "60"}, "X message=MS_PHYSICS_HZ must be 0 or 30\n"),
}
for _switch in ("MS_CHARACTER_PER_TICK", "MS_CHARACTER_SYNC_PER_TICK", "MS_ARM_RAGDOLL_DT_TICK",
                "MS_ARM_RAGDOLL_DT_PLAN", "MS_ARM_RAGDOLL_TICK_DRIVE", "MS_ARM_RAGDOLL_PER_TICK"):
    MODES[f"with {_switch}"] = ({CASE: "on", **ON, _switch: "1"}, f"X message={CONFLICT_MESSAGE}\n")

# The stand-in of ppu_recomp.h: the context and the memory.
STAND_IN = ("#pragma once\n#include <cstdint>\n"
            "struct ppu_context { std::uint64_t gpr[32]{}, lr{}; double fpr[32]{}; };\n"
            "std::uint8_t vm_read8(std::uint32_t address);\nstd::uint32_t vm_read32(std::uint32_t address);\n"
            "std::uint64_t vm_read64(std::uint32_t address);\n"
            "void vm_write8(std::uint32_t address, std::uint8_t value);\n"
            "void vm_write32(std::uint32_t address, std::uint32_t value);\n"
            "void vm_write64(std::uint32_t address, std::uint64_t value);\n")

# The texts of the call sites.
STEP_INCLUDE = '#include "update_per_tick.h"\n'
STEP_PASS = ("    if (update_per_tick::pass_active()) {\n"
             "        // MS_UPDATE_PER_TICK: one tick of a pass of the update wrapper.\n"
             "        updatePass(context, construct, trace);\n"
             "        return;\n    }\n")
STEP_WHOLE = "    if (physics_clock::wholeTickFrames()) {\n"
STEP_UPDATE_PASS = ("void updatePass(ppu_context* context, std::uint64_t construct, bool trace) {\n"
                    "    const physics_clock::FramePlan tick = physics_clock::takePrevious();\n"
                    "    update_per_tick::count(update_per_tick::ticks);\n"
                    "    const float seconds = tick.firstSeconds;\n")
STEP_PASS_STEP = ("    game_original_havok_update(context, seconds);\n    ++trajectoryTick;\n"
                  "    if (physics_clock::fidelityLogOn()) fidelityTickLine(context);\n")
STEP_PASS_TRACE = ("    if (trace) printTrajectory(context, trajectoryFrame, static_cast<unsigned>(trajectoryTick), seconds);\n"
                   "}\n\nvoid advanceWorld(")
STEP_LATER = "    if (update_per_tick::later_pass()) return;\n"
STEP_CHASE = "    if (update_per_tick::pass_active()) return true;\n"
STEP_HAVOK = "    update_per_tick::count(update_per_tick::havok);\n"
STEP_OPEN = ("void update_per_tick::vehicle_step_update_open() {\n    trajectoryFrame += 1;\n"
             "    history.count = 0;\n}\n")
STEP_PUBLISH = ("void update_per_tick::vehicle_step_update_publish(unsigned ticks) {\n"
                "    // The present plan: the ticks that the passes of the frame ran.\n"
                "    presentPlan = {trajectoryFrame, ticks};\n}\n")
STEP_TICKS_OFF = "    const auto plan = physics_clock::takePrevious();\n    update_per_tick::count(update_per_tick::ticks, plan.ticks);\n"
POSE_SYNC = "    character_tick::capture_sync(ctx, pose_tick_sync);\n    update_per_tick::count(update_per_tick::sync);\n"
POSE_CHARACTER = ("    if (character_tick::skip(ctx, game_original_pose_character_update)) {\n"
                  "        if (presenting()) capture_trees(state());\n        return;\n    }\n"
                  "    update_per_tick::count(update_per_tick::character);\n")
POSE_CAMERA = ("void motorstorm_pose_camera_update(ppu_context* ctx) {\n"
               "    // MS_UPDATE_PER_TICK: the camera runs once per tick.\n"
               "    if (update_per_tick::between_ticks()) return;\n    update_per_tick::count(update_per_tick::camera);\n"
               "    if (!presenting()) {\n        run_window(ctx, camera_bit, false, game_original_pose_camera_update);\n")
POSE_INCLUDE = '#include "update_per_tick.h"\n'
FRAME_COUNT = "void motorstorm_countdown_time(ppu_context* context) {\n    update_per_tick::count(update_per_tick::flow);\n"
FRAME_ONE_TICK = ("    const auto frameUs =\n"
                  "        update_per_tick::pass_active() ? physics_clock::tickUs : physics_clock::clock().plan.frameUs;\n")
FRAME_PLAN_TIME = "    if (pattern) planTime(self);\n"
CLOCK_GIVE_BACK = "inline void give_back(const FramePlan& plan) { clock().previous = plan; }\n"
CLOCK_PASS_TICK = ("    plan.ticks = 1;\n"
                   "    plan.frameUs = static_cast<std::int64_t>(static_cast<double>(seconds) * 1e6 + 0.5);\n"
                   "    plan.firstSeconds = plan.tickSeconds = seconds;\n    clock().previous = plan;\n")
CMAKE_LINE = '        list(APPEND baseline_sources "${MOTORSTORM_NATIVE_SOURCE_DIR}/update_per_tick.cpp")\n'
BINDING_FIELD = "    update_tick: bool = False\n"
BINDING_ROW = "    'func_004EBD10', 'game_original_motorstorm_update', 'motorstorm_update_per_tick', update_tick=True)\n"
BINDING_SELECT = "VEHICLE_STEP_OBSERVERS += (UPDATE_PER_TICK,)\n"
BINDING_HASH = f"    '{BODY}',\n"
BINDING_ARGUMENT = "    argument = ', float dt' if contract.update_tick else ''\n"
BINDING_CALL = "    call = ', static_cast<float>(ctx->fpr[1])' if contract.update_tick else ''\n"
BINDING_BODY = "f'void {contract.native}({contract.context}* ctx{argument});\\n'"
BINDING_WRAPPER = "f'void {contract.symbol}({contract.context}* ctx) {{ {contract.native}(ctx{call}); }}\\n'"
LAUNCHER_FLAG = "    ap.add_argument('--update-per-tick',choices=('0','1'),default='0',"
LAUNCHER_NEEDS_IF = "    if args.update_per_tick != '0' and (args.physics_hz != '30' or args.frame_ticks != '1'):\n"
LAUNCHER_NEEDS = "        raise SystemExit('Update per tick requires --physics-hz 30 with --frame-ticks 1; no process launched')\n"
LAUNCHER_CONFLICT_IF = ("    if args.update_per_tick != '0' and (args.character_per_tick != '0' or args.character_sync_per_tick != '0'\n"
                        "                                        or args.arm_ragdoll_dt_tick != '0' or args.arm_ragdoll_dt_plan != '0'\n"
                        "                                        or args.arm_ragdoll_tick_drive != '0'):\n")
LAUNCHER_CONFLICT = ("        raise SystemExit('Update per tick does not run together with --character-per-tick 1, "
                     "--character-sync-per-tick 1, --arm-ragdoll-dt-tick 1, --arm-ragdoll-dt-plan 1 or "
                     "--arm-ragdoll-tick-drive 1; no process launched')\n")
LAUNCHER_ENV = "    env['MS_UPDATE_PER_TICK']=args.update_per_tick\n"
LAUNCHER_RECORD = "    record['environment']['MS_UPDATE_PER_TICK'] = env['MS_UPDATE_PER_TICK']\n"
WORKFLOW_STEP = ("      - name: Update per tick (MS_UPDATE_PER_TICK)\n"
                 "        run: python scripts/check_update_per_tick.py\n")
# The step of the load hold (scripts/check_load_hold.py) is between the step
# of the plan pad clock and this step.
LOAD_HOLD_STEP = ("      - name: Load hold ticks (MS_LOAD_HOLD_TICKS)\n"
                  "        run: python scripts/check_load_hold.py\n")

# The mutants of the header: the pass state and the counters. Each replaces
# texts (old, new, count).
HEADER_MUTANTS = [
    ("log on by default", [('        return mode && std::strcmp(mode, "0") != 0;\n', "        return true;\n", 1)]),
    ("bad log value accepted", [('        if (mode && std::strcmp(mode, "0") && std::strcmp(mode, "1"))\n'
                                '            throw std::runtime_error("MS_UPDATE_LOG must be 0 or 1");\n',
                                "        if (0)\n"
                                '            throw std::runtime_error("MS_UPDATE_LOG must be 0 or 1");\n', 1)]),
    ("later pass not known", [("inline bool later_pass() { return detail::pass > 0; }",
                               "inline bool later_pass() { return false; }", 1)]),
    ("pass not known", [("inline bool pass_active() { return detail::pass >= 0; }",
                         "inline bool pass_active() { return false; }", 1)]),
    ("frame between two ticks not known", [("inline bool between_ticks() { return detail::between; }",
                                            "inline bool between_ticks() { return false; }", 1)]),
    ("pass index kept", [("inline void end_pass() { detail::pass = -1; }", "inline void end_pass() {}", 1)]),
    ("entry not declared", [("void run(ppu_context* context, float dt);\n", "", 1)]),
    ("argfix field removed", [("    argfix,     // passes that did not start with the construct in r3\n", "", 1)]),
]

# The mutants of the module: the switch, the loop of the wrapper, the time
# words and the [update] line.
MODULE_MUTANTS = [
    ("first pass gets tickSeconds", [("tick ? plan.tickSeconds : plan.firstSeconds", "plan.tickSeconds", 1)]),
    ("passes not counted", [("        count(passes);\n        count(ticks);\n", "        count(ticks);\n", 1)]),
    ("ticks not counted", [("        count(passes);\n        count(ticks);\n", "        count(passes);\n", 1)]),
    ("one pass for the plan", [("tick < plan.ticks;", "tick < 1u;", 1)]),
    ("words of a pass not written", [("        frame_time_update_words(globals, seconds);\n", "", 1)]),
    ("words not restored", [("    frame_time_update_words_restore(globals);\n", "", 1)]),
    ("game dt in the pass", [("        context->fpr[1] = seconds;\n", "", 1)]),
    ("publication per pass", [
        ("        game_original_motorstorm_update(context);\n    }\n    end_pass();\n",
         "        game_original_motorstorm_update(context);\n        vehicle_step_update_publish(1);\n"
         "        count(publish);\n    }\n    end_pass();\n", 1),
        ("    vehicle_step_update_publish(plan.ticks);\n    count(publish);\n", "", 1)]),
    ("frame not opened", [("    vehicle_step_update_open();\n", "", 1)]),
    ("plan not given back", [("        physics_clock::give_back(plan);\n", "", 1)]),
    ("paused game loops", [("!globals || vm_read8(globals + 0x6Cu)) return false;", "!globals || 0) return false;", 1)]),
    ("plan without a tick loops", [("    return plan.ticks != 0 && runs(globals);\n", "    return runs(globals);\n", 1)]),
    ("every frame between two ticks", [("set_between(plan.ticks == 0 && in_race", "set_between(in_race", 1)]),
    ("between two ticks outside the race", [("plan.ticks == 0 && in_race(construct) && runs", "plan.ticks == 0 && runs", 1)]),
    ("between two ticks in a pause", [("in_race(construct) && runs(globals));", "in_race(construct));", 1)]),
    ("rate 0 loops", [("    return rate > 0.0f;\n", "    return true;\n", 1)]),
    ("publication not counted", [("    count(publish);\n    line();\n", "    line();\n", 1)]),
    ("no line", [("    vehicle_step_update_publish(plan.ticks);\n    count(publish);\n    line();\n",
                  "    vehicle_step_update_publish(plan.ticks);\n    count(publish);\n", 1)]),
    ("switch on by default", [('    const bool wanted = mode && std::strcmp(mode, "0") != 0;\n',
                               "    const bool wanted = true;\n", 1)]),
    ("bad value accepted", [('        if (mode && std::strcmp(mode, "0") && std::strcmp(mode, "1"))\n'
                            '            throw std::runtime_error("MS_UPDATE_PER_TICK must be 0 or 1");\n',
                            "        if (0)\n"
                            '            throw std::runtime_error("MS_UPDATE_PER_TICK must be 0 or 1");\n', 1)]),
    ("plan not needed", [("        if (!physics_clock::wholeTickFrames())\n", "        if (false)\n", 1)]),
    ("character per tick accepted", [('asks("MS_CHARACTER_PER_TICK")', "false", 1)]),
    ("character sync accepted", [('asks("MS_CHARACTER_SYNC_PER_TICK")', "false", 1)]),
    ("arm dt tick accepted", [('asks("MS_ARM_RAGDOLL_DT_TICK")', "false", 1)]),
    ("arm dt plan accepted", [('asks("MS_ARM_RAGDOLL_DT_PLAN")', "false", 1)]),
    ("arm tick drive accepted", [('asks("MS_ARM_RAGDOLL_TICK_DRIVE")', "false", 1)]),
    ("arm per tick accepted", [('asks("MS_ARM_RAGDOLL_PER_TICK")', "false", 1)]),
    ("microseconds truncated", [
        ("    const auto us = static_cast<std::int64_t>(static_cast<double>(seconds) * 1e6 + 0.5);\n",
         "    const auto us = static_cast<std::int64_t>(static_cast<double>(seconds) * 1e6);\n", 1)]),
    ("line before one second", [("    if (now - lineState.startUs < 1000000ULL) return;\n",
                                 "    if (now - lineState.startUs < 0ULL) return;\n", 1)]),
    ("second not reset", [("    for (auto& value : detail::counts) value.store(0, std::memory_order_relaxed);\n", "", 1)]),
    ("step word not written", [("    vm_write64(globals + kMainTimer + kTimerStep, static_cast<std::uint64_t>(us));\n", "", 1)]),
    ("second words not written", [("    for (const auto word : kFrameSecondWords) vm_write32(word, bits);\n", "", 1)]),
    ("words not saved", [("        updateWords.step = vm_read64(globals + kMainTimer + kTimerStep);\n", "", 1)]),
    ("words not restored", [
        ("    vm_write64(globals + kMainTimer + kTimerStep, updateWords.step);\n", "", 1),
        ("    for (std::size_t i = 0; i < word_count(); ++i) vm_write32(kFrameSecondWords[i], updateWords.bits[i]);\n", "", 1)]),
    ("line without the thread", [('"publish=%llu tid=%llu loops=%llu', '"publish=%llu loops=%llu', 1),
                                 ("                 static_cast<unsigned long long>(UPDATE_PER_TICK_THREAD()),\n",
                                  "                 0,\n", 1)]),
    # The race window (build cand30 stalled at the briefing: the loop ran in
    # the state Load).
    ("race window ignored", [("    if (!in_race(construct) || !loops(globals, plan)) {",
                              "    if (!loops(globals, plan)) {", 1)]),
    ("every state in the race window", [("    return state == kStateCountdown || state == kStateRace;\n",
                                         "    return true;\n", 1)]),
    ("race outside the window", [("    return state == kStateCountdown || state == kStateRace;\n",
                                  "    return state == kStateCountdown;\n", 1)]),
    ("no flow manager in the window", [("    if (!manager) return false;\n", "", 1)]),
    ("loops not counted", [("    vehicle_step_update_open();\n    count(loop);\n",
                            "    vehicle_step_update_open();\n", 1)]),
    ("fallback not counted", [("        count(fallback);\n", "", 1)]),
    ("fallback line not printed", [
        ("        game_original_motorstorm_update(context);\n        line();\n        return;\n",
         "        game_original_motorstorm_update(context);\n        return;\n", 1)]),
    ("state of the call not kept", [
        ("    callState.construct = construct;\n    callState.globals = globals;\n"
         "    callState.prevTicks = plan.ticks;\n", "", 1)]),
    ("pause byte not read", [("        paused = vm_read8(callState.globals + 0x6Cu);\n",
                              "        paused = 0;\n", 1)]),
    ("rate in units", [("                static_cast<long long>(static_cast<double>(rate) * 1000.0),\n",
                       "                static_cast<long long>(rate),\n", 1)]),
    ("flow state not read", [
        ("    const auto flowState = manager ? static_cast<std::int64_t>(vm_read32(manager + kFlowState)) : -1;\n",
         "    const auto flowState = static_cast<std::int64_t>(0);\n", 1)]),
    # The construct of each pass (builds cand30 and cand32: the second pass of
    # a frame entered the lifted update with the r3 of the pass before, the
    # Timer of the game flow manager, and the lifted HavokUpdate called NULL at
    # lr 0x004F0CD4).
    ("construct not set for a pass", [
        ("        if (static_cast<std::uint32_t>(context->gpr[3]) != construct) count(argfix);\n"
         "        context->gpr[3] = construct;\n", "", 1)]),
    ("construct set before the first pass only", [
        ("        context->gpr[3] = construct;\n        set_pass(tick);\n", "        set_pass(tick);\n", 1),
        ("    vehicle_step_update_open();\n    count(loop);\n",
         "    context->gpr[3] = construct;\n    vehicle_step_update_open();\n    count(loop);\n", 1)]),
    ("argfix not counted", [
        ("        if (static_cast<std::uint32_t>(context->gpr[3]) != construct) count(argfix);\n", "", 1)]),
    ("argfix counts every pass", [
        ("        if (static_cast<std::uint32_t>(context->gpr[3]) != construct) count(argfix);\n",
         "        count(argfix);\n", 1)]),
    ("argfix off the line", [('"pass=%lld flow_state=%lld argfix=%llu presses=%llu\\n",',
                              '"pass=%lld flow_state=%lld presses=%llu\\n",', 1)]),
    # The one-frame button flags.
    ("press between two ticks lost", [("        if (between_ticks()) press_hold(globals);\n        else press_forget();\n", "", 1)]),
    ("press kept in a pause", [("        else press_forget();\n", "", 1)]),
    ("press not given", [("        press_give(globals, tick);\n", "", 1)]),
    ("press in each tick", [("            vm_write8(globals + kPressFlags[i], 0);\n", "", 1)]),
    ("press given again", [("            pressHeld[i] = false;\n", "", 1)]),
    ("press not counted", [("            count(presses);\n", "", 1)]),
    ("no reset press", [("kPressFlags[] = {0x1ECu, 0x1F4u};", "kPressFlags[] = {0x1F4u};", 1)]),
    ("no press for the crash view", [("kPressFlags[] = {0x1ECu, 0x1F4u};", "kPressFlags[] = {0x1ECu};", 1)]),
]

# The mutants of the call sites: (file, name, replacements).
SITE_MUTANTS = [
    (STEP, "pass branch removed", [(STEP_PASS, "", 1)]),
    (STEP, "pass branch after the plan", [
        (STEP_PASS, "", 1),
        ("        advancePlannedWorld(context, construct, globals, trace);\n",
         "        advancePlannedWorld(context, construct, globals, trace);\n" + STEP_PASS, 1)]),
    (STEP, "later pass prints", [(STEP_LATER, "", 1)]),
    (STEP, "chase camera waits for the plan", [(STEP_CHASE, "", 1)]),
    (STEP, "havok not counted", [(STEP_HAVOK, "", 1)]),
    (STEP, "frame number per pass", [(STEP_OPEN, "", 1)]),
    (STEP, "present plan not published", [(STEP_PUBLISH, "", 1)]),
    (STEP, "ticks not counted without the switch", [
        (STEP_TICKS_OFF, "    const auto plan = physics_clock::takePrevious();\n", 1)]),
    (STEP, "character tick in the pass", [
        ("    const float seconds = tick.firstSeconds;\n",
         "    const float seconds = tick.firstSeconds;\n    character_tick::tick(context, seconds);\n", 1)]),
    (STEP, "present plan in the pass", [
        ("    const float seconds = tick.firstSeconds;\n",
         "    const float seconds = tick.firstSeconds;\n    presentPlan = {trajectoryFrame, 1};\n", 1)]),
    (STEP, "step of the pass removed", [(STEP_PASS_STEP, "    ++trajectoryTick;\n", 1)]),
    (STEP, "fidelity line of the pass removed", [
        (STEP_PASS_STEP, "    game_original_havok_update(context, seconds);\n", 1)]),
    (STEP, "trace line of the pass removed", [(STEP_PASS_TRACE, "}\n\nvoid advanceWorld(", 1)]),
    (STEP, "include removed", [(STEP_INCLUDE, "", 1)]),
    (POSE, "sync not counted", [(POSE_SYNC, "    character_tick::capture_sync(ctx, pose_tick_sync);\n", 1)]),
    (POSE, "character not counted", [
        (POSE_CHARACTER, POSE_CHARACTER[:POSE_CHARACTER.index("    update_per_tick::count(")], 1)]),
    (POSE, "camera not counted", [
        (POSE_CAMERA, "void motorstorm_pose_camera_update(ppu_context* ctx) {\n"
                      "    if (!presenting()) {\n"
                      "        run_window(ctx, camera_bit, false, game_original_pose_camera_update);\n", 1)]),
    (POSE, "include removed", [(POSE_INCLUDE, "", 1)]),
    (FRAME, "flow not counted", [("void motorstorm_countdown_time(ppu_context* context) {\n"
                                  "    update_per_tick::count(update_per_tick::flow);\n",
                                  "void motorstorm_countdown_time(ppu_context* context) {\n", 1)]),
    (FRAME, "flow timer takes the frame", [
        (FRAME_ONE_TICK, "    const auto frameUs = physics_clock::clock().plan.frameUs;\n", 1)]),
    (FRAME, "include removed", [(POSE_INCLUDE, "", 1)]),
    (FRAME, "flow timer without the plan", [(FRAME_PLAN_TIME, "", 1)]),
    (CLOCK, "plan not given back", [(CLOCK_GIVE_BACK, "", 1)]),
    (CLOCK, "pass of two ticks", [("    plan.ticks = 1;\n", "    plan.ticks = 2;\n", 1)]),
    (CLOCK, "pass plan not stored", [(CLOCK_PASS_TICK, CLOCK_PASS_TICK.replace("    clock().previous = plan;\n", ""), 1)]),
    (CLOCK, "microseconds truncated", [(CLOCK_PASS_TICK, CLOCK_PASS_TICK.replace(" + 0.5)", ")"), 1)]),
    (CMAKE, "source not built", [(CMAKE_LINE, "", 1)]),
    (BINDING, "row removed", [(BINDING_ROW, "", 1)]),
    (BINDING, "body hash moved", [(BINDING_HASH, f"    '{'0' * 64}',\n", 1)]),
    (BINDING, "wrapper without the float", [(BINDING_ARGUMENT, "    argument = ''\n", 1)]),
    (BINDING, "wrapper call without dt", [(BINDING_CALL, "    call = ''\n", 1)]),
    (BINDING, "body declaration moved", [(BINDING_BODY, "", 1)]),
    (BINDING, "wrapper line moved", [(BINDING_WRAPPER, "", 1)]),
    (BINDING, "row not selected", [(BINDING_SELECT, "", 1)]),
    (BINDING, "field removed", [(BINDING_FIELD, "", 1)]),
    (LAUNCHER, "option removed", [(LAUNCHER_FLAG, "    ", 1)]),
    (LAUNCHER, "guard needs removed", [(LAUNCHER_NEEDS_IF, "    if (0):\n", 1)]),
    (LAUNCHER, "guard needs without hz", [
        (LAUNCHER_NEEDS_IF, "    if args.update_per_tick != '0' and (args.frame_ticks != '1'):\n", 1)]),
    (LAUNCHER, "guard conflict removed", [
        (LAUNCHER_CONFLICT_IF, "    if args.update_per_tick != '0' and (args.character_per_tick != '0'):\n", 1)]),
    (LAUNCHER, "conflict message without the end", [
        (LAUNCHER_CONFLICT, LAUNCHER_CONFLICT.replace("; no process launched')\n", "')\n"), 1)]),
    (LAUNCHER, "environment not set", [(LAUNCHER_ENV, "", 1)]),
    (LAUNCHER, "record without the switch", [(LAUNCHER_RECORD, "", 1)]),
    (WORKFLOW, "steps removed", [(WORKFLOW_STEP, "", 2)]),
    (WORKFLOW, "one job without the step", [(WORKFLOW_STEP, "", 1)]),
]


def changed(text, replacements):
    """The text with the replacements (old, new, count). Each old text must be there count times."""
    for old, new, count in replacements:
        found = text.count(old)
        assert found == count, f"text is not there {count} times: {found}: {old[:80]!r}"
        text = text.replace(old, new)
    return text


def rejects(text, audit, mutants):
    """The names of the mutants that the audit accepts. A surviving mutant fails the check."""
    survived = []
    for name, replacements in mutants:
        try:
            audit(changed(text, replacements))
        except AssertionError:
            continue
        survived.append(name)
    return survived


def once(label, text, needles):
    for needle in needles:
        assert text.count(needle) == 1, f"{label}: {text.count(needle)} times: {needle[:80]!r}"


def audit_header(text):
    once("update_per_tick.h", text, (
        "struct ppu_context;\n\nnamespace update_per_tick {\n",
        "void run(ppu_context* context, float dt);\n",
        "inline std::atomic<std::uint64_t> counts[field_count]{};\n",
        "inline thread_local std::int64_t pass = -1;\n",
        "void vehicle_step_update_open();\nvoid vehicle_step_update_publish(unsigned ticks);\n",
        "inline bool logging() {\n",
        'const char* mode = std::getenv("MS_UPDATE_LOG");\n'
        '        if (mode && std::strcmp(mode, "0") && std::strcmp(mode, "1"))\n'
        '            throw std::runtime_error("MS_UPDATE_LOG must be 0 or 1");\n',
        '        return mode && std::strcmp(mode, "0") != 0;\n',
        "    argfix,     // passes that did not start with the construct in r3\n",
        "inline bool pass_active() { return detail::pass >= 0; }\n",
        "inline bool later_pass() { return detail::pass > 0; }\n",
        "inline void set_pass(unsigned tick) { detail::pass = static_cast<std::int64_t>(tick); }\n",
        "inline void end_pass() { detail::pass = -1; }\n",
        "inline bool between_ticks() { return detail::between; }\n",
        "inline void count(Field field, std::uint64_t n = 1) {\n"
        "    if (logging()) detail::counts[field].fetch_add(n, std::memory_order_relaxed);\n}\n"))
    assert "character_tick" not in text, "update_per_tick.h: the pass must not call character_tick"
    assert "fprintf" not in text, "update_per_tick.h: the header prints nothing"
    assert "physics_clock" not in text, "update_per_tick.h: the header reads the plan clock in the module only"
    assert "#include \"ppu_recomp.h\"" not in text, \
        "update_per_tick.h: the stand-ins of the host checks have no lifted header; the header needs the context name only"
    assert "game_original" not in text, "update_per_tick.h: the header calls no lifted function"


def audit_module(text):
    once("update_per_tick.cpp", text, (
        '#include "update_per_tick.h"\n#include "ppu_recomp.h"\n',
        '#include "physics_clock.h"\n',
        "void game_original_motorstorm_update(ppu_context* context);\n",
        "void motorstorm_update_per_tick(ppu_context* context, float dt) {\n"
        "    update_per_tick::run(context, dt);\n}\n",
        "void run(ppu_context* context, float dt) {\n    (void)dt;\n"
        "    if (!on() || !physics_clock::wholeTickFrames()) {\n        game_original_motorstorm_update(context);\n"
        "        return;\n    }\n",
        "    const auto plan = physics_clock::takePrevious();\n",
        # The race window: the loop runs in the countdown and in the race only.
        "constexpr std::uint32_t kConstructFlow = 0x48u;\n",
        "constexpr std::uint32_t kFlowState = 0x68u;\n",
        "bool in_race(std::uint32_t construct) {\n"
        "    const auto manager = vm_read32(construct + kConstructFlow);\n"
        "    if (!manager) return false;\n"
        "    const auto state = vm_read32(manager + kFlowState);\n"
        "    return state == kStateCountdown || state == kStateRace;\n",
        "    callState.construct = construct;\n    callState.globals = globals;\n"
        "    callState.prevTicks = plan.ticks;\n",
        "        if (vm_read8(globals + kPressFlags[i])) pressHeld[i] = true;\n",
        "        if (tick) {\n            vm_write8(globals + kPressFlags[i], 0);\n"
        "        } else if (pressHeld[i]) {\n            pressHeld[i] = false;\n            count(presses);\n"
        "            vm_write8(globals + kPressFlags[i], 1);\n        }\n",
        "constexpr std::uint32_t kPressFlags[] = {0x1ECu, 0x1F4u};\n",
        "        context->fpr[1] = seconds;\n        press_give(globals, tick);\n",
        "    if (!in_race(construct) || !loops(globals, plan)) {\n"
        "        if (between_ticks()) press_hold(globals);\n        else press_forget();\n"
        "        physics_clock::give_back(plan);\n        count(passes);\n        count(fallback);\n"
        "        game_original_motorstorm_update(context);\n        line();\n        return;\n",
        "    vehicle_step_update_open();\n    count(loop);\n",
        "    for (unsigned tick = 0; tick < plan.ticks; ++tick) {\n",
        "        const float seconds = tick ? plan.tickSeconds : plan.firstSeconds;\n",
        "        physics_clock::set_pass_tick(seconds);\n        frame_time_update_words(globals, seconds);\n"
        "        context->fpr[1] = seconds;\n",
        "    end_pass();\n    frame_time_update_words_restore(globals);\n"
        "    vehicle_step_update_publish(plan.ticks);\n    count(publish);\n    line();\n",
        "    if (!globals || vm_read8(globals + 0x6Cu)) return false;\n",
        "    return plan.ticks != 0 && runs(globals);\n",
        "    set_between(plan.ticks == 0 && in_race(construct) && runs(globals));\n",
        "    return rate > 0.0f;\n",
        'const char* mode = std::getenv("MS_UPDATE_PER_TICK");\n',
        '        if (mode && std::strcmp(mode, "0") && std::strcmp(mode, "1"))\n'
        '            throw std::runtime_error("MS_UPDATE_PER_TICK must be 0 or 1");\n',
        '        const bool wanted = mode && std::strcmp(mode, "0") != 0;\n',
        '        if (!wanted) return false;\n',
        "        if (!physics_clock::wholeTickFrames())\n",
        *(f'asks("{switch}")' for switch in (
            "MS_CHARACTER_PER_TICK", "MS_CHARACTER_SYNC_PER_TICK", "MS_ARM_RAGDOLL_DT_TICK",
            "MS_ARM_RAGDOLL_DT_PLAN", "MS_ARM_RAGDOLL_TICK_DRIVE", "MS_ARM_RAGDOLL_PER_TICK")),
        "    if (!logging()) return;\n",
        "    if (now - lineState.startUs < 1000000ULL) return;\n",
        "    for (auto& value : detail::counts) value.store(0, std::memory_order_relaxed);\n",
        "        updateWords.step = vm_read64(globals + kMainTimer + kTimerStep);\n",
        "    const auto us = static_cast<std::int64_t>(static_cast<double>(seconds) * 1e6 + 0.5);\n",
        "    vm_write64(globals + kMainTimer + kTimerStep, static_cast<std::uint64_t>(us));\n",
        "    for (const auto word : kFrameSecondWords) vm_write32(word, bits);\n",
        "    vm_write64(globals + kMainTimer + kTimerStep, updateWords.step);\n",
        "    for (std::size_t i = 0; i < word_count(); ++i) vm_write32(kFrameSecondWords[i], updateWords.bits[i]);\n",
        '    std::fprintf(UPDATE_PER_TICK_OUT(),\n'
        '                 "[update] passes=%llu ticks=%llu havok=%llu sync=%llu char=%llu cam=%llu flow=%llu "\n'
        '                 "publish=%llu tid=%llu loops=%llu fallback=%llu paused=%u rate=%lld prev_ticks=%u "\n'
        '                 "pass=%lld flow_state=%lld argfix=%llu presses=%llu\\n",\n'))
    # The line reads the state of the last call: no read through a null word.
    once("update_per_tick.cpp", text, (
        "    if (callState.globals) {\n",
        "        paused = vm_read8(callState.globals + 0x6Cu);\n",
        "    const auto manager = callState.construct ? vm_read32(callState.construct + kConstructFlow) : 0u;\n",
        "    const auto flowState = manager ? static_cast<std::int64_t>(vm_read32(manager + kFlowState)) : -1;\n",
        "                static_cast<long long>(static_cast<double>(rate) * 1000.0),\n",
        "                static_cast<unsigned>(callState.prevTicks),\n"))
    # The construct of each pass. The lifted update returns void and leaves
    # the r3 of its last call in the context: GAMEFLOWMANAGER::onMsgUpdate
    # returns the Timer of the game flow manager. The wrapper sets the
    # construct before each pass, as ConstructManager::Update does at each
    # frame. Builds cand30 and cand32 ran the body of a later pass on the
    # Timer and called NULL at lr 0x004F0CD4.
    once("update_per_tick.cpp", text, (
        "        if (static_cast<std::uint32_t>(context->gpr[3]) != construct) count(argfix);\n"
        "        context->gpr[3] = construct;\n        set_pass(tick);\n        count(passes);\n        count(ticks);\n"
        "        game_original_motorstorm_update(context);\n",
    ))
    construct_line = "        context->gpr[3] = construct;\n"
    assert text.count(construct_line) == 1, \
        f"update_per_tick.cpp: the construct is set {text.count(construct_line)} times, 1 expected"
    loop = text.index("    for (unsigned tick = 0; tick < plan.ticks; ++tick) {\n")
    assert loop < text.index(construct_line) < text.index("    end_pass();\n"), \
        "update_per_tick.cpp: the construct is not set inside the loop of the passes"
    for field in ("passes", "ticks", "havok", "sync", "character", "camera", "flow", "publish", "loop", "fallback",
                  "argfix", "presses"):
        assert f"counts[{field}].load(std::memory_order_relaxed))" in text, f"update_per_tick.cpp: the line has no {field}"
    # The plain body and the loop each end with the line.
    assert text.count("        line();\n        return;\n    }\n") == 1, "update_per_tick.cpp: the plain body prints no line"
    assert text.count("    count(publish);\n    line();\n") == 1, "update_per_tick.cpp: the loop prints no line"


def audit_sites(texts):
    """The call sites. `texts` maps a file to its text."""
    step, pose, frame, clock = texts[STEP], texts[POSE], texts[FRAME], texts[CLOCK]
    once("vehicle_step_log.cpp", step, (
        STEP_INCLUDE, STEP_PASS, STEP_LATER, STEP_CHASE, STEP_HAVOK, STEP_OPEN, STEP_PUBLISH, STEP_TICKS_OFF,
        STEP_UPDATE_PASS, STEP_PASS_STEP,
        "    presentPlan = {trajectoryFrame, plan.ticks};\n"))
    # The pass branch comes before the plan of whole ticks.
    once("vehicle_step_log.cpp", step, (STEP_WHOLE,))
    assert step.index(STEP_PASS) < step.index(STEP_WHOLE), \
        "vehicle_step_log.cpp: the pass branch comes after the plan of whole ticks"
    # The pass path runs the step and the lines of one tick only.
    body = step[step.index("void updatePass("):]
    body = body[:body.index("\n}\n") + 3]
    assert "fidelityTickLine(context);" in body, "updatePass: no fidelity line"
    assert "    if (trace) printTrajectory(" in body, "updatePass: no trace line"
    assert body.endswith("seconds);\n}\n"), "updatePass: the trace line does not end the path"
    for forbidden in ("character_tick::tick(", "presentPlan =", "saveChaseInput(", "advancePlannedWorld("):
        assert forbidden not in body, f"updatePass: {forbidden} is in the pass path"
    once("pose_interpolation.cpp", pose, (POSE_SYNC, POSE_CHARACTER, POSE_CAMERA, POSE_INCLUDE))
    once("frame_time.cpp", frame, (FRAME_COUNT, FRAME_ONE_TICK, FRAME_PLAN_TIME, POSE_INCLUDE))
    assert "frame_time_update_words" not in frame, "frame_time.cpp: the words of a pass live in update_per_tick.cpp"
    once("physics_clock.h", clock, (CLOCK_GIVE_BACK, "inline void set_pass_tick(float seconds) {\n"))
    once("physics_clock.h", clock, (CLOCK_PASS_TICK,))
    once("native_world.cmake", texts[CMAKE], (CMAKE_LINE,))
    binding = texts[BINDING]
    once("native_game_binding.py", binding, (
        BINDING_FIELD, BINDING_ROW, BINDING_HASH, BINDING_ARGUMENT, BINDING_CALL, BINDING_BODY, BINDING_WRAPPER,
        BINDING_SELECT))
    once("run.py", texts[LAUNCHER], (
        LAUNCHER_FLAG, LAUNCHER_NEEDS_IF, LAUNCHER_NEEDS, LAUNCHER_CONFLICT_IF, LAUNCHER_CONFLICT, LAUNCHER_ENV,
        LAUNCHER_RECORD))
    assert texts[LAUNCHER].count(LAUNCHER_NEEDS) == 1 and texts[LAUNCHER].count(LAUNCHER_CONFLICT) == 1
    assert texts[WORKFLOW].count(WORKFLOW_STEP) == 2, \
        f"source-audit.yml: {texts[WORKFLOW].count(WORKFLOW_STEP)} steps, 2 expected"
    # The step comes after the step of the plan pad clock and the step of the
    # load hold in the two jobs.
    before = "        run: python scripts/check_plan_input.py\n" + LOAD_HOLD_STEP
    workflow = texts[WORKFLOW]
    assert workflow.count(before) == 2, f"source-audit.yml: {workflow.count(before)} plan input steps, 2 expected"
    assert workflow.count(before + WORKFLOW_STEP) == 2, "source-audit.yml: the step does not follow the plan input step"


def words(text):
    """The words of the time of T1 of a host file."""
    found = {}
    for name in ("kMainTimer", "kTimerStep", "kFrameClampBits"):
        match = re.search(rf"{name} = (0x[0-9A-Fa-f]+)u?;", text)
        assert match, f"{name} is not there"
        found[name] = int(match.group(1), 16)
    match = re.search(r"kFrameSecondWords\[\] = \{([^}]*)\};", text)
    assert match, "kFrameSecondWords is not there"
    found["words"] = [int(value.strip().rstrip("u"), 16) for value in match.group(1).split(",")]
    # The state word of the game flow: kState in frame_time.cpp, kFlowState in
    # the module, and the state Countdown in both.
    for key, names in (("state word", ("kFlowState", "kState")), ("countdown", ("kStateCountdown",))):
        matches = [match for name in names
                   for match in [re.search(rf"{name} = (0x[0-9A-Fa-f]+|\d+)u;", text)] if match]
        assert matches, f"{names} are not there"
        found[key] = int(matches[0].group(1), 0)
    return found


def toolchain():
    """The build environment, the C++ compiler, and whether it is clang-cl."""
    environment = dict(os.environ)
    msvc = os.name == "nt"
    if msvc:
        sys.path.insert(0, str(ROOT / "scripts"))
        import project
        environment.update(project.build_environment())
        compiler = environment.get("MV_CLANG") or environment.get("CXX") or "clang-cl"
        return environment, compiler, True
    return environment, environment.get("CXX", "c++"), False


def compile_command(compiler, msvc, work, exe, include, sources, syntax_only):
    """The compile line of the fixture, or the syntax check of the sources."""
    if msvc:
        command = [compiler, "/nologo", "/std:c++17", "/EHsc", "/W4", "/WX", "/D_CRT_SECURE_NO_WARNINGS",
                   "/DMOTORSTORM_UPDATE_PER_TICK_FIXTURE"]
        command += [f"/I{path}" for path in include]
        command += ["/Zs"] if syntax_only else [f"/Fo{work}{os.sep}", f"/Fe:{exe}"]
    else:
        command = [compiler, "-std=c++17", "-Wall", "-Wextra", "-Werror", "-DMOTORSTORM_UPDATE_PER_TICK_FIXTURE"]
        command += [f"-I{path}" for path in include]
        command += ["-fsyntax-only"] if syntax_only else ["-o", str(exe)]
    return command + [str(source) for source in sources]


def run_mode(exe, environment, mode):
    """The problem of one mode, or None."""
    values, expected = MODES[mode]
    child = {key: value for key, value in environment.items() if key not in STRIPPED}
    child.update(ENVIRONMENT)
    child.update({key: value for key, value in values.items() if value is not None})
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
    """The lifted trees: the argument, or build/generated/*/ppu/ppu_recomp.h."""
    if argument:
        return [argument.resolve()]
    return sorted(path.parent.resolve() for path in (ROOT / "build/generated").glob("*/ppu/ppu_recomp.h"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--generated", type=Path, help="lifted tree, the directory that holds ppu_recomp.h")
    argument = parser.parse_args().generated
    for path in (HEADER, MODULE, FIXTURE):
        if not path.exists():
            print(f"FAIL update-per-tick pending: {path.relative_to(ROOT).as_posix()} is not there")
            return 1
    out = ROOT / "build/self-tests/update-per-tick"
    out.mkdir(parents=True, exist_ok=True)
    environment, compiler, msvc = toolchain()
    (out / "ppu_recomp.h").write_text(STAND_IN, encoding="utf-8")
    exe = out / ("fixture.exe" if os.name == "nt" else "fixture")
    src = ROOT / "src/motorstorm"

    def build(sources, log, paths, syntax_only=False):
        command = compile_command(compiler, msvc, out, exe, paths, sources, syntax_only)
        built = subprocess.run(command, env=environment, capture_output=True, text=True, timeout=600)
        (out / log).write_text(command[0] + "\n" + built.stdout + built.stderr, encoding="utf-8")
        assert built.returncode == 0, f"{log}: exit {built.returncode}: {(built.stdout + built.stderr)[-2400:]}"

    def read(path):
        return path.read_text(encoding="utf-8")

    # The text of the module, and its mutants.
    header, module = read(HEADER), read(MODULE)
    try:
        audit_header(header)
        audit_module(module)
        assert words(read(FRAME)) == words(module), "update_per_tick.cpp: the words differ from frame_time.cpp"
    except AssertionError as problem:
        print(f"FAIL update-per-tick module: {problem}")
        return 1
    survived = rejects(header, audit_header, HEADER_MUTANTS) + rejects(module, audit_module, MODULE_MUTANTS)
    if survived:
        print(f"FAIL update-per-tick module: the audit accepts the mutants {survived}")
        return 1

    # The call sites, and their mutants.
    texts = {path: read(path) for path in (STEP, POSE, FRAME, CLOCK, CMAKE, BINDING, LAUNCHER, WORKFLOW)}
    try:
        audit_sites(texts)
    except AssertionError as problem:
        print(f"FAIL update-per-tick call sites: {problem}")
        return 1
    survived = [f"{path.name}: {name}" for path, name, replacements in SITE_MUTANTS
                if rejects(texts[path], lambda text, file=path: audit_sites({**texts, file: text}),
                           [(name, replacements)])]
    if survived:
        print(f"FAIL update-per-tick call sites: the audit accepts the mutants {survived}")
        return 1

    # 1. The fixture with the real header and module.
    include = [out, src]
    build([FIXTURE, MODULE], "build.log", include)
    problems = failing_modes(exe, environment)
    if problems:
        for mode, problem in problems.items():
            print(f"FAIL update-per-tick mode {mode}: {problem}")
        return 1

    # 2. The built mutants: a mutant must fail a mode or fail to build.
    mutant = out / "mutant"
    mutant.mkdir(exist_ok=True)
    survived = []
    built = 0
    # The mutants of the header: copies of the module and of the fixture stand
    # with the mutant header in one directory, because a quoted include reads
    # the directory of its file first.
    (mutant / "update_per_tick.cpp").write_text(module, encoding="utf-8")
    (mutant / "fixture.cpp").write_text(read(FIXTURE), encoding="utf-8")
    for name, replacements in HEADER_MUTANTS:
        (mutant / "update_per_tick.h").write_text(changed(header, replacements), encoding="utf-8")
        try:
            build([mutant / "fixture.cpp", mutant / "update_per_tick.cpp"], "mutant.log", include)
        except AssertionError:
            built += 1
            continue
        if not failing_modes(exe, environment):
            survived.append(name)
        built += 1
    (mutant / "update_per_tick.h").unlink()
    (mutant / "fixture.cpp").unlink()
    for name, replacements in MODULE_MUTANTS:
        path = mutant / "update_per_tick.cpp"
        path.write_text(changed(module, replacements), encoding="utf-8")
        try:
            build([FIXTURE, path], "mutant.log", include)
        except AssertionError:
            built += 1
            continue
        if not failing_modes(exe, environment):
            survived.append(name)
        built += 1
    if survived:
        print(f"FAIL update-per-tick mutants: the fixture accepts {survived}")
        return 1
    (mutant / "update_per_tick.cpp").unlink()

    # 3. The lifted trees.
    trees = []
    for tree in lifted_trees(argument):
        alone = out / "alone" / re.sub(r"[^A-Za-z0-9]+", "_", tree.name)
        alone.mkdir(parents=True, exist_ok=True)
        (alone / "alone.cpp").write_text('#include "update_per_tick.h"\n', encoding="utf-8")
        build([alone / "alone.cpp"], "alone.log", [tree, VENDOR, src], syntax_only=True)
        build([MODULE], "module.log", [tree, VENDOR, src], syntax_only=True)
        build([STEP, POSE, FRAME], "hosts.log", [tree, VENDOR, src], syntax_only=True)
        import native_game_binding
        source = (tree / "ppu_recomp.cpp_002.cpp").read_bytes()
        assert re.search(rb"\bvoid\s+func_004EBD10\s*\(\s*ppu_context\s*\*\s*ctx\s*\)\s*\{", source), \
            f"{tree}: ppu_recomp.cpp_002.cpp has no definition of func_004EBD10"
        match, end = native_game_binding.definition(source, "func_004EBD10")
        body = hashlib.sha256(source[match.start():end].replace(b"\r\n", b"\n")).hexdigest()
        assert body == BODY, f"{tree}: the sha256 of the body func_004EBD10 is {body}, not the sha256 of the binding row"
        trees.append(str(tree))

    (out / "result.json").write_text(json.dumps({
        "modes": len(MODES), "header_mutants": len(HEADER_MUTANTS), "module_mutants": len(MODULE_MUTANTS),
        "site_mutants": len(SITE_MUTANTS), "built": built, "trees": trees}, indent=1), encoding="utf-8")
    print(f"PASS update-per-tick modes={len(MODES)} header-mutants={len(HEADER_MUTANTS)} "
          f"module-mutants={len(MODULE_MUTANTS)} site-mutants={len(SITE_MUTANTS)} trees={len(trees)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
