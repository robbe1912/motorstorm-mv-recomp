"""Check the quicker ways through the menus (MS_MENU_TRAVEL, src/motorstorm/menu_travel.cpp)

An authored game with the memory layout of the real one holds each direction of the pad, frame by frame with a
clock of the check, and goes over the ends of both kinds of rows and of the menus of SETUP. Without the switch
each function is the one of the game. Each mutant changes one line, and the check must fail with it. No game
runs and no game file is read.

Run: python scripts/check_menu_travel.py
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

SOURCE = ROOT / "src/motorstorm/menu_travel.cpp"
HEADERS = tuple(ROOT / "src/motorstorm" / name for name in ("menu_travel.h", "guest_call.h", "options_pages.h"))
FIXTURE = ROOT / "scripts/fixtures/menu_travel.cpp"
RECOMP = """// Stand-in for the generated ppu_recomp.h.
#pragma once
#include <cstdint>
struct ppu_context { std::uint64_t gpr[32]; std::uint64_t lr; };
"""
STATES = ("travel-off", "travel-held", "travel-rows")
MUTANTS = (  # original, replacement, state that must fail
    ("{{3, 0x1000}, {4, 0x4000}, {5, 0x8000}, {6, 0x2000}}", "{{3, 0x4000}, {4, 0x1000}, {5, 0x8000}, {6, 0x2000}}", "travel-held"),
    ("{{3, 0x1000}, {4, 0x4000}, {5, 0x8000}, {6, 0x2000}}", "{{3, 0x1000}, {4, 0x4000}, {5, 0x2000}, {6, 0x8000}}", "travel-held"),
    ("kFirst{400}, kNext{120}", "kFirst{120}, kNext{120}", "travel-held"),
    ("kFirst{400}, kNext{120}", "kFirst{400}, kNext{400}", "travel-held"),
    ("    if (direction && pressed == (direction | kRepeated)) {", "    if (false) {", "travel-held"),
    ("    if (direction && pressed == (direction | kRepeated)) {", "    if (again && (pressed & 7) == direction) {", "travel-held"),
    ("    again = false;\n    if (pressed", "    if (pressed", "travel-held"),
    ("        store(handler + kPressed, direction);\n        return;", "        return;", "travel-held"),
    ("    if (again) store(handler + kPressed, direction | kRepeated);\n", "", "travel-held"),
    ("    } else if (now - before > kGap) {", "    } else if (false) {", "travel-held"),
    ("kGap{500}", "kGap{200}", "travel-held"),
    ("|| !other_word(menu, row, right)) return;", ") return;", "travel-rows"),
    ("|| !other_word(menu, kRow, right)) {", ") {", "travel-rows"),
    ("        if (word == chosen) return false;\n", "", "travel-rows"),
    ("kUsable = 0x42,", "kUsable = 0x41,", "travel-rows"),
    ("right ? i : count - 1 - i;", "i;", "travel-rows"),
    ("        direction = bit(pressed) ? pressed : 0;\n", "        if (bit(pressed)) direction = pressed;\n", "travel-held"),
    ("        next = now + kFirst;\n", "", "travel-held"),
    ("    } else if (!(load(handler + kDown) & bit(direction))) {\n        direction = 0;\n    }", "    }", "travel-held"),
    ("    } else if (!(load(handler + kDown) & bit(direction))) {\n        direction = 0;\n    }", "    } else if (!(load(handler + kDown) & bit(direction))) {\n    }", "travel-held"),
    ("        next = now + kNext;", "        next += kNext;", "travel-held"),
    ("        again = true;\n", "", "travel-held"),
    ("        again = true;\n        store(handler + kPressed, direction);\n", "        again = true;\n", "travel-held"),
    ("    if (!menu_travel::enabled()) {\n        game_original_gui_event(context);\n        return;\n    }\n    const std::uint32_t handler",
     "    const std::uint32_t handler", "travel-off"),
    ("return enabled() && !again;", "return !again;", "travel-off"),
    ("return enabled() && !again;", "return enabled();", "travel-rows"),
    ("kRow{0x50, 0x60}", "kRow{0x50, 0x6C}", "travel-rows"),
    ("kPageRow{0x5C, 0x6C}", "kPageRow{0x50, 0x6C}", "travel-rows"),
    ("kClosed = 0x9E;", "kClosed = 0xAA;", "travel-rows"),
    ("return right ? 0xFFFFFFFF : words(menu, row);", "return right ? 0 : words(menu, row);", "travel-rows"),
    ("return right ? 0xFFFFFFFF : words(menu, row);", "return right ? 0xFFFFFFFF : words(menu, row) - 1;", "travel-rows"),
    ("    if (!menu_travel::turns()) {\n        original(context);\n        return;\n    }\n    const ppu_context before", "    const ppu_context before", "travel-off"),
    ("    if (static_cast<std::uint32_t>(context->gpr[3])) return;\n", "", "travel-rows"),
    ("    *context = before;\n", "", "travel-rows"),
    ("    original(context);\n    guest::complete_calls(context);\n    if (static_cast<std::uint32_t>(context->gpr[3])) return;", "    original(context);\n    if (static_cast<std::uint32_t>(context->gpr[3])) return;", "travel-rows"),
    ("    store(menu + row.chosen, chosen);", "    ;", "travel-rows"),
    ("    if (event == kRight || event == kLeft) step(context, kPageRow,", "    if (true) step(context, kPageRow,", "travel-rows"),
    ("step(context, kPageRow, event == kRight,", "step(context, kPageRow, event == kLeft,", "travel-rows"),
    ("step(context, kRow, false,", "step(context, kRow, true,", "travel-rows"),
    ("    if (!menu_travel::turns() || (!right && event != kLeft)", "    if ((!right && event != kLeft)", "travel-rows"),
    (" || (!right && event != kLeft) || !menu", " || !menu", "travel-rows"),
    (" || load(state + kSetupWaits) != kNoWait", "", "travel-rows"),
    (" || type == kMusicVolume || type == kSoundVolume", " || type == kSoundVolume", "travel-rows"),
    (" || type == kMusicVolume || type == kSoundVolume", " || type == kMusicVolume", "travel-rows"),
    (" ||\n        vm_base[menu + kClosed]) {", ") {", "travel-rows"),
    ("chosen != (right ? words(menu, kRow) - 1 : 0)", "false", "travel-rows"),
    ("chosen != (right ? words(menu, kRow) - 1 : 0)", "true", "travel-rows"),
    ("    if (!options_pages_event(context, setup_step)) setup_step(context);", "    setup_step(context);", "travel-rows"),
    ("    if (!options_pages_event(context, setup_step)) setup_step(context);", "    options_pages_event(context, setup_step);", "travel-off"),
    ("options_pages_event(context, setup_step)", "options_pages_event(context, game_original_setup_event)", "travel-rows"),
)


def compiler():
    name = os.environ.get("MV_CLANG") or os.environ.get("CXX") or shutil.which("clang-cl" if os.name == "nt" else "c++")
    if not name:
        raise SystemExit("no C++ compiler: set MV_CLANG or CXX")
    return name, Path(name).name.lower() in {"cl", "cl.exe", "clang-cl", "clang-cl.exe"}


def run(command, folder):
    done = subprocess.run(command, cwd=folder, capture_output=True, text=True)
    if done.returncode:
        raise SystemExit(f"build failed\n{done.stdout}{done.stderr}")


def build(folder, source, headers, strict=True):
    name, windows = compiler()
    (folder / "src/motorstorm").mkdir(parents=True)
    (folder / "ppu_recomp.h").write_text(RECOMP, encoding="utf-8", newline="\n")
    for path, text in {SOURCE: source, **headers}.items():
        (folder / path.relative_to(ROOT)).write_text(text, encoding="utf-8", newline="\n")
    files, target = [str(FIXTURE), str(folder / SOURCE.relative_to(ROOT))], folder / "travel.exe"
    if windows:
        command = [name, "/nologo", "/std:c++17", "/O1", "/EHsc", "/D_CRT_SECURE_NO_WARNINGS", "/DMENU_TRAVEL_CHECK", f"/I{folder}", f"/I{folder / 'src'}"]
        for number, file in enumerate(files):
            files[number] = str(folder / f"{number}.obj")
            run([*command, "/c", file, f"/Fo{files[number]}"], folder)
        run([name, "/nologo", *files, f"/Fe:{target}"], folder)
    else:
        run([name, "-std=c++17", "-O1", *(["-Wall", "-Wextra", "-Werror"] if strict else ["-w"]), "-DMENU_TRAVEL_CHECK", f"-I{folder}", f"-I{folder / 'src'}",
             *files, "-o", str(target)], folder)
    return target


def passes(target, state):
    environment = {key: text for key, text in os.environ.items() if key != "MS_MENU_TRAVEL"}
    if state != "travel-off":
        environment["MS_MENU_TRAVEL"] = "1"
    try:
        done = subprocess.run([str(target), state], env=environment, capture_output=True, text=True, timeout=60)
    except subprocess.TimeoutExpired:
        return False, "no end"
    return done.returncode == 0 and "menu travel: passed" in done.stdout, done.stdout + done.stderr


def check_lines():
    text = SOURCE.read_text(encoding="utf-8")
    for contract in binding.MENU_TRAVEL:
        if f"void {contract.native}(ppu_context* context)" not in text or f"void {contract.original}(ppu_context*);" not in text:
            raise SystemExit(f"{contract.symbol} is not connected")
    if len(re.findall(r"^void motorstorm_\w+\(", text, re.M)) != len(binding.MENU_TRAVEL):
        raise SystemExit("a function of the module has no binding")
    if (ROOT / "src/motorstorm/native_world.cmake").read_text(encoding="utf-8").count("/menu_travel.cpp") != 1:
        raise SystemExit("the module is not in the build")
    if len(re.findall(r"selected\.extend\([^\n]*\*MENU_TRAVEL", (ROOT / "scripts/native_game_binding.py").read_text(encoding="utf-8"))) != 1:
        raise SystemExit("no build selects the bindings")
    launcher = (ROOT / "scripts/run.py").read_text(encoding="utf-8")
    for part in ("    require_menu_travel(args.menu_travel,os.environ,admitted['build_identity'])\n", "'--menu-travel',choices=('0','1'),default='0'", "env.pop('MS_MENU_TRAVEL',None)", "if args.menu_travel=='1':env['MS_MENU_TRAVEL']='1'",
                 "if 'MS_MENU_TRAVEL' in env:record['environment']['MS_MENU_TRAVEL']=env['MS_MENU_TRAVEL']"):
        if launcher.count(part) != 1:
            raise SystemExit(f"scripts/run.py: {part!r} is missing")
    print(f"{len(binding.MENU_TRAVEL)} functions connected")


def check_launcher():
    """--menu-travel 1 needs a program with the five bindings, and a wrong value of the environment ends the launcher."""
    import run
    entries = [{"symbol": contract.symbol, "reference_body_sha256": contract.body_sha256} for contract in binding.MENU_TRAVEL]
    complete = {"native_world_binding": {"bindings": entries}}
    lacking = [{}, {"native_world_binding": None}, {"native_world_binding": {"bindings": None}}]
    for number in range(len(entries)):
        lacking.append({"native_world_binding": {"bindings": entries[:number] + entries[number + 1:]}})
        lacking.append({"native_world_binding": {"bindings": [{**entry, "reference_body_sha256": "0"} if entry is entries[number] else entry for entry in entries]}})
    for option, inherited, identity, good in (
            ("1", {}, complete, True), ("0", {}, lacking[0], True), ("0", {"MS_MENU_TRAVEL": "1"}, lacking[0], True), ("1", {"MS_MENU_TRAVEL": "0"}, complete, True),
            ("0", {"MS_MENU_TRAVEL": ""}, lacking[0], True), ("1", {"MS_MENU_TRAVEL": "2"}, complete, False), ("0", {"MS_MENU_TRAVEL": "on"}, complete, False),
            *(("1", {}, identity, False) for identity in lacking)):
        try:
            run.require_menu_travel(option, inherited, identity)
            accepted = True
        except SystemExit as stop:
            accepted = False
            if "no process launched" not in str(stop) or ("MS_MENU_TRAVEL" if good is False and identity is complete else "--menu-travel") not in str(stop):
                raise SystemExit(f"the launcher gives another reason: {stop}")
        if accepted != good:
            raise SystemExit(f"the launcher is wrong with --menu-travel {option}, {inherited}, {identity}")
    print(f"launcher: {len(lacking)} programs without the bindings refused")


def main():
    check_lines()
    check_launcher()
    source, headers = SOURCE.read_text(encoding="utf-8"), {path: path.read_text(encoding="utf-8") for path in HEADERS}
    with tempfile.TemporaryDirectory(prefix="menu-travel-") as folder:
        folder = Path(folder)
        target = build(folder / "good", source, headers)
        for state in STATES:
            good, output = passes(target, state)
            if not good:
                raise SystemExit(f"{state}: failed\n{output}")
            print(f"{state}: passed")
        for number, (old, new, state) in enumerate(MUTANTS):
            if source.count(old) != 1:
                raise SystemExit(f"mutant {number}: {old!r} occurs {source.count(old)} times")
            # A line less can leave a function without a use: no warnings here.
            if passes(build(folder / f"m{number}", source.replace(old, new), headers, strict=False), state)[0]:
                raise SystemExit(f"mutant {number} passed: {old!r}")
        print(f"{len(MUTANTS)} broken versions fail")


if __name__ == "__main__":
    main()
