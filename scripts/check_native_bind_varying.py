"""Check the native entry of Technique::BindVaryingParams (0x7B9A08)

Parts:
1. Launcher lines. Each line must occur once and in order. Mutants change one line.
2. Registration lines of the binding script, the CMake module, the build wrapper
   and the adapter. Mutants change one line.
3. The adapter with an authored model of each lifted function, in the default
   build and in the build without PPU_FM4. The model checks the bytes, the
   registers of the entry contract, the route of each case and the counters.
   Mutants change the adapter source.
4. Optional, with --lifted <tree>/ppu: the real lifted functions of the tree
   replace the model. The check compiles the 15 lifted functions of the call
   closure with the generated ppu_recomp.h. Then the cases run against the
   lifted code, and the time mode compares the lifted route with the native
   entry. Generated guest code is not in the repository, so CI does not run
   this part.
No game runs.

Run: python scripts/check_native_bind_varying.py [--lifted <tree>/ppu] [--time]
"""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import native_game_binding as binding  # noqa: E402


LAUNCHER = ROOT / "scripts/run.py"
HOOK = ROOT / "src/motorstorm/bind_varying.cpp"
CMAKE = ROOT / "src/motorstorm/native_world.cmake"
BUILD = ROOT / "scripts/project.py"
SCRIPT = ROOT / "scripts/native_game_binding.py"
WORKFLOW = ROOT / ".github/workflows/source-audit.yml"
FIXTURES = ROOT / "scripts/fixtures"
VENDOR = ROOT / "vendor/ps3recomp/include"
FIXTURE = FIXTURES / "native_bind_varying.cpp"
API = FIXTURES / "native_bind_varying_api.h"

SYMBOL = "func_007B9A08"
ORIGINAL = "game_original_bind_varying"
NATIVE = "native_bind_varying"
VARIABLE = "MS_NATIVE_BIND_VARYING"
MESSAGE = "MS_NATIVE_BIND_VARYING must be 0, 1 or shadow"
TAG = "[native-bind-varying]"

# The lifted functions of the call closure below the entry, and the unit of
# the tree that holds each one. The tree build/generated/ppu5-vmx-local.
LIFTED_UNITS = {
    "func_007B858C": "ppu_recomp.cpp_003.cpp", "func_007B788C": "ppu_recomp.cpp_003.cpp",
    "func_007B9A08": "ppu_recomp.cpp_003.cpp", "func_007B1840": "ppu_recomp.cpp_006.cpp",
    "func_007B1820": "ppu_recomp.cpp_006.cpp", "func_00C7DFE0": "ppu_recomp.cpp_006.cpp",
    "func_00C87D3C": "ppu_recomp.cpp_006.cpp", "func_00C8C890": "ppu_recomp.cpp_006.cpp",
    "func_00C8C8C4": "ppu_recomp.cpp_006.cpp", "func_00C8C980": "ppu_recomp.cpp_006.cpp",
    "func_00C8C9BC": "ppu_recomp.cpp_006.cpp", "func_00C8CA20": "ppu_recomp.cpp_006.cpp",
    "func_00C8CA4C": "ppu_recomp.cpp_006.cpp", "func_00C8D710": "ppu_recomp.cpp_006.cpp",
    "func_00C8D740": "ppu_recomp.cpp_006.cpp",
}

# 1. Launcher lines.
ARGUMENT = "    ap.add_argument('--native-bind-varying',choices=('0','1','shadow'),default='0',"
IDENTITY = ("        if not identity.get('bind_varying') or identity.get('sha256') != admitted['exe_sha256']:\n"
            "            raise SystemExit('Native bind varying requires a matching --native-bind-varying build; no process launched')")
ENVIRONMENT = "    env['MS_NATIVE_BIND_VARYING']=args.native_bind_varying"
RECORD = "    record['environment']['MS_NATIVE_BIND_VARYING'] = env['MS_NATIVE_BIND_VARYING']"
LAUNCHER_LINES = (("argument", ARGUMENT), ("identity", IDENTITY), ("environment", ENVIRONMENT),
                  ("record", RECORD))
LAUNCHER_MUTANTS = {
    "argument without 0": (ARGUMENT, ARGUMENT.replace("('0','1','shadow')", "('1','shadow')")),
    "argument without shadow": (ARGUMENT, ARGUMENT.replace("('0','1','shadow')", "('0','1')")),
    "argument default on": (ARGUMENT, ARGUMENT.replace("default='0'", "default='1'")),
    "argument default shadow": (ARGUMENT, ARGUMENT.replace("default='0'", "default='shadow'")),
    "identity not checked": (IDENTITY, ""),
    "identity ignores the exe": (IDENTITY, IDENTITY.replace(" or identity.get('sha256') != admitted['exe_sha256']", "")),
    "environment not set": (ENVIRONMENT, ""),
    "environment sets the wrong name": (ENVIRONMENT, "    env['MS_NATIVE_BIND_VARYINGS']=args.native_bind_varying"),
    "record without the environment": (RECORD, ""),
}


def audit_launcher(text):
    places = []
    for name, line in LAUNCHER_LINES:
        assert text.count(line) == 1, f"launcher: {name} occurs {text.count(line)} times"
        places.append(text.index(line))
    assert places == sorted(places), "launcher: wrong order"


# 2. Registration lines.
CMAKE_OPTION = 'option(PORT_NATIVE_BIND_VARYING "Bind the native entry of Technique::BindVaryingParams" OFF)'
CMAKE_SKIP = " AND NOT PORT_NATIVE_BIND_VARYING"
CMAKE_BINDING_OPTION = "        list(APPEND binding_options --native-bind-varying)"
CMAKE_SOURCE = ('        list(APPEND baseline_sources '
                '"${MOTORSTORM_NATIVE_SOURCE_DIR}/bind_varying.cpp")')
BUILD_OPTION = "b.add_argument('--native-bind-varying',action='store_true'"
BUILD_REQUEST = ("bind_varying = args.native_bind_varying and "
                 "hashlib.sha256(c['elf'].read_bytes()).hexdigest() == PRODUCTION.elf_sha256")
BUILD_DEFINE = "f'-DPORT_NATIVE_BIND_VARYING={\"ON\" if bind_varying else \"OFF\"}',"
BUILD_FLAG = "identity['bind_varying']=bind_varying"
BUILD_RECORD = "or args.depth_observer or bind_varying or args.capture_jobs or memory_copy or frame_time:"
CONTRACT = ("BIND_VARYING = Contract(PRODUCTION.elf_sha256,\n"
            f"    '{binding.BIND_VARYING.body_sha256}',\n"
            f"    '{SYMBOL}', '{ORIGINAL}', '{NATIVE}')")
KNOWN = "FRAME_TIME, BIND_VARYING, MENU_VIDEO, MEMCPY,"
SCRIPT_OPTION = "parser.add_argument('--native-bind-varying', action='store_true',"
SCRIPT_SELECT = "        selected.append(BIND_VARYING)"
HOOK_ORIGINAL = f"void {ORIGINAL}(ppu_context*);"
HOOK_ENTRY = f"void {NATIVE}(ppu_context* ctx) {{"
# The adapter calls the lifted functions by these names.
HOOK_CALLS = ("call_stub(0x007B7930, func_00C7DFE0);", "call_stub(back, func_00C8D710);",
              "call_stub(0x007B9AF0, func_00C8CA20);")
WORKFLOW_STEP = "        run: python scripts/check_native_bind_varying.py"


def audit_registration(cmake, build, script, hook, workflow):
    # Each early return of the CMake module names every port option.
    assert cmake.count(CMAKE_OPTION) == 1, "cmake: option"
    assert cmake.count(CMAKE_SKIP) == 2, f"cmake: skip occurs {cmake.count(CMAKE_SKIP)} times"
    assert cmake.count(CMAKE_BINDING_OPTION) == 1, "cmake: binding option"
    assert cmake.count(CMAKE_SOURCE) == 1, "cmake: source"
    assert build.count(BUILD_OPTION) == 1, "build: option"
    assert build.count(BUILD_REQUEST) == 1, "build: request"
    assert build.count(BUILD_DEFINE) == 1, "build: define"
    assert build.count(BUILD_FLAG) == 1, "build: identity flag"
    assert build.count(BUILD_RECORD) == 1, "build: record"
    assert script.count(CONTRACT) == 1, "binding script: contract"
    assert script.count(KNOWN) == 1, "binding script: known list"
    assert script.count(SCRIPT_OPTION) == 1, "binding script: option"
    assert script.count(SCRIPT_SELECT) == 1, "binding script: selection"
    assert hook.count(HOOK_ORIGINAL) == 1, "adapter: original"
    assert hook.count(HOOK_ENTRY) == 1, "adapter: entry"
    for call in HOOK_CALLS:
        assert hook.count(call) == 1, f"adapter: {call}"
    assert workflow.count(WORKFLOW_STEP) == 2, "workflow must run the check in both jobs"


REGISTRATION_MUTANTS = (
    ("cmake option default on", "cmake", CMAKE_OPTION, CMAKE_OPTION.replace(" OFF)", " ON)")),
    ("cmake early return skips the option", "cmake", CMAKE_SKIP, "", 2),
    ("cmake without binding option", "cmake", CMAKE_BINDING_OPTION, ""),
    ("cmake without source", "cmake", CMAKE_SOURCE, ""),
    ("build without option", "build", BUILD_OPTION, "b.add_argument('--bind-varying',action='store_true'"),
    ("build binds any ELF", "build", BUILD_REQUEST, "bind_varying = args.native_bind_varying"),
    ("build without define", "build", BUILD_DEFINE, ""),
    ("build without identity flag", "build", BUILD_FLAG, ""),
    ("build without record", "build", BUILD_RECORD, "or args.depth_observer or args.capture_jobs or memory_copy or frame_time:"),
    ("binding of another function", "script", CONTRACT, CONTRACT.replace(SYMBOL, "func_007B9A04")),
    ("binding of another body", "script", CONTRACT, CONTRACT.replace(binding.BIND_VARYING.body_sha256, "0" * 64)),
    ("binding with another original", "script", CONTRACT, CONTRACT.replace(ORIGINAL, "game_original_bind")),
    ("binding with another entry", "script", CONTRACT, CONTRACT.replace(NATIVE, "motorstorm_bind_varying")),
    ("binding not known", "script", KNOWN, "FRAME_TIME, MENU_VIDEO, MEMCPY,"),
    ("binding without option", "script", SCRIPT_OPTION, ""),
    ("binding never selected", "script", SCRIPT_SELECT, ""),
    ("adapter without original", "hook", HOOK_ORIGINAL, ""),
    ("adapter with another entry", "hook", HOOK_ENTRY, "void motorstorm_bind_varying(ppu_context* ctx) {"),
    ("adapter calls another format function", "hook", HOOK_CALLS[0], "call_stub(0x007B7930, func_00C7DFE4);"),
    ("workflow without the check", "workflow", WORKFLOW_STEP + "\n", "", 2),
)


def changed(text, replacements):
    """Apply each (before, after) pair. Each text must occur `count` times.
    `count` is 1 unless the pair has a third item."""
    for before, after, *count in replacements:
        expected = count[0] if count else 1
        assert text.count(before) == expected, f"{before!r} occurs {text.count(before)} times"
        text = text.replace(before, after)
    return text


def rejects(texts, audit, mutants):
    """Each mutant must fail the audit. The function returns the names of the
    rejected mutants. A mutant is (name, key, before, after[, count])."""
    names = []
    for name, key, before, after, *count in mutants:
        mutant = dict(texts)
        mutant[key] = changed(texts[key], [(before, after, *count)])
        assert mutant[key] != texts[key], name
        try:
            audit(mutant)
        except AssertionError:
            names.append(name)
        else:
            raise AssertionError(f"mutant survived: {name}")
    return names


# 3. The adapter with the fixture.
# Each mutant changes one rule of the adapter. The native and the shadow mode
# must fail for each mutant.
ADAPTER_MUTANTS = {
    "field offset without 0x20": [
        ("+ usage_index + 0x20u);", "+ usage_index + 0x00u);")],
    "frequency flag on a slot without the low five bits": [
        ("(flag << (bits & 0x1Fu));", "(flag << (bits & 0x1Eu));")],
    "binding vector not read again": [
        ("                            begin = ppu_fm_read32(varying + 4);\n"
         "                            const std::uint32_t bits",
         "                            const std::uint32_t bits")],
    "slot bits read before the lifted call": [
        ("                        bool called = false;\n"
         "                        const std::uint32_t flag = attribute(",
         "                        const std::uint32_t bits = ppu_fm_read32(begin + element * 12u + 4);\n"
         "                        bool called = false;\n"
         "                        const std::uint32_t flag = attribute("),
        ("                            begin = ppu_fm_read32(varying + 4);\n"
         "                            const std::uint32_t bits = ppu_fm_read32(begin + element * 12u + 4);\n"
         "                            mask |= (bits & 0x20u) ? 0u : (flag << (bits & 0x1Fu));",
         "                            begin = ppu_fm_read32(varying + 4);\n"
         "                            mask |= (bits & 0x20u) ? 0u : (flag << (bits & 0x1Fu));")],
    "record copy swapped": [
        ("            ppu_fm_write32(record + 0x14, word4);\n"
         "            ppu_fm_write32(record + 0x10, word0);",
         "            ppu_fm_write32(record + 0x14, word0);\n"
         "            ppu_fm_write32(record + 0x10, word4);")],
    "record copy to other offsets": [
        ("            ppu_fm_write32(record + 0x14, word4);\n"
         "            ppu_fm_write32(record + 0x10, word0);",
         "            ppu_fm_write32(record + 0x18, word4);\n"
         "            ppu_fm_write32(record + 0x14, word0);")],
    "final command with the context of the attribute": [
        ("        const std::uint32_t commands = ppu_fm_read32(toc + 0x6268);\n"
         "        if (compare && !fits(commands, 1)) {",
         "        const std::uint32_t commands = ppu_fm_read32(toc + 0x6228);\n"
         "        if (compare && !fits(commands, 1)) {")],
    "invalidate payload written after the command word": [
        ("            ppu_fm_write32(pointer + 4u, 0);\n"
         "            ppu_fm_write32(pointer + 0u, invalid_opcode);\n",
         "            ppu_fm_write32(pointer + 0u, invalid_opcode);\n"
         "            ppu_fm_write32(pointer + 4u, 0);\n")],
    "write pointer advanced by two commands": [
        ("            ppu_fm_write32(commands + 8u, pointer + 24u);",
         "            ppu_fm_write32(commands + 8u, pointer + 16u);")],
    "call skips the TOC of the stub": [
        ("        ctx->gpr[2] = toc + import_toc_delta;\n        ctx->lr = back;",
         "        ctx->gpr[2] = toc;\n        ctx->lr = back;")],
    "entry leaves LR of the body": [
        ("    body.run();\n    ctx->lr = lr;\n    current.account(false, false, false);",
         "    body.run();\n    current.account(false, false, false);")],
    "spin detector alone keeps the native entry": [
        ("    if (ppu_fm_slow || ppu_fm_spin_det) {\n        current.account(true, false, false);",
         "    if (ppu_fm_slow) {\n        current.account(true, false, false);")],
    "native call counted as a fallback": [
        ("    current.account(false, false, false);\n}",
     "    current.account(true, false, false);\n}")],
    "mode 0 does not call the lifted function": [
        ("        current.account(true, false, false);\n        game_original_bind_varying(ctx);\n        return;\n    }\n    if (current.mode == Mode::shadow) {",
         "        current.account(true, false, false);\n        return;\n    }\n    if (current.mode == Mode::shadow) {")],
    "shadow result is the native result": [
        ("    *ctx = lifted;\n    copy_out(saved.main.pointer, saved.main.bytes, saved.main.after.get());",
         "    copy_out(saved.main.pointer, saved.main.bytes, saved.main.after.get());")],
    "shadow compares a body that stopped": [
        ("    if (!body.stopped) {\n        differs = !same_contract(*ctx, lifted)",
     "    if (body.stopped || !body.stopped) {\n        differs = !same_contract(*ctx, lifted)")],
    "second stream not processed": [
        ("        for (std::uint32_t stream = 0; stream != 2; ++stream) {\n"
         "            const std::uint32_t record = render + stream * 8u + record_offset;",
         "        for (std::uint32_t stream = 0; stream != 2; stream += 2) {\n"
         "            const std::uint32_t record = render + stream * 8u + record_offset;")],
    "element stride of 8 bytes": [
        ("const std::uint32_t entry = begin + element * 12u;", "const std::uint32_t entry = begin + element * 8u;")],
    "count of elements rounded up": [
        ("        return static_cast<std::uint32_t>(static_cast<std::int64_t>(bytes >> 2) * 0xAAAAAAAB);",
         "        return static_cast<std::uint32_t>(static_cast<std::int64_t>(bytes >> 2) * 0xAAAAAAAB)\n"
         "            + ((bytes < 0 ? static_cast<std::uint32_t>(bytes) : bytes) & 3u ? 1u : 0u);")],
    "stream state at another offset": [
        ("ppu_fm_read32(object + 0x54);", "ppu_fm_read32(object + 0x50);")],
    "buffer pointer of the renderer at another offset": [
        ("        const std::uint32_t at = base + stream * 8u + 0x2B4u;",
         "        const std::uint32_t at = base + stream * 8u + 0x2A4u;")],
    "attribute record stride of 32 bytes": [
        ("        const std::uint32_t record = records + field * 24u;",
         "        const std::uint32_t record = records + field * 32u;")],
    "attribute data without the base offset": [
        ("        const std::uint32_t data = buffer + (ppu_fm_read32(buffer + 0x4C) << 2) + 0x58u;",
         "        const std::uint32_t data = buffer + (ppu_fm_read32(buffer + 0x4C) << 2);")],
    "data offset ignores the stride": [
        ("        const std::uint32_t offset_data = ppu_fm_read32(at + 4) * stride;",
         "        const std::uint32_t offset_data = ppu_fm_read32(at + 4);")],
    "field 0xFF binds the attribute": [
        ("        if (field == 0xFF) {\n            called = false;", "        if (field == 0xFE) {\n            called = false;")],
    "mismatch not counted": [
        ("current.account(outcome.fallback, !outcome.fallback, outcome.mismatch);",
         "current.account(outcome.fallback, !outcome.fallback, false);")],
    "fit test ignores the limit": [
        ("        return pointer + 8ull * count <= ppu_fm_read32(commands + 4);",
         "        return pointer + 8ull * count <= ppu_fm_read32(commands + 4) || pointer != 0;")],
    "descriptor and slot words swapped": [
        ("                        const std::uint32_t descriptor = ppu_fm_read32(entry + 8);\n"
         "                        const std::uint32_t slot = ppu_fm_read32(entry + 4);",
         "                        const std::uint32_t descriptor = ppu_fm_read32(entry + 4);\n"
         "                        const std::uint32_t slot = ppu_fm_read32(entry + 8);")],
    "usage and index words swapped": [
        ("                        const std::uint32_t usage_index = ppu_fm_read32(descriptor + 0x3C);\n"
         "                        const std::uint32_t usage = ppu_fm_read32(descriptor + 0x38);",
         "                        const std::uint32_t usage_index = ppu_fm_read32(descriptor + 0x38);\n"
         "                        const std::uint32_t usage = ppu_fm_read32(descriptor + 0x3C);")],
    "stream records at another offset": [
        ("constexpr std::uint32_t record_offset = 0x2A4;", "constexpr std::uint32_t record_offset = 0x2A0;")],
    "invalid opcode changed": [
        ("constexpr std::uint32_t invalid_opcode = 0x00041714u;", "constexpr std::uint32_t invalid_opcode = 0x00041710u;")],
    "argument 8 from another word": [
        ("        const std::uint32_t argument8 = ppu_fm_read32(record + 0x10);",
         "        const std::uint32_t argument8 = ppu_fm_read32(record + 0x14);")],
    "frequency flag from another word": [
        ("        const std::uint32_t flag = ppu_fm_read32(record + 0xC);",
         "        const std::uint32_t flag = ppu_fm_read32(record + 8);")],
    "final mask not passed in r4": [
        ("        ctx->gpr[4] = mask;\n        ctx->gpr[3] = commands;",
         "        ctx->gpr[4] = mask + 1u;\n        ctx->gpr[3] = commands;")],
    "renderer without the offset of 0x10": [
        ("ppu_fm_read32(ctx->gpr[3] + 0x20) + 0x10u;", "ppu_fm_read32(ctx->gpr[3] + 0x20) + 0x18u;")],
    "varying object at another offset": [
        ("        const std::uint32_t varying = self + 0xDCu;", "        const std::uint32_t varying = self + 0xD8u;")],
    "xer carry not set": [
        ("        ctx->xer = (ctx->xer & ~(1u << 29)) | (carry << 29);\n", "")],
    "stub return address changed": [
        ("        call_stub(0x007B7930, func_00C7DFE0);", "        call_stub(0x007B7934, func_00C7DFE0);")],
}

# A case line of the reference, the native and the shadow modes. The field
# compared= is printed in the shadow mode only.
RUN_LINE = re.compile(r"^(ok|FAIL) (.*) route=(lifted|native)(?: compared=([01]))?$")
SUMMARY = re.compile(r"^(PASS|FAIL) (reference|native|shadow|cap|mismatch) cases=(\d+) (native|compared)=(\d+) failed=(\d+)$")
COUNTER = re.compile(r"^\[native-bind-varying\] completed=(\d+) fallbacks=(\d+) shadow=(\d+) mismatch=(\d+)$")
TIME = re.compile(r"^time (lifted|native) calls=(\d+) median_us=([0-9.]+) low_us=([0-9.]+) high_us=([0-9.]+)$")
RATIO = re.compile(r"^time lifted/native ratio=([0-9.]+) elements=(\d+)$")
CASES = 33
WARM, TIMED = 3, 20


def counters(stderr, strict=True, expect_mismatch=False):
    """The counter lines of the adapter: (completed, fallbacks, shadow, mismatch).
    With strict=False the function stops at the first counter line that shows
    a mismatch or at a failed counter line."""
    lines = stderr.splitlines()
    rows = [tuple(map(int, item.groups())) for item in map(COUNTER.match, lines) if item]
    mismatch = any("mismatch at" in line for line in lines)
    if not expect_mismatch:
        if not strict and (mismatch or any(row[1] + row[2] > row[0] for row in rows)):
            raise AssertionError("counter lines show a mismatch")
        assert not mismatch, f"mismatch line: {stderr!r}"
    else:
        assert mismatch, f"missing mismatch line: {stderr!r}"
    assert rows and stderr.count(f"{TAG} enabled=") == 1, f"stderr {stderr!r}"
    for row in rows:
        assert row[1] + row[2] <= row[0], f"inconsistent counter line: {row}"
    return rows


def wrong(mode, run, strict=True):
    """Return an empty string when the run is correct. Else return the reason.
    With strict=False a mismatch line or a failed case is a reason, not an
    error of the check. The mutant loop uses it."""
    if run.returncode != 0:
        return f"exit code {run.returncode}: {run.stdout[-300:]} {run.stderr[-300:]}"
    lines = run.stdout.splitlines()
    summary = SUMMARY.fullmatch(lines[-1]) if lines else None
    if mode == "switch":
        # The adapter stops at the switch. It prints no counter line.
        if run.stdout.splitlines() != [f"message={MESSAGE}", "PASS switch"] or run.stderr:
            return f"switch {run.stdout!r} {run.stderr!r}"
        return ""
    if mode == "report":
        if run.stdout.splitlines() != ["PASS report calls=5 failed=0"]:
            return f"report {run.stdout!r}"
    elif mode == "time":
        pass
    elif not summary or summary.group(1) != "PASS":
        return f"summary {lines[-1:]!r}"
    if mode in ("reference", "native", "shadow") and any(line.startswith("FAIL ") for line in lines):
        return "a case failed"
    if summary and int(summary.group(6)) != 0:
        return f"failed cases: {lines[-1:]!r}"
    rows = counters(run.stderr, strict, expect_mismatch=(mode == "mismatch"))
    last = rows[-1]
    if mode in ("reference", "native", "shadow"):
        assert summary
        routes = [RUN_LINE.fullmatch(line) for line in lines[:-1]]
        if len(routes) != CASES or any(item is None for item in routes):
            return f"case lines {len(routes)} of {CASES}"
        if int(summary.group(3)) != CASES:
            return f"cases {summary.group(3)}"
        native = sum(item.group(3) == "native" for item in routes)
        compared = sum(item.group(4) == "1" for item in routes)
        if mode != "shadow" and any(item.group(4) for item in routes):
            return "the compared field is printed outside the shadow mode"
        if mode == "reference":
            # All calls use the lifted route.
            correct = last == (CASES, CASES, 0, 0) and native == 0
        elif mode == "native":
            # The cases with a diagnostic route, with the spin detector and with
            # the mode switch off use the lifted route: 2 of 33.
            correct = last == (CASES, 2, 0, 0) and native == CASES - 2
        else:
            # The shadow mode compares each call without a reserve path and
            # below the cap: 26 of 33. The other 7 are fallbacks.
            correct = last == (CASES, 7, 26, 0) and compared == 26
        if not correct:
            return f"counters {last} routes native={native} compared={compared}"
    elif mode == "cap":
        correct = last == (1, 1, 0, 0) and int(summary.group(3)) == 1 and int(summary.group(5)) == 0
        if not correct:
            return f"cap counters {last}"
    elif mode == "mismatch":
        correct = last == (1, 0, 1, 1) and int(summary.group(3)) == 1 and int(summary.group(5)) == 1
        if not correct:
            return f"mismatch counters {last}"
    elif mode == "report":
        # Four calls through the native entry and one through the lifted route.
        # The counter line comes at 1, 2 and 4 calls and at exit.
        correct = [row[0] for row in rows] == [1, 2, 4, 5] and last == (5, 1, 0, 0)
        if not correct:
            return f"report counters {rows}"
    elif mode == "time":
        times = {item.group(1): item for item in map(TIME.match, lines) if item}
        ratio = RATIO.match(lines[2]) if len(lines) > 2 else None
        if (len(lines) != 4 or set(times) != {"lifted", "native"} or not ratio
                or any(int(item.group(2)) != TIMED for item in times.values())
                or lines[3] not in ("PASS time model", "PASS time lifted")):
            return f"time lines {lines!r}"
        if last != (WARM + TIMED, 0, 0, 0):
            return f"time counters {last}"
    else:
        return f"unknown mode {mode}"
    return ""


def run_fixture(exe, mode, values):
    """Run one mode of the fixture with MS_NATIVE_BIND_VARYING from `values`."""
    child = dict(os.environ)
    child.pop(VARIABLE, None)
    child.pop("FIXTURE_CASE", None)
    child.update(values)
    return subprocess.run([str(exe), mode], env=child, capture_output=True, text=True, timeout=600)


def failing_cases(exe, modes):
    """Return "mode: reason" for each mode that fails."""
    failed = []
    for mode in modes:
        reason = wrong(mode, run_fixture(exe, mode, {}))
        if reason:
            failed.append(f"{mode}: {reason}")
    return failed


# Negative controls of the switch. The adapter reads the variable once, at
# its first call. The switch mode sets the value 2 in the program. A second
# control sets the value 2 in the environment of the native mode: the program
# overwrites it with the value of the mode before the first call.
SWITCH_RUNS = {
    "value 2": ("switch", {}),
    "value 2 outside the native mode": ("native", {"MS_NATIVE_BIND_VARYING": "2"}),
}


def failing_controls(exe):
    """Each negative control must give the result that its rule tells."""
    failed = []
    for name, (mode, values) in SWITCH_RUNS.items():
        run = run_fixture(exe, mode, values)
        if mode == "switch":
            if not (run.returncode == 0 and f"message={MESSAGE}" in run.stdout):
                failed.append(f"{name}: the adapter accepted the value")
        elif wrong(mode, run) != "":
            failed.append(f"{name}: {wrong(mode, run)}")
    return failed


def toolchain():
    """The compiler is MV_CLANG, then CXX, then clang-cl (c++) of the PATH."""
    environment = os.environ.copy()
    environment.pop(VARIABLE, None)
    compiler = (environment.get("MV_CLANG") or environment.get("CXX")
                or shutil.which("clang-cl" if os.name == "nt" else "c++"))
    if not compiler:
        raise SystemExit("Set MV_CLANG or CXX to the native compiler")
    name = Path(compiler).name.lower()
    return environment, compiler, name in {"cl", "cl.exe", "clang-cl", "clang-cl.exe"}


def compile_command(compiler, msvc, work, exe, include, sources, defines=(), warnings=False):
    if msvc:
        command = [compiler, "/nologo", "/std:c++17", "/O2", "/EHsc", "/D_CRT_SECURE_NO_WARNINGS"]
        command += ["/W4", "/WX"] if warnings else []
        command += [f"/Fo{work}{os.sep}", f"/Fe:{exe}"]
    else:
        command = [compiler, "-std=c++17", "-O2"]
        command += ["-Wall", "-Wextra", "-Werror"] if warnings else []
        command += ["-o", str(exe)]
    for define in defines:
        command += [f"/D{define}"] if msvc else [f"-D{define}"]
    for directory in include:
        command += [f"/I{directory}"] if msvc else ["-I", str(directory)]
    return [*command, *map(str, sources)]


def build(compiler, msvc, environment, work, exe, include, sources, defines=(), warnings=False):
    command = compile_command(compiler, msvc, work, exe, include, sources, defines, warnings)
    built = subprocess.run(command, env=environment, capture_output=True, text=True)
    assert built.returncode == 0, f"compile failed: {built.stdout + built.stderr}"
    return command


BUILDS = (("default", ()), ("legacy", ("PPU_FM4=0",)))
MODES = ("reference", "native", "shadow", "cap", "mismatch", "switch", "report")


# 4. The real lifted functions of a tree.
DEFINITION = re.compile(rb"\nvoid (func_[0-9A-F]{8})\(ppu_context\* ctx\) \{")
STUB_END = b"{ g_trampoline_fn = (void(*)(void*))func_00C8CA20; return; }"


def extract(tree):
    """The text of the lifted functions of the closure, after the preamble of
    the unit of the entry. The preamble holds the static inline helpers of the
    lifted code. A function ends where the next lifted function of its unit
    starts. `func_007B858C` is a block of import stubs: only its first stub
    belongs to the closure, so its text ends at its first `return;`."""
    units = {unit: (tree / unit).read_bytes() for unit in dict.fromkeys(LIFTED_UNITS.values())}
    pieces = []
    for unit, source in units.items():
        found = list(DEFINITION.finditer(source))
        names = [match.group(1).decode() for match in found]
        for name in (name for name in LIFTED_UNITS if LIFTED_UNITS[name] == unit):
            assert names.count(name) == 1, f"{tree / unit}: {names.count(name)} definitions of {name}"
            index = names.index(name)
            text = source[found[index].start(): found[index + 1].start() if index + 1 < len(found) else len(source)]
            if name == "func_007B858C":
                text = text[:text.index(STUB_END) + len(STUB_END)] + b"\n}\n"
            assert text.count(b"\nvoid func_") == 1, f"{name}: the text holds another function"
            pieces.append(text)
    head = units[LIFTED_UNITS[SYMBOL]]
    return head[:DEFINITION.search(head).start()] + b"".join(b"\n" + piece for piece in pieces)


def lifted_slice(tree, work):
    """Write the lifted functions of the closure into one unit of the build."""
    path = work / "lifted_slice.cpp"
    path.write_bytes(extract(tree))
    return path


def timing(run):
    """The two time rows and the ratio of the time mode: (label, lifted, native, ratio)."""
    times = {match.group(1): float(match.group(3)) for match in map(TIME.match, run.stdout.splitlines()) if match}
    ratio = [float(match.group(1)) for match in map(RATIO.match, run.stdout.splitlines()) if match]
    assert set(times) == {"lifted", "native"} and len(ratio) == 1, f"time lines {run.stdout!r}"
    return times["lifted"], times["native"], ratio[0]


# 5. main.
def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--lifted", type=Path, help="the ppu directory of a generated tree: run the real lifted code")
    parser.add_argument("--time", action="store_true", help="also run the time mode")
    options = parser.parse_args()
    work = ROOT / "build/self-tests/native-bind-varying/check"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)

    # Parts 1 and 2: the lines of the wiring.
    texts = {"launcher": LAUNCHER.read_text(encoding="utf-8"),
             "cmake": CMAKE.read_text(encoding="utf-8"), "build": BUILD.read_text(encoding="utf-8"),
             "script": SCRIPT.read_text(encoding="utf-8"), "hook": HOOK.read_text(encoding="utf-8"),
             "workflow": WORKFLOW.read_text(encoding="utf-8")}
    rejected = rejects(texts, lambda item: audit_launcher(item["launcher"]),
                       [("launcher " + name, "launcher", *pair) for name, pair in LAUNCHER_MUTANTS.items()])
    rejected += rejects(texts, lambda item: audit_registration(
        item["cmake"], item["build"], item["script"], item["hook"], item["workflow"]), REGISTRATION_MUTANTS)
    print(f"PASS wiring mutants={len(rejected)}")

    # Part 3: the adapter with the model of the lifted code.
    environment, compiler, msvc = toolchain()
    modes = MODES + (("time",) if options.time else ())
    hook = texts["hook"]
    for label, defines in BUILDS:
        directory = work / label
        directory.mkdir()
        exe = directory / ("fixture.exe" if msvc else "fixture")
        include = [FIXTURES, VENDOR]
        options_set = ["MOTORSTORM_BIND_VARYING_FIXTURE", *defines]
        build(compiler, msvc, environment, directory, exe, include, [HOOK, FIXTURE], options_set)
        failed = failing_cases(exe, modes) + failing_controls(exe)
        assert not failed, f"{label}: " + "; ".join(failed)
        print(f"PASS {label} modes={len(modes)}")
        # Each mutant of the adapter must make the native or the shadow mode
        # fail.
        survivors = []
        for name, replacements in ADAPTER_MUTANTS.items():
            mutant = directory / "mutant.cpp"
            mutant.write_text(changed(hook, replacements), encoding="utf-8", newline="\n")
            build(compiler, msvc, environment, directory, exe, include, [mutant, FIXTURE], options_set)
            failed = []
            for mode in ("reference", "native", "shadow", "mismatch"):
                try:
                    reason = wrong(mode, run_fixture(exe, mode, {}), strict=False)
                except AssertionError as error:
                    reason = str(error)
                if reason:
                    failed.append(f"{mode}: {reason}")
                    break
            if not failed:
                survivors.append(name)
        assert not survivors, f"{label}: mutants survived: {survivors}"
        print(f"PASS {label} modes={len(modes)} mutants={len(ADAPTER_MUTANTS)}")

    # Part 4: the real lifted code of a tree. The model above is not compiled.
    if options.lifted:
        tree = options.lifted.resolve()
        binding.transform((tree / LIFTED_UNITS[SYMBOL]).read_bytes(), binding.BIND_VARYING)
        directory = work / "lifted"
        directory.mkdir()
        exe = directory / ("real.exe" if msvc else "real")
        slice_ = lifted_slice(tree, directory)
        include = [FIXTURES, tree, VENDOR]
        options_set = ["MOTORSTORM_BIND_VARYING_REAL_LIFTED"]
        build(compiler, msvc, environment, directory, exe, include, [HOOK, slice_, FIXTURE], options_set)
        failed = failing_cases(exe, MODES)
        assert not failed, "lifted: " + "; ".join(failed)
        print(f"PASS lifted modes={len(MODES)}")
        if options.time:
            run = run_fixture(exe, "time", {})
            reason = wrong("time", run)
            assert not reason, f"lifted: time: {reason}"
            lifted, native, ratio = timing(run)
            print(f"TIME lifted_us={lifted:.4f} native_us={native:.4f} ratio={ratio:.3f}")
            (directory / "time.json").write_text(json.dumps(
                {"lifted_us": lifted, "native_us": native, "ratio": ratio}), encoding="utf-8")
    print("PASS")


if __name__ == "__main__":
    main()
