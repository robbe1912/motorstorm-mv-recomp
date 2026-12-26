"""Check the switch that lets the game's AI drive the player's vehicle (MS_AI_DRIVE)

Authored race objects go through src/motorstorm/ai_drive.cpp, with the switch off and on. Each
mutant changes one line of the hook, and the check must fail with it. The launch option is read
from scripts/run.py. No game runs and no game file is read.

Run: python scripts/check_ai_drive.py
"""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "src/motorstorm/ai_drive.cpp"
FIXTURES = ROOT / "scripts/fixtures"
SWITCH = "MS_AI_DRIVE"
MUTANTS = (
    ("    game_original_ai_race_god_update(context);\n", ""),
    ("word(flow + 0x68) != 14", "word(flow + 0x68) < 14"),
    ("word(flow + 0x68) != 14", "word(flow + 0x68) > 14"),
    ("context->gpr[29]", "context->gpr[30]"),
    ("!manager || ", ""),
    ("!client || ", ""),
    ("driver >= kDrivers", "driver > kDrivers"),
    ("kOnline) != 0", "kOnline) == 1"),
    ("!settings || ", ""),
    ("!vm_base[client + kPadDrives]", "vm_base[client + kPadDrives] < 2"),
    ("kDriverIsAi) == 1", "kDriverIsAi) < 2"),
    ("    context->gpr[3] = god;\n", ""),
    ("context->gpr[4] = 1;", "context->gpr[4] = 0;"),
    ("|| !god", ""),
)


def compiler():
    name = os.environ.get("MV_CLANG") or os.environ.get("CXX") or shutil.which("clang-cl" if os.name == "nt" else "c++")
    if not name:
        raise SystemExit("no C++ compiler: set MV_CLANG or CXX")
    return name, Path(name).name.lower() in {"cl", "cl.exe", "clang-cl", "clang-cl.exe"}


def build(source, target):
    name, windows = compiler()
    files = [str(FIXTURES / "ai_drive.cpp"), str(source)]
    if windows:
        command = [name, "/nologo", "/std:c++17", "/O2", "/EHsc", "/D_CRT_SECURE_NO_WARNINGS",
                   f"/I{target.parent}", *files, f"/Fe:{target}"]
    else:
        command = [name, "-std=c++17", "-O2", "-Wall", "-Wextra", f"-I{target.parent}", *files, "-o", str(target)]
    built = subprocess.run(command, cwd=target.parent, capture_output=True, text=True)
    if built.returncode:
        raise SystemExit(f"build failed\n{built.stdout}{built.stderr}")


def passes(target, mode, value):
    environment = {key: text for key, text in os.environ.items() if key != SWITCH}
    if value is not None:
        environment[SWITCH] = value
    run = subprocess.run([str(target), mode], env=environment, capture_output=True, text=True, timeout=120)
    return run.returncode == 0 and "ai drive: passed" in run.stdout, run.stdout + run.stderr


def main():
    launcher = (ROOT / "scripts/run.py").read_text(encoding="utf-8")
    for part in ("'--ai-drive',choices=('0','1'),default='0'", "env.pop('MS_AI_DRIVE',None)",
                 "if args.ai_drive=='1':env['MS_AI_DRIVE']='1'",
                 "if 'MS_AI_DRIVE' in env:record['environment']['MS_AI_DRIVE']=env['MS_AI_DRIVE']"):
        if launcher.count(part) != 1:
            raise SystemExit(f"scripts/run.py: {part!r} is missing")
    text = SOURCE.read_text(encoding="utf-8")
    with tempfile.TemporaryDirectory(prefix="ai-drive-") as folder:
        folder = Path(folder)
        shutil.copyfile(FIXTURES / "ai_drive_api.h", folder / "ppu_recomp.h")
        target = folder / "ai_drive.exe"
        build(SOURCE, target)
        for mode, value in (("off", None), ("off", "0"), ("off", "yes"), ("on", "1")):
            good, output = passes(target, mode, value)
            if not good:
                raise SystemExit(f"{SWITCH}={value}: failed\n{output}")
            print(f"{SWITCH}={value}: passed")
        for number, (old, new) in enumerate(MUTANTS):
            if text.count(old) != 1:
                raise SystemExit(f"mutant {number}: {old!r} occurs {text.count(old)} times")
            copy = folder / f"mutant{number}.cpp"
            copy.write_text(text.replace(old, new), encoding="utf-8", newline="\n")
            target = folder / f"mutant{number}.exe"
            build(copy, target)
            if passes(target, "on", "1")[0]:
                raise SystemExit(f"mutant {number} passed: {old!r}")
        print(f"{len(MUTANTS)} mutants fail")
    return 0


if __name__ == "__main__":
    sys.exit(main())
