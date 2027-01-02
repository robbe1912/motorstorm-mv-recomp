"""Vertex program packets against the per-word decoder path.

Builds the production rsx_commands.c with scripts/fixtures/rsx_program_packets.c
and compares rsx_transform_program_packet with rsx_process_method per word on
random packets: the bytes, the write cursor, the highest byte, the epoch step
and the dirty flag. With RSX_METHOD_STATS=1 every packet must be refused.
Compiled mutants of the function must fail. An audit pins the FIFO caller.

Then the production cellGcmSys.c drains one stream with program, constant and
other packets (scripts/fixtures/rsx_program_packets_fifo.c) with RSX_FIFO_BLOCK=1
and 0: the same state, the same words, passed and unknown of the counter line,
and no packet path for the program words with RSX_FIFO_BLOCK=0. Compiled
mutants of the caller must fail.
"""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
VIDEO = ROOT / 'vendor/ps3recomp/libs/video'
INCLUDE = ROOT / 'vendor/ps3recomp/include'
FIXTURE = ROOT / 'scripts/fixtures/rsx_program_packets.c'
BEGIN, END = '/* Vertex program packet:', '/* Transform constant packet (issue 333)'
FIFO_FIXTURE = ROOT / 'scripts/fixtures/rsx_program_packets_fifo.c'
SYNC = ROOT / 'vendor/ps3recomp/runtime/memory/guest_read_sync.c'
CALL = ('if (rsx_transform_program_packet(&s_state, method, words, count)) {\n'
        '                                    gcm_fc_packet(count);\n'
        '                                    s_fifo_getoff += 4u + count * 4u;\n'
        '                                    continue;')

MUTANTS = [
    ('last word lost', 'for (u32 i = 0; i < count; i++) {', 'for (u32 i = 0; i + 1u < count; i++) {'),
    ('big-endian bytes', '{ (u8)v, (u8)(v >> 8), (u8)(v >> 16), (u8)(v >> 24) }',
     '{ (u8)(v >> 24), (u8)(v >> 16), (u8)(v >> 8), (u8)v }'),
    ('write cursor kept', 'state->vp_ucode_write = w + bytes;', ''),
    ('highest byte always moved', 'if (w + bytes > state->vp_ucode_bytes) state', 'state'),
    ('highest byte never moved', 'if (w + bytes > state->vp_ucode_bytes)', 'if (0)'),
    ('epoch kept', 'state->vp_ucode_epoch = s_vp_ucode_epoch;', ''),
    ('dirty flag not set', 'state->vp_dirty = 1;', ''),
    ('packet past the range', '|| method - base + (count - 1u) * 4u >= span)', ')'),
    ('packet past the store', 'if (w > sizeof(state->vp_ucode) - bytes) return 0;',
     'if (w >= sizeof(state->vp_ucode)) return 0;'),
    ('store never full', '- bytes) return 0;', '- bytes - 4u) return 0;'),
    ('debug switch ignored', '(getenv("RSX_TRACE") || getenv("RSX_METHOD_STATS")) ? 1 : 0', '0'),
]


FIFO_MUTANTS = [
    ('program packet with the block path off', 'if (!compare && s_fifo_block && method >= NV4097_SET_TRANSFORM_PROGRAM',
     'if (!compare && method >= NV4097_SET_TRANSFORM_PROGRAM'),
    ('program words not counted', CALL, CALL.replace('gcm_fc_packet(count);', '')),
    ('constant words not counted', CALL.replace('program', 'constant'),
     CALL.replace('program', 'constant').replace('gcm_fc_packet(count);', '')),
    ('packet words without a handler', '    s_fc_words += count;\n    s_fc_passed += count;\n', '    s_fc_words += count;\n'),
    ('program packet never taken', 'if (rsx_transform_program_packet(&s_state, method, words, count)) {', 'if (0) {'),
]


def drain(env, work, source, label):
    """The drain of the fixture with the block path on and off: one result line each."""
    folder = work / label.replace(' ', '-')
    folder.mkdir()
    unit = folder / 'cellGcmSys.c'
    unit.write_text(source, encoding='utf-8', newline='\n')
    exe = folder / 'drain.exe'
    built = subprocess.run([env['MV_CLANG'], '/nologo', '/std:c17', '/D_CRT_SECURE_NO_WARNINGS', '/w', '/O1', '/Gy',
                            f'/I{VIDEO}', f'/I{INCLUDE}', f'/DGCM_SOURCE="{unit.as_posix()}"', str(FIFO_FIXTURE),
                            str(VIDEO / 'rsx_commands.c'), str(SYNC), f'/Fe{exe}', f'/Fo{folder}{os.sep}', '/link', '/OPT:REF'],
                           cwd=folder, env=env, capture_output=True, text=True, errors='replace', timeout=240)
    assert built.returncode == 0, label + ': ' + (built.stdout + built.stderr)[-3000:]
    results = []
    for block in ('1', '0'):
        run_env = {k: v for k, v in env.items() if not k.startswith(('RSX_', 'GCM_', 'TCONST_', 'SEQ_'))}
        run_env['RSX_FIFO_BLOCK'] = block
        ran = subprocess.run([str(exe)], cwd=folder, env=run_env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             text=True, timeout=240)
        assert ran.returncode == 0, f'{label}: exit {ran.returncode}: {ran.stdout[-500:]}'
        results.append(dict(part.split('=') for part in ran.stdout.strip().splitlines()[-1].split()))
    return results


def fault(on, off):
    """The first rule that the two drains break, or nothing."""
    for key in ('state', 'words', 'passed', 'unknown'):
        if on[key] != off[key]:
            return f'{key} {on[key]} with the block path, {off[key]} without'
    if int(on['words']) != int(on['sent']) or int(on['passed']) + int(on['unknown']) != int(on['words']):
        return f'the counts of {on["sent"]} words: {on}'
    if int(off['calls']) != int(off['sent']) - int(off['constants']):
        return f'calls {off["calls"]} without the block path'
    if int(on['calls']) != int(on['sent']) - int(on['constants']) - int(on['programs']) - int(on['unknown']):
        return f'calls {on["calls"]} with the block path'
    return None


def compile_and_run(env, work, source, expect):
    unit = work / 'commands.c'
    unit.write_text(source, encoding='utf-8', newline='\n')
    exe = work / 'packets.exe'
    built = subprocess.run([env['MV_CLANG'], '/nologo', '/D_CRT_SECURE_NO_WARNINGS', '/w', '/O1', f'/I{VIDEO}',
                            f'/I{INCLUDE}', str(unit), str(FIXTURE), f'/Fe{exe}'], cwd=work, env=env,
                           capture_output=True, text=True, errors='replace', timeout=240)
    assert built.returncode == 0, (built.stdout + built.stderr)[-3000:]
    lines = []
    for debug in (False, True):
        run_env = {k: v for k, v in env.items() if k not in ('RSX_TRACE', 'RSX_METHOD_STATS')}
        if debug:
            run_env['RSX_METHOD_STATS'] = '1'
        ran = subprocess.run([str(exe)] + ['debug'] * debug, cwd=work, env=run_env, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, text=True, timeout=240)
        if ran.returncode:
            assert not expect, ran.stdout[-2000:]
            return ran.stdout.strip().splitlines()[0] if ran.stdout.strip() else 'exit %d' % ran.returncode
        lines.append(ran.stdout.strip().splitlines()[-1])
    assert expect, 'accepted'
    return '\n'.join(lines)


def main():
    if os.name != 'nt':
        raise SystemExit('the check needs clang-cl')
    sys.path.insert(0, str(ROOT / 'scripts'))
    from project import build_environment
    env = build_environment()
    source = (VIDEO / 'rsx_commands.c').read_text(encoding='utf-8')
    gcm = (VIDEO / 'cellGcmSys.c').read_text(encoding='utf-8')
    assert gcm.count(CALL) == 1, 'an applied packet moves the FIFO offset by its header and its words'
    begin = source.index(BEGIN)
    end = source.index(END, begin)
    with tempfile.TemporaryDirectory(prefix='rsx-program-packets-') as directory:
        work = Path(directory)
        print(compile_and_run(env, work, source, True))
        for name, old, new in MUTANTS:
            section = source[begin:end]
            assert section.count(old) == 1, (name, section.count(old))
            text = source[:begin] + section.replace(old, new) + source[end:]
            try:
                print('rejected: %s: %s' % (name, compile_and_run(env, work, text, False)))
            except AssertionError as error:
                raise AssertionError('mutant %s: %s' % (name, error)) from error
        first = drain(env, work, gcm, 'production')
        assert not fault(*first), fault(*first)
        print('drain: %s words, %s of programs, %s of constants, %s without a handler' %
              tuple(first[0][k] for k in ('sent', 'programs', 'constants', 'unknown')))
        for name, old, new in FIFO_MUTANTS:
            assert gcm.count(old) == 1, (name, gcm.count(old))
            found = fault(*drain(env, work, gcm.replace(old, new), name))
            assert found, 'mutant %s: accepted' % name
            print('rejected: %s: %s' % (name, found))
    print('PASS: vertex program packets, %d mutants rejected' % (len(MUTANTS) + len(FIFO_MUTANTS)))


if __name__ == '__main__':
    main()
