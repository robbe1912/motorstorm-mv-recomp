#!/usr/bin/env python3
"""Check the vertex helper thread (RSX_VERTEX_WORKER).

The production file rsx_vertex_worker.inc runs with the production vertex fetch: queued array and quad draws must
give the bytes of the direct path, and after a drain the guest arrays and the RSX state may change. Text checks hold
the drain points: labels, reference count, GET, reports, 2D methods, submit and growth of the upload ring. Mutants of
both must fail."""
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
]
MUTANTS = {
    'drain-does-not-wait': ('    while (atomic_load_explicit(&s_vw.done, memory_order_acquire) != tail) _mm_pause();\n', ''),
    'done-before-the-job': ('''            vertex_job_run(&s_vw.job[n % VW_JOBS]);
            atomic_fetch_add_explicit(&s_vw.done, 1u, memory_order_release);
''', '''            atomic_fetch_add_explicit(&s_vw.done, 1u, memory_order_release);
            vertex_job_run(&s_vw.job[n % VW_JOBS]);
'''),
    'full-ring-is-used': (' >= VW_JOBS) return NULL;', ' >= 8u * VW_JOBS) return NULL;'),
    'live-state-in-the-helper': ('here |= j->plan.slots[i].type - 1u > 6u;', '(void)0;'),
    'quads-as-triangles': ('if (j->quads) (void)', 'if (0) (void)'),
    'no-wake': ('        SetEvent(s_vw.wake);\n', ''),
}


def read(name):
    return (VIDEO / name).read_text(encoding='utf-8').replace('\r\n', '\n')


def check_drains(sources):
    for name, text in DRAINS:
        assert sources[name].count(text) == 1, f'{name}: drain point missing: {text.splitlines()[-1].strip()}'
    assert sources['cellGcmSys.c'].count('else if (m == 0x6Cu) vm_write32(la, v);') == 0


def main():
    sources = {name: read(name) for name in {name for name, _ in DRAINS}}
    check_drains(sources)
    for name, text in DRAINS:
        call = next(line for line in text.splitlines() if 'rsx_before_progress(' in line or 'vertex_worker_drain(' in line)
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
        compiler, msvc = env.get('CC') or shutil.which('clang') or shutil.which('cc'), False
    if not compiler:
        raise SystemExit('A C compiler is required')
    fetch = VIDEO / 'rsx_vertex_fetch.c'
    with tempfile.TemporaryDirectory(prefix='rsx-vertex-worker-') as tmp:
        tmp = Path(tmp)

        def run(name, text):
            folder = tmp / name
            folder.mkdir()
            (folder / 'rsx_vertex_worker.inc').write_text(text, encoding='utf-8')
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
            try:
                return subprocess.run([str(exe)], env={**env, 'RSX_VERTEX_WORKER': '1'}, capture_output=True,
                                      text=True, timeout=60)
            except subprocess.TimeoutExpired:
                return None

        source = read('rsx_vertex_worker.inc')
        result = run('production', source)
        assert result and result.returncode == 0, result and result.stdout + result.stderr
        print(result.stdout.strip())
        for name, (old, new) in MUTANTS.items():
            assert source.count(old) == 1, f'mutant {name}: the text is not in the source once'
            result = run(name, source.replace(old, new))
            assert result is None or result.returncode, f'mutant {name} passed'
    print(f'PASS vertex helper thread: {len(DRAINS)} drain points, {len(DRAINS) + len(MUTANTS)} mutants rejected')


if __name__ == '__main__':
    sys.exit(main())
