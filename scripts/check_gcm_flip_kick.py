"""Check GCM_FLIP_KICK: a title that waits for its flip wakes the present thread.

1. The switch in cellGcmSys.c with the host stubs of the flip fixture, on and
   off. Mutants change one line; the named state must fail.
2. The launcher lines that set it.
No game runs.

Run: python scripts/check_gcm_flip_kick.py
"""
import os
from pathlib import Path
import subprocess
import tempfile

import check_gcm_flip_prompt as flip

ROOT = Path(__file__).resolve().parent.parent
TAKE = {'GCM_FLIP_PROMPT': '1', 'GCM_FLIP_AT_TAKE': '1', 'GCM_FLIP_MIN_INTERVAL_US': '0'}
STATES = {'on': {**TAKE, 'GCM_FLIP_KICK': '1'}, 'off': TAKE, 'zero': {**TAKE, 'GCM_FLIP_KICK': '0'}}
CALL = '    if (gcm_flip_kick_on() && gcm_flip_waiting(generation)) SetEvent((HANDLE)cellGcm_fifo_kick_event());\n'
MUTANTS = {  # name: (original, replacement, state that must fail)
    'no-signal': (CALL, '', 'on'),
    'signal-without-switch': (CALL, CALL.replace('gcm_flip_kick_on() && ', ''), 'off'),
    'signal-without-a-flip': (CALL, CALL.replace(' && gcm_flip_waiting(generation)', ''), 'on'),
    'any-value-turns-on': ("        on = e && e[0] == '1' && !e[1];   /* GCM_FLIP_KICK */\n", '        on = e != NULL;\n', 'zero'),
}
LINES = {
    'scripts/run.py': (
        "    if args.flip_kick and not (args.prompt_flip or args.fps_limit): raise SystemExit(",
        "    env.pop('GCM_FLIP_KICK',None)\n    if args.flip_kick:env['GCM_FLIP_KICK']='1'\n",
        "'GCM_FLIP_MIN_INTERVAL_US','GCM_FLIP_KICK')"),
}


def run(exe, state):
    env = {key: value for key, value in os.environ.items() if not key.startswith('GCM_')}
    env.update(STATES[state])
    r = subprocess.run([str(exe), 'on' if state == 'on' else 'off'], env=env, capture_output=True, text=True, timeout=60)
    return r.returncode == 0 and 'PASS switch=' in r.stdout, (r.stdout + r.stderr)[-300:]


def main():
    source = flip.SOURCE.read_text(encoding='utf-8')
    flip.FIXTURE = ROOT / 'scripts/fixtures/gcm_flip_kick.c'
    with tempfile.TemporaryDirectory(prefix='flip-kick-') as directory:
        out = Path(directory)
        exe, log = flip.build(out, 'production', source)
        if not exe:
            raise SystemExit('the fixture does not build: ' + log)
        for state in STATES:
            ok, text = run(exe, state)
            if not ok:
                raise SystemExit(f'state {state}: {text}')
        for name, (old, new, state) in MUTANTS.items():
            if source.count(old) != 1:
                raise SystemExit(f'mutant {name}: expected its line once')
            exe, log = flip.build(out, name, source.replace(old, new))
            if not exe:
                raise SystemExit(f'mutant {name} does not build: {log}')
            if run(exe, state)[0]:
                raise SystemExit(f'mutant {name} passes')
    for name, lines in LINES.items():
        text = (ROOT / name).read_text(encoding='utf-8')
        for line in lines:
            if text.count(line) != 1:
                raise SystemExit(f'{name}: expected once: {line!r}')
    print(f'PASS: GCM_FLIP_KICK in {len(STATES)} states, {len(MUTANTS)} mutants exposed, '
          f'{sum(map(len, LINES.values()))} launcher lines')


if __name__ == '__main__':
    main()
