#!/usr/bin/env python3
"""Actual prepared/scalar vertex parity, work controls and matched draw costs."""
import argparse,hashlib,json,os,platform,shutil,statistics,subprocess
from pathlib import Path
root=Path(__file__).resolve().parents[1]
p=argparse.ArgumentParser(description=__doc__)
p.add_argument('--compiler')
p.add_argument('--mutants',action='store_true');p.add_argument('--benchmark',action='store_true')
p.add_argument('--output',type=Path,default=root/'build/self-tests/vertex-prepared')
p.add_argument('--runtime',type=Path,default=root/'vendor/ps3recomp')
a=p.parse_args();runtime=a.runtime.resolve()
if os.name=='nt':
    from project import build_environment
    tool_env=build_environment()
else:tool_env=os.environ.copy()
a.compiler=a.compiler or tool_env.get('MV_CLANG')or tool_env.get('CC')or shutil.which('clang-cl' if os.name=='nt' else 'cc')
assert a.compiler,'Set CC or --compiler'
out=a.output.resolve();out.mkdir(parents=True,exist_ok=True)
fixture=root/'scripts/fixtures/vertex_prepared.c';source=runtime/'libs/video/rsx_vertex_fetch.c'
files=[fixture,root/'scripts/fixtures/vertex_prepared_threads.c',source,source.with_suffix('.h'),runtime/'libs/video/rsx_commands.h',runtime/'include/ps3emu/ps3types.h',Path(__file__)]
(out/'source-hashes.json').write_text(json.dumps({str(x.resolve()):hashlib.sha256(x.read_bytes()).hexdigest()for x in files},indent=2),encoding='utf-8')
commands=[];records=[]
def build(name,text=None,counts=True,threaded=False,pinned=None):
    folder=out/name;folder.mkdir(exist_ok=True)
    text=source.read_text(encoding='utf-8')if text is None else text
    active_fixture = root/'scripts/fixtures/vertex_prepared_threads.c' if threaded else fixture
    if threaded:
        text = 'extern void vertex_test_nofreq(const int*);\n' + text
        text = text.replace('    if (nofreq < 0)', '    vertex_test_nofreq(&nofreq);\n    if (nofreq < 0)', 1)
    if pinned is not None:
        # Pin the production F16C choice before its cache is read.
        text = 'extern void vertex_test_f16c(int*);\n' + text
        assert text.count('    if (f16c < 0)')==1
        text = text.replace('    if (f16c < 0)', '    vertex_test_f16c(&f16c);\n    if (f16c < 0)', 1)
    if counts:
        anchor='void rsx_fetch_attrib(const rsx_state* st, int idx, u32 vi, float out[4])\n{'
        assert text.count(anchor)==1
        text=text.replace(anchor,anchor+'\n    extern u64 test_fetch_calls; ++test_fetch_calls;')
    src=folder/'rsx_vertex_fetch.c';src.write_text(text,encoding='utf-8')
    (folder/'compiled-source-hash.json').write_text(json.dumps({'sha256':hashlib.sha256(src.read_bytes()).hexdigest(),'call_count_instrumentation':counts}),encoding='utf-8')
    exe=folder/('test.exe'if os.name=='nt'else'test')
    if Path(a.compiler).name.lower() in {'cl', 'cl.exe', 'clang-cl', 'clang-cl.exe'}:
        cmd=[a.compiler,'/nologo','/TC','/std:c17','/O2','/Ob2','/MDd','/Zi','/UNDEBUG','/Gy','/Gw',str(active_fixture),str(src),'/I'+str(runtime/'libs/video'),'/I'+str(runtime/'include'),'/Fo'+str(folder)+'/', '/Fe:'+str(exe),'/link','/OPT:REF']
        if counts:cmd.insert(2,'/DVERTEX_VERIFY_COUNTS')
        if pinned is not None:cmd.insert(2,'/DVERTEX_TEST_F16C=%d'%pinned)
    else:
        cmd=[a.compiler,'-std=c17','-D_POSIX_C_SOURCE=200809L','-O2','-UNDEBUG',str(active_fixture),str(src),'-I'+str(runtime/'libs/video'),'-I'+str(runtime/'include'),'-o',str(exe),'-pthread']
        if counts:cmd.insert(2,'-DVERTEX_VERIFY_COUNTS')
        if pinned is not None:cmd.insert(2,'-DVERTEX_TEST_F16C=%d'%pinned)
    commands.append(cmd);(out/'commands.json').write_text(json.dumps(commands,indent=2),encoding='utf-8')
    r=subprocess.run(cmd,capture_output=True,text=True,cwd=folder,env=tool_env);(folder/'build.log').write_text(r.stdout+r.stderr,encoding='utf-8');assert r.returncode==0,r.stdout+r.stderr
    return exe,folder
def run(exe,folder,args=(),expected=None,nofreq=False,diagnostic=False,any_failure=False):
    env=tool_env.copy();env.pop('VP_NOFREQ',None);env.pop('VTX_TYPEDBG',None)
    if nofreq:env['VP_NOFREQ']='1'
    if diagnostic:env['VTX_TYPEDBG']='1'
    cmd=[str(exe),*args];r=subprocess.run(cmd,capture_output=True,text=True,env=env,timeout=90)
    records.append(dict(command=cmd,nofreq=nofreq,diagnostic=diagnostic,returncode=r.returncode,stdout=r.stdout,stderr=r.stderr));(out/'runs.json').write_text(json.dumps(records,indent=2),encoding='utf-8')
    (folder/('last-nofreq.log'if nofreq else'last-run.log')).write_text(r.stdout+r.stderr,encoding='utf-8')
    if any_failure:assert r.returncode!=0,(r.returncode,r.stdout,r.stderr)
    elif expected:assert r.returncode!=0 and any('FAIL '+e in r.stderr for e in (expected if isinstance(expected,tuple) else (expected,))),(r.returncode,r.stdout,r.stderr)
    else:
        assert r.returncode==0,(r.returncode,r.stdout,r.stderr)
        if diagnostic:assert '[VTXTYPE] UNHANDLED type=0' in r.stderr and '[VTXTYPE] UNHANDLED type=8'in r.stderr,r.stderr
    return r
exe,folder=build('actual')
for mode in [False,True]:run(exe,folder,nofreq=mode,diagnostic=True)
thread_exe, thread_folder = build('threads', counts=False, threaded=True)
for mode in [False, True]:
    run(thread_exe, thread_folder, nofreq=mode)
print('PASS actual prepared/scalar live vertex/default/mapping parity and real call counts; both frequency modes')
host_f16c=subprocess.run([str(exe),'--host-f16c'],capture_output=True,text=True,env=tool_env).stdout.strip()=='1'
for pin in ([0,1] if host_f16c else [0]):
    exe,folder=build('f16c-'+str(pin),pinned=pin);run(exe,folder)
print('PASS every half decoded in the prepared and scalar fetch, hardware decode pinned '+('on and off' if host_f16c else 'off: this host has no F16C'))
if a.mutants:
    text=source.read_text(encoding='utf-8')
    loop='    if (!vm_base) return;          /* every slot keeps its constant register */\n    for (u32 i = 0; i < batch->count; ++i) {\n        const rsx_vertex_fetch_slot* s = &batch->slots[i];'
    resolve=('    const u8* p = vm_base + (((s->offset ^ (s->offset + d)) & 0xFFF00000u)\n'
             '        ? cellGcmResolveLocated(s->location, s->offset + d) : s->base + d);')
    base='        s->base = cellGcmResolveLocated(s->location, s->offset);'
    signature='void rsx_fetch_vertex_prepared(const rsx_vertex_fetch_batch* batch, u32 vi,\n                               rsx_vertex_value out[16])\n{'
    # The array base resolves once per prepare. A wrong or stale base fails
    # whichever parity check first meets differing bytes; the fixture's page
    # table maps adjacent pages apart, so only the per-element fallback reads
    # an element past the array's first page correctly.
    BASE_PARITY=('initial defaults and arrays','live vertex edits lost','exact scalar format/default/index parity','next draw refreshed declarations/constants','page-crossing element parity')
    # An inexact decode fails whichever parity check first meets a differing value.
    DECODE_PARITY=('exhaustive normalized decode parity','exact scalar format/default/index parity','next draw refreshed declarations/constants')
    PAGE=('page-crossing element parity','page-crossing element resolve')
    mutants=[('narrow-type','s->type = a->type;','s->type = (u8)a->type;','next draw refreshed declarations/constants'),
        ('historical-all-slots',loop,'    for (u32 i = 0; i < 16; ++i)\n        rsx_fetch_attrib(batch->state, (int)i, vi, out[i].v);\n    return;\n'+loop,('constant-only slots fetched individually',)+PAGE),
        ('stale-array-base',base,'        static u32 base[16]; s->base = base[s->slot] ? base[s->slot] : (base[s->slot] = cellGcmResolveLocated(s->location, s->offset));',BASE_PARITY),
        ('array-base-wrong-location',base,'        s->base = cellGcmResolveLocated(!s->location, s->offset);',BASE_PARITY),
        ('array-base-no-fallback',resolve,'    const u8* p = vm_base + s->base + d;','page-crossing element parity'),
        ('array-base-per-element',resolve,'    const u8* p = vm_base + cellGcmResolveLocated(s->location, s->offset + d);',('per-vertex address resolution','page-crossing element resolve')),
        ('lost-defaults','memcpy(&out[i], &batch->constants[i], sizeof out[i]);','memset(&out[i], 0, sizeof out[i]);','initial defaults and arrays'),
        ('cached-live-data',signature,signature+'\n    static rsx_vertex_value saved[16]; static int valid;\n    if(valid) { memcpy(out,saved,sizeof saved);return; }', ('live vertex edits lost',)+PAGE),
        ('slot-fetch-skips-first','        if (k >= 0) fetch_slot(batch, s, vi, out[k].v);','        if (k > 0) fetch_slot(batch, s, vi, out[k].v);','slot fetch parity'),
        ('slot-fetch-all-arrays','        if (k >= 0) fetch_slot(batch, s, vi, out[k].v);','        if (k >= 0) fetch_slot(batch, s, vi, out[k].v); else { float t_[4]; fetch_slot(batch, s, vi, t_); }','arrays nobody reads are not decoded'),
        ('inexact-table','o[k] = rsx_vtx_ub_unorm.f[p[k]];','o[k] = p[k] * (1.0f / 255.0f);',DECODE_PARITY),
        ('inexact-cmp','o[2] = rsx_vtx_cmp10.f[(w >> 22) & 0x3FFu];','o[2] = (float)((s32)(w >> 22) - (((w >> 22) & 0x200u) ? 0x400 : 0)) * (1.0f / 511.0f);',DECODE_PARITY)]
    for name,before,after,why in mutants:
        why_text=why if isinstance(why,str) else why[0]
        assert text.count(before)==1,(name,before)
        changed=text.replace(before,after)
        if name=='cached-live-data':
            anchor='        fetch_slot(batch, s, vi, out[s->slot].v);\n    }'
            assert changed.count(anchor)==1;changed=changed.replace(anchor,anchor+'\n    memcpy(saved,out,sizeof saved);valid=1;')
        exe,folder=build(name,changed)
        for mode in [False,True]:r=run(exe,folder,expected=why,nofreq=mode)
        print('PASS compiled '+name+' rejects: '+next(l for l in r.stderr.splitlines() if l.startswith('FAIL ')))
    # The half decode takes the hardware path only behind the runtime test.
    # A mutant is built with the choice pinned to the side that exposes it.
    HALF=('half decode value','software half model');choice='    if (vertex_f16c()) {'
    f16c_mutants=[
        ('f16c-unconditional',choice,'    if (1) {',0),
        ('f16c-never',choice,'    if (0) {',1),
        ('f16c-byte-order','            o[k] = rd_half_f16c((u32)p[k * 2] << 8 | p[k * 2 + 1]);','            o[k] = rd_half_f16c((u32)p[k * 2 + 1] << 8 | p[k * 2]);',1),
        ('f16c-vector-no-swap','    x = ((x >> 8) & 0x00FF00FF00FF00FFull) | ((x & 0x00FF00FF00FF00FFull) << 8);','    (void)x;',1),
        ('software-half-changed','((exp - 15u + 127u) << 23)','((exp - 14u + 127u) << 23)',0)]
    for name,before,after,pin in f16c_mutants:
        if pin and not host_f16c:print('SKIP '+name+': this host has no F16C');continue
        assert text.count(before)==1,(name,before)
        exe,folder=build(name,text.replace(before,after),pinned=pin)
        r=run(exe,folder,expected=None if name=='f16c-unconditional' and not host_f16c else HALF,any_failure=name=='f16c-unconditional' and not host_f16c)
        print('PASS compiled '+name+' rejects (F16C pinned %d): '%pin+next((l for l in r.stderr.splitlines() if l.startswith('FAIL ')),'crash'))
if a.mutants:
    changed = source.read_text(encoding='utf-8').replace('static _Thread_local int nofreq = -1;', 'static int nofreq = -1;', 1)
    assert changed != source.read_text(encoding='utf-8')
    exe, folder = build('shared-frequency-state', changed, counts=False, threaded=True)
    for mode in [False, True]:
        run(exe, folder, nofreq=mode, expected='frequency selector state shared across workers')

if a.benchmark:
    exe,folder=build('benchmark',counts=False);results=[]
    claim=dict(scope='Authored complete 16-slot draw fetch including preparation, live scalar array decoding and verified checksums; checked-O2/DebugCRT on Windows; no game/FPS claim.',logical_cpus=os.cpu_count(),platform=platform.platform(),executable_sha256=hashlib.sha256(exe.read_bytes()).hexdigest(),call_count_instrumentation=False)
    (folder/'claim.json').write_text(json.dumps(claim,indent=2),encoding='utf-8')
    for active in [0,4,8,12,16]:
        for n in [1,1024]:
            draws=max(1,20000000//n)
            for pair in range(5):
                for side in ['original','candidate']:
                    row=json.loads(run(exe,folder,[side,str(active),str(n),str(draws)]).stdout);row['pair']=pair;results.append(row)
            for side in ['original','candidate']:
                rows=[x for x in results if x['side']==side and x['active']==active and x['vertices']==n]
                times=[x['seconds']/(x['draws']*n)*1e9 for x in rows]
                print(json.dumps(dict(side=side,active=active,vertices=n,runs=len(times),median_ns_per_vertex=statistics.median(times),min_ns=min(times),max_ns=max(times))),flush=True)
            (folder/'results.json').write_text(json.dumps(dict(claim=claim,results=results),indent=2),encoding='utf-8')
