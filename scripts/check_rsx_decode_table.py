"""Decode table of rsx_process_method against the ladder alone (issue 333).

Parts:
  audit   text pins on the decoder source and on its callers; every block of
          the ladder ends with a return, in the hot function and in the cold
          function; mutants on those texts must make the audit raise.
  run     rsx_decode_table.c with the decoder source in one unit: each method
          slot with each data value, then a walk of 40,000 words. The state
          bytes, the return code and the backend log of the table path equal
          the ladder alone (RSX_DECODE_TABLE=0). After the training pass, a
          rejected method has the slot K_NONE and a known method has not.
  block   rsx_process_block (issue 333) against the per-word path: the state
          and the log are equal, and the skipped words are the words with the
          slot K_NONE at that word. The word loader of the header reads each
          word of a buffer of two pages, across the line of 4096.
  mutants compiled mutants of the decoder source and of the header: each
          must make the run fail.
"""
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
VIDEO = ROOT / 'vendor/ps3recomp/libs/video'
INCLUDE = ROOT / 'vendor/ps3recomp/include'
RUNTIME = ROOT / 'vendor/ps3recomp/runtime'
FIXTURE = ROOT / 'scripts/fixtures/rsx_decode_table.c'
GCM = VIDEO / 'cellGcmSys.c'
BACKEND = VIDEO / 'rsx_d3d12_backend.c'
DRAW_LIST = ROOT / 'src/motorstorm/native_draw_list.h'
HEADER = VIDEO / 'rsx_fifo_block.h'

SLOTS = '#define RSX_METHOD_SLOTS 8192'
OFF = '    memset(s_kind, 0, sizeof s_kind);\n    if (!s_decode_table) return;'
LADDER = 'int rsx_process_method(rsx_state* state, u32 method, u32 data)\n{'
# The half of the ladder after the hot methods is its own function, so the hot
# methods do not pay the register saves of that code. The hot function ends
# with the call.
COLD = 'static RSX_COLD_NOINLINE int rsx_process_method_cold(rsx_state* state, u32 method, u32 data)\n{'
COLD_CALL = '    return rsx_process_method_cold(state, method, data);\n}'
TRAIN = '    if (s_decode_table) s_kind[method >> 2] = K_NONE;'
HELPER_CALL = 'return rsx_train_none(method, process_surface_method(state, method, data));'
HELPER_TRAIN = 'if (s_decode_table && result < 0) s_kind[method >> 2] = K_NONE;'
NONE = 'if (kind == K_NONE) return -1;'
INIT_CALL = '    rsx_dispatch_init();\n    memset(state, 0, sizeof(rsx_state));'
# Every caller derives the method from the bits 2 to 13 of a FIFO word, or
# holds an NV4097 method address: below 0x2000, so the index is inside the table.
CALLER_FIFO = 'u32 method = w & 0x1FFCu;'
CALLER_BUFFER = 'u32 method = (header >> 2) & 0x7FF;'
CALLER_REPLAY = 'rsx_process_method((rsx_state*)userdata, method, data);'
REPLAY_RECORD = 'uint32_t method;      /* NV4097 method address (subch 0) */'
# FIFO block decode (issue 333). rsx_process_block passes the words of one
# packet to rsx_process_method and skips the words with the slot K_NONE. The
# caller of the FIFO reads the words of a packet of one IO page with one read.
# RSX_FIFO_BLOCK=0 keeps the per-word path, which counts its words too.
BLOCK_SKIP = 'if (kind[method >> 2] != K_NONE) {'
BLOCK_TRACE = ('if (s_trace || s_method_stats) rsx_process_method(state, method, rsx_fifo_block_word(words));')
BLOCK_COUNT = '    *none = skipped;'
BLOCK_STEP = 'for (u32 i = 0; i < count; i++, method += step, words += 4u) {'
BLOCK_INC = ('if (!compare && s_fifo_block) {\n'
             '                                gcm_fifo_block(&s_state, base_ea, count, method, 4u);')
BLOCK_SAME = 'gcm_fifo_block(&s_state, base_ea, count, method, 0u);'
BLOCK_OFF = 's_fifo_block = !(e && !strcmp(e, "0"));'
BLOCK_READ = ('static void gcm_fifo_block(rsx_state* state, u32 ea, u32 count, u32 method, u32 step)\n'
              '{\n    u32 none = 0;\n'
              '    s_fc_calls += rsx_process_block(state, method, step, vm_read_pointer(ea, count * 4u), count, &none);')
COUNTER_LINE = '[fifocnt] words=%llu passed=%llu unknown=%llu calls=%llu'
PER_WORD_COUNT = ('gcm_fc_word(m);\n'
                  '                                rsx_process_method(&s_state, m, vm_read32(base_ea + i * 4u));')
FALLBACK_COUNT = 'gcm_fc_word(m);\n                    rsx_process_method(&s_state, m, dval);'
READER_INCLUDE = '#include "rsx_fifo_block.h"'
BLOCK_INCLUDE = '#include "rsx_fifo_block.h"     /* rsx_process_block -- the FIFO block decode (issue 333) */'
LOADER = 'memcpy(&raw, p, 4);\n    return ps3_bswap32(raw);'

# name, (old, new) on the decoder text: each must make the run fail.
MUTANTS = [
    ('vp-load-slot-sends-to-the-word-handler',
     [('s_kind[NV4097_SET_TRANSFORM_PROGRAM_LOAD >> 2] = K_VP_LOAD;', 's_kind[NV4097_SET_TRANSFORM_PROGRAM_LOAD >> 2] = K_VP_WORD;')]),
    ('none-returns-zero', [(NONE, 'if (kind == K_NONE) return 0;')]),
    ('draw-index-sends-to-draw-arrays',
     [('s_kind[NV4097_DRAW_INDEX_ARRAY >> 2] = K_DRAW_INDEX;', 's_kind[NV4097_DRAW_INDEX_ARRAY >> 2] = K_DRAW_ARRAYS;')]),
    ('train-the-next-slot', [(TRAIN, '    if (s_decode_table) s_kind[(method + 4u) >> 2] = K_NONE;')]),
    ('texture-sends-to-control3', [('rsx_kind_fill(0x1A00, RSX_MAX_TEXTURES * 8, K_TEX);', 'rsx_kind_fill(0x1A00, RSX_MAX_TEXTURES * 8, K_TEX_CONTROL3);')]),
    ('off-keeps-the-old-table', [(OFF, '    if (!s_decode_table) return;\n    memset(s_kind, 0, sizeof s_kind);')]),
    ('off-fills-the-table', [(OFF, '    memset(s_kind, 0, sizeof s_kind);\n    if (!s_decode_table) s_decode_table = 1;')]),
    ('begin-end-sends-to-draw', [('s_kind[NV4097_SET_BEGIN_END >> 2] = K_BEGIN_END;', 's_kind[NV4097_SET_BEGIN_END >> 2] = K_DRAW_ARRAYS;')]),
    ('surface-reject-not-trained', [(HELPER_TRAIN, '')]),
    ('helper-trains-a-taken-method', [(HELPER_TRAIN, 'if (s_decode_table) s_kind[method >> 2] = K_NONE;')]),
    ('table-mode-skips-the-cold-ladder',
     [(COLD_CALL, '    return s_decode_table ? -1 : rsx_process_method_cold(state, method, data);\n}')]),
    ('block-passes-none-words', [(BLOCK_SKIP, 'if (kind[method >> 2] != 0xFFu) {')]),
    ('block-skips-ladder-words', [(BLOCK_SKIP, 'if (kind[method >> 2] != K_LADDER) {')]),
    ('block-none-count-lost', [('            skipped++;\n', '')]),
    ('block-counts-only-traced-words',
     [(BLOCK_COUNT, '    *none = skipped;\n    if (!s_trace && !s_method_stats) skipped = 0;')]),
]

# name, (old, new) on the header: each must make the run fail.
HEADER_MUTANTS = [
    ('loader-keeps-the-guest-byte-order', [(LOADER, 'return raw;')]),
]

# name, part, (old, new) on a tracked text: each must make the audit raise.
AUDIT_MUTANTS = [
    ('fifo-method-not-masked', 'gcm', CALLER_FIFO, 'u32 method = w & 0xFFFFu;'),
    ('buffer-method-not-masked', 'commands', CALLER_BUFFER, 'u32 method = (header >> 2);'),
    ('training-without-the-switch', 'commands', TRAIN, ''),
    ('table-not-cleared-when-off', 'commands', OFF, '    if (!s_decode_table) return;'),
    ('off-without-the-early-return', 'commands', OFF,
     '    memset(s_kind, 0, sizeof s_kind);\n    if (!s_decode_table) s_decode_table = 1;'),
    ('init-call-missing', 'commands', INIT_CALL, '    memset(state, 0, sizeof(rsx_state));'),
    ('table-of-2048', 'commands', SLOTS, '#define RSX_METHOD_SLOTS 2048'),
    ('replay-record-comment-changed', 'draw_list', REPLAY_RECORD, 'uint32_t method;'),
    ('surface-call-without-the-training', 'commands', HELPER_CALL,
     'return process_surface_method(state, method, data);'),
    ('helper-training-text-changed', 'commands', HELPER_TRAIN, ''),
    ('cold-ladder-can-inline', 'commands', COLD,
     'static int rsx_process_method_cold(rsx_state* state, u32 method, u32 data)\n{'),
    ('hot-function-without-the-cold-ladder', 'commands', COLD_CALL, '    return -1;\n}'),
    ('fifo-block-step-lost', 'gcm', BLOCK_INC,
     'if (!compare && s_fifo_block) {\n                                gcm_fifo_block(&s_state, base_ea, count, method, 0u);'),
    ('fifo-block-same-method-steps', 'gcm', BLOCK_SAME, 'gcm_fifo_block(&s_state, base_ea, count, method, 4u);'),
    ('fifo-block-switch-lost', 'gcm', BLOCK_OFF, 's_fifo_block = 1;'),
    ('fifo-block-read-lost', 'gcm', BLOCK_READ,
     BLOCK_READ.replace('vm_read_pointer(ea, count * 4u)', 'vm_read_pointer(ea, 4u)')),
    ('fifo-counter-line-lost', 'gcm', COUNTER_LINE, '[fifocnt] words=%llu passed=%llu'),
    ('per-word-count-lost', 'gcm', PER_WORD_COUNT,
     'rsx_process_method(&s_state, m, vm_read32(base_ea + i * 4u));'),
    ('fallback-count-lost', 'gcm', FALLBACK_COUNT,
     '                    rsx_process_method(&s_state, m, dval);'),
    ('block-skips-ladder-words', 'commands', BLOCK_SKIP, 'if (kind[method >> 2] != K_LADDER) {'),
    ('block-trace-words-skipped', 'commands', BLOCK_TRACE, ''),
    ('loader-keeps-the-guest-byte-order', 'header', LOADER, 'return raw;'),
    ('block-word-pointer-stays', 'commands', BLOCK_STEP, 'for (u32 i = 0; i < count; i++, method += step) {'),
]


def without(text, old, new):
    assert old in text, 'missing text: %s' % old[:60]
    return text.replace(old, new)


def strip_comments(text):
    text = re.sub(r'/\*.*?\*/', ' ', text, flags=re.S)
    return re.sub(r'//[^\n]*', ' ', text)


def matching(text, open_at, open, close):
    """Index of the bracket that closes text[open_at]."""
    depth = 0
    for i in range(open_at, len(text)):
        if text[i] == open:
            depth += 1
        elif text[i] == close:
            depth -= 1
            if not depth:
                return i
    raise AssertionError('unbalanced %s at %d' % (open, open_at))


def ends_with_return(text):
    return re.search(r'\breturn\b[^;]*;\s*$', text.strip()) is not None


def ladder_returns(body):
    """Every `if` block on the method ends with a return in each of its
    branches. So a word reaches the end of the function only when no block
    matched, whatever the data is."""
    text = strip_comments(body)
    checked, i = 0, 0
    while i < len(text):
        if text.startswith('if', i) and not (i and text[i-1].isalnum()):
            open_at = text.index('(', i)
            close_at = matching(text, open_at, '(', ')')
            if not re.search(r'\bmethod\b', text[open_at:close_at]):
                i = close_at + 1
                continue
            branches = 0
            while True:
                j = close_at + 1
                while text[j].isspace():
                    j += 1
                if text[j] == '{':
                    end = matching(text, j, '{', '}')
                    branch = text[j + 1:end]
                else:
                    end = text.index(';', j)
                    branch = text[j:end + 1]
                assert ends_with_return(branch), 'branch without return at the end: %s' % ' '.join(branch.split())[:90]
                branches += 1
                k = end + 1
                while k < len(text) and text[k].isspace():
                    k += 1
                if not text.startswith('else', k):
                    break
                k += 4
                while text[k].isspace():
                    k += 1
                if text.startswith('if', k):
                    open_at = text.index('(', k)
                    close_at = matching(text, open_at, '(', ')')
                    continue
                j = k
            checked += 1
            i = end + 1
            continue
        i += 1
    return checked


def audit(source, gcm, backend, draw_list, header):
    for name, pins in (('commands', (SLOTS, OFF, TRAIN, HELPER_CALL, HELPER_TRAIN, NONE, INIT_CALL, CALLER_BUFFER,
                                    COLD, COLD_CALL, BLOCK_INCLUDE, BLOCK_SKIP, BLOCK_TRACE, BLOCK_STEP, BLOCK_COUNT)),
                       ('gcm', (CALLER_FIFO, READER_INCLUDE, BLOCK_INC, BLOCK_SAME, BLOCK_OFF, BLOCK_READ,
                                COUNTER_LINE, PER_WORD_COUNT, FALLBACK_COUNT)),
                       ('backend', (CALLER_REPLAY,)), ('draw_list', (REPLAY_RECORD,)),
                       ('header', (LOADER,))):
        text = {'commands': source, 'gcm': gcm, 'backend': backend, 'draw_list': draw_list, 'header': header}[name]
        for pin in pins:
            assert pin in text, '%s lacks: %s' % (name, pin[:70])
    # The callers of rsx_process_method: three in the FIFO loop, the command
    # buffer, rsx_process_block, and the replay of the native pass. No other
    # unit calls it, so every method value comes from a caller that the pins
    # above hold.
    callers = {}
    for base, pattern in ((ROOT / 'vendor/ps3recomp', '*.c'), (ROOT / 'src/motorstorm', '*.cpp')):
        for path in base.rglob(pattern):
            count = strip_comments(path.read_text(encoding='utf-8', errors='replace')).count('rsx_process_method(')
            if count:
                callers[path.relative_to(ROOT).as_posix()] = count
    assert callers == {'vendor/ps3recomp/libs/video/cellGcmSys.c': 3,
                       'vendor/ps3recomp/libs/video/rsx_commands.c': 4,
                       'vendor/ps3recomp/libs/video/rsx_d3d12_backend.c': 1}, callers
    assert source.count(COLD_CALL) == 1, 'the hot function must end with one call of the cold function'
    blocks = 0
    for head in (LADDER, COLD):
        start = source.index(head) + len(head)
        body = source[start:matching(source, start - 1, '{', '}') + 1]
        blocks += ladder_returns(body)
    assert blocks >= 55, 'ladder blocks: %d' % blocks
    return blocks


def compile(env, out, sources, name):
    exe = out / (name + '.exe')
    # The directory of the build comes first: a mutant of the reader header
    # stands there and hides the header of the tree.
    command = ([env['MV_CLANG'], '/nologo', '/D_CRT_SECURE_NO_WARNINGS', '/W3', '/std:c17',
                '/I' + str(out), '/I' + str(VIDEO), '/I' + str(INCLUDE), '/I' + str(RUNTIME),
                '/I' + str(RUNTIME / 'memory')]
               + [str(p) for p in sources] + ['/Fe' + str(exe)])
    result = subprocess.run(command, cwd=out, env=env, timeout=300,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if result.returncode:
        # The MSVC linker prints its errors on stdout.
        sys.stderr.write((result.stdout + result.stderr).decode('utf-8', 'replace')[-5000:])
        raise AssertionError('compile failed: %s' % name)
    return exe


def run(env, exe):
    run_env = {k: v for k, v in env.items()
               if k not in ('RSX_TRACE', 'RSX_METHOD_STATS', 'RSX_DECODE_TABLE', 'TCONST_DBG', 'SEQ_DBG', 'LOAD_DBG')}
    result = subprocess.run([str(exe)], cwd=exe.parent, env=run_env,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=600)
    return result.returncode, result.stdout.decode('utf-8', 'replace'), result.stderr.decode('utf-8', 'replace')


def last_line(text):
    return text.strip().splitlines()[-1] if text.strip() else 'no output'


def main():
    if os.name != 'nt':
        raise SystemExit('the check needs clang-cl')
    sys.path.insert(0, str(ROOT / 'scripts'))
    from project import build_environment
    env = build_environment()

    source = (VIDEO / 'rsx_commands.c').read_text(encoding='utf-8')
    gcm = GCM.read_text(encoding='utf-8')
    backend = BACKEND.read_text(encoding='utf-8')
    draw_list = DRAW_LIST.read_text(encoding='utf-8')
    header = HEADER.read_text(encoding='utf-8')
    blocks = audit(source, gcm, backend, draw_list, header)
    for name, part, old, new in AUDIT_MUTANTS:
        parts = {'commands': source, 'gcm': gcm, 'backend': backend, 'draw_list': draw_list, 'header': header}
        parts[part] = without(parts[part], old, new)
        try:
            audit(parts['commands'], parts['gcm'], parts['backend'], parts['draw_list'], parts['header'])
        except AssertionError:
            continue
        raise AssertionError('audit mutant accepted: %s' % name)
    print('audit ok: %d ladder blocks, %d audit mutants' % (blocks, len(AUDIT_MUTANTS)))

    with tempfile.TemporaryDirectory(prefix='rsx-decode-table-') as directory:
        out = Path(directory)
        def build(text):
            (out / 'rsx_commands.c').write_text(text, encoding='utf-8', newline='\n')
            # One unit: the fixture reads the table of the decoder.
            unit = out / 'unit.c'
            unit.write_text('#include "rsx_commands.c"\n#include "%s"\n' % FIXTURE.as_posix(),
                            encoding='utf-8', newline='\n')
            return compile(env, out, [unit], 'decode_table')
        exe = build(source)
        code, out_text, err_text = run(env, exe)
        print(last_line(out_text))
        if code:
            # The decoder prints its debug lines on stderr: the FAIL lines come first.
            sys.stderr.write('\n'.join(line for line in err_text.splitlines() if line.startswith('FAIL')) + '\n')
            print(err_text[:1500])
            raise AssertionError('the table path differs from the ladder alone')
        def rejects(name, changed, changed_header):
            """A compiled mutant must make the run fail."""
            path = out / 'rsx_fifo_block.h'
            if changed_header is None:
                path.unlink(missing_ok=True)
            else:
                path.write_text(changed_header, encoding='utf-8', newline='\n')
            code, out_text, err_text = run(env, build(changed))
            if code == 0:
                raise AssertionError('mutant survived: %s' % name)
            first = [line for line in err_text.splitlines() if line.startswith('FAIL')]
            detail = first[0] if first else 'exit %d' % code
            print('mutant %s: %s' % (name, detail[:150]))

        for name, pairs in MUTANTS:
            changed = source
            for old, new in pairs:
                changed = without(changed, old, new)
            rejects(name, changed, None)
        for name, pairs in HEADER_MUTANTS:
            changed = header
            for old, new in pairs:
                changed = without(changed, old, new)
            rejects(name, source, changed)
    print('PASS rsx decode table: %d mutants' % (len(MUTANTS) + len(HEADER_MUTANTS)))
    return 0


if __name__ == '__main__':
    sys.exit(main())
