"""The packets of a FIFO page in one call (RSX_FIFO_RUN) against one word at a time.

Builds the production decoder with scripts/fixtures/rsx_fifo_run.c. Random
command streams from small sets of values, so that many packets repeat, go
through both. At each draw and each clear the state, and what the backend got
of it, must be equal. The counters that say "nothing changed" must be right.
A fragment texture that the words name again must be bound again. Mode 1 drops
the packets that change nothing, mode 2 runs and compares them: no [fiforun]
WRONG line may appear. A switch with another value than 0, 1 or 2 ends the run.

The same streams then go through the drain of cellGcmSys.c with the decoder
(scripts/fixtures/rsx_fifo_drain.c): a ring in the alias window of the guest,
where each 4 KiB page has its bytes at another place, a put offset that moves
in small steps, and a small budget. The draws must be the same with each value
of RSX_FIFO_BLOCK and RSX_FIFO_RUN, and the [fifocnt] sums of the block path
must equal those of the path of one word at a time.
Broken versions of rsx_fifo_run.inc and rsx_commands.c must fail.
"""
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
VENDOR = ROOT / 'vendor/ps3recomp'
VIDEO = VENDOR / 'libs/video'
FIXTURE = ROOT / 'scripts/fixtures/rsx_fifo_run.c'
DRAIN = ROOT / 'scripts/fixtures/rsx_fifo_drain.c'
SYNC = VENDOR / 'runtime/memory/guest_read_sync.c'
RUN, COMMANDS, GCM = 'rsx_fifo_run.inc', 'rsx_commands.c', 'cellGcmSys.c'
BUDGET = ('    int budget = 0x100000; ', '    int budget = FIFO_BUDGET; ')

# name: (file, old text, new text)
MUTANTS = {
    'one word of a packet not compared': (RUN, '    for (u32 i = 0; i < count; i++) {\n        u32 raw;', '    for (u32 i = 1; i < count; i++) {\n        u32 raw;'),
    'an unknown register counts as equal': (RUN, 'if ((s_run_known[slot >> 6] & mask) != mask) return 0;', ''),
    'every register is plain': (RUN, 's_run_known[slot >> 6] |= mask & s_run_plain[slot >> 6];', 's_run_known[slot >> 6] |= mask;'),
    'a word of the drain leaves the old register': (RUN, 's_run_known[slot >> 6] &= ~rsx_run_mask(slot, words, &n);', '(void)rsx_run_mask(slot, words, &n);'),
    'the first slot of a constant packet lost': (RUN, 'state->transform_constant_load = rsx_fifo_block_word(p);', ''),
    'a constant packet one word short': (RUN, 'if (n && !rsx_transform_constant_packet(state, method, words, n))', 'if (n > 1 && !rsx_transform_constant_packet(state, method, words, n - 1u))'),
    'a program packet without its cursor': (COMMANDS, '        state->vp_ucode_write = w + bytes;\n        return 1;', '        return 1;'),
    'other program words count as stored': (COMMANDS, '        diff |= v ^ words[i];', '        diff |= 0u * v;'),
    'a repeated texture bind dropped': (RUN, '    rsx_run_plain_range(0x0280u, 4u);\n', '    rsx_run_plain_range(0x0280u, 4u);\n    rsx_run_plain_range(NV4097_SET_TEXTURE_OFFSET, RSX_MAX_TEXTURES * 8u);\n'),
    'a repeated texture pitch dropped': (RUN, '    rsx_run_plain_range(0x0280u, 4u);\n', '    rsx_run_plain_range(0x0280u, 4u);\n    rsx_run_plain_range(NV4097_SET_TEXTURE_CONTROL3, RSX_MAX_TEXTURES);\n'),
}

# The switches of the drain.
FORMS = {'words': {'RSX_FIFO_BLOCK': '0'}, 'blocks': {}, 'run': {'RSX_FIFO_RUN': '1'}, 'run, compared': {'RSX_FIFO_RUN': '2'},
         'blocks, no table': {'RSX_DECODE_TABLE': '0'}}
# Words, passed and unknown words of the packets of "count" in rsx_fifo_drain.c: 9 of constants, the program load, 8 of the program.
KNOWN_WORDS = [18, 18, 0]
# The calls of the decoder for them: RSX_FIFO_BLOCK=0 has one more for each word of the program.
KNOWN_CALLS = {'words': 18, 'blocks': 10}
# name: (file, old text, new text, the form that must fail, the mode of the fixture if not the streams)
DRAIN_MUTANTS = {
    'a packet across two guest pages in one read': (GCM, 'if (s_fifo_block && gcm_one_ea_page(base_ea, count)) {\n                                gcm', 'if (s_fifo_block) {\n                                gcm', 'blocks'),
    'constants across two guest pages in one read': (GCM, 'if (count && gcm_one_ea_page(ea, count)) {', 'if (count) {', 'blocks'),
    'a run of 64 KiB': (GCM, 'end = (start | 0xFFFu) + 1u;', 'end = (start | 0xFFFFu) + 1u;', 'run'),
    'a word of the drain leaves the old register': (GCM, '            if (run_on && subch < 2u) rsx_fifo_run_forget(method, type == 0 ? count : 1u);\n', '', 'run'),
    'a run past put': (RUN, 'while (off != put && off < end && left > 0) {', 'while (off < end && left > 0) {', 'run'),
    'a run without a budget': (RUN, 'while (off != put && off < end && left > 0) {', 'while (off != put && off < end) {', 'run'),
    'the budget of a run not given back': (RUN, '    *budget = left;\n', '', 'run'),
    'a new IO map unseen': (GCM, 'if (map_seen != map_now) {', 'if (0) {', 'run', 'resets'),
    'a flip unseen': (GCM, 'if (flip_seen != flip_now) {', 'if (0) {', 'run', 'resets'),
    'a display buffer unseen': (GCM, 'if (display_seen != display_now) {', 'if (0) {', 'run', 'resets'),
    'a display buffer not told': (GCM, '    atomic_fetch_add_explicit(&s_display_generation, 1u, memory_order_release);\n', '', 'run', 'resets'),
    'a program packet without the block path': (GCM, 'if (s_fifo_block && method >= NV4097_SET_TRANSFORM_PROGRAM', 'if (method >= NV4097_SET_TRANSFORM_PROGRAM', 'words', 'count'),
    'a packet not counted': (GCM, '    s_fc_words += count;\n    s_fc_passed += count;\n', '', 'blocks', 'count'),
}


def main():
    windows = os.name == 'nt'
    sys.path.insert(0, str(ROOT / 'scripts'))
    environment = dict(os.environ)
    if windows:
        from project import build_environment
        environment = build_environment()
    compiler = environment.get('MV_CLANG') or environment.get('CC') or shutil.which('clang-cl' if windows else 'cc')
    if not compiler:
        raise SystemExit('no C compiler: set MV_CLANG or CC')
    include = [VIDEO, VENDOR / 'include', VENDOR / 'include/ps3emu', VENDOR / 'runtime', VENDOR / 'runtime/memory']

    def build(work, edit):
        """The decoder with one changed text, compiled with the fixture."""
        work.mkdir()
        for name in (COMMANDS, RUN):
            text = (VIDEO / name).read_text(encoding='utf-8')
            if edit and edit[0] == name:
                assert text.count(edit[1]) == 1, (edit[1], text.count(edit[1]))
                text = text.replace(edit[1], edit[2])
            (work / name).write_text(text, encoding='utf-8', newline='\n')
        exe = work / ('run.exe' if windows else 'run')
        sources = [work / COMMANDS, VIDEO / 'rsx_dispatch.c', FIXTURE]
        if windows:
            command = [compiler, '/nologo', '/std:c17', '/O2', '/UNDEBUG', '/w', '/D_CRT_SECURE_NO_WARNINGS', f'/I{work}',
                       *(f'/I{path}' for path in include), *map(str, sources), f'/Fe{exe}']
        else:
            command = [compiler, '-std=gnu17', '-O2', '-UNDEBUG', '-w', f'-I{work}', *(f'-I{path}' for path in include),
                       *map(str, sources), '-lm', '-o', str(exe)]
        built = subprocess.run(command, cwd=work, env=environment, capture_output=True, text=True, errors='replace', timeout=300)
        assert built.returncode == 0, (built.stdout + built.stderr)[-3000:]
        return exe

    def build_drain(work, edit):
        """The drain with the decoder and a small budget, and one changed text."""
        work.mkdir()
        for name in (COMMANDS, RUN, GCM):
            text = (VIDEO / name).read_text(encoding='utf-8')
            for file, old, new in [(GCM, *BUDGET)] + ([edit[:3]] if edit else []):
                if file == name:
                    assert text.count(old) == 1, (old, text.count(old))
                    text = text.replace(old, new)
            (work / name).write_text(text, encoding='utf-8', newline='\n')
        exe = work / ('drain.exe' if windows else 'drain')
        sources = [work / COMMANDS, VIDEO / 'rsx_dispatch.c', SYNC, DRAIN]
        gcm = (work / GCM).as_posix()
        if windows:
            command = [compiler, '/nologo', '/std:c17', '/O2', '/Gy', '/UNDEBUG', '/w', '/D_CRT_SECURE_NO_WARNINGS', '/DFIFO_BUDGET=23',
                       f'/DGCM_SOURCE="{gcm}"', f'/I{work}', *(f'/I{path}' for path in include), *map(str, sources),
                       f'/Fe{exe}', '/link', '/OPT:REF']
        else:
            command = [compiler, '-std=gnu17', '-O2', '-UNDEBUG', '-w', '-ffunction-sections', '-fdata-sections', '-DFIFO_BUDGET=23',
                       f'-DGCM_SOURCE="{gcm}"', f'-I{work}', *(f'-I{path}' for path in include), *map(str, sources),
                       '-pthread', '-lm', '-Wl,--gc-sections', '-o', str(exe)]
        built = subprocess.run(command, cwd=work, env=environment, capture_output=True, text=True, errors='replace', timeout=300)
        assert built.returncode == 0, (built.stdout + built.stderr)[-3000:]
        return exe

    def run_drain(exe, switches, *mode):
        clean = {key: value for key, value in environment.items()
                 if not key.startswith(('RSX_', 'GCM_', 'TCONST_', 'SEQ_', 'LOAD_', 'FLIP_'))}
        ran = subprocess.run([str(exe), *mode], cwd=exe.parent, env=dict(clean, **switches), stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True, errors='replace', timeout=300)
        lines = [line for line in ran.stdout.splitlines() if line.strip()] or [f'no output, exit {ran.returncode}']
        wrong = [line for line in ran.stderr.splitlines() if 'WRONG' in line]
        counts = [tuple(map(int, found)) for found in
                  re.findall(r'\[fifocnt\] words=(\d+) passed=(\d+) unknown=(\d+) calls=(\d+)', ran.stderr)]
        return ran.returncode or bool(wrong), wrong[0] if wrong else lines[-1], [sum(column) for column in zip(*counts)]

    def run(exe, mode):
        clean = {key: value for key, value in environment.items() if not key.startswith(('RSX_', 'TCONST_', 'SEQ_', 'LOAD_'))}
        ran = subprocess.run([str(exe)], cwd=exe.parent, env=dict(clean, RSX_FIFO_RUN=mode), stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True, errors='replace', timeout=300)
        lines = [line for line in ran.stdout.splitlines() if line.strip()] or ['no output']
        told = [line for line in ran.stderr.splitlines() if line.startswith(('[fiforun]', '[rsxdec]'))]
        wrong = [line for line in told if 'WRONG' in line]
        if wrong:
            return 1, wrong[0]
        return ran.returncode, lines[-1] if ran.returncode != 2 else told[-1] if told else 'exit 2'

    # The launcher clears every GCM_ name of the caller, then sets the counter for its own option.
    launcher = (ROOT / 'scripts/run.py').read_text(encoding='utf-8')
    for text in ("ap.add_argument('--fifo-count',action='store_true',", "    if args.fifo_count:env['GCM_FIFO_COUNT']='1'\n",
                 "'GCM_PUT_KICK','GCM_FIFO_COUNT',"):
        assert launcher.count(text) == 1, f'run.py: {text}'

    with tempfile.TemporaryDirectory(prefix='rsx-fifo-run-') as directory:
        base = Path(directory)
        exe = build(base / 'production', None)
        for mode in ('1', '2'):
            code, line = run(exe, mode)
            assert code == 0 and line.startswith('PASS'), f'mode {mode}: {line}'
            print(f'mode {mode}: {line}')
        for mode in ('3', 'on', '11', ''):
            code, line = run(exe, mode)
            assert code == 2 and 'is not a value from 0 to 2' in line, f'RSX_FIFO_RUN={mode!r}: {code} {line}'
        print('refused: RSX_FIFO_RUN=3, on, 11 and an empty value')
        for number, (name, edit) in enumerate(MUTANTS.items()):
            code, line = run(build(base / f'broken{number}', edit), '1')
            assert code, f'broken version passes: {name}'
            print(f'rejected: {name}: {line[:140]}')
        # Mode 2 finds a packet that mode 1 drops and that changes the state.
        code, line = run(build(base / 'compare', MUTANTS['every register is plain']), '2')
        assert code and 'WRONG' in line, f'mode 2 misses a wrong drop: {line}'
        print(f'mode 2 finds a wrong drop: {line[:140]}')

        drain = build_drain(base / 'drain', None)
        for form, switches in FORMS.items():
            code, line, _ = run_drain(drain, switches)
            assert code == 0 and line.startswith('PASS'), f'drain, {form}: {line}'
            print(f'drain, {form}: {line}')
            code, line, _ = run_drain(drain, switches, 'resets')
            assert code == 0 and line.startswith('PASS'), f'resets, {form}: {line}'
        print(f'resets: {line}')
        # A wrong value ends the run also when another switch turns it off.
        for switches in ({}, {'RSX_FIFO_BLOCK': '0'}, {'GCM_OBJDBG': '1'}):
            code, line, _ = run_drain(drain, dict(switches, RSX_FIFO_RUN='3'), 'resets')
            assert code == 2, f'RSX_FIFO_RUN=3 with {switches}: {code} {line}'
        sums = {}
        for form in ('words', 'blocks'):
            code, line, sums[form] = run_drain(drain, dict(FORMS[form], GCM_FIFO_COUNT='1'))
            assert code == 0 and line.startswith('PASS'), f'counts, {form}: {line}'
            code, line, known = run_drain(drain, dict(FORMS[form], GCM_FIFO_COUNT='1'), 'count')
            assert code == 0 and known == KNOWN_WORDS + [KNOWN_CALLS[form]], f'the known packets, {form}: {code} {line} {known}'
        assert sums['words'] and sums['words'][0] > 10000 and sums['words'][2] > 100, sums
        assert sums['words'][:3] == sums['blocks'][:3], f'the counts differ: {sums}'
        # The block path saves the calls for the words without a handler, and those for the packets of a program.
        assert sums['words'][3] - sums['blocks'][3] > sums['words'][2], f'the calls: {sums}'
        print(f'counts (words, passed, unknown, calls): {sums}')
        for number, (name, edit) in enumerate(DRAIN_MUTANTS.items()):
            exe, mode = build_drain(base / f'drain{number}', edit), edit[4:]
            if mode == ('count',):
                code = run_drain(exe, dict(FORMS[edit[3]], GCM_FIFO_COUNT='1'), 'count')[2] != KNOWN_WORDS + [KNOWN_CALLS[edit[3]]]
                line = 'another count of the known packets'
            else:
                code, line, _ = run_drain(exe, FORMS[edit[3]], *mode)
            assert code, f'broken drain passes: {name}'
            print(f'rejected: {name}: {line[:140]}')
    print(f'PASS rsx fifo run: both modes and {len(FORMS)} forms of the drain, {len(MUTANTS) + len(DRAIN_MUTANTS)} broken versions fail')


if __name__ == '__main__':
    main()
