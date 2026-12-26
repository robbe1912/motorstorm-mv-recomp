"""Check the native entry of renderer::Technique::BindAutoParams (0x7BC040).

Parts:
1. Launcher lines and registration lines of the binding script, the CMake
   module, the build wrapper, the adapter and the workflow. Mutants change one
   line. Also verifies companion-body pinning in native_game_binding.prepare.
2. Authored fixture builds in the default build (PPU_FM4=1) and the legacy
   build (PPU_FM4=0), each without floating-point contraction (/fp:strict or
   -ffp-contract=off, as the build compiles the adapter). Runs list, digest,
   counters, shadow_abort, shadow_mismatch, shadow_policy, shadow_edges, shadow_refused,
   native_refused, shadow_foreign and switch, then runs adapter mutants
   against the fixture. The native digests must equal the digests in
   scripts/fixtures/native_bind_auto_expected.json.
3. Optional, with --lifted [tree/ppu]: verifies the entry and the eight
   companion body hashes of the tree, compiles the adapter with the real
   generated header in both builds, then extracts the nine lifted functions
   from units 003 and 006 into a temporary translation unit and runs compare
   (0 diffs across every case and all five fastmem routes), shadow (0 diffs,
   0 mismatches), shadow_policy, shadow_edges, shadow_refused,
   native_refused, shadow_foreign and shadow_missing_rw. Without a path, the tree is
   the generated tree of config/local.json, then
   build/generated/ppu5-mainlift-20261204/ppu. Generated guest code is not in
   the repository, so CI runs without --lifted. CI proves the digests against
   the expected file. It does not run the lifted code.
4. Optional, with --time (implies --lifted): runs the timing benchmark (3
   warm-up + 20 timed reps on case big) and prints median lifted_us, native_us
   and ratio.
No game runs.

Run: python scripts/check_native_bind_auto.py [--lifted [tree/ppu]] [--time] [--lifted-only] [--write-expected]

--lifted-only runs part 1 and part 3 without part 2. It skips the authored
fixture mutants and the legacy PPU_FM4=0 build. Use it for a fast local run
of the lifted comparison. Run the complete check before a push. CI runs the
complete check without --lifted.

--write-expected with --lifted writes the native digests of the lifted fixture
to scripts/fixtures/native_bind_auto_expected.json after compare and shadow
pass. Run it after a change of the fixture, of the adapter, or of the lifted
slice. Commit the file with that change.
"""

import argparse
import hashlib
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
HOOK = ROOT / "src/motorstorm/bind_auto.cpp"
CMAKE = ROOT / "src/motorstorm/native_world.cmake"
BUILD = ROOT / "scripts/project.py"
SCRIPT = ROOT / "scripts/native_game_binding.py"
WORKFLOW = ROOT / ".github/workflows/source-audit.yml"
FIXTURES = ROOT / "scripts/fixtures"
VENDOR = ROOT / "vendor/ps3recomp/include"
FIXTURE = FIXTURES / "native_bind_auto.cpp"

SYMBOL = "func_007BC040"
ORIGINAL = "game_original_bind_auto"
NATIVE = "native_bind_auto"
VARIABLE = "MS_NATIVE_BIND_AUTO"
MESSAGE = "MS_NATIVE_BIND_AUTO must be off, native or shadow"
TAG = "[native-bind-auto]"

# The nine lifted functions of the slice and the unit that holds each one.
LIFTED_UNITS = (
    ("func_007BADD4", "ppu_recomp.cpp_003.cpp"),
    ("func_007BB774", "ppu_recomp.cpp_003.cpp"),
    ("func_007BBB24", "ppu_recomp.cpp_003.cpp"),
    ("func_007BC040", "ppu_recomp.cpp_003.cpp"),
    ("func_00C7E1FC", "ppu_recomp.cpp_006.cpp"),
    ("func_00C8DE50", "ppu_recomp.cpp_006.cpp"),
    ("func_00C8E008", "ppu_recomp.cpp_006.cpp"),
    ("func_007B869C", "ppu_recomp.cpp_006.cpp"),
    ("func_007B86AC", "ppu_recomp.cpp_006.cpp"),
)
# Veneer tables in unit 006 hold multiple stubs; only the first stub of each
# veneer belongs to slice S2.
VENEER_STUB_ENDS = {
    "func_007B869C": b"{ g_trampoline_fn = (void(*)(void*))func_00C7E1FC; return; }",
    "func_007B86AC": b"{ g_trampoline_fn = (void(*)(void*))func_00C8DE50; return; }",
}

# 1. Launcher lines.
ARGUMENT = "    ap.add_argument('--native-bind-auto',choices=('off','native','shadow'),default='off',"
IDENTITY = (
    "        if not identity.get('native_bind_auto') or identity.get('sha256') != admitted['exe_sha256']:\n"
    "            raise SystemExit('Native BindAutoParams requires a matching --native-bind-auto build; no process launched')"
)
ENVIRONMENT = "    env['MS_NATIVE_BIND_AUTO']=args.native_bind_auto"
RECORD = "    record['environment']['MS_NATIVE_BIND_AUTO'] = env['MS_NATIVE_BIND_AUTO']"
LAUNCHER_LINES = (
    ("argument", ARGUMENT),
    ("identity", IDENTITY),
    ("environment", ENVIRONMENT),
    ("record", RECORD),
)
LAUNCHER_MUTANTS = {
    "argument without off": (ARGUMENT, ARGUMENT.replace("('off','native','shadow')", "('native','shadow')")),
    "argument without shadow": (ARGUMENT, ARGUMENT.replace("('off','native','shadow')", "('off','native')")),
    "argument default native": (ARGUMENT, ARGUMENT.replace("default='off'", "default='native'")),
    "argument default shadow": (ARGUMENT, ARGUMENT.replace("default='off'", "default='shadow'")),
    "identity not checked": (IDENTITY, ""),
    "identity ignores exe sha": (IDENTITY, IDENTITY.replace(" or identity.get('sha256') != admitted['exe_sha256']", "")),
    "environment not set": (ENVIRONMENT, ""),
    "environment wrong name": (ENVIRONMENT, "    env['MS_NATIVE_BIND_AUTOS']=args.native_bind_auto"),
    "record missing": (RECORD, ""),
}


def audit_launcher(text):
    places = []
    for name, line in LAUNCHER_LINES:
        assert text.count(line) == 1, f"launcher: {name} occurs {text.count(line)} times"
        places.append(text.index(line))
    assert places == sorted(places), "launcher: wrong order"


# 2. Registration lines.
CMAKE_OPTION = 'option(PORT_NATIVE_BIND_AUTO "Bind the native renderer::Technique::BindAutoParams" OFF)'
CMAKE_BIND_CHAIN = (
    "    if(NOT PORT_VEHICLE_STEP_LOG AND NOT PORT_NATIVE_WORLD_TRANSFORMS AND NOT PORT_NATIVE_JOB_WAIT"
    " AND NOT PORT_NATIVE_VISIBILITY AND NOT PORT_NATIVE_PCM_CUBIC AND NOT PORT_NATIVE_PARTICLE_RANDOM"
    " AND NOT PORT_NATIVE_PARTICLE_COLLISIONS AND NOT PORT_NATIVE_VEHICLE_UPDATE AND NOT PORT_NATIVE_PARTICLE_KERNEL"
    " AND NOT PORT_NATIVE_PVS AND NOT PORT_DEFORMATION_DEPTH_OBSERVER AND NOT PORT_QUEUE_CALL_OBSERVATION"
    " AND NOT PORT_NATIVE_MENU_BOOT AND NOT PORT_HAVOK_THREADS AND NOT PORT_NATIVE_VISIBILITY_BATCH"
    " AND NOT PORT_NATIVE_MEMORY_COPY AND NOT PORT_NATIVE_FRAME_TIME AND NOT PORT_NATIVE_BIND_AUTO"
    " AND NOT PORT_NATIVE_SHADOW_PASS)\n"
    "        if(NOT PORT_NATIVE_VEHICLE_BATCH AND NOT PORT_NATIVE_POSE_INTERPOLATION)\n"
    "            return()\n"
    "        endif()"
)
CMAKE_CONFIGURE_CHAIN = (
    "    if(NOT PORT_VEHICLE_STEP_LOG AND NOT PORT_NATIVE_WORLD_TRANSFORMS AND NOT PORT_NATIVE_COMPRESSOR_BLOCK"
    " AND NOT PORT_NATIVE_JOB_WAIT AND NOT PORT_NATIVE_VISIBILITY AND NOT PORT_NATIVE_PARTICLE_THRESHOLDS"
    " AND NOT PORT_NATIVE_PCM_CUBIC AND NOT PORT_NATIVE_VEHICLE_UPDATE AND NOT PORT_NATIVE_PARTICLE_KERNEL"
    " AND NOT PORT_NATIVE_PVS AND NOT PORT_DEFORMATION_DEPTH_OBSERVER AND NOT PORT_QUEUE_CALL_OBSERVATION"
    " AND NOT PORT_NATIVE_MENU_BOOT AND NOT PORT_HAVOK_THREADS AND NOT PORT_NATIVE_MEMORY_COPY"
    " AND NOT PORT_NATIVE_FRAME_TIME AND NOT PORT_NATIVE_BIND_AUTO AND NOT PORT_NATIVE_SHADOW_PASS)\n"
    "        if(NOT PORT_NATIVE_VEHICLE_BATCH AND NOT PORT_NATIVE_POSE_INTERPOLATION)\n"
    "            return()\n"
    "        endif()"
)
CMAKE_CHAINS = (CMAKE_BIND_CHAIN, CMAKE_CONFIGURE_CHAIN)
CMAKE_BINDING_OPTION = "        list(APPEND binding_options --native-bind-auto)"
CMAKE_SOURCE = (
    '        list(APPEND baseline_sources "${MOTORSTORM_NATIVE_SOURCE_DIR}/bind_auto.cpp")'
)
# The adapter multiplies and adds in two roundings, as the lifted VMX helpers
# do. The build must compile bind_auto.cpp without floating-point contraction.
# Each option line follows the baseline line that sets the same property,
# because that line replaces the property.
CMAKE_BASELINE_MSVC = 'set_source_files_properties(${baseline_sources} PROPERTIES COMPILE_OPTIONS "/O2;/Ob2;/EHsc")'
CMAKE_BASELINE_GNU = 'set_source_files_properties(${baseline_sources} PROPERTIES COMPILE_OPTIONS "-O2;-fexceptions")'
CMAKE_NO_CONTRACT_MSVC = (
    'set_property(SOURCE "${MOTORSTORM_NATIVE_SOURCE_DIR}/bind_auto.cpp" APPEND PROPERTY COMPILE_OPTIONS "/clang:-ffp-contract=off")'
)
CMAKE_NO_CONTRACT_GNU = (
    'set_property(SOURCE "${MOTORSTORM_NATIVE_SOURCE_DIR}/bind_auto.cpp" APPEND PROPERTY COMPILE_OPTIONS "-ffp-contract=off")'
)
CMAKE_NO_CONTRACT = ((CMAKE_BASELINE_MSVC, CMAKE_NO_CONTRACT_MSVC), (CMAKE_BASELINE_GNU, CMAKE_NO_CONTRACT_GNU))
BUILD_OPTION = "b.add_argument('--native-bind-auto',action='store_true'"
BUILD_REQUEST = (
    "bind_auto = args.native_bind_auto and "
    "hashlib.sha256(c['elf'].read_bytes()).hexdigest() == PRODUCTION.elf_sha256"
)
BUILD_DEFINE = "f'-DPORT_NATIVE_BIND_AUTO={\"ON\" if bind_auto else \"OFF\"}',"
BUILD_FLAG = "identity['native_bind_auto']=bind_auto"
BUILD_RECORD = "or args.depth_observer or bind_auto or shadow_pass or args.capture_jobs or memory_copy or frame_time:"
CONTRACT = (
    "BIND_AUTO = Contract(PRODUCTION.elf_sha256,\n"
    f"    '{binding.BIND_AUTO.body_sha256}',\n"
    f"    '{SYMBOL}', '{ORIGINAL}', '{NATIVE}',\n"
    "    companions=(\n"
    + "".join(f"        ('{sym}', '{sha}'),\n" for sym, sha in binding.BIND_AUTO.companions)
    + "    ))"
)
KNOWN = "FRAME_TIME, BIND_AUTO, SHADOW_PASS_SCOPE, SHADOW_PASS_LIST, MENU_VIDEO, MEMCPY,"
SCRIPT_OPTION = "parser.add_argument('--native-bind-auto', action='store_true',"
SCRIPT_SELECT = "        selected.append(BIND_AUTO)"
HOOK_ORIGINAL = f"void {ORIGINAL}(ppu_context* ctx);"
HOOK_ENTRY = f"void {NATIVE}(ppu_context* ctx) {{"
HOOK_CALLS = (
    ", func_00C87D3C,",
    ", func_007B868C,",
    ", func_007B85FC,",
    ", func_00010E94,",
    "ps3_indirect_call(ctx);",
)
WORKFLOW_STEP = "        run: python scripts/check_native_bind_auto.py"


def audit_registration(cmake, build, script, hook, workflow):
    assert cmake.count(CMAKE_OPTION) == 1, "cmake: option"
    for chain in CMAKE_CHAINS:
        assert cmake.count(chain) == 1, "cmake: each early-return chain must hold the option"
    assert cmake.count(CMAKE_BINDING_OPTION) == 1, "cmake: binding option"
    assert cmake.count(CMAKE_SOURCE) == 1, "cmake: source"
    for baseline, option in CMAKE_NO_CONTRACT:
        assert cmake.count(option) == 1, "cmake: no-contraction option of bind_auto.cpp"
        assert cmake.index(baseline) < cmake.index(option), "cmake: a baseline option line follows the no-contraction option"
    assert build.count(BUILD_OPTION) == 1, "build: option"
    assert build.count(BUILD_REQUEST) == 1, "build: request"
    assert build.count(BUILD_DEFINE) == 1, "build: define"
    assert build.count(BUILD_FLAG) == 1, "build: identity flag"
    assert build.count(BUILD_RECORD) == 1, "build: record"
    assert len(binding.BIND_AUTO.companions) == 8, "binding contract must pin all 8 companion bodies"
    assert script.count(CONTRACT) == 1, "binding script: contract"
    assert script.count(KNOWN) == 1, "binding script: known list"
    assert script.count(SCRIPT_OPTION) == 1, "binding script: option"
    assert script.count(SCRIPT_SELECT) == 1, "binding script: selection"
    assert hook.count(HOOK_ORIGINAL) == 1, "adapter: original"
    assert hook.count(HOOK_ENTRY) == 1, "adapter: entry"
    for call in HOOK_CALLS:
        assert hook.count(call) >= 1, f"adapter missing {call}"
    assert workflow.count(WORKFLOW_STEP) == 2, "workflow must run the check in both jobs"


REGISTRATION_MUTANTS = (
    ("cmake option default on", "cmake", CMAKE_OPTION, CMAKE_OPTION.replace(" OFF)", " ON)")),
    ("cmake bind chain without option", "cmake",
     CMAKE_BIND_CHAIN, CMAKE_BIND_CHAIN.replace(" AND NOT PORT_NATIVE_BIND_AUTO AND NOT PORT_NATIVE_SHADOW_PASS)", "")),
    ("cmake configure chain without option", "cmake",
     CMAKE_CONFIGURE_CHAIN, CMAKE_CONFIGURE_CHAIN.replace(" AND NOT PORT_NATIVE_BIND_AUTO AND NOT PORT_NATIVE_SHADOW_PASS)", "")),
    ("cmake without binding option", "cmake", CMAKE_BINDING_OPTION, ""),
    ("cmake without source", "cmake", CMAKE_SOURCE, ""),
    ("cmake lets a GNU compiler fuse the bind_auto products", "cmake", CMAKE_NO_CONTRACT_GNU, ""),
    ("cmake lets clang-cl fuse the bind_auto products", "cmake", CMAKE_NO_CONTRACT_MSVC, ""),
    ("cmake baseline options replace the no-contraction option", "cmake",
     [(CMAKE_NO_CONTRACT_GNU + "\n", ""), (CMAKE_BASELINE_GNU, CMAKE_NO_CONTRACT_GNU + "\n" + CMAKE_BASELINE_GNU)]),
    ("build without option", "build", BUILD_OPTION, "b.add_argument('--bind-auto',action='store_true'"),
    ("build binds any ELF", "build", BUILD_REQUEST, "bind_auto = args.native_bind_auto"),
    ("build without define", "build", BUILD_DEFINE, ""),
    ("build without identity flag", "build", BUILD_FLAG, ""),
    ("build without record", "build", BUILD_RECORD,
     "or args.depth_observer or args.capture_jobs or memory_copy or frame_time:"),
    ("binding wrong symbol", "script", CONTRACT, CONTRACT.replace(SYMBOL, "func_007BC044")),
    ("binding wrong entry body hash", "script", CONTRACT, CONTRACT.replace(binding.BIND_AUTO.body_sha256, "0" * 64)),
    ("binding wrong companion body hash", "script", CONTRACT,
     CONTRACT.replace(binding.BIND_AUTO.companions[0][1], "0" * 64)),
    ("binding wrong original", "script", CONTRACT, CONTRACT.replace(ORIGINAL, "game_original_bind")),
    ("binding wrong native", "script", CONTRACT, CONTRACT.replace(NATIVE, "motorstorm_bind_auto")),
    ("binding not known", "script", KNOWN, "FRAME_TIME, SHADOW_PASS_SCOPE, SHADOW_PASS_LIST, MENU_VIDEO, MEMCPY,"),
    ("binding without option", "script", SCRIPT_OPTION, ""),
    ("binding never selected", "script", SCRIPT_SELECT, ""),
    ("adapter without original", "hook", HOOK_ORIGINAL, ""),
    ("adapter wrong entry", "hook", HOOK_ENTRY, "void motorstorm_bind_auto(ppu_context* ctx) {"),
    ("adapter missing ReserveFailed", "hook", HOOK_CALLS[0], ", func_00C87D40,", 3),
    ("workflow without check", "workflow", WORKFLOW_STEP + "\n", "", 2),
)


def changed(text, replacements):
    for before, after, *count in replacements:
        expected = count[0] if count else 1
        assert text.count(before) == expected, f"{before!r} occurs {text.count(before)} times"
        text = text.replace(before, after)
    return text


def rejects(texts, audit, mutants):
    names = []
    for name, key, *spec in mutants:
        mutant = dict(texts)
        # A mutant holds one (before, after[, count]) spec, or a list of specs.
        mutant[key] = changed(texts[key], spec[0] if isinstance(spec[0], list) else [tuple(spec)])
        assert mutant[key] != texts[key], name
        try:
            audit(mutant)
        except AssertionError:
            names.append(name)
        else:
            raise AssertionError(f"mutant survived: {name}")
    return names


def audit_companion_pinning(work):
    """Verify native_game_binding.prepare pins companion bodies and rejects drift."""
    base = work / "companion-pin"
    src = base / "src"
    (src / "ppu").mkdir(parents=True)
    (src / "ppu/ppu_recomp.h").write_text("struct ppu_context { int v; };\n", encoding="utf-8")
    entry_body = b"void func_007BC040(ppu_context* ctx) { ctx->v += 1; }"
    comp_body = b"void func_007BBB24(ppu_context* ctx) { ctx->v += 2; }"
    (src / "ppu/u0.cpp").write_bytes(b'#include "ppu_recomp.h"\n' + entry_body + b"\n")
    (src / "ppu/u1.cpp").write_bytes(b'#include "ppu_recomp.h"\n' + comp_body + b"\n")
    elf = base / "elf"
    elf.write_bytes(b"authored bind_auto companion fixture")
    contract = binding.Contract(
        binding.digest(elf),
        hashlib.sha256(entry_body).hexdigest(),
        SYMBOL, ORIGINAL, NATIVE,
        companions=(("func_007BBB24", hashlib.sha256(comp_body).hexdigest()),),
    )
    manifest = base / "manifest.json"
    out = base / "out"
    res = binding.prepare(src, out, elf, manifest, contract=contract)
    assert res["bindings"][0]["companions"] == [
        {"symbol": "func_007BBB24", "body_sha256": hashlib.sha256(comp_body).hexdigest()}
    ]
    # Mutate companion body -> prepare must reject.
    (src / "ppu/u1.cpp").write_bytes(
        b'#include "ppu_recomp.h"\n' + comp_body.replace(b"+= 2", b"+= 3") + b"\n"
    )
    try:
        binding.prepare(src, base / "out2", elf, base / "m2.json", contract=contract)
    except ValueError as err:
        assert "Companion body identity changed" in str(err), str(err)
    else:
        raise AssertionError("changed companion body was not rejected")
    # Remove companion body -> prepare must reject.
    (src / "ppu/u1.cpp").write_bytes(b'#include "ppu_recomp.h"\n')
    try:
        binding.prepare(src, base / "out3", elf, base / "m3.json", contract=contract)
    except ValueError as err:
        assert "companion func_007BBB24" in str(err), str(err)
    else:
        raise AssertionError("missing companion body was not rejected")


# 3. Adapter mutants verified against the authored fixture (both default and
# legacy builds). Each mutant must change a digest, break counters, break
# shadow_abort/shadow_mismatch, or break the switch negative control.
ADAPTER_MUTANTS = {
    "dropped lean gate on read32": [
        ("uint32_t r32(uint64_t a) const { return ppu_fm_read32(a); }",
         "uint32_t r32(uint64_t a) const { uint32_t v; memcpy(&v, vm_base + (uint32_t)a, 4); return ppu_vbswap32(v); }"),
    ],
    "dropped lean gate on write32": [
        ("void w32(uint64_t a, uint32_t v) const { ppu_fm_write32(a, v); }",
         "void w32(uint64_t a, uint32_t v) const { uint32_t b = ppu_vbswap32(v); memcpy(vm_base + (uint32_t)a, &b, 4); }"),
    ],
    "wrong LR restore in bind_auto": [
        ("    ctx->lr = lr_entry;                                                     /* loc_007BC110 [003:441662-441665] */",
         "    ctx->lr = 0;"),
    ],
    "wrong stack restore in bind_auto": [
        ("    ctx->gpr[1] = r1_entry;                                                 /* [003:441667] */",
         "    ctx->gpr[1] = r1;"),
    ],
    "mode off skips fallback to game_original_bind_auto": [
        ("    if (s.mode == State::Mode::off) {\n"
         "        s.fallbacks.fetch_add(1, std::memory_order_relaxed);\n"
         "        game_original_bind_auto(ctx);\n"
         "        State::count(s.completed);\n"
         "        return;\n"
         "    }",
         "    if (s.mode == State::Mode::off) {\n"
         "        s.fallbacks.fetch_add(1, std::memory_order_relaxed);\n"
         "        State::count(s.completed);\n"
         "        return;\n"
         "    }"),
    ],
    "mode off drops fallback counter": [
        ("    if (s.mode == State::Mode::off) {\n"
         "        s.fallbacks.fetch_add(1, std::memory_order_relaxed);",
         "    if (s.mode == State::Mode::off) {"),
    ],
    "native skips completed counter": [
        ("    Native a;\n"
         "    bind_auto(a, ctx);\n"
         "    State::count(s.completed);",
         "    Native a;\n"
         "    bind_auto(a, ctx);"),
    ],
    "shadow ignores abort before lifted callee": [
        ("    if (!shadow.begin(entry.gpr[2]) || !bind_auto(shadow, ctx) || shadow.aborted) {",
         "    if (!shadow.begin(entry.gpr[2]) || !bind_auto(shadow, ctx) && shadow.aborted) {"),
    ],
    "shadow skips mismatch increment": [
        ("    if (bad) s.mismatches.fetch_add(1, std::memory_order_relaxed);",
         "    (void)bad;"),
    ],
    "invalid env value accepted silently": [
        ('            throw std::runtime_error("MS_NATIVE_BIND_AUTO must be off, native or shadow");',
         "            mode = Mode::native;"),
    ],
    "shadow walks on after a refused list-end read": [
        ("        if (a.refused()) return false;\n", ""),
    ],
    "shadow list loop ignores a refusal": [
        ("    bool refused() const { return aborted; }", "    bool refused() const { return false; }"),
    ],
    "jump table target dropped": [
        ("    case 0x007BC4D8:\n", ""),
    ],
    "wrong list header offset": [
        ("    const uint32_t list = static_cast<uint32_t>(self + 0xAC);               /* r30 [003:441609, 441612] */",
         "    const uint32_t list = static_cast<uint32_t>(self + 0xA8);"),
    ],
    "wrong space 2 LR in set_vector": [
        ("    const uint64_t link = (space == 2) ? 0x007BB8FCu : 0x007BB7CCu;         /* [003:441028, 441106] */",
         "    const uint64_t link = 0x007BB7CCu;"),
    ],
    "lazy multiply flag not cleared": [
        ("                    a.w8(state + 0x1A, 0);                                  /* [003:441963] */",
         ""),
    ],
    "fragment constant header opcode mutated": [
        ("        a.w32(cur + 0x00, 0x00086184u);                                     /* [006:68019-68025] */",
         "        a.w32(cur + 0x00, 0x00086180u);"),
    ],
    "shadow abort runs the native body again": [
        ("        *ctx = entry;\n        s.fallbacks.fetch_add(1, std::memory_order_relaxed);\n"
         "        game_original_bind_auto(ctx);",
         "        *ctx = entry;\n        s.fallbacks.fetch_add(1, std::memory_order_relaxed);\n"
         "        Native again;\n        bind_auto(again, ctx);"),
    ],
    "shadow abort does not count a fallback": [
        ("        *ctx = entry;\n        s.fallbacks.fetch_add(1, std::memory_order_relaxed);\n"
         "        game_original_bind_auto(ctx);",
         "        *ctx = entry;\n        game_original_bind_auto(ctx);"),
    ],
    "vertex constant chunk opcode mutated": [
        ("        a.w32(cur, 0x00840000u | 0x1EFCu);                                  /* [006:86515, 86518, 86520] */",
         "        a.w32(cur, 0x00840000u | 0x1EF8u);"),
    ],
    "contract_equal narrows CR mask to CR2..CR4": [
        ("    if ((native.cr ^ lifted.cr) & 0xFFFFFFF0u) { field = \"cr\"; return false; }",
         "    if ((native.cr ^ lifted.cr) & 0x00FFF000u) { field = \"cr\"; return false; }"),
    ],
    "contract_equal omits fpscr": [
        ("    if (native.fpscr != lifted.fpscr) { field = \"fpscr\"; return false; }", ""),
    ],
    "contract_equal omits reserve_valid": [
        ("    if (native.reserve_valid != lifted.reserve_valid) { field = \"reserve_valid\"; return false; }", ""),
    ],
    "set_vector drops CR1 update": [
        ("    set_cr_signed(ctx, 4, (int32_t)space, 3);                               /* CR1 [003:441020] */", ""),
    ],
    "set_vertex_constants drops CR7 update": [
        ("        set_cr_signed(ctx, 28, (int64_t)(uint64_t)full, 0);                 /* CR7 [006:86509] */", ""),
    ],
}

# The native digests of the lifted fixture after compare and shadow passed.
# Ordinary CI has no lifted tree, so it compares the native digests of the
# authored fixture builds with this file.
EXPECTED = FIXTURES / "native_bind_auto_expected.json"

# Mutants of the memory policy of the shadow. Each one lets one refused probe
# or one rule check of mode shadow_policy pass. The rule checks call the
# policy function for the MMIO range and the LV1 alias window, because the
# fixture has no memory there.
SHADOW_POLICY_MUTANTS = {
    "shadow ignores ppu_fm_slow": [
        ("        if (ppu_fm_slow != 0) return false;\n"
         "        uint32_t cmd, new_limit, new_put;",
         "        uint32_t cmd, new_limit, new_put;"),
    ],
    "shadow policy allows the null pages": [
        ("    if (base < 0x10000u || base >= 0xE0000000u) return false;",
         "    if (base >= 0xE0000000u) return false;"),
    ],
    "shadow policy allows the MMIO range": [
        ("    if (base < 0x10000u || base >= 0xE0000000u) return false;",
         "    if (base < 0x10000u) return false;"),
    ],
    "shadow policy allows pages past the VM end": [
        ("    if (ppu_vm_size && (uint64_t)base + 0x1000u > ppu_vm_size) return false;", ""),
    ],
    "shadow policy allows the LV1 alias window": [
        ("    if (base >= PPU_FM_ALIAS_LO && base < PPU_FM_ALIAS_HI) return false;", ""),
    ],
    "shadow policy allows the ref-poll page": [
        ("    if (base == ((ppu_hle_inject_base + 0x2008u) & ~0xFFFu)) return false;", ""),
    ],
    "shadow policy allows read-sync pages": [
        ("    if (vm_read_sync_any && vm_read_sync_page(page)) return false;", ""),
    ],
    "shadow policy allows armed coherence lines": [
        ("    if (g_spu_coh_armed)\n"
         "        for (uint32_t off = 0; off < 0x1000u; off += 1u << PPU_FM_COH_LINE_SHIFT)\n"
         "            if (spu_coh_bitmap_test(base + off)) return false;",
         ""),
    ],
    "shadow ignores the command buffer window": [
        ("        if (write && put <= ea && ea < limit && ea - put >= window_max) {",
         "        if (false) {"),
    ],
}

# Mutants of the write set, the read set, and the output ranges of the
# shadow. The counters of mode shadow_edges reject each one.
SHADOW_SET_MUTANTS = {
    "shadow skips the read set check before the lifted body": [
        ("    const bool stable = !shadow.changed(false, address, first, live);",
         "    const bool stable = true;"),
    ],
    "shadow skips the read set check after the lifted body": [
        ("    if (!stable || shadow.changed(true, address, first, live)) {",
         "    if (!stable) {"),
    ],
    "shadow counts an unstable sample as compared": [
        ("        s.unstable.fetch_add(1, std::memory_order_relaxed);\n"
         "        State::changed_input(address, first, live);\n"
         "        return;",
         "        State::changed_input(address, first, live);"),
    ],
    "shadow counts an unstable sample as a mismatch": [
        ("        s.unstable.fetch_add(1, std::memory_order_relaxed);\n",
         "        s.mismatches.fetch_add(1, std::memory_order_relaxed);\n"),
    ],
    "shadow skips the write set": [
        ("                if (vm_base[base + off] != page.value[off]) note(base + off, page.value[off], vm_base[base + off]);",
         "                (void)off;"),
    ],
    "shadow skips the output set": [
        ("                } else if (page.output[b] & bit && vm_base[base + off] != page.first[off]) {",
         "                } else if (false) {"),
    ],
    "shadow output set widens to the whole technique object": [
        ("    if (stable && shadow.limit > shadow.put) {                              /* the command buffer window [006:86500, 86502] */",
         "    if (stable) shadow.out(entry.gpr[3], 0x100);\n"
         "    if (stable && shadow.limit > shadow.put) {                              /* the command buffer window [006:86500, 86502] */"),
    ],
    "shadow output set widens to the whole state object": [
        ("    if (stable && shadow.limit > shadow.put) {                              /* the command buffer window [006:86500, 86502] */",
         "    uint32_t st = 0;\n"
         "    if (stable && plain_read32((uint32_t)entry.gpr[3] + 0x20, st) && st) shadow.out(st, 0x400);\n"
         "    if (stable && shadow.limit > shadow.put) {                              /* the command buffer window [006:86500, 86502] */"),
    ],
}

# Mutants of the guest frames before a lifted callee. The stack bytes and the
# stack hash of the call-out events reject each one through a changed native
# digest.
FRAME_MUTANTS = {
    "shader destructor gets the handle, not the index": [
        ("                if (!call_lifted(a, ctx, &frame, r1, toc, func_007B868C, shader, vs_r4, 0x007BAEB8))",
         "                if (!call_lifted(a, ctx, &frame, r1, toc, func_007B868C, shader, handle, 0x007BAEB8))"),
    ],
    "bind_auto omits the entry link slot": [
        ("    a.w64(r1_entry + 0x10, lr_entry);                                       /* [003:441608] */", ""),
    ],
    "BindAuto frame saves the live r31, not the entry r31": [
        ("        a.w64(f->r1 + 0xA8, f->r31);                                        /* [003:441613] */",
         "        a.w64(f->r1 + 0xA8, f->out_r31);                                   /* [003:441613] */"),
    ],
    "SetParameter frame omits the TOC slot": [
        ("        if (f->has_toc_slot) a.w64(f->r1 + 0x28, f->toc);                   /* [006:497360, 497419] */", ""),
    ],
    "SetParameter frame omits the saved CR": [
        ("        a.w32(f->r1_entry + 0x08, f->cr_entry);                             /* [003:440317] */", ""),
    ],
    "SetMatrix frame omits vr31": [
        ("        a.vstore(ctx->vr[31], f->r1 + 0xC0);                                /* [003:441265] */", ""),
    ],
    "ReserveRetry frame omits the saved values pointer": [
        ("        a.w64(f->r1 + 0x60, f->rr_values);                                  /* [006:518265] */", ""),
    ],
    "SetFragment frame omits the callee saves": [
        ("        for (int i = 0; i < 8; ++i)\n"
         "            a.w64(f->r1 + 0x78 + static_cast<uint64_t>(i) * 8, ctx->gpr[21 + i]);",
         ""),
    ],
    "SetFragment frame omits the saved link register": [
        ("        a.w64(f->r1_entry + 0x10, f->lr_entry);                             /* [006:67974] */", ""),
    ],
    "BindAuto frame omits the time slots of kind 11": [
        ("            a.w64(f->r1 + 0x80, static_cast<uint64_t>(f->time64));          /* [003:441922] */\n"
         "            a.w32(f->r1 + 0x70, f->time_f32);                               /* [003:441926] */",
         ""),
    ],
}

# The page kind bits exist in the default build (PPU_FM4=1) only. The write
# set and frame mutants change adapter logic that is the same in both builds,
# so they run in the default build only.
ADAPTER_MUTANTS_FM4 = {
    "shadow policy allows the sync page kind": [
        ("    if (ppu_fm_kind[page] & (PPU_FM_K_SYNC | PPU_FM_K_ALIAS)) return false;",
         "    if (ppu_fm_kind[page] & PPU_FM_K_ALIAS) return false;"),
    ],
    "shadow policy allows the alias page kind": [
        ("    if (ppu_fm_kind[page] & (PPU_FM_K_SYNC | PPU_FM_K_ALIAS)) return false;",
         "    if (ppu_fm_kind[page] & PPU_FM_K_SYNC) return false;"),
    ],
}
ADAPTER_MUTANTS.update(SHADOW_POLICY_MUTANTS)
ADAPTER_MUTANTS_FM4.update(SHADOW_SET_MUTANTS)
ADAPTER_MUTANTS_FM4.update(FRAME_MUTANTS)

COUNTER_RE = re.compile(
    r"^\[native-bind-auto\] completed=(\d+) compared=(\d+) mismatches=(\d+) fallbacks=(\d+) unstable=(\d+)$"
)
TIME_RE = re.compile(
    r"^\[native-bind-auto\] time case=(\S+) calls=(\d+) lifted_us=([0-9.]+) native_us=([0-9.]+) ratio=([0-9.]+)$"
)

# Adapter mutants of the lifted differential compare. Each one changes the
# route counters of the native run only, so only the route count comparison
# of the lifted compare can reject it.
LIFTED_COUNT_MUTANTS = {
    "native reads the stage as 2 + 2 bytes, so no 4-byte read sync": [
        ("    const uint32_t stage = a.r32(handle);                                   /* r11 [003:440320] */",
         "    const uint32_t stage = ((uint32_t)a.r16(handle) << 16) | a.r16(handle + 2);   /* r11 [003:440320] */"),
    ],
    "native stores the constant index without the lean gate, so no coherence notice": [
        ("        a.w32(cur + 4, (uint32_t)index);                                    /* [006:86521] */",
         "        { const uint32_t be = ppu_vbswap32((uint32_t)index); memcpy(vm_base + (uint32_t)(cur + 4), &be, 4); }"),
    ],
}
# The two route mutants also run in the ordinary (not lifted) builds: the
# route counters are part of the digest.
ADAPTER_MUTANTS.update(LIFTED_COUNT_MUTANTS)

# Mutants that only the lifted body rejects. The counters of mode
# shadow_edges of the lifted fixture reject each one.
LIFTED_SHADOW_MUTANTS = {
    "shadow compares unwritten bytes of the write set": [
        ("                if (page.written[b] & bit) {", "                if (true) {"),
    ],
    "shadow drops a lazy flag from the output set": [
        ("                a.out(state + 0x1A, 1);                                     /* [003:441963] */", ""),
    ],
    "shadow output set widens to the whole state object": [
        ("    if (stable && shadow.limit > shadow.put) {                              /* the command buffer window [006:86500, 86502] */",
         "    uint32_t st = 0;\n"
         "    if (stable && plain_read32((uint32_t)entry.gpr[3] + 0x20, st) && st) shadow.out(st, 0x400);\n"
         "    if (stable && shadow.limit > shadow.put) {                              /* the command buffer window [006:86500, 86502] */"),
    ],
    "shadow output set widens to the whole technique object": [
        ("    if (stable && shadow.limit > shadow.put) {                              /* the command buffer window [006:86500, 86502] */",
         "    if (stable) shadow.out(entry.gpr[3], 0x100);\n"
         "    if (stable && shadow.limit > shadow.put) {                              /* the command buffer window [006:86500, 86502] */"),
    ],
}

# N3 defect: native omits the clear of a read-and-written lazy flag. Shadow
# mode must report a mismatch (compared=1, mismatches=1, unstable=0), not hide
# the defect as an unstable input.
N3_MISSING_CLEAR = [
    ("                    a.w8(state + 0x1A, 0);                                  /* [003:441963] */", ""),
]
N3_WRITTEN_STABILITY_MUTANT = [
    ("                    if (after_lifted && (page.output[b] & (1u << k))) continue;",
     "                    if (after_lifted && (page.written[b] & (1u << k))) continue;"),
]


def check_shadow_owned(exe, lifted, timeout=60):
    """Modes shadow_foreign and shadow_missing_rw (N2, N3). The output set
    holds only the bytes that the lifted operation owns. On the clean adapter
    foreign writes cause 0 mismatches and shadow_missing_rw reports 0
    mismatches and 0 unstable samples."""
    run = run_exe(exe, ["shadow_foreign"], timeout)
    probes = 4 if lifted else 2
    if run.returncode != 0 or f"shadow_foreign probes={probes} diffs=0" not in run.stdout:
        return f"shadow_foreign rc={run.returncode} out={run.stdout[-500:]}"
    rows = parse_counters(run.stderr)
    if not rows or rows[-1] != (probes, probes, 0, 0, 0):
        return f"shadow_foreign stderr rows={rows}"
    if not lifted:
        return ""
    run = run_exe(exe, ["shadow_missing_rw"], timeout)
    if run.returncode != 0 or "shadow_missing_rw lifted_flag=0 original_calls=1" not in run.stdout:
        return f"shadow_missing_rw rc={run.returncode} out={run.stdout[-500:]}"
    rows = parse_counters(run.stderr)
    if not rows or rows[-1] != (1, 1, 0, 0, 0):
        return f"shadow_missing_rw stderr rows={rows}"
    return ""


def check_shadow_missing_clear(exe, timeout=60):
    """Verify N3 on a build where native omits the clear of state + 0x1A:
    shadow mode must count 1 mismatch and 0 unstable samples."""
    run = run_exe(exe, ["shadow_missing_rw"], timeout)
    if run.returncode != 0 or "shadow_missing_rw lifted_flag=0 original_calls=1" not in run.stdout:
        return f"shadow_missing_rw defect rc={run.returncode} out={run.stdout[-500:]}"
    rows = parse_counters(run.stderr)
    if not rows or rows[-1] != (1, 1, 1, 0, 0):
        return f"shadow_missing_rw defect rows={rows} err={run.stderr[-500:]}"
    if "mismatch byte address=0x20201a" not in run.stderr.lower():
        return f"shadow_missing_rw defect missing address detail: {run.stderr[-500:]}"
    return ""


def parse_counters(stderr):
    rows = [tuple(map(int, m.groups())) for m in map(COUNTER_RE.match, stderr.splitlines()) if m]
    return rows


def expected_error(digests, expected):
    """Compare native digests with kept digests. Returns "" when they are equal."""
    kept = expected.get("native")
    if not isinstance(kept, dict):
        return "no native digests"
    if set(kept) != set(digests):
        return f"configs {sorted(kept)} != {sorted(digests)}"
    for config, cases in sorted(digests.items()):
        if set(kept[config]) != set(cases):
            return f"{config}: case names differ"
        for name, value in sorted(cases.items()):
            if kept[config][name] != value:
                return f"{config} {name}: expected {kept[config][name]} != {value}"
    return ""


def check_expected(digests):
    """The native digests must equal the kept digests of a verified lifted run.
    A changed copy of the expected file must be rejected."""
    text = EXPECTED.read_text(encoding="utf-8")
    expected = json.loads(text)
    if expected.get("kind") != "native_bind_auto_digest":
        return f"{EXPECTED.name}: unknown kind"
    err = expected_error(digests, expected)
    if err:
        return f"{EXPECTED.name}: {err}"
    first = sorted(digests["plain"])[0]
    value = expected["native"]["plain"][first]
    expected["native"]["plain"][first] = ("0" if value[0] != "0" else "1") + value[1:]
    if not expected_error(digests, expected):
        return "a changed digest was accepted"
    del expected["native"]["plain"][first]
    if not expected_error(digests, expected):
        return "a missing case was accepted"
    return ""


def write_expected(digests, tree):
    EXPECTED.write_text(
        json.dumps(
            {
                "kind": "native_bind_auto_digest",
                "note": (
                    "Output of 'digest native' of scripts/fixtures/native_bind_auto.cpp built with the "
                    "lifted tree " + tree + " after 'compare' and 'shadow' passed. "
                    "Write it with: python scripts/check_native_bind_auto.py --lifted <tree>/ppu --write-expected"
                ),
                "native": {config: dict(sorted(cases.items())) for config, cases in sorted(digests.items())},
            },
            indent=1,
        )
        + "\n",
        encoding="utf-8",
        newline="\n",
    )


def check_shadow_rules(exe, fm4, lifted=False, timeout=600):
    """Modes shadow_policy and shadow_edges. Returns "" when the adapter counts
    each probe as the memory policy, the write set, and the read set require."""
    # Each refused probe: one fallback. The three allowed probes: compared.
    run = run_exe(exe, ["shadow_policy"], timeout)
    refused = 7 + (2 if fm4 else 0) + (0 if lifted else 2)
    probes = refused + 3
    if run.returncode != 0 or f"shadow_policy probes={probes} refused={refused} diffs=0" not in run.stdout:
        return f"shadow_policy rc={run.returncode} out={run.stdout[-2000:]}"
    rows = parse_counters(run.stderr)
    if not rows or rows[-1] != (probes, 3, 0, refused, 0):
        return f"shadow_policy stderr rows={rows}"

    # The probes are untouched_byte, missing_write, wrong_byte,
    # unstable_after, unstable_before. The adapter prints its counters at
    # call 1, 2, and 4, and at exit. The first three calls are compared and
    # the last two are unstable. Without the lifted tree the stub writes the
    # link register slot only, so the write set of probe 1 (case kind11) is a
    # mismatch too.
    run = run_exe(exe, ["shadow_edges"], timeout)
    if run.returncode != 0 or "shadow_edges probes=5 diffs=0" not in run.stdout:
        return f"shadow_edges rc={run.returncode} out={run.stdout[-2000:]}"
    rows = parse_counters(run.stderr)
    wrong = 0 if lifted else 1
    if rows != [(1, 1, wrong, 0, 0), (2, 2, 1 + wrong, 0, 0), (4, 3, 2 + wrong, 0, 1), (5, 3, 2 + wrong, 0, 2)]:
        return f"shadow_edges stderr rows={rows}"
    return ""


def check_refused_read(exe, timeout=60):
    """Modes shadow_refused and native_refused. A shadow run that refuses the
    read of the list end must stop and count one fallback. A run that does not
    end in the time limit returns 124. Native mode does not refuse the page."""
    run = run_exe(exe, ["shadow_refused"], timeout)
    if run.returncode != 0 or "shadow_refused memory_equal=1 original_calls=1" not in run.stdout:
        return f"shadow_refused rc={run.returncode} out={run.stdout[-500:]}"
    rows = parse_counters(run.stderr)
    if not rows or rows[-1] != (1, 0, 0, 1, 0):
        return f"shadow_refused stderr rows={rows}"
    run = run_exe(exe, ["native_refused"], timeout)
    if run.returncode != 0 or "original_calls=0" not in run.stdout:
        return f"native_refused rc={run.returncode} out={run.stdout[-500:]}"
    rows = parse_counters(run.stderr)
    if not rows or rows[-1] != (1, 0, 0, 0, 0):
        return f"native_refused stderr rows={rows}"
    return ""


def run_exe(exe, args, timeout=600):
    """Run one mode. A run that does not end in the time limit returns 124
    with the output so far."""
    env = os.environ.copy()
    env.pop(VARIABLE, None)
    try:
        return subprocess.run([str(exe), *args], env=env, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        def text(part):
            # POSIX keeps the output of a text run as bytes in the exception.
            return part.decode("utf-8", "replace") if isinstance(part, bytes) else (part or "")
        return subprocess.CompletedProcess([str(exe), *args], 124, text(exc.output), text(exc.stderr))


def check_digest(exe, path):
    run = run_exe(exe, ["digest", path])
    if run.returncode != 0:
        return None, f"digest {path} rc={run.returncode}: {run.stdout[-200:]} {run.stderr[-200:]}"
    lines = run.stdout.splitlines()
    if len(lines) != 5:
        return None, f"digest {path} expected 5 config lines, got {len(lines)}"
    out = {}
    for line in lines:
        obj = json.loads(line)
        if obj.get("mode") != "digest" or obj.get("path") != path:
            return None, f"digest {path} bad header"
        out[obj["config"]] = obj["cases"]
    if set(out) != {"plain", "family", "routed", "sync", "coh"}:
        return None, f"digest {path} configs={sorted(out)}"
    return out, ""


def check_fast_modes(exe, fm4=True):
    """Run fast non-lifted modes (list, counters, shadow_abort, shadow_mismatch,
    shadow_policy, shadow_edges, switch)."""
    # list
    run = run_exe(exe, ["list"])
    if run.returncode != 0:
        return f"list rc={run.returncode}"
    names = run.stdout.splitlines()
    if len(names) < 100 or "big" not in names or "fragment_count6_offset2" not in names:
        return f"list unexpected count={len(names)}"
    if "fragment_count8_offset2" in names:
        return "OOB case fragment_count8_offset2 still present"

    # route_selftest: the index names of the route counters
    run = run_exe(exe, ["route_selftest"])
    if run.returncode != 0 or " diffs=0" not in run.stdout:
        return f"route_selftest rc={run.returncode} out={run.stdout!r}"

    # reg_selftest: compared and allowlisted register fields
    run = run_exe(exe, ["reg_selftest"])
    if run.returncode != 0 or " diffs=0" not in run.stdout:
        return f"reg_selftest rc={run.returncode} out={run.stdout!r}"

    # counters off
    run = run_exe(exe, ["counters", "off", "5"])
    if run.returncode != 0:
        return f"counters off rc={run.returncode}"
    if "counters mode=off calls=5 original_calls=5" not in run.stdout:
        return f"counters off stdout={run.stdout!r}"
    rows = parse_counters(run.stderr)
    if [r[0] for r in rows] != [1, 2, 4, 5] or rows[-1] != (5, 0, 0, 5, 0):
        return f"counters off stderr rows={rows}"

    # counters native
    run = run_exe(exe, ["counters", "native", "5"])
    if run.returncode != 0:
        return f"counters native rc={run.returncode}"
    if "counters mode=native calls=5 original_calls=0" not in run.stdout:
        return f"counters native stdout={run.stdout!r}"
    rows = parse_counters(run.stderr)
    if [r[0] for r in rows] != [1, 2, 4, 5] or rows[-1] != (5, 0, 0, 0, 0):
        return f"counters native stderr rows={rows}"

    # shadow_abort
    run = run_exe(exe, ["shadow_abort"])
    if run.returncode != 0 or "shadow_abort cases=5 diffs=0" not in run.stdout:
        return f"shadow_abort rc={run.returncode} out={run.stdout!r}"
    rows = parse_counters(run.stderr)
    # The five calls fall back to game_original_bind_auto: fallbacks = 5.
    if not rows or rows[-1] != (5, 0, 0, 5, 0):
        return f"shadow_abort stderr rows={rows}"

    # shadow_mismatch
    run = run_exe(exe, ["shadow_mismatch"])
    if run.returncode != 0 or "shadow_mismatch original_calls=1" not in run.stdout:
        return f"shadow_mismatch rc={run.returncode} out={run.stdout!r}"
    rows = parse_counters(run.stderr)
    if not rows or rows[-1] != (1, 1, 1, 0, 0):
        return f"shadow_mismatch stderr rows={rows}"

    # shadow_policy and shadow_edges
    err = check_shadow_rules(exe, fm4)
    if err:
        return err

    # the refused list-end read
    err = check_refused_read(exe)
    if err:
        return err

    # the output set of the shadow
    err = check_shadow_owned(exe, lifted=False)
    if err:
        return err

    # switch controls
    for val in ("unset", "off", "native", "shadow"):
        run = run_exe(exe, ["switch", val])
        if run.returncode != 0 or f"switch value={val} exception=none" not in run.stdout:
            return f"switch {val} rc={run.returncode} out={run.stdout!r}"
    for bad in ("1", "0", "bogus"):
        run = run_exe(exe, ["switch", bad])
        if run.returncode != 0 or f"switch value={bad} exception={MESSAGE}" not in run.stdout:
            return f"switch {bad} rc={run.returncode} out={run.stdout!r}"

    return ""


def check_non_lifted(exe, base_nat=None, fm4=True):
    """Run non-lifted modes; when base_nat is given (mutant check), stop as soon as a diff is found.
    Without it, the native digests must also equal the expected file."""
    if base_nat is not None:
        nat_digests, err = check_digest(exe, "native")
        if err or nat_digests is None:
            return None, None, err or "missing native digests"
        if nat_digests != base_nat:
            return nat_digests, None, ""
        err = check_fast_modes(exe, fm4)
        if err:
            return None, None, err
        off_digests, err = check_digest(exe, "off")
        if err or off_digests is None:
            return None, None, err or "missing off digests"
        return nat_digests, off_digests, ""
    err = check_fast_modes(exe, fm4)
    if err:
        return None, None, err
    nat_digests, err = check_digest(exe, "native")
    if err or nat_digests is None:
        return None, None, err or "missing native digests"
    off_digests, err = check_digest(exe, "off")
    if err or off_digests is None:
        return None, None, err or "missing off digests"
    if nat_digests["plain"]["kind11"] == off_digests["plain"]["kind11"]:
        return None, None, "native digest matched off stub digest"
    err = check_expected(nat_digests)
    if err:
        return None, None, err
    return nat_digests, off_digests, ""


def toolchain():
    environment = os.environ.copy()
    environment.pop(VARIABLE, None)
    compiler = (
        environment.get("MV_CLANG")
        or environment.get("CXX")
        or shutil.which("clang-cl" if os.name == "nt" else "c++")
    )
    if not compiler:
        raise SystemExit("Set MV_CLANG or CXX to the native compiler")
    name = Path(compiler).name.lower()
    return environment, compiler, name in {"cl", "cl.exe", "clang-cl", "clang-cl.exe"}


def compile_obj(compiler, msvc, environment, obj, include, source, defines=(), warnings=False, opt="O2",
                syntax_only=False):
    # No floating-point contraction. The vector products and sums of the adapter
    # keep two roundings, as in the build (CMAKE_NO_CONTRACT). GCC fuses them
    # when its default target has FMA (Ubuntu 26.04).
    if msvc:
        command = [compiler, "/nologo", "/std:c++17", f"/{opt}", "/EHsc", "/fp:strict", "/D_CRT_SECURE_NO_WARNINGS"]
        command += ["/Zs"] if syntax_only else ["/c", f"/Fo{obj}"]
        command += ["/W4", "/WX"] if warnings else []
    else:
        command = [compiler, "-std=c++17", f"-{opt}", "-ffp-contract=off"]
        command += ["-fsyntax-only"] if syntax_only else ["-c", "-o", str(obj)]
        command += ["-Wall", "-Wextra", "-Werror"] if warnings else []
        if warnings and "PPU_FM4=0" in defines:
            # The legacy accessors of the vendor fastmem header carry
            # always_inline without inline. GCC reports that with -Wattributes.
            command.append("-Wno-attributes")
    for define in defines:
        command += [f"/D{define}"] if msvc else [f"-D{define}"]
    for directory in include:
        command += [f"/I{directory}"] if msvc else ["-I", str(directory)]
    command.append(str(source))
    built = subprocess.run(command, env=environment, capture_output=True, text=True)
    assert built.returncode == 0, f"compile failed ({' '.join(command)}):\n{built.stdout + built.stderr}"


def link_exe(compiler, msvc, environment, exe, objects):
    if msvc:
        command = [compiler, "/nologo", f"/Fe:{exe}", *map(str, objects)]
    else:
        command = [compiler, "-o", str(exe), *map(str, objects)]
    built = subprocess.run(command, env=environment, capture_output=True, text=True)
    assert built.returncode == 0, f"link failed ({' '.join(command)}):\n{built.stdout + built.stderr}"


def build(compiler, msvc, environment, work, exe, include, sources, defines=(), warnings=False):
    objs = []
    ext = ".obj" if msvc else ".o"
    for src in sources:
        obj = work / (Path(src).stem + ext)
        compile_obj(compiler, msvc, environment, obj, include, src, defines, warnings=warnings)
        objs.append(obj)
    link_exe(compiler, msvc, environment, exe, objs)


# 4. Lifted extraction and differential check.
DEFINITION = re.compile(rb"\nvoid (func_[0-9A-F]{8})\(ppu_context\* ctx\) \{")


def default_lifted_dir():
    """The ppu tree of config/local.json (resolved as project.py resolves it),
    then build/generated/ppu5-mainlift-20261204/ppu. Each must hold units 003
    and 006."""
    candidates = [ROOT / "build/generated/ppu5-mainlift-20261204/ppu"]
    config = ROOT / "config/local.json"
    if config.is_file():
        generated = json.loads(config.read_text(encoding="utf-8"))["generated"]
        candidates.insert(0, (ROOT / generated).resolve() / "ppu")
    for path in candidates:
        if (path / "ppu_recomp.cpp_003.cpp").is_file() and (path / "ppu_recomp.cpp_006.cpp").is_file():
            return path
    return None


def verify_lifted_hashes(tree):
    """Verify entry and all 8 companion bodies against binding.BIND_AUTO."""
    unit_bytes = {u: (tree / u).read_bytes() for u in dict.fromkeys(u for _, u in LIFTED_UNITS)}
    binding.transform(unit_bytes["ppu_recomp.cpp_003.cpp"], binding.BIND_AUTO)
    unit_by_sym = dict(LIFTED_UNITS)
    for sym, expected_sha in binding.BIND_AUTO.companions:
        src = unit_bytes[unit_by_sym[sym]]
        match, end = binding.definition(src, sym, binding.BIND_AUTO.context)
        actual_sha = hashlib.sha256(src[match.start():end].replace(b"\r\n", b"\n")).hexdigest()
        assert actual_sha == expected_sha, f"companion {sym} hash mismatch: {actual_sha} != {expected_sha}"


def extract_lifted_slice(tree, work):
    """Extract the nine lifted functions from units 003 and 006 into one C++ TU."""
    unit_bytes = {u: (tree / u).read_bytes() for u in dict.fromkeys(u for _, u in LIFTED_UNITS)}
    head = unit_bytes["ppu_recomp.cpp_003.cpp"]
    first_def = DEFINITION.search(head)
    assert first_def is not None, "unit 003 missing lifted function definitions"
    preamble = head[:first_def.start()]
    preamble = preamble.replace(b'#include "ppu_recomp.h"', b'#include "native_bind_auto_api.h"')

    decls = [b"\n// Forward declarations for the extracted slice.\n"]
    for sym, _ in LIFTED_UNITS:
        decls.append(f"void {sym}(ppu_context* ctx);\n".encode())
    # Unreachable exception path referenced inside func_007BADD4.
    decls.append(b"static void func_007B871C(ppu_context*) { abort(); }\n")

    bodies = []
    for sym, unit in LIFTED_UNITS:
        src = unit_bytes[unit]
        match, end = binding.definition(src, sym, binding.BIND_AUTO.context)
        body = src[match.start():end]
        if sym in VENEER_STUB_ENDS:
            marker = VENEER_STUB_ENDS[sym]
            idx = body.index(marker)
            body = body[:idx + len(marker)] + b"\n}\n"
        bodies.append(b"\n" + body + b"\n")

    wrappers = b"""
static void bind_auto_drain_trampolines(ppu_context* ctx) {
    while (g_trampoline_fn) {
        void (*next)(void*) = g_trampoline_fn;
        g_trampoline_fn = nullptr;
        next(ctx);
    }
}
void game_original_native_bind(ppu_context* ctx)   { func_007BC040(ctx); bind_auto_drain_trampolines(ctx); }
void game_original_set_parameter(ppu_context* ctx) { func_007BADD4(ctx); bind_auto_drain_trampolines(ctx); }
void game_original_set_vector(ppu_context* ctx)    { func_007BB774(ctx); bind_auto_drain_trampolines(ctx); }
void game_original_set_matrix(ppu_context* ctx)    { func_007BBB24(ctx); bind_auto_drain_trampolines(ctx); }
void game_original_set_vertex(ppu_context* ctx)    { func_00C8DE50(ctx); bind_auto_drain_trampolines(ctx); }
void game_original_set_fragment(ppu_context* ctx)  { func_00C7E1FC(ctx); bind_auto_drain_trampolines(ctx); }
"""
    out = work / "lifted_slice.cpp"
    out.write_bytes(preamble + b"".join(decls) + b"".join(bodies) + wrappers)
    return out


BUILDS = (("default", ("PPU_FM4=1",)), ("legacy", ("PPU_FM4=0",)))


def main():
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument(
        "--lifted",
        nargs="?",
        const="AUTO",
        default=None,
        help="ppu directory of a generated tree (auto-detected if omitted with --lifted)",
    )
    parser.add_argument("--time", action="store_true", help="also run the timing mode (implies --lifted)")
    parser.add_argument(
        "--lifted-only",
        action="store_true",
        help="with --lifted: skip part 2 (the not lifted fixture builds and the adapter mutants)",
    )
    parser.add_argument(
        "--write-expected",
        action="store_true",
        help="with --lifted: write the native digests of the lifted fixture to the expected file",
    )
    options = parser.parse_args()
    if (options.time or options.lifted_only) and options.lifted is None:
        options.lifted = "AUTO"

    work = ROOT / "build/self-tests/native-bind-auto/check"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)

    # Part 1: wiring, contract, companion pinning and workflow audits.
    texts = {
        "launcher": LAUNCHER.read_text(encoding="utf-8"),
        "cmake": CMAKE.read_text(encoding="utf-8"),
        "build": BUILD.read_text(encoding="utf-8"),
        "script": SCRIPT.read_text(encoding="utf-8"),
        "hook": HOOK.read_text(encoding="utf-8"),
        "workflow": WORKFLOW.read_text(encoding="utf-8"),
    }
    audit_launcher(texts["launcher"])
    audit_registration(texts["cmake"], texts["build"], texts["script"], texts["hook"], texts["workflow"])
    rejected = rejects(
        texts,
        lambda item: audit_launcher(item["launcher"]),
        [("launcher " + name, "launcher", *pair) for name, pair in LAUNCHER_MUTANTS.items()],
    )
    rejected += rejects(
        texts,
        lambda item: audit_registration(
            item["cmake"], item["build"], item["script"], item["hook"], item["workflow"]
        ),
        REGISTRATION_MUTANTS,
    )
    audit_companion_pinning(work)
    print(f"PASS wiring mutants={len(rejected)} companions=8", flush=True)

    # Part 2: authored fixture builds (default PPU_FM4=1 and legacy PPU_FM4=0) + adapter mutants.
    environment, compiler, msvc = toolchain()
    hook = texts["hook"]
    # src/motorstorm: the hook includes main_split.h (the MS_RENDER_SPLIT part).
    include = [FIXTURES, VENDOR, ROOT / "src/motorstorm"]
    ext = ".obj" if msvc else ".o"
    authored_nat = None
    for label, defines in (() if options.lifted_only else BUILDS):
        directory = work / label
        directory.mkdir()
        exe = directory / ("fixture.exe" if msvc else "fixture")
        defs = ["MOTORSTORM_BIND_AUTO_FIXTURE", "MOTORSTORM_BIND_AUTO_HAS_LIFTED=0", *defines]
        fixture_obj = directory / ("native_bind_auto" + ext)
        hook_obj = directory / ("bind_auto" + ext)
        # Without PPU_FM4 the vendor header has unused functions in the fixture
        # translation unit, so only the default fixture build is strict.
        # The adapter is strict in both builds.
        compile_obj(compiler, msvc, environment, fixture_obj, include, FIXTURE, defs, warnings=label == "default")
        compile_obj(compiler, msvc, environment, hook_obj, include, HOOK, defs, warnings=True)
        link_exe(compiler, msvc, environment, exe, [hook_obj, fixture_obj])
        fm4 = "PPU_FM4=1" in defines
        base_nat, base_off, err = check_non_lifted(exe, fm4=fm4)
        assert not err, f"{label}: {err}"
        if fm4:
            authored_nat = base_nat
        survivors = []
        mutant_opt = "Od" if msvc else "O0"
        mutants = dict(ADAPTER_MUTANTS)
        if fm4:
            mutants.update(ADAPTER_MUTANTS_FM4)
        for name, replacements in mutants.items():
            mutant = directory / "mutant.cpp"
            mutant.write_text(changed(hook, replacements), encoding="utf-8", newline="\n")
            m_obj = directory / ("mutant" + ext)
            m_exe = directory / ("mutant.exe" if msvc else "mutant")
            compile_obj(compiler, msvc, environment, m_obj, include, mutant, defs, warnings=False, opt=mutant_opt)
            link_exe(compiler, msvc, environment, m_exe, [m_obj, fixture_obj])
            # The shadow rules are fast. They reject the policy and write set
            # mutants before the digests run. The base run ends in one second.
            # A mutant run that does not end in 30 seconds differs from the
            # base run, so the check rejects the mutant.
            m_err = check_shadow_rules(m_exe, fm4, timeout=30)
            if not m_err:
                m_err = check_refused_read(m_exe, timeout=10)
            if not m_err:
                m_err = check_shadow_owned(m_exe, lifted=False, timeout=30)
            m_nat = m_off = None
            if not m_err:
                m_nat, m_off, m_err = check_non_lifted(m_exe, base_nat=base_nat, fm4=fm4)
            if m_err:
                continue
            if m_nat == base_nat and m_off == base_off:
                survivors.append(name)
            elif m_nat != base_nat and not check_expected(m_nat):
                # A changed digest must also fail the expected file.
                survivors.append(f"{name} (the expected file accepted the changed digest)")
        assert not survivors, f"{label}: mutants survived: {survivors}"
        print(f"PASS {label} modes=13 mutants={len(mutants)}", flush=True)

    # The production branch of the adapter: ppu_recomp.h, no fixture define.
    # That header exists only in a lifted tree, so the fixture builds above
    # never compile this branch. With a tree on this machine the branch is
    # compiled here (syntax only), and a local run finds a break of it in
    # seconds. CI has no tree: there the build is the first compile.
    if options.lifted is None:
        local_tree = default_lifted_dir()
        if local_tree is not None and Path(local_tree).is_dir():
            for _, defines in BUILDS:
                compile_obj(compiler, msvc, environment, None, [local_tree, VENDOR], HOOK, defines,
                            warnings=True, syntax_only=True)
            print("PASS production adapter: syntax of both builds with the local lifted tree", flush=True)

    # Part 3 & 4: lifted differential compare, shadow and optional timing.
    if options.lifted is not None:
        tree = default_lifted_dir() if options.lifted == "AUTO" else Path(options.lifted).resolve()
        assert tree is not None and tree.is_dir(), (
            "Lifted tree not found; pass --lifted <tree>/ppu"
        )
        verify_lifted_hashes(tree)
        # The adapter as the build compiles it: no fixture define, the real
        # generated header of the tree, both builds, no warning.
        for _, defines in BUILDS:
            compile_obj(compiler, msvc, environment, None, [tree, VENDOR], HOOK, defines,
                        warnings=True, syntax_only=True)
        print("PASS lifted real-header syntax builds=2", flush=True)
        directory = work / "lifted"
        directory.mkdir()
        slice_cpp = extract_lifted_slice(tree, directory)
        exe = directory / ("lifted.exe" if msvc else "lifted")
        defs = ["MOTORSTORM_BIND_AUTO_FIXTURE", "MOTORSTORM_BIND_AUTO_HAS_LIFTED=1", "PPU_FM4=1"]
        build(compiler, msvc, environment, directory, exe, include, [HOOK, slice_cpp, FIXTURE], defs, warnings=False)

        run = run_exe(exe, ["compare"])
        assert run.returncode == 0, f"lifted compare failed (rc={run.returncode}):\n{run.stdout}\n{run.stderr}"
        assert "diffs=0" in run.stdout, f"lifted compare had diffs:\n{run.stdout}"
        print(f"PASS lifted {run.stdout.strip().splitlines()[-1]}")

        lifted_nat, err = check_digest(exe, "native")
        assert not err and lifted_nat is not None, f"lifted digest native: {err}"

        # The route counters: each mutant keeps the memory equal and changes
        # one route counter of the native run.
        slice_obj = directory / ("lifted_slice" + ext)
        fixture_obj = directory / ("native_bind_auto" + ext)
        survivors = []
        for name, replacements in LIFTED_COUNT_MUTANTS.items():
            mutant = directory / "count_mutant.cpp"
            mutant.write_text(changed(hook, replacements), encoding="utf-8", newline="\n")
            m_obj = directory / ("count_mutant" + ext)
            m_exe = directory / ("count_mutant.exe" if msvc else "count_mutant")
            compile_obj(compiler, msvc, environment, m_obj, include, mutant, defs, warnings=False, opt="Od" if msvc else "O0")
            link_exe(compiler, msvc, environment, m_exe, [m_obj, slice_obj, fixture_obj])
            run = run_exe(m_exe, ["compare"])
            if run.returncode == 0 or " counts " not in run.stdout:
                survivors.append(name)
        assert not survivors, f"lifted count mutants survived: {survivors}"
        print(f"PASS lifted count mutants={len(LIFTED_COUNT_MUTANTS)}", flush=True)

        run = run_exe(exe, ["shadow"])
        assert run.returncode == 0, f"lifted shadow failed (rc={run.returncode}):\n{run.stdout}\n{run.stderr}"
        assert "diffs=0" in run.stdout, f"lifted shadow had diffs:\n{run.stdout}"
        rows = parse_counters(run.stderr)
        assert rows and rows[-1][2] == 0 and rows[-1][1] > 0 and rows[-1][4] == 0, (
            f"lifted shadow bad counters: {rows}\n{run.stderr}"
        )
        print(
            f"PASS lifted {run.stdout.strip().splitlines()[-1]} "
            f"completed={rows[-1][0]} compared={rows[-1][1]} mismatches={rows[-1][2]} fallbacks={rows[-1][3]} "
            f"unstable={rows[-1][4]}"
        )

        # The memory policy, the write set, and the read set against the
        # lifted body.
        err = check_shadow_rules(exe, fm4=True, lifted=True)
        assert not err, f"lifted shadow rules: {err}"
        err = check_refused_read(exe)
        assert not err, f"lifted refused read: {err}"
        print("PASS lifted shadow_refused native_refused", flush=True)
        err = check_shadow_owned(exe, lifted=True)
        assert not err, f"lifted shadow output set: {err}"
        print("PASS lifted shadow_foreign shadow_missing_rw", flush=True)

        # N3 check: omitting the native clear of state + 0x1A must produce
        # mismatches=1, unstable=0; selecting stable inputs by native writes
        # must fail that check.
        n3_src = directory / "n3_missing_clear.cpp"
        n3_src.write_text(changed(hook, N3_MISSING_CLEAR), encoding="utf-8", newline="\n")
        n3_obj = directory / ("n3_missing_clear" + ext)
        n3_exe = directory / ("n3_missing_clear.exe" if msvc else "n3_missing_clear")
        compile_obj(compiler, msvc, environment, n3_obj, include, n3_src, defs, warnings=False, opt="Od" if msvc else "O0")
        link_exe(compiler, msvc, environment, n3_exe, [n3_obj, slice_obj, fixture_obj])
        err = check_shadow_missing_clear(n3_exe)
        assert not err, f"lifted N3 missing clear: {err}"

        # Mutants that only the lifted body rejects.
        survivors = []
        for name, replacements in LIFTED_SHADOW_MUTANTS.items():
            mutant = directory / "shadow_mutant.cpp"
            mutant.write_text(changed(hook, replacements), encoding="utf-8", newline="\n")
            m_obj = directory / ("shadow_mutant" + ext)
            m_exe = directory / ("shadow_mutant.exe" if msvc else "shadow_mutant")
            compile_obj(compiler, msvc, environment, m_obj, include, mutant, defs, warnings=False, opt="Od" if msvc else "O0")
            link_exe(compiler, msvc, environment, m_exe, [m_obj, slice_obj, fixture_obj])
            if not check_shadow_rules(m_exe, fm4=True, lifted=True) and not check_shadow_owned(m_exe, lifted=True):
                survivors.append(name)
        n3_mut = directory / "n3_written_mutant.cpp"
        n3_mut.write_text(changed(hook, N3_WRITTEN_STABILITY_MUTANT + N3_MISSING_CLEAR), encoding="utf-8", newline="\n")
        n3_mut_obj = directory / ("n3_written_mutant" + ext)
        n3_mut_exe = directory / ("n3_written_mutant.exe" if msvc else "n3_written_mutant")
        compile_obj(compiler, msvc, environment, n3_mut_obj, include, n3_mut, defs, warnings=False, opt="Od" if msvc else "O0")
        link_exe(compiler, msvc, environment, n3_mut_exe, [n3_mut_obj, slice_obj, fixture_obj])
        if not check_shadow_missing_clear(n3_mut_exe):
            survivors.append("shadow selects stable inputs by the native write set")
        assert not survivors, f"lifted shadow mutants survived: {survivors}"
        print(f"PASS lifted shadow mutants={len(LIFTED_SHADOW_MUTANTS) + 1}", flush=True)

        # The expected digests come from this lifted run.
        if options.write_expected:
            write_expected(lifted_nat, tree.parent.name)
            print(f"WROTE {EXPECTED.relative_to(ROOT)} configs={len(lifted_nat)}", flush=True)
        else:
            err = check_expected(lifted_nat)
            assert not err, f"the lifted digests and the expected file differ: {err}"
        if authored_nat is not None:
            err = expected_error(lifted_nat, {"native": authored_nat})
            assert not err, f"the lifted digests and the authored digests differ: {err}"
        print(f"PASS expected {EXPECTED.name}", flush=True)

        # Verify counters with lifted tree too.
        run = run_exe(exe, ["counters", "off", "4"])
        assert run.returncode == 0 and "original_calls=4" in run.stdout, run.stdout
        run = run_exe(exe, ["counters", "native", "4"])
        assert run.returncode == 0 and "original_calls=0" in run.stdout, run.stdout

        if options.time:
            run = run_exe(exe, ["time"])
            assert run.returncode == 0, f"lifted time failed (rc={run.returncode}):\n{run.stdout}\n{run.stderr}"
            m = TIME_RE.search(run.stdout.strip())
            assert m is not None, f"unexpected time output: {run.stdout!r}"
            lifted_us, native_us, ratio = float(m.group(3)), float(m.group(4)), float(m.group(5))
            print(f"TIME case={m.group(1)} calls={m.group(2)} lifted_us={lifted_us:.3f} native_us={native_us:.3f} ratio={ratio:.3f}")
            (directory / "time.json").write_text(
                json.dumps({"case": m.group(1), "calls": int(m.group(2)),
                            "lifted_us": lifted_us, "native_us": native_us, "ratio": ratio}) + "\n",
                encoding="utf-8",
            )

    print("PASS")


if __name__ == "__main__":
    main()
