"""Check the order of the Havok islands in the SPU job queue (MS_HAVOK_LARGE_FIRST)

An authored rule runs beside src/motorstorm/havok_queue.cpp on random steps, with the switch
off and on. Each mutant changes one line of the routine, and the check must fail with it.
No game runs and no game file is read.

Run: python scripts/check_havok_islands.py
"""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "src/motorstorm/havok_queue.cpp"
FIXTURES = ROOT / "scripts/fixtures"
SWITCH = "MS_HAVOK_LARGE_FIRST"
MUTANTS = (
    ("if (!first) context->gpr[5] = 1;", ""),
    ("vm_read16(job) == 1", "vm_read16(job) != 2"),
    ("if (island == 0) largest", "if (island == 9) largest"),
    ("size >= seen", "size > seen"),
    ("vm_read16(job + 0x12)", "vm_read16(job + 2)"),
    ("== 2 && static_cast<std::uint32_t>(context->gpr[5]) == 0", "== 2"),
    ("static_cast<std::uint32_t>(context->gpr[6]) == 2 && ", ""),
    ("    game_original_job_add(context);\n}", "}"),
)


def compiler():
    name = os.environ.get("MV_CLANG") or os.environ.get("CXX") or shutil.which("clang-cl" if os.name == "nt" else "c++")
    if not name:
        raise SystemExit("no C++ compiler: set MV_CLANG or CXX")
    return name, Path(name).name.lower() in {"cl", "cl.exe", "clang-cl", "clang-cl.exe"}


def build(source, target):
    name, windows = compiler()
    include = target.parent
    files = [str(FIXTURES / "havok_islands.cpp"), str(source)]
    if windows:
        command = [name, "/nologo", "/std:c++17", "/O2", "/EHsc", "/D_CRT_SECURE_NO_WARNINGS",
                   f"/I{include}", *files, f"/Fe:{target}"]
    else:
        command = [name, "-std=c++17", "-O2", "-Wall", "-Wextra", "-Werror", f"-I{include}", *files, "-o", str(target)]
    built = subprocess.run(command, cwd=target.parent, capture_output=True, text=True)
    if built.returncode:
        raise SystemExit(f"build failed\n{built.stdout}{built.stderr}")


def passes(target, mode, value):
    environment = {key: text for key, text in os.environ.items() if key != SWITCH}
    if value is not None:
        environment[SWITCH] = value
    run = subprocess.run([str(target), mode], env=environment, capture_output=True, text=True, timeout=120)
    return run.returncode == 0 and "havok islands: passed" in run.stdout, run.stdout + run.stderr


def main():
    text = SOURCE.read_text(encoding="utf-8")
    with tempfile.TemporaryDirectory(prefix="havok-islands-") as folder:
        folder = Path(folder)
        shutil.copyfile(FIXTURES / "havok_islands_api.h", folder / "ppu_recomp.h")
        target = folder / "havok_islands.exe"
        build(SOURCE, target)
        for mode, value in (("off", None), ("off", "0"), ("on", "1")):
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
