#!/usr/bin/env python3
"""spu_native_owned_observed (spu_channels.c) prints one line when
SPU_NATIVE_OWNED_JOBS=1 is set and an observation option keeps every SPU job
interpreted (#345). The check compiles the production spu_native_owned_enabled
and spu_native_owned_observed into a small harness, with and without
PS3_EXECUTION_OBSERVATION, and runs it under each set of options: the returned
value must not change, the line must name the cause and come once, and no line
may come when native-owned jobs are off or nothing is observed. Each mutant must
fail. Exit 1 on a failure."""
import datetime
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[1]
CHANNELS = ROOT / 'vendor/ps3recomp/runtime/spu/spu_channels.c'
OWNED = CHANNELS.with_name('spu_native_owned.h')
HELPERS = ('static inline int spu_owned_word_load(const int* word)',
           'static inline void spu_owned_word_store(int* word, int value)',
           'static inline int spu_owned_word_claim(int* word, int value)')
HEADS = ('int spu_native_owned_enabled(void)', 'int spu_native_owned_observed(void)')
LINE = '[spu] SPU_NATIVE_OWNED_JOBS=1 has no effect:'
CLAIM = 'spu_owned_word_claim(&g_spu_native_owned_observed, observed + 1)'
GATE = 'if (' + CLAIM + ' &&\n        observed && spu_native_owned_enabled())'
HARNESS = r'''#define _POSIX_C_SOURCE 200809L
#define _WIN32_WINNT 0x0602
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifdef _WIN32
#include <windows.h>
#include <intrin.h>
#else
#include <pthread.h>
#endif
static int g_spu_native_owned_mode, g_spu_native_owned_observed;
@HELPERS@
static int concurrent;
static _Thread_local int first_read = 1;
#ifdef _WIN32
static SYNCHRONIZATION_BARRIER barrier;
#else
static pthread_barrier_t barrier;
#endif
static int spu_owned_word_load(const int* word) {
    int value = spu_owned_word_load_raw(word);
    if (concurrent && word == &g_spu_native_owned_observed && first_read) {
        first_read = 0;
#ifdef _WIN32
        EnterSynchronizationBarrier(&barrier, 0);
#else
        pthread_barrier_wait(&barrier);
#endif
    }
    return value;
}
@PRODUCTION@
#ifdef _WIN32
static DWORD WINAPI worker(LPVOID arg)
#else
static void* worker(void* arg)
#endif
{
    unsigned* failed = arg;
    for (unsigned i = 0; i < 32; ++i)
        if (spu_native_owned_observed() != 1) *failed = 1;
    return 0;
}
int main(int argc, char** argv)
{
    if (argc == 2 && !strcmp(argv[1], "--concurrent")) {
        unsigned failed[8] = {0};
        concurrent = 1;
        g_spu_native_owned_mode = 2;
#ifdef _WIN32
        HANDLE threads[8];
        if (!InitializeSynchronizationBarrier(&barrier, 8, 0)) return 2;
        for (int i = 0; i < 8; ++i) {
            threads[i] = CreateThread(NULL, 0, worker, &failed[i], 0, NULL);
            if (!threads[i]) return 2;
        }
        if (WaitForMultipleObjects(8, threads, TRUE, INFINITE) != WAIT_OBJECT_0) return 2;
        for (int i = 0; i < 8; ++i) CloseHandle(threads[i]);
        DeleteSynchronizationBarrier(&barrier);
#else
        pthread_t threads[8];
        if (pthread_barrier_init(&barrier, NULL, 8)) return 2;
        for (int i = 0; i < 8; ++i)
            if (pthread_create(&threads[i], NULL, worker, &failed[i])) return 2;
        for (int i = 0; i < 8; ++i)
            if (pthread_join(threads[i], NULL)) return 2;
        pthread_barrier_destroy(&barrier);
#endif
        for (int i = 0; i < 8; ++i) if (failed[i]) return 1;
        puts("concurrent=1");
        return 0;
    }
    int first = spu_native_owned_observed();
    int second = spu_native_owned_observed();
    printf("observed=%d %d\n", first, second);
    return 0;
}
'''
# (observation compiled in, options set, observed value, text the line must
# hold or None for no line)
CASES = [
    (0, {}, 0, None),
    (0, {'SPU_NATIVE_OWNED_JOBS': '1'}, 0, None),
    (0, {'SPU_TRACE': '1'}, 1, None),
    (0, {'SPU_NATIVE_OWNED_JOBS': '0', 'SPU_TRACE': '1'}, 1, None),
    (0, {'SPU_NATIVE_OWNED_JOBS': '1', 'SPU_TRACE': '1'}, 1, 'SPU_TRACE keeps every SPU job interpreted'),
    (0, {'SPU_NATIVE_OWNED_JOBS': '1', 'SPU_LS_WATCH': '0x100'}, 1, 'SPU_LS_WATCH keeps'),
    (1, {}, 1, None),
    (1, {'SPU_NATIVE_OWNED_JOBS': '1'}, 1, 'job capture build'),
]
MUTANTS = [
    ('enabled-test-dropped', lambda f: f.replace(GATE, 'if (observed)')),
    ('notice-dropped', lambda f: f.replace(GATE, 'if (0)')),
    ('observed-lost', lambda f: f.replace('{ observed=1; if (!why) why=options[i]; }',
                                          '{ if (!why) why=options[i]; }')),
    ('cache-dropped', lambda f: f.replace('    return observed;',
        '    spu_owned_word_store(&g_spu_native_owned_observed, 0);\n    return observed;')),
    ('late-claim', lambda f: f.replace(GATE, 'if (observed && spu_native_owned_enabled())').replace(
        '    return observed;', '    (void)' + CLAIM + ';\n    return observed;')),
]


def read(path):
    return path.read_text(encoding='utf-8').replace('\r\n', '\n')


def function(text, head):
    """Text of the function that starts at `head`; braces in comments and
    literals do not count."""
    start = text.index(head)
    mask = re.sub(r'/\*.*?\*/|//[^\n]*|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'',
                  lambda m: ' ' * len(m.group(0)), text[start:], flags=re.S)
    depth = 0
    for at, ch in enumerate(mask):
        if ch == '{':
            depth += 1
        elif ch == '}' and depth:
            depth -= 1
            if not depth:
                return text[start:start + at + 1]
    raise SystemExit('FAIL source: unclosed function ' + head)


def toolchain():
    """clang-cl of the Windows build environment (MV_CLANG when set), else CC or cc."""
    if os.name == 'nt':
        env = os.environ.copy()
        if not env.get('MV_CLANG'):
            from project import build_environment
            env = build_environment()
        return env, env['MV_CLANG'], True
    env = os.environ.copy()
    cc = shutil.which(env.get('CC', 'cc'))
    if not cc:
        raise SystemExit('A C11 compiler is required')
    return env, cc, False


def run(args, env, timeout=120):
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=timeout, env=env)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(args, 124, '', 'FAIL timeout after %d s\n' % timeout)


def build_run(out, name, production, helpers, tool):
    """Build both observation settings of one variant and run every case.
    The state is 'pass', 'fail' or 'build'."""
    env, cc, windows = tool
    d = out / name
    d.mkdir()
    src = d / 'harness.c'
    src.write_text(HARNESS.replace('@PRODUCTION@', production).replace('@HELPERS@', helpers),
                   encoding='utf-8')
    exes = {}
    for observation in (0, 1):
        exe = d / ('harness%d%s' % (observation, '.exe' if os.name == 'nt' else ''))
        if windows:
            cmd = [cc, '/nologo', '/std:c17', '/TC', '/O2', '/D_CRT_SECURE_NO_WARNINGS',
                   '/DPS3_EXECUTION_OBSERVATION=%d' % observation, '/DPS3_ATOMIC_OBSERVATION=0',
                   str(src), '/Fo' + str(d) + os.sep, '/Fe' + str(exe)]
        else:
            cmd = [cc, '-std=c11', '-O2', '-pthread', '-DPS3_EXECUTION_OBSERVATION=%d' % observation,
                   '-DPS3_ATOMIC_OBSERVATION=0', str(src), '-o', str(exe)]
        build = run(cmd, env)
        (d / ('build%d.log' % observation)).write_text(build.stdout + build.stderr, encoding='utf-8')
        if build.returncode:
            return 'build', (build.stdout + build.stderr).strip()[-400:]
        exes[observation] = exe
    clean = {k: v for k, v in env.items() if not k.startswith(('SPU_', 'YDKJ_'))}
    fails = []
    for observation, options, observed, text in CASES:
        r = run([str(exes[observation])], {**clean, **options}, timeout=30)
        label = 'observation=%d %s' % (observation, ' '.join('%s=%s' % kv for kv in options.items()) or '(none)')
        lines = [l for l in r.stderr.splitlines() if LINE in l]
        if r.returncode or r.stdout.strip() != 'observed=%d %d' % (observed, observed):
            fails.append('%s: %r rc %d' % (label, r.stdout.strip(), r.returncode))
        elif text is None and lines:
            fails.append('%s: unexpected line %r' % (label, lines))
        elif text is not None and (len(lines) != 1 or text not in lines[0]):
            fails.append('%s: expected one line with %r, got %r' % (label, text, lines))
        else:
            print('ok', name, label)
    for observation in (0, 1):
        options = {'SPU_NATIVE_OWNED_JOBS': '1'}
        if not observation:
            options['SPU_TRACE'] = '1'
        r = run([str(exes[observation]), '--concurrent'], {**clean, **options}, timeout=15)
        lines = [line for line in r.stderr.splitlines() if LINE in line]
        if r.returncode or r.stdout.strip() != 'concurrent=1' or len(lines) != 1:
            fails.append('concurrent observation=%d: rc=%d, stdout=%r, notices=%d' %
                         (observation, r.returncode, r.stdout.strip(), len(lines)))
        else:
            print('ok', name, 'concurrent observation=%d: 8 workers, one notice' % observation)
    return ('pass' if not fails else 'fail'), '; '.join(fails)


def msvc_helpers(out, helpers, tool):
    env, cc, windows = tool
    if not windows:
        return True
    src = out / 'msvc-helpers.c'
    src.write_text('#include <windows.h>\n#include <intrin.h>\n#undef __clang__\n' + helpers + r'''
int main(void) {
    int word = 0;
    if (!spu_owned_word_claim(&word, 2)) return 1;
    if (spu_owned_word_claim(&word, 3)) return 1;
    if (spu_owned_word_load_raw(&word) != 2) return 1;
    spu_owned_word_store(&word, 4);
    return spu_owned_word_load_raw(&word) != 4;
}
''', encoding='utf-8')
    exe = out / 'msvc-helpers.exe'
    r = run([cc, '/nologo', '/std:c17', '/TC', '/O2', str(src),
             '/Fo' + str(out) + os.sep, '/Fe' + str(exe)], env)
    (out / 'msvc-helpers-build.log').write_text(r.stdout + r.stderr, encoding='utf-8')
    if r.returncode:
        print('FAIL MSVC helpers build', r.stdout, r.stderr)
        return False
    r = run([str(exe)], env)
    (out / 'msvc-helpers-run.log').write_text(r.stdout + r.stderr, encoding='utf-8')
    print('PASS' if not r.returncode else 'FAIL', 'MSVC intrinsic helpers')
    return r.returncode == 0


def main():
    tool = toolchain()
    channels = read(CHANNELS)
    production = '\n\n'.join(function(channels, h) for h in HEADS)
    helpers = '\n\n'.join(function(read(OWNED), h) for h in HELPERS).replace(
        'spu_owned_word_load(', 'spu_owned_word_load_raw(')
    if production.count(GATE) != 1 or production.count(LINE.split(' has')[0]) != 1:
        raise SystemExit('FAIL source: one notice in spu_native_owned_observed')
    out = ROOT / 'temp/checks' / ('spu-owned-observed-notice-' + datetime.datetime.now(
        datetime.timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ'))
    out.mkdir(parents=True)
    msvc_ok = msvc_helpers(out, helpers, tool)
    state, text = build_run(out, 'current', production, helpers, tool)
    ok = msvc_ok and state == 'pass'
    print(state.upper(), 'current', text[:600])
    rows = [dict(variant='current', state=state, reason=text[:600])]
    for name, mutate in MUTANTS:
        changed = mutate(production)
        if changed == production:
            print('FAIL mutant', name, 'anchor not found')
            rows.append(dict(variant=name, state='anchor', reason='not found'))
            ok = False
            continue
        state, text = build_run(out, name, changed, helpers, tool)
        caught = state == 'fail'
        print('mutant' if caught else 'FAIL mutant', name, 'caught' if caught else state, text[:300])
        rows.append(dict(variant=name, state=state, reason=text[:600]))
        ok = ok and caught
    (out / 'result.json').write_text(json.dumps(dict(game_inputs=False, results=rows), indent=2))
    print('Evidence:', out)
    if not ok:
        raise SystemExit(1)
    print('PASS: native-owned observation notice,', len(CASES), 'cases,', len(MUTANTS), 'mutants rejected')


if __name__ == '__main__':
    main()
