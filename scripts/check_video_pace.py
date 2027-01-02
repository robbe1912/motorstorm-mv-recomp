"""Check the pace of the menu and intro videos (src/motorstorm/video_pace.cpp) with an authored clock, and their shape
in a wider picture (src/motorstorm/film_shape.h) with an authored texture.

Game-free. Also checks that the build binds the wrapper with the frame time natives."""

import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "src/motorstorm/video_pace.cpp"
SHAPE = ROOT / "src/motorstorm/film_shape.h"

MUTANTS = {
    "no-pace": ("if (now < player->due) return false;", ""),
    "sixty": ("kPictureNs = 33366667", "kPictureNs = 16683333"),
    "restart-at-now": ("player->due += kPictureNs;", "player->due = now + kPictureNs;"),
    "burst": ("if (player->due < now) player->due = now;", ""),
    "late-loses-one": ("if (player->due < now) player->due = now;", "if (player->due < now) player->due = now + kPictureNs;"),
    "other-byte": ("kSkipSlot = 0x3498", "kSkipSlot = 0x3490"),
    "reversed": ("now) ? 0 : 1);", "now) ? 1 : 0);"),
    "one-clock": ("if (entry.object == object) player = &entry;", "player = &entry;"),
    "always-on": ('flag("MS_VIDEO_PACE", true)', '(flag("MS_VIDEO_PACE", true) || true)'),
    "off-by-default": ('flag("MS_VIDEO_PACE", true)', 'flag("MS_VIDEO_PACE", false)'),
    "film-of-another": ("crop(static_cast<std::uint32_t>(context->gpr[3])", "crop(static_cast<std::uint32_t>(context->gpr[2])"),
    "last-part-without-crop": ("while (crop && g_trampoline_fn)", "while (false && crop && g_trampoline_fn)"),
}
SHAPE_MUTANTS = {
    "no-crop": ("if (!(shape > 0.0f) || !(aspect > shape)) return 0;", "return 0;"),
    "crop-of-one-side": ("(1.0f - shape / aspect) / 2.0f + 0.5f", "(1.0f - shape / aspect) + 0.5f"),
    "rounds-down": (" / 2.0f + 0.5f)", " / 2.0f)"),
    "crop-in-a-narrow-picture": ("!(aspect > shape)", "aspect == shape"),
    "swizzled": (" || !(vm_read32(texture + kFormat) & kLinear)", ""),
    "no-pitch": ("if (!cut || !pitch) return;", "if (!cut) return;"),
    "without-pixels": ("texture = pixels ? vm_read32(pixels + kTexture) : 0;", "texture = vm_read32(pixels + kTexture);"),
    "without-drawing": ("pixels = drawing ? vm_read32(drawing + kPixels) : 0", "pixels = vm_read32(drawing + kPixels)"),
    "register-only": ("        vm_write32(texture + kWords[0], before_[0] + cut * pitch);\n", ""),
    "offset-only": ("        vm_write32(texture + kWords[1], before_[1] + cut * pitch);\n", ""),
    "same-height": ("size - 2 * cut", "size"),
    "height-of-one-side": ("size - 2 * cut", "size - cut"),
    "not-restored": ("            for (int i = 0; i < 3; ++i) vm_write32(texture_ + kWords[i], before_[i]);\n", "            {}\n"),
    "offset-not-restored": ("for (int i = 0; i < 3; ++i) vm_write32(texture_ + kWords[i]", "for (int i = 1; i < 3; ++i) vm_write32(texture_ + kWords[i]"),
}


def main():
    out = ROOT / "build/self-tests/video-pace"
    out.mkdir(parents=True, exist_ok=True)
    (out / "ppu_recomp.h").write_text(
        "#pragma once\n#include <cstdint>\nstruct ppu_context { std::uint64_t gpr[32]{}, lr{}; };\n"
        "std::uint8_t vm_read8(std::uint32_t);\nstd::uint32_t vm_read32(std::uint32_t);\n"
        "void vm_write8(std::uint32_t, std::uint8_t);\nvoid vm_write32(std::uint32_t, std::uint32_t);\n",
        encoding="utf-8")
    env = os.environ.copy()
    if os.name == "nt":
        from project import build_environment
        env.update(build_environment())
    for name in ("MS_VIDEO_PACE", "MS_VIDEO_PACE_LOG"):
        env.pop(name, None)
    compiler = env.get("MV_CLANG") or env.get("CXX") or "c++"
    msvc = Path(compiler).name.lower() in {"cl", "cl.exe", "clang-cl", "clang-cl.exe"}

    def build(name, source, header=SHAPE):
        work = out / name
        work.mkdir(exist_ok=True)
        exe = work / ("check.exe" if os.name == "nt" else "check")
        files = [str(work / "source.cpp"), str(ROOT / "scripts/fixtures/video_pace_fixture.cpp")]
        (work / "source.cpp").write_text(source.read_text(encoding="utf-8"), encoding="utf-8")   # beside the header that it includes
        (work / "film_shape.h").write_text(header if isinstance(header, str) else header.read_text(encoding="utf-8"), encoding="utf-8")
        if msvc:
            command = [compiler, "/nologo", "/std:c++17", "/EHsc", "/W4", "/WX", "/D_CRT_SECURE_NO_WARNINGS",
                       "/DMOTORSTORM_VIDEO_PACE_FIXTURE", f"/I{out}", f"/I{work}", *files, f"/Fe:{exe}", f"/Fo{work}{os.sep}"]
        else:
            command = [compiler, "-std=c++17", "-Wall", "-Wextra", "-Werror", "-DMOTORSTORM_VIDEO_PACE_FIXTURE",
                       "-I", str(out), "-I", str(work), *files, "-o", str(exe)]
        run = subprocess.run(command, env=env, text=True, capture_output=True)
        assert run.returncode == 0, name + "\n" + run.stdout + run.stderr
        return exe

    def passes(exe):
        runs = [subprocess.run([str(exe), "pace"], env=env, text=True, capture_output=True),
                subprocess.run([str(exe), "shape"], env=env, text=True, capture_output=True),
                subprocess.run([str(exe), "off"], env=dict(env, MS_VIDEO_PACE="0"), text=True, capture_output=True)]
        return all(run.returncode == 0 for run in runs), "".join(run.stderr for run in runs)

    exe = build("actual", SOURCE)
    good, text = passes(exe)
    assert good, text
    logged = subprocess.run([str(exe), "pace"], env=dict(env, MS_VIDEO_PACE_LOG="1"), text=True, capture_output=True)
    assert logged.returncode == 0 and "[video-pace] calls=" in logged.stderr
    invalid = subprocess.run([str(exe), "pace"], env=dict(env, MS_VIDEO_PACE="2"), text=True, capture_output=True)
    assert invalid.returncode != 0

    text = SOURCE.read_text(encoding="utf-8")
    for name, (before, after) in MUTANTS.items():
        assert text.count(before) == 1, name
        mutant = out / f"{name}.cpp"
        mutant.write_text(text.replace(before, after), encoding="utf-8")
        assert not passes(build(name, mutant))[0], "mutant passes: " + name

    header = SHAPE.read_text(encoding="utf-8")
    for name, (before, after) in SHAPE_MUTANTS.items():
        assert header.count(before) == 1, name
        assert not passes(build(name, SOURCE, header.replace(before, after)))[0], "mutant passes: " + name

    import native_game_binding as binding
    script = (ROOT / "scripts/native_game_binding.py").read_text(encoding="utf-8")
    cmake = (ROOT / "src/motorstorm/native_world.cmake").read_text(encoding="utf-8")
    assert binding.VIDEO_PACE.symbol == "func_002644D0"
    assert binding.VIDEO_PACE.elf_sha256 == binding.PRODUCTION.elf_sha256
    assert f"void {binding.VIDEO_PACE.native}(ppu_context* context)" in text
    assert f"void {binding.VIDEO_PACE.original}(ppu_context*);" in text
    assert "        selected.append(VIDEO_PACE)\n" in script
    assert "VIDEO_PACE, FRAME_COUNTDOWN, FRAME_TIME" in script
    assert 'list(APPEND baseline_sources "${MOTORSTORM_NATIVE_SOURCE_DIR}/video_pace.cpp")' in cmake
    print(f"PASS: video pace and shape, {len(MUTANTS) + len(SHAPE_MUTANTS)} mutants rejected")


if __name__ == "__main__":
    sys.exit(main())
