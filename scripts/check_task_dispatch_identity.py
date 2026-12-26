"""Compile actual async dispatch functions with deterministic ownership interleaving."""
import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

from check_spu_task_fingerprint_memo import MEMO_START  # the memo block marker
from project import ROOT, build_environment

# The image of the memo case; the fixture fills it with the same formula.
TASK_IMAGE = bytes(((i * 37 + 19) & 255) for i in range(4096))


def mask(source):
    return re.sub(r'/\*.*?\*/|//[^\n]*|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'',
                  lambda m: ' ' * len(m.group()), source, flags=re.S)


def function(source, name, pattern=None):
    masked = mask(source)
    begin = re.search(pattern or ('^int ' + name + r'\s*\('), masked, re.M)
    if not begin:
        raise ValueError('Missing definition: ' + name)
    brace = masked.index('{', begin.start())
    depth, end = 1, brace + 1
    while depth:
        depth += (masked[end] == '{') - (masked[end] == '}')
        end += 1
    return source[begin.start():end]


def fnv1a64(data):
    """Independent oracle: FNV-1a 64, the runtime basis and prime."""
    value = 1469598103934665603
    for byte in data:
        value = ((value ^ byte) * 1099511628211) & ((1 << 64) - 1)
    return value


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--source', type=Path, default=ROOT/'vendor/ps3recomp')
    ap.add_argument('--fixture', type=Path, default=ROOT/'src/task_dispatch_identity_check.c')
    ap.add_argument('--baseline', help='Git revision of the actual dispatcher to compile')
    ap.add_argument('--expect-failure', action='store_true')
    args = ap.parse_args()
    repo = args.source.resolve()
    raw = (subprocess.run(['git', '-C', str(repo), 'show',
                         args.baseline + ':./runtime/spu/spu_workload.c'],
                         check=True, stdout=subprocess.PIPE).stdout if args.baseline else
           (repo/'runtime/spu/spu_workload.c').read_bytes())
    source = raw.decode('utf-8')
    async_body = function(source, 'spu_workload_dispatch_async')
    explicit = bool(re.search(r'^int spu_workload_dispatch_task\s*\(', source, re.M))
    bodies = (function(source, 'spu_workload_dispatch_task') + '\n' if explicit else '') + async_body
    lifecycle = bool(re.search(r'^int spu_workload_dispatch_owned\s*\(', source, re.M))
    if lifecycle: bodies = function(source, 'spu_workload_dispatch_owned') + '\n' + bodies
    # The owned dispatcher calls the real task-image fingerprint owner, which lives in
    # the same production file outside the dispatcher bodies. Link its real definition:
    # the FNV helper plus the memo block (memo_now_us, bins, counters and
    # spu_workload_fingerprint_task). The fixture keeps its own fingerprint stub, so
    # the memo-off path still runs the published-identity interleaving.
    memo = ''
    if re.search(r'^uint64_t spu_workload_fingerprint_task\s*\(', source, re.M):
        if not lifecycle:
            raise ValueError('Task fingerprint owner has no dispatcher caller')
        begin = source.index(MEMO_START)
        end = source.index('int spu_workload_dispatch_owned(', begin)
        memo = (function(source, 'spu_workload_fingerprint_raw',
                          r'^static uint64_t spu_workload_fingerprint_raw\s*\(') + '\n' +
                source[begin:end])
    end = source.index('} spu_async_job;') + len('} spu_async_job;')
    begin = source.rfind('typedef struct {', 0, end)
    if begin < 0:
        raise ValueError('Actual async job type changed')
    job_begin, job_end = begin, end
    fixture = args.fixture.read_text(encoding='utf-8')
    if (repo/'runtime/platform/thread_name.h').exists():
        fixture = '#include "thread_name.h"\n' + fixture
    if memo and '/* ACTUAL_FINGERPRINT_OWNER */' not in fixture:
        raise ValueError('Fixture lost the task fingerprint owner slot')
    compiled = (fixture.replace('/* ACTUAL_JOB_TYPE */', source[job_begin:job_end])
                     .replace('/* ACTUAL_FINGERPRINT_OWNER */', memo)
                     .replace('/* ACTUAL_DISPATCH_APIS */', bodies))
    out = ROOT/'temp/checks'/datetime.datetime.now(datetime.timezone.utc).strftime('task-identity-%Y%m%dT%H%M%S.%fZ')
    out.mkdir(parents=True)
    unit = out/'fixture.c'
    unit.write_text(compiled, encoding='utf-8')   # a cp1252 default would mangle a UTF-8 comment
    env = build_environment()
    definitions = []
    if explicit:
        definitions.append('EXPLICIT_TASK_API')
    if lifecycle: definitions.append('LIFECYCLE_API')
    if 'task_arg' in async_body.split('{', 1)[0]:
        definitions.append('ASYNC_HAS_ARGUMENT')
    if 'pool_item' in source[job_begin:job_end]:
        definitions.append('POOL_API')   # PS3RECOMP_SPU_TASK_POOL: cases run with the pool off and on
    if memo:
        definitions.append('TASK_MEMO_API')   # real fingerprint owner in the link set
    includes = [repo/'runtime/spu', repo/'runtime/platform', repo/'tests']
    if os.name == 'nt':
        exe = out/'fixture.exe'
        compiler = env['MV_CLANG']
        command = [compiler, '/nologo', '/TC', '/O1', '/D_CRT_SECURE_NO_WARNINGS']
        command += ['/D'+d for d in definitions] + ['/I'+str(p) for p in includes]
        command += ['/Fe'+str(exe), str(unit)]
    else:
        exe = out/'fixture'
        command = [os.environ.get('CC', 'cc'), '-std=gnu17', '-D_GNU_SOURCE', '-O1', '-pthread']
        command += ['-D'+d for d in definitions] + ['-I'+str(p) for p in includes]
        command += [str(unit), '-o', str(exe)]
    build = subprocess.run(command, cwd=out, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=120)
    (out/'build.log').write_bytes(build.stdout)
    if build.returncode:
        print(build.stdout.decode(errors='replace')[-5000:]); raise SystemExit(build.returncode)
    # The two runs pick the fingerprint path by its own switch, off by default.
    identity = subprocess.run([str(exe)], cwd=out, env=dict(env, SPU_TASK_FINGERPRINT_MEMO='0'),
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30)
    memo_run = None
    wrong = None
    if memo:
        memo_run = subprocess.run([str(exe), str(fnv1a64(TASK_IMAGE))], cwd=out,
                                  env=dict(env, SPU_TASK_FINGERPRINT_MEMO='1'),
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30)
        # Negative control: the fixture rejects an identity that differs from the
        # oracle it is given, so the memo case cannot pass by agreeing with itself.
        wrong = subprocess.run([str(exe), str(fnv1a64(TASK_IMAGE) + 1)], cwd=out,
                               env=dict(env, SPU_TASK_FINGERPRINT_MEMO='1'),
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30)
    run = subprocess.CompletedProcess([str(exe)], (identity.returncode or
                              (memo_run.returncode if memo_run else 0)),
                              identity.stdout + (memo_run.stdout if memo_run else b''))
    (out/'run.log').write_bytes(run.stdout)
    (out/'result.json').write_text(json.dumps(dict(source_sha256=hashlib.sha256(raw).hexdigest(),
        fixture_sha256=hashlib.sha256(args.fixture.read_bytes()).hexdigest(),
        exe_sha256=hashlib.sha256(exe.read_bytes()).hexdigest(), command=command,
        returncode=run.returncode, explicit_api=explicit, baseline=args.baseline,
        scope='Complete dispatch APIs and the real task fingerprint owner; fingerprint interleaving and spawn adapters, no real threads or guest execution.'), indent=2),
        encoding='utf-8')
    print('\n'.join(line for line in run.stdout.decode(errors='replace').splitlines()
                    if line.startswith(('FAIL', 'task identity fixture'))))
    print('Evidence:', out)
    if args.expect_failure:
        if run.returncode != 1 or b'FAIL explicit identity' not in run.stdout or b'FAIL generic dispatch' not in run.stdout:
            raise SystemExit('Expected both actual ownership regressions')
    elif run.returncode:
        raise SystemExit(run.returncode)
    if memo_run is not None and b'task memo fixture failures=0' not in memo_run.stdout:
        raise SystemExit('Real task fingerprint owner not verified')
    if wrong is not None and (wrong.returncode != 1 or b'FAIL memo identity' not in wrong.stdout):
        raise SystemExit('Wrong task image identity was not rejected')


if __name__ == '__main__':
    main()
