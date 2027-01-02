"""Payload-free #149 checks of profile admission, the build wrapper and launcher.

Run: python scripts/check_runtime_profile.py (psutil from requirements.txt).
Optional historical source check: --historical-runtime PATH_TO_PINNED_TOOLKIT, or
--fetch-historical to fetch just its capability source (explicit skip if unreachable).
Native process creation and compilation are intercepted; no game runs.
"""
import argparse
from contextlib import ExitStack, redirect_stderr, redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import project
import run as launcher
import target_profile
import runtime_profile as profile

ROOT = Path(__file__).resolve().parents[1]
HISTORICAL_ROOT = None
HISTORICAL_BLOB = '506da3f99dbfa7576dda3d0d53d9d859643e54fb'
CURATED = 'void authored(void) { if (getenv("SPU_PM_INTERP")) return; }\n'
UNSUPPORTED = 'void authored(void) { return; }\n'


class ExecutionProfileTests(unittest.TestCase):
    def setUp(self):
        base = ROOT / 'temp/self-tests/runtime-profile'
        base.mkdir(parents=True, exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(prefix='authored-', dir=base)
        self.root = Path(self.tmp.name)
        self.addCleanup(self.cleanup_owned, base.resolve())
        self.exe = self.root / 'build/native/ms1_recomp.exe'
        self.exe.parent.mkdir(parents=True)
        self.exe.write_bytes(b'authored inert executable identity; never executed')
        self.cfg = {k: self.root / k for k in ('elf', 'ffmpeg', 'userdata', 'disc', 'generated')}
        self.cfg['elf'].write_bytes(b'authored target identity; no original program')
        self.source = self.root / 'vendor/ps3recomp'
        self.write_source(self.source, CURATED)
        self.record = dict(path=str(self.exe), sha256=hashlib.sha256(self.exe.read_bytes()).hexdigest(),
                           elf_sha256=hashlib.sha256(self.cfg['elf'].read_bytes()).hexdigest(),
                           **profile.runtime_identity(self.source))
        self.save_record()

    def cleanup_owned(self, base):
        if self.root.resolve().parent != base or self.root.is_symlink() or getattr(self.root, 'is_junction', lambda: False)():
            raise RuntimeError('refusing cleanup outside the owned test directory')
        self.tmp.cleanup()

    def write_source(self, root, text):
        path = root / profile.CAPABILITY_SOURCE
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')

    def save_record(self):
        (self.exe.parent / 'build_identity.json').write_text(json.dumps(self.record), encoding='utf-8')

    def launch(self, *options):
        self.calls = []
        self.prune = Mock(side_effect=getattr(self, 'prune_effect', None))
        child = SimpleNamespace(pid=2147483647, returncode=0, poll=lambda: 0, terminate=Mock(), wait=Mock())
        self.child = child
        def boundary(*args, **kwargs):
            self.calls.append((args, kwargs))
            return child
        with ExitStack() as stack:
            for obj, name, value in [
                (launcher, 'ROOT', self.root), (launcher, 'config', lambda: self.cfg),
                (launcher.psutil, 'process_iter', lambda *a: []),
                (launcher.psutil, 'disk_usage', lambda *a: SimpleNamespace(free=32*1024**3)),
                (launcher.psutil, 'Process', lambda *a: SimpleNamespace(create_time=lambda: 123.5)),
                (launcher.subprocess, 'Popen', boundary),
                (launcher.subprocess, 'STARTUPINFO', lambda: SimpleNamespace(dwFlags=0)),
                (launcher.subprocess, 'STARTF_USESHOWWINDOW', 1),
                (launcher.subprocess, 'CREATE_NO_WINDOW', 0),
            ]:
                stack.enter_context(patch.object(obj, name, value, create=True))
            stack.enter_context(patch('prune_runs.automatic', self.prune))
            stack.enter_context(patch('prune_latest_runs.automatic'))
            stack.enter_context(patch.object(sys, 'argv', ['run.py', '--seconds', '1', *options]))
            stack.enter_context(patch.dict(os.environ, {'SPU_PM_INTERP': '1', 'SPU_WP': '1',
                                                      'SPU_PM_UNKNOWN_RESUME': '1', 'FLOW_FSDBG': '1'}))
            with redirect_stdout(io.StringIO()):
                launcher.main()
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.calls[0][0][0], [str(self.exe.resolve()), str(self.cfg['elf'])])
        paths = list((self.root / 'temp/runs').glob('*/launch.json'))
        self.assertEqual(len(paths), 1)
        launch = json.loads(paths[0].read_text())
        final = json.loads(paths[0].with_name('final.json').read_text())
        for key in ('execution_profile', 'execution_environment', 'build_identity', 'exe_sha256'):
            self.assertEqual(launch[key], final[key])
        return launch, self.calls[0][1]['env']

    @staticmethod
    def camera_bindings(*contracts):
        return [dict(symbol=c.symbol, reference_body_sha256=c.body_sha256) for c in contracts]

    def test_rider_lean_requires_verified_steer_weights(self):
        from native_game_binding import STEER_WEIGHTS, VEHICLE_CAMERA
        weights, vehicle = self.camera_bindings(STEER_WEIGHTS, VEHICLE_CAMERA)
        option = ('--rider-lean-time', '1')
        required = '--rider-lean-time 1 requires'
        self.record.update(frame_time=True)
        self.save_record()
        self.rejected(required, *option)
        wrong_body = dict(weights, reference_body_sha256=vehicle['reference_body_sha256'])
        wrong_symbol = dict(weights, symbol=vehicle['symbol'])
        for entries in (None, [], [None], [wrong_body], [wrong_symbol], [wrong_body, wrong_symbol]):
            with self.subTest(entries=entries):
                self.record.update(native_world_binding={'bindings': entries})
                self.save_record()
                self.rejected(required, *option)
        for frame_time in (False, '0'):
            self.record.update(frame_time=frame_time, native_world_binding={'bindings': [weights]})
            self.save_record()
            self.rejected(required, *option)
        self.record.update(frame_time=True)
        self.save_record()
        launch, env = self.launch(*option)
        for settings in (env, launch['environment']):
            self.assertEqual(settings['MS_RIDER_LEAN_TIME'], '1')
            self.assertNotIn('MS_CAMERA_FOLLOW_TIME', settings)
            self.assertNotIn('MS_CAMERA_PATH_TIME', settings)

    def test_rider_lean_and_camera_follow_require_all_three_hooks(self):
        from native_game_binding import STEER_WEIGHTS, VEHICLE_CAMERA, FIXED_CAMERA
        weights, vehicle, fixed = self.camera_bindings(STEER_WEIGHTS, VEHICLE_CAMERA, FIXED_CAMERA)
        options = ('--rider-lean-time', '1', '--camera-follow-time', '1')
        for entries, missing in (([vehicle, fixed], 'rider-lean'), ([weights, vehicle], 'camera-follow'),
                                 ([weights, fixed], 'camera-follow')):
            with self.subTest(entries=entries):
                self.record.update(frame_time=True, native_world_binding={'bindings': entries})
                self.save_record()
                self.rejected(f'--{missing}-time 1 requires', *options)
        self.record.update(native_world_binding={'bindings': [weights, vehicle, fixed]})
        self.save_record()
        self.rejected('--camera-path-time 1 requires', *options, '--camera-path-time', '1')
        launch, env = self.launch(*options)
        for settings in (env, launch['environment']):
            self.assertEqual(settings['MS_RIDER_LEAN_TIME'], '1')
            self.assertEqual(settings['MS_CAMERA_FOLLOW_TIME'], '1')

    def test_rider_lean_rejects_stale_executable(self):
        self.exe.write_bytes(b'changed executable')
        self.rejected('executable does not match', '--rider-lean-time', '1')

    def test_rider_lean_default_clears_inherited_setting(self):
        with patch.dict(os.environ, {'MS_RIDER_LEAN_TIME': '1'}):
            launch, env = self.launch()
        for settings in (env, launch['environment']):
            self.assertNotIn('MS_RIDER_LEAN_TIME', settings)

    def test_rider_lean_off_needs_no_hooks(self):
        with patch.dict(os.environ, {'MS_RIDER_LEAN_TIME': '1'}):
            launch, env = self.launch('--rider-lean-time', '0')
        for settings in (env, launch['environment']):
            self.assertNotIn('MS_RIDER_LEAN_TIME', settings)

    def test_camera_path_requires_verified_location(self):
        from native_game_binding import CAMERA_LOCATION, VEHICLE_CAMERA
        location, vehicle = self.camera_bindings(CAMERA_LOCATION, VEHICLE_CAMERA)
        option = ('--camera-path-time', '1')
        required = '--camera-path-time 1 requires'
        self.record.update(frame_time=True)
        self.save_record()
        self.rejected(required, *option)
        wrong_body = dict(location, reference_body_sha256=vehicle['reference_body_sha256'])
        wrong_symbol = dict(location, symbol=vehicle['symbol'])
        for entries in (None, [], [None], [wrong_body], [wrong_symbol], [wrong_body, wrong_symbol]):
            with self.subTest(entries=entries):
                self.record.update(native_world_binding={'bindings': entries})
                self.save_record()
                self.rejected(required, *option)
        self.record.update(frame_time=False, native_world_binding={'bindings': [location]})
        self.save_record()
        self.rejected(required, *option)
        self.record.update(frame_time=True)
        self.save_record()
        launch, env = self.launch(*option)
        for settings in (env, launch['environment']):
            self.assertEqual(settings['MS_CAMERA_PATH_TIME'], '1')
            self.assertNotIn('MS_CAMERA_FOLLOW_TIME', settings)

    def test_camera_path_and_follow_require_all_three_hooks(self):
        from native_game_binding import CAMERA_LOCATION, VEHICLE_CAMERA, FIXED_CAMERA
        location, vehicle, fixed = self.camera_bindings(CAMERA_LOCATION, VEHICLE_CAMERA, FIXED_CAMERA)
        options = ('--camera-path-time', '1', '--camera-follow-time', '1')
        for entries, missing in (([vehicle, fixed], 'path'), ([location, vehicle], 'follow'),
                                 ([location, fixed], 'follow')):
            with self.subTest(entries=entries):
                self.record.update(frame_time=True, native_world_binding={'bindings': entries})
                self.save_record()
                self.rejected(f'--camera-{missing}-time 1 requires', *options)
        self.record.update(native_world_binding={'bindings': [location, vehicle, fixed]})
        self.save_record()
        launch, env = self.launch(*options)
        for settings in (env, launch['environment']):
            self.assertEqual(settings['MS_CAMERA_PATH_TIME'], '1')
            self.assertEqual(settings['MS_CAMERA_FOLLOW_TIME'], '1')

    def test_camera_shake_requires_verified_hook(self):
        from native_game_binding import CAMERA_SHAKE
        shake, = self.camera_bindings(CAMERA_SHAKE)
        option = ('--camera-shake-time', '1')
        required = '--camera-shake-time 1 requires'
        self.record.update(frame_time=True)
        self.save_record()
        self.rejected(required, *option)
        wrong_body = dict(shake, reference_body_sha256='0' * 64)
        wrong_symbol = dict(shake, symbol='other')
        for entries in (None, [], [None], [wrong_body], [wrong_symbol], [wrong_body, wrong_symbol]):
            with self.subTest(entries=entries):
                self.record.update(native_world_binding={'bindings': entries})
                self.save_record()
                self.rejected(required, *option)
        for frame_time in (False, '0'):
            self.record.update(frame_time=frame_time, native_world_binding={'bindings': [shake]})
            self.save_record()
            self.rejected(required, *option)
        self.record.update(frame_time=True)
        self.save_record()
        launch, env = self.launch(*option)
        for settings in (env, launch['environment']):
            self.assertEqual(settings['MS_CAMERA_SHAKE_TIME'], '1')
            self.assertNotIn('MS_CAMERA_FOLLOW_TIME', settings)
            self.assertNotIn('MS_CAMERA_PATH_TIME', settings)

    def test_camera_shake_and_follow_require_all_three_hooks(self):
        from native_game_binding import VEHICLE_CAMERA, FIXED_CAMERA, CAMERA_SHAKE
        vehicle, fixed, shake = self.camera_bindings(VEHICLE_CAMERA, FIXED_CAMERA, CAMERA_SHAKE)
        options = ('--camera-follow-time', '1', '--camera-shake-time', '1')
        for entries, missing in (([vehicle, fixed], 'shake'), ([vehicle, shake], 'follow'),
                                 ([fixed, shake], 'follow')):
            with self.subTest(entries=entries):
                self.record.update(frame_time=True, native_world_binding={'bindings': entries})
                self.save_record()
                self.rejected(f'--camera-{missing}-time 1 requires', *options)
        self.record.update(native_world_binding={'bindings': [vehicle, fixed, shake]})
        self.save_record()
        self.rejected('--camera-path-time 1 requires', *options, '--camera-path-time', '1')
        launch, env = self.launch(*options)
        for settings in (env, launch['environment']):
            self.assertEqual(settings['MS_CAMERA_FOLLOW_TIME'], '1')
            self.assertEqual(settings['MS_CAMERA_SHAKE_TIME'], '1')

    def test_camera_shake_rejects_stale_executable(self):
        self.exe.write_bytes(b'changed executable')
        self.rejected('executable does not match', '--camera-shake-time', '1')

    def test_camera_shake_default_clears_inherited_setting(self):
        with patch.dict(os.environ, {'MS_CAMERA_SHAKE_TIME': '1'}):
            launch, env = self.launch()
        for settings in (env, launch['environment']):
            self.assertNotIn('MS_CAMERA_SHAKE_TIME', settings)

    def test_camera_shake_off_needs_no_hooks(self):
        with patch.dict(os.environ, {'MS_CAMERA_SHAKE_TIME': '1'}):
            launch, env = self.launch('--camera-shake-time', '0')
        for settings in (env, launch['environment']):
            self.assertNotIn('MS_CAMERA_SHAKE_TIME', settings)

    def test_camera_follow_requires_both_verified_hooks(self):
        from native_game_binding import VEHICLE_CAMERA, FIXED_CAMERA
        vehicle, fixed = self.camera_bindings(VEHICLE_CAMERA, FIXED_CAMERA)
        option = ('--camera-follow-time', '1')
        required = '--camera-follow-time 1 requires'
        self.rejected(required, *option)
        for entries in ([vehicle], [fixed], [vehicle, dict(fixed, reference_body_sha256='0' * 64)]):
            self.record.update(frame_time=True, native_world_binding={'bindings': entries})
            self.save_record()
            self.rejected(required, *option)
        self.record.update(frame_time=False, native_world_binding={'bindings': [vehicle, fixed]})
        self.save_record()
        self.rejected(required, *option)
        self.record.update(frame_time=True)
        self.save_record()
        launch, env = self.launch(*option)
        self.assertEqual(env['MS_CAMERA_FOLLOW_TIME'], '1')
        self.assertEqual(launch['environment']['MS_CAMERA_FOLLOW_TIME'], '1')

    def test_camera_log_requires_both_verified_hooks(self):
        from native_game_binding import VEHICLE_CAMERA, FIXED_CAMERA
        vehicle, fixed = self.camera_bindings(VEHICLE_CAMERA, FIXED_CAMERA)
        option, required = ('--camera-log', '1'), '--camera-log 1 requires'
        self.rejected(required, *option)
        for entries in ([vehicle], [fixed]):
            self.record.update(frame_time=True, native_world_binding={'bindings': entries})
            self.save_record()
            self.rejected(required, *option)
        self.record.update(native_world_binding={'bindings': [vehicle, fixed]})
        self.save_record()
        launch, env = self.launch(*option)
        for settings in (env, launch['environment']):
            self.assertEqual(settings['MS_CAMERA_LOG'], '1')
            self.assertNotIn('MS_CAMERA_FOLLOW_TIME', settings)

    def test_camera_log_off_clears_inherited_setting(self):
        with patch.dict(os.environ, {'MS_CAMERA_LOG': '1'}):
            launch, env = self.launch()
        for settings in (env, launch['environment']):
            self.assertNotIn('MS_CAMERA_LOG', settings)

    def test_camera_switches_reject_stale_executable(self):
        self.exe.write_bytes(b'changed executable')
        self.rejected('executable does not match', '--camera-log', '1')
        self.rejected('executable does not match', '--camera-follow-time', '1')
        self.rejected('executable does not match', '--camera-path-time', '1')

    def test_camera_defaults_clear_inherited_settings(self):
        with patch.dict(os.environ, {'MS_CAMERA_FOLLOW_TIME': '1', 'MS_CAMERA_PATH_TIME': '1'}):
            launch, env = self.launch()
        for settings in (env, launch['environment']):
            self.assertNotIn('MS_CAMERA_FOLLOW_TIME', settings)
            self.assertNotIn('MS_CAMERA_PATH_TIME', settings)

    def test_camera_switches_off_need_no_hooks(self):
        with patch.dict(os.environ, {'MS_CAMERA_FOLLOW_TIME': '1', 'MS_CAMERA_PATH_TIME': '1'}):
            launch, env = self.launch('--camera-follow-time', '0', '--camera-path-time', '0')
        for settings in (env, launch['environment']):
            self.assertNotIn('MS_CAMERA_FOLLOW_TIME', settings)
            self.assertNotIn('MS_CAMERA_PATH_TIME', settings)

    def test_ai_steer_time_requires_all_three_verified_hooks(self):
        from native_game_binding import AI_ACTION, AI_AVOIDANCE, AI_DRIVER_UPDATE
        bindings = self.camera_bindings(AI_ACTION, AI_AVOIDANCE, AI_DRIVER_UPDATE)
        option = ('--ai-steer-time', '1')
        required = '--ai-steer-time 1 requires'
        self.record.update(frame_time=True)
        self.save_record()
        self.rejected(required, *option)
        for entries in (None, [], [None]):
            with self.subTest(entries=entries):
                self.record.update(native_world_binding={'bindings': entries})
                self.save_record()
                self.rejected(required, *option)
        for index, entry in enumerate(bindings):
            others = bindings[:index] + bindings[index + 1:]
            wrong_body = dict(entry, reference_body_sha256=others[0]['reference_body_sha256'])
            wrong_symbol = dict(entry, symbol=others[0]['symbol'])
            for extra in ([], [wrong_body], [wrong_symbol], [wrong_body, wrong_symbol]):
                with self.subTest(missing=entry['symbol'], extra=extra):
                    self.record.update(native_world_binding={'bindings': others + extra})
                    self.save_record()
                    self.rejected(required, *option)
        self.record.update(frame_time=False, native_world_binding={'bindings': bindings})
        self.save_record()
        self.rejected(required, *option)
        self.record.update(frame_time=True)
        self.save_record()
        launch, env = self.launch(*option)
        for settings in (env, launch['environment']):
            self.assertEqual(settings['MS_AI_STEER_TIME'], '1')
            self.assertNotIn('MS_CAMERA_FOLLOW_TIME', settings)

    def test_ai_steer_time_rejects_stale_executable(self):
        self.exe.write_bytes(b'changed executable')
        self.rejected('executable does not match', '--ai-steer-time', '1')

    def test_ai_steer_time_default_clears_inherited_setting(self):
        with patch.dict(os.environ, {'MS_AI_STEER_TIME': '1'}):
            launch, env = self.launch()
        for settings in (env, launch['environment']):
            self.assertNotIn('MS_AI_STEER_TIME', settings)

    def test_ai_steer_time_off_needs_no_hooks(self):
        with patch.dict(os.environ, {'MS_AI_STEER_TIME': '1'}):
            launch, env = self.launch('--ai-steer-time', '0')
        for settings in (env, launch['environment']):
            self.assertNotIn('MS_AI_STEER_TIME', settings)

    def test_wait_profile_default_clears_inherited_selectors(self):
        with patch.dict(os.environ, {'MS_NATIVE_JOB_WAIT_PROFILE': '1',
                                     'MS_NATIVE_JOB_WAIT': '0'}):
            launch, env = self.launch()
        self.assertIsNone(env.get('MS_NATIVE_JOB_WAIT_PROFILE'))
        self.assertIsNone(env.get('MS_NATIVE_JOB_WAIT'))
        self.assertFalse(launch['profile_job_waits'])

    def test_wait_profile_records_selected_capability(self):
        self.record.update(native_job_wait=True, native_job_wait_profile=True)
        self.save_record()
        launch, env = self.launch('--profile-job-waits')
        self.assertEqual(env['MS_NATIVE_JOB_WAIT_PROFILE'], '1')
        self.assertEqual(env['MS_NATIVE_JOB_WAIT'], '1')
        self.assertEqual(launch['environment']['MS_NATIVE_JOB_WAIT_PROFILE'], '1')
        self.assertTrue(launch['profile_job_waits'])

    def test_wait_profile_requires_selected_capability(self):
        self.record.update(native_job_wait=True)
        self.save_record()
        self.rejected('Job wait profiling requires', '--profile-job-waits')

    def test_wait_profile_admits_verified_legacy_adapter(self):
        self.record.update(native_job_wait=True, native_world_sources_sha256={
            'src\\motorstorm\\job_wait_adapter.cpp':
                '130a5ecc9913fbdcfce80080643aa403e0c4c86bc2e9e62fc2e7f2c5e32bc1f1'})
        self.save_record()
        launch, env = self.launch('--profile-job-waits')
        self.assertEqual(env['MS_NATIVE_JOB_WAIT_PROFILE'], '1')
        self.assertTrue(launch['profile_job_waits'])

    def test_wait_profile_rejects_disabled_or_unknown_adapter(self):
        baseline = self.record.copy()
        for metadata in (
                dict(native_job_wait=False, native_job_wait_profile=True),
                dict(native_job_wait=True, native_job_wait_profile=False),
                dict(native_job_wait=True, native_world_sources_sha256={
                    'src/motorstorm/job_wait_adapter.cpp': '0' * 64})):
            self.record = dict(baseline, **metadata)
            self.save_record()
            self.rejected('Job wait profiling requires', '--profile-job-waits')

    def test_capture_disabled_clears_inherited_directory(self):
        with patch.dict(os.environ, {'MS_JOB_CAPTURE_DIR': 'unowned-directory',
                                     'MS_JOB_CAPTURE_EXECUTION_PCS': '0x30b0'}):
            launch, env = self.launch()
        self.assertNotIn('MS_JOB_CAPTURE_DIR', env)
        self.assertNotIn('MS_JOB_CAPTURE_EXECUTION_PCS', env)
        self.assertFalse(launch['capture_jobs'])

    def test_capture_execution_filter_records_selected_pcs(self):
        self.record.update(job_capture=True, queue_call_observation=True,
                           job_capture_execution_filter=True)
        self.save_record()
        with patch.dict(os.environ, {'MS_JOB_CAPTURE_EXECUTION_PCS': '0x4'}):
            launch, env = self.launch('--capture-jobs', '--job-capture-execution-pc', '0x30b0',
                                      '--job-capture-execution-pc', '0x3180')
        expected = '0x30b0,0x3180'
        self.assertEqual(env['MS_JOB_CAPTURE_EXECUTION_PCS'], expected)
        self.assertEqual(launch['environment']['MS_JOB_CAPTURE_EXECUTION_PCS'], expected)
        self.assertEqual(launch['job_capture_execution_pcs'], [0x30b0, 0x3180])

    def test_capture_execution_filter_requires_capability(self):
        self.record.update(job_capture=True, queue_call_observation=True)
        self.save_record()
        self.rejected('Execution PC filter requires', '--capture-jobs',
                      '--job-capture-execution-pc', '0x3180')

    def test_capture_execution_filter_rejects_invalid_selection(self):
        for pc in ('-4', '3', '0x40000'):
            self.rejected('Execution PC selection requires', '--capture-jobs',
                          '--job-capture-execution-pc', pc)
        self.rejected('Execution PC selection requires', '--job-capture-execution-pc', '4')
        self.rejected('Execution PC selection requires', '--capture-jobs',
                      *['--job-capture-execution-pc=4'] * 33)

    def test_capture_requires_selected_build(self):
        self.rejected('Job capture requires a matching', '--capture-jobs')

    def test_capture_records_owned_directory(self):
        self.record.update(job_capture=True, queue_call_observation=True)
        self.save_record()
        with patch.dict(os.environ, {'MS_JOB_CAPTURE_DIR': 'unowned-directory'}):
            launch, env = self.launch('--capture-jobs')
        expected = str(Path(launch['output']) / 'job-capture')
        self.assertEqual(env['MS_JOB_CAPTURE_DIR'], expected)
        self.assertEqual(launch['environment']['MS_JOB_CAPTURE_DIR'], expected)
        self.assertTrue(launch['capture_jobs'])
        self.assertTrue(Path(expected).is_dir())

    def test_capture_requires_queue_binding(self):
        self.record['job_capture'] = True
        self.save_record()
        self.rejected('Job capture requires a matching', '--capture-jobs')

    def test_capture_duration_requires_replay(self):
        self.rejected('job-capture-seconds requires', '--capture-jobs', '--job-capture-seconds', '0.1')

    def rejected(self, message, *options):
        with self.assertRaisesRegex(SystemExit, message):
            self.launch(*options)
        self.assertEqual(self.calls, [])
        self.prune.assert_not_called()
        self.assertFalse((self.root / 'temp/runs').exists())

    def test_actual_curated_source_supports_baseline(self):
        self.assertIs(profile.runtime_capabilities(ROOT / 'vendor/ps3recomp')['policy_interpreter'], True)

    def test_comments_do_not_advertise_support(self):
        self.write_source(self.source, '// getenv("SPU_PM_INTERP")\n/* getenv("SPU_PM_INTERP") */\n' + UNSUPPORTED)
        self.assertEqual(profile.runtime_capabilities(self.source), {'policy_interpreter': False})

    def test_default_baseline_exact_environment_and_record(self):
        record, env = self.launch()
        expected = {'SPU_PM_INTERP': '1', 'SPU_PROBE_INTERP': '0', **{k: '0' for k in profile.DISABLED_PROBES}}
        self.assertEqual({k: v for k, v in env.items() if k.startswith('SPU_')}, expected)
        self.assertNotIn('FLOW_FSDBG', env)
        self.assertEqual(record['execution_profile'], 'baseline-interpreter')
        self.assertEqual(record['execution_environment'], expected)
        self.assertEqual(record['build_identity'], self.record)
        self.assertEqual(record['exe_sha256'], self.record['sha256'])
        self.assertEqual(record['elf_sha256'], self.record['elf_sha256'])
        self.assertTrue(record['muted'])
        for key, value in expected.items():
            self.assertEqual(record['environment'][key], value)

    def check_compressor_block_selection(self, mode):
        # The build must carry the leaf for any mode above 0 (rule of the
        # selected, flag and description loop in scripts/run.py).
        self.record['native_compressor_block'] = mode != '0'
        self.save_record()
        with patch.dict(os.environ, {'MS_NATIVE_COMPRESSOR_BLOCK': 'inherited'}):
            record, env = self.launch('--native-compressor-block', mode)
        self.assertEqual(env['MS_NATIVE_COMPRESSOR_BLOCK'], mode)
        self.assertEqual(record['environment']['MS_NATIVE_COMPRESSOR_BLOCK'], mode)
        self.assertEqual(record['native_compressor_block'], mode)

    def test_compressor_block_default_overrides_inherited_environment(self):
        with patch.dict(os.environ, {'MS_NATIVE_COMPRESSOR_BLOCK': '1'}):
            record, env = self.launch()
        self.assertEqual(env['MS_NATIVE_COMPRESSOR_BLOCK'], '0')
        self.assertEqual(record['environment']['MS_NATIVE_COMPRESSOR_BLOCK'], '0')
        self.assertEqual(record['native_compressor_block'], '0')

    def test_compressor_block_disabled_selection_is_recorded(self):
        self.check_compressor_block_selection('0')

    def test_compressor_block_shadow_selection_is_recorded(self):
        self.check_compressor_block_selection('shadow')

    def test_compressor_block_native_selection_is_recorded(self):
        self.check_compressor_block_selection('1')

    def test_compressor_block_rejects_invalid_mode(self):
        # argparse rejects the value: exit code 2, before admission or pruning.
        with redirect_stderr(io.StringIO()) as errors:
            with self.assertRaises(SystemExit) as caught:
                self.launch('--native-compressor-block', '2')
        self.assertEqual(caught.exception.code, 2)
        self.assertIn('invalid choice', errors.getvalue())
        self.assertEqual(self.calls, [])
        self.prune.assert_not_called()
        self.assertFalse((self.root / 'temp/runs').exists())

    def test_compressor_block_requires_selected_capability(self):
        for capability in (False, None):
            self.record.pop('native_compressor_block', None)
            if capability is not None:
                self.record['native_compressor_block'] = capability
            self.save_record()
            self.rejected('Compressor block mode requires a matching --native-compressor-block build',
                          '--native-compressor-block', '1')

    def test_compressor_block_rejects_stale_build_identity(self):
        # The record says the leaf is bound, but its hash no longer describes
        # the selected executable: admission refuses it before the guard runs.
        self.record['native_compressor_block'] = True
        self.save_record()
        self.exe.write_bytes(b'authored build newer than its record; never executed')
        self.rejected('executable does not match', '--native-compressor-block', '1')

    def check_flip_selection(self, prompt=False, profile=False):
        keys = ('GCM_FLIP_PROMPT', 'GCM_FLIP_AT_TAKE', 'FLIP_LAT')
        options = (['--prompt-flip'] if prompt else []) + (['--profile-flip'] if profile else [])
        with patch.dict(os.environ, dict.fromkeys(keys, '1')):
            record, env = self.launch(*options)
        for key, enabled in zip(keys, (prompt, prompt, profile)):
            expected = '1' if enabled else None
            self.assertEqual(env.get(key), expected)
            self.assertEqual(record['environment'].get(key), expected)

    def test_flip_default(self):
        self.check_flip_selection()

    def test_flip_wait_only(self):
        self.check_flip_selection(prompt=True)

    def test_flip_diagnostics_only(self):
        self.check_flip_selection(profile=True)

    def test_flip_wait_and_diagnostics(self):
        self.check_flip_selection(prompt=True, profile=True)

    def check_surface_prompt_selection(self, mode):
        with patch.dict(os.environ, {'RSX_CPU_SURFACE_PROMPT': 'inherited'}):
            record, env = self.launch('--cpu-surface-prompt', mode)
        expected = None if mode == 'default' else mode
        self.assertEqual(env.get('RSX_CPU_SURFACE_PROMPT'), expected)
        self.assertEqual(record['environment'].get('RSX_CPU_SURFACE_PROMPT'), expected)

    def test_surface_prompt_default_clears_inherited_selection(self):
        self.check_surface_prompt_selection('default')

    def test_surface_prompt_disabled_selection_is_recorded(self):
        self.check_surface_prompt_selection('0')

    def test_surface_prompt_enabled_selection_is_recorded(self):
        self.check_surface_prompt_selection('1')

    def test_jobmod_dispatch_log_default_clears_inherited_selection(self):
        with patch.dict(os.environ, {'SPU_JOBMOD_DISPATCH_LOG': '1'}):
            record, env = self.launch()
        self.assertNotIn('SPU_JOBMOD_DISPATCH_LOG', env)
        self.assertNotIn('SPU_JOBMOD_DISPATCH_LOG', record['environment'])

    def test_jobmod_dispatch_log_selection_is_recorded(self):
        record, env = self.launch('--jobmod-dispatch-log')
        self.assertEqual(env.get('SPU_JOBMOD_DISPATCH_LOG'), '1')
        self.assertEqual(record['environment'].get('SPU_JOBMOD_DISPATCH_LOG'), '1')

    def test_job_dump_default_clears_inherited_selection(self):
        with patch.dict(os.environ, {'SPU_JOB_DUMP': '210:0x16270:96:' + str(self.root / 'temp/jobdump')}):
            record, env = self.launch()
        self.assertNotIn('SPU_JOB_DUMP', env)
        self.assertNotIn('SPU_JOB_DUMP', record['environment'])

    def test_job_dump_selection_is_recorded(self):
        value = '210:0x16270:96:1:' + str(self.root / 'temp/jobdump/pvs')
        record, env = self.launch('--job-dump', value)
        self.assertEqual(env.get('SPU_JOB_DUMP'), value)
        self.assertEqual(record['environment'].get('SPU_JOB_DUMP'), value)

    def test_job_dump_rejects_malformed_and_escaping_values(self):
        self.rejected('--job-dump takes', '--job-dump', 'pvs')
        self.rejected('--job-dump takes', '--job-dump', '0:0x16270:96:' + str(self.root / 'temp/jobdump'))
        self.rejected('--job-dump takes', '--job-dump', '210:16270:' + str(self.root / 'temp/jobdump'))
        self.rejected('--job-dump takes', '--job-dump', '210:0x16270:0:' + str(self.root / 'temp/jobdump'))
        self.rejected('escapes this worktree temp directory', '--job-dump', '210:0x16270:96:' + str(self.root.parent / 'jobdump-outside'))

    def check_surface_prefetch(self, mode):
        with patch.dict(os.environ, {'RSX_CPU_SURFACE_PREFETCH': 'inherited'}):
            record, env = self.launch('--surface-prefetch', mode)
        expected = '01A80500,00A80500,02A30480' if mode == '1' else None
        self.assertEqual(env.get('RSX_CPU_SURFACE_PREFETCH'), expected)
        self.assertEqual(record['environment'].get('RSX_CPU_SURFACE_PREFETCH'), expected)

    def test_surface_prefetch_default_clears_inherited_list(self):
        self.check_surface_prefetch('0')

    def test_surface_prefetch_enabled_lists_race_surfaces(self):
        self.check_surface_prefetch('1')

    def check_eager_surface_submit(self, mode):
        with patch.dict(os.environ, {'RSX_CPU_SURFACE_EAGER': 'inherited'}):
            record, env = self.launch('--eager-surface-submit', mode)
        expected = '02A30480' if mode == '1' else None
        self.assertEqual(env.get('RSX_CPU_SURFACE_EAGER'), expected)
        self.assertEqual(record['environment'].get('RSX_CPU_SURFACE_EAGER'), expected)

    def test_eager_surface_submit_default_clears_inherited_list(self):
        self.check_eager_surface_submit('0')

    def test_eager_surface_submit_enabled_lists_exposure_target(self):
        self.check_eager_surface_submit('1')

    def check_cpu_surface_fast(self, mode):
        with patch.dict(os.environ, {'RSX_CPU_SURFACE_FAST': '1'}):
            record, env = self.launch('--cpu-surface-fast', mode)
        expected = '1' if mode == '1' else None
        self.assertEqual(env.get('RSX_CPU_SURFACE_FAST'), expected)
        self.assertEqual(record['environment'].get('RSX_CPU_SURFACE_FAST'), expected)

    def test_cpu_surface_fast_default_clears_inherited_switch(self):
        self.check_cpu_surface_fast('0')

    def test_cpu_surface_fast_on_serves_reads_on_the_calling_thread(self):
        self.check_cpu_surface_fast('1')

    def check_fastmem_spin_detector(self, mode):
        with patch.dict(os.environ, {'PPU_FM_SPINDET': '0'}):
            record, env = self.launch('--fastmem-spin-detector', mode)
        expected = '0' if mode == '0' else None
        self.assertEqual(env.get('PPU_FM_SPINDET'), expected)
        self.assertEqual(record['environment'].get('PPU_FM_SPINDET'), expected)

    def test_fastmem_spin_detector_on_clears_inherited_key(self):
        self.check_fastmem_spin_detector('1')

    def test_fastmem_spin_detector_off_sets_and_records_key(self):
        self.check_fastmem_spin_detector('0')

    def test_fastmem_spin_detector_default_is_off(self):
        with patch.dict(os.environ, {'PPU_FM_SPINDET': '1'}):
            record, env = self.launch()
        self.assertEqual(env.get('PPU_FM_SPINDET'), '0')
        self.assertEqual(record['environment'].get('PPU_FM_SPINDET'), '0')

    def check_fastmem_gate(self, mode):
        with patch.dict(os.environ, {'PPU_FM': '0'}):
            record, env = self.launch('--fastmem-gate', mode)
        expected = '0' if mode == '0' else None
        self.assertEqual(env.get('PPU_FM'), expected)
        self.assertEqual(record['environment'].get('PPU_FM'), expected)

    def test_fastmem_gate_default_clears_inherited_key(self):
        self.check_fastmem_gate('1')

    def test_fastmem_gate_off_sets_and_records_key(self):
        self.check_fastmem_gate('0')

    def check_fastmem_count(self, mode):
        with patch.dict(os.environ, {'PPU_FM_COUNT': '1'}):
            record, env = self.launch('--fastmem-count', mode)
        expected = '1' if mode == '1' else None
        self.assertEqual(env.get('PPU_FM_COUNT'), expected)
        self.assertEqual(record['environment'].get('PPU_FM_COUNT'), expected)

    def test_fastmem_count_default_clears_inherited_key(self):
        self.check_fastmem_count('0')

    def test_fastmem_count_on_sets_and_records_key(self):
        self.check_fastmem_count('1')

    def check_spu_fingerprint_cache(self, mode):
        with patch.dict(os.environ, {'SPU_FINGERPRINT_CACHE': '1'}):
            record, env = self.launch('--spu-fingerprint-cache', mode)
        expected = '1' if mode == '1' else None
        self.assertEqual(env.get('SPU_FINGERPRINT_CACHE'), expected)
        self.assertEqual(record['environment'].get('SPU_FINGERPRINT_CACHE'), expected)

    def test_spu_fingerprint_cache_default_clears_inherited_key(self):
        self.check_spu_fingerprint_cache('0')

    def test_spu_fingerprint_cache_on_sets_and_records_key(self):
        self.check_spu_fingerprint_cache('1')

    def check_cpu_surface_snapshot_fast(self, mode):
        with patch.dict(os.environ, {'RSX_CPU_SURFACE_SNAPSHOT_FAST': '1'}):
            record, env = self.launch('--cpu-surface-snapshot-fast', mode)
        expected = '1' if mode == '1' else None
        self.assertEqual(env.get('RSX_CPU_SURFACE_SNAPSHOT_FAST'), expected)
        self.assertEqual(record['environment'].get('RSX_CPU_SURFACE_SNAPSHOT_FAST'), expected)

    def test_cpu_surface_snapshot_fast_default_clears_inherited_switch(self):
        self.check_cpu_surface_snapshot_fast('0')

    def test_cpu_surface_snapshot_fast_enabled(self):
        self.check_cpu_surface_snapshot_fast('1')

    def check_cpu_surface_stale(self, options, expected):
        with patch.dict(os.environ, {'RSX_CPU_SURFACE_STALE': 'inherited'}):
            record, env = self.launch(*options)
        self.assertEqual(env.get('RSX_CPU_SURFACE_STALE'), expected)
        self.assertEqual(record['environment'].get('RSX_CPU_SURFACE_STALE'), expected)

    def test_cpu_surface_stale_default_clears_inherited_list(self):
        self.check_cpu_surface_stale((), None)

    def test_cpu_surface_stale_enabled_lists_the_exposure_target(self):
        self.check_cpu_surface_stale(('--cpu-surface-stale', '02A30480'), '02A30480')

    def test_cpu_surface_stale_prints_each_offset_with_eight_digits(self):
        self.check_cpu_surface_stale(('--cpu-surface-stale', '2a30480,1F'), '02A30480,0000001F')

    def test_cpu_surface_stale_empty_list_sets_nothing(self):
        self.check_cpu_surface_stale(('--cpu-surface-stale', ''), None)

    def test_cpu_surface_stale_rejects_malformed_lists(self):
        for text in ('0x2A30480', '2A3048G', ' 1F', '1F,,2F', ',1F', '1F,', '1F,1f', '1,2,3,4,5', '123456789'):
            with self.subTest(text=text):
                self.rejected('--cpu-surface-stale takes', '--cpu-surface-stale', text)

    def test_cpu_surface_stale_keeps_the_deformation_surfaces_coherent(self):
        for text in ('01A80500', '00A80500', '02A30480,1a80500'):
            with self.subTest(text=text):
                self.rejected('--cpu-surface-stale takes', '--cpu-surface-stale', text)

    def check_spurs_kernel_notify(self, mode):
        with patch.dict(os.environ, {'SPURS_KERNEL_NOTIFY': '1'}):
            record, env = self.launch('--spurs-kernel-notify', mode)
        expected = '1' if mode == '1' else None
        self.assertEqual(env.get('SPURS_KERNEL_NOTIFY'), expected)
        self.assertEqual(record['environment'].get('SPURS_KERNEL_NOTIFY'), expected)

    def check_spurs_wait_priority(self, mode):
        with patch.dict(os.environ, {'SPURS_WAIT_PRIORITY': '1'}):
            record, env = self.launch('--spurs-wait-priority', mode)
        expected = '1' if mode == '1' else None
        self.assertEqual(env.get('SPURS_WAIT_PRIORITY'), expected)
        self.assertEqual(record['environment'].get('SPURS_WAIT_PRIORITY'), expected)

    def test_spurs_wait_priority_default_clears_inherited_switch(self):
        self.check_spurs_wait_priority('0')

    def test_spurs_wait_priority_enabled(self):
        self.check_spurs_wait_priority('1')

    def check_spurs_marker_wake(self, mode):
        with patch.dict(os.environ, {'SPURS_MARKER_WAKE': '1'}):
            record, env = self.launch('--spurs-marker-wake', mode)
        expected = mode if mode in ('1', '2') else None
        self.assertEqual(env.get('SPURS_MARKER_WAKE'), expected)
        self.assertEqual(record['environment'].get('SPURS_MARKER_WAKE'), expected)

    def test_spurs_marker_wake_default_clears_inherited_switch(self):
        self.check_spurs_marker_wake('0')

    def test_spurs_marker_wake_enabled(self):
        self.check_spurs_marker_wake('1')

    def test_spurs_marker_wake_filtered(self):
        self.check_spurs_marker_wake('2')

    def test_spurs_kernel_notify_default_clears_inherited_switch(self):
        self.check_spurs_kernel_notify('0')

    def test_spurs_kernel_notify_enabled(self):
        self.check_spurs_kernel_notify('1')

    def check_spurs_lanes(self, lanes, expected):
        with patch.dict(os.environ, {'SPURS_LANES': '6'}):
            record, env = self.launch('--spurs-lanes', lanes)
        self.assertEqual(env.get('SPURS_LANES'), expected)
        self.assertEqual(record['environment'].get('SPURS_LANES'), expected)

    def test_spurs_lanes_default_clears_inherited_switch(self):
        self.check_spurs_lanes('0', None)

    def test_spurs_lanes_six(self):
        self.check_spurs_lanes('6', '6')

    def test_spurs_lanes_rejects_seven(self):
        with self.assertRaises(SystemExit):
            self.launch('--spurs-lanes', '7')

    def check_vehicle_substeps(self, value, expected):
        with patch.dict(os.environ, {'MS_VEHICLE_SUBSTEPS': '8'}):
            record, env = self.launch('--vehicle-substeps', value)
        self.assertEqual(env.get('MS_VEHICLE_SUBSTEPS'), expected)
        self.assertEqual(record['environment'].get('MS_VEHICLE_SUBSTEPS'), expected)

    def test_vehicle_substeps_default_clears_inherited_switch(self):
        with patch.dict(os.environ, {'MS_VEHICLE_SUBSTEPS': '8'}):
            record, env = self.launch()
        self.assertIsNone(env.get('MS_VEHICLE_SUBSTEPS'))
        self.assertIsNone(record['environment'].get('MS_VEHICLE_SUBSTEPS'))

    def test_vehicle_substeps_zero_is_exported(self):
        self.check_vehicle_substeps('0', '0')

    def test_vehicle_substeps_eight(self):
        self.check_vehicle_substeps('8', '8')

    def test_vehicle_substeps_all(self):
        self.check_vehicle_substeps('all', 'all')

    def test_vehicle_substeps_rejects_seven(self):
        with self.assertRaises(SystemExit):
            self.launch('--vehicle-substeps', '7')

    def test_dynamic_fps_explicit_off_uncap_override(self):
        with patch.dict(os.environ, {'MS_DYNAMIC_FPS': '1', 'MS_VEHICLE_SUBSTEPS': '8',
                                     'MS_VEHICLE_SUBSTEP_UNCAP': '1'}):
            record, env = self.launch('--dynamic-fps', '1', '--vehicle-substep-uncap', '0')
        self.assertEqual(env.get('MS_DYNAMIC_FPS'), '1')
        self.assertEqual(record['environment'].get('MS_DYNAMIC_FPS'), '1')
        self.assertEqual(env.get('MS_VEHICLE_SUBSTEP_UNCAP'), '0')
        self.assertEqual(record['environment'].get('MS_VEHICLE_SUBSTEP_UNCAP'), '0')
        self.assertIsNone(env.get('MS_VEHICLE_SUBSTEPS'))
        self.assertIsNone(record['environment'].get('MS_VEHICLE_SUBSTEPS'))

    def test_dynamic_fps_explicit_off_substeps_override(self):
        with patch.dict(os.environ, {'MS_DYNAMIC_FPS': '1', 'MS_VEHICLE_SUBSTEPS': '8',
                                     'MS_VEHICLE_SUBSTEP_UNCAP': '1'}):
            record, env = self.launch('--dynamic-fps', '1', '--vehicle-substeps', '0')
        self.assertEqual(env.get('MS_DYNAMIC_FPS'), '1')
        self.assertEqual(record['environment'].get('MS_DYNAMIC_FPS'), '1')
        self.assertEqual(env.get('MS_VEHICLE_SUBSTEPS'), '0')
        self.assertEqual(record['environment'].get('MS_VEHICLE_SUBSTEPS'), '0')
        self.assertIsNone(env.get('MS_VEHICLE_SUBSTEP_UNCAP'))
        self.assertIsNone(record['environment'].get('MS_VEHICLE_SUBSTEP_UNCAP'))

    def check_ppu_wait_profile(self, options):
        with patch.dict(os.environ, {'PPU_WAIT_PROFILE': '1'}):
            record, env = self.launch(*options)
        expected = '1' if '--profile-ppu-waits' in options else None
        self.assertEqual(env.get('PPU_WAIT_PROFILE'), expected)
        self.assertEqual(record['environment'].get('PPU_WAIT_PROFILE'), expected)
        self.assertEqual(record['profile_ppu_waits'], expected == '1')

    def test_ppu_wait_profile_default_clears_inherited_switch(self):
        self.check_ppu_wait_profile(())

    def test_ppu_wait_profile_enabled(self):
        self.check_ppu_wait_profile(('--profile-ppu-waits',))

    def test_rsx_switch_sets_and_records_runtime_keys(self):
        record, env = self.launch('--rsx-switch', 'RSX_DEFORM_CAPTURE=1', '--rsx-switch', 'RSX_DEFORM_TARGETS=00A80500')
        self.assertEqual((env.get('RSX_DEFORM_CAPTURE'), env.get('RSX_DEFORM_TARGETS')), ('1', '00A80500'))
        self.assertEqual({k: v for k, v in record['environment'].items() if k.startswith('RSX_DEFORM')},
                         {'RSX_DEFORM_CAPTURE': '1', 'RSX_DEFORM_TARGETS': '00A80500'})

    def test_rsx_switch_absent_clears_inherited_key(self):
        with patch.dict(os.environ, {'RSX_DEFORM_CAPTURE': '1'}):
            record, env = self.launch()
        self.assertNotIn('RSX_DEFORM_CAPTURE', env)
        self.assertNotIn('RSX_DEFORM_CAPTURE', record['environment'])

    def test_rsx_switch_rejects_malformed_and_launcher_owned_keys(self):
        for switch in ('DEFORM_CAPTURE=1', 'RSX_DEFORM_CAPTURE', 'RSX_deform=1', 'RSX_TEX_MIPS=0'):
            with self.subTest(switch=switch), redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit):
                    self.launch('--rsx-switch', switch)

    def test_target_profile_none_applies_no_budget(self):
        with patch.object(target_profile, 'DeckBudget') as budget:
            record, env = self.launch()
        budget.assert_not_called()
        self.assertIsNone(record['target'])

    def test_target_profile_deck_applies_and_records_the_budget(self):
        applied = []
        class Budget:
            def __init__(self, process, cores, memory_bytes, clock_scale):
                applied.append((cores, memory_bytes, clock_scale))
                self.record = {'profile': 'deck'}
            def close(self):
                applied.append('closed')
        with patch.object(target_profile, 'DeckBudget', Budget):
            record, env = self.launch('--target-profile', 'deck')
        self.assertEqual(applied, [(4, 8 << 30, 2.0), 'closed'])
        self.assertEqual(record['target'], {'profile': 'deck'})

    def test_target_profile_deck_takes_its_limits_from_the_options(self):
        with patch.object(target_profile, 'DeckBudget') as budget:
            budget.return_value.record = {'profile': 'deck'}
            self.launch('--target-profile', 'deck', '--target-cores', '3', '--target-memory-gib', '4.5', '--target-cpu-scale', '1.5')
        budget.assert_called_once_with(unittest.mock.ANY, cores=3, memory_bytes=4831838208, clock_scale=1.5)

    def test_target_profile_rejects_impossible_limits_before_a_launch(self):
        for options in (('--target-cores', '0'), ('--target-memory-gib', '0'), ('--target-cpu-scale', '0')):
            with self.subTest(options=options), redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit):
                    self.launch('--target-profile', 'deck', *options)
                self.assertEqual(self.calls, [])

    def test_budget_that_cannot_be_applied_leaves_no_game_running(self):
        class Budget:
            def __init__(self, *arguments, **keywords):
                raise OSError('job assignment failed')
        with patch.object(target_profile, 'DeckBudget', Budget), self.assertRaises(OSError):
            self.launch('--target-profile', 'deck')
        self.child.terminate.assert_called_once_with()

    def test_owned_jobs_rejected_on_capture_build(self):
        self.record['job_capture'] = True
        self.save_record()
        self.rejected('--native-owned-jobs has no effect', '--native-owned-jobs')

    def test_eager_surface_extra_lists_both_targets(self):
        with patch.dict(os.environ, {'RSX_CPU_SURFACE_EAGER': 'inherited'}):
            record, env = self.launch('--eager-surface-submit', '1', '--eager-surface', '01A80500', '--eager-surface', '0x00A80500')
        expected = '02A30480,01A80500,00A80500'
        self.assertEqual(env.get('RSX_CPU_SURFACE_EAGER'), expected)
        self.assertEqual(record['environment'].get('RSX_CPU_SURFACE_EAGER'), expected)

    def test_eager_surface_extra_requires_submit(self):
        with self.assertRaises(SystemExit):
            self.launch('--eager-surface', '01A80500')

    def test_eager_surface_rejects_bad_values(self):
        for offsets in (['0'], ['123456789'], ['01A80500', '0x1A80500'], ['1', '2', '3', '4'], ['02A30480']):
            options = ['--eager-surface-submit', '1'] + [item for offset in offsets for item in ('--eager-surface', offset)]
            with self.subTest(offsets=offsets), self.assertRaises(SystemExit):
                self.launch(*options)

    def check_submit_draws(self, count):
        with patch.dict(os.environ, {'RSX_SUBMIT_DRAWS': 'inherited'}):
            record, env = self.launch('--submit-draws', count)
        expected = count if count != '0' else None
        self.assertEqual(env.get('RSX_SUBMIT_DRAWS'), expected)
        self.assertEqual(record['environment'].get('RSX_SUBMIT_DRAWS'), expected)

    def test_submit_draws_default_clears_inherited_cap(self):
        self.check_submit_draws('0')

    def test_submit_draws_sets_cap(self):
        self.check_submit_draws('256')

    def test_submit_draws_rejects_tiny_cap(self):
        self.rejected('Submit draw cap must be 0', '--submit-draws', '15')

    WATCH_KEYS = ('PS3RECOMP_VM_WRITE_WATCH', 'PS3RECOMP_VM_WRITE_WATCH_STRICT', 'PS3RECOMP_VM_WATCH_COMPARE', 'RSX_TEX_WATCH', 'RSX_TEX_WATCH_VERIFY')

    def check_texture_watch(self, options, expected):
        with patch.dict(os.environ, {k: 'inherited' for k in self.WATCH_KEYS}):
            record, env = self.launch(*options)
        for key in self.WATCH_KEYS:
            self.assertEqual(env.get(key), expected.get(key), key)
            self.assertEqual(record['environment'].get(key), expected.get(key), key)

    def test_texture_watch_default_clears_inherited_watch(self):
        self.check_texture_watch(('--texture-retention', '1'), {})

    def test_texture_watch_sets_watch(self):
        self.check_texture_watch(('--texture-retention', '1', '--texture-watch', '1'),
                                 {'PS3RECOMP_VM_WRITE_WATCH': '1', 'RSX_TEX_WATCH': '1'})

    def test_texture_watch_verify_sets_strict_checks(self):
        self.check_texture_watch(('--texture-retention', '1', '--texture-watch', 'verify'),
                                 {'PS3RECOMP_VM_WRITE_WATCH': '1', 'RSX_TEX_WATCH': '1',
                                  'RSX_TEX_WATCH_VERIFY': '1', 'PS3RECOMP_VM_WRITE_WATCH_STRICT': '1'})

    def test_texture_watch_compare_is_recorded(self):
        self.check_texture_watch(('--texture-retention', '1', '--texture-watch', '1', '--watch-compare', '8'),
                                 {'PS3RECOMP_VM_WRITE_WATCH': '1', 'RSX_TEX_WATCH': '1', 'PS3RECOMP_VM_WATCH_COMPARE': '8'})

    def test_texture_watch_requires_retention(self):
        self.rejected('Texture watch needs --texture-retention 1', '--texture-watch', '1')

    VC_KEYS = ('PS3RECOMP_VM_WRITE_WATCH', 'PS3RECOMP_VM_WATCH_COMPARE', 'RSX_VC_CACHE', 'RSX_VC_CACHE_VERIFY', 'RSX_VC_CACHE_MB')

    def check_vertex_cache(self, options, expected):
        with patch.dict(os.environ, {k: 'inherited' for k in self.VC_KEYS}):
            record, env = self.launch(*options)
        for key in self.VC_KEYS:
            self.assertEqual(env.get(key), expected.get(key), key)
            self.assertEqual(record['environment'].get(key), expected.get(key), key)

    def test_vertex_cache_default_clears_inherited_selection(self):
        self.check_vertex_cache((), {})

    def test_vertex_cache_sets_watch(self):
        self.check_vertex_cache(('--vertex-cache', '1'), {'PS3RECOMP_VM_WRITE_WATCH': '1', 'RSX_VC_CACHE': '1'})

    def test_vertex_cache_verify(self):
        self.check_vertex_cache(('--vertex-cache', 'verify'),
                                {'PS3RECOMP_VM_WRITE_WATCH': '1', 'RSX_VC_CACHE': '1', 'RSX_VC_CACHE_VERIFY': '1'})

    def test_vertex_cache_compare_is_recorded(self):
        self.check_vertex_cache(('--vertex-cache', '1', '--watch-compare', '8'),
                                {'PS3RECOMP_VM_WRITE_WATCH': '1', 'RSX_VC_CACHE': '1', 'PS3RECOMP_VM_WATCH_COMPARE': '8'})

    def test_watch_compare_rejects_a_negative_number(self):
        self.rejected('--watch-compare must be 0', '--vertex-cache', '1', '--watch-compare', '-1')

    def test_pm_native_services_default_clears_inherited_selection(self):
        with patch.dict(os.environ, {'SPU_PM_NATIVE_SVC': '1', 'SPU_PM_SVC_VERIFY': '1'}):
            record, env = self.launch('--native-owned-jobs')
        for key in ('SPU_PM_NATIVE_SVC', 'SPU_PM_SVC_VERIFY'):
            self.assertNotIn(key, env)
            self.assertNotIn(key, record['environment'])

    def test_pm_native_services_selection_is_recorded(self):
        record, env = self.launch('--native-owned-jobs', '--pm-native-services')
        self.assertEqual(env.get('SPU_PM_NATIVE_SVC'), '1')
        self.assertEqual(env.get('SPU_NATIVE_OWNED_JOBS'), '1')
        self.assertEqual(record['environment'].get('SPU_PM_NATIVE_SVC'), '1')
    def test_pm_svc_verify_selection_is_recorded(self):
        record, env = self.launch('--native-owned-jobs', '--pm-native-services', '--pm-svc-verify')
        self.assertEqual(env.get('SPU_PM_SVC_VERIFY'), '1')
        self.assertEqual(env.get('SPU_PM_NATIVE_SVC'), '1')
        self.assertEqual(record['environment'].get('SPU_PM_SVC_VERIFY'), '1')

    def test_pm_svc_verify_requires_native_services(self):
        self.rejected('Service verify requires --pm-native-services', '--native-owned-jobs', '--pm-svc-verify')

    def test_native_policy_pass_default_clears_inherited_selection(self):
        with patch.dict(os.environ, {'SPU_NATIVE_POLICY_PASS': '1'}):
            record, env = self.launch('--native-owned-jobs')
        self.assertNotIn('SPU_NATIVE_POLICY_PASS', env)
        self.assertNotIn('SPU_NATIVE_POLICY_PASS', record['environment'])

    def test_native_policy_pass_selection_is_recorded(self):
        record, env = self.launch('--native-owned-jobs', '--native-policy-pass')
        self.assertEqual(env.get('SPU_NATIVE_POLICY_PASS'), '1')
        self.assertEqual(env.get('SPU_NATIVE_OWNED_JOBS'), '1')
        self.assertEqual(record['environment'].get('SPU_NATIVE_POLICY_PASS'), '1')

    def test_native_policy_pass_requires_owned_jobs(self):
        self.rejected('Native policy pass requires --native-owned-jobs', '--native-policy-pass')

    def test_native_policy_pass_excludes_image_scope(self):
        self.rejected('requires the policy pass to be off', '--native-owned-jobs', '--native-policy-pass', '--native-owned-image', '3')

    def test_spu_direct_hops_default_clears_inherited_selection(self):
        with patch.dict(os.environ, {'SPU_DIRECT_HOPS': '1'}):
            record, env = self.launch()
        self.assertNotIn('SPU_DIRECT_HOPS', env)
        self.assertNotIn('SPU_DIRECT_HOPS', record['environment'])

    def test_spu_direct_hops_require_a_matching_build(self):
        self.rejected('Direct SPU hops require a matching --spu-direct-hops build', '--spu-direct-hops')
        self.record['spu_direct_hops'] = True
        (self.exe.parent / 'build_identity.json').write_text(json.dumps(self.record), encoding='utf-8')
        record, env = self.launch('--spu-direct-hops')
        self.assertEqual(env.get('SPU_DIRECT_HOPS'), '1')
        self.assertEqual(record['environment'].get('SPU_DIRECT_HOPS'), '1')

    def test_spu_pm_home_pass_default_clears_inherited_selection(self):
        with patch.dict(os.environ, {'SPU_PM_HOME_PASS': '1'}):
            record, env = self.launch('--native-owned-jobs')
        self.assertNotIn('SPU_PM_HOME_PASS', env)
        self.assertNotIn('SPU_PM_HOME_PASS', record['environment'])

    def test_spu_pm_home_pass_selection_is_recorded(self):
        record, env = self.launch('--native-owned-jobs', '--spu-pm-home-pass')
        self.assertEqual(env.get('SPU_PM_HOME_PASS'), '1')
        self.assertEqual(env.get('SPU_NATIVE_OWNED_JOBS'), '1')
        self.assertEqual(record['environment'].get('SPU_PM_HOME_PASS'), '1')

    def test_spu_pm_home_pass_requires_owned_jobs(self):
        self.rejected('Policy home pass requires --native-owned-jobs', '--spu-pm-home-pass')

    def test_spu_pm_home_pass_excludes_image_scope(self):
        self.rejected('requires the home pass to be off', '--native-owned-jobs', '--spu-pm-home-pass', '--native-owned-image', '3')

    def check_spurs_marker_wake(self, mode):
        with patch.dict(os.environ, {'SPURS_MARKER_WAKE': '1'}):
            record, env = self.launch('--spurs-marker-wake', mode)
        expected = mode if mode in ('1', '2') else None
        self.assertEqual(env.get('SPURS_MARKER_WAKE'), expected)
        self.assertEqual(record['environment'].get('SPURS_MARKER_WAKE'), expected)

    def test_spurs_marker_wake_default_clears_inherited_switch(self):
        self.check_spurs_marker_wake('0')

    def test_spurs_marker_wake_enabled(self):
        self.check_spurs_marker_wake('1')

    def test_spurs_marker_wake_filtered(self):
        self.check_spurs_marker_wake('2')

    def check_spurs_lanes(self, lanes, expected):
        with patch.dict(os.environ, {'SPURS_LANES': '6'}):
            record, env = self.launch('--spurs-lanes', lanes)
        self.assertEqual(env.get('SPURS_LANES'), expected)
        self.assertEqual(record['environment'].get('SPURS_LANES'), expected)

    def test_spurs_lanes_default_clears_inherited_switch(self):
        self.check_spurs_lanes('0', None)

    def test_spurs_lanes_six(self):
        self.check_spurs_lanes('6', '6')

    def test_spurs_lanes_rejects_seven(self):
        with self.assertRaises(SystemExit):
            self.launch('--spurs-lanes', '7')

    def check_vehicle_substeps(self, value, expected):
        with patch.dict(os.environ, {'MS_VEHICLE_SUBSTEPS': '8'}):
            record, env = self.launch('--vehicle-substeps', value)
        self.assertEqual(env.get('MS_VEHICLE_SUBSTEPS'), expected)
        self.assertEqual(record['environment'].get('MS_VEHICLE_SUBSTEPS'), expected)

    def test_vehicle_substeps_default_clears_inherited_switch(self):
        with patch.dict(os.environ, {'MS_VEHICLE_SUBSTEPS': '8'}):
            record, env = self.launch()
        self.assertIsNone(env.get('MS_VEHICLE_SUBSTEPS'))
        self.assertIsNone(record['environment'].get('MS_VEHICLE_SUBSTEPS'))

    def test_vehicle_substeps_zero_is_exported(self):
        self.check_vehicle_substeps('0', '0')

    def test_vehicle_substeps_eight(self):
        self.check_vehicle_substeps('8', '8')

    def test_vehicle_substeps_rejects_seven(self):
        with self.assertRaises(SystemExit):
            self.launch('--vehicle-substeps', '7')

    def test_dynamic_fps_explicit_off_uncap_override(self):
        with patch.dict(os.environ, {'MS_DYNAMIC_FPS': '1', 'MS_VEHICLE_SUBSTEPS': '8',
                                     'MS_VEHICLE_SUBSTEP_UNCAP': '1'}):
            record, env = self.launch('--dynamic-fps', '1', '--vehicle-substep-uncap', '0')
        self.assertEqual(env.get('MS_DYNAMIC_FPS'), '1')
        self.assertEqual(record['environment'].get('MS_DYNAMIC_FPS'), '1')
        self.assertEqual(env.get('MS_VEHICLE_SUBSTEP_UNCAP'), '0')
        self.assertEqual(record['environment'].get('MS_VEHICLE_SUBSTEP_UNCAP'), '0')
        self.assertIsNone(env.get('MS_VEHICLE_SUBSTEPS'))
        self.assertIsNone(record['environment'].get('MS_VEHICLE_SUBSTEPS'))

    def test_dynamic_fps_explicit_off_substeps_override(self):
        with patch.dict(os.environ, {'MS_DYNAMIC_FPS': '1', 'MS_VEHICLE_SUBSTEPS': '8',
                                     'MS_VEHICLE_SUBSTEP_UNCAP': '1'}):
            record, env = self.launch('--dynamic-fps', '1', '--vehicle-substeps', '0')
        self.assertEqual(env.get('MS_DYNAMIC_FPS'), '1')
        self.assertEqual(record['environment'].get('MS_DYNAMIC_FPS'), '1')
        self.assertEqual(env.get('MS_VEHICLE_SUBSTEPS'), '0')
        self.assertEqual(record['environment'].get('MS_VEHICLE_SUBSTEPS'), '0')
        self.assertIsNone(env.get('MS_VEHICLE_SUBSTEP_UNCAP'))
        self.assertIsNone(record['environment'].get('MS_VEHICLE_SUBSTEP_UNCAP'))

    def test_dynamic_fps_rejects_inherited_fixed_step(self):
        # The preset selects the 240 Hz grid only when MS_FIXED_STEP is unset.
        with patch.dict(os.environ, {'MS_FIXED_STEP': '0'}):
            # The message names the preset and the inherited variable.
            with self.assertRaisesRegex(SystemExit, 'MS_DYNAMIC_FPS=1 preset.*MS_FIXED_STEP'):
                self.launch('--dynamic-fps', '1')
        self.assertEqual(self.calls, [])
        # The rejection is for the preset only: an explicit off launches.
        with patch.dict(os.environ, {'MS_FIXED_STEP': '0'}):
            record, env = self.launch('--dynamic-fps', '0')
        self.assertEqual(env.get('MS_DYNAMIC_FPS'), '0')
        self.assertEqual(record['environment'].get('MS_DYNAMIC_FPS'), '0')

    def check_spu_task_pool(self, mode):
        with patch.dict(os.environ, {'PS3RECOMP_SPU_TASK_POOL': '1'}):
            record, env = self.launch('--spu-task-pool', mode)
        expected = '1' if mode == '1' else None
        self.assertEqual(env.get('PS3RECOMP_SPU_TASK_POOL'), expected)
        self.assertEqual(record['environment'].get('PS3RECOMP_SPU_TASK_POOL'), expected)

    def test_spu_task_pool_default_clears_inherited_switch(self):
        self.check_spu_task_pool('0')

    def test_spu_task_pool_enabled(self):
        self.check_spu_task_pool('1')

    IPM_KEYS = ('SPU_INPLACE_MERGE', 'SPU_INPLACE_MERGE_IMAGES')

    def check_spu_inplace_merge(self, options, expected):
        with patch.dict(os.environ, {k: 'inherited' for k in self.IPM_KEYS}):
            record, env = self.launch(*options)
        for key in self.IPM_KEYS:
            self.assertEqual(env.get(key), expected.get(key), key)
            self.assertEqual(record['environment'].get(key), expected.get(key), key)

    def test_spu_inplace_merge_off_clears_inherited_selection(self):
        self.check_spu_inplace_merge(('--spu-inplace-merge', '0'), {})

    def test_spu_inplace_merge_default_clears_inherited_selection(self):
        self.check_spu_inplace_merge((), {})

    def test_spu_inplace_merge_learns_from_spuconstraints(self):
        self.check_spu_inplace_merge(('--spu-inplace-merge', '1'),
                                     {'SPU_INPLACE_MERGE': '1', 'SPU_INPLACE_MERGE_IMAGES': '211'})

    def test_pm_native_services_require_owned_jobs(self):
        self.rejected('Native policy services require --native-owned-jobs', '--pm-native-services')

    def test_title_default_replaces_inherited_and_is_recorded(self):
        with patch.dict(os.environ, {'PS3_TITLE': 'inherited'}):
            record, env = self.launch()
        self.assertEqual(env.get('PS3_TITLE'), 'ps3recomp')
        self.assertEqual(record['environment'].get('PS3_TITLE'), 'ps3recomp')

    def test_title_names_the_run(self):
        record, env = self.launch('--title', 'HK H4 | task pool 4')
        self.assertEqual(env.get('PS3_TITLE'), 'HK H4 | task pool 4')
        self.assertEqual(record['environment'].get('PS3_TITLE'), 'HK H4 | task pool 4')

    def test_owned_image_requires_owned_jobs(self):
        self.rejected('requires --native-owned-jobs', '--native-owned-image', '210')

    def test_owned_image_rejects_unmatched_build(self):
        self.rejected('requires a matching image-scope build', '--native-owned-jobs', '--native-owned-image', '210')

    def test_owned_image_rejects_other_execution_modes(self):
        for mode in ('--pm-native-services', '--capture-jobs'):
            self.rejected('requires policy services and job capture to be off',
                          '--native-owned-jobs', '--native-owned-image', '210', mode)

    def test_owned_image_rejects_wrong_range(self):
        for image in ('0', '2147483648'):
            self.rejected('image ID in 1..2147483647', '--native-owned-jobs', '--native-owned-image', image)

    def test_owned_image_selection_is_recorded(self):
        self.write_source(self.source, CURATED + 'void image(void) { getenv("SPU_NATIVE_OWNED_IMAGE"); }\n')
        self.record.update(profile.runtime_identity(self.source))
        self.save_record()
        with patch.dict(os.environ, {'SPU_NATIVE_OWNED_IMAGE': '25'}):
            record, env = self.launch('--native-owned-jobs', '--native-owned-image', '210')
        self.assertEqual(env['SPU_NATIVE_OWNED_IMAGE'], '210')
        self.assertEqual(record['environment']['SPU_NATIVE_OWNED_IMAGE'], '210')

    def test_owned_image_default_clears_inherited_selection(self):
        with patch.dict(os.environ, {'SPU_NATIVE_OWNED_IMAGE': '210'}):
            record, env = self.launch('--native-owned-jobs')
        self.assertNotIn('SPU_NATIVE_OWNED_IMAGE', env)
        self.assertNotIn('SPU_NATIVE_OWNED_IMAGE', record['environment'])

    def check_surface_batch_selection(self, flush, overlap):
        keys = {'RSX_CPU_SURFACE_FLUSH': flush, 'RSX_DRAIN_OVERLAP': overlap}
        with patch.dict(os.environ, {key: 'inherited' for key in keys}):
            record, env = self.launch('--cpu-surface-flush', flush, '--drain-overlap', overlap)
        for key, mode in keys.items():
            expected = None if mode == 'default' else mode
            self.assertEqual(env.get(key), expected)
            self.assertEqual(record['environment'].get(key), expected)

    def test_surface_batch_defaults_clear_inherited_selections(self):
        self.check_surface_batch_selection('default', 'default')

    def test_surface_batch_disabled_selections_are_recorded(self):
        self.check_surface_batch_selection('0', '0')

    def test_surface_batch_enabled_selections_are_recorded(self):
        self.check_surface_batch_selection('1', '1')

    def test_surface_flush_and_serialized_drain_are_independent(self):
        self.check_surface_batch_selection('1', '0')

    def test_surface_flush_disabled_and_overlap_are_independent(self):
        self.check_surface_batch_selection('0', '1')

    def test_unsupported_baseline_rejects_before_pruning_or_launch(self):
        self.record['runtime_capabilities']['policy_interpreter'] = False
        self.save_record()
        self.rejected('does not support.*toolkit-default')

    def test_explicit_toolkit_default_omits_inherited_curated_probes(self):
        self.record['runtime_capabilities']['policy_interpreter'] = False
        self.save_record()
        record, env = self.launch('--execution-profile', 'toolkit-default')
        self.assertEqual(record['execution_profile'], 'toolkit-default')
        self.assertEqual(record['execution_environment'], {})
        self.assertEqual(record['build_identity'], self.record)
        self.assertFalse(any(k.startswith('SPU_') for k in env))
        self.assertFalse(any(k.startswith('SPU_') for k in record['environment']))

    def test_explicit_selection_and_adjacent_identity_for_alternate_executable(self):
        other = self.root / 'separate build/ms1_recomp.exe'
        other.parent.mkdir()
        self.exe.rename(other)
        self.exe = other
        self.record.update(path=str(other), runtime_capabilities={'policy_interpreter': False})
        self.save_record()
        record, _ = self.launch('--executable', str(other), '--execution-profile', 'toolkit-default')
        self.assertEqual(record['exe'], str(other.resolve()))
        self.assertEqual(record['build_identity'], self.record)

    def test_native_mode_guard_reads_the_selected_executables_record(self):
        # The visibility/PCM guards must use the admitted record of the selected
        # executable, never build/native's (which may belong to another build).
        other = self.root / 'separate build/ms1_recomp.exe'
        other.parent.mkdir()
        other.write_bytes(b'authored second inert executable; never executed')
        selected = dict(self.record, path=str(other), sha256=hashlib.sha256(other.read_bytes()).hexdigest(),
                        native_visibility=True)
        (other.parent / 'build_identity.json').write_text(json.dumps(selected), encoding='utf-8')
        self.record['native_visibility'] = False
        self.save_record()
        self.exe = other
        record, env = self.launch('--executable', str(other), '--native-visibility', '1')
        self.assertEqual(env['MS_NATIVE_VISIBILITY'], '1')
        self.assertEqual(record['build_identity'], selected)
        selected['native_visibility'] = False
        (other.parent / 'build_identity.json').write_text(json.dumps(selected), encoding='utf-8')
        runs = len(list((self.root / 'temp/runs').glob('*/launch.json')))
        with self.assertRaisesRegex(SystemExit, 'Visibility mode requires a matching'):
            self.launch('--executable', str(other), '--native-visibility', '1')
        self.assertEqual(self.calls, [])
        self.assertEqual(len(list((self.root / 'temp/runs').glob('*/launch.json'))), runs)

    def test_missing_record_cannot_fall_back_to_current_checkout(self):
        (self.exe.parent / 'build_identity.json').unlink()
        self.rejected('Rebuild.*runtime capabilities')

    def test_missing_capabilities_cannot_fall_back_to_current_checkout(self):
        del self.record['runtime_capabilities']
        self.save_record()
        self.rejected('no valid runtime capabilities')

    def test_truthy_strings_are_not_capability_support(self):
        self.record['runtime_capabilities']['policy_interpreter'] = 'false'
        self.save_record()
        self.rejected('no valid runtime capabilities')

    def test_stale_executable_identity_rejected(self):
        self.exe.write_bytes(b'authored changed build, never executed')
        self.rejected('executable does not match')

    def test_wrong_target_identity_rejected(self):
        self.cfg['elf'].write_bytes(b'authored other target')
        self.rejected('does not match the configured ELF')

    def test_executable_changed_after_admission_cannot_launch(self):
        self.prune_effect = lambda *a: self.exe.write_bytes(b'authored later build')
        with self.assertRaisesRegex(SystemExit, 'changed after profile admission'):
            self.launch()
        self.assertEqual(self.calls, [])
        self.assertFalse(list((self.root / 'temp/runs').glob('*/launch.json')))

    def test_malformed_record_rejected(self):
        (self.exe.parent / 'build_identity.json').write_text('{', encoding='utf-8')
        self.rejected('Rebuild.*runtime capabilities')

    def test_checkout_changes_do_not_change_a_recorded_build(self):
        self.write_source(self.source, UNSUPPORTED)
        record, _ = self.launch()
        self.assertEqual(record['build_identity'], self.record)

    def test_unknown_profile_rejected(self):
        with self.assertRaisesRegex(ValueError, 'Unknown execution profile'):
            profile.execution_environment('implicit-fallback', {'policy_interpreter': True})

    def test_runtime_source_identity_changes_with_source_bytes(self):
        before = profile.runtime_identity(self.source)
        self.write_source(self.source, UNSUPPORTED)
        after = profile.runtime_identity(self.source)
        self.assertNotEqual(before['runtime_capabilities_source_sha256'], after['runtime_capabilities_source_sha256'])
        self.assertEqual(after['runtime_capabilities'], {'policy_interpreter': False})

    def test_toolkit_checkout_records_revision_and_dirty_state(self):
        def git(*args):
            return subprocess.check_output(['git', '-C', str(self.source), *args], stderr=subprocess.STDOUT).decode().strip()
        git('init', '--quiet')
        git('add', 'runtime/spu/spu_channels.c')
        git('-c', 'user.name=Authored fixture', '-c', 'user.email=fixture@example.invalid',
            '-c', 'commit.gpgsign=false', 'commit', '--quiet', '-m', 'Authored capability fixture')
        before = profile.runtime_identity(self.source)
        self.assertEqual(before['ps3recomp_commit'], git('rev-parse', 'HEAD'))
        self.assertFalse(before['ps3recomp_dirty'])
        self.write_source(self.source, CURATED + '// authored later edit\n')
        after = profile.runtime_identity(self.source)
        self.assertEqual(after['ps3recomp_commit'], before['ps3recomp_commit'])
        self.assertTrue(after['ps3recomp_dirty'])

    def build(self, options=(), change_during_build=False):
        binary = self.root / 'build/native'
        (binary / 'native-world-binding.json').write_text('{"authored":true}', encoding='utf-8')
        helper = self.root / 'src/renderer_optimization.cmake'
        helper.parent.mkdir(parents=True, exist_ok=True)
        helper.write_text('# authored renderer-optimization helper identity\n', encoding='utf-8')
        (self.root / 'src/runtime_optimization.cmake').write_text('# authored runtime-optimization helper identity\n', encoding='utf-8')
        (self.root / 'src/native_game_optimization.cmake').write_text('# authored native-game-optimization helper identity\n', encoding='utf-8')
        (self.root / 'src/lto_pgo.cmake').write_text('# authored lto-pgo helper identity\n', encoding='utf-8')
        # The wrapper hashes the platform's own output name (ms1_recomp.exe on
        # Windows, ms1_recomp elsewhere). The mocked compiler creates that inert
        # output; the launcher's selected executable fixture is left as it is.
        output = binary / ('ms1_recomp.exe' if os.name == 'nt' else 'ms1_recomp')
        commands = []
        def compile_boundary(command, *args, **kwargs):
            commands.append([str(x) for x in command])
            if command[1] == '-S':
                (binary / 'renderer-optimization.json').write_text('{"enabled":false}', encoding='utf-8')
                (binary / 'runtime-optimization.json').write_text('{"enabled":false}', encoding='utf-8')
                # The two build levels write their records in the configure step. The
                # boundary mirrors the command unless the test authors the record.
                authored = getattr(self, 'level_records', {})
                (binary / 'native-game-optimization.json').write_text(authored.get('native-game-optimization.json',
                    '{"enabled":%s}' % ('true' if '-DPORT_OPTIMIZE_NATIVE_GAME=ON' in command else 'false')), encoding='utf-8')
                (binary / 'crt.json').write_text(authored.get('crt.json',
                    '{"release":%s}' % ('true' if '-DPORT_RELEASE_CRT=ON' in command else 'false')), encoding='utf-8')
                # ThinLTO and PGO follow the same pattern: mode and directory come from the command.
                mode = next(c.partition('=')[2] for c in map(str, command) if c.startswith('-DPORT_PGO_MODE='))
                directory = next(c.partition('=')[2] for c in map(str, command) if c.startswith('-DPORT_PGO_DIR='))
                (binary / 'lto-pgo.json').write_text(authored.get('lto-pgo.json',
                    '{"lto":%s,"pgo":{"mode":"%s","directory":%s,"profile_sha256":null}}' % (
                        'true' if '-DPORT_LTO=ON' in command else 'false', mode,
                        json.dumps(directory or None))), encoding='utf-8')
            if command[1] == '--build':
                if not output.exists():
                    output.write_bytes(b'authored inert build output; never executed')
                if change_during_build:
                    self.write_source(self.source, UNSUPPORTED)
        # The authored trees are lifts of this checkout: stamp them so the lift gate (#424) passes.
        import lift_manifest
        for stage in ('ppu', 'spu'):
            (self.cfg['generated'] / stage).mkdir(parents=True, exist_ok=True)
            lift_manifest.write(self.cfg['generated'] / stage, lift_manifest.manifest(stage))
        with patch.object(project, 'ROOT', self.root), patch.object(project, 'config', return_value=self.cfg), \
             patch.object(project, 'build_environment', return_value={}), \
             patch.object(project, 'logged_run', side_effect=compile_boundary), \
             patch.object(project.subprocess, 'run'), \
             patch.object(sys, 'argv', ['project.py', 'build', *options]), redirect_stdout(io.StringIO()):
            project.main()
        return commands, json.loads((self.exe.parent / 'build_identity.json').read_text())

    def test_build_wrapper_records_build_levels(self):
        _, record = self.build(['--optimize', '--optimize-native-game', '--release-crt'])
        self.assertIs(record['native_game_optimization']['enabled'], True)
        self.assertIs(record['release_crt'], True)

    def test_build_wrapper_refuses_a_disagreeing_level_record(self):
        self.level_records = {'native-game-optimization.json': '{"enabled":false}', 'crt.json': '{"release":false}'}
        with self.assertRaisesRegex(SystemExit, 'did not match the requested mode'):
            self.build(['--optimize', '--optimize-native-game'])
        with self.assertRaisesRegex(SystemExit, 'did not match the requested mode'):
            self.build(['--release-crt'])

    def test_build_wrapper_records_curated_default_and_capabilities(self):
        commands, record = self.build()
        output = self.root / 'build/native' / ('ms1_recomp.exe' if os.name == 'nt' else 'ms1_recomp')
        self.assertEqual(record['path'], str(output))
        self.assertEqual(record['sha256'], hashlib.sha256(output.read_bytes()).hexdigest())
        self.assertTrue(self.exe.is_file())
        self.assertIn('-DPS3RECOMP_DIR=' + str(self.source.resolve()), commands[0])
        self.assertEqual(record['runtime_capabilities'], {'policy_interpreter': True})
        self.assertEqual(record['runtime_capabilities_source_sha256'], self.record['runtime_capabilities_source_sha256'])
        self.assertTrue(record['native_world_transforms'])
        self.assertTrue(record['native_job_wait'])
        self.assertTrue(record['native_job_wait_profile'])
        self.assertFalse(record['replay_backbuffer_capture'])
        self.assertFalse(record['native_visibility_batch'])
        self.assertFalse(record['job_capture'])
        self.assertFalse(record['job_capture_execution_filter'])
        self.assertFalse(record['job_capture_queue_history'])
        self.assertFalse(record['job_capture_policy_state'])
        self.assertFalse(record['job_capture_module_identity'])
        self.assertIn('-DPORT_ENABLE_JOB_CAPTURE=OFF', commands[0])
        self.assertIn('-DPORT_QUEUE_CALL_OBSERVATION=OFF', commands[0])

    def test_build_without_native_wait_has_no_profile_capability(self):
        commands, record = self.build(['--no-native-job-wait'])
        self.assertFalse(record['native_job_wait'])
        self.assertFalse(record['native_job_wait_profile'])
        self.assertIn('-DPORT_NATIVE_JOB_WAIT=OFF', commands[0])

    def test_build_records_backbuffer_capability_and_visibility_batch(self):
        backend = self.source / 'libs/video/rsx_d3d12_backend.c'
        backend.parent.mkdir(parents=True)
        backend.write_text('/* authored fixture */\ngetenv("RSX_CAP_BACKBUFFER_ONLY");\n',
                           encoding='utf-8')
        commands, record = self.build(['--native-visibility-batch'])
        self.assertEqual(record['replay_backbuffer_capture'], os.name == 'nt')
        self.assertTrue(record['native_visibility_batch'])
        self.assertIn('-DPORT_NATIVE_VISIBILITY_BATCH=ON', commands[0])

    def test_wait_profile_legacy_paths_and_strict_capability(self):
        digest = '130a5ecc9913fbdcfce80080643aa403e0c4c86bc2e9e62fc2e7f2c5e32bc1f1'
        for path in ('src/motorstorm/job_wait_adapter.cpp',
                     'src\\motorstorm\\job_wait_adapter.cpp'):
            identity = dict(native_job_wait=True, native_world_sources_sha256={path: digest})
            self.assertTrue(profile.supports_job_wait_profile(identity))
            identity['native_job_wait_profile'] = False
            self.assertFalse(profile.supports_job_wait_profile(identity))
        for capability in (False, None, 1, '1'):
            self.assertFalse(profile.supports_job_wait_profile(dict(
                native_job_wait=True, native_job_wait_profile=capability)))

    def test_capture_build_records_all_observers(self):
        commands, record = self.build(['--capture-jobs'])
        for option in ('PORT_ENABLE_JOB_CAPTURE', 'PORT_QUEUE_CALL_OBSERVATION',
                       'PS3RECOMP_ATOMIC_OBSERVATION', 'PS3RECOMP_EXECUTION_OBSERVATION',
                       'PS3RECOMP_SPURS_SCHEDULER_OBSERVATION'):
            self.assertIn('-D' + option + '=ON', commands[0])
        self.assertIn('-DPORT_CAPTURE_ALLOW_UNLIFTED=OFF', commands[0])
        self.assertTrue(record['job_capture'])
        self.assertTrue(record['queue_call_observation'])
        self.assertTrue(record['job_capture_execution_filter'])
        self.assertTrue(record['job_capture_queue_history'])
        self.assertTrue(record['job_capture_policy_state'])
        self.assertTrue(record['job_capture_module_identity'])

    def test_build_wrapper_records_selected_unsupported_source(self):
        other = self.root / 'selected toolkit'
        self.write_source(other, UNSUPPORTED)
        commands, record = self.build(['--ps3recomp-dir', str(other)])
        self.assertIn('-DPS3RECOMP_DIR=' + str(other.resolve()), commands[0])
        self.assertEqual(record['ps3recomp_dir'], str(other.resolve()))
        self.assertEqual(record['runtime_capabilities'], {'policy_interpreter': False})

    def test_source_change_during_build_cannot_publish_new_identity(self):
        with self.assertRaisesRegex(SystemExit, 'changed during the build'):
            self.build(change_during_build=True)
        self.assertEqual(json.loads((self.exe.parent / 'build_identity.json').read_text()), self.record)

    def test_historical_real_unsupported_source(self):
        if HISTORICAL_ROOT is None:
            self.skipTest('Use --historical-runtime for the pinned real-source check')
        data = (HISTORICAL_ROOT / profile.CAPABILITY_SOURCE).read_bytes()
        self.assertEqual(hashlib.sha1(b'blob ' + str(len(data)).encode() + b'\0' + data).hexdigest(), HISTORICAL_BLOB)
        self.record.update(profile.runtime_identity(HISTORICAL_ROOT))
        self.assertEqual(self.record['runtime_capabilities'], {'policy_interpreter': False})
        self.save_record()
        self.rejected('does not support.*toolkit-default')
        record, env = self.launch('--execution-profile', 'toolkit-default')
        self.assertEqual(record['build_identity'], self.record)
        self.assertFalse(any(k.startswith('SPU_') for k in env))


    def test_menu_build_rejects_original_replay_before_launch(self):
        self.record['menu_boot'] = True
        self.save_record()
        with patch('menu_replay.load_profile', return_value={'elf_sha256': self.record['elf_sha256']}), patch.object(launcher, 'require_worktree_private_replay'):
            self.rejected('Replay startup differs', '--menu-replay', str(self.root / 'profile.json'))

    def test_menu_build_accepts_menu_replay(self):
        self.record['menu_boot'] = True
        self.save_record()
        profile = {'elf_sha256': self.record['elf_sha256'], 'startup': 'menu'}
        with patch('menu_replay.load_profile', return_value=profile), patch.object(launcher, 'require_worktree_private_replay'):
            record, env = self.launch('--menu-replay', str(self.root / 'profile.json'))
        self.assertEqual(env['MS_BOOT_MENU'], '1')

    def test_replay_ticket_requires_each_ticket_page_hook(self):
        from native_game_binding import REPLAY_TICKET
        entries = self.camera_bindings(*REPLAY_TICKET)
        required = '--replay-ticket requires'
        for present in (None, [], [None], *(entries[:i] + entries[i + 1:] for i in range(len(entries))),
                        entries[:-1] + [dict(entries[-1], reference_body_sha256='0' * 64)]):
            with self.subTest(present=present):
                self.record.update(native_world_binding={'bindings': present})
                self.save_record()
                self.rejected(required, '--replay-ticket', '7')
        self.record.update(native_world_binding={'bindings': entries})
        self.save_record()
        with patch.dict(os.environ, {'MS_REPLAY_TICKET': '3'}):
            launch, env = self.launch('--replay-ticket', '7')
        for settings in (env, launch['environment']):
            self.assertEqual(settings['MS_REPLAY_TICKET'], '7')

    def test_replay_ticket_range(self):
        for ticket in ('0', '22', '-1'):
            with self.subTest(ticket=ticket):
                self.rejected('Replay ticket must be 1..21', '--replay-ticket', ticket)

    def test_replay_ticket_default_clears_inherited_setting(self):
        with patch.dict(os.environ, {'MS_REPLAY_TICKET': '7'}):
            launch, env = self.launch()
        for settings in (env, launch['environment']):
            self.assertNotIn('MS_REPLAY_TICKET', settings)

    def test_menu_boot_uses_selected_capability(self):
        self.record['menu_boot'] = True
        self.save_record()
        with patch.dict(os.environ, {'MS_BOOT_MENU': '0'}):
            record, env = self.launch()
        self.assertEqual(env['MS_BOOT_MENU'], '1')
        self.assertEqual(record['environment']['MS_BOOT_MENU'], '1')

    def test_original_intro_selection(self):
        self.record['menu_boot'] = True
        self.save_record()
        with patch.dict(os.environ, {'MS_BOOT_MENU': '1'}):
            record, env = self.launch('--original-intro')
        self.assertEqual(env['MS_BOOT_MENU'], '0')
        self.assertEqual(record['environment']['MS_BOOT_MENU'], '0')

    def test_legacy_build_sanitizes_boot_selection(self):
        with patch.dict(os.environ, {'MS_BOOT_MENU': '1'}):
            record, env = self.launch()
        self.assertEqual(env['MS_BOOT_MENU'], '0')
        self.assertEqual(record['environment']['MS_BOOT_MENU'], '0')



    def test_selected_depth_capability_is_independent_of_default_build(self):
        default_identity = self.exe.parent / 'build_identity.json'
        self.exe = self.root / 'selected/ms1_recomp.exe'
        self.exe.parent.mkdir()
        self.exe.write_bytes(b'authored inert executable identity; never executed')
        self.record.update(path=str(self.exe), depth_observer=True, native_depth_query=True)
        self.save_record()
        default_identity.write_text(json.dumps(dict(self.record, depth_observer=False,
                                                    native_depth_query=False)))
        launch, env = self.launch('--executable', str(self.exe), '--depth-observer',
                                  '--native-depth', '1')
        self.assertEqual(launch['build_identity'], self.record)
        self.assertEqual(env['MS_DEPTH_OBSERVER'], '1')
        self.assertEqual(env['MS_NATIVE_DEPTH'], '1')

    def test_default_build_cannot_admit_unsupported_selected_depth(self):
        default_identity = self.exe.parent / 'build_identity.json'
        self.exe = self.root / 'selected/ms1_recomp.exe'
        self.exe.parent.mkdir()
        self.exe.write_bytes(b'authored inert executable identity; never executed')
        self.record.update(path=str(self.exe), depth_observer=False, native_depth_query=False)
        self.save_record()
        default_identity.write_text(json.dumps(dict(self.record, depth_observer=True,
                                                    native_depth_query=True)))
        self.rejected('matching --depth-observer build', '--executable', str(self.exe),
                      '--depth-observer', '--native-depth', '1')

    def test_havok_threads_default_is_game_count_and_rejects_unmatched_build(self):
        for count in ('-1', '7'):
            self.rejected('Havok thread count must be 0 \\(game count\\) or 1\\.\\.6',
                          '--havok-threads', count)
        self.rejected('requires a matching --havok-threads build', '--havok-threads', '4')
        with patch.dict(os.environ, {'MS_HAVOK_THREADS': '4'}):
            record, env = self.launch()
        self.assertEqual(env['MS_HAVOK_THREADS'], '0')
        self.assertEqual(record['environment']['MS_HAVOK_THREADS'], '0')

    def test_havok_threads_selection_is_recorded(self):
        # The flag must come from the record of the selected executable, not
        # build/native's (the pattern of the depth observer test above).
        default_identity = self.exe.parent / 'build_identity.json'
        self.exe = self.root / 'selected/ms1_recomp.exe'
        self.exe.parent.mkdir()
        self.exe.write_bytes(b'authored inert executable identity; never executed')
        self.record.update(path=str(self.exe), havok_threads=False)
        self.save_record()
        default_identity.write_text(json.dumps(dict(self.record, havok_threads=True)))
        self.rejected('requires a matching --havok-threads build', '--executable', str(self.exe),
                      '--havok-threads', '4')
        self.record['havok_threads'] = True
        self.save_record()
        with patch.dict(os.environ, {'MS_HAVOK_THREADS': '2'}):
            record, env = self.launch('--executable', str(self.exe), '--havok-threads', '4')
        self.assertEqual(env['MS_HAVOK_THREADS'], '4')
        self.assertEqual(record['environment']['MS_HAVOK_THREADS'], '4')
        self.assertIs(record['build_identity']['havok_threads'], True)

    def test_native_memory_copy_default_overrides_inherited_environment(self):
        with patch.dict(os.environ, {'MS_NATIVE_MEMORY_COPY': '1',
                                     'MS_NATIVE_MEMORY_COPY_PROFILE': '1'}):
            record, env = self.launch()
        self.assertEqual(env['MS_NATIVE_MEMORY_COPY'], '0')
        self.assertEqual(env['MS_NATIVE_MEMORY_COPY_PROFILE'], '0')
        self.assertEqual(record['environment']['MS_NATIVE_MEMORY_COPY'], '0')
        self.assertEqual(record['environment']['MS_NATIVE_MEMORY_COPY_PROFILE'], '0')

    def test_native_memory_copy_rejects_invalid_value(self):
        # argparse rejects the value: exit code 2, before admission or pruning.
        with redirect_stderr(io.StringIO()) as errors:
            with self.assertRaises(SystemExit) as caught:
                self.launch('--native-memory-copy', 'shadow')
        self.assertEqual(caught.exception.code, 2)
        self.assertIn('invalid choice', errors.getvalue())
        self.assertEqual(self.calls, [])
        self.prune.assert_not_called()
        self.assertFalse((self.root / 'temp/runs').exists())

    def test_native_memory_copy_requires_a_bound_selected_build(self):
        # The flag must come from the record of the selected executable, not
        # build/native's (the pattern of the Havok threads test above).
        default_identity = self.exe.parent / 'build_identity.json'
        self.exe = self.root / 'selected/ms1_recomp.exe'
        self.exe.parent.mkdir()
        self.exe.write_bytes(b'authored inert executable identity; never executed')
        default_identity.write_text(json.dumps(dict(self.record, memory_copy=True)))
        message = 'Native memory copy requires a matching --native-memory-copy build'
        # The selected build does not state the flag, then states it as off.
        self.save_record()
        self.rejected(message, '--executable', str(self.exe), '--native-memory-copy', '1')
        self.record['memory_copy'] = False
        self.save_record()
        self.rejected(message, '--executable', str(self.exe), '--native-memory-copy', '1')
        self.record['memory_copy'] = True
        self.save_record()
        with patch.dict(os.environ, {'MS_NATIVE_MEMORY_COPY': '0'}):
            record, env = self.launch('--executable', str(self.exe), '--native-memory-copy', '1')
        self.assertEqual(env['MS_NATIVE_MEMORY_COPY'], '1')
        self.assertEqual(env['MS_NATIVE_MEMORY_COPY_PROFILE'], '0')
        self.assertEqual(record['environment']['MS_NATIVE_MEMORY_COPY'], '1')
        self.assertEqual(record['environment']['MS_NATIVE_MEMORY_COPY_PROFILE'], '0')
        self.assertIs(record['build_identity']['memory_copy'], True)

    def test_native_memory_copy_rejects_stale_build_identity(self):
        # The record says the copy is bound, but its hash no longer describes
        # the selected executable: admission refuses it before the guard runs.
        self.record['memory_copy'] = True
        self.save_record()
        self.exe.write_bytes(b'authored build newer than its record; never executed')
        self.rejected('executable does not match', '--native-memory-copy', '1')

    def test_native_memory_copy_profile_requires_the_switch(self):
        message = r'--native-memory-copy-profile requires --native-memory-copy 1'
        self.rejected(message, '--native-memory-copy-profile')
        self.rejected(message, '--native-memory-copy', '0', '--native-memory-copy-profile')
        self.record['memory_copy'] = True
        self.save_record()
        with patch.dict(os.environ, {'MS_NATIVE_MEMORY_COPY_PROFILE': '0'}):
            record, env = self.launch('--native-memory-copy', '1', '--native-memory-copy-profile')
        self.assertEqual(env['MS_NATIVE_MEMORY_COPY'], '1')
        self.assertEqual(env['MS_NATIVE_MEMORY_COPY_PROFILE'], '1')
        self.assertEqual(record['environment']['MS_NATIVE_MEMORY_COPY'], '1')
        self.assertEqual(record['environment']['MS_NATIVE_MEMORY_COPY_PROFILE'], '1')

    def test_native_memory_copy_build_records_the_flag(self):
        commands, record = self.build()
        self.assertFalse(record['memory_copy'])
        self.assertIn('-DPORT_NATIVE_MEMORY_COPY=OFF', commands[0])
        # The authored ELF is not the production ELF, so the request stays off.
        commands, record = self.build(['--native-memory-copy'])
        self.assertFalse(record['memory_copy'])
        self.assertIn('-DPORT_NATIVE_MEMORY_COPY=OFF', commands[0])


HISTORICAL_URL = 'https://github.com/robbe1912/ps3recomp.git'
HISTORICAL_COMMIT = '39a36296511c445707adabcd312f0b740cfbd694'


def fetch_historical(directory):
    """Fetch only the pinned toolkit commit's capability source (runtime code,
    no game data). Returns its root, or None with the reason printed."""
    git = ['git', '-C', str(directory)]
    try:
        subprocess.run(['git', 'init', '--quiet', str(directory)], check=True, capture_output=True, timeout=60)
        subprocess.run(git + ['fetch', '--quiet', '--depth', '1', '--filter=blob:none', HISTORICAL_URL, HISTORICAL_COMMIT],
                       check=True, capture_output=True, timeout=180)
        subprocess.run(git + ['sparse-checkout', 'set', '--no-cone', profile.CAPABILITY_SOURCE.as_posix()],
                       check=True, capture_output=True, timeout=60)
        subprocess.run(git + ['-c', 'advice.detachedHead=false', 'checkout', '--quiet', 'FETCH_HEAD'],
                       check=True, capture_output=True, timeout=180)
    except (OSError, subprocess.SubprocessError) as error:
        print(f'historical runtime unavailable ({error}); test_historical_real_unsupported_source will skip')
        return None
    return directory


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__, add_help=False)
    parser.add_argument('--historical-runtime', type=Path)
    parser.add_argument('--fetch-historical', action='store_true',
                        help='Fetch the pinned capability source when reachable; otherwise its test skips explicitly')
    options, remaining = parser.parse_known_args()
    with tempfile.TemporaryDirectory(prefix='runtime-profile-history-') as fetched:
        HISTORICAL_ROOT = options.historical_runtime
        if HISTORICAL_ROOT is None and options.fetch_historical:
            HISTORICAL_ROOT = fetch_historical(Path(fetched))
        result = unittest.main(argv=[sys.argv[0], *remaining], verbosity=2, exit=False).result
    sys.exit(0 if result.wasSuccessful() else 1)
