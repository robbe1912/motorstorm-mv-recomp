#!/usr/bin/env python3
"""Check PS3RECOMP_SPU_SIGNAL_POLL_MS clamping, missed-wake latency, and wall-time drain.

Compiles production vendor/ps3recomp/runtime/spu/spu_workload.c against
scripts/fixtures/spu_signal_poll.c on Windows and Linux, checks default 2 ms
polling, clamping [1..1000], explicit 1000 ms override, and wall-time
LBP_WS_DRAIN=1, then rejects targeted mutants."""
import argparse
import os
from pathlib import Path
import platform
import shutil
import re
import subprocess

from project import ROOT, build_environment

CLAMP_CASES = [
    (None, 2),
    ("0", 1),
    ("-5", 1),
    ("1", 1),
    ("10", 10),
    ("1000", 1000),
    ("5000", 1000),
]

MUTANTS = [
    (
        "hardcoded-1000ms",
        [
            ("SleepConditionVariableSRW(&s_sig_cv, &s_sig_lock, (DWORD)poll_ms, 0)",
             "SleepConditionVariableSRW(&s_sig_cv, &s_sig_lock, 1000, 0)"),
            ("ts.tv_sec += poll_ms / 1000;\n"
             "        ts.tv_nsec += (long)(poll_ms % 1000) * 1000000L;",
             "ts.tv_sec += 1;"),
        ],
        "missed-wake-default",
    ),
    (
        "unclamped-low",
        [("parsed < 1 ? 1 :", "parsed < 0 ? 0 :")],
        "clamp",
    ),
    (
        "unclamped-high",
        [("(parsed > 1000 ? 1000 : parsed)", "parsed")],
        "clamp",
    ),
    (
        "poll-count-drain",
        [("const unsigned el = (unsigned)((spu_wait_signal_now_ms() - t_start) / 1000ull);",
          "const unsigned el = (*secs) + 1u;")],
        "drain",
    ),
]


def compile_fixture(compiler, root, fixture, out, env, extra_includes=()):
    out.mkdir(parents=True, exist_ok=True)
    units = [
        "spu_drain", "spu_lockstep", "spu_coherency",
        "spurs_policy", "spurs_job", "spu_tsp_weak", "spu_vm_pagemap",
        "spurs_policy_blob_weak", "spu_interp", "spu_task_lifecycle",
    ]
    if (root / "runtime/spu/spu_float_simd.c").is_file():
        units.append("spu_float_simd")
    exe = out / ("fixture.exe" if os.name == "nt" else "fixture")
    includes = list(extra_includes) + [
        root / "include", root / "runtime/spu",
        root / "runtime/platform", root / "libs/spurs",
    ]
    cmd = [
        compiler, str(fixture),
        str(ROOT / "scripts/fixtures/spurs_policy_counter_intercepts.c"),
        *[str(root / "runtime/spu" / f"{u}.c") for u in units],
        str(root / "runtime/platform/win32_compat.c"),
        str(root / "runtime/memory/guest_read_sync.c"),
        str(root / "runtime/platform/thread_name.c"),
        str(root / "runtime/syscalls/spu_ea_alias.c"),
        str(ROOT / "scripts/fixtures/ppu_fm_window_off.c"),
        str(root / "runtime/diag/loadtime_trace.c"),
    ]
    if os.name == "nt":
        cmd += [
            "/nologo", "/std:c17", "/O2", "/UNDEBUG", "/Gy", "/Gw",
            *["/I" + str(p) for p in includes],
            "/Fo" + str(out) + os.sep, "/Fe" + str(exe), "/link", "/OPT:REF",
        ]
    else:
        cmd += [
            "-std=gnu17", "-D_GNU_SOURCE", "-O2", "-UNDEBUG",
            "-ffunction-sections", "-fdata-sections",
            "-Wl,-dead_strip" if platform.system() == "Darwin" else "-Wl,--gc-sections",
            *["-I" + str(p) for p in includes],
            "-pthread", "-lm", "-o", str(exe),
        ]
    built = subprocess.run(cmd, env=env, cwd=out, capture_output=True, text=True, timeout=180)
    (out / "build.log").write_text(built.stdout + built.stderr, encoding="utf-8")
    if built.returncode != 0:
        raise SystemExit(f"Build failed ({out / 'build.log'}):\n{built.stdout}{built.stderr}")
    return exe


def run_fixture(exe, env, mode, extra_env):
    run_env = {k: v for k, v in env.items() if k not in ("PS3RECOMP_SPU_SIGNAL_POLL_MS", "LBP_WS_DRAIN")}
    run_env.update(extra_env)
    return subprocess.run(
        [str(exe), mode], env=run_env, cwd=exe.parent,
        capture_output=True, text=True, timeout=15,
    )


def parse_kv(text):
    return dict(re.findall(r"(\w+)=(-?\d+)", text))


def verify_clamp(exe, env):
    for raw, want in CLAMP_CASES:
        extra = {} if raw is None else {"PS3RECOMP_SPU_SIGNAL_POLL_MS": raw}
        ran = run_fixture(exe, env, "poll-ms", extra)
        assert ran.returncode == 0, ran.stderr
        got = int(parse_kv(ran.stdout)["poll_ms"])
        assert got == want, f"PS3RECOMP_SPU_SIGNAL_POLL_MS={raw!r}: got {got}, want {want}"


def verify_missed_wake_default(exe, env):
    ran = run_fixture(exe, env, "missed-wake", {})
    assert ran.returncode == 0, ran.stderr
    kv = parse_kv(ran.stdout)
    assert kv["rc"] == "0" and kv["cleared"] == "1", kv
    elapsed = int(kv["elapsed_ms"])
    assert elapsed < 250, f"default missed-wake took {elapsed} ms (expected < 250 ms)"


def verify_missed_wake_1000(exe, env):
    ran = run_fixture(exe, env, "missed-wake", {"PS3RECOMP_SPU_SIGNAL_POLL_MS": "1000"})
    assert ran.returncode == 0, ran.stderr
    kv = parse_kv(ran.stdout)
    assert kv["rc"] == "0" and kv["cleared"] == "1", kv
    elapsed = int(kv["elapsed_ms"])
    assert elapsed >= 500, f"1000 ms override returned too early: {elapsed} ms"


def verify_drain(exe, env):
    ran = run_fixture(exe, env, "drain", {"PS3RECOMP_SPU_SIGNAL_POLL_MS": "2", "LBP_WS_DRAIN": "1"})
    assert ran.returncode == 0, ran.stderr
    kv = parse_kv(ran.stdout)
    elapsed = int(kv["elapsed_ms"])
    assert 800 <= elapsed <= 2500, f"LBP_WS_DRAIN=1 elapsed {elapsed} ms (expected 800..2500 ms)"
    assert ran.stderr.count("sleeping 1s in WAIT_SIGNAL") == 1, ran.stderr


def main():
    build_env = build_environment()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mutants", action="store_true", help="Accepted for compatibility; mutants always run")
    parser.add_argument("--runtime", type=Path, default=ROOT / "vendor/ps3recomp")
    parser.add_argument("--output", type=Path, default=ROOT / "build/self-tests/spu-signal-poll")
    parser.add_argument(
        "--compiler",
        default=os.environ.get("CC") or (
            build_env.get("MV_CLANG", "clang-cl") if os.name == "nt" else build_env.get("CC", "cc")
        ),
    )
    args = parser.parse_args()
    root = args.runtime.resolve()
    out = args.output.resolve()
    fixture = (ROOT / "scripts/fixtures/spu_signal_poll.c").resolve()
    env = {
        k: v for k, v in build_env.items()
        if not k.startswith(("SPU_", "SPURS_", "YDKJ_", "LBP_", "GH3_", "PS3RECOMP_SPU_SIGNAL"))
    }

    exe = compile_fixture(args.compiler, root, fixture, out / "actual", env)
    verify_clamp(exe, env)
    verify_missed_wake_default(exe, env)
    verify_missed_wake_1000(exe, env)
    verify_drain(exe, env)
    print(f"PASS actual PS3RECOMP_SPU_SIGNAL_POLL_MS on {platform.system()}: clamp, 2 ms missed-wake, 1000 ms override, wall-time drain")

    source_orig = (root / "runtime/spu/spu_workload.c").read_text(encoding="utf-8")
    checks = {
        "clamp": verify_clamp,
        "missed-wake-default": verify_missed_wake_default,
        "drain": verify_drain,
    }
    for name, edits, check_kind in MUTANTS:
        mutated = source_orig
        for before, after in edits:
            assert mutated.count(before) == 1, f"mutant {name}: anchor count={mutated.count(before)} for {before!r}"
            mutated = mutated.replace(before, after, 1)
        mutant_dir = out / name
        (mutant_dir / "runtime/spu").mkdir(parents=True, exist_ok=True)
        (mutant_dir / "libs/spurs").mkdir(parents=True, exist_ok=True)
        for hdr in (root / "runtime/spu").glob("*.h"):
            shutil.copy2(hdr, mutant_dir / "runtime/spu" / hdr.name)
        shutil.copy2(root / "runtime/ps3_log.h", mutant_dir / "runtime/ps3_log.h")
        shutil.copy2(root / "libs/spurs/spurs_taskset.h", mutant_dir / "libs/spurs/spurs_taskset.h")
        (mutant_dir / "runtime/spu/spu_workload.c").write_text(mutated, encoding="utf-8")
        m_exe = compile_fixture(
            args.compiler, root, fixture, mutant_dir, env,
            extra_includes=[mutant_dir / "runtime/spu"],
        )
        try:
            checks[check_kind](m_exe, env)
        except AssertionError as exc:
            print(f"PASS mutant {name} rejected: {exc}")
        else:
            raise AssertionError(f"mutant {name} escaped!")

    print(f"PASS PS3RECOMP_SPU_SIGNAL_POLL_MS on {platform.system()}: {len(MUTANTS)} mutants rejected")


if __name__ == "__main__":
    main()
