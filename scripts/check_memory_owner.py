"""Memory that the title gives to a new owner: nothing of the old render targets comes back (vm_memory_given).

The renderer keeps the picture of a target on the GPU and writes it to guest memory when a CPU access needs it. The
allocator of the title reports each old block whose memory it hands out again (src/motorstorm/graphics_memory.cpp, see
check_graphics_memory.py). From then on no target of that block may write its picture over the new data, pass for a
texture or a target of the new owner, or keep the marks that send each access of its pages a slow way.

On Windows this check compiles the complete D3D12 backend with scripts/fixtures/rsx_memory_owner.c and draws authored
frames on the software adapter: one process for each case, with the default switches, with those of a race and with
RSX_CPU_SURFACE_PROFILE=1, and two cases without the views of the targets. Broken versions of the sources must fail in
the case that names their fault. Elsewhere only the texts of the broken versions are checked. No game input; no
performance claim.
Run: python scripts/check_memory_owner.py [--hardware] [--no-broken]
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent.parent
VENDOR = ROOT / 'vendor/ps3recomp'
VIDEO = VENDOR / 'libs/video'
FIXTURE = ROOT / 'scripts/fixtures/rsx_memory_owner.c'
INCLUDES = (VIDEO, VENDOR / 'include', VENDOR / 'runtime', VENDOR / 'libs')
UNITS = ('rsx_commands.c', 'rsx_dispatch.c', 'rsx_fp_decompiler.c', 'rsx_vp_decompiler.c', 'rsx_texture_layout.c',
         'rsx_vertex_fetch.c', 'rsx_vertex_compact.c', 'rsx_fps_stats.c', 'rsx_capture_event.c')
LIBRARIES = ('d3d12.lib', 'dxgi.lib', 'dxguid.lib', 'd3dcompiler.lib', 'user32.lib', 'gdi32.lib', 'bcrypt.lib')
JOBS = 4

DEFAULT = {'RSX_HEADLESS': '1', 'RSX_DEPTH_ALIAS': '1', 'RSX_RT_CUBE': '1'}
RACE = {**DEFAULT, 'RSX_CPU_SURFACE_FAST': '1', 'RSX_CPU_SURFACE_SNAPSHOT_FAST': '1', 'RSX_DRAIN_OVERLAP': '1',
        'RSX_BATCHES_IN_FLIGHT': '2', 'RSX_DEPTH_TEXTURE': '1', 'RSX_DEPTH_READ_KEEP': '1', 'RSX_TEXTURE_RETENTION': '1',
        'RSX_VP_COMPACT': '1'}
PROFILE = {**DEFAULT, 'RSX_CPU_SURFACE_PROFILE': '1'}
NO_VIEWS = {**DEFAULT, 'RSX_CPU_SURFACE_WRITE_SYNC': '0'}   # no client reads the views of the targets, so nobody keeps them
CASES = ('read', 'store', 'snapshot', 'retire', 'size', 'same', 'recorded', 'first', 'small', 'evicted', 'published', 'queue',
         'busy', 'neighbour', 'edges', 'again', 'copies', 'depth', 'cube', 'nothing', 'late', 'behind', 'between', 'prompt')
RUNS = [(case, name, switches) for name, switches, cases in (
    ('default', DEFAULT, CASES), ('race', RACE, CASES), ('profile', PROFILE, CASES), ('no views', NO_VIEWS, ('first', 'small')))
    for case in cases]
OF_THE_CASE = {'late': {'RSX_CPU_SURFACE_FLUSH': '0'}, 'copies': {'RSX_DEFORM_SHADOW': '1'}}   # what such a case is about

SURFACE, DEFORM, BACKEND = 'rsx_cpu_surface.inc', 'rsx_deform_surface.inc', 'rsx_d3d12_backend.c'
MATCHED = '        if(s_cpu_surface_profile_active)s_cpu_surface_profile_active->matched++;'
# name: file, text, broken text, case, switches, a part of what the fixture says
BROKEN = {
    'nothing is forgotten': (
        SURFACE, 'else if(request->write==CPU_SURFACE_GIVEN)cpu_surface_forget(request->address,request->bytes);',
        'else if(request->write==CPU_SURFACE_GIVEN){}', 'read', DEFAULT, 'an old target is left'),
    'the old pictures land first': (
        SURFACE, '        r->cpu_generation=r->gpu_generation;   /* nothing of it lands */\n', '',
        'neighbour', DEFAULT, 'bytes behind the block are those of an old picture'),
    'the marks stay': (SURFACE, '    cpu_surface_unmark(address,last);\n', '', 'read', DEFAULT, 'pages keep a mark'),
    'the marks behind the block stay': (
        SURFACE, '        if(behind>last)last=behind;\n', '', 'neighbour', DEFAULT, 'pages keep a mark'),
    'the marks of a neighbour end': (
        SURFACE, '        if(held){page=held;continue;}\n', '',
        'neighbour', DEFAULT, 'pages of the live target before the block have a mark'),
    'a target that only reaches into the block goes': (
        SURFACE, 'if(!r->res || !r->cpu_address || r->cpu_address<address || r->cpu_address>=end)continue;',
        'if(!r->res || !r->cpu_address || (u64)r->cpu_address+(u64)r->cpu_pitch*r->h<=address || r->cpu_address>=end)continue;',
        'neighbour', DEFAULT, 'a live neighbour is gone'),
    'the first target of the next block goes': (
        SURFACE, 'r->cpu_address<address || r->cpu_address>=end)continue;', 'r->cpu_address<address || r->cpu_address>end)continue;',
        'edges', DEFAULT, 'target 3 of 4 is gone, but it lives'),
    'a neighbour keeps the mark of the page behind it': (
        SURFACE, '(u64)r->cpu_pitch*r->h-1)>>12)+1;\n            if(first<=page', '(u64)r->cpu_pitch*r->h)>>12)+1;\n            if(first<=page',
        'edges', DEFAULT, 'the page of target 1 of 4 has 1 marks'),
    'an old target goes without a wait for the GPU': (
        SURFACE, '        if(!gone++)wait_for_gpu_required();\n', '        gone++;\n',
        'busy', DEFAULT, 'the old targets go before the GPU has passed their last frame'),
    'the CPU buffer of the map stays': (
        SURFACE, '    if(s_cpu_surface_deform.given)s_cpu_surface_deform.given(address,bytes);\n', '',
        'read', DEFAULT, 'the CPU buffer of the old map is left'),
    'the copies of the shadow mode keep the size of the old map': (
        DEFORM, 'int resized = s->width && (', 'int resized = live && (',
        'copies', DEFAULT, 'the next map has the copies of the old one'),
    'a report without a look at the recorded draws': (
        SURFACE, 'int wanted=(listed&1) || cpu_surface_pending_overlaps(address,bytes) || '
                 'cpu_surface_view_load(&s_cpu_surface_pending_sequence)!=listed;',
        'int wanted=(listed&1)!=0;', 'first', DEFAULT, 'an old target is left'),
    'a report without a look at the targets': (
        SURFACE, 'for(u64 i=views>>CPU_SURFACE_VIEW_COUNT;i && !wanted;i--,v++)', 'for(u64 i=0;i && !wanted;i--,v++)',
        'small', DEFAULT, 'an old target is left'),
    'a report without a look at the marks': (
        SURFACE, '!wanted && page<behind;page++)wanted=vm_read_sync_page(page);', '!wanted && page<behind;page++){}',
        'evicted', DEFAULT, 'pages keep a mark'),
    'a report without a look at the depth buffers': (
        SURFACE, 'for(u32 i=0;i<s_d3d.depth_cache.count && !wanted;i++) {', 'for(u32 i=0;i<0 && !wanted;i++) {',
        'depth', DEFAULT, 'after the report the texture unit gives 11223344 for depth buffer 1'),
    'a report without a look at the first byte of a depth buffer': (
        SURFACE, 'wanted=zeta>=address && ', 'wanted=zeta>address && ',
        'depth', DEFAULT, 'a block with one depth buffer: the texture unit gives 0F1E2D3C'),
    'a report that takes the marks of the neighbours': (
        SURFACE, 'part=views?4095u:0;', 'part=0;', 'nothing', DEFAULT, 'the report of a block without a target waits'),
    'a report that takes only whole pages without views': (
        SURFACE, 'part=views?4095u:0;', 'part=4095u;', 'small', NO_VIEWS, 'an old target is left'),
    'an old depth buffer stays': (
        SURFACE, 'if(zeta>=address && zeta<end)s_d3d.depth_cache.surfaces[i].initialized=0;', '(void)zeta;',
        'depth', DEFAULT, 'after the report the texture unit gives 11223344 for depth buffer 1'),
    'an old depth buffer at the first byte stays': (
        SURFACE, 'if(zeta>=address && zeta<end)', 'if(zeta>address && zeta<end)',
        'depth', DEFAULT, 'after the report the texture unit gives 11223344 for depth buffer 1'),
    'a live depth buffer before the block goes': (
        SURFACE, 'if(zeta>=address && zeta<end)', 'if(zeta<end)', 'depth', DEFAULT, 'for depth buffer 0, not 12345678'),
    'a live depth buffer behind the block goes': (
        SURFACE, 'if(zeta>=address && zeta<end)', 'if(zeta>=address)', 'depth', DEFAULT, 'for depth buffer 3, not 0F1E2D3C'),
    'no mark for a recorded draw': (
        SURFACE, '            (void)rsx_read_sync_memo_mark(&s_cpu_surface_mark_memo,address,(u64)pitch*rows);\n',
        '            (void)rows;\n', 'again', DEFAULT, 'a load does not wait for the recorded draw'),
    'a recorded draw marks its first colour target only': (
        SURFACE, 'if((i?draw->rt_mrt[i-1]:draw->rt_off) && rows', 'if(!i && draw->rt_off && rows',
        'again', DEFAULT, 'a second colour target has no mark while its draw is recorded'),
    'the memo of the marks is not cleared': (
        SURFACE, '    rsx_read_sync_memo_clear(&s_cpu_surface_mark_memo);\n', '',
        'again', DEFAULT, 'a store does not wait for the recorded draw'),
    'a report ends while a draw is recorded': (
        SURFACE, 'if(given?s_d3d.draw_count || (!snapshot_boundary && cpu_surface_given_early(r))',
        'if(given?(!snapshot_boundary && cpu_surface_given_early(r))',
        'recorded', DEFAULT, 'the report ends while a draw to an old target is recorded'),
    'the end of the FIFO does not serve a report': (
        SURFACE, 'if(r->snapshot_ranges || r->write==CPU_SURFACE_GIVEN){pending=1;break;}',
        'if(r->snapshot_ranges){pending=1;break;}', 'recorded', DEFAULT, 'the report does not end'),
    'a report does not wait for the FIFO': (
        SURFACE, 'return request->write==CPU_SURFACE_GIVEN && GetTickCount64()-request->queued_ms<CPU_SURFACE_GIVEN_MS;',
        '(void)request;return 0;', 'published', DEFAULT, 'the report ends before the walker read every command'),
    'the requests behind a report wait with it': (
        SURFACE, 'kept=r;link=&r->next;continue;', 'kept=r;link=&r->next;if(given){while(*link){kept=*link;link=&kept->next;}break;}continue;',
        'queue', DEFAULT, 'a load and a store behind the report do not end'),
    'a recorded draw serves a report as a store': (
        SURFACE, 'if(request->write==CPU_SURFACE_GIVEN || cpu_surface_pending_overlaps(request->address,request->bytes)){kept=request;',
        'if(cpu_surface_pending_overlaps(request->address,request->bytes)){kept=request;',
        'published', DEFAULT, 'the report ends at a recorded draw'),
    'a report does not end the batch': (
        SURFACE, 'wanted=(request->write==CPU_SURFACE_GIVEN && !cpu_surface_given_early(request)) || (s_cpu_surface_flush',
        'wanted=(s_cpu_surface_flush', 'late', DEFAULT, 'the report waits for a frame that the game thread cannot end'),
    'RSX_CPU_SURFACE_FLUSH=0 keeps the batch open for a report': (
        SURFACE, 'static int cpu_surface_flush_wanted(int at_pump) {\n',
        'static int cpu_surface_flush_wanted(int at_pump) {\n    if(!s_cpu_surface_flush)return 0;\n',
        'late', DEFAULT, 'the report waits for a frame that the game thread cannot end'),
    'the old cubes fill the list': (
        SURFACE, '    rt_cube_forget(address,end);   /* also a cube whose face 0 left the pool before */\n', '',
        'cube', DEFAULT, 'track 0: 6 places of the list hold an old cube'),
    'an old cube keeps its place': (
        BACKEND, 's_rt_cube[i] = s_rt_cube[--s_rt_cube_n];', 's_rt_cube[i++].res = NULL;',
        'cube', DEFAULT, 'track 0: 6 places of the list hold an old cube'),
    'a cube goes only with its first face': (
        SURFACE, '    rt_cube_forget(address,end);   /* also a cube whose face 0 left the pool before */\n',
        '    if(off_rt_find(address-0xC0000000u)>=0)rt_cube_forget(address,end);\n',
        'cube', DEFAULT, 'track 0: 6 places of the list hold an old cube'),
    'a new target takes its first picture from main memory': (
        BACKEND, 'u32 src = guest_address && guest_address != 0xFFFFFFFFu ? guest_address : cellGcmResolveOffset(off);',
        'u32 src = cellGcmResolveOffset(off);', 'size', DEFAULT, 'texels of the new target are those of an old picture'),
    'an access is served while its draw is only recorded': (
        SURFACE, 's_cpu_surface_flush && s_d3d.draw_count && cpu_surface_pending_overlaps(r->address,r->bytes)', '0',
        'between', DEFAULT, 'an access is served while a draw to its picture is only recorded'),
    'a report waits for a snapshot in the service': (
        SURFACE, 'if(given?s_d3d.draw_count', 'if(given?behind || s_d3d.draw_count', 'behind', DEFAULT, 'the report waits for the snapshot in front of it'),
    'a report behind a snapshot does not end the batch': (
        SURFACE, 'if(behind && request->write!=CPU_SURFACE_GIVEN)continue;', 'if(behind)break;',
        'behind', DEFAULT, 'the report waits for the snapshot in front of it'),
    'the profile does not count a dropped target': (
        SURFACE, MATCHED + '   /* the retire counts a hit */\n', '', 'read', PROFILE, 'profile accounting'),
    'the profile does not count the picture under a store': (
        SURFACE, MATCHED + '\n        cpu_surface_copy(r);', '        cpu_surface_copy(r);', 'store', PROFILE, 'profile accounting'),
    'a queued store is served as a load': (
        SURFACE, 'if(ready->write)cpu_surface_write(ready->address,ready->bytes);else cpu_surface_read(ready->address,ready->bytes);',
        'cpu_surface_read(ready->address,ready->bytes);', 'prompt', DEFAULT, 'beside the stored word is an older picture'),
}


def broken_source(name):
    """The file of a broken version and its text."""
    file, before, after = BROKEN[name][:3]
    text = (VIDEO / file).read_text(encoding='utf-8').replace('\r\n', '\n')
    assert text.count(before) == 1, f'{name}: the text to break is {text.count(before)} times in {file}'
    return file, text.replace(before, after)


def compile_c(environment, *arguments):
    command = [environment['MV_CLANG'], '/nologo', '/TC', '/std:c17', '/w', '/D_CRT_SECURE_NO_WARNINGS', *map(str, arguments)]
    done = subprocess.run(command, env=environment, capture_output=True, text=True, errors='replace', timeout=600)
    if done.returncode:
        raise RuntimeError((done.stdout + done.stderr)[-6000:])


def build_unit(environment, work, name):
    compile_c(environment, '/O1', *[f'/I{path}' for path in INCLUDES], '/c', VIDEO / name, f'/Fo{work / name}.obj')
    return work / f'{name}.obj'


def build_frames(environment, work, units, broken=None):
    """The fixture with the backend in it. The include path finds the files of `work` first."""
    work.mkdir(parents=True)
    if broken:
        file, text = broken_source(broken)
        for name in (BACKEND, SURFACE, DEFORM):   # all three: a quoted include looks beside the file that has it
            (work / name).write_text(text if name == file else (VIDEO / name).read_text(encoding='utf-8'), encoding='utf-8')
    exe = work / 'frames.exe'
    compile_c(environment, '/Od' if broken else '/O1', *[f'/I{path}' for path in (work, *INCLUDES)], FIXTURE, *units,
              f'/Fo{work}{os.sep}', f'/Fe{exe}', '/link', *LIBRARIES)
    return exe


def run_case(environment, exe, case, switches, hardware=False):
    """What the fixture finds wrong, or nothing."""
    env = {key: value for key, value in environment.items() if not key.startswith(('RSX_', 'GCM_', 'CELLMARK_', 'D3D12_'))}
    env.update(switches)
    env.update(OF_THE_CASE.get(case, {}))
    if not hardware:
        env['RSX_D3D12_WARP'] = '1'
    try:
        done = subprocess.run([str(exe), case], cwd=exe.parent, env=env, capture_output=True, text=True, errors='replace', timeout=240)
    except subprocess.TimeoutExpired:
        return 'no end after 240 s'
    if done.returncode == 0 and f'PASS {case}' in done.stderr:
        return ''
    lines = done.stderr.splitlines()
    wrong = [f'{line}\n  {lines[i - 1]}' if i and 'gave up' in line else line for i, line in enumerate(lines) if line.startswith('FAIL')]
    return '\n'.join(wrong[:12]) or f'exit {done.returncode & 0xFFFFFFFF:#x}: ' + done.stderr[-1500:]


def check_frames(environment, root, hardware, names):
    with ThreadPoolExecutor(JOBS) as pool:
        (root / 'units').mkdir()
        units = list(pool.map(lambda name: build_unit(environment, root / 'units', name), UNITS))
        exe = build_frames(environment, root / 'frames', units)
        found = list(pool.map(lambda run: run_case(environment, exe, run[0], run[2], hardware), RUNS))
        wrong = [f'{case} ({name} switches):\n{text}' for (case, name, _), text in zip(RUNS, found) if text]
        assert not wrong, '\n'.join(wrong)
        print(f'{len(CASES)} cases pass in {len(RUNS)} runs', flush=True)

        def broken(name):
            exe = build_frames(environment, root / f'broken{names.index(name)}', units, name)
            return run_case(environment, exe, *BROKEN[name][3:5])
        for name, text in zip(names, pool.map(broken, names)):
            assert text.startswith('FAIL') and BROKEN[name][5] in text, f'"{name}" does not give "{BROKEN[name][5]}":\n{text}'
            print(f'broken version caught by {BROKEN[name][3]}: {name}', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--hardware', action='store_true', help='draw the frames on the graphics card')
    parser.add_argument('--no-broken', action='store_true', help='skip the broken versions')
    args = parser.parse_args()
    for name in BROKEN:
        broken_source(name)
    if os.name != 'nt':
        print(f'PASS memory owner: {len(BROKEN)} broken versions fit the sources (no frames here: D3D12 needs Windows)')
        return
    import project
    names = [] if args.no_broken else list(BROKEN)
    with tempfile.TemporaryDirectory(prefix='memory-owner-', ignore_cleanup_errors=True) as directory:
        check_frames(project.build_environment(), Path(directory), args.hardware, names)
    print(f'PASS memory owner: {len(CASES)} cases in {len(RUNS)} runs on the {"graphics card" if args.hardware else "software adapter"}, '
          f'{len(names)} broken versions caught')


if __name__ == '__main__':
    sys.exit(main())
