"""GCM sync wait (GCM_SYNC_WAIT): a bound sys_timer_usleep caller parks on the
reference publish wake instead of spinning.

The fixture compiles the production block of sys_timer.c (between the
gcm-sync-wait markers), the production thread timer helper and an authored
matcher header. It checks that the waiter uses no CPU for 300 ms, returns
within 1 ms of a publish, loses no publish before the wait, holds its timeout
without a publish, and takes the old path for another lr, the switch off and
other words at the call site. The wait is on without the switch and with the
value 1; only GCM_SYNC_WAIT=0 turns it off. It audits the waiter call in
sys_timer_usleep_untraced, the wake after the reference write in
gcm_ref_publish_one, and the launcher flag --gcm-sync-wait. It checks the
preparation step with an authored ELF: the words come from the program headers,
and a header is written for the
production ELF only. Every planted mutant must fail.

Run: python scripts/check_gcm_sync_wait.py
"""
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'scripts'))
import project                     # noqa: E402
import native_game_binding as binding   # noqa: E402

TIMER = ROOT/'vendor/ps3recomp/runtime/syscalls/sys_timer.c'
GCM = ROOT/'vendor/ps3recomp/libs/video/cellGcmSys.c'
WORK = ROOT/'build/self-tests/gcm-sync-wait'
BEGIN = '/* gcm-sync-wait: begin */\n'
END = '/* gcm-sync-wait: end */\n'
TIMER_BEGIN = 'static INIT_ONCE s_timer_fls_once = INIT_ONCE_STATIC_INIT;\n'
TIMER_END = 'static uint64_t lv2_short_sleep_min_us(void)\n'
CALL = '    } else if (usec > 0 && lv2_sync_wait_call(ctx, usec)) {\n'
DUE = '(usec < 200u ? 200u : usec)'
REF_WRITE = '    vm_write32(GCM_CONTROL_GUEST_ADDR + 8, s_ref_q[h % GCM_REF_QLEN]);\n'
WAKE = '    lv2_sync_wake();'
REF_ADVANCE = '    s_ref_qhead = h + 1;\n'
MODES = ('default', 'on', 'cpu300', 'prompt', 'early', 'timeout', 'other', 'off', 'site')
# The launcher: the default clears an inherited key, the value 0 sets it.
LAUNCHER_FLAG = "'--gcm-sync-wait'"
LAUNCHER_POP = "env.pop('GCM_SYNC_WAIT',None)"
LAUNCHER_OFF = "if args.gcm_sync_wait=='0':env['GCM_SYNC_WAIT']='0'"
WORDS = (0x01020304, 0x11223344, 0x55667788)
HEADER = ('#define MS_SYNC_WAIT_LR 0x00002000u\n#define MS_SYNC_WAIT_EA 0x00001000u\n'
          + ''.join(f'#define MS_SYNC_WAIT_W{index} 0x{word:08X}u\n' for index, word in enumerate(WORDS)))

# Authored: the lr, the call site words and the addresses are not those of a game.
FIXTURE = r'''
#include <windows.h>
#include <stdio.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#ifndef CREATE_WAITABLE_TIMER_MANUAL_RESET
#define CREATE_WAITABLE_TIMER_MANUAL_RESET 0x00000001u
#endif
#ifndef CREATE_WAITABLE_TIMER_HIGH_RESOLUTION
#define CREATE_WAITABLE_TIMER_HIGH_RESOLUTION 0x00000002u
#endif
typedef struct { uint64_t lr; } ppu_context;
#define PPU_THREAD_LOCAL __declspec(thread)
uint8_t* vm_base;
#include "timer.inc"
#include "ms_sync_wait_site.h"
#define LV2_SYNC_WAIT_SITE 1
#include "sync_wait.inc"

static LARGE_INTEGER g_freq;
static int g_fail = 0;

static LONGLONG now(void) { LARGE_INTEGER n; QueryPerformanceCounter(&n); return n.QuadPart; }
static double us(LONGLONG ticks) { return (double)ticks * 1e6 / (double)g_freq.QuadPart; }
static LONGLONG ticks_of_us(LONGLONG value) { return g_freq.QuadPart * value / 1000000; }

static LONGLONG thread_cpu_100ns(HANDLE thread)
{
    FILETIME created, ended, kernel, user;
    GetThreadTimes(thread, &created, &ended, &kernel, &user);
    return ((LONGLONG)kernel.dwHighDateTime << 32) | kernel.dwLowDateTime
         | (((LONGLONG)user.dwHighDateTime << 32) | user.dwLowDateTime);
}

static void check(const char* what, int ok, double value)
{
    printf("  %s %s value=%.1f\n", ok ? "ok  " : "FAIL", what, value);
    if (!ok) g_fail = 1;
}

typedef struct { ppu_context ctx; uint64_t usec; int result; LONGLONG started, returned; } call_t;

static DWORD WINAPI caller(void* data)
{
    call_t* call = (call_t*)data;
    call->started = now();
    call->result = lv2_sync_wait_call(&call->ctx, call->usec);
    call->returned = now();
    return 0;
}

static HANDLE start(call_t* call, uint64_t lr, uint64_t usec)
{
    call->ctx.lr = lr;
    call->usec = usec;
    HANDLE thread = CreateThread(NULL, 0, caller, call, 0, NULL);
    if (!thread) { printf("  FAIL CreateThread\n"); ExitProcess(2); }
    return thread;
}

static int finished(HANDLE thread, DWORD ms) { return WaitForSingleObject(thread, ms) == WAIT_OBJECT_0; }

typedef struct { ppu_context ctx; int result; LONGLONG ticks[20]; } burst_t;

/* 20 calls of 30 us without a publish: each one ends by its timeout. */
static DWORD WINAPI burst(void* data)
{
    burst_t* run = (burst_t*)data;
    for (int i = 0; i < 20; i++) {
        LONGLONG at = now();
        run->result |= lv2_sync_wait_call(&run->ctx, 30);
        run->ticks[i] = now() - at;
    }
    return 0;
}

int main(int argc, char** argv)
{
    QueryPerformanceFrequency(&g_freq);
    const char* mode = argc > 1 ? argv[1] : "";
    const uint64_t bound = MS_SYNC_WAIT_LR;
    const LONGLONG ms = ticks_of_us(1000);
    static uint8_t guest[8192];                 /* the loaded code, big-endian */
    vm_base = guest;
    const uint32_t words[3] = { MS_SYNC_WAIT_W0, MS_SYNC_WAIT_W1, MS_SYNC_WAIT_W2 };
    for (int i = 0; i < 3; i++)
        for (int b = 0; b < 4; b++)
            guest[MS_SYNC_WAIT_EA + i * 4 + b] = (uint8_t)(words[i] >> (24 - 8 * b));
    if (argc > 2 && !strcmp(argv[2], "site")) guest[MS_SYNC_WAIT_EA + 8] ^= 1;

    /* default: no GCM_SYNC_WAIT in the environment (the wait is on by default);
     * on: GCM_SYNC_WAIT=1. Both run the waiter test of cpu300. */
    if (!strcmp(mode, "cpu300") || !strcmp(mode, "default") || !strcmp(mode, "on")) {
        call_t call; memset(&call, 0, sizeof call);
        HANDLE thread = start(&call, bound, 400000);
        Sleep(20);
        LONGLONG cpu0 = thread_cpu_100ns(thread);
        Sleep(280);
        LONGLONG publish = now();
        lv2_sync_wake();
        int done = finished(thread, 5000);
        LONGLONG cpu1 = thread_cpu_100ns(thread);
        check("waiter CPU below 5 ms in 300 ms", done && cpu1 - cpu0 < 50000, us(cpu1 - cpu0));
        check("returns within 1 ms of the publish", done && call.returned - publish < ms, us(call.returned - publish));
        check("waited", call.result == 1, call.result);
    } else if (!strcmp(mode, "prompt")) {
        call_t call; memset(&call, 0, sizeof call);
        HANDLE thread = start(&call, bound, 50000);    /* timeout 50 ms */
        Sleep(5);
        LONGLONG publish = now();
        lv2_sync_wake();
        int done = finished(thread, 5000);
        check("returns within 1 ms of the publish", done && call.returned - publish < ms, us(call.returned - publish));
        check("waited", call.result == 1, call.result);
    } else if (!strcmp(mode, "early")) {
        /* The first call ends by its timeout. A publish then makes the next call of this thread return at once. */
        call_t call; memset(&call, 0, sizeof call);
        HANDLE thread = start(&call, bound, 300);
        int done = finished(thread, 5000);
        check("first call waits 300 us", done && call.result == 1 && call.returned - call.started >= ticks_of_us(250),
              us(call.returned - call.started));
        lv2_sync_wake();
        ppu_context ctx; ctx.lr = bound;
        LONGLONG at = now();
        int result = lv2_sync_wait_call(&ctx, 50000);
        LONGLONG after = now();
        check("a publish before the wait is not lost", result == 1 && after - at < ms, us(after - at));
    } else if (!strcmp(mode, "timeout")) {
        burst_t run; memset(&run, 0, sizeof run); run.ctx.lr = bound;
        HANDLE thread = CreateThread(NULL, 0, burst, &run, 0, NULL);
        LONGLONG at = now();
        int done = finished(thread, 5000);
        LONGLONG total = now() - at;
        LONGLONG shortest = -1;
        for (int i = 0; i < 20; i++) if (shortest < 0 || run.ticks[i] < shortest) shortest = run.ticks[i];
        check("20 calls of 30 us end in 3 ms to 400 ms",
              done && run.result == 1 && total >= ticks_of_us(3000) && total < ticks_of_us(400000), us(total));
        check("no call ends before 150 us", done && shortest >= ticks_of_us(150), us(shortest));
    } else if (!strcmp(mode, "other")) {
        ppu_context ctx; ctx.lr = bound + 4;
        LONGLONG at = now();
        int result = lv2_sync_wait_call(&ctx, 30);
        check("another lr returns 0 at once", result == 0 && now() - at < ms, result);
    } else if (!strcmp(mode, "off")) {
        ppu_context ctx; ctx.lr = bound;
        LONGLONG at = now();
        int result = lv2_sync_wait_call(&ctx, 30);
        check("switch off returns 0 at once", result == 0 && now() - at < ms, result);
    } else if (!strcmp(mode, "site")) {
        ppu_context ctx; ctx.lr = bound;
        LONGLONG at = now();
        int result = lv2_sync_wait_call(&ctx, 30);
        check("other call site words return 0 at once", result == 0 && now() - at < ms, result);
    } else {
        printf("unknown mode\n");
        return 2;
    }
    if (g_fail) { printf("FAILED %s\n", mode); return 1; }
    printf("PASS %s\n", mode);
    return 0;
}
'''

# (name, old, new) in the waiter block of sys_timer.c. Each old text occurs once.
WAITER_MUTANTS = (
    ('wake-without-sequence', '    InterlockedIncrement(&s_sync_seq);\n', ''),
    ('wake-does-not-signal', '        if (ev) SetEvent(ev);\n', ''),
    ('waiter-count-skipped', '    InterlockedIncrement(&s_sync_waiters);\n', ''),
    ('publish-before-wait-lost', '    if (seq != t_sync_seen) { t_sync_seen = seq; return 1; }\n', ''),
    ('timer-not-armed', '    if (!SetWaitableTimer(timer, &due, 0, NULL, NULL, FALSE)) return 0;\n',
     '    CancelWaitableTimer(timer);\n'),
    ('return-address-not-checked', 'if (!s_state || (uint32_t)ctx->lr != MS_SYNC_WAIT_LR) return 0;',
     'if (!s_state) return 0;'),
    ('call-site-words-not-checked', '        if (v != word[i]) return 0;\n', ''),
    ('switch-ignored', "        s_state = ((!e || e[0] != '0') && lv2_sync_site_loaded()) ? 1 : 0;\n",
     '        s_state = lv2_sync_site_loaded() ? 1 : 0;\n'),
    ('switch-default-off', "        s_state = ((!e || e[0] != '0') && lv2_sync_site_loaded()) ? 1 : 0;\n",
     "        s_state = (e && e[0] == '1' && lv2_sync_site_loaded()) ? 1 : 0;\n"),
    ('switch-value-0-not-read', "        s_state = ((!e || e[0] != '0') && lv2_sync_site_loaded()) ? 1 : 0;\n",
     "        s_state = (e && lv2_sync_site_loaded()) ? 1 : 0;\n"),
)


def read(path):
    return path.read_text(encoding='utf-8')


def block(text, begin, end):
    """The text after `begin` up to `end`. Each occurs once."""
    assert text.count(begin) == 1, (begin, text.count(begin))
    assert text.count(end) == 1, (end, text.count(end))
    first = text.index(begin) + len(begin)
    last = text.index(end)
    assert first < last, begin
    return text[first:last]


def audit(timer, gcm, launcher):
    assert timer.count(CALL) == 1, 'the waiter is not called by sys_timer_usleep_untraced'
    assert gcm.count(WAKE) == 1, 'gcm_ref_publish_one does not wake the waiter'
    publish = block(gcm, 'static void gcm_ref_publish_one(void)\n', '/* Read-driven fence publication.')
    assert publish.index(REF_WRITE) < publish.index(WAKE) < publish.index(REF_ADVANCE), \
        'the wake is not between the reference write and the queue advance'
    assert block(timer, BEGIN, END).count(DUE) == 1, 'the timeout is not max(usec, 200) us'
    assert launcher.count(LAUNCHER_FLAG) == 1 and LAUNCHER_POP in launcher and LAUNCHER_OFF in launcher, \
        'the launcher flag --gcm-sync-wait: the default clears GCM_SYNC_WAIT, the value 0 sets it'


def rejected(action):
    try:
        action()
    except AssertionError:
        return True
    return False


def authored_elf(address, words):
    """A big-endian ELF64 image with one load segment at `address` that holds the call site."""
    data = bytearray(0x100 + 0x1000)
    data[0:6] = b'\x7fELF\x02\x02'
    struct.pack_into('>Q', data, 32, 64)           # e_phoff
    struct.pack_into('>HH', data, 54, 56, 1)       # e_phentsize, e_phnum
    struct.pack_into('>IIQQQQQQ', data, 64, 1, 0, 0x100, address, 0, 0x1000, 0x1000, 0x1000)
    at = 0x100 + binding.SYNC_WAIT_SITE - address
    data[at:at + 12] = struct.pack('>III', *words)
    return bytes(data)


def preparation(work, module):
    """The preparation step of one module (the production one, or a mutant)."""
    out = work/'prep'
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    elf = out/'authored.elf'
    elf.write_bytes(authored_elf(0x00C7E000, WORDS))
    assert module.sync_wait_words(elf.read_bytes()) == WORDS, 'call site words of the authored ELF'
    assert module.sync_wait_words(authored_elf(0x00C7F000, WORDS)) is None, 'segment without the call site'
    assert module.sync_wait_words(b'Authored identity fixture; not a game executable') is None, 'not an ELF'
    module.write_sync_wait_site(out, elf, '0' * 64)
    assert not (out/binding.SYNC_WAIT_HEADER).exists(), 'a header for another ELF'
    production = binding.replace(module.PRODUCTION, elf_sha256=binding.digest(elf))
    with mock.patch.object(module, 'PRODUCTION', production):
        module.write_sync_wait_site(out, elf, production.elf_sha256)
    text = read(out/binding.SYNC_WAIT_HEADER)
    assert f'#define MS_SYNC_WAIT_W2 0x{WORDS[2]:08X}u' in text, 'header of the production ELF'
    module.write_sync_wait_site(out, elf, '0' * 64)
    assert not (out/binding.SYNC_WAIT_HEADER).exists(), 'a stale header stays for another ELF'


# (name, old, new) in scripts/native_game_binding.py.
PREPARATION_MUTANTS = (
    ('call-site-words-little-endian', "struct.unpack('>III', words)", "struct.unpack('<III', words)"),
    ('header-for-any-elf', 'if elf_sha == PRODUCTION.elf_sha256 else None', 'if True else None'),
    ('stale-header-stays', '        target.unlink(missing_ok=True)\n', ''),
)


def build(environment, work, name, sync_text):
    (work/'sync_wait.inc').write_text(sync_text, encoding='utf-8', newline='\n')
    (work/'timer.inc').write_text(timer_text, encoding='utf-8', newline='\n')
    (work/'ms_sync_wait_site.h').write_text(HEADER, encoding='utf-8', newline='\n')
    (work/'fixture.c').write_text(FIXTURE, encoding='utf-8', newline='\n')
    exe = work/(name + '.exe')
    command = [environment['MV_CLANG'], '/nologo', '/O2', '/clang:-Wno-everything', '/std:c11',
               str(work/'fixture.c'), '/Fe' + str(exe), '/Fo' + str(work/(name + '.obj'))]
    result = subprocess.run(command, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
    return exe


def run(exe, mode, argument=''):
    env = dict(os.environ)
    env.pop('GCM_SYNC_WAIT', None)
    if mode == 'off':
        env['GCM_SYNC_WAIT'] = '0'
    elif mode == 'on':
        env['GCM_SYNC_WAIT'] = '1'
    return subprocess.run([str(exe), mode, argument], capture_output=True, text=True, env=env, timeout=120)


def modes(exe):
    """The modes that failed, and the output of the first one."""
    failed, shown = [], ''
    for mode in MODES:
        result = run(exe, mode, 'site' if mode == 'site' else '')
        shown = shown or result.stdout + result.stderr
        if result.returncode != 0:
            failed.append(mode)
    return failed, shown


def main():
    timer, gcm = read(TIMER), read(GCM)
    launcher = read(ROOT/'scripts/run.py')
    audit(timer, gcm, launcher)
    global timer_text
    timer_text = TIMER_BEGIN + block(timer, TIMER_BEGIN, TIMER_END)
    sync_text = block(timer, BEGIN, END)
    shutil.rmtree(WORK, ignore_errors=True)
    WORK.mkdir(parents=True)
    killed = []

    exe = build(project.build_environment(), WORK, 'waiter', sync_text)
    failed, shown = modes(exe)
    print(shown.rstrip())
    assert not failed, 'fixture modes failed: ' + ' '.join(failed)

    environment = project.build_environment()
    for name, old, new in WAITER_MUTANTS:
        assert sync_text.count(old) == 1, name
        failed, _ = modes(build(environment, WORK, name, sync_text.replace(old, new)))
        killed.append((name, failed))
    for name, old, new, launch in (
            ('waiter-never-called', timer.replace(CALL, '    } else if (0) {\n'), gcm, launcher),
            ('publish-without-wake', timer, gcm.replace(WAKE, ''), launcher),
            ('wake-before-the-reference-write', timer, gcm.replace(WAKE, '').replace(REF_WRITE, WAKE + REF_WRITE), launcher),
            ('timeout-drops-the-200-us-floor', timer.replace(DUE, 'usec'), gcm, launcher),
            ('launcher-without-the-wait-flag', timer, gcm, launcher.replace(LAUNCHER_FLAG, "'--gcm-wait'")),
            ('launcher-ignores-the-wait-value', timer, gcm, launcher.replace(LAUNCHER_OFF, ''))):
        killed.append((name, ['audit'] if rejected(lambda: audit(old, new, launch)) else []))
    source = read(ROOT/'scripts/native_game_binding.py')
    for name, old, new in PREPARATION_MUTANTS:
        assert source.count(old) == 1, name
        module = type(sys)('native_game_binding_mutant')
        exec(compile(source.replace(old, new), 'native_game_binding.py', 'exec'), module.__dict__)
        killed.append((name, ['preparation'] if rejected(lambda: preparation(WORK, module)) else []))
    preparation(WORK, binding)
    survived = [name for name, by in killed if not by]
    for name, by in killed:
        print(f'mutant {name}: ' + ('rejected by ' + ' '.join(by) if by else 'SURVIVED'))
    assert not survived, 'survived: ' + ' '.join(survived)
    assert len(killed) == len(WAITER_MUTANTS) + 6 + len(PREPARATION_MUTANTS), len(killed)
    print(f'PASS: GCM sync wait, {len(MODES)} modes, {len(killed)} mutants rejected '
          f'({len(WAITER_MUTANTS)} waiter, 6 audit, {len(PREPARATION_MUTANTS)} preparation)')


if __name__ == '__main__':
    main()
