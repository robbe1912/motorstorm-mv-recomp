"""Check the native vehicle batch verification and direct execution binding, fixture, and mutants.

Parts:
1. Launcher lines in scripts/run.py (each occurs once and in order) + mutants.
2. Registration lines in native_game_binding.py, native_world.cmake, project.py,
   vehicle_batch_adapter.cpp, and vehicle_update_adapter.cpp + mutants.
3. Authored C++ unit, verification and direct-execution fixture compiled against
   src/motorstorm/vehicle_batch_adapter.cpp in both PPU_FM4=1 and PPU_FM4=0
   builds, plus 4 concrete adapter mutants (wrong mask, wrong num_substeps,
   omitted vtable restore, truncated 0x1E20 copy). Each mutant must fail in
   verify mode and in direct mode.
No game runs.
"""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
LAUNCHER = ROOT / "scripts/run.py"
ADAPTER = ROOT / "src/motorstorm/vehicle_batch_adapter.cpp"
UPDATE_ADAPTER = ROOT / "src/motorstorm/vehicle_update_adapter.cpp"
CMAKE = ROOT / "src/motorstorm/native_world.cmake"
BUILD = ROOT / "scripts/project.py"
SCRIPT = ROOT / "scripts/native_game_binding.py"
FIXTURES = ROOT / "scripts/fixtures"
MOTORSTORM = ROOT / "src/motorstorm"
SPU_RUNTIME = ROOT / "vendor/ps3recomp/runtime/spu"

PROCESS_SYMBOL = "func_008A5F38"
PROCESS_ORIGINAL = "game_original_vehicle_batch_process"
PROCESS_NATIVE = "motorstorm_vehicle_batch_process"
PROCESS_SHA256 = "27d66d9119a1413bfab4f52c600f7224ccdd2dbfdc4cba43d9a23610e379407a"

WAIT_SYMBOL = "func_008A5F78"
WAIT_ORIGINAL = "game_original_vehicle_batch_wait"
WAIT_NATIVE = "motorstorm_vehicle_batch_wait"
WAIT_SHA256 = "dec525c251b963b83de6bef5c31b095adc676759ee136f1ed68e16f908e2667d"

# 1. Launcher lines. Both modes need the build flag and the hash of the selected executable.
# direct also needs the build key vehicle_batch_direct: a verification-only build cannot run it.
ARG = "    ap.add_argument('--vehicle-batch',choices=('0','verify','direct'),default='0',"
HELP_DIRECT = "direct runs an eligible vehicle wave"
GUARD_BUILD = (
    "    if args.vehicle_batch != '0':\n"
    "        identity=admitted['build_identity']\n"
    "        if not identity.get('vehicle_batch') or identity.get('sha256') != admitted['exe_sha256']:\n"
    "            raise SystemExit(f'Vehicle batch {args.vehicle_batch} requires a matching --native-vehicle-batch build; no process launched')\n"
)
GUARD_DIRECT = (
    "        if args.vehicle_batch == 'direct' and not identity.get('vehicle_batch_direct'):\n"
    "            raise SystemExit('Vehicle batch direct requires a matching --native-vehicle-batch build with vehicle_batch_direct; no process launched')"
)
GUARD = GUARD_BUILD + GUARD_DIRECT
POP = "    env.pop('MS_VEHICLE_BATCH',None)"
SET = "    if args.vehicle_batch!='0':env['MS_VEHICLE_BATCH']=args.vehicle_batch"
RECORD = "    if 'MS_VEHICLE_BATCH' in env:record['environment']['MS_VEHICLE_BATCH']=env['MS_VEHICLE_BATCH']"

LAUNCHER_LINES = (
    ("argument", ARG),
    ("build guard", GUARD),
    ("clear inherited", POP),
    ("set", SET),
    ("record", RECORD),
)

LAUNCHER_MUTANTS = {
    "no-argument": (ARG, "    # removed\n"),
    "default-verify": (ARG, ARG.replace("default='0',", "default='verify',")),
    "default-direct": (ARG, ARG.replace("default='0',", "default='direct',")),
    "no-direct-choice": (ARG, ARG.replace("('0','verify','direct')", "('0','verify')")),
    "help-without-direct": (HELP_DIRECT, "mode 2"),
    "no-guard": (GUARD, "    pass"),
    "guard-any-exe": (GUARD, GUARD.replace(" or identity.get('sha256') != admitted['exe_sha256']", "")),
    "no-direct-guard": (GUARD, GUARD_BUILD),
    "direct-guard-any-build": (GUARD, GUARD.replace(" and not identity.get('vehicle_batch_direct')", "")),
    "no-pop": (POP, ""),
    "no-set": (SET, ""),
    "no-record": (RECORD, ""),
}


def audit_launcher(text):
    places = []
    for name, line in LAUNCHER_LINES:
        count = text.count(line)
        assert count == 1, f"launcher: {name} occurs {count} times"
        places.append(text.index(line))
    assert places == sorted(places), "launcher: wrong order"
    help_line = next(line for line in text.splitlines() if line.startswith(ARG))
    for needle in (HELP_DIRECT, "--native-vehicle-batch", "vehicle_batch_direct"):
        assert needle in help_line, f"launcher: the help must name {needle}"


# 2. Registration lines.
REG_CHECKS = (
    (SCRIPT, "process contract",
     f"VEHICLE_BATCH_PROCESS = Contract(PRODUCTION.elf_sha256,\n"
     f"    '{PROCESS_SHA256}',\n"
     f"    '{PROCESS_SYMBOL}', '{PROCESS_ORIGINAL}', '{PROCESS_NATIVE}')"),
    (SCRIPT, "wait contract",
     f"VEHICLE_BATCH_WAIT = Contract(PRODUCTION.elf_sha256,\n"
     f"    '{WAIT_SHA256}',\n"
     f"    '{WAIT_SYMBOL}', '{WAIT_ORIGINAL}', '{WAIT_NATIVE}')"),
    (SCRIPT, "binding option", "parser.add_argument('--native-vehicle-batch', action='store_true',"),
    (SCRIPT, "binding select", "        selected.extend((VEHICLE_BATCH_PROCESS, VEHICLE_BATCH_WAIT))"),
    (CMAKE, "cmake option",
     'option(PORT_NATIVE_VEHICLE_BATCH "Bind the native vehicle batch execution and verification hooks" OFF)'),
    (CMAKE, "cmake binding flag", "        list(APPEND binding_options --native-vehicle-batch)"),
    (CMAKE, "cmake adapter source",
     '        set(vehicle_batch_adapter "${MOTORSTORM_NATIVE_SOURCE_DIR}/vehicle_batch_adapter.cpp")'),
    (BUILD, "project option", "b.add_argument('--native-vehicle-batch',action='store_true'"),
    (BUILD, "project define", "f'-DPORT_NATIVE_VEHICLE_BATCH={\"ON\" if vehicle_batch else \"OFF\"}',"),
    (BUILD, "project identity flag", "identity['vehicle_batch']=vehicle_batch"),
    (BUILD, "project identity direct flag", "identity['vehicle_batch_direct']=vehicle_batch"),
    (ADAPTER, "adapter process entry", f"void {PROCESS_NATIVE}(ppu_context* ctx) {{"),
    (ADAPTER, "adapter wait entry", f"void {WAIT_NATIVE}(ppu_context* ctx) {{"),
    (UPDATE_ADAPTER, "template export",
     "extern \"C\" const MotorstormVehicleTemplate* motorstorm_vehicle_update_template(void) {"),
)


def audit_registration(sources):
    for path, name, needle in REG_CHECKS:
        text = sources[path]
        assert needle in text, f"registration missing {name} in {path.name}"


# 3. C++ fixture and adapter mutants.
ADAPTER_MUTANTS = {
    "wrong-mask-register": (
        "store.gpr[8]._u32[0] = slot.mask;",
        "store.gpr[8]._u32[0] = slot.mask ^ 1u;",
    ),
    "wrong-substeps-register": (
        "store.gpr[6]._u32[0] = slot.num_substeps;",
        "store.gpr[6]._u32[0] = slot.num_substeps + 1u;",
    ),
    "omitted-vtable-restore": (
        "motorstorm_vehicle_restore_ppu_words(slot.output, &saved);",
        "/* mutant: omitted vtable restore */",
    ),
    "truncated-vehicle-copy": (
        "std::memcpy(slot.output, store.ls + tmpl->vehicle_ls, MOTORSTORM_VEHICLE_BYTES);",
        "std::memcpy(slot.output, store.ls + tmpl->vehicle_ls, MOTORSTORM_VEHICLE_BYTES - 16u);",
    ),
}

# (MS_VEHICLE_BATCH, fixture argument). The fixture rejects a value outside 0, verify and direct.
FIXTURE_RUNS = (
    (None, "off"),
    ("0", "off"),
    ("bad", "invalid"),
    ("verify", "verify"),
    ("direct", "direct"),
)


def find_compiler():
    candidates = [os.environ.get("MV_CLANG"), os.environ.get("CXX"), "clang-cl", "clang++", "g++"]
    for c in candidates:
        if not c:
            continue
        found = shutil.which(c)
        if found:
            return found
    raise AssertionError("No C++ compiler found; set MV_CLANG/CXX or run via vc_run.py")


def build_fixture(compiler, adapter_src, out_exe, ppu_fm4):
    name = Path(compiler).name.lower()
    is_cl = "clang-cl" in name or name in ("cl", "cl.exe")
    if is_cl:
        cmd = [
            compiler, "/nologo", "/std:c++17", "/EHsc", "/O2", "/W4",
            "/D_CRT_SECURE_NO_WARNINGS",
            "/DMOTORSTORM_VEHICLE_BATCH_FIXTURE",
            f"/DPPU_FM4={ppu_fm4}",
            f"/I{FIXTURES}", f"/I{MOTORSTORM}", f"/I{SPU_RUNTIME}",
            str(FIXTURES / "native_vehicle_batch.cpp"),
            str(adapter_src),
            f"/Fe:{out_exe}",
        ]
    else:
        # -pthread: the direct mode of the adapter runs jobs on host worker threads.
        cmd = [
            compiler, "-std=c++17", "-O2", "-Wall", "-Wextra", "-Werror", "-pthread",
            "-DMOTORSTORM_VEHICLE_BATCH_FIXTURE",
            f"-DPPU_FM4={ppu_fm4}",
            f"-I{FIXTURES}", f"-I{MOTORSTORM}", f"-I{SPU_RUNTIME}",
            str(FIXTURES / "native_vehicle_batch.cpp"),
            str(adapter_src),
            "-o", str(out_exe),
        ]
    res = subprocess.run(cmd, cwd=out_exe.parent, capture_output=True, text=True)
    if res.returncode != 0:
        raise AssertionError(
            f"Compile failed ({compiler}, PPU_FM4={ppu_fm4}):\n{res.stdout}\n{res.stderr}"
        )


# (MS_VEHICLE_WORKERS, helper threads of the direct batches before the limit of the host)
WORKER_RUNS = ((None, 3), ("0", 0), ("1", 1), ("5", 5), ("11", 11), ("12", 3), ("5x", 3), ("-1", 3))


def run_case(exe, mode_env, arg, cwd, workers=None):
    env = os.environ.copy()
    env.pop("MS_VEHICLE_WORKERS", None)
    if workers is not None:
        env["MS_VEHICLE_WORKERS"] = workers
    if mode_env is None:
        env.pop("MS_VEHICLE_BATCH", None)
    else:
        env["MS_VEHICLE_BATCH"] = mode_env
    return subprocess.run([str(exe), arg], env=env, cwd=cwd, capture_output=True, text=True)


def main():
    # Part 1: Launcher audit + mutants.
    launcher_text = LAUNCHER.read_text(encoding="utf-8")
    audit_launcher(launcher_text)
    for name, (old, new) in LAUNCHER_MUTANTS.items():
        assert old in launcher_text, f"launcher mutant anchor missing: {name}"
        mutated = launcher_text.replace(old, new, 1)
        try:
            audit_launcher(mutated)
        except AssertionError:
            pass
        else:
            raise AssertionError(f"launcher mutant survived: {name}")

    # Part 2: Registration audit + mutants.
    sources = {p: p.read_text(encoding="utf-8") for p in (SCRIPT, CMAKE, BUILD, ADAPTER, UPDATE_ADAPTER)}
    audit_registration(sources)
    for path, name, needle in REG_CHECKS:
        mutated = dict(sources)
        mutated[path] = sources[path].replace(needle, "/* mutant */", 1)
        try:
            audit_registration(mutated)
        except AssertionError:
            pass
        else:
            raise AssertionError(f"registration mutant survived: {name}")

    # Part 3: Fixture builds (PPU_FM4=1 and PPU_FM4=0) + adapter mutants.
    compiler = find_compiler()
    adapter_text = ADAPTER.read_text(encoding="utf-8")
    exe_suffix = ".exe" if os.name == "nt" else ""

    with tempfile.TemporaryDirectory(prefix="vbatch_check_") as tmp:
        tmp_dir = Path(tmp)
        for ppu_fm4 in (1, 0):
            exe = tmp_dir / f"fixture_fm{ppu_fm4}{exe_suffix}"
            build_fixture(compiler, ADAPTER, exe, ppu_fm4)
            for mode_env, arg in FIXTURE_RUNS:
                res = run_case(exe, mode_env, arg, tmp_dir)
                assert res.returncode == 0, (
                    f"fixture failed (PPU_FM4={ppu_fm4}, env={mode_env}, arg={arg}):\n"
                    f"stdout:\n{res.stdout}\nstderr:\n{res.stderr}"
                )

            if ppu_fm4:
                for workers, wanted in WORKER_RUNS:
                    res = run_case(exe, "direct", "direct", tmp_dir, workers)
                    count = min(wanted, max((os.cpu_count() or 1) - 1, 0))
                    invalid = workers in ("12", "5x", "-1")
                    assert (res.returncode == 0
                            and f"[vehicle-batch] direct workers={count}\n" in res.stderr
                            and ("invalid MS_VEHICLE_WORKERS=" in res.stderr) == invalid), (
                        f"MS_VEHICLE_WORKERS={workers}: expected {count} workers\n{res.stdout}\n{res.stderr}")

        # Each concrete adapter mutant must fail in verify mode and in direct mode.
        for name, (old, new) in ADAPTER_MUTANTS.items():
            assert old in adapter_text, f"adapter mutant anchor missing: {name}"
            mut_src = tmp_dir / f"mut_{name}.cpp"
            mut_src.write_text(adapter_text.replace(old, new, 1), encoding="utf-8")
            mut_exe = tmp_dir / f"mut_{name}{exe_suffix}"
            build_fixture(compiler, mut_src, mut_exe, 1)
            for mode in ("verify", "direct"):
                res = run_case(mut_exe, mode, mode, tmp_dir)
                assert res.returncode != 0, f"adapter mutant survived in {mode} mode: {name}"

    print(
        f"PASS native vehicle batch: {len(LAUNCHER_MUTANTS)} launcher mutants, "
        f"{len(REG_CHECKS)} registration checks, PPU_FM4=1/0 fixtures "
        f"({'/'.join(arg for _, arg in FIXTURE_RUNS)}), {len(WORKER_RUNS)} worker counts, "
        f"{len(ADAPTER_MUTANTS)} adapter mutants in verify and direct"
    )


if __name__ == "__main__":
    main()
