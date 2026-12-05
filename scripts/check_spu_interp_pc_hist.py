#!/usr/bin/env python3
"""Histogram of the interpreted guest pcs (SPU_INTERP_PC_HIST).

Checks the source rules of the production runtime, builds
scripts/fixtures/spu_interp_pc_hist.c with the production runtime, runs the
environment cases, and builds one mutant of the production sources for each
rule. A mutant is rejected when the build succeeds and one case then fails.
Source rules:
  - the step is counted once, inside the interpreter loop and before spu_step;
  - one entry is counted at the entry of the interpreter;
  - the histogram code does not allocate, and the table size is a constant of an enum.
Cases:
  - unit: the helpers of spu_interp_pc_hist.h: the masked index, the entry
    rows and the order of the most counted lines;
  - off: the switch off: the interpreter runs, no table has a step;
  - on: two interpreter runs: two step counts, two entries and one output line.
Mutants: the switch ignored, the index without its bound, the step counted
outside the loop, the most counted lines in no order.
One process per environment: the switch reads the environment once. Each
build uses a private copy of the runtime, so a mutant changes only that copy.
--sdk <dir> runs the check on another copy of the runtime (a staged carry)."""
import argparse, hashlib, json, os, re, shutil, subprocess, sys, time
from pathlib import Path
root=Path(__file__).resolve().parents[1]
ap=argparse.ArgumentParser();ap.add_argument('--output',type=Path);ap.add_argument('--mutants',action='store_true');ap.add_argument('--sdk',type=Path,default=root/'vendor/ps3recomp')
ap.add_argument('--only',nargs='*',help='build these variants only (names)');args=ap.parse_args()
out=(args.output or root/'temp/checks'/('spu-interp-pc-hist-'+str(time.time_ns()))).resolve();out.mkdir(parents=True,exist_ok=False)
fixture=root/'scripts/fixtures/spu_interp_pc_hist.c'
stubs=root/'scripts/fixtures/spu_interp_count_stubs.h'  # link-only boundaries that abort when reached
sdk=args.sdk.resolve()
sys.path.insert(0,str(sdk/'tools'))
if os.name=='nt':
    from project import build_environment
    os.environ.update(build_environment())
NAMES=['spu_channels.c','spu_drain.c','spu_lockstep.c','spu_coherency.c','spu_workload.c','spurs_policy.c','spurs_job.c','spu_tsp_weak.c','spu_vm_pagemap.c','spurs_policy_blob_weak.c','spu_interp.c','spu_float_simd.c','spu_task_lifecycle.c']
EXTRA=['runtime/platform/win32_compat.c','runtime/memory/guest_read_sync.c','runtime/diag/spu_execution_observer.c','runtime/diag/loadtime_trace.c','runtime/platform/thread_name.c','runtime/syscalls/spu_ea_alias.c']
INTERP='runtime/spu/spu_interp.c';HEAD='runtime/spu/spu_interp_pc_hist.h'
STEP='spu_pc_hist_step(s_pc_hist, ctx->pc);'
ON={'SPU_INTERP_PC_HIST':'1'}
# (name, file, before, after): the planted defects. One name can need more than one change.
MUTANTS=[
 ('switch-ignored',INTERP,'    if (!on) return NULL;','    if (0) return NULL;'),
 ('index-unbounded',HEAD,'    h->line[(pc & 0x3FFF0u) >> 4]++;','    h->line[pc >> 4]++;'),
 ('counted-outside-loop',INTERP,'            '+STEP+'\n',''),
 ('counted-outside-loop',INTERP,'    if (s_pc_hist) spu_pc_hist_enter(s_pc_hist, ctx->pc);',
  '    if (s_pc_hist) spu_pc_hist_enter(s_pc_hist, ctx->pc);\n    '+STEP),
 ('top-unordered',HEAD,'k > 0 && best[k - 1][1] < c;','k > 0 && 0;'),
]
def source_rules(sdk):
    """The rules that need no build. They read the production sources."""
    interp=(sdk/INTERP).read_bytes().decode().replace('\r\n','\n');head=(sdk/HEAD).read_bytes().decode().replace('\r\n','\n')
    start=interp.index('static uint32_t interp_run_until_impl(')
    body=interp[start:];loop=body[body.index('for (;;) {'):body.index('int _r = spu_step(ctx);')]
    assert loop.count('spu_pc_hist_step(')==1 and STEP in loop,'the step is not counted once inside the interpreter loop, before spu_step'
    assert body[:body.index('for (;;) {')].count('spu_pc_hist_enter(')==1,'one entry is not counted at the entry of the interpreter'
    hist=interp[interp.index('SPU_INTERP_PC_HIST=1'):start]
    for text,name in ((hist,INTERP),(head,HEAD)):
        assert not re.search(r'\b(malloc|calloc|realloc|free)\s*\(',text),f'{name}: the histogram allocates'
    assert re.search(r'enum\s*\{[^;]*SPU_PC_HIST_LINES[^;]*\};',head) and 'line[SPU_PC_HIST_LINES]' in head,f'{HEAD}: the table size is not a constant of an enum'
def stage(label,changes=()):
    """A copy of the runtime sources with the mutant applied."""
    src=out/label/'src'
    shutil.copytree(sdk,src,ignore=shutil.ignore_patterns('.git','__pycache__'))
    for rel,before,after in changes:
        path=src/rel;text=path.read_bytes().decode().replace('\r\n','\n')
        assert text.count(before)==1,f'{label}: {rel}: {text.count(before)} hits for {before[:40]!r}'
        path.write_bytes(text.replace(before,after).encode())
    return src
def build(src,label,changes):
    target=out/label;spu=src/'runtime/spu'
    compiler=os.environ.get('MV_CLANG') or shutil.which('clang-cl')
    assert compiler,'clang-cl plus the Visual Studio developer environment is required'
    identity=subprocess.run([compiler,'--version'],capture_output=True,text=True,timeout=10)
    assert identity.returncode==0,'compiler identification failed: '+identity.stderr
    shutil.copy2(stubs,target/stubs.name)
    sources=[fixture,*[spu/n for n in NAMES],*[src/n for n in EXTRA]]
    sources.append(spu/'spu_dispatch_mt.c')
    includes=[target,src/'include',spu,src/'runtime/platform',src/'runtime/syscalls']
    (target/'obj').mkdir(exist_ok=True)
    binary=target/'test.exe'
    if True:
        command=[compiler,'/nologo','/TC','/std:c17','/O1','/UNDEBUG','/MDd','/D_CRT_SECURE_NO_WARNINGS','/DSPU_INTERP_COUNT_STUBS=1',
                 *['/I'+str(p) for p in includes],*map(str,sources),'/Fo'+str(target/'obj')+os.sep,
                 '/Fe'+str(binary),'/link','Synchronization.lib']
    started=time.time()
    result=subprocess.run(command,capture_output=True,text=True,timeout=600)
    (target/'build.log').write_text(result.stdout+result.stderr)
    if result.returncode:print((result.stdout+result.stderr)[-4000:],flush=True)
    assert result.returncode==0,'compile failed: '+str(target/'build.log')
    return binary,{'label':label,'compiler':identity.stdout.splitlines()[0],'seconds':round(time.time()-started,1),
           'mutated_sha256':{rel:hashlib.sha256((src/rel).read_bytes()).hexdigest() for rel,_,_ in changes},
           'executable_sha256':hashlib.sha256(binary.read_bytes()).hexdigest()}
# mode, environment additions, the [spu-pchist] output that must come
CASES=[('unit',{},None),('off',{},'none'),('on',ON,'on')]
report={'fixture_sha256':hashlib.sha256(fixture.read_bytes()).hexdigest(),
        'stubs_sha256':hashlib.sha256(stubs.read_bytes()).hexdigest(),'production_sha256':{rel:hashlib.sha256((sdk/rel).read_bytes()).hexdigest() for rel in (INTERP,HEAD)},
        'checker_sha256':hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),'variants':[]}
def run(binary,mode,env_extra,expect):
    env={k:v for k,v in os.environ.items() if not k.startswith(('SPU_','SPURS_','YDKJ_','LBP_','GH3_'))}
    env.update(env_extra)
    result=subprocess.run([str(binary),mode],cwd=binary.parent,env=env,capture_output=True,text=True,timeout=60)
    lines=[k for k in result.stderr.splitlines() if k.startswith('[spu-pchist]')]
    ok=result.returncode==0 and 'PASS' in result.stdout
    if expect=='none':ok=ok and not lines
    elif expect=='on':
        pattern=r'\[spu-pchist\] (test|exit) tid=\d+ table=0 lines=2 top: 0x04000=8 0x04010=6 entries: 0x04000=2$'
        ok=ok and len(lines)==2 and all(re.search(pattern,k) for k in lines) and lines[1].startswith('[spu-pchist] exit ')
    return ok,{'mode':mode,'env':env_extra,'returncode':result.returncode,'ok':ok,'stdout':result.stdout,'stderr':result.stderr}
variants=[('production',())]
if args.mutants:
    names=list(dict.fromkeys(name for name,_,_,_ in MUTANTS))
    variants+=[(name,[(rel,before,after) for n,rel,before,after in MUTANTS if n==name]) for name in names]
if args.only:variants=[v for v in variants if v[0] in args.only]
source_rules(sdk)
for name,changes in variants:
    src=stage(name,changes)
    binary,entry=build(src,name,changes)
    report['variants'].append(entry)
    for mode,env_extra,expect in CASES:
        ok,result=run(binary,mode,env_extra,expect)
        entry.setdefault('runs',[]).append(result)
        if not changes:assert ok,(name,mode,env_extra,result['stdout'],result['stderr'])
        elif not ok:entry.setdefault('killed_by',[]).append(mode+str(env_extra))
        if changes:entry['killed']=bool(entry.get('killed_by'))
        print(('PASS ' if ok else 'FAIL ')+name+' '+mode+' '+str(env_extra),flush=True)
        (out/'result.json').write_text(json.dumps(report,indent=2))
    if changes:print(('KILLED ' if entry['killed'] else 'SURVIVED ')+name+' '+str(entry.get('killed_by')),flush=True)
mutants=[v for v in report['variants'] if v['mutated_sha256']]
assert all(v['killed'] for v in mutants),'a mutant survived'
print('PASS: %d source rules, %d environment cases; %d mutants rejected'%(5,sum(len(v.get('runs',[])) for v in report['variants']),len(mutants)))
print('Evidence: '+str(out/'result.json'))
