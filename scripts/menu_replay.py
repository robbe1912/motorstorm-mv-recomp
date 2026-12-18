"""Replay observed native menu states through normal input; never jump guest scenes."""
import json
import math
import time
from pathlib import Path

from native_pad import frame_signature, hold, latest_frame, owned, send, similarity


def references(state):
    variants = state.get('reference_variants', [])
    if not isinstance(variants, list) or any(not isinstance(p, str) or not p for p in variants):
        raise ValueError('reference_variants must list observed internal image paths')
    return [state['reference']] + variants


def luminance_bounds(state):
    threshold = state.get('luma_below')
    low, high = state.get('min_fraction'), state.get('max_fraction')
    if type(threshold) is not int or not 1 <= threshold <= 254 or \
            any(type(x) not in (int, float) or not math.isfinite(x) for x in (low, high)) or \
            not 0 < low <= high < 1:
        raise ValueError('Secondary luminance gate requires bounded threshold/fractions')
    return threshold, low, high


def luminance_matches(frame, state):
    threshold, low, high = luminance_bounds(state)
    pixels = frame_signature(frame, state['roi'], 'contrast')
    fraction = sum(value < threshold for value in pixels) / len(pixels)
    return low <= fraction <= high


def stalled_screen(step):
    """The stalled-screen gate of a required step: a dict with after_s, or absent."""
    if 'stall' not in step:
        return None
    stall = step['stall']
    if not isinstance(stall, dict):
        raise ValueError('Stalled screen gate must be an object with after_s and a reference screen')
    after = stall.get('after_s')
    if type(after) not in (int, float) or not math.isfinite(after) \
            or not 1 <= after <= 120 or stall.get('kind', 'reference') != 'reference':
        raise ValueError('Stalled screen gate requires after_s of 1..120 seconds and a reference screen')
    return stall


def validate_screen(step, where):
    """A state names an internal reference and a ROI; each gate must load."""
    if step.get('kind', 'reference') != 'reference':
        raise ValueError('Secondary luminance gates cannot drive buttons or replace targets')
    if not step.get('reference') or not step.get('label') or not isinstance(step.get('roi'), list) or len(step['roi']) != 4:
        raise ValueError(f'{where} requires an internal reference/ROI/label; no blind replay')
    for reference in references(step):
        signature = frame_signature(reference, step['roi'], step.get('mode', 'text'))
        if step.get('mode') == 'contrast':
            similarity(signature, signature, 'contrast')
    for extra in step.get('checks', []):
        kind = extra.get('kind', 'reference')
        if kind == 'luminance_occupancy':
            luminance_bounds(extra)
            if not all(luminance_matches(ref, extra) for ref in references(extra)):
                raise ValueError('Observed reference does not qualify for luminance gate')
            continue
        if kind != 'reference':
            raise ValueError('Unknown secondary screen gate kind')
        for reference in references(extra):
            signature = frame_signature(reference, extra['roi'], extra.get('mode', 'text'))
            if extra.get('mode') == 'contrast':
                similarity(signature, signature, 'contrast')


def load_profile(path):
    p = json.loads(Path(path).read_text())
    if not isinstance(p, dict) or p.get('schema') != 1 or not p.get('elf_sha256'):
        raise ValueError('Use a screen-gated profile with schema/elf_sha256, not a timed press list')
    if not isinstance(p.get('steps'), list) or not p['steps'] or not isinstance(p.get('target'), dict):
        raise ValueError('Profile requires observed steps and a target screen')
    optional = p.get('optional_actions', [])
    if not isinstance(optional, list):
        raise ValueError('Optional actions require observed screen gates')
    for action in optional:
        if not isinstance(action, dict) or type(action.get('after_step')) is not int or not 0 <= action['after_step'] <= len(p['steps']):
            raise ValueError('Optional action requires a valid after_step')
    states = p['steps'] + optional + [p['target']]
    for n, step in enumerate(states):
        if 'stable_frames' in step and (
                n >= len(p['steps']) or type(step['stable_frames']) is not int or
                not 1 <= step['stable_frames'] <= 4
        ):
            raise ValueError('Normal replay steps accept 1..4 stable_frames')
        if len(p['steps']) <= n < len(states) - 1 and 'delay_s' in step and (
                type(step['delay_s']) not in (int, float) or not math.isfinite(step['delay_s']) or
                not 0 <= step['delay_s'] <= 120):
            raise ValueError('Optional action delay_s must be a finite number of seconds in 0..120')
        if 'min_delay_s' in step and (
                n >= len(p['steps']) or type(step['min_delay_s']) not in (int, float) or
                not math.isfinite(step['min_delay_s']) or not 0 <= step['min_delay_s'] <= 120):
            raise ValueError('Step min_delay_s must be a finite number of seconds in 0..120')
        validate_screen(step, f'Step {n}')
        if n < len(p['steps']):
            stall = stalled_screen(step)
            if stall is not None:
                validate_screen(dict(stall, label=step['label'] + '-stalled'), f'Step {n} stalled screen')
        elif 'stall' in step:
            raise ValueError('Only a required step carries a stalled screen')
        if n < len(states) - 1:
            if step.get('mask') not in (0x4000, 8, 16, 32, 64, 128) or not 1 <= step.get('polls', 0) <= 8:
                raise ValueError('Profile uses invalid button/hold')
    if 'race_restart' in p:
        plan = p['race_restart']
        if not isinstance(plan, dict) or type(plan.get('count')) is not int or plan['count'] not in (1, 2):
            raise ValueError('race_restart requires one or two cycles')
        if plan.get('pause_by_script', False) not in (False, True):
            raise ValueError('race_restart pause_by_script must be true or false')
        if 'gameplay_hold' in p:
            raise ValueError('A long gameplay_hold blocks the pause button')
        for key in ('continue', 'restart'):
            if not isinstance(plan.get(key), dict):
                raise ValueError('Missing pause screen: ' + key)
            validate_screen(plan[key], 'Pause ' + key)
        for key, other in (('continue', 'restart'), ('restart', 'continue')):
            if any(matches(frame, plan[other]) for frame in references(plan[key])):
                raise ValueError('Pause references do not distinguish Continue from Restart')
    hold_key = p.get('gameplay_hold')
    if hold_key is not None:
        if not isinstance(hold_key, dict) or type(hold_key.get('mask')) is not int or \
                type(hold_key.get('polls')) is not int:
            raise ValueError('gameplay_hold requires integer mask and polls')
        if hold_key['mask'] != 0x0200 or not 1 <= hold_key['polls'] <= 600000:
            raise ValueError('gameplay_hold uses the race throttle 0x0200 with 1..600000 polls')
    return p

_reference_signatures = {}


def reference_signature(path, roi, mode):
    """Cached reference ROI signature; a reference file does not change during a run."""
    key = (str(path), tuple(roi), mode)
    signature = _reference_signatures.get(key)
    if signature is None:
        signature = frame_signature(path, roi, mode)
        _reference_signatures[key] = signature
    return signature


def matching_reference(frame, state):
    mode = state.get('mode', 'text')
    right = frame_signature(frame, state['roi'], mode)
    for reference in references(state):
        left = reference_signature(reference, state['roi'], mode)
        primary = left == right if mode == 'pixels' else similarity(left, right, mode) >= .95
        if primary and all(matches(frame, check) for check in state.get('checks', [])):
            return reference
    return None


def matches(frame, state):
    if state.get('kind') == 'luminance_occupancy':
        return luminance_matches(frame, state)
    return matching_reference(frame, state) is not None


def replay(run, profile_path, timeout=480, retry_delay=6.0, max_step_retries=3):
    run = Path(run).resolve()
    profile = load_profile(profile_path)
    launch = owned(run)
    if launch['elf_sha256'] != profile['elf_sha256']:
        raise ValueError('Profile executable identity differs; do not replay another game target')
    deadline = time.monotonic() + timeout
    index = 0
    last_input_frame = None
    last_step_frame = None
    matching_frames = 0
    step_retries = 0
    optional_done = set()
    stalled_done = set()
    last_input_at = None
    result = dict(profile=str(Path(profile_path).resolve()), target_observed=False,
                  graphics_correctness_verified=False, desktop_control=False, inputs=0,
                  optional_inputs=[], stalled_inputs=[], step_retries=0)

    def throttle_after_last_step():
        # One long throttle hold once every required step is done; the race then drives itself.
        hold_key = profile.get('gameplay_hold')
        if hold_key is None or index < len(profile['steps']):
            return
        result['gameplay_hold'] = hold(run, hold_key['mask'], hold_key['polls'], 'gameplay-hold')

    try:
        while True:
            now = time.monotonic()
            if now >= deadline:
                break
            owned(run)
            if (run / 'stop.txt').exists():
                raise RuntimeError('Owned stop requested before replay target')
            frame = latest_frame(run)
            if frame and frame != last_input_frame:
                fresh = time.time() - frame.stat().st_mtime <= 30
                try:
                    if fresh and matches(frame, profile['target']):
                        result.update(target_observed=True, frame=str(frame), inputs=index)
                        (run / 'draw-arm.txt').write_text('observed target\n')
                        if 'race_restart' in profile:
                            from race_restart import repeat
                            plan = profile['race_restart']
                            repeat(run, profile['target'], plan, plan['count'], deadline,
                                   observe=plan.get('observe', 5),
                                   pause_press=not plan.get('pause_by_script', False))
                            result['restarts'] = plan['count']
                        return result
                    handled = False
                    if fresh:
                        for n, action in enumerate(profile.get('optional_actions', [])):
                            delay = action.get('delay_s', 0)
                            if n not in optional_done and index >= action['after_step'] and matches(frame, action) and \
                                    (not delay or (last_input_at is not None and now - last_input_at >= delay)):
                                reference = matching_reference(frame, action)
                                event = send(run, reference, action['roi'], action['mask'], action['polls'],
                                             action['label'], mode=action.get('mode', 'text'), expected_frame=frame)
                                last_input_at = time.monotonic()
                                last_input_frame = Path(event['observed_frame'])
                                last_step_frame = None
                                matching_frames = 0
                                optional_done.add(n)
                                result['optional_inputs'].append(event)
                                handled = True
                                break
                    if handled:
                        continue
                    # min_delay_s: the step waits that long after the last acknowledged input. The
                    # game ignores a press that follows the previous one too closely. The frame
                    # on display is not consumed while the step waits.
                    step = profile['steps'][index] if index < len(profile['steps']) else None
                    due = step is None or last_input_at is None or \
                        now - last_input_at >= step.get('min_delay_s', 0)
                    if fresh and step is not None and due and frame != last_step_frame:
                        reference = matching_reference(frame, step)
                        last_step_frame = frame
                        matching_frames = matching_frames + 1 if reference else 0
                        if matching_frames >= step.get('stable_frames', 1):
                            event = send(run, reference, step['roi'], step['mask'], step['polls'],
                                         step['label'], mode=step.get('mode', 'text'), expected_frame=frame)
                            last_input_at = time.monotonic()
                            last_input_frame = Path(event['observed_frame'])
                            last_step_frame = None
                            matching_frames = 0
                            step_retries = 0
                            index += 1
                            throttle_after_last_step()
                            continue
                    # If a single press was missed and the previous step's observed screen
                    # is still displayed after retry_delay, re-send only against that verified screen.
                    # The last required step gets no retry: its press starts the load of the
                    # race, the old screen stays on display during the load, and the game does
                    # not poll the pad then. A second press lands in the next screen.
                    # A retry of another step whose receipt is missing does not end the replay.
                    if fresh and 0 < index < len(profile['steps']) and step_retries < max_step_retries \
                            and last_input_at is not None and now - last_input_at >= retry_delay:
                        prev = profile['steps'][index - 1]
                        prev_ref = matching_reference(frame, prev)
                        if prev_ref:
                            try:
                                event = send(run, prev_ref, prev['roi'], prev['mask'], prev['polls'],
                                             prev['label'] + '-retry', mode=prev.get('mode', 'text'), expected_frame=frame)
                            except TimeoutError:
                                result['retry_receipt_missing'] = result.get('retry_receipt_missing', 0) + 1
                                last_input_at = time.monotonic()
                                step_retries += 1
                                continue
                            last_input_at = time.monotonic()
                            last_input_frame = Path(event['observed_frame'])
                            last_step_frame = None
                            matching_frames = 0
                            step_retries += 1
                            result['step_retries'] += 1
                            continue
                    # A game state can keep the caption of a step on screen without the
                    # content of its reference. The game accepts the input on that screen.
                    # A native that presents no new draw leaves the last capture as the screen.
                    # The continuation waits for after_s and sends once. Captures that match
                    # the normal gate keep the normal rule, so they block it.
                    if index < len(profile['steps']) and index not in stalled_done \
                            and last_input_at is not None and not matching_frames:
                        step = profile['steps'][index]
                        stall = stalled_screen(step)
                        if stall is not None and now - last_input_at >= stall['after_s'] \
                                and matches(frame, dict(stall, label=step['label'])):
                            reference = matching_reference(frame, dict(stall, label=step['label']))
                            event = send(run, reference, stall['roi'], step['mask'], step['polls'],
                                         step['label'] + '-stalled', mode=stall.get('mode', 'text'),
                                         expected_frame=frame, stalled=True)
                            last_input_at = time.monotonic()
                            last_input_frame = Path(event['observed_frame'])
                            last_step_frame = None
                            matching_frames = 0
                            step_retries = 0
                            stalled_done.add(index)
                            result['stalled_inputs'].append(event)
                            index += 1
                            throttle_after_last_step()
                            continue
                except ValueError as exc:
                    # A concurrently completed frame can invalidate the pre-send screen gate.
                    if result['target_observed'] or ('Unexpected screen' not in str(exc) and 'new internal frame' not in str(exc)):
                        raise
            time.sleep(.05)
        raise TimeoutError(f'Replay stopped at observed step {index}; target not reached, no blind retry')
    except Exception as exc:
        result.update(error=str(exc), inputs=index)
        raise
    finally:
        (run / 'menu-replay.json').write_text(json.dumps(result, indent=2))
