"""Check the native Havok busy-wait semaphore and SPU sync mutex binding.

Parts:
1. Launcher lines (scripts/run.py) and launcher wiring mutants.
2. Registration lines across native_game_binding.py, native_world.cmake,
   project.py, and src/motorstorm/havok_sync.cpp, plus registration mutants.
3. Cross-thread fixture runs (native mode, reference mode, invalid env switch
   rejection) and adapter source mutants (at least 8).
4. Optional --time microbenchmark mode (1000 contended PPU<->SPU handoffs +
   10000 uncontended mutex lock/unlock pairs).
5. Real lifted body SHA-256 verification and syntax-only real-header check when
   generated PPU and SPU trees exist.

Run: python scripts/check_native_havok_sync.py [--time] [--generated <root>]
"""

import argparse
from dataclasses import replace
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
HOOK = ROOT / "src/motorstorm/havok_sync.cpp"
HOOK_HEADER = ROOT / "src/motorstorm/havok_sync.h"
CMAKE = ROOT / "src/motorstorm/native_world.cmake"
BUILD = ROOT / "scripts/project.py"
SCRIPT = ROOT / "scripts/native_game_binding.py"
FIXTURES = ROOT / "scripts/fixtures"
MOTORSTORM_SRC = ROOT / "src/motorstorm"
VENDOR_INC = ROOT / "vendor/ps3recomp/include"
VENDOR_SPU = ROOT / "vendor/ps3recomp/runtime/spu"

VARIABLE = "MS_NATIVE_HAVOK_SYNC"
ERROR_LINE = "NATIVE_HAVOK_SYNC_ERROR MS_NATIVE_HAVOK_SYNC must be 0 or 1"

EXPECTED_CONTRACTS = (
    ("HAVOK_SEM_PPU_ACQUIRE", "func_00B15968",
     "game_original_havok_sem_ppu_acquire", "motorstorm_havok_sem_ppu_acquire",
     "04aba1431d5f77ba9a2807afa749e4bd6a5305f84fdf3f5a191a76f131eb9d2f",
     "ppu_context", "ppu", "", ()),
    ("HAVOK_SEM_PPU_RELEASE", "func_00B159D4",
     "game_original_havok_sem_ppu_release", "motorstorm_havok_sem_ppu_release",
     "1737cf7c7f8852424bc25834af06cc8bec1621020bad70982ed731b23f97931e",
     "ppu_context", "ppu", "", ()),
    ("HAVOK_SEM_SPU_ACQUIRE", "spu_0001_at_00F06000_spu_func_0000AA90",
     "game_original_havok_sem_spu_acquire", "motorstorm_havok_sem_spu_acquire",
     "414cc7b03694fba44daf3a6e7b95ab08e6c498ff0ebf020648b8ea2ddb1cb58e",
     "spu_context", "spu/spu_0001_at_00F06000",
     "game_havok_sem_spu_acquire_code_matches", ((0xF0DB90, 0xAA90, 188),)),
    ("HAVOK_SEM_SPU_RELEASE", "spu_0001_at_00F06000_spu_func_0000AB50",
     "game_original_havok_sem_spu_release", "motorstorm_havok_sem_spu_release",
     "0687bfa722a9e65e67f4404d2b804010a6630b5c8e60728617f7397b394d1604",
     "spu_context", "spu/spu_0001_at_00F06000",
     "game_havok_sem_spu_release_code_matches", ((0xF0DC50, 0xAB50, 156),)),
    ("HAVOK_MUTEX_SPU_LOCK", "spu_0001_at_00F06000_spu_func_0000AE98",
     "game_original_havok_mutex_spu_lock", "motorstorm_havok_mutex_spu_lock",
     "90453605b0d8f4813d1394bd26ba5aa5e5ba815afcfc391ad0df1c3b19e77f40",
     "spu_context", "spu/spu_0001_at_00F06000",
     "game_havok_mutex_spu_lock_code_matches", ((0xF0DF98, 0xAE98, 440),)),
    ("HAVOK_MUTEX_SPU_UNLOCK", "spu_0001_at_00F06000_spu_func_0000B050",
     "game_original_havok_mutex_spu_unlock", "motorstorm_havok_mutex_spu_unlock",
     "f2698c01fc30a315d95b2429041326c2a52e8fbfe2a56c1333401f98c01c8cfe",
     "spu_context", "spu/spu_0001_at_00F06000",
     "game_havok_mutex_spu_unlock_code_matches", ((0xF0E150, 0xB050, 292),)),
)

# 1. Launcher checks and mutants.
ARGUMENT = "    ap.add_argument('--native-havok-sync',choices=('0','1'),default='0',"
GUARD = ("    if args.native_havok_sync != '0':\n"
         "        identity=admitted['build_identity']\n"
         "        if not identity.get('native_havok_sync') or identity.get('sha256') != admitted['exe_sha256']:\n"
         "            raise SystemExit('Native Havok sync requires a matching --native-havok-sync build; no process launched')")
SET = "    env['MS_NATIVE_HAVOK_SYNC']=args.native_havok_sync"
RECORD = "    record['environment']['MS_NATIVE_HAVOK_SYNC'] = env['MS_NATIVE_HAVOK_SYNC']"
LAUNCHER_LINES = (("argument", ARGUMENT), ("build guard", GUARD), ("set", SET), ("record", RECORD))
LAUNCHER_MUTANTS = {
    "no-argument": (ARGUMENT, "    # removed\n"),
    "argument-default-one": ("'--native-havok-sync',choices=('0','1'),default='0',",
                             "'--native-havok-sync',choices=('0','1'),default='1',"),
    "no-build-guard": (GUARD, "    pass"),
    "guard-other-flag": (GUARD, GUARD.replace("identity.get('native_havok_sync')",
                                              "identity.get('memory_copy')")),
    "guard-any-executable": (GUARD, GUARD.replace(
        " or identity.get('sha256') != admitted['exe_sha256']", "")),
    "no-set": (SET, ""),
    "set-inherited": (SET, "    env['MS_NATIVE_HAVOK_SYNC']=os.environ.get('MS_NATIVE_HAVOK_SYNC','0')"),
    "no-record": (RECORD, ""),
    "record-constant": (RECORD, "    record['environment']['MS_NATIVE_HAVOK_SYNC'] = '0'"),
}


def audit_launcher(text):
    places = []
    for name, line in LAUNCHER_LINES:
        assert text.count(line) == 1, f"launcher: {name} occurs {text.count(line)} times"
        places.append(text.index(line))
    assert places == sorted(places), "launcher: wrong order"


# 2. Registration checks and mutants.
CMAKE_OPTION = 'option(PORT_NATIVE_HAVOK_SYNC "Bind the native Havok busy-wait semaphore and SPU sync mutex" OFF)'
CMAKE_GATE = "    if(NOT PORT_NATIVE_HAVOK_SYNC)"
CMAKE_BINDING_OPTION = "        list(APPEND binding_options --native-havok-sync)"
CMAKE_SOURCE = '        set(havok_sync_source "${MOTORSTORM_NATIVE_SOURCE_DIR}/havok_sync.cpp")'
CMAKE_SPU_INCLUDE = '            INCLUDE_DIRECTORIES "${PS3RECOMP_DIR}/runtime/spu")'
CMAKE_WIN_SYNC_LIB = "            target_link_libraries(${target} PRIVATE synchronization)"

BUILD_OPTION = "b.add_argument('--native-havok-sync',action='store_true',"
BUILD_REQUEST = ("havok_sync = args.native_havok_sync and "
                 "hashlib.sha256(c['elf'].read_bytes()).hexdigest() == PRODUCTION.elf_sha256")
BUILD_DEFINE = "f'-DPORT_NATIVE_HAVOK_SYNC={\"ON\" if havok_sync else \"OFF\"}',"
BUILD_FLAG = "identity['native_havok_sync']=havok_sync"
BUILD_RECORD = "or args.depth_observer or havok_sync or args.capture_jobs"

SCRIPT_GROUP = ("HAVOK_SYNC = (HAVOK_SEM_PPU_ACQUIRE, HAVOK_SEM_PPU_RELEASE, HAVOK_SEM_SPU_ACQUIRE,\n"
                "    HAVOK_SEM_SPU_RELEASE, HAVOK_MUTEX_SPU_LOCK, HAVOK_MUTEX_SPU_UNLOCK)")
SCRIPT_KNOWN = "PARTICLE_KERNEL, PVS_JOB, *HAVOK_SYNC, DEPTH_OBSERVER,"
SCRIPT_OPTION = "    parser.add_argument('--native-havok-sync', action='store_true',"
SCRIPT_SELECT = "    if args.native_havok_sync:\n        selected.extend(HAVOK_SYNC)"

HOOK_ENTRIES = (
    "void motorstorm_havok_sem_ppu_acquire(ppu_context* ctx) {",
    "void motorstorm_havok_sem_ppu_release(ppu_context* ctx) {",
    'extern "C" void motorstorm_havok_sem_spu_acquire(spu_context* ctx) {',
    'extern "C" void motorstorm_havok_sem_spu_release(spu_context* ctx) {',
    'extern "C" void motorstorm_havok_mutex_spu_lock(spu_context* ctx) {',
    'extern "C" void motorstorm_havok_mutex_spu_unlock(spu_context* ctx) {',
)


def audit_contracts():
    assert len(binding.HAVOK_SYNC) == 6, "HAVOK_SYNC must hold 6 contracts"
    for attr, symbol, original, native, sha, ctx, directory, matcher, windows in EXPECTED_CONTRACTS:
        c = getattr(binding, attr)
        assert c in binding.HAVOK_SYNC, f"{attr} missing from HAVOK_SYNC"
        assert c.elf_sha256 == binding.PRODUCTION.elf_sha256, f"{attr}: wrong elf_sha256"
        assert c.body_sha256 == sha, f"{attr}: wrong body_sha256"
        assert c.symbol == symbol, f"{attr}: wrong symbol"
        assert c.original == original, f"{attr}: wrong original"
        assert c.native == native, f"{attr}: wrong native"
        assert c.context == ctx, f"{attr}: wrong context"
        assert c.directory == directory, f"{attr}: wrong directory"
        assert c.matcher == matcher, f"{attr}: wrong matcher"
        assert c.windows == windows, f"{attr}: wrong windows"


def audit_registration(cmake_text, build_text, script_text, hook_text):
    assert cmake_text.count(CMAKE_OPTION) == 1, "cmake: missing option"
    assert cmake_text.count(CMAKE_GATE) == 2, "cmake: expected 2 early-return gates"
    assert cmake_text.count(CMAKE_BINDING_OPTION) == 1, "cmake: missing binding option"
    assert cmake_text.count(CMAKE_SOURCE) == 1, "cmake: missing havok_sync.cpp source"
    assert CMAKE_SPU_INCLUDE in cmake_text, "cmake: missing runtime/spu include property"
    assert cmake_text.count(CMAKE_WIN_SYNC_LIB) == 1, "cmake: missing WIN32 synchronization link"

    for name, line in (("option", BUILD_OPTION), ("request", BUILD_REQUEST),
                       ("define", BUILD_DEFINE), ("flag", BUILD_FLAG), ("record", BUILD_RECORD)):
        assert build_text.count(line) == 1, f"project.py: {name} occurs {build_text.count(line)} times"

    for name, line in (("group", SCRIPT_GROUP), ("known", SCRIPT_KNOWN),
                       ("option", SCRIPT_OPTION), ("select", SCRIPT_SELECT)):
        assert script_text.count(line) == 1, f"native_game_binding.py: {name} occurs {script_text.count(line)} times"

    for entry in HOOK_ENTRIES:
        assert hook_text.count(entry) == 1, f"havok_sync.cpp: missing entry {entry}"


REGISTRATION_MUTANTS = (
    ("cmake default on", "cmake",
     (CMAKE_OPTION, CMAKE_OPTION.replace(" OFF)", " ON)"))),
    ("cmake misses binding option", "cmake",
     (CMAKE_BINDING_OPTION, "")),
    ("cmake misses source", "cmake",
     (CMAKE_SOURCE, "")),
    ("cmake misses synchronization link", "cmake",
     (CMAKE_WIN_SYNC_LIB, "")),
    ("build misses option", "build",
     (BUILD_OPTION, "")),
    ("build skips elf hash gate", "build",
     (BUILD_REQUEST, "havok_sync = args.native_havok_sync")),
    ("build misses cmake define", "build",
     (BUILD_DEFINE, "")),
    ("build misses identity flag", "build",
     (BUILD_FLAG, "")),
    ("script misses known group", "script",
     (SCRIPT_KNOWN, SCRIPT_KNOWN.replace("*HAVOK_SYNC, ", ""))),
    ("script misses select", "script",
     (SCRIPT_SELECT, "    if False:\n        selected.extend(HAVOK_SYNC)")),
    ("hook misses spu mutex unlock entry", "hook",
     (HOOK_ENTRIES[-1], 'extern "C" void motorstorm_wrong_unlock(spu_context* ctx) {')),
)


def changed(text, replacements):
    out = text
    for old, new in replacements:
        assert old in out, f"mutant anchor not found: {old!r}"
        out = out.replace(old, new, 1)
    return out


def rejects(texts, audit_fn, mutants):
    rejected = []
    for name, key, pair in mutants:
        modified = dict(texts)
        modified[key] = changed(texts[key], [pair])
        try:
            audit_fn(modified)
        except AssertionError:
            rejected.append(name)
            continue
        raise AssertionError(f"wiring mutant survived: {name}")
    return rejected


# 3. Adapter source mutants (12 mutants covering all required classes + periodic reporting).
ADAPTER_MUTANTS = {
    "dropped-lockline-lock": [
        ("    spu_lockline_lock();\n", ""),
        ("    spu_lockline_unlock();\n", ""),
    ],
    "dropped-coherency-notify": [
        ("    if (ok && spu_coh_is_reserved(ea)) spu_coh_notify_write(ea);\n", ""),
    ],
    "wrong-endianness": [
        ("const std::uint32_t cur = bswap32(raw);",
         "const std::uint32_t cur = raw;"),
    ],
    "dropped-wake-one": [
        ("    if (count == 1) wake_one(ptr);\n", "    if (count == 1) (void)ptr;\n"),
    ],
    "dropped-wake-all": [
        ("    else wake_all(ptr);\n", "    else wake_one(ptr);\n"),
    ],
    "release-zero-increments": [
        ("    if (count <= 0) {\n        current.ppu_rel.fetch_add(1, std::memory_order_relaxed);\n        return;\n    }",
         "    if (count < 0) {\n        current.ppu_rel.fetch_add(1, std::memory_order_relaxed);\n        return;\n    }"),
        ("    if (count <= 0) return;\n", "    if (count < 0) return;\n    if (count == 0) count = 1;\n"),
    ],
    "wrong-align-error-code": [
        ("constexpr std::uint32_t kCellSyncErrorAlign = 0x80410110u;",
         "constexpr std::uint32_t kCellSyncErrorAlign = 0x80410111u;"),
    ],
    "mode-0-runs-native": [
        ("        if (!mode || std::strcmp(mode, \"0\") == 0) {\n            enabled = false;\n",
         "        if (!mode || std::strcmp(mode, \"0\") == 0) {\n            enabled = true;\n"),
    ],
    "dropped-matcher-guard": [
        ("    if (!current.enabled || !ctx || !ctx->ls || !game_havok_sem_spu_acquire_code_matches(ctx)) {",
         "    if (!current.enabled || !ctx || !ctx->ls) {"),
    ],
    "wrong-mutex-r3-broadcast": [
        ("    ctx->gpr[3]._u32[1] = value;\n    ctx->gpr[3]._u32[2] = value;\n    ctx->gpr[3]._u32[3] = value;\n",
         "    ctx->gpr[3]._u32[1] = 0u;\n    ctx->gpr[3]._u32[2] = 0u;\n    ctx->gpr[3]._u32[3] = 0u;\n"),
    ],
    "dropped-periodic-report": [
        ("    const bool time_due = periodic_report_due(current);\n    if (count_due || time_due) {\n",
         "    if (count_due) {\n"),
    ],
    "dropped-periodic-cas-guard": [
        ("    return current.next_report_ns.compare_exchange_strong(\n"
         "        next, updated, std::memory_order_acq_rel, std::memory_order_relaxed);\n",
         "    current.next_report_ns.store(updated, std::memory_order_relaxed);\n"
         "    return true;\n"),
    ],
}

PERIODIC_MUTANTS = {
    "dropped-periodic-report": "periodic:",
    "dropped-periodic-cas-guard": "periodic-contention:",
}
PERIODIC_INTERVAL_NS = 20_000_000

REPORT_LINE_RE = re.compile(
    r"^\[native-havok-sync\] ppu_acq=(\d+) ppu_park=(\d+) ppu_rel=(\d+) "
    r"spu_acq=(\d+) spu_park=(\d+) spu_rel=(\d+) "
    r"spu_lock=(\d+) spu_unlock=(\d+) fallbacks=(\d+)$"
)


def toolchain():
    environment = os.environ.copy()
    environment.pop(VARIABLE, None)
    compiler = (environment.get("MV_CLANG") or environment.get("CXX")
                or shutil.which("clang-cl" if os.name == "nt" else "c++"))
    if not compiler:
        raise SystemExit("Set MV_CLANG or CXX to the native compiler")
    name = Path(compiler).name.lower()
    return environment, compiler, name in {"cl", "cl.exe", "clang-cl", "clang-cl.exe"}


def compile_command(compiler, msvc, work, exe, include, sources, syntax_only, defines=()):
    if msvc:
        command = [compiler, "/nologo", "/std:c++20", "/O2", "/EHsc", "/D_CRT_SECURE_NO_WARNINGS"]
        command += ["/Zs"] if syntax_only else [f"/Fo{work}{os.sep}", f"/Fe:{exe}"]
    else:
        command = [compiler, "-std=c++20", "-O2", "-pthread"]
        command += ["-fsyntax-only"] if syntax_only else ["-o", str(exe)]
    for define in defines:
        command += [f"/D{define}"] if msvc else [f"-D{define}"]
    for directory in include:
        command += [f"/I{directory}"] if msvc else ["-I", str(directory)]
    command.extend(map(str, sources))
    if msvc and not syntax_only:
        command += ["/link", "Synchronization.lib"]
    return command


def run_fixture_suite(exe, environment):
    """Run native, reference, and invalid-env cases. Return list of failure strings."""
    failures = []

    # Case 1: MS_NATIVE_HAVOK_SYNC=1 native suite
    env_on = dict(environment)
    env_on[VARIABLE] = "1"
    try:
        res = subprocess.run([str(exe), "native"], env=env_on, capture_output=True, text=True, timeout=60)
    except subprocess.TimeoutExpired:
        return ["native: timed out (deadlock or lost wake)"]
    if res.returncode != 0 or "FAIL " in res.stdout:
        failures.append(f"native: rc={res.returncode} stdout={res.stdout[-300:]!r} stderr={res.stderr[-200:]!r}")
    else:
        m = re.search(
            r"^SUMMARY ppu_acq=(\d+) ppu_park=(\d+) ppu_rel=(\d+) spu_acq=(\d+) "
            r"spu_park=(\d+) spu_rel=(\d+) spu_lock=(\d+) spu_unlock=(\d+) fallbacks=(\d+) failed=(\d+)$",
            res.stdout, re.M)
        if not m or int(m.group(10)) != 0:
            failures.append(f"native: bad summary {res.stdout!r}")
        else:
            report_lines = [line for line in res.stderr.splitlines() if line.startswith("[native-havok-sync] ")]
            if not report_lines or not all(REPORT_LINE_RE.match(line) for line in report_lines):
                failures.append(f"native: missing or malformed [native-havok-sync] stderr lines: {res.stderr!r}")

    # Case 2: MS_NATIVE_HAVOK_SYNC=0 reference suite
    env_off = dict(environment)
    env_off[VARIABLE] = "0"
    try:
        res0 = subprocess.run([str(exe), "reference"], env=env_off, capture_output=True, text=True, timeout=30)
    except subprocess.TimeoutExpired:
        return ["reference-0: timed out"]
    if res0.returncode != 0 or "SUMMARY failed=0" not in res0.stdout:
        failures.append(f"reference-0: rc={res0.returncode} stdout={res0.stdout!r}")

    # Case 3: MS_NATIVE_HAVOK_SYNC unset -> defaults to reference mode 0
    env_unset = dict(environment)
    env_unset.pop(VARIABLE, None)
    try:
        res_u = subprocess.run([str(exe), "reference"], env=env_unset, capture_output=True, text=True, timeout=30)
    except subprocess.TimeoutExpired:
        return ["reference-unset: timed out"]
    if res_u.returncode != 0 or "SUMMARY failed=0" not in res_u.stdout:
        failures.append(f"reference-unset: rc={res_u.returncode} stdout={res_u.stdout!r}")

    # Case 3b: Disabled mode with zero counts prints nothing at exit
    for label, env_zero in (("zero-disabled-0", env_off), ("zero-disabled-unset", env_unset)):
        try:
            res_z = subprocess.run([str(exe), "zero-disabled"], env=env_zero,
                                   capture_output=True, text=True, timeout=30)
        except subprocess.TimeoutExpired:
            return [f"{label}: timed out"]
        if res_z.returncode != 0 or "SUMMARY failed=0" not in res_z.stdout:
            failures.append(f"{label}: rc={res_z.returncode} stdout={res_z.stdout!r}")
        elif res_z.stderr.strip():
            failures.append(f"{label}: unexpected stderr output {res_z.stderr!r}")

    # Case 4: Invalid env values must fail cleanly with explicit stderr message
    for bogus in ("2", "-1", "yes", ""):
        env_bad = dict(environment)
        env_bad[VARIABLE] = bogus
        res_b = subprocess.run([str(exe), "switch"], env=env_bad, capture_output=True, text=True, timeout=15)
        if res_b.returncode == 0 or ERROR_LINE not in res_b.stderr:
            failures.append(f"bogus-{bogus or 'empty'}: rc={res_b.returncode} stderr={res_b.stderr!r}")

    return failures


def run_periodic_suite(exe, environment):
    """Run short-interval periodic and multi-thread contention checks."""
    failures = []
    env_on = dict(environment)
    env_on[VARIABLE] = "1"

    # Case P1: Periodic reports fire >= 2 times below power-of-two checkpoints without atexit
    try:
        res_p = subprocess.run([str(exe), "periodic"], env=env_on,
                               capture_output=True, text=True, timeout=30)
    except subprocess.TimeoutExpired:
        return ["periodic: timed out"]
    if res_p.returncode != 0 or "FAIL " in res_p.stdout or "SUMMARY ppu_acq=7 failed=0" not in res_p.stdout:
        failures.append(f"periodic: rc={res_p.returncode} stdout={res_p.stdout!r} stderr={res_p.stderr!r}")
    else:
        lines = [line for line in res_p.stderr.splitlines() if line.strip()]
        parsed = [REPORT_LINE_RE.match(line) for line in lines]
        if not lines or not all(parsed):
            failures.append(f"periodic: missing or malformed report lines: {res_p.stderr!r}")
        else:
            ppu_acqs = [int(m.group(1)) for m in parsed]
            periodic_acqs = [n for n in ppu_acqs if 1 < n < (1 << 16)]
            if ppu_acqs[0] != 1 or len(periodic_acqs) < 4:
                failures.append(f"periodic: expected initial plus >=4 periodic reports, got ppu_acq={ppu_acqs}")

    # Case P2: Multi-thread boundary contention must not double-report past the CAS bound
    try:
        res_c = subprocess.run([str(exe), "periodic-contention"], env=env_on,
                               capture_output=True, text=True, timeout=60)
    except subprocess.TimeoutExpired:
        return ["periodic-contention: timed out"]
    m = re.search(
        r"^CONTENTION rounds=(\d+) threads=(\d+) spu_lock=(\d+) max_periodic=(\d+) failed=(\d+)$",
        res_c.stdout, re.M)
    if res_c.returncode != 0 or "FAIL " in res_c.stdout or not m or int(m.group(5)) != 0:
        failures.append(f"periodic-contention: rc={res_c.returncode} stdout={res_c.stdout!r} stderr={res_c.stderr[-200:]!r}")
    else:
        rounds = int(m.group(1))
        spu_lock_total = int(m.group(3))
        max_periodic = int(m.group(4))
        lines = [line for line in res_c.stderr.splitlines() if line.strip()]
        parsed = [REPORT_LINE_RE.match(line) for line in lines]
        if not lines or not all(parsed):
            failures.append(f"periodic-contention: malformed report lines: {res_c.stderr[-200:]!r}")
        else:
            first_lock = int(parsed[0].group(7))
            periodic_count = len(parsed) - 1
            if first_lock != 1 or spu_lock_total >= (1 << 16):
                failures.append(f"periodic-contention: unexpected initial/total lock counts ({first_lock}, {spu_lock_total})")
            elif periodic_count < rounds:
                failures.append(f"periodic-contention: too few periodic reports ({periodic_count} < {rounds})")
            elif periodic_count > max_periodic:
                failures.append(
                    f"periodic-contention: concurrent double-reporting ({periodic_count} > {max_periodic})")

    return failures


# 5. Real lifted trees verification.
def find_generated_roots(explicit):
    if explicit:
        return [explicit.resolve()]
    candidates = [ROOT / "build/generated"]
    # Also check sibling main repo when running inside a git worktree whose build/generated is unpopulated.
    git_entry = ROOT / ".git"
    if git_entry.is_file():
        content = git_entry.read_text(encoding="utf-8", errors="replace").strip()
        if content.startswith("gitdir:"):
            gitdir = Path(content.split(":", 1)[1].strip())
            if not gitdir.is_absolute():
                gitdir = (ROOT / gitdir).resolve()
            # gitdir is <main>/.git/worktrees/<name>
            if gitdir.parent.name == "worktrees" and gitdir.parent.parent.name == ".git":
                candidates.append(gitdir.parent.parent.parent / "build/generated")
    seen = set()
    roots = []
    for base in candidates:
        if base.is_dir():
            resolved = base.resolve()
            if resolved not in seen:
                seen.add(resolved)
                roots.append(resolved)
    return roots


def verify_lifted_trees(roots, compiler, msvc, environment, out):
    ppu_trees = []
    spu_trees = []
    for base in roots:
        for name in ("ppu5-mainlift-20261204",):
            p = base / name / "ppu"
            if (p / "ppu_recomp.h").is_file():
                ppu_trees.append(p)
        for name in ("spu-tree-hk3",):
            s = base / name / "spu/spu_0001_at_00F06000"
            if (s / "spu_recomp.c").is_file():
                spu_trees.append(s)

    verified_symbols = []
    for ppu_dir in ppu_trees[:1]:
        for contract in (binding.HAVOK_SEM_PPU_ACQUIRE, binding.HAVOK_SEM_PPU_RELEASE):
            matches = []
            for path in sorted(ppu_dir.glob("*.c*")):
                source = path.read_bytes()
                if f"void {contract.symbol}(".encode() not in source:
                    continue
                transformed = binding.transform(source, contract)
                assert f"void {contract.original}(ppu_context* ctx) {{".encode() in transformed
                assert f"void {contract.symbol}(ppu_context* ctx) {{ {contract.native}(ctx); }}".encode() in transformed
                # Negative control: mutated body hash must be refused
                wrong = replace(contract, body_sha256="0" * 64)
                try:
                    binding.transform(source, wrong)
                except ValueError:
                    pass
                else:
                    raise AssertionError(f"bad body hash accepted for {contract.symbol}")
                matches.append(path.name)
            assert len(matches) == 1, f"{ppu_dir}: expected 1 unit for {contract.symbol}, found {matches}"
            verified_symbols.append(f"{contract.symbol}@{matches[0]}")

        # Syntax-only compile of havok_sync.cpp against real generated ppu_recomp.h + vendor headers
        cmd = compile_command(compiler, msvc, out, out / "syntax",
                              [ppu_dir, VENDOR_INC, VENDOR_SPU, MOTORSTORM_SRC],
                              [HOOK], True)
        checked = subprocess.run(cmd, env=environment, capture_output=True, text=True)
        assert checked.returncode == 0, f"real-header syntax pass failed:\n{checked.stdout}{checked.stderr}"

    for spu_dir in spu_trees[:1]:
        source = (spu_dir / "spu_recomp.c").read_bytes()
        chained = source
        for contract in (binding.HAVOK_SEM_SPU_ACQUIRE, binding.HAVOK_SEM_SPU_RELEASE,
                         binding.HAVOK_MUTEX_SPU_LOCK, binding.HAVOK_MUTEX_SPU_UNLOCK):
            dummy_windows = tuple(b"\x00" * size for _, _, size in contract.windows)
            chained = binding.transform(chained, contract, dummy_windows)
            assert f"void {contract.original}(spu_context* ctx) {{".encode() in chained
            assert f"void {contract.symbol}(spu_context* ctx) {{ {contract.native}(ctx); }}".encode() in chained
            assert f"int {contract.matcher}(const spu_context* ctx) {{".encode() in chained
            wrong = replace(contract, body_sha256="0" * 64)
            try:
                binding.transform(source, wrong, dummy_windows)
            except ValueError:
                pass
            else:
                raise AssertionError(f"bad body hash accepted for {contract.symbol}")
            verified_symbols.append(f"{contract.symbol}@spu_recomp.c")

    return verified_symbols


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--time", action="store_true",
                        help="Run microbenchmark (1000 contended handoffs + 10000 mutex pairs)")
    parser.add_argument("--generated", type=Path,
                        help="Directory holding lifted trees (ppu5-mainlift-20261204, spu-tree-hk3)")
    args = parser.parse_args()

    out = ROOT / "build/self-tests/native-havok-sync"
    out.mkdir(parents=True, exist_ok=True)

    # 1. Contracts + launcher checks + mutants
    audit_contracts()
    launcher_text = LAUNCHER.read_text(encoding="utf-8")
    audit_launcher(launcher_text)
    launcher_mutants = rejects(
        {"launcher": launcher_text},
        lambda t: audit_launcher(t["launcher"]),
        [(name, "launcher", pair) for name, pair in LAUNCHER_MUTANTS.items()],
    )

    # 2. Registration checks + mutants
    texts = {
        "cmake": CMAKE.read_text(encoding="utf-8"),
        "build": BUILD.read_text(encoding="utf-8"),
        "script": SCRIPT.read_text(encoding="utf-8"),
        "hook": HOOK.read_text(encoding="utf-8"),
    }
    audit_registration(texts["cmake"], texts["build"], texts["script"], texts["hook"])
    registration_mutants = rejects(
        texts,
        lambda t: audit_registration(t["cmake"], t["build"], t["script"], t["hook"]),
        REGISTRATION_MUTANTS,
    )

    # 3. Compile and run fixture + source mutants
    environment, compiler, msvc = toolchain()
    fixture = FIXTURES / "native_havok_sync.cpp"
    exe = out / ("fixture" + (".exe" if os.name == "nt" else ""))
    includes = [FIXTURES, MOTORSTORM_SRC]
    defines = ("MOTORSTORM_HAVOK_SYNC_FIXTURE",)

    periodic_exe = out / ("periodic_fixture" + (".exe" if os.name == "nt" else ""))
    periodic_defines = (
        "MOTORSTORM_HAVOK_SYNC_FIXTURE",
        f"MS_HAVOK_SYNC_REPORT_INTERVAL_NS={PERIODIC_INTERVAL_NS}LL",
    )

    build_cmd = compile_command(compiler, msvc, out, exe, includes, [HOOK, fixture], False, defines)
    built = subprocess.run(build_cmd, env=environment, capture_output=True, text=True)
    (out / "build.log").write_text(built.stdout + built.stderr, encoding="utf-8")
    assert built.returncode == 0, built.stdout + built.stderr

    failures = run_fixture_suite(exe, environment)
    assert failures == [], f"fixture failed: {failures}"

    pbuild_cmd = compile_command(compiler, msvc, out, periodic_exe, includes,
                                 [HOOK, fixture], False, periodic_defines)
    pbuilt = subprocess.run(pbuild_cmd, env=environment, capture_output=True, text=True)
    (out / "periodic_build.log").write_text(pbuilt.stdout + pbuilt.stderr, encoding="utf-8")
    assert pbuilt.returncode == 0, pbuilt.stdout + pbuilt.stderr

    pfailures = run_periodic_suite(periodic_exe, environment)
    assert pfailures == [], f"periodic fixture failed: {pfailures}"

    bench_line = ""
    if args.time:
        env_time = dict(environment)
        env_time[VARIABLE] = "1"
        bench = subprocess.run([str(exe), "time"], env=env_time, capture_output=True, text=True, timeout=60)
        assert bench.returncode == 0, bench.stdout + bench.stderr
        for line in bench.stdout.splitlines():
            if line.startswith("BENCH "):
                bench_line = line
                print(line)
        assert bench_line, f"no BENCH line in output: {bench.stdout!r}"

    # Mutant checks
    rejected_mutants = {}
    mutant_exe = out / ("mutant_fixture" + (".exe" if os.name == "nt" else ""))
    for mutant_name, replacements in ADAPTER_MUTANTS.items():
        mutant_src = out / "mutant_havok_sync.cpp"
        mutant_src.write_text(changed(texts["hook"], replacements), encoding="utf-8")
        if mutant_name in PERIODIC_MUTANTS:
            mcmd = compile_command(compiler, msvc, out, mutant_exe, includes,
                                   [mutant_src, fixture], False, periodic_defines)
            mbuild = subprocess.run(mcmd, env=environment, capture_output=True, text=True)
            assert mbuild.returncode == 0, f"mutant {mutant_name} failed to compile:\n{mbuild.stdout}{mbuild.stderr}"
            mfail = run_periodic_suite(mutant_exe, environment)
            expected_prefix = PERIODIC_MUTANTS[mutant_name]
            assert any(item.startswith(expected_prefix) for item in mfail), (
                f"source mutant {mutant_name} did not fail {expected_prefix!r}: {mfail}")
        else:
            mcmd = compile_command(compiler, msvc, out, mutant_exe, includes,
                                   [mutant_src, fixture], False, defines)
            mbuild = subprocess.run(mcmd, env=environment, capture_output=True, text=True)
            assert mbuild.returncode == 0, f"mutant {mutant_name} failed to compile:\n{mbuild.stdout}{mbuild.stderr}"
            mfail = run_fixture_suite(mutant_exe, environment)
            assert mfail, f"source mutant survived: {mutant_name}"
        rejected_mutants[mutant_name] = mfail

    # 4. Real lifted trees when present
    roots = find_generated_roots(args.generated)
    verified_symbols = verify_lifted_trees(roots, compiler, msvc, environment, out)

    result = {
        "contracts": len(binding.HAVOK_SYNC),
        "launcher_mutants": launcher_mutants,
        "registration_mutants": registration_mutants,
        "adapter_mutants": rejected_mutants,
        "verified_lifted_symbols": verified_symbols,
        "benchmark": bench_line,
    }
    (out / "result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")

    lifted_msg = (f"{len(verified_symbols)}/6 lifted bodies verified"
                  if verified_symbols else "no lifted tree present (skipped body hash check)")
    print(f"PASS native havok sync: 6 contracts, {len(launcher_mutants)} launcher mutants, "
          f"{len(registration_mutants)} registration mutants, {len(rejected_mutants)} adapter mutants; "
          f"{lifted_msg}")


if __name__ == "__main__":
    main()
