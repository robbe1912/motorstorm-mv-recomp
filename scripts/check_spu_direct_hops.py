#!/usr/bin/env python3
"""Jumps between lifted SPU blocks as tail calls (SPU_DIRECT_HOPS): the copies and the runtime.

Part 1, scripts/spu_direct_hops.py: the copy of a unit holds SPU_HOP for each jump with a known
target and is equal to the unit otherwise; the script refuses a unit that it does not understand.
Part 2, scripts/fixtures/spu_direct_hops.c with the production runtime: two blocks that jump to
each other. Each scenario runs with SPU_DIRECT_HOPS=0 and =1 and has the same result. With 1 the
jumps skip the drain loop, except for the jump that the loop must see: a pending interrupt, the
return address of a policy context, LS 0, an address outside the resident span, a dropped owner, a
saved interrupt state, code that follows single jumps. An option that watches the steps keeps all
jumps on the loop. Each mutant of the production sources must fail a scenario.
"""
import argparse, json, os, shutil, subprocess, sys, tempfile, time
from pathlib import Path
root=Path(__file__).resolve().parents[1]
sdk=root/'vendor/ps3recomp'
sys.path[:0]=[str(root/'scripts'),str(sdk/'tools')]
if os.name=='nt':
    from project import build_environment
    os.environ.update(build_environment())
import spu_direct_hops as copies
ap=argparse.ArgumentParser();ap.add_argument('--output',type=Path);ap.add_argument('--only',nargs='*',help='mutant names; `none` builds the production only');args=ap.parse_args()
out=(args.output or root/'temp/checks'/('spu-direct-hops-'+str(time.time_ns()))).resolve();out.mkdir(parents=True,exist_ok=False)

# ---- part 1
UNIT='''void u_spu_func_00004000(spu_context* ctx) {
        ctx->gpr[3] = spu_ai(ctx->gpr[3], 1);
        if (ctx->gpr[3]._u32[0] == 0) { ctx->pc = 0x4010; g_spu_trampoline_fn = u_spu_func_00004010; return; }
        ctx->pc = ctx->gpr[2]._u32[0]; g_spu_trampoline_fn = spu_indirect_branch; return;
    { ctx->pc = 0x4010; g_spu_trampoline_fn = u_spu_func_00004010; return; }
}
'''
WANT=UNIT.replace('ctx->pc = 0x4010; g_spu_trampoline_fn = u_spu_func_00004010; return;','SPU_HOP(ctx, 0x4010, u_spu_func_00004010);')
assert copies.convert(UNIT)==(WANT,2) and copies.restore(WANT)==UNIT
for bad in (UNIT.replace('0x4010; g_spu','0x4014; g_spu',1),UNIT.replace('u_spu_func_00004010; return','u_spu_func_00004010; (void)0; return',1)):
    try:copies.convert(bad)
    except ValueError:continue
    raise AssertionError('the script accepted a jump that it does not understand')
with tempfile.TemporaryDirectory() as folder:
    folder=Path(folder)
    for name in ('one','two','three'):
        (folder/name).mkdir();(folder/name/'spu_recomp.h').write_text('/* '+name+' */\n')
        (folder/name/'spu_recomp.c').write_text('int nothing;\n' if name=='three' else UNIT,newline='')
    def script(skip):
        return subprocess.run([sys.executable,str(root/'scripts/spu_direct_hops.py'),'--output',str(folder/'out'),'--report',str(folder/'out/report.txt'),'--skip='+skip,
                               *[str(folder/n/'spu_recomp.c') for n in ('one','two','three')]],capture_output=True,text=True)
    result=script('two');assert result.returncode==0,result.stderr
    rows=(folder/'out/report.txt').read_text().splitlines()
    assert [(Path(r.split('|')[0]).parent.name,r.split('|')[2]) for r in rows]==[('one','2')],rows
    copy=Path(rows[0].split('|')[1]);assert copy.read_text()==WANT and (copy.parent/'spu_recomp.h').read_text()=='/* one */\n'
    os.utime(copy,(1,1));assert script('two').returncode==0 and copy.stat().st_mtime==1,'an unchanged copy was written again'
    assert script('four').returncode!=0,'an unknown unit in --skip passed'
print('PASS    copies of the units',flush=True)

# ---- part 2
NAMES=['spu_channels.c','spu_drain.c','spu_lockstep.c','spu_coherency.c','spu_workload.c','spurs_policy.c','spurs_job.c','spu_tsp_weak.c','spu_vm_pagemap.c','spurs_policy_blob_weak.c','spu_interp.c','spu_float_simd.c','spu_task_lifecycle.c']
EXTRA=['runtime/platform/win32_compat.c','runtime/memory/guest_read_sync.c','runtime/diag/spu_execution_observer.c','runtime/diag/loadtime_trace.c','runtime/platform/thread_name.c','runtime/syscalls/spu_ea_alias.c']
fixture=root/'scripts/fixtures/spu_direct_hops.c'
HEADER='runtime/spu/spu_context.h';DRAIN='runtime/spu/spu_drain.c';CHANNELS='runtime/spu/spu_channels.c'
# name: (file, text of the production line, text of the mutant)
MUTANTS={
 'always-loop':(HEADER,'return pc - ctx->hop_lo < ctx->hop_len &&','return 0 &&'),
 'range-start-dropped':(HEADER,'return pc - ctx->hop_lo < ctx->hop_len &&','return pc < ctx->hop_lo + ctx->hop_len &&'),
 'range-end-dropped':(HEADER,'return pc - ctx->hop_lo < ctx->hop_len &&','return ctx->hop_len && pc >= ctx->hop_lo &&'),
 'interrupt-dropped':(HEADER,'ctx->drain_ret_pc != pc)) &&\n           !(ctx->int_enable && (ctx->event_status & ctx->event_mask));','ctx->drain_ret_pc != pc));'),
 'return-address-dropped':(HEADER,'(ctx->drain_ret_pc && ctx->drain_ret_pc != pc)','ctx->drain_ret_pc'),
 'missing-return-dropped':(HEADER,'(ctx->drain_ret_pc && ctx->drain_ret_pc != pc)','(ctx->drain_ret_pc != pc)'),
 'step-not-counted':(HEADER,'            ++(ctx)->steps;                                                  \\\n            SPU_HOP_TAIL','            SPU_HOP_TAIL'),
 'plain-call':(HEADER,'            SPU_HOP_TAIL return FN(ctx);                                     \\','            FN(ctx); return;                                                 \\'),
 'single-not-closed':(HEADER,'    ctx->hop_off = off;\n    ctx->hop_len = 0;','    ctx->hop_off = off;'),
 'single-not-kept':(DRAIN,'!s_direct_hops || ctx->hop_off ||','!s_direct_hops ||'),
 'option-ignored':(DRAIN,'s_direct_hops = e && atoi(e) != 0;','s_direct_hops = 1;'),
 'saved-not-closed':(DRAIN,'    ctx->irq_saved = 1;\n    spu_hops_close(ctx);','    ctx->irq_saved = 1;'),
 'saved-not-tested':(DRAIN,'ctx->irq_frame || ctx->irq_saved || !ctx->ls) return;','!ctx->ls) return;'),
 'watch-not-tested':(DRAIN,'SPU_ADM_PROBE | SPU_ADM_STOP |','SPU_ADM_PROBE |'),
 'job-trace-not-tested':(DRAIN,'        if (!(admission & (SPU_ADM_LAUNCH_JOB_STEPS | SPU_ADM_LAUNCH_QUIET_JOB))) return;\n',''),
 'policy-trace-not-tested':(DRAIN,'if (!owned || !(admission & SPU_ADM_LAUNCH_QUIET_POLICY)) return;','if (!owned) return;'),
 'overlap-accepted':(DRAIN,'base < ctx->resident_code[k].lsa + ctx->resident_code[k].size) return;','0) return;'),
 'ls0-in-range':(DRAIN,'        ctx->hop_lo = 4;\n','        ctx->hop_lo = 0;\n'),
 'job-stops-at-return':(DRAIN,'        ctx->hop_ret = 0;\n','        ctx->hop_ret = 1;\n'),
 'policy-return-not-set':(DRAIN,'        ctx->hop_ret = 1;\n','        ctx->hop_ret = 0;\n'),
 'policy-opened-as-job':(DRAIN,'    if (!ctx->policy_mode) spu_hop_range_take(ctx, 0);','    { int p = ctx->policy_mode; ctx->policy_mode = 0; spu_hop_range_take(ctx, 0); ctx->policy_mode = p; }'),
 'dropped-owner-stays-open':(CHANNELS,'            ctx->resident_code[slot].image_id = 0;\n            spu_hops_close(ctx);','            ctx->resident_code[slot].image_id = 0;'),
}
if os.name=='nt':MUTANTS['timing-not-tested']=(DRAIN,'    if (lt_enabled()) return;\n#endif\n    /* A run without','#endif\n    /* A run without')
def read(path):return path.read_bytes().decode().replace('\r\n','\n')
for name,(path,old,new) in MUTANTS.items():
    assert read(sdk/path).count(old)==1,'mutant text of %s occurs %d times in %s'%(name,read(sdk/path).count(old),path)

MODES=('policy','job','event','job-event','saved','job-saved','single','job-single','dropped','return','job-return','far','no-return','job-start')
RUNS=[(m,{'SPU_DIRECT_HOPS':'1'},1) for m in MODES]+[('overlap',{'SPU_DIRECT_HOPS':'1'},0)]
RUNS+=[(m,{'SPU_DIRECT_HOPS':'0'},0) for m in MODES]+[('policy',{},0),('job',{},0)]
# Options that watch each step: 'job' keeps its lifted code with each of them.
RUNS+=[('job',dict(SPU_DIRECT_HOPS='1',**{k:v}),0) for k,v in (('SPU_PCHIST','1'),('SPU_EXITTRACE','25'))]
RUNS+=[('policy',{'SPU_DIRECT_HOPS':'1','SPU_EXITTRACE':'25'},0)]
if os.name=='nt':RUNS+=[('job',{'SPU_DIRECT_HOPS':'1','SPU_INTERP_STATS':'1'},0)]

def stage(name):
    if name is None:return sdk
    base=out/('tree-'+name);shutil.copytree(sdk/'runtime',base/'runtime');shutil.copytree(sdk/'include',base/'include')
    path,old,new=MUTANTS[name];(base/path).write_bytes(read(base/path).replace(old,new).encode());return base

def build(source,label):
    # Without the sibling calls of the optimizer only musttail keeps the host stack flat.
    target=out/label;target.mkdir();spu=source/'runtime/spu'
    (target/'spu_native_owned_call.h').write_text('#define OWNED_POLICY_CALL (void)ctx\n#define OWNED_SUBJOB_TAIL (void)ctx\n')
    sources=[fixture,fixture.parent/'ppu_fm_window_off.c',*[spu/n for n in NAMES+['spu_dispatch_mt.c']],*[source/n for n in EXTRA]]
    includes=[target,source/'include',spu,source/'runtime/platform',sdk/'runtime/spu']
    if os.name=='nt':
        compiler=os.environ.get('MV_CLANG') or shutil.which('clang-cl');binary=target/'test.exe'
        assert compiler,'clang-cl plus the Visual Studio developer environment is required'
        command=[compiler,'/nologo','/TC','/std:c17','/O1','/clang:-fno-optimize-sibling-calls','/UNDEBUG','/MDd',*['/I'+str(p) for p in includes],*map(str,sources),'/Fo'+str(target)+os.sep,'/Fe'+str(binary),'/link','Synchronization.lib']
    else:
        compiler=os.environ.get('MV_CLANG') or shutil.which('clang');binary=target/'test'
        assert compiler,'clang is required: the tail calls need its musttail'
        command=[compiler,'-std=gnu17','-O1','-fno-optimize-sibling-calls','-mssse3','-UNDEBUG','-D_GNU_SOURCE','-w',*['-I'+str(p) for p in includes],*map(str,sources),'-o',str(binary),'-lpthread','-lm']
    result=subprocess.run(command,capture_output=True,text=True,timeout=600)
    (target/'build.log').write_text(result.stdout+result.stderr)
    if result.returncode:print('\n'.join([x for x in (result.stdout+result.stderr).splitlines() if 'error' in x.lower()][:12]),flush=True)
    assert result.returncode==0,'compile failed: '+str(target/'build.log')
    return binary

def variant(name):
    label=name or 'production';binary=build(stage(name),label);failed=[];log=[]
    for mode,extra,is_open in RUNS:
        env={k:v for k,v in os.environ.items() if not k.startswith(('SPU_','SPURS_','YDKJ_','LBP_','GH3_'))}
        env.update({'SPU_NATIVE_OWNED_JOBS':'1','SPU_INTERP_UNLIFTED':'1'},**extra)
        try:result=subprocess.run([str(binary),mode,str(is_open)],cwd=binary.parent,env=env,capture_output=True,text=True,timeout=60)
        except subprocess.TimeoutExpired:failed.append((mode,'timeout'));continue
        log.append({'mode':mode,'environment':extra,'returncode':result.returncode,'stdout':result.stdout,'stderr':result.stderr[-2000:]})
        if result.returncode or 'PASS '+mode not in result.stdout:
            why=[x for x in result.stderr.splitlines() if x.startswith('FAIL')]
            failed.append((mode,' '.join(f'{k}={v}' for k,v in extra.items()),why[0] if why else 'exit %d'%result.returncode))
        on='[spu] direct hops: first ' in result.stderr
        if is_open and not on and name is None:failed.append((mode,'no proof line'))
    (binary.parent/'runs.json').write_text(json.dumps(log,indent=1))
    print(('MUTANT  ' if name else 'PASS    ' if not failed else 'FAIL    ')+label+': %d runs, %d fail%s'%(len(RUNS),len(failed),': '+str(failed[0]) if failed else ''),flush=True)
    return failed

failed=variant(None);assert not failed,failed
names=[] if args.only==['none'] else (args.only or list(MUTANTS));survivors=[n for n in names if not variant(n)]
print('Mutants: %d, rejected: %d, survivors: %s'%(len(names),len(names)-len(survivors),survivors))
assert not survivors,'mutants accepted: '+', '.join(survivors)
