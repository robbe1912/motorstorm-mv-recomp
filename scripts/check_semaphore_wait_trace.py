#!/usr/bin/env python3
"""Game-free checks for the semaphore wait trace (SEMAPHORE_WAIT_TRACE=1).

Issue 333. The trace counts the semaphore waits of each guest thread on each
semaphore, and the posts, per game second. It is off by default. This check
compiles the production vendor/ps3recomp/runtime/syscalls/sys_semaphore.c with
an authored fixture: two host threads (a guest waiter and the guest threads
that post) and a controlled monotonic clock. It proves:

- without the switch: no [semwait] or [sempost] line, no allocation and no
  clock read in the wait and post paths;
- a wait of 0.5 ms is not a long wait; a wait of 2 ms is a long wait with its
  duration;
- last_post_tid is the poster, and wake_lag_ms sums the wake lag of the long
  waits;
- one line per second and per (guest tid, semaphore), not one per wait, and
  the counters start again after a line;
- a semaphore without a wait row prints no [sempost] line.

Each source mutant must fail the fixture. --vendor DIR reads the production
files below DIR (a copy of an older tree). The copy of ppu_wait_profile.h
beside the source under test gives the clock of the runtime two test bodies.
No game input; no performance claim."""
import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import project  # noqa: E402

SWITCH = 'SEMAPHORE_WAIT_TRACE'
VENDOR = ROOT / 'vendor/ps3recomp'
COPIED = ('sys_semaphore.c', 'sys_semaphore.h')   # copied below DIR; the rest comes from the tree
INCLUDES = ('runtime/syscalls', 'runtime', 'include', 'third_party', 'libs/video')
# The two clock functions of ppu_wait_profile.h take their test bodies.
CLOCK_NOW = re.compile(r'static unsigned long long ppu_wait_profile_now\(void\)\n\{\n.*?\n\}\n', re.S)
CLOCK_FREQUENCY = re.compile(
    r'static unsigned long long ppu_wait_profile_frequency\(void\)\n\{\n.*?\n\}\n', re.S)
TEST_NOW = 'static unsigned long long ppu_wait_profile_now(void) { return sem_trace_test_now(); }\n'
TEST_FREQUENCY = ('static unsigned long long ppu_wait_profile_frequency(void)'
                  ' { return 1000000ull; }\n')
# The switch is read once: a static int holds the answer of the first read.
READ_ONCE = re.compile(r'static int on = -1;\n    if \(on < 0\) \{\n'
                       r'        const char\* value = getenv\("SEMAPHORE_WAIT_TRACE"\);\n')
# The lines of the second that ends at 6100000 us and of the second that ends
# at 7200000 us. The clock starts at 5000000 us. The waiter reads the clock
# 300 us after the post that woke it.
# ...The slot of the main thread has no name in the fixture (the main thread
# does not always register), so ppu:main comes from the fallback for tid 1.
EXPECTED = [
    '[semwait] tid=1 name=ppu:main sem=1 waits=7 long_waits=5 long_ms=10.000 max_ms=2.000 '
    'last_post_tid=10 wake_lag_ms=1.500 t=6100000us',
    '[sempost] tid=10 sem=1 posts=8 t=6100000us',
    '[semwait] tid=1 name=ppu:main sem=1 waits=3 long_waits=2 long_ms=62.000 max_ms=60.000 '
    'last_post_tid=10 wake_lag_ms=0.300 t=7200000us',
    '[semwait] tid=1 name=ppu:main sem=4 waits=1 long_waits=0 long_ms=0.000 max_ms=0.000 '
    'last_post_tid=11 wake_lag_ms=0.000 t=7200000us',
    '[semwait] tid=10 name=ppu:aithread sem=2 waits=1 long_waits=1 long_ms=2.000 max_ms=2.000 '
    'last_post_tid=11 wake_lag_ms=0.300 t=7200000us',
    '[sempost] tid=10 sem=1 posts=1 t=7200000us',
    '[sempost] tid=11 sem=2 posts=1 t=7200000us',
    '[sempost] tid=11 sem=4 posts=1 t=7200000us',
]
# (name, text, replacement): each mutant must make the fixture fail.
MUTANTS = [
    ('default-on',
     'on = (value && value[0] == \'1\' && value[1] == 0) ? 1 : 0;',
     'on = 1;'),
    ('any-value',
     'on = (value && value[0] == \'1\' && value[1] == 0) ? 1 : 0;',
     'on = (value && value[0]) ? 1 : 0;'),
    ('wait-clock-read-when-off',
     '    if (!sem_trace_on())\n        return 0;\n    return ppu_wait_profile_now();',
     '    return ppu_wait_profile_now();'),
    ('post-clock-read-when-off',
     'static void sem_trace_post(ppu_context* ctx, uint32_t sem_id)\n{\n'
     '    if (!sem_trace_on())\n        return;\n',
     'static void sem_trace_post(ppu_context* ctx, uint32_t sem_id)\n{\n'),
    ('stamp-clock-read-when-off',
     '    if (!sem_trace_on())\n        return;\n    __atomic_store_n(&s->last_post_ticks,',
     '    __atomic_store_n(&s->last_post_ticks,'),
    ('allocation-in-wait',
     '    sem_trace_wait_end(ctx, r, started);',
     '    { void* leak = malloc(16); (void)leak; sem_trace_wait_end(ctx, r, started); }'),
    ('long-from-zero',
     '    if (us >= 1000ull) {',
     '    if (us >= 0ull) {'),
    ('long-from-three-ms',
     '    if (us >= 1000ull) {',
     '    if (us >= 3000ull) {'),
    ('duration-halved',
     '    us = sem_trace_us(wake - started);',
     '    us = sem_trace_us(wake - started) / 2ull;'),
    ('poster-lost',
     '__atomic_store_n(&s->last_post_tid, (unsigned long long)ctx->thread_id, __ATOMIC_RELAXED);',
     '__atomic_store_n(&s->last_post_tid, 0ull, __ATOMIC_RELAXED);'),
    ('post-time-lost',
     '__atomic_store_n(&s->last_post_ticks, ppu_wait_profile_now(), __ATOMIC_RELAXED);',
     '__atomic_store_n(&s->last_post_ticks, 0ull, __ATOMIC_RELAXED);'),
    ('wake-lag-dropped',
     'if (result == CELL_OK && last_post && wake >= last_post)',
     'if (0)'),
    ('wake-lag-on-timeout',
     'if (result == CELL_OK && last_post && wake >= last_post)',
     'if (last_post && wake >= last_post)'),
    ('line-per-call',
     '    if (now < due)\n        return;',
     '    if (0)\n        return;'),
    ('line-never',
     '    if (now < due)\n        return;',
     '    if (1)\n        return;'),
    ('waits-not-reset',
     'waits      = __atomic_exchange_n(&row->waits, 0ull, __ATOMIC_ACQ_REL);',
     'waits      = __atomic_load_n(&row->waits, __ATOMIC_ACQ_REL);'),
    ('post-line-without-wait',
     '            if (!posts || !(waited[(sem_id - 1) >> 3] & (1u << ((sem_id - 1) & 7))))',
     '            if (!posts'),
    ('post-count-kept-without-wait',
     '            posts = __atomic_exchange_n(&s_sem_trace_post[slot][sem_id - 1], 0ull, __ATOMIC_ACQ_REL);\n'
     '            if (!posts || !(waited[(sem_id - 1) >> 3] & (1u << ((sem_id - 1) & 7))))',
     '            if (!(waited[(sem_id - 1) >> 3] & (1u << ((sem_id - 1) & 7))))\n'
     '                continue;\n'
     '            posts = __atomic_exchange_n(&s_sem_trace_post[slot][sem_id - 1], 0ull, __ATOMIC_ACQ_REL);\n'
     '            if (!posts)'),
    ('wait-bits-never-set',
     '    __atomic_fetch_or(&s_sem_trace_wait_any[(sem_id - 1) >> 6], 1ull << ((sem_id - 1) & 63),\n                      __ATOMIC_RELAXED);',
     '    (void)sem_id;'),
    ('name-of-main-lost',
     '    snprintf(out, size, slot == 1 ? "ppu:main" : "?");',
     '    snprintf(out, size, "?");'),
    ('post-not-counted',
     '__atomic_fetch_add(&s_sem_trace_post[sem_trace_slot(ctx->thread_id)][sem_id - 1], 1ull,\n'
     '                      __ATOMIC_RELAXED);',
     '(void)sem_id;'),
    ('row-of-another-thread',
     's_sem_trace_wait[sem_trace_slot(ctx->thread_id)][sem_id - 1]',
     's_sem_trace_wait[0u][sem_id - 1]'),
    ('guest-name-without-form',
     'snprintf(out, size, "ppu:%.32s",',
     'snprintf(out, size, "%.32s",'),
]
# (name, text, replacement): the one read of the switch; each mutant must fail the audit.
AUDIT_MUTANTS = [
    ('getenv-per-call', '    static int on = -1;\n    if (on < 0) {', '    int on = -1;\n    if (on < 0) {'),
]

FIXTURE = r'''
/*
 * Fixture for scripts/check_semaphore_wait_trace.py (issue 333).
 * Runs the production sys_semaphore.c with two host threads: a guest waiter
 * (tid 1) and the guest threads that post (tid 10 and tid 11). The copy of
 * ppu_wait_profile.h beside the source reads the controlled clock
 * sem_trace_test_now(). The waiter reads that clock 300 us late, so each of
 * its wakes lies 300 us after the post that woke it.
 */
#include <errno.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#ifdef _WIN32
#include <windows.h>
#else
#include <pthread.h>
#include <sched.h>
#endif
unsigned long long sem_trace_test_now(void);   /* the controlled clock, below */
#include "ppu_wait_profile.h"

/* Every allocation of the production text through malloc, calloc, realloc or
 * strdup is counted. The system headers are complete before the names change. */
static atomic_int g_allocs;
static void* fixture_alloc(size_t n) { atomic_fetch_add(&g_allocs, 1); return malloc(n); }
static void* fixture_realloc(void* p, size_t n) { atomic_fetch_add(&g_allocs, 1); return realloc(p, n); }
static char* fixture_strdup(const char* s) { atomic_fetch_add(&g_allocs, 1); return strdup(s); }
#define malloc(n)       fixture_alloc(n)
#define calloc(a, b)    fixture_alloc((size_t)(a) * (size_t)(b))
#define realloc(p, n)   fixture_realloc((p), (n))
#define strdup(s)       fixture_strdup(s)
#include "sys_semaphore.c"
#undef malloc
#undef calloc
#undef realloc
#undef strdup

/* ---- The controlled clock: microseconds. One tick is one microsecond. ---- */
static _Atomic unsigned long long g_now;
static atomic_int g_clock_reads;
static PPU_WAIT_THREAD_LOCAL unsigned long long t_offset;
unsigned long long sem_trace_test_now(void)
{
    atomic_fetch_add(&g_clock_reads, 1);
    return atomic_load(&g_now) + t_offset;
}

/* ---- Boundaries of the runtime outside sys_semaphore.c. ---- */
static void fail(const char* what)
{
    fprintf(stderr, "FAIL %s\n", what);
    fflush(stderr);
    exit(2);
}
void ps3_spu_job_complete_pending(void) {}
void ppu_thread_wait_begin(ppu_context* c, const char* kind, uint64_t a, uint64_t b)
{ (void)c; (void)kind; (void)a; (void)b; }
void ppu_thread_wait_end(ppu_context* c) { (void)c; }
void lbp_breadcrumb_dump(const char* tag) { (void)tag; fail("lbp_breadcrumb_dump"); }
void ppu_log_host_chain(const char* tag) { (void)tag; fail("ppu_log_host_chain"); }
/* The deadline of a timed wait on the controlled clock. */
int64_t lv2_usec_deadline(uint64_t usec) { return (int64_t)(sem_trace_test_now() + usec); }
int lv2_deadline_passed(int64_t deadline) { return (int64_t)sem_trace_test_now() >= deadline; }
uint8_t* vm_base = 0;                        /* no guest memory: the census is not called */

/* The profiler accessor of sys_ppu_thread.c (PPU_THREAD_MAX is 64 there): the
 * guest thread name of a slot. The slot of the main thread is FREE and has
 * no profiler stamp, as in a run without the thread state probe: the
 * accessor answers 0 there. Slot 10 is the AI thread. */
#define FIXTURE_SLOTS 64
static const char* const g_names[FIXTURE_SLOTS] = {
    0, 0, 0, 0, 0, 0, 0, 0, 0, "aithread"
};
int ppu_prof_snapshot(int idx, unsigned* tid, unsigned* cia, const char** name)
{
    if (idx < 0 || idx >= FIXTURE_SLOTS) return 0;
    *tid = (unsigned)(idx + 1);
    *cia = 0;
    *name = g_names[idx];
    return g_names[idx] != 0;
}

/* ---- Two guest threads: the waiter on semaphore 1, and the posters. ---- */
static ppu_context g_waiter;
static ppu_context g_poster;
static atomic_int g_step;      /* waits requested */
static atomic_int g_done;      /* waits returned */
static atomic_int g_stop;
static int64_t g_result[16];
static const char* g_log_path;

static void yield_cpu(void)
{
#ifdef _WIN32
    Sleep(0);
#else
    sched_yield();
#endif
}

static int real_ms(void)
{
#ifdef _WIN32
    return (int)GetTickCount();
#else
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (int)(t.tv_sec * 1000 + t.tv_nsec / 1000000);
#endif
}

#ifdef _WIN32
static DWORD WINAPI waiter_main(LPVOID unused)
#else
static void* waiter_main(void* unused)
#endif
{
    int n = 0;
    (void)unused;
    t_offset = 300ull;
    for (;;) {
        while (atomic_load(&g_step) <= n) {
            if (atomic_load(&g_stop)) return 0;
            yield_cpu();
        }
        g_result[n] = sys_semaphore_wait(&g_waiter);
        atomic_store(&g_done, n + 1);
        n++;
    }
}

static sys_semaphore_info* sem(unsigned id) { return &g_sys_semaphores[id - 1]; }

static int parked(unsigned id)
{
    int n;
#ifdef _WIN32
    EnterCriticalSection(&sem(id)->value_lock);
    n = sem(id)->waiters;
    LeaveCriticalSection(&sem(id)->value_lock);
#else
    pthread_mutex_lock(&sem(id)->mtx);
    n = sem(id)->waiters;
    pthread_mutex_unlock(&sem(id)->mtx);
#endif
    return n;
}

static void wait_parked(unsigned id)
{
    char text[96];
    int start = real_ms();
    while (!parked(id)) {
        if (real_ms() - start > 30000) {
            snprintf(text, sizeof text, "the waiter did not park on semaphore %u: step %d, returned %d, value %d",
                     id, atomic_load(&g_step), atomic_load(&g_done), sem(id)->value);
            fail(text);
        }
        yield_cpu();
    }
}

static void wait_returned(int n)
{
    int start = real_ms();
    while (atomic_load(&g_done) < n + 1) {
        if (real_ms() - start > 30000) fail("the waiter did not return");
        yield_cpu();
    }
    if (g_result[n] != CELL_OK) fail("the wait did not take a token");
}

static void create_sem(unsigned initial, unsigned max)
{
    memset(&g_poster, 0, sizeof g_poster);
    g_poster.gpr[5] = initial;
    g_poster.gpr[6] = max;
    if (sys_semaphore_create(&g_poster) != CELL_OK) fail("the semaphore was not created");
}

static void post(unsigned tid, unsigned id, int count)
{
    memset(&g_poster, 0, sizeof g_poster);
    g_poster.thread_id = tid;
    g_poster.gpr[3] = id;
    g_poster.gpr[4] = (uint64_t)(int64_t)count;
    if (sys_semaphore_post(&g_poster) != CELL_OK) fail("the post failed");
}

/* One blocking wait of the waiter: the waiter parks, the clock moves by `us`,
 * then `poster` posts one token to the semaphore. */
static void timed_wait(int n, unsigned long long us, unsigned poster, unsigned id)
{
    atomic_store(&g_step, n + 1);
    wait_parked(id);
    atomic_store(&g_now, atomic_load(&g_now) + us);
    post(poster, id, 1);
    wait_returned(n);
}

/* One timed wait of the waiter on semaphore 1: the waiter parks, the clock
 * moves past the deadline, and no thread posts. The wait returns ETIMEDOUT. */
static void timed_out_wait(int n, unsigned long long us)
{
    int start;
    atomic_store(&g_step, n + 1);
    wait_parked(1);
    atomic_store(&g_now, atomic_load(&g_now) + us);
    start = real_ms();
    while (atomic_load(&g_done) < n + 1) {
        if (real_ms() - start > 30000) fail("the timed wait did not return");
        yield_cpu();
    }
    if (g_result[n] != (int64_t)(int32_t)CELL_ETIMEDOUT) fail("the timed wait did not time out");
}

static int count_lines(const char* prefix)
{
    FILE* f;
    char line[512];
    int n = 0;
    size_t len = strlen(prefix);
    fflush(stderr);
    f = fopen(g_log_path, "rb");
    if (!f) fail("the trace log is missing");
    while (fgets(line, sizeof line, f))
        if (!strncmp(line, prefix, len)) n++;
    fclose(f);
    return n;
}

int main(int argc, char** argv)
{
    const char* mode = argc > 1 ? argv[1] : "";
    int on = !strcmp(mode, "on");
    int a0, c0, ok = 0, n, i;
#ifdef _WIN32
    HANDLE thread;
#else
    pthread_t thread;
#endif
    if (!on && strcmp(mode, "off")) fail("argument: on or off");
    g_log_path = argc > 2 ? argv[2] : "semaphore-wait-trace.log";
    if (!freopen(g_log_path, "wb", stderr)) fail("the trace log cannot be written");
    setvbuf(stderr, NULL, _IONBF, 0);
    atomic_store(&g_now, 5000000ull);

    memset(&g_waiter, 0, sizeof g_waiter);
    g_waiter.thread_id = 1;
    g_waiter.gpr[3] = 1;
    g_waiter.gpr[4] = 0;                        /* no timeout */
    create_sem(0, 100);
    if (!sem(1)->active || sem(1)->value != 0) fail("semaphore 1");

#ifdef _WIN32
    thread = CreateThread(NULL, 0, waiter_main, NULL, 0, NULL);
    if (!thread) fail("the waiter thread");
#else
    if (pthread_create(&thread, NULL, waiter_main, NULL)) fail("the waiter thread");
#endif
    a0 = atomic_load(&g_allocs);
    c0 = atomic_load(&g_clock_reads);

    if (!on) {
        /* Without the switch: one blocking wait and one post. */
        timed_wait(0, 2000, 10, 1);
    } else {
        create_sem(0, 10);                       /* 2: the second waiter row */
        create_sem(0, 10);                       /* 3: the post that ends a second */
        create_sem(0, 10);                       /* 4: posts without a wait */
        if (!sem(2)->active || !sem(3)->active || !sem(4)->active) fail("semaphores 2, 3 and 4");
        timed_wait(0, 500, 10, 1);              /* 0.5 ms: short */
        for (n = 1; n <= 5; n++)
            timed_wait(n, 2000, 10, 1);         /* five waits of 2 ms */
        post(11, 4, 1);                         /* a semaphore without a wait */
        if (count_lines("[semwait]") || count_lines("[sempost]"))
            fail("a line before the second ended");
        timed_wait(6, 300, 10, 1);              /* short, still in the first second */
        atomic_store(&g_now, 6100000ull);       /* the first second has ended */
        post(10, 1, 1);                         /* this post prints it */
        atomic_store(&g_step, 8);
        wait_returned(7);                       /* takes the token at once */
        timed_wait(8, 2000, 10, 1);             /* long, in the second second */
        g_waiter.gpr[4] = 50000;                /* a timed wait of 50 ms */
        timed_out_wait(9, 60000);               /* times out after 60 ms of the clock */
        /* The waiter is now guest tid 10 and waits without a timeout on semaphore 2. */
        g_waiter.thread_id = 10;
        g_waiter.gpr[3] = 2;
        g_waiter.gpr[4] = 0;
        atomic_store(&g_step, 11);              /* the release orders the three writes above */
        wait_parked(2);
        atomic_store(&g_now, atomic_load(&g_now) + 2000);
        post(11, 2, 1);
        wait_returned(10);
        /* Back as guest tid 1: one wait on semaphore 4. It takes the token of
         * the post of the first second and is short. */
        g_waiter.thread_id = 1;
        g_waiter.gpr[3] = 4;
        atomic_store(&g_step, 12);              /* the release orders the two writes above */
        wait_returned(11);
        post(11, 4, 1);                         /* the only post of this second to semaphore 4 */
        atomic_store(&g_now, 7200000ull);       /* the second second has ended */
        post(12, 3, 1);                         /* this post prints it; no line for it */
    }

    atomic_store(&g_stop, 1);
#ifdef _WIN32
    if (WaitForSingleObject(thread, 30000) != WAIT_OBJECT_0) fail("the waiter thread did not end");
    CloseHandle(thread);
#else
    if (pthread_join(thread, NULL)) fail("the waiter thread did not end");
#endif
    n = atomic_load(&g_done);                  /* the waits that returned */
    for (i = 0; i < 16; i++)
        ok += i < n && g_result[i] == CELL_OK;
    printf("RESULT allocs=%d clock_reads=%d ok=%d\n",
           atomic_load(&g_allocs) - a0, atomic_load(&g_clock_reads) - c0, ok);
    return 0;
}
'''


def audit(source):
    assert source.count('getenv("SEMAPHORE_WAIT_TRACE")') == 1, 'the source reads the switch once'
    assert len(READ_ONCE.findall(source)) == 1, 'the switch is read once into a static int'


def test_clock(header):
    text, now = CLOCK_NOW.subn(TEST_NOW, header)
    text, frequency = CLOCK_FREQUENCY.subn(TEST_FREQUENCY, text)
    assert now == 1 and frequency == 1, 'the header has the two clock functions'
    return text


def build(environment, work):
    """Compiles the fixture with the copy of sys_semaphore.c that is in `work`."""
    (work / 'fixture.c').write_text(FIXTURE)
    exe = work / 'fixture.exe'
    includes = ['-I' + str(path) for path in (work, *(VENDOR / part for part in INCLUDES))]
    if os.name == 'nt':
        command = [environment['MV_CLANG'], '/nologo', '/O2', '/clang:-Wno-everything', *includes,
                   str(work / 'fixture.c'), '/Fo' + str(work / 'fixture.obj'), '/Fe' + str(exe)]
    else:
        compiler = os.environ.get('CC') or shutil.which('cc')
        # lbp_hang_census has a variable for Windows only, and the allocation
        # wrappers are unused when the production text does not allocate.
        command = [compiler, '-std=gnu11', '-O2', '-Wall', '-Werror', '-Wno-unused-variable',
                   '-Wno-unused-function', *includes, '-o', str(exe), str(work / 'fixture.c'), '-pthread']
    result = subprocess.run(command, cwd=work, env=environment, capture_output=True, text=True,
                            errors='replace', timeout=300)
    assert result.returncode == 0, result.stdout + result.stderr
    return exe


def run(exe, work, mode, value, environment, label):
    """One run of the fixture. `value` is the text of the switch, or None when it is unset."""
    env = dict(environment)
    for name in (SWITCH, 'SEMTID', 'SEM_WAITDBG', 'PPU_WAIT_PROFILE'):
        env.pop(name, None)
    if value is not None:
        env[SWITCH] = value
    log = work / (label + '.log')
    result = subprocess.run([str(exe), mode, str(log)], cwd=work, capture_output=True, text=True,
                            env=env, timeout=120)
    lines = log.read_text(errors='replace').splitlines() if log.is_file() else []
    trace = [line for line in lines if line.startswith(('[semwait]', '[sempost]'))]
    return result, trace, [line for line in lines if line.startswith('FAIL')]


def verify(sources, header, environment, work):
    work.mkdir(parents=True)
    for name, text in sources.items():
        (work / name).write_text(text)
    (work / 'ppu_wait_profile.h').write_text(test_clock(header))
    exe = build(environment, work)
    for label, value in (('off', None), ('other-value', 'yes')):
        result, trace, fail = run(exe, work, 'off', value, environment, label)
        assert result.returncode == 0 and not fail, (label, result.returncode, result.stdout, fail)
        assert not trace, ('the default run writes no trace line', label, trace)
        assert result.stdout.strip() == 'RESULT allocs=0 clock_reads=0 ok=1', result.stdout
    result, trace, fail = run(exe, work, 'on', '1', environment, 'on')
    assert result.returncode == 0 and not fail, (result.returncode, result.stdout, fail)
    assert trace == EXPECTED, trace
    fields = dict(re.findall(r'(\w+)=(\d+)', result.stdout))
    assert fields == {'allocs': '0', 'clock_reads': fields.get('clock_reads'), 'ok': '11'}, result.stdout
    assert int(fields['clock_reads']) > 0, result.stdout


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--vendor', type=Path, default=VENDOR / 'runtime/syscalls',
                        help='directory of the production files (default: the tree)')
    args = parser.parse_args()
    sources = {name: (args.vendor / name).read_text() for name in COPIED}
    header = (args.vendor / 'ppu_wait_profile.h').read_text()
    environment = project.build_environment()
    # The fixture runs first: on a source without the trace it fails on the
    # missing lines, before the audit of the switch read.
    with tempfile.TemporaryDirectory(prefix='semaphore-wait-trace-') as directory:
        root = Path(directory)
        verify(sources, header, environment, root / 'actual')
        count = 0
        for name, old, new in MUTANTS:
            assert sources['sys_semaphore.c'].count(old) == 1, (name, old)
            try:
                verify(dict(sources, **{'sys_semaphore.c': sources['sys_semaphore.c'].replace(old, new, 1)}),
                       header, environment, root / name)
            except AssertionError:
                count += 1
            else:
                raise AssertionError('source mutant accepted: ' + name)
    audit(sources['sys_semaphore.c'])
    for name, old, new in AUDIT_MUTANTS:
        assert sources['sys_semaphore.c'].count(old) == 1, name
        try:
            audit(sources['sys_semaphore.c'].replace(old, new, 1))
        except AssertionError:
            pass
        else:
            raise AssertionError('audit mutant accepted: ' + name)
    print('PASS semaphore wait trace: off by default (no line, no allocation, no clock read); on: a wait of '
          '0.5 ms is short, a wait of 2 ms is long with its duration; last_post_tid is the poster; the wake '
          'lag is the time after the post; one line per second and (tid, semaphore); the counters start '
          'again each second; no post line without a wait. %d source mutants and %d audit mutant(s) killed'
          % (count, len(AUDIT_MUTANTS)))


if __name__ == '__main__':
    main()
