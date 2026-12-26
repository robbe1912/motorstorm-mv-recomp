# MotorStorm Monument Valley native recompilation tooling

Work in progress: Windows runner, translation tools, a modified [ps3recomp](https://github.com/sp00nznet/ps3recomp) runtime and growing handwritten native x86 game operations for MotorStorm 1. This repository distributes source glue and documentation; game binaries, assets, firmware, generated guest code, keys, saves and captures stay local.

![MotorStorm Monument Valley native recompilation in-game race](docs/images/ingame-race.jpg)

## Current status and measured framerate

### Steam Deck hardware

Build `0c88838a42b6` ran at 1280×720 through Proton 10 and D3D12 on RADV VANGOGH.
Five pairs used the same executable, warm shader cache and full throttle without steering.
Each row shows the median of five runs. Brackets give the range of run medians.
The reference schedules native vehicle jobs through SPURS. Direct mode runs them in a host batch.

| Race phase | Reference frame time (ms) | Direct frame time (ms) | Reference / direct GPU (ms per frame) | Reference / direct CPU (s per simulated s) | Frames over 33.33 ms (reference / direct) |
|---|---:|---:|---:|---:|---:|
| Start | 103.73 [96.28–110.70] | 94.89 [91.70–97.38] | 54.50 / 50.97 | 4.28 / 4.06 | 144 of 144 / 155 of 155 |
| Driving | 98.80 [89.99–108.76] | 92.49 [76.88–97.35] | 57.59 / 52.28 | 4.29 / 4.13 | 147 of 147 / 163 of 163 |
| Wreck at one fifth speed | 56.52 [41.65–97.02] | 48.92 [43.08–91.54] | 38.31 / 33.38 | 22.28 / 21.39 | 248 of 253 / 258 of 265 |

Direct mode did not show a consistent driving gain. The car paths and draw counts varied.
The world ran at about 30 ticks per second. It reported no dropped time after GO.
Driving produced only 9.67 and 10.50 fresh frames per second respectively.
This does not verify grip, smooth camera motion or a playable race.

A fresh frame includes all renderer batches up to a new displayed flip.
GPU times use the matching batch IDs. CPU waits overlap GPU work.
From one to seven seconds after GO, 478 fresh frames remained after excluding each screenshot
and the following frame. None met 33.33 ms. The median of the ten run means was 97.89 ms
per frame, including 53.87 ms of GPU work.

#### Race start with a fixed GPU clock

Five more pairs used the reference scheduler on the same Deck at 15 W.
Each pair alternated the order of two restarts in one process.
The test measured three seconds from the first verified race HUD after each restart.
The table shows medians and ranges across runs. GPU time is the mean per run.

| GPU control | Fresh frame median (ms) | GPU time (ms) | Fresh FPS | Frames over 33.33 ms |
|---|---:|---:|---:|---:|
| Automatic | 92.58 [89.57–94.89] | 46.81 [45.24–49.67] | 10.77 [10.50–10.94] | 158 of 158 |
| Fixed at 1040 MHz | 58.42 [57.10–60.23] | 16.39 [16.33–16.55] | 15.83 [15.68–16.55] | 239 of 239 |

Automatic control held the GPU at 200 MHz for about 79% of the samples.
At 1040 MHz the fastest fresh frame took 46.19 ms. The worst took 102.40 ms.
Excluding screenshots and the next frame left 164 frames. None met the target.
The world ran at 29.80 to 30.39 ticks per second at 1040 MHz.
These short tests do not establish sustained performance or correct vehicle motion.

A separate CPU profile at 1040 MHz covered 47 fresh frames.
The same thread processed RSX commands between submissions (25.98 ms per frame),
prepared draws (16.43 ms) and recorded D3D12 commands (9.85 ms).
Of 2,229 user CPU samples on that thread, 1,000 fell between submissions.
The GPU wait took 6.09 ms per frame. GPU execution overlaps CPU work.
The renderer must do less work in sequence to reach 30 FPS.

The five 1040 MHz runs give a way to rule out small changes. For each of the
164 fresh intervals without a screenshot or its next frame, subtract one
phase across all batches. Keep every other cost unchanged. These are estimates,
not results from a faster build.

| Phase removed in the estimate | Remaining frame time, median of run medians (ms) | Range (ms) | Frames at or below 33.33 ms |
|---|---:|---:|---:|
| GPU drain | 52.36 | 49.86–53.79 | 0 of 164 |
| Draw preparation | 42.31 | 41.22–42.87 | 0 of 164 |
| Command recording | 48.27 | 47.25–50.33 | 0 of 164 |

Even eliminating an entire phase in this table misses the Deck target.
The next renderer change must address both the work between batches and
the work inside `render_frame`. [Issue 233](https://github.com/robbe1912/motorstorm-mv-recomp/issues/233)
describes the resource and readback rules for overlapping batches.
Do not subtract GPU execution from CPU time. They already overlap.

#### Latest matched renderer comparison

Five alternating pairs compared `a879ce3882e7` with `d647531735cb`.
Both builds used direct vehicle batches at 15 W. Each run measured two
three-second windows after the game accepted throttle at a race restart.
Ten of ten runs reached the race and completed both windows. The loaded
race restarted without repeating bike and track selection.

| GPU control | Baseline fresh FPS | Candidate fresh FPS |
|---|---:|---:|
| Fixed at 1040 MHz | 17.60 [17.44–17.88] | 18.09 [18.01–18.35] |
| Automatic | 11.14 [10.97–11.86] | 11.27 [11.14–11.61] |

Brackets give the range across the five runs. The candidate skips
subviewport tracking when it is disabled. It improved all five pairs at
1040 MHz. Automatic GPU control showed no measurable gain. The world
clock stayed near 30 Hz. Neither setting reached 30 fresh FPS. These
short windows do not qualify sustained driving.

A separate profile of `d647531735cb` at 1040 MHz recorded 351 render batches
over 51 fresh frames. Only 51 batches presented. Of the 300 other batches,
249 contained exactly 1024 records, the configured submission limit.
The renderer processed about 5,507 draws per fresh frame. It spent
13.96 ms per fresh frame preparing those batches and 9.48 ms recording
their commands. The GPU executed 16.27 ms of work per fresh frame.
GPU execution overlaps CPU work. This profile points to the whole
render batch as the next CPU optimization.

A second diagnostic removed the early limit and kept the 2048-record
capacity. The same executable drew about 5,505 draws per fresh frame
across four submissions instead of nearly seven. Preparing and
recording them still took about 23 ms per fresh frame. In a separate
300-submission window near the restart, 150 submits reached capacity,
75 served the configured eager surface, and 75 presented. These short
diagnostics do not qualify a speedup. Reducing submission count alone
does not remove the repeated work inside each draw.

The color-target batch candidate `0d926f7fda4b` reached the race and
completed two in-process restarts. At 1040 MHz, it still took about
23 ms per fresh frame to prepare and record draws. The smoke run does
not establish a gain. The test restored the previous Deck executable.

#### Visibility wait

With native visibility classification enabled, two instrumented sessions
completed three race restart windows on `d647531735cb`. In each three-second
window, the simulation thread spent 125 to 186 ms waiting for visibility
completion. Only 19 to 65 ms of that wait overlapped the renderer's
between-batch time. The windows covered automatic clocks and 1040 MHz.
These are wait durations, not exclusive CPU time or a speed comparison.
They do not support rewriting the entire visibility job as the next Deck
performance change.

#### Renderer work and dependencies

The vertex diagnostic on `d647531735cb` recorded 1.6 ms per fresh frame
in timed vertex copies at both clock settings. It does not time the compact
vertex decode path. In a separate fixed-clock sample of 51 fresh frames,
28 of 2,228 renderer-thread CPU samples resolved to named vertex routines.
Some library samples have no caller attribution. These results do not
establish the cost of the full vertex path or justify moving it to the GPU
first.

In the same vertex diagnostic, batches that did not call Present used
13.9 of 16.4 ms of GPU work per fresh frame at 1040 MHz and 41.6 of
47.3 ms at automatic clocks. These batches can contain draws for the
display target. The split does not identify an offscreen render pass.
A separate per-draw trace reached a track preview but did not reach the race
HUD. It provides no race pass timings.

The readback diagnostic found three synchronous two-byte surface requests
in the fixed-clock restart window. Together they took 10.3 ms over three
seconds, with three cache hits and no GPU copy or fence wait in the request
service. The automatic-clock window contained no such requests. Preserve
readback ordering, but do not optimize this request as a race bottleneck.

### Physics at variable frame rates

On the Deck, build `f6cf555a52d4` ran the experimental `--physics-hz 30`
clock with direct vehicle batches. It completed 1,182 world updates in
39.42 seconds after the countdown. The rider crashed and respawned.
The replay used full throttle without steering. A separate Deck probe
completed 120 world ticks in four seconds of game time at each of
three timer cadences: 5, 30 and 60 Hz. The probe did not set the present
rate. The starting poses differed, so the runs do not establish equal
tyre grip or smooth camera motion. See the [Deck physics results](docs/research/VEHICLE_STEP_RATE.md#steam-deck-world-clock-check-2026-12-13).

### Historical Windows results

The race image above is not a Steam Deck capture.

- **Test host:** AMD Ryzen 5 5600X (6 cores / 12 threads) and NVIDIA GeForce RTX 3080, Windows 11, 1280×720 D3D12.
- **Race speed, replay without throttle:** **40.18 ± 4.16 FPS** (median frame time `24.54 ± 2.88 ms`, p90 `29.42 ms`, p99 `39.36 ms`, worst frame `95.6 ms`, 5.3 % of the frames above 33 ms). Four matched runs, the last 60 s of the race. The vehicle stands at the start line and the AI pack rides away. Build `46de228bbb74`: `main` `875e1363`, the PPU tree with the four timer words for measured game time, the complete SPU tree, `--native-policy-pass`, 6 SPURS lanes.
- **Race speed, replay with full throttle:** **46.50 ± 3.16 FPS** (median frame time `19.03 ± 3.23 ms`, p99 `32.54 ms`). Two matched runs of four, the last 60 s of the race, the same build. The player holds full throttle and never steers, so the vehicle rides, wrecks and respawns. The game slows time during a wreck, and those frames cost less than the riding frames.
- **Riding frames only:** `39.28 ms` per frame, about 25 FPS, over 1044 riding frames in a 59 s window of one dense-sampler run (build `647fb4f92f93`). [The riding frame budget](docs/research/RIDE_FRAME_BUDGET.md) spends one of those frames in host time.
- **Scope:** the automated replays drive the car, but neither one steers. A full multi-lap race with steering at target speed has **not** been demonstrated yet.
- **Game speed:** the game clock uses measured frame time ([PR #438](https://github.com/robbe1912/motorstorm-mv-recomp/pull/438)). The countdown took 3.01 to 3.03 s at 31, 33 and 49 FPS. The old clock log counted one extra game step per report. Its ratio of 1.02 to 1.04 does not establish the game speed. The two race builds above ran without the frame time natives. Four matched pairs showed no measurable cost for them.
- **History:** the earlier **51.6 FPS** (`19.17 ms`) number came from a build that added a fixed 33.3 ms for each frame, so the race ran at about 0.86 times the real speed, and from the replay without throttle.
- **Windows CPU budget, not Steam Deck hardware:** `--target-profile deck` gave 29.96 ± 0.13 FPS over 2 runs on build `a924743b6cc3` without `--native-policy-pass`. The CPU cap caused long stops: p99 183 ms, 6.7 % of frames above 33 ms (docs/OPERATIONS.md).
- **Performance targets:** at least 30 FPS on Steam Deck and at least 60 FPS on the RTX 3080 / Ryzen 5 5600X host.

**You must supply your own legally obtained game files.** The source license covers this tooling, not the game. Setup and generation run locally; this repository provides no game downloads.

Start with [setup and build](docs/BUILDING.md), then [running and capturing](docs/OPERATIONS.md). Track atomic work in [GitHub issues](https://github.com/robbe1912/motorstorm-mv-recomp/issues). [Documentation index](docs/README.md) groups the research by topic.
Changes to the ps3recomp runtime go through our fork first, on one branch for each change. See [change the ps3recomp runtime](docs/RUNTIME_CHANGES.md).


[Asset extraction and reconstruction](docs/assets/README.md) records reusable texture, mesh and material contracts, with a [MotorStorm worked example](docs/assets/MOTORSTORM.md) and notes for a future Rust implementation.

See [vendor provenance and licenses](docs/VENDOR.md) and [publication audit](docs/REPOSITORY.md). Source licensing does not grant rights to the game or guarantee immunity from legal claims. No affiliation with Sony or the original developers.
