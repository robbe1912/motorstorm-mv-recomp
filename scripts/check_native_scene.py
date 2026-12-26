"""Compile the actual game bridge against authored memory; verify transaction and fallback."""
import os
from pathlib import Path
import platform
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[1]


def main():
    if platform.machine().lower() not in {'amd64', 'x86_64'}:
        raise SystemExit('Native scene regression requires x86-64')
    compiler = os.environ.get('MV_CLANG') or os.environ.get('CXX') or shutil.which('clang-cl' if os.name == 'nt' else 'c++')
    if not compiler:
        raise SystemExit('Set MV_CLANG/CXX to the native C++ compiler')
    out = ROOT/'build/self-tests/native-scene'
    out.mkdir(parents=True, exist_ok=True)
    fixture = ROOT/'scripts/fixtures'
    source = ROOT/'src/motorstorm'
    windows = os.name == 'nt'
    common = (['/nologo','/std:c++17','/O2','/UNDEBUG','/EHsc', '/DMOTORSTORM_SCENE_FIXTURE',
               '/I'+str(source),'/I'+str(fixture)] if windows else
              ['-std=c++17','-O2','-UNDEBUG','-fexceptions','-DMOTORSTORM_SCENE_FIXTURE',
               '-I'+str(source),'-I'+str(fixture)])

    def compile_file(path, name, vector=False):
        obj = out/(name+('.obj' if windows else '.o'))
        flags = (['/arch:AVX2','/fp:strict'] if windows else
                 ['-mavx2','-mfma','-ffp-contract=off','-frounding-math']) if vector else []
        command = [compiler,*common,*flags, '/c' if windows else '-c',str(path)]
        command += ['/Fo'+str(obj)] if windows else ['-o',str(obj)]
        result = subprocess.run(command,cwd=out,capture_output=True,text=True)
        (out/(name+'-build.log')).write_text(result.stdout+result.stderr)
        if result.returncode:
            raise SystemExit(result.stdout+result.stderr)
        return obj

    cpu = compile_file(source/'native_cpu.cpp','cpu-baseline')
    core = compile_file(source/'world_transforms.cpp','world-vector',True)
    fixture_obj = compile_file(fixture/'native_scene.cpp','fixture-baseline')

    def run(adapter, name, reference=False, mode=None, core=core):
        obj = compile_file(adapter,name)
        exe = out/(name+('.exe' if windows else ''))
        command = [compiler,str(cpu),str(core),str(fixture_obj),str(obj)]
        command += ['/Fe'+str(exe)] if windows else ['-o',str(exe)]
        built = subprocess.run(command,cwd=out,capture_output=True,text=True)
        (out/(name+'-link.log')).write_text(built.stdout+built.stderr)
        if built.returncode:
            raise SystemExit(built.stdout+built.stderr)
        env = dict(os.environ,MS_NATIVE_HIERARCHY=mode or ('0' if reference else '1'))
        result = subprocess.run([str(exe),*(['reference'] if reference else [mode] if mode else [])],env=env,capture_output=True,text=True)
        (out/(name+'-run.log')).write_text(result.stdout+result.stderr)
        return result

    actual = source/'scene_hierarchy.cpp'
    for reference in (False,True):
        result = run(actual,'reference' if reference else 'positive',reference)
        if result.returncode:
            raise SystemExit(result.stdout+result.stderr)
        print(result.stdout.strip())
    result = run(actual,'shadow',mode='shadow')
    assert result.returncode == 0 and result.stderr.count('SHADOW difference=') == 1, result.stdout+result.stderr
    print(result.stdout.strip())
    # The computation: underflow is +0 and no fallback, a stale root table neither falls back nor is used.
    transforms = (source/'world_transforms.cpp').read_text(encoding='utf-8')
    for name, token, replacement, label in (
            ('underflow','_mm_getcsr() & 0x0du','_mm_getcsr() & 0x1du','Underflow gives +0 without fallback'),
            ('minus-zero','''        result = _mm_andnot_ps(_mm_cmpeq_ps(result, _mm_setzero_ps()), result);
        _mm_storeu_ps(h.world[i].row[3].value, result);''','        _mm_storeu_ps(h.world[i].row[3].value, result);',
             'Tiny negative translation gives +0'),
            ('table-root','{ h.root[i] = owner; h.stale_roots = true; }','h.stale_roots = true;',
             'Stale root table does not fall back or change')):
        assert transforms.count(token) == 1, name
        changed = out/(name+'.cpp')
        changed.write_text(transforms.replace(token,replacement),encoding='utf-8')
        result = run(actual,'core-'+name,core=compile_file(changed,name,True))
        assert result.returncode == 1 and 'FAIL: '+label in result.stderr, (name,result.stdout+result.stderr)
        print(f'PASS {name} mutant is rejected')
    text = actual.read_text()
    token = 'native_commit_array(h.world_ea,h.expected_world)'
    assert text.count(token) == 1
    mutant = out/'bad-commit.cpp'
    mutant.write_text(text.replace(token,'native_commit_array(h.world_ea,h.before_world)'))
    result = run(mutant,'bad-commit')
    assert result.returncode == 1 and 'FAIL: Native world/flag transaction' in result.stderr, result.stdout+result.stderr
    print('PASS bad-commit mutant: returning without computed world writes is rejected')
    # Copy mutants: each must fail the equality test with the reference loop.
    for name, token, replacement, label in (
            ('no-swap','words[k]=bswap32(words[k]);','(void)0;','missing byte swap'),
            ('short-tail','for(;i<bytes;i+=4) {','for(;i+8<=bytes;i+=4) {','wrong tail length'),
            ('overrun','for(;i+32<=bytes;i+=32) {','for(;i<bytes;i+=32) {','read past the source'),
            # The vector variant runs in the second pass of the fixture, after the select call.
            ('vector-no-swap-16','const __m128i words=_mm_shuffle_epi8(_mm_loadu_si128(reinterpret_cast<const __m128i*>(source+i)),order);',
             'const __m128i words=_mm_loadu_si128(reinterpret_cast<const __m128i*>(source+i));','missing byte swap in the vector tail step'),
            ('vector-no-swap-32','const __m128i low=_mm_shuffle_epi8(_mm_loadu_si128(reinterpret_cast<const __m128i*>(source+i)),order);',
             'const __m128i low=_mm_loadu_si128(reinterpret_cast<const __m128i*>(source+i));','missing byte swap in the vector wide step')):
        assert text.count(token) == 1, token
        path = out/(name+'.cpp')
        path.write_text(text.replace(token,replacement))
        result = run(path, name)
        # A rejected copy mutant fails the equality check, or stops with a memory fault at the protected page.
        rejected = ('FAIL: Swap copy' in result.stderr and result.returncode == 1) or (result.returncode not in (0, 1) and 'PASS' not in result.stdout)
        assert rejected, name+': '+result.stdout+result.stderr
        print('PASS %s mutant: %s is rejected' % (name, label))
    # Compare mutants: each must miss the changed word of the fixture.
    for name, token, replacement, label in (
            ('compare-blind','if(bswap32(gword)!=eword)return true;','if(false)return true;','blind word compare'),
            ('compare-blind-vector','if(_mm_movemask_epi8(equal)!=0xffff)return true;','if(false)return true;','blind vector word compare')):
        assert text.count(token) == 1, token
        path = out/(name+'.cpp')
        path.write_text(text.replace(token,replacement))
        result = run(path, name)
        assert result.returncode == 1 and 'FAIL: Changed word compares equal' in result.stderr, name+': '+result.stdout+result.stderr
        print('PASS %s mutant: %s is rejected' % (name, label))


if __name__ == '__main__':
    main()
