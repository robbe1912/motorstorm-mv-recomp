# Launcher flags and environment switches

Generated page. Do not edit it by hand.
Regenerate the page from the repository root: `python scripts/list_switches.py`.
This page is a source inventory. It lists the switch names that the scan finds in the
tracked source text. It is not a manual and it is not proven to be complete.
The scan reads tracked regular files only: it takes the file list from `git ls-files`,
selects the file type before it reads, and skips a path where the working tree holds a
link in the file itself or in one of its parent directories. It stops when a selected
file cannot be read. It never opens an ignored or untracked file, never imports a
scanned file, and never reads an environment value of this process. An empty cell means:
no help text, or no mention.

The `First mention` column gives the first page under `docs/` that holds the switch
name as one complete token, in repository path order. A mention only helps you
navigate. It can belong to another command that uses the same flag name, and it does
not establish that the page documents the switch, its default, or its effect.

The `First read` column names the file of the first read or of the first call. It
prints no line number. A line number changes with every edit above it, so a merge of
main would change rows that the change did not touch, and two changes would conflict
in this page. Search the switch name in the named file to find its read.

The command prints the count of switch names and the count of rows with a complete
mention. The page holds no count: a count changes with every change that adds or
removes a name, so two changes that touch the same count line would conflict here.

Exclusions of the scan:

- A flag whose option string is a variable or a computed expression is missed, except
  a loop over a literal list of names. 0 scanned `add_argument` call has such an
  option string.
- Short options such as `-f` are not listed. The scan lists long options, the negative
  form of `argparse.BooleanOptionalAction`, and the automatic `--help` of `argparse`.
  The negative form comes only from the `action=` argument of the call, never from the
  help text.
- `--help` is one row for every parser, not one row per script.
- A flag of a vendor tool under `vendor/ps3recomp/tools/` is not listed.
- A Python assignment such as `os.environ["X"] = "1"` or a `del` of a key is a write, not
  a read, so it is not listed.
- An environment name built at runtime, or read through a variable or an array that the
  scan cannot follow to a literal, is not listed. A C, C++ or Objective-C wrapper counts
  when the same file or an included header defines it and its body hands its own
  `const char*` parameter to `getenv`, to `GetEnvironmentVariable`, or to another such
  wrapper. Only the argument in that parameter position counts: a literal in another
  argument is a label, not a switch name. A name held by a `const char*` constant or by
  an array of names counts only when an actual read consumes that variable, so a label
  that no read reaches is not a switch.
- A Python environment read of a vendor tool is its own table. A Python environment
  read under `scripts/` selects a host build tool or a local path, not a game switch.
- `SDL_getenv` does not occur in this repository.
- A help text longer than 240 characters is cut with `...`.
- Only a plain literal `help=` value prints as plain help text. A formatted or
  computed value prints as its source expression with the marker
  `(source expression)`. The scan never runs a scanned script, so it cannot know the
  value of an expression. That marker is not part of real `--help` output.


## Launcher flags

Long options of `argparse`, read from the `add_argument` call nodes under `scripts/`
with `ast`. Several scripts can define one name. A row shows the first call in source
order of the first file in repository path order, and the `help=` text of that call.

| Name | Kind | First read | Help | First mention |
|---|---|---|---|---|
| `--adapter` | flag | scripts/check_cpu_surface_prefetch_gpu.py |  |  |
| `--against` | flag | scripts/bench_spu_call_path.py | `measure the worktree against this Git revision` | `docs/VENDOR.md` |
| `--ai-drive` | flag | scripts/run.py | `1: MS_AI_DRIVE=1 lets the AI of the game drive the vehicle of the player in each offline race, for unattended test runs; needs a build with the native frame time (default 0)` | `docs/OPERATIONS.md` |
| `--ai-steer-time` | flag | scripts/run.py | `1: MS_AI_STEER_TIME=1 scales AI steering by the last race step, up to one console frame per call. Longer steps do not catch up. 0: one step per call (default)` | `docs/OPERATIONS.md` |
| `--all` | flag | scripts/gen_hle_nids.py | `Register EVERY PRX module compiled into the runtime (the canonical invocation -- can't silently drop a library the way a hand-typed list can).` | `docs/VENDOR.md` |
| `--allow-stale-lift` | flag | scripts/project.py | `Allow a stale lift.json for a trial build; record its hashes. Missing manifests warn by default` | `docs/BUILDING.md` |
| `--apply` | flag | scripts/prune_latest_runs.py |  | `docs/RUN_RETENTION.md` |
| `--backend` | flag | scripts/check_rsx_vertex_continuation.py |  |  |
| `--backend-file` | flag | scripts/check_rsx_surface_layout.py |  |  |
| `--base` | flag | scripts/spu/lift_flash_codec_at_base.py | `staging base, e.g. 0x32880` | `docs/BUILDING.md` |
| `--baseline` | flag | scripts/check_rsx_record_cb_extent.py | `revision whose vp_record_cb is compiled for the digest comparison` | `docs/BUILDING.md` |
| `--bench` | flag | scripts/check_particle_bound_entries.py | `measure lifted against native with this many passes` | `docs/VENDOR.md` |
| `--benchmark` | flag | scripts/check_fp_snapshot.py |  |  |
| `--build` | flag | scripts/check_pvs_kernel.py | `compile the engines before the check` |  |
| `--build-dir` | flag | scripts/project.py | `Build directory, absolute or relative to the project root (default build/native)` | `docs/BUILDING.md` |
| `--cache` | flag | scripts/bench_spu_call_path.py | `measure the admission cache fixture of scripts/fixtures/spu_owned_cache.h in the gate of the hop loop against the worktree` |  |
| `--camera-follow-time` | flag | scripts/run.py | `1: MS_CAMERA_FOLLOW_TIME=1 shortens camera steps above 30 FPS. The 1/30 s limit can leave the camera farther back (peak weave gap vs 30 FPS: 1.088 m at 15 FPS, 0.654 m at 20 FPS). 0: one step per frame (default)` | `docs/OPERATIONS.md` |
| `--camera-log` | flag | scripts/run.py | `1: MS_CAMERA_LOG=1 writes a line [camera] to native.err for each picture of a race: number, clock, step of the race, place of the vehicle and of the camera. scripts/analysis/camera_report.py measures the jumps of the view. Not for speed ...` | `docs/OPERATIONS.md` |
| `--camera-path-time` | flag | scripts/run.py | `1: MS_CAMERA_PATH_TIME=1 keeps the camera on a path at console speed above 30 FPS. Below 30 FPS the flight over the track takes longer. 0: one step per frame (default)` | `docs/OPERATIONS.md` |
| `--camera-shake-time` | flag | scripts/run.py | `1: MS_CAMERA_SHAKE_TIME=1 lets the camera shake at the speed of the console at each frame rate; 0: one step per frame, as in the game (default 0)` | `docs/OPERATIONS.md` |
| `--capture-bike` | flag | scripts/run.py | `Prepare bike observer; arm with the owned bike/arm.txt before observed input` | `docs/OPERATIONS.md` |
| `--capture-burst-frames` | flag | scripts/run.py | `Opt-in once-only consecutive presented-frame burst, 1..120; arm via run-local capture-burst.arm` | `docs/OPERATIONS.md` |
| `--capture-havok` | flag | scripts/run.py | `Existing Havok plus graphics/audio diagnostic profile` | `docs/OPERATIONS.md` |
| `--capture-havok-only` | flag | scripts/run.py | `Enable only the existing Havok observer, without graphics/audio probes` | `docs/OPERATIONS.md` |
| `--capture-jobs` | flag | scripts/project.py | `Build bounded atomic, SPU execution, scheduler and verified queue-call capture` | `docs/NATIVE_REWRITE_PLAYBOOK.md` |
| `--capture-menu` | flag | scripts/run.py | `Internal menu frames for screen-gated PAD_FILE reproduction; no desktop capture` | `docs/OPERATIONS.md` |
| `--capture-on-pad` | flag | scripts/run.py | `Arm capture burst in native code when PAD_FILE consumes a matching button mask` | `docs/OPERATIONS.md` |
| `--capture-textures` | flag | scripts/run.py | `Bounded run-local compressed source snapshots; adds observer overhead` | `docs/OPERATIONS.md` |
| `--case-index` | flag | scripts/check_native_world_properties.py | `explore just one case (0..511); mutation controls omitted` | `docs/NATIVE_WORLD_PROPERTIES.md` |
| `--cc` | flag | scripts/check_rsx_batch_ring.py |  | `docs/BUILDING.md` |
| `--check` | flag | scripts/list_switches.py | `compare docs/reference/SWITCHES.md with the scan and exit 1 on a difference` | `docs/BUILDING.md` |
| `--chunk` | flag | scripts/check_pvs_kernel.py | `jobs per engine process` |  |
| `--cnk` | flag | scripts/analysis/audit_ms1_asset_names.py |  | `docs/BUILDING.md` |
| `--code-end` | flag | scripts/spu/lift_flash_codec_at_base.py | `passed through: trims data-tail pseudo-functions` | `docs/BUILDING.md` |
| `--compiler` | flag | scripts/check_compressor_block.py |  | `docs/NATIVE_REWRITE_PLAYBOOK.md` |
| `--compiler-style` | flag | scripts/check_native_world_properties.py | `compiler command syntax; Windows MinGW clang++ can use gnu` | `docs/NATIVE_WORLD_PROPERTIES.md` |
| `--configure-only` | flag | scripts/project.py |  |  |
| `--console-frames` | flag | scripts/run.py | `1: the parts of the game that count their calls as time (AI actions, the revving at the start, the strong start of a boost, blinking, flashes, the mud on the vehicles, the animations of the HUD, the look to the side, light and dark, expl...` | `docs/OPERATIONS.md` |
| `--count` | flag | scripts/check_ppu_fp_console.py |  |  |
| `--cpu` | flag | scripts/bench_spu_call_path.py | `pin the thread to this CPU (default: no affinity)` |  |
| `--cpu-surface-fast` | flag | scripts/run.py | `Serve current-generation CPU surface reads on the calling thread (default 0); 1 enables the fast path` | `docs/OPERATIONS.md` |
| `--cpu-surface-flush` | flag | scripts/run.py | `Submit recorded writes needed by queued CPU reads at the next draw boundary or idle pump` | `docs/VENDOR.md` |
| `--cpu-surface-prompt` | flag | scripts/run.py | `Prompt disjoint CPU surface reads; default preserves backend policy, 0 uses batch-end service` | `docs/VENDOR.md` |
| `--cpu-surface-snapshot-fast` | flag | scripts/run.py | `Serve a snapshot CPU read on the calling thread when no recorded draw targets its range and its surfaces are current (default 0: wait for the renderer FIFO boundary)` | `docs/OPERATIONS.md` |
| `--cpu-surface-stale` | flag | scripts/run.py | `RSX surface offsets (hex, comma separated, up to 4) whose CPU read returns the last completed copy while the renderer reads the current frame behind it; pass the exposure target 02A30480 (default: every read waits for the current frame)` | `docs/OPERATIONS.md` |
| `--d3d12-debug` | flag | scripts/run.py | `Explicit API validation selection; default preserves build policy and assertions stay enabled` | `docs/OPERATIONS.md` |
| `--dat` | flag | scripts/analysis/audit_ms1_asset_names.py |  | `docs/BUILDING.md` |
| `--days` | flag | scripts/prune_runs.py |  |  |
| `--depth-observer` | flag | scripts/native_game_binding.py |  | `docs/NATIVE_GAME.md` |
| `--device` | flag | scripts/check_rsx_clip.py | `Explicit test device; WARP supports CI, hardware has no fallback` | `docs/BUILDING.md` |
| `--devices` | flag | scripts/check_audio_output_follow.py | `also use the real output devices of this PC (silent)` | `docs/VENDOR.md` |
| `--disc` | flag | scripts/project.py |  | `docs/BUILDING.md` |
| `--dma` | flag | scripts/spu_job_dump.py | `list the DMA records of each job` | `docs/OPERATIONS.md` |
| `--drain-overlap` | flag | scripts/run.py | `Overlap recording with a submitted capacity batch; default preserves backend policy` | `docs/OPERATIONS.md` |
| `--dump` | flag | scripts/check_spu_dma_hash.py |  | `docs/BUILDING.md` |
| `--dynamic-fps` | flag | scripts/run.py | `1: MS_DYNAMIC_FPS=1 selects the 240 Hz grid, vehicle sub-steps 8 (experimental) and vehicle sub-step uncap unless overridden; the launch stops when the environment holds MS_FIXED_STEP; 0 keeps defaults (default unset)` | `docs/OPERATIONS.md` |
| `--eager-surface` | flag | scripts/run.py | `Add an RSX surface offset (hex) to the eager list; repeatable, needs --eager-surface-submit 1, 3 extra offsets at most` | `docs/OPERATIONS.md` |
| `--eager-surface-submit` | flag | scripts/run.py | `Submit the batch as soon as the game stops drawing into the race exposure target (02A30480), ahead of its coherent CPU read (default 0: submit at the read or frame end)` | `docs/OPERATIONS.md` |
| `--elf` | flag | scripts/analysis/audit_ms1_asset_names.py |  | `docs/BUILDING.md` |
| `--exe` | flag | scripts/analyze_native_stacks.py |  |  |
| `--exe-sha` | flag | scripts/analyze_native_stacks.py |  |  |
| `--executable` | flag | scripts/run.py | `Executable with its adjacent build_identity.json` | `docs/OPERATIONS.md` |
| `--execution-profile` | flag | scripts/run.py | `Runtime policy; toolkit-default explicitly starts a fresh baseline` | `docs/OPERATIONS.md` |
| `--expect-failure` | flag | scripts/check_spurs_guest_fields.py | `Require all three original-store regressions` | `docs/BUILDING.md` |
| `--extra-funcs-file` | flag | scripts/spu/lift_ms1_jobmods.py | `JSON {module name: [LS address, ...]} of extra function entries (default: jobmod_extra_funcs.json next to this script; pass an empty string to lift with the heuristics alone)` |  |
| `--extract` | flag | scripts/analysis/audit_ms1_asset_names.py |  | `docs/BUILDING.md` |
| `--fastmem-count` | flag | scripts/run.py | `1: PPU_FM_COUNT=1 turns on the call counter of the PPU fast memory accessors (a diagnostic: it costs speed); 0: default` | `docs/OPERATIONS.md` |
| `--fastmem-gate` | flag | scripts/run.py | `1: the PPU fast memory paths run (default); 0: PPU_FM=0 sends each guest memory access of the lifted code through the out-of-line family` | `docs/NATIVE_GAME.md` |
| `--fastmem-header` | flag | scripts/check_rsx_cpu_surface.py |  |  |
| `--fastmem-spin-detector` | flag | scripts/run.py | `0: PPU_FM_SPINDET=0 turns the fast memory spin detector off (default); 1: the detector runs` | `docs/OPERATIONS.md` |
| `--fetch-historical` | flag | scripts/check_runtime_profile.py | `Fetch the pinned capability source when reachable; otherwise its test skips explicitly` | `docs/OPERATIONS.md` |
| `--ffmpeg` | flag | scripts/project.py |  | `docs/BUILDING.md` |
| `--fixture` | flag | scripts/check_spu_task_pool.py |  |  |
| `--flip-min-interval-us` | flag | scripts/run.py | `With --prompt-flip or --fps-limit: shortest gap in us between two flip completions at the take, 0..100000; 0 lifts the 59.94 Hz cap at the take (default unset: one vblank period)` | `docs/OPERATIONS.md` |
| `--fork` | flag | scripts/check_spu_float_fast.py | `Checkout of the fork to check next to the vendor tree` |  |
| `--format` | flag | scripts/analysis/cpu_surface_report.py |  | `docs/CPU_SURFACE_REPORT.md` |
| `--fps-limit` | flag | scripts/run.py | `Limit to 1..240 guest frames a second: an early flip waits until 1/N s passed since the previous present (0 = off, the default)` | `docs/OPERATIONS.md` |
| `--fps-limit-grid` | flag | scripts/run.py | `With --fps-limit: hold flips to a deadline grid of 1/N s, so the wake and take latency after each deadline does not lengthen the period (a frame later than 1/8 period restarts the grid)` | `docs/OPERATIONS.md` |
| `--frame-time` | flag | scripts/native_game_binding.py | `Bind the measured game step, race countdown and UI step` | `docs/OPERATIONS.md` |
| `--functions` | flag | scripts/check_ppu_jumptables.py | `function list of the lift (named.functions.json); default: the header` |  |
| `--generated` | flag | scripts/check_havok_threads.py | `lifted tree, the directory that holds ppu_recomp.h` |  |
| `--gpu` | flag | scripts/check_rsx_surface_fence.py |  | `docs/NATIVE_GAME.md` |
| `--hardware` | flag | scripts/check_memory_owner.py | `draw the frames on the graphics card` |  |
| `--harness` | flag | scripts/check_spurs_wait_priority.py |  |  |
| `--havok-threads` | flag | scripts/native_game_binding.py |  | `docs/BUILDING.md` |
| `--header` | flag | scripts/check_bike_observer.py | `Observer header; use a private old copy to demonstrate the original failure` |  |
| `--headless` | flag | scripts/run.py | `Run D3D12 offscreen without a Win32 window or DXGI swap chain (RSX_HEADLESS=1)` | `docs/OPERATIONS.md` |
| `--help` | flag | argparse (automatic option) | `show this help message and exit` | `docs/BUILDING.md` |
| `--historical-backend` | flag | scripts/check_rsx_texture_gpu.py |  |  |
| `--historical-discovery` | flag | scripts/check_spu_load_bias.py |  |  |
| `--historical-helper` | flag | scripts/check_spu_shufb_dispatch.py | `Actual old spu_helpers.h: values must pass but admission must fail` | `docs/VENDOR.md` |
| `--historical-lifter` | flag | scripts/check_spu_call_boundaries.py |  |  |
| `--historical-runtime` | flag | scripts/check_runtime_profile.py |  | `docs/OPERATIONS.md` |
| `--historical-source` | flag | scripts/check_rsx_perf_accounting.py |  | `docs/VENDOR.md` |
| `--historical-source-root` | flag | scripts/check_spu_native_owned.py |  |  |
| `--historical-surface` | flag | scripts/check_rsx_surface_fence.py |  |  |
| `--image` | flag | scripts/check_compressor_block.py |  | `docs/NATIVE_GAME.md` |
| `--images` | flag | scripts/spu/extract_ms1_named.py | `also place the wrapped PM ELF beside the class-A SPU ELFs` | `docs/BUILDING.md` |
| `--index` | flag | scripts/analysis/audit_ms1_asset_names.py |  | `docs/BUILDING.md` |
| `--iterations` | flag | scripts/check_spu_stage_probe.py |  | `docs/VENDOR.md` |
| `--job-capture-execution-pc` | flag | scripts/run.py | `Retain execution events matching a raw source or target SPU PC; repeat up to 32 times` | `docs/OPERATIONS.md` |
| `--job-capture-seconds` | flag | scripts/run.py | `Open capture for 0.05..5 seconds after the independently observed replay target` | `docs/OPERATIONS.md` |
| `--job-dump` | flag | scripts/run.py | `Diagnostic: SPU_JOB_DUMP of the runtime, a dump of jobs that enter ENTRY of image IMAGE (at most MAX jobs, 64 by default; EVERY n-th job) into DIR inside this worktree temp directory; slows SPU threads, do not time that run` | `docs/OPERATIONS.md` |
| `--job-wait` | flag | scripts/native_game_binding.py |  |  |
| `--jobmod-dispatch-log` | flag | scripts/run.py | `Diagnostic: log the first 16 and every 64th native job transfer a lift serves ([pm-jobmod] DISPATCH resolver=lift); slows SPU threads` | `docs/OPERATIONS.md` |
| `--jobmod-header-fnv` | flag | scripts/run.py | `Also identify staged job images by their declared C0DEC0DE span, ignoring load padding` | `docs/NATIVE_REWRITE_PLAYBOOK.md` |
| `--jobmods` | flag | scripts/spu/lift_coverage.py | `f'directory of jobmod_*.bin (default: {DEFAULT_JOBMODS})' (source expression)` | `docs/BUILDING.md` |
| `--jobs` | flag | scripts/check_pvs_kernel.py | `number of complete jobs (default: all)` | `docs/BUILDING.md` |
| `--json` | flag | scripts/analysis/camera_report.py | `write a list of results` | `docs/OPERATIONS.md` |
| `--keep` | flag | scripts/prune_latest_runs.py |  |  |
| `--keys-dir` | flag | scripts/project.py | `Private headers and optional keys.json` | `docs/BUILDING.md` |
| `--label` | flag | scripts/native_pad.py |  |  |
| `--launcher` | flag | scripts/check_ppu_fastmem_diet.py |  |  |
| `--legacy` | flag | scripts/analysis/loadtime_report.py | `Explicit conversion of old malformed kind labels; results remain historical` | `docs/research/RUNTIME.md` |
| `--level` | flag | scripts/bench_spu_call_path.py |  |  |
| `--lifted` | flag | scripts/check_native_bind_auto.py | `ppu directory of a generated tree (auto-detected if omitted with --lifted)` | `docs/NATIVE_GAME.md` |
| `--lifted-only` | flag | scripts/check_native_bind_auto.py | `with --lifted: skip part 2 (the not lifted fixture builds and the adapter mutants)` | `docs/NATIVE_GAME.md` |
| `--loadtime-trace` | flag | scripts/run.py | `Record bounded load-stage events in the owned run` | `docs/research/RUNTIME.md` |
| `--lto` | flag | scripts/project.py | `ThinLTO: every unit of the game executable and its runtime library compiles as bitcode; --jobs also bounds the codegen jobs of the link step (measurement build; default off)` | `docs/BUILDING.md` |
| `--main` | flag | scripts/check_no_dialogs.py |  |  |
| `--manifest` | flag | scripts/native_game_binding.py |  |  |
| `--mask` | flag | scripts/native_pad.py |  |  |
| `--menu-boot` | flag | scripts/native_game_binding.py |  |  |
| `--menu-replay` | flag | scripts/run.py | `Private observed-screen profile; normal PAD_FILE input, not a scene jump` | `docs/OPERATIONS.md` |
| `--menu-travel` | flag | scripts/run.py | `1: MS_MENU_TRAVEL=1: a direction that stays pressed goes on through the menus, and a new press at the end of a row goes on at its other end; needs a build with the native menu boot; 0: one step per press, and the rows end (default 0)` | `docs/OPERATIONS.md` |
| `--meta` | flag | scripts/spu/extract_ms1_named.py | `stable ids/names/identities (default: committed copy)` |  |
| `--min-free-commit-gib` | flag | scripts/run.py | `Host free-commit reserve, 1..12 GiB (default 12); records budget and preserves other guards` | `docs/OPERATIONS.md` |
| `--min-free-physical-gib` | flag | scripts/run.py | `Host free physical RAM reserve, 1..4 GiB (default 4); lower explicitly for concurrent host work` | `docs/OPERATIONS.md` |
| `--mode` | flag | scripts/native_pad.py |  |  |
| `--modes` | flag | scripts/check_spu_dma_fast.py | `modes of the fixture (its argument)` |  |
| `--module-lift` | flag | scripts/spu/lift_flash_codec_at_base.py | `original module lift spu_recomp.c (extern stub source)` | `docs/BUILDING.md` |
| `--modules` | flag | scripts/spu/lift_ms1_debug_dsp.py | `Comma-separated names of the modules that the dump holds (default: every module)` | `docs/BUILDING.md` |
| `--mutant` | flag | scripts/check_spu_float_fast.py | `Comma separated names: only these mutants, with no build of the forms` |  |
| `--mutants` | flag | scripts/check_fp_snapshot.py |  | `docs/OPERATIONS.md` |
| `--native-bind-auto` | flag | scripts/native_game_binding.py | `Bind the native renderer::Technique::BindAutoParams` | `docs/NATIVE_GAME.md` |
| `--native-compressor-block` | flag | scripts/project.py | `Build the native leaf of the mstream compressor block loop of SPU image 20 (default off)` | `docs/NATIVE_GAME.md` |
| `--native-depth` | flag | scripts/run.py | `Experimental native depth query; requires --depth-observer and a matching native-query build` | `docs/NATIVE_GAME.md` |
| `--native-job-wait` | flag | scripts/project.py | `Bind verified native cooperative dependency waits (default on)` |  |
| `--native-memory-copy` | flag | scripts/native_game_binding.py |  | `docs/BUILDING.md` |
| `--native-memory-copy-profile` | flag | scripts/run.py | `Count the native copies and the reference calls; the [native-memory-copy] line at exit reports both; requires --native-memory-copy 1` | `docs/OPERATIONS.md` |
| `--native-occluders` | flag | scripts/run.py | `Occluder stage of the visibility jobs in native code; requires a --native-visibility-batch build` | `docs/OPERATIONS.md` |
| `--native-owned-image` | flag | scripts/run.py | `Restrict native-owned jobs to one resident SPU image ID` | `docs/OPERATIONS.md` |
| `--native-owned-jobs` | flag | scripts/run.py | `Opt in to fingerprint-owned native jobs while retaining policy interpretation` | `docs/NATIVE_REWRITE_PLAYBOOK.md` |
| `--native-particle-collisions` | flag | scripts/project.py | `Build the verified standalone particle-box collision batch (default off)` | `docs/NATIVE_GAME.md` |
| `--native-particle-kernel` | flag | scripts/native_game_binding.py | `Bind the verified native particle command kernel of SPU image 213` | `docs/OPERATIONS.md` |
| `--native-particle-random` | flag | scripts/project.py | `Build the native random generator of SPU job image 213 (default off)` | `docs/OPERATIONS.md` |
| `--native-particle-thresholds` | flag | scripts/project.py | `Bind the verified particle scan (default off; runtime reference/shadow/native policy remains explicit)` | `docs/NATIVE_GAME.md` |
| `--native-pcm-cubic` | flag | scripts/project.py | `Bind verified PCM cubic DSP (default off; explicit runtime reference/shadow/native mode)` | `docs/NATIVE_GAME.md` |
| `--native-policy-pass` | flag | scripts/run.py | `Run the SPURS policy module compiled outside its kernel-home window while its loaded text equals the lifted image (SPU_NATIVE_POLICY_PASS=1, default off); changes task dispatch timing; requires --native-owned-jobs` | `docs/OPERATIONS.md` |
| `--native-pvs` | flag | scripts/native_game_binding.py | `Bind the native kernel of the PVS job main of SPU image 210` | `docs/OPERATIONS.md` |
| `--native-vehicle-batch` | flag | scripts/native_game_binding.py | `Bind the PPU vehicle batch process/wait hooks and SPU vehicle template capture` | `docs/NATIVE_GAME.md` |
| `--native-vehicle-update` | flag | scripts/native_game_binding.py | `Bind the verified vehicle update of SPU image 219` | `docs/OPERATIONS.md` |
| `--native-visibility` | flag | scripts/project.py | `Bind verified visibility prototype (default off; reference execution remains the runtime default)` | `docs/BUILDING.md` |
| `--native-visibility-batch` | flag | scripts/project.py | `Build the debug-US native visibility batch trial (default off)` | `docs/OPERATIONS.md` |
| `--native-world-transforms` | flag | scripts/project.py | `Bind verified native hierarchy work (default on; selected debug-US ELF only)` |  |
| `--no-broken` | flag | scripts/check_memory_owner.py | `skip the broken versions` |  |
| `--no-frame-mutants` | flag | scripts/check_rsx_res_scale.py | `skip the broken variants of the backend` |  |
| `--no-frame-time` | flag | scripts/project.py | `Bind the measured game step, race countdown and UI step` | `docs/BUILDING.md` |
| `--no-menu-boot` | flag | scripts/project.py | `Boot supported original targets directly to PLAY` | `docs/OPERATIONS.md` |
| `--no-mutants` | flag | scripts/check_no_dialogs.py | `run the audit and the fixture only` |  |
| `--no-native-compressor-block` | flag | scripts/project.py | `Build the native leaf of the mstream compressor block loop of SPU image 20 (default off)` |  |
| `--no-native-job-wait` | flag | scripts/project.py | `Bind verified native cooperative dependency waits (default on)` | `docs/BUILDING.md` |
| `--no-native-particle-collisions` | flag | scripts/project.py | `Build the verified standalone particle-box collision batch (default off)` |  |
| `--no-native-particle-kernel` | flag | scripts/project.py | `Build the verified native particle command kernel of SPU image 213 (default off)` |  |
| `--no-native-particle-random` | flag | scripts/project.py | `Build the native random generator of SPU job image 213 (default off)` |  |
| `--no-native-particle-thresholds` | flag | scripts/project.py | `Bind the verified particle scan (default off; runtime reference/shadow/native policy remains explicit)` |  |
| `--no-native-pcm-cubic` | flag | scripts/project.py | `Bind verified PCM cubic DSP (default off; explicit runtime reference/shadow/native mode)` |  |
| `--no-native-pvs` | flag | scripts/project.py | `Build the native kernel of the PVS job main of SPU image 210 (default off)` |  |
| `--no-native-vehicle-update` | flag | scripts/project.py | `Build the verified native vehicle update kernel of SPU image 219 (default off)` |  |
| `--no-native-visibility` | flag | scripts/project.py | `Bind verified visibility prototype (default off; reference execution remains the runtime default)` | `docs/BUILDING.md` |
| `--no-native-world-transforms` | flag | scripts/project.py | `Bind verified native hierarchy work (default on; selected debug-US ELF only)` | `docs/BUILDING.md` |
| `--no-patches` | flag | scripts/project.py | `PPU stage: lift the ELF words as they are. Default: apply scripts/analysis/patches/<ELF stem>.json when that table exists` | `docs/BUILDING.md` |
| `--no-scope` | flag | scripts/bench_spu_call_path.py | `do not hold the SIMD scope around the timing loops` |  |
| `--no-spu-float-fast` | flag | scripts/project.py | `0 for the SPU_FLOAT_FAST build switch: the float helpers fa, fs, fm, fma, fms and fnms keep the path before the fast forms inside a float scope, for a comparison build (default: x86 fast forms)` | `docs/BUILDING.md` |
| `--no-spu-simd` | flag | scripts/project.py | `0 for the SPU_SIMD build switch: scalar bodies of rotqby, rotqbyi, cwd, cwx, fm, shufb and the local store quadword swap, for a comparison build (default: x86 SIMD forms)` | `docs/BUILDING.md` |
| `--observe` | flag | scripts/check_spurs_scheduler.py | `Run actual lifecycle/admission observations` | `docs/VENDOR.md` |
| `--observer-mutants` | flag | scripts/check_spurs_scheduler.py | `Reject specific observer faults (requires --observe)` | `docs/VENDOR.md` |
| `--only` | flag | scripts/check_lock_wait.py | `comma list of the variant and mutant labels to run (for example on-hooks,mutant-ticket-no-recheck); default: all` | `docs/VENDOR.md` |
| `--optimize` | flag | scripts/project.py | `Enable native O1 optimization with symbols and assertions retained` | `docs/BUILDING.md` |
| `--optimize-guest` | flag | scripts/project.py | `Use checked O2/automatic inlining for the lifted guest units; requires --optimize` | `docs/BUILDING.md` |
| `--optimize-native-game` | flag | scripts/project.py | `Use checked O2/automatic inlining for the native game sources of src/motorstorm; requires --optimize` | `docs/BUILDING.md` |
| `--optimize-renderer` | flag | scripts/check_rsx_texture_gpu.py | `Use checked O2 and automatic inlining for actual backend/layout` | `docs/BUILDING.md` |
| `--optimize-runtime` | flag | scripts/project.py | `Use checked O2/automatic inlining for the whole ps3recomp runtime; requires --optimize` | `docs/BUILDING.md` |
| `--original-intro` | flag | scripts/run.py | `Use original language/video startup for reference diagnostics` | `docs/OPERATIONS.md` |
| `--out` | flag | scripts/analysis/debug_elf_functions.py |  | `docs/BUILDING.md` |
| `--out-dir` | flag | scripts/analysis/audit_ms1_asset_names.py |  | `docs/BUILDING.md` |
| `--output` | flag | scripts/analyze_native_stacks.py |  | `docs/VENDOR.md` |
| `--packet` | flag | scripts/analyze_native_stacks.py |  |  |
| `--pads` | flag | scripts/bench_spu_call_path.py | `comma-separated pad sizes in bytes before spu_drain_call; the two builds are measured at each pad` |  |
| `--parallel` | flag | scripts/check_pvs_kernel.py |  |  |
| `--particle-collisions` | flag | scripts/native_game_binding.py | `Bind the verified particle-box collision loop of SPU image 213` |  |
| `--particle-random` | flag | scripts/native_game_binding.py | `Bind the verified particle random generator of SPU image 213` |  |
| `--pc-options` | flag | scripts/run.py | `1: SETTINGS in the main menu of the game in place of SETUP, and QUIT GAME; pc_options.txt in the userdata folder keeps the choices, and --vsync 0\|1 and --fps-limit N win over them (default 0)` | `docs/OPERATIONS.md` |
| `--pcm-cubic` | flag | scripts/native_game_binding.py |  |  |
| `--pdb-sha` | flag | scripts/analyze_native_stacks.py |  |  |
| `--pgo-generate` | flag | scripts/project.py | `Profile-guided optimization, generate step: instrument the build; the run writes raw profiles into DIR (default off)` | `docs/BUILDING.md` |
| `--pgo-use` | flag | scripts/project.py | `Profile-guided optimization, use step: optimize with DIR/default.profdata, the llvm-profdata merge of the raw profiles of a --pgo-generate run (default off)` | `docs/BUILDING.md` |
| `--pm-native-services` | flag | scripts/run.py | `Run the job manager services native jobs call (registered in src/motorstorm/spu_pm_services.cpp) compiled while their LS text is pristine; requires --native-owned-jobs` | `docs/OPERATIONS.md` |
| `--pm-svc-verify` | flag | scripts/run.py | `Run each native job manager service call interpreted, then replay the compiled call on a private context and log a line at each mismatch (SPU_PM_SVC_VERIFY=1, default off); needs --pm-native-services` | `docs/OPERATIONS.md` |
| `--polls` | flag | scripts/native_pad.py |  |  |
| `--ppu-fastmem3` | flag | scripts/project.py | `1: PPU fast memory step 3, inline read accessors and alias answer of the gate (default); 0: the path before that step, for a comparison build` | `docs/BUILDING.md` |
| `--pr-head` | flag | scripts/check_rsx_vertex_continuation.py |  |  |
| `--prefix` | flag | scripts/spu/lift_flash_codec_at_base.py |  | `docs/BUILDING.md` |
| `--preset` | flag | scripts/launch_preset.py |  | `docs/BUILDING.md` |
| `--production-only` | flag | scripts/check_spu_lane_trace.py | `Skip the source mutants` |  |
| `--production-source` | flag | scripts/check_spu_fingerprint_cache.py |  |  |
| `--profile-cpu-surfaces` | flag | scripts/run.py | `Existing per-request CPU surface read queue, match, copy and fence diagnostics; adds timing and logging overhead` | `docs/OPERATIONS.md` |
| `--profile-flip` | flag | scripts/run.py | `Record flip wait, vblank and guest delivery latency in groups of 64 waits` | `docs/OPERATIONS.md` |
| `--profile-job-waits` | flag | scripts/run.py | `Record completed native marker waits with owner, caller, threshold and QPC timing; requires selected build support` | `docs/OPERATIONS.md` |
| `--profile-ppu-waits` | flag | scripts/run.py | `Record the wall time of guest waits ([PPU_WAIT_PROFILE] lines: cond, semaphore, mutex, event queue, event flag)` | `docs/OPERATIONS.md` |
| `--profile-renderer` | flag | scripts/run.py | `CPU renderer phases and per-batch GPU timestamps, without broad asset/Havok probes` | `docs/OPERATIONS.md` |
| `--profile-renderer-draws` | flag | scripts/run.py | `Add per-draw GPU timestamps to --profile-renderer; adds timing overhead` | `docs/OPERATIONS.md` |
| `--profile-textures` | flag | scripts/run.py | `Existing aggregate DX12 texture phases and cache outcomes; adds timing overhead` | `docs/OPERATIONS.md` |
| `--prompt-flip` | flag | scripts/run.py | `Deliver the drained frame completion at take and wake its guest waiter at the original refresh limit` | `docs/OPERATIONS.md` |
| `--ps3recomp-dir` | flag | scripts/project.py | `Selected toolkit source (default: curated vendor runtime)` | `docs/BUILDING.md` |
| `--put-kick` | flag | scripts/run.py | `Wake the FIFO walker when the title submits a frame (GCM_PUT_KICK=1); requires a build with --frame-time` | `docs/OPERATIONS.md` |
| `--queue-call-observation` | flag | scripts/native_game_binding.py | `Observe verified queue reset/init/publication calls` |  |
| `--quick` | flag | scripts/check_spu_csflt.py | `main run: the four scales 0, 5, 155 and 255 at WIDTH in every environment, and fewer random inputs (WIDTH 32 is the complete sweep at each scale)` | `docs/VENDOR.md` |
| `--ra-tool` | flag | scripts/analysis/audit_ms1_asset_names.py |  | `docs/BUILDING.md` |
| `--raw` | flag | scripts/spu/lift_coverage.py | `no tree marks: only the disassembly` |  |
| `--ref` | flag | scripts/bench_spu_call_path.py | `measure the runtime sources of this Git revision (default: the worktree)` |  |
| `--reference` | flag | scripts/native_pad.py |  |  |
| `--register` | flag | scripts/spu/lift_ms1_jobmods.py |  |  |
| `--register-fn` | flag | scripts/spu/lift_ms1_jobmods.py |  |  |
| `--release-crt` | flag | scripts/project.py | `Link the release CRT in the Debug build (measurement build; default off)` | `docs/BUILDING.md` |
| `--replay` | flag | scripts/check_native_world_properties.py | `replay a minimized WORLD_FOREST_V1 input; mutation controls omitted` | `docs/NATIVE_WORLD_PROPERTIES.md` |
| `--replay-observe-seconds` | flag | scripts/run.py | `Observe after the gated replay target (default 5; overall --seconds guard still applies)` | `docs/OPERATIONS.md` |
| `--replay-screen-stride` | flag | scripts/run.py | `Renderer batches between screen observations during menu replay (default 120)` | `docs/OPERATIONS.md` |
| `--replay-ticket` | flag | scripts/run.py | `MS_REPLAY_TICKET=N: the ticket page of the festival starts on ticket N (1..21, as printed on the ticket; names in docs/OPERATIONS.md) and opens it for this run; the festival then writes no result and no save (default: off)` | `docs/OPERATIONS.md` |
| `--repo` | flag | scripts/prune_latest_runs.py |  | `docs/RUN_RETENTION.md` |
| `--reps` | flag | scripts/bench_spu_call_path.py | `'repetitions of each build (default %d)' % REPS (source expression)` |  |
| `--require-lift-manifest` | flag | scripts/project.py | `Stop if a PPU or SPU tree has no lift.json, even with --allow-stale-lift. Default: warn and continue` | `docs/BUILDING.md` |
| `--require-simd-code` | flag | scripts/check_spu_shufb_dispatch.py | `Require an SSSE3 host and actual pshufb emission` |  |
| `--rider-lean-time` | flag | scripts/run.py | `1: MS_RIDER_LEAN_TIME=1 lets the rider lean at the speed of the console at each frame rate; 0: one step per frame, as in the game (default 0)` | `docs/OPERATIONS.md` |
| `--roi` | flag | scripts/native_pad.py | `x,y,width,height of observed text` |  |
| `--rounds` | flag | scripts/check_ppu_vmx_float.py |  |  |
| `--rsx-switch` | flag | scripts/run.py | `Set one RSX_* switch of the runtime (repeatable); the launch record names each switch` | `docs/OPERATIONS.md` |
| `--run` | flag | scripts/native_pad.py |  |  |
| `--runs` | flag | scripts/check_spu_dma_fast.py | `comma list of run names` |  |
| `--runtime` | flag | scripts/check_fp_snapshot.py |  |  |
| `--samplers` | flag | scripts/check_rsx_draw_profile.py |  |  |
| `--screen-mud` | flag | scripts/run.py | `1: the mud and dust on the camera lens take 30 steps per second, as on the console (default 1); 0: MS_SCREEN_MUD=0 gives them one step per frame, so they go away sooner at a higher frame rate; needs a build with the native frame time` | `docs/OPERATIONS.md` |
| `--sdk` | flag | scripts/check_spu_interp_count.py |  |  |
| `--seconds` | flag | scripts/run.py |  | `docs/OPERATIONS.md` |
| `--seed` | flag | scripts/check_native_world_properties.py |  | `docs/NATIVE_WORLD_PROPERTIES.md` |
| `--seeds` | flag | scripts/check_spu_host_diet.py | `'seeds of the oracle (default %s)' % SEEDS (source expression)` |  |
| `--self-test` | flag | scripts/check_pvs_kernel_binding.py | `audit the identity windows and stop` | `docs/REPOSITORY.md` |
| `--selftest` | flag | scripts/check_ppu_lift_coverage.py | `plant the defects on a fixture ELF and check that the check finds them` | `docs/research/HAVOK_STEP.md` |
| `--skip-actual` | flag | scripts/check_ppu_fastmem3.py | `no build of the texts without a mutant` |  |
| `--skip-mutants` | flag | scripts/check_rsx_draw_merge.py |  |  |
| `--source` | flag | scripts/check_rsx_clip.py |  |  |
| `--source-root` | flag | scripts/check_lock_wait.py | `read each production file below this directory when it exists there` | `docs/VENDOR.md` |
| `--speed` | flag | scripts/analysis/camera_report.py | `least speed of the vehicle in metres per second (default 12)` | `docs/OPERATIONS.md` |
| `--spu-dma-fast` | flag | scripts/run.py | `Run plain SPU MFC PUT and GET transfers on the short host path mfc_submit_fast (SPU_DMA_FAST=1, default off)` | `docs/VENDOR.md` |
| `--spu-fingerprint-cache` | flag | scripts/run.py | `1: SPU_FINGERPRINT_CACHE=1 enables the per-thread exact-byte cache for SPU workload fingerprints; 0: default off` | `docs/OPERATIONS.md` |
| `--spu-generated` | flag | scripts/native_game_binding.py | `Second generated tree that holds the lifted SPU images` |  |
| `--spu-getllar-wait` | flag | scripts/run.py | `1: an SPU task can wait after 1024 repeat reads at one address with the same first 16 bytes, the default; 0: SPU_GETLLAR_WAIT=0 keeps the busy loop` | `docs/VENDOR.md` |
| `--spu-inplace-merge` | flag | scripts/run.py | `Opt-in scheduling experiment for image 211: skip unchanged 16-byte chunks on learned write-backs (default 0). Allocation reuse and competing writes within a changed chunk remain unsafe.` | `docs/OPERATIONS.md` |
| `--spu-interp-pc-hist` | flag | scripts/run.py | `Histogram of the interpreted guest pcs per thread: [spu-pchist] lines; adds one count per interpreter step` | `docs/OPERATIONS.md` |
| `--spu-interp-pc-hist-write` | flag | scripts/run.py | `Seconds between two [spu-pchist] table writes during the run; needs --spu-interp-pc-hist` | `docs/OPERATIONS.md` |
| `--spu-interp-stats` | flag | scripts/run.py | `Lane interpreter and lifted-dispatch time statistics: [SPUINTERP] and [lanetime] lines once per second and thread` | `docs/research/RIDE_FRAME_BUDGET.md` |
| `--spu-lockline-wait` | flag | scripts/run.py | `1: a host thread that waits for the SPU lock-line lock or for a cellSync mutex parks on WaitOnAddress after its spin budget, the default; 0: SPU_LOCKLINE_WAIT=0 keeps the spin and yield` | `docs/VENDOR.md` |
| `--spu-pm-home-pass` | flag | scripts/run.py | `Run the SPURS policy module home window and its interrupt glue as lifted code while the loaded text equals the lifted image (SPU_PM_HOME_PASS=1, default off); requires --native-owned-jobs` | `docs/VENDOR.md` |
| `--spu-staged-miss-dir` | flag | scripts/run.py | `Diagnostic: SPU_STAGED_MISS_DIR of the runtime, the directory of the local store dumps that a stage probe miss writes (at most 4 per process); DIR is under this worktree temp directory` | `docs/OPERATIONS.md` |
| `--spu-task-pool` | flag | scripts/run.py | `Run async SPU tasks on reused host threads instead of a new thread per task (default 0)` | `docs/OPERATIONS.md` |
| `--spurs-kernel-notify` | flag | scripts/run.py | `Wake the SPURS coordinator when the game publishes job demand, instead of its periodic poll (default 0)` | `docs/OPERATIONS.md` |
| `--spurs-lanes` | flag | scripts/run.py | `Lane count for each SPURS instance that requests more than one lane, in place of the count of the game; 0 keeps the count of the game (default 0)` | `docs/OPERATIONS.md` |
| `--spurs-marker-wake` | flag | scripts/run.py | `End a marker wait of the game when a job list commits, in place of its 100 us timer step: 1 at each commit of a line of the waited job list, 2 only when the commit completes the waited marker (default 0)` | `docs/OPERATIONS.md` |
| `--spurs-wait-priority` | flag | scripts/run.py | `Give a free SPU lane first to the workload of the job list that a marker wait of the game needs (default 0)` | `docs/OPERATIONS.md` |
| `--stage` | flag | scripts/project.py |  | `docs/BUILDING.md` |
| `--stamp-existing` | flag | scripts/project.py | `Lift into temp/ and compare with the existing tree; when every file is equal, write the lift.json of this lifter into the existing tree (a tree from before the manifest)` | `docs/BUILDING.md` |
| `--steps` | flag | scripts/bench_spu_call_path.py | `measure one variant for each step of the path` |  |
| `--strict-nan` | flag | scripts/check_ppu_vmx_float.py | `fail the -O1 SSE2 build on NaN-choice lanes too` | `docs/VENDOR.md` |
| `--submit-draws` | flag | scripts/run.py | `Submit the batch at the first draw boundary holding this many draws (0 = off, the default; otherwise 16 up to the build draw-record capacity)` | `docs/OPERATIONS.md` |
| `--surface-prefetch` | flag | scripts/run.py | `Copy the race feedback surfaces (deformation 01A80500, 1280x720 00A80500, exposure 02A30480) ahead of coherent CPU reads (default 0: copy on read)` | `docs/OPERATIONS.md` |
| `--syntax` | flag | scripts/check_native_atomic_observer.py | `Also compile the full production SPU translation unit` | `docs/VENDOR.md` |
| `--target-cores` | flag | scripts/run.py | `Physical cores with their SMT siblings for --target-profile deck (default 4)` | `docs/OPERATIONS.md` |
| `--target-cpu-scale` | flag | scripts/run.py | `How many game threads of the target make one host thread, for the job CPU cap of --target-profile deck (default 2.0)` | `docs/OPERATIONS.md` |
| `--target-memory-gib` | flag | scripts/run.py | `Commit limit of the game in GiB for --target-profile deck (default 8)` | `docs/OPERATIONS.md` |
| `--target-profile` | flag | scripts/run.py | `Run the game inside a hardware budget: deck = 4 cores with 8 threads at about half the host clock per thread and 8 GiB of memory; none (default) applies no limit` | `docs/OPERATIONS.md` |
| `--texture-cache-mib` | flag | scripts/run.py | `Default+upload allocation target, 0..4096 MiB; live batch pins may exceed it` | `docs/OPERATIONS.md` |
| `--texture-mips` | flag | scripts/run.py | `Upload the guest mip chain below level 0 for 2D/cube textures (default 0: level 0 only)` | `docs/OPERATIONS.md` |
| `--texture-retention` | flag | scripts/run.py | `Explicit reference or bounded persistent DX12 texture cache` | `docs/OPERATIONS.md` |
| `--texture-watch` | flag | scripts/run.py | `With --texture-retention 1: skip re-hashing held textures whose guest pages are unwritten since the last hash (guest write watch); verify also hashes every skip and reports misses, with strict OS-write checks (default 0: hash every held ...` | `docs/OPERATIONS.md` |
| `--time` | flag | scripts/check_native_bind_auto.py | `also run the timing mode (implies --lifted)` | `docs/NATIVE_GAME.md` |
| `--timeout` | flag | scripts/quiet_run.py | `seconds until a blocked command ends (exit 124); 0 for no limit` | `docs/BUILDING.md` |
| `--title` | flag | scripts/run.py | `Base of the game window title: names the run and what it tests (default ps3recomp)` | `docs/OPERATIONS.md` |
| `--toc` | flag | scripts/check_ppu_jumptables.py | `TOC candidates in place of the ones collected from the ELF` |  |
| `--top` | flag | scripts/analysis/loadtime_report.py |  | `docs/NATIVE_REWRITE_PLAYBOOK.md` |
| `--trace-task-image` | flag | scripts/run.py | `Restrict the lifecycle trace to a registered image ID` | `docs/OPERATIONS.md` |
| `--trace-task-lifecycle` | flag | scripts/run.py | `Opt-in task exit/return trace, 1..4096 events per runtime component` | `docs/OPERATIONS.md` |
| `--trace-video` | flag | scripts/run.py | `Video/FS/semaphore observations; adds observer overhead` | `docs/OPERATIONS.md` |
| `--tree` | flag | scripts/check_ppu_jumptables.py | `directory of the lifted PPU units (default: <generated>/ppu)` | `docs/BUILDING.md` |
| `--trees` | flag | scripts/spu/lift_ms1_debug_dsp.py | `Comma-separated target-specific output trees` | `docs/BUILDING.md` |
| `--vehicle-batch` | flag | scripts/run.py | `Vehicle batch shadow verification mode: 0 off (default), verify runs native vehicle kernel on host and compares 0x1E20-byte state after SPU wait; requires matching --native-vehicle-batch build` | `docs/NATIVE_GAME.md` |
| `--vehicle-step-log` | flag | scripts/native_game_binding.py | `Bind the vehicle step rate observers of the [vstep] log` | `docs/BUILDING.md` |
| `--vehicle-substep-uncap` | flag | scripts/run.py | `1: MS_VEHICLE_SUBSTEP_UNCAP=1 stores +inf in GOT 0xE915B0 so vehicle sub-steps are not capped at 8 below 30 FPS; 0 keeps the cap (default unset)` | `docs/OPERATIONS.md` |
| `--vehicle-substeps` | flag | scripts/run.py | `all: the console count (8) at each step time up to 1/30 s, so the vehicles get the forces of the console at each frame rate; use it with MS_STEP_SMOOTH=1. 8: MS_VEHICLE_SUBSTEPS=8 selects the count of the vehicle sub-steps of the console...` | `docs/OPERATIONS.md` |
| `--vendor` | flag | scripts/check_deform_cpu_buffer.py | `folder of the runtime source` |  |
| `--verbose` | flag | scripts/check_rsx_post_aa.py | `print the errors at the edges` |  |
| `--vertex-cache` | flag | scripts/run.py | `Reuse converted indexed vertex uploads whose index and vertex guest pages are unwritten since conversion (guest write watch); verify also converts 1 in 512 hits again and reports differences (default 0: convert every draw)` | `docs/OPERATIONS.md` |
| `--video-dir` | flag | scripts/check_rsx_surface_layout.py |  |  |
| `--visibility` | flag | scripts/native_game_binding.py |  |  |
| `--visibility-batch` | flag | scripts/native_game_binding.py |  |  |
| `--vsync` | flag | scripts/run.py | `Host D3D12 Present sync: 1 waits for vertical blank (default); 0 disables vsync and enables tearing when supported` | `docs/OPERATIONS.md` |
| `--warp` | flag | scripts/check_rsx_headless.py | `Use the D3D12 WARP software adapter (default on Windows).` | `docs/VENDOR.md` |
| `--warp-only` | flag | scripts/check_rsx_depth_admission.py |  |  |
| `--watch-compare` | flag | scripts/run.py | `With --texture-watch or --vertex-cache: a guest page that faults this many times within two seconds stays writable and is compared with a copy (PS3RECOMP_VM_WATCH_COMPARE; 0 = off, the default; 8 is the tested value)` | `docs/OPERATIONS.md` |
| `--width` | flag | scripts/check_spu_csflt.py | `width of the exhaustive sweeps: every magnitude below 2^width (default 32, every int32 value; without --quick the complete sweep runs at the scales 155 and 255)` | `docs/VENDOR.md` |
| `--window` | flag | scripts/analysis/camera_report.py | `seconds of the host clock since the first line` | `docs/CPU_SURFACE_REPORT.md` |
| `--window-state` | flag | scripts/run.py | `Window state of the run: shown keeps the window visible and active (default); minimized minimizes the ready window without activation; the D3D12 backend still needs a window` | `docs/OPERATIONS.md` |
| `--without-world-transforms` | flag | scripts/native_game_binding.py |  |  |
| `--wreckreation` | flag | scripts/run.py | `1: WRECKREATION in the main menu of the game, a race of the own choice against the AI; wreckreation.txt in the userdata folder keeps the choices` | `docs/OPERATIONS.md` |
| `--write-expected` | flag | scripts/check_native_bind_auto.py | `with --lifted: write the native digests of the lifted fixture to the expected file` | `docs/NATIVE_GAME.md` |

## Runtime environment switches

Environment names read in the C, C++ and Objective-C source of `src/` and
`vendor/ps3recomp/`, in the scanned file types `.c`, `.h`, `.cpp`, `.hpp`, `.inl`, `.inc`, `.m`, `.mm`.
`getenv`, `GetEnvironmentVariable`, the wrapper functions and macros that hand their
own name parameter to a read, such as `rsx_env_once`, `startup_option`, `option` and
`flag`, and the names held by a `const char*` constant or a name array that such a
read consumes. A row gives the earliest read of the name in its file.

| Name | Kind | First read | Help | First mention |
|---|---|---|---|---|
| `A2O_DBG` | env | vendor/ps3recomp/libs/video/cellGcmSys.c |  |  |
| `A2O_FAILDBG` | env | vendor/ps3recomp/libs/video/cellGcmSys.c |  |  |
| `ADEC_WHO` | env | vendor/ps3recomp/libs/codec/cellAdec.c |  |  |
| `ALLOCPROBE` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `AUDIO_MUTE` | env | vendor/ps3recomp/libs/audio/cellAudio.c |  |  |
| `AUDIO_OUTPUT` | env | vendor/ps3recomp/libs/audio/cellAudio.c |  | `docs/OPERATIONS.md` |
| `AUDIO_PEAK` | env | vendor/ps3recomp/libs/audio/cellAudio.c |  |  |
| `AUDIO_RATE` | env | vendor/ps3recomp/libs/audio/cellAudio.c |  |  |
| `AUDIO_WAV` | env | vendor/ps3recomp/libs/audio/cellAudio.c |  |  |
| `BCTRL_RING` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `BLENDDBG` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `CAP_BIKE_ARM_FILE` | env | src/diagnostics/bike_capture.h |  | `docs/OPERATIONS.md` |
| `CAP_BIKE_DIR` | env | src/diagnostics/bike_capture.h |  |  |
| `CAP_HAVOK_DIR` | env | src/diagnostics/havok_capture.h |  |  |
| `CELLMARK_BLINKDBG` | env | vendor/ps3recomp/libs/video/cellGcmSys.c |  |  |
| `CELLMARK_DUMP` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `CELLMARK_DUMP_DIR` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `CELLMARK_DUMP_EVERY` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `CELLMARK_DUMP_MINDRAWS` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `CELLMARK_DUMP_SKIP` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `CELLMARK_HOLD` | env | vendor/ps3recomp/libs/system/sysPrxForUser.c |  |  |
| `CELLMARK_IGPU` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `CLEAR_RGB` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `CMASK_FORCE` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `CUBEDBG` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `CUBEKEYDBG` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `CULL_FLIP` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `CULL_OFF` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `CWENTRY` | env | vendor/ps3recomp/runtime/syscalls/sys_cond.c |  |  |
| `D3D12_DBG` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  | `docs/OPERATIONS.md` |
| `D3D12_IQ` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `DBG_CENTER` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `DBG_LOCK` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `DBG_ZOOM` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `DEPTH_OFF` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `DRAWARGS` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `DRAW_KEEP_BLEND` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `DRAW_KEEP_NOCLEAR` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `DRAW_KEEP_TEX` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `DRAW_LAST_TEX` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `DRAW_LIMIT` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `DRAW_SKIP_TEX` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `EMPTYTEX` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `FLIP_DBG` | env | vendor/ps3recomp/libs/video/cellGcmSys.c |  |  |
| `FLIP_LAT` | env | vendor/ps3recomp/libs/video/cellGcmSys.c |  | `docs/VENDOR.md` |
| `FLOW_FORCE_RTCFG` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `FLOW_FSDBG` | env | vendor/ps3recomp/runtime/syscalls/sys_fs.c |  | `docs/OPERATIONS.md` |
| `FLOW_LOCKOK` | env | vendor/ps3recomp/libs/system/sysPrxForUser.c |  |  |
| `FLOW_PSSGTRACE` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `FLOW_SPURSKERNEL` | env | vendor/ps3recomp/runtime/ppu/ppu_hle.cpp |  |  |
| `FLOW_TITLEFIX` | env | vendor/ps3recomp/runtime/syscalls/sys_fs.c |  |  |
| `FLOW_TITLEOPEN` | env | vendor/ps3recomp/runtime/syscalls/sys_fs.c |  |  |
| `FPK_DBG` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `FPS_STATS` | env | vendor/ps3recomp/libs/video/rsx_fps_stats.c |  |  |
| `FPS_STATS_CSV` | env | vendor/ps3recomp/libs/video/rsx_fps_stats.c |  |  |
| `FP_DUMP` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `FP_FORCE` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `FP_KDBG` | env | vendor/ps3recomp/libs/video/rsx_fp_decompiler.c |  |  |
| `FP_KILL` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `FP_LIST` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `FP_OFF` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `FP_ONE` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `FP_PICK` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  | `docs/NATIVE_WORKFLOW.md` |
| `FRAME_BUDGET` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `FS_CALLER` | env | vendor/ps3recomp/runtime/ppu/ppu_fs.cpp |  |  |
| `FS_FSTAT_CAP` | env | vendor/ps3recomp/runtime/ppu/ppu_fs.cpp |  | `docs/VENDOR.md` |
| `FS_FSTAT_CAP_PATH` | env | vendor/ps3recomp/runtime/ppu/ppu_fs.cpp |  |  |
| `FS_READ_ALL` | env | vendor/ps3recomp/runtime/ppu/ppu_fs.cpp |  | `docs/research/GRAPHICS_AUDIO.md` |
| `FS_READ_PATH` | env | vendor/ps3recomp/runtime/ppu/ppu_fs.cpp |  |  |
| `FS_STACK` | env | vendor/ps3recomp/runtime/ppu/ppu_fs.cpp |  |  |
| `FS_ZERO_FILE` | env | vendor/ps3recomp/runtime/ppu/ppu_fs.cpp |  |  |
| `GCM2D_DBG` | env | vendor/ps3recomp/libs/video/cellGcmSys.c |  |  |
| `GCM2D_TRACE` | env | vendor/ps3recomp/libs/video/cellGcmSys.c |  |  |
| `GCM_COMPOSITE_ROT` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `GCM_COMPOSITE_RT` | env | vendor/ps3recomp/libs/video/cellGcmSys.c |  | `docs/OPERATIONS.md` |
| `GCM_CTXDBG` | env | vendor/ps3recomp/libs/video/cellGcmSys.c |  |  |
| `GCM_DEFAULT_CTX_REPOINT` | env | vendor/ps3recomp/libs/video/cellGcmSys.c |  |  |
| `GCM_DRAINDBG` | env | vendor/ps3recomp/libs/video/cellGcmSys.c |  |  |
| `GCM_FIFO_KICK` | env | vendor/ps3recomp/libs/video/cellGcmSys.c |  |  |
| `GCM_FIFO_SNAP` | env | vendor/ps3recomp/libs/video/cellGcmSys.c |  |  |
| `GCM_FLIPCB_ONTICK` | env | vendor/ps3recomp/libs/video/cellGcmSys.c |  |  |
| `GCM_FLIPCOUNT` | env | vendor/ps3recomp/libs/video/cellGcmSys.c |  |  |
| `GCM_FLIP_BT` | env | vendor/ps3recomp/libs/video/cellGcmSys.c |  |  |
| `GCM_FLIP_LIMIT_FPS` | env | src/pc_options.cpp |  | `docs/OPERATIONS.md` |
| `GCM_FLIP_LIMIT_GRID` | env | src/main.cpp |  | `docs/OPERATIONS.md` |
| `GCM_FLIP_MIN_INTERVAL_US` | env | vendor/ps3recomp/libs/video/cellGcmSys.c |  | `docs/OPERATIONS.md` |
| `GCM_FLIP_NEEDS_FIFO` | env | vendor/ps3recomp/libs/video/cellGcmSys.c |  |  |
| `GCM_GET_EQ_PUT` | env | vendor/ps3recomp/libs/video/cellGcmSys.c |  |  |
| `GCM_GUEST_FB` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  | `docs/OPERATIONS.md` |
| `GCM_OBJDBG` | env | vendor/ps3recomp/libs/video/cellGcmSys.c |  |  |
| `GCM_PUMP_DBG` | env | vendor/ps3recomp/libs/video/cellGcmSys.c |  |  |
| `GCM_PUT_KICK` | env | vendor/ps3recomp/libs/video/cellGcmSys.c |  | `docs/OPERATIONS.md` |
| `GCM_RATE` | env | vendor/ps3recomp/libs/video/cellGcmSys.c |  |  |
| `GCM_RECDBG` | env | vendor/ps3recomp/libs/video/cellGcmSys.c |  |  |
| `GCM_REFLOG` | env | vendor/ps3recomp/libs/video/cellGcmSys.c |  |  |
| `GCM_REFPOLL` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `GCM_REFPUB` | env | vendor/ps3recomp/libs/video/cellGcmSys.c |  |  |
| `GCM_SCANREF` | env | vendor/ps3recomp/libs/video/cellGcmSys.c |  |  |
| `GCM_SEMA_ACQUIRE` | env | vendor/ps3recomp/libs/video/cellGcmSys.c |  |  |
| `GCM_SUBCH1_2D` | env | vendor/ps3recomp/libs/video/cellGcmSys.c |  |  |
| `GCM_SUBCH7` | env | vendor/ps3recomp/libs/video/cellGcmSys.c |  |  |
| `GCM_SUBCH_GATE` | env | vendor/ps3recomp/libs/video/cellGcmSys.c |  |  |
| `GCM_VAL_WATCH` | env | vendor/ps3recomp/libs/video/cellGcmSys.c |  |  |
| `GUEST_THROTTLE_US` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `HLE_BT_EVERY` | env | vendor/ps3recomp/runtime/ppu/ppu_hle.cpp |  | `docs/VENDOR.md` |
| `IDXDBG` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `IDX_DBG` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  | `docs/VENDOR.md` |
| `LBP_HLE_JOBDONE` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  |  |
| `LBP_NO_TASKSET` | env | vendor/ps3recomp/runtime/spu/spu_workload.c |  |  |
| `LBP_NO_TASKSET_LS` | env | vendor/ps3recomp/runtime/spu/spu_workload.c |  |  |
| `LBP_PERSIST_LS` | env | vendor/ps3recomp/runtime/spu/spu_workload.c |  |  |
| `LBP_POLICY_CTX` | env | vendor/ps3recomp/runtime/spu/spu_workload.c |  |  |
| `LBP_REAL_POLICY` | env | vendor/ps3recomp/runtime/spu/spu_workload.c |  |  |
| `LBP_SKIP_NULL_DMA` | env | vendor/ps3recomp/runtime/spu/spu_dma.h |  |  |
| `LBP_SPU_SERIAL` | env | vendor/ps3recomp/runtime/spu/spu_workload.c |  |  |
| `LBP_SYNC_ACK` | env | vendor/ps3recomp/runtime/spu/spu_workload.c |  |  |
| `LBP_TASK_DELAY` | env | vendor/ps3recomp/runtime/spu/spu_workload.c |  |  |
| `LBP_WS_DRAIN` | env | vendor/ps3recomp/runtime/spu/spu_workload.c |  | `docs/VENDOR.md` |
| `LD_ALIAS_DBG` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `LD_BLIT_DUMP` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `LD_CLEAR_TEST` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `LD_DRAW_DUMP` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `LD_DRAW_DUMP_EVERY` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `LD_FBDBG` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `LD_FORCE_A1_OPAQUE` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `LD_FORCE_COL0` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `LD_FORCE_GREEN` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `LD_FORCE_VA` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `LD_FRAME_DUMP` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `LD_FRAME_DUMP_EVERY` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `LD_FRAME_DUMP_FROM` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `LD_HLSL_DUMP` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `LD_NO_DEPTH` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `LD_PLANE_DUMP` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `LD_PRESENT_DBG` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `LD_PS1_BUF0` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `LD_PSO_DBG` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `LD_RECORD` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `LD_SKIP_PSO` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `LD_SKIP_SAMPLING` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `LD_SURF_DUMP` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `LD_SURF_DUMP_FRAME` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `LD_SURF_DUMP_GATE` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `LD_SURF_DUMP_ON_VRAM` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `LD_TEXRGBA_DUMP` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `LD_TEXSRC_DBG` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `LD_TEX_RACE` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `LD_TRACE_PSO` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `LD_TRACE_PSO_FROM` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `LD_UNITS` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `LD_UVDBG` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `LOADTIME_TRACE` | env | vendor/ps3recomp/runtime/diag/loadtime_trace.c |  |  |
| `LOADTIME_TRACE_FILE` | env | vendor/ps3recomp/runtime/diag/loadtime_trace.c |  |  |
| `LOAD_DBG` | env | vendor/ps3recomp/libs/video/rsx_commands.c |  |  |
| `LOCALAPPDATA` | env | vendor/ps3recomp/libs/video/rsx_shader_disk_backend.h |  |  |
| `LV2_ERRDBG` | env | vendor/ps3recomp/runtime/syscalls/lv2_register.c |  |  |
| `LWM_COUNT` | env | vendor/ps3recomp/runtime/ppu/ppu_sysprx.cpp |  |  |
| `MAINSPIN_WATCH` | env | vendor/ps3recomp/runtime/syscalls/threadstate_probe.c |  |  |
| `MEMPEEK` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `MOVIE_BIND` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `MOVIE_FIND` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `MSGDIALOG_ANSWER` | env | vendor/ps3recomp/libs/system/cellMsgDialog.c |  |  |
| `MSGDIALOG_AUTODISMISS_MS` | env | vendor/ps3recomp/libs/system/cellMsgDialog.c |  |  |
| `MSGDIALOG_NOBUTTON_WAITS` | env | vendor/ps3recomp/libs/system/cellMsgDialog.c |  |  |
| `MS_AI_DRIVE` | env | src/motorstorm/ai_drive.cpp |  | `docs/OPERATIONS.md` |
| `MS_AI_STEER_TIME` | env | src/motorstorm/ai_steering.cpp |  | `docs/OPERATIONS.md` |
| `MS_AI_TICK` | env | src/motorstorm/short_steps.cpp |  | `docs/OPERATIONS.md` |
| `MS_BIKE_FILTER_TIME` | env | src/motorstorm/short_steps.cpp |  | `docs/OPERATIONS.md` |
| `MS_BOOT_MENU` | env | src/motorstorm/menu_boot.cpp |  | `docs/OPERATIONS.md` |
| `MS_CAMERA_FOLLOW_TIME` | env | src/motorstorm/camera_follow.cpp |  | `docs/OPERATIONS.md` |
| `MS_CAMERA_LOG` | env | src/motorstorm/camera_log.h |  | `docs/OPERATIONS.md` |
| `MS_CAMERA_PATH_TIME` | env | src/motorstorm/camera_path.cpp |  | `docs/OPERATIONS.md` |
| `MS_CAMERA_SHAKE_TIME` | env | src/motorstorm/camera_shake.cpp |  | `docs/OPERATIONS.md` |
| `MS_CONSOLE_FRAMES` | env | src/motorstorm/console_pace.h |  | `docs/OPERATIONS.md` |
| `MS_CONSOLE_FRAMES_LOG` | env | src/motorstorm/console_pace.h |  | `docs/OPERATIONS.md` |
| `MS_DEATH_CAM_LOG` | env | src/motorstorm/frame_time.cpp |  | `docs/OPERATIONS.md` |
| `MS_DEATH_CAM_SLOWMO` | env | src/motorstorm/frame_time.cpp |  | `docs/OPERATIONS.md` |
| `MS_DEPTH_OBSERVER` | env | src/motorstorm/deformation_depth_observer.cpp |  | `docs/NATIVE_GAME.md` |
| `MS_DYNAMIC_FPS` | env | src/motorstorm/frame_time.cpp |  | `docs/OPERATIONS.md` |
| `MS_FIXED_STEP` | env | src/motorstorm/frame_time.cpp |  | `docs/OPERATIONS.md` |
| `MS_FRAME_TIME` | env | src/motorstorm/console_pace.h |  | `docs/BUILDING.md` |
| `MS_FRAME_TIME_LOG` | env | src/motorstorm/camera_follow.cpp |  | `docs/OPERATIONS.md` |
| `MS_HAVOK_LARGE_FIRST` | env | src/motorstorm/havok_queue.cpp |  | `docs/OPERATIONS.md` |
| `MS_HAVOK_THREADS` | env | src/motorstorm/havok_threads.cpp |  | `docs/BUILDING.md` |
| `MS_HUD_PLACE` | env | src/motorstorm/hud_place.h |  | `docs/OPERATIONS.md` |
| `MS_JOB_CAPTURE_DIR` | env | src/motorstorm/job_capture_control.cpp |  | `docs/OPERATIONS.md` |
| `MS_JOB_CAPTURE_EXECUTION_PCS` | env | src/motorstorm/job_capture_control.cpp |  | `docs/OPERATIONS.md` |
| `MS_MEMORY_GIVEN` | env | src/motorstorm/graphics_memory.cpp |  | `docs/OPERATIONS.md` |
| `MS_MENU_TRAVEL` | env | src/motorstorm/menu_travel.cpp |  | `docs/OPERATIONS.md` |
| `MS_MOTION_BLUR` | env | src/motorstorm/camera_motion.h |  | `docs/OPERATIONS.md` |
| `MS_NATIVE_BIND_AUTO` | env | src/motorstorm/bind_auto.cpp |  | `docs/NATIVE_GAME.md` |
| `MS_NATIVE_COMPRESSOR_BLOCK` | env | src/motorstorm/compressor_block_adapter.cpp |  | `docs/NATIVE_GAME.md` |
| `MS_NATIVE_DEPTH` | env | src/motorstorm/deformation_depth_observer.cpp |  |  |
| `MS_NATIVE_HIERARCHY` | env | src/motorstorm/scene_hierarchy.cpp |  | `docs/NATIVE_GAME.md` |
| `MS_NATIVE_JOB_WAIT` | env | src/motorstorm/job_wait_adapter.cpp |  | `docs/NATIVE_GAME.md` |
| `MS_NATIVE_JOB_WAIT_PROFILE` | env | src/motorstorm/job_wait_adapter.cpp |  | `docs/NATIVE_GAME.md` |
| `MS_NATIVE_MEMORY_COPY` | env | src/motorstorm/memory_copy.cpp |  | `docs/BUILDING.md` |
| `MS_NATIVE_MEMORY_COPY_PROFILE` | env | src/motorstorm/memory_copy.cpp |  | `docs/NATIVE_GAME.md` |
| `MS_NATIVE_OCCLUDERS` | env | src/motorstorm/visibility_occluders_adapter.cpp |  | `docs/OPERATIONS.md` |
| `MS_NATIVE_PARTICLE_COLLISIONS` | env | src/motorstorm/particle_box_collision_adapter.cpp |  | `docs/OPERATIONS.md` |
| `MS_NATIVE_PARTICLE_KERNEL` | env | src/motorstorm/particle_kernel_adapter.cpp |  | `docs/OPERATIONS.md` |
| `MS_NATIVE_PARTICLE_RANDOM` | env | src/motorstorm/particle_random_adapter.cpp |  | `docs/NATIVE_GAME.md` |
| `MS_NATIVE_PARTICLE_SURFACES` | env | src/motorstorm/particle_surfaces_adapter.cpp |  |  |
| `MS_NATIVE_PARTICLE_THRESHOLDS` | env | src/motorstorm/threshold_adapter.cpp |  | `docs/NATIVE_GAME.md` |
| `MS_NATIVE_PCM_CUBIC` | env | src/motorstorm/pcm_cubic_adapter.cpp |  |  |
| `MS_NATIVE_PVS` | env | src/motorstorm/pvs_kernel_adapter.cpp |  | `docs/OPERATIONS.md` |
| `MS_NATIVE_PVS_STOP_LOG` | env | src/motorstorm/pvs_kernel_adapter.cpp |  | `docs/OPERATIONS.md` |
| `MS_NATIVE_VEHICLE_UPDATE` | env | src/motorstorm/vehicle_update_adapter.cpp |  | `docs/OPERATIONS.md` |
| `MS_NATIVE_VISIBILITY` | env | src/motorstorm/visibility_adapter.cpp |  | `docs/BUILDING.md` |
| `MS_NATIVE_VISIBILITY_BATCH` | env | src/motorstorm/visibility_batch_adapter.cpp |  |  |
| `MS_NATIVE_VISIBILITY_INITIALIZE` | env | src/motorstorm/visibility_batch_adapter.cpp |  | `docs/OPERATIONS.md` |
| `MS_NATIVE_VISIBILITY_OCCLUDERS` | env | src/motorstorm/visibility_batch_adapter.cpp |  | `docs/OPERATIONS.md` |
| `MS_PC_OPTIONS` | env | src/pc_options.cpp |  | `docs/OPERATIONS.md` |
| `MS_REPLAY_TICKET` | env | src/motorstorm/replay_ticket.cpp |  | `docs/OPERATIONS.md` |
| `MS_RIDER_FALL_LOG` | env | src/motorstorm/short_steps.cpp |  | `docs/OPERATIONS.md` |
| `MS_RIDER_FALL_TIME` | env | src/motorstorm/short_steps.cpp |  | `docs/OPERATIONS.md` |
| `MS_RIDER_LEAN_TIME` | env | src/motorstorm/rider_lean.cpp |  | `docs/OPERATIONS.md` |
| `MS_RIDER_NEXT_STEP` | env | src/motorstorm/short_steps.cpp |  | `docs/OPERATIONS.md` |
| `MS_SCREEN_MUD` | env | src/motorstorm/screen_mud.cpp |  | `docs/OPERATIONS.md` |
| `MS_SCREEN_MUD_LOG` | env | src/motorstorm/screen_mud.cpp |  | `docs/OPERATIONS.md` |
| `MS_SCREEN_SHAKE` | env | src/motorstorm/camera_motion.h |  | `docs/OPERATIONS.md` |
| `MS_SHADOW_DISTANCE` | env | src/motorstorm/shadow_distance.h |  | `docs/OPERATIONS.md` |
| `MS_SHORT_STEPS` | env | src/motorstorm/race_clock.h |  | `docs/OPERATIONS.md` |
| `MS_STEP_SMOOTH` | env | src/motorstorm/step_smooth.h |  | `docs/OPERATIONS.md` |
| `MS_VEHICLE_BATCH` | env | src/motorstorm/vehicle_batch_adapter.cpp |  | `docs/NATIVE_GAME.md` |
| `MS_VEHICLE_GRAVITY_TIME` | env | src/motorstorm/short_steps.cpp |  | `docs/OPERATIONS.md` |
| `MS_VEHICLE_STEP_LOG` | env | src/motorstorm/vehicle_step_log.cpp |  | `docs/OPERATIONS.md` |
| `MS_VEHICLE_SUBSTEPS` | env | src/motorstorm/frame_time.cpp |  | `docs/OPERATIONS.md` |
| `MS_VEHICLE_SUBSTEP_UNCAP` | env | src/motorstorm/frame_time.cpp |  | `docs/OPERATIONS.md` |
| `MS_VIDEO_PACE` | env | src/motorstorm/video_pace.cpp |  | `docs/OPERATIONS.md` |
| `MS_VIDEO_PACE_LOG` | env | src/motorstorm/video_pace.cpp |  | `docs/OPERATIONS.md` |
| `MS_WRECKREATION` | env | src/wreckreation.cpp |  | `docs/OPERATIONS.md` |
| `MVPDBG` | env | vendor/ps3recomp/libs/video/rsx_commands.c |  |  |
| `MVP_BASE` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `NO_ALPHATEST` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  | `docs/VENDOR.md` |
| `NV3089_DBG` | env | vendor/ps3recomp/libs/video/cellGcmSys.c |  |  |
| `NV3089_GATE` | env | vendor/ps3recomp/libs/video/cellGcmSys.c |  |  |
| `NV309E_BLIT` | env | vendor/ps3recomp/libs/video/cellGcmSys.c |  |  |
| `PAD_ALWAYS_CHANGE` | env | vendor/ps3recomp/libs/input/cellPad.c |  |  |
| `PAD_AUTOPRESS` | env | vendor/ps3recomp/libs/input/cellPad.c |  |  |
| `PAD_FILE` | env | vendor/ps3recomp/libs/input/cellPad.c |  | `docs/NATIVE_GAME.md` |
| `PAD_NO_KEYBOARD` | env | vendor/ps3recomp/libs/input/cellPad.c |  |  |
| `PAD_SCRIPT` | env | vendor/ps3recomp/libs/input/cellPad.c |  |  |
| `PAD_STICK` | env | vendor/ps3recomp/libs/input/cellPad.c |  |  |
| `PAD_SWEEP` | env | vendor/ps3recomp/libs/input/cellPad.c |  |  |
| `PERF` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  | `docs/OPERATIONS.md` |
| `PM_JOBPARAMS` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  |  |
| `POKE7` | env | vendor/ps3recomp/runtime/syscalls/sys_semaphore.c |  |  |
| `POKESEM` | env | vendor/ps3recomp/runtime/syscalls/sys_semaphore.c |  |  |
| `POLLSITE` | env | vendor/ps3recomp/runtime/syscalls/sys_timer.c |  |  |
| `PPU_CASWATCH` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `PPU_CAS_FAIL` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `PPU_CSCHECK` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `PPU_FM` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  | `docs/NATIVE_GAME.md` |
| `PPU_FM_COUNT` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  | `docs/OPERATIONS.md` |
| `PPU_FM_SPINDET` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  | `docs/OPERATIONS.md` |
| `PPU_FORCE_READ_ADDR` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `PPU_FORCE_READ_VAL` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `PPU_GUARD_EA` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `PPU_HOTMAP` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `PPU_KEEP_EA` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `PPU_NOOP_BAD_VCALL` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `PPU_OPD_RECOVER` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `PPU_POKE` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `PPU_POKE8` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `PPU_POKE_ADDR` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `PPU_POKE_AFTER_MS` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `PPU_POKE_MS` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `PPU_POKE_VAL` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `PPU_R2GUARD` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `PPU_RESV_OFF` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `PPU_RESV_STORE` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `PPU_RETWATCH` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `PPU_RVAL` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `PPU_RVAL64` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `PPU_RWATCH` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `PPU_SAMPLE_FRAMES` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `PPU_SAMPLE_PRESENT` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `PPU_SAMPLE_RUN` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `PPU_SAMPLE_START` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `PPU_SPINBT` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `PPU_SPINYIELD` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `PPU_STUCKMAX` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `PPU_THREADARG` | env | vendor/ps3recomp/runtime/syscalls/sys_ppu_thread.c |  |  |
| `PPU_THREADGATE` | env | vendor/ps3recomp/runtime/syscalls/sys_ppu_thread.c |  |  |
| `PPU_TOCFIX` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `PPU_TOCWATCH` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `PPU_USLEEP_BT` | env | vendor/ps3recomp/runtime/syscalls/sys_timer.c |  |  |
| `PPU_VCALL_BT` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `PPU_VENEER` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `PPU_WAIT_PROFILE` | env | vendor/ps3recomp/runtime/syscalls/ppu_wait_profile.h |  | `docs/OPERATIONS.md` |
| `PPU_WAIT_PROFILE_MIN_US` | env | vendor/ps3recomp/runtime/syscalls/ppu_wait_profile.h |  | `docs/OPERATIONS.md` |
| `PPU_WVAL` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `PPU_WVAL_GATE` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `PPU_WVAL_HI` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `PPU_WVAL_LO` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `PPU_WWATCH` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `PPU_WWATCH_LEN` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `PPU_WWATCH_MAX` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `PPU_WW_GUARD` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `PS1_EVENTS` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `PS1_FBDUMP` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `PS1_FBDUMP_MIN` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `PS1_GP0HIST` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `PS1_LOOPWATCH` | env | vendor/ps3recomp/runtime/syscalls/sys_ppu_thread.c |  |  |
| `PS1_PC` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `PS1_PC_CENSUS` | env | vendor/ps3recomp/runtime/syscalls/sys_ppu_thread.c |  |  |
| `PS1_R3000_PC` | env | vendor/ps3recomp/runtime/syscalls/sys_ppu_thread.c |  |  |
| `PS1_RINGDUMP` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `PS1_SPINWAIT` | env | vendor/ps3recomp/runtime/syscalls/sys_ppu_thread.c |  |  |
| `PS1_VRAM_READY` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `PS3RECOMP_METAL_FIXED_FUNCTION` | env | vendor/ps3recomp/libs/video/rsx_metal_backend.m |  |  |
| `PS3RECOMP_METAL_FRAME_DUMP` | env | vendor/ps3recomp/libs/video/rsx_draw_engine.c |  |  |
| `PS3RECOMP_METAL_HEADLESS` | env | vendor/ps3recomp/libs/video/rsx_metal_backend.m |  |  |
| `PS3RECOMP_METAL_SHADER_DUMP` | env | vendor/ps3recomp/libs/video/rsx_metal_backend.m |  |  |
| `PS3RECOMP_RSX_ENGINE` | env | vendor/ps3recomp/libs/video/rsx_draw_engine.c |  |  |
| `PS3RECOMP_SHORT_SLEEP_MIN_US` | env | vendor/ps3recomp/runtime/syscalls/sys_timer.c |  |  |
| `PS3RECOMP_SPU_SIGNAL_POLL_MS` | env | vendor/ps3recomp/runtime/spu/spu_workload.c |  | `docs/VENDOR.md` |
| `PS3RECOMP_SPU_TASK_POOL` | env | vendor/ps3recomp/runtime/spu/spu_workload.c |  | `docs/OPERATIONS.md` |
| `PS3RECOMP_VM_PRESERVE_POOL_MB` | env | vendor/ps3recomp/runtime/memory/vm_watch.c |  |  |
| `PS3RECOMP_VM_WATCH_COMPARE` | env | vendor/ps3recomp/runtime/memory/vm_watch.c |  | `docs/OPERATIONS.md` |
| `PS3RECOMP_VM_WRITE_WATCH` | env | vendor/ps3recomp/runtime/memory/vm_watch.c |  | `docs/OPERATIONS.md` |
| `PS3RECOMP_VM_WRITE_WATCH_STRICT` | env | vendor/ps3recomp/runtime/memory/vm_watch.c |  | `docs/OPERATIONS.md` |
| `PS3_ALLOCTAG` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `PS3_ARGV` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `PS3_BOOT_PATH` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `PS3_BREADCRUMB` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `PS3_CALLTRACE` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `PS3_CALLTRACE_FROM` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `PS3_CALLTRACE_LR` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `PS3_CALLTRACE_R5` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `PS3_CALLTRACE_TO` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `PS3_CAMERA` | env | vendor/ps3recomp/libs/hardware/cellCamera.c |  |  |
| `PS3_CLOSE_EXIT` | env | src/main.cpp |  | `docs/OPERATIONS.md` |
| `PS3_COND_PEEK` | env | vendor/ps3recomp/runtime/syscalls/sys_cond.c |  | `docs/VENDOR.md` |
| `PS3_COND_SPURIOUS_MS` | env | vendor/ps3recomp/runtime/syscalls/sys_cond.c |  | `docs/VENDOR.md` |
| `PS3_DEV_FLASH` | env | vendor/ps3recomp/runtime/syscalls/sys_fs.c |  |  |
| `PS3_DISCGAME_BOOT` | env | vendor/ps3recomp/libs/system/cellSysutil.c |  |  |
| `PS3_EDAT` | env | vendor/ps3recomp/libs/filesystem/edat.c |  |  |
| `PS3_EVF_FORCE` | env | vendor/ps3recomp/runtime/syscalls/sys_event.c |  |  |
| `PS3_EVF_OK_IF_MISSING` | env | vendor/ps3recomp/runtime/syscalls/sys_event.c |  |  |
| `PS3_EVQSTAT` | env | vendor/ps3recomp/runtime/syscalls/sys_event.c |  |  |
| `PS3_EVT_RECV` | env | vendor/ps3recomp/runtime/syscalls/sys_event.c |  |  |
| `PS3_EVT_RECV_TRACE` | env | vendor/ps3recomp/runtime/syscalls/sys_event.c |  | `docs/VENDOR.md` |
| `PS3_EVT_SEND_STACK` | env | vendor/ps3recomp/runtime/syscalls/sys_event.c |  |  |
| `PS3_EXIT_CHAIN` | env | vendor/ps3recomp/runtime/ppu/ppu_hle.cpp |  |  |
| `PS3_FRONTIER_RING` | env | vendor/ps3recomp/runtime/diag/yz_frontier_trace.c |  |  |
| `PS3_FRONTIER_RING_COMPACT` | env | vendor/ps3recomp/runtime/diag/yz_frontier_trace.c |  |  |
| `PS3_FRONTIER_RING_PARITY` | env | vendor/ps3recomp/runtime/diag/yz_frontier_trace.c |  |  |
| `PS3_FRONTIER_RING_PATH` | env | vendor/ps3recomp/runtime/diag/yz_frontier_trace.c |  |  |
| `PS3_FRONTIER_RING_TSV` | env | vendor/ps3recomp/runtime/diag/yz_frontier_trace.c |  |  |
| `PS3_FSLOG` | env | vendor/ps3recomp/runtime/ppu/ppu_fs.cpp |  |  |
| `PS3_FSLOG_BT` | env | vendor/ps3recomp/libs/filesystem/cellFs.c |  |  |
| `PS3_FSLOG_EOF` | env | vendor/ps3recomp/runtime/ppu/ppu_fs.cpp |  |  |
| `PS3_FSLOG_READS` | env | vendor/ps3recomp/runtime/ppu/ppu_fs.cpp |  |  |
| `PS3_FSLOG_TOC` | env | vendor/ps3recomp/runtime/ppu/ppu_fs.cpp |  |  |
| `PS3_FSTRACE` | env | vendor/ps3recomp/runtime/syscalls/sys_fs.c |  |  |
| `PS3_FS_BLOCK_SIZE` | env | vendor/ps3recomp/runtime/ppu/ppu_fs.cpp |  |  |
| `PS3_HDD0_ROOT` | env | vendor/ps3recomp/libs/system/cellGame.c |  |  |
| `PS3_HLE_ARGS` | env | vendor/ps3recomp/runtime/ppu/ppu_hle.cpp |  |  |
| `PS3_HLE_PTRCHECK` | env | vendor/ps3recomp/runtime/ppu/ppu_hle.cpp |  |  |
| `PS3_HLE_TRACE` | env | vendor/ps3recomp/runtime/ppu/ppu_hle.cpp |  |  |
| `PS3_HLE_UNRESOLVED` | env | vendor/ps3recomp/runtime/ppu/ppu_hle.cpp |  |  |
| `PS3_ICALL_GATE` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `PS3_ICALL_TRACE` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `PS3_LWMUTEX_TRACE` | env | vendor/ps3recomp/runtime/ppu/ppu_sysprx.cpp |  | `docs/VENDOR.md` |
| `PS3_MEMTRACE` | env | vendor/ps3recomp/runtime/ppu/ppu_sysprx.cpp |  |  |
| `PS3_MILESTONE_OUT` | env | vendor/ps3recomp/runtime/milestone.c |  |  |
| `PS3_NET_ONLINE` | env | vendor/ps3recomp/libs/network/cellNetCtl.c |  |  |
| `PS3_NO_AUDIO` | env | vendor/ps3recomp/libs/audio/cellAudio.c |  |  |
| `PS3_NO_GUEST_PTR_TRAP` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `PS3_NO_JOBCHAIN` | env | vendor/ps3recomp/libs/spurs/cellSpurs.c |  |  |
| `PS3_NO_SAIL` | env | vendor/ps3recomp/libs/codec/cellSail.c |  |  |
| `PS3_NO_SPURS_PM` | env | vendor/ps3recomp/libs/spurs/cellSpurs.c |  |  |
| `PS3_NO_THREAD_EXIT_UNWIND` | env | vendor/ps3recomp/runtime/syscalls/sys_ppu_thread.c |  |  |
| `PS3_NULL_CALL` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `PS3_NULL_READ` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `PS3_NULL_SWEEP` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `PS3_NULL_WRITE` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `PS3_POLLTOP` | env | vendor/ps3recomp/runtime/syscalls/sys_timer.c |  |  |
| `PS3_PRX_CALLTRACE` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `PS3_RIF_KEY` | env | vendor/ps3recomp/libs/filesystem/edat.c |  |  |
| `PS3_SAMPLE` | env | vendor/ps3recomp/runtime/ppu/ppu_sampler.h |  | `docs/OPERATIONS.md` |
| `PS3_SAMPLE_CHAIN` | env | vendor/ps3recomp/runtime/ppu/ppu_sampler.h |  | `docs/OPERATIONS.md` |
| `PS3_SAMPLE_DUMP` | env | vendor/ps3recomp/runtime/ppu/ppu_sampler.h |  | `docs/OPERATIONS.md` |
| `PS3_SAMPLE_MAIN` | env | vendor/ps3recomp/runtime/ppu/ppu_sampler.h |  | `docs/OPERATIONS.md` |
| `PS3_SAVEDATA_ARG9_OFF` | env | vendor/ps3recomp/libs/system/cellSaveData.c |  |  |
| `PS3_SAVEDATA_ROOT` | env | vendor/ps3recomp/libs/system/cellSaveData.c |  |  |
| `PS3_SCBLOCK_PROF` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `PS3_SCENTER` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `PS3_SCTRACE` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `PS3_SCTRACE_TID` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `PS3_SDK_VERSION` | env | vendor/ps3recomp/runtime/syscalls/lv2_register.c |  |  |
| `PS3_SEMTRACE` | env | vendor/ps3recomp/runtime/syscalls/sys_semaphore.c |  |  |
| `PS3_SPU_PCWATCH` | env | vendor/ps3recomp/runtime/spu/spu_dispatch_mt.c |  |  |
| `PS3_SYNCLOG` | env | vendor/ps3recomp/runtime/syscalls/sys_cond.c |  |  |
| `PS3_THRLOG` | env | vendor/ps3recomp/runtime/platform/thread_name.c |  |  |
| `PS3_TITLE` | env | src/main.cpp |  | `docs/OPERATIONS.md` |
| `PS3_USRDIR_BASE` | env | vendor/ps3recomp/runtime/syscalls/sys_fs.c |  |  |
| `PS3_VERBOSE` | env | vendor/ps3recomp/runtime/ps3_log.h |  |  |
| `PS3_VFS_ROOT` | env | src/main.cpp |  |  |
| `PS3_WAITBT` | env | vendor/ps3recomp/runtime/syscalls/sys_event.c |  |  |
| `PS3_WAIT_OBJ` | env | vendor/ps3recomp/runtime/syscalls/sys_timer.c |  |  |
| `PSOMISSDBG` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `PT` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `RD_PROBE_MAINSPIN` | env | vendor/ps3recomp/runtime/syscalls/threadstate_probe.c |  |  |
| `RD_PROBE_THREADSTATES` | env | vendor/ps3recomp/runtime/syscalls/sys_ppu_thread.c |  | `docs/VENDOR.md` |
| `RD_SPU_DONE_EVENT` | env | vendor/ps3recomp/runtime/syscalls/lv2_register.c |  |  |
| `RD_SPU_FRAME_MBOX` | env | vendor/ps3recomp/runtime/syscalls/lv2_register.c |  |  |
| `RD_SPU_INTERP` | env | vendor/ps3recomp/runtime/syscalls/lv2_register.c |  |  |
| `RD_SPU_INTERP_ASYNC` | env | vendor/ps3recomp/runtime/syscalls/lv2_register.c |  |  |
| `REMAPDBG` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `RESV_DIAG` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `RSX_A010_CAPTURE_ONCE` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `RSX_A010_EAGER_DUMP` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `RSX_A010_GEOM` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `RSX_A010_PROBE` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `RSX_A010_SURFACE_DUMP` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `RSX_A010_SURFACE_EVERY` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `RSX_ACCUM_FRAME` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `RSX_ANISO` | env | vendor/ps3recomp/libs/video/rsx_d3d12_sampler_tables.inc |  | `docs/OPERATIONS.md` |
| `RSX_ASPECT` | env | vendor/ps3recomp/libs/video/rsx_d3d12_window.inc |  | `docs/OPERATIONS.md` |
| `RSX_ATLAS_ALWAYS` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  | `docs/OPERATIONS.md` |
| `RSX_BATCHES_IN_FLIGHT` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  | `docs/OPERATIONS.md` |
| `RSX_BIND_REUSE` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `RSX_CAP` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  | `docs/NATIVE_WORKFLOW.md` |
| `RSX_CAP_ARM_FILE` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `RSX_CAP_BACKBUFFER_ONLY` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `RSX_CAP_BURST` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `RSX_CAP_DIR` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  | `docs/OPERATIONS.md` |
| `RSX_CAP_PAD_MASK` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `RSX_CAP_SCREEN_ONLY` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  | `docs/OPERATIONS.md` |
| `RSX_CONST_LOG` | env | vendor/ps3recomp/libs/video/rsx_dispatch.c |  |  |
| `RSX_COPY_INTO_WRITER_BATCH` | env | vendor/ps3recomp/libs/video/rsx_cpu_surface.inc |  | `docs/VENDOR.md` |
| `RSX_CPU_SURFACE_EAGER` | env | vendor/ps3recomp/libs/video/rsx_cpu_surface.inc |  | `docs/OPERATIONS.md` |
| `RSX_CPU_SURFACE_FAST` | env | vendor/ps3recomp/libs/video/rsx_cpu_surface.inc |  | `docs/OPERATIONS.md` |
| `RSX_CPU_SURFACE_FLUSH` | env | vendor/ps3recomp/libs/video/rsx_cpu_surface.inc |  |  |
| `RSX_CPU_SURFACE_LOG` | env | vendor/ps3recomp/libs/video/rsx_cpu_surface.inc |  |  |
| `RSX_CPU_SURFACE_PREFETCH` | env | vendor/ps3recomp/libs/video/rsx_cpu_surface.inc |  | `docs/OPERATIONS.md` |
| `RSX_CPU_SURFACE_PREFETCH_LOG` | env | vendor/ps3recomp/libs/video/rsx_cpu_surface.inc |  | `docs/OPERATIONS.md` |
| `RSX_CPU_SURFACE_PROFILE` | env | vendor/ps3recomp/libs/video/rsx_cpu_surface.inc |  | `docs/OPERATIONS.md` |
| `RSX_CPU_SURFACE_PROMPT` | env | vendor/ps3recomp/libs/video/rsx_cpu_surface.inc |  |  |
| `RSX_CPU_SURFACE_SNAPSHOT_FAST` | env | vendor/ps3recomp/libs/video/rsx_cpu_surface.inc |  | `docs/VENDOR.md` |
| `RSX_CPU_SURFACE_STALE` | env | vendor/ps3recomp/libs/video/rsx_cpu_surface.inc |  | `docs/OPERATIONS.md` |
| `RSX_CPU_SURFACE_WRITE_SYNC` | env | vendor/ps3recomp/libs/video/rsx_cpu_surface.inc |  | `docs/OPERATIONS.md` |
| `RSX_CUBE_TEX` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  | `docs/VENDOR.md` |
| `RSX_D3D12_WARP` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  | `docs/VENDOR.md` |
| `RSX_D3D_DEBUG` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `RSX_DBG_CB` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `RSX_DBG_PICK` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `RSX_DBG_RECENTER` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `RSX_DBG_SCALE` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  | `docs/VENDOR.md` |
| `RSX_DBG_SHIFT` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `RSX_DBG_TRACK` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  | `docs/VENDOR.md` |
| `RSX_DBG_VP` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `RSX_DBG_VTX` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  | `docs/VENDOR.md` |
| `RSX_DEFORM_BUFFER` | env | vendor/ps3recomp/libs/video/rsx_deform_surface.inc |  | `docs/OPERATIONS.md` |
| `RSX_DEFORM_CAPTURE` | env | vendor/ps3recomp/libs/video/rsx_deform_surface.inc |  | `docs/OPERATIONS.md` |
| `RSX_DEFORM_CHAIN` | env | vendor/ps3recomp/libs/video/rsx_deform_surface.inc |  | `docs/VENDOR.md` |
| `RSX_DEFORM_DUMP` | env | vendor/ps3recomp/libs/video/rsx_deform_surface.inc |  | `docs/OPERATIONS.md` |
| `RSX_DEFORM_DUMP_FILE` | env | vendor/ps3recomp/libs/video/rsx_deform_surface.inc |  | `docs/OPERATIONS.md` |
| `RSX_DEFORM_DUMP_MIN` | env | vendor/ps3recomp/libs/video/rsx_deform_surface.inc |  | `docs/OPERATIONS.md` |
| `RSX_DEFORM_LOG` | env | vendor/ps3recomp/libs/video/rsx_deform_surface.inc |  | `docs/OPERATIONS.md` |
| `RSX_DEFORM_OP` | env | vendor/ps3recomp/libs/video/rsx_deform_surface.inc |  | `docs/VENDOR.md` |
| `RSX_DEFORM_SHADOW` | env | vendor/ps3recomp/libs/video/rsx_deform_surface.inc |  | `docs/OPERATIONS.md` |
| `RSX_DEFORM_TARGETS` | env | vendor/ps3recomp/libs/video/rsx_deform_surface.inc |  | `docs/OPERATIONS.md` |
| `RSX_DEPTH_ALIAS` | env | vendor/ps3recomp/libs/video/rsx_d3d12_native_depth.inc |  | `docs/VENDOR.md` |
| `RSX_DEPTH_DEBUG` | env | vendor/ps3recomp/libs/video/rsx_d3d12_native_depth.inc |  |  |
| `RSX_DEPTH_READ_KEEP` | env | vendor/ps3recomp/libs/video/rsx_d3d12_native_depth.inc |  | `docs/OPERATIONS.md` |
| `RSX_DEPTH_TEXTURE` | env | src/motorstorm/fragment_prepare.cpp |  | `docs/SHADER_PIPELINE_CACHE.md` |
| `RSX_DISPLAY_MODE` | env | vendor/ps3recomp/libs/video/rsx_d3d12_window.inc |  | `docs/OPERATIONS.md` |
| `RSX_DRAIN_OVERLAP` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  | `docs/OPERATIONS.md` |
| `RSX_DRAWMERGE_LOG` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  | `docs/OPERATIONS.md` |
| `RSX_DRAWS` | env | vendor/ps3recomp/libs/video/rsx_record_capacity.h |  | `docs/OPERATIONS.md` |
| `RSX_DRAW_CSV` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `RSX_DRAW_CSV_A010_ONLY` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `RSX_DRAW_CSV_FROM` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `RSX_DRAW_CSV_GATE` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `RSX_DRAW_MERGE` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  | `docs/OPERATIONS.md` |
| `RSX_DUMP` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `RSX_DUMP_EVERY` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `RSX_FENCE_NONBLOCK` | env | vendor/ps3recomp/libs/video/rsx_cpu_surface.inc |  | `docs/VENDOR.md` |
| `RSX_FOG` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `RSX_FOG_LAYOUT` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `RSX_FP_CONSTANT_MODE` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `RSX_FP_CTRL_AUTO` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `RSX_FP_DEPTH_EXPORT` | env | vendor/ps3recomp/libs/video/rsx_fp_decompiler.c |  | `docs/OPERATIONS.md` |
| `RSX_FP_TEXT_STORE` | env | vendor/ps3recomp/libs/video/rsx_shader_prepare_backend.h |  | `docs/SHADER_PIPELINE_CACHE.md` |
| `RSX_FXC_THREADS` | env | vendor/ps3recomp/libs/video/rsx_shader_pool_backend.h |  | `docs/SHADER_PIPELINE_CACHE.md` |
| `RSX_GPU_SCALE` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  | `docs/OPERATIONS.md` |
| `RSX_HEADLESS` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  | `docs/VENDOR.md` |
| `RSX_HEAD_HINT` | env | vendor/ps3recomp/libs/video/rsx_cpu_surface.inc |  | `docs/VENDOR.md` |
| `RSX_LIVE_DRAW` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `RSX_LIVE_FEED_DBG` | env | vendor/ps3recomp/libs/video/cellGcmSys.c |  |  |
| `RSX_MOVEMENT_PROBE_INTERVAL_MS` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `RSX_MOVEMENT_PROOF` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `RSX_MOVEMENT_PROOF_DELAY_MS` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `RSX_MOVIE_COMPOSITE_UI` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `RSX_MOVIE_TRACK` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `RSX_NO_BATCH_RETIRE` | env | vendor/ps3recomp/libs/video/rsx_cpu_surface.inc |  | `docs/OPERATIONS.md` |
| `RSX_NO_RESTART` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `RSX_NO_SHADER_DISK_CACHE` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `RSX_NO_TEX_REFRESH` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `RSX_NO_ZETA_TRACK` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `RSX_PARITY_DIAG` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `RSX_PHASE_CSV` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  | `docs/VENDOR.md` |
| `RSX_PHASE_GPU_DRAWS` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  | `docs/VENDOR.md` |
| `RSX_PHASE_STATS` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  | `docs/research/RIDE_FRAME_BUDGET.md` |
| `RSX_PSO_SINGLE_LOOKUP` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  | `docs/SHADER_PIPELINE_CACHE.md` |
| `RSX_RES_SCALE` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  | `docs/OPERATIONS.md` |
| `RSX_RETIRE_STATS` | env | vendor/ps3recomp/libs/video/rsx_retire_stats.h |  | `docs/VENDOR.md` |
| `RSX_RT_CUBE` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  | `docs/VENDOR.md` |
| `RSX_RT_FEEDBACK_COPY` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  | `docs/VENDOR.md` |
| `RSX_SCHEDULE_DIAG` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `RSX_SERVICE_AT_BOUNDARY` | env | vendor/ps3recomp/libs/video/rsx_cpu_surface.inc |  | `docs/VENDOR.md` |
| `RSX_SHADER_CACHE_DIR` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `RSX_SHADER_CACHE_STATS` | env | vendor/ps3recomp/libs/video/rsx_shader_disk_backend.h |  | `docs/SHADER_PIPELINE_CACHE.md` |
| `RSX_SHADER_DISK_CACHE` | env | vendor/ps3recomp/libs/video/rsx_shader_disk_backend.h |  | `docs/SHADER_PIPELINE_CACHE.md` |
| `RSX_SHADER_PREPARE` | env | src/motorstorm/fragment_prepare.cpp |  | `docs/SHADER_PIPELINE_CACHE.md` |
| `RSX_SHADOW_SCALE` | env | src/motorstorm/shadow_switch.h |  | `docs/OPERATIONS.md` |
| `RSX_SRV_REUSE` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  | `docs/VENDOR.md` |
| `RSX_SUBMIT_DRAWS` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  | `docs/OPERATIONS.md` |
| `RSX_TARGET_TRACE` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `RSX_TEX3D` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `RSX_TEX3D_BC` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  | `docs/OPERATIONS.md` |
| `RSX_TEXTURE_CACHE_MIB` | env | vendor/ps3recomp/libs/video/rsx_d3d12_texture_residency.h |  |  |
| `RSX_TEXTURE_PROFILE` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  | `docs/OPERATIONS.md` |
| `RSX_TEXTURE_RETENTION` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  | `docs/VENDOR.md` |
| `RSX_TEX_HINT` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `RSX_TEX_HINT_VERIFY` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `RSX_TEX_MIPS` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  | `docs/OPERATIONS.md` |
| `RSX_TEX_WATCH` | env | vendor/ps3recomp/libs/video/rsx_texture_watch.h |  | `docs/OPERATIONS.md` |
| `RSX_TEX_WATCH_STATS` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  | `docs/OPERATIONS.md` |
| `RSX_TEX_WATCH_VERIFY` | env | vendor/ps3recomp/libs/video/rsx_texture_watch.h |  | `docs/OPERATIONS.md` |
| `RSX_TRACE` | env | vendor/ps3recomp/libs/video/rsx_commands.c |  |  |
| `RSX_VALIDATION_CAPTURE` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `RSX_VALIDATION_DIR` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `RSX_VC_CACHE` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  | `docs/OPERATIONS.md` |
| `RSX_VC_CACHE_GPU_UPLOAD` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  | `docs/OPERATIONS.md` |
| `RSX_VC_CACHE_MB` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  | `docs/OPERATIONS.md` |
| `RSX_VC_CACHE_STATS` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  | `docs/OPERATIONS.md` |
| `RSX_VC_CACHE_VERIFY` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  | `docs/OPERATIONS.md` |
| `RSX_VERTEX_DIAG_DIR` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `RSX_VERTEX_MODE` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `RSX_VERTEX_PATH` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `RSX_VERTEX_PROFILE` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  | `docs/OPERATIONS.md` |
| `RSX_VERTEX_STATE_TRACE` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `RSX_VERTEX_WORKER` | env | vendor/ps3recomp/libs/video/rsx_vertex_worker.inc |  | `docs/OPERATIONS.md` |
| `RSX_VERTEX_WORKER_SPIN` | env | vendor/ps3recomp/libs/video/rsx_vertex_worker.inc |  | `docs/OPERATIONS.md` |
| `RSX_VP_COMPACT` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  | `docs/OPERATIONS.md` |
| `RSX_VP_IDXBUF` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `RSX_VP_RAW` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  | `docs/OPERATIONS.md` |
| `RSX_VSYNC` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  | `docs/OPERATIONS.md` |
| `RSX_VTEX_TRACE` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c |  |  |
| `RSX_VTXDBG` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `RSX_WIN_X` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `RSX_WIN_Y` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `RTT_DUMP` | env | vendor/ps3recomp/libs/video/cellGcmSys.c |  |  |
| `RTT_PASS` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `RTT_SAVEA` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `RTT_SAVERT` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `RTT_SAVERT_AFTER` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `RTT_SAVERT_SKIP` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `RTT_VIEWRT` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `RT_CLEARDBG` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `RT_DISPLAY_BY_SIZE` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `RT_FORCE_RGBA8` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  | `docs/VENDOR.md` |
| `RT_OFFDBG` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `RT_REBIND` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `RT_SEQDBG` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `SCREENCOPY_DUMP` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `SCREENTEX` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `SCREEN_AS_TEX` | env | src/main.cpp |  | `docs/OPERATIONS.md` |
| `SEMCHAIN` | env | vendor/ps3recomp/runtime/syscalls/sys_semaphore.c |  | `docs/VENDOR.md` |
| `SEMTID` | env | vendor/ps3recomp/runtime/syscalls/sys_semaphore.c |  | `docs/VENDOR.md` |
| `SEM_BADID` | env | vendor/ps3recomp/runtime/syscalls/sys_semaphore.c |  |  |
| `SEM_ERRDBG` | env | vendor/ps3recomp/runtime/syscalls/sys_semaphore.c |  |  |
| `SEM_WAITDBG` | env | vendor/ps3recomp/runtime/syscalls/sys_semaphore.c |  | `docs/research/GRAPHICS_AUDIO.md` |
| `SEQ_DBG` | env | vendor/ps3recomp/libs/video/rsx_commands.c |  |  |
| `SPURS_EF_FORCE` | env | vendor/ps3recomp/libs/spurs/cellSpurs.c |  |  |
| `SPURS_EF_OBJ_DELIVER` | env | vendor/ps3recomp/libs/spurs/cellSpurs.c |  |  |
| `SPURS_EF_SPU_REPLY` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  |  |
| `SPURS_EF_STATS` | env | vendor/ps3recomp/libs/spurs/cellSpurs.c |  |  |
| `SPURS_EF_WAKE_PARKED` | env | vendor/ps3recomp/libs/spurs/cellSpurs.c |  |  |
| `SPURS_EVENT_D3` | env | vendor/ps3recomp/libs/spurs/cellSpurs.c |  |  |
| `SPURS_JC_DELAY` | env | vendor/ps3recomp/libs/spurs/cellSpurs.c |  |  |
| `SPURS_JOB_DESCDUMP` | env | vendor/ps3recomp/runtime/spu/spurs_job.c |  |  |
| `SPURS_JOB_DUMP` | env | vendor/ps3recomp/runtime/spu/spurs_job.c |  |  |
| `SPURS_JOB_MBOX` | env | vendor/ps3recomp/runtime/spu/spurs_job.c |  |  |
| `SPURS_KERNEL_NOTIFY` | env | vendor/ps3recomp/libs/spurs/cellSpurs.c |  | `docs/OPERATIONS.md` |
| `SPURS_LANES` | env | vendor/ps3recomp/libs/spurs/cellSpurs.c |  | `docs/OPERATIONS.md` |
| `SPURS_MARKER_WAKE` | env | src/motorstorm/job_wait_adapter.cpp |  | `docs/OPERATIONS.md` |
| `SPURS_PM_CLAIMLOG` | env | vendor/ps3recomp/runtime/spu/spurs_policy.c |  | `docs/VENDOR.md` |
| `SPURS_PM_DIAG` | env | vendor/ps3recomp/runtime/spu/spurs_policy.c |  | `docs/VENDOR.md` |
| `SPURS_PM_DUMP` | env | vendor/ps3recomp/libs/spurs/cellSpurs.c |  |  |
| `SPURS_PM_FLOW` | env | vendor/ps3recomp/runtime/spu/spurs_policy.c |  |  |
| `SPURS_PM_FLOW_ALL` | env | vendor/ps3recomp/runtime/spu/spurs_policy.c |  |  |
| `SPURS_PM_FRESH` | env | vendor/ps3recomp/runtime/spu/spurs_policy.c |  |  |
| `SPURS_PM_PIPE` | env | vendor/ps3recomp/runtime/spu/spurs_policy.c |  | `docs/VENDOR.md` |
| `SPURS_PM_TRACE` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  |  |
| `SPURS_QUEUE_PUSH` | env | vendor/ps3recomp/libs/spurs/cellSpurs.c |  |  |
| `SPURS_SELF_PICK` | env | vendor/ps3recomp/libs/spurs/cellSpurs.c |  | `docs/VENDOR.md` |
| `SPURS_TASKATTR_DESC` | env | vendor/ps3recomp/libs/spurs/cellSpurs.c |  |  |
| `SPURS_TASKATTR_LEGACY` | env | vendor/ps3recomp/libs/spurs/cellSpurs.c |  |  |
| `SPURS_TASKSET_TRACE` | env | vendor/ps3recomp/libs/spurs/cellSpurs.c |  | `docs/VENDOR.md` |
| `SPURS_TRACE` | env | vendor/ps3recomp/runtime/ppu/ppu_hle.cpp |  |  |
| `SPURS_WAIT_PRIORITY` | env | vendor/ps3recomp/libs/spurs/spurs_wait_priority.h |  | `docs/OPERATIONS.md` |
| `SPU_ARGS_DUMP` | env | vendor/ps3recomp/runtime/syscalls/lv2_register.c |  |  |
| `SPU_ARGWATCH` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  | `docs/VENDOR.md` |
| `SPU_ATOMTRACE` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  |  |
| `SPU_ATOM_EA` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  | `docs/OPERATIONS.md` |
| `SPU_ATOM_EA_MAX` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  |  |
| `SPU_ATOM_FULL` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  |  |
| `SPU_BOUNDARY_DIR` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  | `docs/NATIVE_REWRITE_PLAYBOOK.md` |
| `SPU_CALLTRACE` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  | `docs/NATIVE_REWRITE_PLAYBOOK.md` |
| `SPU_CHHIST` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  | `docs/VENDOR.md` |
| `SPU_CH_BLOCK` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  |  |
| `SPU_CMDDUMP` | env | vendor/ps3recomp/runtime/spu/spu_dma.h |  |  |
| `SPU_CMDHIST` | env | vendor/ps3recomp/runtime/spu/spu_dma.h |  |  |
| `SPU_CTX_LOG` | env | vendor/ps3recomp/runtime/spu/spu_lifted_job.h |  | `docs/research/PARKED_MSTREAM.md` |
| `SPU_DBG_MBOX` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  |  |
| `SPU_DEBUG_PRINTS` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `SPU_DISPATCH_CACHE` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  | `docs/VENDOR.md` |
| `SPU_DMACHK` | env | vendor/ps3recomp/runtime/spu/spu_dma.h |  |  |
| `SPU_DMATRACE` | env | vendor/ps3recomp/runtime/spu/spu_dma.h |  |  |
| `SPU_DMATRACE_ALL` | env | vendor/ps3recomp/runtime/spu/spu_dma.h |  |  |
| `SPU_DMATRACE_RAW` | env | vendor/ps3recomp/runtime/spu/spu_dma.h |  |  |
| `SPU_DMA_FAST` | env | vendor/ps3recomp/runtime/spu/spu_dma.h |  | `docs/VENDOR.md` |
| `SPU_DMA_LAX` | env | vendor/ps3recomp/runtime/spu/spu_dma.h |  |  |
| `SPU_DMA_POISON_SCAN` | env | vendor/ps3recomp/runtime/spu/spu_dma.h |  |  |
| `SPU_DMA_RANGE` | env | vendor/ps3recomp/runtime/spu/spu_dma.h |  |  |
| `SPU_DMA_REPEAT_LIMIT` | env | vendor/ps3recomp/runtime/spu/spu_dma.h |  |  |
| `SPU_DMA_SKIP_DUMP` | env | vendor/ps3recomp/runtime/spu/spu_dma.h |  |  |
| `SPU_DMA_WATCH` | env | vendor/ps3recomp/runtime/spu/spu_dma.h |  |  |
| `SPU_DSPDESC` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  |  |
| `SPU_DSP_IMAGE_EA` | env | vendor/ps3recomp/runtime/spu/spu_dma.h |  |  |
| `SPU_DUMP_GET` | env | vendor/ps3recomp/runtime/spu/spu_dma.h |  |  |
| `SPU_DUMP_IMPORT` | env | vendor/ps3recomp/runtime/syscalls/lv2_register.c |  |  |
| `SPU_DUMP_MISS` | env | vendor/ps3recomp/runtime/spu/spu_workload.c |  |  |
| `SPU_DUMP_OVL` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  |  |
| `SPU_EXITTRACE` | env | vendor/ps3recomp/runtime/spu/spu_drain.c |  | `docs/VENDOR.md` |
| `SPU_FINGERPRINT_CACHE` | env | vendor/ps3recomp/runtime/spu/spu_fingerprint_cache.h |  | `docs/OPERATIONS.md` |
| `SPU_FINGERPRINT_STATS` | env | vendor/ps3recomp/runtime/spu/spu_fingerprint_cache.h |  | `docs/VENDOR.md` |
| `SPU_GETHIST` | env | vendor/ps3recomp/runtime/spu/spu_dma.h |  |  |
| `SPU_GETLLAR_WAIT` | env | vendor/ps3recomp/runtime/spu/spu_coherency.c |  | `docs/VENDOR.md` |
| `SPU_GREAD_RING` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  | `docs/VENDOR.md` |
| `SPU_H2LSRC` | env | vendor/ps3recomp/runtime/spu/spu_dma.h |  |  |
| `SPU_HOST_DEPTH_MAX` | env | vendor/ps3recomp/runtime/spu/spu_drain.c |  | `docs/VENDOR.md` |
| `SPU_HOST_STACK_BIG` | env | vendor/ps3recomp/runtime/syscalls/lv2_register.c |  |  |
| `SPU_IBCOV` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  |  |
| `SPU_IMAGE_DIAG` | env | vendor/ps3recomp/runtime/ppu/ppu_sysprx.cpp |  |  |
| `SPU_IMG_DUMP` | env | vendor/ps3recomp/runtime/syscalls/lv2_register.c |  |  |
| `SPU_INPLACE_MERGE` | env | vendor/ps3recomp/runtime/spu/spu_inplace_merge_runtime.inc |  | `docs/OPERATIONS.md` |
| `SPU_INPLACE_MERGE_IMAGES` | env | vendor/ps3recomp/runtime/spu/spu_inplace_merge_runtime.inc |  | `docs/OPERATIONS.md` |
| `SPU_INTERP_PC_HIST` | env | vendor/ps3recomp/runtime/spu/spu_interp.c |  | `docs/VENDOR.md` |
| `SPU_INTERP_PC_HIST_WRITE` | env | vendor/ps3recomp/runtime/spu/spu_interp.c |  | `docs/VENDOR.md` |
| `SPU_INTERP_STATS` | env | src/motorstorm/pcm_cubic_adapter.cpp |  | `docs/VENDOR.md` |
| `SPU_INTERP_UNLIFTED` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  | `docs/research/NATIVE_JOB_TIMELINE.md` |
| `SPU_IRQTRACE` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  |  |
| `SPU_JOBDRAIN` | env | vendor/ps3recomp/runtime/spu/spu_drain.c |  | `docs/VENDOR.md` |
| `SPU_JOBEXEC` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  |  |
| `SPU_JOBEXEC_DUMP` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  |  |
| `SPU_JOBMOD_DISPATCH_LOG` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  | `docs/OPERATIONS.md` |
| `SPU_JOBMOD_HEADER_FNV` | env | vendor/ps3recomp/runtime/spu/spu_jobmod_identity.h |  | `docs/OPERATIONS.md` |
| `SPU_JOBMOD_STAGE_LOG` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  | `docs/VENDOR.md` |
| `SPU_JOBTRACE` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  |  |
| `SPU_JOB_DUMP` | env | vendor/ps3recomp/runtime/spu/spu_job_dump.inc |  | `docs/OPERATIONS.md` |
| `SPU_KH_MAX` | env | vendor/ps3recomp/runtime/spu/spu_interp.c |  |  |
| `SPU_KH_TRACE` | env | vendor/ps3recomp/runtime/spu/spu_interp.c |  | `docs/NATIVE_REWRITE_PLAYBOOK.md` |
| `SPU_LANE_TRACE` | env | vendor/ps3recomp/runtime/spu/spu_context.h |  | `docs/BUILDING.md` |
| `SPU_LAUNCH_QUIET_IMAGES` | env | vendor/ps3recomp/runtime/spu/spu_drain.c |  | `docs/VENDOR.md` |
| `SPU_LLARWATCH` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  |  |
| `SPU_LOCKGUARD` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  |  |
| `SPU_LOCKLINE_WAIT` | env | vendor/ps3recomp/runtime/spu/spu_coherency.c |  | `docs/VENDOR.md` |
| `SPU_LOCKSTEP` | env | vendor/ps3recomp/runtime/spu/spu_lockstep.c |  | `docs/VENDOR.md` |
| `SPU_LOCKSTEP_QUANTUM` | env | vendor/ps3recomp/runtime/spu/spu_lockstep.c |  |  |
| `SPU_LSDUMP` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  |  |
| `SPU_LSREAD_TRACE` | env | vendor/ps3recomp/runtime/syscalls/lv2_register.c |  |  |
| `SPU_LS_DUMP` | env | vendor/ps3recomp/runtime/spu/spu_workload.c |  |  |
| `SPU_LS_LOWREAD` | env | src/motorstorm/particle_bind.h |  | `docs/NATIVE_GAME.md` |
| `SPU_LS_WATCH` | env | src/motorstorm/particle_bind.h |  | `docs/NATIVE_GAME.md` |
| `SPU_MBOXTRACE` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  |  |
| `SPU_MBOX_CHAIN` | env | vendor/ps3recomp/runtime/spu/spu_raw.c |  |  |
| `SPU_MFCLIST_CAP` | env | vendor/ps3recomp/runtime/spu/spu_dma.h |  |  |
| `SPU_MFC_OKLOG` | env | vendor/ps3recomp/runtime/spu/spu_dma.h |  | `docs/VENDOR.md` |
| `SPU_MFC_REJLOG` | env | vendor/ps3recomp/runtime/spu/spu_dma.h |  |  |
| `SPU_MFC_TRACE` | env | vendor/ps3recomp/runtime/spu/spu_dma.h |  |  |
| `SPU_MISS_DUMP_IMG` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  |  |
| `SPU_MISS_DUMP_PCMIN` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  |  |
| `SPU_NATIVE_OWNED_IMAGE` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  | `docs/OPERATIONS.md` |
| `SPU_NATIVE_OWNED_JOBS` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  | `docs/OPERATIONS.md` |
| `SPU_NATIVE_OWNED_MISS_LOG` | env | vendor/ps3recomp/runtime/spu/spu_native_owned.h |  | `docs/VENDOR.md` |
| `SPU_NATIVE_POLICY_PASS` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  | `docs/OPERATIONS.md` |
| `SPU_NO_LS0_END` | env | vendor/ps3recomp/runtime/spu/spu_drain.c |  | `docs/VENDOR.md` |
| `SPU_OVL_DIAG` | env | vendor/ps3recomp/runtime/spu/spu_dma.h |  |  |
| `SPU_PCHIST` | env | src/motorstorm/particle_bind.h |  | `docs/NATIVE_REWRITE_PLAYBOOK.md` |
| `SPU_PM_CLM` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  |  |
| `SPU_PM_CLM_MAX` | env | vendor/ps3recomp/runtime/spu/spu_drain.c |  |  |
| `SPU_PM_FLOW_RESUME` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  | `docs/OPERATIONS.md` |
| `SPU_PM_GATE_TRACE` | env | vendor/ps3recomp/runtime/spu/spu_interp.c |  | `docs/OPERATIONS.md` |
| `SPU_PM_HALT_FORENSIC` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  |  |
| `SPU_PM_HOME_PASS` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  | `docs/VENDOR.md` |
| `SPU_PM_INTERP` | env | src/motorstorm/threshold_adapter.cpp |  | `docs/OPERATIONS.md` |
| `SPU_PM_NATIVE_SVC` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  | `docs/OPERATIONS.md` |
| `SPU_PM_PC_RESUME` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  | `docs/OPERATIONS.md` |
| `SPU_PM_RETIRE_GUARD` | env | vendor/ps3recomp/runtime/spu/spu_interp.c |  | `docs/OPERATIONS.md` |
| `SPU_PM_SVC_VERIFY` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  | `docs/OPERATIONS.md` |
| `SPU_PM_YIELD_RESUME` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  | `docs/OPERATIONS.md` |
| `SPU_POLLTRACE` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  |  |
| `SPU_PROBE_INTERP` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  |  |
| `SPU_PUTEA` | env | vendor/ps3recomp/runtime/spu/spu_dma.h |  |  |
| `SPU_PUTHIST` | env | vendor/ps3recomp/runtime/spu/spu_dma.h |  |  |
| `SPU_PUTLLC_WHY` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `SPU_RAW_DBG` | env | vendor/ps3recomp/runtime/spu/spu_raw.c |  |  |
| `SPU_RAW_DUMP` | env | vendor/ps3recomp/runtime/spu/spu_raw.c |  |  |
| `SPU_ROWCOV` | env | vendor/ps3recomp/runtime/spu/spu_dma.h |  |  |
| `SPU_SEED_DBG` | env | vendor/ps3recomp/runtime/syscalls/lv2_register.c |  |  |
| `SPU_SIGSTAT` | env | vendor/ps3recomp/runtime/spu/spu_raw.c |  |  |
| `SPU_SIG_STATS` | env | vendor/ps3recomp/runtime/spu/spu_workload.c |  |  |
| `SPU_SMC_HI` | env | vendor/ps3recomp/runtime/spu/spu_context.h |  |  |
| `SPU_SMC_LO` | env | vendor/ps3recomp/runtime/spu/spu_context.h |  |  |
| `SPU_SMC_WATCH` | env | src/motorstorm/particle_bind.h |  | `docs/NATIVE_GAME.md` |
| `SPU_SN_DEFER` | env | vendor/ps3recomp/runtime/spu/spu_drain.c |  | `docs/research/PARKED_MSTREAM.md` |
| `SPU_SPEED` | env | vendor/ps3recomp/runtime/syscalls/lv2_register.c |  |  |
| `SPU_STACKEA_WATCH` | env | vendor/ps3recomp/runtime/spu/spu_dma.h |  |  |
| `SPU_STAGED_MISS_DIR` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  |  |
| `SPU_STEPCAP` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  | `docs/NATIVE_REWRITE_PLAYBOOK.md` |
| `SPU_STEPTRACE` | env | vendor/ps3recomp/runtime/spu/spu_drain.c |  | `docs/VENDOR.md` |
| `SPU_STEPTRACE_FROM` | env | vendor/ps3recomp/runtime/spu/spu_drain.c |  |  |
| `SPU_SYSCALL_IMG` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  |  |
| `SPU_TAGPROBE` | env | vendor/ps3recomp/runtime/spu/spu_dma.h |  |  |
| `SPU_TAILRET` | env | vendor/ps3recomp/runtime/spu/spu_drain.c |  |  |
| `SPU_TASK_LIFECYCLE_IMAGE` | env | vendor/ps3recomp/runtime/spu/spu_task_lifecycle_trace.h |  |  |
| `SPU_TASK_LIFECYCLE_TRACE` | env | vendor/ps3recomp/runtime/spu/spu_task_lifecycle_trace.h |  |  |
| `SPU_TRACE` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  | `docs/OPERATIONS.md` |
| `SPU_TRACE_AT_WALL` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  |  |
| `SPU_TRACE_CALLS` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  | `docs/NATIVE_REWRITE_PLAYBOOK.md` |
| `SPU_TRACE_FILE` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  |  |
| `SPU_TRACE_FLOWCTX` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  |  |
| `SPU_TRACE_IMG` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  |  |
| `SPU_TRACE_MAX` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  |  |
| `SPU_VRAMPC` | env | vendor/ps3recomp/runtime/spu/spu_dma.h |  |  |
| `SPU_WALKIN_NATIVE` | env | vendor/ps3recomp/runtime/spu/spu_interp.c |  |  |
| `SPU_WATCHEA` | env | vendor/ps3recomp/runtime/spu/spu_dma.h |  |  |
| `SPU_WATCHEA_EVERY` | env | vendor/ps3recomp/runtime/spu/spu_dma.h |  |  |
| `SPU_WATCHLSA` | env | vendor/ps3recomp/runtime/spu/spu_dma.h |  |  |
| `SPU_WHOPOLLS` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  |  |
| `SPU_WORKDESC_DUMP` | env | vendor/ps3recomp/runtime/syscalls/lv2_register.c |  |  |
| `SPU_WORKDESC_HDR` | env | vendor/ps3recomp/runtime/syscalls/lv2_register.c |  |  |
| `SPU_WORKER_TRACE` | env | vendor/ps3recomp/runtime/spu/spu_lifted_job.h |  |  |
| `SPU_WP` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  | `docs/OPERATIONS.md` |
| `SUBVP_DBG` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `SUBVP_RTT` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `SURFDBG` | env | vendor/ps3recomp/libs/video/rsx_commands.c |  |  |
| `SYNC_QTRACE` | env | vendor/ps3recomp/libs/sync/cellSync.c |  |  |
| `SYNC_TRACE` | env | vendor/ps3recomp/libs/sync/cellSync.c |  |  |
| `SYNC_WATCH` | env | vendor/ps3recomp/libs/sync/cellSync.c |  |  |
| `SYS_HEAP_DBG` | env | vendor/ps3recomp/libs/system/sysPrxForUser.c |  |  |
| `SYS_RSX_DBG` | env | vendor/ps3recomp/libs/video/sys_rsx.c |  |  |
| `SYS_RSX_DMACTL_OFF` | env | vendor/ps3recomp/libs/video/sys_rsx.c |  |  |
| `TCONST_ALL` | env | vendor/ps3recomp/libs/video/rsx_commands.c |  |  |
| `TCONST_DBG` | env | vendor/ps3recomp/libs/video/rsx_commands.c |  |  |
| `TCONST_FIFO` | env | vendor/ps3recomp/libs/video/cellGcmSys.c |  |  |
| `TCONST_MAX` | env | vendor/ps3recomp/libs/video/rsx_commands.c |  |  |
| `TEXFMTDBG` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `TEXUP_DBG` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `TEX_AVGDBG` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `TEX_BINDDBG` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `TEX_BUDGET` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `TEX_HILITE` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `TEX_MARKEMPTY` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `TEX_NOCACHE` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `TEX_OFF_BIAS` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `TEX_PROBE` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `TEX_RAWDBG` | env | vendor/ps3recomp/libs/video/rsx_texture_capture.h |  |  |
| `TEX_RAWDBG_DIR` | env | vendor/ps3recomp/libs/video/rsx_texture_capture.h |  |  |
| `TEX_REMAP` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `TEX_REMAP_ID` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `TEX_RESOLVE_AUTO` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `TEX_RGBA` | env | vendor/ps3recomp/libs/video/rsx_texture_layout.c |  |  |
| `TEX_SAVE` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `TEX_SRCDBG` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `TTY_BT` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `TTY_NO_DEDUPE` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `VDATA_DBG` | env | vendor/ps3recomp/libs/video/rsx_commands.c |  |  |
| `VDEC_TRACE` | env | vendor/ps3recomp/libs/codec/cellVdec.c |  | `docs/research/GRAPHICS_AUDIO.md` |
| `VP_ATTRS` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `VP_ATTRS_DUMP` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `VP_ATTRS_FP` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `VP_BYPASS` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  | `docs/VENDOR.md` |
| `VP_DUMP` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `VP_FIXPROJ` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  | `docs/VENDOR.md` |
| `VP_MVP` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `VP_NOFIXPROJ` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  | `docs/VENDOR.md` |
| `VP_NOFREQ` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  | `docs/VENDOR.md` |
| `VP_PROBE` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `VP_START_OFF` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `VP_SUBMIT` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `VP_TESTTRI` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  | `docs/VENDOR.md` |
| `VP_W_ONE` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `VRAMSCAN` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `VRAMSCAN_BASE` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  |  |
| `VTX_DUMP` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  | `docs/VENDOR.md` |
| `VTX_POS` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c |  | `docs/VENDOR.md` |
| `VTX_TYPEDBG` | env | vendor/ps3recomp/libs/video/rsx_vertex_fetch.c |  |  |
| `WAITBT_EVERY` | env | vendor/ps3recomp/runtime/syscalls/sys_event.c |  |  |
| `WWS_KICK` | env | vendor/ps3recomp/libs/audio/cellAudio.c |  |  |
| `YDKJ_ASSERTBT` | env | vendor/ps3recomp/runtime/syscalls/lv2_register.c |  |  |
| `YDKJ_CRIBT` | env | vendor/ps3recomp/runtime/syscalls/lv2_register.c |  |  |
| `YDKJ_CRI_CHAIN` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  |  |
| `YDKJ_CRI_CREATE_OK` | env | vendor/ps3recomp/runtime/ppu/ppu_hle.cpp |  |  |
| `YDKJ_CRI_EVFLAG` | env | vendor/ps3recomp/runtime/ppu/ppu_hle.cpp |  |  |
| `YDKJ_CRI_GATE1TRACE` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  | `docs/NATIVE_REWRITE_PLAYBOOK.md` |
| `YDKJ_CRI_RESUME` | env | vendor/ps3recomp/runtime/spu/spu_workload.c |  |  |
| `YDKJ_CRI_TASKSET` | env | vendor/ps3recomp/runtime/spu/spu_workload.c |  |  |
| `YDKJ_CRI_WAKE` | env | vendor/ps3recomp/runtime/spu/spu_workload.c |  |  |
| `YDKJ_DMA_IMG` | env | vendor/ps3recomp/runtime/spu/spu_dma.h |  |  |
| `YDKJ_E60` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  |  |
| `YDKJ_EVFLAG_DIR` | env | vendor/ps3recomp/runtime/ppu/ppu_hle.cpp |  |  |
| `YDKJ_EVFLAG_INIT` | env | vendor/ps3recomp/runtime/ppu/ppu_hle.cpp |  |  |
| `YDKJ_EVT_LENIENT` | env | vendor/ps3recomp/runtime/syscalls/sys_event.c |  | `docs/VENDOR.md` |
| `YDKJ_FAKECOMPLETE` | env | vendor/ps3recomp/runtime/syscalls/sys_event.c |  |  |
| `YDKJ_FORCEATTR` | env | vendor/ps3recomp/runtime/ppu/ppu_hle.cpp |  |  |
| `YDKJ_FORCE_HLE` | env | vendor/ps3recomp/runtime/ppu/ppu_hle.cpp |  |  |
| `YDKJ_G1_CTX` | env | vendor/ps3recomp/runtime/spu/spu_workload.c |  |  |
| `YDKJ_G1_LSPAT` | env | vendor/ps3recomp/runtime/spu/spu_workload.c |  |  |
| `YDKJ_GUARD_INST` | env | vendor/ps3recomp/runtime/syscalls/lv2_register.c |  |  |
| `YDKJ_GUESTINIT` | env | vendor/ps3recomp/runtime/ppu/ppu_hle.cpp |  |  |
| `YDKJ_GUESTINIT_CRI` | env | vendor/ps3recomp/runtime/ppu/ppu_hle.cpp |  |  |
| `YDKJ_HANDLERFIX` | env | vendor/ps3recomp/libs/video/cellGcmSys.c |  |  |
| `YDKJ_HLE_DRAW` | env | vendor/ps3recomp/runtime/syscalls/sys_event.c |  |  |
| `YDKJ_INJECT_PAD` | env | vendor/ps3recomp/libs/input/cellPad.c |  |  |
| `YDKJ_INSTDUMP` | env | vendor/ps3recomp/runtime/syscalls/lv2_register.c |  |  |
| `YDKJ_KEEPGROUP` | env | vendor/ps3recomp/runtime/syscalls/lv2_register.c |  |  |
| `YDKJ_MEMFIX` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `YDKJ_MINIMAL_CTX` | env | vendor/ps3recomp/runtime/spu/spu_workload.c |  |  |
| `YDKJ_NETOFFLINE` | env | vendor/ps3recomp/runtime/ppu/ppu_hle.cpp |  |  |
| `YDKJ_NOEXIT` | env | vendor/ps3recomp/libs/system/sysPrxForUser.c |  |  |
| `YDKJ_NOHDLR` | env | vendor/ps3recomp/runtime/syscalls/sys_ppu_thread.c |  |  |
| `YDKJ_NO_CRI_CTX` | env | vendor/ps3recomp/runtime/spu/spu_workload.c |  |  |
| `YDKJ_NO_CRI_R4` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  |  |
| `YDKJ_NO_PORTROUTE` | env | vendor/ps3recomp/runtime/syscalls/sys_event.c |  | `docs/VENDOR.md` |
| `YDKJ_NO_REENTRY_ISO` | env | vendor/ps3recomp/runtime/ppu/ppu_hle.cpp |  |  |
| `YDKJ_PAD_BTN` | env | vendor/ps3recomp/libs/input/cellPad.c |  |  |
| `YDKJ_PAD_DELAY` | env | vendor/ps3recomp/libs/input/cellPad.c |  |  |
| `YDKJ_POLTRACE` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  |  |
| `YDKJ_Q23STACK` | env | vendor/ps3recomp/runtime/syscalls/sys_event.c |  | `docs/VENDOR.md` |
| `YDKJ_RDY_D2` | env | vendor/ps3recomp/runtime/syscalls/sys_event.c |  | `docs/VENDOR.md` |
| `YDKJ_RWATCH` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp |  |  |
| `YDKJ_SAVEDATA` | env | vendor/ps3recomp/runtime/ppu/ppu_hle.cpp |  |  |
| `YDKJ_SPUREADY` | env | vendor/ps3recomp/runtime/syscalls/lv2_register.c |  |  |
| `YDKJ_SPURSKERNEL` | env | vendor/ps3recomp/runtime/syscalls/lv2_register.c |  |  |
| `YDKJ_SPURS_READY` | env | vendor/ps3recomp/runtime/syscalls/sys_event.c |  |  |
| `YDKJ_SPUTASK` | env | vendor/ps3recomp/runtime/syscalls/sys_event.c |  |  |
| `YDKJ_SPU_LSDUMP` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  |  |
| `YDKJ_SPU_TRACE` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  | `docs/NATIVE_REWRITE_PLAYBOOK.md` |
| `YDKJ_STOP_HALT` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  |  |
| `YDKJ_SYNCLOG` | env | vendor/ps3recomp/runtime/syscalls/sys_cond.c |  |  |
| `YDKJ_SYSCALL_ARG` | env | vendor/ps3recomp/runtime/spu/spu_channels.c |  |  |
| `YDKJ_TUNERFIX` | env | vendor/ps3recomp/runtime/ppu/ppu_hle.cpp |  |  |

## Vendor tool environment switches

Literal `os.environ` and `os.getenv` reads in the Python tools under
`vendor/ps3recomp/tools/`.

| Name | Kind | First read | Help | First mention |
|---|---|---|---|---|
| `JT_DEBUG` | env tool | vendor/ps3recomp/tools/ppu_lifter.py |  |  |
| `LBP_JOBMOD_EXTRA_FUNCS` | env tool | vendor/ps3recomp/tools/lift_jobmods.py |  |  |
| `PS3_KEYS_FILE` | env tool | vendor/ps3recomp/tools/private_keys.py |  | `docs/BUILDING.md` |
| `PS3_USRDIR` | env tool | vendor/ps3recomp/tools/extract_jobmods.py |  |  |

## Host build variables of the scripts

Literal `os.environ` and `os.getenv` reads in the Python files under `scripts/`.
These select a host build tool or a local path of a check. They are not launcher
switches of the game.

| Name | Kind | First read | Help | First mention |
|---|---|---|---|---|
| `CC` | env host | scripts/check_compressor_block.py |  | `docs/BUILDING.md` |
| `CXX` | env host | scripts/check_ai_drive.py |  | `docs/NATIVE_GAME.md` |
| `INCLUDE` | env host | scripts/check_ppu_fp_console.py |  |  |
| `LIB` | env host | scripts/check_ppu_fp_console.py |  |  |
| `MS_HUD_PLACE` | env host | scripts/run.py |  | `docs/OPERATIONS.md` |
| `MV_CLANG` | env host | scripts/bench_spu_call_path.py |  | `docs/NATIVE_GAME.md` |
| `MV_CLANGXX` | env host | scripts/check_cpu_surface_display_rows.py |  |  |
| `MV_COMPRESSOR_IMAGE` | env host | scripts/check_compressor_block.py |  | `docs/NATIVE_GAME.md` |
| `ProgramFiles(x86)` | env host | scripts/project.py |  |  |
| `VCINSTALLDIR` | env host | scripts/check_spu_stage_probe.py |  |  |
