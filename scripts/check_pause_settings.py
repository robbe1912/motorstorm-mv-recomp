"""Check SETTINGS in the pause menu of a race (MS_PC_OPTIONS, src/motorstorm/pause_settings.cpp)

An authored race posts its buttons to the regular pause menu and to the one of the Time Trial. The cursor goes over SETTINGS on
its way around, and the pages change the options, the volumes and the camera. Each mutant changes one line, and the check must
fail with it. No game runs and no game file is read.

Run: python scripts/check_pause_settings.py
"""

import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import native_game_binding as binding  # noqa: E402

SOURCE = ROOT / "src/motorstorm/pause_settings.cpp"
FIXTURE = ROOT / "scripts/fixtures/pause_settings.cpp"
RECOMP = """// Stand-in for the generated ppu_recomp.h.
#pragma once
#include <cstdint>
struct ppu_context { std::uint64_t gpr[32]; double fpr[32]; };
"""
MUTANTS = (
    ("return 190;", "return 380;"),
    ("return 560;", "return 760;"),
    ("if (value.size() > 12) return 500;", "(void)value;"),
    ("if (value.size() > 12) return 500;", "if (value.size() > 12) return 760;"),
    ("value_width = bar == 500 ? 330 : 230", "value_width = 230"),
    ("value = left + bar - value_width;", "value = left + bar;"),
    ("paint.text(left + 20, y,", "paint.text(kLeft + 40, y,"),
    ("    paint.size(0.6, -8.0);\n", "    paint.fill(kLeft, top, kWidth, height, 0x000000C0);\n    paint.size(0.6, -8.0);\n"),
    ("std::min(110, (720 - height) / 2)", "110"),
    ("std::min(110, (720 - height) / 2)", "(720 - height) / 2"),
    ("kHead + rows * kPitch + 24;", "kHead + 24;"),
    ("if (next < 0 || next >= values) return;", "if (next < 0) return;"),
    ("if (next < 0 || next >= values) return;", "if (next >= values) return;"),
    ("row.current = pc_options::current(row.page, row.option);   // the run can refuse one", "row.current = value;"),
    ("c.fpr[1] = value / 10.0;", "c.fpr[1] = value;"),
    ("for (const int v : {kEffects, kMusic})", "for (const int v : {kMusic, kEffects})"),
    ('v == kEffects ? "EFFECTS" : "MUSIC"', 'v == kEffects ? "MUSIC" : "EFFECTS"'),
    ("volume(v) * 10.0f + 0.5f", "volume(v) * 10.0f"),
    ("if (which == pc_options::kAudio && player())", "if (which == pc_options::kAudio)"),
    ("if (which == pc_options::kControls && player())", "if (player())"),
    ("call(context, func_00365DD4, {player(), value});", "call(context, func_00365DD4, {player(), 1 - value});"),
    ("menu.row = (menu.row + (press == Press::kUp ? rows - 1 : 1)) % rows;", "menu.row = (menu.row + 1) % rows;"),
    ("else if (values == 2) choose(context, row, 1 - row.current);", "else if (values) choose(context, row, row.current ? 0 : 1);"),
    ("            menu.row = page;\n", "            menu.row = page * 0;\n"),
    ("std::chrono::milliseconds(400)", "std::chrono::milliseconds(0)"),
    ("std::chrono::milliseconds(80)", "std::chrono::milliseconds(0)"),
    ("if (p != press || now < next) return false;", "if (now < next) return false;"),
    ("does == 1 ? Press::kAccept : does == 2", "does == 2 ? Press::kAccept : does == 1"),
    ("if (!buttons || (name != ", "if ((name != "),
    ("load(text + kStringRoom) > 15 ? load(text + kStringText) : text + kStringText", "text + kStringText"),
    ("    store(text + kStringLength, sizeof kNone - 1);\n", ""),
    ("words = {hud + kCursor, 0, 3, 0};", "words = {hud + kCursor, 0, 2, 0};"),
    ("words = {hud + kCursor, 0, 3, 0};", "words = {hud + kCursor, 0, 3, 3};"),
    ("words = {kTrialCursor, 0, 4, 9};", "words = {kTrialCursor, 0, 4, 0};"),
    ("words = {kTrialCursor, 0, 4, 9};", "words = {hud + kCursor, 0, 4, 9};"),
    ("vm_base[mode + kGhostList] || ", ""),
    ("trial_brushes::age >= 2 || ", ""),
    ("        if (!(load(entity + kGroup) & kPauseGroup)) continue;\n", ""),
    ("if (load(entity + kKind) != kText) vm_base", "if (entity) vm_base"),
    ("        if (load(entity + kKind) != kText) vm_base[entity + kShown] = 0;\n        else if", "        if"),
    ("else if (overlay) vm_base", "else vm_base"),
    ("        else if (overlay) vm_base[load(overlay + kNodes) + load(entity + kNode) * kNodeSize + kNodeShown] = 0;\n", ""),
    ("scene ? load(scene + kOverlay) : 0", "load(scene + kOverlay)"),
    ("if (menu.trial && menu.chosen) store(kTrialCursor, 0);   // the mode keeps its cursor for the next pause", ""),
    ("load(hud + kMode) != kPaused || load(config + kRaceKind) == kOwnMenu || menu.open) return Word::kAway;", "load(hud + kMode) != kPaused || load(config + kRaceKind) == kOwnMenu) return Word::kAway;"),
    ("load(hud + kMode) != kPaused || load(config + kRaceKind) == kOwnMenu || menu.open) return Word::kAway;", "load(hud + kMode) != kPaused || menu.open) return Word::kAway;"),
    ("if (!pc_options::enabled() || !hud || !config || load(hud + kMode) != kPaused || load(config + kRaceKind) == kOwnMenu || menu", "if (!hud || !config || load(hud + kMode) != kPaused || load(config + kRaceKind) == kOwnMenu || menu"),
    ("return menu.chosen ? Word::kChosen : Word::kThere;", "return Word::kThere;"),
    ("trial_brushes::add(line, menu.trial && menu.chosen);", "trial_brushes::add(line, false);"),
    ("trial_brushes::add(line, menu.trial && menu.chosen);", "trial_brushes::add(line, true);"),
    ("const bool here = i == menu.row;", "const bool here = i == 0;"),
    ("if (here && current > 0)", "if (here)"),
    ("if (here && current < last)", "if (here)"),
    ("text.size() > 24", "text.size() > 99"),
    ("if (!pc_options::enabled() || !config || load(hud + kMode) != kPaused) {\n        leave();\n", "if (!pc_options::enabled() || !config || load(hud + kMode) != kPaused) {\n"),
    ("if (!pc_options::enabled() || !config || load(hud + kMode) != kPaused) {", "if (!config || load(hud + kMode) != kPaused) {"),
    ("|| (pause_camera::moved() && !menu.open)) {", "|| false) {"),
    ("if (press == Press::kStart) leave();", ""),
    ("if (!pause_camera::moved()) press_on_page", "press_on_page"),
    ("press == Press::kUp ? words.first : words.last", "press == Press::kUp ? words.last : words.first"),
    ("            menu.chosen = false;\n            store", "            store"),
    ("            show_page(context, -1);\n            play(context, kSoundAccept);", "            show_page(context, -1);"),
    ("(press == Press::kDown && cursor == words.last) || ", ""),
    (" || (press == Press::kUp && cursor == words.first)", ""),
    ("        menu.trial = trial;\n", ""),
    ("        store(words.cursor, static_cast<std::uint32_t>(words.parked));\n", ""),
    ("        if (menu.open && !trial) hide_words(hud);\n        return;", "        return;"),
    ("    guest::complete_calls(context);\n    if (menu.open && !trial) hide_words(hud);\n}", "}"),
    (" || load(config + kRaceKind) == kOwnMenu || pause_camera::moved()) return;", " || pause_camera::moved()) return;"),
    (" || load(config + kRaceKind) == kOwnMenu || pause_camera::moved()) return;", " || load(config + kRaceKind) == kOwnMenu) return;"),
    ("    const std::uint32_t info = static_cast<std::uint32_t>(context->gpr[4]);\n    game_original_race_render(context);\n    guest::complete_calls(context);\n", "    game_original_race_render(context);\n    guest::complete_calls(context);\n    const std::uint32_t info = static_cast<std::uint32_t>(context->gpr[4]);\n"),
)


def compiler():
    name = os.environ.get("MV_CLANG") or os.environ.get("CXX") or shutil.which("clang-cl" if os.name == "nt" else "c++")
    if not name:
        raise SystemExit("no C++ compiler: set MV_CLANG or CXX")
    return name, Path(name).name.lower() in {"cl", "cl.exe", "clang-cl", "clang-cl.exe"}


def build(folder, text, strict=True):
    name, windows = compiler()
    (folder / "ppu_recomp.h").write_text(RECOMP, encoding="utf-8", newline="\n")
    source, target = folder / "module.cpp", folder / "pause.exe"
    for header in re.findall(r'#include "([\w.]+)"', text):   # the copy of the module stands elsewhere
        text = text.replace(f'#include "{header}"', f'#include "motorstorm/{header}"')
    source.write_text(text.replace('#include "../pc_options.h"', '#include "pc_options.h"'), encoding="utf-8", newline="\n")
    if windows:
        command = [name, "/nologo", "/std:c++17", "/O1", "/EHsc", "/D_CRT_SECURE_NO_WARNINGS", f"/I{folder}", f"/I{ROOT / 'src'}",
                   str(FIXTURE), str(source), f"/Fo{folder}{os.sep}", f"/Fe:{target}"]
    else:
        command = [name, "-std=c++17", "-O1", *(["-Wall", "-Wextra", "-Werror"] if strict else ["-w"]), f"-I{folder}", f"-I{ROOT / 'src'}", str(FIXTURE), str(source),
                   "-o", str(target)]
    done = subprocess.run(command, cwd=folder, capture_output=True, text=True)
    if done.returncode:
        raise SystemExit(f"build failed\n{done.stdout}{done.stderr}")
    return target


def passes(target):
    try:
        done = subprocess.run([str(target)], capture_output=True, text=True, timeout=60)
    except subprocess.TimeoutExpired:
        return False, "no end"
    return done.returncode == 0 and "pause settings: passed" in done.stdout, done.stdout + done.stderr


def selected(*options):
    """The bindings that a build with these options asks for."""
    found, arguments, prepare = [], sys.argv, binding.prepare

    def note(*_, contracts, **__):
        found.extend(contracts)
        raise KeyboardInterrupt

    binding.prepare = note
    sys.argv = ["binding", *options]
    try:
        binding.main()
    except KeyboardInterrupt:
        pass
    finally:
        binding.prepare, sys.argv = prepare, arguments
    return {contract.symbol: contract for contract in found}, len(found)


def check_lines(text):
    render, event = binding.RACE_RENDER, binding.PAUSE_EVENT
    for contract in (render, event):
        if f"void {contract.native}(ppu_context* context)" not in text or f"void {contract.original}(ppu_context*);" not in text:
            raise SystemExit(f"{contract.symbol} is not connected")
    if len(re.findall(r"^void motorstorm_\w+\(ppu_context\* context\)", text, re.M)) != 2:
        raise SystemExit("a function of the module has no binding")
    if (ROOT / "src/motorstorm/native_world.cmake").read_text(encoding="utf-8").count("/pause_settings.cpp") != 1:
        raise SystemExit("the module is not in the build")
    paths = ("--generated", "g", "--output", "o", "--elf", "e", "--manifest", "m")
    alone, count = selected(*paths, "--menu-boot")
    if count != len(alone) or alone.get(render.symbol) != render or alone.get(event.symbol) != event:
        raise SystemExit("a build of the menus does not bind the module")
    both, count = selected(*paths, "--menu-boot", "--frame-time")
    shared = both.get(event.symbol)
    if count != len(both) or both.get(render.symbol) != render or shared is None or shared not in binding.CONSOLE_FRAMES:
        raise SystemExit("a build with the frame time does not bind the module, or binds a function twice")
    if (shared.original, shared.body_sha256) != (event.original, event.body_sha256):
        raise SystemExit("console_frames.cpp keeps the function of the game under another name")
    if selected(*paths, "--frame-time")[0].get(render.symbol):
        raise SystemExit("a build without the menus binds the module")
    if "(pause_settings::event ? pause_settings::event : game_original_osd_script_event)(context);" not in (ROOT / "src/motorstorm/console_frames.cpp").read_text(encoding="utf-8"):
        raise SystemExit("console_frames.cpp does not ask the module")


def main():
    text = SOURCE.read_text(encoding="utf-8")
    check_lines(text)
    with tempfile.TemporaryDirectory() as folder:
        good, output = passes(build(Path(folder), text))
    if not good:
        raise SystemExit(output)
    for old, new in MUTANTS:
        if text.count(old) != 1:
            raise SystemExit(f"mutant {old!r} occurs {text.count(old)} times")
        with tempfile.TemporaryDirectory() as folder:
            if passes(build(Path(folder), text.replace(old, new), strict=False))[0]:
                raise SystemExit(f"mutant passed: {old!r} -> {new!r}")
    print(f"pause settings: passed, {len(MUTANTS)} mutants fail")


if __name__ == "__main__":
    main()
