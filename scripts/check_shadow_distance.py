"""Check SHADOW DISTANCE (MS_SHADOW_DISTANCE, src/motorstorm/shadow_distance.cpp)

An authored frame gives its views to the job that leaves out small objects, with each value of the switch at the start and with
the choices of the menu after it. Only the view of the shadow map gets other numbers, and the game gets its own back, also
when the job ends early. Each mutant changes one line, and the check must fail with it. No game runs and no game file is read.

Run: python scripts/check_shadow_distance.py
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

SOURCE, HEADER = ROOT / "src/motorstorm/shadow_distance.cpp", ROOT / "src/motorstorm/shadow_distance.h"
CALL = ROOT / "src/motorstorm/guest_call.h"
FIXTURE = ROOT / "scripts/fixtures/shadow_distance.cpp"
RECOMP = """// Stand-in for the generated ppu_recomp.h.
#pragma once
#include <cstdint>
struct ppu_context { std::uint64_t gpr[32]; };
"""
VALUES = ("100", "200", "400", "1000")
STARTS = (None, "", *VALUES, "150", "far", "0")
MUTANTS = (
    (SOURCE, "kModelSize = 0x3C", "kModelSize = 0x40"),
    (SOURCE, "kViews = 0x80", "kViews = 0x84"),
    (SOURCE, "kPartLimit = 0x90", "kPartLimit = 0x94"),
    (SOURCE, "kPartLimit + 4 * index", "kPartLimit"),
    (SOURCE, "kKind = 0x270", "kKind = 0x274"),
    (SOURCE, "kShadowMap = 0xDAF7", "kShadowMap = 0"),
    (SOURCE, " == kShadowMap;", " != kShadowMap;"),
    (SOURCE, "return guest::load(guest::load(entry + kView) + kKind) == kShadowMap;", "return (guest::load(guest::load(entry + kView) + kKind) & 0xFFFF) == kShadowMap;"),
    (SOURCE, " || !shadow_map(list, index)", " || (!shadow_map(list, index) && false)"),
    (SOURCE, "times == 1.0f || ", "times != 1.0f || "),
    (SOURCE, "/ 100.0f;", "/ 50.0f;"),
    (SOURCE, "1.0f / times)", "times)"),
    (SOURCE, "size(list + kModelSize, times)", "size(list + kModelSize, 1.0f / times)"),
    (SOURCE, "value *= factor;", "value = factor;"),
    (SOURCE, "~Scaled() { guest::store(address_, word_); }", "~Scaled() { (void)address_; (void)word_; }"),
    (SOURCE, "    guest::complete_calls(context);\n", ""),
    (SOURCE, "    game_original_visible_set(context);\n    guest", "    guest"),
    (HEADER, '"400", "1000"}', '"400", "800"}'),
    (HEADER, "if (!std::strcmp(text, value)) percent", "if (!std::strncmp(text, value, 2)) percent"),
    (HEADER, "        percent = 100;\n", ""),
    (HEADER, "    chosen = percent;\n", ""),
    (HEADER, "if (chosen < 0) {", "if (true) {"),
    (HEADER, 'choose(text && *text ? text : "100");', 'choose(text && *text ? text : "200");'),
    (HEADER, 'std::getenv("MS_SHADOW_DISTANCE")', 'std::getenv("RSX_SHADOW_SCALE")'),
)


def compiler():
    name = os.environ.get("MV_CLANG") or os.environ.get("CXX") or shutil.which("clang-cl" if os.name == "nt" else "c++")
    if not name:
        raise SystemExit("no C++ compiler: set MV_CLANG or CXX")
    return name, Path(name).name.lower() in {"cl", "cl.exe", "clang-cl", "clang-cl.exe"}


def build(folder, texts):
    name, windows = compiler()
    (folder / "src/motorstorm").mkdir(parents=True)
    (folder / "ppu_recomp.h").write_text(RECOMP, encoding="utf-8", newline="\n")
    for path, text in texts.items():
        (folder / path.relative_to(ROOT)).write_text(text, encoding="utf-8", newline="\n")
    source, target = folder / SOURCE.relative_to(ROOT), folder / "distance.exe"
    if windows:
        command = [name, "/nologo", "/std:c++17", "/O1", "/EHsc", "/D_CRT_SECURE_NO_WARNINGS", f"/I{folder}", f"/I{folder / 'src'}",
                   str(FIXTURE), str(source), f"/Fe:{target}"]
    else:
        command = [name, "-std=c++17", "-O1", "-Wall", "-Wextra", "-Werror", f"-I{folder}", f"-I{folder / 'src'}", str(FIXTURE), str(source),
                   "-o", str(target)]
    done = subprocess.run(command, cwd=folder, capture_output=True, text=True)
    if done.returncode:
        raise SystemExit(f"build failed\n{done.stdout}{done.stderr}")
    return target


def passes(target):
    """Each start of the switch. The program gets what it means: a text that is no value is the game as it is."""
    for start in STARTS:
        environment = {key: text for key, text in os.environ.items() if key not in ("MS_SHADOW_DISTANCE", "RSX_SHADOW_SCALE")}
        if start is not None:
            environment["MS_SHADOW_DISTANCE"] = start
        done = subprocess.run([str(target), start if start in VALUES else "100"], env=environment, capture_output=True, text=True, timeout=60)
        if done.returncode or "shadow distance: passed" not in done.stdout:
            return False, f"{start}: {done.stdout}{done.stderr}"
    return True, ""


def check_lines():
    text, contract = SOURCE.read_text(encoding="utf-8"), binding.SHADOW_DISTANCE
    if f"void {contract.native}(ppu_context* context)" not in text or f"void {contract.original}(ppu_context*);" not in text:
        raise SystemExit(f"{contract.symbol} is not connected")
    if len(re.findall(r"^void motorstorm_\w+\(", text, re.M)) != 1:
        raise SystemExit("a function of the module has no binding")
    if (ROOT / "src/motorstorm/native_world.cmake").read_text(encoding="utf-8").count("/shadow_distance.cpp") != 1:
        raise SystemExit("the module is not in the build")
    if len(re.findall(r"selected\.extend\([^\n]*SHADOW_DISTANCE,", (ROOT / "scripts/native_game_binding.py").read_text(encoding="utf-8"))) != 1:
        raise SystemExit("no build selects the binding")


def main():
    check_lines()
    texts = {path: path.read_text(encoding="utf-8") for path in (SOURCE, HEADER, CALL)}
    with tempfile.TemporaryDirectory() as folder:
        good, output = passes(build(Path(folder), texts))
    if not good:
        raise SystemExit(output)
    for path, old, new in MUTANTS:
        if texts[path].count(old) != 1:
            raise SystemExit(f"mutant {old!r} occurs {texts[path].count(old)} times")
        with tempfile.TemporaryDirectory() as folder:
            if passes(build(Path(folder), {**texts, path: texts[path].replace(old, new)}))[0]:
                raise SystemExit(f"mutant passed: {old!r} -> {new!r}")
    print(f"shadow distance: {len(STARTS)} starts pass, {len(MUTANTS)} mutants fail")


if __name__ == "__main__":
    main()
