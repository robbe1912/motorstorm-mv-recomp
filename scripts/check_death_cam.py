"""Check the death cam switch and the death cam log of the frame-time native.

The death cam of the game (GagActionDeathCam) stores 0.2 as the time rate of
TimeMode A. The main game timer T1 then runs at one fifth of the wall clock.
MS_DEATH_CAM_SLOWMO=0 makes the frame wrapper set the rate to 1.0 before each
frame. MS_DEATH_CAM_LOG=1 makes the wrapper print one `[dc]` line per second
with the time rate, the death cam and the T1 steps. An unset switch or a value
of 1 for MS_DEATH_CAM_SLOWMO changes nothing.
The script compiles src/motorstorm/frame_time.cpp with its fixture and a fake
clock. Each mutant of the script must fail one case.
"""
import hashlib
import json
import os
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]

# The fake clock of the fixture: microseconds of each frame, the frames of the
# store of the hold rate 0.2 and of the store of the destructor 1.0, and the
# T1 step for each rate.
FRAME_US = 33333
HOLD_FRAME = 10
END_FRAME = 60
FRAMES = 120
STEP_FULL = FRAME_US
STEP_SLOW = int(0.2 * FRAME_US)
# The first line of the log comes at the first call that is one second after
# the first call: the call with the index 31, because 30 frames are 999,990 us.
# It covers the calls 0 to 31. Each next line comes 31 calls later and covers
# 31 calls.
LINE_CALLS = 31
FIRST_LINE_CALL = 31
#
# The death cam state of the log modes starts at this T3 total.
STATE_START_US = 500000
# Rate of TimeMode A after the call of each line: the hold, then the destructor.
RATE_OF_LINE = (0.2, 1.0, 1.0)


def fields(line):
    """The key=value pairs of a log line."""
    found = {}
    for item in line.split()[1:]:
        key, separator, value = item.partition("=")
        if separator:
            found[key] = value
    return found


def expected(full_rate, with_cam):
    """The `[dc` lines of a run: T1 sums, rates and the death cam fields."""
    # With the full rate switch, the wrapper has set the rate back before the
    # original of each call.
    rates = (1.0, 1.0, 1.0) if full_rate else RATE_OF_LINE
    lines = []
    for index in range(3):
        # Index of the first call and the number of calls of the line.
        first = 0 if index == 0 else FIRST_LINE_CALL + 1 + (index - 1) * LINE_CALLS
        count = FIRST_LINE_CALL + 1 if index == 0 else LINE_CALLS
        calls = range(first, first + count)
        slow = 0
        for call in calls:
            if full_rate:
                slow += call == HOLD_FRAME
            else:
                slow += HOLD_FRAME <= call < END_FRAME
        wall = FIRST_LINE_CALL * FRAME_US
        total = (count - slow) * STEP_FULL + slow * STEP_SLOW
        steps = [STEP_FULL] * (count - slow) + [STEP_SLOW] * slow
        lines.append(
            dict(
                wall_us=str(wall),
                t1_us=str(total),
                frames=str(count),
                min=str(min(steps)),
                avg=str(total // count),
                max=str(max(steps)),
                rate=f"{rates[index]:.3f}",
                stepmode="1",
                cam="0x20002000" if with_cam else "0x00000000",
                state="3" if with_cam else "-1",
                # T3 total after the call of the line: the call index plus one.
                state_us=str((FIRST_LINE_CALL + index * LINE_CALLS + 1) * FRAME_US - STATE_START_US)
                if with_cam
                else "0",
            )
        )
    return lines


def main():
    out = ROOT / "build/self-tests/death-cam"
    out.mkdir(parents=True, exist_ok=True)
    (out / "ppu_recomp.h").write_text(
        "#pragma once\n#include <cstdint>\n"
        "struct ppu_context { std::uint64_t gpr[32]{}, lr{}; };\n"
        "std::uint8_t vm_read8(std::uint64_t address);\n"
        "std::uint32_t vm_read32(std::uint64_t address);\n"
        "std::uint64_t vm_read64(std::uint64_t address);\n"
        "void vm_write8(std::uint64_t address, std::uint8_t value);\n"
        "void vm_write32(std::uint64_t address, std::uint32_t value);\n"
        "void vm_write64(std::uint64_t address, std::uint64_t value);\n"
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
    fixture = ROOT / "scripts/fixtures/death_cam_fixture.cpp"
    # The plan clock hook of the pad (ps3emu/plan_clock.h).
    vendor = ROOT / "vendor/ps3recomp/include"

    def command(source, exe):
        if msvc:
            flags = [
                "/nologo",
                "/std:c++17",
                "/EHsc",
                "/W4",
                "/WX",
                "/D_CRT_SECURE_NO_WARNINGS",
                f"/I{out}",
                f"/I{native.parent}",
                f"/I{vendor}",
                "/DMOTORSTORM_FRAME_TIME_FIXTURE",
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
                "-I",
                str(native.parent),
                "-I",
                str(vendor),
                "-DMOTORSTORM_FRAME_TIME_FIXTURE",
                str(source),
                str(fixture),
                "-o",
                str(exe),
            ]
        return [compiler, *flags]

    base = dict(env, MS_FRAME_TIME="1", MS_FIXED_STEP="0", MS_PHYSICS_HZ="0")
    for name in ("MS_FRAME_TIME_LOG", "MS_DEATH_CAM_LOG", "MS_DEATH_CAM_SLOWMO"):
        base.pop(name, None)
    keep = base
    off = dict(base, MS_DEATH_CAM_SLOWMO="0")
    log = dict(base, MS_DEATH_CAM_LOG="1")
    # (mode, environment, returncode is 0, [dc] lines, expected lines or None)
    cases = (
        ("keep", keep, True, False, None),
        ("keep", dict(base, MS_DEATH_CAM_SLOWMO="1"), True, False, None),
        ("keep", dict(base, MS_DEATH_CAM_LOG="0"), True, False, None),
        # The switch changes the hold, so the assertions of the hold fail.
        ("keep", off, False, False, None),
        ("full-rate", off, True, False, None),
        # Without the switch the hold keeps its rate: the assertions fail.
        ("full-rate", base, False, False, None),
        # The game stores the hold rate at the end of each frame: the same rule.
        ("full-rate-repeat", off, True, False, None),
        ("full-rate-repeat", base, False, False, None),
        ("log-keep", log, True, True, expected(False, True)),
        ("log-full-rate", dict(log, MS_DEATH_CAM_SLOWMO="0"), True, True, expected(True, True)),
        ("log-none", log, True, True, expected(False, False)),
        ("log-none", dict(log, MS_DEATH_CAM_SLOWMO="0"), True, True, expected(True, False)),
        ("log-keep", dict(base, MS_DEATH_CAM_LOG="0"), True, False, None),
    )

    def check(source, label):
        exe = out / f"{label}{'.exe' if os.name == 'nt' else ''}"
        built_command = command(source, exe)
        built = subprocess.run(built_command, env=env, text=True, capture_output=True)
        (out / f"{label}-build.log").write_text(built.stdout + built.stderr, encoding="utf-8")
        assert built.returncode == 0, built.stdout + built.stderr
        failures, results = [], []
        for mode, environment, passes, has_lines, wanted in cases:
            started = subprocess.run(
                [str(exe), mode], env=environment, text=True, capture_output=True
            )
            text = started.stdout + started.stderr
            (out / f"{label}-{mode}-{len(results)}.log").write_text(text, encoding="utf-8")
            lines = [line for line in started.stderr.splitlines() if line.startswith("[dc]")]
            if wanted is not None:
                assert len(wanted) == len(lines), text
                for line, expect in zip(lines, wanted):
                    found = fields(line)
                    assert found == expect, f"{line}\nexpected {expect}"
            failed = (started.returncode == 0) != passes or bool(lines) != has_lines
            failures.append(failed)
            results.append(
                dict(mode=mode, returncode=started.returncode, lines=lines, failed=failed)
            )
        return failures, results, built_command

    failures, results, built_command = check(native, "native")
    assert not any(failures), results
    # A value other than 0 or 1 stops the run with the name of the switch.
    for name, mode in (("MS_DEATH_CAM_LOG", "keep"), ("MS_DEATH_CAM_SLOWMO", "keep")):
        invalid = subprocess.run(
            [str(out / f"native{'.exe' if os.name == 'nt' else ''}"), mode],
            env=dict(base, **{name: "invalid"}),
            text=True,
            capture_output=True,
        )
        assert invalid.returncode != 0 and f"{name} must be 0 or 1" in (
            invalid.stdout + invalid.stderr
        ), invalid.stdout + invalid.stderr
    original = native.read_text(encoding="utf-8")
    # Each mutant must fail one case of its build: (before, after, count).
    mutations = (
        ("full-rate-keeps-rate", "    const float rate = 1.0f;", "    const float rate = rateOf(mode);", 1),
        (
            "full-rate-below-tenth",
            "!(rateOf(mode) < 1.0f)",
            "!(rateOf(mode) < 0.1f)",
            1,
        ),
        (
            "stores-minimum-interval",
            "    vm_write32(mode + kTimeModeRate, bits);\n",
            "    vm_write32(mode + kTimeModeRate, bits);\n"
            "    vm_write64(mode + 0x08u, vm_read64(mode));\n",
            1,
        ),
        (
            "slowmo-off-by-default",
            '        return mode && std::strcmp(mode, "0") == 0;',
            "        return true;",
            1,
        ),
        (
            "death-cam-log-by-default",
            'MS_DEATH_CAM_LOG must be 0 or 1");\n'
            '        return mode && std::strcmp(mode, "0") != 0;',
            'MS_DEATH_CAM_LOG must be 0 or 1");\n        return true;',
            1,
        ),
        ("no-death-cam-log", '"[dc] wall_us=', '"[dc-off] wall_us=', 1),
        (
            "death-cam-state-offset",
            "constexpr std::uint32_t kDeathCamState = 0x74u;",
            "constexpr std::uint32_t kDeathCamState = 0x78u;",
            1,
        ),
        (
            "death-cam-state-time",
            "constexpr std::uint32_t kDeathCamStateStart = 0x90u;",
            "constexpr std::uint32_t kDeathCamStateStart = 0x98u;",
            1,
        ),
        (
            "log-line-each-two-seconds",
            "    if (line < std::chrono::seconds(1))",
            "    if (line < std::chrono::seconds(2))",
            1,
        ),
        (
            "log-t1-total",
            "vm_read64(globals + kMainTimer + kTimerStep)) : 0;",
            "vm_read64(globals + kMainTimer + kTimerTotal)) : 0;",
            1,
        ),
        (
            "log-rate-always-one",
            "static_cast<double>(globals ? rateOf(globals) : 1.0f)",
            "static_cast<double>(1.0f)",
            1,
        ),
    )
    rejected = []
    for name, before, after, count in mutations:
        assert original.count(before) == count, name
        mutant = out / f"{name}.cpp"
        mutant.write_text(original.replace(before, after), encoding="utf-8")
        try:
            failures, _, _ = check(mutant, name)
        except AssertionError:
            # The lines of the log differ from the model.
            rejected.append(name)
            continue
        assert any(failures), name
        rejected.append(name)
    report = dict(
        commands=[built_command],
        cases=results,
        mutants=rejected,
        sources={
            str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in (native, fixture)
        },
    )
    (out / "result.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    for line in results[6]["lines"]:
        print(line)
    print(
        f"PASS death cam: full rate switch, [dc] log, switch values and {len(rejected)} mutants"
    )


if __name__ == "__main__":
    main()
