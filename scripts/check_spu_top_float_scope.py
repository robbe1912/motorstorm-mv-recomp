#!/usr/bin/env python3
"""Build the production spu_run_with_halt with the real float scope unit; reject scope mutants."""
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
out = root / 'build/self-tests/spu-top-float-scope'
out.mkdir(parents=True, exist_ok=True)
env = {k:v for k,v in os.environ.items() if not k.startswith(('SPU_','SPURS_','YDKJ_','LBP_','GH3_'))}

# The production top-level SPU run, cut from the production unit.
channels=(spu/'spu_channels.c').read_text(encoding='utf-8')
head='int spu_run_with_halt(void (*entry)(spu_context*), spu_context* ctx)\n{'
tail='\n    return halted;\n}\n'
assert channels.count(head)==1 and channels.count(tail)==1,'spu_run_with_halt anchors'
production=channels[channels.index(head):channels.index(tail)+len(tail)]
(out/'scope.json').write_text(json.dumps({'channels_sha256':hashlib.sha256(channels.encode('utf-8')).hexdigest(),'run_with_halt_sha256':hashlib.sha256(production.encode('utf-8')).hexdigest(),'scope':'Production spu_run_with_halt with the production float scope unit spu_float_simd.c; harness stubs replace the SPU context and the runtime services'},indent=2),encoding='utf-8')

def build(name, body):
    directory=out/name
    directory.mkdir(exist_ok=True)
    (directory/'top_run.inc').write_text(body,encoding='utf-8')
    exe=directory/('fixture.exe' if os.name=='nt' else 'fixture')
    command=[args.compiler, str(root/'scripts/fixtures/spu_top_float_scope.c'), str(spu/'spu_float_simd.c')]
    if os.name=='nt':
        command+=['/nologo','/std:c17','/O2','/UNDEBUG','/D_CRT_SECURE_NO_WARNINGS',
                  '/I'+str(spu),'/I'+str(directory),'/Fo'+str(directory)+os.sep,'/Fe'+str(exe),'/link','/OPT:REF']
    else:
        dead_strip='-Wl,-dead_strip' if sys.platform=='darwin' else '-Wl,--gc-sections'
        command+=['-std=gnu17','-Wall','-Wextra',dead_strip,'-O2','-UNDEBUG','-I'+str(spu),'-I'+str(directory),'-o',str(exe)]
    (directory/'command.json').write_text(json.dumps(command,indent=2),encoding='utf-8')
    r=subprocess.run(command,cwd=root,env=env,capture_output=True,text=True)
    (directory/'build.log').write_text(r.stdout+r.stderr)
    assert r.returncode==0, r.stdout+r.stderr
    return exe

def run(exe, mode):
    r=subprocess.run([str(exe),mode],cwd=exe.parent,env=env,capture_output=True,text=True,timeout=20)
    (exe.parent/(mode+'.log')).write_text(r.stdout+r.stderr)
    return r

modes=['normal','halt','reset','nested']
exe=build('production',production)
for mode in modes:
    r=run(exe,mode)
    assert r.returncode==0 and 'PASS mode='+mode in r.stdout,r.stdout+r.stderr

# Each mutant removes or moves one part of a scope of the run. The named mode
# must report the probe or the state that lost the SPU float mode; the other
# modes must fail too.
enter='    const uint64_t sf_top = spu_sf_simd_enter();\n'
leave='    spu_sf_simd_leave(sf_top);\n'
chain='        SPU_DRAIN(ctx);\n    }\n'+leave
no_top=[(enter,''),(leave,'')]
reset_scope=[('        const uint64_t sf_scope = spu_sf_simd_enter();\n','        const uint64_t sf_scope = spu_sf_simd_mark();\n')]
for name,replacements,mode,message in [
    ('no-top-scope',no_top,'normal','FAIL entry function ran outside a float scope'),
    ('scope-around-entry-only',[(chain,'        spu_sf_simd_leave(sf_top);\n        SPU_DRAIN(ctx);\n    }\n')],'normal','FAIL first trampoline target ran outside a float scope'),
    ('no-leave',[(leave,'')],'normal','FAIL state after the run:'),
    ('leave-before-run',[(enter,'    const uint64_t sf_top = spu_sf_simd_enter(); spu_sf_simd_leave(sf_top);\n')],'normal','FAIL entry function ran outside a float scope'),
    ('leave-with-inner-mark',[(leave,'    spu_sf_simd_leave(sf_mark);\n')],'normal','FAIL state after the run:'),
    ('reset-path-unscoped',no_top+reset_scope,'reset','FAIL stack reset re-entry ran outside a float scope'),
]:
    body=production
    for before,after in replacements:
        assert body.count(before)==1,name
        body=body.replace(before,after)
    exe=build(name,body)
    for m in modes:
        r=run(exe,m)
        if m==mode:
            assert r.returncode==1 and message in r.stderr,r.stdout+r.stderr
        else:
            assert r.returncode==1 and 'FAIL ' in r.stderr,r.stdout+r.stderr
print('PASS production spu_run_with_halt holds the float scope over the entry function, the stack reset re-entry and the trampoline chain, and restores the caller state; six scope mutants rejected')
