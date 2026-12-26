"""Check US visibility classification and initialization with authored data,
and the scoped fast float forms against the scalar path with random data."""
import os
from pathlib import Path
import shutil
import subprocess


def main():
    root = Path(__file__).resolve().parents[1]
    base = root / "build/self-tests/native-visibility-batch"
    base.mkdir(parents=True, exist_ok=True)
    source = root / "src/motorstorm"
    spu = root / "vendor/ps3recomp/runtime/spu"
    sdk_include = root / "vendor/ps3recomp/include"
    windows = os.name == "nt"
    compiler = os.environ.get("MV_CLANG") or os.environ.get("CC") or shutil.which("clang-cl" if windows else "cc")
    if not compiler:
        raise RuntimeError("Set MV_CLANG or CC to the native C compiler")
    defines = ["/DVISIBILITY_FLOAT_COUNTS" if windows else "-DVISIBILITY_FLOAT_COUNTS"]
    includes = ["/I" + str(path) if windows else "-I" + str(path) for path in (source, spu, sdk_include)]
    fixture = root / "scripts/fixtures/native_visibility_batch.c"

    def build(name, visibility_source):
        output = base / name
        output.mkdir(parents=True, exist_ok=True)
        executable = output / ("fixture.exe" if windows else "fixture")
        if windows:
            options = ["/nologo", "/std:c17", "/O2", "/fp:strict", *defines, *includes, "/Fe:" + str(executable)]
        else:
            options = ["-std=gnu17", "-O2", "-ffp-contract=off", "-frounding-math", *defines, *includes,
                       "-o", str(executable)]
        command = [compiler, *options, str(visibility_source), str(spu / "spu_float_simd.c"), str(fixture)]
        if not windows:
            command.append("-lm")
        with (output / "build.log").open("w", encoding="utf-8") as log:
            subprocess.run(command, cwd=output, stdout=log, stderr=subprocess.STDOUT, check=True)
        return executable, output

    def run(executable, output, name):
        result = subprocess.run([str(executable)], cwd=output, capture_output=True, text=True)
        (output / (name + ".log")).write_text(result.stdout + result.stderr, encoding="utf-8")
        return result

    executable, output = build("production", source / "visibility_batch.c")
    result = run(executable, output, "production")
    if result.returncode != 0 or "PASS 400 random batches" not in result.stdout:
        raise RuntimeError("production fixture failed\n" + result.stdout + result.stderr)
    print(result.stdout.strip().splitlines()[0])

    # Each mutant must fail the fixture with its own message.
    text = (source / "visibility_batch.c").read_text(encoding="utf-8")
    mutants = {
        "64-occluders": ("occluder_count > pvs_occluder_limit", "occluder_count > 64",
                         "FAIL: batch with this number of occluders accepted"),
        "occluders-unbounded": (" || occluder_count > pvs_occluder_limit) return 0;", ") return 0;",
                                "FAIL: invalid batch rejected"),
        "use-declined": ("    if (fast == 1) return out[0];\n    return operation == 2",
                         "    return out[0];\n    return operation == 2", "FAIL"),
        "negate-product-ignored": ("spu_sf_fast_fused(out, av, bv, cv, mask, 0)",
                                   "spu_sf_fast_fused(out, av, bv, cv, 0, 0)", "FAIL"),
        "little-endian-word": ("return VIS_BSWAP32(big);", "return big;", "FAIL"),
        "fused-uses-declined": ("    if (fast == 1) return out[0];\n    return spu_sf_madd",
                               "    if (fast != 0) return out[0];\n    return spu_sf_madd", "FAIL: madd("),
        "declined-add-operand": ("    return operation == 2 ? spu_sf_mul(a, b) : spu_sf_add(a, b);",
                                 "    return operation == 2 ? spu_sf_mul(a, b) : spu_sf_add(a, b ^ 2u);",
                                 "FAIL: add("),
    }
    for name, (before, after, message) in mutants.items():
        if text.count(before) != 1:
            raise RuntimeError("mutant %s: anchor found %d times" % (name, text.count(before)))
        variant = base / name / "visibility_batch.c"
        variant.parent.mkdir(parents=True, exist_ok=True)
        variant.write_text(text.replace(before, after), encoding="utf-8", newline="\n")
        executable, output = build(name, variant)
        result = run(executable, output, name)
        if result.returncode == 0 or message not in result.stderr:
            raise RuntimeError("mutant %s passed\n%s%s" % (name, result.stdout, result.stderr))
        print("mutant %s rejected: %s" % (name, result.stderr.strip().splitlines()[-1][:110]))

    initializer_source = root / "scripts/fixtures/native_visibility_initialize.cpp"
    initializer = base / "initialize" / ("initialize.exe" if windows else "initialize")
    initializer.parent.mkdir(parents=True, exist_ok=True)
    cxx = compiler if windows else os.environ.get("CXX") or shutil.which("c++")
    if not cxx:
        raise RuntimeError("Set CXX to the native C++ compiler")
    if windows:
        init_options = ["/nologo", "/std:c++17", "/O2", "/UNDEBUG", *includes, "/Fe:" + str(initializer)]
    else:
        init_options = ["-x", "c++", "-std=c++17", "-O2", "-UNDEBUG", *includes, "-o", str(initializer)]
    with (initializer.parent / "initialize-build.log").open("w", encoding="utf-8") as log:
        subprocess.run([cxx, *init_options, str(initializer_source)], cwd=initializer.parent,
                       stdout=log, stderr=subprocess.STDOUT, check=True)
    subprocess.run([str(initializer)], cwd=initializer.parent, check=True)
    print("PASS visibility batch: authored data, random operands and random batches equal to the scalar path, "
          "%d mutants rejected" % len(mutants))


if __name__ == "__main__":
    main()
