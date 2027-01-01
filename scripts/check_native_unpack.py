"""Check the native unpacker of the game's files (MS_NATIVE_UNPACK, src/motorstorm/unpack.cpp and evo_pack.h)

An authored packer (scripts/packed_blocks.py) makes blocks with its own code tables: runs, far and near copies, small
groups, stored blocks, and damaged ones. They go through the hook in every mode. The bytes, the answer, the memory
beside the output and the registers must be right, and a block that the native code does not take must reach the
original. Each broken version must fail. The hook must be bound and built with the native frame time.
No game runs and no game file is read.

Run: python scripts/check_native_unpack.py
"""
import contextlib
import io
import os
from pathlib import Path
import random
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import native_game_binding as binding  # noqa: E402
import packed_blocks  # noqa: E402

SOURCES = {name: ROOT / "src/motorstorm" / name for name in ("unpack.cpp", "evo_pack.h")}
FIXTURES = ROOT / "scripts/fixtures"
SWITCH = "MS_NATIVE_UNPACK"
# The game gives the address of a block and not its length, so no version can see that these end too early.
UNKNOWABLE = ("half a header", "a stored block cut")
BROKEN = (  # file, original, replacement, mode that must fail
    ("evo_pack.h", "if (left_ < 9 && at_ < end_) bits |=", "if (left_ < 7 && at_ < end_) bits |=", "1"),
    ("evo_pack.h", "if (left_ < 1 && at_ + 1 < end_)", "if (left_ < 0 && at_ + 1 < end_)", "1"),
    ("evo_pack.h", "while (count > left_) { count -= left_; bits_ = byte(); left_ = 8; }", "while (count >= left_) { count -= left_; bits_ = byte(); left_ = 8; }", "1"),
    ("evo_pack.h", "(bits - 1 - k);", "k;", "1"),
    ("evo_pack.h", "slot += 1u << bits)", "slot += 2u << bits)", None),   # only slower
    ("evo_pack.h", "fast_[slot] = static_cast<std::uint16_t>(bits << 8 | symbol_[i]);", "fast_[slot] = static_cast<std::uint16_t>((bits + 1) << 8 | symbol_[i]);", "1"),
    ("evo_pack.h", "        std::memset(fast_, 0, sizeof fast_);\n", "", "1"),
    ("evo_pack.h", "bits <= kFast && code", "bits < kFast && code", None),   # only slower
    ("evo_pack.h", "if (last) code >>= last - bits;", "", "1"),
    ("evo_pack.h", "back >= 16 && want - done >= 16", "back >= 8 && want - done >= 16", "1"),
    ("evo_pack.h", "back >= 16 && want - done >= 16", "back >= 16", "1"),
    ("evo_pack.h", "length += 255; }", "length += 254; }", "1"),
    ("evo_pack.h", "if (!from || run > want - done) return 0;", "if (!from) return 0;", "1"),
    ("evo_pack.h", "if (back > done || length > want - done) return 0;", "if (back > done) return 0;", "1"),
    ("evo_pack.h", "return done == want && !in.bad() ? done : 0;", "return done;", "1"),
    ("evo_pack.h", "block[3] != 5", "block[3] > 9", "1"),
    ("unpack.cpp", "        context->gpr[3] = 1;\n        current.count(current.direct);\n        return;\n", "        context->gpr[3] = room;\n        return;\n", "1"),
    ("unpack.cpp", "&& plain(out, room, true)", "", "1"),
    ("unpack.cpp", "&& plain(block, evo_pack::kHeader + size, false)", "", "1"),
    ("unpack.cpp", "if (store && g_spu_coh_armed)", "if (store && 0)", "1"),
    ("unpack.cpp", "if (store && g_spu_coh_armed)", "if (g_spu_coh_armed)", "1"),
    ("unpack.cpp", "ppu_fm_slow || ", "", "1"),
    ("unpack.cpp", "ppu_fm_spin_det || ", "", "1"),
    ("unpack.cpp", "(ppu_vm_size && end > ppu_vm_size) || ", "", "1"),
    ("unpack.cpp", "end > ppu_vm_size", "end >= ppu_vm_size", "1"),
    ("unpack.cpp", "page <= (end - 1) >> PPU_FM_PAGE_SHIFT", "page <= end >> PPU_FM_PAGE_SHIFT", "1"),
    ("unpack.cpp", "            && (std::uint64_t(out) + room <= block || std::uint64_t(block) + evo_pack::kHeader + size <= out);\n", ";\n", "1"),
    ("unpack.cpp", "        if (direct) vm_cpu_read_sync(block, static_cast<std::uint32_t>(evo_pack::kHeader) + size);\n", "", "1"),
    ("unpack.cpp", "        game_original_unpack(context);\n        if (direct) {", "        game_original_unpack(context); context->gpr[3] = 1;\n        if (direct) {", "2"),
    ("unpack.cpp", "evo_pack::kHeader + size, bytes.data(), room) != 0;", "evo_pack::kHeader + size, current.mode == kDirect ? vm_base + out : bytes.data(), room) != 0;\n        if (current.mode == kDirect) bytes.assign(vm_base + out, vm_base + out + room);", "1"),   # a failed attempt leaves bytes
    ("unpack.cpp", "        std::memcpy(vm_base + out, bytes.data(), room);\n", "        std::memcpy(vm_base + out, bytes.data(), bytes.size());\n", "1"),
    ("unpack.cpp", "    if (current.mode != kOriginal) current.count(current.original);\n    game_original_unpack(context);\n", "    if (current.mode != kOriginal) current.count(current.original);\n", "1"),
    ("unpack.cpp", "mode = text ? static_cast<Mode>(text[0] - '0') : kOriginal;", "mode = text ? static_cast<Mode>(text[0] - '0') : kDirect;", "unset"),
)


def cases_of(rng):
    """The cases of the packer, repeats with every short period, and blocks that promise another size than they have."""
    yield from packed_blocks.block_cases(rng)
    noise = bytes(rng.randrange(256) for _ in range(900))
    for period in range(1, 34):
        data = noise[:50] + noise[100:100 + period] * (150 // period + 2) + noise[300:340]
        yield f"period of {period}", packed_blocks.pack(data), data
    for name, data in (("bytes", noise), ("a copy", noise[:90] + b"ab" * 200)):   # what the block ends with
        good = packed_blocks.pack(data)
        for more in (-300, -17, -16, -2, -1, 1, 2, 16):
            yield f"ends with {name}, promises {more:+d}", good[:4] + struct.pack(">I", len(data) + more) + good[8:], None


def check_connection():
    text, contract = SOURCES["unpack.cpp"].read_text(encoding="utf-8"), binding.UNPACK
    for part in (f"void {contract.original}(ppu_context*);", f"void {contract.native}(ppu_context* context) {{"):
        if text.count(part) != 1:
            raise SystemExit(f"unpack.cpp: {part!r} is missing")
    cmake = (ROOT / "src/motorstorm/native_world.cmake").read_text(encoding="utf-8")
    blocks = re.findall(r"^    if\((\w+)\)\n((?:        .*\n)+)    endif\(\)", cmake, re.M)
    if [option for option, lines in blocks if "/unpack.cpp" in lines] != ["PORT_NATIVE_FRAME_TIME"]:
        raise SystemExit("native_world.cmake: unpack.cpp is not built with PORT_NATIVE_FRAME_TIME alone")
    for option, wanted in (("--frame-time", True), ("--job-wait", False)):
        arguments = ["native_game_binding", "--generated", "g", "--output", "o", "--elf", "e", "--manifest", "m", option]
        quiet = contextlib.redirect_stdout(io.StringIO())
        with patch.object(sys, "argv", arguments), quiet, patch.object(binding, "prepare", return_value={"bindings": []}) as prepared:
            binding.main()
        if (contract in prepared.call_args.kwargs["contracts"]) != wanted:
            raise SystemExit(f"native_game_binding.py {option} must {'' if wanted else 'not '}bind {contract.symbol}")


def build(folder, texts, strict=True):
    """The program of the fixture with these two files. A warning is an error, but not in a broken version."""
    folder.mkdir()
    for name, text in texts.items():
        (folder / name).write_text(text, encoding="utf-8", newline="\n")
    shutil.copyfile(FIXTURES / "unpack_api.h", folder / "ppu_recomp.h")
    shutil.copyfile(FIXTURES / "unpack.cpp", folder / "fixture.cpp")
    name = os.environ.get("MV_CLANG") or os.environ.get("CXX") or shutil.which("clang-cl" if os.name == "nt" else "c++")
    if not name:
        raise SystemExit("no C++ compiler: set MV_CLANG or CXX")
    target = folder / "unpack.exe"
    if Path(name).name.lower() in {"cl", "cl.exe", "clang-cl", "clang-cl.exe"}:
        command = [name, "/nologo", "/std:c++17", "/O1", "/EHsc", *(["/W4", "/WX"] if strict else ["/w"]), "/D_CRT_SECURE_NO_WARNINGS",
                   "unpack.cpp", "fixture.cpp", f"/Fe{target}"]
    else:
        command = [name, "-std=c++17", "-O1", *(["-Wall", "-Wextra", "-Werror"] if strict else ["-w"]), "unpack.cpp", "fixture.cpp", "-o", str(target)]
    built = subprocess.run(command, cwd=folder, capture_output=True, text=True)
    if built.returncode:
        raise SystemExit(f"build failed\n{built.stdout}{built.stderr}")
    return target


def run(target, cases, mode):
    environment = {key: text for key, text in os.environ.items() if key != SWITCH}
    if mode != "unset":
        environment[SWITCH] = mode
    try:
        ran = subprocess.run([str(target), str(cases), mode], env=environment, capture_output=True, text=True, errors="replace", timeout=120)
    except subprocess.TimeoutExpired:
        return "too slow", ""
    return "" if ran.returncode == 0 else (ran.stdout + ran.stderr).strip() or f"exit {ran.returncode}", ran.stderr


def main():
    check_connection()
    texts = {name: path.read_text(encoding="utf-8") for name, path in SOURCES.items()}
    with tempfile.TemporaryDirectory(prefix="native-unpack-", ignore_cleanup_errors=True) as folder:
        folder = Path(folder)
        cases, count = folder / "cases.bin", 0
        with open(cases, "wb") as out:
            for name, block, data in cases_of(random.Random(701)):
                kind = 2 if data == "any" or name in UNKNOWABLE else 0 if data is None else 1
                data = b"" if kind != 1 else data
                out.write(name.encode()[:63].ljust(64, b"\0") + struct.pack("=III", len(block), len(data), kind) + block + data)
                count += 1
        good = build(folder / "good", texts)
        for mode in ("unset", "0", "1", "2"):
            failure, log = run(good, cases, mode)
            if failure:
                raise SystemExit(f"{SWITCH}={mode}:\n{failure}")
            if (mode == "2") != ("WRONG" in log):
                raise SystemExit(f"{SWITCH}={mode}: the comparison {'does not tell' if mode == '2' else 'tells'} a difference")
        for wrong in ("3", "on", "", "1x"):
            if "must be 0, 1 or 2" not in run(good, cases, wrong)[0] and not run(good, cases, wrong)[0]:
                raise SystemExit(f"{SWITCH}={wrong!r} is accepted")
        caught = 0
        for number, (file, old, new, mode) in enumerate(BROKEN):
            if texts[file].count(old) != 1:
                raise SystemExit(f"broken version {number}: {old!r} occurs {texts[file].count(old)} times")
            program = build(folder / f"broken{number}", {**texts, file: texts[file].replace(old, new)}, strict=False)
            failure = run(program, cases, mode or "1")[0]
            if bool(failure) != (mode is not None):
                raise SystemExit(f"broken version {number} ({old!r}): {failure or 'accepted'}")
            caught += mode is not None
    print(f"PASS native unpack: {count} blocks in 4 modes, {caught} broken versions fail")


if __name__ == "__main__":
    main()
