"""Mode 3 of MS_POSE_INTERPOLATION: one presentation time for bike, rider and camera (issue 561).

The fixture scripts/fixtures/pose_presentation_fixture.cpp runs the module with
a small simulation: a bike that speeds up, a rider that leans after it, a chase
camera on a spring, a wheel with 2.2 rad per tick. The check runs it with the
switch off, in mode 2 and in mode 3 and tests:

1. The simulation. The hash of its bytes after each present is the same in mode
   3 and with the switch off: every write is restored, and no update reads a
   blended pose. In mode 2 the hashes differ.
2. The picture of mode 3. Every shown value is the value at one time: the blend
   of the two true poses around it, with the weight of the clock of the ticks.
   The bike, the scene root of the rider, its bones, the camera and the field of
   view use the same two ticks and the same weight. The exhaust flame stays at its
   place on the bike. The wheel keeps its length and turns on the shorter way. A
   frame between two ticks runs no sync and no
   evaluate of the game: at 175 presents per second four of five frames.
3. The picture of mode 2 fails test 2: the camera and the bones step by ticks.
The loose part of a wreck, 20 m beside a bike that turns, keeps its own
   path in the world. So does a part that is its own root since it broke off, and
   a part that the game places from its rigid body before the sync of the vehicle.
   A hub that breaks off and goes back on moves from the one place to the other.
   A reset between the evaluate and the Render puts a part back on the bike.
4. A thrown rider: the character update moves the base of the rider away from the
   bike. A cut, another camera and a respawn show the new pose at once. A Render
   without the game update and a paused game show the live pose.
5. Mode 3 without MS_UPDATE_PER_TICK=1 stops with a message.
6. Each mutant of the module fails.

Run: python scripts/check_pose_presentation.py
"""
import argparse
import math
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import check_pose_interpolation as base

ROOT = Path(__file__).resolve().parents[1]
MODULE = ROOT / "src/motorstorm/pose_interpolation.cpp"
FIXTURE = ROOT / "scripts/fixtures/pose_presentation_fixture.cpp"
VARIABLE = "MS_POSE_INTERPOLATION"
SCENARIOS = ("fast", "sixty", "deck", "threes", "uneven", "cut", "swap", "respawn", "again", "pause", "paced", "thrown", "wreck")
EVENT = 9            # the tick of the cut, of the other camera and of the respawn
TURN = 2.2           # rad per tick of the wheel
LAST_BODY = 13       # the tick that puts the part with a body back on the bike
NUMBER = r"(-?[0-9.]+)"
TICK = re.compile(rf"T k=(\d+) b={NUMBER} r={NUMBER} n={NUMBER} c={NUMBER} v={NUMBER} p={NUMBER} g={NUMBER} h={NUMBER}")
FRAME = re.compile(rf"F b={NUMBER} w={NUMBER},{NUMBER} l={NUMBER} r={NUMBER} q={NUMBER} n={NUMBER} x={NUMBER} c={NUMBER} v={NUMBER} p={NUMBER} o={NUMBER},{NUMBER} e={NUMBER},{NUMBER} g={NUMBER},{NUMBER} h={NUMBER} "
                   rf"S=([0-9a-f]+) k=(\d+) t=(\d+) a={NUMBER} i=(\d+) u=(\d+) w=(\d+) z=(\d+)")


def run(exe, environment, scenario, mode):
    child = dict(environment, MS_PHYSICS_HZ="30", MS_FRAME_TICKS="1")
    child.update({VARIABLE: mode, "MS_POSE_INTERPOLATION_LOG": "0"})
    done = subprocess.run([str(exe), scenario], env=child, capture_output=True, text=True, timeout=60)
    # The character tick module reports its mode at the exit.
    noise = [line for line in done.stderr.splitlines() if not line.startswith("[chartick] ")]
    assert done.returncode == 0 and not noise, f"{scenario} {mode}: {done.returncode} {done.stderr[-300:]}"
    ticks = {0: dict(b=0.0, r=0.0, n=0.0, c=-5.0, v=1.0, p=10.0, g=5.0, h=0.7)}
    for match in TICK.finditer(done.stdout):
        ticks[int(match[1])] = dict(zip("brncvpgh", (float(match[i]) for i in range(2, 10))))
    frames = [dict(zip(("b", "wy", "wz", "l", "r", "q", "n", "x", "c", "v", "p", "oy", "oz", "e", "ey", "g", "gy", "h"), (float(m[i]) for i in range(1, 19))),
                   s=m[19], k=int(m[20]), t=int(m[21]), a=float(m[22]), u=int(m[24]), w=int(m[25]), z=int(m[26])) for m in FRAME.finditer(done.stdout)]
    assert frames, done.stdout[-300:]
    return ticks, frames


def picture_problems(scenario, ticks, frames):
    """The frames whose shown values are not one time of the simulation."""
    problems = []
    before, span, start, lost = 0, 1, None, False
    shown, lag, at, runs, times = 0.0, 0.0, 0, False, []  # the clock of the shown time
    place, gaps = 0, [0.0] * 8
    for index, frame in enumerate(frames):
        k = frame["k"]
        # The pair ends with a Render without an update or in a paused game. The
        # next tick makes a new one.
        lost = (lost and k == before) or (scenario == "again" and index in (12, 13)) or \
            (scenario == "pause" and 30 <= index < 38)
        if lost:
            if k > before:
                start, span = before, k - before
            weight, first = 1.0, k
        else:
            if k > before:
                start, span = before, k - before
            # The shown time moves on by the wall time between the ends of two
            # Renders: the first blend and the mean time from there, for each
            # place after a tick. 5 percent of its distance to the clock of the
            # ticks, less the mean time of a frame, comes on top.
            place = 0 if k > before else min(place + 1, 7)
            end = frame["w"] + int(gaps[place])
            step = min(8.0, (end - at if runs else frame["u"]) * 30 / 1e6)
            at = end
            if k:
                gaps[place] += (0.1 if gaps[place] else 1.0) * (min(frame["z"] - frame["w"], 1e6 / 30) - gaps[place])
            lag += (0.05 if runs else 1.0) * (step - lag)
            wanted = frame["a"] + frame["t"] - lag
            after = shown + step - (span if k > before else 0)
            shown = after + 0.05 * (wanted - after) if runs and abs(wanted - after) <= 1.0 else wanted
            weight = min(1.0, max(0.0, (shown + span - 1.0) / span))
            first = k if start is None else start
        runs, before = k > 0 and not lost, k
        times.append(first + weight * (k - first))
        moved = scenario == "respawn" and first < EVENT <= k
        cut = scenario in ("cut", "swap") and first < EVENT <= k
        if k and max(abs(frame["oy"] - 20.0), abs(frame["oz"])) > 2e-3:
            problems.append(f"frame {index}: the part of the wreck is at {frame['oy']}, {frame['oz']}")
        if k and max(abs(frame["e"] - frame["p"]), abs(frame["ey"] - 20.0)) > 2e-3:
            problems.append(f"frame {index}: the part that broke off is at {frame['e']}, {frame['ey']}")
        if k and scenario != "wreck" and abs(frame["gy"] - 30.0) > 2e-3:
            problems.append(f"frame {index}: the part with a body is at height {frame['gy']}")
        for name in "brncvpgh":
            if name == "g" and scenario == "wreck" and first < LAST_BODY <= k:
                # The part goes back on the bike, and follows it at once.
                if abs(frame["g"] - frame["b"] - 1.5) > 2e-3:
                    problems.append(f"frame {index}: the part on the bike is at {frame['g']}, the bike at {frame['b']}")
                continue
            w = 1.0 if (moved and name != "n") or (cut and name in "cv") else weight
            wanted = ticks[first][name] + w * (ticks[k][name] - ticks[first][name])
            if abs(frame[name] - wanted) > 2e-3:
                problems.append(f"frame {index} (tick {k}, weight {weight:.3f}): {name} is {frame[name]}, "
                                f"expected {wanted:.6f}")
        angle = TURN * (k if moved else first + weight * (k - first))
        if k - first > 1:
            # The turn of 2 or 3 ticks is above half a turn: the shorter way.
            whole = TURN * (k - first)
            angle = TURN * first + weight * (math.remainder(whole, 2 * math.pi))
            angle = TURN * k if moved else angle
        if abs(frame["q"] - frame["r"]) > 2e-3:
            problems.append(f"frame {index}: the base of the rider is at {frame['q']}, its root at {frame['r']}")
        # The flame stays 2 m behind the bike once an evaluate placed it. The live
        # pose of a frame without a pair leaves it at the place of the last evaluate.
        if k and not lost and abs(frame["x"] - (frame["b"] - 2.0)) > 2e-3:
            problems.append(f"frame {index}: the flame is at {frame['x']}, the bike at {frame['b']}")
        if abs(frame["l"] - 1.0) > 1e-3:
            problems.append(f"frame {index}: the wheel has the length {frame['l']}")
        elif max(abs(frame["wy"] - math.cos(angle)), abs(frame["wz"] - math.sin(angle))) > 4e-3:
            problems.append(f"frame {index}: the wheel turns to {frame['wy']}, {frame['wz']}")
    if scenario == "paced":
        # Each shown step is the time from the end of the Render before to the end
        # of the Render that shows it, in slow motion too.
        errors = sorted(abs((times[i] - times[i - 1]) * 1e6 / 30 - (frames[i]["z"] - frames[i - 1]["z"]))
                        for i in range(40, len(frames)))
        if errors[len(errors) * 9 // 10] > 300:
            problems.append(f"the shown time misses the frame time by {errors[len(errors) * 9 // 10]:.0f} us")
    return problems


def failures(exe, environment):
    """The failed tests of mode 3, by name."""
    failed = {}
    for scenario in SCENARIOS:
        _, off = run(exe, environment, scenario, "0")
        ticks, frames = run(exe, environment, scenario, "3")
        if [f["s"] for f in off] != [f["s"] for f in frames]:
            failed[f"{scenario}: simulation"] = "the bytes of the simulation differ"
        problems = picture_problems(scenario, ticks, frames)
        if problems:
            failed[f"{scenario}: picture"] = problems[:4]
    return failed


MUTANTS = {
    "base of the rider before its update": [
        ("    if (!presenting())\n        for (unsigned i = 0; i < s.riders", "    if (tracking())\n        for (unsigned i = 0; i < s.riders"),
        ("        if (s.rider[i].seen) capture_rider(s.rider[i], s.tick);\n        Tree", "        Tree")],
    "flames stay behind": [("    place_flames(s, *s.live);\n", "    if (s.presents == 0) place_flames(s, *s.live);\n")],
    "flame place in the world": [("            multiply(live, back, flame.place);", "            multiply(live, live, flame.place);")],
    "old root of a loose part": [("    for (unsigned i = 0; i < h.flags; ++i) vm_write8(h.flag[i].hierarchy + hierarchy_topology, 1);\n", "    (void)hierarchy_topology;\n")],
    "no loose parts": [("            if (presenting()) blend_free_parts(s, v, saved, a);\n", "            (void)blend_free_parts;\n")],
    "part relative to the live vehicle": [("!world_of(v, parent, pose_shown, base)", "!world_of(v, parent, 1, base)")],
    "part at its last tick": [("        if (far_step(s, from, to)) shown = to;", "        if (s.syncs) shown = to;")],
    "part keeps its first setter": [("part->last != kind_world || !part->has_p0", "part->last == kind_world || !part->has_p0")],
    "part of a rigid body without a pair": [("    else if (presenting()) record_body(", "    else if (!tracking()) record_body(")],
    "new part without its old place": [("        m.has_p1 = m.parent != node;", "        m.has_p1 = false;")],
    "part on its vehicle keeps its pair": [("        if (presenting()) drop_attached_parts(s, v);\n", "        (void)drop_attached_parts;\n")],
    "restore over a reset": [("        if (!std::memcmp(now, node.shown, matrix_bytes)) copy", "        copy"), ("        else ++s.nodes_kept;\n", "")],
    "restore nothing between the ticks": [("    place_flames(s, *s.live);\n    keep_shown(*s.live);\n", "    place_flames(s, *s.live);\n")],
    "dirty tree is clean after the restore": [("        if (h.flag[i].flag) vm_write8", "        if (h.flag[i].flag == 2) vm_write8")],
    "tree is clean after a frame between the ticks": [("hierarchy_flag) | (h.between ? f.flag : 0)", "hierarchy_flag) | (h.between ? 0 : 0)")],
    "blend across two parents": [("        if (presenting()) follow_parents(s, v);\n", "        (void)follow_parents;\n")],
    "old place without the old parent": [("            multiply(m.p0, base, place);", "            place = m.p0;")],
    "old place without the new parent": [("                multiply(world, back, place);", "                place = world;")],
    "part without its parents": [("        if (parent == node) return finite_all(out.v, matrix_floats);", "        if (parent == node || !depth) return finite_all(out.v, matrix_floats);")],
    "flame not restored": [("            save_hierarchy_flag(h, flame.hierarchy);\n", "")],
    "no blend between the ticks": [("    if (presenting() && between && s.held_pairs && !s.frame_active) {",
                                    "    if (presenting() && !between && s.held_pairs && !s.frame_active) {")],
    "no evaluate between the ticks": [("        evaluate_between(s, ctx);\n", "        if (!s.presents) evaluate_between(s, ctx);\n")],
    "pair without an update": [("presenting() && between && s.held_pairs", "presenting() && (between || s.presents) && s.held_pairs")],
    "pair never ends": [("    s.held_pairs = apply;\n", "    s.held_pairs = s.held_pairs || apply;\n")],
    "camera steps between the ticks": [("    if (update_per_tick::between_ticks()) return;\n", "")],
    "phase of the frame before": [("presenting() ? s.shown : phase", "s.presents + 1 ? phase : s.shown + phase")],
    "no lag": [("clock.plan.ticks - s.shown_lag;", "clock.plan.ticks - 0.0 * s.shown_lag;")],
    "shown time from the clock of the ticks": [("std::fabs(miss) > 1.0 ? wanted", "std::fabs(miss) > 0.0 ? wanted")],
    "shown time without the pull": [("next + shown_pull * miss;", "next + 0.0 * miss;")],
    "shown time follows the slow motion": [("std::clamp(wall * per_us, 0.0, most)", "std::clamp(wall * per_us * clock.lastRate, 0.0, most)")],
    "shown time from blend to blend": [("static_cast<std::int64_t>(s.shown_gap[s.shown_place]);", "static_cast<std::int64_t>(0.0 * s.shown_gap[s.shown_place]);")],
    "one gap for all places": [("s.ticked ? 0 : std::min(s.shown_place + 1, State::shown_places - 1);", "0;")],
    "shown time counts no tick": [("(s.ticked ? s.span : 0u)", "(s.ticked ? 1u : 0u)")],
    "shown time through a pause": [("    s.shown_runs = s.shown_ready;\n", "")],
    "shown time once": [("    s.shown_ready = false;\n    give_tail", "    give_tail")],
    "ticks of the last sync": [("physics_clock::clock().before.ticks : 0;", "s.span : 0;")],
    "character update in a window": [("    if (presenting()) {\n        // Mode 3: the update reads the true pose.\n"
                                      "        game_original_pose_character_update(ctx);",
                                      "    if (presenting()) {\n        run_window(ctx, character_bit, false, "
                                      "game_original_pose_character_update);")],
    "camera update in a window": [("    const std::uint64_t toc = ctx->gpr[2];\n    game_original_pose_camera_update(ctx);",
                                   "    const std::uint64_t toc = ctx->gpr[2];\n    run_window(ctx, camera_bit, false, "
                                   "game_original_pose_camera_update);")],
    "rider base as a pointer": [("    return r.self + rider_base;", "    return vm_read32(r.self + rider_base - 0x10 + 0x90);")],
    "no scene nodes of the rider": [("        if (presenting()) blend_trees(s, h, a);\n",
                                     "        if (presenting() && s.syncs == 0) blend_trees(s, h, a);\n")],
    "no bones": [("    if (presenting() && system) blend_bones(state(), system);",
                  "    if (presenting() && !system) blend_bones(state(), system);")],
    "no camera": [("    if (presenting() && bit == render_bit) w.written += blend_camera(s, w, a);",
                   "    if (presenting() && bit == 0) w.written += blend_camera(s, w, a);")],
    "camera in the evaluate window": [("    if (presenting() && bit == render_bit) w.written",
                                       "    if (presenting() && bit == evaluate_bit) w.written")],
    "no field of view": [("written += blend(c.record, 1, &c.fov_p0, a);", "written += 1;")],
    "cut ignored": [("    if (camera_has_cut(ctx)) c.has_p0 = false;", "    (void)camera_has_cut(ctx);")],
    "other camera ignored": [("    if (c.record != record || c.sync + 1 < s.syncs) c.has_p0 = c.has_p1 = false;",
                              "    if (c.sync + 1 < s.syncs) c.has_p0 = c.has_p1 = false;")],
    "far step ignored": [("    return !(x * x + y * y + z * z <= limit * limit);",
                          "    return x * x + y * y + z * z < 0.0f * limit;")],
    "far step of one tick for all": [("far_per_tick * static_cast<float>(s.span > 0 ? s.span : 1u)",
                                      "far_per_tick * (s.span > 0 ? 0.1f : 1.0f)")],
    "axes on a line": [("    if (!presenting()) return blend(address, matrix_floats, p0, weight);",
                        "    if (address) return blend(address, matrix_floats, p0, weight);")],
    "turn on the longer way": [("dot < 0.0f ? -1.0f : 1.0f;", "dot < 0.0f ? 1.0f : -1.0f;")],
    "turn backwards": [("        a = std::sin((1.0f - w) * angle) / s;\n        b = std::sin(w * angle) / s;",
                        "        b = std::sin((1.0f - w) * angle) / s;\n        a = std::sin(w * angle) / s;")],
    "tree moves p0 in each pass": [("        if (s.tick) {\n            std::memcpy(t->p0",
                                    "        if (s.ran_ticks) {\n            std::memcpy(t->p0")],
    "camera moves p0 in each pass": [("    if (s.tick) {\n        c.p0 = c.p1;", "    if (s.ran_ticks) {\n        c.p0 = c.p1;")],
    "bones move p0 without a tick": [("        if (s.ticked) {\n", "        if (s.presents) {\n")],
    "audio inside the hook": [("    const TailCall tail = take_tail();\n    learn_shown_gap(s);",
                               "    const TailCall tail = nullptr;\n    learn_shown_gap(s);")],
    "audio between the ticks": [("    give_tail(tail, between);\n", "    give_tail(tail, false);\n")],
    "no audio": [("    give_tail(tail, between);\n", "    (void)tail;\n")],
    "ticked stays": [("    s.ticked = false;\n", "")],
    "camera not restored": [("    if (save_matrix(w, c.record + camera_matrix)) written",
                             "    if (c.record) written")],
    "tree flag stays down": [("            vm_write8(t.hierarchy + hierarchy_flag, 1);\n",
                              "            vm_write8(t.hierarchy + hierarchy_flag, 0);\n")],
    "tree not restored": [("            save_hierarchy_flag(h, t.hierarchy);\n", "")],
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--module", type=Path, default=MODULE, help="another text of the module")
    parser.add_argument("--out", type=Path, default=ROOT / "build/self-tests/pose-presentation")
    arguments = parser.parse_args()
    out = arguments.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    environment, compiler, msvc = base.toolchain()
    (out / "ppu_recomp.h").write_text(base.HEADER, encoding="utf-8")
    text = arguments.module.read_text(encoding="utf-8")

    def build(name, source):
        work = out / name
        work.mkdir(exist_ok=True)
        module = work / "module.cpp"
        module.write_text(source, encoding="utf-8")
        exe = work / "fixture.exe"
        command = base.compile_command(compiler, msvc, work, exe, [out, ROOT / "src/motorstorm"],
                                       [module, FIXTURE], False, True)
        built = subprocess.run(command, env=environment, capture_output=True, text=True, cwd=work)
        assert built.returncode == 0, f"{name}: {(built.stdout + built.stderr)[-3000:]}"
        return exe

    exe = build("module", text)
    failed = failures(exe, environment)
    assert not failed, failed

    # Mode 2 on the same scenarios: the defect of issue 561.
    for scenario in ("fast", "sixty", "deck"):
        _, off = run(exe, environment, scenario, "0")
        ticks, frames = run(exe, environment, scenario, "2")
        assert [f["s"] for f in off] != [f["s"] for f in frames], f"{scenario}: mode 2 keeps the simulation"
        problems = picture_problems(scenario, ticks, frames)
        assert any(": c is" in p for p in problems) and any(": n is" in p for p in problems), scenario

    # Without the update per tick no frame between two ticks can blend.
    child = dict(environment, MS_PHYSICS_HZ="30", MS_FRAME_TICKS="1", FIXTURE_UPDATE_OFF="1", **{VARIABLE: "3"})
    refused = subprocess.run([str(exe), "fast"], env=child, capture_output=True, text=True, timeout=60)
    assert "X message=MS_POSE_INTERPOLATION=3 requires MS_UPDATE_PER_TICK=1" in refused.stdout, refused.stdout[-300:]

    def mutate(item):
        name, replacements = item
        source = text
        for old, new in replacements:
            assert source.count(old) == 1, f"mutant {name}: {source.count(old)} places"
            source = source.replace(old, new)
        try:
            return name, bool(failures(build("mutant-" + re.sub(r"\W+", "-", name), source), environment))
        except AssertionError as error:
            if "error" in str(error) and ".cpp" in str(error):
                raise
            return name, True  # the fixture stopped

    with ThreadPoolExecutor(4) as pool:
        survived = [name for name, caught in pool.map(mutate, MUTANTS.items()) if not caught]
    assert not survived, f"mutants survived: {survived}"
    print(f"PASS pose presentation: {len(SCENARIOS)} scenarios, {len(MUTANTS)} mutants")


if __name__ == "__main__":
    main()
