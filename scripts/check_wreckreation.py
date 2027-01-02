"""Check WRECKREATION, a race of the player's own choice (MS_WRECKREATION, src/wreckreation.cpp)

The options go through all their values: the times of day and the classes that each track knows, the
limits of the rivals, the class that cannot be banned, and the wishes that a track cannot fulfil but
the next one can. The rivals are drawn thousands of times. The file of the choices is written, read
again, and read with wrong lines. Each mutant changes one line, and the check must fail with it.
No game runs and no game file is read.

Run: python scripts/check_wreckreation.py
"""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CORE = ROOT / "src/wreckreation.cpp"
HEADER = ROOT / "src/wreckreation.h"
CHOICES = ROOT / "src/choice_file.h"
FIXTURE = ROOT / "scripts/fixtures/wreckreation.cpp"
LONG = " " * 159 + "laps=1"   # longer than the buffer that once read the lines in pieces
OLD_FILE = ("track=sidewindergulch\r\ntime=afternoon\nlaps=5\nlaps=6\nclasses=atv,mudplugger,bigrig\nclasses=\nclasses=bike,tank\n"
            "rivals_min=12\nrivals_max=9\nrivals_max=15\ncatch_up=0\ncatch_up=2\nvehicle=bigrig02_LV04\nvehicle=player\nweather=rain\nnothing\n"
            "vehicle=bike0bad\nvehicle=bigrig02\n" + LONG + "\n")
WRONG = ("laps=6", "classes=", "classes=bike,tank", "rivals_max=15", "catch_up=2", "vehicle=player", "weather=rain", "vehicle=bike0bad", "vehicle=bigrig02", LONG)
STATES = {"off": None, "first": None, "classes": None, "rivals": None, "seed": "seed=77\nrivals_min=11\n", "file": OLD_FILE, "read-only": None, "blocked": "laps=2\n"}
MUTANTS = (  # original, replacement, state that must fail
    ("if (times[i].text == wish.time) return i;", "if (times[i].text == wish.time) return 0;", "first"),
    ("wish.classes & kTracks[wish.track].classes;", "wish.classes;", "first"),
    ("return both ? both : kTracks[wish.track].classes;", "return both;", "classes"),
    ("if (!around && (to < 0 || to >= count)) return false;", "if (!around && to >= count) return false;", "first"),
    ("if (!around && (to < 0 || to >= count)) return false;", "if (!around && to < 0) return false;", "first"),
    ("wish.most = std::max(wish.most, wish.least);", "", "first"),
    ("wish.least = std::min(wish.least, wish.most);", "", "first"),
    ("        wish.time = kTracks[wish.track].times[index].text;\n", "", "first"),
    ("wish.catch_up = !wish.catch_up;", "wish.catch_up = step > 0;", "first"),
    ("    write_file();\n    return true;\n}\n\nbool known", "    return true;\n}\n\nbool known", "first"),
    ("(wish.classes & ~kTracks[wish.track].classes) | (now ^ bit)", "now ^ bit", "classes"),
    ("(now ^ bit)", "(wish.classes ^ bit)", "classes"),
    ("    if (now == bit) return false;\n", "", "classes"),
    ("    if (!known(number)) return false;\n", "", "classes"),
    ("    if (vehicle == wish.vehicle || class_of(vehicle) < 0) return;\n", "", "classes"),
    ("return number >= 0 && classes() >> number & 1;", "return number >= 0;", "classes"),
    (" && numbered(vehicle.c_str() + length)", "", "classes"),
    ("    return !*text;\n", "    return true;\n", "classes"),
    ("*form == '0' ? *text < '0' || *text > '9' : *text != *form", "*form == '0' && (*text < '0' || *text > '9')", "classes"),
    ("bodies{body(wish.vehicle)};", "bodies;", "rivals"),
    ("if (good && choice_file::replace(fresh.c_str(), file.c_str())) return;", "if (good) return;", "first"),
    ("if (good && choice_file::replace(fresh.c_str(), file.c_str())) return;", "if (choice_file::replace(fresh.c_str(), file.c_str()) || good) return;", "blocked"),
    ("!(classes() >> number & 1) || vehicle == wish.vehicle) continue;", "!(classes() >> number & 1)) continue;", "rivals"),
    ("if (number < 0 || !(classes() >> number & 1) ||", "if (number < 0 ||", "rivals"),
    ("if (std::find(all.begin(), all.end(), vehicle) == all.end()) all.push_back(vehicle);", "all.push_back(vehicle);", "rivals"),
    ("for (std::size_t i = all.size(); i > 1; --i) std::swap(all[i - 1], all[below(i)]);", "", "rivals"),
    ("below(wish.most - wish.least + 1)", "below(wish.most - wish.least ? wish.most - wish.least : 1)", "rivals"),
    ("if (!there && static_cast<int>(bodies.size()) == kMostBodies) continue;", "", "rivals"),
    ("if (!there && static_cast<int>(bodies.size()) == kMostBodies) continue;", "if (!there && static_cast<int>(bodies.size()) == kMostBodies) break;", "rivals"),
    ("        if (rivals.size() == count) break;\n", "", "rivals"),
    ("random_state = wish.seed ? wish.seed :", "random_state =", "seed"),
    ('    if (wish.seed) text += "seed=" + std::to_string(wish.seed) + "\\n";\n', "", "seed"),
    ("    if (!line.empty() && line.back() == '\\r') line.pop_back();\n", "", "file"),
    ("while ((c = std::fgetc(in)) != EOF && c != '\\n') line", "while (line.size() < 159 && (c = std::fgetc(in)) != EOF && c != '\\n') line", "file"),
    ("    if (wish.least > wish.most) wish.least = wish.most;\n", "", "file"),
    ("if (end == text || *end || value < first || value > last) return false;", "if (end == text || *end || value < first) return false;", "file"),
    ("        if (found < 0) return false;\n", "        if (found < 0) break;\n", "file"),
    ("    return mask != 0;\n", "    return true;\n", "file"),
    ("if (*value && class_of(value) < 0) return false;", "", "file"),
    ("    if (!enabled()) return;\n", "", "off"),
)


def compiler():
    name = os.environ.get("MV_CLANG") or os.environ.get("CXX") or shutil.which("clang-cl" if os.name == "nt" else "c++")
    if not name:
        raise SystemExit("no C++ compiler: set MV_CLANG or CXX")
    return name, Path(name).name.lower() in {"cl", "cl.exe", "clang-cl", "clang-cl.exe"}


def run(command, folder):
    done = subprocess.run(command, cwd=folder, capture_output=True, text=True)
    if done.returncode:
        raise SystemExit(f"build failed\n{done.stdout}{done.stderr}")


def build(folder, core, choices, strict=True):
    name, windows = compiler()
    folder.mkdir()
    (folder / CORE.name).write_text(core, encoding="utf-8", newline="\n")
    (folder / CHOICES.name).write_text(choices, encoding="utf-8", newline="\n")
    shutil.copyfile(HEADER, folder / HEADER.name)
    files = [str(FIXTURE), str(folder / CORE.name)]
    target = folder / "wreckreation.exe"
    if windows:
        command = [name, "/nologo", "/std:c++17", "/O1", "/EHsc", "/D_CRT_SECURE_NO_WARNINGS", f"/I{folder}"]
        for number, file in enumerate(files):   # one object each: both files have the same name
            files[number] = str(folder / f"{number}.obj")
            run([*command, "/c", file, f"/Fo{files[number]}"], folder)
        run([name, "/nologo", *files, f"/Fe:{target}"], folder)
    else:
        command = [name, "-std=c++17", "-O1", *(["-Wall", "-Wextra", "-Werror"] if strict else ["-w"]), f"-I{folder}"]
        for number, file in enumerate(files):
            files[number] = str(folder / f"{number}.o")
            run([*command, "-c", file, "-o", files[number]], folder)
        run([name, *files, "-o", str(target)], folder)
    return target


def passes(target, state):
    folder = target.parent / f"run-{state}"
    folder.mkdir()
    file = folder / ("missing/wreckreation.txt" if state == "read-only" else "wreckreation.txt")
    if STATES[state] is not None:
        file.write_bytes(STATES[state].encode())
    environment = {key: text for key, text in os.environ.items() if key != "MS_WRECKREATION"}
    if state != "off":
        environment["MS_WRECKREATION"] = str(file)
    try:
        done = subprocess.run([str(target), state, str(file)], env=environment, capture_output=True, text=True, timeout=60)
    except subprocess.TimeoutExpired:
        return False, "no end"
    good = done.returncode == 0 and "wreckreation: passed" in done.stdout
    if state in ("read-only", "blocked"):
        good = good and "cannot write" in done.stderr
    elif state == "file":
        good = good and all(f": {line} is not a choice" in done.stderr for line in WRONG) and done.stderr.count("is not a choice") == len(WRONG)
    elif state == "off":
        good = good and not done.stderr
    else:
        good = good and "is not a choice" not in done.stderr
    return good, done.stdout + done.stderr


def main():
    core, choices = (path.read_text(encoding="utf-8") for path in (CORE, CHOICES))
    with tempfile.TemporaryDirectory(prefix="wreckreation-") as folder:
        folder = Path(folder)
        target = build(folder / "good", core, choices)
        for state in STATES:
            good, output = passes(target, state)
            if not good:
                raise SystemExit(f"{state}: failed\n{output}")
            print(f"{state}: passed")
        for number, (old, new, state) in enumerate(MUTANTS):
            found = core.count(old) + choices.count(old)
            if found != 1:
                raise SystemExit(f"mutant {number}: {old!r} occurs {found} times")
            # A line less can leave a function without a use: no warnings here.
            target = build(folder / f"m{number}", core.replace(old, new), choices.replace(old, new), strict=False)
            if passes(target, state)[0]:
                raise SystemExit(f"mutant {number} passed: {old!r}")
        print(f"{len(MUTANTS)} mutants fail")
    return 0


if __name__ == "__main__":
    sys.exit(main())
