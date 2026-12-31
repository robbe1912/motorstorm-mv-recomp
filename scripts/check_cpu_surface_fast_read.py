"""Compile the production fast CPU surface read against the authored GPU model of the surface prefetch fixture.

Checked: a client thread serves only a read whose surfaces are current, a read during a
renderer update queues, the profile record, the prefetch note, the two-thread view
invariant, the wiring, and mutants."""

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
STOP = "static void cpu_surface_snapshot_trace("  # the function after cpu_surface_read on main and on the snapshot branch
TAIL = ("cpu_surface_bind", "cpu_surface_written", "cpu_surface_retire")
RECHECK = "if(cpu_surface_view_load(&v->sequence)!=sequence)return CPU_SURFACE_VIEW_CHANGING;"
CALL = "if(cpu_surface_fast_request(address,bytes,client_thread))return;"
QUEUE_CALL = "    cpu_surface_queue(address,bytes,write,client_thread);\n"   # the last step of cpu_surface_request
SWITCH = "const char *fast=getenv(\"RSX_CPU_SURFACE_FAST\");s_cpu_surface_fast=fast&&fast[0]=='1'&&!fast[1];"
STORE_SWITCH = "s_cpu_surface_write_sync=!(write_sync&&write_sync[0]=='0'&&!write_sync[1]);"
STORE_INSTALL = "    if(s_cpu_surface_write_sync)vm_write_sync_set_handler(cpu_surface_write_request,NULL);\n"
STORE_ROUTE = "        if(cpu_surface_write_clear(address,bytes))return;\n    } else {\n"
STORE_SCAN = "        if(state!=CPU_SURFACE_VIEW_CLEAR && state!=CPU_SURFACE_VIEW_READY)return 0;\n"
STORE_RANGE = "        if(address>=stop || (u64)address+bytes<=first)continue;\n"
STORE_MATCHED = "        if(s_cpu_surface_profile_active)s_cpu_surface_profile_active->matched++;\n        cpu_surface_copy(r);\n"
STORE_COPY = "            address,bytes,r->cpu_address,r->off,r->cpu_pitch,r->w,r->h,(unsigned long long)r->gpu_generation);\n" + STORE_MATCHED
STORE_RECORDED = "        if(overlaps)return 0;\n"
NOTE = "            if(!cpu_surface_view_load(&v->noted))cpu_surface_view_store(&v->noted,1);\n"
REFRESH_NOTE = "if(view && cpu_surface_view_exchange(&view->noted,0))e->wanted=1;"
REFRESH_VIEW = "        CpuSurfaceView *view=r?cpu_surface_view_entry(cpu_surface_view_index(r)):NULL;\n"
RECORD = "fast.profile.matched=fast.profile.hits=hits;cpu_surface_profile_emit(&fast);"
FAST_LINE = re.compile(r"^FAST address=([0-9A-F]{8}) bytes=(\d+) hits=(\d+)$", re.M)
PENDING_START = "#define CPU_SURFACE_PENDING_MAX"
PENDING_STOP = "/* Client thread. 1 when the renderer holds nothing for the bytes of the"
PENDING_CHECK = "if(pending&1 || cpu_surface_pending_overlaps(address,bytes) || "
PENDING_RECHECK = (
    "        if(pending&1 || cpu_surface_pending_overlaps(address,bytes) || "
    "cpu_surface_view_load(&s_cpu_surface_pending_sequence)!=pending)return 0;\n"
)


def function(source, name):
    """One production function, from its definition to its closing brace."""
    match = re.search(r"static (?:void|int) " + name + r"\([^;)]*\)\s*\{", source)
    assert match, "missing production function " + name
    depth, end = 1, match.end()
    while depth:
        depth += (source[end] == "{") - (source[end] == "}")
        end += 1
    return source[match.start():end]


def wiring(source, region, request, queue, init, backend):
    """Order and hooks that the model cannot run: the request entry and the backend."""
    assert source.count(CALL) == 1 and request.count(CALL) == 1, "a client thread tries the fast path once"
    assert request.count(QUEUE_CALL) == 1, "a client thread queues its access once, with its kind"
    assert (
        request.index("cpu_surface_read(address,bytes);s_cpu_surface_profile_active=previous;")
        < request.index(CALL)
        < request.index(QUEUE_CALL)
    ), "the renderer thread keeps its direct path; a client thread tries the fast path before it queues"
    assert queue.count("request.done=CreateEventA(") == 1 and "CreateEventA(" not in request, (
        "a client thread waits for the renderer only in cpu_surface_queue"
    )
    assert init.count(SWITCH) == 1, "only RSX_CPU_SURFACE_FAST=1 enables caller-side reads"
    assert init.count("vm_read_sync_set_handler(cpu_surface_request,NULL);") == 1, "one coherent read handler"
    # The store side: its own handler, its own scan, and no wait of a recording renderer.
    assert init.count(STORE_SWITCH) == 1, "only RSX_CPU_SURFACE_WRITE_SYNC=0 turns the store rule off"
    assert init.count(STORE_INSTALL) == 1 and source.count("vm_write_sync_set_handler(NULL,NULL);") == 1, (
        "one store handler, installed after the switch and removed at shutdown"
    )
    assert request.count(STORE_ROUTE) == 1 and queue.count("request.write=write;") == 1, (
        "a store that is not clear queues as a store"
    )
    assert function(source, "cpu_surface_service").count("else if(request->write)cpu_surface_write(") == 1 and function(
        source, "cpu_surface_service_ready").count("if(ready->write)cpu_surface_write(") == 1, (
        "the renderer serves a queued store as a store"
    )
    body = function(source, "cpu_surface_write_request")
    assert body.index("if(s_cpu_surface_recording)return;") < body.index("cpu_surface_request(address,bytes,&store);"), (
        "a store of the recording renderer does not wait for its own batch"
    )
    assert region.count(RECHECK) == 1, "a client uses a view only when its sequence number did not change"
    assert region.count(PENDING_RECHECK) == 1, (
        "a client reads the recorded targets only between two steps of their sequence number"
    )
    # A copy is packed by cpu_surface_copy or by cpu_surface_prefetch_pack. Each
    # caller of the pack publishes the surface after the pack returned.
    body = function(region, "cpu_surface_copy")
    assert body.index("rsx_surface_readback_rows(") < body.index("cpu_surface_view_update(r);"), (
        "cpu_surface_copy publishes a copy after it packed the bytes"
    )
    body = function(region, "cpu_surface_prefetch_pack")
    assert body.index("rsx_surface_readback_rows(") < body.index("r->cpu_generation=generation;"), (
        "cpu_surface_prefetch_pack holds the generation after it packed the bytes"
    )
    for name in ("cpu_surface_prefetch_take", "cpu_surface_stale_land"):
        body = function(region, name)
        assert body.index("cpu_surface_prefetch_pack(") < body.index("cpu_surface_view_update(r);"), (
            name + " publishes a copy after it packed the bytes"
        )
    for hook in ("cpu_surface_bind(", "cpu_surface_written(", "cpu_surface_retire("):
        assert backend.count(hook) >= 1, "the renderer reaches " + hook[:-1] + " through the backend"
    written = function(source, "cpu_surface_written")
    assert written.count("gpu_generation++;") == 2 and written.count(";cpu_surface_view_update(&s_d3d.off_rt[") == 2, "each recorded write publishes its surface"
    assert "cpu_surface_view_update(r);" in function(source, "cpu_surface_bind"), "a bound surface is published"


def record_failure(run):
    """The profile record of each served read, read by the production reader
    scripts/analysis/cpu_surface_report.py: no queue, no service, the served
    surfaces counted."""
    expected = [(int(a, 16), int(b), int(h)) for a, b, h in FAST_LINE.findall(run.stdout)]
    try:
        records = [cpu_surface_report.parse_record(line) for line in run.stderr.splitlines()]
        records = [record for record in records if record is not None]
    except ValueError as exc:
        return "the profile reader rejected a record: %s" % exc
    if len(records) != len(expected):
        return "%d records for %d served reads" % (len(records), len(expected))
    for record, (address, bytes_, hits) in zip(records, expected):
        if (record["address"], record["bytes"]) != (address, bytes_):
            return "record of %08X/%u is missing" % (address, bytes_)
        wrong = [key for key in ("queue", "service", "return", "copies") if record[key]]
        wrong += [key for key in ("matched", "hits") if record[key] != hits]
        if wrong:
            return "record of %08X/%u: %s" % (
                address, bytes_, ", ".join("%s=%d" % (key, record[key]) for key in wrong))
        if record["client"] != 7:
            return "record of %08X/%u names the wrong client" % (address, bytes_)
    return None


# (name, where, [(before, after), ...])
MUTANTS = [
    ("store-copies-nothing", "region", [(STORE_COPY, STORE_COPY.replace("        cpu_surface_copy(r);\n", ""))]),
    ("store-counts-no-match", "region", [(STORE_MATCHED, "        cpu_surface_copy(r);\n")]),
    ("store-copies-every-surface", "region", [(STORE_RANGE, "        if(stop<first)continue;\n")]),
    ("store-ignores-a-pending-surface", "region", [(STORE_SCAN + "    }\n    return cpu_surface_view_load", "        (void)state;\n    }\n    return cpu_surface_view_load")]),
    ("store-ignores-recorded-draws", "region", [(STORE_RECORDED, "        (void)overlaps;\n")]),
    ("views-off-without-the-fast-read", "region", [(" && !s_cpu_surface_stale_count && !s_cpu_surface_write_sync)return;", " && !s_cpu_surface_stale_count)return;")]),
    ("serves-superseded-generation", "region",
     [("return ready?CPU_SURFACE_VIEW_READY:CPU_SURFACE_VIEW_PENDING;", "return ready?CPU_SURFACE_VIEW_READY:CPU_SURFACE_VIEW_READY;")]),
    ("serves-during-update", "region",
     [("    D3D12_RANGE range={0,(SIZE_T)bytes};void *mapped=NULL;\n",
       "    r->cpu_generation=r->gpu_generation;cpu_surface_view_update(r);\n"
       "    D3D12_RANGE range={0,(SIZE_T)bytes};void *mapped=NULL;\n")]),
    ("serves-during-prefetch-update", "region",
     [("    D3D12_RANGE range={0,(SIZE_T)e->readback_bytes};void *mapped=NULL;\n",
       "    r->cpu_generation=r->gpu_generation;cpu_surface_view_update(r);\n"
       "    D3D12_RANGE range={0,(SIZE_T)e->readback_bytes};void *mapped=NULL;\n")]),
    ("copy-never-publishes", "region",
     [("    r->cpu_generation=r->gpu_generation;cpu_surface_view_update(r);\n    if(s_cpu_surface_profile_active) {",
       "    r->cpu_generation=r->gpu_generation;\n    if(s_cpu_surface_profile_active) {")]),
    ("prefetch-never-publishes", "region",
     [("e->used++;cpu_surface_view_update(r);", "e->used++;")]),
    ("adjacent-below-overlaps", "region", [("(u64)address+bytes<=begin", "(u64)address+bytes<begin")]),
    ("adjacent-above-overlaps", "region", [("if((u64)address>=end || ", "if((u64)address>end || ")]),
    ("ignores-later-surface", "region",
     [("            hits++;\n        }", "            hits++;break;\n        }")]),
    ("serves-unowned-read", "region", [("    if(!hits)return 0;\n", "")]),
    ("ignores-switch", "region", [("    if(!s_cpu_surface_fast)return 0;\n", "")]),
    ("odd-sequence-served", "region",
     [("    if(sequence&1)return CPU_SURFACE_VIEW_CHANGING;\n", "")]),
    ("fast-read-never-noted", "region", [(NOTE, "")]),
    ("refresh-ignores-note", "region", [(REFRESH_VIEW + "        " + REFRESH_NOTE + "\n", "")]),
    ("refresh-leaves-note", "region",
     [(REFRESH_NOTE, "if(view && cpu_surface_view_load(&view->noted))e->wanted=1;")]),
    ("retire-keeps-note", "region", [("    if(v)cpu_surface_view_exchange(&v->noted,0);\n", "    (void)v;\n")]),
    ("fast-record-missing", "region",
     [(RECORD, "fast.profile.matched=fast.profile.hits=hits;")]),
    ("fast-record-wrong-hits", "region",
     [(RECORD, "fast.profile.matched=fast.profile.hits=1;cpu_surface_profile_emit(&fast);")]),
    ("fast-record-measures-wait", "region",
     [("fast.profile.queued=fast.profile.started=fast.profile.finished=fast.profile.returned=cpu_surface_tick();",
       "fast.profile.queued=cpu_surface_tick();fast.profile.started=fast.profile.finished=fast.profile.returned=cpu_surface_tick();")]),
    ("write-keeps-view-ready", "tail",
     [(";cpu_surface_view_update(&s_d3d.off_rt[primary]);}", ";}"),
      (";cpu_surface_view_update(&s_d3d.off_rt[secondary[i]]);}", ";}")]),
    ("bind-never-publishes", "tail",
     [("cpu_surface_fail(\"guest surface registration\",E_INVALIDARG);\n    cpu_surface_view_update(r);\n",
       "cpu_surface_fail(\"guest surface registration\",E_INVALIDARG);\n")]),
    ("retire-keeps-view", "tail",
     [("r->gpu_generation=r->cpu_generation=0;cpu_surface_view_retire(r);", "r->gpu_generation=r->cpu_generation=0;")]),
    ("growth-drops-views", "region",
     [("        cpu_surface_view_store(&table[i].begin,cpu_surface_view_load(&old[i].begin));\n"
       "        cpu_surface_view_store(&table[i].end,cpu_surface_view_load(&old[i].end));\n"
       "        cpu_surface_view_store(&table[i].ready,cpu_surface_view_load(&old[i].ready));\n", "")]),
    ("growth-drops-notes", "region",
     [("        cpu_surface_view_store(&table[i].noted,cpu_surface_view_load(&old[i].noted));\n", "")]),
    ("replaced-table-serves", "region",
     [("    for(u64 i=0;i<count;i++)cpu_surface_view_store(&old[i].sequence,cpu_surface_view_load(&old[i].sequence)+1);\n",
       "")]),
    ("growth-keeps-count", "region",
     [("(uintptr_t)table|next<<CPU_SURFACE_VIEW_COUNT", "(uintptr_t)table|count<<CPU_SURFACE_VIEW_COUNT")]),
    ("ignores-recorded-target", "region", [(PENDING_CHECK, "if(pending&1 || ")]),
    ("serves-changing-targets", "region",
     [(PENDING_CHECK, "if(cpu_surface_pending_overlaps(address,bytes) || ")]),
]
# Mutants of order and hooks that only the wiring check sees.
def in_function(text, name, before, after):
    """One replacement inside one production function of text."""
    body = function(text, name)
    assert body.count(before) == 1, (name, before)
    return text.replace(body, body.replace(before, after))


WIRING_MUTANTS = [
    ("request-without-fast-path", {"request": lambda text: text.replace(CALL, "")}),
    ("request-queues-first", {"request": lambda text: text.replace(CALL + "\n", "").replace(
        QUEUE_CALL, QUEUE_CALL + "    " + CALL + "\n")}),
    ("switch-unread", {"init": lambda text: text.replace(SWITCH + "\n", "")}),
    ("changed-sequence-served", {"region": lambda text: text.replace("    " + RECHECK + "\n", "")}),
    ("copy-publishes-before-pack", {"region": lambda text: in_function(
        text, "cpu_surface_copy", "    D3D12_RANGE range={0,(SIZE_T)bytes};void *mapped=NULL;\n",
        "    cpu_surface_view_update(r);\n    D3D12_RANGE range={0,(SIZE_T)bytes};void *mapped=NULL;\n")}),
    ("store-handler-missing", {"init": lambda text: text.replace(STORE_INSTALL, "")}),
    ("store-queues-as-a-read", {"queue": lambda text: text.replace("request.write=write;", "")}),
    ("store-queues-without-its-kind", {"request": lambda text: text.replace("bytes,write,client_thread);", "bytes,0,client_thread);")}),
    ("prompt-service-reads-for-a-store", {"source": lambda text: text.replace(
        "if(ready->write)cpu_surface_write(ready->address,ready->bytes);else cpu_surface_read(", "cpu_surface_read(")}),
    ("pending-change-served", {"region": lambda text: text.replace(PENDING_RECHECK, "")}),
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
    backend = backend_path.read_text(encoding="utf-8")
    fixture_path = ROOT / "scripts/fixtures/cpu_surface_fast_read.c"
    fixture = fixture_path.read_text(encoding="utf-8")
    prefetch_path = ROOT / "scripts/fixtures/cpu_surface_prefetch.c"
    prefetch = prefetch_path.read_text(encoding="utf-8")
    for marker in ("/* PREFETCH_MODEL */", "/* PRODUCTION_REGION */", "/* PRODUCTION_TAIL */",
                   "/* PREFETCH_HELPERS */"):
        assert fixture.count(marker) == 1, marker
    assert fixture.count("/* PRODUCTION_PENDING */") == 1, "/* PRODUCTION_PENDING */"
    assert prefetch.count("/* PRODUCTION */") == 1
    model = prefetch[: prefetch.index("/* PRODUCTION */")]
    helpers = prefetch[prefetch.index("/* ---- Scenario helpers ---- */"): prefetch.index("int main(int argc")]
    assert "static OffRT *surface(" in helpers and "static void boot(" in helpers
    for marker in (START, STOP):
        assert source.count(marker) == 1, marker
    for marker in (PENDING_START, PENDING_STOP):
        assert source.count(marker) == 1, marker
    pending = source[source.index(PENDING_START): source.index(PENDING_STOP)] + "\n" + function(
        source, "cpu_surface_batch_submitted") + "\n" + function(source, "cpu_surface_batch_closed")
    region = source[source.index(START): source.index(STOP)]
    tail = "\n".join(function(source, name) for name in TAIL)
    request, queue = function(source, "cpu_surface_request"), function(source, "cpu_surface_queue")
    init = source[source.index("static void cpu_surface_init"): source.index("static void cpu_surface_retire")]

    out = ROOT / "build/self-tests/cpu-surface-fast-read"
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

    def build(name, region_text, tail_text):
        folder = out / name
        folder.mkdir(exist_ok=True)
        c = folder / "check.c"
        text = fixture
        for marker, value in (("/* PREFETCH_MODEL */", model), ("/* PRODUCTION_REGION */", region_text),
                              ("/* PRODUCTION_TAIL */", tail_text), ("/* PRODUCTION_PENDING */", pending),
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

    def run(exe):
        r = subprocess.run([str(exe)], capture_output=True, text=True, timeout=300)
        return r

    def check(name, region_text, tail_text):
        """None when the composed program passes, else the reason it fails."""
        exe = build(name, region_text, tail_text)
        r = run(exe)
        (exe.parent / "run.log").write_text(r.stdout + r.stderr, encoding="utf-8")
        report["commands"].append({"name": name, "returncode": r.returncode, "kind": "run"})
        save()
        if r.returncode:
            lines = [line for line in r.stderr.splitlines() if line.startswith("FAIL")]
            return "exit %d: %s" % (r.returncode, lines[-1] if lines else r.stderr.strip()[-200:])
        if "PASS:" not in r.stdout:
            return "no PASS line"
        return record_failure(r)

    wiring(source, region, request, queue, init, backend)
    print("PASS wiring: direct path, fast path before the queue, switch, one handler, backend hooks")

    failure = check("actual", region, tail)
    assert failure is None, "actual: " + failure
    r = run(out / "actual" / ("check.exe" if os.name == "nt" else "check"))
    print(r.stdout.strip())
    print("PASS: records of served reads: queue=0 service=0 return=0")

    for name, where, changes in MUTANTS:
        texts = {"region": region, "tail": tail}
        for before, after in changes:
            assert texts[where].count(before) == 1, (name, before)
            texts[where] = texts[where].replace(before, after)
        failure = check(name, texts["region"], texts["tail"])
        assert failure is not None, "mutant survived: " + name
        report["mutants_rejected"].append(name)
        save()
        print("PASS mutant " + name + " rejected: " + failure)

    for name, changes in WIRING_MUTANTS:
        texts = {"source": source, "region": region, "request": request, "queue": queue, "init": init, "backend": backend}
        for where, change in changes.items():
            changed = change(texts[where])
            assert changed != texts[where], (name, where)
            texts[where] = changed
        try:
            wiring(**texts)
        except AssertionError as exc:
            report["wiring_mutants_rejected"].append(name)
            save()
            print("PASS wiring mutant " + name + " rejected: " + str(exc))
            continue
        raise AssertionError("wiring mutant survived: " + name)

    report["passed"] = True
    save()
    print(
        "PASS: fast CPU surface read, view publication, prefetch note and wiring ("
        + str(len(MUTANTS)) + " mutants and " + str(len(WIRING_MUTANTS)) + " wiring mutants rejected)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
