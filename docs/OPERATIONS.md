# Running and capturing

After [setup/build](BUILDING.md), use:

```powershell
python scripts/run.py --seconds 600
python scripts/run.py --seconds 600 --capture-havok
python scripts/run.py --seconds 600 --capture-havok-only
```

Each invocation creates a unique temp/runs/UTC_TIMESTAMP with launch.json, stdout/stderr logs, resources.jsonl, threads.jsonl, frames.csv, pad.txt and final.json after closure. Launch identity includes EXE/ELF hashes, PID/create_time and capture profile. It uses configured isolated userdata and mutes host audio. `--capture-havok` activates existing hooks if present plus graphics/audio probes and sparse RSX capture. `--capture-havok-only` enables the existing Havok observer without those additional probes. The flags are mutually exclusive; empty output does not prove those boundaries executed.

`threads.jsonl` holds one row per sample of the resource guard (about 2 s): `elapsed`, `main` and `threads`. `threads` is a list of `[id, user, system]` for each thread of the game process, with the CPU time of the thread in seconds; it is `null` when the guard cannot read the threads. `main` is the host thread id of the game main thread: the primary thread of the process, taken at the launch when the process has one thread. It is `null` when other threads exist at that read. `launch.json` holds the same value as `main_tid`. Thread names are in `native.err` as `[thr] tid=<id> name=<name>`. A difference of the CPU time between two rows over their time span is the CPU share of one thread in that window.

`--spu-interp-pc-hist` turns on the histogram of the guest pcs that the SPU
interpreter steps. Each host thread that interprets writes `[spu-pchist]`
lines: the 32 most counted 16-byte lines of local store, then the entry pcs
with their counts. `--spu-interp-pc-hist-write N` writes the lines each N
seconds. `scripts/run.py` terminates the game process, so a run needs the
second argument. The histogram adds one count per interpreter step. A run
with it is not a timing run. See `docs/research/NATIVE_JOB_TIMELINE.md`.

`--spu-staged-miss-dir <directory>` sets the directory of the local store
dumps that the runtime writes when a stage probe misses. The runtime dumps
the window of 0x8400 bytes below the branch target, at most four times per
process, and prints one `[spu-ovl] probe miss` line for each dump. The
directory must be under the `temp` directory of the worktree. The dump is
the input of the lift of a staged module. A run with it is not a timing run.

`--trace-task-lifecycle N` enables a separate task exit/return diagnostic budget,
1..4096 events per runtime component. `--trace-task-image ID` optionally restricts
it to a registered image without spending the budget on other images. The
launcher records both knobs in `launch.json`. Exit/yield requests and ordinary
entry-return cleanup are distinct events. The trace reports sequential exit
context and enabled-bit reads; it changes no task bits and does not prove an
atomic snapshot or race acceptance. It is disabled by default.

Owned child limits: 600s, available physical ≥4GiB, available commit ≥12GiB by default, private ≤14GiB. `--min-free-commit-gib 6` explicitly selects a 6GiB host commit reserve; accepted reserves are finite and 1..12GiB. `--min-free-physical-gib 1` allows concurrent host work with a 1GiB free physical RAM floor; accepted reserves are finite and 1..4GiB. These reserves are host headroom, not game memory requirements. They stay fixed during the run so the guard does not silently reduce its own stop threshold. Lower physical or commit headroom may cause paging and perturb timings; retain the recorded policy when comparing runs. Other guards remain active. `launch.json` and `final.json` record all byte limits and launcher/guard source hashes; a resource stop records its exact metric, value and bound. The [guard policy](../scripts/native_resource_guard.py) and [historical admission checks](../scripts/check_native_resource_guard.py) keep defaults and every other limit enforced. Write stop.txt in its run directory for closure. final.json distinguishes guards from natural exits; always inspect fatal logs even on exit 0. Match PID/create_time before attaching/stopping; preserve ordinary user RPCS3.

Menu/replay captures select `RSX_CAP_SCREEN_ONLY=1` and record it in launch
identity. A periodic sample due during an offscreen capacity drain stays due
until a present with draws since the previous present. The draws can all be
in earlier batches. Neither a drain nor a present without any new draws
spends the scheduled or burst budget. Raw diagnostic capture remains the backend default
(unset or `RSX_CAP_SCREEN_ONLY=0`). This changes capture selection only, not
rendering, submission order or guest presentation. A presenting manifest still
requires successful-Present/error checks and semantic image inspection.

With a supported DX12 executable, automatic replay writes the backbuffer and
a short manifest for periodic screen checks. Explicit `--capture-menu` and
armed bursts retain the full capture. `--replay-screen-stride 40` samples
more often than the default stride of 120. PAD_FILE actions still require
the same observed screen and acknowledgment.
For a normal step whose caption appears before it accepts input, a private
profile can set `stable_frames` to require up to four distinct matching
captures before one press. Intro skip remains a one-time optional action.
A required step can carry `min_delay_s` (0 to 120 seconds). The replay
sends the button only when the last acknowledged input is at least that old.
The game ignores a press that follows the previous one too closely, although
the screen of the step is on display. `20261209T135438.420371Z` shows the case.
The bike select confirmation followed the class selection after 4.9 seconds.
The game ignored it. The replay then held the throttle and the race never
started. A confirmation at 5.3 seconds or later started the race in each of
the 24 compared runs.
An intermittent game state keeps the caption of a step on screen. The content
of the reference is absent. The vehicle preview then stays black. The native
presents no new draw, so no new capture arrives. A private profile can give a
required step a `stall` object. It has `reference`, `roi`, `mode` and `after_s`
(1 to 120 seconds). Two conditions start the continuation. The last
acknowledged input is at least `after_s` seconds old. The latest completed
presented frame, fresh or stale, matches the stalled screen. The replay then
sends the button of the step once against that frame. Captures that match the
normal gate of the step block the continuation. The event goes to
`stalled_inputs`. The journal label ends in `-stalled`. This is the only path
that accepts a capture older than 30 seconds. It changes only the freshness
rule. The normal gate of the step does not change. A later fresh capture that
matches the normal screen of the step keeps the normal missed-press retry.
Private run `20261203T122224.492285Z` shows the case. The Mohawk label stayed
over a black preview, and the game accepted Enter there. A frame without the
stalled caption never continues.

Use `--d3d12-debug default|0|1` to select optional DX12 API validation.
Inherited `D3D12_DBG` is cleared: `default` retains the compiled policy, `0`
disables validation, and `1` requests it. Assertions and ordinary device,
queue and resource error handling remain active. The requested setting and
actual environment are recorded; confirm the backend's startup result because
a requested debug interface can be unavailable. Compare the same executable
with matched options before attributing a frame-time difference to validation.

`--profile-textures` enables existing aggregate texture setup/lookup/checksum/
remainder timing and cache outcomes (`PERF=1`, `RSX_TEXTURE_PROFILE=1`). It
records this environment without enabling broad asset captures or GPU queries.
These counters add overhead; retain the same profiling setting on both sides
of a comparison. Texture-call remainder includes several kinds of work and
must not be reported as allocation time alone.

Set `RSX_VERTEX_PROFILE=1` in the launcher environment to print one
`[VTXPROFILE]` line per frame. It reports vertex fetch bytes and time, indexed
uploader calls, cache hits and misses, direct output bytes, and cache copy
bytes and time. Fetch bytes count converted output, not guest input. Copy bytes
and time count the copies of all cached vertices, hits and misses. Each
`misses` value is one converted vertex. The option adds clock reads
and one log line per frame. Leave it off for timing runs that do not need
these counters. The default path does not read the profile clock.

For a renderer timing trial, add `--profile-renderer` to the normal launcher.
It enables CPU phase counters and two GPU timestamp queries per renderer batch, retaining
`rsx_phases.csv`, `[PERF]`/`[RSXPHASE]` logs and the exact timing environment in
launch/final records. It does not enable the broad Havok/asset capture profile.
The backend logs the active timestamp mode. Match GPU results to their
reported `gpu_frame` and include nonpresenting batches when summing GPU time
between Presents. Add `--profile-renderer-draws` for per-draw timing. This
adds query overhead and populates the small and other draw durations.

For CPU boundary timing without GPU queries, set `PERF=1` in
the launcher environment and leave `--profile-renderer` off. The report counts
render batches, including nonpresenting drains, and measures the whole render
function. `outside_render` is unclassified time between batches. The
`command_close` and `command_execute` fields isolate CPU wall time in the API
calls; they include driver work/waits and are not GPU execution durations.

With a private replay, `--replay-observe-seconds 120` retains two minutes after
the observed target instead of the default five seconds, subject to the same
overall `--seconds` and resource guards. Target observation remains a navigation
receipt; inspect images, errors and actual work before reporting a race result.
The launch identity also records inherited `MS_NATIVE_*` modes and `PERF`.

Process creation is reported separately from window readiness. The launcher
checks the owned D3D12 window is visible, unminimized and intersects the desktop,
writes `window.json`, then reports readiness for manual navigation. A hidden
window is a launch failure after 30 seconds even if rendering continues.
`scripts/native_window.py` sends no input and no activation command. It
minimizes the owned window only with `--window-state minimized`.
`scripts/check_native_window.py` rejects the real hidden-window trial.

The correction addresses the prior mistake of reporting visibility from a PID.
Trial `20261011T151137.499215Z` had an owned hidden window; the regression rejects
that state. After explicit showing in the D3D12 backend, muted no-input trial
`20261011T153310.991243Z` recorded a visible owned window at 0.157 s and ended
at its 12 s duration guard. This verifies launch readiness only. The inherited
hide mechanism was not traced, and this run does not verify menu or race rendering.

`--window-state shown|minimized` selects the state of the game window during
the run. The D3D12 backend needs a window, so this is not a headless mode.
`shown` is the default. The window stays visible and active, as before this
option. With `minimized`, the game shows the window and activates it at start
for about 3 seconds (the boot). Then the launcher finds the ready window, as
described above, and minimizes it without activation (`ShowWindow` with
`SW_SHOWMINNOACTIVE`). The focus goes back to the window that had it before.
The launcher then reads the state of the window again. If the window is not
minimized, the run stops with one reason line. `launch.json` records the value
under `window_state`. `window.json` holds the state of the window before the
minimize call and the result of the call under `minimized_after`.

The launcher cannot start the window minimized through `STARTUPINFO`. The
runtime creates the window with `WS_VISIBLE`, and the game window is not the
first top-level window of the process, so Windows does not apply `wShowWindow`
to it. Trial `20261210T163531.500700Z` with that path showed the window visible
and in the foreground. `STARTUPINFO` stays at `SW_SHOW`.

The readiness check is the same for both values: it accepts a visible owned
window that is not minimized and intersects the desktop. The screen gates of
the replay read the captured back buffers, not the window. `python
scripts/check_window_state.py` checks the option, the minimize call and the
launcher lines without a game run.

Measured result: a minimized window gives the median and the tail of the
foreground window. 6 paired runs; each difference is foreground minus
minimized. Median frame time: -0.10 ms, standard deviation 0.77 ms, paired
t -0.33. p90 frame time: -1.82 ms, paired t -1.15. Share of frames over
33 ms: -2.5 points (7.3 % foreground, 9.8 % minimized), paired t -1.21.
Limit: with 6 runs, only a difference with t = 2 or more is outside the
noise. These three differences are inside the noise.

Inherited probes are cleared; development SPU_PM_INTERP=1 remains. Six known pre-menu wedge probes are zeroed: SPU_WP, SPU_PM_GATE_TRACE, SPU_PM_RETIRE_GUARD, SPU_PM_PC_RESUME, SPU_PM_FLOW_RESUME, SPU_PM_YIELD_RESUME. Probe-off boots both clean/instrumented menus; individual guilty knob is not isolated. FLOW_FSDBG=1 correlated with early resourcesystem 938 fatal and is omitted. Hooks alone were exonerated for this pre-menu wedge, not permanent stability.

## Measured launch preset

`--preset race` gives the launcher the option set of the measured race runs:

```powershell
python scripts/run.py --preset race --seconds 600
```

The preset gives a value to an option only where the command line leaves that option at its
default. An option that you pass keeps your value, also a value that equals the default. Without
`--preset` the launcher changes nothing.

The set has six option groups and the switch group `RSX`. Presentation: `--vsync 0`, `--d3d12-debug 0`, `--submit-draws 1024`,
`--drain-overlap 1` and `--prompt-flip`. Textures: `--texture-retention 1`, `--texture-watch 1`
and `--vertex-cache 1`. Surfaces: `--cpu-surface-fast 1`, `--cpu-surface-snapshot-fast 1`,
`--surface-prefetch 1` and `--eager-surface-submit 1`. Jobs: `--native-owned-jobs`,
`--jobmod-header-fnv`, `--pm-native-services`, `--native-policy-pass`, six SPURS lanes,
`--spu-task-pool 1` and the three SPURS wake options. Native kernels: particle thresholds,
collisions and random, vehicle update, particle kernel and visibility batch. Depth: the depth
observer and the native depth query.

The last two groups need a build with the matching capability. Build the preset with
`python scripts/project.py build --preset race --build-dir build/race`. The build preset sets the
checked optimization flags, the release CRT and the native kernels of the launch preset, each
only where the command line does not give the option. A build without `--preset` keeps each
default. `build_identity.json` holds `build_preset`.
An option of the two groups stays off when the selected executable lacks its capability. The
native depth query also stays off without the observer. `launch.json` holds `preset` and
`preset_skipped`, the names of the options that stayed off.

The set also holds the switch group `RSX` with the three RSX deform switches:
`--rsx-switch RSX_DEFORM_TARGETS=00A80500`, `--rsx-switch RSX_DEFORM_BUFFER=1` and
`--rsx-switch RSX_VP_COMPACT=1`. The preset appends these three switches to the switches of your
command line. The switches of your command line stay first. When you pass a switch with the same
key, your switch keeps its value and the preset appends no switch for that key. The key is the
part before `=`. The launcher validates the appended switches with the same loop that validates
the switches of your command line. A switch never stays off.

Measured result (chain `w7pr`, 2026-12-13): the frame time is `dt_ms` of `frames.csv` over the
last 1800 frames. Arm `pr0` is `--preset race` of the launcher before this change. It gives p50
35.35 ms in 3 runs (standard deviation 1.33 ms). Arm `pr2` is the same set with the three
switches. It gives p50 19.73 ms in 2 runs (standard deviation 0.62 ms). One run of arm `pr2` did
not observe the menu replay target. The count does not include it. The p50 of arm `pr2` against
arm `pr0` is -15.61 ms (Welch t -17.73). The exe is `f9b3fdaa8e2c` of build `w6-main`. The table
of the four windows is in `docs/research/RIDE_FRAME_BUDGET.md`, section 9.5 "Launch preset
against the measured set".

Three options of the full chain set are not in the preset: `--cpu-surface-stale 02A30480`,
`--rsx-switch RSX_NO_BATCH_RETIRE=1` and `--spu-inplace-merge 1`. Chain `w7lo` (2026-12-13,
exe `f9b3fdaa8e2c` of `build/w6-main`, commit `87823f20`, window last 1800 frames, `dt_ms` of
`frames.csv`, valid runs only, perturbed runs excluded and replaced) tests removing each option
from the full chain set: arm `lo1` (full set, 4 runs) gives p50 18.88 ms (sd 1.13, mean
20.84 ms); arm `lo2` (without `--cpu-surface-stale 02A30480`, 3 runs) gives p50 19.22 ms
(sd 0.32, p50 delta +0.34 ms, Welch t +0.58, mean 20.18 ms, mean delta -0.66 ms, t -2.80);
arm `lo3` (without `--rsx-switch RSX_NO_BATCH_RETIRE=1`, 3 runs) gives p50 19.29 ms (sd 0.63,
p50 delta +0.42 ms, Welch t +0.62, mean 20.32 ms, mean delta -0.52 ms, t -1.19); arm `lo4`
(without `--spu-inplace-merge 1`, 2 valid runs) gives p50 19.08 ms (sd 0.54, p50 delta +0.21 ms,
Welch t +0.31, mean 20.02 ms, mean delta -0.82 ms, t -1.21); arm `lo5` (without all three,
3 runs) gives p50 18.93 ms (sd 0.41, p50 delta +0.05 ms, Welch t +0.08, mean 20.10 ms, mean
delta -0.75 ms, t -2.15). The p50 deltas are inside the noise: +0.05 to +0.42 ms, Welch t
+0.08 to +0.62. The mean deltas favor the arm without the option: -0.52 to -0.82 ms, Welch t
-1.19 to -2.80. The preset does not need the three options for the p50. The table is in
`docs/research/RIDE_FRAME_BUDGET.md`, section 9.5 "Launch preset against the measured set".

The measurement of each group is in `docs/research/RIDE_FRAME_BUDGET.md`, section "Launcher
options". The preset is not the default. `scripts/check_launch_preset.py` checks the wiring and
the states of the preset without game input.

## Runtime profile admission (issue 149)

The default `--execution-profile baseline-interpreter` retains that curated
environment. Admission requires the selected EXE's adjacent `build_identity.json`,
matching EXE and configured ELF hashes, selected runtime source and recorded
capabilities. Older builds without capabilities must be rebuilt. Capabilities
are never inferred from a later source checkout. An unsupported baseline fails
before run retention, output creation, PAD replay or process creation.

For a deliberate trial of a runtime without the curated policy interpreter:

```powershell
python scripts/run.py --executable 'build/separate/ms1_recomp.exe' --execution-profile toolkit-default --seconds 60
```

`toolkit-default` omits the curated interpreter and resume/probe switches; inherited
SPU/FLOW diagnostics are still cleared. It requires explicit selection even if
the baseline is unsupported. `launch.json` and `final.json` retain the selected
profile, exact profile environment, matching build record and EXE/ELF identities.
The recorded build source includes its capability-source hash and, for a toolkit
Git checkout, revision and dirty status. These records identify the selected
build; they do not prove all possible source capabilities or execution parity.

This selection starts a fresh runtime baseline. It is not an API-only comparison
with an earlier curated D3D12 build. Renderer comparisons need matching runtime,
CPU/SPU/input profiles, build conditions and observations on both renderers.
Vulkan host integration remains under #146; this tooling change launches no
Vulkan trial and establishes no original assets, race entry or 30 FPS result.

`python scripts/check_runtime_profile.py` uses authored inert identities and
intercepts native compilation/process creation while executing the real build
and launcher entry points. It requires Python 3.10+ and `psutil` from
`requirements.txt`. Add `--historical-runtime PATH` to verify actual
`runtime/spu/spu_channels.c` from own-fork commit
`39a36296511c445707adabcd312f0b740cfbd694` (Git blob
`506da3f99dbfa7576dda3d0d53d9d859643e54fb`): the unsupported default must
reject before launch and explicit toolkit-default must record the selection.
`--fetch-historical` fetches only that file at the pinned commit (CI uses it on
Linux and Windows). Without that source, only this optional historical check is
skipped, and the skip is reported. No game
inputs or original instructions are used by either check.

Use `--prompt-flip` to let the guest waiter consume the completion of its
own drained frame when the renderer takes it for presentation. This enables
both GCM completion switches and preserves the refresh limit. Use
`--profile-flip` to log latency in groups of 64 waits. The launcher records
each explicit selection. Both options default to off.

CPU surface dependency diagnostics use `scripts/run.py --profile-cpu-surfaces`.
This explicitly enables and records the existing `RSX_CPU_SURFACE_PROFILE=1`
backend diagnostics after inherited RSX settings are cleared. Each completed
request reports absolute QPC timestamps, client/renderer IDs, exact-range
matches, clean hits, copies, bytes, and disjoint queue/service/copy/fence phases.
Use matches and copies to distinguish stale page dispatches from required GPU
synchronization before changing ownership or waits. Per-request timing and log
I/O perturb execution; keep these captures separate from performance comparisons.
The option changes no readback, completion, error or deadline behavior.
It also records up to 64 snapshot admission observations from the renderer
owner, including current primitive/draw state, requested ranges and candidate
surface extents/generations. Sequence IDs join these records to returned
statuses. A cap is explicit. These observations perturb diagnostic timing.

## Input and proof

Write one ASCII line MASK POLLS to the current pad.txt:

```powershell
Set-Content -LiteralPath 'temp/runs/YOUR_RUN/pad.txt' -Value '0x4000 8' -Encoding ascii
```

File clears on consumption; stdout acknowledges [cellPad] PAD_FILE press. Default 40 polls can auto-repeat. Hex masks: CROSS 0x4000, START 0x0008, UP 0x0010, RIGHT 0x0020, DOWN 0x0040, LEFT 0x0080. The historical “7-press” list CROSS×4, DOWN, CROSS contains six presses; screens and acknowledgments override old timing recipes.

For a known menu checkpoint, use `python scripts/run.py --menu-replay PRIVATE_PROFILE.json`. The supported launcher captures game-internal backbuffers and drives normal input without desktop capture, focus or input. Schema 1 profiles contain the selected ELF SHA256, observed reference BMPs/ROIs/labels, single-button steps with 1..8 polls, and a target with optional additional checks. Profiles and reference images remain private. Text comparisons use white-glyph overlap; exact RGB comparison requires an unchanged observed ROI. A heading alone can match a help overlay: include a distinguishing target check.

PAD_FILE replacement retries a sharing violation at most six times, rechecking
ownership immediately before each attempt. A revoked run or persistent sharing
error preserves the existing command and removes the pending file. The actual-send
regression in `scripts/check_menu_replay.py` covers transient/permanent sharing,
revocation during the delay, and a real Windows handle without delete sharing.
This does not explain the separate historical replay-ownership failure.

Replay binds required and optional sends to the frame whose complete gate set
passed. A newer completed presenting frame before selection or PAD_FILE replacement
requires fresh gate validation. The regression changes a secondary condition while
preserving the caption and checks that neither route writes a command.

Throttle in a replay: a profile may carry the optional key `gameplay_hold` with an
integer `mask` and integer `polls`. The only accepted mask is 0x0200 (R2, the race
throttle) and polls run 1..600000. `menu_replay.replay` writes one hold after the last
required step succeeds, including after a stalled-screen continuation of that step, and
records it as `gameplay_hold` in `menu-replay.json`. The vehicle rides the throttle until
it hits something; the replay has no steering. Frame times from a run with the hold are
not comparable with runs without it, because the race now drives deep gameplay.

### Held directions and rows without an end in the menus

`--menu-travel 1` (`MS_MENU_TRAVEL=1`, off by default) makes long rows shorter:

- A direction that stays pressed gives its event again after 400 ms, and then
  every 120 ms, as a key does. The game gives one event per press.
- A new press of right at the last word of a row goes on at the first one, and
  left at the first one at the last. A direction that stays pressed stops there.

This covers the rows of words of the main menu and of the pages behind it, and the
menus of SETUP. The two loudness rows of SETUP are a scale and keep their ends.
The row of the tickets goes around in the game already. The pause menu of a race
reads the pad in its own way and stays as it is.

`src/motorstorm/menu_travel.cpp` binds `ClientHandler::getGuiEvent`, the steps of
the two copies of `HorizontalSlideMenu` and `ToolboxState::HandleEvent`. The turn at
an end is the search of the game for the next word that can be chosen, once more from
a place outside the row. The source belongs to the menu boot group, so
`--no-menu-boot` builds do not have it, and the launcher refuses the option for a program
without the five bindings. Check: `scripts/check_menu_travel.py`.

### Native menu boot

Supported debug-US builds enable the identity-checked startup policy by default.
The policy accepts the configured selected language through its original handler,
closes the first opening-video request at verified caller addresses, and lets the
original finished-video transition perform menu initialization, profile saving,
background-video start and music setup. Background and later movie requests retain
the original path. This changes startup workflow under the owner direction in #323.

`--original-intro` selects reference startup. Build `--no-menu-boot` omits the binding.
Other target identities retain original startup. Launch metadata records the selected
`MS_BOOT_MENU` value and the selected executable's `menu_boot` capability.

Menu-start replay profiles declare `"startup": "menu"` and begin at PLAY.
Original-start profiles declare `"startup": "original"` or omit the field.
The launcher checks profile mode against selected build/runtime mode before launch.
Continue the subsequent menus through the existing observed-screen gates.
Authored tests cover caller identity, one-time selection, callback completion,
original mode, background forwarding and eight compiled negative controls.
Owned muted run `20261117T040309.228124Z` verified this policy at source
`6c42e97eac5b8dc4c0b418ba35b8307410614f3b`, EXE
`20dd52eaee7c66cdf0540f34d43b379f3ac51b9d419a222c1657b068fb0342bd`.
It reached the inspected PLAY menu with zero required/optional replay inputs and
no PAD_FILE press receipts. Both native startup markers and the `gui_d.m2v`
background open were present. The owned target guard closed at 34.406 seconds.
This verifies startup behavior. Race graphics, interpreter removal and minimum
30 FPS remain open. Private receipt is
`temp/menu-boot-evidence/20261117T040309.228124Z/analysis.json`.

Reference runs selected with `--original-intro` use continuation profiles with
screen-gated intro skips in `optional_actions`.
Each uses the same observed reference/ROI/label/button/polls as a required step,
plus `after_step` (the number of required steps already acknowledged). An action
sends once when observed; an absent intro does not block the route. The target
is checked first. An optional action can carry `delay_s` (0 to 120 seconds).
The action then sends only when its screen still matches that long after the
last acknowledged input. A route uses this for a confirmation that the game
ignored: list the same gate again as an optional action with `after_step`
equal to the number of required steps and `delay_s` 8. The target is checked
first, so the retry stops when the next screen is there.
The replay repeats a missed press only when the screen of that step is still
on display 6 seconds after the press and a later required step follows. The
last required step gets no repeat: its press starts the load of the race, the
old screen stays on display during the load, and the game does not read the
pad then. A repeat without a receipt does not end the replay.
Use `mode: "contrast"` for colored or fading intro captions:
normalized grayscale correlation retains the 0.95 match threshold and rejects
flat references/observations. For visibly verified fades, `reference_variants`
lists additional private BMP paths using the same ROI/mode. They belong to the
same action: any matching variant selects the reference used for the acknowledged
send, then consumes that action once. Keep the 0.95 threshold; do not duplicate
skip actions for alternate images. Avoid blank-screen skip gates. The regression
for issue104 rejects ignoring an observed variant and reusing an action on a
second variant. Native runs `20261014T233820.319968Z` and
`20261014T233859.335448Z` each acknowledge one CROSS8 on the Sony caption and
reach visually inspected PLAY frame11; both close at about 38.5 seconds. They
use EXE `d9b1af564150eb048ede3cfaa39ae809035433917ddc0c5adb8618cb1e96c33b`.
These are intro/menu receipts, without a graphics or race verdict. The regression
checks faded captions, wrong screens, absent/repeated intros and target priority.

Native trial `20261013T134536.081481Z` (EXE
`5ba10a87abd5667cc498317282b5236d51a4dcadad9cc117be7a592fb945c111`)
acknowledged English, then CROSS on the observed intro caption at 13:46:06 UTC.
The next retained backbuffer shows PLAY over the original menu background;
the owned muted run closed at 42.406 s after target observation. This proves
intro skipping and the menu checkpoint, not ticket/3D correctness or race entry.
The optional-skip regression fails against main `b921cad` because it omits
the expected skip input; retained red/green logs and frames remain private.

Screen/input selection requires a complete internal BMP and exactly one
`presenting=1` manifest field. Offscreen (`presenting=0`), missing, partial or
ambiguous presentation status cannot authorize input. Offscreen captures remain
available for renderer analysis. Issue125's production-selector regression rejects
frame25 of run `20261015T163536.232616Z` and selects presented frame24; neither
selection nor a nonblack image proves a playable race. Authored selector cases
run with `python scripts/check_menu_replay.py`.

Replay validates the target identity before launching, checks PID/create-time/executable/PAD_FILE ownership before writes, waits for fresh internal frames and input receipts, refuses unknown screens, and stops on timeout/error. A stalled-screen continuation is the one exception: it accepts the last completed capture. An observed target is not a graphics or gameplay verdict. Do not request repeated manual navigation for an established checkpoint or jump directly into a guest scene. `scripts/native_pad.py --help` describes the one-step gated interface; `python scripts/check_menu_replay.py` tests the rejected blind recipe, wrong screens, ownership and observed-state progression without game bytes.

Completed backbuffers are selected by numeric frame sequence, including the
`frame_99` to `frame_100` boundary. Lexicographic ordering previously selected
an old `frame_99` while `frame_277` was fresh; the freshness guard refused input.
The producer writes the manifest before exporting its backbuffer, so selection
also requires a complete BMP header and its declared pixel payload. Partial
writes remain unavailable; unsupported completed headers still raise errors.
The authored regressions cover numeric ordering, missing manifests, empty or
short headers and a truncated pixel payload. Both former selectors fail their
respective new checks; all ten menu-replay checks pass after correction.

Muted named-US run `20261013T192701.416457Z`, EXE SHA256
`e1e041a43880f7cfe71a58ee0dfb4ccc866ca524cf8ce8a7276fee52fa711e34`,
acknowledged ordinary ticket, Anything and class inputs from completed frames
125, 127 and 129, then observed the selected MOHAWK heading in frame 130.
The latest completed frame was 159 when the owned run stopped explicitly at
130.828 seconds. The private ticket-art reference was updated from an observed
capture of this clipping candidate; no freshness/ownership threshold changed.
This verifies replay beyond the ordering boundary, not bike or race correctness.

### SETTINGS in the main menu

`--pc-options 1` (`MS_PC_OPTIONS=<file>`, off by default) turns SETUP in the main
menu into SETTINGS, with the options of the PC version next to those of the game:

- PICTURE: the table below. An option with more than two values opens them in a
  row of their own above the options, starting on the value that is set.
- AUDIO: EFFECTS, MUSIC and PLAYLIST of the game, and OUTPUT: the sound device,
  `AUDIO_OUTPUT=<id of Windows>` at the start. The first choice is the default
  device of Windows, and the sound follows that one. When the chosen device is
  unplugged, the default one plays until it is back.
- CONTROLS: LEFT STICK DEADZONE and RIGHT STICK DEADZONE (`PAD_DEADZONE_LEFT`,
  `PAD_DEADZONE_RIGHT`): the percentage of the way of a stick that counts as its
  middle, 0 to 100 in steps of 5. Behind them stand the pages of the game:
  MAPPING, INVERT CAMERA CONTROL and MOTION SENSOR.

The accept button takes the next value or opens the row, and the back button
closes one row. A change acts on the running game at once. SETTINGS stands in
front of EXTRAS.

The last word is QUIT GAME. It asks first: the row shows the question, NO and
YES, and starts on NO. YES closes the window and ends the process on the same path as
a click on its cross. A direction or an accept button that was down when the question
opened does nothing until the pad was let go. The launcher refuses `--headless` with
`--pc-options 1`, because that run has no window.

| Option of PICTURE | Values | Switch at the start |
|---|---|---|
| VSYNC | ON, OFF | `RSX_VSYNC` |
| FPS LIMIT | OFF, 30, 60, 90, 120, 144, 165 | `GCM_FLIP_LIMIT_FPS` |
| RESOLUTION | 720, 800, 1080, 1440, 2160 | `RSX_RES_SCALE` = 1, 10/9, 1.5, 2, 3 |
| SHADOWS | OFF, NORMAL, HIGH, ULTRA | `RSX_SHADOW_SCALE` = off, 1, 2, 4 |
| SHADOW DISTANCE | 100%, 200%, 400%, 1000% | `MS_SHADOW_DISTANCE` = 100, 200, 400, 1000 |
| TEXTURE FILTER | NORMAL, 4X, 8X, 16X | `RSX_ANISO` = 1, 4, 8, 16 |
| ANTI-ALIASING | NONE, MSAA, MSAA + FXAA, MSAA + SMAA, FXAA, SMAA | `RSX_POST_AA` = none, 0, fxaa, smaa, fxaa-only, smaa-only |
| DISPLAY MODE | WINDOWED, BORDERLESS, EXCLUSIVE | `RSX_DISPLAY_MODE` = windowed, borderless, exclusive |
| ASPECT RATIO | 4:3, 16:10, 16:9, 21:9, 32:9 | `RSX_ASPECT`, the same text |
| HUD | MIDDLE, EDGES | `MS_HUD_PLACE` = middle, edges |
| MOTION BLUR | ON, OFF | `MS_MOTION_BLUR` |
| SCREEN SHAKE | ON, OFF | `MS_SCREEN_SHAKE` |

With MOTION BLUR OFF the view hears in each frame that its camera jumped
(`View::CameraMatrixSet`), so no pixel moved for the shaders, and the objects that move on
their own stay out (`MotionBlurVelocityRCX::Execute`). The filter still runs, because it also
makes the picture of the screens beside the track. SCREEN SHAKE OFF
leaves out `CameraShake::ShakeCam`, the function that turns the camera for hits, crashes
and the boost. The effects of a crash on the picture itself stay. Both are in
`src/motorstorm/camera_motion.cpp`; check: `scripts/check_camera_motion.py`.

With SHADOWS OFF the game treats each track as one without a shadow map: it clears the map and
draws no object into it. The soft dark spot below a vehicle is no part of this map and stays.
`RSX_SHADOW_SCALE=off` works in a build with the menus; the module is
`src/motorstorm/shadow_switch.cpp`; check: `scripts/check_shadow_switch.py`.

SHADOW DISTANCE is in percent of the distance of the game. The game leaves an object out of the
shadow map when it is small there, so the shadow of a pile of tires comes only when the player is
close. At 200% an object throws its shadow from twice as far. The map itself stays as it is. More
objects go into it, which costs time, so the default is 100%. The module is
`src/motorstorm/shadow_distance.cpp`; check: `scripts/check_shadow_distance.py`.

TEXTURE FILTER sets the anisotropic filter of the textures. NORMAL is the filter that the
game asks for. With 4X, 8X and 16X the ground stays sharp farther away, where it is seen at a
flat angle. Textures that the game reads without smoothing keep their filter. Check:
`scripts/check_rsx_sampler_tables.py`.

SETTINGS also stands in the pause menu of a race and of a Time Trial, below the words
of the game. Its page has the same options. AUDIO has EFFECTS and MUSIC too, and CONTROLS
has INVERT CAMERA CONTROL. MAPPING, PLAYLIST and MOTION SENSOR need the main menu. Up and
down choose a row, left and right change its value at once, the accept button changes a
choice of two, and the back button goes back. START goes on with the race. The module is
`src/motorstorm/pause_settings.cpp`; check: `scripts/check_pause_settings.py`.

The FPS LIMIT is the one of the races. The menus move by frames, so at 30 they would be
half as fast as at 60: outside of a race a limit below 60 counts as 60.

The choices are kept in `pc_options.txt` in the userdata folder, one `key=value`
per line. A switch that the launcher sets wins over the file, so a run with
`--vsync 0`, `--fps-limit 60` or `--fps-limit 0` does not depend on the choices of the player;
a change in the menu still acts in that run. The value of the launcher is never
written to the file, so the next normal start has the choices of the player again.

`src/motorstorm/pc_options_menu.cpp` binds the entry, the exit and the update of
`MainMenuState` and `MenuState::HandleEvent`, and puts the words of the main menu
in order. `src/motorstorm/options_pages.cpp` fills the three pages (`setupMenu` of
`ToolboxMenuState`, `AudioMenuState` and `ControllerOptionsMenuState`) and makes the
rows above them. Both call the row of the game, `evo::HorizontalSlideMenu`, for
everything on the screen. `src/pc_options.cpp` holds the options: a new one is one
line of the table. All of it belongs to the menu boot group, so `--no-menu-boot`
builds do not have the menu, and the launcher refuses the option for them. Checks: `scripts/check_pc_options.py`,
`scripts/check_pad_deadzone.py` and `scripts/check_audio_output_follow.py`.

### WRECKREATION: a race of the own choice

`--wreckreation 1` (`MS_WRECKREATION=<file>`, off by default) adds the word
WRECKREATION to the main menu, behind PLAY. It leads to a race against the AI
drivers that the player puts together, without a ticket and without a result in
the save:

| Option | Values |
|---|---|
| TRACK | all eight |
| TIME OF DAY | the 3 to 6 that the track has |
| LAPS | 1 to 5 |
| CLASSES | each vehicle class allowed or not, for the rivals and for the player. A class without driving lines on a track cannot be chosen there |
| RIVALS MIN, RIVALS MAX | 1 to 14; the race draws a number between them, and the vehicles |
| CATCH UP | ON: the rivals keep near the player, as in the festival. OFF: each drives at its own pace |
| VEHICLE | each vehicle and each livery of an allowed class |

START RACE begins that race. TIME TRIAL begins a race against the clock on the same track,
at the same time of day and with the same vehicle: a mode that the game has complete, with
split times, best times and ghosts. The disc does not have some of its pictures, so
`wreckreation_pictures.cpp` draws simple ones: the bar behind the chosen ghost, the boxes, the
tick and the two buttons. The brushes behind the words of its pause menu are those of the
regular one (`trial_brushes.h`), and its sounds too.
That pause menu also stays while the game asks whether to quit; here it goes away, as in
the festival. The times and the menu leave the picture while the right stick moves the camera in
the pause (`pause_camera.h`), as the HUD of a regular race does.
A ghost is only there to be seen: no sound, no shadow, no dark patch, no dust, dirt or flames, and
one that is switched off is not drawn at all. The boost is ready from the start, as in Time Attack.

Left and right choose a word, up and down change its value, and the accept button
takes the next value or opens the list. A panel shows all choices. The choices are
kept in `wreckreation.txt` in the userdata folder, one `key=value` per line. A line
`seed=<number>` makes the draw the same after each start, for tests.

The game still has a mode with this name, but nothing in it leads there: pages for
options, class, vehicle, and loading, and the way back after a race.
`src/motorstorm/pc_options_menu.cpp` puts the word into the menu and sends the event
of that mode, `wreckreation_page.cpp` gives the options page its words, and
`wreckreation_race.cpp` gives the race setup of the festival (`LoadGameState::SetupGame`)
a race description and a start grid. `src/wreckreation.cpp` holds the rules between the
options and the draw. A race never has more than 14 rivals and 12 different bodies, the
one of the player included: the
game has places for 16 vehicles, and no race of the disc is heavier. All of it belongs to
the menu boot group, and the launcher refuses the switch for a build without it. A log line `[wreck] race on track ...` names each race. Checks:
`scripts/check_wreckreation.py` and `scripts/check_wreckreation_pages.py`.

### Internal resolution and shadow maps

`RSX_RES_SCALE=<n>` draws the picture with n times as many pixels in each
direction, and `RSX_SHADOW_SCALE=<n>` does the same for the shadow maps. Both
take a multiple of 0.25 from 0.5 to 4; 1 is the default and changes nothing.
With 1.5 the game's 1280 x 720 becomes 1920 x 1080, with 2 it becomes
2560 x 1440. The load on the graphics card grows with the square: 2 means four
times as many pixels. Values below 1 help a slow graphics card. A ratio of two
numbers in the same range is for a screen with other lines: `RSX_RES_SCALE=10/9`
with `RSX_ASPECT=16:10` draws the 1280 x 800 pixels of a Steam Deck.

The game keeps its sizes. Only the picture itself is larger: the display buffer
and each target with the sides of the display (the scene of MotorStorm, 1440 x
1280 on its side with two samples a pixel, and its resolve, 720 x 1280). The
deformation map, the exposure, the blur steps, the particle buffer and the dirt
maps of the vehicles keep their size. When the game reads a scaled target on
the CPU, it gets one pixel out of each block. The window shows the display
buffer fitted to its size, so a larger picture needs a larger window to show all
of its pixels; in a small window it still smooths edges. In a fitted window (next
part) the display buffer has the size of the window instead, so the HUD is always
drawn with the pixels of the screen, at each resolution of the picture.

`GCM_COMPOSITE_RT` and `GCM_GUEST_FB` copy pixels of the game to the display, so
RESOLUTION stays at 720 with them: PC OPTIONS neither shows nor keeps a choice
that the run cannot have.

Log line at the start and at each change: `[RESSCALE] picture 3/2: 1280x720
drawn as 1920x1080; shadow maps 1/1`. Details: [VENDOR.md](VENDOR.md),
"Render targets with a scale". Check: `scripts/check_rsx_res_scale.py`.

### Display mode and aspect ratio

`RSX_DISPLAY_MODE=windowed|borderless|exclusive` and `RSX_ASPECT=<w>:<h>` (from
5:4 to 4:1) choose how the game covers the monitor and which shape its picture
has. Both are unset by default, and the window then works as before. With
`--pc-options 1` the window is always a fitted one, also at the first start and
with the choices WINDOWED and 16:9: the picture is drawn in the size that the
window shows, and it keeps its shape. With `GCM_COMPOSITE_RT` or `GCM_GUEST_FB`
the window works as before in each case, and the menu takes no other mode and no
other shape. SETTINGS,
PICTURE has both, and a change there acts at once.

- `borderless` is a window without a border over the whole monitor. Other
  windows open over it without a change of the screen.
- `exclusive` gives the monitor to the game while its window is in front. When
  you turn to another window (Alt+Tab), Windows takes it back; it returns with
  the window. If Windows says no, the game stays borderless and asks again the
  next time. Neither mode changes the resolution or the rate of the monitor.
- The picture keeps its shape in each window: the rest of the window is black. A
  window that misses the shape by less than 3 % is filled, because the screens
  sold as 21:9 have 64:27, 43:18 or 12:5.

The game draws each shape itself, nothing is stretched. On a wider picture the
camera sees more at both sides, and the HUD and the menus keep their size in the
middle. The game keeps beside the 16:9 page of a menu or of the HUD what waits
for its turn (tickets, medals, lists, numbers). A wider picture would show it, so
an object or a text that lies beside the page as a whole is not drawn. The dark
bars of the menus reach the edges of the picture. The films of the menus and of the
start fill the width in their own shape and lose a part above and below
(`src/motorstorm/film_shape.h`, in the wrapper of `MS_VIDEO_PACE`).
On a narrower one the game does what it does on a television of 4:3: the
menus stay 16:9 between black bars, the race fills the picture, and below 1.4
the HUD has a layout of its own, chosen when the race loads. RESOLUTION counts
the lines of the picture, so 1440 at 21:9 is 3440 x 1440 on such a screen.

`MS_HUD_PLACE=edges` (HUD in PICTURE) puts the HUD of the race at the edges of
a wider picture: the boost display at the left one, the time, the lap and the
position at the right one, each as far from it as on a 16:9 screen. The
countdown, the messages, the pause menu and the results stay in the middle. The
default is `middle`: all of it on the 16:9 page. The game names the parts of its
HUD and sorts them into groups (`OsdSystemEntity::SetMeshFlags`); the switch goes
by these groups. A 16:9 or a narrower picture has nothing to move. The launcher
refuses every other value.

Log lines: `[WINDOW] client 3440x1440: picture 2560x1440 at 440,0` and
`[WINDOW] exclusive fullscreen: on`. `src/motorstorm/picture_shape.cpp` binds
`GetSysAspectRatio`, four functions of the flat interface layer, the two that
draw the objects and the texts of the menu scenes and of the HUD
(`GuiSceneMeshRenderable::Render`, `FontRenderable::pushCommands`), and for the
place of the HUD `OsdSystemComponent::RenderOSD` and `FontRenderable::Draw3D`,
`FontRenderable::DrawMultiline3D`; it
belongs to the menu boot group. Details: [VENDOR.md](VENDOR.md), "The window and the shape
of the picture". Checks: `scripts/check_picture_shape.py` and
`scripts/check_rsx_res_scale.py`.

### Smooth edges

The game draws its scene with two samples for each pixel, side by side, and joins
them itself (MSAA). `RSX_POST_AA` chooses between that and a filter over the finished
picture (FXAA or SMAA):

| `RSX_POST_AA` | ANTI-ALIASING | Samples of the scene | Filter |
|---|---|---|---|
| `none` | NONE | one | no |
| `0`, or not set | MSAA | two, as the game has it | no |
| `fxaa` | MSAA + FXAA | two | yes |
| `fxaa-only` | FXAA | one | yes |
| `smaa` | MSAA + SMAA | two | yes, SMAA |
| `smaa-only` | SMAA | one | yes, SMAA |

With one sample the targets of the scene have half the width, so the graphics chip has
about half of the pixels to draw. The page starts with NONE; without the page the switch
that is not set keeps the picture of the game. The game draws its HUD after the filter, so
text and dials stay sharp. FXAA costs one short compute pass per frame. SMAA takes three: it
finds the shape of each edge, so it smooths better and leaves more of the picture as it is.
MSAA and the filters work at
each `RSX_RES_SCALE`, and a change in the menu acts at once. Details: [VENDOR.md](VENDOR.md),
"Smooth edges in the finished picture". Checks: `scripts/check_rsx_post_aa.py` and
`scripts/check_rsx_res_scale.py`.

### Start without the launcher

A shortcut can start the program without `scripts/run.py`, for example as a non-Steam game
on a Steam Deck. The program then sets the switches of the runtime whose default is wrong
for this title (`title_defaults` in `src/main.cpp`). Today that is one: `SCREEN_AS_TEX=0`.
With the default of the renderer, `1`, each texture of the size of the display is replaced
by a copy of the last picture. The game plays its intro and the background of its menus as
such textures, so they showed the copy with wrong colours instead of the video. A value
that is set stays. Check: `scripts/check_title_defaults.py`.

### The AI drives your vehicle (test runs)

`python scripts/run.py --ai-drive 1` (`MS_AI_DRIVE=1`) lets the AI of the game
drive the vehicle of the player in each offline race. It is off by default. Use
it for unattended runs: a vehicle that stands at the start line or drifts into a
wall gives a much lower load than one that drives in the pack.

- Start the race through the menus. The AI takes control after GO, not during
  the intro or countdown. Check that the vehicle starts on the grid and
  moves through the pack. A takeover message alone does not prove movement.
- The game has this switch itself: `AIRaceGod::SetAIControlOverPlayerVehicle`
  (`0x14C68C`), which it uses at the finish line. The hook on
  `AIRaceGod::Update` (`0x14ECB4`) in `src/motorstorm/ai_drive.cpp` calls it, and
  calls it again when a reset to the track or a death cam turns the pad on.
- Each such call writes a `[ai-drive]` line to the log.
- The result of the race counts for the profile. Use a separate save folder.
- Runs differ more than runs with a standing vehicle, because each race
  develops in its own way. Compare several runs of each arm.
- The build needs the native frame time, which is on by default.

### Start on a chosen ticket (test runs)

`python scripts/run.py --replay-ticket N` (`MS_REPLAY_TICKET=N`) lets the ticket page of the
festival start on ticket N and opens this ticket with all its races for this run. It is off by
default. Use it for a track that the save does not offer yet: a new save has the tickets 1 to 3 with
the first race of each, and none of these three is on The Mudpool. N is the number that is printed
on the ticket, `#01/21` to `#21/21`:

| N | Ticket | Tracks of its races |
| --- | --- | --- |
| 1 | In At The Deep End | The Grizzly |
| 2 | Plain Dirty | Coyote Rage, Rain God Mesa, The Mudpool |
| 3 | Speed Kills | Coyote Rage, Rockhopper, Coyote Rage, Rain God Mesa |
| 4 | Deliverance | Rain God Mesa, Dust Devil, Rockhopper, The Tenderizer |
| 5 | Juggernaut | Coyote Rage, The Tenderizer |
| 6 | GrindStorm | The Grizzly |
| 7 | Rolling Thunder | Dust Devil, Rockhopper, The Mudpool, The Tenderizer |
| 8 | Down 'n' Dirty | The Mudpool, Sidewinder Gulch |
| 9 | The Blender | Dust Devil, Coyote Rage, Rockhopper |
| 10 | Colossus | Rain God Mesa, The Tenderizer, Sidewinder Gulch, The Grizzly |
| 11 | Tenderloin | Dust Devil, The Mudpool, Rain God Mesa |
| 12 | Four-by-Force | Sidewinder Gulch, Rain God Mesa, The Grizzly, The Mudpool |
| 13 | Rushin' Roulette | Sidewinder Gulch, Rockhopper, Sidewinder Gulch, Dust Devil |
| 14 | Deep In The Hole | The Mudpool, Dust Devil, The Tenderizer, The Grizzly |
| 15 | Rattler | Sidewinder Gulch, The Tenderizer, Coyote Rage, Rockhopper |
| 16 | Cattle Drive | Sidewinder Gulch, Rockhopper, Dust Devil, The Tenderizer |
| 17 | Breakback Mountain | Rain God Mesa, Rockhopper |
| 18 | Stampede | The Grizzly, Sidewinder Gulch, Rain God Mesa, Coyote Rage |
| 19 | Guided Muscle | The Mudpool, The Grizzly |
| 20 | Mud 'n' Mayhem | The Mudpool, Coyote Rage, Sidewinder Gulch |
| 21 | Apocalypse | Dust Devil, The Mudpool, The Tenderizer, The Grizzly |

The open ticket shows its races in this order: upper left, upper right, lower left, lower right.
CROSS opens the ticket with the first race selected. LEFT and RIGHT change the column, UP and DOWN
the row. `Mucked Up` on The Mudpool is `--replay-ticket 2`, then CROSS, DOWN, CROSS on the ticket
page. A ride there without a driver:

```powershell
python scripts/run.py --replay-ticket 2 --ai-drive 1 --menu-replay PRIVATE_PROFILE.json
```

- When the page stands on the ticket, the log names it:
  `[replay-ticket] ticket 7 "Rolling Thunder" chosen, open for this run only`. `launch.json` holds
  `MS_REPLAY_TICKET`. Neither of them names the race that was started: keep a frame for that.
- Only the first visit of the page in a process starts there. After it the player or the replay
  moves as always, and the ticket stays open. With a new save the help card is there again after a
  race, and it leads to ticket 1.
- Nothing else opens. The other tickets and the vehicles are as the save has them. A new save has
  two vehicles of each class, so there is one for each race.
- The save stays as it is. While the festival runs, the game keeps no race result, also not on
  another ticket, and writes no save file. A finished race writes
  `[replay-ticket] the result of this race is not kept`. Settings that are changed after PLAY are not
  saved either. The save at the start of the game, before PLAY, is there as in each run.
- In the other modes and in the public demo the option does nothing. The save works there as always.

A `--menu-replay` profile for ticket 1 needs few changes. A save without a finished race shows the
help card first, as always, and the page then goes from the card to ticket N in place of ticket 1.

- The step on the ticket page: the page shows the art and the points of ticket N. Take a reference
  frame of this ticket, or set the `roi` to the line `TOTAL POINTS`, which is the same on each
  ticket. With that line, give the step a `min_delay_s`: it is there before the ticket has stopped,
  and the page takes no press while the ticket moves.
- One more step for each move to another race on the open ticket.
- After the ticket, only a race on The Grizzly asks for the class of the vehicle. All others go
  to the vehicles of their class at once.

The build needs the menu boot, which is the default. The launcher checks its seven bindings of this
option. `src/motorstorm/replay_ticket.cpp` says what the game does at each of them.
`scripts/check_replay_ticket.py` plays each ticket in an authored festival, with a new save and with
some progress, and compares the tickets and the save file with those before PLAY.

### Steering of the AI by the time of the race

`python scripts/run.py --ai-steer-time 1` (`MS_AI_STEER_TIME=1`, off by default)
uses the last race step for AI steering. The launcher requires a `--frame-time`
build with all three AI steering bindings.

Three numbers of their steering count per call. `FuzzyDriver_GetAction` (`0x72A20`)
steers by the error, by its change since the last call and by the change of that
change. `DRIVER::GetAvoidanceForces` (`0x8265C`) adds the avoidance to the distance to
the line in each call, and `DRIVER::Update` (`0x85EEC`) keeps 0.994 of that distance.
At 60 FPS the drivers steer with half of the damping and dodge twice as fast. The
wrappers in `src/motorstorm/ai_steering.cpp` give the controller the error and the
change of one frame of the console ago, and the two others the time of the last step
of T1.

The game still makes every AI call. Each steering call counts at most one
console frame (1/30 s at normal speed). Shorter steps count in proportion.
Longer steps do not make up the lost time. At a steady 15 FPS with one call
per frame, steering still advances only 15 steps per second.

`scripts/check_ai_steering.py` lets three authored drivers find their line, dodge for a
second and come back at 15, 20, 30, 60, 175 and 1500 FPS and at uneven frame times. At
60 and 175 FPS they stay within 5 cm of the way at 30 FPS. Without the switch they are
up to 1.6 m and 5.9 m away.

### Native frame time

Steps DT4 and DT5 of issue #341 are on by default: `python scripts/project.py
build` binds the frame time natives. `--no-frame-time` builds the base arm
without them. The build sets `PORT_NATIVE_FRAME_TIME=ON` only for the verified
production ELF. It binds three lifted functions through the existing native
binding: `GAMEFLOWMANAGER::onMsgUpdate` (`0x390BD4`),
`ApplicationProcessing` (`0x11238`) and `VideoPlayer::Render` (`0x2644D0`). Build identity records the flag
`frame_time` and the binding manifest.

The two wrappers are handwritten replacement code. They are not bit-identical
to the guest code. The rule for such code is one tracked folder:
`src/motorstorm/`, the folder of the menu boot native. The file is
`src/motorstorm/frame_time.cpp`.

`MS_VIDEO_PACE=1` is the default of that build
(`src/motorstorm/video_pace.cpp`). `VideoPlayer::Render` shows a new picture
of the menu and intro videos at every second call and reads no clock, so their
speed is right at 60 fps only. Without the frame cap the videos run too fast:
87.5 pictures a second at 175 fps. The wrapper sets the byte that
selects a new picture by the clock, 29.97 times a second for each player, the
picture rate of the videos. `0` leaves the byte to the title.
`MS_VIDEO_PACE_LOG=1` prints the calls and the calls with a picture once per
second. The switch does not depend on `MS_FRAME_TIME`.
The PAL intro has 25 pictures a second and is held at 29.97.

`MS_FRAME_TIME=1` is the default of that build. It enables the three changes.
`MS_FRAME_TIME=0` calls only the original function in each wrapper. One
executable then holds both arms of an A/B test.

- Measured game step. Before the original runs, the wrapper sets the step mode
  of the time mode of T1 to 1. `Timer + 0x18` holds the `TimeMode` and
  `TimeMode + 0x1C` holds the step mode, 32 bit. `Timer::Step` (0x673704) then
  gives T1 the time between two calls, not the fixed step of the mode. This is
  DT4 of issue #341 at run time: a PPU tree that was generated before the DT4
  table ([PR #429](https://github.com/robbe1912/motorstorm-mv-recomp/pull/429))
  runs at the true game speed. The wrapper stores the step mode word only when
  it is not 1. It reads no word of the mode when `g_pGlobalVars` is 0 or when
  T1 holds no time mode. It does not change the fixed step count of the mode.
- Race countdown. The countdown runs on measured time. Its target is 3.00 s
  at each frame rate. Before, it compared a frame counter with 180. That gave
  6.00 s at 30 FPS and 4.50 s at 40 FPS.
- UI step. Five 1/60 s words of the TOC hold the UI step for each frame. The
  ticker, the widget clock and the back-button fade read them. The wrapper
  writes `(1/60) x min(frame, 0.05084746) / baseline` to each word before the
  original runs. `frame` is the time between two calls of the host clock.
  `baseline` is the fixed step of the time mode of the main game timer T1, in
  seconds (`Timer + 0x18` holds the `TimeMode`, `TimeMode + 0x00` the step in
  microseconds). The step is 16,666 us with a fixed step count of 1 (the race)
  and 33,333 us with a count of 2 (the vehicle preview) and in the 30 Hz mode
  of `ProgressUpdate`. The clamp is that of `HavokUpdate` (0x4F0C50).
  - At the frame time of the console state the word is the guest constant
    `0x3C888889`.
  - At another frame time a reader adds the word for each frame of `frame`
    seconds. That is `(1/60) / baseline` for each wall second, the rate of
    the console at that baseline.
  - The host clock stays the time source. `SetGamePause` (0x38DD88) pauses
    T1. A step from the delta of T1 is 0 in the pause menu, and the ticker
    stops.
- Wheel blur and spray step. Two 1/30 s words of the TOC hold the time that
  T1 advances in one frame, for the wheel blur angle and for the size of a
  spray plume. The five
  wheel command list callbacks read GOT `0xE8F2B8` with `lfs`:
  `WheelCommandListCallback::RenderPreamble` (`0x6DCA50`), `DefaultCallback`
  (`0x6DD464`), `UnblendedCallback` (`0x6DDAA4`), `BlendedCallback`
  (`0x6DE0E8`) and `UnblendedRenderCommandListCallback` (`0x6DE730`). Each
  computes `field + 0x0C x wheelBlurScale x word`, the blur angle of the wheel
  for one frame. `MotorStormRender::EvaluateWorldTransforms` reads GOT
  `0xE87558` at `0x26DAC0`: `field + 0x568 x (0.01 + field + 0x558 x word)` is
  the size of one spray plume (`SprayInstance + 0x94`). The wrapper writes
  `min(rate x frame, 0.05084746)` in seconds to each word, with the `frame` of
  the UI step and without the baseline. `rate` is the time rate of T1
  (`TimeMode + 0x14`, float; 1.0 is the default). The product is truncated to
  microseconds, as `Timer::Step` does (0x6737FC, `fctidz` at 0x673800).
  A fixed grid (`MS_FIXED_STEP` = `1`, `60` or `240`) writes
  `min(rate x n x step, 0.05084746)`: the time of T1 holds the rate on a
  grid too.
  - At 30 FPS the word is the guest constant `0x3D088889` up to a difference
    of 1e-5.
  - At another frame time each site gets the time of its frame. The angle and
    the size for each second of the game do not change with the frame rate.
  - The word holds the time of T1, not the time of the host. The rate comes
    before the clamp: `Timer::Step` (0x6737FC) applies the rate, and
    `HavokUpdate` (0x4F0C50) stops the result at the clamp. In the death cam
    (time rate 0.2) the blur angle is the game time of the frame: one fifth of
    the angle at the rate 1.0. The ELF uses the constant 1/30 s at the six
    sites, so the console shows the larger angle in the death cam.
- Accelerator ramp. A third 1/30 s word holds the same value as the two words
  above. `evo::gamevehicle::GameVehicleSystem::ApplyInputs` (`0x651A60`) reads
  GOT `0xE8E314` with `lfs` at `0x651ABC`. When the accelerator of the input
  request is above the accelerator of the vehicle, the vehicle gets its value
  plus the word (`fadds` at `0x651AC0`, `stfs` at `0x651AC4`). The call runs
  once per frame (`GameManager::ApplyInputs`) for the player and for each AI
  vehicle. The behaviour at 30 FPS is the reference: the pedal goes from 0 to
  1 in 30 frames, that is 1.0 s. With the constant 1/30 s of the ELF the ramp
  takes 0.67 s at 45 FPS and 0.5 s at 60 FPS. With the frame time in the word
  the ramp takes 1.0 s of game time at each frame rate, plus less than one
  frame.
- Mud and dust on the camera lens. `CameraSplats::Update` (`0x1E1B28`) makes
  them older by one step per call, and `MotorStormRender::viewRenderWorld` calls
  it once per frame. A spot of dust lives 150 calls, the amount of mud falls by
  0.007 per call, and the picture of the mud runs and fades once per call. The
  wrapper in `src/motorstorm/screen_mud.cpp` calls the original 30 times per
  second, the rate of the console, on the real-time timer T3
  (`GlobalVars + 0x98`). A frame of 1/30 s or more calls it each time, so
  nothing changes at 30 FPS. In the frames between two calls the pictures of the
  mud stay. The spots of dust are drawn again, as old as they are: the game
  paints them on the small picture of the particles, which each frame draws anew,
  so they would flicker. A camera cut calls the function at once: that call empties the
  lens. `MS_SCREEN_MUD=0` (launcher `--screen-mud 0`) and `MS_FRAME_TIME=0` call
  it in each frame. `MS_SCREEN_MUD_LOG=1` prints `[screen-mud] steps=<n> ms=<n>`
  once per second of that timer while the race draws: the steps of the lens in
  that second and its length in milliseconds. The steps are 30 at each frame
  rate. With the wrapper off they are the frames.
  - Measured in races on The Mudpool, from the full amount of mud (0.91) to
    none: 1.00 s (132 frames) without the wrapper, 4.33 s and 4.34 s (563 and
    560 frames) with it, and 4.38 s (130 frames) in a race at 30 FPS.
  - The dust and mud in the air need no change. `ParticleSystem` works with the
    time step of T1. At 30 and at about 150 FPS the oldest dust at the start on
    Grizzly was 5.6 s old, with about the same number of particles.
- Parts that count their calls. Some functions of the game use the number of
  their calls as time. `src/motorstorm/console_frames.cpp` gives each object 30
  counted calls per second on T3, with the rules of the lens above. In between
  the function does not run, or it runs and its counter goes back:

  | Function | What it counts | Between two counted calls |
  |---|---|---|
  | `VehicleComponent::AmbientSplat` (`0x320780`) | One new spot of mud on a vehicle per call | Does not run |
  | `VehicleMud::Render` (`0x6E3474`) | Draws the new mud and dents of a vehicle on the six sides of its mud map. In every 32nd frame it takes some mud off. | Does not run. The vehicles take turns. The counted calls take the place of the frames, so all vehicles lose mud at the same rate at a steady 60 or 120 FPS too. |
  | `VehicleComponent::onMsgUpdate` (`0x3373CC`) | The strong start of a boost lasts 30 calls. The blur of a boost comes and goes by a fixed amount per call. | Runs. Counter and blur stay. |
  | `GagActionDamage::Update` (`0x198A90`) | One hit on an AI vehicle per call | Does not run |
  | `GameVehicleSystem::LogicUpdate` (`0x651E04`) | The length of a constraint between two vehicles | Does not run |
  | `VehicleComponent::onMsgGetGhostedFlash` (`0x321438`) | The blinking of a vehicle after a reset | Same answer |
  | `OsdSystemComponent::UpdateTemperatureGauge` (`0x4BFA60`) | The shake of the boost gauge | Same place |
  | `OsdSystemComponent::DisplayBloomFlash` (`0x4BFCB8`) | A flash of 16 calls | Same step |
  | `GagActionOnStartLine::revEngine` (`0x1AF474`) | The recorded pedal of the AI at the start line | Same value |
  | `GagActionOnStartLine::Update` (`0x1AF7CC`), `GagActionLockWheels::Update` (`0x1A83F0`), `GagActionIndecision::UpdateTime` (`0x1A6B50`) | The length of the action | Counter stays |
  | `GagActionStayInverted::Update` (`0x1D13C8`) | More than 120 calls on the roof | Counter stays |
  | `OsdSystemComponent::ShowRacePosition` (`0x4C5790`, `0x4C5F54`) | The place on the screen changes no sooner than 30 calls after its last change | Counter stays |
  | `OsdSystemComponent::onMsgPostScriptEvent` (`0x4D32DC`) | The menu after a race goes away after 150 calls without a button | Counter stays. A button counts at once. |
  | `VehicleComponent::BulbState` (`0x325358`) | The brake lights of the other vehicles go on after 4 calls and off after 7 | Counter stays |
  | `ExhaustFlame::Process` (`0x317BCC`) | A new random length of the flame of a boost per call | Same length |
  | `AIRaceGod::FadeoutBoostExention` (`0x14DAE8`) | 0.05 off the volume of the sounds of a long boost per call | Does not run |

- Numbers per frame. Other functions move a value by a fixed amount or by a fixed
  part of the way in each call. `src/motorstorm/console_rates.cpp` gives them the
  number for the time of the frame, on T3: an amount becomes amount x f, a part
  becomes 1 - (1 - part)^f, with f = the frame in frames of 1/30 s, at most 1.

  | Function | Number per call | At 150 FPS without the wrapper |
  |---|---|---|
  | `OsdSystemEntity::Update` (`0x4C1D50`), `GuiSystemComponent::UpdateAnims` (`0x4875F0`) | In a race the HUD animations go on by 1/60 s, the step of the time mode at `g_pConfig` + 8 | A digit of the countdown shows for 0.2 s, not 1 s; FINAL LAP for 0.8 s, not 4 s, and it pulses ten times per second, not twice |
  | `CameraSystem::PivotCamera` (`0x1F1A30`) | 0.2 of the way of the look to the side (right stick) | 0.07 s, not 0.34 s |
  | `ToneMapSetup::PassSetup` (`0x7400B0`) | A part of the way of the exposure, 0.2 on most tracks | 0.07 s, not 0.34 s |
  | `CameraSystem::UpdateVehicleViewerCamera` (`0x20447C`) | 0.1, 0.05 and 0.01 of the way | Five times as fast |
  | `Character::UpdateDrivingState` (`0x2328EC`) | The hold of a rider rises by 10 in the air and falls by 20 on the ground | A rider falls more easily after a long jump |
  | `VehicleComponent::UpdateContinualEffects` (`0x32BA58`) | The wind on a loose part: a push of 0.1 x speed | Five times the drag, also for the vehicle. In a pause the pushes added up: none there now above 30 FPS. |
  | `MotorStormRender::audioUpdate` (`0x271168`) | The engine comes back after a boost by 0.0125, the wheels of others fade by 0.1 | 0.4 s, not 2 s |
  | `VehicleSoundParams::Evaluate` (`0x8B4318`) | The engine of a bike in the air loses 0.005 | 1.3 s, not 6.7 s |

  The hold of a rider is part of the game simulation, not only of the picture: it decides when a
  rider falls off. Without the switch it changes half as fast at 15 FPS and twice as fast at 60 FPS.
  With it the hold has the pace of the console at each rate, so away from 30 FPS a rider falls at
  other moments than without it. At 30 FPS both are equal.

  The explosion of a vehicle is the other way round. Its four effects make rate x
  step particles in one frame, so at 150 FPS a fifth of them came out.
  `ParticleEffects::Imp::Generate` (`0x3EE708`) marks the four, and
  `ParticleSystem::Source` (`0x70EB78`) gets their rate / f. The particles of a
  frame have the step of the frame before, so f is that of the frame before.
  In the menus T1 has the time mode at `g_pConfig` + 8. When it measures its time,
  the animations get the measured step there.
  `python scripts/check_console_rates.py` checks all of these.

  `MS_CONSOLE_FRAMES=0` (launcher `--console-frames 0`) and `MS_FRAME_TIME=0`
  leave both groups as in the game. `MS_CONSOLE_FRAMES_LOG=1` writes two lines every
  10 seconds: `[pace]` with the counted calls and all calls of each part, and
  `[rates]` with the calls that got other numbers and all calls of each function.
  At 30 FPS all calls count, and no call gets other numbers.
  `python scripts/check_console_frames.py` checks how long each part lasts at
  seven frame rates.

The A/B measurement is pending. This section states no gain. The lines
`[dt5] countdown start` and `[dt5] countdown end` in the run log hold the
measured countdown.

`MS_FRAME_TIME_LOG=1` prints one line for each second on the thread of
`ApplicationProcessing`:
`[dt5] t1 wall_us=<W> t1_us=<S> frames=<N> steps=<K> dropped_us=<D> pace_us=<P> substep_k=<n> tid=<id>`.
`W` is the wall time of the second in microseconds. `S` is the sum of the steps
of the main game timer T1 in the same time. `N` is the number of calls. `K`,
`D` and `P` belong to the fixed step. `n` is the multiplier of the vehicle
sub-steps that the wrapper stores, or `-`. `id` is the last field: the
identifier of the host thread. Windows gives the thread identifier of the
system. The other systems give the hash of the thread. The line gives the
rate of the game clock against the wall clock without the PPU write watch. The
log also runs with `MS_FRAME_TIME=0`. It reads guest memory and writes none.

`MS_FIXED_STEP=0` is the default when `MS_FRAME_TIME=1`. It uses the measured
step of DT4/DT5/DT6 without a wait. At 40 to 50 FPS this avoids the 1-to-2 step
oscillation (16.7 ms alternating with 33.3 ms per frame) that caused vertical
vehicle and camera jitter under the accumulator mode.
`MS_FIXED_STEP=1` opts in to the fixed 1/60 s microsecond accumulator on the
host clock: it advances the main timer T1 and the eight time words by `n` fixed
steps of 16,667 us (`n = round(acc / 16667)`, clamped to 1..4) with the time
rate of T1. A stall above 4 steps drops the rest. A pause (`SetGamePause`
0x38DD88, `Timer + 0x1C`) resets the accumulator. Frame pacing: a frame with
one step waits at its end until the frame has lasted one step of wall time. A
frame with two or more steps keeps a rest of less than half a step for the
next frame and does not wait. The `[dt5] t1` log line holds the count of the
steps in `steps=<K>`, the dropped time in `dropped_us=<D>` and the wait time of
the pacing in `pace_us=<P>`.

`MS_FIXED_STEP` has these values:

| Value | Grid | Step | Cap | Frame pacing |
|---|---|---|---|---|
| `0` or unset | None: the measured step. With `MS_DYNAMIC_FPS=1` and the value unset, the preset selects the 240 Hz grid. | Measured frame time | None | No |
| `1` or `60` | 60 Hz | 16,667 us | 4 steps | Yes, on a 1-step frame |
| `240` | 240 Hz | 4,167 us | 12 steps | No |

Another value turns the fixed step off and prints one line:
`[dt5] MS_FIXED_STEP=<value> is not 0, 1, 60 or 240: the fixed step is off`.
On the 240 Hz grid a frame of `n` steps advances T1 and the eight time words by
`n x 4,167 us`. The accumulator carries the remainder to the next frame. A
remainder above 12 steps is dropped once and counted in `dropped_us`. A pause
resets the accumulator. A switch becomes a default only after the visual check
of the owner. `docs/research/FRAME_RATE.md` states the reason for the 240 Hz
grid.

The goal of `MS_VEHICLE_SUBSTEPS` is the count of the vehicle sub-steps of the
console at each frame rate. The default is off. The mode is experimental (see
`MS_DYNAMIC_FPS` below for the measured result).

| Value | Result |
|---|---|
| `0` or unset | Off. The wrapper does not write the word. With `MS_DYNAMIC_FPS=1` and the value unset, the preset turns mode `8` on. |
| `8` | On for a step of T1 from 14 ms to 28 ms. At each frame the wrapper stores one word at guest address `0xE915B8`. |
| `all` | On for each step of T1 up to the cap of the game (33.389 ms). Use it with `MS_STEP_SMOOTH=1`. |

Another value stops the run with `MS_VEHICLE_SUBSTEPS must be 0, 8 or all`. The
launcher flag is `--vehicle-substeps 8` or `--vehicle-substeps all`.
`launch.json` records the value in `environment`.

The count sets the share of the forces that a vehicle gets. The part of a half
step that adds the forces to the body runs `count - 1` times with the time
`half / count`: the body gets `(count - 1) / count` of the forces of the wheels. That is 7/8 at the console step, 3/4 at 60 FPS and 1/2 at 175 FPS. At
about 120 FPS the count changes between 2 and 3 from frame to frame, and the
share between 1/2 and 2/3. With `all` the share is 7/8 at each frame rate. A
measurement of a parked bike is in `docs/research/VEHICLE_STEP_RATE.md`.

`applyActionPreUpdate` reads the word and computes
`count = ceil(half x 479.2)`, with `half` = the step of T1 / 2. The count is 8
at the console step of 33.333 ms and 4 at a step of 16.667 ms. With the switch
on and a step of T1 from 14 ms to 28 ms, the wrapper stores
`7.5 / (0.5 x T1 step)`: the multiplier that gives the count 8 with that step.
The count is 8 only when `applyActionPreUpdate` reads the step of T1 and the
multiplier of the same frame. Outside that window the wrapper stores the
constant of the ELF (479.2). The value `all` has the same multiplier and no
lower limit. At a time rate below 1.0 (the death cam slow
motion) the step of T1 is shorter than the frame time of the host.

With `MS_FRAME_TIME_LOG=1` the `[dt5] t1` line holds `substep_k=<n>` when the
wrapper stores the forced multiplier, for example `substep_k=900` at 60 FPS.
The field is `substep_k=-` when the switch is off or the wrapper stores the
constant of the ELF. The last field `tid=<id>` is the identifier of the host
thread. It tells the line of the frame thread from the line of another thread.

`MS_DYNAMIC_FPS` is a preset for dynamic-FPS vehicle sub-steps. The default is
off (`0` or unset). With `MS_DYNAMIC_FPS=1` (launcher `--dynamic-fps 1`), the
wrapper selects the 240 Hz grid (`MS_FIXED_STEP=240`), vehicle sub-step mode
`8` (`MS_VEHICLE_SUBSTEPS=8`) and vehicle sub-step uncap
(`MS_VEHICLE_SUBSTEP_UNCAP=1`). An explicit `MS_FIXED_STEP`,
`MS_VEHICLE_SUBSTEPS` or `MS_VEHICLE_SUBSTEP_UNCAP` (including an explicit `0`
on the launcher) keeps priority over the preset. The launcher has no flag for
`MS_FIXED_STEP`. With `--dynamic-fps 1` it exits before the launch when the
environment holds `MS_FIXED_STEP`. The message names the variable and the
preset. Mode `8` is part of the preset and is experimental. On the 240 Hz grid,
a frame of 4, 5 or 6 steps (16.668 ms, 20.835 ms and 25.002 ms) lies in the
window of mode `8`. The measured step at the 60 FPS limit runs 5 to 8 iterations
per half step, so the preset does not double the iteration count of the vehicle
step. No run counts the calls of `Wheel::calculateForce`. The 240 Hz grid caps
each frame at 12 steps (50.004 ms) and loses wall time under a sustained frame
time above 50 ms. Another value stops the run with
`MS_DYNAMIC_FPS must be 0 or 1`.

Mode `8` is experimental: a run shows that the count is not fixed at 8 and that
the frame time is higher. Runs `ph31` and `ph32` (preset, 60 FPS limit,
2026-12-13) hold 34 to 56 FPS. In these runs 48.3 % and 51.7 % of the half steps
with a step of T1 in the window run 8 iterations. The other half steps run 6 or
10 iterations. The unit changes between 1.04 ms and 1.39 ms. The p50 of the last
1800 frames of the preset arm is `+3.01 ms` and `+1.64 ms` higher than the p50
of the measured arm at the same limit (two runs per arm). The wrapper writes the
multiplier and the step of T1 of one frame together. `[INFERENCE]` The cause is
that the thread of `HavokUpdate` is not the frame thread: `HavokUpdate` reads
the step of T1 at its start and the multiplier later, so the two values come
from two frames. The `tid` field of the `[dt5]` and `[vstep]` lines names the
threads of a run. See `docs/research/FRAME_RATE.md`.

`MS_VEHICLE_SUBSTEP_UNCAP` removes the 8-sub-step cap below 30 FPS. The default
is off (`0` or unset, or `1` when `MS_DYNAMIC_FPS=1` and unset). With
`MS_VEHICLE_SUBSTEP_UNCAP=1` (launcher `--vehicle-substep-uncap 1`), the
wrapper stores `+inf` (`0x7F800000`) in GOT `0xE915B0` once on the first step
of T1. The Havok clamp (`0.050847456 s`, bits `0x3D50456C`) stays unchanged and
bounds the count at 13. Another value stops the run with
`MS_VEHICLE_SUBSTEP_UNCAP must be 0 or 1`. `launch.json` records each exported
switch in `environment`. Runs `ph11`, `ph12`, `ph31` and `ph32` use
`--dynamic-fps 1` (2026-12-13). The fixture modes `dynamic-fps`,
`dynamic-fps-fixed-60`, `substeps-off` and `substep-uncap-off` of
`python scripts/check_frame_time.py` check the handling of the two levers. The
240 Hz grid becomes a default only after the visual check of the owner.

### One physics step per frame of any length

The game makes one Havok step per frame, and the step has the length of the frame
before. Some code of the game assumes that a frame is 1/30 s, or that two frames
in a row have the same length. Ten switches correct that code. **`MS_SHORT_STEPS=1`
turns on eight of them**; a switch with a value of its own keeps that value. The
other two, `MS_BIKE_FILTER_TIME` and `MS_VEHICLE_GRAVITY_TIME`, and
`MS_VEHICLE_SUBSTEPS=all` (above) change the forces on a vehicle at each rate but
30 frames per second, so the set leaves them off. Each switch is off by default (`0` or unset), takes `0` or `1`, and has no
effect on the physics rate:

| Switch | What it does |
|---|---|
| `MS_STEP_SMOOTH=1` | T1 gets an even step: the mean frame time plus 5 % of the distance to the wall clock, at most 15 % of the mean. The game keeps the time of the wall clock. `MS_FIXED_STEP` and `MS_DYNAMIC_FPS=1` have priority. |
| `MS_RIDER_NEXT_STEP=1` | `Character::ApplyRagdoll` `0x237FC4` gives the rider's body the velocity that reaches the seat in the *next* Havok step, which is the step that applies it. The game uses the step of this frame. It needs a step that is known before the frame: `MS_STEP_SMOOTH=1`, `MS_FIXED_STEP` or `MS_DYNAMIC_FPS=1`. |
| `MS_RIDER_FALL_TIME=1` | `RagDollController::ShouldRagdollDie` `0x240584` compares the mean velocity of the rider's chest over the last 1/30 s with that of the 1/30 s before. The game compares the velocity commands of two calls and multiplies by the constant 30, which is right only at 30 frames per second. |
| `MS_RIDER_LEAN_TIME=1` | `Character::UpdateSteerWeights` `0x232BDC` moves the lean of the rider by the time of the frame. The game moves it by 5 % (6.5 %) of the way per frame, so at 175 frames per second riders throw their bodies from side to side almost six times faster, and that jolts them off. |
| `MS_BIKE_FILTER_TIME=1` | Two filters of a bike keep the speed of the console: the steer (`Steering::setBikeSteering` `0x653AA8`, 0.9 / 0.1 per half step) and the weight shift of the rider (`Weightshift::CalculateNewCMPos` `0x656C00`, 0.8 / 0.2 per half step). The game has no time in them, so at 175 frames per second they run almost six times faster. |
| `MS_CAMERA_SHAKE_TIME=1` | `CameraShake::Update` `0x1DDF7C` moves its phases, its strength and its decay by the step of T1. The game moves them by a fixed amount per frame. |
| `MS_VEHICLE_GRAVITY_TIME=1` | The wheels see the vertical speed of the console (`GameVehicleAction::applyActionPhase3` `0x65495C` and `applyActionPhase7` `0x656ACC`). Havok adds the gravity of the whole step after the vehicle code, so inside a step a vehicle at rest seems to move up, and its dampers pull it down: 0.16 m/s at 30 frames per second and almost nothing at 175, where a parked bike stands 4.6 cm higher. Use it with `MS_VEHICLE_SUBSTEPS=all`. Not a part of `MS_SHORT_STEPS=1`, and not for a mode with a fixed number of ticks per frame. |
| `MS_AI_TICK=1` | The AI drivers think once per 1/30 s of the race, as on the console: `AIRACEMANAGER::PreUpdate` `0x157C8C` and `Update` `0x15CDDC` rest in the frames between. Each vehicle keeps its inputs, and `Time::GetSeconds` `0x67173C` gives the AI the time since its last run. A press of SELECT (the reset to the track, one frame long) waits for the next run. Much of that code has no time in it: at 175 frames per second the drivers steer with a sixth of the damping (`FuzzyDriver_GetAction` `0x72A20`) and dodge six times faster (`DRIVER::GetAvoidanceForces` `0x8265C`). |
| `MS_CAMERA_FOLLOW_TIME=1` | The race camera follows by the time of the frame. `UpdateFinalChaseCamera` `0x20AD84` moves its two springs by 1/60 s in each call and has no time input, but the vehicle moves by the time of the frame: with uneven frames the distance to it jumps, and at 120 frames per second the springs run four times too fast. The way in and out after a collision of the camera (0.1 m and 1 m per call), the filter of the speed and the camera of a crash (0.2 and 0.1 per call) are corrected too. In a pause, where T1 stands still, the camera moves by real time. The view from a bike or an ATV moves the eye forward by 0.43 x its way per call, 0.43 m at 30 m/s on the console and 0.09 m at 150 frames per second: the offset gets the way per 1/30 s. The wrappers of `UpdateCameraVehicle` `0x216F1C` and `UpdateFixedCamera` `0x20E808` write the numbers for the time of the frame and put the old ones back. A frame longer than 1/30 s gets the numbers of the game: with a longer step the first spring swings up by itself. |
| `MS_CAMERA_PATH_TIME=1` | A camera on a path (the flight over the track before a race) keeps the speed of the console. `CameraSystem::Update` `0x217168` adds 1 to the place on the path in each call: 30 places per second on the console, 150 at 150 frames per second. The wrapper of `hkCamLocator::GetLocationAndOrientation` `0x202404` puts back the place for the step of this frame, the same even step that moves the vehicles. While the race stands still, the time that has passed counts. The game blends between two places. No step is longer than the 1 of the game. |

`MS_VEHICLE_SUBSTEPS=all` (above) and `MS_VEHICLE_GRAVITY_TIME=1` belong together:
with both the vehicles get the forces of the console at each frame rate. They are
for one step per displayed frame, for example without a limit of the frame rate.

In the slow motion of a crash a frame of the console holds less time of the race
(the time rate of T1). The switches count such frames there, as the console does.

The switches are for frames that are shorter than those of the console. With fewer
than 30 frames per second they have limits:

- `MS_AI_TICK=1` runs the AI at most once per frame, so it thinks as often as there
  are frames, as in the game.
- `MS_CAMERA_FOLLOW_TIME=1` gives the camera at most one frame of the console per
  call, so it follows as slowly as in the game.
- `HavokUpdate` cuts a step at 50.8 ms. Below 20 frames per second the race runs
  slower than the wall clock, at 15 frames per second with 76 % of its speed. The
  physics of the console needs two steps per frame there (#535).

`MS_RIDER_FALL_LOG=1` prints one `[fall]` line per rider and second, and one per
fall: `change` is the velocity change per second of the fall test, `most` the
largest since the line before, `limit` the limit of the game and `away` the
distance of the pelvis from the seat in metres (the limit is 1.06 m). With
steps of 1/30 s the filters and the fall test give the bytes of the game.
`python scripts/check_short_steps.py` checks the switches at five frame rates.
The code is in `src/motorstorm/short_steps.cpp` and `src/motorstorm/step_smooth.h`.
The lean, the shake, the camera of the race and the camera on a path are in
`src/motorstorm/rider_lean.cpp`, `camera_shake.cpp`, `camera_follow.cpp` and
`camera_path.cpp`. Each of the four files has its own check. The four read the set
through `race_clock::correction` in `src/motorstorm/race_clock.h`.

`python scripts/check_frame_time.py` checks the step mode of T1, the countdown,
the five words, the three 1/30 s words, the accelerator ramp, the UI step rule
with forced frame times at both baselines, the base arm, the T1 log, the
fixed step with its frame pacing and the vehicle sub-step word with its log
line. Mutants of each rule must fail. The command
with `--elf <debug ELF>` also decodes the twelve sites of the 1/30 s and 1/60 s
constants and runs a bounded TOC-relative reader scan for the eight words, GOT
`0xE915B8`, and GOT `0xE915B0`. The scan checks direct D/DS accesses through
`r2`, rejects unmodeled `r2` reads and writes (allowing only verified `._start`
`e_entry` descriptor initialization with no direct branch or fallthrough into it,
verified linker TOC-switch stubs `std r2, 0x28(r1); addis; addi; b dst` outside
all function spans and `.opd` entries whose only entries are caller-TOC-matched
`bl` calls followed by `ld r2, 0x28(r1)` with no fallthrough except verified
noreturn C++ unwind epilogues, ELFv1 ABI `ld r2, 0x28(r1)` restores that follow
`bctrl`, a verified stub `bl`, or a `.sceStub.text` `bl` with no direct branch
into the restore and no non-`r2` store to `[r1+0x28, r1+0x30)` in the function,
the three save-slot rules of a per-function dataflow (each restore loads the
TOC of the function entry: a `std r2, 0x28(r1)` of that TOC dominates the
restore on every path and `r1` did not change since; each D/DS/`stmw` or X-form
store through `r1` that can overlap `[r1+0x28, r1+0x30)` lies in a frame of the
function where `r1` stays strictly below its entry value so the store ends at
or below `entry+0x28`, except in the glues of the verified stubs and in
`.sceStub.text`; each `bl` to a TOC-switch glue runs with `r1 <= entry-8`),
ELFv1 indirect-call
`lwz r2, 4(rX)` descriptor loads that reach `bctrl; ld r2, 0x28(r1)` (or
`bctr` in `.sceStub.text`) without a branch or `r2` use in between, and `ld r2`
in `.longjmp`/`._Unwind_*`), rejects falling instructions at the end of a
`SHF_EXECINSTR` section, conflicting `.opd` descriptors, `.opd` entries inside
`.sceStub.text`, `.opd` entries inside the TOC init of `._start`, unsized
`.opd` entries whose TOC disagrees with or falls
outside their owner region (while seeding valid unsized `.opd` entries into the
save-slot dataflows), direct `r2` accesses or roots past the owner function
extent, cross-TOC direct branches, and cross-TOC function fallthroughs outside
verified stubs (the word before a function of the other TOC decides, in the
sized span of the previous function or in the gap after it), and rejects paired
or reserved forms and update forms on `r2`.
For every function that creates a
non-`r2` TOC-relative root (`addi`, `addic`, `addic.`, `addis`, `mr`, or `mr.`),
it runs a forward CFG dataflow pass across the whole function with no distance
window, propagating arithmetic and update-form base updates and killing a
register only on an unconditional GPR overwrite whose inputs hold no kept
address. The gate fails for any target word (including `0xE915B8` and
`0xE915B0`) if the pass reports an unfollowed use, an implicit string store
(`stswi`/`stswx`) or `sc` escape, a store/call (including `r1`/`r13`)/return/
tail-branch/`bctr`/fallthrough escape, an unmodeled `r2` write, value-set
overflow, or budget exhaustion. It also verifies `SHF_WRITE` on `0xE915B8`,
`0xE915B0`, and `0xE915B4`, and verifies that no function symbol and no direct
branch enters the non-`SHF_EXECINSTR` sections inside executable `PT_LOAD`
segments. Stated limits (not an unconditional sole-reader proof): pointers
loaded from memory or built from absolute constants, indirect calls or branches
into non-`SHF_EXECINSTR` sections or across unmodeled TOC values, C++ exception
unwinder edges (`.gcc_except_table` landing pads and noreturn unwind calls
`._Unwind_Resume`, `.__cxa_rethrow`, `.__cxa_call_unexpected`), runtime code
patching, and opcode-4 vector instructions.
Three limits belong to the save-slot rules. First, the dataflow does not
resolve the targets of an indirect branch (`bctr`, `bclr`): for the restore
rule and constant-index pass, a landing at an instruction that a direct path
reaches is not modeled; for the store and call rules, each instruction behind
the frame push takes the state of each indirect branch. Second, stores through
`r1` outside `[r1+0x28, r1+0x30)` (including dynamic-index X-form stores in
framed functions without `ld r2, 0x28(r1)`) are not bounded against the caller
frame above. Third, a dynamic stack allocation with a 64-bit size keeps the
unknown offset of `r1`: `stdux rS, r1, rX` with the size from a function
argument or from the result of a call, then `mr r1, rX` from the saved frame
pointer. This holds for 24 stores and calls in 6 functions:
`EvoLabelTag::DrawText`, `SendDListRequest_`, `UpdateDList_`,
`sendException`, `sendResult`, and `FlushField_`. `DYNAMIC_STACK_LIMIT` of the
script lists the sites. The command fails when the sites of the ELF and the
table differ. The command prints the count with `LIMIT:`.
Two rules of the dataflow keep a constant index sound. Each branch with the
link bit of the opcodes 16, 18 and 19 is a call: the dataflow makes the
volatile registers unknown after it. A branch that decrements CTR makes the CTR
constant unknown. These branches are the forms of opcode 16 and `bclr` or
`bcctr` of opcode 19 with `BO` bit 2 clear. An `.opd` entry in the three words
after the entry of `._start` gets the issue `.opd entry inside _start TOC
init`. Self-tests hold each rule with a rejected word sequence.

The death cam sets the time rate of TimeMode A to 0.2 for its slow motion
(`GagActionDeathCam::Update`, store 0x19A75C). The destructor of the action sets
the rate back to 1.0 (0x19ADE4). `Timer::Step` multiplies the measured time of
T1 by that rate (0x6737FC). One death cam holds the rate for about 16 s of wall
time: 0.5 s of ramp, 15 s of hold and 1 s of fade.

`MS_DEATH_CAM_SLOWMO=0` keeps TimeMode A at the time rate 1.0. Before the
original of each frame, the wrapper stores 1.0 to the rate (`TimeMode + 0x14`)
when the rate is below 1.0. It stores no other field. The game sets the rate
inside the frame. Thus the ramp and the first frame of each hold keep their
slow rate. The default (unset or `1`) changes nothing.
On a fixed grid (`MS_FIXED_STEP` = `1`, `60` or `240`) the wrapper sets the
step mode of T1 to the fixed step for the frame and writes the time of the
frame to `TimeMode + 0x00`. `Timer::Step` then copies that step (`0x673778`).
The time of the frame holds the time rate: `float(rate) x float(n x step)`,
truncated to microseconds. This is the form of `TimeMode::updateValues`
(`0x672CC8`) for the fixed step of the mode. `SetTimeRate` (`0x672E68`) calls
that update. Thus the death cam slow motion acts on a fixed grid: the step of
T1 and the three 1/30 s words hold `rate x n x step`. `MS_DEATH_CAM_SLOWMO=0`
acts there in the same way as on the measured step: the wrapper stores the
full rate before the original, and the step of T1 uses that rate.
`MS_DEATH_CAM_LOG=1` prints its line on each path; on a fixed grid its
`stepmode` is `0`.

The ramp calls `SetTimeRate` inside each frame of its 0.5 s, and
`updateValues` then writes `rate x 1/60 s` over the step of the wrapper. T1
stepped by 1/60 s per frame there, whatever the frame held: up to three times
too fast at 175 frames per second. `src/motorstorm/chosen_step.cpp` runs after
`updateValues` and writes `rate x` the step that the wrapper chose on a fixed
grid. The measured step stays.
`python scripts/check_chosen_step.py` checks it.

`MS_DEATH_CAM_LOG=1` prints one line for each second on the thread of
`ApplicationProcessing`:
`[dc] wall_us=<W> t1_us=<S> frames=<N> t1_step_us min=<A> avg=<B> max=<C> rate=<R> stepmode=<M> cam=0x<X> state=<T> state_us=<U>`.
- `W`, `S` and `N` are the values of the `[dt5] t1` line.
- `A`, `B` and `C` are the smallest, the mean and the largest step of T1 in the
  second, in microseconds.
- `R` is the time rate of TimeMode A after the second. `M` is its step mode.
- `X` is the death cam action of `AIRaceGod` (`+0x124`). It is `0x00000000`
  without an action. Then `T` is `-1` and `U` is `0`.
- `T` is the state of the action: 0 start, 1 wait, 2 slow down, 3 hold, 5 fade.
- `U` is the real time of T3 since the start of that state, in microseconds.

The log reads guest memory and writes none.

`python scripts/check_death_cam.py` checks both switches: the default arm, the
store rule of the full rate, the log lines with and without an action, and the
switch values. Mutants of each rule must fail.

### Camera shake by the time of the race

`python scripts/run.py --camera-shake-time 1` (`MS_CAMERA_SHAKE_TIME=1`, off by
default) lets the camera shake at the speed of the console at each frame rate.
The launcher requires a matching `--frame-time` build with the camera shake binding.
`MS_SHORT_STEPS=1` turns the shake on too when `MS_CAMERA_SHAKE_TIME` is not set.

`CameraShake::Update` (`0x1DDF7C`) runs once per frame and has no time in it. Each
call moves four phases by a fixed angle, takes 0.3 of the way from the strength to
the impact, and lets the impact and the daze of a crash decay. At 60 FPS the camera
shakes twice as fast as at 30 FPS, and for half as long. The wrapper in
`src/motorstorm/camera_shake.cpp` gives each number the change that the last step
of T1 holds, in frames of the console. In the slow motion of a crash a frame of the
console holds less time of the race, and the shake goes on per frame, as on the
console. The picture shows the last sample of the step. A pause keeps the last
picture and all shake values. A camera without a vehicle keeps all its numbers.
The camera only draws. No force or race result depends on it.

Two rules apply when race time advances:

- If the step differs from one console frame by less than 0.001 frame, the
  original runs without changes. This includes a normal step at 30 FPS.
- Other steps remove their share of the daze. T1 counts whole microseconds of
  race time. If less than one T1 microsecond of daze remains, the daze ends.

For example, at one fifth speed, a single 6,665 microsecond step counts as one
frame. Two steps of 3,333 and 3,332 microseconds do not round to a full frame.
For a daze that lasts one frame, these two steps leave some daze.

`scripts/check_camera_shake.py` compares 0.4 s of a crash with 12 frames of the
console at 15, 20, 30, 60 and 175 FPS and at uneven frame times. A stall counts as
three frames. It also compares one call that holds three frames of the console,
and two half steps, with three calls and one call of the game on a second object:
the picture, the four phases, the strength, the impact and the daze must agree.

### Havok worker threads

The game starts two PPU threads for the Havok step. Each thread name is
`ppu:Havok PPU Thread`. `HavokSystem::NUM_PPU_THREADS` (`0x10066030`) holds the
count. `hkMultithreadingUtil::initMultithreading` (`0xA01220`) starts the threads
and clamps the count to 6. An opt-in switch raises the count.

Build with `python scripts/project.py build --havok-threads`. This binds the
lifted function `func_00A01220` to `src/motorstorm/havok_threads.cpp`. Then start
with `--havok-threads N`, where `N` is 1 to 6. `--havok-threads 0` is the default
and keeps the game count. The launcher sets `MS_HAVOK_THREADS=N` and records it
in `launch.json`. A count above 0 needs a build with the identity flag
`havok_threads`. Without that build, the launcher stops and starts no process.

The hook writes one line to `native.err` at boot, before the first race frame:
`[HAVOK_THREADS] game=<n> set=<n> workers=<n>`. `game` is the count of the game.
`set` is the request. `workers` is the count that the guest started. Each worker
takes 1,500,016 bytes from the Havok heap of 17,039,360 bytes. Two workers take
17.6 % of the heap. Four workers take 35.2 %.

Measured result (exe `8856e66571f07c3e`, diagnostic arms): keep the game count
of two workers.

- Three workers (`--havok-threads 3`, run `20261124T050935`): the race loads.
  The game stops presenting frames after about 170 s. At 340 s the three Havok
  threads and five `spu_async` threads each use 99 % of one core, and the main
  thread is idle. The cause is not known.
  A second run with three workers (exe `62fadf7802bd24e4`, run `20261124T103056`)
  did not stop in 352 s. The three Havok threads used 30 to 35 ms of CPU per
  frame each, against 22 to 25 ms for two workers. The frame did not get
  faster: 134 ms in a diagnostic run, against 108 ms with two workers (run
  `20261124T095418`). Three workers give no gain, and the stop is not regular.
- Four workers (`--havok-threads 4`, run `20261124T050653`): the game stops at
  race load after 70 s with `MsHavokAllocator out of memory trying to
  allocate 8320 bytes`, then `sys_process_exit(code=0)`.

The hook does not change the step order, the substeps, or the stack size of a
thread (256 KiB). `python scripts/check_havok_threads.py` checks the launcher
lines, the registration, the hook and the lifted body.

### Order of the Havok islands

`MS_HAVOK_LARGE_FIRST=1` sends the first job of an island to the back of the queue
if an earlier island in the step has more constraints. This does not guarantee start order.
`[havok-queue]` logs the first job sent to the back and each 1024th such job.
It is off by default and has no launcher flag; set it in the environment. Each build with the
[native frame time](#native-frame-time) has it. See
[the measured result](research/HAVOK_STEP.md#7-order-of-the-islands-ms_havok_large_first).

### Graphics memory with a new owner

The renderer keeps the picture of a render target on the GPU and writes it to guest
memory when a CPU access needs it there. The game takes all its graphics memory from one
allocator, `AllocateRegion` (`0xC909E8`). A new block that meets an old one proves that
the old one was freed. The hook in `src/motorstorm/graphics_memory.cpp` reports the old
block to the renderer, which drops the targets that begin in it. It does not write their
pictures, and it ends the marks of the pages that no live target touches. The game gets
the new block after that. If the renderer knows nothing of the old block, the game does
not wait. Else it waits until the renderer has read all published commands, but at most
250 ms, and then until the current batch ends.

Each build with the [native frame time](#native-frame-time) has the hook, and it is on.
`MS_MEMORY_GIVEN=0` turns it off, for a comparison only. It has no launcher flag; set it in
the environment. Then an old picture can land over the data of the next track, and each
access of a page of an old target takes a slow way until the game ends. The second race of
a session ran at 99 fps before this change and at 150 fps with it. In a local build with
more changes, `0` brought the low frame rate back, and black triangles on the ground of
that race too (two runs of each).

Each old block that held a target prints a line, until 64 targets are gone:
`[CPUSURFACE_GIVEN] block=<address> bytes=<n> targets=<n> pending=<n>`. `pending` counts
the targets with a picture that was not in guest memory yet. When the renderer ends,
`[CPUSURFACE_GIVEN] blocks=<n> targets=<n> pending=<n>` gives the sums. There `blocks` also
counts old blocks that only looked as if they held a target. Game-free coverage:
`scripts/check_graphics_memory.py` for the hook, `scripts/check_memory_owner.py` for the
renderer, and `scripts/check_rsx_read_sync_edge.py` for the marks of the pages.

### Vehicle step log

The game runs one Havok step for each frame. `HavokUpdate` (`0x4F0BF0`) takes
the full frame time. `HavokSystem::Update` (`0x4F05D0`) runs two vehicle half
steps of half the frame time. A half step sets the count of the PPU iterations
of `Vehicle::update`. See
[Vehicle Step Rate and the Frame Time](research/VEHICLE_STEP_RATE.md).

Build with `python scripts/project.py build --vehicle-step-log`. Then start
with `--vehicle-step-log 1`. The launcher sets `MS_VEHICLE_STEP_LOG=1` and
records it in `launch.json`. The value 1 needs a build with the identity flag
`vehicle_step_log`. Without that build, the launcher stops and starts no
process. An unset value or 0 prints nothing.

The hook `src/motorstorm/vehicle_step_log.cpp` wraps six lifted functions:
`HavokUpdate`, `HavokSystem::Update`, `applyActionPreUpdate`,
`applyActionPostPostUpdate`, `applyCarAction` and `applyBikeAction`. It reads
the float argument and two words of the action: the count at `+0x0C` and the
unit at `+0x10`. It writes no guest memory. Its counters are safe for threads
that call the wrapped functions at the same time. The hook prints one line to
`native.err` for each second on each thread that calls `HavokUpdate`. A line
holds the counts of all threads since the previous line of any thread:

`[vstep] wall_us=<n> frames=<n> skip=<n> substeps=<a/b/c/d/e/f/g/h> pre=<n> fixed=<n> n=<h0/h1/h2/h3/h4/h5/h6/h7/h8/h9/h10/h11/h12/h13> vel=<n> chassis=<n> car=<n> bike=<n> chassis_max_frame=<n> pre_dt_ms=<mean>/<max> unit_ms=<mean>/<max> tid=<id>`

- `frames` is the count of `HavokUpdate` calls with one step or more. `skip`
  is the count of calls without a step.
- `substeps` is the histogram of `HavokSystem::Update` calls per frame.
- `pre` is the count of `applyActionPreUpdate` calls. `fixed` is the count of
  them with a half step above 16.694 ms.
- `n` is the histogram of the iteration count of the PPU loop. `h0` to `h13`
  are its 14 buckets.
- `vel` is the count of `applyActionPostPostUpdate` calls. `chassis` is the
  count of `applyCarAction` and `applyBikeAction` calls. `car` and `bike`
  are the two parts. `chassis_max_frame` is the largest count of one frame.
- `pre_dt_ms` is the mean and the maximum half step in milliseconds. `unit_ms`
  is the mean and the maximum sub-step unit in milliseconds.
- `id` is the identifier of the host thread, as in the `[dt5]` line.
- The `substeps` histogram has 8 buckets. Buckets 0 to 6 hold exact counts.
  Bucket 7 holds 7 and more. The `n` histogram has 14 buckets. Buckets 0 to 12
  hold exact counts. Bucket 13 holds 13 and more.

The runs of 2026-12-13 give these values. At 30 FPS with the measured step:
`substeps` in bucket 1, `n` in bucket 8, and a `pre_dt_ms` maximum near 16.67.
At the 60 FPS limit with the measured step the ride holds 38 to 60 FPS: `n` is
in buckets 5 to 8. At 59 FPS `n` is in bucket 5 and the maximum is 9.786 ms.
With the preset `MS_DYNAMIC_FPS=1` at the 60 FPS limit the ride holds 34 to 56
FPS: `n` is 8 on most frames and 6 or 10 on some frames. The eight runs are in
the measured table of `docs/research/FRAME_RATE.md`.
`python scripts/check_vehicle_step_log.py` checks the launcher lines, the
registration, the hook and the lifted bodies.

### Lean of the rider by the time of the race

`python scripts/run.py --rider-lean-time 1` (`MS_RIDER_LEAN_TIME=1`, off by
default) lets the rider lean at the speed of the console at each frame rate.
The launcher requires a `--frame-time` build with a verified binding for
`Character::UpdateSteerWeights`. Otherwise it stops before launch.
`MS_SHORT_STEPS=1` turns the lean on too when `MS_RIDER_LEAN_TIME` is not set.

`Character::UpdateSteerWeights` (`0x232BDC`) runs once per frame and has no time in
it. Each call moves the two weights of the lean poses by 0.05 of the way to the
wanted lean, and by 0.065 on a vehicle with a steering wheel or a bar. Without
the wrapper, the time constants at 30 FPS are about 650 ms and 496 ms,
respectively. At 60 FPS they drop to 325 ms and 248 ms. The wrapper in
`src/motorstorm/rider_lean.cpp` gives the weights the change that the last step of
T1 holds, in frames of the console. The function hands its result to the
animations, so the wrapper calls it twice: the first call shows the lean that the
game wants. A step of 1/30 s calls the original once with no change, so nothing
changes at 30 FPS. A step without race time does not call it: the game tests both
weights against exact zero to set the byte of the pose, and a second call on the
weights that hold the lean can set that byte in float rounding. The weights choose
the pose of the rider. No force on the vehicle reads them.

`scripts/check_rider_lean.py` compares 0.4 s of a lean with 12 frames of the
console at 15, 20, 30, 60 and 175 FPS and at uneven frame times, for each kind of
vehicle. A stall counts as at most three console frames, even in slow motion.
A step of zero time keeps both weights,
the byte of the pose and the pose of the animations bit by bit.

### Native memory copy

The lifted `memcpy` (`func_00C1F8F8`) costs 0.25 ms of each frame on the main
thread. The lifted `FwMemcpy` (`func_00C7C724`) has an expected cost of 0.23
ms of each frame on the main thread, from the profile of one race run. An
opt-in native copy replaces each call that it proves equal to the lifted
function. The lifted function keeps each other call.

Build with `python scripts/project.py build --native-memory-copy`. This binds
the lifted function to `src/motorstorm/memory_copy.cpp`. Then start with
`--native-memory-copy 1`. `--native-memory-copy 0` is the default and keeps
the lifted function. The launcher sets `MS_NATIVE_MEMORY_COPY=1` and records
it in `launch.json`. The value 1 needs a build with the identity flag
`memory_copy`. Without that build, the launcher stops and starts no process.

`--native-memory-copy-profile` counts the native copies and the calls of the
lifted function. It needs `--native-memory-copy 1`. The launcher sets
`MS_NATIVE_MEMORY_COPY_PROFILE=1` and records it in `launch.json`.

The adapter writes `[native-memory-copy] enabled=<n> profile=<n>` to
`native.err` at the first use. With the profile on,
`[native-memory-copy] native=<n> reference=<n>` comes at the first counted
call, after each 4194304 counted calls of a counter, and at exit. A bounded
run ends with a terminate and has no line at exit. Its last line of the count
holds the counts. The counts stay at 0 with the profile off. The admission
rule is in [Native memory copy](NATIVE_GAME.md#native-memory-copy).

`python scripts/check_native_memory_copy.py` checks the launcher lines, the
registration, the adapter and the two lifted bodies.

### Race camera by the time of the race

`python scripts/run.py --camera-follow-time 1` (`MS_CAMERA_FOLLOW_TIME=1`, off by
default) shortens the camera step above 30 FPS. At 30 FPS or below, the camera
still takes one console step per picture. It does not catch up after a long frame.
`MS_SHORT_STEPS=1` turns it on too when `MS_CAMERA_FOLLOW_TIME` is not set.

`CameraSystem::UpdateFinalChaseCamera` (`0x20AD84`) hangs the camera on two springs
and moves them by 1/60 s in each call. It has no time in it, and the vehicle moves by
the step of the race. At 60 FPS the springs are twice as fast as on the console, so
the camera stands in another place. With uneven frames the distance to the vehicle
jumps from frame to frame, and the view jitters. More numbers count per call: the way
out of a collision of the camera and back (0.1 m and 1 m), the filter of the speed
(0.05), and the camera of a crash (0.2 and 0.1). The wrappers of `UpdateCameraVehicle`
(`0x216F1C`) and `UpdateFixedCamera` (`0x20E808`) in `src/motorstorm/camera_follow.cpp`
give these numbers the value for the last step of T1, call the original and put the old
values back. In a pause T1 has no step, and the camera moves by the real-time timer.

With `MS_FRAME_TIME_LOG=1`, look in `native.err` after `[dt5] countdown end` for
`[camera-follow] vehicle t1_frames=0.500010` or a `fixed` line. The value is the
T1 step in console frames. Each camera logs its first short T1 step and every
30th short step after that, up to 256 lines per camera per process. The count
does not reset at GO. No line after GO means the test is inconclusive.
The wrapper logs after the original call returns and it restores the old
values. A `fixed` line does not show whether the eye moved. Nested calls,
pauses, exceptions and steps that need no change produce no line.

The view from a bike or an ATV moves the eye by 0.43 of its way per call: 0.43 m at
30 m/s on the console, and 0.21 m at 60 FPS. The offset gets the way per 1/30 s.

The camera uses at most 1/30 s of race time per picture at normal speed. The first
spring becomes unstable at about 1.33 console frames per step. With this limit, the
camera can stay farther from the vehicle at low frame rates. In the four-second
weave test, the largest difference in camera position relative to the vehicle was
1.088 m at 15 FPS and 0.654 m at 20 FPS compared with 30 FPS. These are test
values on one axis, not distances measured in a race.

`scripts/check_camera_follow.py` lets a vehicle weave for 4 s and a bike brake at 15,
20, 30, 60 and 175 FPS and at uneven frame times, and compares the camera with the
console.

### Log of the race camera

`python scripts/run.py --camera-log 1` (`MS_CAMERA_LOG=1`, off by default) writes one
line to `native.err` for each picture of a race:

```
[camera] n=412 view=vehicle id=00F0C102 us=8123456 t1=8021 p=x,y,z v=x,y,z c=x,y,z f=x,y,z
```

| Field | Value |
|---|---|
| `n` | number of the camera update since the start of the game; an update without a vehicle counts and has no line |
| `view` | `vehicle` (`UpdateCameraVehicle`, `0x216F1C`) or `fixed` (`UpdateFixedCamera`, `0x20E808`: the view from the vehicle) |
| `id` | id of the vehicle in `GameVehicleSystem` |
| `us` | clock of the host since the first line, in microseconds |
| `t1` | step of the race (T1) for this picture, in microseconds; 0 in a pause |
| `p`, `v` | place and speed of the body of the vehicle |
| `c`, `f` | place and direction of the camera (`g_pCamera`) |

The log needs a `--frame-time` build. It works with and without `--camera-follow-time 1`
and reads guest memory only. It writes about 30 KB per second at 150 FPS: do not use it in
a speed test.

`python scripts/analysis/camera_report.py <native.err>...` measures how steadily the camera
follows. It prints for each view the step, the distance to the vehicle, `jump` and `follow`:

- `jump`: the vehicle jumps in the view. It is the change of the way from the camera to the
  vehicle between two updates, less the mean of that change before and after it (root mean
  square, in millimetres).
- `follow`: what the vehicle moves in the view for each metre of extra way in an uneven step.
  0: the camera takes the time of the race. 1: the camera takes the same step each time.

A longer step holds a larger jump, so compare rides at about the same frame rate. `--speed`
sets the least speed (12 m/s), `--window FROM TO` a part of the ride in seconds, and `--json`
writes the numbers for a script. `scripts/check_camera_log.py` checks the lines and the report.

### Native vehicle batch verify

`--vehicle-batch {0,verify}` enables shadow verification of standalone host
vehicle physics execution against the live SPU path. The default is `0` (off).

Build with `python scripts/project.py build --native-vehicle-batch`. This binds
`func_008A5F38` (`ProcessAllVehiclesSPU`) and `func_008A5F78`
(`WaitForCompletionSPU`) to `src/motorstorm/vehicle_batch_adapter.cpp` and
compiles `vehicle_update.c` and `vehicle_update_adapter.cpp` for image-219 LS
template capture. Build identity records the flag `vehicle_batch`.

Start verification with `--vehicle-batch verify`. The launcher clears any
inherited `MS_VEHICLE_BATCH`, checks that the selected executable matches its
admitted build identity with `vehicle_batch=true`, sets
`MS_VEHICLE_BATCH=verify`, and records it in `launch.json`. Without a matching
`--native-vehicle-batch` build, the launcher exits before process creation.

In `verify` mode, the game still submits and waits on real SPU jobs. After
`WaitForCompletionSPU` finishes, the adapter compares all `0x1E20` bytes of
each vehicle against the host prediction and writes `[vehicle-batch]` summary
lines (`batches`, `jobs`, `mask1`, `mask7`, `other`, `ok`, `mismatch`, `bails`,
`fallbacks`, `mask1_us`, `mask7_us`) to `native.err`. The first four mismatches
write `mismatch_<count>.bin` under `temp/vehicle-batch-shadow/`. See
[Native vehicle batch shadow verification](NATIVE_GAME.md#native-vehicle-batch-shadow-verification).

`python scripts/check_native_vehicle_batch.py` checks the launcher lines,
registration, adapter fixture, and mutants.

### Native BindAutoParams

`renderer::Technique::BindAutoParams` (`func_007BC040`) and its eight in-slice
callees can run through `src/motorstorm/bind_auto.cpp`. Build with
`python scripts/project.py build --native-bind-auto`. Then start with
`--native-bind-auto native` or `--native-bind-auto shadow`. The default is
`--native-bind-auto off`, which keeps the lifted function. The launcher sets
`MS_NATIVE_BIND_AUTO` and records it in `launch.json`. Passing `native` or
`shadow` requires a build whose identity records `native_bind_auto` and matches
the executable SHA-256; otherwise the launcher stops without starting the game.

The adapter writes `[native-bind-auto] mode=<mode>` on first use and
`[native-bind-auto] completed=<n> compared=<c> mismatches=<e> fallbacks=<k>
unstable=<u>` at call 1, each power of two, and exit. `mismatches` counts
bad output bytes of the lifted operation only. `fallbacks` also counts a
shadow run that stops on a refused page. The contract and shadow
comparison rules are in
[Native BindAutoParams](NATIVE_GAME.md#native-bindautoparams).

`python scripts/check_native_bind_auto.py` checks the launcher lines, the
registration, companion body pinning, the adapter fixture, the expected native
digests in `scripts/fixtures/native_bind_auto_expected.json`, and mutants. Add
`--lifted <tree>/ppu` and `--time` locally when the generated PPU tree is
present. The lifted part also compiles the adapter with the real header.

### Camera on a path by time

`python scripts/run.py --camera-path-time 1` (`MS_CAMERA_PATH_TIME=1`, off by
default) adjusts the flight over the track before a race. The launcher requires a
`--frame-time` build with the verified camera location binding. If you also use
`--camera-follow-time 1`, the build needs both follow bindings too.
`MS_SHORT_STEPS=1` turns it on too when `MS_CAMERA_PATH_TIME` is not set.
Set `MS_FRAME_TIME_LOG=1` to see the first positive partial step that the hook
reads back from the path. The `[camera-path]` line in `native.err` gives the
clock (`T1` or `T3`), the original place (`moved`) and the new place (`applied`).

`CameraSystem::Update` (`0x217168`) adds 1 to the place on the path in each call and
has no time in it: 30 places per second at 30 FPS, 60 at 60 FPS. The game blends
between two places. `hkCamLocator::GetLocationAndOrientation` (`0x202404`) reads the
place right after that. The wrapper in `src/motorstorm/camera_path.cpp` writes the
place for the time of the frame there: by the last step of T1, and by the real-time
timer T3 while the race stands still. It changes a step of exactly 1 only, so a cut,
the first place of a path and a camera at rest stay as they are. No step is longer
than that of the game: after a stall the camera goes on where it was. A step of
1/30 s keeps the place of the game, so nothing changes at 30 FPS. The time demo of the
game (`CameraSystem::DoAutomaticTimeDemo`, `0x21DF90`) keeps one place per frame: it
stores one time per frame in a table with one entry for each place.

`scripts/check_camera_path.py` moves two cameras for 10 s at 15, 20, 30, 60 and
175 FPS and at uneven frame times. Below 30 FPS the camera moves one place per
frame, as in the game.

### Present limit (issue 481)

The game takes the frame delta of the vehicle physics from real time (issue
#481). At 30 FPS and at 60 FPS the physics pipeline is the pipeline of the
console. `scripts/run.py --fps-limit N`, with N from 1 to 240, holds the game
at a fixed rate. Use it to compare the tyre grip at 30 FPS and at 60 FPS with
the same replay. The limit presents at most N guest frames a second: a flip
that comes early waits until `1 / N` s passed from the start of the previous
present.

The limit holds only the present. The guest main thread waits in
`cellGcmSetWaitFlip` for the rest of the period, as it waits in each frame.
The vblank beats and the FIFO drain continue during the hold. A frame that is
slower than the period is not held. The first flip after a boot, a menu change
or a pause longer than the period presents at once.

The limit implies the prompt mode: the frame clock delivers the completion of
a flip when it takes the frame for the present, as with `--prompt-flip`.
Without it, a vblank beat completes the flip before the take and releases the
guest main thread, so the game loop keeps its own rate and the limit changes
only the rate of the presents.

The launcher sets `GCM_FLIP_LIMIT_FPS=N` and records it in `launch.json`.
`--fps-limit 0` is the default and keeps the behaviour without the limit. The
frame clock writes `[FPSLIMIT] fps=<N> prompt=1` to `native.err` at the first
held flip. A value outside 1 to 240 keeps the limit off.

The hold ends at the first loop pass after the deadline, and the next period
starts at that take. The wake, the drain and the take after each deadline
therefore lengthen every period: `--fps-limit 60` presents about 59 frames a
second in a race. `scripts/run.py --fps-limit-grid` (`GCM_FLIP_LIMIT_GRID=1`)
keeps the deadlines on a grid: a frame taken less than one eighth of a period
after its deadline moves the reference by one period, not to its take. A
later frame restarts the grid at its take, so a slow frame is never followed
by a catch-up. The grid needs `--fps-limit`; the launcher refuses it alone.
Any other value than `1` keeps the grid off.

`python scripts/check_flip_limit.py` checks the hold, the grid, the beat rule
and the launcher lines.

Measured result: none. No run yet.

### Wake the FIFO walker at the frame submit

The present thread walks the FIFO and sleeps in slices of 1 ms between two
drains. The title builds a frame in its own command buffer. At the end of the
frame `0xC8F9F0` links that buffer into the ring and stores `put`, once per
frame. The store signals nothing, so the walker starts up to 1 ms late. The
title waits for the frame before it, so this delay also reaches the main thread.

`scripts/run.py --put-kick` sets `GCM_PUT_KICK=1`:

- A hook on `0xC8F9F0` (`src/motorstorm/frame_submit.cpp`) signals the kick
  event of the walker after the store.
- After a present the walker does not sleep when the next frame is in the FIFO
  already.

The option needs a build with `--frame-time` (the default). The default is off.
The slice of 1 ms stays: it covers a store of `put` from any other place.

The `[gcm-put-kick]` line gives the number of successful signals (`kicks`)
and wakes on the shared event (`waits`). Other threads can signal this event.
`python scripts/check_gcm_put_kick.py` checks both parts and the order of the
submit, the FIFO fault log and the wake.

### Minimum flip interval at the take (issue 430)

With `GCM_FLIP_AT_TAKE` (`--prompt-flip`, or `--fps-limit`) the frame clock
completes a flip when it takes the frame for present, but only when one vblank
period (16.683 ms, 59.94 Hz) has passed since the last completion. A frame
that is ready earlier waits for the next vblank beat.

`scripts/run.py --flip-min-interval-us N` sets that gap to N microseconds,
from 0 to 100000. `0` completes each taken frame at once: the take no longer
waits for the 59.94 Hz cap. The vblank beat still completes a flip that is
never taken, after the fallback. Without the option the gap stays one vblank
period. The option needs `--prompt-flip` or `--fps-limit`.

The launcher sets `GCM_FLIP_MIN_INTERVAL_US=N` and records it in
`launch.json`. The runtime reads it once and writes
`[cellGcmSys] GCM_FLIP_MIN_INTERVAL_US=<N>: taken frames complete at least <N> us apart`
to `native.err`. A value that is not a decimal from 0 to 100000 keeps one
vblank period and writes a line that names the value.

Above 30 FPS the game takes the vehicle frame delta from real time (issue
#481). Use `--flip-min-interval-us 0` with `--dynamic-fps 1`; see
`MS_DYNAMIC_FPS` above.

`python scripts/check_gcm_flip_prompt.py` checks the gap in modes
`take-uncapped` (0), `take-interval` (33367) and `take-bad` (`0x`) with three
mutants. `python scripts/check_flip_limit.py` checks the launcher lines.

Measured result (2026-12-13, race, 10 runs per arm, alternating, i7-12700K and
RTX 4070 SUPER, mean FPS over 90 s from the race HUD). Build: main `13fdf931`
with PR #524 and PR #530 and the local race harness of the fork. Both arms
set `GCM_FLIP_AT_TAKE=1`; the new arm adds `GCM_FLIP_MIN_INTERVAL_US=0` and
`MS_DYNAMIC_FPS=1`. 49.29 to 56.06 FPS, +6.77 +- 1.09 FPS, p = 0.0001. The
three 30 s slices gain +4.03, +8.96 and +7.32 FPS. `MS_DYNAMIC_FPS=1` alone
at the 59.94 Hz cap gave +0.10 FPS (6 and 5 runs, p = 0.95), so the gain is
the lifted cap. In one driven race with both switches at about 58 FPS the
tyre grip felt like the console; one race is a feel check, not a fall rate.

## Capture discipline

The Havok observer check allows 120 seconds for its compiler/linker and 15
seconds for the synthetic observer executable. It prints compiler duration and
exit status; compiler errors, timeouts and observer assertion failures remain
fatal. The separate compile budget addresses repeated 30-second deadlines on
cold hosted Windows builds (issue108); it changes no native runtime limits.

The private baseline contains ten PPU sources, 24 SPU images and five capture hooks; it is instrumented. Original EXE/PDB are retained under build/preserved/, and rebuilt identities are in build/native/build_identity.json. Build success is not gameplay proof.

Record same-resource raw ID/length/hash, root/variants and lookup args at the same operation. Current observer: four 16MiB raw slots, fatal dump budget 128MiB and buffer 16MiB. Successful animations previously exhausted the 128-event quota; reserve fatal budget and cover both constructors. A fatal_gate label can describe a successful animation-present gate, not a fatal. Heavy diagnostics change timing.

Before native symbolization check EXE/PDB CodeView GUID+age. Actual PC, unwound frames and raw stack candidates are distinct; stale CIA0 is not current PC. RPCS3 GDB attach pauses execution: validate guest bytes, set breakpoint, explicitly resume vCont;c, distinguish trap from frozen post-fault capture. Compare effective full configs/version logs/disc/HDD inputs and explicit target mapping.

RSX_CAP=start:count:interval plus RSX_CAP_DIR retains manifests/backbuffer/targets locally. Shader identity must use bound snapshots, not later recycled addresses. Check print budgets before inferring dead threads. Brightness, title FPS, presents/s or an autosave read are not acceptance.

## Bind registers to their capture

A metadata unwind restores a context pointer, not the old contents at that
pointer. Offline analysis can take long enough for live guest GPRs to belong
to a later operation. Prefer bytes retained in the same matched minidump,
using the verified context layout and an unambiguous memory extent. If absent,
report the missing evidence; a later live read is not a substitute. Preserve
EXE/PDB/dump identities and each read's source/time. Guest objects, queues and
LS read afterward remain sequential observations, not a whole-process atomic
snapshot. The [retained PVS mismatch](research/SPURS.md#queue-contracts-and-uncapped-ppu-watch-2026-10-14-issue-8)
demonstrates why this matters and records the private helper correction.

## Closure discipline

Historical tools of the parked retail lane stay archived with that lane in [parked mstream](research/PARKED_MSTREAM.md); they may hardcode old paths, so inspect and rebase them into a fresh ignored experiment directory before use. Current run.py is the supported launcher. Match guest vm_base/ELF before memory dumping.

Close with actual observations, hashes/identities, limitations and cleanup. Stop only owned processes, preserve artifacts, remove deliberate temporary hooks with matching installer/source assertions, kill native before needed relink and record new identity. Five capture hooks remain unless a deliberate clean-build unit removes/verifies them. [Source coverage](SOURCE_COVERAGE.md) records overwritten-log caveats. Do not infer process death from a timeout or an old lock file.


Bike observer groundwork (#24): `python scripts/run.py --capture-bike` creates
an owned `bike/` output directory and records `CAP_BIKE_ARM_FILE` in launch.json.
After observing the selection screen, create that run's `bike/arm.txt` before the
next acknowledged input. This replaces a fixed boot-time cutoff. The selected
private generated tree must already contain validated entry probes; this profile
does not install them. Per-stage quotas are independent and exhaustion is logged.
`rsfind` captures the eight-byte ResourceIdentifier through r5; r4 is the output
handle, whose entry contents cannot establish a result. Older captures labeled
the r4 buffer as `identifier` and do not provide request-identifier snapshots.
Synthetic observer checks cover the distinct r4/r5 arguments, disabled output,
capture gating and quotas;
normal-menu geometry/material capture and the bike render remain unverified.

`--capture-textures` snapshots compressed uploads into owned `textures/`, with
binding/source addresses, format, dimensions, mips, face, pitch, QPC and full
noncryptographic content fingerprint. It observes upload cache misses, not every
draw; unchanged binding/content snapshots are deduplicated. Caps: 32 attempts,
16 MiB per snapshot, 128 MiB total. Errors and exhaustion are explicit; existing
files are never overwritten. `--trace-video` records the selected decoder/FS/
semaphore knobs in launch identity. Both profiles perturb timing; absent capped
log lines do not prove absent guest operations. All payloads remain private.

## Combined review validation (2026-10-11)

The primary checkout `codex/pr-integration-live` combined reviewed PRs #34,
#40, #42 and #43 with main. All four authored observer regressions and the
source/docs audits passed. The supported native build succeeded; EXE SHA256
`0dd887cccb9182e0c44a7dfaf4a44eb22e094f3e803b1e3541fa7dee8098575a`,
named-US ELF SHA256
`3e68c72f8fbd6a30ef30d4535462cf70f1cc86d111f56574adb7dd2c255e0706`.
The original selected tree's 61 generated source hashes remained unchanged;
nine bike entry probes were installed only in an ignored copied tree.

Private run `20261011T021620.648042Z` enabled Havok-only, bike, compressed
textures, video trace and load-time trace together. It was visible, muted and
manually navigated by the user, with no PAD_FILE presses. Screenshots show
main-menu text over black, malformed race selection, then SELECT A BIKE
without bike artwork/model. The user reported selecting a bike to start;
the screen remained at selection. This establishes an attempted start, not
consumed-input timing or race entry. The user closed the window; the owned
launcher finalized at 217.125 s via its explicit stop marker (exit 1, guard
termination). It did not produce a playable race or Havok fatal capture.

The diagnostics operated within their declared limits. Their specific
findings belong to [graphics/video](research/GRAPHICS_AUDIO.md),
[load tracing](research/RUNTIME.md) and [PVS](research/SPURS.md). All raw
assets, logs, snapshots, build records and screenshots remain ignored.
The merged source tree was compared with the tested integration tree and
matched exactly before these documentation updates. This is one diagnostic
run, not a performance comparison, clean regeneration proof or acceptance
of assets, sound, saves, driving, opponents or minimum 60 FPS.

## Bounded capture at an input event (issue 110)

Use `--capture-menu --capture-burst-frames 64 --capture-on-pad 0x10` to capture
the first matching UP command consumed by native PAD_FILE code. The input
still requires the ordinary inspected-screen gate and receipt. A shared atomic
notification arms a once-only renderer burst; no guest addresses, menu names
or forced transitions are encoded in the runtime. The budget is 1..120
presented batches with recorded operations, with unique indices shared with
sparse navigation captures. Each manifest records reason and presenting flag.
The burst cannot restart in the same process. Invalid budgets/masks fail
before launch. Default capture behavior is unchanged.

Without `--capture-on-pad`, an owned controller may create the run-local
`capture-burst.arm` marker after checking ownership and the observed scene.
For continued observation after reaching a menu, use a capture-only bounded
launcher and a separate normal `menu_replay.replay` controller. Do not retain
a stale target gate to avoid the normal replay launcher's target shutdown.
Native event/manifest evidence is required in addition to selector tests.

`python scripts/check_rsx_capture_schedule.py` compiles the actual selector
and event latch with an authored game-free fixture, then checks launch
preflight. It runs on Ubuntu and Windows. Capture readback perturbs timing;
these runs do not prove normal frame rates or correct vehicle rendering.


## Offline native stack attribution

Issue [211](https://github.com/robbe1912/motorstorm-mv-recomp/issues/211)
reuses the Win64 contexts and bounded native stacks already saved by the owned
observer. Run `python scripts/check_native_stacks.py --mutants` on Windows x64
first: the authored optimized executable must recover leaf/middle/top/main,
while the separately compiled missing-unwind-metadata control loses those
callers. Missing stack bytes, wrong bases, context disagreement and bad
EXE/PDB/blob identities remain visible failures.

`scripts/analyze_native_stacks.py --help` documents the private packet,
EXE/hash/PDB-hash and output arguments. Output must be outside the protected
packet. The reader uses Windows StackWalk64 with the PE runtime-function table,
read-only non-executable image mappings and only the saved stack memory; it
never opens a target process, launches the game or uses desktop input. Symbols
use the admitted local PDB and local DLLs; symbol-server auto-detection and the
environment symbol path are disabled. Missing memory/metadata and unresolved
symbols are retained. A plausible return-address scan is not an unwind.

The protected issue209 packet produced 285 saved walks across the renderer,
async worker and three policy workers (57 each), with explicit partial-walk
reasons. Native worker callers include the interpreter, guarded native
visibility routines and SIMD helpers. Renderer callers include vertex fetch,
fragment-program hashing and texture upload. Async callers include the real
taskset signal wait and lifted job dispatch. This resolves some callers hidden
by earlier CRT/OS instruction-pointer observations, using no new native run.

These are selected later suspending point observations, not CPU-event samples,
exclusive CPU percentages, complete inline/tail-call histories or causal frame
time. Exact EXE/PDB/blob identities and the actually loaded PDB hash/CodeView GUID+age are verified; DLL bytes were not archived
at capture time, so current local DLL extents/hashes are reported separately
and walks through them lose historical-identity qualification. Every incomplete
walk remains explicit. #155 full critical-path cost, #27 stable30 and #137
rendering remain open; the next native rewrite still requires original/native
parity and matched gameplay timing. All memory, binaries, symbols and captures
remain private; CI uploads authored-test logs/JSON only.

For the default-off fingerprint-owned job experiment, pass `--native-owned-jobs` to [run.py](../scripts/run.py). The launcher clears inherited SPU flags, explicitly selects and records `SPU_NATIVE_OWNED_JOBS=1`, and retains required policy interpretation. Environment inheritance alone does not select this mode.

Pass `--native-owned-jobs --native-policy-pass` to run the lifted SPURS policy
text outside its kernel-home window (`SPU_NATIVE_POLICY_PASS=1`, default off).
The launcher selects and records the switch. The switch requires
`--native-owned-jobs` and excludes `--native-owned-image`. The runtime admits
the text only when the module load proves its identity
([VENDOR.md](VENDOR.md#native-spurs-policy-pass-switch-issue-394)). A native
policy pass changes the time at which the policy module dispatches jobs.
Compare it with the switch off in one chain. Confirm that the race boots and
runs through the same replay gates. The `[pm-pass]` log line of each module
load states whether the pass is on.

Measured result (2026-12-07): one alternating chain, 4 runs per arm, build
`a924743b6cc3`, race start, last 60 s of each run. With the switch:
51.63 ± 0.27 FPS, p50 19.17 ms. Without: 46.15 ± 0.26 FPS, p50 21.53 ms.
Paired p50 delta -2.36 ms (standard deviation 0.21 ms over 4 pairs, t -21.98).
Each run reached the race through the same replay gates. A frame of the race
with the switch on shows the same scene as without it.

Use `--native-owned-jobs --native-owned-image 210` to isolate compiled
admission to the verified debug-US PVS image. The selected executable must
record the image selector capability. Use a build without job capture, and
keep native policy services off for this comparison. The launcher records
`SPU_NATIVE_OWNED_IMAGE`. The runtime checks the first containing resident
span and retains the original ownership, interrupt and observation guards.
This selects compiled jobs for measurement. A typed batch has a separate
input, output and completion contract.

Pass `--jobmod-dispatch-log` to select and record `SPU_JOBMOD_DISPATCH_LOG=1` (default off; diagnostic). `spu_indirect_branch` then logs the first 16 and every 64th transfer per worker into a claimed job span that a lift serves, as `[pm-jobmod] DISPATCH ... resolver=lift`. Transfers the resolver misses (`resolver=MISS->interp`) always log. With lift hits logged, a MotorStorm race writes about 875,000 of these lines, and the SPU threads wait on stderr and the C runtime's stream lock. Any value other than unset, `0` or `1` aborts. [check_spu_native_owned.py](../scripts/check_spu_native_owned.py) covers the switch.

Pass `--jobmod-header-fnv` as well to select and record `SPU_JOBMOD_HEADER_FNV=1` (default off). The staging matcher then also identifies a job image by the span its C0DEC0DE header declares (image minus the 0x20 trailer), once per burst. Without it, a job the policy module loads with tail padding never matches its registered identity and runs interpreted; the MP3 job objects (ids 217/218) are loaded this way. A header match logs `[pm-jobmod] header identity`. [check_spu_jobmod_identity.py](../scripts/check_spu_jobmod_identity.py) covers the matcher with authored images.

When the user closes the game window, the guest keeps 2 seconds to finish a
write to its save files. Then the process ends with status 0. Before, a guest
thread that waited for the renderer kept the process in the background.
`PS3_CLOSE_EXIT=0` keeps the process alive after the window closed.

Pass `--title TEXT` to set the base of the game window title (`PS3_TITLE`; default `ps3recomp`). The title then reads `TEXT | FPS: <n> | draws: <n> | <width>x<height>`. The base holds 127 characters. Name the arm and the switch under test, so a watcher can tie a visual fault to one run. The launcher replaces an inherited value and records the text.

Pass `--pm-native-services` with `--native-owned-jobs` to select and record `SPU_PM_NATIVE_SVC=1` (default off). Native jobs call job manager services with `bisl` into the policy module's text, and under policy interpretation those services otherwise run in the interpreter. [spu_pm_services.cpp](../src/motorstorm/spu_pm_services.cpp) registers MotorStorm's job manager entries and the LS code ranges they reach. A call from compiled job code runs the lifted service while those ranges in LS equal the pristine text, copied from guest memory and checked against its fingerprint; the ranges stay admitted to the owned gate until the call's bracket ends, and every other owned-gate condition still applies. A LS mismatch logs `[pm-svc] LS ... differs` and that call stays interpreted. A `bisl` from inside a registered service text to another registered entry runs that entry lifted too, inside the scope of the first call. Pass `--pm-svc-verify` with `--pm-native-services` to select and record `SPU_PM_SVC_VERIFY=1` (diagnostic, default off). Each call then runs interpreted while the runtime records its channel operations and their LS effects, replays the lifted service on a private context and LS fed those results, and logs `[pm-svc] VERIFY MISMATCH` if the operations, registers, pc or LS differ. The verifier records and replays the first call only; a nested call in that record runs interpreted. It prints `[pm-svc] verify ok=<n> bad=<n> incomplete=<n> overflow=<n> native=<n>` at most one time each 5 seconds. [check_spu_pm_services.py](../scripts/check_spu_pm_services.py) covers admission, scope, nested calls and the verifier with authored guest code.

### Persistent DX12 texture cache

`--texture-retention 0|1` explicitly selects the reference or bounded persistent
cache (default `0`); `--texture-cache-mib 0..4096` sets its allocation target
(default `512`). The launcher clears inherited selections and records both.
The target counts owned default texture and upload allocation footprints, not
all driver memory or physical VRAM residency. Indispensable live batch pins may
exceed it; `[TEXRESIDENCY]` reports this overage with `--profile-textures`.
A zero target retains required batch resources until genuine GPU retirement.

`--texture-mips 0|1` (`RSX_TEX_MIPS`, default `0`) uploads the mip levels
SET_TEXTURE_FORMAT declares below level 0 for 2D and cube textures, clamped to
the halvings the dimensions allow; volumes keep one level. Each (face, level)
is decoded at its own size and layout and copied to its own subresource, and
the identity covers every uploaded level. `[RSXTEXMIP]` names the first chained
uploads and their class. Linear (LN) chains assume lower levels packed at their
own width; that rule has no hardware cross-check yet. Game-free coverage:
[check_rsx_texture_mips.py](../scripts/check_rsx_texture_mips.py); D3D12
readback and per-level sampling: `check_rsx_texture_gpu.py` phase `mips-only`.

`--rsx-switch RSX_TEX3D_BC=1` samples block-compressed (DXT1/23/45) 3D
textures as volumes. With power-of-two width and height the RSX stores such a
volume in NVIDIA's VTC layout (`NV_texture_compression_vtc`): slices in
groups of four, the group's blocks at one position next to each other, the
`depth % 4` remainder a narrower last group; any other size is slice after
slice. `rsx_texture_decode_volume` writes it out slice by slice and the unit
becomes a `Texture3D`. Unset or `0`, these units keep the 2D path, which reads
the first slice's worth of bytes (in VTC order, a mix of four slices). The
race needs it for the boost fire trail: `ParticleFire_PS` samples a 128x64 DXT1
volume (`particleDiffuseMap3D`) whose first slices are black, so without it no
flames show under and behind the vehicle at high boost, and the exhaust flame
keeps its cold colour. On the race base with its 60 fps limit it measured +0.09 fps (4 v 4 races, p=0.23), uncapped +3.98 fps (8 v 8, p=0.12, run-to-run spread about 5 fps): no cost measured. Those races hold the handbrake, so only the other vehicles' boost effects are drawn. Game-free coverage: the DXT cases of
[check_rsx_texture_volume.py](../scripts/check_rsx_texture_volume.py).

`--texture-watch 0|1|verify` (default `0`, needs `--texture-retention 1`)
sets `PS3RECOMP_VM_WRITE_WATCH=1` and `RSX_TEX_WATCH=1`: a held texture whose
guest pages have not been written since its last hash or upload is reused
without hashing it again. `verify` also sets `RSX_TEX_WATCH_VERIFY=1` and
`PS3RECOMP_VM_WRITE_WATCH_STRICT=1`: every skipped hash is computed anyway,
`[TEXWATCH] MISSED` reports one that changed, and an OS read into a watched
page that was not announced is fatal. The launcher clears inherited watch
selections and records them. The watch excludes pages used as OS write
destinations. Textures that use those pages still need a hash.
`RSX_TEX_WATCH_STATS=1` prints counts every 10 s. Game-free coverage:
[check_rsx_texture_watch.py](../scripts/check_rsx_texture_watch.py); see
`docs/VENDOR.md` for the runtime source and measured result.

`--vertex-cache 0|1|verify` (default `0`) sets `PS3RECOMP_VM_WRITE_WATCH=1`
and `RSX_VC_CACHE=1`: an indexed triangle, strip or fan upload whose index
span and vertex spans have not been written since it was converted is drawn
from the stored conversion instead of converting it again. Stored output
lives in two upload-heap arenas of `RSX_VC_CACHE_MB` MiB each (default 256).
`verify` also sets `RSX_VC_CACHE_VERIFY=1`: 1 in 512 hits is converted again
and compared, and a difference is counted as `BAD=` in the stats line.
`RSX_VC_CACHE_STATS=1` prints `[VCACHE]` counts every 600 presents. The
launcher clears inherited `RSX_VC_*` selections and records them. Game-free
coverage: [check_rsx_vertex_cache.py](../scripts/check_rsx_vertex_cache.py);
see `docs/VENDOR.md` for the runtime source and measured result.

`--watch-compare <n>` selects `PS3RECOMP_VM_WATCH_COMPARE=<n>` (off by
default; `8` is the tested value). The launcher clears an inherited value and
records the selection. The switch serves both watches above. A page that is
written `n` times within two seconds is not protected any more. The watch
compares it with a copy, only in the bytes of the texture or vertex span that
asks. Static data that shares its first or last 4 KiB page with a value of
every frame then stays valid. At most 1024 pages hold a copy (about 10.25 MiB
in total, with the epochs and the two counters of the guest pages). A hot page
that finds the table full keeps the normal watch, and
`[vm-watch] compared page table full` says it once. `[vm-watch] ... compared
pages` in the log shows that it is on. Game-free coverage:
[check_vm_watch_compare.py](../scripts/check_vm_watch_compare.py), which
writes a texel in the first, the middle and the last 128 bytes of a span.

`RSX_VC_CACHE_GPU_UPLOAD=1` (with the vertex cache on) creates the two arenas
in the GPU upload heap (Resizable BAR) instead of the upload heap. They stay
CPU-written and persistently mapped, but sit in video memory, so the GPU no
longer reads the cached static meshes across PCIe on every draw; entries are
written once, so the dearer CPU writes are paid on a miss only. The
`[VCACHE] on` line then says `in video memory`, and each arena takes
`RSX_VC_CACHE_MB` MiB of video memory. Without device support (no Resizable
BAR, older runtime) or when the allocation fails, the upload heap stays, with
a note. `RSX_VC_CACHE_VERIFY` reads the arenas back, which is slow from video
memory. The per-frame vertex ring stays in the upload heap: with it, the VP
constant banks and the arenas all in the GPU upload heap a race measured
7.2 fps slower (p=0.03). Measured result (2026-12-16, i7-12700K + RTX 4070
SUPER, Resizable BAR on, 8 v 8 race A/B with `RSX_DEPTH_READ_KEEP=1`, mean fps
over the 90 s after the race HUD): +1.17 fps (p=0.0015); the first 30 s, with
the pack in view, +3.28 fps (p=0.0001); the last 60 s sit at the 60 Hz cap.
An earlier 4 v 4 build of the same placement measured +1.53 and +3.69.
Uncapped (`GCM_FLIP_MIN_INTERVAL_US=0`, `MS_DYNAMIC_FPS=1`, 4 v 4): +15.87 fps
(69.90 to 85.77, p=0.030), +14.0 to +17.9 in each 30 s slice.
Game-free coverage:
[check_rsx_vc_cache_gpu_upload.py](../scripts/check_rsx_vc_cache_gpu_upload.py).

`--surface-prefetch 0|1` (default `0`) sets `RSX_CPU_SURFACE_PREFETCH` to
MotorStorm's three race feedback surfaces: the 2048x2048 deformation surface
(`01A80500`), a 1280x720 surface the game probes at varying points
(`00A80500`) and the 64x64 HDR exposure target (`02A30480`). Reads stay
coherent: each still returns the surface as of every write submitted before
it. After a submitted batch that wrote a listed surface the CPU has read since
its last copy, the renderer queues a copy behind that batch; a read that needs
exactly that generation packs it, waiting only for that copy's fence, instead
of fencing all submitted work and copying anew. Any other read takes the
ordinary copy. The launcher clears an inherited list and records the
selection. `RSX_CPU_SURFACE_PREFETCH_LOG=1` prints used, waited, missed and
copy counts. Game-free coverage:
[check_cpu_surface_prefetch.py](../scripts/check_cpu_surface_prefetch.py).

The backend uploads its legacy atlas texture (B8, descriptor 0) for a batch
with a draw that samples it (a textured draw without a vertex program), and
for a batch with no atlas resource for the size of the bound texture.
MotorStorm has no draw that samples it. `RSX_ATLAS_ALWAYS=1` uploads it for
each batch with a new B8 bind, as before, for a comparison. The line
`[ATLASUPLOAD] batches=<n> skipped=<n> uploaded=<n> no_resource=<n>` counts
the plan results of the process: batches that apply the plan, skips, uploads,
and uploads made only because no atlas resource existed. It comes at the
first skip or upload, then at each 4096th batch. Game-free coverage:
[check_rsx_atlas.py](../scripts/check_rsx_atlas.py).

`RSX_CPU_SURFACE_FAST=1` lets a client thread serve reads of current surface
copies when no recorded surface write waits for submission. The default uses
the renderer queue. Game-free coverage:
[check_cpu_surface_fast_read.py](../scripts/check_cpu_surface_fast_read.py).

A guest store to a render target lands the pending GPU bytes of that target
first, then the store. The game reuses the memory of a race target for other
data. Before this rule, the first later read of that memory wrote the whole old
target over the new data. PPU scalar stores and file reads follow the rule. Vector stores (`stvx`),
`dcbz`, SPU DMA puts and writes of host code through a pointer do not.
`RSX_CPU_SURFACE_WRITE_SYNC=0` turns the rule off, for a comparison only. The
first 8 stores that needed a copy print `[CPUSURFACE_WRITE]`. The check above
covers the rule too.

`--eager-surface-submit 0|1` (default `0`) sets `RSX_CPU_SURFACE_EAGER` to
MotorStorm's 64x64 HDR exposure target (`02A30480`). The main thread reads it
once per race frame, 10-20 ms after the renderer records the draws that write
it. Without the switch the batch holding those draws is submitted only when the
read arrives (or at the frame end), so the read waits for the renderer to
replay it and the GPU to run it. With it, the renderer submits the batch at the
first draw boundary after those draws whose draw no longer targets a listed
surface, or at its idle pump, through the same nonpresenting capacity path as
the early submission for pending reads. Reads stay coherent: each still needs
the surface's current generation; only the submission point moves. With
`--surface-prefetch 1` the copy queued behind that batch usually holds the
generation the read needs. The launcher clears an inherited list and records
the selection. `RSX_CPU_SURFACE_PROFILE=1` also prints `[CPUSURFACE_EAGER]`
submit counts. Game-free coverage:
[check_cpu_surface_eager.py](../scripts/check_cpu_surface_eager.py).

`--eager-surface OFFSET` (hex, repeatable, at most 3) adds RSX surface
offsets to the eager list of `--eager-surface-submit 1`. The default list
holds only the 64x64 HDR exposure target (`02A30480`). The launcher clears an
inherited list and records the selection.

`--cpu-surface-fast 0|1` (default `0`) selects the coherent read fast path.
With `1` a client read of a surface with no recorded write since its last
copy is served on the calling thread from that copy. The feature is opt-in,
as on `main` (#358). `0` queues every read for the renderer. A read that
needs a copy still waits. Measured in a race: no gain (#326).

`--cpu-surface-snapshot-fast 0|1` (default `0`) serves a snapshot request on
its calling thread when no recorded draw targets a range and each range lies
in one current surface that holds it fully, or in no surface. The client
repeats the check after the read. Other requests take the FIFO boundary
path. With `--cpu-surface-snapshot-fast 1`, the fast path prints the
`[CPUSURFACE_SNAPSHOT_FAST]` served and queued counts after each 4,096
requests it serves. This does not require `--profile-cpu-surfaces`.
Measured in a race: it serves 95 percent of the requests and does not
cut the frame time (#326). Game-free coverage:
[check_cpu_surface_snapshot_fast.py](../scripts/check_cpu_surface_snapshot_fast.py).

`--cpu-surface-stale OFFSETS` (comma-separated hex offsets, at most 4,
default empty) sets `RSX_CPU_SURFACE_STALE`. A listed surface may be read one
frame old. A read of a listed surface that holds a completed copy returns at
once on the calling thread with that copy. The renderer lands the copy of the
current frame at its next submitted batch and does not wait for the GPU. The
first read of a surface, a read during a layout change, a snapshot request and
each surface that is not on the list keep the coherent read. In MotorStorm
races list only the 64x64 HDR exposure target (`02A30480`). Its only reader is
`PostEffectsInstance::FrameStart`, which feeds one center half into a low-pass
filter and does not write the surface. Keep `01A80500` and `00A80500` off the
list: the deformation queries of issue 302 depend on the order of their writes
and reads, and the launcher refuses them. The option moves the exposure
feedback of a race by one frame; no frame time was measured with it.
`RSX_CPU_SURFACE_PROFILE=1` also prints `[CPUSURFACE_STALE]` kept, landed and
served counts. The launcher records the list. Game-free coverage:
[check_cpu_surface_stale.py](../scripts/check_cpu_surface_stale.py).

`--profile-cpu-surfaces` prints one `[CPUSURFACE_PROFILE]` line per request:
address, bytes, match and copy counts, and the times in QPC ticks (queue,
service, copy fence, packing). Use it to find slow requests. Turn it off
before measuring frame times.

`--profile-renderer-draws` needs `--profile-renderer`. It adds a GPU timestamp
pair to each draw and writes `rsx_draws.csv` next to `rsx_phases.csv` (at most
2,000,000 rows). The `rt0` to `rt3` columns are RSX surface offsets: a row
with `rt0` equal to a listed offset selects the draws into that surface. The
readback of a row is ready at the start of the next batch, and the timestamps
add overhead. Game-free coverage:
[check_rsx_draw_profile.py](../scripts/check_rsx_draw_profile.py).

Four more columns tell whether a draw has the GPU state of the previous
draw of the batch. `cmd` is a bit sum. Bit 1: the mid-batch snapshot sits
before the draw. Bit 2: a clear record sits before the draw. Bit 4: the
draw uses another sampler table. Bit 8: the draw uses another stencil
reference. Bit 16: the draw is the first use of a depth surface.
`vc_sig` and `fc_sig` are FNV-1a signatures of the vertex constant slot
(b0) and of the fragment constants (b1) of the draw. `fc_sig` is 0 when
the backend has no b1 buffer. `state_eq` is 1 when the row has no flag,
`cmd` is 0 and both signatures are equal to those of the previous row of
the file. The first row of a batch has `state_eq` 0. `barriers` is not
part of `state_eq`. Two draws with `state_eq` 1 differ only in the vertex
data that they read. The record reads the b0 slot (8224 bytes) and the b1
constants of each draw for the signatures.

`--spurs-kernel-notify 0|1` (default `0`) selects `SPURS_KERNEL_NOTIFY=1`.
The SPURS coordinator thread looks for new job demand once per period. With
the switch off, each period is a `Sleep(1)` call. With the switch on, the
coordinator waits on a high-resolution waitable timer until the fallback
deadline. The HLE calls that publish job demand or return a lane make the
timer expire at once. The fallback deadline counts in
`QueryPerformanceCounter` units. It ends after 1 ms and does not step with
the system tick (15.6 ms on this machine). Before this change the deadline
used `GetTickCount64`, which steps with the tick. Stores of the guest code
into the ready counts are not seen at once; the timed pass finds them. The
default clears an inherited value, and the launch record names the selection.
The switch changes no job order. Measured in a race with lifted jobs before
the timer change: no change (5.92 against 5.83 presents per second, median
frame 165.6 against 165.8 ms; run `20261123T234752.038668Z` against
`20261123T231436.539891Z`). The timer change has no measured run. Its
expected saving is small: the game calls `timeBeginPeriod(1)` at start, so
the tick in the game process can already be near 1 ms [INFERENCE]. The
marker waits do not come from the coordinator wake-up
([#327](https://github.com/robbe1912/motorstorm-mv-recomp/issues/327)).
Game-free coverage: [check_spurs_notify_wait.py](../scripts/check_spurs_notify_wait.py).

`--spurs-lanes N` (default `0`) sets `SPURS_LANES=N` with `N` from 1 to 6. It
replaces the lane count that the game requests for each SPURS instance (5 in
a race). Each lane is one host worker thread. The instance and
`cellSpursGetInfo` report the effective count. The log line of the
initialization shows both counts: `nSpus=6 requested=5`. Without the option
the launcher clears an inherited value, because it does not clear the
`SPURS_` prefix. The launch record names the key. More lanes shorten a marker
wait only when jobs are ready and no lane is free. In a race, the first
marker wait of the vehicle jobs has no free lane for 8.1 ms per frame while
particle jobs hold the lanes
([#327](https://github.com/robbe1912/motorstorm-mv-recomp/issues/327)).
Measured result: no clear gain. Clean runs with the CPU deformation buffer on,
by wall time: median dt 97.9, 100.1 and 91.6 ms in the windows 200, 300 and 390 s
with six lanes (`20261124T094720`), against 98.6, 98.9 and 96.1 ms with five
lanes (`20261124T065827`). Over the same race frames 1100 to 1400 (exe
`8856e66571f07c3e`): median 99.3 ms against 100.5 ms, p95 108.2 ms against
108.7 ms. Six lanes with the wait priority and the marker wake (exe
`62fadf7802bd24e4`, run `20261124T111736`): median 97.9 and 96.5 ms in the
ranges 1100 to 1400 and 1500 to 1800, against 103.6 to 108.5 ms in two control
runs, but p95 141.8 and 162.9 ms against 115.8 to 121.0 ms. Game-free coverage:
[check_spurs_lane_count.py](../scripts/check_spurs_lane_count.py).

`--spurs-wait-priority 0|1` (default `0`) selects `SPURS_WAIT_PRIORITY=1`.
The SPURS coordinator gives each free lane to the first workload that passes
its admission checks, from a round-robin cursor. With the switch on, the job
wait adapter tells the runtime the job list address of each marker wait of
the game. The coordinator tests the workload of that job list at the first
position of the scan of each free lane. The admission checks do not change,
so the other workloads run later. With the switch on, the coordinator prints
`[SPURS_WAIT_PRIORITY] waits=N boosted_jobs=M` at most one line per second.
Without the option the launcher clears an inherited value, because it does
not clear the `SPURS_` prefix. The launch record names the key. In a race,
the vehicle marker wait takes 28.6 ms per frame. The marker 15 wait holds
245 particle records against 13.6 vehicle records
([#327](https://github.com/robbe1912/motorstorm-mv-recomp/issues/327)).
Measured result (exe `62fadf7802bd24e4`, clean runs with the CPU deformation
buffer on, same race frames): no gain in the median, and long frames. Frames
1100 to 1400: median 104.4 ms against 103.6 and 106.0 ms in two control runs
(`20261124T100551`, `20261124T111041`); p95 163.4 ms against 115.8 and
118.9 ms. Frames 1500 to 1800: median 106.5 ms against 107.4 and 108.5 ms;
p95 169.8 ms against 119.4 and 121.0 ms. Frames above 150 ms in the two
ranges: 17 and 31, against 2 and 5 in the control run `20261124T111041`.
One run counts 114,616 waits and 96,657 boosted jobs (run `20261124T101255`).
Game-free coverage:
[check_spurs_wait_priority.py](../scripts/check_spurs_wait_priority.py).

`--spurs-marker-wake 0|1|2` (default `0`) selects `SPURS_MARKER_WAKE=1` or `2`.
A marker wait of the game reads the counters of its job list 64 times, then
sleeps 100 us in a high-resolution timer. On the build machine Windows wakes
the timer after 0.52 ms at least, so each cooperation is late by about
0.4 ms. With the switch on, the runtime calls a host hook after each commit
of a guest line. The job wait adapter keeps the lines of the waited job list
and signals an event when one of these lines commits. The wait blocks on the
event and on the timer, so a lost wake-up cannot hang. Value `2` signals only
when the committing thread reads the waited marker complete; a commit that
does not complete the marker does not wake the wait. A value that is not
`0`, `1` or `2` makes the adapter fall back to the guest wait and print an error
line. Without the option the launcher clears an inherited value, because it
does not clear the `SPURS_` prefix. The launch record names the key. In a
race, one cooperation takes 0.52 to 0.59 ms for a due of 100 us, and a
vehicle wait has 12 cooperations
([#327](https://github.com/robbe1912/motorstorm-mv-recomp/issues/327)).
Measured result (exe `62fadf7802bd24e4`, clean run with the switch on, the
wait priority on and the CPU deformation buffer on, run `20261124T102359`,
same race frames): no gain. Frames 1100 to 1400: median 106.1 ms, p95
131.6 ms. Frames 1500 to 1800: median 105.3 ms, p95 169.9 ms; 30 of 300
frames take more than 150 ms. That run has the wait priority on. Measured
alone (value `1`, exe `af9167f5`, run `20261129T211942` against the control
`20261129T203206` fifty minutes before, same options): race medians 73.1 /
49.6 / 47.9 ms against 72.3 / 50.7 / 47.9 ms at race 5:20, 20:35 and 35:50,
no change within 1.1 ms. The steps of the marker waits (the `cooperations`
count of the log line) rise from about 30 to about 150 per race frame: each
commit of a job of the waited list wakes the wait. Game-free coverage:
[check_spurs_marker_wake.py](../scripts/check_spurs_marker_wake.py) and, for
value `2`, [check_spurs_marker_wake_filter.py](../scripts/check_spurs_marker_wake_filter.py).

`--rsx-switch KEY=VALUE` (repeatable) sets one `RSX_*` switch of the runtime
that has no launcher option. Use it for a diagnostic arm. The key must start
with `RSX_` and must not be a key that the launcher sets. Without the option
the launcher clears every inherited `RSX_*` key. The launch record names each
switch. Example: `--profile-renderer --rsx-switch RSX_DEFORM_CAPTURE=1
--rsx-switch RSX_DEFORM_TARGETS=00A80500`.

The CPU deformation buffer
([#346](https://github.com/robbe1912/motorstorm-mv-recomp/issues/346)) has
three run modes. Each needs `--rsx-switch RSX_DEFORM_TARGETS=00A80500`.
Capture writes the paint draws to `rsx_deform_draws.txt`: add
`--profile-renderer` and `RSX_DEFORM_CAPTURE=1`. On removes the GPU reads of
the game: add `RSX_DEFORM_BUFFER=1`. The `cpu=` count of
`[native-depth-query]` grows with each read from the buffer. Shadow is the
proof of the mode on: add `RSX_DEFORM_BUFFER=1` and `RSX_DEFORM_SHADOW=1`.
The game still reads the GPU bytes. A `[DEFORM_SHADOW]` line compares the
painted columns with the GPU bytes once a frame. A `[DEFORM_WHEEL]` line
holds the four bytes of one depth read from the CPU copy and from the GPU.
The shadow lines stop after `RSX_DEFORM_LOG` frames (300).
A `[DEFORM_SHADOW] start` line marks the frame in that the private copies
start as the GPU bytes. That frame does not compare.
Each shadow line and wheel line ends with `t_ms`: the performance clock
of `rsx_phases.csv` in milliseconds. A run time is the value minus `t_ms`
of the first row of that file. The wheel lines start with the first
compare that found painted texels. The first painted texel of a run came
22 s after the first paint draw: use `--seconds 300` for a shadow run.
`RSX_DEFORM_DUMP=<frames>` writes the first frames with a difference to a
file: `rsx_deform_dump.bin` next to `rsx_phases.csv` (`--profile-renderer`),
else the file of `RSX_DEFORM_DUMP_FILE`. `RSX_DEFORM_DUMP_MIN=<k>` limits
the dump to frames with a largest difference of at least `k`. Use `2` to
catch a texel that differs by more than one. Without the switches the
runtime takes the GPU path.

`--fastmem-spin-detector 0|1` controls the spin detector of the PPU fast
memory reads. The default `0` sets `PPU_FM_SPINDET=0`: a plain read of the
lifted code stays inline. The launch record names the key. The value `1`
keeps the detector on; the launcher then clears an inherited
`PPU_FM_SPINDET`. With the detector off, a guest loop that spins on one
address gets no yield and no hot-spin report.

Measured on 2026-12-10 (build `w5-k`, exe `8862ab5ee11b`, replay of the race
start, one run per arm, last 1800 frames): 33.2 ms p50 with the detector on
against 20.4 ms with the detector off. The table is in section 9.3 of
`docs/research/RIDE_FRAME_BUDGET.md`.

`--fastmem-gate 0|1` controls the fast memory paths of the PPU lifted code.
The default `1` keeps them on. The value `0` sets `PPU_FM=0`: each guest
memory access of the lifted code then takes the out-of-line family
(`vm_read*`, `vm_write*`), and the launch record names the key. Without the
option the launcher clears an inherited `PPU_FM`. Use `0` for the control
arm of an A/B run of a fast memory change. Measured result (exe
`7142478743adb8f5`, race frames 70 to 370 s): `0` gives median 142.4 ms and
p95 229.1 ms. The default gives median 113.5 ms and p95 168.4 ms. Run
`20261124T181357.162518Z` against run `20261124T180146.290644Z`.

`--fastmem-count 0|1` turns on the call counter of the PPU fast memory
accessors. The default `0` removes an inherited `PPU_FM_COUNT`. The value
`1` sets `PPU_FM_COUNT=1`, and the launch record names the key. Each host
thread that calls an accessor reads the clock one time per 16384 calls. The
game log then gets one
`[PPU_FM_COUNT]` line per second for each thread with calls, then one line
with the sum of all threads. The line holds `seq`, `scope` (`thread` or
`all`), `slot`, `tid` (host thread id), `guest` (guest thread id, or 0 for a
thread without a guest context) and the calls of `read8` to `write64`. A
line with `scope=all` also holds `start`, `end` and `frequency` in QPC
ticks. The counter sends each access through the out-of-line family, so it
costs speed. Use it only to learn which accessor and which thread make the
calls. The class of a thread is not in the line. The `[thr]` lines of the
log give the name of a host thread id. Game-free coverage:
[check_ppu_fastmem_diet.py](../scripts/check_ppu_fastmem_diet.py).

`PPU_FM=0` in the environment sends each guest memory access of the lifted
code through the out-of-line family (`vm_read*`, `vm_write*`). The lifted
code then makes no fast access. Use it for an A/B run of a fast memory
change. Each other diagnostic key of the arm list of `ppu_fm_arm` does the
same.

`SPU_ATOM_EA=<address>` makes the stores of the lifted code take the
out-of-line family. The reads keep the fast path.

`--profile-ppu-waits` sets `PPU_WAIT_PROFILE=1`. Each call of a guest wait
(condition, semaphore, mutex, event queue, event flag) that lasts at least
1 ms writes one `[PPU_WAIT_PROFILE]` line to the game log: thread, kind,
object id, caller address, start, end and frequency in QPC ticks. Set
`PPU_WAIT_PROFILE_MIN_US=<microseconds>` in the environment to change the
shortest wait; `0` writes a line for each call. The profile adds two clock
reads per wait. Do not time a frame interval with it. Game-free coverage:
[check_ppu_wait_profile.py](../scripts/check_ppu_wait_profile.py).

`RSX_VP_COMPACT=1` lets the D3D12 VP path upload only the attribute slots
that the vertex program reads when it can identify all of them. The default
keeps all 16 slots so the fallback pipelines can still draw. See
[Compact VP vertex layout](VENDOR.md#compact-vp-vertex-layout-339).

`--rsx-switch RSX_VERTEX_WORKER=1` converts the vertices of larger array draws
on a helper thread. The default is off. `RSX_VERTEX_WORKER_SPIN` sets the
number of idle polls before the helper sleeps (default 2000). It does not
limit the renderer wait. See [Vertex helper thread](VENDOR.md#vertex-helper-thread).

`RSX_VP_RAW=1` turns on stage D0 of GPU-side vertex fetch. The default is
off. An indexed strip or fan that passes the admission rule then also
writes the raw bytes of its vertex arrays and a triangle index list next
to the upload of today. The GPU does not read them in D0. The switch adds
CPU time to each admitted draw, so do not use it for a frame-time result.
The first four batches print `[VPRAWFETCH]` counts: raw strip draws,
refused draws, raw bytes, index bytes, draws with 32-bit indices. See
[Raw vertex fetch region for indexed strips (stage D0)](VENDOR.md#raw-vertex-fetch-region-for-indexed-strips-stage-d0).

The draw merge of 535 group F is on by default. A draw whose state is equal
to that of the previous record (11 rules in order: record kind, triangle
multiples, layout, contiguous range, program, raster, targets, resources,
CPU surfaces, feedback, constants) joins that record, and the replay draws
the two as one draw. `RSX_DRAW_MERGE=0` turns the merge off: the renderer
then records each draw on its own, as before the port (the control of an
A/B). With `RSX_DRAWMERGE_LOG=1` (default off) the renderer prints one
proof line a second next to `[RSXPHASE]`:
`[DRAWMERGE] ms=<n> merged=<n> copies=<n> refused=<n>:<n>...`
`merged` is the number of draws that joined a record, `copies` the records
that wrote their own constant slot, and `refused` the draws that the merge
refused, by rule (11 counts). Without the log switch, no line prints. See
[Draw merge (535 group F ported)](VENDOR.md#draw-merge-535-group-f-ported).
Game-free coverage:
[check_rsx_draw_merge.py](../scripts/check_rsx_draw_merge.py).

`--submit-draws N` (default `0`, off) sets `RSX_SUBMIT_DRAWS`. The renderer then
submits the batch at the first draw boundary where it already holds `N` or
more draws, through the same nonpresenting capacity path. Smaller batches can
reduce the work that remains when a CPU read requests a recorded surface.
Reads stay coherent, and each extra batch costs one `render_frame` and one GPU
`N` is 16 up to the draw-record capacity in force (default 2048; see
`RSX_DRAWS` below); the runtime reports anything else once and leaves the cap off.
The launcher does not know that capacity, so it still records an `N` above it;
check stderr for `the cap is off`. Measured result (2026-11-26): one race run
with `N=256` is slower. It has a median of 94.8 ms and p95 of 152.3 ms. The
three runs without the cap have a median of 85.5 to 91.0 ms and p95 of 130 to
142 ms. The cap stays off.
The launcher clears an inherited cap and records the selection. Game-free
coverage: [check_rsx_submit_draws.py](../scripts/check_rsx_submit_draws.py)
and the cap case in [check_rsx_record_retire.py](../scripts/check_rsx_record_retire.py).

`--drain-overlap default|0|1` sets `RSX_DRAIN_OVERLAP` for `0` and `1`. With
`1` the renderer records the next batch while a submitted capacity batch
executes on the GPU. The GPU wait after the drain is skipped. At most one
batch stays in flight. The backend default is `0`: the drain stays serialized.
Measured result (2026-11-26), build `021a9dccf5bccc04`: three race runs with
the switch have a median of 79.2 to 84.6 ms and p95 of 121 to 123 ms. Three
runs without the switch have a median of 85.5 to 91.0 ms and p95 of 130 to
142 ms. p95 improves. The median gain is within the run-to-run spread. State
the switch with each frame-time result. See the measured result in
[VENDOR.md](VENDOR.md), section "Early submission for pending CPU reads".

`--rsx-switch RSX_BATCHES_IN_FLIGHT=N` lets the renderer submit a batch while
earlier ones still run. `N` is 1 (the default), 2 or 3. With 1 a submission
waits for the batch before it. The switch needs `--drain-overlap 1` and does
not work with `RSX_GPU_SCALE`; the runtime reports either case once and uses 1.
Each step above 1 adds one more segment to the vertex and constant upload
buffers. See [VENDOR.md](VENDOR.md), section "Batches in flight".

`--rsx-switch RSX_DRAWS=N` sets the draw-record capacity of one batch
(default 2048, the build value `PORT_RSX_MAX_DRAWS`). A full batch submits
through the capacity path. With the default, a race frame fills the batch two
or three times, and each fill costs one `render_frame` and one GPU retirement.
`N` is a power of two from 16 up to the build ceiling (`RSX_DRAWS_LIMIT`,
default 8192). The runtime reports anything else once and keeps the default
capacity. Unset, the switch changes nothing: the default path keeps the
2048-record batch and its allocations. The per-draw constant upload grows with
`N`: 8192 asks for about 176 MB against 44 MB. A larger batch delays the
read back of a CPU surface by up to `N` draws. Reads stay coherent.
`--submit-draws` stays in record units. Its upper bound is the capacity in
force. Game-free coverage:
[check_rsx_record_capacity.py](../scripts/check_rsx_record_capacity.py) and
[check_rsx_record_sizing.py](../scripts/check_rsx_record_sizing.py).

`--rsx-switch RSX_FP_DEPTH_EXPORT=1` lets a fragment program replace the
fragment's depth. A program whose `SHADER_CONTROL` word has the depth-export
bits (`0x0E`) writes `SV_DEPTH` from R1.z, the fp32 register, with either
colour-export width. The race needs it for the wheel dust clouds: a
two-instruction program copies the scene depth into the depth buffer of the
320x180 dust pass (`TEX R1.xyw` of the depth buffer read as A8R8G8B8, `DP3
R1.z` with 255/256, 255/65536 and 1/65536). Without the export that buffer
keeps the copy quad's constant 0.5, every dust sprite (depth about 0.99) fails
the `LEQUAL` test, and only the small full-resolution dirt specks remain.
About nine large material programs of the race also set the bits. Unset or
`0`, every program compiles byte for byte as before. On the race base with its
60 fps limit it measured -0.03 fps (4 v 4 races, p=0.49), uncapped -0.15 fps
(5 v 5, p=0.97; uncapped races vary by about 4.5 fps) on an i7-12700K with an
RTX 4070 SUPER.
Game-free coverage:
[check_rsx_fp_depth_export.py](../scripts/check_rsx_fp_depth_export.py).
`--rsx-switch RSX_DEPTH_READ_KEEP=1` keeps a sampled depth attachment a pixel
shader resource while consecutive records read it. Without it (the default)
every record that samples a depth attachment makes two transitions,
`DEPTH_WRITE` to `PIXEL_SHADER_RESOURCE` and back; in a race nearly every
main-scene draw samples the shadow map, so a frame made about 800 of them.
With the switch a run of readers makes one pair. The attachment returns to
`DEPTH_WRITE` before a record that does not read it, binds it as its DSV,
clears, or converts a depth alias, and after the record loop, so every batch
still ends with all attachments in `DEPTH_WRITE`. A D3D12 debug-layer race
reported no errors. Measured result (2026-12-16, i7-12700K + RTX 4070 SUPER,
7 v 7 race A/Bs, mean fps over the 90 s after the race HUD): +2.45 fps
(p=0.047; first 30 s +2.83, p=0.014) and, with the time warp ended at the
race loading screen, +1.53 fps (p=0.008; first 30 s +2.03, p=0.005).
Game-free coverage:
[check_rsx_depth_read_keep.py](../scripts/check_rsx_depth_read_keep.py).

`--spurs-marker-wake 0|1|2` (default `0`) selects `SPURS_MARKER_WAKE=1` or `2`.
A marker wait of the game reads the counters of its job list 64 times, then
sleeps 100 us in a high-resolution timer. On the build machine Windows wakes
the timer after 0.52 ms at least, so each cooperation is late by about
0.4 ms. With the switch on, the runtime calls a host hook after each commit
of a guest line. The job wait adapter keeps the lines of the waited job list
and signals an event when one of these lines commits. The wait blocks on the
event and on the timer. If another thread owns the event or event creation
fails, the wait uses the timer. Value `2` signals only when the committing
thread reads the waited marker complete; a commit that does not complete the
marker does not wake the wait. A value that is not `0`, `1` or `2` makes the
adapter fall back to the guest wait and print an error
line. Without the option the launcher clears an inherited value, because it
does not clear the `SPURS_` prefix. The launch record names the key. In a
race, one cooperation takes 0.52 to 0.59 ms for a due of 100 us, and a
vehicle wait has 12 cooperations
([#327](https://github.com/robbe1912/motorstorm-mv-recomp/issues/327)).
Measured result (one machine, i7-12700K + RTX 4070 SUPER, exe `c45ff520ed9c4e4d`, idle-vehicle race, window 100 to 130 s, 6 interleaved races per arm): 859.2 presents per 30 s with the switch on against 815.5 off (+5.4 percent; every race with the switch above every race without). The vehicle wait drops from 8.49 to 7.48 ms per presented frame and the PVS wait from 5.13 to 4.79 ms; main thread CPU is unchanged. Runs and setup: [#327](https://github.com/robbe1912/motorstorm-mv-recomp/issues/327). Game-free coverage:
Measured alone on a second host (value `1`, exe `af9167f5`, run `20261129T211942` against the control `20261129T203206` fifty minutes before, same options): race medians 73.1 / 49.6 / 47.9 ms against 72.3 / 50.7 / 47.9 ms at race 5:20, 20:35 and 35:50, no change within 1.1 ms. The steps of the marker waits rise from about 30 to about 150 per race frame. Game-free coverage of value `2`: [check_spurs_marker_wake_filter.py](../scripts/check_spurs_marker_wake_filter.py).
[check_spurs_marker_wake.py](../scripts/check_spurs_marker_wake.py).

`--spurs-lanes N` (default `0`) sets `SPURS_LANES=N` with `N` from 1 to 6. It
replaces the lane count that the game requests for each SPURS instance that
requests more than one lane: the job instance of a race requests 5. A race also
creates a one-lane instance; it keeps its single lane. Each lane is one host
worker thread. The instance and `cellSpursGetInfo` report the effective count,
and the initialization log line shows both counts: `nSpus=6 requested=5`.
Without the option the launcher clears an inherited value, because it does not
clear the `SPURS_` prefix. The launch record names the key. More lanes shorten
a marker wait only when jobs are ready and no lane is free: in a race, the
first vehicle job of a wait often finds every lane in a particle run
([#327](https://github.com/robbe1912/motorstorm-mv-recomp/issues/327)).
Measured result (one machine, i7-12700K + RTX 4070 SUPER, one EXE, idle-vehicle
race, window 120 to 150 s, 8 alternating races per arm after one warm-up race;
the tree also carried #360 and #361, with `RSX_VP_COMPACT=1`, the task pool and
the marker wake on in both arms): six lanes 1004.4 presents per 30 s (969-1035)
against five lanes 957.5 (923-997), +1.56 fps +/- 0.40 SE, one-sided
permutation p = 0.0008. The vehicle wait drops from 5.95 to 4.96 s per 30 s and
the PVS wait from 5.00 to 4.27 s (no overlap in either); main thread CPU per
present rises from 15.2 to 16.0 ms. An earlier late-race run at about 10 fps
(median frame about 95 ms) showed no clear gain. Game-free coverage:
[check_spurs_lane_count.py](../scripts/check_spurs_lane_count.py).

`--spu-task-pool 0|1` (default `0`) selects `PS3RECOMP_SPU_TASK_POOL=1`.
Without it, every async SPU task dispatch creates a new host thread with a
256 MB stack reservation; in a race the Havok SPU image alone starts about
four tasks per frame, and each new thread commits its stack pages again.
With it, a task goes to an idle pool thread when more pool threads are idle
than tasks are queued for them, and gets a new pool thread otherwise, so a
task never waits behind another. Pool threads keep the 256 MB reservation
and exit after 2 s idle. On Windows a pool thread sets the stack guarantee
once and, after every task, drops its stack from the lock-line reserver set,
as a task thread does when it exits. Without the option the launcher clears
an inherited value, and the launch record names the key.
Measured result (one machine, i7-12700K + RTX 4070 SUPER, exe `6f74b6df855236d2`, built from a local tree that also carries #360 with compact vertex upload on; idle-vehicle race, window 120 to 150 s, the same exe with the switch on and off, three rounds of 8 alternating races per arm): 956.6 presents per 30 s with the pool against 939.6 without (+0.57 fps, standard error 0.24, one-sided permutation p = 0.012); each round favoured the pool (+0.49, +0.47 and +0.74 fps). In the check race 10,000 tasks ran on 13 created threads. Game-free coverage:
[check_spu_task_pool.py](../scripts/check_spu_task_pool.py).

`--spu-fingerprint-cache 0|1` (default `0`) controls the per-thread exact-byte
cache for SPU workload fingerprints (`spu_fingerprint_cache.h`). The default
`0` removes an inherited `SPU_FINGERPRINT_CACHE` and leaves the cache off. The
value `1` sets `SPU_FINGERPRINT_CACHE=1`, and the launch record names the key.
Each cache hit compares all bytes of the buffer against an owned per-thread
snapshot before it reuses the hash (buffers of 4 to 256 KiB, up to 32 entries
and 4 MiB per thread). See
[VENDOR.md](VENDOR.md#exact-spu-fingerprint-cache-issue-172) for design details.
Game-free coverage:
[check_spu_fingerprint_cache.py](../scripts/check_spu_fingerprint_cache.py).

`--spu-inplace-merge 0|1` defaults to `0`. The launcher clears inherited
`SPU_INPLACE_MERGE*` values. Explicit `1` sets `SPU_INPLACE_MERGE=1` and
`SPU_INPLACE_MERGE_IMAGES=211`. The launch record records the selected keys.
This is a scheduling experiment, not hardware DMA semantics. An eligible
write-back skips unchanged 16-byte chunks. A changed chunk still overwrites
all 16 bytes, including competing PPU writes. Learned keys have no guest
allocation lifetime, so address reuse can apply the policy to a different
object. Do not enable this as a general correctness fix.

The curated runtime selectively carries the reviewed own-fork corrections.
See [VENDOR.md](VENDOR.md#in-place-job-write-back-merge-365) for exact
provenance, retained game-side differences and the focused fixture command.
The game-free checks do not establish full gameplay or performance acceptance.


Use identical cache targets, validation and profiling settings for comparisons.
Retention validates every uploaded face with full XXH3; the reference retains
its sparse source checksum. Complete hashing has a measurable cost. Verify the
actual selected mode, allocations, evictions and bytes in `[TEXRESIDENCY]`, plus
the exact executable identity; a requested option is not execution evidence.
The new cache remains experimental pending native race observation and matched
measurements. Use the existing normal menu route and resource/ownership guards.

The restored native visibility operation uses explicit `--native-visibility 0|shadow|1` during runs. The default `0` overrides inherited `MS_NATIVE_VISIBILITY`; nonzero choices require a matching `--native-visibility` build and recorded executable identity. Shadow/native preserve the original operation fallback and real completion. Treat shadow results and operation timings separately from gameplay frame-rate acceptance.

Build with `--native-particle-collisions` and select
`--native-particle-collisions 0|shadow|1`. The default `0` overrides inherited
`MS_NATIVE_PARTICLE_COLLISIONS`; nonzero modes require the matching capability
and executable identity. The build binds the lifted loop function `0xA87C`
of SPU image 213. A wrapper of the adapter entry takes its symbol. The entry
runs the standalone typed particle-box operation at the first entry of the
loop and keeps the lifted preparation, epilogue, DMA, queue publication and
marker commit. Mode 0, a loop re-entry and each unsupported state run the
renamed lifted function. Shadow runs the lifted loop and the kernel on two
copies of the caller and aborts on
`NATIVE_PARTICLE_COLLISION_SHADOW_MISMATCH`. Count the
`[native-particle-collision] mode=` line, the `completed=` lines (first run,
then each 1024 runs) and the `fallbacks=` lines (first 16, then each 4096;
`reason=` names the decline). Shadow and stage timings do not establish
frame-time acceptance. See [the operation contract](NATIVE_GAME.md#particle-box-collision-batch-337).
In race run `20261126T214201.306612Z` of 2026-11-26 (build `7a6af3d406deb5c2`,
ports native) the entry completed 532,480 batches that held 60,941 particles
in total, and the run ended with `fallbacks=135168`. The typed operation
declines a batch with an unsupported number. [INFERENCE] The batches that
hold particles are declined and run lifted, so the port has no gain in the
game. This is a reading of the counters, not a traced fact.

Build with `--native-particle-random` and select
`--native-particle-random 0|shadow|1`. The default `0` overrides inherited
`MS_NATIVE_PARTICLE_RANDOM`; nonzero modes require the matching capability and
executable identity. The build binds the lifted functions `0x170D0` (run) and
`0x17248` (init) of the random generator of SPU job image 213 (local store
`0x170D0` to `0x17258`). Wrappers of the adapter entries take their symbols.
Native writes the registers r2 to r11, the seed at `0x174A0` and the generator
state at `0x17DD0` to `0x17E70`, then returns to r0. Mode 0 and each
unsupported state run the renamed lifted function. Shadow runs the lifted
function and the kernel on two copies of the caller, compares the whole local
store and all registers, and keeps the original result. A difference aborts
on `NATIVE_PARTICLE_RANDOM_SHADOW_MISMATCH`; an invalid mode aborts on
`NATIVE_PARTICLE_ERROR`. Count the `[native-particle-random] mode=` line, the
`calls=` lines (first call, then each 4096 calls) and the `fallbacks=` lines
(first decline, then each 4096 declines; `reason=` names the decline). These
lines do not establish frame-time acceptance.

Build with `--native-particle-thresholds` and select
`--native-particle-thresholds 0|shadow|1` during runs. The default `0`
overrides inherited `MS_NATIVE_PARTICLE_THRESHOLDS`; shadow and native require
the matching capability and executable hash in the adjacent build identity.
Shadow checks the complete context against original instruction execution;
native uses the guarded typed scan. Unsupported inputs retain interpretation,
and original particle publication and completion remain in place. Inspect
`[native-particle-threshold]` mode, completed, compared and fallback counters
to verify actual coverage. Shadow checks add substantial diagnostic work;
use native/reference modes for subsequent timing and keep the settings matched.

Build with `--native-vehicle-update` and select
`--native-vehicle-update 0|shadow|1` during runs. The default `0` overrides
inherited `MS_NATIVE_VEHICLE_UPDATE`; shadow and native require the matching
capability and executable hash in the adjacent build identity. The build
binds the lifted function `0x11FE0` of SPU image 219 (`spuvehicle`) and adds
the native kernel `vehicle_update.c`. The kernel is the native form of the
vehicle update from `0x11FE0` to its return address `0x20CE0`. It is
bit-exact on the 211 dumped jobs. An unknown module, a pending interrupt, a
stall or a PM service keeps the lifted code. A reservation of the context and
the walk-in span of the policy mode do not keep it: the job context of the
game holds both. Mode 1 prints
`[native-vehicle-update] completed=N compared=N fallbacks=N mismatches=N` at
the first call and then each 256 calls. Each refusal prints
`[native-vehicle-update] ORIGINAL fallback=N reason=<reason>` for the first 8
refusals and then each 4096th, and runs the lifted function. Shadow runs the
lifted code on the live context and the kernel on a copy. It ignores
reservation loss from peer writes, but compares the other state. A difference
counts and prints `NATIVE_VEHICLE_UPDATE_SHADOW_MISMATCH`; the first four of
the process also write the entry state with both results to
`temp/vehicle-shadow/`.
Measured state (2026-11-27): on the 211 dumped jobs the kernel takes 0.416
of the lifted time (117 us less per job). It covers each lifted function
that the jobs run inside its bracket. In the game the kernel changes the
vehicle marker waits little. Two diagnostic runs of one build with the wait
profile (last 60 s of each run) show the waits at `0x8AC670` at 15.99 ms
per frame with the kernel in mode 1 (run `20261127T143401.294991Z`) and at
17.24 ms per frame in mode 0 (run `20261127T143808.157833Z`). The race
medians of the 25:105 s window are 72.9 ms and 74.4 ms. That points to the
dispatch of each job on its lane as the limit of the wait, not the compute
of the job. The dispatch cost is not measured.
The 0.416 is a measurement on a loaded host.
These lines do not establish frame-time acceptance.

Build with `--native-particle-kernel` and select
`--native-particle-kernel 0|shadow|1` during runs. The default `0` overrides
inherited `MS_NATIVE_PARTICLE_KERNEL`; shadow and native require the
matching capability and executable hash in the adjacent build identity.
The build binds the lifted function `0x12030` of SPU image 213
(`spuparticlesystem`) and adds the native kernel `particle_kernel.c`.
The kernel is the native form of the command interpreter. It starts at
`0x12030` and ends at the return address in `$lr` (`0x15530` or `0x16558`).
Each refusal runs the lifted function. The reasons are changed code, a call
outside the lifted call bracket, a different return address, a context
policy, a list stall or a saved interrupt state, a pending event or a
reservation, a PM service, a local store probe, or a local store watch.
A kernel that stops before its return also runs the lifted function.
Mode 1 prints `[native-particle-kernel] completed=N compared=N fallbacks=N
mismatches=N` at the first call and then each 256 calls. Each refusal prints
`[native-particle-kernel] ORIGINAL fallbacks=N reason=<reason>` for the first
refusal of each reason and then each 4096th refusal of that reason.
Shadow runs the kernel on a copy and the lifted code on the live context.
The game state comes from the lifted code. The compare does not read the
local store address, the step counter, `wi_prev_pc`, the volatile registers
`r3` to `r79`, a reservation loss by a peer, or the `SPU_EVENT_LR` bit. A
difference counts and prints
`NATIVE_PARTICLE_KERNEL_SHADOW_MISMATCH`; the program runs on. The first
four differences, and the first four with 16 bytes or more, also write the
entry state with both results to `temp/particle-shadow/`.
Measured state (2026-11-27): the replay is bit-exact on 34 pairs. On the
8 dumped jobs the kernel takes 0.777 of the lifted time over the whole job
on a quiet host (lifted 2643 us, kernel 2054 us; the target is 0.700). A
bench on a loaded host on the same day gave 0.684. Three race runs with the
vehicle kernel and this kernel in mode 1 have medians 72.3, 70.4 and
70.2 ms; mode 0 has 71.8, 72.0 and 77.8 ms (build `80537dd7`). That is
inside the run-to-run spread. Keep the
mode at `0`. A shadow run with that build showed a difference in 5.8
percent of the calls, in registers `r3` to `r14` only (PS3). The lifted
path of the game runs the native collision leaf (0xA700) in place of the
lifted loop, and that leaf writes only its result registers. So the compare
does not read `r3` to `r79`. Run PS4 (build `22bf84eb`,
`20261127T142932.484998Z`): 210943 comparisons, 0 mismatches. From that
build on each leaf option keeps its own mode: before, the first adapter
that read its option set the mode of all three leaves.
These lines do not establish frame-time acceptance.

Build with `--native-pvs` and select `--native-pvs 0|shadow|1` during runs.
The default `0` overrides inherited `MS_NATIVE_PVS`; shadow and native
require the matching capability and executable hash in the adjacent build
identity. The build binds the lifted function `0x4030` of SPU image 210
(`spupvs`) and adds the native kernel `pvs_kernel.c`. The kernel is the
native form of the job main. It starts at `0x4030` and ends at its return.
Each refusal runs the lifted function from its start. A kernel that stops at
a lifted function that it does not hold is also a refusal. The adapter then
puts the changed local store pages back first. The other reasons are changed
code, a context policy, an interrupt state, a pending event, an interpreter
span, a PM service, a local store probe, an owned stop list, and a resident
overlay. Each refusal prints
`[native-pvs] entry=<address> fallback=N reason=<reason> pc=<pc>` for the
first 8 refusals and then each 4096th. The counters line is
`[native-pvs] calls=N kernel=N returns=N stops=N stop_interrupt=N ...` at the
first call and then each 4096 calls of the native mode and of the shadow mode.
It counts the kernel runs, the returns from the job main and the stops of the
kernel by stop reason. The reference mode prints no counters line.
`stops == kernel` means that each kernel run hands the code to the lifted
drain before the job main returns. Set `MS_NATIVE_PVS_STOP_LOG=1` to
print the stop sites below each counters line:
`[native-pvs] stop site=<address> reason=<name> events=<mask> count=N`, the
largest count first. The table holds the first 64 distinct rows. The names
are `interrupt`, `defer`, `test`, `lifted`, `state`, `leaf` and `other`.
`other` is a stop without a reason. The summary line
`[native-pvs] stop sites=N other=M` follows the table. The event mask is a
sample after the kernel run. `001` is the tag update event, `002` the DMA list
stall notification and `400` the lost reservation. Shadow runs the kernel and
the lifted code on
two copies of the context. It keeps the result of the lifted copy. A
difference prints `NATIVE_PVS_SHADOW_MISMATCH`. The run goes on. These lines do
not establish frame-time acceptance.

Build with `--native-visibility-batch` and run with
`--native-visibility-batch 1` to try the debug-US batch classifier.
Use `--native-visibility-batch shadow` to run the kernel beside the lifted
code and compare each batch. Use `--native-visibility-batch 0` for a
reference run with the same executable.
The batch runs after input DMA for a recognized image and caller. It leaves
the original epilogue and completion in place. A batch that may reach a
16 KiB output PUT uses the original interpreter path (reason `flushing batch`).
The other refusals of the batch check have the reasons `empty batch` (no
record) and `batch layout` (a buffer outside `0x27010..0x3AFFF`, an overlap or
a count above its limit). The job places its buffers after its fixed data, at an
address that differs from track to track.
The batch build binds the lifted function `0x88F8` of SPU image 210. Mode 1
prints `[native-visibility-batch] completed=N compared=0 fallbacks=0` at the
first native run and then each 1024 runs. An unsupported state prints
`[native-visibility-batch] ORIGINAL fallback=N reason=<reason>` (the first 8,
then each 4096) and runs the original. Shadow mode prints
`[native-visibility-batch] SHADOW compared=N` at the first comparison and then
each 16384. The size test needs 96 bytes of stack above the batch buffers.
Shadow mode ignores its saved stack pointer only when all four words match
the entry register and the native code leaves the slot unchanged.
Shadow mode aborts on
`NATIVE_VISIBILITY_BATCH_SHADOW_MISMATCH`.
In the same race run the batch completed 145,408 native runs with
`fallbacks=4684` (reason `flushing batch`), so 96.9 % of its calls ran the
kernel.
The same opt-in also clears the recognized job's workspace natively before
its original constructors and input DMA. Set `MS_NATIVE_VISIBILITY_INITIALIZE=0`
before launching to retain just that initialization loop for a comparison.
The launcher records this inherited selector in the run identity.
The opt-in also prepares recognized aligned occluder objects natively after
input DMA. It preserves the original next-object DMA, sorting and completion.
Unsupported geometry retains the interpreter. Set
`MS_NATIVE_VISIBILITY_OCCLUDERS=0` to retain this stage for a same-executable
comparison; the inherited selector is recorded with the other native options.

`--native-occluders 1` (`MS_NATIVE_OCCLUDERS`, default `0`) runs two parts of
each visibility job of a `--native-visibility-batch` build in native code. It is
for builds that run the lifted jobs. The two leaves above serve the interpreter.

- The occluder stage, `0x4C80` of SPU image 210. The lifted stage gets four
  tables for each body with DMA commands and computes one value at a time. The
  native stage reads them from main memory, computes four values at a time and
  leaves the same bytes in the local store.
- The test of each chosen occluder behind each other one, `0xF084` to `0xF337`.
  The job does nothing with its result, so the native form goes past it.

The first entry of the adapter prints one line,
`[native-occluders] mode=0`, `mode=1` or `mode=shadow`. It prints also with the
switch off: the line is the proof that the wrapper is bound. At a normal exit
of the process the adapter prints one line with the totals,
`[native-occluders] exit completed=N fallbacks=N tests_skipped=N`, then
` shadow_compared=N` in shadow mode only, then one line
`[native-occluders] exit fallbacks=N reason=<reason>` for each reason with a
count. `completed` counts the runs of the native stage. `tests_skipped` counts
the lifted tests that mode 1 does not run. A ride that the guard of `run.py`
ends (`--seconds`, a stop marker) terminates the process and prints no exit
line.

The first native run and each 65536th print
`[native-occluders] completed=N fallbacks=N`. A run that the native stage does
not take prints `[native-occluders] ORIGINAL fallback=N reason=<reason>` (the
first 8 of each reason, then each 4096) and runs lifted. Each reason is one
line. The adapter refuses with `local-store ownership`, `interrupt state`,
`run state`, `pending event`, `local-store watch`, `caller`, `stack`,
`allocator` and `code`. The native stage refuses with `float mode` (no FMA3
or no held SPU float mode), `body list` (no body, more than 144 bodies, or
another plane table), `buffer address` (the allocator gives no buffer inside
the local store), `body counts` (a body without a face, an edge or a corner,
or with more than 45 corners), `face or edge index` (a face names an edge, or
an edge a corner, that is not there) and `memory page` (a table of main memory
is unknown to the DMA code so far). `--native-occluders shadow` runs the lifted
parts, compares the whole local store with the native result and stops the
process at a difference (`NATIVE_OCCLUDERS_SHADOW_MISMATCH`). A lifted stage
that does not return to its caller (an interrupt handler or a stop inside it)
counts as a fallback with the reason `lifted stage did not return`.

`scripts/check_native_occluders.py` checks both parts with authored bodies and
the guard of `run.py`. It exits with code 3 on a host without FMA3: the stage
fixture did not run there. `scripts/run.py` refuses `--native-occluders 1` or
`shadow` on a build without `--native-visibility-batch` with the line
`[native-occluders] this build has no native visibility batch; the lever does
nothing` and exit code 2.

A profile may use a `kind: luminance_occupancy` secondary check for an animated
preview, with explicit `luma_below`, `min_fraction` and `max_fraction` bounds.
Every observed reference must qualify. The check cannot replace a primary
button/target screen; independent text matching and owned completed-frame
checks remain required. Validate real loaded/unloaded/distant/wrong-screen
cases, preserve reference provenance, and inspect graphics separately: a
readiness predicate is not graphics acceptance.


## Native marker-wait timing

`--profile-job-waits` records each completed native marker wait with its guest
caller, queue object, physical owner, threshold, actual final minimum, thread,
polls/cooperations and QPC start/finish/frequency. It selects native wait mode
and records `MS_NATIVE_JOB_WAIT=1` and `MS_NATIVE_JOB_WAIT_PROFILE=1` in the owned
launch packet. The launcher clears inherited values for both selectors.

Admission uses the selected executable's adjacent identity. New builds record
`native_job_wait_profile` alongside `native_job_wait`. Preserved earlier builds
are admitted when their native wait is enabled and their recorded adapter hash
matches the reviewed profiling implementation. Explicitly disabled capabilities
and unknown older implementations require a matching rebuild.

The actual adapter checks clock failures and reports original/reference fallback
separately. Formatting happens after the measured wait completes. Preserve that
logging overhead in the measurement conditions. Joining these QPC spans to job
capture requires equal clock frequency and qualified queue/job lifetimes.
A completed wrapper span supplies the actual wait interval and threshold;
selected-job ownership and an exclusive frame-critical producer remain separate
proof obligations under issue 219.

## Dialogs of a diagnostic build

The game is a debug build and links the debug CRT. Without a setting, each
assertion, each invalid CRT parameter and each heap check of that runtime opens
a modal dialog and stops its thread until a person clicks it. An owned run has
nobody at the window.

- `src/main.cpp` calls `motorstorm::no_dialogs()`
  (`src/motorstorm/no_dialogs.h`) first. The game writes each report to
  stderr, and the run directory keeps it in `native.err`. Windows Error
  Reporting shows no box for the game.
- Start each test program through `python scripts/quiet_run.py --timeout
  <seconds> -- <command>`. The command runs on a private desktop, so its
  dialogs are invisible. A command that blocks on a dialog ends at the time
  limit with exit code 124. The output then names the windows of the command.
  `quiet_run.py` passes stdout, stderr and the exit code of the command through
  unchanged.
- A test program that links the debug CRT includes `motorstorm/no_dialogs.h`
  and calls `motorstorm::no_dialogs()` first in `main`.

Check: `python scripts/quiet_run.py --timeout 900 -- python
scripts/check_no_dialogs.py`. It compiles a fixture with the debug CRT and
rejects 2 mutants of `main` and 3 mutants of the header.

## Compare arms over the same race frames

A window by wall time compares runs of different speed at different race
positions: a faster run is further in the race at the same second. The race
start is the first frame after which 50 frames each take more than 40 ms in
`frames.csv`. Compare the same frames after that frame. Skip the first 1000
race frames: two control runs of one executable differ by 33 ms in the median
there (143.5 and 110.6 ms, runs `20261124T100551` and `20261124T111041`).
Frames 1100 to 1400 and frames 1500 to 1800 gave medians within 12 ms for five
runs with the same options class.

State the median and the p95 of each range. The goal needs a p95 within
20 percent of the median, so count the frames above 150 ms too.

## Profile-guided optimization

The options `--pgo-generate` and `--pgo-use` need this order: generate
build, one run, merge, use build. Add the options of the baseline build to
each build command. The example uses `--optimize` only.

```powershell
python scripts/project.py build --optimize --pgo-generate temp/pgo
python scripts/run.py --seconds 600
$llvm = "C:\Program Files\Microsoft Visual Studio\2022\Community\VC\Tools\Llvm\x64\bin"
& "$llvm\llvm-profdata.exe" merge -o temp/pgo/default.profdata (Get-ChildItem temp/pgo/*.profraw)
python scripts/project.py build --optimize --pgo-use temp/pgo
```

The launcher removes an inherited `LLVM_PROFILE_FILE`. For a generate
build, it sets the variable to `<dir>/%p.profraw`, and `launch.json`
records the value. The run then writes one raw profile for the game
process into the directory of the build. Every other build leaves the
variable unset, so no run writes a profile by accident. Use one run that
reaches the race frames of the comparison as the profile input. The use
build records the SHA-256 of
`default.profdata` in `build_identity.json`. A merge over the directory
also collects the raw profiles of earlier runs; remove them first when the
profile must come from one run. `--lto` combines with each mode, for
example `build --optimize --lto --pgo-use temp/pgo`.

A generate build writes its raw profile every 10 seconds from the frame
clock (`src/pgo_profile_flush.h`). The launcher ends a run with
`TerminateProcess`, so the exit hook of the profile runtime does not run.
The profile of a run holds the counters up to the last write, and a run
that ends inside the first 10 seconds leaves an empty file. An ordinary
build has no reference to the profile runtime.
`python scripts/check_pgo_profile_flush.py` covers both forms.

## Hardware budget of a run

`--target-profile deck` runs the game inside the budget of a Steam Deck. A user
process can apply part of that budget on a larger host. `scripts/target_profile.py`
holds the code and `python scripts/check_target_profile.py` covers it.

|Limit|Steam Deck|What the option applies|What stays open|
|---|---|---|---|
|CPU cores|4 cores, 8 threads|Affinity to 4 physical cores with their SMT siblings (`--target-cores`, default 4)|Cache size per core|
|CPU speed|about half the clock of a desktop core per thread|A job hard cap on the sum of the CPU time of the game: 8 threads / `--target-cpu-scale` / machine processors, in percent of the machine (default scale 2.0)|One thread alone keeps the host speed|
|Memory|16 GiB shared by system, CPU and GPU|A job commit limit of `--target-memory-gib` GiB (default 8)|The GPU memory of the host stays separate|
|GPU|8 CU RDNA 2, about 4 to 6 times slower than an RTX 3080|Nothing. A clock lock needs administrator rights (`nvidia-smi -lgc`)|GPU time, memory bandwidth, present timing|

`launch.json` holds the applied limits in `target`: profile, core count, logical
processors, CPU share in percent, memory limit in bytes. Every twelfth second
`resources.jsonl` adds `gpu_memory`: dedicated GPU memory of the game in bytes, 0
when it uses none, absent when the host has no GPU counter.

The default `--target-profile none` applies no limit and records `target: null`.
A budget that cannot be applied stops the game at once. No process stays behind.

### Stops of the hard cap

The defaults apply three limits to the game process. Affinity binds it to 4
physical cores with their SMT siblings. The CPU hard cap allows 8 host threads
divided by `--target-cpu-scale` (default 2.0), which is 33 % of 12 logical
processors, so 3.96 host threads. The commit limit is 8 GiB.

In the race the game asks for 5.03 to 5.17 host threads, so the demand is above
the cap. When a job reaches its hard cap, Windows stops all its threads until the
end of the scheduling interval. The interval measured 593.7 ms. One stall per
interval lasts 140 to 148 ms, which is 23 % to 25 % of the interval.

The last 60 seconds of the two runs of 2026-12-07 give 29.96 FPS, p50 24.8 ms and
p99 183 ms. Each frame above 50 ms in that window is a cap stall: 102 frames in
one run, 101 in the other. Without the stall frames the same window gives p50
24.8 ms, p99 32 to 35 ms and max 39 to 46 ms. The open item that the front page
already records, "The long tail stays open", is these stops. The memory limit
does not bind: the game reaches 2.14 GiB of the 8 GiB limit.

A cap below the demand stops the job for (1 - cap / demand) of each interval. Use
a cap only to model a budget of N host threads, and state that number with the
result. `--target-profile deck --target-cores 4 --target-memory-gib 8 --target-cpu-scale 1.0`
gives a cap of 8.04 host threads, so the affinity alone limits the game. That
models the 4 cores with SMT of a Steam Deck. It does not include the slower clock
of the Deck.

## Bounded job timeline capture

Issue #219 uses the opt-in capture build and an independently observed replay
profile. Configure with `python scripts/project.py build --optimize
--optimize-renderer --depth-observer --capture-jobs`. The selected executable must
record capture and queue-wrapper capabilities. Lifted SPU inputs and all three
toolkit observation options are required. A subsequent ordinary build explicitly
turns those capture options off.

Never time a capture build. Its capture filter stays on the SPU path for the
whole run and keeps every SPU job in the interpreter
([#345](https://github.com/robbe1912/motorstorm-mv-recomp/issues/345)). The
launcher refuses `--native-owned-jobs` on a capture build. The runtime prints
one line when `SPU_NATIVE_OWNED_JOBS=1` is set and the jobs stay interpreted:
`[spu] SPU_NATIVE_OWNED_JOBS=1 has no effect: <cause> keeps every SPU job
interpreted (#345)`. The cause is a capture build or the first SPU trace option
that is set (`SPU_TRACE`, `SPU_LS_WATCH`, `SPU_PCHIST` and others). For timing,
build without `--capture-jobs` and pass `--native-owned-jobs --jobmod-header-fnv`.
Report the frame-interval spread with every FPS number: the median and the
95th percentile of `dt` in `frames.csv`. An average hides uneven motion.

Run with `--capture-jobs --job-capture-seconds 0.1 --menu-replay <private-profile>`
and the selected native-depth, diagnostic and resource settings. The inherited
`MS_JOB_CAPTURE_DIR` and `MS_JOB_CAPTURE_EXECUTION_PCS` are cleared. The launcher
creates its own `job-capture` directory, waits for `[job-capture] armed`, then
performs the screen-gated menu-start route. Reference `--original-intro` runs use
an original-start profile and its observed intro action. After the target,
exclusive `open` and `snapshot` signals produce `timing.json` and `snapshot.bin`. Explicit stop,
resource, replay, acknowledgment and timeout failures retain their actual outcome.

Capture builds record `job_capture_queue_history=true`. The controller reports
`queue_history=1` and retains initialization/reset calls from startup in the same
bounded buffer. Publication, atomic, execution and scheduler events wait for
`open`. Downstream queue filters still apply. Earlier capture builds retain their
recorded scope. Use valid `open_before_qpc`/`open_after_qpc` bounds in
`timing.json` to distinguish startup lifecycle history from measured-window work.
The earliest record can precede the requested interval. Retain and check buffer
loss counters across both phases.

Retain launch/final metadata, original logs, selected build identity, timing,
snapshot and offline summary together. The snapshot uses native ABI/schema 8,
raw context/entry-LR values, a partial reservation horizon and explicit coverage
counts. Check clock validity, exclusions, pending records, loss, call-ID exhaustion
and inline-path gaps before interpreting a queue generation. Measure observer
overhead before a coordinated title capture. Wrapper return and marker progress
require separate evidence to establish genuine job completion.


Add `--job-capture-execution-pc <PC>` for each selected raw source or target PC
to retain execution observations touching those values. Up to 32 aligned SPU
PCs in `0..0x3fffc` are accepted. Omitting selection keeps full execution
capture. Selection requires the admitted build identity's
`job_capture_execution_filter` capability. The launcher records the canonical
PC list and `MS_JOB_CAPTURE_EXECUTION_PCS`; the controller freezes it before
installing producers and reports the count in its armed acknowledgment.

Selection affects execution events while atomic, scheduler and queue-call
capture retain their existing gates. Rejected execution events contribute to
the saturating exclusion counters. Unknown raw zero PCs may match selected zero;
retain event validity flags when interpreting that match. Keep launch metadata
with the snapshot because selected PCs describe intentional coverage exclusions.
All existing loss, partial-window, ownership and completion qualifications apply.


Policy-state capture copies the running/store slots, physical lane, module data,
three raw policy records, preferred r0/r3/r4/r5 values and dispatcher bytes at each
admitted policy execution event. Capture builds record `job_capture_policy_state`
and startup reports `policy_state=1`. Select raw PC `0x3094` to observe the original
job-call boundary alongside the output/cleanup/marker PCs. The supplemental
`policy` record retains its execution event and clock bounds around sequential
copies. Only private `ls_store` backing is copied. Null/external backing and
invalid clock bounds have explicit flags. Check original dispatcher identity and
record/lane semantics offline before joining job ownership. Concurrent DMA and
unobserved inline control paths still require lifetime/coverage qualification.

Schema 7 adds module identity at an interpreted dispatcher call from `0x3094`.
The inspector validates private backing, aligned module base, the existing SDK
header span and the exact declared entry before reading the bounded image.
It records the 48-byte header, up to 64 entry bytes and the SDK registry's existing
64-bit fingerprint over the declared image minus its 32-byte trailer. Module
status distinguishes unavailable base, invalid header and wrong entry. Capture
builds record `job_capture_module_identity`. The copy clock bounds include the
fingerprint calculation, so this diagnostic cost accompanies each observation.

Larger policy records increase bounded recorder memory. Retain the matching
decoder with each capture. Existing schema-5 and schema-6 evidence uses preserved
decoders and decoded artifacts. Current module-fingerprint title validation and
its overhead measurement remain pending.

## SPU job dump

`--job-dump <image>:<entry>[:<max jobs>[:<every n-th job>]]:<directory>`
sets `SPU_JOB_DUMP` of the runtime. The launcher removes each inherited
`SPU_` key, so an environment variable alone does not reach the game. The
directory must be inside `temp/` of the worktree. One run with the dump
writes the input files of the oracle for a native port of one SPU job. The
dump is off by default.

- `image` is the id of the job module image. `entry` is the local store
  address of the job entry, decimal or `0x` hex. `210:0x16270` is the PVS job.
- `max jobs` stops the dump after this number of jobs. The default is 64.
  `every n-th job` dumps one entry of a context in `n`. The default is 1.
  `directory` is the output directory. The dump makes it when it does not
  exist. The rest of the value is the directory, so a drive letter works.
- A job starts at the entry address inside the image span. It ends at the
  next entry of the same context, when the policy module selects the next
  workload, or at the exit of the process. The exit flush writes the open
  jobs. A run that another process kills can lose the open job of a lane,
  at most 6 files.
- One file holds the local store at entry, the exit points, the local store
  of the last exit, and the bytes of each DMA transfer. A file is about
  520 KB without DMA bytes. Lock-line atomics and mailbox writes have no
  record.
- A job stays open until the next entry on its lane. Its DMA records after
  the last exit point come from the later work of the lane. The time from the
  entry to the last exit point is the duration of the job. The `spu` field of
  the header is 0 for each SPURS lane; the host thread id tells the lane.
- The title scene makes about 100 PVS jobs a second. A dump of jobs of the
  race needs `every n-th job`. `400:50` gives about 130 jobs of the title
  scene, then 2 jobs of each race frame.
- The dump costs memory and disk time per job. Do not time a run with the
  dump.
- The launcher rejects a malformed value and a directory outside `temp/`
  before it starts the game. An invalid value that reaches the runtime ends
  the process with exit code 2. The log holds the message
  `SPU_JOB_DUMP must be`. The launch record names the switch.

Example for the PVS job: `--job-dump 210:0x16270:400:50:E:/<worktree>/temp/jobdump/pvs`.
`python scripts/spu_job_dump.py <directory>` prints one line per job. Add
`--dma` for the DMA records. The check is
[check_spu_job_dump.py](../scripts/check_spu_job_dump.py).

## Sampling profiler

`PS3_SAMPLE=<ms>` starts the sampling profiler of the runtime. The launcher
passes `PS3_SAMPLE`, `PS3_SAMPLE_MAIN`, `PS3_SAMPLE_DUMP` and
`PS3_SAMPLE_CHAIN` through. The
profiler is off without `PS3_SAMPLE`: no thread starts, no report prints
and no file opens. A value of 0 gives 5 ms.

- One round samples each thread of the process. The round suspends all
  the threads, reads the program counter of each and resumes the threads.
  The fixture of the check measures about 30 us per thread.
- The interval is the period of the rounds on a fixed grid. Round n starts
  at start + n * interval on the clock of `QueryPerformanceCounter`. A
  high-resolution waitable timer ends each wait. A round that ends after
  its due time starts at the next point of the grid. The samples of a late
  round do not burst.
- `PS3_SAMPLE=1` holds 1 ms with one sampled thread. `PS3_SAMPLE=5` holds
  5 ms with 16 sampled threads. The interval holds within 10 percent on a
  host where other processes do not take the processors.
- `PS3_SAMPLE_MAIN=1` samples the boot thread only. A sample in runtime
  code then counts for the nearest lifted return address on the stack of
  the thread.
- The reports print to the log at 0.5 s, 1 s, 2 s, 4 s, 8 s and then every
  10 s. The report format does not change.

`PS3_SAMPLE_DUMP=<path>` writes one text line per sample to the file. The
file opens once at the start of the profiler. Its lines reach the disk at
each report. The directory of the file must exist. Put the file inside
`temp/` of the worktree. Example:
`PS3_SAMPLE=2 PS3_SAMPLE_DUMP=E:/<worktree>/temp/runs/<run>/samples.txt`.
`PS3_SAMPLE_CHAIN=<frames>` (1 to 32) adds the call chain of each sample to
its line. Each round copies the top of each thread's stack while it is
suspended and walks the copy after the resume. The walk stops when the copy
holds no further frame.

One line has these fields:

```
t_us=<microseconds since process start> tid=<host tid> gt=<guest tid or 0> pc=0x<address> kind=<guest|host|ntdll|other> name=<function or bucket or ->
```

- `t_us` is the time at the start of the round. All lines of one round
  have the same `t_us`.
- `tid` is the host thread id. `gt` is the guest thread id. It is 0 for a
  host thread without a guest thread.
- `pc` is the program counter of the suspended thread, 16 hex digits.
- `kind` is `guest` for lifted guest code, `host` for the main module,
  `ntdll` for `ntdll.dll`, and `other` for any other module or an address
  without a module.
- `name` is `func_<address>` for a PPU function and `spu<image>_LS_<address>`
  for an SPU body. It is `<module file>+0x<bucket>` for other code, or `-`
  when no module owns the address. The bucket is the offset of the program
  counter in the module, in units of 16 bytes.
- `chain` follows `name` when `PS3_SAMPLE_CHAIN` selects a frame count. It
  lists the callers of the sampled code from the inside out, apart by `|`.
  A name is the lifted guest function of a return address, or
  `<module file>+0x<offset>` with the exact offset in the module. The field
  is absent when the stack of the thread was not available or a read of it
  failed. A parser must
  read `name` up to the first space.

Overhead rule: a profiled run is not comparable with an unprofiled run.
The suspension of the threads and the work of the profiler thread change
the frame time. The profiler thread runs at time-critical priority, so a
busy game thread does not delay a round. Compare frame times only between
runs with the same profiler switches, or between runs without the
profiler.

The check is [check_sampler_pacing.py](../scripts/check_sampler_pacing.py).
`python scripts/check_sampler_pacing.py --mutants` on Windows x64 builds
`scripts/fixtures/sampler_pacing.c` against
`vendor/ps3recomp/runtime/ppu/ppu_sampler.h`. The fixture runs 1 s at 1 ms
with one thread and at 5 ms with 16 threads. It asserts the interval, the
line count, the flush at each report and the record format. Run it on a
host where other processes do not take the processors. A busy host delays
the sampler thread. The check reports the host load with a failure.
