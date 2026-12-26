#!/usr/bin/env python3
"""Check of the native shadow pass consumer (issue 333, PassNative).

1. Audits the production text. The FIFO walk of cellGcmSys.c tests the marker
   word before the flip word, consumes 4 bytes for it and goes on: no hook of
   the native shadow pass stops the drain. The native mode leaves no span words
   in the FIFO, so the walk hashes the span in the compare mode only. The
   producer functions and the header declarations are used under
   MOTORSTORM_NATIVE_SHADOW_PASS only.
2. Builds scripts/fixtures/rsx_native_pass.cpp.in with the production decoder
   (rsx_commands.c), the producer (shadow_pass.cpp, fixture mode) and two C
   units that the check writes: the consumer section of rsx_d3d12_backend.c
   and the FIFO walk block of cellGcmSys.c. The span follows the traced shadow
   pass of frame A (batches 8650 and 8651 of the Deck run, 1763 draws in 389
   state runs) when the Deck CSV is present, else a row list of the same size.
   The guest run and the native run must give the same rows in the same order
   (draw, attribute layout, vertex bytes, constant block) and the same end
   state. The compare mode must report no mismatch, and a dropped guest draw
   must raise compare_mismatches. A marker without a published slot, with a
   slot out of range, or with another slot than the one published runs no draw.
3. Mutants of the walk block and of the consumer section must fail the fixture
   or the audit.
No game input; no performance claim."""
import argparse
import csv
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VIDEO = ROOT / 'vendor/ps3recomp/libs/video'
BACKEND = VIDEO / 'rsx_d3d12_backend.c'
GCM = VIDEO / 'cellGcmSys.c'
HEADER = VIDEO / 'rsx_d3d12_backend.h'
PRODUCER = ROOT / 'src/motorstorm/shadow_pass.cpp'
DECODER = VIDEO / 'rsx_commands.c'
FIXTURE = ROOT / 'scripts/fixtures/rsx_native_pass.cpp.in'
DECK_CSV = ROOT / 'temp/deck-runs/play-20261213T232405Z/rsx_draws.csv'
PASS = 'PASS rsx native pass'
INCLUDES = ('src', 'vendor/ps3recomp/libs/video', 'vendor/ps3recomp/include')
MACRO = 'MOTORSTORM_NATIVE_SHADOW_PASS'

C_BEGIN = '/* ---- Native shadow pass consumer (issue 333): begin'
C_END = '/* ---- Native shadow pass consumer (issue 333): end'
C_END_FULL = '/* ---- Native shadow pass consumer (issue 333): end ------------------------ */\n'
JOIN_BEGIN = '/* ---- Group fast path of the native pass (issue 333): begin'
JOIN_END = '/* ---- Group fast path of the native pass (issue 333): end'
JOIN_END_FULL = '/* ---- Group fast path of the native pass (issue 333): end ---------------- */\n'
W_BEGIN = '/* ---- Native shadow pass in the FIFO walk (issue 333): begin'
W_END = '/* ---- Native shadow pass in the FIFO walk (issue 333): end ---------------- */\n'

MARKER_IF = 'if ((w & MS_NDL_MARKER_MASK) == MS_NDL_MARKER_BASE) {'
MARKER_BODY = ('            s_fifo_getoff += 4;\n'
               '            gcm_native_pass_marker(&s_state, ea, w);\n'
               '            rsx_fifo_run_reset(0);   /* the pass wrote registers */\n'
               '            continue;\n')
WALKER_PINS = (
    'if (!pass) check = 1;',
    'pass->abi_version != MS_NDL_ABI_VERSION) check = 2;',
    'pass->fifo_start_ea != ea || pass->fifo_word_count == 0 ||',
    'pass->pass_id <= s_gnp.last_pass_id) check = 3;',
    'if (pass) ms_ndl_release_slot(slot);',
    'pass->fifo_hash != ms_ndl_span_hash(vm_base + span.fifo_start_ea, pass->fifo_word_count)',
)
DECLARATIONS = ('int rsx_d3d12_submit_native_pass(', 'void rsx_d3d12_compare_native_pass_begin(',
                'void rsx_d3d12_compare_guest_draw(', 'void rsx_d3d12_compare_native_pass_end(',
                'u32 np_join_upload(', 'int np_join_draw(')

C_PREFIX = '''#include "rsx_commands.h"
#include "rsx_d3d12_backend.h"
#include "motorstorm/native_draw_list.h"
#include "rsx_env_once.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#ifdef _WIN32
#include <windows.h>
#else
typedef union { struct { unsigned long LowPart; long HighPart; } u; long long QuadPart; } LARGE_INTEGER;
static int QueryPerformanceCounter(LARGE_INTEGER* t) { t->QuadPart = (long long)clock(); return 1; }
static int QueryPerformanceFrequency(LARGE_INTEGER* f) { f->QuadPart = CLOCKS_PER_SEC; return 1; }
#endif
/* The backend that the fixture registers. The consumer section reads its draw callbacks. */
rsx_backend s_d3d12_backend;
static struct { u32 draw_count; const rsx_state* current_rsx_state; } s_d3d; /* fixture stand-in of the backend state */
'''
C_SHIMS = '''
/* Exports of the fixture. */
rsx_backend* fixture_backend(void) { return &s_d3d12_backend; }
u32 fixture_state_compare(const rsx_state* walk, const rsx_state* live, char* names,
                          size_t names_size, u32* walk_value, u32* live_value)
{
    u64 w = 0, l = 0;
    const u32 n = np_state_compare(walk, live, names, names_size, &w, &l);
    if (walk_value) *walk_value = (u32)w;
    if (live_value) *live_value = (u32)l;
    return n;
}
'''
W_SHIMS = '''
/* Exports of the fixture. */
void fixture_marker(rsx_state* st, u32 ea, u32 w) { gcm_native_pass_marker(st, ea, w); }
void fixture_peek(void) { gcm_native_compare_peek(); }
void fixture_span(rsx_state* st, u32 ea) { gcm_native_compare_span(st, ea); }
void fixture_draw(rsx_state* st, u32 method, u32 data) { gcm_native_compare_draw(st, method, data); }
void fixture_walker_reset(void) { memset(&s_gnp, 0, sizeof s_gnp); }
u64 fixture_walker_rejected(void) { return s_gnp.rejected; }
'''

# (name, part, old, new). part: 'gcm' is the whole file of the walk, 'walker' the block, 'consumer'.
MUTANTS = [
    ('marker-without-slot-accepted', 'walker', '    if (!pass) check = 1;\n', '    if (0) check = 1;\n'),
    ('marker-reads-slot-zero', 'walker', 'const MsNativeDrawPass* pass = ms_ndl_acquire_slot(slot);',
     'const MsNativeDrawPass* pass = ms_ndl_acquire_slot(0);'),
    ('lost-draw', 'consumer', 'for (u32 i = 0; i < group->draw_count; i++) {',
     'for (u32 i = 0; i + 1u < group->draw_count; i++) {'),
    # Group fast path (issue 333): the first draw of a group takes the callback and makes the
    # record; the other draws join it. The fixture models the record: a draw of another state
    # run that joins draws with the kept state of that record.
    ('join-for-the-first-draw-of-a-group', 'consumer',
     'if (i && join_fn && join_fn(userdata, draw, host_epoch)) {',
     'if (join_fn && join_fn(userdata, draw, host_epoch)) {'),
    ('joined-draw-also-takes-the-callback', 'consumer',
     '                s_np.joined++;\n                delivered++;\n                continue;\n',
     '                s_np.joined++;\n                delivered++;\n'),
    ('wrong-draw-order', 'consumer',
     'for (u32 g = 0; g < pass->group_count; g++) {\n        ms_ndl_replay_group_state(pass, g, np_apply, st);',
     'for (u32 g = pass->group_count; g-- > 0;) {\n        ms_ndl_replay_group_state(pass, g, np_apply, st);'),
    ('constants-of-the-wrong-group', 'consumer', 'ms_ndl_replay_group_state(pass, g, np_apply, st);',
     'ms_ndl_replay_group_state(pass, (g + 1u) % pass->group_count, np_apply, st);'),
    ('stale-end-state', 'consumer',
     '    ms_ndl_replay_end_state(pass, np_apply, st, replayed_begins, &extra);\n',
     '    (void)replayed_begins; (void)extra;\n'),
    ('compare-counter-not-incremented', 'consumer',
     'ms_ndl_record_compare_result(draws, mismatched, fields);',
     'ms_ndl_record_compare_result(draws, 0u, 0u);'),
]
# (name, old, new) in the walk: the audit must reject each.
AUDIT_MUTANTS = [
    ('walker-stops-at-the-marker', MARKER_BODY,
     '            s_fifo_getoff += 4;\n            gcm_native_pass_marker(&s_state, ea, w);\n            break;\n'),
    ('marker-consumes-two-words',
     '            s_fifo_getoff += 4;\n            gcm_native_pass_marker(&s_state, ea, w);\n',
     '            s_fifo_getoff += 8;\n            gcm_native_pass_marker(&s_state, ea, w);\n'),
    ('marker-test-disabled', MARKER_IF, 'if (0 && (w & MS_NDL_MARKER_MASK) == MS_NDL_MARKER_BASE) {'),
    ('marker-hash-in-the-native-mode',
     'pass->pass_id <= s_gnp.last_pass_id) check = 3;\n    else {\n',
     'pass->pass_id <= s_gnp.last_pass_id) check = 3;\n'
     '    else if (pass->fifo_hash != ms_ndl_span_hash(vm_base + ea, pass->fifo_word_count)) check = 4;\n    else {\n'),
    ('marker-without-release', '    if (pass) ms_ndl_release_slot(slot);\n', '    (void)pass;\n'),
]


def read(path):
    return path.read_text(encoding='utf-8')


def section(text, begin, end):
    assert text.count(begin) == 1, 'one marker: ' + begin
    return text[text.index(begin):text.index(end) + len(end)]


def without_macro(text):
    return re.sub(r'#ifdef ' + MACRO + r'\n.*?#endif[^\n]*\n', '', text, flags=re.S)


def audit(gcm, backend, header):
    walker = section(gcm, W_BEGIN, W_END)
    consumer = section(backend, C_BEGIN, C_END_FULL)
    assert gcm.count(MARKER_IF) == 1, 'the walk tests the marker word at one place'
    # Group fast path (issue 333): the walk gives the draws after the first of a group to the
    # record side; the compare mode keeps one callback per draw.
    assert consumer.count('np_join_on() ? np_join : NULL') == 1 and \
        'const char* e = rsx_env_once("RSX_NATIVE_JOIN");\n    return e ? atoi(e) != 0 : 1;' in consumer and \
        consumer.count('np_join_upload(st, draw->first_index, draw->count, &rec, &buf);') == 1 and \
        consumer.count('np_join_draw(st, host_epoch, rec, buf, verts)') == 1 and \
        'if (!(draw->flags & MS_NDL_DRAW_INDEXED) || draw->prim_type != RSX_PRIMITIVE_TRIANGLES) return 0;' in consumer, \
        'the native mode joins the indexed TRIANGLES draws after the first of a group, behind RSX_NATIVE_JOIN'
    assert backend.count('np_walk(s_npc.walk, pass, npc_native_row, NULL, s_npc.walk);') == 1, \
        'the compare mode gives every draw to the row callback'
    join = section(backend, JOIN_BEGIN, JOIN_END_FULL)
    assert 'if (MAX_DRAWS - 1u - s_join_slots <= s_d3d.draw_count) return RSX_NO_CB_SLOT;' in join and \
        join.count('vp_record_slot_write(slot, pv->vs_idx, pv);') == 1 and \
        join.count('seg->cb_slot = slot;') == 1 and \
        join.count('if (pv->begin_epoch != host_epoch) return 0;') == 1, \
        'a joined draw takes a slot above the records and joins the record of its host draw only'
    assert backend.count('s_join_slots = 0;       /* and the constant slots of their joined draws */') == 1, \
        'the join slots empty with the segment pool in render_frame'
    assert consumer.index('u64 joined;   /* draws that joined') < consumer.index('static u32 np_walk('), \
        'the join counter is declared before the walk'
    assert gcm.index(MARKER_IF) < gcm.index('if ((w & 0xFFFF0000u) == 0xFEAD0000u) {'), \
        'the marker test stands before the test of the flip word'
    assert gcm.count(MARKER_BODY) == 1, 'the marker consumes 4 bytes and the walk goes on'
    assert 'break' not in walker, 'no hook of the native shadow pass stops the drain'
    assert gcm.count('if (s_gnp.active | s_gnp.armed) gcm_native_compare_span(&s_state, ea);') == 1, \
        'the walk checks the compare span before it reads each word'
    assert gcm.count('gcm_native_compare_peek();') == 2, \
        'the start of a drain pass arms a compare span, and the end of a span arms the next'
    assert gcm.count('gcm_native_compare_draw(') == 4, \
        'the definition and three call sites: the word loop and the two fast loops'
    assert 'ms_ndl_span_hash(vm_base + ea' not in walker, \
        'the native mode leaves no span words in the FIFO: the marker does not hash them'
    for pin in WALKER_PINS:
        assert walker.count(pin) == 1, 'the marker checks: ' + pin
    for name, text in (('cellGcmSys.c', gcm), ('rsx_d3d12_backend.c', backend)):
        rest = without_macro(text)
        assert 'ms_ndl_' not in rest and 'gcm_native_' not in rest and \
            'rsx_d3d12_submit_native_pass' not in rest, \
            name + ' uses the producer under ' + MACRO + ' only'
    before = backend[:backend.index(C_BEGIN)]
    after = backend[backend.index(C_END_FULL) + len(C_END_FULL):]
    assert before.endswith('#ifdef ' + MACRO + '\n') and after.startswith('#endif /* ' + MACRO + ' */'), \
        'the consumer section is one block under ' + MACRO
    assert consumer.count('ms_ndl_record_compare_result(draws, mismatched, fields);') == 1, \
        'the compare end records its result'
    assert consumer.count('rsx_set_backend(&s_np_noop_backend);') == 1 and \
        consumer.count('rsx_get_backend();') == 1 and consumer.count('rsx_set_backend(') == 2, \
        'the compare walk runs on a no-op backend and gives the live backend back'
    for name in DECLARATIONS:
        assert header.count(name) == 1, 'the backend header declares ' + name
        assert name not in without_macro(header), 'the declaration is under ' + MACRO + ': ' + name
    assert '#include "motorstorm/native_draw_list.h"' in header and \
        '#include "motorstorm/native_draw_list.h"' not in without_macro(header), \
        'the backend header includes the producer header under ' + MACRO


def toolchain(cc):
    environment = None
    if os.name == 'nt':
        if cc is None:
            cc = os.environ.get('MV_CLANG') or shutil.which('clang-cl')
        if not cc:
            sys.path.insert(0, str(ROOT / 'scripts'))
            from project import build_environment as _build_environment
            cc = _build_environment().get('MV_CLANG')
        if cc and Path(cc).name.lower() in ('cl', 'cl.exe', 'clang-cl', 'clang-cl.exe'):
            sys.path.insert(0, str(ROOT / 'scripts'))
            from project import build_environment
            environment = build_environment()
    if environment is None:
        environment = os.environ.copy()
    return cc or os.environ.get('CC', 'c++'), environment


def execute(command, env, name):
    done = subprocess.run(command, env=env, capture_output=True, text=True, errors='replace', timeout=900)
    if done.returncode:
        raise RuntimeError(name + ' failed (exit %d):\n%s%s' % (done.returncode, done.stdout, done.stderr))


def build(cc, env, out, consumer, walker):
    include = [str(ROOT / part) for part in INCLUDES] + [str(ROOT / 'src')]
    msvc = Path(cc).name.lower() in ('cl', 'cl.exe', 'clang-cl', 'clang-cl.exe')
    exe = str(out / ('rsx_native_pass.exe' if msvc else 'rsx_native_pass'))
    (out / 'consumer.c').write_text(C_PREFIX + consumer + C_SHIMS, encoding='utf-8', newline='\n')
    walker_prefix = ''.join(line for line in C_PREFIX.splitlines(keepends=True)
                         if 'rsx_backend s_d3d12_backend;' not in line and 'fixture stand-in' not in line)
    (out / 'walker.c').write_text(walker_prefix + walker + W_SHIMS, encoding='utf-8', newline='\n')
    (out / 'fixture.cpp').write_text(FIXTURE.read_text(encoding='utf-8'), encoding='utf-8', newline='\n')
    objects = []
    if msvc:
        common = [cc, '/nologo', '/O2', '/D_CRT_SECURE_NO_WARNINGS', '/D' + MACRO]
        common += ['/I' + directory for directory in include]
        for name in ('consumer', 'walker'):
            obj = str(out / (name + '.obj'))
            execute(common + ['/std:c11', '/c', str(out / (name + '.c')), '/Fo' + obj], env, name)
            objects.append(obj)
        obj = str(out / 'rsx_commands.obj')
        execute([cc, '/nologo', '/O2', '/D_CRT_SECURE_NO_WARNINGS', '/I' + include[1], '/I' + include[2],
                 '/std:c11', '/c', str(DECODER), '/Fo' + obj], env, 'rsx_commands.c')
        objects.append(obj)
        for name, path, extra in (('shadow_pass', PRODUCER, ['/DMOTORSTORM_SHADOW_PASS_FIXTURE']),
                                  ('fixture', out / 'fixture.cpp', [])):
            obj = str(out / (name + '.obj'))
            execute(common + ['/std:c++17', '/EHsc'] + extra + ['/c', str(path), '/Fo' + obj], env, name)
            objects.append(obj)
        execute([cc, '/nologo', '/Fe:' + exe] + objects, env, 'link')
    else:
        common = [cc, '-O2', '-D' + MACRO] + [part for directory in include for part in ('-I', directory)]
        for name in ('consumer', 'walker'):
            obj = str(out / (name + '.o'))
            execute(common + ['-x', 'c', '-std=gnu11', '-c', str(out / (name + '.c')), '-o', obj], env, name)
            objects.append(obj)
        obj = str(out / 'rsx_commands.o')
        execute([cc, '-O2', '-x', 'c', '-I', include[1], '-I', include[2], '-c', str(DECODER), '-o', obj],
                env, 'rsx_commands.c')
        objects.append(obj)
        for name, path, extra in (('shadow_pass', PRODUCER, ['-DMOTORSTORM_SHADOW_PASS_FIXTURE']),
                                  ('fixture', out / 'fixture.cpp', [])):
            obj = str(out / (name + '.o'))
            execute([cc, '-std=c++17', '-x', 'c++', '-O2', '-pthread'] + extra +
                    ['-c', str(path), '-o', obj], env, name)
            objects.append(obj)
        execute([cc, '-pthread', '-o', exe] + objects, env, 'link')
    return exe


def run(exe, out, rows):
    target = out / 'native_shadow_compare.csv'
    if target.exists():
        target.unlink()
    # The traced rows are a private capture. Without the file (a clean checkout) the
    # fixture generates rows with the counts of the traced frame.
    command = [exe, str(target)] + ([str(rows)] if rows.exists() else [])
    done = subprocess.run(command, cwd=out, env=os.environ.copy(),
                          capture_output=True, text=True, errors='replace', timeout=600)
    text = (done.stdout + done.stderr).strip()
    ok = done.returncode == 0 and PASS in text and target.exists()
    return ok, text


def first_failure(output, rc):
    lines = [line for line in output.splitlines() if line.startswith('FAIL')]
    return lines[0][:240] if lines else (output.splitlines()[-1][:240] if output else 'exit %d' % rc)


def deck_rows(path):
    """The shadow draws of frame A in FIFO order: (vertices, state_eq)."""
    rows = []
    with path.open(newline='', encoding='utf-8') as handle:
        for row in csv.DictReader(handle):
            if row['batch'] in ('8650', '8651') and row['rt0'] == '02B90000' and row['vp_w'] == '1024':
                rows.append((int(row['verts']), int(row['state_eq'])))
    assert len(rows) == 1763, 'frame A has 1763 shadow draws, the CSV holds %d' % len(rows)
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cc', default=None)
    parser.add_argument('--skip-mutants', action='store_true')
    parser.add_argument('--deck-csv', default=str(DECK_CSV), help='rsx_draws.csv of the Deck run')
    args = parser.parse_args()
    cc, env = toolchain(args.cc)
    gcm = read(GCM)
    backend = read(BACKEND)
    header = read(HEADER)
    audit(gcm, backend, header)
    consumer = section(backend, C_BEGIN, C_END_FULL)
    walker = section(gcm, W_BEGIN, W_END)
    rows = []
    path = Path(args.deck_csv)
    source = 'synthetic rows'
    if path.exists():
        rows = deck_rows(path)
        source = 'traced rows of ' + str(path.relative_to(ROOT) if path.is_relative_to(ROOT) else path)
    failures = 0
    with tempfile.TemporaryDirectory(prefix='rsx_native_pass_') as folder:
        out = Path(folder)
        rows_file = out / 'rows.txt'
        if rows:
            rows_file.write_text(''.join('%u %u\n' % row for row in rows), encoding='utf-8', newline='\n')
        exe = build(cc, env, out, consumer, walker)
        ok, output = run(exe, out, rows_file)
        print('fixture (%s): %s' % (source, output.splitlines()[-1] if output else 'no output'))
        for line in output.splitlines():
            if line.startswith('FAIL'):
                print(line)
        if not ok:
            failures += 1
            print('FAIL fixture (exit %s)' % first_failure(output, 1))
        if not args.skip_mutants:
            for name, part, old, new in MUTANTS:
                texts = {'gcm': gcm, 'walker': walker, 'consumer': consumer}
                if texts[part].count(old) != 1:
                    raise RuntimeError('mutant control did not find its text once: ' + name)
                texts[part] = texts[part].replace(old, new)
                try:
                    exe = build(cc, env, out, texts['consumer'], texts['walker'])
                except RuntimeError as error:
                    print('mutant %s: did not build: %s' % (name, str(error)[-300:].replace('\n', ' ')))
                    continue
                ok, output = run(exe, out, rows_file)
                if ok:
                    failures += 1
                    print('MUTANT SURVIVED %s' % name)
                else:
                    print('mutant %s: failed as required: %s' % (name, first_failure(output, 0)))
            for name, old, new in AUDIT_MUTANTS:
                if gcm.count(old) != 1:
                    raise RuntimeError('audit mutant control did not find its text once: ' + name)
                try:
                    audit(gcm.replace(old, new), backend, header)
                except AssertionError:
                    print('audit mutant %s: rejected' % name)
                else:
                    failures += 1
                    print('AUDIT MUTANT SURVIVED %s' % name)
    if failures:
        raise SystemExit('FAIL rsx native pass: %d failure(s)' % failures)
    print('%s: %s, %d mutants, %d audit mutants' % (
        PASS, source, 0 if args.skip_mutants else len(MUTANTS), 0 if args.skip_mutants else len(AUDIT_MUTANTS)))


if __name__ == '__main__':
    main()
