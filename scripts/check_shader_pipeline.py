"""Authored Windows shader storage/recovery checks; no game inputs or launch."""
import argparse,hashlib,json,os,re,shutil,subprocess,sys,time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
def function(text,name):
 masked=re.sub(r'/\*.*?\*/|//[^\n]*|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'',lambda m:' '*len(m[0]),text,flags=re.S)
 found=re.search(r'\b'+re.escape(name)+r'\s*\([^;{}]*\)\s*\{',masked);assert found,name
 start=masked.rfind('\n',0,found.start())+1;brace=masked.index('{',found.start());depth=1;end=brace+1
 while depth:depth+=(masked[end]=='{')-(masked[end]=='}');end+=1
 return text[start:end]
def main():
 ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--cc',default=None);ap.add_argument('--output',type=Path,default=ROOT/'temp/checks'/('shader-storage-'+str(time.time_ns())));a=ap.parse_args()
 if os.name!='nt':raise SystemExit('These Windows/FXC checks require Windows.')
 # The compiler of the native build and the sibling checks (clang-cl from the
 # Visual Studio tools, the documented invocation `--cc clang-cl`).
 env=None
 if os.name=='nt':
  from project import build_environment
  env=build_environment()
 a.cc=a.cc or (env['MV_CLANG'] if env else os.environ.get('CC','clang-cl'))
 out=a.output.resolve();out.mkdir(parents=True,exist_ok=False)
 consumer=(ROOT/'vendor/ps3recomp').is_dir();video=ROOT/('vendor/ps3recomp/libs/video' if consumer else 'libs/video');fixtures=ROOT/('scripts/fixtures' if consumer else 'tests/fixtures')
 sdk=video.parents[1];records=[];cl=Path(a.cc).stem.lower() in ('cl','clang-cl')
 def run(command,expect=0):
  command=list(map(str,command));q=subprocess.run(command,cwd=out,env=dict(os.environ,TEMP=str(out),TMP=str(out),PYTHONDONTWRITEBYTECODE='1'),capture_output=True,text=True,errors='replace',timeout=180)
  records.append(dict(command=command,exit=q.returncode,stdout=q.stdout,stderr=q.stderr));(out/'commands.json').write_text(json.dumps(records,indent=2)+'\n',encoding='utf-8')
  if q.returncode!=expect:raise RuntimeError(q.stdout[-4000:]+q.stderr[-4000:])
  if q.stdout:print(q.stdout.strip(),flush=True)
  return q
 def build(source,name,libraries=(),first=(),syntax=False,sources=()):
  exe=out/(name+'.exe')
  includes=[*first,video,sdk/'include']
  if cl:
   command=[a.cc,'/nologo','/TC','/std:c17','/Od','/UNDEBUG','/D_CRT_SECURE_NO_WARNINGS','/D_WIN32_WINNT=0x0A00','/arch:AVX2',*['/I'+str(p) for p in includes],source,*sources]
   command+=['/Zs'] if syntax else ['/Fe'+str(exe),'/link',*[lib+'.lib' for lib in libraries]]
  else:
   command=[a.cc,'-std=c17','-O1','-UNDEBUG','-D_CRT_SECURE_NO_WARNINGS','-D_WIN32_WINNT=0x0A00','-mavx2',*['-I'+str(p) for p in includes],source,*sources]
   command+=['-fsyntax-only'] if syntax else ['-o',exe,*['-l'+lib for lib in libraries]]
  run(command);return exe
 exe=build(fixtures/'rsx_shader_disk_cache.c','storage',['d3dcompiler','bcrypt']);cache=out/'storage-cache';cache.mkdir();run([exe,cache])
 exe=build(fixtures/'shader_disk_backend.c','adapter',['d3dcompiler','bcrypt'])
 with exe.open('ab') as f:f.truncate(65*1024*1024)
 cache=out/'adapter-cache'/'nested';run([exe,cache,'cold'])
 other=out/'adapter-other.exe';shutil.copyfile(exe,other)
 with other.open('ab') as f:f.write(b'different authored executable')
 run([other,cache,'warm'])
 blocked=out/'blocked';blocked.write_text('authored obstruction',encoding='utf-8')
 q=run([exe,blocked/'cache','blocked']);assert q.stderr.count('[SHADERCACHE] first store failure')==1 and 'GetLastError=' in q.stderr
 q=run([exe,out/'removed-cache'/'nested','store-blocked']);assert q.stderr.count('[SHADERCACHE] first store failure')==1 and 'stage=store' in q.stderr
 q=run([exe,'0','disabled']);assert '[SHADERCACHE]' not in q.stderr
 # A link in the path is refused. Wine shows a mount point of the host in the same way, /home of a Steam Deck
 # for example, and the programs of a cache below it stay from one start to the next.
 import _winapi
 (out/'behind-the-link').mkdir();link=out/'link';_winapi.CreateJunction(str(out/'behind-the-link'),str(link))
 q=run([exe,link/'cache','linked']);assert q.stderr.count('[SHADERCACHE] first store failure stage=directory')==1 and 'GetLastError=5' in q.stderr,q.stderr
 wine=out/'on-wine';wine.mkdir()
 (wine/'rsx_shader_disk_cache.h').write_text(f'#define RSX_SHADER_DISK_ON_WINE() 1\n#include "{(video/"rsx_shader_disk_cache.h").as_posix()}"\n',encoding='utf-8')
 shutil.copy(video/'rsx_shader_disk_backend.h',wine/'rsx_shader_disk_backend.h')
 exe=build(fixtures/'shader_disk_backend.c','adapter-on-wine',['d3dcompiler','bcrypt'],first=[wine])
 run([exe,link/'cache'/'nested','cold']);run([exe,link/'cache'/'nested','warm'])
 # Reproduce the exact old import-thunk defect in a large authored executable.
 mutant=out/'mutant-thunk';mutant.mkdir();h=(video/'rsx_shader_disk_backend.h').read_text(encoding='utf-8')
 needle='rsx_shader_disk_export_id(D3DCOMPILER_DLL_W,"D3DCompile",compiler)';assert needle in h
 (mutant/'rsx_shader_disk_backend.h').write_text(h.replace(needle,'rsx_shader_disk_compiler_id((const void*)D3DCompile,compiler)'),encoding='utf-8')
 broken=build(fixtures/'shader_disk_backend.c','broken-thunk',['d3dcompiler','bcrypt'],first=[mutant])
 with broken.open('ab') as f:f.truncate(65*1024*1024)
 run([broken,out/'thunk-cache','cold'],1)
 mutant=out/'mutant-integrity';mutant.mkdir();h=(video/'rsx_shader_disk_cache.h').read_text(encoding='utf-8');needle='memcmp(check,header+56,32)';assert needle in h
 (mutant/'rsx_shader_disk_cache.h').write_text(h.replace(needle,'0'),encoding='utf-8')
 broken=build(fixtures/'rsx_shader_disk_cache.c','broken-integrity',['d3dcompiler','bcrypt'],first=[mutant]);cache=out/'integrity-cache';cache.mkdir();run([broken,cache],1)
 # Loaded programs compiled in the background, then read by the renderer as disk hits.
 def prepare(name,first=()):return build(fixtures/'shader_prepare.c',name,['d3dcompiler','bcrypt'],first=first,sources=[video/'rsx_fp_decompiler.c',video/'rsx_vp_decompiler.c'])
 exe=prepare('prepare')
 for mode in ('on','off','no-disk','keep'):
  q=run([exe,out/('prepare-cache-'+mode),mode])
  assert q.stderr.count('[SHADERPREP] program limit=6144;')==int(mode=='on')
  assert q.stderr.count('[FPTEXT] limits programs=')==int(mode=='keep')
  assert q.stderr.count('[FPTEXT] programs=')==int(mode=='keep')
 h=(video/'rsx_shader_prepare_backend.h').read_text(encoding='utf-8')
 for number,(needle,broken_text) in enumerate((
   ('s_shader_prepare.compiling[slot]=hash;','s_shader_prepare.compiling[slot]=0;'),
   ('rsx_fp_decompile_buffered_ex(job->ucode,job->bytes,job->ctrl,','rsx_fp_decompile_buffered_ex(job->ucode,job->bytes,0u,'),
  ('cube_mask&=units|units<<16;',''),
  ('if(depth && (!depth->width || !((units>>depth->unit)&1u)))depth=NULL;',''),
  ('v->resource_width=job->depth.resource_width;','v->resource_width=job->depth.width;'),
  ('(depth?0x165667B19E3779F9ull:0u)','0u'),
   ('^((uint64_t)control*0x9E3779B97F4A7C15ull)',''),
   ('int fresh=!s_shader_prepare.stopping &&','int fresh='),
   ('if(*slot==id)return 0;','if(*slot==id)return 1;'),
   ('if(s_shader_prepare.seen_count>=limit)return 0;',''),
   ('job->ucode[i]=in[i+3];','job->ucode[i]=in[i];'),
   ('job->vertex=1;job->slot=slot;','job->vertex=1;'),
   ('job->vertex?"guest_vp2":"guest_fp"','"guest_fp"'),
   ('*16u;\n    if(!job->bytes || !(job->ucode[job->bytes-4u]&1u))','*16u;\n    if(!job->bytes)'),
   ('job->bytes=rsx_vp_program_extent_instrs(job->ucode,max_bytes,slot)*16u;','job->bytes=max_bytes;'),
   ('    rsx_vp_set_branch_base(slot);\n',''))):
  assert h.count(needle)==1,needle
  mutant=out/f'mutant-prepare{number}';mutant.mkdir();(mutant/'rsx_shader_prepare_backend.h').write_text(h.replace(needle,broken_text),encoding='utf-8')
  run([prepare(f'broken-prepare{number}',[mutant]),out/f'prepare-cache-mutant{number}','on'],1)
 # The kept texts of the fragment programs (RSX_FP_TEXT_STORE).
 for number,(name,needle,broken_text) in enumerate((
   ('rsx_fp_text_store.h','v[u].func=v[u].linear=0;',';'),
   ('rsx_fp_text_store.h','e->key.depth_key==key->depth_key &&',''),
   ('rsx_fp_text_store.h','e->key.ctrl==rsx_fp_text_control(key->ctrl) &&',''),
   ('rsx_fp_text_store.h','e->key.ctrl==rsx_fp_text_control(key->ctrl)','e->key.ctrl==key->ctrl'),
   ('rsx_fp_text_store.h','e->key.cube_mask==key->cube_mask &&',''),
   ('rsx_fp_text_store.h',' && !memcmp(e->program,program,bytes)',''),
   ('rsx_fp_text_store.h','found<0 || s->entries[found]->text_bytes>=capacity','found<0'),
   ('rsx_fp_text_store.h','rsx_fp_text_drop(s,0);s->evicted++;','rsx_fp_text_drop(s,s->count-1u);s->evicted++;'),
   ('rsx_fp_text_store.h',' || s->bytes+size>RSX_FP_TEXT_BYTES',''),
   ('rsx_fp_text_store.h','s->count==RSX_FP_TEXT_ENTRIES || ','s->count+1u==RSX_FP_TEXT_ENTRIES || '),
   ('rsx_fp_text_store.h','s->entries[found]->code_bytes=code_bytes;s->bytes+=code_bytes;','s->entries[found]->code_bytes=code_bytes;'),
   ('rsx_fp_text_store.h','|| length>=RSX_FP_TEXT_BYTES/4u',''),
   ('rsx_fp_text_store.h','found>=0?s->bytes:','found>=0?0:'),
   ('rsx_fp_text_store.h','code_bytes>RSX_FP_TEXT_BYTES-base','found>=0 && code_bytes>RSX_FP_TEXT_BYTES-base'),
   ('rsx_shader_prepare_backend.h','*depth_key=rsx_fp_text_depth_key(view);','*depth_key=0;'),
   ('rsx_shader_prepare_backend.h','text.ctrl=job->ctrl;',''),
   ('rsx_shader_prepare_backend.h','text.cube_mask=job->cube_mask;',''),
   ('rsx_shader_prepare_backend.h','if(keep)fp_text_keep(&text,job->ucode,extent,hlsl,n,mask,bytes,count,&generation);',''),
   ('rsx_shader_prepare_backend.h','if(keep && SUCCEEDED(hr) && blob)','if(0)'),
   ('rsx_shader_prepare_backend.h','mask=rsx_guest_sampler_mask(hlsl);',''))):
  source=(video/name).read_text(encoding='utf-8');assert source.count(needle)==1,needle
  mutant=out/f'mutant-keep{number}';mutant.mkdir();(mutant/name).write_text(source.replace(needle,broken_text),encoding='utf-8')
  # The header that includes the store must come from the same folder.
  for other in ('rsx_fp_text_store.h','rsx_shader_prepare_backend.h'):
   if other!=name:shutil.copyfile(video/other,mutant/other)
  run([prepare(f'broken-keep{number}',[mutant]),out/f'keep-cache-mutant{number}','keep'],1)
 # RSX_SHADER_PRELOAD=1: the files in memory, and each rule of it broken once.
 exe=build(fixtures/'rsx_shader_preload.c','preload',['d3dcompiler','bcrypt']);cache=out/'preload-cache';cache.mkdir();run([exe,cache])
 h=(video/'rsx_shader_disk_cache.h').read_text(encoding='utf-8')
 for name,needle,change in [
  ('key','memcmp(p+RSX_SHADER_DISK_HEADER,key,key_bytes)','0'),
  ('payload','memcmp(check,p+56,32)','0'),
  ('keeps-removed','c->changes++;if(!c->images)return;','c->changes++;return;'),
  ('ignores-changes',' && c->changes==changes',''),
  ('frees-place','if(image->bytes)image->size=0;','if(image->bytes){image->size=0;image->bytes=NULL;}'),
  ('first-place','while(c->images[at].bytes && memcmp(c->images[at].hash,hash,32))','while(0)'),
  ('any-compiler',' && !memcmp(bytes+88,c->compiler,32)',''),
  ('any-name',' && !memcmp(bytes+24,hash,32)',''),
  ('no-limit','while(count<RSX_SHADER_DISK_IMAGES && FindNextFileW','while(FindNextFileW'),
  ('keeps-refused','if(known)rsx_shader_disk_image_drop(c,digest);',''),
  ('enters-blocked',' && rsx_disk_block_index(c,hash)==c->blocked_count',''),
  ('answers-stopped','c->images && !c->stop_reads && !copy','c->images && !copy'),
  ('store-keeps-image','            rsx_shader_disk_image_drop(c,digest);\n','')]:
  assert h.count(needle)==1,needle
  mutant=out/('mutant-preload-'+name);mutant.mkdir();(mutant/'rsx_shader_disk_cache.h').write_text(h.replace(needle,change),encoding='utf-8')
  broken=build(fixtures/'rsx_shader_preload.c','broken-preload-'+name,['d3dcompiler','bcrypt'],first=[mutant]);cache=out/('preload-cache-'+name);cache.mkdir()
  q=run([broken,cache],1);assert 'FAIL line=' in q.stderr;print('PASS preload mutant',name,'rejected:',q.stderr.strip()[:120])
 run([out/'adapter.exe',out/'adapter-cache'/'nested','preload'])
 # Actual Windows workers, shutdown/leases and exact bounded prefetch identities.
 exe=build(fixtures/'rsx_fxc_pool.c','pool');run([exe])
 exe=build(fixtures/'rsx_prefetch_seen.c','prefetch',sources=[video/'rsx_fp_decompiler.c']);run([exe])
 mutant=out/'mutant-prefetch';mutant.mkdir();h=(video/'rsx_prefetch_seen.h').read_text(encoding='utf-8')
 needle=' && !memcmp(s->bytes+p->offset,key,size)';assert needle in h
 (mutant/'rsx_prefetch_seen.h').write_text(h.replace(needle,''),encoding='utf-8')
 exe=build(fixtures/'rsx_prefetch_seen.c','broken-prefetch',first=[mutant],sources=[video/'rsx_fp_decompiler.c']);run([exe],1)
 backend=(video/'rsx_d3d12_backend.c').read_text(encoding='utf-8')
 worker=(video/'rsx_shader_pool_backend.h').read_text(encoding='utf-8')
 compile_body=function(worker,'shader_worker_compile');release_body=function(worker,'shader_worker_release')
 for forbidden in ('s_d3d','CreateGraphicsPipelineState','shader_disk_','rsx_shader_cache_','rsx_prefetch_'):
  assert forbidden not in compile_body+release_body,forbidden
 pso=function(backend,'vp_get_fp_pso');call=pso.index('fp_compile_cached(')
 # Run the production PSO lookup and submission with a recording device and real FXC.
 def section(first,stop):
  start=backend.index(first)
  return backend[start:backend.index(stop,start)]
 types=section('#define VP_FPCB_STRIDE','#define VP_VERT_STRIDE')
 types+=backend[backend.rindex('typedef struct {',0,backend.index('} VPVSEntry;')):backend.index('#include "rsx_pipeline_cache.h"')]
 types+='#include "rsx_pipeline_cache.h"\n'
 types+=section('#define RSX_DSK_DEPTH_EN','static u64 rsx_depth_stencil_key(')
 types+=section('static u32 s_pso_k[','static u32 s_fp_snap_head;')
 sampler=(video/'rsx_d3d12_sampler_tables.inc').read_text(encoding='utf-8')
 renderer=section('#define VP_FP_KEY_PARAMS','static void vp_fp_store_put(')
 renderer+='\n'.join(function(backend,name) for name in ('vp_fp_store_put','vp_fp_snap_entry','vp_fp_units','rsx_polygon_depth_bias','rsx_cmp_d3d'))
 renderer+='\n'+function(sampler,'guest_sampler_note_mask')+'\n'+pso
 template=(fixtures/'shader_text_draw.c.in').read_text(encoding='utf-8').replace('@TYPES@',types)
 def build_draw(name,body,first=()):
  path=out/(name+'.c')
  path.write_text(template.replace('@RENDERER@',body),encoding='utf-8')
  return build(path,name,['d3dcompiler','bcrypt','dxguid'],first=[*first,fixtures],
               sources=[video/'rsx_fp_decompiler.c',video/'rsx_vp_decompiler.c',video/'rsx_texture_layout.c'])
 exe=build_draw('text-draw',renderer)
 cases={'off':0,'selection':1,'worker':2,'draw':1,'late':1,'verify':0,'equal':0,
        'released':1,'locked':1,'held':1,'verify-disk':0,'off-vs':0,'on-vs':1,'off-locked':0,
        'cold-disk':0,'cold-memory':0,'cold-prefetch':0,'cold-empty':0,'sentinel':1,
        'stale-code':0,'stale-text':0,'stale-mask':0,'verify-fail':0,'verify-missing':0,'verify-empty':0,'verify-memory-fail':0,
        'ready':2,'ready-refused':2}
 stale=('stale-code','stale-text','stale-mask')
 failed=('verify-fail','verify-missing','verify-empty','verify-memory-fail')
 mismatched={'verify','verify-disk','cold-disk','cold-memory','cold-prefetch'}
 rejected={'worker','draw','late','released','locked','held','off-vs','on-vs','off-locked','ready-refused'}
 for mode,submits in cases.items():
  q=run([exe,out/('draw-cache-'+mode),mode])
  reports=[line for line in q.stderr.splitlines() if line.startswith('[FPTEXT] programs=')]
  assert len(reports)==int(not mode.startswith('off')),mode
  if reports:
   counts=dict(re.findall(r'(\w+)=(\d+)',reports[0]))
   compared=3 if mode in stale else 2 if mode in mismatched else int(mode in ('equal','cold-empty') or mode in failed)
   assert int(counts['code_hits'])==submits and int(counts['code_compared'])==compared,mode
   assert int(counts['mismatches'])==int(mode in mismatched or mode in stale),mode
   if mode in stale or mode in failed:
    assert int(counts['compared'])==2-int(mode=='verify-memory-fail'),mode
    assert q.stderr.count('[FPTEXT] mismatch fp=')==int(mode in stale) and '[FPTEXT] bytecode mismatch' not in q.stderr,mode
    assert q.stdout.count('[FP] PS compile FAIL')==int(mode in failed),mode
  assert q.stderr.count('cached PSO rejected')==int(mode in rejected),mode
  if mode in ('off-vs','on-vs'):
   assert '(FP=1 VS=1)' in q.stderr and 'VS recovery compile failed:' in q.stderr,mode
 # Count a fault only after compilation and rejection by the intended draw assertion.
 faults=(
  ('keep-rejected','worker','rsx_shader_pso_recovery.h','fp_text_reject(key->source,key->bytes);','','same(fresh_code,s_fp_text.entries'),
  ('forget-lock','locked','rsx_shader_disk_cache.h','else memcpy(c->blocked[c->blocked_count++],digest,32);','else (void)0;',
   '!s_shader_prepare.cached && worker_compiles==1'),
  ('unblock-failed-store','held','rsx_shader_disk_cache.h',
   'else{\n            rsx_shader_disk_image_drop(c,digest);\n            if(c->blocked_count)rsx_disk_unblock(c,digest);\n        }',
   'else rsx_shader_disk_image_drop(c,digest);\n        if(c->blocked_count)rsx_disk_unblock(c,digest);','!rsx_shader_disk_load(&s_shader_disk,&key,&disk,&length)'),
  ('read-overflow','held','rsx_shader_disk_cache.h','if(c->blocked_count==RSX_SHADER_DISK_BLOCKS)c->stop_reads=1;',
   'if(c->blocked_count==RSX_SHADER_DISK_BLOCKS)c->stop_reads=0;','!rsx_shader_disk_load(&s_shader_disk,&key,&bytes,&n)'),
  ('skip-repair',('verify','verify-disk'),None,'shader_reject_fp(&verify);\n                shader_store_fresh_fp(&verify,pb);','',
   's_fp_text_mismatches==1 && s_fp_text_compared==1'),
  ('publish-late','late','rsx_shader_prepare_backend.h','if(worker_generation && *worker_generation!=s_fp_text_generation){',
   'if(0){','!s_fp_text.entries[0]->code_bytes'),
  ('compare-stale','stale-code',None,'free(kept_code); kept_code = NULL; kept_bytes = 0;','',
   's_fp_text_mismatches==1 && s_fp_bytecode_hits==2'),
  ('trust-mask','stale-mask',None,'mask != kept_mask ||','',
   's_fp_text_mismatches==1 && s_fp_bytecode_hits==2'),
  ('keep-stale',('stale-code','stale-text'),None,'fp_text_repair(&text_key, uc, usize, again, m, mask);','',
   's_fp_text.count==1 && !strcmp(s_fp_text.entries[0]->text,text)'),
  ('publish-before-repair',stale,'rsx_shader_prepare_backend.h','++s_fp_text_generation;\n    rsx_fp_text_put(',
   'rsx_fp_text_put(','s_shader_prepare.cached==1 && s_fp_text.count==1 && !s_fp_text.entries[0]->code_bytes'),
  ('attach-wrong-text','stale-text','rsx_fp_text_store.h','if(!repair)return 0;','',
   '!strcmp(s_fp_text.entries[0]->text,text) && !s_fp_text.entries[0]->code_bytes'),
  ('reject-unverified',failed,None,'s_fp_bytecode_failures++;','s_fp_bytecode_failures++; shader_reject_fp(&verify);',
   '!s_d3d.vp_fp_store.count && !s_fp_text_generation'),
  ('count-unverified',failed,None,'s_fp_bytecode_failures++;','s_fp_bytecode_failures++; s_fp_text_code_compared++;',
   '!s_fp_text_code_compared && !s_fp_text_mismatches'),
  ('leak-result',('verify-fail','verify-empty'),None,'if (pb) { pb->lpVtbl->Release(pb); pb = NULL; }','',
   'refs(fresh_code)==1 && empty_releases=='),
  ('leak-diagnostic','verify-fail',None,'if (e) e->lpVtbl->Release(e);\n        /* A failed comparison',
   '/* A failed comparison','diagnostic && diagnostic->lpVtbl->Release(diagnostic)==0'),
  ('leak-candidate','verify-memory-fail',None,'if (cached) cached->lpVtbl->Release(cached);','',
   'refs(original)==2 && rsx_shader_cache_tag'),
  ('cache-failure','verify-missing',None,'if (!verify_candidate) vp_fp_store_put(&key);','vp_fp_store_put(&key);',
   '!s_d3d.vp_fp_store.count && !s_fp_text_generation'),
  ('cached-reference','verify',None,'hr = fp_compile_uncached(&verify,&pb,&e);','hr = fp_compile_cached(fp_addr,hlsl,&pb,&e);','same(expected,ps->pShaderBytecode'),
  ('skip-saved','selection',None,'kept_code && !verify_code && SUCCEEDED(D3DCreateBlob','0 && SUCCEEDED(D3DCreateBlob','same(expected,ps->pShaderBytecode'),
  ('reuse-patched','selection',None,'plain && !shader_prefetch_active ? &kept_code','!shader_prefetch_active ? &kept_code','same(expected,ps->pShaderBytecode'),
  ('submit-prefetch','selection',None,'if (shader_prefetch_active && plain && kept_bytes) return NULL;',
   'if (shader_prefetch_active && plain && kept_bytes) { s_fp_text_submits++; return NULL; }','!creates && !s_fp_text_submits && !owner_compiles'),
  ('trust-cold',('cold-disk','cold-memory','cold-prefetch'),None,'if (verify_code && SUCCEEDED(hr) && pb &&',
   'if (0 && SUCCEEDED(hr) && pb &&','same(expected,ps->pShaderBytecode'),
  ('trust-untagged','cold-memory',None,' || s_fp_bytecode_hits != hits_before','','same(expected,ps->pShaderBytecode'),
  ('compile-twice','cold-empty',None,'(s_fp_disk_origin || s_fp_bytecode_hits != hits_before)','1','creates==1 && owner_compiles==1'),
  ('reject-off-first','off-vs','rsx_shader_pso_recovery.h','reject_saved=fp_disk && fp_text_mode();',
   'reject_saved=fp_disk;','s_fp_bytecode.count==1 && !s_fp_text.count'),
  ('reject-on-last','on-vs','rsx_shader_pso_recovery.h','if(reject_saved)shader_reject_fp(&key);','',
   '!s_fp_bytecode.count && s_fp_text.count==1'),
  ('block-off','off-locked','rsx_shader_disk_cache.h','rsx_shader_disk_invalidate(c,k,0);',
   'rsx_shader_disk_invalidate(c,k,1);','rsx_shader_disk_load(&s_shader_disk,key,&bytes,&n) && same(wanted'),
  ('mask-auto','sentinel','rsx_fp_text_store.h','ctrl==RSX_FP_CTRL_AUTO ? ctrl : ctrl&0x4Eu','ctrl&0x4Eu',
   'same(expected,ps->pShaderBytecode'),
  ('merge-auto-jobs','sentinel','rsx_shader_prepare_backend.h','fp_text_mode()?rsx_fp_text_control(ctrl):(ctrl&0x4Eu)',
   'ctrl&0x4Eu','rsx_shader_prepare_fragment(code,bytes,draw_control,0,NULL)'),
  # A pipeline of an earlier session (RSX_PIPELINE_PRELOAD).
  ('pass-by-ready',('ready','ready-refused'),None,'if (pipeline_store_recipe(&pd, &recipe) && (pso = pipeline_store_take(&recipe)) != NULL)','if (0)',
   's_pipelines.taken==1'),
  ('submit-ready','ready',None,'(pso = pipeline_store_take(&recipe)) != NULL) hr = S_OK;',
   '(pso = pipeline_store_take(&recipe)) != NULL) { hr = S_OK; if (submit_kept) s_fp_text_submits++; }','s_fp_text_submits==1 && owner_compiles==refused'),
  ('keep-refused','ready-refused',None,'if (SUCCEEDED(hr) && pso && pipeline_store_recipe(&pd, &recipe)) pipeline_store_keep(',
   'if (SUCCEEDED(hr) && pso) pipeline_store_keep(','kept_recipe(refused?fresh_code:disk_code)'))
 rejected_draws=0
 rejected_modes=0
 for name,modes,header,needle,replacement,failure in faults:
  folder=out/('mutant-'+name);folder.mkdir()
  original=(video/header).read_text(encoding='utf-8') if header else renderer
  assert original.count(needle)==1,needle
  broken=original.replace(needle,replacement)
  if header:(folder/header).write_text(broken,encoding='utf-8')
  if header=='rsx_fp_text_store.h':
   # Resolve the quoted store include beside the preparation header.
   shutil.copyfile(video/'rsx_shader_prepare_backend.h',folder/'rsx_shader_prepare_backend.h')
  exe=build_draw('broken-'+name,renderer if header else broken,[folder])
  for mode in (modes,) if isinstance(modes,str) else modes:
   q=run([exe,folder/('cache-'+mode),mode],1)
   assert 'FAIL prepare line=' in q.stderr and failure in q.stderr,q.stderr
   rejected_modes+=1
  rejected_draws+=1
 print(f'PASS renderer cases={len(cases)} rejected faults={rejected_draws} mutant runs={rejected_modes}')
 assert pso.index('if(shader_prefetch_active)',call)<pso.index('shader_create_pso(')
 assert pso.index('compiles_before = s_fp_bytecode_compiles;')<call<pso.index('s_fp_bytecode_compiles != compiles_before)')<pso.index('[SHADERPREP] compiled at a draw')
 assert 'shader_prepare_draw(dr,shader_prefetch_pass);' in backend
 assert 'shader_compile_draw(dr);' in backend[backend.index('if(shader_prefetch_pass){', backend.index('shader_prepare_draw(dr,shader_prefetch_pass);')):]
 draw=function(backend,'shader_compile_draw');prepare=function(backend,'shader_prepare_draw')
 single='#define HAS_SINGLE_PSO 1\n'+function(backend,'single_pso_on') if consumer else '#define HAS_SINGLE_PSO 0'
 owner=(fixtures/'shader_owner_pool.c.in').read_text(encoding='utf-8').replace('@OWNER_DRAW@',draw).replace('@PREPARE_DRAW@',prepare).replace('@SINGLE_PSO@',single)
 source=out/'owner.c';source.write_text(owner,encoding='utf-8')
 exe=build(source,'owner',['d3dcompiler','bcrypt']);default_owner=run([exe]);run([exe,'disabled'])
 default_prefetch_exercised='SKIP' not in default_owner.stdout
 if default_prefetch_exercised:assert 'queued=0 claimed=0' not in default_owner.stdout
 if consumer:
  for mode in ['legacy-default','legacy-duplicate','legacy-single']:run([exe,mode])
 if default_prefetch_exercised:
  # Restore the exact original consumer gate. The default fixture must fail
  # specifically because no work was queued, before any owner-resolution pass.
  before='if (dr->fp_addr)'
  assert before in draw
  gate='if (dr->fp_addr && !single_pso_on())' if consumer else 'if (dr->fp_addr && !shader_prefetch_active)'
  broken_owner=owner.replace(draw,draw.replace(before,gate,1))
  broken_source=out/'owner-blocked.c';broken_source.write_text(broken_owner,encoding='utf-8')
  broken=build(broken_source,'owner-blocked',['d3dcompiler','bcrypt'])
  rejected=run([broken],1);assert 'shader_queued>0' in rejected.stderr
  result=run([exe,'wrong-owner'],1);assert '!wrong_device_thread' in result.stderr
 # Execute actual owner coordinator functions with authored COM/compiler/device objects.
 b=(video/'rsx_shader_bytecode_backend.h').read_text(encoding='utf-8');wrapper=b[b.index('static rsx_shader_cache s_fp_bytecode;'):b.index('static size_t s_vs_disk_source_bytes;')]
 wrapper+='\n#define RSX_VS_DISK_SOURCE_MAX (32u*1024u*1024u)\n'+function(b,'shader_compile_vs')+'\n'+function(b,'shader_forget_vs_source')
 b=(video/'rsx_shader_pso_recovery.h').read_text(encoding='utf-8')
 retry='\n'.join(function(b,name) for name in ('shader_retry_vs_disk','shader_store_fresh_fp','shader_create_pso'))
 template=(fixtures/'shader_cache_backend.c.in').read_text(encoding='utf-8');source=out/'recovery.c';source.write_text(template.replace('@WRAPPER@',wrapper).replace('@RETRY@',retry),encoding='utf-8')
 exe=build(source,'recovery');run([exe])
 needle='if(SUCCEEDED(hr) || (!fp_disk && !vs_disk)';assert needle in retry
 source.write_text(template.replace('@WRAPPER@',wrapper).replace('@RETRY@',retry.replace(needle,'if(1 || SUCCEEDED(hr) || (!fp_disk && !vs_disk)')),encoding='utf-8')
 exe=build(source,'broken-recovery');run([exe],1)
 # The compile log of a draw counts calls of the compiler, not misses that a worker or the disk answers.
 needle='s_fp_bytecode_misses++;HRESULT hr;';assert wrapper.count(needle)==1 and wrapper.count('s_fp_bytecode_compiles++;')==1
 source.write_text(template.replace('@WRAPPER@',wrapper.replace('s_fp_bytecode_compiles++;','').replace(needle,needle+'s_fp_bytecode_compiles++;')).replace('@RETRY@',retry),encoding='utf-8')
 exe=build(source,'broken-count');run([exe],1)
 backend=(video/'rsx_d3d12_backend.c').read_text(encoding='utf-8')
 assert '#include "rsx_shader_bytecode_backend.h"' in backend and '#include "rsx_shader_pso_recovery.h"' in backend
 assert 'fp_compile_cached(fp_addr' in backend and 'shader_create_pso(&pd,hlsl,vs_idx' in backend
 build(video/'rsx_d3d12_backend.c','backend',syntax=True)
 files=[p for p in video.glob('rsx_shader*.h')]+list(fixtures.glob('*shader*'))
 files += [video/name for name in ('rsx_fp_text_store.h','rsx_d3d12_sampler_tables.inc','rsx_d3d12_guest_sampler.h','rsx_pipeline_cache.h','rsx_texture_alias.h','rsx_texture_layout.c','rsx_vp_decompiler.c')]
 files += [video/name for name in ['rsx_fxc_pool.h','rsx_prefetch_seen.h','rsx_fp_decompiler.c','rsx_fp_decompiler.h','rsx_d3d12_backend.c']]+[fixtures/'rsx_fxc_pool.c',fixtures/'rsx_prefetch_seen.c',fixtures/'shader_prepare.c',Path(__file__)]
 result=dict(passed=True,consumer=consumer,default_prefetch_exercised=default_prefetch_exercised,default_owner_output=default_owner.stdout,commands=len(records),game_build=False,game_launch=False,private_game_inputs=False,inputs={str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in files if p.is_file()})
 result.update(renderer_cases=len(cases),renderer_faults_rejected=rejected_draws,renderer_mutant_runs=rejected_modes)
 (out/'verification.json').write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8');print('PASS shader cache/recovery; evidence:',out)
if __name__=='__main__':main()
