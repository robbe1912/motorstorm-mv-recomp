"""Transform constant packet against the per-word decoder path (issue 333).

Parts:
  audit   text pins on the decoder source, its header and the FIFO caller;
          mutants on those texts must make the audit raise.
  run     the packet function (the production section of rsx_commands.c,
          compiled from the extracted text) against rsx_process_method per
          word on random packets: the two rsx_state structs must be equal
          byte for byte; a refused packet must not change the state.
  debug   with RSX_METHOD_STATS=1 every packet is refused.
  mutants compiled mutants of the section: each must make the run or the
          debug part fail.
"""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = next(p for p in Path(__file__).resolve().parents if (p / 'vendor/ps3recomp/libs/video').is_dir())
VIDEO = ROOT / 'vendor/ps3recomp/libs/video'
INCLUDE = ROOT / 'vendor/ps3recomp/include'
FIXTURE = ROOT / 'scripts/fixtures/rsx_const_packets.c'
GCM = VIDEO / 'cellGcmSys.c'
HEADER = VIDEO / 'rsx_commands.h'
NAME = 'rsx_transform_constant_packet'
TEST_NAME = 'rsx_packet_under_test'
BEGIN = '/* Transform constant packet (issue 333)'
END = '/* The kind table of the methods for the counter line of the FIFO (issue 333).'
# RSX_FIFO_RUN stays off here; check_rsx_fifo_run.py covers its test of the stored words.
PREFIX = ('#include "rsx_commands.h"\n#include <stdlib.h>\n#include <string.h>\n\nstatic int s_run_mode;\n'
          'static int rsx_words_stored(const void* from, const u32* words, u32 count)\n'
          '{ (void)from; (void)words; (void)count; return 0; }\n')
CALL = 'if (rsx_transform_constant_packet(&s_state, method, words, count)) {'
GATE = ('if (!compare && method >= NV4097_SET_TRANSFORM_CONSTANT && '
        'count <= NV4097_SET_TRANSFORM_CONSTANT_DWORDS) {')
REFILL = ('words[i] = vm_read32(base_ea + i * 4u);\n'
          '                                else\n'
          '                                    gcm_fifo_read(base_ea, words, count);\n'
          '                                if (rsx_transform_constant_packet(')
DECLARATION = 'int rsx_transform_constant_packet(rsx_state* state, u32 method, const u32* words, u32 count);'

# name, (old, new) pairs on the section text: each must make the run fail.
MUTANTS = [
    ('lost-last-word', [('for (u32 i = 0; i < count; i++) {', 'for (u32 i = 0; i + 1u < count; i++) {')]),
    ('wrong-load-base', [('const u32 slot = state->transform_constant_load + (reg >> 2);',
                          'const u32 slot = reg >> 2;')]),
    ('wrong-lane', [('&state->vertex_constants[slot][reg & 3u];', '&state->vertex_constants[slot][reg & 1u];')]),
    ('write-counter-not-updated', [('state->vertex_constants_seq = seq0 + count;',
                                    'state->vertex_constants_seq = seq0;')]),
    ('slot-sequence-of-the-packet-end', [('seq0 + i_last + 1u;', 'seq0 + count;')]),
    ('dirty-flag-not-set', [('state->vertex_constants_dirty = 1;', 'state->vertex_constants_dirty = 0;')]),
    ('dirty-range-of-one-slot', [('if (slot_last > state->vertex_constants_hi) state->vertex_constants_hi = slot_last;',
                                  'if (slot_last > state->vertex_constants_hi) state->vertex_constants_hi = slot_first;')]),
    ('low-slot-not-kept', [('} else if (slot_first < state->vertex_constants_lo) {', '} else if (0) {')]),
    ('packet-past-the-range-applied', [('method - base >= span || method - base + (count - 1u) * 4u >= span)',
                                        'method - base >= span)')]),
    ('last-slot-above-the-limit', [('if (slot_last < state->transform_constant_load || slot_last >= RSX_MAX_VERTEX_CONSTANTS)\n        return 0;', '')]),
    ('debug-switch-ignored', [('s_packet_off = (getenv("RSX_TRACE") || getenv("RSX_METHOD_STATS") ||\n'
                               '                        getenv("TCONST_DBG") || getenv("SEQ_DBG")) ? 1 : 0;',
                               's_packet_off = 0;')]),
]

# name, part, (old, new) on a tracked text: each must make the audit raise.
AUDIT_MUTANTS = [
    ('caller-without-the-packet', 'gcm', GATE, 'if (0) {'),
    ('caller-skips-the-compare-producer', 'gcm', 'const int compare = s_gnp.active;', 'const int compare = 0;'),
    ('caller-without-the-refill', 'gcm', REFILL, 'words[i] = 0u;'),
    ('caller-buffer-too-small', 'gcm', 'u32 words[NV4097_SET_TRANSFORM_CONSTANT_DWORDS];', 'u32 words[16];'),
    ('caller-drops-the-fifo-offset', 'gcm',
     'if (rsx_transform_constant_packet(&s_state, method, words, count)) {\n                                    s_fifo_getoff += 4u + count * 4u;\n                                    continue;',
     'if (rsx_transform_constant_packet(&s_state, method, words, count)) {\n                                    continue;'),
    ('declaration-missing', 'header', DECLARATION, ''),
    ('decoder-compares-the-old-bytes', 'commands', 'state->vertex_constants[slot][lane] = f;',
     'if (memcmp(&state->vertex_constants[slot][lane], &data, 4) != 0) return -1;\n            state->vertex_constants[slot][lane] = f;'),
]


def without(text, old, new):
    """A changed text; the old text must be there exactly once."""
    assert text.count(old) == 1, 'anchor count %d: %r' % (text.count(old), old[:60])
    changed = text.replace(old, new)
    assert changed != text
    return changed


def section_of(source):
    begin = source.find(BEGIN)
    assert begin >= 0, 'section start missing'
    end = source.find(END, begin)
    assert end > begin, 'section end missing'
    section = source[begin:end]
    assert section.count(NAME) == 1, 'the section must define the function once'
    assert section.rstrip().endswith('return 1;\n}'), 'the section must end after the function'
    return section


def audit(source, header, gcm):
    section = section_of(source)
    assert source.count(section) == 1
    # The per-word path stores without a compare of the old bytes: the compare
    # cost about 2.5 ns per constant word (104,800 per fresh frame).
    assert 'memcmp(&state->vertex_constants[slot][lane]' not in source
    assert 'vertex_constants_changed_seq' not in source + header
    # The function reads the debug switches of the constant branch of rsx_process_method.
    assert 'static int s_packet_off' in section
    for name in ('RSX_TRACE', 'RSX_METHOD_STATS', 'TCONST_DBG', 'SEQ_DBG'):
        assert 'getenv("%s")' % name in section, name
    # The caller: the increasing inline array packet only, without the compare producer.
    assert gcm.count(CALL) == 1, 'one call site'
    assert gcm.count(GATE) == 1
    assert gcm.count('const int compare = s_gnp.active;') == 1 and gcm.count('const int compare = 0;') == 1
    assert gcm.count('u32 words[NV4097_SET_TRANSFORM_CONSTANT_DWORDS];') == 1
    assert gcm.count(REFILL) == 1
    # An applied packet consumes its header and its words.
    assert gcm.count('if (rsx_transform_constant_packet(&s_state, method, words, count)) {\n'
                     '                                    s_fifo_getoff += 4u + count * 4u;\n'
                     '                                    continue;') == 1, \
        'the applied packet advances the FIFO offset by its header and its words'
    at = gcm.index(CALL)
    assert gcm.index('const int compare = s_gnp.active;') < gcm.index(REFILL) < at < gcm.index('u32 m = method;\n', at), \
        'the compare switch, the refill, the call, then the per-word loop'
    assert header.count(DECLARATION) == 1


def compile(env, out, sources, name):
    exe = out / (name + '.exe')
    command = ([env['MV_CLANG'], '/nologo', '/D_CRT_SECURE_NO_WARNINGS', '/W3',
                '/I' + str(VIDEO), '/I' + str(INCLUDE)]
               + [str(p) for p in sources] + ['/Fe' + str(exe)])
    result = subprocess.run(command, cwd=out, env=env, timeout=180,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if result.returncode:
        # The MSVC linker prints its errors on stdout.
        sys.stderr.write((result.stdout + result.stderr).decode('utf-8', 'replace')[-5000:])
        raise AssertionError('compile failed: %s' % name)
    return exe


def run(env, exe, debug=False):
    run_env = {k: v for k, v in env.items()
               if k not in ('RSX_TRACE', 'RSX_METHOD_STATS', 'TCONST_DBG', 'SEQ_DBG')}
    if debug:
        run_env['RSX_METHOD_STATS'] = '1'
    result = subprocess.run([str(exe)] + (['debug'] if debug else []), cwd=exe.parent, env=run_env,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=300)
    return result.returncode, result.stdout.decode('utf-8', 'replace')


def build_packet(out, section):
    path = out / 'rsx_packet_section.c'
    path.write_text(PREFIX + section.replace(NAME, TEST_NAME), encoding='utf-8', newline='\n')
    return path


def last_line(text):
    return text.strip().splitlines()[-1] if text.strip() else 'no output'


def main():
    if os.name != 'nt':
        raise SystemExit('the check needs clang-cl')
    sys.path.insert(0, str(ROOT / 'scripts'))
    from project import build_environment
    env = build_environment()

    source = (VIDEO / 'rsx_commands.c').read_text(encoding='utf-8')
    header = HEADER.read_text(encoding='utf-8')
    gcm = GCM.read_text(encoding='utf-8')
    audit(source, header, gcm)
    for name, part, old, new in AUDIT_MUTANTS:
        parts = {'commands': source, 'header': header, 'gcm': gcm}
        parts[part] = without(parts[part], old, new)
        try:
            audit(parts['commands'], parts['header'], parts['gcm'])
        except AssertionError:
            continue
        raise AssertionError('audit mutant accepted: %s' % name)
    print('audit ok: %d audit mutants' % len(AUDIT_MUTANTS))

    section = section_of(source)
    with tempfile.TemporaryDirectory(prefix='rsx-const-packets-') as directory:
        out = Path(directory)
        def build(section_text):
            return compile(env, out, [FIXTURE, build_packet(out, section_text), VIDEO / 'rsx_commands.c'], 'packets')
        exe = build(section)
        code, text = run(env, exe)
        print(last_line(text))
        if code:
            print(text[:4000])
            raise AssertionError('the packet path differs from the per-word path')
        code, text = run(env, exe, debug=True)
        print(last_line(text))
        if code:
            raise AssertionError('the debug switch does not stop the packet path')
        for name, pairs in MUTANTS:
            changed = section
            for old, new in pairs:
                changed = without(changed, old, new)
            code, text = run(env, build(changed))
            debug_code, debug_text = (0, '')
            if code == 0:
                debug_code, debug_text = run(env, build(changed), debug=True)
            if code == 0 and debug_code == 0:
                raise AssertionError('mutant survived: %s' % name)
            failed = text if code else debug_text
            first = [line for line in failed.splitlines() if line.startswith('FAIL')]
            print('mutant %s: %s' % (name, (first[0] if first else 'exit %d' % code)[:150]))
    print('PASS rsx const packets: %d mutants' % len(MUTANTS))
    return 0


if __name__ == '__main__':
    sys.exit(main())
