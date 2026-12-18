"""Compile the production stale CPU surface read against the authored GPU model of the surface prefetch fixture.

Checked: a client thread serves a stale read only from one stale-listed surface that holds
a completed copy, the first read waits, a read of an unlisted surface waits, without the
stale list every read waits for the current frame, the copy of a frame lands without a host
wait, the profile record, the prefetch note, the two-thread view invariant, the stale list
parser, the wiring, and mutants."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/analysis"))
import cpu_surface_report  # noqa: E402 -- the production record reader
START = "typedef struct CpuSurfaceRequest {"
STOP = "static void cpu_surface_snapshot_trace("  # the function after cpu_surface_request
TAIL = ("cpu_surface_bind", "cpu_surface_written", "cpu_surface_retire")
PREPARE = "batch_color_targets_prepare(s_d3d.draw_count < MAX_DRAWS ? s_d3d.draw_count : MAX_DRAWS);"
PENDING_START = "#define CPU_SURFACE_PENDING_MAX"
PENDING_STOP = "/* Client thread. 1 when the renderer holds nothing for the bytes of the"
CALL = "if(cpu_surface_stale_request(address,bytes,client_thread))return;"
FAST_CALL = "if(cpu_surface_fast_request(address,bytes,client_thread))return;"
INIT_CONFIGURE = 'cpu_surface_stale_configure(getenv("RSX_CPU_SURFACE_STALE"));'
INIT_ATTACH = "cpu_surface_stale_attach();"
REFRESH_TRACK = "CpuSurfacePrefetch *e=&s_cpu_surface_prefetch[i];OffRT *r=cpu_surface_prefetch_track(e);"
REFRESH_LAND = "if(r && e->stale)cpu_surface_stale_land(e,r);"
REFRESH_WANTED = "if(r && e->wanted && r->gpu_generation"
NOTE_LINE = "            cpu_surface_prefetch_note(r);\n"
KEEP_LINE = "            if(cpu_surface_stale_keep(r))continue;\n"
LAND_GUARD = "    if(!e->generation || e->generation<=r->cpu_generation || cpu_surface_prefetch_moved(e,r,cpu_surface_prefetch_width(r)))return;\n"
LAND_FENCE = "    if(!cpu_surface_fence_reached(s_cpu_surface_prefetch_fence,e->fence))return;\n"
LAND_PACK = "    cpu_surface_prefetch_pack(e,r,e->generation);\n"
LAND_PUBLISH = "    e->landed++;cpu_surface_view_update(r);\n"
HELD_STORE = "        cpu_surface_view_store(&table[i].held,cpu_surface_view_load(&old[i].held));\n"
PROBE_LISTED = "    if(held)listed=cpu_surface_view_load(&v->stale),copied=cpu_surface_view_load(&v->held);\n"
VIEW_FLAGS = "    u64 held=live && r->cpu_generation!=0,stale=live && cpu_surface_stale_listed(r->off);\n"
VIEW_STORES = "cpu_surface_view_store(&v->held,held);cpu_surface_view_store(&v->stale,stale);"
STALE_NOTE = "    if(!cpu_surface_view_load(&held->noted))cpu_surface_view_store(&held->noted,1);\n"
STALE_RECORD = "stale.profile.matched=1;stale.profile.hits=ready;cpu_surface_profile_emit(&stale);"
STALE_VIEWS = (
    "    u64 views=cpu_surface_view_load(&s_cpu_surface_views);\n"
    "    CpuSurfaceView *v=(CpuSurfaceView *)(uintptr_t)(views&CPU_SURFACE_VIEW_ADDRESS);\n"
    "    CpuSurfaceView *held=NULL;int ready=0;\n"
)
RECHECK = "if(cpu_surface_view_load(&v->sequence)!=sequence)return CPU_SURFACE_VIEW_CHANGING;"
UNION = "RSX_CPU_SURFACE_STALE (RSX_CPU_SURFACE_PREFETCH and RSX_CPU_SURFACE_STALE hold at most 4 distinct offsets)"
SERVED = re.compile(r"^(FAST|STALE) address=([0-9A-F]{8}) bytes=(\d+) hits=(\d+)$", re.M)
SCENARIO = "scenario"
SWITCH_OFF = ("switchoff-prefetch", "switchoff-plain")
MODES = (SCENARIO,) + SWITCH_OFF
SUMMARY = "[CPUSURFACE_STALE] offset=00001F00 kept=1 landed=3 copies=4"
# (RSX_CPU_SURFACE_STALE, RSX_CPU_SURFACE_PREFETCH, pass line or None, message of the refusal)
CONFIG = [
    ("", "", "PASS: entries=0 stale=0", None),
    ("5F00", "1F00", "PASS: entries=2 stale=1", None),
    ("1F00,2f00", "1F00", "PASS: entries=2 stale=2", None),
    ("1,2,3,4", "", "PASS: entries=4 stale=4", None),
    ("1,2,3,4,5", "", None, "RSX_CPU_SURFACE_STALE (up to 4 comma-separated hex offsets)"),
    ("123456789", "", None, "RSX_CPU_SURFACE_STALE (offsets are 1-8 hex digits)"),
    ("0x1F00", "", None, "RSX_CPU_SURFACE_STALE (up to 4 comma-separated hex offsets)"),
    ("1F,1f", "", None, "RSX_CPU_SURFACE_STALE (duplicate offset)"),
    ("5F00", "1,2,3,4", None, UNION),
    ("2F00,3F00,4F00,5F00", "1F00,2F00", None, UNION),
]


def function(source, name):
    """One production function, from its definition to its closing brace."""
    match = re.search(r"static (?:void|int) " + name + r"\([^;)]*\)\s*\{", source)
    assert match, "missing production function " + name
    depth, end = 1, match.end()
    while depth:
        depth += (source[end] == "{") - (source[end] == "}")
        end += 1
    return source[match.start():end]


def translation_unit(text, folder):
    """The backend as the compiler reads it: a private include of its folder stands in the text."""
    for name in sorted(set(re.findall(r'^#include "([^"/]+\.inc)"$', text, re.M))):
        line = '#include "' + name + '"'
        assert text.count(line) == 1, line
        text = text.replace(line, "/* " + name + " */\n" + (folder / name).read_text(encoding="utf-8").rstrip("\n"))
    return text


def in_function(text, name, before, after):
    """One replacement inside one production function of text."""
    body = function(text, name)
    assert body.count(before) == 1, (name, before)
    return text.replace(body, body.replace(before, after))


def wiring(source, region, request, init, backend):
    """Order and hooks that the model cannot run: the request entry, the init
    and the paths that stay coherent."""
    assert source.count(CALL) == 1 and request.count(CALL) == 1, "a client thread tries the stale path once"
    assert region.count("    " + RECHECK + "\n") == 1, "the view probe rechecks the sequence of the view once"
    assert (
        request.index(FAST_CALL)
        < request.index(CALL)
        < request.index("request.done=CreateEventA(")
    ), "the current read comes first, the stale read before the queue"
    prefetch_init = function(region, "cpu_surface_prefetch_init")
    assert prefetch_init.count(INIT_CONFIGURE) == 1 and prefetch_init.count(INIT_ATTACH) == 1, "the init reads RSX_CPU_SURFACE_STALE once"
    assert (
        prefetch_init.index('cpu_surface_prefetch_configure(getenv("RSX_CPU_SURFACE_PREFETCH"));')
        < prefetch_init.index(INIT_CONFIGURE)
        < prefetch_init.index(INIT_ATTACH)
    ), "the stale list joins the prefetch entries after the prefetch list"
    assert (
        init.index("cpu_surface_prefetch_init();") < init.index("vm_read_sync_set_handler(cpu_surface_request,NULL);")
    ), "the stale list is complete before the read handler is installed"
    assert init.count("vm_read_sync_set_handler(cpu_surface_request,NULL);") == 1, "one coherent read handler"
    refresh = function(region, "cpu_surface_prefetch_refresh")
    assert refresh.count(REFRESH_TRACK) == 1 and refresh.count(REFRESH_LAND) == 1, "the refresh reaches every stale entry"
    assert (
        refresh.index(REFRESH_TRACK)
        < refresh.index(REFRESH_LAND)
        < refresh.index(REFRESH_WANTED)
        < refresh.index("cpu_surface_prefetch_issue(entries,surfaces,count);")
    ), "the refresh lands a completed copy before it issues the next"
    read = function(region, "cpu_surface_read")
    assert (
        read.index(NOTE_LINE)
        < read.index(KEEP_LINE)
        < read.index("            cpu_surface_copy(r);\n")
    ), "a read that keeps its copy is noted first and skips the coherent copy"
    land = function(region, "cpu_surface_stale_land")
    assert "cpu_surface_fence_block(" not in land and "gpu_scale_drained" not in land, "the land never waits"
    assert (
        land.index(LAND_GUARD)
        < land.index(LAND_FENCE)
        < land.index(LAND_PACK)
        < land.index(LAND_PUBLISH)
    ), "the land packs a completed copy of the current layout, then publishes it"
    snapshot = source[source.index("static int cpu_surface_snapshot("):]
    snapshot = snapshot[: snapshot.index("\nstatic ")]
    assert "cpu_surface_stale" not in snapshot, "a snapshot read stays coherent"
    retire = function(source, "cpu_surface_retire")
    assert "cpu_surface_stale_keep" not in retire and "    cpu_surface_copy(r);\n" in retire, "the retire copy stays coherent"
    prefetch_shutdown = function(region, "cpu_surface_prefetch_shutdown")
    assert (
        prefetch_shutdown.index("cpu_surface_prefetch_print();") < prefetch_shutdown.index("cpu_surface_stale_print();")
        < prefetch_shutdown.index("s_cpu_surface_stale_count=0;")
    ), "the shutdown prints the stale counts before it clears the list"
    update = function(region, "cpu_surface_view_update")
    assert (
        update.index("cpu_surface_view_store(&v->ready,ready);")
        < update.index(VIEW_STORES)
        < update.index("cpu_surface_view_store(&v->sequence,sequence+2);")
    ), "the copy state is part of the version of the view"
    assert region.count(VIEW_STORES) == 1, "one publisher of the copy state"
    assert region.count(HELD_STORE) == 1 and region.count(
        "        cpu_surface_view_store(&table[i].stale,cpu_surface_view_load(&old[i].stale));\n") == 1, (
        "the table growth keeps the copy state")
    # render_frame binds the targets of a batch through batch_color_targets_prepare
    # (rsx_d3d12_batch_targets.inc, a private include of the backend: one bind for
    # each target of each record). check_rsx_batch_targets.py runs that preparation.
    assert function(backend, "render_frame").count(PREPARE) == 1, "render_frame prepares the batch targets once"
    for hook in ("cpu_surface_bind(", "cpu_surface_written(", "cpu_surface_retire("):
        assert backend.count(hook) >= 1, "the renderer reaches " + hook[:-1] + " through the backend"


def record_failure(run):
    """The profile record of each served read, read by the production reader
    scripts/analysis/cpu_surface_report.py: no queue, no service, no copy,
    the client named, one surface for a stale read."""
    expected = [(kind, int(a, 16), int(b), int(h)) for kind, a, b, h in SERVED.findall(run.stdout)]
    try:
        records = [cpu_surface_report.parse_record(line) for line in run.stderr.splitlines()]
        records = [record for record in records if record is not None and record["client"] == 7]
    except ValueError as exc:
        return "the profile reader rejected a record: %s" % exc
    if len(records) != len(expected):
        return "%d records for %d served reads" % (len(records), len(expected))
    for record, (kind, address, bytes_, hits) in zip(records, expected):
        if (record["address"], record["bytes"]) != (address, bytes_):
            return "record of %08X/%u is missing" % (address, bytes_)
        wrong = [key for key in ("queue", "service", "return", "copies") if record[key]]
        wrong += ["hits"] if record["hits"] != hits else []
        wrong += ["matched"] if record["matched"] != (hits if kind == "FAST" else 1) else []
        if wrong:
            return "record of %s %08X/%u: %s" % (
                kind, address, bytes_, ", ".join("%s=%d" % (key, record[key]) for key in wrong))
    return None


# (name, mode, [(before, after), ...]); mode: one of MODES or "config"
MUTANTS = [
    ("serves-without-a-copy", SCENARIO,
     [(PROBE_LISTED, "    if(held)listed=cpu_surface_view_load(&v->stale),copied=1;\n")]),
    ("serves-an-unlisted-surface", SCENARIO,
     [(PROBE_LISTED, "    if(held)listed=1,copied=cpu_surface_view_load(&v->held);\n")]),
    ("serves-two-surfaces", SCENARIO,
     [("        if(held || state==CPU_SURFACE_VIEW_CHANGING || !copied)return 0;\n",
       "        if(state==CPU_SURFACE_VIEW_CHANGING || !copied)return 0;\n")]),
    ("publishes-a-copy-before-the-pack", SCENARIO, [(VIEW_FLAGS, "    u64 held=live,stale=live && cpu_surface_stale_listed(r->off);\n")]),
    ("lists-every-surface", SCENARIO,
     [(VIEW_FLAGS, "    u64 held=live && r->cpu_generation!=0,stale=live;\n")]),
    ("views-off-with-the-stale-list", SCENARIO,
     [("    if(!s_cpu_surface_fast && !s_cpu_surface_snapshot_fast && !s_cpu_surface_stale_count)return;\n",
       "    if(!s_cpu_surface_fast && !s_cpu_surface_snapshot_fast)return;\n")]),
    ("growth-drops-the-copy-state", SCENARIO, [(HELD_STORE, "")]),
    ("land-never-publishes", SCENARIO, [(LAND_PUBLISH, "    e->landed++;\n")]),
    ("stale-read-waits-for-a-recorded-draw", SCENARIO,
     [(STALE_VIEWS, "    if(revision&CPU_SURFACE_VIEW_RECORDED)return 0;\n" + STALE_VIEWS)]),
    ("served-read-is-not-noted", SCENARIO, [(STALE_NOTE, "")]),
    ("record-counts-two-surfaces", SCENARIO,
     [(STALE_RECORD, STALE_RECORD.replace("matched=1;", "matched=2;"))]),
    ("keep-ignores-the-list", "switchoff-prefetch",
     [("    if(!e || !e->stale || !r->cpu_generation || ", "    if(!e || !r->cpu_generation || ")]),
    ("kept-read-is-not-noted", SCENARIO, [(NOTE_LINE + KEEP_LINE, KEEP_LINE)]),
    ("land-skips-the-fence", SCENARIO, [(LAND_FENCE, "")]),
    ("land-waits-for-the-fence", SCENARIO,
     [(LAND_FENCE, "    cpu_surface_fence_block(s_cpu_surface_prefetch_fence,s_cpu_surface_event,e->fence,\"stale land\");\n")]),
    ("land-replaces-a-newer-copy", SCENARIO,
     [("    if(!e->generation || e->generation<=r->cpu_generation || ", "    if(!e->generation || ")]),
    ("land-ignores-the-layout", SCENARIO,
     [(LAND_GUARD, "    if(!e->generation || e->generation<=r->cpu_generation)return;\n")]),
    ("stale-list-unbounded", "config", [("s_cpu_surface_stale_count==CPU_SURFACE_STALE_MAX)", "0)")]),
    ("stale-offset-too-long", "config", [("if(digits++==8)", "if(digits++==9)")]),
    ("stale-duplicate-offsets", "config",
     [("            if(s_cpu_surface_stale[i]==(u32)off)cpu_surface_fail(\"RSX_CPU_SURFACE_STALE (duplicate offset)\",E_INVALIDARG);\n", "")]),
    ("attach-ignores-the-offset", "config",
     [("while(j<s_cpu_surface_prefetch_count && s_cpu_surface_prefetch[j].off!=off)j++;", "while(0)j++;")]),
    ("attach-skips-a-shared-entry", "config",
     [("while(j<s_cpu_surface_prefetch_count && s_cpu_surface_prefetch[j].off!=off)j++;",
       "while(j<s_cpu_surface_prefetch_count)j++;")]),
]

WIRING_MUTANTS = [
    ("render-frame-without-batch-targets", {"backend": lambda text: in_function(text, "render_frame", PREPARE, "")}),
    ("batch-targets-without-bind", {"backend": lambda text: text.replace("cpu_surface_bind(", "cpu_surface_bind_removed(")}),
    ("request-without-stale-path", {"request": lambda text: text.replace(CALL, "")}),
    ("probe-skips-its-recheck", {"region": lambda text: text.replace("    " + RECHECK + "\n", "")}),
    ("request-queues-first", {"request": lambda text: text.replace(CALL + "\n", "").replace(
        "    request.done=CreateEventA(NULL,FALSE,FALSE,NULL);\n",
        "    request.done=CreateEventA(NULL,FALSE,FALSE,NULL);\n    " + CALL + "\n")}),
    ("switch-unread", {"region": lambda text: in_function(text, "cpu_surface_prefetch_init", INIT_CONFIGURE + "\n", "")}),
    ("list-never-attached", {"region": lambda text: in_function(text, "cpu_surface_prefetch_init", INIT_ATTACH + "\n", "")}),
    ("land-after-the-issue", {"region": lambda text: in_function(text, "cpu_surface_prefetch_refresh", REFRESH_LAND + "\n", "").replace(
        "    if(!count)return;\n",
        "    if(!count)return;\n    if(s_cpu_surface_prefetch[0].stale)cpu_surface_stale_land(&s_cpu_surface_prefetch[0],surfaces[0]);\n")}),
    ("keep-before-the-note", {"region": lambda text: in_function(text, "cpu_surface_read", NOTE_LINE + KEEP_LINE, KEEP_LINE + NOTE_LINE)}),
    ("land-publishes-before-the-pack", {"region": lambda text: in_function(
        text, "cpu_surface_stale_land", LAND_PACK, LAND_PUBLISH + LAND_PACK)}),
    ("snapshot-keeps-a-copy", {"source": lambda text: text.replace(
        "        cpu_surface_copy(targets[bindings[i].view_index]);",
        "        if(!cpu_surface_stale_keep(targets[bindings[i].view_index]))cpu_surface_copy(targets[bindings[i].view_index]);")}),
]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler")
    args = parser.parse_args()
    if os.name == "nt" and args.compiler is None:
        from project import build_environment

        os.environ.update(build_environment())
    source_path = ROOT / "vendor/ps3recomp/libs/video/rsx_cpu_surface.inc"
    source = source_path.read_text(encoding="utf-8")
    backend_path = ROOT / "vendor/ps3recomp/libs/video/rsx_d3d12_backend.c"
    backend = translation_unit(backend_path.read_text(encoding="utf-8"), backend_path.parent)
    fixture_path = ROOT / "scripts/fixtures/cpu_surface_stale.c"
    fixture = fixture_path.read_text(encoding="utf-8")
    prefetch_path = ROOT / "scripts/fixtures/cpu_surface_prefetch.c"
    prefetch = prefetch_path.read_text(encoding="utf-8")
    for marker in ("/* PREFETCH_MODEL */", "/* PRODUCTION_REGION */", "/* PRODUCTION_TAIL */",
                   "/* PRODUCTION_PENDING */", "/* PREFETCH_HELPERS */"):
        assert fixture.count(marker) == 1, marker
    assert prefetch.count("/* PRODUCTION */") == 1
    model = prefetch[: prefetch.index("/* PRODUCTION */")]
    helpers = prefetch[prefetch.index("/* ---- Scenario helpers ---- */"): prefetch.index("int main(int argc")]
    assert "static OffRT *surface(" in helpers and "static void boot(" in helpers
    for marker in (START, STOP, PENDING_START, PENDING_STOP):
        assert source.count(marker) == 1, marker
    pending = source[source.index(PENDING_START): source.index(PENDING_STOP)] + "\n" + function(
        source, "cpu_surface_batch_submitted")
    region = source[source.index(START): source.index(STOP)]
    tail = "\n".join(function(source, name) for name in TAIL)
    request = function(source, "cpu_surface_request")
    init = source[source.index("static void cpu_surface_init"): source.index("static void cpu_surface_retire")]

    out = ROOT / "build/self-tests/cpu-surface-stale"
    out.mkdir(parents=True, exist_ok=True)
    report = {
        "qualification": "Production bodies against the authored GPU model of the prefetch fixture, plus two real threads. Actual D3D12 coverage runs separately on Windows.",
        "source_sha256": {
            str(path.relative_to(ROOT)): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in (source_path, backend_path, fixture_path, prefetch_path, Path(__file__))
        },
        "commands": [],
        "mutants_rejected": [],
        "wiring_mutants_rejected": [],
    }

    def save():
        (out / "result.json").write_text(json.dumps(report, indent=2), encoding="utf-8")

    compiler = (
        args.compiler
        or os.environ.get("MV_CLANG")
        or os.environ.get("CC")
        or shutil.which("clang-cl")
        or shutil.which("clang")
        or shutil.which("cc")
    )
    assert compiler, "No C compiler found; pass --compiler"
    msvc = Path(compiler).name.lower() in ("cl", "cl.exe", "clang-cl", "clang-cl.exe")
    video, include = ROOT / "vendor/ps3recomp/libs/video", ROOT / "vendor/ps3recomp/include"

    def build(name, region_text):
        folder = out / name
        folder.mkdir(exist_ok=True)
        c = folder / "check.c"
        text = fixture
        for marker, value in (("/* PREFETCH_MODEL */", model), ("/* PRODUCTION_REGION */", region_text),
                              ("/* PRODUCTION_TAIL */", tail), ("/* PRODUCTION_PENDING */", pending),
                              ("/* PREFETCH_HELPERS */", helpers)):
            text = text.replace(marker, value)
        c.write_text(text, encoding="utf-8")
        exe = folder / ("check.exe" if os.name == "nt" else "check")
        sync = ROOT / "vendor/ps3recomp/runtime/memory/guest_read_sync.c"
        if msvc:
            cmd = [compiler, "/nologo", "/O2", "/UNDEBUG", "/std:c11", "/I" + str(video), "/I" + str(include),
                   str(c), str(sync), "/Fo" + str(folder) + os.sep, "/Fe" + str(exe)]
        else:
            cmd = [compiler, "-std=c11", "-O2", "-UNDEBUG", "-Wall", "-Wextra", "-Werror",
                   "-Wno-unused-function", "-Wno-unused-parameter", "-I" + str(video), "-I" + str(include),
                   str(c), str(sync), "-o", str(exe), "-pthread"]
        r = subprocess.run(cmd, capture_output=True, text=True)
        (folder / "build.log").write_text(r.stdout + r.stderr, encoding="utf-8")
        report["commands"].append({"name": name, "command": cmd, "returncode": r.returncode, "kind": "build"})
        save()
        assert r.returncode == 0, name + ": " + r.stdout + r.stderr
        return exe

    def run(exe, *arguments):
        r = subprocess.run([str(exe), *arguments], capture_output=True, text=True, timeout=300)
        (exe.parent / ("run-" + ("-".join(arguments) or "scenario") + ".log")).write_text(r.stdout + r.stderr, encoding="utf-8")
        report["commands"].append({"name": exe.parent.name, "arguments": list(arguments),
                                   "returncode": r.returncode, "kind": "run"})
        save()
        return r

    def failure(r, summary):
        """The reason a composed program fails, or None."""
        if r.returncode:
            lines = [line for line in r.stderr.splitlines() if line.startswith("FAIL")]
            return "exit %d: %s" % (r.returncode, lines[-1] if lines else r.stderr.strip()[-200:])
        if "PASS:" not in r.stdout:
            return "no PASS line"
        if summary and SUMMARY not in r.stderr:
            return "the shutdown line of the stale counts is missing"
        return record_failure(r)

    def check(name, region_text, modes):
        """None when the composed program passes each mode, else the reason."""
        exe = build(name, region_text)
        for mode in modes:
            arguments = () if mode == SCENARIO else (mode,)
            reason = failure(run(exe, *arguments), mode == SCENARIO)
            if reason is not None:
                return mode + ": " + reason
        return None

    def check_config(name, region_text):
        """None when each stale list is read as RSX_CPU_SURFACE_STALE is read, else the reason."""
        exe = build(name, region_text)
        for stale, prefetch_list, line, message in CONFIG:
            r = run(exe, "config", stale, prefetch_list)
            if line is not None:
                if r.returncode or line not in r.stdout:
                    return "%s/%s: exit %d: %s" % (stale, prefetch_list, r.returncode, r.stdout.strip()[-200:] + r.stderr.strip()[-200:])
                continue
            if r.returncode in (0, 1) or "[CPUSURFACE] " + message not in r.stderr or "FAIL:" in r.stderr:
                return "%s/%s: exit %d: %s" % (stale, prefetch_list, r.returncode, r.stderr.strip()[-200:])
        return None

    wiring(source, region, request, init, backend)
    print("PASS wiring: current read, stale read, queue; switch; land, keep and snapshot order")

    reason = check("actual", region, MODES)
    assert reason is None, "actual: " + reason
    reason = check_config("actual-config", region)
    assert reason is None, "actual config: " + reason
    exe = out / "actual" / ("check.exe" if os.name == "nt" else "check")
    print(run(exe).stdout.strip())
    print("PASS: records of served reads: queue=0 service=0 return=0 copies=0")

    for name, mode, changes in MUTANTS:
        assert region.count(changes[0][0]) == 1, (name, changes[0][0])
        changed = region
        for before, after in changes:
            assert changed.count(before) == 1, (name, before)
            changed = changed.replace(before, after)
        reason = check_config(name, changed) if mode == "config" else check(name, changed, (mode,))
        assert reason is not None, "mutant survived: " + name
        report["mutants_rejected"].append(name)
        save()
        print("PASS mutant " + name + " rejected: " + reason)

    for name, changes in WIRING_MUTANTS:
        texts = {"source": source, "region": region, "request": request, "init": init, "backend": backend}
        for where, change in changes.items():
            changed = change(texts[where])
            assert changed != texts[where], (name, where)
            texts[where] = changed
        try:
            wiring(texts["source"], texts["region"], texts["request"], texts["init"], texts["backend"])
        except AssertionError as exc:
            report["wiring_mutants_rejected"].append(name)
            save()
            print("PASS wiring mutant " + name + " rejected: " + str(exc))
            continue
        raise AssertionError("wiring mutant survived: " + name)

    report["passed"] = True
    save()
    print(
        "PASS: stale CPU surface read, copy landing, stale list and wiring ("
        + str(len(MUTANTS)) + " mutants and " + str(len(WIRING_MUTANTS)) + " wiring mutants rejected)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
