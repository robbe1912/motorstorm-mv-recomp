"""GCM_FLIP_LIMIT_RESERVE: finished frames wait for their turn on the screen.

Compiles the production parts of rsx_d3d12_backend.c and rsx_frame_reserve.h
with an authored swap chain, screen and clock (rsx_frame_reserve.c): which
refresh rates have a reserve, that the title gets ahead by the frames of the
switch and no further, that each present takes exactly one place, that the
window can move to another screen, and that nothing happens without the switch.
Each broken version must fail. Also checks the order of the calls in the
renderer. The hold of the frame clock is in check_flip_limit.py, the sync
interval of a present in check_rsx_vsync.py.
"""
import os
import subprocess
import tempfile
from pathlib import Path

from check_rsx_submit_draws import VIDEO, compile_c

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / 'scripts/fixtures/rsx_frame_reserve.c'
BACKEND = VIDEO / 'rsx_d3d12_backend.c'
SWITCH = 'GCM_FLIP_LIMIT_RESERVE'
FIRST = '/* GCM_FLIP_LIMIT_RESERVE: finished frames wait for their turn (rsx_frame_reserve.h).'
LAST = 'static void reserve_present(void)'
# state, value of the switch, the lines that the log must have; None: no line may say that the reserve is off
STATES = (
    ('rules', None, ()), ('turns', None, ()),
    ('ahead', '2', ('[FPSRESERVE] fps=30 refresh=90 interval=3 reserve=2', '[FPSRESERVE] frames=5 late=1')),
    ('balance', '2', ()),
    ('other_screens', '1', ('[FPSRESERVE] fps=30 refresh=144 interval=0 reserve=0', '[FPSRESERVE] fps=72 refresh=144 interval=2 reserve=1',
                            '[FPSRESERVE] fps=72 refresh=60 interval=0 reserve=0', '[FPSRESERVE] fps=60 refresh=60 interval=1 reserve=1',
                            '[FPSRESERVE] fps=60 refresh=0 interval=0 reserve=0', '[FPSRESERVE] fps=1 refresh=0 interval=0 reserve=0')),
    ('other_rates', '2', ('[FPSRESERVE] fps=30 refresh=90 interval=3 reserve=2',
                          '[FPSRESERVE] fps=30 refresh=60 interval=2 reserve=2',
                          '[FPSRESERVE] off: the screen shows the frames faster than its 60 Hz; the limit holds them',
                          '[FPSRESERVE] fps=60 refresh=60 interval=1 reserve=2',
                          '[FPSRESERVE] fps=30 refresh=90 interval=3 reserve=2',
                          '[FPSRESERVE] off: the screen shows the frames slower than its 90 Hz; the limit holds them',
                          '[FPSRESERVE] fps=60 refresh=120 interval=2 reserve=2',
                          '[FPSRESERVE] off: the screen shows the frames slower than its 120 Hz; the limit holds them',
                          '[FPSRESERVE] fps=60 refresh=120 interval=2 reserve=2',
                          '[FPSRESERVE] fps=30 refresh=90 interval=3 reserve=2')),
    ('true_rates', '1', None),
    ('broken', '2', ('[FPSRESERVE] fps=30 refresh=90 interval=3 reserve=2', '[FPSRESERVE] off: the wait for a place failed (0xFFFFFFFF, error 6); the limit holds the frames') * 2),
    ('stuck', '2', ('[FPSRESERVE] fps=30 refresh=90 interval=3 reserve=2', '[FPSRESERVE] no place in the queue within a second; the frame goes without one')),
    ('scaled', '2', ('[D3D12] GCM_FLIP_LIMIT_RESERVE does not work with RSX_GPU_SCALE; there is no reserve',)),
    ('off', None, ()), ('zero', '0', ()),
    ('rejected', '4', ('[D3D12] GCM_FLIP_LIMIT_RESERVE must be 0 to 3; there is no reserve',)),
    ('refused', '2', ('[D3D12] no reserve of frames: 0xFFFFFFFF',)),
)
# file, original, replacement, state that must fail
MUTANTS = {
    'a rate that is not a whole number': ('header', 'return off * 50u <= shown ? n : 0u;', '(void)off; return n;', 'rules'),
    'no tolerance for 59.94 Hz': ('header', 'off * 50u <= shown', '!off', 'rules'),
    'five refreshes': ('header', '#define RSX_RESERVE_INTERVALS 4u', '#define RSX_RESERVE_INTERVALS 5u', 'rules'),
    'four frames': ('header', '#define RSX_RESERVE_MOST 3u', '#define RSX_RESERVE_MOST 4u', 'rules'),
    'the turns do not wait': ('header', 't->turn_ns = first || now_ns > turn ? now_ns : turn;', 't->turn_ns = now_ns;', 'turns'),
    'a pause is late': ('header', ' || now_ns > turn + RSX_RESERVE_PAUSE_NS', '', 'turns'),
    'no tolerance for a turn': ('header', 'now_ns > turn + RSX_RESERVE_LATE_NS', 'now_ns > turn', 'turns'),
    'the latency of the driver': ('backend', 'SetMaximumFrameLatency(s_d3d.swap_chain, s_reserve.frames)', 'SetMaximumFrameLatency(s_d3d.swap_chain, 3)', 'ahead'),
    'a place for each question': ('backend', '    if (!s_reserve.place) {\n        const DWORD wait = WaitForSingleObject(s_reserve.ready, 0);', '    {\n        const DWORD wait = WaitForSingleObject(s_reserve.ready, 0);', 'ahead'),
    'a question that waits': ('backend', 'wait = WaitForSingleObject(s_reserve.ready, 0);', 'wait = WaitForSingleObject(s_reserve.ready, 100);', 'ahead'),
    'a place without a question': ('backend', '        s_reserve.place = wait == WAIT_OBJECT_0;', '        s_reserve.place = 1;', 'ahead'),
    'a present that keeps its place': ('backend', 's_reserve.place = s_reserve.held = 0;', 's_reserve.held = 0;', 'ahead'),
    'a present that takes no place': ('backend', 'wait = WaitForSingleObject(s_reserve.ready, 1000);', 'wait = WAIT_OBJECT_0;', 'balance'),
    'a present that does not wait': ('backend', 'WaitForSingleObject(s_reserve.ready, 1000)', 'WaitForSingleObject(s_reserve.ready, 0u)', 'balance'),
    'every present is counted': ('backend', '    if (!s_reserve.interval) return;\n', '    if (!s_reserve.interval) s_reserve.fps = 60;\n', 'balance'),
    'the first screen for ever': ('backend', ' || now - s_reserve.looked >= 1000', '', 'other_screens'),
    'the screen at each frame': ('backend', 'if (fps != s_reserve.fps || now - s_reserve.looked >= 1000) {', 'if (1) {', 'ahead'),
    'the first limit for ever': ('backend', 'if (fps != s_reserve.fps || now - s_reserve.looked >= 1000) {', 'if (now - s_reserve.looked >= 1000) {', 'other_screens'),
    'a reserve without vsync': ('backend', 's_reserve.lost || !s_d3d.vsync || !fps', 's_reserve.lost || !fps', 'other_screens'),
    'the interval stays without vsync': ('backend', '{ s_reserve.interval = 0; return -1; }', 'return -1;', 'other_screens'),
    'the default rate of a driver': ('backend', 'mode.dmDisplayFrequency > 1 ? mode.dmDisplayFrequency : 0', 'mode.dmDisplayFrequency', 'other_screens'),
    'on without the switch': ('backend', 'if (frames <= 0) return 0;', 'if (frames <= 0) return 1;', 'off'),
    'a small difference adds up': ('header', '    if (t->turn_ns > most) t->turn_ns = most;\n', '    (void)most;\n', 'true_rates'),
    'the distance of the turn is the rate': ('header', '    if (t->turn_ns > most) t->turn_ns = most;\n', '    if (t->turn_ns > most + 2u * t->period_ns) return 1;\n', 'true_rates'),
    'a hair faster is another rate': ('header', 'took * 25u < due * 24u', 'took < due', 'true_rates'),
    'a hair slower is another rate': ('header', 'took * 25u > due * 26u', 'took > due', 'true_rates'),
    'a sleep is a slow screen': ('header', 'since > RSX_RESERVE_INTERVALS * t->period_ns', 'since > ~0ull / 2u', 'true_rates'),
    'a span with two limits': ('header', '    if (t->period_ns != period_ns) t->full = 0, t->doubts = 0;\n', '', 'true_rates'),
    'a span without an end': ('header', '#define RSX_RESERVE_SPAN 30u', '#define RSX_RESERVE_SPAN 100000u', 'other_rates'),
    'one span is enough': ('header', '#define RSX_RESERVE_DOUBTS 4', '#define RSX_RESERVE_DOUBTS 1', 'true_rates'),
    'the spans add up': ('header', '? t->doubts + rate : rate;', '? t->doubts + rate : t->doubts ? t->doubts : rate;', 'true_rates'),
    'a faster screen is not noticed': ('header', 'took * 25u < due * 24u ? 1 :', 'took * 25u < due * 0u ? 1 :', 'other_rates'),
    'a slower screen is not told': ('header', 'took * 25u > due * 26u ? -1 : 0', '0', 'other_rates'),
    'a slow title is a slow screen': ('header', '    if (!waited) { t->full = 0; t->doubts = 0; return 0; }\n', '    (void)waited;\n', 'other_rates'),
    'a slower screen is not noticed': ('backend', '    if (!s_reserve.place) s_reserve.held = 1;\n', '', 'other_rates'),
    'a wait counts for ever': ('backend', 's_reserve.place = s_reserve.held = 0;', 's_reserve.place = 0;', 'other_rates'),
    'another limit has no chance': ('backend', '        if (changed) s_reserve.other_rate = 0;\n', '', 'other_rates'),
    'the reserve comes back': ('backend', 's_reserve.other_rate ? 0u : ', '', 'other_rates'),
    'the last frame keeps its refreshes': ('backend', '        s_reserve.interval = 0;\n    }\n', '    }\n', 'other_rates'),
    'a tenth is not another rate': ('header', 'took * 25u > due * 26u', 'took * 10u > due * 11u', 'other_rates'),
    'a wait that fails is a full queue': ('backend', 'if (wait != WAIT_OBJECT_0 && wait != WAIT_TIMEOUT) { reserve_lost(wait); return -1; }', '', 'broken'),
    'a present that fails is not noticed': ('backend', '} else if (wait != WAIT_OBJECT_0) { reserve_lost(wait); return; }', '}', 'broken'),
    'a lost object is asked again': ('backend', '!s_reserve.ready || s_reserve.lost || !s_d3d.vsync', '!s_reserve.ready || !s_d3d.vsync', 'broken'),
    'a present asks the lost object': ('backend', 'if (!s_reserve.ready || s_reserve.lost) return;', 'if (!s_reserve.ready) return;', 'broken'),
    'a second without a place is an error': ('backend', '        if (wait == WAIT_TIMEOUT) {', '        if (wait == 12345u) {', 'stuck'),
    'the same number is the same screen': ('backend', ' || screen != s_reserve.screen', '', 'other_rates'),
    'a reserve beside the slower GPU': ('backend', 'return scaled ? 0u : (unsigned)frames;', 'return (unsigned)frames;', 'scaled'),
    'the object stays open': ('backend', '    if (s_reserve.ready) CloseHandle(s_reserve.ready);\n', '    if (0) CloseHandle(s_reserve.ready);\n', 'ahead'),
}


def order(source):
    """The calls around the production parts, in the renderer."""
    def before(first, second):
        assert source.count(first) == 1 and source.count(second) >= 1, (source.count(first), first)
        assert source.index(first) < source.index(second, source.index(first)), first
    before('    s_reserve.frames = s_d3d.headless || !s_d3d.vsync ? 0 : reserve_wanted();\n',
           '    s_d3d.buffers = s_reserve.frames ? s_reserve.frames + 2u : FRAME_COUNT;\n')
    before('        if (s_reserve.frames) s_d3d.swap_chain_flags |= DXGI_SWAP_CHAIN_FLAG_FRAME_LATENCY_WAITABLE_OBJECT;\n',
           '        sc_desc.Flags = s_d3d.swap_chain_flags;\n')
    before('        sc_desc.BufferCount = s_d3d.buffers;\n', '        reserve_start();\n')
    before('                reserve_present();\n', '                present_hr = s_d3d.swap_chain->lpVtbl->Present(\n')
    before('s_d3d.swap_chain, s_d3d.vsync, s_d3d.swap_chain_flags, s_reserve.interval,', '                reserve_present();\n')
    before('    reserve_stop();\n', 's_d3d.swap_chain->lpVtbl->Release(s_d3d.swap_chain); s_d3d.swap_chain = NULL;')


def main():
    source = BACKEND.read_text(encoding='utf-8').replace('\r\n', '\n')
    order(source)
    start = source.index(FIRST)
    end = source.index('\n}\n', source.index(LAST)) + 3
    texts = {'backend': source[start:end],
             'header': (VIDEO / 'rsx_frame_reserve.h').read_text(encoding='utf-8').replace('\r\n', '\n')}
    fixture = FIXTURE.read_text(encoding='utf-8')
    with tempfile.TemporaryDirectory(prefix='frame-reserve-') as directory:
        out = Path(directory)

        def build(name, parts):
            """The header goes into the unit, so a broken header is a broken unit."""
            unit = out / (name + '.c')
            exe = out / (name + ('.exe' if os.name == 'nt' else ''))
            unit.write_text(fixture.replace('#include "rsx_frame_reserve.h"\n', parts['header'])
                            .replace('/* PRODUCTION */\n', parts['backend']), encoding='utf-8')
            compile_c(unit, exe, out)
            return exe

        def run(exe, state, value):
            env = {key: text for key, text in os.environ.items() if key != SWITCH}
            if value is not None:
                env[SWITCH] = value
            return subprocess.run([str(exe), state], capture_output=True, text=True, timeout=20, env=env)

        exe = build('production', texts)
        for state, value, lines in STATES:
            r = run(exe, state, value)
            assert r.returncode == 0 and r.stdout.strip() == 'ok', (state, r.returncode, r.stderr)
            assert '] off: ' not in r.stderr if lines is None else tuple(r.stderr.splitlines()) == lines, (state, r.stderr)
        values = {state: value for state, value, _ in STATES}
        for name, (part, old, new, state) in MUTANTS.items():
            assert texts[part].count(old) == 1, (name, texts[part].count(old))
            r = run(build('mutant', dict(texts, **{part: texts[part].replace(old, new)})), state, values[state])
            assert r.returncode == 1 and 'FAIL ' + state in r.stderr, ('accepted: ' + name, r.returncode, r.stderr)
    print(f'PASS: the reserve of finished frames; {len(STATES)} states, {len(MUTANTS)} broken versions fail')


if __name__ == '__main__':
    main()
