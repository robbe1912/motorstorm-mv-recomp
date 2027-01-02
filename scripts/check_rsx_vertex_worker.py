#!/usr/bin/env python3
"""Check the vertex helper threads (RSX_VERTEX_WORKER).

The production file rsx_vertex_worker.inc and vc_fill_queue of the backend run with the production vertex fetch:
queued array, quad, list, strip and fan draws must give the bytes of a plain conversion by the rule of the RSX with 1,
2 and 4 helpers, the number of vertices must be right at once, and after a drain the guest arrays and the RSX state may
change. The copy engine, which has a route of its own, runs with authored memory: the jobs end before its first byte.
Text checks hold the drain points: labels, reference count, GET, reports, 2D methods, submit, growth of the
upload ring, joined draws, a new arena and the comparison of the cache. Mutants of both must fail."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent.parent
VIDEO = ROOT / 'vendor/ps3recomp/libs/video'
INCLUDE = ROOT / 'vendor/ps3recomp/include'
FIXTURE = ROOT / 'scripts/fixtures/rsx_vertex_worker.c'
WORKER = VIDEO / 'rsx_vertex_worker.inc'
COPY = ROOT / 'scripts/fixtures/rsx_copy_progress.c'
COPY_CALL = '      rsx_before_progress(RSX_PROGRESS_GUEST_WRITE);\n      if (!pitched) {'
COPY_MUTANTS = {
    'the copy does not wait': (COPY_CALL, '      if (!pitched) {'),
    'only a straight copy waits': (COPY_CALL, '      if (!pitched) rsx_before_progress(RSX_PROGRESS_GUEST_WRITE);\n      if (!pitched) {'),
    'the jobs end after the copy': ('    { static int n = 0;\n', '    rsx_before_progress(RSX_PROGRESS_GUEST_WRITE);\n    { static int n = 0;\n'),
}

# (file, text that must be there once)
DRAINS = [
    ('rsx_commands.c', '''        rsx_before_progress(RSX_PROGRESS_LABEL);
        vm_write32(VM_HLE_INJECT_BASE + (s_sem_off & 0x00FFFFFFu), val);'''),
    ('rsx_commands.c', '''        rsx_before_progress(RSX_PROGRESS_LABEL);
        vm_write32(VM_HLE_INJECT_BASE + (s_sem_off & 0x00FFFFFFu), data);'''),
    ('rsx_commands.c', '''        rsx_before_progress(RSX_PROGRESS_REFERENCE);
        g_rsx_last_reference = data;'''),
    ('cellGcmSys.c', '''                        rsx_before_progress(RSX_PROGRESS_LABEL);
                        vm_write32(la, v);'''),
    ('cellGcmSys.c', '''    rsx_before_progress(RSX_PROGRESS_GET);
    g_gcm_fifo_drained_ea = gcm_io2ea(s_fifo_getoff);'''),
    ('cellGcmSys.c', '''                        rsx_before_progress(RSX_PROGRESS_LABEL);
                        if (idx < CELL_GCM_MAX_REPORT_COUNT) {'''),
    ('cellGcmSys.c', '''static void gcm_2d_method(u32 subch, u32 method, u32 data)
{
    rsx_before_progress(RSX_PROGRESS_GUEST_WRITE);'''),
    ('rsx_d3d12_backend.c', '''    double _rf0 = perf_on() ? perf_now() : 0.0;
    vertex_worker_drain(0);'''),
    ('rsx_d3d12_backend.c', '''    (void)context;
    vertex_worker_drain(1);   /* the caller copies the old buffer */'''),
    ('rsx_d3d12_backend.c', '''    vp_upload_reserve_bytes(prior_bytes + (rec_buf ? cur_bytes : 0));
    VC_DRAIN(VW_READ);   /* a helper may still write the vertices of this draw */'''),
    ('rsx_d3d12_backend.c', '''        VC_DRAIN(VW_READ);   /* a helper may still write the stored copy */
        if (kind) s_vc_io.cursor = e->cur_in;'''),
    ('rsx_d3d12_backend.c', '''        VC_DRAIN(VW_GROW);   /* the job of a draw that made no record */
        wait_for_gpu_required();'''),
]
MUTANTS = {
    'wrong-diagonal': ('{ 0, 1, 2, 0, 2, 3 }', '{ 0, 1, 2, 0, 1, 3 }'),
    'drain-does-not-wait': ('    while (atomic_load_explicit(&s_vw.done, memory_order_acquire) != tail) _mm_pause();\n', ''),
    'done-before-the-job': ('''            vertex_job_run(j);
            atomic_store_explicit(&j->busy, 0u, memory_order_release);
            atomic_fetch_add_explicit(&s_vw.done, 1u, memory_order_release);
''', '''            atomic_fetch_add_explicit(&s_vw.done, 1u, memory_order_release);
            vertex_job_run(j);
            atomic_store_explicit(&j->busy, 0u, memory_order_release);
'''),
    'slot-is-free-before-the-job': ('''            vertex_job_run(j);
            atomic_store_explicit(&j->busy, 0u, memory_order_release);
''', '''            atomic_store_explicit(&j->busy, 0u, memory_order_release);
            vertex_job_run(j);
'''),
    'busy-slot-is-used': ('return atomic_load_explicit(&j->busy, memory_order_acquire) ? NULL : j;', 'return j;'),
    'slot-is-never-busy': ('    atomic_store_explicit(&j->busy, 1u, memory_order_relaxed);\n', ''),
    'live-state-in-the-helper': ('here |= j->plan.slots[i].type - 1u > 6u;', '(void)0;'),
    'quads-as-triangles': ('else if (j->kind == VW_QUADS) (void)', 'else if (0) (void)'),
    'no-wake': ('        SetEvent(s_vw.helper[i].wake);\n', ''),
    'indices-little-endian': ('return ((u32)p[0] << 8) | p[1];', 'return ((u32)p[1] << 8) | p[0];'),
    'wide-indices-as-narrow': ('    p += (size_t)k * 4u;', '    p += (size_t)k * 2u;'),
    'fan-as-strip': ("vi, j->kind == VW_FAN, (u32)j->restarts,", 'vi, 0, (u32)j->restarts,'),
    'restart-is-a-vertex': ('j->kind == VW_FAN, (u32)j->restarts,', 'j->kind == VW_FAN, 0u,'),
    'strip-begins-anew': ('    rsx_index_strip cursor = j->cursor;', '    rsx_index_strip cursor = { 0, 0, 0, 0 };'),
    'hit-without-the-index': ('if ((bits & 1u) && c->index[set][0] == vi) way = 0;', 'if (bits & 1u) way = 0;'),
    'count-without-restarts': ('vp_index_at(index, k, index32), fan, (u32)restarts,', 'vp_index_at(index, k, index32), fan, 0u,'),
}
# of vc_fill_queue in rsx_d3d12_backend.c
QUEUE_MUTANTS = {
    'strip-state-is-lost': ('    job->cursor = s_vc_io.cursor;\n', '    memset(&job->cursor, 0, sizeof job->cursor);\n'),
    'list-as-strip': ('job->kind = !kind ? VW_LIST : kind == 1', 'job->kind = kind < 2'),
    'announced-three-times': ('*emitted = 3u * vp_strip_triangles(', '*emitted = 9u * vp_strip_triangles('),
    'wide-indices': ('job->index32 = isz == 4u;', 'job->index32 = 0;'),
    'restart-index': ('job->restart = state->restart_index;', 'job->restart = 0xFFFFu;'),
}


def read(name):
    return (VIDEO / name).read_text(encoding='utf-8').replace('\r\n', '\n')


def function(source, signature):
    start = source.index(signature)
    return source[start:source.index('\n}\n', start) + 3]


def check_drains(sources):
    for name, text in DRAINS:
        assert sources[name].count(text) == 1, f'{name}: drain point missing: {text.splitlines()[-1].strip()}'
    assert sources['cellGcmSys.c'].count('else if (m == 0x6Cu) vm_write32(la, v);') == 0


def main():
    sources = {name: read(name) for name in {name for name, _ in DRAINS}}
    check_drains(sources)
    for name, text in DRAINS:
        call = next(line for line in text.splitlines()
                    if any(name in line for name in ('rsx_before_progress(', 'vertex_worker_drain(', 'VC_DRAIN(')))
        try:
            check_drains({**sources, name: sources[name].replace(text, text.replace(call + '\n', '').replace('\n' + call, ''))})
        except AssertionError:
            continue
        raise AssertionError(f'mutant without a drain passed: {text}')

    env = os.environ.copy()
    if os.name == 'nt' and not env.get('CC'):
        from project import build_environment
        env = build_environment()
        compiler, msvc = env['MV_CLANG'], True
    else:
        compiler = env.get('CC') or shutil.which('clang') or shutil.which('cc')
        msvc = bool(compiler) and Path(compiler).name.lower() in {'cl', 'cl.exe', 'clang-cl', 'clang-cl.exe'}
    if not compiler:
        raise SystemExit('A C compiler is required')
    fetch = VIDEO / 'rsx_vertex_fetch.c'
    with tempfile.TemporaryDirectory(prefix='rsx-vertex-worker-') as tmp:
        tmp = Path(tmp)

        def run(name, text, queue, helpers=(4,)):
            folder = tmp / name
            folder.mkdir()
            (folder / 'rsx_vertex_worker.inc').write_text(text, encoding='utf-8')
            (folder / 'vc_fill_queue.inc').write_text(queue, encoding='utf-8')
            exe = folder / ('check.exe' if msvc else 'check')
            includes = [folder, VIDEO, INCLUDE, ROOT / 'vendor/ps3recomp/runtime/platform']
            if msvc:
                command = [compiler, '/nologo', '/std:c17', '/O2', *(f'/I{p}' for p in includes),
                           str(FIXTURE), str(fetch), f'/Fe{exe}', f'/Fo{folder}{os.sep}']
            else:
                command = [compiler, '-std=c11', '-D_GNU_SOURCE', '-O2', '-pthread', *(f'-I{p}' for p in includes),
                           str(FIXTURE), str(fetch), str(ROOT / 'vendor/ps3recomp/runtime/platform/win32_compat.c'),
                           '-o', str(exe), '-lm']
            built = subprocess.run(command, env=env, capture_output=True, text=True)
            if built.returncode:
                raise AssertionError(f'{name}: build failed\n{built.stdout}{built.stderr}')
            results = []
            for count in helpers:
                try:
                    results.append(subprocess.run([str(exe)], env={**env, 'RSX_VERTEX_WORKER': str(count)},
                                                  capture_output=True, text=True, timeout=120))
                except subprocess.TimeoutExpired:
                    results.append(None)
            return results

        def run_copy(name, text):
            folder = tmp / f'copy-{name}'.replace(' ', '-')
            folder.mkdir()
            (folder / 'copy_engine.inc').write_text(text, encoding='utf-8')
            exe = folder / 'check.exe'
            if msvc:
                command = [compiler, '/nologo', '/std:c17', f'/I{folder}', f'/I{VIDEO}', f'/I{INCLUDE}', str(COPY), f'/Fe{exe}', f'/Fo{folder}{os.sep}']
            else:
                command = [compiler, '-std=c11', f'-I{folder}', f'-I{VIDEO}', f'-I{INCLUDE}', str(COPY), '-o', str(exe)]
            built = subprocess.run(command, env=env, capture_output=True, text=True)
            if built.returncode:
                raise AssertionError(f'{name}: build failed\n{built.stdout}{built.stderr}')
            return subprocess.run([str(exe)], capture_output=True, text=True, timeout=60)

        system = sources['cellGcmSys.c']
        state = system.index('static struct {\n    u32 dma_in, dma_out;')
        engine = system[state:system.index('} s_nv0039;\n', state) + 12] + function(system, 'static int nv0039_copy(void)') + function(system, 'static int gcm_nv0039_method(')
        result = run_copy('production', engine)
        assert result.returncode == 0, result.stdout + result.stderr
        print(result.stdout.strip().splitlines()[-1])
        for name, (old, new) in COPY_MUTANTS.items():
            assert engine.count(old) == 1, f'mutant {name}: the text is not in the source once'
            changed = engine.replace(old, new)
            if name == 'the jobs end after the copy':
                changed = changed.replace(COPY_CALL, '      if (!pitched) {')
            assert run_copy(name, changed).returncode == 1, f'mutant {name} passed'

        source = read('rsx_vertex_worker.inc')
        queue = function(sources['rsx_d3d12_backend.c'], 'static int vc_fill_queue(')
        for result in run('production', source, queue, (1, 2, 4)):
            assert result and result.returncode == 0, result and result.stdout + result.stderr
            print(result.stdout.strip())
        for mutants, text in ((MUTANTS, source), (QUEUE_MUTANTS, queue)):
            for name, (old, new) in mutants.items():
                assert text.count(old) == 1, f'mutant {name}: the text is not in the source once'
                changed = text.replace(old, new)
                result, = run(name, *((changed, queue) if text is source else (source, changed)))
                assert result is None or result.returncode, f'mutant {name} passed'
    print(f'PASS vertex helper threads: {len(DRAINS)} drain points, '
          f'{len(DRAINS) + len(MUTANTS) + len(QUEUE_MUTANTS) + len(COPY_MUTANTS)} mutants rejected')


if __name__ == '__main__':
    sys.exit(main())
