"""Check the hook that hands loaded fragment and vertex programs to the renderer (RSX_SHADER_PREPARE)

Authored program blobs go through src/motorstorm/fragment_prepare.cpp, with the switch off and
on. Each mutant changes one line of the hook, and the check must fail with it. The background
compiler of the renderer has its own check: check_shader_pipeline.py.
No game runs and no game file is read.

Run: python scripts/check_fragment_prepare.py
"""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "src/motorstorm/fragment_prepare.cpp"
FIXTURES = ROOT / "scripts/fixtures"
SWITCH = "RSX_SHADER_PREPARE"
DEPTH = "RSX_DEPTH_TEXTURE"
MUTANTS = (
    ("    game_original_program_read(context);\n", ""),
    (" || be32(blob) != kMagic", " || kMagic == 0"),
    ("    if (kind != kFragment) return;\n", ""),
    ("if (kind == kVertex) return", "if (kind == 9) return"),
    ("!bytes || end", "end"),
    ("end > size || ", ""),
    (" || ucode + bytes != end", ""),
    ("bytes, slot);", "bytes, 0);"),
    ("cube |= 1u << unit;", "cube |= 2u << unit;"),
    ("cube |= 1u << (16 + unit);", "cube |= 1u << unit;"),
    ("if (unit >= 16) continue;", "if (unit > 200) continue;"),
    ("shadow = {unit, ", "shadow = {unit + 1, "),
    ("shadow.width ? &shadow : nullptr", "nullptr"),
    ("    if (!shadow.width) return;\n", "    return;\n"),
    ("const int before = rsx_shader_prepare_ahead(1);", "const int before = 0;"),
    ("    rsx_shader_prepare_ahead(before);\n", "    rsx_shader_prepare_ahead(0);\n"),
    ("    0xCD039FAA,  // sampler_mudDistributionMap\n", ""),
    ("kShadowSurface, kShadowSurface}", "kShadowSize, kShadowSize}"),
    ("list > size || samplers > (size - list) / 8", "list > size"),
    ("bytes > size - gpu - ucode || ", ""),
    (" || bytes < 16", ""),
    ("code = blob + gpu + ucode;", "code = blob + ucode;"),
    ("be32(blob + gpu + 8)", "be32(blob + gpu + 4)"),
    ("    motorstorm_disc_shaders_start();\n", ""),
)


def compiler():
    name = os.environ.get("MV_CLANG") or os.environ.get("CXX") or shutil.which("clang-cl" if os.name == "nt" else "c++")
    if not name:
        raise SystemExit("no C++ compiler: set MV_CLANG or CXX")
    return name, Path(name).name.lower() in {"cl", "cl.exe", "clang-cl", "clang-cl.exe"}


def build(source, target):
    name, windows = compiler()
    include = target.parent
    files = [str(FIXTURES / "fragment_prepare.cpp"), str(source)]
    if windows:
        command = [name, "/nologo", "/std:c++17", "/O2", "/EHsc", "/D_CRT_SECURE_NO_WARNINGS",
                   f"/I{include}", f"/I{SOURCE.parent}", *files, f"/Fe:{target}"]
    else:
        command = [name, "-std=c++17", "-O2", "-Wall", "-Wextra", f"-I{include}", f"-I{SOURCE.parent}", *files, "-o", str(target)]
    built = subprocess.run(command, cwd=target.parent, capture_output=True, text=True)
    if built.returncode:
        raise SystemExit(f"build failed\n{built.stdout}{built.stderr}")


def passes(target, mode, value):
    environment = {key: text for key, text in os.environ.items() if key not in (SWITCH, DEPTH)}
    if mode == "depth":
        environment[DEPTH] = "1"
    if value is not None:
        environment[SWITCH] = value
    run = subprocess.run([str(target), mode], env=environment, capture_output=True, text=True, timeout=120)
    return run.returncode == 0 and "fragment prepare: passed" in run.stdout, run.stdout + run.stderr


def main():
    text = SOURCE.read_text(encoding="utf-8")
    with tempfile.TemporaryDirectory(prefix="fragment-prepare-") as folder:
        folder = Path(folder)
        shutil.copyfile(FIXTURES / "fragment_prepare_api.h", folder / "ppu_recomp.h")
        target = folder / "fragment_prepare.exe"
        build(SOURCE, target)
        for mode, value in (("off", None), ("off", "0"), ("on", "1"), ("depth", "1")):
            good, output = passes(target, mode, value)
            if not good:
                raise SystemExit(f"{SWITCH}={value}: failed\n{output}")
            print(f"{mode}, {SWITCH}={value}: passed")
        for number, (old, new) in enumerate(MUTANTS):
            if text.count(old) != 1:
                raise SystemExit(f"mutant {number}: {old!r} occurs {text.count(old)} times")
            copy = folder / f"mutant{number}.cpp"
            copy.write_text(text.replace(old, new), encoding="utf-8", newline="\n")
            target = folder / f"mutant{number}.exe"
            build(copy, target)
            if passes(target, "depth", "1")[0]:
                raise SystemExit(f"mutant {number} passed: {old!r}")
        print(f"{len(MUTANTS)} mutants fail")
    return 0


if __name__ == "__main__":
    sys.exit(main())
