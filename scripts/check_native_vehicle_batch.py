"""Check the native vehicle batch shadow verification binding, fixture, and mutants.

Parts:
1. Launcher lines in scripts/run.py (each occurs once and in order) + mutants.
2. Registration lines in native_game_binding.py, native_world.cmake, project.py,
   vehicle_batch_adapter.cpp, and vehicle_update_adapter.cpp + mutants.
3. Authored C++ unit and shadow-verification fixture compiled against
   src/motorstorm/vehicle_batch_adapter.cpp in both PPU_FM4=1 and PPU_FM4=0
   builds, plus 4 concrete adapter mutants (wrong mask, wrong num_substeps,
   omitted vtable restore, truncated 0x1E20 copy).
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

# 1. Launcher lines.
ARG = "    ap.add_argument('--vehicle-batch',choices=('0','verify'),default='0',"
GUARD = (
    "    if args.vehicle_batch != '0':\n"
    "        identity=admitted['build_identity']\n"
    "        if not identity.get('vehicle_batch') or identity.get('sha256') != admitted['exe_sha256']:\n"
    "            raise SystemExit('Vehicle batch verify requires a matching --native-vehicle-batch build; no process launched')"
)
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
    "default-verify": ("'--vehicle-batch',choices=('0','verify'),default='0',",
                       "'--vehicle-batch',choices=('0','verify'),default='verify',"),
    "no-guard": (GUARD, "    pass"),
    "guard-any-exe": (GUARD, GUARD.replace(" or identity.get('sha256') != admitted['exe_sha256']", "")),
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
     'option(PORT_NATIVE_VEHICLE_BATCH "Bind the native vehicle batch shadow verification hooks" OFF)'),
    (CMAKE, "cmake binding flag", "        list(APPEND binding_options --native-vehicle-batch)"),
    (CMAKE, "cmake adapter source",
     '        set(vehicle_batch_adapter "${MOTORSTORM_NATIVE_SOURCE_DIR}/vehicle_batch_adapter.cpp")'),
    (BUILD, "project option", "b.add_argument('--native-vehicle-batch',action='store_true'"),
    (BUILD, "project define", "f'-DPORT_NATIVE_VEHICLE_BATCH={\"ON\" if vehicle_batch else \"OFF\"}',"),
    (BUILD, "project identity flag", "identity['vehicle_batch']=vehicle_batch"),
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
        cmd = [
            compiler, "-std=c++17", "-O2", "-Wall", "-Wextra", "-Werror",
            "-DMOTORSTORM_VEHICLE_BATCH_FIXTURE",
            f"-DPPU_FM4={ppu_fm4}",
            f"-I{FIXTURES}", f"-I{MOTORSTORM}", f"-I{SPU_RUNTIME}",
            str(FIXTURES / "native_vehicle_batch.cpp"),
            str(adapter_src),
            "-o", str(out_exe),
        ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise AssertionError(
            f"Compile failed ({compiler}, PPU_FM4={ppu_fm4}):\n{res.stdout}\n{res.stderr}"
        )


def run_case(exe, mode_env, arg, cwd):
    env = os.environ.copy()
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
            for mode_env, arg in ((None, "off"), ("0", "off"), ("bad", "invalid"), ("verify", "verify")):
                res = run_case(exe, mode_env, arg, tmp_dir)
                assert res.returncode == 0, (
                    f"fixture failed (PPU_FM4={ppu_fm4}, env={mode_env}, arg={arg}):\n"
                    f"stdout:\n{res.stdout}\nstderr:\n{res.stderr}"
                )

        # Verify each concrete adapter mutant is caught.
        for name, (old, new) in ADAPTER_MUTANTS.items():
            assert old in adapter_text, f"adapter mutant anchor missing: {name}"
            mut_src = tmp_dir / f"mut_{name}.cpp"
            mut_src.write_text(adapter_text.replace(old, new, 1), encoding="utf-8")
            mut_exe = tmp_dir / f"mut_{name}{exe_suffix}"
            build_fixture(compiler, mut_src, mut_exe, 1)
            res = run_case(mut_exe, "verify", "verify", tmp_dir)
            assert res.returncode != 0, f"adapter mutant survived: {name}"

    print(
        f"PASS native vehicle batch: {len(LAUNCHER_MUTANTS)} launcher mutants, "
        f"{len(REG_CHECKS)} registration checks, PPU_FM4=1/0 fixtures, "
        f"{len(ADAPTER_MUTANTS)} adapter mutants"
    )


if __name__ == "__main__":
    main()
