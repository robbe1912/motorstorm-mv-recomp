"""Check MOTION BLUR and SCREEN SHAKE (MS_MOTION_BLUR, MS_SCREEN_SHAKE, src/motorstorm/camera_motion.cpp)

An authored frame gets the movement for the blur and the matrix of the shake, with each value of the two switches at the start
and with the choices of the menu after it. Each mutant changes one line, and the check must fail with it. No game runs and
no game file is read.

Run: python scripts/check_camera_motion.py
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

SOURCE, HEADER = ROOT / "src/motorstorm/camera_motion.cpp", ROOT / "src/motorstorm/camera_motion.h"
FIXTURE = ROOT / "scripts/fixtures/camera_motion.cpp"
RECOMP = """// Stand-in for the generated ppu_recomp.h.
#pragma once
#include <cstdint>
struct ppu_context { std::uint64_t gpr[32]; };
"""
STARTS = ((None, None), ("", ""), ("1", "0"), ("0", "1"), ("0", "0"), ("yes", "no"))
MUTANTS = (
    (SOURCE, "    if (!camera_motion::blur.on()) context->gpr[5] = 1;\n", ""),
    (SOURCE, "if (!camera_motion::blur.on()) context", "if (camera_motion::blur.on()) context"),
    (SOURCE, "if (!camera_motion::blur.on()) context", "if (!camera_motion::shake.on()) context"),
    (SOURCE, "context->gpr[5] = 1;", "context->gpr[5] = 0;"),
    (SOURCE, "context->gpr[5] = 1;", "return;"),
    (SOURCE, "context->gpr[5] = 1;", "context->gpr[4] = 1;"),
    (SOURCE, "if (camera_motion::blur.on()) game", "game"),
    (SOURCE, "if (camera_motion::blur.on()) game", "if (camera_motion::shake.on()) game"),
    (SOURCE, "if (camera_motion::blur.on()) game", "if (!camera_motion::blur.on()) game"),
    (SOURCE, "if (camera_motion::shake.on()) game", "game"),
    (SOURCE, "if (camera_motion::shake.on()) game", "if (camera_motion::blur.on()) game"),
    (SOURCE, "if (camera_motion::shake.on()) game", "if (!camera_motion::shake.on()) game"),
    (HEADER, 'choose(text && *text ? text : "1");', 'choose(text && *text ? text : "0");'),
    (HEADER, "on_ = !off;", "on_ = off;"),
    (HEADER, 'const bool off = !std::strcmp(text, "0");', 'const bool off = std::strcmp(text, "1") != 0;'),
    (HEADER, "if (on_ < 0) {", "if (true) {"),
    (HEADER, 'return std::getenv("MS_MOTION_BLUR");', 'return std::getenv("MS_SCREEN_SHAKE");'),
    (HEADER, 'return std::getenv("MS_SCREEN_SHAKE");', 'return std::getenv("MS_MOTION_BLUR");'),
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
    source, target = folder / SOURCE.relative_to(ROOT), folder / "motion.exe"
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
    """Each start of the switches. The program gets what they mean: everything but 0 is the game as it is."""
    for start in STARTS:
        environment = {key: text for key, text in os.environ.items() if key not in ("MS_MOTION_BLUR", "MS_SCREEN_SHAKE")}
        environment.update({key: text for key, text in zip(("MS_MOTION_BLUR", "MS_SCREEN_SHAKE"), start) if text is not None})
        done = subprocess.run([str(target), *("0" if text == "0" else "1" for text in start)], env=environment, capture_output=True, text=True,
                              timeout=60)
        if done.returncode or "camera motion: passed" not in done.stdout:
            return False, f"{start}: {done.stdout}{done.stderr}"
    return True, ""


def check_lines():
    text = SOURCE.read_text(encoding="utf-8")
    for contract in binding.CAMERA_MOTION:
        if f"void {contract.native}(ppu_context* context)" not in text or f"void {contract.original}(ppu_context*);" not in text:
            raise SystemExit(f"{contract.symbol} is not connected")
    if len(re.findall(r"^void motorstorm_\w+\(", text, re.M)) != len(binding.CAMERA_MOTION):
        raise SystemExit("a function of the module has no binding")
    if (ROOT / "src/motorstorm/native_world.cmake").read_text(encoding="utf-8").count("/camera_motion.cpp") != 1:
        raise SystemExit("the module is not in the build")
    if len(re.findall(r"selected\.extend\([^\n]*\*CAMERA_MOTION", (ROOT / "scripts/native_game_binding.py").read_text(encoding="utf-8"))) != 1:
        raise SystemExit("no build selects the bindings")


def main():
    check_lines()
    texts = {path: path.read_text(encoding="utf-8") for path in (SOURCE, HEADER)}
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
    print(f"camera motion: {len(STARTS)} starts pass, {len(MUTANTS)} mutants fail")


if __name__ == "__main__":
    main()
