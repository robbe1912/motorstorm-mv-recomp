#!/usr/bin/env python3
"""Gate of the SPU lane timing option (SPU_INTERP_STATS): one cached word.

1. Audits the production spu_drain.c. The option is a plain static word, not
   a thread-local variable. Only lt_enabled reads the environment. The drain
   body has one dispatch site, LT_DISPATCH. The timed entry of the drain body
   and the interrupt path test lt_enabled. The fast return of spu_drain_call
   tests lt_off: one load of the word. A word of 0 makes lt_off read the
   option on that call.
2. Compiles scripts/fixtures/spu_lane_time_gate.c with the production texts of
   the word, of lt_enabled, of lt_off and of the LT_DISPATCH macro, and with
   the production word accessors of spu_native_owned.h. For the option unset,
   0 and 1 the fixture holds:
   - lt_enabled reads the environment one time, on the first call, stores the
     word, and gives the option value on each call;
   - lt_off reads the option on its first call, and gives the opposite of the
     option value on each call;
   - with the option off, 1000 dispatches call the lifted function directly
     and never enter lt_dispatch; with the option on, each dispatch enters it.
3. --mutants builds one mutant of the production text for each rule. A mutant
   is rejected when the audit names it, or when the build succeeds and the
   fixture then fails.
No game input; no performance claim.
"""
import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

root = Path(__file__).resolve().parents[1]
sdk = root / 'vendor/ps3recomp'
if os.name == 'nt':
    sys.path.insert(0, str(root / 'scripts'))
    from project import build_environment
    os.environ.update(build_environment())

DRAIN = 'runtime/spu/spu_drain.c'
GATE = 'runtime/spu/spu_native_owned.h'
FILES = [DRAIN, GATE]
FIXTURE = root / 'scripts/fixtures/spu_lane_time_gate.c'
OPTION = 'SPU_INTERP_STATS'
WORD = 'static int s_lt_on;\n'
WORD_LOAD = 'static inline int spu_owned_word_load(const int* word) {'
WORD_STORE = 'static inline void spu_owned_word_store(int* word, int value) {'
LT_ENABLED = 'static int lt_enabled(void)\n{'
LT_OFF = 'static inline int lt_off(void)\n{'
OFF_RETURN = '    return __builtin_expect(word == 1, 1) ? 1 : word ? 0 : !lt_enabled();\n'
WORD_USE = 'spu_owned_word_load(&s_lt_on)'
LT_DISPATCH = 'static void lt_dispatch(spu_context* ctx, void (*fn)(spu_context*))\n{'
LT_PLAIN = '    if (!lt_enabled()) { fn(ctx); return; }\n'
BODY_IMPL = 'static void spu_drain_call_scoped_body_impl(spu_context* ctx, uint32_t return_pc)\n{'
BODY_ENTRY = 'static void spu_drain_call_scoped_body(spu_context* ctx, uint32_t return_pc)\n{'
ENTRY_TEST = '    if (!lt_enabled()) { spu_drain_call_scoped_body_impl(ctx, return_pc); return; }\n'
DRAIN_CALL = 'void spu_drain_call(spu_context* ctx, uint32_t return_pc) {'
FAST_RETURN = '            && lt_off()\n'
SITE = '            LT_DISPATCH(ctx, fn);\n'
IRQ = '                        if (lt_enabled()) {\n'
MACRO = ('#define LT_DISPATCH(ctx, fn) do { \\\n'
         '    if (__builtin_expect(spu_owned_word_load(&s_lt_on) == 1, 1)) (fn)(ctx); \\\n'
         '    else lt_dispatch(ctx, fn); } while (0)\n')
READ_FIRST = ('static int lt_enabled(void)\n{\n'
              '    int word = spu_owned_word_load(&s_lt_on);\n    if (!word) {\n')
VALUE = '        word = (e && atoi(e) != 0) + 1;\n'
READ_LAST = ('        spu_owned_word_store(&s_lt_on, word);\n'
             '    }\n'
             '    return word - 1;\n}')
RUNS = [('unset', None), ('off', '0'), ('on', '1')]
MUTANTS = {
    # The option is read on more than one call.
    'env-read-each-call': [(DRAIN, READ_FIRST, READ_FIRST.replace('if (!word) {', 'if (!word || 1) {'))],
    'word-not-stored': [(DRAIN, '        spu_owned_word_store(&s_lt_on, word);\n', '')],
    'value-without-offset': [(DRAIN, VALUE, '        word = (e && atoi(e) != 0);\n')],
    # The option value is wrong.
    'word-value-returned': [(DRAIN, READ_LAST, '    }\n    return word;\n}')],
    # The dispatch site does not follow the word.
    'dispatch-site-always-timed': [(DRAIN, MACRO, '#define LT_DISPATCH(ctx, fn) do { \\\n    lt_dispatch(ctx, fn); } while (0)\n')],
    'dispatch-site-tests-on-value': [(DRAIN, MACRO, MACRO.replace('&s_lt_on) == 1', '&s_lt_on) == 2'))],
    # A path that does not follow the word.
    'fast-return-ignores-word': [(DRAIN, FAST_RETURN, '            && 1\n')],
    'fast-return-takes-unread-word': [(DRAIN, OFF_RETURN, '    return word != 2;\n')],
    'thread-local-again': [(DRAIN, WORD, WORD + 'static SPU_THREAD_LOCAL int lt_on = -1;\n')],
    'interrupt-snapshot-dropped': [(DRAIN, IRQ + '                            /* The abandoned frames count as one dispatch of this body. */\n',
                                   IRQ.replace('lt_enabled()', '0') + '                            /* The abandoned frames count as one dispatch of this body. */\n')],
    'plain-entry-line-dropped': [(DRAIN, LT_PLAIN, '')],
    'option-read-outside-lt-enabled': [(DRAIN, '    if (!lt_enabled()) return;\n',
                                       '    if (getenv("SPU_INTERP_STATS")) return;\n    if (!lt_enabled()) return;\n')],
}


def block(text, signature):
    """The text from a function signature to its closing brace."""
    start = text.find(signature)
    if start < 0:
        return None
    opening = text.index('{', start)
    clean = re.sub(r'/\*[\s\S]*?\*/|//[^\n]*|"(?:\\.|[^"\\])*"',
                   lambda m: ' ' * len(m.group(0)), text)
    depth, i = 1, opening + 1
    while depth and i < len(clean):
        depth += (clean[i] == '{') - (clean[i] == '}')
        i += 1
    return text[start:i]


def macro(drain):
    """The #define LT_DISPATCH of the Windows branch, with its continuation lines."""
    lines = drain.splitlines(keepends=True)
    for i, line in enumerate(lines):
        if line.startswith('#define LT_DISPATCH(ctx, fn) do {'):
            end = i
            while lines[end].endswith('\\\n'):
                end += 1
            return ''.join(lines[i:end + 1])
    return None


def audit(sources):
    bad = []
    drain, gate = sources[DRAIN], sources[GATE]
    if re.search(r'\blt_on\b', drain):
        bad.append(DRAIN + ': the option is a thread-local variable')
    if drain.count(WORD) != 1:
        bad.append(DRAIN + ': the word of the option is not one static int')
    for signature in (WORD_LOAD, WORD_STORE):
        if gate.count(signature) != 1 or block(gate, signature) is None:
            bad.append(GATE + ': the word accessor changed: ' + signature)
    reads = block(drain, LT_ENABLED)
    if reads is None:
        bad.append(DRAIN + ': lt_enabled is not found')
    name = 'getenv("' + OPTION + '")'
    if drain.count(name) != 1 or reads is None or name not in reads:
        bad.append(DRAIN + ': the option is read outside lt_enabled, or more than one time in its text')
    if macro(drain) is None or drain.count('#define LT_DISPATCH(ctx, fn) (fn)(ctx)') != 1:
        bad.append(DRAIN + ': the dispatch macro LT_DISPATCH is not defined for each platform')
    body = block(drain, BODY_IMPL)
    if body is None or body.count(SITE) != 1 or re.search(r'(?<![A-Za-z_])lt_dispatch\(', body):
        bad.append(DRAIN + ': the drain body has one dispatch site, LT_DISPATCH')
    entry = block(drain, BODY_ENTRY)
    if entry is None or ENTRY_TEST not in entry:
        bad.append(DRAIN + ': the timed entry of the drain body does not test lt_enabled')
    call = block(drain, DRAIN_CALL)
    off = block(drain, LT_OFF)
    if off is None or off.count(WORD_USE) != 1:
        bad.append(DRAIN + ': lt_off does not load the option word one time')
    if call is None or call.count(FAST_RETURN) != 1:
        bad.append(DRAIN + ': the fast return of spu_drain_call does not test lt_off')
    timed = block(drain, LT_DISPATCH)
    if timed is None or timed.count(LT_PLAIN) != 1 or timed.index(LT_PLAIN) > timed.index('if (!lt_hz) lt_init();'):
        bad.append(DRAIN + ': lt_dispatch does not run a dispatch plain when the option is off')
    if drain.count(IRQ) != 2:
        bad.append(DRAIN + ': the interrupt path of the drain body reads lt_enabled two times')
    return bad


def production(sources):
    """The production texts that the fixture compiles."""
    drain, gate = sources[DRAIN], sources[GATE]
    word = re.search(r'/\* The option ' + OPTION + r' is read one time for the process\.[\s\S]*?\n' + re.escape(WORD), drain)
    parts = [block(gate, WORD_LOAD), block(gate, WORD_STORE), None if word is None else word.group(0),
             block(drain, LT_ENABLED), block(drain, LT_OFF), macro(drain)]
    if any(part is None for part in parts):
        raise SystemExit('the production texts of the option word are not found')
    return '\n'.join(part.rstrip('\n') + '\n' for part in parts)


def stage(out, label, sources):
    d = out / label
    d.mkdir()
    text = FIXTURE.read_text(encoding='utf-8')
    assert text.count('/* PRODUCTION */') == 1
    (d / 'fixture.c').write_text(text.replace('/* PRODUCTION */', production(sources)), encoding='utf-8', newline='\n')
    return d


def build(d):
    exe = d / ('fixture.exe' if os.name == 'nt' else 'fixture')
    if os.name == 'nt':
        compiler = os.environ.get('MV_CLANG') or shutil.which('clang-cl')
        if not compiler:
            raise SystemExit('clang-cl plus the Visual Studio developer environment is required')
        command = [compiler, '/nologo', '/TC', '/std:c17', '/O2', '/UNDEBUG', '/Fo' + str(d) + os.sep,
                   '/Fe' + str(exe), str(d / 'fixture.c')]
    else:
        compiler = os.environ.get('CC') or shutil.which('cc')
        if not compiler:
            raise SystemExit('C compiler required')
        command = [compiler, '-std=gnu17', '-O2', '-UNDEBUG', str(d / 'fixture.c'), '-o', str(exe)]
    result = subprocess.run(command, capture_output=True, text=True, timeout=300)
    log = result.stdout + result.stderr
    (d / 'build.log').write_text(log, encoding='utf-8')
    return exe, result.returncode, log


def run(exe, mode, option):
    env = {k: v for k, v in os.environ.items() if not k.startswith('SPU_')}
    if option is not None:
        env[OPTION] = option
    result = subprocess.run([str(exe), mode], capture_output=True, text=True, timeout=300, env=env)
    lines = (result.stdout + result.stderr).splitlines()
    return dict(mode=mode, option=option, returncode=result.returncode,
                fail=[line for line in lines if line.startswith('FAIL')][:2],
                passed=[line for line in lines if line.startswith('PASS')][:1])


def runs_of(exe):
    return [run(exe, mode, option) for mode in ('first', 'dispatch', 'fast') for _, option in RUNS]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--mutants', action='store_true',
                        help='also build one mutant of the production text per rule and require that it is rejected')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ')
    out = (args.output or root / 'temp/checks' / ('spu-lane-time-gate-' + stamp)).resolve()
    out.mkdir(parents=True, exist_ok=False)
    sources = {name: (sdk / name).read_text(encoding='utf-8') for name in FILES}
    report = dict(game_inputs=False, fixture_sha256=hashlib.sha256(FIXTURE.read_bytes()).hexdigest(),
                  sources={name: hashlib.sha256((sdk / name).read_bytes()).hexdigest() for name in FILES})
    ok = True
    bad = audit(sources)
    report['audit'] = bad
    print('audit: ' + ('the lane timing option is one cached word' if not bad else 'FAIL ' + '; '.join(bad)))
    ok &= not bad
    exe, code, log = build(stage(out, 'production', sources))
    report['production'] = dict(build=code)
    if code:
        print('production: BUILD FAILED\n' + '\n'.join(x for x in log.splitlines() if 'error' in x.lower())[-1500:])
        ok = False
    else:
        report['production']['runs'] = runs = runs_of(exe)
        for rec in runs:
            name = 'production option=' + (rec['option'] or 'unset') + ' mode=' + rec['mode'] + ': '
            print(name + (' '.join(rec['passed']) if rec['returncode'] == 0 else 'FAIL ' + ' | '.join(rec['fail'])))
            ok &= rec['returncode'] == 0
    if args.mutants:
        report['mutants'] = {}
        for name, patches in MUTANTS.items():
            changed = dict(sources)
            try:
                for target, old, new in patches:
                    assert changed[target].count(old) == 1, (target, old)
                    changed[target] = changed[target].replace(old, new)
            except AssertionError as error:
                report['mutants'][name] = dict(killed=False, by='patch', error=str(error)[:300])
                print(f'mutant {name}: PATCH TEXT NOT UNIQUE: {str(error)[:200]}')
                ok = False
                continue
            named = audit(changed)
            if named:
                report['mutants'][name] = dict(killed=True, by='audit', problems=named)
                print(f'mutant {name}: rejected by the audit: {named[0]}')
                continue
            exe, code, log = build(stage(out, 'mutant-' + name, changed))
            if code:
                report['mutants'][name] = dict(killed=False, by='build', log=log[-1500:])
                print(f'mutant {name}: BUILD FAILED')
                print('\n'.join(x for x in log.splitlines() if 'error' in x.lower())[-800:])
                ok = False
                continue
            runs = runs_of(exe)
            killed = any(rec['returncode'] != 0 for rec in runs)
            report['mutants'][name] = dict(killed=killed, by='fixture' if killed else None, runs=runs)
            print(f'mutant {name}: ' + ('rejected by the fixture' if killed else 'SURVIVED') +
                  ' ' + ' | '.join(line for rec in runs if rec['returncode'] != 0 for line in rec['fail']))
            ok &= killed
    report['status'] = 'PASS' if ok else 'FAIL'
    (out / 'result.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(report['status'] + ' spu_lane_time_gate ' + str(out))
    return 0 if ok else 1


if __name__ == '__main__':
    raise SystemExit(main())
