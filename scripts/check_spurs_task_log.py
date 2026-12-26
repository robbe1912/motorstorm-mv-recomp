"""Check that cellSpursCreateTask success logging is opt-in and cached.

Compiles the production cellSpursCreateTask body from cellSpurs.c with the
production taskset layout builder and task lifecycle unit, plus an authored
fixture with stubbed SPU dispatch. No game input or SPU execution is used.
"""
import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

from project import ROOT, build_environment

SUCCESS_PREFIX = '[cellSpurs] CreateTask('

FIXTURE = r'''
#include "cellSpurs.h"
#include "spu_workload.h"
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

_Alignas(128) static uint8_t guest_mem[0x40000];
uint8_t *vm_base = guest_mem;
uint32_t sysmem_spu_alias_fixup(uint32_t a) { if (a >= 0x40000) abort(); return a; }
volatile int g_spu_coh_armed;
int g_resv_store_active;
uint32_t g_ww_lo, g_ww_hi;
void ppu_resv_break_store(uint64_t a) { (void)a; abort(); }
void ps3_ww_report_inline(uint32_t a, uint64_t v, int n) { (void)a; (void)v; (void)n; abort(); }
volatile unsigned char vm_read_sync_pages[1u << 20];
volatile uint32_t vm_read_sync_any;
void vm_read_sync_dispatch(uint32_t a, uint32_t n) { (void)a; (void)n; abort(); }
void vm_write_sync_dispatch(uint32_t a, uint32_t n) { (void)a; (void)n; abort(); }
int spu_coh_is_reserved(uint32_t a) { (void)a; return 0; }
void spu_lockline_lock(void) {}
void spu_lockline_unlock(void) {}
void spu_coh_notify_write(uint32_t a) { (void)a; }
extern uint32_t g_ydkj_real_taskset_ea;

#define TS     0x10000u
#define ELF_EA 0x20000u
#define TID_EA 0x04000u
#define ARG_EA 0x04100u
#define LSP_EA 0x04200u

static unsigned dispatches;

size_t spu_elf_image_size(const uint8_t *p, size_t n) {
    if (p != vm_base + ELF_EA || n < 64) abort();
    return 64;
}

int spu_workload_dispatch_owned(const uint8_t *p, uint32_t n, uint32_t a,
                                const uint32_t *arg, const spu_task_owner *owner) {
    if (!owner || !owner->generation || !owner->dispatch) abort();
    if (owner->taskset_ea != TS || owner->taskid != dispatches) abort();
    if (p != vm_base + ELF_EA || n != 64 || a != 0 || arg != NULL) abort();
    dispatches++;
    return 1;
}

static void put_be32(uint32_t ea, uint32_t v) {
    vm_base[ea + 0] = (uint8_t)(v >> 24);
    vm_base[ea + 1] = (uint8_t)(v >> 16);
    vm_base[ea + 2] = (uint8_t)(v >> 8);
    vm_base[ea + 3] = (uint8_t)(v);
}

static void prepare(void) {
    memset(guest_mem, 0, sizeof guest_mem);
    g_ydkj_real_taskset_ea = TS;
    put_be32(ARG_EA +  0, 0x00001111u);
    put_be32(ARG_EA +  4, 0x00002222u);
    put_be32(ARG_EA +  8, 0x00003333u);
    put_be32(ARG_EA + 12, 0x00004444u);
    put_be32(LSP_EA +  0, 1u);
    put_be32(LSP_EA +  4, 2u);
    put_be32(LSP_EA +  8, 3u);
    put_be32(LSP_EA + 12, 4u);
}

static void set_trace_env(const char *val) {
#ifdef _WIN32
    if (_putenv_s("SPURS_TASKSET_TRACE", val ? val : "") != 0) abort();
#else
    if (val) {
        if (setenv("SPURS_TASKSET_TRACE", val, 1) != 0) abort();
    } else {
        if (unsetenv("SPURS_TASKSET_TRACE") != 0) abort();
    }
#endif
}

static int create_one(uint32_t expected_slot) {
    CellSpursTaskset *handle = (CellSpursTaskset *)(uintptr_t)TS;
    s32 rc = cellSpursCreateTask(handle, (CellSpursTaskId *)(uintptr_t)TID_EA,
                                 (void *)(uintptr_t)ELF_EA, NULL, 0, LSP_EA, ARG_EA);
    if (rc != CELL_OK) {
        fprintf(stderr, "FAIL create: rc=0x%08X\n", (uint32_t)rc);
        return 1;
    }
    uint32_t got_id = ((uint32_t)vm_base[TID_EA] << 24) |
                      ((uint32_t)vm_base[TID_EA + 1] << 16) |
                      ((uint32_t)vm_base[TID_EA + 2] << 8) |
                      (uint32_t)vm_base[TID_EA + 3];
    uint8_t bit = (uint8_t)(0x80u >> expected_slot);
    if (got_id != expected_slot || dispatches != expected_slot + 1u ||
        !(vm_base[TS + 0x10] & bit) || !(vm_base[TS + 0x30] & bit)) {
        fprintf(stderr, "FAIL guest state: slot=%u got=%u dispatches=%u\n",
                expected_slot, got_id, dispatches);
        return 1;
    }
    return 0;
}

int main(int argc, char **argv) {
    if (argc < 2) {
        fprintf(stderr, "usage: fixture <create|cache-off|cache-on|errors>\n");
        return 2;
    }
    int rc = 2;
    if (strcmp(argv[1], "create") == 0) {
        prepare();
        rc = create_one(0);
    } else if (strcmp(argv[1], "cache-off") == 0) {
        prepare();
        rc = create_one(0);
        if (rc == 0) {
            set_trace_env("1");
            rc = create_one(1);
        }
    } else if (strcmp(argv[1], "cache-on") == 0) {
        prepare();
        rc = create_one(0);
        if (rc == 0) {
            set_trace_env(NULL);
            rc = create_one(1);
        }
    } else if (strcmp(argv[1], "errors") == 0) {
        prepare();
        CellSpursTaskset *handle = (CellSpursTaskset *)(uintptr_t)TS;
        rc = 0;
        if (cellSpursCreateTask(NULL, NULL, (void *)(uintptr_t)ELF_EA, NULL, 0, 0, 0)
                != CELL_SPURS_TASK_ERROR_NULL_POINTER) {
            fprintf(stderr, "FAIL null taskset rc\n");
            rc = 1;
        }
        g_ydkj_real_taskset_ea = 0;
        if (cellSpursCreateTask(handle, NULL, (void *)(uintptr_t)ELF_EA, NULL, 0, 0, 0)
                != CELL_SPURS_TASK_ERROR_STAT) {
            fprintf(stderr, "FAIL no-init rc\n");
            rc = 1;
        }
        g_ydkj_real_taskset_ea = TS;
        memset(vm_base + TS + 0x30, 0xFF, 16);
        if (cellSpursCreateTask(handle, NULL, (void *)(uintptr_t)ELF_EA, NULL, 0, 0, 0)
                != CELL_SPURS_TASK_ERROR_NOMEM) {
            fprintf(stderr, "FAIL full taskset rc\n");
            rc = 1;
        }
        if (dispatches != 0) {
            fprintf(stderr, "FAIL error path dispatched %u\n", dispatches);
            rc = 1;
        }
    }
    fflush(stdout);
    fflush(stderr);
    return rc;
}
'''

MUTANTS = {
    'gate-removed': ('if (log_task == 1)', 'if (1)'),
    'gate-inverted': ('if (log_task == 1)', 'if (log_task != 1)'),
    'cache-never-set': ('task_log = (trace && strcmp(trace, "1") == 0) ? 1 : 0;', '(void)trace;'),
    'cache-not-static': ('static int task_log = -1;', 'int task_log = -1;'),
    'exact-value-ignored': ('trace && strcmp(trace, "1") == 0', 'trace != NULL'),
}


def extract_create_task(source):
    source = source.replace('\r\n', '\n')
    masked = re.sub(r'/\*.*?\*/|//[^\n]*|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'',
                    lambda m: ' ' * len(m.group()), source, flags=re.S)
    match = re.search(r'^s32 cellSpursCreateTask\s*\(', masked, flags=re.M)
    if not match:
        raise ValueError('Missing cellSpursCreateTask definition')
    brace = masked.index('{', match.start())
    depth, end = 1, brace + 1
    while depth:
        depth += (masked[end] == '{') - (masked[end] == '}')
        end += 1
    body = source[match.start():end]
    type_end = source.index('} SpursTask;') + len('} SpursTask;')
    type_begin = source.rfind('typedef struct {', 0, type_end)
    globals_ = '\n'.join(re.findall(r'^static [^\n]*(?:s_tasks\[|s_next_task_id)[^\n]*;',
                                    source, flags=re.M))
    if type_begin < 0 or globals_.count('s_tasks[') != 1 or globals_.count('s_next_task_id') != 1:
        raise ValueError('CreateTask dependency declarations changed; review extraction')
    prefix = source[:source.index('/* ---------------------------------------------------------------------------')]
    return prefix + '\n' + source[type_begin:type_end] + '\n' + globals_ + '\n' + body + '\n'


def compile_fixture(target, repo, api_text, env):
    target.mkdir(parents=True, exist_ok=True)
    fixture = target / 'fixture.c'
    api = target / 'affected_api.c'
    fixture.write_text(FIXTURE, encoding='utf-8')
    api.write_text(api_text, encoding='utf-8')
    inputs = [fixture, api, repo / 'libs/spurs/spurs_taskset.c',
              repo / 'runtime/spu/spu_task_lifecycle.c']
    includes = [repo / 'include', repo / 'libs/spurs', repo / 'runtime/spu',
                repo / 'runtime/platform']
    if os.name == 'nt':
        exe = target / 'fixture.exe'
        command = [env['MV_CLANG'], '/nologo', '/TC', '/std:c17', '/O1', '/UNDEBUG',
                   '/D_CRT_SECURE_NO_WARNINGS', *('/I' + str(p) for p in includes),
                   '/Fe' + str(exe), '/Fo' + str(target) + os.sep, *map(str, inputs)]
    else:
        exe = target / 'fixture'
        compiler = shutil.which(os.environ.get('CC', 'cc'))
        if not compiler:
            raise SystemExit('C compiler required')
        command = [compiler, '-std=gnu17', '-D_GNU_SOURCE', '-O1', '-UNDEBUG', '-pthread',
                   *('-I' + str(p) for p in includes), *map(str, inputs), '-o', str(exe)]
    build = subprocess.run(command, cwd=target, env=env, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, text=True, timeout=120)
    (target / 'build.log').write_text(build.stdout, encoding='utf-8')
    return exe, build.returncode, build.stdout


def run_mode(exe, mode, trace_value, base_env):
    env = {k: v for k, v in base_env.items() if k != 'SPURS_TASKSET_TRACE'}
    if trace_value is not None:
        env['SPURS_TASKSET_TRACE'] = trace_value
    result = subprocess.run([str(exe), mode], cwd=exe.parent, env=env,
                            capture_output=True, text=True, timeout=30)
    return dict(returncode=result.returncode, stdout=result.stdout, stderr=result.stderr)


def check_binary(exe, base_env):
    failures = []
    cases = {}
    for label, value in [('unset', None), ('zero', '0'), ('empty', ''), ('two', '2')]:
        r = run_mode(exe, 'create', value, base_env)
        cases['create-' + label] = r
        if r['returncode'] != 0 or SUCCESS_PREFIX in r['stdout']:
            failures.append(f'create-{label}: rc={r["returncode"]} stdout={r["stdout"]!r}')
    r = run_mode(exe, 'create', '1', base_env)
    cases['create-one'] = r
    lines = [line for line in r['stdout'].splitlines() if SUCCESS_PREFIX in line]
    if (r['returncode'] != 0 or len(lines) != 1 or
            '[cellSpurs] CreateTask(id=0, ' not in lines[0] or
            'arg=00001111 00002222 00003333 00004444' not in lines[0] or
            'lsp=00000001 00000002 00000003 00000004' not in lines[0]):
        failures.append(f'create-one: rc={r["returncode"]} stdout={r["stdout"]!r}')
    r = run_mode(exe, 'cache-off', None, base_env)
    cases['cache-off'] = r
    if r['returncode'] != 0 or SUCCESS_PREFIX in r['stdout']:
        failures.append(f'cache-off: rc={r["returncode"]} stdout={r["stdout"]!r}')
    r = run_mode(exe, 'cache-on', '1', base_env)
    cases['cache-on'] = r
    lines = [line for line in r['stdout'].splitlines() if SUCCESS_PREFIX in line]
    if (r['returncode'] != 0 or len(lines) != 2 or
            '[cellSpurs] CreateTask(id=0, ' not in lines[0] or
            '[cellSpurs] CreateTask(id=1, ' not in lines[1]):
        failures.append(f'cache-on: rc={r["returncode"]} stdout={r["stdout"]!r}')
    r = run_mode(exe, 'errors', None, base_env)
    cases['errors'] = r
    expected_errors = (
        '[cellSpurs] CreateTask REJECT null taskset (elf=0x00020000)',
        '[cellSpurs] CreateTask REJECT no-init (taskset=0x00010000 elf=0x00020000)',
        '[cellSpurs] CreateTask: taskset 0x00010000 has no free task id (all 128 enabled)',
    )
    if (r['returncode'] != 0 or SUCCESS_PREFIX in r['stdout'] or
            any(msg not in r['stderr'] for msg in expected_errors)):
        failures.append(f'errors: rc={r["returncode"]} stdout={r["stdout"]!r} stderr={r["stderr"]!r}')
    return failures, cases


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--source', type=Path, default=ROOT / 'vendor/ps3recomp')
    args = ap.parse_args()
    repo = args.source.resolve()
    source_path = repo / 'libs/spurs/cellSpurs.c'
    source_bytes = source_path.read_bytes()
    api_text = extract_create_task(source_bytes.decode('utf-8'))
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ')
    out = ROOT / 'temp/checks' / ('spurs-task-log-' + stamp)
    out.mkdir(parents=True)
    env = build_environment()
    report = dict(game_inputs=False, source=str(source_path),
                  source_sha256=hashlib.sha256(source_bytes).hexdigest(),
                  mutants={})
    exe, rc, log = compile_fixture(out / 'production', repo, api_text, env)
    if rc != 0:
        print(log[-4000:])
        raise SystemExit(f'production build failed: {rc}')
    failures, cases = check_binary(exe, env)
    report['production'] = dict(failures=failures, cases=cases)
    ok = not failures
    if ok:
        print('PASS production task-create log gate (default silent, opt-in prints, cached, errors intact)')
    else:
        print('FAIL production:', '; '.join(failures))
    for name, (old, new) in MUTANTS.items():
        if api_text.count(old) != 1:
            raise SystemExit(f'mutant {name} anchor count is {api_text.count(old)}, expected 1')
        mexe, mrc, mlog = compile_fixture(out / ('mutant-' + name), repo,
                                          api_text.replace(old, new, 1), env)
        if mrc != 0:
            print(f'mutant {name}: BUILD FAILED')
            report['mutants'][name] = dict(killed=False, build=mrc, log=mlog[-2000:])
            ok = False
            continue
        mfail, _ = check_binary(mexe, env)
        killed = bool(mfail)
        report['mutants'][name] = dict(killed=killed, failures=mfail)
        print(f'mutant {name}: {"killed" if killed else "SURVIVED"}')
        ok &= killed
    (out / 'result.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print('PASS' if ok else 'FAIL', out)
    return 0 if ok else 1


if __name__ == '__main__':
    raise SystemExit(main())
