"""Compile the production prompt CPU surface service against an authored queue model, plus mutants."""

import os
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
MARK = "/* Prompt service between batches."
GIVEN = "#define CPU_SURFACE_GIVEN_MS "   # how long a given block leaves the batch open; the service follows


def main():
    source = (ROOT / "vendor/ps3recomp/libs/video/rsx_cpu_surface.inc").read_text(
        encoding="utf-8"
    )
    out = ROOT / "build/self-tests/cpu-surface-prompt"
    out.mkdir(parents=True, exist_ok=True)
    fixture = (ROOT / "scripts/fixtures/cpu_surface_prompt.c").read_text(
        encoding="utf-8"
    )
    declarations = source[
        source.index("typedef struct CpuSurfaceRequest") : source.index(
            "static ID3D12CommandAllocator"
        )
    ]
    helper = source[
        source.index("static int s_cpu_surface_profile;") : source.index(
            "static void cpu_surface_fence_wait"
        )
    ]
    # The helper slice also declares switches that only functions outside the
    # slice read. Reference them: their value is not under test here.
    helper += "\nstatic void cpu_surface_slice_switches_used(void){(void)s_cpu_surface_snapshot_fast;}\n"
    assert source.count(MARK) == 1
    assert source.count(GIVEN) == 1
    given = source[
        source.index(GIVEN) : source.index("static void cpu_surface_service(")
    ]
    prompt = (
        given
        + source[source.index(MARK) : source.index("static void cpu_surface_init")]
    )
    capture = source[source.index("static void cpu_surface_capture") :]
    steps = [
        "const u32 address=draw->cpu_address[i],pitch=draw->cpu_pitch[i];",
        "rsx_read_sync_memo_mark(&s_cpu_surface_mark_memo,address,(u64)pitch*rows);",
        "cpu_surface_pending_add(address,pitch,rows);",
        "cpu_surface_service_ready();",
    ]
    places = [capture.index(step) for step in steps]
    assert places == sorted(
        places
    ), "recorded draws must mark and register pending targets, then serve"
    init = source[
        source.index("static void cpu_surface_init") : source.index(
            "static void cpu_surface_retire"
        )
    ]
    assert "RSX_CPU_SURFACE_PROMPT" in init and "cpu_surface_batch_submitted();" in init
    backend = (ROOT / "vendor/ps3recomp/libs/video/rsx_d3d12_backend.c").read_text(
        encoding="utf-8"
    )
    body = backend[backend.index("static void render_frame(void)") :]
    body = body[: body.index("\nstatic ")]
    assert (
        body.index("submit_recorded_commands();")
        < body.index("cpu_surface_batch_submitted();")
        < body.index("cpu_surface_frame_complete();")
    ), "pending writes reset only after the batch is submitted"
    assert "RSX_CPU_SURFACE_FLUSH" in init
    flush = backend[
        backend.index("static void cpu_surface_flush_recorded") : backend.index(
            "static void ensure_draw_record_capacity"
        )
    ]
    assert (
        flush.index("cpu_surface_flush_wanted(at_pump)")
        < flush.index("s_d3d.initialized")
        and "submit_record_capacity(NULL, 0);" in flush
    ), "early submission takes the capacity-drain path"
    capacity = backend[backend.index("static void ensure_draw_record_capacity") :]
    capacity = capacity[: capacity.index("\nstatic ")]
    assert capacity.index("cpu_surface_flush_recorded(0);") < capacity.index(
        "rsx_record_batch_room("
    ), "submit at a draw boundary, before the next record"
    pump = backend[backend.index("int rsx_d3d12_backend_pump_messages(void)") :]
    pump = pump[: pump.index("\n}")]
    assert pump.index("cpu_surface_flush_recorded(1);") < pump.index(
        "cpu_surface_service(0);"
    ), "idle pump submits before it serves"

    def compose(block, template, flush_block):
        text = template
        for marker, value in [
            ("DECLARATIONS", declarations),
            ("HELPERS", helper),
            ("PROMPT", block),
            (
                "FLUSH",
                flush_block.replace("s_d3d.initialized", "initialized_for_owner()"),
            ),
        ]:
            text = text.replace("/* PRODUCTION_" + marker + " */", value)
        return text

    compiler = (
        os.environ.get("MV_CLANG")
        or os.environ.get("CC")
        or ("clang-cl" if os.name == "nt" else shutil.which("clang") or "cc")
    )
    results = {}

    def build(name, block, template=fixture, flush_block=flush):
        folder = out / name
        folder.mkdir(exist_ok=True)
        c = folder / "check.c"
        c.write_text(compose(block, template, flush_block), encoding="utf-8")
        exe = folder / ("check.exe" if os.name == "nt" else "check")
        if Path(compiler).name.lower() in {"cl", "cl.exe", "clang-cl", "clang-cl.exe"}:
            cmd = [
                compiler,
                "/nologo",
                "/O2",
                "/UNDEBUG",
                "/I" + str(ROOT / "vendor/ps3recomp/libs/video"),
                "/I" + str(ROOT / "vendor/ps3recomp/include"),
                "/std:c17",
                str(c),
                "/Fo" + str(folder) + os.sep,
                "/Fe" + str(exe),
            ]
        else:
            cmd = [
                compiler,
                "-std=c11",
                "-O2",
                "-UNDEBUG",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-Wno-unused-function",
                "-I" + str(ROOT / "vendor/ps3recomp/libs/video"),
                "-I" + str(ROOT / "vendor/ps3recomp/include"),
                str(c),
                "-o",
                str(exe),
                "-pthread",
            ]
        if "snapshot_ranges" in declarations:
            option = (
                "/DFIXTURE_SNAPSHOTS=1"
                if Path(compiler).name.lower()
                in {"cl", "cl.exe", "clang-cl", "clang-cl.exe"}
                else "-DFIXTURE_SNAPSHOTS=1"
            )
            cmd.insert(1, option)
        (folder / "command.json").write_text(json.dumps(cmd, indent=2))
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        (folder / "build.log").write_text(r.stdout + r.stderr)
        assert r.returncode == 0, r.stdout + r.stderr
        r = subprocess.run([str(exe)], capture_output=True, text=True, timeout=60)
        (folder / "run.log").write_text(r.stdout + r.stderr)
        results[name] = {"build": 0, "run": r.returncode}
        return r

    r = build("actual", prompt)
    print(r.stdout + r.stderr, end="")
    if r.returncode:
        return r.returncode
    threads = (ROOT / "scripts/fixtures/cpu_surface_prompt_threads.c").read_text(
        encoding="utf-8"
    )
    r = build("threads", prompt, threads)
    print(r.stdout + r.stderr, end="")
    if r.returncode:
        return r.returncode
    mutants = [
        (
            "adjacent-below-overlaps",
            "(u64)address+bytes>cpu_surface_view_load(&s_cpu_surface_pending[i].begin)",
            "(u64)address+bytes>=cpu_surface_view_load(&s_cpu_surface_pending[i].begin)",
        ),
        (
            "adjacent-above-overlaps",
            "if((u64)address<cpu_surface_view_load(&s_cpu_surface_pending[i].end)",
            "if((u64)address<=cpu_surface_view_load(&s_cpu_surface_pending[i].end)",
        ),
        (
            "no-submit-reset",
            "    cpu_surface_view_store(&s_cpu_surface_pending_count,0);cpu_surface_view_store(&s_cpu_surface_pending_overflow,0);\n",
            "    (void)0;\n",
        ),
        ("stale-tail", "    s_cpu_surface_tail=kept;\n", "    (void)kept;\n"),
        ("serves-during-replay", "    if(s_cpu_surface_recording)return;", ""),
        ("ignores-overflow", "    if(cpu_surface_view_load(&s_cpu_surface_pending_overflow))return 1;\n", ""),
        (
            "flush-ignores-overlap",
            "(s_cpu_surface_flush && cpu_surface_pending_overlaps(request->address,request->bytes));",
            "s_cpu_surface_flush;",
        ),
        (
            "flush-ignores-its-switch",
            "(s_cpu_surface_flush && cpu_surface_pending_overlaps(",
            "((s_cpu_surface_flush || request) && cpu_surface_pending_overlaps(",
        ),
        (
            "flush-head-only",
            "request && !wanted;request=request->next)",
            "request && !wanted;request=NULL)",
        ),
        ("flush-during-replay", "    if(s_cpu_surface_recording)return 0;", ""),
        ("last-range-outlives-submit", "    if(hit<count && ", "    if("),
        (
            "last-range-ignores-its-end",
            " && end<=cpu_surface_view_load(&s_cpu_surface_pending[hit].end)",
            "",
        ),
        (
            "last-range-ignores-its-start",
            "cpu_surface_view_load(&s_cpu_surface_pending[hit].begin)<=begin && ",
            "",
        ),
        (
            "larger-range-keeps-the-old-end",
            "        if(end>last)cpu_surface_view_store(&s_cpu_surface_pending[i].end,end);\n",
            "",
        ),
        (
            "larger-range-keeps-the-old-start",
            "        if(begin<first)cpu_surface_view_store(&s_cpu_surface_pending[i].begin,begin);\n",
            "",
        ),
        ("neighbours-stay-apart", "if(begin>last || end<first)continue;", "if(begin>=last || end<=first)continue;"),
        ("joins-over-a-gap", "if(begin>last || end<first)continue;", "if(begin>last+0x100 || end<first)continue;"),
        (
            "flush-any-thread",
            "if(InterlockedCompareExchange(&s_cpu_surface_thread,0,0)!=(LONG)GetCurrentThreadId())return 0;",
            "",
        ),
    ]
    mutants.append(
        (
            "bypasses-snapshot-barrier",
            "        if(request->snapshot_ranges){kept=s_cpu_surface_tail;break;}",
            "",
        )
    )
    mutants.extend(
        [
            (
                "flush-recording-before-owner",
                "return 0;   /* unlocked hint, as in service_ready */",
                "return 0;\n    if(s_cpu_surface_recording)return 0;",
            ),
            (
                # The barrier never holds, but the loop still reads `behind`: a
                # mutant must fail at run time, not by an unused variable
                # (-Werror=unused-but-set-variable on clang).
                "flush-bypasses-snapshot-barrier",
                "        if(behind && request->write!=CPU_SURFACE_GIVEN)continue;\n",
                "        if((behind && request->write!=CPU_SURFACE_GIVEN) && 0)continue;\n",
            ),
            (
                "store-served-as-a-read",
                "if(ready->write)cpu_surface_write(ready->address,ready->bytes);else cpu_surface_read(",
                "cpu_surface_read(",
            ),
            (
                "given-served-between-draws",
                "if(request->write==CPU_SURFACE_GIVEN || cpu_surface_pending_overlaps(",
                "if(cpu_surface_pending_overlaps(",
            ),
            (
                "given-ends-the-batch-at-once",
                "(request->write==CPU_SURFACE_GIVEN && !cpu_surface_given_early(request))",
                "(request->write==CPU_SURFACE_GIVEN)",
            ),
            (
                "given-never-ends-the-batch",
                "(request->write==CPU_SURFACE_GIVEN && !cpu_surface_given_early(request)) || ",
                "",
            ),
            (
                "given-waits-for-the-flush-switch",
                "wanted=(request->write==CPU_SURFACE_GIVEN && ",
                "wanted=(s_cpu_surface_flush && request->write==CPU_SURFACE_GIVEN && ",
            ),
            (
                "each-request-waits-as-a-given-block",
                "return request->write==CPU_SURFACE_GIVEN && GetTickCount64()",
                "return GetTickCount64()",
            ),
        ]
    )
    # The byte-only main transport and snapshot-enabled native branch share this checker.
    if "snapshot_ranges" not in declarations:
        mutants = [
            case
            for case in mutants
            if case[0]
            not in {"bypasses-snapshot-barrier", "flush-bypasses-snapshot-barrier"}
        ]
    for name, before, after in mutants:
        assert prompt.count(before) == 1, (name, before)
        bad = build(name, prompt.replace(before, after))
        assert bad.returncode != 0 and "FAIL" in bad.stderr, (
            name,
            bad.returncode,
            bad.stdout,
            bad.stderr,
        )
        print(
            "PASS mutant " + name + " rejected: " + bad.stderr.strip().splitlines()[-1]
        )
    # RSX_RETIRE_STATS=1 attributes a submission to one reason: the owner-only
    # checks run first, in the production order, before any GPU state is read.
    decision = (
        "    int reason = 0;\n"
        "    if (cpu_surface_flush_wanted(at_pump)) reason = RSX_RETIRE_READ;\n"
        "    else if (cpu_surface_eager_wanted(at_pump)) reason = RSX_RETIRE_EAGER;\n"
        "    if (reason && s_d3d.initialized && s_d3d.draw_count) {\n"
    )
    assert flush.count(decision) == 1
    bad_flush = flush.replace(
        decision,
        "    int reason = s_d3d.initialized && s_d3d.draw_count;\n"
        "    if (reason && cpu_surface_flush_wanted(at_pump)) reason = RSX_RETIRE_READ;\n"
        "    else if (reason && cpu_surface_eager_wanted(at_pump)) reason = RSX_RETIRE_EAGER;\n"
        "    if (reason) {\n",
    )
    assert bad_flush != flush
    bad = build("flush-state-before-owner", prompt, flush_block=bad_flush)
    assert bad.returncode != 0 and "GPU state read by another thread" in bad.stderr
    print("PASS mutant flush-state-before-owner rejected")
    eager_check = "    else if (cpu_surface_eager_wanted(at_pump)) reason = RSX_RETIRE_EAGER;\n"
    assert flush.count(eager_check) == 1
    bad = build("flush-ignores-eager", prompt, flush_block=flush.replace(eager_check, ""))
    assert bad.returncode != 0 and "eager request submits" in bad.stderr
    print("PASS mutant flush-ignores-eager rejected")
    assert "atomic_load_explicit(&s_cpu_surface_head,memory_order_acquire)" in prompt
    (out / "result.json").write_text(
        json.dumps(
            {
                "commands": results,
                "mutants": [m[0] for m in mutants] + ["flush-state-before-owner", "flush-ignores-eager"],
                "concurrent_requests": 256,
                "source_sha256": hashlib.sha256(source.encode("utf-8")).hexdigest(),
                "backend_sha256": hashlib.sha256(backend.encode("utf-8")).hexdigest(),
            },
            indent=2,
        )
    )
    print(
        "PASS: prompt CPU surface service, early submission and wiring ("
        + str(len(mutants) + 2)
        + " mutants rejected)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
