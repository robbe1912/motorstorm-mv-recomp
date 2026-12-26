# Vehicle Step Rate and the Frame Time

Research of 2026-12-10. Scope: the path from the frame time to the vehicle
physics, `HavokUpdate` to `GameVehicleAction`. Addresses are from the debug ELF
with TOC `0xE8A6C0`. The lifted function names are from the tree
`build/generated/ppu5-mainlift-20261204`. Quoted lines are disassembly of the
debug ELF. Sections 1 to 4 describe the original frame-based path. Section 5
also covers the experimental 30 Hz clock on the Steam Deck.

## 1. Result

1. `HavokUpdate` runs **one** Havok step for each frame, with the full frame
   time. The loop with `n = ceil(dt * 59)` substeps is in the function and is
   not reached. The data byte `forceOneIteration` is 1 in the ELF, and no code
   writes it.
2. Each step runs two vehicle half steps of `dt / 2`. Each half step runs one
   SPU job with one iteration, then a PPU loop with `ceil(half * 479.2)`
   iterations of `half / count`. The iteration time is 2.08 ms at 30, 40 and
   60 FPS. The count is 8, 6 and 4.
3. The code has no loop that applies a force to one substep too few. The PPU
   loop runs exactly `count` iterations. The two half steps have no condition
   on a substep index. The hypothesis of issue 481 (a chassis force on one
   substep too few) is not shown by this code.
4. Two documents described the unreached loop: `FRAME_RATE.md` and
   `BUILDING.md`. This change set corrects both.
5. The mechanism of the low grip above 30 FPS is **not proven**.
   `MS_VEHICLE_STEP_LOG` counts the steps. It does not measure grip.

## 2. Step structure

### 2.1 How the game derives the Havok step from the timer

`HavokUpdate(Construct*)` is `0x4F0BF0`. It reads the data byte
`forceOneIteration` (`0x10066028`) through the GOT entry `0xE8C0CC`:

```
004F0C0C  lbz    r0, 0(r9)
004F0C14  cmpwi  cr7, r0, 0
004F0C34  beq    cr7, 0x4f0d10
```

The file byte of `forceOneIteration` is `0x01` in section `.data`. The only
code that loads the GOT entry `0xE8C0CC` is this read (scan of all `lwz rX,
disp(r2)` for the two TOCs `0xE8A6C0` and `0xE9A128`). Thus the function does
not branch and takes the single step:

```
004F0C50  bl     0x67173c ; Time::GetSeconds
004F0C58  lfs    f0, 0x1a1c(r2) ; 0.0
004F0C60  ble    cr7, 0x4f0cd8   ; dt <= 0: return
004F0C64  lfs    f0, 0x1a10(r2) ; 0.050847456
004F0C68  fsubs  f13, f1, f0
004F0C6C  fsel   f31, f13, f0, f1 ; dt = min(dt, 0.050847456)
004F0C80  bl     0x4e2c3c ; WorldCollisionListener::PreUpdate
004F0CA0  bl     0x4f05d0 ; HavokSystem::Update
004F0CA8  bl     0x4e6218 ; WorldCollisionListener::PostUpdate
004F0CD0  bctrl              ; call construct vtable slot 0x14 with dt
```

- The step is the delta of the timer that `Time::GetSeconds` reads from
  `GlobalVars + 0x60`. This is T1 when `MS_FRAME_TIME=1`.
- Clamp: the step is at most 50.847 ms.
- There is no accumulator and no maximum substep count on this path. One
  frame holds exactly one step.

The loop on the other path (entry `0x4F0D10`) is correct and is not reached:

```
004F0D4C  li     r26, 3
004F0D50  lfs    f31, 0x1a18(r2) ; 0.016949153
...
004F0F4C  lfs    f0, 0x1a20(r2) ; 59.0
004F0F50  fmuls  f1, f1, f0
...
004F0FBC  fctidz r12, r12          ; n = ceil(dt * 59)
004F0FC0  fdivs  f31, f13, f1      ; dt / n
...
004F0D9C  bl     0x4f05d0 ; HavokSystem::Update
...
004F0DDC  cmplw  cr7, r26, r30
004F0DE0  beq    cr7, 0x4f0cd8
```

Two measured runs agree with the single step. `waitForStepWorldFinished`
(`0xA012E8`) ran 0.99 times per frame in the dump of exe `647fb4f92f93` at
36.68 ms per frame (`temp/briefs/havok_step_audit.md` of the scratch root).
The unreached loop would give 3 waits per frame there. The profile
`k_full_20261210` shows 0.988 episodes per frame at a median frame time of
31.10 ms (`main_states.txt`).

### 2.2 Where the vehicle force is applied

`HavokSystem::Update(float dt)` is `0x4F05D0`. With `g_vehiclesEnabled`
(`0x1006603C`, file byte `0x01`) it runs two vehicle half steps:

```
004F099C  lfs    f0, 0x1a08(r2) ; 0.5
004F09A4  fmuls  f31, f30, f0
004F09A8  li     r5, 0
004F09B0  bl     0x64c21c ; GameVehicleSystem::StepVehicles
004F09CC  li     r5, 1
004F09D0  bl     0x64c21c ; GameVehicleSystem::StepVehicles
```

Then it starts the Havok world step with `dt` (`0x4F0838`) and waits for it in
the same call (`0x4F0844`). No substep index or count reaches the vehicle code.

`StepVehicles` (`0x64C21C`) runs 4 rounds over 16 flag slots (stride `0x58`,
action pointer at flag + 4). The vtable slots are `+0x20`, `+0x24`, `+0x28`,
then `+0x2c`, then `+0x34`, then `+0x38`. Three rounds end with
`ProcessAllVehiclesSPU` (`0x8A5F38`) and `WaitForCompletionSPU` (`0x8A5F78`).
The slots are:

| Slot | Function | Work |
| --- | --- | --- |
| `+0x20` | `applyActionPhase1` `0x654BF4` | `ChassisState::setDynamics(half)`, input, steering |
| `+0x24` | `applyActionPhase2` `0x6555B8` | grip factors |
| `+0x28` | `applyActionPhase3` `0x65495C` | `applyActionPreUpdate(half)` `0x8A34BC` |
| `+0x2c` | `applyActionPhase4` `0x654980` | `applyActionUpdate(bool)` `0x8A3418` |
| `+0x34` | `0x654FDC` | not read |
| `+0x38` | `applyActionPhase7` `0x656ACC` | velocity write, chassis forces |

The vehicle actions are not island actions. `hkSimulation::applyActions`
(`0xA61BA0`) calls vtable slot `+0x0c` of each island action
(`00A61C48 lwz r10, 0xc(r9)`). For `GameVehicleAction` that slot is the
deleting destructor `D0` (`0x656B6C`). The vehicle code runs only through
`StepVehicles`.

`applyActionPreUpdate(float)` (`0x8A34BC`) sets the count and the iteration
time. `this + 0x0C` is the count and `this + 0x10` is the iteration time:

```
008A34E0  lfs    f0, 0x6ef0(r2) ; 0.01669449
008A3548  ble    cr7, 0x8a36a4
008A354C  li     r0, 8           ; half > 16.694 ms: count 8
008A3550  lfs    f1, 0x6ef4(r2) ; 0.0020868112
008A3554  stfs   f1, 0x10(r31)
...
008A36A4  lfs    f0, 0x6ef8(r2) ; 479.2
008A36A8  fmuls  f1, f1, f0
...
008A36EC  fctidz f13, f13        ; count = ceil(half * 479.2)
008A36F0  fdivs  f1, f12, f1     ; iteration time = half / count
008A3700  stfs   f1, 0x10(r31)
```

Then it calls `Vehicle::update` (`0x8A2E54`) with stage 1: one SPU job with
one iteration. `applyActionUpdate` (`0x8A3418`) calls `Vehicle::update` with
stage 2 and the count. Stage 2 runs the loop, and the loop is exact:

```
008A2FAC  cmpw   cr7, r26, r27
008A2FB0  bne    cr7, 0x8a2f94
```

One iteration runs `UpdatePositionWheels`, `UpdateSteering`, `UpdateBrake`,
`UpdateDrivetrain(time)`, `UpdateWheelForces`, then
`UpdateWheelSuspension(time)`, `UpdateAirResistance` and `UpdateForces(time)`
(`0x8A3148`). The stage 1 job adds `Wheel::update(time)` for each wheel.

`applyActionPostPostUpdate` (`0x8A3CEC`) writes the velocity of the body. It
does not apply an impulse: slot `+0x40` is `hkMotion::setLinearVelocity`
(`0x8A3D68`) and slot `+0x44` is `setAngularVelocity` (`0x8A3DA8`).

Phase 7 applies the chassis forces of the handling code once per half step,
and only for a vehicle with `Vehicle + 0x11F0 <= 2`:

```
00656AF0  cmpwi  cr7, r0, 2
00656AF4  bgt    cr7, 0x656b2c
00656AF8  bl     0x8a3cec ; applyActionPostPostUpdate
```

After that it calls `applyCarAction(half)` (`0x655258`) or
`applyBikeAction(half)` (`0x655B2C`). `applyCarAction` calls the motion with
the half step as first argument: `applyTorque(half, torque)` at slot `+0x5c`
(`0x65533C`, `0x655448`, `0x655510`) and `applyForce(half, force)` at slot
`+0x54` (`0x6553AC`, `0x6557C`). [INFERENCE] The values of
`HandlingBoost::CalculateTorque` and `CalculateForce` are forces, because the
callee gets the step time.

So the counts per frame do not depend on a substep position:

| Count per frame | 30 FPS (33.33 ms) | 40 FPS (25.0 ms) | 60 FPS (16.67 ms) |
| --- | --- | --- | --- |
| Havok steps | 1 | 1 | 1 |
| Vehicle half steps | 2 | 2 | 2 |
| Half step | 16.67 ms | 12.5 ms | 8.33 ms |
| PPU iterations per half step | 8 | 6 | 4 |
| Iteration time | 2.083 ms | 2.083 ms | 2.083 ms |
| SPU iterations per half step | 1 | 1 | 1 |
| Chassis force calls per car | 2 | 2 | 2 |
| Havok step | 33.33 ms | 25.0 ms | 16.67 ms |

A frame above 33.389 ms takes the fixed count 8 with the iteration time
2.0868 ms. The vehicle then integrates 33.39 ms for a longer frame.

### 2.3 Values that depend on the frame time directly

- The Havok step: `dt = min(timer delta, 0.050847456)` at `0x4F0C6C`.
- The half step: `dt * 0.5` at `0x4F09A4`. It reaches
  `ChassisState::setDynamics` (`0x654C24`), `ControlState::Process`
  (`0x654CB4`), `Steering::setSteering` (`0x654D14`) and
  `Steering::calcYawAssist` (`0x6553C0`).
- The count and the iteration time: section 2.2.
- The chassis forces: `applyForce(half, force)` and `applyTorque(half, torque)`.
- The iteration time reaches `UpdateDrivetrain`, `UpdateWheelSuspension`,
  `UpdateForces` and `Wheel::update`.
- The average of the iteration sums: `Vehicle + 0x13A0 += Vehicle + 0x11D0 /
  count` (`0x8A319C`).
- Earlier notes, not read again for this note: the accelerator ramp adds 1/30 s
  per frame at `0x651ABC` (PR 482), and the `upTorque` accumulator at
  `0x8AB2B4` has no time factor (`TyreGripForce_report.md` of the scratch
  root).

A term that changes by a constant amount per call, not per time, acts more
per game second when the call rate grows. The call rate of the PPU loop per
game second is `2 * count / dt`: it is 480 at each of the three frame rates.
The call rate of the SPU job and of the chassis forces per game second is
`2 / dt`: it is 60 at 30 FPS and 120 at 60 FPS.

### 2.4 What the wheel collision does with the depth value

The native replacement of `DeformationManager::GetDepth` (`0x29C684`) is
`motorstorm_native_deformation_depth` (`src/motorstorm/deformation_query.cpp`).

- Units: the value is the byte of the deformation target times
  `bit_cast<float>(0x3b808081)` = 1/255 (`deformation_depth.cpp`,
  `sample_deformation_depth`). The result is a fraction from 0 to 1. With the
  bilinear mode it is the mix of four bytes.
- Sign: the result is never negative. A larger byte gives a larger result.
  [INFERENCE] Byte 0 is no deformation and byte 255 is the full depth.
- Fallback: `default_depth = read_float(toc - 0x2c6c)`. The value at
  `0xE87A54` is 0.25. The code returns it when `manager + 0x14` or
  `manager + 0x48` is null, when the surface list is empty, when the selector
  is `UINT32_MAX`, when there is no projection matrix, and when
  `select_surface` finds no entry.
- Read failure: when `vm_read_snapshot` returns
  `VM_READ_SNAPSHOT_UNAVAILABLE`, the code reads the four bytes with scalar
  `vm_read8`. Any other status throws "Native depth snapshot failed with
  status N".
- Use in the guest, `WheelCollisionCallback` (`0x4612F8`):

```
004614D0  bl     0x29c684 ; DeformationManager::GetDepth
00461538  lfs    f0, 0(r9)       ; a scale of the surface
0046153C  fmuls  f31, f1, f0
00461548  lfs    f13, 0xdcc(r2)  ; 1.0
0046154C  fsubs  f0, f13, f31
00461550  fsel   f31, f0, f31, f13 ; clamp to 0..1
00461568  bl     0x29a688 ; DeformationManager::GetDeformationDepth
00461570  fmuls  f1, f31, f1
00461574  fneg   f1, f1
004615A8  fsubs  f0, f0, f1
004615AC  stfs   f0, 0(r9)       ; hit height minus the deformation
```

The depth value has no time factor. It does not depend on the frame time.
PR 472 and PR 480 change no function on the readback call path
(`motorstorm_native_deformation_depth` -> `deformation_depth_observer.cpp`
-> `vm_read_snapshot` -> `cpu_surface_snapshot_request`). Both change the
first fill and the copy of the same 4096x4096 deformation target.

## 3. Options

| Layer | Change | Keeps the 30 FPS physics | Risk |
| --- | --- | --- | --- |
| (a) Time in `frame_time.cpp` | Report the frame time to the game in steps of 1/30 s | Yes for the step size | `MS_FIXED_STEP=1` with 1/60 s steps shows vertical jerk at 45 to 50 FPS, because the camera gets the same stepped time. A 1/30 s step steps the camera at 30 Hz. |
| (b) Native replacement of a guest function | Replace `applyActionPreUpdate`, `Vehicle::update` or an SPU job | Depends on the defect | The code shows no defect. A replacement without a proven mechanism changes the physics of the 30 FPS case too. |
| (c) Repair of the depth readback | Correct the fill or the copy of the deformation target | Not related | The depth value has no time factor. PR 472 and PR 480 are after the first reports of the user. |

None of these options has a verified grip result. The experimental clock
instead steps the world at 30 Hz and keeps the UI on measured time.

## 4. Telemetry

Build with `python scripts/project.py build --vehicle-step-log`. Start with
`--vehicle-step-log 1`. The launcher sets `MS_VEHICLE_STEP_LOG=1`. The hook
`src/motorstorm/vehicle_step_log.cpp` wraps six physics functions and two
chase camera functions. With the step log on, it prints
one `[vstep]` line for each second on the game thread. See
[Vehicle step log](../OPERATIONS.md#vehicle-step-log).

## 5. Plan for the verification

Run the same replay at a frame limit of 30, 40 and 60 FPS, with
`MS_VEHICLE_STEP_LOG=1`. Read the `[vstep]` lines of the ride window.
The table describes the original frame-based update (`--physics-hz 0`).
With `--physics-hz 30`, count world updates per second, not per frame.

| Field | 30 FPS | 40 FPS | 60 FPS |
| --- | --- | --- | --- |
| `substeps` | all frames in bucket 1 | all frames in bucket 1 | all frames in bucket 1 |
| `skip` | 0 | 0 | 0 |
| `pre` per frame | 2 x vehicles with an action | same | same |
| `n` | bucket 8 | bucket 6 | bucket 4 |
| `fixed` per frame | above 0 when frames are above 33.39 ms | 0 | 0 |
| `vel` per frame | equal to `pre` | equal to `pre` | equal to `pre` |
| `chassis_max_frame` | stable | stable | stable |
| `pre_dt_ms` maximum | 16.67 | 12.5 | 8.33 |

- A `substeps` count in bucket 0 or 2 shows that the single step does not
  hold at runtime. Then section 2.1 must be re-read for that frame rate.
- A `pre_dt_ms` maximum that moves inside one frame limit shows that the
  frame time reaches the vehicle code with jitter.
- A `chassis` count per frame that changes with the frame rate, and is not
  explained by the count of vehicles, shows a frame-rate gate in Phase 7.

The telemetry proves the counts. It does not prove the cause of the low grip.

### Steam Deck world clock check (2026-12-13)

Run `play-20261213T165803Z` used executable `f6cf555a52d4`, Proton 10,
the direct vehicle batch and `--physics-hz 30`. Normal PLAY reached the
race. The replay paused, restarted the loaded race and held R2 for 32 pad
polls. The eight-tick limit discarded 619,750 us during the restart.
It discarded no time after the second countdown.

The first `[vstep]` interval after the countdown can include countdown time.
In the next five intervals, `HavokSystem::Update` ran 155 times in 5.192234 s
(29.85 Hz) across 53 calls to `HavokUpdate`. The 4,650 half steps each used
eight iterations. The mean half step was 16.667 ms. The unit was 2.083 ms.
The 3,720 car calls and 930 bike calls account for two calls per vehicle
per tick for all 15 vehicles.

The longer `[vtraj]` window starts at the end of the countdown. It includes
partial intervals. It identified player `00F0C10D` on 165 consecutive ticks.
The bike moved 71.7 m from its start. The log shows two to four ticks per
update.

Run `play-20261213T170056Z` used the same build and held R2 without a
restart. The 38 complete intervals contained 1,182 world updates in
39.417462 s (29.99 Hz). The clock discarded no time after the countdown.
The half step used eight iterations at full speed and two at 0.2 speed.
The only position change above 3 m in 1,206 player ticks was a 40 m
jump at tick 2133. The HUD reads 17.90 s in capture 168 with the rider
off the bike. Capture 169 shows the respawn at 18.23 s. The jump occurs
at 18.18 s of accumulated game time. Do not interpolate across a respawn.
Neither replay has steering input. These counts do not measure grip,
camera motion or render speed.

### Chase camera during catch-up

Deck run `play-20261213T183317Z` used executable `69356d2dfdd5`. After
the countdown it logged 1,465 consecutive player ticks and no dropped time.
In 46 complete intervals the world ran 1,438 times in 47.908247 s.
The camera logged 377 chase updates. Twenty calls reset the springs at
`lr=0020B998`. All twenty followed three to six ticks of normal movement.
The largest single tick outside the 37.918 m respawn was 1.154 m or less.
Two other initialisations came from different callers at the respawn.

The original chase update uses the target displacement for one update to
compute velocity. It compares the magnitude with 200 and uses the vector
again for spring damping. The 30 Hz clock now computes the mean per tick
for consecutive updates of the same target. This does not change the
threshold or the vehicle state. The trace measures springs, not the view.

### Deck timer schedule with player inputs

Probe build `8f7d48962c88` ran the normal PLAY bike race on the Deck with
direct vehicle batches. The probe supplied four seconds of game time
at each timer cadence and let Havok consume the last timer value. The
30 Hz reference used Havok's original timer read. The other runs used
the fixed 30 Hz world clock. This test did not set the present rate.

| Timer cadence | Consumed updates | World ticks per update | Completed world ticks | Player half steps | Net distance from grid |
| --- | ---: | --- | ---: | ---: | ---: |
| 5 Hz (`play-20261213T212740Z`) | 20 | 6 | 120 | 240 | 60.11 m |
| 30 Hz (`play-20261213T212533Z`) | 120 | 1 | 120 | 240 | 59.56 m |
| 60 Hz (`play-20261213T212953Z`) | 240 | 0 and 1, alternating | 120 | 240 | 38.65 m |

All 240 sampled player half steps in each run recorded the same four
input values in the same order. All sampled half steps used eight
subdivisions. The fixed clock used a 16.666668 ms half step. The original
timer used 16.666500 or 16.666999 ms. The runs finished without discarding
scheduled time.

The player started 0.028 m from the reference position at 60 Hz, but its
heading differed by 17.1 degrees before the first sampled world tick.
The wheel surface values also differed in the first half step. The
player's position then differed by 21.43 m at tick 120. Reject this run
as a grip comparison. A position check alone cannot qualify the grid.
Compare the same starting position, rotation, velocities and wheel
contact state before changing tyre forces. Use steering input and compare
camera and HUD motion separately. The timer probe does not vary Presents.

## 6. Gaps

1. The cause of the low grip above 30 FPS is not proven. Two candidates stay:
   a term without a time factor in the stage 1 job (`Wheel::update` and the
   `upTorque` accumulator), and the rate of the chassis force calls per game
   second (60 at 30 FPS, 120 at 60 FPS).
2. The [measured frame rates](FRAME_RATE.md) and the Deck check do not
   compare the same steering input at 5, 30 and 60 presents per second.
3. The meaning of the vtable slot `+0x34` of `StepVehicles` is not read.
4. The SPU stage 1 job (`jobmod_8de1770ee613_e1cd40`, entry `0x11FE0`) is not
  read for a term without a time factor.
5. The fill value of the deformation target after PR 480 is not compared
  with the value that the guest expects for no deformation.
