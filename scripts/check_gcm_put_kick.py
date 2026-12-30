"""Check GCM_PUT_KICK: the FIFO walker starts when the title submits a frame.

1. The switch in cellGcmSys.c with the host stubs of the flip fixture, on and
   off. Mutants change one line; the named state must fail.
2. The lines that connect it: the hook of the frame submit, its binding, the
   build option, the present thread and the launcher.
No game runs.

Run: python scripts/check_gcm_put_kick.py
"""
import hashlib
import shutil
from dataclasses import replace
import os
from pathlib import Path
import subprocess
import tempfile

import check_gcm_flip_prompt as flip
import native_game_binding as binding

ROOT = Path(__file__).resolve().parent.parent
STATES = {'on': {'GCM_PUT_KICK': '1'}, 'off': {}, 'zero': {'GCM_PUT_KICK': '0'}, 'invalid': {'GCM_PUT_KICK': '10'}}
MUTANTS = {  # name: (original, replacement, state that must fail)
    'no-signal': ('if (event && SetEvent(event))', 'if (0)', 'on'),
    'signal-without-switch': ('    if (!gcm_put_kick_on()) return;\n    HANDLE event', '    HANDLE event', 'off'),
    'early-read': ('    if (!s_gcm_context_ea && !s_gcm_syscall_mode) return 0;\n    const u32 get', '    const u32 get', 'on'),
    'private-get': ('    const u32 get = vm_read32(GCM_CONTROL_GUEST_ADDR + 4);', '    const u32 get = s_fifo_getoff;', 'on'),
    'missing-count': ('atomic_fetch_add_explicit(&s_put_kicks, 1, memory_order_relaxed);', ';', 'on'),
    'any-value-turns-on': ("        on = e && e[0] == '1' && !e[1];\n", '        on = e != NULL;\n', 'zero'),
    'ready-without-switch': ('    if (!gcm_put_kick_on()) return 0;\n', '', 'off'),
    'never-ready': ('    answered = get;\n    return 1;\n', '    answered = get;\n    return 0;\n', 'on'),
    'spins-on-a-parked-word': ('    if (get == answered) return 0;\n', '', 'on'),
    'spins-on-a-held-flip': ('    if (s_flip_hold && s_flip_pending) return 0;   /* the flip limit holds this frame */\n', '', 'on'),
    'dry-keeps-the-answer': ('{ answered = 0xFFFFFFFFu; return 0; }', 'return 0;', 'on'),
}
LINES = {
    'src/motorstorm/frame_submit.cpp': ('    game_original_frame_submit(context);\n    cellGcm_put_kick();\n',),
    'src/motorstorm/native_world.cmake': ('        list(APPEND baseline_sources "${MOTORSTORM_NATIVE_SOURCE_DIR}/frame_submit.cpp")\n',),
    'scripts/native_game_binding.py': ('        selected.extend((FRAME_COUNTDOWN, FRAME_TIME, AI_DRIVE, FRAME_SUBMIT, TIME_MODE_VALUES, *SHORT_STEPS))\n',
        ' VEHICLE_BATCH_WAIT, FRAME_SUBMIT, FIFO_PUBLISH, OBSERVED_SUBMIT)'),
    'scripts/project.py': ("        identity['frame_submit']=frame_time\n",),
    'src/main.cpp': ('        if (cellGcm_fifo_ready()) {\n',),
    'scripts/run.py': ("    if args.put_kick:\n        identity=admitted['build_identity']\n"
        "        if not identity.get('frame_submit') or identity.get('sha256') != admitted['exe_sha256']:\n",
        "    env.pop('GCM_PUT_KICK',None)\n    if args.put_kick:env['GCM_PUT_KICK']='1'\n",
        "if k in ('FLIP_LAT','GCM_PUT_KICK',"),
}


def run(exe, state):
    env = {key: value for key, value in os.environ.items() if not key.startswith('GCM_')}
    env.update(STATES[state])
    r = subprocess.run([str(exe), 'on' if state == 'on' else 'off'], env=env, capture_output=True, text=True, timeout=60)
    proof = [line for line in r.stderr.splitlines() if line.startswith('[gcm-put-kick]')]
    expected = ['[gcm-put-kick] kicks=1 waits=1'] * (2 if state == 'on' else 0)
    return r.returncode == 0 and 'PASS switch=' in r.stdout and proof == expected, (r.stdout + r.stderr)[-300:]


def shared_submit(out):
    selected = [binding.FRAME_SUBMIT, binding.FIFO_PUBLISH]
    binding.share_frame_submit(selected)
    if len(selected) != 1:
        raise SystemExit('duplicate submit binding')
    body = b'void func_00C8F9F0(ppu_context* ctx) { ctx->value = ctx->value * 10 + 1; }'
    (out / 'ppu_recomp.h').write_text('struct ppu_context { int value; };')
    source = out / 'submit.cpp'
    target = out / 'submit.exe'
    env = os.environ.copy()
    command = [str(source), str(ROOT / 'src/motorstorm/frame_submit.cpp')]
    if os.name == 'nt':
        # The compiler and the include paths of the game build: clang-cl of Visual Studio.
        from project import build_environment
        env = build_environment()
        command = [env['MV_CLANG'], '/nologo', '/std:c++20', *command,
                   '/I' + str(out), '/Fe' + str(target)]
    else:
        command = [os.environ.get('CXX') or shutil.which('c++'), *command,
                   '-std=c++20', '-I' + str(out), '-o', str(target)]
    caller = b'''
static ppu_context state;
void motorstorm_observe_fifo_publish(ppu_context* ctx) {
    game_original_fifo_publish(ctx);
    ctx->value = ctx->value * 10 + 2;
}
extern "C" void cellGcm_put_kick() { state.value = state.value * 10 + 3; }
int main() { func_00C8F9F0(&state); return state.value == 123 ? 0 : 1; }
'''
    for bypass in (False, True):
        old = binding.OBSERVED_SUBMIT
        try:
            binding.OBSERVED_SUBMIT = replace(selected[0], body_sha256=hashlib.sha256(body).hexdigest())
            code = binding.transform(body, binding.OBSERVED_SUBMIT)
        finally:
            binding.OBSERVED_SUBMIT = old
        if bypass:
            code = code.replace(b'motorstorm_observe_fifo_publish(ctx);', b'game_original_fifo_publish(ctx);')
        source.write_bytes(b'#include "ppu_recomp.h"\n' + code + caller)
        subprocess.run(command, cwd=out, env=env, check=True, timeout=60)
        if subprocess.run([str(target)], timeout=10).returncode != int(bypass):
            raise SystemExit('wrong submit, observer and wake order')


def main():
    source = flip.SOURCE.read_text(encoding='utf-8')
    flip.FIXTURE = ROOT / 'scripts/fixtures/gcm_put_kick.c'
    # This fixture signals and waits for a real event. On POSIX hosts these calls are in win32_compat.c.
    flip.POSIX_EXTRA = [flip.PS3 / 'runtime/platform/win32_compat.c']
    with tempfile.TemporaryDirectory(prefix='put-kick-') as directory:
        out = Path(directory)
        shared_submit(out)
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
    contract = binding.FRAME_SUBMIT
    if (contract.symbol, contract.original, contract.native) != (
            'func_00C8F9F0', 'game_original_frame_submit', 'motorstorm_frame_submit'):
        raise SystemExit('the binding names another function')
    print(f'PASS: GCM_PUT_KICK in {len(STATES)} states, {len(MUTANTS)} mutants exposed, '
          f'{sum(map(len, LINES.values()))} connecting lines, shared submit rejects observer bypass')


if __name__ == '__main__':
    main()
