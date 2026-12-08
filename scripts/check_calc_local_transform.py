"""Game-free checks for native CalcLocalTransformFromGlobal (0x000737F4)."""
import os
from pathlib import Path
import platform
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'src/motorstorm/calc_local_transform.cpp'
FIXTURE = ROOT / 'scripts/fixtures/native_calc_local_transform.cpp'
CMAKE = ROOT / 'src/motorstorm/native_world.cmake'
BINDING = ROOT / 'scripts/native_game_binding.py'
PROJECT = ROOT / 'scripts/project.py'
LAUNCHER = ROOT / 'scripts/run.py'

MUTANTS = (
    ('wrong-sub-sign',
     'const __m128 diff = _mm_sub_ps(g3, p3);',
     'const __m128 diff = _mm_add_ps(g3, p3);',
     'wrong translation difference sign'),
    ('drop-z-dot',
     'acc = _mm_add_ps(_mm_mul_ps(pz, vz), acc);',
     '(void)pz; (void)vz;',
     'dropped z-axis dot term'),
    ('hardcode-w3',
     'store_be_f4_with_w(out + 0x30, l3, w3_be);',
     '(void)w3_be; store_be_f4_with_w(out + 0x30, l3, 0u);',
     'ignored TOC w3 constant'),
    ('drop-align-guard',
     'if (((r3 | r4 | r5) & 0xFu) != 0 ||',
     'if (false ||',
     'missing alignment guard'),
    ('drop-overlap-guard',
     'if ((l_lo < p_hi && p_lo < l_hi) || (l_lo < g_hi && g_lo < l_hi)) {',
     'if (false && (l_lo < p_hi && p_lo < l_hi) && (l_lo < g_hi && g_lo < l_hi)) {',
     'missing overlap guard'),
    ('drop-nonfinite-guard',
     'if (non_finite_pair(p0, p1) || non_finite_pair(p2, p3) ||\n        non_finite_pair(g0, g1) || non_finite_pair(g2, g3)) {',
     'if (false && (non_finite_pair(p0, p1) || non_finite_pair(p2, p3) || non_finite_pair(g0, g1) || non_finite_pair(g2, g3))) {',
     'missing non-finite guard'),
    ('drop-plain-guard',
     'if (ppu_fm_kind[page]) return false;',
     'if (false && ppu_fm_kind[page]) return false;',
     'missing page route guard'),
    ('drop-slow-guard',
     'if (ppu_fm_slow || ppu_fm_spin_det) return false;',
     'if (false && (ppu_fm_slow || ppu_fm_spin_det)) return false;',
     'missing slow-mode guard'),
)


def check_wiring():
    assert 'CALC_LOCAL_TRANSFORM = Contract(' in BINDING.read_text(encoding='utf-8')
    assert '76f1c58cfccb58f8f2d00e0abf57ee3ffbf72a15413331aafd0ed7ae1e42c36c' in BINDING.read_text(encoding='utf-8')
    assert 'PORT_NATIVE_CALC_LOCAL_TRANSFORM' in CMAKE.read_text(encoding='utf-8')
    assert '--native-calc-local-transform' in PROJECT.read_text(encoding='utf-8')
    assert '--native-calc-local-transform' in LAUNCHER.read_text(encoding='utf-8')
    assert 'MS_NATIVE_CALC_LOCAL_TRANSFORM' in LAUNCHER.read_text(encoding='utf-8')
    print('PASS wiring: binding, cmake, project.py, and run.py')


def main():
    if platform.machine().lower() not in {'amd64', 'x86_64'}:
        raise SystemExit('Native calc_local_transform check requires x86-64')
    check_wiring()
    compiler = os.environ.get('MV_CLANG') or os.environ.get('CXX') or shutil.which('clang-cl' if os.name == 'nt' else 'c++')
    if not compiler:
        raise SystemExit('Set MV_CLANG/CXX to the native C++ compiler')
    out = ROOT / 'build/self-tests/calc-local-transform'
    out.mkdir(parents=True, exist_ok=True)
    windows = os.name == 'nt'
    inc = str(ROOT / 'scripts/fixtures')

    def build_and_run(src_path, name, fm4, env_val='1', args=()):
        exe = out / (f'{name}-fm{fm4}' + ('.exe' if windows else ''))
        if windows:
            cmd = [compiler, '/nologo', '/std:c++17', '/O2', '/fp:strict', '/W4', '/WX', '/EHsc',
                   '/D_CRT_SECURE_NO_WARNINGS', '/DMOTORSTORM_CALC_LOCAL_FIXTURE', f'/DPPU_FM4={fm4}', f'/I{inc}',
                   str(src_path), str(FIXTURE), f'/Fe{exe}']
        else:
            cmd = [compiler, '-std=c++17', '-O2', '-ffp-contract=off', '-frounding-math',
                   '-Wall', '-Wextra', '-Werror', '-fexceptions',
                   '-DMOTORSTORM_CALC_LOCAL_FIXTURE', f'-DPPU_FM4={fm4}', f'-I{inc}',
                   str(src_path), str(FIXTURE), '-o', str(exe)]
        built = subprocess.run(cmd, cwd=out, capture_output=True, text=True)
        if built.returncode:
            raise SystemExit(f'Build failed ({name}):\n{built.stdout}{built.stderr}')
        env = dict(os.environ, MS_NATIVE_CALC_LOCAL_TRANSFORM=env_val)
        return subprocess.run([str(exe), *args], env=env, capture_output=True, text=True)

    for fm4 in (1, 0):
        res = build_and_run(SOURCE, 'production', fm4, '1')
        if res.returncode:
            raise SystemExit(res.stdout + res.stderr)
        print(f'fm4={fm4}: {res.stdout.strip()}')

    ref = build_and_run(SOURCE, 'reference', 1, '0', ('reference',))
    if ref.returncode:
        raise SystemExit(ref.stdout + ref.stderr)
    print(ref.stdout.strip())

    bad = build_and_run(SOURCE, 'invalid', 1, '2', ('invalid-env',))
    if bad.returncode:
        raise SystemExit(bad.stdout + bad.stderr)
    print(bad.stdout.strip())

    text = SOURCE.read_text(encoding='utf-8')
    for name, old, new, label in MUTANTS:
        assert text.count(old) == 1, f'Missing unique mutant token: {old}'
        mpath = out / f'{name}.cpp'
        mpath.write_text(text.replace(old, new, 1), encoding='utf-8')
        res = build_and_run(mpath, name, 1, '1')
        if res.returncode == 0:
            raise SystemExit(f'Mutant {name} ({label}) survived:\n{res.stdout}{res.stderr}')
        print(f'PASS mutant {name}: {label} rejected')

    print(f'PASS: native CalcLocalTransformFromGlobal contract and {len(MUTANTS)} mutants rejected')


if __name__ == '__main__':
    main()
