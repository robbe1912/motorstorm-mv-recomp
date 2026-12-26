"""GPU performance level of one game session on SteamOS (issue 333).

`scripts/run.py --gpu-clock MHz` and the Deck session use `Session`. The option is opt-in: without it
nothing of this module runs. SteamOS only: without the `steamosctl` program `apply()` refuses and
changes nothing.

Rules of `Session`:
- `apply()` sets the performance level to manual and the manual GPU clock to the given MHz. It logs
  one line per change and reads the state back. When a command fails, it puts the level back to
  auto and raises.
- `restore()` puts the level back to auto when this session changed it, and logs one line. It runs
  no command when nothing was changed or was put back already. A failed restore raises; a later
  call tries again.
- Every exit path restores: the normal exit and an error through the context manager or the `finally`
  of the caller, the interpreter exit through `atexit_restore`, SIGTERM and SIGINT through the
  handlers of `install_signals`. A signal handler restores first and then does what the process did
  before: SIGTERM ends the process, SIGINT raises `KeyboardInterrupt`, a handler of the caller runs.
  A signal that arrives during that restore changes nothing: the handler in course ends the process.
"""

import atexit
import os
import re
import shutil
import signal
import subprocess

PREFIX = "[gpu-clock]"
LEVEL_AUTO = "auto"
LEVEL_MANUAL = "manual"
MHZ_MIN, MHZ_MAX = 100, 2000


class GpuClockError(RuntimeError):
    """The GPU clock was not set or not restored. The message names the cause."""


def steamosctl(args, timeout=10.0):
    """One call of steamosctl. Returns stdout and stderr as one line."""
    try:
        done = subprocess.run(["steamosctl", *args], capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as error:
        raise GpuClockError(f"steamosctl {' '.join(args)}: {error}") from error
    out = " ".join((done.stdout + done.stderr).split())
    if done.returncode != 0:
        raise GpuClockError(f"steamosctl {' '.join(args)} exited with {done.returncode}: {out}")
    return out


class Session:
    """One game session with a fixed manual GPU clock."""

    SIGNALS = ("SIGTERM", "SIGINT")

    def __init__(self, mhz, *, run=steamosctl, which=shutil.which, log=None, sigmod=signal, kill=os.kill,
                 atexit_mod=atexit):
        if not isinstance(mhz, int) or isinstance(mhz, bool) or not MHZ_MIN <= mhz <= MHZ_MAX:
            raise GpuClockError(f"--gpu-clock needs a whole number of MHz from {MHZ_MIN} to {MHZ_MAX}, got {mhz!r}")
        self.mhz = mhz
        self._run, self._which, self._sigmod, self._kill, self._atexit = run, which, sigmod, kill, atexit_mod
        self._log = log if log is not None else (lambda line: print(line, flush=True))
        # A command of this session changed the level, and no restore succeeded since then.
        self._touched = False
        # A signal handler restores now.
        self._restoring = False
        self.previous = {}  # signal name -> handler before install_signals()

    def level(self):
        """The performance level now: {'level': name, 'mhz': manual clock or None}."""
        text = self._run(["get-gpu-performance-level"])
        found = re.search(r"performance level:\s*(\S+)", text)
        name = found.group(1) if found else text.strip()
        mhz = None
        if name == LEVEL_MANUAL:
            found = re.search(r"Manual GPU Clock:\s*(\d+)", self._run(["get-manual-gpu-clock"]))
            mhz = int(found.group(1)) if found else None
        return {"level": name, "mhz": mhz}

    @staticmethod
    def format(state):
        return state["level"] if state["mhz"] is None else f"{state['level']} {state['mhz']} MHz"

    def apply(self):
        """Manual level with the clock of the session. Refuses without steamosctl."""
        if self._which("steamosctl") is None:
            raise GpuClockError("--gpu-clock needs the steamosctl program (SteamOS only); the GPU clock was not changed")
        before = self.level()
        if before == {"level": LEVEL_MANUAL, "mhz": self.mhz}:
            self._log(f"{PREFIX} performance level is already manual {self.mhz} MHz")
            return
        self._touched = True
        try:
            self._run(["set-gpu-performance-level", LEVEL_MANUAL])
            self._log(f"{PREFIX} performance level manual (was {self.format(before)})")
            self._run(["set-manual-gpu-clock", str(self.mhz)])
            self._log(f"{PREFIX} manual GPU clock {self.mhz} MHz")
            now = self.level()
            if now != {"level": LEVEL_MANUAL, "mhz": self.mhz}:
                raise GpuClockError(f"steamosctl did not set manual {self.mhz} MHz; the level is {self.format(now)}")
        except BaseException:
            try:
                self.restore("apply failed")
            except Exception:
                pass  # restore logged its failure; the error of apply is the one to report
            raise

    def restore(self, reason):
        """Back to the automatic level when this session changed it. True when a command ran."""
        if not self._touched:
            return False
        try:
            self._run(["set-gpu-performance-level", LEVEL_AUTO])
            now = self.level()
            if now["level"] != LEVEL_AUTO:
                raise GpuClockError(f"steamosctl did not restore the automatic level; the level is {self.format(now)}")
        except Exception as error:
            self._log(f"{PREFIX} restore failed ({reason}): {error}")
            raise
        self._touched = False
        self._log(f"{PREFIX} performance level auto again ({reason})")
        return True

    def atexit_restore(self):
        """Registered with atexit: restores and does not stop the interpreter exit."""
        try:
            self.restore("interpreter exit")
        except Exception:
            pass  # restore logged its failure

    def register_atexit(self):
        self._atexit.register(self.atexit_restore)

    def install_signals(self):
        """SIGTERM and SIGINT restore first, then do what the process did before."""
        for name in self.SIGNALS:
            number = getattr(self._sigmod, name)
            previous = self._sigmod.getsignal(number)
            self.previous[name] = previous

            # The interpreter hands a handler the plain number of the signal. The name comes from
            # the signal this handler was installed for.
            def handler(received, frame, name=name, previous=previous):
                self._on_signal(name, previous)

            self._sigmod.signal(number, handler)

    def _on_signal(self, name, previous):
        number = getattr(self._sigmod, name)
        if self._restoring:
            return
        self._restoring = True
        try:
            self.restore(f"signal {name}")
        finally:
            self._sigmod.signal(number, self._sigmod.SIG_DFL if previous is None else previous)
            if previous == self._sigmod.SIG_DFL or previous is None:
                self._kill(os.getpid(), number)
            elif callable(previous):
                previous(number, None)

    def __enter__(self):
        self.apply()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.restore("session ended" if exc_type is None else f"session failed: {exc_type.__name__}")
        return False


def open_session(mhz, **parts):
    """A session that is applied now. Restore paths: atexit and the signals here; the caller restores
    in its own `finally` with `restore`."""
    session = Session(mhz, **parts)
    session.apply()
    session.install_signals()
    session.register_atexit()
    return session
