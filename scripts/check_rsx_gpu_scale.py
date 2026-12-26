"""Game-free checks for the RSX_GPU_SCALE slower-GPU model (rsx_gpu_scale.h).

1. Compiles the production bookkeeping header with an authored fixture: off by
   default, a refused value, scale 4 with a measured 10 ms gives ready = submit
   + 40 ms, the estimate before the first measured value and after it, a
   measured value moves a ready time later and never earlier, a ring slot frees
   only at collect, a due wait is zero once its ready time passed, the buffer
   wait and the present chain of two and three buffers, the report sums. Five
   compiled header mutants must fail (default on, scale dropped, ready earlier,
   no estimate, slot not freed).
2. Audits the hooks in rsx_d3d12_backend.c and rsx_cpu_surface.inc: every real
   fence wait is followed by its hook, every submitted command list is measured
   from first to last command, each hook tests the switch once, the model uses
   the swap chain's buffer count. A prefetched copy is mapped by
   cpu_surface_prefetch_pack, after the fence wait and the modeled drain of
   cpu_surface_prefetch_take. Three audit controls must fail: two removed
   hooks and a pack before the modeled drain.
Windows also syntax-compiles the backend with clang-cl /Zs (no object, no link).
CC overrides the compiler: cl or clang-cl takes MSVC flags, anything else gcc
flags. No GPU execution, game input or performance claim."""
import datetime
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

ROOT = Path(__file__).resolve().parent.parent
VIDEO = ROOT / 'vendor/ps3recomp/libs/video'
HEADER = VIDEO / 'rsx_gpu_scale.h'
BACKEND = VIDEO / 'rsx_d3d12_backend.c'
CPU_SURFACE = VIDEO / 'rsx_cpu_surface.inc'

FIXTURE = r'''
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include "rsx_gpu_scale.h"
#define CHECK(x) do{if(!(x)){fprintf(stderr,"FAIL line %d: %s\n",__LINE__,#x);exit(1);}}while(0)
#define TPS 10000000ull                 /* 100 ns ticks */
#define MS(x) ((x)*TPS/1000)            /* x ms in ticks */
static rsx_gpu_scale g;
static unsigned batch(uint64_t target,uint64_t tick,unsigned frame){
    unsigned s=rsx_gpu_scale_take(&g);CHECK(s!=RSX_GPU_SCALE_NONE);
    rsx_gpu_scale_submit(&g,s,target,tick,frame);return s;
}
int main(void){
    double s;
    /* off by default: unset, empty, 1 and 1.0 are off, not errors */
    CHECK(RSX_GPU_SCALE_SLOTS==4);
    CHECK(rsx_gpu_scale_parse(NULL,&s)==0&&s==1.0);
    CHECK(rsx_gpu_scale_parse("",&s)==0&&s==1.0);
    CHECK(rsx_gpu_scale_parse("1",&s)==0&&s==1.0);
    CHECK(rsx_gpu_scale_parse("1.0",&s)==0&&s==1.0);
    CHECK(rsx_gpu_scale_parse(" 1.000 ",&s)==0&&s==1.0);
    CHECK(rsx_gpu_scale_parse("+1",&s)==0);
    CHECK(rsx_gpu_scale_parse("4",&s)==1&&s==4.0);
    CHECK(rsx_gpu_scale_parse(" 2.5",&s)==1&&s==2.5);
    CHECK(rsx_gpu_scale_parse("1.5e1",&s)==1&&s==15.0);
    CHECK(rsx_gpu_scale_parse("1.0000001",&s)==1&&s>1.0);
    CHECK(rsx_gpu_scale_parse("1.",&s)==0&&s==1.0);
    /* an invalid value is refused and leaves the scale at 1 */
    {static const char*bad[]={"0","0.5","0.999","-2","abc","2x","1,5","nan","inf","-inf","1e400","e5","+.","2 1",".","  ","0x","0x8"," 0X10"};
     for(unsigned i=0;i<sizeof bad/sizeof*bad;i++){double v=7.0;
        CHECK(rsx_gpu_scale_parse(bad[i],&v)==-1&&v==1.0);}}
    /* scale 4 with a measured 10 ms: ready = submit + 40 ms */
    rsx_gpu_scale_init(&g,4.0,TPS,2);
    CHECK(g.scale==4.0&&g.ticks==TPS&&g.frames==2&&g.history==1);
    CHECK(rsx_gpu_scale_estimate(&g)==0.0);                 /* nothing measured yet */
    CHECK(rsx_gpu_scale_take(&g)==0&&g.batch[0].seq==1);
    CHECK(rsx_gpu_scale_oldest(&g)==RSX_GPU_SCALE_NONE);    /* recorded, not submitted */
    rsx_gpu_scale_submit(&g,0,1,MS(1000),0);
    CHECK(g.batch[0].target==1&&g.batch[0].submit==MS(1000)&&g.batch[0].frame==0&&g.batches==1);
    CHECK(g.ready[0]==MS(1000));                            /* estimate path: 0 before the first measured value */
    CHECK(rsx_gpu_scale_due(&g,0,MS(1000))==0);
    CHECK(rsx_gpu_scale_oldest(&g)==0);
    rsx_gpu_scale_collect(&g,0,10.0);
    CHECK(g.batch[0].ms==10.0&&g.measured_ms==10.0);
    CHECK(g.ready[0]==MS(1000)+MS(40));
    CHECK(rsx_gpu_scale_due(&g,0,MS(1000))==MS(40));
    CHECK(rsx_gpu_scale_due(&g,0,MS(1000)+MS(40))==0);      /* passed: the wait is zero */
    CHECK(rsx_gpu_scale_due(&g,0,MS(1000)+MS(41))==0);
    CHECK(rsx_gpu_scale_due(&g,1,MS(1000))==0);              /* the other buffer has nothing */
    CHECK(rsx_gpu_scale_due_all(&g,MS(1000))==MS(40));
    CHECK(rsx_gpu_scale_estimate(&g)==10.0);
    CHECK(rsx_gpu_scale_oldest(&g)==RSX_GPU_SCALE_NONE&&g.batch[0].seq==0);   /* freed by collect */
    /* the estimate path: the next batch starts from the mean of the last four */
    unsigned b=batch(2,MS(2000),1);
    CHECK(b==0&&g.batch[0].seq==2);
    CHECK(g.ready[1]==MS(2000)+MS(40));                     /* 10 ms * 4 */
    CHECK(rsx_gpu_scale_due(&g,1,MS(2000)+MS(10))==MS(30));
    CHECK(rsx_gpu_scale_due_all(&g,MS(2000))==MS(40));      /* the older buffer is done */
    /* a measured value moves a ready time later, never earlier */
    rsx_gpu_scale_collect(&g,b,1.0);                        /* 1 ms measured, less than the 10 ms estimate */
    CHECK(g.ready[1]==MS(2000)+MS(40));
    CHECK(rsx_gpu_scale_due(&g,1,MS(2000)+MS(39))==MS(1));
    b=batch(3,MS(3000),1);                                  /* estimate mean(10,1) = 5.5 ms -> 22 ms */
    CHECK(g.ready[1]==MS(3000)+MS(22));
    rsx_gpu_scale_collect(&g,b,1000.0);                     /* 1000 ms measured, more than the estimate */
    CHECK(g.ready[1]==MS(3000)+MS(4000));
    CHECK(rsx_gpu_scale_due(&g,1,MS(3000))==MS(4000));
    CHECK(rsx_gpu_scale_estimate(&g)==(10.0+1.0+1000.0)/3.0);
    CHECK(g.measured_ms==1011.0&&g.batches==3);
    /* the window keeps the last four: 8, 8, 12, 12 -> 10; then 20 -> 13 */
    rsx_gpu_scale_init(&g,1.5,TPS,2);
    {static const double feed[]={8,8,12,12,20};
     for(unsigned i=0;i<5;i++){unsigned t=batch(i+1,MS(100+i),0);rsx_gpu_scale_collect(&g,t,feed[i]);
        CHECK(g.recent_n==(i<4?i+1:4));}}
    CHECK(rsx_gpu_scale_estimate(&g)==13.0);
    CHECK(g.ready[0]==MS(104)+MS(30)&&g.measured_ms==60.0&&g.batches==5);
    /* the ring frees a slot only after collect */
    rsx_gpu_scale_init(&g,4.0,TPS,2);
    for(unsigned i=0;i<RSX_GPU_SCALE_SLOTS;i++){
        unsigned t=rsx_gpu_scale_take(&g);CHECK(t==i&&g.batch[i].seq==i+1);
        rsx_gpu_scale_submit(&g,t,100+i,MS(1000+i),i&1);}
    CHECK(rsx_gpu_scale_take(&g)==RSX_GPU_SCALE_NONE);      /* full: no pair read yet */
    CHECK(rsx_gpu_scale_oldest(&g)==0);
    rsx_gpu_scale_collect(&g,0,1.0);
    CHECK(rsx_gpu_scale_oldest(&g)==1);
    CHECK(rsx_gpu_scale_take(&g)==0&&g.batch[0].seq==5);    /* only now: the freed slot, a new sequence */
    CHECK(rsx_gpu_scale_take(&g)==RSX_GPU_SCALE_NONE);
    CHECK(rsx_gpu_scale_oldest(&g)==1);                     /* the recorded batch is never the oldest */
    for(unsigned i=1;i<RSX_GPU_SCALE_SLOTS;i++){
        CHECK(rsx_gpu_scale_oldest(&g)==i);rsx_gpu_scale_collect(&g,i,2.0);}
    CHECK(rsx_gpu_scale_oldest(&g)==RSX_GPU_SCALE_NONE);
    CHECK(rsx_gpu_scale_take(&g)==1&&rsx_gpu_scale_take(&g)==2);
    /* a huge measurement saturates instead of wrapping */
    rsx_gpu_scale_init(&g,1e9,TPS,2);
    b=batch(1,UINT64_MAX-1000,0);
    CHECK(g.ready[0]==UINT64_MAX-1000);
    rsx_gpu_scale_collect(&g,b,1000000.0);
    CHECK(g.ready[0]==UINT64_MAX&&rsx_gpu_scale_due(&g,0,0)==UINT64_MAX);
    /* bad arguments keep the model usable */
    rsx_gpu_scale_init(&g,0.5,0,0);
    CHECK(g.scale==1.0&&g.ticks==1&&g.frames==1&&g.history==0);
    b=batch(1,50,7u);                                        /* frame past the buffers */
    CHECK(g.batch[b].frame==0);
    rsx_gpu_scale_collect(&g,b,-1.0);
    CHECK(g.batch[b].ms==0.0&&g.ready[0]==50&&g.measured_ms==0.0);
    CHECK(rsx_gpu_scale_present_due(&g,0)==0&&rsx_gpu_scale_due(&g,3u,0)==0);
    rsx_gpu_scale_presented(&g,3u);
    CHECK(g.presents==1);
    /* two buffers: each present waits for the batch of the previous present */
    rsx_gpu_scale_init(&g,2.0,TPS,2);
    CHECK(rsx_gpu_scale_present_due(&g,0)==0);
    b=batch(1,0,0);rsx_gpu_scale_collect(&g,b,5.0);         /* buffer 0 ready at 10 ms */
    CHECK(g.ready[0]==MS(10));
    CHECK(rsx_gpu_scale_present_due(&g,0)==0);              /* the first present does not block */
    rsx_gpu_scale_presented(&g,0);
    b=batch(2,MS(20),1);rsx_gpu_scale_collect(&g,b,7.0);    /* buffer 1 ready at 34 ms */
    CHECK(rsx_gpu_scale_present_due(&g,0)==MS(10));         /* the second present waits for the first */
    CHECK(rsx_gpu_scale_present_due(&g,MS(9))==MS(1));
    CHECK(rsx_gpu_scale_present_due(&g,MS(10))==0);
    rsx_gpu_scale_presented(&g,1);
    b=batch(3,MS(30),0);rsx_gpu_scale_collect(&g,b,5.0);    /* estimate 6 ms -> 42 ms; the measured 40 ms stays earlier */
    CHECK(g.ready[0]==MS(30)+MS(12));
    CHECK(rsx_gpu_scale_present_due(&g,MS(20))==MS(14));    /* the third present waits for the second, not the first */
    CHECK(rsx_gpu_scale_present_due(&g,MS(34))==0);
    rsx_gpu_scale_presented(&g,0);
    CHECK(rsx_gpu_scale_present_due(&g,MS(30))==MS(12));    /* the fourth present waits for the third */
    CHECK(g.presents==3&&rsx_gpu_scale_due_all(&g,MS(30))==MS(12));
    /* three buffers: the third present waits for the first, the fourth for the second */
    rsx_gpu_scale_init(&g,2.0,TPS,3);
    CHECK(g.frames==3&&g.history==2);
    for(unsigned i=0;i<3;i++){
        CHECK(rsx_gpu_scale_present_due(&g,MS(i*10))==0);   /* none of the first three blocks */
        b=batch(i+1,MS(i*10),i);rsx_gpu_scale_collect(&g,b,5.0);rsx_gpu_scale_presented(&g,i);}
    CHECK(rsx_gpu_scale_present_due(&g,0)==MS(20));         /* buffer 1, ready at 10 + 10 ms */
    CHECK(rsx_gpu_scale_present_due(&g,MS(20))==0);
    rsx_gpu_scale_presented(&g,0u);
    CHECK(rsx_gpu_scale_present_due(&g,0)==MS(30));         /* buffer 2, ready at 20 + 10 ms */
    CHECK(rsx_gpu_scale_due_all(&g,0)==MS(30));
    /* the report sums start over; the estimate and the ready times stay */
    rsx_gpu_scale_waited(&g,3.5);rsx_gpu_scale_waited(&g,0.25);
    CHECK(g.waited_ms==3.75&&g.batches==3&&g.measured_ms==15.0);
    rsx_gpu_scale_report_reset(&g);
    CHECK(g.waited_ms==0.0&&g.batches==0&&g.measured_ms==0.0);
    CHECK(rsx_gpu_scale_estimate(&g)==5.0&&g.ready[2]==MS(30)&&g.presents==4);
    puts("PASS off by default, refused values, ready = submit + ms * scale, estimate path, later only, slot frees at collect, zero due, buffer and present chain");
    return 0;
}
'''

MUTANTS = {
    'default-on': ('    if (!text) return 0;\n', '    if (!text) { *scale = 2.0; return 1; }\n'),
    'scale-dropped': ('    double t = ms * g->scale * (double)g->ticks / 1000.0;',
                      '    double t = ms * (double)g->ticks / 1000.0;'),
    'ready-earlier': ('    if (ready > g->ready[frame]) g->ready[frame] = ready;   /* later only */',
                      '    g->ready[frame] = ready;'),
    'no-estimate': ('    return g->recent_n ? sum / (double)g->recent_n : 0.0;', '    return g->recent_n ? sum * 0.0 : 0.0;'),
    'slot-not-freed': ('    g->measured_ms += ms;\n    b->seq = 0; b->target = 0;', '    g->measured_ms += ms;'),
}

# (regex, count) inside one function body of the file.
COUNTS = {
    BACKEND: {
        'wait_for_gpu': [(r'\{ gpu_scale_drained\(fi\); return 1; \}', 2)],
        'move_to_next_frame': [(r'gpu_scale_drained\(s_d3d\.frame_index\);', 1)],
        'render_frame': [(r'gpu_scale_begin\(s_d3d\.cmd_list\);', 1), (r'gpu_scale_end\(s_d3d\.cmd_list, gscale\);', 1),
                         (r'gpu_scale_submitted\(gscale, fi\);', 1), (r'gpu_scale_present_wait\(\);', 1),
                         (r'gpu_scale_presented\(fi\);', 1)],
        'gpu_scale_begin': [(r'gpu_scale_collect\(0\);\n    gpu_scale_report\(\);', 1), (r'EndQuery\(', 1)],
        'gpu_scale_end': [(r'EndQuery\(', 1), (r'ResolveQueryData\(', 1)],
        'gpu_scale_collect': [(r'->Map\(', 1), (r'->Unmap\(', 1), (r'rsx_gpu_scale_collect\(&s_gscale, slot, ms\);', 1)],
        'gpu_scale_submitted': [(r'->Signal\(', 1),
                                (r'rsx_gpu_scale_submit\(&s_gscale, slot, target, gpu_scale_now\(\), frame\);', 1)],
        'gpu_scale_drained': [(r'rsx_gpu_scale_due\(&s_gscale, frame, now\)', 1)],
        'gpu_scale_drained_all': [(r'rsx_gpu_scale_due_all\(&s_gscale, now\)', 1)],
        'gpu_scale_present_wait': [(r'rsx_gpu_scale_present_due\(&s_gscale, now\)', 1)],
        'gpu_scale_report': [(r'\[GPUSCALE\] scale=%g batches=%llu measured_ms=%.3f waited_ms=%.3f estimate_ms=%.3f', 1)],
        'gpu_scale_create': [(r'rsx_gpu_scale_init\(&s_gscale, s_gscale_scale, s_gscale_hz, FRAME_COUNT\);', 1),
                             (r'CreateQueryHeap', 1), (r'GetTimestampFrequency', 1),
                             (r'CreateWaitableTimerExW\(NULL, NULL,\s*CREATE_WAITABLE_TIMER_HIGH_RESOLUTION, TIMER_ALL_ACCESS\)', 1)],
    },
    CPU_SURFACE: {
        'cpu_surface_copy': [(r'cpu_surface_fence_wait\(\);\n    gpu_scale_drained_all\(\);', 2),
                             (r'gpu_scale_begin\(s_cpu_surface_list\);', 1), (r'gpu_scale_end\(s_cpu_surface_list,gscale\);', 1),
                             (r'gpu_scale_submitted\(gscale,s_d3d\.frame_index\);', 1)],
        'cpu_surface_prefetch_issue': [(r'gpu_scale_begin\(s_cpu_surface_prefetch_list\);', 1),
                                       (r'gpu_scale_end\(s_cpu_surface_prefetch_list,gscale\);', 1),
                                       (r'gpu_scale_submitted\(gscale,s_d3d\.frame_index\);', 1)],
        'cpu_surface_prefetch_take': [(r'gpu_scale_drained_all\(\);', 1), (r'cpu_surface_prefetch_pack\(', 1)],
        'cpu_surface_prefetch_pack': [(r'->Map\(', 1), (r'->Unmap\(', 1)],
        'cpu_surface_prefetch_retire': [(r'if\(e->generation\)cpu_surface_fence_block\([^;]*\);\n    if\(e->generation\)gpu_scale_drained_all\(\);', 1)],
    },
}
# Markers in this order inside the function body.
ORDER = {
    'render_frame': ['gpu_scale_begin(s_d3d.cmd_list);', 'phase_gpu_begin();', 'phase_gpu_end();',
                     'gpu_scale_end(s_d3d.cmd_list, gscale);', 'submit_recorded_commands();', 'gpu_scale_submitted(gscale, fi);',
                     'gpu_scale_present_wait();', '->Present(', 'gpu_scale_presented(fi);', 'move_to_next_frame(s_present_this_frame);',
                     'cpu_surface_prefetch_refresh();', 'cpu_surface_frame_complete();'],
    'move_to_next_frame': ['GetCurrentBackBufferIndex(', 'WaitForSingleObject(', 'gpu_scale_drained(s_d3d.frame_index);',
                           's_d3d.fence_values[s_d3d.frame_index] = current_fence + 1;'],
    'cpu_surface_copy': ['cpu_surface_fence_wait();', 'gpu_scale_drained_all();', 'gpu_scale_begin(s_cpu_surface_list);',
                         'gpu_scale_end(s_cpu_surface_list,gscale);', '->Close(', 'ExecuteCommandLists(',
                         'gpu_scale_submitted(', 'cpu_surface_fence_wait();', 'gpu_scale_drained_all();', '->Map('],
    'cpu_surface_prefetch_issue': ['->Reset(s_cpu_surface_prefetch_list,', 'gpu_scale_begin(', 'gpu_scale_end(',
                                   '->Close(', 'ExecuteCommandLists(', 'gpu_scale_submitted('],
    'cpu_surface_prefetch_take': ['cpu_surface_fence_block(', 'gpu_scale_drained_all();', 'cpu_surface_prefetch_pack('],
    'cpu_surface_prefetch_pack': ['->Map(', 'rsx_surface_readback_rows(', '->Unmap(', 'r->cpu_generation=generation;'],
    'cpu_surface_prefetch_retire': ['cpu_surface_fence_block(', 'gpu_scale_drained_all();', 'cpu_surface_prefetch_untrack('],
}
ORDER_FILES = {BACKEND: ('render_frame', 'move_to_next_frame'),
               CPU_SURFACE: ('cpu_surface_copy', 'cpu_surface_prefetch_issue', 'cpu_surface_prefetch_take',
                             'cpu_surface_prefetch_pack', 'cpu_surface_prefetch_retire')}
# One cached switch test opens every hook; nothing else reads the environment.
GUARDED = ['gpu_scale_begin', 'gpu_scale_drained', 'gpu_scale_drained_all', 'gpu_scale_present_wait',
           'gpu_scale_report', 'gpu_scale_presented']
WHOLE = {
    BACKEND: ['static int s_gscale_state = -1;   /* -1 unread, 0 off, 1 on */',
              '    sc_desc.BufferCount = FRAME_COUNT;',
              '#define CREATE_WAITABLE_TIMER_HIGH_RESOLUTION 0x00000002'],
}


def function_body(text, name):
    m = re.search(r'^[^\n;]*\b' + re.escape(name) + r'\s*\([^;{]*\)\s*\{', text, re.M)
    if not m:
        return None
    i = m.end(); depth = 1; n = len(text)
    while depth and i < n:            # skip comments and string/char literals
        c = text[i]
        if text.startswith('//', i):
            i = text.find('\n', i); i = n if i < 0 else i
        elif text.startswith('/*', i):
            i = text.find('*/', i + 2) + 2
        elif c in '"\'':
            i += 1
            while i < n and text[i] != c:
                i += 2 if text[i] == '\\' else 1
            i += 1
        else:
            depth += (c == '{') - (c == '}'); i += 1
    return text[m.start():i]


def function_line(text, name):
    for number, line in enumerate(text.splitlines(), 1):
        if re.search(r'\b' + re.escape(name) + r'\s*\(', line) and not line.lstrip().startswith(('/*', '*', '//')):
            if re.match(r'^(static\s+)?[A-Za-z_][\w\s\*]*\b' + re.escape(name) + r'\s*\(', line) and not line.rstrip().endswith(';'):
                return number
    return None


def audit(sources):
    problems = []
    backend = sources[BACKEND]
    for path, functions in COUNTS.items():
        text = sources[path]
        for name, rules in functions.items():
            body = function_body(text, name)
            if body is None:
                problems.append(f'{path.name}:{name}: function not found')
                continue
            for pattern, count in rules:
                if len(re.findall(pattern, body)) != count:
                    problems.append(f'{path.name}:{name}: {pattern!r} expected {count}')
    for path, names in ORDER_FILES.items():
        for name in names:
            body = function_body(sources[path], name) or ''
            at, pos = [], 0
            for marker in ORDER[name]:      # each marker after the previous one
                k = body.find(marker, pos); at.append(k); pos = k + len(marker)
            if min(at) < 0:
                problems.append(f'{path.name}:{name}: markers out of order: ' +
                                ', '.join(f'{m}@{a}' for m, a in zip(ORDER[name], at)))
    for name in GUARDED:
        body = function_body(backend, name) or ''
        if not re.search(r'\{\n    if \(!gpu_scale_on\(\)\) return( RSX_GPU_SCALE_NONE)?;', body) and \
                'if (gpu_scale_on()) rsx_gpu_scale_presented' not in body:
            problems.append(f'{BACKEND.name}:{name}: no single cached switch test')
    on = function_body(backend, 'gpu_scale_on') or ''
    for line in ['rsx_gpu_scale_parse(rsx_env_once("RSX_GPU_SCALE"), &s_gscale_scale)',
                 's_gscale_state = 0;', 'else if (parsed > 0 && gpu_scale_create()) s_gscale_state = 1;',
                 'return s_gscale_state == 1;']:
        if line not in on:
            problems.append(f'{BACKEND.name}:gpu_scale_on: missing {line!r}')
    if backend.count('rsx_env_once("RSX_GPU_SCALE")') != 1 or backend.count('rsx_gpu_scale_parse(') != 1:
        problems.append(f'{BACKEND.name}: the switch must be read and parsed once')
    collect = function_body(backend, 'gpu_scale_collect') or ''
    if 's_phase_readback' in collect or 's_phase_query' in collect:
        problems.append(f'{BACKEND.name}:gpu_scale_collect: must use its own ring, not the phase readback')
    for line in WHOLE[BACKEND]:
        if backend.count(line) != 1:
            problems.append(f'{BACKEND.name}: {line!r} expected once')
    a, b = backend.index('#include "rsx_slot_pool.h"\n'), backend.index('#include "rsx_gpu_scale.h"\n')
    if b - a != len('#include "rsx_slot_pool.h"\n'):
        problems.append(f'{BACKEND.name}: rsx_gpu_scale.h is not included next to rsx_slot_pool.h')
    return problems


def run_fixture(out, label, header):
    d = out / label
    d.mkdir()
    (d / 'rsx_gpu_scale.h').write_text(header, encoding='utf-8')
    (d / 'check.c').write_text(FIXTURE, encoding='utf-8')
    exe = d / ('check.exe' if os.name == 'nt' else 'check')
    env = os.environ.copy()
    cc = env.get('CC')
    msvc = Path(cc or 'cl').stem.lower() in ('cl', 'clang-cl') or (not cc and os.name == 'nt')
    if msvc:
        if os.name == 'nt':
            from project import build_environment
            env.update(build_environment())
            cc = cc or env['MV_CLANG']
        cmd = [cc, '/nologo', '/D_CRT_SECURE_NO_WARNINGS', '/O2', '/std:c17', '/W4', '/WX', '/I' + str(d),
               str(d / 'check.c'), '/Fe' + str(exe), '/Fo' + str(d) + os.sep]
    else:
        cc = cc or shutil.which('cc')
        cmd = [cc, '-std=gnu11', '-O2', '-Wall', '-Wextra', '-Werror', '-I' + str(d), '-o', str(exe),
               str(d / 'check.c'), '-lm']
    b = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=180)
    record: dict = dict(command=cmd)
    if b.returncode:
        record.update(build=b.returncode, log=(b.stdout + b.stderr)[-2500:])
        return record
    r = subprocess.run([str(exe)], capture_output=True, text=True, timeout=60)
    record.update(build=0, returncode=r.returncode, output=(r.stdout + r.stderr).strip())
    return record


def syntax_compile(env):
    video = ROOT / 'vendor/ps3recomp'
    command = [env['MV_CLANG'], '/nologo', '/std:c17', '/Zs', '/D_CRT_SECURE_NO_WARNINGS']
    command += ['/I' + str(video / part) for part in ('include', 'runtime', 'libs', 'libs/video')]
    command += [str(BACKEND.resolve())]
    b = subprocess.run(command, env=env, cwd=ROOT, capture_output=True, text=True, timeout=300)
    return dict(command=command, returncode=b.returncode, output=(b.stdout + b.stderr)[-4000:])


def main():
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ')
    out = ROOT / 'temp/checks' / ('rsx-gpu-scale-' + stamp)
    out.mkdir(parents=True)
    header = HEADER.read_text(encoding='utf-8')
    sources = {BACKEND: BACKEND.read_text(encoding='utf-8'), CPU_SURFACE: CPU_SURFACE.read_text(encoding='utf-8')}
    report: dict = dict(game_inputs=False, mutants={}, audit_controls=[], hook_lines={})
    ok = True
    raw = audit(sources)
    report['audit'] = raw
    print('audit: ' + ('every wait and submit hooked' if not raw else 'MISSING ' + '; '.join(raw)))
    ok &= not raw
    take_drain = '    gpu_scale_drained_all();   /* RSX_GPU_SCALE: the modeled time of the copy and of the batches it runs behind */\n'
    take_pack = '    cpu_surface_prefetch_pack(e,r,r->gpu_generation);e->used++;cpu_surface_view_update(r);\n'
    for name, path, line, by in [
            ('present-wait-removed', BACKEND, '        gpu_scale_present_wait();\n', ''),
            ('copy-wait-removed', CPU_SURFACE,
             '    gpu_scale_drained_all();   /* RSX_GPU_SCALE: the modeled time of the copy */\n', ''),
            ('take-packs-before-drain', CPU_SURFACE, take_drain + take_pack, take_pack + take_drain)]:
        assert sources[path].count(line) == 1, name
        changed = dict(sources)
        changed[path] = sources[path].replace(line, by, 1)
        caught = bool(audit(changed))
        report['audit_controls'].append(dict(name=name, caught=caught))
        print(f'audit control {name}: ' + ('caught' if caught else 'MISSED'))
        ok &= caught
    for path, functions in COUNTS.items():
        for name in functions:
            report['hook_lines'][f'{path.name}:{name}'] = function_line(sources[path], name)
    prod = run_fixture(out, 'production', header)
    report['production'] = prod
    print(prod.get('output') or prod.get('log'))
    ok &= prod.get('build') == 0 and prod.get('returncode') == 0
    for name, (old, new) in MUTANTS.items():
        assert header.count(old) == 1, name
        rec = run_fixture(out, 'mutant-' + name, header.replace(old, new))
        killed = rec.get('build') == 0 and rec.get('returncode') != 0
        report['mutants'][name] = dict(killed=killed, record=rec)
        print(f'mutant {name}: {"killed" if killed else "BUILD FAILED" if rec.get("build") else "SURVIVED"}')
        ok &= killed
    if os.name == 'nt':
        from project import build_environment
        syntax = syntax_compile(build_environment())
        report['syntax'] = syntax
        print('backend /Zs: ' + ('exit 0' if syntax['returncode'] == 0 else f'exit {syntax["returncode"]}\n' + syntax['output']))
        ok &= syntax['returncode'] == 0
    else:
        print('backend /Zs: clang-cl runs on Windows')
    (out / 'result.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print('PASS' if ok else 'FAIL', out)
    return 0 if ok else 1


if __name__ == '__main__':
    raise SystemExit(main())
