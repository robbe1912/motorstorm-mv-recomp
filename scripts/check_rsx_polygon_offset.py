"""Exercise actual polygon decoding, full guest PSO identity and API conversion."""

from pathlib import Path
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[1]
VIDEO = ROOT / "vendor/ps3recomp/libs/video"
OUT = ROOT / "build/self-tests/polygon-offset"
HARNESS = r"""

#include <stdio.h>
#include <string.h>
typedef unsigned int u32;
typedef unsigned long long u64;
typedef int INT;
typedef struct {
    INT DepthBias;
    float DepthBiasClamp, SlopeScaledDepthBias;
} D3D12_RASTERIZER_DESC;
#define NV4097_SET_POLY_OFFSET_FILL_ENABLE 0x0A68
#define NV4097_SET_POLYGON_OFFSET_SCALE_FACTOR 0x0A78
#define NV4097_SET_POLYGON_OFFSET_BIAS 0x0A7C
typedef struct {
    int cull_face_enable;
    u32 cull_face, front_face;
    int poly_offset_fill;
    float poly_offset_factor, poly_offset_units;
} rsx_state;
#include "rsx_res_scale.h"
/* What the targets of a draw are: scale_groups of the renderer, which has a check of its own. */
enum { SCALE_TITLE, SCALE_SHADOW, SCALE_TURNED, SCALE_PICTURE = SCALE_TURNED + 4, SCALE_DISPLAY = SCALE_PICTURE + 4 };
typedef struct { u32 scale_group; } D3D12DrawRecord;
typedef struct {
    u64 bias_key;
    u32 vs_idx, vs_hash, gen, blend, nrt, rtfmt, exp32, ucode_hash, cmask, cull, cube_mask;
    u64 alias_key, ds_key, native_depth_key;
    u32 fp_addr, alpha_key, unnorm_key;
} Entry;
static struct {
    Entry vp_fp[1];
    u32 vp_gen;
    rsx_res_ratio shadow_scale;
} s_d3d;
static int decode(rsx_state *state, u32 method, u32 data) { @DECODE@ return 1; }
@KEY@
static int matches(u64 bias_key) {
    int i = 0, vs_idx = 0, nrt = 0, exp32 = 0;
    u32 vs_hash = 0, blend = 0, rtfmt = 0, uhash = 0, cmask = 0, cull = 0, cube_mask = 0;
    u64 alias_key = 0, ds_key = 0, native_depth_key = 0, ucode_hash = 0;
    u32 fp_addr = 0, alpha_key = 0, unnorm_key = 0;
    return @MATCH@;
}
static u32 bits(float v) {
    u32 u;
    memcpy(&u, &v, 4);
    return u;
}
#define CHECK(condition)                                                                           \
    do {                                                                                           \
        if (!(condition)) {                                                                        \
            fprintf(stderr, "FAIL line %d: %s\n", __LINE__, #condition);                           \
            return 1;                                                                              \
        }                                                                                          \
    } while (0)
int main(void) {
    struct {
        float factor, units;
        INT expected;
    } cases[] = {{2, 0, 0},
                 {1, 1, 1},
                 {-1.5f, -4, -4},
                 {0, 2047, 2047},
                 {0.015625f, 0, 0},
                 {2.00390625f, 65536, 65536},
                 {0.00000011920928955078125f, -65536, -65536},
                 {0, 2147483648.0f, 2147483647},
                 {0, -2147483648.0f, (-2147483647 - 1)},
                 {0, 2147483520.0f, 2147483520},
                 {1, 0.5f, 1},
                 {1, -0.5f, -1}};
    for (unsigned i = 0; i < sizeof(cases) / sizeof(cases[0]); ++i) {
        rsx_state state = {0};
        state.front_face = 0x0901;
        state.cull_face = 0x0405;
        CHECK(!decode(&state, NV4097_SET_POLY_OFFSET_FILL_ENABLE, 1));
        CHECK(!decode(&state, NV4097_SET_POLYGON_OFFSET_SCALE_FACTOR, bits(cases[i].factor)));
        CHECK(!decode(&state, NV4097_SET_POLYGON_OFFSET_BIAS, bits(cases[i].units)));
        u64 key = rsx_polygon_offset_key(&state);
        CHECK((u32)(key >> 32) == bits(cases[i].factor) && (u32)key == bits(cases[i].units));
        D3D12_RASTERIZER_DESC raster = {123, 123, 123};
        rsx_polygon_depth_bias(key, &raster);
        CHECK(raster.DepthBias == cases[i].expected &&
              bits(raster.SlopeScaledDepthBias) == bits(cases[i].factor) &&
              raster.DepthBiasClamp == 0);
        CHECK(rsx_cull_key(&state) == 4);
        state.cull_face_enable = 1;
        CHECK(rsx_cull_key(&state) == 5);
        state.poly_offset_fill = 0;
        CHECK(rsx_polygon_offset_key(&state) == 0);
        raster = (D3D12_RASTERIZER_DESC){123, 123, 123};
        rsx_polygon_depth_bias(0, &raster);
        CHECK(!raster.DepthBias && !raster.SlopeScaledDepthBias && !raster.DepthBiasClamp);
    }
    rsx_state state = {0};
    state.poly_offset_fill = 1;
    state.poly_offset_factor = 2;
    u64 first = rsx_polygon_offset_key(&state);
    state.poly_offset_factor = 2.00390625f;
    u64 second = rsx_polygon_offset_key(&state);
    CHECK(first != second);
    s_d3d.vp_fp[0].bias_key = first;
    CHECK(matches(first) && !matches(second));
    state.poly_offset_factor = 2;
    state.poly_offset_units = 0.25f;
    second = rsx_polygon_offset_key(&state);
    CHECK(first != second && !matches(second));
    /* A shadow map of another size: the factor follows the size, the units stay. */
    struct {
        u32 num, den;
        u32 group;
        float factor, units, expected;
    } maps[] = {{2, 1, SCALE_SHADOW, 2, 8, 4}, {1, 2, SCALE_SHADOW, 2, 8, 1}, {4, 1, SCALE_SHADOW, -1.5f, -4, -6}, {2, 1, SCALE_TITLE, 2, 8, 2},
                {2, 1, SCALE_PICTURE, 2, 8, 2}, {1, 1, SCALE_SHADOW, 2, 8, 2}, {2, 1, SCALE_SHADOW, 0, 8, 0}};
    for (unsigned i = 0; i < sizeof(maps) / sizeof(maps[0]); ++i) {
        D3D12DrawRecord dr = {maps[i].group};
        s_d3d.shadow_scale = (rsx_res_ratio){maps[i].num, maps[i].den};
        state.poly_offset_factor = maps[i].factor;
        state.poly_offset_units = maps[i].units;
        u64 key = dr_shadow_offset_key(&dr, rsx_polygon_offset_key(&state));
        CHECK((u32)(key >> 32) == bits(maps[i].expected) && (u32)key == bits(maps[i].units));
        CHECK(dr_shadow_offset_key(&dr, 0) == 0);
    }
    puts("PASS 12 decode/API cases, exact float identity, winding, disabled state and actual cache "
         "predicate, and the offset in shadow maps of other sizes");
    return 0;
}
"""


def parts(backend, commands):
    start = backend.index("static u32 rsx_cull_key(")
    key = backend[start : backend.index("\nstatic u32 rsx_blend_key(", start)]
    decode = re.search(
        r"    /\* Polygon offset: fill enable.*?OFFSET_BIAS\) \{.*?return 0;\n    \}\n",
        commands,
        re.S,
    )
    assert decode, "polygon decoder absent"
    start = backend.index("static int vp_fp_entry_matches(")
    end = backend.index("\n}\n", start)
    match = re.search(r"return (.*?);", backend[start:end], re.S)
    assert match, "cache predicate absent"
    return (
        HARNESS.replace("@KEY@", key)
        .replace("@DECODE@", decode[0])
        .replace("@MATCH@", match[1].replace("q->", "s_d3d.vp_fp[i]."))
    )


def audit(backend):
    assert (
        backend.count("    rsx_polygon_depth_bias(bias_key, &pd.RasterizerState);") == 1
    ), "PSO hookup"
    assert (
        backend.count("dr->bias_key = rsx_polygon_offset_key(s_d3d.current_rsx_state);")
        == 3
    ), "record capture"
    assert (
        "recipe.bias=bias_key;" in backend and "key.bias_key = bias_key;" in backend
    ), "stored identity"
    scaled = backend.index("    bias_key = dr_shadow_offset_key(dr, bias_key);\n")
    assert scaled < backend.index("recipe.bias=bias_key;") and scaled < backend.index("key.bias_key = bias_key;"), "offset in a shadow map"
    assert backend.count("dr->cull, dr->bias_key,") == 2, "replay/prefetch arguments"
    assert "pv->bias_key == rsx_polygon_offset_key(state)" in backend, "merged identity"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler")
    args = parser.parse_args()
    if os.name == "nt" and not args.compiler:
        from project import build_environment
        os.environ.update(build_environment())
    compiler = (
        args.compiler
        or os.environ.get("MV_CLANG")
        or os.environ.get("CC")
        or ("clang-cl" if os.name == "nt" else "cc")
    )
    compiler = shutil.which(compiler) or compiler
    msvc = Path(compiler).name.lower() in ("cl", "cl.exe", "clang-cl", "clang-cl.exe")
    OUT.mkdir(parents=True, exist_ok=True)
    backend = (VIDEO / "rsx_d3d12_backend.c").read_text(encoding="utf-8")
    commands = (VIDEO / "rsx_commands.c").read_text(encoding="utf-8")
    audit(backend)
    results = []

    def run(name, b, c):
        source = OUT / (name + ".c")
        source.write_text(parts(b, c), encoding="utf-8")
        exe = OUT / (name + (".exe" if os.name == "nt" else ""))
        command = (
            [
                compiler,
                "/nologo",
                "/std:c17",
                "/D_CRT_SECURE_NO_WARNINGS",
                "/I" + str(VIDEO),
                str(source),
                "/Fe" + str(exe),
            ]
            if msvc
            else [
                compiler,
                "-std=c17",
                "-O2",
                "-I" + str(VIDEO),
                "-fsanitize=undefined,float-cast-overflow",
                str(source),
                "-o",
                str(exe),
            ]
        )
        built = subprocess.run(command, cwd=OUT, capture_output=True, text=True)
        (OUT / (name + "-build.log")).write_text(
            built.stdout + built.stderr, encoding="utf-8"
        )
        assert not built.returncode, built.stderr
        tested = subprocess.run([str(exe)], capture_output=True, text=True)
        (OUT / (name + "-run.log")).write_text(
            tested.stdout + tested.stderr, encoding="utf-8"
        )
        results.append(
            {"name": name, "command": command, "returncode": tested.returncode}
        )
        return tested

    result = run("production", backend, commands)
    assert not result.returncode, result.stdout + result.stderr
    mutants = {
        "decode-dropped": (
            backend,
            commands.replace(
                "state->poly_offset_fill = data ? 1 : 0;",
                "state->poly_offset_fill = 0;",
            ),
        ),
        "factor-quantized": (
            backend.replace(
                "memcpy(&rd->SlopeScaledDepthBias, &factor_bits, sizeof factor_bits);",
                "memcpy(&rd->SlopeScaledDepthBias, &factor_bits, sizeof factor_bits); rd->SlopeScaledDepthBias = (float)(int)(rd->SlopeScaledDepthBias * 16) / 16;",
            ),
            commands,
        ),
        "units-clamped": (
            backend.replace(
                "rd->DepthBiasClamp = 0.0f;",
                "if (rd->DepthBias > 2047) rd->DepthBias = 2047; rd->DepthBiasClamp = 0.0f;",
            ),
            commands,
        ),
        "map-offset-omitted": (
            backend.replace("    factor *= rsx_res_scale_factor(s_d3d.shadow_scale);\n", ""),
            commands,
        ),
        "every-target-scaled": (
            backend.replace(" || dr->scale_group != SCALE_SHADOW) return key;", ") return key;"),
            commands,
        ),
        "units-scaled": (
            backend.replace("return ((u64)bits << 32) | (u32)key;", "return ((u64)bits << 32) | bits;"),
            commands,
        ),
        "no-offset-scaled": (
            backend.replace("if (!key || s_d3d.shadow_scale.num ==", "if (s_d3d.shadow_scale.num ==").replace("factor *= rsx_res", "factor = (factor ? factor : 1) * rsx_res"),
            commands,
        ),
        "cache-omitted": (
            backend.replace("q->bias_key == bias_key &&", "1 &&"),
            commands,
        ),
        "winding-omitted": (
            backend.replace(
                "u32 key = st->front_face == 0x0901u ? 4u : 0u;", "u32 key = 0;"
            ),
            commands,
        ),
    }
    for name, (b, c) in mutants.items():
        assert b != backend or c != commands, name
        result = run(name, b, c)
        assert result.returncode, name + " survived"
    line = "    bias_key = dr_shadow_offset_key(dr, bias_key);\n"
    for order in (backend.replace(line, ""), backend.replace(line, "") + line):
        try:
            audit(order)
        except (AssertionError, ValueError):
            pass
        else:
            raise AssertionError("wiring control survived: " + line)
    for old in (
        "rsx_polygon_depth_bias(bias_key, &pd.RasterizerState);",
        "dr->bias_key = rsx_polygon_offset_key(s_d3d.current_rsx_state);",
        "recipe.bias=bias_key;",
        "key.bias_key = bias_key;",
        "dr->cull, dr->bias_key,",
        "pv->bias_key == rsx_polygon_offset_key(state)",
    ):
        try:
            audit(backend.replace(old, old.replace("bias_key", "missing_bias_key"), 1))
        except AssertionError:
            pass
        else:
            raise AssertionError("wiring control survived: " + old)
    report = {
        "results": results,
        "compiled_mutants": list(mutants),
        "wiring_controls": 6,
        "backend_sha256": hashlib.sha256(backend.encode()).hexdigest(),
    }
    (OUT / "result.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(
        result.stdout.strip()
        if result.returncode == 0
        else "PASS polygon offset, nine compiled mutants and six wiring controls"
    )


if __name__ == "__main__":
    main()
