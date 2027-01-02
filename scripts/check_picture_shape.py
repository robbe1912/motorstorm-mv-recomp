"""Check the picture with another shape than 16:9 in the game (RSX_ASPECT, src/motorstorm/picture_shape.cpp)

An authored flat layer goes through five functions of the module at five shapes: the camera gets the shape of the
picture; texts, boxes and videos keep their shape in the middle of a wider one; a box over the whole width stays whole;
the drawings into textures, and a narrower picture, stay as they are. Authored scenes go through the other two, on a
target that is upright and on one that lies on its side: what lies beside the 16:9 page is not drawn, what crosses its
edge is drawn whole, and a bar of one colour reaches the edges of the picture with each column drawn once. An authored
HUD (MS_HUD_PLACE, src/motorstorm/hud_place.h) goes through the last two: its parts stand on the page, or at their edges
of the picture. Each mutant changes one line, and the check must fail with it. With a lifted tree the bodies of the eleven
functions are compared with the ones that the module was written for. No game runs.

Run: python scripts/check_picture_shape.py [--generated <lifted tree>/ppu]
"""

import argparse
import hashlib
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

MODULE = ROOT / "src/motorstorm/picture_shape.cpp"
FIXTURE = ROOT / "scripts/fixtures/picture_shape.cpp"
RECOMP = """// Stand-in for the generated ppu_recomp.h.
#pragma once
#include <cstdint>
struct ppu_context { std::uint64_t gpr[32]; double fpr[32]; std::uint64_t lr; };
#define PPU_THREAD_LOCAL thread_local
"""
MUTANTS = (
    ("if (aspect > 0.0f) context->fpr[1] = aspect;", ";"),
    ("if (aspect > 0.0f) context->fpr[1] = aspect;", "context->fpr[1] = aspect;"),
    ("if (aspect > 0.0f) context->fpr[1] = aspect;", "if (aspect > kScreen) context->fpr[1] = aspect;"),
    ("aspect > kScreen ? kScreen / aspect : 1.0f", "aspect > 0.0f ? kScreen / aspect : 1.0f"),
    ("aspect > kScreen ? kScreen / aspect : 1.0f", "1.0f"),
    ("return manager && prim == load(manager + kCallbacksPrim);", "return prim == load(manager + kCallbacksPrim);"),
    ("return manager && prim == load(manager + kCallbacksPrim);", "return manager;"),
    ("part == 1.0f || whole_width || !of_interface(prim)", "part == 1.0f || !of_interface(prim)"),
    ("part == 1.0f || whole_width || !of_interface(prim)", "part == 1.0f || whole_width"),
    ("load_float(first) <= 0.0f && ", ""),
    (" && (load_float(last) + 1.0f) * load_float(prim + kPrimPixel) >= 1.0f", ""),
    ("(load_float(last) + 1.0f)", "load_float(last)"),
    ("    complete_calls(context);\n    whole_width = false;\n", "    whole_width = false;\n    complete_calls(context);\n"),
    ("    whole_width = false;\n", ""),
    ("if (part < 1.0f && of_interface(prim)) {", "if (part < 1.0f) {"),
    ("if (x > 0.0f || x + width < screen) {", "if (x > 0.0f) {"),
    ("if (x > 0.0f || x + width < screen) {", "if (true) {"),
    (" + screen * (1.0f - part) / 2.0f * (1.0f + side)", ""),
    ("            context->fpr[3] = width * part;\n", ""),
    ("store_float(corner[i], x[i] * part);", "store_float(corner[i], x[i]);"),
    ("    complete_calls(context);\n    for (int i = 0; i < 4; ++i) store_float(corner[i], x[i]);\n", "    for (int i = 0; i < 4; ++i) store_float(corner[i], x[i]);\n"),
    ("    for (int i = 0; i < 4; ++i) store_float(corner[i], x[i]);\n", ""),
    ("return to <= -1.0f || from >= 1.0f;", "return false;"),
    ("return to <= -1.0f || from >= 1.0f;", "return to <= -1.0f;"),
    ("return to <= -1.0f || from >= 1.0f;", "return from >= 1.0f;"),
    ("return to <= -1.0f || from >= 1.0f;", "return from <= -1.0f || to >= 1.0f;"),
    ("constexpr float kHalfPage = 0.28755433f * kScreen;", "constexpr float kHalfPage = 0.28755433f * 4.0f / 3.0f;"),
    ("        if (!(distance > 0.0f)) return false;\n", ""),
    ("    if (!camera) return false;\n", ""),
    ("(x - load_float(camera + kGuiEye))", "x"),
    ("float x = load_float(world + 0x30), z = load_float(world + 0x38);", "float x = load_float(world + 0x30), z = 0.0f;"),
    ("            z += value * load_float(world + 0x10 * i + 8);\n", ""),
    ("            x += value * load_float(world + 0x10 * i);\n", "            x += value * load_float(world + 4 * i);\n"),
    ("corner < 8", "corner < 1"),
    ("box = mesh ? load(mesh + kMeshBox) : 0;", "box = load(mesh + kMeshBox);"),
    ("        low[i] = centre - extent;\n        high[i] = centre + extent;\n", "        low[i] = -extent;\n        high[i] = extent;\n"),
    ("return from <= -1.0f && to >= 1.0f;", "return from <= -1.0f || to >= 1.0f;"),
    ("return technique && load(technique + kSamplers) == load(technique + kSamplersEnd);", "return technique != 0;"),
    ("return technique && load(technique + kSamplers) == load(technique + kSamplersEnd);", "return load(technique + kSamplers) == load(technique + kSamplersEnd);"),
    ("if (!reach.whole_page() || !one_colour(object)) {", "if (!one_colour(object)) {"),
    ("if (part == 1.0f || !object_on_page(object, reach)", "if (!object_on_page(object, reach)"),
    ("        // The game keeps the products of these matrices with the one of the object until another object comes.\n        for (int i = 0; i < 3; ++i) vm_base[system_ + kSystemWorldChanged + i] = 1;\n", ""),
    ("word_[0] = view_ + (turned ? kViewY : kViewX);", "word_[0] = view_ + kViewX;"),
    ("        for (int i = 0; i < 4; ++i) store(word_[i], before_[i]);\n", ""),
    ("        if (!std::uncaught_exceptions()) set();", "        "),
    ("        if (!std::uncaught_exceptions()) set();", "        set();"),
    ("        store_float(word_[3], (from + to) / 2.0f / half);\n", ""),
    ("        store_float(word_[3], (from + to) / 2.0f / half);\n", "        store_float(word_[3], -(from + to) / 2.0f / half);\n"),
    ("store_float(word_[2], load_float(view_ + kViewMatrix + 0x14) / (kScreen * half));", "store_float(word_[2], load_float(view_ + kViewMatrix) / half);"),
    ("        function(&c);\n        complete_calls(&c);\n", "        function(&c);\n"),
    ("            call(func_007BC87C, technique);\n            store(system_ + kSystemTechnique, 0);\n", ""),
    ("            store(system_ + kSystemTechnique, 0);\n", ""),
    ("        function(&c);\n        complete_calls(&c);\n        g_active_ctx = active;\n", "        function(&c);\n        complete_calls(&c);\n"),
    ("        game_original_scene_object(&c);\n        complete_calls(&c);\n        g_active_ctx = active;\n    };", "        game_original_scene_object(&c);\n        complete_calls(&c);\n    };"),
    ("        game_original_scene_object(&c);\n        complete_calls(&c);\n        g_active_ctx = active;\n    }\n", "        game_original_scene_object(&c);\n        complete_calls(&c);\n    }\n"),
    ("        c.gpr[1] = frame;\n", ""),
    ("    draw(0, side, -1.0f, -0.9f);", "    draw(0, side, -0.9f, -0.8f);"),
    ("    draw(0, side, -1.0f, -0.9f);", "    draw(0, side, -1.0f, -0.3f);"),
    ("    draw(columns - side, columns, 0.9f, 1.0f);\n", ""),
    ("    draw(side, columns - side, -edge, edge);\n", ""),
    ("    draw(side, columns - side, -edge, edge);\n", "    draw(side, columns - side, -1.1f, 1.1f);\n"),
    ("    draw(side, columns - side, -edge, edge);\n", "    draw(side - 1, columns - side, -edge, edge);\n"),
    ("        view.show(first, end, from, to);\n        ppu_context c = *context;\n        ppu_context* const active = g_active_ctx;\n        game_original_scene_object(&c);\n        complete_calls(&c);\n", "        view.show(first, end, from, to);\n        ppu_context* const active = g_active_ctx;\n        game_original_scene_object(context);\n        complete_calls(context);\n"),
    ("    if (reach.beside_page()) return;\n", ""),
    ("            store(font + kFontGlyphs, first);   // the next text takes the place of its glyphs\n", ""),
    ("technique == font + kFontScene && part < 1.0f", "part < 1.0f"),
    ("technique == font + kFontScene && part < 1.0f", "technique == font + kFontScene"),
    ("i < 2 * glyphs", "i < 2"),
    ("(i & 1 ? kGlyphLast : 0)", "0"),
    ("load_float(corner + 4 * axis) * scale", "load_float(corner + 4 * axis)"),
    ("static_cast<std::uint32_t>(context->gpr[8]), reach", "static_cast<std::uint32_t>(context->gpr[4]), reach"),
    # The parts of the HUD at the edges.
    ("kLeftGroups = 0x100008", "kLeftGroups = 0x8"),
    ("kLeftGroups = 0x100008", "kLeftGroups = 0x100000"),
    ("kRightGroups = 0x200026", "kRightGroups = 0x26"),
    ("kRightGroups = 0x200026", "kRightGroups = 0x200006"),
    ("kRightGroups = 0x200026", "kRightGroups = 0x200022"),
    ("kRightGroups = 0x200026", "kRightGroups = 0x200024"),
    ("group & kLeftGroups ? -1 : ", "group & kLeftGroups ? 1 : "),
    ("side && picture < count", "side"),
    ("                ++picture;\n", ""),
    ("                ++picture;\n", "                if (side) ++picture;\n"),
    ("} else if (kind == 1 && side) {", "} else if (side) {"),
    ("kText * load(entity + kEntityText)", "kText"),
    ("resource = scene ? load(scene + kSceneResource) : 0;", "resource = load(scene + kSceneResource);"),
    ("        if (!resource) return;\n", "        if (!scene) return;\n"),
    ("return component && load(component + kHudScene) == scene_ &&", "return load(component + kHudScene) == scene_ &&"),
    ("return component && load(component + kHudScene) == scene_ &&", "return component &&"),
    ("scene_ && load(part.at) == object ?", "scene_ ?"),
    ("load(part.at + kTextRoom) > kShortString", "true"),
    ("load(part.at + kTextRoom) > kShortString", "false"),
    ("void end_of_texts() { texts_.clear(); }", "void end_of_texts() {}"),
    ("static_cast<float>(side) * (1.0f / part - 1.0f)", "(1.0f / part - 1.0f)"),
    ("(1.0f / part - 1.0f)", "(1.0f - part)"),
    ("(1.0f / part - 1.0f) * distance * kHalfPage", "(1.0f / part - 1.0f) * kHalfPage"),
    ("~AtEdge() { store(place_, before_); }", "~AtEdge() {}"),
    ("        const PictureAtEdge moved(load(executor + kExecutorSystem), side, part);\n        game_original_scene_object(context);\n        complete_calls(context);\n",
     "        const PictureAtEdge moved(load(executor + kExecutorSystem), side, part);\n        game_original_scene_object(context);\n"),
    ("moved_(system + kSystemWorld, side, part)", "moved_(system + kSystemWorld + 4, side, part)"),
    ("const PictureAtEdge moved(load(executor + kExecutorSystem), side, part);", "const AtEdge moved(object + kObjectWorld, side, part);"),   # too late: the copy is made
    ("    for (int i = 0; i < 3; ++i) vm_base[system + kSystemWorldChanged + i] = 1;\n", ""),
    ("    ~PictureAtEdge() { products_are_old(system_); }", "    ~PictureAtEdge() {}"),
    ("    if (const std::uint32_t technique = load(system + kSystemTechnique)) vm_base[technique + kTechniqueWorldChanged] = 1;", "    ;"),
    ("    if (const std::uint32_t technique = load(system + kSystemTechnique)) vm_base[technique + kTechniqueWorldChanged] = 1;", "    vm_base[load(system + kSystemTechnique) + kTechniqueWorldChanged] = 1;"),
    ("text_side, part);\n            game_original_scene_text(context);\n            complete_calls(context);\n", "text_side, part);\n            game_original_scene_text(context);\n"),
    ("if (middle() < 1.0f && hud_place::edges()) hud", "if (middle() < 1.0f) hud"),
    ("    else hud.clear();\n", ""),
    ("    game_original_hud_parts(context);\n    complete_calls(context);\n", "    game_original_hud_parts(context);\n"),
    ("    original(context);\n    complete_calls(context);\n}\nvoid motorstorm_hud_text", "    original(context);\n}\nvoid motorstorm_hud_text"),
    ("{ text_of_hud(context, game_original_hud_lines); }", "{ game_original_hud_lines(context); }"),
    ("{ text_of_hud(context, game_original_hud_text); }", "{ game_original_hud_text(context); }"),
    ("~AtEdge() { store(place_, before_); }", "~AtEdge() { if (!std::uncaught_exceptions()) store(place_, before_); }"),
    ("~Text() { text_side = 0; }", "~Text() { if (!std::uncaught_exceptions()) text_side = 0; }"),
    ("~Text() { text_side = 0; }", "~Text() {}"),
    # The lists of the Time Trial.
    ("hud_place::flat_at_edges ? std::copysign(1.0f - part, x) : 0.0f", "0.0f"),
    ("hud_place::flat_at_edges ? std::copysign(1.0f - part, x) : 0.0f", "std::copysign(1.0f - part, x)"),
    ("hud_place::flat_at_edges ? std::copysign(1.0f - part, x) : 0.0f", "hud_place::flat_at_edges ? 1.0f - part : 0.0f"),
    ("!hud_place::flat_at_edges ? 0.0f : 2.0f * x + width < screen ? -1.0f : 1.0f", "0.0f"),
    ("2.0f * x + width < screen", "2.0f * x + width < 0.0f"),
    ("const hud_place::FlatAtEdges lists(hud_place::edges());", "const hud_place::FlatAtEdges lists(true);"),
    ("const hud_place::FlatAtEdges middle(false);", ""),
    ("    game_original_trial_lists(context);\n    complete_calls(context);\n", "    game_original_trial_lists(context);\n"),
    ("    const pause_camera::OutOfPicture out(context);\n", ""),
    # The brushes of its pause menu.
    ("    const trial_brushes::Shown brushes;\n", ""),
    ("        if (one.object != object) continue;\n", ""),
    ("    if (brush) return;\n", ""),
    ("        store(place_, before_);\n        products_are_old(system_);\n    }\n    PictureAtLine(", "        products_are_old(system_);\n    }\n    PictureAtLine("),
    ("        store(place_, before_);\n        products_are_old(system_);\n    }\n    PictureAtLine(", "        store(place_, before_);\n    }\n    PictureAtLine("),
    ("        const PictureAtLine moved(load(executor + kExecutorSystem), one.down);\n", ""),
    ("    game_original_mode_bar(context);\n    complete_calls(context);\n", "    game_original_mode_bar(context);\n"),
)
BRUSHES = ROOT / "src/motorstorm/trial_brushes.h"
BRUSH_MUTANTS = (
    ("if (age >= 2) {", "if (false) {"),
    ("            settings();\n", ""),
    ("            return;\n        }\n        ++age;\n", "        }\n        ++age;\n"),
    ("        ++age;\n", ""),
    ("        brushes.clear();\n", ""),
    ("        if (!scene) return;\n", ""),
    ("hud ? guest::load(hud) : 0", "guest::load(hud)"),
    ("            if (guest::load(entity + kKind)) continue;   // a text\n", ""),
    ("i < sizeof kOwn / sizeof *kOwn", "i < 1"),
    ('lines[i].chosen ? "_highlight" : "_mud"', '"_mud"'),
    ("lines[i].y - word.y", "word.y - lines[i].y"),
    ("kOwn[] = {0, 1, 0, 2, 3, 1}", "kOwn[] = {0, 1, 2, 3, 3, 1}"),
    ("kOwn[] = {0, 1, 0, 2, 3, 1}", "kOwn[] = {0, 1, 0, 2, 3}"),
    ("        if (vm_base[entity + kShown]) return;\n", ""),
    ("        vm_base[entity + kShown] = 1;\n", ""),
    ("        if (word == pause_settings::Word::kAway) return;\n", ""),
    ("chosen ? 0 : kOwn[5]", "kOwn[5]"),
    ("chosen ? 0 : kOwn[5]", "0"),
    ("if (!mud && (!chosen || name != std::string(spare.name) + \"_highlight\")) return;", "if (!mud) return;"),
    ("if (!mud && (!chosen || ", "if (!mud && ("),
    ("if (mud != chosen) {", "if (mud) {"),
    ("if (mud && vm_base[entity + kShown]) ", "if (mud) "),
    ("                if (mud && vm_base[entity + kShown]) brushes.push_back({object, 0});   // behind its own word too\n", ""),
    ("pause_settings::kWordLine - spare.y", "spare.y - pause_settings::kWordLine"),
    ("~Shown() { for (const std::uint32_t at : lent_) vm_base[at] = 0; }", "~Shown() {}"),
    ("            object += 4;\n", ""),
    ("return -2.0f *", "return 2.0f *"),
    ("(from - to) *", "from *"),
)
HEADER = ROOT / "src/motorstorm/hud_place.h"
HEADER_MUTANTS = (
    ('!std::strcmp(text, "edges")', 'std::strcmp(text, "middle") != 0'),
    ("    at_edges = edges;\n", "    at_edges = 1;\n"),
    ("    if (at_edges < 0) {\n", "    if (false) {\n"),
    ("~FlatAtEdges() { flat_at_edges = before_; }", "~FlatAtEdges() { flat_at_edges = false; }"),
    ("~FlatAtEdges() { flat_at_edges = before_; }", "~FlatAtEdges() {}"),
)


def compiler():
    name = os.environ.get("MV_CLANG") or os.environ.get("CXX") or shutil.which("clang-cl" if os.name == "nt" else "c++")
    if not name:
        raise SystemExit("no C++ compiler: set MV_CLANG or CXX")
    return name, Path(name).name.lower() in {"cl", "cl.exe", "clang-cl", "clang-cl.exe"}


def build(folder, text, strict=True, header=None, name_of_header="hud_place.h"):
    name, windows = compiler()
    folder.mkdir()
    if header:   # this one is found before the one of the source
        (folder / "motorstorm").mkdir()
        (folder / "motorstorm" / name_of_header).write_text(header, encoding="utf-8", newline="\n")
    (folder / "ppu_recomp.h").write_text(RECOMP, encoding="utf-8", newline="\n")
    module = folder / "module.cpp"
    module.write_text(text, encoding="utf-8", newline="\n")
    target = folder / "shape.exe"
    if windows:
        warnings = ["/W4", "/WX"] if strict else ["/w"]
        command = [name, "/nologo", "/std:c++17", "/O1", "/EHsc", *warnings, "/D_CRT_SECURE_NO_WARNINGS", f"/I{folder}",
                   f"/I{ROOT / 'src'}", str(module), str(FIXTURE), f"/Fo{folder}{os.sep}", f"/Fe:{target}"]
    else:
        warnings = ["-Wall", "-Wextra", "-Werror"] if strict else ["-w"]
        command = [name, "-std=c++17", "-O1", *warnings, "-DPICTURE_SHAPE_CHECK", f"-I{folder}", f"-I{ROOT / 'src'}", str(module), str(FIXTURE), "-o", str(target)]
    done = subprocess.run(command, cwd=folder, capture_output=True, text=True)
    if done.returncode:
        raise SystemExit(f"build failed\n{done.stdout}{done.stderr}")
    return target


def passes(target):
    done = subprocess.run([str(target)], capture_output=True, text=True, timeout=60)
    return done.returncode == 0 and "picture shape: passed" in done.stdout, done.stdout + done.stderr


def check_lines(text):
    for contract in binding.PICTURE_SHAPE:
        if f"void {contract.native}(ppu_context* context)" not in text or f"void {contract.original}(ppu_context*);" not in text:
            raise SystemExit(f"{MODULE.name}: {contract.symbol} is not connected")
    if len(re.findall(r"^void motorstorm_\w+\(", text, re.M)) != len(binding.PICTURE_SHAPE):
        raise SystemExit("a function of the module has no binding")
    if (ROOT / "src/motorstorm/native_world.cmake").read_text(encoding="utf-8").count("/picture_shape.cpp") != 1:
        raise SystemExit("the module is not in the build")
    if (ROOT / "scripts/native_game_binding.py").read_text(encoding="utf-8").count(", *PICTURE_SHAPE))") != 1:
        raise SystemExit("the functions are not bound with the menu")
    print(f"{len(binding.PICTURE_SHAPE)} functions connected")


def check_bodies(folder):
    left = {contract.symbol: contract.body_sha256 for contract in binding.PICTURE_SHAPE}
    for path in sorted(folder.glob("*.cpp")):
        source = path.read_bytes()
        for symbol in [s for s in left if s.encode() + b"(ppu_context* ctx) {" in source]:
            start, end = binding.definition(source, symbol)
            if hashlib.sha256(source[start.start():end].replace(b"\r\n", b"\n")).hexdigest() != left.pop(symbol):
                raise SystemExit(f"{symbol} has another body")
    if left:
        raise SystemExit(f"{folder}: no {', '.join(left)}")
    print(f"{len(binding.PICTURE_SHAPE)} bodies are the known ones: {folder}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--generated", type=Path, help="the ppu folder of a lifted tree")
    args = parser.parse_args()
    text = MODULE.read_text(encoding="utf-8")
    check_lines(text)
    if args.generated:
        check_bodies(args.generated)
    with tempfile.TemporaryDirectory(prefix="picture-shape-") as folder:
        folder = Path(folder)
        good, output = passes(build(folder / "good", text))
        if not good:
            raise SystemExit(f"failed\n{output}")
        print("five shapes: passed")
        for number, (old, new) in enumerate(MUTANTS):
            if text.count(old) != 1:
                raise SystemExit(f"mutant {number}: {old!r} occurs {text.count(old)} times")
            if passes(build(folder / f"m{number}", text.replace(old, new), strict=False))[0]:
                raise SystemExit(f"mutant {number} passed: {old!r}")
        header = HEADER.read_text(encoding="utf-8")
        for number, (old, new) in enumerate(HEADER_MUTANTS):
            if header.count(old) != 1:
                raise SystemExit(f"header mutant {number}: {old!r} occurs {header.count(old)} times")
            if passes(build(folder / f"h{number}", text, strict=False, header=header.replace(old, new)))[0]:
                raise SystemExit(f"header mutant {number} passed: {old!r}")
        header = BRUSHES.read_text(encoding="utf-8").replace('#include "', '#include "motorstorm/')   # its copy stands elsewhere
        for number, (old, new) in enumerate(BRUSH_MUTANTS):
            if header.count(old) != 1:
                raise SystemExit(f"brush mutant {number}: {old!r} occurs {header.count(old)} times")
            if passes(build(folder / f"b{number}", text, strict=False, header=header.replace(old, new), name_of_header="trial_brushes.h"))[0]:
                raise SystemExit(f"brush mutant {number} passed: {old!r}")
        print(f"{len(MUTANTS) + len(HEADER_MUTANTS) + len(BRUSH_MUTANTS)} mutants fail")
    return 0


if __name__ == "__main__":
    sys.exit(main())
