"""Game-free checks for the switches of the RSX flip pipeline.

The switches are off by default. The launcher passes one with
--rsx-switch RSX_<NAME>=1. This check compiles the production CPU surface
unit (rsx_cpu_surface.inc) and submit_record_capacity of
rsx_d3d12_backend.c against the authored GPU and queue model of
scripts/fixtures/rsx_flip_pipeline.c. For each scenario it:
1. runs the switch off, and a reference build whose new sites are reverted
   to the old statements. The two outputs must be equal.
2. runs the switch on. The new path must run, and the [RSX_FLIP_PIPELINE]
   line of the switch at exit must hold the counts of the scenario.
3. applies text mutants. Each mutant must fail a run or a wiring rule.
Nothing here measures frame time."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / "vendor/ps3recomp"
VIDEO = RUNTIME / "libs/video"
UNIT = VIDEO / "rsx_cpu_surface.inc"
BACKEND = VIDEO / "rsx_d3d12_backend.c"
GCM = VIDEO / "cellGcmSys.c"
HEADER = VIDEO / "rsx_fifo_boundary.h"
FIXTURE = ROOT / "scripts/fixtures/rsx_flip_pipeline.c"
MODEL = ROOT / "scripts/fixtures/cpu_surface_prefetch.c"
SYNC = RUNTIME / "runtime/memory/guest_read_sync.c"
OUT = ROOT / "build/self-tests/rsx-flip-pipeline"

START = "typedef struct CpuSurfaceRequest {"
STOP = "static void cpu_surface_snapshot_trace("
SERVICE = "static void cpu_surface_service("
CAPACITY = "static void submit_record_capacity(void* context, int present)"
MODEL_CUT = "typedef struct {\n  ID3D12Resource *res;"
MODEL_RESUME = "uint8_t *vm_base;"
LINE = re.compile(r"\[RSX_FLIP_PIPELINE\] switch=(\w+) on=(\d) ran=(\d+) fell_back=(\d+) wait_ms=([\d.]+)")

OWNER = """    LONG owner=InterlockedCompareExchange(&s_cpu_surface_thread,thread,0);
    if(owner && owner!=thread)cpu_surface_fail("renderer service thread changed",E_FAIL);
"""
HINT = "    if(s_rsx_flip_head_hint.on) {\n        if(!s_cpu_surface_head) { s_rsx_flip_head_hint.ran++; return%s; }   /* unlocked hint, as in flush_wanted */\n        s_rsx_flip_head_hint.fell_back++;\n    }\n"
HINT_SERVICE = """    /* RSX_HEAD_HINT=1: an empty hint needs no lock. The owner registration
     * above stays first: the other services return until it is done. */
""" + HINT % ""
HINT_PENDING = "    /* RSX_HEAD_HINT=1: an empty queue holds no snapshot. */\n" + HINT % " 0"
CAPTURE = """    /* RSX_SERVICE_AT_BOUNDARY=1: the drain boundary and the pump serve the queue. */
    if(s_rsx_flip_service_boundary.on)s_rsx_flip_service_boundary.ran++;else cpu_surface_service_ready();
"""
BOUNDARY = "    if(s_rsx_flip_service_boundary.on)cpu_surface_service_ready();\n"
SERVICE_READY = "    cpu_surface_service_ready();\n"

TAKE_OLD = "        e->waited++;cpu_surface_fence_block(s_cpu_surface_prefetch_fence,s_cpu_surface_prefetch_event,e->fence,\"prefetch GPU fence wait\");\n"
TAKE_TIMING = """        u64 flip_begin=s_rsx_flip_writer_batch.on?rsx_flip_tick():0;
""" + TAKE_OLD + """        if(flip_begin)s_rsx_flip_writer_batch.wait_ticks+=rsx_flip_tick()-flip_begin;
"""
FALLBACK = """    /* RSX_COPY_INTO_WRITER_BATCH=1: a listed surface takes the old copy path. */
    if(s_rsx_flip_writer_batch.on && cpu_surface_prefetch_entry(r))s_rsx_flip_writer_batch.fell_back++;
"""
UNBIND = "    list->lpVtbl->OMSetRenderTargets(list,0,NULL,TRUE,NULL);\n"
RECORD_INTO_BATCH = "        cpu_surface_prefetch_record(list,e,r);\n"
APPEND_GENERATION = "        CpuSurfacePrefetch *e=s_cpu_surface_prefetch_open[i];OffRT *r=s_cpu_surface_prefetch_open_surface[i];\n        e->generation=r->gpu_generation;e->fence=s_cpu_surface_prefetch_fence_value;e->wanted=0;e->copies++;\n"
APPEND_GENERATION_OLD = "        CpuSurfacePrefetch *e=s_cpu_surface_prefetch_open[i];OffRT *r=s_cpu_surface_prefetch_open_surface[i];\n        e->wanted=0;e->copies++;\n"
APPEND_SWITCH = "    if(!s_rsx_flip_writer_batch.on || !s_cpu_surface_prefetch_count)return;\n"
CAPACITY_OLD = "    record_batch_retire();\n    int saved"
CAPACITY_NEW = """    /* RSX_NO_BATCH_RETIRE=1: with RSX_DRAIN_OVERLAP=1 the next drain and the
     * leading retirement of render_frame retire the batch before its slots
     * are reused. */
    if(s_rsx_flip_no_batch_retire.on&&drain_overlap())s_rsx_flip_no_batch_retire.ran++;
    else { if(s_rsx_flip_no_batch_retire.on)s_rsx_flip_no_batch_retire.fell_back++; record_batch_retire(); }
    int saved"""
PRIOR_OLD = "    profile_begin=cpu_surface_tick();\n    cpu_surface_fence_wait();\n    gpu_scale_drained_all();"
PRIOR_NEW = """    profile_begin=cpu_surface_tick();
    /* RSX_FENCE_NONBLOCK=1: no first wait when every batch that wrote the
     * current generation of the surface is complete. The queue order puts
     * the copy list behind that work. */
    int flip_skip=s_rsx_flip_fence_nonblock.on&&rsx_flip_prior_reached(r);
    if(!flip_skip)cpu_surface_fence_wait();
    gpu_scale_drained_all();"""
PRIOR_GUARD = "    int flip_skip=s_rsx_flip_fence_nonblock.on&&rsx_flip_prior_reached(r);\n"
STAMP_PRIMARY = "if(s_rsx_flip_fence_nonblock.on)s_d3d.off_rt[primary].gpu_fence=RSX_FLIP_WRITER_PENDING;"
SIGNAL_LOOP = "for(int i=0;i<CPU_SURFACE_CAPACITY;i++)if(s_d3d.off_rt[i].gpu_fence==RSX_FLIP_WRITER_PENDING)s_d3d.off_rt[i].gpu_fence=value;"
SIGNAL_LOOP_KEPT = "for(int i=0;i<CPU_SURFACE_CAPACITY;i++)if(s_d3d.off_rt[i].gpu_fence==RSX_FLIP_WRITER_PENDING)(void)value;"

# The new sites of every switch: (file, new text, old text). The reference
# build puts the old text back, which gives the old statements. Each new text
# must exist exactly once in its file.
SITES = [("unit", HINT_SERVICE, ""), ("unit", HINT_PENDING, ""), ("unit", CAPTURE, SERVICE_READY),
         ("unit", TAKE_TIMING, TAKE_OLD), ("unit", FALLBACK, ""), ("backend", CAPACITY_NEW, CAPACITY_OLD),
         ("unit", PRIOR_NEW, PRIOR_OLD)]

# Lines that the model does not compile. Each must exist once in its file.
WIRING = [
    (BACKEND, "if(s_rsx_flip_service_boundary.on)cellGcm_set_drain_boundary(cpu_surface_drain_boundary,NULL);"),
    (BACKEND, "    cellGcm_set_drain_boundary(NULL,NULL);\n"),
    (GCM, "if (boundary) (void)boundary(s_gcm_drain_boundary_opaque); }"),
    (HEADER, "void cellGcm_set_drain_boundary(CellGcmFifoBoundaryHandler handler, void *opaque);"),
    (BACKEND, "cpu_surface_prefetch_append(s_d3d.cmd_list);"),
    (BACKEND, "    rsx_flip_batch_signalled(s_d3d.fence,current_fence);\n"),
    (BACKEND, "u64 gpu_fence;   /* RSX_FENCE_NONBLOCK=1"),
    (BACKEND, "    cpu_surface_prefetch_appended();\n"),
]

# The backend includes the unit near its end. A switch static of the unit is
# not declared above that line.
UNIT_INCLUDE = '#include "rsx_cpu_surface.inc"'

# Text mutants of lines that the model does not compile. A wiring rule must
# reject each. A wiring mutant is (name, file, old, new).
WIRING_MUTANTS = [
    ("switch-static-above-unit", "backend", "    rsx_flip_batch_signalled(s_d3d.fence,current_fence);\n",
     "    if(s_rsx_flip_fence_nonblock.on)rsx_flip_batch_signalled(s_d3d.fence,current_fence);\n"),
]

# scenario, switch, (ran, fell_back) of the [RSX_FLIP_PIPELINE] line with the
# switch on, and the mutants. A mutant is (name, file, old, new, mode). A
# mutant of the off mode moves the old path. A mutant of the on mode breaks
# the new path.
SCENARIOS = [
    dict(scenario="head-hint", switch="RSX_HEAD_HINT", expected=(6, 2), mutants=[
        ("hint-before-owner", "unit", OWNER + HINT_SERVICE, HINT_SERVICE + OWNER, "on"),
        ("hint-ignores-switch", "unit",
         "    if(s_rsx_flip_head_hint.on) {\n        if(!s_cpu_surface_head) { s_rsx_flip_head_hint.ran++; return; }",
         "    if(s_rsx_flip_head_hint.on || 1) {\n        if(!s_cpu_surface_head) { s_rsx_flip_head_hint.ran++; return; }",
         "off"),
        ("snapshot-hint-lost", "unit", HINT_PENDING, "", "on"),
        ("hint-takes-the-lock", "unit",
         "if(!s_cpu_surface_head) { s_rsx_flip_head_hint.ran++; return; }",
         "if(!s_cpu_surface_head) { s_rsx_flip_head_hint.ran++; }", "on"),
    ]),
    dict(scenario="service-boundary", switch="RSX_SERVICE_AT_BOUNDARY", expected=(1, 0), mutants=[
        ("capture-still-serves", "unit", CAPTURE, SERVICE_READY, "on"),
        ("boundary-ignores-switch", "unit", BOUNDARY, SERVICE_READY, "off"),
    ]),
    dict(scenario="writer-batch", switch="RSX_COPY_INTO_WRITER_BATCH", expected=(1, 1), mutants=[
        ("append-keeps-target-bound", "unit", UNBIND, "", "on"),
        ("append-records-no-copy", "unit", RECORD_INTO_BATCH, "", "on"),
        ("appended-keeps-generation", "unit", APPEND_GENERATION, APPEND_GENERATION_OLD, "on"),
        ("fallback-not-counted", "unit", FALLBACK, "", "on"),
        ("append-ignores-switch", "unit", APPEND_SWITCH, "    if(!s_cpu_surface_prefetch_count)return;\n", "off"),
    ]),
    dict(scenario="no-batch-retire", switch="RSX_NO_BATCH_RETIRE", expected=(1, 1), mutants=[
        ("retire-dropped-without-switch", "backend", "record_batch_retire(); }\n    int saved", "}\n    int saved", "off"),
        ("retire-ignores-overlap", "backend", "if(s_rsx_flip_no_batch_retire.on&&drain_overlap())", "if(s_rsx_flip_no_batch_retire.on)", "on"),
        ("retire-fallback-not-counted", "backend", "if(s_rsx_flip_no_batch_retire.on)s_rsx_flip_no_batch_retire.fell_back++;", "", "on"),
    ]),
    dict(scenario="fence-nonblock", switch="RSX_FENCE_NONBLOCK", expected=(1, 1), mutants=[
        ("skip-without-completion", "unit", PRIOR_GUARD, "    int flip_skip=s_rsx_flip_fence_nonblock.on;\n", "on"),
        ("skip-ignores-switch", "unit", PRIOR_GUARD, "    int flip_skip=1;\n", "off"),
        ("write-leaves-no-stamp", "unit", STAMP_PRIMARY, "", "on"),
        ("batch-signal-keeps-stamp", "unit", SIGNAL_LOOP, SIGNAL_LOOP_KEPT, "on"),
    ]),
]


def function(text, signature):
    """The production function from its signature to its closing brace."""
    clean = re.sub(r"/\*[\s\S]*?\*/|//[^\n]*|\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'",
                   lambda m: " " * len(m.group(0)), text)
    start = text.index(signature)
    opening = text.index("{", start)
    depth, i = 1, opening + 1
    while depth:
        depth += (clean[i] == "{") - (clean[i] == "}")
        i += 1
    return text[start:i + 1]


def compose(unit, backend):
    model = MODEL.read_text(encoding="utf-8")
    model = model[:model.index("/* PRODUCTION */")]
    assert model.count(MODEL_CUT) == 1 and model.count(MODEL_RESUME) == 1
    for marker in (START, STOP, SERVICE):
        assert unit.count(marker) == 1, marker
    region = unit[unit.index(START):unit.index(STOP)]
    rest = unit[unit.index(SERVICE):]
    rest = rest.replace(function(rest, "static void cpu_surface_request("), "")
    assert "static void cpu_surface_request(" not in rest
    text = FIXTURE.read_text(encoding="utf-8")
    for marker, value in (("FLIP_MODEL_HEAD", model[:model.index(MODEL_CUT)]),
                          ("FLIP_MODEL_TAIL", model[model.index(MODEL_RESUME):]),
                          ("PRODUCTION_REGION", region), ("PRODUCTION_REST", rest),
                          ("PRODUCTION_CAPACITY", function(backend, CAPACITY))):
        assert text.count("/* " + marker + " */") == 1, marker
        text = text.replace("/* " + marker + " */", value)
    return text


def reference(texts):
    """The production text without its new sites: the old statements."""
    old = dict(texts)
    for where, site, before in SITES:
        assert old[where].count(site) == 1, site
        old[where] = old[where].replace(site, before)
    return old


def mutate(texts, where, before, after):
    assert texts[where].count(before) == 1, before
    changed = dict(texts)
    changed[where] = changed[where].replace(before, after)
    return changed


def order_reason(backend):
    """None when the backend names no switch static above the include of the
    unit, else the reason. The unit is included near the end of the backend."""
    assert backend.count(UNIT_INCLUDE) == 1
    above = backend[:backend.index(UNIT_INCLUDE)]
    line = next((row for row in above.split("\n") if "s_rsx_flip_" in row), None)
    return None if line is None else "the backend names a switch static above the include of the unit: " + line.strip()


def wait_quiet_host():
    """A measurement chain owns the host. Compile only when the game is off."""
    if os.name != "nt":
        return
    while True:
        listing = subprocess.run(["tasklist", "/FI", "IMAGENAME eq ms1_recomp.exe"], capture_output=True, text=True)
        if "ms1_recomp.exe" not in listing.stdout:
            return
        print("host busy: ms1_recomp.exe runs; waiting 30 s", flush=True)
        subprocess.run(["timeout", "/t", "30"], capture_output=True)


def main():
    if os.name == "nt" and not (os.environ.get("MV_CLANG") or os.environ.get("CC")):
        sys.path.insert(0, str(ROOT / "scripts"))
        from project import build_environment
        os.environ.update(build_environment())
    wait_quiet_host()
    OUT.mkdir(parents=True, exist_ok=True)
    report = {
        "qualification": "Production CPU surface unit and submit_record_capacity against the authored GPU and queue model of the fixture. No frame time.",
        "source_sha256": {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
                          for p in (UNIT, BACKEND, FIXTURE, MODEL, Path(__file__))},
        "commands": [],
        "mutants_rejected": [],
        "passed": False,
    }

    def save():
        (OUT / "result.json").write_text(json.dumps(report, indent=2), encoding="utf-8")

    compiler = (os.environ.get("MV_CLANG") or os.environ.get("CC") or shutil.which("clang-cl")
                or shutil.which("clang") or shutil.which("cc"))
    assert compiler, "No C compiler found; set CC"
    msvc = Path(compiler).name.lower() in ("cl", "cl.exe", "clang-cl", "clang-cl.exe")
    video, include = VIDEO, RUNTIME / "include"

    def build(name, texts):
        folder = OUT / name
        folder.mkdir(exist_ok=True)
        c = folder / "check.c"
        c.write_text(compose(texts["unit"], texts["backend"]), encoding="utf-8")
        exe = folder / ("check.exe" if os.name == "nt" else "check")
        if msvc:
            cmd = [compiler, "/nologo", "/O2", "/UNDEBUG", "/std:c11", "/I" + str(video), "/I" + str(include),
                   str(c), str(SYNC), "/Fo" + str(folder) + os.sep, "/Fe" + str(exe)]
        else:
            cmd = [compiler, "-std=c11", "-O2", "-UNDEBUG", "-Wall", "-Wextra", "-Werror", "-Wno-unused-function",
                   "-Wno-unused-parameter", "-I" + str(video), "-I" + str(include), str(c), str(SYNC), "-o", str(exe)]
        r = subprocess.run(cmd, capture_output=True, text=True)
        (folder / "build.log").write_text(r.stdout + r.stderr, encoding="utf-8")
        report["commands"].append({"name": name, "command": cmd, "returncode": r.returncode, "kind": "build"})
        save()
        assert r.returncode == 0, name + ": " + r.stdout + r.stderr
        return exe

    def run(exe, scenario, mode):
        r = subprocess.run([str(exe), scenario, mode], capture_output=True, text=True, timeout=300)
        (exe.parent / ("run-" + scenario + "-" + mode + ".log")).write_text(r.stdout + r.stderr, encoding="utf-8")
        report["commands"].append({"name": exe.parent.name, "arguments": [scenario, mode], "returncode": r.returncode,
                                   "kind": "run", "stdout": r.stdout, "stderr": r.stderr})
        save()
        return r

    def switches(r):
        """The [RSX_FLIP_PIPELINE] lines of a run: name -> (on, ran, fell_back, wait_ms)."""
        found = [m.groups() for m in LINE.finditer(r.stderr)]
        assert found and len({f[0] for f in found}) == len(found), r.stderr
        return {name: (int(on), int(ran), int(fell), float(wait)) for name, on, ran, fell, wait in found}

    def failure(r, scenario, mode):
        """None when the run passes its mode, else the reason."""
        if r.returncode:
            lines = [line for line in r.stderr.splitlines() if line.startswith("FAIL")]
            return "exit %d: %s" % (r.returncode, lines[-1] if lines else r.stderr.strip()[-300:])
        if "PASS:" not in r.stdout or "FAIL" in r.stderr:
            return "no PASS line"
        counts = switches(r).get(scenario["switch"])
        if counts is None:
            return "no [RSX_FLIP_PIPELINE] line for " + scenario["switch"]
        if mode == "off":
            return None if counts == (0, 0, 0, 0.0) else "switch off: " + str(counts)
        ran, fell_back = scenario["expected"]
        if counts[0] == 1 and counts[1:3] == (ran, fell_back):
            return None
        return "switch on: %s, expected ran=%d fell_back=%d" % (counts, ran, fell_back)

    texts = {"unit": UNIT.read_text(encoding="utf-8"), "backend": BACKEND.read_text(encoding="utf-8")}
    for path, line in WIRING:
        assert path.read_text(encoding="utf-8").count(line) == 1, line
    reason = order_reason(texts["backend"])
    assert reason is None, reason
    actual = build("actual", texts)
    old = build("reference", reference(texts))
    for scenario in SCENARIOS:
        name = scenario["scenario"]
        off, before = run(actual, name, "off"), run(old, name, "off")
        reason = failure(off, scenario, "off") or failure(before, scenario, "off")
        assert reason is None, name + " off: " + reason
        assert off.stdout == before.stdout, name + " off: the old path changed:\n" + off.stdout + "---\n" + before.stdout
        print("PASS " + name + " off: same trace as the old statements")
        on = run(actual, name, "on")
        reason = failure(on, scenario, "on")
        assert reason is None, name + " on: " + reason
        assert on.stdout != off.stdout, name + " on: the trace did not change"
        print("PASS " + name + " on: ran=%d fell_back=%d" % scenario["expected"])

    for scenario in SCENARIOS:
        for name, where, before, after, mode in scenario["mutants"]:
            exe = build("mutant-" + name, mutate(texts, where, before, after))
            reason = failure(run(exe, scenario["scenario"], mode), scenario, mode)
            assert reason is not None, "mutant survived: " + name
            report["mutants_rejected"].append(name)
            save()
            print("PASS mutant " + name + " rejected (" + mode + "): " + reason)

    for name, where, before, after in WIRING_MUTANTS:
        broken = mutate(texts, where, before, after)["backend"]
        reason = order_reason(broken) or next(("%r holds %d times" % (line, broken.count(line))
                                               for path, line in WIRING if path == BACKEND and broken.count(line) != 1), None)
        assert reason is not None, "wiring mutant survived: " + name
        report["mutants_rejected"].append(name)
        save()
        print("PASS wiring mutant " + name + " rejected: " + reason)

    report["passed"] = True
    save()
    print("PASS: RSX flip pipeline switches, %d scenarios and %d mutants rejected" % (
        len(SCENARIOS), sum(len(s["mutants"]) for s in SCENARIOS) + len(WIRING_MUTANTS)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
