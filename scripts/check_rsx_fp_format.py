"""Check the fast formatter of the fragment translator (rsx_fp_format.h) against snprintf

The fixture compares both functions for every call shape and buffer size. It then translates
random fragment programs with the fast formatter and with the snprintf of the C runtime: all
texts must be equal. Each mutant changes the formatter, and the check must fail with it.
No game file is read.

Run: python scripts/check_rsx_fp_format.py
"""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
VIDEO = ROOT / "vendor/ps3recomp/libs/video"
INCLUDE = ROOT / "vendor/ps3recomp/include"
FIXTURE = ROOT / "scripts/fixtures/rsx_fp_format.c"
DEFINE = "#define snprintf rsx_fp_format\n"
MUTANTS = (
    ("    if (capacity) out[n < capacity ? n : capacity - 1] = '\\0';\n", "    if (n < capacity) out[n] = '\\0';\n"),
    ("length < capacity - n ? length : capacity - n", "length"),
    ("        n += length;\n", "        n += n < capacity ? length : 0;\n"),
    ("if (negative) *--at = '-';", ""),
    ("negative = number < 0;", "negative = number < -1;"),
    ("&& p[1] != 'd' ", "&& p[1] != 'd' && p[1] != '.' "),
    ("while (value /= 10u)", "while ((value /= 10u) > 9u)"),
    ('piece = "%"; length = 1;', 'piece = "%"; length = 0;'),
)


def compiler():
    name = os.environ.get("MV_CLANG") or os.environ.get("CC") or shutil.which("clang-cl" if os.name == "nt" else "cc")
    if not name:
        raise SystemExit("no C compiler: set MV_CLANG or CC")
    return name, Path(name).name.lower() in {"cl", "cl.exe", "clang-cl", "clang-cl.exe"}


def run(folder, name, decompiler, formatter):
    """The line with the hash of all texts, or None if the build or the fixture fails."""
    folder = folder / name
    folder.mkdir()
    (folder / "rsx_fp_decompiler_test.c").write_text(decompiler, encoding="utf-8", newline="\n")
    (folder / "rsx_fp_format.h").write_text(formatter, encoding="utf-8", newline="\n")
    target = folder / "format.exe"
    files = [str(FIXTURE), str(folder / "rsx_fp_decompiler_test.c")]
    includes = [folder, VIDEO, INCLUDE]
    tool, windows = compiler()
    if windows:
        command = [tool, "/nologo", "/std:c17", "/O2", "/arch:AVX2", "/D_CRT_SECURE_NO_WARNINGS",
                   *[f"/I{path}" for path in includes], *files, f"/Fe:{target}"]
    else:
        command = [tool, "-std=c17", "-O2", "-mavx2", *[f"-I{path}" for path in includes], *files, "-o", str(target)]
    built = subprocess.run(command, cwd=folder, capture_output=True, text=True, errors="replace")
    if built.returncode:
        raise SystemExit(f"{name}: build failed\n{built.stdout}{built.stderr}")
    try:
        result = subprocess.run([str(target)], capture_output=True, text=True, errors="replace", timeout=120)
    except subprocess.TimeoutExpired:
        return None
    lines = [line for line in result.stdout.splitlines() if line.startswith("programs=")]
    return lines[0] if result.returncode == 0 and lines else None


def main():
    decompiler = (VIDEO / "rsx_fp_decompiler.c").read_text(encoding="utf-8")
    formatter = (VIDEO / "rsx_fp_format.h").read_text(encoding="utf-8")
    if decompiler.count(DEFINE) != 1:
        raise SystemExit("the translator does not use rsx_fp_format")
    with tempfile.TemporaryDirectory(prefix="fp-format-") as folder:
        folder = Path(folder)
        fast = run(folder, "fast", decompiler, formatter)
        slow = run(folder, "slow", decompiler.replace(DEFINE, ""), formatter)
        if not fast or fast != slow:
            raise SystemExit(f"texts differ\nfast: {fast}\nsnprintf: {slow}")
        print(f"same texts: {fast}")
        for number, (old, new) in enumerate(MUTANTS):
            if formatter.count(old) != 1:
                raise SystemExit(f"mutant {number}: {old!r} occurs {formatter.count(old)} times")
            if run(folder, f"mutant{number}", decompiler, formatter.replace(old, new)) == slow:
                raise SystemExit(f"mutant {number} passed: {old!r}")
        print(f"{len(MUTANTS)} mutants fail")
    return 0


if __name__ == "__main__":
    sys.exit(main())
