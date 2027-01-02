"""Check the waits inside a Havok step (MS_HAVOK_WAIT, src/motorstorm/havok_wait.h)

An authored semaphore, a queue lock and six threads run through the PPU and the SPU side of the
switch: the registers that the guest functions leave, a release that wakes a sleeper at either
address of the page, several counts at once, and traffic that loses no count. Each mutant
changes one line, and the check must fail with it. The bindings, the build and the manual name
the same functions. No game runs and no game file is read.

Run: python scripts/check_havok_wait.py
"""

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import native_game_binding as binding  # noqa: E402

PPU = ROOT / "src/motorstorm/havok_wait.cpp"
SPU = ROOT / "src/motorstorm/havok_wait_spu.cpp"
HEADER = ROOT / "src/motorstorm/havok_wait.h"
FIXTURES = ROOT / "scripts/fixtures"
PLATFORM = ROOT / "vendor/ps3recomp/runtime/platform"
SWITCH = "MS_HAVOK_WAIT"
MUTANTS = (  # file, original, replacement, the mode that must fail
    (PPU, "text && text[0] == '1' && !text[1]", "text != nullptr", "off"),
    (PPU, "bool enabled() {\n    static const bool on = [] {", "bool enabled();\nstatic const bool at_the_start = enabled();\nbool enabled() {\n    static const bool on = [] {", "on"),
    (PPU, "if (!havok_wait::enabled()) { game_original_havok_semaphore_acquire(context); return; }", "", "off"),
    (PPU, "vm_base + sysmem_spu_alias_fixup(counter)", "vm_base + counter", "on"),
    (PPU, "count.load() == 0) return;", "count.load() <= 1) return;", "on"),
    (PPU, "if (number % 16384 == 0) report();", "if (number % 16384 == 1) report();", "on"),
    (PPU, "[=] { return *word != 0; }", "[=] { return *word == 0; }", "on"),
    (PPU, "    havok_wait::released(counter, count);\n", "", "on"),
    (PPU, "if (slept && *word", "if (*word == 0 && *word", "on"),
    (PPU, "slept && *word != 0 && own", "slept && own", "on"),
    (PPU, " && own.woken.load() == woken)", ")", "on"),
    (PPU, "    sleepers_of(counter).woken.fetch_add(1);\n", "", "on"),
    (SPU, "vm_base + sysmem_spu_alias_fixup(address)", "vm_base + address", "on"),
    (SPU, "return !turns && ", "return ", "turns"),
    (SPU, "text && text[0] && text[0] != '0'", "text != nullptr", "on"),
    (PPU, "if (count <= 0 ||", "if (count <= 1 ||", "on"),
    (PPU, "        context->reserve_value = value;\n", "", "on"),
    (PPU, "value, value - 1)", "value, value)", "on"),
    (PPU, "context->gpr[9] = counter;", ";", "on"),
    (PPU, "context->gpr[11] = value;", ";", "on"),
    (PPU, "static_cast<std::uint64_t>(value) - 1;", "value;", "on"),
    (PPU, "            context->reserve_addr = 0;\n", "", "on"),
    (PPU, "& 0x0FFFFFF0u", "& 0xFFFFFFF0u", "on"),
    (PPU, "< 0 ? 8u : 4u", "< 0 ? 4u : 4u", "on"),
    (SPU, "if (enabled() && ctx->gpr[6]", "if (ctx->gpr[6]", "off"),
    (SPU, "ctx->gpr[6]._u32[0] == 0 && ctx->gpr[7]._u32[0] == 1000", "true", "on"),
    (SPU, "ctx->gpr[80]._u32[0] + 4", "ctx->gpr[80]._u32[0]", "on"),
    (SPU, "ctx->gpr[6]._u32[i] = 999;", "ctx->gpr[6]._u32[i] = 998;", "on"),
    (SPU, "i < 4; ++i) ctx", "i < 1; ++i) ctx", "on"),
    (SPU, "    if (havok_wait::enabled()) havok_wait::released(counter, 1);\n", "", "on"),
    (SPU, "ctx->gpr[7]._u32[0] | (ctx->gpr[3]._u32[0] & 124u)", "ctx->gpr[7]._u32[0]", "on"),
    (SPU, "    game_original_havok_spu_ticket(ctx);\n", "", "on"),
)
if os.name == "nt":   # win32_compat.c wakes every sleeper of an address
    MUTANTS += ((PPU, "if (count == 1) WakeByAddressSingle(word); else WakeByAddressAll(word);", "WakeByAddressSingle(word);", "on"),)
MODES = {"off": (None, "0", "10"), "on": ("1", "late"), "turns": ("1",)}   # late: main() sets the switch


def compiler():
    name = os.environ.get("MV_CLANG") or os.environ.get("CXX") or shutil.which("clang-cl" if os.name == "nt" else "c++")
    if not name:
        raise SystemExit("no C++ compiler: set MV_CLANG or CXX")
    return name, Path(name).name.lower() in {"cl", "cl.exe", "clang-cl", "clang-cl.exe"}


def build(folder, texts, strict=True):
    name, windows = compiler()
    folder.mkdir()
    shutil.copyfile(FIXTURES / "havok_wait_ppu_api.h", folder / "ppu_recomp.h")
    shutil.copyfile(FIXTURES / "havok_wait_spu_api.h", folder / "spu_context.h")
    (folder / "spu_helpers.h").write_text("#pragma once\n", encoding="utf-8")
    for path in (PPU, SPU, HEADER):
        (folder / path.name).write_text(texts.get(path) or path.read_text(encoding="utf-8"), encoding="utf-8", newline="\n")
    shutil.copyfile(FIXTURES / "havok_wait.cpp", folder / "test.cpp")   # one object each: two files have the same name
    target = folder / "havok_wait.exe"
    files = [str(folder / "test.cpp"), str(folder / PPU.name), str(folder / SPU.name)]
    if windows:
        command = [name, "/nologo", "/std:c++17", "/O2", "/EHsc", "/D_CRT_SECURE_NO_WARNINGS", f"/I{folder}", *files,
                   f"/Fo{folder}{os.sep}", f"/Fe:{target}"]
    else:
        warnings = ["-Wall", "-Wextra", "-Werror"] if strict else ["-w"]
        windows_calls = folder / "win32_compat.o"
        run([os.environ.get("CC", "cc"), "-std=c11", "-D_GNU_SOURCE", "-O2", "-pthread", f"-I{PLATFORM}", "-c",
             str(PLATFORM / "win32_compat.c"), "-o", str(windows_calls)], folder)
        command = [name, "-std=c++17", "-O2", *warnings, "-pthread", f"-I{folder}", "-isystem", str(PLATFORM), *files,
                   str(windows_calls), "-o", str(target)]
    run(command, folder)
    return target


def run(command, folder):
    done = subprocess.run(command, cwd=folder, capture_output=True, text=True)
    if done.returncode:
        raise SystemExit(f"build failed\n{done.stdout}{done.stderr}")


def passes(target, mode, value):
    environment = {key: text for key, text in os.environ.items() if key != SWITCH}
    environment["SPU_LOCKSTEP"] = "1" if mode == "turns" else "0"
    if value == "late":
        environment["SET_LATE"] = "1"
    elif value is not None:
        environment[SWITCH] = value
    done = subprocess.run([str(target), mode], env=environment, capture_output=True, text=True, timeout=120)
    slept = "[havok-wait] sleeps=1 " in done.stderr
    return done.returncode == 0 and "havok wait: passed" in done.stdout and slept == (mode != "off"), done.stdout + done.stderr


def check_lines():
    """The bindings, the build and the manual name what the two files define."""
    texts = {"ppu_context": PPU.read_text(encoding="utf-8"), "spu_context": SPU.read_text(encoding="utf-8")}
    for contract in binding.HAVOK_WAIT:
        text = texts[contract.context]
        if f"void {contract.native}({contract.context}*" not in text or f"void {contract.original}({contract.context}*" not in text:
            raise SystemExit(f"{contract.symbol} is not connected")
    source = Path(binding.__file__).read_text(encoding="utf-8")
    build_file = (ROOT / "src/motorstorm/native_world.cmake").read_text(encoding="utf-8")
    manual = (ROOT / "docs/OPERATIONS.md").read_text(encoding="utf-8")
    for text, line in ((source, "        selected.extend(HAVOK_WAIT)\n"), (build_file, "/havok_wait.cpp"), (build_file, "/havok_wait_spu.cpp"),
                       (manual, f"`{SWITCH}=1`")):
        if line not in text:
            raise SystemExit(f"missing: {line.strip()}")


def main():
    check_lines()
    with tempfile.TemporaryDirectory(prefix="havok-wait-", ignore_cleanup_errors=True) as folder:
        folder = Path(folder)
        target = build(folder / "good", {})
        for mode, values in MODES.items():
            for value in values:
                good, output = passes(target, mode, value)
                if not good:
                    raise SystemExit(f"{SWITCH}={value}: failed\n{output}")
                print(f"{SWITCH}={value}: passed", flush=True)

        def broken(item):
            number, (path, old, new, mode) = item
            text = path.read_text(encoding="utf-8")
            if text.count(old) != 1:
                return f"mutant {number}: {old!r} occurs {text.count(old)} times"
            exe = build(folder / f"mutant{number}", {path: text.replace(old, new)}, strict=False)
            # Three runs: on Linux two addresses share a wait queue in about one run of 64 (win32_compat.c), and then
            # a wake at the wrong address finds its sleeper. One run that fails is enough.
            if all(passes(exe, mode, MODES[mode][-1])[0] for _ in range(3)):
                return f"mutant {number} passed: {old!r} -> {new!r}"
            return ""

        with ThreadPoolExecutor(3) as pool:
            for failure in pool.map(broken, enumerate(MUTANTS)):
                if failure:
                    raise SystemExit(failure)
        print(f"{len(MUTANTS)} mutants fail")
    return 0


if __name__ == "__main__":
    sys.exit(main())
