"""Check the options page and the race of WRECKREATION (MS_WRECKREATION, src/motorstorm/wreckreation_page.cpp, wreckreation_race.cpp)

An authored game with the memory layout of the real one goes through the page: each option, the list of
classes, the vehicle page and its choice, START RACE and TIME TRIAL with and without a vehicle, the ghosts with their pictures, sounds, shadows and effects, the pause menu of the
Time Trial, and the way back. The
race setup asks for its description and its grid as the game does. Outside of this mode, and without the
switch, each function is the one of the game. Each mutant changes one line, and the check must fail with
it. No game runs and no game file is read. The word in the main menu is part of check_pc_options.py, the
rules between the options are part of check_wreckreation.py.

Run: python scripts/check_wreckreation_pages.py
"""

import contextlib
import io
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

PAGE = ROOT / "src/motorstorm/wreckreation_page.cpp"
RACE = ROOT / "src/motorstorm/wreckreation_race.cpp"
PICTURES = ROOT / "src/motorstorm/wreckreation_pictures.cpp"
CORE = ROOT / "src/wreckreation.cpp"
CALL = ROOT / "src/motorstorm/guest_call.h"
CAMERA, BRUSHES = ROOT / "src/motorstorm/pause_camera.h", ROOT / "src/motorstorm/trial_brushes.h"
VOLUMES, EFFECTS = ROOT / "src/motorstorm/ghost_volumes.h", ROOT / "src/motorstorm/ghost_effects.h"
HEADERS = tuple(ROOT / name for name in ("src/wreckreation.h", "src/choice_file.h", "src/motorstorm/wreckreation_menu.h", "src/motorstorm/menu_travel.h", "src/motorstorm/hud_place.h",
                                    "src/motorstorm/pause_settings.h"))
FIXTURE = ROOT / "scripts/fixtures/wreckreation_pages.cpp"
RECOMP = """// Stand-in for the generated ppu_recomp.h.
#pragma once
#include <cstdint>
struct ppu_context { std::uint64_t gpr[32]; std::uint64_t lr; };
"""
STATES = ("pages-off", "pages-options", "pages-travel", "pages-panel", "pages-classes", "pages-vehicle", "pages-race", "pages-throw", "pages-trial", "pages-ghosts", "pages-pictures", "pages-quiet", "pages-sounds", "pages-question", "pages-catch-up", "pages-festival")
MUTANTS = (  # file, original, replacement, state that must fail
    # the page
    (PAGE, "    if (!wreckreation::enabled()) {\n        game_original_wreck_menu_items(context);\n        return;\n    }\n", "", "pages-off"),
    (PAGE, "    if (wreckreation::enabled()) page.pressed = static_cast<int>(context->gpr[4]);\n    else game_", "    game_", "pages-options"),
    (PAGE, "if (!wreckreation::enabled() || !row) {", "if (!row) {", "pages-off"),
    (PAGE, "        game_original_wreck_page_event(context);   // the back button leads to the main menu\n", "", "pages-options"),
    (PAGE, "    } else if (event != kAccept) {", "    } else {", "pages-options"),
    (PAGE, " && kEntries[selected].option >= 0) {", ") {", "pages-options"),
    (PAGE, "event == kUp ? 1 : -1, menu_travel::turns()", "event == kUp ? -1 : 1, menu_travel::turns()", "pages-options"),
    (PAGE, "event == kUp ? 1 : -1, menu_travel::turns()", "event == kUp ? 1 : -1, true", "pages-options"),
    (PAGE, "event == kUp ? 1 : -1, menu_travel::turns()", "event == kUp ? 1 : -1, false", "pages-travel"),
    (PAGE, "if (!menu_travel::held() || option != wreckreation::kCatchUp) {", "if (true) {", "pages-travel"),
    (PAGE, "if (!menu_travel::held() || option != wreckreation::kCatchUp) {", "if (!menu_travel::held()) {", "pages-travel"),
    (PAGE, "if (changed || !menu_travel::held()) play(", "if (true) play(", "pages-travel"),
    (PAGE, "if (changed || !menu_travel::held()) play(", "if (!menu_travel::held()) play(", "pages-travel"),
    (PAGE, "if (changed || !menu_travel::held()) play(", "if (changed) play(", "pages-options"),
    (PAGE, "change(context, row, option, 1, true)", "change(context, row, option, 1, false)", "pages-options"),
    (PAGE, "if (!change(context, row, option, 1, true)) play(", "change(context, row, option, 1, true); play(", "pages-options"),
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
    (RACE, "!trial && organiser && pages && load(organiser + kMode) == kWreckreationMode &&", "!trial && organiser && pages &&", "pages-race"),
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
    # the Time Trial
    (PAGE, "option == kStart ? wreckreation_start(context) : wreckreation_time_trial(context)", "wreckreation_start(context)", "pages-trial"),
    (PAGE, "option == kStart ? wreckreation_start(context) : wreckreation_time_trial(context)", "wreckreation_time_trial(context)", "pages-race"),
    (RACE, "    trial = true;\n", "", "pages-trial"),
    (RACE, "    trial = false;\n", "", "pages-trial"),
    (RACE, "    call(context, func_003571F0, {organiser, w.vehicle.c_str()});\n    const std::uint32_t page", "    const std::uint32_t page", "pages-trial"),
    (RACE, "    store(page + kTrialPages, pages);\n", "", "pages-trial"),
    (RACE, "load(kWorldNames + 4 * static_cast<std::uint32_t>(w.track))", "load(kWorldNames + 4)", "pages-trial"),
    (RACE, "store(page + kTrialSky, load(ticket + kInfo + kInfoSky));", "store(page + kTrialSky, load(load(organiser + kTickets) + kInfo + kInfoSky));", "pages-trial"),
    (RACE, "    store(load(pages + kNextParams) + 8, kOptionsPage);", "    ;", "pages-trial"),
    (RACE, "    for (int i = 0; i < kGhostCount; ++i) store(kGhosts", "    for (int i = 0; i < 0; ++i) store(kGhosts", "pages-trial"),
    (RACE, "kGhostCount = 7;", "kGhostCount = 6;", "pages-trial"),
    # its ghosts
    (RACE, "    if (!wreckreation::enabled() || !trial || !name || std::strcmp(guest::chars(name), \"GHOST\")) {", "    if (!name || std::strcmp(guest::chars(name), \"GHOST\")) {", "pages-ghosts"),
    (RACE, "    if (!wreckreation::enabled() || !trial || !name || std::strcmp(guest::chars(name), \"GHOST\")) {", "    if (!trial || !name) {", "pages-ghosts"),
    (RACE, "    if (ghost != kNoGhost && without_lap(vehicle)) {", "    if (ghost != kNoGhost) {", "pages-ghosts"),
    (RACE, "    if (ghost != kNoGhost && without_lap(vehicle)) {", "    if (without_lap(vehicle)) {", "pages-ghosts"),
    (RACE, "    if (ghost != kNoGhost && without_lap(vehicle)) {", "    if (0) {", "pages-ghosts"),
    (RACE, "    game_original_create_player(context);\n    guest::complete_calls(context);\n", "    game_original_create_player(context);\n", "pages-ghosts"),
    (RACE, "    ghost = kNoGhost;\n", "", "pages-ghosts"),
    (RACE, "    if (!wreckreation::enabled() || !trial) return;\n    guest::complete_calls(context);\n    hide_ghosts", "    guest::complete_calls(context);\n    hide_ghosts", "pages-ghosts"),
    (RACE, "    if (!wreckreation::enabled() || !trial) return;\n    guest::complete_calls(context);\n    hide_ghosts", "    if (!wreckreation::enabled() || !trial) return;\n    hide_ghosts", "pages-ghosts"),
    (RACE, "    if (!table || static_cast<std::int32_t>(track) < 0) return;\n", "", "pages-ghosts"),
    (RACE, "load(lap + kLapWay) && load(lap + kLapShown);", "load(lap + kLapWay);", "pages-ghosts"),
    (RACE, "load(lap + kLapWay) && load(lap + kLapShown);", "load(lap + kLapShown);", "pages-ghosts"),
    (RACE, "        bool drives = ghost_of(i) == kNoGhost;", "        bool drives = false;", "pages-ghosts"),
    (RACE, "drives || (shown[j] && ghost_of(j) == ghost_of(i));", "drives || (shown[j] && i == j);", "pages-ghosts"),
    (RACE, "        if (!drives) call(context, func_00306F24, {mode, i});\n", "", "pages-ghosts"),
    # its pictures
    (PICTURES, "    if (!wreckreation::enabled()) {\n        original(context);\n        return;\n    }\n", "", "pages-off"),
    (PICTURES, "    const hud_place::FlatAtEdges middle(false);   // the game draws the menu while it draws the lists\n", "", "pages-pictures"),
    (PICTURES, "motorstorm_trial_ghosts(ppu_context* context) {\n    const hud_place::FlatAtEdges middle(false);\n", "motorstorm_trial_ghosts(ppu_context* context) {\n", "pages-pictures"),
    (PICTURES, "            if (load(mode_ + kPictures[i].at) != kMissing) continue;\n", "", "pages-pictures"),
    (PICTURES, " if (lent_ >> i & 1) store(", " store(", "pages-pictures"),
    (PICTURES, "    ~Numbers() {\n        for", "    void back() {\n        for", "pages-pictures"),
    (PICTURES, "    original(context);\n    guest::complete_calls(context);\n", "    original(context);\n", "pages-pictures"),
    (PICTURES, "    if (picture >= kCount) {", "    if (picture == kCount) {", "pages-pictures"),
    (PICTURES, "    {0x54C, kBrush},", "    {0x53C, kBrush},", "pages-pictures"),
    (PICTURES, "y + height * 5 / 16", "y", "pages-pictures"),
    (PICTURES, "        paint.fill(left, top + size - line, size, line, 0xE884B8FF);\n", "", "pages-pictures"),
    (PICTURES, "for (int i = 0; i + line <= size;", "for (int i = 0; i + line <= size / 2;", "pages-pictures"),
    (PICTURES, "        store(paint, colour);", "        ;", "pages-pictures"),
    (PICTURES, "const int down = std::min(i, size / 3)", "const int down = 0", "pages-pictures"),
    (PICTURES, "const int down = std::min(i, size / 3)", "const int down = i", "pages-pictures"),
    # its quit question
    (PICTURES, "    if (!wreckreation::enabled()) {\n        game_original_trial_pause(context);\n        return;\n    }\n", "", "pages-off"),
    (PICTURES, "    const Covered covered(mode);\n", "", "pages-question"),
    (PICTURES, "if (open || asked == mode) *byte_ = 0;", "if (open) *byte_ = 0;", "pages-question"),
    (PICTURES, "if (open || asked == mode) *byte_ = 0;", "if (open || asked) *byte_ = 0;", "pages-question"),
    (PICTURES, "        asked = open ? mode : 0;\n", "        if (open) asked = mode;\n", "pages-question"),
    (PICTURES, "screen ? load(screen + kDisplayMode) : 0;", "load(screen + kDisplayMode);", "pages-question"),
    (PICTURES, "shows == kOpens || shows == kQuestion;", "shows == kOpens;", "pages-question"),
    (PICTURES, "shows == kOpens || shows == kQuestion;", "shows == kQuestion;", "pages-question"),
    (PICTURES, "shows == kOpens || shows == kQuestion;", "shows >= kOpens;", "pages-question"),
    (PICTURES, "~Covered() { *byte_ = was_; }", "~Covered() {}", "pages-question"),
    # its brushes and its sounds
    (PICTURES, "    {0x53C, kDarkBrush},", "    {0x53C, kBrush},", "pages-pictures"),
    (PICTURES, "    {0x540, kDarkBrush},", "", "pages-pictures"),
    (PICTURES, "in_menu && (kind == kBrush || kind == kDarkBrush)", "(kind == kBrush || kind == kDarkBrush)", "pages-pictures"),
    (PICTURES, "in_menu && (kind == kBrush || kind == kDarkBrush)", "false", "pages-pictures"),
    (PICTURES, "in_menu && (kind == kBrush || kind == kDarkBrush)", "in_menu && kind == kBrush", "pages-pictures"),
    (PICTURES, "trial_brushes::add(y + height / 2, kind == kBrush);", "trial_brushes::add(y, kind == kBrush);", "pages-pictures"),
    (PICTURES, "trial_brushes::add(y + height / 2, kind == kBrush);", "trial_brushes::add(y + height / 2, true);", "pages-pictures"),
    (PICTURES, "~Menu() { in_menu = false; trial_brushes::end(); }", "~Menu() { in_menu = false; }", "pages-pictures"),
    (PICTURES, "~Menu() { in_menu = false; trial_brushes::end(); }", "~Menu() { trial_brushes::end(); }", "pages-pictures"),
    (PICTURES, "Menu() { in_menu = true; trial_brushes::begin(); }", "Menu() { in_menu = true; }", "pages-sounds"),
    (BRUSHES, "line.chosen = line.chosen || chosen;", "line.chosen = chosen;", "pages-pictures"),
    (BRUSHES, "std::abs(line.y - y) < 8", "line.y == y", "pages-pictures"),
    (BRUSHES, "std::abs(line.y - y) < 8", "std::abs(line.y - y) < 16", "pages-pictures"),
    (PICTURES, "    if (vm_base[mode + kGhostList]) {", "    if (0) {", "pages-sounds"),
    (PICTURES, "kCrossButton | kSquareButton", "kCrossButton", "pages-sounds"),
    (PICTURES, "const Sounds sounds(context, mode, kCrossButton);", "const Sounds sounds(context, mode, kCrossButton | kSquareButton);", "pages-sounds"),
    (PICTURES, "        sounds.play();\n        return;\n", "        return;\n", "pages-sounds"),
    (PICTURES, "    if (!trial_brushes::lines.empty()) sounds.play();", "    sounds.play();", "pages-sounds"),
    (PICTURES, "    if (pause_settings::page_open()) {", "    if (false) {", "pages-sounds"),
    (PICTURES, "        pause_settings::draw_page(context, load(static_cast<std::uint32_t>(context->gpr[4])));\n", "", "pages-sounds"),
    (PICTURES, "    if (!trial_brushes::lines.empty()) pause_settings::draw_trial_word", "    pause_settings::draw_trial_word", "pages-sounds"),
    (PICTURES, "    if (!trial_brushes::lines.empty()) pause_settings::draw_trial_word(context, gui);\n", "", "pages-sounds"),
    (PICTURES, "chose_ ? kSoundAccept : kSoundMove", "kSoundMove", "pages-sounds"),
    (PICTURES, "audio && (chose_ || moved)", "chose_ || moved", "pages-sounds"),
    (PICTURES, "audio && (chose_ || moved)", "audio && chose_", "pages-sounds"),
    (PICTURES, "menu_ != load(kMenuCursor) || ", "", "pages-sounds"),
    (PICTURES, " || column_ != load(kListColumn)", "", "pages-sounds"),
    (PICTURES, " || row_ != load(kListRow)", "", "pages-sounds"),
    (PICTURES, "    const pause_camera::OutOfPicture out(context);\n    const std::uint32_t mode", "    const std::uint32_t mode", "pages-sounds"),
    (PICTURES, "    const pause_camera::OutOfPicture out(context);\n    with_numbers", "    with_numbers", "pages-sounds"),
    (CAMERA, "~OutOfPicture() { if (gui_) guest::store(gui_ + kAlpha, alpha_); }", "~OutOfPicture() {}", "pages-sounds"),
    (CAMERA, "camera && globals && ", "globals && ", "pages-sounds"),
    (CAMERA, "camera && globals && ", "camera && ", "pages-sounds"),
    (CAMERA, "vm_base[globals + kPaused] && ", "", "pages-sounds"),
    (CAMERA, "guest::load(camera + kOnlyScene) == 1 || ", "", "pages-sounds"),
    (CAMERA, "guest::load(camera + kOnlyScene) == 1", "guest::load(camera + kOnlyScene)", "pages-sounds"),
    (CAMERA, " || vm_base[camera + kInUse]", "", "pages-sounds"),
    # the ghosts in the picture
    (RACE, "    if (wreckreation::enabled()) know_ghosts(context);\n", "    know_ghosts(context);\n", "pages-off"),
    (RACE, "know_ghosts(context);\n    game_original_world_update(context);\n", "{}\n    game_original_world_update(context);\n    if (wreckreation::enabled()) know_ghosts(context);\n", "pages-quiet"),
    (RACE, "quiet_turn(ghost_effects::begin_turn(load(static_cast<std::uint32_t>(context->gpr[3]) + kEntity)))", "quiet_turn(false)", "pages-quiet"),
    (RACE, "ghost_effects::begin_turn(load(static_cast<std::uint32_t>(context->gpr[3]) + kEntity))", "ghost_effects::begin_turn(static_cast<std::uint32_t>(context->gpr[3]))", "pages-quiet"),
    (RACE, "    game_original_continual_effects(context);\n    guest::complete_calls(context);\n", "    game_original_continual_effects(context);\n", "pages-quiet"),
    (RACE, "i < count; ++i) {\n            const std::uint32_t from", "i < count && i < 119; ++i) {\n            const std::uint32_t from", "pages-quiet"),
    (RACE, "    if (!wreckreation::enabled() || !trial) {\n        game_original_render_world", "    if (0) {\n        game_original_render_world", "pages-off"),
    (RACE, "    if (!wreckreation::enabled() || !trial) {\n        game_original_render_world", "    if (!wreckreation::enabled()) {\n        game_original_render_world", "pages-quiet"),
    (RACE, "    const HiddenGhosts ghosts(context, static_cast<std::uint32_t>(context->gpr[3]));\n", "", "pages-quiet"),
    (RACE, "    game_original_render_world(context);\n    guest::complete_calls(context);\n", "    game_original_render_world(context);\n", "pages-quiet"),
    (RACE, "    ~HiddenGhosts() { hidden_count = 0; }\n", "", "pages-quiet"),
    (RACE, "if (number == kNoGhost || !is_ghost(number)) return false;", "if (number == kNoGhost) return false;", "pages-quiet"),
    (RACE, "!(load(vehicle + kVisibility) << 1)", "!load(vehicle + kVisibility)", "pages-quiet"),
    (RACE, "4 * (kFirstList + i)", "4 * i", "pages-quiet"),
    (RACE, "4 * load(view + kViewNumber)", "0", "pages-quiet"),
    (RACE, "parts == own + kSolidParts || ", "", "pages-quiet"),
    (RACE, " || parts == own + kClearParts", "", "pages-quiet"),
    # their shadows
    (RACE, "    if (!wreckreation::enabled() || !trial) {\n        game_original_shadow_list(context);\n        return;\n    }\n    const NoShadows none(load(static_cast<std::uint32_t>(context->gpr[3]) + kShadowRender));\n", "", "pages-quiet"),
    (RACE, "    game_original_shadow_list(context);\n    guest::complete_calls(context);\n", "    game_original_shadow_list(context);\n", "pages-quiet"),
    (RACE, "            if (!is_ghost_of_trial(number)) continue;\n", "", "pages-quiet"),
    (RACE, "    ~NoShadows() { for (const Taken& one : taken_) store(one.place, one.number); }\n", "", "pages-quiet"),
    (RACE, "= shape ? load(shape + kInstance) : 0;", "= 0;", "pages-quiet"),
    (RACE, "trial && vehicles && number != kNoGhost ? call(", "vehicles && number != kNoGhost ? call(", "pages-quiet"),
    (RACE, "                ghost_volumes::instances[rider++] = load(one + kCharacterInstance);", "                rider++;", "pages-quiet"),
    (RACE, "load(one + kCharacterVehicle)) != now.end())", "load(one + kCharacterVehicle)) == now.end())", "pages-quiet"),
    (RACE, "            if (one && std::find(now", "            if (std::find(now", "pages-quiet"),
    (RACE, "    while (rider < ghost_volumes::instances.size()) ghost_volumes::instances[rider++] = 0;\n", "", "pages-quiet"),
    (VOLUMES, "instance && one.load(", "one.load(", "pages-quiet"),
    (RACE, "            if (ghost_volumes::left_out(load(from))) continue;\n", "", "pages-quiet"),
    (RACE, "            if (to != from) std::memcpy(vm_base + to, vm_base + from, kEach);\n", "", "pages-quiet"),
    (RACE, "vm_base + from, kEach);", "vm_base + from, 4);", "pages-quiet"),
    (RACE, "        store(kVolumes + kCount, kept);\n", "", "pages-quiet"),
    # their boost and their sounds
    (RACE, "        vm_base[vehicle + kBoostsAtOnce] = 1;\n", "", "pages-quiet"),
    (RACE, "sounds.push_back(load(vehicle + kDrivenNumber));", "sounds.push_back(number);", "pages-quiet"),
    (RACE, "load(static_cast<std::uint32_t>(context->gpr[4])) + kFirstVehicle;", "load(static_cast<std::uint32_t>(context->gpr[4]));", "pages-quiet"),
    (RACE, "else if (first_of(quiet_engines, number)) call(", "else call(", "pages-quiet"),
    (RACE, "    else if (first_of(quiet_engines, number)) call(context, func_008B0D44, {system, number});\n", "", "pages-quiet"),
    (RACE, "else if (first_of(quiet_tyres, number)) call(", "else call(", "pages-quiet"),
    (RACE, "    else if (first_of(quiet_tyres, number)) call(context, func_0088E658, {system, number});\n", "", "pages-quiet"),
    (RACE, "        quiet_engines.clear();\n", "", "pages-quiet"),
    (RACE, "        quiet_tyres.clear();\n", "", "pages-quiet"),
    (RACE, "    if (now != known) {", "    if (true) {", "pages-quiet"),
    (RACE, "return trial && std::find(quiet.begin()", "return std::find(quiet.begin()", "pages-quiet"),
    # their effects
    (RACE, "    if (!wreckreation::enabled() || !trial) {\n        game_original_world_transforms(context);\n        return;\n    }\n    const NoEffects effects(context, static_cast<std::uint32_t>(context->gpr[3]));\n", "", "pages-quiet"),
    (RACE, "    game_original_world_transforms(context);\n    guest::complete_calls(context);\n", "    game_original_world_transforms(context);\n", "pages-quiet"),
    (RACE, "            vm_base[boosts] = 0;\n", "", "pages-quiet"),
    (RACE, "        dark = now;\n", "", "pages-quiet"),
    (RACE, "        for (const Boost& one : boosts_) vm_base[one.place] = one.value;\n", "", "pages-quiet"),
    (RACE, "        for (std::size_t i = 0; i < all_.size(); ++i) store(begin_ + 4 * static_cast<std::uint32_t>(i), all_[i]);\n", "", "pages-quiet"),
    (RACE, "        store(render_ + kEffectVehicles + 4, end_);\n", "", "pages-quiet"),
    (RACE, "!is_ghost_of_trial(number) || !call(context, func_00629048, {vehicles, number})", "!is_ghost_of_trial(number)", "pages-quiet"),
    (RACE, "if (!ghost_effects::turn_of_ghost || !trial) game_", "game_", "pages-quiet"),
    (RACE, "if (!ghost_effects::turn_of_ghost || !trial) game_", "if (!ghost_effects::turn_of_ghost) game_", "pages-off"),
    (RACE, "    if (!ghost_effects::stopped) game_original_effect(context);", "    game_original_effect(context);", "pages-quiet"),
    (RACE, "is_body_of_ghost(load(hit + kFirstBody)) || ", "", "pages-quiet"),
    (RACE, " || is_body_of_ghost(load(hit + kSecondBody))", "", "pages-quiet"),
    (RACE, "is_body_of_ghost(load(point + kFirstOfPoint)) || ", "", "pages-quiet"),
    (RACE, " || is_body_of_ghost(load(point + kSecondOfPoint))", "", "pages-quiet"),
    (RACE, "    game_original_hit_event(context);\n    guest::complete_calls(context);\n", "    game_original_hit_event(context);\n", "pages-quiet"),
    (RACE, "return type == kVehicleType && is_ghost_of_trial(number);", "return is_ghost_of_trial(number);", "pages-quiet"),
    (RACE, "if (key == kEntityKey) number", "number", "pages-quiet"),
    (RACE, "is_ghost_of_trial(load(static_cast<std::uint32_t>(context->gpr[3]) + kEntity))", "is_ghost_of_trial(load(static_cast<std::uint32_t>(context->gpr[3]) + kDrivenNumber))", "pages-quiet"),
    (EFFECTS, "~Quiet() { stopped -= on_; }", "~Quiet() {}", "pages-quiet"),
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
    files = [str(FIXTURE), *(str(folder / path.relative_to(ROOT)) for path in (PAGE, RACE, PICTURES, CORE))]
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
    text = "".join(path.read_text(encoding="utf-8") for path in (PAGE, RACE, PICTURES))
    hooks = (*binding.WRECKREATION, binding.GHOST_TURN)
    for contract in hooks:
        if f"void {contract.native}(ppu_context* context)" not in text or f"void {contract.original}(ppu_context*);" not in text:
            raise SystemExit(f"{contract.symbol} is not connected")
    if len(re.findall(r"^void motorstorm_\w+\(", text, re.M)) != len(hooks):
        raise SystemExit("a function of the modules has no binding")
    cmake = (ROOT / "src/motorstorm/native_world.cmake").read_text(encoding="utf-8")
    if cmake.count("/wreckreation_page.cpp") != 1 or cmake.count("/wreckreation_race.cpp") != 1 or cmake.count("/wreckreation_pictures.cpp") != 1 \
            or (ROOT / "CMakeLists.txt").read_text(encoding="utf-8").count("src/wreckreation.cpp") != 1:
        raise SystemExit("a module is not in the build")
    main_text = (ROOT / "src/main.cpp").read_text(encoding="utf-8")
    if main_text[main_text.index("int main(int argc, char** argv)"):].count("wreckreation::load();") != 1:
        raise SystemExit("the choices are not read at the start")
    rates = {contract.symbol: contract for contract in binding.CONSOLE_RATES}[binding.GHOST_TURN.symbol]
    if (rates.body_sha256, rates.original) != (binding.GHOST_TURN.body_sha256, binding.GHOST_TURN.original) or "ghost_effects::begin_turn(" not in (ROOT / "src/motorstorm/console_rates.cpp").read_text(encoding="utf-8"):
        raise SystemExit("the turn of a ghost differs between the builds with and without the frame time")
    for flags, there in ((["--menu-boot"], True), (["--menu-boot", "--frame-time"], False), (["--frame-time"], False)):
        taken = []
        argv = ["bind", "--generated", "a", "--output", "b", "--elf", "c", "--manifest", "d", *flags]
        with unittest.mock.patch.object(sys, "argv", argv), unittest.mock.patch.object(binding, "prepare", lambda *_, **given: taken.extend(given["contracts"]) or {"bindings": []}), contextlib.redirect_stdout(io.StringIO()):
            binding.main()
        if (binding.GHOST_TURN in taken) != there or (rates in taken) != ("--frame-time" in flags):
            raise SystemExit(f"the turn of a ghost is bound wrongly with {flags}")
    print(f"{len(hooks)} functions connected")


def main():
    check_lines()
    texts = {path: path.read_text(encoding="utf-8") for path in (PAGE, RACE, PICTURES, CORE, CALL, CAMERA, BRUSHES, VOLUMES, EFFECTS, *HEADERS)}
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
