"""Check src/motorstorm/chosen_step.cpp: a chosen step of T1 survives a change of the time rate."""
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MUTANTS = {
    "each time mode": ("|| chosen.mode != mode", ""),
    "the measured step": ("!chosen.mode || chosen.mode != mode", "chosen.mode && chosen.mode != mode"),
    "without the rate": ("rate * static_cast<float>(chosen.us)", "0 * rate + static_cast<float>(chosen.us)"),
    "r3 after the game": ("const auto mode = static_cast<std::uint32_t>(ctx->gpr[3]);\n    game_original_time_mode_values(ctx);",
                          "game_original_time_mode_values(ctx);\n    const auto mode = static_cast<std::uint32_t>(ctx->gpr[3]);"),
}


def main():
    out = ROOT / "build/self-tests/chosen-step"
    out.mkdir(parents=True, exist_ok=True)
    (out / "ppu_recomp.h").write_text(
        "#pragma once\n#include <cstdint>\n"
        "struct ppu_context { std::uint64_t gpr[32]{}; };\n"
        "std::uint32_t vm_read32(std::uint64_t address);\n"
        "void vm_write64(std::uint64_t address, std::uint64_t value);\n",
        encoding="utf-8",
    )
    env = os.environ.copy()
    if os.name == "nt":
        from project import build_environment

        env.update(build_environment())
    compiler = env.get("MV_CLANG") or env.get("CXX") or "c++"
    msvc = Path(compiler).name.lower() in {"cl", "cl.exe", "clang-cl", "clang-cl.exe"}
    text = (ROOT / "src/motorstorm/chosen_step.cpp").read_text(encoding="utf-8")
    include = ROOT / "src/motorstorm"

    def result(label, source):
        folder = out / label
        folder.mkdir(exist_ok=True)
        (folder / "chosen_step.cpp").write_text(source, encoding="utf-8")
        exe = folder / ("run.exe" if os.name == "nt" else "run")
        inputs = [str(folder / "chosen_step.cpp"), str(ROOT / "scripts/fixtures/chosen_step_fixture.cpp")]
        if msvc:
            command = [compiler, "/nologo", "/std:c++17", "/EHsc", "/W4", "/WX", f"/I{out}", f"/I{include}", *inputs,
                       f"/Fe:{exe}", f"/Fo{folder}{os.sep}"]
        else:
            command = [compiler, "-std=c++17", "-Wall", "-Wextra", "-Werror", "-I", str(out), "-I", str(include),
                       *inputs, "-o", str(exe)]
        built = subprocess.run(command, env=env, text=True, capture_output=True)
        assert built.returncode == 0, built.stdout + built.stderr
        return subprocess.run([str(exe)], text=True, capture_output=True, check=True).stdout.split()

    wanted = ["4275", "0", "12499", "12499"]
    found = result("base", text)
    assert found == wanted, found
    for index, (name, (old, new)) in enumerate(MUTANTS.items()):
        assert text.count(old) == 1, name
        assert result(f"mutant{index}", text.replace(old, new)) != wanted, name
    print(f"PASS chosen step: rate change, frame without a tick, other time mode, {len(MUTANTS)} mutants")


if __name__ == "__main__":
    main()
