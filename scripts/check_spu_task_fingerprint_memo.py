"""Execute the task image fingerprint memo (SPU_TASK_FINGERPRINT_MEMO) and audit its wiring.

The fixture is the production raw hash, the production wrapper and the production memo block
of spu_workload.c, with the production cache header. Mutants must make the audit, the build or
the verify fail."""
import argparse,os,re,shutil,subprocess,sys,tempfile
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
SPU=ROOT/'vendor/ps3recomp/runtime/spu'
HEADER=SPU/'spu_fingerprint_cache.h'
WORKLOAD=SPU/'spu_workload.c'
MEMO_START='/* ---- SPU_TASK_FINGERPRINT_MEMO: the fingerprint of the task image'
LAUNCHER=ROOT/'scripts/run.py'
OPERATIONS=ROOT/'docs/OPERATIONS.md'
ARGUMENT="ap.add_argument('--spu-task-fingerprint-memo',choices=('0','1'),default='0',"
POP="env.pop('SPU_TASK_FINGERPRINT_MEMO',None)"
SET="if args.spu_task_fingerprint_memo=='1':env['SPU_TASK_FINGERPRINT_MEMO']='1'"
RECORD="if 'SPU_TASK_FINGERPRINT_MEMO' in env:record['environment']['SPU_TASK_FINGERPRINT_MEMO']=env['SPU_TASK_FINGERPRINT_MEMO']"
LINE='"[task-fp-memo] thread=%lu calls=%llu hits=%llu misses=%llu bytes=%llu "'
SECOND='if (now - m->line_us < 1000000ULL) return;'
GATE='if (!spu_fp_task_memo_on()) return spu_workload_fingerprint(data, n);'
TASK_CREATE='uint64_t fp = spu_workload_fingerprint_task(image, image_size);'
FULL_HASH='uint64_t fp = spu_workload_fingerprint(image, image_size);'
HEADER_WIRING=[
 ('const char* e = getenv("SPU_TASK_FINGERPRINT_MEMO");',1),
 ('const char* e = getenv("SPU_FINGERPRINT_CACHE");',1),
 ('if (!memcmp(e->snapshot, data, n)) { c->hits++; return e->hash; }',1),
 ('if (!mode) return raw(data, n); /* Default: no cache allocation or byte comparisons. */',1),
]
WORKLOAD_WIRING=[
 (GATE,1),
 ('spu_fp_cached_on(data, n, spu_workload_fingerprint_raw)',1),
 (TASK_CREATE,1),
 (FULL_HASH,2),   # the job chain scan and the job dispatch keep the full hash
 (LINE,1),
 (SECOND,1),
]
# name, text before, text after, fixture mode that must fail
HEADER_MUTANTS=[
 ('memo-switch-shared','const char* e = getenv("SPU_TASK_FINGERPRINT_MEMO");','const char* e = getenv("SPU_FINGERPRINT_CACHE");','on'),
 ('memo-hit-without-bytes','if (!memcmp(e->snapshot, data, n)) { c->hits++; return e->hash; }','if (e->snapshot) { c->hits++; return e->hash; }','changed'),
]
WORKLOAD_MUTANTS=[
 ('dispatch-uses-full-hash',TASK_CREATE,FULL_HASH),
 ('other-caller-uses-memo',FULL_HASH,TASK_CREATE),
 ('wrapper-ignores-switch',GATE,''),
]
MEMO_MUTANTS=[
 ('line-of-60-seconds',SECOND,'if (now - m->line_us < 60000000ULL) return;'),
 ('line-format','"[task-fp-memo] thread=','"[task-fp] thread='),
 ('line-counts-no-bytes','m->calls++; m->bytes += (unsigned long long)n;','m->calls++;'),
]
LAUNCHER_MUTANTS=[
 ('argument-lost',ARGUMENT,"ap.add_argument('--spu-task-fingerprint-memo-unused',"),
 ('pop-lost',POP,''),
 ('set-lost',SET,''),
 ('record-lost',RECORD,''),
]
def count(text,name,expected):
    found=text.count(name)
    assert found==expected,'count {} of {} is {}'.format(found,name[:70],expected)
def read(path):
    # A hosted Windows Python defaults to cp1252 and stops on the UTF-8 bytes of
    # docs/OPERATIONS.md (issue 556). The encoding is named at each text boundary.
    # No errors= handler: an invalid byte fails the check, it is never replaced.
    return path.read_text(encoding='utf-8')
def write(path,text):
    return path.write_text(text,encoding='utf-8')
# The pattern of the failure this check must never grow back.
BARE_TEXT=re.compile(r'(?:read|write)_text\(\s*\)')
def audit_self():
    assert not BARE_TEXT.search(read(Path(__file__).resolve())),\
        str(Path(__file__).resolve())+' reads or writes text with no encoding'
def encoding_probe(directory):
    # One fixture of each kind: non-ASCII UTF-8 reads, an invalid byte fails.
    name='list CROSS\u00d74 \u201c7-press\u201d'
    good=directory/'non-ascii-utf8.md'; good.write_bytes(name.encode('utf-8'))
    assert read(good)==name
    bad=directory/'invalid-byte.md'; bad.write_bytes(b'list \x9d press')
    try:read(bad)
    except UnicodeDecodeError:return
    raise AssertionError('read accepted an invalid utf-8 byte')
def audit(header,workload,workload_header,launcher,operations):
    for name,expected in HEADER_WIRING:count(header,name,expected)
    for name,expected in WORKLOAD_WIRING:count(workload,name,expected)
    count(workload_header,'uint64_t spu_workload_fingerprint_task(const void* data, size_t n);',1)
    for name in (ARGUMENT,POP,SET,RECORD):count(launcher,name,1)
    count(operations,'--spu-task-fingerprint-memo',2)
    count(operations,'SPU_TASK_FINGERPRINT_MEMO',2)
    count(operations,'[check_spu_task_fingerprint_memo.py](../scripts/check_spu_task_fingerprint_memo.py)',1)
    count(operations,'`[task-fp-memo] thread= calls= hits= misses= bytes= hit_p50_us= hit_p90_us=',1)
def rejects(check):
    # A mutant that fails its assertions, or that does not compile (-Werror), is rejected.
    try:check()
    except (AssertionError,subprocess.CalledProcessError):return True
    return False
def function(text,name):
    match=re.search(r'(?:static )?uint64_t '+name+r'\([^;]+?\)\s*\{',text)
    assert match,name
    depth=1;end=match.end()
    while depth:
        depth+=(text[end]=='{')-(text[end]=='}');end+=1
    return text[match.start():end]
def memo_block(text):
    start=text.index(MEMO_START)
    return text[start:text.index('int spu_workload_dispatch_owned(',start)]
def oracle(data):
    value=1469598103934665603  # Preserve the runtime's existing offset basis.
    for byte in data:value=((value^byte)*1099511628211)&((1<<64)-1)
    return value
SOURCE=r'''
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <stdio.h>
#include <stddef.h>
#ifdef _WIN32
#include <windows.h>
#define TEST_TLS __declspec(thread)
#else
#include <pthread.h>
#include <time.h>
#define TEST_TLS _Thread_local
#endif
#define CHECK(x) do{ if(!(x)){ fprintf(stderr,"check failed at line %d: %s\n",__LINE__,#x); return 3; } }while(0)
static TEST_TLS unsigned raw_calls,allocations,frees;
static void* allocate(size_t n){void*p=malloc(n);if(p)allocations++;return p;}
static void release(void*p){if(p)frees++;free(p);}
#define SPU_FP_ALLOC allocate
#define SPU_FP_FREE release
#include "spu_fingerprint_cache.h"
@RAW@
@WRAPPER@
@MEMO@
static void fill(unsigned char*p,size_t n){for(size_t i=0;i<n;i++)p[i]=(unsigned char)(i*37+19);}
static void pause_ms(unsigned ms){
#ifdef _WIN32
    Sleep(ms);
#else
    struct timespec ts;ts.tv_sec=ms/1000;ts.tv_nsec=(long)(ms%1000)*1000000L;nanosleep(&ts,NULL);
#endif
}
static int second_thread(void){
    /* A second thread has its own memo: its first create hashes, the others reuse. */
    unsigned char*q=malloc(8192);unsigned ok=1;
    if(!q){return 0;}fill(q,8192);raw_calls=0;
    for(unsigned i=0;i<50;i++)if(spu_workload_fingerprint_task(q,8192)!=@SMALL8@ULL)ok=0;
    if(raw_calls!=1)ok=0;
    free(q);return ok;
}
#ifdef _WIN32
static DWORD WINAPI worker(void*arg){*(int*)arg=second_thread();return 0;}
#else
static void* worker(void*arg){*(int*)arg=second_thread();return NULL;}
#endif
int main(int argc,char**argv){
    unsigned char*p;int mode_line;
    if(argc!=2){return 2;}mode_line=!strcmp(argv[1],"line");
    p=malloc(SPU_FP_MAX_BUFFER+1);CHECK(p);fill(p,SPU_FP_MAX_BUFFER+1);
    if(!strcmp(argv[1],"off")||mode_line){
        /* One line after a closed second with the memo on, no line with the memo off. */
        for(unsigned i=0;i<20;i++){CHECK(spu_workload_fingerprint_task(p,4096)==@SMALL@ULL);}
        pause_ms(1100);
        for(unsigned i=0;i<5;i++){CHECK(spu_workload_fingerprint_task(p,4096)==@SMALL@ULL);}
        CHECK(raw_calls==(mode_line?1u:25u));
        spu_fp_thread_release();
        CHECK(allocations==frees);free(p);return 0;
    }
    if(!strcmp(argv[1],"generic")){
        /* Memo off: the task path is the generic wrapper and honors that switch only. */
        for(unsigned i=0;i<100;i++){CHECK(spu_workload_fingerprint_task(p,4096)==@SMALL@ULL);}
        CHECK(raw_calls==1);
        spu_fp_thread_release();
        CHECK(allocations==frees);free(p);return 0;
    }
    if(!strcmp(argv[1],"changed")){
        /* Each changed image hashes again and equals the oracle of all its bytes, the same
         * image then reuses the hash, and an image above the cache bound always hashes. */
        static const size_t positions[]={0,15,16,63,4095};
        static const uint64_t changed[]={@CHANGED@};
        for(unsigned i=0;i<sizeof(positions)/sizeof(positions[0]);i++){
            unsigned before;p[positions[i]]^=0xa5;before=raw_calls;
            CHECK(spu_workload_fingerprint_task(p,4096)==changed[i]);
            CHECK(raw_calls==before+1);
            CHECK(spu_workload_fingerprint_task(p,4096)==changed[i]);
            CHECK(raw_calls==before+1);
        }
        {   unsigned before=raw_calls;
            for(unsigned i=0;i<10;i++){CHECK(spu_workload_fingerprint_task(p,SPU_FP_MAX_BUFFER+1)==@OVERSIZED@ULL);}
            CHECK(raw_calls==before+10);
        }
        spu_fp_thread_release();
        CHECK(allocations==frees);free(p);return 0;
    }
    if(strcmp(argv[1],"on"))return 2;
    /* on: the task path reuses the hash, the generic callers keep the full hash. */
    for(unsigned i=0;i<100;i++){CHECK(spu_workload_fingerprint_task(p,4096)==@SMALL@ULL);}
    CHECK(raw_calls==1);
    for(unsigned i=0;i<100;i++){CHECK(spu_workload_fingerprint(p+8192,4096)==@SMALL@ULL);}
    CHECK(raw_calls==101);
    spu_fp_thread_release();
    CHECK(allocations==frees);
    {
        int ok[2]={0,0};
#ifdef _WIN32
        HANDLE threads[2];
        for(unsigned i=0;i<2;i++){threads[i]=CreateThread(NULL,0,worker,ok+i,0,NULL);CHECK(threads[i]);}
        for(unsigned i=0;i<2;i++){CHECK(WaitForSingleObject(threads[i],INFINITE)==WAIT_OBJECT_0);CloseHandle(threads[i]);}
#else
        pthread_t threads[2];
        for(unsigned i=0;i<2;i++)CHECK(pthread_create(threads+i,NULL,worker,ok+i)==0);
        for(unsigned i=0;i<2;i++)CHECK(pthread_join(threads[i],NULL)==0);
#endif
        CHECK(ok[0]&&ok[1]);
    }
    free(p);return 0;
}
'''
def fixture(workload):
    raw=function(workload,'spu_workload_fingerprint_raw').replace('{','{ raw_calls++;',1)
    data=bytearray((i*37+19)&255 for i in range(262145))
    changed=[]
    for position in (0,15,16,63,4095):
        data[position]^=0xa5;changed.append(str(oracle(data[:4096]))+'ULL')
    oversized=str(oracle(data))   # the buffer of the fixture keeps the five flips
    data=bytearray((i*37+19)&255 for i in range(262145))
    return (SOURCE.replace('@RAW@',raw).replace('@WRAPPER@',function(workload,'spu_workload_fingerprint'))
            .replace('@MEMO@',memo_block(workload)).replace('@SMALL@',str(oracle(data[:4096])))
            .replace('@SMALL8@',str(oracle(data[:8192])))
            .replace('@OVERSIZED@',oversized).replace('@CHANGED@',','.join(changed)))
def build(compiler,directory,workload,header):
    source=directory/'test.c';write(source,fixture(workload))
    write(directory/'spu_fingerprint_cache.h',header)
    exe=directory/('test.exe' if os.name=='nt' else 'test')
    if os.name=='nt':command=[compiler,'/nologo','/TC','/O2','/UNDEBUG','/D_CRT_SECURE_NO_WARNINGS','/I'+str(directory),str(source),'/Fe:'+str(exe)]
    else:command=[compiler,'-std=gnu11','-O2','-UNDEBUG','-Wall','-Wextra','-Werror','-pthread','-I'+str(directory),str(source),'-o',str(exe)]
    subprocess.run(command,cwd=directory,check=True)
    return exe
def run(exe,mode,memo,generic):
    env=dict(os.environ,SPU_TASK_FINGERPRINT_MEMO=memo,SPU_FINGERPRINT_CACHE=generic,SPU_FINGERPRINT_STATS='0')
    done=subprocess.run([str(exe),mode],env=env,capture_output=True,text=True,timeout=60)
    assert done.returncode==0,mode+' rc='+str(done.returncode)+' '+done.stderr[-600:]
    return [dict(part.split('=',1) for part in line.split()) for line in re.findall(r'\[task-fp-memo\] (.*)',done.stderr)]
def check_line(lines):
    assert len(lines)==1,lines
    assert {k:lines[0][k] for k in ('calls','hits','misses','bytes')}=={'calls':'21','hits':'20','misses':'1','bytes':str(21*4096)},lines[0]
    assert lines[0]['thread'] and 0<int(lines[0]['hit_p50_us'])<=int(lines[0]['miss_p50_us'])<=10000,lines[0]
def verify(exe):
    assert run(exe,'off','0','0')==[]
    check_line(run(exe,'line','1','0'))
    run(exe,'on','1','0');run(exe,'changed','1','0');run(exe,'generic','0','1')
def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--header',type=Path,default=HEADER)
    parser.add_argument('--workload',type=Path,default=WORKLOAD)
    parser.add_argument('--workload-header',type=Path,default=SPU/'spu_workload.h')
    parser.add_argument('--launcher',type=Path,default=LAUNCHER)
    parser.add_argument('--operations',type=Path,default=OPERATIONS)
    args=parser.parse_args()
    audit_self()
    header,workload,workload_header,launcher,operations=(read(p) for p in (args.header,args.workload,args.workload_header,args.launcher,args.operations))
    audit(header,workload,workload_header,launcher,operations)
    # The header mutants keep every audited text: only the built fixture rejects them.
    for name,before,after,mode in HEADER_MUTANTS:
        assert header.count(before)==1,name
    for name,before,after in WORKLOAD_MUTANTS:
        assert rejects(lambda:audit(header,workload.replace(before,after),workload_header,launcher,operations)),name
    for name,before,after in LAUNCHER_MUTANTS:
        assert rejects(lambda:audit(header,workload,workload_header,launcher.replace(before,after),operations)),name
    assert rejects(lambda:audit(header,workload,workload_header,launcher,operations.replace('SPU_TASK_FINGERPRINT_MEMO',''))),'page-without-the-switch'
    compiler=os.environ.get('MV_CLANG') or os.environ.get('CC') or shutil.which('clang-cl' if os.name=='nt' else 'cc')
    assert compiler,'C compiler required'
    with tempfile.TemporaryDirectory() as temporary:
        directory=Path(temporary)
        encoding_probe(directory)
        exe=build(compiler,directory,workload,header)
        verify(exe)
        for name,before,after,mode in HEADER_MUTANTS:
            assert rejects(lambda:run(build(compiler,directory,workload,header.replace(before,after)),mode,'0' if mode in ('off','generic') else '1','1' if mode=='generic' else '0')),name
        for name,before,after in MEMO_MUTANTS:
            assert rejects(lambda:check_line(run(build(compiler,directory,workload.replace(before,after),header),'line','1','0'))),name
    print('PASS task image fingerprint memo: off by default, exact bytes, other callers keep the full hash, one memo per thread, counter line per second; {} header, {} memo block, {} workload, {} launcher and 1 page mutants rejected'.format(len(HEADER_MUTANTS),len(MEMO_MUTANTS),len(WORKLOAD_MUTANTS),len(LAUNCHER_MUTANTS)))
if __name__=='__main__':
    if os.name=='nt':
        sys.path.insert(0,str(Path(__file__).resolve().parent))
        from project import build_environment
        os.environ.update(build_environment())
    main()
