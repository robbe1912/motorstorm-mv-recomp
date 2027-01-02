"""Check the options page and the race of WRECKREATION (MS_WRECKREATION, src/motorstorm/wreckreation_page.cpp, wreckreation_race.cpp)

An authored game with the memory layout of the real one goes through the page: each option, the list of
classes, the vehicle page and its choice, START RACE with and without a vehicle, and the way back. The
race setup asks for its description and its grid as the game does. Outside of this mode, and without the
switch, each function is the one of the game. Each mutant changes one line, and the check must fail with
it. No game runs and no game file is read. The word in the main menu is part of check_pc_options.py, the
rules between the options are part of check_wreckreation.py.

Run: python scripts/check_wreckreation_pages.py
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

PAGE = ROOT / "src/motorstorm/wreckreation_page.cpp"
RACE = ROOT / "src/motorstorm/wreckreation_race.cpp"
CORE = ROOT / "src/wreckreation.cpp"
CALL = ROOT / "src/motorstorm/guest_call.h"
HEADERS = (ROOT / "src/wreckreation.h", ROOT / "src/choice_file.h", ROOT / "src/motorstorm/wreckreation_menu.h")
FIXTURE = ROOT / "scripts/fixtures/wreckreation_pages.cpp"
RECOMP = """// Stand-in for the generated ppu_recomp.h.
#pragma once
#include <cstdint>
struct ppu_context { std::uint64_t gpr[32]; std::uint64_t lr; };
"""
STATES = ("pages-off", "pages-options", "pages-panel", "pages-classes", "pages-vehicle", "pages-race", "pages-throw", "pages-catch-up", "pages-festival")
MUTANTS = (  # file, original, replacement, state that must fail
    # the page
    (PAGE, "    if (!wreckreation::enabled()) {\n        game_original_wreck_menu_items(context);\n        return;\n    }\n", "", "pages-off"),
    (PAGE, "    if (wreckreation::enabled()) page.pressed = static_cast<int>(context->gpr[4]);\n    else game_", "    game_", "pages-options"),
    (PAGE, "if (!wreckreation::enabled() || !row) {", "if (!row) {", "pages-off"),
    (PAGE, "        game_original_wreck_page_event(context);   // the back button leads to the main menu\n", "", "pages-options"),
    (PAGE, "    } else if (event != kAccept) {", "    } else {", "pages-options"),
    (PAGE, " && kEntries[selected].option >= 0) {", ") {", "pages-options"),
    (PAGE, "event == kUp ? 1 : -1, false", "event == kUp ? -1 : 1, false", "pages-options"),
    (PAGE, "event == kUp ? 1 : -1, false", "event == kUp ? 1 : -1, true", "pages-options"),
    (PAGE, "change(context, row, option, 1, true);", "change(context, row, option, 1, false);", "pages-options"),
    (PAGE, "if (!changed || !around) play(", "if (true) play(", "pages-options"),
    (PAGE, "changed ? kSoundMove : kSoundNo", "kSoundMove", "pages-options"),
    (PAGE, "    if (changed) show_values(context, row);", "    ;", "pages-options"),
    (PAGE, "for (int i = 0; i < kCount; ++i) call(context, func_002EA218,", "for (int i = 0; i < 4; ++i) call(context, func_002EA218,", "pages-options"),
    (PAGE, "    page.pressed = -1;\n    page.back = false;\n    if (page.choosing) {", "    page.back = false;\n    if (page.choosing) {", "pages-options"),
    (PAGE, "w.catch_up ? kTextOn : kTextOff", "w.catch_up ? kTextOff : kTextOn", "pages-options"),
    (PAGE, "    if (!missing) return game_text(context, kTextAllClasses);\n", "", "pages-options"),
    (PAGE, "if (page.classes) page.back = true;\n    else game_", "game_", "pages-classes"),
    (PAGE, "if (page.classes) page.back = true;\n    else game_", "if (true) page.back = true;\n    else game_", "pages-options"),
    (PAGE, "    page.classes = false;\n    for (const Entry& e : kEntries)", "    for (const Entry& e : kEntries)", "pages-classes"),
    (PAGE, "        if (allowed) call(context, func_002E6B74, {row, i, 0});\n", "", "pages-classes"),
    (PAGE, "func_002E6B74, {row, i, 0}", "func_002E6B74, {row, i, 1}", "pages-classes"),
    (PAGE, "        if (!wreckreation::known(i)) call(context, func_002E6C0C, {row, i, 1});\n", "", "pages-classes"),
    (PAGE, "else show_classes(context, row, pressed);", "else show_classes(context, row, 0);", "pages-classes"),
    (PAGE, "if (pressed >= 0 && !wreckreation::toggle(pressed)) play(context, kSoundNo);", "if (pressed >= 0) wreckreation::toggle(pressed);", "pages-classes"),
    (PAGE, "        call(context, func_002EAE34, {row});\n        show_classes(context, row, 0);", "        show_classes(context, row, 0);", "pages-classes"),
    (PAGE, "            call(context, func_002EAE34, {row});\n            if (back)", "            if (back)", "pages-classes"),
    (PAGE, "show_options(context, row, entry(kClassList));", "show_options(context, row, 0);", "pages-classes"),
    (PAGE, "    if (page.choosing) {", "    if (true) {", "pages-vehicle"),
    (PAGE, "    if (page.choosing) {", "    if (0) {", "pages-vehicle"),
    (PAGE, "        page.choosing = false;\n", "", "pages-vehicle"),
    (PAGE, "    page.choosing = page.back = false;\n", "    page.back = false;\n", "pages-vehicle"),
    (PAGE, "kPlayerVehicle));\n        show_values(context, row);\n", "kPlayerVehicle));\n", "pages-vehicle"),
    (PAGE, "    call(context, func_003571F0, {load(kOrganiser), w.vehicle.c_str()});\n", "", "pages-vehicle"),
    (PAGE, "if (w.classes >> i & 1) call(context, func_002E34C4,", "call(context, func_002E34C4,", "pages-vehicle"),
    (PAGE, "    store(params + kAfterCancel, kOptionsPage);\n", "", "pages-vehicle"),
    (PAGE, "    store(params + kAfterChoice, kOptionsPage);\n", "", "pages-vehicle"),
    (PAGE, "        play(context, kSoundNo);\n        open_vehicles(context);\n", "        play(context, kSoundNo);\n", "pages-race"),
    # the panel
    (PAGE, "    if (!wreckreation::enabled() || load(pages + kPageShown) != ", "    if (load(pages + kPageShown) != ", "pages-off"),
    (PAGE, "    if (!wreckreation::enabled() || load(pages + kPageShown) != static_cast<std::uint32_t>(kOptionsPage)) return;", "    if (!wreckreation::enabled()) return;", "pages-panel"),
    (PAGE, "    if (row) draw_panel(", "    draw_panel(", "pages-panel"),
    (PAGE, "load(load(load(pages + kWidgets)))", "load(load(pages + kWidgets))", "pages-panel"),
    (PAGE, "option == kLines[i].option || option == kLines[i].second ?", "option == kLines[i].option ?", "pages-panel"),
    (PAGE, "page.classes ? static_cast<int>(kClassList) : selected", "selected", "pages-panel"),
    (PAGE, "{\"RIVALS\", wreckreation::kLeast, wreckreation::kMost}", "{\"RIVALS\", wreckreation::kLeast, wreckreation::kLeast}", "pages-panel"),
    (PAGE, " && value(context, kLines[i].second) != page.values[i]) page.values[i] +=", ") page.values[i] +=", "pages-panel"),
    (PAGE, "    if (!page.classes) for (int i = 0; i < kCount; ++i)", "    for (int i = 0; i < kCount && i < 7; ++i)", "pages-panel"),
    (PAGE, "    if (!(missing & (missing - 1)))", "    if (0)", "pages-panel"),
    (PAGE, "    if (!(missing & (missing - 1)))", "    if (true)", "pages-panel"),
    (PAGE, "    show_values(context, row);\n    call(context, func_002E61B0, {row, cursor});\n}\n\n// The texts", "    call(context, func_002E61B0, {row, cursor});\n}\n\n// The texts", "pages-panel"),
    (PAGE, "for (const int shadow : {2, 0})", "for (const int shadow : {0, 2})", "pages-panel"),
    (PAGE, "position = guest::room(context), paint = position + 8", "position = guest::room(context), paint = position + 4", "pages-panel"),
    (PAGE, "box = guest::room(context), paint = box + 16", "box = guest::room(context), paint = box + 12", "pages-panel"),
    # the race
    (RACE, "    if (!wreckreation::vehicle_fits() ||\n        !call(", "    if (!call(", "pages-race"),
    (RACE, "    store(organiser + kOwnRace + kInfoLaps, static_cast<std::uint32_t>(w.laps));\n", "", "pages-race"),
    (RACE, "vm_base + organiser + kOwnRace, vm_base + ticket + kInfo, kInfoBytes", "vm_base + organiser + kOwnRace, vm_base + ticket, kInfoBytes", "pages-race"),
    (RACE, "std::strcmp(guest::chars(load(ticket + kInfo + kInfoSky)), w.sky)) ticket", "false) ticket", "pages-race"),
    (RACE, "    call(context, func_003571F0, {organiser, w.vehicle.c_str()});\n    std::memcpy", "    std::memcpy", "pages-race"),
    (RACE, "        const Setup setup;\n", "", "pages-race"),
    (RACE, "    ~Setup() { setting_up = false; }\n", "", "pages-throw"),
    (RACE, "    ~Setup() { setting_up = false; }\n", "", "pages-race"),
    (RACE, "load(kStates) - kStatesInside + kLoadState", "load(kStates) + kLoadState", "pages-race"),
    (RACE, "    store(params + 8, kOptionsPage);\n", "", "pages-race"),
    (RACE, "    store(params, kParamsTable);\n", "", "pages-race"),
    (RACE, "    grid.push_back(player);\n", "    grid.insert(grid.begin(), player);\n", "pages-race"),
    (RACE, "    grid.clear();\n", "", "pages-race"),
    (RACE, "        store(organiser + kGrid + 8 * i + 4, 0);\n", "", "pages-race"),
    (RACE, "count = i + 1;", "count = i;", "pages-race"),
    (RACE, "    if (ours() && guest::string(path) ==", "    if (guest::string(path) ==", "pages-off"),
    (RACE, "    if (ours() && guest::string(path) ==", "    if (guest::string(path) ==", "pages-race"),
    (RACE, 'guest::string(path) == "data\\\\events\\\\00.rac"', "true", "pages-race"),
    (RACE, "wreckreation::enabled() && organiser && pages && load(organiser + kMode) == kWreckreationMode &&", "wreckreation::enabled() && organiser && pages &&", "pages-race"),
    (RACE, "    call(context, func_00031BA8, {kPictureOfPages, kPictureOfFestival, 0, -1});\n", "", "pages-race"),
    (RACE, "    call(context, func_00031BA8, {kPictureOfFestival, kPictureOfPages, 0, -1});\n", "", "pages-race"),
    (RACE, "    game_original_loading_picture(context);\n    guest::complete_calls(context);\n", "    game_original_loading_picture(context);\n", "pages-race"),
    (RACE, "    if (wreckreation::enabled() && load(organiser + kMode) == kWreckreationMode && pages &&", "    if (load(organiser + kMode) == kWreckreationMode && pages &&", "pages-off"),
    (RACE, "    if (wreckreation::enabled() && load(organiser + kMode) == kWreckreationMode && pages &&", "    if (wreckreation::enabled() && pages &&", "pages-vehicle"),
    (RACE, "load(pages + kPageShown) == static_cast<std::uint32_t>(kVehiclePage)", "true", "pages-vehicle"),
    (RACE, "if (wreckreation::catch_up() || !ours()) {", "if (wreckreation::catch_up()) {", "pages-catch-up"),
    (RACE, "if (wreckreation::catch_up() || !ours()) {", "if (!ours()) {", "pages-catch-up"),
    (RACE, "    store(state + kTopSpeed, speed);\n", "", "pages-catch-up"),
    (RACE, "    store(state + kAhead, 0);\n", "", "pages-catch-up"),
    (RACE, "    store(boost, 0x3F800000);", "    ;", "pages-catch-up"),
    (RACE, "    if (vm_base[state + kCatchesUp]) call(", "    call(", "pages-catch-up"),
    (RACE, "    if (vm_base[state + kCatchesUp]) call(", "    if (0) call(", "pages-catch-up"),
    (RACE, "    if (!static_cast<std::uint32_t>(context->gpr[3])) return;", "    ;", "pages-catch-up"),
    (RACE, "    call(context, func_003571F0, {organiser, festival.vehicle.c_str()});\n", "", "pages-festival"),
    (RACE, "    store(organiser + kTicket, festival.ticket);\n", "", "pages-festival"),
    (RACE, "    store(organiser + kPlayerClass, festival.player_class);\n", "", "pages-festival"),
    (RACE, "    festival.held = false;\n", "", "pages-festival"),
    (RACE, "    if (!festival.held) return;\n", "", "pages-festival"),
    # the call
    (CALL, "std::min<std::size_t>(std::strlen(argument.text), kFrame - kText - 1)", "std::strlen(argument.text)", "pages-options"),
    (CALL, "kFrame = 0x300, kRoom = 0x80", "kFrame = 0x300, kRoom = 0x40", "pages-vehicle"),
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


def build(folder, texts, strict=True):
    name, windows = compiler()
    (folder / "src/motorstorm").mkdir(parents=True)
    (folder / "ppu_recomp.h").write_text(RECOMP, encoding="utf-8", newline="\n")
    for path, text in texts.items():
        (folder / path.relative_to(ROOT)).write_text(text, encoding="utf-8", newline="\n")
    files = [str(FIXTURE), *(str(folder / path.relative_to(ROOT)) for path in (PAGE, RACE, CORE))]
    target = folder / "pages.exe"
    if windows:
        command = [name, "/nologo", "/std:c++17", "/O1", "/EHsc", "/D_CRT_SECURE_NO_WARNINGS", f"/I{folder}", f"/I{folder / 'src'}"]
        for number, file in enumerate(files):
            files[number] = str(folder / f"{number}.obj")
            run([*command, "/c", file, f"/Fo{files[number]}"], folder)
        run([name, "/nologo", *files, f"/Fe:{target}"], folder)
    else:
        command = [name, "-std=c++17", "-O1", *(["-Wall", "-Wextra", "-Werror"] if strict else ["-w"]), f"-I{folder}", f"-I{folder / 'src'}"]
        for number, file in enumerate(files):
            files[number] = str(folder / f"{number}.o")
            run([*command, "-c", file, "-o", files[number]], folder)
        run([name, *files, "-o", str(target)], folder)
    return target


def passes(target, state):
    folder = target.parent / f"run-{state}"
    folder.mkdir()
    environment = {key: text for key, text in os.environ.items() if key not in ("MS_WRECKREATION", "WRECK_THROW")}
    if state != "pages-off":
        environment["MS_WRECKREATION"] = str(folder / "wreckreation.txt")
    if state == "pages-throw":
        environment["WRECK_THROW"] = "1"
    try:
        done = subprocess.run([str(target), state, str(folder / "wreckreation.txt")], env=environment, capture_output=True, text=True, timeout=60)
    except subprocess.TimeoutExpired:
        return False, "no end"
    return done.returncode == 0 and "wreckreation: passed" in done.stdout, done.stdout + done.stderr


def check_lines():
    text = PAGE.read_text(encoding="utf-8") + RACE.read_text(encoding="utf-8")
    for contract in binding.WRECKREATION:
        if f"void {contract.native}(ppu_context* context)" not in text or f"void {contract.original}(ppu_context*);" not in text:
            raise SystemExit(f"{contract.symbol} is not connected")
    if len(re.findall(r"^void motorstorm_\w+\(", text, re.M)) != len(binding.WRECKREATION):
        raise SystemExit("a function of the modules has no binding")
    cmake = (ROOT / "src/motorstorm/native_world.cmake").read_text(encoding="utf-8")
    if cmake.count("/wreckreation_page.cpp") != 1 or cmake.count("/wreckreation_race.cpp") != 1 \
            or (ROOT / "CMakeLists.txt").read_text(encoding="utf-8").count("src/wreckreation.cpp") != 1:
        raise SystemExit("a module is not in the build")
    main_text = (ROOT / "src/main.cpp").read_text(encoding="utf-8")
    if main_text[main_text.index("int main(int argc, char** argv)"):].count("wreckreation::load();") != 1:
        raise SystemExit("the choices are not read at the start")
    print(f"{len(binding.WRECKREATION)} functions connected")


def main():
    check_lines()
    texts = {path: path.read_text(encoding="utf-8") for path in (PAGE, RACE, CORE, CALL, *HEADERS)}
    with tempfile.TemporaryDirectory(prefix="wreckreation-pages-") as folder:
        folder = Path(folder)
        target = build(folder / "good", texts)
        for state in STATES:
            good, output = passes(target, state)
            if not good:
                raise SystemExit(f"{state}: failed\n{output}")
            print(f"{state}: passed")
        for number, (path, old, new, state) in enumerate(MUTANTS):
            if texts[path].count(old) != 1:
                raise SystemExit(f"mutant {number}: {old!r} occurs {texts[path].count(old)} times")
            # A line less can leave a function without a use: no warnings here.
            target = build(folder / f"m{number}", {**texts, path: texts[path].replace(old, new)}, strict=False)
            if passes(target, state)[0]:
                raise SystemExit(f"mutant {number} passed: {old!r}")
        print(f"{len(MUTANTS)} mutants fail")
    return 0


if __name__ == "__main__":
    sys.exit(main())
