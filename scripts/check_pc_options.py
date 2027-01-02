"""Check SETTINGS, QUIT GAME and WRECKREATION in the main menu (MS_PC_OPTIONS, MS_WRECKREATION, src/pc_options.cpp, src/motorstorm/pc_options_menu.cpp, src/motorstorm/options_pages.cpp)

An authored main menu with the memory layout of the game goes through its words: SETTINGS, which is the SETUP of the
game, stands in front of EXTRAS, and the game still gets the events of its own order. QUIT GAME asks first, and only
YES closes the window. WRECKREATION is a word behind the first one, so the numbers of the words of the game move; its
pages have a check of their own. The authored pages of SETUP open the rows of the options: a choice of two changes in
its place, the others have a row of values, and the words of the game still act. The settings part reads and writes its
file; a switch of the launcher wins over the file and never gets into it. The frame limit holds the menus at 60 or more. Each mutant changes one line, and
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
PAGES = ROOT / "src/motorstorm/options_pages.cpp"
OPTIONS = ROOT / "src/pc_options.cpp"
HEADER = ROOT / "src/pc_options.h"
SHARED = tuple(ROOT / name for name in ("src/wreckreation.h", "src/motorstorm/guest_call.h", "src/motorstorm/wreckreation_menu.h", "src/motorstorm/menu_travel.h", "src/motorstorm/options_pages.h",
                                    "src/motorstorm/hud_place.h", "src/motorstorm/camera_motion.h", "src/motorstorm/shadow_switch.h", "src/motorstorm/shadow_distance.h"))
CALL = SHARED[1]
FIXTURE = ROOT / "scripts/fixtures/pc_options.cpp"
RECOMP = """// Stand-in for the generated ppu_recomp.h.
#pragma once
#include <cstdint>
struct ppu_context { std::uint64_t gpr[32]; std::uint64_t lr; };
"""
SWITCHES = ("MS_PC_OPTIONS", "RSX_VSYNC", "GCM_FLIP_LIMIT_FPS", "RSX_RES_SCALE", "RSX_SHADOW_SCALE", "MS_SHADOW_DISTANCE", "RSX_ANISO", "RSX_POST_AA",
            "RSX_DISPLAY_MODE", "RSX_ASPECT", "MS_HUD_PLACE", "MS_MOTION_BLUR", "MS_SCREEN_SHAKE",
            "PAD_DEADZONE_LEFT", "PAD_DEADZONE_RIGHT", "AUDIO_OUTPUT")
OLD_FILE = "vsync=0\r\ntextures=4\nfps_limit=120\nfps_limit=77\nresolution=1.5\naspect_ratio=21:9\nhud=edges\nmotion_blur=0\ntexture_filter=8\nshadow_distance=400\ndeadzone_left=40\noutput=id-1\nnothing\n"
LAUNCHER = ("vsync=1\nfps_limit=60\noutput=id-1\n", {"RSX_VSYNC": "0", "GCM_FLIP_LIMIT_FPS": "100", "RSX_RES_SCALE": "1.25",
                                                      "MS_HUD_PLACE": "nowhere", "AUDIO_OUTPUT": "other"})
# name, content of the file before the start, switches of the launcher
STATES = {
    "off": (None, {}),
    "menu": (None, {}),
    "options": (None, {}),
    "limit": ("fps_limit=30\n", {}),
    "pages": (None, {}),
    "file": (OLD_FILE, {}),
    "launcher": LAUNCHER,
    "launcher-limit": LAUNCHER,
    "file-ratio": ("resolution=10/9\n", {}),
    "read-only": (None, {}),
    "question": (None, {}),
    "wreckreation": (None, {}),
    "wreckreation-only": (None, {}),
    "blocked": ("vsync=1\nfps_limit=60\n# the player\n", {}),
}
MUTANTS = (  # file, original, replacement, state that must fail
    (OPTIONS, "if (given && *given) chosen[i] = find(kOptions[i], given);", "if (0) ;", "launcher"),
    (OPTIONS, "        else set_variable(kOptions[i].variable, kOptions[i].values[chosen[i]]);\n", "", "options"),
    (OPTIONS, "if (index >= 0) chosen[i] = index;", "if (true) chosen[i] = index;", "file"),
    (OPTIONS, "    read_file();\n", "", "file"),
    (OPTIONS, "    std::memcpy(saved, chosen, sizeof saved);\n", "", "launcher"),
    (OPTIONS, "values[saved[i]]", "values[chosen[i] < 0 ? 0 : chosen[i]]", "launcher"),
    (OPTIONS, "values[saved[i]]", "values[chosen[i] < 0 ? 0 : chosen[i]]", "launcher-limit"),
    (OPTIONS, "saved[i] = chosen[i] = value;", "chosen[i] = value;", "options"),
    (OPTIONS, "saved[i] = chosen[i] = value;", "saved[i] = value;", "options"),
    (OPTIONS, "    write_file();\n", "", "options"),
    (OPTIONS, "if (!kOptions[i].apply(kOptions[i].values[value])) {", "if (false) {", "options"),
    (OPTIONS, "kOptions[i].apply(kOptions[i].values[value])", "kOptions[i].apply(kOptions[i].names[value])", "options"),
    (OPTIONS, "if (!kOptions[i].apply(kOptions[i].values[value])) {", "if (kOptions[i].apply(kOptions[i].values[value]), false) {", "launcher"),
    (OPTIONS, "return rsx_d3d12_set_anisotropy(value)", "return rsx_d3d12_set_shadow_scale(value)", "options"),
    (OPTIONS, "if (rsx_d3d12_set_shadow_scale(value)) return false;", "if (rsx_d3d12_set_res_scale(value)) return false;", "options"),
    (OPTIONS, "if (rsx_d3d12_set_shadow_scale(value)) return false;", "(void)rsx_d3d12_set_shadow_scale;", "options"),
    (OPTIONS, "shadow_switch::choose(value);", "", "options"),
    (OPTIONS, "kShadowNames, kShadowValues, 4, 1,", "kShadowNames, kShadowValues, 4, 0,", "options"),
    (OPTIONS, "cellPad_set_stick_deadzone(1, ", "cellPad_set_stick_deadzone(0, ", "options"),
    (OPTIONS, ": given ? given : \"\"", ": \"\"", "launcher"),
    (OPTIONS, "    if (!enabled()) return;\n    rsx_d3d12_allow_vsync_change();\n", "    rsx_d3d12_allow_vsync_change();\n", "off"),
    (OPTIONS, "    rsx_d3d12_allow_vsync_change();\n", "", "options"),
    (OPTIONS, "    rsx_d3d12_allow_window_change();\n", "", "options"),
    (OPTIONS, "return rsx_d3d12_set_display_mode(value)", "return rsx_d3d12_set_aspect(value)", "options"),
    (OPTIONS, "hud_place::choose(value); return true;", "(void)value; return true;", "options"),
    (OPTIONS, "camera_motion::blur.choose(value); return true;", "camera_motion::shake.choose(value); return true;", "options"),
    (OPTIONS, "camera_motion::shake.choose(value); return true;", "(void)value; return true;", "options"),
    (OPTIONS, "shadow_distance::choose(value);", "(void)value;", "options"),
    (OPTIONS, "kOptions[i].page == page && option-- == 0", "option-- == 0", "options"),
    (OPTIONS, "kOptions[place(page, option)].count == 2", "false", "options"),
    (OPTIONS, "    rsx_d3d12_close_window();\n", "", "question"),
    # FPS LIMIT
    (OPTIONS, "limit && !racing ? std::max(limit, kMenus) : limit", "limit", "limit"),
    (OPTIONS, "limit && !racing ? std::max(limit, kMenus) : limit", "!racing ? std::max(limit, kMenus) : limit", "limit"),
    (OPTIONS, "limit && !racing ? std::max(limit, kMenus) : limit", "limit ? std::max(limit, kMenus) : limit", "limit"),
    (OPTIONS, "limit && !racing ? std::max(limit, kMenus) : limit", "limit && !racing ? kMenus : limit", "limit"),
    (OPTIONS, "    racing = there;\n", "", "limit"),
    (OPTIONS, "    racing = there;\n    hold_limit();\n", "    racing = there;\n", "limit"),
    (OPTIONS, "    if (!enabled()) return;\n    racing", "    racing", "off"),
    (OPTIONS, "std::atoi(std::getenv(\"GCM_FLIP_LIMIT_FPS\"))));\n    hold_limit();", "std::atoi(std::getenv(\"GCM_FLIP_LIMIT_FPS\"))));", "limit"),
    (OPTIONS, "         hold_limit();\n", "", "limit"),
    (MENU, "    pc_options::set_race(true);\n", "", "limit"),
    (MENU, "    pc_options::set_race(false);\n", "", "limit"),
    (MENU, "    game_original_race_made(context);\n", "", "limit"),
    (MENU, "    game_original_race_gone(context);\n", "", "limit"),
    # OUTPUT
    (OPTIONS, "        if (key == kOutputKey) output = value;\n", "", "file"),
    (OPTIONS, " && !std::getenv(kOutputVariable)) set_variable", ") set_variable", "launcher"),
    (OPTIONS, "    if (!output.empty() && !std::getenv(kOutputVariable)) set_variable(kOutputVariable, output.c_str());\n", "", "file"),
    (OPTIONS, "    if (good && !output.empty()) good", "    if (0) good", "pages"),
    (OPTIONS, "        cellAudio_choose_output(output.c_str());\n", "", "pages"),
    (OPTIONS, "value <= static_cast<int>(outputs.size()) ? outputs[value - 1].id", "value <= static_cast<int>(outputs.size()) ? outputs[value - 1].name", "pages"),
    (OPTIONS, "return static_cast<int>(i) + 1;", "return static_cast<int>(i);", "pages"),
    (OPTIONS, "*c >= ' ' && *c <= '~'", "*c", "pages"),
    (OPTIONS, "out.empty() ? \"DEVICE\" : out", "out", "pages"),
    (OPTIONS, "out.size() < 40", "true", "pages"),
    # The main menu
    (MENU, "    if (!pc_options::enabled() && !wreckreation::enabled()) return;\n    guest", "    guest", "off"),
    (MENU, "pc_options::enabled() && game.size() == kGameWords", "game.size() == kGameWords", "wreckreation-only"),
    (MENU, "        std::swap(row[kExtras], row[kSetup]);\n", "", "menu"),
    (MENU, "        std::swap(page.game[kExtras], page.game[kSetup]);\n", "", "menu"),
    (MENU, "        row[kExtras].text = \"SETTINGS\";\n", "", "menu"),
    (MENU, "    page.quit = pc_options::enabled() ? static_cast<int>(row.size()) : -1;", "    page.quit = 3;", "question"),
    (MENU, "        page.game.push_back(static_cast<int>(game.size()) - 1);\n", "", "menu"),
    (MENU, "{\"QUIT GAME\", \"\", {0, 0, 1}}", "{\"QUIT GAME\", \"\", {0, 0, 0}}", "menu"),
    (MENU, "? page.game[selection] : selection", "? selection : selection", "menu"),
    (MENU, "    if (load(state + kChoice) != kNoChoice) {", "    if (0) {", "menu"),
    (MENU, "    if (!page.state || state != page.state) {\n        game_original_menu_handle_event", "    if (!page.state) {\n        game_original_menu_handle_event", "question"),
    (MENU, "event != kAccept || selected != page.quit", "event != kAccept", "menu"),
    (MENU, "event != kAccept || selected != page.quit", "selected != page.quit", "menu"),
    (MENU, "        play(context, kSoundAccept);\n        ask(context, menu);", "        ask(context, menu);", "question"),
    (OPTIONS, "if (good && choice_file::replace(fresh.c_str(), file.c_str())) return;", "if (good) return;", "options"),
    (OPTIONS, "if (good && choice_file::replace(fresh.c_str(), file.c_str())) return;", "if (choice_file::replace(fresh.c_str(), file.c_str()) || good) return;", "blocked"),
    (OPTIONS, "    std::remove(fresh.c_str());\n", "", "blocked"),
    (MENU, "selected == (event == kLeft ? kNo : kYes)", "selected == kNo", "question"),
    (MENU, "selected == (event == kLeft ? kNo : kYes)", "event == kLeft", "question"),
    (MENU, "if (!at_end || menu_travel::turns()) {", "if (true) {", "question"),
    (MENU, "if (!at_end || menu_travel::turns()) {", "if (!at_end) {", "question"),
    (MENU, "            if (at_end) context->gpr[4] = event == kLeft ? kRight : kLeft;\n", "", "question"),
    (MENU, "    show(context, menu, kNo);\n", "    show(context, menu, 0);\n", "question"),
    (MENU, "    show(context, menu, kNo);\n", "    show(context, menu, kYes);\n", "question"),
    (MENU, "event == kAccept && selected == kYes", "event == kAccept", "question"),
    (MENU, "event == kAccept && selected == kYes", "event == kAccept && selected == kNo", "question"),
    (MENU, "        pc_options::quit();\n", "", "question"),
    (MENU, "event == kBack || event == kAccept", "event == kBack", "question"),
    (MENU, "event == kBack || event == kAccept", "event == kAccept", "question"),
    (MENU, "        play(context, kSoundBack);\n", "", "question"),
    (MENU, "if (page.open && page.state ==", "if (0 && page.state ==", "question"),
    (MENU, "    page.released = false;\n", "", "question"),
    (MENU, "!(load(client + kDown) & kChoosing)", "!(load(client + kDown) & 0xF000)", "question"),
    (MENU, "!(load(client + kDown) & kChoosing)", "!(load(client + kDown) & 0x0040)", "question"),
    (MENU, "!(load(client + kDown) & kChoosing)", "!load(client + kDown)", "question"),
    (MENU, "if (!client || !(load", "if (client && !(load", "question"),
    (MENU, "!page.released && event != kBack", "!page.released", "question"),
    (MENU, "    page.state = 0;\n    page.open = kGame;\n", "", "menu"),
    (MENU, "    context->gpr[3] = kNothing;", "    ;", "question"),
    (MENU, "    fill(context, menu, page.words, page.quit);", "    fill(context, menu, page.words, 0);", "question"),
    (MENU, "    call(context, func_00596958, {menu});\n", "", "menu"),
    (MENU, "        if (!w.help.empty())", "        if (0)", "menu"),
    (MENU, "        std::memcpy(vm_base + load(menu + kItemsEnd) - kItemBytes + kItemFlags, w.flags, sizeof w.flags);\n", "", "menu"),
    (MENU, "    if (old) store(old + kSelection, ", "    if (0) store(old + kSelection, ", "menu"),
    (CALL, "room > 15 ? load(inside) : inside", "inside", "menu"),
    (CALL, "    c.gpr[1] = frame;\n", "", "menu"),
    (CALL, "            c.gpr[reg] = frame + kText;\n", "            c.gpr[reg] = frame;\n", "menu"),
    (CALL, "    function(&c);\n    complete_calls(&c);\n", "    function(&c);\n", "menu"),
    (CALL, "    const KeepActive keep;\n", "", "menu"),
    (CALL, "{ g_active_ctx = active_; }", "{ g_active_ctx = nullptr; }", "menu"),
    (CALL, "frame = above - kFrame;", "frame = above + 0x20;", "menu"),
    # WRECKREATION
    (MENU, "        page.game.insert(page.game.begin() + kWreckreation, kOnline);\n", "", "wreckreation"),
    (MENU, "    if (wreckreation::enabled()) wreckreation_back_in_menu(context);\n", "", "wreckreation"),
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
    (MENU, "arranged(words(menu)), selection);", "arranged(words(menu)), 0);", "wreckreation-only"),
    (MENU, "{\"WRECKREATION\", \"\", {0, 0, 1}}", "{\"WRECKREATION\", \"\", {0, 0, 0}}", "wreckreation"),
    # The pages of SETTINGS
    (PAGES, "    if (!pc_options::enabled()) return;\n    page_filled(context, root, state);", "    page_filled(context, root, state);", "off"),
    (PAGES, "    if (!pc_options::enabled()) return;\n    page_filled(context, pages[1], state);", "    page_filled(context, pages[1], state);", "off"),
    (PAGES, "    if (!pc_options::enabled()) return;\n    page_filled(context, pages[2], state);", "    page_filled(context, pages[2], state);", "off"),
    (PAGES, "{0, pc_options::kAudio, 3, 1, 2}", "{0, pc_options::kAudio, 2, 1, 2}", "pages"),
    (PAGES, "{0, pc_options::kControls, 0, 2, 2}", "{0, pc_options::kControls, 0, 1, 2}", "pages"),
    (PAGES, "    page.state = state;\n    open = {};\n", "    page.state = state;\n", "pages"),
    (PAGES, " || load(state + kWaits) != kNoWait) return false;", ") return false;", "pages"),
    (PAGES, "p.state && p.state == state", "p.state", "pages"),
    (PAGES, "open.values ? open.values : open.list);\n            original", "open.list);\n            original", "pages"),
    (PAGES, "            const Lent lent(state, open.values ? open.values : open.list);\n", "", "pages"),
    (PAGES, "    ~Lent() { store(place, own); }\n", "    ~Lent() {}\n", "pages"),
    (PAGES, "            if (open.values) hide_values(context);\n            else hide_list(context);\n", "            hide_list(context);\n", "pages"),
    (PAGES, "        } else if (event == kBack) {\n            play(context, kSoundBack);\n", "        } else if (event == kBack) {\n", "pages"),
    (PAGES, "        context->gpr[3] = kNothing;\n        return true;\n    }\n", "        return true;\n    }\n", "pages"),
    (PAGES, "    if (event != kAccept || !row) return false;", "    if (!row) return false;", "pages"),
    (PAGES, "    if (chosen < page->first) return false;\n", "", "pages"),
    (PAGES, "static_cast<std::uint32_t>(chosen - page->count)", "static_cast<std::uint32_t>(chosen)", "pages"),
    (PAGES, "        store(row + kSelection, static_cast<std::uint32_t>(chosen));\n", "", "pages"),
    (PAGES, "    play(context, kSoundAccept);\n    if (page == &root) {", "    if (page == &root) {", "pages"),
    (PAGES, "    play(context, kSoundAccept);\n    if (open.values) {", "    if (open.values) {", "pages"),
    (PAGES, "\"PC%08X%d\", static_cast<unsigned>(state), level", "\"PC%08X%d\", static_cast<unsigned>(state), 0", "pages"),
    (PAGES, "\"PC%08X%d\", static_cast<unsigned>(state), level", "\"PC%08X%d\", 0u, level", "pages"),
    (PAGES, "    put_string(state + kStateGroup, group);\n", "", "pages"),
    (PAGES, "    std::memcpy(vm_base + state + kStateGroup, name, sizeof name);\n", "", "pages"),
    (PAGES, "o.state == state && o.level == level", "false", "pages"),
    (PAGES, "        call(context, func_0054E578, {state, level});\n", "", "pages"),
    (PAGES, "    store(row + kMiddle, load(own + kMiddle));\n", "", "pages"),
    (PAGES, "    store(row + kBetween, load(own + kBetween));\n", "", "pages"),
    (PAGES, "    if (mark) call(context, func_005903D4, {row, chosen, 1});\n", "", "pages"),
    (PAGES, "    if (mark) call(context, func_005903D4, {row, chosen, 1});\n", "    call(context, func_005903D4, {row, chosen, 1});\n", "pages"),
    (PAGES, "    call(context, func_0058F95C, {row, kActive});\n", "", "pages"),
    (PAGES, "    call(context, func_00596958, {row});\n", "", "pages"),
    (PAGES, "    call(context, func_0058F9DC, {row, chosen});\n", "", "pages"),
    (PAGES, "open.page->level + (open.list ? 1 : 0)", "open.page->level", "pages"),
    (PAGES, "    call(context, func_0058F95C, {below(), kBelow});\n", "", "pages"),
    (PAGES, "    call(context, func_0058F95C, {below(), kActive});\n", "", "pages"),
    (PAGES, "    call(context, func_00590220, {open.values});\n", "", "pages"),
    (PAGES, "    call(context, func_00590220, {open.list});\n", "", "pages"),
    (PAGES, "    if (!open.list) open.page = nullptr;\n", "", "pages"),
    (PAGES, "    if (!open.list) open.page = nullptr;\n", "    open.page = nullptr;\n", "pages"),
    (PAGES, "    call(context, func_0058F95C, {load(root.state + kRow), kBelow});\n", "", "pages"),
    (PAGES, "    call(context, func_0058F95C, {load(root.state + kRow), kActive});\n", "", "pages"),
    (PAGES, "1 - pc_options::current(root.options, option)", "1", "pages"),
    (PAGES, "        call(context, func_005978B0, {open.list, option, pc_options::word(root.options, option).c_str()});\n", "", "pages"),
    (PAGES, "        pc_options::choose(open.page->options, open.option, selection(open.values));\n", "", "pages"),
    (PAGES, "        if (o.state != state) continue;\n", "", "pages"),
    (PAGES, "        call(context, func_0057D50C, {manager, o.row + kGroup});\n", "", "pages"),
    (PAGES, "        call(context, func_00580FEC, {manager, o.row + kGroup});\n", "", "pages"),
    (PAGES, "{func_0057D340, func_005816DC}", "{func_0057D340}", "pages"),
    (PAGES, "        made.erase(made.begin() + static_cast<std::ptrdiff_t>(i));\n", "        ++i;\n", "pages"),
    (PAGES, "    for (Page& p : pages) if (p.state == state) p.state = 0;\n", "", "pages"),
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
    files = [str(FIXTURE), *(str(folder / path.relative_to(ROOT)) for path in (OPTIONS, MENU, PAGES))]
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
    text = MENU.read_text(encoding="utf-8") + PAGES.read_text(encoding="utf-8")
    for contract in binding.PC_OPTIONS:
        if f"void {contract.native}(ppu_context* context)" not in text or f"void {contract.original}(ppu_context*);" not in text:
            raise SystemExit(f"{contract.symbol} is not connected")
    if len(re.findall(r"^void motorstorm_\w+\(", text, re.M)) != len(binding.PC_OPTIONS):
        raise SystemExit("a function of the module has no binding")
    world = (ROOT / "src/motorstorm/native_world.cmake").read_text(encoding="utf-8")
    if world.count("/pc_options_menu.cpp") != 1 or world.count("/options_pages.cpp") != 1 or (ROOT / "CMakeLists.txt").read_text(encoding="utf-8").count("src/pc_options.cpp") != 1:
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
    texts = {path: path.read_text(encoding="utf-8") for path in (MENU, PAGES, OPTIONS, HEADER, CALL)}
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
