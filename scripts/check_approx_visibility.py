"""Verify parity and micro-benchmark src/motorstorm/approx/visibility_batch_fast.c
against exact src/motorstorm/visibility_batch.c."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess


def is_msvc_style(compiler):
    name = Path(compiler).name.lower()
    return name in ("cl", "cl.exe", "clang-cl", "clang-cl.exe")


def compile_obj(compiler, msvc, flags, src, obj, cwd, log_path):
    if msvc:
        cmd = [compiler, "/nologo", "/c", *flags, str(src), "/Fo" + str(obj)]
    else:
        cmd = [compiler, "-c", *flags, str(src), "-o", str(obj)]
    with log_path.open("a", encoding="utf-8") as log:
        log.write("CMD: " + " ".join(cmd) + "\n")
        res = subprocess.run(cmd, cwd=cwd, stdout=log, stderr=subprocess.STDOUT)
    if res.returncode != 0:
        raise RuntimeError(
            f"compile failed ({src.name}):\n{log_path.read_text(encoding='utf-8')}"
        )


def link_exe(compiler, msvc, objs, exe, cwd, log_path):
    if msvc:
        cmd = [compiler, "/nologo", *[str(o) for o in objs], "/Fe" + str(exe)]
    else:
        cmd = [compiler, *[str(o) for o in objs], "-lm", "-o", str(exe)]
    with log_path.open("a", encoding="utf-8") as log:
        log.write("CMD: " + " ".join(cmd) + "\n")
        res = subprocess.run(cmd, cwd=cwd, stdout=log, stderr=subprocess.STDOUT)
    if res.returncode != 0:
        raise RuntimeError(
            f"link failed:\n{log_path.read_text(encoding='utf-8')}"
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", help="Override C compiler path or name")
    parser.add_argument("--iters", type=int, default=200,
                        help="Iterations per arm per interleaved run (default: 200)")
    args = parser.parse_args()

    root = Path(__file__).resolve().parents[1]
    base = root / "build/self-tests/approx-visibility"
    base.mkdir(parents=True, exist_ok=True)
    source = root / "src/motorstorm"
    approx = source / "approx"
    spu = root / "vendor/ps3recomp/runtime/spu"
    sdk_include = root / "vendor/ps3recomp/include"
    windows = os.name == "nt"

    compiler = (
        args.compiler
        or os.environ.get("MV_CLANG")
        or os.environ.get("CC")
        or shutil.which("clang-cl" if windows else "cc")
    )
    if not compiler:
        raise RuntimeError("Set --compiler, MV_CLANG, or CC to a native C compiler")
    msvc = is_msvc_style(compiler)

    out_dir = base / Path(compiler).stem.lower()
    out_dir.mkdir(parents=True, exist_ok=True)
    log_path = out_dir / "build.log"
    log_path.write_text("", encoding="utf-8")

    inc = [
        ("/I" if msvc else "-I") + str(p)
        for p in (source, approx, spu, sdk_include)
    ]
    obj_ext = ".obj" if msvc else ".o"

    if msvc:
        exact_flags = ["/std:c17", "/O2", "/fp:strict", *inc]
        simd_flags = ["/std:c17", "/O2", *inc]
        approx_flags = ["/std:c17", "/O2", "/W4", "/WX", *inc]
        fixture_flags = ["/std:c17", "/O2", "/W4", "/WX", *inc]
    else:
        exact_flags = ["-std=gnu17", "-O2", "-ffp-contract=off", "-frounding-math", *inc]
        simd_flags = ["-std=gnu17", "-O2", *inc]
        approx_flags = ["-std=gnu17", "-O2", "-Wall", "-Wextra", "-Werror", *inc]
        fixture_flags = ["-std=gnu17", "-O2", "-Wall", "-Wextra", "-Werror", *inc]

    exact_obj = out_dir / ("visibility_batch" + obj_ext)
    simd_obj = out_dir / ("spu_float_simd" + obj_ext)
    approx_obj = out_dir / ("visibility_batch_fast" + obj_ext)
    fixture_obj = out_dir / ("approx_visibility" + obj_ext)
    exe = out_dir / ("fixture.exe" if windows else "fixture")

    compile_obj(compiler, msvc, exact_flags, source / "visibility_batch.c", exact_obj, out_dir, log_path)
    compile_obj(compiler, msvc, simd_flags, spu / "spu_float_simd.c", simd_obj, out_dir, log_path)
    compile_obj(compiler, msvc, approx_flags, approx / "visibility_batch_fast.c", approx_obj, out_dir, log_path)
    compile_obj(compiler, msvc, fixture_flags, root / "scripts/fixtures/approx_visibility.c", fixture_obj, out_dir, log_path)
    link_exe(compiler, msvc, [exact_obj, simd_obj, approx_obj, fixture_obj], exe, out_dir, log_path)

    res = subprocess.run([str(exe), str(args.iters)], cwd=out_dir, capture_output=True, text=True)
    (out_dir / "run.log").write_text(res.stdout + res.stderr, encoding="utf-8")
    if res.returncode != 0 or "PASS approx_visibility" not in res.stdout:
        raise RuntimeError(f"approx visibility fixture failed\n{res.stdout}{res.stderr}")
    for line in res.stdout.strip().splitlines():
        print(line)


if __name__ == "__main__":
    main()
