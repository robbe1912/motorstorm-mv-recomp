# Timeline of one Havok step

Run `20261210T080859.155924Z` (exe sha `cdb7062d9047`, launcher arm K, dense sampler, replay ride). The
riding window is sampler time 62.053 s to 151.053 s: 89.0 s, 2775 frames, 32.07 ms per frame. The main
thread waits 4.46 ms per frame in `hkMultithreadingUtil::waitForStepWorldFinished`. This page splits one
step of that wait: when the four SPU tasks start, how long each part runs, where the tasks and the two
PPU workers wait, and when the main thread wakes up. No lever here is a measured gain. Each size is time
in this window. The frame that holds the step is in [the riding frame budget](RIDE_FRAME_BUDGET.md).

The lifted trees of the run are PPU `ppu5-mainlift-20261204` and SPU `spu-tree-frame60`. The task image
is `spu_0001_at_00F06000` (image 2). Line numbers of lifted code are for these trees.

## Method and clocks

1. The sampler reads all threads in one pass. All threads of one pass carry the same time. The
   main-thread sample interval is p50 2.059 ms, mean 2.250 ms, p90 3.561 ms.
2. One step is found through the main thread. Consecutive main-thread samples that wait in
   `sys_cond_wait` under `hkSemaphore::acquire()` and `waitForStepWorldFinished` form one episode
   `[A, B]`. The step start S (the entry of the wait) is in `(t[A-1], t[A]`. The step end X (the wake-up
   of the main thread) is in `(t[B], t[B+1]`. Each offset is uniform. The window has 2743 steps with a
   wait sample: 0.988 steps per frame, 5407 wait samples, 1.97 samples per step. 692 steps have one
   sample, 1495 have two, 556 have three or more. The main thread has 2 samples in `startStepWorld` or
   `hkWorld::stepWorld` outside the wait (0.002 ms per step): S is the end of `startStepWorld`.
3. Each pass gives a state to the two Havok PPU workers (threads with `WorkerThreadFunc` on the stack)
   and to the four Havok SPU tasks (task pool threads with lifted frames of image 2). A worker is
   `asleep` (in `hkSemaphore::acquire()` called by `WorkerThreadFunc`), in the `launch` (in
   `cellSpursCreateTask`), in a `spin` (`hkSemaphoreBusyWait::acquire()`), in the `queue lock`
   (`cellSyncMutexLock` under `hkJobQueue::lockQueue`), or in `work`. A task is `idle` (in the wait of
   the pool thread), in the `sem`aphore wait, in the queue `mutex`, in a `dma` call, in the `queue` code,
   in the `dispatch` code of `hkSpuProcessNextJob`, in `job` code, or in `host` code.
4. Mean time of a state: each pass of a step has its tick weight (half the gap to the neighbour
   passes), the weight of the frame budget. The six wait regimes of section 2 add up to the step length:
   4.514 ms per step, 4.462 ms per frame. `havok_timeline.py --selftest` runs the same estimate on
   60000 synthetic steps (launch 0.2 ms to 1.2 ms, true mean 0.702 ms per step, true step length
   4.483 ms): tick weights give 1.01 times the true launch and 1.01 times the true step length; one
   sample interval per pass gives 1.00 and 0.98.
5. Quantiles: the step length adds a uniform start offset and a uniform end offset. The quantiles of
   the other rows are multiples of the sample interval, so they are coarse.
6. Time after S and time before X come from the uniform phase: share of steps in a state at A times the
   mean interval before A (2.375 ms); share at B times the mean interval after B (2.560 ms).
7. The scripts are in the private work log, folder `HavokStep`. `havok_timeline.py` writes every table
   from the sample cache of the run. `spu2_symbols.py` reads the symbol table of the task image from
   the ELF and checks the size and the fingerprint of the image against the key that the build
   registers (`native-world-input/spu/spu_workloads.c` of the build directory).

## 1. How one step runs

- `hkMultithreadingUtil::stepWorld(float)` (0x00A01674, `ppu_recomp.cpp_004.cpp` lines 511375 to 511388)
  calls `startStepWorld` (line 511382) and then `waitForStepWorldFinished` (line 511388). The main
  thread does no work between the two calls.
- `startStepWorld` (0x00A015D0, lines 511324 to 511371) releases the start semaphore of each worker
  (lines 511348 to 511362).
- `WorkerThreadFunc(void*)` (0x00A0195C, lines 511585 to 512594): the worker takes its start semaphore
  (line 511776), calls two hooks of the simulation object (lines 511847 and 511859), meets the other
  worker at a barrier (`release` lines 511861 to 511866, `acquire` line 511870), and then runs
  `hkWorld::stepProcessMt` (line 511874).
- One hook is `startSpursTask(void*)` (0x004EF930, `ppu_recomp.cpp_002.cpp` lines 222546 to 222604):
  the stack of the dump shows `startSpursTask(void*) < ps3_indirect_call < WorkerThreadFunc`. It reads
  the task count (line 222551) and calls `hkSpuUtil::startSpursTask(hkSpuParams&)` once per task in a
  loop (lines 222575 to 222596, call at line 222589). The count is 4: the dump has four task pool
  threads with lifted frames of image 2, and one step has at most four tasks.
- `hkSpuUtil::startSpursTask` (0x0038B0E8, `ppu_recomp.cpp_001.cpp` lines 415266 to 415356) reads the
  image pointer (line 415277) and calls `cellSpursCreateTask` (0x00D29280, line 415285).
- `waitForStepWorldFinished` (0x00A012E8, `ppu_recomp.cpp_004.cpp` lines 511101 to 511187) takes the
  done semaphore of each worker (`hkSemaphore::acquire()`, line 511179). `hkSemaphore::acquire()`
  (0x00B15714, `ppu_recomp.cpp_005.cpp` lines 241531 to 241578) waits in `sys_cond_wait` (lines 241547
  to 241553).
- Only one worker calls `cellSpursCreateTask` in the dump. This page calls it worker L. The other worker
  is worker P. [INFERENCE] Worker P waits at the barrier (line 511870) during the launch: the code order
  puts the barrier after the hooks, and the start semaphore was released at S.

## 2. Timeline of one step

Per step: mean, p50 and p90 over 2743 steps. "Per frame" is the mean times 0.988. Rows of the tasks are
thread-ms (the sum of the four tasks) or per task.

| Part of the step | mean | p50 | p90 | per frame |
|---|---|---|---|---|
| Step: entry of the wait to the wake-up of the main thread | 4.514 | 4.155 | 6.194 | 4.462 |
| 1. Launch: worker L in `cellSpursCreateTask` (4 tasks, one after the other) | 0.726 | 0 | 2.137 | 0.717 |
| 1a. of it in `spu_workload_fingerprint` | 0.700 | 0 | 2.114 | 0.692 |
| 1b. of it in the other code of the create | 0.026 | 0 | 0 | 0.026 |
| 2. After S until the first task is awake | 0.101 | n/a | n/a | 0.100 |
| 2. After S until 4 tasks are awake | 0.785 | n/a | n/a | 0.776 |
| 2. Awake tasks at one point of the launch (of 4) | 1.40 | n/a | n/a | n/a |
| 3. Awake time of one task in the step (mean of the four tasks) | 3.898 | 4.05 | 5.74 | 3.853 |
| 3a. of it in job code, per task | 1.571 | 1.53 | 2.85 | 1.553 |
| 3b. of it in the dispatch code of `hkSpuProcessNextJob`, per task | 0.525 | 0.51 | 1.42 | 0.519 |
| 3c. of it in DMA calls, per task | 0.445 | 0.50 | 1.09 | 0.440 |
| 3d. of it in host, queue and other code, per task | 0.310 | n/a | n/a | 0.307 |
| 4. Semaphore wait of the tasks, four tasks | 3.287 | 2.032 | 9.009 | 3.249 |
| 4. Semaphore wait, per task | 0.822 | n/a | n/a | n/a |
| 4. Queue mutex of the tasks, four tasks | 0.898 | 0 | 3.093 | 0.887 |
| 4. Queue mutex, per task | 0.224 | n/a | n/a | n/a |
| 4. Awake time of worker L (0.726 of it in the launch) | 4.378 | n/a | n/a | 4.328 |
| 4. Awake time of worker P (asleep 0.980, 0.726 of it in the launch) | 3.534 | n/a | n/a | 3.493 |
| 4. Work of worker L | 2.671 | 2.805 | 4.868 | 2.640 |
| 4. Work of worker P | 2.525 | 2.292 | 4.349 | 2.496 |
| 4. Spin of worker L in `hkSemaphoreBusyWait::acquire()` | 0.728 | 0 | 2.356 | 0.720 |
| 4. Spin of worker P in `hkSemaphoreBusyWait::acquire()` | 0.750 | 0 | 2.774 | 0.742 |
| 4. Queue lock of worker L | 0.253 | 0 | 1.813 | 0.250 |
| 4. Queue lock of worker P | 0.259 | 0 | 1.814 | 0.256 |
| 4. Workers out of work (a worker spins or sleeps, no task waits) | 0.815 | 0 | 2.774 | 0.806 |
| 4. Tasks out of work (a task spins in the semaphore, both workers work) | 0.635 | 0 | 2.122 | 0.628 |
| 4. Both out of work | 0.280 | 0 | 2.022 | 0.276 |
| 4. All run | 1.964 | 2.057 | 4.114 | 1.942 |
| 5. Before X: no task awake | 0.081 | n/a | n/a | 0.080 |
| 5. Before X: fewer than 4 tasks awake | 0.272 | n/a | n/a | 0.269 |
| 5. Main-thread wake-up delay (both workers asleep before X) | 0.127 at most | n/a | n/a | 0.126 |

"n/a" marks a share or a difference that the 2 ms sampler cannot give as a quantile.

The tasks do not form a serial chain. All four tasks are awake in 78 % of the wait samples and for
3.48 ms of the 4.46 ms per frame. One task is awake for 0.40 ms, two for 0.18 ms and three for 0.22 ms.

Job groups of the tasks (thread-ms per step; share of the 15.59 thread-ms awake):

| Group | thread-ms | Share | Main states |
|---|---|---|---|
| Job queue (`finishJobAndGetNextJob`, `lockQueue`, semaphore) | 4.198 | 26.9 % | semaphore 78 %, mutex 15 % |
| Dispatch code of `hkSpuProcessNextJob` | 4.061 | 26.0 % | dispatch 52 %, DMA 26 %, host 14 % |
| Solver Jacobian build | 2.276 | 14.6 % | job 79 % |
| Solver solve (`hkSolveConstraints`) | 1.798 | 11.5 % | job 99 % |
| Solver export (`hkExportImpulsesAndRhs`) | 1.306 | 8.4 % | job 100 % |
| Integrate motion | 1.067 | 6.8 % | job 76 % |
| Build accumulators | 0.886 | 5.7 % | job 34 %, mutex 28 %, DMA 28 % |
| No job function on the stack | 0.10 | 0.6 % | |

Work of the two PPU workers (ms per frame: share of the wait times 4.462 ms):

| Code | worker P | worker L |
|---|---|---|
| Agent collision (`hkAgentNnMachine_ProcessAgent`, `hkAgent1nMachine_Process`) | 1.462 | 1.280 |
| Broad phase (`collideEntitiesBroadPhaseContinuous`, `hk3AxisSweep::updateAabbs`) | 0.375 | 0.791 |
| Queue code (`addJob`, `finishJobAndGetNextJob`, lock) | 0.717 | 0.690 |
| Solver on the PPU (`hkConstraintSolverSetup::solve`) | 0.170 | 0.093 |
| Spin in `hkSemaphoreBusyWait::acquire()` | 0.745 | 0.722 |
| Launch | 0 | 0.738 |
| Asleep | 0.993 | 0.135 |

## 3. What limits the step

### 3.1 The launch: 0.73 ms per step in which no job runs

The launch is dead time on the path of the step. In 894 of 894 launch samples worker P is asleep and
the tasks are idle (2.60 of 4), in the semaphore wait (0.99) or in host code (0.32); 0.01 tasks are in
job code. The fingerprint is 96 % of the launch (0.70 of 0.73 ms):

- `cellSpursCreateTask` (`vendor/ps3recomp/libs/spurs/cellSpurs.c`, line 1361) calls
  `spu_workload_dispatch_owned` with the size of the whole image (line 1357; `task_image_size`, lines 81
  to 119, gives the value of `spu_elf_image_size`, `vendor/ps3recomp/runtime/spu/spu_workload.c` lines
  443 to 480).
- `spu_workload_dispatch_owned` (`spu_workload.c`, line 1941) calls
  `spu_workload_fingerprint(image, image_size)` before it does anything else.
- `spu_workload_fingerprint` (lines 44 to 46) calls `spu_fp_cached`. The cache is off unless
  `SPU_FINGERPRINT_CACHE` is `1` (`vendor/ps3recomp/runtime/spu/spu_fingerprint_cache.h`, lines 164 to
  167). The launcher sets the variable only for `--spu-fingerprint-cache 1`; the default is 0
  (`scripts/run.py`, lines 111 and 331 to 332).
- Without the cache `spu_workload_fingerprint_raw` (lines 33 to 42) multiplies once per byte. The image
  has 124150 bytes, and its FNV-1a-64 is the registered key `0x6E32DC7CD6DED19D` (`spu2_symbols.py` of
  the private work log). One step hashes 4 times 124150 bytes on worker L: 0.70 ms, 1.4 ns per byte.

### 3.2 The work phase: two workers and four tasks wait for each other

After the launch the step is 3.8 ms long (4.51 minus 0.73). In this phase worker L is awake 3.65 ms and
worker P 3.53 ms. Each worker has 2.5 to 2.7 ms of job code and 0.25 ms of queue lock per step. Each
task is awake about 3.6 ms in this phase and has 2.85 ms of code: job code 1.57 ms, dispatch 0.53 ms,
DMA 0.45 ms, host and other code 0.31 ms.

The workers run out of work for 1.09 ms per step (they wait for tasks 0.82, both wait 0.28). The tasks
run out of work for 0.92 ms per step (they wait for workers 0.64, both wait 0.28). The dump cannot say
which side sets the length of this phase.

The task side has 27 % of its awake time in the job queue. The queue code is lifted guest code of image 2
(`spu_recomp.c` of `spu-tree-frame60`):

- `hkJobQueue::finishJobAndGetNextJob` (LS 0x0A128, line 8199) calls `lockQueue` (LS 0x09C58, line 7835)
  and `hkSemaphoreBusyWait::acquire()` (LS 0x0AA90, line 8945; call at line 8516).
- `hkSemaphoreBusyWait::acquire()` makes one atomic attempt at once (line 8961). When it fails, it runs
  a delay loop of 1000 iterations (LS 0x0AAE8, lines 8975 to 8997: three `spu_ls_read128` and two
  `spu_ls_write128` per iteration) and then the next attempt (`cellAtomicTestAndDecr32`, LS 0x0ADB0, line
  9190; call at line 8994). A task that waits does not see a `release` before the end of its delay loop.
- `lockQueue` takes the mutex with `cellSyncMutexLock` (LS 0x0AE98, line 9260) and copies 96 bytes of
  queue state with `cellDmaLargeCmd` (LS 0x0ABF0, line 9062).

### 3.3 The end of the step: at most 0.13 ms

At the last wait sample all four tasks are awake in 89 % of the steps. Both workers are asleep before X
in 5 % of the steps: 0.127 ms at most between the sleep of the last worker and the return of the main
thread. This is an upper bound of the main-thread wake-up delay. The sampler cannot split it.

## 4. Levers, ranked by estimated gain per step

### 4.1 Fingerprint cache of the task image: 0.65 ms (launch 0.73)

Set `--spu-fingerprint-cache 1`. A hit needs the same pointer, the same size and a `memcmp` of all bytes
(`spu_fingerprint_cache.h`, lines 61 to 63). The four creates of a step use one image pointer on one
thread. [INFERENCE] The cost per step is then four `memcmp` of 124150 bytes: about 0.05 ms. The gain is
0.65 ms per step, 0.64 ms per frame, 2.0 % of the frame. Risk: low for the Havok tasks. The two other
callers of `spu_workload_fingerprint` (lines 489 and 1491 of `spu_workload.c`) also use the cache: each
miss hashes a copy of the image. Measure both.

### 4.2 Queue wait path of the tasks: at most 1.09 ms, estimate 0.3 to 0.6 ms

A native port of `lockQueue` and `hkSemaphoreBusyWait::acquire()` with host atomics removes the 96-byte
DMA, the mutex and the delay loop. The tasks then wait less for a `release`, and they use less host time
in the queue (4.20 thread-ms per step). The gain is bounded by the time in which the workers wait for
tasks. The PPU workers take the same queue lock through `cellSyncMutexLock`, so the port must keep the
shared queue protocol. Add the counter of section 6 first.

### 4.3 Job time of the PPU workers: at most 0.92 ms

Agent collision and the broad phase of the two workers are 1.86 ms and 2.10 ms per step (thread sum
3.95 ms). A shorter PPU side can gain only the time in which the tasks wait for workers. The code is
large and a port can change the collision result.

### 4.4 Dispatch host overhead: inside the bound of 4.2

The dispatch code of `hkSpuProcessNextJob` costs 4.06 thread-ms per step: own dispatch code 2.1,
DMA 1.06, host calls 0.57. The symbol is one function (LS 0x03E90, 5776 bytes); the lifted code has 39
pieces. The largest host leaves of all task states are `spu_drain_call_scoped_body_impl` (0.93
thread-ms per frame) and `spu_indirect_branch` (0.37). This is task-side time, as in 4.2.

### 4.5 Final table

| Lever | ms per step | owner | bounded change | risk |
|---|---|---|---|---|
| 1. Fingerprint cache of the task image | 0.65 of the 0.73 launch | `vendor/ps3recomp/runtime/spu/spu_fingerprint_cache.h`, `scripts/run.py` | One A/B run with `--spu-fingerprint-cache 1`; make it the default when the run shows the gain | Not measured. Each cache miss of another caller hashes a copy of the image. |
| 2. Queue wait path of the tasks | 1.09 at most; 0.3 to 0.6 estimated | Lifted image `spu_0001_at_00F06000`: LS 0x09C58, 0x0A128, 0x0AA90 | Native queue lock and semaphore with host atomics | The PPU workers share the queue lock. The counter of section 6 must prove the wait first. |
| 3. Job time of the PPU workers | 0.92 at most | Lifted PPU: `hkAgentNnMachine_ProcessAgent`, `collideEntitiesBroadPhaseContinuous` | Native port of the collision agents | Large code; results can change. |
| 4. Dispatch host overhead of `hkSpuProcessNextJob` | part of 2 | SPU call drain of the runtime | Fewer host calls per lifted call | Medium: the path serves all images. |
| 5. More SPU tasks or PPU workers | 0 | none | none | The tasks already wait for the workers 0.92 ms per step. [INFERENCE] A fifth and a sixth task add a hash to the launch. More PPU workers gave no gain and a stop ([Operations](../OPERATIONS.md)). |

## 5. What the data cannot decide

- Whether the 0.70 ms of the fingerprint is pure hash time or includes time that the host took from
  worker L. 862 of 894 launch samples stop in `spu_workload_fingerprint`; a descheduled thread shows
  the same frame.
- Which side sets the length of the work phase. The workers wait for tasks 1.09 ms per step, and the
  tasks wait for workers 0.92 ms per step.
- How long one delay loop of the task semaphore takes on the host, and how many times a task enters it
  per step. The wait is 0.82 ms per task per step in total.
- The order of the job groups inside the work phase. The sample interval is 2.06 ms.
- The true main-thread wake-up delay: 0.127 ms at most.
- The gain of each lever. A profile with the sampler is not a frame-time measurement. Each lever needs
  an A/B run without the sampler.

## 6. The run that splits the parts

1. Step length without the sampler: `--profile-ppu-waits` sets `PPU_WAIT_PROFILE=1` (`scripts/run.py`,
   lines 92 and 384 to 385). The runtime writes one line for each guest wait of at least 1 ms:
   `[PPU_WAIT_PROFILE] tid=<thread> kind=<name> id=<object> lr=<guest call site> started=<ticks>
   finished=<ticks> frequency=<ticks per second>`
   (`vendor/ps3recomp/runtime/syscalls/ppu_wait_profile.h`, lines 5 to 13). For the main thread `lr` is
   in `hkSemaphore::acquire()`: `started` is the entry of the wait and `finished` is the wake-up. The
   lines give the true p50 and p90 of the step and of the last semaphore. Cost: two
   `QueryPerformanceCounter` calls and one line per step, below 0.01 % of the main thread.
   `PPU_WAIT_PROFILE_MIN_US=0` writes the waits below 1 ms also; use it for one run only.
2. Launch with the cache: `SPU_FINGERPRINT_STATS=1` writes `[SPUFP]` lines with calls, hits and misses
   at each power of two of the calls of a thread (`spu_fingerprint_cache.h`, lines 181 and 190).
3. Semaphore wait of the tasks: the tree has no counter. A counter at the entry of
   `cellAtomicTestAndDecr32` (LS 0x0ADB0, image 2) can hold the calls, the failed calls and the ticks
   from the first failed call to the next success, summed per task and printed at exit. [INFERENCE]
   Cost: two `QueryPerformanceCounter` calls per failed wait, below 1 % of a task thread. Add it only
   when a build measures that cost.

## 7. Order of the islands (`MS_HAVOK_LARGE_FIRST`)

`hkMultiThreadedSimulation::processNextJob` (0x00A6738C) puts the first SPU job of each simulation island
(subtype 1) at the front of the SPU queue with `hkJobQueue::addJob` (0x00B13210). The workers therefore
take the islands in reverse. Island 0 is mostly the largest one. It starts last, and its last jobs run when
the other workers have nothing left to do.

`MS_HAVOK_LARGE_FIRST=1` (off by default) puts such a job at the front only when no earlier island of the
step has more constraints, else at the back. All other jobs keep their place. The queue check assumes that
island zero arrives first. It does not prove equal solver results. The hook is `src/motorstorm/havok_queue.cpp`. Each
build with the native frame time binds it. `[havok-queue] front= back=` in `native.err` counts the two cases.

Measured on Coyote Rage with an i7-12700K, unlocked physics (one step per frame) and no vsync:

- Step length, about 11000 traced steps per run: mean 726 and 709 us without the switch, 657 and 668 us
  with it. The time with one job running falls from 133 to 69 us per step in the first pair. The two runs
  with the switch also held a change of the task start that showed no gain on its own.
- Frame rate in the first 85 s of the race, 5 races against 7 in two batches: +1.8 fps of 165 (t 2.3), and
  +5.3 fps (t 4.0) from 8 s to 30 s. The 1 % low does not change beyond the noise.

`python scripts/check_havok_islands.py` checks the rule on random steps.

## 8. Sleeping waits (`MS_HAVOK_WAIT`)

The two PPU workers and the four SPU tasks wait for each other in `hkSemaphoreBusyWait`: PPU `acquire()`
0x00B15968 and `release()` 0x00B159D4, SPU `acquire()` LS 0x0AA90 with its delay of 1000 rounds at LS 0x0AAE8.
`release()` on the SPU is one call of `cellAtomicIncr32`, whose loop is at LS 0x0AD3C and has no other caller.
The SPU tasks also wait at the lock of the job queue, a `cellSyncMutex` with tickets (loop at LS 0x0AFD8).

`MS_HAVOK_WAIT=1` (off by default) lets such a waiter look at the counter for 800 pauses and then sleep on
the word itself; the two releases wake one sleeper per count. At the queue lock the waiter reads the ticket
with a plain load before the guest code reads the line again. The hooks are `src/motorstorm/havok_wait.cpp`
and `havok_wait_spu.cpp`. Each build with the native frame time binds them.

`python scripts/check_havok_wait.py` checks the registers, the wakes, a waiter at rest and the traffic of six threads.

## 9. Limits of the dump

- One sample per 2.06 ms. A step has 1.97 samples. Each step shows one or two states of each thread.
- A worker asleep in `hkSemaphore::acquire()` does not show whether it waits for its start semaphore or
  at the barrier.
- A task frame is a return address. The state of a task uses address minus 4 for frames that are not
  the leaf.
