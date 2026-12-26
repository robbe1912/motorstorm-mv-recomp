"""FIFO runs (RSX_FIFO_RUN) against the per-word decoder path.

Builds the production rsx_commands.c, which includes rsx_fifo_run.inc, with
scripts/fixtures/rsx_fifo_run.c. The fixture sends random command streams with
much repeated state through rsx_process_method per word and through
rsx_fifo_run, and compares the state, the bindings and the write counters at
each draw. Both modes of the switch must pass. Compiled mutants must fail in
mode 1, and a mutant that drops a changed word must be counted by mode 2. An
audit pins the calls of the drain.
"""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
VIDEO = ROOT / 'vendor/ps3recomp/libs/video'
INCLUDE = ROOT / 'vendor/ps3recomp/include'
FIXTURE = ROOT / 'scripts/fixtures/rsx_fifo_run.c'

RUN, COMMANDS = 'rsx_fifo_run.inc', 'rsx_commands.c'
MUTANTS = [
    ('last word not compared', RUN, 'for (u32 i = 0; i < count; i++) {\n        u32 raw;',
     'for (u32 i = 0; i + 1u < count; i++) {\n        u32 raw;'),
    ('known bits ignored', RUN, 'if ((s_run_known[slot >> 6] & mask) != mask) return 0;', ''),
    ('each register plain', RUN, 'mask & s_run_plain[slot >> 6]', 'mask'),
    ('forget does nothing', RUN, 's_run_known[slot >> 6] &= ~rsx_run_mask(slot, words, &n);',
     'rsx_run_mask(slot, words, &n);'),
    ('store keeps the first word', RUN, 'memcpy(&s_run_word[slot], p, count * 4u);', 'memcpy(&s_run_word[slot], p, 4u);'),
    ('constant slot not loaded', RUN, 'state->transform_constant_load = rsx_fifo_block_word(p);', ''),
    ('control words passed', RUN, 'if (w & 0xA003E003u) break;', 'if (w & 0x00000003u) break;'),
    ('packet across the page', RUN, 'if (bytes > end - off) break;', ''),
    ('dropped packet not skipped', RUN, 'off += bytes;', 'off += count > 9u ? 4u : bytes;'),
]


def build(env, work, sources):
    for name, text in sources.items():
        (work / name).write_text(text, encoding='utf-8', newline='\n')
    exe = work / 'run.exe'
    built = subprocess.run([env['MV_CLANG'], '/nologo', '/D_CRT_SECURE_NO_WARNINGS', '/w', '/O1', f'/I{work}', f'/I{VIDEO}',
                            f'/I{INCLUDE}', str(work / COMMANDS), str(FIXTURE), f'/Fe{exe}'], cwd=work, env=env,
                           capture_output=True, text=True, errors='replace', timeout=240)
    assert built.returncode == 0, (built.stdout + built.stderr)[-3000:]
    return exe


def run(env, exe, mode):
    ran = subprocess.run([str(exe)], cwd=exe.parent, env={**env, 'RSX_FIFO_RUN': mode}, capture_output=True, text=True,
                         errors='replace', timeout=240)
    return ran.returncode, ran.stdout, ran.stderr


def audit(gcm):
    body = gcm[gcm.index('gcm_rsx_process_fifo_unlocked'):]
    for call, why in (('rsx_fifo_run_reset(1)', 'a flip empties the register file'),
                      ('rsx_fifo_run_reset(0)', 'a map change or a native pass empties the register file'),
                      ('rsx_fifo_run_forget(', 'the packet path takes its registers out of the file'),
                      ('g_rsx_transfer_generation++', 'a transfer raises its counter')):
        assert call in body, why
    assert gcm.count('s_io_map_generation') >= 4, 'both offset table functions raise the map generation'


def main():
    if os.name != 'nt':
        raise SystemExit('the check needs clang-cl')
    sys.path.insert(0, str(ROOT / 'scripts'))
    from project import build_environment
    env = {k: v for k, v in build_environment().items() if not k.startswith(('RSX_', 'GCM_', 'TEX_'))}
    sources = {name: (VIDEO / name).read_text(encoding='utf-8') for name in (COMMANDS, RUN)}
    audit((VIDEO / 'cellGcmSys.c').read_text(encoding='utf-8'))
    with tempfile.TemporaryDirectory(prefix='rsx-fifo-run-') as directory:
        work = Path(directory)
        exe = build(env, work, sources)
        for mode in '12':
            code, out, err = run(env, exe, mode)
            assert code == 0 and '[fiforun] WRONG' not in err, (out + err)[-3000:]
            print('mode %s: %s' % (mode, out.strip().splitlines()[-1]))
        for name, file, old, new in MUTANTS:
            assert sources[file].count(old) == 1, (name, sources[file].count(old))
            exe = build(env, work, {**sources, file: sources[file].replace(old, new)})
            code, out, err = run(env, exe, '1')
            assert code, 'mutant accepted: ' + name
            print('rejected: %s: %s' % (name, next((x for x in out.splitlines() if x.startswith('FAIL')), 'exit %d' % code)))
        name, file, old, new = MUTANTS[0]
        exe = build(env, work, {**sources, file: sources[file].replace(old, new)})
        assert '[fiforun] WRONG' in run(env, exe, '2')[2], 'mode 2 does not see a dropped change'
    print('PASS: FIFO runs, %d mutants rejected' % len(MUTANTS))


if __name__ == '__main__':
    main()
