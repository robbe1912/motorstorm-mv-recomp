# Vendor provenance and upstream

## One source of edits: the fork (2026-11-23)

Every change to the ps3recomp runtime is an atomic commit on its own
branch of [our fork](https://github.com/robbe1912/ps3recomp), based on
`combined`. A change that helps in the game goes into `combined`. The
copy under `vendor/ps3recomp` receives the same change in matching
commits until it becomes a scripted snapshot of `combined` (#347).
The setup, the workflow and the current limits are in
[runtime changes](RUNTIME_CHANGES.md). The sections below stay the
record of both hashes and the measured result of each change.

## Draw merge (535 group F ported)

The merge of state-equal draws (`RSX_DRAW_MERGE`, on by default;
`RSX_DRAW_MERGE=0` turns it off) of pull request 535 (author HammerD72,
game branch `perf/direct-vehicle-batches`) onto the batch ring of main
`b85c3e0a4`. The other parts of the port of wave 95 came without a Deck
gain and are not on main: the segment merge (`RSX_SEG_MERGE`), the indirect
draws (`RSX_SEG_INDIRECT`), the constant slot reuse (`RSX_CB_REUSE`), the
constant extent of the vertex program (`RSX_VP_CONST_EXTENT`) and the
constant packet (`RSX_CONST_PACKET`). They stay in the game tree on branch
`review/wave95-lead` (commits `ca3cbb2c2`, `20df8702d`).
Blobs of the pull request head `ff5d63e1362a` (game tree) for the five
files that the port keeps: `libs/video/rsx_d3d12_backend.c`
`13d05f845c31efb5795dc2ce3e8ecb91b06f9ec4`, `libs/video/rsx_commands.c`
`0808ec970a30d57e0389b4094df9d12fe23358ed`, `libs/video/rsx_commands.h`
`c3c961c48269d55186d4d26a0ab603c416600a6e`, `scripts/check_rsx_draw_merge.py`
`ded34198cb858bb39d8dd8c1283664b0bad03f40`, `scripts/fixtures/rsx_draw_merge.c.in`
`56ddeac3cd4ce84e61b8cb666df41472750ea9b4`.
Vendor blobs of this tree: `rsx_d3d12_backend.c`
`90b4bf6f3bbbfa2406e815b1d00abfb8bc5cbc7e`, `rsx_commands.c`
`6abb21966c73833d2935d1941f77132c523b430c`, `rsx_commands.h`
`b8f2c34bd12b68d223c6b1748bbeacf774e61cf9`.
Fork branch `review/ready93-lead`, commit `8059c59a66b18c1a504906d77f5c588391c933e5` holds the three blobs above.

Decisions of the port: main owns the batch ring. A merge needs equal
constant bytes. The per-word path of `rsx_process_method` stores the write
counter of each constant slot (one store per constant word). `vp_cb_equal`
compares a copy of the guest bank in cached memory with the final bytes of
each written slot. `vp_record_cb_merge` writes the slot of each record first
(the copy of main), then keeps the compare state of the record when the
merge is on. Not ported: the pass timer (group G), the join fast path of the
native pass (group I), the record masks and `rsx_bytes.h` (group E), the
batch targets include and `rsx_draw_window.h` (their callers are groups G
and I). The proof line is one `[DRAWMERGE]` line a second with
`RSX_DRAWMERGE_LOG=1` (default off).

Game-free coverage: [check_rsx_draw_merge.py](../scripts/check_rsx_draw_merge.py)
(18 modes, 74 mutants). Measured state on the Steam Deck (wave 95, Mudpool
AI race, 5 pairs, one exe): the arm with `RSX_DRAW_MERGE=1` and
`RSX_SEG_MERGE=1` against the control arm of the same exe with neither
switch (the record path of main) gives +3.85 FPS (95 % range +3.33 to
+4.37); median frame 48.7 to 40.5 ms, p95 75.4 to 65.7 ms, draws per
present 4540 to 2160. The segment merge made no segment in any ride of
that arm (`segments: 0` in the proof sums of the five rides), so the gain
is the draw merge.

## Screen capture after a draw drain (#430)

Carry `5e13b906cd` from `fix/430-screen-drains` on `combined` at `adbfef708c`.
The Deck capture missed four presents when the last batch had no draws.
Two new recordings each contained all 240 presents. One included two
presents with draws only in earlier batches. This changes capture selection,
not game speed.

## Sprint base of the frame-time work (2026-11-26)

Each sprint branch of the frame-time work starts from fork branch
`codex/frame60-vendor-sync` at `4630c6bd` (`chore(vendor): sync the tree to
the game copy at 7b041be4aa`), on `combined` `79e7bb4c`. The tree is
byte-equal to `vendor/ps3recomp` of game commit `7b041be4aa` in 439 files.
The base and the sprint branches are local. They are not pushed.

A sprint commit then applies to the game tree as a patch:

    git format-patch 4630c6bd..HEAD -o <dir>
    git apply --exclude='vendor/ps3recomp/tests/*' --directory=vendor/ps3recomp <patches>

One game commit carries one fork commit. The game tree has no copy of the
fork tests. A fork check runs from the fork worktree with the compiler
environment of `scripts/project.py`.

The DrawMerge trial used branch `codex/rsx-draw-merge2`, `2bc2138f` to
`24cfe9a0`. The game did not keep the patch.

The 2026-11-27 frame-time sprint did not validate a fork change for carry.
The lane dispatch (`fcf33900`) and Havok task path (`b44dfc55`) trials
did not establish a race-time gain. See [the performance gate](NEXT_STEPS.md).
The float helper draft has no accepted test run or game comparison.
The policy probe counter (`d16d2741`) is diagnostic. The learned-prefix
draft has no game comparison and does not serialize concurrent writers.
The main-thread memory helper study produced no patch.

## Contended lwmutex trylock answers EBUSY (#402)

Change to `runtime/ppu/ppu_sysprx.cpp` of the vendored runtime. This commit
has the change, the check and this section. Upstream `sp00nznet/ps3recomp`
has the same change in `aca2b25c22` ("ppu_sysprx: contended
sys_lwmutex_trylock returns CELL_EBUSY", 2026-11-04).
The fork carries the change in `3874ecb64f` on `perf/lwmutex-fast-path`
(pull request [robbe1912/ps3recomp#31](https://github.com/robbe1912/ps3recomp/pull/31)).

`sys_lwmutex_trylock` returned `0x8001000B` (`CELL_ETIMEDOUT`) when another
thread held the lwmutex. lv2 answers `CELL_EBUSY` (`0x8001000A`). The game has
45 call sites of `sys_lwmutex_trylock`. 43 block with `sys_lwmutex_lock` only
on `0x8001000A`; on any other value they continue without the lock.

In `evo::filesystem` the main thread and its IO thread share 16 request
slots under one lwmutex. Without the lock the IO thread can read state 2
before the main thread stores the buffer. It skips the read and stores
state 0. The main thread polls the slot, reads it as complete and parses a
buffer that no read filled. That is the fatal `Resource file was not
created with FileOStream` (`resourcesystem.cpp` 938) of
[#402](https://github.com/robbe1912/motorstorm-mv-recomp/issues/402).

Check: `python scripts/check_lwmutex_trylock_busy.py` compiles the production
handler with `scripts/fixtures/lwmutex_trylock_busy.cpp` over one Win32
semaphore. It rejects four mutants; the first is the old result code. It runs
in the Windows job of the source audit. The section "Uncontended lightweight
mutex fast path" below changes the check: one state word replaces the
semaphore.

Measured result (2026-12-06, `build/w3-pp`, Debug, boot runs of #402 with
`--native-policy-pass`, 12 s per boot):

- Exe with this change only (`e8b17c8b446d`): 146 boots, 0 fatal. The IO
  thread waited on the queue lwmutex in 133 of them (`[LWM-BLOCK]`).
- Old line: exe `3db0b20e28db` gave 1 fatal in 103 boots. A local trace
  build with the old result code (`3ab7943ac1cf`, not committed) gave 1
  fatal in 24 boots. In these 24 boots the IO thread ran 96 scans without
  the lock.
- Amplified race on the trace build: a hold keeps the main thread between
  its `state = 2` store and its buffer store and wakes the IO thread. Old
  result code: 3 of 3 boots stop with the fatal (2 boots with the hold on
  each post, 1 boot with the hold on the 300th post only). With this change
  the state stays 2 through 1176 holds in 2 boots, and no boot stops.
- Fisher (one-sided) on 0 of 146 against 2 of 127 gives p = 0.22. The counts
  agree with the change and do not prove it alone. The amplified race
  carries the proof. No frame-time measurement.

## Uncontended lightweight mutex fast path

Change to `runtime/ppu/ppu_sysprx.cpp` of the vendored runtime, Windows
path: `sys_lwmutex_lock`, `sys_lwmutex_trylock`, `sys_lwmutex_unlock`,
`sys_lwmutex_create` and `sys_lwcond_wait`. The POSIX path has no change.

One sampler dump of a race run shows 8.7 % of the guest main thread in the
HLE handlers `sys_lwmutex_lock` and `sys_lwmutex_unlock`. The time is not
contention: the trace run of one race with `PS3_LWMUTEX_TRACE=1` holds 48
convoy lines in about 150 s. The cause is the design. The semaphore of a
slot was the lock. Each uncontended call made one kernel transition. The
host is saturated (6.0 of 6 cores), so each transition costs microseconds.

Now a state word is the lock. `struct LwmSlot` has `volatile long state`
with three values: 0 is free, 1 is held, and 2 is held with waiters. The
semaphore of a slot is the wake signal: initial count 0, maximum 1, one
token per wake. A second word, `parked`, counts the lockers on the contended
path, from before their first waiter mark until they hold the lock or give
up. Only the contended path changes it.

- `lwm_try_take` makes one compare-exchange from 0 to 1. It is the fast
  path of lock and trylock.
- `lwm_acquire` is the lock with the guest timeout (0 is infinite). When
  the compare-exchange fails, the caller counts itself in `parked`. Then
  it exchanges the state to 2 and reads the old value. The old value 0
  is free: the caller holds the lock and makes no wait. Any other old
  value: the caller waits on the semaphore. After each wake it exchanges
  again and reads the old value, because a token can be old: a waiter
  that gave up, or a locker that took the lock before the waiter ran.
  The first exchange has no condition. The answer of the compare-exchange
  is not enough there: the owner can let go, and a recreate can drain
  the token, between the compare-exchange and the count. One deadline
  covers all waits of the call. The result is 0, or 1 for
  `CELL_ETIMEDOUT` (`0x8001000B`) without acquire.
- `lwm_release` is the unlock. State 2: store 0 and post one token. Any
  other state: an atomic decrement. The result 0 releases with no kernel
  call. Any other result (2 to 1, or 0 to -1) stores 0 and posts one
  token. This covers a locker that sets the state to 2 between the read
  and the decrement.
- `sys_lwmutex_trylock` keeps its result `CELL_EBUSY` (`0x8001000A`) and
  makes no kernel call.
- `sys_lwmutex_create` calls `lwm_reset`: the state is set to 0, then the
  semaphore is drained. A recreate at a reused address gives a free lock.
  When `parked` is not 0, `lwm_reset` posts one token: a locker that is
  parked on the address wakes and holds the new lock. One token wakes one
  locker. A second parked locker wakes when the first one unlocks. The old
  create woke one parked locker in the same way.
- `sys_lwcond_wait` calls the same two helpers: release, `Sleep(1)`, then
  acquire with no timeout. The old code used the semaphore as the lock and
  did not change the state word. With the new lock, a locker that comes in
  the sleep window takes the token, and then the two threads wait forever.

The guest semantics do not change: a recursive re-lock counts up, a
timeout of 0 is infinite, and unlock works from any thread. The
diagnostics lines keep their text: `[LWM-BLOCK]`, `[LWM-GOT]` and the
`[LWM-CONVOY]` lines BLOCKs, ACQUIRED and TIMED-OUT print only on the
contended path of the lock. The long-hold report of the unlock does not
change.

Kernel calls of one uncontended call, from the source of the two versions:

- `sys_lwmutex_lock`: 1 before (`WaitForSingleObject`), 0 after.
- `sys_lwmutex_trylock`: 1 before (`WaitForSingleObject`), 0 after.
- `sys_lwmutex_unlock` with no waiter: 1 before (`ReleaseSemaphore`), 0
  after.
- `sys_lwmutex_create`: the count does not change when no locker is parked.
  A new address makes 2 kernel calls before and after (create semaphore,
  then release; create semaphore, then the drain). A reused address makes 1
  before (`ReleaseSemaphore`) and 1 after (the drain with
  `WaitForSingleObject`). A parked locker adds one `ReleaseSemaphore`.
- `sys_lwcond_wait` with no other locker: 2 before (`ReleaseSemaphore`,
  `WaitForSingleObject`), 0 after. `Sleep(1)` stays.
- lock + unlock: 2 before, 0 after.

Checks:

- `python scripts/check_lwmutex_fast_path.py` compiles the production code
  with `scripts/fixtures/lwmutex_fast_path.cpp`: the slot table, the
  lookup, the reset and the two helpers, the four lwmutex handlers and
  `sys_lwcond_wait`. The fixture counts the kernel calls and uses real
  host threads. It proves:
  - Eight threads with 20000 lock and unlock cycles keep one shared
    counter exact.
  - lock + trylock + recursive lock + two unlock + unlock make 0 kernel
    calls.
  - trylock on a held lock answers `CELL_EBUSY`.
  - A lock with timeout 20000 us on a held lock answers `CELL_ETIMEDOUT`
    after at least 15 ms and does not acquire.
  - Unlock from a thread that is not the holder releases the lock.
  - A waiter that is woken holds the lock.
  - A recreate at a reused address gives a free lock with semaphore count
    0.
  - A recreate at an address with a parked locker wakes that locker.
  - A locker that saw state 2 at its compare-exchange holds the lock
    after an unlock and a recreate that drains the token. A gate in the
    fixture holds that locker at its compare-exchange.
  - A wake that comes before the waiter waits gives the lock to the
    waiter.
  - A stale token does not give the lock and does not restart the timeout.
  - Unlock of a free lock keeps the lock usable.
  - `sys_lwcond_wait` gives the lock back to its caller.
- The same check builds thirteen mutants, and each one must fail:
  `lock-through-semaphore`, `unlock-through-semaphore`,
  `no-waiter-state`, `wake-without-state`, `trylock-ignores-state`,
  `create-keeps-state`, `create-keeps-token`, `create-no-wake`,
  `decrement-branch-keeps-state`, `no-recheck-after-wake`,
  `timeout-restarts`, `lwcond-waits-on-token`, `waiter-trusts-old-mark`.
- `python scripts/check_lwmutex_trylock_busy.py` now also extracts
  `lwm_try_take` and its two state defines. Its four mutants must fail.
- Both checks run in the Windows job of the source audit.

Limits:

- No test gives the race of the decrement branch a fixed order. The race
  is a locker that sets the state to 2 between the read and the decrement.
  Only the eight-thread test covers it.

Fork branch `perf/lwmutex-fast-path`, pull request
[robbe1912/ps3recomp#31](https://github.com/robbe1912/ps3recomp/pull/31):
commit `3874ecb64f` (the trylock EBUSY fix) and commit `f2593317f7` (the
fast path). The text of the Windows branches of this file equals the fork
file from `#include "../platform/win32_compat.h"` through the end of
`sys_lwcond_wait`. The head and the registration tail of the game file
stay as `main` has them. The POSIX path has no change. Upstream
`sp00nznet/ps3recomp` holds an older form of the same design (`dc37f00b`,
`aca2b25c`). The next sync with upstream resolves that region.

Measured result (2026-12-07, 4 alternating pairs, race replay without
throttle, frame-based game speed): base build `a924743b6cc3` 43.35 +- 2.60
FPS, p50 22.29 +- 1.06 ms, p99 39.55 ms, 2.4 % of the frames over 33 ms;
build `965b2b442d4a` with the change 46.40 +- 1.33 FPS, p50 21.14 +- 0.51
ms, p99 30.84 ms, 1.0 %. p50 delta -1.15 ms, Welch t = -1.95. The pool
file is `pool_w3_lwm.txt` of the private work log.

## Waits for the lock-line lock and the cellSync mutex (#333)

Source: commits `82db3678` and `5cda11c2` of draft pull request #535.
Fork branch `review/622-lead` (`31a29a84`) includes the first wait messages.

On Windows with the MSVC runtime build, `--spu-lockline-wait` and
`--spu-getllar-wait` both default to `1`. The first lets a thread wait on an
address after 4096 pauses on the lock-line lock or 256 on a cellSync mutex.
`SPU_LOCKLINE_WAIT=0` keeps the spin and yield. The unlock uses a locked
store in both cases. The second lets an SPU task wait after 1024 repeat reads
at the same address with the same first 16 bytes. It checks those bytes again
under the lock. `SPU_GETLLAR_WAIT=0` keeps the busy loop. Other builds keep
the spins. Use the launcher options with `0` to disable these waits.

`[LOCKWAIT] first park:` names the first wait attempt of each kind: `lockline`,
`mutex` or `getllar`. A wake before the call can make the wait return at once.
`scripts/check_lock_wait.py` checks the messages. With no options it uses the
current sources and runs all cases. `--source-root` selects another source
tree. `--only` selects a comma list of cases.

Without these commits some races run slow from start to end. The Havok threads
and the SPU task threads then use 3 to 4 times the processor time and spend 10 to
15 % of their samples in `cellSyncMutexLock` and `spu_lockline_lock`. Measured on
an i7-12700K, Coyote Rage, car parked: 11 of 20 races slow without the commits (72
to 114 fps), 0 of 12 with them (121 to 126 fps), also in the six races with both
switches at 0. This test does not isolate the cause.

## Fast lock-line reservation directory and cellSyncMutex pause

Carry from fork branch `perf/spu-coherency-fast`, commit `b3e5313543`
(pull request [robbe1912/ps3recomp#36](https://github.com/robbe1912/ps3recomp/pull/36)),
into four files under `vendor/ps3recomp`: `runtime/spu/spu_coherency.h`,
`runtime/spu/spu_coherency.c`, `runtime/spu/spu_channels.c`, and
`libs/sync/cellSync.c`.

Changes:

- Align `g_lockline` to 64 bytes to prevent false sharing.
- Use a release store in `spu_lockline_unlock` on MSVC x86/x64, and use a
  TTAS spin with pause and `sched_yield()` after 4096 spins on non-MSVC
  hosts.
- Replace the 8-slot scan in `spu_coherency.c` with a 32-slot flat
  directory (`s_coh_ctxs[32]`, local `s_coh_resv_line[32]`, and
  `s_coh_active_mask`) plus `s_coh_overflow` above 32 contexts.
  Notification exits at once when `s_coh_active_mask == 0` and
  `s_coh_overflow == NULL`, and filters by `s_coh_resv_line[i]` before
  reading `s_coh_ctxs[i]`.
- Add `spu_coh_clear_resv` and call it on lock-held reservation clears in
  `spu_channels.c` (`PUTLLC` and `PUTLLUC`). Lazy clearing in notify
  handles unlocked clears.
- Preserve game-only exports in `spu_coherency.h` and `spu_coherency.c`:
  `g_spu_coh_bitmap`, `g_spu_coh_armed`, `spu_coh_set_mark_hook`, and
  `spu_coh_bitmap_test`. Remove the unused local variable in
  `spu_coh_is_reserved`.
- Add `SYNC_PAUSE()` in `libs/sync/cellSync.c` and yield every 256 spins
  in `cellSyncMutexLock`. Fix three `-Wsign-compare` warnings in
  `cellSyncQueue*`.

Checks:

- `python scripts/check_spu_coherency.py` compiles `spu_coherency.c`,
  `cellSync.c`, and `spu_channels.c` syntax, runs
  `scripts/fixtures/spu_coherency.c`, and rejects eight source mutants.
- `python scripts/check_ppu_fastmem3.py` verifies `ppu_fastmem.h` and the
  game-only `spu_coherency.c` exports and mark hook.

No frame time is measured yet.

## PPU fast memory step 3: inline reads and alias answer

Fork branch `codex/ppu-fastmem3`, based on `codex/frame60-fastmem-v2`
`b12cab7a`:

- `aaf23ec3` perf(ppu): inline the fast read accessors. Game `9689461d`.
- `fe6c4afa` perf(ppu): answer alias pages in the gate. Game `a1e8e9da`.
- `9cb40e9e` docs: describe PPU fast memory step 3. No game commit: the
  vendor tree has no `docs/` directory.
- `cbc220d5` test(ppu): complete the PPU_FM3 oracle. Game `401c583c`.

Game `2ffcf16e` adds the build switch. `python scripts/project.py build
--ppu-fastmem3 0` selects the path before this change. The default is 1.
The switch is part of the build identity. A build with `--ppu-fastmem3 0`
is the control for the two carry commits.

`PPU_FM3` is 1 by default. The read accessors are inline at each call
site (`PPU_FM_INLINE_FAST`). The gate reads the flag word and one page
byte. An access to a page of the alias window `0x45000000` to
`0x50000000` gets its answer in the gate. IDENTITY keeps the address.
ALIAS subtracts `0x05000000`. MIXED and each other case take the
out-of-line function. `spu_ea_alias.c` publishes the page state in
`sysmem_spu_alias_page`.

Checks on 2026-11-25:

- `scripts/check_ppu_fastmem3.py`: PASS on the game tree and on the fork
  tree. 3 paths (`PPU_FM3` default, 1, 0) times 2 layouts
  (`PPU_FM_INLINE_FAST` 1, 0), 10 modes each. 29 mutants rejected: 24
  header, 4 alias, 1 arm. Run time 75 seconds for each tree.
- `runtime/syscalls/tests/test_spu_ea_alias.c` (fork tree): PASS.
  6746751 fixup answers equal the scan reference. 9 mutants rejected.
- `scripts/check_ppu_fastmem_diet.py` with `PPU_FM3=0`: PASS. 55 header
  and 27 loader mutants rejected.

Measured result (lead, game HEAD `5d88051`, build identity
`209057025e760226`):

- Exe size 360,416,768 bytes against 148,481,536 bytes (2.4 times).
  Build time 2983 seconds against 379 seconds.
- Static cost in
  `hkContinuousSimulation::collideEntitiesBroadPhaseContinuous`
  (`0xCAFF28`): 52.1 x86 instructions at each `lwz` site against 4 plus
  34 (call site plus callee) before. 60 of 107 running samples of that
  function are in the inlined accessor code.
- Race frames, race time 10 to 40 seconds: 213, 204, 201 against 208,
  212, 209 for the lane gate build. No gain.
- Havok workers: both work in 87 percent of the cycles. Before: both
  work in 37.5 percent.

Microbenchmark (`temp/fastmem3/REPORT.md`, section 5): a read of a
window page costs 16.6 ns against 32.5 ns. A read of a plain page costs
15.7 ns against 16.2 ns. The microbenchmark does not show the cost in
code size that the game shows.

Open: the inline ref-poll compare of the read32 path is redundant for
the inject base `0x7FE00000`. No mutant covers it. Step 4 (lean gate, at
most 8 x86 instructions at a plain access) is a design only:
`temp/fastmem3/REPORT.md`, section 9.

## PPU fast memory step 4: lean gate, moves 1 and 2

Fork branch `codex/ppu-fastmem4`, based on `codex/ppu-fastmem3`
`cbc220d5`:

- `1c3fec80` perf(ppu): gate the page byte in the accessor. Game
  `994da1d1`.
- `6feb73ce` test(ppu): build the coherency stub per tree. The change of
  the stub is in the same game commit `994da1d1`.
- `4cbad8a2` perf(ppu): put the alias answer in the page byte. Game
  `b9c52235`.

No build option is new. `PPU_FM4` is 1 by default in the header. The
lean gate is the default of each build. `--ppu-fastmem3 0` (the path
before step 3) forces it off.

The call site makes one test: the page byte and the flag word. Three
exact tests of step 3 move into the page byte: the bounds test, the GCM
ref-poll address of `read32` and the read sync. The out-of-line function
keeps each exact test. The route bits of the page byte are `0x08` (read)
and `0x10` (write). `0x20` names the read sync as its writer. The read
sync and the alias table are the two writers at run time.
`vm_read_sync_mark_range` calls the new hook (`ppu_fm_mark_sync`) after
its marks and after its flag.

Move 2 puts the answer of the alias window into the page byte. The bit
`PPU_FM_K_ALIAS` (`0x40`) marks a window page with the page answer ALIAS.
The call site subtracts `0x05000000` and tests the page byte of the
primary address. A MIXED page keeps the route bits. The writer is
`spu_alias_page_update` (`runtime/syscalls/spu_ea_alias.c`). It calls
`ppu_fm_window_begin` before its release store of the page answer and
`ppu_fm_window_end` after it. The second call sets the final form with one
compare-and-swap loop and keeps the bits of the read sync.

Both hooks are defined in `runtime/ppu/ppu_loader.cpp`. Six checks compile
`spu_ea_alias.c` without that file: `check_spu_gate_diet.py`,
`check_spu_native_owned.py`, `check_spu_pm_services.py`,
`check_spurs_policy_counters.py`, `check_spurs_scheduler.py` and
`check_memory_capacity.py`. They link `scripts/fixtures/ppu_fm_window_off.c`
instead: the two empty functions of the production build without fastmem.
These checks failed at the link from game commit `b9c5223` to `41e982ed14`.
All six pass again on 2026-11-26.

Checks on 2026-11-25:

- `scripts/check_ppu_fastmem3.py`: PASS on the game tree and on the fork
  tree, in batches under the run lock. 3 paths (`PPU_FM4` default,
  `PPU_FM3=1 PPU_FM4=0`, `PPU_FM3=0`) times 2 layouts
  (`PPU_FM_INLINE_FAST` 1 and 0), 12 modes on the lean path and 10 on
  the other paths. 55 mutants rejected: 29 of step 3, 26 of this step
  (12 of move 1, 14 of move 2).
- Static cost of a synthetic lifted unit (clang-cl, lifted flags;
  `temp/fastmem4/REPORT.md`, section 2), each instruction of one access
  counted: a plain `read32` costs 17 x86 instructions after move 1 and 18
  after move 2, 16 in a loop with the loop overhead. A plain `write32`
  costs 15 when the SPU coherency is not armed and 24 when it is armed.
  The target of 8 is not reached in this call form.

Measured result of step 4: none. No run yet.

Open: moves 3 and 4 (sampled spin detector, reserved-line test of a
store), the microbenchmark of the lean gate, and the run of the oracle in
one piece.

## PPU syscall/HLE cold outlining and cached wait switches (#348)

Branch `perf/issue348-ppu-hotpath` outlines cold diagnostic stack buffers out
of `lv2_syscall` and `ps3_hle_call`, caches `getenv` wait switches, and gates
the thread-state probe stamps on one cached flag:

- `vendor/ps3recomp/runtime/ppu/ppu_loader.cpp`: `lv2_syscall` moves
  `case 988` / `case 403` (`sys_tty_write`, including `char tty[0x4001]`) into
  `noinline, cold` `lv2_syscall_tty_write`.
- `vendor/ps3recomp/runtime/ppu/ppu_hle.cpp`: `ps3_hle_call` moves the
  `HLE_BT_EVERY` dump, the `sys_process_exit` exit-chain dump, the PRX export
  bridge, and the unresolved-NID path into `noinline, cold` helpers
  (`ps3_hle_bt_every_dump`, `ps3_hle_exit_chain`, `ps3_hle_prx_call`,
  `ps3_hle_handle_unresolved`). The early TOC spill (`FLOW_NOSPILL`) is
  removed so only `_TocGuard` writes `vm_write64(sp + 0x28, toc)` on exit.
  The unused `g_last_hle_name` and `g_hle_inflight` globals and writes are
  removed after a repository search found no reader.
- `vendor/ps3recomp/runtime/syscalls/sys_cond.c` and `sys_semaphore.c`:
  `sys_cond_wait_impl` caches `PS3_COND_PEEK` and `PS3_COND_SPURIOUS_MS` once
  per process. `sys_semaphore_wait_impl` caches `SEMTID` and `SEMCHAIN` once
  per process. Waiter-list and mutex order, error diagnostics, and
  `ppu_gcm_pump()` keep their behavior.
- `vendor/ps3recomp/runtime/syscalls/sys_ppu_thread.c` and `sys_ppu_thread.h`:
  adds cached `g_ppu_thread_probe`, initialized once by
  `ppu_thread_probe_init()` when `RD_PROBE_THREADSTATES` or
  `PS3_LWMUTEX_TRACE` is set. `ppu_prof_stamp`, `ppu_thread_wait_begin`,
  `ppu_thread_wait_end`, and the call sites in `lv2_syscall` and
  `ps3_hle_call` skip work when `g_ppu_thread_probe` is 0.

Switches: `PS3_COND_PEEK`, `PS3_COND_SPURIOUS_MS`, `SEMTID`, `SEMCHAIN`,
`RD_PROBE_THREADSTATES`, `PS3_LWMUTEX_TRACE`. The early `FLOW_NOSPILL` switch
is removed because the early TOC spill is gone.

Checks:

- Single-TU compiles of `ppu_loader.cpp` and `ppu_hle.cpp` with production
  flags: `lv2_syscall` frame drops from `0x4258` (16984 bytes with `__chkstk`)
  to `0x98` (152 bytes, no `__chkstk`); `ps3_hle_call` frame drops from
  `0x8d8` (2264 bytes) to `0xd8` (216 bytes).
- `scripts/check_ppu_fastmem3.py`, `scripts/check_ppu_fastmem_diet.py`,
  `scripts/check_runtime_profile.py`, `scripts/check_spu_lane_trace.py`,
  `scripts/check_ppu_wait_profile.py`, `scripts/check_spurs_attribute_hle.py`,
  `scripts/check_job_capture.py`, `scripts/check_native_atomic_observer.py`,
  `scripts/check_rsx_texture_watch.py`, `scripts/check_rsx_cpu_surface.py`,
  `scripts/check_rsx_read_sync_edge.py`.

No measured result yet.

Limits: the one-shot `[prof-stamp]` diagnostic lines on boot print only when
`RD_PROBE_THREADSTATES` or `PS3_LWMUTEX_TRACE` is set. A nested guest callback
during an HLE call sees the caller TOC slot `[r1+0x28]` updated on HLE exit
rather than before dispatch.

## PPU indirect call dispatcher diet (#348)

Branch `perf/issue348-ppu-hotpath` slims `ps3_indirect_call_impl<false>` in
`vendor/ps3recomp/runtime/ppu/ppu_loader.cpp`. The `addr == 0` path and the
unresolved-target path move into two `noinline, cold` helpers
(`ppu_icall_null_target` and `ppu_icall_unresolved`), which removes their
cold error and backtrace buffers from the hot stack frame. `ppu_lookup_icall`
is marked `always_inline`. The dead thread-local `g_vcall_stk` and
`g_vcall_sp` writes are removed after a repository search found no reader.
`g_active_ctx` is written only when its value changes.

The acquire load of `g_fn_gen`, the `g_icall_depth` recursion cap, the
`g_trampoline_fn` tail-call loop, the OPD-swap fixup, and the
`ps3_indirect_call_impl<true>` diagnostic output keep their behavior.

Switches: all existing `PPU_*` and `PS3_*` indirect-call switches keep their
behavior.

Checks:

- Single-TU compile of `ppu_loader.cpp` with the production flags: frame
  allocation of `ps3_indirect_call_impl<false>` drops from `subq $0xc78, %rsp`
  (3192 bytes) to `subq $0x28, %rsp` (40 bytes).
- `scripts/check_ppu_fastmem3.py` (batch/full), `scripts/check_ppu_fastmem_diet.py`,
  `scripts/check_runtime_profile.py`, `scripts/check_job_capture.py`,
  `scripts/check_native_atomic_observer.py`, `scripts/check_rsx_texture_watch.py`,
  `scripts/check_rsx_cpu_surface.py`, `scripts/check_rsx_read_sync_edge.py`.

No measured result yet.

Limits: the `addr == 0` and unresolved helpers share their function-local
reporting caps between the diagnostic and non-diagnostic instantiations. Only
one instantiation runs per process.

## PPU fast memory step 4: fold slow pages and drop inline spin detector (#348)

Branch `perf/issue348-ppu-hotpath` folds `ppu_fm_slow` and the hot-spin
detector into the `ppu_fm_kind` page table on the `PPU_FM4` lean path.
`ppu_fastmem.h` adds the `PPU_FM_K_SLOW_R` and `PPU_FM_K_SLOW_W` route bits
and removes the `ppu_fm_slow` read from `PPU_FM_LEAN`. Before `ppu_fm_arm()`
runs, a static initializer fills `ppu_fm_kind` with both route bits so every
early access takes the out-of-line path. `ppu_fm_arm()` computes `ppu_fm_slow`
and `ppu_fm_spin_det` before its page loop and writes the route bits on each
page. `ppu_fm_window_end()` preserves `PPU_FM_K_SLOW_R` and `PPU_FM_K_SLOW_W`
together with `PPU_FM_K_SYNC` and `PPU_FM_K_COH`.

The inline `_lean` read bodies drop the `PPU_FM_SPIN_DET` thread-local state
and perform only the byte-swapped guest load. When `PPU_FM_SPINDET` is on
(`1` or unset), `ppu_fm_arm()` sets `PPU_FM_K_SLOW_R` on every page so reads
route through `ppu_fm_readN_out` and `ppu_fm_readN_body`, which keep the
detector bookkeeping. When `PPU_FM_SPINDET=0` (`--fastmem-spin-detector 0`),
plain reads stay inline with no thread-local read and no flag-word load. The
atomic acquire load in `ppu_fm_page`, the `PPU_FM3=0` `_body` anchors, and
every existing `PPU_FM_*` switch keep their behavior.

Switches: `PPU_FM`, `PPU_FM_SPINDET`, `PPU_FM_COUNT`, `PPU_FM3`, `PPU_FM4`,
`PPU_FM_INLINE_FAST`, and the diagnostic switches read by `ppu_fm_arm()`.

Checks:

- `scripts/check_ppu_fastmem3.py`: PASS (3 paths x 2 layouts, 78 mutants
  rejected, including detector-off modes and `ARM_WORD_MUTANTS`).
- `scripts/check_ppu_fastmem_diet.py`: PASS unchanged (55 header mutants and
  27 loader mutants rejected).
- `scripts/check_rsx_read_sync_edge.py`: PASS (preserves `PPU_FM_K_SLOW_R` and
  `PPU_FM_K_SLOW_W` across `ppu_fm_window_end`).
- `scripts/check_rsx_cpu_surface.py`: PASS.
- `scripts/check_runtime_profile.py`: PASS.

Measured result (2026-12-10, build `w5-k`, exe `8862ab5ee11b`, replay of the
race start, one run per arm, last 1800 frames): 33.2 ms p50 (mean 33.7) with
the detector on against 20.4 ms (mean 20.8) with the detector off.

Limit: with the detector on, every PPU read takes the out-of-line
`ppu_fm_readN_out` path. `scripts/run.py` gives `--fastmem-spin-detector 0`
by default since 2026-12-10. A process that starts without the launcher
keeps the detector on: the definition of `ppu_fm_spin_det` is 1.

## Fast memory gate and call counter (#348)

Fork branch `codex/frame60-fastmem-v2`, based on the tip of
`codex/frame60-fastmem-diet` `97aea850` (`combined` `79e7bb4c` plus the
first diet):

- `a3a46080` perf(ppu): add the fast memory paths. It brings the header and
  the loader block of game `ef8fead` into the fork. No game commit.
- `f92dc45c` test(ppu): check the fast memory paths. No game commit.
- `e0f2d083` feat(ppu): add the opt-in call counter. Game `ffae208a`.
- `694ae112` perf(ppu): add the fast gate. Game `5d3bcf77`.
- `b12cab7a` test(ppu): check the fast gate. Game `c77262e9`.

The call counter is opt-in. `PPU_FM_COUNT=1` turns it on. It counts the
calls of each accessor per host thread and prints one line per second to
the game log ([operations](OPERATIONS.md)). The default path has no code of
the counter.

The gate of each accessor (`ppu_fm_read8` to `ppu_fm_write64`) reads one
flag word, `ppu_fm_slow`, and one byte of a page table, `ppu_fm_kind`. One
byte is one 4 KB guest page. `ppu_fm_arm()` computes both at boot. The slow
path is the out-of-line function `ppu_fm_readN_out` or `ppu_fm_writeN_out`.
The fast body is always inline. `vm_cpu_read_sync` and the spin detector
stay in the fast body of each read. The store body keeps the reserved-line
test.

The pages that take the slow path do not change. Pages `0x00000` to
`0x0000F` (read: null-read report). Page `0x00000` (store: null-store
report). Pages `0x45000` to `0x4FFFF` (alias window). The raw SPU register
pages, `0xE0040` to `0xE00FF` in each slot of 1 MB. The page of
`ppu_hle_inject_base + 0x2008` (read). Each page that is not entirely
inside `ppu_vm_size`. The out-of-line function makes the exact test.

`PPU_FM_INLINE_FAST` selects the layout. `1` (the default) puts the gate
and the body at each call site. `0` keeps one out-of-line copy of each
accessor per lifted unit. The build scripts do not set it.

`PPU_FM=0` sends each access through the out-of-line family. `SPU_ATOM_EA`
sends stores through it. Open items: the fork lifter does not emit the
include of the header, so a fork build does not use the accessors. The
out-of-line family of the fork does not call the fire halves.

`scripts/fixtures/rsx_cpu_surface_memory.c` defines `ppu_fm_slow`,
`ppu_fm_kind`, `ppu_fm_spin_det` and `ppu_fm_count_hit`. Before this change
it defined `ppu_fm_diag` only. The header no longer has `ppu_fm_diag`.

The launcher options are `--fastmem-gate 0|1` (game `6568abc3`) and
`--fastmem-count 0|1` (this commit). They are game code: the fork has no
launcher. `python scripts/check_runtime_profile.py` covers both keys.

Check: `python scripts/check_ppu_fastmem_diet.py` passes. It compiles the
header in both layouts and the production arm text with its page table. It
rejects 55 header mutants and 27 loader mutants. `python
scripts/check_rsx_cpu_surface.py` passes. Fork check
`tests/check_ppu_fastmem_diet.py` passes with clang-cl and with GCC 13.

Measured result (clean race runs, CPU buffer on, frames 70 to 370 s): the
default (`PPU_FM` absent) gives no gain and no loss that two runs can
separate. Exe `7142478743adb8f5` (run `20261124T180146.290644Z`): median
113.5 ms, p95 168.4, p99 201.1, 2468 frames. Exe `c6aea3c150144769` without
the gate (run `20261124T135543.669738Z`): median 106.9 ms, p95 167.5, p99
189.4. `--fastmem-gate 0` (run `20261124T181357.162518Z`) costs 29 ms of the
median: median 142.4 ms, p95 229.1, p99 322.1. The inline fast paths stay.

## Lean fast memory paths (#348)

Fork branch `codex/frame60-fastmem-diet`, based on `combined` `79e7bb4c`:

- `76ebdb22` perf(spu): export the reserved-line bitmap. Game `cb9db6b`.
- `34a66dae` perf(memory): skip the read sync table when no page is marked.
  Game `f49f9af`.
- Game `ef8fead` perf(ppu): lean fast memory paths. The fork has the change
  as `a3a46080` and `f92dc45c` on `codex/frame60-fastmem-v2`.

`spu_coherency.h` publishes `g_spu_coh_bitmap` and `spu_coh_bitmap_test`.
One bit is one 128-byte guest line. `ppu_fastmem.h` holds a copy of the test
so that the lifted units do not include `spu_context.h`. The check compiles
both and requires the same result for 3,000,000 addresses.

`vm_cpu_read_sync` returns before it reads the page table while
`vm_read_sync_any` is zero. `vm_read_sync_mark_range` sets that flag.

The spin detector of the PPU fast memory reads runs while `ppu_fm_spin_det`
is non-zero. The flag is 1 by default. `ppu_fm_arm` sets it to 0 only for the
exact environment value `PPU_FM_SPINDET=0`. The launcher option is
`--fastmem-spin-detector 0|1`; its default `0` turns the detector off.

Check: `python scripts/check_ppu_fastmem_diet.py` passes. It rejects 11
header mutants and 4 loader mutants. Fork checks: `tests/check_spu_coh_bitmap.py`
(6 mutants) and `tests/check_guest_read_sync_gate.py` (5 mutants).

Profile before the change (run `20261124T011533.717404Z`, exe
`14ecf5d71193d027`, 1177 running samples, exclusive instruction pointer):
the memory helpers hold 43.1 percent of the main thread. `ppu_fm_read32`
25.3, `ppu_fm_read64` 5.9, `ppu_fm_write32` 4.7, `spu_coh_is_reserved` 3.9,
`ppu_fm_read8` 2.5, `sysmem_spu_alias_fixup` 2.0, `ppu_fm_read16` 0.9.

Measured result: none. The lead builds and profiles.

## Per-draw GPU record (#333)

Fork draft PR robbe1912/ps3recomp#11, branch `codex/rsx-draw-gpu-record` on
`combined` `79e7bb4c`: `27f0ec96` (record), `6c36c810` (check), `6bbf4fcd`
(depth column), `b5251494` (name fix). Game: `5688bcb`, `ce5b40d`,
`88bee86`. The game commits name the same change on the stacked branch
`codex/frame60-draw-gpu-record`: `fe840910`, `09bbeb44`, `b96b844b`,
`9654c5f4`.

`RSX_PHASE_GPU_DRAWS=1` with a `RSX_PHASE_CSV` path writes `rsx_draws.csv`
next to `rsx_phases.csv`: one row per timestamped draw, off by default, at
most 2,000,000 rows. The launcher option is `--profile-renderer-draws`.

Checks: `python tests/check_rsx_draw_record.py` in the fork rejects 14
mutants; `python scripts/check_rsx_draw_profile.py` here rejects 21. Both pass.

Measured result: none. The record has no run in the game yet.

## State columns in the draw record (#333)

Fork branch `codex/rsx-draw-merge`, based on `codex/rsx-draw-gpu-record`
`b5251494` (on `combined` `79e7bb4c`): `4147d8a0` (columns and check).
Game `b5e832a6`.

`rsx_draws.csv` gets four columns: `cmd`, `vc_sig`, `fc_sig` and
`state_eq`. They tell whether a draw has the GPU state of the previous
draw of the batch. The rule is in the comment at
`phase_draw_rows_write`. [operations](OPERATIONS.md) names the columns.
The fork has three `cmd` bits. The game copy adds two: another stencil
reference and the first use of a depth surface. For them
`rsx_d3d12_sampler_tables.inc` stores the table of the last bind.

Checks: `python tests/check_rsx_draw_record.py` in the fork rejects 43
mutants and passes 16 fixture controls. `python
scripts/check_rsx_draw_profile.py` here rejects 61 mutants and passes 14
fixture controls. Both pass.

Measured result: none. No run yet.

## Title counts presents (#343)

Fork draft PR robbe1912/ps3recomp#10, branch `codex/rsx-title-counts-presents`
(`84f0d07f`). Game `bea35dd`.

The window title counted each pass of the present code. A race frame has
about four passes. The counter now increments only in the Present branch.

Measured result: before the fix the title showed 22.26 against 5.40 presents
per second in a race (#343). No run read the title after the fix. Use
`frames.csv` until then.

## Snapshot fast path (#326)

Fork draft PR robbe1912/ps3recomp#9, branch `codex/frame60-snapshot-read-fastpath`
on the branch of PR #8: `2c343073` (code), `0f4b903d` (check). Game
`37f4d031a6`, `31243ced06`; launcher `1466cd380d` (`--cpu-surface-snapshot-fast`,
default off).

`RSX_CPU_SURFACE_SNAPSHOT_FAST=1` serves a snapshot request on its calling
thread when no recorded draw targets a range and each range lies in one
current surface that holds it fully, or in no surface. The client repeats the
check after the read. Other requests take the FIFO boundary path.

Check: `python scripts/check_cpu_surface_snapshot_fast.py` passes. It rejects
18 behavior mutants and 10 wiring mutants.

Measured result (run `20261123T231436.539891Z`, exe `e8bba906ecd56785`,
lifted jobs, race proper, last 12 s): 36,864 requests served at once, 1,969
queued (about one per frame). CPU surface reads stay at 62.9 ms per frame (70
frames, median 165.8 ms). One request per frame still waits 64 to 108 ms: the
clamped read at guest `0x4237F500` needs bytes of mip level 1 of the
deformation texture, which the mip pass re-renders every frame. The change is
correct and gives no gain. It stays a draft. The fix for this producer is the
CPU deformation buffer (#346).

## Coherent read fast path (#326)

Fork draft PR robbe1912/ps3recomp#8, branch `codex/frame60-coherent-read-fastpath`
(`622274a9`). Game `a65cb75`. Opt-in after the merge of `main` (#358):
`--cpu-surface-fast 1` enables the fast path, and the default queues every
read. See "Caller-side reads of current surfaces (#326)" below for the
reviewed design that this copy now uses.

A client read of a surface with no recorded write since its last copy is
served on the calling thread from that copy. The renderer keeps one view for
each slot of the surface pool: its guest range and whether a copy would be a
hit.

Check: `python scripts/check_cpu_surface_fast_read.py` passes. It rejects 25
behavior mutants and 5 wiring mutants.

Measured result (run `20261123T220742.148077Z`, exe `714ef6f3a198`, lifted
jobs, last 60 s): fewer than 1,024 reads served at once; the snapshot reads
still cost 42.4 ms per frame. No gain: the slow requests need a copy or match
no surface (#326, comment of 2026-11-23).

## PPU wait profile (#327)

Fork draft PR robbe1912/ps3recomp#12, branch `codex/frame60-ppu-wait-profile`
on `combined` `79e7bb4c`: `c966a319` (code), `bc988f5a` (check),
`bacac6354b` (threshold of short waits, code and check). Game
`f76e643235`, `5ae7bf8ced`, `384d505ae0`; launcher `8dc4cbdfe0`
(`--profile-ppu-waits`, default off).

`PPU_WAIT_PROFILE=1` writes one `[PPU_WAIT_PROFILE]` line per call of
`sys_cond_wait`, `sys_semaphore_wait`, `sys_mutex_lock`,
`sys_event_queue_receive` and `sys_event_flag_wait` that lasts at least
`PPU_WAIT_PROFILE_MIN_US` microseconds: thread, kind, object id, caller
address, start and end. The default of the threshold is 1000. A value of 0
writes a line for each call. Off: no line and no clock read.

Checks: `python tests/check_ppu_wait_profile.py` in the fork rejects 12 header
mutants. `python scripts/check_ppu_wait_profile.py` here rejects 26 launcher
and source mutants and 12 header mutants, and compiles the four syscall files
syntax-only. Both pass.

Measured result: none for the frame time. Without the threshold, diagnostic
race run `20261124T045916` (exe `8856e66571f07c3e`) wrote 17,750 lines in the
last 12 s for 70 frames: about 1479 lines per frame. No run with the threshold
yet.

## Deform draw capture (#346)

Fork branch `codex/frame60-deform-cpu-buffer` on the branch of PR #9:
`7f8ef1ef` (capture), `c91e49bd` (chain dump). Game `f88feaba01`,
`5fbcb5730e`. Off by default.

`RSX_DEFORM_CAPTURE=1` with `RSX_DEFORM_TARGETS=<offset,...>` writes
`rsx_deform_draws.txt` next to `rsx_phases.csv`: the first 64 records (clears
and draws) into a listed RSX surface offset, with state words, texture units,
stream format, the first vertices and the decompiled programs.
`RSX_DEFORM_CHAIN=1` adds `rsx_deform_chain.txt`: the next 64 records in FIFO
order whose colour target 0 is not listed. The launcher needs
`--profile-renderer` (it sets the output path) and `--rsx-switch` for the
keys.

Checks: the vendor backend compiles syntax-only. No authored check yet.

Measured result: none. No run yet.

## CPU deformation buffer (#346)

Fork branch `codex/frame60-deform-cpu-buffer` on the branch of PR #9:
`d912c3c6` (buffer), `d4704cf7` (fix: the B8 brush), `5843b0fd` (shadow
comparison, header, fork document), `0bc3ac59` (fix: switches on the first
call), `c7b58208` (fork test), `65e5a82d` (fix: the private copies of the
shadow mode start as guest memory; dump of the shadow frames), `46ba950e`
(fix: the paint notes stop with the dump budget), `5bbfff2e` (fix: the
shadow copies start as the GPU bytes), `ab206758` (fix: time of the shadow
lines, wheel lines after the first compare), `37cf3948` (dump threshold,
`first` field of a dump record), `756d9f0e` (fix: a covered texel gets
the last paint of its draw). Game `6638e69c9d`, `e6abdbbeb2`,
`039a251ddf`, `ee1dfd3fff`, `d906401bd0`, `54379f34e4`, `9812a9ee40`,
`537d1eaf59`, `d1a2a6bafa`, `1c7a3ec18c`. Off by default.

`RSX_DEFORM_BUFFER=1` with `RSX_DEFORM_TARGETS=<offset,...>` keeps level
0 of each listed surface in host memory. The painter replays each paint
draw at record time: the vertex stream, the brush, the pixel operation
`fp16(saturate(fp16(brush - 0.25) * colour.x + dest))` and row 0 of level
1. The reads of the game then take their bytes from host memory. There is
no copy of the surface and no wait for a recorded draw. The GPU keeps the
paint draws. The native depth query of the game takes its four bytes
through `rsx_deform_sample` in `libs/video/rsx_deform_surface.h`.

The deformation level 0 sits at a different offset on each track:
`00A80500` on the first festival race, `00A7AF80` on Coyote Rage (ticket
#02, "Judgement Day"). A fixed list leaves the buffer off on the other
tracks, and the depth queries wait for GPU copies again. The word `auto`
in `RSX_DEFORM_TARGETS` (alone, or next to offsets: `00A80500,auto`)
lists the target of the loaded track. When a draw sets up its colour
target, the backend lists the offset of the one target with the B8 layout,
pitch 4096 and a 4096 x 4096 clip, before its first clear or paint. It
prints `[DEFORM] auto: target <n> at offset <offset>`. The list holds
`RSX_DEFORM_TARGETS_MAX` (4) offsets; a full list keeps them and prints
one line. Without `auto` the list is as before.

A texel that two triangles of one draw cover gets the last paint of the
draw on its byte before the draw. The backend binds the OffRT of the
target as the texture and as the render target of the draw, so the GPU
reads the destination as it was before the draw. Two draws accumulate.

`RSX_DEFORM_SHADOW=1` with the buffer is the proof. The runtime paints a
private copy per pixel operation and compares the painted columns with
the GPU bytes after a submitted batch. `RSX_DEFORM_OP=<name>` selects
the operation: `fp16` (default), `fused`, `f32`. `RSX_DEFORM_LOG=<frames>`
(300) bounds the shadow lines. `RSX_DEFORM_DUMP=<frames>` writes the first
frames with a difference to a file. `RSX_DEFORM_DUMP_MIN=<k>` (0) limits
the dump to frames with a largest difference of at least `k`. The run modes are in
[operations](OPERATIONS.md).

A read that finds the record of the surface in a change now waits for the
end of the paint (game commit `f617fa9`, fork commit `ec41d295` on
`codex/rsx-deform-sample-wait`). Before, the read returned 0 at once, and
the native depth query read the GPU surface. One such read blocked the main
thread for 80.8 ms (run D25: 26 of 111 race frames). The wait ends at the
next even sequence. `RSX_DEFORM_SAMPLE_WAIT_S` (50 ms) bounds the wait. After
the bound the read returns 0 as before. The wait calls `rsx_deform_yield()`
(`SwitchToThread` on Windows). A `[DEFORM_SAMPLE] waits= timeouts=
wait_us_max=` line prints on the first wait and on each 256th wait. Shadow
mode keeps the old behavior. `scripts/check_deform_cpu_buffer.py` covers the
wait (20 runtime, 7 query and 10 wiring mutants rejected).

Measured result (2026-11-26): the gain is under measurement load. Run D25
(before) had 453 reads of the GPU path in 81,274 samples. Run D26 (after,
build `4089966d`) had 11 in 95,806, 257 waits, no timeout, longest wait
1.1 ms. The clean runs show no gain in the median: 81.1, 81.1 and 81.9 ms
against 76.3, 77.8 and 75.3 ms on `e789dafb` (race time 25 to 105 s; p95
104 to 116 ms against 97 to 114 ms). The clean runs had 6 to 8 reads of the
GPU path against 49 to 63 before. The medians of the day are 76 to 85 ms.

The private copies start as the GPU bytes: a `[DEFORM_SHADOW] start` line
marks the first batch end that finds the GPU surface, and each one after
the backend created it again. That frame does not compare.
Each `[DEFORM_SHADOW]` and `[DEFORM_WHEEL]` line ends with `t_ms`: the
performance clock of `rsx_phases.csv` in milliseconds. A run time is the
value minus `t_ms` of the first row of that file. The wheel lines start
with the first compare that found painted texels.

Checks: `python scripts/check_deform_cpu_buffer.py` passes. It compiles
the production switch code and the read block of the query, rejects 15
runtime mutants, 7 query mutants and 9 wiring mutants, and compiles the
vendor backend syntax-only. In the fork,
`python tests/check_rsx_deform_surface.py` compiles the production
painter, mip row, sampler, shadow comparison and dump, and rejects 41
mutants. `python scripts/check_deformation_query.py` passes with the new
header.

Measured result (exe `8856e66571f07c3e`, clean arms with lifted SPU jobs,
`RSX_DEFORM_TARGETS=00A80500`): the median dt drops from 165.5, 163.7 and
166.5 ms (control, run `20261124T065129.423997Z`) to 98.6, 98.9 and 96.1 ms
(buffer on, run `20261124T065827.621038Z`) in the windows 200 to 212 s, 300
to 312 s and 390 to 402 s. The p95 is 105.0, 106.4 and 102.2 ms with the
buffer on. The surface reads of the deformation data are gone.

The shadow arms compare the CPU bytes with the GPU bytes. S1
(`20261124T061644.583391Z`, private copies at zero): 68 to 89 percent of
the painted texels are equal. S2 (`20261124T101948.193944Z`, exe
`62fadf7802bd24e4`, private copies as guest memory): 8984 of 28179 texels
are equal, 1009 differ by one and 18186 by more than one. The dump of S2
shows the cause: at 425 of its 607 texels the GPU destination is 0 to 5,
and the CPU destination (guest memory) is 22 to 127. `off_rt_get` fills a
new GPU surface with 4 guest bytes a texel and a row stride of `4 * width`,
because the B8 target is RGBA8 on the host. So the GPU surface does not
start as guest memory. `9812a9ee40` starts the private copies as the GPU
bytes. The emulator does not render level 1: its mip pass has positions
that are not finite. 30 FPS is not reached.

S4 (`20261124T130102.888566Z`, exe `f399ecfceddc716e`, with the GPU start)
compared no frame. Its `start` line is at frame 9013, 176.0 s into the
run, and the run ended at 181.2 s. No frame compared up to the last frame
9112: `[DEFORM] frame=9072 ... painted=11 texels=0` shows that the paint
draws covered no pixel. In S2 the first painted texel came 21.9 s after
the first draw without texels, and the 60 compares took 15.1 s. So a
shadow run needs 300 s. `t_ms` is on each shadow line since
`537d1eaf59`.

S5 (`20261124T134739.069671Z`, exe `c6aea3c150144769`, 300 s) compared 59
frames in 18.6 s. Of 38630 painted texels, 32237 are equal (83.5 percent),
4568 differ by one and 1825 by more than one (4.7 percent). The largest
difference is 230 of 255. `fp16` and `fused` are equal at the same texels;
`f32` is equal at 554 texels fewer.

The dump of S5 holds two of the 1825 texels, in frame 8374 at (168, 271)
and (168, 272). The painter painted each twice in the frame. At the
first, the CPU byte is 36 and the byte before the last paint is 75. The
GPU byte is 46: the byte before the first paint (85) plus the increment
of the last paint (-39). The GPU applies the last paint of a draw on the
byte before the draw, because the backend binds the OffRT of the target
as the texture and as the render target of the draw. The painter
accumulated the paints of the draw. `756d9f0e` applies the same
rule as the GPU. It has no run.

## Deformation brush compared with the guest bytes (#591)

Game source commit: this branch. Not in the fork.

The painter of the CPU deformation buffer kept its decoded brush by the texture
words only (`deform_brush_get` in `libs/video/rsx_deform_surface.inc`). Another
track can put another brush with the same words at the same address. The painter
then stamped with the old brush until a draw used another texture, and the game
read other ruts under the wheels than the GPU had painted.

The brush now keeps the guest bytes that were decoded. Its first use in a frame
compares them, and other bytes are decoded again. The comparison has the range
of the decode: it follows the row pitch and ends at the last texel. An unmapped
range reads as zeros, as in the decode.

The note of the comparison is the number of the batch. `d3d12_present` sets the
frame count of the backend to 0 about once a second, so a note on that count
skips the comparison of a first use that lands on the count of the last note.

`scripts/check_rsx_vertex_continuation.py` paints with two brushes at one
address, counts the decodes and the comparisons, and covers a row pitch and
Morton order. One case repeats the frame count of the last note. Seven broken
versions fail. Not run in the game.

The fork `robbe1912/ps3recomp` carries the vendor file on branch
`review/ready90-lead`. Commit
`ea004966fda2875f1247d348ddfa1917be0ba738` (the blob of the fix commit
`2ed50e5f3e0ec04fd5764df4948af22b07379ca8`) holds
`libs/video/rsx_deform_surface.inc` with the blob id
`d94ebcdd01b3f90de9023b04072cc7ca796c9d46`, equal to the blob of the
vendor file at the head of this branch.

## Deformation reads at the edge of the map (#346, #350)

`rsx_deform_sample` gives the bytes behind the last texel of row 0 of level 1
from guest memory. Level 1 of the deformation map has 2048 texels in a row and
a pitch of 4096 bytes. The game blends a read of row 4095 with the bytes one
pitch below, so for x from 2047 to 4095 it asks for these bytes. No draw and
no surface copy writes them. The function returned fewer than four bytes for
such a read, and the game then waited in `vm_read_snapshot` until the renderer
ended the frame. Row 1 of level 1 (x = 4095, the right lower byte) is still
not served.

Measured with a recorder of the waits (local, not in the tree; i7-12700K,
Coyote Rage, the game drives the car, 90 s from the race HUD): 39, 47
and 3 frames of 12 ms or more were caused by such a read before, and 0, 1, 0
and 4 after. The bytes were equal to those of the slow read in 48 of 48
compared reads.

Count line of these reads: `[DEFORMROW] rows=<n> from_cpu=<n>`. `rows` is the
number of reads that take a byte from there. `from_cpu` is the number of
those reads that give four bytes in the buffer mode (`RSX_DEFORM_SHADOW`
off), so the game reads no GPU surface. A read of the shadow mode counts in
`rows` only: the game reads a snapshot there. The line prints at the first
such read, then at each 1024th (reads 1, 1024, 2048), and at the end of the
process (`atexit` in `rsx_deform_init`). The ride harness ends the process
with terminate, so a ride log holds the lines of the reads and no line of the
process end. The count stays 0 when the deform mode is off (the default).
Fork commit `961f7769` on `review/deform-604`, a local continuation of
`fork/review/deform-604` at `afe00713`, not pushed.

## SPURS wait priority (#327)

Fork branch `codex/spurs-wait-priority` on `combined` `79e7bb4c`: `a84237da`
(code), `c90a4099` (check). Game `a0250241a0` carries the code. The check
`scripts/check_spurs_wait_priority.py`, its fixture, the launcher lines of
`--spurs-wait-priority`, their two tests and this section are in the commit
that carries the check. Default off.

`SPURS_WAIT_PRIORITY=1` gives a free lane first to the workload that a PPU
thread waits on. The job wait adapter registers a callback with the runtime.
The callback returns the job list address of the marker wait. The coordinator
maps the address to the first workload of the instance with that data and
tests that workload at the first position of the scan of each free lane. The
admission checks do not change. The other workloads keep the order of the
cursor. The coordinator prints `[SPURS_WAIT_PRIORITY] waits=N boosted_jobs=M`
at most one line per second.

Checks: `python tests/check_spurs_wait_priority.py` in the fork rejects 22
header mutants and 10 source mutants. `python scripts/check_spurs_wait_priority.py`
here rejects 22 header, 10 source, 7 adapter and 5 launcher mutants, and
compiles `cellSpurs.c` syntax-only. `scripts/check_native_job_wait.py` passes
with the changed adapter. Both pass.

Measured result: none. No run yet.

## SPURS marker wake (#327)

Fork `combined` `79e7bb4c` holds the host line commit hook in `ab8da921`
(`feat(spu): add host line commit wakeup`). The fork needs no other change,
so this item has no new fork commit, fork check or fork doc. The game commit
that carries the code copies the hook into `vendor/ps3recomp`. The check
`scripts/check_spurs_marker_wake.py`, its fixture, the launcher lines of
`--spurs-marker-wake`, their two tests and this section are in the commit
that carries the check. Default off.

`SPURS_MARKER_WAKE=1` ends a marker wait of the game at the commit of a job.
Without the switch the wait reads the counters of its job list 64 times and
sleeps in a high-resolution timer with a due of 100 us. On the build machine
the timer wakes after 0.52 ms at least, so each cooperation is late by about
0.4 ms. With the switch on, the runtime calls a host hook after each
committing PUTLLC on a guest line. The job wait adapter installs the hook,
keeps the lines of the job list that a marker wait waits on, and signals an
event when one of these lines commits. The wait blocks on the event and on
the timer, so a lost wake-up cannot hang. The runtime calls the hook only
after a successful PUTLLC or PUTLLUC, after the coherence lock is released.
Only one waiting thread owns the line filter and event at a time. It clears
the filter when its wait ends. Other waiting threads use the timer.

`SPURS_MARKER_WAKE=2` adds a filter on the committing thread. The wait
publishes its marker with the lines of its job list. The hook reads taken
and the six lane counters of that list with `vm_read16` and signals only when
the predicate of the wait holds on that read: taken and all lanes at or above
the marker. A commit that does not complete the marker does not signal. The
hook is a hint: the waiter reads the predicate again after each signal and
after the timer, so a wrong "no" costs one timer step and a wrong "yes" costs
one poll. The adapter counts the steps that a signal ends and prints the
count as `wakes=` on its `completed=` log line.

Checks: `python scripts/check_spurs_marker_wake.py` here rejects 5 source
mutants of `spu_channels.c`, 2 adapter audit mutants, 12 adapter mutants and
5 launcher mutants. It builds the adapter with the wait core and compiles
`spu_channels.c` syntax-only. `scripts/check_native_job_wait.py` passes with
the changed adapter. Both pass.

The timings in [#327](https://github.com/robbe1912/motorstorm-mv-recomp/issues/327)
cover the original path, not the reviewed version.

Measured result for value `1` alone (second host, exe `af9167f5`, run
`20261129T211942` against control `20261129T203206`, Session Y options): no
change of the race medians within 1.1 ms (73.1 / 49.6 / 47.9 ms against 72.3
/ 50.7 / 47.9 ms). The steps of the marker waits rise from about 30 to about
150 per race frame, because each job of the waited list wakes the wait. The
run with the wait priority together (102.8 ms median against 89.6 to 94.7)
is worse by 10 ms; the two switches were not separated. Value `2` has no
timing run.
`python scripts/check_spurs_marker_wake_filter.py` rejects 2 launcher, 3
adapter audit and 16 adapter mutants. It builds the adapter with a fixture
that runs 20000 waits against a committing thread: no lost wait, no second
step with value `2`.

## Slower-GPU completion model (RSX_GPU_SCALE)

Game-repository change to `libs/video`: new `rsx_gpu_scale.h`, used by
`rsx_d3d12_backend.c` and `rsx_cpu_surface.inc`. A user session cannot slow
the host GPU (no administrator rights for `nvidia-smi -lgc`), so
`RSX_GPU_SCALE=<float>` (opt-in; a decimal float greater than `1.0`; unset,
empty, `1` or `1.0` is off and any other value is reported once and left off)
models a GPU that needs `<float>` times the host GPU time. The GPU is not
slowed. With the switch on, every submitted command list (frame batch, CPU
surface copy, surface prefetch) carries a start/end timestamp pair in a
private query heap and a four-entry readback ring. The RSX thread reads a
pair only after its private fence target completes, so the ring never stalls
the thread the way the phase readback does. Each batch is ready at submit +
GPU ms * scale: first from the mean of the last four measured batches, then
from its own measurement. A ready time never moves earlier. After each real
fence wait the RSX thread sleeps on a high-resolution waitable timer:
`wait_for_gpu` and the buffer reuse in `move_to_next_frame` until the ready
time of the frame index that the wait used, the CPU surface copy and the
prefetch take and retire (they drain the queue) until the latest ready time
of all buffers. Before `Present` it waits for the batch presented `N - 1`
presents ago (`N` = `FRAME_COUNT`, the buffer count of the swap chain as
created). `[GPUSCALE] scale=<s> batches=<n> measured_ms=<sum>
waited_ms=<sum> estimate_ms=<e>` is one stderr line per second. Off by
default: one cached test per hook, no query, no timer.

Limits of the model: it scales the measured command-list time only. Memory
bandwidth, cache effects and GPU contention from other processes are not
modeled. The first batches run on the estimate of the last four measured
values, so the model is one batch behind. `Present` stays vsynced and the
real GPU still finishes early.

Coverage: `check_rsx_gpu_scale.py` compiles the production header with a
plain C fixture (off by default, refused values, scale 4 with a measured
10 ms gives ready = submit + 40 ms, the estimate path, later-only ready
times, a ring slot frees only at collect, a zero due wait, the two- and
three-buffer present chain; five mutants), audits the hooks in both files
(two removed-hook controls) and syntax-compiles the backend with
`clang-cl /Zs`. No GPU execution or game input.
Measured result: none. No run yet.

## Image-scoped native job admission (#219)

The existing fork carries the selector on `codex/native-owned-image-scope`
at `c5a23d5469dc326c5e1676b35e1389e469f6c5bd`. The runtime checks the
first containing resident image at lifted entry and continuation. An explicit
image selection retains interpretation for other images and for policy
services. Authored runtime tests compare full execution state for nested
calls and overlapping owners. The policy service fixture also checks that a
resident job can enter compiled code while its service stays interpreted.
The Windows MRT fixture also aligns each readback placement to the D3D12
placement requirement while preserving its pixel and blend checks.
## In-place job write-back merge (#365)

PR [#369](https://github.com/robbe1912/motorstorm-mv-recomp/pull/369)
head `17ae424b80ff4dcdc436d8c903a3141b1e9b1ff5` adds a scheduling experiment.
It is not hardware DMA semantics. The launcher defaults to off.
Explicit `--spu-inplace-merge 1` selects image 211.

The runtime selectively carries own-fork commit
[`ea4510204f9b0f0232a52febdc971ac1e39ae883`](https://github.com/robbe1912/ps3recomp/commit/ea4510204f9b0f0232a52febdc971ac1e39ae883)
and atomic-fixture update [`5f37f7b9`](https://github.com/robbe1912/ps3recomp/commit/5f37f7b95ddb55b5236f54129a840a7807e1525d),
integrated on own-fork `combined` at [`b020a148`](https://github.com/robbe1912/ps3recomp/commit/b020a1483cc9d6f2bd96547824cb10a6a40a8003).
The helper header and runtime include come from `ea451020`. The port retains
the curated DMA alignment, address
aliasing, explicit tag argument, diagnostics and eight-slot-plus-overflow
MFC registry. It adapts snapshot destruction and abandoned-stack cleanup
to that registry. Stack-job returns, context resets and destruction release
the private state. This is a selective port, not a whole-runtime replacement.

The trial applies the image filter at learning and at each PUT. It consumes
each written subrange until another eligible GET. Overlapping GETs, atomic
GETs, LS replacements and EA aliases invalidate eligibility. Committed
atomic PUTs consume it; failed atomic PUTs do not. Resumed lists do not
establish eligibility, merge or learn from the acknowledging image.
Raw LS mappings and host-published contexts use ordinary copies.
Configuration publishes once under a lock. Only the exact switch value `1`
enables it. Invalid image filters disable it.

The table holds up to 4096 learned `(EA, size, image)` keys. Each engine has
64 GET records. Only learned ranges retain snapshot bytes. These limits
bound storage; they do not prove that the learned policy is correct.

Two known limits remain:

- Learned keys have no guest allocation generation. Reusing an address can
  apply the policy to an unrelated object. Host MFC lifetime cleanup does
  not solve guest allocation reuse.
- A changed 16-byte chunk writes all its bytes. It can overwrite a competing
  PPU write to another byte in that chunk. Even byte-level comparison would
  not prove store intent when the SPU writes a value equal to its GET value.

The PR reports local diagnostics for the node-0 overwrite in issue #365.
Those reports motivate the experiment. They do not prove general DMA
equivalence, full gameplay correctness or a performance result for this
corrected trial. The [author response](https://github.com/robbe1912/motorstorm-mv-recomp/pull/369#issuecomment-7351700151)
accepts holding default-on integration and identifies allocation reuse as
unproven.

Run the game-free helper contract against the curated runtime:

```text
python scripts/check_spu_inplace_merge.py
```

The fixture includes production helpers and checks synthetic GET/PUT byte
results, partial and repeated writes, aliases, image exclusions, exposed
contexts, disabled configuration and guard mutations. It also drives the
curated list walker and stall acknowledgement. The own-fork check
`python tools/test_spu_sdcrz.py` exercises real channels for storage controls,
atomics and resumed lists on POSIX. The curated vendor does not yet include
the fork's SDCRZ implementation. A future SDCRZ port must invalidate
overlapping merge records with `spu_ipm_invalidate_ea` before zeroing memory.
The authored fixture inputs
use synthetic fill bytes, descriptors and instruction encodings. They do
not contain copied game images or generated guest source. These checks do
not establish safe allocation reuse or simultaneous host-write behavior.
Full gameplay and performance acceptance remain separate.

## SPURS lane count override (#327)

Fork branch `codex/spurs-lane-count` on `combined` `79e7bb4c`: `d3067667`
(code), `e8dcbfda` (check), open as robbe1912/ps3recomp#13. Here: the code and
the check carried from `9c978b40` and `91ed55ec`, plus one change: a SPURS
instance that requests one lane keeps it, because a race creates a one-lane
instance beside the five-lane job instance and the override raised both.
Default off.

`SPURS_LANES=N` with `N` in 1..6 replaces the lane count that the game
requests for an instance that requests more than one lane.
`spurs_initialize_common` applies it after its validity check and writes the
effective count to the instance. The log line of the initialization shows
`nSpus=<effective> requested=<game>`.

Checks: `python scripts/check_spurs_lane_count.py` rejects 6 header, 8 source
and 5 launcher mutants (the source mutants include a one-lane instance that
takes the override), and compiles `cellSpurs.c` syntax-only.

Measured result: see `--spurs-lanes` in [OPERATIONS.md](OPERATIONS.md):
+1.56 fps +/- 0.40 SE at the start of a race, 8 races per arm.

## Compact VP vertex layout (#339)

Local to this vendor copy; there is no `combined` counterpart. The D3D12 VP
path wrote every vertex as all 16 float4 attribute slots (256 bytes), while
MotorStorm's race vertex programs read about 4. When `rsx_vp_analyze_inputs`
knows a program's inputs exactly, the vertex shader is built with
`rsx_vp_decompile_compact_ex`, the PSO input layout lists only those slots
16 bytes apart, and the upload packs only them (`rsx_vp_layout.h`). Draws
start at a multiple of their stride, records carry `vb_stride`, and replay
rebinds the vertex buffer view when the stride changes. A compact record
without its own guest fragment-program pipeline is skipped and logged,
because the fallback pipelines read all 16 slots. The full layout is the
default. `RSX_VP_COMPACT=1` enables compact uploads. The slot debug switches
(`VP_BYPASS`, `VP_TESTTRI`, `RSX_DBG_VTX`, `RSX_DBG_SCALE`, `RSX_DBG_TRACK`,
`VTX_DUMP`, `IDX_DBG`) force it. Game-free coverage: the vp_upload,
indexed_strip, restart, triangle_capacity and depth_contract checks run the
production code with compact layouts too.

Measured result (26 Nov, i7-12700K + RTX 4070 SUPER, EXE
`02692b17972dc56dfd6e5f942dfdc23e3c2ac92d930db7243026213aaa9fb7a0` on a local
tree with #355-#358, one EXE, 8 races per arm, window t=100-130 s): compact
860.1 presents per 30 s (842-883) vs `RSX_VP_COMPACT=0` 833.6 (791-870),
+0.88 fps +/- 0.38 SE, one-sided permutation p = 0.018; renderer CPU per
present 25.2-25.8 ms vs 27.6-31.0 ms. 0 skipped draws. No 30 FPS, graphics
parity or interpreter-removal acceptance is claimed.

## Slot-only vertex fetch, decode tables and VP lookup memo

Local to this vendor copy. Three exact cuts in the D3D12 vertex path; the
uploaded bytes and the chosen vertex programs are unchanged.

- With `RSX_VP_COMPACT=1`, `rsx_fetch_vertex_slots` (`rsx_vertex_fetch.c`)
  decodes only the attributes the layout carries, straight into packed
  order, instead of filling all 16 slots (a 256-byte constant copy per
  vertex) and repacking. Arrays no layout slot reads are not resolved; the
  carried ones resolve per element in the full fetch's order. The indexed
  strip cache holds packed vertices. `VTX_POS` now forces the full layout.
- UB and CMP components read tables of the same IEEE single-precision
  divisions (`rsx_vertex_decode_tables.h`) instead of dividing per component.
- `vp_get_vs` reuses its result for a repeated (state, `vp_ucode_epoch`,
  start slot). Every `NV4097_SET_TRANSFORM_PROGRAM` word gives the state a
  new process-wide epoch, and a remembered cache slot is used only while it
  still holds that program's hash.

Game-free coverage: `check_vertex_prepared.py --mutants` (slot fetch against
the full and scalar fetch, resolve order, every UB byte and CMP field,
every table entry) and `check_rsx_vp_get_memo.py` (the production
`vp_get_vs` and microcode write under random writes, start changes, state
copies, resets and evictions).

Measured result (27 Nov, i7-12700K + RTX 4070 SUPER, local tree with #355-#359
and compact on in both arms, 8 races per arm, window t=100-130 s): renderer
(`frame_clock`) CPU per present 22.08-23.24 ms vs 24.11-25.35 ms (-2.1 ms),
but fps unchanged: 880.2 vs 878.6 presents per 30 s, +0.05 fps +/- 0.28 SE.
The renderer was not the limit at that point.

## Native policy-module services (#327)

Own-fork branch `codex/pm-native-services` carries the reusable runtime and
authored differential fixtures through `20245d30`. Game-specific registration
stays in this repository. The default-off `SPU_PM_NATIVE_SVC=1` switch admits a
registered service only for a `bisl r0` from a resident job with both the call
and its continuation in that job's span. The registered LS code ranges must
match the pristine text published through an interlocked cache state. The
drain closes the service scope when the call bracket ends.

The opt-in `SPU_PM_SVC_VERIFY=1` path compares the interpreted service with a
private compiled replay. The authored fixture builds the actual interpreter,
drain and owned gate with lifter-emitted calls and service bodies. It checks
full GPR/LS/status parity in seventeen modes and rejects thirteen compiled
mutants, including a jump at the purported call site, a nested call whose call
site lies outside the registered ranges, and the verifier applied to a nested
call. The fixture uses authored bytes.

A `bisl` inside a registered service text that reaches another registered
entry is a service call too: its call site lies in a registered code range.
The lifted entry runs inside the scope of the first call, and that scope stays
active after the nested call ends. Before this rule, the service gate refused
a nested call and counted it as not a job call. The scope rule of the owned
gate then ran the entry compiled only when its target lay in a registered
code range. A nested call also replaced the scope of the first call.

## Service entry 0x2E18 for the job code (#398)

The job code of the six SPURS lanes calls image 3 routine `0x2E18` with
`bisl`. The routine has 22 instructions in the registered code range
`0x2D68` to `0x3008`. Run `20261205T043419` shows 260 of 1342 walk-in exits
into `0x2E18`. The entry was not registered, so the service gate refused the
call and the interpreter ran the routine.

`src/motorstorm/spu_pm_services.cpp` adds `0x2E18` to `kEntries`. The
runtime does not change. The code range of the entry is registered already.

Gates: a race run with `SPU_PM_SVC_VERIFY=1` gives zero mismatches, and
`scripts/check_spu_pm_services.py` exits 0.

Measured result (2026-12-06, exe `e6157433723a`, commit `9eeb543a`, 2 runs of
240 s with `--native-policy-pass --pm-native-services --pm-svc-verify`): 0
`[pm-svc] VERIFY MISMATCH` lines. The verifier confirmed 2,438,620 and
2,305,822 calls (`ok`). `bad`, `incomplete` and `overflow` stay at 0. Both runs
reached the race (2 of 2 observed). With the verifier on, the frame time is
31.8 ± 0.1 FPS, p50 31.1 ms. The verifier interprets and replays each call.
These frame-time numbers are not a result of the service gate.

## Held textures validated by guest write watch (#332)

The runtime uses own-fork commit
[`f95dd6eb`](https://github.com/robbe1912/ps3recomp/commit/f95dd6eb3c07e2ba7b988e06132610df78cb9af7).
It builds on sp00nznet/ps3recomp `e85647a3`
([#727](https://github.com/sp00nznet/ps3recomp/pull/727),
[#728](https://github.com/sp00nznet/ps3recomp/pull/728); MIT).

The watch protects host pages and records the first guest write to each
page. A protection change excludes its range from the watch until the
platform call ends. The Windows demand-commit handler does this for the
whole 64 KiB block. The watch runs before that handler. The PPU write
guard excludes its block from the watch before it sets protection.
The watch also excludes announced OS write destinations for the life of
the VM. The kernel cannot run the user-space fault handler.

`RSX_TEX_WATCH=1` with `RSX_TEXTURE_RETENTION=1` checks a watch for the
same source span as the texture hash. The renderer arms the watch before
a hash or an upload. It skips the next hash only if every page is clean.
An upload that races a tracked write must upload again at the next
validation. If the watch refuses a span, the renderer uses the hash. Verify mode
hashes clean spans too and reports `[TEXWATCH] MISSED` on a difference.

`PS3RECOMP_VM_WATCH_COMPARE=<n>` is an addition of this repository (not in
sp00nznet/ps3recomp `e85647a3`). A page that faults `n` times within two
seconds stays writable. The watch keeps a copy of it with one epoch for each
128 bytes, and `vm_clean_since` compares the bytes of the asking span. After
16 seconds the page returns to the normal watch. A protection change, an
announced OS write or a preserving watch ends the comparison at once.
At most 1024 pages hold a copy: about 10.25 MiB in total at a 4 KiB page,
allocated when the switch is on. A hot page that finds the table full keeps
the normal watch; `[vm-watch] compared page table full` says it once.
[check_vm_watch_compare.py](../scripts/check_vm_watch_compare.py) covers it:
a changed texel in the first, the middle and the last 128 bytes of a span,
the three ways to end the comparison, the keep time (a page that is no longer
written costs no fault after it), the full table, and ten wrong texts.

The count line of the compared pages for the log of a run is
`[VMWATCH] compared=<n> full=<n>`. A ride that is measured ends with a
terminate, so the line must not wait for the end of the process: it prints
during the run at the first compared page and then at each 1024th compared
page. One last line prints at the end of a process that compared at least
one page. `compared` counts the pages that moved to the comparison; `full`
is 1 when the copy table was full once at that line. The fixture of the
check reads the lines of the long run: at compared 1, at 1024, and the end
line with the count of its last line.

The same two vendor files are on the fork `robbe1912/ps3recomp`, branch
`review/watch-590` at `9a9ea053e1c86f747423d1113e2eaa48004e0713`
(`runtime/memory/vm_watch.c`, `runtime/memory/vm_watch.h`). The blob ids
are equal in the game and in the fork at that commit.

[check_rsx_texture_watch.py](../scripts/check_rsx_texture_watch.py) checks
the write and protection paths, plus reuse, re-arming and hash fallback.
It uses no game data. The author reported race results on the original
implementation in [#332](https://github.com/robbe1912/motorstorm-mv-recomp/issues/332#issuecomment-7183145446).
Those results do not measure the reviewed version.

## Indexed vertex upload cache

Game source commit: this branch. Reusable fork validation: `robbe1912/ps3recomp`
branch `fix/pr363-captured-packets` (`3f0566a8` write watch and `7221e204`
fixed-stride vertex cache; SDK Release run `46954195345` passed on Windows,
Linux and macOS). The game copy adapts the same cache and captured-byte
continuation to `rsx_vp_layout.h` compact vertex strides and uses the guest
write watch of #332 (above). sp00nznet/ps3recomp#718 keys a cross-frame vertex
cache by a content hash; hashing the vertex ranges cost 9.3 ms per frame in a
MotorStorm diagnostic, so this cache uses the watch instead of a hash.

`RSX_VC_CACHE=1` (with `PS3RECOMP_VM_WRITE_WATCH=1`) in
`libs/video/rsx_d3d12_backend.c` keeps converted indexed VP uploads
(triangles, strips and fans; not quads). The key hashes the draw kind, index
address, count and size, restart state, the attribute layout, every active
slot's address, format and stride, and the constant attributes. Strips and
fans also key the cursor they continue from. An entry is reused only if the
watch reports its index span and each slot's referenced vertex span clean
since the epoch armed before conversion. A strip entry's span also covers the
held first and previous vertices. A TRIANGLES list fetches a restart-valued
index, so only strips and fans leave the restart index out of the span. The
key holds raw slot offsets, so a hit resolves each range again and requires
the recorded address: a remapped MAIN window misses. A fill requires every
1 MiB MAIN page of a range to resolve in sequence; a range that does not is
converted into the ring at each call. These three rules come from the #363
review. Conversion writes straight into one of two
persistent upload-heap arenas. Arenas are bump-allocated and never rewritten
in place. At a present with no recorded draws, when the active arena is over
3/4 full, the renderer waits for the GPU and switches to the other arena,
which it resets and whose entries the new generation invalidates. Switches
stay at least 120 presents apart; until then a full arena sends fills to
the ring, so a live set larger than an arena cannot switch every present.
Replayed records name their buffer (ring or arena) and rebind the vertex
buffer view when it changes. Triangle records merge only when contiguous in
the same buffer. A continuation that would mix ring and arena output copies
the already-captured bytes into the ring (`vc_join_run`) without re-reading
guest vertex, index or constant state. A draw with no arena room, or whose
span the watch refuses, converts into the ring as before.

[check_rsx_vertex_cache.py](../scripts/check_rsx_vertex_cache.py) compiles
the production cache with the real attribute prepare and authored memory,
watch and uploaders. It covers reuse, element, index, local-array and
constant changes, strip cursor and held vertices, arena switch draining and
invalidation, ring fallback and verify mode. It also rejects twelve source mutants that
drop a guard. Three probes from the #363 review
([fixtures/rsx_vertex_cache_probe.c.in](../scripts/fixtures/rsx_vertex_cache_probe.c.in))
write a restart-valued vertex of a TRIANGLES list, remap the MAIN window under
unchanged LOCAL indices, and write through a noncontiguous interior MAIN
page. Each must miss with fresh bytes, and each reuses outdated data when its
rule is removed (three more mutants). It uses no game data.

[check_rsx_vertex_continuation.py](../scripts/check_rsx_vertex_continuation.py)
checks 92 captured-byte continuation cases across arena hits, full-arena
fallbacks, contiguous fills, ring growth on both parities, record capacity and
draw-state boundaries. It uses no game data.

Measured result (one machine, i7-12700K + RTX 4070 SUPER; exe
`708ed319182811a3`, built from this branch at `db2746bb` plus two local input
aids that are not in the branch; idle-vehicle race, window 120 to 150 s, the
same exe with the cache on and off, 8 alternating races per arm): 938.1
presents per 30 s with the cache against 870.4 without (+2.26 fps, standard
error 0.54, Mann-Whitney U 62/64, one-sided permutation p = 0.0001; ranges
908-968 and 796-917). Frame_clock CPU per present falls from 27.3 to 17.2 ms;
the main thread, which limits the frame rate, moves from 16.6 to 16.1 ms. In
the cache races: about 1.11 M hits per 600 presents, hit path 0.54 ms per
present, 0-2 arena switches, `full=0`, `noncontig=0`. A verify-mode race on
the same exe: `BAD=0` over 1.1 M hits per 600 presents (1 in 512 compared).
Run-to-run variation on this machine is up to about 0.8 fps between sessions.
That race measurement ran on `db2746bb` before the captured-byte continuation
fix (`vc_join_run`).

## Coherent surface prefetch (#322)

The reusable implementation and authored validation are own-fork modular and
combined commit `9a5efceeeec9dcb13047af799dda176fa2147edf` in
`robbe1912/ps3recomp`. All eight modular workflows, including SDK validation on
Windows, Linux and macOS, passed. Existing toolkit snapshot requests and their
owned FIFO boundaries remain intact. The shared fence/prefetch block is carried
selectively into this byte-read consumer.

CPU reads continue through the coherent renderer handler. Reuse requires the
exact current GPU generation and resource/guest layout. Missing or superseded
copies follow the coherent copy path. Prefetch copies have their own command
allocator/list and real completion fence. Resource retirement waits before
untracking, and device-removal sentinels or incomplete waits stop visibly.
The bounded hex parser rejects malformed, overflowing and duplicate offsets.

The production-body model passes thirteen compiled mutants on Windows/Linux.
The full-backend authored GPU fixture passes on actual WARP and hardware,
covering feature-off/on byte equality, current generation reuse, completed newer
writes, in-flight reads, pitch changes, retirement and resource replacement.
Four compiled GPU mutants must fail. The varying-clear fixture admits only its
expected optimized-clear-value performance warnings and rejects other validation
messages/errors. Existing snapshot WARP controls and all 45 assertion-enabled
Windows native CTests passed. Two snapshot mutant needles were scoped to their
actual coherent-copy/retirement functions after the added prefetch helpers.

The feature remains opt-in. Original author measurements retain their stated
revision and local-change qualifications. Current native-title visuals, matched
performance, minimum 30 FPS and interpreter removal remain open.

## Caller-side reads of current surfaces (#326)

The original implementation is own-fork commit `622274a9cf` in
robbe1912/ps3recomp#8. The order fix is on own-fork branch
`codex/surface-fast-order`. The renderer publishes one view for each
surface-pool slot. A client thread uses a view only when all overlapping
surfaces are current, no recorded surface writes wait for submission, and
the complete view table stays unchanged during the scan. If the view
table cannot grow, all reads use the queue. `RSX_CPU_SURFACE_FAST=1` enables
the fast path. A served read notes its surface for the prefetch refresh.
Game-free coverage: `check_cpu_surface_fast_read.py`.

## Eager submission after writes to listed surfaces (#326)

The reusable fork implementation is at `abeb4200`, with the WARP fixture
update at `a954e9d0`. Both are integrated in `combined` at `eb954250`.

`rsx_cpu_surface.inc` gains `RSX_CPU_SURFACE_EAGER`, a list of up to four RSX
surface offsets (same strict 1-8 hex digit parser as the prefetch list; none by
default). `cpu_surface_capture` marks the batch when a recorded draw or clear
records a bound listed render target with a nonzero pitch.
`cpu_surface_flush_recorded` submits through the existing nonpresenting
capacity path at the first draw boundary
whose active targets exclude the listed surfaces, or at the idle pump. The
decision checks the renderer service-thread owner and `render_frame` replay
before it reads any renderer state, as the early submission for pending reads
does; `render_frame` clears the mark after `cpu_surface_batch_submitted()`
and before the prefetch refresh. Reads keep the coherent contract: each still
needs the surface's current generation.

In MotorStorm races the HDR exposure target (`02A30480`) is read once per frame
10-20 ms after its write is recorded, so the batch with that write reaches the
GPU before the read instead of when it arrives. `run.py
--eager-surface-submit 1` lists it. `check_cpu_surface_eager.py` compiles the
production block against a renderer model (16 mutants) and checks the capture,
init, render_frame and flush wiring; `check_cpu_surface_prompt.py` covers the
eager request on the shared flush hook. Visual parity in a driven race was
checked on a local build; broader title coverage is open.

## Draw cap per submitted batch

Fork branch: `review/submit-draws-cap` at
`8b53c327` ([draft runtime PR #17](https://github.com/robbe1912/ps3recomp/pull/17)).
Game source commits: `618f6373` and `1ef6555e`. This selective port keeps
the fork's serialized retirement path. The game retains its existing overlap
path. `tools/check_submit_draws.py` in the fork checks the parser and boundary
with five compiled mutants.

`RSX_SUBMIT_DRAWS=<n>` (opt-in; decimal 16..`MAX_DRAWS`; any other value is
reported once and leaves the cap off) makes `ensure_draw_record_capacity()` submit the batch through
`submit_record_capacity()` at the first draw boundary with `n` or more draws,
once the backend is initialized. The check uses `>=`, so a draw added without
passing a boundary only delays the submission and never trips the capacity
helper's overflow abort. Draw merges skip the boundary as before. A CPU read
still waits for the batch that writes its surface; with a cap, less of that
batch is left to prepare and replay when the read arrives. `run.py
--submit-draws N` sets it. `check_rsx_submit_draws.py` compiles the production
parser (5 accepted, 10 rejected values, two mutants); `check_rsx_record_retire.py` runs the
cap against the production ensure/submit/retire bodies with three mutants.
Measured result (2026-11-26): one race run with the cap at 256 is slower than
the three runs without the cap, so the cap stays off. The numbers are in the
measured result paragraph of the section "Early submission for pending CPU
reads (#321)".

## Draw-record capacity (`RSX_DRAWS`)

`RSX_DRAWS=<n>` (opt-in; a power of two in 16..`RSX_DRAWS_LIMIT`, default
ceiling 8192; any other value is reported once and keeps the default) sets
how many draw records one batch holds. `ensure_draw_record_capacity()` then
submits the batch through `submit_record_capacity()`. The backend reads the
switch once at init, before it sizes the per-draw constant uploads and the
SRV heap. `RSX_MAX_DRAWS` stays the build default (`PORT_RSX_MAX_DRAWS`,
2048). `MAX_DRAWS` is the capacity in force (`s_record_capacity`). An array
with a static extent holds the ceiling `RSX_DRAWS_LIMIT`: the record array,
the draw-CSV rows, the per-draw descriptor tables with their dedup hash, the
vertex-shader cache, the PSO reference list and the debug keep/move arrays.
Every other consumer follows the runtime value: the capacity helper, the
parity strides of the per-draw constant buffers, the texture pool and
offscreen-target limits, the SRV heap size and the phase query heap. `run.py
--rsx-switch RSX_DRAWS=8192` sets it, and the launcher clears an inherited
value. `RSX_SUBMIT_DRAWS` stays in record units. Its upper bound is the
capacity in force. Measured result: none yet. Game-free coverage:
`check_rsx_record_capacity.py` compiles the production parser (9 accepted
and 20 rejected values, 8 header mutants). `check_rsx_record_sizing.py` runs
the production state clear and the descriptor-table dedup at four
capacities, and rejects a fixed-size consumer that does not use the ceiling
(10 mutants).


## Submission reason counters (`RSX_RETIRE_STATS`)

`RSX_RETIRE_STATS=1` (opt-in; only the exact value `1` turns it on; the
switch is read once at backend init) counts each batch submission by the
reason that caused it: `cap` (the record array is full), `submitcap`
(`RSX_SUBMIT_DRAWS`), `read` (a queued CPU read, including a snapshot FIFO
boundary), `eager` (a listed eager surface), `present` (the guest flip and
the host ticker) and `frameend` (the display-clear frame boundary). Every 300
`render_frame()` calls the backend prints one stderr line with the counts of
the window that just ended, for example
`[RETIRE] frames=300 cap=12 submitcap=0 read=40 eager=3 present=2 frameend=243 total=600 contexts=1`.
The reason counters reset after each line. `frames` is the sum of the window
counts and is 300 on every production line; `total` is the number of
submissions since backend init. `contexts` is the number of command lists per
submission, which is one. With the switch off each hook compares one flag and
does no other work: no clock read and no allocation. `run.py --rsx-switch
RSX_RETIRE_STATS=1` sets it, and the launcher clears an inherited value.
`check_rsx_retire_stats.py` compiles the production decision bodies with the
production header (four switch values, nineteen mutants) and runs the
launcher contract.

## Title-bar FPS

Game-repository change to `rsx_d3d12_backend.c`; not ported to the runtime fork.
The title-bar statistics run on every `render_frame()`, which also executes
batches that do not present (capacity drains, CPU-read submits, offscreen-only
batches). `FPS` now counts only calls that present, and `batches` shows the
`render_frame()` rate the old number was. The `[FPS]` lines already counted
presents and are unchanged. Display only. `check_title_fps.py` compiles the
production block (six states, five mutants).

## Job dispatch log and depth-guard ring (#327)

The reusable depth guard is on own-fork branch `codex/spu-depth-ring` at
`fefcd49a`. The depth limit and history are worker-local. An atomic flag
retains the single process-wide report when multiple workers trip.

Two costs every native job transfer paid, found by a line-level sample of
MotorStorm's vehicle job:

- `spu_channels.c`: `spu_indirect_branch` logged the first 16 and every 64th
  transfer into a claimed resident job span (`[pm-jobmod] DISPATCH`). A lift hit
  is every native job transfer, so a race wrote about 875,000 lines (117 MB) and
  the SPU threads waited on stderr and the C runtime's stream lock. Lift hits
  now log only with `SPU_JOBMOD_DISPATCH_LOG=1` (`run.py --jobmod-dispatch-log`);
  unset or `0` is off and any other value aborts. Misses
  (`resolver=MISS->interp`) remain enabled by default. Each worker owns its setting and separate hit and miss counters.
- `spu_drain.c`: `spu_depth_guard` wrote its ring of recent drain sites, shared
  by every SPU thread, on every lifted call, so its cache line moved between
  threads constantly. The ring is now per thread (`SPU_THREAD_LOCAL`). It is
  only read when `SPU_HOST_DEPTH_MAX` trips, and then lists the tripping
  thread's own cycle.

`check_spu_native_owned.py` runs the owned fixture with the switch unset, `0`,
`1` and `2`. Behaviour is otherwise unchanged.

## FACING and full polygon-offset identity (#320)

The reusable port is own-fork modular commit
`e6554ae0c44f7cf941989f0d8d357551fa1cb36e` in
`robbe1912/ps3recomp`. It preserves the toolkit's distinct colour-input saturation
and the curated decompiler's existing colour behavior. FACING input `0xE` uses
`SV_IsFrontFace` with signed unit vectors; programs using other inputs retain
byte-identical HLSL in the authored control. Winding remains part of the raster
key with face culling disabled.

Regression-first checks found that the proposal's packed polygon key erased a
factor of `0.015625` and reduced units `65536` to `2047`. The correction carries
both guest float bit patterns in a separate 64-bit key through draw capture,
PSO lookup/storage, prefetch and merge equality. Rasterizer slope keeps its float
bits. D24 integer bias uses nearest-integer conversion with halves away from
zero and the signed 32-bit API limits; NaN units map to zero. Disabled fill
has zero effective key. The recorded raw key keeps distinct guest values even
when integer API conversion yields the same bias.

Authored tests exercise twelve range/precision cases, exact key bits and cache
separation, five compiled mutants and six wiring omission controls. Windows
WARP executes four front/back checks under both windings and rejects zero
FACING. Portable production-decompiler, plain-HLSL and UBSan descriptor/key
controls pass on Linux. The checked Windows SDK suite passes 45 native tests;
its capacity and shader-owner models include the new state member. Full SDK
CI also exercises the two new test entry points. Original author native bridge
observations remain original-revision evidence. Corrected native-title visual
parity, performance, minimum 30 FPS and interpreter removal remain unverified.

## Early submission for pending CPU reads (#321)

The reusable correction is own-fork modular commit
`1e31a4b299b56a56adbd92aabdae914275ac3414` on
`codex/cpu-surface-early-submit`. It submits a recorded batch through the
existing nonpresenting capacity path when a queued regular read overlaps a
pending colour write. The draw-boundary and idle-pump hooks retain the existing
readback, fence and completion path.

Regression-first probes rejected recording-state access before renderer-owner
validation and GPU-state access before that validation. The correction checks
the atomic queue hint and renderer owner before recording state, then evaluates
the flush decision before initialized/draw-count fields. The overlap selector
uses the existing immutable environment cache.

The curated capacity path remains serialized by default. `RSX_DRAIN_OVERLAP=1`
retains pre-drain retirement and permits recording into the other upload parity
while the submitted batch executes. Subsequent retirement still checks actual
fence completion and device state. The toolkit already used overlapped capacity
drains, so its port preserves that policy. Its snapshot-enabled transport keeps
the snapshot and queued suffix behind their owned FIFO boundary in both early
service and flush selection. The shared checker conditionally exercises that
transport with fourteen mutants. The base byte-read port had twelve controls;
the native-deformation/PVS integration exercises all fourteen. Its regression
rejected a queued suffix driving submission past a snapshot before the same
barrier was applied to flush selection. The idle pump retains owned-boundary
snapshot handling before ordinary flush/service. The authored WARP snapshot
fixture includes the actual drain selector and environment-cache helper,
exercises serialized/overlapped modes, and rejects fourteen mutants.

Actual extracted producer/consumer controls cover overlap, adjacency, queue
tail/order, replay, foreign callers and empty batches. Four clients complete
256 real threaded requests. Retirement controls cover both frame indices,
serialized/overlapped modes and error paths. Full checked backend compilation,
Windows checked SDK tests, authored WARP snapshot tests and portable Linux
controls passed. Hosted SDK validation passed on Windows, Linux and macOS.
All seven modular workflows and all nine subsequent combined workflows passed
on the exact source, which is published on the existing own-fork `combined`
branch at `1e31a4b299b56a56adbd92aabdae914275ac3414`.

`run.py --cpu-surface-flush default|0|1` and
`--drain-overlap default|0|1` admit and record the switches after inherited
RSX diagnostics are cleared. Five actual-launcher tests cover defaults,
both explicit values and independent mixed settings. Author measurements remain
original-revision evidence. Corrected native visuals, matched performance,
minimum 30 FPS and interpreter removal remain unverified.

Measured result (2026-11-26), build `021a9dccf5bccc04`, race time 25 to 105 s
after the race clock start, screen-gated replay, three clean runs for each
setting. With `RSX_DRAIN_OVERLAP=1` the median frame is 79.2, 84.6 and 84.4 ms
and p95 is 121.5, 123.4 and 121.7 ms (runs `20261126T055713.613876Z`,
`20261126T060220.051643Z` and `20261126T060626.087707Z`). Without the switch the
same build gives a median of 91.0, 85.5 and 85.6 ms and p95 of 142.2, 130.2 and
132.5 ms. The median gain is within the run-to-run spread of about 5 ms. p95
improves by 10 to 18 ms. The backend default stays serialized. The frame-time
work sets the switch through `run.py --drain-overlap 1` and states it with each
result. `RSX_SUBMIT_DRAWS=256` on the same build gave one run with a median of
94.8 ms, p95 152.3 ms and a menu median of 162.7 ms against 134 to 152 ms. The
cap stays off.

## Prompt CPU surface reads (#319)

The reusable service was validated first on the existing
`robbe1912/ps3recomp` branch `codex/cpu-surface-prompt`, commit
`d5ce79edc73faf108bb21c168e4215df1b551358`, then integrated into `combined`.
It tracks recorded colour-target guest ranges and admits early CPU reads only
when every pending range is disjoint. Unknown extents and capacity overflow
retain the queued request. Submission clears the pending set. Copies and
completion signals execute outside the request lock, on the renderer owner.
The queue-head hint uses C11 atomic publication. Both the toolkit and this native-deformation integration preserve a snapshot
request and its queued suffix until the owned FIFO boundary.
The serial integration fixture rejects omitting that barrier.

The authored serial fixture checks adjacency, overlap, splice order/tail,
submission, replay, owner, disabled, overflow and unknown-height behaviour.
Seven compiled mutants, including the snapshot-barrier omission, must fail. The atomic declaration is checked
at compile time. Four real clients enqueue 256 requests while the renderer
services them, checking pending-write admission and exact completion.
Windows and Linux source fixtures pass. The toolkit snapshot GPU fixture
also passes on actual D3D12 WARP with thirteen source mutants rejected.
The toolkit CI fixture follow-ups through
`933e8e627ce802e29bd21c88c77e18575388c55c` repair retention metadata,
GPU draw-height and CPU harness dependencies while preserving their checks.

The launcher admits `--cpu-surface-prompt default|0|1` after clearing inherited
`RSX_` options and records the explicit selection. Three actual-launcher
fixture cases check default/off/on handling. Default uses backend policy,
which enables prompt service. Value 0 selects batch-end/idle service.

The author's three-pair timings and driving observations describe the
original revision stacked on original #318. Corrected-head native visual
parity, matched performance and minimum 30 FPS remain unverified.

## Prepared vertex declarations and indexed reuse (#318)

The shared vertex reader and two-way indexed strip/fan cache were validated
first in the existing `robbe1912/ps3recomp` fork on
`codex/vertex-prepared-declarations`, production commit
`7bd90b7aebd35bc92f95663b33680bf97d45cc7f` and compiler-selection follow-up
`aabf3afcb98707e088b37280a45d238a842b2a75`. Windows and Ubuntu modular jobs
pass before integration into `combined`. The curated vertex reader/header
are byte-identical to that implementation. The fork retains its older
scalar D3D12 caller while this backend uses its existing prepared caller.

Preparation decodes supported declarations once for up to eight active
arrays. Element address resolution and guest-byte reads remain live.
Full-width unknown attribute types retain the scalar decoder, and the
immutable `VP_NOFREQ` launch setting has worker-local cache state. The
callback-local 64-entry, two-way cache retains expanded vertex bytes only
within one indexed strip/fan upload.

Authored checks cover full-width unknown types, formats, frequency modes,
defaults, declaration changes, live memory/mapping changes and eight
simultaneous scalar/prepared callers. Six compiled mutants include the
historical type truncation and shared selector state. Actual extracted
indexed uploads preserve strip/fan bytes, restart, split/state changes and
bounded fetch counts. The old three-entry cache fails that count control.
Windows and Linux local tests pass. Author-provided three-pair performance
measurements describe the original revision. No new matched native timing,
minimum 30 FPS, graphics parity or interpreter-removal acceptance is claimed.

## D3D12 fragment-program bound (#317)

The fragment-program parser bound is 16 KiB throughout the D3D12 backend.
The equivalent five-consumer toolkit correction was validated first on
`robbe1912/ps3recomp` branch `codex/d3d12-fp-ucode-bound`, production commit
`ab885a8ac4eb689ac1b3f62a59b502c579ef33ff`, with the self-contained fixture
follow-up `8d66db96de044deb7502b1970e58d8388f8b46b6`. The final commit is
integrated into `combined`. Its Windows and Ubuntu program-bound jobs pass.
The combined texture-profile fixture at that checkpoint used an older lookup
model. Follow-up `933e8e627ce802e29bd21c88c77e18575388c55c` aligns its
retention metadata and fingerprint helpers and checks both retention modes.

PR #317 applies the same bound to this curated backend's snapshot storage,
copy and refresh, live hash, canonical prefetch, ordinary/native-depth HLSL
translation, `FP_PICK`, b1 constant collection and native-depth texture mask.
The 512-slot snapshot ring holds 8 MiB of program bytes. Its ownership and
constant-refresh rules are preserved, as is the 143-constant draw-record cap
and its explicit refusal. Metal's parser bound is outside this D3D12 change.

`scripts/check_rsx_fp_snap_cache.py` extracts the actual capacity definition
with the snapshot implementation. It exercises long snapshot/live identities,
a constant edit beyond 4 KiB, exact-bound and over-bound END, zero-tail reuse,
eight compiled mutants and nine consumer-bound omission controls.
`scripts/fixtures/rsx_fp_program_bound.c.in` selectively imports the authored
own-fork fixture for 4,112-byte/64-constant, 4,384-byte/64-constant and
16-KiB programs. It adapts the curated constant-payload output argument and
uses NOP padding at the maximum byte boundary to isolate that bound from the
separate HLSL-output capacity. Windows compiles all three generated shaders
with actual FXC `ps_5_0` at O3. The old 4-KiB bound fails the authored full-size
control. Fixtures contain no captured guest programs.

These checks establish parser, snapshot and host-shader compilation behavior.
The author's original-head mud-rendering and race observations remain their
reported evidence. Corrected-head native visual parity, matched performance,
gameplay and stable 30 FPS remain unverified.

## Prompt flip completion and latency state (#155)

The opt-in GCM completion, FIFO hold and latency diagnostics are reconciled
with current main directly on PR #316 following the maintainer's direction.
Both completion switches and `FLIP_LAT` remain off by default. The SPURS
publication wake-up selectively imports own-fork PR #4, combined merge
`367c7e87b269ee7ae347a646ca2186d51dfa47c6`. Its selector cache is worker-local.

A blocking state lock serializes wait generations, frame stamps, completion
publication and delivery claims. Each completion stores a generation-tagged
payload beside the notification bit, and resetting a wait invalidates older work. Status/frame flags use
C11 atomics for their other cross-thread accesses. Guest callbacks execute
after releasing the state lock. A returning or timed-out waiter can complete
only its captured generation. The Win32 completion event and timestamp
frequency initialize through `InitOnceExecuteOnce`.

Latency timestamps and aggregates use an independent blocking lock. Reporting
copies and resets one coherent window, then prints after unlocking. The
frame-clock diagnostic timestamp is sampled only when diagnostics are enabled.

The authored fixture compiles the actual GCM implementation on Windows and
POSIX, using reserved virtual memory with authored control/ring contents. It
covers four switch combinations, diagnostics off, FIFO holds, vblank bounds,
beat fallback, a real producer and blocked Win32 waiter, replacement waits,
128 cross-thread queued-generation replacements and concurrent diagnostic
reporting. Eighteen compiled mutants must fail on both hosts. Windows adds a
nineteenth control removing the publication doorbell. The queued-generation
regression fails on the original PR in take/both modes. No guest bytes or
generated guest code are included. Corrected native gameplay, visuals and
matched frame-time performance remain unverified.

## Texture mip chains (#97)

Curated change to `libs/video/rsx_d3d12_backend.c` and
`rsx_texture_fingerprint.h`. With `RSX_TEX_MIPS=1` (default 0) the VP texture
upload creates 2D and cube resources with the guest's mip levels, clamped by
`rsx_texture_mip_chain` to the halvings the dimensions allow. Each (face,
level) is decoded at its own layout into the placed footprint
`GetCopyableFootprints` assigns and copied to its own subresource; level 0
keeps the historical row pitch. The level count joins the cache key and slot
reuse check, and the retained identity widens to every uploaded level of each
face (`rsx_texture_source_view_extend`). `srv_write_ex` views every level of a
non-null resource, which is unchanged for single-level resources. Volumes stay
single-level. Lower levels of a linear chain are read packed at their own width,
as `rsx_texture_mip_chain` already describes; no hardware capture confirms that
rule. `check_rsx_texture_mips.py` covers offsets, per-level decode, identity and
selection with five mutants; the Windows GPU fixture adds a `mips-only` phase
(per-subresource readback, per-level Load, lower-level mutation) and passes the
volume `depth` argument `vp_upload_tex_slot_impl` gained in #307. No game input
or generated code is included.


Current-main integration preserves the verified texture lookup hint. Hint
acceptance, its diagnostic verification scan and the ordinary scan all compare
the normalized uploaded level count. `check_rsx_texture_profile.py` now checks
a stale single-level hint beside a chained slot and rejects independently
removing the level check from each path, under both retention modes and with
hints disabled. Authored integrated DX12 allocation/upload/readback checks also
pass on the RTX 3080 with zero validation messages. Guest linear-chain packing
and matched native visuals remain unverified.

## Padded job-module header identity (#300)

The reusable header decoder, selector and diagnostic limit in
`runtime/spu/spu_jobmod_identity.h` and its authored
`runtime/spu/tests/test_spu_jobmod_identity.c`, retained locally as
`scripts/fixtures/spu_jobmod_identity_threads.c.in`, come byte-identically from
own-fork modular `codex/spu-jobmod-header-identity`, commit
`a4e725d6f7eaa27fc5b2aff34fcb9bfae4712d38`, then fast-forwarded into `combined`.
The curated contiguous-load matcher retains its existing policy-module
integration and legacy all-byte fingerprint. Default-off
`SPU_JOBMOD_HEADER_FNV=1` also offers the header-declared image-minus-trailer
span when the link base matches, allowing padded loads to identify once.

The selector cache and sixteen-message diagnostic cap are worker-local.
Eight real simultaneous first callers verify distinct live cache/counter
storage; shared-state mutants fail. The curated authored staging fixture
retains eleven identity cases and four span/switch mutants, and compiles the
same worker fixture with both shared-state mutants on Windows and POSIX.
Native decoded-PCM parity and matched game performance remain unverified.
No guest payload or generated code is included.

## SPU EA alias page-cache publication (#155)

Selective integration from own-fork PR #5, modular commit
`db15251858f8f63e3ad579a77fcf4af259f112b2`, merged into `combined` as
`3a512ae05aa21ae6bcbd538694b09ecb94cb71e5`. Follow-up writer serialization
was authored on own-fork `codex/spu-alias-writer-serialization`, commit
`16fc783e311deb5e50ed8cc4b4275eba99e3fc86`, then fast-forwarded into `combined`.
`runtime/syscalls/spu_ea_alias.c` is byte-identical to that final revision.
Cached 4 KiB page answers use acquire/release publication. An atomic range
count publishes initialized, append-only records for mixed-page fallback.
An internal blocking mutex serializes allocator and mapper registration;
the curated mapper registers after releasing its allocator lock. Guest
address lookups retain the lock-free atomic page/scan path.

The own-fork authored fixture checks four concurrent readers, four concurrent
writers, 6,746,751 reference-equivalent fixups and nine compiled mutants.
Type assertions reject the original unsynchronized page/count declarations.
Disabling the writer lock fails an actual held-lock registration control.
Local MinGW, clang-cl and POSIX GCC checks and Ubuntu/Windows CI pass. The
existing memory-capacity and allocation-exhaustion contract passes locally.
Game performance remains unverified by this review. No guest bytes or
generated code are included.

## Fragment-program snapshot identity reuse (#155)

Curated change to `libs/video/rsx_d3d12_backend.c` and `rsx_fp_decompiler.c/.h`.
Each draw walked the same fragment program up to seven times: the snapshot
refresh hashed it, `vp_fp_snap_take` sized and hashed it again and cleared all
4 KiB of its slot, and `vp_get_fp_pso`, called once when compiling and once when
replaying the draw, hashed and sized it each time. `vp_fp_snap_take` now copies
the program once, hashes and sizes that copy in one walk
(`rsx_fp_structural_hash_sized`, same hash), takes no ring slot when the copy
does not verify, and clears only the tail a longer previous occupant left.
`vp_get_fp_pso` uses a verified snapshot's stored hash and size instead of
rehashing its bytes; a live read is still hashed. Hash values, PSO keys and
`rsx_fp_snapshot_check` are unchanged. `check_rsx_fp_snap_cache.py` exercises the
extracted production ring and PSO identity selection with authored bytecode and
four mutants. No game input or generated code is included.

## Read-once renderer switches (#155)

Curated change to `libs/video`: new `rsx_env_once.h`, used by
`rsx_d3d12_backend.c` and `cellGcmSys.c`. Diagnostic switches read on every
draw, bind, upload, present or FIFO pass called `getenv`, which walks the whole
environment block; a sampled native race put that walk (`strchr`) at 14.5% of
the renderer thread. `rsx_env_once(name)` returns a private copy of the value
at the first lookup, keyed by the name literal's address in a fixed lock-free
table that falls back to `getenv` when full. Sites already behind a one-time
guard, startup-only reads and the CPU surface files are unchanged. Every switch
keeps its meaning; a value changed after launch is no longer seen.
`check_rsx_env_once.py` tests the header (copies, first-lookup values,
overflow, concurrent first lookups, three mutants) and audits the hot-path
functions for raw reads. The triangle-capacity and VP-upload fixtures include
the header. No game input or generated code is included.

## Graphics review corrections (#271, #307)

Own-fork branch `codex/fix-hammer-graphics` pins the reviewed graphics runtime
and correction `57e64182`. The curated depth alias writer tracks colour clears
across RT/MRT bindings and respects colour-then-depth clear ordering. Actual
production-function controls cover masked draws, alias rejection after clears
and subsequent depth writes. The same branch tests independent cube/volume
flags for the volume integration. This feature-branch validation preserves the
canonical fork renderer's separate feature history.

## Spilled jump-table review correction (#259)

Own-fork modular `b8e3ba93` and canonical combined `eae442fd` preserve
one- and two-level spilled table bases while rejecting overlapping stack
writes and incompatible store/reload widths. The curated lifter uses the same
byte-range checks. Authored PowerPC vectors cover low-word, byte and partial
doubleword overwrites, incompatible widths and an adjacent write, alongside
the existing dispatch cases. No game input or generated guest code is included.

## Restored warm MFC engine lookup (issue 261)

This selective integration restores own-fork modular `codex/mfc-context-cache`
commit `087ab42c1d6442a16b75e12e7f04b8d97870554b` and its whitespace cleanup
`a516a99f`. Both were already integrated into the fork's single `combined`
branch for issue 141. The registry header and authored fixture are byte-identical
to that cleanup commit. This preserves the curated eight inline owners and
private overflow engines; it does not import the newer upstream registry layout.
Owner publication uses acquire/release operations. A thread cache remembers the
last context and engine; an acquire-read global generation rejects that pointer
after any release, including release by another host thread and address reuse.
Release retains the existing requirement that the affected SPU has stopped.
Channel, queue, tag, DMA, SIMD and observer behavior are otherwise unchanged.

The current native profile behind issue 261 binds repeated overflow-list lookup
to the busy async worker. Earlier issue 141 tested the cache, but the current
curated source lacked it; the history of that source-integration gap remains
unresolved. The suspended profile includes waits and perturbation and cannot
predict an exclusive CPU fraction or game speedup.

`check_spu_mfc_registry.py` executes the actual registry header with authored
engine payloads. Its 11 contracts cover concurrent claims, 32 retained owners,
private state, 32,000 warm lookups, cross-thread release/address reuse, unrelated
release and final cleanup. Disabling the cache preserves ownership but fails the
warm-lock contract with 24,000 locks; the actual previous curated registry fails
the same contract through `--historical-source`. No guest or original game data
is included. Native race and stable-30-FPS acceptance remain unproven. This
bounded restoration does not add newer stopped-thread range-cleanup behavior.

## Depth admission and attachment-compatible fallbacks (issue 245)

PR #252 ports the depth-use predicate and allocation diagnostics from own-fork
`04e10bfb492ce667d96d55d45f86446332542c62`. Its game adapter prepares a guest
depth surface only for explicit depth/stencil clears or enabled tests; a write
mask alone does not allocate a stale zeta address. Existing depth/stencil
contents and explicit clear decoding remain covered by authored pixel checks.

Review correction `62a2390df946de35b897c3a2d41bb53b73f6ef2d` on own-fork modular
branch `codex/issue-245-depth-fallback` supplies the exact
`rsx_d3d12_fallback.h` and authored depth fixture. It preserves the original
attached fallback PSOs and creates matching depthless variants, with both tests
disabled and DSV format UNKNOWN. The game selector uses the actual record's
depth slot when a guest fragment program is absent or compilation fails, while
successfully compiled guest pipelines retain precedence. Final backbuffer
restoration binds no stale depth descriptor. The fork's older shared-depth
renderer continues to select its attached variants; its sampler identity table
recognizes both variants of each fallback shader.

`check_rsx_depth_contract.py` compiles the actual game fallback descriptor and
selection functions with authored COM adapters, checks the dynamic guest depth
state (including UNKNOWN format when both tests are disabled), and rejects
attachment-blind selection. `check_rsx_depth_admission.py`
uses only authored shaders and pixels. WARP and hardware each pass 18 checks;
the eager-allocation control fails the capacity case, and the old depth-enabled
fallback control reports two real null-DSV validation errors. Dynamic pipelines
with both tests disabled and the original write mask also pass a null-DSV draw.
These checks do not establish a native race, an FPS improvement, or removal of
the genuine 128-surface live working-set limit. No game data is included.
## Restored renderer working-set ownership (issues 135 and 140)

PR #251 selectively restores own-fork commits `94d1c05f24033fee643f6a9e7a376d4676edfc0d`
(recorded PSO lifetime), `1c8e25d0aeaef2a8a4c39a55817b0427a0dc07a3`
(pinned texture metadata) and `3da8d801467054bea0578e40f165d74e33eb35a4`
(bounded pipeline metadata). The three helper headers and authored helper/GPU
fixtures match their fork sources. Public runners adapt paths and build commands.

All draw calls use one adapter that retains distinct pipelines until the next
checked GPU retirement. The maximum is one pipeline per record plus the optional
diagnostic triangle's pipeline. Retirement rejects device errors, incomplete
fences and the device-removal sentinel; it preserves references and reports
failure. Shutdown checks retirement before releasing any owned texture/upload
or pipeline working-set resource. Its production helper replaces the prior
release-before-check ordering. The leading frame drain performs one checked
retirement instead of adding another wait to the existing drain.

The portable source audit executes the actual draw/retirement and working-set
release adapters with authored COM objects, as well as the original fork
cache-eviction, bounded-growth and allocation-failure fixtures. Missing-reference,
fixed-capacity and late-retirement controls must fail the relevant assertions.
When the PR #251 object is available locally, its actual historical shutdown
prefix is also checked for premature texture release. Windows CI executes real
evicted pipelines on WARP; local hardware coverage uses the same authored draw.
These controls do not establish native race completion or an FPS improvement.

## Exact-byte fragment snapshot reuse (issue 213)

The generic `rsx_fp_snapshot.h` decision helper originates on own-fork modular
`b6b8c348f13b07e32575c69e34c7923cc70d1c02` and combined
`b9a4c5499267e60b92eebce084dee6e8b8722a00`. Focused Windows/Linux controls passed
on both [modular CI](https://github.com/robbe1912/ps3recomp/actions/runs/39958447051)
and [combined CI](https://github.com/robbe1912/ps3recomp/actions/runs/39958450484).
No upstream PR or title-specific rule is involved.

The native DX12 recorder compares the complete admitted snapshot bytes first.
Identical bytes retain the bound snapshot without decoding its structure again;
changed inline constants refresh it, while structurally recycled or malformed
live code retains the originally bound bytes. The existing snapshot ring,
address resolution and recording/replay lifetimes remain unchanged. Invalid
host snapshot metadata reports `FP_SNAPSHOT_ERROR` and aborts visibly.

The actual production helper and original decision agree on authored programs,
every-byte mutations, inline constants, structural changes, malformed live code
and program extents. Separately compiled historical eager-hash, blind-reuse and
refresh-recycled mutants must fail their specific behavioral/work assertions.
Both consumer CI platforms run these controls using their actual FP parser.

Five alternating checked-O2/Ob2/DebugCRT helper pairs, one million calls each,
measured identical 4096-byte authored snapshots at median 1884.164 ns before
(range 1878.084-1890.281) versus 92.9998 ns after (92.1099-94.2805). Verified
checksums and real function calls remain inside timing; count instrumentation
is absent. Structural decoding is replaced by exact byte comparison. The
4096-byte constant-edit paths overlap in timing; the 32-byte edit path instead
costs about 0.8 ns more. Private commands/source hashes/CPU times/results reside
under the fork's `build/fp-snapshot-tests`; the first short-window trial is
preserved separately. These are isolated helper measurements, not draw/frame
cost or gameplay FPS.

The archived issue209 renderer has three recovered
`structural_hash -> vp_fp_snap_for -> indexed draw` observations among 57 saved
stacks. This selected point evidence motivates the change without establishing
exclusive cost.

Native integration was checked in owned run `20261023T131716.848930Z`,
PID 15456, using original assets and the existing screen-gated PAD_FILE PLAY
route, with one observed Sony-caption skip. Original menu frame 11 and race
frame 73 (bike/opponents/HUD) were visually observed; geometry/shadow defects
remain. EXE `37e3483ca368443cbc61e1abc6a7354eea9587605a6e959dfd6fc22c767488df`,
PDB `17a3c4d0f3d139e5551e2520ab851e2c3b8d03dc5fee85680189827615b525b4`.
The five-step checked-O2/DebugCRT build restored configuration and preserved
all previous binaries. The controller exited 0 after an explicit owned stop
at 315.750 seconds; native return 1 is guard termination, not a natural-success
exit. The protected private packet has 4,461 files / 2,581,036,045 bytes;
rotation kept the latest five runs.

The unsuspended CPU window has 43 samples over 44.3471711 seconds. Process
median: 5.3905 logical CPU equivalents; `spu_async`: 39.0625 CPU seconds,
`frame_clock`: 33.21875, five main policy workers: 20.90625-22.25 each.
Thirty GPU 3D samples have median 23.0141%, maximum 30.4600%, no collector
error. Common-thread counters omit transient lifetimes, and utilization is
not causal frame-cost attribution. Fully contained main waits: 3,740 visibility
waits / 11.4229636 seconds (two crossing waits excluded), 440 vehicle waits /
4.9211536 seconds. The 110 two-byte CPU-surface reads total 5.8773668 seconds,
including 4.3211376 queued and 1.4712387 prior-fence seconds. These intervals
include scheduling/cooperation/synchronization, not exclusive CPU/GPU cost.

Separate later diagnostics have 301 cycles, one recorded suspend failure,
maximum 12.727 ms pause, 396 register-bound resident observations and 59
unfinished-wait register correlations. Archived PE-unwind replay recovered
305 partial walks with exact loaded PDB/CodeView identity; missing memory,
stopped walks and current-only DLL qualification remain explicit. Full stderr
scan found no error/fatal/failed/unhandled/unexpected/assert/overflow findings;
assertions and DX12 validation remained enabled. Native world retained 21
visible original fallbacks. Source/identity-bound analyses and hashes remain
private under `temp/issue213-fp-snapshot-equality/analysis`.

This is one unmatched native correctness run, not a controlled game speedup,
displayed-FPS result or stable 30 FPS proof. No frame-time or FPS gain follows
from the isolated helper result. #26/#27/#137 and the larger typed native game
rewrite remain open.

## Bounded policy admission integration (issue 209)

The previous joined-round consumer fails an authored actual-runtime test:
a blocked policy prevents an independent runnable producer from being admitted.
The selective port uses own-fork modular `codex/issue-209-native-admission-contracts`
at `bddee4c078cb55022545655a9493363f9b238bcc`, integrated into `combined` at
`09c97cc29eba90bbb12321f18082f75ac4ae8a0a`.
[Focused fork CI](https://github.com/robbe1912/ps3recomp/actions/runs/39941863558)
passes the actual scheduler and negative controls on Windows, Linux and macOS.
Fork master remains separate from this curated integration.

Native-build include follow-up `cc0bf49780e39f15588526e6569d71c0c5ebc8d7`
(modular) / `754dd6cfb138b7aff0b9bbce5c191f43ff0e503e` (combined)
resolves the naming header relative to its production module. It requires no
additional native consumer include path. [Follow-up fork CI](https://github.com/robbe1912/ps3recomp/actions/runs/39945465094)
passes on Windows, Linux and macOS; [consumer CI](https://github.com/robbe1912/motorstorm-mv-recomp/actions/runs/39945545271)
passes the actual scheduler/counter controls on Linux and Windows.

One coordinator admits work fairly across one to six persistent owned workers
per instance, with stable physical lanes and bounded contention. Only an actual
policy return releases admission. Guest execution and the existing periodic
publication delay occur outside scheduler locks. Ready counts remain policy-owned
requested demand; admission changes contention without consuming that demand.
This agrees with the public RPCS3 SPURS scheduler's requested-lane model
(`cellSpursSpu.cpp`, inspected blob `4be245810ffd118d7478b36cd8fd849ebc9390b6`),
without importing its implementation.

Per-instance resident-context references protect full workload incarnations.
BUSY teardown leaves live state unchanged; quiescent removal and instance
finalization retire contexts after owned joins. Exclusivity is unconditional;
the historical diagnostic switches that disabled context claim/run locking
are removed. Counter resets precede admission, including rejected runs.

The consumer's LF-normalized 25,399-byte execution region remains identical: FP/SIMD,
MFC/IRQ, boundary and native-leaf handling, ABI, budget and diagnostics stay in
place. Eighty-eight other function bodies, including taskset creation and
unrelated SDK implementations, remain identical. This is a selective scheduler
and ownership port, not wholesale replacement of the toolkit or game workloads.

`python scripts/check_spurs_scheduler.py --mutants` executes the real consumer
scheduler/policy/coherency code with authored modules. It covers producer
progress, capacity/contention, fairness, priorities, independent instances,
LS/TLS ownership, BUSY immutability, actual stop classification and retirement.
Three separately compiled negative controls must fail their intended behavior:
serialized admission, host consumption of demand, and stale rejected-run state.
`python scripts/check_spurs_policy_counters.py --mutants` retains actual
concurrent exit/poll/DMA checks in both intercept modes and checks every sole
productive lane and all-idle case with the persistent workers. Its three
historical controls still require the specific behavioral failures.
Windows and Linux CI retain source-only command/hash/diagnostic logs for five days.

Checked-O2 Windows DX12 run `20261023T114208.076688Z` uses EXE
`0ffcfaaaa0c4ae7ae69d4df46feb54492ef1ae55d430469627626da2c0d3acb2` and PDB
`4e88d028fd683b48e17ecb05e7d7a436a0a11ba02d603c322dc3a615c1fcbd57`.
Saved native frames 11 and 81 show the original main menu and race through the
existing screen-gated normal PLAY route. No desktop input was used. The owned
controller stopped explicitly after 315.922 seconds; native return 1 is guard
termination, not a natural successful process exit. Five rotating runs remain;
the source/hash-bound evidence packet is protected separately.

Before suspending diagnostics, 43 samples cover 44.6459943 seconds. Process CPU
is a median 5.0 logical CPUs; GPU 3D is a median 10.3537% across 30 samples.
Five named workers on the main instance each use 18.16-20.17 CPU seconds;
`spu_async` uses 39.015625 and native renderer thread `frame_clock` 33.3125.
Main-thread fully contained vehicle waits total 4.4079405 seconds; visibility
waits total 12.8062919. Ninety-five synchronous two-byte surface requests total
3.110211 seconds, including 2.3046809 queued and 0.7436323 prior-fence seconds.
These are wall intervals including scheduling and overlapping work, not exclusive
CPU/GPU costs. CPU read-transfer growth is 262,144 bytes; cached/non-disk I/O
prevents a preloading claim. This is an optimized Debug configuration with the
debug CRT, assertions and DX12 validation retained, not a Release baseline.

Subsequent separate diagnostics cover 284 cycles in 45.0544 seconds, with no
suspension errors and maximum pause 27.330 ms. Exact new-PDB schemas replace the
obsolete flat resident table; sequential worker/resident/register/original-code
checks yield 443 executing-context associations and 92 selected-record
correlations within unfinished waits. Offline raw-record validation additionally
checks every busy worker's native entry against its resident entry. The next
observer includes that check directly. Stable rereads cannot exclude ABA.
The existing checks and an additional diagnostic scan find no fatal/assert,
failed/unhandled or DX12-error reports; original fallback paths remain visible.

This accepts the bounded scheduler integration. Rendering defects (#137),
controlled performance comparison (#26), stable 30 FPS (#27) and the larger typed
native rewrite remain incomplete. These unmatched scene windows and diagnostic
point IPs do not establish a speedup, displayed FPS or exclusive frame cost.

## Concurrent policy counter isolation (issue 202)

The curated joined-lane consumer still used shared `g_spurs_pm_exited`,
`g_spurs_pm_polls` and `g_wws_batch_gets` state. An authored two-thread reproduction
using its actual policy runner and kernel intercepts failed: a second lane's
kernel exit made the first lane's unexpected stop return success. This is a
behavioral race, not merely inaccurate telemetry.

The existing own-fork TLS correction is selectively ported with its shared
declaration header from modular `codex/issue-202-policy-counter-declarations`
at `8b17ab7`, integrated into `combined` at `7e6bf70`. The fork's actual Windows
scheduler fixture and compiled serialized-admission control pass, as does
[combined CI 39934434638](https://github.com/robbe1912/ps3recomp/actions/runs/39934434638).
The game retains its joined-round scheduling: each worker records whether it
polled; the coordinator combines those results after owned joins for the existing
idle/burst decisions. Reading coordinator TLS alone would lose productive work
from other lanes. Counters clear before admission so rejected runs cannot report
previous productivity. Thread creation/join/close failures remain visible fatal
failures; no work is synthesized.

`python scripts/check_spurs_policy_counters.py --mutants` compiles the actual
consumer runner, scheduler round, channels, interpreter, MFC, coherency and drain
paths with assertions enabled. It tests compiled and interpreted kernel-service
intercepts, actual command GETs, independent stop/exit/poll/DMA state, all one-to-six
lane rounds with each lane separately productive, idle rounds and rejected-run
reset. Compiled mutants restoring shared counters, dropping worker productivity
or delaying admission reset must fail their specific behavioral assertion in
both intercept modes; compilation failures, unrelated crashes and timeouts are
not accepted. Exact commands, source hashes and complete diagnostics remain in
ignored `build/self-tests/spurs-policy-counters`. The same fixture passes against
the private consumer with its separate SIMD scope implementation linked, retaining
the original boundary/MFC safeguards and its unrelated source edits.

The Linux fixture uses the declared GNU pthread naming API and exact diagnostic
integer signatures. Its included production units receive explicit prototypes;
no compiler errors are disabled. The diagnostic implementation's self-contained
`<stdint.h>` include is selectively retained from own-fork `d0ac0d4`.
The curated watch hook uses the fork's existing `ppu_memory.h` declaration;
a conflicting redundant declaration of its 64-bit argument is removed.
CI retains only source-fixture logs and command/hash JSON for five days,
including failed builds; executable or game inputs are not uploaded.

This removes a prerequisite race for selective scheduling work. It does not
change workload admission/order, interpreter policy or tuning, replace a game
operation, or demonstrate an FPS gain. Native correctness and frame-time evidence
remain required; [issue 202](https://github.com/robbe1912/motorstorm-mv-recomp/issues/202)
tracks this correction, [155](https://github.com/robbe1912/motorstorm-mv-recomp/issues/155)
tracks producer attribution and [27](https://github.com/robbe1912/motorstorm-mv-recomp/issues/27)
tracks stable 30 FPS.

## Native Windows scheduler validation (issue 206)

Issue [206](https://github.com/robbe1912/motorstorm-mv-recomp/issues/206)
validates the fork's existing bounded persistent-worker scheduler before a
selective game port. Own-fork modular branch
`codex/issue-206-windows-spurs-tests` at `87a8133` contains implementation
`ec73ca6` and the registered-workflow integration; `combined` integrates it at
`bd4c149`. Fork `master` and upstream `master` were verified identical at
`a6d76c8`. This does not synchronize the divergent combined runtime wholesale.

The authored regression compiles the actual scheduler, policy runner, channels
and coherency code on Windows with assertions enabled. Owned thread handles
are joined and closed, and waits use elapsed deadlines. Out-of-scope taskset
and job-chain linkage traps abort if called. The tests retain producer/consumer
progress, bounded contention, stable physical slots, fair admission, BUSY
immutability, teardown/reinitialization, independent-instance/local-store
ownership and concurrent stop/exit checks. A compiled coordinator mutant with
only one admission slot must fail the producer-progress assertion; an unrelated
crash, compile failure or successful platform skip cannot satisfy CI.

The local Windows fixture and negative control pass. Hosted provenance is
[modular run 39932786504](https://github.com/robbe1912/ps3recomp/actions/runs/39932786504)
and [combined run 39932752929](https://github.com/robbe1912/ps3recomp/actions/runs/39932752929).
All six Windows/Linux/macOS jobs passed the native-leaf and scheduler
regressions, including required actual-execution markers. Logs and exact compile commands are
retained as five-day source-only artifacts. No original game input is used.

The fork's full Windows, Linux, Linux/Vulkan and macOS workflows are manually
disabled while Windows DX12 performance is the priority; the broad Windows
suite also builds the parked Vulkan backend. Focused DX12/SPU workflows remain
enabled, including the small scheduler portability matrix. These are reversible
repository settings, not changes to upstream or fork `master`. There are no
scheduled workflows in the inspected combined configuration. This validation
does not port the scheduler into the game or establish native compatibility,
a frame-time gain or stable 30 FPS. A selective port must preserve the private
boundary observer, SIMD scopes, MFC ownership and lifecycle safeguards;
[issue 202](https://github.com/robbe1912/motorstorm-mv-recomp/issues/202)
separately owns counter isolation and aggregation.

Issue [196](https://github.com/robbe1912/motorstorm-mv-recomp/issues/196)
adds an explicit native-leaf registration seam, developed on own-fork modular
branch `codex/spu-native-leaf-dispatch` through `d996c59` and integrated into
fork `combined` at `2a37eda`. The atomic head passed Windows, Linux and macOS
focused checks; the combined tree is identical and passed the local suite.
Registrations are copied before interpretation and then frozen. Guards must
prove private ownership and unchanged code/data, decline without effects, and
provide an exact instruction count and real continuation. No game identity,
automatic compiled handoff or interpreter-disable switch is added.

The curated port is selective: it preserves existing interrupt delivery,
forced-policy interpretation, rejoin behavior, statistics, and the legacy
global ceiling that counts an attempted step before decoding. The new optional
local ceiling counts decoded instructions; native plans must fit both limits.
Unregistered, rejected, traced, watched, interrupted and partial-budget work
continues through the retained interpreter. Callback code has process lifetime;
preparation is read-only/thread-safe, execution stays on its owner thread, and
invalid plans or continuations fail visibly. See
[`spu_native_leaf.h`](../vendor/ps3recomp/runtime/spu/spu_native_leaf.h).

`python scripts/check_native_leaf_dispatch.py` compiles the actual interpreter
and interrupt runtime against authored programs. It checks complete context,
FP/TLS, real interrupt delivery, changed code, nesting, four workers, stops and
intersecting budget limits; six unsafe dispatch/environment mutants and a faulty TLS
callback are rejected. A separately compiled, hash-pinned pre-port interpreter
matches 56 full-state/telemetry records byte-for-byte after normalizing only
the LS allocation pointer. These cover four FP modes, seven legacy ceilings,
and normal/interrupt paths. This establishes runtime compatibility for those
cases, not a game performance improvement. Application registration and checked
normal-PLAY shadow/native validation are recorded in [Native game operations](NATIVE_GAME.md);
stable 30 FPS remains unachieved. The private selective integration preserves
its boundary observer and SIMD scopes instead of replacing that runtime.


Issue [201](https://github.com/robbe1912/motorstorm-mv-recomp/issues/201) removes native-leaf diagnostic-option scans from the hot path. Own-fork modular `codex/spu-leaf-startup-options` at `a42bb551` passed focused Windows/Linux/macOS checks and was integrated into `combined` at `3dc12531`; the combined focused matrix and local suite passed. Seven option presences are captured once under the registration lock before release-publishing the frozen registry. Empty strings and `"0"` still mean present. Later environment changes do not reconfigure startup diagnostics; dynamic context, interrupt, DMA and watch checks remain live. A direct pre-freeze call-trace dump retains its old behavior without freezing registration. The actual-interpreter test counts real environment reads, exercises racing first callers, accepted/rejected warm paths and unchanged startup tracing after environment changes, and rejects a restored hot lookup. The hash-pinned original-runtime comparison still passes. The application separately caches startup policy-interpretation presence. Selective private integration preserves its boundary observer and SIMD scopes; no game identity is added to the toolkit.

Issue [170](https://github.com/robbe1912/motorstorm-mv-recomp/issues/170)
adds opt-in DX12 texture-slot phase attribution from own-fork modular commit
`f896596`, integrated into fork `combined` at `412278d`. Set both
`PERF=1` and `RSX_TEXTURE_PROFILE=1` to emit one aggregate record every
20 render batches. Default-off calls do not sample a profiling clock.
The counters distinguish current-frame hits, prior-frame validation, stale
entries, misses and failures; setup, lookup, checksum and remainder wall
times are disjoint. Remainder includes decode/upload and other call work,
not GPU execution time. Clock failures are reported explicitly. This changes
diagnostics only: cache identity, invalidation, upload and error behavior
remain as before. Authored fixtures compile the production lookup/checksum
bodies and profiling helpers on Windows/Linux. Checked diagnostic EXE
`ffe878f6...ebba0f` completed muted DX12 run `20261021T020352.573739Z`
through the existing gated PLAY route. Original menu frame 11 and live race
frame 77 were visually inspected; rendering defects remain. The owned stop
was explicit after 295.563 s. In the 44.566 s sampled gameplay window,
12 texture records had zero failures/clock errors: 99.073% current-frame
hits, 70.186 mean examined slots, and wall-phase shares 1.569% setup,
3.755% lookup, 1.308% checksum, 93.367% remainder. The remainder includes
conversion/upload and other work; these counters do not isolate allocation.
Thirty valid GPU 3D samples had 9.713% median/24.700% maximum activity;
process CPU had 5.412 median logical-CPU equivalents. Startup-log identities
and stable CPU counters identify busy SPU/SPURS and frame-clock workers;
the latter also drains/renders RSX work. This favors CPU-side investigation
over a GPU-load explanation, without proving the limiting dependency.
The private name-query consumer discarded positive-success HRESULT names;
startup logs, not that consumer, supply the reported labels. Raw samples,
identities and selected original captures are preserved outside run retention.
No controlled speedup or stable-30/displayed-FPS acceptance is claimed.

Source: [sp00nznet/ps3recomp](https://github.com/sp00nznet/ps3recomp), snapshot base `268336af3a9f736835181ec09a7d88f695795e06` plus preserved local dirty runtime/lifter fixes. This is not a claim that local changes were accepted upstream. The full old checkout/history and migration hashes remain private.

Retain vendor/LICENSE and per-component notices. Root MIT preserves Ned Heller/sp00nznet credit. Standalone ATRAC source in third_party/at3_standalone remains LGPL2.1 with COPYING.LGPLv2.1; stb_truetype has its own MIT/public-domain notice; shared FFmpeg is external and its license obligations apply. Algorithmic AES/SHA/CRC/JPEG/ATRAC tables are implementation data, not game textures or firmware images. Behavioral RPCS3 reference does not authorize copying GPL implementation.

The NID hash suffix, import IDs, syscall constants and diagnostic addresses are interoperability/research metadata. They are not the separately removed decryption keys or captured instruction fixtures. Automated signatures supplement manual provenance review; they do not certify rights to every future contribution.

The public snapshot excludes nested Git/history, firmware/resource binaries, captured programs, generated lifts, unreviewed instruction fixtures and bundled platform keys. Tests are disabled with an explicit error if requested; see [setup](BUILDING.md). Runtime diagnostic target identifiers are research metadata, not game payloads.

Historical upstream reference documents and the hardcoded private PRX helper remain in a private archive rather than duplicated as current project instructions. The original source licenses, CONTRIBUTING and CONTRIBUTORS remain public.

Public vendor tools are limited to 14 generation/extraction dependencies, enforced by `VENDOR_TOOLS` in the staged-source auditor. Other research/port helpers, baselines, diagnostic output and generic templates remain in the same private reference archive. They are not required by the documented build/generation workflow. Any reused helper must receive a separate provenance review before publication.

Clean upstream was refreshed to `a2c20108af45174dbb7d3e2f87f6acaaef09c6b4`
(v0.14.0, PR246) on 2026-10-14. The earlier `5244db9`/v0.13 survey is historical.
Reuse selectively, preserving curated fixes, component licenses and attribution.

[PR230](https://github.com/sp00nznet/ps3recomp/pull/230),
codex/d3d12-fp-source-capacity, commit `75a32692a6a4cb8f5a9217b78a0ab047c521d6c9`,
is now merged (merge `89f9a32`, 2026-10-13). Its authored 4096-byte/256-instruction
shader expands to 57382 HLSL bytes; original capacity regression 36 pass/3 fail
became 39/0, FXC ps_5_0/O3 passed, Release runtime built and CTest passed 5/5.
These are the original qualified checks, not native game acceptance. The local
analogous fix is in graphics evidence; no game payloads were published.

PR213 overlaps signal/event/context work; do not duplicate it. Private upstream
research artifacts remain in a private archive. Earlier candidate/status lists
are historical; inspect current source and PR state before a trial.

## Combined fork testing

The off-main policy workload-argument trial selectively ports own-fork atomic
`680f097`. Its observed descriptor-write difference and black-background native
regression are recorded in [SPURS evidence](research/SPURS.md#policy-workload-argument-trial-2026-10-14-issue-8).
This trial has not been promoted to the native main branch.

The owner authorized a continuous integration branch in our own fork while
retaining atomic implementation branches for later upstream proposals.
[`combined`](https://github.com/robbe1912/ps3recomp/tree/combined) merges the
existing fix chain through `8e40617`, fragment capacity/window changes, and
upstream v0.14.0 at `8b244cf`. Its
[commit map and validation boundaries](https://github.com/robbe1912/ps3recomp/blob/combined/docs/COMBINED.md)
are canonical for that fork; unfinished observer and force-updated pointer-audit
branches were excluded. No new upstream PR was opened.

Windows Release runtime build and seven CTest tests pass locally. All 24 fork
Python test commands exit successfully, with the POSIX interpreter fixture
explicitly skipped on Windows. Separate authored production-source checks pass
restart, vertex fetch, AA layout, source-2 absolute and WARP clipping. The new
source-2 regression (`27559e1`) fails with the old behavior and passes with the
fix. Its header comes from the same tree as its seven-argument API; a previous
cross-tree eight-argument test result was invalid.

Integration commits enable `combined` pushes in all four workflows, link the
read-coherence module in standalone fiber/codec and direct CI fixtures, and
remove the guest-field runner's assumption that `MV_CLANG` is always set.
Hosted CI caught those dependency/environment failures. All four workflows
(Windows, Linux, Linux Vulkan and macOS) now pass at fork head
`71617d687335c3c004f1fe37f27c419bddfb557b`. These are reusable build/test fixes.

This merge was not overlaid onto MotorStorm and no native game run used it.
The basic private overflow MFC/reservation-holder mechanisms described by
newer PR290 already exist in the curated source; that source comparison does
not establish the cause of the current PVS wait. Scheduler PR291 remains
untried. Original menu assets, the missing bike, normal PLAY and sustained
performance still require native proof under their existing issues.

## Boundary-history diagnostic trial

Generic opt-in interpreter boundary capture was developed and tested on own-fork
`codex/spu-boundary-history`, commits `e9954e3` and `c619594`. Its source, reader,
fixtures and configuration guide remain in that separate diagnostic branch,
not the combined correctness baseline. The temporary curated overlay was only
the shared header and two interpreter insertions; both were removed after the
native probe and the supported noninstrumented build passed. Captured GPR/LS
payloads stay private. [Native evidence and limits](research/SPURS.md#filtered-boundary-history-2026-10-14-issue-8)
record the bounded ordered witness, overwritten history, strict archived-image
admission and remaining PVS wait. No upstream PR or native acceptance is claimed.

## Fork-first workflow

Before publishing a toolkit topic branch, run the affected checks and their
adjacent consumers. SPU runtime changes can affect isolated interpreter
fixtures on Windows and Linux. Surface submission changes can affect the
actual D3D12 snapshot fixture on WARP. Send a combined candidate to a
validation branch and wait for the SDK test steps on Windows, Linux and
macOS and the focused workflows on that exact commit before updating
`combined`.

Packed XY16F render-target sampling is authored on own-fork atomic branch
`codex/rsx-xy16-rtt-view`. The new `rsx_texture_alias.h` helper and its D3D
float-readback fixture are identical in the curated integration; the older
fork backend has a selective adapter for its four-unit draw record and cache.
Curated integration uses its current 16-unit records and complete negative
cache identity. Seven authored cases fail unpatched and pass on WARP/hardware;
Windows runtime and supported native builds pass. The first muted native view
improves hill ghosting but retains terrain stipple and no bike. See
[graphics evidence](research/GRAPHICS_AUDIO.md#packed-render-target-sampling-and-residual-stipple-2026-10-14-issue-94).
This is fork-only; no external PR was opened. Local checkouts push to remote `fork`; `origin` push stays deliberately disabled.

Productive interrupt-return regression: own-fork `codex/spu-iret-progress`,
commit `719ea0d`, is included in combined `20b1384`. The fork already lacks the
curated IRET idle heuristic. The curated overlay removes only that heuristic;
equal continuation PCs cannot establish idleness across productive execution.
The actual-interpreter authored fixture fails old curated code and passes both
corrected curated code and fork. It does not test complete IRQ restoration.
[Native evidence](research/SPURS.md#productive-iret-incorrectly-classified-as-idle-2026-10-14-issue-8)
does not establish bike/race acceptance. No external PR was opened.

Task lifecycle diagnostics are authored first on own fork branch
`codex/task-lifecycle-trace`, commit
[`dbe0b4b`](https://github.com/robbe1912/ps3recomp/commit/dbe0b4b).
Only the shared opt-in trace header and corresponding call sites are overlaid.
The fork baseline and curated snapshot have different cleanup implementations;
this overlay preserves each tree's existing behavior. This is a diagnostic
trial, not a task-retirement correction or native race proof. No external PR
was opened.

Guest taskset layout adopts Kurtisone's merged upstream
[PR240](https://github.com/sp00nznet/ps3recomp/pull/240), head
`50c4b361527d219ef3c969d303c8d985c87ad05a`, cherry-picked first to our fork
as [`3ed7f07`](https://github.com/robbe1912/ps3recomp/commit/3ed7f07).
The curated overlay deletes only three native-field stores in CreateTask,
DestroyTaskset and ShutdownTaskset. Their offsets 4/0/8 overlap the guest
RUNNING bitset. All other behavior remains at the curated revision.
Own-fork fixture [`34acdab`](https://github.com/robbe1912/ps3recomp/commit/34acdab)
is authored source, independent of game inputs. The public checker compiles
complete affected API definitions and the real guest-bitset builder; dispatch
and image sizing are stubbed. All three old stores fail the fixture in both
trees; the selected correction passes. This protects guest fields, without
implementing genuine exit retirement or proving native race entry. See
[native limits](research/HAVOK_REFERENCE.md#guest-taskset-layout-correction-2026-10-13).

Keep new ps3recomp work on branches in [our fork](https://github.com/robbe1912/ps3recomp). Upstream branches and open PRs may also be cherry-picked into that fork for local trials. Inspect each diff, preserve attribution, record the exact commit and validate the relevant generic regression and native behavior before adopting it in this project's vendor snapshot. A trial is not an accepted fix; keep unrelated changes separate so they can be selected or reverted independently.

For upstream submission, prepare a small reviewable cherry-pick of the validated fix and ask the user before opening the PR. Existing upstream PRs are context, not authorization to open or reopen one. PR233 remains closed. Keep proprietary inputs and captures private throughout this workflow.

Memory-capacity trial: selected13-line runtime change from our fork commit
`dcd6f48e881d2d44190f19ed4d63a3319b629a72`, branch
[codex/memory-pool-capacity](https://github.com/robbe1912/ps3recomp/tree/codex/memory-pool-capacity).
It enlarges virtual placement space without raising the213MiB physical budget
and resolves aliases by registration above the old arena end. The local
collision-guard dependency was already present; unrelated upstream ABI and
fallback changes were excluded. The synthetic fixture is authored source,
derived from that fork's test, and exercises the real VM/syscall component.
`python scripts/check_memory_capacity.py` records source/binary hashes and
red/green results without game inputs. Windows and Linux CI pass. The native
trial passes the same-resource allocation boundary with a real nonzero buffer;
race/menu acceptance remains unproved. See [executed evidence](research/HAVOK_REFERENCE.md#executed-guest-malloc-failure-2026-10-11).
Inherited bump reclamation, alias registration lifecycle/32-entry capacity
and commit-failure accounting limits remain; this trial does not claim to
correct those contracts. No external PR was opened.

No releases/binaries/dependencies are redistributed by the initial source commit. A separate distribution needs its own complete component/license audit.
## Indexed strip restart adoption

Our fork commit `7db6730` implements the two NV4097 restart-state methods and
incremental D3D12 indexed strip/fan assembly. Only those changes and its small
game-free assembler header are adopted here; the rest of the upstream backend
is not replaced. Disabled restart and an oversized sentinel for 16-bit indices
retain ordinary-index behavior, matching the existing generic dispatcher.
Strip winding and fan centers reset at cuts; assembly continues across draw
packets in the same BEGIN epoch.

`python scripts/check_rsx_restart.py` compiles the actual upload function with
synthetic index/vertex adapters. The old function fails: 15 references and three
sentinel fetches where the authored case requires six references and no sentinel
fetch. The candidate passes cuts, packet continuation, disabled/width rules,
fan assembly and winding. This does not test GPU pixels or all primitive modes.
Native evidence and the unchanged malformed-menu verdict are recorded in
[graphics research](research/GRAPHICS_AUDIO.md). No external PR was opened.

## Packed vertex fetch adoption

The legacy shared fetch now decodes format 6 as big-endian signed 11/11/10-bit
XYZ with W=1, matching the existing compact/live-draw decode paths. The change
is authored first on our fork commit `0b85442`, branch `codex/packed-vertex-fetch`; unrelated
vertex formats and callers are preserved. `python scripts/check_rsx_vertex.py`
compiles the production component with game-free memory/location adapters and
covers size-one packed input, signed fields, endian order, stride, MAIN/LOCAL,
frequency, disabled defaults and ordinary-float control. Native graphics
remain malformed after this correction. No external PR was opened.

## Fragment third-source absolute modifier

The curated fragment decompiler adopts own-fork commit `0d03c8b` from
`codex/fp-source2-absolute`: source 2 uses its own absolute-value flag at bit 18
of DWORD3. Passing zero to its decoder silently dropped that modifier.
`scripts/check_rsx_fp_source.py` compiles the real decompiler with authored MAD
instructions and checks absolute value, negation after absolute value, and an
unmodified operand. The preserved baseline fails; the candidate passes.
Both Windows and Linux CI run this contract. No external PR was opened.
The native menu remains malformed; this is a repaired instruction contract.

### Upstream recheck â€” October 12, 2026

Rechecked all 230 upstream PRs and 14 issues, including open and closed entries.
Upstream master remains `5244db92669b54831c6d3ebb7a96d58c4dbfa6df`
(October 7). No matching MotorStorm menu fix or native acceptance proof was found.
The relevant current proposals remain open:

| Reference | Applicable seam and present limitation |
| --- | --- |
| [PR 238](https://github.com/sp00nznet/ps3recomp/pull/238) | MAIN offsets use the IO table before a VRAM heuristic. Our resolver still has the old fallback. The selected ticket program and textures have verified LOCAL identity, so this does not explain their measured zero RGB; it remains a candidate for other assets. |
| [PR 215](https://github.com/sp00nznet/ps3recomp/pull/215) | FFmpeg H.264/MPEG-2 decoding proposal; relevant to genuine video, without MotorStorm playback proof. |
| [PR 240](https://github.com/sp00nznet/ps3recomp/pull/240) / [PR 242](https://github.com/sp00nznet/ps3recomp/pull/242) | Guest taskset corruption and committed-signal wake fixes. Reported Twisted Metal results justify separate semantic checks; they do not establish MotorStorm loading correctness or unpark retail mstream. |
| [PR 230](https://github.com/sp00nznet/ps3recomp/pull/230) | FP caller source capacity is already corrected locally. |
| [PR 221](https://github.com/sp00nznet/ps3recomp/pull/221) | Unnormalized texture coordinates in the register-file engine; current legacy D3D12 ticket samples already produce finite nonzero values. |
| [PR 213](https://github.com/sp00nznet/ps3recomp/pull/213) | Broad inFamous integration. FP edits include texture usage/WPOS handling; inspected VP edits add constant usage analysis. No repair of the measured zero ticket multiplier was identified. Its reported gameplay and frame rate are another title's claims. |
| [Issue 214](https://github.com/sp00nznet/ps3recomp/issues/214) | Killzone 3 proposals include packed FP operations, predication, gamma and LOD. Current predication already uses per-lane branches; the remaining proposals require focused evidence. The linked gist is a proposal, not a merged correction or MotorStorm result. |

Vulkan-specific image size, cube-map, stencil, HDR target and readback proposals
are not direct changes to the current legacy D3D12 path. No upstream changes
were merged or submitted during this recheck. Original captured shaders and
asset evidence remain private.


The exposure trace gives [open upstream PR #224](https://github.com/sp00nznet/ps3recomp/pull/224)
new relevance: it flushes host GPU surfaces before NV3089/NV309E guest-memory
transfers and uploads transfer writes. Its implementation is scoped to the
register-file engine and RGBA8, leaving legacy D3D12 unchanged. Native MotorStorm
now demonstrates an FP16 exposure surface whose GPU center is 1.0 while the PPU
reads zero from guest VRAM; see the graphics evidence. This is a related coherence
failure, but #224 is not an existing correction for the observed path. No full
upstream branch was adopted and no external PR was opened.


Typed CPU surface visibility is developed first on the own fork branch
`codex/cpu-surface-coherence`. New `guest_read_sync` API, D3D12 render-thread
service and pitched row conversion are authored here; they do not copy RPCS3 or
PR 224 code. Only corresponding reviewed seams are overlaid into the curated
backend, preserving earlier adopted fixes. The MotorStorm-only fastmem header
uses the same barrier and has a real old-header red/candidate green test.
Native GPU/PPU equality and restored content are recorded in graphics evidence;
correct placement and normal PLAY race acceptance are still absent. No external
PR was submitted. Private observers and original captures remain excluded.

Own fork checkpoint: [`77cab17`](https://github.com/robbe1912/ps3recomp/commit/77cab17),
`codex/cpu-surface-coherence`. Only authored API, backend integration, packing
and HLE fixture were committed; private trials remained untracked.

AA sample-memory extent is authored first on own fork branch
`codex/aa-surface-sample-layout`, checkpoint
[`12a158f`](https://github.com/robbe1912/ps3recomp/commit/12a158fc4bacf0c287ac204ff79fee7655276cae).
The curated overlay preserves its existing backend differences. The shared
helper and legacy D3D12 integration use the hardware AA grid and logical clip;
padding does not add visible columns. The actual target-sizing seam passes
the same authored fixture in both trees. Native placement gains and remaining
malformed geometry are qualified in [graphics evidence](research/GRAPHICS_AUDIO.md).
Issue 214's gist V5 concerns a separate register-file/Vulkan proposal; no gist
or RPCS3 implementation was copied. Private observers, generated guest code,
captures and helper trial files are excluded. No external PR was opened.

Explicit async task ownership (#78) was authored and tested first on own fork
`codex/task-dispatch-identity`, commits
[`f7104c0`](https://github.com/robbe1912/ps3recomp/commit/f7104c0a622388b19e49547265db2c62daf23026)
and fixture adapter `fda09a4`. Only the explicit dispatch API, task caller
arguments and captured-owner context reads are overlaid. The generic async
entry has no task owner. Curated argument handling, phantom registration,
diagnostics, host launch and task-return cleanup remain at their prior behavior;
the fork's different retirement policy is not imported. The authored fixture
compiles the complete dispatch functions against fingerprint/spawn adapters;
both old trees fail identity capture and generic ownership, and both corrected
trees pass. This does not prove genuine exit recycling, fresh task incarnations
or race entry. [Native evidence](research/HAVOK_REFERENCE.md#explicit-task-dispatch-identity-2026-10-13)
records separate observations. No external PR was opened.

## Explicit task exit and incarnation ownership

Issue #74 was developed first on our ps3recomp fork branch
`codex/task-exit-lifecycle`: `35239df`, fixture alias adapter `9bfe08d`,
and unlaunched-claim correction `8e40617`. The selective port adds a generic
lifecycle module, immutable generation/dispatch tokens, an actual task-EXIT
result bridge and generation-tagged LS storage. It removes the inherited
image22 first-EXIT exception. Ordinary entry return and generic STOP do not
retire guest tasks. Publication, signal-bit updates and retirement share the
lifecycle lock; guest changes use the existing VM write helpers. A failed or
unavailable initial dispatch releases its execution claim and leaves READY
for a subsequent legitimate attempt.

Curated argument fallback, phantom identity, runner options, counters and
unrelated diagnostics remain. The fixed host ownership/LS directory capacities
are replaced by stable allocated records. Fixtures exercise the actual module,
complete cleanup/API definitions and actual runner bridge with documented host
adapters; they execute no original guest instructions. No external PR was
opened. [Qualified native observations](research/HAVOK_REFERENCE.md#explicit-exit-incarnations-2026-10-13)
remain separate from race and graphics acceptance.

## Signed homogeneous vertex output

Issue 24's clipping correction was trialed first in the own task-lifecycle
fork checkout using an ignored copy of the curated vertex decompiler; the
tracked fork already preserves signed W. Compiling the real candidate and
replaying retained shader/upload/constants rejected behind-camera geometry
without changing the visible control. The selective native port removes only
the erroneous W-sign emission and replaces its unsupported sign-agnostic
comment; other curated viewport/depth behavior stays separate. The public
pixel-readback fixture is authored and contains no captured game payload.
[Native limitations](research/GRAPHICS_AUDIO.md#preserve-homogeneous-clip-w-issue-24)
include the remaining bike-loading emblem and stippled ground. No external PR
was opened.

### Event-triggered capture burst (issue 110)

The generic capture selector and atomic PAD_FILE event latch were authored
first on own-fork `codex/rsx-capture-burst` at `272bdd1`, based on
depth-contract `18061de`.
The curated copy preserves the same helper/event sources and authored fixture;
only the surrounding backend integration differs. No RPCS3 implementation or
game payload was copied. The fork CTest target and curated portable checker
exercise the actual helpers; native event-trigger evidence remains separate.
No external PR is authorized or opened by this work.


### B8 CPU readback checkpoint (issue 153)

The generic B8 readback fix comes from fork branch `codex/cpu-surface-b8-readback` through `558b56294233dd3f7c293f8a39519e3d33a4089f`, integrated in `combined` at `a90b39674e7e468dba50f8098a1e356758f519f1`. Guest B8 stores blue from the existing RGBA8 host storage. Guest row bounds and aligned host footprints are checked separately; other formats and explicit failures remain intact. The host-pitch helper is compared against D3D12 GetCopyableFootprints in a debug-layer WARP fixture. Modular and combined Linux, Windows, macOS and Vulkan CI passed.

The original-target checked Debug/O1 native build `f1d72246dc9cfc30134785274a8bb3fe7275425c6c51c590ede2860cd2bdedbb` reached normal PLAY and the race HUD under owned scripted navigation. Run `20261019T202344.869587Z` acknowledged one normal R2 probe from a freshly inspected HUD frame and recorded 119 successful B8 surface synchronizations, including the previously failing 2048-square terrain surface; no CPU-surface failure or deadline error was logged before guarded shutdown. This validates the native path for [issue 153](https://github.com/robbe1912/motorstorm-mv-recomp/issues/153). That build also contains retained runtime changes from its existing worktree; it is not a clean-main build of this port alone. Stable 30 FPS and full graphics correctness remain unverified.

## Indexed vertex decoding checkpoint (2026-10-20)

Imported per-callback strip/fan vertex reuse from fork modular commit `8ee85989d9c4d83bae2393f4b57946dbf96e35e7` and combined `e301bcd17ed80d62b523086d8c6835cf1f5d594c`; both passed all four platform workflows. Three cached vertices retain the complete emitted GPU stream, winding, restart/cursor state and count. Single-triangle callbacks keep the direct path. Main's existing capacity and error handling are unchanged. The authored fixture extracts the actual uploader and links the shared attribute decoder, checking formats/defaults/frequencies, splits, mutable data, exact bytes, bounded decoding and both fixed-buffer parity regions.

Five alternating checked-O1 fork helper pairs have matching output hashes: baseline median 2.495 seconds, candidate 0.986 seconds for 20000 draws of 512 indices; single-triangle medians are 0.248/0.249 seconds. These are helper measurements. Checked original-target native candidate `b7b897b156ed83fec9d64de24bc146039a778f2f75335046f7c3a16101512ea6` reached the original menu/PLAY and Grizzly HUD in run `20261020T142556.536251Z`; matched native samples hit cache lookup/copy. This binary includes retained runtime overlays and does not establish an isolated build of this port. Diagnostic API presents remained about 895 ms apart, with no controlled native speedup or 30 FPS claim. Material defects and source-parity work remain open; Vulkan and retail mstream remain parked.


## Long-lived decrementer arithmetic (issue 168)

The split-second RdDec arithmetic is a selective port of upstream `7e257f75`
(PR313), already present in own-fork combined baseline `326c28d`. The curated
copy had retained the older elapsed-nanoseconds multiplication, which overflows
after about 231 seconds. The authored production-case regression comes from
fork modular `codex/spu-decrementer-regression` at `f446ff9`; its curated copy
adds only the local Windows compiler-environment setup. Python arbitrary-precision
arithmetic independently checks 2117 reads, including overflow boundaries, long
elapsed intervals, final 32-bit wrap and lazy base initialization. The old native
case fails 2076 cases; the existing fork case and selective port pass all cases.

Five retained native reads at elapsed roughly 354 seconds fit the overflowed
arithmetic interval and fall outside the exact timer interval. Private raw contexts
and original instruction bytes remain excluded. Both compiled and interpreted
execution use this shared helper, so this finding does not establish the first
PM divergence in issue 9 or a native performance improvement. Native validation
of the corrected candidate beyond the old overflow boundary is recorded below.

Checked Debug/O2 native candidate `1c9704422fa27409da7ec224ded539ffffcc6b4717e891bb3073ed6015f54090`
in owned muted DX12 run `20261021T013053.174639Z` reached ordinary PLAY, the
original bike preview and live race HUD. Original menu frame 11 and race frame 68
were visually inspected; race rendering defects remain. Five complete context/LS
pairs at roughly 263 seconds all fit the independent exact-integer timer interval
bracketed by the pre/post QPC observations, beyond the former overflow boundary.
The five retained old native pairs fail that same oracle. Full LS is unchanged
across each new pair, only the destination GPR changes, and selected timer/event
fields remain unchanged. The controller closed through its explicit owned stop
marker. This checks the timer correction, without a 30 FPS or speedup claim.

## Exact SPU fingerprint cache (issue 172)

Own-fork modular commit `cc1fd7e` adds an opt-in, thread-owned cache for the
existing workload fingerprint; combined `9ddb580` also carries the portable
fixture corrections in `30bbbd4` and `3d42376`, overlapping-view checks in
`563e409`, and MinGW TLS isolation in `04b4a71`. Every hit compares the entire
buffer against an owned snapshot. Pointer reuse alone never establishes a hit.
Misses hash that snapshot with the unchanged legacy FNV basis and multiplier;
allocation failure visibly falls back to the original calculation. Buffers must
remain stable during the call, as before; this does not make concurrent writes
atomic. Eligible sizes are 4â€“256 KiB, with 32 entries and at most 4 MiB retained
per thread. Windows FLS and POSIX key destructors release the snapshots.

`SPU_FINGERPRINT_CACHE=1` enables the cache; the default makes no snapshot
allocations or byte comparisons. Optional `SPU_FINGERPRINT_STATS=1` emits bounded
cumulative per-thread counters. Authored production-path checks compare hashes
with an independent Python oracle, mutate interior and boundary bytes, exercise
eviction and visible allocation failures, and verify independent workers and
thread-exit cleanup. Historical uncached code fails the raw-call reduction check.
Five alternating helper trials over 20,000 stable 124,150-byte calls measured
median 2.1560 seconds uncached and 0.07182 seconds cached, with identical results.
This synthetic repeated-buffer test does not establish native FPS or a speedup
for the game.

Checked Debug/O2 candidate `ccdf1246c37fba3b2b5a0d458d0da15c2bf139ac23db90695dfc3404a9563a58`
completed muted DX12 ordinary PLAY, bike selection and a 60-second observed
gameplay window in run `20261021T030112.269572Z`, with PM interpretation enabled.
Original menu frame 11 and live race frame 104 were visually inspected; rendering
defects remain. Owned shutdown occurred after 353.484 seconds. An earlier attempt
stopped safely at an unmatched intro caption; a genuine observed caption variant
passed positive and negative checks before the successful replay, without changing
the ROI, threshold, input or once-only skip rule.

One observed cumulative cache state had 524,288 calls, 296,731 exact-byte hits,
6,300 misses and 221,257 size bypasses, with zero allocation failures. These sparse
cumulative samples are not exact gameplay-window totals. During 44.735 seconds of
CPU sampling, the busy `spu_async` worker still consumed 0.876 logical CPU, and
process CPU median was 5.195 logical CPUs. Thirty GPU 3D samples had median
16.778% activity. The last complete 30 seconds of API Present records had median
514.011 ms; the incomplete CSV tail is retained separately. These diagnostics
establish neither displayed/simulation FPS nor a controlled native speedup or
stable 30 FPS. Bounded identities, counters, CPU/GPU records and original observed
frames are preserved outside disposable runs. The later MinGW qualifier correction
leaves the MSVC branch used by this native candidate unchanged. Remaining limits
are tracked in [issue 172](https://github.com/robbe1912/motorstorm-mv-recomp/issues/172).

## Resident compiled lookup ownership (issue 174)

Own-fork modular `codex/spu-resident-lookup` commit `b7b125f`, merged into
`combined` as `ddf8f45`, makes `spu_lifted_lookup` honor the first containing
resident code span before the primary image. A missing resident entry returns
no function instead of falling through to overwritten primary code. The
curated port retains its existing relocation subtraction and primary-policy
base fallback outside resident spans; interpreter force/span/kernel guards
are unchanged. No external PR was opened.

The historical production lookup fails authored overlapping-image check 4.
The corrected fork passes 16 checks; the curated and native source variants
pass 18, including relocation, owner misses, boundaries, independent contexts,
ownership replacement and clearing, and unchanged null-context/wildcard
behavior. Function tokens abort if executed; these tests check selection,
not guest instruction execution. Existing wildcard diagnostics remain visible.

A separate lookup-only replay uses five preserved native contexts and original
registry address metadata: primary image 3, resident image 210 at LS `0x4000`,
size 75328, source EA `0x100e6f80`, relocation 0. At queried native entries
`0x16334` and `0x1635c`, the corrected lookup agrees with resident dispatch;
the old primary lookup misses. Captured post-read PC `0x16338` remains a miss
because it is not an original registered entry. Required PM interpretation
continues to block rejoin. These query results do not prove a first instruction
divergence, native gameplay, a speedup or stable 30 FPS. Private source-bound
results remain under own-fork `temp/issue9-dispatch-ownership`; follow-up is
tracked in [issue 174](https://github.com/robbe1912/motorstorm-mv-recomp/issues/174).

Checked O2/Ob2 DX12 candidate `77652f3c...85ac981` completed the existing
screen-gated normal PLAY route in muted run `20261021T111022.658573Z`.
Original main-menu frame 11 and live race frame 76 were visually inspected;
race rendering defects remain. The owned controller stopped explicitly at
303.281 s after its 60.5 s gameplay observation window. No fatal/assertion or
device-removal diagnostic was found. In the 44.548 s CPU sample, process use
had a 5.450 logical-CPU median and GPU 3D activity a 16.002% median/18.616%
maximum. The corresponding 42.109 s resource interval recorded 262144 bytes
of process read transfers, about 1.804 GB private memory and at least 17.835 GB
available physical RAM. Read transfers include cached/non-disk reads; these
counters do not measure I/O latency or VRAM budget. Eleven complete PERF
windows recorded 0--2 pipeline misses and rounded pipeline time of 0.00 s.
Their batch rates are not displayed/simulation FPS. This is one diagnostic
run with PM interpretation retained, not a controlled speedup or stable-30
result. Raw logs, identities, counters and selected original captures are
hash-preserved outside the five-run retention directory under private
`temp/issue174-resident-lookup/native-evidence`.

## Interpreter report ownership (issue 163)

Per-thread interpreter PC and instruction-count reporting comes from own-fork `codex/spu-interpreter-thread-stats` commit `0b03c7f`, integrated into `combined` as `326c28d`. The selective port updates the two definitions, public declarations and existing owning-thread consumers. Host budgets, guest instructions, errors and required PM interpretation remain intact. The payload-free real-interpreter test runs 401 authored IL/STOP programs across four workers, checking register values, program bytes, stop state and report isolation; source-audit CI runs the curated test on Windows and Linux. Native timing and the remaining performance limit are tracked in [issue 163](https://github.com/robbe1912/motorstorm-mv-recomp/issues/163); this change does not establish a speedup or stable 30 FPS. No external PR was opened.

## CPU surface request latency (issue 179)

Default-off `RSX_CPU_SURFACE_PROFILE=1` comes from own-fork
`codex/d3d12-cpu-surface-profile` production commit `3a7f7a3` and authored-fixture
clarification `c62fc8c`, merged into `combined` through `c81566f`. The selective
port retains curated device-error handling and adds request latency accounting;
it preserves synchronization, copies, GPU validation, errors and the 30-second
deadline. No external PR was opened.

`CPUSURFACE_PROFILE` fields are QPC ticks at the reported `frequency`.
`total = queue + service + return`; allocation, prior-fence, commands,
copy-fence, packing and other sum to service. Queue includes event creation
and scheduling before renderer service. Fence stages include host signal/wait
and status checks; they are not exclusive GPU execution. Packing includes Map,
CPU conversion and Unmap. Matched/hit/copy counters and full host/guest byte
counts distinguish unchanged generations from full-surface copies caused by
scalar reads. Direct requests have zero queue/return; shutdown completions
have zero service. Concurrent requests can overlap; totals are request wall
time, not exclusive frame or CPU costs.

`python scripts/check_cpu_surface_profile.py` compiles actual production
request/service code against an authored clock/queue model, checks emitted
phase sums and default-off clock behavior, and rejects clock-failure and
over-accounting controls. The copy stages in this fixture are modeled;
existing CPU-surface packing tests and identity-bound native observations
cover different requirements. Linux and Windows CI run both regressions.
Performance attribution and native evidence remain in
[issue 179](https://github.com/robbe1912/motorstorm-mv-recomp/issues/179),
with broader producer and sustained-30 acceptance in issues 155 and 27.

### CPU surface batch completion (#181)

Own-fork modular90bbae9 (fixture portability93a335a), combined621fcfa, adds CPU-surface service at the end of a submitted render batch, after captures, presentation and allocator/fence advancement. The message pump remains. Recording must be closed; existing generation/resource-state checks, command order, GPU fences, copies, deadlines and errors remain. This addresses queue delay measured under179, without skipping unchanged or changed reads.

Absolute QPC boundaries and client/renderer IDs supplement optional profile records. The authored regression compiles production completion/request/service functions, verifies a submitted model pixel and waiter event, and rejects premature recording/missing completion; default-off clocks and prior accounting/packing controls remain. This models scheduling, not an actual GPU. Own-fork focused Linux/Windows jobs pass; actual muted DX12 normal-PLAY validation completed on checkedO2/Ob2 EXE61d63b581a423ca8acca09ddc950fb11aa50c9c6424d29738001594fbef491fc/PDB931cb331424d6d5d20967877a11f193bb111f4cdf701ab97d8cd58f49cd4c51f. Native hierarchy/PM1/debug validation retained. Run20261021T175402.989970Z reached observed menu/race/HUD and an explicit owned stop305.875s/native1.77requests from one client are fully QPC-contained in44.863s, with5.283s request wall/3.974s queue/1.245s prior GPU fence. This is an unmatched diagnostic case; it does not prove a causal FPS speedup, and a loading request still queued5.293s. No stable30 claim; see181 for protected evidence and limits.

## VP upload capacity adoption (issue 129)

The selective port comes from own-fork atomic
[`c919338981269d2298c52743d01aaaf60d84b70d`](https://github.com/robbe1912/ps3recomp/commit/c919338981269d2298c52743d01aaaf60d84b70d),
`codex/rsx-vp-upload-capacity`, already contained in combined
`2a37eda34bda36f2a08c647eee34ebe3a4da2396`. The shared upload header is unchanged.
The curated adapter uses its existing stride constant and updates its additional
capture parity offset. Its newer indexed vertex cache, render-target handling,
record queue and guest flip/presentation gates remain intact.

The initial vertex capacity remains 393216. Every VP uploader reserves a complete
expanded draw, with checked byte limits, before writing. Growth preserves offsets
within each half and relocates the second half. Allocation and Map failures stay
visible; failure to verify GPU retirement aborts before old storage is released.
The queue still uses its existing independent capacity contract under
[issue 130](https://github.com/robbe1912/motorstorm-mv-recomp/issues/130).

Local Windows Clang/MinGW checks pass the original fork storage/strip fixtures,
128 authored uploads through all six functions in both trees, the curated
retirement gate, the existing restart and real-attribute indexed checks, and a
complete compilation of the curated D3D12 backend. The original strip function
fails specifically at six required vertices; broken second-half copying and
unchecked retirement also fail their independent expectations. Storage, vertex
fetch and fence/wait operations in the new fixtures are adapters, not real GPU
work. The existing indexed test still uses the actual shared attribute decoder.

Linux execution and the new hosted workflow have not been verified for this port.
No full game build or native session was run. The original issue's final display
draw, advancing host presentation and matched normal-PLAY images remain
unverified. This is a reviewable source correction; it does not close
[issue 129](https://github.com/robbe1912/motorstorm-mv-recomp/issues/129),
issue 130, graphics/playability or stable 30 FPS acceptance. No external PR was
opened; original inputs and captures remain private.

## Prepared native vertex uploads (issue 215)

The legacy DX12 upload fetched all16attribute slots independently for every
expanded vertex. Own-fork modular
`0161bb4127003db5102330abe741c90b152d59b1`, merged into combined
`bc080bf0ae2345e5b25a0b315763b406eeff274e`, adds a per-batch constants/active-slot
plan and typed16-float4 output. Both focused
[modular](https://github.com/robbe1912/ps3recomp/actions/runs/39966706794) and
[combined](https://github.com/robbe1912/ps3recomp/actions/runs/39966711278)
Windows/Linux runs passed. Six native upload functions prepare only after
valid-state admission; topology, indices, buffer ownership and capacities
are untouched. The position diagnostic remains once per fetched vertex.

Sparse layouts (at most8enabled nonzero-stride arrays) bulk-copy current
constants and invoke the actual scalar fetch only for active slots. Dense
layouts retain the original vertex loop. Guest array data/address translation
remain live per vertex, including context-DMA, page mappings, divisors, unknown
format diagnostics and unsupported/default behavior. The complete4667-byte
LF-normalized scalar function is unchanged (SHA256
`4415c168ed9ba051dd6a31766062796a02453da063d3c87eea7d1dcbcd17d2ec`).
Call `rsx_vertex_fetch_prepare` again after declaration/current-register changes;
there is no cross-draw data cache or new title-specific path.

`python scripts/check_vertex_prepared.py --mutants` compares complete outputs,
resolver traces and actual function calls across918format/index combinations,
live-byte edits, missing VM, refreshed declarations, zero strides, wraparound
indices, NaN/default bits, MAIN/LOCAL and both frequency modes. Three separately
compiled controls reject historical all-slot work, lost constants and stale
live bytes. Call-count instrumentation is inserted only into the checked test
copy; benchmark builds use uninstrumented production source/resolvers.

Five alternating checked-O2/Ob2/DebugCRT authored draw pairs include preparation
and verified real checksums. At4active arrays/1024vertices, median51.184ns per
vertex (50.637-51.791) became28.090ns (27.353-28.313). Constant-only and8-array
cases also improved; dense1024-vertex ranges overlap. Dense single-vertex
preparation adds roughly17-20ns in these trials. This is a native input-expansion
micro result with authored mappings, not a full renderer/game speedup. Timed
windows use20million vertices/side; Windows self CPU/wall time, compiler/source
hashes and commands are retained privately under fork build/vertex-prepared-tests.
Earlier short/instrumented trials remain separately identified. Host12logical
CPUs had11.98% total load before and23.57% after the final series; no game ran.
Native integration used checked EXE
`9a6b1977906bae5acf99708dd5638645198f832a76dd2637d174890358002ac4`
and PDB `af938a8ef2a5c0dbc3675ad2f6196f766e3e7fd26317324f8ff7922045ffb0ef`.
The five-step build restored configuration/preserved all prior binaries;
source preimages match measured213, and the inverse patch reproduces every
unrelated private RHI byte. Existing capacity/cache user work remains intact.

Run `20261023T171441.594042Z`, owned PID3004, used the existing screen-gated
PAD_FILE route and one observed Sony-caption skip. Original menu11 and race119
were personally viewed: bike/rider/opponents/HUD progress, with geometry/shadow
issues remaining. Explicit owned guard stop400.219s/native1/controller0 is
not natural-success termination. The private protected packet contains5709files,
3,500,906,437bytes plus complete hashes; latest-five rotation kept5/removed1.
Full stderr error/assert/fatal/failed/unhandled/unexpected/overflow scan is empty;
assertions/DX12 validation remain enabled and16original world fallbacks visible.

Unsuspended43CPU samples span44.6114993s; process median4.924logical CPUs,
async38.9375CPU seconds, frame_clock30.59375 and five main workers18.94-21.11each.
GPU30valid3D samples median17.7989%, max23.4546%, with no collector error.
All37683completed native waits validate; contained main visibility3264waits/
9.5135458s and vehicle380/4.477326s.95contained two-byte surface requests take
7.5613673s (queue6.1034666/prior-fence1.3939703); one crossing request is excluded.
These wall intervals include scheduling/cooperation/synchronization, and process
transfer growth262144bytes includes cached/non-disk I/O.

A separately admitted own-PID PresentMon2.6.0 trace has83rows/one swapchain;
82adjacent intervals lie wholly inside the unsuspended CPU window: API present
median446.3919ms (373.3846-711.6708), display-change465.227ms, GPU busy101.1931ms
and GPU wait293.05985ms. Original114-row intro trace is separately labelled:
its first wrapper falsely matched parent-shell script text. The corrected
wrapper requires exact cpu_window.py argv and owned run; no game restart,
existing-session stop, UI or privilege request occurred. Console-stats and
process-query privilege warnings are retained, with exact PID/application
validated. ETW cadence is not semantic frame identity, exclusive cost or a
controlled before/after improvement; it plainly does not establish stable30.

After those windows,276separately suspending cycles retain no reported context
errors and a132.546ms maximum pause. Exact-PDB/original-code analysis validates
515register-bound associations and91unfinished-wait register correlations.
280native stack walks remain partial/current-DLL-qualified; no missing local
modules. Of276FIFO declaration observations,239identical epoch/byte rereads
have0-8active arrays (89zero;150nonzero),37changed, no read errors. Raw bytes,
SHA256, exact PDB field extents and active lists revalidate offline. These
sequential declarations establish plausible sparse eligibility, not draw-weighted
usage, ABA-proof snapshots, function costs or frame savings. #155/#26/#27/#137
and complete typed game-workload replacement remain open.

## Opt-in vertex fetch and upload profile

Fork branch `codex/rsx-vertex-profile`, based on `combined` `79e7bb4c9f8a616e95bfd4e758ca288600049333`:

- `ce01a48b1ea06b8a0191078751e4ea89e0d0f337` uses prepared vertex batches
  in the D3D12 backend. Game carry: none. The vendor tree already had this
  change.
- `5776fd196e557dbcff5b300bdb2e5b36f3dec78c` adds opt-in vertex counters.
  Game `1118acaf02807369e740fe671c9371cefb352ea4`.

Set `RSX_VERTEX_PROFILE=1` to print one `[VTXPROFILE]` line per frame. The
line counts fetches, fetch output bytes and time, indexed uploader calls,
cache hits and misses, direct output bytes, and cache copy bytes and time.
Fetch bytes are converted output bytes, not guest input bytes. Copy bytes
include only copies from the indexed cache to the D3D12 upload buffer. With
a compact layout (`RSX_VP_COMPACT=1`) the copy bytes and the direct output
bytes use the layout stride, 16 bytes per carried slot. With a compact
layout the fetch goes through the slot fetch (#360), which has no counters:
`fetches`, `fetch_bytes` and `fetch_ms` are 0. The
default path does not read the profile clock and keeps the same rendering
result.

Fork `tests/check_rsx_vertex_profile.py` compares exact output bytes and
rejects nine mutants. Game `scripts/check_rsx_vertex_profile.py` rejects twelve
mutants, including direct output bytes and the byte counts of a compact
layout. Both cover disabled mode, frame reset,
changed guest bytes and repeated ranges. The existing indexed-strip check also
passes against the fork and vendor backends.

Measured result: none. No run yet.

## Indexed cache miss copies

Fork branch `codex/rsx-vertex-miss-copy`, based on `combined`
`79e7bb4c9f8a616e95bfd4e758ca288600049333`, stacks the prepared-batch and
vertex-profile commits. It keeps those changes in separate commits:

- `b60101eb51a3f71b2542dda3a210a86d98d9a4ee` fetches an indexed-cache miss
  directly into its D3D12 output slot. The cache stores that slot pointer.
  Game `fafe0fa2477860c5be3d0b2c35a0bf481f544af1`.

A cache hit still copies 256 bytes from the earlier output slot. A miss no
longer writes the converted vertex twice. The pointers stay valid because the
uploader reserves storage before it forms the output pointer and uses the cache
only inside that callback. The default rendering result does not change.

Fork `tests/check_rsx_vertex_profile.py` rejects 13 mutants. Game
`scripts/check_rsx_vertex_profile.py` rejects 14 mutants. Both compare exact
output bytes and verify that only hits add copy bytes and copy time. The
indexed-strip check passes against both backends.

Expected saving `[INFERENCE]`: one 256-byte copy per indexed-cache miss. The
profile field `misses` counts these removed copies.

Measured result: the change is defective. The game tree reverts it.

- Clean run C3 (exe `f402fa1fe4ffcff4`, run `20261124T121022`, CPU deformation
  buffer on): 15 frames in 12 seconds at 200 seconds (median 798.0 ms) and 5
  frames in 12 seconds at 300 seconds (median 2362.6 ms). The frame time grows
  from the start of the race.
- The same tree with this commit reverted (exe `316eb63b4e6aef4a`, run
  `20261124T122733`): 74 frames in 12 seconds (median 160.6 ms).

The cause inside the change is open. Do not carry fork `b60101eb` again.

## Vertex helper thread

Fork `review/593-lead` at `d361b2006a76b7379f186b6015820b9e8974d92c` includes the
wait before a vertex join and the upload ring changes from main. It also
synchronizes the vertex and frame counters. The worker is off by default.
With `RSX_VERTEX_WORKER=1` one helper thread converts the vertices of array
draws (triangles and quads, from 48 vertices) into the upload ring
(`libs/video/rsx_vertex_worker.inc`). The renderer thread builds the fetch
plan, queues it in a ring of 64 jobs and goes on. A full ring, a vertex type
that needs the live RSX state and a CPU without SSE4.1 take the direct path.

The guest may write its arrays again when it sees that the RSX has passed the
draw. So each queued job ends before a label, the reference count, GET or a
report is written, before a 2D engine method (it can write guest memory),
before the batch is submitted, before the upload ring moves and before
`vc_join_run` moves the vertices of a joined draw. The hook
`g_rsx_before_progress` in `rsx_commands.h` marks the first five. In a drain
the renderer thread runs the jobs that the helper has not begun, so it waits
for one job at most. The wait has no time limit.

The helper polls for a short time before it sleeps
(`RSX_VERTEX_WORKER_SPIN=<polls>`, default 2000). A `[VTXWORKER]` line each
1000 presents counts the jobs, the vertices and the waits. A second
`[VTXWORKER]` line each second of the process clock holds the jobs, the stolen
jobs, the waits and the drains of that second. Check:
`scripts/check_rsx_vertex_worker.py`.

## Raw vertex fetch region for indexed strips (stage D0)

Local to this vendor copy; there is no `combined` counterpart. Stage D0 of
GPU-side vertex fetch, default off. `RSX_VP_RAW=1` makes `d3d12_draw_indexed`
call `upload_strip_vp_raw` for an indexed TRIANGLE_STRIP or TRIANGLE_FAN
before the upload of today. The function reads the guest indices once. It
copies the raw bytes of the element range (minimum to maximum) of each
active array into a raw region of the upload buffer. Each 1 MiB page is
resolved at the moment of its copy (`vp_raw_copy_range`). A MAIN remap and
a noncontiguous mapping then give the bytes of the mapping of that moment.
A triangle index list follows: 2 or 4 bytes per entry, value = guest index
minus the minimum. An 8-entry descriptor block (offset, stride, type,
count, attribute) goes to the tail of the b0 slot of the record (bytes
8224 to 8319 of the 8448-byte slot). The restart index does not enter the
range. A draw that fails the admission rule takes the path of today. The
rule reads descriptors only: at most 8 active arrays, a frequency of at
most 1 (or `VP_NOFREQ`), type 1 to 7, at most 4096 triangles per draw, at
most 256 KiB of raw region plus list per draw, and the end inside the
upload capacity. Stage D0 removes no work. The upload of today runs after
the raw copy, the record is the record of today, and the GPU does not read
the raw output. The first four batches with a raw strip draw print
`[VPRAWFETCH]` counts: raw strip draws, refused draws, raw bytes, index
bytes, draws with 32-bit indices. Game-free coverage: `check_rsx_vp_raw.py`
compiles the production raw upload and the production indexed draw
callback with authored guest memory. Cases: a restart index of 0xFFFF, a
small restart value, a MAIN remap between two pages, a noncontiguous
mapping, a refused draw between two draws of one stream, a 4-byte list, a
fan, and six refused draws. Five mutants are rejected: wrong page in a
two-page range, restart value counted as a vertex, maximum off by one,
2-byte list above 65535, cursor reset per call. With the switch off the
output equals the output of the base callback.

Measured result: a function-local benchmark only, no frame time. Synthetic
strips at the game's compiler flags: the raw upload costs 6.0 ns per index
against 22.4 ns for the expanded upload of today at the 48-byte stride,
and 5.5 against 43.6 ns at 256 bytes. With the switch on, stage D0 adds
CPU time: +24 percent of the strip upload time at the 48-byte stride and
+10 percent at 256 bytes. Not claimed: a frame-time gain, a GPU decode, a
rendered pixel, the admission rate of real race frames. Stage D1 removes
the upload of today for an admitted draw. Not covered by the check: an
element that straddles two pages, the capacity line of the rule, and
TRIANGLES draws.

## csflt in integers in a held scope

Fork branch `carry/csflt-integers`, based on `codex/frame60-vendor-sync`
`4630c6bd`. The patch does not apply on `combined`: the header there is
an older revision.

- `1ba3b744` perf(spu): compute csflt in integers in a scope.
  Game `b949f0aa`.
- `fdc79034` test(spu): add the csflt check. Game `cb8533d1`. The step of
  the audit workflow is game-only.

`spu_csflt` converts four signed words to single with a scale. The
earlier path calls `exp2` and sets the MXCSR two times at each call. In
a held scope the new path computes the product in integers on the four
lanes. It writes no MXCSR and calls no `exp2`. Each other call takes the
earlier path (`spu__csflt_slow`) without a change. Name, signature and
each call site are the same.

Checks on 2026-11-30, lead, on a fresh archive of `6a17a2ca` plus the
patches:

- `python scripts/check_spu_csflt.py`: exit 0 on Windows (clang-cl
  17.0.3, 1209 s) and on Linux (docker `mv-ci-linux`, gcc, 699 s). 0
  value mismatches, 0 MXCSR mismatches, 0 harness failures. 29 mutants
  rejected on each platform.
- `python scripts/check_spu_csflt.py --quick --width 26` (the CI step):
  exit 0 on both (251 s, 139 s).
- `tools/test_spu_csflt.py --quick --width 20` on the fork tree: exit 0
  on Windows.
- `python scripts/check_spu_float.py`: exit 0.

Microbenchmark (helper-local, clang-cl, game flags, scale 155, 5 runs):
a call costs 8.3 ns against 14.1 ns in a stream of independent calls and
11.4 ns against 14.2 ns in a dependency chain.

Measured result: none. No run yet. The test session compares the lane
time of `spu_csflt` (8.0 lane-ms per frame in the ranking of the
[job timeline](research/NATIVE_JOB_TIMELINE.md)) between the control
build and a build with this change.

## Bounded native job trace foundation

Issue [219](https://github.com/robbe1912/motorstorm-mv-recomp/issues/219) uses
authored recorder storage from fork modular commits
[`c902c728`](https://github.com/robbe1912/ps3recomp/commit/c902c728c08c06d981672c17b5697308e0defdc9)
and [`c60c6297`](https://github.com/robbe1912/ps3recomp/commit/c60c6297c8c65013a4bb993e686ff076de76148c).
The single combined branch integrates them as
[`a970623a`](https://github.com/robbe1912/ps3recomp/commit/a970623aabc1919fd7a3d8a793a8dd424e4bbfe5)
and [`f846155a`](https://github.com/robbe1912/ps3recomp/commit/f846155a823de90dfee082db61bf63df69771ae5).
Fork master remains separate; no upstream push or outside-game PR was made.

The production header SHA256 is
`afd83a8ec59a1d636399445e35bb6a30121da11e18dd392f771680ff7253188d`;
the implementation is
`1bcb4d6743515fb9157db18c46499b4f986e958555bb956d965fe8ff3c2fb668`.
Both are byte-identical to the fork. Public test/runner paths are adapted to
the curated tree; fixture data and implementation are wholly authored, with
no original instruction stream, guest context or asset in public tests.

The opt-in owner API allocates a fixed record array at setup and requires
lock-free counters. Append does no allocation, clock/environment reads,
formatting or file I/O. Release/acquire publication hides unfinished payloads;
overflow drops visibly and never overwrites retained records. Live metadata
is not a final atomic snapshot; quiescent teardown and owner error reporting
are required. No game call site creates a trace in this checkpoint.

`python scripts/check_native_job_trace.py --mutants` compiles the actual C17
implementation and a C++17 API consumer, checks paused publication and 16,384
concurrent authored events, and rejects four compiled mutants by their specific
assertions. Final modular
[CI 40003722104](https://github.com/robbe1912/ps3recomp/actions/runs/40003722104)
and combined
[CI 40003867170](https://github.com/robbe1912/ps3recomp/actions/runs/40003867170)
passed on Windows, Linux and macOS. Earlier foundational runs also passed.
This proves recorder storage behavior, not game binding, capture overhead,
whole-job tracing, exclusive frame cost or a performance improvement.

The [original publication/marker checkpoint](research/NATIVE_JOB_TIMELINE.md)
records independently checked original bytes, partial Ghidra coverage and a
private production-interpreter arithmetic replay. Original inputs and generated
instructions remain private. At that initial checkpoint, actual commit/worker/job
hooks, generation-aware analysis and a native run remained required; stable30 and
the full typed native game migration remain open.

### Actual atomic observation hooks (#219)

Fork-first modular branch `codex/issue-219-atomic-observers` contains
[`60bb1ae1`](https://github.com/robbe1912/ps3recomp/commit/60bb1ae10c81ffe8e2e8085e18377f0381ac8a44),
layered on the prior combined branch. `combined` fast-forwarded to the same
commit; master remains separate. No upstream push or outside-game PR was made.
Follow-up [`7aa4e904`](https://github.com/robbe1912/ps3recomp/commit/7aa4e904049f87a900d3de0b297a8186ae119711)
is integrated on both branches. The new complete-source Linux check exposed
a missing forward declaration before the curated policy trampoline calls
`spu_halt`; this declares the existing function without changing halt behavior,
disabling diagnostics or relaxing the compiler gate.
Modular [atomic CI 40009267498](https://github.com/robbe1912/ps3recomp/actions/runs/40009267498)
and [native regressions 40009267311](https://github.com/robbe1912/ps3recomp/actions/runs/40009267311)
pass Windows/Linux/macOS. Combined
[atomic CI 40010599712](https://github.com/robbe1912/ps3recomp/actions/runs/40010599712)
and [native regressions 40010599761](https://github.com/robbe1912/ps3recomp/actions/runs/40010599761)
also pass all three platforms.

The authored observer header is byte-identical to the fork Git blob, SHA256
`df7081a1582f3a384b94b0ac3ef1c77d450ffc27b7be459ce3d8d8e13495c64b`.
Only selected function deltas, installer blocks and includes were curated into
the PPU/SPU modules; inverse edits recover their original bytes exactly.
Existing public alias normalization, diagnostics, two-word PPU watch reporting
and line-hook notification remain intact. CMake receives only the default-OFF
diagnostic option and its compile definition, preserving the curated tests guard.
Runner paths and authored fixture dependencies account for these existing
public differences, including the absence of the fork's independent taskset
notification. No original program stream or guest capture is included.

`python scripts/check_native_atomic_observer.py --mutants --syntax` exercises
actual extracted production atomic functions with authored VM/lock/coherence
dependencies, checks full SPU translation-unit syntax, and rejects five mutants
at specific assertions. Local LLVM-MinGW and Windows SDK checks pass. These
checks establish observation behavior within that fixture, not full runtime
coherence, bounded recorder integration, job identity, live timing, capture
overhead or an FPS improvement. Both public audit jobs run the checks and retain
their authored logs for five days. The
[timeline report](research/NATIVE_JOB_TIMELINE.md) states remaining #219 gates;
no observer is installed by the game, and the ordinary build has no probe code.

## SPU execution observations (#219)

Fork-first modular `codex/issue-219-execution-observers` and `combined` contain
`a0c6ad2d61dc65df3b1f25b15eb09d8b84536ada`, followed by ownership-test include
correction `2f3a2be0e81431ea6f90238af94cb0c99a245573`. The latter changes only
the ownership runner's selected-source include path. Modular
[execution 40017995537](https://github.com/robbe1912/ps3recomp/actions/runs/40017995537),
[native regressions 40017995516](https://github.com/robbe1912/ps3recomp/actions/runs/40017995516)
and [atomic 40017995439](https://github.com/robbe1912/ps3recomp/actions/runs/40017995439)
checks pass Windows/Linux/macOS. Combined
[execution 40018258577](https://github.com/robbe1912/ps3recomp/actions/runs/40018258577),
[native regressions 40018258662](https://github.com/robbe1912/ps3recomp/actions/runs/40018258662)
and [atomic 40018258611](https://github.com/robbe1912/ps3recomp/actions/runs/40018258611)
checks pass those platforms. The original ownership include failure remains in
40018258528; corrected [40018554741](https://github.com/robbe1912/ps3recomp/actions/runs/40018554741)
passes, with no ownership assertion removed.

The authored execution header/core are copied from the fork Git blobs. Selected
runtime deltas reverse to the pre-curation modules after newline normalization;
unchanged lines retain their original bytes. Existing public policy routing,
diagnostics, relocation and floating-point helpers remain intact. The default-OFF
CMake option preserves the curated tests guard. No generated guest input is
included or modified.

The public runner adapts source paths and authored aborting dependencies. It
tests the curated drain's exact selection/call slice in an authored loop, not
the different fork scoped body. Full production translation units and a C++
consumer are syntax checked in both modes. Both public CI jobs run eight specific
negative controls and retain authored logs/JSON for five days. The existing
native-leaf reference reconstruction removes only observer additions before its
unchanged original hash check; state/IRQ/FP/TLS/stop/budget equivalence and six
unsafe-dispatch/environment controls plus the faulty-TLS control pass locally.
Public ownership checks retain the visible cross-image wildcard diagnostic.
The [timeline report](research/NATIVE_JOB_TIMELINE.md) distinguishes these
observations from missing lifetime bindings, capture overhead and game-level
performance proof. No game observer is installed; #219 remains open.

The first public Linux audit exposed another standalone consumer, the dispatch
identity fixture, without a public include search path. Fork-first follow-up
`d28e24d780a7e00644ae47874d500bbff61e4fba` on modular/combined makes the new
context include relative, matching its existing PS3 types include. This fixes
all such consumers without weakening checks or changing execution semantics;
the original failed audit is retained. The same one-line change is curated here.


## Compile shader programs during loading (#598)

Fork `review/prepare-598` carries the shader workers in `659ab57c` and
`3fc9f615`. Revision `3a30732c` keeps the color clamp and raw register moves.
It counts compiler calls at a draw, not results from disk or a worker.
`RSX_SHADER_PREPARE=1` sends copies of the programs to the
workers. With any setting, only sampled texture units affect the cube,
volume, texel and alias inputs. The key of a pipeline names the units whose
texel coordinates are scaled, because two units can hold textures of one size.
`scripts/check_rsx_fp_unit_inputs.py` checks those inputs and the key.
`scripts/check_shader_pipeline.py` checks the workers and their disk output. No
race time is available for this version.

## Checked shader disk cache (#137)

The matching fork-first runtime component is prepared on the research
combined base d28e24d780a7e00644ae47874d500bbff61e4fba. The game remains a
curated vendor snapshot, not a submodule or a wholesale runtime-tree replacement.
The shared cache, coordinator and recovery headers are byte-identical to that
component; renderer hooks preserve this consumer's existing buffered fragment
ABI, 16 samplers, recorded constants and PSO retention. Runtime evidence comes
from corrected R48 consumer 30fcd9e/runtime 895f230, not the earlier import-thunk
checkpoint. Local own-fork cache component d4e2519462f465f85840be4f88888d3052c56b02 contains this selective port.

The [cache contract](SHADER_PIPELINE_CACHE.md) describes defaults, exact input
and compiler identity, storage bounds, source retry and authored checks.
The new source candidate needs owner acceptance independently of prior R48
trials. No launcher, private input, readable-span helper or R62 change is ported.


### Compile-only FXC pool

The next local own-fork component adds bounded compile-only workers and exact
prefetch identity on the same combined base. Shared worker/prefetch/coordinator
headers stay byte-identical; each backend retains its existing shader ABI,
texture state and draw ordering. Local own-fork pool component a9f79d8307ce3840beb226890bd25e2a7f4e2c41 contains this integration. The existing view-resolution pass queues work, then an owner
walk creates PSOs before command replay. Real FXC/worker tests and an authored
owner/device spy cover the coordinator; native acceptance remains separate.

## Fragment program texts kept in memory (RSX_FP_TEXT_STORE)

Fork `review/text-609-join` at `d090a7c684205e9fe06503dc92ec193de999a19e`
combines the load workers from #598 (`3a30732c`) with HammerD72's text store
from #609 (`04113a3c9`), joined in `c4839af9`. The workers publish their count
after startup. The renderer limits its wait. Late bytecode shares the 96 MiB
limit with the text. A draw that uses saved bytecode does not count as a
compiler call. A refused fragment program leaves the text store, the shader
cache and the disk file.

New `libs/video/rsx_fp_text_store.h` and `rsx_fp_format.h`; curated changes to
`rsx_d3d12_backend.c` (`vp_get_fp_pso`), `rsx_shader_prepare_backend.h` and
`rsx_fp_decompiler.c`. With `RSX_FP_TEXT_STORE=1` a pipeline miss takes the HLSL
text and the bytecode of its program from memory instead of translating it again;
`docs/SHADER_PIPELINE_CACHE.md` describes it. The decompiler writes its text with
`rsx_fp_format`, which replaces `snprintf` and gives the same bytes.

`check_shader_pipeline.py` runs the store with its real worker and lookup code and
rejects its mutants. `check_rsx_fp_format.py` compares the formatter with `snprintf`
for each call shape and for the texts of random programs, and rejects eight mutants.

## Exact SPU float values and scoped SIMD

This selective vendor sync ports runtime `057c56c` and `daeb1575`, preserving
Robin FrÃ¶hlichâ€™s authorship. The [value contract](SPU_FLOAT_VALUES.md) records
the finite exponent255 range, exact scalar fallback, SIMD scope and authored
checks. Original vendor test/workflow paths are omitted; curated runners
exercise the actual helpers and keep existing interpreter assertions. Native
menu/race effects require the separate owner trial.

## SPURS admission observations (#219)

Fork-first modular and combined commit `bfed7562da0d531c16e9fed37ec1cebacfb1d01d`
adds default-OFF policy admission/worker and lifetime observations. Selected
changes to the curated scheduler and CMake reverse to their pre-curation sources
after newline normalization; unchanged lines retain their original bytes. The
authored API header and observer core are copied from the fork, while the public
scheduler fixture and runner preserve their existing dependencies and diagnostics.
No generated guest code or original game data is included.
The combined fork admission run `41224503133` passed on Windows, Linux and
macOS; native workload run `41224503096` also passed.

`scripts/check_spurs_scheduler.py --observe --mutants --observer-mutants`
executes the actual curated scheduler and policies with authored dependencies,
checks standalone production syntax and tests nine observer faults alongside
the three existing scheduler controls. The source audit runs these checks on
Linux and Windows. They do not establish game bindings, capture overhead or an
FPS improvement. The [timeline report](research/NATIVE_JOB_TIMELINE.md) records
the remaining gates and limitations.

### Bounded sized observation payloads

The sized trace store is curated from fork modular and combined commit
`4bbc4e827f60692922056348b88ddd833a1c5360`. Its header and implementation are
identical to the fork; the authored fixture and runner only adapt public paths.
Fork storage runs `41226175836` and `41226179389` passed on Windows, Linux and
macOS. The public source audit runs the real store and four negative controls on
Linux and Windows. This is storage only: it does not install an observer, bind
a game job, measure capture overhead, or establish an FPS improvement.

### SPURS workload attribute contention

Issue #227's context-aware ninth-argument handler is curated from fork modular
and combined commit `49b20c9d8c13852ea01715d5021d06180156120d`. The fork HLE
and native workload runs `41231041610`, `41231041521`, `41231064697` and
`41231064621` passed on Windows, Linux and macOS. The public generator receives
the matching registration change, and authored controls exercise actual HLE
dispatch and scheduler admission. The selected local generated tree did not
contain a pre-existing HLE table, so the build uses the public generator; a
separately supplied old table would need the context registration regenerated.
No game workload request, frame-time improvement or race result is established
by these authored tests.

The fork combined merge `a985009654ad1e63527ec8aba2aa2fdbcbe75d0c` also
includes modular recovery fix `a25ff1d6`, retaining the original fragment blob
if recovery compilation fails. The curated header and fixture match the fork;
Windows offline shader pipeline checks cover failure and empty compiler output.
Native race and performance effects remain unverified.

### Fragment half-float packing

The `PK2H` fragment instruction is curated from fork combined commit
`8d8d3bb2068708d345bf485ce76a0d460daaeef7`. The prior native preview recorded
in issue #24 included this change, but it was absent from the game vendor copy.
The authored GPU fixture tests the production decompiler on WARP and hardware;
its missing-instruction control must fail. The Windows source audit runs WARP.
A new native comparison is required to establish the visual effect in this build.

### Ordered record-capacity drains

Issue #130 selectively ports fork combined commits
`19805574fe8291e4f187c1683d5c7a20b985dc57` and
`09eb63f4e275659a5752b48e279e7c76f54984f6` into the diverged DX12 backend.
A full batch drains without a capacity-triggered present, preserves backing
initialization and display-write state, and checks GPU retirement around slot
reuse. Authored ordered-batch and extracted retirement fixtures include negative
controls; they do not establish GPU ordering or native race presentation.

### Triangle continuation at record capacity

Issue #223's correction is selectively ported from fork modular `6367aead`
and combined `5c285597`. A compatible TRIANGLES continuation checks the same
merge predicate before record reservation and after upload, preserving the
unfinished primitive at a full record queue. Curated depth-target and fragment
control/alpha checks remain intact. Actual callback fixtures reject the previous
ordering on Windows and the restored-order mutant on Windows/Linux at reduced
and normal capacity. Authored upload/submission adapters do not establish GPU
ordering, native presentation, race entry or frame-time improvement.
### Fragment source sign bits

Issue #134 restores the exact source modifier expression from own-fork commit
`bab553d81166bcbe0c5b8ec071394eda909b5a2e`, which was absent from the curated
decompiler. Source negation toggles the IEEE sign bit; negate-after-absolute
sets it. This prevents FXC from folding float negation into an invalid integer
bitfield operand while preserving signed zeros, infinities and NaN payloads.
The authored GPU fixture is copied from that fork commit, with a local runner
and updated third-source modifier contract. Production compiler validation and
flags remain enabled and unchanged.

`scripts/check_rsx_fp_source_sign.py` tests 16 raw-bit and partial-word cases
per WARP/hardware adapter. The unchanged legacy-expression control reproduces
the invalid-bytecode error. CI runs WARP; the portable third-source modifier
check also remains in source audit. These tests do not prove that source
negation caused the separate device hang or that a race reaches 30 FPS.

### Fragment register copies keep packed halves

A fragment program may write one half of an fp32 lane, copy the register (often
onto itself) and write the other half afterwards. While the high half is still
0, the copied lane read as one float is a denormal, which FXC folds to 0
together with the half in it. An unmodified MOV between R registers now copies
the raw bits (`uint4 _b = rb[n]`); every other instruction is emitted as before.

Two of 120 MotorStorm programs change behaviour, the simple prop program and
its alpha-tested twin: N.L was lost, and with it the sun term and three or four
of the shadow samples. The other 118 compile to the same constants and lookups.

`scripts/check_rsx_fp_raw_move.py` checks the text of the four authored
programs (copy onto itself, to another register, swizzled, predicated) and of
twelve other instructions against the production decompiler on every system.
Six changed decompiler sources fail it. On Windows the four programs also draw
with six inputs each on WARP/hardware. The control with the previous text
fails 19 of the 24 checks.

### Fragment color input clamp (sp00nznet/ps3recomp#303)

Fragment reads of COL0 and COL1 clamp every component to 0..1 before swizzle,
abs and negate, as on the RSX. The two input expressions are backported from
sp00nznet/ps3recomp#303 by tekulvw (merge `4376df6e`). Vertex output registers,
fog and texture coordinates stay unbounded.

MotorStorm exports COL0.w = 2 for some props and foliage. Their fragment programs multiply
the lit color by it, so a bridge deck was drawn at twice its brightness.

`scripts/check_rsx_fp_color_clamp.py` runs 72 authored programs (COL0, COL1, FOG,
TC0; MOV, MUL, MAD; three source modifiers; two swizzles) with four inputs each
on WARP/hardware. The control without the clamp fails all 144 color checks.

### Complete render-batch timing (#255)

Own-fork modular branch `codex/issue-255-render-accounting` and combined commit
`38ee99de074718d922d6375c50655085fef8157d` move opt-in PERF accounting to the
successful render-batch boundary, after submission, presentation and
CPU-surface completion. The first report covers all twenty timed batches.
Nonpresenting drains count as batches, so the rate is `batches/s`;
`outside_render` is unclassified time between calls, not exclusive game CPU.
CPU-wall Close/Execute durations remain inside render time and introduce no
waits or GPU ordering changes. Failed Close aborts explicitly before Execute.

The curated port omits the fork-only submission-owner commit and bytecode
cache report, whose subsystems are absent here; existing curated metrics and
checked ownership remain intact. The actual-helper fixture verifies full
tail time, first-window coverage, callback ordering, disabled-mode behavior
and failed-Close refusal. Historical early-placement and omitted-tail controls
fail. The curated fixture also rejects an unavailable submission-owner call
without inventing replacement APIs. Windows checks compile the complete
backend translation unit against the SDK. Windows clang-cl and Linux GCC
pass; this establishes no game speedup or stable race FPS.

## Checked host byte shuffle restoration (#264)

The curated baseline helper used the scalar SHUFB path when `__SSE4_1__`
was absent, even though the hot generated SPU TU had O2 enabled. Restore only
our existing fork's capability-checked header from modular `a373063e` and its
portable/link/AArch64 follow-ups, combined `8d9f65fc4db12fb85daae230a5300b0adffb03d2`.
The production `spu_shuffle.h` and authored dispatch fixture are byte-identical
to the current fork copies; the old inline selector implementation is removed.
Other integer/float helpers, channel semantics, ISA baseline and native scopes
are unchanged. This does not overlay the remaining combined runtime.

The supported Windows/Linux check compiles actual baseline C and C++ callers,
checks 204096 values against an authored oracle per variant, validates host
SIMD admission, and verifies emitted `pshufb` only in the admitted variants.
Forced scalar checks the unsupported-host fallback implementation. The optional
`--historical-helper` control admits the real old helper's values but rejects
its SIMD admission. Replacing production with that actual old helper makes
the identical CI command fail with the required checked-dispatch owner named.
This guards restoration without a whole-program ISA increase. Windows clang-cl
and Linux GCC pass; helper admission is not game FPS. Native verification and
sustained race performance remain separate obligations under #155/#27.

### Screen capture deferral (#257)

Own-fork modular branch `codex/issue-257-screen-capture` and combined commit
`b7c1ff3f9c80246bcae85777264e972a8f73dab9` add explicit `RSX_CAP_SCREEN_ONLY` selection. The
curated port takes only the mode field, strict 0/1 parser, offscreen deferral
and checked backend initialization; the fork's separate late-presented phase
API remains outside this port. Default/raw diagnostic capture is unchanged.

A due screen capture remains due across empty/offscreen batches without
spending periodic or burst budgets. Capture indices remain monotonic, overlap
spends both budgets once, and maximum counts/stride behavior are preserved.
The normal menu/replay launcher explicitly selects screen mode and retains
the setting in launch identity. No Present, GPU wait or guest write is added.

The actual selector/event fixture retains raw-mode and overflow checks and
adds fourteen screen/parser/alias/burst checks. The historical disabled-mode
control reproduces offscreen-budget loss. The checker executes the actual
launcher capture/identity expressions in isolation and rejects omission of
the mode, without creating a native process. Windows full-backend syntax and
Linux GCC checks cover composition. Native fresh-present observation remains
a separate acceptance requirement; no race/FPS or performance gain is claimed.


## Exact native SPU call return boundaries (#270)

The bounded return-boundary correction starts on the toolkit fork:
`c06a3da36fff2d53d049c11bf8937f3ca89ce7cd`, with compiled-return controls
`a17a7df7`; both are integrated on the fork's `combined` branch. This selective
port keeps the curated policy interpretation, statistics/unwind and staged-span
rules. It publishes the emitted return before callee/dispatcher entry, restores
the enclosing boundary after drain, distinguishes a live return to LS zero, and
clears boundaries whose native caller has unwound. A matching explicit return
takes precedence over ordinary compiled rejoin. Existing fork prerequisites also
preserve the indirect target before overwriting an aliased link register and
mask wrapped guest links; no whole runtime replacement is used.

[Production checker](../scripts/check_spu_call_boundaries.py) compiles the actual
curated runtime and actual lifter emission. Windows and Linux pass 16 call cases,
16 real pre-change-emitter failures and 13 existing transition cases. Coverage
includes alternate links, indirect target/link aliasing, LS-zero returns,
registered/unregistered continuation PCs, enclosing boundaries and host FP state.
The canonical explicit-return queue regression fails before the curated priority
adaptation. The source audit runs the same checker on Windows and Linux.

The curated baseline intentionally differs from the toolkit baseline in two
pre-existing contracts, independently reproduced with main `8405b2a` runtime
sources: ordinary compiled rejoin queues the dispatcher, and nested-stop retains
STOP_BY_STOP with its existing unresolved-fallback diagnostic. The fixture
preserves those contracts and retains stderr; this does not establish complete
architectural stop/halt correctness.

[Separate-copy updater](../scripts/update_spu_call_boundaries.py)
converts only recognized generated call brackets, records hashes, refuses the
source path/existing outputs/unknown brackets, and is checked against the actual
fork emitter plus idempotency and rejection controls. Original private generated
trees stay read-only: run it as `python <tool> <input.c> <new-local-copy.c>` before
building from a separately prepared private SPU tree. The actual old curated
emitter is retained separately from the fork updater-equivalence control.

This port is preparation for native owned-job execution, not a measured speedup.
Original-US normal-route native acceptance is recorded below; experimental
owned-job admission (#269) remains outside the combined and game runtime.


The existing [native-leaf checker](../scripts/check_native_leaf_dispatch.py)
retains its original hash-pinned pre-port interpreter and compares 56 empty-
registry full-state/IRQ/FP/budget records. Its historical reconstruction reverses
only the separately covered call-boundary lines; production retains them.
Windows and Linux pass that comparison and reject the unsafe dispatch/environment
mutants and faulty TLS callback. This is not live owned-job IRQ/DMA acceptance.


Fork test follow-up `5995243b` (combined `3b8602c9`) adds a real interpreted
STOP before a live LS-zero return: the compiled caller continuation must not
execute. Windows/Linux now pass 17 production cases, reject 17 actual historical
emitter controls and preserve all 13 baseline transitions. This added control
passes the port without a production change; the suspected halt/return ambiguity
did not reproduce.


Fork follow-up `da924142` (combined `4eedf23b`) adds actual pending-event
interrupt delivery through the production drain/resolver, actual channel event
acknowledgement, and production-emitted IRET. A second case calls deeper from the
handler and returns by the real IRQ-frame longjmp, skipping the dead native
continuation. Both compare all 128 registers and full LS after deliberate handler
clobbers, verify cleared IRQ ownership, exact call/outer-return ownership and host
FP state. Windows/Linux pass 19 production cases, reject 19 real historical
emitter controls, and preserve 13 baseline transitions. These are authored CPU
transitions, not proof of all live owned-job IRQ/DMA behavior.

Original-US DX12 run `20261104T182435.860264Z`, EXE SHA256
`f624726a70f71ee7c53bba384c3df8d86a670a53a711817a479ac365ade2b051`,
completed all seven normal menu gates and once-only observed intro skip, reached
real race HUD, and stopped at the configured post-target observation boundary.
The last complete recorded 59.789187-second Present interval measured 1.88997385
successful API Presents/s. This is not a controlled speedup or stable30; buffered
CSV termination can lose its tail, so it is not final-process coverage. Original
menu assets are present, with dark boxes/shading defects still visible. Exact
EXE/PDB, private-copy generated inputs, captures, resources and qualified profile
are retained privately outside rolling runs. No shared generated input changed.


## Owned native job bridge (issue 269)

The default-off `SPU_NATIVE_OWNED_JOBS=1` bridge selectively follows fork
combined `f9771b5c` (modular `2b16c4e8`, IRQ correction `720a0df5`, tests
`80039698`, reference-fixture follow-up `725745cd`). It admits existing x86-compiled job bodies through the first
resident-code owner already identified by original-US full-span fingerprints.
Required `SPU_PM_INTERP=1` remains enabled; policy instructions and returns use
the curated interpreter. No Complete Edition addresses or legacy signature ABI
are imported.

The curated port preserves its existing per-instruction interrupt delivery,
IRET restoration, kernel services, statistics and unwind paths. Its adapter
honors exact native return boundaries and preserves genuine queued dispatch.
Policy continuations enter that adapter before legacy SMC microsteps; the
legacy default path is unchanged. Invalid/missing/overlapping ownership,
active IRQ state, enabled pending events, local/global budgets and observation
retain reference execution. The option accepts only unset/0/1.

[`check_spu_native_owned.py`](../scripts/check_spu_native_owned.py) compiles the
actual runtime and authored guest programs. Windows and Linux cover native
jobs, interpreted policy calls, real pending/queued IRQs, real MFC GET/tag
completion and owner retirement, full GPR/LS/status/event/FP parity, ownership,
observation and budget controls. Windows also exercises Clang musttail. Both
run required-PM-mode cases; disabling the bridge must fail positive native-call
admission. The actual pre-bridge runtime is an additional historical control.
The reference removes host ownership while retaining the policy namespace;
all guest instructions still execute through the real interpreter adapter.

Five SHA-admitted original pre-RdDec states, the unchanged generated PVS entry,
three controlled clocks and an independent full-architectural oracle passed
15 cases/495 original instruction positions through policy continuation 0x2AC8
with required PM interpretation. Host registries/pointers are reconstructed;
this is not full-job or complete external-state replay. Prior shared-error
controls establish the independent oracle's rejection behavior.

The existing native-leaf checker links actual option-reader definitions and an
aborting unexercised owned adapter for its disabled-mode tests. Its pinned
historical source excludes only the new bridge; the original digest and 56
full-state/IRQ/FP/budget comparisons remain unchanged. The separate real-runtime
owned checker exercises the actual adapter. Default call/IRQ controls also pass.

The bridge-only native run `20261104T220254.756292Z` reached original menus,
normal PLAY and an actual player/opponent/HUD race. Its exact-symbol suspended
profile sampled 44 generated job functions, including PVS and vehicle work;
the PVS subtree still entered the interpreter under a genuine native return,
motivating #277. The final intact diagnostic interval groups recorded about
1.72 successful API Presents/s. This is structural admission evidence and one
run's API cadence, not exclusive CPU attribution, scanout or a controlled gain.
Dark vehicle shadow boxes and shading defects remain; stable 30 FPS is unmet.


### Native job rejoin within an actual host call (#277)

Selective source: own-fork modular `fdc59c6d2f90cf2c48b297385c6f67efedbdeb6b`,
canonical combined `882f70b09c814f76d8613bdad76e9517058ec8d1`.
The PR276 native race profile positively reached PVS/vehicle functions, but the
PVS subtree returned to interpretation beneath a native call with a real return
boundary. That boundary previously disabled every nested owned-job rejoin.

`spu_interp_run_native_call` uses invocation-local permission for the actual
native frame/return; ordinary explicit-stop and budget APIs keep permission off.
The curated statistics/unwind and SIMD wrappers remain on both paths. Existing
required policy interpretation, IRQ/IRET handling, kernel-home exclusions,
first-owner/fingerprint invalidation, observer denial and global ceilings stay.
Owned-mode queued tails reaching the genuine native return stop before executing
a compiled caller continuation. There is no mutable TLS authorization or game
address exception.

Actual production controls reproduce one rather than two native callbacks before
the correction, and a forbidden compiled return before the tail correction.
Windows Clang and Linux GCC pass nested owned calls/tails, arbitrary inside-body
stops, invalid native-call frames/returns and a live native-call global ceiling,
plus prior ownership/IRQ/DMA/observer/default controls. Clang additionally tests
the actual musttail dispatcher. All six interpreter-related CPU checks pass on
both platforms: owned transitions, 19 production/19 historical/13 baseline call
cases, pinned native-leaf comparisons/mutants, execution observers, productive
IRET and 401 thread-reporting programs. The historical reference digest remains
unchanged; only this separately tested scope is reversed in its reconstruction.

Five original saved states, each under three controlled clock values, again pass
15 cases/495 instruction positions through policy 0x2AC8, using the unchanged PVS
function and an independent full-register/LS/PC/status/IRQ oracle. Fresh host
registries and uncaptured-channel failure boundaries limit that proof; it is not
whole-job replay.

Scoped candidate `e9b13d7` (native integration `e0bebeaf`) completed normal PLAY
in run `20261104T230007.349933Z`, EXE SHA256
`894e494e9168256b9bd2f25f573f5c4828bfc2a626e9995f054e648ec33589f2`.
Seven screen-gated normal inputs and one observed Sony skip reached original
menu art, the loaded bike and actual rider/opponents/HUD in presenting captures
34 and 40. The configured 120-second post-target guard ended the run; no
resource breach was recorded. Dark vehicle shadow boxes and shading defects
remain. The last 60 intact FPS-log groups contained 153 successful API Presents
over 60.063285 seconds reconstructed from rounded means (rounding bound
0.0000765 seconds): about 2.55 API Presents/s. The buffered CSV is incomplete.
This single run establishes neither a controlled gain nor stable 30 FPS.

That run has no CPU profile. Attempt `20261105T082302.995341Z` stopped at
the 4 GiB host physical-memory floor before the race sampler; its pre-target
cadence cannot establish race performance. #280/PR281 adds the
operator-requested explicit lower reserve.

Run `20261105T083057.978419Z` retained the same EXE and required PM mode,
using 1 GiB free physical/4 GiB free commit headroom. The automated normal-PLAY
target was acknowledged in presenting frame 39; a separately inspected frame
38 shows the player, opponents, timer, boost, lap and position. The configured
post-target guard stopped at 448.515 seconds, with no resource breach.
Two nonoverlapping, exact-PE/PDB-admitted suspended profiles collected
36,608 samples/12.046 seconds and 36,564 samples/12.047 seconds. They contain
115 and 129 generated job functions respectively. The generated module
manifest identifies `056ac0eea1a6/e12270` as PVS and `0c12886b2f86/e2100`
as constraints; the initial profile summary incorrectly called the latter PVS.
Neither has a sampled constraints-to-`spu_step` subtree; the earlier
bridge-only profile did. PVS still has interpreted subtrees: suspended
PVS-containing/with-step weights are 6.1656/0.3791 and 5.7019/0.5125,
versus 19.5788/14.4399 in the earlier bridge-only window. These are unmatched
structural samples, not exclusive CPU percentages or a controlled speedup.
They support the intended path change for observed samples, not universal
absence of fallback. Substantial interpreter
activity remains without a generated-job ancestor and needs active-task binding
before choosing the next typed rewrite. Audio and visibility also remain active.

The final 60 intact diagnostic groups, after both profiler windows, contain
189 successful API Presents over 60.051947 seconds reconstructed from rounded
means (rounding bound 0.0000945 seconds), about 3.15 API Presents/s, intervals
178.416--637.605 ms. This is one run's API cadence, not scanout or a matched
speedup. Graphics defects and the stable-30 goal remain open. Protected hashed
packets retain identities, captures, guards and both profiles outside rolling
run retention; no proprietary bytes are public.


## SPU discovery in execution coordinates (issue 283)

This selective integration comes from own-fork modular `9351f7060ade0c68b9cb31818e32f840db0f2e14`
and canonical combined `5c99615192221edb2b04bc01e5d20da147bf978f`.
It preserves the curated emitter, runtime, image ownership and required policy
interpretation. No upstream PR or title-specific toolkit exception is involved.

The ELF load bias now applies before decoding and discovering functions.
Relative branches, executable-segment addresses, ELF entry and section-defined
function symbols use the execution address space. Absolute instruction/table
values and absolute symbols retain their encoded LS addresses; undefined symbols
are not loaded entries. Raw/origin overrides and zero-bias behavior remain
separate. Moving discovered bounds afterward could discard valid absolute
continuations or bias them twice, leaving interpreted fallbacks.

`check_spu_load_bias.py` uses authored ELF inputs for immediate continuations,
relative/absolute branches, nonzero segment origins, sized/absolute/undefined
symbols, separate data pointer tables, raw compatibility and rejected invalid
options. Actual previous curated production successfully emits its source but
omits the authored continuation: the retained historical RED. Three real emitted
plain/interrupt-disable/interrupt-enable branches execute the restored native
entry through the production dispatcher. An independent expected GPR/LS/PC/
status/IRQ/FP state and a registry-isolated interpreter run agree. Existing
call-boundary controls retain actual pending-IRQ/IRET coverage; this authored
fixture does not claim live DMA/job or whole-game equivalence.

Focused fork discovery controls passed Windows, Linux and macOS; owned-job and
call-boundary workflows also passed. Two unchanged broader harness dependency
failures remain tracked in issue 284 rather than hidden or counted as passes.
The curated Windows emitted-code fixture passes with its real diagnostic/thread
support sources.

Private original-US regeneration retains all ten module identities, link bases,
entries and staged fingerprints, with zero unsupported instructions reported.
It restores 68 PVS entries (including the observed missing continuation),
89 vehicle entries and additional entries in the other modules. Former biased
seeds are removed; raw function counts are not a performance metric. Original
state regression passes 15 saved-state cases and 495 instruction positions.
These remain architectural controls with reconstructed host state, not full
job/DMA replay.

Full candidate EXE `a72249074563e2f231bdfffad2d81944969237f87f4baccabcf6c8b3dac5ac53`
reached normal PLAY, original bike/rider selection and actual race/HUD/opponents
in run `20261105T105047.441439Z`. It closed at the configured post-target guard
(307.860 seconds), without a resource breach. Earlier abnormal selection and a
one-module isolation observation remain recorded; this subsequent full-candidate
success means that comparison alone does not establish their cause. Existing
shadow/shading defects remain; this is not graphics acceptance.

A synchronous exact-symbol probe captured 85 real xform invocation pairs across
52 functions, with no reported changed reads, exclusions or errors. All 85
captured architectural exits agree with reconstructed scalar/vector native
execution and the production interpreter: GPR, full LS, PC, status, stop and
interrupt-enable. Host pointers/registries and FP environment are reconstructed;
this is no atomic DMA/IRQ or whole-job proof. Another 818 authored natural-prefix
comparisons agree under a deterministic fixture clock (262 explicit exclusions).
The game clock and original execution/completion behavior were unchanged.

The final 60 intact diagnostic groups contain 180 successful API Presents over
59.693455 reconstructed seconds (about 3.02/s). That interval overlaps suspended
stack profiling; it is not scanout, an unprofiled benchmark or controlled gain.
No speedup or stable 30 FPS is established. The measured async SPU thread remains
the next CPU-workload lead; per-thread CPU and inclusive stacks do not alone prove
exclusive frame cost or a critical dependency.

## Explicit DX12 validation control

Contributor [PR 290](https://github.com/robbe1912/motorstorm-mv-recomp/pull/290)
was ported author-preservingly to fork modular
`6ef27cc449478afb16d4fd65346782afe7ad36d7`, then canonical combined
`cf1027f302deaa990f9630f6e66f04441bb4f482`. It permits explicit `D3D12_DBG=0`
in either build while retaining unset defaults, assertions and normal error
handling. The fork and curated comments describe generic policy without an
unmeasured per-title performance claim. The actual fork backend compiled with
and without `NDEBUG`; this establishes compilation, not validation overhead.
The launcher records explicit validation and existing texture-profile settings
for the residency investigation in
[issue 291](https://github.com/robbe1912/motorstorm-mv-recomp/issues/291).
No toolkit PR was opened. Cache/lifetime changes and native performance
acceptance remain separate work.

### Bounded DX12 texture retention (issue 291)

The fork modular branch `codex/d3d12-texture-residency` ends at `6191470f`;
its lookup, budget, fingerprint, growth and required-wait changes are combined
in canonical `d090e2f6`. The curated port preserves its decoded DXGI field, checked void
PSO-retirement wrapper and per-draw descriptor implementation. It does not
replace the backend wholesale with a divergent fork snapshot.

The optional cache prefers empty entries, retains reusable entries while byte
and metadata headroom remain, then evicts unpinned least-recently-used entries.
Its target covers actual default+upload allocation footprints; indispensable
batch pins remain intact with explicit overage. Pins clear only after checked
GPU retirement. Allocation/map failures remain visible and fatal. Full XXH3
validates every uploaded top-level cube face using shared checked mip/face
addressing; unused mip gaps are not hashed. The vendored xxHash v0.8.3 header,
license and verified upstream blob identities are recorded in its provenance
file. This follows the pinned Mac cache/content-hash practice without importing
title-specific addresses or changing guest completion behavior.

The bounded GPU wait rechecks its own target fence after every event wake and
retains a monotonic six-second deadline; a stale notification cannot admit an
unfinished submission. Actual historical wait code fails the authored stale-wake
case. CPU lookup/budget/fingerprint checks exercise production code and reject
four/four/three mutants, plus the actual historical lookup and sparse-hash paths.
Full fork backend compilation passes checked and NDEBUG configurations.

Authored headless tests exercise actual uploader/retirement/resource bodies with
real RTX 3080 and WARP devices: RGBA readback, six cube faces, formerly unsampled
and later-face mutations, blocked and stale fences, pinned overage, byte trimming,
metadata growth preserving cached resources, and shader-visible 2D/cube SRVs.
Production SRV writing feeds two distinct 2D textures and all six cube directions
through a real compute shader while later uploads preserve recorded bindings.
The final RTX 3080 run reported zero validation messages/errors. Reference cache
and historical wait controls fail their specific contracts. Unrelated public
entry declarations become static only in the test copy for linkage; an unused
relocation diagnostic boundary aborts. Original game assets are not test inputs.

The curated GPU trial also passes against its actual checked retirement wrapper.
Native candidate `0198d03479a4fc3479a89d564902fc7fbed160145d92a7e72017deb37a9e5544`
with matched PE/PDB identity completed normal screen-gated PLAY in run
`20261105T230519.607489Z`: original menu frame 11, loaded bike/rider frame 25,
and actual player/opponents/race HUD frame 42 were inspected as completed
presenting backbuffers. Seven normal inputs and one observed Sony skip were
acknowledged. An additional inspected loaded-bike reference preserves the
existing threshold, checks, input sequence and race target; unloaded, distant
and wrong-menu captures remain rejected. An earlier failed navigation trial is
retained as a failure. Shadow rectangles and shading defects remain.

The configured post-target guard ended the run at 419.875 seconds without a
resource breach. Aggregate-only diagnostics admitted 299 complete texture
records: 27,973,970 calls, 453 misses/allocation pairs, 366 stale reuploads,
365,287 validated hits and no reported resource failures or clock errors.
Owned default+upload footprints peaked at 255,983,616 bytes under the selected
512 MiB target; no budget evictions or pinned overage occurred. Texture-call
wall totals were setup 1.102 s, lookup 14.056 s, checksum 6.897 s and remainder
2.653 s; these are not exclusive CPU/frame costs. The final report had zero
misses and 2,437 validated hits. Lookup scanning is now a visible cost.

The final 60 intact diagnostic groups contain 202 successful API Presents over
60.260426 reconstructed seconds (about 3.352/s, interval 183.674–616.115 ms,
mean-rounding bound 0.000101 s). No suspended sampler ran. Sequential matched
thread counters total 253.906 CPU seconds over 60.055 seconds; thread labels
were unavailable, so this packet does not assign named-thread critical costs.
These are single-run diagnostics, not scanout, an alternating matched gain or
stable 30 FPS. Native GPU phase timings and a controlled end-to-end improvement
remain unproven; the real-GPU fixture establishes functional queue/resource
semantics. The full performance and graphics goal remains open.

The retirement follow-up `6191470f` is integrated through the same canonical
combined branch `d090e2f6`. Mandatory resize, resource-reuse and readback callers
now abort visibly on a failed target-fence wait. The curated backend has ten
such callers; its checked void retirement wrapper remains unchanged. CPU
fixtures cover failure before and after capacity submission and preserve
recorded ownership when the wait fails, even with an otherwise completed fence.


### Sized-symbol internal SPU entries (#304)

Fork modular `c24c44f9` is integrated through canonical combined
`54d29d2e01d10e4dcb12c40d3d9a1f266d83ab03`. Discovery previously recognized
internal jump-table targets but then coalesced them into enclosing sized ELF
symbols, discarding native resume entries. Sized ranges now stop at the next
validated seed; instruction semantics and runtime admission are unchanged.

The authored sized-table regression fails actual previous discovery and a
full-symbol-overlap mutant. Actual emitted table handlers and sized immediate
continuations execute natively with positive counts and independent full GPR,
LS, return, status, interrupt-control and caller-FP expectations against the
production interpreter. Existing zero/raw/load-bias/symbol/data-table contracts
and the 19 production/19 historical/13 baseline call-boundary controls pass
locally. Focused fork Windows/Linux checks pass; macOS was cancelled before any
step executed, so no macOS pass is claimed. Separate inherited native-leaf
fixture failures are not reported as passes.

Private exact-original image analysis restores entries at LS 0x4080 and 0x7660
and changes detected partitions from 154 to 910. All 64 captured complete entry
spans match original bytes. Actual newly emitted prefixes agree with production
interpretation on captured GPR/LS/status/events and authored caller FP. The
0x7660 prefix stops at its genuine queued successor; 0x4080 stops visibly at
its first uncaptured callee, excluding lazy published PC and host bookkeeping
there. Image/LS pointers and RUNNING host-driver status are reconstructed for
both paths; this is instruction-prefix evidence, not full runtime-startup,
callee, IRQ/DMA, job, gameplay or speedup proof.

No proprietary input or generated code is committed. A private build regenerated
only embedded image2, preserving its original fingerprint/registration and the
other generated images, and was tested with PR303's separate readback-safety
baseline. Exact EXE `d15cced9ee749f5f5a2948da70afffedd2390fae6d061d414af996b3e6888c42`
and matching PDB reached normal PLAY, original menu/bike and actual race in
`20261106T170141.608555Z` (presenting frames 11/17/30/49; race timer advanced
00:10.32 to 04:00.28). It ended at its configured 402.297-second post-target
guard with no resource breach; shadow/ground/shading defects remain.

A bounded exact-symbol read-only probe observed 64 native entries each at
0x4080/0x7660, image2, no bad-context/errors/truncation/cleanup failure. This
proves those entries execute natively, not universal fallback elimination or
whole-job completion. The probe was detached before the unsuspended 60.0791s
CPU window: async 47.8594 CPU-s, MP3 PPU 43.2969, policy 42.7969, renderer
26.4688. Thread costs overlap and omit threads absent at window boundaries.
The last 60 intact diagnostic groups through nominal second401 recorded
329 successful API Presents over 59.857331 reconstructed seconds (5.4964/s,
115.040-355.418ms intervals; rounding bound0.0001645s, no missing groups).
This single trial is not scanout, matched performance evidence or stable30FPS.
#71's intermittent freeze and #27's full performance/graphics goal remain open.
## CPU-surface target fence prerequisite (#302)

The curated readback wait selectively carries fork modular
`49ac5d3f802c772e64313e7f5b448720d6d9bbef`, through canonical combined
`f77c7508b63e98850a9ac2aba3f4e1a31d0eb16b`. Its previous function was checked
against the preserved fork source before replacement. Other surface-copy,
request, generation and retirement logic is retained. A stale event wake is
rechecked against the actual target; failure, device removal, sentinel and
counter overflow remain visible errors under the existing 30-second bound.

Actual function-body CPU tests cover nine outcomes and reject single-wake,
omitted-sentinel and refreshed-deadline mutants. The authored headless GPU
fixture uses real RTX 3080 queue/fence/event objects with validation enabled;
the corrected wait and repeated reuse pass with zero validation messages, while
the actual historical body returns before its target and fails the assertion.
Whole backend checked and NDEBUG compilation also pass. These are protocol
controls, not a game speedup or a complete CPU-surface pixel/coherence proof.

Transactional snapshot transport and a held FIFO boundary callback are adopted
in the curated integration below, following CPU and GPU validation. The separate
inherited native-leaf workflow still fails linking its
unchanged fixture dependencies; this is tracked by #284 and is not reported as
a passing regression suite. The full native query remains draft PR303.

### Snapshot ownership and pending-work admission (#302)

Own-fork modular `codex/rsx-snapshot-admission` commit `e05383b0` and canonical
combined `d9ff5563` tighten the existing snapshot provider before game adoption.
The ownership helper rejects every intersecting second surface, including one
that overlaps only part of a requested range. Adjacent nonoverlapping surfaces
remain admissible. The provider returns unavailable while renderer state is
missing, a primitive is open or CPU draw records await normal submission.
Existing recorded-write failures remain visible.

Both historical production bodies fail their new authored controls. Ownership
checks reject five source mutants. The actual provider-body preflight checks
reject three more while preserving destination bytes and copy counts on
unavailable results. Transport, held-FIFO and target-fence CPU controls also
pass. Complete fork backend compilation passes checked and NDEBUG modes on
Windows. Focused modular and combined workflows pass on Windows, Linux and macOS.
These establish CPU protocol and compilation gates. The GPU checks below extend
this evidence.
The original query remains the reference for the curated integration below.

### Snapshot GPU producer validation (#302)

Own-fork modular `a7397e95` on `codex/rsx-snapshot-gpu-validation` and canonical
combined `b4d031b6` add `tools/test_rsx_snapshot_gpu.py`. The headless fixture
compiles the complete production CPU-surface service, snapshot transport and
packing code against an authored D3D12 producer and renderer-owner thread.
Nonzero GPU writes exercise dirty copy/clean reuse, a blocked queue with a stale
event, pitch padding, partial aliases, renderer admission, target resize and
retirement. Four readers issue 128 concurrent requests. Four further requests
queued before dirty-target retirement return unavailable with intact outputs;
previously returned snapshot bytes remain intact after retirement.

Hardware RTX 3080 and D3D12 WARP runs pass with zero validation messages.
Recorded-write errors, forced device removal and unsupported formats remain
visible failures. Three real-source mutants lose dirty copy, clean-generation
tracking or the correct byte channel and fail the result oracle. Windows CI
runs WARP; Linux and macOS retain the CPU protocol controls.

The fixture schedules known closed boundaries. The actual FIFO protocol has
separate controls; combined game FIFO/GPU execution, guest-resource identity
and full-query admission remain required before replacing original readbacks.

### Mixed CPU and GPU snapshot ranges (#302)

Own-fork modular `ba99a491` / fixture correction `ab63c108` are integrated as
canonical `7150bdc1` / `8926e0b4` and selectively adopted here. Each requested
range intersecting a live target retains full containment and unique-view
checks. A batch can include independent GPU targets and mapped CPU ranges,
including bytes flushed by normal target retirement. The renderer synchronizes
each selected GPU target once and stages every range through checked process
memory reads. Unreadable or short reads reject the transaction. Callers retain
their source allocations throughout the request.

The full provider passes RTX 3080 and WARP controls for nonzero mixed ranges,
two independent GPU views, inaccessible and partially readable memory, retired
CPU data and concurrent requests. Thirteen source mutants are rejected. The
retirement fixture waits for producer GPU completion before releasing its
resource, matching the backend's normal lifetime ordering. Transport, FIFO,
ownership, preflight, scalar-profile and checked/NDEBUG backend controls pass.
Actual game-query admission and matched gameplay timing remain verification
requirements.

### Curated snapshot runtime integration (#302)

The game overlay selects transactional transport from fork `e7a21c4c`, held-FIFO
publication from `5a74c6df`, provider `711006ab` / combined `958c0804`, and the
admission corrections above. Its reviewed reference is canonical `b4d031b6`.
Renderer initialization installs the provider. Snapshot requests enter the
renderer queue and run under the held FIFO callback after normal draining,
with open-primitive, queued-draw and alias admission checks. Dirty copies retain
the checked GPU fence and original layout conversion. Shutdown rejects pending
requests with intact caller destinations.

Curated checks compile the vendored transport, FIFO function, ownership helper
and full provider against authored fixtures. Hardware RTX 3080 and WARP pass
the nonzero producer, concurrency, retirement and error cases above with zero
validation messages. Existing scalar-read and request-profile controls cover
normal completed-batch service alongside the new queue protocol. Linux and
Windows CI run CPU controls, and Windows also runs WARP.

GetDepth continues through its retained original implementation. A game caller
still needs authenticated allocation/view identity, the actual combined FIFO
and GPU chronology, original/native parity and normal-PLAY timing before using
this provider to replace its scalar reads. Stable 30 FPS and graphics acceptance
remain separate requirements.

### Snapshot admission observations (#302)

Own-fork modular `677a5ee8` plus fixture correction `0682b7d8`, assembled in
canonical combined `8f40d59f` plus `2c06f067`, add bounded observations under
the existing default-off `RSX_CPU_SURFACE_PROFILE` selection. The renderer
owner records primitive/draw state, actual requested ranges and candidate
pitch-backed extents/generations immediately before admission. Sequence IDs
join at most 64 observations to returned statuses, with an explicit cap.
Admission, copies, synchronization, errors and caller destinations retain
their existing behavior.

The actual provider fixture verifies default-off silence, exact metadata,
paired statuses, missing/open/pending-draw states and the cap. Three further
source mutants lose the trace, corrupt pitch or repeat the cap while retaining
original output correctness. Hardware and WARP controls retain the three
existing GPU-data mutants. Scalar-profile fixtures declare the new dependency
explicitly. These diagnostic observations still require actual game evidence
before selecting an ownership or publication correction.

### Snapshot submission of completed records (#302)

Own-fork modular `42ef095f` plus declaration correction `1d7baade`, assembled
in canonical combined `8e0eafcf` plus `316f6ec6`, submit completed CPU draw
records through the existing nonpresenting capacity path at a closed held-FIFO
boundary. The curated backend retains its checked pre/post-submission GPU
retirement. An open primitive retains its pending records until closure.
Snapshot requests also record their actual client thread identity.

The GPU fixture compiles the actual submission and retirement helpers with
authored render ports that produce real nonzero D3D12 data. It verifies one
completed batch, restored presentation state, open-primitive admission, and
snapshot queue preservation during completed-batch scalar service. Hardware
and WARP retain zero validation messages and reject ten source mutants,
including omitted submission, submission during an open primitive, accidental
presentation and missing requester identity. Combined in-game resource/view
identity, coherent lifetime and native-query performance remain acceptance
requirements.

### Fused VMX projection dependency (#302)

The curated lifter routes `vmaddfp` and `vnmsubfp` through the existing fork
`runtime/ppu/ppu_vmx.h` module from `12158c45`. This preserves fused binary32
rounding, operand encoding order, big-endian lanes, destination aliases and
VSCR non-Java denormal handling. The module is copied exactly from canonical
combined `3df23866`. Its focused regression was published modular `d8dfc805`
and cherry-picked into that combined commit.
After the merge of `main` (commit `57eda4b`, "perf(ppu): vectorize lifted VMX
float ops") the lifter emits `ppu_vx_madd` and `ppu_vx_nmsub` for these two
opcodes. They used separate multiply and add; they are fused again since
"PPU float results that match the console" below. `check_ppu_vmx_float.py` covers
that emission. The lifter no longer includes `runtime/ppu/ppu_vmx.h`. The
merge removed that header and `check_ppu_vmx_fused.py` from this repository,
because no code used them. `check_deformation_projection.py` keeps the exact
fused oracle for the native projection.

The actual emitted instructions pass 2,304 authored vectors against an exact
rational binary32 oracle under nearest-even rounding. Three mutations cover
unfused arithmetic, the wrong addend and disabled denormal handling. Windows,
Linux and macOS focused CI pass. The historical curated emission fails 528
lane comparisons. A private pinned projection case wraps to 0.0 with that
emission and to the expected 1.0 with the fused helper. Gameplay adoption of
the corrected projection requires private regeneration or a native transform
binding. Existing native-query runtime evidence retains its generated
TransformPoint dependency.

### PPU lifted-function lookup prerequisite (#302)

The selective PPU registry lookup carries only the public API from fork modular
`b69ce0cc` plus `a090402f`, assembled in canonical combined `e44c7d58` plus
`f38287ad`: public
`ps3emu/ppu_function_registry.h`, the matching registry query, and its type
alias. It deliberately leaves the generated function table and all existing
dispatch behavior unchanged. The API declares the existing quiescent registry
replacement operation and obtains the exact registered lifted entry before a
caller replaces it; lookup returns zero for a missing address or null output,
and preserves the caller's output on a failed lookup. Installation and lookup
are explicitly quiescent-only with respect to guest dispatch.

This is a generic prerequisite for an opt-in exact-fallback shadow observer;
no native query replacement, view provider, synchronization bypass, gameplay
run, or performance claim is part of this overlay. The fork's POSIX
dispatch-depth fixture covers lookup, replacement and failure semantics. On
the Windows integration host, the real vendored PPU loader compiled as x64
clang-cl with a generated smoke header; the POSIX/ucontext fixture was not
runnable locally.

## Havok PPU worker count switch

The game starts two PPU threads for the Havok step
(`HavokSystem::NUM_PPU_THREADS`, `0x10066030`). The main thread waits 24 to
30 ms per frame for that step. An opt-in switch raises the count of workers.
The switch is a game-side binding of the lifted function
`hkMultithreadingUtil::initMultithreading(hkWorld*, int)` (`0xA01220`) to
`src/motorstorm/havok_threads.cpp`. The binding is `HAVOK_THREADS` in
`scripts/native_game_binding.py`. The SHA-256 of the lifted body is
`9a263a15562ae116cbd6d9c252383733477e82c9811a7f8b7f27bc74622e443e`.

The switch needs no change in the fork or in `vendor/ps3recomp`. It has no fork
hash. The extra workers are ordinary guest threads. The runtime creates them
through the HLE `sys_ppu_thread_create` in
`vendor/ps3recomp/runtime/syscalls/sys_ppu_thread.c`. Each thread has a stack of
256 KiB and priority 100. The guest clamp and the worker array of 6 entries set
the limit to 6. Each worker takes 1,500,016 bytes from the Havok heap of
17,039,360 bytes.

`python scripts/check_havok_threads.py` covers the launcher lines, the
registration, the hook (14 cases, 16 mutants) and the identity of the lifted
body. `python scripts/check_runtime_profile.py` covers the launcher option.

Measured result: none at the time of writing. No run with more than two workers
exists. `docs/OPERATIONS.md` describes the switch.

## SPU job dump

`SPU_JOB_DUMP=<image>:<entry>[:<max jobs>[:<every n-th job>]]:<directory>`
writes one file for each job of one SPU image. A file holds the local store
at entry, each exit from the image span with the local store of the last
exit, and the bytes of each DMA transfer in time order. The dump is the
input of the oracle for a native port of a job. The dump is off by default.
Without the switch the runtime writes no file.

The change is in the fork, branch `codex/spu-job-exit-dump`, from `combined`
`79e7bb4c`:

| Commit | Content |
|---|---|
| `8508e3d515` | `runtime/spu/spu_job_dump.h`, `runtime/spu/spu_job_dump.inc`, the probe hook in `spu_native_owned.h`, the DMA hook in `spu_dma.h`, the include in `spu_channels.c` |
| `77a292d500` | `tests/check_spu_job_dump.py`, the fixture and the reader |
| `c8e77d42` | The writer zeroes bytes 52 to 63 of each DMA record (game `633319d4b7`). The fixture starts the record buffer dirty. |

The copy in `vendor/ps3recomp/runtime/spu/` holds the same two new files and
the same three hook lines. The `mfc_do_transfer` of the copy has one more
parameter, `tag`. The hook line does not use it. The record format is in the
comment at the top of `spu_job_dump.inc`.

`python scripts/check_spu_job_dump.py` builds the fixture
`scripts/fixtures/spu_job_dump_harness.c` two times. One build calls the DMA
hook directly. The other build sends each transfer through the production
`mfc_do_transfer`. The check compares the files of four modes with the
scenario of the fixture. It rejects 28 mutants of the production files.
`python scripts/spu_job_dump.py <directory>` prints a summary of the files.

Measured result of the dump (run `20261124T154552`, exe `9442ae4ddb4efd65`,
PVS job `210:0x16270`, 96 jobs): the reader rejected each file before the fix
of `c8e77d42`. Bytes 56 to 63 of each DMA record held `CD`, the fill of new
heap memory of the debug CRT. The fixture builds without that CRT, so its
buffer was zero by chance.

Facts from the 96 files after the fix was read with a local parser:

- The jobs ran 2.2 to 3.1 s after launch, in the title scene, not in the race.
- Five host threads ran them. The `spu` field of the header is 0 for each
  job: each SPURS policy context starts with SPU id 0
  (`runtime/spu/spurs_policy.c`). The host thread id tells the lane.
- Time from the entry to the last exit point: median 0.61 ms, mean 0.75 ms,
  minimum 0.30 ms, maximum 2.52 ms. The dump adds an unknown small cost.
- Each job has 7 exit points and 2 DMA gets from inside the image span. The
  other DMA records come from the policy module. 1,661 records stand after the
  last exit point: a job stays open until the next entry on its lane, so the
  reader must cut the DMA stream at the last exit point.
- The close time of a job is 12 to 168 ms after its entry. It is not the
  duration of the job.

A dump of jobs of the race needs `every n-th job`, because the title scene
makes about 100 jobs a second: `--job-dump 210:0x16270:400:50:<directory>`.

## SPU lane print gate (step 0)

The SPU lane hot paths printed diagnostic lines in each default run. The
clean run `20261125T001941.414142Z` wrote these lines to the host error
stream (`native.err`): 11,384 `[WAIT] semaphore`, 6,753 `[taskset] built`,
6,753 `[spu_workload] dispatch`, 6,752 `[spu_workload] async` and 4,096
`[spurs-pm] DMA`.

The change is in the fork, branch `codex/spu-ls-gate`, from `combined`
`79e7bb4c`:

| Commit | Content | Game |
|---|---|---|
| `f46b0f51` | One gate for the probes of the local store accessors and `spu_lane_trace()`. The game carry also gates the policy-module line kinds that exist only in the copy. | `dbab5e08e7` |
| `a70022e3` | The fork test of the gate | None |
| `dbcaa471` | Five more line kinds behind `spu_lane_trace()` | `10d08c5403` |
| `aeb050e6` | The fork test uses the fixture of the game check | None |
| None | `scripts/check_spu_lane_trace.py` and `scripts/fixtures/spu_lane_trace.c` | `5d88051dd3` |

`spu_lane_trace()` reads the environment variable `SPU_LANE_TRACE` one time
for the process. The variable is on when it is set, not empty and not `0`.
The default is off. Nine line kinds are behind the gate: `[pm-fetch]`,
`[spurs-pm] poll`, `[pm-fill]`, `[modspan-w]`, `[spurs-pm] DMA`,
`[taskset] built`, the `[spu_workload] dispatch HIT` and async `RETURNED`
lines, and `[WAIT] semaphore_wait`. Error lines, halt lines, `[pm-end]`
lines and `[svc-fail]` lines do not use the gate.

`SPU_NATIVE_OWNED_MISS_LOG=1` turns on the miss counter of
`spu_native_owned.h`. While it is on, each host thread that runs owned SPU
code writes one `[spu-miss]` line per second with a miss. The line holds
the misses of that second by image id and by cause: `gate stop <reason>`
for a stop of the gate, and `no lifted entry <pc>` for a target without a
lifted function. The default is off. The path then has one predicted
branch on the dispatch to the interpreter.

`g_spu_ls_gate` holds the armed probes as bits: `SPU_LS_LOWREAD`,
`SPU_SMC_WATCH`, `SPU_LANE_TRACE` and `SPU_LS_WATCH`. The accessors
`spu_ls_read128` and `spu_ls_write128` test the gate with one load and one
predicted branch. An armed probe runs out of line with its old code.

`python scripts/check_spu_lane_trace.py` builds the fixture with the
production runtime. It runs 10 environment cases and rejects 21 mutants.
The cases cover the nine line kinds with the trace off and on, the byte
rule of the two accessors at addresses 0, `0x3FFF0`, one address above the
mask and one unaligned address, and each armed probe.

Measured result: none. No run yet.

## SPU owned gate diet

The change is in the fork, branch `codex/spu-gate-diet`, from `codex/spu-ls-gate`
`aeb050e6`:

| Commit | Content | Game |
| --- | --- | --- |
| `1bdafaa4a1` | plain thread-local reads in the owned gate | `a4331f0368` |
| none (game only) | check of the gate stop list | `214b45b5fb` |

The three environment readers of the owned gate keep their names in
`runtime/spu/spu_channels.c`. Issue #373 replaced their thread-local option
words with plain process-wide globals in `spu_native_owned.h`
(`SPU_GATE int`). Each reader checks its cached global first, reads the
environment once, and stores the option value plus one through an atomic
exchange (`spu_owned_word_store`). The inline readers `spu_owned_jobs()`,
`spu_owned_observed()` and `spu_owned_image()` load those globals without
thread-local indirection.

In `runtime/spu/spu_drain.c`, `spu_task_launch_check` reads `SPU_EXITTRACE`
and `SPU_NO_LS0_END` once into a cached process-wide flag word
(`s_launch_flags`). The `t_recent` ring write and `s_et` exit-trace ring run
only when `SPU_EXITTRACE` selects an image. Behavior with either option set is
unchanged.

`spu_native_owned_run_ok(ctx, pc)` holds the stop list of the gate. The job
dump probe is its first statement. `spu_native_owned_can_run(ctx, pc)` is
`spu_native_owned_policy(ctx) && spu_native_owned_run_ok(ctx, pc)`. The drain
loop in `runtime/spu/spu_drain.c` tests the policy one time per iteration and
then tests `spu_native_owned_run_ok`. The interpreter (`spu_interp.c`) and the
dispatch site use the inline readers through `spu_native_owned.h`. The
generated guest code did not change.

The gate still stops the lifted code for a watch list (`SPU_LS_WATCH`), the
low read probe (`SPU_LS_LOWREAD`), self-modifying code (`SPU_SMC_WATCH`), a
pending interrupt and the interrupt state, a pc outside the owner, an owner of
another image, and each observation option. The job dump probe runs before the
stop list.

`python scripts/check_spu_gate_diet.py` builds `scripts/fixtures/spu_gate_diet.c`
with the production runtime. It runs 26 production cases and 24 mutants. Each
mutant removes one stop test, inverts the policy test, breaks process-wide word
sharing, or breaks the `SPU_EXITTRACE` / `SPU_NO_LS0_END` gate; each mutant is
rejected. No mutant removes the range test of the pc alone, because the owner
walk holds the same bound when the policy service is off.

Measured result: none. No run yet.

## SPU jobmod hash cap

The change is in the fork, branch `codex/spu-gate-diet`, from `codex/spu-ls-gate`
`aeb050e6`:

| Commit | Content | Game |
| --- | --- | --- |
| `092b2ce6d5` | name the bursts that the jobmod hash needs | `404225ca3d` |

`runtime/spu/spu_jobmod_identity.h` adds `stage_burst_kind(base, lsa,
header_identity)` and the three kinds `STAGE_SPAN_LEGACY`, `STAGE_SPAN_PENDING`
and `STAGE_SPAN_DATA`. The block `spu_stage_accumulate` (game only, in
`runtime/spu/spu_channels.c` between the staged jobmod identity markers) uses
the kind in header mode (`SPU_JOBMOD_HEADER_FNV=1`):

- A burst with the marker `0xC0DEC0DE` at offset 0x20 and its link base at
  offset 0x28 is hashed as before. Its legacy key covers all bytes of the burst.
  Its header key covers the declared image size.
- A burst with another first 0x20 bytes is data. It is not hashed and it offers
  no key.
- A burst that starts with fewer than 0x30 bytes waits for 0x30 bytes. The
  bytes that landed are hashed after the sort.
- Header mode off: no change.

The identification did not change. Each registered key is the FNV-1a-64 hash
of `raw[:image_size - 0x20]` of the image. The replay of the 395 jobs of the
job dump `pvs-race` gives the same keys before and after the change:
`registry jobs=395 same_identification=395`. The hash covers 17,053,200 bytes
after the change and 34,220,720 bytes before the change in that dump.

`python scripts/check_spu_dma_hash.py` runs 18 synthetic cases and replays the
job dump. It rejects 10 mutants, among them a wrong image size field, a header
of another link base, a sort before the header lands, a byte order that is
turned, and a mode that is ignored. `python scripts/check_spu_jobmod_identity.py`
passes on the new block.

## Async SPU task thread pool

`runtime/spu/spu_task_pool.h` carries the POSIX pool from
sp00nznet/ps3recomp#733 (`6f88eec1`, MIT) and adds a Windows half with an
SRW lock, a condition variable and `CreateThread` (stack reserved, not
committed). `spu_workload.c` uses it on both platforms when
`PS3RECOMP_SPU_TASK_POOL=1`; otherwise each async task keeps its own new
thread. The no-queue rule is #733's: a task is handed to the pool only when
more pool threads are idle than tasks are queued, so a task that waits for
another can never be queued behind it. Pool threads carry thread-local state
from one task into the next, which is why the pool is opt-in.

`python scripts/check_spu_task_pool.py` audits the wiring and the launcher,
then compiles and runs #733's reuse, no-queue, stress and retirement cases on
the host platform, with header mutants that must fail.

## Held SPU float controls (#338)

Fork branch: `review/spu-float-held`,
[draft runtime PR #18](https://github.com/robbe1912/ps3recomp/pull/18).
Fork port: `376f4efcbd20487f51275dc47fb1ea804842cb6d`.
Host-token follow-up: `9d631ce6a091191aa020ab487f8fe2c1504d8a9a`.
Its prerequisite, `07769db067a0c284a7ee76dbf146adb5f4f98657`,
encodes three comment characters as UTF-8 and keeps CRLF.
The encoding changes no code and grows the file by four bytes.
Game source commits: `0c4043c77d82f655eb4ebf96adb35cffbac3f1b1`,
`40451bbc0f1748959eca5f0c572c50018f423bfe`
and `d3004f587e1cf62bb8f8286a0939a990e3cbb1bb`.

This selective port holds SPU controls during a float scope. The outermost
entry records caller controls. Nested entry keeps that record, even after
controls change. Host arithmetic switches controls only inside an active
scope. `spu_run_with_halt` holds one scope over the whole run. A halt or a
reset landing stays inside that scope and needs no restore. The run
restores both MXCSR and the scope state when it returns.
The fork keeps its integer conversions, comparisons and extended-range
helper semantics. The game keeps its existing curated helper semantics.

`scripts/check_spu_float.py` checks exact-rational scalar/SIMD values,
host arithmetic, nested controls and the scope of the run: the entry, the
drain chain, the halt and reset landings, the resumed code and a nested
run. It rejects six scope mutants and two landing mutants.
The fork's `tools/test_spu_float_scope.py` checks actual helpers and five
scope mutants. Its existing exact-rational oracle passes 36,816 helper lanes.
These checks need no private input and do not cover SPU FPSCR status flags.

Measured result: none. No run yet.

## SPU SIMD helper forms

Fork branch `codex/spu-simd-helpers` (base `b60efa02`), one commit per
helper family: `0046b013` (rotqby, rotqbyi), `eb6d0b11` (cwd, cwx),
`1876da97` (shufb), `192ce3d5` (fm), `57f2e4f8` (local store quadword swap).
Game commits, in the order of the carry: `86e753a71d` (local store),
`9914fbf8aa` (shufb), `1ab4585a32` (rotqby, rotqbyi, CMake option),
`cf3d931112` (cwd, cwx), `302f168356` (fm), `2be34c4ea9` (build switch
`--no-spu-simd`), `0a1786acd8` (oracle).

The lifted SPU units compile with SSSE3 enabled. The build switch
`SPU_SIMD=1` selects these x86 forms in `runtime/spu/spu_helpers.h`,
`runtime/spu/spu_shuffle.h` and `runtime/spu/spu_context.h`:

- `rotqby` and `rotqbyi` are one byte shuffle with a constant control vector
  (SSSE3).
- `cwd` and `cwx` are one constant load. The result depends on bits 2 and 3
  of the sum only (SSE2).
- `fm` is an integer SSE2 form of the four lanes: no branch, no
  floating-point instruction, no change of MXCSR.
- `shufb` calls the SSSE3 form as plain inline code: no CPUID test and no
  target attribute in a unit with SSSE3.
- `spu_ls_read128` and `spu_ls_write128` swap the quadword with one byte
  shuffle (SSSE3). The M42 bridge of `spu_ls_write128` is unchanged.

`rotqbybi` keeps its scalar body. A unit without SSSE3 gets the SSE2 forms
only. The SPU runtime units of the vendor build with `-msse4.1` and get
every form. Game sources outside the lifted SPU units that include the SPU
headers compile without SSSE3. `SPU_SIMD` undefined or 0 keeps every scalar
body. The existing check scripts define no `SPU_SIMD`, so they see the old
code. The forms need SSE2 and SSSE3 only: no FMA3, no AVX.

The fork uses the feature macro of the unit as its gate (`__SSSE3__`,
`__SSE2__`). `SPU_SCALAR_HELPERS` and `SPU_SCALAR_INT` are the off switch of
the fork. The vendor files differ from the fork files, so each carry is a
port by hand.

`scripts/check_spu_simd.py` compares each form with the scalar body of the
same tree. Each helper has more than one million cases, with random vectors
from a fixed seed. The driver covers the complete small input spaces
(rotqby, rotqbyi, rotqbybi, cwd, cwx, every shufb selector byte with bit 7
set and clear), the edge classes of `fm`, and an independent model for each
helper with a small definition. The vendor tree passes in four builds and
the fork in three. The check rejects 16 planted mutants per tree.
`scripts/check_spu_float.py`, `scripts/check_spu_shufb_dispatch.py` and
`scripts/check_spu_lane_trace.py` pass with `SPU_SIMD` undefined.

Measured result: none. No run yet.

## SPU float fast forms

Fork branch `codex/spu-float-fast` (base `57f2e4f8` of `codex/spu-simd-helpers`),
one commit per helper family: `100d3c8c` (`fa`, `fs`), `24a10038` (`fm`),
`75d19cc7` (`fma`, `fms`, `fnms`), then `328ec93a` (inline FMA3, no input
test). The game carries these four commits in this order: `b567a4a914`,
`4705cebbd8`, `bacaed8389` and `8525086c8a`. `b567a4a914` also holds the
build option, the oracle and this documentation. Fork commit `e0afc08e` gives
`fnms` its own FMA3 function (`spu_sf_fast_fnma`). The game carries it in
`f74b8a5f39`, the commit that also carries the miss counter;
`temp/spufloat/carry_fnms/CARRY.txt` holds the hashes.

`spu_fa`, `spu_fs`, `spu_fm`, `spu_fma`, `spu_fms` and `spu_fnms` have an x86
fast form in `runtime/spu/spu_float_simd.h` and `runtime/spu/spu_helpers.h`.
Inside a float scope the fast form is two x86 operations with no call: the
operation (`addps`, `subps`, `mulps` or `vfmadd`) and one `addps` with `+0`.
The result is equal to the result of the earlier path for every input.

The fast form takes a call only when all these tests hold:

- The scope is active (`g_spu_sf_simd_scope` is not 0).
- A probe of two operations shows that MXCSR rounds toward zero, flushes
  results to zero (FTZ) and treats denormal operands as zero (DAZ).
- No result lane has a magnitude of `0x7f000000` or more. An input with
  exponent field 255 gives a host result of this range (infinity or NaN), so
  the same test sends these calls to the earlier path.

Each other call takes the earlier path in an out-of-line cold function:
`spu_sf_simd_binary`, `spu_sf_simd_fused` and the scalar loops.

SPU rules that the fast form keeps:

- Exponent field 255 is an ordinary binade on the SPU and holds infinity and
  NaN on the host. These inputs take the earlier path, so no result of a
  host infinity or NaN leaves the helper.
- A zero result has sign plus. The fast form adds `+0` in the float domain.
- A denormal operand is zero and a denormal result is zero (DAZ and FTZ).
- `fma`, `fms` and `fnms` round one time. FMA3 is used only when
  `spu_sf_simd_enter` has admitted it by CPUID and XGETBV
  (`g_spu_sf_simd_scope == 2`). Scope value 1 keeps the earlier path.
- No unit compiles with `-mfma`. `spu_sf_fast_fma` holds the FMA3 instruction
  in inline assembly.

The probe raises the underflow and inexact flags in each fast call in the mode
of a scope. A call that takes the earlier path after the operation can also
raise the overflow or invalid flag. `spu_sf_simd_leave` restores the complete
MXCSR of the entry. The probe does not test the six exception masks. Game
code that writes MXCSR keeps the masks set.

The build option `PORT_SPU_FLOAT_FAST` (ON) defines `SPU_FLOAT_FAST` as 1 or
0. The identity key of the launch record is `spu_float_fast`. An undefined
`SPU_FLOAT_FAST` selects the fast form. The fast form needs clang or GCC.
With plain MSVC it is off. The vendor gate does not depend on `SPU_SIMD`.

The vendor files differ from the fork files, so each carry is a port by
hand. Differences kept:

- The gate has no `SPU_SCALAR_HELPERS`.
- `spu_fm` stays one line with the macro `SPU_FM_FAST`. The override comes
  after the block that defines the macro.
- The fallback of `spu_fm` is `spu__fm_rest` (fork: `spu__fm_slow`).
- The fallbacks call `spu_sf_add`, `spu_sf_mul` and `spu_sf_madd`. The fork
  calls its `_ref` forms.
- The comments of the two headers differ.

`scripts/check_spu_float_fast.py` compares each helper with the earlier path
of the same tree and with the exact-rational model of
`scripts/robbe_float_oracle.py`. Each build makes 7,688,212 calls. Each
helper gets 1,048,576 random vectors with a fixed seed (1,114,112 for the
fused family), each special value in each lane position, denormal inputs and
results, signed zero, infinity, NaN with payload and sign, six changed MXCSR
modes, calls outside a scope and a scope without FMA3. Measured on 2026-11-26
(`temp/checks/spu-float-fast-1795653852845054600`): the four builds of the
game tree pass, and the check rejects 21 planted mutants there. The four
builds of the fork tree at `e0afc08e` pass. On that tree the check rejects 17
mutants: five mutants changed one FMA3 function only, and `fnms` calls the
second function there. These five mutants now change both functions. With
these anchors, measured on 2026-11-26
(`temp/checks/spu-float-fast-1795667579729197600`): 8 builds pass and the
check rejects 42 mutants. `scripts/check_spu_float.py` passed with the six
files of `8525086c8a` before this carry
(`temp/checks/spu-float-1795648822468345900`), and with the files of
`f74b8a5f39` after it (`temp/checks/spu-float-1795667630249568300`).

Measured result: build `f7d90152` (tree `ppu5` with this carry and with the
miss counter of `f74b8a5f39`) against `338a9175` (tree `ppu5` without them):
three race runs each, race time 25 to 105 s. Median 87.5, 85.0 and 90.7 ms
against 93.9, 94.7 and 89.6 ms; p95 133 to 136 ms against 145 to 166 ms.

## PPU lifter: executable sections and ELF names

The first PPU tree (10 units, lifted 2026-10-07 to 2026-10-11) holds
`func_00010200` and 26,350 label comments. The documented command with the
game lifter file produced neither. Two runs of the regenerated tree stopped
at the boot:

- `bl 0x10200` (the start of section `.init`, called by `__init`) was dropped
  as `/* bl -> non-code 0x00010200 */`. The executable window of the game
  file is the span of the function list, and that list starts at `0x10210`.
- The function names were missing, so `setjmp` and `longjmp` got no C++
  lowering.

The game carries two fixes of the fork in `tools/ppu_lifter.py`. The game
file is a curated copy (no fork revision is byte-identical), so the carry is
a patched file and not a cherry-pick.

- Fork `59d35b7ef646` (2026-10-20, branch `combined`): the lifter admits each
  call target in an executable section of the ELF.
- Fork `9acbd17162d7` (branch `codex/ppu-lift-call-targets`): the lifter reads
  the `STT_FUNC` names from the ELF symbol table, and it stops when a lifted
  `setjmp` or `longjmp` gets no lowering.

Two oracles prove a lifted tree. `scripts/check_ppu_lift_coverage.py` (game
commit `c9fce88cec`) fails on a dropped call and on a missing lowering.
`scripts/check_ppu_jumptables.py` (game commit `35a8a3d`) fails on a jump
table that the lift did not emit. The first tree fails the second oracle with
14 gaps: one of them caused the Havok worker freeze.

A lift with the carried file gives 34,219 functions. Each function has the
same text as in the first tree, with two classes of change: 1,204 functions
use the fused VMX form (game commit `143cb3d`), and 14 dispatchers use a
switch in place of a table-less jump. The first tree also holds hand-patched
probe lines (`bike_probe_entry`, `havok_record_raw_oct10`). The carried
lifter does not emit them.

Fork commit `f5757561` (max-end tree for overlapping tails) is not carried.

Measured result with the regenerated tree: every run has 0 `unresolved
indirect call` lines. The race frame time did not change against the first
tree (exe `87f5f3c3ca97ca6e`, three runs, median 91.3 to 94.0 ms).

## Whole-vector vperm, vmaxfp and vminfp in the curated lifter

Game source commit: this branch. `vperm` was emitted as a 16-iteration byte
loop, and `vmaxfp`/`vminfp` as four byte-swapped scalar lanes with explicit NaN
and signed-zero rules. They now call `ppu_vx_perm`, `ppu_vx_max` and
`ppu_vx_min` from the source preamble, with the same results:

- `vperm` selects `(vA||vB)[vC[i] & 31]` on the raw big-endian bytes. With SSE2
  a selector that is one run s, s+1, ..., s+15 (an `lvsl`/`lvsr` result, or
  the identity) is a single 16-byte load from `vA||vB` at s; other selectors
  use a branch-free byte table. SSSE3 builds shuffle every selector with
  `pshufb`. The lift builds without SSSE3 today, so it uses the SSE2 path.
- `vmaxfp`/`vminfp`: a NaN in vA, else in vB, gives that NaN quieted;
  otherwise the larger (smaller) operand; for operands that compare equal, max
  keeps vA unless its sign is set and min keeps vA only if its sign is set.
  The compares are the same ordered compares under the same MXCSR, so DAZ
  treats denormals as zero in both forms.

Without SSE2, or with `PPU_VX_SCALAR`, the helpers are the old loops. A lift
has to be regenerated to use them. `lvsl` and `lvsr` are unchanged.

`scripts/check_ppu_vmx_perm.py` compiles the lifter's output for
hand-assembled instructions next to the previous output and compares every
vector register in every lane: random, special, denormal, signalling-NaN,
equal and sign-only-different operands, run, high-bit, splat and random
selectors, all four rounding modes with and without FTZ/DAZ, and aliased
registers, for SSE2 at `-O1` and `-O2`, SSSE3 and the per-lane fallback. Eight
mutants must differ: the run offset, a table that ignores vB, swapped shuffle
sources, the max tie rule, the NaN order, NaN quieting, and the emission's
operand order and helper.

Measured result (28 Nov, i7-12700K + RTX 4070 SUPER, race scene, vehicle
idle, 30 s windows from t=120 s, ABBA order, 16 runs each): a lift with this
branch's helpers spliced into the working lift for these three instructions
(4,744 sites), against the same lift without them, both built from the same
local test tree with `PORT_OPTIMIZE_NATIVE`. Frame rate was 39.90 against
38.90 fps (+1.00 +/- 0.43 fps, one-sided permutation p = 0.007; sd 0.68 and
1.59 fps). One run without the helpers was slow (34.0 fps); without it the gain
is +0.68 +/- 0.30 fps (p = 0.015). The unnamed PPU thread used 11.58 ms of CPU
per presented frame against 11.84 ms (-0.26 ms) and the SPU job threads 66.4
against 69.2 ms. No launch exited early (32 of 32).

## vsldoi without a store buffer stall in the curated lifter

Game source: HammerD72's #574 (`37f2be64`). The matching fork port is
`robbe1912/ps3recomp` branch `perf/574-vsldoi`, commit
`1e009966aa8c2a5bef43a9d179d645a254b6d517` on `combined` (`adbfef70`).
The fork lacks the other whole-vector helpers. It uses a separate SIMD guard.
The game version shares the guard with `ppu_vx_perm`. `vsldoi` takes 16 bytes at
offset SH from `vA||vB`. The lifter wrote both sources to a 32-byte buffer and
read 16 bytes across them. A load that needs bytes of two stores cannot take
them from the store buffer: it waits until both stores are in the L1 cache.
Clang keeps this form at `-O2`. The guest uses `vsldoi` in each vector dot
product and matrix product, so the wait is on the path of the result.

`vsldoi` now calls `ppu_vx_sldoi` from the source preamble. With SSSE3 (the
guest units of an optimized build have `/arch:AVX2`) it is `_mm_alignr_epi8`,
with SSE2 it is two byte shifts and an OR. Without SSE2, or with
`PPU_VX_SCALAR`, it is the old form. It is a macro because the intrinsics need
a literal count.

A lift has to be regenerated to use it. In the lift of this title 8,030 sites
in 916 of 34,219 functions change, and no function changes in another way.
Seven functions that `scripts/native_game_binding.py` pins by hash are among
them. Their new hashes are the hashes of the same bodies with the new form.
A build with a tree of the earlier lifter stops at the lift manifest or at the
binding: run `python scripts/project.py generate --stage ppu`.

`scripts/check_ppu_vmx_perm.py` compares the new and the previous output for
each count from 0 to 15 with distinct and aliased registers. Four mutants must
differ: a wrong SSE2 count, swapped SSSE3 sources, swapped operands and a
wrong count in the emission.

Measured result (23 Dec, i7-12700K + RTX 4070 SUPER, 1280x720, frame limit
off, game window in front, race HUD+0..90 s, 8 v 8 interleaved). The two
builds have the same source except for this form, the same profile data, and a
lift of each lifter. They are local test builds that also hold open pull
requests. Main thread CPU per frame: 6.28 to 5.76 ms (-8.4 percent,
permutation p = 0.0001). Frame rate: 110.34 to 111.19 fps (+0.85 +/- 1.39,
p = 0.54), which is not a proven gain: the render thread uses 7.3 to 7.4 ms
per frame in both builds. A profile of the instruction addresses of the main
thread (54,000 samples per build) has 4.9 percent of the samples directly after
such a load in the earlier build and none in the new one.

## Whole-vector VMX float arithmetic in the curated lifter

Game source commit: this branch. Not in the fork: `robbe1912/ps3recomp`
emits `runtime/ppu/ppu_vmx.h` calls for VMX, with exact PowerPC results
(fused multiply-add, NaN rules, VSCR[NJ]). This repository's curated lifter
emits host single-precision operations instead. The vector path keeps this
arithmetic. It does not guarantee the same payload for two NaN operands.

`vaddfp`, `vsubfp`, `vmaddfp` and `vnmsubfp` were emitted as four
byte-swapped scalar lanes each. They now call `ppu_vx_add`, `ppu_vx_sub`,
`ppu_vx_madd` and `ppu_vx_nmsub` from the source preamble. With SSE2 each one
loads, byte-swaps, computes and stores the whole vector: the same
single-precision operations in the same order under the same MXCSR
(`vmaddfp` and `vnmsubfp`: fused since "PPU float results that match the
console" below). Without SSE2, or with
`PPU_VX_SCALAR`, the helpers are the old per-lane loops. A lift has to be
regenerated to use them. `vrefp` and `vrsqrtefp` are unchanged.

`scripts/check_ppu_vmx_float.py` compiles the lifter's output for
hand-assembled instructions next to the previous output and compares every
vector register, over random, special and near-cancellation operands, all
four MXCSR rounding modes with and without FTZ/DAZ, and aliased registers.
Every lane matches except, possibly, lanes where both operands of one
operation are NaN: which NaN comes out there follows the compiler's operand
order, in either form. With clang-cl 23 at the lifted code's flags (`-O1`,
no contraction) those lanes match too (`--strict-nan`); with clang++ on the
Linux runner at `-O1`, and at `-O2`, either form may return the other NaN.
They are counted and reported. Default RelWithDebInfo builds without
`PORT_OPTIMIZE_NATIVE` compile the lift at `/O2`. The per-lane fallback
matches in every lane. Six mutants must differ in lanes that are not both NaN:
the multiply-add addend, the multiply-subtract sign, the subtract order, the
load and store byte swaps, and the emission's vB/vC order.

Measured result (25 Nov, race scene, vehicle idle, 30 s windows, ABBA order,
one warm-up each): a lift with this branch's output spliced into the working
lift for these four instructions (23,888 sites), against the same lift without
it, both built from 38b6c3a2 with `PORT_OPTIMIZE_NATIVE` and
`PORT_OPTIMIZE_RUNTIME`. The unnamed PPU thread used 16.41 ms of CPU per
presented frame against 18.40 ms (-2.0 ms, -11%; every run with the helpers
was below every run without). Other threads were within noise. Frame rate was
24.47 against 24.00 fps (5 runs each, sd 0.59 and 0.29), inside run-to-run
noise. No launch exited early (12 of 12).

## SPURS task-create success log gate (#244)

Game source commit: this branch. Not in the fork.

`cellSpursCreateTask` in `vendor/ps3recomp/libs/spurs/cellSpurs.c` printed one
`stdout` line for each successful task creation. That log line is now opt-in.
It prints only when `SPURS_TASKSET_TRACE` has the exact value `1`. The function
reads the environment variable once under the task lifecycle lock and caches
the result in a static flag. It prints after it releases the lock. Every error
and all guest state updates remain unchanged. The `SPURS_TASKSET_TRACE`
argument dump on `stderr` also remains unchanged. Its switch is now read once
too (see "Bounded caches on the SPURS task path" below).

`python scripts/check_spurs_task_log.py` compiles the production
`cellSpursCreateTask` body with `spurs_taskset.c` and `spu_task_lifecycle.c`
against an authored fixture. It checks that default, `0`, empty, and `2`
settings print no success line, that `SPURS_TASKSET_TRACE=1` prints it, that
the cached flag does not re-read later environment changes, and that the null
taskset, uninitialized taskset, and full-taskset error diagnostics still print
on `stderr`. Five source mutants must fail: gate removed, gate inverted, cached
value never set, cache not static, and exact value check ignored.

Measured result: none. No run yet.

## Bounded caches on the SPURS task path

Game source commit: this branch. The fork change is
`robbe1912/ps3recomp` PR 28 (`perf/havok-task-path`, base `combined`).

`cellSpursCreateTask` takes the size of the task image from
`task_image_size()`. The helper keeps one image in a single-entry cache under
its own SRW lock. The cache returns the kept size only when the pointer, the
ELF header, the program header table and the section header table are
byte-equal to the copies of the measurement. Each table is at most 4096 bytes
and lies inside the 2 MiB limit. An image is kept at its second measurement in
a row, so alternating images do not lose their measurement. The result always
equals `spu_elf_image_size(image, 2 MiB)`. The argument dump reads
`SPURS_TASKSET_TRACE` through `taskset_trace_enabled()`, which reads the
variable once. The second read of the switch at `runtime/spu/spu_lifted_job.h`
is not changed.

`python scripts/check_spurs_task_image_size.py` executes the production
helper block with the production `spu_elf_image_size` against an authored
fixture. It checks that a kept size equals a new measurement, that a change of
the header, a table or a data byte gives a new measurement, that oversized
tables and small entry sizes are not kept, that the switch is read once and
that threads see one cache. Nine source mutants must fail.

`spu_ipm_context_eligible(spu)` in `spu_inplace_merge.h` holds one flag per
context: does a PUT of the context merge or teach at all. A context of the
policy module, of `module_img_a00`, a resident task, a legacy overlay, image
zero or any resident code span keeps the old path. Every other context caches
its image and the answer of `spu_ipm_image_allowed`. `spu_ipm_invalidate`,
`spu_ipm_invalidate_ea`, `spu_ipm_note_get` and `spu_ipm_put_snap_mode` return
before their first record loop when the flag is clear. `python
scripts/check_spu_inplace_merge.py` rejects 27 mutants: the former 16 and 11
new mutants of the flag.

`spu_wrch_channel` in `spu_channels.c` latches the six MFC parameter channels
(LSA, EAH, EAL, Size, TagID, WrTagMask) with a direct store into the context.
The stores are the stores of `mfc_channel_write`. The channels no longer look
the private MFC engine up. `MFC_Cmd` and `MFC_WrTagUpdate` keep their path
through the engine. The channel history (`SPU_CHHIST`) still counts the six
writes. `python scripts/check_spu_wrch_registers.py` executes the production
function against an authored fixture and rejects five mutants.

Measured result: none. No run yet.

## SPURS per-worker wakes, self-pick, and signal poll (#379)

Game source commit: this branch. Ports upstream `ps3recomp` commits `fcfc3054`
and `84a8cddf`, plus upstream PRs `#630` (`df835d63`), `#872`, `#894`, and `#899`.

Four vendor changes reduce wake contention and hot-path overhead:

- `vendor/ps3recomp/runtime/spu/spu_workload.c`: `spu_taskset_wait_signal`
  uses `PS3RECOMP_SPU_SIGNAL_POLL_MS` (default `2` ms, clamped `1..1000` ms)
  instead of a fixed `1000` ms timeout. `spu_wait_signal_tick` keeps the
  once-per-second log (first 16 messages) and `LBP_WS_DRAIN` on wall time.
- `vendor/ps3recomp/libs/spurs/cellSpurs.c`: caps `_cellSpursSendSignal` logs
  at 16 lines and `4096 commands` job-chain logs at 8 lines.
- `vendor/ps3recomp/runtime/syscalls/sys_event.c`: caches `YDKJ_EVT_LENIENT`,
  `YDKJ_RDY_D2`, `YDKJ_Q23STACK`, `PS3_EVT_RECV_TRACE`, and `YDKJ_NO_PORTROUTE`
  on first read with atomic helpers instead of calling `getenv` per syscall.
- `vendor/ps3recomp/libs/spurs/cellSpurs.c`: moves `CONDITION_VARIABLE wake`
  from `struct SpursInst` into each `struct SpursPmSlot` so coordinator
  dispatches wake only the assigned lane (`WakeConditionVariable(&slot->wake)`)
  and never broadcast in `spurs_api_unlock`. Extracts `spurs_pick` so a worker
  picks its next eligible workload inline under `si->lock` (`SPURS_PICK_SELF`,
  opt-out via `SPURS_SELF_PICK=0`) instead of parking through the coordinator.
  Moves `spurs_poll_wake` and CV wakes outside `si->lock`, drops
  `s_workload_registry_lock` from `cellSpursWakeUp`, and chains
  `spurs_line_committed` into `g_spu_line_commit_hook` for lock-free request-line
  wakes when `SPURS_KERNEL_NOTIFY=1`. Upstream RSX release-line wake (`7a902f90`,
  `libs/video/rsx_commands.c`) and `spu_coh_watch` store wake (`fb7da2bf`,
  `runtime/spu/spu_coherency.{h,c}`) remain deferred for cross-file integration.

`python scripts/check_spurs_wakes.py --mutants` verifies zero idle-worker wakes
on targeted dispatches, inline worker self-pick, `SPURS_SELF_PICK=0`, lock-free
SPU request-line commits, and 5 mutants. `python scripts/check_spu_signal_poll.py
--mutants` verifies `PS3RECOMP_SPU_SIGNAL_POLL_MS` clamping, 2 ms missed-wake
recovery, 1000 ms override, wall-time `LBP_WS_DRAIN=1`, and 4 mutants.

Measured result: none. No run yet.

## Wave 2 RSX frame_clock optimizations (#377)

Game source commit: this branch. Not in the fork.

Four changes reduce CPU work on `frame_clock`:

- **SSE4.1 tiled vertex fetch (`vendor/ps3recomp/libs/video/rsx_vertex_fetch.h`, `rsx_vertex_fetch.c`, `rsx_d3d12_backend.c`)**:
  Adds runtime CPUID-gated SSE4.1/SSSE3 slot decoders in `rsx_vertex_fetch.h`
  for formats `snorm16`, `f32`, `f16` (integer SIMD fallback alongside F16C),
  `unorm8`, `sint16`, and `uint8`, using bit-exact reciprocal sums for `/255`
  and `/32767` (ported from upstream `sp00nznet/ps3recomp` PR #896,
  `ad51f24f`). Adds 32-vertex L1 tiled range/index fetchers with non-temporal
  streaming flush to write-combined upload buffers, and wires
  `rsx_vertex_fetch_plan` into `upload_tris_vp`, `upload_strip_vp` (single
  decode per strip/fan vertex), `upload_quads_vp`, and `upload_tris_vp_indexed`.
  `scripts/check_rsx_vertex_simd.py --mutants` verifies bit-exact parity
  against the scalar reference across all 256 byte values, all 65,536 16-bit
  values, `f32` edge values, `cmp`, unaligned strides, 1..4 components,
  page-crossing MAIN IO, frequency dividers, and six source mutants.
- **Streams with a frequency divider (`vendor/ps3recomp/libs/video/rsx_vertex_fetch.h`)**:
  a divide stream decodes each element once and copies it to the vertices that
  share it. A modulo stream takes the linear path when the tile holds no
  restart, and counts up instead of dividing when it does. The staging tile
  keeps the constant slots from one tile to the next. A range whose index
  wraps keeps the old path. The values are the same: `test_frequency_runs` of
  the check above compares each type with 14 dividers, 13 start vertices and
  7 counts against the reference fetch, with 11 more mutants. No switch.
- **`vp_record_cb` and FP snapshot reuse (`vendor/ps3recomp/libs/video/rsx_d3d12_backend.c`, `rsx_fp_decompiler.c`)**:
  Reads `c00` in `vp_record_cb` from `st->vertex_constants[0][0]` instead of
  write-combined upload memory and caches `VP_NOFIXPROJ`, `VP_FIXPROJ`, and
  `NO_ALPHATEST` in static flags. Replaces the 4 KiB page bucket in
  `s_fp_snap_cur` with a 16-byte-granularity multiplicative hash
  `vp_fp_snap_bucket(off)` so fragment programs sharing a 4 KiB page do not
  evict each other. In `vp_fp_snap_take`, reuses a matching verified snapshot
  on exact byte equality instead of re-walking, rehashing, and resetting
  `s_fp_const_cache`. In `rsx_fp_decompiler.c`, replaces the 32 KiB `memset`
  in `rsx_fp_collect_constants` with `out->count = 0` and uses a fast halfword
  word reader.
- **FIFO and method hot-path hoisting (`vendor/ps3recomp/libs/video/cellGcmSys.c`, `rsx_commands.c`)**:
  Hoists debug and feature flags in `gcm_rsx_process_fifo_unlocked` out of the
  per-dword loop into one-time `rsx_env_once` state and resolves `gcm_io2ea`
  once per packet when a subchannel-0 packet stays inside one 1 MiB IO page.
  Dispatches high-volume methods (`NV4097_SET_TRANSFORM_CONSTANT`,
  `NV4097_SET_TRANSFORM_CONSTANT_LOAD`, vertex attributes, textures,
  `NV4097_SET_BEGIN_END`, `NV4097_DRAW_ARRAYS`, `NV4097_DRAW_INDEX_ARRAY`)
  ahead of cold state methods in `rsx_process_method`.
- **Non-indexed `draw_arrays` vertex cache (`vendor/ps3recomp/libs/video/rsx_d3d12_backend.c`)**:
  Adds `vc_ring_arrays` and `vc_upload_arrays` behind `RSX_VC_CACHE=1`
  (`--vertex-cache 1`) for non-indexed `TRIANGLES`, `TRIANGLE_STRIP`, and
  `TRIANGLE_FAN` draws, sharing the persistent two-arena write-watch cache and
  `vc_join_run` continuation path while keeping `rsx_deform_capture` intact.
  Uses O(1) `[first, first + count - 1]` watch spans, checks MAIN IO remap
  state, and bypasses the arena to the ring after two consecutive dirty hits
  so per-frame dynamic buffers do not burn arena space.
  `scripts/check_rsx_vertex_cache.py` verifies fill, hit, write invalidation,
  strip expansion, dynamic-buffer ring bypass, and 18 mutants across Windows
  and Linux.

Measured result: none. No run yet.

## SPU interpreter decode table, LS probe gate, drain fast return, and flat dispatch (#373)

Game source commit: this branch. Upstream `ps3recomp` references: commit
`f5f7842f`, PR #841, PR #888, and PR #891.

1. `vendor/ps3recomp/runtime/spu/spu_interp_tables.inc` and `spu_interp.c`
   replace the eight decode switch helpers with one 2048-entry table
   `spu_decode_tab[2048]` indexed by `insn >> 21`. `spu_decode1` reads one
   `{op, form}` entry and fills immediate and branch fields in one switch on
   `spu_decode_form`. Native leaf dispatch, thread-local reporting, and
   execution observer hooks remain unchanged.
2. `vendor/ps3recomp/runtime/spu/spu_context.h` adds the `SPU_LS_PROBES`
   compile-time guard (default `1`). When `SPU_LS_PROBES=0`, `spu_ls_read128`
   and `spu_ls_write128` omit the `g_spu_ls_gate` probe check and helper
   functions while keeping the policy-module store-commit bridge intact. Root
   `CMakeLists.txt` adds `SPU_LS_PROBES=0` only to lifted `spu_recomp.c`
   sources, and only when `PORT_ENABLE_JOB_CAPTURE`,
   `PS3RECOMP_EXECUTION_OBSERVATION`, `PS3RECOMP_ATOMIC_OBSERVATION`, and
   `PS3RECOMP_SPURS_SCHEDULER_OBSERVATION` are all OFF.
3. `vendor/ps3recomp/runtime/spu/spu_drain.c` adds an early fast return at the
   top of `spu_drain_call` when `ctx->host_depth` is below half the cached
   `SPU_HOST_DEPTH_MAX` limit, `(ctx->pc & SPU_LS_MASK) == (return_pc &
   SPU_LS_MASK)`, `g_spu_trampoline_fn` is null or `spu_indirect_branch`, and
   lane timing is off. The fast return clears `g_spu_trampoline_fn`, clears
   `ctx->drain_ret_pc`, calls `spu_pm_svc_drain_done` when `g_spu_pm_svc_on`
   is active, and skips `spu_sf_simd_enter`/`spu_sf_simd_leave`.
4. `vendor/ps3recomp/runtime/spu/spu_channels.c` adds a per-image flat lookup
   array `s_flat_exact[512]` (65536 slots per image, allocated lazily on first
   registration) for `spu_lookup` and `spu_lifted_lookup`. `spu_register_function`
   keeps first-registered-wins order via atomic compare-exchange and marks
   `s_flat_blocked` when an image-0 wildcard or null registration precedes a
   slot so lookups fall back to `spu_lookup_hash`. `spu_lifted_lookup` keeps
   `resident_code[0..3]` ownership, `rel` relocation, and `policy_mode` retry.
   `SPU_DISPATCH_CACHE=0|off|shadow` disables or shadow-verifies the flat table.

`python scripts/check_spu_interp_dispatch.py` compiles four standalone suites
on Windows and Linux: exhaustive 2048-entry decode and execution checks,
`SPU_LS_PROBES=0` versus `1` and the `CMakeLists.txt` guard, `spu_drain_call`
fast-return and bypass cases, and `s_flat_exact` modes (`1`, `0`, `shadow`),
collisions, wildcards, and `resident_code` ownership. Eleven runtime mutants
must fail.

Measured result: none. No run yet.

## SPU float per-lane fixup, SSE2 compares, and quadword shifts (#378)

Game source commit: this branch. Not in the fork; incorporates concepts from
upstream `sp00nznet/ps3recomp` (`11690a51` 32-bit `spu_fi`, `refs/pr/632`
SSE2 quadword bit shifts) while keeping the repository's held-MXCSR and IEEE
float-compare contracts.

Four changes reduce SPU float and helper overhead in
`vendor/ps3recomp/runtime/spu/spu_float.h`,
`vendor/ps3recomp/runtime/spu/spu_float_simd.h`, and
`vendor/ps3recomp/runtime/spu/spu_helpers.h`:

1. `spu_sf_fast_binary` and `spu_sf_fast_fused` return `-bad_mask` (`-1..-15`)
   when only a subset of the four lanes need exact software evaluation, keeping
   the exact SIMD lanes in place and invoking cold `__m128i`-returning
   per-lane fixup helpers (`spu__fa_fix`, `spu__fs_fix`, `spu__fm_fix`,
   `spu__fma_fix`, `spu__fms_fix`, `spu__fnms_fix`) instead of recomputing all
   four lanes. Cold slow helpers also pass and return `__m128i` to eliminate
   Win64 `sret` stack spills in hot callers. `SPU_SF_TLS` uses `_Thread_local`
   / `__thread` on Clang and GCC to avoid `__dyn_tls_on_demand_init` guards in
   C translation units, and `spu_sf_top` uses `__builtin_clzll` /
   `_BitScanReverse64`.
2. `spu_fi` uses a 4-lane SSE2 32-bit `pmaddwd` path under `SPU_SIMD_X86`
   matching `spu_sf_interpolate` bit-for-bit. `spu_cflts`, `spu_cfltu`, and
   `spu_cuflt` add zero-MXCSR SSE2 fast paths inside held SPU scopes that honor
   the recorded caller `g_spu_sf_host_csr` rounding and DAZ/FTZ controls
   without calling `exp2` or toggling MXCSR.
3. `spu_fceq`, `spu_fcgt`, `spu_fcmeq`, and `spu_fcmgt` add 4-lane SSE2 paths
   under `SPU_SIMD_X86`. They preserve the repository's current IEEE unordered
   NaN and non-flushed denormal compare semantics (bit-exact to scalar
   `SPU_SIMD=0` and `scripts/fixtures/robbe_float_simd.c`), deferring upstream
   `ef060b37` Cell SPU ISA v1.2 extended-range compare semantics as a separate
   semantic change.
4. `spu_shlqbii`, `spu_rotqbii`, `spu_shlqbi`, `spu_rotqbi`, `spu_rotqmbi`,
   and `spu_rotqmbii` add branchless SSE2 forms under `SPU_SIMD_X86`.
   `spu_shlqbyi`, `spu_shlqby`, `spu_shlqbybi`, `spu_rotqbybi`, `spu_rotqmby`,
   `spu_rotqmbybi`, and `spu_rotqmbyi` add `pshufb` table forms under
   `SPU_SIMD_SSSE3`.

`python scripts/check_spu_simd_helpers.py` compiles
`scripts/fixtures/spu_simd_helpers_driver.c` in four configurations
(`simd-ssse3`, `simd-sse41`, `simd-sse2`, `scalar`), verifies 1,071,346 cases
across all 27 helpers (all 16 bad-lane masks, subnormals, signed zeros,
max-norm, extended-range exponent 255, NaNs, all caller MXCSR modes, and all
shift counts `-32..31`), and rejects 19 targeted source mutants. Existing
`scripts/check_spu_float.py`, `scripts/check_spu_csflt.py --quick --width 26`,
`scripts/check_spu_float_fast.py`, and `scripts/check_spu_simd.py` remain green.

Measured result: none. No game run yet.

## SPU GET overlay note reject and staging hash memo (#390)

Game source commit: this branch. Not in the fork.

Files: `vendor/ps3recomp/runtime/spu/spu_channels.c`.

The runtime calls `spu_overlay_note_get` on each SPU GET. The dense sampler
dump of run `20261205T043419` attributes 9.8 percent of the busy lane time to
this function. The FNV-1a-64 loop of the staging hash is that cost. The
function body without the hash is 0.48 percent of the busy lane time. In the
race, each lane loads a job module 440 to 620 times per second, and each load
hashes each byte of the module.

1. O(1) reject. `spu_overlay_get_reject` runs after the `resident_code` loop.
   It returns at once for a transfer that cannot change a decision or a
   state. That is the case when the EA is outside the EA range of the overlay
   registry, when the registry has no signature entry or the transfer is
   below 512 bytes, when the staging path cannot hash (no policy mode, or
   outside the window), or when the transfer starts a burst without the
   `C0DEC0DE` magic in header mode. `spu_ovl_append_entry` updates the
   summary (lowest EA, highest EA, count of signature entries) before it
   sets `s_ovl_src_count`. The registry format does not change. The registry
   of MS1 is empty: no lifted module registers an overlay source.
2. Hash memo. `stage_hash_bytes` leases one of 16 sets for the length of one
   hash call. A set holds 4 ways. A way holds one image: its bytes (up to
   0x20000) and, for each hash call of the burst that filled it, the offset,
   the length and both FNV states after the call. A call that equals the
   next record of its way (offset, length and bytes compared) adopts the two
   states and hashes no byte. The first call that differs records the burst
   from that record on. A burst that fits no way hashes and takes the next
   way. The cursor of the burst in progress names the context and the state
   that the context must have at its next call: the burst offset and the
   three hash fields. A burst that began in another context, in a copy of the
   context, or in another set hashes to its end. `spu_context` does not
   change. `SPU_STAGE_MEMO=0` compiles the hash without the memo.

Each decision stays bit-exact. A record gives the states of equal bytes at an
equal offset, and the bytes are compared before a record is used. The cursor
accepts a burst when its hash states are those of the recorded burst. Equal
states prove equal bytes as the registry keys do.

`python scripts/check_spu_overlay_note.py` compiles the production blocks
with an authored fixture. It compares the decisions and the state of the
production build with the reference build (`SPU_STAGE_MEMO=0`, reject call
removed) in header mode `1` and in legacy mode `0`: 989 trace lines in each
mode. The corpus has the first load, the repeat load, changed bytes at the
same address, other bytes of the same size, other transfer sizes, a burst
longer than a way, the limit of 64 records, a copy of a context in a burst, a
burst that began on another host thread, a second host thread, registry
entries by EA, region and signature, and the EA, size and window boundaries
of the reject. `--mutants` rejects 8 source mutants: reject removed, reject
too wide, summary held across a registry change, memo compare removed, key
stored without size, sets shared across threads, cursor shared across
contexts, lease kept. The check is in both jobs of
`.github/workflows/source-audit.yml`.

`--bench` measures this host only (nanoseconds per call, median, optimized
build, one thread, DMA copy outside the timing). A load is the row of
0x4000-byte GETs that stages one job image. The image sizes are those of the
ten lifted job images.

| image size | GETs | before | after, first load | after, repeat load |
|---:|---:|---:|---:|---:|
| 75360 | 5 | 66700 | 66600 | 2700 |
| 122288 | 8 | 108700 | 108300 | 4100 |
| 9008 | 1 | 8000 | 8200 | 700 |
| 31376 | 2 | 27500 | 27900 | 1900 |
| 60112 | 4 | 53500 | 54000 | 2800 |
| 96688 | 6 | 85500 | 87000 | 3400 |
| 79088 | 5 | 69600 | 72000 | 3700 |
| 119440 | 8 | 107900 | 108700 | 5100 |
| 5936 | 1 | 5200 | 5400 | 300 |
| 45360 | 3 | 40400 | 41000 | 1800 |

The hash costs 0.88 ns per byte before the change. The first load costs the
same as before, within 4 percent. A repeat load costs 4 to 9 percent of the
hash time. A data GET into the staging window costs 6.1 to 6.7 ns before and
5.5 ns after.

Estimate for the race, not a measurement: the dump holds 2943 samples in the
hash loop in 20 s on 6 lanes. That is 9.76 percent of the busy lane time, or
8.5 lane-milliseconds per frame at 27.8 ms. A 4-way memo covers an estimated
87 to 97 percent of the loads of a lane. The upper bound of the saving is
7.1 to 7.9 lane-milliseconds per frame. That is 1.3 ms of frame time only
when each saved lane-millisecond is on the critical path.

## SPU admission word: one decision per job for constant switches (#391)

Game source commit: this branch. Not in the fork.

1. `vendor/ps3recomp/runtime/spu/spu_context.h` defines one process-wide word,
   `g_spu_admission` (`SPU_GATE int`), and its bits `SPU_ADM_*`.
   `spu_native_owned.h` takes the word (`spu_admission_read`) from switches
   that the runtime has read already: `SPU_LOCKSTEP` (`g_yz_lockstep_on`), the
   launch options of `spu_task_launch_check` (`SPU_EXITTRACE`,
   `SPU_NO_LS0_END`, `SPU_STEPTRACE`, `SPU_JOBDRAIN`), the count of the
   stack-reset entries, `SPU_JOB_DUMP`, the three local store probes, the
   observation option, `SPU_NATIVE_OWNED_IMAGE` and `SPU_PM_NATIVE_SVC`. The
   reader reads no switch. While one switch of the gate is not read, the word
   holds the hop bits only, without `SPU_ADM_GATE`.
2. `spu_native_owned_run_ok` keeps its tests of the context state on each
   call: image, local store, address range, alignment, `irq_frame`,
   `irq_saved`, a pending interrupt, the resident owner and the service scope.
   The job dump probe keeps its per-call test (`g_spu_job_dump >= 0`). The
   three probes, the watch list, the observation option, the owner image limit
   and the service switch come from the word. Without `SPU_ADM_GATE`, the
   function returns `!spu_native_owned_stop_reason(ctx, pc)`, which is the
   retained per-call list.
3. `spu_context.h` adds two inline hooks of one trampoline hop.
   `spu_hop_lockstep` calls `yz_lockstep_tick` unless the word holds
   `SPU_ADM_NO_LOCKSTEP`. `spu_hop_launch` calls `spu_task_launch_check` unless
   the word holds the quiet bit of the context kind and the flow record of the
   policy module is not armed. The hook reads `policy_mode` and `g_pm_flow_ctx`
   on each hop. `ctx->steps` stays a count on each hop. The `SPU_DRAIN` macro
   and `spu_drain_call_scoped_body_impl` call the two hooks.
4. `spu_task_launch_check` keeps its body. It stays the path for a trace
   option, a stack-reset entry, the LS-0 job end, and each call before the
   word is taken. `spu_drain.c` publishes the launch options in
   `g_spu_launch_options` one time per process.
5. The service scope is the header thread-local word `g_spu_svc_scope` (the
   former static `t_svc`). `spu_native_owned_run_ok` reads its context without
   a call. `g_yz_lockstep_on`, `g_pm_flow_ctx`, `g_spu_launch_options` and
   `g_spu_stack_reset_n` are merged definitions in `spu_context.h`.
6. `spu_run_with_halt` takes the word when the job starts. `spu_launch_flags_init`,
   `ls_arm_now`, `spu_pm_services_register` and `spu_register_stack_reset_entry`
   call `spu_admission_retake()` after each write, so that the next call takes
   the word again.
7. The tail of `spu_indirect_branch` calls `spu_check_stack_reset` unless the
   word holds `SPU_ADM_NO_STACK_RESET`. The GETLLAR wait path in
   `spu_mfc_atomic` calls `spu_hop_lockstep`.
8. A fixture that writes the local store bytes directly and uses the
   production `spu_run_with_halt` reads the local store options at its start
   (`spu_ls_gate_init`), as the first local store access of the game does:
   `spu_gate_diet.c` and `spu_pm_services.c`. A fixture that changes a gate
   word after the word was taken calls `spu_admission_retake()`.

`python scripts/check_spu_admission_fold.py --mutants` compiles
`scripts/fixtures/spu_admission_fold.c` with the production headers, the
production `spu_task_launch_check` and the production `ls_arm_now`. Mode `env`
holds that the launch options and the lockstep switch are read one time per
process, that each publication takes the word again, and that the launch hook
keeps its call before the launch options are read. Mode `fold` holds, for on,
off and mixed switches and for each order in which the runtime reads the
switches: `spu_native_owned_run_ok` equals `!spu_native_owned_stop_reason` on
each context state. Each hop hook has the effect of the call that it replaces,
and makes no call when the word permits the skip. The word holds no switch
that the runtime did not read. The check also audits that the folded
functions read no switch on a call and that each writer of a switch takes the
word again. It rejects 28 mutants: a switch read on each call, a folded check
that ignores one switch, a mutable-state check held by the word, a word taken
before a switch was read, and a publication or a take of the word that is
removed. The check runs in both jobs of `.github/workflows/source-audit.yml`.
The scan skip, the launch hook of the section `SPU launch hook` and the
`SPU_LAUNCH_QUIET_IMAGES` list extend the check to 52 mutants. See the last
section of this file.

## Native SPURS policy pass switch (issue #394)

Game source commit: this branch. Not in the fork.

Issue [#394](https://github.com/robbe1912/motorstorm-mv-recomp/issues/394)
reports that the SPURS policy pass of image 3 is lifted but runs interpreted.
The owned gate admits policy text only inside a native service scope. An
opt-in switch now admits the lifted policy text outside the kernel-home
window, under a text identity that the module load proves.

Four changes in `vendor/ps3recomp/runtime/spu/`:

1. `spu_native_owned.h` adds the option word `SPU_NATIVE_POLICY_PASS` (0 or 1,
   default off, read once per process) and `spu_pm_policy_pass_ok`. The owned
   gate admits a pc in `[img_ls_base + 0xA00, pm_pass_end)` of a policy
   context while `pm_pass_end` is not 0. The gate tests the stop list, the
   resident-code owners and the image scope first. Their rules do not change.
2. `spu_context.h` adds `pm_pass_end` to `spu_context`. The legacy record of
   `scripts/check_native_leaf_dispatch.py` includes the whole context, so that
   check holds new hashes for the record. The pre-port record and the
   production record stay equal.
3. `spurs_policy.c` proves the identity in `pm_policy_pass_load` at each
   module load, after the kernel-hook patch loop. The loaded window
   `[img_ls_base, img_ls_base + pm_size)` must hash (FNV-1a-64) to a key that
   the registry holds for the image of the context. The lifted entry must be
   registered at the load base. The text above the home window must hold no
   constant-target `bra`, `brasl`, `br` or `brsl` into the home window: lifted
   code follows such a transfer with a host call, and that call does not pass
   the gate. A failed proof leaves `pm_pass_end` at 0 and the interpreter runs
   the text. Nothing is hashed while the switch is off.
4. `spu_channels.c` adds the option reader `spu_native_policy_pass_enabled`.
   The three lookup sites keep the label retry (`pc - img_ls_base`) off for a
   pass context. The lift carries LS addresses as its labels, so a label can
   equal an LS pc that holds other bytes.

Limits: the proof covers the text at the load. The runtime does not detect a
DMA that changes the text after the load. The switch makes the policy pass
faster, so it also changes the time at which the policy module dispatches
jobs.

`python scripts/check_spu_native_policy_pass.py --mutants` builds the actual
SPU runtime with `scripts/fixtures/spu_native_policy_pass.c` and rejects 7
source mutants: switch ignored, identity check missing, identity check
outside the load, scope not restored, home-window rule changed, lift labels
unchecked, collision retry enabled.

## Native SPURS policy kernel-home pass switch (lane interrupts)

Game source commit: this branch. Not in the fork.

The policy pass above leaves the first `0xA00` bytes of a policy image to
the interpreter. That window holds the module entry at the load base and
the interrupt glue at load base `+ 0x2C`. Run `20261205T155123.426128Z`
(race replay, policy pass on) shows the cost on the six lanes
`spurs_pm:4003F380:0..5`. Each lane enters the interpreter 69,312 to
99,804 times at the glue and 39,066 to 67,639 times at the entry in about
150 s. The numbers are in `docs/research/NATIVE_JOB_TIMELINE.md`.

Three facts stop the lift of that window:

- The glue has no lifted entry. No branch of the image targets it. The
  interrupt vector at LS 0 is data.
- The owned gate refuses a context in an interrupt (`irq_frame` or
  `irq_saved` set). The functions that the glue calls in the admitted
  window run interpreted too.
- The module entry is below the window of the policy pass
  (`img_ls_base + 0xA00`). The gate has no owner for that pc.

After `iret`, `srr0` is a lifted label, and the next dispatch rejoins
lifted code. The interpreted steps are before the `iret`: 568 per
interrupt on lane 0 (glue 196, handler 372).

An opt-in switch `SPU_PM_HOME_PASS` (0 or 1, default off) admits the
window. It needs `SPU_NATIVE_POLICY_PASS=1`.

Changes:

1. `scripts/project.py` passes `--extra-funcs
   spu_0002_policy_10135e00=0xA2C` to `build_spu_workloads.py`. The lifted
   policy unit gets a function at `0xA2C` (190 functions in place of 189).
   The shared tree `build/generated/spu-tree-hk3` does not change. A build
   needs a copy of the tree in an ignored directory, and
   `config/local.json` must point `spu_generated` at the copy.
   The lifter of this branch emits a call bracket that saves and restores
   `drain_ret_pc`. The shared tree predates it: a full relift of the policy
   unit changes 69 call sites. The copy in the worktree
   `motorstorm-wave3-lane-irq` (`temp/spu-tree-lane-irq/spu`) holds the
   shared unit plus the one function: 17 added lines in `spu_recomp.c` and
   1 added line in `spu_recomp.h`. The script
   `temp/spu-tree-lane-irq/add_glue_entry.py` makes that unit from the
   shared unit and the relift.
2. `spu_native_owned.h` adds the option word, the inline reader
   `spu_owned_pm_home_pass`, the hash `spu_pm_home_hash`, and the tests
   `spu_pm_home_pass` and `spu_pm_home_ok`. The owned gate admits a pc in
   `[img_ls_base, img_ls_base + 0x100)` of a policy context when the
   window bytes in local store hash (FNV-1a-64) to the hash that the
   module load stored. The gate tests the hash at each admission. A
   changed window goes to the interpreter at the next dispatch.
3. `spu_native_owned_run_ok` and `spu_native_owned_stop_reason` refuse
   `irq_frame` and `irq_saved` only when the switch is off for the context.
   A job context never holds the hash, so the rule for job code does not
   change.
4. `spurs_policy.c`: `pm_policy_pass_load` stores `pm_home_hash` at each
   module load, after the kernel-hook patch loop. The store needs the
   policy pass, the switch, and a lifted entry at `img_ls_base + 0x2C`.
   The log line is `[pm-home] image <n> ls=<base> span=0x100 entry=<ls or
   none>: native home pass <on or off>`.
5. `spu_context.h` adds `pm_home_hash` to `spu_context`.
6. `spu_drain.c`: `spu_take_interrupt` restores the saved register file
   before it saves a new one, when the switch is on, a file is saved, and
   interrupts are enabled. A pending event that the dispatch of a lifted
   `iret` takes must save the registers of the interrupted code, not the
   registers of the handler.
7. `spu_channels.c` adds the option reader `spu_pm_home_pass_enabled`. A
   value other than 0 or 1 stops the process with an error line.

The interpreter is not changed. Its rejoin uses `spu_native_owned_can_run`,
so a lifted function can also run inside the interrupt when the switch is
on.

Limits: the proof covers the window at the load. The gate detects a change
of the window bytes only. The switch makes the policy lanes faster, so it
also changes the time at which the policy module dispatches jobs. The
window is one image (`spu_0002_policy_10135e00`, load base `0xA00`).

`python scripts/check_spu_pm_home_pass.py --mutants` builds the actual SPU
runtime with `scripts/fixtures/spu_pm_home_pass.c` and rejects 8 source
mutants: switch ignored, hash not checked, refusal of the interrupt frame
dropped without the switch (2 forms), home window admitted for a job
context, take guard removed, home pass stored when the policy pass is
refused, glue entry unchecked, span widened.

Measured result: chains 5 and 5b (start of a race, last 60 s, 8 runs per
arm). The home pass build `aa4a74adefb6` ran against the build `0680d542c0e6`
of `main` at `1e409147`. With the home pass: 44.07 +- 1.62 fps, p50 22.39 +-
0.78 ms, p90 24.69 ms. Base: 41.71 +- 2.43 fps, p50 23.65 +- 1.21 ms, p90
26.37 ms. The median changes by -1.26 ms, Welch t -2.53. The home pass
build used the tree copy with the glue entry (`spu_tree` in
`build_identity.json`). A build with the shared tree has no entry at
`0xA2C`, so the switch has no effect there.

Repeat (2026-12-09) on `main` at `32347b97`, exe `e5ba46679c4d`, tree
`spu-tree-frame60`. The log line `[pm-home] image 3 ls=0x00A00 span=0x100
entry=ls: native home pass on` shows that this tree holds the glue entry.
Chain G: 4 runs without and 3 runs with the switch, alternating, last 1800
frames of each run. Without: p50 21.28 +- 0.50 ms, p90 25.07 +- 1.73 ms.
With: p50 21.17 +- 1.37 ms, p90 24.82 +- 1.80 ms. The median changes by
-0.11 ms, Welch t -0.14. The result of chains 5 and 5b did not repeat. The
switch stays opt-in.

## SPU interpreter pc histogram (#400)

The change is in the vendor copy of this repository. It is not in the
fork `robbe1912/ps3recomp`.

| File | Content |
| --- | --- |
| `runtime/spu/spu_interp_pc_hist.h` | `spu_pc_hist`: the table type and three helpers |
| `runtime/spu/spu_interp.c` | 16 static tables, the claim of a thread, the write, and the count in the interpreter loop |
| `scripts/check_spu_interp_pc_hist.py`, `scripts/fixtures/spu_interp_pc_hist.c` | 5 source rules, 3 environment cases, 4 mutants |

`SPU_INTERP_PC_HIST=1` turns on the histogram of the guest pcs that the
interpreter steps. The default is off. A host thread that runs the
interpreter claims one of 16 static tables. A table holds one count per
16-byte line of the 256 KiB local store and eight entry rows. Nothing is
allocated and nothing grows. Threads past the table count share the last
table. While the switch is off, the interpreter loop tests one null
thread-local pointer per step.

`spu_interp_pc_hist_write` writes one `[spu-pchist]` line per table with
steps: the 32 most counted lines, then the entry pcs with their counts.
The write comes at process exit. `SPU_INTERP_PC_HIST_WRITE=N` also writes
the line each N seconds. The period is tested at each interpreter entry and
each 1,048,576 steps. `scripts/run.py` terminates the game
process, so a run needs `--spu-interp-pc-hist` and
`--spu-interp-pc-hist-write N`. The counts are cumulative and are modulo
2^32 for each line.

`python scripts/check_spu_interp_pc_hist.py --mutants` rejects four
mutants: the switch ignored, the index without its bound, the step counted
outside the loop, and the most counted lines in no order.

## Sampling profiler: grid pacing and raw dump (#387)

Game source commit: this branch. Not in the fork.

Reason: `samp_thread` paced its rounds with `Sleep(period)`. `Sleep(1)`
takes 15.6 ms on Windows. Each round also walked every thread of the system
with `CreateToolhelp32Snapshot(TH32CS_SNAPTHREAD)`: 65 to 96 ms per round on
a host with 4600 threads. Issue 387 reports about 50 ms per sample at
`PS3_SAMPLE=1`.

Changes in `vendor/ps3recomp/runtime/ppu/`:

- New `ppu_sampler.h` holds the engine of the profiler thread. The
  switches come from `PS3_SAMPLE`, `PS3_SAMPLE_MAIN` and `PS3_SAMPLE_DUMP`.
  The rounds follow a fixed grid on the clock of `QueryPerformanceCounter`.
  A high-resolution waitable timer (`CreateWaitableTimerExW` with
  `CREATE_WAITABLE_TIMER_HIGH_RESOLUTION`) ends each wait at an absolute
  due time. A late round skips the points of the grid that passed.
  `NtGetNextThread` of `ntdll.dll` walks the threads of the process only.
- The round suspends all the threads first, then reads each context, then
  resumes them. With 13 running threads, a context read right after the
  suspension took a mean of 1.6 ms per thread and the round took 26 ms.
  The three passes took 0.54 ms for 16 threads. The profiler thread runs
  at time-critical priority. With 13 busy threads one level below normal
  priority, a profiler thread at normal priority woke a median of 16 ms
  late. At time-critical priority it woke 0.3 ms late.
- `PS3_SAMPLE_DUMP=<path>` opens one `FILE` and writes one text line per
  sample. `fflush` runs at each report. Without the switch no file opens
  and no line is written.
- `ppu_loader.cpp` keeps the guest map, the report tables, the report times
  and the report format. Its hooks add the thread filter, the stack scan,
  the guest function names and the report to the engine. The guest thread
  id comes from `ppu_thread_host_handle`: `GetThreadId` gives the host
  thread id of the handle.
- The profiler is still off without `PS3_SAMPLE`. The `.pdata` self-check
  and `ppu_poke_start` are unchanged.

`python scripts/check_sampler_pacing.py --mutants` on Windows x64 builds
the fixture `scripts/fixtures/sampler_pacing.c` against the header with
real threads. It runs 1 s at 1 ms with one thread and at 5 ms with 16
threads. It asserts the interval within 10 percent, the line count, the
flush at each report, the record format and the absence of a file without
the switch. It rejects 17 mutants of the header, among them `Sleep`
pacing, a missing flush, a dump that is always on and wrong record fields.

Measured result: none. No run yet.

## Sampling profiler: call chains of a sample

Game source commit: this branch (`perf/sample-chains`). Not in the fork.

Reason: the main game thread is blocked for half of each frame. The leaf
of its program counter names a system call only. The stack scan of the
report (`st` lines) cannot give ordered chains: lifted frames are small,
so old return addresses stay inside the scanned 1 KB. A chain needs an
unwind of the stack.

Changes in `vendor/ps3recomp/runtime/ppu/ppu_sampler.h`:

- `PS3_SAMPLE_CHAIN=<frames>` (1 to 32) adds ` chain=<name>|...` to each
  line of the dump. The names are the callers of the sampled code from
  the inside out: the lifted guest function of a return address, or the
  module file and the exact offset of the address.
- Each round copies the top of the stack of each suspended thread: at
  most 32 KiB of `[Rsp, StackBase)`, with the bounds from the TEB that
  `NtQueryInformationThread` gives. The walk runs after the resume on the
  copy, because `RtlLookupFunctionEntry` and `RtlVirtualUnwind` take the
  loader lock. A function without unwind information gives the return
  address at the top of the stack.
- The copy and each unwind step run under SEH. A fault ends the chain of
  that sample (the line has no field) and counts in the report line
  `[samp] chain: copy_faults=<n> walk_faults=<n>`.
- The round reads the integer registers of the thread with its control
  registers.
- The walk runs after a copied stack only. The first version of the guard
  stored the result of the copy as the entry count of the chain: no walk
  ran and each line held `chain=-`. `scripts/check_sampler_pacing.py`
  rejected it; the mutant `chain-copy-result-is-entry-count` pins the fix.
- Without the SEH, a dump run ends 0.14 s to 0.6 s after the start of the
  game (5 runs of 5 with `85b9feeb8c6b`, 4 under the debugger): the walk
  gives `RtlVirtualUnwind` a frame base of `0xF8`, and the read of a
  saved register at that address is the access violation that ends the
  process. The build `fabf3e3cdd6d` ended the same way in one run.

`scripts/check_sampler_pacing.py --mutants` rejects 22 mutants of the
header. The fixture scenario `chain` checks the lines of the three
thread roles: a guest line names only the guest function, a host line
holds three callers with `worker_proc` first, a wait line holds
`worker_proc`, and a line outside guest code holds an `ntdll.dll` entry.

Measured result: none for frame time; the profiler is a diagnostic. The
dump `20261205T234332` of the integration build (`PS3_SAMPLE=2`,
`PS3_SAMPLE_CHAIN=24`, start of a race, 65,790 samples of the main thread
in the last 60 s) ended with `copy_faults=0 walk_faults=0`. The dump run
held 26.5 fps (p50 37.3 ms). The chain runs of the same replay without the
sampler held 41 to 44 fps (p50 22 to 24 ms). The sampler with chains
costs about 15 ms per frame here. Use its shares to rank waits, not as
frame time. The report of the main thread found the `cellFsFstat` wait
(17.2 % of all main-thread samples of the dump, issue 413).

## File size without the stream lock (#413)

Game source commit: this branch. Not in the fork.

Reason: `cellFsFstat` took the size of a file with `tell`, a seek to the
end, `tell` and a seek back on the shared `FILE*`. These calls hold the
lock of the C runtime stream. An I/O thread in `cellFsRead` on the same
file holds that lock for the whole read, so a `cellFsFstat` of the main
thread waited for the read. In run `20261205T234332` this wait is 17.2 %
of all main-thread samples of the 165-second dump (11,326 of 65,790:
menus, loading and the start of the race; chain `cellFsFstat <-
lv2_syscall <- func_00C8F9F0 <- func_00C7F720 <- func_007DB7A8`). Its last
60 seconds, the race, hold none of it. On the console `cellFsFstat` reads
the size from the file system.

Changes in `vendor/ps3recomp/runtime/ppu/ppu_fs.cpp`:

- `g_fd_handle` holds the OS handle of each file that is open for reading
  only, or -1. `fd_alloc_file(FILE*, const char* mode)` records the handle
  from the mode string of the stream: `_get_osfhandle(_fileno(f))` on
  Windows, `fileno(f)` elsewhere. The three callers pass their mode:
  `cellFsOpen` its `fmode`, `cellFsSdataOpen` `"rb"` for the file and
  `"w+b"` for the decrypted temporary file.
- New `fs_file_size(int fd)` gives the size through the handle:
  `GetFileInformationByHandle` on Windows, `fstat` elsewhere. A stream
  that can write has no handle and keeps the seek path, because the seek
  path also writes out the data that the stream still holds.
- `cellFsFstat` calls `fs_file_size(fd)`. The `FS_FSTAT_CAP` diagnostic
  and `write_stat` are unchanged.

`python scripts/check_fs_fstat_size.py` builds the fixture
`scripts/fixtures/fs_fstat_size.c` with the production `fd_alloc_file`,
`fs_seek64`, `fs_tell64` and `fs_file_size`. Four modes pass on the
production code: `read-only` (size and position), `locked` (2000 size
calls while another thread holds the lock of the stream, all before the
release), `writable` (the seek path gives the 1000 bytes that the stream
still holds) and `no-handle` (the seek path restores the position). It
rejects three mutants: the seek path only, a handle for a stream that can
write, and a seek path without the restore of the position.

Measured result: a shorter load. The chain of 4 runs per arm (main
`5b748691` without and with this change, replay of the settled ticket,
policy pass, no sampler) gives 42.80 against 43.96 fps and a p50 of 23.12
against 22.52 ms (delta -0.60 ms, Welch t -1.42). The longest frame is
76.7 ms against 54.2 ms. The wait does not occur in the race, so the gain
of the race phase is small and not significant.

## Race DSP module lift and shared-entry stage probe

The change is in the vendor copy of this repository. It is not in the
fork `robbe1912/ps3recomp`.

| File | Content |
| --- | --- |
| `runtime/spu/spu_workload.c` | `shared_entry` flag of a stage probe; the matcher no longer trusts `hit_once` for such a probe |
| `scripts/spu/lift_ms1_debug_dsp.py` | the race module `mstream_dsp_dbg_race` (image 24) and the option `--modules` |
| `scripts/check_spu_stage_probe.py` | reference flag, random shared entries, case H, run table with 14 probes, 2 mutants |
| `scripts/check_spu_tree.py` | table row for `mstream_dsp_dbg_race_b2EF80` |

The tree holds image 20 (the debug compressor) and image 21 (the reverb)
at base `0x2EF80`. A race stages another module at that base, so the stage
probe misses and the policy thread interprets the module. The probe-miss
dumps hold the bytes. LS [0x2F000, 0x2F740) is the module (PT_LOAD at
module +0x80, 0x740 bytes). No ELF note follows. The bytes are zero up to
the codec at `0x32880`. `0x2F010` is module +0x90 (the descriptor init).
`0x2F078` is module +0xF8 (the process call: MFC GET of 384 bytes, two
float filter loops, PUT). The type name of the module is not known.

- `scripts/spu/lift_ms1_debug_dsp.py --modules mstream_dsp_dbg_race` lifts
  the module at base `0x2EF80` into the unit `mstream_dsp_dbg_race_b2EF80`
  (image 24, 7 functions, no unsupported instruction). The two entries are
  not static branch targets; `--extra-funcs` seeds them. The tree copy
  registers the unit and two stage probes: +0xF8 over module [0x80, 0x7C0)
  with fingerprint `8B06A1CF24001C90`, and +0x90 over [0xA0, 0x7C0) with
  fingerprint `2411651744D8A4F3`. The probe table then holds 14 of 16.
- Image 20 has a probe with entry 0x90 at the same lift base `0x2EF80`.
  Before this change, a probe that had hit once at its lift base hit again
  without a hash. A compressor hit followed by a race branch to `0x2F010`
  would then have dispatched the compressor function for the race module.
  `spu_probe_link_windows` now sets `shared_entry` when another probe has
  the same entry and lift base, and the matcher hashes such a probe at
  every evaluation. The affected probes are the image 20 probe at entry
  0x90 and the image 24 probe at entry 0x90. The other 12 probes keep the
  latch.

`python scripts/check_spu_stage_probe.py --iterations 400 --mutants` on
Windows (clang-cl) and on Linux (gcc, `-Wall -Wextra -Werror`) passes the
reference comparison and rejects 13 mutants. The two new mutants are the
latch kept for a shared entry and the flag set without the lift base.
`python scripts/check_spu_tree.py` on the tree copy passes with 25 units.

Measured result: the interpreted steps of the race DSP module fell from
679,157,760 to 0 in two runs of 240 s with `--native-policy-pass`,
`--spu-interp-pc-hist` and `--spu-interp-pc-hist-write 5` (reference
identity `0680d542c0e6`, candidate identity `df9773332dce`; sum of the 32
most counted lines of the last `[spu-pchist]` line in [0x2F010, 0x2F740);
the entry rows of the reference run are `0x2F078` with 82,905 and `0x2F010`
with 10,364 counts). Frame time, chain of 4 reference runs and 4 candidate
runs, last 60 s of each run: p50 23.24 ± 1.60 ms against 22.33 ± 0.39 ms,
delta −0.91 ms, Welch t −1.29 (the pass limit is below −3); fps 42.70
against 44.30; p99 29.84 ms against 28.97 ms. The chain does not pass. The
module runs on a SPURS task thread and does not block the main thread, so
the gain is one host core, not main-thread time. The `[spu-ovl]` probe HIT
line prints 16 times per process, so the log holds no line of the image 24
dispatch.

## Runtime entries of the reverb (image 21)

Reason: the lifted image 1 unit `spu_0000_at_00EDE500` reaches a staged DSP
module through an indirect call whose link value is a module offset. Its
`spu_recomp.c` holds `spu_link(0x3C50)` at line 633, `spu_link(0x3E98)` at
line 812 and `spu_link(0x43D0)` at line 1221. The same lift script names
`0x03C50` and `0x043D0` as the link values of the two compressor calls
(module +0x4B0 and +0x888). One such call serves every module that stages
at its target base, so a link value names the caller, not the callee.

Change: `scripts/spu/lift_ms1_debug_dsp.py` seeds the reverb module offsets
+0x90, +0xA0 and +0x310 as function starts and prints one per-base stage
probe per offset, as it does for the compressor. `scripts/check_spu_tree.py`
requires `0x2FD90`, `0x2FDA0` and `0x30010` as rows of
`mstream_dsp_dbg_reverb_b2FD00`.

State of the trees of this repository:

- The check passes on every lifted tree here. `temp/spu-tree-frame60/spu`,
  `build/generated/spu-tree-frametime-20261207/spu`,
  `build/generated/spu-tree-hk3/spu` and `temp/spu-tree-lane-irq/spu` hold
  the three addresses as rows, 87 lifted functions each. The branch scanner
  found +0x90 and +0x310 in those trees on its own; the new seeds pin them.
  No tree here changes with this commit.
- Those trees register a stage probe for the reverb at module +0xA0 only:
  `temp/spu-tree-frame60/spu/spu_workloads.c` line 119 (image 15, module
  relative) and line 132 (image 21, base `0x2FD00`). A probe matches a pc
  only when `pc - entry` equals its lift base, so a branch to `0x2FD90` or
  `0x30010` gets no hit today and goes to the staged interpreter.
- The two new per-base probes fill the probe table. The DSP images need 11
  registrations (compressor 5, reverb 4, race module 2: the first entry of
  a module adds a module-relative probe) and the codecs need 5, so the new
  tree copy registers 16 of the 16 slots of `SPU_STAGE_PROBE_MAX`. A later
  `spu_workload_register_stage_probe` prints `stage-probe table full` and
  drops the probe.

Measured result: none. No run log of this repository names a branch into
the reverb span `[0x2FD00, 0x31F00)`. Run `20261210T125135.301447Z` (tree
`temp/spu-tree-frame60/spu`) holds 0 `interpreting unlifted` lines and 16
probe hits, none of them image 21. A run that stages and calls the reverb
must show the gain before a build carries the new tree.

## Production PPU tree lifted with the current lifter

The production builds used the tree `ppu5-vmx-local` (Wave 1) until
2026-12-06. That tree has no whole-vector VMX emission: 17,977 calls of the
exact VMX helpers and 21,611 lane-wise vector loads and stores. The tree
`ppu5-mainlift-20261204` is the lift of the lifter of main (last change
`d096adf9`): 29,068 `ppu_vx_*` sites and 3,430 lane-wise loads and stores.
Both trees are local inputs. `config/local.json` names the tree in
`generated`. A native binding that pins a lifted body pins the body of this
tree.

Tree checks on `ppu5-mainlift-20261204/ppu`:
`python scripts/check_ppu_jumptables.py --tree <dir>` and
`python scripts/check_ppu_lift_coverage.py --tree <dir>` pass.

Measured result (2026-12-06, chain R, game commit `194e9743`, 4 runs per
arm, alternating arms, race start with idle race input, last 60 s of each
run):

| arm | exe | fps | p50 ms | p90 ms | p99 ms | over 33 ms |
| --- | --- | --- | --- | --- | --- | --- |
| tree before | `4578df444288` | 45.57 ± 0.19 | 21.78 ± 0.08 | 23.70 | 27.13 | 0.6 % |
| relift | `647fb4f92f93` | 48.94 ± 0.21 | 20.19 ± 0.08 | 22.24 | 25.68 | 0.4 % |

p50 delta −1.59 ms, Welch t −7.93. All 8 runs reached the race (4 of 4 per
arm). The relift logs 0 `[ppu] unresolved indirect call` lines. Each run of
both arms logs the same 7 `[pm-jobmod] UNRECOGNIZED module` lines.

Captured frames: the 22 menu captures of a run of each arm are equal (mean
absolute difference 0). The race captures differ as much between two runs of
one tree (mean absolute difference 11.8 and 12.8 per channel) as between the
two trees (11.9 and 12.8).

## Inline hint on the lean fastmem accessors

Game source commit: this branch. Not in the fork: `robbe1912/ps3recomp`
has no `ppu_fastmem.h`.

`vendor/ps3recomp/include/ps3emu/ppu_fastmem.h` defines the seven lean
accessors (`ppu_fm_read8` to `ppu_fm_write64`) through the macros
`PPU_FM_LEAN_READ` and `PPU_FM_LEAN_WRITE`. A translation unit that
includes `ppu_recomp.h` and uses none of them got an unused-function
warning from clang-cl. Part 4 of `scripts/check_havok_threads.py` compiles
`src/motorstorm/havok_threads.cpp` with `/W4 /WX`, so the check failed
with 7 errors. The two macros now declare the functions
`static __inline`. The inline attribute of `PPU_FM_FAST` does not change.

`python scripts/check_havok_threads.py` passes all 4 parts: 14 cases, 12
launcher mutants, 19 registration mutants and 16 hook mutants; lifted body
and real-header syntax pass in 8 trees.
`python scripts/check_ppu_fastmem_diet.py` and
`python scripts/check_ppu_fastmem3.py` pass. They reject 55 header mutants,
27 loader mutants and 78 mutants.

Measured result: none. The change is a declaration only.

## PPU lifter instruction patches (#341)

Change to `tools/ppu_lifter.py` of the vendored tools. The fork commits
`9f8c0e30` and `caefb140` are on `feat/ppu-lifter-patches`, a branch of the
the fork from `combined` `bb7386a7`. Fork PR 26 merged them into `combined`
with merge commit `e5638119`.

The game time is `frames x step`: the main game timer adds a fixed step for
each frame. Issue #341 needs a change of four guest instruction words. The
lifter had no input for such a change, so a fix needed a hand edit of the
lifted tree, and the next lift removed the edit. The four words are now a
table of this repository. [Build setup](BUILDING.md#generate) states the
entries and their limits. The lifter source holds no game bytes.

`HavokUpdate` runs `ceil(frame time x 59)` physics substeps for each frame
and divides the frame time by that count, so one substep is at most 16.95 ms.
A frame over 50.8 ms gets 3 substeps of 1/59 s. The table does not change
this logic: at 30 FPS the game runs 2 substeps of 16.7 ms for each frame, the
step of the console.

`ppu_lifter.py` gets the option `--patches FILE`. The file holds a JSON list
of `address`, `expect`, `word` and `name`. The lifter applies the list after
the decode and before it finds the function bounds. An entry applies only
when the ELF holds `expect` at `address`. A list for another build of the
ELF stops the lift before it writes a file. The lifter also stops on an
address outside the executable image, an address that is not 4-byte aligned,
two entries for one address, a word over 32 bits, an empty list and a file
that is not a list. Each patched statement gets the comment
`/* patch <name>: was 0x........ */`. The lifter prints
`patches: N instruction word(s) replaced from FILE`. Without `--patches`,
the output of the lifter does not change.

`caefb140` makes the `comment` attribute optional in `lift_function`. The
fork tests `test_ppu_cs_epilogue_restore.py`, `test_ppu_vcmp_record_cr6.py`
and `test_ppu_vmx_lanes.py` build instructions as `SimpleNamespace` objects
without that attribute. The first form of the option read the attribute on
each instruction and stopped these tests with `AttributeError` in the fork CI
(Linux jobs of fork PR 26). The vendor copy of this repository holds the same
4 lines.

The fork CI of the merged head fails in the Linux jobs at 3 tool tests that
require Windows D3D12 (`test_cpu_surface_prefetch_gpu.py`,
`test_rsx_snapshot_gpu.py`, `test_rsx_texture_gpu.py`), in the Windows jobs at
`STL1000` of the runner image, and the macOS jobs were cancelled. The two
commits change Python tools only. The Release workflow passes on Linux, macOS
and Windows.

To reproduce the lift of the four words, follow
[build setup](BUILDING.md#generate): `python scripts/project.py generate
--stage ppu` with the debug ELF. The lifter prints
`patches: 4 instruction word(s) replaced`. The patch comments are in the
translation units of `main` and `Config::Config`.
`python scripts/project.py generate --stage ppu --no-patches` lifts the ELF
words as they are. That tree has no patch comment. Each lift needs its own
output directory, because generation refuses an existing tree.

Checks:
- `python tools/test_ppu_lifter_patches.py` in the fork worktree:
  `PASS: --patches replaces two words, prints them, and rejects seven wrong lists`
  and `PASS: lift_function takes instructions without a comment attribute`.
- `python scripts/check_ppu_lifter_patches.py` runs in the `audit` job of
  `source-audit.yml`. The lifter replaces two words and rejects seven wrong
  lists. Both tables are valid. The check rejects 8 wrong fields: a wrong
  `expect` and a wrong `word` of each of the four debug entries. With
  `--elf <debug ELF>`, the four words of the ELF equal `expect`.
  The check also lifts instructions that have no `comment` attribute.
- Lift proof of the four entries (2026-12-07, debug ELF, production function
  list and import stubs): the lifter of this branch lifted `main` and
  `Config::Config` without the table and with the table. The control of each
  function is equal to its text in the baseline tree `ppu5-mainlift-20261204`
  (1777 and 336 lines). The patched lift differs in the four statements only.
  Each has its patch comment. The source grows by the four comment lines
  (1779 and 338 lines). The sites are in `func_000130C4` (`main`,
  `ppu_recomp.cpp_000.cpp`) and `func_0046DFE4` (`Config::Config`,
  `ppu_recomp.cpp_002.cpp`).

Measured result: none for the option. A lift without `--patches` does not
change. The frame time result of the four entries is open (#341). The A/B run
of the four-word executable is in progress.

Limits: the proof covers two functions, not a full tree. The retail table
was not lifted or run. It holds the two timer entries only; [build
setup](BUILDING.md#generate) states the warning.

## SPU launch hook: step count and LS-0 job end of a job context

Game source commit: this branch. Not in the fork.

Reason: the dense sampler dump of the race (reference build `0680d542c0e6`,
Havok wait of the main thread) holds `spu_task_launch_check` at 2.1 percent
and `spu_check_stack_reset` at 2.4 percent of the busy time of the raw SPU
threads (`spu_async`). Each hop of a job context calls
`spu_task_launch_check`. The call calls `spu_check_stack_reset` again. The
resolver has the same check at its tail. No stack-reset entry is registered
in this game, so neither check iterates. The two calls are the cost.

1. `spu_context.h` adds the bit `SPU_ADM_LAUNCH_JOB_STEPS` of the admission
   word. `spu_admission_read` (`spu_native_owned.h`) sets the bit when the
   launch options hold no trace option and no stack-reset entry is
   registered.
2. With the bit, `spu_hop_launch` holds the step count and the LS-0 job end
   of a job context. The hook makes the call only at the step where that end
   can hold: a counted step, pc 0 and an image. The call counts that step.
   The hook counts each other step. The hook makes the call on each hop while
   the flow record of the policy module is armed for the context.
3. `spu_task_launch_check` and `spu_check_stack_reset` keep their bodies.

`python scripts/check_spu_admission_fold.py --mutants` now rejects 33
mutants. Five are new: the block of the hook removed, the switch ignored, the
LS-0 end skipped, the step counted twice and the step not counted. Mode `env`
holds that a trace option keeps the call.

Measured result: chain of this branch (4 runs per arm, candidate `e936d4d5216e`
against the reference `0680d542c0e6`, both with `--native-policy-pass`): p50
22.20 +- 0.48 ms against 21.56 +- 0.26 ms, Welch t -1.49. The chain does not
pass. Dense sampler dump of the race, raw SPU threads during the Havok wait
of the main thread: `spu_check_stack_reset` fell from 2.44 to 0.00 percent of
the busy time and `spu_task_launch_check` from 2.34 to 0.00 percent.

## SPU stage hash memo: 16 ways per set

Game source commit: this branch. Not in the fork.

Reason: the dense sampler dump of the race (reference build `0680d542c0e6`,
wait of the main thread for SPURS jobs) holds `stage_hash_bytes` at 2.05
percent of the busy time of the lanes (`spurs_pm`), 1.79 percent on the FNV
loop of `stage_hash_plain`. A lane hashes plain when its load matches no way
of its memo set. A set held 4 ways and gave a free way in round-robin order.
A lane of MotorStorm alternates between its policy images and more than four
job images. With more images than ways, the round-robin order gives the way
of an image to the next image before the first image comes back. Then each
load of each image hashes again.

1. `spu_channels.c` sets `SPU_STAGE_MEMO_WAYS` to 16. The bytes of the ways
   are static (about 34 MB for the 16 sets). The system commits only the
   pages that a record touches.
2. The hash, the record format, the way selection and the victim order do
   not change. The registry keys do not change.

`python scripts/check_spu_overlay_note.py --mutants` holds the new capacity
in step 4 of its corpus: four ways are full, twelve more load shapes of one
image each hash one time, and a second round of the twelve hashes no byte.
The ninth mutant `memo-ways-four` sets the ways to 4 and fails this rule.

Measured result: dense sampler dump of the race, lanes (`spurs_pm`), last 60
seconds: `stage_hash_bytes` fell from 3.63 to 0.25 percent of the busy time of
the lanes, and from 2.05 to 0.24 percent during the wait of the main thread
for SPURS jobs. The chain of the branch does not pass (see the entry `SPU
launch hook`).

## SPU drain loop: the dispatch timing switch is inline

Game source commit: this branch. Not in the fork.

Reason: without `SPU_INTERP_STATS`, each dispatch of a drain body made one
call to `lt_dispatch` and one call to `lt_enabled` (a thread-local switch
that each thread reads one time). The dense sampler dump of the race
(reference build `0680d542c0e6`, wait of the main thread for SPURS jobs)
holds `lt_enabled` and `lt_dispatch` at 0.46 percent of the busy time of the
lanes (`spurs_pm`).

1. `spu_drain.c`: `lt_dispatch` is inline and holds one test of the switch
   (`lt_on`). The timed body is the function `lt_timed`; the inline function
   calls it only with the timing on.
2. `spu_drain_call` reads the switch of the thread before a drain body runs,
   so the switch is 0 or 1 inside a drain body. With `SPU_INTERP_STATS=1`
   each dispatch is one timed frame, as before.

`python scripts/check_spu_execution_observer.py --mutants --syntax` builds
`scripts/fixtures/spu_drain_timing.c` with the production timing block
(`enum { LT_SLOTS ... }` to the end of `lt_dispatch`). With the timing off,
1003 lifted calls make no timed frame. With the timing on, they make 1004
timed frames, 1003 of depth 1, and the frame of the resolver keeps its image
and its pc. The source audit holds that `lt_dispatch` tests `lt_on` inline
and holds no `lt_enabled`.

Measured result: dense sampler dump of the race, lanes during the wait of the
main thread for SPURS jobs: `lt_enabled` and `lt_dispatch` held 0.46 percent
of the busy time before the change; after it they are below the 34 largest
host entries (0.31 percent). The chain of the branch does not pass (see the
entry `SPU launch hook`).

## SPU dispatch timing: the entry goes to the probed slot

Game source commit: this branch. Not in the fork.

Reason: `SPU_INTERP_STATS=1` times each dispatch of a drain loop and keeps
the self time per image and pc in 64 slots. The search found the slot of the
hash of the pc (the first free slot or the slot of the entry), but the code
wrote the entry into the slot number of the probe. Then two entries with
different keys could merge, and the top list of the report lost frames.

1. `spu_drain.c`: `lt_timed` writes the entry to the probed slot. A full
   table still resets slot 0.

`python scripts/check_spu_execution_observer.py --mutants --syntax` holds
this rule in `scripts/fixtures/spu_drain_timing.c`: pc 0x1234 (image 7)
hashes to slot 61 and keeps 1003 frames, and the frame of the resolver (image
0xFFFFFFFF, pc 0x4000) hashes to slot 0. With the old code the fixture fails
on slot 61.

Measured result: none on the frame time. The option is off in the game runs.
`check_spu_execution_observer.py` holds the slot counts with the timing on.

## Wave 3 lane stack

Game source commit: this branch. Not in the fork.

Reason: one chain measures the lane changes of Wave 3 together against `main`
(`1e409147`). The branch holds the commits below in this order. Each commit
keeps its own entry above.

1. perf(spu): add kernel-home pass for policy lanes (pull request #439)
   (PR 404, cherry-pick of `39664c878b`).
2. run: add --spu-pm-home-pass for the chain (pull request #439) (PR 404,
   cherry-pick of `57500281d2`).
3. perf(spu): count job steps in the launch hook (pull request #439) (PR 411,
   cherry-pick of `4b240419`). The conflict in
   `scripts/check_spu_admission_fold.py` is resolved: the check keeps the
   mutants of PR 404 and the mutants of PR 411.
4. perf(spu): hold 16 stage memo ways per set (pull request #439) (PR 411,
   cherry-pick of `55c3073d`).
5. perf(spu): inline the dispatch timing switch (pull request #439) (PR 411,
   cherry-pick of `6e07b185`).
6. fix(spu): time dispatches into the probed slot (pull request #439) (PR 411,
   cherry-pick of `de1a990f`).
7. docs: measured results of the SPU dispatch diet (pull request #439) (PR 411,
   cherry-pick of `8014778d`).
8. perf(spu): float scope over the top-level run (pull request #439)
   (cherry-pick of `1685ea40`). The scope in `spu_run_with_halt` opens before
   the `setjmp` switch and closes after it.

Measured result: pending.
## SPU dispatch diet: scan skip and quiet image list (#391)

Fork branch `perf/spu-dispatch-diet` from `carry/wave3-vendor` `6855e7fe`
(fork PR 25). Fork PR 29 holds the commits as a draft into `combined`. The
fork test `tools/test_spu_admission_fold.py` (`70f9a324`) holds the proof of
the admission word of the section above with 56 mutants. It passes in
`mv-ci-linux:latest` (`PASS spu_admission_fold`, exit 0).

1. Fork `f526dc01`, game `25b4fed1`: skip the stack-reset scan without entry.
   Switches: none.
   `spu_task_launch_check` called `spu_check_stack_reset` on each hop, also
   while no entry was registered. The admission word holds
   `SPU_ADM_NO_STACK_RESET` then. The check reads the word and makes the scan
   only without that bit. `spu_check_stack_reset` has no effect without an
   entry, so the guest state does not change. A registration calls
   `spu_admission_retake()` and takes the word again, as before.
2. Fork `d94bbd57`, game `053268e5`: `SPU_LAUNCH_QUIET_IMAGES` list.
   Switches: `SPU_LAUNCH_QUIET_IMAGES=<id>[,<id>...]`, empty by default.
   A named job image skips the LS-0 end check and the exit trace of
   `spu_task_launch_check` on each hop. The hop counts the step. The list
   does not apply to a policy context, to a trace option, or while a
   stack-reset entry is registered. `spu_launch_flags_init` reads the list one
   time per process and writes it before it publishes the launch options. A
   value that is not an image ID 0 to 255 stops the process. With the list
   set, a job of a named image that returns to LS 0 does not halt.

Checks:
- `python scripts/check_spu_admission_fold.py --mutants` in the game
  worktree: `PASS spu_admission_fold`, exit 0. Modes `env`, `fold` and
  `env-quiet` pass. `env-quiet-above`, `env-quiet-negative` and
  `env-quiet-text` stop with `invalid SPU_LAUNCH_QUIET_IMAGES`. The check
  rejects 52 mutants: the 28 of the section above, 5 of the launch hook, 2 of
  the scan skip and 17 of the list. The audit and the fixture both run on each
  mutant.
- `python scripts/check_repository.py`: `PASS: 1007 staged source files`.
- `python scripts/check_docs.py`: `PASS: 30 documentation pages`.
- Fork CI on `07d487c8` (before the rebase): Linux and Windows fail at
  `SPU extended float values and interpreter`, a test of the carried base.
  Release: `win-x64` and `linux-x64` pass, `mac-arm64` was cancelled. The
  fork base `6855e7fe` holds two fixes of that test. The runs on `ef0ad6da`
  were queued when this section was written.

Measured result: none. A/B pending.

Limits: the list is an option of a run. The image ID of a job is the image
number of `spu_begin_image`, not an address. The proof covers the hop hooks
and the launch check with fakes. It does not cover a job that runs past LS 0
with the list set.

## Stale reads of the exposure target

Fork branch `perf/cpu-surface-stale` on `combined`, commit `c783bad020`
([draft runtime PR #32](https://github.com/robbe1912/ps3recomp/pull/32)).
`rsx_cpu_surface.inc` gains `RSX_CPU_SURFACE_STALE`, a list of up to four RSX
surface offsets (none by default) that shares the prefetch entries. A read of
a listed surface that holds a completed copy keeps that copy and notes the
surface. The prefetch refresh lands a completed copy that is newer than the
guest copy and has its layout, and never waits for the GPU. Snapshots and the
retire copy stay coherent.

This game tree is a port. `vendor/ps3recomp/libs/video/rsx_cpu_surface.inc`
and `rsx_d3d12_backend.c` equal no commit of the fork, because the surface
work of fork PRs 8 and 9 is still open. The fork holds the renderer side: the
stale list, `cpu_surface_stale_keep` in `cpu_surface_read`,
`cpu_surface_stale_land` in the prefetch refresh and the exit counts. Lines
that exist in the game tree only: the views publish `held` and `stale`
(`cpu_surface_view_update`, `cpu_surface_view_slot`), the probe core
`cpu_surface_view_probe_held` reads the range and the copy state of one
version of a view, and `cpu_surface_stale_request` serves the read on the
calling thread before the queue of `cpu_surface_request`. The land ends with
`cpu_surface_view_update` and does not call `gpu_scale_drained_all`. Launcher:
`run.py --cpu-surface-stale 02A30480`.

Fork test: `tools/test_cpu_surface_stale.py` covers the renderer side (10
mutants). Game check: `check_cpu_surface_stale.py` covers both sides in the
game file (22 compiled mutants and 9 wiring mutants). No frame time was
measured. The riding budget of 2026-12-07 names up to 3.61 ms of main-thread
wait in `cpu_surface_request` per riding frame for this lever.

## PPU flat lookup table for low addresses

Fork branch `perf/ppu-icall-flat` (`6917bcfdbf`, draft fork PR 35 into
`combined`).

1. Add `vendor/ps3recomp/runtime/ppu/ppu_flat_lookup.h` with `PpuFlatTable`
   covering aligned guest addresses below 16 MiB (`0x00000004..0x00FFFFFC`).
   Slot 0 stays null so address 0 keeps the null-target sentinel path.
2. Populate `g_fn_flat` on insert and overwrite in `ppu_register_function`,
   check it first in `ppu_lookup` and `ppu_lookup_icall`, and dispatch hits
   directly in `ps3_indirect_call` when diagnostics are off and recursion depth
   is at most 4000. PRX targets (`>= 0x01000000`), misaligned targets, address
   0, and depth overflow fall back to `ps3_indirect_call_impl<false>`.
3. Check: `scripts/check_ppu_flat_lookup.py` builds the production header and
   loader slices against `scripts/fixtures/ppu_flat_lookup.cpp` and rejects
   10 mutants.

Measured result: none. A/B pending.

## The sound follows the output device chosen in Windows

Fork branch `review/617-lead` (`f463fed5`, `504dfd62`, `7288bf3f`).
The last change limits retries after the output device stops working.

`libs/audio/cellAudio.c` opened the default output device of Windows once, at
the first `cellAudioInit`, and kept it. When another output was chosen while the
game ran, the sound stayed on the old one, and when the device was unplugged or
changed its format, the game stayed silent until it started again.

Now a thread of its own (`audio_device`) opens and closes the devices:

- Windows tells it about another default output (`IMMNotificationClient`). It
  compares the id of the device, so news about the same device, a microphone or
  a property do nothing.
- It opens the new device while the mixing thread still plays on the old one.
  The mixer takes a ready output before it returns a failed one. If the old
  output refuses a buffer, the mixer can send that block to one replacement.
  It tries a busy output up to 16 times per block. If a reopened output
  has not yet consumed frames, the mixer retires it on the first refusal
  instead of delaying the next game event. The mixer does not repeat a
  failed release. Windows might already have accepted that block.
- The old output has up to 100 ms to play its queue if it still works. The
  two outputs can play at the same time. A delay, a stopped device or an
  unplugged device can cause a gap. Playback is not guaranteed to be gapless.
- After a loss, the thread can reopen the same device immediately. It then
  limits further attempts to reopen that device to one per second, even
  if `Start` fails with a notification waiting. A different default does
  not have to wait. The game clock paces the mixer without an output
  and until a reopened output consumes frames. A full stream has 250 ms to
  make room. These limits do not cancel a blocked driver call.
- If the new stream cannot start or hold one block, the old output stays
  active. If Windows refuses notifications, the thread checks the default
  output each second until Windows accepts the callback.
- The stream asks Windows to convert (`AUTOCONVERTPCM` and
  `SRC_DEFAULT_QUALITY`, as sp00nznet/ps3recomp#385 does), so an output with
  another rate or number of channels works too.

There is no game switch. The SDL2 output is as it was. An output that was
chosen for this program alone in the volume mixer of Windows is not tested.

`scripts/check_audio_output_follow.py` (Windows) compiles `cellAudio.c` with
devices made of memory. It chooses another one that opens slowly, unplugs it,
leaves none, gives one that cannot be opened at first, changes a format, and
changes back and forth faster than a device opens. It checks numbered blocks
as each memory device consumes them, including the end of the old queue.
It checks a ready replacement during a failed write, a missed return signal,
repeated failures after start, recovery and shutdown. It queues a notification
before a failed restart and checks the next retry time. It checks game events
when a reopened output refuses `GetBuffer`. It tests broken copies and four
failed or empty device lists. With `--devices` it opens the real
outputs in silence. The test selects the output for this process. It does not
change the Windows default or measure audible playback.

Measured on the owner's host (i7-12700K, Windows 11, two outputs): the change
takes 17 to 32 ms from the news of Windows, a device opens in 11 to 91 ms, and
the longest gap between two blocks was 12 to 15 ms. The owner also changed the
output during a race: the sound moved to the other device.

## The buffers of the audio ports have no other address (`spu_ea_alias.c`, `cellAudio.c`)

Game source commit: this branch. An SPU address is taken for the second address of an
allocation when that one lies `0x05000000` below it and the address itself belongs to
no allocation. `cellAudioPortOpen` places the buffer of a port itself, at `0x58000000`
and up, and did not tell it. When the title got a block of memory over `0x53000000`,
each block that the SPU mixer wrote into the buffer went there: the port was silent
until the next start of the program, and 64 KB of the title's memory were overwritten
all the time. The table has 32 places, so only one of the first 32 allocations can do
it. That depends on the way through the menus: 1 of 380 recorded sessions on a Steam
Deck had it, and a memory dump of that session has the sound at `0x53000000`.

`sysmem_alias_own` records such memory. Its addresses stay as they are, and
`sys_memory_allocate` does not place a block on it. In long sessions the blocks came
that far: the addresses of freed blocks are not used again, about 8 MB for each race.

The check is `check_audio_ring_address.py`: the production allocator, the translation
and `cellAudioPortOpen` with the layout of the silent session; 12 broken versions fail.

The fork `robbe1912/ps3recomp` carries the two hunks on branch `review/pr662-audio-ring`,
commit [`2a5f079da323`](https://github.com/robbe1912/ps3recomp/commit/2a5f079da323b1eabceffd91844b1a2ff9510398)
(parent `4bb5be08` of `combined`). Its two files differ from the copies here in older lines.

## XInput poll: back off disconnected ports

Fork branch `perf/pad-xinput-disconnect-backoff` (`6568cc129a4a`, fork PR 40
into `combined`). Game carry `vendor/ps3recomp/libs/input/cellPad.c` takes
the fork patch only; the vendor-only includes and the keyboard key map stay.

`pad_poll_xinput` keeps the loop over the XInput ports (`0..3`). A port
that returns no device is probed again after `PAD_XINPUT_RESCAN_MS`
(1000 ms), not on each sweep. A connected port is polled on each sweep.
`s_xinput_connected[]` holds the XInput state of each port. It is separate
from `s_host_state[0].connected`, which the keyboard fallback sets.

Reason: the Chain D main-thread wait table of the Wave-4E build
(`1cab9397b8c3`) holds 174 of 24,700 samples (`0.70%`) in
`CFGMGR32.dll` and `DEVOBJ.dll` under `XINPUT1_4.dll`. The pad sweep
called `XInputGetState` on each of the 4 ports each 4 ms, also on a
port with no device.

Check: `python scripts/check_pad_xinput_backoff.py` compiles the
production `cellPad.c` with a fake XInput layer and a fake clock. It
covers the 4-port cap, the 1000 ms back off, hot-plug detection, unplug,
port 0 with the keyboard fallback active, and re-init. It passes on Linux
Docker and on Windows.

Measured result: none. A/B pending.
## SPU hot path: cached environment lookups and quiet stage logs

Fork branch `perf/spu-argwatch-cache` on `combined`, commit
`fe71e355ab9eea9518346bdff35f774730c0055d`. Carried into
`vendor/ps3recomp/runtime/spu/spu_channels.c`. The three gates in items 2 to 4
are vendor-only MotorStorm diagnostics; they exist in no fork commit.

Reason: the dense lane profile of the race
(`temp/briefs/lane_w4e_profile_sym.txt`, 6 lanes, 59,426 busy samples) puts one
UCRT leaf at 687 self samples (1.16 percent of the busy time of the lanes)
under `spu_run_with_halt` (`spu_channels.c:800`) and at 468 more (0.79 percent)
under `spu_run_policy_module` (`spurs_policy.c:525`). That leaf is the C
runtime's global environment lock: every call to `getenv` takes it, and both
functions called `getenv` once per SPU quantum. The `[pm-jobmod]` staged dump
costs 5 lines of `stderr` per call; the `native.err` of a race of 2026-12-05
holds 1,058 of them -- 5,290 lines, one per `stderr` mutex handover among the
six SPU threads.

1. Fork `fe71e355`, game: this branch. `spu_channels.c` caches
   `SPU_ARGWATCH` in `static int s_aw` the first time `spu_run_with_halt` reaches
   the trace, so the switch is read once per process. Switches: none; the
   option keeps its name and its 8-record cap.
2. `spu_channels.c`: the periodic `[pm-jobmod]` staged-image dump (`DMP16` of
   LS 0xC00, 0xEB0 and 0x11B0 plus the state line and the `fflush`) now runs
   only with `SPU_JOBMOD_STAGE_LOG=1`. Switches: `SPU_JOBMOD_STAGE_LOG=1`
   (default off; any other value is off too). The first 16 stages still log
   unconditionally, because they prove that each job module registered.
   `SPU_JOBMOD_DISPATCH_LOG` is unchanged and covers the other `[pm-jobmod]`
   line (`DISPATCH`).
3. `spurs_policy.c`: `spu_run_policy_module` caches `SPU_PM_INTERP` in
   `static int s_pminterp`. Switch: none; the option keeps its name. The lifted
   policy entry still skips the walk-in pc the same way.
4. `spurs_policy.c`: the quantum timer, `spu_gread_arm`/`spu_gread_disarm`, the
   `[pm-ring]` sample and the `[pm-slow]` capture now run only with
   `SPURS_PM_DIAG=1`. Switches: `SPURS_PM_DIAG=1` (default off; any other value
   is off too). Unconditional they cost two `ps3_ms_now()` calls and one ring
   arm per quantum, and -- once the 4-log cap is spent -- one shared atomic per
   quantum whose value no reader ever sees again. With the switch on, `s_slowq`
   now counts only the quanta that pass the slow test (`dt > 50` ms or
   `bails > 200`), so the cap of 4 spends itself on slow quanta and not on the
   first 4 quanta of the run. `spu_run_with_halt(entry, ctx)` runs
   unconditionally in both modes; the guest-read ring is a trace of its own
   (`SPU_GREAD_RING`) and no correctness path reads it.

Checks:
- Object compile of both files with `mv-ci-linux:latest`
  (`clang -std=c17 -Wall -Wextra -Wno-unused-parameter -fno-strict-aliasing
  -ffp-contract=off -O2`, the flags of `ps3recomp_runtime`): exit 0. Warning
  signature identical to the base, 13 for `spu_channels.c` and 4 for
  `spurs_policy.c`. Zero warnings from the new lines.
- Object compile of both files with the VS LLVM `clang-cl` under
  `vcvars64.bat` (`/std:c17 /W3 /wd4100 /wd4244 /wd4267 /wd4996
  /experimental:c11atomics`, the flags of `ps3recomp_runtime`): exit 0,
  warning signature identical to the base (9 and 4).
- `python scripts/check_spu_native_owned.py`: exit 0. It compiles the real
  `spu_channels.c` and `spurs_policy.c` and runs every owned, policy, nested,
  irq and stop-boundary mode, with and without `SPU_PM_INTERP=1`, plus the four
  `SPU_JOBMOD_DISPATCH_LOG` cases.
- `python scripts/check_spu_inplace_merge.py`: `PASS: SPU in-place merge
  contract and 27 mutants rejected`, exit 0.
- `python scripts/check_spu_mfc_registry.py`: exit 0; the production variant
  reports `checks=16 failures=0 warm_locks=0`.
- `python scripts/check_spurs_policy_counters.py`: exit 0 (`PASS actual
  compiled kernel intercepts`, `PASS actual interpreted kernel intercepts`,
  `PASS actual persistent scheduler worker productivity and idle rounds`).
- `python scripts/check_spurs_policy_arguments.py`: `policy-u64 failures=0`,
  exit 0.
- `python scripts/check_spu_native_policy_pass.py`: exit 0, all four values of
  `SPU_NATIVE_POLICY_PASS`.

Measured result: none. A/B pending.

Limits: each gate is a process option, read at the first quantum that reaches
it and fixed from then on; a `setenv` after that first quantum does not change
it. The gates hide logs, they add none. `scripts/run.py` clears `SPU_*` before
it launches, so `SPU_JOBMOD_STAGE_LOG` reaches the game only from the admitted
execution environment of a run; `SPURS_*` names are not on that clear list, so
an inherited `SPURS_PM_DIAG=1` stays live. That matches the two switches the
same function already holds, `SPURS_PM_CLAIMLOG` and `SPURS_PM_PIPE`; both of
those were left as they are, because each is read once per process and each
guards its whole body.

## SPU in-place merge active mask and compact MFC registry

Fork branch `perf/spu-ipm-mfc-fast` carries two atomic changes from
`robbe1912/ps3recomp` into the game vendor tree:

1. Fork `be5a05a9`: skip in-place merge helpers for single-image contexts whose
   image is outside `SPU_INPLACE_MERGE_IMAGES`. `spu_context` caches
   `ipm_image` and `ipm_image_ok`. Contexts whose issuer can change keep the
   full record path.
2. Fork `9c8086ce`: track live slots in `spu_ipm_state` with a 64-bit
   `active_mask` visited by bit-scan (`ctz`/`clz`, newest-first with bit
   rotation on PUT) instead of scanning all 64 slots linearly. Expand
   `spu_mfc_registry.h` from 8 to 32 inline slots, split compact `s_mfc_owners`
   pointers from 64-byte-aligned `s_mfc_engines` slots, and keep generation
   refreshes lock-free for all 32 inline owners.

Checks:
- Fork `mv-ci-linux:latest`: `gcc` and `clang` pass `test_spu_mfc_registry`
  (`checks=12 failures=0 warm_locks=0`) and `tools/test_spu_inplace_merge.py`
  (30 mutants rejected). CMake `ctest` passes `spu_dispatch_checks`,
  `spu_float_simd`, and `spu_mfc_registry`. Windows `clang-cl /W4 /WX` passes
  `test_spu_mfc_registry`.
- Game worktree: `python scripts/check_spu_mfc_registry.py` (`checks=18
  failures=0 warm_locks=0`, all 3 mutants rejected) and
  `python scripts/check_spu_inplace_merge.py` (30 mutants rejected).

Measured result: pending. A/B measurement queued.

## RSX flip pipeline 1 of 5: the idle pump takes no lock for an empty queue

Fork branch `perf/rsx-flip-pipeline` on `combined`, commit `c34394ae`
(`perf(rsx): guard idle pump with head hint`). Carried into
`vendor/ps3recomp/libs/video/rsx_cpu_surface.inc`. This game tree is a port.
The fork file and the game file are not equal, so the game commit applies the
same change to the lines of this tree.

Reason: item 8 of the brief `rsx_flip_pipeline.md`.
`rsx_d3d12_backend_pump_messages` calls `cpu_surface_snapshot_pending` and
`cpu_surface_service(0)` at every pump. The frame clock pumps every 1 to 2 ms,
so about 20 times per frame. Both calls take `s_cpu_surface_lock`, also when
the queue is empty. The client takes the same lock in `cpu_surface_request`.
`cpu_surface_flush_wanted` reads the atomic head of the queue first. The two
other calls now read it too.

1. `rsx_cpu_surface.inc`: `RSX_HEAD_HINT=1` makes `cpu_surface_service` and
   `cpu_surface_snapshot_pending` return before the lock while the atomic head
   of the queue is null. The switch is off by default. Only the value `1` is
   on. `cpu_surface_init` reads it once. The owner registration of
   `cpu_surface_service` stays first. With the switch off, each site reads one
   static and takes the old path. Pass it with `run.py --rsx-switch
   RSX_HEAD_HINT=1`. `run.py` strips an inherited `RSX_*` variable.
2. No wake is lost. The client queues its request, then sets the FIFO kick
   event. A request that arrives after the head read of one pump sets the
   event after that read. The event is auto-reset. The next wait of the frame
   clock returns at once, and the next pump serves the request. Such a
   request waits for one pump period, at most.
3. `cpu_surface_shutdown` prints one line per switch of this series to the
   renderer log (`native.err`), also when the switch is off:
   `[RSX_FLIP_PIPELINE] switch=RSX_HEAD_HINT on=1 ran=N fell_back=M
   wait_ms=X.XXX`.
   - `ran` counts the lock acquisitions that the hint spared. An idle pump
     counts two: one in `cpu_surface_service` and one in
     `cpu_surface_snapshot_pending`.
   - `fell_back` counts the calls with the switch on that took the lock,
     because a request was queued.
   - `wait_ms` is the sum of host milliseconds that the process waited on the
     new path. The new path of this switch never waits, so the value is 0.

The line does not show a frame time. It does not count the lock traffic of the
client. It does not tell how long a request waited for its pump.

Checks:
- `python scripts/check_rsx_flip_pipeline.py` (Windows, `vc_run.py`; Linux,
  `mv-ci-linux:latest`): exit 0. Scenario `head-hint`: the switch off gives
  the trace of the old statements, the switch on takes no lock in 3 idle
  pumps and `ran=6 fell_back=2`. 4 mutants rejected.

Measured result: none. A/B pending.

Limits: the estimate of the brief is below 0.1 ms per frame. The pump still
reads the environment switch statics and the head of the queue. The client
side of the lock is not changed.

## RSX flip pipeline 2 of 5: reads are served at the drain boundary

Fork branch `perf/rsx-flip-pipeline` on `combined`, commit `b4a2b27c`
(`perf(rsx): serve prompt reads at drain boundary`). Carried into
`vendor/ps3recomp/libs/video/rsx_cpu_surface.inc`,
`vendor/ps3recomp/libs/video/cellGcmSys.c`,
`vendor/ps3recomp/libs/video/rsx_fifo_boundary.h` and
`vendor/ps3recomp/libs/video/rsx_d3d12_backend.c`. This game tree is a port.
The fork files and the game files are not equal, so the game commit applies
the same change to the lines of this tree.

Reason: item 6 of the brief `rsx_flip_pipeline.md`.
`cpu_surface_capture` runs for every recorded draw and clear. Its call to
`cpu_surface_service_ready` takes `s_cpu_surface_lock` when a request is
queued. The client takes the same lock in `cpu_surface_request`.

1. `rsx_cpu_surface.inc`: `RSX_SERVICE_AT_BOUNDARY=1` removes the service
   call from `cpu_surface_capture`. `cpu_surface_pending_add` stays in each
   draw. The new handler `cpu_surface_drain_boundary` calls
   `cpu_surface_service_ready` once. The switch is off by default. Only the
   value `1` is on. `cpu_surface_init` reads it once. With the switch off, the
   draw takes the old path and reads one static. Pass it with `run.py
   --rsx-switch RSX_SERVICE_AT_BOUNDARY=1`.
2. `cellGcmSys.c`: `cellGcm_set_drain_boundary` stores one handler.
   `gcm_rsx_process_fifo_unlocked` calls it once at the normal end of a drain,
   before the reference publish. The two early returns before the walk do not
   call it. The FIFO lock is held during the call. The handler does not
   reenter the FIFO. `rsx_fifo_boundary.h` declares the function.
3. `rsx_d3d12_backend.c`: `rsx_d3d12_backend_init` registers the handler only
   when the switch is on. `rsx_d3d12_backend_shutdown` clears it. The idle
   pump keeps its `cpu_surface_service(0)` in both modes.
4. `cpu_surface_shutdown` prints
   `[RSX_FLIP_PIPELINE] switch=RSX_SERVICE_AT_BOUNDARY on=1 ran=N
   fell_back=M wait_ms=X.XXX`.
   - `ran` counts the recorded draws and clears that did not call
     `cpu_surface_service_ready`.
   - `fell_back` is always 0. The switch has no fallback path.
   - `wait_ms` is always 0. The new path does not wait.

The line does not show a frame time. It does not count the reads that the
drain boundary or the pump served. It does not show how long a read waited.

Checks:
- `python scripts/check_rsx_flip_pipeline.py` (Windows, `vc_run.py`; Linux,
  `mv-ci-linux:latest`): exit 0. Scenario `service-boundary`: the switch off
  gives the trace of the old statements. The switch on does not serve at a
  recorded draw and serves both reads at the drain boundary, with
  `ran=1 fell_back=0`. Mutants `capture-still-serves` and
  `boundary-ignores-switch` are rejected, with the 4 mutants of switch 1.
- `python scripts/check_cpu_surface_prompt.py`: exit 0 on Windows and on
  Linux. It pins the service call after the pending add and the order of the
  pump.

Measured result: none. A/B pending.

Limits: the estimate of the brief is 0.1 to 0.2 ms per frame [INFERENCE]. A
read that does not overlap a pending target now waits for the next drain
boundary or pump. Before, the next recorded draw served it. The frame clock
runs the pump and then the drain, on one thread. `--cpu-surface-prompt` stays
as the control. With the prompt service off, `cpu_surface_service_ready`
returns before the lock in both modes.

## RSX flip pipeline 3 of 5: a listed surface is copied in the batch that writes it

Fork branch `perf/rsx-flip-pipeline` on `combined`, commit `e0b6b2a2`
(`perf(rsx): copy listed surfaces in writer batch`). Carried into
`vendor/ps3recomp/libs/video/rsx_cpu_surface.inc` and
`vendor/ps3recomp/libs/video/rsx_d3d12_backend.c`. This game tree is a port.
The fork files and the game files are not equal, so the game commit applies
the same change to the lines of this tree.

Reason: item 3 of the brief `rsx_flip_pipeline.md`.
`cpu_surface_prefetch_issue` records the copy of a listed surface on its own
command list and submits that list behind the batches submitted so far. That
is one more command list and one more fence value for each copy.

1. `rsx_cpu_surface.inc`: `RSX_COPY_INTO_WRITER_BATCH=1` adds
   `cpu_surface_prefetch_append`. It records the copy of each listed surface
   on the command list of the batch whose draws wrote that surface. The two
   layout transitions of the copy are in the same list, so they give the
   surface back its state `r->st`. `OMSetRenderTargets` unbinds a listed
   surface that the last draw still has as its target. An entry stays alone
   when the GPU still writes its readback buffer, or when no surface of the
   entry moved since its last copy.
2. `rsx_d3d12_backend.c`: `render_frame` calls `cpu_surface_prefetch_append`
   after its last draw and before `Close`. It calls
   `cpu_surface_prefetch_appended` after `ExecuteCommandLists`. That function
   signals the prefetch fence and moves each entry to the new generation.
3. The body of `cpu_surface_prefetch_issue` is now in two helpers,
   `cpu_surface_prefetch_readback` and `cpu_surface_prefetch_record`. The old
   path calls the same helpers.
4. `cpu_surface_copy` counts a read of a listed surface as a fallback when the
   entry does not hold the current generation. That read takes the old copy
   path.
5. The switch is off by default. Only the value `1` is on. `cpu_surface_init`
   reads it once. With the switch off, `cpu_surface_prefetch_append` clears
   one counter and returns after one static read.
   `cpu_surface_prefetch_appended` returns at once. Pass the switch with
   `run.py --rsx-switch RSX_COPY_INTO_WRITER_BATCH=1`. The switch needs a
   list in `RSX_CPU_SURFACE_PREFETCH`.
6. `cpu_surface_shutdown` prints
   `[RSX_FLIP_PIPELINE] switch=RSX_COPY_INTO_WRITER_BATCH on=1 ran=N
   fell_back=M wait_ms=X.XXX`.
   - `ran` counts the copies that a batch of the writer recorded.
   - `fell_back` counts the reads of a listed surface that took the old copy
     path.
   - `wait_ms` is the sum of host milliseconds that reads waited in
     `cpu_surface_prefetch_take` for the fence of a prefetch copy, while the
     switch is on. A copy of the old path is in the sum too.

The line does not show a frame time. It does not count the command lists that
the old path submits. It does not show when the GPU ran a copy.

Checks:
- `python scripts/check_rsx_flip_pipeline.py` (Windows, `vc_run.py`; Linux,
  `mv-ci-linux:latest`): exit 0. Scenario `writer-batch`: the switch off
  gives the trace of the old statements. The switch on records one copy and
  the unbind on the list of the batch. The read packs that copy, records
  nothing and waits for no fence. A second read, after a batch left the
  entry alone, takes the old copy path and counts as the fallback. Result:
  `ran=1 fell_back=1`. 5 mutants rejected: `append-keeps-target-bound`,
  `append-records-no-copy`, `appended-keeps-generation`,
  `fallback-not-counted` and `append-ignores-switch`.
- `scripts/fixtures/cpu_surface_prefetch.c` gains the model call
  `OMSetRenderTargets` for the checks that compile the unit.

Measured result: none. A/B pending.

Limits: the estimate of the brief is 0.3 to 0.5 ms per frame. The copy now
runs in the batch that wrote the surface, so it ends with that batch. A read
that comes before the end of the batch falls back to the old copy path.

## RSX flip pipeline 4 of 5: no retire of the batch in submit_record_capacity

Game commit on the branch of this series. This change is not in the fork. The
fork has no `RSX_DRAIN_OVERLAP`: its `submit_record_capacity` starts with
`vp_upload_retire(NULL)` and has no second retire. A skip there would record
the next batch while the GPU still runs the last one, on the same upload
slots. Carried into `vendor/ps3recomp/libs/video/rsx_d3d12_backend.c`.

Reason: item 1 of the brief `rsx_flip_pipeline.md`.
`submit_record_capacity` calls `record_batch_retire` at its start, also when
`RSX_DRAIN_OVERLAP=1` is on. That retire waits for the GPU inside a frame, at
a draw boundary.

1. `rsx_d3d12_backend.c`: `RSX_NO_BATCH_RETIRE=1` skips that call when
   `drain_overlap()` is on. With overlap on, the next drain and the leading
   retirement of `render_frame` run before a slot of the record is reused.
   With overlap off, the call runs and counts as a fallback. The switch is
   off by default. Only the value `1` is on. `cpu_surface_init` reads it
   once. With the switch off, the call runs and the site reads one static.
   Pass the switch with `run.py --rsx-switch RSX_NO_BATCH_RETIRE=1`.
2. `cpu_surface_shutdown` prints
   `[RSX_FLIP_PIPELINE] switch=RSX_NO_BATCH_RETIRE on=1 ran=N fell_back=M
   wait_ms=X.XXX`.
   - `ran` counts the capacity records with the switch on and overlap on.
     They did not call `record_batch_retire`.
   - `fell_back` counts the capacity records with the switch on and overlap
     off.
   - `wait_ms` is always 0. The new path does not wait.

The line does not show a frame time. It does not show how long the skipped
retire would have waited. It does not show a stall of the GPU.

Checks:
- `python scripts/check_rsx_flip_pipeline.py` (Windows, `vc_run.py`; Linux,
  `mv-ci-linux:latest`): exit 0. Scenario `no-batch-retire`: the switch off
  gives the trace of the old statements. With the switch on and overlap on
  the leading retire is skipped. Only the wait in `render_frame` retires the
  batch. The second step runs with overlap off: both retires run and count
  as the fallback. Result: `ran=1 fell_back=1`. 3 mutants
  rejected: `retire-dropped-without-switch`, `retire-ignores-overlap` and
  `retire-fallback-not-counted`.
- `python scripts/check_rsx_record_retire.py` and
  `python scripts/check_rsx_retire_stats.py`: exit 0. Each fixture gains the
  stand-in of the switch static.

Measured result: none. A/B pending.

Limits: the estimate of the brief is 0.9 ms per frame. Risk of the brief:
medium. A path that reuses a slot without its own retire tears geometry.
Verify with `--rsx-switch RSX_RETIRE_STATS=1` and the `drain` and `prep`
phases of `--profile-renderer`.

## RSX flip pipeline 5 of 5: no first wait in cpu_surface_copy for a complete batch

Fork branch `perf/rsx-flip-pipeline` on `combined`, commit `628d0367`
(`perf(rsx): skip prior copy fence when reached`). Carried into
`vendor/ps3recomp/libs/video/rsx_cpu_surface.inc` and
`vendor/ps3recomp/libs/video/rsx_d3d12_backend.c`. This game tree is a port.
The fork files and the game files are not equal, so the game commit applies
the same change to the lines of this tree.

Reason: item 2 of the brief `rsx_flip_pipeline.md`.
`cpu_surface_copy` waits twice: before the copy and after it. The first wait
ends all earlier work on the GPU. The queue order gives that property too.
The caller refuses a read while a recorded write is pending.

1. `rsx_cpu_surface.inc`: `RSX_FENCE_NONBLOCK=1` makes `cpu_surface_written`
   stamp each surface that a recorded draw writes. `rsx_flip_batch_signalled`
   replaces the stamp of every stamped surface by the fence value of the
   batch. `cpu_surface_copy` takes its first wait only when the stamp is
   missing, pending or not reached (`rsx_flip_prior_reached`). The second
   wait, on the fence of the copy, stays.
2. `rsx_d3d12_backend.c`: `OffRT` gains `gpu_fence`. `move_to_next_frame`
   calls `rsx_flip_batch_signalled` behind the signal of the frame fence.
   The function reads the switch. The backend includes the unit below that
   function, so the line cannot read the switch static.
3. The switch is off by default. Only the value `1` is on. `cpu_surface_init`
   reads it once. With the switch off, each site reads one static and takes
   the old path. Pass the switch with `run.py --rsx-switch
   RSX_FENCE_NONBLOCK=1`.
4. Game-only lines: the stamp is inline in `cpu_surface_written`. The fork
   uses a helper. `check_cpu_surface_fast_read.py` reads the body of
   `cpu_surface_written` alone. `gpu_scale_drained_all` stays after the
   first wait site in both modes. The static `s_rsx_flip_batch_fence`
   stands next to `rsx_flip_prior_reached`, not with the switches. The
   helper slice of `check_cpu_surface_profile.py`,
   `check_cpu_surface_prompt.py` and `check_cpu_surface_snapshot_fast.py`
   holds the switches and has no D3D type for it.
5. `cpu_surface_shutdown` prints
   `[RSX_FLIP_PIPELINE] switch=RSX_FENCE_NONBLOCK on=1 ran=N fell_back=M
   wait_ms=X.XXX`.
   - `ran` counts the reads that skipped the first wait.
   - `fell_back` counts the reads with the switch on that took the first
     wait.
   - `wait_ms` is the sum of host milliseconds of the fence query of the new
     path. The new path does not block.

The line does not show a frame time. It does not show how long the skipped
wait would have blocked. It does not show when the GPU ran the copy.

Checks:
- `python scripts/check_rsx_flip_pipeline.py` (Windows, `vc_run.py`; Linux,
  `mv-ci-linux:latest`): exit 0. Scenario `fence-nonblock`: the switch off
  gives the trace of the old statements. The switch on needs only the wait of
  the copy after a finished batch. A batch in flight takes the first wait.
  Result: `ran=1 fell_back=1`. 5 mutants rejected: `skip-without-completion`,
  `skip-ignores-switch`, `write-leaves-no-stamp`,
  `batch-signal-keeps-stamp` and the wiring mutant
  `switch-static-above-unit`. The wiring mutant puts the switch static into
  the call line of the backend. The backend includes the unit below that
  line, so the static is not declared there.
- `python scripts/check_cpu_surface_fast_read.py`: exit 0. Its assertion on
  the body of `cpu_surface_written` accepts the stamp.
- `python scripts/check_cpu_surface_profile.py`,
  `python scripts/check_cpu_surface_prompt.py` and
  `python scripts/check_cpu_surface_snapshot_fast.py`: exit 0 on Windows
  and on Linux. They compile the helper slice of the unit.
- `python scripts/check_shader_pipeline.py`: exit 0 on Windows. It compiles
  the backend with the unit. Its Linux run exits 1 with the same text on
  `main`: the check needs Windows.

Measured result: none. A/B pending.

Limits: the estimate of the brief is 0.9 ms per frame. Risk of the brief:
medium. A read while the GPU still writes the surface shows a torn value.
The read falls back to the blocking wait until the batch is complete. Verify
with `--profile-cpu-surfaces`, which reports `prior_fence` and `copy_fence`.
 `cpu_surface_retire` does not clear the stamp of a slot. A copy runs only
when `gpu_generation` is not 0 and differs from `cpu_generation`. Only
`cpu_surface_written` raises `gpu_generation`, and it stamps the slot. So a
copy never uses the stamp of an earlier occupant of the slot.


Measured result of the five switches (2026-12-09; host A; K exe `36921590796e`, which is
`main` `32347b97` + PR 471 + this change; replay
`normal-play-profile-menu-boot-settled-ticket.json`; alternating arms; clean runs only).

- `RSX_NO_BATCH_RETIRE=1` alone: 5 runs per arm. Ride p50 21.40 +- 1.03 against 20.45 +- 0.65
  ms (delta -0.94 ms, Welch t -1.73); ride mean -0.88 ms (t -2.37); frames over 33 ms 4.76
  against 3.95 % (-0.81 points, t -1.65). Last 1800 frames: mean -1.52 ms (t -2.41), p90 -3.41 ms
  (t -3.12), p99 -6.54 ms (t -2.61). An earlier chain with 2 runs per arm gave p50 -1.57 ms
  (t -3.48).
- `RSX_COPY_INTO_WRITER_BATCH=1`: the race-load stall in 2 of 2 runs. After the race load the
  game draws the old menu and reads no pad command again. Do not use this switch.
- `RSX_HEAD_HINT=1` and `RSX_SERVICE_AT_BOUNDARY=1`: one valid run each (p50 21.59 and
  20.73 ms against `k0` 20.82 +- 0.63 ms). No statement.
- `RSX_FENCE_NONBLOCK=1`: 0 valid runs in 2 (one race-load stall, one ride without a detected
  target). No statement.
- All five on: the race-load stall in 6 of 8 runs.

Each switch stays off by default. A switch becomes the default only with its own measurement
and a visual check of the user.

## First fill of a render target from the guest format (#349)

Game copy only: `vendor/ps3recomp/libs/video/rsx_d3d12_backend.c` and
`vendor/ps3recomp/libs/video/rsx_surface_readback.h`. No fork commit yet.

`off_rt_get` seeds a new GPU render target from guest memory. Before this
change it sized the guest rows from the host DXGI format: a B8 target (guest
format 9, RGBA8 host storage) was read as 4 guest bytes a texel with packed
rows of `4 * width`. GPU texel (x, y) then started with guest byte
`4 * (y * width + x) + 1`, and the fill read 4 times the surface from guest
memory. The readback (`rsx_surface_readback_rows`) already takes one byte a
texel from host byte 2.

1. `rsx_surface_readback.h`: `rsx_surface_upload_rows` is the inverse of the
   readback. Guest bytes a texel come from the guest format (`4`, `5`, `8`: 4;
   `9` B8: 1; `11`: 8; `12`: 16; `13` F_X32: 4). B8 writes its byte to R, G
   and B (the readback takes B) and 255 to A. Rows follow the guest pitch; the
   fill rejects a guest or host span shorter than the last real row.
2. `off_rt_get(off, w, h, rsx_fmt, guest_pitch)`: the two callers in
   `render_frame` pass the surface pitch the draw recorded
   (`dr->cpu_pitch[target]`, from `cpu_surface_capture`). A pitch of 0 or one
   shorter than a row means packed rows. Formats without a guest layout there
   (`1`, `2`, `3`, `10`, `14` to `16`) and `RT_FORCE_RGBA8` targets of other
   formats keep the 4-byte A8R8G8B8 fill, as before.
3. Log: one `[RTINIT] fmt=0x.. WxH guest_pitch=.. fill=guest-format|argb8-4byte`
   line per guest format seen, and `[RTINIT] fill rejected` if the bound check
   refuses a fill.

Scope: the guest address is still `cellGcmResolveOffset(off)`, and targets
that overlap in guest memory are still seeded from one guest snapshot. Both
stay with #228.

Check: `python scripts/check_rsx_surface_upload.py` compiles the production
header with exact-size guest buffers: 8 formats (B8 also with the upper format
bits set), widths 1, 3, 64, 257 and 320, heights 1, 2 and 5, row padding 0, 1,
7 and 64 bytes. It checks the B8, A8R8G8B8 and F_X32 texels, that host row
padding is untouched, the round trip through `rsx_surface_readback_rows`, and
the guest, pitch and host bounds. 9 mutants of the fill each fail a named
state. It also checks the `off_rt_get` wiring and the two callers.

Measured result: none. The shadow arm of #346 is not run again.

## Render target feedback snapshot (#472)

Game-repository change to `rsx_d3d12_backend.c` (PR #472); not ported to the
runtime fork. The patch does not apply to the fork file: `combined` has no
`srv_prev_d`, and its `sampler_mask` is the address-path mask of the PSO cache
entry only.

Reason: a draw can sample one of its own colour targets. On RSX each pixel then
reads the surface as it was before the draw. MotorStorm updates its screen-mud
buffer this way. D3D12 cannot bind one resource as render target and shader
resource at once. With the direct binding the result is undefined, and on
NVIDIA it corrupts the surface in tile-sized blocks.

Change: such a unit samples a snapshot of the target.

1. The pre-pass detects the feedback draw. The record has a colour target,
   and one unit that the program of the record samples
   (`guest_sampler_record_mask`) is set with the raw offset of `rt_off` or of
   one entry of `rt_mrt[0..2]`. The record keeps the sampled units in
   `fb_units`. A feedback draw does not share its SRV window with another draw.
2. The unit uses the snapshot only when all three conditions hold. The unit is
   in `fb_units`. The OffRT slot of the unit is a draw target of the record
   (`off_rt_is_draw_target`: `rt_off` and `rt_mrt[0..2]`). The snapshot exists
   (`fb_mask` bit).
3. Before the draw is recorded, `off_rt_snapshot_take` copies the target into
   the snapshot, once per target. Only a unit that the pipeline reads takes a
   copy.
4. When `CreateCommittedResource` fails, `off_rt_snapshot_res` returns NULL.
   The unit keeps the direct binding, and the backend logs the failure.
5. At draw time the backend reports a unit without a snapshot only when all
   four conditions hold. The program of the record samples the unit. The
   record has no `fb_mask` bit for the unit. There is no pipeline mask, or the
   pipeline mask has the unit. The unit reads a colour target that is bound
   for the draw.

Switch: `RSX_RT_FEEDBACK_COPY` is on by default. `run.py --rsx-switch
RSX_RT_FEEDBACK_COPY=0` keeps the direct binding. The launcher clears an
inherited value. The backend reads the switch once per process.

Log lines on `stderr`, prefix `[RTFB]`:
- `snapshot for RT <slot> (<offset> <width>x<height>)`: the snapshot of one
  target exists. At most 8 lines.
- `snapshot creation failed for RT <slot> (<offset> <width>x<height>, hr
  <hr>)`: the creation of the snapshot failed. At most 8 lines.
- `target <offset> <width>x<height> made=<n> copies=<n>`: the copy count of
  one target. One line per power of two up to 65536 copies, then one line per
  65536th copy.
- `unit <unit> samples bound RT <slot> without a snapshot (raw <offset>,
  rt_off <offset>)`: a sampled unit reads a bound colour target without a
  snapshot. At most 4 lines.
- `exit: <n> targets, copies total <n>: ...`: the table of all targets. One
  line at process exit.

Measured facts: on the MotorStorm race line 4 to 5 targets get a snapshot.
The 4096x4096 deformation target gets about one copy per frame.

Check: `check_rt_feedback_copy.py` compiles the production helpers and the
three inline blocks of `render_frame` (35 states, 9 mutants). The states cover
the switch, the draw-target test, the detection, the unit use, the snapshot
resource, the copy count and the miss report. The mutants are: default off;
detection without the program mask; unit use without the program mask; unit
use without the draw-target test; draw-target test without the MRT entries;
failed creation returns a resource; copy count print rule off by one; miss
report without the program mask; miss report without the pipeline mask.

## Cube textures rendered as six offscreen faces (#537)

Reason: MotorStorm keeps the mud of each vehicle in a 32x32 A8R8G8B8 cube
map. `VehicleMud` and `VehicleMudRenderable` draw the splats into it face by
face, and the six faces lie one face size apart (0x1000 for 32x32 A8R8G8B8).
The vehicle and rider fragment programs sample it on one unit as a cube. In
the backend each face is an offscreen target. The texture bind matched face 0
by offset (`off_rt_find`) and wrote a Texture2D view into a slot that the HLSL
declares as TextureCube. That view is invalid and reads nothing, so the rider
and the vehicle never got dirty.

Change, with `RSX_RT_CUBE=1`:

1. In the pre-pass, a unit with the cube bit (and `RSX_CUBE_TEX` on) whose
   raw offset is an offscreen target looks up the other five faces at
   `off + n * stride`. The stride is the face size of the target, rounded up
   to 128 bytes. All six faces must be resident with one size and format.
2. `rt_cube_get` keeps one 6-slice resource per base offset (at most 64) and
   recreates it when the size or format changes. The unit binds a TextureCube
   view of it.
3. At draw time `rt_cube_refresh` copies each face whose `gpu_generation` or
   resource changed since the last copy into its slice, then the cube goes to
   the pixel shader state. A face that is a colour target of the draw keeps
   its last copy.
4. When a face is missing or the creation fails, the unit keeps the old
   binding.

Switch: `RSX_RT_CUBE` is off by default (`1` turns it on). The backend reads
the switch once per process.

Log lines on `stderr`, prefix `[RTCUBE]`:
- `cube <offset> <width>x<height> dxgi=<n> stride=<n>`: a cube resource was
  made. At most 4 lines.
- `creation failed <offset> <width>x<height>`: at most 4 lines.
- `copies=<n> cubes=<n>`: one line per power of two of the face copies.

Measured facts: in one MotorStorm race (R406 base) 15 to 16 cubes and about
16,000 face copies. About 10 s into the race the rider's jacket, the bike's
boxes and the rear wheel are dusty. Without the switch they stay clean.

## SPURS kick event for the coordinator wait

Game commit on `perf/spurs-kick-event`, based on `672c9c2d`. Fork commit
`c3654161c9` on `codex/spurs-kick-event`, based on `4630c6bd`. The fork copy
of `cellSpurs.c` is older (its coordinator waits without a deadline), so the
change is ported by hand. Files: `libs/spurs/cellSpurs.c`,
`libs/spurs/spurs_notify_wait.h`.

Reason: a kick woke the coordinator late. With `SPURS_KERNEL_NOTIFY=1` the
coordinator waits on a manual-reset high-resolution timer. A kick re-armed the
timer to expire at once. On Windows 11 that ends the wait at the next system
tick. Microbenchmark on the test host (6 busy threads and 0 busy threads give
the same result): timer wake median 522 us, 90 % below 917 us; `SetEvent`
median 6 us, 90 % below 10 us.

Cost in the game (binary lane trace of run `20261210T192936.185052Z`, 40 s of
the race, K options): the wait of the vehicle marker (caller `0x8AC670`) has
a mean duration of 868 us. The first run of the waited workload starts p50
181 us after the wait start (p90 506 us). A kick reaches the next coordinator
pass after p50 about 300 us. A lane wake leads to a run start in 0 us. Each
frame has 3.6 such waits.

Change:
1. The coordinator waits on two objects: the timer and the new auto-reset
   event `si->kick_event`. It uses `WaitForMultipleObjects` with the fallback
   period.
2. `spurs_kick_wake` sets the event under `timer_lock`. It no longer re-arms
   the timer. `spurs_poll_wake` is removed.
3. `spurs_scheduler_start` creates the event with the timer. Without the event
   the coordinator keeps the `Sleep(1)` cadence. `spurs_poll_timer_close`
   clears and closes the event under `si->lock`.
4. The stop path wakes the coordinator through the event.

Switch: none. The change is active with `--spurs-kernel-notify 1`.

Check: `check_spurs_notify_wait.py` compiles a fixture of the header. The
fixture tests the event from another thread (wait index 1) and the latency of
200 kicks: the median is below 400 us, and 90 % of the kicks end through the
event. The check audits the wiring of `cellSpurs.c` (19 mutants) and the
header (8 mutants). It runs in `source-audit.yml`.

## Live FF-composite GET guard (#468)

`mfc_do_transfer_mode` in `spu_dma.h` now skips an image-200 policy GET
whose EA high word is `0xFFFFFFFF`. This restores the existing M49 rule.
The samples in #468 do not establish that the game uses this encoding for
an unfilled buffer-table slot.
The alias fixup at the top of the function keeps the low 32 bits of the EA,
so the guard's test of `ea >> 32`
after it was always 0 and the guard never fired. The function now saves the
high word as the command wrote it (`MFC_EAH`) before the fixup, and the guard
tests that. The `[mfc] FF-composite table GET consumed` line prints the
saved high word.

Two diagnostic races in #468 recorded no GET with `MFC_EAH` equal to
`0xFFFFFFFF`. These samples do not prove that other workloads omit this
encoding. They do not measure the cost of the now-active guard.
No frame-time A/B result accompanies this change yet.

Fork commit: [`9169ffd8164a221d052982f7006f916d06e0d6df`](https://github.com/robbe1912/ps3recomp/commit/9169ffd8164a221d052982f7006f916d06e0d6df),
based on `combined`. Draft port: [ps3recomp #47](https://github.com/robbe1912/ps3recomp/pull/47).
The fork base has no title alias fixup. Its port tests the incoming high word.
check: game check script passes on Windows.

Check: `check_spu_ff_composite_guard.py` runs the production function in
`fixtures/spu_ff_composite_guard.c`. It checks the consumed GET, five
neighbours that transfer, and a three-element list. A consumed GET returns
success, so the list reaches its later stall and preserves the remaining
element. The check rejects 5 mutants: the test after the fixup, the save
after the fixup, the image test dropped, the GET test dropped, and the
consumed GET returning an error.

## DMA repeat guard: one run

Game source commit: this branch. The fork carries the two vendor files of
this change on `robbe1912/ps3recomp`, branch `review/dma642-lead`, commit
`db5ed8bd4209d5eada7049f1b845734e7f34d7b3` (`runtime/spu/spu_channels.c`,
`runtime/spu/spu_context.h`). The blob ids are equal in the game and in the
fork at that commit.

`mfc_submit` halts an SPU that issues one transfer again and again: 256 times,
or 65536 times for a GET of committed memory. The two counters (`dma_rep`) are
in the SPU context, and the context of a SPURS policy module lives as long as
its workload. An idle job manager reads its empty job list twice in each run,
so the counter reached 65536 after 32768 idle runs. In a drive of 13 minutes
the log had `65536 repeats of ea=0x4004C580 ... -- halting the SPU`. The halt
ended one idle run and no work was lost, but the line looks like a fault.

`spu_run_with_halt` now clears both counters at the start of each run, as it
does with `host_depth`. An endless loop in one run is halted as before.

Check: `check_spurs_policy_counters.py` runs 40000 idle runs of a policy module
through the production runner, then one run with endless reads. It rejects the
old counters and a missing guard.

## Notice when observation keeps native-owned jobs interpreted (#345)

`spu_native_owned_observed` in `spu_channels.c` returns 1 when execution or
atomic observation is compiled in, or when an SPU trace option is set. Then
`spu_native_owned_stop_reason` sends every job to the interpreter, and
`SPU_NATIVE_OWNED_JOBS=1` has no effect. The function now prints one line on
`stderr` in that case, the first time it is read:
`[spu] SPU_NATIVE_OWNED_JOBS=1 has no effect: <cause> keeps every SPU job
interpreted (#345)`. The cause is the compiled-in observation or the first
option of its list that is set. The returned value is unchanged, and no line
comes when native-owned jobs are off.

Measured result: none. The change adds a diagnostic line only.

Fork commit: [`be92425b4cc6bc2fc4bb53d4f69c96664621e18b`](https://github.com/robbe1912/ps3recomp/commit/be92425b4cc6bc2fc4bb53d4f69c96664621e18b),
based on `combined`. Draft port: [ps3recomp #46](https://github.com/robbe1912/ps3recomp/pull/46).
check: game check script passes on Windows.

Check: `check_spu_owned_observed_notice.py` compiles the production atomic
helpers, `spu_native_owned_enabled` and `spu_native_owned_observed` with
observation off and on. It runs 8 option sets and synchronizes 8 first callers.
Only the caller that publishes the cached value prints a notice.
The check also compiles and runs the MSVC intrinsic helper branch.
It rejects 5 mutants: the enabled test dropped, the notice dropped, the
observed value lost, the cache reset, and publication after the notice.

## SPU plain DMA fast path (SPU_DMA_FAST=1)

Fork branch `perf/havok-dma-path` (fork commits `93d14082` and `adbea740`, fork
PR 34).

1. Fork `93d14082`: add opt-in `SPU_DMA_FAST=1` (default off) short host path
   `mfc_fast_on` and `mfc_submit_fast` in `runtime/spu/spu_dma.h`, and call
   `spu_mfc_fast_write` in `runtime/spu/spu_channels.c` after the six MFC
   parameter channel latches. Plain `MFC_PUT_CMD` (0x20) and `MFC_GET_CMD`
   (0x40) transfers bypass the command switch, repeated option latch reads, and
   command descriptor store when no diagnostic or transfer-altering env var is
   set.
2. Vendor carry in `vendor/ps3recomp/runtime/spu/spu_dma.h` and
   `vendor/ps3recomp/runtime/spu/spu_channels.c`: reconcile `mfc_submit_fast`
   with the vendor path. The short path calls `sysmem_spu_alias_fixup` first
   and uses the normalized EA for the form rule, the committed check, the
   notes and the copy. The repeat bound reads the EA as the command writes
   it. The short path keeps the two-slot LRU repeat tracker
   (`spu->dma_rep[0..1]`), the `spu_ipm_on()` guards from PR 453, the vendor
   reports that need no option (`spu_gread_note`, `spu_pm_store_note`, the
   `[joblist-c]` line, `spu_wp_note`), and `SPU_MFC_OKLOG` in `s_option[]`.
   Its halt line has the text of the default path.
3. Fork `adbea740`: update `scripts/check_spu_inplace_merge.py` to check both
   the ordinary and fast PUT bodies (4 `spu_ipm_copy` sites total, 2 per body)
   and update `scripts/check_spu_wrch_registers.py` to splice
   `spu_mfc_fast_write`.
4. Wire `--spu-dma-fast` (default off) in `scripts/run.py` to set
   `SPU_DMA_FAST=1` and record it in `launch.json`. Port the value oracle and
   the mutant verification into `scripts/check_spu_dma_fast.py` and
   `scripts/fixtures/spu_dma_fast.c`, and wire it into
   `.github/workflows/source-audit.yml` (Linux `audit` and Windows
   `capture-observer`).

Checks:
- `python scripts/check_spu_dma_fast.py` (Windows `clang-cl`, Linux Docker
  `gcc`, Linux Docker `clang`): 7 option runs (`plain`, `limit`, `ipm`, `lax`,
  `diag`, `dump`, `gread`) equal between default and `SPU_DMA_FAST=1`, 12/12
  mutants caught. The oracle links `runtime/syscalls/spu_ea_alias.c`. Its
  cases use one arena allocation and its two alias windows. Its digest holds
  the guest-read ring and the count of each line that the runtime prints.
- Existing SPU and repository checks: `scripts/check_spu_inplace_merge.py`,
  `scripts/check_spu_wrch_registers.py`, `scripts/check_spu_mfc_registry.py`,
  `scripts/check_spu_ls_inline.py`, `scripts/check_runtime_profile.py`,
  `scripts/check_docs.py`, and `scripts/check_repository.py`.

Measured result: none. No game frame time is measured yet.

## Vsync and the frame limit change while the title runs (#625)

Game source commit: this branch. The menu SETTINGS of the game changes both
in the running game. The switches `RSX_VSYNC` and `GCM_FLIP_LIMIT_FPS` give the
values at the start, as before.

- `libs/video/cellGcmSys.c`: `cellGcm_set_flip_limit_fps(fps)` stores the limit,
  and `cellGcm_flip_limit_fps` returns it at each pass of the frame clock. A
  limit that is set before the first read of the switch wins. `GCM_FLIP_PROMPT`
  and `GCM_FLIP_AT_TAKE` read their variables once and follow the limit.
- `libs/video/rsx_d3d12_backend.c`: `rsx_d3d12_set_vsync(on)` leaves a request
  that the frame clock takes at the next Present, so one thread writes the value. Only a new swap chain can allow tearing, so the host calls
  `rsx_d3d12_allow_vsync_change()` before the backend starts. A host without
  these calls gets the same swap chain as before.

Game-free coverage: [check_flip_limit.py](../scripts/check_flip_limit.py) and
[check_rsx_vsync.py](../scripts/check_rsx_vsync.py).

## Render targets with a scale (`RSX_RES_SCALE`, `RSX_SHADOW_SCALE`)

New files `rsx_res_scale.h` (pure arithmetic) and `rsx_fp_wpos.h`. A scale is a
multiple of 0.25 from 0.5 to 4, so the sides of a display stay whole numbers,
or a ratio such as `10/9` in this range, for 800 lines instead of 720.
All sizes in the draw records, in `OffRT.w/h` and in the depth cache stay pixels
of the title; `OffRT.scale`, `rsx_d3d12_depth_surface.scale` and `host_w/host_h`
give the size of the host resource. A scale has a ratio for each axis
(`rsx_res_scale.x` and `.y`), because the pixels of a picture of another shape
are not square for the title.

- `dr_scale` chooses the scale of a draw or a clear: `display_scale` for the
  display buffer, `picture_scale` for a target of the picture
  (`rsx_res_scale_picture`: one side is the width of the display or twice that,
  the other its height or twice that; a target on its side gets the two ratios
  the other way round), `RSX_SHADOW_SCALE` for a shadow map
  (`rsx_res_scale_shadow`), else 1.
- One surface has one scale in a batch. By size and depth buffer alone, one
  colour target could be a shadow map for one draw and not for the next, and one
  depth buffer could serve a target of the picture and a small one. The second
  scale would then replace the resource that the first draws are recorded for.
  So `scale_groups` joins the draws of a batch that share a colour target or a
  depth buffer, also by way of a third draw, before any resource is made. The
  group has the scale of the display if one of its draws goes there, else of the
  picture, else of the shadow map, else 1. A target of another size or format is another
  resource at each scale and joins nothing.
- One address for the colour target and the depth buffer does not make a shadow
  map. In a race of MotorStorm the depth passes before and after the main scene
  have it too (0x01480000, the depth buffer of the scene), and so have the
  resolve of the picture, the blur and exposure chains and the height maps of
  the mud (B8, up to 4096 x 4096), which use no depth buffer. The size of the
  picture decides first, and a shadow map is also a square of at least 512
  pixels with four bytes a pixel: 0x02B90000, 1024 x 1024.
- The polygon offset of a draw into a shadow map: its factor counts the change of
  depth from pixel to pixel, which is smaller in a larger map, so
  `dr_shadow_offset_key` multiplies it with the scale. The units stay.
- A colour target and its depth buffer always have the same scale. A depth
  buffer that is used with another scale is made again, in the size asked for,
  and logged: `[D3D12DEPTH] ... scale 1x1 becomes 2x2`. That happens after a
  change of the scale only, never within a frame: the contents are lost.
- The depth buffer of a shadow map has 2048 x 2048 pixels of the title at each
  scale (64 MiB at 2, 256 MiB at 4), so the programs that read it do not change.
- The viewport is multiplied by the scale of the bound target, and the scissor
  covers every pixel that it touches.
- Texture coordinates stay as they are: they are fractions, and the texel-space
  units (`dr_unnorm`) divide by the size of the title. The view of a depth
  buffer uses the sizes of the title too, and its ratio is the same.
- A fragment program that reads WPOS divides the position by the scale. Only
  such a program has the scale in its pipeline key; the text and the key of all
  others do not change. 1 of 482 cached MotorStorm programs reads WPOS.
- The first fill of a target spreads the guest picture over the host pixels. The
  copy to guest memory (`cpu_surface_pack_rows`) takes the host pixel at the
  centre of each guest pixel, so a fill and a copy give the same bytes back. The
  packed depth copy (`RSX_DEPTH_ALIAS`) keeps the size of the title.
- `rsx_d3d12_set_res_scale` and `rsx_d3d12_set_shadow_scale` change the scale
  while the title runs. The renderer takes it at the start of its next batch:
  it waits for the GPU and resizes the display buffers; each other target is
  made again at its next use and keeps its picture by way of guest memory.
- Not for a title that shows its picture with `GCM_COMPOSITE_RT` or
  `GCM_GUEST_FB`: the scale of the picture is then off, with a log line, and
  `rsx_d3d12_set_res_scale` returns -1 for every other one. Lines
  and points stay one host pixel wide.

`scripts/check_rsx_res_scale.py` draws authored frames with the complete backend
on the software adapter (`scripts/fixtures/rsx_frame_bench.h`: the command
registers, the translators and the backend are the real ones) and compares each
target pixel by pixel with the authored geometry, at ten pairs of scales and in
ten windows.

Design ideas from sp00nznet#546 (the parts that a scale touches) and
sp00nznet#938 (`PS3RECOMP_VK_RENDER_SCALE`); no code of either is used.

## The window and the shape of the picture (`RSX_DISPLAY_MODE`, `RSX_ASPECT`)

New files `rsx_window_fit.h` (pure arithmetic) and `rsx_d3d12_window.inc`. The
two switches, or `rsx_d3d12_allow_window_change` before the start, make the
window a "fitted" one. Without them nothing changes: the display buffer has the
size that `RSX_RES_SCALE` gives, and DXGI stretches it over the window.

- `rsx_window_fit` puts the picture into the client: the largest rectangle of its
  shape, centred, or the whole client when it misses the shape by less than 3 %.
  The display buffer has the size of that rectangle, so the last draws of the
  title are drawn with the pixels of the screen and nothing scales them later.
- When the rectangle fills the client, the display buffers are those of the swap
  chain. Else they are textures, and `window_compose` clears the buffer of the
  swap chain to black and copies the picture into its place, with the present.
- `rsx_window_picture_scale` gives the targets of the picture the lines of
  `RSX_RES_SCALE` and as many columns as make the pixels square on the screen,
  an even number: `RSX_RES_SCALE=2` at 3440 x 1440 draws 3440 x 1440, and
  `RSX_RES_SCALE=10/9` at 1280 x 800 draws 1280 x 800. The same in the shape of
  the title where the factor gives no whole number: 1422 x 800.
- The title must draw for the shape: `rsx_d3d12_picture_aspect` tells it, 0 while
  the picture has the shape of its display.
- `borderless` is a popup window over the monitor. `exclusive` adds
  `SetFullscreenState`. The rules of DXGI for it: only while the window is in
  front (`window_wants_monitor`); new buffers after each change
  (`window_take_monitor`, `s_window.stale`); DXGI can take the monitor away at any
  time, so the state is read before each batch, and a Present that it refuses
  loses one frame instead of the program; the monitor goes back before the window
  or the swap chain does. After a no the next `WM_ACTIVATEAPP` asks again. The
  swap chain has no `ALLOW_MODE_SWITCH`, so the monitor keeps its mode.
- The thread that draws owns the window. Requests of the host are taken with the
  window messages, new buffers are made at the start of the next batch.
- A fullscreen window covers its monitor again after `WM_DISPLAYCHANGE` and
  `WM_MOVE` (`window_cover`): the monitor got another resolution or went away, or
  the user moved the window to a second one. Not in exclusive fullscreen.
- A normal window keeps the lines that the user chose (`s_window.lines`). A wide
  shape can have room for fewer on its monitor; the next shape starts from the
  chosen lines again (`own_lines` tells the two apart).
- A fitted window counts real pixels (`SetThreadDpiAwarenessContext`, Windows
  10): on a screen of 150 % it starts larger instead of being stretched.

`scripts/check_rsx_res_scale.py` draws its frames in ten windows, without a window
and in real ones that stay hidden, and takes the real ones through the three
modes. The monitor itself never changes there: stand-ins of `SetFullscreenState`,
`GetFullscreenState` and `Present` keep the rules of DXGI, and one of
`GetMonitorInfoA` gives the window another monitor.

The idea of a picture that keeps its shape in a resizable window is
sp00nznet#614 (Metal and Vulkan); no code of it is used.

## Smooth edges in the finished picture (`RSX_POST_AA`)

New file `rsx_post_aa.inc`. A draw to the display buffer that reads an RGBA8
target of the size of the display (also on its side) reads a smoothed copy of it.

- `post_aa_reads` and `post_aa_res` choose the copy in the pre-pass, where the
  views of a draw are resolved; `D3D12DrawRecord.aa_mask` names the units.
  `srv_draw_tex_equal` keeps the tables of such a draw apart from those of a draw
  to another target with the same textures.
- The host can change the switch on any thread. `post_aa_batch_begin` takes it once
  for a batch (`s_post_aa_batch`), and every decision of the batch uses that value.
- A draw with a second colour output reads no smoothed copy: one of the targets
  that it reads may be that output, and an output stays a render target.
- `post_aa_take` runs the compute pass just before the draw, when the
  `gpu_generation` of the target moved since the last pass: one pass for each
  state of the picture. It puts the pipeline of the draw back.
- The target keeps its own pixels: other passes read them. `off_rt_get` calls
  `post_aa_forget` before it releases a target, because the views of the copy
  name that resource.
- `rsx_d3d12_set_post_aa` changes the switch while the title runs.
- `none`, `fxaa-only` and `smaa-only` leave one sample per pixel (`s_d3d.single_sample`). The title draws its
  scene twice as wide as the display and joins two neighbours itself. `rsx_res_scale_single`
  halves the ratio of the x axis for such a target, on top of `RSX_RES_SCALE`, so the pass of the
  title that joins them reads the same pixel twice. A change takes the same way as a change of the
  resolution: `scale_apply` between two batches, and all targets are made again.

The filter is adapted from sp00nznet/ps3recomp#938 (`rsx_vk_post_aa.comp`, MIT
License): the same steps in HLSL; the neighbours of a pixel are loaded instead of
sampled with an offset.

`smaa` is SMAA 1x with the preset HIGH and edges by brightness: three compute passes for one
copy, with their own root signature, two lookup tables that the first pass fills, and two
textures for each copy. `third_party/smaa` has `SMAA.hlsl`, `AreaTex.h`, `SearchTex.h` and
`LICENSE.txt` (MIT License), but for the line ends as in robbe1912/ps3recomp master `7b94f92a`, from
sp00nznet/ps3recomp#470; `source.json` names iryoku/smaa and the hashes. `gen_smaa_hlsl.py` makes
`smaa_hlsl.h` from `SMAA.hlsl`, the text that the renderer compiles. The shader is not changed:
the macros before it give a compute shader the reads that it can do, and a pixel without an edge
returns none instead of `discard`.

`scripts/check_rsx_post_aa.py` draws frames with the complete backend on the
software adapter. At the edges the squared distance to the true coverage falls by
at least 70 % with fxaa and 80 % with smaa; flat pixels, the HUD and the reads of other passes stay exact.

## Headless D3D12 offscreen mode (RSX_HEADLESS=1)

Fork branch `feat/rsx-d3d12-headless` (fork commits [`7a4f299d`](https://github.com/robbe1912/ps3recomp/commit/7a4f299ddfc147d5601ea2dc3196dec63ec648b4), [`54e80546`](https://github.com/robbe1912/ps3recomp/commit/54e805465bbe99d3392cd30c34bf296eaed9b25a), based on `combined`).

1. Fork `7a4f299d`, `54e80546`: add opt-in `RSX_HEADLESS=1` (default off) to
   `libs/video/rsx_d3d12_backend.c`. Strict parser `rsx_headless_parse` and
   read-once helper `rsx_headless_read_once` accept unset, empty, or `"0"` as
   windowed default and `"1"` as headless offscreen; any other non-empty value
   logs `[D3D12] ERROR: invalid RSX_HEADLESS='<val>' (expected 0 or 1)` and
   fails backend initialization. When `RSX_HEADLESS=1` is set, backend init skips
   `create_window` and DXGI swap-chain creation, allocates `FRAME_COUNT`
   `D3D12_HEAP_TYPE_DEFAULT` `DXGI_FORMAT_R8G8B8A8_UNORM` offscreen render
   targets with `D3D12_RESOURCE_FLAG_ALLOW_RENDER_TARGET` in initial state
   `D3D12_RESOURCE_STATE_PRESENT`, creates matching RTVs, skips swap-chain
   `Present`, advances `frame_index` in `move_to_next_frame(int presented)` on
   presented frames, drains the GPU in `rsx_d3d12_backend_shutdown`, and keeps
   `cpu_surface` pumping active in `rsx_d3d12_backend_pump_messages` while
   guarding `PeekMessageA` on `s_d3d.hwnd != NULL`. Also add opt-in
   `RSX_D3D12_WARP=1` adapter selection and `tools/test_rsx_headless.py`.
2. Vendor carry in `vendor/ps3recomp/libs/video/rsx_d3d12_backend.c`: port the
   exact `RSX_HEADLESS` and `RSX_D3D12_WARP` changes while keeping vendor
   `RSX_VSYNC`, `gpu_scale`, `rsx_fps_stats`, and `rsx_flip_batch_signalled`
   hooks intact.
3. Wire `--headless` (default off) in `scripts/run.py` to set
   `RSX_HEADLESS=1`, set `STARTUPINFO.wShowWindow` to `0` (`SW_HIDE`), record
   `headless` and `environment['RSX_HEADLESS']` in `launch.json` /
   `final.json`, reject `--headless` with non-`shown` `--window-state` and
   `--rsx-switch RSX_HEADLESS=...`, and satisfy `window_ready` without a
   window so `--capture-menu` and `--menu-replay` run cleanly. Update pinned
   anchors in `scripts/check_rsx_vsync.py`, `scripts/check_rsx_gpu_scale.py`,
   and `scripts/check_window_state.py`.
4. Add `scripts/check_rsx_headless.py` and wire it into
   `.github/workflows/source-audit.yml` (Linux `audit` and Windows
   `capture-observer` with `--warp`).

Checks:
- Fork `tools/test_rsx_texture_budget.py`, `tools/test_rsx_headless.py --warp`, `tools/test_cpu_surface_prompt.py`,
  `tools/test_rsx_snapshot_preflight.py`, `tools/test_rsx_texture_retention.py`,
  and `tools/test_rsx_cpu_surface_snapshot.py`.
- Game `scripts/check_rsx_headless.py --warp`, `scripts/check_rsx_vsync.py`,
  `scripts/check_rsx_gpu_scale.py`, `scripts/check_window_state.py`,
  `scripts/check_cpu_surface_prompt.py`, `scripts/check_rsx_env_once.py`,
  `scripts/check_rsx_pso_retention.py`, `scripts/check_menu_boot.py`,
  `scripts/check_menu_replay.py`, `scripts/check_runtime_profile.py`,
  `scripts/check_docs.py`, and `scripts/check_repository.py`.

Measured result: none. Live headless race capture and frame time verification are separate.

## SPU LS 128-bit inlining and M42 PM bridge outlining

Fork branch `perf/spu-ls-write-inline` from `combined` `42dc97e7` (fork commit
`fa745487`, fork PR 38, merged into `combined` as `170bd3f7`).

1. Fork `fa745487`: define portable `SPU_NOINLINE_COLD` and `SPU_ALWAYS_INLINE`
   qualifiers in `runtime/spu/spu_context.h`. Replace bare
   `__attribute__((noinline, cold))` on the six cold LS probe helpers with
   `SPU_NOINLINE_COLD`. Mark `spu__ls_swap`, `spu_ls_load16`, `spu_ls_read128`,
   `spu_ls_store16`, and `spu_ls_write128` with `SPU_ALWAYS_INLINE`. Fork test
   `tools/test_spu_ls_inline.py` verifies scalar and SSSE3 paths for
   `SPU_LS_PROBES=0` and `SPU_LS_PROBES=1`, emitted assembly with zero hot LS
   calls, unused `-O0` compilation, and 7 mutants on Windows `clang-cl`, Linux
   `gcc`, and Linux `clang`.
2. Vendor carry in `vendor/ps3recomp/runtime/spu/spu_context.h`: apply the fork
   qualifier changes and move the game-only M42 PM store-commit bridge out of
   `spu_ls_write128` into `static inline SPU_NOINLINE_COLD void spu_ls_write_pm_commit(spu_context* ctx, const uint8_t* p)`
   (guarded with `#pragma GCC diagnostic ignored "-Wattributes"` on GCC so
   unused `-O0` translation units do not emit references to `vm_base` or
   `spu_lockline_*`). Check `lsa == 0x12F0u` first in the cold guard so
   compile-time constant stores (`lsa != 0x12F0`) fold out the guard completely
   and dynamic stores test only `lsa == 0x12F0u` on the hot path.
   `spu_ls_read128`, `spu_ls_load16`, and `spu_ls_store16` keep their existing
   SSSE3 `_mm_shuffle_epi8` fast paths and out-of-line probe helpers.

Checks:
- `python scripts/check_spu_ls_inline.py` (Windows `clang-cl`, Linux Docker
  `gcc`, Linux Docker `clang`): passes 4 functional configurations
  (`SPU_LS_PROBES=0/1` x `SPU_SIMD=0/1`), M42 PM store-commit bridge checks,
  emitted-code check (zero out-of-line hot LS calls, out-of-line
  `spu_ls_write_pm_commit`, zero `0x12F0` checks in constant-offset stores),
  unused `-O0` link check without M42 hooks, and 8/8 mutants killed.
- Existing SPU and observer checks on Windows `clang-cl` and Linux Docker
  `mv-ci-linux:latest`: `scripts/check_spu_interp_dispatch.py`,
  `scripts/check_spu_simd_helpers.py`, `scripts/check_spu_inplace_merge.py`,
  `scripts/check_task_exit_source.py`, and
  `scripts/check_native_atomic_observer.py --mutants --syntax`.
- `python scripts/check_docs.py` and `python scripts/check_repository.py`.

Measured result: measured together with the SPU drain host diet in chain
`w6-sd` (base `87823f20`, 4 pairs, 8 rides): ride p50 19.67 to 19.18 ms
(-0.50 ms, t -0.87), race scene 23.14 to 22.51 ms (-0.63 ms, t -0.54),
ride without death cam 20.25 to 19.71 ms (-0.54 ms, t -0.67); no regression.

## SPU drain call: less host work in the slow path

A lifted guest function call ends in `spu_drain_call` in
`vendor/ps3recomp/runtime/spu/spu_drain.c`. A low-rate sampler profile of a
race ride puts 11.11 of 43.58 lane-ms per 20 ms in host runtime under lifted
frames. `spu_drain_call_scoped_body_impl` and `spu_native_owned_run_ok` in
`vendor/ps3recomp/runtime/spu/spu_native_owned.h` hold 3.46 ms of it by one
count. PR #506 (`perf/spu-drain-diet`) cut the entry of the call and was
neutral in the frame time. This change cuts work in the slow path only. It
does not repeat a change of PR #506.

The changes in `spu_drain.c` and `spu_native_owned.h`:
1. `spu_drain_call` leaves the SIMD scope only when the entry did not hold
   the scope, or when the MXCSR of the entry was not in SPU mode. The
   top-level run holds the scope for the whole run. The nested enter then
   stores the same scope value, and the leave is an identity.
2. `spu_drain_call_scoped_body_impl` does not zero `f.prev`, `f.depth` and
   `f.image_id`. An interrupt writes the three fields when it links the
   frame.
3. `spu_depth_guard` keeps a small stack frame. The ring of drain sites is
   at file scope, and the report and the halt are in `spu_depth_trip`
   (`noinline`, `cold`).
4. The gate of the drain loop skips `spu_native_owned_run_ok` on a hop that
   names `spu_indirect_branch` and has no effect that the resolver does not
   make again. The resolver runs the admission of a policy context again
   (`spu_native_owned_miss`). `spu_owned_gate_effects` names the two effects:
   the probe of the job dump, and the call of the policy service in a service
   scope of this context. The gate stays for a hop that names a lifted
   function.

A cache of the admission is a fixture only:
`scripts/fixtures/spu_owned_cache.h`. It is not in the runtime. The cache
holds the answer of the owner scan of one context over one range of the pc.
A process-wide generation counter makes the cache stale. Each writer of
`ctx->resident_code[]` must add one to the counter: `spu_context_init` in
`spu_context.h`, `spu_overlay_note_get` and `spu_indirect_branch` in
`spu_channels.c`. The oracle `scripts/fixtures/spu_owned_cache_oracle.c`
compares the cache with `spu_native_owned_run_ok`.

Steps to adopt the cache:
1. Add the field `owned_cache` to `spu_context` and the counter
   `g_spu_owned_generation` to `spu_native_owned.h`. Move the text of the
   fixture header into `spu_native_owned.h`.
2. Add one to the counter at the six writers of `resident_code[]`: the
   `memset` of `spu_context_init`, the three writes of
   `spu_overlay_note_get`, and the two writes of `spu_indirect_branch`.
3. Remove `SPU_OWNED_CACHE_BENCH` from the fixture and from
   `scripts/bench_spu_call_path.py`.

Checks:
- `python scripts/check_spu_host_diet.py` (Windows `clang-cl`): the oracle
  runs 4 seeds of 40000 steps. It reaches the two cache kinds and the four
  writer functions of the fixture. The behavior fixture
  `scripts/fixtures/spu_host_diet.c` runs 10 scenarios. With `--mutants` the
  check builds one mutant per rule and needs a failing oracle or a failing
  scenario for each.
- `python scripts/bench_spu_call_path.py --against <base>`: host
  nanoseconds per lifted call before and after.
- Existing SPU and repository checks: `scripts/check_runtime_profile.py`,
  `scripts/check_spu_kernel_direct.py`, `scripts/check_spu_dma_fast.py`,
  `scripts/check_spu_mfc_registry.py`, `scripts/check_spu_inplace_merge.py`,
  `scripts/check_docs.py`, and `scripts/check_repository.py`.

Fork carry: branch `perf/spu-host-diet` in `robbe1912/ps3recomp` (fork PR #48,
base `combined` `da01a9e1`, merged into `combined` as `c8c20497`), commits
`2fe05e6f` (lean drain call slow path), `ca76b268` (depth guard stack frame),
`16651bcb` (skip drain gate on resolver hops), and `d477fc64` (non-x86
`spu_sf_csr_is_spu` stub).

Measured result: measured together with PR #513 in chain `w6-sd` (base
`87823f20`, 4 pairs, 8 rides): ride p50 19.67 to 19.18 ms (-0.50 ms, t -0.87),
race scene 23.14 to 22.51 ms (-0.63 ms, t -0.54), ride without death cam 20.25
to 19.71 ms (-0.54 ms, t -0.67); no regression. The microbenchmark gives host
nanoseconds per call only.

## cellVideoOutGetDeviceInfo SDK layout (#527)

Fork branch `fix/video-device-info`, based on `combined` `a9585cf7` (fork commit
[`af74a963`](https://github.com/robbe1912/ps3recomp/commit/af74a96344a556b01f21c5868dca6839a7b5fdef)).
Vendor carry in `vendor/ps3recomp/libs/video/cellVideoOut.c` and
`vendor/ps3recomp/libs/video/cellVideoOut.h`; the two vendored files are
byte-equal to the fork blobs `69671e80` and `cf6f52fe`.

Reason: `CellVideoOutDeviceInfo` omitted the 0x14-byte `CellVideoOutColorInfo`
block between the header and the mode list, so `availableModes` sat at +0x0C
instead of +0x20, and every `CellVideoOutDisplayMode` left `refreshRates`
unwritten. A guest that reads the modes at the SDK offset saw shifted entries
and no refresh-rate flags.

1. Header `cellVideoOut.h`: add `CellVideoOutColorInfo`, put the `colorInfo`
   field before `availableModes`, add the two
   `CELL_VIDEO_OUT_REFRESH_RATE_*` flags, and pin the layout with 7
   `_Static_assert` checks.
2. Source `cellVideoOut.c`: store big-endian refresh rates for the 480p, 576p,
   720p and 1080p modes with `ps3_bswap16`.

Upstream `sp00nznet/ps3recomp` PR 876 is open.

Checks:
- `python scripts/check_video_out_device_info.py` (Windows `clang-cl`, Linux
  Docker `mv-ci-linux:latest`): the production case reports `failures=0
  modes=4`, and the 3 mutants fail as required (dropped colour-info block,
  dropped refresh rates, host-order refresh rates).
- `python scripts/check_docs.py` and `python scripts/check_repository.py`.

Measured result: none. The change fixes the guest-visible struct layout only.

### PPU float results that match the console

Game source commit: this branch. The curated lifter's source preamble now
rounds these PPU instructions as the console does. A lift has to be
regenerated to use them.

- `vmaddfp` and `vnmsubfp` are fused: one rounding of the exact `a*c+b`
  (AltiVec Technology Programming Environments Manual, Rev. 3, Table 4-8 and
  section 4.2.2.1). `vnmsubfp` is `-(a*c-b)`, so an exact zero is -0; a NaN
  result is not negated. With FMA3 (`__FMA__`: `/arch:AVX2`, `-mfma`, as the
  guest sources are built) `ppu_vx_madd` and `ppu_vx_nmsub` use
  `_mm_fmadd_ps` and `_mm_fmsub_ps`; otherwise, and with `PPU_VX_SCALAR`,
  per-lane `fmaf`. Before, the product was rounded first. In the current lift
  that is 16,217 `vmaddfp` and 1,760 `vnmsubfp` sites. This also gives the
  fused TransformPoint result that #302 records in the lifted code.
- `fmadds`, `fmsubs`, `fnmadds` and `fnmsubs` round once to single
  (`ppu_fmadds_core`). The double `fma` followed by a conversion rounded
  twice. That differs only when the double result is exactly halfway between
  two singles; then the sign of the exact remainder (an error-free sum of
  `a*c = p + q`, `b` and `-r`) picks the side. sp00nznet#823 records the
  console value: `1.5 x 20000.6f + FLT_MIN` is `46EA61CD`, not `46EA61CC`.
  The fast path tests the 29 low mantissa bits of the double result.
- `fsqrts` rounds once to single in the same way (the square-root
  remainder is exact in one `fma`).
- `fsqrt`, `fsqrts` and `frsqrte` of a negative number give the default
  QNaN `7FF8000000000000`, not x86's `FFF8...` (sp00nznet#823).
- `stfs`, `stfsu`, `stfsx` and `stfsux` store a bit copy of the double (Book I
  4.6.3, `ppu_stfs_bits`): `FRS[0:1] || FRS[5:34]` above exponent 896 and for
  zero, infinity and NaN (a signalling NaN stays signalling), the truncated
  denormal from 874 to 896, and a signed zero below 874, as the console stores
  it (sp00nznet#823: `3F80123456789ABC` stores `3C0091A2`, not `3C0091A3`).

Not changed: `fres`, `frsqrte` and the VMX estimates are still exact rather
than the console's table estimates; VSCR[NJ], FPSCR status bits and
non-nearest rounding modes are not modelled.

`scripts/check_ppu_fp_console.py` compiles the lifter's preamble and compares
each helper with an exact `Fraction` oracle over 17,719 scalar and 4,000
vector cases: results exactly halfway between two singles in the double, true
ties, cancellation, exact zeros, subnormal and overflow edges, every `stfs`
exponent band and the sp00nznet#823 hardware values. It builds with and without
FMA3 and with `PPU_VX_SCALAR`, checks the emission of each instruction, and
rejects ten mutants (the old double rounding, a wrong midpoint mask, a lost
remainder sign, the old negative NaN, a twice-rounded `fsqrts`, a rounding
`stfs`, a wrong denormal shift, a kept value below the denormal range, an
unfused `vmaddfp` and a `vnmsubfp` without -0). `check_ppu_vmx_float.py`
uses `fmaf` per lane as the reference for the two fused opcodes and adds FMA3
builds and an unfused mutant.

Measured on the owner's host (i7-12700K + RTX 4070 SUPER, 175 Hz), with the
two vector helpers fused in a regenerated tree: race HUD+0..90 s, 8 v 8,
-0.62 +/- 1.47 fps, p = 0.68 (#533). No visual or physics comparison yet.

## Batches in flight (#233)

Game source commit: this branch. Not in the fork.

With `RSX_DRAIN_OVERLAP=1` a batch is recorded while the last one runs, but
its submission still waits for that one, because both use the same command
allocator, descriptor windows and sampler tables. `RSX_BATCHES_IN_FLIGHT=2`
or `3` (default 1, the old path) moves the wait to an older batch.

`rsx_batch_ring.h` holds the rules and no D3D12: which batch has to be
complete before the next submission, and which are complete. A depth of n
needs n + 1 upload segments, because one more batch is recorded meanwhile.

| Shared before | With the ring |
|---|---|
| Vertex and constant uploads in two halves | n + 1 segments; `rsx_upload_reserve` grows any number of them |
| Command allocator of the swapchain buffer | One for each batch of the ring |
| References of the recorded pipelines | One list for each batch, dropped when that batch is complete |
| Descriptor windows (`RSX_SRV_REUSE`) | Only appended; a restart waits for every batch |
| Sampler tables | Only appended; reclaimed behind a full wait when the base heap is full |
| Texture slots | Not evicted while a batch uses them; a new upload waits while a copy still reads the staging buffer |
| A depth surface that grows, the font atlas, the legacy vertex buffer | Rewritten behind a full wait |
| Fence value | A new one for each batch. `wait_for_gpu` leaves a signalled value behind, so the old path signals a value that is complete already |

Batch timing reads two timestamps per slot after the fence completes.
`RSX_PHASE_GPU_DRAWS=1` still waits for each batch because draw records share one slot.
CPU reads of surfaces wait as before. At shutdown the backend prints the
number of batches, of waits and of full waits (`settles`).

The idea to keep more batches in flight comes from the design notes of
dodoflump/K2XPC (`docs/RENDERER.md`); no code of it is used.

`scripts/check_rsx_batch_ring.py --mutants` runs the rules against a simulated
GPU that completes batches at random times, grows upload buffers of 2 to 4
segments, checks that each shared rewrite has its guard, and rejects 24 broken
versions.

## Wake the FIFO walker at frame submit (#571)

Fork `review/submit-571` carries `libs/video/cellGcmSys.c` in `9f24dae9`
and `4c555a1c`. With `GCM_PUT_KICK=1`, a frame submit signals the existing
event. A parked read pointer still waits. `scripts/check_gcm_put_kick.py`
checks the wake, the idle wait and the submit counters. No race time is
available for this version.

## Legacy atlas upload per batch (#600)

The backend uploads its legacy atlas texture (B8, descriptor 0) for a batch
with a draw that samples it and for a batch with no atlas resource for the
size of the bound texture. `RSX_ATLAS_ALWAYS=1` uploads it for each batch
with a new B8 bind, as before. The count line of a run is
`[ATLASUPLOAD] batches=<n> skipped=<n> uploaded=<n> no_resource=<n>`.
Game-free coverage: [check_rsx_atlas.py](../scripts/check_rsx_atlas.py).
The same two vendor files are on the fork `robbe1912/ps3recomp`, branch
`review/atlas-600-lead` at `0719f21a53d4d0f062880a04a937eff3a62e129a`
(`libs/video/rsx_d3d12_atlas.h`, `libs/video/rsx_d3d12_backend.c`). The
blob ids are equal in the game and in the fork at that commit.

## Window menu key and close exit (#578)

Game source commit: this branch. `DefWindowProc` opens the window menu for ALT
and F10 and runs its own message loop until the next key. The render thread
owns the window, so no frame was drawn. The window procedures of
`rsx_d3d12_backend.c` and `rsx_null_backend.c` now return 0 for
`WM_SYSCOMMAND` / `SC_KEYMENU`. Alt+F4 is `SC_CLOSE` and still closes.

The fork `robbe1912/ps3recomp` carries the two window files on branch
`review/close578-lead`. Commit `0b9aa4f3` is a copy of the two files of game
`main` at `d58f45a97`. Commit
[`464243ad803b`](https://github.com/robbe1912/ps3recomp/commit/464243ad803b)
adds the menu key guard to both (`libs/video/rsx_d3d12_backend.c`,
`libs/video/rsx_null_backend.c`). The blob ids are equal in the game and in
the fork at that commit.

## A guest store lands the pending bytes of its render target first (#572)


Game source commit: this branch. A guest store to a render target that the
GPU wrote was lost: the next read packed the whole old target over it (#241).
MotorStorm frees a race target and reuses its memory for the menu background
video, which ended in the crash of the second race (#551).

- `guest_read_sync.h/.c`: `vm_cpu_write_sync(address, bytes)` with the handler
  `vm_write_sync_set_handler`. It uses the page marks of the read sync.
- `ppu_fastmem.h`, `ppu_loader.cpp`: a marked page has both route bits,
  `PPU_FM_K_READ` and `PPU_FM_K_WRITE`. The out-of-line scalar stores call the
  sync before the reservation step. An unmarked page costs nothing new.
- `ppu_fs.cpp`, `sys_fs.c`: a file read calls it for its whole buffer.
- `rsx_cpu_surface.inc`: `cpu_surface_write_clear` returns at once on the
  calling thread when no surface there has pending bytes. Otherwise the
  renderer runs `cpu_surface_write`, which copies the surfaces that the store
  touches. `RSX_CPU_SURFACE_WRITE_SYNC=0` turns the rule off.

The fork `robbe1912/ps3recomp` carries the seven vendor files on branch
`review/store572-lead`. Commit `bae9a5e155` is a copy of the seven files of
game `main` at `b66dec6e0`. Commit
[`9d057817a563`](https://github.com/robbe1912/ps3recomp/commit/9d057817a563d96c277f8af852bdd2f35913a445)
holds them with the change of this section (`include/ps3emu/guest_read_sync.h`,
`runtime/memory/guest_read_sync.c`, `include/ps3emu/ppu_fastmem.h`,
`runtime/ppu/ppu_loader.cpp`, `runtime/ppu/ppu_fs.cpp`,
`runtime/syscalls/sys_fs.c`, `libs/video/rsx_cpu_surface.inc`). The blob ids
are equal in the game and in the fork at that commit.

Not covered: `stvx`, `dcbz`, `stwcx.`, SPU DMA puts, host writes through a
pointer, and the refresh of the host texture after a guest store.

## Display draws and free memory no longer stop the guest after a race (#576)

Game source commit: this branch. After a race the vehicle selection screen ran
at 50 to 65 fps instead of 175, and the menu video was slow. Two causes, both
in `rsx_cpu_surface.inc`:

- A recorded draw to a display buffer has no row count, and 0 rows meant "can
  be anywhere". Each frame ends with such draws, so every guest access of
  marked memory waited for the renderer. `cpu_surface_recorded_height` now
  takes the rows from the surface clip, in samples. An unknown layout stays
  unknown. A store whose check met a change of the surface table checks again,
  up to 8 times, before it waits.
- An access of memory that is still marked, but that no surface uses, took the
  queue each time. Each client thread now keeps the last range that the table
  proved free, one for loads and one for stores, with the version of the table.
  A change of the table or a recorded draw ends the range.

The fork `robbe1912/ps3recomp` carries the two vendor files on branch
`review/ready89-576-lead`. Commit
`b11c23575e154b0aef918407027462d77c80c696` holds `libs/video/rsx_cpu_surface.inc`
with the blob id `5276467f289fc79b125c953c17262e340a707ee3` and
`libs/video/rsx_d3d12_backend.c` with the blob id
`46198c71ff0f7318610ebedb489b1f32948fd4f5`, equal to the blobs of the game
files on this branch.

No switch. The checks are `check_cpu_surface_display_rows.py` and
`check_cpu_surface_near.py`. Measured in the game (i7-12700K, RTX 4070 SUPER):
the vehicle selection screen after a race runs at 175 fps.

### Memory with a new owner ends the old targets (MS_MEMORY_GIVEN)

Game source commit: this branch. A render target stays on the GPU after the game
has freed its memory. Its picture then landed over the data of the next track
(black triangles on the ground), its page marks sent each access of the new data
through the slow path (99 instead of 150 fps in the second race), and the list
of the cube textures filled up. The game's allocator now reports such a block
(`src/motorstorm/graphics_memory.cpp`), and the renderer ends what is left there.

- `guest_read_sync.h/.c`: `vm_memory_given(address, bytes)` with the handler
  `vm_memory_given_set_handler`; `vm_read_sync_unmark_range` ends the marks of
  whole pages, with a hook for the page bytes of the fast memory path.
- `ppu_loader.cpp`: `ppu_fm_unmark_sync` gives these page bytes the value that
  they have without the marks.
- `rsx_cpu_surface.inc`: `cpu_surface_forget` drops the targets, the depth
  surfaces and the cubes that begin in the block, without a copy, and ends the
  marks that no live target needs. A report waits until the published commands
  are read, at most 250 ms, and until the current batch ends. A recorded draw
  marks its pages at once. A load or a store that comes between the two looks
  of the pump and needs a recorded draw waits for the next look.
- `rsx_d3d12_backend.c`: `off_rt_drop` and `rt_cube_forget(address, end)`. A new
  target takes its first picture from the address of the draw. Its offset alone
  named main memory for each offset that the title maps.
- `rsx_deform_surface.inc`: `rsx_deform_given` empties the record of a
  deformation map. `rsx_read_sync_memo.h`: the memo can be cleared.

`MS_MEMORY_GIVEN=0` turns the reports off. The checks are
`check_memory_owner.py`, `check_graphics_memory.py` and
`check_rsx_read_sync_edge.py`.

The fork `robbe1912/ps3recomp` carries the seven vendor files on branch
`review/ready93-lead`. Commit
`4cca3f7adbb603532acee0f850686f0e4f40e06d` holds `include/ps3emu/guest_read_sync.h`
with the blob id `05c4a9d0534664b95e92e7d7003751d28520704e`
and `libs/video/rsx_d3d12_backend.c` with the blob id
`7ee06e480ec0a5e4b8216a9aa84ffac8cfd77d91`. Commit
`195c7e1dd735b2933ab2dd1d6a0e0e0be97188d3` holds `libs/video/rsx_cpu_surface.inc`
with the blob id `d1e28c72cae835f2ec3fe488df2222832ada683c`,
`libs/video/rsx_deform_surface.inc` with the blob id
`983ea5550c90222c7f0acf8ad447996e41ecd421`, `libs/video/rsx_read_sync_memo.h`
with the blob id `7982267a7a9668e45eda8669835809e058957968`,
`runtime/memory/guest_read_sync.c` with the blob id
`4e33c050aab5c196ba268ab80d2168518fe9387c` and `runtime/ppu/ppu_loader.cpp`
with the blob id `95b4851e03074da650d3429ca1bff8945536c790`, equal to the blobs
of the game files on this branch (`git log --all --find-object=<blob id>` in a
clone of the fork finds the commit).

Five repairs run also with `MS_MEMORY_GIVEN=0`: a queued store is served as a
store; a load or a store that needs a recorded draw waits for the next look of
the pump; a recorded draw marks its pages at record time; the profile counts the
picture under a store; a new target takes its first picture from the address of
the draw.

### The shader cache works below a mount point of Wine

Game source commit: this branch. The disk cache refuses a folder whose path goes
through a reparse point. Wine shows each mount point of the host as one, and on
SteamOS `/home` is a mount point, so the cache stayed off on a Steam Deck and
each program was compiled during the race.

`rsx_shader_disk_cache.h`: on Wine a mount point in the path is accepted. A link
or a junction on Windows is refused as before.

The check is `check_shader_pipeline.py` (Windows job): a path through a junction
is refused, and with the answer of Wine the same path stores the programs and the
next start reads them.

## Freed memory is used again (`sys_memory.c`)

Game source commit: this branch. `sys_memory_allocate` and
`sys_memory_allocate_from_container` gave each block new addresses and never used those
of a freed block again. MotorStorm takes 2 MB and 6 MB for the physics of each race and
frees them after it. In a session of 25 races the window up to `0x60000000` was used up,
with most of the memory free, and the game ended itself with
`sys_memory_allocate_from_container(6291456 bytes) failed`.

A freed block now keeps its place in the list, and the next request with the same size
and the same kind of page gets its addresses, with zeros in them as in new memory. Each
other request gets new addresses as before. The translation of the SPU addresses keeps
its record of the block, so it needs no new one.

The check is `check_memory_addresses.py`: 300 races with the production allocator; 9
broken versions fail.

## The player chooses the sound output and the dead zones while the title runs

Game source commit: this branch. The menu SETTINGS of the game uses these calls. Without a
call and without the switches, sound and sticks are as before.

- `libs/audio/cellAudio.c`: `cellAudio_list_outputs` gives the names and ids of the devices
  that can play now, and `cellAudio_choose_output(id)` takes one of them; `AUDIO_OUTPUT=<id>`
  does the same at the start. The device thread opens it at once, by the same way as a new
  default device, so a switch loses no block. While the device is not there, the default one
  plays. `OnDeviceStateChanged` wakes the thread only for the chosen device, through the lock
  of the wake handle.
- `libs/input/cellPad.c`: `cellPad_set_stick_deadzone(right, percent)`, and
  `PAD_DEADZONE_LEFT` and `PAD_DEADZONE_RIGHT` at the start, 0 to 100. Not set, both sticks
  keep `PAD_STICK_DEADZONE` (7849 of 32767). The sticks of a Steam Controller go the same way.

Game-free coverage: [check_audio_output_follow.py](../scripts/check_audio_output_follow.py)
(`--output` of its fixture) and [check_pad_deadzone.py](../scripts/check_pad_deadzone.py).

## The depth offset in a shadow map of another size

Game source commit: this branch. `RSX_SHADOW_SCALE` above 1 made the offset of the polygons too
small: the factor of `glPolygonOffset` counts the change of depth from one pixel of the map to
the next, and in a map of twice the size that is half as much. Surfaces at a flat angle to the
light flickered (MotorStorm, a ramp with the shadows HIGH and ULTRA).
`dr_shadow_offset_key` multiplies the factor with the scale of the draw. The units stay.

The check is [check_rsx_polygon_offset.py](../scripts/check_rsx_polygon_offset.py).

## More anisotropy than the title asks for (`RSX_ANISO`)

Game source commit: this branch. `RSX_ANISO=<2, 4, 8 or 16>` gives each texture that the title
reads smoothly and that has mip levels at least this anisotropy, with smooth steps between the
levels. `rsx_d3d12_set_anisotropy` changes it while the title runs. Not set or 1, every sampler is
the one of the title. Point filters, textures without levels, depth comparisons and the units that
the pixel shader does not read stay as they are. The value is part of the key of the previous
bind, so a change takes effect with the next draw.

Files: `rsx_d3d12_guest_sampler.h` (`rsx_guest_sampler_sharpen`) and
`rsx_d3d12_sampler_tables.inc`. The check is
[check_rsx_sampler_tables.py](../scripts/check_rsx_sampler_tables.py).

## `RSX_SHADOW_SCALE=off`

Game source commit: this branch. The renderer takes `off` as the scale 1
(`rsx_res_scale_shadow_text` in `rsx_res_scale.h`), at the start and while the title runs. That
the title draws nothing into its shadow map is the work of its own module
(`src/motorstorm/shadow_switch.cpp`). `RSX_RES_SCALE` does not take the word. The check is
[check_rsx_res_scale.py](../scripts/check_rsx_res_scale.py).
