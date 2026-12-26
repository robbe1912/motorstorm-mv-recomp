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

Scan result: 1220 switch names in 4 tables.
515 rows have a complete mention. 705 rows have none.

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
| `--adapter` | flag | scripts/check_cpu_surface_prefetch_gpu.py:20 |  |  |
| `--against` | flag | scripts/bench_rsx_decode.py:138 | `measure the worktree decoder against this Git revision` | `docs/VENDOR.md` |
| `--align` | flag | scripts/fid_compare.py:495 | `k = 0 at GO (default), at the countdown end before the race, or as logged` | `docs/NATIVE_GAME.md` |
| `--all` | flag | scripts/gen_hle_nids.py:65 | `Register EVERY PRX module compiled into the runtime (the canonical invocation -- can't silently drop a library the way a hand-typed list can).` |  |
| `--allow-stale-lift` | flag | scripts/project.py:124 | `Allow a stale lift.json for a trial build; record its hashes. Missing manifests warn by default` | `docs/BUILDING.md` |
| `--apply` | flag | scripts/prune_latest_runs.py:156 |  | `docs/RUN_RETENTION.md` |
| `--arm-ragdoll-blend` | flag | scripts/run.py:168 | `Arm ragdoll blend: 0 to 79 holds the blend weight, the target and the step of the ragdoll feedback of the player rider at value/100 and prints one [armblend] line per game second; 80 to 100 or an empty value keeps the game values; does n...` | `docs/NATIVE_GAME.md` |
| `--arm-ragdoll-dt-plan` | flag | scripts/run.py:167 | `Arm ragdoll dt plan: 1 gives the time of the ticks that the command acts on (the plan of the Havok entry of the next frame) as dt to the ragdoll feedback of the player rider and prints one [ardtp] line per game second; requires --frame-t...` | `docs/NATIVE_GAME.md` |
| `--arm-ragdoll-dt-tick` | flag | scripts/run.py:166 | `Arm ragdoll dt tick: 1 gives one Havok tick as dt to the ragdoll feedback of the player rider and prints one [ardt] line per [arm] line of --vehicle-step-log 1; requires --physics-hz 30: with 0 every call keeps the frame time and the swi...` | `docs/NATIVE_GAME.md` |
| `--arm-ragdoll-tick-drive` | flag | scripts/run.py:169 | `Arm ragdoll tick drive: 1 gives one Havok tick as dt to the ragdoll drive of the player rider and calls the drive again at each further tick of the frame; one [armtdrive] line per game second; does not run together with MS_ARM_RAGDOLL_PE...` | `docs/NATIVE_GAME.md` |
| `--backend` | flag | scripts/check_rsx_vertex_continuation.py:129 |  |  |
| `--backend-file` | flag | scripts/check_rsx_surface_layout.py:16 |  |  |
| `--base` | flag | scripts/spu/lift_flash_codec_at_base.py:93 | `staging base, e.g. 0x32880` | `docs/BUILDING.md` |
| `--baseline` | flag | scripts/check_rsx_record_cb_extent.py:118 | `revision whose vp_record_cb is compiled for the digest comparison` | `docs/BUILDING.md` |
| `--bench` | flag | scripts/check_particle_bound_entries.py:338 | `measure lifted against native with this many passes` | `docs/VENDOR.md` |
| `--benchmark` | flag | scripts/check_fp_snapshot.py:10 |  |  |
| `--brief` | flag | scripts/fid_compare.py:503 | `no detailed jitter tables` | `docs/NATIVE_GAME.md` |
| `--build` | flag | scripts/check_pvs_kernel.py:41 | `compile the engines before the check` |  |
| `--build-dir` | flag | scripts/project.py:86 | `Build directory, absolute or relative to the project root (default build/native)` | `docs/BUILDING.md` |
| `--cache` | flag | scripts/bench_spu_call_path.py:311 | `measure the admission cache fixture of scripts/fixtures/spu_owned_cache.h in the gate of the hop loop against the worktree` |  |
| `--capture-bike` | flag | scripts/run.py:61 | `Prepare bike observer; arm with the owned bike/arm.txt before observed input` | `docs/OPERATIONS.md` |
| `--capture-burst-frames` | flag | scripts/run.py:74 | `Opt-in once-only consecutive presented-frame burst, 1..120; arm via run-local capture-burst.arm` | `docs/OPERATIONS.md` |
| `--capture-havok` | flag | scripts/run.py:59 | `Existing Havok plus graphics/audio diagnostic profile` | `docs/OPERATIONS.md` |
| `--capture-havok-only` | flag | scripts/run.py:60 | `Enable only the existing Havok observer, without graphics/audio probes` | `docs/OPERATIONS.md` |
| `--capture-jobs` | flag | scripts/project.py:123 | `Build bounded atomic, SPU execution, scheduler and verified queue-call capture` | `docs/NATIVE_REWRITE_PLAYBOOK.md` |
| `--capture-menu` | flag | scripts/run.py:73 | `Internal menu frames for screen-gated PAD_FILE reproduction; no desktop capture` | `docs/OPERATIONS.md` |
| `--capture-on-pad` | flag | scripts/run.py:75 | `Arm capture burst in native code when PAD_FILE consumes a matching button mask` | `docs/OPERATIONS.md` |
| `--capture-textures` | flag | scripts/run.py:63 | `Bounded run-local compressed source snapshots; adds observer overhead` | `docs/OPERATIONS.md` |
| `--case-index` | flag | scripts/check_native_world_properties.py:43 | `explore just one case (0..511); mutation controls omitted` | `docs/NATIVE_WORLD_PROPERTIES.md` |
| `--cc` | flag | scripts/check_native_shadow_pass.py:629 |  | `docs/BUILDING.md` |
| `--character-per-tick` | flag | scripts/run.py:183 | `Character update per tick of issue 333: 1 runs CharacterSystem::Update once per Havok tick with the time of that tick, and the call of the game is a no-op in a frame with a tick; one [chartick] line per second; requires --physics-hz 30 w...` | `docs/NATIVE_GAME.md` |
| `--character-sync-per-tick` | flag | scripts/run.py:184 | `Character sync per tick of issue 333: 1 runs MotorStormRender::SyncWorldTransforms 0x0026C4F8 before the character update of each Havok tick (the order of the console: step, sync, update); requires --character-per-tick 1; counters syncs=...` | `docs/NATIVE_GAME.md` |
| `--check` | flag | scripts/list_switches.py:900 | `compare docs/reference/SWITCHES.md with the scan and exit 1 on a difference` | `docs/BUILDING.md` |
| `--chunk` | flag | scripts/check_pvs_kernel.py:39 | `jobs per engine process` |  |
| `--cnk` | flag | scripts/analysis/audit_ms1_asset_names.py:19 |  | `docs/BUILDING.md` |
| `--code-end` | flag | scripts/spu/lift_flash_codec_at_base.py:96 | `passed through: trims data-tail pseudo-functions` | `docs/BUILDING.md` |
| `--compiler` | flag | scripts/check_compressor_block.py:48 |  | `docs/NATIVE_REWRITE_PLAYBOOK.md` |
| `--compiler-style` | flag | scripts/check_native_world_properties.py:45 | `compiler command syntax; Windows MinGW clang++ can use gnu` | `docs/NATIVE_WORLD_PROPERTIES.md` |
| `--configure-only` | flag | scripts/project.py:72 |  |  |
| `--count` | flag | scripts/check_ppu_fp_console.py:410 |  |  |
| `--cpu` | flag | scripts/bench_spu_call_path.py:309 | `pin the thread to this CPU (default: no affinity)` |  |
| `--cpu-surface-fast` | flag | scripts/run.py:104 | `Serve current-generation CPU surface reads on the calling thread (default 0); 1 enables the fast path` | `docs/OPERATIONS.md` |
| `--cpu-surface-flush` | flag | scripts/run.py:129 | `Submit recorded writes needed by queued CPU reads at the next draw boundary or idle pump` | `docs/VENDOR.md` |
| `--cpu-surface-prompt` | flag | scripts/run.py:128 | `Prompt disjoint CPU surface reads; default preserves backend policy, 0 uses batch-end service` | `docs/VENDOR.md` |
| `--cpu-surface-snapshot-fast` | flag | scripts/run.py:105 | `Serve a snapshot CPU read on the calling thread when no recorded draw targets its range and its surfaces are current (default 0: wait for the renderer FIFO boundary)` | `docs/OPERATIONS.md` |
| `--cpu-surface-stale` | flag | scripts/run.py:106 | `RSX surface offsets (hex, comma separated, up to 4) whose CPU read returns the last completed copy while the renderer reads the current frame behind it; pass the exposure target 02A30480 (default: every read waits for the current frame)` | `docs/OPERATIONS.md` |
| `--d3d12-debug` | flag | scripts/run.py:93 | `Explicit API validation selection; default preserves build policy and assertions stay enabled` | `docs/OPERATIONS.md` |
| `--dat` | flag | scripts/analysis/audit_ms1_asset_names.py:18 |  | `docs/BUILDING.md` |
| `--days` | flag | scripts/prune_runs.py:221 |  |  |
| `--dead-m` | flag | scripts/fid_compare.py:500 | `dead bands of the jitter tables in m` | `docs/NATIVE_GAME.md` |
| `--deck-csv` | flag | scripts/check_rsx_native_pass.py:337 | `rsx_draws.csv of the Deck run` |  |
| `--deg` | flag | scripts/fid_compare.py:499 | `limit of an orientation difference in degrees` | `docs/NATIVE_GAME.md` |
| `--depth-observer` | flag | scripts/native_game_binding.py:768 |  | `docs/NATIVE_GAME.md` |
| `--device` | flag | scripts/check_rsx_clip.py:41 | `Explicit test device; WARP supports CI, hardware has no fallback` | `docs/BUILDING.md` |
| `--disc` | flag | scripts/project.py:70 |  | `docs/BUILDING.md` |
| `--dma` | flag | scripts/spu_job_dump.py:200 | `list the DMA records of each job` | `docs/OPERATIONS.md` |
| `--drain-overlap` | flag | scripts/run.py:135 | `Overlap recording with a submitted capacity batch; default preserves backend policy` | `docs/OPERATIONS.md` |
| `--dump` | flag | scripts/check_spu_dma_hash.py:22 |  | `docs/BUILDING.md` |
| `--dynamic-fps` | flag | scripts/run.py:114 | `1: MS_DYNAMIC_FPS=1 selects the 240 Hz grid, vehicle sub-steps 8 (experimental) and vehicle sub-step uncap unless overridden; the launch stops when the environment holds MS_FIXED_STEP; 0 keeps defaults (default unset)` | `docs/OPERATIONS.md` |
| `--eager-surface` | flag | scripts/run.py:103 | `Add an RSX surface offset (hex) to the eager list; repeatable, needs --eager-surface-submit 1, 3 extra offsets at most` | `docs/OPERATIONS.md` |
| `--eager-surface-submit` | flag | scripts/run.py:102 | `Submit the batch as soon as the game stops drawing into the race exposure target (02A30480), ahead of its coherent CPU read (default 0: submit at the read or frame end)` | `docs/OPERATIONS.md` |
| `--elf` | flag | scripts/analysis/audit_ms1_asset_names.py:17 |  | `docs/BUILDING.md` |
| `--exe` | flag | scripts/analyze_native_stacks.py:35 |  |  |
| `--exe-sha` | flag | scripts/analyze_native_stacks.py:36 |  |  |
| `--executable` | flag | scripts/run.py:53 | `Executable with its adjacent build_identity.json` | `docs/OPERATIONS.md` |
| `--execution-profile` | flag | scripts/run.py:54 | `Runtime policy; toolkit-default explicitly starts a fresh baseline` | `docs/OPERATIONS.md` |
| `--expect-failure` | flag | scripts/check_spurs_guest_fields.py:44 | `Require all three original-store regressions` | `docs/BUILDING.md` |
| `--extra-funcs-file` | flag | scripts/spu/lift_ms1_jobmods.py:206 | `JSON {module name: [LS address, ...]} of extra function entries (default: jobmod_extra_funcs.json next to this script; pass an empty string to lift with the heuristics alone)` |  |
| `--extract` | flag | scripts/analysis/audit_ms1_asset_names.py:20 |  | `docs/BUILDING.md` |
| `--fastmem-count` | flag | scripts/run.py:120 | `1: PPU_FM_COUNT=1 turns on the call counter of the PPU fast memory accessors (a diagnostic: it costs speed); 0: default` | `docs/OPERATIONS.md` |
| `--fastmem-gate` | flag | scripts/run.py:119 | `1: the PPU fast memory paths run (default); 0: PPU_FM=0 sends each guest memory access of the lifted code through the out-of-line family` | `docs/NATIVE_GAME.md` |
| `--fastmem-header` | flag | scripts/check_rsx_cpu_surface.py:34 |  |  |
| `--fastmem-spin-detector` | flag | scripts/run.py:118 | `0: PPU_FM_SPINDET=0 turns the fast memory spin detector off (default); 1: the detector runs` | `docs/OPERATIONS.md` |
| `--fetch-historical` | flag | scripts/check_runtime_profile.py:1537 | `Fetch the pinned capability source when reachable; otherwise its test skips explicitly` | `docs/OPERATIONS.md` |
| `--ffmpeg` | flag | scripts/project.py:70 |  | `docs/BUILDING.md` |
| `--fidelity-log` | flag | scripts/run.py:177 | `Physics fidelity test: 1 prints one [fid] line per tick of the world step with the vehicles, the riders and the chase camera (MS_FIDELITY_LOG=1); k is 0 at the countdown end; use scripts/fid_compare.py on two runs` | `docs/NATIVE_GAME.md` |
| `--fixture` | flag | scripts/check_job_wait_spin.py:212 |  |  |
| `--flip-min-interval-us` | flag | scripts/run.py:134 | `With --prompt-flip or --fps-limit: shortest gap in us between two flip completions at the take, 0..100000; 0 lifts the 59.94 Hz cap at the take (default unset: one vblank period)` | `docs/OPERATIONS.md` |
| `--fork` | flag | scripts/check_spu_float_fast.py:199 | `Checkout of the fork to check next to the vendor tree` |  |
| `--format` | flag | scripts/analysis/cpu_surface_report.py:201 |  | `docs/CPU_SURFACE_REPORT.md` |
| `--fps-limit` | flag | scripts/run.py:132 | `Limit to 1..240 guest frames a second: an early flip waits until 1/N s passed since the previous present (0 = off, the default)` | `docs/OPERATIONS.md` |
| `--fps-limit-grid` | flag | scripts/run.py:133 | `With --fps-limit: hold flips to a deadline grid of 1/N s, so the wake and take latency after each deadline does not lengthen the period (a frame later than 1/8 period restarts the grid)` | `docs/OPERATIONS.md` |
| `--frame-ticks` | flag | scripts/run.py:116 | `0 (default): keeps the measured game time; 1: with --physics-hz 30 the game time of a frame is the whole 30 Hz ticks that Havok runs (MS_FRAME_TICKS=1), so animation, IK and camera step with the vehicle; no effect without --physics-hz 30` | `docs/NATIVE_GAME.md` |
| `--frame-time` | flag | scripts/native_game_binding.py:770 | `Bind the measured game step, race countdown and UI step` | `docs/NATIVE_GAME.md` |
| `--functions` | flag | scripts/check_ppu_jumptables.py:258 | `function list of the lift (named.functions.json); default: the header` |  |
| `--gcm-sync-wait` | flag | scripts/run.py:126 | `1: the main thread waits for the reference publish of the renderer instead of spinning in sys_timer_usleep (GCM sync wait), the default; 0: GCM_SYNC_WAIT=0 keeps the spin` | `docs/NATIVE_GAME.md` |
| `--generated` | flag | scripts/check_character_tick.py:435 | `lifted tree, the directory that holds ppu_recomp.h` | `docs/NATIVE_GAME.md` |
| `--gpu` | flag | scripts/check_rsx_surface_fence.py:10 |  | `docs/NATIVE_GAME.md` |
| `--gpu-clock` | flag | scripts/run.py:95 | `SteamOS only, opt-in: hold the GPU at this manual clock for the game session (steamosctl, 100..2000). The automatic performance level returns on every exit path. Refused without steamosctl` | `docs/OPERATIONS.md` |
| `--hardware` | flag | scripts/check_rsx_headless.py:940 | `Use default hardware adapter instead of WARP.` |  |
| `--harness` | flag | scripts/check_spurs_wait_priority.py:280 |  |  |
| `--havok-threads` | flag | scripts/native_game_binding.py:772 |  | `docs/BUILDING.md` |
| `--header` | flag | scripts/check_bike_observer.py:66 | `Observer header; use a private old copy to demonstrate the original failure` |  |
| `--headless` | flag | scripts/run.py:96 | `Run D3D12 offscreen without a Win32 window or DXGI swap chain (RSX_HEADLESS=1)` | `docs/VENDOR.md` |
| `--help` | flag | argparse (automatic option) | `show this help message and exit` | `docs/BUILDING.md` |
| `--historical-backend` | flag | scripts/check_rsx_texture_gpu.py:19 |  |  |
| `--historical-discovery` | flag | scripts/check_spu_load_bias.py:29 |  |  |
| `--historical-helper` | flag | scripts/check_spu_shufb_dispatch.py:21 | `Actual old spu_helpers.h: values must pass but admission must fail` | `docs/VENDOR.md` |
| `--historical-lifter` | flag | scripts/check_spu_call_boundaries.py:11 |  |  |
| `--historical-runtime` | flag | scripts/check_runtime_profile.py:1536 |  | `docs/OPERATIONS.md` |
| `--historical-source` | flag | scripts/check_rsx_perf_accounting.py:63 |  | `docs/VENDOR.md` |
| `--historical-source-root` | flag | scripts/check_spu_native_owned.py:12 |  |  |
| `--historical-surface` | flag | scripts/check_rsx_surface_fence.py:10 |  |  |
| `--image` | flag | scripts/check_compressor_block.py:47 |  | `docs/NATIVE_GAME.md` |
| `--images` | flag | scripts/spu/extract_ms1_named.py:240 | `also place the wrapped PM ELF beside the class-A SPU ELFs` | `docs/BUILDING.md` |
| `--index` | flag | scripts/analysis/audit_ms1_asset_names.py:16 |  | `docs/BUILDING.md` |
| `--iterations` | flag | scripts/check_spu_stage_probe.py:639 |  | `docs/VENDOR.md` |
| `--jitter-only` | flag | scripts/fid_compare.py:502 | `only the jitter lines of one or two runs` |  |
| `--job-capture-execution-pc` | flag | scripts/run.py:80 | `Retain execution events matching a raw source or target SPU PC; repeat up to 32 times` | `docs/OPERATIONS.md` |
| `--job-capture-seconds` | flag | scripts/run.py:79 | `Open capture for 0.05..5 seconds after the independently observed replay target` | `docs/OPERATIONS.md` |
| `--job-dump` | flag | scripts/run.py:170 | `Diagnostic: SPU_JOB_DUMP of the runtime, a dump of jobs that enter ENTRY of image IMAGE (at most MAX jobs, 64 by default; EVERY n-th job) into DIR inside this worktree temp directory; slows SPU threads, do not time that run` | `docs/OPERATIONS.md` |
| `--job-wait` | flag | scripts/native_game_binding.py:764 |  |  |
| `--job-wait-spin-us` | flag | scripts/run.py:185 | `Spin on the CPU for this many microseconds at the start of each marker wait of the game, before its first blocking step; 0 keeps the timer step (default 0)` | `docs/OPERATIONS.md` |
| `--jobmod-dispatch-log` | flag | scripts/run.py:147 | `Diagnostic: log the first 16 and every 64th native job transfer a lift serves ([pm-jobmod] DISPATCH resolver=lift); slows SPU threads` | `docs/OPERATIONS.md` |
| `--jobmod-header-fnv` | flag | scripts/run.py:150 | `Also identify staged job images by their declared C0DEC0DE span, ignoring load padding` | `docs/NATIVE_REWRITE_PLAYBOOK.md` |
| `--jobmods` | flag | scripts/spu/lift_coverage.py:660 | `f'directory of jobmod_*.bin (default: {DEFAULT_JOBMODS})' (source expression)` | `docs/BUILDING.md` |
| `--jobs` | flag | scripts/check_pvs_kernel.py:38 | `number of complete jobs (default: all)` | `docs/BUILDING.md` |
| `--json` | flag | scripts/fid_compare.py:504 | `write the report to this file` | `docs/NATIVE_GAME.md` |
| `--keep` | flag | scripts/bench_rsx_fifo.py:97 | `keep the build directory` |  |
| `--keys-dir` | flag | scripts/project.py:71 | `Private headers and optional keys.json` | `docs/BUILDING.md` |
| `--label` | flag | scripts/native_pad.py:268 |  |  |
| `--launcher` | flag | scripts/check_job_wait_spin.py:210 |  |  |
| `--legacy` | flag | scripts/analysis/loadtime_report.py:123 | `Explicit conversion of old malformed kind labels; results remain historical` | `docs/research/RUNTIME.md` |
| `--level` | flag | scripts/bench_spu_call_path.py:307 |  |  |
| `--lifted` | flag | scripts/check_native_bind_auto.py:1093 | `ppu directory of a generated tree (auto-detected if omitted with --lifted)` | `docs/NATIVE_GAME.md` |
| `--lifted-only` | flag | scripts/check_native_bind_auto.py:1101 | `with --lifted: skip part 2 (the not lifted fixture builds and the adapter mutants)` | `docs/NATIVE_GAME.md` |
| `--load-hold-ticks` | flag | scripts/run.py:181 | `Physics fidelity test: 1 or more holds the end of GAME_MODE_INTRO (game flow state 9) until this many plan ticks passed since the start of the intro, so two rides start the countdown at the same tick after the entry into the intro; one [...` | `docs/NATIVE_GAME.md` |
| `--load-hold-until` | flag | scripts/run.py:182 | `Physics fidelity test: 1 or more holds the end of GAME_MODE_INTRO (game flow state 9) until the plan tick of the [fid] lines reaches this value, whatever the tick of the entry into the intro; use it when the spawn of the vehicles is at a...` | `docs/NATIVE_GAME.md` |
| `--loadtime-trace` | flag | scripts/run.py:62 | `Record bounded load-stage events in the owned run` | `docs/research/RUNTIME.md` |
| `--lto` | flag | scripts/project.py:83 | `ThinLTO: every unit of the game executable and its runtime library compiles as bitcode; --jobs also bounds the codegen jobs of the link step (measurement build; default off)` | `docs/BUILDING.md` |
| `--main` | flag | scripts/check_no_dialogs.py:170 |  |  |
| `--manifest` | flag | scripts/native_game_binding.py:762 |  |  |
| `--mask` | flag | scripts/native_pad.py:266 |  |  |
| `--max-move` | flag | scripts/pose_uniformity.py:251 | `f'a distance above this many meters between two presents or two ticks is a respawn; the tool leaves it out (default {DEFAULT_MAX_MOVE:g})' (source expression)` |  |
| `--menu-boot` | flag | scripts/native_game_binding.py:769 |  |  |
| `--menu-replay` | flag | scripts/run.py:76 | `Private observed-screen profile; normal PAD_FILE input, not a scene jump` | `docs/OPERATIONS.md` |
| `--meta` | flag | scripts/spu/extract_ms1_named.py:241 | `stable ids/names/identities (default: committed copy)` |  |
| `--min-free-commit-gib` | flag | scripts/run.py:146 | `Host free-commit reserve, 1..12 GiB (default 12); records budget and preserves other guards` | `docs/OPERATIONS.md` |
| `--min-free-physical-gib` | flag | scripts/run.py:156 | `Host free physical RAM reserve, 1..4 GiB (default 4); lower explicitly for concurrent host work` | `docs/OPERATIONS.md` |
| `--mode` | flag | scripts/native_pad.py:269 |  |  |
| `--modes` | flag | scripts/check_spu_dma_fast.py:317 | `modes of the fixture (its argument)` |  |
| `--module` | flag | scripts/check_pose_interpolation.py:943 | `another text of the module` | `docs/NATIVE_GAME.md` |
| `--module-lift` | flag | scripts/spu/lift_flash_codec_at_base.py:98 | `original module lift spu_recomp.c (extern stub source)` | `docs/BUILDING.md` |
| `--modules` | flag | scripts/spu/lift_ms1_debug_dsp.py:211 | `Comma-separated names of the modules that the dump holds (default: every module)` | `docs/BUILDING.md` |
| `--mutant` | flag | scripts/check_spu_float_fast.py:202 | `Comma separated names: only these mutants, with no build of the forms` |  |
| `--mutants` | flag | scripts/check_fp_snapshot.py:10 |  | `docs/OPERATIONS.md` |
| `--native-bind-auto` | flag | scripts/native_game_binding.py:774 | `Bind the native renderer::Technique::BindAutoParams` | `docs/NATIVE_GAME.md` |
| `--native-compressor-block` | flag | scripts/project.py:108 | `Build the native leaf of the mstream compressor block loop of SPU image 20 (default off)` | `docs/NATIVE_GAME.md` |
| `--native-depth` | flag | scripts/run.py:92 | `Experimental native depth query; requires --depth-observer and a matching native-query build` | `docs/NATIVE_GAME.md` |
| `--native-job-wait` | flag | scripts/project.py:90 | `Bind verified native cooperative dependency waits (default on)` | `docs/NATIVE_GAME.md` |
| `--native-memory-copy` | flag | scripts/native_game_binding.py:773 |  | `docs/BUILDING.md` |
| `--native-memory-copy-profile` | flag | scripts/run.py:161 | `Count the native copies and the reference calls; the [native-memory-copy] line at exit reports both; requires --native-memory-copy 1` | `docs/OPERATIONS.md` |
| `--native-owned-image` | flag | scripts/run.py:149 | `Restrict native-owned jobs to one resident SPU image ID` | `docs/OPERATIONS.md` |
| `--native-owned-jobs` | flag | scripts/run.py:148 | `Opt in to fingerprint-owned native jobs while retaining policy interpretation` | `docs/NATIVE_REWRITE_PLAYBOOK.md` |
| `--native-particle-collisions` | flag | scripts/project.py:98 | `Build the verified standalone particle-box collision batch (default off)` | `docs/NATIVE_GAME.md` |
| `--native-particle-kernel` | flag | scripts/native_game_binding.py:788 | `Bind the verified native particle command kernel of SPU image 213` | `docs/OPERATIONS.md` |
| `--native-particle-random` | flag | scripts/project.py:100 | `Build the native random generator of SPU job image 213 (default off)` | `docs/OPERATIONS.md` |
| `--native-particle-thresholds` | flag | scripts/project.py:110 | `Bind the verified particle scan (default off; runtime reference/shadow/native policy remains explicit)` | `docs/NATIVE_GAME.md` |
| `--native-pcm-cubic` | flag | scripts/project.py:96 | `Bind verified PCM cubic DSP (default off; explicit runtime reference/shadow/native mode)` | `docs/NATIVE_GAME.md` |
| `--native-policy-pass` | flag | scripts/run.py:153 | `Run the SPURS policy module compiled outside its kernel-home window while its loaded text equals the lifted image (SPU_NATIVE_POLICY_PASS=1, default off); changes task dispatch timing; requires --native-owned-jobs` | `docs/OPERATIONS.md` |
| `--native-pvs` | flag | scripts/native_game_binding.py:790 | `Bind the native kernel of the PVS job main of SPU image 210` | `docs/OPERATIONS.md` |
| `--native-shadow-pass` | flag | scripts/native_game_binding.py:776 | `Bind the native shadow pass producer hooks of issue 333` | `docs/NATIVE_GAME.md` |
| `--native-vehicle-batch` | flag | scripts/native_game_binding.py:786 | `Bind the PPU vehicle batch process/wait hooks and SPU vehicle template capture` | `docs/NATIVE_GAME.md` |
| `--native-vehicle-update` | flag | scripts/native_game_binding.py:784 | `Bind the verified vehicle update of SPU image 219` | `docs/OPERATIONS.md` |
| `--native-visibility` | flag | scripts/project.py:92 | `Bind verified visibility prototype (default off; reference execution remains the runtime default)` | `docs/BUILDING.md` |
| `--native-visibility-batch` | flag | scripts/project.py:94 | `Build the debug-US native visibility batch trial (default off)` | `docs/OPERATIONS.md` |
| `--native-world-transforms` | flag | scripts/project.py:88 | `Bind verified native hierarchy work (default on; selected debug-US ELF only)` |  |
| `--no-frame-time` | flag | scripts/project.py:122 | `Bind the measured game step, race countdown and UI step` | `docs/BUILDING.md` |
| `--no-menu-boot` | flag | scripts/project.py:114 | `Boot supported original targets directly to PLAY` | `docs/OPERATIONS.md` |
| `--no-mutants` | flag | scripts/check_no_dialogs.py:171 | `run the audit and the fixture only` |  |
| `--no-native-compressor-block` | flag | scripts/project.py:108 | `Build the native leaf of the mstream compressor block loop of SPU image 20 (default off)` |  |
| `--no-native-job-wait` | flag | scripts/project.py:90 | `Bind verified native cooperative dependency waits (default on)` | `docs/BUILDING.md` |
| `--no-native-particle-collisions` | flag | scripts/project.py:98 | `Build the verified standalone particle-box collision batch (default off)` |  |
| `--no-native-particle-kernel` | flag | scripts/project.py:104 | `Build the verified native particle command kernel of SPU image 213 (default off)` |  |
| `--no-native-particle-random` | flag | scripts/project.py:100 | `Build the native random generator of SPU job image 213 (default off)` |  |
| `--no-native-particle-thresholds` | flag | scripts/project.py:110 | `Bind the verified particle scan (default off; runtime reference/shadow/native policy remains explicit)` |  |
| `--no-native-pcm-cubic` | flag | scripts/project.py:96 | `Bind verified PCM cubic DSP (default off; explicit runtime reference/shadow/native mode)` |  |
| `--no-native-pvs` | flag | scripts/project.py:106 | `Build the native kernel of the PVS job main of SPU image 210 (default off)` |  |
| `--no-native-vehicle-update` | flag | scripts/project.py:102 | `Build the verified native vehicle update kernel of SPU image 219 (default off)` |  |
| `--no-native-visibility` | flag | scripts/project.py:92 | `Bind verified visibility prototype (default off; reference execution remains the runtime default)` | `docs/BUILDING.md` |
| `--no-native-world-transforms` | flag | scripts/project.py:88 | `Bind verified native hierarchy work (default on; selected debug-US ELF only)` | `docs/BUILDING.md` |
| `--no-patches` | flag | scripts/project.py:129 | `PPU stage: lift the ELF words as they are. Default: apply scripts/analysis/patches/<ELF stem>.json when that table exists` | `docs/BUILDING.md` |
| `--no-scope` | flag | scripts/bench_spu_call_path.py:308 | `do not hold the SIMD scope around the timing loops` |  |
| `--no-spu-float-fast` | flag | scripts/project.py:78 | `0 for the SPU_FLOAT_FAST build switch: the float helpers fa, fs, fm, fma, fms and fnms keep the path before the fast forms inside a float scope, for a comparison build (default: x86 fast forms)` | `docs/BUILDING.md` |
| `--no-spu-simd` | flag | scripts/project.py:77 | `0 for the SPU_SIMD build switch: scalar bodies of rotqby, rotqbyi, cwd, cwx, fm, shufb and the local store quadword swap, for a comparison build (default: x86 SIMD forms)` | `docs/BUILDING.md` |
| `--observe` | flag | scripts/check_spurs_scheduler.py:18 | `Run actual lifecycle/admission observations` | `docs/VENDOR.md` |
| `--observer-mutants` | flag | scripts/check_spurs_scheduler.py:19 | `Reject specific observer faults (requires --observe)` | `docs/VENDOR.md` |
| `--old-tree` | flag | scripts/check_load_hold.py:513 | `run only the text audits on the files under this tree (the negative control)` | `docs/NATIVE_GAME.md` |
| `--only` | flag | scripts/check_lock_wait.py:664 | `comma list of the variant and mutant labels to run (for example on-hooks,mutant-ticket-no-recheck); default: all` |  |
| `--operations` | flag | scripts/check_job_wait_spin.py:211 |  |  |
| `--optimize` | flag | scripts/project.py:73 | `Enable native O1 optimization with symbols and assertions retained` | `docs/BUILDING.md` |
| `--optimize-guest` | flag | scripts/project.py:75 | `Use checked O2/automatic inlining for the lifted guest units; requires --optimize` | `docs/BUILDING.md` |
| `--optimize-native-game` | flag | scripts/project.py:81 | `Use checked O2/automatic inlining for the native game sources of src/motorstorm; requires --optimize` | `docs/BUILDING.md` |
| `--optimize-renderer` | flag | scripts/check_rsx_texture_gpu.py:19 | `Use checked O2 and automatic inlining for actual backend/layout` | `docs/BUILDING.md` |
| `--optimize-runtime` | flag | scripts/project.py:80 | `Use checked O2/automatic inlining for the whole ps3recomp runtime; requires --optimize` | `docs/BUILDING.md` |
| `--original-intro` | flag | scripts/run.py:77 | `Use original language/video startup for reference diagnostics` | `docs/OPERATIONS.md` |
| `--out` | flag | scripts/analysis/debug_elf_functions.py:18 |  | `docs/BUILDING.md` |
| `--out-dir` | flag | scripts/analysis/audit_ms1_asset_names.py:21 |  | `docs/BUILDING.md` |
| `--output` | flag | scripts/analyze_native_stacks.py:38 |  | `docs/WORKTREES.md` |
| `--packet` | flag | scripts/analyze_native_stacks.py:34 |  |  |
| `--pad-script` | flag | scripts/run.py:178 | `Pad presses for the native pad poll (PAD_SCRIPT): with --pad-script-clock wall, <seconds>:<mask>,... from the first poll; with plan, @k=<race tick>:<mask>[:<hold in ticks>], @c=<countdown tick>:<mask>[:<hold>] or @f=<plan frame>:<mask>[:...` | `docs/NATIVE_GAME.md` |
| `--pad-script-clock` | flag | scripts/run.py:179 | `wall (default): PAD_SCRIPT fires at seconds of the host clock; plan: PAD_SCRIPT fires on the counters of the physics plan; with --tick-pattern two rides get an input at the same tick, without it the counters follow the frame pacing of th...` | `docs/NATIVE_GAME.md` |
| `--pads` | flag | scripts/bench_spu_call_path.py:304 | `comma-separated pad sizes in bytes before spu_drain_call; the two builds are measured at each pad` |  |
| `--parallel` | flag | scripts/check_pvs_kernel.py:40 |  |  |
| `--particle-collisions` | flag | scripts/native_game_binding.py:782 | `Bind the verified particle-box collision loop of SPU image 213` |  |
| `--particle-random` | flag | scripts/native_game_binding.py:780 | `Bind the verified particle random generator of SPU image 213` |  |
| `--pcm-cubic` | flag | scripts/native_game_binding.py:767 |  |  |
| `--pdb-sha` | flag | scripts/analyze_native_stacks.py:37 |  |  |
| `--pgo-generate` | flag | scripts/project.py:84 | `Profile-guided optimization, generate step: instrument the build; the run writes raw profiles into DIR (default off)` | `docs/BUILDING.md` |
| `--pgo-use` | flag | scripts/project.py:85 | `Profile-guided optimization, use step: optimize with DIR/default.profdata, the llvm-profdata merge of the raw profiles of a --pgo-generate run (default off)` | `docs/BUILDING.md` |
| `--physics-hz` | flag | scripts/run.py:111 | `30: run complete Havok ticks at 30 Hz on measured game time (experimental, requires a --vehicle-step-log build); 0 keeps one update per frame` | `docs/NATIVE_GAME.md` |
| `--pm-native-services` | flag | scripts/run.py:151 | `Run the job manager services native jobs call (registered in src/motorstorm/spu_pm_services.cpp) compiled while their LS text is pristine; requires --native-owned-jobs` | `docs/OPERATIONS.md` |
| `--pm-svc-verify` | flag | scripts/run.py:152 | `Run each native job manager service call interpreted, then replay the compiled call on a private context and log a line at each mismatch (SPU_PM_SVC_VERIFY=1, default off); needs --pm-native-services` | `docs/OPERATIONS.md` |
| `--polls` | flag | scripts/native_pad.py:267 |  |  |
| `--pos-m` | flag | scripts/fid_compare.py:497 | `limit of a position difference in m` | `docs/NATIVE_GAME.md` |
| `--pose-interp` | flag | scripts/project.py:121 | `1 or 2 binds the nine render pose interpolation hooks of issue 333 and compiles src/motorstorm/pose_interpolation.cpp; 0, the default: no binding, no source and no definition change` | `docs/NATIVE_GAME.md` |
| `--pose-interp-log` | flag | scripts/run.py:165 | `Pose interpolation log: 1 prints one [pose] line per vehicle and present and the [pose-facts] lines of step 1, with or without --pose-interp 1; requires a matching --pose-interp 1 build` | `docs/OPERATIONS.md` |
| `--pose-interpolation` | flag | scripts/native_game_binding.py:794 | `Bind the nine pose interpolation hooks of issue 333` |  |
| `--ppu-fastmem3` | flag | scripts/project.py:76 | `1: PPU fast memory step 3, inline read accessors and alias answer of the gate (default); 0: the path before that step, for a comparison build` | `docs/BUILDING.md` |
| `--pr-head` | flag | scripts/check_rsx_vertex_continuation.py:131 |  |  |
| `--prefix` | flag | scripts/spu/lift_flash_codec_at_base.py:94 |  | `docs/BUILDING.md` |
| `--preset` | flag | scripts/launch_preset.py:81 |  | `docs/BUILDING.md` |
| `--production-only` | flag | scripts/check_spu_lane_trace.py:274 | `Skip the source mutants` |  |
| `--production-source` | flag | scripts/check_spu_fingerprint_cache.py:126 |  |  |
| `--profile-cpu-surfaces` | flag | scripts/run.py:100 | `Existing per-request CPU surface read queue, match, copy and fence diagnostics; adds timing and logging overhead` | `docs/OPERATIONS.md` |
| `--profile-flip` | flag | scripts/run.py:131 | `Record flip wait, vblank and guest delivery latency in groups of 64 waits` | `docs/OPERATIONS.md` |
| `--profile-job-waits` | flag | scripts/run.py:98 | `Record completed native marker waits with owner, caller, threshold and QPC timing; requires selected build support` | `docs/OPERATIONS.md` |
| `--profile-ppu-waits` | flag | scripts/run.py:99 | `Record the wall time of guest waits ([PPU_WAIT_PROFILE] lines: cond, semaphore, mutex, event queue, event flag)` | `docs/OPERATIONS.md` |
| `--profile-renderer` | flag | scripts/run.py:141 | `CPU renderer phases and per-batch GPU timestamps, without broad asset/Havok probes` | `docs/OPERATIONS.md` |
| `--profile-renderer-draws` | flag | scripts/run.py:142 | `Add per-draw GPU timestamps to --profile-renderer; adds timing overhead` | `docs/OPERATIONS.md` |
| `--profile-textures` | flag | scripts/run.py:97 | `Existing aggregate DX12 texture phases and cache outcomes; adds timing overhead` | `docs/OPERATIONS.md` |
| `--prompt-flip` | flag | scripts/run.py:130 | `Deliver the drained frame completion at take and wake its guest waiter at the original refresh limit` | `docs/OPERATIONS.md` |
| `--ps3recomp-dir` | flag | scripts/project.py:87 | `Selected toolkit source (default: curated vendor runtime)` | `docs/BUILDING.md` |
| `--queue-call-observation` | flag | scripts/native_game_binding.py:778 | `Observe verified queue reset/init/publication calls` |  |
| `--quick` | flag | scripts/check_spu_csflt.py:16 | `main run: the four scales 0, 5, 155 and 255 at WIDTH in every environment, and fewer random inputs (WIDTH 32 is the complete sweep at each scale)` | `docs/VENDOR.md` |
| `--ra-tool` | flag | scripts/analysis/audit_ms1_asset_names.py:15 |  | `docs/BUILDING.md` |
| `--raw` | flag | scripts/spu/lift_coverage.py:675 | `no tree marks: only the disassembly` |  |
| `--ref` | flag | scripts/bench_spu_call_path.py:302 | `measure the runtime sources of this Git revision (default: the worktree)` |  |
| `--reference` | flag | scripts/native_pad.py:264 |  |  |
| `--register` | flag | scripts/spu/lift_ms1_jobmods.py:197 |  |  |
| `--register-fn` | flag | scripts/spu/lift_ms1_jobmods.py:198 |  |  |
| `--release-crt` | flag | scripts/project.py:82 | `Link the release CRT in the Debug build (measurement build; default off)` | `docs/BUILDING.md` |
| `--replay` | flag | scripts/check_native_world_properties.py:44 | `replay a minimized WORLD_FOREST_V1 input; mutation controls omitted` | `docs/NATIVE_WORLD_PROPERTIES.md` |
| `--replay-observe-seconds` | flag | scripts/run.py:143 | `Observe after the gated replay target (default 5; overall --seconds guard still applies)` | `docs/OPERATIONS.md` |
| `--replay-screen-stride` | flag | scripts/run.py:144 | `Renderer batches between screen observations during menu replay (default 120)` | `docs/OPERATIONS.md` |
| `--repo` | flag | scripts/prune_latest_runs.py:154 |  | `docs/RUN_RETENTION.md` |
| `--reps` | flag | scripts/bench_rsx_decode.py:139 | `runs of each build and case (default 3)` | `docs/VENDOR.md` |
| `--require-lift-manifest` | flag | scripts/project.py:125 | `Stop if a PPU or SPU tree has no lift.json, even with --allow-stale-lift. Default: warn and continue` | `docs/BUILDING.md` |
| `--require-simd-code` | flag | scripts/check_spu_shufb_dispatch.py:19 | `Require an SSSE3 host and actual pshufb emission` |  |
| `--rng-pin-at-countdown` | flag | scripts/run.py:180 | `Physics fidelity test: 1 seeds the Evolution random generator at each countdown start with the constant seed of PS3_TIMEBASE_PIN=1 (evo::math::SeedRandomNumberGenerator 0x0067A8BC), so a restart starts from the seed of the first race; on...` | `docs/NATIVE_GAME.md` |
| `--roi` | flag | scripts/native_pad.py:265 | `x,y,width,height of observed text` |  |
| `--rounds` | flag | scripts/check_ppu_vmx_float.py:195 |  |  |
| `--rsx-switch` | flag | scripts/run.py:117 | `Set one RSX_* switch of the runtime (repeatable); the launch record names each switch` | `docs/OPERATIONS.md` |
| `--run` | flag | scripts/native_pad.py:263 |  |  |
| `--runs` | flag | scripts/check_spu_dma_fast.py:318 | `comma list of run names` |  |
| `--runtime` | flag | scripts/check_fp_snapshot.py:11 |  |  |
| `--samplers` | flag | scripts/check_rsx_draw_profile.py:652 |  |  |
| `--sdk` | flag | scripts/check_spu_interp_count.py:19 |  |  |
| `--seconds` | flag | scripts/run.py:52 |  | `docs/OPERATIONS.md` |
| `--seed` | flag | scripts/check_native_world_properties.py:42 |  | `docs/NATIVE_WORLD_PROPERTIES.md` |
| `--seeds` | flag | scripts/check_spu_host_diet.py:211 | `'seeds of the oracle (default %s)' % SEEDS (source expression)` |  |
| `--self-test` | flag | scripts/check_pvs_kernel_binding.py:115 | `audit the identity windows and stop` | `docs/REPOSITORY.md` |
| `--selftest` | flag | scripts/check_ppu_lift_coverage.py:220 | `plant the defects on a fixture ELF and check that the check finds them` | `docs/research/HAVOK_STEP.md` |
| `--skip-actual` | flag | scripts/check_ppu_fastmem3.py:1464 | `no build of the texts without a mutant` |  |
| `--skip-mutants` | flag | scripts/check_native_shadow_pass.py:630 |  |  |
| `--source` | flag | scripts/check_rsx_clip.py:39 |  |  |
| `--source-root` | flag | scripts/check_lock_wait.py:663 | `read each production file below this directory when it exists there` |  |
| `--speed-m` | flag | scripts/fid_compare.py:498 | `limit of a speed difference in m/s` | `docs/NATIVE_GAME.md` |
| `--spu-dma-fast` | flag | scripts/run.py:155 | `Run plain SPU MFC PUT and GET transfers on the short host path mfc_submit_fast (SPU_DMA_FAST=1, default off)` | `docs/VENDOR.md` |
| `--spu-fingerprint-cache` | flag | scripts/run.py:124 | `1: SPU_FINGERPRINT_CACHE=1 enables the per-thread exact-byte cache for SPU workload fingerprints; 0: default off` | `docs/OPERATIONS.md` |
| `--spu-float-trust-scope` | flag | scripts/project.py:79 | `1 defines SPU_FLOAT_TRUST_SCOPE=1 for every unit: the SPU float fast forms trust the mode of a float scope and skip the MXCSR probe; 0, the default: no definition, each call probes MXCSR` | `docs/BUILDING.md` |
| `--spu-generated` | flag | scripts/native_game_binding.py:796 | `Second generated tree that holds the lifted SPU images` |  |
| `--spu-getllar-wait` | flag | scripts/run.py:127 | `1: an SPU task thread that reads one unchanged guest line 1024 times again parks until a writer wakes it, the default; 0: SPU_GETLLAR_WAIT=0 keeps the busy loop` | `docs/OPERATIONS.md` |
| `--spu-inplace-merge` | flag | scripts/run.py:123 | `Opt-in scheduling experiment for image 211: skip unchanged 16-byte chunks on learned write-backs (default 0). Allocation reuse and competing writes within a changed chunk remain unsafe.` | `docs/OPERATIONS.md` |
| `--spu-interp-pc-hist` | flag | scripts/run.py:67 | `Histogram of the interpreted guest pcs per thread: [spu-pchist] lines; adds one count per interpreter step` | `docs/OPERATIONS.md` |
| `--spu-interp-pc-hist-write` | flag | scripts/run.py:68 | `Seconds between two [spu-pchist] table writes during the run; needs --spu-interp-pc-hist` | `docs/OPERATIONS.md` |
| `--spu-interp-stats` | flag | scripts/run.py:66 | `Lane interpreter and lifted-dispatch time statistics: [SPUINTERP] and [lanetime] lines once per second and thread` | `docs/research/RIDE_FRAME_BUDGET.md` |
| `--spu-lockline-wait` | flag | scripts/run.py:125 | `1: a host thread that waits for the SPU lock-line lock or for a cellSync mutex parks on WaitOnAddress after its spin budget, the default; 0: SPU_LOCKLINE_WAIT=0 keeps the spin and yield` | `docs/OPERATIONS.md` |
| `--spu-pm-home-pass` | flag | scripts/run.py:154 | `Run the SPURS policy module home window and its interrupt glue as lifted code while the loaded text equals the lifted image (SPU_PM_HOME_PASS=1, default off); requires --native-owned-jobs` | `docs/VENDOR.md` |
| `--spu-staged-miss-dir` | flag | scripts/run.py:69 | `Diagnostic: SPU_STAGED_MISS_DIR of the runtime, the directory of the local store dumps that a stage probe miss writes (at most 4 per process); DIR is under this worktree temp directory` | `docs/OPERATIONS.md` |
| `--spu-task-fingerprint-memo` | flag | scripts/run.py:185 | `1: SPU_TASK_FINGERPRINT_MEMO=1 reuses the hash of an unchanged SPU task image after an exact byte comparison on the cellSpursCreateTask path only; the other callers of the fingerprint keep the full hash; one [task-fp-memo] line per secon...` | `docs/OPERATIONS.md` |
| `--spu-task-pool` | flag | scripts/run.py:122 | `Run async SPU tasks on reused host threads instead of a new thread per task (default 0)` | `docs/OPERATIONS.md` |
| `--spurs-kernel-notify` | flag | scripts/run.py:107 | `Wake the SPURS coordinator when the game publishes job demand, instead of its periodic poll (default 0)` | `docs/OPERATIONS.md` |
| `--spurs-lanes` | flag | scripts/run.py:110 | `Lane count for each SPURS instance that requests more than one lane, in place of the count of the game; 0 keeps the count of the game (default 0)` | `docs/OPERATIONS.md` |
| `--spurs-marker-wake` | flag | scripts/run.py:109 | `End a marker wait of the game when a job list commits, in place of its 100 us timer step: 1 at each commit of a line of the waited job list, 2 only when the commit completes the waited marker (default 0)` | `docs/OPERATIONS.md` |
| `--spurs-wait-priority` | flag | scripts/run.py:108 | `Give a free SPU lane first to the workload of the job list that a marker wait of the game needs (default 0)` | `docs/OPERATIONS.md` |
| `--stage` | flag | scripts/project.py:127 |  | `docs/BUILDING.md` |
| `--stamp-existing` | flag | scripts/project.py:128 | `Lift into temp/ and compare with the existing tree; when every file is equal, write the lift.json of this lifter into the existing tree (a tree from before the manifest)` | `docs/BUILDING.md` |
| `--steps` | flag | scripts/bench_spu_call_path.py:310 | `measure one variant for each step of the path` |  |
| `--strict-nan` | flag | scripts/check_ppu_vmx_float.py:196 | `fail the -O1 SSE2 build on NaN-choice lanes too` | `docs/VENDOR.md` |
| `--submit-draws` | flag | scripts/run.py:121 | `Submit the batch at the first draw boundary holding this many draws (0 = off, the default; otherwise 16 up to the build draw-record capacity)` | `docs/OPERATIONS.md` |
| `--surface-prefetch` | flag | scripts/run.py:101 | `Copy the race feedback surfaces (deformation 01A80500, 1280x720 00A80500, exposure 02A30480) ahead of coherent CPU reads (default 0: copy on read)` | `docs/OPERATIONS.md` |
| `--syntax` | flag | scripts/check_native_atomic_observer.py:17 | `Also compile the full production SPU translation unit` | `docs/VENDOR.md` |
| `--target-cores` | flag | scripts/run.py:173 | `Physical cores with their SMT siblings for --target-profile deck (default 4)` | `docs/OPERATIONS.md` |
| `--target-cpu-scale` | flag | scripts/run.py:175 | `How many game threads of the target make one host thread, for the job CPU cap of --target-profile deck (default 2.0)` | `docs/OPERATIONS.md` |
| `--target-memory-gib` | flag | scripts/run.py:174 | `Commit limit of the game in GiB for --target-profile deck (default 8)` | `docs/OPERATIONS.md` |
| `--target-profile` | flag | scripts/run.py:172 | `Run the game inside a hardware budget: deck = 4 cores with 8 threads at about half the host clock per thread and 8 GiB of memory; none (default) applies no limit` | `docs/OPERATIONS.md` |
| `--test` | flag | scripts/fid_compare.py:505 | `run the cases with authored logs` | `docs/NATIVE_GAME.md` |
| `--texture-cache-mib` | flag | scripts/run.py:139 | `Default+upload allocation target, 0..4096 MiB; live batch pins may exceed it` | `docs/OPERATIONS.md` |
| `--texture-mips` | flag | scripts/run.py:140 | `Upload the guest mip chain below level 0 for 2D/cube textures (default 0: level 0 only)` | `docs/OPERATIONS.md` |
| `--texture-retention` | flag | scripts/run.py:136 | `Explicit reference or bounded persistent DX12 texture cache` | `docs/OPERATIONS.md` |
| `--texture-watch` | flag | scripts/run.py:137 | `With --texture-retention 1: skip re-hashing held textures whose guest pages are unwritten since the last hash (guest write watch); verify also hashes every skip and reports misses, with strict OS-write checks (default 0: hash every held ...` | `docs/OPERATIONS.md` |
| `--tick-pattern` | flag | scripts/run.py:176 | `Physics fidelity test: the ticks of each frame come from this list, cycling, such as 1 or 1,1,1,2 (MS_TICK_PATTERN); requires --physics-hz 30 with --frame-ticks 1; empty keeps the plan of the wall time; prints one [physics] pattern line` | `docs/NATIVE_GAME.md` |
| `--time` | flag | scripts/check_native_bind_auto.py:1100 | `also run the timing mode (implies --lifted)` | `docs/NATIVE_GAME.md` |
| `--timeout` | flag | scripts/quiet_run.py:194 | `seconds until a blocked command ends (exit 124); 0 for no limit` | `docs/BUILDING.md` |
| `--title` | flag | scripts/run.py:70 | `Base of the game window title: names the run and what it tests (default ps3recomp)` | `docs/OPERATIONS.md` |
| `--toc` | flag | scripts/check_ppu_jumptables.py:260 | `TOC candidates in place of the ones collected from the ELF` |  |
| `--top` | flag | scripts/analysis/loadtime_report.py:122 |  | `docs/NATIVE_REWRITE_PLAYBOOK.md` |
| `--trace-task-image` | flag | scripts/run.py:72 | `Restrict the lifecycle trace to a registered image ID` | `docs/OPERATIONS.md` |
| `--trace-task-lifecycle` | flag | scripts/run.py:65 | `Opt-in task exit/return trace, 1..4096 events per runtime component` | `docs/OPERATIONS.md` |
| `--trace-video` | flag | scripts/run.py:64 | `Video/FS/semaphore observations; adds observer overhead` | `docs/OPERATIONS.md` |
| `--tree` | flag | scripts/check_ppu_jumptables.py:255 | `directory of the lifted PPU units (default: <generated>/ppu)` | `docs/BUILDING.md` |
| `--trees` | flag | scripts/spu/lift_ms1_debug_dsp.py:210 | `Comma-separated target-specific output trees` | `docs/BUILDING.md` |
| `--update-per-tick` | flag | scripts/run.py:185 | `Update per tick of issue 333: 1 runs MotorStorm::Update 0x004EBD10 once per Havok tick of the plan of the frame, and each pass gets the time of that tick (the console ran one tick per game frame); requires --physics-hz 30 with --frame-ti...` | `docs/NATIVE_GAME.md` |
| `--vehicle-batch` | flag | scripts/run.py:113 | `Vehicle batch mode: 0 off (default); verify runs the native vehicle kernel on the host and compares the 0x1E20-byte state after the SPU wait; direct runs an eligible vehicle wave (mask 1 with one substep or mask 7 with 0..12 substeps, 1....` | `docs/NATIVE_GAME.md` |
| `--vehicle-step-log` | flag | scripts/native_game_binding.py:792 | `Bind the vehicle step rate observers of the [vstep] log` | `docs/BUILDING.md` |
| `--vehicle-substep-uncap` | flag | scripts/run.py:115 | `1: MS_VEHICLE_SUBSTEP_UNCAP=1 stores +inf in GOT 0xE915B0 so vehicle sub-steps are not capped at 8 below 30 FPS; 0 keeps the cap (default unset)` | `docs/OPERATIONS.md` |
| `--vehicle-substeps` | flag | scripts/run.py:112 | `8: MS_VEHICLE_SUBSTEPS=8 selects the count of the vehicle sub-steps of the console at each step time from 14 to 28 ms (experimental: a run shows 6, 8 or 10 iterations and a higher frame time); 0 keeps the count of the game (default unset)` | `docs/OPERATIONS.md` |
| `--vehicle-trajectory` | flag | scripts/run.py:159 | `Vehicle trajectory log: 1 prints one [vtraj] line after each 30 Hz physics clock step; requires --physics-hz 30 and a matching build with vehicle_trajectory` | `docs/OPERATIONS.md` |
| `--vendor` | flag | scripts/check_deform_cpu_buffer.py:635 | `folder of the runtime source` |  |
| `--vertex-cache` | flag | scripts/run.py:138 | `Reuse converted indexed vertex uploads whose index and vertex guest pages are unwritten since conversion (guest write watch); verify also converts 1 in 512 hits again and reports differences (default 0: convert every draw)` | `docs/OPERATIONS.md` |
| `--video-dir` | flag | scripts/check_rsx_surface_layout.py:17 |  |  |
| `--visibility` | flag | scripts/native_game_binding.py:765 |  |  |
| `--visibility-batch` | flag | scripts/native_game_binding.py:766 |  |  |
| `--vsync` | flag | scripts/run.py:94 | `Host D3D12 Present sync: 1 waits for vertical blank (default); 0 disables vsync and enables tearing when supported` | `docs/OPERATIONS.md` |
| `--warp` | flag | scripts/check_rsx_headless.py:939 | `Use the D3D12 WARP software adapter (default on Windows).` | `docs/VENDOR.md` |
| `--warp-only` | flag | scripts/check_rsx_depth_admission.py:13 |  |  |
| `--width` | flag | scripts/check_spu_csflt.py:17 | `width of the exhaustive sweeps: every magnitude below 2^width (default 32, every int32 value; without --quick the complete sweep runs at the scales 155 and 255)` | `docs/VENDOR.md` |
| `--window` | flag | scripts/analysis/cpu_surface_report.py:199 | `explicit half-open observation window in integer QPC ticks` | `docs/CPU_SURFACE_REPORT.md` |
| `--window-state` | flag | scripts/run.py:71 | `Window state of the run: shown keeps the window visible and active (default); minimized minimizes the ready window without activation; the D3D12 backend still needs a window` | `docs/OPERATIONS.md` |
| `--without-world-transforms` | flag | scripts/native_game_binding.py:763 |  |  |
| `--workload` | flag | scripts/check_spu_task_fingerprint_memo.py:255 |  |  |
| `--workload-header` | flag | scripts/check_spu_task_fingerprint_memo.py:256 |  |  |
| `--write-expected` | flag | scripts/check_native_bind_auto.py:1106 | `with --lifted: write the native digests of the lifted fixture to the expected file` | `docs/NATIVE_GAME.md` |

## Runtime environment switches

Environment names read in the C, C++ and Objective-C source of `src/` and
`vendor/ps3recomp/`, in the scanned file types `.c`, `.h`, `.cpp`, `.hpp`, `.inl`, `.inc`, `.m`, `.mm`.
`getenv`, `GetEnvironmentVariable`, the wrapper functions and macros that hand their
own name parameter to a read, such as `rsx_env_once`, `startup_option`, `option` and
`flag`, and the names held by a `const char*` constant or a name array that such a
read consumes. A row gives the earliest read of the name in its file.

| Name | Kind | First read | Help | First mention |
|---|---|---|---|---|
| `A2O_DBG` | env | vendor/ps3recomp/libs/video/cellGcmSys.c:3160 |  |  |
| `A2O_FAILDBG` | env | vendor/ps3recomp/libs/video/cellGcmSys.c:3257 |  |  |
| `ADEC_WHO` | env | vendor/ps3recomp/libs/codec/cellAdec.c:204 |  |  |
| `ALLOCPROBE` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:3064 |  |  |
| `AUDIO_MUTE` | env | vendor/ps3recomp/libs/audio/cellAudio.c:317 |  |  |
| `AUDIO_PEAK` | env | vendor/ps3recomp/libs/audio/cellAudio.c:470 |  |  |
| `AUDIO_RATE` | env | vendor/ps3recomp/libs/audio/cellAudio.c:599 |  |  |
| `AUDIO_WAV` | env | vendor/ps3recomp/libs/audio/cellAudio.c:595 |  |  |
| `BCTRL_RING` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:1085 |  |  |
| `BLENDDBG` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:3804 |  |  |
| `CAP_BIKE_ARM_FILE` | env | src/diagnostics/bike_capture.h:77 |  | `docs/OPERATIONS.md` |
| `CAP_BIKE_DIR` | env | src/diagnostics/bike_capture.h:73 |  |  |
| `CAP_HAVOK_DIR` | env | src/diagnostics/havok_capture.h:43 |  |  |
| `CELLMARK_BLINKDBG` | env | vendor/ps3recomp/libs/video/cellGcmSys.c:2779 |  |  |
| `CELLMARK_DUMP` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:12951 |  |  |
| `CELLMARK_DUMP_DIR` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:2944 |  |  |
| `CELLMARK_DUMP_EVERY` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:10021 |  |  |
| `CELLMARK_DUMP_MINDRAWS` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:9997 |  |  |
| `CELLMARK_DUMP_SKIP` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:12957 |  |  |
| `CELLMARK_HOLD` | env | vendor/ps3recomp/libs/system/sysPrxForUser.c:181 |  |  |
| `CELLMARK_IGPU` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:1763 |  |  |
| `CLEAR_RGB` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:10638 |  |  |
| `CMASK_FORCE` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:4704 |  |  |
| `CUBEDBG` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:5468 |  |  |
| `CUBEKEYDBG` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:4443 |  |  |
| `CULL_FLIP` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:4673 |  |  |
| `CULL_OFF` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:4666 |  |  |
| `CWENTRY` | env | vendor/ps3recomp/runtime/syscalls/sys_cond.c:181 |  |  |
| `D3D12_DBG` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:1701 |  | `docs/OPERATIONS.md` |
| `D3D12_IQ` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:9086 |  |  |
| `DBG_CENTER` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:6087 |  |  |
| `DBG_LOCK` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:6092 |  |  |
| `DBG_ZOOM` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:6084 |  |  |
| `DEPTH_OFF` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:4746 |  |  |
| `DRAWARGS` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:9559 |  |  |
| `DRAW_KEEP_BLEND` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:8537 |  |  |
| `DRAW_KEEP_NOCLEAR` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:8531 |  |  |
| `DRAW_KEEP_TEX` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:8523 |  |  |
| `DRAW_LAST_TEX` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:8565 |  |  |
| `DRAW_LIMIT` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:8500 |  |  |
| `DRAW_SKIP_TEX` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:8507 |  |  |
| `EMPTYTEX` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:8660 |  |  |
| `FLIP_DBG` | env | vendor/ps3recomp/libs/video/cellGcmSys.c:904 |  |  |
| `FLIP_LAT` | env | vendor/ps3recomp/libs/video/cellGcmSys.c:167 |  | `docs/VENDOR.md` |
| `FLOW_FORCE_RTCFG` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:3188 |  |  |
| `FLOW_FSDBG` | env | vendor/ps3recomp/runtime/syscalls/sys_fs.c:571 |  | `docs/OPERATIONS.md` |
| `FLOW_LOCKOK` | env | vendor/ps3recomp/libs/system/sysPrxForUser.c:547 |  |  |
| `FLOW_PSSGTRACE` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:4091 |  |  |
| `FLOW_SPURSKERNEL` | env | vendor/ps3recomp/runtime/ppu/ppu_hle.cpp:547 |  |  |
| `FLOW_TITLEFIX` | env | vendor/ps3recomp/runtime/syscalls/sys_fs.c:353 |  |  |
| `FLOW_TITLEOPEN` | env | vendor/ps3recomp/runtime/syscalls/sys_fs.c:339 |  |  |
| `FPK_DBG` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:5943 |  |  |
| `FPS_STATS` | env | vendor/ps3recomp/libs/video/rsx_fps_stats.c:117 |  |  |
| `FPS_STATS_CSV` | env | vendor/ps3recomp/libs/video/rsx_fps_stats.c:183 |  |  |
| `FP_DUMP` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:4507 |  |  |
| `FP_FORCE` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:4607 |  |  |
| `FP_KDBG` | env | vendor/ps3recomp/libs/video/rsx_fp_decompiler.c:1441 |  |  |
| `FP_KILL` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:4587 |  |  |
| `FP_LIST` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:4491 |  |  |
| `FP_OFF` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:4334 |  |  |
| `FP_ONE` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:4564 |  |  |
| `FP_PICK` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:3205 |  | `docs/NATIVE_WORKFLOW.md` |
| `FRAME_BUDGET` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:9850 |  |  |
| `FS_CALLER` | env | vendor/ps3recomp/runtime/ppu/ppu_fs.cpp:303 |  |  |
| `FS_FSTAT_CAP` | env | vendor/ps3recomp/runtime/ppu/ppu_fs.cpp:746 |  | `docs/VENDOR.md` |
| `FS_FSTAT_CAP_PATH` | env | vendor/ps3recomp/runtime/ppu/ppu_fs.cpp:747 |  |  |
| `FS_READ_ALL` | env | vendor/ps3recomp/runtime/ppu/ppu_fs.cpp:532 |  | `docs/research/GRAPHICS_AUDIO.md` |
| `FS_READ_PATH` | env | vendor/ps3recomp/runtime/ppu/ppu_fs.cpp:536 |  |  |
| `FS_STACK` | env | vendor/ps3recomp/runtime/ppu/ppu_fs.cpp:308 |  |  |
| `FS_ZERO_FILE` | env | vendor/ps3recomp/runtime/ppu/ppu_fs.cpp:210 |  |  |
| `GCM2D_DBG` | env | vendor/ps3recomp/libs/video/cellGcmSys.c:1729 |  |  |
| `GCM2D_TRACE` | env | vendor/ps3recomp/libs/video/cellGcmSys.c:1622 |  |  |
| `GCM_COMPOSITE_ROT` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:7879 |  |  |
| `GCM_COMPOSITE_RT` | env | vendor/ps3recomp/libs/video/cellGcmSys.c:2400 |  |  |
| `GCM_CTXDBG` | env | vendor/ps3recomp/libs/video/cellGcmSys.c:2195 |  |  |
| `GCM_DEFAULT_CTX_REPOINT` | env | vendor/ps3recomp/libs/video/cellGcmSys.c:3924 |  |  |
| `GCM_DRAINDBG` | env | vendor/ps3recomp/libs/video/cellGcmSys.c:2211 |  |  |
| `GCM_FIFO_COUNT` | env | vendor/ps3recomp/libs/video/rsx_fifo_run.inc:90 |  |  |
| `GCM_FIFO_KICK` | env | vendor/ps3recomp/libs/video/cellGcmSys.c:1926 |  |  |
| `GCM_FIFO_SNAP` | env | vendor/ps3recomp/libs/video/cellGcmSys.c:2246 |  |  |
| `GCM_FLIPCB_ONTICK` | env | vendor/ps3recomp/libs/video/cellGcmSys.c:458 |  |  |
| `GCM_FLIPCOUNT` | env | vendor/ps3recomp/libs/video/cellGcmSys.c:2369 |  |  |
| `GCM_FLIP_BT` | env | vendor/ps3recomp/libs/video/cellGcmSys.c:2909 |  |  |
| `GCM_FLIP_LIMIT_FPS` | env | vendor/ps3recomp/libs/video/cellGcmSys.c:227 |  | `docs/OPERATIONS.md` |
| `GCM_FLIP_LIMIT_GRID` | env | src/main.cpp:243 |  | `docs/OPERATIONS.md` |
| `GCM_FLIP_MIN_INTERVAL_US` | env | vendor/ps3recomp/libs/video/cellGcmSys.c:1152 |  | `docs/OPERATIONS.md` |
| `GCM_FLIP_NEEDS_FIFO` | env | vendor/ps3recomp/libs/video/cellGcmSys.c:1003 |  |  |
| `GCM_GET_EQ_PUT` | env | vendor/ps3recomp/libs/video/cellGcmSys.c:2743 |  |  |
| `GCM_GUEST_FB` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:8030 |  |  |
| `GCM_OBJDBG` | env | vendor/ps3recomp/libs/video/cellGcmSys.c:2271 |  |  |
| `GCM_PUMP_DBG` | env | vendor/ps3recomp/libs/video/cellGcmSys.c:1030 |  |  |
| `GCM_RATE` | env | vendor/ps3recomp/libs/video/cellGcmSys.c:2147 |  |  |
| `GCM_RECDBG` | env | vendor/ps3recomp/libs/video/cellGcmSys.c:1824 |  | `docs/VENDOR.md` |
| `GCM_REFLOG` | env | vendor/ps3recomp/libs/video/cellGcmSys.c:1844 |  |  |
| `GCM_REFPOLL` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:2263 |  |  |
| `GCM_REFPUB` | env | vendor/ps3recomp/libs/video/cellGcmSys.c:1880 |  |  |
| `GCM_SCANREF` | env | vendor/ps3recomp/libs/video/cellGcmSys.c:2224 |  |  |
| `GCM_SEMA_ACQUIRE` | env | vendor/ps3recomp/libs/video/cellGcmSys.c:2505 |  |  |
| `GCM_SUBCH1_2D` | env | vendor/ps3recomp/libs/video/cellGcmSys.c:2272 |  |  |
| `GCM_SUBCH7` | env | vendor/ps3recomp/libs/video/cellGcmSys.c:2270 |  |  |
| `GCM_SUBCH_GATE` | env | vendor/ps3recomp/libs/video/cellGcmSys.c:2273 |  |  |
| `GCM_SYNC_WAIT` | env | vendor/ps3recomp/runtime/syscalls/sys_timer.c:350 |  | `docs/NATIVE_GAME.md` |
| `GCM_VAL_WATCH` | env | vendor/ps3recomp/libs/video/cellGcmSys.c:2274 |  |  |
| `GUEST_THROTTLE_US` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:3982 |  |  |
| `HLE_BT_EVERY` | env | vendor/ps3recomp/runtime/ppu/ppu_hle.cpp:635 |  | `docs/VENDOR.md` |
| `IDXDBG` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:11212 |  |  |
| `IDX_DBG` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:3477 |  | `docs/VENDOR.md` |
| `LBP_HLE_JOBDONE` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:4720 |  |  |
| `LBP_NO_TASKSET` | env | vendor/ps3recomp/runtime/spu/spu_workload.c:1175 |  |  |
| `LBP_NO_TASKSET_LS` | env | vendor/ps3recomp/runtime/spu/spu_workload.c:976 |  |  |
| `LBP_PERSIST_LS` | env | vendor/ps3recomp/runtime/spu/spu_workload.c:595 |  |  |
| `LBP_POLICY_CTX` | env | vendor/ps3recomp/runtime/spu/spu_workload.c:1264 |  |  |
| `LBP_REAL_POLICY` | env | vendor/ps3recomp/runtime/spu/spu_workload.c:1232 |  |  |
| `LBP_SKIP_NULL_DMA` | env | vendor/ps3recomp/runtime/spu/spu_dma.h:678 |  |  |
| `LBP_SPU_SERIAL` | env | vendor/ps3recomp/runtime/spu/spu_workload.c:608 |  |  |
| `LBP_SYNC_ACK` | env | vendor/ps3recomp/runtime/spu/spu_workload.c:1855 |  |  |
| `LBP_TASK_DELAY` | env | vendor/ps3recomp/runtime/spu/spu_workload.c:1158 |  |  |
| `LBP_WS_DRAIN` | env | vendor/ps3recomp/runtime/spu/spu_workload.c:1885 |  | `docs/VENDOR.md` |
| `LD_ALIAS_DBG` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:7019 |  |  |
| `LD_BLIT_DUMP` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:3022 |  |  |
| `LD_CLEAR_TEST` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:7453 |  |  |
| `LD_DRAW_DUMP` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:5994 |  |  |
| `LD_DRAW_DUMP_EVERY` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:5995 |  |  |
| `LD_FBDBG` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:2496 |  |  |
| `LD_FORCE_A1_OPAQUE` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:1842 |  |  |
| `LD_FORCE_COL0` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:4463 |  |  |
| `LD_FORCE_GREEN` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:4437 |  |  |
| `LD_FORCE_VA` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:6809 |  |  |
| `LD_FRAME_DUMP` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:8700 |  |  |
| `LD_FRAME_DUMP_EVERY` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:8701 |  |  |
| `LD_FRAME_DUMP_FROM` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:8707 |  |  |
| `LD_HLSL_DUMP` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:4470 |  |  |
| `LD_NO_DEPTH` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:1389 |  |  |
| `LD_PLANE_DUMP` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:2292 |  |  |
| `LD_PRESENT_DBG` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:8785 |  |  |
| `LD_PS1_BUF0` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:6910 |  |  |
| `LD_PSO_DBG` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:4153 |  |  |
| `LD_RECORD` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:8760 |  |  |
| `LD_SKIP_PSO` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:6822 |  |  |
| `LD_SKIP_SAMPLING` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:6735 |  |  |
| `LD_SURF_DUMP` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:8657 |  |  |
| `LD_SURF_DUMP_FRAME` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:8658 |  |  |
| `LD_SURF_DUMP_GATE` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:8668 |  |  |
| `LD_SURF_DUMP_ON_VRAM` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:8664 |  |  |
| `LD_TEXRGBA_DUMP` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:2327 |  |  |
| `LD_TEXSRC_DBG` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:2090 |  |  |
| `LD_TEX_RACE` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:2471 |  |  |
| `LD_TRACE_PSO` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:6744 |  |  |
| `LD_TRACE_PSO_FROM` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:6754 |  |  |
| `LD_UNITS` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:6870 |  |  |
| `LD_UVDBG` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:6953 |  |  |
| `LOADTIME_TRACE` | env | vendor/ps3recomp/runtime/diag/loadtime_trace.c:71 |  |  |
| `LOADTIME_TRACE_FILE` | env | vendor/ps3recomp/runtime/diag/loadtime_trace.c:77 |  |  |
| `LOAD_DBG` | env | vendor/ps3recomp/libs/video/rsx_commands.c:685 |  |  |
| `LOCALAPPDATA` | env | vendor/ps3recomp/libs/video/rsx_shader_disk_backend.h:23 |  |  |
| `LV2_ERRDBG` | env | vendor/ps3recomp/runtime/syscalls/lv2_register.c:2603 |  |  |
| `LWM_COUNT` | env | vendor/ps3recomp/runtime/ppu/ppu_sysprx.cpp:118 |  |  |
| `MAINSPIN_WATCH` | env | vendor/ps3recomp/runtime/syscalls/threadstate_probe.c:96 |  |  |
| `MEMPEEK` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:9805 |  |  |
| `MOVIE_BIND` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:12647 |  |  |
| `MOVIE_FIND` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:5506 |  |  |
| `MSGDIALOG_ANSWER` | env | vendor/ps3recomp/libs/system/cellMsgDialog.c:218 |  |  |
| `MSGDIALOG_AUTODISMISS_MS` | env | vendor/ps3recomp/libs/system/cellMsgDialog.c:73 |  |  |
| `MSGDIALOG_NOBUTTON_WAITS` | env | vendor/ps3recomp/libs/system/cellMsgDialog.c:171 |  |  |
| `MS_ARM_RAGDOLL_BLEND` | env | src/motorstorm/vehicle_step_log.cpp:2420 |  | `docs/NATIVE_GAME.md` |
| `MS_ARM_RAGDOLL_BLEND_ZERO` | env | src/motorstorm/vehicle_step_log.cpp:1158 |  | `docs/NATIVE_GAME.md` |
| `MS_ARM_RAGDOLL_DT_PLAN` | env | src/motorstorm/update_per_tick.cpp:108 |  | `docs/NATIVE_GAME.md` |
| `MS_ARM_RAGDOLL_DT_TICK` | env | src/motorstorm/update_per_tick.cpp:108 |  | `docs/NATIVE_GAME.md` |
| `MS_ARM_RAGDOLL_PER_TICK` | env | src/motorstorm/update_per_tick.cpp:109 |  | `docs/NATIVE_GAME.md` |
| `MS_ARM_RAGDOLL_POS_LIMIT` | env | src/motorstorm/vehicle_step_log.cpp:1775 |  | `docs/NATIVE_GAME.md` |
| `MS_ARM_RAGDOLL_ROT_LIMIT` | env | src/motorstorm/vehicle_step_log.cpp:1776 |  | `docs/NATIVE_GAME.md` |
| `MS_ARM_RAGDOLL_TICK_DRIVE` | env | src/motorstorm/update_per_tick.cpp:109 |  | `docs/NATIVE_GAME.md` |
| `MS_ARM_TRACE` | env | src/motorstorm/vehicle_step_log.cpp:1136 |  | `docs/NATIVE_GAME.md` |
| `MS_BOOT_MENU` | env | src/motorstorm/menu_boot.cpp:23 |  | `docs/OPERATIONS.md` |
| `MS_CHARACTER_PER_TICK` | env | src/motorstorm/character_tick.h:115 |  | `docs/NATIVE_GAME.md` |
| `MS_CHARACTER_SYNC_PER_TICK` | env | src/motorstorm/character_tick.h:130 |  | `docs/NATIVE_GAME.md` |
| `MS_DEATH_CAM_LOG` | env | src/motorstorm/frame_time.cpp:181 |  | `docs/OPERATIONS.md` |
| `MS_DEATH_CAM_SLOWMO` | env | src/motorstorm/frame_time.cpp:194 |  | `docs/OPERATIONS.md` |
| `MS_DEPTH_OBSERVER` | env | src/motorstorm/deformation_depth_observer.cpp:278 |  | `docs/NATIVE_GAME.md` |
| `MS_DYNAMIC_FPS` | env | src/motorstorm/frame_time.cpp:85 |  | `docs/OPERATIONS.md` |
| `MS_FIDELITY_LOG` | env | src/motorstorm/physics_clock.h:118 |  | `docs/NATIVE_GAME.md` |
| `MS_FIXED_STEP` | env | src/motorstorm/frame_time.cpp:99 |  | `docs/NATIVE_GAME.md` |
| `MS_FRAME_TICKS` | env | src/motorstorm/physics_clock.h:45 |  | `docs/NATIVE_GAME.md` |
| `MS_FRAME_TIME` | env | src/motorstorm/frame_time.cpp:57 |  | `docs/BUILDING.md` |
| `MS_FRAME_TIME_LOG` | env | src/motorstorm/frame_time.cpp:168 |  | `docs/OPERATIONS.md` |
| `MS_HAVOK_THREADS` | env | src/motorstorm/havok_threads.cpp:21 |  | `docs/BUILDING.md` |
| `MS_JOB_CAPTURE_DIR` | env | src/motorstorm/job_capture_control.cpp:75 |  | `docs/OPERATIONS.md` |
| `MS_JOB_CAPTURE_EXECUTION_PCS` | env | src/motorstorm/job_capture_control.cpp:86 |  | `docs/OPERATIONS.md` |
| `MS_JOB_WAIT_SPIN_US` | env | src/motorstorm/job_wait_adapter.cpp:51 |  | `docs/OPERATIONS.md` |
| `MS_LOAD_HOLD_TICKS` | env | src/motorstorm/load_hold.h:80 |  | `docs/NATIVE_GAME.md` |
| `MS_LOAD_HOLD_UNTIL` | env | src/motorstorm/load_hold.h:87 |  | `docs/NATIVE_GAME.md` |
| `MS_MAIN_SPLIT` | env | src/motorstorm/main_split.h:379 |  | `docs/NATIVE_GAME.md` |
| `MS_NATIVE_BIND_AUTO` | env | src/motorstorm/bind_auto.cpp:1464 |  | `docs/NATIVE_GAME.md` |
| `MS_NATIVE_COMPRESSOR_BLOCK` | env | src/motorstorm/compressor_block_adapter.cpp:23 |  | `docs/NATIVE_GAME.md` |
| `MS_NATIVE_DEPTH` | env | src/motorstorm/deformation_depth_observer.cpp:295 |  |  |
| `MS_NATIVE_HIERARCHY` | env | src/motorstorm/scene_hierarchy.cpp:43 |  | `docs/NATIVE_GAME.md` |
| `MS_NATIVE_JOB_WAIT` | env | src/motorstorm/job_wait_adapter.cpp:37 |  | `docs/NATIVE_GAME.md` |
| `MS_NATIVE_JOB_WAIT_PROFILE` | env | src/motorstorm/job_wait_adapter.cpp:41 |  | `docs/NATIVE_GAME.md` |
| `MS_NATIVE_MEMORY_COPY` | env | src/motorstorm/memory_copy.cpp:24 |  | `docs/BUILDING.md` |
| `MS_NATIVE_MEMORY_COPY_PROFILE` | env | src/motorstorm/memory_copy.cpp:28 |  | `docs/NATIVE_GAME.md` |
| `MS_NATIVE_PARTICLE_COLLISIONS` | env | src/motorstorm/particle_box_collision_adapter.cpp:23 |  | `docs/OPERATIONS.md` |
| `MS_NATIVE_PARTICLE_KERNEL` | env | src/motorstorm/particle_kernel_adapter.cpp:93 |  | `docs/NATIVE_GAME.md` |
| `MS_NATIVE_PARTICLE_RANDOM` | env | src/motorstorm/particle_random_adapter.cpp:22 |  | `docs/NATIVE_GAME.md` |
| `MS_NATIVE_PARTICLE_SURFACES` | env | src/motorstorm/particle_surfaces_adapter.cpp:168 |  |  |
| `MS_NATIVE_PARTICLE_THRESHOLDS` | env | src/motorstorm/threshold_adapter.cpp:23 |  | `docs/NATIVE_GAME.md` |
| `MS_NATIVE_PCM_CUBIC` | env | src/motorstorm/pcm_cubic_adapter.cpp:40 |  |  |
| `MS_NATIVE_PVS` | env | src/motorstorm/pvs_kernel_adapter.cpp:116 |  | `docs/OPERATIONS.md` |
| `MS_NATIVE_PVS_STOP_LOG` | env | src/motorstorm/pvs_kernel_adapter.cpp:146 |  | `docs/OPERATIONS.md` |
| `MS_NATIVE_SHADOW_PASS` | env | src/motorstorm/shadow_pass.cpp:598 |  | `docs/NATIVE_GAME.md` |
| `MS_NATIVE_VEHICLE_UPDATE` | env | src/motorstorm/vehicle_update_adapter.cpp:89 |  | `docs/NATIVE_GAME.md` |
| `MS_NATIVE_VISIBILITY` | env | src/motorstorm/visibility_adapter.cpp:51 |  | `docs/BUILDING.md` |
| `MS_NATIVE_VISIBILITY_BATCH` | env | src/motorstorm/visibility_batch_adapter.cpp:34 |  | `docs/NATIVE_GAME.md` |
| `MS_NATIVE_VISIBILITY_INITIALIZE` | env | src/motorstorm/visibility_batch_adapter.cpp:317 |  | `docs/OPERATIONS.md` |
| `MS_NATIVE_VISIBILITY_OCCLUDERS` | env | src/motorstorm/visibility_batch_adapter.cpp:323 |  | `docs/OPERATIONS.md` |
| `MS_PHYSICS_HZ` | env | src/motorstorm/physics_clock.h:27 |  | `docs/NATIVE_GAME.md` |
| `MS_POSE_INTERPOLATION` | env | src/motorstorm/pose_interpolation.cpp:215 |  | `docs/NATIVE_GAME.md` |
| `MS_POSE_INTERPOLATION_DEBUG` | env | src/motorstorm/pose_interpolation.cpp:232 |  | `docs/NATIVE_GAME.md` |
| `MS_POSE_INTERPOLATION_LOG` | env | src/motorstorm/pose_interpolation.cpp:227 |  | `docs/OPERATIONS.md` |
| `MS_RAG_ANIM_HOLD` | env | src/motorstorm/vehicle_step_log.cpp:2737 |  | `docs/NATIVE_GAME.md` |
| `MS_RAG_BASE_FIRST_TICK` | env | src/motorstorm/vehicle_step_log.cpp:2737 |  | `docs/NATIVE_GAME.md` |
| `MS_RAG_NEXT_NOW` | env | src/motorstorm/vehicle_step_log.cpp:2737 |  | `docs/NATIVE_GAME.md` |
| `MS_RENDER_SPLIT` | env | src/motorstorm/main_split.h:298 |  | `docs/NATIVE_GAME.md` |
| `MS_RNG_PIN_AT_COUNTDOWN` | env | src/motorstorm/frame_time.cpp:305 |  | `docs/NATIVE_GAME.md` |
| `MS_TEST_FLIP_ARM` | env | src/main.cpp:368 |  | `docs/OPERATIONS.md` |
| `MS_TEST_FLIP_SEQUENCE` | env | src/main.cpp:366 |  | `docs/OPERATIONS.md` |
| `MS_TICK_PATTERN` | env | src/motorstorm/physics_clock.h:143 |  | `docs/NATIVE_GAME.md` |
| `MS_UPDATE_LOG` | env | src/motorstorm/update_per_tick.h:104 |  | `docs/NATIVE_GAME.md` |
| `MS_UPDATE_PER_TICK` | env | src/motorstorm/update_per_tick.cpp:98 |  | `docs/NATIVE_GAME.md` |
| `MS_VEHICLE_BATCH` | env | src/motorstorm/vehicle_batch_adapter.cpp:172 |  | `docs/NATIVE_GAME.md` |
| `MS_VEHICLE_STEP_LOG` | env | src/motorstorm/vehicle_step_log.cpp:105 |  | `docs/OPERATIONS.md` |
| `MS_VEHICLE_SUBSTEPS` | env | src/motorstorm/frame_time.cpp:121 |  | `docs/OPERATIONS.md` |
| `MS_VEHICLE_SUBSTEP_UNCAP` | env | src/motorstorm/frame_time.cpp:134 |  | `docs/OPERATIONS.md` |
| `MS_VEHICLE_TRAJECTORY` | env | src/motorstorm/vehicle_step_log.cpp:120 |  | `docs/OPERATIONS.md` |
| `MS_VEHICLE_WORKERS` | env | src/motorstorm/vehicle_batch_adapter.cpp:641 |  | `docs/NATIVE_GAME.md` |
| `MVPDBG` | env | vendor/ps3recomp/libs/video/rsx_commands.c:789 |  |  |
| `MVP_BASE` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:11509 |  |  |
| `NO_ALPHATEST` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:3972 |  | `docs/VENDOR.md` |
| `NV3089_DBG` | env | vendor/ps3recomp/libs/video/cellGcmSys.c:1537 |  |  |
| `NV3089_GATE` | env | vendor/ps3recomp/libs/video/cellGcmSys.c:1457 |  |  |
| `NV309E_BLIT` | env | vendor/ps3recomp/libs/video/cellGcmSys.c:1514 |  |  |
| `PAD_ALWAYS_CHANGE` | env | vendor/ps3recomp/libs/input/cellPad.c:1067 |  |  |
| `PAD_AUTOPRESS` | env | vendor/ps3recomp/libs/input/cellPad.c:730 |  |  |
| `PAD_FILE` | env | vendor/ps3recomp/libs/input/cellPad.c:887 |  | `docs/NATIVE_GAME.md` |
| `PAD_NO_KEYBOARD` | env | vendor/ps3recomp/libs/input/cellPad.c:154 |  |  |
| `PAD_SCRIPT` | env | vendor/ps3recomp/libs/input/cellPad.c:753 |  | `docs/NATIVE_GAME.md` |
| `PAD_SCRIPT_CLOCK` | env | vendor/ps3recomp/libs/input/cellPad.c:565 |  | `docs/NATIVE_GAME.md` |
| `PAD_STICK` | env | vendor/ps3recomp/libs/input/cellPad.c:952 |  |  |
| `PAD_SWEEP` | env | vendor/ps3recomp/libs/input/cellPad.c:967 |  |  |
| `PERF` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:756 |  | `docs/OPERATIONS.md` |
| `PM_JOBPARAMS` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:3061 |  |  |
| `POKE7` | env | vendor/ps3recomp/runtime/syscalls/sys_semaphore.c:132 |  |  |
| `POKESEM` | env | vendor/ps3recomp/runtime/syscalls/sys_semaphore.c:94 |  |  |
| `POLLSITE` | env | vendor/ps3recomp/runtime/syscalls/sys_timer.c:501 |  |  |
| `PPU_CASWATCH` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:1231 |  |  |
| `PPU_CAS_FAIL` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:1244 |  |  |
| `PPU_CSCHECK` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:3183 |  |  |
| `PPU_FM` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:2183 |  | `docs/NATIVE_GAME.md` |
| `PPU_FM_COUNT` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:2204 |  | `docs/OPERATIONS.md` |
| `PPU_FM_SPINDET` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:2199 |  | `docs/OPERATIONS.md` |
| `PPU_FORCE_READ_ADDR` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:2180 |  |  |
| `PPU_FORCE_READ_VAL` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:2360 |  |  |
| `PPU_GUARD_EA` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:4134 |  |  |
| `PPU_HOTMAP` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:1686 |  |  |
| `PPU_KEEP_EA` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:4460 |  |  |
| `PPU_NOOP_BAD_VCALL` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:3463 |  |  |
| `PPU_OPD_RECOVER` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:3397 |  |  |
| `PPU_POKE` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:4439 |  |  |
| `PPU_POKE8` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:4412 |  |  |
| `PPU_POKE_ADDR` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:946 |  |  |
| `PPU_POKE_AFTER_MS` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:4429 |  |  |
| `PPU_POKE_MS` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:931 |  |  |
| `PPU_POKE_VAL` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:930 |  |  |
| `PPU_R2GUARD` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:3184 |  |  |
| `PPU_RESV_OFF` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:1142 |  |  |
| `PPU_RESV_STORE` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:1043 |  |  |
| `PPU_RETWATCH` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:3189 |  |  |
| `PPU_RVAL` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:2180 |  |  |
| `PPU_RVAL64` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:2181 |  |  |
| `PPU_RWATCH` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:1754 |  |  |
| `PPU_SAMPLE_FRAMES` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:663 |  |  |
| `PPU_SAMPLE_PRESENT` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:661 |  |  |
| `PPU_SAMPLE_RUN` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:660 |  |  |
| `PPU_SAMPLE_START` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:662 |  |  |
| `PPU_SPINBT` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:2326 |  |  |
| `PPU_SPINYIELD` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:1843 |  |  |
| `PPU_STUCKMAX` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:3484 |  |  |
| `PPU_THREADARG` | env | vendor/ps3recomp/runtime/syscalls/sys_ppu_thread.c:629 |  |  |
| `PPU_THREADGATE` | env | vendor/ps3recomp/runtime/syscalls/sys_ppu_thread.c:656 |  |  |
| `PPU_TOCFIX` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:3194 |  |  |
| `PPU_TOCWATCH` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:3185 |  |  |
| `PPU_USLEEP_BT` | env | vendor/ps3recomp/runtime/syscalls/sys_timer.c:398 |  |  |
| `PPU_VCALL_BT` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:3469 |  |  |
| `PPU_VENEER` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:3322 |  |  |
| `PPU_WAIT_PROFILE` | env | vendor/ps3recomp/runtime/syscalls/ppu_wait_profile.h:46 |  | `docs/OPERATIONS.md` |
| `PPU_WAIT_PROFILE_MIN_US` | env | vendor/ps3recomp/runtime/syscalls/ppu_wait_profile.h:81 |  | `docs/OPERATIONS.md` |
| `PPU_WVAL` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:2181 |  |  |
| `PPU_WVAL_GATE` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:2590 |  |  |
| `PPU_WVAL_HI` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:2182 |  |  |
| `PPU_WVAL_LO` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:2181 |  |  |
| `PPU_WWATCH` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:2182 |  |  |
| `PPU_WWATCH_LEN` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:2516 |  |  |
| `PPU_WWATCH_MAX` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:2651 |  |  |
| `PPU_WW_GUARD` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:2632 |  |  |
| `PS1_EVENTS` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:9415 |  |  |
| `PS1_FBDUMP` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:9572 |  |  |
| `PS1_FBDUMP_MIN` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:9575 |  |  |
| `PS1_GP0HIST` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:9486 |  |  |
| `PS1_LOOPWATCH` | env | vendor/ps3recomp/runtime/syscalls/sys_ppu_thread.c:1105 |  |  |
| `PS1_PC` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:9303 |  |  |
| `PS1_PC_CENSUS` | env | vendor/ps3recomp/runtime/syscalls/sys_ppu_thread.c:1144 |  |  |
| `PS1_R3000_PC` | env | vendor/ps3recomp/runtime/syscalls/sys_ppu_thread.c:964 |  |  |
| `PS1_RINGDUMP` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:9537 |  |  |
| `PS1_SPINWAIT` | env | vendor/ps3recomp/runtime/syscalls/sys_ppu_thread.c:934 |  |  |
| `PS1_VRAM_READY` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:9550 |  |  |
| `PS3RECOMP_METAL_FIXED_FUNCTION` | env | vendor/ps3recomp/libs/video/rsx_metal_backend.m:3229 |  |  |
| `PS3RECOMP_METAL_FRAME_DUMP` | env | vendor/ps3recomp/libs/video/rsx_draw_engine.c:1604 |  |  |
| `PS3RECOMP_METAL_HEADLESS` | env | vendor/ps3recomp/libs/video/rsx_metal_backend.m:3178 |  |  |
| `PS3RECOMP_METAL_SHADER_DUMP` | env | vendor/ps3recomp/libs/video/rsx_metal_backend.m:628 |  |  |
| `PS3RECOMP_RSX_ENGINE` | env | vendor/ps3recomp/libs/video/rsx_draw_engine.c:1645 |  |  |
| `PS3RECOMP_SHORT_SLEEP_MIN_US` | env | vendor/ps3recomp/runtime/syscalls/sys_timer.c:78 |  |  |
| `PS3RECOMP_SPU_SIGNAL_POLL_MS` | env | vendor/ps3recomp/runtime/spu/spu_workload.c:1798 |  | `docs/VENDOR.md` |
| `PS3RECOMP_SPU_TASK_POOL` | env | vendor/ps3recomp/runtime/spu/spu_workload.c:1418 |  | `docs/OPERATIONS.md` |
| `PS3RECOMP_VM_PRESERVE_POOL_MB` | env | vendor/ps3recomp/runtime/memory/vm_watch.c:513 |  |  |
| `PS3RECOMP_VM_WRITE_WATCH` | env | vendor/ps3recomp/runtime/memory/vm_watch.c:271 |  | `docs/OPERATIONS.md` |
| `PS3RECOMP_VM_WRITE_WATCH_STRICT` | env | vendor/ps3recomp/runtime/memory/vm_watch.c:291 |  | `docs/OPERATIONS.md` |
| `PS3_ALLOCTAG` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:2737 |  |  |
| `PS3_ARGV` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:4929 |  |  |
| `PS3_BOOT_PATH` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:4916 |  |  |
| `PS3_BREADCRUMB` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:3184 |  |  |
| `PS3_CALLTRACE` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:3185 |  |  |
| `PS3_CALLTRACE_FROM` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:3187 |  |  |
| `PS3_CALLTRACE_LR` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:3186 |  |  |
| `PS3_CALLTRACE_R5` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:3186 |  |  |
| `PS3_CALLTRACE_TO` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:3187 |  |  |
| `PS3_CAMERA` | env | vendor/ps3recomp/libs/hardware/cellCamera.c:58 |  |  |
| `PS3_COND_PEEK` | env | vendor/ps3recomp/runtime/syscalls/sys_cond.c:196 |  | `docs/VENDOR.md` |
| `PS3_COND_SPURIOUS_MS` | env | vendor/ps3recomp/runtime/syscalls/sys_cond.c:210 |  | `docs/VENDOR.md` |
| `PS3_DEV_FLASH` | env | vendor/ps3recomp/runtime/syscalls/sys_fs.c:139 |  |  |
| `PS3_DISCGAME_BOOT` | env | vendor/ps3recomp/libs/system/cellSysutil.c:464 |  |  |
| `PS3_EDAT` | env | vendor/ps3recomp/libs/filesystem/edat.c:787 |  |  |
| `PS3_EVF_FORCE` | env | vendor/ps3recomp/runtime/syscalls/sys_event.c:1268 |  |  |
| `PS3_EVF_OK_IF_MISSING` | env | vendor/ps3recomp/runtime/syscalls/sys_event.c:1229 |  |  |
| `PS3_EVQSTAT` | env | vendor/ps3recomp/runtime/syscalls/sys_event.c:779 |  |  |
| `PS3_EVT_RECV` | env | vendor/ps3recomp/runtime/syscalls/sys_event.c:627 |  |  |
| `PS3_EVT_RECV_TRACE` | env | vendor/ps3recomp/runtime/syscalls/sys_event.c:42 |  | `docs/VENDOR.md` |
| `PS3_EVT_SEND_STACK` | env | vendor/ps3recomp/runtime/syscalls/sys_event.c:995 |  |  |
| `PS3_EXIT_CHAIN` | env | vendor/ps3recomp/runtime/ppu/ppu_hle.cpp:705 |  |  |
| `PS3_FRONTIER_RING` | env | vendor/ps3recomp/runtime/diag/yz_frontier_trace.c:189 |  |  |
| `PS3_FRONTIER_RING_COMPACT` | env | vendor/ps3recomp/runtime/diag/yz_frontier_trace.c:191 |  |  |
| `PS3_FRONTIER_RING_PARITY` | env | vendor/ps3recomp/runtime/diag/yz_frontier_trace.c:192 |  |  |
| `PS3_FRONTIER_RING_PATH` | env | vendor/ps3recomp/runtime/diag/yz_frontier_trace.c:190 |  |  |
| `PS3_FRONTIER_RING_TSV` | env | vendor/ps3recomp/runtime/diag/yz_frontier_trace.c:223 |  |  |
| `PS3_FSLOG` | env | vendor/ps3recomp/runtime/ppu/ppu_fs.cpp:518 |  |  |
| `PS3_FSLOG_BT` | env | vendor/ps3recomp/libs/filesystem/cellFs.c:412 |  |  |
| `PS3_FSLOG_EOF` | env | vendor/ps3recomp/runtime/ppu/ppu_fs.cpp:501 |  |  |
| `PS3_FSLOG_READS` | env | vendor/ps3recomp/runtime/ppu/ppu_fs.cpp:445 |  |  |
| `PS3_FSLOG_TOC` | env | vendor/ps3recomp/runtime/ppu/ppu_fs.cpp:541 |  |  |
| `PS3_FSTRACE` | env | vendor/ps3recomp/runtime/syscalls/sys_fs.c:556 |  |  |
| `PS3_FS_BLOCK_SIZE` | env | vendor/ps3recomp/runtime/ppu/ppu_fs.cpp:607 |  |  |
| `PS3_HDD0_ROOT` | env | vendor/ps3recomp/libs/system/cellGame.c:72 |  |  |
| `PS3_HLE_ARGS` | env | vendor/ps3recomp/runtime/ppu/ppu_hle.cpp:688 |  |  |
| `PS3_HLE_PTRCHECK` | env | vendor/ps3recomp/runtime/ppu/ppu_hle.cpp:754 |  |  |
| `PS3_HLE_TRACE` | env | vendor/ps3recomp/runtime/ppu/ppu_hle.cpp:675 |  |  |
| `PS3_HLE_UNRESOLVED` | env | vendor/ps3recomp/runtime/ppu/ppu_hle.cpp:187 |  |  |
| `PS3_ICALL_GATE` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:3183 |  |  |
| `PS3_ICALL_TRACE` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:3239 |  |  |
| `PS3_LWMUTEX_TRACE` | env | vendor/ps3recomp/runtime/ppu/ppu_sysprx.cpp:168 |  | `docs/VENDOR.md` |
| `PS3_MEMTRACE` | env | vendor/ps3recomp/runtime/ppu/ppu_sysprx.cpp:523 |  |  |
| `PS3_MILESTONE_OUT` | env | vendor/ps3recomp/runtime/milestone.c:104 |  |  |
| `PS3_NET_ONLINE` | env | vendor/ps3recomp/libs/network/cellNetCtl.c:47 |  |  |
| `PS3_NO_AUDIO` | env | vendor/ps3recomp/libs/audio/cellAudio.c:718 |  |  |
| `PS3_NO_GUEST_PTR_TRAP` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:138 |  |  |
| `PS3_NO_JOBCHAIN` | env | vendor/ps3recomp/libs/spurs/cellSpurs.c:3257 |  |  |
| `PS3_NO_SAIL` | env | vendor/ps3recomp/libs/codec/cellSail.c:507 |  |  |
| `PS3_NO_SPURS_PM` | env | vendor/ps3recomp/libs/spurs/cellSpurs.c:2112 |  |  |
| `PS3_NO_THREAD_EXIT_UNWIND` | env | vendor/ps3recomp/runtime/syscalls/sys_ppu_thread.c:766 |  |  |
| `PS3_NULL_CALL` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:3353 |  |  |
| `PS3_NULL_READ` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:1807 |  |  |
| `PS3_NULL_SWEEP` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:1597 |  |  |
| `PS3_NULL_WRITE` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:1593 |  |  |
| `PS3_POLLTOP` | env | vendor/ps3recomp/runtime/syscalls/sys_timer.c:419 |  |  |
| `PS3_PRX_CALLTRACE` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:3189 |  |  |
| `PS3_RIF_KEY` | env | vendor/ps3recomp/libs/filesystem/edat.c:384 |  |  |
| `PS3_SAMPLE` | env | vendor/ps3recomp/runtime/ppu/ppu_sampler.h:89 |  | `docs/OPERATIONS.md` |
| `PS3_SAMPLE_CHAIN` | env | vendor/ps3recomp/runtime/ppu/ppu_sampler.h:99 |  | `docs/OPERATIONS.md` |
| `PS3_SAMPLE_DUMP` | env | vendor/ps3recomp/runtime/ppu/ppu_sampler.h:102 |  | `docs/OPERATIONS.md` |
| `PS3_SAMPLE_MAIN` | env | vendor/ps3recomp/runtime/ppu/ppu_sampler.h:98 |  | `docs/OPERATIONS.md` |
| `PS3_SAVEDATA_ARG9_OFF` | env | vendor/ps3recomp/libs/system/cellSaveData.c:1568 |  |  |
| `PS3_SAVEDATA_ROOT` | env | vendor/ps3recomp/libs/system/cellSaveData.c:81 |  |  |
| `PS3_SCBLOCK_PROF` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:4257 |  |  |
| `PS3_SCENTER` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:4250 |  |  |
| `PS3_SCTRACE` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:288 |  |  |
| `PS3_SCTRACE_TID` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:4161 |  |  |
| `PS3_SDK_VERSION` | env | vendor/ps3recomp/runtime/syscalls/lv2_register.c:2254 |  |  |
| `PS3_SEMTRACE` | env | vendor/ps3recomp/runtime/syscalls/sys_semaphore.c:783 |  |  |
| `PS3_SPU_PCWATCH` | env | vendor/ps3recomp/runtime/spu/spu_dispatch_mt.c:34 |  |  |
| `PS3_SYNCLOG` | env | vendor/ps3recomp/runtime/syscalls/sys_cond.c:140 |  |  |
| `PS3_THRLOG` | env | vendor/ps3recomp/runtime/platform/thread_name.c:27 |  |  |
| `PS3_TIMEBASE_PIN` | env | vendor/ps3recomp/runtime/syscalls/sys_timer.c:210 |  | `docs/NATIVE_GAME.md` |
| `PS3_TITLE` | env | src/main.cpp:428 |  | `docs/OPERATIONS.md` |
| `PS3_USRDIR_BASE` | env | vendor/ps3recomp/runtime/syscalls/sys_fs.c:241 |  |  |
| `PS3_VERBOSE` | env | vendor/ps3recomp/runtime/ps3_log.h:41 |  |  |
| `PS3_VFS_ROOT` | env | src/main.cpp:546 |  |  |
| `PS3_WAITBT` | env | vendor/ps3recomp/runtime/syscalls/sys_event.c:334 |  |  |
| `PS3_WAIT_OBJ` | env | vendor/ps3recomp/runtime/syscalls/sys_timer.c:465 |  |  |
| `PSOMISSDBG` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:4417 |  |  |
| `PT` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:2181 |  |  |
| `RD_PROBE_MAINSPIN` | env | vendor/ps3recomp/runtime/syscalls/threadstate_probe.c:229 |  |  |
| `RD_PROBE_THREADSTATES` | env | vendor/ps3recomp/runtime/syscalls/sys_ppu_thread.c:456 |  | `docs/VENDOR.md` |
| `RD_SPU_DONE_EVENT` | env | vendor/ps3recomp/runtime/syscalls/lv2_register.c:733 |  |  |
| `RD_SPU_FRAME_MBOX` | env | vendor/ps3recomp/runtime/syscalls/lv2_register.c:883 |  |  |
| `RD_SPU_INTERP` | env | vendor/ps3recomp/runtime/syscalls/lv2_register.c:821 |  |  |
| `RD_SPU_INTERP_ASYNC` | env | vendor/ps3recomp/runtime/syscalls/lv2_register.c:1103 |  |  |
| `REMAPDBG` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:4854 |  |  |
| `RESV_DIAG` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:1119 |  |  |
| `RSX_A010_CAPTURE_ONCE` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:9641 |  |  |
| `RSX_A010_EAGER_DUMP` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:7353 |  |  |
| `RSX_A010_GEOM` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:6115 |  |  |
| `RSX_A010_PROBE` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:5048 |  |  |
| `RSX_A010_SURFACE_DUMP` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:5049 |  |  |
| `RSX_A010_SURFACE_EVERY` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:9625 |  |  |
| `RSX_ACCUM_FRAME` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:10715 |  |  |
| `RSX_BIND_REUSE` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:775 |  |  |
| `RSX_CAP` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:10198 |  | `docs/NATIVE_WORKFLOW.md` |
| `RSX_CAP_ARM_FILE` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:10199 |  |  |
| `RSX_CAP_BACKBUFFER_ONLY` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:10215 |  |  |
| `RSX_CAP_BURST` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:10221 |  |  |
| `RSX_CAP_DIR` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:3123 |  | `docs/OPERATIONS.md` |
| `RSX_CAP_PAD_MASK` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:10222 |  |  |
| `RSX_CAP_SCREEN_ONLY` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:10211 |  | `docs/OPERATIONS.md` |
| `RSX_CB_REUSE` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:6233 |  | `docs/OPERATIONS.md` |
| `RSX_CONST_LOG` | env | vendor/ps3recomp/libs/video/rsx_dispatch.c:350 |  |  |
| `RSX_COPY_INTO_WRITER_BATCH` | env | vendor/ps3recomp/libs/video/rsx_cpu_surface.inc:1436 |  | `docs/VENDOR.md` |
| `RSX_CPU_SURFACE_EAGER` | env | vendor/ps3recomp/libs/video/rsx_cpu_surface.inc:1444 |  | `docs/OPERATIONS.md` |
| `RSX_CPU_SURFACE_FAST` | env | vendor/ps3recomp/libs/video/rsx_cpu_surface.inc:1431 |  | `docs/OPERATIONS.md` |
| `RSX_CPU_SURFACE_FLUSH` | env | vendor/ps3recomp/libs/video/rsx_cpu_surface.inc:1429 |  |  |
| `RSX_CPU_SURFACE_LOG` | env | vendor/ps3recomp/libs/video/rsx_cpu_surface.inc:896 |  |  |
| `RSX_CPU_SURFACE_PREFETCH` | env | vendor/ps3recomp/libs/video/rsx_cpu_surface.inc:786 |  | `docs/OPERATIONS.md` |
| `RSX_CPU_SURFACE_PREFETCH_LOG` | env | vendor/ps3recomp/libs/video/rsx_cpu_surface.inc:789 |  | `docs/OPERATIONS.md` |
| `RSX_CPU_SURFACE_PROFILE` | env | vendor/ps3recomp/libs/video/rsx_cpu_surface.inc:1425 |  | `docs/NATIVE_GAME.md` |
| `RSX_CPU_SURFACE_PROMPT` | env | vendor/ps3recomp/libs/video/rsx_cpu_surface.inc:1427 |  |  |
| `RSX_CPU_SURFACE_SNAPSHOT_FAST` | env | vendor/ps3recomp/libs/video/rsx_cpu_surface.inc:1432 |  | `docs/VENDOR.md` |
| `RSX_CPU_SURFACE_STALE` | env | vendor/ps3recomp/libs/video/rsx_cpu_surface.inc:787 |  | `docs/OPERATIONS.md` |
| `RSX_CUBE_TEX` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:3960 |  | `docs/VENDOR.md` |
| `RSX_D3D12_WARP` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:1737 |  | `docs/VENDOR.md` |
| `RSX_D3D_DEBUG` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:877 |  |  |
| `RSX_DBG_CB` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:6060 |  |  |
| `RSX_DBG_PICK` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:11524 |  |  |
| `RSX_DBG_RECENTER` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:11570 |  |  |
| `RSX_DBG_SCALE` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:3476 |  | `docs/VENDOR.md` |
| `RSX_DBG_SHIFT` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:11586 |  |  |
| `RSX_DBG_TRACK` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:3477 |  | `docs/VENDOR.md` |
| `RSX_DBG_VP` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:3589 |  |  |
| `RSX_DBG_VTX` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:3476 |  | `docs/VENDOR.md` |
| `RSX_DECODE_TABLE` | env | vendor/ps3recomp/libs/video/rsx_commands.c:438 |  | `docs/OPERATIONS.md` |
| `RSX_DEFORM_BUFFER` | env | vendor/ps3recomp/libs/video/rsx_deform_surface.inc:205 |  | `docs/OPERATIONS.md` |
| `RSX_DEFORM_CAPTURE` | env | vendor/ps3recomp/libs/video/rsx_deform_surface.inc:203 |  | `docs/OPERATIONS.md` |
| `RSX_DEFORM_CHAIN` | env | vendor/ps3recomp/libs/video/rsx_deform_surface.inc:204 |  | `docs/VENDOR.md` |
| `RSX_DEFORM_DUMP` | env | vendor/ps3recomp/libs/video/rsx_deform_surface.inc:220 |  | `docs/OPERATIONS.md` |
| `RSX_DEFORM_DUMP_FILE` | env | vendor/ps3recomp/libs/video/rsx_deform_surface.inc:1496 |  | `docs/OPERATIONS.md` |
| `RSX_DEFORM_DUMP_MIN` | env | vendor/ps3recomp/libs/video/rsx_deform_surface.inc:222 |  | `docs/OPERATIONS.md` |
| `RSX_DEFORM_LOG` | env | vendor/ps3recomp/libs/video/rsx_deform_surface.inc:218 |  | `docs/OPERATIONS.md` |
| `RSX_DEFORM_OP` | env | vendor/ps3recomp/libs/video/rsx_deform_surface.inc:207 |  | `docs/VENDOR.md` |
| `RSX_DEFORM_SHADOW` | env | vendor/ps3recomp/libs/video/rsx_deform_surface.inc:206 |  | `docs/OPERATIONS.md` |
| `RSX_DEFORM_TARGETS` | env | vendor/ps3recomp/libs/video/rsx_deform_surface.inc:199 |  | `docs/OPERATIONS.md` |
| `RSX_DEPTH_ALIAS` | env | vendor/ps3recomp/libs/video/rsx_d3d12_native_depth.inc:61 |  |  |
| `RSX_DEPTH_DEBUG` | env | vendor/ps3recomp/libs/video/rsx_d3d12_native_depth.inc:23 |  |  |
| `RSX_DEPTH_READ_KEEP` | env | vendor/ps3recomp/libs/video/rsx_d3d12_native_depth.inc:370 |  | `docs/OPERATIONS.md` |
| `RSX_DEPTH_TEXTURE` | env | vendor/ps3recomp/libs/video/rsx_d3d12_native_depth.inc:13 |  |  |
| `RSX_DRAIN_OVERLAP` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:10480 |  | `docs/OPERATIONS.md` |
| `RSX_DRAWS` | env | vendor/ps3recomp/libs/video/rsx_record_capacity.h:50 |  | `docs/OPERATIONS.md` |
| `RSX_DRAW_CSV` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:5960 |  |  |
| `RSX_DRAW_CSV_A010_ONLY` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:5952 |  |  |
| `RSX_DRAW_CSV_FROM` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:5939 |  |  |
| `RSX_DRAW_CSV_GATE` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:5945 |  |  |
| `RSX_DRAW_MERGE` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:6239 |  | `docs/OPERATIONS.md` |
| `RSX_DRAW_REPEAT` | env | vendor/ps3recomp/libs/video/rsx_draw_repeat.inc:41 |  | `docs/VENDOR.md` |
| `RSX_DUMP` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:9610 |  |  |
| `RSX_DUMP_EVERY` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:9609 |  |  |
| `RSX_FENCE_NONBLOCK` | env | vendor/ps3recomp/libs/video/rsx_cpu_surface.inc:1438 |  | `docs/VENDOR.md` |
| `RSX_FIFO_BLOCK` | env | vendor/ps3recomp/libs/video/cellGcmSys.c:2280 |  | `docs/OPERATIONS.md` |
| `RSX_FIFO_RUN` | env | vendor/ps3recomp/libs/video/rsx_fifo_run.inc:91 |  | `docs/VENDOR.md` |
| `RSX_FOG` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:5868 |  |  |
| `RSX_FOG_LAYOUT` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:5869 |  |  |
| `RSX_FP_CONSTANT_MODE` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:7682 |  |  |
| `RSX_FP_CTRL_AUTO` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:4227 |  |  |
| `RSX_FP_DEPTH_EXPORT` | env | vendor/ps3recomp/libs/video/rsx_fp_decompiler.c:500 |  | `docs/OPERATIONS.md` |
| `RSX_FXC_THREADS` | env | vendor/ps3recomp/libs/video/rsx_shader_pool_backend.h:28 |  | `docs/SHADER_PIPELINE_CACHE.md` |
| `RSX_GPU_SCALE` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:2589 |  | `docs/VENDOR.md` |
| `RSX_HEADLESS` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:1609 |  | `docs/VENDOR.md` |
| `RSX_HEAD_HINT` | env | vendor/ps3recomp/libs/video/rsx_cpu_surface.inc:1434 |  | `docs/VENDOR.md` |
| `RSX_LIVE_DRAW` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:1246 |  |  |
| `RSX_LIVE_FEED_DBG` | env | vendor/ps3recomp/libs/video/cellGcmSys.c:2277 |  |  |
| `RSX_METHOD_STATS` | env | vendor/ps3recomp/libs/video/rsx_commands.c:378 |  |  |
| `RSX_MOVEMENT_PROBE_INTERVAL_MS` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:9087 |  |  |
| `RSX_MOVEMENT_PROOF` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:9067 |  |  |
| `RSX_MOVEMENT_PROOF_DELAY_MS` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:9086 |  |  |
| `RSX_MOVIE_COMPOSITE_UI` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:5552 |  |  |
| `RSX_MOVIE_TRACK` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:8028 |  |  |
| `RSX_NATIVE_JOIN` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:14273 |  | `docs/OPERATIONS.md` |
| `RSX_NATIVE_SHADOW_COMPARE_CSV` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:14618 |  |  |
| `RSX_NO_BATCH_RETIRE` | env | vendor/ps3recomp/libs/video/rsx_cpu_surface.inc:1437 |  | `docs/OPERATIONS.md` |
| `RSX_NO_RESTART` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:4798 |  |  |
| `RSX_NO_SHADER_DISK_CACHE` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:3494 |  |  |
| `RSX_NO_TEX_REFRESH` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:2452 |  |  |
| `RSX_NO_ZETA_TRACK` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:3211 |  |  |
| `RSX_PARITY_DIAG` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:8947 |  |  |
| `RSX_PASS_CSV` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:1374 |  | `docs/OPERATIONS.md` |
| `RSX_PASS_PROFILE` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:1281 |  | `docs/OPERATIONS.md` |
| `RSX_PHASE_CSV` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:809 |  | `docs/VENDOR.md` |
| `RSX_PHASE_DRAW_ARM_FILE` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:824 |  | `docs/OPERATIONS.md` |
| `RSX_PHASE_GPU_DRAWS` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:822 |  | `docs/VENDOR.md` |
| `RSX_PHASE_STATS` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:808 |  | `docs/VENDOR.md` |
| `RSX_PSO_SINGLE_LOOKUP` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:769 |  | `docs/SHADER_PIPELINE_CACHE.md` |
| `RSX_RECORD_MASKS` | env | vendor/ps3recomp/libs/video/rsx_record_masks.h:48 |  | `docs/OPERATIONS.md` |
| `RSX_RECORD_MASKS_CHECK` | env | vendor/ps3recomp/libs/video/rsx_record_masks.h:55 |  | `docs/OPERATIONS.md` |
| `RSX_RECORD_PREFETCH` | env | vendor/ps3recomp/libs/video/rsx_record_masks.h:62 |  | `docs/OPERATIONS.md` |
| `RSX_RETIRE_STATS` | env | vendor/ps3recomp/libs/video/rsx_retire_stats.h:56 |  | `docs/VENDOR.md` |
| `RSX_RT_CUBE` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:7564 |  | `docs/VENDOR.md` |
| `RSX_RT_FEEDBACK_COPY` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:7461 |  | `docs/VENDOR.md` |
| `RSX_SCHEDULE_DIAG` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:598 |  |  |
| `RSX_SEG_INDIRECT` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:6550 |  | `docs/OPERATIONS.md` |
| `RSX_SEG_MERGE` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:6385 |  | `docs/OPERATIONS.md` |
| `RSX_SERVICE_AT_BOUNDARY` | env | vendor/ps3recomp/libs/video/rsx_cpu_surface.inc:1435 |  | `docs/VENDOR.md` |
| `RSX_SHADER_CACHE_DIR` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:3499 |  |  |
| `RSX_SHADER_CACHE_STATS` | env | vendor/ps3recomp/libs/video/rsx_shader_disk_backend.h:65 |  |  |
| `RSX_SHADER_DISK_CACHE` | env | vendor/ps3recomp/libs/video/rsx_shader_disk_backend.h:18 |  | `docs/SHADER_PIPELINE_CACHE.md` |
| `RSX_SRV_REUSE` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:763 |  |  |
| `RSX_SUBMIT_DRAWS` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:10497 |  | `docs/OPERATIONS.md` |
| `RSX_TARGET_TRACE` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:5415 |  |  |
| `RSX_TEX3D` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:3930 |  |  |
| `RSX_TEX3D_BC` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:3941 |  | `docs/OPERATIONS.md` |
| `RSX_TEXTURE_CACHE_MIB` | env | vendor/ps3recomp/libs/video/rsx_d3d12_texture_residency.h:10 |  |  |
| `RSX_TEXTURE_PROFILE` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:4927 |  | `docs/OPERATIONS.md` |
| `RSX_TEXTURE_RETENTION` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:4969 |  | `docs/VENDOR.md` |
| `RSX_TEX_HINT` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:362 |  |  |
| `RSX_TEX_HINT_VERIFY` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:5151 |  |  |
| `RSX_TEX_MIPS` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:4987 |  | `docs/OPERATIONS.md` |
| `RSX_TEX_WATCH` | env | vendor/ps3recomp/libs/video/rsx_texture_watch.h:46 |  | `docs/OPERATIONS.md` |
| `RSX_TEX_WATCH_STATS` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:5824 |  | `docs/OPERATIONS.md` |
| `RSX_TEX_WATCH_VERIFY` | env | vendor/ps3recomp/libs/video/rsx_texture_watch.h:49 |  | `docs/OPERATIONS.md` |
| `RSX_TRACE` | env | vendor/ps3recomp/libs/video/rsx_commands.c:489 |  |  |
| `RSX_VALIDATION_CAPTURE` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:9181 |  |  |
| `RSX_VALIDATION_DIR` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:8948 |  |  |
| `RSX_VCACHE_EVERY` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:13732 |  | `docs/OPERATIONS.md` |
| `RSX_VC_CACHE` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:13708 |  | `docs/OPERATIONS.md` |
| `RSX_VC_CACHE_GPU_UPLOAD` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:13668 |  | `docs/OPERATIONS.md` |
| `RSX_VC_CACHE_MB` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:13711 |  | `docs/OPERATIONS.md` |
| `RSX_VC_CACHE_STATS` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:13731 |  | `docs/OPERATIONS.md` |
| `RSX_VC_CACHE_VERIFY` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:13730 |  | `docs/OPERATIONS.md` |
| `RSX_VC_PERSIST` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:13716 |  | `docs/OPERATIONS.md` |
| `RSX_VERTEX_DIAG_DIR` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:7745 |  |  |
| `RSX_VERTEX_MODE` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:7708 |  |  |
| `RSX_VERTEX_PATH` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:7709 |  |  |
| `RSX_VERTEX_PROFILE` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:10888 |  | `docs/OPERATIONS.md` |
| `RSX_VERTEX_STATE_TRACE` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:7994 |  |  |
| `RSX_VP_COMPACT` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:3478 |  | `docs/OPERATIONS.md` |
| `RSX_VP_CONST_EXTENT` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:6007 |  | `docs/VENDOR.md` |
| `RSX_VP_IDXBUF` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:2781 |  |  |
| `RSX_VP_RAW` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:2797 |  | `docs/OPERATIONS.md` |
| `RSX_VSYNC` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:1643 |  | `docs/VENDOR.md` |
| `RSX_VTEX_TRACE` | env | vendor/ps3recomp/libs/video/rsx_live_draw.c:2649 |  |  |
| `RSX_VTXDBG` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:12773 |  |  |
| `RSX_WIN_X` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:1562 |  |  |
| `RSX_WIN_Y` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:1563 |  |  |
| `RTT_DUMP` | env | vendor/ps3recomp/libs/video/cellGcmSys.c:2708 |  |  |
| `RTT_PASS` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:8466 |  |  |
| `RTT_SAVEA` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:10160 |  |  |
| `RTT_SAVERT` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:9921 |  |  |
| `RTT_SAVERT_AFTER` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:9931 |  |  |
| `RTT_SAVERT_SKIP` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:9924 |  |  |
| `RTT_VIEWRT` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:8469 |  |  |
| `RT_CLEARDBG` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:9319 |  |  |
| `RT_DISPLAY_BY_SIZE` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:6185 |  |  |
| `RT_FORCE_RGBA8` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:6839 |  | `docs/VENDOR.md` |
| `RT_OFFDBG` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:6165 |  |  |
| `RT_REBIND` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:9581 |  |  |
| `RT_SEQDBG` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:6160 |  |  |
| `SCREENCOPY_DUMP` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:7748 |  |  |
| `SCREENTEX` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:8704 |  |  |
| `SCREEN_AS_TEX` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:7704 |  |  |
| `SEMAPHORE_WAIT_TRACE` | env | vendor/ps3recomp/runtime/syscalls/sys_semaphore.c:370 |  | `docs/OPERATIONS.md` |
| `SEMCHAIN` | env | vendor/ps3recomp/runtime/syscalls/sys_semaphore.c:605 |  | `docs/VENDOR.md` |
| `SEMTID` | env | vendor/ps3recomp/runtime/syscalls/sys_semaphore.c:588 |  | `docs/VENDOR.md` |
| `SEM_BADID` | env | vendor/ps3recomp/runtime/syscalls/sys_semaphore.c:208 |  |  |
| `SEM_ERRDBG` | env | vendor/ps3recomp/runtime/syscalls/sys_semaphore.c:560 |  |  |
| `SEM_WAITDBG` | env | vendor/ps3recomp/runtime/syscalls/sys_semaphore.c:576 |  | `docs/research/GRAPHICS_AUDIO.md` |
| `SEQ_DBG` | env | vendor/ps3recomp/libs/video/rsx_commands.c:534 |  |  |
| `SPURS_EF_FORCE` | env | vendor/ps3recomp/libs/spurs/cellSpurs.c:2539 |  |  |
| `SPURS_EF_OBJ_DELIVER` | env | vendor/ps3recomp/libs/spurs/cellSpurs.c:444 |  |  |
| `SPURS_EF_SPU_REPLY` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:3281 |  |  |
| `SPURS_EF_STATS` | env | vendor/ps3recomp/libs/spurs/cellSpurs.c:2491 |  |  |
| `SPURS_EF_WAKE_PARKED` | env | vendor/ps3recomp/libs/spurs/cellSpurs.c:455 |  |  |
| `SPURS_EVENT_D3` | env | vendor/ps3recomp/libs/spurs/cellSpurs.c:3108 |  |  |
| `SPURS_JC_DELAY` | env | vendor/ps3recomp/libs/spurs/cellSpurs.c:3230 |  |  |
| `SPURS_JOB_DESCDUMP` | env | vendor/ps3recomp/runtime/spu/spurs_job.c:272 |  |  |
| `SPURS_JOB_DUMP` | env | vendor/ps3recomp/runtime/spu/spurs_job.c:302 |  |  |
| `SPURS_JOB_MBOX` | env | vendor/ps3recomp/runtime/spu/spurs_job.c:383 |  |  |
| `SPURS_KERNEL_NOTIFY` | env | vendor/ps3recomp/libs/spurs/cellSpurs.c:653 |  | `docs/OPERATIONS.md` |
| `SPURS_LANES` | env | vendor/ps3recomp/libs/spurs/cellSpurs.c:736 |  | `docs/OPERATIONS.md` |
| `SPURS_MARKER_WAKE` | env | src/motorstorm/job_wait_adapter.cpp:45 |  | `docs/OPERATIONS.md` |
| `SPURS_PM_CLAIMLOG` | env | vendor/ps3recomp/runtime/spu/spurs_policy.c:505 |  | `docs/VENDOR.md` |
| `SPURS_PM_DIAG` | env | vendor/ps3recomp/runtime/spu/spurs_policy.c:528 |  | `docs/VENDOR.md` |
| `SPURS_PM_DUMP` | env | vendor/ps3recomp/libs/spurs/cellSpurs.c:1734 |  |  |
| `SPURS_PM_FLOW` | env | vendor/ps3recomp/runtime/spu/spurs_policy.c:440 |  |  |
| `SPURS_PM_FLOW_ALL` | env | vendor/ps3recomp/runtime/spu/spurs_policy.c:455 |  |  |
| `SPURS_PM_FRESH` | env | vendor/ps3recomp/runtime/spu/spurs_policy.c:261 |  |  |
| `SPURS_PM_PIPE` | env | vendor/ps3recomp/runtime/spu/spurs_policy.c:485 |  | `docs/VENDOR.md` |
| `SPURS_PM_TRACE` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:4015 |  |  |
| `SPURS_QUEUE_PUSH` | env | vendor/ps3recomp/libs/spurs/cellSpurs.c:3435 |  |  |
| `SPURS_SELF_PICK` | env | vendor/ps3recomp/libs/spurs/cellSpurs.c:1928 |  | `docs/VENDOR.md` |
| `SPURS_TASKATTR_DESC` | env | vendor/ps3recomp/libs/spurs/cellSpurs.c:1450 |  |  |
| `SPURS_TASKATTR_LEGACY` | env | vendor/ps3recomp/libs/spurs/cellSpurs.c:1423 |  |  |
| `SPURS_TASKSET_TRACE` | env | vendor/ps3recomp/libs/spurs/cellSpurs.c:52 |  | `docs/VENDOR.md` |
| `SPURS_TRACE` | env | vendor/ps3recomp/runtime/ppu/ppu_hle.cpp:291 |  |  |
| `SPURS_WAIT_PRIORITY` | env | vendor/ps3recomp/libs/spurs/spurs_wait_priority.h:51 |  | `docs/OPERATIONS.md` |
| `SPU_ARGS_DUMP` | env | vendor/ps3recomp/runtime/syscalls/lv2_register.c:798 |  |  |
| `SPU_ARGWATCH` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:805 |  | `docs/VENDOR.md` |
| `SPU_ATOMTRACE` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:1031 |  |  |
| `SPU_ATOM_EA` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:2228 |  | `docs/OPERATIONS.md` |
| `SPU_ATOM_EA_MAX` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:1103 |  |  |
| `SPU_ATOM_FULL` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:1108 |  |  |
| `SPU_BOUNDARY_DIR` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:559 |  | `docs/NATIVE_REWRITE_PLAYBOOK.md` |
| `SPU_CALLTRACE` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:560 |  | `docs/NATIVE_REWRITE_PLAYBOOK.md` |
| `SPU_CHHIST` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:1481 |  | `docs/VENDOR.md` |
| `SPU_CH_BLOCK` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:1612 |  |  |
| `SPU_CMDDUMP` | env | vendor/ps3recomp/runtime/spu/spu_dma.h:1972 |  |  |
| `SPU_CMDHIST` | env | vendor/ps3recomp/runtime/spu/spu_dma.h:1281 |  |  |
| `SPU_CTX_LOG` | env | vendor/ps3recomp/runtime/spu/spu_lifted_job.h:60 |  | `docs/research/PARKED_MSTREAM.md` |
| `SPU_DBG_MBOX` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:1550 |  |  |
| `SPU_DEBUG_PRINTS` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:2274 |  |  |
| `SPU_DISPATCH_CACHE` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:2072 |  | `docs/VENDOR.md` |
| `SPU_DMACHK` | env | vendor/ps3recomp/runtime/spu/spu_dma.h:399 |  |  |
| `SPU_DMATRACE` | env | vendor/ps3recomp/runtime/spu/spu_dma.h:1675 |  |  |
| `SPU_DMATRACE_ALL` | env | vendor/ps3recomp/runtime/spu/spu_dma.h:589 |  |  |
| `SPU_DMATRACE_RAW` | env | vendor/ps3recomp/runtime/spu/spu_dma.h:1740 |  |  |
| `SPU_DMA_FAST` | env | vendor/ps3recomp/runtime/spu/spu_dma.h:2036 |  | `docs/VENDOR.md` |
| `SPU_DMA_LAX` | env | vendor/ps3recomp/runtime/spu/spu_dma.h:252 |  |  |
| `SPU_DMA_POISON_SCAN` | env | vendor/ps3recomp/runtime/spu/spu_dma.h:905 |  |  |
| `SPU_DMA_RANGE` | env | vendor/ps3recomp/runtime/spu/spu_dma.h:220 |  |  |
| `SPU_DMA_REPEAT_LIMIT` | env | vendor/ps3recomp/runtime/spu/spu_dma.h:1607 |  |  |
| `SPU_DMA_SKIP_DUMP` | env | vendor/ps3recomp/runtime/spu/spu_dma.h:549 |  |  |
| `SPU_DMA_WATCH` | env | vendor/ps3recomp/runtime/spu/spu_dma.h:205 |  |  |
| `SPU_DSPDESC` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:4901 |  |  |
| `SPU_DSP_IMAGE_EA` | env | vendor/ps3recomp/runtime/spu/spu_dma.h:657 |  |  |
| `SPU_DUMP_GET` | env | vendor/ps3recomp/runtime/spu/spu_dma.h:630 |  |  |
| `SPU_DUMP_IMPORT` | env | vendor/ps3recomp/runtime/syscalls/lv2_register.c:2025 |  |  |
| `SPU_DUMP_MISS` | env | vendor/ps3recomp/runtime/spu/spu_workload.c:1510 |  |  |
| `SPU_DUMP_OVL` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:2572 |  |  |
| `SPU_EXITTRACE` | env | vendor/ps3recomp/runtime/spu/spu_drain.c:108 |  | `docs/VENDOR.md` |
| `SPU_FINGERPRINT_CACHE` | env | vendor/ps3recomp/runtime/spu/spu_fingerprint_cache.h:192 |  | `docs/OPERATIONS.md` |
| `SPU_FINGERPRINT_STATS` | env | vendor/ps3recomp/runtime/spu/spu_fingerprint_cache.h:177 |  | `docs/VENDOR.md` |
| `SPU_GETHIST` | env | vendor/ps3recomp/runtime/spu/spu_dma.h:413 |  |  |
| `SPU_GETLLAR_WAIT` | env | vendor/ps3recomp/runtime/spu/spu_coherency.c:220 |  | `docs/OPERATIONS.md` |
| `SPU_GREAD_RING` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:53 |  | `docs/VENDOR.md` |
| `SPU_H2LSRC` | env | vendor/ps3recomp/runtime/spu/spu_dma.h:1475 |  |  |
| `SPU_HOST_DEPTH_MAX` | env | vendor/ps3recomp/runtime/spu/spu_drain.c:451 |  | `docs/VENDOR.md` |
| `SPU_HOST_STACK_BIG` | env | vendor/ps3recomp/runtime/syscalls/lv2_register.c:649 |  |  |
| `SPU_IBCOV` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:4164 |  |  |
| `SPU_IMAGE_DIAG` | env | vendor/ps3recomp/runtime/ppu/ppu_sysprx.cpp:810 |  |  |
| `SPU_IMG_DUMP` | env | vendor/ps3recomp/runtime/syscalls/lv2_register.c:602 |  |  |
| `SPU_INPLACE_MERGE` | env | vendor/ps3recomp/runtime/spu/spu_inplace_merge_runtime.inc:21 |  | `docs/OPERATIONS.md` |
| `SPU_INPLACE_MERGE_IMAGES` | env | vendor/ps3recomp/runtime/spu/spu_inplace_merge_runtime.inc:23 |  | `docs/OPERATIONS.md` |
| `SPU_INTERP_PC_HIST` | env | vendor/ps3recomp/runtime/spu/spu_interp.c:542 |  | `docs/VENDOR.md` |
| `SPU_INTERP_PC_HIST_WRITE` | env | vendor/ps3recomp/runtime/spu/spu_interp.c:565 |  | `docs/VENDOR.md` |
| `SPU_INTERP_STATS` | env | src/motorstorm/pcm_cubic_adapter.cpp:110 |  | `docs/VENDOR.md` |
| `SPU_INTERP_UNLIFTED` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:4529 |  | `docs/research/NATIVE_JOB_TIMELINE.md` |
| `SPU_IRQTRACE` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:3996 |  |  |
| `SPU_JOBDRAIN` | env | vendor/ps3recomp/runtime/spu/spu_drain.c:121 |  | `docs/VENDOR.md` |
| `SPU_JOBEXEC` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:4741 |  |  |
| `SPU_JOBEXEC_DUMP` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:4752 |  |  |
| `SPU_JOBMOD_DISPATCH_LOG` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:4256 |  | `docs/OPERATIONS.md` |
| `SPU_JOBMOD_HEADER_FNV` | env | vendor/ps3recomp/runtime/spu/spu_jobmod_identity.h:21 |  | `docs/OPERATIONS.md` |
| `SPU_JOBMOD_STAGE_LOG` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:3017 |  | `docs/VENDOR.md` |
| `SPU_JOBTRACE` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:4671 |  |  |
| `SPU_JOB_DUMP` | env | vendor/ps3recomp/runtime/spu/spu_job_dump.inc:270 |  | `docs/OPERATIONS.md` |
| `SPU_KH_MAX` | env | vendor/ps3recomp/runtime/spu/spu_interp.c:1168 |  |  |
| `SPU_KH_TRACE` | env | vendor/ps3recomp/runtime/spu/spu_interp.c:601 |  | `docs/NATIVE_REWRITE_PLAYBOOK.md` |
| `SPU_LANE_TRACE` | env | vendor/ps3recomp/runtime/spu/spu_context.h:668 |  | `docs/BUILDING.md` |
| `SPU_LAUNCH_QUIET_IMAGES` | env | vendor/ps3recomp/runtime/spu/spu_drain.c:124 |  | `docs/VENDOR.md` |
| `SPU_LLARWATCH` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:1225 |  |  |
| `SPU_LOCKGUARD` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:2601 |  |  |
| `SPU_LOCKLINE_WAIT` | env | vendor/ps3recomp/runtime/spu/spu_coherency.c:91 |  | `docs/OPERATIONS.md` |
| `SPU_LOCKSTEP` | env | vendor/ps3recomp/runtime/spu/spu_lockstep.c:88 |  | `docs/VENDOR.md` |
| `SPU_LOCKSTEP_QUANTUM` | env | vendor/ps3recomp/runtime/spu/spu_lockstep.c:91 |  |  |
| `SPU_LSDUMP` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:1829 |  |  |
| `SPU_LSREAD_TRACE` | env | vendor/ps3recomp/runtime/syscalls/lv2_register.c:1792 |  |  |
| `SPU_LS_DUMP` | env | vendor/ps3recomp/runtime/spu/spu_workload.c:1338 |  |  |
| `SPU_LS_LOWREAD` | env | src/motorstorm/particle_bind.h:58 |  | `docs/NATIVE_GAME.md` |
| `SPU_LS_WATCH` | env | src/motorstorm/particle_bind.h:58 |  | `docs/NATIVE_GAME.md` |
| `SPU_MBOXTRACE` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:1554 |  |  |
| `SPU_MBOX_CHAIN` | env | vendor/ps3recomp/runtime/spu/spu_raw.c:379 |  |  |
| `SPU_MFCLIST_CAP` | env | vendor/ps3recomp/runtime/spu/spu_dma.h:1915 |  |  |
| `SPU_MFC_OKLOG` | env | vendor/ps3recomp/runtime/spu/spu_dma.h:938 |  | `docs/VENDOR.md` |
| `SPU_MFC_REJLOG` | env | vendor/ps3recomp/runtime/spu/spu_dma.h:300 |  |  |
| `SPU_MFC_TRACE` | env | vendor/ps3recomp/runtime/spu/spu_dma.h:465 |  |  |
| `SPU_MISS_DUMP_IMG` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:4914 |  |  |
| `SPU_MISS_DUMP_PCMIN` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:4915 |  |  |
| `SPU_NATIVE_OWNED_IMAGE` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:576 |  | `docs/OPERATIONS.md` |
| `SPU_NATIVE_OWNED_JOBS` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:542 |  | `docs/OPERATIONS.md` |
| `SPU_NATIVE_OWNED_MISS_LOG` | env | vendor/ps3recomp/runtime/spu/spu_native_owned.h:356 |  | `docs/VENDOR.md` |
| `SPU_NATIVE_POLICY_PASS` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:593 |  | `docs/OPERATIONS.md` |
| `SPU_NO_LS0_END` | env | vendor/ps3recomp/runtime/spu/spu_drain.c:115 |  | `docs/VENDOR.md` |
| `SPU_OVL_DIAG` | env | vendor/ps3recomp/runtime/spu/spu_dma.h:696 |  |  |
| `SPU_PCHIST` | env | src/motorstorm/particle_bind.h:58 |  | `docs/NATIVE_REWRITE_PLAYBOOK.md` |
| `SPU_PM_CLM` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:4763 |  |  |
| `SPU_PM_CLM_MAX` | env | vendor/ps3recomp/runtime/spu/spu_drain.c:770 |  |  |
| `SPU_PM_FLOW_RESUME` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:728 |  | `docs/OPERATIONS.md` |
| `SPU_PM_GATE_TRACE` | env | vendor/ps3recomp/runtime/spu/spu_interp.c:679 |  | `docs/OPERATIONS.md` |
| `SPU_PM_HALT_FORENSIC` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:396 |  |  |
| `SPU_PM_HOME_PASS` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:604 |  | `docs/VENDOR.md` |
| `SPU_PM_INTERP` | env | src/motorstorm/threshold_adapter.cpp:20 |  | `docs/OPERATIONS.md` |
| `SPU_PM_NATIVE_SVC` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:3635 |  | `docs/OPERATIONS.md` |
| `SPU_PM_PC_RESUME` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:725 |  | `docs/OPERATIONS.md` |
| `SPU_PM_RETIRE_GUARD` | env | vendor/ps3recomp/runtime/spu/spu_interp.c:790 |  | `docs/OPERATIONS.md` |
| `SPU_PM_SVC_VERIFY` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:3636 |  | `docs/OPERATIONS.md` |
| `SPU_PM_YIELD_RESUME` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:731 |  | `docs/OPERATIONS.md` |
| `SPU_POLLTRACE` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:1020 |  |  |
| `SPU_PROBE_INTERP` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:4376 |  |  |
| `SPU_PUTEA` | env | vendor/ps3recomp/runtime/spu/spu_dma.h:1503 |  |  |
| `SPU_PUTHIST` | env | vendor/ps3recomp/runtime/spu/spu_dma.h:423 |  |  |
| `SPU_PUTLLC_WHY` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:1210 |  |  |
| `SPU_RAW_DBG` | env | vendor/ps3recomp/runtime/spu/spu_raw.c:103 |  |  |
| `SPU_RAW_DUMP` | env | vendor/ps3recomp/runtime/spu/spu_raw.c:212 |  |  |
| `SPU_ROWCOV` | env | vendor/ps3recomp/runtime/spu/spu_dma.h:1374 |  |  |
| `SPU_SEED_DBG` | env | vendor/ps3recomp/runtime/syscalls/lv2_register.c:873 |  |  |
| `SPU_SIGSTAT` | env | vendor/ps3recomp/runtime/spu/spu_raw.c:417 |  |  |
| `SPU_SIG_STATS` | env | vendor/ps3recomp/runtime/spu/spu_workload.c:1730 |  |  |
| `SPU_SMC_HI` | env | vendor/ps3recomp/runtime/spu/spu_context.h:840 |  |  |
| `SPU_SMC_LO` | env | vendor/ps3recomp/runtime/spu/spu_context.h:839 |  |  |
| `SPU_SMC_WATCH` | env | src/motorstorm/particle_bind.h:58 |  | `docs/NATIVE_GAME.md` |
| `SPU_SN_DEFER` | env | vendor/ps3recomp/runtime/spu/spu_drain.c:276 |  | `docs/research/PARKED_MSTREAM.md` |
| `SPU_SPEED` | env | vendor/ps3recomp/runtime/syscalls/lv2_register.c:884 |  |  |
| `SPU_STACKEA_WATCH` | env | vendor/ps3recomp/runtime/spu/spu_dma.h:569 |  |  |
| `SPU_STAGED_MISS_DIR` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:4472 |  |  |
| `SPU_STEPCAP` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:561 |  | `docs/NATIVE_REWRITE_PLAYBOOK.md` |
| `SPU_STEPTRACE` | env | vendor/ps3recomp/runtime/spu/spu_drain.c:117 |  | `docs/VENDOR.md` |
| `SPU_STEPTRACE_FROM` | env | vendor/ps3recomp/runtime/spu/spu_drain.c:119 |  |  |
| `SPU_SYSCALL_IMG` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:3223 |  |  |
| `SPU_TAGPROBE` | env | vendor/ps3recomp/runtime/spu/spu_dma.h:2383 |  |  |
| `SPU_TAILRET` | env | vendor/ps3recomp/runtime/spu/spu_drain.c:504 |  |  |
| `SPU_TASK_FINGERPRINT_MEMO` | env | vendor/ps3recomp/runtime/spu/spu_fingerprint_cache.h:206 |  | `docs/BUILDING.md` |
| `SPU_TASK_LIFECYCLE_IMAGE` | env | vendor/ps3recomp/runtime/spu/spu_task_lifecycle_trace.h:31 |  |  |
| `SPU_TASK_LIFECYCLE_TRACE` | env | vendor/ps3recomp/runtime/spu/spu_task_lifecycle_trace.h:27 |  |  |
| `SPU_TRACE` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:561 |  | `docs/OPERATIONS.md` |
| `SPU_TRACE_AT_WALL` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:5005 |  |  |
| `SPU_TRACE_CALLS` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:559 |  | `docs/NATIVE_REWRITE_PLAYBOOK.md` |
| `SPU_TRACE_FILE` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:5023 |  |  |
| `SPU_TRACE_FLOWCTX` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:5012 |  |  |
| `SPU_TRACE_IMG` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:5017 |  |  |
| `SPU_TRACE_MAX` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:5026 |  |  |
| `SPU_VRAMPC` | env | vendor/ps3recomp/runtime/spu/spu_dma.h:1418 |  |  |
| `SPU_WALKIN_NATIVE` | env | vendor/ps3recomp/runtime/spu/spu_interp.c:944 |  |  |
| `SPU_WATCHEA` | env | vendor/ps3recomp/runtime/spu/spu_dma.h:1311 |  |  |
| `SPU_WATCHEA_EVERY` | env | vendor/ps3recomp/runtime/spu/spu_dma.h:1321 |  |  |
| `SPU_WATCHLSA` | env | vendor/ps3recomp/runtime/spu/spu_dma.h:1347 |  |  |
| `SPU_WHOPOLLS` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:1807 |  |  |
| `SPU_WORKDESC_DUMP` | env | vendor/ps3recomp/runtime/syscalls/lv2_register.c:858 |  |  |
| `SPU_WORKDESC_HDR` | env | vendor/ps3recomp/runtime/syscalls/lv2_register.c:867 |  |  |
| `SPU_WORKER_TRACE` | env | vendor/ps3recomp/runtime/spu/spu_lifted_job.h:314 |  |  |
| `SPU_WP` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:2182 |  | `docs/OPERATIONS.md` |
| `SUBVP_DBG` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:725 |  |  |
| `SUBVP_RTT` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:657 |  |  |
| `SURFDBG` | env | vendor/ps3recomp/libs/video/rsx_commands.c:166 |  |  |
| `SYNC_QTRACE` | env | vendor/ps3recomp/libs/sync/cellSync.c:476 |  |  |
| `SYNC_TRACE` | env | vendor/ps3recomp/libs/sync/cellSync.c:62 |  |  |
| `SYNC_WATCH` | env | vendor/ps3recomp/libs/sync/cellSync.c:71 |  |  |
| `SYS_HEAP_DBG` | env | vendor/ps3recomp/libs/system/sysPrxForUser.c:897 |  |  |
| `SYS_RSX_DBG` | env | vendor/ps3recomp/libs/video/sys_rsx.c:141 |  |  |
| `SYS_RSX_DMACTL_OFF` | env | vendor/ps3recomp/libs/video/sys_rsx.c:294 |  |  |
| `TCONST_ALL` | env | vendor/ps3recomp/libs/video/rsx_commands.c:658 |  |  |
| `TCONST_DBG` | env | vendor/ps3recomp/libs/video/rsx_commands.c:534 |  |  |
| `TCONST_FIFO` | env | vendor/ps3recomp/libs/video/cellGcmSys.c:2268 |  |  |
| `TCONST_MAX` | env | vendor/ps3recomp/libs/video/rsx_commands.c:656 |  |  |
| `TEXFMTDBG` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:12740 |  |  |
| `TEXUP_DBG` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:3090 |  |  |
| `TEX_AVGDBG` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:5671 |  |  |
| `TEX_BINDDBG` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:7159 |  |  |
| `TEX_BUDGET` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:5063 |  |  |
| `TEX_HILITE` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:5714 |  |  |
| `TEX_MARKEMPTY` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:5742 |  |  |
| `TEX_NOCACHE` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:5180 |  |  |
| `TEX_OFF_BIAS` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:5241 |  |  |
| `TEX_PROBE` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:12705 |  |  |
| `TEX_RAWDBG` | env | vendor/ps3recomp/libs/video/rsx_texture_capture.h:39 |  |  |
| `TEX_RAWDBG_DIR` | env | vendor/ps3recomp/libs/video/rsx_texture_capture.h:41 |  |  |
| `TEX_REMAP` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:5266 |  |  |
| `TEX_REMAP_ID` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:4849 |  |  |
| `TEX_RESOLVE_AUTO` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:12693 |  |  |
| `TEX_RGBA` | env | vendor/ps3recomp/libs/video/rsx_texture_layout.c:164 |  |  |
| `TEX_SAVE` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:5585 |  |  |
| `TEX_SRCDBG` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:5304 |  |  |
| `TTY_BT` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:4058 |  |  |
| `TTY_NO_DEDUPE` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:4023 |  |  |
| `VDATA_DBG` | env | vendor/ps3recomp/libs/video/rsx_commands.c:1160 |  |  |
| `VDEC_TRACE` | env | vendor/ps3recomp/libs/codec/cellVdec.c:191 |  | `docs/research/GRAPHICS_AUDIO.md` |
| `VP_ATTRS` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:10994 |  |  |
| `VP_ATTRS_DUMP` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:11022 |  |  |
| `VP_ATTRS_FP` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:10999 |  |  |
| `VP_BYPASS` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:3476 |  | `docs/VENDOR.md` |
| `VP_DUMP` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:3281 |  |  |
| `VP_FIXPROJ` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:6104 |  | `docs/VENDOR.md` |
| `VP_MVP` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:6047 |  |  |
| `VP_NOFIXPROJ` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:6103 |  | `docs/VENDOR.md` |
| `VP_NOFREQ` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:13471 |  | `docs/VENDOR.md` |
| `VP_PROBE` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:9601 |  |  |
| `VP_START_OFF` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:3499 |  |  |
| `VP_SUBMIT` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:9165 |  |  |
| `VP_TESTTRI` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:3476 |  | `docs/VENDOR.md` |
| `VP_W_ONE` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:3610 |  |  |
| `VRAMSCAN` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:9823 |  |  |
| `VRAMSCAN_BASE` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:9827 |  |  |
| `VTX_DUMP` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:3477 |  | `docs/VENDOR.md` |
| `VTX_POS` | env | vendor/ps3recomp/libs/video/rsx_d3d12_backend.c:3477 |  | `docs/VENDOR.md` |
| `VTX_TYPEDBG` | env | vendor/ps3recomp/libs/video/rsx_vertex_fetch.c:314 |  |  |
| `WAITBT_EVERY` | env | vendor/ps3recomp/runtime/syscalls/sys_event.c:365 |  |  |
| `WWS_KICK` | env | vendor/ps3recomp/libs/audio/cellAudio.c:624 |  |  |
| `YDKJ_ASSERTBT` | env | vendor/ps3recomp/runtime/syscalls/lv2_register.c:135 |  |  |
| `YDKJ_CRIBT` | env | vendor/ps3recomp/runtime/syscalls/lv2_register.c:112 |  |  |
| `YDKJ_CRI_CHAIN` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:1050 |  |  |
| `YDKJ_CRI_CREATE_OK` | env | vendor/ps3recomp/runtime/ppu/ppu_hle.cpp:524 |  |  |
| `YDKJ_CRI_EVFLAG` | env | vendor/ps3recomp/runtime/ppu/ppu_hle.cpp:289 |  |  |
| `YDKJ_CRI_GATE1TRACE` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:561 |  | `docs/NATIVE_REWRITE_PLAYBOOK.md` |
| `YDKJ_CRI_RESUME` | env | vendor/ps3recomp/runtime/spu/spu_workload.c:1302 |  |  |
| `YDKJ_CRI_TASKSET` | env | vendor/ps3recomp/runtime/spu/spu_workload.c:1028 |  |  |
| `YDKJ_CRI_WAKE` | env | vendor/ps3recomp/runtime/spu/spu_workload.c:1329 |  |  |
| `YDKJ_DMA_IMG` | env | vendor/ps3recomp/runtime/spu/spu_dma.h:590 |  |  |
| `YDKJ_E60` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:500 |  |  |
| `YDKJ_EVFLAG_DIR` | env | vendor/ps3recomp/runtime/ppu/ppu_hle.cpp:429 |  |  |
| `YDKJ_EVFLAG_INIT` | env | vendor/ps3recomp/runtime/ppu/ppu_hle.cpp:457 |  |  |
| `YDKJ_EVT_LENIENT` | env | vendor/ps3recomp/runtime/syscalls/sys_event.c:40 |  | `docs/VENDOR.md` |
| `YDKJ_FAKECOMPLETE` | env | vendor/ps3recomp/runtime/syscalls/sys_event.c:445 |  |  |
| `YDKJ_FORCEATTR` | env | vendor/ps3recomp/runtime/ppu/ppu_hle.cpp:366 |  |  |
| `YDKJ_FORCE_HLE` | env | vendor/ps3recomp/runtime/ppu/ppu_hle.cpp:268 |  |  |
| `YDKJ_G1_CTX` | env | vendor/ps3recomp/runtime/spu/spu_workload.c:1112 |  |  |
| `YDKJ_G1_LSPAT` | env | vendor/ps3recomp/runtime/spu/spu_workload.c:1110 |  |  |
| `YDKJ_GUARD_INST` | env | vendor/ps3recomp/runtime/syscalls/lv2_register.c:952 |  |  |
| `YDKJ_GUESTINIT` | env | vendor/ps3recomp/runtime/ppu/ppu_hle.cpp:377 |  |  |
| `YDKJ_GUESTINIT_CRI` | env | vendor/ps3recomp/runtime/ppu/ppu_hle.cpp:383 |  |  |
| `YDKJ_HANDLERFIX` | env | vendor/ps3recomp/libs/video/cellGcmSys.c:474 |  |  |
| `YDKJ_HLE_DRAW` | env | vendor/ps3recomp/runtime/syscalls/sys_event.c:455 |  |  |
| `YDKJ_INJECT_PAD` | env | vendor/ps3recomp/libs/input/cellPad.c:660 |  |  |
| `YDKJ_INSTDUMP` | env | vendor/ps3recomp/runtime/syscalls/lv2_register.c:928 |  |  |
| `YDKJ_KEEPGROUP` | env | vendor/ps3recomp/runtime/syscalls/lv2_register.c:1275 |  |  |
| `YDKJ_MEMFIX` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:2933 |  |  |
| `YDKJ_MINIMAL_CTX` | env | vendor/ps3recomp/runtime/spu/spu_workload.c:1075 |  |  |
| `YDKJ_NETOFFLINE` | env | vendor/ps3recomp/runtime/ppu/ppu_hle.cpp:612 |  |  |
| `YDKJ_NOEXIT` | env | vendor/ps3recomp/libs/system/sysPrxForUser.c:187 |  |  |
| `YDKJ_NOHDLR` | env | vendor/ps3recomp/runtime/syscalls/sys_ppu_thread.c:641 |  |  |
| `YDKJ_NO_CRI_CTX` | env | vendor/ps3recomp/runtime/spu/spu_workload.c:1072 |  |  |
| `YDKJ_NO_CRI_R4` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:4143 |  |  |
| `YDKJ_NO_PORTROUTE` | env | vendor/ps3recomp/runtime/syscalls/sys_event.c:43 |  | `docs/VENDOR.md` |
| `YDKJ_NO_REENTRY_ISO` | env | vendor/ps3recomp/runtime/ppu/ppu_hle.cpp:502 |  |  |
| `YDKJ_PAD_BTN` | env | vendor/ps3recomp/libs/input/cellPad.c:661 |  |  |
| `YDKJ_PAD_DELAY` | env | vendor/ps3recomp/libs/input/cellPad.c:662 |  |  |
| `YDKJ_POLTRACE` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:4188 |  |  |
| `YDKJ_Q23STACK` | env | vendor/ps3recomp/runtime/syscalls/sys_event.c:41 |  | `docs/VENDOR.md` |
| `YDKJ_RDY_D2` | env | vendor/ps3recomp/runtime/syscalls/sys_event.c:49 |  | `docs/VENDOR.md` |
| `YDKJ_RWATCH` | env | vendor/ps3recomp/runtime/ppu/ppu_loader.cpp:2181 |  |  |
| `YDKJ_SAVEDATA` | env | vendor/ps3recomp/runtime/ppu/ppu_hle.cpp:581 |  |  |
| `YDKJ_SPUREADY` | env | vendor/ps3recomp/runtime/syscalls/lv2_register.c:626 |  |  |
| `YDKJ_SPURSKERNEL` | env | vendor/ps3recomp/runtime/syscalls/lv2_register.c:595 |  |  |
| `YDKJ_SPURS_READY` | env | vendor/ps3recomp/runtime/syscalls/sys_event.c:420 |  |  |
| `YDKJ_SPUTASK` | env | vendor/ps3recomp/runtime/syscalls/sys_event.c:398 |  |  |
| `YDKJ_SPU_LSDUMP` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:4932 |  |  |
| `YDKJ_SPU_TRACE` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:561 |  | `docs/NATIVE_REWRITE_PLAYBOOK.md` |
| `YDKJ_STOP_HALT` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:530 |  |  |
| `YDKJ_SYNCLOG` | env | vendor/ps3recomp/runtime/syscalls/sys_cond.c:140 |  |  |
| `YDKJ_SYSCALL_ARG` | env | vendor/ps3recomp/runtime/spu/spu_channels.c:3232 |  |  |
| `YDKJ_TUNERFIX` | env | vendor/ps3recomp/runtime/ppu/ppu_hle.cpp:565 |  |  |

## Vendor tool environment switches

Literal `os.environ` and `os.getenv` reads in the Python tools under
`vendor/ps3recomp/tools/`.

| Name | Kind | First read | Help | First mention |
|---|---|---|---|---|
| `JT_DEBUG` | env tool | vendor/ps3recomp/tools/ppu_lifter.py:3911 |  |  |
| `LBP_JOBMOD_EXTRA_FUNCS` | env tool | vendor/ps3recomp/tools/lift_jobmods.py:58 |  |  |
| `PS3_KEYS_FILE` | env tool | vendor/ps3recomp/tools/private_keys.py:8 |  | `docs/BUILDING.md` |
| `PS3_USRDIR` | env tool | vendor/ps3recomp/tools/extract_jobmods.py:121 |  |  |

## Host build variables of the scripts

Literal `os.environ` and `os.getenv` reads in the Python files under `scripts/`.
These select a host build tool or a local path of a check. They are not launcher
switches of the game.

| Name | Kind | First read | Help | First mention |
|---|---|---|---|---|
| `CC` | env host | scripts/check_compressor_block.py:48 |  | `docs/BUILDING.md` |
| `CXX` | env host | scripts/check_deformation_depth.py:64 |  | `docs/NATIVE_GAME.md` |
| `INCLUDE` | env host | scripts/check_ppu_fp_console.py:404 |  |  |
| `LIB` | env host | scripts/check_ppu_fp_console.py:404 |  |  |
| `MS_FIXED_STEP` | env host | scripts/run.py:312 |  | `docs/NATIVE_GAME.md` |
| `MS_FRAME_TIME` | env host | scripts/run.py:312 |  | `docs/BUILDING.md` |
| `MV_CLANG` | env host | scripts/bench_spu_call_path.py:137 |  | `docs/NATIVE_GAME.md` |
| `MV_CLANGXX` | env host | scripts/check_ppu_fp_console.py:409 |  |  |
| `MV_COMPRESSOR_IMAGE` | env host | scripts/check_compressor_block.py:47 |  | `docs/NATIVE_GAME.md` |
| `PATH` | env host | scripts/check_gpu_clock.py:373 |  | `docs/BUILDING.md` |
| `ProgramFiles(x86)` | env host | scripts/project.py:53 |  |  |
| `VCINSTALLDIR` | env host | scripts/check_spu_stage_probe.py:619 |  |  |
