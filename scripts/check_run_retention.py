"""Authored retention safety checks; never touches real runs."""
import datetime
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

import psutil
import prune_runs as retention
import run as native_launcher


class RetentionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name)
        (self.repo / '.git').mkdir()
        self.root = self.repo / 'temp/runs'
        self.root.mkdir(parents=True)
        self.old = self.run_dir('20200101T000000.000000Z')
        self.recent = [self.run_dir(f'209901{day:02d}T000000.000000Z') for day in range(1, 11)]
        self.new = self.recent[-1]
        self.live = patch.object(retention, 'native_live', return_value=False)
        self.live.start()

    def tearDown(self):
        self.live.stop()
        self.tmp.cleanup()

    def run_dir(self, name):
        p = self.root / name
        p.mkdir()
        (p / 'launch.json').write_text(json.dumps(dict(pid=2147483647,create_time=0,exe_sha256='0'*64,elf_sha256='1'*64)))
        (p / 'final.json').write_text(json.dumps(dict(reason='explicit stop marker')))
        (p / 'native.log').write_text('authored fixture log\n')
        (p / 'rsx/frame_01').mkdir(parents=True)
        (p / 'rsx/frame_01/backbuffer.bmp').write_bytes(b'authored disposable capture fixture')
        (p / 'rsx/frame_01/manifest.txt').write_text('authored metadata\n')
        return p

    def plan(self):
        return retention.plan(self.repo)

    def eligible(self):
        return {x['run'] for x in self.plan()['eligible']}

    def test_default_keeps_newest_ten(self):
        self.assertEqual(self.eligible(), {self.old.name})
        self.assertTrue(all(p.exists() for p in self.recent))

    def old_plan(self):
        return retention.plan(self.repo)

    def test_dry_run_does_not_remove(self):
        self.assertEqual([x['run'] for x in self.old_plan()['eligible']], [self.old.name])
        self.assertTrue(self.old.exists())

    def test_policy_cannot_be_weakened(self):
        with self.assertRaises(ValueError):
            retention.plan(self.repo, days=13)
        with self.assertRaises(ValueError):
            retention.plan(self.repo, keep=9)

    def test_archive_metadata_before_pruning(self):
        receipts = retention.apply(self.old_plan())
        self.assertFalse(self.old.exists())
        self.assertTrue(self.new.exists())
        with zipfile.ZipFile(receipts[0]['metadata_archive']) as z:
            self.assertEqual(z.read('native.log').decode().splitlines(), ['authored fixture log'])
            self.assertIn('rsx/frame_01/manifest.txt', z.namelist())
            self.assertNotIn('rsx/frame_01/backbuffer.bmp', z.namelist())
            self.assertIsNone(z.testzip())

    def test_doc_reference(self):
        (self.repo / 'docs').mkdir()
        (self.repo / 'docs/proof.md').write_text(f'temp/runs/{self.old.name}/rsx/frame_01/backbuffer.bmp')
        self.assertFalse(self.old_plan()['eligible'])

    def test_root_readme_reference(self):
        (self.repo / 'README.md').write_text(self.old.name)
        self.assertFalse(self.old_plan()['eligible'])

    def test_authored_source_not_disposable(self):
        (self.old / 'analysis.py').write_text('# authored source\n')
        self.assertFalse(self.old_plan()['eligible'])

    def test_profile_reference(self):
        (self.repo / 'temp/profile.json').write_text(json.dumps(dict(steps=[dict(reference=str(self.old / 'rsx/frame_01/backbuffer.bmp'))])))
        self.assertFalse(self.old_plan()['eligible'])

    def test_keep_marker(self):
        (self.old / '.keep').write_text('needed')
        self.assertFalse(self.old_plan()['eligible'])

    def test_unique_dump(self):
        (self.old / 'snapshot.dmp').write_bytes(b'authored')
        self.assertFalse(self.old_plan()['eligible'])

    def test_external_profile_pin(self):
        report = retention.plan(self.repo, extra_pins=[self.old.name])
        self.assertFalse(report['eligible'])

    def test_unexpected_exit(self):
        (self.old / 'final.json').write_text(json.dumps(dict(reason='guest process exited; inspect logs for outcome')))
        self.assertFalse(self.old_plan()['eligible'])

    def test_fatal_evidence(self):
        (self.old / 'native.err').write_text('FATAL ERROR: authored fixture')
        self.assertFalse(self.old_plan()['eligible'])

    def test_failed_replay(self):
        (self.old / 'menu-replay.json').write_text(json.dumps(dict(error='authored failure')))
        self.assertFalse(self.old_plan()['eligible'])

    def test_unfinalized(self):
        (self.old / 'final.json').unlink()
        self.assertFalse(self.old_plan()['eligible'])

    def test_live_native(self):
        with patch.object(retention, 'native_live', return_value=True):
            self.assertFalse(self.old_plan()['eligible'])

    def test_native_arriving_during_maintenance_prevents_startup(self):
        (self.old / '.keep').write_text('keep all fixture runs')
        with patch.object(retention, 'native_live', side_effect=[False, False, True]):
            with self.assertRaisesRegex(RuntimeError, 'native'):
                retention.automatic(self.repo)

    def test_live_recorded_pid(self):
        data = json.loads((self.old / 'launch.json').read_text())
        data.update(pid=os.getpid(), create_time=psutil.Process().create_time())
        (self.old / 'launch.json').write_text(json.dumps(data))
        self.assertFalse(self.old_plan()['eligible'])

    def test_new_pin_invalidates_stale_plan(self):
        report = self.old_plan()
        (self.old / '.keep').write_text('new pin')
        self.assertEqual(retention.apply(report), [])
        self.assertTrue(self.old.exists())

    def test_archive_failure_never_prunes(self):
        with patch.object(retention.zipfile, 'ZipFile', side_effect=OSError('authored archive failure')):
            with self.assertRaises(OSError):
                retention.apply(self.old_plan())
        self.assertTrue((self.old / 'native.log').exists())

    def disk_launch(self, free):
        exe = self.repo / 'build/native/ms1_recomp.exe'
        exe.parent.mkdir(parents=True, exist_ok=True)
        exe.write_bytes(b'authored dummy, not a native executable')
        cfg = {k: self.repo / k for k in ('elf', 'ffmpeg', 'userdata', 'disc')}
        cfg['elf'].write_bytes(b'authored target identity')
        (exe.parent / 'build_identity.json').write_text(json.dumps(dict(
            sha256=hashlib.sha256(exe.read_bytes()).hexdigest(),
            elf_sha256=hashlib.sha256(cfg['elf'].read_bytes()).hexdigest(),
            ps3recomp_dir=str(self.repo / 'authored-runtime'),
            runtime_capabilities={'policy_interpreter': True})))
        with patch.object(native_launcher, 'ROOT', self.repo), patch.object(native_launcher, 'config', return_value=cfg), \
             patch.object(native_launcher.psutil, 'process_iter', return_value=[]), \
             patch.object(native_launcher.psutil, 'disk_usage', return_value=SimpleNamespace(free=free)), \
             patch.object(native_launcher.subprocess, 'STARTUPINFO', return_value=SimpleNamespace(dwFlags=0), create=True), \
             patch.object(native_launcher.subprocess, 'STARTF_USESHOWWINDOW', 1, create=True), \
             patch.object(native_launcher.subprocess, 'CREATE_NO_WINDOW', 0, create=True), \
             patch.object(native_launcher.subprocess, 'Popen', side_effect=RuntimeError('launch boundary reached; no process created')) as launch, \
             patch('sys.argv', ['run.py', '--seconds', '1']):
            try:
                native_launcher.main()
            finally:
                for call in launch.call_args_list:
                    call.kwargs['stdout'].close()
                    call.kwargs['stderr'].close()

    def test_low_disk_refuses_actual_launcher(self):
        with self.assertRaisesRegex(SystemExit, 'disk'):
            self.disk_launch(15 * 1024**3)

    def test_adequate_disk_reaches_launch_boundary(self):
        with self.assertRaisesRegex(RuntimeError, 'launch boundary reached'):
            self.disk_launch(16 * 1024**3)

    def test_menu_replay_inputs_cannot_escape_worktree(self):
        private = self.repo / 'temp/replay'
        private.mkdir(parents=True)
        profile_path = private / 'profile.json'
        reference = private / 'reference.bmp'
        reference.write_bytes(b'authored private reference')
        profile = dict(steps=[dict(reference=str(reference))],
                       target=dict(reference=str(reference), checks=[dict(reference=str(reference))]))
        with patch.object(native_launcher, 'ROOT', self.repo):
            native_launcher.require_worktree_private_replay(profile_path, profile)
            with tempfile.TemporaryDirectory() as external:
                profile['steps'][0]['reference'] = str(Path(external) / 'other-worktree.bmp')
                with self.assertRaisesRegex(SystemExit, 'Menu replay reference escapes'):
                    native_launcher.require_worktree_private_replay(profile_path, profile)
                profile['steps'][0]['reference'] = str(reference)
                profile['steps'][0]['stall'] = dict(reference=str(Path(external) / 'other-stalled.bmp'))
                with self.assertRaisesRegex(SystemExit, 'Menu replay stalled reference escapes'):
                    native_launcher.require_worktree_private_replay(profile_path, profile)
                del profile['steps'][0]['stall']
                with self.assertRaisesRegex(SystemExit, 'Menu replay profile escapes'):
                    native_launcher.require_worktree_private_replay(Path(external) / 'profile.json', profile)

    def test_junction_or_symlink_escape(self):
        with tempfile.TemporaryDirectory() as outside:
            sentinel = Path(outside) / 'source.txt'
            sentinel.write_text('must survive')
            link = self.old / 'external'
            if os.name == 'nt':
                command = "New-Item -ItemType Junction -Path '%s' -Target '%s' | Out-Null" % (str(link).replace("'", "''"), outside.replace("'", "''"))
                subprocess.run(['powershell', '-NoProfile', '-Command', command], check=True)
            else:
                link.symlink_to(outside, target_is_directory=True)
            try:
                self.assertFalse(self.old_plan()['eligible'])
                self.assertEqual(sentinel.read_text(), 'must survive')
            finally:
                if os.name == 'nt':
                    link.rmdir()
                else:
                    link.unlink()


class RunDirectoryTests(unittest.TestCase):
    """Two launches can read the same tick of the clock."""
    def test_same_tick_takes_the_next_name(self):
        tick = datetime.datetime(2026, 1, 2, 3, 4, 5, 678901, tzinfo=datetime.timezone.utc)
        times = [tick, tick, tick, tick + datetime.timedelta(microseconds=1)]
        with tempfile.TemporaryDirectory() as tmp:
            parent = Path(tmp) / 'temp/runs'
            first = native_launcher.new_run_directory(parent, lambda: times.pop(0))
            second = native_launcher.new_run_directory(parent, lambda: times.pop(0))
            self.assertEqual(first.name, '20260102T030405.678901Z')
            self.assertEqual(second.name, '20260102T030405.678902Z')
            self.assertEqual(times, [])
            self.assertEqual(len(list(parent.iterdir())), 2)

    def test_a_clock_that_stands_ends_with_a_message(self):
        tick = datetime.datetime(2026, 1, 2, tzinfo=datetime.timezone.utc)
        with tempfile.TemporaryDirectory() as tmp, patch.object(native_launcher.time, 'sleep'):
            native_launcher.new_run_directory(Path(tmp), lambda: tick)
            with self.assertRaisesRegex(SystemExit, 'No free run directory'):
                native_launcher.new_run_directory(Path(tmp), lambda: tick)


if __name__ == '__main__':
    unittest.main()
