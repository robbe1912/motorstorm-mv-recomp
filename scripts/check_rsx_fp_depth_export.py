"""RSX_FP_DEPTH_EXPORT: fragment programs whose SHADER_CONTROL word has the depth-export bits (0x0E) write SV_DEPTH from R1.z.

Compiles the production rsx_fp_decompiler.c, a baseline with the export
compiled out, and a mutant that reads H2.z instead of R1.z. Authored programs
(MOV R1.z, f[TEX0]; MOV R0 or H0, f[COL0]; END) are decompiled under six
control words. With the switch off, every program's HLSL is byte-equal to
the baseline's and the depth bits change nothing. With it on, exactly the
programs with depth bits declare SV_DEPTH and take it from R1.z, with either
colour-export width, and the colour still comes from R0/H0. On Windows the
programs draw a z=0.5 quad into a real depth buffer on WARP (and the hardware
adapter unless --warp-only): on, the depth buffer holds the program's 0.25;
off, the quad's 0.5. The H2.z mutant must fail both the HLSL and GPU checks.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[1]
VIDEO = ROOT / "vendor/ps3recomp/libs/video"
OUT = ROOT / "build/self-tests/fp-depth-export"
SWITCH = "? fp_depth_export_enabled() : 0;"
SOURCE = "float _d = r[1].z;"
WORDS = ("40", "00", "4E", "0E", "42", "08")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler")
    parser.add_argument("--warp-only", action="store_true",
                        help="Run WARP GPU checks without the hardware adapter")
    args = parser.parse_args()
    if os.name == "nt" and not args.compiler:
        from project import build_environment

        os.environ.update(build_environment())
    compiler = args.compiler or os.environ.get("MV_CLANG") or os.environ.get("CC")
    compiler = compiler or ("clang-cl" if os.name == "nt" else "cc")
    compiler = shutil.which(compiler) or compiler
    msvc = Path(compiler).name.lower() in ("cl", "cl.exe", "clang-cl", "clang-cl.exe")
    OUT.mkdir(parents=True, exist_ok=True)
    source = (VIDEO / "rsx_fp_decompiler.c").read_text(encoding="utf-8")
    assert source.count(SWITCH) == 1 and source.count(SOURCE) == 1
    variants = {"production": VIDEO / "rsx_fp_decompiler.c"}
    for label, text in (("baseline", source.replace(SWITCH, "? 0 : 0;")),
                        ("mutant", source.replace(SOURCE, "float _d = h[2].z;"))):
        path = OUT / (label + "_rsx_fp_decompiler.c")
        path.write_text(text, encoding="utf-8")
        variants[label] = path
    commands = []
    includes = ["/I" + str(VIDEO), "/I" + str(ROOT / "vendor/ps3recomp/include")] if msvc else \
        ["-I" + str(VIDEO), "-I" + str(ROOT / "vendor/ps3recomp/include")]

    def execute(command, label, switch=None):
        env = dict(os.environ)
        env.pop("RSX_FP_DEPTH_EXPORT", None)
        if switch is not None:
            env["RSX_FP_DEPTH_EXPORT"] = switch
        result = subprocess.run(command, cwd=OUT, capture_output=True, text=True,
                                timeout=120, env=env)
        (OUT / (label + ".log")).write_text(result.stdout + result.stderr, encoding="utf-8")
        commands.append({"label": label, "command": command, "switch": switch,
                         "returncode": result.returncode})
        return result

    objects = {}
    for label, path in variants.items():
        obj = OUT / (label + (".obj" if msvc else ".o"))
        if msvc:
            command = [compiler, "/nologo", "/std:c17", "/O2", "/UNDEBUG",
                       "/D_CRT_SECURE_NO_WARNINGS", *includes, "/c", str(path), "/Fo" + str(obj)]
        else:
            command = [compiler, "-std=c17", "-O2", "-UNDEBUG", *includes, "-c", str(path),
                       "-o", str(obj)]
        result = execute(command, label + "-compile")
        assert not result.returncode, result.stdout + result.stderr
        objects[label] = obj

    fixture = ROOT / "scripts/fixtures/rsx_fp_depth_export.c"
    exes = {}
    for label, obj in objects.items():
        exe = OUT / (label + (".exe" if os.name == "nt" else ""))
        if msvc:
            command = [compiler, "/nologo", "/O2", "/UNDEBUG", "/D_CRT_SECURE_NO_WARNINGS",
                       *includes, str(fixture), str(obj), "/Fe" + str(exe)]
        else:
            command = [compiler, "-std=c17", "-O2", "-UNDEBUG", *includes, str(fixture),
                       str(obj), "-lm", "-o", str(exe)]
        result = execute(command, label + "-link")
        assert not result.returncode, result.stdout + result.stderr
        exes[label] = exe

    # Off (unset and "0"): byte-equal to the baseline for every control word.
    for word in WORDS:
        base = execute([str(exes["baseline"]), "--plain", word], "baseline-plain-" + word, "1")
        assert not base.returncode
        for switch in (None, "0"):
            prod = execute([str(exes["production"]), "--plain", word],
                           "production-plain-%s-%s" % (word, switch), switch)
            assert not prod.returncode and prod.stdout == base.stdout, (
                "switch %s changed the HLSL of ctrl 0x%s" % (switch, word))
    # Structure, off and on; the mutant reads H2.z.
    for label, exe in exes.items():
        for switch in (None, "1"):
            result = execute([str(exe)], "%s-hlsl-%s" % (label, switch), switch)
            want_pass = label != "mutant" or switch is None
            if label == "baseline" and switch == "1":
                want_pass = False   # depth bits ignored: no SV_DEPTH where one is due
            assert (result.returncode == 0) == want_pass, (
                label, switch, result.stdout + result.stderr)
            if want_pass:
                assert "checks=6 failures=0" in result.stdout, result.stdout

    gpu = os.name == "nt"
    if gpu:
        running = subprocess.check_output(
            ["tasklist", "/FI", "IMAGENAME eq ms1_recomp.exe", "/FO", "CSV"], text=True)
        assert '"ms1_recomp.exe"' not in running.lower(), "native title owns GPU host"
        for label in ("production", "mutant"):
            exe = OUT / (label + "-gpu.exe")
            command = [compiler, "/nologo", "/std:c++17", "/EHsc", "/O2", "/UNDEBUG",
                       "/D_CRT_SECURE_NO_WARNINGS", *includes,
                       str(ROOT / "scripts/fixtures/rsx_fp_depth_export_gpu.cpp"),
                       str(objects[label]), "/Fe" + str(exe), "/link", "d3d11.lib",
                       "dxgi.lib", "d3dcompiler.lib"]
            result = execute(command, label + "-gpu-build")
            assert not result.returncode, result.stdout + result.stderr
            for hardware in [False] if args.warp_only else [False, True]:
                adapter = "hardware" if hardware else "warp"
                for switch in (None, "1"):
                    result = execute([str(exe)] + (["--hardware"] if hardware else []),
                                     "%s-gpu-%s-%s" % (label, adapter, switch), switch)
                    if label == "production" or switch is None:
                        assert result.returncode == 0 and "checks=4 failures=0" in result.stdout, (
                            result.stdout + result.stderr)
                    else:
                        assert result.returncode == 1 and "FAIL ctrl=0x0E" in result.stdout, (
                            result.stdout + result.stderr)
    report = {
        "commands": commands,
        "decompiler_sha256": hashlib.sha256(source.encode()).hexdigest(),
        "off_byte_equal_to_baseline": True,
        "gpu_warp": gpu,
        "gpu_hardware": gpu and not args.warp_only,
    }
    (OUT / "result.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("PASS depth export: off byte-equal for 6 control words, on SV_DEPTH from R1.z"
          + (", GPU depth 0.25/0.5" + (" on WARP" if args.warp_only else " on WARP and hardware")
             if gpu else ", GPU coverage runs on Windows")
          + ", H2.z mutant rejected")


if __name__ == "__main__":
    main()
