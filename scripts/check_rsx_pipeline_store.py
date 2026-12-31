"""Game-free check of RSX_PIPELINE_PRELOAD (rsx_pipeline_recipe.h, rsx_d3d12_pipeline_store.inc).

1. The words of a pipeline: there and back, every byte of a description counts, unknown parts are refused.
2. Windows: sessions of the store on a D3D12 device (WARP, or the graphics card with --hardware). Each
   session is one process with one folder. The pipelines of the store must draw what new ones draw.
3. Damaged, torn, foreign, old, full and unread lists. Broken copies of the code must fail.
4. The renderer uses the store at the one place that creates pipelines for draws.
"""
import argparse, os, shutil, struct, subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VIDEO = ROOT / 'vendor/ps3recomp/libs/video'
WORK = ROOT / 'build/self-tests/rsx-pipeline-store'
FIXTURE = ROOT / 'scripts/fixtures/rsx_pipeline_store.c'
STORE, RECIPE = 'rsx_d3d12_pipeline_store.inc', 'rsx_pipeline_recipe.h'
HEAD = 48


def build(name, env, changes=(), defines=()):
    out = WORK / name
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    for file in (STORE, RECIPE):
        text = (VIDEO / file).read_text(encoding='utf-8')
        for old, new in changes:
            if old in text:
                assert text.count(old) >= 1, old
                text = text.replace(old, new)
        (out / file).write_text(text, encoding='utf-8')
    for old, _ in changes:
        assert any(old in (VIDEO / f).read_text(encoding='utf-8') for f in (STORE, RECIPE)), f'{name}: {old}'
    exe = out / 'store.exe'
    command = [env['MV_CLANG'], '/nologo', '/TC', '/std:c17', '/O1', '/W3', '/D_CRT_SECURE_NO_WARNINGS', '/D_WIN32_WINNT=0x0A00',
               *['/D' + d for d in ('PIPELINE_STORE_SESSIONS=8u', 'PIPELINE_STORE_PROGRAMS=2u', 'PIPELINE_STORE_REPEATS=16u', *defines)], '/I' + str(out), '/I' + str(VIDEO), '/I' + str(ROOT / 'vendor/ps3recomp/include'), str(FIXTURE), '/Fe' + str(exe), '/Fo' + str(out / 'store.obj'),
               '/link', 'd3d12.lib', 'dxgi.lib', 'd3dcompiler.lib', 'dxguid.lib', 'bcrypt.lib']
    run = subprocess.run(command, cwd=out, env=env, capture_output=True, text=True, errors='replace')
    if run.returncode:
        raise AssertionError(f'{name}: build failed: ' + (run.stdout + run.stderr)[-2500:])
    return exe


class Sessions:
    """One folder and the sessions that use it, one after the other."""

    def __init__(self, exe, name, env, hardware):
        self.exe, self.env, self.hardware = exe, env, hardware
        self.folder = exe.parent / name
        if self.folder.exists():
            shutil.rmtree(self.folder)
        self.folder.mkdir()
        self.list = self.folder / 'pipelines.rsx'

    def run(self, mode, ready, first=0, last=12):
        command = [str(self.exe), str(self.folder), mode, str(ready), str(first), str(last)] + (['--hardware'] if self.hardware else [])
        q = subprocess.run(command, cwd=self.exe.parent, env=self.env, capture_output=True, text=True, errors='replace', timeout=120)
        if q.returncode or 'PASS session' not in q.stdout:
            raise AssertionError(f'session {mode} ready={ready} {first}..{last}: {q.returncode} {(q.stderr + q.stdout)[-600:]}')
        return dict(part.split('=') for part in q.stdout.strip().splitlines()[-1].split() if '=' in part), q.stderr

    def records(self):
        raw = self.list.read_bytes()
        assert raw[:8] == b'RSXPIPE1', raw[:8]
        size = 4 * struct.unpack('<I', raw[8:12])[0] + 8
        assert (len(raw) - HEAD) % size == 0, 'the list has a torn end'
        return [raw[at:at + size] for at in range(HEAD, len(raw), size)]


def list_read(path, allowed):
    """Takes or gives back the right of this user to read the list: an open error other than "not found"."""
    user = subprocess.run(['whoami'], capture_output=True, text=True, errors='replace').stdout.strip()
    command = ['icacls', str(path), '/remove:d', user] if allowed else ['icacls', str(path), '/deny', f'{user}:(RD)']
    q = subprocess.run(command, capture_output=True, text=True, errors='replace')
    assert q.returncode == 0, (command, q.stdout, q.stderr)


def story(exe, env, hardware, full=False):
    """The sessions that every copy of the code goes through."""
    s = Sessions(exe, 'cache', env, hardware)
    got, _ = s.run('off', 0)
    assert got['created'] == '24' and not s.list.exists(), got          # 12 draws, twice
    got, log = s.run('once', 0)
    assert got['created'] == '12' and 'recipes=0 made=0 left=0' in log and '12 created' in log, (got, log)
    assert len(s.records()) == 12
    got, log = s.run('all', 12)
    assert got['created'] == '0' and 'recipes=12 made=12 left=0' in log and ' 0 created' in log, (got, log)
    assert len(s.records()) == 24                                       # each session names what it asked for
    s.run('busy', 0)
    count = len(s.records())
    s.run('slow', 12)                                                   # the thread looks for new recipes three times
    assert len(s.records()) == count + 12, (count, len(s.records()))
    # Two damaged records (one in the number of its session), and an end that was not written completely.
    raw = bytearray(s.list.read_bytes())
    record = len(s.records()[0])
    raw = raw[:HEAD + 12 * record]
    raw[HEAD + 3 * record + 100] ^= 1
    raw[HEAD + 5 * record + 3] ^= 1
    s.list.write_bytes(raw[:-10])
    got, log = s.run('all', 9)
    assert got['created'] == '3', got
    assert len(s.records()) == 21                                       # nine kept, twelve asked for
    got, _ = s.run('all', 12)
    assert got['created'] == '0', got
    # Only a torn end: the next records must not follow it.
    s.list.write_bytes(s.list.read_bytes()[:-10])
    got, _ = s.run('all', 12)
    assert got['created'] == '0' and len(s.records()) == 12 + 12, (got, len(s.records()))
    # A program that is not in the cache any more: its pipelines come on demand.
    victim = max((f for f in s.folder.glob('*.bin')), key=lambda f: b'authored' in f.read_bytes() and b'float4(16,32' in f.read_bytes())
    victim.unlink()
    got, log = s.run('all', 8)
    assert got['created'] == '4' and 'left=4' in log, (got, log)
    # Another root signature makes other pipelines. The list starts again.
    got, log = s.run('other-root', 0)
    assert got['created'] == '12' and 'recipes=0' in log, (got, log)
    got, _ = s.run('other-root', 12)
    assert got['created'] == '0', got
    # Recipes that no draw asked for in eight sessions leave the list.
    s.run('all', 0)
    for _ in range(8):
        got, _ = s.run('all', 12, 0, 5)
        assert got['created'] == '0', got
    got, log = s.run('all', 5, 0, 5)
    assert got['created'] == '0' and 'recipes=5' in log, (got, log)
    for _ in range(8):
        s.run('all', 5, 0, 5)
    assert len(s.records()) <= 5 * 2 + 16 + 5, len(s.records())        # a list of repeats is written anew
    # The list is there, and a session cannot read it: the open fails with another error, the memory does
    # not come, or the bytes do not arrive. The session makes its pipelines on demand, and the records of
    # the earlier sessions stay: a rewrite knows only what this session asked for.
    for cause in ('access-denied', 'no-memory', 'no-read'):
        before = s.list.read_bytes()
        if cause == 'access-denied':
            list_read(s.list, False)
        try:
            got, log = s.run('all' if cause == 'access-denied' else cause, 0)
        finally:
            if cause == 'access-denied':
                list_read(s.list, True)
        assert got['created'] == '12' and 'recipes=0 made=0 left=0' in log, (cause, got, log)
        assert s.list.read_bytes().startswith(before), f'{cause}: the session wrote a list that it could not read'
    if full:
        print('PASS sessions of the store' + (' on the graphics card' if hardware else ' on WARP'), flush=True)


def small(name, env, hardware, changes=()):
    """A store of eight places takes the six newest recipes of the list."""
    s = Sessions(build(name + '-small', env, changes, ['PIPELINE_STORE_MAX=8u']), 'cache', env, hardware)
    got, _ = s.run('once', 0, 0, 8)
    assert got['created'] == '8' and len(s.records()) == 8, got
    got, _ = s.run('once', 6, 8, 12)                                    # two of these four find a place
    assert got['created'] == '4' and len(s.records()) == 10, got
    raw = s.list.read_bytes()
    s.list.write_bytes(raw + b'torn')                                   # the list is written anew
    got, _ = s.run('once', 6, 4, 10)
    assert got['created'] == '0', got
    s.list.write_bytes(s.list.read_bytes()[:HEAD + 6 * len(s.records()[0])])    # only the part that was written anew
    got, _ = s.run('once', 6, 10, 12)
    assert got['created'] == '2' and len(s.records()) == 8, got
    got, _ = s.run('once', 6, 6, 12)
    assert got['created'] == '0', got


MUTANTS = [
    ('take-without-reference', 'pso = e->pso; pso->lpVtbl->AddRef(pso);', 'pso = e->pso;'),
    ('keep-without-reference', 'pso->lpVtbl->AddRef(pso); e->pso = pso;', 'e->pso = pso;'),
    ('damaged-records', 'if (r.check != pipeline_record_check(&r)) continue;', ''),
    ('damaged-records-made', 'if (r.check != pipeline_record_check(&r) || r.session', 'if (r.session'),
    ('torn-end-stays', '(size - sizeof(PipelineHead)) % sizeof r || ', ''),
    ('any-root', '!memcmp(bytes, &s_pipelines.head, sizeof s_pipelines.head))', '1)'),
    ('old-recipes-stay', ' || r.session + PIPELINE_STORE_SESSIONS < s_pipelines.session', ''),
    ('forgets-use', 'e->asked = 1; s_pipelines.taken++;', 's_pipelines.taken++;'),
    ('forgets-new', 'if (e) { e->asked = 1; if (!e->pso)', 'if (e) { if (!e->pso)'),
    ('writes-again', 'e->written = 1; out[n].session', 'out[n].session'),
    ('grows', ' || records > 2u * kept + PIPELINE_STORE_REPEATS', ''),
    ('swapped-programs', '(const unsigned char*)(recipe->word + 8), &ps', '(const unsigned char*)recipe->word, &ps'),
    ('keeps-pipelines', 'if (s_pipelines.entries[i].pso) s_pipelines.entries[i].pso->lpVtbl->Release(s_pipelines.entries[i].pso);', ';'),
    ('finds-by-place', 'if (!memcmp(&e->recipe, recipe, sizeof *recipe)) return e;', 'return e;'),
    ('oldest-first', 'for (u32 i = count; i-- > 0 && s_pipelines.count <', 'for (u32 i = 0; i < count && s_pipelines.count <'),
    ('no-room', 'PIPELINE_STORE_MAX - PIPELINE_STORE_MAX / 4u', 'PIPELINE_STORE_MAX'),
    ('turns-the-list', 'while (ok && i-- > 0) {', 'for (u32 end = i, k = 0; ok && k < end; k++) { i = k;'),
    ('other-program', 'known[i].hash != hash || known[i].bytes != bytes', '!known[i].bytes'),
    ('only-last-session', '    pipeline_store_pass(1, &made, &left);\n', ''),
    ('session-stays', 's_pipelines.session = newest + 1u;', 's_pipelines.session = 1u;'),
    ('unread-list-rewritten', '!unread && (!count ||', '(!count ||'),
    ('unread-not-set', 'unread = error != ERROR_FILE_NOT_FOUND && error != ERROR_PATH_NOT_FOUND;', '(void)error;'),
    ('unread-no-memory', 'if (!bytes) unread = 1;', 'if (!bytes) (void)0;'),
    ('unread-no-read', 'else if (!ReadFile(file, bytes, (DWORD)length.QuadPart, &got, NULL)) unread = 1;', 'else if (!ReadFile(file, bytes, (DWORD)length.QuadPart, &got, NULL)) (void)0;'),
]
WORDS = [(text, '') for text in ('F(SampleMask) ', 'F(DSVFormat) ', 'R(RasterizerState.DepthBiasClamp) ', 'F(DepthStencilState.StencilWriteMask) ',
                                 'RSX_PIPELINE_TARGET(F, 7) ', 'RSX_PIPELINE_FACE(F, BackFace) ', 'w[i] = e->SemanticIndex;', 'd->GS.BytecodeLength || ',
                                 'd->Flags != D3D12_PIPELINE_STATE_FLAG_NONE ||', 'e->AlignedByteOffset != i * 16u || ')]
WORDS += [('memcpy(w + 8, ps, 32);', '(void)ps;'), (' || e->InputSlot ||', '||')]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--hardware', action='store_true', help='Use the default graphics card instead of WARP.')
    args = ap.parse_args()
    if os.name != 'nt':
        raise SystemExit('This check needs Windows (D3D12).')
    sys.path.insert(0, str(ROOT / 'scripts'))
    from project import build_environment
    env = build_environment()
    exe = build('base', env)
    q = subprocess.run([str(exe), 'words'], cwd=exe.parent, env=env, capture_output=True, text=True, timeout=60)
    assert q.returncode == 0, q.stderr
    print(q.stdout.strip(), flush=True)
    for number, (text, change) in enumerate(WORDS):
        broken = build(f'words-{number}', env, [(text, change)])
        q = subprocess.run([str(broken), 'words'], cwd=broken.parent, env=env, capture_output=True, text=True, timeout=60)
        assert q.returncode == 1 and 'FAIL line=' in q.stderr, (text, q.returncode, q.stdout)
    print(f'PASS {len(WORDS)} broken descriptions rejected', flush=True)
    story(exe, env, args.hardware, full=True)
    small('base', env, args.hardware)
    print('PASS full store', flush=True)
    for name, old, new in MUTANTS:
        broken = build('mutant-' + name, env, [(old, new)])
        try:
            story(broken, env, args.hardware)
            small('mutant-' + name, env, args.hardware, [(old, new)])
        except (AssertionError, subprocess.TimeoutExpired) as failure:
            print(f'PASS mutant {name} rejected: {(str(failure) or 'the list differs').splitlines()[0][:150]}', flush=True)
            continue
        raise AssertionError(f'mutant {name} was not rejected')
    backend = (VIDEO / 'rsx_d3d12_backend.c').read_text(encoding='utf-8').replace('\r\n', '\n')
    site = backend.index('pso = pipeline_store_take(&recipe)')
    assert backend.count('shader_create_pso(') == 1 and 0 < backend.index('shader_create_pso(') - site < 200, 'the one creation for draws asks the store first'
    assert backend.index('pipeline_store_shutdown();') < backend.index('    release_d3d12_core_resources();\n\n    rsx_set_backend(NULL);'), 'the thread ends before the device goes'
    start = backend.index('            pipeline_store_start(')
    assert 0 < start - backend.index('(void**)&s_d3d.vp_root_sig);') < 200, 'the store starts with the root signature'
    print('PASS check_rsx_pipeline_store', flush=True)


if __name__ == '__main__':
    main()
