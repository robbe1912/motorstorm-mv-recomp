# Running and capturing

After [setup/build](BUILDING.md), use:

```powershell
python scripts/run.py --seconds 600
python scripts/run.py --seconds 600 --capture-havok
python scripts/run.py --seconds 600 --capture-havok-only
```

Each invocation creates a unique temp/runs/UTC_TIMESTAMP with launch.json, stdout/stderr logs, resources.jsonl, frames.csv, pad.txt and final.json after closure. Launch identity includes EXE/ELF hashes, PID/create_time and capture profile. It uses configured isolated userdata and mutes host audio. `--capture-havok` activates existing hooks if present plus graphics/audio probes and sparse RSX capture. `--capture-havok-only` enables the existing Havok observer without those additional probes. The flags are mutually exclusive; empty output does not prove those boundaries executed.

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
until a nonempty presenting batch; it spends neither the scheduled nor burst
budget on the drain. Raw diagnostic capture remains the backend default
(unset or `RSX_CAP_SCREEN_ONLY=0`). This changes capture selection only, not
rendering, submission order or guest presentation. A presenting manifest still
requires successful-Present/error checks and semantic image inspection.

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

For a renderer timing trial, add `--profile-renderer` to the normal launcher.
It enables the existing CPU phase counters and GPU timestamp queries, retaining
`rsx_phases.csv`, `[PERF]`/`[RSXPHASE]` logs and the exact timing environment in
launch/final records. It does not enable the broad Havok/asset capture profile.
Queries add overhead and do not establish exclusive guest CPU cost. Match GPU
results to their reported `gpu_frame`, and distinguish nonpresenting batches
from completed display intervals in `frames.csv`.

For CPU boundary timing without the per-draw GPU queries, set `PERF=1` in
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
`scripts/native_window.py` performs read-only checks; it sends no input or focus
commands. `scripts/check_native_window.py` rejects the real hidden-window trial.

The correction addresses the prior mistake of reporting visibility from a PID.
Trial `20261011T151137.499215Z` had an owned hidden window; the regression rejects
that state. After explicit showing in the D3D12 backend, muted no-input trial
`20261011T153310.991243Z` recorded a visible owned window at 0.157 s and ended
at its 12 s duration guard. This verifies launch readiness only. The inherited
hide mechanism was not traced, and this run does not verify menu or race rendering.

Inherited probes are cleared; development SPU_PM_INTERP=1 remains. Six known pre-menu wedge probes are zeroed: SPU_WP, SPU_PM_GATE_TRACE, SPU_PM_RETIRE_GUARD, SPU_PM_PC_RESUME, SPU_PM_FLOW_RESUME, SPU_PM_YIELD_RESUME. Probe-off boots both clean/instrumented menus; individual guilty knob is not isolated. FLOW_FSDBG=1 correlated with early resourcesystem 938 fatal and is omitted. Hooks alone were exonerated for this pre-menu wedge, not permanent stability.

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

CPU surface dependency diagnostics use `scripts/run.py --profile-cpu-surfaces`.
This explicitly enables and records the existing `RSX_CPU_SURFACE_PROFILE=1`
backend diagnostics after inherited RSX settings are cleared. Each completed
request reports absolute QPC timestamps, client/renderer IDs, exact-range
matches, clean hits, copies, bytes, and disjoint queue/service/copy/fence phases.
Use matches and copies to distinguish stale page dispatches from required GPU
synchronization before changing ownership or waits. Per-request timing and log
I/O perturb execution; keep these captures separate from performance comparisons.
The option changes no readback, completion, error or deadline behavior.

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
is checked first. Use `mode: "contrast"` for colored or fading intro captions:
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

Replay validates the target identity before launching, checks PID/create-time/executable/PAD_FILE ownership before writes, waits for fresh internal frames and input receipts, refuses unknown screens, and stops on timeout/error. An observed target is not a graphics or gameplay verdict. Do not request repeated manual navigation for an established checkpoint or jump directly into a guest scene. `scripts/native_pad.py --help` describes the one-step gated interface; `python scripts/check_menu_replay.py` tests the rejected blind recipe, wrong screens, ownership and observed-state progression without game bytes.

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

Pass `--jobmod-dispatch-log` to select and record `SPU_JOBMOD_DISPATCH_LOG=1` (default off; diagnostic). `spu_indirect_branch` then logs the first 16 and every 64th transfer per worker into a claimed job span that a lift serves, as `[pm-jobmod] DISPATCH ... resolver=lift`. Transfers the resolver misses (`resolver=MISS->interp`) always log. With lift hits logged, a MotorStorm race writes about 875,000 of these lines, and the SPU threads wait on stderr and the C runtime's stream lock. Any value other than unset, `0` or `1` aborts. [check_spu_native_owned.py](../scripts/check_spu_native_owned.py) covers the switch.

Pass `--jobmod-header-fnv` as well to select and record `SPU_JOBMOD_HEADER_FNV=1` (default off). The staging matcher then also identifies a job image by the span its C0DEC0DE header declares (image minus the 0x20 trailer), once per burst. Without it, a job the policy module loads with tail padding never matches its registered identity and runs interpreted; the MP3 job objects (ids 217/218) are loaded this way. A header match logs `[pm-jobmod] header identity`. [check_spu_jobmod_identity.py](../scripts/check_spu_jobmod_identity.py) covers the matcher with authored images.

Pass `--pm-native-services` with `--native-owned-jobs` to select and record `SPU_PM_NATIVE_SVC=1` (default off). Native jobs call job manager services with `bisl` into the policy module's text, and under policy interpretation those services otherwise run in the interpreter. [spu_pm_services.cpp](../src/motorstorm/spu_pm_services.cpp) registers MotorStorm's job manager entries and the LS code ranges they reach. A call from compiled job code runs the lifted service while those ranges in LS equal the pristine text, copied from guest memory and checked against its fingerprint; the ranges stay admitted to the owned gate until the call's bracket ends, and every other owned-gate condition still applies. A LS mismatch logs `[pm-svc] LS ... differs` and that call stays interpreted. `SPU_PM_SVC_VERIFY=1` (diagnostic, set by hand) instead runs each call interpreted while recording its channel operations and their LS effects, replays the lifted service on a private context and LS fed those results, and logs `[pm-svc] VERIFY MISMATCH` if the operations, registers, pc or LS differ. [check_spu_pm_services.py](../scripts/check_spu_pm_services.py) covers admission, scope and the verifier with authored guest code.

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

`RSX_CPU_SURFACE_FAST=1` lets a client thread serve reads of current surface
copies when no recorded surface write waits for submission. The default uses
the renderer queue. Game-free coverage:
[check_cpu_surface_fast_read.py](../scripts/check_cpu_surface_fast_read.py).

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

`RSX_VP_COMPACT=1` lets the D3D12 VP path upload only the attribute slots
that the vertex program reads when it can identify all of them. The default
keeps all 16 slots so the fallback pipelines can still draw. See
[Compact VP vertex layout](VENDOR.md#compact-vp-vertex-layout-339).

`--submit-draws N` (default `0`, off) sets `RSX_SUBMIT_DRAWS`. The renderer then
submits the batch at the first draw boundary where it already holds `N` or
more draws, through the same nonpresenting capacity path. Smaller batches can
reduce the work that remains when a CPU read requests a recorded surface.
Reads stay coherent, and each extra batch costs one `render_frame` and one GPU
retirement. `N` is 16 up to the build's draw-record capacity (`PORT_RSX_MAX_DRAWS`,
default 2048); the runtime reports anything else once and leaves the cap off.
The launcher does not know that capacity, so it still records an `N` above it;
check stderr for `the cap is off`. Measured result: none. No run yet.
The launcher clears an inherited cap and records the selection. Game-free
coverage: [check_rsx_submit_draws.py](../scripts/check_rsx_submit_draws.py)
and the cap case in [check_rsx_record_retire.py](../scripts/check_rsx_record_retire.py).

`--spurs-marker-wake 0|1` (default `0`) selects `SPURS_MARKER_WAKE=1`.
A marker wait of the game reads the counters of its job list 64 times, then
sleeps 100 us in a high-resolution timer. On the build machine Windows wakes
the timer after 0.52 ms at least, so each cooperation is late by about
0.4 ms. With the switch on, the runtime calls a host hook after each commit
of a guest line. The job wait adapter keeps the lines of the waited job list
and signals an event when one of these lines commits. The wait blocks on the
event and on the timer. If another thread owns the event or event creation
fails, the wait uses the timer. A value that is not `0` or `1` makes the
adapter fall back to the guest wait and print an error
line. Without the option the launcher clears an inherited value, because it
does not clear the `SPURS_` prefix. The launch record names the key. In a
race, one cooperation takes 0.52 to 0.59 ms for a due of 100 us, and a
vehicle wait has 12 cooperations
([#327](https://github.com/robbe1912/motorstorm-mv-recomp/issues/327)).
Measured result (one machine, i7-12700K + RTX 4070 SUPER, exe `c45ff520ed9c4e4d`, idle-vehicle race, window 100 to 130 s, 6 interleaved races per arm): 859.2 presents per 30 s with the switch on against 815.5 off (+5.4 percent; every race with the switch above every race without). The vehicle wait drops from 8.49 to 7.48 ms per presented frame and the PVS wait from 5.13 to 4.79 ms; main thread CPU is unchanged. Runs and setup: [#327](https://github.com/robbe1912/motorstorm-mv-recomp/issues/327). Game-free coverage:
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

A profile may use a `kind: luminance_occupancy` secondary check for an animated
preview, with explicit `luma_below`, `min_fraction` and `max_fraction` bounds.
Every observed reference must qualify. The check cannot replace a primary
button/target screen; independent text matching and owned completed-frame
checks remain required. Validate real loaded/unloaded/distant/wrong-screen
cases, preserve reference provenance, and inspect graphics separately: a
readiness predicate is not graphics acceptance.
