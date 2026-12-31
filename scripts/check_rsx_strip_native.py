"""Check RSX_STRIP_NATIVE: a long non-indexed strip draws as a D3D12 strip.

Compiles the production D3D12 backend with a scene of strips, a fan and a
triangle list, and draws it headless with the switch off and on, with and
without the vertex cache. The pixels must be equal, and the records must hold
the strip vertices once. Mutants of the backend must fail. Windows only; WARP
by default (--hardware uses the default adapter).
"""
import argparse
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent.parent
VIDEO = ROOT / "vendor/ps3recomp/libs/video"
FIXTURES = ROOT / "scripts/fixtures"
SOURCES = ("rsx_commands.c", "rsx_vertex_fetch.c", "rsx_vertex_compact.c", "rsx_dispatch.c",
           "rsx_vp_decompiler.c", "rsx_fp_decompiler.c", "rsx_texture_layout.c")
LIBRARIES = ("d3d12.lib", "dxgi.lib", "dxguid.lib", "d3dcompiler.lib", "user32.lib", "gdi32.lib", "bcrypt.lib")
MUTANTS = (
    ("replay-keeps-list-topology", "if (dr->topology != bound_vp_topo) {", "if (0) {"),
    ("replay-never-returns-to-lists", "bound_vp_topo = dr->topology;", "bound_vp_topo = RSX_TOPOLOGY_TRIANGLES;"),
    ("record-says-list", "dr->topology       = strip_native ? RSX_TOPOLOGY_TRIANGLE_STRIP : RSX_TOPOLOGY_TRIANGLES;",
     "dr->topology       = RSX_TOPOLOGY_TRIANGLES;"),
    ("short-strips-too", "#define RSX_STRIP_NATIVE_MIN 8u", "#define RSX_STRIP_NATIVE_MIN 3u"),
    ("cache-expands-the-strip", "(strip_native ? 3 : 1)", "1"),
    # Without the vertex cache, and with it for a draw that goes to the ring.
    ("ring-expands-the-strip", "emitted = (primitive == RSX_PRIMITIVE_TRIANGLES || strip_native)", "emitted = (primitive == RSX_PRIMITIVE_TRIANGLES)"),
    ("cache-ring-expands-the-strip", "return kind == 1 || kind == 2 ? upload_strip_vp(", "return kind ? upload_strip_vp("),
)
# The switch: these must fail with this value of it.
SWITCH_MUTANTS = (
    ("on-without-the-switch", "0", "return value && value[0] == '1' && !value[1];\n}\n", "(void)value; return 1;\n}\n"),
    ("on-for-every-value", "10", "return value && value[0] == '1' && !value[1];\n}\n", "return value && value[0] == '1';\n}\n"),
    ("off-with-the-switch", "1", "return value && value[0] == '1' && !value[1];\n}\n", "(void)value; return 0;\n}\n"),
)


def compile_scene(env: dict[str, str], out: Path, text: str | None = None) -> Path:
    """The scene with the backend, or with the mutant text of the backend."""
    out.mkdir(parents=True)
    vendor = ROOT / "vendor/ps3recomp"
    includes = [vendor / "include", vendor / "runtime", vendor / "libs", VIDEO]
    if text is not None:
        (out / "rsx_d3d12_backend.c").write_text(text, encoding="utf-8")
        includes.insert(0, out)
    exe = out / "strip_native.exe"
    command = [env["MV_CLANG"], "/nologo", "/TC", "/std:c17", "/O1", "/w", "/D_CRT_SECURE_NO_WARNINGS",
               *[f"/I{path}" for path in includes],
               str(FIXTURES / "rsx_strip_native_gpu.c"), str(FIXTURES / "rsx_strip_native_stubs.c"),
               *[str(VIDEO / name) for name in SOURCES],
               f"/Fo{out}{os.sep}", f"/Fe{exe}", "/link", *LIBRARIES]
    result = subprocess.run(command, env=env, capture_output=True, text=True, timeout=300)
    if result.returncode:
        sys.stderr.write(result.stdout + result.stderr)
        raise RuntimeError(f"{out.name}: compile failed")
    return exe


def draw(env: dict[str, str], exe: Path, native: int, cache: int, warp: bool, value: str | None = None) -> bytes | None:
    """The BMP of the last frame, or None when the scene refuses its records. `value`: the text of the switch, if it is another one."""
    run_env = {k: v for k, v in env.items() if not k.startswith(("RSX_", "D3D12_", "CELLMARK_"))}
    capture = exe.parent / f"capture-{native}{cache}{value or ''}"
    run_env.update(RSX_HEADLESS="1", D3D12_DBG="1", RSX_CAP="2:1:1", RSX_CAP_SCREEN_ONLY="1",
                   RSX_CAP_DIR=str(capture), RSX_STRIP_NATIVE=value or str(native), RSX_VC_CACHE=str(cache))
    if warp:
        run_env["RSX_D3D12_WARP"] = "1"
    result = subprocess.run([str(exe), str(native)], env=run_env, capture_output=True, text=True, timeout=120)
    if result.returncode:
        if "CHECK failed" not in result.stderr:
            sys.stderr.write(result.stdout + result.stderr)
            raise RuntimeError(f"{exe.parent.name}: scene stopped with {result.returncode}")
        return None
    images = list(capture.rglob("backbuffer.bmp"))
    if len(images) != 1:
        raise RuntimeError(f"{exe.parent.name}: {len(images)} captured images, expected 1")
    return images[0].read_bytes()


def distinct_colours(bmp: bytes) -> int:
    start = int.from_bytes(bmp[10:14], "little")
    size = int.from_bytes(bmp[28:30], "little") // 8
    return len({bmp[i:i + 3] for i in range(start, len(bmp) - 2, size)})


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hardware", action="store_true", help="Use the default adapter instead of WARP.")
    args = parser.parse_args()
    if os.name != "nt":
        print("SKIP: D3D12 needs Windows")
        return 0
    sys.path.insert(0, str(ROOT / "scripts"))
    import project
    env = project.build_environment()
    source = (VIDEO / "rsx_d3d12_backend.c").read_text(encoding="utf-8")
    with tempfile.TemporaryDirectory(prefix="ms-strip-native-", ignore_cleanup_errors=True) as tmp:
        exe = compile_scene(env, Path(tmp) / "production")
        images = {(n, c): draw(env, exe, n, c, not args.hardware) for n in (0, 1) for c in (0, 1)}
        images["10"] = draw(env, exe, 0, 0, not args.hardware, "10")   # no value of the switch
        reference = images[0, 0]
        if reference is None or any(image != reference for image in images.values()):
            raise AssertionError("the strips and the expanded lists draw different pixels")
        colours = distinct_colours(reference)
        if colours < 5000:   # each strip is visible: the fan and the list alone give about 1200
            raise AssertionError(f"only {colours} colours: the strips are not visible")
        for name, old, new in MUTANTS:
            if source.count(old) != 1:
                raise RuntimeError(f"mutant {name}: its text is not in the backend once")
            mutant = compile_scene(env, Path(tmp) / name, source.replace(old, new))
            if all(draw(env, mutant, 1, c, not args.hardware) == reference for c in (0, 1)):
                raise AssertionError(f"mutant {name} was not caught")
            print(f"mutant {name}: caught")
        for name, value, old, new in SWITCH_MUTANTS:
            start = source.index("static int strip_native_on(void)")
            if source.count(old, start, start + 200) != 1:
                raise RuntimeError(f"mutant {name}: its text is not in the switch reader")
            mutant = compile_scene(env, Path(tmp) / name, source[:start] + source[start:].replace(old, new, 1))
            if draw(env, mutant, int(value == "1"), 0, not args.hardware, value) == reference:
                raise AssertionError(f"mutant {name} was not caught")
            print(f"mutant {name}: caught")
    print(f"PASS: equal pixels with the switch off and on, with and without the vertex cache; "
          f"{len(MUTANTS) + len(SWITCH_MUTANTS)} mutants caught ({'hardware' if args.hardware else 'WARP'})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
