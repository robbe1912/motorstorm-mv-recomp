#!/usr/bin/env python3
"""Game-free checks for the SPURS wait kick (SPURS_WAIT_KICK=1).

1. Audits the vendor copy, scripts/run.py and the job wait adapter: each live
   SPURS instance gets one mark under the instance lock and one wake outside
   it, the coordinator prints its kick line once per second at most, the
   launcher sets the switch only with --spurs-wait-kick 1 and records it, and
   the adapter reads the switch one time per process and kicks at the start of
   a marker wait and before each timed step of the wait. Mutants must fail.
2. Compiles libs/spurs/cellSpurs.c with a syntax-only clang-cl pass.
The fork repository tests spurs_kick_all() with host threads
(tools/test_spurs_kick.py). No game input; no performance claim."""
import argparse
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import project  # noqa: E402

SWITCH = "SPURS_WAIT_KICK"
ARGUMENT = "ap.add_argument('--spurs-wait-kick',"
POP = "env.pop('SPURS_WAIT_KICK',None)"
SET = "if args.spurs_wait_kick=='1':env['SPURS_WAIT_KICK']='1'"
RECORD = "if 'SPURS_WAIT_KICK' in env:record['environment']['SPURS_WAIT_KICK']=env['SPURS_WAIT_KICK']"

# Each text must occur in libs/spurs/cellSpurs.c exactly count times.
WIRING = [
    ('void spurs_kick_all(void)\n{\n    if (!spurs_kernel_notify()) return;\n', 1),
    # Each slot of the instance table, one at a time.
    ('    for (int i = 0; i < MAX_SPURS_INST; i++) {\n'
     '        struct SpursInst* si = &s_inst[i];\n'
     '        u32 ea = __atomic_load_n(&si->ea, __ATOMIC_ACQUIRE);\n'
     '        if (!ea) continue;\n'
     '        AcquireSRWLockExclusive(&si->lock);\n', 1),
    # A live instance of the same guest address only.
    ('        int kick = si->ea == ea && si->kernel_live && !si->stopping && !si->starting;\n', 1),
    # The mark runs under the instance lock.
    ('        kick = kick ? spurs_kick_mark(si) : 0;\n'
     '        ReleaseSRWLockExclusive(&si->lock);\n', 1),
    ('if (kicks == shown || (shown && now_ms - last_line < SPURS_WAIT_KICK_LINE_MS)) return;\n', 1),
    # The wake runs after the release of the instance lock.
    ('        ReleaseSRWLockExclusive(&si->lock);\n'
     '        if (!kick) continue;\n'
     '        __atomic_fetch_add(&s_spurs_wait_kicks, 1, __ATOMIC_RELAXED);\n'
     '        spurs_kick_wake(si);\n', 1),
    ('    fprintf(stderr, "[SPURS_WAIT_KICK] kicks=%llu\\n", (unsigned long long)kicks);\n', 1),
    ('        spurs_wait_priority_report(GetTickCount());\n'
     '        spurs_wait_kick_report(GetTickCount());\n', 1),
]
SOURCE_MUTANTS = [
    # name, text in libs/spurs/cellSpurs.c, replacement
    ('kick-without-notify', 'void spurs_kick_all(void)\n{\n    if (!spurs_kernel_notify()) return;\n',
     'void spurs_kick_all(void)\n{\n'),
    ('no-mark', '        kick = kick ? spurs_kick_mark(si) : 0;\n', '        kick = kick ? 1 : 0;\n'),
    ('mark-outside-lock',
     '        kick = kick ? spurs_kick_mark(si) : 0;\n        ReleaseSRWLockExclusive(&si->lock);\n',
     '        ReleaseSRWLockExclusive(&si->lock);\n        kick = kick ? spurs_kick_mark(si) : 0;\n'
     '        AcquireSRWLockExclusive(&si->lock);\n'),
    ('wake-inside-lock',
     '        ReleaseSRWLockExclusive(&si->lock);\n        if (!kick) continue;\n',
     '        if (!kick) { ReleaseSRWLockExclusive(&si->lock); continue; }\n'),
    ('dead-instance-kicked',
     '        int kick = si->ea == ea && si->kernel_live && !si->stopping && !si->starting;\n',
     '        int kick = si->ea == ea;\n'),
    ('first-instance-only', '        if (!kick) continue;\n', '        if (!kick) continue;\n        break;\n'),
    ('table-not-walked', '    for (int i = 0; i < MAX_SPURS_INST; i++) {\n'
     '        struct SpursInst* si = &s_inst[i];\n',
     '    for (int i = 0; i < 1; i++) {\n        struct SpursInst* si = &s_inst[i];\n'),
    ('report-missing', '        spurs_wait_kick_report(GetTickCount());\n', ''),
    ('line-every-pass',
     'if (kicks == shown || (shown && now_ms - last_line < SPURS_WAIT_KICK_LINE_MS)) return;',
     'if (kicks == shown) return;'),
]
# Each text must occur in src/motorstorm/job_wait_adapter.cpp exactly one time.
ADAPTER_WIRING = [
    # The fixture build does not link the runtime: the symbol stays outside it.
    ('extern "C" void spurs_kick_all();\n', 1),
    # The switch is read one time per process.
    ('bool wait_kick_on() {\n'
     '    static const bool on = [] {\n'
     '        const char* mode = std::getenv("SPURS_WAIT_KICK");\n'
     '        return mode && !std::strcmp(mode, "1");\n'
     '    }();\n'
     '    return on;\n'
     '}\n', 1),
    ('void wait_kick() {\n'
     '    if (!wait_kick_on()) return;\n'
     '#ifndef MOTORSTORM_JOB_WAIT_FIXTURE\n'
     '    spurs_kick_all();\n'
     '#endif\n'
     '}\n', 1),
    # Before each timed step of the wait.
    ('void cooperate(void*) {\n'
     '    wait_kick();   // before each timed step of the wait\n', 1),
    # At the start of the wait, before its first poll and step.
    ('            wait_kick();   // at the start of the wait\n'
     '            const auto result = motorstorm::game::wait_for_job_marker(\n', 1),
]
ADAPTER_MUTANTS = [
    # name, text in the adapter, replacement
    ('switch-read-per-call',
     '    static const bool on = [] {\n'
     '        const char* mode = std::getenv("SPURS_WAIT_KICK");\n'
     '        return mode && !std::strcmp(mode, "1");\n'
     '    }();\n'
     '    return on;\n',
     '    const char* mode = std::getenv("SPURS_WAIT_KICK");\n'
     '    return mode && !std::strcmp(mode, "1");\n'),
    ('switch-any-value', 'return mode && !std::strcmp(mode, "1");\n    }();',
     'return mode != nullptr;\n    }();'),
    ('switch-always-on', '    if (!wait_kick_on()) return;\n', ''),
    ('call-missing', '#ifndef MOTORSTORM_JOB_WAIT_FIXTURE\n    spurs_kick_all();\n#endif\n', ''),
    ('call-in-fixture-build', '#ifndef MOTORSTORM_JOB_WAIT_FIXTURE\n    spurs_kick_all();\n#endif\n',
     '#if 1\n    spurs_kick_all();\n#endif\n'),
    ('kick-missing-at-start', '            wait_kick();   // at the start of the wait\n', ''),
    ('kick-missing-at-step', 'void cooperate(void*) {\n    wait_kick();   // before each timed step of the wait\n',
     'void cooperate(void*) {\n'),
    ('kick-after-step',
     'void cooperate(void*) {\n    wait_kick();   // before each timed step of the wait\n',
     'void cooperate(void*) {\n    native_job_wait_fixture_cooperate();\n    wait_kick();   // before each timed step of the wait\n'),
]


def audit(source, launcher, adapter):
    """Raise AssertionError when the vendor copy, the launcher or the adapter is not wired."""
    for text in (ARGUMENT, POP, SET, RECORD):
        assert launcher.count(text) == 1, "the launcher has one line: " + text
    assert launcher.index(POP) < launcher.index(SET) < launcher.index(RECORD), "the launcher clears, sets, records"
    for text, count in WIRING:
        assert source.count(text) == count, (count, source.count(text), text[:70])
    for text, count in ADAPTER_WIRING:
        assert adapter.count(text) == count, (count, adapter.count(text), text[:70])
    # One read of the switch, and getenv is the only reader.
    assert adapter.count('getenv("SPURS_WAIT_KICK")') == 1, "one read of the switch"


def syntax_only(environment, path):
    command = [environment["MV_CLANG"], "/nologo", "/Zs", "/std:c11", "/experimental:c11atomics",
               "/clang:-std=c17", "/D_CRT_SECURE_NO_WARNINGS", "-Wno-everything"]
    command += ["/I" + str(path.parents[2] / part)
                for part in ("include", "libs/video", "runtime/ppu", "runtime/spu", "runtime/memory",
                             "runtime/syscalls", "runtime/platform")]
    command.append(str(path.resolve()))
    result = subprocess.run(command, cwd=ROOT, env=environment, capture_output=True, text=True,
                            errors="replace", timeout=300)
    assert result.returncode == 0, result.stdout + result.stderr


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vendor", type=Path, default=ROOT / "vendor/ps3recomp")
    parser.add_argument("--launcher", type=Path, default=ROOT / "scripts/run.py")
    parser.add_argument("--adapter", type=Path, default=ROOT / "src/motorstorm/job_wait_adapter.cpp")
    parser.add_argument("--no-compile", action="store_true", help="text audit only")
    args = parser.parse_args()
    spurs = args.vendor / "libs/spurs"
    launcher = args.launcher.read_text()
    source = (spurs / "cellSpurs.c").read_text()
    header = (spurs / "cellSpurs.h").read_text()
    adapter = args.adapter.read_text()
    audit(source, launcher, adapter)
    assert header.count("void spurs_kick_all(void);") == 1, "the vendor header declares spurs_kick_all"
    mutants = [launcher.replace(line, "", 1) for line in (ARGUMENT, POP, SET, RECORD)]
    mutants.append(launcher.replace("if args.spurs_wait_kick=='1':", "if True:", 1))
    for index, changed in enumerate(mutants):
        try:
            audit(source, changed, adapter)
        except AssertionError:
            pass
        else:
            raise AssertionError("launcher mutant %d accepted" % index)
    for name, before, after in SOURCE_MUTANTS:
        assert source.count(before) == 1, (name, before)
        try:
            audit(source.replace(before, after), launcher, adapter)
        except AssertionError:
            pass
        else:
            raise AssertionError("source mutant accepted: " + name)
    for name, before, after in ADAPTER_MUTANTS:
        assert adapter.count(before) == 1, (name, before)
        try:
            audit(source, launcher, adapter.replace(before, after))
        except AssertionError:
            pass
        else:
            raise AssertionError("adapter mutant accepted: " + name)
    compiled = "syntax-only cellSpurs.c skipped"
    if os.name == "nt" and not args.no_compile:
        syntax_only(project.build_environment(), spurs / "cellSpurs.c")
        compiled = "syntax-only cellSpurs.c"
    print("PASS actual wait kick: vendor spurs_kick_all, status line, coordinator wiring, launcher, "
          "adapter, %d launcher, %d source and %d adapter mutants rejected, %s"
          % (len(mutants), len(SOURCE_MUTANTS), len(ADAPTER_MUTANTS), compiled))


if __name__ == "__main__":
    main()
