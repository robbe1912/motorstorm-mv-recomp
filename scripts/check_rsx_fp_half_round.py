"""RSX_FP_HALF_ROUND: half registers with or without the rounding of each write.

Compiles the production rsx_fp_decompiler.c with the text fixture
(rsx_fp_half_round.c) and runs it without the switch, with 1 and with 0. The
fixture covers the lines of each write to a half register, the packed view of
its bits, condition codes, and each operation with half and with full sources:
with 0 the comparisons, fractions, floors and packed words round where they
read, and no other operation does.

A position in a flat or a volume picture rounds with 0 too, and with it all that
it is made of: the fixture follows it through every operation, through full
registers and packed halves, through other pictures and writes under a
condition. In a program that drops pixels (KIL) the lanes that its condition
codes are made of round as well. Programs with few half lanes, with branches, or with more than 1024
instructions keep the rounding. The alpha of a half export rounds where the
alpha test of the draw reads it.

Without the switch, and with 1, 96 programs give the text of a decompiler that
does not know the switch. Each broken decompiler must fail. On Windows FXC also
compiles the 96 programs: with 0 they have fewer instructions.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import ctypes
import os
from pathlib import Path
import re
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[1]
VIDEO = ROOT / "vendor/ps3recomp/libs/video"
OUT = ROOT / "build/self-tests/fp-half-round"
EXACT = ("SLT", "SGE", "SLE", "SGT", "SNE", "SEQ", "FRC", "FLR", "PK2H", "UP4UB", "DIVSQ", "LIF")
READ = 'enabled = (e && strcmp(e, "0") == 0) ? 0 : 1;'
UNKNOWN = (READ, "enabled = 1;")   # the decompiler that does not know the switch
MUTANTS = {
    "the switch does nothing": UNKNOWN,
    "extra bits without the switch": (READ, 'enabled = (e && strcmp(e, "1") == 0) ? 1 : 0;'),
    "every value of the switch": (READ, "enabled = e ? 0 : 1;"),
    "each write rounds": ("if ((rounded >> ch) & 1u) {", "if (1) {"),
    "no write rounds": ("if ((rounded >> ch) & 1u) {", "if (fp_half_round_enabled()) {"),
    "each read rounds": ("    default:\n        return 0;\n    }\n}\n", "    default:\n        return 1;\n    }\n}\n"),
    "the first source rounds alone": ("s0.round = s1.round = s2.round = 1;", "s0.round = 1;"),
    "the reads round with the switch on": ("fp_reads_exact_half(opcode) && !fp_half_round_enabled()",
                                           "fp_reads_exact_half(opcode)"),
    "a condition code without the rounding": ("if (has_dest && dst_half && !fp_half_round_enabled())", "if (0)"),
    "a condition code of a full register": ("if (has_dest && dst_half && !fp_half_round_enabled())",
                                            "if (has_dest && !fp_half_round_enabled())"),
    "a condition code of no register": ("if (has_dest && dst_half && !fp_half_round_enabled())",
                                        "if ((dst_half || !has_dest) && !fp_half_round_enabled())"),
    "a position without the rounding": ("&& s == 0) read |= position;", "&& s == 0) read |= 0u;"),
    "a cube direction rounds": ("if (picture && !cube && s == 0", "if (picture && s == 0"),
    "the bias of a picture rounds": ("if (picture && !cube && s == 0", "if (picture && !cube && s < 2"),
    "a position in a full register": ("&& s == 0) read |= position;", "&& s == 0 && half) read |= position;"),
    "a volume position of two lanes": ("(cube || deep ? 7u : 3u)", "(cube ? 7u : 3u)"),
    "a cube direction of two lanes": ("(cube || deep ? 7u : 3u)", "(deep ? 7u : 3u)"),
    "a flat position of three lanes": ("(cube || deep ? 7u : 3u)", "7u"),
    "a division without its lane": ("(opcode == OP_TXP ? 8u : 0u)", "0u"),
    "a division for every picture": ("(opcode == OP_TXP ? 8u : 0u)", "8u"),
    "the depth of a shadow map is flat": ("vol_mask | native_mask, rounded_lanes", "vol_mask, rounded_lanes"),
    "a volume picture is flat": ("vol_mask | native_mask, rounded_lanes", "native_mask, rounded_lanes"),
    "cube maps are not known": ("max_bytes, tex_cube_mask, vol_mask |", "max_bytes, 0u, vol_mask |"),
    "dropped pixels are not known": ("== OP_KIL) drops = 1;", "== OP_KIL) drops = 0;"),
    "every condition code rounds its chain": ("if (drops && (w[0]", "if ((w[0]"),
    "each result of a program that drops pixels": ("if (drops && (w[0] & FP_COND_WRITE) &&", "if (drops &&"),
    "a condition code that is never written": ("(w[0] & FP_COND_WRITE) && (w[1] & always)) {", "(w[0] & FP_COND_WRITE)) {"),
    "a condition code of one lane": ("strchr(mask, \"xyzw\"[c])) to |= 1u << c;\n        }", "c == 0) to |= 1u << c;\n        }"),
    "a condition ends the chain": ("if ((w[1] & always) == always) *r &=", "*r &="),
    "nothing ends the chain": ("if ((w[1] & always) == always) *r &=", "if (0) *r &="),
    "a write that never happens": ("if (!(w[0] & FP_OUT_NONE) && (w[1] & always)) {", "if (!(w[0] & FP_OUT_NONE)) {"),
    "a full register is not followed": ("1u << ((index & 1u) * 4 + c) : 3u << (2 * c));", "1u << ((index & 1u) * 4 + c) : 0u);"),
    "a full register gives its low halves": ("1u << ((index & 1u) * 4 + c) : 3u << (2 * c));",
                                             "1u << ((index & 1u) * 4 + c) : 1u << (2 * c));"),
    "a full register is not written": ("1u << ((index & 1u) * 4 + c) : 3u << (2 * c);", "1u << ((index & 1u) * 4 + c) : 0u;"),
    "each write is by an even register": ("1u << ((index & 1u) * 4 + c) : 3u << (2 * c);", "1u << c : 3u << (2 * c);"),
    "each read is of an even register": ("1u << ((index & 1u) * 4 + c) : 3u << (2 * c));", "1u << c : 3u << (2 * c));"),
    "swizzles are not known": ("const u32 c = (from >> (FP_SRC_SWZ_SHIFT + 2 * i)) & 3u;", "const u32 c = i;"),
    "a constant is an instruction": ("off += fp_instruction_has_constant(w1, w2, w3) ? 32u : 16u;", "off += 16u;"),
    "eight lanes are many": ("lanes <= FP_FEW_HALF_LANES", "lanes < FP_FEW_HALF_LANES"),
    "nine lanes are few": ("#define FP_FEW_HALF_LANES 8u", "#define FP_FEW_HALF_LANES 9u"),
    "a full register counts as half lanes": ("if ((w0 & FP_OUT_HALF) && !(w0 & FP_OUT_NONE) && (w1 & always)) {", "if (!(w0 & FP_OUT_NONE) && (w1 & always)) {"),
    "lanes that are never written count": ("!(w0 & FP_OUT_NONE) && (w1 & always)) {\n            char mask[5];\n            dest_mask(w0", "!(w0 & FP_OUT_NONE)) {\n            char mask[5];\n            dest_mask(w0"),
    "branches are not known": ("if (branches || (", "if (("),
    "a long program is followed to 1024": (" || (!ended && off + 16 <= max_bytes) || ", " || "),
    "a program of 1024 is too long": ("(!ended && off + 16 <= max_bytes)", "(n == FP_ROUNDED_MAX)"),
    "the words behind the end count": ("while (!ended && n < FP_ROUNDED_MAX", "while (n < FP_ROUNDED_MAX"),
    "the alpha test reads the extra bits": ("return !fp_half_round_enabled() && (strstr(hlsl, \"float4 _o = h", "return 0 && (strstr(hlsl, \"float4 _o = h"),
    "the alpha test rounds with the switch on": ("return !fp_half_round_enabled() && (strstr(", "return (strstr("),
    "the alpha test rounds a full export": (" && (strstr(hlsl, \"float4 _o = h[0];\") || strstr(hlsl, \"float4 _o0 = h[0];\"));", ";"),
    "the alpha test of one target": (" || strstr(hlsl, \"float4 _o0 = h[0];\")", ""),
    "the alpha test of several targets": ("strstr(hlsl, \"float4 _o = h[0];\") || ", ""),
    "DP3 reads two lanes": ("case OP_DP3: return from < 2 ? 7u", "case OP_DP3: return from < 2 ? 3u"),
    "DP4 reads three lanes": ("case OP_DP4: return from < 2 ? 15u", "case OP_DP4: return from < 2 ? 7u"),
    "DP2 reads three lanes": ("case OP_DP2: return from < 2 ? 3u", "case OP_DP2: return from < 2 ? 7u"),
    "NRM reads four lanes": ("case OP_NRM: return from == 0 ? 7u", "case OP_NRM: return from == 0 ? 15u"),
    "LIF reads the lanes x and z": ("case OP_LIF: return from == 0 ? 10u", "case OP_LIF: return from == 0 ? 5u"),
    "PK2H reads one lane": ("case OP_PK2H: return from == 0 ? 3u", "case OP_PK2H: return from == 0 ? 1u"),
    "POW reads one source": ("case OP_POW: return from < 2 ? 1u", "case OP_POW: return from < 1 ? 1u"),
    "a division by the same lane": ("return from == 0 ? to : from == 1 ? 1u : 0u;", "return from < 2 ? to : 0u;"),
    "a function of the same lane": ("case OP_SIN: case OP_UP4UB:\n        return from == 0 ? 1u : 0u;",
                                    "case OP_SIN: case OP_UP4UB:\n        return from == 0 ? to : 0u;"),
    "MAD reads two sources": ("case OP_MAD: case OP_LRP:\n        return to;",
                              "case OP_MAD: case OP_LRP:\n        return from < 2 ? to : 0u;"),
    "a sum reads one source": ("        return from < 2 ? to : 0u;", "        return from < 1 ? to : 0u;"),
    "a sum reads three sources": ("        return from < 2 ? to : 0u;", "        return to;"),
    "a copy reads two sources": ("        return from == 0 ? to : 0u;", "        return from < 2 ? to : 0u;"),
    "the level of a picture is not followed": ("return from == 0 ? position : from == 1 ? 1u : 0u;",
                                               "return from == 0 ? position : 0u;"),
}
# The operations that round where they read, and those between a register and a
# position. One decompiler for each list leaves out the operation BROKEN_OP.
LIST = "static int fp_reads_exact_half("
FOLLOWED = "static u32 fp_lanes_read("
SWITCH = "    switch (opcode) {\n"
LEAVE_OUT = '    if (getenv("BROKEN_OP") && (u32)atoi(getenv("BROKEN_OP")) == opcode) return 0;\n'
OPERATIONS = ("MOV", "FRC", "FLR", "MUL", "ADD", "MIN", "MAX", "SLT", "SGE", "SLE", "SGT", "SNE", "SEQ", "MAD", "LRP",
              "DIV", "DIVSQ", "DP2", "DP3", "DP4", "NRM", "LIF", "PK2H", "POW", "RCP", "RSQ", "EX2", "LG2", "COS",
              "SIN", "UP4UB", "TEX", "TXP", "TXB", "TXL")


def instructions(text):
    """The instructions of the compiled program, and how many of them convert halves."""
    compiler = ctypes.WinDLL("d3dcompiler_47.dll")

    def method(blob, index, result, *types):
        table = ctypes.cast(ctypes.cast(blob, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
        return ctypes.WINFUNCTYPE(result, ctypes.c_void_p, *types)(table[index])

    def content(blob):
        data = ctypes.string_at(method(blob, 3, ctypes.c_void_p)(blob), method(blob, 4, ctypes.c_size_t)(blob))
        method(blob, 2, ctypes.c_ulong)(blob)
        return data

    code, errors, listing = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
    source = text.encode()
    result = compiler.D3DCompile(source, ctypes.c_size_t(len(source)), None, None, None, b"main", b"ps_5_0",
                                 1 << 15, 0, ctypes.byref(code), ctypes.byref(errors))
    assert result >= 0, content(errors).decode(errors="replace") if errors else hex(result)
    program = content(code)
    assert compiler.D3DDisassemble(program, ctypes.c_size_t(len(program)), 0, None, ctypes.byref(listing)) >= 0
    operations = re.findall(r"^\s*([a-z][a-z0-9_]*)", content(listing).decode(errors="replace"), re.M)
    return len(operations), sum(name in ("f32tof16", "f16tof32") for name in operations)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--compiler")
    parser.add_argument("--source", type=Path, default=VIDEO / "rsx_fp_decompiler.c")
    args = parser.parse_args()
    if os.name == "nt" and not args.compiler:
        from project import build_environment

        os.environ.update(build_environment())
    compiler = args.compiler or os.environ.get("MV_CLANG") or os.environ.get("CC")
    compiler = compiler or ("clang-cl" if os.name == "nt" else "cc")
    compiler = shutil.which(compiler) or compiler
    msvc = Path(compiler).name.lower() in ("cl", "cl.exe", "clang-cl", "clang-cl.exe")
    OUT.mkdir(parents=True, exist_ok=True)
    fixture = ROOT / "scripts/fixtures/rsx_fp_half_round.c"

    def build(label, source):
        work = OUT / re.sub(r"\W+", "-", label)
        work.mkdir(exist_ok=True)
        path = work / "rsx_fp_decompiler.c"
        path.write_text(source, encoding="utf-8")
        exe = work / ("half-round" + (".exe" if os.name == "nt" else ""))
        if msvc:
            command = [compiler, "/nologo", "/std:c17", "/O2", "/UNDEBUG", "/D_CRT_SECURE_NO_WARNINGS",
                       "/I" + str(VIDEO), "/I" + str(ROOT / "vendor/ps3recomp/include"),
                       "/I" + str(ROOT / "scripts/fixtures"), str(fixture), str(path), "/Fe" + str(exe)]
        else:
            command = [compiler, "-std=c17", "-O2", "-UNDEBUG", "-I" + str(VIDEO),
                       "-I" + str(ROOT / "vendor/ps3recomp/include"), "-I" + str(ROOT / "scripts/fixtures"),
                       str(fixture), str(path), "-lm", "-o", str(exe)]
        result = subprocess.run(command, cwd=work, capture_output=True, text=True, timeout=120)
        assert not result.returncode, label + ": " + result.stdout + result.stderr
        return exe

    def run(exe, value, *arguments, left_out=None):
        environment = {key: text for key, text in os.environ.items() if key not in ("RSX_FP_HALF_ROUND", "BROKEN_OP")}
        if value is not None:
            environment["RSX_FP_HALF_ROUND"] = value
        if left_out:
            environment["BROKEN_OP"] = str(int(left_out, 16))
        result = subprocess.run([str(exe), *arguments], cwd=OUT, env=environment, capture_output=True, text=True, timeout=60)
        return result.returncode, result.stdout, result.stderr

    source = args.source.read_text(encoding="utf-8")
    exe = build("production", source)
    for value in (None, "1", "", "0"):
        code, output, log = run(exe, value)
        assert code == 0 and re.search(r"checks=\d+ failures=0", output), (value, output)
        assert ("[FPROUND]" in log) == (value == "0"), (value, log)
        print("PASS RSX_FP_HALF_ROUND %s: %s" % ("not set" if value is None else repr(value), output.strip()))
    assert source.count(UNKNOWN[0]) == 1
    before = run(build("unknown", source.replace(*UNKNOWN)), "0", "--all")[1]
    texts = {value: run(exe, value, "--all")[1] for value in (None, "1", "0")}
    assert before.count("--- ") == 96 and texts[None] == before and texts["1"] == before and texts["0"] != before
    print("PASS 96 programs without the switch and with 1 have the text of a decompiler that does not know it")
    if os.name == "nt":
        total = {}
        for value in ("1", "0"):
            total[value] = [instructions(text.split("\n", 1)[1]) for text in texts[value].split("--- ")[1:]]
        assert all(keep[0] <= round[0] for keep, round in zip(total["0"], total["1"]))
        count = {value: [sum(column) for column in zip(*total[value])] for value in total}
        assert count["0"][0] < count["1"][0] and count["0"][1] < count["1"][1], count
        print("PASS FXC: %d instructions with the rounding (%d convert halves), %d without (%d)"
              % (*count["1"], *count["0"]))
    broken = {}
    for label, (old, new) in MUTANTS.items():
        assert source.count(old) == 1, (label, source.count(old))
        broken[label] = source.replace(old, new)

    def fails(label):
        exe = build(label, broken[label])
        return any(run(exe, value)[0] for value in (None, "1", "0"))

    with ThreadPoolExecutor(3) as pool:
        for label, failed in zip(broken, pool.map(fails, broken)):
            assert failed, "accepted: " + label
    print("PASS %d broken decompilers fail" % len(broken))
    numbers = dict(re.findall(r"OP_(\w+)=(0x[0-9A-F]+)", source))
    for label, place, names in (("a read without the rounding", LIST, EXACT),
                                ("a chain with a gap", FOLLOWED, OPERATIONS)):
        head, rest = source.split(place, 1)
        assert all(rest.split("\n}\n", 1)[0].count("case OP_%s:" % name) == 1 for name in names), label
        exe = build(label, head + place + rest.replace(SWITCH, LEAVE_OUT + SWITCH, 1))
        assert run(exe, "0")[0] == 0, label
        for name in names:
            assert run(exe, "0", left_out=numbers[name])[0], "accepted: %s, %s" % (label, name)
        print("PASS %s fails for each of %d operations" % (label, len(names)))


if __name__ == "__main__":
    main()
