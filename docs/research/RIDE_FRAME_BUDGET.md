# Frame budget of the riding scene

Private run `20261207T182656` (dense sampler, sample chains of at most 24 frames, R2 held, the last
60 s of the race after the start). Exe sha `647fb4f92f93`: game commit `194e9743` plus the sampler,
launcher arm `--native-policy-pass`. This page spends one riding frame of that window in host time:
what the main thread waits for, what holds the lanes, and which sizes a change could move. No lever
here is a measured gain. Each size is time in this window on the main thread. The standing-scene
budget of the same exe is in [the race frame budget](NATIVE_JOB_TIMELINE.md#race-frame-budget-with-the-lifted-tree-of-the-current-lifter).

Build lineage. Commit `194e9743` already holds the native policy pass: `scripts/run.py` of that
commit carries `--native-policy-pass`, and both policy-pass commits (`#403` Wave 3 integration, `#404`
kernel-home pass for policy lanes) are its ancestors. The build `a924743b6cc3` of the later
policy-pass measurements ([Operations](../OPERATIONS.md), [Vendor](../VENDOR.md)) is an executable sha
of the private work log, not a git object, so git cannot order it against `194e9743`. [INFERENCE] Newer
`main` holds newer lane code (the visibility float forms of #418 and the Wave 3 lane stack of #439),
so the policy-interpreter lane times of this dump are an upper bound for newer builds.

## Method and clocks

1. The sampler ticks all threads every 2 ms (measured spacing: p10 1.94, p50 2.07, p90 3.64 ms).
   Each sample holds the host pc, the `kind` and a chain of at most 24 frames from a stack scan.
2. A thread is busy when no wait function is in its first 3 chain frames. One exception closes a gap:
   an idle thread-pool worker parks at `TpCallbackMayRunLong+0x1a0e`.
3. A tick weighs half the gap to its neighbour on each side.
4. `frames.csv` time is the sampler time minus 539 ms. The first present is at process time 0.539 s.
   With that offset 100 of 100 `rsx/frame_NN` captures fall 0 to 10 ms before a `frames.csv` row.
5. `frames.csv` stops at 168.010 s, 0.92 s before the dump. The analysis window is csv
   [109010, 168010) ms: 1604 frames, 59.0 s, 36.78 ms per frame, 27.19 frames per second.
   Frame time: p10 30.38, p50 34.76, p90 47.78, p99 57.65 ms.
6. The sampler names a host pc by extent. Static code after the last lifted body of SPU image 219 gets
   the name `spu219_LS_21150`: float helpers, the visibility helpers and the job wait, not vehicle
   code. Lane classes therefore use the program database symbol of the host pc.

The scripts of the private work log produce every table. One extracts the last 60 s of the dump
(25383 ticks, 53 threads per tick), one lists the host pc of each sample, two resolve those pcs
through the ELF name table and the program database, one caches the window, one finds the clock
offset, and the rest classify thread roles, main-thread states, waits by lane occupancy, phases,
lane work, and the caller tree of the main thread. The script `lines.py` of the private work log
pulls the samples of one marker out of the run log; the same step gives the surface-read chain of
section 2.4. Table outputs stay with the run in the private work log.

## 1. Thread classes

The standing column is [the race frame budget](NATIVE_JOB_TIMELINE.md#race-frame-budget-with-the-lifted-tree-of-the-current-lifter)
(run `20261206T121652`, sample count basis). "Riding" and "Wreck" are the pools of section 3.

| Thread class | Threads | Whole window ms/frame (busy %) | Riding ms/frame (busy %) | Wreck ms/frame (busy %) | Standing scene ms/frame |
|---|---|---|---|---|---|
| Guest main thread (guest tid 1) | 1 | 16.32 (44.4) | 17.20 (43.8) | 14.62 (45.6) | 10.5 (45) |
| Six SPURS lanes | 6 | 102.72 (46.5) | 111.19 (47.2) | 86.73 (45.1) | 66.7 (39 to 51) |
| Four Havok SPU threads (image 2) | 4 | 16.87 (11.5) | 15.31 (9.7) | 19.79 (15.4) | 9.9 (10) |
| Frame clock thread (RSX and D3D12) | 1 | 16.46 (44.8) | 18.80 (47.9) | 12.01 (37.5) | 10.9 (46) |
| SPU audio thread (image 1) | 1 | 27.18 (73.9) | 28.72 (73.1) | 24.24 (75.7) | 16.5 (70) |
| Two Havok PPU threads | 2 | 8.39 (12.4 and 10.3) | 7.51 (10.4 and 8.7) | 10.01 (17.0 and 14.2) | 4.9 (10) |
| Audio PPU thread (`ppu:Multistream`) | 1 | 0.17 (0.4) | 0.16 | 0.18 | not listed |
| Other PPU threads (aithread, avStream, FS) | 7 | 0.48 | 0.45 | 0.55 | not listed |
| Second task set, one policy thread | 1 | 2.17 (5.9) | 2.50 (6.4) | 1.56 (4.9) | 1.5 (6) |
| `spurs_kernel` threads | 2 | 0.08 | 0.07 | 0.10 | not listed |
| Host threads (`audio_mix`) | 1 | 0.02 | 0.03 | 0.01 | not listed |
| Threads without a role (driver threads, thread pool) | 27 | 0.01 | 0.01 | 0.01 | not listed |
| Sum | 53 | 190.86 = 5.19 cores | 201.95 = 5.14 cores | 169.79 = 5.30 cores | 121 = 6.0 cores |

Comparison with the standing scene:

- The busy share of each class is the same (main 44 % against 45 %, frame clock 48 % against 46 %,
  audio SPU 73 % against 70 %). The frame is 1.94 times longer (39.28 against 20.19 ms).
- Per frame the lanes hold 67 % more time (66.7 to 111.2 ms), the audio SPU thread 74 % more, the
  frame clock thread 72 % more, the Havok SPU threads 55 % more and the main thread 64 % more.
- The host time per second is 5.14 cores in the riding phases and 5.19 cores in the whole window
  (6 physical cores, 12 logical processors).
- The main thread waits 22.08 of 39.28 ms per riding frame (56 %). In the standing scene it waits
  11.1 of 20.19 ms (55 %).

## 2. Main thread

### 2.1 States of the riding pool (1044 frames, 39.28 ms per frame)

| State | ms/frame | % of main | Episodes per frame | Mean ms | p50 ms | p90 ms | Busy lanes of 6 |
|---|---|---|---|---|---|---|---|
| Busy (lifted guest code and runtime) | 17.20 | 43.8 | 2.68 | 6.43 | 6.40 | 10.40 | 1.90 |
| `WaitForMultipleObjects`, vehicle job | 6.51 | 16.6 | 1.35 | 4.81 | 4.14 | 8.14 | 5.27 |
| `WaitForMultipleObjects`, PVS job | 6.20 | 15.8 | 0.85 | 7.28 | 5.06 | 17.62 | 2.95 |
| `SleepConditionVariableCS`, Havok step | 4.32 | 11.0 | 0.98 | 4.39 | 4.11 | 6.16 | 0.23 |
| `WaitForSingleObjectEx`, CPU surface read | 3.61 | 9.2 | 0.79 | 4.56 | 3.93 | 7.96 | 5.20 |
| `sys_semaphore_wait`, AI thread | 0.52 | 1.3 | 0.22 | 2.4 | | | 4.06 |
| `RtlDelayExecution` in `rsx_deform_sample` | 0.47 | 1.2 | 0.19 | 2.4 | | | 2.61 |
| `sys_lwmutex_lock` (`cellMSStreamSet…`, `cellMSCoreSet…`) | 0.21 | 0.5 | 0.10 | 2.2 | | | 0.07 |
| `WaitForSingleObjectEx`, CPU surface snapshot | 0.17 | 0.4 | 0.01 | 21.6 | | | 0.38 |
| `cellGcmSetWaitFlip`, pad, transform job, other | 0.07 | 0.2 | | | | | |
| Sum of waits | 22.08 | 56.2 | | | | | |

A riding frame is a serial chain on the main thread: work, vehicle wait, work, Havok wait, PVS wait,
surface read. The whole window has the same shape: busy 16.32, vehicle 5.76, PVS 4.91, Havok 4.82,
surface 3.23 ms per frame.

### 2.2 `WaitForMultipleObjects`: what it waits for

Both owners go through the native marker wait (`src/motorstorm/job_wait_adapter.cpp`: 100 µs timer
steps or the marker wake event; `[native-job-wait] completed=136192 polls=2120156
cooperations=406906 wakes=378661 fallbacks=0` for the whole run).

| Wait | Chain of the main thread | Job | ms/frame |
|---|---|---|---|
| Vehicle job | `GameVehicleSystem::StepVehicles` < `VehicleSystemBase::WaitForCompletionSPU` < `SpuVehicleHandler::Wait` < native marker wait < `WaitForMultipleObjects` | SPURS job list, image 219 (`spuvehicle`) | 6.51 |
| PVS job | `viewRenderWorld` < `View::Render` < `RenderList::Render` < `RenderCommandExecutor::Execute` < `PVSPPUThread::Wait` < native marker wait < `WaitForMultipleObjects` | SPURS job list, image 210 (`spupvs`) | 6.20 |
| Transform job (wreck state only) | `MotorStorm::Update` < `ModuleManager::EvaluateWorldTransforms` < `SceneObjectListGroup::Evaluate` < `XFormPPUThread::ProcessAll` | job list | 0.02 (1.11 in wreck) |
| Pad | `cellPadGetInfo` < `pad_poll_backend` | host device | 0.02 |

No sample waits for the particle job. The particle job fills the lanes during the two waits above.

Vehicle wait, split by lanes that run the vehicle image:

| Lanes in image 219 | Share of the wait | ms/frame | What the lanes do |
|---|---|---|---|
| 0 | 58 % | 3.79 | 5 or 6 lanes busy in 84 % of these ticks. Their time per frame: policy interpreter 7.46 lane-ms, particle kernel 4.36, particle float helpers 1.70, policy dispatch and DMA 3.05 |
| 1 | 14 % | 0.94 | native vehicle kernel 62 % of the lane time |
| 2 to 3 | 12 % | 0.88 | native vehicle kernel 75 to 86 % |
| 4 to 5 | 13 % | 0.90 | native vehicle kernel 88 % of 4.04 lane-ms |

So 3.79 of the 6.51 ms are queue time: the main thread waits, all lanes are busy with other work, and
no lane runs the vehicle job. The other 2.72 ms are run time of the native vehicle kernel
(`motorstorm_vehicle_update_entry`, `vu_b_*`).

PVS wait, split the same way:

| Lanes in image 210 | ms/frame (riding) | ms/frame (phase D) | Time of the PVS lane(s) |
|---|---|---|---|
| 1 | 2.70 | 13.78 | exact float helpers 56 to 60 %, visibility adapter 37 %, lifted job code 1 to 3 % |
| 4 to 5 | 2.84 | 2.38 | lifted job code 30 to 33 %, float helpers 17 to 20 %, DMA 15 to 16 %, visibility adapter 13 to 15 %, dispatch 14 % |
| 2 to 3 | 0.62 | 0.80 | mixed |

The one-lane part is one serial unit: `img210 LS 044F8` calls `img210 LS 0AFE0`, which calls static
code through the drain (`spu_drain_call`); the pc is then in the visibility adapter or in an exact
float helper. The chain is in 1047 of the 1280 one-lane samples.

### 2.3 `SleepConditionVariableCS`: the Havok step

Chain: `MotorStorm::Update` < `HavokUpdate` < `HavokSystem::Update` <
`hkMultithreadingUtil::waitForStepWorldFinished` < `hkSemaphore::acquire` < `sys_cond_wait` <
`SleepConditionVariableCS`. It is not a surface wait. During the wait 3.52 of 4 Havok SPU threads and
1.74 of 2 Havok PPU threads are busy; 0.23 lanes.

The timeline of one step is in [HAVOK_STEP.md](HAVOK_STEP.md). In run K (dense sampler) the launch of
the four tasks costs 0.73 ms of the 4.51 ms of a step, and the tasks run in parallel: all four are
awake in 78 % of the wait samples.

Busy time of the four Havok SPU threads in the riding pool: 15.31 ms per frame (3.83 per thread).

| Unit | ms/frame | % of Havok SPU time |
|---|---|---|
| `hkSemaphoreBusyWait::acquire()` (LS 0AAE8, spin wait) | 2.00 | 13.0 |
| `spu_ls_write128` (local store stores of the lifted code) | 1.51 | 9.9 |
| `mfc_do_transfer_mode` | 0.74 | 4.8 |
| `spu_drain_call_scoped_body_impl` | 0.57 | 3.7 |
| `spu_wrch_channel`, `spu_wrch`, `mfc_submit` | 1.23 | 8.0 |
| `spu_ipm_put_snap_mode` (in-place merge PUT) | 0.49 | 3.2 |
| `hkSolveConstraints` (LS 141E8, 13F10, 12D00) | 0.69 | 4.5 |
| Families: lifted task code 6.12 (40 %); local store, DMA, channels, merge PUT, memory copy 5.56 (36 %); dispatch, drain, float helpers 2.36 (15 %); task start, stack check, locks 1.27 (8 %) | | |

### 2.4 CPU surface read: who asks and what the frame clock thread does

The step above the run log covers 2106 of 2114 samples.

- Chain: `ApplicationProcessing` < `Client::Update` < `ModuleManager::Update` <
  `MotorStormRender::Render` < `viewRenderWorld` < `PostEffectsInstance::FrameStart` <
  `func_00842E74` < `cpu_surface_request` (`rsx_cpu_surface.inc:789`) < `WaitForSingleObjectEx`.
- `func_00842E74` is a lifted function with a body. It reads a page marked by `vm_read_sync` and so
  calls the handler `cpu_surface_request`. The ELF names it `~basic_istringstream`, which does not
  fit. The guest function is known by address only.
- [INFERENCE] The surface is the 64x64 exposure target `02A30480`: [Operations](../OPERATIONS.md)
  says the main thread reads it once per race frame 10 to 20 ms after the renderer records the draws.
  The dump does not name the address (`RSX_CPU_SURFACE_PROFILE` is off).
- The depth observer is a different path and is small: `WheelCollisionCallback` <
  `motorstorm_native_deformation_depth` < `vm_read_snapshot` < `cpu_surface_snapshot_request` 0.17 ms
  per frame, plus 0.47 ms in `rsx_deform_sample`.

Frame clock thread during the surface read (3.61 ms per frame):

| Frame clock state | ms/frame | % of the surface read |
|---|---|---|
| `cpu_surface_fence_wait` in `cpu_surface_copy` < `cpu_surface_read` | 1.88 | 52.1 |
| `wait_for_gpu` in `record_batch_retire` < `cpu_surface_flush_recorded` | 0.93 | 25.8 |
| `cpu_surface_flush_recorded` (work) | 0.50 | 13.9 |
| `cpu_surface_read` (work) | 0.16 | 4.3 |
| Other | 0.14 | 3.9 |

The frame clock thread waits for the GPU in 78 % of the time. The copy is behind the draws of the
frame.

Frame clock thread in the riding pool: busy 18.80 (47.9 %), idle 15.67 (39.9 %), `wait_for_gpu` 2.91,
`surface_fence_wait` 1.91 ms per frame. Largest work items: `gcm_rsx_process_fifo_unlocked` 2.52,
`d3d12_draw_indexed` 2.00, `cpu_surface_flush_recorded` 1.70, `rsx_process_method` 1.53,
`ensure_draw_record_capacity` 1.39, `cellGcm_rsx_process_fifo` 1.20.

## 3. Riding phases against wreck phases

The game clock is not in the dump. The split uses markers on the main thread and a state signature:

- Markers: `AIRaceGod::UnkillFromDeathCam` and `AIRACEMANAGER::KillDriver` at csv 122.6 s;
  `VehicleComponent::DoDeathExplosion` and `AIRACEMANAGER::DeathCollision` at 143.95 s;
  `DRIVER::ResetToTrack` and `VehicleComponent::onMsgResetToPos` at 148.1 s.
- Signature of the wreck state: 15 to 21 samples per second in the transform wait
  (`XFormPPUThread::ProcessAll`; 0 to 2 when riding), 204 to 297 busy Havok SPU samples per second
  (100 to 190 when riding), at most 18 lane samples per second in the vehicle image (40 to 118 when
  riding).
- W1 has the signature from csv 106.0 s on and starts before the analysis window.

| Phase | csv seconds | State | Frames | ms per frame | Main busy | Vehicle wait | Havok wait | PVS wait | Transform wait | Other waits | Six lanes ms/frame |
|---|---|---|---|---|---|---|---|---|---|---|---|
| W1 | 109.01 to 122.60 | wreck (death cam) | 425 | 31.98 | 14.73 | 4.11 | 5.95 | 2.44 | 1.15 | 3.60 | 86.4 |
| B | 122.75 to 139.75 | riding | 435 | 39.08 | 18.41 | 6.37 | 4.32 | 5.17 | 0.02 | 4.79 | 112.3 |
| C1 | 139.75 to 143.95 | riding | 125 | 33.60 | 15.42 | 6.81 | 4.30 | 1.94 | 0.02 | 5.11 | 100.5 |
| W2 | 143.95 to 148.20 | wreck (explosion, respawn) | 132 | 32.20 | 14.25 | 5.10 | 5.04 | 2.55 | 0.99 | 4.26 | 87.7 |
| C2 | 148.20 to 153.80 | riding | 163 | 34.34 | 16.14 | 6.65 | 4.03 | 3.10 | 0.03 | 4.39 | 104.2 |
| D | 153.80 to 162.30 | riding, heavy | 164 | 51.83 | 17.56 | 6.43 | 4.46 | 17.02 | 0.00 | 6.36 | 125.9 |
| E | 162.30 to 168.01 | riding | 157 | 36.38 | 15.99 | 6.60 | 4.50 | 4.35 | 0.01 | 4.93 | 108.4 |

"Other waits" holds the surface read (3.63 ms per frame in phase B, 5.06 in phase D), the AI thread
wait, the lwmutex locks and the deformation delay.

Budget of a riding second (phases B, C1, C2, D, E: 41.0 s, 1044 frames, 25.46 frames per second,
39.28 ms per frame):

| Thread class | ms per frame | Cores of a riding second |
|---|---|---|
| Six SPURS lanes | 111.19 | 2.83 |
| SPU audio thread | 28.72 | 0.73 |
| Frame clock thread | 18.80 | 0.48 |
| Guest main thread | 17.20 | 0.44 |
| Four Havok SPU threads | 15.31 | 0.39 |
| Two Havok PPU threads | 7.51 | 0.19 |
| Second task set | 2.50 | 0.06 |
| All other threads | 0.56 | 0.01 |
| Sum | 201.95 | 5.14 |

Wreck frames are shorter than riding frames (32.0 against 39.3 ms): the PVS wait falls to 2.5 ms, the
vehicle image almost leaves the lanes (1.3 against 7.4 ms per frame) and the Havok work grows
(Havok wait 5.0 to 6.0 ms, Havok SPU threads 19.8 ms per frame).

## 4. SPURS lanes

Six lanes, riding pool: 111.19 ms per frame (14.7 to 18.3 per lane; 47.2 % busy).

| Job image | ms/frame | % |
|---|---|---|
| Policy module (image 3, interpreted) | 39.2 | 35.3 |
| 210 `spupvs` (PVS and visibility) | 41.8 | 37.6 |
| 213 `spuparticlesystem` | 15.2 | 13.7 |
| 219 `spuvehicle` | 7.4 | 6.7 |
| 212 `spuvertexbuffer` | 5.1 | 4.6 |
| 211 `spuconstraints` | 1.8 | 1.6 |
| 215 `spugroundrush` | 0.7 | 0.6 |
| 214 `spuxform` | 0.0 | 0.0 |

| Code class (program database symbol of the host pc) | Riding ms/frame | % | Wreck ms/frame | Whole window ms/frame |
|---|---|---|---|---|
| DMA, channels, local store, staging, memory copy | 24.0 | 21.6 | 22.1 | 23.3 |
| Policy module interpreter (`spu_step`, `interp_run_until_impl`) | 22.4 | 20.1 | 22.1 | 22.3 |
| Lifted job code | 14.6 | 13.1 | 11.9 | 13.7 |
| Exact float helpers (`spu_sf_*`, `spu__fma_fix`, …) | 14.3 | 12.9 | 7.2 | 11.8 |
| Dispatch, gate and drain | 10.6 | 9.5 | 9.2 | 10.1 |
| Native kernel: particle | 9.4 | 8.5 | 8.1 | 8.9 |
| Native kernel: visibility | 8.5 | 7.6 | 4.1 | 6.9 |
| Native kernel: vehicle | 5.6 | 5.0 | 0.6 | 3.9 |
| Policy module, lifted | 1.3 | 1.2 | 1.0 | 1.2 |
| Other | 0.5 | 0.4 | | 0.5 |

Top units by inclusive time, whole window. Lifted SPU functions have no symbol names: a unit is the
image and the LS address of the lifted body.

| Unit | ms/frame | % of lane time |
|---|---|---|
| 210 LS 04238 (PVS job entry) | 35.4 | 34.4 |
| 210 LS 044F8 (calls the visibility unit 0AFE0) | 18.9 | 18.4 |
| 210 LS 04420 (parallel PVS batch) | 16.4 | 16.0 |
| 213 LS 16CA8 (particle job) | 14.2 | 13.8 |
| 213 LS 16A58 (particle job) | 14.1 | 13.7 |
| `motorstorm_particle_kernel_entry` | 12.9 | 12.6 |
| 213 LS 154D8 (particle job) | 11.7 | 11.4 |
| 210 LS 0AFE0 (visibility unit with float helpers) | 7.0 | 6.8 |
| 212 LS 04238 (vertex buffer job) | 5.0 | 4.9 |
| 219 LS 208B0 (vehicle job) | 4.6 | 4.5 |
| Next: 219 LS 20C70 4.4, `motorstorm_vehicle_update_entry` 4.3, 210 LS 097E8 3.8, 210 LS 0AEE8 3.1 | | |

Largest self-time symbols of the lanes: `spu_step` 10.5 %, `interp_run_until_impl` 8.8 %,
`spu_sf_sum` 6.7 %, `pk_b_00A87C` 6.2 %, `VCRUNTIME140` memory functions 4.8 %, `stage_hash_bytes`
4.1 %, `mfc_do_transfer_mode` 2.9 %, `spu_drain_call_scoped_body_impl` 2.8 %.

## 5. Levers, ranked by main-thread time per riding frame

### 5.1 Job waits: 17.03 ms per frame

- Vehicle job 6.51: 3.79 queue time, 2.72 run time. `--spurs-wait-priority` is on and acts
  (`[SPURS_WAIT_PRIORITY] waits=207725 boosted_jobs=102040` for the run), but it gives a lane only
  when a lane is free. In 84 % of the queue ticks 5 or 6 lanes are busy.
- PVS job 6.20: one serial unit 2.70 (13.78 in phase D), parallel batch 2.84.
- Havok step 4.32: the spin wait of a task is 13 % of the Havok SPU time. The four tasks do not
  form a serial chain: all four are awake in 78 % of the wait samples ([HAVOK_STEP.md](HAVOK_STEP.md)).

### 5.2 CPU surface readback: 3.61 ms per frame (+0.17 snapshot, +0.47 deformation delay)

See section 2.4. The frame clock thread waits for the GPU in 78 % of the time.

### 5.3 Lifted code on the main thread: 17.20 ms per frame

Self time by family: lifted PPU bodies 14.56; `ntdll` memory functions 1.33; PPU runtime, HLE and
RSX runtime 0.43; native game code 0.38; other 0.32.

| Inclusive caller (ms/frame) | Children (ms/frame) | Leaves (self ms/frame) |
|---|---|---|
| `Server::Update` 8.84 | `MotorStorm::Update` 7.83 | |
| `CharacterSystem::Update` 1.86 | `Character::Update` 1.86, `ApplyRagdoll` 1.12, `DoRagdollFeedback` 1.01 | `hkKeyFrameHierarchyUtility::applyKeyFrame` 0.29 |
| `HavokUpdate` 1.86 | `StepVehicles` 1.57, `applyActionPhase4` 0.85, `WaitForCompletionSPU` 0.29 (busy part) | |
| `AIRACEMANAGER::Update` 1.51 | `DRIVER::Update` 1.39, `GetAvoidanceForces` 1.10 | `CalcLocalTransformFromGlobal` 0.47, `DRIVER::GetVehicleToAINodeAvoidanceForce` 0.44 |
| `EvaluateWorldTransforms` 1.44 | `SceneObjectListGroup::Evaluate` 1.04 | `memcpy` 1.33 in the scene evaluate adapter, `motorstorm_scene_evaluate` 0.32 |
| `SyncWorldTransforms` 0.43 | | `SceneObjectList::RigidBodyTransformsSet` 0.25 |
| `PS3JoystickDevice::Poll` 0.28, `ParticleEffects::Update` and `End` 0.50, `AIHelperSystems::update` 0.29 | | |
| `Client::Update` 8.21 | `MotorStormRender::Render` 7.54 | |
| `viewRenderWorld` 5.10 | `View::Execute` 2.60, `VehicleMud::Render` 0.73, `ShadowMapModule::GenShadowMap` 0.67, `PostEffectsInstance::Apply` 0.26 | |
| `RenderCommandExecutor::Execute(RenderCommand)` 2.60 | `Technique::Start` 2.14, `RenderSystemATG::DrawIndexed` 1.85 | `Execute(RenderCommand)` 0.34, `FwMemcpy` 0.21 |
| `worldUpdate` 2.00 | `CharacterSystem::PrepareForRender` 0.52, `ComputeVisibleSets` 0.42, `trailMaker::AddTrailMark` 0.42, `VehicleAudioSystem::UpdateVehicle` 0.23 | `VertexBuffer::LockInternal` 0.37 (with `memcpy` 0.38), `hkQsTransform::get4x4ColumnMajor` 0.24 |
| `audioUpdate` 0.60 | `AudioMixerRack::Render` 0.22 | `ps3_indirect_call_impl<0>` under `AudioMixerSubBus::Render` 0.26 |

The scene evaluate adapter `motorstorm_scene_evaluate` (`src/motorstorm/scene_hierarchy.cpp`) is bound
to `func_006BEAE0`. `SceneObjectListGroup::Evaluate` calls it 24 times per frame (4 passes over 6
lists). The word copy loop of the adapter copies 4 bytes per `std::memcpy` with a byte swap.

### 5.4 Lane work that limits a wait

- Vehicle wait: the queue part is held by the policy interpreter (7.46 lane-ms per frame) and the
  particle job (6.5 lane-ms per frame). The run part is the native vehicle kernel.
- PVS wait: the serial unit is 56 to 60 % exact float helpers and 37 % visibility adapter
  (`motorstorm_us_visibility_classify`, `vis_dot`).
- Havok wait: `hkSemaphoreBusyWait::acquire` 2.00 and `spu_ls_write128` 1.51 ms per frame.
- The policy interpreter is 22.4 ms per frame of lane time in the riding pool and runs in each wait.

### 5.5 Final table

| Lever | ms per frame (riding) | owner | bounded change | risk |
|---|---|---|---|---|
| 1. Vehicle job waits in the queue | 3.79 of the 6.51 wait (main-thread limit) | SPURS admission: `vendor/ps3recomp/libs/spurs/cellSpurs.c`, `spurs_wait_priority.h`, `src/motorstorm/job_wait_adapter.cpp` | Hold one lane for the job list of a marker wait while `wait_priority_owner` is set (particle workload on at most 5 lanes) | Particle work moves to the frame end; lanes are at 2.83 of 3 cores; a later wait can get longer. The dump cannot decide this. |
| 2. Serial PVS unit on one lane | 2.70 (13.78 in phase D) of the 6.20 wait | PVS image: `build/generated/spu-tree-hk3/spu/jobmod_056ac0eea1a6_e12270` (LS 044F8, 0AFE0, 097E8, 0AEE8); `src/motorstorm/visibility_batch.c` | Host float operations instead of the exact float helper calls on this path, or the native PVS kernel (`--native-pvs`) | Visibility can classify differently (objects pop); the helper calls come from lifted code. |
| 3. Scene evaluate copies on the main thread | 1.65 of 17.20 busy | `src/motorstorm/scene_hierarchy.cpp` | Word-wise byte-swapped copy without a 4-byte `memcpy` per word | Low: same bytes; the adapter is compared with the original. |
| 4. Havok step | 4.32 wait | Havok task image (lifted, `spu_0001_at_00F06000`); task launch in `vendor/ps3recomp/libs/spurs/cellSpurs.c` | `--spu-fingerprint-cache 1` for the launch (0.65 ms per step, not measured); native port of the semaphore wait and the local store store path of the task image | The tasks and the two PPU workers wait for each other ([HAVOK_STEP.md](HAVOK_STEP.md)): 1.09 ms per step the workers, 0.92 ms the tasks. More PPU workers gave no gain and a stop ([Operations](../OPERATIONS.md)). |
| 5. CPU surface readback | 3.61 (+0.17 snapshot) | `vendor/ps3recomp/libs/video/rsx_cpu_surface.inc` (`cpu_surface_request`), `rsx_d3d12_backend.c` (`cpu_surface_flush_recorded`, `wait_for_gpu`), `scripts/run.py` | Read the copy of the previous frame when the current copy is not ready, or put the draws before the read into their own command list | Exposure lags one frame; a command list split changes the state tracking of the backend. |
| 6. Render command path of the main thread | 2.60 of 17.20 busy | Lifted renderer guest code (`RenderCommandExecutor::Execute`, `Technique::Start`, `DrawIndexed`) | Native binding of the command list executor | Large surface; each draw changes guest state. |
| 7. Vehicle job run time | 2.72 of the 6.51 wait | `src/motorstorm/vehicle_update.c` (native kernel, 18 exact float helper calls) | Host float operations for the helper calls of the kernel | Vehicle dynamics can differ (fallbacks and mismatches are 0 today). |
| 8. Policy interpreter on the lanes | 22.4 lane-ms per frame; it holds the lanes in the vehicle queue part | `vendor/ps3recomp/runtime/spu/spu_interp.c`, policy module lift `spu_0002_policy_10135e00` | Lift the hot policy paths that dispatch jobs | `SPU_PM_INTERP=1` is required by the owned job bridge ([Vendor](../VENDOR.md)). |

Items 3, 6 and 7 cut busy time, not wait time. Only items 1, 2, 4 and 5 shorten a wait of the main
thread.

### 5.6 What the data cannot decide

- Which surface `PostEffectsInstance::FrameStart` reads (three surfaces are prefetched).
- Whether a shorter vehicle queue moves the time to the PVS wait or to the frame end.
- Why the serial PVS unit runs on one lane (job design or lane start order), and why it takes 13.8 ms
  per frame in phase D and 2.7 ms in the other riding phases.
- The guest function under `func_00842E74`.
- The cost of the sampler itself: this run has the dense sampler on, and no run of this scene exists
  without it. The no-sampler p50 of this exe is 20.19 ms in the standing scene, which is a different
  scene.
- Per-frame job counts: the counters in `native.err` have no timestamps and include the menus.

### 5.7 Measured effect on the frame time

Method of all rows: alternating chains with the menu replay of the race start
and the throttle hold, the same opt-in launch line in both arms. A run counts
only when the launcher observed the target screen and the replay record
`menu-replay.json` holds the acknowledged throttle hold (`gameplay_hold`, mask
`0x0200`). Runs with a minimized window leave `pad.txt` empty, so that file is
not the evidence. The window is the last 1800 frames of each run, about 38 s.
The value is the p50 of `dt_ms`. Welch t uses the p50 of each run. A negative
value is a shorter frame.

Limit of the method: the standard deviation inside an arm is about 1.1 ms for
this window (pooled over chains A to H). With 3 runs per arm, t = 2 needs a
difference of about 1.8 ms. A smaller difference has no evidential value, in
both directions.

| Where | Change | Date, build | Runs with / without | p50 difference, Welch t | Result |
|---|---|---|---|---|---|
| Lane time | Home pass of the policy lanes, `--spu-pm-home-pass 1` | 2026-12-09, `main` `32347b97`, exe `e5ba46679c4d` | 3 / 4 | -0.11 ms, -0.14 | No change. The -1.26 ms of chains 5 and 5b did not repeat. |
| PVS wait | Fast float forms in the visibility slice, commit `fd878054` | 2026-12-06, exe `a924743b6cc3` against `w3-int-mccp` | 4 / 4 | -1.12 ms, -1.41 | Not outside the noise. |
| PVS wait | `--native-pvs 1` against `0`, one exe | 2026-12-07, exe `46de228bbb74` | 4 / 4 | +0.45 ms, +0.21 | No change. The kernel was refused, so both arms run lifted code. |
| Main thread busy | Scene evaluate copy (#456) in a build with five inputs, exe `816751bd60e9` | 2026-12-08, against exe `1cab9397b8c3` | 3 / 3 | +0.14 ms, +0.23 | No change. The build is not an isolated arm of #456. |
| Main thread busy | `--native-calc-local-transform 1` (#458) | 2026-12-08, exe `1cab9397b8c3` | 3 / 3 | +0.20 ms, +0.27 | No change. |
| Main thread busy | `--native-scene-list-hot 1` (#461) | 2026-12-08, exe `1cab9397b8c3` | 3 / 3 | +0.35 ms, +0.46 | No change. |
| Havok step, lane time | IPM ring and 32-slot MFC registry (#453), LS 128-bit inline (#459), with the six other commits of the stack, exe `1cab9397b4c3` | 2026-12-08, against `main` exe `e7812a53faa3` | 3 / 3 | -0.39 ms, -0.38 | No change. |
| Havok step, lane time | The same stack with #467 and #469, exe `4ceb6318f493` | 2026-12-09, against `main` exe `e5ba46679c4d` | 3 / 3 | +1.15 ms, +0.70 | No change. |
| Lane time | `--spu-dma-fast 1` (#467) | 2026-12-09, exe `4ceb6318f493` against `main` exe `e5ba46679c4d` | 3 / 3 | -0.64 ms, -0.64 | Not outside the noise. |
| Main thread busy | `--native-vehicle-avoidance 1` (#469) | 2026-12-09, exe `4ceb6318f493` | 3 / 3 | -1.08 ms, -1.34 | No statement. The native body ran once per run and fell back 32767 times, so the arm equals the arm without the switch. |
| Surface read | Stale read of the exposure target, `--cpu-surface-stale 02A30480` (#445) | 2026-12-08, `build/w3-int-stale` against `build/w3-int-ref` | 3 / 3 | -2.65 ms, -2.20 | The two arms are different builds. The new build with the switch off has no valid run. The switch alone shows no difference (2 excluded runs, p50 22.5 and 23.8 ms). |
| Lane time | `SPU_FLOAT_TRUST_SCOPE` macro on for the whole build (#471), with the code of #473 in the build and its switches off | 2026-12-09, exe `36921590796e` against `main` exe `e5ba46679c4d` | 4 / 4 | -0.55 ms, -1.39 | No change. Another process used about one core of the host during the runs. |
| Frame clock | `RSX_HEAD_HINT=1` (#473): the pump takes no lock while the surface request queue is empty | 2026-12-09, exe `36921590796e` | 1 / 2 | no statement (n = 1) | No statement. The arm has one valid run, p50 21.59 ms. The other run rides without the target screen. |
| Frame clock | `RSX_SERVICE_AT_BOUNDARY=1` (#473): the end of a FIFO drain serves the prompt queue | 2026-12-09, exe `36921590796e` | 1 / 2 | no statement (n = 1) | No statement. The arm has one valid run, p50 20.73 ms. The other run stalls in the race load. |
| Frame clock | `RSX_COPY_INTO_WRITER_BATCH=1` (#473): the copies of the surfaces this batch wrote join the batch | 2026-12-09, exe `36921590796e` | 0 / 2 | no value | No frame time. Both runs stall in the race load. This is the only switch with 2 of 2, so it is the cause. The switch stays off. |
| Frame clock | `RSX_FENCE_NONBLOCK=1` (#473): the surface wait uses the fence of the last batch that wrote that surface | 2026-12-09, exe `36921590796e` | 0 / 2 | no value | No frame time. One run stalls in the race load, one run rides without the target screen. |
| Frame clock | The five switches of #473 at once | 2026-12-09, exe `36921590796e` | 0 / 2 | no value | No frame time. Both runs stall in the race load. Chain K holds the same arm valid in 2 of 8 runs. |
| Frame clock | `RSX_NO_BATCH_RETIRE=1` (#473) with `RSX_DRAIN_OVERLAP=1` on | 2026-12-09, exe `36921590796e` against the same exe with no switch | 2 / 2 | -1.57 ms, -3.48 | Below the limit of the method: n = 2. Chain M repeats this pair with 6 runs per arm. |
| Frame clock | The same switch, the chain M repeat of the same pair | 2026-12-09, exe `36921590796e` against the same exe with no switch | 5 / 5 clean runs, of 6 runs per arm | -0.94 ms, -1.73 | Not outside the noise. The window is the ride: 1 s after the acknowledged hold to the end. The last 1800 frames give -1.02 ms, t -1.22. All 6 valid runs per arm give -0.09 ms, t -0.08. Two runs are excluded: other processes used 3.3 and 4.9 cores. |
| Lane time | The native SPU services arms on top of `RSX_NO_BATCH_RETIRE=1`: `SPU_PM_HOME_PASS=1`, and `SPU_PM_NATIVE_SVC` off with `MS_NATIVE_PVS=1` | 2026-12-09, exe `36921590796e` | 4 / 3 | -1.24 ms, -0.89 | Inconclusive: 8 of 16 runs had 3.1 to 4.8 cores of other processes. Under the 3-core limit the reference arm keeps 1 run and the harness arm 2, so no Welch test exists. The chain record names the lever `RSX_PM_NATIVE_HARNESS`; the launch record of that arm holds `SPU_PM_HOME_PASS=1`. |
| Vehicle job queue | `SPURS_LANE_CAP=5`: one workload holds at most 5 of the 6 lanes, so one lane stays free for the next kicked job list. Trial commit `6ebd9d1c` on `c9a9c09b` with #482 merged; the switch is not on `main` | 2026-12-10, exe `99992aa81ce6` against the same exe without the switch | 3 / 3 | -0.46 ms, -0.51 | No change. The arm with the switch prints `[SPURS_LANE_CAP] cap=5 nspus=6` in `native.log`. |
| Vehicle wait | `--spurs-kernel-notify 1`, `--spurs-wait-priority 1`, `--spurs-marker-wake 1`, each alone and all three | 2026-12-10, exe `99992aa81ce6`, one run per option | - | - | Invalid test. The common arguments of the chain guard (`temp/wave2_followup_ab.sh`) carry the three options and `--spurs-lanes 6` for each arm, so each arm ran with the three options on. Mean of the vehicle marker wait `0x8AC670` in the last 30 s: 735, 818, 744, 944 and 903 us in the five runs. This is the run to run noise of one run per arm: 735 to 944 us. The effect of the three options is not measured on this build.
| Vehicle wait | `--spurs-wait-kick 1` (#497): a kick at the start of a marker wait | 2026-12-10, exe `4f962d482d3b` against `main` exe `7d35116ab718` | 4 / 4 | +0.77 ms, +0.45 | No change. Ride window +0.95 ms, t +0.90. |
| Vehicle wait | `--spurs-wait-kick 1 --spurs-kernel-poll-us 250` (#497) | 2026-12-10, exe `773f301992bf` against `main` exe `7d35116ab718` | 4 / 4 | +1.55 ms, +1.15 | No change. Ride window +1.44 ms, t +0.89. The kernel poll interval is not the limit of the vehicle wait. Other agent processes used the host during both chains: the reference arms have p50 22.7 and 24.3 ms. |
| Main thread busy | Register promotion of the lifted PPU tree: each function keeps the used context fields in a stack copy (`ppu5-rpp3-20261210`, made from `ppu5-mainlift-20261204`) | 2026-12-10, exe `089a61522672` against exe `cdb7062d9047` | 4 / 4 | -0.56 ms, -1.30 | Not outside the noise. The first reference run ends in the death cam (p50 19.58 ms). Without it: -0.97 ms, -2.40. |
| Lane time | Home pass of the policy lanes, `--spu-pm-home-pass`, one exe | 2026-12-10, exe `cdb7062d9047` | 6 / 6 | +0.56 ms, +1.09 | No change. The ride window gives +0.04 ms. The dense profile with the home pass shows the same main-thread states (section 11). |
| Surface read | Stale read of the exposure target, `--cpu-surface-stale 02A30480` (#445), one exe | 2026-12-10, exe `cdb7062d9047` | 6 / 6 | -2.04 ms, -1.94 | Not outside the noise at t = 2. The mean gives -2.68 ms, t -1.96. Frames over 33 ms: 8.59 % against 2.64 %. The ride window gives -1.04 ms, t -1.21. |
| PVS wait | `--native-pvs 1` against `0`, one exe, with the kernel admitted in mode 1 under the policy module service (branch `perf/pvs-shadow` on the lane stack `d8dec3d63393`) | 2026-12-11, `build/w5-pv` exe `0faec9537b3d` | 3 / 3 | -0.12 ms, -0.14 | No change. Ride window +0.09 ms, t +0.10. Counters of the mode 1 ride: the kernel starts for each call, then stops at an interrupt (109720 of 143360 calls at the fifth print) or gives the rest to lifted code (33640 calls). |
| Lane time | Visibility batch commits, commit `e883b243` on the lane stack (`build/w5-lb`) | 2026-12-11, exe `81017dc0447d` against `build/w5-ds` exe `25fdeae53cee` | 3 / 3 | -0.43 ms, -0.81 | No change. Ride window +0.14 ms, t +0.31. |
| Vehicle job queue | Native job dispatch, `--spu-native-job-dispatch 1` (`build/w5-jd4`, lane stack plus the counter print of the dispatch gate) | 2026-12-11, exe `6b1efdd62a0a` against `build/w5-ds` exe `25fdeae53cee` | 3 / 3 | +0.57 ms, +0.59 | No change. Ride window +0.46 ms, t +0.43. The verify ride counts 458752 gate entries, 0 native jobs and 458751 handoffs to the interpreter. |
| Vehicle job queue | SPURS applied maximum contention of the workloads, arms `mc1` and `mc2` against `mc0`, one exe (commit `06923d1a`, `build/w5-mc`); `mc0` applies maxCapplied 5 for wid 0 to 3 and 1 for wid 4, `mc1` applies 5 for wid 0 to 3 and 2 for wid 4, `mc2` applies 6 for wid 0 to 4 | 2026-12-11, exe `8105aa4151ed` | 3 / 3 for each arm | +2.85 ms, +0.99 (`mc1`); +2.82 ms, +1.73 (`mc2`) | No gain. The ride window gives +1.58 ms, t +0.72 (`mc1`) and +1.13 ms, t +0.80 (`mc2`). |
| Main thread busy | The three PPU native switches, one per arm: `--native-calc-local-transform 1` (#458), `--native-scene-list-hot 1` (#461), `--native-vehicle-avoidance 1` (#469), then all three | 2026-12-11, exe `4af823c8ec71` | 2 / 2 | +0.77 ms, +0.62; +0.38 ms, +0.23; +0.89 ms, +2.47; +0.02 ms, +0.01 | No gain. Ride window: +1.27 ms, t +6.91; +1.92 ms, t +5.38; +0.47 ms, t +0.78; +0.38 ms, t +0.32. Each switch makes the ride longer in this build. |
| Main thread busy | `__restrict` on the `ctx` parameter of the lifted functions, build option `PORT_PPU_RESTRICT` (#508) | 2026-12-11, no ride | no value | no value | Dropped. The unit rewrite changes 7857 of 7857 definitions. The object is 946 bytes smaller of 150 MB. No frame time was measured. |
| Main thread wait | Thread priority boost by 2 for 300 ms at the race for the roles `spurs_pm`, `spurs_kernel` and `main`, one exe | 2026-12-11, `build/w5-ds` exe `25fdeae53cee` | 4 / 4 | -0.40 ms, -0.79 | No change. Ride window -0.59 ms, t -0.96. Race scene -0.77 ms, t -0.76. Frames over 33 ms: 7.01 % against 3.96 %. |
| Havok step | Fingerprint cache of the Havok SPU task launch, `--spu-fingerprint-cache 1`, one exe | 2026-12-11, `build/w5-ds` exe `25fdeae53cee` | 4 / 4 | -0.30 ms, -1.14 | Not outside the noise. The mean gives -0.51 ms, t -1.32. Ride window -0.01 ms, t -0.02. Race scene +0.62 ms, t +1.15. The hash holds 86 of 4664 ticks of one Havok PPU worker in the low-rate profile: about 0.37 ms per frame at most. |

What the profile of `main` adds to the row of the surface read: during the
2.54 ms per frame of the surface read, the lanes run the PVS job (8.32 lane-ms
per frame). The stack build with the stale read has no surface wait (0.03 ms)
and a longer PVS wait (4.00 against 2.34 ms). The wait moves to the next job
[inference: one run of each build].

Two failure classes of the #473 rows:

- Race load stall: the replay sends all six menu steps and the throttle hold,
  all acknowledged. The game then draws the old menu at 60 presents per second
  and reads no pad command again. The run closes after 69 to 71 s with `Input
  receipt missing`. Builds of `main` show the same stall (chain G 1 of 8, chain
  H 2 of 13, chain K `base` 2 of 6), so #473 does not add the failure.
- A ride without the target screen is a limit of the replay profile, not an
  effect of a switch. The rider wrecks in the first race seconds, so the caption
  `BOOST` never appears and the capture budget of 100 frames ends. Chain F run 7
  had the same outcome with no switch at all.

## 6. Limits of the dump

- One run, one track section (the first 60 s of the race after the start), two wreck states inside the
  window. W1 starts before the window (csv 106.0 s by signature).
- Phase D (8.5 s, 51.8 ms frames) has no death marker. Its signature is "riding".
- The chains come from a stack scan of at most 24 frames, not from an unwind. Stale return addresses
  occur (for example 2 of 62 transform-wait samples in the riding phases).
- Ticks are 2.07 ms apart at the median and 3.64 ms at p90. Episodes below 2 ms are under-sampled.
- `frames.csv` ends 0.92 s before the dump.
- Lifted SPU functions have no names. Units are image and LS address.
- The sampler thread is not in the dump as a role; its own time is not counted.

## 7. Marker waits of the main thread

Method (2026-12-10): one run of build `w5-k` (head `6ebd9d1c`, exe `99992aa81ce6`)
with `--profile-job-waits`. The job wait adapter prints the start time and the
end time of each marker wait of the game that it completes. Run
`20261210T002717.736854Z`, window: the last 30 s. The frame p50 of the run is
20.69 ms. All 70588 waits of the window are on the main thread. At 48 frames
per second, the main thread completes 49 marker waits in one frame.

| Caller | Waits per frame | Mean | p10 | p50 | p90 | p99 | Max | Time per frame | Markers |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 0x8AC670, `SpuVehicleHandler::Wait` (job list of image 219) | 4 | 735 us | 387 us | 661 us | 1211 us | 1820 us | 2900 us | 2.88 ms | 0, 15, 30, 45 of 60 |
| 0x87D2D4 | 33 | 36 us | | | | | 3384 us | 1.21 ms | 16 to 50, step 2 |
| 0x87EF9C | 0.6 | 487 us | | | | | 1204 us | 0.30 ms | 16, 17 |
| 0x727258, 0x6F8C60, 0x6F731C | 12 | below 1 us | | | | | 12 us | 0 | |

Facts:

- The four vehicle waits use one object (`0x4004C510`, owner `0x4004C580`).
  The mean by marker is 667, 797, 879 and 597 us. A wait ends after a mean of
  89 polls and 25 cooperations of the adapter.
- Between two vehicle waits, the main thread runs a mean of 366 us.
- The 33 waits at `0x87D2D4` form a loop: a wait of 36 us, then 46 us of work
  of the main thread, then the next wait. The loop costs 2.7 ms per frame.
- The other waits of the profile of `main` (Havok step, CPU surface read, the
  PPU wait of the PVS job) are not marker waits of the adapter. They are not in
  this table.
- The coordinator of the SPURS instance polls the ready bytes and the signal
  bits of the workloads with `Sleep(1)` when `--spurs-kernel-notify` is off.
  On Windows a `Sleep(1)` takes 1 to 2 ms. A kick that the game makes with an
  inline store waits for the next pass of the coordinator
  [inference: part of each wait].

Limit: one run, with the print cost of the profile (one line per wait).

Second run (2026-12-10): exe `cdb7062d9047` (trial commit `672c9c2d` on `main`, full
set of section 9 with `--cpu-surface-stale 02A30480`), run
`20261210T125424.330413Z`, window: the whole run. Frame p50 19.81 ms.

| Caller | Waits | Mean | p50 | p90 | p99 | Max |
|---|---:|---:|---:|---:|---:|---:|
| 0x8AC670, vehicle job list | 18008 | 781 us | 727 us | 1213 us | 1643 us | 4106 us |
| 0x87D2D4 | 149454 | 84 us | 0 us | 299 us | | |
| 0x87EF9C | 2328 | 497 us | | | | |
| 0x727258 | about 0 | 0 us | | | | |

At 4 vehicle waits per frame (first run), the vehicle list holds 3.1 ms per frame.
The mean per wait is inside the run to run noise of the first run (735 to 944 us).
The stale read does not shorten the vehicle wait.

## 8. GPU time and the frame clock thread

Method (2026-12-10): one run of build `w5-k` (head `c9a9c09b`, exe
`71c57596eb4a`) with `RSX_PHASE_STATS=1`, the replay of the race start with
the throttle hold. Run `20261209T234023.469038Z`, window: the last 1800
presents.

| Value of the window | Result |
|---|---:|
| Frame time, p50 (p90, p99, mean) | 19.73 ms (23.58, 31.05, 20.40) |
| GPU time per present, mean | 5.71 ms |
| GPU time per report row: p10, p50, p90, max | 3.89, 5.35, 8.32, 9.21 ms |
| CPU time of the frame clock thread per present | 3.53 ms |
| Of which: prepare, replay, post, present, drain | 1.77, 1.14, 0.29, 0.23, 0.09 ms |
| Gap of the frame clock loop per present | 16.87 ms |
| Draws, small draws, PSO binds per present | 1900, 172, 337 |

Facts:

- The GPU timestamps cover the batches of the backend. The present itself is
  not in the GPU time.
- A `[RSXPHASE]` line prints its ms values per counted loop iteration
  (`frames=`). The ratio `frames / presents` is 3.66 in the window. The
  counters `ops`, `draws` and `small` are counts of the report row.

Conclusion: the GPU and the frame clock thread do not limit the frame. The
guest main thread limits the frame.

Limit: one run. The window holds 2 death cams (33 s).

### 8.1 Second run on the K build

Method (2026-12-10): one run of exe `cdb7062d9047` (trial commit `672c9c2d` on
`main`, full set of section 9) with the renderer phase statistics on (file
`rsx_phases.csv`). Run `20261210T131813.286781Z`, 21520 rows. Window: the last
1800 frames.

| Value of the window | Mean | p50 | p90 | p99 | Max |
|---|---:|---:|---:|---:|---:|
| CPU time of the RSX thread per frame | 1.357 ms | 1.304 | 2.166 | | 12.956 |
| Of which: prepare | 0.596 ms | | | | |
| Of which: replay | 0.366 ms | | | | |
| Of which: drain | 0.213 ms | | | | |
| Of which: post, present | 0.087, 0.087 ms | | | | |
| GPU time per frame | 1.753 ms | 2.083 | 3.152 | 3.830 | 4.559 |

Draws per frame: 579.2 (small draws 61.5), shader resource views 2.4, operations
580. The GPU time is valid for 1799 of the 1800 frames. The columns
`gpu_small_ms` and `gpu_other_ms` are 0: that run does not measure them.

Facts:

- The middle 1800 frames give 1.639 ms of CPU time of the RSX thread and 1.439 ms
  of GPU time (p50 1.204) for 592.9 draws.
- The frame p50 of the last 1800 frames is 20.6 ms. The RSX thread uses 1.36 ms
  and the GPU stays below 4.6 ms. The renderer is not the limit. The frame is
  limited by the CPU time of the guest threads.
- The GPU time per frame is lower than in section 8 (5.71 ms for 1900 draws).
  The two runs use different builds. This run does not give the cause.

Limit: one run.

## 9. Launcher options

Method (2026-12-10): replay of the race start with the throttle hold, one run
per arm, window of the last 1800 frames and the ride without the death cam.
Each arm of the second chain is the full set of the measured configuration
with one group removed or one option changed. The commands run
`scripts/run.py` without the argument set of the chain guard, so each option
comes from the command line.

Groups of the measured configuration:

| Group | Options |
|---|---|
| A | `--d3d12-debug 0 --vsync 0` |
| B | `--texture-retention 1 --texture-watch 1 --vertex-cache 1` |
| C | `--submit-draws 1024 --drain-overlap 1 --prompt-flip` |
| D | `--cpu-surface-fast 1 --cpu-surface-snapshot-fast 1 --surface-prefetch 1 --eager-surface-submit 1` |
| E | `--depth-observer --native-depth 1 --fastmem-spin-detector 0 --rsx-switch RSX_DEFORM_TARGETS=00A80500 --rsx-switch RSX_DEFORM_BUFFER=1 --rsx-switch RSX_VP_COMPACT=1` |
| G1 | `--native-owned-jobs --jobmod-header-fnv --pm-native-services --native-policy-pass` |
| G2 | `--native-particle-thresholds 1 --native-particle-collisions 1 --native-particle-random 1 --native-vehicle-update 1 --native-particle-kernel 1 --native-visibility-batch 1` |
| SP | `--spurs-kernel-notify 1 --spurs-wait-priority 1 --spurs-marker-wake 1 --spurs-lanes 6 --spu-task-pool 1 --spu-inplace-merge 1` |
| X | `--native-pcm-cubic 0 --native-pvs 0 --native-visibility 0 --native-compressor-block 0 --texture-cache-mib 512 --texture-mips 0 --havok-threads 0 --rsx-switch RSX_NO_BATCH_RETIRE=1` |

### 9.1 Defaults with one group added

Base: the launcher defaults with `--rsx-switch RSX_NO_BATCH_RETIRE=1`.
Build of the trial branch, exe `a451456ce173`. Window: the ride without the
death cam, p50 in ms. One run per arm.

| Arm | p50 ms |
|---|---:|
| Defaults | 128.7 |
| Defaults + G1 | 80.0 |
| Defaults + G1 G2 | 91.7 |
| Defaults + G1 G2 SP | 81.5 |
| Defaults + G1 G2 SP + B | 62.0 |
| Defaults + G1 G2 SP + C | 162.9 |
| Defaults + G1 G2 SP + D | 67.4 |
| Full set (A B C D E G1 G2 SP X) | 18.8 |

No single group added to the defaults gives the frame time of the full set.

### 9.2 Full set with one group removed

Exe `8862ab5ee11b` (the same build flags; PR 483 and an inactive instruction
counter came in between). Reference arm: all groups.

| Arm | Last 1800 frames, p50 (mean) ms | Ride, p50 (mean) ms | Result |
|---|---:|---:|---|
| Reference | 20.4 (20.8) | 20.9 (22.0) | |
| Without B | 41.9 (73.2) | 104.3 (93.8) | B holds the frame |
| Without E | 40.0 (40.7) | 38.5 (37.9) | E holds about 19 ms |
| Without SP | 26.2 (26.3) | 25.5 (25.9) | SP holds about 5 ms |
| Without G1 | 17.7 (67.4), p90 190.7 | 82.9 (102.5) | 38.4 % of the frames over 33 ms |
| Without G2 | 21.7 (22.8) | 22.2 (23.5) | About 1 ms, inside the noise |
| Without A | 20.6 (21.0) | 21.9 (26.5) | No change |
| Without D | 20.2 (20.6) | 20.1 (22.1) | No change |
| `--spu-inplace-merge 0` | 19.4 (19.9) | 19.2 (21.3) | No change |
| `--target-profile deck` | 20.1 (25.6) | 21.0 (27.0) | No change on the test host |

Facts:

- The launcher defaults run the ride at 128.7 ms p50 on this build. The full
  set runs at 18.8 to 20.9 ms. The presets `--preset race` (launch) and
  `project.py build --preset race` hold this set; see `docs/OPERATIONS.md`.
- `--target-profile deck` is not a model of the Steam Deck. It gives no
  statement about the frame rate on that device.
- Limit: one run per arm. The noise of the method is about 1.1 ms (section
  5.7), so a difference below 2 ms has no statement.

### 9.3 One option changed in the full set

Exe `8862ab5ee11b`. Each arm is the full set of section 9 with one option
changed. One run per arm.

| Arm | Change | Last 1800 frames, p50 (mean) ms | Ride, p50 (mean) ms | Result |
|---|---|---:|---:|---|
| Reference | None (section 9.2) | 20.4 (20.8) | 20.9 (22.0) | |
| Spin detector on | `--fastmem-spin-detector 1` | 33.2 (33.7) | 33.4 (34.1) | +12.8 ms |
| Deform switches off | no `RSX_DEFORM_TARGETS`, `RSX_DEFORM_BUFFER`, `RSX_VP_COMPACT` | 33.9 (33.6) | 32.4 (32.2) | +13.5 ms |
| Wake options off | no `--spurs-kernel-notify`, `--spurs-wait-priority`, `--spurs-marker-wake` | 23.9 (24.2) | 23.1 (23.8) | +3.5 ms |
| Lane count of the game | `--spurs-lanes 0` | 19.5 (20.6) | 19.8 (21.7) | No change |
| New thread per task | `--spu-task-pool 0` | 20.6 (20.8) | 21.2 (22.3) | No change |
| No depth observer | no `--depth-observer`, `--native-depth 1` | 19.0 (19.2) | 20.4 (21.8) | No change |

Facts:

- The spin detector of the PPU fast memory reads costs 12.8 ms per frame
  with the detector on. Each plain read then takes the out-of-line path.
  The launcher gives `--fastmem-spin-detector 0` by default since this
  measurement.
- The three RSX deform switches cost 13.5 ms per frame when they are off.
  Together with the spin detector on, the frame is at 40.0 ms (section
  9.2, without E): the two costs overlap in part.
- The three SPURS wake options hold 2.2 to 3.5 ms.
- The depth observer, `--spurs-lanes 6` and `--spu-task-pool 1` give no
  change in one run. The launch preset keeps them because the measured
  configuration holds them.
- Limit: one run per arm. Each difference above 2 ms is outside the noise
  of the method (about 1.1 ms); the other rows have no statement.

### 9.4 Trials without a valid ride

| Trial | Build | Result |
|---|---|---|
| `SPURS_LANES=8` (eight host lanes) | Trial branch, exe `a451456ce173` and `8862ab5ee11b` | Two runs. The ride did not start: 745 frames at p50 1.70 ms, and 2493 frames with `menu replay failed: Input receipt missing`. Cause: not determined. |
| `SPURS_LANE_CAP=5` (at most 5 lanes for one workload) | Trial branch, exe `99992aa81ce6` | Three pairs. p50 21.64 ms off against 21.18 ms on, Welch t -0.51. No change. |

### 9.5 Launch preset against the measured set (2026-12-13)

Chain `w7pr`. Frame time is `dt_ms` of `frames.csv`. Valid runs only: one
run of arm `pr2` did not observe the menu replay target, and the reader
excludes it. Arm `pr0` is `--preset race` of the launcher at the time of
the chain. That preset held no RSX switch. Arm `pr2` is `--preset race`
plus the switch group `RSX` of the chain. That group holds
`--rsx-switch RSX_DEFORM_TARGETS=00A80500`,
`--rsx-switch RSX_DEFORM_BUFFER=1` and `--rsx-switch RSX_VP_COMPACT=1`.
Arm `pr1` is the full set of the chain. Exe `f9b3fdaa8e2c`, build
`w6-main`, commit `87823f20`.

| Window | Arm | Runs | p50 ms (sd) | p90 ms | Mean ms | Frames over 33 ms |
|---|---|---:|---:|---:|---:|---:|
| Last 1800 frames | `pr0` | 3 | 35.35 (1.33) | 41.97 | 34.37 | 64.39 % |
| Last 1800 frames | `pr1` | 3 | 21.47 (1.78) | 27.96 | 22.12 | 3.17 % |
| Last 1800 frames | `pr2` | 2 | 19.73 (0.62) | 27.50 | 20.91 | 4.39 % |
| Ride | `pr0` | 3 | 33.42 (0.99) | 41.93 | 32.78 | 51.82 % |
| Ride | `pr1` | 3 | 21.28 (0.92) | 30.44 | 22.73 | 6.20 % |
| Ride | `pr2` | 2 | 20.24 (0.12) | 27.58 | 21.70 | 4.62 % |
| Race scene | `pr0` | 3 | 31.51 (0.57) | 42.74 | 34.01 | 41.84 % |
| Race scene | `pr1` | 3 | 23.76 (1.24) | 33.33 | 25.60 | 11.56 % |
| Race scene | `pr2` | 2 | 22.20 (0.16) | 31.39 | 24.25 | 8.52 % |
| Ride without the death cam | `pr0` | 3 | 32.64 (0.20) | 42.59 | 32.61 | 47.63 % |
| Ride without the death cam | `pr1` | 3 | 21.88 (1.09) | 29.17 | 23.53 | 5.65 % |
| Ride without the death cam | `pr2` | 2 | 20.89 (0.02) | 27.47 | 22.41 | 4.32 % |

Delta of the last 1800 frames against `pr0`: `pr1` p50 -13.88 ms (Welch t
-10.83), mean -12.25 ms (t -8.89); `pr2` p50 -15.61 ms (t -17.73), mean
-13.45 ms (t -10.56).

| Arm | Run ids under `temp/runs/` |
|---|---|
| `pr0` | `20261213T070209.020399Z`, `20261213T071011.012215Z`, `20261213T071918.806389Z` |
| `pr1` | `20261213T070741.209113Z`, `20261213T071515.832634Z`, `20261213T072433.637464Z` |
| `pr2` | `20261213T071241.180635Z`, `20261213T072159.233857Z` |

Excluded: `20261213T070440.866637Z` of arm `pr2`. The run did not observe
the menu replay target and ended by the duration limit at 171 s.

Facts:

- The launch preset held no RSX switch. `--preset race` now appends the
  three switches; see `docs/OPERATIONS.md`.
- Arm `pr2` lacks three options of the full set: `--cpu-surface-stale
  02A30480`, `--rsx-switch RSX_NO_BATCH_RETIRE=1` and `--spu-inplace-merge
  1`. Chain `w7lo` measures those three options below.
- Limit: arm `pr2` has 2 runs; the other arms have 3 runs.

Chain `w7lo` (2026-12-13, `ab_logs/chain_w7_args_lo_clean.log` in the
private work log) removes each of the three omitted options from the full
chain set. Method: exe `f9b3fdaa8e2c` of `build/w6-main`, commit
`87823f20`, valid runs only, window last 1800 frames, `dt_ms` of
`frames.csv`. Four runs with a perturbed window are
excluded (`lo21`, `lo31`, `lo41`, `lo51`); `lo12` is replaced by `lo15`.
One run of `lo4` did not observe the menu replay target and is excluded.

| Arm | Without | n | p50 ms (sd) | p90 ms | mean ms (sd) | over 33 ms (sd) | p50 delta, t | mean delta, t |
|---|---|---:|---|---:|---|---|---|---|
| `lo1` | nothing (full set) | 4 | 18.88 (1.13) | 31.48 | 20.84 (0.22) | 7.69 % (3.04) | 0 | 0 |
| `lo2` | `--cpu-surface-stale 02A30480` | 3 | 19.22 (0.32) | 24.98 | 20.18 (0.36) | 3.24 % (2.20) | +0.34, +0.58 | -0.66, -2.80 |
| `lo3` | `--rsx-switch RSX_NO_BATCH_RETIRE=1` | 3 | 19.29 (0.63) | 24.53 | 20.32 (0.73) | 3.63 % (1.06) | +0.42, +0.62 | -0.52, -1.19 |
| `lo4` | `--spu-inplace-merge 1` | 2 | 19.08 (0.54) | 25.34 | 20.02 (0.95) | 4.86 % (2.95) | +0.21, +0.31 | -0.82, -1.21 |
| `lo5` | all three | 3 | 18.93 (0.41) | 25.21 | 20.10 (0.57) | 4.04 % (2.52) | +0.05, +0.08 | -0.75, -2.15 |

None of the three options changes the frame time outside the noise: p50
delta from +0.05 to +0.42 ms (Welch t from +0.08 to +0.62), mean delta
from -0.52 to -0.82 ms (Welch t from -1.19 to -2.80). The preset does not
need the three options for the frame time.

## 10. Frame limit

`--fps-limit N` (PR 483) holds the present of each frame until `1 / N` s
after the previous present. Two runs with `--fps-limit 30` and one run
without the limit, build `w5-k`, exe `8862ab5ee11b`, full set of section 9:

| Arm | p50 ms | p90 ms | p99 ms | FPS |
|---|---:|---:|---:|---:|
| `--fps-limit 30`, run 1 | 33.63 | 33.97 | 41.68 | 29.53 |
| `--fps-limit 30`, run 2 | 33.61 | 33.92 | 43.08 | 29.70 |
| No limit | 19.90 | 23.75 | 32.50 | 48.72 |

The limit works in the game: each limited run prints `[FPSLIMIT] fps=30
prompt=1`, and the p50 of the frame time is 33.6 ms from 20 s after the
start to the end. The physics at the limit takes the console pipeline of 30
FPS (issue #481). The grip at 30 FPS against no limit is not measured; the
user is the oracle for that comparison.

## 11. Profile of the full-set build with the dense sampler (2026-12-10)

Method: one run of exe `cdb7062d9047` (trial commit `672c9c2d` on `main`, full set
of section 9) with the dense sampler on (`PS3_SAMPLE=2`, `PS3_SAMPLE_CHAIN=24`).
Run `20261210T080859.155924Z`, riding window seconds 19 to 107 after the gameplay
hold, 2775 frames, 32.07 ms per frame. The sampler makes the frame longer: the
same build runs at 20.6 ms without it. The shares are valid. Absolute values are
about 1.55 times too large [inference: the ratio of the two frame times].

### 11.1 States of the main thread

| State | ms per frame | Share of frame | Episodes per frame | Mean episode ms | p90 |
|---|---:|---:|---:|---:|---:|
| busy | 16.15 | 50.4 % | 2.57 | 6.28 | 10.69 |
| job wait, vehicle (image 219) | 4.95 | 15.4 % | 1.23 | 4.03 | 7.01 |
| Havok step: `waitForStepWorldFinished` | 4.46 | 13.9 % | 0.99 | 4.51 | 6.19 |
| CPU surface read: `cpu_surface_request` | 2.56 | 8.0 % | 0.64 | 3.98 | 7.05 |
| job wait, PVS (image 210) | 1.96 | 6.1 % | 0.56 | 3.53 | 5.88 |
| job wait, transform | 0.61 | 1.9 % | 0.28 | 2.17 | 2.87 |
| sleep: `rsx_deform_sample` | 0.48 | 1.5 % | 0.17 | 2.81 | 4.22 |
| semaphore wait: AI thread | 0.42 | 1.3 % | 0.19 | 2.27 | 3.01 |
| `lv2_spin_usec` (`GcKernel::SyncPreviousFrameInternal`) | 0.29 | 0.9 % | 0.05 | 6.33 | 13.82 |
| flip wait: `cellGcmSetWaitFlip` | 0.10 | 0.3 % | 0.05 | 2.17 | 2.85 |
| CPU surface snapshot | 0.08 | 0.3 % | 0.004 | 23.33 | 39.70 |

Facts:

- The busy time has no large leaf. The largest self time of one guest function
  is 0.79 ms per frame (`SceneObjectListGroup::Evaluate`, 4.8 % of busy).
  The next are `CalcLocalTransformFromGlobal` 0.53, `reallocalign` 0.42 (called
  from `VertexBuffer::LockInternal` under `trailMaker::AddTrailMark`),
  `RenderCommandExecutor::Execute` 0.39 and `DRIVER::GetVehicleToAINodeAvoidanceForce`
  0.38 ms per frame.
- Family of the leaf: lifted PPU bodies 14.31 ms (87 %), PPU runtime, HLE and
  RSX runtime 1.13, memory functions 0.36, system calls 0.34 ms per frame.
- Inclusive: `Client::Update` 8.25, `Server::Update` 7.75, `viewRenderWorld` 5.21,
  `RenderCommandExecutor::Execute` 3.81, `CharacterSystem::Update` 1.81,
  `HavokUpdate` 1.78, `AIRACEMANAGER::Update` 1.55 ms per frame.

### 11.2 Threads and lanes

| Thread class | Busy ms per frame | Busy share |
|---|---:|---:|
| six SPURS lanes | 67.39 (all lanes) | 35.0 % |
| SPU audio thread | 23.53 | 73.4 % |
| frame clock thread | 18.59 | 58.0 % |
| guest main thread | 16.44 | 51.3 % |
| Havok SPU threads (image 2) | 15.49 (4 threads) | 12.1 % |
| second task set | 12.84 | 40.0 % |
| two Havok PPU threads | 7.82 | 12.2 % |

Sum: 5.08 cores busy. The SPU audio thread runs lifted decode code (`spu1_LS_03010`
3.93, `spu1_LS_09D5C` 3.10 ms per frame). It does not spin.

Jobs of the six lanes in lane-ms per frame: PVS (image 210) 24.39, policy service
without a job 22.05, particle system (image 213) 7.84, vehicle (image 219) 3.64,
policy module (image 3) 2.49, vertex buffer (image 212) 2.46, MP3 decoder (image
218) 2.44, constraints (image 211) 1.15.

### 11.3 Limit of the interpreter share

The sampler puts 18.33 lane-ms per frame into the policy interpreter. The timer
of `--spu-interp-stats` gives another value: six lanes, 1446 to 1569 interpreter
calls per second per lane, 30 us each, 45 to 48 ms per second per lane. That is
under 5 % of a lane. The interpreted code is the interrupt entry of the policy
module (local store lines `0x00A50` to `0x00AC0`, the save and restore loops of
registers 80 to 127) and the handler lines `0x01A20` to `0x01AB0`, `0x02C20` to
`0x02C90` and `0x02750` to `0x027A0`. The A/B of the home pass gives no gain
(section 5.7). The timer value is the better estimate.

### 11.4 The six lanes during the vehicle wait

Method: 2833 wait episodes of the main thread, state "job wait, vehicle", aligned
to the lane samples of the same pass. Mean count of lanes per state, offsets 0 to
6 ms of the episode:

| State of a lane | Lanes |
|---|---:|
| idle (parked or spin wait) | 1.62 to 2.39 |
| policy interpreter without a job | 1.52 to 1.81 |
| native particle kernel (image 213) with its float helpers | 0.90 |
| vehicle kernel (image 219) | 0.25 (0.15 at 3.75 ms) |
| dispatch, gate and drain without a job | 0.23 |
| DMA, channels, local store without a job | 0.24 |

The vehicle job uses 0.25 of 6 lanes while the main thread waits. The wait is a
latency of the job queue, not compute of the job.

### 11.5 Levers after this profile

| Lever | Clean estimate per frame | State |
|---|---:|---|
| Stale read of the exposure target | -1.0 to -2.0 ms (Welch t -1.2 to -1.9) | Measured, not outside the noise (section 5.7). The frames over 33 ms fall from 8.59 % to 2.64 %. The surface read wait of the main thread falls from 2.56 ms to 0.03 ms (one instrumented run each). |
| Vehicle job queue latency | 3.1 ms of wait | Open. A trace run with `[JOB_TRACE]` lines splits the wait (PR #492). |
| Havok step: hash of the task image at each `cellSpursCreateTask` | 0.65 of the 0.73 ms launch per step | `--spu-fingerprint-cache 1`; A/B pending. The timeline of one step is in PR #491 (`docs/research/HAVOK_STEP.md`). |
| Main thread busy time | about 12 ms | Only broad levers: register promotion (-0.56 to -0.97 ms), native copies of hot functions (PRs #456, #458, #459, #461, #469), PGO. |
| PVS job wait | 1.2 ms of wait | Open. |

## 12. Low-rate profile ride (2026-12-11)

Method (2026-12-11 03:58Z to 04:01Z): one run of the standing line
`build/w5-ke` with the sampler at a low rate (`PS3_SAMPLE=20`). Run
`temp/runs/20261211T035841.895023Z`, 7371 frames. The dump
`briefs/lane_ke_slow_20261211_samples.txt` (102.5 MB) with its ride part
`briefs/lane_ke_slow_20261211_samples.txt.ride` (247,181 lines) and the reader
output `ab_logs/pslow_20261211_cycles.log` stay in the private work log.
The chain script did not run the reader (the same `dir=` defect as the jd
chain); the reader ran by hand.

### 12.1 Frame time

| Window | Frames | p10 ms | p50 ms | p90 ms | p99 ms | Mean ms |
|---|---:|---:|---:|---:|---:|---:|
| Whole run | 7371 | 13.51 | 19.32 | 27.34 | 39.75 | 19.81 |
| Last 1800 frames | | | 26.49 | 35.50 | | |

### 12.2 Main thread

First table: mean per cycle of 126.12 ms over 739 cycles, in the state names of
the cycle line. Second table: the same ride per 20 ms frame, in the short names
of the per-frame line. Each row copies its number from that line; the two lines
name the same waits differently.

| State of the main thread | ms per cycle of 126.12 ms |
|---|---:|
| Busy | 70.7 |
| `client_b` | 34.04 |
| `server_b` | 30.98 |
| `present_b` | 5.23 |
| `other` | 0.43 |
| Waits | 55.3 |
| `client_w_pvs` | 16.12 |
| `server_w_havok` | 15.12 |
| `server_w_vehicle` | 13.41 |
| `server_w_other` | 4.91 |
| `present_w_flip` | 4.80 |
| `client_w_other` | 0.95 |

| State of the main thread | ms per 20 ms frame |
|---|---:|
| Busy | 11.2 |
| Waits | 8.8 |
| PVS | 2.55 |
| Havok | 2.40 |
| Vehicle | 2.13 |
| Other | 0.78 |
| Flip | 0.76 |

This agrees with the dense model (busy 12.0, waits 8.0).

### 12.3 The six lanes

Lane compute per 20 ms frame, all 6 lanes summed.

| Job image | lane-ms per 20 ms frame |
|---|---:|
| 210 (PVS) | 15.6 |
| 213 | 7.7 |
| 219 (vehicle) | 7.5 |
| 3 | 6.3 |
| Host | 3.0 |
| 212 | 2.2 |
| 211 | 0.9 |
| 215 | 0.4 |
| Sum | 43.6 of 120 |

Facts:

- Lanes are 36 % busy (274.93 of 756 ms).
- Spread over 6 lanes the lane work is 7.3 ms per frame, about the same as the
  wait of main (8.8 ms). So the waits are lane work on the frame path, not
  only latency.
- Open: how much of the lane time is kernel compute, DMA copies, MFC emulation
  and the policy module.

### 12.4 Frame clock thread and audio SPU threads

The frame clock thread is busy 81.27 of 126.12 ms (64 %).

| Unit | ms per cycle of 126.12 ms |
|---|---:|
| `d3d12_draw_indexed` | 21.84 |
| `submit_record_capacity` | 21.63 |
| `gcm_rsx_process_fifo_unlocked` | 21.60 |
| Other | 6.59 |
| `d3d12_draw_arrays` | 6.53 |
| `present_guest_frame` | 2.68 |

Main waits for the flip 0.76 ms per frame.

| Thread class | Busy ms per 126 ms |
|---|---:|
| Audio SPU threads (`spuasync`, 5 threads) | 140.11 |
| Image 1 | 80.54 |
| Image 2 | 50.38 |

Limit: one run, one window of 3 minutes. Every row of this section is the run
`20261211T035841.895023Z` of the build directory `build/w5-ke`.
