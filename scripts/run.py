"""Muted native run with unique output ownership and resource guards."""
import argparse, ctypes, datetime, hashlib, json, math, os, subprocess, sys, threading, time
from pathlib import Path
import psutil
from project import ROOT, config
from native_window import visible_native_window, minimize_owned_window, native_window_state
from runtime_profile import PROFILES, admit_execution_profile, supports_job_wait_profile
from launch_preset import PRESETS, chosen, mark, resolve, apply as apply_preset
from native_resource_guard import commit_reserve, physical_reserve, limits, first_breach

class Memory(ctypes.Structure):
    _fields_=[('length',ctypes.c_ulong),('load',ctypes.c_ulong)]+[(x,ctypes.c_ulonglong) for x in ('total_phys','available_phys','total_commit','available_commit','total_virtual','available_virtual','available_extended')]

def require_worktree_private_replay(profile_path, profile):
    """Reject replay inputs which would borrow another worktree's captures."""
    private_root=(ROOT/'temp').resolve()
    def require_private(path, label):
        try: Path(path).resolve().relative_to(private_root)
        except ValueError: raise SystemExit(f'{label} escapes this worktree temp directory; no process launched')
    require_private(profile_path, 'Menu replay profile')
    def require_state(state,prefix):
        require_private(state['reference'],prefix+' reference')
        for variant in state.get('reference_variants',[]): require_private(variant,prefix+' variant')
        for check in state.get('checks',[]): require_state(check,prefix+' check')
    for step in profile['steps']:
        require_state(step,'Menu replay')
        if step.get('stall'): require_state(step['stall'],'Menu replay stalled')
    for action in profile.get('optional_actions',[]): require_state(action,'Menu replay optional')
    require_state(profile['target'],'Menu replay target')

# MotorStorm race surfaces whose CPU reads --surface-prefetch 1 serves from copies queued ahead.
SURFACE_PREFETCH='01A80500,00A80500,02A30480'

def job_dump_directory(value):
    """Directory of <image>:<entry>[:<max jobs>[:<every n-th job>]]:<directory>, the value of SPU_JOB_DUMP.
    None when the value is malformed."""
    fields=value.split(':')
    if len(fields)<3 or not fields[0].isdigit() or int(fields[0])==0: return None
    entry=fields[1][2:] if fields[1].lower().startswith('0x') else ''
    if not entry or any(c not in '0123456789abcdefABCDEF' for c in entry): return None
    i=2
    while i<len(fields)-1 and i<4 and fields[i].isdigit() and int(fields[i]): i+=1
    if i<len(fields)-1 and i<4 and fields[i].isdigit(): return None
    directory=':'.join(fields[i:])
    return directory or None

def require_bindings(option,contracts,identity):
    """Ends the launcher when the selected program does not have the functions that the option needs."""
    manifest=identity.get('native_world_binding')
    entries=manifest.get('bindings') if isinstance(manifest,dict) else None
    hooks={(entry.get('symbol'),entry.get('reference_body_sha256')) for entry in entries or [] if isinstance(entry,dict)}
    if not all((contract.symbol,contract.body_sha256) in hooks for contract in contracts):
        raise SystemExit(f'{option} requires a menu boot build with its bindings; no process launched')


def require_menu_travel(option,environment,identity):
    """Ends the launcher when --menu-travel 1 cannot act in this program, or when the environment holds a wrong value."""
    inherited=environment.get('MS_MENU_TRAVEL','')
    if inherited not in ('','0','1'):
        raise SystemExit(f'MS_MENU_TRAVEL={inherited} in the environment is not 0 or 1; no process launched')
    if option!='1':return
    from native_game_binding import MENU_TRAVEL
    manifest=identity.get('native_world_binding')
    entries=manifest.get('bindings') if isinstance(manifest,dict) else None
    hooks={(entry.get('symbol'),entry.get('reference_body_sha256')) for entry in entries or [] if isinstance(entry,dict)}
    if not all((contract.symbol,contract.body_sha256) in hooks for contract in MENU_TRAVEL):
        raise SystemExit('--menu-travel 1 requires a menu boot build with the menu travel bindings; no process launched')


def main():
    ap=argparse.ArgumentParser(description=__doc__); ap.add_argument('--seconds',type=int,default=600)
    ap.add_argument('--executable',type=Path,help='Executable with its adjacent build_identity.json')
    ap.add_argument('--execution-profile',choices=PROFILES,default='baseline-interpreter',
                    help='Runtime policy; toolkit-default explicitly starts a fresh baseline')
    ap.add_argument('--preset',choices=tuple(PRESETS),
                    help='Launcher options of the measured race runs; an option that you pass explicitly keeps your value')
    capture=ap.add_mutually_exclusive_group()
    capture.add_argument('--capture-havok',action='store_true',help='Existing Havok plus graphics/audio diagnostic profile')
    capture.add_argument('--capture-havok-only',action='store_true',help='Enable only the existing Havok observer, without graphics/audio probes')
    ap.add_argument('--capture-bike',action='store_true',help='Prepare bike observer; arm with the owned bike/arm.txt before observed input')
    ap.add_argument('--loadtime-trace',action='store_true',help='Record bounded load-stage events in the owned run')
    ap.add_argument('--capture-textures',action='store_true',help='Bounded run-local compressed source snapshots; adds observer overhead')
    ap.add_argument('--trace-video',action='store_true',help='Video/FS/semaphore observations; adds observer overhead')
    ap.add_argument('--trace-task-lifecycle',type=int,default=0,help='Opt-in task exit/return trace, 1..4096 events per runtime component')
    ap.add_argument('--spu-interp-stats',action='store_true',help='Lane interpreter and lifted-dispatch time statistics: [SPUINTERP] and [lanetime] lines once per second and thread')
    ap.add_argument('--spu-interp-pc-hist',action='store_true',help='Histogram of the interpreted guest pcs per thread: [spu-pchist] lines; adds one count per interpreter step')
    ap.add_argument('--spu-interp-pc-hist-write',type=int,default=0,help='Seconds between two [spu-pchist] table writes during the run; needs --spu-interp-pc-hist')
    ap.add_argument('--spu-staged-miss-dir',metavar='DIR',help='Diagnostic: SPU_STAGED_MISS_DIR of the runtime, the directory of the local store dumps that a stage probe miss writes (at most 4 per process); DIR is under this worktree temp directory')
    ap.add_argument('--title',default='',help='Base of the game window title: names the run and what it tests (default ps3recomp)')
    ap.add_argument('--window-state',choices=('shown','minimized'),default='shown',help='Window state of the run: shown keeps the window visible and active (default); minimized minimizes the ready window without activation; the D3D12 backend still needs a window')
    ap.add_argument('--trace-task-image',type=int,help='Restrict the lifecycle trace to a registered image ID')
    ap.add_argument('--capture-menu',action='store_true',help='Internal menu frames for screen-gated PAD_FILE reproduction; no desktop capture')
    ap.add_argument('--capture-burst-frames',type=int,default=0,help='Opt-in once-only consecutive presented-frame burst, 1..120; arm via run-local capture-burst.arm')
    ap.add_argument('--capture-on-pad',type=lambda value:int(value,0),default=0,help='Arm capture burst in native code when PAD_FILE consumes a matching button mask')
    ap.add_argument('--menu-replay',type=Path,help='Private observed-screen profile; normal PAD_FILE input, not a scene jump')
    ap.add_argument('--replay-ticket',type=int,metavar='N',help='MS_REPLAY_TICKET=N: the ticket page of the festival starts on ticket N (1..21, as printed on the ticket; names in docs/OPERATIONS.md) and opens it for this run; the festival then writes no result and no save (default: off)')
    ap.add_argument('--original-intro',action='store_true',help='Use original language/video startup for reference diagnostics')
    ap.add_argument('--capture-jobs',action='store_true',help='Arm bounded job capture in an owned run-local directory; requires matching build')
    ap.add_argument('--job-capture-seconds',type=float,help='Open capture for 0.05..5 seconds after the independently observed replay target')
    ap.add_argument('--job-capture-execution-pc',type=lambda value:int(value,0),action='append',default=[],help='Retain execution events matching a raw source or target SPU PC; repeat up to 32 times')
    ap.add_argument('--native-pcm-cubic',choices=('0','shadow','1'),default='0',help='Explicit verified PCM DSP mode; requires matching native-enabled build')
    ap.add_argument('--native-particle-collisions',choices=('0','shadow','1'),default='0',help='Explicit particle-box collision mode; requires matching native-enabled build')
    ap.add_argument('--native-particle-random',choices=('0','shadow','1'),default='0',help='Explicit particle random generator mode; requires matching native-enabled build')
    ap.add_argument('--native-vehicle-update',choices=('0','shadow','1'),default='0',help='Explicit vehicle update mode; requires matching native-enabled build')
    ap.add_argument('--native-particle-kernel',choices=('0','shadow','1'),default='0',help='Explicit particle command kernel mode; requires matching native-enabled build')
    ap.add_argument('--native-pvs',choices=('0','shadow','1'),default='0',help='Explicit PVS job kernel mode; requires matching native-enabled build')
    ap.add_argument('--native-compressor-block',choices=('0','shadow','1'),default='0',help='Explicit native compressor block leaf mode; requires matching --native-compressor-block build')
    ap.add_argument('--native-particle-thresholds',choices=('0','shadow','1'),default='0',help='Explicit verified particle threshold scan mode; requires matching native-enabled build')
    ap.add_argument('--native-visibility',choices=('0','shadow','1'),default='0',help='Explicit verified visibility mode; requires matching native-enabled build')
    ap.add_argument('--native-visibility-batch',choices=('0','shadow','1'),default='0',help='Explicit visibility batch mode; requires matching native-enabled build')
    ap.add_argument('--native-occluders',choices=('0','shadow','1'),default='0',help='Occluder stage of the visibility jobs in native code; requires a --native-visibility-batch build')
    ap.add_argument('--rider-lean-time',choices=('0','1'),default='0',help='1: MS_RIDER_LEAN_TIME=1 lets the rider lean at the speed of the console at each frame rate; 0: one step per frame, as in the game (default 0)')
    ap.add_argument('--depth-observer',action='store_true',help='Enable the bounded raw depth observer; requires a matching observer build')
    ap.add_argument('--native-depth',choices=('0','1'),default='0',help='Experimental native depth query; requires --depth-observer and a matching native-query build')
    ap.add_argument('--d3d12-debug',choices=('default','0','1'),default='default',help='Explicit API validation selection; default preserves build policy and assertions stay enabled')
    ap.add_argument('--pc-options',choices=('0','1'),default='0',help='1: SETTINGS in the main menu of the game in place of SETUP, and QUIT GAME; pc_options.txt in the userdata folder keeps the choices, and --vsync 0|1 and --fps-limit N win over them (default 0)')
    ap.add_argument('--wreckreation',choices=('0','1'),default='0',help='1: WRECKREATION in the main menu of the game, a race of the own choice against the AI; wreckreation.txt in the userdata folder keeps the choices')
    ap.add_argument('--vsync',choices=('0','1'),default=None,help='Host D3D12 Present sync: 1 waits for vertical blank (default); 0 disables vsync and enables tearing when supported')
    ap.add_argument('--headless',action='store_true',help='Run D3D12 offscreen without a Win32 window or DXGI swap chain (RSX_HEADLESS=1)')
    ap.add_argument('--profile-textures',action='store_true',help='Existing aggregate DX12 texture phases and cache outcomes; adds timing overhead')
    ap.add_argument('--profile-job-waits',action='store_true',help='Record completed native marker waits with owner, caller, threshold and QPC timing; requires selected build support')
    ap.add_argument('--profile-ppu-waits',action='store_true',help='Record the wall time of guest waits ([PPU_WAIT_PROFILE] lines: cond, semaphore, mutex, event queue, event flag)')
    ap.add_argument('--profile-cpu-surfaces',action='store_true',help='Existing per-request CPU surface read queue, match, copy and fence diagnostics; adds timing and logging overhead')
    ap.add_argument('--surface-prefetch',choices=('0','1'),default='0',help='Copy the race feedback surfaces (deformation 01A80500, 1280x720 00A80500, exposure 02A30480) ahead of coherent CPU reads (default 0: copy on read)')
    ap.add_argument('--eager-surface-submit',choices=('0','1'),default='0',help='Submit the batch as soon as the game stops drawing into the race exposure target (02A30480), ahead of its coherent CPU read (default 0: submit at the read or frame end)')
    ap.add_argument('--eager-surface',type=lambda value:int(value,16),action='append',default=[],metavar='OFFSET',help='Add an RSX surface offset (hex) to the eager list; repeatable, needs --eager-surface-submit 1, 3 extra offsets at most')
    ap.add_argument('--cpu-surface-fast',choices=('0','1'),default='0',help='Serve current-generation CPU surface reads on the calling thread (default 0); 1 enables the fast path')
    ap.add_argument('--cpu-surface-snapshot-fast',choices=('0','1'),default='0',help='Serve a snapshot CPU read on the calling thread when no recorded draw targets its range and its surfaces are current (default 0: wait for the renderer FIFO boundary)')
    ap.add_argument('--cpu-surface-stale',metavar='OFFSETS',help='RSX surface offsets (hex, comma separated, up to 4) whose CPU read returns the last completed copy while the renderer reads the current frame behind it; pass the exposure target 02A30480 (default: every read waits for the current frame)')
    ap.add_argument('--spurs-kernel-notify',choices=('0','1'),default='0',help='Wake the SPURS coordinator when the game publishes job demand, instead of its periodic poll (default 0)')
    ap.add_argument('--spurs-wait-priority',choices=('0','1'),default='0',help='Give a free SPU lane first to the workload of the job list that a marker wait of the game needs (default 0)')
    ap.add_argument('--spurs-marker-wake',choices=('0','1','2'),default='0',help='End a marker wait of the game when a job list commits, in place of its 100 us timer step: 1 at each commit of a line of the waited job list, 2 only when the commit completes the waited marker (default 0)')
    ap.add_argument('--spu-lockline-wait',choices=('0','1'),default='1',help='1: a host thread that waits for the SPU lock-line lock or for a cellSync mutex parks on WaitOnAddress after its spin budget, the default; 0: SPU_LOCKLINE_WAIT=0 keeps the spin and yield')
    ap.add_argument('--spu-getllar-wait',choices=('0','1'),default='1',help='1: an SPU task can wait after 1024 repeat reads at one address with the same first 16 bytes, the default; 0: SPU_GETLLAR_WAIT=0 keeps the busy loop')
    ap.add_argument('--spurs-lanes',choices=('0','1','2','3','4','5','6'),default='0',help='Lane count for each SPURS instance that requests more than one lane, in place of the count of the game; 0 keeps the count of the game (default 0)')
    ap.add_argument('--vehicle-substeps',choices=('0','8','all'),default=None,help='all: the console count (8) at each step time up to 1/30 s, so the vehicles get the forces of the console at each frame rate; use it with MS_STEP_SMOOTH=1. 8: MS_VEHICLE_SUBSTEPS=8 selects the count of the vehicle sub-steps of the console at each step time from 14 to 28 ms (experimental: a run shows 6, 8 or 10 iterations and a higher frame time); 0 keeps the count of the game (default unset)')
    ap.add_argument('--menu-travel',choices=('0','1'),default='0',help='1: MS_MENU_TRAVEL=1: a direction that stays pressed goes on through the menus, and a new press at the end of a row goes on at its other end; needs a build with the native menu boot; 0: one step per press, and the rows end (default 0)')
    ap.add_argument('--camera-path-time',choices=('0','1'),default='0',help='1: MS_CAMERA_PATH_TIME=1 keeps the camera on a path at console speed above 30 FPS. Below 30 FPS the flight over the track takes longer. 0: one step per frame (default)')
    ap.add_argument('--vehicle-batch',choices=('0','verify'),default='0',help='Vehicle batch shadow verification mode: 0 off (default), verify runs native vehicle kernel on host and compares 0x1E20-byte state after SPU wait; requires matching --native-vehicle-batch build')
    ap.add_argument('--dynamic-fps',choices=('0','1'),default=None,help='1: MS_DYNAMIC_FPS=1 selects the 240 Hz grid, vehicle sub-steps 8 (experimental) and vehicle sub-step uncap unless overridden; the launch stops when the environment holds MS_FIXED_STEP; 0 keeps defaults (default unset)')
    ap.add_argument('--camera-follow-time',choices=('0','1'),default='0',help='1: MS_CAMERA_FOLLOW_TIME=1 shortens camera steps above 30 FPS. The 1/30 s limit can leave the camera farther back (peak weave gap vs 30 FPS: 1.088 m at 15 FPS, 0.654 m at 20 FPS). 0: one step per frame (default)')
    ap.add_argument('--camera-log',choices=('0','1'),default='0',help='1: MS_CAMERA_LOG=1 writes a line [camera] to native.err for each picture of a race: number, clock, step of the race, place of the vehicle and of the camera. scripts/analysis/camera_report.py measures the jumps of the view. Not for speed tests (default 0)')
    ap.add_argument('--vehicle-substep-uncap',choices=('0','1'),default=None,help='1: MS_VEHICLE_SUBSTEP_UNCAP=1 stores +inf in GOT 0xE915B0 so vehicle sub-steps are not capped at 8 below 30 FPS; 0 keeps the cap (default unset)')
    ap.add_argument('--camera-shake-time',choices=('0','1'),default='0',help='1: MS_CAMERA_SHAKE_TIME=1 lets the camera shake at the speed of the console at each frame rate; 0: one step per frame, as in the game (default 0)')
    ap.add_argument('--ai-drive',choices=('0','1'),default='0',help='1: MS_AI_DRIVE=1 lets the AI of the game drive the vehicle of the player in each offline race, for unattended test runs; needs a build with the native frame time (default 0)')
    ap.add_argument('--screen-mud',choices=('0','1'),default='1',help='1: the mud and dust on the camera lens take 30 steps per second, as on the console (default 1); 0: MS_SCREEN_MUD=0 gives them one step per frame, so they go away sooner at a higher frame rate; needs a build with the native frame time')
    ap.add_argument('--console-frames',choices=('0','1'),default='1',help='1: the parts of the game that count their calls as time (AI actions, the revving at the start, the strong start of a boost, blinking, flashes, the mud on the vehicles, the animations of the HUD, the look to the side, light and dark, explosions, some sounds) keep the pace of the console (default 1); 0: MS_CONSOLE_FRAMES=0 counts each frame; needs a build with the native frame time')
    ap.add_argument('--ai-steer-time',choices=('0','1'),default='0',help='1: MS_AI_STEER_TIME=1 scales AI steering by the last race step, up to one console frame per call. Longer steps do not catch up. 0: one step per call (default)')
    ap.add_argument('--rsx-switch',action='append',default=[],metavar='KEY=VALUE',help='Set one RSX_* switch of the runtime (repeatable); the launch record names each switch')
    ap.add_argument('--fastmem-spin-detector',choices=('0','1'),default='0',help='0: PPU_FM_SPINDET=0 turns the fast memory spin detector off (default); 1: the detector runs')
    ap.add_argument('--fastmem-gate',choices=('0','1'),default='1',help='1: the PPU fast memory paths run (default); 0: PPU_FM=0 sends each guest memory access of the lifted code through the out-of-line family')
    ap.add_argument('--fastmem-count',choices=('0','1'),default='0',help='1: PPU_FM_COUNT=1 turns on the call counter of the PPU fast memory accessors (a diagnostic: it costs speed); 0: default')
    ap.add_argument('--submit-draws',type=int,default=0,help='Submit the batch at the first draw boundary holding this many draws (0 = off, the default; otherwise 16 up to the build draw-record capacity)')
    ap.add_argument('--spu-task-pool',choices=('0','1'),default='0',help='Run async SPU tasks on reused host threads instead of a new thread per task (default 0)')
    ap.add_argument('--spu-inplace-merge',choices=('0','1'),default='0',help='Opt-in scheduling experiment for image 211: skip unchanged 16-byte chunks on learned write-backs (default 0). Allocation reuse and competing writes within a changed chunk remain unsafe.')
    ap.add_argument('--spu-fingerprint-cache',choices=('0','1'),default='0',help='1: SPU_FINGERPRINT_CACHE=1 enables the per-thread exact-byte cache for SPU workload fingerprints; 0: default off')
    ap.add_argument('--cpu-surface-prompt',choices=('default','0','1'),default='default',help='Prompt disjoint CPU surface reads; default preserves backend policy, 0 uses batch-end service')
    ap.add_argument('--cpu-surface-flush',choices=('default','0','1'),default='default',help='Submit recorded writes needed by queued CPU reads at the next draw boundary or idle pump')
    ap.add_argument('--put-kick',action='store_true',help='Wake the FIFO walker when the title submits a frame (GCM_PUT_KICK=1); requires a build with --frame-time')
    ap.add_argument('--prompt-flip',action='store_true',help='Deliver the drained frame completion at take and wake its guest waiter at the original refresh limit')
    ap.add_argument('--profile-flip',action='store_true',help='Record flip wait, vblank and guest delivery latency in groups of 64 waits')
    ap.add_argument('--fps-limit',type=int,default=None,help='Limit to 1..240 guest frames a second: an early flip waits until 1/N s passed since the previous present (0 = off, the default)')
    ap.add_argument('--fps-limit-grid',action='store_true',help='With --fps-limit: hold flips to a deadline grid of 1/N s, so the wake and take latency after each deadline does not lengthen the period (a frame later than 1/8 period restarts the grid)')
    ap.add_argument('--flip-min-interval-us',type=int,default=None,help='With --prompt-flip or --fps-limit: shortest gap in us between two flip completions at the take, 0..100000; 0 lifts the 59.94 Hz cap at the take (default unset: one vblank period)')
    ap.add_argument('--drain-overlap',choices=('default','0','1'),default='default',help='Overlap recording with a submitted capacity batch; default preserves backend policy')
    ap.add_argument('--texture-retention',choices=('0','1'),default='0',help='Explicit reference or bounded persistent DX12 texture cache')
    ap.add_argument('--texture-watch',choices=('0','1','verify'),default='0',help='With --texture-retention 1: skip re-hashing held textures whose guest pages are unwritten since the last hash (guest write watch); verify also hashes every skip and reports misses, with strict OS-write checks (default 0: hash every held texture)')
    ap.add_argument('--vertex-cache',choices=('0','1','verify'),default='0',help='Reuse converted indexed vertex uploads whose index and vertex guest pages are unwritten since conversion (guest write watch); verify also converts 1 in 512 hits again and reports differences (default 0: convert every draw)')
    ap.add_argument('--watch-compare',type=int,default=0,help='With --texture-watch or --vertex-cache: a guest page that faults this many times within two seconds stays writable and is compared with a copy (PS3RECOMP_VM_WATCH_COMPARE; 0 = off, the default; 8 is the tested value)')
    ap.add_argument('--texture-cache-mib',type=int,default=512,help='Default+upload allocation target, 0..4096 MiB; live batch pins may exceed it')
    ap.add_argument('--texture-mips',choices=('0','1'),default='0',help='Upload the guest mip chain below level 0 for 2D/cube textures (default 0: level 0 only)')
    ap.add_argument('--profile-renderer',action='store_true',help='CPU renderer phases and per-batch GPU timestamps, without broad asset/Havok probes')
    ap.add_argument('--profile-renderer-draws',action='store_true',help='Add per-draw GPU timestamps to --profile-renderer; adds timing overhead')
    ap.add_argument('--replay-observe-seconds',type=int,default=5,help='Observe after the gated replay target (default 5; overall --seconds guard still applies)')
    ap.add_argument('--replay-screen-stride',type=int,default=120,
                    help='Renderer batches between screen observations during menu replay (default 120)')
    ap.add_argument('--min-free-commit-gib',type=commit_reserve,default=12,help='Host free-commit reserve, 1..12 GiB (default 12); records budget and preserves other guards')
    ap.add_argument('--jobmod-dispatch-log',action='store_true',help='Diagnostic: log the first 16 and every 64th native job transfer a lift serves ([pm-jobmod] DISPATCH resolver=lift); slows SPU threads')
    ap.add_argument('--native-owned-jobs',action='store_true',help='Opt in to fingerprint-owned native jobs while retaining policy interpretation')
    ap.add_argument('--native-owned-image', type=int, help='Restrict native-owned jobs to one resident SPU image ID')
    ap.add_argument('--jobmod-header-fnv',action='store_true',help='Also identify staged job images by their declared C0DEC0DE span, ignoring load padding')
    ap.add_argument('--pm-native-services',action='store_true',help='Run the job manager services native jobs call (registered in src/motorstorm/spu_pm_services.cpp) compiled while their LS text is pristine; requires --native-owned-jobs')
    ap.add_argument('--pm-svc-verify',action='store_true',help='Run each native job manager service call interpreted, then replay the compiled call on a private context and log a line at each mismatch (SPU_PM_SVC_VERIFY=1, default off); needs --pm-native-services')
    ap.add_argument('--native-policy-pass',action='store_true',help='Run the SPURS policy module compiled outside its kernel-home window while its loaded text equals the lifted image (SPU_NATIVE_POLICY_PASS=1, default off); changes task dispatch timing; requires --native-owned-jobs')
    ap.add_argument('--spu-pm-home-pass',action='store_true',help='Run the SPURS policy module home window and its interrupt glue as lifted code while the loaded text equals the lifted image (SPU_PM_HOME_PASS=1, default off); requires --native-owned-jobs')
    ap.add_argument('--spu-dma-fast',action='store_true',help='Run plain SPU MFC PUT and GET transfers on the short host path mfc_submit_fast (SPU_DMA_FAST=1, default off)')
    ap.add_argument('--min-free-physical-gib',type=physical_reserve,default=4,help='Host free physical RAM reserve, 1..4 GiB (default 4); lower explicitly for concurrent host work')
    ap.add_argument('--havok-threads',type=int,default=0,help='Havok PPU worker threads for the physics step: 0 keeps the game count (2), 1..6; above 0 requires a matching --havok-threads build')
    ap.add_argument('--vehicle-step-log',choices=('0','1'),default='0',help='Vehicle step rate log: 1 prints one [vstep] line per second on the game thread; requires a matching --vehicle-step-log build')
    ap.add_argument('--native-memory-copy',choices=('0','1'),default='0',help='Native copy of the lifted memcpy: 1 uses the native copy; requires a matching --native-memory-copy build')
    ap.add_argument('--native-memory-copy-profile',action='store_true',help='Count the native copies and the reference calls; the [native-memory-copy] line at exit reports both; requires --native-memory-copy 1')
    ap.add_argument('--native-bind-auto',choices=('off','native','shadow'),default='off',help='Native renderer::Technique::BindAutoParams mode (default off); native or shadow requires a matching --native-bind-auto build')
    ap.add_argument('--job-dump',metavar='IMAGE:ENTRY[:MAX[:EVERY]]:DIR',help='Diagnostic: SPU_JOB_DUMP of the runtime, a dump of jobs that enter ENTRY of image IMAGE (at most MAX jobs, 64 by default; EVERY n-th job) into DIR inside this worktree temp directory; slows SPU threads, do not time that run')
    target=ap.add_argument_group('target','Hardware budget of the run')
    target.add_argument('--target-profile',choices=('none','deck'),default='none',help='Run the game inside a hardware budget: deck = 4 cores with 8 threads at about half the host clock per thread and 8 GiB of memory; none (default) applies no limit')
    target.add_argument('--target-cores',type=int,default=4,help='Physical cores with their SMT siblings for --target-profile deck (default 4)')
    target.add_argument('--target-memory-gib',type=float,default=8.0,help='Commit limit of the game in GiB for --target-profile deck (default 8)')
    target.add_argument('--target-cpu-scale',type=float,default=2.0,help='How many game threads of the target make one host thread, for the job CPU cap of --target-profile deck (default 2.0)')
    preset_defaults={}
    if chosen() in PRESETS:preset_defaults=mark(ap,chosen())
    args=ap.parse_args()
    preset_given=resolve(args,preset_defaults)
    if args.profile_renderer_draws and not args.profile_renderer:
        ap.error('--profile-renderer-draws requires --profile-renderer')
    if args.headless and args.window_state!='shown':
        raise SystemExit('--headless cannot be combined with --window-state '+args.window_state)
    if args.headless and args.pc_options=='1':
        raise SystemExit('--headless cannot be combined with --pc-options 1: its choices and QUIT TO DESKTOP need the window')
    if os.environ.get('MS_HUD_PLACE','') not in ('','middle','edges'):
        raise SystemExit('MS_HUD_PLACE must be middle or edges; no process launched')
    if args.target_profile!='none' and (args.target_cores<1 or args.target_memory_gib<=0 or args.target_cpu_scale<=0):
        ap.error('--target-profile needs --target-cores of at least 1 and a positive --target-memory-gib and --target-cpu-scale')
    if args.job_dump is not None:
        job_dump_dir=job_dump_directory(args.job_dump)
        if job_dump_dir is None: raise SystemExit('--job-dump takes <image>:<entry>[:<max jobs>[:<every n-th job>]]:<directory> with a decimal image above 0, a 0x entry and two optional numbers above 0: '+args.job_dump)
        try: Path(job_dump_dir).resolve().relative_to((ROOT/'temp').resolve())
        except ValueError: raise SystemExit('--job-dump directory escapes this worktree temp directory; no process launched')
    if args.spu_staged_miss_dir is not None:
        try: Path(args.spu_staged_miss_dir).resolve().relative_to((ROOT/'temp').resolve())
        except ValueError: raise SystemExit('--spu-staged-miss-dir escapes this worktree temp directory; no process launched')
    if args.job_capture_execution_pc and (not args.capture_jobs or
            len(args.job_capture_execution_pc) > 32 or
            any(pc < 0 or pc > 0x3fffc or pc % 4 for pc in args.job_capture_execution_pc)):
        raise SystemExit('Execution PC selection requires --capture-jobs and up to 32 aligned SPU PCs in 0..0x3fffc')
    if not 0<=args.texture_cache_mib<=4096: ap.error("Texture cache target must be 0..4096 MiB")
    if args.job_capture_seconds is not None and (
            not args.capture_jobs or not args.menu_replay or
            not math.isfinite(args.job_capture_seconds) or not .05 <= args.job_capture_seconds <= 5):
        raise SystemExit('--job-capture-seconds requires --capture-jobs, --menu-replay and a duration of 0.05..5 seconds')
    if args.submit_draws and args.submit_draws<16: raise SystemExit("Submit draw cap must be 0 (off) or at least 16")
    fps_limit_given=args.fps_limit is not None   # with --pc-options 1, a given 0 wins over the choice of the player
    args.fps_limit=args.fps_limit or 0
    if not 0<=args.fps_limit<=240: raise SystemExit('Frame limit must be 0 (off) or 1..240; no process launched')
    if args.fps_limit_grid and not args.fps_limit: raise SystemExit('--fps-limit-grid needs --fps-limit; no process launched')
    if args.flip_min_interval_us is not None and not 0<=args.flip_min_interval_us<=100000: raise SystemExit('Flip minimum interval must be 0..100000 us; no process launched')
    if args.flip_min_interval_us is not None and not (args.prompt_flip or args.fps_limit): raise SystemExit('--flip-min-interval-us needs --prompt-flip or --fps-limit; no process launched')
    if args.texture_watch!='0' and args.texture_retention!='1': raise SystemExit('Texture watch needs --texture-retention 1')
    if args.watch_compare<0: raise SystemExit('--watch-compare must be 0 (off) or the number of faults that makes a page hot')
    resource_policy=limits(args.min_free_commit_gib, args.min_free_physical_gib)
    if not 0<=args.capture_burst_frames<=120: raise SystemExit('Capture burst must be 0 (disabled) or 1..120 frames')
    if not 0<=args.capture_on_pad<=0xffff: raise SystemExit('Capture event mask must be 0 (disabled) or 1..0xffff')
    if args.capture_on_pad and not args.capture_burst_frames: raise SystemExit('Capture input event requires --capture-burst-frames')
    if args.capture_burst_frames and not (args.capture_menu or args.menu_replay): raise SystemExit('Capture burst requires --capture-menu or --menu-replay')
    if args.pm_native_services and not args.native_owned_jobs: raise SystemExit('Native policy services require --native-owned-jobs')
    if args.pm_svc_verify and not args.pm_native_services: raise SystemExit('Service verify requires --pm-native-services')
    if args.native_policy_pass and not args.native_owned_jobs: raise SystemExit('Native policy pass requires --native-owned-jobs')
    if args.spu_pm_home_pass and not args.native_owned_jobs: raise SystemExit('Policy home pass requires --native-owned-jobs')
    if args.native_owned_image is not None:
        if not args.native_owned_jobs or not 1 <= args.native_owned_image <= 0x7fffffff:
            raise SystemExit('--native-owned-image requires --native-owned-jobs and an image ID in 1..2147483647')
        if args.pm_native_services or args.capture_jobs:
            raise SystemExit('--native-owned-image requires policy services and job capture to be off')
        if args.native_policy_pass:
            raise SystemExit('--native-owned-image requires the policy pass to be off: the image scope admits no policy text')
        if args.spu_pm_home_pass:
            raise SystemExit('--native-owned-image requires the home pass to be off: the image scope admits no policy text')
    if args.menu_replay:
        from menu_replay import load_profile
        replay_profile=load_profile(args.menu_replay)  # Reject blind routes before process creation.
        require_worktree_private_replay(args.menu_replay, replay_profile)
    if not 1<=args.seconds<=600: raise SystemExit('Bounded run must be 1..600 seconds')
    if not 1<=args.replay_observe_seconds<=600: raise SystemExit('Replay observation must be 1..600 seconds')
    if args.replay_observe_seconds!=5 and not args.menu_replay: raise SystemExit('Replay observation requires --menu-replay')
    if args.replay_ticket is not None and not 1<=args.replay_ticket<=21: raise SystemExit('Replay ticket must be 1..21; no process launched')
    if not 1<=args.replay_screen_stride<=120 or (args.replay_screen_stride!=120 and not args.menu_replay):
        raise SystemExit('Replay screen stride must be 1..120 and requires --menu-replay when changed')
    if not 0<=args.trace_task_lifecycle<=4096: raise SystemExit('Task lifecycle trace must be 0..4096 events')
    if args.trace_task_image is not None and (args.trace_task_image<0 or not args.trace_task_lifecycle): raise SystemExit('Task image filter requires an enabled trace and nonnegative image ID')
    if not 0<=args.havok_threads<=6: raise SystemExit('Havok thread count must be 0 (game count) or 1..6; no process launched')
    # The preset selects the 240 Hz grid only when MS_FIXED_STEP is unset: the
    # wrapper gives an inherited value priority over the preset.
    if args.dynamic_fps=='1' and 'MS_FIXED_STEP' in os.environ: raise SystemExit('--dynamic-fps 1 selects the MS_DYNAMIC_FPS=1 preset: unset MS_FIXED_STEP in the environment, an inherited value overrides the 240 Hz grid of the preset; no process launched')
    if any(p.info['name']=='ms1_recomp.exe' for p in psutil.process_iter(['name'])): raise SystemExit('A native instance already exists; close it first')
    c=config(); exe=(args.executable or ROOT/'build/native/ms1_recomp.exe').resolve()
    if args.menu_replay and hashlib.sha256(c['elf'].read_bytes()).hexdigest()!=replay_profile['elf_sha256']:
        raise SystemExit('Menu replay target differs from configured ELF; no process launched')
    if not exe.is_file(): raise SystemExit('Build first: python scripts/project.py build')
    elf_sha256=hashlib.sha256(c['elf'].read_bytes()).hexdigest()
    try: admitted=admit_execution_profile(args.execution_profile,exe,elf_sha256)
    except (OSError,ValueError) as error: raise SystemExit(str(error))
    preset_skipped=[]
    if args.preset:
        preset_skipped=apply_preset(args,preset_given,admitted['build_identity'],args.preset)
    if args.native_owned_image is not None:
        identity = admitted['build_identity']
        if identity['runtime_capabilities'].get('native_owned_image') is not True or identity.get('job_capture'):
            raise SystemExit('--native-owned-image requires a matching image-scope build with capture observers off')
    if args.native_owned_jobs and admitted['build_identity'].get('job_capture'):
        raise SystemExit('--native-owned-jobs has no effect in a job capture build: the SPU jobs stay interpreted (#345). Use a build without --capture-jobs')
    menu_boot = admitted['build_identity'].get('menu_boot') is True and not args.original_intro
    if args.menu_replay and replay_profile.get('startup', 'original') != ('menu' if menu_boot else 'original'):
        raise SystemExit('Replay startup differs from selected executable mode; select a menu-start profile or --original-intro')
    for selected,flag,description in ((args.native_pcm_cubic,'native_pcm_cubic','PCM DSP'),
                                     (args.native_particle_collisions,'native_particle_collisions','Particle-box collision batch'),
                                     (args.native_particle_random,'native_particle_random','Particle random generator'),
                                     (args.native_particle_thresholds,'native_particle_thresholds','Particle threshold scan'),
                                     (args.native_visibility,'native_visibility','Visibility'),
                                     (args.native_visibility_batch,'native_visibility_batch','Visibility batch'),
                                     (args.native_vehicle_update,'native_vehicle_update','Vehicle update'),
                                     (args.native_particle_kernel,'native_particle_kernel','Particle command kernel'),
                                     (args.native_pvs,'native_pvs','PVS job kernel'),
                                     (args.native_compressor_block,'native_compressor_block','Compressor block')):
        if selected != '0':
            # The selected executable's own admitted build record, not build/native's.
            identity=admitted['build_identity']
            if not identity.get(flag) or identity.get('sha256') != admitted['exe_sha256']:
                raise SystemExit(f'{description} mode requires a matching --{flag.replace("_","-")} build; no process launched')
    if args.native_occluders != '0':
        identity=admitted['build_identity']
        if not identity.get('native_visibility_batch'):
            print('[native-occluders] this build has no native visibility batch; the lever does nothing',file=sys.stderr)
            raise SystemExit(2)
        if not identity.get('native_occluders') or identity.get('sha256') != admitted['exe_sha256']:
            raise SystemExit('Native occluder mode requires a --native-visibility-batch build that holds it; no process launched')
    if args.depth_observer:
        identity=admitted['build_identity']
        if not identity.get('depth_observer') or identity.get('sha256') != hashlib.sha256(exe.read_bytes()).hexdigest():
            raise SystemExit('Depth observer requires a matching --depth-observer build; no process launched')
    if args.native_depth != '0':
        if not args.depth_observer:
            raise SystemExit('Native depth requires --depth-observer and a matching native-query build; no process launched')
        identity=admitted['build_identity']
        if not identity.get('native_depth_query') or identity.get('sha256') != hashlib.sha256(exe.read_bytes()).hexdigest():
            raise SystemExit('Native depth requires a matching native-query build; no process launched')
    if args.put_kick:
        identity=admitted['build_identity']
        if not identity.get('frame_submit') or identity.get('sha256') != admitted['exe_sha256']:
            raise SystemExit('--put-kick requires a matching --frame-time build; no process launched')
    if args.camera_follow_time=='1' or args.camera_path_time=='1' or args.camera_shake_time=='1' or args.rider_lean_time=='1' or args.ai_steer_time=='1' or args.camera_log=='1':
        from native_game_binding import VEHICLE_CAMERA, FIXED_CAMERA, CAMERA_LOCATION, CAMERA_SHAKE, STEER_WEIGHTS, AI_ACTION, AI_AVOIDANCE, AI_DRIVER_UPDATE
        identity=admitted['build_identity']
        manifest=identity.get('native_world_binding')
        bindings=manifest.get('bindings') if isinstance(manifest,dict) else None
        def bound(contract):
            return (identity.get('frame_time') is True and isinstance(bindings,list) and
                    any(isinstance(entry,dict) and entry.get('symbol')==contract.symbol and
                        entry.get('reference_body_sha256')==contract.body_sha256 for entry in bindings))
        if args.rider_lean_time=='1' and not bound(STEER_WEIGHTS):
            raise SystemExit('--rider-lean-time 1 requires a matching --frame-time build with the rider lean binding; no process launched')
        if args.camera_follow_time=='1' and not (bound(VEHICLE_CAMERA) and bound(FIXED_CAMERA)):
            raise SystemExit('--camera-follow-time 1 requires a matching --frame-time build with both camera bindings; no process launched')
        if args.camera_log=='1' and not (bound(VEHICLE_CAMERA) and bound(FIXED_CAMERA)):
            raise SystemExit('--camera-log 1 requires a matching --frame-time build with both camera bindings; no process launched')
        if args.camera_path_time=='1' and not bound(CAMERA_LOCATION):
            raise SystemExit('--camera-path-time 1 requires a matching --frame-time build with the camera path binding; no process launched')
        if args.camera_shake_time=='1' and not bound(CAMERA_SHAKE):
            raise SystemExit('--camera-shake-time 1 requires a matching --frame-time build with the camera shake binding; no process launched')
        if args.ai_steer_time=='1' and not (bound(AI_ACTION) and bound(AI_AVOIDANCE) and bound(AI_DRIVER_UPDATE)):
            raise SystemExit('--ai-steer-time 1 requires a matching --frame-time build with all three AI steering bindings; no process launched')
    if args.replay_ticket is not None:
        from native_game_binding import REPLAY_TICKET
        manifest=admitted['build_identity'].get('native_world_binding')
        entries=manifest.get('bindings') if isinstance(manifest,dict) else None
        hooks={(entry.get('symbol'),entry.get('reference_body_sha256')) for entry in entries or [] if isinstance(entry,dict)}
        if not all((contract.symbol,contract.body_sha256) in hooks for contract in REPLAY_TICKET):
            raise SystemExit('--replay-ticket requires a menu boot build with all ticket page bindings; no process launched')
    if args.pc_options=='1':
        from native_game_binding import PC_OPTIONS
        require_bindings('--pc-options 1',PC_OPTIONS,admitted['build_identity'])
    if args.wreckreation=='1':
        from native_game_binding import GHOST_TURN,PC_OPTIONS,WRECKREATION
        require_bindings('--wreckreation 1',(*PC_OPTIONS,*WRECKREATION,GHOST_TURN),admitted['build_identity'])
    require_menu_travel(args.menu_travel,os.environ,admitted['build_identity'])
    if args.havok_threads:
        identity=admitted['build_identity']
        if not identity.get('havok_threads') or identity.get('sha256') != admitted['exe_sha256']:
            raise SystemExit('Havok thread count above 0 requires a matching --havok-threads build; no process launched')
    if args.vehicle_step_log != '0':
        identity=admitted['build_identity']
        if not identity.get('vehicle_step_log') or identity.get('sha256') != admitted['exe_sha256']:
            raise SystemExit('Vehicle step log requires a matching --vehicle-step-log build; no process launched')
    if args.native_memory_copy != '0':
        identity=admitted['build_identity']
        if not identity.get('memory_copy') or identity.get('sha256') != admitted['exe_sha256']:
            raise SystemExit('Native memory copy requires a matching --native-memory-copy build; no process launched')
    if args.vehicle_batch != '0':
        identity=admitted['build_identity']
        if not identity.get('vehicle_batch') or identity.get('sha256') != admitted['exe_sha256']:
            raise SystemExit('Vehicle batch verify requires a matching --native-vehicle-batch build; no process launched')
    if args.native_memory_copy_profile and args.native_memory_copy != '1':
        raise SystemExit('--native-memory-copy-profile requires --native-memory-copy 1; no process launched')
    if args.native_bind_auto != 'off':
        identity=admitted['build_identity']
        if not identity.get('native_bind_auto') or identity.get('sha256') != admitted['exe_sha256']:
            raise SystemExit('Native BindAutoParams requires a matching --native-bind-auto build; no process launched')
    if args.capture_jobs:
        identity = admitted['build_identity']
        if not identity.get('job_capture') or not identity.get('queue_call_observation'):
            raise SystemExit('Job capture requires a matching --capture-jobs build with queue bindings; no process launched')
        if args.job_capture_execution_pc and not identity.get('job_capture_execution_filter'):
            raise SystemExit('Execution PC filter requires a matching filter-enabled capture build; no process launched')
    if args.profile_job_waits and not supports_job_wait_profile(admitted['build_identity']):
        raise SystemExit('Job wait profiling requires a selected native-job-wait build with profiling capability; no process launched')
    stale=[item for item in args.cpu_surface_stale.split(',')] if args.cpu_surface_stale else []
    if (any(not 1<=len(item)<=8 or any(c not in '0123456789abcdefABCDEF' for c in item) for item in stale) or len(stale)>4 or
            len({item.lower() for item in stale})!=len(stale) or any(int(item,16) in (0x01A80500,0x00A80500) for item in stale)):
        raise SystemExit('--cpu-surface-stale takes up to 4 distinct RSX offsets of 1-8 hex digits, comma separated, and keeps the deformation surfaces 01A80500 and 00A80500 coherent: pass the exposure target 02A30480; no process launched')
    # User-approved storage policy, before any native process or PAD replay.
    # Referenced/failed/evidence runs and the supplied profile are protected.
    from prune_runs import automatic
    automatic(ROOT, args.menu_replay)
    if psutil.disk_usage(str(ROOT)).free < 16*1024**3:
        raise SystemExit('Insufficient free disk space: need at least 16 GiB before native startup')
    out=new_run_directory(ROOT/'temp/runs')
    env=dict(os.environ)
    env['MS_NATIVE_PCM_CUBIC']=args.native_pcm_cubic
    env['MS_NATIVE_PARTICLE_THRESHOLDS']=args.native_particle_thresholds
    env['MS_NATIVE_PARTICLE_COLLISIONS']=args.native_particle_collisions
    env['MS_NATIVE_VEHICLE_UPDATE']=args.native_vehicle_update
    env['MS_NATIVE_PARTICLE_KERNEL']=args.native_particle_kernel
    env['MS_NATIVE_PVS']=args.native_pvs
    env['MS_NATIVE_PARTICLE_RANDOM']=args.native_particle_random
    env['MS_NATIVE_VISIBILITY']=args.native_visibility
    env['MS_NATIVE_VISIBILITY_BATCH']=args.native_visibility_batch
    env['MS_NATIVE_OCCLUDERS']=args.native_occluders
    env['MS_NATIVE_COMPRESSOR_BLOCK']=args.native_compressor_block
    env.pop('MS_RIDER_LEAN_TIME',None)
    if args.rider_lean_time=='1':env['MS_RIDER_LEAN_TIME']=args.rider_lean_time
    env['MS_DEPTH_OBSERVER']='1' if args.depth_observer else '0'
    env['MS_NATIVE_DEPTH']=args.native_depth
    env['MS_HAVOK_THREADS']=str(args.havok_threads)
    env['MS_VEHICLE_STEP_LOG']=args.vehicle_step_log
    env['MS_NATIVE_MEMORY_COPY']=args.native_memory_copy
    env['MS_NATIVE_MEMORY_COPY_PROFILE']='1' if args.native_memory_copy_profile else '0'
    env['MS_NATIVE_BIND_AUTO']=args.native_bind_auto
    # A --pgo-generate build writes its raw profile to the directory of its build identity.
    env.pop('LLVM_PROFILE_FILE',None)
    if (admitted['build_identity'].get('pgo') or {}).get('mode')=='generate':
        env['LLVM_PROFILE_FILE']=str(Path(admitted['build_identity']['pgo']['directory'])/'%p.profraw')
    env.pop('D3D12_DBG',None)
    env.pop('PERF',None)
    for key in ('PS3RECOMP_VM_WRITE_WATCH','PS3RECOMP_VM_WRITE_WATCH_STRICT'):env.pop(key,None)
    env.pop('PS3RECOMP_VM_WATCH_COMPARE',None)
    if args.d3d12_debug != 'default':env['D3D12_DBG']=args.d3d12_debug
    # Clear inherited diagnostics before applying the documented booting configuration.
    for key in list(env):
        if key.startswith(('SPU_','FLOW_','RSX_','GCM_','PAD_','FPS_','PM_','CAP_HAVOK','CAP_BIKE','LOADTIME_','AUDIO_','TEX_')) or key in ('FLIP_LAT','FP_PICK','SCREEN_AS_TEX','RD_WWSJOB_SHIM','VDEC_TRACE','FS_READ_ALL','SEMTID','SEM_WAITDBG','PS3_FSLOG','MS_JOB_CAPTURE_DIR','MS_JOB_CAPTURE_EXECUTION_PCS','MS_BOOT_MENU','MS_NATIVE_JOB_WAIT','MS_NATIVE_JOB_WAIT_PROFILE'):env.pop(key)
    env.update(PATH=str(c['ffmpeg']/'bin')+os.pathsep+env.get('PATH',''),PS3_VFS_ROOT=str(c['disc']),PS3_HDD0_ROOT=str(c['userdata']),PS3_SAVEDATA_ROOT=str(c['userdata']/'home/00000001/savedata'),AUDIO_MUTE='1',SCREEN_AS_TEX='0',PAD_FILE=str(out/'pad.txt'),FPS_STATS='1',FPS_STATS_CSV=str(out/'frames.csv'),RECOMP_TITLE='MotorStorm MV native')
    env.update(admitted['execution_environment'])
    env['MS_BOOT_MENU'] = '1' if menu_boot else '0'
    if args.profile_job_waits:
        env.update(MS_NATIVE_JOB_WAIT='1', MS_NATIVE_JOB_WAIT_PROFILE='1')
    if args.jobmod_dispatch_log:env['SPU_JOBMOD_DISPATCH_LOG']='1'
    if args.native_owned_jobs:env['SPU_NATIVE_OWNED_JOBS']='1'
    if args.native_owned_image is not None:
        env['SPU_NATIVE_OWNED_IMAGE'] = str(args.native_owned_image)
    if args.jobmod_header_fnv:env['SPU_JOBMOD_HEADER_FNV']='1'
    if args.job_dump is not None: env['SPU_JOB_DUMP']=args.job_dump
    if args.pm_native_services:env['SPU_PM_NATIVE_SVC']='1'
    if args.pm_svc_verify:env['SPU_PM_SVC_VERIFY']='1'
    if args.native_policy_pass:env['SPU_NATIVE_POLICY_PASS']='1'
    if args.spu_pm_home_pass:env['SPU_PM_HOME_PASS']='1'
    if args.spu_dma_fast:env['SPU_DMA_FAST']='1'
    if args.spu_interp_stats:env['SPU_INTERP_STATS']='1'
    if args.spu_interp_pc_hist:env['SPU_INTERP_PC_HIST']='1'
    if args.spu_interp_pc_hist_write:env['SPU_INTERP_PC_HIST_WRITE']=str(args.spu_interp_pc_hist_write)
    if args.spu_staged_miss_dir is not None:
        staged_miss_dir=Path(args.spu_staged_miss_dir).resolve()
        staged_miss_dir.mkdir(parents=True,exist_ok=True)
        env['SPU_STAGED_MISS_DIR']=str(staged_miss_dir)
    env.pop('PS3RECOMP_SPU_TASK_POOL',None)
    if args.spu_task_pool=='1':env['PS3RECOMP_SPU_TASK_POOL']='1'
    if args.spu_inplace_merge=='1':env.update(SPU_INPLACE_MERGE='1',SPU_INPLACE_MERGE_IMAGES='211')
    env.pop('SPU_FINGERPRINT_CACHE',None)
    if args.spu_fingerprint_cache=='1':env['SPU_FINGERPRINT_CACHE']='1'
    env['PS3_KEYS_FILE']=str(c.get('keys',ROOT/'game/private_keys')/'keys.json')
    if args.trace_task_lifecycle:
        env['SPU_TASK_LIFECYCLE_TRACE']=str(args.trace_task_lifecycle)
        if args.trace_task_image is not None:env['SPU_TASK_LIFECYCLE_IMAGE']=str(args.trace_task_image)
    env['PS3_TITLE']=args.title or 'ps3recomp'
    if args.capture_havok or args.capture_havok_only:
        (out/'havok').mkdir(); env['CAP_HAVOK_DIR']=str(out/'havok')
    if args.capture_havok:
        (out/'rsx').mkdir()
        env.update(VDEC_TRACE='1',FP_PICK='036CC2C1',RSX_DBG_VP='04E6FD00',RSX_DBG_VTX='04E6FD00',RSX_DBG_CB='04E6FD00',AUDIO_RATE='1',RSX_PHASE_STATS='1',RSX_PHASE_CSV=str(out/'rsx_phases.csv'),SPU_INTERP_STATS='1',AUDIO_PEAK='1',AUDIO_WAV=str(out/'audio.f32'),PM_JOBPARAMS='1',PS3_FSLOG='1',RSX_CAP='110:3:20',RSX_CAP_DIR=str(out/'rsx'))
    if args.capture_bike:
        (out/'bike').mkdir()
        env.update(CAP_BIKE_DIR=str(out/'bike'),CAP_BIKE_ARM_FILE=str(out/'bike/arm.txt'),PS3_FSLOG='1')
    if args.loadtime_trace:
        env.update(LOADTIME_TRACE='1',LOADTIME_TRACE_FILE=str(out/'loadtime.jsonl'))
    if args.capture_jobs:
        (out/'job-capture').mkdir()
        env['MS_JOB_CAPTURE_DIR'] = str(out/'job-capture')
        if args.job_capture_execution_pc:
            env['MS_JOB_CAPTURE_EXECUTION_PCS'] = ','.join(f'0x{pc:x}' for pc in args.job_capture_execution_pc)
    if args.capture_textures:
        (out/'textures').mkdir(); env.update(TEX_RAWDBG='1',TEX_RAWDBG_DIR=str(out/'textures'))
    if args.trace_video:
        env.update(VDEC_TRACE='1',FS_READ_ALL='1',SEMTID='1',SEM_WAITDBG='1',PS3_FSLOG='1')
    if args.profile_renderer:
        env.update(PERF='1',RSX_PHASE_STATS='1',RSX_PHASE_CSV=str(out/'rsx_phases.csv'))
        if args.profile_renderer_draws:
            env['RSX_PHASE_GPU_DRAWS']='1'
    if args.profile_textures:
        env.update(PERF='1',RSX_TEXTURE_PROFILE='1')
    if args.profile_cpu_surfaces:
        env['RSX_CPU_SURFACE_PROFILE']='1'
    if args.cpu_surface_prompt != 'default':env['RSX_CPU_SURFACE_PROMPT']=args.cpu_surface_prompt
    if args.surface_prefetch=='1':env['RSX_CPU_SURFACE_PREFETCH']=SURFACE_PREFETCH
    eager=[0x02A30480]+args.eager_surface
    if args.eager_surface and args.eager_surface_submit!='1': raise SystemExit('--eager-surface requires --eager-surface-submit 1')
    if (any(not 0<off<=0xffffffff for off in args.eager_surface) or len(args.eager_surface)>3 or
            len(set(args.eager_surface))!=len(args.eager_surface) or 0x02A30480 in args.eager_surface):
        raise SystemExit('--eager-surface takes up to 3 distinct RSX offsets of 1-8 hex digits, other than 02A30480')
    if args.eager_surface_submit=='1':env['RSX_CPU_SURFACE_EAGER']=','.join('%08X'%off for off in eager)
    if args.cpu_surface_fast=='1':env['RSX_CPU_SURFACE_FAST']='1'
    if args.cpu_surface_snapshot_fast=='1':env['RSX_CPU_SURFACE_SNAPSHOT_FAST']='1'
    if stale:env['RSX_CPU_SURFACE_STALE']=','.join('%08X'%int(item,16) for item in stale)
    env.pop('SPURS_KERNEL_NOTIFY',None)
    if args.spurs_kernel_notify=='1':env['SPURS_KERNEL_NOTIFY']='1'
    env.pop('SPURS_WAIT_PRIORITY',None)
    if args.spurs_wait_priority=='1':env['SPURS_WAIT_PRIORITY']='1'
    env.pop('SPURS_MARKER_WAKE',None)
    if args.spurs_marker_wake!='0':env['SPURS_MARKER_WAKE']=args.spurs_marker_wake
    env.pop('SPU_LOCKLINE_WAIT',None)
    if args.spu_lockline_wait=='0':env['SPU_LOCKLINE_WAIT']='0'
    env.pop('SPU_GETLLAR_WAIT',None)
    if args.spu_getllar_wait=='0':env['SPU_GETLLAR_WAIT']='0'
    env.pop('SPURS_LANES',None)
    if args.spurs_lanes!='0':env['SPURS_LANES']=args.spurs_lanes
    env.pop('MS_VEHICLE_SUBSTEPS',None)
    if args.vehicle_substeps is not None:env['MS_VEHICLE_SUBSTEPS']=args.vehicle_substeps
    env.pop('MS_CAMERA_PATH_TIME',None)
    if args.camera_path_time=='1':env['MS_CAMERA_PATH_TIME']=args.camera_path_time
    env.pop('MS_VEHICLE_BATCH',None)
    if args.vehicle_batch!='0':env['MS_VEHICLE_BATCH']=args.vehicle_batch
    env.pop('MS_DYNAMIC_FPS',None)
    if args.dynamic_fps is not None:env['MS_DYNAMIC_FPS']=args.dynamic_fps
    env.pop('MS_CAMERA_FOLLOW_TIME',None)
    if args.camera_follow_time=='1':env['MS_CAMERA_FOLLOW_TIME']=args.camera_follow_time
    env.pop('MS_MENU_TRAVEL',None)
    if args.menu_travel=='1':env['MS_MENU_TRAVEL']='1'
    env.pop('MS_CAMERA_LOG',None)
    if args.camera_log=='1':env['MS_CAMERA_LOG']=args.camera_log
    env.pop('MS_VEHICLE_SUBSTEP_UNCAP',None)
    if args.vehicle_substep_uncap is not None:env['MS_VEHICLE_SUBSTEP_UNCAP']=args.vehicle_substep_uncap
    env.pop('MS_CAMERA_SHAKE_TIME',None)
    if args.camera_shake_time=='1':env['MS_CAMERA_SHAKE_TIME']=args.camera_shake_time
    env.pop('MS_AI_DRIVE',None)
    if args.ai_drive=='1':env['MS_AI_DRIVE']='1'
    env.pop('MS_REPLAY_TICKET',None)
    if args.replay_ticket is not None:env['MS_REPLAY_TICKET']=str(args.replay_ticket)
    env.pop('MS_SCREEN_MUD',None)
    if args.screen_mud=='0':env['MS_SCREEN_MUD']='0'
    env.pop('MS_CONSOLE_FRAMES',None)
    if args.console_frames=='0':env['MS_CONSOLE_FRAMES']='0'
    env.pop('MS_AI_STEER_TIME',None)
    if args.ai_steer_time=='1':env['MS_AI_STEER_TIME']=args.ai_steer_time
    env.pop('PPU_WAIT_PROFILE',None)
    if args.profile_ppu_waits:env['PPU_WAIT_PROFILE']='1'
    env.pop('PPU_FM_SPINDET',None)
    if args.fastmem_spin_detector=='0':env['PPU_FM_SPINDET']='0'
    env.pop('PPU_FM',None)
    if args.fastmem_gate=='0':env['PPU_FM']='0'
    env.pop('PPU_FM_COUNT',None)
    if args.fastmem_count=='1':env['PPU_FM_COUNT']='1'
    if args.submit_draws:env['RSX_SUBMIT_DRAWS']=str(args.submit_draws)
    if args.texture_watch!='0':env.update(PS3RECOMP_VM_WRITE_WATCH='1',RSX_TEX_WATCH='1')
    if args.texture_watch=='verify':env.update(RSX_TEX_WATCH_VERIFY='1',PS3RECOMP_VM_WRITE_WATCH_STRICT='1')
    if args.vertex_cache!='0':env.update(PS3RECOMP_VM_WRITE_WATCH='1',RSX_VC_CACHE='1')
    if args.vertex_cache=='verify':env['RSX_VC_CACHE_VERIFY']='1'
    if args.watch_compare:env['PS3RECOMP_VM_WATCH_COMPARE']=str(args.watch_compare)
    if args.cpu_surface_flush != 'default':env['RSX_CPU_SURFACE_FLUSH']=args.cpu_surface_flush
    if args.profile_flip:
        env['FLIP_LAT'] = '1'
    env.pop('GCM_PUT_KICK',None)
    if args.put_kick:env['GCM_PUT_KICK']='1'
    if args.prompt_flip:
        env.update(GCM_FLIP_PROMPT='1', GCM_FLIP_AT_TAKE='1')
    if args.fps_limit:env['GCM_FLIP_LIMIT_FPS']=str(args.fps_limit)
    elif fps_limit_given and args.pc_options=='1':env['GCM_FLIP_LIMIT_FPS']='0'
    if args.fps_limit_grid:env['GCM_FLIP_LIMIT_GRID']='1'
    if args.flip_min_interval_us is not None:env['GCM_FLIP_MIN_INTERVAL_US']=str(args.flip_min_interval_us)
    if args.drain_overlap != 'default':env['RSX_DRAIN_OVERLAP']=args.drain_overlap
    env.update(RSX_TEXTURE_RETENTION=args.texture_retention,RSX_TEXTURE_CACHE_MIB=str(args.texture_cache_mib),RSX_TEX_MIPS=args.texture_mips)
    env.pop('MS_PC_OPTIONS',None)
    if args.pc_options=='1':env['MS_PC_OPTIONS']=str(c['userdata']/'pc_options.txt')
    env.pop('MS_WRECKREATION',None)
    if args.wreckreation=='1':env['MS_WRECKREATION']=str(c['userdata']/'wreckreation.txt')
    if args.vsync or args.pc_options=='0':env['RSX_VSYNC']=args.vsync or '1'
    else:env.pop('RSX_VSYNC',None)   # the choice of the player
    if args.headless:env['RSX_HEADLESS']='1'
    (out/'pad.txt').write_text('0\n')
    if args.capture_menu or args.menu_replay:
        (out/'rsx').mkdir()
        stride=args.replay_screen_stride
        env.update(RSX_CAP=f'1:{12000//stride}:{stride}',RSX_CAP_DIR=str(out/'rsx'),RSX_CAP_SCREEN_ONLY='1')
        if (args.menu_replay and not args.capture_menu and
                admitted['build_identity'].get('replay_backbuffer_capture') is True):
            env['RSX_CAP_BACKBUFFER_ONLY']='1'
    if args.capture_burst_frames:
        env.update(RSX_CAP_ARM_FILE=str(out/'capture-burst.arm'),RSX_CAP_BURST=str(args.capture_burst_frames))
    if args.capture_on_pad:
        env['RSX_CAP_PAD_MASK']=hex(args.capture_on_pad)
    for switch in args.rsx_switch:
        key,sep,value=switch.partition('=')
        if not sep or not key.startswith('RSX_') or len(key)<5 or not key.isupper() or not value or key in env or key=='RSX_HEADLESS':
            raise SystemExit('--rsx-switch takes RSX_<NAME>=<value> pairs with a key the launcher does not set: '+switch)
        env[key]=value
    if (hashlib.sha256(exe.read_bytes()).hexdigest()!=admitted['exe_sha256'] or
            hashlib.sha256(c['elf'].read_bytes()).hexdigest()!=elf_sha256):
        raise SystemExit('Executable or ELF changed after profile admission; no process launched')
    log=(out/'native.log').open('wb');err=(out/'native.err').open('wb')
    # Request a GUI window while keeping the launcher console hidden (SW_HIDE in headless mode).
    startup=subprocess.STARTUPINFO()
    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow=0 if args.headless else 5  # SW_HIDE / SW_SHOW
    import target_profile
    p=subprocess.Popen([str(exe),str(c['elf'])],cwd=ROOT,env=env,stdout=log,stderr=err,creationflags=subprocess.CREATE_NO_WINDOW,startupinfo=startup)
    proc=psutil.Process(p.pid); start=time.monotonic(); reason='guard tooling failure'; terminated=False
    # The new process has one thread here: its primary thread runs the game main thread.
    try: born=proc.threads()
    except (psutil.Error,AttributeError,NotImplementedError): born=[]
    main_tid=born[0].id if len(born)==1 else None
    budget=None; samples=0
    if args.target_profile!='none':
        # A budget that cannot be applied leaves no running game behind.
        try: budget=target_profile.DeckBudget(proc,cores=args.target_cores,memory_bytes=round(args.target_memory_gib*(1<<30)),clock_scale=args.target_cpu_scale)
        except BaseException: p.terminate(); p.wait(timeout=10); log.close(); err.close(); raise
    record={'pid':p.pid,'create_time':proc.create_time(),'exe':str(exe),'exe_sha256':hashlib.sha256(exe.read_bytes()).hexdigest(),'elf_sha256':hashlib.sha256(c['elf'].read_bytes()).hexdigest(),'output':str(out),'muted':True,'capture_menu':bool(args.capture_menu or args.menu_replay),'menu_replay':str(args.menu_replay.resolve()) if args.menu_replay else None,'capture_textures':args.capture_textures,'trace_video':args.trace_video,'capture_havok':args.capture_havok or args.capture_havok_only,'capture_bike':args.capture_bike,'loadtime_trace':args.loadtime_trace,'capture_profile':'broad' if args.capture_havok else 'havok-only' if args.capture_havok_only else 'none','environment':{k:v for k,v in env.items() if k in ('PS3_VFS_ROOT','PS3_HDD0_ROOT','PS3_SAVEDATA_ROOT','AUDIO_MUTE','PAD_FILE','CAP_HAVOK_DIR','CAP_BIKE_DIR','CAP_BIKE_ARM_FILE','LOADTIME_TRACE','LOADTIME_TRACE_FILE','SPU_PM_INTERP','SPU_NATIVE_OWNED_JOBS','SPU_NATIVE_OWNED_IMAGE','SPU_NATIVE_POLICY_PASS','SPU_JOBMOD_HEADER_FNV','SPU_JOBMOD_DISPATCH_LOG') or k.startswith(('SPU_PM_','TEX_','RSX_')) or k in ('VDEC_TRACE','FS_READ_ALL','SEMTID','SEM_WAITDBG','PS3_FSLOG') or k=='SPU_WP'}}
    if 'MS_RIDER_LEAN_TIME' in env:record['environment']['MS_RIDER_LEAN_TIME']=env['MS_RIDER_LEAN_TIME']
    if 'SPURS_KERNEL_NOTIFY' in env:record['environment']['SPURS_KERNEL_NOTIFY']=env['SPURS_KERNEL_NOTIFY']
    if 'SPU_INTERP_STATS' in env:record['environment']['SPU_INTERP_STATS']=env['SPU_INTERP_STATS']
    if 'PS3_TITLE' in env:record['environment']['PS3_TITLE']=env['PS3_TITLE']
    if 'SPURS_WAIT_PRIORITY' in env:record['environment']['SPURS_WAIT_PRIORITY']=env['SPURS_WAIT_PRIORITY']
    if 'SPURS_MARKER_WAKE' in env:record['environment']['SPURS_MARKER_WAKE']=env['SPURS_MARKER_WAKE']
    record['environment'].update({k:env[k] for k in ('SPU_LOCKLINE_WAIT','SPU_GETLLAR_WAIT') if k in env})
    if 'SPURS_LANES' in env:record['environment']['SPURS_LANES']=env['SPURS_LANES']
    if 'MS_VEHICLE_SUBSTEPS' in env:record['environment']['MS_VEHICLE_SUBSTEPS']=env['MS_VEHICLE_SUBSTEPS']
    if 'MS_CAMERA_PATH_TIME' in env:record['environment']['MS_CAMERA_PATH_TIME']=env['MS_CAMERA_PATH_TIME']
    if 'MS_VEHICLE_BATCH' in env:record['environment']['MS_VEHICLE_BATCH']=env['MS_VEHICLE_BATCH']
    if 'MS_DYNAMIC_FPS' in env:record['environment']['MS_DYNAMIC_FPS']=env['MS_DYNAMIC_FPS']
    if 'MS_CAMERA_FOLLOW_TIME' in env:record['environment']['MS_CAMERA_FOLLOW_TIME']=env['MS_CAMERA_FOLLOW_TIME']
    if 'MS_CAMERA_LOG' in env:record['environment']['MS_CAMERA_LOG']=env['MS_CAMERA_LOG']
    if 'MS_VEHICLE_SUBSTEP_UNCAP' in env:record['environment']['MS_VEHICLE_SUBSTEP_UNCAP']=env['MS_VEHICLE_SUBSTEP_UNCAP']
    for name in ('MS_SHORT_STEPS','MS_STEP_SMOOTH','MS_RIDER_NEXT_STEP','MS_RIDER_FALL_TIME','MS_RIDER_FALL_LOG','MS_BIKE_FILTER_TIME','MS_RIDER_LEAN_TIME','MS_CAMERA_SHAKE_TIME','MS_VEHICLE_GRAVITY_TIME','MS_AI_TICK','MS_CAMERA_FOLLOW_TIME','MS_CAMERA_PATH_TIME'):
        if name in env:record['environment'][name]=env[name]
    if 'MS_MENU_TRAVEL' in env:record['environment']['MS_MENU_TRAVEL']=env['MS_MENU_TRAVEL']
    if 'MS_AI_DRIVE' in env:record['environment']['MS_AI_DRIVE']=env['MS_AI_DRIVE']
    if 'MS_REPLAY_TICKET' in env:record['environment']['MS_REPLAY_TICKET']=env['MS_REPLAY_TICKET']
    if 'MS_SCREEN_MUD' in env:record['environment']['MS_SCREEN_MUD']=env['MS_SCREEN_MUD']
    if 'MS_CONSOLE_FRAMES' in env:record['environment']['MS_CONSOLE_FRAMES']=env['MS_CONSOLE_FRAMES']
    if 'MS_AI_STEER_TIME' in env:record['environment']['MS_AI_STEER_TIME']=env['MS_AI_STEER_TIME']
    if 'PPU_WAIT_PROFILE' in env:record['environment']['PPU_WAIT_PROFILE']=env['PPU_WAIT_PROFILE']
    if 'PPU_WAIT_PROFILE_MIN_US' in env:record['environment']['PPU_WAIT_PROFILE_MIN_US']=env['PPU_WAIT_PROFILE_MIN_US']
    if 'PPU_FM_SPINDET' in env:record['environment']['PPU_FM_SPINDET']=env['PPU_FM_SPINDET']
    if 'PPU_FM' in env:record['environment']['PPU_FM']=env['PPU_FM']
    if 'PPU_FM_COUNT' in env:record['environment']['PPU_FM_COUNT']=env['PPU_FM_COUNT']
    if 'PPU_RESV_STORE' in env:record['environment']['PPU_RESV_STORE']=env['PPU_RESV_STORE']
    if 'LLVM_PROFILE_FILE' in env:record['environment']['LLVM_PROFILE_FILE']=env['LLVM_PROFILE_FILE']
    record['ppu_fastmem3']=admitted['build_identity'].get('ppu_fastmem3')
    record['spu_simd']=admitted['build_identity'].get('spu_simd')
    record['spu_float_fast']=admitted['build_identity'].get('spu_float_fast')
    record['main_tid']=main_tid
    if 'SPU_JOB_DUMP' in env:record['environment']['SPU_JOB_DUMP']=env['SPU_JOB_DUMP']
    if 'PS3RECOMP_SPU_TASK_POOL' in env:record['environment']['PS3RECOMP_SPU_TASK_POOL']=env['PS3RECOMP_SPU_TASK_POOL']
    if 'SPU_FINGERPRINT_CACHE' in env:record['environment']['SPU_FINGERPRINT_CACHE']=env['SPU_FINGERPRINT_CACHE']
    record['resource_limits']=resource_policy
    record['target']=budget.record if budget else None
    record['resource_breach']=None
    record['launcher_sha256']=hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    record['resource_guard_sha256']=hashlib.sha256(Path(__file__).with_name('native_resource_guard.py').read_bytes()).hexdigest()
    record['environment']['MS_BOOT_MENU'] = env['MS_BOOT_MENU']
    record['environment']['MS_HAVOK_THREADS'] = env['MS_HAVOK_THREADS']
    record['environment']['MS_VEHICLE_STEP_LOG'] = env['MS_VEHICLE_STEP_LOG']
    record['environment']['MS_NATIVE_MEMORY_COPY'] = env['MS_NATIVE_MEMORY_COPY']
    record['environment']['MS_NATIVE_MEMORY_COPY_PROFILE'] = env['MS_NATIVE_MEMORY_COPY_PROFILE']
    record['environment']['MS_NATIVE_BIND_AUTO'] = env['MS_NATIVE_BIND_AUTO']
    record['capture_jobs'] = args.capture_jobs
    record['job_capture_seconds'] = args.job_capture_seconds
    record['job_capture_execution_pcs'] = args.job_capture_execution_pc
    if args.capture_jobs:
        record['environment']['MS_JOB_CAPTURE_DIR'] = env['MS_JOB_CAPTURE_DIR']
        if args.job_capture_execution_pc:
            record['environment']['MS_JOB_CAPTURE_EXECUTION_PCS'] = env['MS_JOB_CAPTURE_EXECUTION_PCS']
    record['capture_burst_frames']=args.capture_burst_frames
    record['capture_on_pad']=args.capture_on_pad
    record.update(admitted)
    record['environment'].update(admitted['execution_environment'])
    record['profile_job_waits']=args.profile_job_waits
    record['preset']=args.preset
    record['preset_skipped']=preset_skipped
    record['window_state']=args.window_state
    record['profile_ppu_waits']=args.profile_ppu_waits
    record['profile_renderer']=args.profile_renderer
    record['profile_textures']=args.profile_textures
    record['d3d12_debug']=args.d3d12_debug
    record['vsync']=args.vsync or ('player' if args.pc_options=='1' else '1')
    record['pc_options']=args.pc_options
    record['wreckreation']=args.wreckreation
    record['headless']=args.headless
    record['native_compressor_block']=args.native_compressor_block
    record['replay_observe_seconds']=args.replay_observe_seconds
    record['environment'].update({k:v for k,v in env.items() if k in ('FLIP_LAT','GCM_PUT_KICK','GCM_FLIP_PROMPT','GCM_FLIP_AT_TAKE','GCM_FLIP_LIMIT_FPS','GCM_FLIP_LIMIT_GRID','PERF','D3D12_DBG','RSX_VSYNC','RSX_HEADLESS','RSX_TEXTURE_RETENTION','RSX_TEXTURE_CACHE_MIB','RSX_TEX_MIPS','RSX_CPU_SURFACE_PROFILE','MS_DEPTH_OBSERVER','GCM_FLIP_MIN_INTERVAL_US') or k.startswith(('MS_NATIVE_','PS3RECOMP_VM_WRITE_WATCH','RSX_VC_'))})
    record['environment'].update({k:env[k] for k in ('SPU_TASK_LIFECYCLE_TRACE','SPU_TASK_LIFECYCLE_IMAGE','SPU_INPLACE_MERGE','SPU_INPLACE_MERGE_IMAGES','SPU_DMA_FAST') if k in env})
    if 'PS3RECOMP_VM_WATCH_COMPARE' in env:record['environment']['PS3RECOMP_VM_WATCH_COMPARE']=env['PS3RECOMP_VM_WATCH_COMPARE']
    (out/'launch.json').write_text(json.dumps(record,indent=2)); print('Owned native PID',p.pid,'output',out,flush=True)
    window_ready=False
    job_capture_armed = not args.capture_jobs
    replay_thread=None; replay_result=[]
    def replay_worker():
        from menu_replay import replay
        try:
            result = replay(out,args.menu_replay)
            if args.job_capture_seconds is not None:
                from job_capture_replay import capture_after_target
                from native_pad import owned
                timing = capture_after_target(out,args.job_capture_seconds,owned)
                (out/'job-capture/timing.json').write_text(json.dumps(timing,indent=2),encoding='utf-8')
            replay_result.append((True,result,time.monotonic()))
        except Exception as exc: replay_result.append((False,str(exc),time.monotonic()))
    try:
        while p.poll() is None:
            elapsed=time.monotonic()-start; m=Memory();m.length=ctypes.sizeof(m)
            if not job_capture_armed:
                with (out/'native.err').open('rb') as capture_log:
                    job_capture_armed = b'[job-capture] armed ' in capture_log.read(65536)
                if not job_capture_armed and elapsed >= 10:
                    reason = 'job capture did not arm within 10 seconds; inspect build and native.err'
                    break
            if args.headless and not window_ready:
                if job_capture_armed:
                    window_ready=True
                    print('Headless mode active; no game window created',flush=True)
                    if args.menu_replay:
                        replay_thread=threading.Thread(target=replay_worker,daemon=True)
                        replay_thread.start()
            elif not window_ready:
                window=visible_native_window(p.pid)
                if window and job_capture_armed:
                    window_ready=True
                    # --window-state minimized: the ready window is minimized without activation, then its state is read again.
                    if args.window_state=='minimized':
                        try:
                            minimize_owned_window(window)
                            window['minimized_after']=native_window_state(window['hwnd'])['minimized']
                        except RuntimeError as exc:window['minimized_after']=False;window['minimize_error']=str(exc)
                    (out/'window.json').write_text(json.dumps(dict(window,elapsed=elapsed,create_time=record['create_time']),indent=2))
                    if window.get('minimized_after') is False:
                        reason='owned game window is not minimized after the launcher call; run aborted';break
                    print('Visible owned native window verified; ready for screen-gated runtime input' if args.capture_menu or args.menu_replay else 'Visible owned native window verified; ready for manual navigation',flush=True)
                    if args.menu_replay:
                        replay_thread=threading.Thread(target=replay_worker,daemon=True)
                        replay_thread.start()
                elif not window and elapsed>=30:
                    reason='no visible owned game window within 30 seconds';break
            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):raise OSError('Memory guard unavailable')
            private=proc.memory_info().private
            cpu=threads=read_b=-1
            cpu_threads=None
            try:cpu_threads=[[t.id,t.user_time,t.system_time] for t in proc.threads()]
            except (psutil.Error,AttributeError,NotImplementedError):pass
            try:
                cpu=round(proc.cpu_percent(None),1);threads=proc.num_threads();read_b=proc.io_counters().read_bytes
            except (psutil.Error,AttributeError,NotImplementedError):pass
            disk_available=psutil.disk_usage(str(ROOT)).free
            row={'elapsed':elapsed,'private':private,'cpu_percent':cpu,'threads':threads,'io_read_bytes':read_b,'physical_available':m.available_phys,'commit_available':m.available_commit,'disk_available':disk_available}
            if samples%6==0:row['gpu_memory']=target_profile.gpu_memory_bytes(p.pid)
            samples+=1
            with (out/'resources.jsonl').open('a') as f:f.write(json.dumps(row)+'\n')
            with (out/'threads.jsonl').open('a') as f:f.write(json.dumps({'elapsed':elapsed,'main':main_tid,'threads':cpu_threads})+'\n')
            if (out/'stop.txt').exists():reason='explicit stop marker';break
            if replay_result:
                ok,value,finished=replay_result[0]
                if not ok:reason='menu replay failed: '+str(value);break
                if time.monotonic()-finished>=args.replay_observe_seconds:reason='menu replay target observed; graphics verdict separate';break
            if elapsed>args.seconds:reason='bounded duration elapsed';break
            breach=first_breach(dict(private=private,physical_available=m.available_phys,commit_available=m.available_commit,disk_available=disk_available),resource_policy)
            if breach:
                record['resource_breach']=breach
                prefix='disk space limit reached' if breach['metric']=='disk_available' else 'resource limit reached'
                reason=f"{prefix}: {breach['metric']}={breach['actual_bytes']} bytes; {breach['kind']}={breach['limit_bytes']} bytes"
                break
            time.sleep(2)
        else: reason='guest process exited; inspect logs for outcome'
    finally:
        if p.poll() is None:
            terminated=True;p.terminate()
            try:p.wait(timeout=10)
            except subprocess.TimeoutExpired:p.kill();p.wait(timeout=10)
        if replay_thread:replay_thread.join(timeout=2)
        if budget: budget.close()
        record.update(reason=reason,elapsed=time.monotonic()-start,returncode=p.returncode,terminated_by_guard=terminated,window_ready=window_ready)
        log.close()
        err.close()
        if args.capture_jobs:
            capture_log = (out/'native.err').read_text(encoding='utf-8',errors='replace')
            record['job_capture_armed'] = '[job-capture] armed ' in capture_log
            record['job_capture_snapshot_written'] = '[job-capture] snapshot written ' in capture_log
        (out/'final.json').write_text(json.dumps(record,indent=2));print('Closed:',reason,flush=True)
        from prune_latest_runs import automatic as trim_latest
        trim_latest(ROOT)

def new_run_directory(parent, now=lambda: datetime.datetime.now(datetime.timezone.utc)):
    """Make the directory of this run, named after the UTC time. Two launches
    can read the same tick of the clock: the later one takes the next tick."""
    for _ in range(1000):
        out=parent/now().strftime('%Y%m%dT%H%M%S.%fZ')
        try:
            out.mkdir(parents=True)
            return out
        except FileExistsError:
            time.sleep(0.001)
    raise SystemExit(f'No free run directory under {parent}; no process launched')


if __name__=='__main__':main()
