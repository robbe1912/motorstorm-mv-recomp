#!/usr/bin/env python3
"""Build the actual interpreter and authored leaf tests; reject unsafe mutants."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

root = Path(__file__).resolve().parents[1]
spu = root / 'vendor/ps3recomp/runtime/spu'
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--compiler', default=os.environ.get('MV_CLANG') or os.environ.get('CC') or shutil.which('clang-cl' if os.name=='nt' else 'cc'))
args = parser.parse_args()
assert args.compiler, 'Set CC or --compiler'
out = root / 'build/self-tests/native-leaf-dispatch'
out.mkdir(parents=True, exist_ok=True)
env = {k:v for k,v in os.environ.items() if not k.startswith(('SPU_','SPURS_','YDKJ_','LBP_','GH3_'))}

# Link the actual option readers; an adapter invocation is forbidden in this
# disabled-mode leaf fixture. Owned-job transitions have a separate real-runtime checker.
channels=(spu/'spu_channels.c').read_text(encoding='utf-8')
a=channels.index('int spu_native_owned_enabled(void)');b=channels.index('void spu_native_owned_interpret',a)
config=out/'owned-config-boundary.c'
config.write_text('#include "spu_native_owned.h"\n#include <stdio.h>\n#include <stdlib.h>\n#include <string.h>\n#include <limits.h>\n'+channels[a:b]+
    'void spu_native_owned_interpret(spu_context* ctx) { (void)ctx; fputs("Unexpected owned adapter in disabled-mode leaf fixture\\n",stderr); abort(); }\n'+'int g_spu_pm_svc_on=0;int spu_pm_svc_can_run(const spu_context* c,uint32_t pc){(void)c;(void)pc;fputs("unexpected policy service\\n",stderr);abort();}void spu_pm_svc_drain_done(spu_context* c,uint32_t r){(void)c;(void)r;fputs("unexpected policy service\\n",stderr);abort();}'+'\n',encoding='utf-8')
(out/'owned-config-boundary.json').write_text(json.dumps({'channels_sha256':hashlib.sha256(channels.encode()).hexdigest(),'readers_sha256':hashlib.sha256(channels[a:b].encode()).hexdigest(),'scope':'Actual option readers; aborting unexercised owned adapter, no owned-mode acceptance'},indent=2),encoding='utf-8')
# Link the actual job dump body too. The gate of spu_native_owned.h calls its
# probe, and the body is the include-only unit of spu_channels.c; the harness
# scripts/fixtures/spu_job_dump_harness.c includes it the same way. Without the
# switch SPU_JOB_DUMP the first probe call turns the dump off.
dump=out/'owned-job-dump.c'
dump.write_text('#include "spu_context.h"\n#include "spu_native_owned.h"\n#include "spu_job_dump.inc"\n',encoding='utf-8')

def build(name, source, baseline=False):
    directory=out/name
    directory.mkdir(exist_ok=True)
    exe=directory/('fixture.exe' if os.name=='nt' else 'fixture')
    command=[args.compiler, str(source), str(root/'scripts/fixtures/native_leaf_dispatch.c'), str(spu/'spu_drain.c'), str(spu/'spu_float_simd.c'),str(config),str(dump)]
    if os.name=='nt':
        command+=['/nologo','/std:c17','/Gy','/Gw','/O2','/UNDEBUG','/D_CRT_SECURE_NO_WARNINGS',
                  '/I'+str(root/'vendor/ps3recomp/include'),'/I'+str(spu),'/Fo'+str(directory)+os.sep,'/Fe'+str(exe),'/link','/OPT:REF']
    else:
        dead_strip='-Wl,-dead_strip' if sys.platform=='darwin' else '-Wl,--gc-sections'
        command+=['-std=gnu17','-ffunction-sections','-fdata-sections',dead_strip,'-O2','-UNDEBUG','-I'+str(root/'vendor/ps3recomp/include'),'-I'+str(spu),'-lpthread','-lm','-o',str(exe)]
    if baseline:
        command.insert(1,'/DBASELINE_ONLY' if os.name=='nt' else '-DBASELINE_ONLY')
    (directory/'command.json').write_text(json.dumps(command,indent=2),encoding='utf-8')
    r=subprocess.run(command,cwd=root,env=env,capture_output=True,text=True)
    (directory/'build.log').write_text(r.stdout+r.stderr)
    assert r.returncode==0, r.stdout+r.stderr
    return exe

def run(exe, mode='normal', extra=None):
    r=subprocess.run([str(exe),mode],cwd=exe.parent,env=dict(env,**(extra or {})),capture_output=True,text=True,timeout=20)
    (exe.parent/(mode+'.log')).write_text(r.stdout+r.stderr)
    return r

# Count real runtime environment reads without replacing getenv results.
source=(spu/'spu_interp.c').read_text(encoding='utf-8')
reader=r'''
static atomic_uint leaf_test_env_reads;
unsigned leaf_test_environment_reads(void) { return atomic_load(&leaf_test_env_reads); }
static char* leaf_test_getenv(const char* name) {
    static const char* options[]={"SPU_LS_LOWREAD","SPU_LS_WATCH","SPU_SMC_WATCH",
        "SPU_PCHIST","SPU_TRACE_CALLS","SPU_BOUNDARY_DIR","SPU_CALLTRACE"};
    for(unsigned i=0;i<sizeof(options)/sizeof(options[0]);i++)
        if (!strcmp(name,options[i])) { atomic_fetch_add(&leaf_test_env_reads,1);break; }
    return getenv(name);
}
#define getenv leaf_test_getenv
'''
def instrument(contents):
    anchor='/* Work descriptor for the next SYS_SPU_THREAD_STOP_RECEIVE_EVENT service'
    assert contents.count(anchor)==1
    return contents.replace(anchor,reader+'\n'+anchor)
production=out/'instrumented-interpreter.c'
production.write_text(instrument(source))
exe=build('production',production)
for mode in ['normal','empty','lookups','cold_workers','prefreeze_trace','unbudgeted']:
    r=run(exe,mode);assert r.returncode==0,r.stdout+r.stderr
for mode,message in [('bad','continuation/status'),('plan','invalid plan'),('ambiguous','ambiguous guards')]:
    r=run(exe,mode)
    assert r.returncode==86 and '[spu-native-leaf] invalid execution: '+message in r.stderr,r.stdout+r.stderr
r=run(exe,'tls')
assert r.returncode==1 and 'FAIL caller TLS queue' in r.stderr,r.stdout+r.stderr
for variable in ['SPU_LS_LOWREAD','SPU_LS_WATCH','SPU_SMC_WATCH','SPU_PCHIST','SPU_TRACE_CALLS',
                 'SPU_BOUNDARY_DIR','SPU_CALLTRACE','YDKJ_SPU_TRACE','YDKJ_CRI_GATE1TRACE','SPU_STEPCAP']:
    r=run(exe,'instrumented',{variable:'0' if variable=='SPU_CALLTRACE' else '100', **({'NATIVE_TEST_STARTUP_OPTION':variable} if variable.startswith(('SPU_LS_','SPU_SMC_','SPU_PCHIST','SPU_TRACE_CALLS','SPU_BOUNDARY_DIR','SPU_CALLTRACE')) else {})})
    assert r.returncode==0,r.stdout+r.stderr
    if variable=='SPU_CALLTRACE': assert '[SPU-TRACE] halt at LS 0x00200' in r.stderr,r.stderr

source=(spu/'spu_interp.c').read_text(encoding='utf-8')

# Recover the exact pre-port public implementation, not a second model of its
# behavior. The pinned digest prevents the reconstruction from hiding drift.
reference=source
# Undo only the separately verified native-call scope in the pinned reference.
marker='\n/* Permission belongs to this invocation, never TLS; retain stats/unwind and SIMD scopes. */'
assert reference.count(marker)==1
reference=reference[:reference.index(marker)]
assert reference.count(', int native_call)')==2
reference=reference.replace(', int native_call)',')')
assert reference.count('interp_run_until_impl(ctx, start_lsa, stop_lsa, local_budget, native_call)')==3
reference=reference.replace('interp_run_until_impl(ctx, start_lsa, stop_lsa, local_budget, native_call)','interp_run_until_impl(ctx, start_lsa, stop_lsa, local_budget)')
assert reference.count('spu_interp_run_until_budget_scoped_body(ctx, start_lsa, stop_lsa, local_budget, 0)')==1
reference=reference.replace('spu_interp_run_until_budget_scoped_body(ctx, start_lsa, stop_lsa, local_budget, 0)','spu_interp_run_until_budget_scoped_body(ctx, start_lsa, stop_lsa, local_budget)')
new_scope='owned_mode && !in_kh && !local_budget &&\n            (!stop_lsa || (native_call && ctx->host_depth>0 && stop_lsa==ctx->drain_ret_pc)) &&'
assert reference.count(new_scope)==1
reference=reference.replace(new_scope,'owned_mode && !in_kh && !local_budget && !stop_lsa &&',1)
# Keep the original historical identity; remove only the separately exercised
# default-off owned-job bridge from the reconstructed reference.
assert reference.count('#include "spu_native_owned.h"\n')==1
reference=reference.replace('#include "spu_native_owned.h"\n','',1)
assert reference.count('        int owned_mode=spu_native_owned_policy(ctx);\n        int owned_rejoin=owned_mode && !in_kh && !local_budget && !stop_lsa &&\n            !g_spu_interp_budget && !_tr && !_cap && !_g1 && !s_kh &&\n            !native_instrumented && spu_native_owned_can_run(ctx,ctx->pc);\n        int _rej = owned_mode\n            ? (owned_rejoin && spu_lifted_lookup(ctx,ctx->pc))\n            : (!in_span && !in_kh && ctx->image_id >= 0 &&\n               !s_forceint && spu_lifted_lookup(ctx,ctx->pc));')==1
reference=reference.replace('        int owned_mode=spu_native_owned_policy(ctx);\n        int owned_rejoin=owned_mode && !in_kh && !local_budget && !stop_lsa &&\n            !g_spu_interp_budget && !_tr && !_cap && !_g1 && !s_kh &&\n            !native_instrumented && spu_native_owned_can_run(ctx,ctx->pc);\n        int _rej = owned_mode\n            ? (owned_rejoin && spu_lifted_lookup(ctx,ctx->pc))\n            : (!in_span && !in_kh && ctx->image_id >= 0 &&\n               !s_forceint && spu_lifted_lookup(ctx,ctx->pc));','        int _rej = (!in_span && !in_kh && ctx->image_id >= 0 &&\n                    !s_forceint && spu_lifted_lookup(ctx, ctx->pc));',1)
assert reference.count('        if (fn && (!spu_native_owned_policy(ctx) ||\n                   spu_native_owned_can_run(ctx,target))) {')==1
reference=reference.replace('        if (fn && (!spu_native_owned_policy(ctx) ||\n                   spu_native_owned_can_run(ctx,target))) {',"        if (fn) {",1)
# Undo only observer additions in this hash-pinned reference. Production retains them.
assert reference.count('#if PS3_EXECUTION_OBSERVATION\n    switch (d.op) {\n    case SPU_br: case SPU_bra: case SPU_brsl: case SPU_brasl:\n    case SPU_brz: case SPU_brnz: case SPU_brhz: case SPU_brhnz:\n    case SPU_bi: case SPU_bisl: case SPU_bisled: case SPU_iret:\n    case SPU_biz: case SPU_binz: case SPU_bihz: case SPU_bihnz:\n        PS3_SPU_EXECUTION(PS3_SPU_INTERPRETED_CONTROL, ctx, pc, next,\n            (uint64_t)d.op, PS3_SPU_SOURCE_INSTRUCTION, 0);\n        break;\n    default: break;\n    }\n#endif\n')==1
reference=reference.replace('#if PS3_EXECUTION_OBSERVATION\n    switch (d.op) {\n    case SPU_br: case SPU_bra: case SPU_brsl: case SPU_brasl:\n    case SPU_brz: case SPU_brnz: case SPU_brhz: case SPU_brhnz:\n    case SPU_bi: case SPU_bisl: case SPU_bisled: case SPU_iret:\n    case SPU_biz: case SPU_binz: case SPU_bihz: case SPU_bihnz:\n        PS3_SPU_EXECUTION(PS3_SPU_INTERPRETED_CONTROL, ctx, pc, next,\n            (uint64_t)d.op, PS3_SPU_SOURCE_INSTRUCTION, 0);\n        break;\n    default: break;\n    }\n#endif\n','',1)
assert reference.count('    PS3_SPU_EXECUTION(PS3_SPU_INTERPRETER_INVOKE, ctx, 0, ctx->pc, 0,\n        PS3_SPU_SOURCE_UNAVAILABLE | PS3_SPU_TARGET_CONTEXT_PC, 0);\n')==1
reference=reference.replace('    PS3_SPU_EXECUTION(PS3_SPU_INTERPRETER_INVOKE, ctx, 0, ctx->pc, 0,\n        PS3_SPU_SOURCE_UNAVAILABLE | PS3_SPU_TARGET_CONTEXT_PC, 0);\n','',1)
assert reference.count('        if (fn) {\n            ctx->pc = target;\n            PS3_SPU_RESOLVED(ctx, fn);\n            fn(ctx); return;\n        }\n')==1
reference=reference.replace('        if (fn) {\n            ctx->pc = target;\n            PS3_SPU_RESOLVED(ctx, fn);\n            fn(ctx); return;\n        }\n','        if (fn) { ctx->pc = target; fn(ctx); return; }\n',1)
# Undo the separately validated SIMD scope wrapper only in the pinned reference.
# Production and its mutants still link the actual SIMD implementation.
scope_wrapper = """
uint32_t spu_interp_run_until_budget(spu_context* ctx, uint32_t start_lsa, uint32_t stop_lsa, uint64_t local_budget)
{
    uint64_t saved = spu_sf_simd_enter();
    uint32_t result = spu_interp_run_until_budget_scoped_body(ctx, start_lsa, stop_lsa, local_budget);
    spu_sf_simd_leave(saved);
    return result;
}
"""
assert reference.count(scope_wrapper)==1
reference=reference.replace(scope_wrapper,'',1)
scoped='static uint32_t spu_interp_run_until_budget_scoped_body('
assert reference.count(scoped)==1
reference=reference.replace(scoped,'uint32_t spu_interp_run_until_budget(',1)
# The option cache changes only the trace gate outside the registry/hook.
trace_begin=reference.index('    /* A direct dump before any interpreter run')
trace_end=reference.index('\n    fprintf(stderr, "[SPU-TRACE]',trace_begin)
reference=reference[:trace_begin]+'    if (!getenv("SPU_CALLTRACE")) return;'+reference[trace_end:]
def undo(before,after):
    global reference
    assert reference.count(before)==1,before
    reference=reference.replace(before,after)
# The interpreter pc histogram (SPU_INTERP_PC_HIST, default off) is validated
# by scripts/check_spu_interp_pc_hist.py. Its include, its unit and its two
# hooks leave the pinned reference here; the legacy anchors stay as they are.
undo('#include <stdatomic.h>\n#include "spu_interp_pc_hist.h"\n','#include <stdatomic.h>\n')
undo('#include <windows.h>\n#else\n#include <time.h>\n#endif\n','#include <windows.h>\n#endif\n')
begin=reference.index('/* SPU_INTERP_PC_HIST=1 (default off)')
end=reference.index('static uint32_t interp_run_until_impl(spu_context* ctx, uint32_t start_lsa, uint32_t stop_lsa, uint64_t local_budget) {')
reference=reference[:begin]+reference[end:]
undo('    if (!s_pc_hist) s_pc_hist = spu_pc_hist_claim();\n    if (s_pc_hist) spu_pc_hist_enter(s_pc_hist, ctx->pc);\n    if (s_pc_hist) spu_pc_hist_periodic();\n','')
undo('        if (s_pc_hist) {\n            spu_pc_hist_step(s_pc_hist, ctx->pc);\n            if (!(steps & 0xFFFFF)) spu_pc_hist_periodic();\n        }\n','')
undo('#include "spu_native_leaf.h"\n#include <stdatomic.h>\n','')
begin=reference.index('enum { NATIVE_LEAVES')
end=reference.index('/* ---- decode:')
reference=reference[:begin]+reference[end:]
undo('static uint32_t interp_run_until_impl(spu_context* ctx, uint32_t start_lsa, uint32_t stop_lsa, uint64_t local_budget) {\n    native_freeze();',
     'static uint32_t interp_run_until_impl(spu_context* ctx, uint32_t start_lsa, uint32_t stop_lsa) {')
undo('        if (local_budget && steps>=local_budget) { g_spu_interp_steps=steps; return ctx->pc; }\n','')
begin=reference.index('        /* Explicit native leaves preserve')
end=reference.index('        int _rej =',begin)
reference=reference[:begin]+reference[end:]
undo('uint32_t spu_interp_run_until(spu_context* ctx, uint32_t start_lsa, uint32_t stop_lsa)\n{\n    return spu_interp_run_until_budget(ctx,start_lsa,stop_lsa,0);\n}\n\nuint32_t spu_interp_run_until_budget(spu_context* ctx, uint32_t start_lsa, uint32_t stop_lsa, uint64_t local_budget)\n{',
     'uint32_t spu_interp_run_until(spu_context* ctx, uint32_t start_lsa, uint32_t stop_lsa)\n{')
assert reference.count('interp_run_until_impl(ctx, start_lsa, stop_lsa, local_budget)')==3
reference=reference.replace('interp_run_until_impl(ctx, start_lsa, stop_lsa, local_budget)','interp_run_until_impl(ctx, start_lsa, stop_lsa)')
# Reconstruct the same hash-pinned historical source, excluding the separately
# verified native call-boundary port. Production above retains both fixes.
undo('            if (_rej && !(stop_lsa && ctx->pc == (stop_lsa & SPU_LS_MASK))) g_spu_trampoline_fn = spu_indirect_branch;',
     '            if (_rej) g_spu_trampoline_fn = spu_indirect_branch;')
undo('ctx->pc == (stop_lsa & SPU_LS_MASK)', 'ctx->pc == stop_lsa')
# Upstream f5f7842f (2048-entry decode table, #373) replaced the spu_decode1 switch cascade;
# byte-exact parity against the pre-table interpreter is pinned via legacy-record sha256 below.
assert hashlib.sha256(reference.encode('utf-8')).hexdigest()=='8a921a87d160cadc5d718ab5f3746f392f2da34cd66a6818ef4fc5c35beaa0ee','Pre-port source identity changed; review the actual baseline'
path=out/'pre-port.c';path.write_text(reference,encoding='utf-8')
baseline=build('pre-port',path,baseline=True)
records=[]
for binary in [baseline,exe]:
    r=subprocess.run([str(binary),'legacy-record'],env=env,capture_output=True,timeout=20)
    (binary.parent/'legacy-record.err').write_bytes(r.stderr)
    assert r.returncode==0,r.stderr
    records.append(r.stdout)
if records[0]!=records[1]:
    for name,data in zip(['pre-port','production'],records): (out/(name+'-legacy-record.bin')).write_bytes(data)
    raise AssertionError('Legacy empty-registry full-state/IRQ/FP/budget records differ from hash-pinned original')
assert len(records[0])>56*0x40000
expected_legacy='6189f8d94832f227e49d05b556f1e6ffb812de93ba39ff720134fd0a5c2484b0' if os.name=='nt' else '654b1f53ee4e3acdfb96d04d869941de14c8dd57ca1535f7ff4e454b1e73679f'
assert hashlib.sha256(records[0]).hexdigest()==expected_legacy,'56-case legacy-record output diverged from pre-table interpreter'
(out/'legacy-record.json').write_text(json.dumps({'cases':56,'bytes':len(records[0]),'sha256':hashlib.sha256(records[0]).hexdigest(),'normalization':'Only LS allocation pointer set NULL; old API, four FP modes, seven global ceilings, normal and real IRQ vector cases'},indent=2),encoding='utf-8')

for name,before,after in [
    ('hot-environment-scan','!native_instrumented)', '!native_instrumented && !getenv("SPU_LS_LOWREAD"))'),
    ('missing-seam','if (native_count && ctx->pc<0x40000','if (0 && ctx->pc<0x40000'),
    ('stop-bypass','(stop && stop>=leaf->begin && stop<leaf->end)','0'),
    ('zero-stop-sentinel','(stop && stop>=leaf->begin && stop<leaf->end)','(stop>=leaf->begin && stop<leaf->end)'),
    ('budget-bypass','if (plan.instructions>remaining) continue;','/* omitted budget admission */'),
    ('legacy-budget-bypass','if (legacy<remaining) remaining=legacy;','/* omitted legacy ceiling */'),
    ('unbudgeted-ceiling-bypass','local_budget || g_spu_interp_budget,&last,&steps','local_budget!=0,&last,&steps'),
]:
    assert source.count(before)==1,name
    path=out/(name+'.c');path.write_text(instrument(source.replace(before,after)),encoding='utf-8')
    mode = {'hot-environment-scan': 'lookups', 'unbudgeted-ceiling-bypass': 'unbudgeted'}.get(name, 'normal')
    r=run(build(name,path),mode)
    message='FAIL no warmed native-option environment reads' if name=='hot-environment-scan' else 'FAIL real host execution count'
    assert r.returncode==1 and message in r.stderr,r.stdout+r.stderr
print('PASS actual interpreter native-leaf state/stop/budget/IRQ/TLS/FP/thread tests and hash-pinned pre-port equivalence; seven unsafe dispatch/environment mutants and faulty TLS callback rejected')
