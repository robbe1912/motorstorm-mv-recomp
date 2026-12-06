"""Compiles the production sys_lwmutex_trylock of the vendored runtime and rejects
a contended call that does not answer CELL_EBUSY.

MotorStorm evo::filesystem polls its queue lwmutex with trylock and blocks on
CELL_EBUSY (0x8001000A) only. The handler answered 0x8001000B (CELL_ETIMEDOUT),
so the caller entered without the lock and the IO thread skipped reads
(issue #402). The handler, its compare-exchange helper and their five defines
come from the source file; two guest threads meet on one state word. Four
source mutants must fail. Windows only: the handler has no contended path on
other systems.
No game input; no performance claim."""
import datetime
import hashlib
import json
import os
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / 'vendor/ps3recomp/runtime/ppu/ppu_sysprx.cpp'
FIXTURE = ROOT / 'scripts/fixtures/lwmutex_trylock_busy.cpp'
STARTS = ('static long lwm_try_take(struct LwmSlot* sl)', 'static void sys_lwmutex_trylock(ppu_context* ctx)')
DEFINES = ('LWM_OWNER', 'LWM_RECUR', 'LWM_SELF', 'LWM_FREE', 'LWM_HELD')
BUSY = 'ctx->gpr[3] = (uint64_t)(int64_t)(int32_t)0x8001000Au; return; }'
MUTANTS = {  # name: (original, replacement)
    'timeout-code': (BUSY, BUSY.replace('0x8001000Au', '0x8001000Bu')),
    'caller-owns-when-held': (BUSY, BUSY.replace('return; }', '}')),
    'ok-when-held': (BUSY, BUSY.replace('ctx->gpr[3] = (uint64_t)(int64_t)(int32_t)0x8001000Au;', 'ctx->gpr[3] = 0;')),
    'same-thread-is-contended': ('if (vm_read32(lwm + LWM_OWNER) == self && vm_read32(lwm + LWM_RECUR) > 0) {',
                                 'if (0) {'),
}


def extract(source):
    lines = []
    for name in DEFINES:
        found = [line for line in source.splitlines()
                 if line.startswith(f'#define {name} ') or line.startswith(f'#define {name}(')]
        if len(found) != 1:
            raise SystemExit(f'Expected one define of {name} in {SOURCE}')
        lines.append(found[0])
    for start in STARTS:
        begin = source.find(start)
        if begin < 0:
            raise SystemExit(f'{start} not found in {SOURCE}')
        open_brace = source.index('{', begin)
        depth = 0
        end = None
        for index in range(open_brace, len(source)):
            if source[index] == '{':
                depth += 1
            elif source[index] == '}':
                depth -= 1
                if depth == 0:
                    end = index + 1
                    break
        if end is None:
            raise SystemExit(f'No closing brace for {start}')
        body = source[begin:end]
        if not body.startswith(start + '\n{'):
            raise SystemExit(f'{start} must start on its own line')
        lines.append(body)
    return '\n'.join(lines) + '\n'


def build(out, label, text):
    folder = out / label
    folder.mkdir()
    inc = folder / 'trylock_extract.inc'
    inc.write_text(text, encoding='utf-8')
    exe = folder / 'fixture.exe'
    from project import build_environment
    env = build_environment()
    command = [env['MV_CLANG'], '/nologo', '/std:c++17', '/EHsc', '/O1', '/W3',
               '/D_CRT_SECURE_NO_WARNINGS', '/DTRYLOCK_EXTRACT="' + inc.as_posix() + '"',
               str(FIXTURE), '/Fe' + str(exe), '/Fo' + str(folder) + os.sep]
    built = subprocess.run(command, cwd=folder, env=env, capture_output=True, text=True, timeout=300)
    (folder / 'build.log').write_text(built.stdout + built.stderr, encoding='utf-8')
    (folder / 'command.json').write_text(json.dumps(command, indent=2), encoding='utf-8')
    if built.returncode:
        return None, (built.stdout + built.stderr)[-1500:]
    ran = subprocess.run([str(exe)], cwd=folder, capture_output=True, text=True, timeout=60)
    (folder / 'run.log').write_text(ran.stdout + ran.stderr, encoding='utf-8')
    return exe, (ran.stdout + ran.stderr).strip()


def main():
    if os.name != 'nt':
        print('SKIP: sys_lwmutex_trylock has no contended path outside Windows')
        return 0
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ')
    out = ROOT / 'temp/checks' / ('lwmutex-trylock-busy-' + stamp)
    out.mkdir(parents=True)
    report = {}
    report['game_inputs'] = False
    ok = True
    source = SOURCE.read_text(encoding='utf-8')
    text = extract(source)
    report['extract_sha256'] = hashlib.sha256(text.encode()).hexdigest()
    report['inputs'] = {str(path.relative_to(ROOT)): hashlib.sha256(path.read_bytes()).hexdigest()
                        for path in (SOURCE, FIXTURE)}
    exe, output = build(out, 'production', text)
    report['production'] = dict(returncode=None if exe is None else 0, output=output)
    print('production:\n' + output if exe else 'BUILD FAILED\n' + output)
    ok &= exe is not None and output.splitlines()[-1:] == ['PASS']
    report['mutants'] = {}
    for name, (old, new) in MUTANTS.items():
        if text.count(old) != 1:
            raise SystemExit(f'Mutant {name}: expected one occurrence of its original text')
        exe, output = build(out, 'mutant-' + name, text.replace(old, new))
        killed = exe is None or output.splitlines()[-1:] != ['PASS']
        report['mutants'][name] = dict(killed=killed, output=output)
        print(f'mutant {name}: ' + ('killed: ' + output.splitlines()[-1] if killed else 'SURVIVED'))
        ok &= killed
    (out / 'result.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print('PASS' if ok else 'FAIL', out)
    return 0 if ok else 1


if __name__ == '__main__':
    raise SystemExit(main())
