#!/usr/bin/env python3
"""Game-free checks for the SPURS wait kick (SPURS_WAIT_KICK=1).

1. Audits the vendor copy, scripts/run.py and the job wait adapter: each live
   SPURS instance gets one mark under the instance lock and one wake outside
   it, the coordinator prints its kick line once per second at most, the
   launcher sets the switch only with --spurs-wait-kick 1 and records it, and
   the adapter reads the switch one time per process and kicks at the start of
   a marker wait and before each timed step of the wait. Mutants must fail.
2. Audits the period of the timed pass (SPURS_KERNEL_POLL_US): the parser of
   spurs_notify_wait.h, its use by the coordinator, the launcher option
   --spurs-kernel-poll-us. Mutants must fail.
3. Compiles libs/spurs/cellSpurs.c with a syntax-only clang-cl pass.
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
     '            const WaitPriority priority;   // the waited job list is cleared when the wait ends\n', 1),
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

# The period of the timed pass (SPURS_KERNEL_POLL_US). The parser is in
# spurs_notify_wait.h; the coordinator of libs/spurs/cellSpurs.c uses it.
POLL_ARGUMENT = "ap.add_argument('--spurs-kernel-poll-us',"
POLL_POP = "env.pop('SPURS_KERNEL_POLL_US',None)"
POLL_SET = "if args.spurs_kernel_poll_us!='1000':env['SPURS_KERNEL_POLL_US']=args.spurs_kernel_poll_us"
POLL_RECORD = ("if 'SPURS_KERNEL_POLL_US' in env:record['environment']['SPURS_KERNEL_POLL_US']="
               "env['SPURS_KERNEL_POLL_US']")
# Each text must occur in libs/spurs/cellSpurs.c (or the header) exactly one time.
POLL_WIRING = [
    ('    const uint64_t poll = notify ? spurs_kernel_poll_100ns() : 0;\n'
     '    /* The wait ends at the deadline. The limit of the wait is one period. */\n'
     '    const DWORD poll_wait_ms = (DWORD)((poll + 9999u) / 10000u);\n'
     '    uint64_t next_poll = notify ? spurs_kernel_now() + poll : 0;\n', 1),
    ('                    wait_res = armed ? WaitForSingleObject(si->poll_timer, poll_wait_ms) : WAIT_FAILED;\n', 1),
    ('            if (timed) next_poll = now + poll;\n', 1),
    # Only a notified coordinator reads the variable.
    ('spurs_kernel_poll_100ns()', 1),
]
POLL_HEADER_WIRING = [
    ('#define SPURS_KERNEL_POLL_US_MIN 50\n', 1),
    ('#define SPURS_KERNEL_POLL_US_MAX 10000\n', 1),
    ('        period = (uint64_t)SPURS_KERNEL_POLL_MS * 1000;\n', 1),
    ('        unsigned long long n = e && *e ? strtoull(e, &end, 10) : 0;\n', 1),
    ('        if (e && *e && end && !*end && n >= SPURS_KERNEL_POLL_US_MIN && n <= SPURS_KERNEL_POLL_US_MAX)\n', 1),
    ('        else if (e && *e)\n', 1),
    ('    return spurs_kernel_poll_us() * 10u;\n', 1),
    ('getenv("SPURS_KERNEL_POLL_US")', 1),
]
POLL_HEADER_MUTANTS = [
    ('no-minimum', 'n >= SPURS_KERNEL_POLL_US_MIN && n <= SPURS_KERNEL_POLL_US_MAX',
     'n <= SPURS_KERNEL_POLL_US_MAX'),
    ('no-maximum', 'n >= SPURS_KERNEL_POLL_US_MIN && n <= SPURS_KERNEL_POLL_US_MAX',
     'n >= SPURS_KERNEL_POLL_US_MIN'),
    ('digits-prefix', 'end && !*end && ', ''),
    ('other-default', 'period = (uint64_t)SPURS_KERNEL_POLL_MS * 1000;', 'period = 500;'),
    ('no-line', '        else if (e && *e)\n', '        else if (0)\n'),
    ('microseconds-as-100ns', '    return spurs_kernel_poll_us() * 10u;\n', '    return spurs_kernel_poll_us();\n'),
]
POLL_SOURCE_MUTANTS = [
    ('notify-off-reads', 'spurs_kernel_poll_100ns()', 'spurs_kernel_notify() ? 0 : spurs_kernel_poll_100ns()'),
    ('wait-limit-one-millisecond', 'WaitForSingleObject(si->poll_timer, poll_wait_ms)',
     'WaitForSingleObject(si->poll_timer, 1)'),
    ('deadline-not-moved', '            if (timed) next_poll = now + poll;\n', ''),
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


def audit_poll(source, wait_header, launcher):
    """Raise AssertionError when the period of the timed pass is not wired."""
    for text in (POLL_ARGUMENT, POLL_POP, POLL_SET, POLL_RECORD):
        assert launcher.count(text) == 1, "the launcher has one line: " + text
    assert launcher.index(POLL_POP) < launcher.index(POLL_SET) < launcher.index(POLL_RECORD), \
        "the launcher clears, sets, records"
    for text, count in POLL_WIRING:
        assert source.count(text) == count, (count, source.count(text), text[:70])
    for text, count in POLL_HEADER_WIRING:
        assert wait_header.count(text) == count, (count, wait_header.count(text), text[:70])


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
    wait_header = (spurs / "spurs_notify_wait.h").read_text()
    audit_poll(source, wait_header, launcher)
    poll_mutants = [launcher.replace(line, "", 1) for line in (POLL_ARGUMENT, POLL_POP, POLL_SET, POLL_RECORD)]
    for index, changed in enumerate(poll_mutants):
        try:
            audit_poll(source, wait_header, changed)
        except AssertionError:
            pass
        else:
            raise AssertionError("poll launcher mutant %d accepted" % index)
    for name, before, after in POLL_HEADER_MUTANTS:
        assert wait_header.count(before) == 1, (name, before)
        try:
            audit_poll(source, wait_header.replace(before, after), launcher)
        except AssertionError:
            pass
        else:
            raise AssertionError("poll header mutant accepted: " + name)
    for name, before, after in POLL_SOURCE_MUTANTS:
        assert source.count(before) == 1, (name, before)
        try:
            audit_poll(source.replace(before, after), wait_header, launcher)
        except AssertionError:
            pass
        else:
            raise AssertionError("poll source mutant accepted: " + name)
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
          "adapter, %d launcher, %d source and %d adapter mutants rejected; poll period, "
          "%d launcher, %d header and %d source mutants rejected; %s"
          % (len(mutants), len(SOURCE_MUTANTS), len(ADAPTER_MUTANTS), len(poll_mutants),
             len(POLL_HEADER_MUTANTS), len(POLL_SOURCE_MUTANTS), compiled))


if __name__ == "__main__":
    main()
