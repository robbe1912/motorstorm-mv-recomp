#!/usr/bin/env python3
"""FIFO trace ring of the vendored cellGcmSys.c: written only with GCM_RECDBG (issue 333).

Parts:
  audit   text pins on cellGcmSys.c: the reader gcm_fifo_dump_around returns
          at once without GCM_RECDBG; the walker reads the switch once,
          before its loop; each write to the ring stands inside the gate.
          Mutants on those texts must make the audit raise.
  run     rsx_fifo_trace.c with the production source: a stream of 200
          headers with a count of 0. Off: the ring keeps its fill and its
          index stays 0. On (GCM_RECDBG=1): the index counts the words, the
          ring holds the last 64 words in order and the reader prints them.
          The two modes are two processes (the switch is read once).
  mutants compiled mutants of the production source: each must make a run fail.
  flip line (issue 333) the counter line [fifocnt] prints once per flip, and
          only the drain prints it. audit_flip_line pins the texts: one
          printer, two callers (the taker of the direct flip and the marker
          word), the thread of gcm_flip_request only sets the flag, inside
          the direct block after its rejection checks. rsx_fifo_flip_line.c
          runs the whole production file through the import path
          cellGcmSetFlip -> cellGcmSetFlipCommand -> gcm_flip_request, in the
          block path and in the per-word path (RSX_FIFO_BLOCK=0): one line
          per flip in the three paths (direct flip, marker word, non-marker
          flip word); passed + unknown == words on every line; a rejected
          request prints no line. Four compiled mutants must make it fail.

Windows only (clang-cl through project.build_environment()). No game input.
"""
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
PS3 = ROOT / 'vendor/ps3recomp'
GCM = PS3 / 'libs/video/cellGcmSys.c'
FIXTURE = ROOT / 'scripts/fixtures/rsx_fifo_trace.c'
FLIP_FIXTURE = ROOT / 'scripts/fixtures/rsx_fifo_flip_line.c'
SYNC = PS3 / 'runtime/memory/guest_read_sync.c'

READER = 'static void gcm_fifo_dump_around(u32 getoff)\n{'
READER_GATE = '    if (!rsx_env_once("GCM_RECDBG") || d++ >= 3) return;\n'
DECL = 'static int s_tr_on = 0;\n'
NEIGHBOR = '        e = rsx_env_once("TCONST_FIFO");    s_tconst_fifo = e ? atoi(e) : 0;\n'
INIT = '        s_tr_on = rsx_env_once("GCM_RECDBG") ? 1 : 0;\n'
LOCAL = '    const int tr_on = s_tr_on;\n'
GATE = '        if (tr_on) {'
GATE_END = '        }'
WRITE = re.compile(r'^\s*s_tr_(off|w)\[[^\]]*\]\s*=|^\s*s_tr_i\+\+;')

AUDIT_MUTANTS = {  # name: (original, replacement)
    'reader-without-the-switch': (READER_GATE, '    if (d++ >= 3) return;\n'),
    'switch-not-read': (INIT, ''),
    'switch-read-under-another-name': (INIT, '        s_tr_on = rsx_env_once("GCM_FIFO_SNAP") ? 1 : 0;\n'),
    'gate-always-taken': (GATE, '        if (tr_on || 1) {'),
    'gate-never-taken': (GATE, '        if (tr_on && 0) {'),
    'gate-reads-the-static-again': (GATE, '        if (s_tr_on) {'),
    'gate-reads-the-static-inside-the-loop': (GATE + '\n', '        if (s_tr_on) {\n'),
    'local-copy-missing': (LOCAL, ''),
}
MUTANTS = {  # name: (original, replacement, modes of which one must fail)
    'ring-without-the-switch': (GATE + '\n', '        if (1) {\n', ('off',)),
    'ring-never-written': (GATE + '\n', '        if (0) {\n', ('on',)),

    'ring-under-another-switch': (INIT, '        s_tr_on = rsx_env_once("GCM_FIFO_SNAP") ? 1 : 0;\n', ('on',)),
    'ring-holds-the-offset-of-the-next-word': ('            s_tr_off[s_tr_i % GCM_TRACE_N] = s_fifo_getoff;\n',
                                                '            s_tr_off[s_tr_i % GCM_TRACE_N] = s_fifo_getoff + 4u;\n', ('on',)),
    'ring-holds-a-changed-word': ('            s_tr_w[s_tr_i % GCM_TRACE_N] = w;\n',
                                  '            s_tr_w[s_tr_i % GCM_TRACE_N] = w + 1u;\n', ('on',)),
    'ring-index-moves-by-two': ('            s_tr_i++;\n', '            s_tr_i += 2;\n', ('on',)),
}

# The counter line at a direct flip: the flip thread only sets the flag; the
# drain takes it at the start and at the end of a pass and prints the line.
REQUEST_HEAD = 'static s32 gcm_flip_request(u32 bufferId, int in_fifo)\n{'
WALKER_HEAD = 'static void gcm_rsx_process_fifo_unlocked(void)\n{'
REJECT = '    if (!s_display_buffer_set[bufferId])'
STORE = ('        /* issue 333: the drain prints the counter line when it takes the flag */\n'
         '        atomic_store_explicit(&s_fc_direct_flip, 1, memory_order_release);\n')
STORE_BLOCK_END = STORE + '    }\n'
TAKE = '    if (atomic_exchange_explicit(&s_fc_direct_flip, 0, memory_order_acq_rel)) gcm_fc_line();\n'
TAKE_START = '    gcm_fc_direct_line();   /* issue 333: the line of a flip before this pass */\n'
TAKE_END = '    gcm_fc_direct_line();\n'
MARKER_LINE = '                gcm_fc_line();   /* issue 333: one counter line per flip */\n'
MARKER_BUFFER = '                s_current_display_buffer_id = w & 7u;\n'
FLIP_LOOP = '    while (s_fifo_getoff != put && budget-- > 0) {\n'
FLIP_MODES = ('block', 'word')
FLIP_AUDIT_MUTANTS = {  # name: [(original, replacement), ...] on the production text
    'line-on-the-flip-thread': [(STORE, STORE + '        gcm_fc_line();\n')],
    'store-outside-the-direct-block': [(STORE_BLOCK_END, '    }\n' + STORE)],
    'store-removed': [(STORE, '')],
    'taker-call-removed': [(TAKE_END, '')],
    'marker-line-removed': [(MARKER_LINE, '')],
}
FLIP_MUTANTS = [  # name: [(original, replacement), ...]; each must make FLIP_MODES fail
    ('direct-flip-without-line', [(STORE, '')]),
    ('direct-flip-with-two-lines', [(TAKE, '    if (atomic_load_explicit(&s_fc_direct_flip, memory_order_acquire)) gcm_fc_line();\n')]),
    ('in-fifo-flip-with-two-lines', [(STORE_BLOCK_END, '    }\n' + STORE)]),
    ('direct-flip-flag-never-taken', [(TAKE_START, ''), (TAKE_END, '')]),
]


def audit(text):
    for pin in (READER, READER_GATE, DECL, NEIGHBOR + INIT, LOCAL):
        assert text.count(pin) == 1, f'pin count {text.count(pin)}: {pin!r}'
    lines = text.split('\n')
    gate = [i for i, line in enumerate(lines) if line == GATE]
    assert len(gate) == 1, f'gate count {len(gate)}'
    end = gate[0] + 1
    while end < len(lines) and lines[end] != GATE_END:
        end += 1
    assert end < len(lines) and gate[0] < end <= gate[0] + 5, 'gate block'
    writes = [i for i, line in enumerate(lines) if WRITE.match(line)]
    assert len(writes) == 3, f'ring writes {len(writes)}'
    for i in writes:
        assert gate[0] < i < end, f'ring write outside the gate at line {i + 1}'
    # The switch is read before the loop and the gate stands inside it.
    init = [i for i, line in enumerate(lines) if line == INIT.rstrip('\n')]
    loop = [i for i, line in enumerate(lines) if line.strip() == 'while (s_fifo_getoff != put && budget-- > 0) {']
    assert len(init) == 1 and len(loop) == 1 and init[0] < loop[0] < gate[0], 'order'


def function(text, head):
    """The definition from its head to the first line with one closing brace."""
    assert text.count(head) == 1, f'function head count {text.count(head)}'
    at = text.index(head)
    return text[at:text.index('\n}\n', at) + 3]


def audit_flip_line(text):
    # One printer with one format string; its callers are the taker and the marker word.
    assert text.count('"[fifocnt] words=') == 1, 'one format string of the counter line'
    assert text.count(TAKE) == 1, 'the taker takes the flag with one exchange'
    assert text.count('gcm_fc_line();') == 2 and text.count(TAKE) == 1 and text.count(MARKER_LINE) == 1, \
        'the callers of the printer: the taker and the marker word'
    request = function(text, REQUEST_HEAD)
    # The thread of the flip does not print the counter line: it only sets the
    # flag, and only for a direct request that passed the rejection checks.
    assert 'gcm_fc_line(' not in request and '[fifocnt]' not in request, \
        'the thread of the flip does not print the counter line'
    assert request.count(STORE) == 1 and request.count(STORE_BLOCK_END) == 1, 'the store closes the direct block'
    assert request.index(REJECT) < request.index('if (!in_fifo) {') < request.index(STORE_BLOCK_END), \
        'the store stands in the direct block, after the rejection checks'
    walker = function(text, WALKER_HEAD)
    # The drain takes the flag at the start of a pass, before the loop, and at its end.
    assert walker.count(TAKE_START) == 1 and walker.count(TAKE_END) == 1 and walker.count('gcm_fc_direct_line();') == 2, \
        'the drain takes the flag at the start and at the end of a pass'
    assert walker.index(TAKE_START) < walker.index(FLIP_LOOP) < walker.index(TAKE_END), 'the takers around the loop'
    # The marker word prints at its word, before it switches the buffer.
    assert walker.count(MARKER_BUFFER) == 1 and walker.index(MARKER_LINE) < walker.index(MARKER_BUFFER), \
        'the marker word prints its line at the word'


def without(text, pairs):
    for old, new in pairs:
        assert text.count(old) == 1, f'anchor count {text.count(old)}: {old!r}'
        text = text.replace(old, new)
    return text


def build(out, label, source_text, fixture=FIXTURE):
    d = out / label
    d.mkdir()
    src = d / 'cellGcmSys.c'
    src.write_text(source_text, encoding='utf-8')
    exe = d / 'fixture.exe'
    includes = [PS3 / 'include', PS3 / 'libs/video']
    from project import build_environment
    env = build_environment()
    cmd = [env['MV_CLANG'], '/nologo', '/std:c17', '/O2', '/Gy',
           '/D_CRT_SECURE_NO_WARNINGS', *('/I' + str(p) for p in includes),
           '/DGCM_SOURCE="' + src.as_posix() + '"', str(fixture), str(SYNC),
           '/Fe' + str(exe), '/Fo' + str(d) + os.sep, '/link', '/OPT:REF']
    b = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=300)
    (d / 'build.log').write_text(b.stdout + b.stderr, encoding='utf-8')
    (d / 'command.json').write_text(str(cmd), encoding='utf-8')
    if b.returncode:
        return None, (b.stdout + b.stderr)[-1500:]
    return exe, ''


def run(exe, mode):
    env = {k: v for k, v in os.environ.items() if k != 'GCM_RECDBG'}
    if mode == 'on':
        env['GCM_RECDBG'] = '1'
    r = subprocess.run([str(exe), mode], capture_output=True, text=True, timeout=120, env=env, cwd=exe.parent)
    (exe.parent / (mode + '.run.log')).write_text(r.stdout + r.stderr, encoding='utf-8')
    lines = [line for line in (r.stdout + r.stderr).strip().splitlines() if line.strip()]
    return r.returncode, lines[-1] if lines else ''


def run_flip(exe, mode):
    """A flip-line run without the debug switches of the renderer; word: the per-word path."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(('GCM_', 'RSX_', 'FLIP_'))}
    if mode == 'word':
        env['RSX_FIFO_BLOCK'] = '0'
    r = subprocess.run([str(exe), mode], capture_output=True, text=True, timeout=120, env=env, cwd=exe.parent)
    (exe.parent / (mode + '.run.log')).write_text(r.stdout + r.stderr, encoding='utf-8')
    lines = [line for line in r.stdout.splitlines() if line.startswith(('PASS', 'FAIL'))]
    return r.returncode, lines


def flip_line(out, text):
    audit_flip_line(text)
    for name, pairs in FLIP_AUDIT_MUTANTS.items():
        try:
            audit_flip_line(without(text, pairs))
        except AssertionError:
            continue
        raise AssertionError(f'audit mutant passed: {name}')
    print(f'audit flip line: {len(FLIP_AUDIT_MUTANTS)} mutants rejected')
    exe, err = build(out, 'flip-line', text, FLIP_FIXTURE)
    assert exe, f'flip line: {err}'
    for mode in FLIP_MODES:
        code, lines = run_flip(exe, mode)
        assert code == 0 and lines and lines[-1].startswith('PASS'), \
            f'flip line {mode}: exit {code}: ' + ' | '.join(lines[-6:])
    print('run flip line: pass in the block path and in the per-word path')
    for name, pairs in FLIP_MUTANTS:
        exe, err = build(out, name, without(text, pairs), FLIP_FIXTURE)
        assert exe, f'{name}: {err}'
        results = {mode: run_flip(exe, mode) for mode in FLIP_MODES}
        first = {mode: [line for line in lines if line.startswith('FAIL')][:4]
                 for mode, (code, lines) in results.items() if code != 0}
        print(f'mutant {name}: ' + ('; '.join(f'{mode}: ' + ' | '.join(lines) for mode, lines in first.items()) or 'NOT REJECTED'))
        assert len(first) == len(FLIP_MODES) and all(first.values()), f'mutant passed: {name} {results}'


def main():
    if os.name != 'nt':
        print('SKIP fifo trace ring and flip line: clang-cl only')
        return 0
    text = GCM.read_text(encoding='utf-8')
    audit(text)
    for name, (old, new) in AUDIT_MUTANTS.items():
        assert text.count(old) == 1, f'audit mutant anchor {name}: {text.count(old)}'
        try:
            audit(text.replace(old, new))
        except AssertionError:
            continue
        raise AssertionError(f'audit mutant passed: {name}')
    print(f'audit: {len(AUDIT_MUTANTS)} mutants rejected')
    with tempfile.TemporaryDirectory(prefix='rsx_fifo_trace') as tmp:
        out = Path(tmp)
        exe, err = build(out, 'production', text)
        assert exe, err
        for mode in ('off', 'on'):
            code, line = run(exe, mode)
            assert code == 0 and line.startswith('PASS'), f'{mode}: exit {code}: {line}'
        print('run: off and on pass')
        for name, (old, new, modes) in MUTANTS.items():
            assert text.count(old) == 1, f'mutant anchor {name}: {text.count(old)}'
            exe, err = build(out, name, text.replace(old, new))
            assert exe, f'{name}: {err}'
            results = {mode: run(exe, mode) for mode in modes}
            assert any(code != 0 for code, _ in results.values()), f'mutant passed: {name} {results}'
    print(f'PASS fifo trace ring: {len(MUTANTS)} mutants')
    with tempfile.TemporaryDirectory(prefix='rsx_fifo_flip_line') as tmp:
        flip_line(Path(tmp), text)
    print(f'PASS fifo flip line: {len(FLIP_MUTANTS)} mutants')
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except AssertionError as e:
        print(f'FAIL fifo trace ring: {e}')
        sys.exit(1)
