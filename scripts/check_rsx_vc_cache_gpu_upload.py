"""RSX_VC_CACHE_GPU_UPLOAD: compile the production arena allocator against a fake D3D12 device.

Extracts vc_gpu_upload_on and vc_arena_allocate from rsx_d3d12_backend.c and
runs them against a device whose OPTIONS16 answer, committed-resource
creation and Map can each fail. With the switch on and a supporting device
the arena is a GPU upload heap buffer created in COMMON and mapped; every
other case (switch off or any other value, no support, failed query, failed
creation, failed or empty Map) takes the upload heap path exactly once and
leaks nothing. Live mutants must fail. vc_enabled's use of the allocator is
checked in the source, and the restated constants against d3d12.h when the
Windows SDK header is present.
"""
import os
import re
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / 'vendor/ps3recomp/libs/video/rsx_d3d12_backend.c'


def function(text, signature):
    start = text.index(signature)
    opening = text.index('{', start)
    clean = re.sub(r"/\*[\s\S]*?\*/|//[^\n]*|\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'", lambda m: ' ' * len(m[0]), text)
    depth, i = 1, opening + 1
    while depth:
        depth += (clean[i] == '{') - (clean[i] == '}')
        i += 1
    return text[start:i]


FIXTURE = r'''#define _CRT_SECURE_NO_WARNINGS
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef uint32_t u32; typedef uint64_t u64; typedef unsigned UINT; typedef int BOOL; typedef long HRESULT;
#define SUCCEEDED(hr) ((HRESULT)(hr) >= 0)
typedef int D3D12_FEATURE; typedef int D3D12_HEAP_TYPE; typedef int D3D12_HEAP_FLAGS; typedef int D3D12_RESOURCE_STATES;
enum { D3D12_HEAP_TYPE_UPLOAD = 2, D3D12_HEAP_FLAG_NONE = 0, D3D12_RESOURCE_DIMENSION_BUFFER = 1,
       D3D12_TEXTURE_LAYOUT_ROW_MAJOR = 1, D3D12_RESOURCE_STATE_COMMON = 0, D3D12_RESOURCE_STATE_GENERIC_READ = 0xAC3 };
typedef struct { D3D12_HEAP_TYPE Type; int CPUPageProperty, MemoryPoolPreference; UINT CreationNodeMask, VisibleNodeMask; } D3D12_HEAP_PROPERTIES;
typedef struct { UINT Count, Quality; } DXGI_SAMPLE_DESC;
typedef struct { int Dimension; u64 Alignment, Width; UINT Height; unsigned short DepthOrArraySize, MipLevels; int Format;
                 DXGI_SAMPLE_DESC SampleDesc; int Layout, Flags; } D3D12_RESOURCE_DESC;
typedef struct { size_t Begin, End; } D3D12_RANGE;
typedef struct { int unused; } D3D12_CLEAR_VALUE;
typedef struct { int unused; } IID; typedef const IID* REFIID;
static const IID IID_ID3D12Resource_v; static const IID* const IID_ID3D12Resource_p = &IID_ID3D12Resource_v;
#define IID_ID3D12Resource (*IID_ID3D12Resource_p)
typedef struct ID3D12Resource ID3D12Resource;
typedef struct {
    HRESULT (*Map)(ID3D12Resource*, UINT, const D3D12_RANGE*, void**);
    unsigned long (*Release)(ID3D12Resource*);
} ResourceVtbl;
struct ID3D12Resource { const ResourceVtbl* lpVtbl; int live; };
typedef struct ID3D12Device ID3D12Device;
typedef struct {
    HRESULT (*CheckFeatureSupport)(ID3D12Device*, D3D12_FEATURE, void*, UINT);
    HRESULT (*CreateCommittedResource)(ID3D12Device*, const D3D12_HEAP_PROPERTIES*, D3D12_HEAP_FLAGS,
        const D3D12_RESOURCE_DESC*, D3D12_RESOURCE_STATES, const D3D12_CLEAR_VALUE*, REFIID, void**);
} DeviceVtbl;
struct ID3D12Device { const DeviceVtbl* lpVtbl; };
typedef struct { void* resource; void* memory; u32 capacity; } rsx_upload_buffer;

static struct { int support, query_fails, create_fails, map_fails, map_null; } dev;
static struct { int queries, creates, maps, releases, upload; D3D12_HEAP_TYPE heap; D3D12_RESOURCE_STATES state; u64 width; } seen;
static ID3D12Resource res;
static char memory[64];
static HRESULT map(ID3D12Resource* r, UINT sub, const D3D12_RANGE* range, void** out)
{
    (void)r; (void)sub; (void)range; ++seen.maps;
    if (dev.map_fails) return -1;
    *out = dev.map_null ? NULL : memory;
    return 0;
}
static unsigned long release(ID3D12Resource* r) { ++seen.releases; r->live = 0; return 0; }
static const ResourceVtbl resource_vtbl = { map, release };
static HRESULT feature(ID3D12Device* d, D3D12_FEATURE f, void* data, UINT size)
{
    (void)d; ++seen.queries;
    if (dev.query_fails || f != 45 || size != 8) return -1;
    ((BOOL*)data)[0] = 1; ((BOOL*)data)[1] = dev.support;
    return 0;
}
static HRESULT create(ID3D12Device* d, const D3D12_HEAP_PROPERTIES* hp, D3D12_HEAP_FLAGS flags,
    const D3D12_RESOURCE_DESC* desc, D3D12_RESOURCE_STATES state, const D3D12_CLEAR_VALUE* clear, REFIID iid, void** out)
{
    (void)d; (void)flags; (void)clear; (void)iid; ++seen.creates;
    seen.heap = hp->Type; seen.state = state; seen.width = desc->Width;
    if (dev.create_fails) return -1;
    res.lpVtbl = &resource_vtbl; res.live = 1; *out = &res;
    return 0;
}
static const DeviceVtbl device_vtbl = { feature, create };
static ID3D12Device device = { &device_vtbl };
static struct { ID3D12Device* device; } s_d3d = { &device };
static int upload_memory(uint64_t bytes, rsx_upload_buffer* b)
{
    (void)bytes; ++seen.upload;
    b->resource = (void*)1; b->memory = (void*)2;
    return 1;
}

@FUNCTIONS@

static unsigned failures;
static void check(int ok, const char* what) { if (!ok) { printf("FAIL %s\n", what); ++failures; } }
static int run(int support, int query_fails, int create_fails, int map_fails, int map_null, rsx_upload_buffer* b)
{
    memset(&seen, 0, sizeof seen); memset(b, 0, sizeof *b);
    dev.support = support; dev.query_fails = query_fails; dev.create_fails = create_fails;
    dev.map_fails = map_fails; dev.map_null = map_null;
    return vc_arena_allocate(1u << 28, b);
}
int main(void)
{
    const int on = vc_gpu_upload_on();
    check(vc_gpu_upload_on() == on, "switch read once");
    rsx_upload_buffer b;
    int got = run(1, 0, 0, 0, 0, &b);
    if (on) {
        check(got == 2, "supported device: GPU upload heap");
        check(seen.heap == 5 && seen.state == D3D12_RESOURCE_STATE_COMMON, "GPU upload heap buffer created in COMMON");
        check(seen.width == (1u << 28), "arena size passed through");
        check(b.resource == &res && b.memory == memory && res.live, "arena mapped and kept");
        check(seen.upload == 0, "no upload heap arena on success");
    } else {
        check(got == 1 && seen.upload == 1 && seen.queries == 0 && seen.creates == 0, "switch off: upload heap, no query");
    }
    const int cases[5][5] = { {0,0,0,0,0}, {1,1,0,0,0}, {1,0,1,0,0}, {1,0,0,1,0}, {1,0,0,0,1} };
    for (int i = 0; i < 5; ++i) {
        got = run(cases[i][0], cases[i][1], cases[i][2], cases[i][3], cases[i][4], &b);
        check(got == 1 && seen.upload == 1, "fallback takes the upload heap path once");
        check(b.resource == (void*)1 && b.memory == (void*)2, "fallback buffer returned");
        check(seen.creates <= (on ? 1 : 0), "at most one GPU upload heap creation");
        if (seen.creates && !cases[i][2]) check(seen.releases == 1 && !res.live, "a created but unmapped arena is released");
        if (!on || i == 0 || cases[i][1]) check(seen.creates == 0, "no creation without support");
    }
    printf("on=%d failures=%u\n", on, failures);
    return failures ? 1 : 0;
}
'''

MUTANTS = {
    'support ignored': (' && o.GPUUploadHeapSupported', ''),
    'created as GENERIC_READ': ('D3D12_HEAP_FLAG_NONE, &bd, D3D12_RESOURCE_STATE_COMMON,', 'D3D12_HEAP_FLAG_NONE, &bd, D3D12_RESOURCE_STATE_GENERIC_READ,'),
    'empty Map accepted': (' && mapped)', ')'),
    'unmapped arena leaked': ('                resource->lpVtbl->Release(resource);\n', ''),
    'switch value not exact': ("on = e && e[0] == '1' && !e[1];", "on = e && e[0] == '1';"),
    'upload heap type kept': ('hp.Type = (D3D12_HEAP_TYPE)VC_HEAP_TYPE_GPU_UPLOAD;', 'hp.Type = D3D12_HEAP_TYPE_UPLOAD;'),
}


def compile_c(source, exe, cwd):
    env = os.environ.copy()
    if os.name == 'nt':
        from project import build_environment
        env = build_environment()
        command = [env['MV_CLANG'], '/nologo', str(source), '/Fe' + str(exe), '/Fo' + str(cwd) + os.sep]
    else:
        command = [env.get('CC', 'cc'), '-std=c11', '-Wall', '-Wextra', '-Werror', '-Wno-unused-function',
                   str(source), '-o', str(exe)]
    subprocess.run(command, cwd=cwd, env=env, check=True, timeout=60)


def run(exe, value):
    env = dict(os.environ)
    env.pop('RSX_VC_CACHE_GPU_UPLOAD', None)
    if value is not None: env['RSX_VC_CACHE_GPU_UPLOAD'] = value
    return subprocess.run([str(exe)], capture_output=True, text=True, env=env, timeout=10)


def build(directory, functions, name):
    out = Path(directory); unit = out / f'{name}.c'; exe = out / (f'{name}.exe' if os.name == 'nt' else name)
    unit.write_text(FIXTURE.replace('@FUNCTIONS@', functions), encoding='utf-8')
    compile_c(unit, exe, out)
    return exe


def sdk_header():
    kits = Path(r'C:/Program Files (x86)/Windows Kits/10/Include')
    headers = sorted(kits.glob('*/um/d3d12.h')) if kits.is_dir() else []
    return headers[-1].read_text(encoding='utf-8', errors='replace') if headers else None


def main():
    text = BACKEND.read_text(encoding='utf-8').replace('\r\n', '\n')
    start = text.index('typedef struct { BOOL DynamicDepthBiasSupported; BOOL GPUUploadHeapSupported; } vc_options16;')
    prelude = text[start:text.index('\n', text.index('enum { VC_FEATURE_OPTIONS16', start)) + 1]
    functions = prelude + '\n'.join(function(text, s) for s in ('static int vc_gpu_upload_on(void)',
                                                                'static int vc_arena_allocate(u32 bytes, rsx_upload_buffer* b)'))
    enabled = function(text, 'static int vc_enabled(void)\n{')
    assert 'vp_upload_allocate(' not in functions, 'the arenas never use the callback of the vertex ring: vc_next_main has a thread of its own'
    assert 'vp_upload_allocate(' not in enabled and enabled.count('vc_arena_allocate(s_vca_bytes, &b)') == 1, \
        'vc_enabled allocates both arenas through vc_arena_allocate'
    assert 'heap == 2 ? " in video memory" : ""' in enabled, 'the [VCACHE] line says where the arenas live'
    header = sdk_header()
    if header:
        assert re.search(r'D3D12_FEATURE_D3D12_OPTIONS16\s*=\s*45\b', header), 'OPTIONS16 is feature 45'
        assert re.search(r'D3D12_HEAP_TYPE_GPU_UPLOAD\s*=\s*5\b', header), 'GPU upload heap is type 5'
        assert re.search(r'D3D12_FEATURE_DATA_D3D12_OPTIONS16\s*\{\s*_Out_\s+BOOL DynamicDepthBiasSupported;\s*'
                         r'_Out_\s+BOOL GPUUploadHeapSupported;\s*\}', header), 'OPTIONS16 layout'
    with tempfile.TemporaryDirectory(prefix='vc-gpu-upload-') as directory:
        values = ((None, 0), ('0', 0), ('1', 1), ('2', 0), ('1 ', 0), ('', 0))

        def passes(exe):
            return [(v, r) for v, e in values
                    for r in [run(exe, v)] if r.returncode != 0 or f'on={e} failures=0' not in r.stdout]

        bad = passes(build(directory, functions, 'vcgu'))
        if bad:
            v, r = bad[0]
            raise RuntimeError(f'RSX_VC_CACHE_GPU_UPLOAD={v!r}: {r.returncode}\n{r.stdout}{r.stderr}')
        for name, (old, new) in MUTANTS.items():
            assert functions.count(old) == 1, name
            if not passes(build(directory, functions.replace(old, new), 'mutant')):
                raise RuntimeError(f'mutant survived: {name}')
    print(f'check_rsx_vc_cache_gpu_upload: switch values and device cases pass{"; SDK constants match" if header else ""}; '
          f'{len(MUTANTS)} mutants fail')


if __name__ == '__main__':
    main()
