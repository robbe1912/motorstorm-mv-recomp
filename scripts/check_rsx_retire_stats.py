"""Game-free checks for RSX_RETIRE_STATS=1 (rsx_retire_stats.h).

1. Compiles the production submit decision with the production header into an
   authored fixture and runs it with RSX_RETIRE_STATS unset, "0", "true" and
   "1": the production bodies of submit_record_capacity,
   submit_record_capacity_full, cpu_surface_flush_recorded and
   ensure_draw_record_capacity (rsx_d3d12_backend.c) and
   cpu_surface_snapshot_boundary (rsx_cpu_surface.inc), through the
   production rsx_record_batch_room. Asserts: unset and other values never
   count and never print; each path increments exactly one counter by one
   and every submission has exactly one count; the checks keep their order;
   the value is fixed at init; one line per window of 300 submissions with
   the window counts and the run count, in an exact format; the counters
   reset after the line. Source and header mutants must fail.
2. Audits the sources: the off path of each hook is one flag compare; no
   clock, allocation, file or raw getenv in the submit decision; one
   rsx_env_once lookup, in init; init called once, from the backend init;
   every render_frame call site outside submit_record_capacity is counted
   once with its reason; every submit_record_capacity call is counted once
   before it.
3. Launcher: scripts/run.py clears an inherited RSX_RETIRE_STATS and the
   launch record names a --rsx-switch value.
No game input; no performance claim."""
import datetime
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
VIDEO = ROOT / 'vendor/ps3recomp/libs/video'
BACKEND = VIDEO / 'rsx_d3d12_backend.c'
SURFACE = VIDEO / 'rsx_cpu_surface.inc'
HEADER = VIDEO / 'rsx_retire_stats.h'
FIXTURE = ROOT / 'scripts/fixtures/rsx_retire_stats.c.in'

# Submit decision functions: the production bodies the fixture compiles.
DECISION = ['static void submit_record_capacity(', 'static void submit_record_capacity_full(',
            'static void cpu_surface_flush_recorded(', 'static void ensure_draw_record_capacity(']
BOUNDARY = 'static int cpu_surface_snapshot_boundary('
# Functions that call render_frame, and the reason line that must precede it.
# submit_record_capacity is the shared path: its callers count.
PRESENT_SITES = {'static void d3d12_present(': 'RSX_RETIRE_PRESENT',
                 'static void d3d12_clear(': 'RSX_RETIRE_FRAME_END',
                 'void rsx_d3d12_backend_present(': 'RSX_RETIRE_PRESENT'}
COUNT = 'rsx_retire_stats_submit('
RENDER = re.compile(r'(?m)^[ \t]*render_frame\(\);[ \t]*$')
OFF_PATHS = [r'QueryPerformanceCounter', r'GetTickCount', r'\bclock\s*\(', r'\btime\s*\(', r'perf_now\(',
             r'\bmalloc\s*\(', r'\bcalloc\s*\(', r'\brealloc\s*\(', r'\bfopen\s*\(', r'getenv\(']
MODES = [('off', None), ('zero', '0'), ('word', 'true'), ('on', '1')]
LINE = '[RETIRE] frames=300 cap=%d submitcap=%d read=%d eager=%d present=%d frameend=%d total=%d contexts=1'
WINDOWS = [(1, 1, 4, 1, 293, 0, 300), (0, 0, 0, 0, 300, 0, 600)]   # cap, submitcap, read, eager, present, frameend, total
ANNOUNCE = '[D3D12] RSX_RETIRE_STATS=1: submission reasons every 300 frames'

# (part, old, new): mutants of the compiled fixture, each built and run with
# the switch unset and with "1".
MUTANTS = {
    'merge-read-eager': ('backend',
                         '    if (cpu_surface_flush_wanted(at_pump)) reason = RSX_RETIRE_READ;\n'
                         '    else if (cpu_surface_eager_wanted(at_pump)) reason = RSX_RETIRE_EAGER;\n',
                         '    if (cpu_surface_flush_wanted(at_pump) || cpu_surface_eager_wanted(at_pump)) reason = RSX_RETIRE_READ;\n'),
    'merge-cap-submitcap': ('backend', 'rsx_retire_stats_submit(RSX_RETIRE_SUBMITCAP);\n',
                            'rsx_retire_stats_submit(RSX_RETIRE_CAP);\n'),
    'snapshot-counts-eager': ('surface',
                              'rsx_retire_stats_submit(RSX_RETIRE_READ);   /* a snapshot is a queued CPU read */\n',
                              'rsx_retire_stats_submit(RSX_RETIRE_EAGER);\n'),
    'shared-submit-counts': ('backend', 'record_batch_retire(); }\n    int saved',
                             'record_batch_retire(); }\n    rsx_retire_stats_submit(RSX_RETIRE_CAP);\n    int saved'),
    'full-record-uncounted': ('backend', '    rsx_retire_stats_submit(RSX_RETIRE_CAP);\n', ''),
    'room-skips-counting-submit': ('backend', 'NULL, submit_record_capacity_full)', 'NULL, submit_record_capacity)'),
    'unconditional-count': ('header', '    if (s_retire_stats) s_retire_reasons[reason]++;\n',
                            '    s_retire_reasons[reason]++;\n'),
    'env-reread-per-submit': ('header', '    if (s_retire_stats) s_retire_reasons[reason]++;\n',
                              '    if (s_retire_stats || getenv("RSX_RETIRE_STATS")) s_retire_reasons[reason]++;\n'),
    'report-window-301': ('header', 'if (++s_retire_frames % RSX_RETIRE_STATS_FRAMES) return;',
                          'if (++s_retire_frames % (RSX_RETIRE_STATS_FRAMES + 1u)) return;'),
    'line-swaps-read-eager': ('header',
                              '            r[RSX_RETIRE_CAP], r[RSX_RETIRE_SUBMITCAP], r[RSX_RETIRE_READ],\n'
                              '            r[RSX_RETIRE_EAGER], r[RSX_RETIRE_PRESENT], r[RSX_RETIRE_FRAME_END], s_retire_frames);',
                              '            r[RSX_RETIRE_CAP], r[RSX_RETIRE_SUBMITCAP], r[RSX_RETIRE_EAGER],\n'
                              '            r[RSX_RETIRE_READ], r[RSX_RETIRE_PRESENT], r[RSX_RETIRE_FRAME_END], s_retire_frames);'),
    'window-not-reset': ('header', '    memset(s_retire_reasons, 0, sizeof s_retire_reasons);\n', ''),
    'frames-run-count': ('header',
                         '            r[RSX_RETIRE_CAP] + r[RSX_RETIRE_SUBMITCAP] + r[RSX_RETIRE_READ] + r[RSX_RETIRE_EAGER] +\n'
                         '            r[RSX_RETIRE_PRESENT] + r[RSX_RETIRE_FRAME_END],\n',
                         '            s_retire_frames,\n'),
}
# Mutants of lines the fixture does not compile: the audit must reject them.
AUDIT_MUTANTS = {
    'merge-present-frameend': ('backend', '        rsx_retire_stats_submit(RSX_RETIRE_FRAME_END);\n',
                               '        rsx_retire_stats_submit(RSX_RETIRE_PRESENT);\n'),
    'ticker-present-uncounted': ('backend',
                                 '        s_present_this_frame = has_display;\n        rsx_retire_stats_submit(RSX_RETIRE_PRESENT);\n',
                                 '        s_present_this_frame = has_display;\n'),
    'present-counted-twice': ('backend',
                              '    if (s_d3d.initialized && flip_has_display) {\n'
                              '        rsx_retire_stats_submit(RSX_RETIRE_PRESENT);\n        render_frame();',
                              '    if (s_d3d.initialized && flip_has_display) {\n'
                              '        rsx_retire_stats_submit(RSX_RETIRE_PRESENT);\n'
                              '        rsx_retire_stats_submit(RSX_RETIRE_PRESENT);\n        render_frame();'),
    'raw-getenv': ('header', 'rsx_env_once("RSX_RETIRE_STATS")', 'getenv("RSX_RETIRE_STATS")'),
    # rsx_env_once caches an unset value as NULL, so a per-submit lookup reads
    # the same flag value; only the audit sees the lookup in the hook.
    'env-once-per-submit': ('header', 'if (s_retire_stats) s_retire_reasons[reason]++;',
                            'if (rsx_env_once("RSX_RETIRE_STATS")) s_retire_reasons[reason]++;'),
    'init-in-draw-path': ('backend', '    cpu_surface_flush_recorded(0);\n',
                          '    cpu_surface_flush_recorded(0); rsx_retire_stats_init();\n'),
    'clock-in-submit-decision': ('backend', '    int reason = 0;\n',
                                 '    int reason = 0; (void)GetTickCount64();\n'),
}


def function(text, signature):
    start = text.index(signature)
    opening = text.index('{', start)
    clean = re.sub(r"/\*[\s\S]*?\*/|//[^\n]*|\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'", lambda m: ' ' * len(m[0]), text)
    depth, i = 1, opening + 1
    while depth:
        depth += (clean[i] == '{') - (clean[i] == '}')
        i += 1
    return text[start:i]


def statement(lines, index):
    """The nearest line above `index` that is not blank or a comment, without
    a trailing comment, and its line number."""
    k = index - 1
    while k >= 0 and (not lines[k].strip() or lines[k].lstrip().startswith(('/*', '*', '//'))):
        k -= 1
    text = re.sub(r'\s*/\*.*\*/\s*$', '', lines[k]).strip() if k >= 0 else ''
    return text, k


def one_count(lines, index, *reasons):
    """The statement above `index` is one count of one of `reasons`, and the
    statement above that count is not a second count."""
    text, k = statement(lines, index)
    if text not in [f'{COUNT}{reason});' for reason in reasons]:
        return False
    above, _ = statement(lines, k)
    return not above.startswith(COUNT)


def audit(backend, surface, header):
    """Structural contract of the counters; returns the violations."""
    bad = []
    init = function(header, 'static void rsx_retire_stats_init(')
    submit = re.sub(r'\s+', '', function(header, 'static void rsx_retire_stats_submit('))
    frame_end = re.sub(r'\s+', '', function(header, 'static void rsx_retire_stats_frame_end('))
    if submit != 'staticvoidrsx_retire_stats_submit(intreason){if(s_retire_stats)s_retire_reasons[reason]++;}':
        bad.append('rsx_retire_stats_submit: the off path is one compare of s_retire_stats around the increment')
    if not frame_end.startswith('staticvoidrsx_retire_stats_frame_end(void){if(!s_retire_stats)return;'):
        bad.append('rsx_retire_stats_frame_end: the flag check is the first statement')
    if header.count('rsx_env_once(') != 1 or 'rsx_env_once("RSX_RETIRE_STATS")' not in init:
        bad.append('rsx_retire_stats.h: RSX_RETIRE_STATS is read through one rsx_env_once lookup, in init')
    for pattern in OFF_PATHS:
        if re.search(pattern, header):
            bad.append(f'rsx_retire_stats.h: {pattern} in the counter header')
    if 'static int s_retire_stats;' not in header or 's_retire_stats =' not in init:
        bad.append('rsx_retire_stats.h: s_retire_stats is a plain static set by init only')
    if backend.count('rsx_retire_stats_init();') != 1 or 'rsx_retire_stats_init();' not in function(backend, 'rsx_d3d12_backend_init('):
        bad.append('rsx_retire_stats_init: called once, from rsx_d3d12_backend_init')
    if backend.count('#include "rsx_retire_stats.h"') != 1:
        bad.append('rsx_d3d12_backend.c: includes rsx_retire_stats.h once')
    bodies = {name: function(backend, name) for name in DECISION}
    bodies[BOUNDARY] = function(surface, BOUNDARY)
    for name, body in bodies.items():
        for pattern in OFF_PATHS:
            if re.search(pattern, body):
                bad.append(f'{name}: {pattern} in the submit decision')
        if 'rsx_retire_stats_init(' in body or 'rsx_env_once(' in body:
            bad.append(f'{name}: RSX_RETIRE_STATS is parsed in the submit decision')
    # Every submission goes through render_frame. The shared path is counted by
    # its callers; each other call site counts its own reason, once.
    if len(RENDER.findall(backend)) != 1 + len(PRESENT_SITES):
        bad.append(f'rsx_d3d12_backend.c: {len(RENDER.findall(backend))} render_frame call sites')
    if COUNT in bodies[DECISION[0]]:
        bad.append('submit_record_capacity: the shared path must not count')
    for signature, reason in PRESENT_SITES.items():
        lines = function(backend, signature).split('\n')
        sites = [i for i, line in enumerate(lines) if RENDER.match(line)]
        if len(sites) != 1:
            bad.append(f'{signature}: one render_frame call')
        elif not one_count(lines, sites[0], reason):
            bad.append(f'{signature}: render_frame must follow one {COUNT}{reason});')
    # Every submit_record_capacity call is preceded by exactly one count; the
    # full-record trampoline counts, then calls the shared path.
    expected = {DECISION[0]: 0, DECISION[1]: 1, DECISION[2]: 1, DECISION[3]: 1, BOUNDARY: 1}
    calls = {name: body.replace(name, '', 1).count('submit_record_capacity(') for name, body in bodies.items()}
    if calls != expected:
        bad.append(f'submit_record_capacity calls: {calls}')
    for name, body in bodies.items():
        lines = body.split('\n')
        for i, line in enumerate(lines):
            if i and 'submit_record_capacity(' in line and name != DECISION[1]:
                if not one_count(lines, i, 'reason', 'RSX_RETIRE_SUBMITCAP', 'RSX_RETIRE_READ'):
                    bad.append(f'{name}: submit_record_capacity must follow one count')
    if f'{COUNT}RSX_RETIRE_CAP);\n    submit_record_capacity(context, present);' not in bodies[DECISION[1]]:
        bad.append('submit_record_capacity_full: counts RSX_RETIRE_CAP, then submits')
    # The record room ends below the constant slots of the joined draws of the
    # native pass (issue 333); it submits through the shared path.
    room = re.search(r'rsx_record_batch_room\(&s_d3d\.draw_count, record_limit, NULL, (\w+)\)', bodies[DECISION[3]])
    if not room or room.group(1) != 'submit_record_capacity_full':
        bad.append('ensure_draw_record_capacity: the record room submits through submit_record_capacity_full')
    elif 'const u32 record_limit = MAX_DRAWS - s_join_slots;' not in bodies[DECISION[3]]:
        bad.append('ensure_draw_record_capacity: the record room ends below the constant slots of the joined draws')
    return bad


def compile_c(source, exe, cwd):
    env = os.environ.copy()
    if os.name == 'nt':
        sys.path.insert(0, str(ROOT / 'scripts'))
        from project import build_environment
        env = build_environment()
        command = [env['MV_CLANG'], '/nologo', '/std:c17', '/I' + str(VIDEO), str(source),
                   '/Fe' + str(exe), '/Fo' + str(cwd) + os.sep]
    else:
        command = [env.get('CC', 'cc'), '-std=c11', '-Wall', '-Wextra', '-Wno-unused-function', '-Werror',
                   '-I' + str(VIDEO), str(source), '-o', str(exe)]
    return subprocess.run(command, cwd=cwd, env=env, capture_output=True, text=True, timeout=120)


def run_fixture(out, label, backend, surface, header, mode):
    """Build the fixture once and run it with one switch value."""
    d = out / label
    d.mkdir()
    text = FIXTURE.read_text(encoding='utf-8')
    text = text.replace('@FUNCTIONS@', '\n'.join(function(backend, name) for name in DECISION))
    text = text.replace('@BOUNDARY@', function(surface, BOUNDARY))
    assert '@FUNCTIONS@' not in text and '@BOUNDARY@' not in text
    (d / 'fixture.c').write_text(text, encoding='utf-8', newline='\n')
    (d / 'rsx_retire_stats.h').write_text(header, encoding='utf-8', newline='\n')
    exe = d / ('check.exe' if os.name == 'nt' else 'check')
    build = compile_c(d / 'fixture.c', exe, d)
    if build.returncode:
        errors = [line for line in (build.stdout + build.stderr).splitlines()
                  if 'error:' in line or 'error LNK' in line or 'fatal' in line]
        return dict(build=build.returncode, log='\n'.join(errors)[:2500])
    env = {k: v for k, v in os.environ.items() if k != 'RSX_RETIRE_STATS'}
    if mode[1] is not None:
        env['RSX_RETIRE_STATS'] = mode[1]
    r = subprocess.run([str(exe), mode[0]], env=env, capture_output=True, text=True, timeout=120)
    return dict(build=0, returncode=r.returncode, stdout=r.stdout.strip(), stderr=r.stderr.strip())


def passed(rec, mode):
    """The fixture passed with exactly the expected output."""
    if rec.get('build') or rec.get('returncode'):
        return False
    out, err = rec['stdout'].splitlines(), rec['stderr'].splitlines()
    if not out or not out[0].startswith(f'PASS {mode[0]}: '):
        return False
    return err == ([ANNOUNCE] + [LINE % w for w in WINDOWS] if mode[0] == 'on' else [])


def launcher_tests():
    """The launcher harness of check_runtime_profile.py: process creation is
    intercepted, so no game runs."""
    import check_runtime_profile as profile

    class Launcher(unittest.TestCase):
        setUp = profile.ExecutionProfileTests.setUp
        cleanup_owned = profile.ExecutionProfileTests.cleanup_owned
        write_source = profile.ExecutionProfileTests.write_source
        save_record = profile.ExecutionProfileTests.save_record
        launch = profile.ExecutionProfileTests.launch

        def test_inherited_switch_is_cleared_and_not_recorded(self):
            with patch.dict(os.environ, {'RSX_RETIRE_STATS': '1'}):
                record, env = self.launch()
            self.assertNotIn('RSX_RETIRE_STATS', env)
            self.assertNotIn('RSX_RETIRE_STATS', record['environment'])

        def test_rsx_switch_sets_and_records_the_switch(self):
            record, env = self.launch('--rsx-switch', 'RSX_RETIRE_STATS=1')
            self.assertEqual(env.get('RSX_RETIRE_STATS'), '1')
            self.assertEqual(record['environment'].get('RSX_RETIRE_STATS'), '1')

    suite = unittest.defaultTestLoader.loadTestsFromTestCase(Launcher)
    names = [test.id().split('.')[-1] for test in suite]
    log = io.StringIO()
    result = unittest.TextTestRunner(stream=log, verbosity=2).run(suite)
    return dict(tests=names,
                failed=[t.id() for t, _ in result.failures], errors=[t.id() for t, _ in result.errors],
                log=log.getvalue())


def main():
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ')
    out = ROOT / 'temp/checks' / ('rsx-retire-stats-' + stamp)
    out.mkdir(parents=True)
    sources = {'backend': BACKEND.read_text(encoding='utf-8'), 'surface': SURFACE.read_text(encoding='utf-8'),
               'header': HEADER.read_text(encoding='utf-8')}
    report: dict = dict(game_inputs=False,
                       source_sha256={name: hashlib.sha256(text.encode('utf-8')).hexdigest() for name, text in sources.items()})
    ok = True
    problems = audit(sources['backend'], sources['surface'], sources['header'])
    report['audit'] = problems
    print('audit: ' + ('no violation' if not problems else '; '.join(problems)))
    ok &= not problems
    report['production'] = {}
    for mode in MODES:
        rec = run_fixture(out, 'production-' + mode[0], **sources, mode=mode)
        report['production'][mode[0]] = rec
        good = passed(rec, mode)
        print(f'production RSX_RETIRE_STATS={mode[1]}: ' + ('PASS' if good else 'FAIL') + ' ' + (rec.get('stdout') or rec.get('log') or ''))
        if rec.get('stderr'):
            print('  ' + rec['stderr'].replace('\n', '\n  '))
        ok &= good
    report['mutants'] = {}
    for name, (part, old, new) in {**MUTANTS, **AUDIT_MUTANTS}.items():
        assert sources[part].count(old) == 1, (name, old)
        changed = dict(sources, **{part: sources[part].replace(old, new)})
        rec = dict(audit=audit(changed['backend'], changed['surface'], changed['header']))
        if name in AUDIT_MUTANTS:
            killed = bool(rec['audit'])
        else:
            runs = {m[0]: run_fixture(out, f'mutant-{name}-{m[0]}', **changed, mode=m) for m in (MODES[0], MODES[3])}
            rec['runs'] = runs
            killed = all(r.get('build') == 0 for r in runs.values()) and any(not passed(r, m) for m, r in zip((MODES[0], MODES[3]), runs.values()))
        report['mutants'][name] = dict(killed=killed, record=rec)
        print(f'mutant {name}: ' + ('killed' if killed else 'BUILD FAILED' if any(r.get('build') for r in rec.get('runs', {}).values()) else 'SURVIVED'))
        ok &= killed
    rec = launcher_tests()
    report['launcher'] = rec
    tests_ok = len(rec['tests']) == 2 and not rec['failed'] and not rec['errors']
    print('launcher: ' + ('PASS ' + ', '.join(rec['tests']) if tests_ok else 'FAIL ' + rec['log']))
    ok &= tests_ok
    (out / 'result.json').write_text(json.dumps(report, indent=2))
    print('PASS' if ok else 'FAIL', out)
    return 0 if ok else 1


if __name__ == '__main__':
    raise SystemExit(main())
