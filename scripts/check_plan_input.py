"""Check the input clock of the physics plan and the seed pin (issue 333).

1. scripts/fixtures/plan_pad_harness.c builds the real cellPad.c with a fake
   plan clock, as scripts/check_pad_xinput_backoff.py builds it. Each mode has
   one exact stdout. The mutants of the pad text must fail a mode.

2. The text audits. Each must pass on the tree, and each mutant must make it
   fail:
   a. the header of the hook and the default of the runtime;
   b. the strong hook and the seed pin in src/motorstorm/frame_time.cpp;
   c. the launcher scripts/run.py;
   d. the receipts of scripts/native_pad.py against the line of the pad;
   e. the seed value against sys_timer.c and sys_timer.h.

3. With --generated DIR, the lifted tree: the body of SeedRandomNumberGenerator
   in unit 003, its declaration in ppu_recomp.h, and the call in main.

Run: python scripts/check_plan_input.py [--generated DIR]
"""
import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
VENDOR = ROOT / "vendor/ps3recomp"
PAD = VENDOR / "libs/input/cellPad.c"
HARNESS = ROOT / "scripts/fixtures/plan_pad_harness.c"
FRAME = ROOT / "src/motorstorm/frame_time.cpp"
OUT = ROOT / "build/self-tests/plan-input"

# The includes that the stand-alone build of cellPad.c drops: the harness has
# the fake layer of each (scripts/check_pad_xinput_backoff.py).
STRIP = ("<windows.h>", "<xinput.h>", "win32_compat.h", "ppu_memory.h",
         "rsx_capture_event.h", "loadtime_trace.h", "plan_clock.h")

BEGINS = "[cellPad] GetData polling begins (port 0)"
PLAN = "[cellPad] PAD_SCRIPT plan: "
OFF = (PLAN + "the plan clock is off; no event fires (MS_FRAME_TIME=1, "
       "MS_PHYSICS_HZ=30 with MS_FRAME_TICKS=1, MS_FIDELITY_LOG=1)")
COUNT = PLAN + "{} event(s)"
PRESS = "[cellPad] PAD_SCRIPT plan {} race={} press 0x{:04X}"
MALFORMED = PLAN + "event {} is malformed; PAD_SCRIPT is off"

# mode: (script of the argument, the lines before "MODE <mode> ok").
MODES = {
    "parse": (
        "@k=30:0x0200:600,@c=85:0x4000,@f=402:0x4000,@r=2,k=10:0x0008:2",
        [BEGINS, COUNT.format(4)]),
    "fire": (
        "@k=30:0x0200:3,@k=100:0x0008:2",
        [BEGINS, COUNT.format(2), PRESS.format("k=30", 1, 0x0200), PRESS.format("k=105", 1, 0x0008)]),
    "race": (
        "@r=2,k=5:0x0040,@c=85:0x4000:2,@k=0:0x0010",
        [BEGINS, COUNT.format(3), PRESS.format("c=85", 1, 0x4000), PRESS.format("k=0", 1, 0x0010),
         PRESS.format("k=5", 2, 0x0040)]),
    "hold-end": (
        "@k=100:0x0200:600,@f=10:0x0080:3",
        [BEGINS, COUNT.format(2), PRESS.format("k=100", 1, 0x0200), PRESS.format("f=10", 2, 0x0080)]),
    "clock-off": (
        "@k=1:0x0200",
        [BEGINS, COUNT.format(1), OFF, "[cellPad] PAD_FILE press 0x4000"]),
    "clock-late": (
        "@k=5:0x0200",
        [BEGINS, COUNT.format(1), OFF, PRESS.format("k=7", 1, 0x0200)]),
    # The measured plan (no MS_TICK_PATTERN): the clock of each poll is the
    # reading after the Havok entry of one frame of the fixture of
    # check_frame_time.py (PLAN_CLOCK_MEASURED_AFTER). Frame 7 plans no tick
    # and holds c=4, so the press of c=3 stays for one more poll. The GO
    # frame counts one tick: k=1 fires there, k=0 is stepped over.
    "measured": (
        "@r=1,c=3:0x4000:2,@k=1:0x0010,@r=2,c=4:0x8000:3",
        [BEGINS, COUNT.format(3), PRESS.format("c=3", 1, 0x4000), PRESS.format("k=1", 1, 0x0010),
         PRESS.format("c=4", 2, 0x8000)]),
    "file": (
        None,
        [BEGINS, "[cellPad] PAD_FILE press 0x4000 plan f=102 r=0 k=-1 c=-1"]),
    "value": (
        "@k=1:0x0200",
        [BEGINS, "[cellPad] PAD_SCRIPT_CLOCK=fast is not wall or plan; PAD_SCRIPT is off"]),
    "wall": (
        "1.0:0x0400",
        [BEGINS, "[cellPad] PAD_SCRIPT: 1 event(s)", "[cellPad] PAD_SCRIPT t=1.0s press 0x0400"]),
    "wall-explicit": (
        "1.0:0x0400",
        [BEGINS, "[cellPad] PAD_SCRIPT: 1 event(s)", "[cellPad] PAD_SCRIPT t=1.0s press 0x0400"]),
}

# The malformed scripts: (script, the number of the malformed event).
MALFORMED_SCRIPTS = [
    ("@x=1:0x4000", 1),
    ("@k=-1:0x4000", 1),
    ("@k=1,r=0:0x4000", 1),
    ("@k=1,c=1:0x4000", 1),
    ("@k=1:0x0", 1),
    ("@k=1:0x4000:0", 1),
    ("@k=1:0x4000:abc", 1),
    ("@c=0:0x4000", 1),
    ("@f=0:0x4000", 1),
    ("1.0:0x4000", 1),
    ("@k1:0x4000", 1),
    ("@k=1 0x4000", 1),
    ("@=1:0x4000", 1),
    ("@k=1:0x4000,@k=2", 2),
    ("@k=1:0x4000,@r=3,c=2:0x0008:1x", 2),
]

# The mutants of the pad text: name: (before, after). Each must fail a mode.
PAD_MUTANTS = {
    "fire one tick late": (
        "                      if (now < e->at) continue;\n",
        "                      if (now < e->at + 1) continue;\n"),
    "hold one tick longer": (
        "                  if (held[i] && since[i]++ > 0 && now >= e->at + e->hold) held[i] = 0;\n",
        "                  if (held[i] && since[i]++ > 0 && now >= e->at + e->hold + 1) held[i] = 0;\n"),
    "no race filter": (
        "(!state.race || (e->race && state.race != e->race))) continue;\n",
        "(!state.race)) continue;\n"),
    "hold survives the countdown": (
        "                  if (now < 0) { held[i] = 0; continue; }",
        "                  if (now < 0) continue;"),
    "event fires again": (
        "                      fired[i] = 1; held[i] = 1; since[i] = 0;\n",
        "                      held[i] = 1; since[i] = 0;\n"),
    "clock off line repeats": (
        "              if (!said_off++)\n",
        "              if (!said_off) said_off = 0;\n"),
    "clock off fires anyway": (
        "          if (motorstorm_plan_clock(&state) != 0) {\n",
        "          if (motorstorm_plan_clock(&state) != 0 && 0) {\n"),
    "malformed event stays on": (
        "                      s_pc = 0; n_pe = 0; break;\n",
        "                      break;\n"),
    "negative k accepted": (
        "            if (value < (field == 'k' ? 0 : 1)) return -1;\n",
        "            if (value < (field == 'k' ? -1000000 : 1)) return -1;\n"),
    "two time fields accepted": (
        "            if ((field != 'k' && field != 'c' && field != 'f') || e->field) return -1;\n",
        "            if ((field != 'k' && field != 'c' && field != 'f')) return -1;\n"),
    "junk after an event accepted": (
        "    if (*q && *q != ',' && *q != ' ') return -1;\n", ""),
    "mask zero accepted": (
        "    if (end == q || !e->mask) return -1;\n",
        "    if (end == q) return -1;\n"),
    "hold zero accepted": (
        "        if (end == q || e->hold < 1) return -1;\n",
        "        if (end == q) return -1;\n"),
    "wall block reads the script under the plan clock": (
        '          const char* e = pad_script_clock() == 0 ? getenv("PAD_SCRIPT") : NULL;\n',
        '          const char* e = getenv("PAD_SCRIPT");\n'),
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
    return environment, environment.get("CC", "cc"), False


def pad_text():
    """cellPad.c without its platform includes."""
    lines = []
    for line in text_of(PAD).splitlines():
        if any(token in line for token in STRIP) or "#pragma comment(lib" in line:
            continue
        lines.append(line)
    return "\n".join(lines) + "\n"


def build_pad(work, environment, compiler, msvc, source):
    """Builds the harness with one text of the pad. Returns the exe or the output."""
    work.mkdir(parents=True, exist_ok=True)
    (work / "cellPad_under_test.c").write_text(source, encoding="utf-8", newline="\n")
    exe = work / ("plan_pad_harness.exe" if os.name == "nt" else "plan_pad_harness")
    includes = [work, PAD.parent, VENDOR / "include"]
    if msvc:
        command = [compiler, "/nologo", "/O2", "/W3", *["/I" + str(path) for path in includes],
                   str(HARNESS), f"/Fe:{exe}", f"/Fo{work}{os.sep}"]
    else:
        command = [compiler, "-O2", "-Wall", "-Wextra", *["-I" + str(path) for path in includes],
                   str(HARNESS), "-o", str(exe)]
    built = subprocess.run(command, capture_output=True, text=True, env=environment, timeout=300)
    if built.returncode != 0:
        return f"the harness does not build: {built.stdout}{built.stderr}"
    return exe


def run_pad(exe, mode, script):
    """The stdout of one mode, or the problem."""
    run = subprocess.run([str(exe), mode, *( [script] if script else [] )], capture_output=True,
                         text=True, timeout=60, cwd=str(exe.parent))
    if run.returncode != 0 or run.stderr:
        return f"{mode}: rc={run.returncode} {run.stderr.strip()}"
    return run.stdout


INIT = "[cellPad] Init(max_connect=7)"


def expected(mode, lines):
    return "".join(line + "\n" for line in [INIT, *lines, f"MODE {mode} ok"])


def check_pad(source, environment, compiler, msvc, work):
    """The modes that fail with one text of the pad."""
    exe = build_pad(work, environment, compiler, msvc, source)
    if isinstance(exe, str):
        return [exe]
    failures = []
    cases = {mode: (script, expected(mode, lines)) for mode, (script, lines) in MODES.items()}
    for index, (script, number) in enumerate(MALFORMED_SCRIPTS):
        cases[f"malformed {index}"] = (script, expected("malformed", [BEGINS, MALFORMED.format(number)]))
    for mode, (script, lines) in cases.items():
        name = "malformed" if mode.startswith("malformed ") else mode
        stdout = run_pad(exe, name, script)
        if stdout != lines:
            failures.append(f"{mode}: {stdout.strip()!r} is not {lines!r}")
    return failures


def changed(text, before, after):
    """The text with one replacement. The anchor must be in the text once."""
    count = text.count(before)
    assert count == 1, f"the anchor appears {count} times: {before[:70]!r}"
    return text.replace(before, after)


def audit_with_mutants(relative, text, audit, mutants):
    """The problems of the audit on the text, and the mutants that it accepts."""
    try:
        found = audit(text)
    except FileNotFoundError as exc:
        found = [f"file missing: {exc.filename}"]
    problems = [f"{relative}: {problem}" for problem in found]
    if problems:
        return problems + [f"{relative}: the mutants are not run on a failing text"]
    return [f"{relative}: mutant accepted: {name}"
            for name, (before, after) in mutants.items() if not audit(changed(text, before, after))]


def missing(text, needles, what):
    return [f"{what} lacks {needle!r}" for needle in needles if needle not in text]


def audit_header(text):
    """a. ps3emu/plan_clock.h."""
    problems = missing(text, ["int motorstorm_plan_clock(struct plan_clock *out);"],
                       "the header of the hook")
    for field in ("race", "race_tick", "countdown_tick", "frame"):
        if not re.search(rf"^    long long {field};", text, re.M):
            problems.append(f"the header of the hook lacks the field {field}")
    if "extern \"C\" {" not in text:
        problems.append("the header of the hook does not declare the C linkage")
    return problems


HEADER_MUTANTS = {
    "no C linkage": ("extern \"C\" {\n", "\n"),
    "other race field": ("    long long race;           /* The number of countdown starts so far.",
                         "    long long races;          /* The number of countdown starts so far."),
    "other name": ("int motorstorm_plan_clock(struct plan_clock *out);",
                   "int motorstorm_plan_clock_value(struct plan_clock *out);"),
}


def audit_default(text):
    """a. The default of the runtime: libs/input/plan_clock_weak.c."""
    problems = missing(text, [
        '#include "ps3emu/plan_clock.h"',
        "int motorstorm_plan_clock(struct plan_clock *out)",
        "    return -1;\n",
    ], "the default of the hook")
    if text.count("motorstorm_plan_clock") != 2:
        problems.append("the default of the hook defines the symbol once and names it in its comment")
    return problems


DEFAULT_MUTANTS = {
    "default gives a clock": ("    return -1;\n", "    (void)out;\n    out->race = 0;\n    return 0;\n"),
    "default without the header": ('#include "ps3emu/plan_clock.h"\n', ""),
}


def seed_of_timebase():
    """e. The seed of the time base pin: the base before the first guest frame."""
    c = text_of(VENDOR / "runtime/syscalls/sys_timer.c")
    h = text_of(VENDOR / "runtime/syscalls/sys_timer.h")
    base = re.search(r"#define\s+LV2_TIMEBASE_PIN_BASE\s+\(\s*(\d+)ull\s*\*\s*PS3_TIMEBASE_FREQ\s*\)", c)
    frequency = re.search(r"#define\s+PS3_TIMEBASE_FREQ\s+(\d+)ULL", h)
    assert base and frequency, "the time base pin base or the frequency moved in sys_timer.c or sys_timer.h"
    return int(base.group(1)) * int(frequency.group(1))


def audit_frame_time(text, seed):
    """b. The strong hook and the seed pin in frame_time.cpp."""
    problems = []
    start = text.find("void seedRandomGenerator(ppu_context* context) {\n")
    if start < 0:
        return ["frame_time.cpp lacks seedRandomGenerator(ppu_context* context)"]
    body = text[start:text.index("\n}\n", start)]
    problems += missing(body, [
        "    context->gpr[2] = 0xE8A6C0ull;\n",
        "    context->gpr[3] = kSeedPinBase & 0xFFFFFFFFull;\n",
        "    context->gpr[4] = kSeedPinBase >> 32;\n",
        "    func_0067A8BC(context);\n",
        "    context->gpr[2] = saved[0];\n",
        "    context->gpr[3] = saved[1];\n",
        "    context->gpr[4] = saved[2];\n",
        "    context->gpr[9] = saved[3];\n",
    ], "seedRandomGenerator")
    call = body.find("    func_0067A8BC(context);\n")
    if call >= 0 and "saved[0]" in body[:call]:
        problems.append("seedRandomGenerator puts the words back before the call")
    problems += missing(text, [
        "void func_0067A8BC(ppu_context* ctx);\n",
        'throw std::runtime_error("MS_RNG_PIN_AT_COUNTDOWN must be 0 or 1");\n',
        "        planRace.fetch_add(1, relaxed);\n",
        "        if (rngPinAtCountdown()) seedRandomGenerator(context);\n",
        "        countdownStartTick.store(\n"
        "            static_cast<std::int64_t>(physics_clock::fidelityTick().load(relaxed)));\n",
        "        countdownStartTick.store(-1);\n",
        "        physics_clock::fidelityTick().store(0);\n",
        "            planFrames.fetch_add(1, relaxed);\n",
        "            planClockReady.store(true, relaxed);\n",
        "    if (!planClockReady.load(relaxed) || !physics_clock::fidelityLogOn()) return -1;\n",
        "    out->race_tick = start < 0 && race > 0 ? tick : -1;\n",
        "    out->countdown_tick = start < 0 ? -1 : tick - start;\n",
        '#include "ps3emu/plan_clock.h"\n',
    ], "frame_time.cpp")
    literal = re.search(r"kSeedPinBase = (\d+)ull;", text)
    if not literal:
        problems.append("frame_time.cpp lacks the seed constant")
    elif int(literal.group(1)) != seed:
        problems.append(f"the seed constant {literal.group(1)} is not the time base pin base {seed}")
    return problems


FRAME_MUTANTS = {
    "other TOC": ("    context->gpr[2] = 0xE8A6C0ull;\n", "    context->gpr[2] = 0xE8A6C4ull;\n"),
    "seed words swapped": (
        "    context->gpr[3] = kSeedPinBase & 0xFFFFFFFFull;\n    context->gpr[4] = kSeedPinBase >> 32;\n",
        "    context->gpr[3] = kSeedPinBase >> 32;\n    context->gpr[4] = kSeedPinBase & 0xFFFFFFFFull;\n"),
    "other seed": ("kSeedPinBase = 79800000ull;", "kSeedPinBase = 79800001ull;"),
    "r3 of the caller not back": ("    context->gpr[3] = saved[1];\n", ""),
    "r9 of the caller not back": ("    context->gpr[9] = saved[3];\n", ""),
    "pin without the switch": ("        if (rngPinAtCountdown()) seedRandomGenerator(context);\n",
                               "        seedRandomGenerator(context);\n"),
    "pin of another function": ("    func_0067A8BC(context);\n", "    func_0067A9B4(context);\n"),
    "countdown end keeps the start": ("        countdownStartTick.store(-1);\n",
                                      "        (void)0;\n"),
    "start of the countdown not stored": (
        "        countdownStartTick.store(\n", "        (void)0 && countdownStartTick.store(\n"),
    "hook without the pattern": (
        "    if (!planClockReady.load(relaxed) || !physics_clock::fidelityLogOn()) return -1;\n",
        "    if (!physics_clock::fidelityLogOn()) return -1;\n"),
    "hook without the log": (
        "    if (!planClockReady.load(relaxed) || !physics_clock::fidelityLogOn()) return -1;\n",
        "    if (!planClockReady.load(relaxed)) return -1;\n"),
    "race tick inside the countdown": (
        "    out->race_tick = start < 0 && race > 0 ? tick : -1;\n",
        "    out->race_tick = race > 0 ? tick : -1;\n"),
    "countdown tick from zero": (
        "    out->countdown_tick = start < 0 ? -1 : tick - start;\n",
        "    out->countdown_tick = start < 0 ? -1 : tick - start - 1;\n"),
    "race not counted": ("        planRace.fetch_add(1, relaxed);\n", ""),
    "ready only with a pattern": (
        "            planClockReady.store(true, relaxed);\n",
        "            if (physics_clock::tickPattern()) planClockReady.store(true, relaxed);\n"),
}


def audit_launcher(text):
    """c. scripts/run.py: the flags, the guards, the environment and the record."""
    problems = missing(text, [
        "ap.add_argument('--pad-script',default='',",
        "ap.add_argument('--pad-script-clock',choices=('wall','plan'),default='wall',",
        "ap.add_argument('--rng-pin-at-countdown',choices=('0','1'),default='0',",
        "raise SystemExit('Pad script clock plan requires --pad-script; no process launched')",
        # The plan clock needs whole ticks and the fidelity log. A tick pattern is not
        # required: the measured plan turns the clock on too.
        "    if args.pad_script_clock == 'plan' and (args.physics_hz != '30' or args.frame_ticks != '1' "
        "or args.fidelity_log != '1'):\n",
        "raise SystemExit('Pad script clock plan requires --physics-hz 30 with --frame-ticks 1 and "
        "--fidelity-log 1; no process launched')",
        "raise SystemExit('RNG pin at countdown requires a matching --frame-time build and "
        "MS_FRAME_TIME 1; no process launched')",
        "env['MS_RNG_PIN_AT_COUNTDOWN']=args.rng_pin_at_countdown",
        "env['PAD_SCRIPT']=args.pad_script",
        "env['PAD_SCRIPT_CLOCK']=args.pad_script_clock",
        "record['environment']['MS_RNG_PIN_AT_COUNTDOWN'] = env['MS_RNG_PIN_AT_COUNTDOWN']",
        "for key in ('PAD_SCRIPT', 'PAD_SCRIPT_CLOCK'):",
    ], "scripts/run.py")
    # The clear loop removes every inherited PAD_ key. The pad script of this
    # run comes after that loop. Before the loop, the loop removed the script.
    clear = text.find("if key.startswith(('SPU_','FLOW_','RSX_','GCM_','PAD_'")
    script = text.find("env['PAD_SCRIPT']=args.pad_script")
    if clear < 0 or script < clear:
        problems.append("scripts/run.py sets PAD_SCRIPT after the clear loop of the PAD_ keys")
    return problems

LAUNCHER_MUTANTS = {
    "script before the clear loop": (
        "    env['MS_LOAD_HOLD_UNTIL']=str(int(load_hold_until))\n"
        "    env['MS_NATIVE_MEMORY_COPY']=args.native_memory_copy\n",
        "    env['MS_LOAD_HOLD_UNTIL']=str(int(load_hold_until))\n"
        "    if args.pad_script:\n"
        "        env['PAD_SCRIPT']=args.pad_script\n"
        "        if args.pad_script_clock != 'wall':\n"
        "            env['PAD_SCRIPT_CLOCK']=args.pad_script_clock\n"
        "    env['MS_NATIVE_MEMORY_COPY']=args.native_memory_copy\n"),
    "plan is the default clock": (
        "ap.add_argument('--pad-script-clock',choices=('wall','plan'),default='wall',",
        "ap.add_argument('--pad-script-clock',choices=('wall','plan'),default='plan',"),
    "pin is on by default": (
        "ap.add_argument('--rng-pin-at-countdown',choices=('0','1'),default='0',",
        "ap.add_argument('--rng-pin-at-countdown',choices=('0','1'),default='1',"),
    "no guard of the plan": (
        "        raise SystemExit('Pad script clock plan requires --physics-hz 30 with --frame-ticks 1 and "
        "--fidelity-log 1; no process launched')\n", ""),
    "pattern required again": (
        "    if args.pad_script_clock == 'plan' and (args.physics_hz != '30' or args.frame_ticks != '1' "
        "or args.fidelity_log != '1'):\n",
        "    if args.pad_script_clock == 'plan' and (args.physics_hz != '30' or args.frame_ticks != '1' "
        "or not args.tick_pattern or args.fidelity_log != '1'):\n"),
    "frame ticks not required": (
        "    if args.pad_script_clock == 'plan' and (args.physics_hz != '30' or args.frame_ticks != '1' "
        "or args.fidelity_log != '1'):\n",
        "    if args.pad_script_clock == 'plan' and (args.physics_hz != '30' or "
        "args.fidelity_log != '1'):\n"),
    "no guard of the script": (
        "        raise SystemExit('Pad script clock plan requires --pad-script; no process launched')\n", ""),
    "no guard of the build": (
        "        raise SystemExit('RNG pin at countdown requires a matching --frame-time build and "
        "MS_FRAME_TIME 1; no process launched')\n", ""),
    "clock not in the record": ("    for key in ('PAD_SCRIPT', 'PAD_SCRIPT_CLOCK'):\n",
                                "    for key in ('PAD_SCRIPT',):\n"),
    "pin not in the record": (
        "    record['environment']['MS_RNG_PIN_AT_COUNTDOWN'] = env['MS_RNG_PIN_AT_COUNTDOWN']\n", ""),
    "pin not passed": ("env['MS_RNG_PIN_AT_COUNTDOWN']=args.rng_pin_at_countdown", ""),
}


def audit_receipts(text, pad):
    """d. The driver scripts match the receipt as a prefix of the line: the
    line with the plan clock keeps the old text in front."""
    problems = []
    prefix = "[cellPad] PAD_FILE press 0x%04X"
    needle = f"f'{prefix}'".replace("%04X", "{mask:04X}")
    if text.count(needle) != 2:
        problems.append(f"scripts/native_pad.py holds the receipt {needle!r} in send and in hold")
    receipts = re.findall(r'\[cellPad\] PAD_FILE press [^"]*', pad)
    if len(receipts) != 2 or any(not line.startswith(prefix) for line in receipts):
        problems.append(f"the pad prints two receipts with the prefix {prefix!r}: {receipts}")
    if '[cellPad] PAD_FILE press 0x%04X plan f=%lld r=%lld k=%lld c=%lld' not in pad:
        problems.append("the pad does not print the plan clock in the receipt")
    return problems


RECEIPT_MUTANTS = {
    "receipt with another prefix": (
        '[cellPad] PAD_FILE press 0x%04X plan f=%lld r=%lld k=%lld c=%lld\\n',
        '[cellPad] PAD_FILE plan press 0x%04X f=%lld r=%lld k=%lld c=%lld\\n'),
    "receipt without the clock": (
        '[cellPad] PAD_FILE press 0x%04X plan f=%lld r=%lld k=%lld c=%lld\\n',
        '[cellPad] PAD_FILE press 0x%04X\\n'),
}


def audit_lifted(generated):
    """3. The lifted tree: the seeder, its declaration and the call in main."""
    problems = []
    unit = generated / "ppu_recomp.cpp_003.cpp"
    header = generated / "ppu_recomp.h"
    main = generated / "ppu_recomp.cpp_000.cpp"
    for path in (unit, header, main):
        if not path.exists():
            return [f"{path} is not in the lifted tree"]
    body = re.search(r"/\* \._ZN3evo4math25SeedRandomNumberGeneratorEjj \*/\n"
                     r"void func_0067A8BC\(ppu_context\* ctx\) \{\n(.*?)\n\}\n", text_of(unit), re.S)
    if not body:
        return ["unit 003 lacks evo::math::SeedRandomNumberGenerator at func_0067A8BC"]
    expected_lines = [
        "        ctx->gpr[9] = vm_read32(ctx->gpr[2] + 0x4344);",
        "        vm_write32(ctx->gpr[9] + 0x4, ctx->gpr[4]);",
        "        vm_write32(ctx->gpr[9] + 0x0, ctx->gpr[3]);",
        "        return;",
    ]
    if body.group(1).splitlines() != expected_lines:
        problems.append(f"the body of func_0067A8BC changed:\n{body.group(1)}")
    problems += missing(text_of(header), ["void func_0067A8BC(ppu_context* ctx);\n"], "ppu_recomp.h")
    call = text_of(main)
    for needle in (
        "        ctx->lr = 0x00013168; func_0067319C(ctx); DRAIN_TRAMPOLINE(ctx);\n",
        "        ctx->gpr[4] = ppc_rldicl(ctx->gpr[3], 32, 32);\n",
        "        ctx->gpr[3] = ppc_rldicl(ctx->gpr[3], 0, 32);\n",
        "        ctx->lr = 0x0001317C; func_0067A8BC(ctx); DRAIN_TRAMPOLINE(ctx);\n",
    ):
        if needle not in call:
            problems.append(f"main 0x00130C4 lacks {needle.strip()!r}")
    return problems


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--generated", type=Path, help="The lifted tree (ppu_recomp.cpp_*.cpp, ppu_recomp.h)")
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    environment, compiler, msvc = toolchain()
    problems = []
    source = pad_text()
    cases = len(MODES) + len(MALFORMED_SCRIPTS)
    failures = check_pad(source, environment, compiler, msvc, OUT / "pad")
    if failures:
        problems += failures
        print(f"FAIL native pad plan clock: {len(failures)} of {cases} modes: {failures[0][:240]}")
    else:
        rejected = [name for name, (before, after) in PAD_MUTANTS.items()
                    if not check_pad(changed(source, before, after), environment, compiler, msvc,
                                     OUT / "mutant" / name)]
        problems += [f"mutant accepted: {name}" for name in rejected]
        print(f"PASS native pad plan clock: {cases} modes, "
              f"{len(PAD_MUTANTS) - len(rejected)} mutants")
    seed = seed_of_timebase()
    print(f"PASS the seed of the time base pin is {seed} (sys_timer.c, sys_timer.h)")
    audits = [
        ("vendor/ps3recomp/include/ps3emu/plan_clock.h", audit_header, HEADER_MUTANTS),
        ("vendor/ps3recomp/libs/input/plan_clock_weak.c", audit_default, DEFAULT_MUTANTS),
        ("scripts/run.py", audit_launcher, LAUNCHER_MUTANTS),
    ]
    for relative, audit, mutants in audits:
        try:
            text = text_of(ROOT / relative)
        except FileNotFoundError as exc:
            problems.append(f"{relative}: file missing: {exc.filename}")
            continue
        problems += audit_with_mutants(relative, text, audit, mutants)
    problems += audit_with_mutants("src/motorstorm/frame_time.cpp", text_of(FRAME),
                                   lambda text: audit_frame_time(text, seed), FRAME_MUTANTS)
    receipts = text_of(ROOT / "scripts/native_pad.py")
    problems += audit_with_mutants("scripts/native_pad.py against cellPad.c", source,
                                   lambda text: audit_receipts(receipts, text), RECEIPT_MUTANTS)
    if args.generated:
        lifted = audit_lifted(args.generated)
        problems += lifted
        print("PASS the lifted tree: the seeder 0x0067A8BC and the call in main 0x00130C4"
              if not lifted else "FAIL the lifted tree")
    else:
        print("The lifted tree is not compared. Pass --generated DIR for the body of the seeder.")
    for problem in problems:
        print("FAIL", problem)
    if not problems:
        print("PASS native plan input: the pad clock of the plan and the seed pin at the countdown start")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
