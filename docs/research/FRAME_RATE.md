# Frame Rate Independence

## Timing method of other projects (research of 2026-12-08)

| Project | Kind | Method | What MotorStorm can use |
|---|---|---|---|
| RPCS3 | Emulator | The emulated clocks stay exact: vblank at 59.94 Hz, time from the host clock. Its settings are global (vblank rate, clocks scale) and change the game speed. Games with frame bound physics break with them (reports for LittleBigPlanet, Persona 5). PR 6207 (timers modification settings). | Nothing. A recomp runs the game logic directly and changes the logic, not the emulated clocks. |
| UnleashedRecomp (Sonic Unleashed, made for 30 FPS) | Recomp | Patches of the game logic: a minimum delta time for systems that fail with small steps; smoothing factors in the form `1 - exp(-k * dt)` in place of a constant per frame; own frame limiter; loading screens at 30 FPS. `patches/fps_patches.cpp`, `SWA.toml`. | The exponential smoothing factors for camera and wheel code. A minimum step for systems that fail with small steps. |
| Zelda64Recomp (made for 20 FPS) | Recomp | The game logic stays at its fixed step. The renderer interpolates the transforms between two logic states (transform tagging). | Transform interpolation between two logic states for frame rates above the logic rate. |
| Gaffer On Games, "Fix Your Timestep!" | Standard | Fixed simulation step, an accumulator for the rest of the frame time, interpolation of the render state, a cap on the steps of one frame. | The accumulator with a cap of 4 steps. |

Sources:

- https://github.com/RPCS3/rpcs3/pull/6207
- https://github.com/hedge-dev/UnleashedRecomp (file `UnleashedRecomp/patches/fps_patches.cpp`)
- https://github.com/Zelda64Recomp/Zelda64Recomp (directory `patches/`, transform tagging)
- https://gafferongames.com/post/fix_your_timestep/

### Consequence for MotorStorm

- The game was made for a locked frame rate. `HavokUpdate` (`0x4F0BF0`) runs one Havok step for each frame with the full frame time. The loop with `n = ceil(dt * 59)` substeps of `dt / n` is in the function and is not reached, because the data byte `forceOneIteration` is 1. Each step runs two vehicle half steps of `dt / 2`. A half step runs `ceil(half * 479.2)` iterations of 2.08 ms: 8 iterations at 30 FPS, 6 at 40 FPS and 4 at 60 FPS. See [Vehicle Step Rate and the Frame Time](VEHICLE_STEP_RATE.md).
- Experimental fixed-step accumulator (`MS_FIXED_STEP=1`, default `0`): the main timer T1 steps in a fixed 1/60 s from an accumulator (cap 4 steps per frame), with frame pacing on 1-step frames. Live visual testing at 45 to 50 FPS showed vertical vehicle and camera jitter because the accumulator alternates 1-step (16.7 ms) and 2-step (33.3 ms) frames in a square wave without render-state interpolation. Default `MS_FIXED_STEP=0` keeps the smooth measured step (visually verified jitter-free at 46.6 FPS in Chain D) until render-state interpolation or steady 60 FPS is reached.
- Later steps: exponential smoothing factors, and transform interpolation between two logic states.

### Fixed step grids of 60 Hz and 240 Hz (2026-12-10)

`docs/research/VEHICLE_STEP_RATE.md` (pull request #490) gives the vehicle step
model. `HavokUpdate` makes one Havok step with the T1 step. Each of the two
vehicle half steps runs `count = ceil(half x 479.2f)` sub-steps of
`half / count`, with `half` = the T1 step / 2 in float32. One sub-step is
2.0833 ms on the console.

| Grid (`MS_FIXED_STEP`) | Step time | Cap | Sub-steps per frame of `n` steps | Unit |
|---|---|---|---|---|
| 60 Hz (`1` or `60`) | 16,667 us | 4 steps | `count = ceil(3.994 n) = 4 n`, so 4 per step | `16667 n / (2 x 4 n)` = 2083.4 us |
| 240 Hz (`240`) | 4,167 us | 12 steps | `count = ceil(0.99842 n) = n`, so 1 per step | `4167 n / (2 n)` = 2083.5 us |

Both grids give the vehicle sub-step unit of the console for each step count.
On the 60 Hz grid the frame time alternates between 16.7 ms and 33.3 ms at 45
to 50 FPS, which causes the jitter above. On the 240 Hz grid the frame time is a
multiple of 4.167 ms, so the game gets the console unit at each frame rate
above 30 FPS. A frame of the current build in a ride (p10 17.42 ms, p50
20.08 ms, p90 28.81 ms) has 4 to 7 steps there.

The step of T1 on a grid holds the time rate of TimeMode A. The wrapper
writes `float(rate) x float(n x step)`, truncated to microseconds, to
`TimeMode + 0x00`: the form of `TimeMode::updateValues` (`0x672CC8`). Before
2026-12-11 a grid wrote the step without the rate, so the death cam (time
rate 0.2) ran at full speed on a grid. Now the death cam is in slow motion on
a grid, and `MS_DEATH_CAM_SLOWMO=0` turns the slow motion off there.

Measured unit of the current build (measured step, run
`20261210T125135.301447Z`): mean 1.9014 ms, minimum 1.6710 ms, maximum
2.0868 ms. 5.9 % of the frames are within 1 % of the console unit.

Open point: the visual check of the 240 Hz grid at 45 to 50 FPS. The grid
becomes a default only after the visual check of the owner.

### Vehicle sub-step count at high frame rates (2026-12-10)

`applyActionPreUpdate` (0x8A34BC) reads 479.2f from GOT `0xE915B8` (`lfs` at
0x8A36A4) and computes `count = ceil(half x 479.2)`, with `half` = the step
of T1 / 2 in float32. A shorter step gives a lower count. `unit` = `half / count`.
`Wheel::calculateForce` runs `count - 1` times in each half step.

| Step time | FPS | `count` | `unit` (ms) | `calculateForce` calls per second | Gain `2 - 1/count` |
|---|---|---|---|---|---|
| 33.333 ms | 30 | 8 | 2.0833 | 420 | 1.875 |
| 25.000 ms | 40 | 6 | 2.0833 | 400 | 1.833 |
| 22.222 ms | 45 | 6 | 1.8519 | 450 | 1.833 |
| 20.000 ms | 50 | 5 | 2.0000 | 400 | 1.800 |
| 16.667 ms | 60 | 4 | 2.0833 | 360 | 1.750 |

The host switch `MS_VEHICLE_SUBSTEPS=8` stores `7.5 / (0.5 x T1 step)` in the
word at each step of T1 from 14 ms to 28 ms. The design gives the count 8 at
each of these step times. At a time rate below 1.0 the step of T1 is shorter
than the frame of the host. The switch is off by default and is experimental.
A run shows that the count is not fixed at 8 and that the frame time is higher
(see the measured result under "Dynamic FPS preset"). Two limits:

- The per-call accumulators `upTorque` and `d` of `calculateForce` run at
  `2 x FPS` at each step time. At a 16.667 ms step they run at twice the
  console rate.
- The physics work of that step doubles: 8 sub-steps in place of 4.


### Dynamic FPS preset and vehicle sub-step uncap (2026-12-12)

Two opt-in levers combine the 240 Hz grid, mode 8 and the sub-step uncap:

- `MS_DYNAMIC_FPS=1` (launcher `--dynamic-fps 1`, default `0`): preset that
  selects the 240 Hz grid (`MS_FIXED_STEP=240`), vehicle sub-step mode `8`
  (`MS_VEHICLE_SUBSTEPS=8`) and vehicle sub-step uncap
  (`MS_VEHICLE_SUBSTEP_UNCAP=1`). An explicit `MS_FIXED_STEP`,
  `MS_VEHICLE_SUBSTEPS` or `MS_VEHICLE_SUBSTEP_UNCAP` keeps priority over the
  preset.
  - Mode 8 is part of the preset and is experimental. On the 240 Hz grid of the
    preset, a frame of 4, 5 or 6 steps (16.668 ms, 20.835 ms and 25.002 ms: 60,
    48 and 40 FPS at time rate 1) lies in the window of mode 8. A frame of 3
    steps (12.501 ms) or of 7 steps (29.169 ms) lies outside. Runs `ph31` and
    `ph32` (preset, 60 FPS limit) hold 34 to 56 FPS.
  - Measured result of runs `ph31` and `ph32`: 48.3 % and 51.7 % of the half
    steps in the window run 8 iterations. The other half steps run 6 or 10
    iterations. The unit changes between 1.04 ms and 1.39 ms. The frame time is
    higher than with the measured step at the same limit: the p50 of the last
    1800 frames is +3.01 ms and +1.64 ms (two runs per arm). `[INFERENCE]` The
    cause is that the thread of `HavokUpdate` is not the frame thread. The
    wrapper writes the multiplier and the step of T1 of one frame together.
    `HavokUpdate` reads the step of T1 at its start and the multiplier later,
    so the two values come from two frames. The `tid` field of the `[dt5]` and
    `[vstep]` lines names the threads of a run. No run counts the calls of
    `Wheel::calculateForce`.
  - The 240 Hz grid caps each frame at 12 steps (50.004 ms). Under a sustained
    frame time above 50 ms, the grid drops the excess time and loses wall time.
- `MS_VEHICLE_SUBSTEP_UNCAP=1` (launcher `--vehicle-substep-uncap 1`, default
  `0`): stores `+inf` (`0x7F800000`) in GOT `0xE915B0` once on the first step
  of T1. `applyActionPreUpdate` (`0x8A34BC`) reads `0xE915B0` at `0x8A34E0`
  (`lfs f0, 0x6EF0(r2)`). With `+inf` in that word, the cap branch (`count = 8`
  and fixed unit `0xE915B4` = 2.0868 ms when `half > 0.01669449f`) is never
  taken, so `count = ceil(half x 479.2)` runs below 30 FPS too. The Havok
  step clamp (`0.050847456 s`, bits `0x3D50456C`) stays unchanged and bounds
  the count at 13 (unit 1.956 ms) for a measured step above 50.85 ms.
- `MS_VEHICLE_SUBSTEP_ROUND=1` (launcher `--vehicle-substep-round 1`, default
  `0`, not part of `MS_DYNAMIC_FPS=1`): writes `k = (count - 0.25f) / half` to
  GOT `0xE915B8` on each frame, with
  `count = max(1, (int)floorf(half x 480.0f + 0.5f))`. The guest computes
  `ceil(half x k) = count` and `unit = half / count`. The switch applies only
  while `MS_VEHICLE_SUBSTEPS=8` is off; the forced multiplier keeps priority.
  When `half <= 0` or not finite, the wrapper writes nothing.

Fixture table for `MS_VEHICLE_SUBSTEP_ROUND=1` (`u0 = 1 / 480 s = 2.0833 ms`,
`calls/s = 2 x count x FPS`):

| FPS | half (ms) | count | unit (ms) | unit error | calls/s | GOT `0xE915B8` |
|---:|---:|---:|---:|---:|---:|---|
| 30 | 16.6665 | 8 | 2.0833 | -0.00 % | 480 | `0x43E88098` |
| 40 | 12.5000 | 6 | 2.0833 | +0.00 % | 480 | `0x43E60000` |
| 45 | 11.1110 | 5 | 2.2222 | +6.67 % | 450 | `0x43D5C08D` |
| 48 | 10.4165 | 5 | 2.0833 | -0.00 % | 480 | `0x43E400EF` |
| 50 | 10.0000 | 5 | 2.0000 | -4.00 % | 500 | `0x43ED8000` |
| 55 | 9.0910 | 4 | 2.2728 | +9.09 % | 440 | `0x43CE3F79` |
| 59 | 8.4745 | 4 | 2.1186 | +1.69 % | 472 | `0x43DD4083` |
| 60 | 8.3335 | 4 | 2.0834 | +0.00 % | 480 | `0x43E0FEDA` |
| 80 | 6.2500 | 3 | 2.0833 | +0.00 % | 480 | `0x43DC0000` |

Measured on 2026-12-13 (two runs per arm, ride seconds at time rate 1.0, from
the `[vstep]` lines of `MS_VEHICLE_STEP_LOG=1` and `frames.csv`):

| Arm | Frames per second | Iterations per half step | Unit mean (ms) | p50 frame time (ms) |
|---|---|---|---|---|
| 30 FPS limit, measured step (`ph0`) | 30 | 8 | 2.087 | 33.66, 33.66 |
| 30 FPS limit, preset (`ph1`) | 30 | 8; 9 and 10 on frames above 33.3 ms | 2.083 | 33.63, 33.66 |
| 60 FPS limit, measured step (`ph2`) | 38 to 60 | 5 to 8 | 1.70 to 1.95 | 18.24, 17.19 |
| 60 FPS limit, preset (`ph3`) | 34 to 56 | 8 on most frames; 6 and 10 on some | 1.14 to 1.37 | 21.25, 18.84 |

The run directories are `ph01` `20261213T040431.884769Z`, `ph11`
`20261213T041007.341249Z`, `ph21` `20261213T040733.114716Z`, `ph31`
`20261213T041316.461751Z`, `ph02` `20261213T041554.332027Z`, `ph12`
`20261213T042133.136661Z`, `ph22` `20261213T041852.781285Z` and `ph32`
`20261213T042439.346495Z`. Runs `ph11`, `ph12`, `ph31` and `ph32` use
`--dynamic-fps 1`. The fixture modes `dynamic-fps`, `dynamic-fps-fixed-60`,
`substeps-off` and `substep-uncap-off` of `python scripts/check_frame_time.py`
check the handling of the two levers. The visual check of the 240 Hz grid is
open.


## Change set

| Change | Option | Default | Files |
|---|---|---|---|
| Fixed simulation step with accumulator (pause reset, frame pacing at the end of a frame with one step) for main timer T1 (`GlobalVars + 0x50`) and the five per-frame ticker words; two grids: 1/60 s (cap 4 steps) and 1/240 s (cap 12 steps, no pacing) | `MS_FIXED_STEP` (`0`, `1`, `60` or `240`) | `0` (off; measured step default) | `src/motorstorm/frame_time.cpp`, `scripts/fixtures/frame_time_fixture.cpp`, `scripts/check_frame_time.py` |
| Vehicle sub-step count of the console at each step of T1 from 14 ms to 28 ms (experimental): the wrapper stores the multiplier in GOT `0xE915B8` | `MS_VEHICLE_SUBSTEPS` (`0` or `8`), launcher `--vehicle-substeps 8` | `0` (off) | `src/motorstorm/frame_time.cpp`, `scripts/fixtures/frame_time_fixture.cpp`, `scripts/check_frame_time.py`, `scripts/run.py` |
| Dynamic FPS preset: selects the 240 Hz grid, vehicle sub-step mode 8 and vehicle sub-step uncap unless overridden | `MS_DYNAMIC_FPS` (`0` or `1`), launcher `--dynamic-fps 1` | `0` (off) | `src/motorstorm/frame_time.cpp`, `scripts/fixtures/frame_time_fixture.cpp`, `scripts/check_frame_time.py`, `scripts/run.py` |
| Vehicle sub-step uncap below 30 FPS: stores `+inf` (`0x7F800000`) in GOT `0xE915B0` once | `MS_VEHICLE_SUBSTEP_UNCAP` (`0` or `1`), launcher `--vehicle-substep-uncap 1` | `0` (off) | `src/motorstorm/frame_time.cpp`, `scripts/fixtures/frame_time_fixture.cpp`, `scripts/check_frame_time.py`, `scripts/run.py` |
| Vehicle sub-step count by nearest unit: stores `(count - 0.25f) / half` in GOT `0xE915B8` while `MS_VEHICLE_SUBSTEPS=8` is off | `MS_VEHICLE_SUBSTEP_ROUND` (`0` or `1`), launcher `--vehicle-substep-round 1` | `0` (off) | `src/motorstorm/frame_time.cpp`, `scripts/fixtures/frame_time_fixture.cpp`, `scripts/check_frame_time.py`, `scripts/run.py` |
