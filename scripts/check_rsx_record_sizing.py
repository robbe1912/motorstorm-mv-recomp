"""Audit every consumer of the record capacity in rsx_d3d12_backend.c.

MAX_DRAWS is the capacity in force (a runtime value; RSX_DRAWS=<n> raises it
up to the ceiling RSX_DRAWS_LIMIT). A static array that a record or a
per-draw slot can index must use the ceiling, not the runtime value, and a
loop, guard, heap size or stride must use the runtime value, not the ceiling.
The audit lists each ceiling extent and runs the production state clear and
the production descriptor-table hash at a capacity below the ceiling.
Backend mutants must be exposed. No game input; no performance claim."""
import os
from pathlib import Path
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parent.parent
VIDEO = ROOT / 'vendor/ps3recomp/libs/video'
SOURCE = (VIDEO / 'rsx_d3d12_backend.c').read_text(encoding='utf-8')

# Every code line that may name the ceiling. A new line here is a new fixed-size
# consumer of the record capacity: audit it, then add it.
CEILING_LINES = {
    '#ifndef RSX_DRAWS_LIMIT',
    '#define RSX_DRAWS_LIMIT   8192',
    '#if RSX_DRAWS_LIMIT < RSX_MAX_DRAWS || RSX_DRAWS_LIMIT > 16384 || (RSX_DRAWS_LIMIT & (RSX_DRAWS_LIMIT - 1))',
    '#error "RSX_DRAWS_LIMIT must be a power of two in RSX_MAX_DRAWS..16384"',
    '#define VP_VS_CACHE RSX_DRAWS_LIMIT',
    'static D3D12DrawRecord s_draw_store[2][RSX_DRAWS_LIMIT];',
    'static u8 s_phase_small[RSX_DRAWS_LIMIT];',
    'static PhaseDrawRow s_draw_rows[RSX_DRAWS_LIMIT];',
    '#define RSX_GPU_REFERENCES_MAX (RSX_DRAWS_LIMIT + 1)',
    '{ static u8 whole[RSX_DRAWS_LIMIT * RSX_BATCH_RING_MAX]; static u32 mark; static void* heap;',
    'static DrawSRV s_draw_srv[RSX_DRAWS_LIMIT][16];',
    'static u32 s_draw_srv_base[RSX_DRAWS_LIMIT];',
    'static u32 s_srv_table_hash[RSX_DRAWS_LIMIT * 2];',
    'static DrawPSOCache s_draw_pso[RSX_DRAWS_LIMIT];',
    'static D3D12DrawRecord kept[RSX_DRAWS_LIMIT];',
    'static D3D12DrawRecord moved[RSX_DRAWS_LIMIT];',
    'rsx_record_capacity_init(RSX_MAX_DRAWS, RSX_DRAWS_LIMIT);',
}
# Runtime values: never an array extent.
RUNTIME_NAMES = ('MAX_DRAWS', 'SRV_HEAP_SIZE', 'PHASE_QUERIES')
# The arrays sized by the ceiling, directly or through a macro.
CEILING_ARRAYS = ('vp_vs[VP_VS_CACHE]', 's_draw_store', 's_phase_small', 's_draw_rows',
                  'rsx_gpu_references objects[RSX_GPU_REFERENCES_MAX]', 'whole', 's_draw_srv', 's_draw_srv_base',
                  's_srv_table_hash', 'kept', 'moved')
# The hash of the descriptor tables is sized by the capacity in force.
SRV_MASKS = ('u32 slot = (u32)hash & SRV_TABLE_HASH_MASK;', 'slot = (slot + 1) & SRV_TABLE_HASH_MASK;')
SRV_CLEAR = 'memset(s_srv_table_hash, 0, (size_t)MAX_DRAWS * 2u * sizeof s_srv_table_hash[0]);'
INIT = 'rsx_record_capacity_init(RSX_MAX_DRAWS, RSX_DRAWS_LIMIT);'
INIT_DEFINE = 'int rsx_d3d12_backend_init(u32 width, u32 height, const char* title)\n{'
CLEAR_START = '    /* The record array is sized by RSX_DRAWS_LIMIT.'


def code(text):
    """Text without block comments and whole-line // comments; line numbers are kept."""
    text = re.sub(r'/\*.*?\*/', lambda m: re.sub(r'[^\n]', ' ', m.group(0)), text, flags=re.S)
    return '\n'.join('' if line.lstrip().startswith('//') else line for line in text.split('\n'))


def static_failures(source):
    """Static rules over the backend text."""
    bad = []
    stripped = code(source)
    if not re.search(r'^#define MAX_DRAWS\s+\(s_record_capacity\)$', stripped, re.M):
        bad.append('MAX_DRAWS is not the runtime capacity s_record_capacity')
    if (stripped.count('#include "rsx_record_capacity.h"') != 1
            or stripped.index('#include "rsx_record_capacity.h"') > stripped.index('#define MAX_DRAWS')):
        bad.append('rsx_record_capacity.h must be included once, before MAX_DRAWS is defined')
    for n, line in enumerate(stripped.split('\n'), 1):
        for m in re.finditer(r'\[([^\]]*)\]', line):
            if not re.fullmatch(r'[\w\s\*{]+(?:\[\d+\])?', line[:m.start()]):   # an index expression, not a declaration
                continue
            for name in RUNTIME_NAMES:
                if re.search(r'\b' + name + r'\b', m.group(1)):
                    bad.append(f'line {n}: array extent from the runtime value {name}: {line.strip()}')
        if 'RSX_DRAWS_LIMIT' in line and line.strip() not in CEILING_LINES:
            bad.append(f'line {n}: RSX_DRAWS_LIMIT outside the audited lines: {line.strip()}')
        if '4095u' in line or 'sizeof s_srv_table_hash)' in line:
            bad.append(f'line {n}: descriptor-table hash sized by a literal: {line.strip()}')
    for mask in SRV_MASKS:
        if stripped.count(mask) != 1:
            bad.append('descriptor-table hash mask missing: ' + mask)
    if stripped.count(SRV_CLEAR) != 1:
        bad.append('descriptor-table hash clear does not follow the capacity: ' + SRV_CLEAR)
    if stripped.count('rsx_record_capacity_init(') != 1 or stripped.count(INIT) != 1:
        bad.append('the record capacity must be set once, by ' + INIT)
    else:
        start = stripped.index(INIT_DEFINE)
        body = stripped[start:stripped.index('\n}\n', start)]
        if (body.count(INIT) != 1 or 'memset(&s_d3d' not in body or 'init_d3d12(' not in body
                or body.index(INIT) > body.index('memset(&s_d3d')
                or body.index(INIT) > body.index('init_d3d12(')):
            bad.append('the record capacity must be set before the state clear and init_d3d12')
    return bad


def span(source, start_marker, end_marker='\n}\n'):
    start = source.index(start_marker)
    return source[start:source.index(end_marker, start) + len(end_marker)]


def srv_types(source):
    """The DrawSRV type: the last typedef before its closing brace."""
    end = source.index('} DrawSRV;\n') + len('} DrawSRV;\n')
    return source[source.rindex('typedef struct {', 0, end):end]


# Declarations of the descriptor-table hash. A mutant may change an extent or
# the mask, so the fixtures take the whole declaration line.
SRV_TABLE_LINES = (
    r'^static DrawSRV s_draw_srv\[[^\n]*\];$',
    r'^static u32 s_draw_srv_base\[[^\n]*\];$',
    r'^#define SRV_TABLE_HASH_MASK[^\n]*$',
    r'^static u32 s_srv_table_hash\[[^\n]*\];$',
    r'^static int s_srv_collect = 0;$',
    r'^static u32 s_srv_created = 0, s_srv_tables_reused = 0, s_pso_binds = 0, s_srv_binds = 0;$',
)


def production(source):
    """The backend text the fixtures compile."""
    return {
        'defines': (re.search(r'^#define MAX_DRAWS[^\n]*', source, re.M).group(0) + '\n'
                    + re.search(r'^#ifndef RSX_DRAWS_LIMIT\n#define RSX_DRAWS_LIMIT[^\n]*\n#endif\n',
                                source, re.M).group(0)),
        'clear': span(source, CLEAR_START, '\n    }\n'),
        'srv_types': srv_types(source),
        'srv_tables': '\n'.join(re.search(line, source, re.M).group(0) for line in SRV_TABLE_LINES),
        'srv_clear': re.search(r'^    memset\(s_srv_table_hash, 0, [^\n]*\);$', source, re.M).group(0),
        'srv_finish': span(source, 'static void srv_finish_table(u32 d)'),
    }


TYPES = '''#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef unsigned char u8;
typedef uint32_t u32;
typedef uint64_t u64;
#define RSX_MAX_DRAWS 4   /* the build default: RSX_DRAWS raises the capacity above it */
static u32 s_record_capacity;   /* stand-in for the declaration in rsx_record_capacity.h */
'''

# The state clear at capacities 1, 3 and the ceiling 8. The records between the
# capacity and the ceiling must keep their bytes; everything else is cleared.
CLEAR_FIXTURE = TYPES + '''@DEFINES@
typedef struct { u8 b[6]; } D3D12DrawRecord;
typedef struct { u8 head[5]; D3D12DrawRecord* draws; u8 tail[7]; } D3D12State;
static D3D12State s_d3d;
static D3D12DrawRecord s_draw_store[2][RSX_DRAWS_LIMIT];
static void clear_state(void)
{
@CLEAR@}
static int check(u32 capacity)
{
    const u8* bytes;
    size_t i, held;
    int bad = 0;
    memset(&s_d3d, 0xAA, sizeof s_d3d);
    memset(s_draw_store, 0xAA, sizeof s_draw_store);
    s_record_capacity = capacity;
    clear_state();
    if (s_d3d.draws != s_draw_store[0]) { printf("the record pointer is not set\\n"); return 1; }
    s_d3d.draws = NULL;
    bytes = (const u8*)&s_d3d;
    for (i = 0; i < sizeof s_d3d; i++) if (bytes[i]) { printf("state byte %zu is %02x\\n", i, bytes[i]); bad = 1; }
    bytes = (const u8*)s_draw_store;
    held = (size_t)capacity * sizeof s_draw_store[0][0];
    for (i = 0; i < sizeof s_draw_store; i++) {
        const u8 want = i < held ? 0x00 : 0xAA;
        if (bytes[i] != want) {
            printf("capacity %u: byte %zu is %02x, want %02x\\n", capacity, i, bytes[i], want);
            bad = 1;
        }
    }
    return bad;
}
int main(void)
{
    int bad = check(1);
    bad |= check(3);
    bad |= check(RSX_DRAWS_LIMIT);
    if (!bad) puts("clear ok");
    return bad;
}
'''

# The descriptor-table hash at the ceiling 8 and at half of it. A batch clears
# and probes only twice the capacity in force entries, and a batch of distinct
# tables never fails to find a free entry.
SRV_FIXTURE = TYPES + '''@DEFINES@
typedef void* ID3D12Resource;
typedef unsigned UINT;
typedef int DXGI_FORMAT;
#define DRAW_SRV_BASE 64u
@SRV_TYPES@
@SRV_TABLES@
static void srv_write_ex(u32 heap_slot, ID3D12Resource* res, DXGI_FORMAT fmt, UINT mapping, int cube)
{
    (void)res; (void)fmt; (void)mapping; (void)cube;
    (void)s_pso_binds; (void)s_srv_binds;   /* this fixture writes tables only; the bind counters stay at zero */
    if (heap_slot < DRAW_SRV_BASE) { puts("SRV below the draw windows"); exit(5); }
    s_srv_created++;
}
@SRV_FINISH@
static void begin_batch(void)
{
@SRV_CLEAR@}
static void table(u32 d, int id)
{
    u32 u;
    for (u = 0; u < 16; u++) {
        s_draw_srv[d][u].res = (ID3D12Resource)(uintptr_t)(id + 1);
        s_draw_srv[d][u].fmt = (DXGI_FORMAT)(id + 10);
        s_draw_srv[d][u].mapping = (UINT)(id + 100);
        s_draw_srv[d][u].cube = 0;
    }
    s_draw_srv_base[d] = 0;
}
static int check(u32 capacity)
{
    u32 i, d;
    int bad = 0;
    s_record_capacity = capacity;
    if (SRV_TABLE_HASH_MASK != capacity * 2u - 1u) {
        printf("capacity %u: the table hash mask is %u, want %u\\n", capacity, SRV_TABLE_HASH_MASK,
               capacity * 2u - 1u);
        bad = 1;
        return bad;   /* a wrong mask must not send the probe out of the array */
    }
    for (i = 0; i < RSX_DRAWS_LIMIT * 2u; i++) s_srv_table_hash[i] = 0xEEEEEEEEu;
    s_srv_created = s_srv_tables_reused = 0;
    begin_batch();
    for (i = 0; i < RSX_DRAWS_LIMIT * 2u; i++) {
        const u32 want = i < capacity * 2u ? 0u : 0xEEEEEEEEu;
        if (s_srv_table_hash[i] != want) {
            printf("capacity %u: entry %u is %08x after the batch clear, want %08x\\n",
                   capacity, i, s_srv_table_hash[i], want);
            bad = 1;
        }
    }
    for (d = 0; d < capacity; d++) {             /* every table distinct: the worst case */
        table(d, (int)d);
        srv_finish_table(d);
        if (s_draw_srv_base[d] != DRAW_SRV_BASE + d * 16) {
            printf("capacity %u: draw %u shares a table (%u != %u)\\n", capacity, d,
                   s_draw_srv_base[d], DRAW_SRV_BASE + d * 16);
            bad = 1;
        }
    }
    if (s_srv_created != capacity * 16u) {      /* 16 descriptors per distinct table */
        printf("capacity %u: %u descriptors written, want %u\\n", capacity, s_srv_created, capacity * 16u);
        bad = 1;
    }
    table(capacity - 1u, (int)(capacity / 2u));   /* equal to an earlier table: shared */
    srv_finish_table(capacity - 1u);
    if (s_srv_tables_reused != 1 || s_draw_srv_base[capacity - 1u] != s_draw_srv_base[capacity / 2u]) {
        printf("capacity %u: an equal table was not shared\\n", capacity);
        bad = 1;
    }
    for (i = 0; i < RSX_DRAWS_LIMIT * 2u; i++) {
        if (i >= capacity * 2u && s_srv_table_hash[i] != 0xEEEEEEEEu) {
            printf("capacity %u: entry %u is used above twice the capacity\\n", capacity, i);
            bad = 1;
        }
        if (i < capacity * 2u && s_srv_table_hash[i] > capacity) {
            printf("capacity %u: entry %u holds draw %u\\n", capacity, i, s_srv_table_hash[i] - 1u);
            bad = 1;
        }
    }
    return bad;
}
int main(void)
{
    int bad = check(RSX_DRAWS_LIMIT);
    bad |= check(RSX_DRAWS_LIMIT / 2u);
    if (!bad) puts("tables ok");
    return bad;
}
'''

# name: (old, new) on the backend text; the old text must occur once.
MUTANTS = {
    'runtime-defined-as-constant': ('#define MAX_DRAWS         (s_record_capacity)',
                                    '#define MAX_DRAWS         RSX_MAX_DRAWS'),
    'extent-from-runtime': ('static D3D12DrawRecord s_draw_store[2][RSX_DRAWS_LIMIT];',
                            'static D3D12DrawRecord s_draw_store[2][MAX_DRAWS];'),
    'new-ceiling-consumer': ('static u8 s_phase_small[RSX_DRAWS_LIMIT];',
                             'static u8 s_phase_small[RSX_DRAWS_LIMIT + 1];'),
    'srv-literal-mask': ('u32 slot = (u32)hash & SRV_TABLE_HASH_MASK;', 'u32 slot = (u32)hash & 4095u;'),
    'clear-whole-store': ('memset(s_draw_store[0], 0, (size_t)MAX_DRAWS * sizeof s_draw_store[0][0]);',
                          'memset(s_draw_store, 0, sizeof s_draw_store);'),
    'clear-no-records': ('        memset(s_draw_store[0], 0, (size_t)MAX_DRAWS * sizeof s_draw_store[0][0]);\n', ''),
    'clear-no-state': ('        memset(&s_d3d, 0, sizeof s_d3d);\n        memset(s_draw_store', '        memset(s_draw_store'),
    'clear-no-pointer': ('        s_d3d.draws = s_draw_store[0];\n', ''),
    'srv-mask-at-ceiling': ('#define SRV_TABLE_HASH_MASK (MAX_DRAWS * 2u - 1u)',
                           '#define SRV_TABLE_HASH_MASK (RSX_DRAWS_LIMIT * 2u - 1u)'),
    'srv-whole-clear': ('memset(s_srv_table_hash, 0, (size_t)MAX_DRAWS * 2u * sizeof s_srv_table_hash[0]);',
                        'memset(s_srv_table_hash, 0, sizeof s_srv_table_hash);'),
}


def mutate(source, name):
    """The named mutant of the backend text."""
    if name != 'init-after-alloc':
        old, new = MUTANTS[name]
        assert source.count(old) == 1, name
        return source.replace(old, new)
    # The capacity is set after the allocations that follow it.
    old = '    ' + INIT + '\n\n'
    assert source.count(old) == 1, name
    source = source.replace(old, '', 1)
    call = '    if (init_d3d12(width, height) != 0) {'
    assert source.count(call) == 1, name
    return source.replace(call, '    ' + INIT + '\n' + call, 1)


def error_line(output):
    """The first compiler error, else the end of the compiler output."""
    lines = output.strip().split('\n')
    return next((line[:160] for line in lines if 'error' in line), lines[-1][:160] if lines else '')


def build(out, name, text, env):
    src, exe = out / (name + '.c'), out / (name + ('.exe' if os.name == 'nt' else ''))
    src.write_text(text, encoding='utf-8', newline='\n')
    if os.name == 'nt':
        command = [env['MV_CLANG'], '/nologo', '/std:c11', '/W3', '/DRSX_DRAWS_LIMIT=8', str(src),
                   '/Fe' + str(exe), '/Fo' + str(out / (name + '.obj'))]
    else:
        command = [os.environ.get('CC', 'cc'), '-std=c11', '-Wall', '-Wextra', '-Werror', '-DRSX_DRAWS_LIMIT=8',
                   str(src), '-o', str(exe)]
    r = subprocess.run(command, cwd=out, env=env, capture_output=True, text=True, timeout=120)
    if r.returncode:
        raise RuntimeError(name + ' build failed: ' + error_line(r.stdout + r.stderr))
    return exe


def run(exe, want):
    r = subprocess.run([str(exe)], capture_output=True, text=True, timeout=20)
    note = ' (crash)' if r.returncode < 0 or r.returncode > 255 else ''
    return (r.returncode == 0 and r.stdout.strip() == want, str(r.returncode) + note,
            (r.stdout + r.stderr).strip().split('\n')[0][:160])


def failures(source, out, env):
    """Observed results that differ from the specified capacity behavior."""
    bad = []
    try:
        parts = production(source)
    except (ValueError, AttributeError) as e:
        parts = None
        bad.append('extraction failed: ' + repr(e))
    if parts:
        srv = SRV_FIXTURE.replace('@DEFINES@', parts['defines']).replace('@SRV_TYPES@', parts['srv_types'])
        srv = srv.replace('@SRV_TABLES@', parts['srv_tables']).replace('@SRV_FINISH@', parts['srv_finish'])
        srv = srv.replace('@SRV_CLEAR@', parts['srv_clear'])
        for name, text, want in (('clear', CLEAR_FIXTURE.replace('@DEFINES@', parts['defines'])
                                  .replace('@CLEAR@', parts['clear']), 'clear ok'),
                                 ('srv', srv, 'tables ok')):
            try:
                ok, exit_code, output = run(build(out, name, text, env), want)
            except RuntimeError as e:
                ok, exit_code, output = False, 'build', str(e)
            if not ok:
                bad.append(f'{name} fixture: exit {exit_code}: {output}')
    return bad + ['static: ' + line for line in static_failures(source)]


def main():
    if os.name == 'nt':
        from project import build_environment
        env = build_environment()
    else:
        env = dict(os.environ)
    with tempfile.TemporaryDirectory(prefix='rsx-record-sizing-') as directory:
        out = Path(directory)
        bad = failures(SOURCE, out, env)
        if bad:
            raise RuntimeError('production backend: ' + '; '.join(bad))
        for name in (*MUTANTS, 'init-after-alloc'):
            source = mutate(SOURCE, name)
            assert source != SOURCE, name
            bad = failures(source, out, env)
            if not bad:
                raise RuntimeError(name + ' mutant was not exposed')
            print(f'mutant {name}: exposed by ' + '; '.join(b[:120] for b in bad[:3]))
    print(f'PASS: MAX_DRAWS is the runtime capacity; the {len(CEILING_ARRAYS)} arrays '
          f'{", ".join(CEILING_ARRAYS)} use the ceiling RSX_DRAWS_LIMIT and no other line names it; the state '
          f'clear and the descriptor-table hash follow the capacity (capacities 1, 3, 8 and 8, 4); '
          f'{len(MUTANTS) + 1} backend mutants exposed')


if __name__ == '__main__':
    main()
