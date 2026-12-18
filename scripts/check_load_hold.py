"""Check the hold of the end of GAME_MODE_INTRO (MS_LOAD_HOLD_TICKS, issue 333).

The wrapper of GAMEFLOWMANAGER::onMsgUpdate puts the four writes of the exit
of GAME_MODE_INTRO (state 9) back after each call that leaves the state before
base + n plan ticks. base is the plan tick at the entry into INTRO.
src/motorstorm/load_hold.h holds the rule. The script builds
scripts/fixtures/load_hold_harness.cpp with that header on a fake guest
memory. The eleven modes cover the switch off, the value 0, an exit before
base + n, an exit at base + n, an exit after base + n, a second race with
INTRO, a restart without INTRO, the skip byte, a late base, an exit outside
the wrapper and the text of the switch. A bad value of the switch stops the
harness with its message. Each mutant of the header must fail a mode or the
build. The text audits cover the wiring in src/motorstorm/frame_time.cpp, the
launcher, the step of the workflow in the two jobs after the plan input step,
the adjacency in scripts/check_update_per_tick.py, the docs and the switch
page. Each mutant of an audit must fail it.
With --generated DIR the script also compares the lifted code: the exit of
INTRO, the entry into INTRO, the exit of INIT_COUNTDOWN and the writers of
the byte at GlobalVars + 0x209.
With --old-tree DIR the script runs only the text audits on the files under
DIR. The text of 71d736f2 has no switch, so that run exits with 1 and names
the lines. That is the negative control of the audits.
"""
import argparse
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
HEADER = ROOT / "src/motorstorm/load_hold.h"
HARNESS = ROOT / "scripts/fixtures/load_hold_harness.cpp"
OUT = ROOT / "build/self-tests/load-hold"

SWITCH = "MS_LOAD_HOLD_TICKS"
LINE = "[loadhold] signal_tick={} release_tick={} held_ticks={} state=10\n"
FINAL = "switch=30 writes={writes} state={state} intro={intro} skip={skip} camera={camera}\n"
OFF = "switch=0 writes=0 state=10 intro=1 skip=0 camera=1\n"
RACE = FINAL.format(writes=0, state=10, intro=1, skip=0, camera=1)
MESSAGE = f"ERROR {SWITCH} must be an integer of 0 or more\n"

# mode: the value of the switch (None: unset), the lines before "MODE <mode> ok".
#   off       The switch is unset. The wrapper does not read or write.
#   zero      0: the wrapper saves and checks each call.
#   early     The entry at tick 10, the exit at tick 20, the release at tick 40.
#   edge      The exit at tick 40: base + n.
#   late      The exit at tick 55.
#   second    The first race: the entry at 10, the release at 40. The second
#             race: the plan tick starts again, the entry at 7, the exit at 12,
#             the release at 37.
#   restart   PRE_INTRO goes to POST_INTRO.
#   skip      The skip byte at tick 15, the release at tick 40.
#   latebase  The first call in INTRO at tick 50, the exit at 60.
#   outside   The first INTRO ends at tick 25 outside the wrapper. The second
#             INTRO starts at tick 100 outside the wrapper: its exit is at 110.
#   value     The text of the switch.
MODES = {
    "off": (None, (OFF,)),
    "zero": ("0", (OFF,)),
    "early": ("30", (LINE.format(20, 40, 20), FINAL.format(writes=80, state=10, intro=1, skip=0, camera=1))),
    "edge": ("30", (LINE.format(40, 40, 0), RACE)),
    "late": ("30", (LINE.format(55, 55, 0), RACE)),
    "second": ("30", (LINE.format(20, 40, 20), LINE.format(12, 37, 25),
                        FINAL.format(writes=180, state=10, intro=1, skip=0, camera=1))),
    "restart": ("30", (FINAL.format(writes=0, state=13, intro=1, skip=0, camera=1),)),
    "skip": ("30", (LINE.format(15, 40, 25), FINAL.format(writes=100, state=10, intro=1, skip=0, camera=1))),
    "latebase": ("30", (LINE.format(60, 80, 20), FINAL.format(writes=80, state=10, intro=1, skip=0, camera=1))),
    "outside": ("30", (LINE.format(110, 130, 20), FINAL.format(writes=100, state=10, intro=1, skip=0, camera=1))),
    "value": (None, ("[<unset>] 0\n", "[0] 0\n", "[7] 7\n", "[30] 30\n", "[ 5] 5\n",
                     *[f"[{text}] {SWITCH} must be an integer of 0 or more\n" for text in ("", "abc", "-3", "1x", "5 ")],
                     "switch=0 writes=0 state=0 intro=0 skip=0 camera=0\n")),
}

# The mutants of the header: name: (before, after). Each must fail a mode or
# the build. The anchors are unique in the header.
HEADER_MUTANTS = {
    "no hold": ("        if (tick - base_ < ticks_) {\n", "            if (false) {\n"),
    "off by one": ("        if (tick - base_ < ticks_) {\n", "            if (tick - base_ <= ticks_) {\n"),
    "base not the entry": ("            base_ = now == kStateIntro ? tick : -1;\n", "            base_ = now == kStateIntro ? 0 : -1;\n"),
    "base kept outside intro": ("            base_ = now == kStateIntro ? tick : -1;\n",
                                "            if (now == kStateIntro) base_ = tick;\n"),
    "no late base": ("        if (base_ < 0) base_ = tick;\n", ""),
    "signal not the first exit": ("        if (signal_ < 0) signal_ = tick;\n", "        signal_ = tick;\n"),
    "state word stays": ("            memory.write32(self + kFlowState, saved.state);\n", ""),
    "intro byte stays": ("            memory.write8(self + kIntroDone, saved.introDone);\n", ""),
    "skip byte stays": ("            memory.write8(self + kSkipIntro, saved.skipIntro);\n", ""),
    "camera byte stays": ("            memory.write8(cameraOf(memory) + kCameraCut, saved.cameraCut);\n", ""),
    "line on each held call": ("            result.held = true;\n            return result;\n",
                               "            result.held = true;\n            result.ended = true;\n            return result;\n"),
    "held ticks from the base": ("        result.heldTicks = tick - signal_;\n", "        result.heldTicks = tick - base_;\n"),
    "zero holds": ("        if (ticks_ <= 0) return result;\n", ""),
    "zero is on": ("    if (!text || !std::strcmp(text, \"0\")) return 0;\n", "    if (!text) return 0;\n"),
    "other switch": ('std::getenv("MS_LOAD_HOLD_TICKS")', 'std::getenv("MS_LOAD_HOLD")'),
    "other exit": ("        if (now == kStateIntro) return result;\n", "        return result;\n"),
}

# rule: the file, the needles of the audit, the mutants of the text.
STEP = (f"      - name: Load hold ticks ({SWITCH})\n"
        "        run: python scripts/check_load_hold.py\n")
PLAN_INPUT = "        run: python scripts/check_plan_input.py\n"
RULES = {
    "src/motorstorm/load_hold.h": (
        (
            "constexpr std::uint32_t kCameraSystemPointerSlot = 0xE8965Cu;",
            "constexpr std::uint32_t kFlowState = 0x68u;",
            "constexpr std::uint32_t kIntroDone = 0x6Cu;",
            "constexpr std::uint32_t kSkipIntro = 0xAEu;",
            "constexpr std::uint32_t kCameraCut = 0x900u;",
            "constexpr std::uint32_t kStateIntro = 9u;",
            '"[loadhold] signal_tick=%lld release_tick=%lld held_ticks=%lld state=%u\\n";',
            'static const long value = parse(std::getenv("MS_LOAD_HOLD_TICKS"));',
            f'throw std::runtime_error("{SWITCH} must be an integer of 0 or more");',
            "        if (ticks_ <= 0) return result;",
            "            base_ = now == kStateIntro ? tick : -1;",
            "        if (base_ < 0) base_ = tick;",
            "        if (signal_ < 0) signal_ = tick;",
            "        if (tick - base_ < ticks_) {",
            "            memory.write32(self + kFlowState, saved.state);",
            "            memory.write8(self + kIntroDone, saved.introDone);",
            "            memory.write8(self + kSkipIntro, saved.skipIntro);",
            "            memory.write8(cameraOf(memory) + kCameraCut, saved.cameraCut);",
            "        result.heldTicks = tick - signal_;",
        ),
        {
            "state word": ("constexpr std::uint32_t kFlowState = 0x68u;", "constexpr std::uint32_t kFlowState = 0x6Cu;"),
            "intro byte": ("constexpr std::uint32_t kIntroDone = 0x6Cu;", "constexpr std::uint32_t kIntroDone = 0x6Du;"),
            "skip byte": ("constexpr std::uint32_t kSkipIntro = 0xAEu;", "constexpr std::uint32_t kSkipIntro = 0xADu;"),
            "camera byte": ("constexpr std::uint32_t kCameraCut = 0x900u;", "constexpr std::uint32_t kCameraCut = 0x904u;"),
            "camera slot": ("constexpr std::uint32_t kCameraSystemPointerSlot = 0xE8965Cu;", "constexpr std::uint32_t kCameraSystemPointerSlot = 0xE8965Cu + 4;"),
            "state 12": ("constexpr std::uint32_t kStateIntro = 9u;", "constexpr std::uint32_t kStateIntro = 12u;"),
            "line": ('"[loadhold] signal_tick=%lld release_tick=%lld held_ticks=%lld state=%u\\n";',
                     '"[loadhold] signal=%lld\\n";'),
            "no limit": (f'throw std::runtime_error("{SWITCH} must be an integer of 0 or more");', "        return 1;"),
        },
    ),
    "src/motorstorm/frame_time.cpp": (
        (
            '#include "load_hold.h"',
            "struct GuestMemory {\n"
            "    std::uint8_t read8(std::uint64_t address) const { return vm_read8(address); }\n"
            "    std::uint32_t read32(std::uint64_t address) const { return vm_read32(address); }\n"
            "    void write8(std::uint64_t address, std::uint8_t value) const { vm_write8(address, value); }\n"
            "    void write32(std::uint64_t address, std::uint32_t value) const { vm_write32(address, value); }\n"
            "};",
            "constexpr GuestMemory kGuestMemory;",
            "    static load_hold::Hold hold{load_hold::ticks()};",
            "bool loadHoldOn() {\n"
            "    static const bool value = [] {\n"
            "        if (!load_hold::ticks()) return false;\n"
            "        if (physics_clock::fidelityLogOn()) return true;\n",
            "    const bool hold = loadHoldOn();\n",
            "    const auto saved = hold ? loadHold().save(kGuestMemory, self) : load_hold::Saved{};\n",
            "    const auto before = !timed ? 0u : hold ? saved.state : vm_read32(self + kState);\n"
            "    game_original_game_flow_update(context);\n",
            "        const auto tick = static_cast<std::int64_t>(physics_clock::fidelityTick().load(relaxed));\n"
            "        const auto result = loadHold().after(kGuestMemory, self, saved, tick);\n"
            "        if (result.ended)\n",
            "            std::fprintf(stderr, load_hold::kLineFormat, static_cast<long long>(result.signalTick),\n",
        ),
        {
            "no include": ('#include "update_per_tick.h"\n#include "load_hold.h"\n', '#include "update_per_tick.h"\n'),
            "always on": ("    const bool hold = loadHoldOn();\n", "    const bool hold = true;\n"),
            "never on": ("    const bool hold = loadHoldOn();\n", "    const bool hold = false;\n"),
            "no log guard": ("        if (physics_clock::fidelityLogOn()) return true;\n", "        return true;\n"),
            "zero on": ("        if (!load_hold::ticks()) return false;\n", ""),
            "no save": ("    const auto saved = hold ? loadHold().save(kGuestMemory, self) : load_hold::Saved{};\n",
                        "    const auto saved = load_hold::Saved{};\n"),
            "no after": ("        const auto result = loadHold().after(kGuestMemory, self, saved, tick);\n",
                         "        const load_hold::Result result{};\n"),
            "tick of the wall": ("        const auto tick = static_cast<std::int64_t>(physics_clock::fidelityTick().load(relaxed));\n",
                                "        const auto tick = static_cast<std::int64_t>(0);\n"),
            "no line": ("        if (result.ended)\n", "        if (false && result.ended)\n"),
            "other line": ("std::fprintf(stderr, load_hold::kLineFormat,",
                          'std::fprintf(stderr, "[loadhold]\\n",'),
        },
    ),
    "scripts/run.py": (
        (
            f"    ap.add_argument('--load-hold-ticks',default='0',help=",
            "    load_hold_ticks=args.load_hold_ticks.strip()\n"
            "    if not (load_hold_ticks.isdigit() and int(load_hold_ticks)<2**31):\n"
            "        raise SystemExit('Load hold ticks must be an integer of 0 or more; no process launched')\n",
            "    if load_hold_ticks!='0':\n"
            "        identity=admitted['build_identity']\n"
            "        if (identity.get('frame_time') is not True or identity.get('sha256') != admitted['exe_sha256']\n"
            "                or args.fidelity_log!='1'):\n"
            "            raise SystemExit('Load hold ticks requires a matching --frame-time build and --fidelity-log 1; no process launched')\n",
            f"    env['{SWITCH}']=str(int(load_hold_ticks))\n",
            f"    record['environment']['{SWITCH}'] = env['{SWITCH}']\n",
        ),
        {
            "default on": ("    ap.add_argument('--load-hold-ticks',default='0',", "    ap.add_argument('--load-hold-ticks',default='1',"),
            "no value check": ("    if not (load_hold_ticks.isdigit() and int(load_hold_ticks)<2**31):\n"
                               "        raise SystemExit('Load hold ticks must be an integer of 0 or more; no process launched')\n", ""),
            "no build check": ("    if load_hold_ticks!='0':\n"
                              "        identity=admitted['build_identity']\n"
                              "        if (identity.get('frame_time') is not True or identity.get('sha256') != admitted['exe_sha256']\n"
                              "                or args.fidelity_log!='1'):\n"
                              "            raise SystemExit('Load hold ticks requires a matching --frame-time build and --fidelity-log 1; no process launched')\n",
                              ""),
            "no log check": ("                or args.fidelity_log!='1'):\n            raise SystemExit('Load hold ticks requires",
                             "                ):\n            raise SystemExit('Load hold ticks requires"),
            "no environment": (f"    env['{SWITCH}']=str(int(load_hold_ticks))\n", ""),
            "no record": (f"    record['environment']['{SWITCH}'] = env['{SWITCH}']\n", ""),
        },
    ),
    ".github/workflows/source-audit.yml": (
        (PLAN_INPUT + STEP,),
        {
            "steps removed": (PLAN_INPUT + STEP, PLAN_INPUT),
            "steps before the plan input": (PLAN_INPUT + STEP, STEP + PLAN_INPUT),
            "other name": ("Load hold ticks (MS_LOAD_HOLD_TICKS)", "Load hold (MS_LOAD_HOLD_TICKS)"),
            "other check": ("run: python scripts/check_load_hold.py", "run: python scripts/check_plan_input.py"),
        },
    ),
    "scripts/check_update_per_tick.py": (
        (
            "LOAD_HOLD_STEP = (\"      - name: Load hold ticks (MS_LOAD_HOLD_TICKS)\\n\"\n"
            "                  \"        run: python scripts/check_load_hold.py\\n\")\n",
            'before = "        run: python scripts/check_plan_input.py\\n" + LOAD_HOLD_STEP\n',
        ),
        {
            "no step": ("LOAD_HOLD_STEP = (\"      - name: Load hold ticks (MS_LOAD_HOLD_TICKS)\\n\"\n"
                        "                  \"        run: python scripts/check_load_hold.py\\n\")\n", ""),
            "other adjacency": ('before = "        run: python scripts/check_plan_input.py\\n" + LOAD_HOLD_STEP\n',
                               'before = "        run: python scripts/check_plan_input.py\\n"\n'),
        },
    ),
    "docs/NATIVE_GAME.md": (
        (
            "### Load hold of the intro (MS_LOAD_HOLD_TICKS)",
            "`MS_LOAD_HOLD_TICKS=<n>` (default off) holds the end of INTRO in the host.",
            "base is the plan tick of the call that enters",
            "`--load-hold-ticks <n>`",
            "[loadhold] signal_tick=20 release_tick=40 held_ticks=20 state=10",
            "A restart of the race goes from `PRE_INTRO` to `POST_INTRO` without INTRO",
            "`python scripts/check_load_hold.py`",
        ),
        {
            "no section": ("### Load hold of the intro (MS_LOAD_HOLD_TICKS)", "### Load hold"),
            "switch": ("`MS_LOAD_HOLD_TICKS=<n>` (default off) holds the end of INTRO in the host.",
                       "`MS_LOAD_HOLD_TICKS=<n>` is a switch."),
            "base": ("base is the plan tick of the call that enters", "base is the plan tick of the placement"),
            "launcher": ("`--load-hold-ticks <n>`", "`--load-hold <n>`"),
            "line": ("[loadhold] signal_tick=20 release_tick=40 held_ticks=20 state=10",
                     "[loadhold] signal_tick=20 release_tick=40 held_ticks=20 state=12"),
            "restart": ("A restart of the race goes from `PRE_INTRO` to `POST_INTRO` without INTRO",
                        "A restart of the race goes through INTRO"),
            "check": ("`python scripts/check_load_hold.py`", "`python scripts/check_hold.py`"),
        },
    ),
    "docs/reference/SWITCHES.md": (
        ("--load-hold-ticks",),
        {"no row": ("--load-hold-ticks", "--load-hold")},
    ),
}

# The lifted code of the debug ELF: the unit under the ppu directory of the lifted
# tree: the texts that must be in the unit.
# INTRO stays while the path is not at its end (0x392028) and the skip byte is
# 0 (0x39203C). The exit at 0x392044 writes + 0x6C, + 0x68, + 0xAE and
# CameraSystem + 0x900 (0x392074). PRE_INTRO stores 9 at 0x391704. State 12
# reads the byte at GlobalVars + 0x209 at 0x391E0C and stores 13 at 0x391E24.
LIFTED = {
    "ppu_recomp.cpp_001.cpp": (
        "        ctx->lr = 0x0039202C; func_001ECB98(ctx); DRAIN_TRAMPOLINE(ctx);\n",
        "        if ((!((ctx->cr >> 0) & 2))) goto loc_00392044;\n"
        "        ctx->gpr[0] = vm_read8(ctx->gpr[22] + 0xAE);\n",
        "loc_00392044:\n",
        "        vm_write8(ctx->gpr[22] + 0x6C, ctx->gpr[29]);\n"
        "        ctx->gpr[0] = (int64_t)(int32_t)(0);\n"
        "        vm_write32(ctx->gpr[22] + 0x68, ctx->gpr[10]);\n"
        "        vm_write8(ctx->gpr[22] + 0xAE, ctx->gpr[0]);\n",
        "loc_00392068:\n",
        "        vm_write8(ctx->gpr[9] + 0x900, ctx->gpr[29]);\n",
        "loc_003916F4:\n",
        "        ctx->gpr[10] = (int64_t)(int32_t)(9);\n",
        "loc_00391E08:\n"
        "        ctx->gpr[9] = ppc_rldicl(ctx->gpr[6], 0, 32);\n"
        "        ctx->gpr[0] = vm_read8(ctx->gpr[9] + 0x209);\n",
        "        if ((!((ctx->cr >> 0) & 2))) goto loc_00390CF4;\n"
        "        ctx->gpr[10] = (int64_t)(int32_t)(0xD);\n",
    ),
    # MotorStorm::Initialise 0x4EB348 writes 1, MotorStorm::Update 0x4EBD84
    # writes 0, MotorStorm::Finalise 0x4EB698 starts the ten updates.
    "ppu_recomp.cpp_002.cpp": (
        "        vm_write8(ctx->gpr[9] + 0x209, ctx->gpr[30]);\n",
        "        vm_write8(ctx->gpr[9] + 0x209, ctx->gpr[31]);\n",
        "        vm_write8(ctx->gpr[27] + 0x58, ctx->gpr[0]);\n",
    ),
}


def text_of(path):
    """The text of a file of the tree with the line ends of Linux."""
    return path.read_bytes().decode("utf-8").replace("\r\n", "\n")


def toolchain():
    """The build environment, the compiler and the kind of the command line."""
    environment = dict(os.environ)
    if os.name == "nt":
        import project
        environment.update(project.build_environment())
        compiler = environment.get("MV_CLANG") or environment.get("CXX") or "clang-cl"
        return environment, compiler, Path(compiler).name.lower() in {"cl", "cl.exe", "clang-cl", "clang-cl.exe"}
    # The harness is C++: the driver must link the C++ runtime (cc does not).
    return environment, environment.get("CXX", "c++"), False


def build(work, environment, compiler, msvc, header_dir):
    """Builds the harness with the header of header_dir. Returns the exe and the output."""
    exe = work / ("load_hold_harness.exe" if msvc else "load_hold_harness")
    if msvc:
        command = [compiler, "/nologo", "/std:c++17", "/EHsc", "/O2", "/W4", "/WX", "/D_CRT_SECURE_NO_WARNINGS",
                   f"/I{header_dir}", str(HARNESS), f"/Fe:{exe}", f"/Fo{work}{os.sep}"]
    else:
        command = [compiler, "-std=c++17", "-O2", "-Wall", "-Wextra", "-Werror",
                   "-I", str(header_dir), str(HARNESS), "-o", str(exe)]
    built = subprocess.run(command, capture_output=True, text=True, env=environment, timeout=600)
    return exe if built.returncode == 0 else None, built.stdout + built.stderr


def run(exe, mode, environment):
    """The process of one mode. The environment of the process holds only the value of the mode."""
    env = dict(environment)
    env.pop(SWITCH, None)
    value = MODES[mode][0]
    if value is not None:
        env[SWITCH] = value
    return subprocess.run([str(exe), mode], capture_output=True, text=True, env=env, timeout=120)


def check_harness(exe, environment):
    """The modes that fail, and a bad value of the switch that the harness accepts."""
    problems = []
    for mode, (_, lines) in MODES.items():
        started = run(exe, mode, environment)
        expected = "".join([*lines, f"MODE {mode} ok\n"])
        if started.returncode != 0 or started.stdout != expected or started.stderr:
            problems.append(f"{mode}: exit {started.returncode}, expected {expected!r}, "
                            f"stdout {started.stdout!r}, stderr {started.stderr!r}")
    bad = dict(environment)
    bad[SWITCH] = "abc"
    started = subprocess.run([str(exe), "value"], capture_output=True, text=True, env=bad, timeout=120)
    if started.returncode != 1 or started.stdout != MESSAGE:
        problems.append(f"a bad value of {SWITCH}: exit {started.returncode}, stdout {started.stdout!r}")
    return problems


def check_header_mutants(work, environment, compiler, msvc, text):
    """The mutants of the header that build and pass each mode."""
    accepted = []
    for name, (before, after) in HEADER_MUTANTS.items():
        assert text.count(before) == 1, f"the anchor of the mutant {name} is in the header {text.count(before)} times"
        directory = work / "mutants" / name.replace(" ", "-")
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "load_hold.h").write_text(text.replace(before, after), encoding="utf-8", newline="\n")
        exe, output = build(directory, environment, compiler, msvc, directory)
        if exe is None:
            continue  # The build rejects the mutant.
        if not check_harness(exe, environment):
            accepted.append(name)
    return accepted


def missing(text, needles, what):
    return [f"{what} lacks {needle!r}" for needle in needles if needle not in text]


def audit(key, text):
    """The problems of the audit of one file on one text."""
    what, (needles, _) = key, RULES[key]
    problems = missing(text, needles, what)
    if key == ".github/workflows/source-audit.yml":
        count = text.count(needles[0])
        if count != 2:
            problems.append(f"{what}: {count} steps of the load hold after the plan input step, 2 expected")
    return problems


def audit_with_mutants(key, text):
    """The problems of the audit on the text, and the mutants that it accepts."""
    _, mutants = RULES[key]
    return audit(key, text), [
        name for name, (before, after) in mutants.items() if not audit(key, text.replace(before, after))]


def audit_all(tree):
    """The problems of each audit on the files under the tree."""
    problems = []
    for key in RULES:
        path = tree / key
        if not path.is_file():
            problems.append(f"{key} is missing")
        else:
            problems += audit(key, text_of(path))
    return problems


def audit_lifted(generated):
    """The lifted code that differs from the texts of LIFTED."""
    problems = []
    for unit, needles in LIFTED.items():
        path = generated / unit
        if not path.is_file():
            problems.append(f"{unit} is missing under {generated}")
            continue
        with path.open("rb") as stream:
            text = stream.read().decode("utf-8", errors="replace").replace("\r\n", "\n")
        problems += missing(text, needles, f"lifted {unit}")
    return problems


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--generated", type=Path, help="the lifted tree: compare its units with the rule")
    parser.add_argument("--old-tree", type=Path,
                        help="run only the text audits on the files under this tree (the negative control)")
    args = parser.parse_args()
    if args.old_tree is not None:
        problems = audit_all(args.old_tree)
        for problem in problems:
            print(f"FAIL old text: {problem}")
        print(f"{'FAIL' if problems else 'PASS'}: {args.old_tree}: {len(problems)} problem(s) in the text audits")
        return 1 if problems else 0
    problems = []
    for key in RULES:
        found, accepted = audit_with_mutants(key, text_of(ROOT / key))
        problems += found + [f"the audit of {key} accepts the mutant {name}" for name in accepted]
    if args.generated is not None:
        problems += audit_lifted(args.generated)
    work = OUT / "native"
    work.mkdir(parents=True, exist_ok=True)
    environment, compiler, msvc = toolchain()
    header_dir = work / "header"
    header_dir.mkdir(parents=True, exist_ok=True)
    header = text_of(HEADER)
    (header_dir / "load_hold.h").write_text(header, encoding="utf-8", newline="\n")
    exe, output = build(work, environment, compiler, msvc, header_dir)
    if exe is None:
        problems.append(f"the harness does not build: {output.strip()}")
    else:
        problems += check_harness(exe, environment)
        problems += [f"the mutant {name} of the header passes each mode"
                     for name in check_header_mutants(work, environment, compiler, msvc, header)]
    for problem in problems:
        print(f"FAIL: {problem}")
    modes = len(MODES)
    mutants = len(HEADER_MUTANTS) + sum(len(rule[1]) for rule in RULES.values())
    print(f"{'FAIL' if problems else 'PASS'}: load hold ({SWITCH}): {modes} modes, {mutants} mutants, "
          f"{len(RULES)} text audits{', the lifted tree' if args.generated is not None else ''}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
