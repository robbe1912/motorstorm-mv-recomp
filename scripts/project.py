"""One entry point for local setup, regeneration and native builds."""
import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from launch_preset import BUILD as BUILD_PRESETS, fill_build, mark_build, unmark_build
import lift_manifest

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / 'vendor/ps3recomp/tools'

def config():
    p = ROOT / 'config/local.json'
    if not p.exists(): raise SystemExit('Run: python scripts/project.py setup --elf YOUR_ELF --disc YOUR_PS3_GAME --ffmpeg YOUR_FFMPEG')
    result=json.loads(p.read_text())
    return {k: (ROOT / v).resolve() if isinstance(v, str) else v for k,v in result.items()}

def run(args, **kwargs):
    subprocess.run([str(x) for x in args], cwd=ROOT, check=True, **kwargs)

def logged_run(args, log_path, **kwargs):
    log_path.parent.mkdir(parents=True, exist_ok=True)
    print('Diagnostics:', log_path, flush=True)
    with log_path.open('wb') as output:
        result = subprocess.run([str(x) for x in args], cwd=ROOT,
                                stdout=output, stderr=subprocess.STDOUT, **kwargs)
    if result.returncode:
        # Preserve the entire log; show a bounded tail for immediate diagnosis.
        with log_path.open('rb') as source:
            source.seek(max(0, log_path.stat().st_size - 8000))
            print(source.read().decode('utf-8', errors='replace'))
        raise SystemExit(f'Build failed ({result.returncode}); full log: {log_path}')

def ppu_patch_table(c, no_patches=False):
    """The guest instruction patch table that generate --stage ppu applies, or None."""
    # One table for each ELF build (docs/BUILDING.md). The debug build gets its table by
    # SHA256, so a dump saved as EBOOT.elf does not get the retail table.
    # The key "no_patches": true of config/local.json has the effect of --no-patches for
    # the generate and the build of that checkout.
    from native_game_binding import PRODUCTION
    debug=hashlib.sha256(c['elf'].read_bytes()).hexdigest()==PRODUCTION.elf_sha256
    patches=ROOT/'scripts/analysis/patches'/(('EBOOT_MSMVdbgUS' if debug else c['elf'].stem)+'.json')
    return patches if patches.is_file() and not (no_patches or c.get('no_patches')) else None

def build_environment():
    env=dict(os.environ)
    if os.name != 'nt': return env
    vswhere=Path(os.environ.get('ProgramFiles(x86)','C:/Program Files (x86)'))/'Microsoft Visual Studio/Installer/vswhere.exe'
    install=subprocess.check_output([str(vswhere),'-latest','-products','*','-requires','Microsoft.VisualStudio.Component.VC.Tools.x86.x64','-property','installationPath'],text=True).strip()
    if not install: raise SystemExit('Visual Studio C++ build tools are required')
    vcvars=Path(install)/'VC/Auxiliary/Build/vcvars64.bat'
    task=ROOT/'temp/vcvars.cmd'; task.parent.mkdir(exist_ok=True)
    task.write_text(f'@echo off\ncall "{vcvars}" >nul\nif errorlevel 1 exit /b 1\nset\n')
    output=subprocess.check_output(['cmd','/d','/c',str(task)],text=True)
    for line in output.splitlines():
        if '=' in line and not line.startswith('='):
            key,value=line.split('=',1); env[key]=value
    clang=Path(install)/'VC/Tools/Llvm/x64/bin/clang-cl.exe'
    if not clang.is_file(): raise SystemExit('Install Visual Studio LLVM/clang-cl tools')
    env['MV_CLANG']=str(clang)
    return env

def main():
    ap=argparse.ArgumentParser(description=__doc__); sub=ap.add_subparsers(dest='cmd',required=True)
    s=sub.add_parser('setup'); s.add_argument('--elf',required=True); s.add_argument('--disc',required=True); s.add_argument('--ffmpeg',required=True)
    s.add_argument('--keys-dir', default='game/private_keys', help='Private headers and optional keys.json')
    b=sub.add_parser('build'); b.add_argument('--jobs',type=int,default=8); b.add_argument('--configure-only',action='store_true')
    b.add_argument('--optimize',action='store_true',help='Enable native O1 optimization with symbols and assertions retained')
    b.add_argument('--optimize-renderer',action='store_true',help='Use checked O2/automatic inlining for native video/FIFO sources; requires --optimize')
    b.add_argument('--optimize-guest',action='store_true',help='Use checked O2/automatic inlining for the lifted guest units; requires --optimize')
    b.add_argument('--ppu-fastmem3',choices=('0','1'),default='1',help='1: PPU fast memory step 3, inline read accessors and alias answer of the gate (default); 0: the path before that step, for a comparison build')
    b.add_argument('--no-spu-simd',action='store_true',help='0 for the SPU_SIMD build switch: scalar bodies of rotqby, rotqbyi, cwd, cwx, fm, shufb and the local store quadword swap, for a comparison build (default: x86 SIMD forms)')
    b.add_argument('--no-spu-float-fast',action='store_true',help='0 for the SPU_FLOAT_FAST build switch: the float helpers fa, fs, fm, fma, fms and fnms keep the path before the fast forms inside a float scope, for a comparison build (default: x86 fast forms)')
    b.add_argument('--spu-float-trust-scope',choices=('0','1'),default='0',help='1 defines SPU_FLOAT_TRUST_SCOPE=1 for every unit: the SPU float fast forms trust the mode of a float scope and skip the MXCSR probe; 0, the default: no definition, each call probes MXCSR')
    b.add_argument('--optimize-runtime',action='store_true',help='Use checked O2/automatic inlining for the whole ps3recomp runtime; requires --optimize')
    b.add_argument('--optimize-native-game',action='store_true',help='Use checked O2/automatic inlining for the native game sources of src/motorstorm; requires --optimize')
    b.add_argument('--release-crt',action='store_true',help='Link the release CRT in the Debug build (measurement build; default off)')
    b.add_argument('--lto',action='store_true',help='ThinLTO: every unit of the game executable and its runtime library compiles as bitcode; --jobs also bounds the codegen jobs of the link step (measurement build; default off)')
    b.add_argument('--pgo-generate',type=Path,metavar='DIR',help='Profile-guided optimization, generate step: instrument the build; the run writes raw profiles into DIR (default off)')
    b.add_argument('--pgo-use',type=Path,metavar='DIR',help='Profile-guided optimization, use step: optimize with DIR/default.profdata, the llvm-profdata merge of the raw profiles of a --pgo-generate run (default off)')
    b.add_argument('--build-dir',type=Path,help='Build directory, absolute or relative to the project root (default build/native)')
    b.add_argument('--ps3recomp-dir',type=Path,help='Selected toolkit source (default: curated vendor runtime)')
    b.add_argument('--native-world-transforms',action=argparse.BooleanOptionalAction,default=True,
                   help='Bind verified native hierarchy work (default on; selected debug-US ELF only)')
    b.add_argument('--native-job-wait',action=argparse.BooleanOptionalAction,default=True,
                   help='Bind verified native cooperative dependency waits (default on)')
    b.add_argument('--native-visibility',action=argparse.BooleanOptionalAction,default=False,
                   help='Bind verified visibility prototype (default off; reference execution remains the runtime default)')
    b.add_argument('--native-visibility-batch',action='store_true',
                   help='Build the debug-US native visibility batch trial (default off)')
    b.add_argument('--native-pcm-cubic',action=argparse.BooleanOptionalAction,default=False,
                   help='Bind verified PCM cubic DSP (default off; explicit runtime reference/shadow/native mode)')
    b.add_argument('--native-particle-collisions',action=argparse.BooleanOptionalAction,default=False,
                   help='Build the verified standalone particle-box collision batch (default off)')
    b.add_argument('--native-particle-random',action=argparse.BooleanOptionalAction,default=False,
                   help='Build the native random generator of SPU job image 213 (default off)')
    b.add_argument('--native-vehicle-update',action=argparse.BooleanOptionalAction,default=False,
                   help='Build the verified native vehicle update kernel of SPU image 219 (default off)')
    b.add_argument('--native-particle-kernel',action=argparse.BooleanOptionalAction,default=False,
                   help='Build the verified native particle command kernel of SPU image 213 (default off)')
    b.add_argument('--native-pvs',action=argparse.BooleanOptionalAction,default=False,
                   help='Build the native kernel of the PVS job main of SPU image 210 (default off)')
    b.add_argument('--native-compressor-block',action=argparse.BooleanOptionalAction,default=False,
                   help='Build the native leaf of the mstream compressor block loop of SPU image 20 (default off)')
    b.add_argument('--native-particle-thresholds',action=argparse.BooleanOptionalAction,default=False,
                   help='Bind the verified particle scan (default off; runtime reference/shadow/native policy remains explicit)')
    b.add_argument('--depth-observer',action='store_true',
                   help='Build the opt-in raw GetDepth/PixelBuffer Lock observer (default off)')
    b.add_argument('--menu-boot',action=argparse.BooleanOptionalAction,default=True,help='Boot supported original targets directly to PLAY')
    b.add_argument('--havok-threads',action='store_true',help='Bind the opt-in Havok PPU worker count switch (default off: game count)')
    b.add_argument('--vehicle-step-log',action='store_true',help='Bind the vehicle step rate observers of the [vstep] log (default off)')
    b.add_argument('--native-memory-copy',action='store_true',help='Bind the native copy of the lifted memcpy (default off: the lifted function copies)')
    b.add_argument('--native-vehicle-batch',action='store_true',help='Bind the native vehicle batch execution and verification hooks (default off)')
    b.add_argument('--native-bind-auto',action='store_true',help='Bind the native renderer::Technique::BindAutoParams (default off: the lifted function runs)')
    b.add_argument('--native-shadow-pass',choices=('0','1'),default='0',help='1 binds the native shadow pass producer hooks of issue 333 and compiles src/motorstorm/shadow_pass.cpp; 0, the default: no binding, no source and no definition change')
    b.add_argument('--pose-interp',choices=('0','1','2','3'),default='0',help='1, 2 or 3 binds the ten render pose interpolation hooks of issue 333 and compiles src/motorstorm/pose_interpolation.cpp; 0, the default: no binding, no source and no definition change')
    b.add_argument('--frame-time',action=argparse.BooleanOptionalAction,default=True,help='Bind the measured game step, race countdown and UI step')
    b.add_argument('--capture-jobs',action='store_true',help='Build bounded atomic, SPU execution, scheduler and verified queue-call capture')
    b.add_argument('--allow-stale-lift',action='store_true',help='Allow a stale lift.json for a trial build; record its hashes. Missing manifests warn by default')
    b.add_argument('--require-lift-manifest',action='store_true',help='Stop if a PPU or SPU tree has no lift.json, even with --allow-stale-lift. Default: warn and continue')
    b.add_argument('--preset',choices=tuple(BUILD_PRESETS),help='Set each option of the measured build where the command line does not give it')
    g=sub.add_parser('generate'); g.add_argument('--stage',choices=['ppu','spu'],required=True); g.add_argument('--jobs',type=int,default=8)
    g.add_argument('--stamp-existing',action='store_true',help='Lift into temp/ and compare with the existing tree; when every file is equal, write the lift.json of this lifter into the existing tree (a tree from before the manifest)')
    g.add_argument('--no-patches',action='store_true',help='PPU stage: lift the ELF words as they are. Default: apply scripts/analysis/patches/<ELF stem>.json when that table exists')
    sub.add_parser('check')
    if len(sys.argv)>1 and sys.argv[1]=='build': former=mark_build(b,'race')
    args=ap.parse_args()
    if args.cmd=='build': fill_build(args,args.preset) if args.preset else unmark_build(args,former)
    if args.cmd=='build' and args.optimize_renderer and not args.optimize:
        ap.error('--optimize-renderer requires --optimize')
    if args.cmd=='build' and args.optimize_guest and not args.optimize:
        ap.error('--optimize-guest requires --optimize')
    if args.cmd=='build' and args.optimize_runtime and not args.optimize:
        ap.error('--optimize-runtime requires --optimize')
    if args.cmd=='build' and args.optimize_native_game and not args.optimize:
        ap.error('--optimize-native-game requires --optimize')
    if args.cmd=='build' and args.pgo_generate and args.pgo_use:
        ap.error('--pgo-generate and --pgo-use exclude each other')
    if args.cmd=='build' and args.pgo_use and not (args.pgo_use/'default.profdata').is_file():
        ap.error('--pgo-use requires <dir>/default.profdata; merge the raw profiles with llvm-profdata first')
    if args.cmd=='setup':
        c={'elf':str(Path(args.elf).resolve()),'disc':str(Path(args.disc).resolve()),'ffmpeg':str(Path(args.ffmpeg).resolve()),'keys':str(Path(args.keys_dir).resolve()),'userdata':'game/userdata','generated':'build/generated/named'}
        for key in ('elf','disc','ffmpeg'):
            if not Path(c[key]).exists(): raise SystemExit(f'Missing {key}: {c[key]}')
        with Path(c['elf']).open('rb') as source:
            if source.read(4) != b'\x7fELF':
                raise SystemExit('Supply a decrypted ELF, not a SELF/container')
        if not (Path(c['disc'])/'USRDIR').is_dir():
            raise SystemExit('--disc must be the matching PS3_GAME directory containing USRDIR')
        for directory in ('include','lib','bin'):
            if not (Path(c['ffmpeg'])/directory).is_dir():
                raise SystemExit(f'FFmpeg development distribution missing {directory}/')
        (ROOT/'config/local.json').write_text(json.dumps(c,indent=2)+'\n'); print('Local configuration saved (Git-ignored)'); return
    if args.cmd=='check': run([sys.executable,ROOT/'scripts/check_repository.py']); return
    c=config()
    # local.json key "spu_generated": another lifted SPU tree (a private copy for lift trials); default <generated>/spu
    spu_tree=c.get('spu_generated',c['generated']/'spu')
    if args.cmd=='generate':
        tree=c['generated']/'ppu' if args.stage=='ppu' else spu_tree
        if args.stamp_existing:
            if not (tree.exists() and any(tree.iterdir())): raise SystemExit(f'--stamp-existing needs an existing tree at {tree}')
            out=ROOT/'temp'/('lift-stamp-'+args.stage+'-'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ'))
        else:
            out=tree
        if out.exists() and any(out.iterdir()):
            raise SystemExit('Existing lift preserved. Move it to temp/ before regeneration, or stamp it with --stamp-existing.')
        if args.stage=='ppu':
            meta=ROOT/'build/metadata'; meta.mkdir(parents=True,exist_ok=True)
            run([sys.executable,TOOLS/'ppu_loader.py',c['elf'],'--output',meta])
            functions=meta/'named.functions.json'
            run([sys.executable,ROOT/'scripts/analysis/debug_elf_functions.py',c['elf'],'--out',functions])
            # Guest instruction patches of this game (ppu_patch_table).
            patches=ppu_patch_table(c,args.no_patches)
            patch_args=['--patches',patches] if patches else []
            if not patch_args: print(f'PPU patches: none for {c["elf"].name}')
            run([sys.executable,TOOLS/'ppu_lifter.py',c['elf'],'--functions',functions,'--hle-stubs',meta/(c['elf'].stem+'.imports.json'),'--source-name','ppu_recomp.cpp','--cpp-nonlocal-jumps','--output',out,'--jobs',args.jobs]+patch_args)
        else:
            patches=None
            images=ROOT/'build/extracted/spu'
            named=ROOT/'build/extracted/named'
            run([sys.executable,TOOLS/'extract_spu_images.py',c['elf'],'--output',images])
            # Symtab-named inputs: policy module id 3 joins the class-A images; job binaries 210-219.
            run([sys.executable,ROOT/'scripts/spu/extract_ms1_named.py','--elf',c['elf'],'--out',named,'--images',images])
            # The interrupt vector at LS 0 is data: no branch targets the policy glue at 0xA2C, so the
            # lifter needs that entry for the SPU_PM_HOME_PASS switch of the runtime.
            run([sys.executable,TOOLS/'build_spu_workloads.py','--images',images,'--lifted',out,'--out',out/'spu_workloads.c','--title','MotorStorm MV','--constructor','--extra-funcs','spu_0002_policy_10135e00=0xA2C'])
            run([sys.executable,ROOT/'scripts/spu/lift_ms1_jobmods.py','--jobmods',named/'jobmods','--out',out])
        record=lift_manifest.manifest(args.stage,elf=c['elf'],patches=patches)
        if args.stamp_existing:
            differ=lift_manifest.same_tree(tree,out)
            if differ:
                raise SystemExit(f'{len(differ)} file(s) of {tree} differ from a lift by this checkout (kept in {out}), first: '
                                 + ', '.join(differ[:5]) + '. The tree is not stamped; regenerate it.')
            print(f'{tree} equals a lift by this checkout (kept in {out}); stamped:',lift_manifest.write(tree,record))
            return
        print('Lift manifest:',lift_manifest.write(out,record))
        print('Generated output is private and ignored. See docs/BUILDING.md for additional module requirements.'); return
    if args.cmd=='build':
        if not 1<=args.jobs<=8: raise SystemExit('Use 1..8 jobs to bound compiler memory')
        source_root=(args.ps3recomp_dir or ROOT/'vendor/ps3recomp').resolve()
        # Reject a stale manifest before compilation. Keep unstamped legacy trees usable.
        lift_problems=lift_manifest.problems(c['generated']/'ppu','ppu',patches=ppu_patch_table(c),require_manifest=args.require_lift_manifest)+lift_manifest.problems(spu_tree,'spu',require_manifest=args.require_lift_manifest)
        if args.require_lift_manifest and any(not (tree/lift_manifest.NAME).is_file() for tree in (c['generated']/'ppu',spu_tree)):
            raise SystemExit('Required lift manifest missing:\n  '+'\n  '.join(lift_problems)+'\nStamp the tree or omit --require-lift-manifest.')
        if lift_problems and not args.allow_stale_lift:
            raise SystemExit('Stale lift:\n  '+'\n  '.join(lift_problems)+'\nRegenerate the tree, stamp it, or pass --allow-stale-lift.')
        for line in lift_problems: print('Allowed stale lift:',line)
        from runtime_profile import runtime_identity
        runtime_record=runtime_identity(source_root)
        if os.name=='nt':
            # Required discipline before relinking. No matching process is harmless.
            subprocess.run(['taskkill','/F','/IM','ms1_recomp.exe'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        env=build_environment(); binary=ROOT/args.build_dir if args.build_dir else ROOT/'build/native'
        command=['cmake','-S',ROOT,'-B',binary,'-G','Ninja','-DCMAKE_BUILD_TYPE=Debug','-DPORT_CPP_NONLOCAL_JUMPS=ON',f'-DRECOMP_DIR={c["generated"]/"ppu"}',f'-DSPU_DIR={spu_tree}',f'-DPS3RECOMP_FFMPEG_ROOT={c["ffmpeg"]}',f'-DPORT_PRIVATE_KEYS_DIR={c.get("keys",ROOT/"game/private_keys")}']
        if 'MV_CLANG' in env: command.extend([f'-DCMAKE_C_COMPILER={env["MV_CLANG"]}',f'-DCMAKE_CXX_COMPILER={env["MV_CLANG"]}'])
        command.append(f'-DPS3RECOMP_DIR={source_root}')
        command.append(f'-DPORT_OPTIMIZE_NATIVE={"ON" if args.optimize else "OFF"}')
        from native_game_binding import PRODUCTION
        menu_boot = args.menu_boot and hashlib.sha256(c['elf'].read_bytes()).hexdigest() == PRODUCTION.elf_sha256
        command.append(f'-DPORT_NATIVE_MENU_BOOT={"ON" if menu_boot else "OFF"}')
        havok_threads = args.havok_threads and hashlib.sha256(c['elf'].read_bytes()).hexdigest() == PRODUCTION.elf_sha256
        memory_copy = args.native_memory_copy and hashlib.sha256(c['elf'].read_bytes()).hexdigest() == PRODUCTION.elf_sha256
        frame_time = args.frame_time and hashlib.sha256(c['elf'].read_bytes()).hexdigest() == PRODUCTION.elf_sha256
        vehicle_step_log = args.vehicle_step_log and hashlib.sha256(c['elf'].read_bytes()).hexdigest() == PRODUCTION.elf_sha256
        vehicle_batch = args.native_vehicle_batch and hashlib.sha256(c['elf'].read_bytes()).hexdigest() == PRODUCTION.elf_sha256
        bind_auto = args.native_bind_auto and hashlib.sha256(c['elf'].read_bytes()).hexdigest() == PRODUCTION.elf_sha256
        shadow_pass = args.native_shadow_pass == '1' and hashlib.sha256(c['elf'].read_bytes()).hexdigest() == PRODUCTION.elf_sha256
        pose_interpolation = args.pose_interp != '0' and frame_time and hashlib.sha256(c['elf'].read_bytes()).hexdigest() == PRODUCTION.elf_sha256
        command.append(f'-DPORT_OPTIMIZE_RENDERER={"ON" if args.optimize_renderer else "OFF"}')
        command.append(f'-DPORT_OPTIMIZE_GUEST={"ON" if args.optimize_guest else "OFF"}')
        command.append(f'-DPORT_PPU_FM3={args.ppu_fastmem3}')
        command.append(f'-DPORT_SPU_SIMD={0 if args.no_spu_simd else 1}')
        command.append(f'-DPORT_SPU_FLOAT_FAST={0 if args.no_spu_float_fast else 1}')
        command.append(f'-DPORT_SPU_FLOAT_TRUST_SCOPE={args.spu_float_trust_scope}')
        capture_options = ('PORT_ENABLE_JOB_CAPTURE', 'PORT_QUEUE_CALL_OBSERVATION',
                           'PS3RECOMP_ATOMIC_OBSERVATION', 'PS3RECOMP_EXECUTION_OBSERVATION',
                           'PS3RECOMP_SPURS_SCHEDULER_OBSERVATION')
        command.extend(f'-D{option}={"ON" if args.capture_jobs else "OFF"}' for option in capture_options)
        command.append('-DPORT_CAPTURE_ALLOW_UNLIFTED=OFF')
        command.append(f'-DPORT_OPTIMIZE_RUNTIME={"ON" if args.optimize_runtime else "OFF"}')
        command.append(f'-DPORT_OPTIMIZE_NATIVE_GAME={"ON" if args.optimize_native_game else "OFF"}')
        command.append(f'-DPORT_RELEASE_CRT={"ON" if args.release_crt else "OFF"}')
        pgo_dir=args.pgo_generate or args.pgo_use
        pgo_mode='generate' if args.pgo_generate else 'use' if args.pgo_use else 'off'
        if pgo_mode=='generate': pgo_dir.mkdir(parents=True,exist_ok=True)
        command.append(f'-DPORT_LTO={"ON" if args.lto else "OFF"}')
        command.append(f'-DPORT_LTO_JOBS={args.jobs}')
        command.append(f'-DPORT_PGO_MODE={pgo_mode}')
        command.append(f'-DPORT_PGO_DIR={pgo_dir.resolve() if pgo_dir else ""}')
        command.extend([f'-DPORT_NATIVE_WORLD_TRANSFORMS={"ON" if args.native_world_transforms else "OFF"}',
                        f'-DPORT_NATIVE_JOB_WAIT={"ON" if args.native_job_wait else "OFF"}',
                        f'-DPORT_NATIVE_VISIBILITY={"ON" if args.native_visibility else "OFF"}',
                        f'-DPORT_NATIVE_VISIBILITY_BATCH={"ON" if args.native_visibility_batch else "OFF"}',
                        f'-DPORT_NATIVE_PCM_CUBIC={"ON" if args.native_pcm_cubic else "OFF"}',
                        f'-DPORT_NATIVE_PARTICLE_COLLISIONS={"ON" if args.native_particle_collisions else "OFF"}',
                        f'-DPORT_NATIVE_PARTICLE_RANDOM={"ON" if args.native_particle_random else "OFF"}',
                        f'-DPORT_NATIVE_PARTICLE_THRESHOLDS={"ON" if args.native_particle_thresholds else "OFF"}',
                        f'-DPORT_NATIVE_VEHICLE_UPDATE={"ON" if args.native_vehicle_update else "OFF"}',
                        f'-DPORT_NATIVE_PARTICLE_KERNEL={"ON" if args.native_particle_kernel else "OFF"}',
                        f'-DPORT_NATIVE_PVS={"ON" if args.native_pvs else "OFF"}',
                        f'-DPORT_NATIVE_COMPRESSOR_BLOCK={"ON" if args.native_compressor_block else "OFF"}',
                        f'-DPORT_DEFORMATION_DEPTH_OBSERVER={"ON" if args.depth_observer else "OFF"}',
                        f'-DPORT_HAVOK_THREADS={"ON" if havok_threads else "OFF"}',
                        f'-DPORT_NATIVE_MEMORY_COPY={"ON" if memory_copy else "OFF"}',
                        f'-DPORT_NATIVE_FRAME_TIME={"ON" if frame_time else "OFF"}',
                        f'-DPORT_VEHICLE_STEP_LOG={"ON" if vehicle_step_log else "OFF"}',
                        f'-DPORT_NATIVE_VEHICLE_BATCH={"ON" if vehicle_batch else "OFF"}',
                        f'-DPORT_NATIVE_BIND_AUTO={"ON" if bind_auto else "OFF"}',
                        f'-DPORT_NATIVE_SHADOW_PASS={"ON" if shadow_pass else "OFF"}',
                        f'-DPORT_NATIVE_POSE_INTERPOLATION={"ON" if pose_interpolation else "OFF"}',
                        f'-DPORT_TARGET_ELF={c["elf"]}'])
        logs=ROOT/'temp/builds'/datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ')
        logged_run(command,logs/'configure.log',env=env)
        if args.configure_only: return
        logged_run(['cmake','--build',binary,'--parallel',args.jobs],logs/'build.log',env=env)
        if runtime_identity(source_root)!=runtime_record:
            raise SystemExit('Runtime capability source or revision changed during the build; rebuild before running')
        exe=binary/('ms1_recomp.exe' if os.name=='nt' else 'ms1_recomp')
        identity={'path':str(exe),'sha256':hashlib.sha256(exe.read_bytes()).hexdigest(),'bytes':exe.stat().st_size,'elf_sha256':hashlib.sha256(c['elf'].read_bytes()).hexdigest(),'ppu_tree':str(c['generated']/'ppu'),'spu_tree':str(spu_tree),'logs':str(logs)}
        identity.update(build_type='Debug',optimized_checked=args.optimize,native_world_transforms=args.native_world_transforms,
                        native_job_wait=args.native_job_wait)
        identity.update(runtime_record)
        identity['native_visibility']=args.native_visibility
        identity['native_visibility_batch']=args.native_visibility_batch
        dx12_backend = source_root/'libs/video/rsx_d3d12_backend.c'
        identity['replay_backbuffer_capture'] = (
            os.name == 'nt' and dx12_backend.is_file() and
            'RSX_CAP_BACKBUFFER_ONLY' in dx12_backend.read_text(encoding='utf-8'))
        identity['native_pcm_cubic']=args.native_pcm_cubic
        identity['native_particle_thresholds']=args.native_particle_thresholds
        identity['native_particle_collisions']=args.native_particle_collisions
        identity['native_particle_random']=args.native_particle_random
        identity['native_vehicle_update']=args.native_vehicle_update
        identity['native_particle_kernel']=args.native_particle_kernel
        identity['native_pvs']=args.native_pvs
        identity['native_compressor_block']=args.native_compressor_block
        identity['menu_boot']=menu_boot
        identity['frame_time']=frame_time
        identity['native_job_wait_profile']=args.native_job_wait
        identity['job_capture']=args.capture_jobs
        identity['queue_call_observation']=args.capture_jobs
        identity['job_capture_execution_filter']=args.capture_jobs
        identity['job_capture_queue_history']=args.capture_jobs
        identity['job_capture_policy_state'] = args.capture_jobs
        identity['job_capture_module_identity'] = args.capture_jobs
        identity['depth_observer']=args.depth_observer
        identity['native_depth_query']=args.depth_observer
        identity['build_preset']=args.preset
        identity['lift']={'ppu':lift_manifest.identity(c['generated']/'ppu','ppu'),'spu':lift_manifest.identity(spu_tree,'spu'),
                          'allow_stale_lift':args.allow_stale_lift,'require_lift_manifest':args.require_lift_manifest,'problems':lift_problems}
        identity['havok_threads']=havok_threads
        identity['vehicle_step_log']=vehicle_step_log
        identity['physics_clock']=vehicle_step_log and frame_time
        identity['vehicle_trajectory']=identity['physics_clock']
        identity['memory_copy']=memory_copy
        identity['vehicle_batch']=vehicle_batch
        identity['vehicle_batch_direct']=vehicle_batch
        identity['native_bind_auto']=bind_auto
        identity['native_shadow_pass']=shadow_pass
        identity['pose_interpolation']=pose_interpolation
        identity['renderer_optimization']=json.loads((binary/'renderer-optimization.json').read_text())
        if identity['renderer_optimization']['enabled'] != args.optimize_renderer:
            raise SystemExit('Renderer build configuration did not match the requested mode')
        identity['renderer_optimization_helper_sha256']=hashlib.sha256((ROOT/'src/renderer_optimization.cmake').read_bytes()).hexdigest()
        identity['guest_optimization']=args.optimize_guest
        identity['ppu_fastmem3']=args.ppu_fastmem3
        identity['spu_simd']=0 if args.no_spu_simd else 1
        identity['spu_float_fast']=0 if args.no_spu_float_fast else 1
        identity['spu_float_trust_scope']=int(args.spu_float_trust_scope)
        identity['runtime_optimization']=json.loads((binary/'runtime-optimization.json').read_text())
        if identity['runtime_optimization']['enabled'] != args.optimize_runtime:
            raise SystemExit('Runtime build configuration did not match the requested mode')
        identity['runtime_optimization_helper_sha256']=hashlib.sha256((ROOT/'src/runtime_optimization.cmake').read_bytes()).hexdigest()
        identity['native_game_optimization']=json.loads((binary/'native-game-optimization.json').read_text())
        if identity['native_game_optimization']['enabled'] != args.optimize_native_game:
            raise SystemExit('Native game build configuration did not match the requested mode')
        identity['native_game_optimization_helper_sha256']=hashlib.sha256((ROOT/'src/native_game_optimization.cmake').read_bytes()).hexdigest()
        identity['release_crt']=json.loads((binary/'crt.json').read_text())['release']
        if identity['release_crt'] != args.release_crt:
            raise SystemExit('CRT build configuration did not match the requested mode')
        identity['lto_pgo_helper_sha256']=hashlib.sha256((ROOT/'src/lto_pgo.cmake').read_bytes()).hexdigest()
        lto_pgo=json.loads((binary/'lto-pgo.json').read_text())
        identity['lto']=lto_pgo['lto']
        identity['pgo']=lto_pgo['pgo']
        pgo_directory=identity['pgo']['directory']
        if (identity['lto']!=args.lto or identity['pgo']['mode']!=pgo_mode or
                (pgo_directory is None)!=(pgo_dir is None) or
                (pgo_dir and os.path.normcase(os.path.normpath(pgo_directory))!=os.path.normcase(os.path.normpath(pgo_dir.resolve())))):
            raise SystemExit('LTO/PGO build configuration did not match the requested mode')
        if pgo_mode=='use' and hashlib.sha256((pgo_dir/'default.profdata').read_bytes()).hexdigest()!=identity['pgo']['profile_sha256']:
            raise SystemExit('PGO profile changed during the build; rebuild before running')
        if args.native_particle_thresholds:
            identity['native_particle_binding']=json.loads((binary/'native-particle-input/identity.json').read_text())
            identity['native_particle_binding_generator_sha256']=hashlib.sha256((ROOT/'scripts/native_particle_binding.py').read_bytes()).hexdigest()
        if menu_boot or havok_threads or args.native_world_transforms or args.native_job_wait or args.native_visibility or args.native_pcm_cubic or args.native_particle_random or args.native_particle_collisions or args.native_visibility_batch or args.native_vehicle_update or vehicle_batch or args.native_particle_kernel or args.native_pvs or args.vehicle_step_log or args.depth_observer or bind_auto or shadow_pass or args.capture_jobs or memory_copy or frame_time:
            identity['native_world_binding']=json.loads((binary/'native-world-binding.json').read_text())
            identity['native_world_sources_sha256']={str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest()
                for p in sorted((ROOT/'src/motorstorm').glob('*')) if p.is_file()}
        elif args.native_particle_thresholds or args.native_particle_collisions or args.native_visibility_batch or args.native_particle_random or args.native_vehicle_update or args.native_particle_kernel or args.native_pvs or args.native_compressor_block:
            identity['native_world_sources_sha256']={str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest()
                for p in sorted((ROOT/'src/motorstorm').glob('*')) if p.is_file()}
        (binary/'build_identity.json').write_text(json.dumps(identity,indent=2)); print('Build identity:',identity['sha256'])

if __name__=='__main__': main()
