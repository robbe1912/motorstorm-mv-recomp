"""Repeat a loaded race through normal PAD_FILE input. Do not replace cold PLAY tests."""
import json
import re
import time

import menu_replay
import native_pad


# The pause overlay leaves the race HUD visible. Only a new game transition
# and countdown can establish a restart. Read both logs from before CROSS.
RESTART = re.compile(rb'GAME_MODE_PRE_RESTART_RACE.*?GAME_MODE_INIT_COUNTDOWN.*?'
                     rb'GAME_MODE_COUNTDOWN_321.*?GAME_MODE_RACING', re.S)
COUNTDOWN = re.compile(rb'\[dt5\] countdown start .*?\[dt5\] countdown end [^\n]*?wall_ms=(\d+)\s', re.S)
VEHICLES = re.compile(rb'\[vstep\] [^\n]* frames=[1-9]\d* [^\n]* car=[1-9]\d* bike=[1-9]\d* [^\n]*\n')


def _gate(run, state, deadline, mask=None, other=None):
    previous = None
    while time.monotonic() < deadline:
        native_pad.owned(run)
        if (run / 'stop.txt').exists():
            raise RuntimeError('Owned stop requested before restart input')
        frame = native_pad.latest_frame(run)
        if frame and frame != previous:
            previous = frame
            reference = menu_replay.matching_reference(frame, state)
            if reference:
                if other and menu_replay.matches(frame, other):
                    raise ValueError('Ambiguous pause selection; no input sent')
                if mask is None:
                    return frame
                try:
                    native_pad.send(run, reference, state['roi'], mask, 4, state['label'],
                                    mode=state.get('mode', 'text'), expected_frame=frame)
                except ValueError as exc:
                    # No input was published. Validate the newer frame instead.
                    if str(exc) != 'A new internal frame requires replay gate validation':
                        raise
                    continue
                return frame
        time.sleep(.1)
    raise TimeoutError('No verified screen: ' + state['label'])


def _tail(path, offset):
    with path.open('rb') as stream:
        stream.seek(offset)
        return stream.read()


def repeat(run, hud, pause, count, deadline, observe=5, pause_press=True):
    """Start at an observed race HUD. Record each restart and a short drive.

    observe is the number of seconds of race kept between the throttle receipt
    and the HUD gate that closes the cycle (default 5). With pause_press false
    the pad script has pressed START on the clock of the plan (PAD_SCRIPT_CLOCK
    =plan, an event @k=<n>:0x0008); the pause menu stops that clock, so the
    driver waits for the Continue screen and sends the rest through PAD_FILE."""
    log, err = run / 'native.log', run / 'native.err'
    if b'GAME_MODE_RACING' not in log.read_bytes() or not COUNTDOWN.search(err.read_bytes()):
        raise RuntimeError('No initial race countdown and racing mode')
    for number in range(1, count + 1):
        start = time.monotonic()
        limit = min(start + 24, deadline)
        if pause_press:
            _gate(run, dict(hud, label='Pause race'), limit, 0x0008)
        else:
            _gate(run, pause['continue'], limit)
        _gate(run, pause['continue'], limit, 0x0040, pause['restart'])
        log_pos, err_pos = log.stat().st_size, err.stat().st_size
        _gate(run, pause['restart'], limit, 0x4000, pause['continue'])
        selected = time.monotonic()
        while time.monotonic() < limit:
            native_pad.owned(run)
            countdown = COUNTDOWN.search(_tail(err, err_pos))
            if countdown and RESTART.search(_tail(log, log_pos)):
                break
            time.sleep(.1)
        else:
            raise TimeoutError('No new restart, countdown and racing transition')
        racing = time.monotonic()
        # Exclude every capture from the transition and the old pause overlay.
        last = native_pad.latest_frame(run)
        while native_pad.latest_frame(run) == last:
            native_pad.owned(run)
            if time.monotonic() >= limit:
                raise TimeoutError('No new race capture')
            time.sleep(.1)
        grid = _gate(run, hud, limit)
        # The pad consumes a hold in full before it accepts START again.
        throttle = native_pad.hold(run, 0x0200, 32, f'Race {number} throttle')
        if not throttle['acknowledged']:
            raise TimeoutError('No throttle receipt after restart; do not retry')
        drive = time.monotonic()
        offset = err.stat().st_size
        while time.monotonic() < drive + observe:
            native_pad.owned(run)
            if time.monotonic() >= deadline:
                raise TimeoutError('Short race observation window')
            time.sleep(.2)
        steps = VEHICLES.findall(_tail(err, offset))
        if len(steps) < 4:
            raise RuntimeError(f'Only {len(steps)} vehicle samples after restart; need four')
        # POS grows during an overtake. Wait for the same verified labels
        # without sending input or extending the vehicle sample window.
        end = _gate(run, hud, min(deadline, drive + observe + 2))
        if end == grid:
            raise RuntimeError('No fresh race HUD after restart')
        row = dict(cycle=number, pause_to_racing_s=round(racing - start, 3),
                   restart_to_racing_s=round(racing - selected, 3),
                   countdown_ms=int(countdown[1]), throttle=throttle,
                   grid=str(grid), end=str(end), vehicle_samples=len(steps),
                   elapsed_s=round(time.monotonic() - start, 3))
        with (run / 'restarts.jsonl').open('a', encoding='utf-8') as journal:
            print(json.dumps(row), file=journal)
        print('Restart complete', row, flush=True)
