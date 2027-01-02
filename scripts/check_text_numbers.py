"""Check the direct reading of the numbers in the game's text files (MS_NATIVE_TEXT_NUMBERS, src/motorstorm/text_numbers.h)

Thousands of authored texts go through the hook in every mode. The right float comes from a model of the C++ library of
the title in this file: nine digits as an integer, scaled in single precision by powers of ten. The value, the place in
the buffer and the choice between direct reading and the original must be right, also with a stream in another state. Each
broken version must fail. The hooks must be bound and built with the native frame time.
No game runs and no game file is read.

Run: python scripts/check_text_numbers.py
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

SOURCES = {name: ROOT / "src/motorstorm" / name for name in ("text_numbers.cpp", "text_numbers.h")}
FIXTURES = ROOT / "scripts/fixtures"
SWITCH = "MS_NATIVE_TEXT_NUMBERS"
SPACE = " \t\n\v\f\r"
H, C = "text_numbers.h", "text_numbers.cpp"
BROKEN = (  # file, original, replacement, mode that must fail
    (H, "if (digits < kDigits) { chunk = chunk * 10 + std::uint32_t(byte(at) - '0'); ++digits; continue; }", "if (digits < 10) { chunk = chunk * 10 + std::uint32_t(byte(at) - '0'); ++digits; continue; }", "1"),
    (H, "        ++exponent;\n        //", "        //", "1"),
    (H, "if (!rounded && byte(at) > '4')", "if (byte(at) > '4')", "1"),
    (H, "byte(at) > '4'", "byte(at) > '5'", "1"),
    (H, "{ ++chunk; rounded = true; }", "{ rounded = true; }", "1"),
    (H, "if (!digits) for (; byte(at) == '0'; ++at) { any = true; --exponent; }", "if (!digits) for (; byte(at) == '0'; ++at) any = true;", "1"),
    (H, "++digits; --exponent; }\n        }", "++digits; }\n        }", "1"),
    (H, "|| at > 40)", "|| at > 90)", "1"),
    (H, "if (!any || ", "if (", "1"),
    (H, "byte(at) == 'e' || byte(at) == 'E'", "byte(at) == 'e'", "1"),
    (H, "if (below || byte(at) == '+') ++at;", "if (below) ++at;", "1"),
    (H, "        if (!digit(byte(at))) return false;\n", "", "1"),
    (H, "exponent += below ? -power : power;", "exponent += power;", "1"),
    (H, "    if (!space(byte(at))) return false;\n    if (digits)", "    if (digits)", "1"),
    (H, "chunk *= kFill[kDigits - digits]; exponent -= int(kDigits - digits);", "", "1"),
    (H, "if (bits > 31) return false;", "if (bits > 31) bits = 31;", "1"),
    (H, "        if (value > FLT_MAX) return false;\n", "", "1"),
    (H, "exponent < 0 ? 1.0f / scale : scale;", "exponent < 0 ? static_cast<float>(1.0 / double(scale)) : scale;", None),   # rounds the same
    (H, "value *= exponent < 0 ? 1.0f / scale : scale;", "value = exponent < 0 ? value / scale : value * scale;", "1"),
    (H, "if (negative) value = -value;", "", "1"),
    (H, "if (digits == 9) return false;", "if (digits == 10) return false;", "1"),
    (H, "if (!digits || !space(byte(at))) return false;", "if (!space(byte(at))) return false;", "1"),
    (H, "if (!digits || !space(byte(at))) return false;", "if (!digits) return false;", "1"),
    (H, "value = negative ? -number : number;", "value = number;", "1"),
    (H, "(c >= 9 && c <= 13)", "(c >= 9 && c <= 12)", "1"),
    (C, "!vm_read32(ios + 8) && vm_read32(ios + 0x10)", "vm_read32(ios + 0x10)", "1"),
    (C, " && vm_read32(ios + 0x10) == 0x201", "", "1"),
    (C, " && !vm_read32(ios + 0x2C)", "", "1"),
    (C, "        if (!buffer) return;\n", "", "1"),
    (C, "next && next < end", "next", "1"),
    (C, "return i < end - next ? vm_read8(next + i) : -1;", "return i <= end - next ? vm_read8(next + i) : -1;", "1"),
    (C, "        vm_write32(stream.next_at, stream.next + taken);\n", "", "1"),
    (C, "        vm_write32(out, bits);\n", "", "1"),
    (C, "if (!direct) { current.count(current.original); original(context); return; }", "if (!direct) { current.count(current.original); return; }", "1"),
    (C, "mode = text ? static_cast<Mode>(text[0] - '0') : kOriginal;", "mode = text ? static_cast<Mode>(text[0] - '0') : kDirect;", "unset"),
    (C, "if (current.mode == kCompare) {\n        original(context);", "if (current.mode == kCompare) {", "2"),
)


def single(value):
    return struct.unpack(">f", struct.pack(">f", value))[0]


def library_float(text):
    """The bits that the C++ library of the title gives, and the characters it takes."""
    m = re.match(r"[ \t\n\v\f\r]*(-?)(\d*)(?:\.(\d*))?(?:[eE]([+-]?\d+))?", text)
    sign, whole, part, power = m.group(1), m.group(2).lstrip("0"), m.group(3) or "", int(m.group(4) or 0)
    kept, more = whole[:9], whole[9:]
    chunk = int(kept or 0) + any(c > "4" for c in more)
    power += len(more)
    if not whole:
        power -= len(part) - len(part.lstrip("0"))
        part = part.lstrip("0")
    part = part[:9 - len(kept)]
    digits = len(kept) + len(part)
    chunk, power = chunk * 10 ** len(part) + int(part or 0), power - len(part)
    if digits:
        chunk, power = chunk * 10 ** (9 - digits), power - (9 - digits)
    value = single(float(chunk))
    if chunk and power:
        scale = 1.0
        for i, ten in enumerate((1e1, 1e2, 1e4, 1e8, 1e16)):
            if abs(power) >> i & 1:
                scale = single(scale * single(ten))
        value = single(value * (single(1.0 / scale) if power < 0 else scale))
    return struct.unpack(">I", struct.pack(">f", -value if sign else value))[0], m.end()


def cases(rng):
    """(kind, read directly, bits, characters taken, text)"""
    gap = lambda most: "".join(rng.choice(SPACE) for _ in range(rng.randrange(most)))
    digits = lambda n: "".join(rng.choice("0123456789") for _ in range(n))
    texts = ["0 ", "-0 ", "0.0 ", "00012 ", "1. ", ".5 ", "-.5 ", "5e3 ", "5E3 ", "5e+3 ", "5e-3 ", "1e0 ", "0e7 ", "0.000000000000000001 ", "999999999 ", "9999999995 ",
             "1234567894 ", "1234567895 ", "12345678955 ", "12345678914 ", "12345678916 ", "123456789666 ", "0.1234567899 ", "0.0001234567899 ", "3.4e22 ", "1\r\n", "1\v", "1\f", "1\t", "1\r",
             "0" * 39 + "1 ", "16777217 ", "3.4028235e38 ", "-3.4028235e38 ", "1e38 ", "0e39 ", "0.3 ", "0.7 ", "-123.456 ", "0.017453293 ", "6.2831853 ", "1.0000001 "]
    for _ in range(6000):
        whole, part = digits(rng.choice((0, 1, 1, 2, 3, 5, 8, 9, 10, 12))), digits(rng.choice((0, 1, 2, 3, 6, 6, 9, 12)))
        if not whole and not part:
            continue
        texts.append(gap(4) + rng.choice(("", "-")) + whole + ("." + part if part or rng.random() < .2 else "")
                     + (rng.choice("eE") + rng.choice(("", "+", "-")) + str(rng.randrange(12)) if rng.random() < .2 else "") + rng.choice(SPACE) + digits(2))
    for text in texts:
        yield "f", 1, *library_float(text), text
    for text in ("", " ", "-", "- 1 ", ".", ". ", "-. ", "abc ", "1.5", "7", "1.5x ", "1.5, ", "1e ", "1e+ ", "1e- ", "1ex ", "1e100 ", "4e38 ", "1e39 ", "-1e39 ", "3.5e38 ", "1e-50 ", "-1e-50 ", "1e-38 ", "1.1e-38 ", "1e45 ", "1e-45 ", "+1.5 ", "--1 ", "nan ", "0x10 ",
                 "0" * 41 + "1 ", "0." + "1" * 45 + " ", "1..5 ", "1.5.5 ", "1.5e3.5 ", "1.5e3"):
        yield "f", 0, 0x3FC00000, min(len(text), 3), text
    whole = ["0 ", "-0 ", "00 ", "000000001 ", "123456789 ", "-123456789 ", "7\n", "\r\n\t 7\r"]
    whole += [gap(4) + rng.choice(("", "-")) + digits(rng.randrange(1, 10)) + rng.choice(SPACE) + digits(2) for _ in range(2000)]
    for text in whole:
        m = re.match(r"\s*(-?\d+)", text)
        yield "i", 1, int(m.group(1)) & 0xFFFFFFFF, m.end(), text
    for text in ("", " ", "-", "- 1 ", "abc ", "7", "7x ", "7.0 ", "+7 ", "1234567890 ", "0000000001 ", "--7 ", "0x7 ", "7, "):
        yield "i", 0, 7, min(len(text), 2), text


def check_connection():
    text = SOURCES[C].read_text(encoding="utf-8")
    contracts = binding.TEXT_NUMBERS
    for contract in contracts:
        for part in (f"void {contract.original}(ppu_context*);", f"void {contract.native}(ppu_context* context) {{"):
            if text.count(part) != 1:
                raise SystemExit(f"{C}: {part!r} is missing")
    cmake = (ROOT / "src/motorstorm/native_world.cmake").read_text(encoding="utf-8")
    blocks = re.findall(r"^    if\((\w+)\)\n((?:        .*\n)+)    endif\(\)", cmake, re.M)
    if [option for option, lines in blocks if f"/{C}" in lines] != ["PORT_NATIVE_FRAME_TIME"]:
        raise SystemExit(f"native_world.cmake: {C} is not built with PORT_NATIVE_FRAME_TIME alone")
    for option, wanted in (("--frame-time", True), ("--job-wait", False)):
        arguments = ["native_game_binding", "--generated", "g", "--output", "o", "--elf", "e", "--manifest", "m", option]
        quiet = contextlib.redirect_stdout(io.StringIO())
        with patch.object(sys, "argv", arguments), quiet, patch.object(binding, "prepare", return_value={"bindings": []}) as prepared:
            binding.main()
        if any((contract in prepared.call_args.kwargs["contracts"]) != wanted for contract in contracts):
            raise SystemExit(f"native_game_binding.py {option} must {'' if wanted else 'not '}bind the two functions")


def build(folder, texts, strict=True):
    """The program of the fixture with these two files. A warning is an error, but not in a broken version."""
    folder.mkdir()
    for name, text in texts.items():
        (folder / name).write_text(text, encoding="utf-8", newline="\n")
    shutil.copyfile(FIXTURES / "text_numbers_api.h", folder / "ppu_recomp.h")
    shutil.copyfile(FIXTURES / "text_numbers.cpp", folder / "fixture.cpp")
    name = os.environ.get("MV_CLANG") or os.environ.get("CXX") or shutil.which("clang-cl" if os.name == "nt" else "c++")
    if not name:
        raise SystemExit("no C++ compiler: set MV_CLANG or CXX")
    target = folder / "numbers.exe"
    if Path(name).name.lower() in {"cl", "cl.exe", "clang-cl", "clang-cl.exe"}:
        command = [name, "/nologo", "/std:c++17", "/O1", "/EHsc", *(["/W4", "/WX"] if strict else ["/w"]), "/D_CRT_SECURE_NO_WARNINGS",
                   C, "fixture.cpp", f"/Fe{target}"]
    else:
        command = [name, "-std=c++17", "-O1", *(["-Wall", "-Wextra", "-Werror"] if strict else ["-w"]), C, "fixture.cpp", "-o", str(target)]
    built = subprocess.run(command, cwd=folder, capture_output=True, text=True)
    if built.returncode:
        raise SystemExit(f"build failed\n{built.stdout}{built.stderr}")
    return target


def run(target, listed, mode):
    environment = {key: text for key, text in os.environ.items() if key != SWITCH}
    if mode != "unset":
        environment[SWITCH] = mode
    ran = subprocess.run([str(target), str(listed), mode], env=environment, capture_output=True, text=True, errors="replace", timeout=120)
    return "" if ran.returncode == 0 else (ran.stdout + ran.stderr).strip() or f"exit {ran.returncode}", ran.stderr


def main():
    check_connection()
    texts = {name: path.read_text(encoding="utf-8") for name, path in SOURCES.items()}
    with tempfile.TemporaryDirectory(prefix="text-numbers-", ignore_cleanup_errors=True) as folder:
        folder = Path(folder)
        listed = folder / "cases.txt"
        lines = [f"{kind} {direct} {bits:08X} {taken} {text.encode().hex() or '-'}\n" for kind, direct, bits, taken, text in cases(random.Random(631))]
        listed.write_text("".join(lines), encoding="ascii")
        good = build(folder / "good", texts)
        for mode in ("unset", "0", "1", "2"):
            failure, log = run(good, listed, mode)
            if failure:
                raise SystemExit(f"{SWITCH}={mode}:\n{failure}")
            if log.count("WRONG") != (2 if mode == "2" else 0):
                raise SystemExit(f"{SWITCH}={mode}: {log.count('WRONG')} differences told\n{log}")
        for wrong in ("3", "on", "", "1x"):
            if not run(good, listed, wrong)[0]:
                raise SystemExit(f"{SWITCH}={wrong!r} is accepted")
        caught = 0
        for number, (file, old, new, mode) in enumerate(BROKEN):
            if texts[file].count(old) != 1:
                raise SystemExit(f"broken version {number}: {old!r} occurs {texts[file].count(old)} times")
            failure = run(build(folder / f"broken{number}", {**texts, file: texts[file].replace(old, new)}, strict=False), listed, mode or "1")[0]
            if bool(failure) != (mode is not None):
                raise SystemExit(f"broken version {number} ({old!r}): {failure or 'accepted'}")
            caught += mode is not None
    print(f"PASS text numbers: {len(lines)} texts in 4 modes, {caught} broken versions fail")


if __name__ == "__main__":
    main()
