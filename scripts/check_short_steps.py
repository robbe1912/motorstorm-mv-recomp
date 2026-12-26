"""Check src/motorstorm/short_steps.cpp, step_smooth.h and camera_path.h.

The rider and the filters of a bike must act the same per second at each frame
rate: at 30, 60 and 175 frames per second and with uneven frames. With the
switches off the wrappers must keep the arithmetic of the game. Mutants of both
files must fail.
"""
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SWITCHES = ("MS_STEP_SMOOTH", "MS_RIDER_NEXT_STEP", "MS_RIDER_FALL_TIME", "MS_RIDER_FALL_LOG", "MS_BIKE_FILTER_TIME",
            "MS_RIDER_LEAN_TIME", "MS_CAMERA_SHAKE_TIME", "MS_VEHICLE_GRAVITY_TIME",
            "MS_AI_TICK", "MS_CAMERA_FOLLOW_TIME", "MS_CAMERA_PATH_TIME", "MS_SHORT_STEPS")
CONTEXT = """#pragma once
#include <cstdint>
struct ppu_context { std::uint64_t gpr[32]{}, lr{}; double fpr[32]{}; };
std::uint8_t vm_read8(std::uint64_t address);
std::uint32_t vm_read32(std::uint64_t address);
std::uint64_t vm_read64(std::uint64_t address);
void vm_write32(std::uint64_t address, std::uint32_t value);
"""
# The rates of the two filters of the console: ln 0.9 and ln 0.8 per 1/60 s.
STEER, PULL = -6.32163, -13.38861

MUTANTS = {
    "fall against the call before": ("short_steps.cpp", "dt < window - 1e-5", "dt < 0 * window"),
    "fall window of one call": ("short_steps.cpp", "velocity.x - rider.change(window, 0)", "rider.start.x + 0 * rider.change(window, 0)"),
    "fall window of two frames": ("short_steps.cpp", "wayAt(now - 2 * window, axis)) / window", "wayAt(now - 3 * window, axis)) / window"),
    "fall keeps the window after a reset": ("short_steps.cpp", "|| !same(before, rider.last)", "|| (false && same(before, before))"),
    "fall keeps the window after a jump": ("short_steps.cpp", " || rider.jumped(place)", ""),
    "fall without a window for a reset": ("short_steps.cpp", "!rider.count || !same(", "!rider.count || same("),
    "fall drops the start of the window": ("short_steps.cpp", "time[at(1)] <= time[to] - 2 * consoleFrame", "time[at(1)] <= time[to] - consoleFrame"),
    "fall changes a long frame": ("short_steps.cpp", "dt < window - 1e-5", "dt < 0 * window + 1"),
    "fall without the time rate": ("short_steps.cpp", "consoleFrame * (rate > 0.01 && rate < 1.0 ? rate : 1.0)", "consoleFrame + 0 * rate"),
    "fall starts from rest": ("short_steps.cpp", "(when - time[at(0)]) * startAxis[axis]", "0 * startAxis[axis]"),
    "steer without the time": ("short_steps.cpp", "writeFloat(steer, static_cast<float>(kept * before", "writeFloat(steer, static_cast<float>(part * before"),
    "steer kept twice": ("short_steps.cpp", "/ (1.0 - part);", "/ part;"),
    "pull without the time": ("short_steps.cpp", "const double wanted = kept * readFloat(pull + i)", "const double wanted = part * readFloat(pull + i)"),
    "pull of one axis": ("short_steps.cpp", "i < 12; i += 4) {\n            const double wanted", "i < 4; i += 4) {\n            const double wanted"),
    "half step of a frame": ("short_steps.cpp", "console = consoleFrameNow() / 2", "console = consoleFrameNow()"),
    "console length changes bytes": ("short_steps.cpp", "std::fabs(seconds - console) < 1e-5", "seconds < 0"),
    "lean per call": ("short_steps.cpp", "const double kept = std::pow(1.0 - part, frames);", "const double kept = std::pow(1.0 - part, frames > 0 ? 1.0 : 0.0);"),
    "lean of one kind": ("short_steps.cpp", "== 1 ? 0.065 : 0.05", "== 9 ? 0.065 : 0.05"),
    "lean without the second call": ("short_steps.cpp", "    *ctx = entry;\n    game_original_steer_weights(ctx);\n", "    *ctx = entry;\n"),
    "lean without the entry registers": ("short_steps.cpp", "    *ctx = entry;\n", "    if (frames < 0) *ctx = entry;\n"),
    "shake without the time rate": ("short_steps.cpp", "const double frames = step / consoleFrameNow();", "const double frames = step / consoleFrame;"),
    "drive with the old step": ("short_steps.cpp", "ctx->fpr[1] = static_cast<float>(step);", "ctx->fpr[1] += 0 * step;"),
    "drive in a pause": ("short_steps.cpp", "mode && ctx->fpr[1] > 0", "mode"),
    "drive with a step of 0": ("short_steps.cpp", "        if (step > 0) ctx", "        ctx"),
    "drive with a long step": ("short_steps.cpp", "std::min(static_cast<double>(vm_read64(mode)) * 1e-6, havokClamp)", "static_cast<double>(vm_read64(mode)) * 1e-6"),
    "shake phase per call": ("short_steps.cpp", "phase[i] + frames * step", "phase[i] + step + 0 * frames"),
    "shake impact per call": ("short_steps.cpp", "std::pow(impactAfter / impact, frames)", "(impactAfter / impact)"),
    "shake daze per call": ("short_steps.cpp", "daze - frames * (daze - dazeAfter)", "dazeAfter"),
    "shake strength per call": ("short_steps.cpp", "(strength - impact) * std::pow(part, frames)", "(strength - impact) * part"),
    "shake phase without a vehicle": ("short_steps.cpp", "        if (readFloat(self + phaseOffset + 4 * i) == phase[i]) continue;\n", ""),
    "gravity of the half step": ("short_steps.cpp", "const double step = 2.0 * ctx->fpr[1];", "const double step = ctx->fpr[1];"),
    "gravity of the whole frame": ("short_steps.cpp", "9.81 * (consoleFrame - step) / 2)", "9.81 * (consoleFrame - step))"),
    "gravity pulls down": ("short_steps.cpp", "before + missing.speed", "before - missing.speed"),
    "gravity stays in the body": ("short_steps.cpp", "    writeFloat(speed, before);\n", ""),
    "gravity stays in the vehicle": ("short_steps.cpp", "readFloat(vehicle + offset) - missing.speed", "readFloat(vehicle + offset)"),
    "gravity of one speed": ("short_steps.cpp", "{chassisSpeedOffset, bodySpeedOffset}", "{chassisSpeedOffset + 0x100, bodySpeedOffset}"),
    "gravity taken twice": ("short_steps.cpp", "            missing.speed = 0;\n", ""),
    "gravity of another vehicle": ("short_steps.cpp", "if (entry.action == action) return entry;", "if (entry.action || action) return entry;"),
    "gravity of a long step": ("short_steps.cpp", "step < consoleFrame - 2e-5 ?", "step < 1.0 ?"),
    "AI in each frame": ("short_steps.cpp", "aiClock.rests = step && aiClock.owed < 1.0 - 1e-6", "aiClock.rests = step && aiClock.owed < 0.0"),
    "AI without the rest": ("short_steps.cpp", "step ? aiClock.owed - 1.0 : 0.0", "step ? 0.0 : 0.0"),
    "AI with the time of a frame": ("short_steps.cpp", "aiClock.stepUs = aiClock.elapsedUs", "aiClock.stepUs = step"),
    "AI in race time": ("short_steps.cpp", "aiClock.owed += consoleFrames()", "aiClock.owed += static_cast<double>(step) * 30e-6"),
    "AI rests in one half": ("short_steps.cpp", "if (!aiClock.rests) runAi(ctx, game_original_ai_race_update)", "runAi(ctx, game_original_ai_race_update)"),
    "AI rests in a pause": ("short_steps.cpp", "aiClock.rests = step && aiClock", "aiClock.rests = aiClock"),
    "AI time after the run": ("short_steps.cpp", "    original(ctx);\n    aiStepUs = 0;\n", "    original(ctx);\n"),
    "AI time of each clock": ("short_steps.cpp", "if (aiStepUs && static_cast<std::uint32_t>(ctx->gpr[3]) == mainStepAddress())", "if (aiStepUs)"),
    "camera step per call": ("short_steps.cpp", "value * frames\n", "value * 1.0\n"),
    "camera speed per call": ("short_steps.cpp", "? value / frames", "? value * 1.0"),
    "camera filter per call": ("short_steps.cpp", "1.0 - std::pow(1.0 - value, frames)", "value"),
    "camera numbers stay": ("short_steps.cpp", "vm_write32(cameraNumbers[i].address, before[i])", "if (i) vm_write32(cameraNumbers[i].address, before[i])"),
    "camera numbers twice": ("short_steps.cpp", "cameraFollowTime() && !inside ?", "(static_cast<void>(inside), cameraFollowTime()) ?"),
    "camera of a pause": ("short_steps.cpp", "frames == 1.0 || frames <= 0.0", "frames == 1.0"),
    "camera of one mode": ("short_steps.cpp", "runCamera(ctx, game_original_vehicle_camera)", "game_original_vehicle_camera(ctx)"),
    "camera without the way in": ("short_steps.cpp", ", {0x100622D8, CameraNumber::step}", ""),
    "camera without the crash": ("short_steps.cpp", ", {0x100622E0, CameraNumber::part}", ""),
    "camera without the bonnet": ("short_steps.cpp", ", {0x10139898, CameraNumber::part}", ""),
    "path per call": ("camera_path.h", "std::clamp(frames > 0 ? frames : (seconds - entry.seconds) * placesPerSecond, 0.0, 1.0)", "1.0 + 0 * (seconds - entry.seconds) * placesPerSecond * frames"),
    "path at another speed": ("camera_path.h", "placesPerSecond = 30.0", "placesPerSecond = 60.0"),
    "path by the clock only": ("camera_path.h", "frames > 0 ? frames : ", "frames > 99 ? frames : "),
    "path by the step only": ("camera_path.h", "frames > 0 ? frames : ", "frames >= 0 ? frames : "),
    "path jumps after a stall": ("camera_path.h", "placesPerSecond, 0.0, 1.0)", "placesPerSecond, 0.0, 1000.0)"),
    "path of one camera": ("camera_path.h", "Entry entries[2]", "Entry entries[1]"),
    "path changes a start": ("camera_path.h", "entry.locator == locator && place == entry.last + 1.0f", "entry.locator == locator && place != entry.last"),
    "path of another camera": ("camera_path.h", "entry.locator == locator && place ==", "(entry.locator || locator) && place =="),
    "path keeps the place of the game": ("short_steps.cpp", "if (place != before) writeFloat(", "if (place > before) writeFloat("),
    "path of each mode": ("short_steps.cpp", "vm_read32(locator) == pathMode", "vm_read32(locator) <= pathMode"),
    "set without its members": ("step_smooth.h", 'std::getenv(name) ? name : "MS_SHORT_STEPS"', 'std::getenv(name) || true ? name : "MS_SHORT_STEPS"'),
    "set over its members": ("step_smooth.h", 'std::getenv(name) ? name : "MS_SHORT_STEPS"', 'std::getenv(name) && !std::getenv("MS_SHORT_STEPS") ? name : "MS_SHORT_STEPS"'),
    "step is the frame": ("step_smooth.h", "const double step = meanUs +", "const double step = frame +"),
    "step without the pull": ("step_smooth.h", "pull * (behindUs - meanUs)", "0 * (behindUs - meanUs)"),
    "step without a limit": ("step_smooth.h", "constexpr double most = 0.15", "constexpr double most = 1e9"),
    "step loses its time": ("step_smooth.h", "behindUs -= static_cast<double>(whole);", "behindUs = 0 * static_cast<double>(whole) + meanUs;"),
}


def close(value, wanted, part):
    return abs(value - wanted) <= abs(wanted) * part


def main():
    out = ROOT / "build/self-tests/short-steps"
    out.mkdir(parents=True, exist_ok=True)
    (out / "ppu_recomp.h").write_text(CONTEXT, encoding="utf-8")
    env = {key: value for key, value in os.environ.items() if key not in SWITCHES}
    if os.name == "nt":
        from project import build_environment

        env.update({key: value for key, value in build_environment().items() if key not in SWITCHES})
    compiler = env.get("MV_CLANG") or env.get("CXX") or "c++"
    msvc = Path(compiler).name.lower() in {"cl", "cl.exe", "clang-cl", "clang-cl.exe"}
    sources = {name: (ROOT / "src/motorstorm" / name).read_text(encoding="utf-8")
               for name in ("short_steps.cpp", "step_smooth.h", "camera_path.h")}

    def build(folder, files):
        folder.mkdir(exist_ok=True)
        for name, text in files.items():
            (folder / name).write_text(text, encoding="utf-8")
        exe = folder / ("run.exe" if os.name == "nt" else "run")
        inputs = [str(folder / "short_steps.cpp"), str(ROOT / "scripts/fixtures/short_steps_fixture.cpp")]
        if msvc:
            command = [compiler, "/nologo", "/std:c++17", "/EHsc", "/W4", "/WX", "/D_CRT_SECURE_NO_WARNINGS",
                       f"/I{folder}", f"/I{out}", f"/I{ROOT / 'src/motorstorm'}", *inputs, f"/Fe:{exe}", f"/Fo{folder}{os.sep}"]
        else:
            command = [compiler, "-std=c++17", "-Wall", "-Wextra", "-Werror", "-I", str(folder), "-I", str(out),
                       "-I", str(ROOT / "src/motorstorm"),
                       *inputs, "-o", str(exe)]
        built = subprocess.run(command, env=env, text=True, capture_output=True)
        assert built.returncode == 0, built.stdout + built.stderr
        return exe

    def run(exe, *arguments, **switches):
        done = subprocess.run([str(exe), *arguments], env=dict(env, **switches), text=True, capture_output=True)
        return done.returncode, done.stdout, done.stderr

    def values(text):
        return {line.split()[0]: [float(value) for value in re.findall(r"-?\d+(?:\.\d+)?", line)]
                for line in text.splitlines() if not line.startswith("at")}

    def problems(exe):
        found = []

        def expect(good, text):
            if not good:
                found.append(text)

        for rate in ("30", "60", "175", "uneven", "20"):
            code, text, _ = run(exe, "fall", rate, MS_RIDER_FALL_TIME="1")
            fall = values(text)
            expect(code == 0, "fall ends")
            # Below 30 frames per second the test of the game stays: one frame.
            push = 60.0 if rate == "20" else 40.0
            expect(close(fall["push"][0], push, 0.07 if rate == "uneven" else 0.01), f"push at {rate}: {fall['push'][0]}")
            # Uneven frames of up to 18 ms can miss a part of the largest change.
            expect(close(fall["hit"][0], 90.0, 0.15 if rate == "uneven" else 0.04), f"hit at {rate}: {fall['hit'][0]}")
            # In slow motion a frame of the console is 8.3 ms: a quarter of the hit.
            expect(rate == "20" or close(fall["slow"][0], 22.5, 0.15 if rate == "uneven" else 0.04),
                   f"slow hit at {rate}: {fall['slow'][0]}")
            # The noise of short steps: the test of the game reads 180 from it.
            noise = {"30": 180.0, "20": 180.0, "60": 45.0, "175": 20.0, "uneven": 75.0}[rate]
            expect(fall["noise"][0] <= noise * 1.01, f"noise at {rate}: {fall['noise'][0]}")
            if rate in ("60", "175"):
                # The test of the game reads 75 from this command at 175 FPS.
                expect(fall["command"][0] < 20, f"command at {rate}: {fall['command'][0]}")
            expect(fall["steady"][0] < 0.1, f"steady ride at {rate}: {fall['steady'][0]}")
            expect(fall["reset"] == [0], f"reset at {rate}")
            expect(fall["away"] == [0, 1] and fall["asleep"] == [0], f"other rules at {rate}")
            code, text, _ = run(exe, "filter", rate, MS_BIKE_FILTER_TIME="1")
            expect(code == 0, "filter ends")
            for line in text.splitlines():
                if line.startswith("at"):
                    # The rate of a value that went past its end is not a number.
                    steer, pull = [float(v) if re.fullmatch(r"-?\d+\.\d+", v) else 0.0 for v in line.split()[3::2]]
                    expect(close(steer, STEER, 0.01) and close(pull, PULL, 0.03), f"filter at {rate}: {line}")
        for rate in ("30", "175"):
            on, off = (run(exe, "filter", rate, MS_BIKE_FILTER_TIME=switch)[1] for switch in "10")
            expect((on == off) == (rate == "30"), f"bytes of the filters at {rate}")
        code, text, _ = run(exe, "drive", MS_RIDER_NEXT_STEP="1")
        expect(text.split()[1::2] == ["0.012500", "0.012500", "0.006250", "0.050847", "0.000000"], f"drive: {text}")
        # 0.4 s are 12 frames of the console.
        for rate in ("30", "60", "175", "uneven", "20"):
            shake = values(run(exe, "shake", rate, MS_CAMERA_SHAKE_TIME="1")[1])
            expect(close(shake["phase"][0], 6.0, 0.001) and close(shake["phase"][1], 42.0, 0.001), f"shake phase at {rate}: {shake}")
            expect(close(shake["impact"][0], 100 * 0.85 ** 12, 0.002), f"shake impact at {rate}: {shake}")
            expect(close(shake["daze"][0], 60 - 12 * 0.8, 0.001), f"shake daze at {rate}: {shake}")
            # The strength follows an impact that decays in steps of the frame.
            expect(13 < shake["strength"][0] < 27 and shake["strength"][0] == shake["strength"][1],
                   f"shake strength at {rate}: {shake}")
            expect(shake["pause"] == [0] and shake["none"] == [0], f"shake at rest at {rate}: {shake}")
            slow = values(run(exe, "shake", rate, "slow", MS_CAMERA_SHAKE_TIME="1")[1])
            # The console shakes per frame in slow motion too.
            expect(close(slow["phase"][0], 6.0, 0.001) and close(slow["daze"][0], 60 - 12 * 0.8, 0.001), f"slow shake at {rate}: {slow}")
            text = run(exe, "lean", rate, MS_RIDER_LEAN_TIME="1")[1]
            for line, part in zip(text.splitlines(), (0.065, 0.05, 0.05)):
                kept = (1 - part) ** 12
                wanted = [0.6 - kept, 0.8 * kept] * 2
                expect(line.startswith("lean") and all(abs(float(v) - w) < 0.0005 for v, w in zip(line.split()[1:], wanted)),
                       f"lean at {rate}: {line} wanted {wanted}")
            expect(len(text.splitlines()) == 3, f"lean at {rate}: {text}")
        for rate in ("30", "175"):
            on, off = (run(exe, "lean", rate, "no pause", MS_RIDER_LEAN_TIME=switch)[1] for switch in "10")
            expect((on == off) == (rate == "30"), f"bytes of the lean at {rate}")
        # The bike stands as deep in its tyres as on the console (107 mm). Without the
        # switch it is 25 mm higher at 60 and 39 mm at 175 frames per second. The mean
        # speed is right; its course inside the step leaves 6 mm.
        console = values(run(exe, "rest", "30")[1])
        for rate in ("30", "60", "175", "uneven", "20"):
            text = run(exe, "rest", rate, MS_VEHICLE_GRAVITY_TIME="1")[1]
            rest = values(text)
            if rate != "20":
                expect(abs(rest["depth"][0] - console["depth"][0]) < 0.0065, f"rest at {rate}: {text} console {console}")
            expect(close(rest["load"][0], 180 * 9.81, 0.05), f"load at {rate}: {text}")
            expect("changes" not in text and "differ" not in text, f"speeds at {rate}: {text[:200]}")
            # 9.81 x (1/30 - 0.006) / 2 on top of the speed of the body.
            expect(rest["alone"] == [2] and rest["other"] == [2] and rest["start"] == [1.1341] and rest["pause"] == [1]
                   and rest["phases"] == [0], f"vehicles at {rate}: {text}")
        for rate in ("30", "20", "175"):
            on, off = (run(exe, "rest", rate, MS_VEHICLE_GRAVITY_TIME=switch)[1].split("alone")[0] for switch in "10")
            expect((on == off) == (rate != "175"), f"bytes of the vehicles at {rate}")
        # The AI drivers: 6 s are 180 frames of the console, in slow motion too.
        # The steering settles as at 30 frames per second.
        for rate in ("30", "60", "175", "uneven", "20"):
            for slow in ((), ("slow",)):
                text = run(exe, "ai", rate, *slow, MS_AI_TICK="1")[1]
                ai = {line.split()[0]: [float(v) for v in line.split()[1:]] for line in text.splitlines()}
                expect(ai["runs"][0] == ai["runs"][1] and abs(ai["runs"][0] - (120 if rate == "20" else 180)) <= 1,
                       f"AI runs at {rate} {slow}: {text}")
                expect(ai["swing"][0] < 0.12 or rate == "20", f"AI steering at {rate} {slow}: {text}")
                expect(-1e-6 < ai["lag"][0] < 0.04 and ai["other"] == [1] and ai["pause"] == [5, 1], f"AI time at {rate} {slow}: {text}")
        expect(float(run(exe, "ai", "175")[1].split()[1]) > 0.3, "the model of the AI swings without the switch")
        for rate in ("30", "20"):
            on, off = (run(exe, "ai", rate, MS_AI_TICK=switch)[1] for switch in "10")
            expect(on == off, f"AI at {rate}: {on} {off}")
        # The cameras: the distance to the vehicle at the same times as at 30 frames
        # per second, and what counts per call: 4 s are 120 calls of the console.
        def camera(*arguments, **values):
            seen = {}
            for line in run(exe, "camera", *arguments, **values)[1].splitlines():
                seen.setdefault(line.split()[0], []).append([float(v) for v in line.split()[1:]])
            return seen
        console = camera("30")
        worst = lambda seen: max(abs(a[0] - b[0]) for a, b in zip(seen["gap"], console["gap"], strict=True))
        for rate in ("60", "175", "uneven"):
            for slow in ((), ("slow",)):
                seen = camera(rate, *slow, MS_CAMERA_FOLLOW_TIME="1")
                expect(worst(seen) < 0.25, f"camera at {rate} {slow}: {worst(seen):.3f} m")
                expect(close(seen["way"][0][0], 132, 0.05), f"way of the camera at {rate} {slow}: {seen['way']}")
                expect(all(close(a, b, 0.01 * b + 1e-4) for a, b in zip(seen["filters"][0], console["filters"][0])),
                       f"filters of the camera at {rate} {slow}: {seen['filters']} {console['filters']}")
                expect(seen["kept"] == [[1]] and seen["pause"] == [[0.016667]], f"numbers of the camera at {rate} {slow}")
                expect(rate == "uneven" or abs(seen["fixed"][0][0] * int(rate) - 0.5) < 2e-3, f"fixed camera at {rate} {slow}: {seen['fixed']}")
        expect(worst(camera("175")) > 0.6, f"camera without the switch: {worst(camera('175')):.3f} m")
        expect(camera("30", MS_CAMERA_FOLLOW_TIME="1") == console, "camera at 30")
        # A camera on a path: 10 s are 300 places, and no step is longer than the 1 of
        # the game. At 20 frames per second and in a stall it stays behind, as in the game.
        for rate in ("30", "60", "175", "uneven", "20"):
            text = run(exe, "path", rate, MS_CAMERA_PATH_TIME="1")[1]
            path = {line.split()[0]: [float(v) for v in line.split()[1:]] for line in text.splitlines()}
            way = 200 if rate == "20" else 300
            expect(all(abs(v - way) < 0.5 for v in path["way"]) and path["largest"][0] <= 1.001, f"path at {rate}: {text}")
            expect(path["stall"] == [1] and path["still"] == [0] and path["jump"] == [7] and path["rest"] == [7]
                   and path["other"] == [8] and path["even"] == [0.25] and path["hook2"] == [1, 0.24, 1] and path["hook1"] == [1, 1, 1], f"path at {rate}: {text}")
        # The switch of the set: each correction without a value of its own.
        for mode, name in (("fall", "MS_RIDER_FALL_TIME"), ("filter", "MS_BIKE_FILTER_TIME"), ("drive", "MS_RIDER_NEXT_STEP"),
                           ("shake", "MS_CAMERA_SHAKE_TIME"), ("lean", "MS_RIDER_LEAN_TIME"), ("rest", "MS_VEHICLE_GRAVITY_TIME"),
                           ("ai", "MS_AI_TICK"), ("camera", "MS_CAMERA_FOLLOW_TIME"), ("path", "MS_CAMERA_PATH_TIME")):
            alone, both, none, off = (run(exe, mode, "175", **values)[1] for values in (
                {name: "1"}, {"MS_SHORT_STEPS": "1"}, {}, {"MS_SHORT_STEPS": "1", name: "0"}))
            expect(alone == both != none == off, f"MS_SHORT_STEPS and {name}")
        code, text, _ = run(exe, "smooth")
        largest, farthest, end, step, hold, faster = (int(v) for v in re.findall(r"-?\d+", text))
        # Frames of 4.9 to 18 ms: two steps in a row differ by less than 1.5 ms.
        expect(largest < 1500 and farthest < 25000, f"even step: {text}")
        # After a stall the game catches up at 1.15 times its speed.
        expect(faster in (149, 150), f"catch up: {text}")
        expect(abs(end) < 20000 and abs(step - 16667) < 100 and abs(hold - 16667) < 100, f"wall clock: {text}")
        return found

    exe = build(out / "base", sources)
    found = problems(exe)
    assert not found, "\n".join(found)
    # Without the switches: the test of the game, which depends on the rate.
    off = values(run(exe, "fall", "175")[1])
    assert close(off["push"][0], 40.0 * 30 / 175, 0.01) and close(off["hit"][0], 90.0, 0.01), off
    off = run(exe, "drive")[1].split()[1::2]
    assert off == ["0.012500"] * 4 + ["0.000000"], off
    for name in SWITCHES[1:]:
        assert run(exe, "fall", "30", **{name: "2"})[0] != 0 or name not in ("MS_RIDER_FALL_TIME", "MS_RIDER_FALL_LOG"), name
    code, text, log = run(exe, "fall", "60", MS_RIDER_FALL_LOG="1", MS_RIDER_FALL_TIME="1")
    assert "[fall] rider=00000100 FALLS" in log and " rides calls=" in log, log[:400]

    failed = []
    for index, (name, (file, old, new)) in enumerate(MUTANTS.items()):
        assert sources[file].count(old) == 1, f"mutant {name}: {sources[file].count(old)} places"
        mutant = build(out / f"mutant{index}", dict(sources, **{file: sources[file].replace(old, new)}))
        if not problems(mutant):
            failed.append(name)
    assert not failed, "These mutants pass: " + ", ".join(failed)
    print(f"PASS short steps: 5 rates, {len(MUTANTS)} mutants")


if __name__ == "__main__":
    sys.exit(main())
