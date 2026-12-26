"""Run the production cellVideoOutGetDeviceInfo on a guest buffer and check its SDK layout.

The colour-info block (0x14 bytes) sits between the header and the mode list,
so the modes start at +0x20, and each mode carries big-endian refresh-rate
flags. Mutants that drop the colour-info block or the refresh rates, or store
the rates in host byte order, must fail.
"""
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[1]
VIDEO = ROOT/'vendor/ps3recomp/libs/video'
TOOLKIT = ROOT/'vendor/ps3recomp'


def main():
    out = ROOT/'temp/checks'/('video-out-device-info-'+datetime.datetime.now(
        datetime.timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ'))
    out.mkdir(parents=True)
    fixture = ROOT/'scripts/fixtures/video_out_device_info.c'
    source = (VIDEO/'cellVideoOut.c').read_text(encoding='utf-8')
    header = (VIDEO/'cellVideoOut.h').read_text(encoding='utf-8')
    # The copied source finds ppu_memory.h through the include path.
    source = source.replace('#include "../../runtime/ppu/ppu_memory.h"', '#include "ppu_memory.h"')
    assert '#include "ppu_memory.h"' in source
    no_asserts = re.sub(r'^_Static_assert\(.*\n', '', header, flags=re.M)
    assert no_asserts != header
    colour = '    CellVideoOutColorInfo colorInfo;\n'
    rate = re.compile(r'^    info->availableModes\[idx\]\.refreshRates = .*\n', re.M)
    assert colour in header.replace('\r\n', '\n') and len(rate.findall(source.replace('\r\n', '\n'))) == 4
    cases = [('production', source, header, None),
             ('no-colour-info', source, no_asserts.replace('\r\n', '\n').replace(colour, ''),
              'colour-info block at +0x0C holds no mode bytes'),
             ('no-refresh-rates', rate.sub('', source.replace('\r\n', '\n')), header,
              'every mode has big-endian refresh-rate flags'),
             ('host-order-rates', source.replace('ps3_bswap16(CELL_VIDEO_OUT_REFRESH_RATE_59_94HZ)',
                                                 '(CELL_VIDEO_OUT_REFRESH_RATE_59_94HZ)'), header,
              'every mode has big-endian refresh-rate flags')]
    if os.name == 'nt':
        from project import build_environment
        env = build_environment()
        compiler = env['MV_CLANG']
    else:
        env = os.environ.copy()
        compiler = shutil.which(env.get('CC', 'cc'))
        if not compiler:
            raise SystemExit('A C11 compiler is required')
    includes = [TOOLKIT/'include', TOOLKIT/'runtime/ppu']
    results = []
    for name, code, head, failure in cases:
        folder = out/name
        folder.mkdir()
        (folder/fixture.name).write_bytes(fixture.read_bytes())
        (folder/'cellVideoOut.c').write_text(code, encoding='utf-8')
        (folder/'cellVideoOut.h').write_text(head, encoding='utf-8')
        exe = folder/('check.exe' if os.name == 'nt' else 'check')
        if os.name == 'nt':
            command = [compiler, '/nologo', '/std:c17', '/TC', '/O2', '/UNDEBUG', '/I'+str(folder),
                       *['/I'+str(p) for p in includes], str(folder/fixture.name), '/Fe'+str(exe)]
        else:
            command = [compiler, '-std=c11', '-O2', '-UNDEBUG', '-I'+str(folder),
                       *['-I'+str(p) for p in includes], str(folder/fixture.name), '-o', str(exe)]
        compiled = subprocess.run(command, cwd=folder, env=env, capture_output=True, timeout=120)
        (folder/'compile.log').write_bytes(compiled.stdout+compiled.stderr)
        if compiled.returncode:
            raise SystemExit(name+': '+(compiled.stdout+compiled.stderr).decode(errors='replace'))
        run = subprocess.run([str(exe)], cwd=folder, env=env, capture_output=True, timeout=30)
        output = (run.stdout+run.stderr).decode(errors='replace')
        (folder/'check.log').write_text(output)
        passed = (run.returncode == 0 and 'failures=0' in output if failure is None
                  else run.returncode == 1 and 'FAIL '+failure in output)
        results.append(dict(name=name, passed=passed, returncode=run.returncode))
        print(name+': '+('ok' if passed else 'UNEXPECTED')+' | '+' '.join(output.split()))
    (out/'result.json').write_text(json.dumps(dict(game_inputs=False, results=results, sha256={
        str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in
        (fixture, VIDEO/'cellVideoOut.c', VIDEO/'cellVideoOut.h')}), indent=2))
    print('Evidence:', out)
    if not all(row['passed'] for row in results):
        raise SystemExit('cellVideoOutGetDeviceInfo layout check failed')


if __name__ == '__main__':
    main()
