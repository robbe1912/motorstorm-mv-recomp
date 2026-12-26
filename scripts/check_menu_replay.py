"""Game-free regressions for the formerly human/timed menu reproduction loop."""
import json
import itertools
import os
import struct
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from menu_replay import load_profile, matches, replay
from native_pad import latest_frame, owned
import native_pad


def synthetic_bmp(path, left, color=b'\xff\xff\xff'):
    w, h = 80, 40
    data = bytearray(w * h * 3)
    for y in range(10, 13):
        for x in range(left, left + 20):
            at = ((h - y - 1) * w + x) * 3
            data[at:at + 3] = color
    head = struct.pack('<2sIHHI', b'BM', 54 + len(data), 0, 0, 54)
    info = struct.pack('<IiiHHIIIIII', 40, w, h, 1, 24, 0, len(data), 0, 0, 0, 0)
    path.write_bytes(head + info + data)


class PadSendTests(unittest.TestCase):
    def fixture(self, root, process):
        exe = root / 'ms1_recomp.exe'
        created = time.time() - 5
        process.name.return_value = 'ms1_recomp.exe'
        process.exe.return_value = str(exe)
        process.create_time.return_value = created
        launch = dict(pid=1, create_time=created, exe=str(exe), output=str(root),
                      environment={'PAD_FILE': str(root / 'pad.txt')})
        (root / 'launch.json').write_text(json.dumps(launch))
        (root / 'pad.txt').write_text('0\n')
        (root / 'native.log').write_text('')
        frame = root / 'rsx/frame_00/backbuffer.bmp'
        frame.parent.mkdir(parents=True)
        synthetic_bmp(frame, 10)
        (frame.parent / 'manifest.txt').write_text('capture_index=1 capture_reason=1 presenting=1')
        return frame

    def test_replay_does_not_send_on_a_frame_with_unchecked_secondary_conditions(self):
        for optional in (False, True):
            for advance in ('before selection', 'before write'):
                with self.subTest(optional=optional, advance=advance), tempfile.TemporaryDirectory() as d, \
                     patch('native_pad.psutil.Process') as factory:
                    root = Path(d).resolve()
                    checked = self.fixture(root, factory.return_value)
                    pixels = bytearray(checked.read_bytes())
                    offset = 54 + ((40 - 25 - 1) * 80 + 55) * 3
                    pixels[offset:offset + 3] = b'\xff\xff\xff'
                    checked.write_bytes(pixels)
                    changed = root / 'rsx/frame_01/backbuffer.bmp'
                    changed.parent.mkdir()
                    synthetic_bmp(changed, 10)
                    (changed.parent / 'manifest.txt').write_text('capture_index=2 presenting=1')
                    target = root / 'target.bmp'
                    synthetic_bmp(target, 45)
                    launch = json.loads((root / 'launch.json').read_text())
                    launch['elf_sha256'] = 'authored identity'
                    (root / 'launch.json').write_text(json.dumps(launch))
                    state = dict(reference=str(checked), roi=[0, 0, 40, 40], label='authored caption',
                                 mask=0x4000, polls=4, checks=[dict(reference=str(checked),
                                 roi=[40, 20, 40, 20], mode='pixels')])
                    self.assertTrue(matches(checked, state))
                    self.assertFalse(matches(changed, state))
                    finish = dict(reference=str(target), roi=[0, 0, 80, 40], label='authored target')
                    profile = dict(schema=1, elf_sha256='authored identity',
                                   steps=[dict(finish, mask=0x4000, polls=4)] if optional else [state],
                                   target=finish, optional_actions=[dict(state, after_step=0)] if optional else [])
                    path = root / 'route.json'
                    path.write_text(json.dumps(profile))
                    replace = os.replace
                    def acknowledge(source, destination):
                        replace(source, destination)
                        (root / 'native.log').write_text('[cellPad] PAD_FILE press 0x4000\n')
                    clock = itertools.count(0, .1)
                    frames = itertools.chain([checked] if advance == 'before write' else [],
                                             itertools.repeat(changed))
                    with patch('menu_replay.latest_frame', return_value=checked), \
                         patch('native_pad.latest_frame', side_effect=lambda _: next(frames)), \
                         patch('native_pad.os.replace', side_effect=acknowledge), \
                         patch('menu_replay.time.monotonic', side_effect=lambda: next(clock)), \
                         patch('menu_replay.time.sleep'):
                        with self.assertRaises(TimeoutError):
                            replay(root, path, timeout=1)
                    self.assertEqual((root / 'pad.txt').read_text(), '0\n')
                    self.assertFalse((root / 'navigation.jsonl').exists())
                    self.assertEqual(list(root.glob('pad-*.pending')), [])

    def test_offscreen_capture_cannot_replace_presented_screen(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for number, presenting in ((24, 1), (25, 0)):
                frame = root / 'rsx' / f'frame_{number}' / 'backbuffer.bmp'
                frame.parent.mkdir(parents=True)
                synthetic_bmp(frame, 25)
                (frame.parent / 'manifest.txt').write_text(f'capture_index={number} presenting={presenting}')
            self.assertEqual(latest_frame(root).parent.name, 'frame_24')
            (root / 'rsx/frame_24/manifest.txt').write_text('presenting=0')
            self.assertIsNone(latest_frame(root))

    def test_unknown_or_ambiguous_presentation_is_not_a_screen(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            frame = root / 'rsx/frame_1/backbuffer.bmp'
            frame.parent.mkdir(parents=True)
            synthetic_bmp(frame, 25)
            for manifest in ('', 'legacy without status', 'presenting=', 'presenting=2', 'presenting=1 presenting=0', 'presenting=1 presenting=1'):
                with self.subTest(manifest=manifest):
                    (frame.parent / 'manifest.txt').write_text(manifest)
                    self.assertIsNone(latest_frame(root))

    def test_actual_send_retries_sharing_but_stops_on_revoked_ownership(self):
        for case in ('transient', 'permanent', 'revoked'):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as d, \
                 patch('native_pad.psutil.Process') as factory:
                root = Path(d).resolve()
                frame = self.fixture(root, factory.return_value)
                replace = os.replace
                attempts = []
                def sharing(source, target):
                    attempts.append(target)
                    if len(attempts) == 1 or case == 'permanent':
                        if case == 'revoked':
                            (root / 'final.json').write_text('{}')
                        raise PermissionError('authored sharing violation')
                    replace(source, target)
                    (root / 'native.log').write_text('[cellPad] PAD_FILE press 0x4000\n')
                with patch('native_pad.os.replace', side_effect=sharing), patch('native_pad.time.sleep'):
                    def send():
                        return native_pad.send(root, frame, [0, 0, 80, 40], 0x4000, 8,
                                               'authored sharing probe', expected_frame=frame)
                    if case == 'transient':
                        event = send()
                        self.assertTrue(event['acknowledged'])
                        self.assertEqual(len(attempts), 2)
                        self.assertEqual((root / 'pad.txt').read_text(), '0x4000 8\n')
                    else:
                        with self.assertRaises(PermissionError if case == 'permanent' else ValueError):
                            send()
                        self.assertEqual((root / 'pad.txt').read_text(), '0\n')
                        self.assertEqual(len(attempts), 6 if case == 'permanent' else 1)
                        self.assertFalse((root / 'navigation.jsonl').exists())
                self.assertEqual(list(root.glob('pad-*.pending')), [])

    @unittest.skipUnless(os.name == 'nt', 'Windows no-delete-sharing handle')
    def test_actual_windows_sharing_violation_is_retried(self):
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                      ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        kernel.CreateFileW.restype = wintypes.HANDLE
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel.CloseHandle.restype = wintypes.BOOL
        with tempfile.TemporaryDirectory() as d, patch('native_pad.psutil.Process') as factory:
            root = Path(d).resolve()
            frame = self.fixture(root, factory.return_value)
            handle = kernel.CreateFileW(str(root / 'pad.txt'), 0x80000000, 1, None, 3, 0x80, None)
            self.assertNotEqual(handle, wintypes.HANDLE(-1).value)
            closed = False
            attempts = []
            replace = os.replace
            def sharing(source, target):
                attempts.append(target)
                replace(source, target)
                (root / 'native.log').write_text('[cellPad] PAD_FILE press 0x4000\n')
            def release_lock(seconds):
                nonlocal closed
                self.assertTrue(kernel.CloseHandle(handle))
                closed = True
            try:
                with patch('native_pad.os.replace', side_effect=sharing), \
                     patch('native_pad.time.sleep', side_effect=release_lock):
                    event = native_pad.send(root, frame, [0, 0, 80, 40], 0x4000, 8, 'real Windows sharing')
                self.assertTrue(event['acknowledged'])
                self.assertEqual(len(attempts), 2)
                self.assertEqual(list(root.glob('pad-*.pending')), [])
            finally:
                if not closed:
                    kernel.CloseHandle(handle)

    def test_stalled_screen_input_needs_the_gate_the_screen_and_a_new_capture(self):
        with tempfile.TemporaryDirectory() as d, patch('native_pad.psutil.Process') as factory:
            root = Path(d).resolve()
            frame = self.fixture(root, factory.return_value)
            launch = json.loads((root / 'launch.json').read_text())
            launch['create_time'] = time.time() - 120
            factory.return_value.create_time.return_value = launch['create_time']
            (root / 'launch.json').write_text(json.dumps(launch))
            stale = time.time() - 60
            os.utime(frame, (stale, stale))
            other = root / 'other.bmp'
            synthetic_bmp(other, 36)
            replace = os.replace
            def acknowledge(source, target):
                replace(source, target)
                (root / 'native.log').write_text('[cellPad] PAD_FILE press 0x4000\n')
            def send(reference, **kw):
                return native_pad.send(root, reference, [0, 0, 80, 40], 0x4000, 4, 'stalled capture',
                                       expected_frame=frame, **kw)
            with patch('native_pad.os.replace', side_effect=acknowledge), patch('native_pad.time.sleep'):
                with self.assertRaisesRegex(ValueError, 'fresh completed internal frame'):
                    send(frame)
                with self.assertRaisesRegex(ValueError, 'Unexpected screen'):
                    send(other, stalled=True)
                self.assertEqual((root / 'pad.txt').read_text(), '0\n')
                event = send(frame, stalled=True)
                self.assertTrue(event['acknowledged'])
                self.assertTrue(event['stalled'])
                with self.assertRaisesRegex(ValueError, 'new internal frame after the previous input'):
                    send(frame, stalled=True)
            self.assertEqual(list(root.glob('pad-*.pending')), [])

    def test_hold_writes_the_throttle_once_and_never_without_ownership(self):
        with tempfile.TemporaryDirectory() as d, patch('native_pad.psutil.Process') as factory:
            root = Path(d).resolve()
            self.fixture(root, factory.return_value)
            written = []
            replace = os.replace
            def acknowledge(source, target):
                written.append((Path(source).name, Path(source).read_text()))
                replace(source, target)
                (root / 'native.log').write_text('[cellPad] PAD_FILE press 0x0200\n')
            with patch('native_pad.os.replace', side_effect=acknowledge), patch('native_pad.time.sleep'):
                event = native_pad.hold(root, 0x0200, 60000, 'gameplay-hold')
            self.assertTrue(event['gameplay_hold'])
            self.assertTrue(event['acknowledged'])
            self.assertEqual(written[0][1], '0x0200 60000\n')
            self.assertTrue(written[0][0].startswith('pad-') and written[0][0].endswith('.pending'))
            self.assertEqual((root / 'pad.txt').read_text(), '0x0200 60000\n')
            self.assertEqual(json.loads((root / 'navigation.jsonl').read_text().strip())['polls'], 60000)
            self.assertEqual(list(root.glob('pad-*.pending')), [])
        for invalid in ((0x4000, 60000), (0x0200, 0), (0x0200, 600001), (0, 40)):
            with self.subTest(hold=invalid), tempfile.TemporaryDirectory() as d, \
                 patch('native_pad.psutil.Process') as factory:
                root = Path(d).resolve()
                self.fixture(root, factory.return_value)
                with self.assertRaises(ValueError):
                    native_pad.hold(root, *invalid, 'gameplay-hold')
                self.assertEqual((root / 'pad.txt').read_text(), '0\n')
                self.assertFalse((root / 'navigation.jsonl').exists())
        with tempfile.TemporaryDirectory() as d, patch('native_pad.psutil.Process') as factory:
            root = Path(d).resolve()
            self.fixture(root, factory.return_value)
            (root / 'final.json').write_text('{}')
            with self.assertRaisesRegex(ValueError, 'not live'):
                native_pad.hold(root, 0x0200, 60000, 'gameplay-hold')
            self.assertEqual((root / 'pad.txt').read_text(), '0\n')
            self.assertFalse((root / 'navigation.jsonl').exists())
            self.assertEqual(list(root.glob('pad-*.pending')), [])

    def test_send_after_hold_checks_last_observed_frame(self):
        with tempfile.TemporaryDirectory() as d, patch('native_pad.psutil.Process') as factory:
            root = Path(d).resolve()
            frame0 = self.fixture(root, factory.return_value)
            replace = os.replace
            def acknowledge(source, target):
                text = Path(source).read_text().strip()
                replace(source, target)
                mask = text.split()[0]
                with (root / 'native.log').open('a') as f:
                    f.write(f'[cellPad] PAD_FILE press {mask}\n')
            with patch('native_pad.os.replace', side_effect=acknowledge), patch('native_pad.time.sleep'):
                native_pad.hold(root, 0x0200, 60000, 'gameplay-hold')
                (root / 'pad.txt').write_text('0\n')
                event = native_pad.send(root, frame0, (0, 0, 80, 40), 0x4000, 4, 'after-hold', mode='pixels')
                self.assertEqual(event['observed_frame'], str(frame0))
                (root / 'pad.txt').write_text('0\n')
                native_pad.hold(root, 0x0200, 60000, 'gameplay-hold-2')
                (root / 'pad.txt').write_text('0\n')
                with self.assertRaisesRegex(ValueError, 'new internal frame after the previous input'):
                    native_pad.send(root, frame0, (0, 0, 80, 40), 0x4000, 4, 'same-frame', mode='pixels')
                frame1 = root / 'rsx/frame_01/backbuffer.bmp'
                frame1.parent.mkdir()
                synthetic_bmp(frame1, 10)
                (frame1.parent / 'manifest.txt').write_text('capture_index=2 capture_reason=1 presenting=1')
                event2 = native_pad.send(root, frame0, (0, 0, 80, 40), 0x4000, 4, 'next-frame', mode='pixels')
                self.assertEqual(event2['observed_frame'], str(frame1))


class MenuReplayTests(unittest.TestCase):
    def test_normal_action_requires_distinct_consecutive_matching_captures(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            early, wrong, ready, settled, target = [root / f'{n}.bmp' for n in range(5)]
            for frame, left in zip((early, wrong, ready, settled, target), (10, 36, 10, 10, 58)):
                synthetic_bmp(frame, left)
            profile = dict(
                schema=1, elf_sha256='authored identity',
                steps=[dict(reference=str(ready), roi=[0, 0, 80, 40], label='ticket',
                            mask=0x4000, polls=4, mode='pixels', stable_frames=2)],
                target=dict(reference=str(target), roi=[0, 0, 80, 40], label='race', mode='pixels'),
            )
            path = root / 'profile.json'
            path.write_text(json.dumps(profile))
            with patch('menu_replay.owned', return_value={'elf_sha256': 'authored identity'}), \
                 patch('menu_replay.latest_frame', side_effect=[early, early, wrong, ready, settled, target]), \
                 patch('menu_replay.send', return_value={'observed_frame': str(settled)}) as send, \
                 patch('menu_replay.time.sleep'):
                result = replay(root, path)
            send.assert_called_once()
            self.assertEqual(send.call_args.kwargs['expected_frame'], settled)
            self.assertEqual(result['inputs'], 1)
            self.assertTrue(result['target_observed'])

    def test_reference_variants_choose_observed_gate_and_skip_only_once(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            language, primary, variant, target = [root / f'{n}.bmp' for n in range(4)]
            for frame, left in zip((language, primary, variant, target), (5, 25, 35, 60)):
                synthetic_bmp(frame, left, b'\x70\xaa\xfa')
            def state(frame, **kw):
                return dict(reference=str(frame), roi=[0, 0, 80, 40], label=frame.stem,
                            mode='contrast', **kw)
            action = state(primary, reference_variants=[str(variant)], after_step=1,
                           mask=0x4000, polls=8)
            self.assertTrue(matches(variant, action))
            self.assertFalse(matches(target, action))
            profile = dict(schema=1, elf_sha256='synthetic identity',
                           steps=[state(language, mask=0x4000, polls=4)],
                           optional_actions=[action], target=state(target))
            path = root / 'profile.json'
            path.write_text(json.dumps(profile))
            def acknowledged(run, reference, *args, **kw):
                return dict(observed_frame=reference, acknowledged=True)
            with patch('menu_replay.owned', return_value={'elf_sha256': 'synthetic identity'}), \
                 patch('menu_replay.latest_frame', side_effect=[language, variant, primary, target]), \
                 patch('menu_replay.send', side_effect=acknowledged) as sent, \
                 patch('menu_replay.time.sleep'):
                result = replay(root, path)
            self.assertTrue(result['target_observed'])
            self.assertEqual(len(result['optional_inputs']), 1)
            self.assertEqual([call.args[1] for call in sent.call_args_list],
                             [str(language), str(variant)])
            for invalid in (str(variant), [None], [''], [str(root / 'missing.bmp')]):
                profile['optional_actions'][0]['reference_variants'] = invalid
                path.write_text(json.dumps(profile))
                with self.assertRaises((ValueError, FileNotFoundError)):
                    load_profile(path)

    def test_stalled_step_continues_once_on_its_stalled_screen(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            first, loaded, stalled, target = [root / f'{n}.bmp' for n in range(4)]
            for frame, left in zip((first, loaded, stalled, target), (10, 25, 36, 58)):
                synthetic_bmp(frame, left)
            def state(frame, **kw):
                return dict(reference=str(frame), roi=[0, 0, 80, 40], mode='pixels', **kw)
            profile = dict(schema=1, elf_sha256='synthetic identity',
                           steps=[state(first, label='class', mask=0x4000, polls=4),
                                  state(loaded, label='preview', mask=0x4000, polls=4,
                                        stall=state(stalled, after_s=10))],
                           target=state(target, label='race'))
            path = root / 'route.json'
            path.write_text(json.dumps(profile))
            clock = itertools.count(0, 5)
            now, sent_at = [], []
            def tick():
                now.append(next(clock))
                return now[-1]
            def acknowledged(run, reference, *args, **kw):
                sent_at.append(now[-1])
                return dict(observed_frame=reference, acknowledged=True)
            # The stalled capture is older than the fresh-frame limit, as in the game.
            os.utime(stalled, (time.time() - 60, time.time() - 60))
            with patch('menu_replay.owned', return_value={'elf_sha256': 'synthetic identity'}), \
                 patch('menu_replay.latest_frame', side_effect=[first, stalled, stalled, target]), \
                 patch('menu_replay.send', side_effect=acknowledged) as sent, \
                 patch('menu_replay.time.monotonic', side_effect=tick), \
                 patch('menu_replay.time.sleep'):
                result = replay(root, path)
            self.assertEqual([call.args[5] for call in sent.call_args_list], ['class', 'preview-stalled'])
            self.assertTrue(sent.call_args_list[1].kwargs['stalled'])
            self.assertEqual(len(result['stalled_inputs']), 1)
            self.assertEqual(result['inputs'], 2)
            self.assertTrue(result['target_observed'])
            # The stalled screen was visible 5 s after the first input; the press came at 10 s.
            self.assertEqual(sent_at, [5, 20])

    def test_screen_without_the_stalled_caption_never_continues(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            first, loaded, stalled, other, target = [root / f'{n}.bmp' for n in range(5)]
            for frame, left in zip((first, loaded, stalled, other, target), (10, 25, 36, 45, 58)):
                synthetic_bmp(frame, left)
            def state(frame, **kw):
                return dict(reference=str(frame), roi=[0, 0, 80, 40], mode='pixels', **kw)
            profile = dict(schema=1, elf_sha256='synthetic identity',
                           steps=[state(first, label='class', mask=0x4000, polls=4),
                                  state(loaded, label='preview', mask=0x4000, polls=4,
                                        stall=state(stalled, after_s=10))],
                           target=state(target, label='race'))
            path = root / 'route.json'
            path.write_text(json.dumps(profile))
            def frames():
                yield first
                while True:
                    yield other
            frames_iter = frames()
            clock = itertools.count(0, 5)
            def acknowledged(run, reference, *args, **kw):
                return dict(observed_frame=reference, acknowledged=True)
            with patch('menu_replay.owned', return_value={'elf_sha256': 'synthetic identity'}), \
                 patch('menu_replay.latest_frame', side_effect=lambda _: next(frames_iter)), \
                 patch('menu_replay.send', side_effect=acknowledged) as sent, \
                 patch('menu_replay.time.monotonic', side_effect=lambda: next(clock)), \
                 patch('menu_replay.time.sleep'):
                with self.assertRaises(TimeoutError):
                    replay(root, path, timeout=40)
            self.assertEqual([call.args[5] for call in sent.call_args_list], ['class'])
            self.assertEqual(json.loads((root / 'menu-replay.json').read_text())['stalled_inputs'], [])

    def test_normal_matches_block_the_stalled_continuation(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            first, both, target = [root / f'{n}.bmp' for n in range(3)]
            for frame, left in zip((first, both, target), (10, 36, 58)):
                synthetic_bmp(frame, left)
            def state(frame, **kw):
                return dict(reference=str(frame), roi=[0, 0, 80, 40], mode='pixels', **kw)
            # The normal gate and the stalled gate name the same screen. A normal press
            # needs two matching captures, and no second capture arrives.
            preview = dict(state(both, label='preview', mask=0x4000, polls=4), stable_frames=2,
                           stall=state(both, after_s=5))
            path = root / 'route.json'
            path.write_text(json.dumps(dict(schema=1, elf_sha256='synthetic identity',
                                            steps=[state(first, label='class', mask=0x4000, polls=4), preview],
                                            target=state(target, label='race'))))
            def frames():
                yield first
                while True:
                    yield both
            frames_iter = frames()
            clock = itertools.count(0, 5)
            def acknowledged(run, reference, *args, **kw):
                return dict(observed_frame=reference, acknowledged=True)
            with patch('menu_replay.owned', return_value={'elf_sha256': 'synthetic identity'}), \
                 patch('menu_replay.latest_frame', side_effect=lambda _: next(frames_iter)), \
                 patch('menu_replay.send', side_effect=acknowledged) as sent, \
                 patch('menu_replay.time.monotonic', side_effect=lambda: next(clock)), \
                 patch('menu_replay.time.sleep'):
                with self.assertRaises(TimeoutError):
                    replay(root, path, timeout=40)
            self.assertEqual([call.args[5] for call in sent.call_args_list], ['class'])

    def test_invalid_stalled_screen_gates_are_rejected_before_input(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            first, loaded, stalled, target = [root / f'{n}.bmp' for n in range(4)]
            for frame, left in zip((first, loaded, stalled, target), (10, 25, 36, 58)):
                synthetic_bmp(frame, left)
            def state(frame, **kw):
                return dict(reference=str(frame), roi=[0, 0, 80, 40], mode='pixels', **kw)
            preview = state(loaded, label='preview', mask=0x4000, polls=4)
            route = dict(schema=1, elf_sha256='synthetic identity',
                         steps=[state(first, label='class', mask=0x4000, polls=4), preview],
                         target=state(target, label='race'))
            path = root / 'route.json'
            path.write_text(json.dumps(route))
            load_profile(path)
            for invalid in ('stalled', None, dict(state(stalled)), dict(state(stalled, after_s=0)),
                            dict(state(stalled, after_s=float('nan'))),
                            dict(state(stalled, after_s=121)), dict(state(stalled, after_s=True)),
                            dict(state(stalled, after_s=5), reference=''),
                            dict(state(stalled, after_s=5), roi=[0, 0, 80]),
                            dict(state(stalled, after_s=5), reference=str(root / 'missing.bmp')),
                            dict(state(stalled, after_s=5, kind='luminance_occupancy'))):
                with self.subTest(stall=invalid):
                    preview['stall'] = invalid
                    path.write_text(json.dumps(route))
                    with self.assertRaises((ValueError, FileNotFoundError)):
                        load_profile(path)
            preview['stall'] = dict(state(stalled, after_s=5))
            path.write_text(json.dumps(dict(route, target=dict(route['target'], stall=preview['stall']))))
            with self.assertRaisesRegex(ValueError, 'required step'):
                load_profile(path)
            path.write_text(json.dumps(dict(route, optional_actions=[dict(preview, after_step=2)])))
            with self.assertRaisesRegex(ValueError, 'required step'):
                load_profile(path)

    def test_latest_completed_frame_orders_numeric_sequence_past_99(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for number in (9, 10, 98, 99, 100, 101, 200):
                directory = root / 'rsx' / f'frame_{number}'
                directory.mkdir(parents=True)
                synthetic_bmp(directory / 'backbuffer.bmp', 25)
                if number != 200:
                    (directory / 'manifest.txt').write_text('capture_index=1 capture_reason=1 presenting=1')
            self.assertEqual(latest_frame(root).parent.name, 'frame_101')
            (root / 'rsx/frame_200/manifest.txt').write_text('capture_index=1 capture_reason=1 presenting=1')
            self.assertEqual(latest_frame(root).parent.name, 'frame_200')

    def test_manifest_does_not_make_a_partially_written_bitmap_complete(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for number in (99, 100):
                directory = root / 'rsx' / f'frame_{number}'
                directory.mkdir(parents=True)
                synthetic_bmp(directory / 'backbuffer.bmp', 25)
                (directory / 'manifest.txt').write_text('capture_index=1 capture_reason=1 presenting=1')
            bitmap = root / 'rsx/frame_100/backbuffer.bmp'
            complete = bitmap.read_bytes()
            for partial in (b'', b'BM', complete[:54], complete[:-1]):
                bitmap.write_bytes(partial)
                self.assertEqual(latest_frame(root).parent.name, 'frame_99')
            bitmap.write_bytes(complete)
            self.assertEqual(latest_frame(root).parent.name, 'frame_100')

    def test_observed_target_takes_priority_over_optional_skip(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            frame = root / 'target.bmp'
            synthetic_bmp(frame, 25)
            state = dict(reference=str(frame), roi=[0, 0, 80, 40], label='synthetic target')
            route = dict(schema=1, elf_sha256='synthetic identity',
                         steps=[dict(state, mask=0x4000, polls=4)], target=state,
                         optional_actions=[dict(state, mask=8, polls=4, after_step=0)])
            path = root / 'route.json'
            path.write_text(json.dumps(route))
            with patch('menu_replay.owned', return_value={'elf_sha256': 'synthetic identity'}), \
                 patch('menu_replay.latest_frame', return_value=frame), patch('menu_replay.send') as send:
                result = replay(root, path)
            send.assert_not_called()
            self.assertTrue(result['target_observed'])
            self.assertEqual(result['optional_inputs'], [])

    def test_intro_contrast_matches_faded_caption_and_rejects_wrong_or_blank_screen(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            reference, faded, wrong, blank = [root / f'{n}.bmp' for n in range(4)]
            synthetic_bmp(reference, 25, b'\x70\xaa\xfa')
            synthetic_bmp(faded, 25, b'\x38\x55\x7d')
            synthetic_bmp(wrong, 45, b'\x70\xaa\xfa')
            synthetic_bmp(blank, 25, b'\x00\x00\x00')
            state = dict(reference=str(reference), roi=[0, 0, 80, 40],
                         label='synthetic colored intro caption', mode='contrast')
            self.assertTrue(matches(faded, state))
            self.assertFalse(matches(wrong, state))
            self.assertFalse(matches(blank, state))
            with self.assertRaisesRegex(ValueError, 'no reliable contrast'):
                matches(blank, dict(state, reference=str(blank)))

    def test_invalid_optional_intro_actions_are_rejected_before_input(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            frame = root / 'state.bmp'
            synthetic_bmp(frame, 25)
            state = dict(reference=str(frame), roi=[0, 0, 80, 40], label='synthetic state')
            step = dict(state, mask=0x4000, polls=4)
            action = dict(step, after_step=1)
            route = dict(schema=1, elf_sha256='synthetic identity', steps=[step], target=state)
            path = root / 'route.json'
            for invalid in ('blind press', dict(action, after_step=True),
                            dict(action, after_step=-1), dict(action, after_step=2),
                            dict(action, reference=''), dict(action, mask=0), dict(action, polls=9)):
                with self.subTest(action=invalid):
                    path.write_text(json.dumps(dict(route, optional_actions=[invalid])))
                    with self.assertRaises(ValueError):
                        load_profile(path)

    def test_optional_intro_skip_is_acknowledged_once_without_blocking_menu(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            frames = []
            for n, left in enumerate((5, 25, 25, 45, 60)):
                p = root / f'{n}.bmp'
                synthetic_bmp(p, left, b'\x70\xaa\xfa' if n in (1, 2) else b'\xff\xff\xff')
                frames.append(p)
            def state(n, **kw):
                return dict(reference=str(frames[n]), roi=[0, 0, 80, 40], label=f'state{n}', **kw)
            profile = dict(schema=1, elf_sha256='synthetic identity',
                           steps=[state(0, mask=0x4000, polls=4), state(3, mask=0x40, polls=4)],
                           optional_actions=[state(1, mode='contrast', mask=8, polls=4, after_step=1)],
                           target=state(4))
            path = root/'route.json'
            path.write_text(json.dumps(profile))
            calls = []
            def acknowledged(run, reference, roi, mask, polls, label, **kwargs):
                calls.append(mask)
                return dict(observed_frame=str(reference), acknowledged=True)
            with patch('menu_replay.owned', return_value={'elf_sha256': 'synthetic identity'}), \
                 patch('menu_replay.latest_frame', side_effect=frames), \
                 patch('menu_replay.send', side_effect=acknowledged), patch('menu_replay.time.sleep'):
                result = replay(root, path)
            self.assertEqual(calls, [0x4000, 8, 0x40])
            self.assertEqual(len(result['optional_inputs']), 1)
            self.assertEqual(result['inputs'], 2)
            # Intro absent: no speculative skip and no mandatory intro wait.
            calls.clear()
            with patch('menu_replay.owned', return_value={'elf_sha256': 'synthetic identity'}), \
                 patch('menu_replay.latest_frame', side_effect=[frames[0], frames[3], frames[4]]), \
                 patch('menu_replay.send', side_effect=acknowledged), patch('menu_replay.time.sleep'):
                result = replay(root, path)
            self.assertEqual(calls, [0x4000, 0x40])
            self.assertEqual(result['optional_inputs'], [])

    def test_optional_retry_waits_for_its_delay_after_the_last_input(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            frames = []
            for n, left in enumerate((5, 25, 60)):
                p = root / f'{n}.bmp'
                synthetic_bmp(p, left)
                frames.append(p)
            def state(n, **kw):
                return dict(reference=str(frames[n]), roi=[0, 0, 80, 40], label=f'state{n}', **kw)
            retry = dict(state(1), mask=0x4000, polls=4, after_step=1, delay_s=25)
            profile = dict(schema=1, elf_sha256='synthetic identity',
                           steps=[state(0, mask=0x4000, polls=4)], optional_actions=[retry], target=state(2))
            path = root / 'route.json'
            path.write_text(json.dumps(profile))
            calls = []
            def acknowledged(run, reference, roi, mask, polls, label, **kwargs):
                calls.append(label)
                return dict(observed_frame=str(reference), acknowledged=True)
            # The clock advances 10 seconds per read. The confirmation screen stays after the first send.
            with patch('menu_replay.owned', return_value={'elf_sha256': 'synthetic identity'}), \
                 patch('menu_replay.latest_frame', side_effect=[frames[0], frames[1], frames[1], frames[1], frames[1], frames[2]]), \
                 patch('menu_replay.send', side_effect=acknowledged), \
                 patch('menu_replay.time.monotonic', side_effect=itertools.count(0, 10)), patch('menu_replay.time.sleep'):
                result = replay(root, path, timeout=1000)
            self.assertEqual(calls, ['state0', 'state1'])
            self.assertEqual(len(result['optional_inputs']), 1)
            self.assertTrue(result['target_observed'])
            # Without the delay the retry follows the first send at once.
            calls.clear()
            del profile['optional_actions'][0]['delay_s']
            path.write_text(json.dumps(profile))
            with patch('menu_replay.owned', return_value={'elf_sha256': 'synthetic identity'}), \
                 patch('menu_replay.latest_frame', side_effect=[frames[0], frames[1], frames[2]]), \
                 patch('menu_replay.send', side_effect=acknowledged), patch('menu_replay.time.sleep'):
                result = replay(root, path, timeout=1000)
            self.assertEqual(calls, ['state0', 'state1'])
            for invalid in (True, '5', -1, 500, float('nan')):
                with self.subTest(delay=invalid):
                    profile['optional_actions'][0]['delay_s'] = invalid
                    path.write_text(json.dumps(profile))
                    with self.assertRaises(ValueError):
                        load_profile(path)

    def test_required_step_waits_for_its_min_delay_after_the_last_input(self):
        import menu_replay
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            frames = []
            for n, left in enumerate((5, 25, 60)):
                p = root / f'{n}.bmp'
                synthetic_bmp(p, left)
                frames.append(p)
            def state(n, **kw):
                return dict(reference=str(frames[n]), roi=[0, 0, 80, 40], label=f'state{n}', **kw)
            profile = dict(schema=1, elf_sha256='synthetic identity',
                           steps=[state(0, mask=0x4000, polls=4), state(1, mask=0x4000, polls=4, min_delay_s=25)],
                           target=state(2))
            path = root / 'route.json'
            path.write_text(json.dumps(profile))
            def gap_between_presses(frames_on_display):
                # The clock advances one second per read.
                sent = {}
                def acknowledged(run, reference, roi, mask, polls, label, **kwargs):
                    sent[label] = menu_replay.time.monotonic()
                    return dict(observed_frame=str(reference), acknowledged=True)
                with patch('menu_replay.owned', return_value={'elf_sha256': 'synthetic identity'}), \
                     patch('menu_replay.latest_frame', side_effect=frames_on_display), \
                     patch('menu_replay.send', side_effect=acknowledged), \
                     patch('menu_replay.time.monotonic', side_effect=itertools.count(0, 1)), patch('menu_replay.time.sleep'):
                    result = replay(root, path, timeout=1000)
                self.assertTrue(result['target_observed'])
                self.assertEqual(sorted(sent), ['state0', 'state1'])
                self.assertEqual(result['step_retries'], 0)
                return sent['state1'] - sent['state0']
            # The second screen is on display from the first poll after the first press.
            # Its press waits until 25 seconds passed after that press.
            self.assertGreaterEqual(gap_between_presses([frames[0]] + [frames[1]] * 30 + [frames[2]]), 25)
            del profile['steps'][1]['min_delay_s']
            path.write_text(json.dumps(profile))
            self.assertLess(gap_between_presses([frames[0], frames[1], frames[2]]), 25)
            for invalid in (True, '5', -1, 121, float('nan'), None):
                with self.subTest(min_delay_s=invalid):
                    profile['steps'][1]['min_delay_s'] = invalid
                    path.write_text(json.dumps(profile))
                    with self.assertRaises(ValueError):
                        load_profile(path)
            profile['optional_actions'] = [dict(state(1), mask=0x4000, polls=4, after_step=1, min_delay_s=5)]
            path.write_text(json.dumps(profile))
            with self.assertRaisesRegex(ValueError, 'min_delay_s'):
                load_profile(path)

    def test_historical_blind_six_press_recipe_is_rejected(self):
        # OPERATIONS' historical "7-press" recipe was actually six timed presses.
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'old.json'
            p.write_text(json.dumps([{'mask': m, 'delay': 15} for m in [0x4000] * 4 + [0x40, 0x4000]]))
            with self.assertRaisesRegex(ValueError, 'not a timed press list'):
                load_profile(p)

    def test_wrong_screen_cannot_match_and_missing_reference_is_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            a, b = root / 'a.bmp', root / 'b.bmp'
            synthetic_bmp(a, 10)
            synthetic_bmp(b, 45)
            state = dict(reference=str(a), roi=[0, 0, 80, 40], label='authored synthetic state')
            self.assertTrue(matches(a, state))
            self.assertFalse(matches(b, state))
            route = dict(schema=1, elf_sha256='synthetic identity',
                         steps=[dict(state, mask=0x4000, polls=4)], target=state)
            p = root / 'route.json'
            p.write_text(json.dumps(route))
            self.assertEqual(len(load_profile(p)['steps']), 1)
            route['steps'][0].pop('reference')
            p.write_text(json.dumps(route))
            with self.assertRaisesRegex(ValueError, 'no blind replay'):
                load_profile(p)

    def test_reused_pid_or_closed_run_rejects_input_ownership(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            exe = root / 'ms1_recomp.exe'
            launch = dict(pid=1, create_time=100., exe=str(exe), output=str(root),
                          environment={'PAD_FILE': str(root / 'pad.txt')})
            (root / 'launch.json').write_text(json.dumps(launch))
            (root / 'pad.txt').write_text('0\n')
            with patch('native_pad.psutil.Process') as factory:
                p = factory.return_value
                p.name.return_value = 'ms1_recomp.exe'
                p.exe.return_value = str(exe)
                p.create_time.return_value = 101.
                with self.assertRaisesRegex(ValueError, 'ownership changed'):
                    owned(root)
                p.create_time.return_value = 100.
                self.assertEqual(owned(root)['pid'], 1)
                (root / 'final.json').write_text('{}')
                with self.assertRaisesRegex(ValueError, 'not live'):
                    owned(root)
            self.assertEqual((root / 'pad.txt').read_text(), '0\n')

    def test_replay_advances_only_through_matching_observed_states(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            states = []
            for n, left in enumerate((10, 40, 60)):
                p = root / f'{n}.bmp'
                synthetic_bmp(p, left)
                states.append(dict(reference=str(p), roi=[0, 0, 80, 40], label=f'synthetic {n}'))
            profile = dict(schema=1, elf_sha256='synthetic identity',
                           steps=[dict(states[0], mask=0x4000, polls=4),
                                  dict(states[1], mask=0x40, polls=4)], target=states[2])
            path = root / 'route.json'
            path.write_text(json.dumps(profile))
            masks = []
            def acknowledged(run, reference, roi, mask, polls, label, **kwargs):
                masks.append(mask)
                return {'observed_frame': str(reference)}
            with patch('menu_replay.owned', return_value={'elf_sha256': 'synthetic identity'}), \
                 patch('menu_replay.latest_frame', side_effect=[Path(s['reference']) for s in states]), \
                 patch('menu_replay.send', side_effect=acknowledged), patch('menu_replay.time.sleep'):
                result = replay(root, path)
            self.assertEqual(masks, [0x4000, 0x40])
            self.assertTrue(result['target_observed'])
            self.assertFalse(result['graphics_correctness_verified'])
            self.assertTrue((root / 'draw-arm.txt').exists())

    def test_missed_step_retries_only_when_previous_screen_still_matches(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            step0, step0_again, step1, wrong, target = [root / f'{n}.bmp' for n in range(5)]
            for frame, left in zip((step0, step0_again, step1, wrong, target), (5, 5, 25, 42, 60)):
                synthetic_bmp(frame, left)
            def state(frame, **kw):
                return dict(reference=str(frame), roi=[0, 0, 80, 40], label=frame.stem, **kw)
            profile = dict(
                schema=1, elf_sha256='synthetic identity',
                steps=[state(step0, mask=0x4000, polls=4), state(step1, mask=0x40, polls=4)],
                target=state(target),
            )
            path = root / 'profile.json'
            path.write_text(json.dumps(profile))
            calls = []
            def acknowledged(run, reference, roi, mask, polls, label, **kwargs):
                calls.append((label, mask))
                return dict(observed_frame=str(kwargs.get('expected_frame', reference)), acknowledged=True)
            # step0 sent at t=0; step1 stays unreached while wrong frame (no blind retry) and
            # then a new capture of step0 (step0_again) arrives past retry_delay=6s -> retries once, then advances.
            frames = [step0, wrong, step0_again, step1, target]
            with patch('menu_replay.owned', return_value={'elf_sha256': 'synthetic identity'}), \
                 patch('menu_replay.latest_frame', side_effect=frames), \
                 patch('menu_replay.send', side_effect=acknowledged), \
                 patch('menu_replay.time.monotonic', side_effect=itertools.count(0, 5)), \
                 patch('menu_replay.time.sleep'):
                result = replay(root, path, timeout=100, retry_delay=6.0)
            self.assertEqual(calls, [('0', 0x4000), ('0-retry', 0x4000), ('2', 0x40)])
            self.assertEqual(result['step_retries'], 1)
            self.assertTrue(result['target_observed'])

    def test_last_step_gets_no_retry_while_its_screen_stays(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            step0, step1, step1_again, target = [root / f'{n}.bmp' for n in range(4)]
            for frame, left in zip((step0, step1, step1_again, target), (5, 25, 25, 60)):
                synthetic_bmp(frame, left)
            def state(frame, **kw):
                return dict(reference=str(frame), roi=[0, 0, 80, 40], label=frame.stem, **kw)
            profile = dict(
                schema=1, elf_sha256='synthetic identity',
                steps=[state(step0, mask=0x4000, polls=4), state(step1, mask=0x40, polls=4)],
                target=state(target),
            )
            path = root / 'profile.json'
            path.write_text(json.dumps(profile))
            calls = []
            def acknowledged(run, reference, roi, mask, polls, label, **kwargs):
                calls.append((label, mask))
                return dict(observed_frame=str(kwargs.get('expected_frame', reference)), acknowledged=True)
            # The press of the last step starts a load: its screen stays past retry_delay.
            # No second press may follow it.
            frames = [step0, step1, step1_again, target]
            with patch('menu_replay.owned', return_value={'elf_sha256': 'synthetic identity'}), \
                 patch('menu_replay.latest_frame', side_effect=frames), \
                 patch('menu_replay.send', side_effect=acknowledged), \
                 patch('menu_replay.time.monotonic', side_effect=itertools.count(0, 5)), \
                 patch('menu_replay.time.sleep'):
                result = replay(root, path, timeout=100, retry_delay=6.0)
            self.assertEqual(calls, [('0', 0x4000), ('1', 0x40)])
            self.assertEqual(result['step_retries'], 0)
            self.assertTrue(result['target_observed'])

    def test_retry_without_receipt_does_not_end_the_replay(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            step0, step0_again, step1, wrong, target = [root / f'{n}.bmp' for n in range(5)]
            for frame, left in zip((step0, step0_again, step1, wrong, target), (5, 5, 25, 42, 60)):
                synthetic_bmp(frame, left)
            def state(frame, **kw):
                return dict(reference=str(frame), roi=[0, 0, 80, 40], label=frame.stem, **kw)
            profile = dict(
                schema=1, elf_sha256='synthetic identity',
                steps=[state(step0, mask=0x4000, polls=4), state(step1, mask=0x40, polls=4)],
                target=state(target),
            )
            path = root / 'profile.json'
            path.write_text(json.dumps(profile))
            calls = []
            def acknowledged(run, reference, roi, mask, polls, label, **kwargs):
                calls.append((label, mask))
                if label.endswith('-retry'):
                    raise TimeoutError('Input receipt missing; do not retry blindly')
                return dict(observed_frame=str(kwargs.get('expected_frame', reference)), acknowledged=True)
            # The retry of step 0 gets no receipt (the game stopped polling the pad). The
            # replay goes on: the next step matches its screen and the target is reached.
            frames = [step0, wrong, step0_again, step1, target]
            with patch('menu_replay.owned', return_value={'elf_sha256': 'synthetic identity'}), \
                 patch('menu_replay.latest_frame', side_effect=frames), \
                 patch('menu_replay.send', side_effect=acknowledged), \
                 patch('menu_replay.time.monotonic', side_effect=itertools.count(0, 5)), \
                 patch('menu_replay.time.sleep'):
                result = replay(root, path, timeout=100, retry_delay=6.0)
            self.assertEqual(calls, [('0', 0x4000), ('0-retry', 0x4000), ('2', 0x40)])
            self.assertEqual(result['retry_receipt_missing'], 1)
            self.assertTrue(result['target_observed'])

    def test_restart_rejects_ambiguous_pause_selection_and_long_throttle(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            def screen(name, left):
                image = root / (name + '.bmp')
                synthetic_bmp(image, left)
                return dict(label=name, reference=str(image), roi=[0, 0, 80, 40], mode='contrast')
            play = dict(screen('play', 10), mask=0x4000, polls=4)
            route = dict(schema=1, elf_sha256='test', steps=[play], target=screen('hud', 20))
            plan = {'count': 2, 'continue': screen('resume', 30), 'restart': screen('restart', 50)}
            path = root / 'route.json'
            path.write_text(json.dumps(dict(route, race_restart=plan)))
            for key, other in [('continue', 'restart'), ('restart', 'continue')]:
                gates = load_profile(path)['race_restart']
                self.assertTrue(matches(plan[key]['reference'], gates[key]))
                self.assertFalse(matches(plan[key]['reference'], gates[other]))
            for invalid in [dict(plan, restart=plan['continue']), dict(plan, restart=None),
                            dict(plan, count=True), dict(plan, count=0), dict(plan, count=3)]:
                path.write_text(json.dumps(dict(route, race_restart=invalid)))
                with self.assertRaises(ValueError):
                    load_profile(path)
            path.write_text(json.dumps(dict(route, race_restart=plan, gameplay_hold=dict(mask=512, polls=60000))))
            with self.assertRaisesRegex(ValueError, 'blocks the pause'):
                load_profile(path)

    def test_pause_by_script_leaves_the_start_press_to_the_pad_script(self):
        # PAD_SCRIPT_CLOCK=plan pressed START at a tick of the plan. The pause menu
        # stops that clock, so the driver waits for the Continue screen and sends
        # the rest through PAD_FILE. Without the key the driver presses START.
        from race_restart import repeat
        with tempfile.TemporaryDirectory() as d:
            run = Path(d)
            log, err = run / 'native.log', run / 'native.err'
            first = (b'[dt5] countdown start gfm=0x1 ticks=90\n'
                     b'[dt5] countdown end frames=91 wall_ms=3500\n')
            racing = (b'GAME_MODE_PRE_RESTART_RACE GAME_MODE_INIT_COUNTDOWN '
                      b'GAME_MODE_COUNTDOWN_321 GAME_MODE_RACING\n')
            steps = (b'[vstep] t=1 frames=1 mode=2 car=1 bike=1 heat=1\n' * 4)
            log.write_bytes(b'GAME_MODE_RACING\n')
            err.write_bytes(first)
            def screen(name, left):
                image = run / (name + '.bmp')
                synthetic_bmp(image, left)
                return dict(label=name, reference=str(image), roi=[0, 0, 80, 40], mode='contrast')
            hud, cont, rest = screen('hud', 10), screen('continue', 30), screen('restart', 50)
            pause = {'count': 1, 'observe': 0, 'continue': cont, 'restart': rest,
                     'pause_by_script': True}
            path = run / 'route.json'
            play = dict(hud, label='play', mask=0x4000, polls=4)
            route = dict(schema=1, elf_sha256='test', steps=[play], target=hud, race_restart=pause)
            path.write_text(json.dumps(route))
            self.assertTrue(load_profile(path)['race_restart']['pause_by_script'])
            path.write_text(json.dumps(dict(route, race_restart=dict(pause, pause_by_script='yes'))))
            with self.assertRaisesRegex(ValueError, 'pause_by_script'):
                load_profile(path)
            for pressed, expected in [(False, [('continue', None), ('continue', 0x0040)]),
                                      (True, [('Pause race', 0x0008), ('continue', 0x0040)])]:
                log.write_bytes(b'GAME_MODE_RACING\n')
                err.write_bytes(first)
                calls = []
                clock = itertools.count(0, 0.5)
                def gate(target, state, deadline, mask=None, other=None):
                    calls.append((state['label'], mask))
                    if state is rest and mask == 0x4000:
                        with err.open('ab') as stream:
                            stream.write(first)
                        with log.open('ab') as stream:
                            stream.write(racing)
                    return f'frame{len(calls)}'
                def throttle(target, mask, polls, label):
                    return {'acknowledged': True}
                def slept(seconds):
                    # The race prints its vehicle samples after the throttle receipt.
                    with err.open('ab') as stream:
                        stream.write(steps)
                frames = itertools.chain(['grid-old'], itertools.repeat('grid-new'))
                with patch('race_restart._gate', side_effect=gate), \
                     patch('race_restart.time.monotonic', side_effect=lambda: next(clock)), \
                     patch('race_restart.time.sleep', side_effect=slept), \
                     patch('race_restart.native_pad.owned', return_value={}), \
                     patch('race_restart.native_pad.latest_frame', side_effect=frames), \
                     patch('race_restart.native_pad.hold', side_effect=throttle):
                    repeat(run, hud, pause, 1, 1000, observe=1, pause_press=pressed)
                self.assertEqual(calls[:2], expected)
                self.assertEqual([mask for label, mask in calls if mask == 0x0008],
                                 [0x0008] if pressed else [])
                self.assertEqual(calls[-2:], [('hud', None), ('hud', None)])
                self.assertEqual(len((run / 'restarts.jsonl').read_text().splitlines()),
                                 1 if not pressed else 2)

    def test_gameplay_hold_key_loads_and_rejects_invalid_forms(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            frame = root / 'state.bmp'
            synthetic_bmp(frame, 25)
            state = dict(reference=str(frame), roi=[0, 0, 80, 40], label='synthetic state')
            route = dict(schema=1, elf_sha256='synthetic identity',
                         steps=[dict(state, mask=0x4000, polls=4)], target=state)
            path = root / 'route.json'
            path.write_text(json.dumps(route))
            self.assertNotIn('gameplay_hold', load_profile(path))
            for valid in (dict(mask=0x0200, polls=60000), dict(mask=0x0200, polls=1),
                          dict(mask=0x0200, polls=600000)):
                with self.subTest(hold=valid):
                    path.write_text(json.dumps(dict(route, gameplay_hold=valid)))
                    self.assertEqual(load_profile(path)['gameplay_hold'], valid)
            for invalid in (dict(mask=0x4000, polls=60000), dict(mask=0x0200, polls=0),
                            dict(mask=0x0200, polls=600001), dict(mask=0x0200, polls=-1),
                            dict(mask=-512, polls=60000), [0x0200, 60000], '0x0200 60000',
                            dict(polls=60000), dict(mask=0x0200), dict(mask='0x0200', polls=60000)):
                with self.subTest(invalid=invalid):
                    path.write_text(json.dumps(dict(route, gameplay_hold=invalid)))
                    with self.assertRaises(ValueError):
                        load_profile(path)

    def test_replay_holds_the_throttle_once_after_the_last_required_step(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            states = []
            for n, left in enumerate((10, 40, 60)):
                p = root / f'{n}.bmp'
                synthetic_bmp(p, left)
                states.append(dict(reference=str(p), roi=[0, 0, 80, 40], label=f'synthetic {n}'))
            profile = dict(schema=1, elf_sha256='synthetic identity',
                           steps=[dict(states[0], mask=0x4000, polls=4),
                                  dict(states[1], mask=0x40, polls=4)], target=states[2],
                           gameplay_hold=dict(mask=0x0200, polls=60000))
            path = root / 'route.json'
            path.write_text(json.dumps(profile))
            calls = []
            def acknowledged(run, reference, roi, mask, polls, label, **kwargs):
                calls.append(('send', label))
                return dict(observed_frame=str(reference), acknowledged=True)
            def held(run, mask, polls, label):
                calls.append(('hold', mask, polls, label))
                return dict(label=label, mask=f'0x{mask:04X}', polls=polls, acknowledged=True,
                            gameplay_hold=True)
            def run_replay():
                with patch('menu_replay.owned', return_value={'elf_sha256': 'synthetic identity'}), \
                     patch('menu_replay.latest_frame', side_effect=[Path(s['reference']) for s in states]), \
                     patch('menu_replay.send', side_effect=acknowledged), \
                     patch('menu_replay.hold', side_effect=held), patch('menu_replay.time.sleep'):
                    return replay(root, path)
            result = run_replay()
            self.assertEqual(calls, [('send', 'synthetic 0'), ('send', 'synthetic 1'),
                                     ('hold', 0x0200, 60000, 'gameplay-hold')])
            self.assertEqual(result['gameplay_hold']['label'], 'gameplay-hold')
            self.assertTrue(result['target_observed'])
            calls.clear()
            del profile['gameplay_hold']
            path.write_text(json.dumps(profile))
            result = run_replay()
            self.assertEqual([kind for kind, *_ in calls], ['send', 'send'])
            self.assertNotIn('gameplay_hold', result)

    def test_replay_holds_the_throttle_after_the_stalled_last_step(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            first, loaded, stalled, target = [root / f'{n}.bmp' for n in range(4)]
            for frame, left in zip((first, loaded, stalled, target), (10, 25, 36, 58)):
                synthetic_bmp(frame, left)
            def state(frame, **kw):
                return dict(reference=str(frame), roi=[0, 0, 80, 40], mode='pixels', **kw)
            profile = dict(schema=1, elf_sha256='synthetic identity',
                           steps=[state(first, label='class', mask=0x4000, polls=4),
                                  state(loaded, label='race-confirmation', mask=0x4000, polls=4,
                                        stall=state(stalled, after_s=10))],
                           target=state(target, label='race'),
                           gameplay_hold=dict(mask=0x0200, polls=60000))
            path = root / 'route.json'
            path.write_text(json.dumps(profile))
            clock = itertools.count(0, 5)
            calls = []
            def acknowledged(run, reference, *args, **kw):
                calls.append(('send', kw.get('expected_frame')))
                return dict(observed_frame=reference, acknowledged=True)
            def held(run, mask, polls, label):
                calls.append(('hold', mask, polls, label))
                return dict(label=label, acknowledged=True, gameplay_hold=True)
            os.utime(stalled, (time.time() - 60, time.time() - 60))
            with patch('menu_replay.owned', return_value={'elf_sha256': 'synthetic identity'}), \
                 patch('menu_replay.latest_frame', side_effect=[first, stalled, stalled, target]), \
                 patch('menu_replay.send', side_effect=acknowledged), \
                 patch('menu_replay.hold', side_effect=held), \
                 patch('menu_replay.time.monotonic', side_effect=lambda: next(clock)), \
                 patch('menu_replay.time.sleep'):
                result = replay(root, path)
            self.assertEqual([kind for kind, *_ in calls], ['send', 'send', 'hold'])
            self.assertEqual(calls[-1], ('hold', 0x0200, 60000, 'gameplay-hold'))
            self.assertEqual(len(result['stalled_inputs']), 1)
            self.assertEqual(result['gameplay_hold']['label'], 'gameplay-hold')
            self.assertTrue(result['target_observed'])


if __name__ == '__main__':
    unittest.main()
