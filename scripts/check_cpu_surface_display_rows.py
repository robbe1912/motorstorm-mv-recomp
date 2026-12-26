"""Compile the production row count of recorded display draws, plus mutants."""

import os
from pathlib import Path
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[1]
VIDEO = ROOT / "vendor/ps3recomp/libs/video"
FIXTURE = """#include <stdint.h>
#include <stdio.h>
#include "rsx_surface_samples.h"
typedef uint32_t u32;
typedef struct D3D12DrawRecord { u32 rt_off, rt_h; } D3D12DrawRecord;
typedef struct rsx_state {
    u32 surface_format, surface_clip_x, surface_clip_y, surface_clip_w, surface_clip_h;
} rsx_state;
/* PRODUCTION */
static int failed;
static void expect(const char *what, u32 got, u32 want) {
    if (got != want) { fprintf(stderr, "FAIL: %s: %u, not %u\\n", what, got, want); failed = 1; }
}
int main(void) {
    rsx_state st = {0x08, 0, 0, 1280, 720};
    D3D12DrawRecord display = {0, 0}, target = {0x1000, 256}, unknown = {0x1000, 0}, sized = {0, 512};
    expect("display draw", cpu_surface_recorded_height(&display, &st), 720);
    expect("target with a height", cpu_surface_recorded_height(&target, &st), 256);
    expect("target without a height", cpu_surface_recorded_height(&unknown, &st), 0);
    expect("display draw with a height", cpu_surface_recorded_height(&sized, &st), 512);
    expect("no state", cpu_surface_recorded_height(&display, NULL), 0);
    st.surface_clip_y = 16;
    expect("clip origin", cpu_surface_recorded_height(&display, &st), 736);
    st.surface_clip_y = 0; st.surface_format = 0x4008;
    expect("two sample rows", cpu_surface_recorded_height(&display, &st), 1440);
    st.surface_format = 0x3008;
    expect("two sample columns", cpu_surface_recorded_height(&display, &st), 720);
    st.surface_format = 0xF008;
    expect("unknown sample layout", cpu_surface_recorded_height(&display, &st), 0);
    st.surface_format = 0x08; st.surface_clip_h = 0;
    expect("no clip height", cpu_surface_recorded_height(&display, &st), 0);
    if (!failed) puts("PASS: rows of recorded display draws");
    return failed;
}
"""
MUTANTS = [
    ("offscreen-uses-clip", " || draw->rt_off", ""),
    ("ignores-own-height", "draw->rt_h || draw->rt_off", "draw->rt_off"),
    ("ignores-clip-origin", "st->surface_clip_y+st->surface_clip_h", "st->surface_clip_h"),
    ("ignores-samples", "&width,&height)?height:0", "&width,&width)?height:0"),
    ("guesses-unknown-layout", "?height:0", "?height:st->surface_clip_h"),
]


def main():
    source = (VIDEO / "rsx_cpu_surface.inc").read_text(encoding="utf-8")
    start = source.index("static u32 cpu_surface_recorded_height(")
    production = source[start : source.index("\n}\n", start) + 3]
    capture = source[source.index("static void cpu_surface_capture(") :]
    assert "u32 rows=cpu_surface_recorded_height(draw,st);" in capture, "capture asks for the rows"
    out = ROOT / "build/self-tests/cpu-surface-display-rows"
    compiler = os.environ.get("MV_CLANGXX") or os.environ.get("CC") or (
        "clang-cl" if os.name == "nt" else shutil.which("clang") or "cc")
    msvc = Path(compiler).name.lower() in {"cl", "cl.exe", "clang-cl", "clang-cl.exe"}

    def run(name, code):
        folder = out / name
        folder.mkdir(parents=True, exist_ok=True)
        c, exe = folder / "check.c", folder / ("check.exe" if os.name == "nt" else "check")
        c.write_text(FIXTURE.replace("/* PRODUCTION */", code), encoding="utf-8")
        if msvc:
            cmd = [compiler, "/nologo", "/O2", "/std:c17", "/I" + str(VIDEO), str(c),
                   "/Fo" + str(folder) + os.sep, "/Fe" + str(exe)]
        else:
            cmd = [compiler, "-x", "c", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
                   "-I" + str(VIDEO), str(c), "-o", str(exe)]
        built = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        assert built.returncode == 0, name + "\n" + built.stdout + built.stderr
        return subprocess.run([str(exe)], capture_output=True, text=True, timeout=60)

    result = run("actual", production)
    print(result.stdout + result.stderr, end="")
    assert result.returncode == 0
    for name, before, after in MUTANTS:
        assert production.count(before) == 1, name
        assert run(name, production.replace(before, after)).returncode, "mutant passed: " + name
    print(f"PASS: {len(MUTANTS)} mutants rejected")


if __name__ == "__main__":
    main()
