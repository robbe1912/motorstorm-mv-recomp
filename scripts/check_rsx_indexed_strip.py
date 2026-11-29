"""Check the production indexed uploaders with real attribute decoding and authored data.

Both strip forms run from one build: the expanded triangle list (default)
and the index buffer form of RSX_VP_IDXBUF=1 (argument "indexed").
"""
import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
VIDEO = ROOT / 'vendor/ps3recomp/libs/video'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=VIDEO / 'rsx_d3d12_backend.c')
    args = parser.parse_args()
    source = args.source.resolve()
    text = source.read_text(encoding='utf-8')
    start = text.index('static u32 upload_strip_vp_indexed(')
    end = text.index('\nstatic ', start + 1)
    buffer_start = text.index('static const rsx_vp_index_upload* upload_strip_vp_idxbuf(')
    buffer_end = text.index('\n}\n', buffer_start) + 3
    fixture = ROOT / 'scripts/fixtures/rsx_indexed_strip.c.in'
    template = fixture.read_text(encoding='utf-8')
    assert template.count('@INDEXED_STRIP_FUNCTION@') == 1
    assert template.count('@INDEX_BUFFER_FUNCTION@') == 1
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ')
    out = ROOT / 'temp/checks' / ('rsx-indexed-strip-' + stamp)
    out.mkdir(parents=True)
    c, exe = out / 'check.c', out / ('check.exe' if os.name == 'nt' else 'check')
    profile_start = text.index('/* RSX_VERTEX_PROFILE=1:')
    fetch_start = text.index('static void read_vp_vertex(', profile_start)
    fetch_end = text.index('\n/* VTX_POS=', fetch_start)
    assert template.count('@FETCH_VERTEX_FUNCTION@') == 1
    code = (template.replace('@INDEXED_STRIP_FUNCTION@', text[start:end])
            .replace('@INDEX_BUFFER_FUNCTION@', text[buffer_start:buffer_end])
            .replace('@FETCH_VERTEX_FUNCTION@', text[profile_start:fetch_end]))
    c.write_text(code, encoding='utf-8')
    fetch = VIDEO / 'rsx_vertex_fetch.c'
    include = ROOT / 'vendor/ps3recomp/include'
    env = os.environ.copy()
    if os.name == 'nt' and not env.get('CC'):
        from project import build_environment
        env = build_environment()
        cmd = [env['MV_CLANG'], '/nologo', '/O2', '/I' + str(include), '/I' + str(VIDEO),
               str(c), str(fetch), '/Fe' + str(exe), '/Fo' + str(out) + os.sep]
    else:
        cmd = [env.get('CC', 'cc'), '-std=c11', '-O2', '-I' + str(include), '-I' + str(VIDEO),
               '-o', str(exe), str(c), str(fetch), '-lm']
    # The production position printer is gated by VTX_POS. The fixture counts
    # fetched vertices through its stand-in for that printer, so enable it.
    env['VTX_POS'] = '1'
    # No inherited form switch: the fixture selects the form by its argument.
    env.pop('RSX_VP_IDXBUF', None)
    with (out / 'build.log').open('wb') as log:
        build = subprocess.run(cmd, env=env, stdout=log, stderr=subprocess.STDOUT, timeout=120)
    inputs = [source, fixture, fetch, VIDEO / 'rsx_vertex_fetch.h', VIDEO / 'rsx_commands.h',
              VIDEO / 'rsx_index_strip.h', VIDEO / 'rsx_upload_buffer.h', VIDEO / 'rsx_vp_layout.h', Path(__file__)]
    result = dict(command=cmd, build_returncode=build.returncode, game_inputs=False,
                  production_functions=['upload_strip_vp_indexed', 'upload_strip_vp_idxbuf', 'read_vp_vertex',
                                        'read_vp_vertex_packed', 'vp_put_vertex', 'rsx_vertex_fetch_prepare',
                                        'rsx_fetch_vertex_prepared', 'rsx_fetch_attrib'],
                  source_hashes={str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in inputs},
                  runs=[])
    if build.returncode:
        print((out / 'build.log').read_text(encoding='utf-8', errors='replace'))
    else:
        result['exe_sha256'] = hashlib.sha256(exe.read_bytes()).hexdigest()
        for mode, argument in (('expanded', []), ('indexed', ['indexed'])):
            with (out / ('run-' + mode + '.log')).open('wb') as log:
                run = subprocess.run([str(exe), *argument], env=env, stdout=log, stderr=subprocess.STDOUT, timeout=60)
            result['runs'].append(dict(mode=mode, command=[str(exe), *argument], returncode=run.returncode))
            print(mode + ':')
            print((out / ('run-' + mode + '.log')).read_text(encoding='utf-8', errors='replace'))
    (out / 'result.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    print('Evidence:', out)
    return build.returncode or any(run['returncode'] for run in result['runs'])


if __name__ == '__main__':
    sys.exit(main())
