"""Check PC OPTIONS, QUIT TO DESKTOP and WRECKREATION in the main menu (MS_PC_OPTIONS, MS_WRECKREATION, src/pc_options.cpp, src/motorstorm/pc_options_menu.cpp)

An authored main menu with the memory layout of the game goes through the new word: open, choose
values, back, leave with the options open, and the other menus of the game. The second word asks
first, and only YES closes the window. WRECKREATION is a word behind the first one, so the numbers of
the words of the game move; its pages have a check of their own. The settings part reads
and writes its file; a switch of the launcher wins over the file and never gets into it. Each mutant changes one line, and
the check must fail with it. No game runs and no game file is read.

Run: python scripts/check_pc_options.py
"""

import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest.mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import native_game_binding as binding  # noqa: E402

MENU = ROOT / "src/motorstorm/pc_options_menu.cpp"
OPTIONS = ROOT / "src/pc_options.cpp"
HEADER = ROOT / "src/pc_options.h"
SHARED = tuple(ROOT / name for name in ("src/wreckreation.h", "src/motorstorm/guest_call.h", "src/motorstorm/wreckreation_menu.h", "src/motorstorm/menu_travel.h"))
CALL = SHARED[1]
FIXTURE = ROOT / "scripts/fixtures/pc_options.cpp"
RECOMP = """// Stand-in for the generated ppu_recomp.h.
#pragma once
#include <cstdint>
struct ppu_context { std::uint64_t gpr[32]; std::uint64_t lr; };
"""
SWITCHES = ("MS_PC_OPTIONS", "RSX_VSYNC", "GCM_FLIP_LIMIT_FPS", "RSX_RES_SCALE", "RSX_SHADOW_SCALE", "RSX_POST_AA",
            "RSX_DISPLAY_MODE", "RSX_ASPECT", "MS_HUD_PLACE")
OLD_FILE = "vsync=0\r\ntextures=4\nfps_limit=120\nfps_limit=77\nresolution=1.5\naspect_ratio=21:9\nhud=edges\nnothing\n"
# name, content of the file before the start, switches of the launcher
STATES = {
    "off": (None, {}),
    "menu": (None, {}),
    "file": (OLD_FILE, {}),
    "file-ratio": ("resolution=10/9\n", {}),
    "launcher": ("vsync=1\nfps_limit=60\n", {"RSX_VSYNC": "0", "GCM_FLIP_LIMIT_FPS": "100", "RSX_RES_SCALE": "1.25"}),
    "launcher-limit": ("vsync=1\nfps_limit=60\n", {"RSX_VSYNC": "0", "GCM_FLIP_LIMIT_FPS": "100", "RSX_RES_SCALE": "1.25"}),
    "read-only": (None, {}),
    "question": (None, {}),
    "wreckreation": (None, {}),
    "wreckreation-only": (None, {}),
    "blocked": ("vsync=1\nfps_limit=60\n# the player\n", {}),
}
MUTANTS = (  # file, original, replacement, state that must fail
    (OPTIONS, "if (given && *given) chosen[i] = find(kOptions[i], given);", "if (0) ;", "launcher"),
    (OPTIONS, "        else set_variable(kOptions[i].variable, kOptions[i].values[chosen[i]]);\n", "", "menu"),
    (OPTIONS, "if (index >= 0) chosen[i] = index;", "if (true) chosen[i] = index;", "file"),
    (OPTIONS, "    read_file();\n", "", "file"),
    (OPTIONS, "    std::memcpy(saved, chosen, sizeof saved);\n", "", "launcher"),
    (OPTIONS, "values[saved[i]]", "values[chosen[i] < 0 ? 0 : chosen[i]]", "launcher"),
    (OPTIONS, "values[saved[i]]", "values[chosen[i] < 0 ? 0 : chosen[i]]", "launcher-limit"),
    (OPTIONS, "saved[option] = chosen[option] =", "chosen[option] =", "menu"),
    (OPTIONS, "    write_file();\n", "", "menu"),
    (OPTIONS, "if (good && choice_file::replace(fresh.c_str(), file.c_str())) return;", "if (good) return;", "menu"),
    (OPTIONS, "if (good && choice_file::replace(fresh.c_str(), file.c_str())) return;", "if (choice_file::replace(fresh.c_str(), file.c_str()) || good) return;", "blocked"),
    (OPTIONS, "    std::remove(fresh.c_str());\n", "", "blocked"),
    (OPTIONS, "if (!o.apply(o.values[index])) continue;", "", "menu"),
    (OPTIONS, "o.apply(o.values[index])", "o.apply(o.names[index])", "menu"),
    (OPTIONS, "if (!o.apply(o.values[index])) continue;", "o.apply(o.values[index]);", "launcher"),
    (OPTIONS, "if (!o.apply(o.values[index])) continue;", "if (!o.apply(o.values[index])) return;", "launcher"),
    (OPTIONS, "        if (index == chosen[option]) return;\n", "", "launcher"),
    (OPTIONS, "return rsx_d3d12_set_shadow_scale(value)", "return rsx_d3d12_set_res_scale(value)", "menu"),
    (OPTIONS, "% o.count", "% 3", "menu"),
    (OPTIONS, ": given ? given : \"\"", ": \"\"", "launcher"),
    (OPTIONS, "    if (!enabled()) return;\n", "", "off"),
    (OPTIONS, "    rsx_d3d12_allow_vsync_change();\n", "", "menu"),
    (OPTIONS, "    rsx_d3d12_allow_window_change();\n", "", "menu"),
    (OPTIONS, "return rsx_d3d12_set_display_mode(value)", "return rsx_d3d12_set_aspect(value)", "menu"),
    (OPTIONS, "hud_place::choose(value); return true;", "(void)value; return true;", "menu"),
    (MENU, "    if (!pc_options::enabled()) return;\n", "", "wreckreation-only"),
    (MENU, "    page.options = items(menu);\n", "    page.options = 3;\n", "menu"),
    (MENU, "    page.quit = page.options + 1;\n", "    page.quit = page.options;\n", "question"),
    (MENU, "    if (load(state + kChoice) != kNoChoice) {", "    if (0) {", "menu"),
    (MENU, "    if (!page.state || state != page.state) {\n        game_original_menu_handle_event", "    if (!page.state) {\n        game_original_menu_handle_event", "menu"),
    (MENU, "event != kAccept || (selected != page.options && selected != page.quit)", "event != kAccept", "menu"),
    (MENU, "event != kAccept || (selected != page.options && selected != page.quit)", "(selected != page.options && selected != page.quit)", "menu"),
    (MENU, "event != kAccept || (selected != page.options && selected != page.quit)", "event != kAccept || selected != page.options", "question"),
    (MENU, "        play(context, kSoundAccept);\n        open(context, menu, ", "        open(context, menu, ", "menu"),
    (MENU, "selected == page.options ? kOptions : kQuestion", "kOptions", "question"),
    (MENU, "page.open == kQuestion && selected == (event == kLeft ? kNo : kYes)", "false", "question"),
    (MENU, "selected == (event == kLeft ? kNo : kYes)", "selected == kNo", "question"),
    (MENU, "selected == (event == kLeft ? kNo : kYes)", "event == kLeft", "question"),
    (MENU, "page.open == kQuestion && selected == (event", "selected == (event", "menu"),
    (MENU, "if (!at_end || menu_travel::turns()) {", "if (true) {", "question"),
    (MENU, "if (!at_end || menu_travel::turns()) {", "if (!at_end) {", "question"),
    (MENU, "            if (at_end) context->gpr[4] = event == kLeft ? kRight : kLeft;\n", "", "question"),
    (MENU, "which == kOptions ? 0 : kNo", "0", "question"),
    (MENU, "which == kOptions ? 0 : kNo", "which == kOptions ? 0 : kYes", "question"),
    (MENU, "page.open == kQuestion && selected == kYes", "page.open == kQuestion", "question"),
    (MENU, "page.open == kQuestion && selected == kYes", "page.open == kQuestion && selected == kNo", "question"),
    (MENU, "        pc_options::quit();\n", "", "question"),
    (MENU, "event == kBack || (event == kAccept && page.open == kQuestion)", "event == kBack", "question"),
    (MENU, "event == kBack || (event == kAccept && page.open == kQuestion)", "event == kAccept && page.open == kQuestion", "question"),
    (OPTIONS, "    rsx_d3d12_close_window();\n", "", "question"),
    (MENU, "    page.released = false;\n", "", "question"),
    (MENU, "!(load(client + kDown) & kChoosing)", "!(load(client + kDown) & 0xF000)", "question"),
    (MENU, "!(load(client + kDown) & kChoosing)", "!(load(client + kDown) & 0x0040)", "question"),
    (MENU, "!(load(client + kDown) & kChoosing)", "!load(client + kDown)", "question"),
    (MENU, "if (!client || !(load", "if (client && !(load", "question"),
    (MENU, "page.open == kQuestion && !page.released && event != kBack", "page.open == kQuestion && !page.released", "question"),
    (MENU, "        play(context, kSoundBack);\n", "", "menu"),
    (MENU, "if (page.open && page.state ==", "if (0 && page.state ==", "menu"),
    (MENU, "    page.state = 0;\n    page.open = kGame;\n", "", "menu"),
    (MENU, "        pc_options::next(selected);\n", "", "menu"),
    (MENU, "{menu, selected, option_text(selected).c_str()}", "{menu, option_text(selected).c_str(), selected}", "menu"),
    (MENU, "    context->gpr[3] = kNothing;", "    ;", "menu"),
    (MENU, "page.open == kOptions ? page.options : page.quit", "page.quit", "menu"),
    (MENU, "page.open == kOptions ? page.options : page.quit", "page.options", "question"),
    (MENU, "    call(context, func_00596958, {menu});\n", "", "menu"),
    (MENU, "        if (!w.help.empty())", "        if (0)", "menu"),
    (MENU, "        std::memcpy(vm_base + load(menu + kItemsEnd) - kItemBytes + kItemFlags, w.flags, sizeof w.flags);\n", "", "menu"),
    (CALL, "room > 15 ? load(inside) : inside", "inside", "menu"),
    (CALL, "    c.gpr[1] = frame;\n", "", "menu"),
    (CALL, "            c.gpr[reg] = frame + kText;\n", "            c.gpr[reg] = frame;\n", "menu"),
    (CALL, "    function(&c);\n    complete_calls(&c);\n", "    function(&c);\n", "menu"),
    (CALL, "    const KeepActive keep;\n", "", "menu"),
    (CALL, "{ g_active_ctx = active_; }", "{ g_active_ctx = nullptr; }", "menu"),
    (CALL, "frame = above - kFrame;", "frame = above + 0x20;", "menu"),
    (MENU, "    if (old) store(old + kSelection, ", "    if (0) store(old + kSelection, ", "menu"),
    (MENU, "    if (old) show(context, menu, selection);\n", "", "menu"),
    (MENU, "std::min(selection, page.game - 1)", "selection", "menu"),
    # WRECKREATION
    (MENU, "wreckreation::enabled() && selection > kWreckreation", "false", "wreckreation"),
    (MENU, "selection > kWreckreation) --selection;", "selection > 0) --selection;", "wreckreation"),
    (MENU, "        wreckreation_back_in_menu(context);\n", "", "wreckreation"),
    (MENU, "            wreckreation_leave_menu();\n", "", "wreckreation"),
    (MENU, "    if (wreckreation::enabled() && selected == kWreckreation) return;   //", "    //", "wreckreation"),
    (MENU, "    const Counted counted(menu, selected);\n    game_original_main_menu_accept(context);\n", "    game_original_main_menu_accept(context);\n", "wreckreation"),
    (MENU, "    game_original_main_menu_accept(context);\n    guest::complete_calls(context);\n}", "    game_original_main_menu_accept(context);\n}", "wreckreation"),
    (MENU, "    if (!page.state || state != page.state) {\n        game_original_main_menu_accept(context);", "    if (true) {\n        game_original_main_menu_accept(context);", "wreckreation"),
    (MENU, "            context->gpr[3] = kWreckreationMode;\n", "", "wreckreation"),
    (MENU, "selected == kWreckreation && load(state + kChoice) == kNoChoice", "selected == kWreckreation", "wreckreation"),
    (MENU, "selected == kWreckreation && load(state + kChoice) == kNoChoice", "load(state + kChoice) == kNoChoice", "wreckreation"),
    (MENU, "    ~Counted() { store(place, static_cast<std::uint32_t>(selection)); }\n", "", "wreckreation"),
    (MENU, "        const Counted counted(menu, selected);\n        game_original_menu_handle_event", "        game_original_menu_handle_event", "wreckreation"),
    (MENU, "    vm_base[item(menu, kOnline + 1) + kItemUsable] = vm_base[item(menu, kOnline) + kItemUsable];\n", "", "wreckreation"),
    (MENU, "    vm_base[item(menu, kWreckreation) + kItemUsable] = 1;\n", "", "wreckreation"),
    (MENU, "!wreckreation::enabled() || page.state != state) return;", "!wreckreation::enabled()) return;", "wreckreation"),
    (MENU, "!wreckreation::enabled() || page.state != state) return;", "page.state != state) return;", "menu"),
    (MENU, "        fill(context, menu, row, selection);\n", "        fill(context, menu, row, 0);\n", "wreckreation-only"),
    (MENU, "{\"WRECKREATION\", \"\", {0, 0, 1}}", "{\"WRECKREATION\", \"\", {0, 0, 0}}", "wreckreation"),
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
    for path in SHARED:
        (folder / path.relative_to(ROOT)).write_text(path.read_text(encoding="utf-8"), encoding="utf-8", newline="\n")
    for path, text in texts.items():
        (folder / path.relative_to(ROOT)).write_text(text, encoding="utf-8", newline="\n")
    files = [str(FIXTURE), str(folder / OPTIONS.relative_to(ROOT)), str(folder / MENU.relative_to(ROOT))]
    target = folder / "options.exe"
    if windows:
        command = [name, "/nologo", "/std:c++17", "/O1", "/EHsc", "/D_CRT_SECURE_NO_WARNINGS", f"/I{folder}", f"/I{folder / 'src'}", f"/I{ROOT / 'src'}"]
        for number, file in enumerate(files):   # one object each: two files have the same name
            files[number] = str(folder / f"{number}.obj")
            run([*command, "/c", file, f"/Fo{files[number]}"], folder)
        run([name, "/nologo", *files, f"/Fe:{target}"], folder)
    else:
        warnings = ["-Wall", "-Wextra", "-Werror"] if strict else ["-w"]
        command = [name, "-std=c++17", "-O1", *warnings, "-DPC_OPTIONS_CHECK", f"-I{folder}", f"-I{folder / 'src'}", f"-I{ROOT / 'src'}"]
        for number, file in enumerate(files):
            files[number] = str(folder / f"{number}.o")
            run([*command, "-c", file, "-o", files[number]], folder)
        run([name, *files, "-o", str(target)], folder)
    return target


def passes(target, state):
    content, switches = STATES[state]
    folder = target.parent / f"run-{state}"
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir()
    file = folder / ("missing/options.txt" if state == "read-only" else "options.txt")
    if content is not None:
        file.write_bytes(content.encode())
    environment = {key: text for key, text in os.environ.items() if key not in SWITCHES}
    if state not in ("off", "wreckreation-only"):
        environment["MS_PC_OPTIONS"] = str(file)
    done = subprocess.run([str(target), state, str(file)], env={**environment, **switches}, capture_output=True, text=True,
                          timeout=60)
    good = done.returncode == 0 and "pc options: passed" in done.stdout
    if good and state in ("read-only", "blocked"):
        good = "cannot write" in done.stderr
    if good and state == "file":
        good = "fps_limit=77 is not a choice" in done.stderr
    return good, done.stdout + done.stderr


def check_lines():
    text = MENU.read_text(encoding="utf-8")
    for contract in binding.PC_OPTIONS:
        if f"void {contract.native}(ppu_context* context)" not in text or f"void {contract.original}(ppu_context*);" not in text:
            raise SystemExit(f"{MENU.name}: {contract.symbol} is not connected")
    if len(re.findall(r"^void motorstorm_\w+\(", text, re.M)) != len(binding.PC_OPTIONS):
        raise SystemExit("a function of the module has no binding")
    if (ROOT / "src/motorstorm/native_world.cmake").read_text(encoding="utf-8").count("/pc_options_menu.cpp") != 1 \
            or (ROOT / "CMakeLists.txt").read_text(encoding="utf-8").count("src/pc_options.cpp") != 1:
        raise SystemExit("a module is not in the build")
    main = (ROOT / "src/main.cpp").read_text(encoding="utf-8")
    body = main[main.index("int main(int argc, char** argv)"):]
    if body.count("pc_options::load();") != 1 or body.index("pc_options::load();") > body.index("alloc_guest_vm()"):
        raise SystemExit("the settings are not read at the start")
    print(f"{len(binding.PC_OPTIONS)} functions connected")


def check_launcher():
    """--pc-options 1 needs a program with the menu, and a switch of the command line wins, also --fps-limit 0."""
    import check_runtime_profile as profiles
    import run as launcher
    entries = [{"symbol": contract.symbol, "reference_body_sha256": contract.body_sha256} for contract in binding.PC_OPTIONS]

    def launch(bindings, *options, inherited=None):
        made = profiles.ExecutionProfileTests("test_flip_default")
        made.setUp()
        try:
            if bindings is not None:
                made.record.update(native_world_binding={"bindings": bindings})
                made.save_record()
            with unittest.mock.patch.dict(os.environ, inherited or {}):
                return made.launch(*options)[1]
        finally:
            made.doCleanups()

    on = ("--pc-options", "1")
    for options, inherited, limit, sync in (
            (on, {}, None, None), (on, {"GCM_FLIP_LIMIT_FPS": "60", "RSX_VSYNC": "0"}, None, None), ((*on, "--fps-limit", "0"), {}, "0", None),
            ((*on, "--fps-limit", "90", "--vsync", "0"), {}, "90", "0"), ((), {"MS_PC_OPTIONS": "x"}, None, "1"), (("--fps-limit", "0"), {}, None, "1")):
        environment = launch(entries, *options, inherited=inherited)
        got = environment.get("GCM_FLIP_LIMIT_FPS"), environment.get("RSX_VSYNC"), "MS_PC_OPTIONS" in environment
        if got != (limit, sync, options[:2] == on):
            raise SystemExit(f"the launcher gives {got} with {options}")
    lacking = [None, [], *(entries[:number] + entries[number + 1:] for number in range(len(entries))),
               [{**entry, "reference_body_sha256": "0"} for entry in entries]]
    for bindings in lacking:
        try:
            launch(bindings, *on)
        except SystemExit as stop:
            if "--pc-options 1 requires" not in str(stop) or "no process launched" not in str(stop):
                raise SystemExit(f"the launcher gives another reason: {stop}")
        else:
            raise SystemExit(f"the launcher starts a program without the menu: {bindings}")
    both = entries + [{"symbol": contract.symbol, "reference_body_sha256": contract.body_sha256} for contract in (*binding.WRECKREATION, binding.GHOST_TURN)]
    launch(both, "--wreckreation", "1")
    for bindings in (None, [], entries, both[len(entries):], *(both[:number] + both[number + 1:] for number in range(len(both)))):
        try:
            launch(bindings, "--wreckreation", "1")
        except SystemExit as stop:
            if "--wreckreation 1 requires" not in str(stop) or "no process launched" not in str(stop):
                raise SystemExit(f"the launcher gives another reason: {stop}")
        else:
            raise SystemExit(f"the launcher starts a program without WRECKREATION: {bindings}")
    launcher.require_bindings("--anything 1", (), {})
    try:
        launch(entries, *on, "--headless")
    except SystemExit as stop:
        if "--headless cannot be combined with --pc-options 1" not in str(stop):
            raise
    else:
        raise SystemExit("the launcher starts PC OPTIONS without a window")
    for place in ("", "middle", "edges"):
        launch(entries, *on, inherited={"MS_HUD_PLACE": place})
    for place in ("left", "EDGES", "edges "):
        try:
            launch(entries, inherited={"MS_HUD_PLACE": place})
        except SystemExit as stop:
            if "MS_HUD_PLACE must be middle or edges" not in str(stop):
                raise
        else:
            raise SystemExit(f"the launcher takes MS_HUD_PLACE={place}")
    print(f"launcher: {len(lacking)} programs without the menu refused")


def main():
    check_lines()
    check_launcher()
    texts = {path: path.read_text(encoding="utf-8") for path in (MENU, OPTIONS, HEADER, CALL)}
    with tempfile.TemporaryDirectory(prefix="pc-options-") as folder:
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
