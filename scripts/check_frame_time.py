"""Check the DT5 frame-time natives with authored calls and a fake guest memory."""

import hashlib
import json
import os
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]


def main():
    out = ROOT / "build/self-tests/frame-time"
    out.mkdir(parents=True, exist_ok=True)
    (out / "ppu_recomp.h").write_text(
        "#pragma once\n#include <cstdint>\n"
        "struct ppu_context { std::uint64_t gpr[32]{}, lr{}; };\n"
        "std::uint32_t vm_read32(std::uint64_t address);\n"
        "std::uint64_t vm_read64(std::uint64_t address);\n"
        "void vm_write32(std::uint64_t address, std::uint32_t value);\n"
        "",
        encoding="utf-8",
    )
    env = os.environ.copy()
    if os.name == "nt":
        from project import build_environment

        env.update(build_environment())
    compiler = env.get("MV_CLANG") or env.get("CXX") or "c++"
    msvc = Path(compiler).name.lower() in {"cl", "cl.exe", "clang-cl", "clang-cl.exe"}
    exe = out / ("fixture.exe" if os.name == "nt" else "fixture")
    sources = [
        ROOT / "src/motorstorm/frame_time.cpp",
        ROOT / "scripts/fixtures/frame_time_fixture.cpp",
    ]
    if msvc:
        command = [
            compiler,
            "/nologo",
            "/std:c++17",
            "/EHsc",
            "/W4",
            "/WX",
            "/D_CRT_SECURE_NO_WARNINGS",
            f"/I{out}",
            *map(str, sources),
            f"/Fe:{exe}",
            f"/Fo{out}{os.sep}",
        ]
    else:
        command = [
            compiler,
            "-std=c++17",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-I",
            str(out),
            *map(str, sources),
            "-o",
            str(exe),
        ]
    modes = ("countdown", "transitions", "frame-time", "original")
    child = dict(env, MS_FRAME_TIME="1")

    def build(source, label):
        built = subprocess.run(
            [str(source) if item == str(sources[0]) else item for item in command],
            env=env,
            text=True,
            capture_output=True,
        )
        (out / f"{label}-build.log").write_text(
            built.stdout + built.stderr, encoding="utf-8"
        )
        assert built.returncode == 0, built.stdout + built.stderr

    def run(mode, environment):
        return subprocess.run(
            [str(exe), mode], env=environment, text=True, capture_output=True
        )

    build(sources[0], "fixture")
    results = []
    for mode in modes:
        started = run(mode, dict(env, MS_FRAME_TIME="0" if mode == "original" else "1"))
        results.append(
            dict(
                mode=mode,
                returncode=started.returncode,
                stdout=started.stdout,
                stderr=started.stderr,
            )
        )
        assert started.returncode == 0, started.stderr
    unset = env.copy()
    unset.pop("MS_FRAME_TIME", None)
    assert run("countdown", unset).returncode == 0
    invalid = subprocess.run(
        [str(exe), "countdown"],
        env=dict(env, MS_FRAME_TIME="invalid"),
        capture_output=True,
    )
    assert (
        invalid.returncode != 0
        and b"MS_FRAME_TIME must be 0 or 1" in invalid.stderr
    )
    original = sources[0].read_text(encoding="utf-8")
    mutations = {
        "no-start-frame": (
            "const std::int64_t frames = 1 + elapsed * ticks / (secs * 1000000);",
            "const std::int64_t frames = elapsed * ticks / (secs * 1000000);",
        ),
        "frame-counter-difference": (
            "vm_read32(self + kFrameCounter) - static_cast<std::uint32_t>(frames)",
            "vm_read32(self + kFrameCounter) - static_cast<std::uint32_t>(frames * 0)",
        ),
        "start-without-load-state": (
            "if (before == kStateLoad && after == kStateCountdown) {",
            "if (before != kStateLoad && after == kStateCountdown) {",
        ),
        "other-state-keeps-countdown": (
            "if (after != kStateCountdown) {",
            "if (false) {",
        ),
        "ignored-original-mode": (
            'return !mode || std::strcmp(mode, "0") != 0;',
            "return true;",
        ),
        "first-call-stores": (
            "static thread_local bool lastValid = false;",
            "static thread_local bool lastValid = true;",
        ),
        "double-frame-time": (
            "std::chrono::duration<float>(now - last).count()",
            "std::chrono::duration<float>(now - last).count() * 2.0f",
        ),
    }
    rejected = []
    for name, (before, after) in mutations.items():
        assert original.count(before) == 1, name
        mutant = out / f"{name}.cpp"
        mutant.write_text(original.replace(before, after), encoding="utf-8")
        build(mutant, name)
        failures = []
        for mode in modes:
            changed = run(mode, dict(env, MS_FRAME_TIME="0" if mode == "original" else "1"))
            failures.append(changed.returncode != 0)
            (out / f"{name}-{mode}.log").write_text(
                changed.stdout + changed.stderr, encoding="utf-8"
            )
        assert any(failures), name
        rejected.append(name)
    report = dict(
        commands=[command],
        cases=results,
        mutants=rejected,
        sources={
            str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sources
        },
    )
    (out / "result.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"PASS native frame time: countdown, frame-time words, base arm and {len(rejected)} mutants")


if __name__ == "__main__":
    main()
