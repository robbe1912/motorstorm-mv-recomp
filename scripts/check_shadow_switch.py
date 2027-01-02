"""Check SHADOWS OFF (RSX_SHADOW_SCALE=off, src/motorstorm/shadow_switch.cpp)

An authored race draws its shadow map, with each value of the switch at the start and with the choices of the menu after it.
Without shadows the map is only cleared, and the game gets its own byte back, also when the frame ends early. Each mutant
changes one line, and the check must fail with it. No game runs and no game file is read.

Run: python scripts/check_shadow_switch.py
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

SOURCE, HEADER = ROOT / "src/motorstorm/shadow_switch.cpp", ROOT / "src/motorstorm/shadow_switch.h"
CALL = ROOT / "src/motorstorm/guest_call.h"
FIXTURE = ROOT / "scripts/fixtures/shadow_switch.cpp"
RECOMP = """// Stand-in for the generated ppu_recomp.h.
#pragma once
#include <cstdint>
struct ppu_context { std::uint64_t gpr[32]; };
"""
STARTS = (None, "", "off", "1", "2", "4", "OFF", "10/9")
MUTANTS = (
    (SOURCE, "kReady = 0xA0", "kReady = 0xA1"),
    (SOURCE, "if (shadow_switch::on()) return", "if (!shadow_switch::on()) return"),
    (SOURCE, "    if (shadow_switch::on()) return game_original_shadow_map(context);\n", ""),
    (SOURCE, "ready_(*byte_) { *byte_ = 0; }", "ready_(*byte_) {}"),
    (SOURCE, "~WithoutMap() { *byte_ = ready_; }", "~WithoutMap() { (void)ready_; }"),
    (SOURCE, "~WithoutMap() { *byte_ = ready_; }", "~WithoutMap() { *byte_ = ready_ != 0; }"),
    (SOURCE, "    const WithoutMap now(static_cast<std::uint32_t>(context->gpr[3]));\n    game_original_shadow_map(context);\n    guest::complete_calls(context);\n",
     "    std::uint8_t& byte = vm_base[static_cast<std::uint32_t>(context->gpr[3]) + kReady];\n    const std::uint8_t ready = byte;\n    byte = 0;\n"
     "    game_original_shadow_map(context);\n    guest::complete_calls(context);\n    byte = ready;\n"),
    (SOURCE, "    guest::complete_calls(context);\n", ""),
    (SOURCE, "    game_original_shadow_map(context);\n    guest", "    guest"),
    (HEADER, 'std::strcmp(text, "off") != 0;', 'std::strcmp(text, "off") == 0;'),
    (HEADER, 'std::strcmp(text, "off") != 0;', 'std::strncmp(text, "off", 3) != 0;'),
    (HEADER, 'std::strcmp(text, "off") != 0;', 'text[0] >= \'1\' && text[0] <= \'9\';'),
    (HEADER, "if (state < 0) {", "if (true) {"),
    (HEADER, "if (state < 0) {", "if (false) {"),
    (HEADER, 'std::getenv("RSX_SHADOW_SCALE")', 'std::getenv("RSX_RES_SCALE")'),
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
    source, target = folder / SOURCE.relative_to(ROOT), folder / "switch.exe"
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
    """Each start of the switch. The program gets what it means: everything but off is the game with its shadows."""
    for start in STARTS:
        environment = {key: text for key, text in os.environ.items() if key not in ("RSX_SHADOW_SCALE", "RSX_RES_SCALE")}
        if start is not None:
            environment["RSX_SHADOW_SCALE"] = start
        done = subprocess.run([str(target), "off" if start == "off" else "on"], env=environment, capture_output=True, text=True, timeout=60)
        if done.returncode or "shadow switch: passed" not in done.stdout:
            return False, f"{start}: {done.stdout}{done.stderr}"
    return True, ""


def check_lines():
    text, contract = SOURCE.read_text(encoding="utf-8"), binding.SHADOW_SWITCH
    if f"void {contract.native}(ppu_context* context)" not in text or f"void {contract.original}(ppu_context*);" not in text:
        raise SystemExit(f"{contract.symbol} is not connected")
    if len(re.findall(r"^void motorstorm_\w+\(", text, re.M)) != 1:
        raise SystemExit("a function of the module has no binding")
    if (ROOT / "src/motorstorm/native_world.cmake").read_text(encoding="utf-8").count("/shadow_switch.cpp") != 1:
        raise SystemExit("the module is not in the build")
    if len(re.findall(r"selected\.extend\([^\n]*SHADOW_SWITCH,", (ROOT / "scripts/native_game_binding.py").read_text(encoding="utf-8"))) != 1:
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
    print(f"shadow switch: {len(STARTS)} starts pass, {len(MUTANTS)} mutants fail")


if __name__ == "__main__":
    main()
