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
    native = ROOT / "src/motorstorm/frame_time.cpp"
    fixture = ROOT / "scripts/fixtures/frame_time_fixture.cpp"

    def command(source, exe, define):
        if msvc:
            flags = [
                "/nologo",
                "/std:c++17",
                "/EHsc",
                "/W4",
                "/WX",
                "/D_CRT_SECURE_NO_WARNINGS",
                f"/I{out}",
                *(f"/D{name}" for name in define),
                str(source),
                str(fixture),
                f"/Fe:{exe}",
                f"/Fo{out}{os.sep}",
            ]
        else:
            flags = [
                "-std=c++17",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-I",
                str(out),
                *(f"-D{name}" for name in define),
                str(source),
                str(fixture),
                "-o",
                str(exe),
            ]
        return [compiler, *flags]

    on, base = dict(env, MS_FRAME_TIME="1"), dict(env, MS_FRAME_TIME="0")
    # Build defines and (mode, environment) of each executable. The clock of the
    # fixture build makes the second boundary of the T1 log exact.
    variants = {
        "clock": (
            [],
            (
                ("countdown", on),
                ("transitions", on),
                ("frame-time", on),
                ("original", base),
            ),
        ),
        "fake-clock": (
            ["MOTORSTORM_FRAME_TIME_FIXTURE"],
            (
                ("t1-log", dict(on, MS_FRAME_TIME_LOG="1")),
                ("t1-log-original", dict(base, MS_FRAME_TIME_LOG="1")),
                ("t1-no-log", on),
            ),
        ),
    }

    def executable(label, variant):
        return out / f"{label}-{variant}{'.exe' if os.name == 'nt' else ''}"

    def check(source, variant, label):
        define, cases = variants[variant]
        exe = executable(label, variant)
        built_command = command(source, exe, define)
        built = subprocess.run(built_command, env=env, text=True, capture_output=True)
        (out / f"{label}-{variant}-build.log").write_text(
            built.stdout + built.stderr, encoding="utf-8"
        )
        assert built.returncode == 0, built.stdout + built.stderr
        failures, results = [], []
        for mode, environment in cases:
            arguments = [str(exe), mode]
            if mode.startswith("t1-"):
                # The T1 modes hold the stderr of the native in a file.
                arguments.append(str(out / f"{label}-{mode}.stderr"))
            started = subprocess.run(
                arguments, env=environment, text=True, capture_output=True
            )
            text = started.stdout + started.stderr
            (out / f"{label}-{variant}-{mode}.log").write_text(text, encoding="utf-8")
            failures.append(started.returncode != 0)
            if label == "native":
                assert not failures[-1], text
                results.append(
                    dict(
                        variant=variant,
                        mode=mode,
                        returncode=started.returncode,
                        stdout=started.stdout,
                        stderr=started.stderr,
                    )
                )
        return failures, results, built_command

    results, commands = [], []
    for variant in variants:
        _, found, built_command = check(native, variant, "native")
        results += found
        commands.append(built_command)
    # Each switch alone: an unset MS_FRAME_TIME enables the wrappers, and a
    # value other than 0 or 1 stops the run with the name of the switch.
    unset = env.copy()
    unset.pop("MS_FRAME_TIME", None)
    assert subprocess.run(
        [str(executable("native", "clock")), "countdown"], env=unset, capture_output=True
    ).returncode == 0
    clock = [str(executable("native", "clock")), "countdown"]
    invalid_env = dict(env, MS_FRAME_TIME="1")
    fake = [str(executable("native", "fake-clock")), "t1-no-log", str(out / "invalid.stderr")]
    for name, arguments in (("MS_FRAME_TIME", clock), ("MS_FRAME_TIME_LOG", fake)):
        invalid = subprocess.run(
            arguments, env=dict(invalid_env, **{name: "invalid"}), capture_output=True
        )
        assert invalid.returncode != 0 and f"{name} must be 0 or 1".encode() in invalid.stdout

    original = native.read_text(encoding="utf-8")
    # Each mutant must fail one case of its build.
    mutations = {
        "no-start-frame": (
            "clock",
            "const std::int64_t frames = 1 + elapsed * ticks / (secs * 1000000);",
            "const std::int64_t frames = elapsed * ticks / (secs * 1000000);",
        ),
        "frame-counter-difference": (
            "clock",
            "vm_read32(self + kFrameCounter) - static_cast<std::uint32_t>(frames)",
            "vm_read32(self + kFrameCounter) - static_cast<std::uint32_t>(frames * 0)",
        ),
        "start-without-load-state": (
            "clock",
            "if (before == kStateLoad && after == kStateCountdown) {",
            "if (before != kStateLoad && after == kStateCountdown) {",
        ),
        "other-state-keeps-countdown": (
            "clock",
            "if (after != kStateCountdown) {",
            "if (false) {",
        ),
        "ignored-original-mode": (
            "clock",
            'return !mode || std::strcmp(mode, "0") != 0;',
            "return true;",
        ),
        "first-call-stores": (
            "clock",
            "static thread_local bool lastValid = false;",
            "static thread_local bool lastValid = true;",
        ),
        "double-frame-time": (
            "clock",
            "std::chrono::duration<float>(now - last).count()",
            "std::chrono::duration<float>(now - last).count() * 2.0f",
        ),
        "t1-log-total-field": (
            "fake-clock",
            "constexpr std::uint32_t kTimerStep = 0x10u;",
            "constexpr std::uint32_t kTimerStep = 0x08u;",
        ),
        "t1-log-first-line-early": (
            "fake-clock",
            "if (now - lineStart < std::chrono::seconds(1))",
            "if (now - lineStart < std::chrono::seconds(0))",
        ),
        "t1-log-read-before-original": (
            "fake-clock",
            "    lastValid = true;\n"
            "    game_original_application_processing(context);\n"
            "    if (log)\n"
            "        logMainTimer();",
            "    lastValid = true;\n"
            "    if (log)\n"
            "        logMainTimer();\n"
            "    game_original_application_processing(context);",
        ),
        "t1-log-ignored-log-mode": (
            "fake-clock",
            'const char* mode = std::getenv("MS_FRAME_TIME_LOG");',
            'const char* mode = "1";',
        ),
        "t1-log-no-reset": (
            "fake-clock",
            "    lineStart = now;\n    t1Us = 0;\n    calls = 0;",
            "    lineStart = now;",
        ),
    }
    rejected = []
    for name, (variant, before, after) in mutations.items():
        assert original.count(before) == 1, name
        mutant = out / f"{name}.cpp"
        mutant.write_text(original.replace(before, after), encoding="utf-8")
        failures, _, _ = check(mutant, variant, name)
        assert any(failures), name
        rejected.append(name)
    report = dict(
        commands=commands,
        cases=results,
        mutants=rejected,
        sources={
            str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in (native, fixture)
        },
    )
    (out / "result.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(
        "PASS native frame time: countdown, frame-time words, base arm, "
        f"T1 rate log and {len(rejected)} mutants"
    )


if __name__ == "__main__":
    main()
