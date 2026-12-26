"""MS_RENDER_SPLIT: the check of the parts of the render section (issue 333).

1. The header (src/motorstorm/main_split.h) with the fixture: every mode, then
   the real clock in C11 and C++17.
2. The mutants of the header. Each must fail a mode, or the link.
3. The call sites in the six files of the tree: every hook is there once, and
   a missing or wrong hook fails the audit. The workflow runs this check in
   both jobs, after check_main_split.py.

The helpers of check_main_split.py build the fixture.
"""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import check_main_split as base  # noqa: E402
import render_split_sites as sites  # noqa: E402

ROOT = base.ROOT
OUT = ROOT / "build/self-tests/render-split"
WORKFLOW = ROOT / ".github/workflows/source-audit.yml"
HEADER = ROOT / "src/motorstorm/main_split.h"
FIXTURE = ROOT / "scripts/fixtures/render_split_fixture.cpp"
CFIXTURE = ROOT / "scripts/fixtures/render_split_fixture_c.c"
REAL = ROOT / "scripts/fixtures/render_split_real.cpp"

MAIN_SPLIT_STEP = "        run: python scripts/check_main_split.py\n"
WORKFLOW_STEP = ("      - name: Render split timers (MS_RENDER_SPLIT)\n"
                 "        run: python scripts/check_render_split.py\n")

MAIN = "MS_MAIN_SPLIT"
VARIABLE = "MS_RENDER_SPLIT"

# The lines of the fixture: five frames over two seconds.
MAIN_LINES = (
    "[mainsplit] frames=4 havok=0 steps=0 flips=0 wall_us=1097900 frame=2750/2270 logic=0/0 "
    "havok=0/0 step=0/0 render=2600/2200 flip=0/0 tid=1\n"
    "[mainsplit] frames=1 havok=0 steps=0 flips=0 wall_us=1000100 frame=100/80 logic=0/0 "
    "havok=0/0 step=0/0 render=100/80 flip=0/0 tid=1\n")
PART_LINES = (
    # A part has the wall clock only (see the header): wall_us,count.
    # Frame one: shadow 150, wait 350, hle 100 and 40, host 60, bindauto 100.
    # Frame two: shadow 100, two hle parts of no time, wait 150.
    # Frame three: eight parts in each other: shadow, bindauto and wait 20 each, hle and host 10.
    "[rendersplit] frames=4 render=2600/2200 shadow=270,4 bindauto=120,3 wait=520,4 "
    "hle=150,5 host=70,2 guest=1470 tid=1\n"
    "[rendersplit] frames=1 render=100/80 shadow=0,0 bindauto=0,0 wait=0,0 "
    "hle=100,1 host=0,0 guest=0 tid=1\n")
BAD_LINES = "[rendersplit] MS_RENDER_SPLIT must be 0 or 1, got '%s'; the parts are off\n"
assert len(MAIN_LINES.splitlines()) == len(PART_LINES.splitlines()) == 2
# The line of the parts follows the line of its second.
ON_LINES = "".join(main + part for main, part in zip(MAIN_LINES.splitlines(keepends=True),
                                                      PART_LINES.splitlines(keepends=True)))
assert ON_LINES != MAIN_LINES + PART_LINES

# The name of a mode: the values of the environment, the lines of the fixture.
MODES = {
    "off": ({MAIN: "1"}, MAIN_LINES),
    "off with 0": ({MAIN: "1", VARIABLE: "0"}, MAIN_LINES),
    "on": ({MAIN: "1", VARIABLE: "1"}, ON_LINES),
    "reject value 2": ({MAIN: "1", VARIABLE: "2"}, BAD_LINES % "2" + MAIN_LINES),
    "reject empty value": ({MAIN: "1", VARIABLE: ""}, BAD_LINES % "" + MAIN_LINES),
    "main split off": ({MAIN: "0", VARIABLE: "1"}, ""),  # the parts need the main split
}

# 1. The mutants of the header. Each replaces a text once.
ENTER_CHECK = "    if (s->mode != MS_SPLIT_ON || s->render_depth == 0 || part < 0) return 0;\n"
SUMS = "    own->wall_us += wall - s->part_inner_wall[top];\n"
INNER = "    if (top > 0) s->part_inner_wall[top - 1] += wall;\n"
MODULE_MUTANTS = [
    ("parts on by default",
     [('    const int off = value == NULL || strcmp(value, "0") == 0;\n', '    const int off = 0;\n', 1)]),
    ("bad value accepted",
     [('    const int on = !off && strcmp(value, "1") == 0;\n', '    const int on = !off;\n', 1)]),
    ("switch of the parts not read",
     [("    if (s->part_mode == MS_SPLIT_UNREAD) main_split_part_read_switch(s);\n", "", 1)]),
    ("line of the parts never", [("    if (s->part_mode == MS_SPLIT_ON) main_split_part_line(s,",
                                  "    if (0) main_split_part_line(s,", 1)]),
    ("parts not reset", [("    memset(s->part, 0, sizeof s->part);\n", "", 1)]),
    ("inner time counted twice", [(SUMS, "    own->wall_us += wall;\n", 1)]),
    ("inner time not passed up", [(INNER, "", 1)]),
    ("part time not summed", [(SUMS, "    own->wall_us += 0 * wall;\n", 1)]),
    ("part closes not counted", [("    ++own->count;\n", "", 1)]),
    ("part outside the render section", [(ENTER_CHECK, ENTER_CHECK.replace(" || s->render_depth == 0", ""), 1)]),
    ("part of another thread counts",
     [("    if (MS_SPLIT_THREAD() != s->owner) return 0;\n    if (s->part_depth >= MS_PART_DEPTH_MAX) return 0;\n",
       "    if (s->part_depth >= MS_PART_DEPTH_MAX) return 0;\n", 1)]),
    ("part without a limit", [("    if (s->part_depth >= MS_PART_DEPTH_MAX) return 0;\n", "", 1)]),
    ("leave of a wrong token closes", [("    if (token <= 0 || token != s->part_depth) return;",
                                       "    if (token <= 0) return;", 1)]),
    ("leave closes nothing", [("    if (token <= 0 || token != s->part_depth) return;", "    if (token >= 0) return;", 1)]),
    ("open part survives its section",
     [("    while (s->part_depth > 0) main_split_part_close(s, now);\n", "", 1)]),
    ("render section not counted", [("    if (section == MS_SPLIT_RENDER) ++s->render_depth;\n", "", 1)]),
    ("render section not released", [("    if (s->render_depth > 0) --s->render_depth;\n", "", 1)]),
    ("guest is the render section",
     [("(render_wall > wall ? render_wall - wall : 0)", "render_wall - wall + wall", 1)]),
    ("scope does not close", [("        if (token > 0) main_split_part_leave(token);\n", "", 1)]),
    ("state per translation unit",
     [("__declspec(selectany)\n", "", 1), ("__attribute__((weak))\n", "", 1)]),
]
LINK_MUTANTS = {"state per translation unit"}
LINK_FAILURES = ("LNK", "multiple definition", "duplicate symbol")

# The parts read the wall clock only. The CPU clock of a thread costs too much
# per part (Cost in docs/NATIVE_GAME.md). A read that changes no sum of the
# fixture is still caught: the audit is on the text.
PARTS_BEGIN = "/* ---- The parts of the render section (MS_RENDER_SPLIT). ---- */\n"
PARTS_END = "#ifdef __cplusplus\n// A section from its construction to the end of the scope, on every return\n"
CPU_READ = "MS_SPLIT_CPU_US()"
PART_ENTER_NOW = "    const uint64_t now = MS_SPLIT_NOW_US();\n    const int top = s->part_depth;\n"
PART_LEAVE_NOW = "    main_split_part_close(s, MS_SPLIT_NOW_US());\n"
TEXT_MUTANTS = [
    ("CPU clock in the enter of a part",
     [(PART_ENTER_NOW, PART_ENTER_NOW.replace("MS_SPLIT_NOW_US();", "MS_SPLIT_NOW_US() + MS_SPLIT_CPU_US();"), 1)]),
    ("CPU clock in the leave of a part",
     [(PART_LEAVE_NOW, PART_LEAVE_NOW.replace("MS_SPLIT_NOW_US()", "MS_SPLIT_NOW_US() + MS_SPLIT_CPU_US()"), 1)]),
]


def audit_module(text):
    """The code of the parts has no reading of the CPU clock."""
    assert PARTS_BEGIN in text and PARTS_END in text, "main_split.h: the block of the parts is not found"
    parts = text[text.index(PARTS_BEGIN):text.index(PARTS_END)]
    assert CPU_READ not in parts, "main_split.h: a part of the render section reads the CPU clock"

# 3. The call sites: every edit reversed, and a wrong form of each hook.
def part_scope(part):
    return sites.part_scope(part)


CALL_SITE_MUTANTS = {
    sites.SHADOW: [
        ("scope without the include", [sites.SITE_EDITS[sites.SHADOW][0][::-1] + (1,)]),
        ("scope without the part", [sites.SITE_EDITS[sites.SHADOW][1][::-1] + (1,)]),
        ("list without the part", [sites.SITE_EDITS[sites.SHADOW][2][::-1] + (1,)]),
        ("scope of the wrong part", [(sites.SHADOW_SCOPE.replace("    Runtime& rt", part_scope("MS_PART_SHADOW") + "    Runtime& rt"),
                                      sites.SHADOW_SCOPE.replace("    Runtime& rt", part_scope("MS_PART_WAIT") + "    Runtime& rt"), 1)]),
        ("list of the wrong part", [(sites.SHADOW_LIST.replace("    Runtime& rt", part_scope("MS_PART_SHADOW") + "    Runtime& rt"),
                                     sites.SHADOW_LIST.replace("    Runtime& rt", part_scope("MS_PART_HLE") + "    Runtime& rt"), 1)]),
    ],
    sites.BIND_AUTO: [
        ("bind auto without the include", [sites.SITE_EDITS[sites.BIND_AUTO][0][::-1] + (1,)]),
        ("bind auto include inside the fixture branch",
         [(sites.PART_INCLUDE + '#ifdef MOTORSTORM_BIND_AUTO_FIXTURE\n',
           '#ifdef MOTORSTORM_BIND_AUTO_FIXTURE\n' + sites.PART_INCLUDE, 1)]),
        ("bind auto without the part", [sites.SITE_EDITS[sites.BIND_AUTO][1][::-1] + (1,)]),
        ("bind auto after the early return",
         [(sites.BIND_AUTO_ENTRY.replace("    State& s = state();", part_scope("MS_PART_BINDAUTO") + "    State& s = state();"),
           sites.BIND_AUTO_ENTRY, 1),
          ("    if (s.mode == State::Mode::off) {\n", part_scope("MS_PART_BINDAUTO") + "    if (s.mode == State::Mode::off) {\n", 1)]),
    ],
    sites.JOB_WAIT: [
        ("job wait without the include", [sites.SITE_EDITS[sites.JOB_WAIT][0][::-1] + (1,)]),
        ("job wait without the part", [sites.SITE_EDITS[sites.JOB_WAIT][1][::-1] + (1,)]),
        ("job wait of the wrong part",
         [(sites.JOB_WAIT_ENTRY.replace("    State* runtime = nullptr;", part_scope("MS_PART_WAIT") + "    State* runtime = nullptr;"),
           sites.JOB_WAIT_ENTRY.replace("    State* runtime = nullptr;", part_scope("MS_PART_SHADOW") + "    State* runtime = nullptr;"), 1)]),
    ],
    sites.HLE: [
        ("hle without the include", [sites.SITE_EDITS[sites.HLE][0][::-1] + (1,)]),
        ("hle without the part", [sites.SITE_EDITS[sites.HLE][1][::-1] + (1,)]),
        ("hle part outside the guard", [(sites.HLE_MARK, part_scope("MS_PART_HLE"), 1)]),
        ("hle include outside the guard",
         [(sites.HLE_INCLUDE, '#include "motorstorm/main_split.h"\n', 1)]),
        ("hle of the wrong part", [(sites.HLE_MARK, sites.HLE_MARK.replace("MS_PART_HLE", "MS_PART_HOST"), 1)]),
    ],
    sites.GCM: [
        ("pump without the enter", [sites.SITE_EDITS[sites.GCM][0][::-1] + (1,)]),
        ("pump without the leave", [sites.SITE_EDITS[sites.GCM][1][::-1] + (1,)]),
        ("boundary without the enter", [sites.SITE_EDITS[sites.GCM][2][::-1] + (1,)]),
        ("boundary without the leave", [sites.SITE_EDITS[sites.GCM][3][::-1] + (1,)]),
        ("pump enter outside the guard",
         [(sites.PUMP_ENTER_NEW, sites.PUMP_ENTER.replace(
             "    long p", "    const int split_part = main_split_part_enter(MS_PART_HOST);\n    long p"), 1)]),
        ("boundary enter before the null check",
         [(sites.BOUNDARY_ENTER_NEW,
           "#ifdef MOTORSTORM_MAIN_SPLIT\n    const int split_part = main_split_part_enter(MS_PART_HOST);\n#endif\n"
           + sites.BOUNDARY_ENTER, 1)]),
        ("boundary of the wrong part",
         [(sites.BOUNDARY_ENTER_NEW, sites.BOUNDARY_ENTER_NEW.replace("MS_PART_HOST", "MS_PART_HLE"), 1)]),
        ("a guard line without a mark",
         [(sites.PUMP_LEAVE_NEW, sites.PUMP_LEAVE_NEW.replace("#endif\n", "#endif\n#ifdef MOTORSTORM_MAIN_SPLIT\n"), 1)]),
    ],
    sites.CMAKE: [
        ("hle unit without the include path",
         [([line for line in sites.CMAKE_HLE.splitlines(keepends=True) if "INCLUDE_DIRECTORIES" in line][0], "", 1)]),
        ("hle unit without the macro",
         [([line for line in sites.CMAKE_HLE.splitlines(keepends=True) if "COMPILE_DEFINITIONS" in line][0], "", 1)]),
    ],
}


class Fixture:
    """The builds of the fixture. Each build has its own folder with a copy of
    the header and of the two files: the quoted include finds the copy."""

    def __init__(self, out, environment, kind, compiler):
        self.out, self.environment, self.kind, self.compiler = out, environment, kind, compiler

    def build(self, work, header=None):
        """The exe, or the problem text. `header` replaces the header: the mutants."""
        work.mkdir(parents=True, exist_ok=True)
        (work / "main_split.h").write_text(
            header if header is not None else HEADER.read_text(encoding="utf-8"),
            encoding="utf-8", newline="\n")
        objects = []
        for source, language in ((CFIXTURE, "c"), (FIXTURE, "c++")):
            copy = work / source.name
            copy.write_text(source.read_text(encoding="utf-8"), encoding="utf-8", newline="\n")
            obj = work / (source.stem + (".obj" if self.kind == "msvc" else ".o"))
            command = base.compile_command(self.kind, self.compiler, copy, obj, [work], language, False)
            problem = base.run_command(command, self.environment, work / (source.name + ".log"))
            if problem:
                return problem
            objects.append(obj)
        exe = work / ("fixture.exe" if os.name == "nt" else "fixture")
        problem = base.run_command(base.link_command(self.kind, self.compiler, objects, exe),
                                   self.environment, work / "link.log")
        return problem or exe

    def run(self, exe, mode, lines=None):
        """None when the mode passes, else the problem."""
        values, expected_lines = MODES[mode]
        lines = lines if lines is not None else expected_lines
        child = {key: value for key, value in self.environment.items() if key not in (MAIN, VARIABLE)}
        child.update(values)
        expected = self.out / (base.slug(mode) + ".txt")
        expected.write_text(lines, encoding="utf-8", newline="\n")
        run = base.subprocess.run([str(exe), str(expected)], env=child, capture_output=True, text=True, timeout=60)
        if run.returncode != 0:
            return f"exit {run.returncode}: {run.stderr[-600:]}"
        if run.stdout != lines + "PASS\n":
            return f"stdout {run.stdout[-600:]!r}"
        return None

    def failing(self, exe, modes=tuple(MODES)):
        return {mode: problem for mode in modes if (problem := self.run(exe, mode))}


def audit(text, path):
    """Passes when every hook of the file is there once."""
    for _, new in sites.SITE_EDITS[path]:
        assert text.count(new) == 1, f"{path}: a hook is missing or is not there once: {new[:70]!r}"
    if path == sites.GCM:
        # The guard of the marks of the main split is the guard of these marks
        # too: check_main_split.py counts the same guard lines in this file.
        guards = text.count(base.GUARD)
        assert guards == 3 + base.RENDER_SPLIT_GUARDS, \
            f"{path}: {guards} guard lines of the main split, {3 + base.RENDER_SPLIT_GUARDS} expected"


def audit_workflow(text):
    """The workflow runs this check in both jobs, after check_main_split.py."""
    count = text.count(WORKFLOW_STEP)
    assert count == 2, f"source-audit.yml: {count} steps of check_render_split.py, 2 expected"
    after = text.count(MAIN_SPLIT_STEP + WORKFLOW_STEP)
    assert after == 2, "source-audit.yml: the step does not follow the main split step in the two jobs"


WORKFLOW_MUTANTS = [
    ("step of the two jobs", [(WORKFLOW_STEP, "", 2)]),
    ("step before the main split step",
     [(MAIN_SPLIT_STEP + WORKFLOW_STEP,
       WORKFLOW_STEP + "      - name: Main thread split (MS_MAIN_SPLIT)\n" + MAIN_SPLIT_STEP, 2)]),
    ("step of another script",
     [("        run: python scripts/check_render_split.py\n",
       "        run: python scripts/check_render_split_x.py\n", 2)]),
]


def real_clock(environment, kind, compiler, include_extra):
    """The header with the clocks of the host, in C11 and in C++17."""
    work = OUT / "real-clock"
    work.mkdir(parents=True, exist_ok=True)
    (work / "main_split.h").write_text(HEADER.read_text(encoding="utf-8"), encoding="utf-8", newline="\n")
    definition = ["/DRENDER_SPLIT_REAL_CLOCK"] if kind == "msvc" else ["-DRENDER_SPLIT_REAL_CLOCK"]
    for source, language in ((CFIXTURE, "c"), (REAL, "c++")):
        copy = work / source.name
        copy.write_text(source.read_text(encoding="utf-8"), encoding="utf-8", newline="\n")
        obj = work / (source.stem + (".obj" if kind == "msvc" else ".o"))
        command = base.compile_command(kind, compiler, copy, obj, [work, *include_extra], language, False)
        if source == CFIXTURE:
            command = command[:1] + definition + command[1:]
        problem = base.run_command(command, environment, work / (source.name + ".log"))
        if problem:
            return f"{language}: {problem}"
    return None


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    environment, compiler, kind = base.toolchain()
    include_extra = [ROOT / "vendor/ps3recomp/include"] if os.name == "nt" else [
        ROOT / "vendor/ps3recomp/runtime/platform", ROOT / "vendor/ps3recomp/include"]
    fixture = Fixture(OUT, environment, kind, compiler)

    # 1. The header and the modes.
    exe = fixture.build(OUT / "base")
    assert not isinstance(exe, str), f"the fixture does not build: {exe}"
    problems = fixture.failing(exe)
    assert not problems, problems

    # 2. The mutants of the header.
    module = HEADER.read_text(encoding="utf-8")
    text_mutants = base.rejects(module, audit_module, TEXT_MUTANTS)
    module_mutants = []
    for name, replacements in MODULE_MUTANTS:
        built = fixture.build(OUT / "module" / base.slug(name), header=base.changed(module, replacements))
        if name in LINK_MUTANTS:
            assert isinstance(built, str) and any(word in built for word in LINK_FAILURES), f"mutant accepted: {name}"
            module_mutants.append(name)
            continue
        assert not isinstance(built, str), f"the mutant does not build: {name}: {built}"
        failed = fixture.failing(built)
        assert failed, f"mutant accepted: {name}"
        module_mutants.append(name)

    # 3. The call sites and the workflow step.
    site_mutants = {}
    for path in sites.FILES:
        text = sites.read(path)
        audit(text, path)
        site_mutants[path] = base.rejects(text, lambda changed_text, path=path: audit(changed_text, path),
                                          CALL_SITE_MUTANTS[path])
    workflow = WORKFLOW.read_text(encoding="utf-8")
    audit_workflow(workflow)
    workflow_mutants = base.rejects(workflow, audit_workflow, WORKFLOW_MUTANTS)

    # 4. The real clock.
    clock = real_clock(environment, kind, compiler, include_extra)
    assert not clock, clock

    count = sum(len(names) for names in site_mutants.values())
    result = {"modes": list(MODES), "module mutants": module_mutants, "text mutants": text_mutants,
              "call site mutants": site_mutants, "workflow mutants": workflow_mutants,
              "real clock": ["c11", "c++17"], "toolchain": kind, "compiler": str(compiler),
              "header": str(HEADER)}
    (OUT / "result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(f"PASS render split: {len(MODES)} modes, {len(module_mutants)} header mutants, "
          f"{len(text_mutants)} text mutants, {count} call site mutants over {len(sites.FILES)} files, "
          f"{len(workflow_mutants)} workflow mutants, real clock c11 and c++17, {kind}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
