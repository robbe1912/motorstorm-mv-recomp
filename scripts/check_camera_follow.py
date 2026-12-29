'''Check the race camera step and its limit (MS_CAMERA_FOLLOW_TIME, src/motorstorm/camera_follow.cpp)

No game runs and no game file is read (scripts/race_clock_check.py).

Run: python scripts/check_camera_follow.py
'''

import os
from pathlib import Path
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import native_game_binding as binding  # noqa: E402
import race_clock_check  # noqa: E402

MODULE = 'camera_follow.cpp'
# Each change names a rate and the start of the CHECK expression that must fail.
MUTANTS = (
    (MODULE, 'std::min(race_clock::frames(), 1.0) : 1.0', 'race_clock::frames() : 1.0', '20', 'seen.calls'),
    (MODULE, 'value * frames\n', 'value * 1.0\n', '60', 'near(chase.way'),
    (MODULE, '? value / frames\n', '? value * 1.0\n', '60', 'gap < 0.25'),
    (MODULE, ': 1.0 - std::pow(1.0 - value, frames)', ': value', '60', 'near(std::log(chase.filter)'),
    (MODULE, 'vm_write32(kNumbers[i].address, before[i])', 'if (i) vm_write32(kNumbers[i].address, before[i])', '60', 'kept()'),
    (MODULE, 'inside ? 1.0 : race_frames()', 'inside && !context ? 1.0 : race_frames()', '60', 'near(fixed_step, std::min'),
    (MODULE, 'if (frames <= 0.0) frames = pause_frames();', 'if (frames <= 0.0) frames = 0.0 * pause_frames();', '60', 'near(fixed_step, on'),
    (MODULE, '* 1e-6 / race_clock::kFrame, 1.0)', '* 1e-6 / race_clock::kFrame, 100.0)', '60', 'near(fixed_step, on'),
    (MODULE, '    if (frames == 1.0 || frames <= 0.0) {\n', '    if (frames == 1.0) {\n', '60', 'near(fixed_step, on'),
    (MODULE, ', {0x100622D8, Number::way}', '', '60', 'near(chase.way'),
    (MODULE, '{0x100622DC, Number::part}, ', '', '60', 'near(std::log(chase.target)'),
    (MODULE, ', {0x100622E0, Number::part}', '', '60', 'near(std::log(chase.target)'),
    (MODULE, ', {0x10139898, Number::part}', '', '60', 'near(std::log(chase.filter)'),
    (MODULE, 'run(context, game_original_vehicle_camera)', 'game_original_vehicle_camera(context)', '60', 'gap < 0.25'),
    (MODULE, ' - before.place[i]) / frames', ' - before.place[i]) / 1.0', '60', 'eye_gap'),
    (MODULE, 'kept = std::pow(damping, frames)', 'kept = damping', '60', 'near(get(kOffset), on'),
    (MODULE, 'const double way = valid ?', 'const double way = valid || true ?', '60', 'near(get(kOffset), on'),
    (MODULE, 'race_clock::write_float(kOffset + 4 * i,', 'if (!i) race_clock::write_float(kOffset + 4 * i,', '60', 'near(get(kOffset + 4)'),
    (MODULE, ' || !std::memcmp(&before, &after, sizeof after)) return;', ') return;', '60', 'get(kOffset) == 1'),
    (MODULE, 'if (vm_read32(kView) == view) follow(', 'if (vm_read32(kView) == view || true) follow(', '60', 'get(kOffset) == 0'),
    (MODULE, 'kRealStep = 0xA0', 'kRealStep = 0x98', '60', 'near(fixed_step, on'),
    (MODULE, 'vm_write32(kNumbers[i].address, before[i]);', '{}', '60', 'kept()'),
    (MODULE, '        restore();\n        throw;', '        throw;', '60', 'kept()'),
    (MODULE, '        restore();\n        throw;', '        restore();\n        inside = true;\n        throw;', '60', 'near(step, 0.005)'),
    (MODULE, 'value * frames\n', '(kNumbers[i].address == 0x1000717C ? NAN : value * frames)\n', '60', 'finite_sample'),
    (MODULE, 'static_cast<float>(kept *', 'static_cast<float>(INFINITY + kept *', '60', 'finite_sample'),
    ('race_clock.h', 'std::getenv(name);', 'std::getenv(name); if (text && *text == \'2\') return true;', 'invalid', 'rejected'),
)
CLOCK = tuple((*change, '60', 'near(chase.way') for change in race_clock_check.CLOCK)


def check_log():
    texts = {name: (race_clock_check.SOURCES / name).read_text(encoding='utf-8') for name in (MODULE, 'race_clock.h')}
    with tempfile.TemporaryDirectory(prefix='camera-log-') as folder:
        target = race_clock_check.build(Path(folder) / 'log', 'camera_follow', texts)
        for camera, log in (('1', '1'), ('0', '1'), ('1', '0'), ('1', None)):
            env = dict(os.environ, MS_CAMERA_FOLLOW_TIME=camera)
            env.pop('MS_FRAME_TIME_LOG', None)
            if log is not None:
                env['MS_FRAME_TIME_LOG'] = log
            run = subprocess.run([str(target), 'log'], env=env, capture_output=True, text=True, timeout=120)
            expected = []
            if camera == log == '1':
                expected = ['[camera-follow] vehicle t1_frames=0.998970', '[camera-follow] fixed t1_frames=0.500010']
                expected += ['[camera-follow] vehicle t1_frames=0.300000'] * 255
            if run.returncode or run.stderr.splitlines() != expected:
                raise SystemExit(f'camera={camera} log={log}: unexpected camera steps\n{run.stdout}{run.stderr}')


if __name__ == '__main__':
    check_log()
    sys.exit(race_clock_check.check('camera_follow', 'MS_CAMERA_FOLLOW_TIME', (binding.VEHICLE_CAMERA, binding.FIXED_CAMERA),
                                    MUTANTS, clock=CLOCK, test_invalid=True))
