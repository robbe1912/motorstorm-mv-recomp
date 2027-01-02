"""Check RSX_VSYNC host Present sync policy, DXGI tearing query, Present flags,
mutants, and scripts/run.py --vsync CLI handling.

Compiles the production rsx_vsync_* helpers and render_frame Present dispatch
slice from vendor/ps3recomp/libs/video/rsx_d3d12_backend.c against authored
DXGI COM vtables (no game run, no GPU device). Also verifies scripts/run.py
CLI validation, inherited RSX_VSYNC cleanup, --rsx-switch conflict rejection,
and launch/final record fields with mocked process creation.
"""
import datetime
from contextlib import ExitStack, redirect_stderr, redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parent.parent
BACKEND = ROOT / 'vendor/ps3recomp/libs/video/rsx_d3d12_backend.c'

sys.path.insert(0, str(ROOT / 'scripts'))
import run as launcher
import runtime_profile as profile

CURATED = 'void authored(void) { if (getenv("SPU_PM_INTERP")) return; }\n'
MUTANTS = [
    ('invalid-accepted',
     '    if (strcmp(value, "0") == 0) {\n        *out_vsync = 0;\n        return 0;\n    }\n    return -1;\n}',
     '    if (strcmp(value, "0") == 0) {\n        *out_vsync = 0;\n        return 0;\n    }\n    *out_vsync = 1;\n    return 0;\n}'),
    ('zero-uses-vsync',
     '    if (strcmp(value, "0") == 0) {\n        *out_vsync = 0;\n',
     '    if (strcmp(value, "0") == 0) {\n        *out_vsync = 1;\n'),
    ('f5-not-released',
     '        f5->lpVtbl->Release(f5);\n',
     ''),
    ('feature-hr-ignored',
     '    const int supported = SUCCEEDED(feature_hr) && allow;',
     '    const int supported = allow != 0;'),
    ('tearing-when-vsync-on',
     '    return (!vsync && supported) ? DXGI_SWAP_CHAIN_FLAG_ALLOW_TEARING : 0u;',
     '    return supported ? DXGI_SWAP_CHAIN_FLAG_ALLOW_TEARING : 0u;'),
    ('fullscreen-gets-tearing',
     '            flags = exclusive ? 0u : DXGI_PRESENT_ALLOW_TEARING;',
     '            flags = DXGI_PRESENT_ALLOW_TEARING;'),
    ('fullscreen-error-ignored',
     '            if (FAILED(h)) return h;\n',
     ''),
    ('vsync-off-interval-1',
     '        *out_sync_interval = 0;\n',
     '        *out_sync_interval = 1;\n'),
    ('tearing-without-swapchain-flag',
     '        if (swap_chain_flags & DXGI_SWAP_CHAIN_FLAG_ALLOW_TEARING) {',
     '        if (1) {'),
    ('one-refresh-with-a-reserve',
     '    *out_sync_interval = interval ? interval : 1;',
     '    *out_sync_interval = 1;'),
    ('no-refresh-without-a-reserve',
     '    *out_sync_interval = interval ? interval : 1;',
     '    *out_sync_interval = interval;'),
    ('present-without-a-place',
     '                reserve_present();\n',
     ''),
]

C_FIXTURE = r'''
#define _CRT_SECURE_NO_WARNINGS
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <windows.h>
#include <dxgi1_4.h>
#include <dxgi1_5.h>
#include <dxgi1_6.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define CHECK(expr) do { \
    if (!(expr)) { \
        fprintf(stderr, "FAIL line %d: %s\n", __LINE__, #expr); \
        return 1; \
    } \
} while (0)

@VSYNC_HELPERS@

typedef struct {
    const IDXGIFactory5Vtbl* lpVtbl;
    HRESULT feature_hr;
    BOOL allow_value;
    int write_allow_even_on_fail;
    int check_calls;
    DXGI_FEATURE last_feature;
    UINT last_size;
    int release_calls;
} FakeFactory5;

static HRESULT STDMETHODCALLTYPE f5_check(
    IDXGIFactory5* self, DXGI_FEATURE feature, void* data, UINT size)
{
    FakeFactory5* f = (FakeFactory5*)self;
    f->check_calls++;
    f->last_feature = feature;
    f->last_size = size;
    if (data && size == sizeof(BOOL) && (SUCCEEDED(f->feature_hr) || f->write_allow_even_on_fail)) {
        *(BOOL*)data = f->allow_value;
    }
    return f->feature_hr;
}

static ULONG STDMETHODCALLTYPE f5_release(IDXGIFactory5* self)
{
    FakeFactory5* f = (FakeFactory5*)self;
    f->release_calls++;
    return 0;
}

static IDXGIFactory5Vtbl s_f5_vtbl;

typedef struct {
    const IDXGIFactory4Vtbl* lpVtbl;
    HRESULT qi_hr;
    IDXGIFactory5* qi_out;
    int qi_calls;
    int iid_matched;
} FakeFactory4;

static HRESULT STDMETHODCALLTYPE f4_qi(IDXGIFactory4* self, REFIID riid, void** ppv)
{
    FakeFactory4* f = (FakeFactory4*)self;
    f->qi_calls++;
    f->iid_matched = IsEqualIID(riid, &IID_IDXGIFactory5) ? 1 : 0;
    *ppv = SUCCEEDED(f->qi_hr) ? (void*)f->qi_out : NULL;
    return f->qi_hr;
}

static IDXGIFactory4Vtbl s_f4_vtbl;

typedef struct {
    const IDXGISwapChain3Vtbl* lpVtbl;
    HRESULT fs_hr;
    BOOL exclusive;
    HRESULT present_hr;
    int fs_calls;
    int fs_target_null;
    int present_calls;
    UINT last_sync;
    UINT last_flags;
} FakeSwapChain3;

static HRESULT STDMETHODCALLTYPE sc_get_fs(IDXGISwapChain3* self, BOOL* pfs, IDXGIOutput** target)
{
    FakeSwapChain3* sc = (FakeSwapChain3*)self;
    sc->fs_calls++;
    sc->fs_target_null = (target == NULL);
    if (SUCCEEDED(sc->fs_hr) && pfs) *pfs = sc->exclusive;
    return sc->fs_hr;
}

static HRESULT STDMETHODCALLTYPE sc_present(IDXGISwapChain3* self, UINT sync, UINT flags)
{
    FakeSwapChain3* sc = (FakeSwapChain3*)self;
    sc->present_calls++;
    sc->last_sync = sync;
    sc->last_flags = flags;
    return sc->present_hr;
}

static IDXGISwapChain3Vtbl s_sc_vtbl;

/* GCM_FLIP_LIMIT_RESERVE (check_rsx_frame_reserve.py): the refreshes for each frame, and a place for each present. */
static struct { UINT interval; } s_reserve;
static int s_places;
static void reserve_present(void) { s_places++; }

static struct {
    IDXGISwapChain3* swap_chain;
    int vsync;
    UINT swap_chain_flags;
} s_d3d;

static HRESULT call_production_present(void)
{
@PRESENT_DISPATCH@
    return present_hr;
}

static int run_env_mode(const char* mode)
{
    int v = -99;
    int rc = rsx_vsync_read_once(&v);
    if (strcmp(mode, "env-unset") == 0 || strcmp(mode, "env-empty") == 0 || strcmp(mode, "env-1") == 0) {
        CHECK(rc == 0 && v == 1);
        _putenv_s("RSX_VSYNC", "0");
        v = -99;
        CHECK(rsx_vsync_read_once(&v) == 0 && v == 1);
        return 0;
    }
    if (strcmp(mode, "env-0") == 0) {
        CHECK(rc == 0 && v == 0);
        _putenv_s("RSX_VSYNC", "1");
        v = -99;
        CHECK(rsx_vsync_read_once(&v) == 0 && v == 0);
        return 0;
    }
    if (strcmp(mode, "env-invalid") == 0) {
        CHECK(rc != 0);
        _putenv_s("RSX_VSYNC", "1");
        CHECK(rsx_vsync_read_once(&v) != 0);
        return 0;
    }
    return 2;
}

int main(int argc, char** argv)
{
    if (argc == 2) return run_env_mode(argv[1]);

    s_f5_vtbl.CheckFeatureSupport = f5_check;
    s_f5_vtbl.Release = f5_release;
    s_f4_vtbl.QueryInterface = f4_qi;
    s_sc_vtbl.GetFullscreenState = sc_get_fs;
    s_sc_vtbl.Present = sc_present;

    /* 1. Policy parser checks. */
    int v = -1;
    CHECK(rsx_vsync_parse(NULL, &v) == 0 && v == 1);
    CHECK(rsx_vsync_parse("", &v) == 0 && v == 1);
    CHECK(rsx_vsync_parse("1", &v) == 0 && v == 1);
    CHECK(rsx_vsync_parse("0", &v) == 0 && v == 0);
    const char* bad[] = {"2", "-1", "true", "false", "on", "off", "00", "01", " 0", "0 ", "1 "};
    for (size_t i = 0; i < sizeof(bad) / sizeof(bad[0]); i++) {
        CHECK(rsx_vsync_parse(bad[i], &v) != 0);
    }

    /* 2. IDXGIFactory5 query and COM Release checks. */
    int sup = -1;
    CHECK(rsx_query_swap_chain_flags(NULL, 0, &sup) == 0 && sup == 0);

    FakeFactory5 f5;
    FakeFactory4 f4;

    /* Missing Factory5 (E_NOINTERFACE). */
    memset(&f5, 0, sizeof f5); f5.lpVtbl = &s_f5_vtbl;
    memset(&f4, 0, sizeof f4); f4.lpVtbl = &s_f4_vtbl;
    f4.qi_hr = E_NOINTERFACE; f4.qi_out = (IDXGIFactory5*)&f5;
    CHECK(rsx_query_swap_chain_flags((IDXGIFactory4*)&f4, 0, &sup) == 0 && sup == 0);
    CHECK(f4.qi_calls == 1 && f4.iid_matched == 1 && f5.check_calls == 0 && f5.release_calls == 0);

    /* QueryInterface S_OK with NULL pointer. */
    memset(&f5, 0, sizeof f5); f5.lpVtbl = &s_f5_vtbl;
    memset(&f4, 0, sizeof f4); f4.lpVtbl = &s_f4_vtbl;
    f4.qi_hr = S_OK; f4.qi_out = NULL;
    CHECK(rsx_query_swap_chain_flags((IDXGIFactory4*)&f4, 0, &sup) == 0 && sup == 0);
    CHECK(f4.qi_calls == 1 && f5.release_calls == 0);

    /* Failed CheckFeatureSupport must reject tearing even if allow was written, and release f5. */
    memset(&f5, 0, sizeof f5); f5.lpVtbl = &s_f5_vtbl;
    f5.feature_hr = E_FAIL; f5.allow_value = TRUE; f5.write_allow_even_on_fail = 1;
    memset(&f4, 0, sizeof f4); f4.lpVtbl = &s_f4_vtbl;
    f4.qi_hr = S_OK; f4.qi_out = (IDXGIFactory5*)&f5;
    CHECK(rsx_query_swap_chain_flags((IDXGIFactory4*)&f4, 0, &sup) == 0 && sup == 0);
    CHECK(f5.check_calls == 1 && f5.last_feature == DXGI_FEATURE_PRESENT_ALLOW_TEARING &&
          f5.last_size == sizeof(BOOL) && f5.release_calls == 1);

    /* Supported == FALSE with vsync=0. */
    memset(&f5, 0, sizeof f5); f5.lpVtbl = &s_f5_vtbl;
    f5.feature_hr = S_OK; f5.allow_value = FALSE;
    memset(&f4, 0, sizeof f4); f4.lpVtbl = &s_f4_vtbl;
    f4.qi_hr = S_OK; f4.qi_out = (IDXGIFactory5*)&f5;
    CHECK(rsx_query_swap_chain_flags((IDXGIFactory4*)&f4, 0, &sup) == 0 && sup == 0);
    CHECK(f5.release_calls == 1);

    /* Supported == TRUE with vsync=1: tearing flag stays 0, capability reported, f5 released. */
    memset(&f5, 0, sizeof f5); f5.lpVtbl = &s_f5_vtbl;
    f5.feature_hr = S_OK; f5.allow_value = TRUE;
    memset(&f4, 0, sizeof f4); f4.lpVtbl = &s_f4_vtbl;
    f4.qi_hr = S_OK; f4.qi_out = (IDXGIFactory5*)&f5;
    CHECK(rsx_query_swap_chain_flags((IDXGIFactory4*)&f4, 1, &sup) == 0 && sup == 1);
    CHECK(f5.release_calls == 1);

    /* Supported == TRUE with vsync=0: DXGI_SWAP_CHAIN_FLAG_ALLOW_TEARING set, f5 released. */
    memset(&f5, 0, sizeof f5); f5.lpVtbl = &s_f5_vtbl;
    f5.feature_hr = S_OK; f5.allow_value = TRUE;
    memset(&f4, 0, sizeof f4); f4.lpVtbl = &s_f4_vtbl;
    f4.qi_hr = S_OK; f4.qi_out = (IDXGIFactory5*)&f5;
    CHECK(rsx_query_swap_chain_flags((IDXGIFactory4*)&f4, 0, &sup) == DXGI_SWAP_CHAIN_FLAG_ALLOW_TEARING && sup == 1);
    CHECK(f5.release_calls == 1);

    /* 3. Production Present dispatch checks. */
    FakeSwapChain3 sc;

    /* Default vsync=1, flags=0 -> Present(1, 0), no GetFullscreenState. */
    memset(&sc, 0, sizeof sc); sc.lpVtbl = &s_sc_vtbl; sc.present_hr = S_OK;
    s_d3d.swap_chain = (IDXGISwapChain3*)&sc; s_d3d.vsync = 1; s_d3d.swap_chain_flags = 0;
    CHECK(call_production_present() == S_OK);
    CHECK(sc.fs_calls == 0 && sc.present_calls == 1 && sc.last_sync == 1 && sc.last_flags == 0);

    /* vsync=1 even with tearing flag -> Present(1, 0), no GetFullscreenState. */
    memset(&sc, 0, sizeof sc); sc.lpVtbl = &s_sc_vtbl; sc.present_hr = S_OK;
    s_d3d.vsync = 1; s_d3d.swap_chain_flags = DXGI_SWAP_CHAIN_FLAG_ALLOW_TEARING;
    CHECK(call_production_present() == S_OK);
    CHECK(sc.fs_calls == 0 && sc.present_calls == 1 && sc.last_sync == 1 && sc.last_flags == 0);

    /* vsync=0, tearing unsupported (flags=0) -> Present(0, 0), no GetFullscreenState. */
    memset(&sc, 0, sizeof sc); sc.lpVtbl = &s_sc_vtbl; sc.present_hr = S_OK;
    s_d3d.vsync = 0; s_d3d.swap_chain_flags = 0;
    CHECK(call_production_present() == S_OK);
    CHECK(sc.fs_calls == 0 && sc.present_calls == 1 && sc.last_sync == 0 && sc.last_flags == 0);

    /* vsync=0, tearing enabled, windowed -> Present(0, DXGI_PRESENT_ALLOW_TEARING). */
    memset(&sc, 0, sizeof sc); sc.lpVtbl = &s_sc_vtbl; sc.fs_hr = S_OK; sc.exclusive = FALSE; sc.present_hr = S_OK;
    s_d3d.vsync = 0; s_d3d.swap_chain_flags = DXGI_SWAP_CHAIN_FLAG_ALLOW_TEARING;
    CHECK(call_production_present() == S_OK);
    CHECK(sc.fs_calls == 1 && sc.fs_target_null == 1 &&
          sc.present_calls == 1 && sc.last_sync == 0 && sc.last_flags == DXGI_PRESENT_ALLOW_TEARING);

    /* vsync=0, tearing enabled, exclusive fullscreen -> Present(0, 0). */
    memset(&sc, 0, sizeof sc); sc.lpVtbl = &s_sc_vtbl; sc.fs_hr = S_OK; sc.exclusive = TRUE; sc.present_hr = S_OK;
    s_d3d.vsync = 0; s_d3d.swap_chain_flags = DXGI_SWAP_CHAIN_FLAG_ALLOW_TEARING;
    CHECK(call_production_present() == S_OK);
    CHECK(sc.fs_calls == 1 && sc.fs_target_null == 1 &&
          sc.present_calls == 1 && sc.last_sync == 0 && sc.last_flags == 0);

    /* vsync=0, tearing enabled, GetFullscreenState error -> fails explicitly without calling Present. */
    memset(&sc, 0, sizeof sc); sc.lpVtbl = &s_sc_vtbl; sc.fs_hr = DXGI_ERROR_DEVICE_REMOVED; sc.exclusive = FALSE; sc.present_hr = S_OK;
    s_d3d.vsync = 0; s_d3d.swap_chain_flags = DXGI_SWAP_CHAIN_FLAG_ALLOW_TEARING;
    CHECK(call_production_present() == DXGI_ERROR_DEVICE_REMOVED);
    CHECK(sc.fs_calls == 1 && sc.present_calls == 0);

    /* Present error propagates explicitly. */
    memset(&sc, 0, sizeof sc); sc.lpVtbl = &s_sc_vtbl; sc.present_hr = DXGI_ERROR_DEVICE_RESET;
    s_d3d.vsync = 1; s_d3d.swap_chain_flags = 0;
    CHECK(call_production_present() == DXGI_ERROR_DEVICE_RESET);
    CHECK(sc.present_calls == 1);

    /* A reserve shows each frame for its refreshes with vsync, and changes nothing without. */
    s_reserve.interval = 3;
    memset(&sc, 0, sizeof sc); sc.lpVtbl = &s_sc_vtbl; sc.present_hr = S_OK;
    s_d3d.vsync = 1; s_d3d.swap_chain_flags = 0; s_places = 0;
    CHECK(call_production_present() == S_OK);
    CHECK(sc.present_calls == 1 && sc.last_sync == 3 && sc.last_flags == 0 && s_places == 1);
    memset(&sc, 0, sizeof sc); sc.lpVtbl = &s_sc_vtbl; sc.present_hr = S_OK;
    s_d3d.vsync = 0;
    CHECK(call_production_present() == S_OK);
    CHECK(sc.present_calls == 1 && sc.last_sync == 0 && sc.last_flags == 0);
    /* A present that does not come takes no place. */
    memset(&sc, 0, sizeof sc); sc.lpVtbl = &s_sc_vtbl; sc.fs_hr = DXGI_ERROR_DEVICE_REMOVED;
    s_d3d.swap_chain_flags = DXGI_SWAP_CHAIN_FLAG_ALLOW_TEARING; s_places = 0;
    CHECK(call_production_present() == DXGI_ERROR_DEVICE_REMOVED);
    CHECK(sc.present_calls == 0 && s_places == 0);

    printf("PASS rsx_vsync C policy, DXGI query, release, and Present dispatch\n");
    return 0;
}
'''


def slice_helpers(text):
    start = text.index('/* RSX_VSYNC: host Present sync policy.')
    end = text.index('\n/* GCM_FLIP_LIMIT_RESERVE: finished frames wait', start)
    return text[start:end]


def slice_present_dispatch(text):
    frame = text.index('static void render_frame(void)\n{')
    start = text.index('            UINT sync_interval = 1;\n', frame)
    end = text.index('            if (FAILED(present_hr)) {', start)
    return text[start:end]


def source_checks(text):
    # D3D12State fields.
    state_end = text.index('} D3D12State;')
    state_body = text[text.rindex('typedef struct {', 0, state_end):state_end]
    assert 'int vsync;' in state_body, 'D3D12State must declare int vsync'
    assert 'UINT swap_chain_flags;' in state_body, 'D3D12State must declare UINT swap_chain_flags'

    # rsx_d3d12_backend_init order: state reset -> vsync defaults + read once -> init_d3d12.
    binit = text[text.index('int rsx_d3d12_backend_init('):]
    reset_at = binit.index('memset((u8*)&s_d3d + full, 0, sizeof s_d3d - full);')
    vsync_init = binit.index('s_d3d.vsync = 1;\n    s_d3d.swap_chain_flags = 0;\n    if (rsx_vsync_read_once(&s_d3d.vsync) != 0)')
    d3d_init = binit.index('if (init_d3d12(width, height) != 0)')
    assert reset_at < vsync_init < d3d_init, 'vsync init must run after state clear and before init_d3d12'

    # init_d3d12 swap chain creation and MakeWindowAssociation order.
    init_start = text.index('static int init_d3d12(u32 width, u32 height)')
    init_body = text[init_start:text.index('\n}\n', init_start) + 3]
    q_at = init_body.index('s_d3d.swap_chain_flags = rsx_query_swap_chain_flags(factory, s_d3d.vsync, &tearing_supported);')
    f_at = init_body.index('sc_desc.Flags = s_d3d.swap_chain_flags;')
    log_at = init_body.index('[D3D12] Present sync: vsync=%d tearing_supported=%d swap_chain_flags=0x%X')
    create_at = init_body.index('CreateSwapChainForHwnd(')
    mwa_at = init_body.index('MakeWindowAssociation(factory, s_d3d.hwnd, DXGI_MWA_NO_ALT_ENTER)')
    assert q_at < f_at < log_at < create_at < mwa_at, 'swap chain flags must be queried, set, and logged before CreateSwapChainForHwnd'

    # render_frame Present bookkeeping preservation.
    rf_start = text.index('static void render_frame(void)\n{')
    rf = text[rf_start:text.index('\nstatic ', rf_start + 1)]
    markers = [
        'gpu_scale_present_wait();',
        'rsx_present_params(',
        's_d3d.swap_chain->lpVtbl->Present(',
        'if (FAILED(present_hr)) {',
        'abort();',
        'rsx_record_batch_presented(&s_record_batch);',
        'gpu_scale_presented(s_d3d.frame_index);',
        'rsx_fps_stats_on_present();',
        'vc_frame();',
    ]
    pos = -1
    for m in markers:
        nxt = rf.index(m, pos + 1)
        assert nxt > pos, f'missing or out-of-order marker: {m}'
        pos = nxt


def build_and_run_c(out, name, text, env):
    d = out / name
    d.mkdir()
    src = (C_FIXTURE
           .replace('@VSYNC_HELPERS@', slice_helpers(text))
           .replace('@PRESENT_DISPATCH@', slice_present_dispatch(text)))
    cpath = d / 'check.c'
    exe = d / 'check.exe'
    cpath.write_text(src, encoding='utf-8')
    cmd = [env['MV_CLANG'], '/nologo', '/std:c17', '/O1', '/W3',
           str(cpath), '/Fe' + str(exe), '/Fo' + str(d) + os.sep,
           '/link', 'dxguid.lib']
    b = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=60)
    (d / 'build.log').write_text(b.stdout + b.stderr, encoding='utf-8')
    if b.returncode != 0:
        return dict(name=name, build=b.returncode, log=(b.stdout + b.stderr)[-1200:])
    r = subprocess.run([str(exe)], env=env, capture_output=True, text=True, timeout=30)
    res = dict(name=name, build=0, run=r.returncode, out=(r.stdout + r.stderr).strip())
    if name == 'current' and r.returncode == 0:
        env_cases = [
            ('env-unset', None),
            ('env-empty', ''),
            ('env-1', '1'),
            ('env-0', '0'),
            ('env-invalid', '2'),
        ]
        for mode, val in env_cases:
            ce = dict(env)
            if val is None:
                ce.pop('RSX_VSYNC', None)
            else:
                ce['RSX_VSYNC'] = val
            cr = subprocess.run([str(exe), mode], env=ce, capture_output=True, text=True, timeout=30)
            if cr.returncode != 0:
                res['run'] = cr.returncode
                res['out'] = f'{mode} failed: {(cr.stdout + cr.stderr).strip()}'
                return res
    return res


class LauncherVsyncTests(unittest.TestCase):
    def setUp(self):
        base = ROOT / 'temp/self-tests/rsx-vsync'
        base.mkdir(parents=True, exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(prefix='authored-', dir=base)
        self.root = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        self.exe = self.root / 'build/native/ms1_recomp.exe'
        self.exe.parent.mkdir(parents=True)
        self.exe.write_bytes(b'authored inert executable identity; never executed')
        self.cfg = {k: self.root / k for k in ('elf', 'ffmpeg', 'userdata', 'disc', 'generated')}
        self.cfg['elf'].write_bytes(b'authored target identity; no original program')
        source = self.root / 'vendor/ps3recomp'
        cap = source / profile.CAPABILITY_SOURCE
        cap.parent.mkdir(parents=True, exist_ok=True)
        cap.write_text(CURATED, encoding='utf-8')
        record = dict(path=str(self.exe),
                      sha256=hashlib.sha256(self.exe.read_bytes()).hexdigest(),
                      elf_sha256=hashlib.sha256(self.cfg['elf'].read_bytes()).hexdigest(),
                      **profile.runtime_identity(source))
        (self.exe.parent / 'build_identity.json').write_text(json.dumps(record), encoding='utf-8')

    def launch(self, *options, extra_env=None):
        calls = []
        child = SimpleNamespace(pid=2147483647, returncode=0, poll=lambda: 0, terminate=Mock(), wait=Mock())

        def fake_popen(*args, **kwargs):
            calls.append((args, kwargs))
            return child

        with ExitStack() as stack:
            for obj, name, value in [
                (launcher, 'ROOT', self.root),
                (launcher, 'config', lambda: self.cfg),
                (launcher.psutil, 'process_iter', lambda *a: []),
                (launcher.psutil, 'disk_usage', lambda *a: SimpleNamespace(free=32 * 1024 ** 3)),
                (launcher.psutil, 'Process', lambda *a: SimpleNamespace(create_time=lambda: 123.5)),
                (launcher.subprocess, 'Popen', fake_popen),
                (launcher.subprocess, 'STARTUPINFO', lambda: SimpleNamespace(dwFlags=0)),
                (launcher.subprocess, 'STARTF_USESHOWWINDOW', 1),
                (launcher.subprocess, 'CREATE_NO_WINDOW', 0),
            ]:
                stack.enter_context(patch.object(obj, name, value, create=True))
            stack.enter_context(patch('prune_runs.automatic'))
            stack.enter_context(patch('prune_latest_runs.automatic'))
            stack.enter_context(patch.object(sys, 'argv', ['run.py', '--seconds', '1', *options]))
            patched_env = {'SPU_PM_INTERP': '1', 'SPU_WP': '1'}
            if extra_env:
                patched_env.update(extra_env)
            stack.enter_context(patch.dict(os.environ, patched_env))
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                launcher.main()
        self.assertEqual(len(calls), 1)
        runs = sorted((self.root / 'temp/runs').glob('*/launch.json'))
        self.assertTrue(runs)
        launch = json.loads(runs[-1].read_text(encoding='utf-8'))
        final = json.loads(runs[-1].with_name('final.json').read_text(encoding='utf-8'))
        return launch, final, calls[0][1]['env']

    def test_default_vsync_is_1_and_clears_inherited_env(self):
        launch, final, env = self.launch(extra_env={'RSX_VSYNC': '0'})
        self.assertEqual(env['RSX_VSYNC'], '1')
        self.assertEqual(launch['vsync'], '1')
        self.assertEqual(final['vsync'], '1')
        self.assertEqual(launch['environment']['RSX_VSYNC'], '1')
        self.assertEqual(final['environment']['RSX_VSYNC'], '1')

    def test_explicit_vsync_0_sets_env_and_records(self):
        launch, final, env = self.launch('--vsync', '0', extra_env={'RSX_VSYNC': '1'})
        self.assertEqual(env['RSX_VSYNC'], '0')
        self.assertEqual(launch['vsync'], '0')
        self.assertEqual(final['vsync'], '0')
        self.assertEqual(launch['environment']['RSX_VSYNC'], '0')
        self.assertEqual(final['environment']['RSX_VSYNC'], '0')

    def test_explicit_vsync_1_sets_env_and_records(self):
        launch, final, env = self.launch('--vsync', '1', extra_env={'RSX_VSYNC': 'invalid'})
        self.assertEqual(env['RSX_VSYNC'], '1')
        self.assertEqual(launch['vsync'], '1')
        self.assertEqual(final['vsync'], '1')
        self.assertEqual(launch['environment']['RSX_VSYNC'], '1')
        self.assertEqual(final['environment']['RSX_VSYNC'], '1')

    def test_conflicting_rsx_switch_rejected(self):
        for argv in (('--rsx-switch', 'RSX_VSYNC=0'),
                     ('--vsync', '0', '--rsx-switch', 'RSX_VSYNC=1'),
                     ('--vsync', '1', '--rsx-switch', 'RSX_VSYNC=1')):
            with self.subTest(argv=argv):
                with self.assertRaises(SystemExit) as ctx:
                    self.launch(*argv)
                self.assertIn('RSX_VSYNC', str(ctx.exception))

    def test_invalid_vsync_cli_value_rejected(self):
        for bad in ('2', 'true', 'off'):
            with self.subTest(bad=bad):
                with self.assertRaises(SystemExit) as ctx:
                    self.launch('--vsync', bad)
                self.assertNotEqual(ctx.exception.code, 0)


def main():
    text = BACKEND.read_text(encoding='utf-8').replace('\r\n', '\n')
    source_checks(text)
    print('PASS source wiring: D3D12State, init order, DXGI flags/logging, MakeWindowAssociation, Present bookkeeping')

    stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ')
    out = ROOT / 'temp/checks' / ('rsx-vsync-' + stamp)
    out.mkdir(parents=True)

    from project import build_environment
    env = build_environment()
    results = [build_and_run_c(out, 'current', text, env)]
    ok = results[0].get('build') == 0 and results[0].get('run') == 0
    msg = str(results[0].get('out') or results[0].get('log') or '')
    print(('PASS ' if ok else 'FAIL ') + 'current: ' + msg)

    for name, old, new in MUTANTS:
        if text.count(old) != 1:
            print(f'FAIL mutant {name}: anchor found {text.count(old)} times')
            ok = False
            continue
        r = build_and_run_c(out, name, text.replace(old, new, 1), env)
        results.append(r)
        caught = r.get('build') == 0 and r.get('run') != 0
        detail = str(r.get('out') or r.get('log') or '')[-160:]
        print(f"{'mutant' if caught else 'FAIL mutant'} {name} {'caught' if caught else 'NOT caught'}: {detail}")
        ok = ok and caught

    suite = unittest.defaultTestLoader.loadTestsFromTestCase(LauncherVsyncTests)
    buf = io.StringIO()
    runner = unittest.TextTestRunner(stream=buf, verbosity=2)
    ut = runner.run(suite)
    print(buf.getvalue().strip())
    ok = ok and ut.wasSuccessful()

    (out / 'result.json').write_text(json.dumps(dict(
        ok=ok,
        game_inputs=False,
        results=results,
        launcher_tests=ut.testsRun,
        launcher_ok=ut.wasSuccessful(),
    ), indent=2), encoding='utf-8')
    print('Evidence:', out)
    if not ok:
        sys.exit(1)
    print(f'PASS: RSX_VSYNC contract, {len(MUTANTS)} mutants rejected, and {ut.testsRun} launcher tests')


if __name__ == '__main__':
    main()
