"""Shared part of the checks of the modules that use src/motorstorm/race_clock.h.

Each check gives the name of its module, the switch, the contracts of its functions, the rates and
the mutants. The fixture scripts/fixtures/<module>.cpp is an authored piece of the game: it runs the
module at one rate and compares the result with the console. Each mutant changes one place of the
module or of the clock, and the fixture must fail with it at one of the rates.
"""

import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ROOT / "src/motorstorm"
FIXTURES = ROOT / "scripts/fixtures"
CLOCK = (  # mutants of race_clock.h that each module must find
    ("race_clock.h", "kFrame = 1.0 / 30.0", "kFrame = 1.0 / 60.0"),
    ("race_clock.h", "kFrame * (rate > 0.01 && rate < 1.0 ? rate : 1.0)", "kFrame * (rate > 9.0 ? rate : 1.0)"),
    ("race_clock.h", "kStep = 0x60", "kStep = 0x70"),
)


def compiler():
    name = os.environ.get("MV_CLANG") or os.environ.get("CXX") or shutil.which("clang-cl" if os.name == "nt" else "c++")
    if not name:
        raise SystemExit("no C++ compiler: set MV_CLANG or CXX")
    return name, Path(name).name.lower() in {"cl", "cl.exe", "clang-cl", "clang-cl.exe"}


def build(folder, module, texts, strict=True):
    name, windows = compiler()
    folder.mkdir()
    shutil.copyfile(FIXTURES / "race_clock_api.h", folder / "ppu_recomp.h")
    for file, text in texts.items():
        (folder / file).write_text(text, encoding="utf-8", newline="\n")
    fixture = folder / "fixture.cpp"
    shutil.copyfile(FIXTURES / f"{module}.cpp", fixture)
    target = folder / "fixture.exe"
    files = [str(fixture), str(folder / f"{module}.cpp")]
    if windows:
        command = [name, "/nologo", "/std:c++17", "/O1", "/EHsc", *(["/W4", "/WX"] if strict else ["/w"]), "/D_CRT_SECURE_NO_WARNINGS",
                   f"/I{folder}", *files, f"/Fo{folder}{os.sep}", f"/Fe:{target}"]
    else:
        command = [name, "-std=c++17", "-O1", *(["-Wall", "-Wextra", "-Werror"] if strict else ["-w"]), f"-I{folder}", *files, "-o", str(target)]
    built = subprocess.run(command, cwd=folder, capture_output=True, text=True)
    if built.returncode:
        raise SystemExit(f"build failed\n{built.stdout}{built.stderr}")
    return target


def passes(target, rate, switch, value, *, test_invalid=False, assertion=None):
    environment = {key: text for key, text in os.environ.items() if key != switch}
    if value is not None:
        environment[switch] = value
    command = [str(target), rate, 'on' if value == '1' else 'off']
    if test_invalid:
        command.append(f'{switch} must be 0 or 1')
    run = subprocess.run(command, env=environment, capture_output=True, text=True, timeout=120)
    if assertion:
        failures = re.findall(r'^FAIL line \d+: (.+)$', run.stderr, re.M)
        match = next((line for line in failures if line.startswith(assertion)), None)
        if run.returncode != 1 or not match:
            raise SystemExit(f'{target.parent.name} at {rate}: expected assertion {assertion}, exit {run.returncode}\n{run.stdout}{run.stderr}')
        print(f'{target.parent.name} at {rate}: rejected by {match}')
    return run.returncode == 0 and "passed" in run.stdout, run.stdout + run.stderr


def check(module, switch, contracts, mutants, headers=(), rates=('30', '60', '175', 'uneven', '20', '15'),
          *, clock=CLOCK, test_invalid=False):
    files = (f"{module}.cpp", "race_clock.h", *headers)
    texts = {file: (SOURCES / file).read_text(encoding="utf-8") for file in files}
    text = texts[f"{module}.cpp"]
    for contract in contracts:
        if f"void {contract.native}(ppu_context* " not in text or f"void {contract.original}(ppu_context*);" not in text:
            raise SystemExit(f"{module}.cpp: {contract.symbol} is not connected")
    if len(re.findall(r"^void motorstorm_\w+\(", text, re.M)) != len(contracts):
        raise SystemExit("a function of the module has no binding")
    if (SOURCES / "native_world.cmake").read_text(encoding="utf-8").count(f"/{module}.cpp") != 1:
        raise SystemExit("the module is not in the build")
    launcher = (ROOT / "scripts/run.py").read_text(encoding="utf-8")
    option = switch.removeprefix("MS_").lower()
    for part in (f"'--{option.replace('_', '-')}',choices=('0','1'),default='0'", f"env['{switch}']=args.{option}"):
        if launcher.count(part) != 1:
            raise SystemExit(f"scripts/run.py: {part!r} is missing")
    with tempfile.TemporaryDirectory(prefix=f"{module}-") as folder:
        folder = Path(folder)
        target = build(folder / "good", module, texts)
        for value in ("1", "0", None):
            for rate in rates:
                good, output = passes(target, rate, switch, value)
                if not good:
                    raise SystemExit(f"{switch}={value} at {rate}: failed\n{output}")
        good, output = passes(target, '60', switch, '2', test_invalid=test_invalid)
        if good != test_invalid:
            raise SystemExit(f'{switch}=2: expected a setting error\n{output}')
        for number, (file, old, new, *probe) in enumerate((*mutants, *clock)):
            if texts[file].count(old) != 1:
                raise SystemExit(f"mutant {number}: {old!r} occurs {texts[file].count(old)} times in {file}")
            target = build(folder / f"m{number}", module, {**texts, file: texts[file].replace(old, new)}, strict=False)
            if probe:
                rate, assertion = probe
                passes(target, rate, switch, '2' if rate == 'invalid' else '1',
                       test_invalid=rate == 'invalid', assertion=assertion)
            elif all(passes(target, rate, switch, value)[0] for value in ('1', '0') for rate in rates):
                raise SystemExit(f"mutant {number} passed: {old!r} -> {new!r}")
    print(f'PASS {module}: {len(rates)} rates with and without {switch}, {len(mutants) + len(clock)} mutants fail')
    return 0
