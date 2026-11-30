"""Check the index of the guest-FP PSO store against the scan it replaces, no GPU.

1. Compiles the production vp_fp_entry_matches, vp_fp_key_hash, vp_fp_store_find,
   vp_fp_cache_acquire and vp_fp_cache_put (rsx_d3d12_backend.c) with the production
   rsx_pipeline_cache.h over an authored store. Every lookup must answer what the
   original scan answers: the first entry whose fp_addr and key match. Scripted cases:
   a bucket that outlives a generation bump, a bucket that another key took, a
   replaced entry, a cleared store. Then a random schedule of puts (growth and FIFO
   replacement at the cap), generation bumps, negative entries (pso NULL), cleared
   stores and lookups of absent keys, with 8 buckets so that collisions are frequent.
   The fixture puts only keys that no entry matches, as the backend does.
2. Audits the backend: vp_get_fp_pso looks its key up through vp_fp_store_find with
   the key fields and keeps no scan of its own; the match, the hash and the lookup
   take one parameter list; the hash names every field the match compares;
   vp_fp_cache_put and a scan hit put their entry into the bucket; one bucket per
   entry at the cap.
Mutants of each part must fail. No game input; no performance claim.
Run: python scripts/check_rsx_fp_pso_index.py
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VIDEO = ROOT / 'vendor/ps3recomp/libs/video'
BACKEND = VIDEO / 'rsx_d3d12_backend.c'
WINDOWS = os.name == 'nt'

FIXTURE = r'''
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef uint32_t u32;
typedef uint64_t u64;
typedef uint16_t u16;
typedef struct ID3D12PipelineState ID3D12PipelineState;
typedef struct Vtbl { unsigned long (*Release)(ID3D12PipelineState*); } Vtbl;
struct ID3D12PipelineState {
    const Vtbl* lpVtbl;
};
static unsigned long fake_release(ID3D12PipelineState* p) { (void)p; return 0; }
static const Vtbl vtbl = {fake_release};
/* The fields of the production VPFPEntry that the index reads. */
typedef struct {
    u32 fp_addr; int vs_idx; u32 vs_hash; u32 gen; u32 blend; int nrt;
    u32 rtfmt; int exp32; u64 ucode_hash;
    u32 cmask; u32 cull; u64 bias_key; u32 alpha_key; u32 unnorm_key;
    u16 fpc_n;
    u64 ds_key; u64 alias_key; u64 native_depth_key; u32 cube_mask;
    ID3D12PipelineState* pso; u32 sampler_mask;
} VPFPEntry;
#define VP_FP_CACHE_INITIAL 4
#define VP_FP_CACHE_LIMIT 9          /* not a power of two: the FIFO cursor wraps */
#include "rsx_pipeline_cache.h"
static struct { VPFPEntry* vp_fp; rsx_pipeline_cache vp_fp_store; u32 vp_gen; } s_d3d;
@MATCH@
@INDEX@
@ACQUIRE@
@PUT@

static int fails;
#define CHECK(c) do { if (!(c)) { printf("FAIL line %d: %s\n", __LINE__, #c); if (++fails > 20) exit(1); } } while (0)
static unsigned seed = 4242u;
static unsigned rnd(void) { seed = seed * 1103515245u + 12345u; return seed >> 8; }

typedef struct {
    u32 fp_addr, vs_hash, blend, rtfmt, ucode_hash, cmask, cull, alpha_key, unnorm_key, cube_mask;
    int nrt, exp32;
    u64 bias_key, ds_key, alias_key, native_depth_key;
} Key;
#define KEY_ARGS(k) k.fp_addr, k.vs_hash, k.blend, k.nrt, k.rtfmt, k.exp32, k.ucode_hash, k.cmask, k.cull, \
                    k.bias_key, k.alpha_key, k.unnorm_key, k.cube_mask, k.ds_key, k.alias_key, k.native_depth_key

/* The scan the index replaces: the first entry with this address whose key matches. */
static int reference_find(Key k)
{
    for (int i = 0; i < (int)s_d3d.vp_fp_store.count; i++)
        if (s_d3d.vp_fp[i].fp_addr != k.fp_addr) continue;
        else if (vp_fp_entry_matches(&s_d3d.vp_fp[i], KEY_ARGS(k))) return i;
    return -1;
}
static ID3D12PipelineState psos[4];

/* The backend puts a key only after a lookup missed. */
static unsigned put_n, negatives, hits;
static void put(Key k)
{
    CHECK(reference_find(k) < 0);
    VPFPEntry e;
    memset(&e, 0, sizeof e);
    e.fp_addr = k.fp_addr; e.vs_hash = k.vs_hash; e.blend = k.blend; e.nrt = k.nrt; e.rtfmt = k.rtfmt;
    e.exp32 = k.exp32; e.ucode_hash = k.ucode_hash; e.cmask = k.cmask; e.cull = k.cull; e.bias_key = k.bias_key;
    e.alpha_key = k.alpha_key; e.unnorm_key = k.unnorm_key; e.cube_mask = k.cube_mask; e.ds_key = k.ds_key;
    e.alias_key = k.alias_key; e.native_depth_key = k.native_depth_key; e.gen = s_d3d.vp_gen;
    e.pso = (rnd() % 3) ? &psos[rnd() % 4] : NULL;        /* one third: a negative entry */
    e.fpc_n = (u16)(rnd() % 8); e.sampler_mask = rnd();
    negatives += e.pso == NULL;
    vp_fp_cache_put(&e);
    ++put_n;
    const int want = reference_find(k);
    CHECK(want >= 0);
    /* The new entry is the one and only entry that matches its key. */
    for (int i = 0; i < want; i++) CHECK(!vp_fp_entry_matches(&s_d3d.vp_fp[i], KEY_ARGS(k)));
    CHECK(vp_fp_store_find(KEY_ARGS(k)) == want);
}
static void lookup(Key k)
{
    const int got = vp_fp_store_find(KEY_ARGS(k)), want = reference_find(k);
    CHECK(got == want);
    hits += want >= 0;
}
static Key mutate(Key k, unsigned fields)
{
    for (unsigned f = 0; f < 17; ++f) {
        if (!(fields & (1u << f))) continue;
        switch (f) {
        case 0: k.fp_addr = 0x1000u * (1u + rnd() % 4); break;
        case 1: k.vs_hash = rnd() % 3; break;
        case 2: k.blend = rnd() % 4; break;
        case 3: k.nrt = 1 + (int)(rnd() % 4); break;
        case 4: k.rtfmt = rnd() % 3; break;
        case 5: k.exp32 = (int)(rnd() % 2); break;
        case 6: k.ucode_hash = 0x100000000ull * (rnd() % 5) + rnd(); break;
        case 7: k.cmask = rnd() % 4; break;
        case 8: k.cull = rnd() % 6; break;
        case 9: k.bias_key = 0x100000000ull * (rnd() % 3) + rnd(); break;
        case 10: k.alpha_key = rnd() % 8; break;
        case 11: k.unnorm_key = rnd() % 3; break;
        case 12: k.cube_mask = rnd() % 5; break;
        case 13: k.ds_key = 0x100000000ull * (rnd() % 3) + rnd(); break;
        case 14: k.alias_key = 0x100000000ull * (rnd() % 3) + rnd(); break;
        case 15: k.native_depth_key = rnd() % 3; break;
        default: break;
        }
    }
    return k;
}
static void clear_store(void)                    /* gpu_working_sets_release */
{
    for (unsigned i = 0; i < s_d3d.vp_fp_store.count; ++i) if (s_d3d.vp_fp[i].pso) s_d3d.vp_fp[i].pso->lpVtbl->Release(s_d3d.vp_fp[i].pso);
    free(s_d3d.vp_fp_store.data);
    memset(&s_d3d.vp_fp_store, 0, sizeof s_d3d.vp_fp_store);
    s_d3d.vp_fp = NULL;
}
static unsigned bucket_of(Key k) { return VP_FP_BUCKET(KEY_ARGS(k)); }

int main(void)
{
    for (unsigned i = 0; i < 4; ++i) psos[i].lpVtbl = &vtbl;
    CHECK(VP_FP_INDEX_SIZE == 8u);
    Key base = {0x1000u, 1, 2, 28, 0x11u, 0xFu, 4, 0, 1, 0x3u, 2, 1, 3, 4, 5, 6};
    /* The bucket outlives a generation bump: the entry stays, the key no longer matches. */
    clear_store(); s_d3d.vp_gen = 7;
    put(base);
    CHECK(vp_fp_store_find(KEY_ARGS(base)) == 0);
    s_d3d.vp_gen = 8;
    CHECK(vp_fp_store_find(KEY_ARGS(base)) == -1);
    /* The same key under the new generation is a second entry; the scan finds it. */
    put(base);
    CHECK(vp_fp_store_find(KEY_ARGS(base)) == 1);
    /* Another key takes the bucket of a live entry: the scan still finds the entry. */
    Key other = base;
    unsigned found = 0;
    for (unsigned v = 0; v < 64 && !found; ++v) {
        other.blend = 100u + v;
        if (other.blend != base.blend && bucket_of(other) == bucket_of(base)) found = 1;
    }
    CHECK(found);
    put(other);
    CHECK(vp_fp_store_find(KEY_ARGS(other)) == reference_find(other));
    CHECK(vp_fp_store_find(KEY_ARGS(base)) == 1);
    /* Fill to the cap, then one more put replaces the oldest entry (FIFO). */
    Key fill = base;
    while (s_d3d.vp_fp_store.count < VP_FP_CACHE_LIMIT) {
        fill.cull += 1u;
        if (reference_find(fill) < 0) put(fill);
    }
    CHECK(s_d3d.vp_fp_store.count == VP_FP_CACHE_LIMIT);
    Key more = base; more.cull += 100u;
    CHECK(reference_find(more) < 0);
    const unsigned before = put_n;
    put(more);
    CHECK(put_n == before + 1 && s_d3d.vp_fp_store.count == VP_FP_CACHE_LIMIT);
    CHECK(vp_fp_store_find(KEY_ARGS(more)) == reference_find(more));
    for (int i = 0; i < 16; ++i) { Key k = mutate(base, rnd() & 0x1FFFFu); lookup(k); }
    /* A cleared store answers nothing, also through stale buckets. */
    clear_store();
    lookup(base); lookup(other); lookup(more);
    CHECK(s_d3d.vp_fp_store.count == 0);
    put(other);
    CHECK(vp_fp_store_find(KEY_ARGS(other)) == 0 && vp_fp_store_find(KEY_ARGS(base)) == -1);

    /* Random schedule. */
    enum { HOT = 12 };
    Key hot[HOT];
    for (int i = 0; i < HOT; ++i) hot[i] = mutate(base, rnd() & 0x1FFFFu);
    clear_store(); s_d3d.vp_gen = 100;
    for (int step = 0; step < 60000; ++step) {
        switch (rnd() % 10) {
        case 0: case 1: { Key k = hot[rnd() % HOT]; if (rnd() % 4) k = mutate(k, 1u << (rnd() % 17));
                         if (reference_find(k) < 0) put(k); break; }
        case 2: ++s_d3d.vp_gen; break;
        case 3: if (rnd() % 16 == 0) clear_store(); break;
        default: break;
        }
        for (int q = 0; q < 6; ++q) {
            Key k = (rnd() % 3) ? hot[rnd() % HOT] : mutate(base, rnd() & 0x1FFFFu);
            if (rnd() % 5) k = mutate(k, (rnd() & 3) ? 1u << (rnd() % 17) : rnd() & 0x1FFFFu);
            lookup(k);
        }
    }
    printf("pso index: %u puts, %u negative entries, %u found lookups, 8 buckets\n", put_n, negatives, hits);
    CHECK(put_n > 5000 && hits > 2500 && negatives > 500);
    if (fails) return 1;
    return 0;
}
'''

RUNTIME_MUTANTS = [
    ('index-trusts-bucket',
     '        if (q->fp_addr == fp_addr &&\n'
     '            vp_fp_entry_matches(q, fp_addr, vs_hash, blend, nrt, rtfmt, exp32, ucode_hash, cmask, cull,\n'
     '                                bias_key, alpha_key, unnorm_key, cube_mask, ds_key, alias_key, native_depth_key))\n'
     '            return (int)(cand - 1u);\n',
     '        if (q->fp_addr == fp_addr) return (int)(cand - 1u);\n'),
    ('index-no-scan',
     '    for (int i = 0; i < (int)s_d3d.vp_fp_store.count; i++)\n'
     '        if (s_d3d.vp_fp[i].fp_addr == fp_addr &&\n',
     '    if (vp_fp_key_hash(fp_addr, vs_hash, blend, nrt, rtfmt, exp32, ucode_hash, cmask, cull,\n'
     '                       bias_key, alpha_key, unnorm_key, cube_mask, ds_key, alias_key, native_depth_key)) return -1;\n'
     '    for (int i = 0; i < (int)s_d3d.vp_fp_store.count; i++)\n'
     '        if (s_d3d.vp_fp[i].fp_addr == fp_addr &&\n'),
]

WIRING_MUTANTS = [
    ('hash-drops-generation', ' ^ (u64)s_d3d.vp_gen * 0xC2B2AE3Du', ''),
    ('hash-drops-depth-key', ' ^ ds_key * 0x9E3779B17F4A7C15ull', ''),
    ('put-leaves-bucket', '    s_vp_fp_index[VP_FP_BUCKET(e->fp_addr,', '    if (0) s_vp_fp_index[VP_FP_BUCKET(e->fp_addr,'),
    ('lookup-keeps-its-own-scan', 'const int hit = vp_fp_store_find(fp_addr, vs_hash, blend, nrt, (u32)rtfmt, exp32, uhash, cmask, cull, bias_key,\n'
     '                                     alpha_key, unnorm_key, cube_mask, ds_key, alias_key, native_depth_key);\n',
     'const int hit = -1; (void)vp_fp_store_find;\n'),
    ('lookup-passes-another-key', 'exp32, uhash, cmask, cull, bias_key,\n'
     '                                     alpha_key, unnorm_key, cube_mask, ds_key, alias_key, native_depth_key);\n'
     '    if (hit >= 0) {',
     'exp32, uhash, cmask, cull, bias_key,\n'
     '                                     alpha_key, 0, cube_mask, ds_key, alias_key, native_depth_key);\n'
     '    if (hit >= 0) {'),
    ('lookup-list-drifts', 'static int vp_fp_store_find(VP_FP_KEY_PARAMS)',
     'static int vp_fp_store_find(u32 fp_addr, u32 vs_hash, u32 blend, int nrt, u32 rtfmt, int exp32, \\\n'
     '                           u64 ucode_hash, u32 cmask, u32 cull, u64 bias_key, u32 alpha_key, \\\n'
     '                           u32 unnorm_key, u32 cube_mask, u64 ds_key, u64 alias_key, u64 native_depth_key)'),
]

MATCHED = ('fp_addr', 'vs_hash', 'gen', 'blend', 'nrt', 'rtfmt', 'exp32', 'ucode_hash', 'cmask', 'cull', 'bias_key',
           'alpha_key', 'unnorm_key', 'alias_key', 'cube_mask', 'ds_key', 'native_depth_key')

# The lookup call in vp_get_fp_pso: the key fields in order, without the generation
# (the match reads it from s_d3d.vp_gen) and with uhash as the microcode hash.
CALL_ARGS = ('fp_addr', 'vs_hash', 'blend', 'nrt', 'rtfmt', 'exp32', 'uhash', 'cmask', 'cull', 'bias_key',
             'alpha_key', 'unnorm_key', 'cube_mask', 'ds_key', 'alias_key', 'native_depth_key')


def read(path):
    return path.read_text(encoding='utf-8').replace('\r\n', '\n')


def function(text, signature):
    start = text.index(signature)
    opening = text.index('{', start)
    clean = re.sub(r"/\*[\s\S]*?\*/|//[^\n]*|\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'", lambda m: ' ' * len(m[0]), text)
    depth, i = 1, opening + 1
    while depth:
        depth += (clean[i] == '{') - (clean[i] == '}')
        i += 1
    return text[start:i]


def mutate(text, old, new):
    assert text.count(old) == 1, f'mutant anchor not unique: {old[:70]!r}'
    return text.replace(old, new)


def parts(backend):
    """The key list macro, the match, the index block (hash, table, lookup), acquire and put."""
    index = function(backend, 'static int vp_fp_store_find(')
    start = backend.index('#define VP_FP_INDEX_SIZE ')
    macro = backend.index('#define VP_FP_KEY_PARAMS ')
    end = macro
    for _ in range(3): end = backend.index('\n', end) + 1   # the key list has three lines
    return (backend[macro:end],
            function(backend, 'static int vp_fp_entry_matches('), backend[start:backend.index(index) + len(index)],
            function(backend, 'static VPFPEntry* vp_fp_cache_acquire(void)'),
            function(backend, 'static void vp_fp_cache_put(const VPFPEntry* e)'))


def audit(backend):
    macro, match, index, _, put = parts(backend)
    lookup = function(backend, 'static ID3D12PipelineState* vp_get_fp_pso(')
    call = re.search(r'const int hit = vp_fp_store_find\(([^;]*);\n    if \(hit >= 0\) \{', lookup)
    if not call:
        return 'vp_get_fp_pso does not look its key up through vp_fp_store_find'
    args = [a.strip() for a in call[1].replace('(u32)rtfmt', 'rtfmt').rstrip(')').split(',')]
    if args != list(CALL_ARGS):
        return f'vp_get_fp_pso passes {args}, not the key fields {list(CALL_ARGS)}'
    if 'vp_fp_entry_matches(' in lookup:
        return 'vp_get_fp_pso keeps a scan of its own'
    for name in ('vp_fp_entry_matches', 'vp_fp_key_hash', 'vp_fp_store_find'):
        signature = re.search(r'static \w+ ' + name + r'\([^)]*\)\n\{', backend)
        if not signature or 'VP_FP_KEY_PARAMS' not in signature[0]:
            return f'{name} does not take VP_FP_KEY_PARAMS'
    if not re.search(r'#define VP_FP_KEY_PARAMS u32 fp_addr, u32 vs_hash, u32 blend, int nrt, u32 rtfmt, int exp32, \\\n'
                     r' +u64 ucode_hash, u32 cmask, u32 cull, u64 bias_key, u32 alpha_key, \\\n'
                     r' +u32 unnorm_key, u32 cube_mask, u64 ds_key, u64 alias_key, u64 native_depth_key\n', macro):
        return 'VP_FP_KEY_PARAMS is not the key field list'
    compared = set(re.findall(r'q->(\w+)', match[match.index('{'):]))
    if compared != set(MATCHED):
        return f'the match compares {sorted(compared)}'
    body = function(backend, 'static u32 vp_fp_key_hash(')
    for field in MATCHED:
        if not re.search(r'\b' + ('s_d3d\\.vp_gen' if field == 'gen' else field) + r'\b', body):
            return f'the hash does not name {field}'
    size = re.search(r'#define VP_FP_INDEX_SIZE (\d+)u', backend)
    limit = re.search(r'#define VP_FP_CACHE_LIMIT (\d+)', backend)
    if not size or not limit or size[1] != limit[1]:
        return 'the index does not give one bucket per entry at VP_FP_CACHE_LIMIT'
    if not re.search(r'(?m)^    s_vp_fp_index\[VP_FP_BUCKET\([^;]*\)\] = \(u32\)\(slot - s_d3d\.vp_fp\) \+ 1u;\n\}', put):
        return 'vp_fp_cache_put does not put its slot into the bucket'
    if not re.search(r'(?m)^            s_vp_fp_index\[bucket\] = \(u32\)i \+ 1u;\n            return i;', index):
        return 'a scan hit does not put its entry into the bucket'
    return None


def compiler():
    if WINDOWS:
        if (ROOT / 'scripts/project.py').exists():
            sys.path.insert(0, str(ROOT / 'scripts'))
            from project import build_environment
            os.environ.update(build_environment())
        cc = os.environ.get('MV_CLANG') or shutil.which('clang-cl')
    else:
        cc = os.environ.get('CC') or shutil.which('cc') or shutil.which('clang')
    if not cc:
        raise SystemExit('C compiler required')
    return cc


def source(backend):
    macro, match, index, acquire, put = parts(backend)
    index = mutate(index, '#define VP_FP_INDEX_SIZE 4096u',
                   '#define VP_FP_INDEX_SIZE 8u   /* fixture: collisions are frequent */')
    return (FIXTURE.replace('@MATCH@\n', macro + match + '\n').replace('@INDEX@\n', index + '\n')
            .replace('@ACQUIRE@\n', acquire + '\n').replace('@PUT@\n', put + '\n'))


def build(cc, text, exe, directory):
    src = directory / (exe.stem + '.c')
    src.write_text(text, encoding='utf-8')
    if WINDOWS:
        cmd = [cc, '/nologo', '/TC', '/O2', '/UNDEBUG', '/D_CRT_SECURE_NO_WARNINGS', '/I' + str(VIDEO), str(src),
               '/Fo' + str(directory) + os.sep, '/Fe' + str(exe)]
    else:
        cmd = [cc, '-std=gnu11', '-O2', '-UNDEBUG', '-I' + str(VIDEO), str(src), '-o', str(exe)]
    r = subprocess.run(cmd, cwd=directory, capture_output=True, text=True, timeout=180)
    if r.returncode:
        raise SystemExit(f'compile failed: {" ".join(cmd)}\n{r.stdout}\n{r.stderr}')


def run(exe):
    try:
        return subprocess.run([str(exe)], capture_output=True, text=True, timeout=60)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess([str(exe)], 124, '', 'timeout')


def main():
    backend = read(BACKEND)
    problem = audit(backend)
    if problem:
        raise SystemExit('FAIL audit: ' + problem)
    for name, old, new in WIRING_MUTANTS:
        if not audit(mutate(backend, old, new)):
            raise SystemExit(f'FAIL mutant {name} survived the audit')
        print(f'mutant {name} caught (audit)')
    cc = compiler()
    with tempfile.TemporaryDirectory(prefix='rsx-fp-pso-index-') as td:
        d = Path(td)
        exe = d / ('pso_index.exe' if WINDOWS else 'pso_index')
        build(cc, source(backend), exe, d)
        r = run(exe)
        if r.returncode:
            raise SystemExit(f'FAIL fixture:\n{r.stdout}{r.stderr}')
        print(r.stdout.strip())
        for name, old, new in RUNTIME_MUTANTS:
            m = d / (name.replace('-', '_') + ('.exe' if WINDOWS else ''))
            build(cc, source(mutate(backend, old, new)), m, d)
            r = run(m)
            if r.returncode == 0:
                raise SystemExit(f'FAIL mutant {name} survived:\n{r.stdout}')
            why = r.stdout.strip().splitlines()[0] if r.stdout.strip() else r.stderr.strip()[:90]
            print(f'mutant {name} caught ({why})')
    print('PASS: PSO store index answers as the scan; audit and mutants')


if __name__ == '__main__':
    main()
