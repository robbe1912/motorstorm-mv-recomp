"""Game-free checks of scripts/gpu_clock.py: the restore paths of --gpu-clock (issue 333).

A fake steamosctl holds the performance level and records every command. A fake signal module, a
fake kill and a fake atexit stand in for the process functions, so the check runs on Windows too.
Rules, one test each:
- without steamosctl apply refuses and runs no command;
- apply sets the manual level and the clock and logs one line per change;
- the normal exit, an error, SystemExit, SIGTERM, SIGINT and the interpreter exit restore auto;
- the handlers get the plain signal number from the interpreter, as the interpreter passes it;
- a second signal during the restore changes nothing;
- a real SIGTERM and a real SIGINT in a child interpreter restore (POSIX only; SKIP on Windows);
- a failed apply restores; a failed restore raises, logs, and a later call tries again;
- apply and restore read the state back; without a change restore runs no command;
- open_session applies and arms atexit and the signals; a clock outside 100..2000 is refused.
Each mutant of MUTANTS changes one rule in a copy of the module and must fail at least one test.

Usage: python scripts/check_gpu_clock.py [--no-mutants]
"""

import importlib.util
import os
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SOURCE = HERE / "gpu_clock.py"


class SteamOS:
    """The performance level of a Deck and the log of the steamosctl calls."""

    def __init__(self, level="auto", mhz=None):
        self.state = {"level": level, "mhz": mhz}
        self.commands = []
        self.failing = {}  # command name -> error that the fake raises
        self.ignore = set()  # command names that change nothing

    def __call__(self, args, timeout=10.0):
        args = list(args)
        self.commands.append(args)
        if args[0] in self.failing:
            raise self.failing[args[0]]
        if args[0] == "get-gpu-performance-level":
            return f"GPU performance level: {self.state['level']}\n"
        if args[0] == "get-manual-gpu-clock":
            return f"Manual GPU Clock: {self.state['mhz'] if self.state['mhz'] is not None else 200}\n"
        if args[0] in self.ignore:
            return ""
        if args[0] == "set-gpu-performance-level":
            self.state["level"] = args[1]
            if args[1] == "auto":
                self.state["mhz"] = None
            return ""
        if args[0] == "set-manual-gpu-clock":
            self.state["mhz"] = int(args[1])
            return ""
        raise AssertionError(f"unknown steamosctl call {args}")

    def set_commands(self):
        return [c for c in self.commands if c[0].startswith("set-")]


class Signals:
    """The handlers of the two signals before and after install_signals."""

    SIGTERM = signal.SIGTERM
    SIGINT = signal.SIGINT
    SIG_DFL = signal.SIG_DFL

    def __init__(self):
        self.handlers = {signal.SIGTERM: signal.SIG_DFL, signal.SIGINT: signal.default_int_handler}
        self.installed = []

    def getsignal(self, number):
        return self.handlers[number]

    def signal(self, number, handler):
        self.installed.append(number)
        self.handlers[number] = handler


class AtExit:
    def __init__(self):
        self.registered = []

    def register(self, function, *args, **kwargs):
        self.registered.append(function)


def found(name):
    return "/usr/bin/steamosctl" if name == "steamosctl" else None


def raises(kind, function, part=None):
    """function must raise kind, with `part` in its message when part is given. Returns the error."""
    try:
        function()
    except kind as error:
        if part is not None:
            assert part in str(error), f"message {error!r} has no {part!r}"
        return error
    raise AssertionError(f"{kind.__name__} was not raised")


def test_01_refuses_without_steamosctl(mod):
    steam, lines = SteamOS(), []
    session = mod.Session(800, run=steam, which=lambda name: None, log=lines.append)
    raises(mod.GpuClockError, session.apply, "steamosctl")
    assert steam.commands == [], steam.commands
    assert session.restore("later") is False and steam.commands == [] and lines == []


def test_02_apply_sets_the_manual_clock_and_logs_each_change(mod):
    steam, lines = SteamOS(), []
    mod.Session(800, run=steam, which=found, log=lines.append).apply()
    assert steam.state == {"level": "manual", "mhz": 800}, steam.state
    assert steam.set_commands() == [["set-gpu-performance-level", "manual"], ["set-manual-gpu-clock", "800"]]
    assert lines == ["[gpu-clock] performance level manual (was auto)", "[gpu-clock] manual GPU clock 800 MHz"], lines


def test_03_normal_exit_restores(mod):
    steam, lines = SteamOS(), []
    with mod.Session(800, run=steam, which=found, log=lines.append) as session:
        assert session.mhz == 800 and steam.state["level"] == "manual"
    assert steam.state == {"level": "auto", "mhz": None}, steam.state
    assert lines[-1] == "[gpu-clock] performance level auto again (session ended)", lines
    assert steam.set_commands()[-1] == ["set-gpu-performance-level", "auto"]


def test_04_error_exit_restores_and_raises_the_error(mod):
    steam, lines = SteamOS(), []

    class Failure(Exception):
        pass

    def body():
        with mod.Session(800, run=steam, which=found, log=lines.append):
            raise Failure("game failed")

    raises(Failure, body, "game failed")
    assert steam.state == {"level": "auto", "mhz": None}, steam.state
    assert lines[-1] == "[gpu-clock] performance level auto again (session failed: Failure)", lines


def test_05_system_exit_restores(mod):
    steam, lines = SteamOS(), []

    def body():
        with mod.Session(800, run=steam, which=found, log=lines.append):
            sys.exit(3)

    raises(SystemExit, body, "3")
    assert steam.state == {"level": "auto", "mhz": None}, steam.state
    assert lines[-1] == "[gpu-clock] performance level auto again (session failed: SystemExit)", lines


def test_06_sigterm_restores_then_ends_the_process(mod):
    steam, lines, sig, kills = SteamOS(), [], Signals(), []
    session = mod.Session(800, run=steam, which=found, log=lines.append, sigmod=sig,
                          kill=lambda pid, number: kills.append((pid, number)))
    session.apply()
    session.install_signals()
    assert sorted(sig.installed) == [signal.SIGINT, signal.SIGTERM], sig.installed
    # The interpreter passes the plain number of the signal, not a signal.Signals member.
    sig.handlers[signal.SIGTERM](int(signal.SIGTERM), None)
    assert steam.state == {"level": "auto", "mhz": None}, steam.state
    assert lines[-1] == "[gpu-clock] performance level auto again (signal SIGTERM)", lines
    assert sig.handlers[signal.SIGTERM] == signal.SIG_DFL
    assert kills == [(os.getpid(), signal.SIGTERM)], kills


def test_07_sigint_restores_then_raises_keyboard_interrupt(mod):
    steam, lines, sig = SteamOS(), [], Signals()
    session = mod.Session(800, run=steam, which=found, log=lines.append, sigmod=sig,
                          kill=lambda pid, number: None)
    session.apply()
    session.install_signals()
    raises(KeyboardInterrupt, lambda: sig.handlers[signal.SIGINT](int(signal.SIGINT), None))
    assert steam.state == {"level": "auto", "mhz": None}, steam.state
    assert lines[-1] == "[gpu-clock] performance level auto again (signal SIGINT)", lines
    assert sig.handlers[signal.SIGINT] is signal.default_int_handler


def test_08_signal_calls_the_handler_of_the_caller(mod):
    calls = []

    def earlier(number, frame):
        calls.append(number)

    steam, lines, sig = SteamOS(), [], Signals()
    sig.handlers[signal.SIGTERM] = earlier
    session = mod.Session(800, run=steam, which=found, log=lines.append, sigmod=sig,
                          kill=lambda pid, number: None)
    session.apply()
    session.install_signals()
    sig.handlers[signal.SIGTERM](int(signal.SIGTERM), None)
    assert calls == [signal.SIGTERM], calls
    assert steam.state == {"level": "auto", "mhz": None}, steam.state


def test_09_interpreter_exit_restores_and_survives_a_failed_restore(mod):
    steam, lines, ax = SteamOS(), [], AtExit()
    session = mod.Session(800, run=steam, which=found, log=lines.append, atexit_mod=ax)
    session.register_atexit()
    session.apply()
    assert ax.registered == [session.atexit_restore], ax.registered
    steam.failing["set-gpu-performance-level"] = mod.GpuClockError("steamosctl gone")
    session.atexit_restore()
    assert lines[-1] == "[gpu-clock] restore failed (interpreter exit): steamosctl gone", lines
    assert steam.state == {"level": "manual", "mhz": 800}, steam.state
    del steam.failing["set-gpu-performance-level"]
    session.atexit_restore()
    assert steam.state == {"level": "auto", "mhz": None}, steam.state


def test_10_failed_apply_restores(mod):
    steam, lines = SteamOS(), []
    steam.failing["set-manual-gpu-clock"] = mod.GpuClockError("bad clock")
    session = mod.Session(800, run=steam, which=found, log=lines.append)
    raises(mod.GpuClockError, session.apply, "bad clock")
    assert steam.state == {"level": "auto", "mhz": None}, steam.state
    assert steam.set_commands() == [["set-gpu-performance-level", "manual"], ["set-manual-gpu-clock", "800"],
                                    ["set-gpu-performance-level", "auto"]], steam.commands
    assert lines[-1] == "[gpu-clock] performance level auto again (apply failed)", lines
    assert session.restore("later") is False and len(steam.set_commands()) == 3, steam.commands


def test_11_without_a_change_restore_runs_no_command(mod):
    steam, lines = SteamOS("manual", 800), []
    session = mod.Session(800, run=steam, which=found, log=lines.append)
    session.apply()
    assert steam.set_commands() == [], steam.commands
    assert lines == ["[gpu-clock] performance level is already manual 800 MHz"], lines
    assert session.restore("later") is False and steam.set_commands() == [] and len(lines) == 1


def test_12_apply_reads_the_state_back(mod):
    steam, lines = SteamOS(), []
    steam.ignore.add("set-manual-gpu-clock")
    session = mod.Session(800, run=steam, which=found, log=lines.append)
    raises(mod.GpuClockError, session.apply, "did not set manual 800 MHz")
    assert steam.state == {"level": "auto", "mhz": None}, steam.state


def test_13_failed_restore_raises_logs_and_a_later_call_tries_again(mod):
    steam, lines = SteamOS(), []
    session = mod.Session(800, run=steam, which=found, log=lines.append)
    session.apply()
    steam.failing["set-gpu-performance-level"] = mod.GpuClockError("busy")
    raises(mod.GpuClockError, lambda: session.restore("first"), "busy")
    assert lines[-1] == "[gpu-clock] restore failed (first): busy", lines
    assert steam.state == {"level": "manual", "mhz": 800}, steam.state
    del steam.failing["set-gpu-performance-level"]
    assert session.restore("second") is True
    assert steam.state == {"level": "auto", "mhz": None}, steam.state
    assert lines[-1] == "[gpu-clock] performance level auto again (second)", lines
    assert session.restore("third") is False and len(steam.set_commands()) == 4, steam.commands


def test_14_restore_reads_the_state_back(mod):
    steam, lines = SteamOS(), []
    session = mod.Session(800, run=steam, which=found, log=lines.append)
    session.apply()
    steam.ignore.add("set-gpu-performance-level")
    raises(mod.GpuClockError, lambda: session.restore("first"), "did not restore the automatic level")
    assert steam.state == {"level": "manual", "mhz": 800}, steam.state
    steam.ignore.clear()
    assert session.restore("second") is True and steam.state == {"level": "auto", "mhz": None}


def test_15_open_session_applies_and_arms_every_restore_path(mod):
    steam, lines, sig, ax = SteamOS(), [], Signals(), AtExit()
    session = mod.open_session(800, run=steam, which=found, log=lines.append, sigmod=sig,
                               kill=lambda pid, number: None, atexit_mod=ax)
    assert steam.state == {"level": "manual", "mhz": 800}, steam.state
    assert ax.registered == [session.atexit_restore], ax.registered
    assert sorted(sig.installed) == [signal.SIGINT, signal.SIGTERM], sig.installed
    assert session.restore("launcher exit") is True and steam.state == {"level": "auto", "mhz": None}


def test_16_clock_out_of_range_is_refused_before_any_command(mod):
    steam = SteamOS()
    for value in (99, 2001, "800", 800.0, True, None):
        raises(mod.GpuClockError, lambda value=value: mod.Session(value, run=steam, which=found), "--gpu-clock needs")
    assert steam.commands == [], steam.commands
    assert mod.Session(100, run=steam, which=found).mhz == 100
    assert mod.Session(2000, run=steam, which=found).mhz == 2000


def test_17_manual_level_of_someone_else_is_replaced_and_restored(mod):
    steam, lines = SteamOS("manual", 200), []
    session = mod.Session(800, run=steam, which=found, log=lines.append)
    session.apply()
    assert lines[0] == "[gpu-clock] performance level manual (was manual 200 MHz)", lines
    assert steam.state == {"level": "manual", "mhz": 800}, steam.state
    session.restore("end")
    assert steam.state == {"level": "auto", "mhz": None}, steam.state


def test_18_signal_without_a_change_leaves_the_level(mod):
    steam, lines, sig = SteamOS("manual", 800), [], Signals()
    session = mod.Session(800, run=steam, which=found, log=lines.append, sigmod=sig,
                          kill=lambda pid, number: None)
    session.apply()
    session.install_signals()
    sig.handlers[signal.SIGTERM](int(signal.SIGTERM), None)
    assert steam.state == {"level": "manual", "mhz": 800} and steam.set_commands() == [], steam.commands
    assert len(lines) == 1, lines


def test_19_second_signal_during_the_restore_changes_nothing(mod):
    """The Deck: pkill and the stop of the unit send SIGTERM twice within the restore."""
    steam, lines, sig, kills = SteamOS(), [], Signals(), []
    session = mod.Session(800, run=steam, which=found, log=lines.append, sigmod=sig,
                          kill=lambda pid, number: kills.append((pid, number)))
    session.apply()
    session.install_signals()
    run = steam

    def second_signal(args, timeout=10.0):
        if list(args) == ["set-gpu-performance-level", "auto"] and not kills:
            sig.handlers[signal.SIGTERM](int(signal.SIGTERM), None)
        return run(args, timeout)

    session._run = second_signal
    sig.handlers[signal.SIGTERM](int(signal.SIGTERM), None)
    restored = [line for line in lines if "auto again" in line]
    assert restored == ["[gpu-clock] performance level auto again (signal SIGTERM)"], lines
    assert kills == [(os.getpid(), signal.SIGTERM)], kills
    assert steam.state == {"level": "auto", "mhz": None}, steam.state
    assert steam.set_commands() == [["set-gpu-performance-level", "manual"], ["set-manual-gpu-clock", "800"],
                                    ["set-gpu-performance-level", "auto"]], steam.commands


# A child interpreter with the real signal path of the module. It sends itself the signal.
CHILD = """import os, signal, sys, time
sys.path.insert(0, sys.argv[1])
import gpu_clock
gpu_clock.open_session(800)
print("READY", flush=True)
try:
    os.kill(os.getpid(), getattr(signal, sys.argv[2]))
    while True:
        time.sleep(0.5)
except KeyboardInterrupt:
    print("KEYBOARDINTERRUPT", flush=True)
    sys.exit(130)
"""
# steamosctl of the child: the level and the clock are two files, every command is one log line.
FAKE_STEAMOSCTL = """#!/bin/sh
echo "$*" >> "$FAKE_LOG"
case "$1" in
    get-gpu-performance-level) echo "GPU performance level: $(cat "$FAKE_STATE")" ;;
    get-manual-gpu-clock) echo "Manual GPU Clock: $(cat "$FAKE_MHZ")" ;;
    set-gpu-performance-level) echo "$2" > "$FAKE_STATE"; if [ "$2" = auto ]; then echo 200 > "$FAKE_MHZ"; fi ;;
    set-manual-gpu-clock) echo "$2" > "$FAKE_MHZ" ;;
esac
"""


def test_20_real_signals_in_a_child_interpreter_restore(mod):
    if os.name != "posix":
        return
    with tempfile.TemporaryDirectory() as folder:
        folder = Path(folder)
        (folder / "steamosctl").write_text(FAKE_STEAMOSCTL, encoding="utf-8")
        (folder / "steamosctl").chmod(0o755)
        (folder / "child.py").write_text(CHILD, encoding="utf-8")
        files = {"FAKE_LOG": folder / "commands", "FAKE_STATE": folder / "level", "FAKE_MHZ": folder / "mhz"}
        env = dict(os.environ, PATH=f"{folder}{os.pathsep}{os.environ['PATH']}", PYTHONUNBUFFERED="1",
                   **{key: str(path) for key, path in files.items()})
        for name, code in (("SIGTERM", -signal.SIGTERM), ("SIGINT", 130)):
            # The Deck before the session: automatic level, no command.
            files["FAKE_STATE"].write_text("auto\n", encoding="utf-8")
            files["FAKE_MHZ"].write_text("200\n", encoding="utf-8")
            files["FAKE_LOG"].write_text("", encoding="utf-8")
            done = subprocess.run([sys.executable, str(folder / "child.py"), str(SOURCE.parent), name],
                                  env=env, capture_output=True, text=True, timeout=120)
            out, err = done.stdout, done.stderr[-600:]
            assert done.returncode == code, (name, done.returncode, out, err)
            assert "[gpu-clock] performance level auto again (signal " + name + ")" in out, (name, out, err)
            assert files["FAKE_STATE"].read_text().strip() == "auto", (name, out, err)
            sets = [line for line in files["FAKE_LOG"].read_text().splitlines() if line.startswith("set-")]
            # One apply and one restore: the signal path restores exactly once.
            assert sets == ["set-gpu-performance-level manual", "set-manual-gpu-clock 800",
                            "set-gpu-performance-level auto"], (name, sets, out, err)
            assert "READY" in out and "ALIVE" not in out, (name, out, err)
            assert ("KEYBOARDINTERRUPT" in out) == (name == "SIGINT"), (name, out, err)


TESTS = sorted((name, fn) for name, fn in globals().items() if name.startswith("test_"))

# name, old text, new text, count of the old text, rule that the mutant breaks.
MUTANTS = [
    ("error_path_restore", 'self.restore("apply failed")', "pass", 1,
     "a failed apply leaves the manual level"),
    ("signal_restore", 'self.restore(f"signal {name}")', "pass", 1,
     "a signal does not restore"),
    ("signal_number", "                self._on_signal(name, previous)\n",
     "                self._on_signal(received, previous)\n", 1,
     "the handler takes the name from the plain number that the interpreter passes"),
    ("second_signal", "        if self._restoring:\n            return\n        self._restoring = True\n",
     "        self._restoring = True\n", 1,
     "a second signal during the restore restores again"),
    ("restore_level", '["set-gpu-performance-level", LEVEL_AUTO]', '["set-gpu-performance-level", LEVEL_MANUAL]', 1,
     "restore sets the manual level"),
    ("refusal", 'if self._which("steamosctl") is None:', "if False:", 1,
     "apply runs without steamosctl"),
    ("touched", "self._touched = True", "self._touched = False", 1,
     "a changed level is not remembered, so no exit path restores"),
    ("previous_handler", "previous(number, None)", "pass", 1,
     "SIGINT does not raise and the handler of the caller does not run"),
    ("apply_readback", 'if now != {"level": LEVEL_MANUAL, "mhz": self.mhz}:', "if False:", 1,
     "apply accepts a state that it did not set"),
    ("restore_log", 'self._log(f"{PREFIX} performance level auto again ({reason})")', "pass", 1,
     "restore logs no line"),
    ("context_swallows", 'f"session failed: {exc_type.__name__}")\n        return False',
     'f"session failed: {exc_type.__name__}")\n        return True', 1,
     "the context manager hides the error of the game"),
    ("sigterm_end", "self._kill(os.getpid(), number)", "pass", 1,
     "SIGTERM does not end the process"),
    ("restore_readback", 'if now["level"] != LEVEL_AUTO:', "if False:", 1,
     "restore accepts a level that is not auto"),
    ("atexit", "session.register_atexit()", "pass", 1,
     "open_session arms no interpreter exit"),
    ("signals", "session.install_signals()", "pass", 1,
     "open_session arms no signal"),
    ("sigterm_armed", 'SIGNALS = ("SIGTERM", "SIGINT")', 'SIGNALS = ("SIGINT",)', 1,
     "SIGTERM is not armed"),
    ("restore_retry", '        if not self._touched:\n            return False\n        try:\n',
     '        if not self._touched:\n            return False\n        self._touched = False\n        try:\n', 1,
     "a failed restore is not tried again"),
    ("error_exit_restore", 'self.restore("session ended" if exc_type is None else f"session failed: {exc_type.__name__}")',
     'self.restore("session ended") if exc_type is None else None', 1,
     "an error of the game leaves the manual level"),
    ("no_change", 'if before == {"level": LEVEL_MANUAL, "mhz": self.mhz}:', "if False:", 1,
     "apply sets a level that is set already and logs a change"),
    ("normal_exit_restore", 'self.restore("session ended" if exc_type is None else f"session failed: {exc_type.__name__}")',
     'f"session failed: {exc_type.__name__}" if exc_type is not None else None', 1,
     "the normal exit of the game leaves the manual level"),
    ("atexit_restore", 'self.restore("interpreter exit")', "pass", 1,
     "the interpreter exit does not restore"),
    ("sigint_armed", 'SIGNALS = ("SIGTERM", "SIGINT")', 'SIGNALS = ("SIGTERM",)', 1,
     "SIGINT is not armed"),
    ("signal_disposition", "self._sigmod.signal(number, self._sigmod.SIG_DFL if previous is None else previous)", "pass", 1,
     "the disposition before the session is not put back after a signal"),
]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run_tests(module, label, quiet=False):
    """The tests on one module. Returns the names of the failed tests."""
    failed = []
    for name, test in TESTS:
        try:
            test(module)
            if not quiet:
                print(f"{label} {name}: PASS")
        except AssertionError as error:
            failed.append(name)
            print(f"{label} {name}: FAIL {error!r}")
        except Exception as error:  # a mutant can break a call
            failed.append(name)
            print(f"{label} {name}: FAIL {type(error).__name__}: {error}")
    return failed


def mutants():
    text = SOURCE.read_text(encoding="utf-8")
    rejected = 0
    with tempfile.TemporaryDirectory() as folder:
        for name, old, new, count, description in MUTANTS:
            if text.count(old) != count:
                raise RuntimeError(f"mutant {name}: {text.count(old)} sites of its pattern, expected {count}")
            path = Path(folder) / f"gpu_clock_{name}.py"
            path.write_text(text.replace(old, new), encoding="utf-8")
            failed = run_tests(load(f"gpu_clock_{name}", path), f"  mutant {name}", quiet=True)
            if not failed:
                raise RuntimeError(f"mutant {name} is NOT rejected: {description}")
            rejected += 1
            print(f"mutant {name:17s} ({description}): rejected by {', '.join(failed)}", flush=True)
    print(f"mutants: {rejected} of {len(MUTANTS)} mutants rejected", flush=True)


def main():
    failed = run_tests(load("gpu_clock", SOURCE), "test")
    if failed:
        print(f"CHECK FAILED: {len(failed)} of {len(TESTS)} tests failed: {', '.join(failed)}")
        return 1
    print(f"tests: {len(TESTS)} of {len(TESTS)} passed", flush=True)
    if os.name != "posix":
        print("test_20: SKIP on Windows (POSIX signals only; the Linux check runs it)", flush=True)
    if "--no-mutants" not in sys.argv:
        mutants()
    print("PASS gpu clock: every exit path restores the automatic performance level")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except RuntimeError as error:
        print(f"CHECK FAILED: {error}")
        sys.exit(1)
