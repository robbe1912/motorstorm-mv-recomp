#!/usr/bin/env python3
"""Verify native SceneObjectList hot loops, wiring, fixture, and negative controls."""
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / 'src/motorstorm/scene_list_hot.cpp'
FIXTURE = ROOT / 'scripts/fixtures/native_scene_list_hot_fixture.cpp'
FIXTURE_DIR = ROOT / 'scripts/fixtures'

BINDING = ROOT / 'scripts/native_game_binding.py'
CMAKE = ROOT / 'src/motorstorm/native_world.cmake'
PROJECT = ROOT / 'scripts/project.py'
RUN = ROOT / 'scripts/run.py'
WORKFLOW = ROOT / '.github/workflows/source-audit.yml'

RB_CONTRACT = (
    "SCENE_RIGID_BODY_TRANSFORMS = Contract(PRODUCTION.elf_sha256,\n"
    "    '7831a88f62536e94b93a688fcd4d0c717681b5dd77ccb5f9b28ba9ebd171b401',\n"
    "    'func_006BFB38', 'game_original_scene_rigid_body_transforms_set',\n"
    "    'motorstorm_scene_rigid_body_transforms_set')"
)
CULL_CONTRACT = (
    "SCENE_GENERATE_CULL_LIST = Contract(PRODUCTION.elf_sha256,\n"
    "    '562634711e93bef2dc1c21a263c77316d36b8a5037ec1d8407a5c528ff8d5702',\n"
    "    'func_006BF098', 'game_original_scene_generate_cull_list',\n"
    "    'motorstorm_scene_generate_cull_list')"
)

WIRING_PINS = (
    ('rb contract', BINDING, RB_CONTRACT),
    ('cull contract', BINDING, CULL_CONTRACT),
    ('known contracts', BINDING, 'SCENE_RIGID_BODY_TRANSFORMS, SCENE_GENERATE_CULL_LIST, MENU_VIDEO,'),
    ('binding cli flag', BINDING, "parser.add_argument('--native-scene-list-hot', action='store_true')"),
    ('binding selection', BINDING, 'if args.native_scene_list_hot:\n        selected.extend((SCENE_RIGID_BODY_TRANSFORMS, SCENE_GENERATE_CULL_LIST))'),
    ('cmake option', CMAKE, 'option(PORT_NATIVE_SCENE_LIST_HOT'),
    ('cmake skip tail', CMAKE, 'AND NOT PORT_NATIVE_SCENE_LIST_HOT)'),
    ('cmake binding flag', CMAKE, 'list(APPEND binding_options --native-scene-list-hot)'),
    ('cmake source', CMAKE, '"${MOTORSTORM_NATIVE_SOURCE_DIR}/scene_list_hot.cpp"'),
    ('project arg', PROJECT, "b.add_argument('--native-scene-list-hot',action='store_true'"),
    ('project define', PROJECT, 'f\'-DPORT_NATIVE_SCENE_LIST_HOT={"ON" if scene_list_hot else "OFF"}\','),
    ('project identity', PROJECT, "identity['scene_list_hot']=scene_list_hot"),
    ('run arg', RUN, "ap.add_argument('--native-scene-list-hot',choices=('0','1'),default='0'"),
    ('run guard', RUN, "if not identity.get('scene_list_hot') or identity.get('sha256') != admitted['exe_sha256']:"),
    ('run env', RUN, "env['MS_NATIVE_SCENE_LIST_HOT']=args.native_scene_list_hot"),
    ('run record', RUN, "record['environment']['MS_NATIVE_SCENE_LIST_HOT'] = env['MS_NATIVE_SCENE_LIST_HOT']"),
    ('workflow check', WORKFLOW, 'run: python scripts/check_native_scene_list_hot.py'),
)

MUTANTS = (
    ('drop-one-w-patch',
     'std::memcpy(mat + 60, one_be, 4);',
     '// mutant: skipped row3.w patch'),
    ('drop-dirty-flag-set',
     'vm_base[hier_ea + 0x1Cu] = 1u;',
     'vm_base[hier_ea + 0x1Cu] = 0u;'),
    ('drop-trans-nan-reset',
     'if (trans_bad) {',
     'if (false && trans_bad) {'),
    ('drop-rot-nan-reset',
     'if (!all_finite) {',
     'if (false && !all_finite) {'),
    ('invert-cull-flag',
     'if (flag != 0u) {',
     'if (flag == 0u) {'),
    ('clobber-cull-upper-bits',
     'cword[3] = static_cast<std::uint8_t>(cword[3] | 1u);',
     'cword[3] = 1u;'),
    ('drop-view-neg-xor',
     'neg_dir_dst[b] = static_cast<std::uint8_t>(view_dir[b] ^ neg_mask[b]);',
     'neg_dir_dst[b] = static_cast<std::uint8_t>(view_dir[b] ^ (neg_mask[b] & 0u));'),
    ('drop-fm-kind-check',
     'if (ppu_fm_kind[page]) return false;',
     'if (false && ppu_fm_kind[page]) return false;'),
    ('drop-alias-window',
     'if (ea < 0x50000000u && end > 0x45000000u) return false;',
     'if (false && ea < 0x50000000u && end > 0x45000000u) return false;'),
    ('drop-invalid-env',
     'if (present && value != "0" && value != "1") {',
     'if (false && present && value != "0" && value != "1") {'),
)


def pick_compiler():
    env_cxx = os.environ.get('CXX')
    candidates = [env_cxx] if env_cxx else []
    if os.name == 'nt':
        candidates.extend(('clang-cl', 'cl', 'clang++', 'g++'))
    else:
        candidates.extend(('g++', 'clang++'))
    for cand in candidates:
        if not cand:
            continue
        found = shutil.which(cand)
        if found:
            return found
    raise RuntimeError('No C++ compiler found')


def is_msvc_style(compiler):
    name = Path(compiler).name.lower()
    return name in ('cl', 'cl.exe', 'clang-cl', 'clang-cl.exe')


def compile_fixture(compiler, src_path, out_bin, fm4):
    if is_msvc_style(compiler):
        cmd = [
            compiler, '/nologo', '/std:c++20', '/O2', '/W4', '/WX', '/EHsc',
            '/D_CRT_SECURE_NO_WARNINGS',
            f'/I{FIXTURE_DIR}',
            '/DMOTORSTORM_SCENE_LIST_HOT_FIXTURE=1',
            f'/DPPU_FM4={fm4}',
            str(src_path), str(FIXTURE),
            f'/Fe:{out_bin}',
        ]
    else:
        cmd = [
            compiler, '-std=c++20', '-O2', '-Wall', '-Wextra', '-Werror',
            f'-I{FIXTURE_DIR}',
            '-DMOTORSTORM_SCENE_LIST_HOT_FIXTURE=1',
            f'-DPPU_FM4={fm4}',
            str(src_path), str(FIXTURE),
            '-o', str(out_bin),
        ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f'Compile failed ({cmd[0]}):\n{res.stdout}\n{res.stderr}')


def run_binary(binary, mode_value):
    env = dict(os.environ)
    if mode_value is None:
        env.pop('MS_NATIVE_SCENE_LIST_HOT', None)
    else:
        env['MS_NATIVE_SCENE_LIST_HOT'] = mode_value
    return subprocess.run([str(binary)], env=env, capture_output=True, text=True)


def check_wiring():
    for label, path, needle in WIRING_PINS:
        text = path.read_text(encoding='utf-8')
        if needle not in text:
            raise AssertionError(f'Missing wiring pin ({label}) in {path}')
    wf = WORKFLOW.read_text(encoding='utf-8')
    if wf.count('run: python scripts/check_native_scene_list_hot.py') < 2:
        raise AssertionError('Workflow must invoke check_native_scene_list_hot.py in both Linux and Windows jobs')


def run_suite(binary, expect_pass=True):
    r0 = run_binary(binary, '0')
    r1 = run_binary(binary, '1')
    r_bad = run_binary(binary, '2')
    ok = (r0.returncode == 0 and r1.returncode == 0 and r_bad.returncode != 0)
    if expect_pass and not ok:
        raise AssertionError(
            f'Fixture failed: mode0={r0.returncode} ({r0.stderr.strip()}) '
            f'mode1={r1.returncode} ({r1.stderr.strip()}) '
            f'mode2={r_bad.returncode} ({r_bad.stderr.strip()})'
        )
    return ok


def main():
    check_wiring()
    compiler = pick_compiler()
    source_text = SRC.read_text(encoding='utf-8')
    exe_suffix = '.exe' if os.name == 'nt' else ''

    with tempfile.TemporaryDirectory(prefix='scene_list_hot_') as tmp:
        tmp_dir = Path(tmp)
        for fm4 in (1, 0):
            out_bin = tmp_dir / f'fixture_fm4_{fm4}{exe_suffix}'
            compile_fixture(compiler, SRC, out_bin, fm4)
            run_suite(out_bin, expect_pass=True)

        for name, old, new in MUTANTS:
            if old not in source_text:
                raise AssertionError(f'Mutant anchor missing for {name}: {old!r}')
            mut_src = tmp_dir / f'mut_{name}.cpp'
            mut_src.write_text(source_text.replace(old, new, 1), encoding='utf-8')
            mut_bin = tmp_dir / f'mut_{name}{exe_suffix}'
            compile_fixture(compiler, mut_src, mut_bin, 1)
            if run_suite(mut_bin, expect_pass=False):
                raise AssertionError(f'Mutant survived: {name}')

    print(f'Verified native SceneObjectList hot loops ({compiler}, PPU_FM4=0/1, {len(MUTANTS)} mutants rejected)')


if __name__ == '__main__':
    main()
