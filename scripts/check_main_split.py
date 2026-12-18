"""Check MS_MAIN_SPLIT (issue 333: the time split of the main-thread frame).

1. main_split.h with scripts/fixtures/main_split_fixture.cpp (C++) and
   main_split_fixture_flip.c (C): the modes off, off with 0, on, and the
   rejected values. The mutants of the header must fail a mode. The C file
   without MOTORSTORM_MAIN_SPLIT builds and counts no flip.
2. The old text: each mark removed from the hooks of the fixture, and all the
   marks of the frame together, must fail the on mode.
3. The call sites in the four host files and in src/motorstorm/native_world.cmake:
   pending (the lines are not in the files) or applied. The mutants of the model
   must fail the audit.
4. The header compiles alone with the real clock, as C11 and as C++17.

Run: python scripts/check_main_split.py
"""
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODULE = ROOT / "src/motorstorm/main_split.h"
FIXTURE = ROOT / "scripts/fixtures/main_split_fixture.cpp"
FLIP = ROOT / "scripts/fixtures/main_split_fixture_flip.c"
OUT = ROOT / "build/self-tests/main-split"
VARIABLE = "MS_MAIN_SPLIT"
# The compile definition that puts the flip wait mark into cellGcmSys.c.
MACRO = "MOTORSTORM_MAIN_SPLIT"

# --------------------------------------------------------------------------
# The call sites. The same lines are in the host files and in the fixture.
# The text here is LF.
# --------------------------------------------------------------------------
FRAME = "src/motorstorm/frame_time.cpp"
STEP = "src/motorstorm/vehicle_step_log.cpp"
POSE = "src/motorstorm/pose_interpolation.cpp"
GCM = "vendor/ps3recomp/libs/video/cellGcmSys.c"
CMAKE = "src/motorstorm/native_world.cmake"

FRAME_INCLUDE = '#include "main_split.h"\n'
FRAME_INCLUDE_ANCHOR = '#include "physics_clock.h"\n'
FRAME_MARK = ("    // MS_MAIN_SPLIT=1: the frame section (ApplicationProcessing 0x00011238). It\n"
              "    // ends on every return path.\n"
              "    const MainSplitScope main_split_section(MS_SPLIT_FRAME);\n")
FRAME_ANCHOR = "void motorstorm_frame_time(ppu_context* context) {\n"

STEP_INCLUDE = '#include "main_split.h"\n'
STEP_INCLUDE_ANCHOR = '#include "character_tick.h"\n'
LOGIC_MARK = "    if (static_cast<std::uint32_t>(context->lr) == 0x004EBE68u) main_split_enter(MS_SPLIT_LOGIC);\n"
HAVOK_MARK = "    const MainSplitScope main_split_section(MS_SPLIT_HAVOK);\n"
HAVOK_MARKS = ("    // MS_MAIN_SPLIT=1: the logic update starts at the race site of HavokUpdate\n"
               "    // (return address 0x004EBE68 in MotorStorm::Update 0x004EBD10). The section\n"
               "    // ends at the render record or at the end of the frame.\n" + LOGIC_MARK + HAVOK_MARK)
HAVOK_ANCHOR = "void motorstorm_observe_havok_update(ppu_context* context) {\n"
WORLD_MARK = "    const MainSplitScope main_split_section(MS_SPLIT_STEP);\n"
WORLD_ANCHOR = "void motorstorm_observe_havok_system_update(ppu_context* context) {\n"

POSE_INCLUDE = '#include "main_split.h"\n'
POSE_INCLUDE_ANCHOR = '#include "physics_clock.h"\n'
RENDER_MARK = ("    // MS_MAIN_SPLIT=1: the command record of the RSX (MotorStormRender::Render\n"
               "    // 0x00284564). It ends on both return paths.\n"
               "    const MainSplitScope main_split_section(MS_SPLIT_RENDER);\n")
RENDER_ANCHOR = "void motorstorm_pose_render(ppu_context* ctx) {\n"

# The vendor unit gets the macro and the include path from native_world.cmake.
# A build of the runtime without this project compiles the unit without the marks.
GCM_INCLUDE = ("#ifdef " + MACRO + "\n"
               '#include "motorstorm/main_split.h"    /* MS_MAIN_SPLIT: the flip wait section */\n'
               "#endif\n")
# After the include block of MOTORSTORM_NATIVE_SHADOW_PASS: the flip mark is
# not part of that build option.
GCM_INCLUDE_ANCHOR = '#include "rsx_fps_stats.h"                   /* FPS_STATS=1 flip-rate counter */\n'
FLIP_ENTER_LINE = "    main_split_enter(MS_SPLIT_FLIP);   /* MS_MAIN_SPLIT=1: the wait for the flip */\n"
FLIP_ENTER = "#ifdef " + MACRO + "\n" + FLIP_ENTER_LINE + "#endif\n"
FLIP_ANCHOR = "void cellGcmSetWaitFlip(void)\n{\n"
FLIP_ANCHOR_END = ("    if (s_flip_wait_gen == generation) s_flip_status = CELL_GCM_FLIP_STATUS_DONE;\n"
                   "    ReleaseSRWLockExclusive(&s_flip_lock);\n")
FLIP_LEAVE = "#ifdef " + MACRO + "\n    main_split_leave();\n#endif\n"
# The guard line of the marks is also the guard of the four marks of
# MS_RENDER_SPLIT in the vendor unit. check_render_split.py audits those.
GUARD = "#ifdef " + MACRO + "\n"
RENDER_SPLIT_GUARDS = 4

# After the block of PORT_NATIVE_SHADOW_PASS (the function returned early
# before it when no native option is on).
CMAKE_ANCHOR = ('                        COMPILE_DEFINITIONS "MOTORSTORM_NATIVE_SHADOW_PASS=1")\n'
                "    endif()\n")
CMAKE_PATH = ('    set_source_files_properties("${PS3RECOMP_DIR}/libs/video/cellGcmSys.c"'
              " TARGET_DIRECTORY ps3recomp_runtime\n"
              '        PROPERTIES INCLUDE_DIRECTORIES "${MOTORSTORM_NATIVE_ROOT}/src")\n')
CMAKE_MACRO = ('    set_property(SOURCE "${PS3RECOMP_DIR}/libs/video/cellGcmSys.c"'
               " TARGET_DIRECTORY ps3recomp_runtime\n"
               '        APPEND PROPERTY COMPILE_DEFINITIONS "' + MACRO + '=1")\n')
# The two property lines of the CMake mark are also in the mark of
# MS_RENDER_SPLIT (ppu_hle.cpp gets the include path and the macro too).
CMAKE_PROPERTY_LINES = (CMAKE_PATH.splitlines(True)[1], CMAKE_MACRO.splitlines(True)[1])
CMAKE_MARK = ("    # MS_MAIN_SPLIT: the flip wait mark of cellGcmSys.c includes the header of\n"
              "    # src/motorstorm. The macro and the include path go to that unit only, so\n"
              "    # the other units of the library keep their compile command. A build of\n"
              "    # the runtime without this project compiles the unit without the marks.\n"
              + CMAKE_PATH + CMAKE_MACRO)

# name: file, [(anchor, lines after the anchor)]
SITES = {
    "frame": (FRAME, [(FRAME_INCLUDE_ANCHOR, FRAME_INCLUDE), (FRAME_ANCHOR, FRAME_MARK)]),
    "logic and havok": (STEP, [(HAVOK_ANCHOR, HAVOK_MARKS)]),
    "world step": (STEP, [(STEP_INCLUDE_ANCHOR, STEP_INCLUDE), (WORLD_ANCHOR, WORLD_MARK)]),
    "render": (POSE, [(POSE_INCLUDE_ANCHOR, POSE_INCLUDE), (RENDER_ANCHOR, RENDER_MARK)]),
    "flip": (GCM, [(GCM_INCLUDE_ANCHOR, GCM_INCLUDE), (FLIP_ANCHOR, FLIP_ENTER),
                   (FLIP_ANCHOR_END, FLIP_LEAVE)]),
    "flip unit": (CMAKE, [(CMAKE_ANCHOR, CMAKE_MARK)]),
}
FILES = (FRAME, STEP, POSE, GCM, CMAKE)


def read(path):
    """The text of a tracked file, LF line endings."""
    return (ROOT / path).read_bytes().decode("utf-8").replace("\r\n", "\n")


def blocks(path):
    """[(name, anchor, lines)] of the sites of one file."""
    return [(name, anchor, lines) for name, (site, site_blocks) in SITES.items() if site == path
            for anchor, lines in site_blocks]


def with_call_sites(text, path):
    """The text of one file with the lines of the marks."""
    for name, anchor, lines in blocks(path):
        if lines in text:
            continue
        assert text.count(anchor) == 1, f"{path}: the anchor of {name} moved"
        text = text.replace(anchor, anchor + lines)
    return text


def audit(text, path):
    """`pending` while the marks are not in the file (then no line of them is
    in it) or `applied` (each block once, at its anchor)."""
    site_blocks = blocks(path)
    # Each line of code of the marks, with the number of marks that hold it.
    code_lines = {}
    for _, _, lines in site_blocks:
        for line in lines.splitlines(True):
            stripped = line.lstrip()
            # A comment, or a conditional of the guard of a block.
            if stripped.startswith(("//", "# ")) or stripped in ("#ifdef\n", "#endif\n"):
                continue
            code_lines[line] = code_lines.get(line, 0) + 1
    applied = any(lines in text for _, _, lines in site_blocks)
    if not applied:
        for line in code_lines:
            assert line not in text, f"{path}: a mark is in the file without its block: {line.strip()[:60]!r}"
        return "pending"
    for name, anchor, lines in site_blocks:
        assert text.count(lines) == 1, f"{path}: the mark of {name} is not there once"
        assert text.count(anchor + lines) == 1, f"{path}: the mark of {name} is not at its anchor"
    # A copy of a mark line elsewhere in the file is a second section.
    for line, expected in code_lines.items():
        if line == GUARD and path == GCM:
            expected += RENDER_SPLIT_GUARDS
        if path == CMAKE and line in CMAKE_PROPERTY_LINES:
            expected += 1
        assert text.count(line) == expected, f"{path}: a mark line is not there {expected} times: {line.strip()[:60]!r}"
    return "applied"


# --------------------------------------------------------------------------
# The fixture.
# --------------------------------------------------------------------------
# The lines of the fixture: the script of main_split_fixture.cpp, two seconds.
ON_LINES = (
    "[mainsplit] frames=2 havok=2 steps=3 flips=1 wall_us=1008300 frame=16500/11550 logic=2800/1150 "
    "havok=2200/750 step=1400/450 render=10000/10000 flip=3010/1 tid=1\n"
    "[mainsplit] frames=4 havok=2 steps=1 flips=1 wall_us=1077900 frame=3200/2000 logic=900/450 "
    "havok=1100/590 step=200/100 render=1000/1000 flip=300/1 tid=1\n")
# The same script with the C file built without MOTORSTORM_MAIN_SPLIT.
PLAIN_LINES = ON_LINES.replace("flips=1 ", "flips=0 ").replace("flip=3010/1", "flip=0/0").replace("flip=300/1", "flip=0/0")
OFF_LINES = ""  # off: no line at all
BAD_LINES = "[mainsplit] MS_MAIN_SPLIT must be 0 or 1, got '%s'; the split is off\n"
# The name of a mode: the value of the environment, the lines of the fixture.
MODES = {
    "off": ({}, OFF_LINES),
    "off with 0": ({VARIABLE: "0"}, OFF_LINES),
    "on": ({VARIABLE: "1"}, ON_LINES),
    "reject value 2": ({VARIABLE: "2"}, BAD_LINES % "2"),
    "reject empty value": ({VARIABLE: ""}, BAD_LINES % ""),
}

# 1. The header. Each mutant replaces `count` copies of a text.
MODULE_MUTANTS = [
    ("switch on by default",
     [('    if (value == NULL || strcmp(value, "0") == 0) {', "    if (0) {", 1)]),
    ("bad value accepted", [('    } else if (strcmp(value, "1") != 0) {', "    } else if (0) {", 1)]),
    ("line before one second", [("    if (wall < 1000000ULL) return;", "    if (0) return;", 1)]),
    ("second not reset", [("    memset(s->section, 0, sizeof s->section);\n", "", 1)]),
    ("line start not moved", [("    memset(s->section, 0, sizeof s->section);\n    s->line_start_us = now;\n",
                               "    memset(s->section, 0, sizeof s->section);\n", 1)]),
    ("render under the logic", [("    MS_SPLIT_PARENT_FRAME, /* render */",
                                 "    MS_SPLIT_PARENT_FRAME | MS_SPLIT_PARENT_LOGIC, /* render */", 1)]),
    ("step under the frame", [("    MS_SPLIT_PARENT_HAVOK, /* step */", "    MS_SPLIT_PARENT_FRAME, /* step */", 1)]),
    ("havok under the logic only", [("    MS_SPLIT_PARENT_LOGIC | MS_SPLIT_PARENT_FRAME, /* havok */",
                                     "    MS_SPLIT_PARENT_LOGIC, /* havok */", 1)]),
    ("frame keeps the sections open", [("    MS_SPLIT_PARENT_NONE, /* frame */", "    0x3Fu, /* frame */", 1)]),
    ("closes not counted", [("    ++part->count;\n", "", 1)]),
    ("section time not summed", [("    part->wall_us += now - s->wall_at[top];\n    part->cpu_us += cpu - s->cpu_at[top];\n",
                                  "    part->wall_us += 0 * (now - s->wall_at[top]);\n    part->cpu_us += 0 * (cpu - s->cpu_at[top]);\n", 1)]),
    ("enter of another thread counts",
     [("    } else if (!s->owner_set || MS_SPLIT_THREAD() != s->owner) {\n        return;\n    }\n",
       "    } else if (!s->owner_set) {\n        return;\n    }\n", 1)]),
    ("leave of another thread closes",
     [("    if (MS_SPLIT_THREAD() != s->owner) return;\n    const uint64_t now", "    const uint64_t now", 1)]),
    ("leave closes nothing", [("    if (s->mode != MS_SPLIT_ON || s->depth == 0) return;", "    if (1) return;", 1)]),
    ("line at a flip outside a frame",
     [("    if (s->depth == 0 && closed == MS_SPLIT_FRAME) main_split_line(s, now);",
       "    if (s->depth == 0 && closed != -1) main_split_line(s, now);", 1)]),
    ("scope does not close", [("        if (section >= 0) main_split_leave();\n", "", 1)]),
    ("state per translation unit", [("__declspec(selectany)\n", "", 1), ("__attribute__((weak))\n", "", 1)]),
    ("switch not read", [("    if (s->mode == MS_SPLIT_UNREAD) main_split_read_switch(s);\n    if (s->mode != MS_SPLIT_ON) return;\n",
                         "    if (s->mode != MS_SPLIT_ON) return;\n", 1)]),
]

# The mutants that must fail the link.
LINK_MUTANTS = {"state per translation unit"}
LINK_FAILURES = ("LNK", "multiple definition", "duplicate symbol")

# 2. The old text in the hooks of the fixture. The C++ fixture names the lr of
# HavokUpdate `havok_lr` and its body `body`.
LOGIC = LOGIC_MARK.replace("context->lr", "havok_lr")
FRAME_LINE = FRAME_MARK.splitlines()[-1] + "\n"
RENDER_LINE = RENDER_MARK.splitlines()[-1] + "\n"
OLD_TEXT = [
    ("frame without the mark", FIXTURE, [(FRAME_LINE, "", 1)]),
    ("logic without the mark", FIXTURE, [(LOGIC, "", 1)]),
    ("logic at every site", FIXTURE, [(LOGIC, LOGIC.replace("== 0x004EBE68u", "!= 0x004EBE68u"), 1)]),
    ("havok without the mark", FIXTURE, [(HAVOK_MARK, "", 1)]),
    ("logic mark after the havok scope", FIXTURE, [(LOGIC + HAVOK_MARK, HAVOK_MARK + LOGIC, 1)]),
    ("world step without the mark", FIXTURE, [(WORLD_MARK, "", 1)]),
    ("render without the mark", FIXTURE, [(RENDER_LINE, "", 1)]),
    ("render mark after the body", FIXTURE,
     [(RENDER_LINE + "    if (body) body();\n", "    if (body) body();\n" + RENDER_LINE, 1)]),
    ("flip without the enter", FLIP, [(FLIP_ENTER, "", 1)]),
    ("flip without the leave", FLIP, [(FLIP_LEAVE, "", 1)]),
    ("all marks of the frame", FIXTURE,
     [(FRAME_LINE, "", 1), (LOGIC, "", 1), (HAVOK_MARK, "", 1), (WORLD_MARK, "", 1), (RENDER_LINE, "", 1)]),
]
# The same with the C file built without MOTORSTORM_MAIN_SPLIT: the line must pass.
PLAIN_OLD_TEXT = [
    ("flip enter outside the guard", FLIP, [(FLIP_ENTER, FLIP_ENTER_LINE, 1)]),
    ("flip leave outside the guard", FLIP, [(FLIP_LEAVE, "    main_split_leave();\n", 1)]),
]

# 3. The mutants of the call sites, on the model of each file.
EARLY_RETURN = "    if (!tracking()) {\n        game_original_pose_render(ctx);\n        return;\n    }\n"
GUEST_CALL = '#include "../../include/ps3emu/guest_call.h"'
CALL_SITE_MUTANTS = {
    FRAME: [
        ("frame without the mark", [(FRAME_MARK, "", 1)]),
        ("frame mark outside the function", [(FRAME_ANCHOR + FRAME_MARK, FRAME_MARK + FRAME_ANCHOR, 1)]),
        ("frame without the include", [(FRAME_INCLUDE, "", 1)]),
        ("frame mark twice", [(FRAME_MARK, FRAME_MARK * 2, 1)]),
    ],
    STEP: [
        ("logic at every site", [(LOGIC_MARK, LOGIC_MARK.replace("== 0x004EBE68u", "!= 0x004EBE68u"), 1)]),
        ("logic without the mark", [(LOGIC_MARK, "", 1)]),
        ("logic mark after the havok scope", [(LOGIC_MARK + HAVOK_MARK, HAVOK_MARK + LOGIC_MARK, 1)]),
        ("havok without the scope", [(HAVOK_MARK, "", 1)]),
        ("havok scope in the world step",
         [(WORLD_ANCHOR + WORLD_MARK, WORLD_ANCHOR + WORLD_MARK + HAVOK_MARK, 1)]),
        ("world step without the scope", [(WORLD_MARK, "", 1)]),
        ("world step scope in the havok hook",
         [(HAVOK_ANCHOR + HAVOK_MARKS, HAVOK_ANCHOR + HAVOK_MARKS + WORLD_MARK, 1)]),
        ("step without the include", [(STEP_INCLUDE, "", 1)]),
    ],
    POSE: [
        ("render without the mark", [(RENDER_MARK, "", 1)]),
        ("render after the early return",
         [(RENDER_ANCHOR + RENDER_MARK + EARLY_RETURN, RENDER_ANCHOR + EARLY_RETURN + RENDER_MARK, 1)]),
        ("render without the include", [(POSE_INCLUDE, "", 1)]),
    ],
    GCM: [
        ("flip without the enter", [(FLIP_ENTER, "", 1)]),
        ("flip without the leave", [(FLIP_LEAVE, "", 1)]),
        ("flip leave before the status write",
         [(FLIP_ANCHOR_END + FLIP_LEAVE, FLIP_LEAVE + FLIP_ANCHOR_END, 1)]),
        ("flip enter without the include", [(GCM_INCLUDE, "", 1)]),
        ("flip include inside the shadow pass block",
         [(GCM_INCLUDE_ANCHOR + GCM_INCLUDE, GCM_INCLUDE_ANCHOR, 1),
          ("#endif\n" + GUEST_CALL, GCM_INCLUDE + "#endif\n" + GUEST_CALL, 1)]),
        ("flip include outside the guard",
         [(GCM_INCLUDE, '#include "motorstorm/main_split.h"    /* MS_MAIN_SPLIT: the flip wait section */\n', 1)]),
        ("flip enter outside the guard", [(FLIP_ENTER, FLIP_ENTER_LINE, 1)]),
        ("flip leave outside the guard", [(FLIP_LEAVE, "    main_split_leave();\n", 1)]),
    ],
    CMAKE: [
        ("flip unit without the include path", [(CMAKE_PATH, "", 1)]),
        ("flip unit without the macro", [(CMAKE_MACRO, "", 1)]),
    ],
}


def slug(name):
    return name.replace(" ", "_")


def changed(text, replacements):
    """The text with each (old, new, count) replacement."""
    for old, new, count in replacements:
        assert text.count(old) == count, f"mutant text is not there {count} times: {old[:70]!r}"
        text = text.replace(old, new)
    return text


def rejected(action):
    """None when the action passes, else why it failed."""
    try:
        action()
    except AssertionError as error:
        return str(error) or "assertion"
    return None


def rejects(text, audit_function, mutants):
    """The names of the mutants that fail the audit. A surviving mutant stops the check."""
    names = []
    for name, replacements in mutants:
        why = rejected(lambda: audit_function(changed(text, replacements)))
        assert why, f"mutant accepted: {name}"
        names.append(name)
    return names


def toolchain():
    """The build environment, the compiler(s) and the kind of the command line."""
    environment = dict(os.environ)
    if os.name == "nt":
        sys.path.insert(0, str(ROOT / "scripts"))
        import project
        environment.update(project.build_environment())
        return environment, environment.get("MV_CLANG") or environment.get("CXX") or "clang-cl", "msvc"
    return environment, (environment.get("CC", "cc"), environment.get("CXX", "c++")), "gnu"


def compile_command(kind, compiler, source, obj, include, language, macro):
    """The compile line of one file. `language` is c or c++. `macro` defines
    MOTORSTORM_MAIN_SPLIT (the C file of the game gets it from its unit)."""
    paths = [f"-I{path}" for path in include] if kind == "gnu" else [f"/I{path}" for path in include]
    definition = [f"/D{MACRO}=1"] if kind == "msvc" else [f"-D{MACRO}=1"]
    if kind == "msvc":
        command = [compiler, "/nologo", "/c", "/W4", "/WX", "/D_CRT_SECURE_NO_WARNINGS"]
        command += ["/std:c11"] if language == "c" else ["/std:c++17", "/EHsc"]
        command = command + paths + [f"/Fo{obj}", str(source)]
    else:
        # Outside Windows the header includes the compatibility layer of the runtime.
        # The C target of the game defines _GNU_SOURCE for it (vendor/ps3recomp/
        # CMakeLists.txt, target ps3recomp_runtime); g++ defines it itself.
        gnu = [] if os.name == "nt" else ["-D_GNU_SOURCE"]
        if language == "c":
            command = [compiler[0], "-std=c11", "-Wall", "-Wextra", "-Werror", *gnu, *paths, "-c", str(source), "-o", str(obj)]
        else:
            command = [compiler[1], "-std=c++17", "-Wall", "-Wextra", "-Werror", *gnu, *paths, "-c", str(source), "-o", str(obj)]
    return command[:1] + definition + command[1:] if macro else command


def link_command(kind, compiler, objects, exe):
    if kind == "msvc":
        return [compiler, "/nologo", *[str(obj) for obj in objects], f"/Fe{exe}"]
    return [compiler[1], *[str(obj) for obj in objects], "-o", str(exe)]


def run_command(command, environment, log):
    """None, or the problem of the command. The log holds the line and the output."""
    run = subprocess.run(command, env=environment, capture_output=True, text=True, timeout=300)
    Path(log).write_text(" ".join(command) + "\n" + run.stdout + run.stderr, encoding="utf-8")
    if run.returncode != 0:
        return f"exit {run.returncode}: {(run.stdout + run.stderr)[-600:]}"
    return None


class Fixture:
    """The builds of the fixture. Each build has its own folder with a copy of
    the header and of the two files: the quoted include finds the copy."""

    def __init__(self, out, environment, kind, compiler, include_extra):
        self.out = out
        self.environment, self.kind, self.compiler = environment, kind, compiler
        self.include_extra = include_extra

    def build(self, work, header=None, sources=None, macro=True):
        """The exe, or the problem text. `header` replaces the header, and
        `sources` (name to text) replaces the files: the mutants. `macro` is
        the compile definition MOTORSTORM_MAIN_SPLIT."""
        work.mkdir(parents=True, exist_ok=True)
        include = [work, *self.include_extra]
        (work / MODULE.name).write_text(header if header is not None else MODULE.read_text(encoding="utf-8"),
                                        encoding="utf-8", newline="\n")
        objects = []
        for source in (FLIP, FIXTURE):
            copy = work / source.name
            text = (sources or {}).get(source.name, source.read_text(encoding="utf-8"))
            copy.write_text(text, encoding="utf-8", newline="\n")
            language = "c" if source.suffix == ".c" else "c++"
            obj = work / (source.stem + (".obj" if self.kind == "msvc" else ".o"))
            command = compile_command(self.kind, self.compiler, copy, obj, include, language, macro)
            problem = run_command(command, self.environment, work / (source.name + ".log"))
            if problem:
                return problem
            objects.append(obj)
        exe = work / ("fixture.exe" if os.name == "nt" else "fixture")
        problem = run_command(link_command(self.kind, self.compiler, objects, exe), self.environment,
                              work / "link.log")
        return problem or exe

    def run(self, exe, mode, lines=None):
        """None when the mode passes, else the problem."""
        values, expected_lines = MODES[mode]
        lines = lines or expected_lines
        child = {key: value for key, value in self.environment.items() if key != VARIABLE}
        child.update(values)
        expected = self.out / (slug(mode) + ".txt")
        expected.write_text(lines, encoding="utf-8", newline="\n")
        run = subprocess.run([str(exe), str(expected)], env=child, capture_output=True, text=True, timeout=60)
        if run.returncode != 0:
            return f"exit {run.returncode}: {(run.stdout + run.stderr)[-500:]}"
        if run.stdout != lines + "PASS\n":
            return f"stdout {run.stdout[-500:]!r}"
        return None

    def failing(self, exe, modes=tuple(MODES)):
        return {mode: problem for mode in modes if (problem := self.run(exe, mode))}


def real_clock(out, environment, kind, compiler, include_extra):
    """The header alone with the real clock: a syntax check as C11 and as C++17."""
    alone = out / "alone"
    alone.mkdir(exist_ok=True)
    problems = []
    for language, name in (("c", "alone.c"), ("c++", "alone.cpp")):
        source = alone / name
        source.write_text('#include "main_split.h"\n', encoding="utf-8", newline="\n")
        command = compile_command(kind, compiler, source, alone / "alone.o", [MODULE.parent, *include_extra], language, False)
        if kind == "msvc":
            command = [part for part in command if not part.startswith("/Fo") and part != "/c"] + ["/Zs"]
        else:
            command = command[:-4] + ["-fsyntax-only", str(source)]
        run = subprocess.run(command, env=environment, capture_output=True, text=True, timeout=300)
        (out / f"syntax-{language.replace('+', 'x')}.log").write_text(
            " ".join(command) + "\n" + run.stdout + run.stderr, encoding="utf-8")
        if run.returncode != 0:
            problems.append(f"{language}: exit {run.returncode}: {(run.stdout + run.stderr)[-400:]}")
    return problems


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    environment, compiler, kind = toolchain()
    # The C file needs the compatibility layer of the runtime outside Windows.
    # frame_time.cpp includes the plan clock hook of the pad.
    include_extra = [ROOT / "vendor/ps3recomp/include"] if os.name == "nt" else [
        ROOT / "vendor/ps3recomp/runtime/platform", ROOT / "vendor/ps3recomp/include"]
    fixture = Fixture(OUT, environment, kind, compiler, include_extra)

    # 1. The header and the modes.
    exe = fixture.build(OUT / "base")
    assert not isinstance(exe, str), f"the fixture does not build: {exe}"
    problems = fixture.failing(exe)
    assert not problems, problems
    # The C file without the compile definition: no flip section.
    plain = fixture.build(OUT / "plain", macro=False)
    assert not isinstance(plain, str), f"the fixture without {MACRO} does not build: {plain}"
    problem = fixture.run(plain, "on", PLAIN_LINES)
    assert not problem, f"without {MACRO}: {problem}"

    module_mutants = []
    module = MODULE.read_text(encoding="utf-8")
    for name, replacements in MODULE_MUTANTS:
        built = fixture.build(OUT / "module" / slug(name), header=changed(module, replacements))
        if name in LINK_MUTANTS:
            # The mutant must fail the link: one object for the program.
            assert isinstance(built, str) and any(word in built for word in LINK_FAILURES), f"mutant accepted: {name}"
            module_mutants.append(name)
            continue
        assert not isinstance(built, str), f"the mutant does not build: {name}: {built}"
        failed = fixture.failing(built)
        assert failed, f"mutant accepted: {name}"
        module_mutants.append(name)

    # 2. The old text.
    old_text = []
    for name, source, replacements in OLD_TEXT:
        sources = {source.name: changed(source.read_text(encoding="utf-8"), replacements)}
        built = fixture.build(OUT / "old" / slug(name), sources=sources)
        assert not isinstance(built, str), f"the old text does not build: {name}: {built}"
        problem = fixture.run(built, "on")
        assert problem, f"the old text passes: {name}"
        old_text.append(name)
    for name, source, replacements in PLAIN_OLD_TEXT:
        sources = {source.name: changed(source.read_text(encoding="utf-8"), replacements)}
        built = fixture.build(OUT / "plain-old" / slug(name), sources=sources, macro=False)
        assert not isinstance(built, str), f"the old text does not build: {name}: {built}"
        problem = fixture.run(built, "on", PLAIN_LINES)
        assert problem, f"the old text passes without {MACRO}: {name}"
        old_text.append(name)

    # 3. The call sites.
    states, site_mutants = {}, {}
    for path in FILES:
        text = read(path)
        states[path] = audit(text, path)
        model = text if states[path] == "applied" else with_call_sites(text, path)
        assert audit(model, path) == "applied", path
        site_mutants[path] = rejects(model, lambda changed_text, path=path: audit(changed_text, path),
                                     CALL_SITE_MUTANTS[path])

    # 4. The real clock.
    clock = real_clock(OUT, environment, kind, compiler, include_extra)
    assert not clock, clock

    sites = sum(len(names) for names in site_mutants.values())
    site_state = "applied" if all(state == "applied" for state in states.values()) else "pending"
    result = {"modes": list(MODES), "module mutants": module_mutants, "old text": old_text,
              "call sites": states, "call site mutants": site_mutants,
              "real clock": ["c11", "c++17"], "toolchain": kind, "compiler": str(compiler)}
    (OUT / "result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(f"PASS main split: {len(MODES)} modes, {len(module_mutants)} module mutants, {len(old_text)} old text "
          f"builds, {sites} call site mutants, call sites {site_state}, real clock c11 and c++17, {kind}")


if __name__ == "__main__":
    main()
