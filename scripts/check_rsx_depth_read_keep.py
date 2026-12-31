"""RSX_DEPTH_READ_KEEP: compile the production depth transition code against a state-tracking command list.

Extracts depth_read_keep_on, depth_record_reads_slot, native_depth_keep_settle
and native_depth_transition from rsx_d3d12_native_depth.inc and runs authored
record sequences through them the way the record loop of render_frame does:
settle(record), begin, draw, end, and settle(NULL) after the loop. The fake
command list tracks the state of every depth attachment and fails when a
barrier's StateBefore is not the tracked state. Checked for both switch
values: every record sees its sampled attachments as PIXEL_SHADER_RESOURCE and
its DSV, clear and alias sources in DEPTH_WRITE; every batch ends with all
attachments in DEPTH_WRITE; with the switch on a run of records that read the
same attachment makes one pair of transitions, with it off one pair per
record. Live mutants of the settle rules must fail. The record loop's two
settle calls are checked in the backend source.
"""
import os
import re
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VIDEO = ROOT / 'vendor/ps3recomp/libs/video'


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
typedef uint8_t u8; typedef uint32_t u32; typedef uint64_t u64; typedef unsigned UINT;
#define RSX_D3D12_DEPTH_CAPACITY 8
enum { D3D12_RESOURCE_BARRIER_TYPE_TRANSITION = 0 };
#define D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES 0xFFFFFFFFu
typedef enum { D3D12_RESOURCE_STATE_DEPTH_WRITE = 0x10, D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE = 0x80 } D3D12_RESOURCE_STATES;
typedef struct { int id; } ID3D12Resource;
typedef struct { ID3D12Resource* pResource; u32 Subresource; D3D12_RESOURCE_STATES StateBefore, StateAfter; } D3D12_RESOURCE_TRANSITION_BARRIER;
typedef struct { int Type; int Flags; D3D12_RESOURCE_TRANSITION_BARRIER Transition; } D3D12_RESOURCE_BARRIER;
typedef struct ID3D12GraphicsCommandList ID3D12GraphicsCommandList;
typedef struct { void (*ResourceBarrier)(ID3D12GraphicsCommandList*, UINT, const D3D12_RESOURCE_BARRIER*); } CommandListVtbl;
struct ID3D12GraphicsCommandList { const CommandListVtbl* lpVtbl; };
typedef struct { ID3D12Resource* resource; } rsx_d3d12_depth_surface;
static ID3D12Resource resources[RSX_D3D12_DEPTH_CAPACITY];
static struct { ID3D12GraphicsCommandList* cmd_list; struct { rsx_d3d12_depth_surface surfaces[RSX_D3D12_DEPTH_CAPACITY]; } depth_cache; } s_d3d;
typedef struct { int is_clear; u32 depth_alias_mask, depth_slot, depth_sample_mask; u8 depth_sampled_slot[16]; } D3D12DrawRecord;

static int state[RSX_D3D12_DEPTH_CAPACITY + 1];
static unsigned failures, barriers;
static void check(int ok, const char* what) { if (!ok) { printf("FAIL %s\n", what); ++failures; } }
static void barrier(ID3D12GraphicsCommandList* list, UINT n, const D3D12_RESOURCE_BARRIER* b)
{
    (void)list;
    for (UINT i = 0; i < n; ++i) {
        int slot = b[i].Transition.pResource->id;
        check(b[i].Type == D3D12_RESOURCE_BARRIER_TYPE_TRANSITION, "transition barrier");
        check(b[i].Transition.StateBefore == (D3D12_RESOURCE_STATES)state[slot], "StateBefore is the tracked state");
        check(b[i].Transition.StateAfter != b[i].Transition.StateBefore, "no identity transition");
        state[slot] = b[i].Transition.StateAfter;
        ++barriers;
    }
}
static const CommandListVtbl vtbl = { barrier };
static ID3D12GraphicsCommandList list = { &vtbl };

@FUNCTIONS@

static D3D12DrawRecord reads(u32 a, u32 b)   /* sample slot a on unit 0 and slot b on unit 3 (0 = none) */
{
    D3D12DrawRecord r; memset(&r, 0, sizeof r);
    if (a) { r.depth_sample_mask |= 1u; r.depth_sampled_slot[0] = (u8)a; }
    if (b) { r.depth_sample_mask |= 1u << 3; r.depth_sampled_slot[3] = (u8)b; }
    return r;
}
static void record(const D3D12DrawRecord* r)
{
    native_depth_keep_settle(r);
    /* The DSV clear of the record, a clear record and native_depth_begin's
     * alias conversion run here: they expect DEPTH_WRITE. */
    if (r->depth_slot) check(state[r->depth_slot] == D3D12_RESOURCE_STATE_DEPTH_WRITE, "DSV slot is DEPTH_WRITE before the record");
    if (r->is_clear || r->depth_alias_mask)
        for (unsigned s = 1; s <= RSX_D3D12_DEPTH_CAPACITY; ++s)
            check(state[s] == D3D12_RESOURCE_STATE_DEPTH_WRITE, "clear and alias records start with every slot in DEPTH_WRITE");
    native_depth_transition(r, 1);
    for (unsigned u = 0; u < 16; ++u)
        if (r->depth_sample_mask & (1u << u))
            check(state[r->depth_sampled_slot[u]] == D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE, "sampled slot is a shader resource at the draw");
    if (r->depth_slot) check(state[r->depth_slot] == D3D12_RESOURCE_STATE_DEPTH_WRITE, "DSV slot is DEPTH_WRITE at the draw");
    native_depth_transition(r, 0);
}
static void batch_end(void)
{
    native_depth_keep_settle(NULL);
    for (unsigned s = 1; s <= RSX_D3D12_DEPTH_CAPACITY; ++s)
        check(state[s] == D3D12_RESOURCE_STATE_DEPTH_WRITE, "batch ends with every slot in DEPTH_WRITE");
}
int main(void)
{
    const int keep = depth_read_keep_on();
    check(depth_read_keep_on() == keep, "switch read once");
    s_d3d.cmd_list = &list;
    for (unsigned s = 1; s <= RSX_D3D12_DEPTH_CAPACITY; ++s) {
        resources[s - 1].id = (int)s; s_d3d.depth_cache.surfaces[s - 1].resource = &resources[s - 1];
        state[s] = D3D12_RESOURCE_STATE_DEPTH_WRITE;
    }
    /* Ten scene draws that sample the shadow map (slot 1) into slot 2's depth. */
    D3D12DrawRecord scene = reads(1, 0); scene.depth_slot = 2;
    barriers = 0;
    for (int i = 0; i < 10; ++i) record(&scene);
    batch_end();
    check(barriers == (keep ? 2u : 20u), keep ? "a run of readers makes one pair" : "one pair per record with the switch off");
    /* Reader, then a record that renders into the sampled slot, then readers again. */
    D3D12DrawRecord shadow = reads(0, 0); shadow.depth_slot = 1;
    record(&scene); record(&shadow); record(&scene); record(&scene);
    batch_end();
    /* Two slots, one dropped, a clear and an alias conversion in between. */
    D3D12DrawRecord both = reads(1, 3), one = reads(3, 0), clear = reads(0, 0), alias = reads(1, 0);
    clear.is_clear = 1; clear.depth_slot = 1; alias.depth_alias_mask = 1u << 5;
    record(&both); record(&one); record(&both); record(&clear); record(&both); record(&alias); record(&scene);
    batch_end();
    /* The same slot on two units transitions once. */
    D3D12DrawRecord twice = reads(4, 4);
    barriers = 0; record(&twice); batch_end();
    check(barriers == 2u, "a slot read on two units makes one pair");
    /* The settle searches up to the highest kept slot: a higher slot that stays
     * while a lower one goes, a lower one kept after a higher one, the last slot. */
    D3D12DrawRecord low_high = reads(2, RSX_D3D12_DEPTH_CAPACITY), high = reads(RSX_D3D12_DEPTH_CAPACITY, 0);
    D3D12DrawRecord high_low = reads(RSX_D3D12_DEPTH_CAPACITY, 2);
    barriers = 0; record(&low_high); record(&high); record(&high); record(&high_low); batch_end();
    check(barriers == (keep ? 6u : 12u), "the highest slot stays while a lower one goes and comes back");
    /* A record without depth reads leaves nothing in PIXEL_SHADER_RESOURCE. */
    D3D12DrawRecord none = reads(0, 0);
    record(&scene); record(&none);
    for (unsigned s = 1; s <= RSX_D3D12_DEPTH_CAPACITY; ++s)
        check(state[s] == D3D12_RESOURCE_STATE_DEPTH_WRITE, "a non-reading record returns every slot");
    batch_end();
    printf("keep=%d failures=%u\n", keep, failures);
    return failures ? 1 : 0;
}
'''

NAMES = ('static int depth_read_keep_on(void)',
         'static int depth_record_reads_slot(const D3D12DrawRecord* dr, unsigned slot)',
         'static void native_depth_keep_settle(const D3D12DrawRecord* dr)',
         'static void native_depth_transition(const D3D12DrawRecord* dr, int begin)')

# The slot != dr->depth_slot and !dr->is_clear guards are defensive: native_depth_prepare never
# lets a record sample its own DSV (feedback_skip) and gives clear records no depth reads, so a
# record that could tell them apart cannot occur and they have no mutants.
MUTANTS = {
    'alias conversion keeps the shader resource state': ('!dr->depth_alias_mask && ', ''),
    'non-reading record keeps the shader resource state': ('depth_record_reads_slot(dr, slot)) { top = slot; continue; }', '1) { top = slot; continue; }'),
    'batch end keeps the shader resource state': ('if (!s_depth_keep_srv[slot]) continue;', 'if (!s_depth_keep_srv[slot] || !dr) continue;'),
    'kept slot transitioned again': ('if (s_depth_keep_srv[slot]) { ++s_depth_keep_kept; continue; }', ''),
    'kept slot not recorded': ('s_depth_keep_srv[slot] = 1;', ''),
    'highest kept slot not raised': ('if (slot > s_depth_keep_top) s_depth_keep_top = slot;', ''),
    'highest kept slot lowered by a smaller one': ('if (slot > s_depth_keep_top) s_depth_keep_top = slot;', 's_depth_keep_top = slot;'),
    'kept slot missing from the next search': ('{ top = slot; continue; }', 'continue;'),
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


def run(exe, keep):
    env = dict(os.environ)
    env.pop('RSX_DEPTH_READ_KEEP', None)
    if keep is not None: env['RSX_DEPTH_READ_KEEP'] = keep
    return subprocess.run([str(exe)], capture_output=True, text=True, env=env, timeout=10)


def build(directory, functions, name):
    out = Path(directory); unit = out / f'{name}.c'; exe = out / (f'{name}.exe' if os.name == 'nt' else name)
    unit.write_text(FIXTURE.replace('@FUNCTIONS@', functions), encoding='utf-8')
    compile_c(unit, exe, out)
    return exe


def main():
    include = (VIDEO / 'rsx_d3d12_native_depth.inc').read_text(encoding='utf-8')
    state = include[include.index('static u8 s_depth_keep_srv['):]
    state = state[:state.index('\n', state.index('static u64 s_depth_keep_kept')) + 1]
    functions = state + '\n'.join(function(include, name) for name in NAMES)
    backend = (VIDEO / 'rsx_d3d12_backend.c').read_text(encoding='utf-8')
    render = function(backend, 'static void replay_vp_pass(const replay_batch* B)\n{')
    loop = render[render.index('phase_draw_batch_begin();'):]
    assert re.search(r'if \(!dr->is_vp\) continue;\s*native_depth_keep_settle\(dr\);', loop), \
        'the record loop settles before each VP record'
    end = loop.index('native_depth_keep_settle(NULL);')
    assert loop.index('native_depth_end(dr);') < end < loop.index('/* Leave the backbuffer bound for the dump/present epilogue. */'), \
        'the record loop settles every attachment after its last record'
    with tempfile.TemporaryDirectory(prefix='depth-read-keep-') as directory:
        exe = build(directory, functions, 'keep')
        for keep, expect in ((None, 0), ('0', 0), ('1', 1), ('2', 0), ('1 ', 0), ('', 0)):
            r = run(exe, keep)
            if r.returncode != 0 or f'keep={expect} failures=0' not in r.stdout:
                raise RuntimeError(f'RSX_DEPTH_READ_KEEP={keep!r}: {r.returncode}\n{r.stdout}{r.stderr}')
            if expect and 'RSX_DEPTH_READ_KEEP=1' not in r.stderr:
                raise RuntimeError('the switch is not announced')
        for name, (old, new) in MUTANTS.items():
            assert functions.count(old) == 1, name
            mutant = build(directory, functions.replace(old, new), 'mutant')
            r = run(mutant, '1')
            if r.returncode == 0:
                raise RuntimeError(f'mutant survived: {name}\n{r.stdout}')
    print(f'check_rsx_depth_read_keep: switch values and record sequences pass; {len(MUTANTS)} mutants fail')


if __name__ == '__main__':
    main()
