"""Random model test of the remembered free ranges of marked guest memory, plus mutants."""

import os
from pathlib import Path
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = r"""#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdatomic.h>
typedef uint32_t u32; typedef uint64_t u64;
#define E_INVALIDARG (-1)
typedef struct OffRT { void *res; u32 off, cpu_address, cpu_pitch, h; u64 gpu_generation, cpu_generation; } OffRT;
static OffRT surfaces[40];
static struct { OffRT *off_rt; } s_d3d = {surfaces};
#define CPU_SURFACE_CAPACITY 40
static void cpu_surface_fail(const char *what, int code) { fprintf(stderr, "FAIL: %s %d\n", what, code); exit(1); }
static int s_cpu_surface_stale_count;
static int cpu_surface_stale_listed(u32 off) { (void)off; return 0; }
static struct { int (*serve)(u32 address, u32 bytes); int (*owned)(u32 offset); } s_cpu_surface_deform;
/* PRODUCTION */
static u32 seed = 1;
static u32 draw(u32 n) { seed ^= seed << 13; seed ^= seed >> 17; seed ^= seed << 5; return seed % n; }
#define SPACE 0x8000u
static struct { u32 begin, end; } recorded[4096];
static unsigned recorded_count; static int unknown;
static int meets(u32 a, u32 n, u64 b, u64 e) { return b < e && a < e && (u64)a + n > b; }
/* The answer of a full search. whole: one surface holds each byte, or none meets it. */
static int truth(u32 a, u32 n, int *whole) {
    int current = !unknown, touched = 0; *whole = 1;
    for (unsigned i = 0; i < recorded_count; i++) if (meets(a, n, recorded[i].begin, recorded[i].end)) current = 0;
    for (int i = 0; i < CPU_SURFACE_CAPACITY; i++) {
        OffRT *r = &surfaces[i]; u64 b = r->cpu_address, e = b + (u64)r->cpu_pitch * r->h;
        if (!r->res || !r->cpu_address || !meets(a, n, b, e)) continue;
        if (touched++ || a < b || (u64)a + n > e) *whole = 0;
        if (r->cpu_pitch && r->gpu_generation && r->cpu_generation != r->gpu_generation) current = 0;
    }
    return current;
}
static void record(u32 address, u32 pitch, u32 rows) {
    cpu_surface_pending_add(address, pitch, rows);
    if (!rows) unknown = 1;
    else { recorded[recorded_count].begin = address; recorded[recorded_count++].end = address + pitch * rows; }
}
int main(void) {
    static const u32 sizes[] = {1, 2, 4, 8, 16, 128};
    unsigned long free_hits = 0, surface_hits = 0, remembered = 0;
    s_cpu_surface_fast = s_cpu_surface_write_sync = 1;
    for (unsigned step = 0; step < 600000; step++) {
        u32 op = draw(100); OffRT *r = &surfaces[draw(draw(8) ? 6 : CPU_SURFACE_CAPACITY)];
        if (op < 2) { r->res = r; r->cpu_address = 0x100 + draw(SPACE / 128) * 128; r->cpu_pitch = 128; r->h = 1 + draw(16);
            r->gpu_generation = 1 + draw(3); r->cpu_generation = draw(4); cpu_surface_view_update(r); }
        else if (op < 3) { r->res = NULL; cpu_surface_view_update(r); }
        else if (op < 6) { r->gpu_generation++; cpu_surface_view_update(r); }
        else if (op < 9) { r->cpu_generation = r->gpu_generation; cpu_surface_view_update(r); }
        else if (op < 11 && recorded_count < 60) { u32 at = 0x100 + draw(SPACE / 128) * 128, rows = draw(40) ? 1 + draw(8) : 0; record(at, 128, rows); }
        else if (op < 13) { cpu_surface_batch_submitted(); recorded_count = 0; unknown = 0; }
        else {
            static u32 last[2]; int write = (int)draw(2), whole; u32 n = sizes[draw(6)];
            u32 a = draw(4) ? last[write] + draw(64) : draw(SPACE); last[write] = a;
            CpuSurfaceView *near_view = s_cpu_surface_near[write].view;
            if (near_view) cpu_surface_view_store(&near_view->noted, 0);
            int right = truth(a, n, &whole), quick = cpu_surface_near_current(write, a, n);
            if (quick && !right) { fprintf(stderr, "FAIL: step %u: remembered range serves %x+%u too early\n", step, a, n); return 1; }
            if (near_view && cpu_surface_view_load(&near_view->noted) && (write || !meets(a, n, near_view->begin, near_view->end))) {
                fprintf(stderr, "FAIL: step %u: %x+%u asks for a copy of a surface it does not read\n", step, a, n); return 1; }
            remembered += (unsigned)quick;
            int found = cpu_surface_near_find(write, a, n);
            if (found && !right) { fprintf(stderr, "FAIL: step %u: scan serves %x+%u too early\n", step, a, n); return 1; }
            if (right && whole && !found) { fprintf(stderr, "FAIL: step %u: %x+%u needs no wait\n", step, a, n); return 1; }
            if (found) { if (s_cpu_surface_near[write].view) surface_hits++; else free_hits++; }
        }
    }
    if (free_hits < 10000 || surface_hits < 1000 || remembered < 10000) { fprintf(stderr, "FAIL: weak test %lu %lu %lu\n", free_hits, surface_hits, remembered); return 1; }
    printf("PASS: remembered ranges: free %lu, one surface %lu, without a scan %lu\n", free_hits, surface_hits, remembered);
    return 0;
}
"""
MUTANTS = [
    ("moved-view-keeps-version", "    if(moved)cpu_surface_extent_changed();\n", "    (void)moved;\n"),
    ("new-target-keeps-version", "    cpu_surface_view_store(&s_cpu_surface_pending_count,count+1);\n    cpu_surface_extent_changed();\n",
     "    cpu_surface_view_store(&s_cpu_surface_pending_count,count+1);\n"),
    ("longer-target-keeps-version", "        if(begin<first || end>last)cpu_surface_extent_changed();\n", ""),
    ("unknown-target-keeps-version", "    if(!height){cpu_surface_view_store(&s_cpu_surface_pending_overflow,1);cpu_surface_extent_changed();return;}",
     "    if(!height){cpu_surface_view_store(&s_cpu_surface_pending_overflow,1);return;}"),
    ("ignores-version", " || n->version!=cpu_surface_view_load(&s_cpu_surface_extent_version))return 0;", ")return 0;"),
    ("ignores-ready", "(sequence&1) || !cpu_surface_view_load(&n->view->ready) || ", "(sequence&1) || "),
    ("ignores-end", " || (u64)address+bytes>n->end", " || !bytes"),
    ("ignores-unknown", "    if(unknown || meets)return 0;\n", "    (void)unknown;if(meets)return 0;\n"),
    ("ignores-recorded", "    if(unknown || meets)return 0;\n", "    (void)meets;if(unknown)return 0;\n"),
    ("two-surfaces", "        if(n.view)return 0;\n", ""),
    ("range-of-surface", "    if(n.view){if(first>n.begin)n.begin=first;if(last<n.end)n.end=last;}\n", "    (void)first;(void)last;\n"),
    ("store-asks-for-copy", "    if(!write && !cpu_surface_view_load(&n->view->noted))", "    if(!cpu_surface_view_load(&n->view->noted))"),
    ("free-range-too-long", "    else if(begin<n->end)n->end=begin;\n", ""),
    ("free-range-too-early", "    if(end<=address){if(end>n->begin)n->begin=end;}\n    else ", "    if(end<=address)return 0;\n    "),
]


def main():
    source = (ROOT / "vendor/ps3recomp/libs/video/rsx_cpu_surface.inc").read_text(encoding="utf-8")

    def part(first, last):
        assert source.count(first) == 1, first
        start = source.index(first)
        return source[start : source.index(last, start)]

    production = "\n".join([
        part("typedef struct CpuSurfaceView {", "/* One client read of guest bytes [address"),
        "static _Atomic u64 s_cpu_surface_pending_sequence;",
        part("/* What a client thread found at its last scan", "static int cpu_surface_fast_request("),
        part("/* Renderer thread only: one client-visible view", "/* Renderer thread. r left its slot."),
        part("#define CPU_SURFACE_PENDING_MAX", "static int s_cpu_surface_prompt;"),
        part("static void cpu_surface_pending_insert(", "static int cpu_surface_pending_overlaps("),
        part("/* One step of the scan of cpu_surface_near_find", "/* Client thread. 1 when the renderer holds nothing for the bytes"),
        part("static void cpu_surface_batch_submitted(void) {", "static void cpu_surface_service_ready("),
    ])
    request = part("static void cpu_surface_request(", "\n}\n")
    queue = part("static void cpu_surface_queue(", "\n}\n")
    first = request.index("cpu_surface_near_current(write,address,bytes)")
    assert (request.index("s_cpu_surface_thread") < first < request.index("cpu_surface_near_find(1,address,bytes)")
            < request.index("cpu_surface_write_clear(address,bytes)") < request.index("cpu_surface_stale_request(")
            < request.index("cpu_surface_near_find(0,address,bytes)")
            < request.index("cpu_surface_queue(address,bytes,write,client_thread);")), "order of the client paths"
    assert "CreateEventA(" in queue and "CreateEventA(" not in request, "a client waits for the renderer only in cpu_surface_queue"
    assert "&& !s_cpu_surface_profile" in request, "the profile counts each access"
    out = ROOT / "build/self-tests/cpu-surface-near"
    compiler = os.environ.get("MV_CLANGXX") or os.environ.get("CC") or (
        "clang-cl" if os.name == "nt" else shutil.which("clang") or "cc")
    msvc = Path(compiler).name.lower() in {"cl", "cl.exe", "clang-cl", "clang-cl.exe"}

    def run(name, code):
        folder = out / name
        folder.mkdir(parents=True, exist_ok=True)
        c, exe = folder / "check.c", folder / ("check.exe" if os.name == "nt" else "check")
        c.write_text(FIXTURE.replace("/* PRODUCTION */", code), encoding="utf-8")
        if msvc:
            cmd = [compiler, "/nologo", "/O2", "/std:c17", str(c), "/Fo" + str(folder) + os.sep, "/Fe" + str(exe)]
        else:
            cmd = [compiler, "-x", "c", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-Wno-unused-function",
                   "-Wno-unused-variable", str(c), "-o", str(exe)]
        built = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        assert built.returncode == 0, name + "\n" + built.stdout + built.stderr
        return subprocess.run([str(exe)], capture_output=True, text=True, timeout=60)

    result = run("actual", production)
    print(result.stdout + result.stderr, end="")
    assert result.returncode == 0
    for name, before, after in MUTANTS:
        assert production.count(before) == 1, (name, production.count(before))
        assert run(name, production.replace(before, after)).returncode, "mutant passed: " + name
    print(f"PASS: {len(MUTANTS)} mutants rejected")


if __name__ == "__main__":
    main()
