#!/usr/bin/env python3
"""Check per-worker SPURS CV wake, inline worker self-admission, and line-commit wake.

Compiles the production vendor/ps3recomp/libs/spurs/cellSpurs.c against
scripts/fixtures/spurs_wakes.c on Windows and Linux, runs behavioral checks
and rejects targeted mutants for each invariant."""
import argparse
import os
from pathlib import Path
import platform
import shutil
import subprocess

from project import ROOT, build_environment

MUTANTS = [
    (
        "broadcast-worker-wake",
        "if (mask & (1u << sn)) WakeConditionVariable(&si->slots[sn].wake);",
        "if (mask & (1u << sn)) { for (u32 k = 0; k < si->nspus; k++) WakeConditionVariable(&si->slots[k].wake); }",
        "default",
        {},
        "per-worker wake regression",
    ),
    (
        "api-unlock-broadcast",
        "static void spurs_api_unlock(struct SpursInst* si)\n{\n"
        "    ReleaseSRWLockExclusive(&s_workload_registry_lock);\n"
        "    ReleaseSRWLockExclusive(&si->lock);\n}",
        "static void spurs_api_unlock(struct SpursInst* si)\n{\n"
        "    ReleaseSRWLockExclusive(&s_workload_registry_lock);\n"
        "    ReleaseSRWLockExclusive(&si->lock);\n"
        "    for (u32 k = 0; k < si->nspus; k++) WakeConditionVariable(&si->slots[k].wake);\n}",
        "default",
        {},
        "per-worker wake regression",
    ),
    (
        "self-pick-disabled",
        "if (spurs_self_pick_on()) {",
        "if (0) {",
        "default",
        {},
        "worker inline self-pick regression",
    ),
    (
        "self-pick-ignores-switch",
        "r = !(e && e[0] == '0' && !e[1]);",
        "r = 1;",
        "no-self-pick",
        {"SPURS_SELF_PICK": "0"},
        "SPURS_SELF_PICK=0 opt-out ignored",
    ),
    (
        "line-commit-missing",
        "    ef_line_committed(line);\n    spurs_line_committed(line);",
        "    ef_line_committed(line);\n    /* omitted */",
        "notify",
        {"SPURS_KERNEL_NOTIFY": "1"},
        "line-commit wake failed",
    ),
]


def compile_fixture(compiler, root, fixture, out, env, extra_includes=()):
    out.mkdir(parents=True, exist_ok=True)
    units = [
        "spu_drain", "spu_lockstep", "spu_coherency", "spu_workload",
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
        str(root / "runtime/diag/spurs_scheduler_observer.c"),
    ]
    if os.name == "nt":
        cmd += [
            "/nologo", "/std:c17", "/O2", "/UNDEBUG", "/Gy", "/Gw",
            "/DPS3_SPURS_SCHEDULER_OBSERVATION=0",
            *["/I" + str(p) for p in includes],
            "/Fo" + str(out) + os.sep, "/Fe" + str(exe), "/link", "/OPT:REF",
        ]
    else:
        cmd += [
            "-std=gnu17", "-D_GNU_SOURCE", "-O2", "-UNDEBUG",
            "-ffunction-sections", "-fdata-sections",
            "-DPS3_SPURS_SCHEDULER_OBSERVATION=0",
            "-Wl,-dead_strip" if platform.system() == "Darwin" else "-Wl,--gc-sections",
            *["-I" + str(p) for p in includes],
            "-pthread", "-lm", "-o", str(exe),
        ]
    built = subprocess.run(cmd, env=env, cwd=out, capture_output=True, text=True, timeout=180)
    (out / "build.log").write_text(built.stdout + built.stderr, encoding="utf-8")
    if built.returncode != 0:
        raise SystemExit(f"Build failed ({out / 'build.log'}):\n{built.stdout}{built.stderr}")
    return exe


def run_mode(exe, env, mode, extra_env):
    run_env = dict(env)
    run_env.update(extra_env)
    return subprocess.run(
        [str(exe), mode], env=run_env, cwd=exe.parent,
        capture_output=True, text=True, timeout=30,
    )


def main():
    build_env = build_environment()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mutants", action="store_true", help="Accepted for compatibility; mutants always run")
    parser.add_argument("--runtime", type=Path, default=ROOT / "vendor/ps3recomp")
    parser.add_argument("--output", type=Path, default=ROOT / "build/self-tests/spurs-wakes")
    parser.add_argument(
        "--compiler",
        default=os.environ.get("CC") or (
            build_env.get("MV_CLANG", "clang-cl") if os.name == "nt" else build_env.get("CC", "cc")
        ),
    )
    args = parser.parse_args()
    root = args.runtime.resolve()
    out = args.output.resolve()
    fixture = (ROOT / "scripts/fixtures/spurs_wakes.c").resolve()
    env = {
        k: v for k, v in build_env.items()
        if not k.startswith(("SPU_", "SPURS_", "YDKJ_", "LBP_", "GH3_"))
    }

    exe = compile_fixture(args.compiler, root, fixture, out / "actual", env)
    for mode, extra_env in (
        ("default", {}),
        ("no-self-pick", {"SPURS_SELF_PICK": "0"}),
        ("notify", {"SPURS_KERNEL_NOTIFY": "1"}),
    ):
        ran = run_mode(exe, env, mode, extra_env)
        print(ran.stdout, end="")
        if ran.stderr:
            print(ran.stderr, end="")
        assert ran.returncode == 0, f"mode {mode} failed with rc={ran.returncode}"

    source_orig = (root / "libs/spurs/cellSpurs.c").read_text(encoding="utf-8")
    for name, before, after, mode, extra_env, expected in MUTANTS:
        assert source_orig.count(before) == 1, f"mutant {name}: anchor count={source_orig.count(before)}"
        mutant_dir = out / name
        (mutant_dir / "libs/spurs").mkdir(parents=True, exist_ok=True)
        for hdr in (root / "libs/spurs").glob("*.h"):
            shutil.copy2(hdr, mutant_dir / "libs/spurs" / hdr.name)
        (mutant_dir / "libs/spurs/cellSpurs.c").write_text(
            source_orig.replace(before, after, 1), encoding="utf-8"
        )
        m_exe = compile_fixture(
            args.compiler, root, fixture, mutant_dir, env,
            extra_includes=[mutant_dir / "libs/spurs"],
        )
        ran = run_mode(m_exe, env, mode, extra_env)
        assert ran.returncode != 0 and expected in ran.stderr, (
            f"mutant {name} escaped (rc={ran.returncode}):\nstdout={ran.stdout}\nstderr={ran.stderr}"
        )
        print(f"PASS mutant {name} rejected: {expected}")

    print(
        f"PASS SPURS wakes on {platform.system()}: per-worker CV, inline self-pick, "
        f"SPURS_SELF_PICK=0, line-commit wake, and {len(MUTANTS)} mutants rejected"
    )


if __name__ == "__main__":
    main()
