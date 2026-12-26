# Work tracking

The [job timeline checkpoint](research/NATIVE_JOB_TIMELINE.md) now includes
default-OFF atomic, SPU execution and SPURS admission/worker observations. The
game binding, analyzer and measured capture overhead remain required before
the next coordinated run; these hooks alone establish no FPS improvement.

[GitHub issues](https://github.com/robbe1912/motorstorm-mv-recomp/issues) are the authoritative atomic todo list. This page describes how to use it; it does not maintain a second backlog.

The goal is stable 60 FPS in a race on Windows DX12 through normal PLAY.
One frame has a 16.7 ms budget. The Steam Deck target is at least 30 FPS
with correct driving physics. A desktop CPU limit does not test the Deck GPU,
memory bandwidth or power limit.

## Steam Deck priorities

Use the Deck to choose race performance work. On Proton, automatic GPU clocks
can leave the race waiting for the GPU. Use a matched fixed-clock diagnostic to
expose the CPU cost, then qualify the result under the intended user settings.
A fixed-clock diagnostic is not a requirement for the user.

- Target a complete render workload. Most measured GPU work runs in batches
  before Present, and CPU costs span guest FIFO processing and host draw
  recording. Use [render pass attribution (#333)](https://github.com/robbe1912/motorstorm-mv-recomp/issues/333)
  to identify an ordered group of draws and its game producer. Measure a
  bounded race window by pass; the full per-draw trace did not reach the
  race HUD on the Deck. Then compare a direct native submission of that
  group with the original FIFO path. Require fewer CPU commands or GPU draws,
  identical draw order and outputs, and lower fresh frame time.
- Keep [fenced batch overlap (#233)](https://github.com/robbe1912/motorstorm-mv-recomp/issues/233)
  separate from work reduction. Preserve producer fences, feedback, surface
  versions and resource lifetimes. Short Deck windows did not show a large
  CPU readback dependency. Remove a queue wait only when the replacement
  owns every resource that remains in use.
- Defer [GPU vertex decode (#232)](https://github.com/robbe1912/motorstorm-mv-recomp/issues/232)
  until measurements cover compact decode and show a material cost. The
  Deck diagnostic timed about 1.6 ms per fresh frame in vertex copies.
  The color-target-only smoke run also did not establish a gain. Do not
  repeat either change as the next race performance trial.
- Test the [30 Hz simulation (#341)](https://github.com/robbe1912/motorstorm-mv-recomp/issues/341)
  separately from rendering. Fixed Havok ticks do not fix input staging or
  camera presentation. The game applies new vehicle inputs after the Havok
  update. A [Deck timer probe](research/VEHICLE_STEP_RATE.md#deck-timer-schedule-with-player-inputs)
  completed the same number of world ticks at 5, 30 and 60 Hz. It did
  not control presents or match the grid pose. Match the starting state,
  then compare input receipt, wheel unlock and the effective half-step
  inputs under different present cadences before changing force constants.

## How to choose the next performance change

Use the same race replay and build settings for the reference and the change.
Rank complete game operations by their effect on fresh frames and by CPU time
per simulated second. Check race start, driving and crashes separately.
Do not start a switch sweep or tune a leaf function without evidence that it
limits one of these workloads.

For example, [vehicle batches (#327)](https://github.com/robbe1912/motorstorm-mv-recomp/issues/327)
must deliver the vehicle state to the game without submitting the same work
to SPURS. First compare all outputs against the original. Then count jobs
that publish native results during the ride. An enabled option, a shadow
comparison or a shorter wait alone does not show that the replacement works.

Before reporting a gain, alternate at least five matched runs per path.
Report the range, median, slow frames and worst fresh frame. Check CPU work,
GPU time and simulation progress. Reject a result that moves the wait to
another thread, drops physics steps or changes game speed. Compare grip and
movement with the 30 Hz reference when presentation rate changes.

## Earlier race measurements

The previous race median was 75 to 78 ms
(three runs, `e789dafb`, 2026-11-26). In two interleaved rounds on
2026-11-27, the control (`22bf84eb`) had median present intervals of
72.0 and 76.1 ms over race seconds 25 to 75. The lane and Havok changes
(`71d95e44`) gave 75.6 and 73.9 ms with the task pool off, and 78.6 and
76.7 ms with four pool threads. The runs do not establish a gain.
Keep the pool off. These are present intervals, not fresh game-frame times.
The Havok image `spu_0001_at_00F06000` relifted with `--auto-functions` (154 to 910 lifted functions; gate: per-instruction split proof with 0 defects; guard: `scripts/check_spu_tree.py`; recipe: [SPU tree relink](WORKTREES.md#spu-tree-relink)) cut the Havok step wait of the main thread from 25 ms to 5.5 ms per frame in both interleaved rounds of `8e179e7e` on 2026-11-28, with the scene equal to the control. It did not change the race frame time: the host RSX thread bounds the frame, so a shorter wait of the main thread does not give a shorter frame. The code is still lifted guest code, not a native replacement.

Use screen-gated normal PLAY. Cap new runs at 155 seconds. For a short
race capture, stop after the observed HUD plus the required sample time.
Check that the complete race-time window is present before comparing runs.
Use [the measured job producer (#155)](https://github.com/robbe1912/motorstorm-mv-recomp/issues/155)
to select the next replacement and [native acceptance (#27)](https://github.com/robbe1912/motorstorm-mv-recomp/issues/27)
to judge the result. Vulkan and retail mstream remain parked.

The [modern-engine scheduling comparison](research/NATIVE_SCHEDULING.md) maps
the current persistent workers, policy execution, marker waits and renderer
handoffs to Unreal/Godot task mechanisms. It selects a visibility-job
publication-to-completion timeline before choosing between admission changes
and a complete typed native batch; adding workers alone is not that migration.
The [Deck visibility wait measurements](../README.md#visibility-wait) do
not support prioritizing that replacement over the renderer.
The [job-timeline checkpoint](research/NATIVE_JOB_TIMELINE.md) records the
bounded recorder, verified original descriptor/hint/marker bindings and opt-in
actual atomic and admission observations. Game job identities and a live
timeline remain issue 219's next gates.

For each replacement, bind the actual workload and its inputs, outputs, ownership and completion ordering; implement the game operation directly with native data and execution; compare against the retained original behavior; then validate normal PLAY and frame times. Keep the interpreter as a migration bridge and correctness reference for work that has not yet been replaced. Interpreter optimization alone does not establish progress toward the native source architecture. Reusable toolkit corrections still follow the fork-first modular and combined workflow in [vendor provenance](VENDOR.md); game implementations belong in this repository.

Each issue has a bounded work unit, a completion test, dependencies, target and priority. Read its canonical evidence before changing code, including [the original native Havok failure (#1)](https://github.com/robbe1912/motorstorm-mv-recomp/issues/1) when following that dependency. A successful build, reference gameplay or unrelated control capture cannot close a native acceptance issue.

- [P0: immediate native blockers](https://github.com/robbe1912/motorstorm-mv-recomp/issues?q=is%3Aissue+is%3Aopen+label%3A%22priority%3A+P0%22).
- [P1: native correctness and playable-race work](https://github.com/robbe1912/motorstorm-mv-recomp/issues?q=is%3Aissue+is%3Aopen+label%3A%22priority%3A+P1%22).
- [P2: performance, reproducibility and final verification](https://github.com/robbe1912/motorstorm-mv-recomp/issues?q=is%3Aissue+is%3Aopen+label%3A%22priority%3A+P2%22).
- [Conditional branches](https://github.com/robbe1912/motorstorm-mv-recomp/issues?q=is%3Aissue+is%3Aopen+label%3A%22status%3A+conditional%22) are pursued only when their stated condition is proven.
- [Parked work](https://github.com/robbe1912/motorstorm-mv-recomp/issues?q=is%3Aissue+is%3Aopen+label%3A%22status%3A+parked%22) requires explicit direction to resume. Creating an issue does not unpark it.

Choose one ready issue, preserve input/build identities, and finish its bounded evidence or correction before opening another work unit. If a task exposes another seam, create a concrete follow-up and link the dependency instead of silently broadening the original issue. Close only with the declared proof and remaining limits; include code/PR references when applicable.

For the current malformed native selection scene, [graphics evidence](research/GRAPHICS_AUDIO.md)
records the AA layout correction and its remaining acceptance limits.
[Translation methods](research/TRANSLATION.md) records read-only REA queries of
the existing named Ghidra project, including incomplete function coverage.
Reuse that project for focused producer/caller questions; a successful query
or replay target does not close the graphics or playable-race issue.

For the optimized normal-PLAY freeze, the [native main-thread evidence](research/HAVOK_REFERENCE.md#native-physics-completion-wait-2026-10-13)
identifies the physics-completion condition wait in both retained dumps.
Bind its worker completion release and outstanding job state before changing
semantics. The [offline reference state](research/TRANSLATION.md#read-only-rpcs3-checkpoint-decoding-2026-10-13)
has individual routine anchors and a validated PPU map, but a different main
wait/checkpoint. Neither finding closes #13 or reopens an exonerated span.

The [constraint-consumer capture](research/HAVOK_REFERENCE.md#constraint-consumer-and-task-slot-exhaustion-2026-10-13)
binds seven queued entries to a consumer whose task creation exhausts all 128
enabled slots. [#71](https://github.com/robbe1912/motorstorm-mv-recomp/issues/71)
now targets the actual task-exit lifecycle and slot recycling; distinguish a
genuine destruction request from ordinary async entry return before a fix.

The initial native acceptance requires an observed race through normal PLAY, original main-menu assets displaying normally and stable 60 FPS on DX12 at game start. A race at 30 FPS is a checkpoint on the way, not the goal. Preserve driving, opponents, audio and saves as further verification requirements. A diagnostic checkpoint or present/title counter does not satisfy acceptance; report interpreter coverage and remaining migration work alongside performance.

Original binaries, assets, firmware, generated guest code, keys, dumps and captures stay local. Issue/PR comments may contain source changes, hashes, identities and non-payload findings; follow the [source boundary](REPOSITORY.md) and [operating rules](OPERATIONS.md).

Historical closed reference findings and scoped exclusions remain in [Havok/reference](research/HAVOK_REFERENCE.md) and [parked mstream](research/PARKED_MSTREAM.md). The closed top-right flashing defect is reopened only on a reproduced regression. Required PM interpretation remains a development dependency until compiled semantic parity or a validated native workload replacement removes that dependency; never blindly disable it. [Setup](BUILDING.md) owns target/architecture facts; research pages own evidence.

## Recovery checkpoint (2026-10-15)

The 2026-10-15 resume after storage cleanup is complete.
[Issue 104](https://github.com/robbe1912/motorstorm-mv-recomp/issues/104)
closed the single observed intro skip. The restored usable build, draft-stack
disposition and private tooling limits are recorded in
[native workflow](NATIVE_WORKFLOW.md). Sampler97/PR98 is explicitly
unaccepted and stays off combined; restoring the earlier baseline was never
a claim that race/graphics DoD is achieved.
