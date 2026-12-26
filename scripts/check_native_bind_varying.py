"""Check the native entry of Technique::BindVaryingParams (0x7B9A08)

Parts:
1. Launcher behavior: runs scripts/run.py against a mocked process boundary
   to test default mode 0, admission of modes 1 and shadow, rejection of
   unmatched builds or mismatched hashes, and invalid mode values.
2. Binding and build wiring: tests native_game_binding.py contract fields,
   transform behavior, CLI selection, and audits CMake, build wrapper, and CI
   workflow lines (including verifying CI omits --lifted).
3. The adapter compiled with warnings as errors against an authored model of
   each lifted function, in default and PPU_FM4=0 builds. Checks bytes,
   observable registers, zero live writes / coherent notifies in shadow mode,
   exact per-command invalidate write order, routes, counters, and adapter
   mutants covering all five review findings.
4. Optional, with --lifted <tree>/ppu: replaces the model with the 15 real
   lifted functions of the call closure from a local generated tree. Generated
   guest code is private and not in the repository, so CI does not run this
   part.
No game runs.

Run: python scripts/check_native_bind_varying.py [--lifted <tree>/ppu] [--time]
"""

import argparse
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from dataclasses import replace
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import native_game_binding as binding  # noqa: E402
import run as launcher  # noqa: E402
import runtime_profile as profile  # noqa: E402


LAUNCHER = ROOT / "scripts/run.py"
HOOK = ROOT / "src/motorstorm/bind_varying.cpp"
CMAKE = ROOT / "src/motorstorm/native_world.cmake"
BUILD = ROOT / "scripts/project.py"
WORKFLOW = ROOT / ".github/workflows/source-audit.yml"
FIXTURES = ROOT / "scripts/fixtures"
VENDOR = ROOT / "vendor/ps3recomp/include"
FIXTURE = FIXTURES / "native_bind_varying.cpp"

SYMBOL = "func_007B9A08"
ORIGINAL = "game_original_bind_varying"
NATIVE = "native_bind_varying"
VARIABLE = "MS_NATIVE_BIND_VARYING"
MESSAGE = "MS_NATIVE_BIND_VARYING must be 0, 1 or shadow"
TAG = "[native-bind-varying]"
CURATED_CAPABILITY = 'void authored(void) { if (getenv("SPU_PM_INTERP")) return; }\n'

# The lifted functions of the call closure below the entry, and the unit of
# the tree that holds each one.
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


# 1. Executable launcher behavior check (replaces source-string launcher audit).
def check_launcher_behavior(work):
    """Run scripts/run.py against a mocked Popen boundary and verify admission."""
    root = work / "launcher"
    root.mkdir(parents=True)
    exe = root / "build/native/ms1_recomp.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"authored inert executable identity; never executed")
    cfg = {k: root / k for k in ("elf", "ffmpeg", "userdata", "disc", "generated")}
    cfg["elf"].write_bytes(b"authored target identity; no original program")
    source = root / "vendor/ps3recomp"
    cap_path = source / profile.CAPABILITY_SOURCE
    cap_path.parent.mkdir(parents=True, exist_ok=True)
    cap_path.write_text(CURATED_CAPABILITY, encoding="utf-8")
    base_record = dict(
        path=str(exe),
        sha256=hashlib.sha256(exe.read_bytes()).hexdigest(),
        elf_sha256=hashlib.sha256(cfg["elf"].read_bytes()).hexdigest(),
        **profile.runtime_identity(source),
    )

    def write_identity(record):
        (exe.parent / "build_identity.json").write_text(json.dumps(record), encoding="utf-8")

    def run_once(record, options, extra_env=None):
        runs_dir = root / "temp/runs"
        if runs_dir.exists():
            shutil.rmtree(runs_dir)
        write_identity(record)
        calls = []
        child = SimpleNamespace(pid=2147483647, returncode=0, poll=lambda: 0, terminate=Mock(), wait=Mock())

        def boundary(*args, **kwargs):
            calls.append((args, kwargs))
            return child

        with ExitStack() as stack:
            for obj, name, value in [
                (launcher, "ROOT", root),
                (launcher, "config", lambda: cfg),
                (launcher.psutil, "process_iter", lambda *a: []),
                (launcher.psutil, "disk_usage", lambda *a: SimpleNamespace(free=32 * 1024**3)),
                (launcher.psutil, "Process", lambda *a: SimpleNamespace(create_time=lambda: 123.5)),
                (launcher.subprocess, "Popen", boundary),
                (launcher.subprocess, "STARTUPINFO", lambda: SimpleNamespace(dwFlags=0)),
                (launcher.subprocess, "STARTF_USESHOWWINDOW", 1),
                (launcher.subprocess, "CREATE_NO_WINDOW", 0),
            ]:
                stack.enter_context(patch.object(obj, name, value, create=True))
            stack.enter_context(patch("prune_runs.automatic"))
            stack.enter_context(patch("prune_latest_runs.automatic"))
            stack.enter_context(patch.object(sys, "argv", ["run.py", "--seconds", "1", *options]))
            env_patch = {
                "SPU_PM_INTERP": "1",
                "SPU_WP": "1",
                "SPU_PM_UNKNOWN_RESUME": "1",
                "FLOW_FSDBG": "1",
            }
            if extra_env:
                env_patch.update(extra_env)
            stack.enter_context(patch.dict(os.environ, env_patch))
            err = io.StringIO()
            with redirect_stdout(io.StringIO()), redirect_stderr(err):
                launcher.main()
        assert len(calls) == 1, f"expected 1 launch, got {len(calls)}"
        paths = list((root / "temp/runs").glob("*/launch.json"))
        assert len(paths) == 1, f"expected 1 launch.json, got {len(paths)}"
        return json.loads(paths[0].read_text(encoding="utf-8")), calls[0][1]["env"]

    def expect_reject(record, options, fragment):
        runs_dir = root / "temp/runs"
        if runs_dir.exists():
            shutil.rmtree(runs_dir)
        write_identity(record)
        calls = []

        def boundary(*args, **kwargs):
            calls.append((args, kwargs))
            raise AssertionError("process should not have launched")

        with ExitStack() as stack:
            for obj, name, value in [
                (launcher, "ROOT", root),
                (launcher, "config", lambda: cfg),
                (launcher.psutil, "process_iter", lambda *a: []),
                (launcher.psutil, "disk_usage", lambda *a: SimpleNamespace(free=32 * 1024**3)),
                (launcher.psutil, "Process", lambda *a: SimpleNamespace(create_time=lambda: 123.5)),
                (launcher.subprocess, "Popen", boundary),
                (launcher.subprocess, "STARTUPINFO", lambda: SimpleNamespace(dwFlags=0)),
                (launcher.subprocess, "STARTF_USESHOWWINDOW", 1),
                (launcher.subprocess, "CREATE_NO_WINDOW", 0),
            ]:
                stack.enter_context(patch.object(obj, name, value, create=True))
            stack.enter_context(patch("prune_runs.automatic"))
            stack.enter_context(patch("prune_latest_runs.automatic"))
            stack.enter_context(patch.object(sys, "argv", ["run.py", "--seconds", "1", *options]))
            err = io.StringIO()
            try:
                with redirect_stdout(io.StringIO()), redirect_stderr(err):
                    launcher.main()
            except SystemExit as exc:
                text = f"{exc} {err.getvalue()}"
                if fragment:
                    assert fragment in text, f"expected {fragment!r} in {text!r}"
                else:
                    assert exc.code not in (0, None), f"expected nonzero exit, got {exc.code!r}"
            else:
                raise AssertionError(f"expected rejection for {options!r}")
        assert not calls, "rejected launch spawned a process"

    # Default mode 0 overrides inherited environment value.
    launch, env = run_once(dict(base_record), [], extra_env={VARIABLE: "shadow"})
    assert env[VARIABLE] == "0", f"default env {env.get(VARIABLE)!r}"
    assert launch["environment"][VARIABLE] == "0", f"default launch record {launch['environment']!r}"

    # Admitted modes 1 and shadow on matching build_identity.json.
    admitted_record = dict(base_record, bind_varying=True)
    for mode in ("1", "shadow"):
        launch, env = run_once(admitted_record, ["--native-bind-varying", mode])
        assert env[VARIABLE] == mode, f"mode {mode} env {env.get(VARIABLE)!r}"
        assert launch["environment"][VARIABLE] == mode, f"mode {mode} record {launch['environment']!r}"

    # Missing build_identity flag or mismatched executable SHA-256 must reject.
    expect_reject(dict(base_record), ["--native-bind-varying", "1"], "Native bind varying requires")
    expect_reject(dict(base_record), ["--native-bind-varying", "shadow"], "Native bind varying requires")
    bad_hash_record = dict(admitted_record, sha256="0" * 64)
    expect_reject(bad_hash_record, ["--native-bind-varying", "1"], "executable does not match")

    # Invalid mode value rejected by argparse.
    expect_reject(admitted_record, ["--native-bind-varying", "2"], "")
    return 7


# 2. Binding behavior and build/workflow wiring checks.
def check_binding_behavior(work):
    """Test BIND_VARYING contract identity, transform behavior, and CLI option."""
    contract = binding.BIND_VARYING
    assert contract.elf_sha256 == binding.PRODUCTION.elf_sha256, "contract ELF hash"
    assert contract.symbol == SYMBOL, f"contract symbol {contract.symbol}"
    assert contract.original == ORIGINAL, f"contract original {contract.original}"
    assert contract.native == NATIVE, f"contract native {contract.native}"
    assert contract.context == "ppu_context", f"contract context {contract.context}"
    assert contract.directory == "ppu", f"contract directory {contract.directory}"
    assert re.fullmatch(r"[0-9a-f]{64}", contract.body_sha256), "contract body sha256"

    authored_body = f"void {SYMBOL}(ppu_context* ctx) {{ ctx->gpr[0] = ctx->lr; }}".encode()
    authored_tu = b"typedef struct ppu_context ppu_context;\n" + authored_body + b"\n"
    authored_contract = replace(contract, body_sha256=hashlib.sha256(authored_body).hexdigest())
    transformed = binding.transform(authored_tu, authored_contract)
    assert f"void {ORIGINAL}(ppu_context* ctx)".encode() in transformed, "transform did not rename original"
    assert f"void {NATIVE}(ppu_context*);".encode() in transformed, "transform did not declare native entry"
    assert f"void {SYMBOL}(ppu_context* ctx) {{ {NATIVE}(ctx); }}".encode() in transformed, "transform missing wrapper"

    try:
        binding.transform(authored_tu.replace(b"ctx->lr", b"0"), authored_contract)
    except ValueError as exc:
        assert "identity changed" in str(exc), f"unexpected error: {exc}"
    else:
        raise AssertionError("transform accepted tampered function body")

    captured = []

    def fake_prepare(_generated, _output, _elf, _manifest, **kwargs):
        contracts = kwargs.get("contracts")
        captured.append(contracts)
        return {"bindings": [{"symbol": c.symbol} for c in (contracts or ())]}

    dummy = work / "binding_cli"
    dummy.mkdir(parents=True)
    for include_flag in (False, True):
        argv = [
            "native_game_binding.py",
            "--generated", str(dummy / "gen"),
            "--output", str(dummy / "out"),
            "--elf", str(dummy / "elf"),
            "--manifest", str(dummy / "manifest.json"),
        ]
        if include_flag:
            argv.append("--native-bind-varying")
        with (
            patch.object(binding, "prepare", fake_prepare),
            patch.object(sys, "argv", argv),
            redirect_stdout(io.StringIO()),
        ):
            binding.main()
        selected = captured[-1]
        assert (contract in selected) == include_flag, f"CLI flag={include_flag} selected={selected!r}"
    return 5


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
BUILD_RECORD = "or bind_varying or args.depth_observer or bind_auto or args.capture_jobs or memory_copy or frame_time:"
WORKFLOW_STEP = "        run: python scripts/check_native_bind_varying.py"


def audit_build_wiring(cmake, build, workflow):
    assert cmake.count(CMAKE_OPTION) == 1, "cmake: option"
    assert cmake.count(CMAKE_SKIP) == 2, f"cmake: skip occurs {cmake.count(CMAKE_SKIP)} times"
    assert cmake.count(CMAKE_BINDING_OPTION) == 1, "cmake: binding option"
    assert cmake.count(CMAKE_SOURCE) == 1, "cmake: source"
    assert build.count(BUILD_OPTION) == 1, "build: option"
    assert build.count(BUILD_REQUEST) == 1, "build: request"
    assert build.count(BUILD_DEFINE) == 1, "build: define"
    assert build.count(BUILD_FLAG) == 1, "build: identity flag"
    assert build.count(BUILD_RECORD) == 1, "build: record"
    assert workflow.count(WORKFLOW_STEP) == 2, "workflow must run the check in both jobs"
    assert "--lifted" not in workflow, "workflow must not pass private --lifted input in CI"


WIRING_MUTANTS = (
    ("cmake option default on", "cmake", CMAKE_OPTION, CMAKE_OPTION.replace(" OFF)", " ON)")),
    ("cmake early return skips the option", "cmake", CMAKE_SKIP, "", 2),
    ("cmake without binding option", "cmake", CMAKE_BINDING_OPTION, ""),
    ("cmake without source", "cmake", CMAKE_SOURCE, ""),
    ("build without option", "build", BUILD_OPTION, "b.add_argument('--bind-varying',action='store_true'"),
    ("build binds any ELF", "build", BUILD_REQUEST, "bind_varying = args.native_bind_varying"),
    ("build without define", "build", BUILD_DEFINE, ""),
    ("build without identity flag", "build", BUILD_FLAG, ""),
    ("build without record", "build", BUILD_RECORD,
     "or args.depth_observer or bind_auto or args.capture_jobs or memory_copy or frame_time:"),
    ("workflow without the check", "workflow", WORKFLOW_STEP + "\n", "", 2),
    ("workflow passes private lifted tree", "workflow", WORKFLOW_STEP, WORKFLOW_STEP + " --lifted build/generated/ppu", 2),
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
    """Each mutant must fail the audit. Returns rejected mutant names."""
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
# Each mutant changes one rule of the adapter while remaining warning-free
# under /W4 /WX and -Wall -Wextra -Werror. At least one mode must fail.
ADAPTER_MUTANTS = {
    "field offset without 0x20": [
        ("+ usage_index + 0x20u);", "+ usage_index + 0x00u);")],
    "frequency flag on a slot without the low five bits": [
        ("(flag << (bits & 0x1Fu));", "(flag << (bits & 0x1Eu));")],
    "binding vector not read again": [
        ("                            begin = mem.read32(varying + 4);\n"
         "                            const std::uint32_t bits",
         "                            const std::uint32_t bits")],
    "slot bits read before the lifted call": [
        ("                        bool called = false;\n"
         "                        const std::uint32_t flag = attribute(",
         "                        const std::uint32_t bits = mem.read32(begin + element * 12u + 4);\n"
         "                        bool called = false;\n"
         "                        const std::uint32_t flag = attribute("),
        ("                            begin = mem.read32(varying + 4);\n"
         "                            const std::uint32_t bits = mem.read32(begin + element * 12u + 4);\n"
         "                            mask |= (bits & 0x20u) ? 0u : (flag << (bits & 0x1Fu));",
         "                            begin = mem.read32(varying + 4);\n"
         "                            mask |= (bits & 0x20u) ? 0u : (flag << (bits & 0x1Fu));")],
    "record copy swapped": [
        ("            mem.write32(record + 0x14, word4);\n"
         "            mem.write32(record + 0x10, word0);",
         "            mem.write32(record + 0x14, word0);\n"
         "            mem.write32(record + 0x10, word4);")],
    "record copy to other offsets": [
        ("            mem.write32(record + 0x14, word4);\n"
         "            mem.write32(record + 0x10, word0);",
         "            mem.write32(record + 0x18, word4);\n"
         "            mem.write32(record + 0x14, word0);")],
    "final command with the context of the attribute": [
        ("        const std::uint32_t commands = mem.read32(toc + 0x6268);\n"
         "        ctx->gpr[4] = mask;",
         "        const std::uint32_t commands = mem.read32(toc + 0x6228);\n"
         "        ctx->gpr[4] = mask;")],
    "call skips the TOC of the stub": [
        ("        ctx->gpr[3] = commands;\n"
         "        ctx->gpr[2] = toc + import_toc_delta;",
         "        ctx->gpr[3] = commands;\n"
         "        ctx->gpr[2] = toc;")],
    "entry leaves LR of the body": [
        ("    ctx->gpr[0] = lr;\n"
         "    ctx->lr = lr;",
         "    ctx->gpr[0] = lr;")],
    "spin detector alone keeps the native entry": [
        ("    if (ppu_fm_slow || ppu_fm_spin_det) {\n        current.account(Reason::diag, false, false);",
         "    if (ppu_fm_slow) {\n        current.account(Reason::diag, false, false);")],
    "native call counted as a fallback": [
        ("    current.account(Reason::none, false, false, overflow);\n}",
         "    current.account(Reason::diag, false, false, overflow);\n}")],
    "mode 0 does not call the lifted function": [
        ("        current.account(Reason::off, false, false);\n"
         "        game_original_bind_varying(ctx);\n"
         "        return;\n"
         "    }\n"
         "    if (current.mode == Mode::shadow) {",
         "        current.account(Reason::off, false, false);\n"
         "        return;\n"
         "    }\n"
         "    if (current.mode == Mode::shadow) {")],
    "shadow result is the native result": [
        ("    /* The lifted result is the result of the call. */\n"
         "    *ctx = lifted;\n"
         "    return {stopped ? Reason::stop : Reason::none, differs};",
         "    /* The lifted result is the result of the call. */\n"
         "    return {stopped ? Reason::stop : Reason::none, differs};")],
    "shadow compares a body that stopped": [
        ("    if (!stopped) {\n"
         "        const bool reg_ok = same_contract(*ctx, lifted);",
         "    if (stopped || !stopped) {\n"
         "        const bool reg_ok = same_contract(*ctx, lifted);")],
    "second stream not processed": [
        ("        for (std::uint32_t stream = 0; stream != 2; ++stream) {\n"
         "            const std::uint32_t record = render + stream * 8u + record_offset;",
         "        for (std::uint32_t stream = 0; stream != 2; stream += 2) {\n"
         "            const std::uint32_t record = render + stream * 8u + record_offset;")],
    "element stride of 8 bytes": [
        ("const std::uint32_t entry = begin + element * 12u;",
         "const std::uint32_t entry = begin + element * 8u;")],
    "count of elements rounded up": [
        ("        return static_cast<std::uint32_t>(static_cast<std::int64_t>(bytes >> 2) * 0xAAAAAAAB);",
         "        return static_cast<std::uint32_t>(static_cast<std::int64_t>(bytes >> 2) * 0xAAAAAAAB)\n"
         "            + ((bytes < 0 ? static_cast<std::uint32_t>(bytes) : static_cast<std::uint32_t>(bytes)) & 3u ? 1u : 0u);")],
    "stream state at another offset": [
        ("mem.read32(object + 0x54);", "mem.read32(object + 0x50);")],
    "buffer pointer of the renderer at another offset": [
        ("        const std::uint32_t at = base + stream * 8u + 0x2B4u;",
         "        const std::uint32_t at = base + stream * 8u + 0x2A4u;")],
    "attribute record stride of 32 bytes": [
        ("        const std::uint32_t record = records + field * 24u;",
         "        const std::uint32_t record = records + field * 32u;")],
    "attribute data without the base offset": [
        ("        const std::uint32_t data = buffer + (mem.read32(buffer + 0x4C) << 2) + 0x58u;",
         "        const std::uint32_t data = buffer + (mem.read32(buffer + 0x4C) << 2);")],
    "data offset ignores the stride": [
        ("        const std::uint32_t offset_data = mem.read32(at + 4) * stride;",
         "        const std::uint32_t offset_data = mem.read32(at + 4);")],
    "field 0xFF binds the attribute": [
        ("        if (field == 0xFF) {\n            called = false;",
         "        if (field == 0xFE) {\n            called = false;")],
    "mismatch not counted": [
        ("current.account(outcome.reason, outcome.reason == Reason::none, outcome.mismatch);",
         "current.account(outcome.reason, outcome.reason == Reason::none, false);")],
    "shadow fit test ignores the limit": [
        ("        if (!buf || static_cast<std::uint64_t>(buf->cursor) + bytes > buf->limit\n"
         "            || buf->cursor < buf->pointer\n"
         "            || static_cast<std::uint64_t>(buf->cursor - buf->pointer) + bytes > buf->bytes) {\n"
         "            stopped = true;\n"
         "            return;\n"
         "        }",
         "        if (!buf || static_cast<std::uint64_t>(buf->cursor) + bytes > buf->limit\n"
         "            || buf->cursor < buf->pointer\n"
         "            || static_cast<std::uint64_t>(buf->cursor - buf->pointer) + bytes > buf->bytes) {\n"
         "            return;\n"
         "        }")],
    "descriptor and slot words swapped": [
        ("                        const std::uint32_t descriptor = mem.read32(entry + 8);\n"
         "                        const std::uint32_t slot = mem.read32(entry + 4);",
         "                        const std::uint32_t descriptor = mem.read32(entry + 4);\n"
         "                        const std::uint32_t slot = mem.read32(entry + 8);")],
    "usage and index words swapped": [
        ("                        const std::uint32_t usage_index = mem.read32(descriptor + 0x3C);\n"
         "                        const std::uint32_t usage = mem.read32(descriptor + 0x38);",
         "                        const std::uint32_t usage_index = mem.read32(descriptor + 0x38);\n"
         "                        const std::uint32_t usage = mem.read32(descriptor + 0x3C);")],
    "stream records at another offset": [
        ("constexpr std::uint32_t record_offset = 0x2A4;", "constexpr std::uint32_t record_offset = 0x2A0;")],
    "invalid opcode changed": [
        ("constexpr std::uint32_t invalid_opcode = 0x00041714u;", "constexpr std::uint32_t invalid_opcode = 0x00041710u;")],
    "argument 8 from another word": [
        ("        const std::uint32_t argument8 = mem.read32(record + 0x10);",
         "        const std::uint32_t argument8 = mem.read32(record + 0x14);")],
    "frequency flag from another word": [
        ("        const std::uint32_t flag = mem.read32(record + 0xC);",
         "        const std::uint32_t flag = mem.read32(record + 8);")],
    "final mask not passed in r4": [
        ("        ctx->gpr[4] = mask;\n"
         "        mem.call_emitter(ctx, toc, commands, 1u, 0x007B9AF0, func_00C8CA20, stopped);",
         "        ctx->gpr[4] = mask + 1u;\n"
         "        mem.call_emitter(ctx, toc, commands, 1u, 0x007B9AF0, func_00C8CA20, stopped);")],
    "renderer without the offset of 0x10": [
        ("mem.read32(ctx->gpr[3] + 0x20) + 0x10u;", "mem.read32(ctx->gpr[3] + 0x20) + 0x18u;")],
    "varying object at another offset": [
        ("        const std::uint32_t varying = self + 0xDCu;", "        const std::uint32_t varying = self + 0xD8u;")],
    "xer carry not set": [
        ("        const std::uint32_t carry = (bytes < 0 && (static_cast<std::uint32_t>(bytes) & 3u)) ? 1u : 0u;\n"
         "        ctx->xer = (ctx->xer & ~(1u << 29)) | (carry << 29);\n",
         "")],
    "stub return address changed": [
        ("        mem.call_emitter(ctx, toc, commands, 2u, 0x007B7930, func_00C7DFE0, stopped);",
         "        mem.call_emitter(ctx, toc, commands, 2u, 0x007B7934, func_00C7DFE0, stopped);")],
    # F1-F5 regression mutants.
    "f1 ignore limit replacement": [
        ("    const std::uint32_t limit = ppu_fm_read32(buffer.context + 4u);\n"
         "    const std::uint32_t pointer = ppu_fm_read32(buffer.context + 8u);\n"
         "    if (limit != buffer.limit) return false;",
         "    const std::uint32_t pointer = ppu_fm_read32(buffer.context + 8u);")],
    "f2 shadow writes live memory": [
        ("    copy_after(saved.main);\n",
         "    copy_after(saved.main);\n"
         "    ppu_fm_write32(saved.main.context + 8u, saved.main.lifted_pointer);\n")],
    "f2 shadow ignores diagnostic route": [
        ("    if (ppu_fm_slow || ppu_fm_spin_det) {\n"
         "        game_original_bind_varying(ctx);\n"
         "        return {Reason::diag, false};\n"
         "    }\n",
         "")],
    "f2 shadow ignores coherent stack page": [
        ("    const std::uint32_t first = range.base >> PPU_FM_PAGE_SHIFT;\n"
         "    const std::uint32_t last = (range.base + range.bytes - 1u) >> PPU_FM_PAGE_SHIFT;\n"
         "    for (std::uint32_t page = first; page <= last; ++page)\n"
         "        if (page_kind(page) != 0) return false;\n",
         "")],
    "f3 shadow ignores overlapping buffers": [
        ("        for (std::size_t i = 0; reject == Reason::none && i != region_count; ++i)\n"
         "            for (std::size_t j = i + 1; reject == Reason::none && j != region_count; ++j)\n"
         "                if (overlaps(regions[i], regions[j])) reject = Reason::overlap;\n",
         "")],
    "f3 shadow ignores alias page": [
        ("        for (std::size_t i = 0; reject == Reason::none && i != region_count; ++i)\n"
         "            if (range_has_alias(regions[i])) reject = Reason::alias;\n",
         "")],
    "f4 native omits r0 epilogue": [
        ("    ctx->gpr[0] = lr;\n"
         "    ctx->lr = lr;",
         "    ctx->lr = lr;")],
    "f4 shadow masks lr mismatch": [
        ("    finish_native(ctx, entry.lr);",
         "    finish_native(ctx, entry.lr);\n    ctx->lr = lifted.lr;")],
    "f4 shadow omits r0": [
        ("left.gpr[0] != right.gpr[0] || ", "")],
    "f4 shadow omits lr": [
        ("left.lr != right.lr || ", "")],
    "f4 shadow omits ctr": [
        (" || left.ctr != right.ctr", "")],
    "f4 shadow omits fpr": [
        ("    if (std::memcmp(left.fpr, right.fpr, sizeof left.fpr) != 0) return false;\n", "")],
    "f4 shadow omits vr": [
        ("    if (std::memcmp(left.vr, right.vr, sizeof left.vr) != 0) return false;\n", "")],
    "f4 shadow omits fpscr": [
        (" || left.fpscr != right.fpscr", "")],
    "f4 shadow omits vscr": [
        (" || left.vscr != right.vscr", "")],
    "f4 shadow omits reservation": [
        (" || left.reserve_valid != right.reserve_valid", "")],
    "f5 invalidate opcode before pointer advance": [
        ("        mem.write32(pointer + 4u, 0);\n"
         "        mem.write32(commands + 8u, next);\n"
         "        mem.write32(pointer, invalid_opcode);",
         "        mem.write32(pointer + 4u, 0);\n"
         "        mem.write32(pointer, invalid_opcode);\n"
         "        mem.write32(commands + 8u, next);")],
    "f5 invalidate opcode before payload": [
        ("        mem.write32(pointer + 4u, 0);\n"
         "        mem.write32(commands + 8u, next);\n"
         "        mem.write32(pointer, invalid_opcode);",
         "        mem.write32(pointer, invalid_opcode);\n"
         "        mem.write32(commands + 8u, next);\n"
         "        mem.write32(pointer + 4u, 0);")],
    "f5 invalidate batched before pointer advance": [
        ("        for (const std::uint64_t back : {0x007B793Cu, 0x007B7948u, 0x007B7954u}) {\n"
         "            invalidate_one(commands, back);\n"
         "            if (stopped) return 0;\n"
         "        }",
         "        const std::uint32_t pointer = mem.read32(commands + 8u);\n"
         "        const std::uint32_t limit = mem.read32(commands + 4u);\n"
         "        if (static_cast<std::uint64_t>(pointer) + 24u <= limit) {\n"
         "            mem.write32(pointer + 4u, 0);\n"
         "            mem.write32(pointer + 0u, invalid_opcode);\n"
         "            mem.write32(pointer + 12u, 0);\n"
         "            mem.write32(pointer + 8u, invalid_opcode);\n"
         "            mem.write32(pointer + 20u, 0);\n"
         "            mem.write32(pointer + 16u, invalid_opcode);\n"
         "            mem.write32(commands + 8u, pointer + 24u);\n"
         "        } else {\n"
         "            for (const std::uint64_t back : {0x007B793Cu, 0x007B7948u, 0x007B7954u}) {\n"
         "                invalidate_one(commands, back);\n"
         "                if (stopped) return 0;\n"
         "            }\n"
         "        }")],
    # Window-clamp, overflow, and fallback-reason counter mutants.
    "shadow cap rejects suffix above shadow_cap": [
        ("    const std::uint32_t room = buffer.limit - buffer.pointer;\n"
         "    buffer.bytes = room <= shadow_cap ? room : shadow_cap;\n"
         "    return true;",
         "    const std::uint32_t room = buffer.limit - buffer.pointer;\n"
         "    if (room > shadow_cap) {\n"
         "        buffer.bytes = 0u;\n"
         "        return false;\n"
         "    }\n"
         "    buffer.bytes = room;\n"
         "    return true;")],
    "valid_range accepts empty suffix": [
        ("    return range.bytes != 0\n"
         "        && static_cast<std::uint64_t>(range.base) + range.bytes <= 0x100000000ull;",
         "    return static_cast<std::uint64_t>(range.base) + range.bytes <= 0x100000000ull;")],
    "shadow accepts a pointer above the limit": [
        ("    if (buffer.pointer > buffer.limit) return false;\n", "")],
    "shadow ignores post-call shadow_overflow": [
        ("    if (saved.main.lifted_pointer - saved.main.pointer > saved.main.bytes\n"
         "        || (separate_last && saved.last.lifted_pointer - saved.last.pointer > saved.last.bytes)) {\n"
         "        return {Reason::shadow_overflow, false};\n"
         "    }\n",
         "")],
    "mode 1 omits overflow count": [
        ("    current.account(Reason::none, false, false, overflow);",
         "    current.account(Reason::none, false, false, false);")],
    "mode 1 counts overflow as fallback": [
        ("    current.account(Reason::none, false, false, overflow);",
         "    current.account(overflow ? Reason::shadow_overflow : Reason::none, false, false, overflow);")],
    "mode 1 overflow threshold zero": [
        ("return after_limit == before_limit && after >= before && after - before > shadow_cap;",
         "return after_limit == before_limit && after >= before && after - before > 0u;")],
    "mode 1 overflow ignores limit replacement": [
        ("return after_limit == before_limit && after >= before && after - before > shadow_cap;",
         "return after >= before && after - before > shadow_cap;")],
    "mode 1 overflow ignores a pointer moved back": [
        ("return after_limit == before_limit && after >= before && after - before > shadow_cap;",
         "return after_limit == before_limit && after - before > shadow_cap;")],
    "mode 0 reason miscounted as diag": [
        ("    if (current.mode == Mode::off) {\n"
         "        current.account(Reason::off, false, false);",
         "    if (current.mode == Mode::off) {\n"
         "        current.account(Reason::diag, false, false);")],
    "shadow diag reason miscounted as off": [
        ("        return {Reason::diag, false};",
         "        return {Reason::off, false};")],
    "meta reason miscounted as post": [
        ("            if (!valid_range(regions[i])) reject = Reason::meta;",
         "            if (!valid_range(regions[i])) reject = Reason::post;")],
    "stack reason miscounted as meta": [
        ("                reject = Reason::stack;\n            }",
         "                reject = Reason::meta;\n            }")],
    "alias reason miscounted as overlap": [
        ("            if (range_has_alias(regions[i])) reject = Reason::alias;",
         "            if (range_has_alias(regions[i])) reject = Reason::overlap;")],
    "overlap reason miscounted as alias": [
        ("                if (overlaps(regions[i], regions[j])) reject = Reason::overlap;",
         "                if (overlaps(regions[i], regions[j])) reject = Reason::alias;")],
    "post reason miscounted as stop": [
        ("        return {Reason::post, false};",
         "        return {Reason::stop, false};")],
    "shadow_overflow reason miscounted as post": [
        ("        return {Reason::shadow_overflow, false};",
         "        return {Reason::post, false};")],
    "stop reason miscounted as shadow_overflow": [
        ("    return {stopped ? Reason::stop : Reason::none, differs};",
         "    return {stopped ? Reason::shadow_overflow : Reason::none, differs};")],
}

# A case line of the reference, the native and the shadow modes. The field
# compared= is printed in the shadow mode only.
RUN_LINE = re.compile(r"^(ok|FAIL) (.*) route=(lifted|native)(?: compared=([01]))?$")
SUMMARY = re.compile(r"^(PASS|FAIL) (reference|native|shadow|cap|mismatch) cases=(\d+) (native|compared)=(\d+) failed=(\d+)$")
COUNTER = re.compile(
    r"^\[native-bind-varying\] completed=(\d+) compared=(\d+) mismatches=(\d+) fallbacks=(\d+) overflow=(\d+)"
    r" roff=(\d+) rdiag=(\d+) rmeta=(\d+) rstack=(\d+) ralias=(\d+) roverlap=(\d+) rpost=(\d+)"
    r" rshadow_overflow=(\d+) rstop=(\d+)$"
)
TIME = re.compile(r"^time (lifted|native) calls=(\d+) median_us=([0-9.]+) low_us=([0-9.]+) high_us=([0-9.]+)$")
RATIO = re.compile(r"^time lifted/native ratio=([0-9.]+) elements=(\d+)$")
CASES = 45
SHADOW_FALLBACKS = 21
SHADOW_FALLBACKS_LEGACY = 23
MISMATCH_CASES = 9
WARM, TIMED = 3, 20
COUNTER_NAMES = (
    "completed", "compared", "mismatches", "fallbacks", "overflow", "roff", "rdiag", "rmeta",
    "rstack", "ralias", "roverlap", "rpost", "rshadow_overflow", "rstop",
)
# One case for each counter of the fallback paths. Alone, in the given mode,
# the case must count one call: one fallback of that reason, or one overflow.
REASON_CASES = {
    "overflow": ("native", "command writes beyond shadow cap"),
    "roff": ("reference", "one element"),
    "rdiag": ("shadow", "diagnostic route on"),
    "rmeta": ("shadow", "write pointer above the limit"),
    "rstack": ("shadow", "coherent page on the guest stack"),
    "ralias": ("shadow", "alias page of the command buffer"),
    "roverlap": ("shadow", "overlapping command buffers"),
    "rpost": ("shadow", "reserve metadata replaced during lifted call"),
    "rshadow_overflow": ("shadow", "command writes beyond shadow cap"),
    "rstop": ("shadow", "command buffer full in a lifted call"),
}


def counters(stderr, strict=True, expect_mismatch=0):
    """The counter lines of the adapter:
    (completed, compared, mismatches, fallbacks, overflow,
     roff, rdiag, rmeta, rstack, ralias, roverlap, rpost, rshadow_overflow, rstop)."""
    lines = stderr.splitlines()
    rows = [tuple(map(int, item.groups())) for item in map(COUNTER.match, lines) if item]
    mismatch_lines = sum("mismatch at" in line for line in lines)
    if expect_mismatch == 0:
        if not strict and (mismatch_lines or any(row[1] + row[3] > row[0] or sum(row[5:]) != row[3] for row in rows)):
            raise AssertionError("counter lines show a mismatch")
        assert mismatch_lines == 0, f"mismatch line: {stderr!r}"
    else:
        assert mismatch_lines == expect_mismatch, f"expected {expect_mismatch} mismatch lines, got {mismatch_lines}: {stderr!r}"
    assert rows and stderr.count(f"{TAG} enabled=") == 1, f"stderr {stderr!r}"
    for row in rows:
        assert row[1] + row[3] <= row[0], f"inconsistent counter line: {row}"
        assert sum(row[5:]) == row[3], f"reason sum differs from fallbacks: {row}"
    return rows


def wrong(mode, run, strict=True, legacy=False):
    """Return an empty string when the run is correct. Else return the reason."""
    if run.returncode != 0:
        return f"exit code {run.returncode}: {run.stdout[-300:]} {run.stderr[-300:]}"
    lines = run.stdout.splitlines()
    summary = SUMMARY.fullmatch(lines[-1]) if lines else None
    if mode == "switch":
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
    rows = counters(run.stderr, strict, expect_mismatch=(MISMATCH_CASES if mode == "mismatch" else 0))
    last = rows[-1]
    if mode in ("reference", "native", "shadow"):
        assert summary is not None
        matched_routes = [RUN_LINE.fullmatch(line) for line in lines[:-1]]
        if len(matched_routes) != CASES or any(item is None for item in matched_routes):
            return f"case lines {len(matched_routes)} of {CASES}"
        routes = [item for item in matched_routes if item is not None]
        if int(summary.group(3)) != CASES:
            return f"cases {summary.group(3)}"
        native = sum(item.group(3) == "native" for item in routes)
        compared = sum(item.group(4) == "1" for item in routes)
        if mode != "shadow" and any(item.group(4) for item in routes):
            return "the compared field is printed outside the shadow mode"
        if mode == "reference":
            expected = (CASES, 0, 0, CASES, 0, CASES, 0, 0, 0, 0, 0, 0, 0, 0)
            correct = last == expected and native == 0
        elif mode == "native":
            expected = (CASES, 0, 0, 2, 1, 0, 2, 0, 0, 0, 0, 0, 0, 0)
            correct = last == expected and native == CASES - 2
        else:
            shadow_fallbacks = SHADOW_FALLBACKS_LEGACY if legacy else SHADOW_FALLBACKS
            shadow_compared = CASES - shadow_fallbacks
            ralias = 3 if legacy else 1
            expected = (CASES, shadow_compared, 0, shadow_fallbacks, 0, 0, 2, 2, 2, ralias, 1, 6, 1, 6)
            correct = last == expected and compared == shadow_compared
        if not correct:
            return f"counters {last} routes native={native} compared={compared}"
    elif mode == "cap":
        assert summary is not None
        expected = (2, 1, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0, 1, 0)
        correct = last == expected and int(summary.group(3)) == 2 and int(summary.group(5)) == 1
        if not correct:
            return f"cap counters {last}"
    elif mode == "mismatch":
        assert summary is not None
        expected = (MISMATCH_CASES, MISMATCH_CASES, MISMATCH_CASES, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0)
        correct = (
            last == expected
            and int(summary.group(3)) == MISMATCH_CASES
            and int(summary.group(5)) == MISMATCH_CASES
        )
        if not correct:
            return f"mismatch counters {last}"
    elif mode == "report":
        expected = (5, 0, 0, 1, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0)
        correct = [row[0] for row in rows] == [1, 2, 4, 5] and last == expected
        if not correct:
            return f"report counters {rows}"
    elif mode == "time":
        times = {item.group(1): item for item in map(TIME.match, lines) if item}
        ratio = RATIO.match(lines[2]) if len(lines) > 2 else None
        if (len(lines) != 4 or set(times) != {"lifted", "native"} or not ratio
                or any(int(item.group(2)) != TIMED for item in times.values())
                or lines[3] not in ("PASS time model", "PASS time lifted")):
            return f"time lines {lines!r}"
        expected = (WARM + TIMED, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0)
        if last != expected:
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


def failing_cases(exe, modes, legacy=False):
    """Return "mode: reason" for each mode that fails."""
    failed = []
    for mode in modes:
        reason = wrong(mode, run_fixture(exe, mode, {}), legacy=legacy)
        if reason:
            failed.append(f"{mode}: {reason}")
    return failed


def failing_reason_cases(exe):
    """Each counter of the fallback paths has one case. Alone, the case must
    pass and count one call of that counter and no other fallback."""
    failed = []
    for name, (mode, case) in REASON_CASES.items():
        run = run_fixture(exe, mode, {"FIXTURE_CASE": case})
        lines = run.stdout.splitlines()
        summary = SUMMARY.fullmatch(lines[-1]) if lines else None
        expected_line = f"ok {case} route={'native' if mode == 'native' else 'lifted'}"
        if mode == "shadow":
            expected_line += " compared=0"
        if (run.returncode != 0 or len(lines) != 2 or lines[0] != expected_line
                or not summary or summary.group(1) != "PASS" or summary.group(2) != mode
                or int(summary.group(3)) != 1 or int(summary.group(6)) != 0):
            failed.append(f"{name}: {mode} {case}: {run.stdout[-300:]} {run.stderr[-300:]}")
            continue
        last = counters(run.stderr)[-1]
        expected = [0] * len(COUNTER_NAMES)
        expected[0] = 1
        expected[COUNTER_NAMES.index(name)] = 1
        if name != "overflow":
            expected[COUNTER_NAMES.index("fallbacks")] = 1
        if last != tuple(expected):
            failed.append(f"{name}: {mode} {case}: counters {last}")
    return failed


SWITCH_RUNS = {
    "value 2": ("switch", {}),
    "value 2 outside the native mode": ("native", {"MS_NATIVE_BIND_VARYING": "2"}),
}


def failing_controls(exe, legacy=False):
    """Each negative control must give the result that its rule tells."""
    failed = []
    for name, (mode, values) in SWITCH_RUNS.items():
        run = run_fixture(exe, mode, values)
        if mode == "switch":
            if not (run.returncode == 0 and f"message={MESSAGE}" in run.stdout):
                failed.append(f"{name}: the adapter accepted the value")
        elif wrong(mode, run, legacy=legacy) != "":
            failed.append(f"{name}: {wrong(mode, run, legacy=legacy)}")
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


def compile_command(compiler, msvc, work, exe, include, sources, defines=(), warnings=True, optimize=True):
    if msvc:
        opt = "/O2" if optimize else "/Od"
        command = [compiler, "/nologo", "/std:c++17", opt, "/EHsc", "/D_CRT_SECURE_NO_WARNINGS"]
        command += ["/W4", "/WX"] if warnings else []
        command += [f"/Fo{work}{os.sep}", f"/Fe:{exe}"]
    else:
        opt = "-O2" if optimize else "-O0"
        command = [compiler, "-std=c++17", opt]
        command += ["-Wall", "-Wextra", "-Werror"] if warnings else []
        command += ["-o", str(exe)]
    for define in defines:
        command += [f"/D{define}"] if msvc else [f"-D{define}"]
    for directory in include:
        command += [f"/I{directory}"] if msvc else ["-I", str(directory)]
    return [*command, *map(str, sources)]


def compile_object(compiler, msvc, environment, obj, include, source, defines=(), warnings=True, optimize=True):
    if msvc:
        opt = "/O2" if optimize else "/Od"
        command = [compiler, "/nologo", "/std:c++17", opt, "/EHsc", "/D_CRT_SECURE_NO_WARNINGS", "/c"]
        command += ["/W4", "/WX"] if warnings else []
        command += [f"/Fo{obj}"]
    else:
        opt = "-O2" if optimize else "-O0"
        command = [compiler, "-std=c++17", opt, "-c"]
        command += ["-Wall", "-Wextra", "-Werror"] if warnings else []
        command += ["-o", str(obj)]
    for define in defines:
        command += [f"/D{define}"] if msvc else [f"-D{define}"]
    for directory in include:
        command += [f"/I{directory}"] if msvc else ["-I", str(directory)]
    command.append(str(source))
    built = subprocess.run(command, env=environment, capture_output=True, text=True)
    assert built.returncode == 0, f"compile failed: {built.stdout + built.stderr}"
    return obj


def build(compiler, msvc, environment, work, exe, include, sources, defines=(), warnings=True, optimize=True):
    command = compile_command(compiler, msvc, work, exe, include, sources, defines, warnings, optimize)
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
    the unit of the entry."""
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
    first_def = DEFINITION.search(head)
    assert first_def is not None, "no lifted definition in entry unit"
    return head[:first_def.start()] + b"".join(b"\n" + piece for piece in pieces)


def lifted_slice(tree, work):
    """Write the lifted functions of the closure into one unit of the build."""
    path = work / "lifted_slice.cpp"
    path.write_bytes(extract(tree))
    return path


def timing(run):
    """The two time rows and the ratio of the time mode."""
    times = {match.group(1): float(match.group(3)) for match in map(TIME.match, run.stdout.splitlines()) if match}
    ratio = [float(match.group(1)) for match in map(RATIO.match, run.stdout.splitlines()) if match]
    assert set(times) == {"lifted", "native"} and len(ratio) == 1, f"time lines {run.stdout!r}"
    return times["lifted"], times["native"], ratio[0]


# 5. main.
def main():
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--lifted", type=Path, help="the ppu directory of a generated tree: run the real lifted code")
    parser.add_argument("--time", action="store_true", help="also run the time mode")
    options = parser.parse_args()
    work = ROOT / "build/self-tests/native-bind-varying/check"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)

    # Parts 1 and 2: executable launcher + binding behavior, plus build/workflow wiring.
    launcher_checks = check_launcher_behavior(work)
    binding_checks = check_binding_behavior(work)
    texts = {
        "cmake": CMAKE.read_text(encoding="utf-8"),
        "build": BUILD.read_text(encoding="utf-8"),
        "workflow": WORKFLOW.read_text(encoding="utf-8"),
    }
    audit_build_wiring(texts["cmake"], texts["build"], texts["workflow"])
    rejected = rejects(
        texts,
        lambda item: audit_build_wiring(item["cmake"], item["build"], item["workflow"]),
        WIRING_MUTANTS,
    )
    print(f"PASS wiring launcher_checks={launcher_checks} binding_checks={binding_checks} mutants={len(rejected)}")

    # Part 3: the adapter with the model of the lifted code (warnings as errors).
    environment, compiler, msvc = toolchain()
    modes = MODES + (("time",) if options.time else ())
    hook = HOOK.read_text(encoding="utf-8")
    for label, defines in BUILDS:
        directory = work / label
        directory.mkdir()
        exe = directory / ("fixture.exe" if msvc else "fixture")
        include = [FIXTURES, VENDOR]
        options_set = ["MOTORSTORM_BIND_VARYING_FIXTURE", *defines]
        fixture_obj = compile_object(
            compiler, msvc, environment,
            directory / ("fixture.obj" if msvc else "fixture.o"),
            include, FIXTURE, options_set, warnings=True,
        )
        legacy = label == "legacy"
        build(compiler, msvc, environment, directory, exe, include, [HOOK, fixture_obj], options_set, warnings=True)
        failed = (
            failing_cases(exe, modes, legacy=legacy)
            + failing_controls(exe, legacy=legacy)
            + failing_reason_cases(exe)
        )
        assert not failed, f"{label}: " + "; ".join(failed)
        print(f"PASS {label} modes={len(modes)} reasons={len(REASON_CASES)}")
        survivors = []
        for name, replacements in ADAPTER_MUTANTS.items():
            mutant = directory / "mutant.cpp"
            mutant.write_text(changed(hook, replacements), encoding="utf-8", newline="\n")
            build(
                compiler, msvc, environment, directory, exe, include,
                [mutant, fixture_obj], options_set, warnings=False, optimize=False,
            )
            failed = []
            for mode in ("reference", "native", "shadow", "mismatch"):
                try:
                    reason = wrong(mode, run_fixture(exe, mode, {}), strict=False, legacy=legacy)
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
        # Compile handwritten hook and fixture with warnings as errors; keep
        # generated lifted C++ outside -WX because the lifter emits unused locals.
        obj_ext = ".obj" if msvc else ".o"
        hook_obj = compile_object(
            compiler, msvc, environment, directory / f"hook{obj_ext}",
            include, HOOK, options_set, warnings=True,
        )
        lifted_fixture_obj = compile_object(
            compiler, msvc, environment, directory / f"fixture{obj_ext}",
            include, FIXTURE, options_set, warnings=True,
        )
        slice_obj = compile_object(
            compiler, msvc, environment, directory / f"slice{obj_ext}",
            include, slice_, options_set, warnings=False,
        )
        build(compiler, msvc, environment, directory, exe, include, [hook_obj, slice_obj, lifted_fixture_obj], options_set, warnings=False)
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
