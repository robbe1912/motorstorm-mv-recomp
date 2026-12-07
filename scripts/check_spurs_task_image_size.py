#!/usr/bin/env python3
"""Execute the production task image size helpers of
vendor/ps3recomp/libs/spurs/cellSpurs.c with the production
spu_elf_image_size of vendor/ps3recomp/runtime/spu/spu_workload.c in
fixtures/spurs_task_image_size.c, and reject source mutants that return a
size without a measurement or read the trace switch more than once. Exit 1
on a failure."""
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[1]
VENDOR = ROOT / 'vendor/ps3recomp'
FIXTURE = ROOT / 'scripts/fixtures/spurs_task_image_size.c'
PLATFORM = VENDOR / 'runtime/platform'
HELPERS = VENDOR / 'libs/spurs/cellSpurs.c'
WORKLOAD = VENDOR / 'runtime/spu/spu_workload.c'
BLOCK = '/* SPURS_TASKSET_TRACE does not change while the game runs.'
HIT = ('    if (image == s_task_image &&\n'
       '        !memcmp(image, s_task_image_header, sizeof s_task_image_header) &&\n'
       '        !memcmp(image + s_task_image_at[0], s_task_image_tables[0], s_task_image_bytes[0]) &&\n'
       '        !memcmp(image + s_task_image_at[1], s_task_image_tables[1], s_task_image_bytes[1])) {\n')
RULE = ('    if (entry[0] < 0x14u || entry[1] < 0x18u) return size;\n'
        '    for (int t = 0; t < 2; t++)\n'
        '        if (bytes[t] > TASK_IMAGE_TABLE_MAX || (uint64_t)at[t] + bytes[t] > TASK_IMAGE_BYTES)\n'
        '            return size;\n')
# Each drops one guard; the fixture must fail on every one.
MUTANTS = [
    ('header-not-compared',
     HIT, HIT.replace('        !memcmp(image, s_task_image_header, sizeof s_task_image_header) &&\n', '')),
    ('program-headers-not-compared',
     HIT, HIT.replace('        !memcmp(image + s_task_image_at[0], s_task_image_tables[0], '
                      's_task_image_bytes[0]) &&\n', '        1 &&\n')),
    ('tables-not-compared', HIT, '    if (image == s_task_image) {\n'),
    ('kept-at-first-measurement',
     '    int twice = image == s_task_image_prev;\n', '    int twice = 1;\n'),
    ('table-limit-ignored',
     RULE, RULE.replace('bytes[t] > TASK_IMAGE_TABLE_MAX || ', '')),
    ('table-outside-limit-ignored',
     RULE, RULE.replace(' || (uint64_t)at[t] + bytes[t] > TASK_IMAGE_BYTES', '')),
    ('entry-size-rule-ignored',
     RULE, RULE.replace('entry[0] < 0x14u || entry[1] < 0x18u', '0')),
    ('trace-read-every-time', '    static int enabled = -1;\n', '    int enabled = -1;\n'),
    ('limit-changed',
     '    size_t size = spu_elf_image_size(image, TASK_IMAGE_BYTES);\n',
     '    size_t size = spu_elf_image_size(image, TASK_IMAGE_BYTES - 1u);\n'),
]
MODES = [([], {}), (['--trace-unset'], {}), (['--trace-set'], {'SPURS_TASKSET_TRACE': '1'}),
         (['--threads'], {})]


def read(path):
    return path.read_text(encoding='utf-8').replace('\r\n', '\n')


def run(args, env=None, timeout=120):
    """A run that does not end in time is a failure with the reason 'timeout'."""
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=timeout, env=env)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(args, 124, '', 'FAIL timeout after %d s\n' % timeout)


def toolchain():
    """The compiler and its environment: clang-cl of the Windows build
    environment, else CC or cc."""
    if os.name == 'nt':
        from project import build_environment
        env = build_environment()
        return env, env['MV_CLANG'], True
    env = os.environ.copy()
    cc = shutil.which(env.get('CC', 'cc'))
    if not cc:
        raise SystemExit('A C11 compiler is required')
    return env, cc, False


def command(tool, includes, src, exe):
    cc, windows = tool[1], tool[2]
    if windows:
        return ([cc, '/nologo', '/std:c17', '/TC', '/O2', '/UNDEBUG', '/D_CRT_SECURE_NO_WARNINGS']
                + ['/I' + str(p) for p in includes] + [str(src), '/Fe' + str(exe)])
    return ([cc, '-std=c11', '-D_GNU_SOURCE', '-O2', '-UNDEBUG', '-pthread']
            + ['-I' + str(p) for p in includes]
            + [str(src), str(PLATFORM / 'win32_compat.c'), '-o', str(exe)])


def function(text, head):
    """Text of the function whose line starts with `head`. Braces inside
    comments and literals do not count."""
    at = text.index(head)
    mask = re.sub(r'/\*.*?\*/|//[^\n]*|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'',
                  lambda m: ' ' * len(m.group(0)), text[at:], flags=re.S)
    end = mask.index('{')
    depth = 0
    for end, ch in enumerate(mask[end:], end):
        if ch == '{':
            depth += 1
        elif ch == '}':
            depth -= 1
            if not depth:
                return text[at:at + end + 1]
    raise SystemExit('FAIL source: no end of function ' + head)


def production():
    helpers, workload = read(HELPERS), read(WORKLOAD)
    block = helpers[helpers.index(BLOCK):]
    size = 'static size_t task_image_size(const uint8_t* image)'
    block = block[:block.index(size) + len(function(block, size))]
    loader = '\n\n'.join(function(workload, head) for head in (
        'static uint16_t rd_be16(const uint8_t* p)', 'static uint32_t rd_be32(const uint8_t* p)',
        'size_t spu_elf_image_size(const uint8_t* image, size_t max_avail)'))
    create = function(helpers, 's32 cellSpursCreateTask(CellSpursTaskset* taskset, CellSpursTaskId* taskId,')
    # The success log keeps its one-time read of the exact value "1"
    # (check_spurs_task_log.py); the argument dump reads through the helper.
    gate = re.search(r'if \(task_log < 0\) \{\s+const char\* trace = getenv\("SPURS_TASKSET_TRACE"\);', create)
    if create.count('if (taskset_trace_enabled()) {') != 1 or create.count('getenv(') != 1 or not gate:
        raise SystemExit('FAIL source: cellSpursCreateTask must read the trace switch through the helper')
    if create.count('size_t sz = task_image_size(host_elf);') != 1 or 'spu_elf_image_size(' in create:
        raise SystemExit('FAIL source: cellSpursCreateTask must take the image size from the helper')
    if helpers.count('getenv("SPURS_TASKSET_TRACE")') != 2 or block.count('#define TASK_IMAGE_BYTES 0x200000u') != 1:
        raise SystemExit('FAIL source: one read of the switch per cache and a 2 MiB limit')
    return block, loader


def first_errors(text):
    """The first compiler errors, or the last lines of a link failure."""
    lines = [l for l in text.splitlines() if l.strip()]
    hits = [l for l in lines if 'error' in l or 'undefined' in l or 'referenced' in l]
    return '\n'.join(l[:300] for l in (hits[:8] if len(hits) > 1 else lines[-10:]))

def build_run(out, name, block, loader, tool):
    """Build and run one variant in every mode, in its own folder. The state
    is 'pass', 'fail' (the fixture reports a failed case) or 'build' (the
    variant does not compile)."""
    d = out / name
    d.mkdir()
    env = tool[0]
    src, exe = d / 'check.c', d / ('check.exe' if os.name == 'nt' else 'check')
    src.write_text(FIXTURE.read_text(encoding='utf-8')
                   .replace('@WORKLOAD@', loader).replace('@PRODUCTION@', block), encoding='utf-8')
    build = run(command(tool, (PLATFORM,), src, exe), env=env, timeout=180)
    (d / 'build.log').write_text(build.stdout + build.stderr, encoding='utf-8')
    if build.returncode:
        return 'build', 'build failed: ' + first_errors(build.stderr + build.stdout)
    clean = {k: v for k, v in env.items() if not k.startswith('SPURS_')}
    fails, log = [], ''
    for args, extra in MODES:
        done = run([str(exe)] + args, env={**clean, **extra})
        log += ' '.join(args) + '\n' + done.stdout + done.stderr
        fails += [l for l in done.stderr.splitlines() if l.startswith('FAIL')]
        if done.returncode:
            fails.append(' '.join(args) + ': exit ' + str(done.returncode))
    (d / 'check.log').write_text(log, encoding='utf-8')
    return ('pass' if not fails else 'fail'), '; '.join(fails)


def main():
    tool = toolchain()
    text = FIXTURE.read_text(encoding='utf-8')
    if text.count('@WORKLOAD@') != 1 or text.count('@PRODUCTION@') != 1:
        raise SystemExit('FAIL source: the fixture must hold each placeholder once')
    block, loader = production()
    print('PASS source: cellSpursCreateTask reads the switch once and takes the kept size')
    out = ROOT / 'temp/checks' / ('spurs-task-image-size-' + datetime.datetime.now(
        datetime.timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ'))
    out.mkdir(parents=True)
    ok, rows = True, []
    state, why = build_run(out, 'current', block, loader, tool)
    ok = state == 'pass'
    print(state.upper() + ' current helpers: ' + why)
    rows.append(dict(variant='current', state=state, reason=why[:600]))
    for name, old, new in MUTANTS:
        if block.count(old) != 1:
            raise SystemExit('FAIL source: anchor of ' + name + ' found ' + str(block.count(old)))
        # A mutant is rejected when the fixture fails, not when it does not compile.
        state, why = build_run(out, name, block.replace(old, new), loader, tool)
        caught = state == 'fail'
        print(('PASS' if caught else 'FAIL') + ' mutant ' + name + ': ' +
              (('rejected: ' + why) if caught else (state + ': ' + why)))
        rows.append(dict(variant=name, state=state, reason=why[:600]))
        ok = ok and caught
    (out / 'result.json').write_text(json.dumps(dict(game_inputs=False, results=rows,
        sha256={str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in
                (FIXTURE, HELPERS, WORKLOAD)}), indent=2))
    print('Evidence:', out)
    if not ok:
        raise SystemExit(1)
    print('PASS: task image size and', len(MUTANTS), 'mutants rejected')


if __name__ == '__main__':
    main()
