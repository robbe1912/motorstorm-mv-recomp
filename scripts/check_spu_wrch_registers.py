#!/usr/bin/env python3
"""Execute the production channel write of spu_channels.c (spu_wrch_channel)
of vendor/ps3recomp in fixtures/spu_mfc_registers.c. A write of an MFC
parameter channel must latch the value that mfc_channel_write latches, must
not look the MFC engine up, must count in the channel history, and must leave
the command write on its path to the engine. The check also rejects source
mutants of that function. Exit 1 on a failure."""
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[1]
VENDOR = ROOT / 'vendor/ps3recomp'
SPU = VENDOR / 'runtime/spu'
PLATFORM = VENDOR / 'runtime/platform'
INCLUDE = VENDOR / 'include'
FIXTURE = ROOT / 'scripts/fixtures/spu_mfc_registers.c'
HEADS = ('static int channel_is_mfc(uint32_t ch)',
         'static inline int spu_mfc_fast_write(spu_context* ctx, uint32_t channel, uint32_t v)',
         'static void spu_wrch_channel(spu_context* ctx, uint32_t channel, u128 value)')
BLOCK_START = '    /* The MFC parameter channels only latch a value in the context (see\n'
BLOCK_END = '    default: break;\n    }\n'
PARAMETERS = (('MFC_LSA', 'mfc_lsa'), ('MFC_EAH', 'mfc_eah'), ('MFC_EAL', 'mfc_eal'),
               ('MFC_Size', 'mfc_size'), ('MFC_TagID', 'mfc_tag'),
               ('MFC_WrTagMask', 'mfc_tag_mask'))
# Channel numbers of the six parameter channels for the channel history.
HISTORY = ('wrch ch16 1', 'wrch ch17 1', 'wrch ch18 1', 'wrch ch19 1', 'wrch ch20 1', 'wrch ch22 1')


def read(path):
    return path.read_text(encoding='utf-8').replace('\r\n', '\n')


def run(args, env=None, timeout=60):
    """A run that does not end in time is a failure with the reason 'timeout'."""
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=timeout, env=env)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(args, 124, '', 'FAIL timeout after %d s\n' % timeout)


def toolchain():
    """The compiler and its environment: clang-cl of the Windows build
    environment, else CC or cc."""
    if os.name == 'nt':
        from project import build_environment
        env = build_environment()
        return env, env['MV_CLANG'], True
    env = os.environ.copy()
    cc = shutil.which(env.get('CC', 'cc'))
    if not cc:
        raise SystemExit('A C11 compiler is required')
    return env, cc, False


def command(tool, includes, src, exe):
    cc, windows = tool[1], tool[2]
    if windows:
        return ([cc, '/nologo', '/std:c17', '/TC', '/O2', '/UNDEBUG', '/D_CRT_SECURE_NO_WARNINGS']
                + ['/I' + str(p) for p in includes] + [str(src), '/Fe' + str(exe)])
    return ([cc, '-std=c11', '-D_GNU_SOURCE', '-O2', '-UNDEBUG', '-pthread']
            + ['-I' + str(p) for p in includes]
            + [str(src), str(PLATFORM / 'win32_compat.c'), '-o', str(exe)])


def function(text, head):
    """Text of the function that starts at the line `head`. Braces inside
    comments and literals do not count."""
    start = text.index(head)
    mask = re.sub(r'/\*.*?\*/|//[^\n]*|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'',
                  lambda m: ' ' * len(m.group(0)), text[start:], flags=re.S)
    depth = 0
    for at, ch in enumerate(mask):
        if ch == '{':
            depth += 1
        elif ch == '}' and depth:
            depth -= 1
            if not depth:
                return text[start:start + at + 1]
    raise SystemExit('FAIL source: unclosed function ' + head)


def cut_block(fn):
    """The old path: the parameter writes go through mfc_channel_write."""
    at = fn.index(BLOCK_START)
    return fn[:at] + fn[at + fn[at:].index(BLOCK_END) + len(BLOCK_END):]


def move_block_first(fn):
    """The latch runs before the channel history counts the write. The value
    moves up with the latch, so this mutant compiles."""
    found = [l for l in fn.split('\n') if l.startswith('    uint32_t v = value._u32[0];')]
    if len(found) != 1:
        raise SystemExit('FAIL source: one declaration of the channel value')
    declare = found[0] + '\n'
    at = fn.index(BLOCK_START)
    end = at + fn[at:].index(BLOCK_END) + len(BLOCK_END)
    block, rest = fn[at:end], fn[:at] + fn[end:]
    rest = rest.replace(declare, '', 1)
    body = rest.index('{\n') + 2
    return rest[:body] + declare + block + rest[body:]


# Each changes spu_wrch_channel; the fixture must fail on every one.
MUTANTS = [
    ('lookup-kept', cut_block),
    ('tag-mask-dropped', lambda f: f.replace('ctx->mfc_tag = v & 0x1F;', 'ctx->mfc_tag = v;')),
    ('store-dropped', lambda f: f.replace(
        'case MFC_Size:      ctx->mfc_size = v;       return;', 'case MFC_Size:      return;')),
    ('command-latched', lambda f: f.replace(
        '    case MFC_WrTagMask: ctx->mfc_tag_mask = v;   return;\n    default: break;',
        '    case MFC_WrTagMask: ctx->mfc_tag_mask = v;   return;\n    case MFC_Cmd:       return;\n    default: break;')),
    ('history-skipped', move_block_first),
]


def source_checks(fn, dma):
    for channel, field in PARAMETERS:
        latch = re.search(r'case ' + channel + r':\n\s+spu->' + field + r' = ([^;]+);', dma)
        if not latch:
            raise SystemExit('FAIL source: mfc_channel_write has no store for ' + channel)
        store = 'ctx->' + field + ' = ' + latch.group(1).replace('value', 'v') + ';'
        if fn.count('case ' + channel + ':') != 1 or store not in fn:
            raise SystemExit('FAIL source: the channel write does not latch ' + channel +
                             ' as mfc_channel_write does (' + store + ')')
    if fn.count(BLOCK_START) != 1 or fn[fn.index(BLOCK_START):].count(BLOCK_END) != 1:
        raise SystemExit('FAIL source: the latch block is not one block')
    if not fn.index('[chw]') < fn.index(BLOCK_START) < fn.index('if (channel_is_mfc(channel)) {'):
        raise SystemExit('FAIL source: the latch block must follow the channel history and '
                         'precede the engine path')


def first_errors(text):
    """The first compiler errors, or the last lines of a link failure."""
    lines = [l for l in text.splitlines() if l.strip()]
    hits = [l for l in lines if 'error' in l or 'undefined' in l or 'referenced' in l]
    return '\n'.join(l[:300] for l in (hits[:8] if len(hits) > 1 else lines[-10:]))

def build_run(out, name, production, tool):
    """Build and run one variant in its own folder. The state is 'pass',
    'fail' (the fixture reports a failed case) or 'build' (the variant does
    not compile or link)."""
    d = out / name
    d.mkdir()
    env = tool[0]
    src, exe = d / 'check.c', d / ('check.exe' if os.name == 'nt' else 'check')
    src.write_text(FIXTURE.read_text(encoding='utf-8').replace('@PRODUCTION@', production),
                   encoding='utf-8')
    build = run(command(tool, (INCLUDE, SPU, PLATFORM), src, exe), env=env, timeout=180)
    (d / 'build.log').write_text(build.stdout + build.stderr, encoding='utf-8')
    if build.returncode:
        return 'build', 'build failed: ' + first_errors(build.stderr + build.stdout)
    clean = {k: v for k, v in env.items() if not k.startswith('SPU_')}
    plain = run([str(exe)], env=clean)
    hist = run([str(exe), '--hist'], env={**clean, 'SPU_CHHIST': '6'})
    (d / 'check.log').write_text(plain.stdout + plain.stderr + hist.stdout + hist.stderr,
                                 encoding='utf-8')
    fails = [l for l in plain.stderr.splitlines() if l.startswith('FAIL')]
    if plain.returncode:
        fails.append('exit ' + str(plain.returncode))
    # SPU_CHHIST=6 prints the history at the sixth write.
    lines = [' '.join(l.split()) for l in hist.stderr.splitlines() if l.startswith('   wrch ch')]
    if sorted(lines) != sorted(HISTORY):
        fails.append('channel history: ' + repr(lines))
    return ('pass' if not fails else 'fail'), '; '.join(fails) or plain.stdout[-200:]


def main():
    tool = toolchain()
    channels, dma = read(SPU / 'spu_channels.c'), read(SPU / 'spu_dma.h')
    head, fast, wrch = (function(channels, h) for h in HEADS)
    source_checks(wrch, dma)
    print('PASS source: six latches equal mfc_channel_write, after the history, before the engine')
    out = ROOT / 'temp/checks' / ('spu-wrch-registers-' + datetime.datetime.now(
        datetime.timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ'))
    out.mkdir(parents=True)
    ok, rows = True, []
    state, text = build_run(out, 'current', head + '\n\n' + fast + '\n\n' + wrch, tool)
    ok = state == 'pass'
    print(state.upper() + ' current: ' + text[:700])
    rows.append(dict(variant='current', state=state, reason=text[:600]))
    for name, mutate in MUTANTS:
        changed = mutate(wrch)
        if changed == wrch:
            print(f'FAIL mutant {name}: anchor not found')
            rows.append(dict(variant=name, state='anchor', reason='not found'))
            ok = False
            continue
        # A mutant is rejected when the fixture fails, not when it does not compile.
        state, text = build_run(out, name, head + '\n\n' + fast + '\n\n' + changed, tool)
        caught = state == 'fail'
        print(f"{'mutant' if caught else 'FAIL mutant'} {name} "
              f"{'caught' if caught else state}: {text[:300]}")
        rows.append(dict(variant=name, state=state, reason=text[:600]))
        ok = ok and caught
    (out / 'result.json').write_text(json.dumps(dict(game_inputs=False, results=rows,
        sha256={str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in
                (FIXTURE, SPU / 'spu_channels.c', SPU / 'spu_dma.h')}), indent=2))
    print('Evidence:', out)
    if not ok:
        raise SystemExit(1)
    print('PASS: MFC register writes and', len(MUTANTS), 'mutants rejected')


if __name__ == '__main__':
    main()
