"""Game-free contract for the actual D3D12 indexed strip/fan upload helpers.

Compile the production functions with synthetic index/vertex adapters, not a
second implementation. Native command decoding and GPU pixels require the
separate runtime loop; this contract checks assembly and sentinel fetches.
Both strip forms run from one build: the expanded triangle list (default)
and the index buffer form of RSX_VP_IDXBUF=1 (argument "indexed").
"""
import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
PREFIX = r'''
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <stdlib.h>
typedef uint32_t u32;typedef uint64_t u64;typedef uint8_t u8;
typedef struct {float v[4];} VPSlot;
typedef struct {struct {int enabled;} vertex_attribs[16];u32 index_array_dma,begin_epoch,restart_index_enable,restart_index;} rsx_state;
#define MAX_VERTICES 4096
#define VP_VERT_STRIDE 256
static VPSlot buffer[4096*16];
static struct {void*vp_vb_mapped;u32 vp_vb_offset,vp_parity,vp_capacity;} s_d3d={buffer,0,0,MAX_VERTICES};
/* This assembly fixture stays within its authored storage. Growth has its own
 * production-path contract in check_rsx_vp_upload.py. */
static void vp_upload_reserve(u64 n){if(n>MAX_VERTICES-s_d3d.vp_vb_offset/VP_VERT_STRIDE)abort();}
uint8_t*vm_base=(uint8_t*)1;static const u32*indices;static unsigned markers_fetched;
static u32 read_guest_index(const rsx_state*s,u32 k){(void)s;return indices[k];}
static void read_vp_vertex(const rsx_state*s,u32 i,VPSlot*out){out[0].v[0]=(float)i;if(s->restart_index_enable&&((s->index_array_dma>>4)!=1||s->restart_index<=65535)&&i==s->restart_index)markers_fetched++;}
'''
CHECK = r'''
/* Argument "indexed": the index buffer form of RSX_VP_IDXBUF=1. */
static int indexed;
static rsx_vp_index_upload last;
/* One strip callback in the selected form: the corners (expanded) or the
 * distinct vertices (indexed) that it stores. */
static u32 strip(const rsx_state*s,u32 first,u32 count,int fan)
{
    last.index_count=0;last.vertex_offset=s_d3d.vp_vb_offset;
    if(!indexed)return upload_strip_vp_indexed(s,first,count,fan);
    const rsx_vp_index_upload*r=upload_strip_vp_idxbuf(s,first,count,fan);
    if(!r)return 0;
    last=*r;return r->vertices;
}
/* Guest index of corner c of the last strip call (read_vp_vertex stores it in v[0]). */
static u32 corner(u32 c)
{
    if(!indexed)return (u32)buffer[last.vertex_offset/VP_VERT_STRIDE*16+c*16].v[0];
    u32 number=last.index_bytes==2?((const uint16_t*)((const u8*)buffer+last.index_offset))[c]:((const uint32_t*)((const u8*)buffer+last.index_offset))[c];
    return (u32)buffer[last.vertex_offset/VP_VERT_STRIDE*16+number*16].v[0];
}
static int corners(const u32* want,u32 n){for(u32 c=0;c<n;++c)if(corner(c)!=want[c])return 0;return 1;}
int main(int argc,char**argv){indexed=argc>1&&!strcmp(argv[1],"indexed");rsx_state s={0};s.vertex_attribs[0].enabled=1;s.index_array_dma=16;s.begin_epoch=1;s.restart_index_enable=1;s.restart_index=65535;
const u32 two[]={0,1,2,3,4,5};
u32 input[]={0,1,2,65535,3,4,5};indices=input;u32 n=strip(&s,0,7,0);printf("%s strip emitted=%u marker_fetches=%u\n",indexed?"indexed":"enabled",n,markers_fetched);
if(n!=6||markers_fetched||!corners(two,6))return 1;if(indexed&&(last.index_count!=6||last.index_bytes!=2))return 1;
s.begin_epoch++;s_d3d.vp_vb_offset=0;u32 split=strip(&s,0,2,0);split+=strip(&s,2,2,0);split+=strip(&s,4,3,0);
/* Three callbacks: nothing, (0,1,2) then the restart, then (3,4,5). */
if(split!=6||markers_fetched)return 2;
{static const u32 want[]={3,4,5};if(!corners(want,3))return 2;}
s.begin_epoch++;s_d3d.vp_vb_offset=0;s.restart_index_enable=0;if(strip(&s,0,7,0)!=(indexed?7u:15u))return 3;if(indexed&&last.index_count!=15)return 3;
s.begin_epoch++;s_d3d.vp_vb_offset=0;s.restart_index_enable=1;s.restart_index=0xffffffff;if(strip(&s,0,7,0)!=(indexed?7u:15u))return 4;
s.begin_epoch++;s_d3d.vp_vb_offset=0;s.index_array_dma=0;u32 wide[]={0,1,2,0xffffffff,3,4,5};indices=wide;if(strip(&s,0,7,0)!=6||markers_fetched||!corners(two,6))return 5;
s.begin_epoch++;s_d3d.vp_vb_offset=0;s.index_array_dma=16;s.restart_index=65535;indices=input;if(strip(&s,0,7,1)!=6||!corners(two,6))return 6;
s.begin_epoch++;s_d3d.vp_vb_offset=0;u32 plain[]={0,1,2,3};indices=plain;if(strip(&s,0,4,0)!=(indexed?4u:6u))return 7;if(indexed&&last.index_count!=6)return 7;
if(corner(3)!=2||corner(4)!=1)return 8;
printf("PASS real indexed upload (%s): restart, split batches, disabled/width rules, fan, winding\n",indexed?"index buffer":"expanded");return 0;}
'''


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--source', type=Path, default=ROOT / 'vendor/ps3recomp/libs/video/rsx_d3d12_backend.c')
    args = ap.parse_args()
    source = args.source.resolve()
    text = source.read_text(encoding="utf-8")
    a = text.index('static u32 upload_strip_vp_indexed(')
    b = text.index('\nstatic ', a + 1)
    body = text[a:b]
    # The index buffer form of the strip (RSX_VP_IDXBUF=1) joins the build.
    ib = text.index('static const rsx_vp_index_upload* upload_strip_vp_idxbuf(')
    body += '\n' + text[ib:text.index('\n}\n', ib) + 3]
    header = source.with_name('rsx_index_strip.h')
    include = '#include "' + header.as_posix() + '"\n' if 'rsx_index_strip_push' in body else ''
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ')
    out = ROOT / 'temp/checks' / ('rsx-restart-' + stamp)
    out.mkdir(parents=True)
    c, exe = out / 'check.c', out / ('check.exe' if os.name == 'nt' else 'check')
    prefix = PREFIX
    vertex_source = source.with_name('rsx_vertex_fetch.c')
    prepared = 'rsx_vertex_fetch_prepare' in body
    if prepared:
        vertex_header = source.with_name('rsx_vertex_fetch.h')
        prefix = prefix.replace('#include <string.h>', '#include <string.h>\n#include <stdlib.h>\n#include "' + vertex_header.as_posix() + '"')
        prefix = prefix.replace('typedef struct {float v[4];} VPSlot;', 'typedef rsx_vertex_value VPSlot;')
        prefix = prefix.replace('typedef struct {struct {int enabled;} vertex_attribs[16];u32 index_array_dma,begin_epoch,restart_index_enable,restart_index;} rsx_state;', '')
        prefix = prefix.replace('const rsx_state*s,u32 i,VPSlot*out', 'const rsx_state*s,const rsx_vertex_fetch_batch*b,u32 i,VPSlot*out')
        prefix = prefix.replace('out[0].v[0]=(float)i;', 'if(b->state!=s)abort();out[0].v[0]=(float)i;')
        prefix += '\nu32 cellGcmResolveOffset(u32 o){(void)o;abort();}\nu32 cellGcmResolveLocated(int l,u32 o){(void)l;(void)o;abort();}\n'
    layout = ''
    if 'rsx_vp_layout_' in body or 'vp_put_vertex' in body:
        put_start = text.index('static void vp_put_vertex(')
        put = text[put_start:text.index('\n}\n', put_start) + 3]
        if 'read_vp_vertex_packed' in body + put:
            packed_start = text.index('static void read_vp_vertex_packed(')
            put = text[packed_start:text.index('\n}\n', packed_start) + 3] + put
        layout = ('#include "' + source.with_name('rsx_vp_layout.h').as_posix() + '"\n'
                  'static rsx_vp_layout s_vp_layout = RSX_VP_LAYOUT_FULL;\n' + put)
    profile = ''
    if 's_vertex_profile' in body:
        # The opt-in vertex counters (RSX_VERTEX_PROFILE=1) are file statics
        # next to the uploader. Carry their production declarations, disabled,
        # so the extracted function compiles unchanged.
        profile_start = text.index('/* RSX_VERTEX_PROFILE=1:')
        profile = text[profile_start:text.index('static void rsx_vertex_profile_finish(', profile_start)]
        profile += 'static double perf_now(void) { return 0.0; }\n'
    vc_io = "static struct { VPSlot* dst; u64 room; rsx_index_strip cursor; const rsx_state* owner; u32 epoch; int fan; } s_vc_io;   /* the uploaders' vertex-cache state (rsx_d3d12_backend.c) */\n" if 's_vc_io' in body else ''
    c.write_text(prefix + layout + profile + include + vc_io + body + CHECK, encoding='utf-8')
    env = os.environ.copy()
    if os.name == 'nt' and not env.get('CC'):
        from project import build_environment
        env = build_environment()
        cmd = [env['MV_CLANG'], '/nologo', str(c), '/Fe' + str(exe), '/Fo' + str(out) + os.sep]
    else:
        cmd = [env.get('CC', 'cc'), '-std=c11', '-o', str(exe), str(c)]
    if prepared:
        cmd += [str(vertex_source), ('/I' if os.name == 'nt' else '-I') + str(vertex_source.parents[2] / 'include')]
    with (out / 'build.log').open('wb') as log:
        build = subprocess.run(cmd, env=env, stdout=log, stderr=subprocess.STDOUT, timeout=120)
    inputs = [source] + ([header] if include else []) + ([vertex_source, vertex_header, source.with_name('rsx_commands.h')] if prepared else [])
    result = dict(source_hashes={str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in inputs},
                  build_returncode=build.returncode, game_inputs=False,
                  production_functions=['upload_strip_vp_indexed', 'upload_strip_vp_idxbuf'], synthetic_adapters=True,
                  runs=[])
    if build.returncode == 0:
        result['exe_sha256'] = hashlib.sha256(exe.read_bytes()).hexdigest()
        # No inherited form switch: the fixture selects the form by its argument.
        env.pop('RSX_VP_IDXBUF', None)
        for mode, argument in (('expanded', []), ('indexed', ['indexed'])):
            with (out / ('run-' + mode + '.log')).open('wb') as log:
                run = subprocess.run([str(exe), *argument], env=env, stdout=log, stderr=subprocess.STDOUT, timeout=30)
            result['runs'].append(dict(mode=mode, command=[str(exe), *argument], returncode=run.returncode))
            print(mode + ':')
            print((out / ('run-' + mode + '.log')).read_text())
    (out / 'result.json').write_text(json.dumps(result, indent=2))
    print('Evidence:', out)
    return build.returncode or any(run['returncode'] for run in result['runs'])


if __name__ == '__main__':
    sys.exit(main())
