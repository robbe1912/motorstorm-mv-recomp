"""Compiles the production lightweight mutex fast path of the vendored runtime
and proves it with real host threads.

The guest main thread of MotorStorm spends 8.7 % of its time in the HLE
handlers sys_lwmutex_lock and sys_lwmutex_unlock (one sampler dump of a race
run). The trace run of one race with PS3_LWMUTEX_TRACE=1 holds 48 convoy lines
in about 150 s, so the time is not contention. Each uncontended call paid a
kernel transition: WaitForSingleObject in lock and in trylock,
ReleaseSemaphore in unlock. Now a state word in the slot table is the lock,
and the semaphore is the wake signal.

The slot table, the lookup, the reset, the acquire and the release helper,
the four lwmutex handlers and sys_lwcond_wait come from the source file. The
fixture scripts/fixtures/lwmutex_fast_path.cpp counts the kernel calls of
that code and runs its contended paths on real host threads. Each source
mutant must build and must fail. Windows only. No game input; no
performance measurement."""
import datetime
import hashlib
import json
import os
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / 'vendor/ps3recomp/runtime/ppu/ppu_sysprx.cpp'
FIXTURE = ROOT / 'scripts/fixtures/lwmutex_fast_path.cpp'
DEFINES = ('LWM_OWNER', 'LWM_ATTR', 'LWM_RECUR', 'LWM_SELF', 'LWM_HASH',
           'LWM_FREE', 'LWM_HELD', 'LWM_HELD_WAITERS')
# Statements of the production file, in this order. Each one starts on its own line.
STATEMENTS = (
    'static struct LwmSlot { volatile long addr; HANDLE sem; volatile long state;',
    'static volatile long g_lwm_tab_lock = 0;',
    'static long long lwm_now_us(void)',
    'static struct LwmSlot* lwm_find(uint32_t addr)',
    'static HANDLE lwm_sem(uint32_t addr)\n{',
    'volatile int g_nd_inpump = 0;',
    'static struct LwmSlot* lwm_slot(uint32_t addr)',
    'static void lwm_reset(uint32_t addr)\n{',
    'static long lwm_try_take(struct LwmSlot* sl)',
    'static int lwm_acquire(',
    'static void lwm_release(struct LwmSlot* sl)',
    'static void sys_lwmutex_create(ppu_context* ctx)',
    'static void sys_lwmutex_lock(ppu_context* ctx)',
    'static void sys_lwmutex_trylock(ppu_context* ctx)',
    'static void sys_lwmutex_unlock(ppu_context* ctx)',
    'static void sys_lwcond_wait(ppu_context* ctx)',
)
EXCHANGE = '_InterlockedExchange(&sl->state, LWM_HELD_WAITERS)'
DRAIN = 'while (WaitForSingleObject(sl->sem, 0) == WAIT_OBJECT_0) {}'
MUTANTS = {  # name: (original, replacement, occurrences)
    'lock-through-semaphore': (
        'if (st == LWM_FREE) return 0;',
        'if (st == LWM_FREE) { WaitForSingleObject(sl->sem, 0); return 0; }', 1),
    'unlock-through-semaphore': (
        'else if (_InterlockedDecrement(&sl->state) != LWM_FREE) {',
        'else if (_InterlockedDecrement(&sl->state) >= LWM_FREE) {', 1),
    'no-waiter-state': (EXCHANGE, '_InterlockedExchange(&sl->state, LWM_HELD)', 2),
    'wake-without-state': (
        'if (sl->state == LWM_HELD_WAITERS) { sl->state = LWM_FREE; ReleaseSemaphore(sl->sem, 1, NULL); }',
        'if (sl->state == LWM_HELD_WAITERS) { sl->state = LWM_FREE; }', 1),
    'trylock-ignores-state': ('if (lwm_try_take(sl) != LWM_FREE) {', 'if (0) {', 1),
    'create-keeps-state': ('sl->state = LWM_FREE;\n    ' + DRAIN, DRAIN, 1),
    'create-keeps-token': (DRAIN, '', 1),
    'decrement-branch-keeps-state': (
        'else if (_InterlockedDecrement(&sl->state) != LWM_FREE) { sl->state = LWM_FREE; ReleaseSemaphore(sl->sem, 1, NULL); }',
        'else if (_InterlockedDecrement(&sl->state) != LWM_FREE) { ReleaseSemaphore(sl->sem, 1, NULL); }', 1),
    'no-recheck-after-wake': (
        '/* The token can be old. After each wake, look at the state word again. */\n'
        '        st = ' + EXCHANGE + ';',
        'st = LWM_FREE;', 1),
    'timeout-restarts': (
        'long long left = deadline - lwm_now_us();', 'long long left = (long long)budget;', 1),
    'lwcond-waits-on-token': (
        'lwm_release(sl);\n        Sleep(1);\n        lwm_acquire(sl, lwmutex, ctx, 0);',
        'ReleaseSemaphore(sl->sem, 1, NULL);\n        Sleep(1);\n        WaitForSingleObject(sl->sem, INFINITE);', 1),
    'create-no-wake': ('if (sl->parked) ReleaseSemaphore(sl->sem, 1, NULL);', '', 1),
    'waiter-trusts-old-mark': (
        'st = ' + EXCHANGE + ';\n    while (st != LWM_FREE) {',
        'if (st != LWM_HELD_WAITERS) st = ' + EXCHANGE + ';\n    while (st != LWM_FREE) {', 1),
}


def statement(source, start):
    """The text of one statement of the source. start occurs one time and
    starts on its own line. A statement without a block ends at its ';'. A
    block ends at the brace that closes it. For a struct declaration the
    declarator of the table follows that brace up to its ';'."""
    if source.count(start) != 1:
        raise SystemExit(f'Expected one occurrence of {start!r} in {SOURCE}')
    begin = source.index(start)
    if begin and source[begin - 1] != '\n':
        raise SystemExit(f'{start!r} must start on its own line')
    first_brace = source.index('{', begin)
    is_struct = '(' not in source[begin:first_brace]   # a function has a parameter list
    depth = 0
    index = begin
    while index < len(source):
        if source.startswith('//', index):
            index = source.index('\n', index)
        elif source.startswith('/*', index):
            index = source.index('*/', index) + 2
        elif source[index] in '"\'':
            index = source.index(source[index], index + 1) + 1
        elif source[index] == '{':
            depth += 1
        elif source[index] == '}':
            depth -= 1
            if depth == 0:
                end = index + 1
                if is_struct:
                    end = source.index(';', end) + 1
                return source[begin:end]
        elif source[index] == ';' and depth == 0:
            return source[begin:index + 1]
        index += 1
    raise SystemExit(f'No end for {start!r}')


def extract(source):
    lines = []
    for name in DEFINES:
        found = [line for line in source.splitlines()
                 if line.startswith(f'#define {name} ') or line.startswith(f'#define {name}(')]
        if len(found) != 1:
            raise SystemExit(f'Expected one define of {name} in {SOURCE}')
        lines.append(found[0])
    lines += [statement(source, start) for start in STATEMENTS]
    return '\n'.join(lines) + '\n'


def build(out, label, text):
    folder = out / label
    folder.mkdir()
    inc = folder / 'lwmutex_extract.inc'
    inc.write_text(text, encoding='utf-8')
    exe = folder / 'fixture.exe'
    from project import build_environment
    env = build_environment()
    command = [env['MV_CLANG'], '/nologo', '/std:c++17', '/EHsc', '/O1', '/W3',
               '/D_CRT_SECURE_NO_WARNINGS', '/DLWM_EXTRACT="' + inc.as_posix() + '"',
               str(FIXTURE), '/Fe' + str(exe), '/Fo' + str(folder) + os.sep]
    built = subprocess.run(command, cwd=folder, env=env, capture_output=True, text=True, timeout=300)
    (folder / 'build.log').write_text(built.stdout + built.stderr, encoding='utf-8')
    (folder / 'command.json').write_text(json.dumps(command, indent=2), encoding='utf-8')
    if built.returncode:
        return None, 'BUILD FAILED', (built.stdout + built.stderr)[-1500:]
    try:
        ran = subprocess.run([str(exe)], cwd=folder, capture_output=True, text=True, timeout=60)
    except subprocess.TimeoutExpired:
        return False, 'TIMEOUT after 60 s', ''
    (folder / 'run.log').write_text(ran.stdout + ran.stderr, encoding='utf-8')
    output = (ran.stdout + ran.stderr).strip()
    out_lines = ran.stdout.strip().splitlines()
    verdict = out_lines[-1] if out_lines else '(no output)'
    # The verdict is the last stdout line with exit code 0. The diagnostics of
    # the source go to stderr, also after the last stdout line.
    return ran.returncode == 0 and verdict == 'PASS', verdict, output


def failed(output):
    """The assertion lines of the fixture that failed, in order."""
    return [line for line in output.splitlines() if line.endswith(': FAILED')]


def main():
    if os.name != 'nt':
        print('SKIP: sys_lwmutex has no semaphore path outside Windows')
        return 0
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ')
    out = ROOT / 'temp/checks' / ('lwmutex-fast-path-' + stamp)
    out.mkdir(parents=True)
    report = {}
    report['game_inputs'] = False
    source = SOURCE.read_text(encoding='utf-8')
    text = extract(source)
    report['extract_sha256'] = hashlib.sha256(text.encode()).hexdigest()
    report['inputs'] = {str(path.relative_to(ROOT)): hashlib.sha256(path.read_bytes()).hexdigest()
                        for path in (SOURCE, FIXTURE)}
    passed, verdict, output = build(out, 'production', text)
    report['production'] = dict(passed=passed, verdict=verdict, output=output)
    print('production:\n' + output)
    production_ok = passed is True
    report['mutants'] = {}
    for name, (old, new, count) in MUTANTS.items():
        if text.count(old) != count:
            raise SystemExit(f'Mutant {name}: expected {count} occurrence(s) of its original text, found {text.count(old)}')
        passed, verdict, output = build(out, 'mutant-' + name, text.replace(old, new))
        if passed is None:   # a mutant that does not build proves nothing
            report['mutants'][name] = dict(built=False, killed=False, output=output)
            print(f'mutant {name}: BUILD FAILED\n' + output)
            continue
        killed = passed is False
        report['mutants'][name] = dict(built=True, killed=killed, verdict=verdict, output=output)
        print(f'mutant {name}: ' + ('killed: ' + ' | '.join(failed(output)[:2] or [verdict]) if killed else 'SURVIVED'))
    mutants_ok = all(m['built'] and m['killed'] for m in report['mutants'].values())
    ok = production_ok and mutants_ok
    (out / 'result.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(f'{"PASS" if ok else "FAIL"}: production {"PASS" if production_ok else "FAIL"}; '
          f'mutants {len(report["mutants"])}: ' + ', '.join(
              f'{name}={"BUILD FAILED" if not m["built"] else "killed" if m["killed"] else "SURVIVED"}'
              for name, m in report['mutants'].items()), out)
    return 0 if ok else 1


if __name__ == '__main__':
    raise SystemExit(main())
