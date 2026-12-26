"""Check the native copy of the lifted memcpy and of the lifted FwMemcpy

Parts:
1. Launcher lines. Each line must occur once and in order. Mutants change one line.
2. Registration lines of the binding script, the CMake module, the build wrapper
   and the adapter. Mutants change one line.
3. The adapter with an authored model of each guest function, in the default
build and in the build without PPU_FM4. Mutants change the adapter source.
4. The identity of the two lifted bodies, and a syntax-only pass of the adapter
   with the real generated header. Both need a lifted tree. The binding refuses
   a tree that holds another lift. One mutant proves the refusal.
No game runs.

Run: python scripts/check_native_memory_copy.py [--generated <lifted tree>/ppu]
Without --generated, the script uses each lifted tree below build/generated.
"""

import argparse
from dataclasses import replace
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
HOOK = ROOT / "src/motorstorm/memory_copy.cpp"
CMAKE = ROOT / "src/motorstorm/native_world.cmake"
BUILD = ROOT / "scripts/project.py"
SCRIPT = ROOT / "scripts/native_game_binding.py"
FIXTURES = ROOT / "scripts/fixtures"
VENDOR = ROOT / "vendor/ps3recomp/include"

SYMBOL = "func_00C1F8F8"
ORIGINAL = "game_original_memcpy"
NATIVE = "motorstorm_memcpy"
BODY_SHA256 = "f103e2525ff0bc09cb7580a02d3e2cd2525610deb81eacca5627a6eb74655f25"
FW_SYMBOL = "func_00C7C724"
FW_ORIGINAL = "game_original_fw_memcpy"
FW_NATIVE = "motorstorm_fw_memcpy"
FW_BODY_SHA256 = "82a55632dbbb03ea053a49c2fca299f31cfa7f332712ff12a5ff568208a1e894"
# The old lift of FwMemcpy. The binding refuses it.
OLD_FW_BODY_SHA256 = "7b53204655394356942e06b2d0d46090c6ec830685c2bf7a7eea2c1824073c3b"
# The tree that holds the two pinned bodies.
PINNED_TREE = "ppu5-mainlift-20261204"
VARIABLE = "MS_NATIVE_MEMORY_COPY"
PROFILE_VARIABLE = "MS_NATIVE_MEMORY_COPY_PROFILE"
MESSAGE = "MS_NATIVE_MEMORY_COPY must be 0 or 1"
PROFILE_MESSAGE = "MS_NATIVE_MEMORY_COPY_PROFILE must be 0 or 1"

# 1. Launcher lines.
ARGUMENT = "    ap.add_argument('--native-memory-copy',choices=('0','1'),default='0',"
PROFILE_ARGUMENT = "    ap.add_argument('--native-memory-copy-profile',action='store_true',"
GUARD = ("    if args.native_memory_copy != '0':\n"
         "        identity=admitted['build_identity']\n"
         "        if not identity.get('memory_copy') or identity.get('sha256') != admitted['exe_sha256']:\n"
         "            raise SystemExit('Native memory copy requires a matching "
         "--native-memory-copy build; no process launched')")
PROFILE_GUARD = ("    if args.native_memory_copy_profile and args.native_memory_copy != '1':\n"
                 "        raise SystemExit('--native-memory-copy-profile requires "
                 "--native-memory-copy 1; no process launched')")
SET = "    env['MS_NATIVE_MEMORY_COPY']=args.native_memory_copy"
PROFILE_SET = ("    env['MS_NATIVE_MEMORY_COPY_PROFILE']='1' if args.native_memory_copy_profile "
               "else '0'")
RECORD = "    record['environment']['MS_NATIVE_MEMORY_COPY'] = env['MS_NATIVE_MEMORY_COPY']"
PROFILE_RECORD = ("    record['environment']['MS_NATIVE_MEMORY_COPY_PROFILE'] = "
                  "env['MS_NATIVE_MEMORY_COPY_PROFILE']")
LAUNCHER_LINES = (("argument", ARGUMENT), ("profile argument", PROFILE_ARGUMENT),
                  ("build guard", GUARD), ("profile guard", PROFILE_GUARD), ("set", SET),
                  ("profile set", PROFILE_SET), ("record", RECORD), ("profile record", PROFILE_RECORD))
LAUNCHER_MUTANTS = {
    "no-argument": (ARGUMENT, "    # removed\n"),
    "argument-default-one": ("'--native-memory-copy',choices=('0','1'),default='0',",
                             "'--native-memory-copy',choices=('0','1'),default='1',"),
    "argument-with-other-values": ("'--native-memory-copy',choices=('0','1'),",
                                   "'--native-memory-copy',choices=('0','1','auto'),"),
    "no-profile-argument": (PROFILE_ARGUMENT, "    # removed\n"),
    "no-build-guard": (GUARD, "    pass"),
    "guard-off": (GUARD, GUARD.replace("    if args.native_memory_copy != '0':", "    if False:")),
    "guard-other-flag": (GUARD, GUARD.replace("identity.get('memory_copy')",
                                              "identity.get('havok_threads')")),
    "guard-any-executable": (GUARD, GUARD.replace(
        " or identity.get('sha256') != admitted['exe_sha256']", "")),
    "no-profile-guard": (PROFILE_GUARD, "    pass"),
    "profile-guard-any-value": (PROFILE_GUARD, PROFILE_GUARD.replace(
        " and args.native_memory_copy != '1'", "")),
    "no-set": (SET, ""),
    "set-inherited": (SET, "    env['MS_NATIVE_MEMORY_COPY']=os.environ.get('MS_NATIVE_MEMORY_COPY','0')"),
    "no-profile-set": (PROFILE_SET, ""),
    "profile-set-inherited": (PROFILE_SET,
                              "    env['MS_NATIVE_MEMORY_COPY_PROFILE']=os.environ.get("
                              "'MS_NATIVE_MEMORY_COPY_PROFILE','0')"),
    "no-record": (RECORD, ""),
    "record-constant": (RECORD, "    record['environment']['MS_NATIVE_MEMORY_COPY'] = '0'"),
    "no-profile-record": (PROFILE_RECORD, ""),
    "profile-record-constant": (PROFILE_RECORD,
                                "    record['environment']['MS_NATIVE_MEMORY_COPY_PROFILE'] = '0'"),
}


def audit_launcher(text):
    """Each launcher line occurs once. The order is argument, guard, set, record."""
    places = []
    for name, line in LAUNCHER_LINES:
        assert text.count(line) == 1, f"launcher: {name} occurs {text.count(line)} times"
        places.append(text.index(line))
    assert places == sorted(places), "launcher: wrong order"


# 2. Registration lines.
CMAKE_OPTION = 'option(PORT_NATIVE_MEMORY_COPY "Bind the native copy of the lifted memcpy" OFF)'
CMAKE_SKIP = " AND NOT PORT_NATIVE_MEMORY_COPY"
CMAKE_BINDING_OPTION = "        list(APPEND binding_options --native-memory-copy)"
CMAKE_SOURCE = ('        list(APPEND baseline_sources '
                '"${MOTORSTORM_NATIVE_SOURCE_DIR}/memory_copy.cpp")')
BUILD_OPTION = "b.add_argument('--native-memory-copy',action='store_true'"
BUILD_REQUEST = ("memory_copy = args.native_memory_copy and "
                 "hashlib.sha256(c['elf'].read_bytes()).hexdigest() == PRODUCTION.elf_sha256")
BUILD_DEFINE = "f'-DPORT_NATIVE_MEMORY_COPY={\"ON\" if memory_copy else \"OFF\"}',"
BUILD_FLAG = "identity['memory_copy']=memory_copy"
BUILD_RECORD = "or args.capture_jobs or memory_copy or frame_time:"
CONTRACT = ("MEMCPY = Contract(PRODUCTION.elf_sha256,\n"
            f"    '{BODY_SHA256}',\n"
            f"    '{SYMBOL}', '{ORIGINAL}', '{NATIVE}')")
KNOWN = "MENU_VIDEO, MEMCPY, FW_MEMCPY, MENU_LANGUAGE, HAVOK_THREADS)"
SCRIPT_OPTION = "parser.add_argument('--native-memory-copy', action='store_true')"
SCRIPT_SELECT = "        selected.extend((MEMCPY, FW_MEMCPY))"
HOOK_ORIGINAL = f"void {ORIGINAL}(ppu_context*);"
HOOK_ENTRY = f"void {NATIVE}(ppu_context* context) {{"
FW_CONTRACT = ("FW_MEMCPY = Contract(PRODUCTION.elf_sha256,\n"
               f"    '{FW_BODY_SHA256}',\n"
               f"    '{FW_SYMBOL}', '{FW_ORIGINAL}', '{FW_NATIVE}')")
HOOK_FW_ORIGINAL = f"void {FW_ORIGINAL}(ppu_context*);"
HOOK_FW_ENTRY = f"void {FW_NATIVE}(ppu_context* context) {{"


def audit_registration(cmake, build, script, hook):
    """Each registration line occurs once. Both early returns of the CMake module know the option."""
    for name, text, line in (
        ("cmake option", cmake, CMAKE_OPTION),
        ("cmake binding option", cmake, CMAKE_BINDING_OPTION),
        ("cmake source", cmake, CMAKE_SOURCE),
        ("build option", build, BUILD_OPTION),
        ("build request", build, BUILD_REQUEST),
        ("build define", build, BUILD_DEFINE),
        ("build flag", build, BUILD_FLAG),
        ("build record", build, BUILD_RECORD),
        ("binding contract", script, CONTRACT),
        ("binding known list", script, KNOWN),
        ("binding option", script, SCRIPT_OPTION),
        ("binding select", script, SCRIPT_SELECT),
        ("adapter original", hook, HOOK_ORIGINAL),
        ("adapter entry", hook, HOOK_ENTRY),
        ("fw binding contract", script, FW_CONTRACT),
        ("adapter fw original", hook, HOOK_FW_ORIGINAL),
        ("adapter fw entry", hook, HOOK_FW_ENTRY),
    ):
        assert text.count(line) == 1, f"{name} occurs {text.count(line)} times"
    assert cmake.count(CMAKE_SKIP) == 2, f"cmake early returns: {cmake.count(CMAKE_SKIP)}"
    contract = binding.MEMCPY
    assert (contract.elf_sha256, contract.body_sha256, contract.symbol, contract.original,
            contract.native) == (binding.PRODUCTION.elf_sha256, BODY_SHA256, SYMBOL, ORIGINAL, NATIVE)
    fw = binding.FW_MEMCPY
    assert (fw.elf_sha256, fw.body_sha256, fw.symbol, fw.original, fw.native) == (
        binding.PRODUCTION.elf_sha256, FW_BODY_SHA256, FW_SYMBOL, FW_ORIGINAL, FW_NATIVE)


def changed(text, replacements):
    """Apply each (before, after) pair. Each text must occur once."""
    for before, after in replacements:
        assert text.count(before) == 1, f"{before!r} occurs {text.count(before)} times"
        text = text.replace(before, after)
    return text


def rejects(texts, audit, mutants):
    """Each mutant must fail the audit. The function returns the names of the rejected mutants."""
    names = []
    for name, key, *replacements in mutants:
        mutant = dict(texts)
        mutant[key] = changed(texts[key], replacements)
        assert mutant[key] != texts[key], name
        try:
            audit(mutant)
        except AssertionError:
            names.append(name)
        else:
            raise AssertionError(f"mutant survived: {name}")
    return names


# The two early returns of the module. Each names every port option, so the
# chains grow whenever a port is added; they are the only two occurrences of
# CMAKE_SKIP, which is what the audit counts.
CHAIN_BIND = ("NOT PORT_NATIVE_WORLD_TRANSFORMS"
              " AND NOT PORT_NATIVE_JOB_WAIT AND NOT PORT_NATIVE_VISIBILITY"
              " AND NOT PORT_NATIVE_PCM_CUBIC AND NOT PORT_NATIVE_PARTICLE_RANDOM"
              " AND NOT PORT_NATIVE_PARTICLE_COLLISIONS AND NOT PORT_NATIVE_VEHICLE_UPDATE"
              " AND NOT PORT_NATIVE_PARTICLE_KERNEL AND NOT PORT_NATIVE_PVS"
              " AND NOT PORT_DEFORMATION_DEPTH_OBSERVER AND NOT PORT_QUEUE_CALL_OBSERVATION"
              " AND NOT PORT_NATIVE_MENU_BOOT AND NOT PORT_HAVOK_THREADS"
              " AND NOT PORT_NATIVE_VISIBILITY_BATCH AND NOT PORT_NATIVE_MEMORY_COPY"
              " AND NOT PORT_NATIVE_FRAME_TIME AND NOT PORT_NATIVE_BIND_AUTO)")
CHAIN_CONFIGURE = ("NOT PORT_NATIVE_WORLD_TRANSFORMS"
                   " AND NOT PORT_NATIVE_COMPRESSOR_BLOCK AND NOT PORT_NATIVE_JOB_WAIT"
                   " AND NOT PORT_NATIVE_VISIBILITY AND NOT PORT_NATIVE_PARTICLE_THRESHOLDS"
                   " AND NOT PORT_NATIVE_PCM_CUBIC AND NOT PORT_NATIVE_VEHICLE_UPDATE"
                   " AND NOT PORT_NATIVE_PARTICLE_KERNEL AND NOT PORT_NATIVE_PVS"
                   " AND NOT PORT_DEFORMATION_DEPTH_OBSERVER AND NOT PORT_QUEUE_CALL_OBSERVATION"
                   " AND NOT PORT_NATIVE_MENU_BOOT AND NOT PORT_HAVOK_THREADS AND NOT PORT_NATIVE_MEMORY_COPY"
                   " AND NOT PORT_NATIVE_FRAME_TIME AND NOT PORT_NATIVE_BIND_AUTO)")

REGISTRATION_MUTANTS = (
    ("cmake option default on", "cmake", (CMAKE_OPTION, CMAKE_OPTION.replace(" OFF)", " ON)"))),
    ("cmake bind step skips the option", "cmake",
     (CHAIN_BIND, CHAIN_BIND.replace(CMAKE_SKIP, ""))),
    ("cmake configure step skips the option", "cmake",
     (CHAIN_CONFIGURE, CHAIN_CONFIGURE.replace(CMAKE_SKIP, ""))),
    ("cmake without binding option", "cmake", (CMAKE_BINDING_OPTION, "")),
    ("cmake without source", "cmake", (CMAKE_SOURCE, "")),
    ("build without option", "build", (BUILD_OPTION, "b.add_argument('--native-copy',action='store_true'")),
    ("build binds any ELF", "build", (BUILD_REQUEST, "memory_copy = args.native_memory_copy")),
    ("build without define", "build", (BUILD_DEFINE, "")),
    ("build without identity flag", "build", (BUILD_FLAG, "")),
    ("build without binding record", "build", (BUILD_RECORD, "or args.capture_jobs:")),
    ("binding of another function", "script", (CONTRACT, CONTRACT.replace(SYMBOL, "func_00C1F8F0"))),
    ("binding of another body", "script", (CONTRACT, CONTRACT.replace(BODY_SHA256, "0" * 64))),
    ("binding with another original", "script", (CONTRACT, CONTRACT.replace(ORIGINAL, "game_original_copy"))),
    ("binding with another entry", "script", (CONTRACT, CONTRACT.replace(NATIVE, "motorstorm_copy"))),
    ("binding not known", "script", (KNOWN, "MENU_VIDEO, MENU_LANGUAGE, HAVOK_THREADS)")),
    ("binding without option", "script", (SCRIPT_OPTION, "")),
    ("binding never selected", "script", (SCRIPT_SELECT, "")),
    ("adapter without original", "hook", (HOOK_ORIGINAL, "")),
    ("adapter with another entry", "hook", (HOOK_ENTRY, "void motorstorm_copy(ppu_context* context) {")),
    ("fw binding of another function", "script",
     (FW_CONTRACT, FW_CONTRACT.replace(FW_SYMBOL, "func_00C7C720"))),
    ("fw binding of another body", "script", (FW_CONTRACT, FW_CONTRACT.replace(FW_BODY_SHA256, "0" * 64))),
    ("fw binding with another original", "script",
     (FW_CONTRACT, FW_CONTRACT.replace(FW_ORIGINAL, "game_original_fw_copy"))),
    ("fw binding with another entry", "script",
     (FW_CONTRACT, FW_CONTRACT.replace(FW_NATIVE, "motorstorm_fw_copy"))),
    ("fw binding not known", "script", (KNOWN, KNOWN.replace("MEMCPY, FW_MEMCPY,", "MEMCPY,"))),
    ("fw binding never selected", "script", (SCRIPT_SELECT, "        selected.append(MEMCPY)")),
    ("fw adapter without original", "hook", (HOOK_FW_ORIGINAL, "")),
    ("fw adapter with another entry", "hook",
     (HOOK_FW_ENTRY, "void motorstorm_fw_copy(ppu_context* context) {")),
)

# 3. The adapter with the fixture.
# Each mutant changes one rule of the adapter. A rewrite keeps the code free of
# constant conditions, so each mutant builds on each compiler.
ADAPTER_MUTANTS = {
    # The admission of the two ranges.
    "overlap in host memory ignored": [
        ("            if (reason == Reject::None && overlaps(from, to)) reason = Reject::Other;\n", "")],
    "store range may change the page answer": [
        ("            if (shift != rule && page != first) return Reject::Other;\n", "")],
    "page answer test on the source": [("        if (store && allow_alias) {", "        if (allow_alias) {")],
    "no destination wrap test": [
        ("static_cast<std::uint64_t>(dst) + length <= 0x100000000ull",
         "static_cast<std::uint64_t>(dst) + (length & 0xFFull) <= 0x100000000ull")],
    "no source wrap test": [
        ("static_cast<std::uint64_t>(src) + length <= 0x100000000ull",
         "static_cast<std::uint64_t>(src) + (length & 0xFFull) <= 0x100000000ull")],
    "page test skipped": [
        ("        if ((ppu_fm_kind[page] & refused) | (ppu_fm_kind[host_page] & refused)) return Reject::Other;",
         "        if (((ppu_fm_kind[page] & refused) | (ppu_fm_kind[host_page] & refused)) && n == 0)"
         " return Reject::Other;")],
    "first page only": [
        ("    const std::uint64_t last = (static_cast<std::uint64_t>(ea) + n - 1) >> PPU_FM_PAGE_SHIFT;",
         "    const std::uint64_t last = ea >> PPU_FM_PAGE_SHIFT;")],
    "diagnostic route ignored": [
        ("    if (ppu_fm_slow || ppu_fm_spin_det) return Reject::Other;",
         "    if (ppu_fm_slow && ppu_fm_spin_det) return Reject::Other;")],
    "bounds ignored": [
        ("    if (ppu_vm_size && static_cast<std::uint64_t>(host) + length > ppu_vm_size) return Reject::Other;",
         "    if (ppu_vm_size && static_cast<std::uint64_t>(host) + length > ppu_vm_size * 2u)"
         " return Reject::Other;")],
    # The LV1 alias window: the page answer gives the host address of each run.
    "alias-ignored": [
        ("        const std::uint32_t host = static_cast<std::uint32_t>(low - shift);",
         "        const std::uint32_t host = static_cast<std::uint32_t>(low);")],
    "mixed-copied": [
        ("            if (answer == PPU_FM_ALIAS_MIXED) return Reject::AliasMixed;\n", ""),
        ("            } else if (answer != PPU_FM_ALIAS_IDENTITY) {",
         "            } else if (answer != PPU_FM_ALIAS_IDENTITY && answer != PPU_FM_ALIAS_MIXED) {")],
    "window-reject-restored": [
        ("    if (ppu_fm_slow || ppu_fm_spin_det) return Reject::Other;",
         "    if (ppu_fm_slow || ppu_fm_spin_det) return Reject::Other;\n"
         "    if (ea < 0x50000000u && static_cast<std::uint64_t>(ea) + n > 0x45000000u) return Reject::Other;")],
    "segment-split-dropped": [
        ("        if (count && items[count - 1].host + items[count - 1].length == host) {",
         "        if (count) {")],
    "fw alias admitted": [
        ("            reason = resolve(in, len, false, false, from);\n"
         "            if (reason == Reject::None) reason = resolve(out, len, true, false, to);",
         "            reason = resolve(in, len, false, true, from);\n"
         "            if (reason == Reject::None) reason = resolve(out, len, true, true, to);")],
    # The read sync. PPU_FM4 makes no call.
    "sync-called": [
        ("            if (reason == Reject::None) copy_segments(from, to, len);\n"
         "        }\n"
         "    }\n"
         "    if (reason == Reject::None) {\n"
         "        context->gpr[3] = dst;",
         "            vm_cpu_read_sync(src, len);\n"
         "            if (reason == Reject::None) copy_segments(from, to, len);\n"
         "        }\n"
         "    }\n"
         "    if (reason == Reject::None) {\n"
         "        context->gpr[3] = dst;")],
    "fw-sync-called": [
        ("            if (reason == Reject::None) copy_segments(from, to, len);\n"
         "        }\n"
         "    }\n"
         "    if (reason == Reject::None) {\n"
         "        if (count) {",
         "            vm_cpu_read_sync(in, len);\n"
         "            if (reason == Reject::None) copy_segments(from, to, len);\n"
         "        }\n"
         "    }\n"
         "    if (reason == Reject::None) {\n"
         "        if (count) {")],
    "sync-page-ignored": [
        ("        if (vm_read_sync_any && (vm_read_sync_page(static_cast<unsigned>(page))\n"
         "                                || vm_read_sync_page(host_page))) return Reject::SyncPage;",
         "        if (vm_read_sync_any && (vm_read_sync_page(static_cast<unsigned>(page))\n"
         "                                || vm_read_sync_page(host_page)) && n == 0) return Reject::SyncPage;")],
    # The copy of the segments.
    "copy length short by one": [
        ("            static_cast<size_t>(length));", "            static_cast<size_t>(length - 1));")],
    "copy length long by one": [
        ("            static_cast<size_t>(length));", "            static_cast<size_t>(length + 1));")],
    # The counters and the report line.
    "result is the source": [("        context->gpr[3] = dst;", "        context->gpr[3] = src;")],
    "native copy not counted": [
        ("        context->gpr[3] = dst;\n        State::count(current.copies);\n        return;\n    }\n"
         "    State::count_fallback(reason);\n    game_original_memcpy(context);",
         "        context->gpr[3] = dst;\n        return;\n    }\n"
         "    State::count_fallback(reason);\n    game_original_memcpy(context);")],
    "fallback counted as native": [
        ("    State::count_fallback(reason);\n    game_original_memcpy(context);",
         "    State::count(current.copies);\n    game_original_memcpy(context);")],
    "original not called": [("    game_original_memcpy(context);", "    (void)context;")],
    "zero count falls back": [
        ("        if (length == 0) {\n            reason = Reject::None;",
         "        if (length == 0) {\n            reason = Reject::Other;")],
    "copy without the switch": [
        ("    if (current.enabled && length <= 0xFFFFFFFFull) {", "    if (length <= 0xFFFFFFFFull) {")],
    "other variable": [('std::getenv("MS_NATIVE_MEMORY_COPY")', 'std::getenv("MS_NATIVE_MEMORY_COPY_MODE")')],
    "invalid switch accepted": [("        if (mode && std::strcmp(mode, \"0\") && std::strcmp(mode, \"1\"))",
                                 "        if (mode && !std::strcmp(mode, \"\"))")],
    "invalid profile accepted": [
        ("        if (profiling && std::strcmp(profiling, \"0\") && std::strcmp(profiling, \"1\"))",
         "        if (profiling && !std::strcmp(profiling, \"\"))")],
    "profile always on": [("        profile = profiling && !std::strcmp(profiling, \"1\");", "        profile = true;")],
    "profile never on": [("        profile = profiling && !std::strcmp(profiling, \"1\");", "        profile = false;")],
    "enabled line on stdout": [('std::fprintf(stderr, "[native-memory-copy] enabled=%d profile=%d\\n"',
                                'std::fprintf(stdout, "[native-memory-copy] enabled=%d profile=%d\\n"')],
    "no enabled line": [
        ('        std::fprintf(stderr, "[native-memory-copy] enabled=%d profile=%d\\n", '
         'enabled ? 1 : 0, profile ? 1 : 0);\n', "")],
    "no exit line": [("        std::atexit(report);\n", "")],
    # The report line of the count. A bounded run ends with a terminate.
    "no report line in the count": [
        ("        if (first_of_period(counter.fetch_add(1, std::memory_order_relaxed))) report();",
         "        counter.fetch_add(1, std::memory_order_relaxed);")],
    "report line for each call": [
        ("static bool first_of_period(std::uint64_t count) { return (count & (report_period - 1)) == 0; }",
         "static bool first_of_period(std::uint64_t count) { return (count & (report_period - 1)) == 0 || count > 0; }")],
    "report period 2^22": [("report_period = 1ull << 20;", "report_period = 1ull << 22;")],
    "no report line for the lifted function": [
        ("        bool line = first_of_period(current.fallbacks.fetch_add(1, std::memory_order_relaxed));",
         "        bool line = false;\n        current.fallbacks.fetch_add(1, std::memory_order_relaxed);")],
    "alias mixed report line dropped": [
        ("            line |= first_of_period(current.alias_mixed.fetch_add(1, std::memory_order_relaxed));",
         "            current.alias_mixed.fetch_add(1, std::memory_order_relaxed);")],
    "alias mixed count dropped": [
        ("            line |= first_of_period(current.alias_mixed.fetch_add(1, std::memory_order_relaxed));",
         "            (void)0;")],
    "sync page report line dropped": [
        ("            line |= first_of_period(current.sync_page.fetch_add(1, std::memory_order_relaxed));",
         "            current.sync_page.fetch_add(1, std::memory_order_relaxed);")],
    "sync page count dropped": [
        ("            line |= first_of_period(current.sync_page.fetch_add(1, std::memory_order_relaxed));",
         "            (void)0;")],
    "reason counts swapped": [
        ("        if (reason == Reject::AliasMixed)\n"
         "            line |= first_of_period(current.alias_mixed.fetch_add(1, std::memory_order_relaxed));\n"
         "        else if (reason == Reject::SyncPage)\n"
         "            line |= first_of_period(current.sync_page.fetch_add(1, std::memory_order_relaxed));",
         "        if (reason == Reject::SyncPage)\n"
         "            line |= first_of_period(current.alias_mixed.fetch_add(1, std::memory_order_relaxed));\n"
         "        else if (reason == Reject::AliasMixed)\n"
         "            line |= first_of_period(current.sync_page.fetch_add(1, std::memory_order_relaxed));")],
    "exit line on stdout": [
        ('        std::fprintf(stderr,\n'
         '            "[native-memory-copy] native=%llu reference=%llu alias_mixed=%llu sync_page=%llu\\n",',
         '        std::fprintf(stdout,\n'
         '            "[native-memory-copy] native=%llu reference=%llu alias_mixed=%llu sync_page=%llu\\n",')],
    "exit line swaps the counts": [
        ("            static_cast<unsigned long long>(state().copies.load()),\n"
         "            static_cast<unsigned long long>(state().fallbacks.load()),",
         "            static_cast<unsigned long long>(state().fallbacks.load()),\n"
         "            static_cast<unsigned long long>(state().copies.load()),")],
    # FwMemcpy: the rule of r3.
    "fw result without the block round": [
        ("context->gpr[3] = static_cast<std::uint32_t>(out + (count & ~15ull));",
         "context->gpr[3] = static_cast<std::uint32_t>(out + count);")],
    "fw result rounds up": [
        ("context->gpr[3] = static_cast<std::uint32_t>(out + (count & ~15ull));",
         "context->gpr[3] = static_cast<std::uint32_t>(out + ((count + 15ull) & ~15ull));")],
    "fw result keeps the upper bits": [
        ("context->gpr[3] = static_cast<std::uint32_t>(out + (count & ~15ull));",
         "context->gpr[3] = static_cast<std::uint32_t>(out + (count & ~15ull)) | "
         "(context->gpr[3] & 0xFFFFFFFF00000000ull);")],
    "fw result is the source": [
        ("context->gpr[3] = static_cast<std::uint32_t>(out + (count & ~15ull));",
         "context->gpr[3] = static_cast<std::uint32_t>(in + (count & ~15ull));")],
    # FwMemcpy: the count of zero.
    "fw zero count changes the result": [
        ("            context->gpr[3] = static_cast<std::uint32_t>(out + (count & ~15ull));\n        }\n",
         "            context->gpr[3] = static_cast<std::uint32_t>(out + (count & ~15ull));\n        }\n"
         "        if (!count) context->gpr[3] = out;\n")],
    "fw zero count copies one byte": [
        ("    const std::uint64_t count = context->gpr[5];", "    const std::uint64_t count = context->gpr[5] | 1ull;")],
    "fw zero count falls back": [
        ("        if (count == 0) {\n            reason = Reject::None;",
         "        if (count == 0) {\n            reason = Reject::Other;")],
    # FwMemcpy: the admission rule.
    "fw no destination wrap test": [
        ("static_cast<std::uint64_t>(out) + count <= 0x100000000ull",
         "static_cast<std::uint64_t>(out) + (count & 0xFFull) <= 0x100000000ull")],
    "fw no source wrap test": [
        ("static_cast<std::uint64_t>(in) + count <= 0x100000000ull",
         "static_cast<std::uint64_t>(in) + (count & 0xFFull) <= 0x100000000ull")],
    "fw source pages not tested": [
        ("            reason = resolve(in, len, false, false, from);\n",
         "            reason = resolve(in, 1u, false, false, from);\n")],
    "fw destination pages not tested": [
        ("            if (reason == Reject::None) reason = resolve(out, len, true, false, to);",
         "            if (reason == Reject::None) reason = resolve(out, 1u, true, false, to);")],
    "fw copy without the switch": [
        ("    if (current.enabled && count <= 0xFFFFFFFFull) {", "    if (count <= 0xFFFFFFFFull) {")],
    # FwMemcpy: the counters and the fallback.
    "fw native copy not counted": [
        ("        State::count(current.copies);\n        return;\n    }\n"
         "    State::count_fallback(reason);\n    game_original_fw_memcpy(context);",
         "        return;\n    }\n    State::count_fallback(reason);\n    game_original_fw_memcpy(context);")],
    "fw fallback counted as native": [
        ("    State::count_fallback(reason);\n    game_original_fw_memcpy(context);",
         "    State::count(current.copies);\n    game_original_fw_memcpy(context);")],
    "fw original not called": [("    game_original_fw_memcpy(context);", "    (void)context;")],
}
# The build without PPU_FM4. The reserved store line and the call of
# vm_cpu_read_sync exist only there. The four mutants of the alias window
# must fail in the two builds.
LEGACY_ADAPTER_MUTANTS = {
    "alias-ignored": ADAPTER_MUTANTS["alias-ignored"],
    "mixed-copied": ADAPTER_MUTANTS["mixed-copied"],
    "window-reject-restored": ADAPTER_MUTANTS["window-reject-restored"],
    "segment-split-dropped": ADAPTER_MUTANTS["segment-split-dropped"],
    "store range may change the page answer": ADAPTER_MUTANTS["store range may change the page answer"],
    "overlap in host memory ignored": ADAPTER_MUTANTS["overlap in host memory ignored"],
    "fw alias admitted": ADAPTER_MUTANTS["fw alias admitted"],
    "page test skipped": [
        ("        if (!window && ppu_fm_kind[page]) return Reject::Other;",
         "        if (!window && ppu_fm_kind[page] && n == 0) return Reject::Other;")],
    "window kind test added": [
        ("        if (!window && ppu_fm_kind[page]) return Reject::Other;",
         "        if (ppu_fm_kind[page]) return Reject::Other;")],
    "store test off": [
        ("            if (reason == Reject::None) reason = resolve(dst, len, true, true, to);",
         "            if (reason == Reject::None) reason = resolve(dst, len, false, true, to);")],
    "reserved line ignored": [("        if (store && g_spu_coh_armed)", "    if (store && g_spu_coh_armed && n == 0)")],
    "reserved line on the source": [("        if (store && g_spu_coh_armed)", "        if (g_spu_coh_armed)")],
    "last line skipped": [
        ("                    end = (static_cast<std::uint64_t>(host) + length - 1) >> PPU_FM_COH_LINE_SHIFT;",
         "                    end = host >> PPU_FM_COH_LINE_SHIFT;")],
    "fw store test off": [
        ("            if (reason == Reject::None) reason = resolve(out, len, true, false, to);\n",
         "            if (reason == Reject::None) reason = resolve(out, len, false, false, to);\n")],
    "no read sync": [("        vm_cpu_read_sync(from.items[i].host, from.items[i].length);", "        (void)i;")],
    "read sync of the destination": [
        ("    for (std::size_t i = 0; i < from.count; ++i)\n"
         "        vm_cpu_read_sync(from.items[i].host, from.items[i].length);",
         "    for (std::size_t i = 0; i < to.count; ++i)\n"
         "        vm_cpu_read_sync(to.items[i].host, to.items[i].length);")],
    "read sync without the count": [("vm_cpu_read_sync(from.items[i].host, from.items[i].length);",
                                     "vm_cpu_read_sync(from.items[i].host, 0u);")],
}
BUILDS = (
    # name: (adapter mutants, defines after the fixture define)
    ("default", ADAPTER_MUTANTS, ()),
    ("legacy", LEGACY_ADAPTER_MUTANTS, ("PPU_FM4=0",)),
)

HEADER_LINE = "[native-memory-copy] enabled=%d profile=%d\n"
EXIT_LINE = "[native-memory-copy] native=%d reference=%d alias_mixed=%d sync_page=%d\n"
PERIOD = 1 << 20  # counted calls of one counter between two lines of the count
PERIOD_LINE = re.compile(
    r"^\[native-memory-copy\] native=(\d+) reference=(\d+) alias_mixed=(\d+) sync_page=(\d+)\n$")
RUNS = {
    # name: (fixture mode, environment, exit code of the fixture, message of the exception)
    "switch unset": ("native", {}, 0, None),
    "switch text 1": ("native", {VARIABLE: "1"}, 0, None),
    "switch text 0": ("reference", {VARIABLE: "0"}, 0, None),
    "profile with the switch on": ("native", {VARIABLE: "1", PROFILE_VARIABLE: "1"}, 0, None),
    "profile with the switch off": ("reference", {VARIABLE: "0", PROFILE_VARIABLE: "1"}, 0, None),
    "profile text 0": ("native", {VARIABLE: "1", PROFILE_VARIABLE: "0"}, 0, None),
    "report period": ("period", {VARIABLE: "1", PROFILE_VARIABLE: "1"}, 0, None),
    # Negative controls. The fixture must report each wrong route.
    "switch off rejects the native mode": ("native", {VARIABLE: "0"}, 1, None),
    "switch on rejects the reference mode": ("reference", {VARIABLE: "1"}, 1, None),
}
for value in ("2", "-1", "abc", "", "0x1", "1.0", "01"):
    RUNS[f"reject switch text {value or 'empty'}"] = (
        "switch", {VARIABLE: value, PROFILE_VARIABLE: "1"}, 0, MESSAGE)
for value in ("2", "-1", "abc", "", "1 ", "01"):
    RUNS[f"reject profile text {value or 'empty'}"] = (
        "switch", {VARIABLE: "1", PROFILE_VARIABLE: value}, 0, PROFILE_MESSAGE)


def wrong(mode, values, code, message, run):
    """Return an empty string when the run is correct. Else return the reason."""
    if run.returncode != code:
        return f"exit code {run.returncode}, expected {code}"
    if mode == "switch":
        expected = f"message={message}\n"
        return "" if (run.stdout, run.stderr) == (expected, "") else f"{run.stdout!r} {run.stderr!r}"
    if mode == "period":
        # 1048578 counted calls: one line at the first, one at count PERIOD + 1, one at exit.
        expected = HEADER_LINE % (1, 1)
        expected += "".join(EXIT_LINE % (count, 0, 0, 0) for count in (1, PERIOD + 1, PERIOD + 2))
        return "" if (run.stdout, run.stderr) == ("", expected) else f"{run.stdout!r} {run.stderr!r}"
    summary = re.search(
        r"^native=(\d+) reference=(\d+) alias_mixed=(\d+) sync_page=(\d+) eligible=(\d+) failed=(\d+)\n$",
        run.stdout, re.M)
    if not summary:
        return f"no summary line: {run.stdout[-200:]!r}"
    native, reference, alias_mixed, sync_page, eligible, failures = map(int, summary.groups())
    # A negative control fails each case of the wrong route and no other case.
    expected_failures = eligible if code else 0
    if failures != expected_failures or (code and "FAIL " not in run.stdout):
        return f"{failures} failures, expected {expected_failures}"
    enabled = int(values.get(VARIABLE, "1") != "0")
    profile = int(values.get(PROFILE_VARIABLE, "0") == "1")
    expected = HEADER_LINE % (enabled, profile)
    if not profile:
        expected += EXIT_LINE % (0, 0, 0, 0)
        return "" if run.stderr == expected else f"stderr {run.stderr!r}, expected {expected!r}"
    # With the profile on, each counter writes a line at its first counted call.
    # The cases stay below the period, so no later line comes from the count.
    # The line at exit holds the final counts, so each line must be the first
    # counted call of one counter or of more than one counter, and each counter
    # must write that line.
    counts = [PERIOD_LINE.match(line) for line in run.stderr.splitlines(True)[1:]]
    if not counts or any(item is None for item in counts):
        return f"lines of the count {run.stderr!r}"
    counts = [tuple(int(item.group(i)) for i in range(1, 5)) for item in counts]
    final = (native, reference, alias_mixed, sync_page)
    if counts[-1] != final:
        return f"last line {counts[-1]}, expected {final}"
    lines = counts[:-1]
    previous = (0, 0, 0, 0)
    seen = [False, False, False, False]
    for line in lines:
        if any(c < p or c > f for c, p, f in zip(line, previous, final)):
            return f"count line out of order {line!r}"
        started = [i for i, (p, c) in enumerate(zip(previous, line)) if p == 0 and c == 1]
        if not started:
            return f"line without a first counted call {line!r}"
        for i in started:
            seen[i] = True
        previous = line
    for counter, (count, printed) in enumerate(zip(final, seen)):
        if count and not printed:
            return f"counter {counter} wrote no line at its first counted call: {lines!r}"
    return ""


def failing_cases(exe, environment):
    """Return "name: reason" for each run that fails."""
    failed = []
    for name, (mode, values, code, message) in RUNS.items():
        child = dict(environment)
        for key in (VARIABLE, PROFILE_VARIABLE):
            child.pop(key, None)
        child.update(values)
        run = subprocess.run([str(exe), mode], env=child, capture_output=True, text=True, timeout=120)
        reason = wrong(mode, values, code, message, run)
        if reason:
            failed.append(f"{name}: {reason}")
    return failed


def toolchain():
    """The compiler is MV_CLANG, then CXX, then clang-cl (c++) of the PATH."""
    environment = os.environ.copy()
    for key in (VARIABLE, PROFILE_VARIABLE):
        environment.pop(key, None)
    compiler = (environment.get("MV_CLANG") or environment.get("CXX")
                or shutil.which("clang-cl" if os.name == "nt" else "c++"))
    if not compiler:
        raise SystemExit("Set MV_CLANG or CXX to the native compiler")
    name = Path(compiler).name.lower()
    return environment, compiler, name in {"cl", "cl.exe", "clang-cl", "clang-cl.exe"}


def compile_command(compiler, msvc, work, exe, include, sources, syntax_only, defines=()):
    if msvc:
        command = [compiler, "/nologo", "/std:c++17", "/O2", "/EHsc", "/D_CRT_SECURE_NO_WARNINGS"]
        command += ["/Zs"] if syntax_only else [f"/Fo{work}{os.sep}", f"/Fe:{exe}"]
    else:
        command = [compiler, "-std=c++17", "-O2"]
        command += ["-fsyntax-only"] if syntax_only else ["-o", str(exe)]
    for define in defines:
        command += [f"/D{define}"] if msvc else [f"-D{define}"]
    for directory in include:
        command += [f"/I{directory}"] if msvc else ["-I", str(directory)]
    return [*command, *map(str, sources)]


# 4. Lifted trees.
def lifted_trees(argument):
    if argument:
        return [argument.resolve()]
    return sorted(path.parent for path in (ROOT / "build/generated").glob("*/ppu/ppu_recomp.h"))


# Each binding: the contract, the lifted name, the reference name and the entry.
BINDINGS = ((binding.MEMCPY, SYMBOL, ORIGINAL, NATIVE),
            (binding.FW_MEMCPY, FW_SYMBOL, FW_ORIGINAL, FW_NATIVE))
REFUSED = "Reference body identity changed; verify it before binding"
# One mutant proves the refusal: the pin of FwMemcpy is the old lift. A tree
# that holds the reference body of FwMemcpy is then refused.
BODY_MUTANTS = (("pin of the old lift", {FW_SYMBOL: OLD_FW_BODY_SHA256}),)


def audit_tree(tree, pins=()):
    """Each binding: one unit of the tree defines the function and its body has
    the reference identity. The binding renames it and appends the entry. A
    binding with another lift of the function maps to None: the binding refuses
    that body. `lifts` gets 'old' for the old lift of FwMemcpy and 'other' for
    each other refused body. `pins` maps a lifted name to another body identity.
    The result is (units, lifts). Each maps each lifted name."""
    found = {symbol: [] for _, symbol, _, _ in BINDINGS}
    lifts = {symbol: "" for _, symbol, _, _ in BINDINGS}
    patterns = {symbol: re.compile(rb"\bvoid\s+" + symbol.encode()
                                   + rb"\s*\(\s*ppu_context\s*\*\s*ctx\s*\)\s*\{") for _, symbol, _, _ in BINDINGS}
    for path in sorted(tree.glob("*.c*")):
        source = path.read_bytes()
        for contract, symbol, original, native in BINDINGS:
            if not patterns[symbol].search(source):
                continue
            pinned = replace(contract, body_sha256=pins[symbol]) if symbol in pins else contract
            try:
                transformed = binding.transform(source, pinned)
            except ValueError as error:
                assert str(error) == REFUSED, error
                match, end = binding.definition(source, symbol)
                body = source[match.start():end].replace(b"\r\n", b"\n")
                lifts[symbol] = "old" if hashlib.sha256(body).hexdigest() == OLD_FW_BODY_SHA256 else "other"
                continue
            assert transformed.count(f"void {original}(ppu_context* ctx) {{".encode()) == 1, path
            assert transformed.count(
                f"void {symbol}(ppu_context* ctx) {{ {native}(ctx); }}".encode()) == 1, path
            found[symbol].append(path.name)
    units = {}
    for _, symbol, _, _ in BINDINGS:
        if lifts[symbol]:
            assert not found[symbol], f"{tree}: {symbol} is refused in one unit and bound in another"
            units[symbol] = None
            continue
        assert len(found[symbol]) == 1, f"{tree}: {len(found[symbol])} units define {symbol}"
        units[symbol] = found[symbol][0]
    return units, lifts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--generated", type=Path,
                        help="lifted tree, the directory that holds ppu_recomp.h")
    argument = parser.parse_args().generated
    out = ROOT / "build/self-tests/native-memory-copy"
    out.mkdir(parents=True, exist_ok=True)

    launcher = LAUNCHER.read_text(encoding="utf-8")
    audit_launcher(launcher)
    launcher_mutants = rejects({"launcher": launcher}, lambda t: audit_launcher(t["launcher"]),
                               [(name, "launcher", pair) for name, pair in LAUNCHER_MUTANTS.items()])

    texts = {"cmake": CMAKE.read_text(encoding="utf-8"), "build": BUILD.read_text(encoding="utf-8"),
             "script": SCRIPT.read_text(encoding="utf-8"), "hook": HOOK.read_text(encoding="utf-8")}
    audit_registration(texts["cmake"], texts["build"], texts["script"], texts["hook"])
    registration_mutants = rejects(
        texts, lambda t: audit_registration(t["cmake"], t["build"], t["script"], t["hook"]),
        REGISTRATION_MUTANTS)

    environment, compiler, msvc = toolchain()
    fixture = FIXTURES / "native_memory_copy.cpp"
    commands, hook_mutants = [], []
    for name, mutants, defines in BUILDS:
        exe = out / (f"fixture-{name}" + (".exe" if os.name == "nt" else ""))
        options = ("MOTORSTORM_MEMORY_COPY_FIXTURE",) + defines
        command = compile_command(compiler, msvc, out, exe, [FIXTURES], [HOOK, fixture], False, options)
        commands.append(command)
        built = subprocess.run(command, env=environment, capture_output=True, text=True)
        (out / f"{name}-build.log").write_text(built.stdout + built.stderr, encoding="utf-8")
        assert built.returncode == 0, built.stdout + built.stderr
        failed = failing_cases(exe, environment)
        assert failed == [], f"{name} build fails a run: {failed}"

        for mutant_name, replacements in mutants.items():
            mutant = out / "mutant.cpp"
            mutant.write_text(changed(texts["hook"], replacements), encoding="utf-8")
            built = subprocess.run(
                compile_command(compiler, msvc, out, exe, [FIXTURES], [mutant, fixture], False, options),
                env=environment, capture_output=True, text=True)
            assert built.returncode == 0, f"{mutant_name}: {built.stdout + built.stderr}"
            failed = failing_cases(exe, environment)
            assert failed, f"mutant survived: {mutant_name}"
            hook_mutants.append(mutant_name)

    trees = lifted_trees(argument)
    # A lifted tree holds the reference body of each binding, or another lift
    # that the binding refuses. A named tree must hold the reference body.
    audited = [audit_tree(tree) for tree in trees]
    bodies = [units for units, _ in audited]
    refused = [lift for _, lifts in audited for lift in lifts.values() if lift]
    old = sum(lift == "old" for lift in refused)
    assert not argument or not refused, "the named tree holds another lift of a bound function"
    complete = [tree for tree, units in zip(trees, bodies) if all(units.values())]
    # The tree that holds the two pinned bodies must be complete when it is present.
    assert (PINNED_TREE not in {tree.parent.name for tree in trees}
            or any(tree.parent.name == PINNED_TREE for tree in complete)), (
        f"{PINNED_TREE} does not hold the two pinned bodies")
    # One mutant proves the refusal: the pin of the old lift refuses the tree.
    body_mutants = []
    for tree in complete[:1]:
        for name, pins in BODY_MUTANTS:
            units, lifts = audit_tree(tree, pins)
            assert units[FW_SYMBOL] is None and lifts[FW_SYMBOL], f"mutant survived: {name}"
            body_mutants.append(name)
    for tree in trees:
        for defines in ((), ("PPU_FM4=0",)):
            checked = subprocess.run(
                compile_command(compiler, msvc, out, out / "syntax", [tree, VENDOR], [HOOK], True, defines),
                env=environment, capture_output=True, text=True)
            assert checked.returncode == 0, f"{tree} {defines}: {checked.stdout + checked.stderr}"

    (out / "result.json").write_text(json.dumps(dict(
        commands=commands,
        runs={name: [mode, values, code, message] for name, (mode, values, code, message) in RUNS.items()},
        launcher_mutants=launcher_mutants, registration_mutants=registration_mutants,
        adapter_mutants=hook_mutants, body_mutants=body_mutants, old_lifts=old,
        lifted_units=[str(tree / unit) for units, tree in zip(bodies, trees)
                      for unit in units.values() if unit]),
        indent=2), encoding="utf-8")
    lifted = (f"lifted bodies and real-header syntax passes in {len(trees)} tree(s)"
              if trees else "no lifted tree: body identity and real-header syntax passes not run")
    if refused:
        lifted += f"; the binding refuses another lift in {len(refused)} case(s), the old lift in {old}"
    lifted += f"; {len(body_mutants)} body mutant rejected" if body_mutants else ""
    print(f"PASS native memory copy: {len(RUNS)} runs in {len(BUILDS)} builds, "
          f"{len(LAUNCHER_MUTANTS)} launcher mutants, {len(REGISTRATION_MUTANTS)} registration mutants, "
          f"{len(ADAPTER_MUTANTS)} adapter mutants, {len(LEGACY_ADAPTER_MUTANTS)} adapter mutants "
          f"without PPU_FM4; {lifted}")


if __name__ == "__main__":
    main()
