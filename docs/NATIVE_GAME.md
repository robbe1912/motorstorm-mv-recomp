# Native game operations

## Deformation depth sampling prototype (#302)

The [typed depth sampler](../src/motorstorm/deformation_depth.h) accepts four
byte-valued depth samples, two fractional coordinates and a point/bilinear mode.
It uses ordinary sample data rather than guest registers, memory or GPU handles.
Its arithmetic retains the original single-precision rounding boundaries and
three double fused multiply-add operations. Inputs outside the admitted finite
unit interval are rejected before calculation; caller FP rounding, exception
flags and x86 DAZ/FTZ state are restored.

`python scripts/check_deformation_depth.py` compares 1,317 authored cases across
16 caller FP settings against an independent exact-rational rounding oracle. It
rejects four actual-source mutants: omitted single rounding, a wrong corner,
ignored filtering and lost caller MXCSR. A separate private check extracts the
actual emitted arithmetic and its real generated helpers: all 1,302 admitted
cases agree. That fixture uses authored storage and does not exercise the
texture callbacks, coordinate transformation, borders or GPU synchronization.

Original ELF instruction bytes match all 346 GetDepth, 144 TransformPoint and
six pixel-size instructions exported from an isolated copy of the saved Ghidra
project. Original project hashes remain unchanged. The recovered plan maps a
successful normalized coordinate to `x * width` and `(1 - y) * height`, clamps
only that top-left coordinate, calculates byte offsets with `NumBytes(format)`,
then reads right/below neighbours without clamping them. It also caches the
surface selected from `(arg >> 20) & 0x7ff` at manager offsets `0x44/0x4c`.
`python scripts/check_deformation_depth_plan.py` independently checks this pure
plan over 1,038 cases and 16 caller FP modes, rejecting lost V inversion,
incorrect X clamping, an aliased right neighbour and lost caller MXCSR. It is
still not a provider or a game binding: concrete
live callback ownership, FIFO/GPU visibility, border allocation and the query
ABI require proof. No readback wait is skipped and no frame-time improvement or
stable 30 FPS is claimed; the full native query and coherent view remain open
under [issue 302](https://github.com/robbe1912/motorstorm-mv-recomp/issues/302).

Read-only Ghidra export now identifies the calls as `PixelBuffer::Lock` at
`0x799db4` and `PixelBuffer::UnlockInternal` at `0x799728`. The former marks
the buffer locked at object offset `0x38`, records the requested lock mode at
`0x3c`, selects/retains a backing object from `0x8c` according to `0x70`, then
writes that backing object's word-4 value to the output pointer and returns a
masked status. Its two import thunks resolve to
`GcTexture::GenericGetMipLevel` (`0xc84620`, 249 instructions) and
`IntrusivePtrRelease(GcResource*)` (`0xc8107c`, 33 instructions), with the
thunks changing the verified TOC from `0xe8a6c0` to `0xe9a128` first. Thus the
callback acquires a retained mip-level resource view and releases temporary
resource references; its return remains a status, not an allocation extent.
`UnlockInternal` clears only the lock marker at `0x38`. `GetDepth` does not
test that status before dereferencing the output pointer; a previous probe
incorrectly treated it as an allocation extent and rejected all 32 numeric
pairs. This is static ownership evidence, not live arithmetic-replay evidence:
neighbour sampling can cross the logical image edge, and backing allocation
extent, aliasing, FIFO/GPU visibility and lifetime proof remain necessary
before binding.

Eight complete original DWARF declarations agree on the 28-byte `GcResource`
layout. Its allocation pointer, size, CPU address, RSX offset and parent handle
occupy offsets `0x08/0x0c/0x10/0x14/0x18`. The byte-verified 27-instruction
`SetEverythingFromParent` at `0xc81100` retains the parent and copies its size
unchanged while adding the selected view offset to its CPU address and RSX
offset. Complete byte-verified `SetUserSize` (`0xc80e64`), `SetUserAddress`
(`0xc80ea8`) and `AllocateLinear` (`0xc816b4`) establish separate size assignment,
address mapping and allocation paths. In particular, `SetUserSize` assigns the
size word directly. An inherited size therefore needs its actual allocation
and view-offset provenance before it can bound neighbour samples. Live alias,
FIFO/GPU visibility and usable view lifetime remain required for admission.

An observation-only next step is available only in an explicitly flagged build
(`PORT_DEFORMATION_DEPTH_OBSERVER=ON`) and when its separate runtime switch
`MS_DEPTH_OBSERVER=1` is set. Immediately after generated PPU registration and
before guest dispatch, it enables observation for original-US `GetDepth`
(`0x0029c684`) and shadows the registered `PixelBuffer::Lock` (`0x00799db4`)
entry. The verified generated-input binding renames the exact GetDepth body in
a worktree-local copy and routes both direct and registered callers through the
observer. Disabled observation invokes that retained original directly. Enabled
observation also invokes both retained originals and preserves their returned
register state. The copied GetDepth body temporarily redirects its byte reads
through a wrapper that calls the TU's original fast/slow reader exactly once,
retaining synchronization, errors and returned bytes. The original memory macro
is restored outside that verified function. Exact older prepared copies can
upgrade to this recipe without changing the shared generated tree.

Independent 64-call budgets cover completions with and without nested Lock,
retaining at most 128 raw sample lines and announcing each exhausted class.
The first 64 nested Lock attempts additionally retain format, dimensions, the
written output pointer, transformed coordinate bits and root/parent resource
headers through the normal VM metadata API. The root's remaining 13 words
retain its complete 80-byte `GcTexture` layout, including type, hardware
descriptor and face size. Original DWARF establishes this extent; the generic
parent remains limited to its 28-byte resource header. Pinned instructions bind Lock's
output to SP+0x70 and coordinates to SP+0x74/+0x78. Five original byte reads
retain their actual addresses/results, including the interpolation-mode byte.
Each metadata line carries its completing query sequence. Additional metadata
reads and logging perturb timing. Resource headers are sequential observations;
allocation suffix bounds, aliases and FIFO/GPU lifetime still require admission.
The retained Lock status remains distinct from an allocation extent.

Immediately after the fifth original byte read, while the original PixelBuffer
Lock remains active, the observer submits the four corner addresses to the
transactional renderer snapshot API. The same 64-query metadata budget bounds
acquisition. A query sequence joins status and acquired bytes to original reads.
Successful acquisition executes the typed native plan, checks all four addresses,
and evaluates the native point or bilinear sampler. Completion logs compare
acquired bytes and native result bits with the original query. The original
Unlock completes normally. Incomplete captures skip acquisition, and wide
addresses report invalid without truncation.

The snapshot observes a subsequent renderer boundary within the original Lock
interval. Input diversity, view identity, allocation ownership and producer
ordering still require live validation before full native query admission.

`scripts/check_deformation_depth_observer.py` compiles the actual observer
against an authored generated-input binding and registry fixture. It checks
disabled/missing-entry installation, direct/table fallback results, exact original
byte-read counts and order, metadata/parent fields, legacy-copy upgrade, memory
macro restoration and independent budgets. Sixty-five calls without Lock precede
65 with Lock. Snapshot controls cover exact corner order, disabled/incomplete
queries, 64-bit address rejection, successful differing bytes and unchanged
fallback results for unavailable, invalid and failed requests. Nonzero point and
bilinear controls check native results and sixteen caller FP environments.
Ten mutants
exercise bypassed entry, global-budget starvation, corrupted captured bytes,
wrong coordinate offset, excess metadata reads, corrupted texture words and
truncated probe addresses, acquisition after Unlock, corrupted native results
and swapped interpolation corners.
The earlier registry-only observer missed direct GetDepth calls; zero samples
from that build leave operation presence unproven. Live numeric pairing,
coherent-view admission and performance acceptance remain separate gates.

### Experimental native GetDepth query

An observer build also includes a handwritten GetDepth control path. Select
`--depth-observer --native-depth 1` through the supported launcher. The launcher
checks its native-query build marker and executable hash before creating the
owned process. Mode `0` selects the original query and its observer.

The native path performs manager readiness, cached or scanned surface selection,
original virtual Lock, typed coordinate planning, transactional corner acquisition,
point or bilinear evaluation, virtual Unlock and cache cleanup. It constructs the
homogeneous point, reads both matrix rows and executes the
typed native projection. Its native surface-table lookup selects the matrix,
and original virtual Lock/Unlock callbacks acquire and release the pixel view.
Queued PPU trampolines complete at those virtual call boundaries.
Unavailable bulk acquisition uses the normal scalar services in
original corner order. Invalid or failed acquisition raises a visible error with
Lock, cache, stack and TOC cleanup. The original default-depth constant is 0.25.

`scripts/check_deformation_query.py` exercises the actual adapter with authored
objects and callbacks across sixteen caller FP environments, direct and deferred
calls, cache paths, early returns, nonzero samples and twelve rejected mutants.
Controls reject retained projection dispatch,
a wrong homogeneous coordinate, matrix alignment/stride changes and ignored guest
VSCR[NJ], alongside acquisition, fallback and cleanup failures.

The matrix lookup decodes the sector and element selector, request bits, nullable
sector entry, signed entry count and simple versus complex representation.
Complex entries use an 80-byte record with its matrix at offset 16, retaining
the original 32-bit address arithmetic. Sixteen table-selection cases and eight
additional compiled mutants cover those boundaries and reject retained
SurfaceQuery dispatch. The authored query fixture now supplies actual property
tables and record-request flags instead of forcing a matrix through a stub.

Private verification matches all 207 SurfaceQuery instructions and its 13-instruction
pure interpolation helper against the selected original ELF. A 6,912-case
comparison checks the native matrix selection against the pinned original,
including query flags, sector/element boundaries, signed counts, representation,
material combinations and address wrapping. Original writes stay within its
local result and stack. TransformPoint consumes only that result's matrix field.
The other material outputs remain unused by this native query. This isolated
comparison preserves the retained pixel-ownership and GPU-lifetime requirements.
The integrated source `82de9745488f6d50cd38d74e827ec8a2eb493aba` completed
owned normal PLAY in `20261116T150333.476773Z`, using EXE
`5c3a7c7476aaeb31b0482baf58d9c34285b65b9a757831765963d9bb65b4bab2`.
Seven required menu inputs and one observed SONY skip were acknowledged. The
240-second post-target observation closed through the owned guard after
464.187 seconds, with no resource breach. Last logged counters were
`completed=48128 sampled=10856 snapshots=10856 scalar=0 projected=10856`.
This establishes current native matrix selection, projection and successful
snapshot execution. The inspected final image shows timer 01:54.28, LAP 0/2,
POS 15/15, rider near the start and AI traffic ahead. Ground, banner and vehicle
shading defects remain visible.

All 64 captured inputs matched the pinned original/native coordinate and result
bits and original corner addresses. A corrupted-result control failed. The
records contain 64 distinct world points but only zero matrix rows, coordinates
and sample bytes. Property tables in the private comparison are reconstructed.
Broad live numeric diversity and actual property-record pairing remain open.

The final durable CSV window contained 168 successful Presents over 60.190749
seconds, averaging 2.791127 Presents/s, with interval p50/p95/p99/max
360.696/402.068/416.299/428.820 ms. Conditions were checked optimized Debug,
general O1 with renderer-specific O2, API validation disabled, prompt byte-read
service enabled, internal captures, CPU-surface diagnostics and required PM
interpretation. This is one instrumented observation. Matched speedup evidence,
minimum 30 FPS, graphics parity and interpreter removal remain open.

The first 64 successful snapshot result records join one-to-one with request
profiles through client/renderer IDs and absolute queued/started/finished QPC
timestamps. Their 5.252211-second span contains 2.021320 seconds of request
latency, including 1.878526 seconds queued and 0.142248 seconds of renderer
service. These measure snapshot request waits and service. Total GetDepth
operation timing and exclusive critical-path attribution remain open. The
private pinned packet at
`temp/depth-projection-evidence/20261116T150333.476773Z/` retains the launch,
build identity, numeric comparison, request timing, unsuspended per-thread CPU
observations and artifact hashes.

Integration with prompt CPU byte-read service preserves queued snapshot
requests and their suffix until the owned FIFO boundary. A regression with a
snapshot between byte reads failed before applying the validated toolkit
barrier and now rejects its omission. The GPU fixture includes the recorded
draw height used to track pending colour ranges.

With `MS_DEPTH_OBSERVER=1`, the first 64 successful native samples additionally
record owned point/matrix bits, projected coordinates, dimensions, byte offsets,
fractions, interpolation mode, four sample bytes and returned result bits.
Records retain snapshot versus scalar-fallback status and an atomic sample
sequence. Logging occurs after Unlock and adds no guest or GPU reads. Capture
disabled and 80-call cap controls, authentic authored fields, fallback records
and four additional capture mutants run in the query checker. These bounded
records support private original/native numeric pairing from actual live inputs.
An earlier private comparison with the pinned emitted original passed the control,
output and ABI cases under nearest-even host rounding and four DAZ/FTZ settings.
The emitted original changes results under non-nearest host rounding. These
historical differences remain recorded in the private comparison. Diverse live
inputs, producer lifetime and matched gameplay timing
remain acceptance gates for issue 302 and the stable-30 goal.

The original projection also exposes a fused-rounding dependency. A byte-verified
144-instruction TransformPoint case wraps a cancellation result to 0.0 under the
preserved emitted arithmetic and to the expected 1.0 using the canonical VMX
fused helper. The lifter of `main` (commit `57eda4b`) emitted a separate product and sum for
`vmaddfp` and `vnmsubfp`. The lifter now emits them fused (see "PPU float results that
match the console" in `docs/VENDOR.md`); a lift regenerated with it computes the
projection as the console does. `scripts/check_ppu_vmx_float.py` and
`scripts/check_ppu_fp_console.py` cover that output.
The exact fused oracle stays in `scripts/check_deformation_projection.py` for
the typed projection below. The typed projection below carries the fused contract into the
native query without regenerating the preserved input tree.

The experimental native query now binds the typed projection directly. It retains
binary32 fused multiply-add boundaries, the pairwise row reduction, VSCR[NJ]
subnormal handling and signed fractional wrapping. The original caller's aligned
point load supplies XYZ, and the verified homogeneous constant supplies W. Matrix
views retain the original aligned vector loads. The query counter additionally
records `projected`, and the launcher marker identifies typed projection.

`python scripts/check_deformation_projection.py` checks 544 authored projections
against an independent exact-rational binary32 oracle across sixteen host FP
settings. Five source mutants reject unfused arithmetic, a wrong point lane,
missing negative wrapping, ignored NJ and caller FP leakage. A private comparison
passes the same cases against the byte-verified 144-instruction original using
canonical VMX FMA/add helpers. This preserves the distinction between the original
instruction contract and the saved generated arithmetic's cancellation error.
The comparison requires exact finite output bits and matching NaN classification.

Owned muted DX12 run `20261113T123822.614497Z`, EXE `147d0f56...6fc2`, used
the proven v4 normal-PLAY profile with seven acknowledged required inputs and
exactly one screen-gated SONY intro skip. It observed race HUD frame 35, whose
timer reads 00:18.06, LAP 0/2 and POS 10/15. The last logged query counters were
`completed=31744 sampled=28 snapshots=28 scalar=0 projected=28`, establishing
at least 28 typed projections with successful transactional samples. The guard
closed after 386.593 seconds, including 120 seconds after target observation,
with no resource breach. The packet and local analysis are pinned. Dark ground
patches remain visible. This binary predates the fragment-program bound fix in
PR 317. Diverse live numeric pairing, graphics parity, matched operation timing,
interpreter removal and minimum 30 FPS remain open.

Integrated muted DX12 run `20261115T180150.936696Z`, EXE `8de408f2...9fbe`,
reached the race HUD through normal PLAY with seven acknowledged required inputs
and exactly one observed SONY skip. Its final logged checkpoint was
`completed=52224 sampled=383 snapshots=383 scalar=0 projected=383`.
Frame 44 shows timer 01:43.95, LAP 0/2 and POS 15/15, with the rider at the start
and AI vehicles ahead. Ground, banner and vehicle shading defects remain.
The guard closed after 428.031 seconds with no resource breach. The pinned
packet includes its build identity and local analysis.

The final acknowledged durable CSV window contains 142 successful Presents in
60.089014 seconds, or 2.363 Presents/s. Median and p95 intervals are 430.928 and
490.355 ms. This single instrumented window used checked optimized Debug with
renderer optimization disabled, internal captures, CPU-surface diagnostics and
required PM interpretation enabled. Native-query counters increased inside the
window. Matched repetitions, separate operation timing, graphics acceptance,
interpreter removal and minimum 30 FPS remain outstanding.

Bounded-input run `20261115T185410.152811Z`, EXE `738eadc9...bd7d`,
reached the race HUD through seven acknowledged required inputs and exactly one
observed SONY skip. Its last logged counters were
`completed=34816 sampled=1523 snapshots=1523 scalar=0 projected=1523`.
The guard closed after 323.453 seconds without a resource breach. Frame 36 shows
timer 01:51.94, LAP 0/2 and POS 15/15 with the rider near the start. Ground,
banner and vehicle shading defects remain visible.

A private replay of all 64 authentic input records matches original, native and
logged coordinate/result bits, original scalar corner order and lease cleanup.
A corrupted-result control fails. The records contain 64 distinct world points,
but every matrix row, coordinate and sample byte is zero. Authored nonzero and
NJ controls also pass. This live set therefore leaves broader numeric diversity
and live GPU producer/lifetime acceptance open. The final durable instrumented
window averages 2.376 successful Presents/s under the same checked optimized
Debug, general O1 with renderer-specific optimization disabled, API validation,
capture/diagnostic and required-interpreter settings.
No matched comparison or minimum-30 acceptance follows from this run. Its pinned
packet includes input records, comparison receipt, build identity and analysis.

Owned DX12 run `20261109T094927.873395Z`, EXE `56fe9332...e909b`, reached
race HUD frame 35 through seven acknowledged required inputs and one observed
intro skip. The inspected HUD reads 00:28.44, LAP 0/2 and POS 12/15. Its original
global budget retained 64 completed GetDepth entries, all with `lock-seen=0`;
later Lock presence remains unknown. The post-target guard closed at 439.969 s
with no resource breach. Service-failure and repeated-DMA diagnostics remain
retained. Rectangular shading is visible; graphics, stable 30 FPS, successful
numeric inputs and the coherent native query remain unaccepted.

Owned run `20261109T102813.736399Z`, EXE `c3cacc3a...6af7`, reached the race
through seven required inputs and one observed intro skip. Its post-target guard
closed at 402.406 seconds without a resource breach. Fifty-nine complete queries
join metadata, original byte addresses/results and original return values. The
native plan matched all four sample addresses; plan and arithmetic controls
retained exact results across 16 caller FP environments. This capture contains
one distinct input: coordinates (0, 0), four zero bytes and zero return. Broader
live numeric coverage remains required.

Observed dimensions were 4096 by 4096 with one-byte samples. The unclamped
neighbour row crosses the logical image edge while remaining inside the root's
declared allocation span. Allocation/view provenance, aliases, target generation
and renderer-managed FIFO/GPU visibility/lifetime remain admission gates.
Metadata reads and captures perturb timing. The retained stderr includes 1,248
service-failure and 229 repeated-DMA halt diagnostics. Race captures still show
rectangular shading defects. Full native-query and stable-30 acceptance remain
open.

The existing CPU-surface readback wait now rechecks its own target fence after
every event notification, retains the 30-second bound, and rejects device loss,
the removed-fence sentinel and counter overflow. Older notifications cannot
authorize mapping unfinished GPU work. `check_rsx_surface_fence.py` exercises
nine authored wait/error outcomes and rejects three source mutants. Its optional
`--gpu` test passes on an RTX 3080 with the D3D12 debug layer, a real blocked queue,
stale notification and repeated fence reuse; the actual previous wait fails the
target-completion assertion. This proves the fence protocol, not full snapshot
pixels, native GetDepth admission or a frame-rate improvement.

The next native trial (EXE `bd46a24c...59abdb`) reached original menu/bike/race
through seven normal inputs and one observed intro skip, then stopped making
logged presents. The process remained alive until its configured 432.813-second
guard. Exact-symbol diagnostic stacks place main in Havok's
`waitForStepWorldFinished`/`hkSemaphore::acquire` condition wait; renderer is
mostly waiting and no readback-fence wait appears in that sample. The late
GetDepth probe saw zero entries, not accepted live numeric pairs. This is the
condition family tracked by issue 71; its current producer, object and release
are not yet paired. One unmatched trial does not establish a causal regression
or fix. Last available FPS groups ended well before termination and are not a
final-minute benchmark. Sustained gameplay and the full native query are still
unaccepted; graphics defects remain.


## PCM cubic DSP prototype (#288)

The [typed PCM resampler](../src/motorstorm/pcm_cubic.h) accepts signed PCM16,
sample positions, phase advances and an output span. Its four-lane x86 kernel
uses truncate/flush arithmetic with the admitted fused operation boundaries;
it restores the caller's FP controls and flags. It contains no guest context,
registers, local store, channel operations or completion markers.

The [game adapter](../src/motorstorm/pcm_cubic_adapter.cpp) replaces 63 of the
64 original iterations (1,008 samples) and retains the final original iteration
to preserve scratch lanes, stack restoration and the genuine return. The
verified binding checks the original ELF/generated body and live code/table
bytes. Runtime admission additionally checks CPU/OS support, private LS,
registered image/first containing owner, IRQ/event/DMA state, observer and
interpreter exclusions, constants, bounds and aliases. Unsupported inputs run
the original operation once. Invalid mode or shadow mismatch aborts visibly.

Build with `--native-pcm-cubic`; run with `--native-pcm-cubic 0`, `shadow` or `1`.
Both build and runtime default to reference execution. The launcher rejects
active mode without a matching native-enabled executable identity. Reference,
shadow and native use the same binary; inherited PCM mode cannot select a run.

The independent Fraction oracle checks 22 authored cases across 16 caller FP
configurations, transactional rejection and an unfused-arithmetic mutant.
Private original-loop comparisons also exercise actual scalar/vector generated
code, the interpreter, and the production reference/shadow/native adapter.
Those authored inputs establish bounded outputs/state/FP agreement, not complete
IRQ/DMA/external-state equivalence. The checked optimized candidate (EXE
`716ede82e23639a298d0870aff73ccc2af8cb8bec9d9b588790ee1878d8945df`)
subsequently reached normal PLAY, original menus/bike and actual race HUD and
opponents in both modes. Shadow run `20261105T174019.629793Z` reported at least
282,624 comparisons; native run `20261105T175614.187163Z` reported 647,168
completions. Both retained 1,016 early reference fallbacks, with no reported
DSP error, and ended at their configured post-target guard without a resource
breach. Existing shadow rectangles and shading defects remain.

All 32 captured real entry/exit pairs agree with original vector-native,
typed-native and canonical interpreter execution. Native comparisons cover the
whole context and LS after normalizing its backing pointer; interpreter
comparisons cover architectural state rather than host accounting fields.
Unknown captured host FP state and atomic external-state equivalence remain
outside that replay proof.

In a separate unsuspended CPU replay executable, five alternating windows per
side used one captured input, 50,000 operations, 32 warmups and consistent owned
thread affinity. Reference median was 133.501 microseconds (132.223–135.296);
native was 22.381 (21.890–23.229), a 5.965 median ratio. Both include the same
268,960-byte context restore, actual adapter and real return, with output checks
after every window and SIMD admission for reference. Concurrent host work was
uncontrolled. This establishes a bounded operation improvement; matched
end-to-end measurements remain pending. The native run's final 60 intact API
Present groups contained 189 presents over reconstructed 60.173134 seconds
(about 3.14/s), not scanout, a controlled game speedup or stable 30 FPS. Renderer
CPU work and remaining interpreted jobs still need work.
This follows the pinned Mac port's measured audio specialization and retained
reference/guarded arithmetic practice, without importing its title ABI.

## Particle threshold scan (#204, acceptance pending)

The guarded threshold operation under [#155](https://github.com/robbe1912/motorstorm-mv-recomp/issues/155)
is the particle module's threshold scan, tracked in [#204](https://github.com/robbe1912/motorstorm-mv-recomp/issues/204).
`threshold_scan.cpp` operates on typed float records and four thresholds. It reduces
complete records once, handles partial cyclic views, and retains an already-set
failure flag. The game adapter marshals the ABI and preserves every scratch lane;
the core contains no guest registers, opcodes, dispatch or scheduler operations.
The verified span is LS `0x12338..0x12400`: r6/r84 supply aligned begin/end,
r10's preferred offset is 44, r11 supplies four thresholds and r8 holds the flags.
Each back edge scans eight components in 50 original instructions. The adapter
materializes all lanes of r2/r4/r5/r6/r7/r8/r9/r15 and the last policy PC; it writes
no LS memory. Other offsets, wrapping extents and oversized input remain original.

The build option `--native-particle-thresholds` is off by default. In the supported
runner, select `--native-particle-thresholds 0|shadow|1`: `0` retains interpretation,
`shadow` compares complete cloned contexts and executes the original, and `1`
selects the validated operation. The runner overrides inherited
`MS_NATIVE_PARTICLE_THRESHOLDS`, records the choice, and requires matching build
capability and executable identity for either nonzero mode. Direct executable
launches also accept `reference` and `native` through that environment variable.
Invalid mode values and parity failures abort
visibly. Unsupported numeric ranges, extents, code identities, IRQ/DMA ownership,
resident boundaries or instruction budgets retain original execution. Reference
interpretation policy remains required. The generic fork-native-leaf seam is reused;
this change adds no toolkit title exception or scheduler tuning.
Enabled interrupts are admitted only for synchronous list-stall notification, with
no parked list; the exact span has no channel operations that could raise it.
Other unmasked sources retain instruction-level execution even when not yet pending.
Expected unsupported inputs use the typed core's `noexcept` optional-result API;
the adapter declines visibly without allocating or unwinding a C++ exception. The
throwing API remains available for callers that treat invalid inputs as errors.

`native_particle_binding.py` checks the complete original ELF and exact code span
before generating an ignored guard. It preserves occupied/modified outputs and
publishes a complete staged directory. Identical verified output may be reused.
No original program bytes belong in the public repository.

Offline Windows evidence uses the checked consumer's hash-pinned interpreter and
the original span: both saved live states match all 268,960 context bytes, with
750/250 original instructions respectively. The production adapter, actual registered
runtime dispatch and generated exact-code guard also match reference/native/shadow
full-context SHA-256 results across 2,804 cases per mode. These cover 2,048 varied
inputs in four FP rounding modes, five internal/continuation stops and 751 partial,
exact and extra instruction budgets; guarded declines preserve state. Only the LS
self-pointer is normalized. Shadow logs prove 2,048 comparisons by that checkpoint.
The typed scalar-oracle check covers 8,192 additional randomized cases and rejects
four unsafe mutants; binding fixtures exercise identity and staged-failure cleanup.
Seventeen ABI declines and six compiled adapter mutants additionally exercise code
identity, nonpreferred lanes, terminal policy PC, exact cost, interpretation policy
and asynchronous interrupt admission. Compilation failures do not count as mutant
rejection.
The complete private packet is under `temp/issue204-particle-threshold` in the native
checkout. It does not establish exclusive frame cost or an FPS improvement.

Five alternating reference/native benchmark pairs pinned their own benchmark thread
to logical CPU 0, with 512 warmups and 8,192 measured operations per captured state.
The timed work includes the common 268,960-byte context restore, actual API/adapter,
completion/count/FP checks and aggregate diagnostics. Nothing is subtracted. For the
750-instruction state, median time was 22.924 → 4.925 microseconds (reference range
22.588–23.224; native 4.718–5.220). For 250 instructions it was 11.128 → 5.002
microseconds (10.725–11.629; 4.811–5.162). These are warm captured-span CPU measurements;
the operation's critical-path fraction and game frame-time effect remain unproved.

Native run `20261023T072658.709962Z` used the checked DX12 executable
`8d06e84ac316c2aa9ded791511cea58cc2685dcc64ca5de9c58d88ae5e82eb4f`, built from
`d89a483` before the exception-free decline follow-up. Original menu assets and
the normal PLAY route into a live race were internally observed. The last aggregate
checkpoint recorded 1,803,264 completed native scans and 1,352,448,000 original
instruction equivalents; it also retained 1,705,901 original fallbacks. Those
equivalents are not executed host CPU instructions, and the unlogged tail is excluded.

The copied CPU collector failed to import `native_pad` because its root remained
one directory too shallow. The controller did not fail promptly and continued to
its bounded owned stop after 558.89 seconds. No planned named CPU or suspending
context window was produced. Preserved independent thread-timeline/GPU data instead
provides 27 snapshots over 27.951 seconds after the observed HUD gate: median 3D
engine utilization 11.543%, zero read-transfer-byte increase, and anonymous thread
CPU deltas. These do not identify a critical dependency or prove preloading.
All 60,517 completed wait records parsed; the failed collector is not reconstructed.
The last 100 complete presentation intervals had median 319.8475 ms and range
280.684–527.356 ms, with a new flip on each. One final partial CSV row is explicitly
excluded. This uncontrolled cadence is far from sustained 30 FPS and is not a
before/after result. The under-vehicle boxes in #137 and performance acceptance in
#27 remain unresolved. Selected original frames, logs, failed collector source,
recovery script and hashes are preserved outside latest-five run rotation.

[Issue 177](https://github.com/robbe1912/motorstorm-mv-recomp/issues/177) owns native scene-hierarchy integration. [Issue 27](https://github.com/robbe1912/motorstorm-mv-recomp/issues/27) owns sustained 30 FPS acceptance. The public kernel, scene adapter and verified build binding are implemented and have run through observed normal PLAY.

## World transforms

[`world_transforms.h`](../src/motorstorm/world_transforms.h) defines caller-owned host matrices, parent indices, root indices and dirty flags. [`world_transforms.cpp`](../src/motorstorm/world_transforms.cpp) evaluates the operation directly on x86, without guest registers, local-store access or instruction dispatch. Parents precede children. A root's translation is restored after the relative hierarchy composition. CPU-only translation scratch is outside this interface.

Compile this operation separately with AVX2/FMA and strict floating-point behavior. Its paired fused products use toward-zero rounding and flush subnormal results. The complete caller MXCSR is restored on normal and exceptional exits. Invalid parents, non-finite inputs and overflow throw. A stale root index is corrected in the pending host buffer only. Callers must discard pending outputs on failure. A production adapter must check host instruction support before entering this compiled operation.

Run `python scripts/check_native_world_transforms.py` on an x86-64 AVX2/FMA host with a C++ compiler. Windows accepts `MV_CLANG`; other hosts accept `CXX`. The authored fixture checks independent rounding, fusion, rotation, translation, roots, dirty flags, rejected inputs and caller FP state. A deliberately wrong-rounding implementation must fail the independent product oracle. Build products remain under ignored `build/self-tests/`.

Run `python scripts/check_native_world_properties.py` for the separate
[independent forest properties](NATIVE_WORLD_PROPERTIES.md): 512 fixed-seed forests,
alternate valid orderings, an exact integer point oracle, dirty/no-op/input/FP-state
checks, minimized reproducers and two implementation mutants. This finite-domain
gate complements the dedicated rounding/fusion tests; it does not establish SPU
equivalence, runtime integration or a measured speedup.

## Visibility plane prototype

[Issue 194](https://github.com/robbe1912/motorstorm-mv-recomp/issues/194) records the visibility replacement. [`visibility_planes.h`](../src/motorstorm/visibility_planes.h) exposes ordinary box centers, axis directions/extents, planes and eight corners. [`visibility_planes.cpp`](../src/motorstorm/visibility_planes.cpp) constructs ordered corners, then finds the first plane with any corner below the threshold. This tests full containment; it does not prove that every corner is outside. Axis scaling and grouped additions stay separate. Plane evaluation uses a separate x product, fused y/z terms and final offset addition. Both operations use toward-zero/flush semantics, positive-zero corner coordinates, finite/range rejection and exact caller MXCSR restoration. Finite admission tests the IEEE-754 encoding without floating arithmetic or a CRT classification call. Baseline CPU/OS admission is required before entering the separately compiled AVX2/FMA code.

`python scripts/check_native_visibility_planes.py` builds the feature gate and fixture without AVX2 and only the operation with AVX2/FMA. Authored analytic/integer cases, all corner lanes, plane order, boundary equality, signed zero, subnormal, rounding, fusion, range, immutable-input and FP-state checks accompany independent faulty variants. GCC requires a vector dependency before observing arithmetic status; removing it must reproduce the Linux range-check failure. Missing positive-zero normalization also reproduces a bit mismatch against actual original arithmetic.

[`visibility_adapter.cpp`](../src/motorstorm/visibility_adapter.cpp) now targets the complete box/plane entry at `0x83A0`. Its opt-in SPU binding defaults to reference mode (`MS_NATIVE_VISIBILITY=0`). `shadow` compares complete cloned operations; `1` computes typed corners and the plane prefix, materializes all coefficient/cursor/index lanes, then executes one retained decisive original iteration. This preserves the complete scratch ABI instead of assuming caller scratch is dead. Admission checks private inline LS, CPU/OS support, code/data identity, aligned bounded matrix/plane spans, no pending masked event/stalled DMA and inactive diagnostics. It rechecks admission, all link/argument lanes, matrix and plane bytes before changing guest state. Unsupported inputs visibly execute the whole original once. Shadow comparisons normalize only the clone LS backing pointer and preserve the queued normal return; neither clone dispatches the caller or an interrupt. Errors and mismatches are fatal and visible.

Integer bounds on plane components and constructed corners keep skipped nonpreferred dot intermediates below exponent-255 values. Retained comparisons can otherwise raise a host invalid flag even when the preferred boolean agrees. No FP status is synthesized. `python scripts/check_native_visibility_adapter.py` verifies full state, reference/shadow/native paths, exact once-only fallback, changed arguments/matrix/planes, ownership, pending events/DMA and instrumentation against an independently authored ABI model. Preferred-only advancement, wrong coefficient W, early guest writes and omitted numeric admission are rejected; shadow mismatch remains fatal. These fixtures contain no original program payload.

Private verification establishes a closed 596-byte/149-instruction original leaf with two return sites and no stores, channels or calls, plus its permutation-table dependency. Original ELF bytes match all 28 hashed historical contexts. The actual guarded adapter passes 6,240 cases in each of reference, shadow and native modes: 6,144 authored cases and 96 reconstructed historical entries, covering three actual value-helper scopes, four caller rounding modes, both host-depth return forms and arbitrary opaque register lanes. It checks the entire context, queued exit, immutable LS and caller FP state; native cases execute exactly one retained iteration with zero full-original fallbacks. These are reconstructed isolated entries, not resumed snapshots or current game invocation evidence.

The earlier loop-only bridge regressed short suffixes, so it was not adopted. The complete-entry comparison instead includes box setup, admission, input snapshots and ABI marshalling. Eight reconstructed historical entries each have five alternating trials per side with 100,000 queries per trial, checked O2/strict FP, actual fast-helper scope 2 and no attached profiler. Every output/checksum, final context, immutable input and caller FP check passes; native fallbacks are zero. In the one-plane case, median thread cycles/query are 4,374 original (range 4,279Ã¢â‚¬â€œ4,684) and 3,627 native (3,537Ã¢â‚¬â€œ4,004). Across all eight entries, native/original median cycle ratios are 0.229Ã¢â‚¬â€œ0.829. The equal register/PC reset cost is included. Raw QPC/cycle data, per-input medians/ranges, executable/source hashes and separate diagnostic profiles remain private under `temp/issue194-native-visibility` (`whole-benchmark-v2-analysis.json`, `whole-benchmark-v2.csv`, `whole-profiles-v2`).

Separate suspended main-thread profiles identify retained arithmetic helpers as the remaining operation cost; they are not benchmark samples or exclusive game CPU attribution. The initial profile also exposed a CRT finite-classification call, which the integer admission check removes. The measurements do not establish the current invocation distribution, critical producer share or game FPS. Fresh current-game shadow validation before native execution, original-menu/normal-PLAY observation and matched end-to-end performance remain required. PM interpretation is retained, Vulkan/retail mstream remain parked and stable 30 FPS is unachieved.

The first bound checked-DX12 run (`20261022T032522.748487Z`, EXE SHA256 `0070eaaf271fe11b5f649e164c270d33919776fb2ebdb7ff57fc5148255c686c`, PDB `b21d20e77bf1f3d4da1d8925eadfa27f4314ca35e321d008399510f4f5920fdb`) retained PM interpretation and D3D12 validation. Original main-menu frame 11 and normal-PLAY race frame 81 were inspected; the owned muted process stopped explicitly at 315.765 seconds. It recorded **zero visibility invocations**, so this does not pass current shadow or native acceptance: the forced interpreter executes the staged PVS image without reaching the compiled wrapper. The next dependency is a generic, guarded native-leaf dispatch seam in the fork, preserving interpretation for other work. No broad compiled handoff or forced-success switch was enabled. A 44.267-second unsuspended window, all 24,077 validated wait records (including 18 following other diagnostic prefixes), errors and 42 selected evidence files are protected outside run retention under native `temp/issue194-native-visibility-attempt2/shadow-analysis`; no fatal/error or visibility mismatch was logged. Sixteen visible hierarchy-original fallbacks remain. These observations establish the missing dispatch connection, not an FPS gain.

The interpreter connection uses an explicit startup leaf registration. Rejected inputs continue through interpretation; reference mode never accepts a plan. Accepted plans report `84 * tested + (rejected ? 62 : 63)` decoded instructions, the actual return PC and the actual final instruction address. Shadow mode compares a decoded reference against the typed operation and retained terminal iteration, then executes the decoded operation on the live context. Native mode commits the typed operation and terminal iteration. Nested references restore caller TLS reports and dispatch ownership. Policy walk-in bookkeeping retains the final fetched PC; resident boundaries inside the leaf decline admission.

The actual private interpreter passes 6,240 reconstructed cases per mode with complete context, immutable LS, caller FP/TLS, continuation and independently decoded instruction counts checked. The authored public seam additionally rejects incorrect instruction counts and omitted policy bookkeeping. Two connected shadow runs reached at least 51,200 and 344,064 leaf completions, respectively, then failed a complete-state comparison at `event_status`. Both runs are rejected; original errors, identities and exact built sources are preserved outside run retention. A shared snapshot alone was insufficient: optimized Clang output forwarded the candidate copy back to the concurrently updated live context. A compiler fence now materializes the saved snapshot before cloning it. The checker removes its observation hook, inspects optimized LLVM copies, and rejects a missing-fence variant that reproduces live-source forwarding; the deterministic event-arrival test also remains. Live events are preserved and every field stays compared. Current shadow and enabled execution are observed below; stable 30 FPS remains unverified.


The fixed checked Windows DX12 build (EXE SHA-256 `6ab397e39b7658ab268405d5c4c600ae5fac3179fca7a347f11a1a4f30899efb`, PDB `07c98499886802f504d3cfc190ac40c489c4410fc31a29bbbe43c63e894d6280`) completed fresh muted runs with PM interpretation, assertions and D3D12 validation retained. Shadow run `20261022T215708.724455Z` reached a printed checkpoint of 7,103,488 completed leaves and 7,103,489 comparisons, with 719 retained-interpreter fallbacks and no mismatch/fatal/error diagnostic. Enabled run `20261022T220721.006516Z` reached 10,044,416 completed leaves, zero shadow comparisons and 1,236 retained-interpreter fallbacks, also without those errors. These are checkpoints, excluding unprinted tails; shadow comparisons can exceed completions when later admission declines. Original main-menu artwork/PLAY and live race HUD, rider and opponents were visually inspected in both runs. Existing screen-gated PAD_FILE replay entered the race normally; no desktop control or driving input was used. Explicit owned stops ended the runs at 556.079 and 411.610 seconds (return 1/guard), respectively.

Unsuspended CPU/GPU windows cover 44.327 seconds of shadow and 44.285 seconds of enabled execution. Enabled common-thread CPU leaders include `spu_async` at 39.703 CPU seconds (0.897 core), a persistent kernel at 26.484 (0.598 core), and renderer at 22.953 (0.518 core); transient thread lifetimes are omitted. Its 30 GPU 3D samples have median 8.698%/maximum 19.351%, process resource samples median 5.233 logical CPUs, and read-transfer delta 270,336 bytes (including cached/non-disk I/O). Eleven visible hierarchy-original fallbacks remain. Shadow deliberately adds expensive checking and is not a performance baseline. Selected evidence is SHA-verified outside latest-five rotation: 42 files/64,204,520 bytes for shadow and 42/65,955,492 for enabled execution under private `temp/issue196-visibility-interpreter-barrier/analysis-<run>/`. These observations prove registered native work in the race, not controlled game FPS, an end-to-end speedup, driving/audio/save correctness or stable 30 FPS.


The connected actual-interpreter operation was subsequently measured in five alternating process trials per side, eight reconstructed entries and 100,000 queries per entry/trial (80 records). Complete state, LS, caller FP, checksums, real instruction counts, clocks and native completion accounting passed, with no native fallback. Native/reference median cycle ratios range from 0.899 to 1.049; several ranges overlap, so this does not establish a general speedup. Unlike the earlier arithmetic-only measurements, these trials include the real interpreter API and equal metadata reset overhead. Separate 10-second profiles attribute 94.87% of native flat weight and 72.90% of reference weight to CRT environment-table searches. These are synthetic-operation samples, not game CPU percentages. Repeated diagnostic-option lookups mask the math savings; [issue 201](https://github.com/robbe1912/motorstorm-mv-recomp/issues/201) owns the fork-first hot-path correction and repeat measurement. Raw trials, validated accounting and separate profile archives are retained privately under `temp/issue194-native-visibility/interpreter-operation-*`. Native integration remains opt-in; stable 30 FPS is unachieved.


The issue-201 startup-option fix was then measured separately with the same actual-interpreter workload, tuning, assertions, eight inputs and five alternating 100,000-query trials per side. All 80 records passed work/output/count/clock validation and zero-fallback native accounting. Native/reference median cycle ratios were 0.124, 0.165, 0.124, 0.081, 0.119, 0.246, 0.162 and 0.161. Original medians ranged 14,648–45,888 cycles/query; native medians 3,603–3,722. These compare the final interpreter and native modes, not isolated cache-only effects across different runs. Separate steady profiles contain no sampled `getenv` weight in either mode: decoded dispatch dominates the reference, while arithmetic and the retained terminal iteration dominate native execution. Full per-trial ranges, clocks, outputs, binary/command hashes and profile archives remain under private `interpreter-operation-cached-*` artifacts. The current interpreter still passes 6,240 complete-state cases per mode; new counter tests prove policy-option presence is captured once. The final checked build (EXE `125ad91588215c7e4ba8b68ff3d23763209b0a4c3a5031e4c3e7927f81e532d6`, PDB `092c68b756aadc2c14dd287174eee0bca5cdba2fd59f9170c8008a0c9bf703b6`) completed a clean shadow run `20261022T224319.147606Z`: 8,728,576 printed completions/comparisons, 942 real interpreter fallbacks and 15 visible hierarchy-original fallbacks. Original menu/PLAY frame 11 and live race HUD/rider/opponents frame 98 (1:58.30) were visually inspected; explicit owned stop at 497.922 seconds, no mismatch/fatal/error diagnostic. The 44.475-second unsuspended window and selected raw evidence are protected outside rotation. Enabled run `20261022T225307.450210Z` then completed through normal PLAY with 22,210,560 printed native completions, zero shadow comparisons, 2,786 retained-interpreter fallbacks and 15 visible hierarchy-original fallbacks. Original live HUD/rider/opponents frame 112 (1:38.55) was visually inspected; explicit owned stop at 391.594 seconds, no mismatch/fatal/error diagnostic. The 44.439-second unsuspended window recorded async-worker CPU 39.125 seconds, renderer 27.906 seconds, GPU 3D median 17.380%/maximum 25.914% and process read-transfer 270,336 bytes (not exclusively disk). Main vehicle-wait overlap was 14.235 seconds and visibility-wait overlap 4.702 seconds; latency is not exclusive producer CPU cost. Selected evidence is SHA-protected outside rotation. A separate 30-second PresentMon trace captured 57 records for the same owned PID/swapchain: presentation interval median 479.380 ms/maximum 814.772 ms, display-change median 479.172 ms/maximum 756.930 ms, GPU-busy median 99.032 ms. All recorded display intervals exceed 33.333 ms; stable 30 FPS is contradicted. Presentation metrics do not prove new simulation/image FPS or a controlled before/after gain. The CLI privilege warning concerned querying other-account/short-lived processes; this live owned PID was identified and recorded, with no lost-event/error diagnostic. After both ETW and CPU/GPU windows ended, separate 10-second main/all-thread diagnostic profiles retained archive/PDB identity checks. Full IP accounting has no sampled getenv weight; decoded dispatch/SIMD remain present, while main wait-inclusive samples spend 61.81% inside the marker wait. These suspending samples include idle/waiting threads and are not exclusive CPU percentages. Current vehicle-wait evidence guides further producer binding under issue 155; the full native rewrite and stable-30 goal remain open.

## Restoring the loaded-address visibility binding

[Issue 294](https://github.com/robbe1912/motorstorm-mv-recomp/issues/294) restores the existing typed operation after SPU load-address discovery changed the generated setup partition. The original code/data are unchanged. The verified entry now includes the former setup fragments and queues only the current setup/terminal blocks; removed generated symbols are no longer linked. The bounded explicit continuation whitelist, complete-state shadow, instruction bookkeeping and original fallback remain enforced. The actual previous binding rejects the new body identity before any build or launch.

The current emitted five-block reference and production interpreter pass 6,240 reconstructed complete-state cases per reference/shadow/native mode, including immutable LS, queued return, instruction counts and caller FP/TLS. These reconstructed inputs do not prove an atomic live job or external DMA/IRQ behavior. Existing independent math, adapter and binding controls also pass. The diagnostic shadow candidate reached original menus, loaded bike/rider and an actual race through normal PLAY, with over eight million comparisons and no reported comparison mismatch; graphics defects remained. Captured wrapper exits at 8448 are intermediate setup fragments, not complete operations. Replay of 32 live entry inputs now checks six paths per input: reference/shadow partial entries, complete original/native/shadow exits, and the production interpreter's architecture. Full native contexts/LS and interpreter results agree. Unknown captured host FP state and atomic external activity remain outside this proof.

That replay exposed an unnecessary live scratch write before the original setup in compiled shadow mode. Shadow now leaves the complete incoming live context unchanged; an authored direct-entry assertion rejects the actual previous production source and a matching write mutant. Existing full-state, fallback and observer controls remain.

The corrected enabled candidate (EXE `42d42baf79f41e52569195abf453e57009f8605c26d29d113a8b11b9ee11b735`) reached the original main menu, MOHAWK bike/rider and actual race through seven normal gated inputs and one observed Sony skip. Internal completed frames 11/18/31 were inspected; the race HUD showed 00:16.26 with opponents. Its configured post-target stop occurred at 295.984 seconds without a resource breach. Native counters reached 14,218,240 completions, zero shadow comparisons and 576 original fallbacks; no visibility error was reported. Existing dark shadow rectangles and shading defects remain.

Separate unsuspended CPU replay used all 32 captured inputs, 64 warmups and 128,000 operations per window, five alternating windows per mode, with the owned benchmark thread pinned consistently. Actual compiled-reference and native paths both use SIMD admission, genuine bounded returns and positive work checks; every complete output context is compared. Operation QPC brackets include dispatch/count/FP checks but exclude the common full-context restore and output comparison. Median operation time was 2.680 microseconds (2.644–2.786) for compiled reference and 1.305 (1.293–1.363) for native. Outer wall and thread CPU, source/object/input hashes and full results remain under private `temp/issue294/visibility-live/benchmark`. Concurrent host activity was uncontrolled; these are warm operation timings, not whole-job or game speedups.

The enabled race diagnostic contained 230 successful API Presents over reconstructed 59.902778 seconds in its last 60 intact groups (about 3.84/s), with no suspended sampler. Unsuspended 60.07253-second thread accounting still identified substantial async SPU and renderer/FIFO CPU work. Matched end-to-end gain, scanout cadence, stable 30 FPS and graphics acceptance remain unproved; the full goal stays open.

The launcher selects `--native-visibility 0|shadow|1` explicitly, overriding inherited selection. Shadow/native require the matching flagged build and exact executable hash; reference remains the default. Build with `--native-visibility` to include the operation. The two handwritten visibility units retain scoped O2 under clang-cl checked builds, with strict arithmetic and assertions preserved. This restores the containment operation; full camera/PVS replacement remains separate under issue 282.

## Fast float forms in the visibility slice

[`visibility_batch.c`](../src/motorstorm/visibility_batch.c) is the native copy of the PVS job slice. It computed each product, sum and product sum with the scalar helpers `spu_sf_mul`, `spu_sf_add` and `spu_sf_madd`. In the dense dump of run `20261205T234332` these helpers were 47.7 % of the lane samples under the label `spu219_LS_21150` (outer function `spu_sf_sum`), and the six lanes were 70 to 82 % busy while the main thread waited for job markers (15.1 % of the main-thread time in the last 60 s). The slice is the largest lane cost at the start of a race.

The three wrappers `vis_mul`, `vis_add` and `vis_madd` now call the fast forms of the runtime first: `spu_sf_fast_binary` and `spu_sf_fast_fused` from [`spu_float_simd.h`](../vendor/ps3recomp/runtime/spu/spu_float_simd.h). The fast forms exist only inside a float scope, which `spu_run_with_halt` and `spu_drain_call` open around lifted job code. They compute with the host SIMD unit in SPU mode (truncation, flush, all exceptions masked) and return 1 only when all four lanes are exact. Otherwise the wrapper computes with the scalar helper, as before. Outside a scope the slice stays scalar. `vis_madd` takes the sign mask of the product (`0x80000000` or 0) and passes the same mask to both forms. The words read from local store are now read with `memcpy` and one byte swap.

`python scripts/check_native_visibility_batch.py` builds the slice with the count macros and compares three paths for each operation: the wrapper inside a float scope, the wrapper outside a scope and the scalar helper. It compares 36 boundary values (zero, denormals, the smallest and largest normal value, values next to 2^127, infinities, NaN and common sizes) in all triples with both product signs, then 2,000,000 random operand triples, then 400 random batches of the whole slice against the plain run. The check rejects five mutants: a declined result used, the product sign ignored, the word read without the byte swap, a declined fused result used, and a changed operand of a declined sum.

Measured result: none. No run yet.

## Build and scene bridge

`python scripts/project.py build --optimize --jobs 1` enables native hierarchy and job-wait bindings by default for the verified original debug-US ELF. Use `--native-visibility` to include the prototype SPU binding (`PORT_NATIVE_VISIBILITY=ON` in CMake); runtime `MS_NATIVE_VISIBILITY=0` remains reference by default. All three `--no-native-world-transforms --no-native-job-wait --no-native-visibility` retain an unbound reference build. Direct CMake configuration uses `PORT_NATIVE_WORLD_TRANSFORMS=ON`, `PORT_NATIVE_JOB_WAIT=ON` and `PORT_TARGET_ELF` pointing to the selected original ELF. This does not change the required PM interpretation for unreplaced work.

[`native_game_binding.py`](../scripts/native_game_binding.py) verifies the original ELF and recovered reference-body identities, copies the selected generated tree into the build directory, and renames only the copied reference definition. A generated forwarding entry preserves direct callers and the registration table; registry-only replacement would miss direct calls. The opt-in visibility binding selects only its verified SPU module. It embeds the original 596-byte leaf and 16-byte permutation table into an exact runtime matcher in the ignored copied TU; original bytes never enter public source. An authored C fixture verifies direct/table/reference calls, both guard windows, restoration when disabled, stale-copy rejection and faulty forwarding/guard controls. Direct SPU calls keep the caller block PC until the original leaf advances; the verified wrapper establishes entry, and the adapter snapshots/rechecks the PC rather than requiring the target address. Actual-AOT and authored full-state cases cover both caller PC 0x9650 and target PC 0x83A0. Other translation units retain their source paths and commands. Changed identities, stale copies and reparse points fail preparation. Original inputs remain read-only. The accepted identities are deliberately narrow; another target or changed generated reference needs verification before its binding is added.

[`scene_hierarchy.cpp`](../src/motorstorm/scene_hierarchy.cpp) converts active, dirty hierarchy inputs into pending host buffers. It checks list/object/layout/data ownership and buffer overlaps before committing world matrices and dirty flags. Inactive, clean and empty work avoids unnecessary matrix access. Topology-dirty or unsupported numeric inputs visibly execute the retained original operation before any native guest writes. The adapter does not change root indices, CPU-only translation scratch, job markers or the original implementation flag. This synchronous game operation replaces its original submission and wait for supported work.

Two states are supported and no longer fall back. The first is a result below the smallest normal number: an SPU gives +0 for it, and the native code with flush-to-zero and the sign of zero removed gives the same bits. Invalid results, division by zero and overflow still execute the original. The second is a root table that does not agree with the parents while the topology flag is clear, as after a part comes loose: the SPU job takes the root from the parents, so the native code does too, and the table in guest memory keeps its bytes.

`MS_NATIVE_HIERARCHY=shadow` runs the original operation each time and compares its world matrices and dirty flags with the native ones. The original results stay in use. A difference prints `[native-world] SHADOW difference=N` (the first 32, then each 256th), and each 4096 hierarchies print the totals. When another thread wrote a local matrix between the native read and the job, the hierarchy counts as `inputs_moved` and not as a difference. A fallback prints `[native-world] ORIGINAL fallback=N` with its reason, the first 16 times and then each 256th time.

The adapter moves each array between guest memory and host buffers as whole 4-byte words. The scalar form loads up to 8 words, swaps each word's bytes once, then stores the words in rising address order. The result is the same byte sequence as one `std::memcpy` call per word with a byte swap. The read of the five input arrays, the check that the guest inputs did not change, and the commit use the same word functions. On a host with AVX2 and FMA (`supports_native_world_transforms()`), a vector form swaps four words per instruction and leaves the last words to the scalar form. Other hosts use the scalar form. Source and destination are different memories (host buffer and guest VM), so they never overlap. `python scripts/check_native_scene.py` proves both forms with a fixture over 16400 cases (lengths 0 to 4096 in steps of 4, source and destination alignments 0 to 3): the copy equals the reference loop, and the compare reports equal words as equal and one changed word as different. The fixture places each buffer at the end of a mapped page and must reject seven broken forms: a missing byte swap, a wrong tail length and a read past the source in the scalar copy; a missing byte swap in the two vector copy steps; a blind compare in the scalar form and in the vector form. The budget report (`temp/framerate/out/budget_ride/report.md`, section 5.3) lists 1.33 ms of `memcpy` and 0.32 ms of adapter time per riding frame on the guest main thread. No frame time was measured for this change.

[`native_cpu.cpp`](../src/motorstorm/native_cpu.cpp) is compiled without AVX flags and checks AVX2/FMA, XSAVE/OSXSAVE and enabled XMM/YMM OS state before entering the separately compiled kernel. Unsupported hosts retain original execution. `MS_NATIVE_HIERARCHY=0` selects that reference path in a bound build; `1` enables native work, which is the bound default. `shadow` compares both. Native-operation counters and visible fallback records describe coverage; they are not FPS measurements.

Run `python scripts/check_native_game_binding.py` and `python scripts/check_native_scene.py` for authored binding/transaction tests. They verify unchanged originals and direct/table callers, stable repeated preparation, wrong identities and junction rejection, native commits, whole-list fallback without partial writes, CPU/OS capability requirements, context/FP preservation, reference mode and the byte-swapping copy. A bad-commit mutant must fail the independently expected world result.

## Cooperative job dependencies

[Issue 183](https://github.com/robbe1912/motorstorm-mv-recomp/issues/183) owns the native job-marker wait. [`job_wait.h`](../src/motorstorm/job_wait.h) describes a progress source with a claimed-job count and six active lanes. The operation resolves ownership on every poll, reads the claimed count before a full barrier, scans every lane, and returns only when their unsigned minimum reaches the marker. This ordering follows the original instructions; the old decompiler pseudocode placed the barrier differently.

[`job_wait_adapter.cpp`](../src/motorstorm/job_wait_adapter.cpp) reads real producer counters and preserves the actual AOT return register/condition state. It performs no guest writes before completion. Short waits poll briefly; blocked work then uses a per-thread high-resolution Windows timer or a host sleep on other platforms. Unsupported inputs or timer failures visibly execute the retained original operation. There is no fabricated completion or synthetic timeout. `MS_NATIVE_JOB_WAIT=0` selects the original operation in the bound binary; it does not disable native hierarchy work.

Set `MS_NATIVE_JOB_WAIT_PROFILE=1` to time native waits without suspending threads. It is off by default; disabled/reference calls read no profiling clock. Each `[NATIVE_JOB_WAIT_PROFILE] status=complete` record reports the host thread, original return address (`caller`), list object, returned owner, requested marker, completed minimum, poll/cooperation counts and integer `started`, `finished`, `frequency`, `ticks` clock fields. Windows uses raw QPC; other platforms use steady-clock nanoseconds. Clock failures, changed/zero frequency or backward readings emit `status=clock_error` without a duration; completed work is never rerun because a measurement failed. `original` and `reference` statuses identify unmeasured retained execution. Group only validated records with a common clock and explicit observation window. Wait latency includes cooperation and producer scheduling; it is not exclusive CPU time or displayed FPS. Log emission also perturbs execution. Verify caller edges against the selected original before naming a producer. [Issue 188](https://github.com/robbe1912/motorstorm-mv-recomp/issues/188) owns native validation of this diagnostic.

Run `python scripts/check_native_job_wait.py` for authored seven-counter/order/ownership/ABI/reference/error tests, exact caller/owner/timing records, disabled zero-clock behavior and clock failures. Independent premature-completion, barrier-order, missing-cooperation and wrong-duration mutants must fail. The binder regression also compiles independent native/reference callers for two TUs and verifies feature changes restore only known transformed copies, leaving originals and unrelated copy timestamps unchanged.

Issue188 validation used muted checked DX12 run `20261021T234921.786031Z`, EXE SHA256 `f4bdf24032480f987919be347cb65548f76d1ab181496f690340fe064f1b368d`, PDB `c1dfed0a0b0647cd50fbdd79354922116d5b3307b0bac2f1558cef5b70411487`, original ELF unchanged. Frame 10 shows original menu artwork and PLAY; normal replay reached the race, with original rider/opponents and advancing HUD inspected through frame 87. PM interpretation and D3D12 debug validation remained enabled. Explicit owned stop ended at 392.984 seconds (return 1); no matching fatal/error diagnostics or timing failures were logged. All 32,372 timing records passed integer clock/completion/nonoverlap checks. The last printed wait checkpoint has 32,256 completions and zero fallbacks; 12 visible hierarchy numeric fallbacks remain. Selected images/manifests, raw logs, CPU/GPU/resources and identity hashes are protected outside run retention.

The unsuspended 44.1999881-second QPC window binds visibility return `0x87D2D4` to list `0x40044410`/owner `0x40044480`, and vehicle return `0x8AC670` to list `0x4004C510`/owner `0x4004C580`. Original ELF call and four-instruction thunk bytes verify these LR edges without guessing from policy job indices. Their main-thread wait overlaps are 13.0481722 and 12.4064146 seconds respectively. Visibility has 2,170 fully contained calls plus one crossing the window; vehicle has 251 contained calls. Nearest-rank contained-call p95 latencies are 14.2028 ms and 183.4521 ms; respective maxima are 250.4213 ms and 264.9964 ms. These are dependency latencies, not exclusive producer CPU costs or frame intervals.

Main TID 25596 used 4.3125 CPU seconds in that window; async SPU used 36.828125, persistent SPURS kernels 22.390625 and 14.890625, and renderer 22.171875. Common-thread deltas omit 53 transient threads. Separate process resource samples have median 4.5405 logical CPUs and 262,144 additional read-transfer bytes, including cached/non-disk I/O. Thirty valid GPU 3D samples have median 6.3836%, maximum 13.5040%. This capture ranks both dependency queues for the next native producer investigation in [issue155](https://github.com/robbe1912/motorstorm-mv-recomp/issues/155); logging/capture overhead and absent exclusive producer attribution prevent a causal speedup or stable30 claim. Vulkan and retail mstream remain parked.

Private verification checked all 21 original instructions against the selected ELF and compared full contexts with the actual AOT routine across 512 authored progress streams and 65,096 polls. In five alternating trials per side with the same 30 ms producer schedule, median waiter cycles were 115,690,120 for the AOT routine and 953,490 for the native waiter. Wall completion medians were 31.3174 ms and 30.9497 ms respectively; ranges were 30.6627Ã¢â‚¬â€œ36.0117 ms and 30.8096Ã¢â‚¬â€œ31.3532 ms. This measures waiting-thread cost with shipping timer code, not producer acceleration or game FPS. Windows thread-time measurements were too coarse to resolve the native waiter CPU cost.

The public binding ran through screen-gated normal PLAY in muted DX12 run `20261021T183245.535196Z`, EXE SHA256 `4a3ce69d189dad9b5b53e3cf3e67ab3fa30f71fdc6231dbb65dc067a0bc82c04`, PDB `4f8487f84488f4592e56d0c1510ec67364f9023d66e649a0b5791fb39b6f9554`. Internal frame 11 shows the original menu artwork and PLAY; inspected frames 60 and 76 show rider, opponents, terrain and advancing race HUD. No desktop control or driving input was used. PM interpretation, checked O2/Ob2 compilation and D3D12 validation remained enabled. The owned controller stopped at 301.641 seconds through its explicit marker; return 1 records that stop. Logs contain no fatal/error records. The last printed job checkpoint records 22,784 completions, 507,032 polls, 137,624 cooperations and zero fallbacks. Native hierarchy work records 15,616 completions and 12 visible numeric-range fallbacks to original work. These cumulative checkpoints exclude unprinted tails.

A 44.302-second unsuspended CPU window precedes both ten-second matched-PDB stack captures. The main TID accumulated 4.891 CPU seconds (0.110 logical CPUs); the async SPU worker accumulated 38.078 (0.860), two persistent SPURS kernels 23.063 and 14.578, and the renderer 24.234. Common-thread deltas omit short-lived policy threads; process utilization has a separate median of 4.732 logical CPUs. Thirty GPU 3D samples have median utilization 16.222%, maximum 26.269%. Process read transfers increased only 262,144 bytes in the selected resource window; those bytes include cached/non-disk I/O. This does not support sustained disk loading as the dominant race bottleneck.

The later suspending main-thread profile includes the native dependency wait in 64.19% of wall-stack weight, with vehicle and visibility callers still waiting for original producers. All-thread samples include interpreter/decode/SIMD work. These are diagnostic stack weights, not exclusive CPU costs. The CPU window contains 72 complete, per-client nonoverlapping readback requests totaling 6.225 seconds of request latency: 4.569 queue and 1.596 prior-GPU-fence seconds. The late API interval median is 633.030 ms, including the profiler period; it is not displayed/simulation FPS or a controlled comparison. Stable 30 FPS remains unachieved. Selected captures, raw counters, profiles, source/build identities and SHA256 manifests remain private outside latest-five retention. Continue producer attribution under [issue 155](https://github.com/robbe1912/motorstorm-mv-recomp/issues/155).

## Runtime evidence and remaining coverage

The private original-work shadow run `20261021T155524.955563Z` compared 3,744 hierarchy snapshots / 18,896 nodes from 936 objects. World bits, roots, scratch, flags, inputs and layouts matched exactly, without tolerances. It covered 900 dirty snapshots and no topology-dirty snapshots. The public kernel independently replayed the same inputs against original job outputs with zero differences.

An opt-in private adapter then ran the public kernel through normal PLAY in native DX12 run `20261021T162204.182417Z`, executable SHA256 `f2291c150bc49e73d9177677995805db8efed5ba406ca9a37c3bdb9b47aba26b`. Original menu assets and the racing HUD were internally observed. The last cumulative checkpoint recorded 20,224 native operations and 2,699,314 nodes, with 16 visible numeric-range fallbacks to unchanged original work. This does not establish topology-dirty gameplay parity or complete interpreter removal. The adapter computes and validates pending outputs before guest writes; it does not change job markers or the game's implementation flag.

This diagnostic is not a controlled speed comparison. Its late Present API interval median was 553.151 ms; that is not displayed or simulation FPS. Stable 30 FPS remains unachieved. Raw inputs, outputs, captures, original code and provenance manifests stay private outside disposable run retention. The next integration must retain the original path for uncovered inputs, preserve observable diagnostics, and identify the remaining critical wait using matched native symbols.

The public binding was then validated in run `20261021T170403.252995Z`, executable SHA256 `e0a6fd2ca779b07fa886a87c7a0d883e5034d3c540daff5582b297cfc23916aa`. The build compiled one copied PPU TU and three handwritten sources; original configuration and protected binaries were restored. Original menu assets and a live bike/opponents/terrain/HUD were observed. The last checkpoint recorded 19,968 native operations, 2,653,364 nodes and 12 visible numeric fallbacks. The controller stopped its owned process explicitly after 424.328 seconds; return code 1 is that diagnostic stop.

Matched-PDB main/all-thread sampling succeeded for ten seconds each. The main capture contained vehicle-completion and PVS-visibility marker waits, CPU-surface readback waits and flip waits. Its marker stacks did not contain the former XForm submission caller. Sampling includes waits and perturbs execution; this is a lead for issue 155, not exclusive frame-time attribution or a controlled speedup. The late Present API interval median remained 576.480 ms, with 43 single-flip and two double-flip rows in that window. Sustained 30 FPS and topology-dirty gameplay parity remain unproven.


## Particle-box collision batch (#337)

The current measured upstream particle cost is tracked in
[#337](https://github.com/robbe1912/motorstorm-mv-recomp/issues/337), following
[#331](https://github.com/robbe1912/motorstorm-mv-recomp/issues/331) and the
threshold activation. [The standalone core](../src/motorstorm/particle_box_collision.c)
accepts immutable typed positions, motion, enable flags, prepared box columns,
extents, step and contact metadata. It returns per-index hits and contact
payloads for at most 256 records. It owns no guest memory, scheduler or renderer.
Unsupported inputs/aliases decline without modifying output; its FP scope is
restored. The arithmetic retains the original estimates, fused order, slab
predicates and payload formula rather than substituting ideal ray-hit math.

[The adapter](../src/motorstorm/particle_box_collision_adapter.cpp) recognizes
the original debug-US module through the build-time code and data identity
that `scripts/native_game_binding.py` binds at build time. The binding renames
the lifted loop function `0xA87C` to `game_original_particle_collision_loop`
and defines its symbol as a wrapper of the adapter entry. The entry acts at
the first entry of the loop (r85 is 0). It validates the first iteration,
owned LS, original saved caller, independent input/output/stack extents
and counts/capacity. The native kernel runs the complete nonempty record
loop, then the lifted epilogue returns to the caller. Output visits records
backwards, appends only within capacity, and preserves optional
swap-with-last removal and the temporary payload even when full. The caller
consumes no volatile register result; the original saved-register
restoration remains intact. Original DMA and real queue completion are
retained. Mode 0, a loop re-entry, an active interrupt frame, a pending DMA
or event, active instrumentation, an unsupported batch or a different code
and data identity calls the renamed lifted function.

Build `--native-particle-collisions`, then run with
`--native-particle-collisions 0|shadow|1`. Defaults remain reference; inherited
environment choices are overridden and selected executable identity is checked.
Shadow runs the lifted original and the kernel on two copies of the caller,
compares the whole local store, r0, r1, r80 to r127 and the stop PC, and
keeps the original result. A difference aborts the process. The authored
standalone/adapter fixtures run with
`python scripts/check_native_particle_collision.py`;
`python scripts/check_particle_bound_entries.py` runs the real adapter entry
against the lifted unit of the generated tree on constructed batches over
the dumped jobs of `temp/jobdump/particles213`. The dumps are private. The [measurement record](research/NATIVE_JOB_TIMELINE.md#standalone-particle-box-collision-batch)
separates stage evidence from the still-open 33 ms gameplay goal.

`python scripts/check_particle_batches.py`.

## Particle random generator (SPU image 213)

The particle job of SPU image 213 (`jobmod_556b30b5e654_e12e20`) takes its
random numbers from a table generator at local store `0x170D0` to `0x17258`:
a linear step on four lanes, a table of 32 numbers and an index.
[The kernel](../src/motorstorm/particle_random.c) computes one call of the
generator in native C. The registers r2 to r11, the seed at `0x174A0` and the
state at `0x17DD0` to `0x17E70` equal the values that the original
instructions leave. The binding (`scripts/native_game_binding.py`) renames
the lifted functions `0x170D0` (run) and `0x17248` (init) to
`game_original_particle_random_run` and `game_original_particle_random_init`
and defines their symbols as wrappers of the two entries of
[the adapter](../src/motorstorm/particle_random_adapter.cpp).
`MS_NATIVE_PARTICLE_RANDOM` selects the mode: unset or `0` keeps the lifted
code, `shadow` runs the lifted original and the kernel on two copies of the
caller and compares the whole local store and all registers, `1` uses the
native result. Mode 0, a local store that the job does not own, an active
interrupt frame, a pending DMA or event, active instrumentation or a
different code identity calls the renamed lifted function. A difference
writes `NATIVE_PARTICLE_RANDOM_SHADOW_MISMATCH` and aborts the process. An
invalid mode writes `NATIVE_PARTICLE_ERROR` and aborts the process.
`python scripts/check_particle_random.py` replays 8 dumped jobs of a race:
3,252 native calls equal the lifted code and 7 mutants are rejected.
`python scripts/check_particle_bound_entries.py` runs the two real adapter
entries against the lifted unit of the generated tree on 6,498 recorded calls
of 5 dumped jobs. The dumps are private, so the checks read them from
`temp/jobdump/particles213`. Measured gain in the game: open until a game
runs with the binding.

## PPU fast memory step 3: alias window and gate

The lifted code reads guest memory through the accessors of
`vendor/ps3recomp/include/ps3emu/ppu_fastmem.h`. Before this step each read
was a call of an out-of-line copy of the accessor. The read accessors held
the address of a label and a thread-local access, and Clang 17 does not
inline such a function. Each access of a page of the alias window
(`0x45000000` to `0x50000000`) went out of line to `sysmem_spu_alias_fixup`.

The step makes two changes. The read accessors hold no label address, so
Clang inlines them as it inlines the write accessors. The fire half of the
spin detector is a separate function that reads its own return address, so
the report gets the same caller function. The gate reads the page answer of
the alias window. An IDENTITY page and an ALIAS page stay inline. A MIXED
page, each page with another flag and each diagnostic bit go out of line.

Build with `--ppu-fastmem3 1` (the default) or `--ppu-fastmem3 0` (the path
before this step) to compare both paths in two builds. `PPU_FM=0`
(`--fastmem-gate 0`) keeps its meaning: each access goes to the family.

`python scripts/check_ppu_fastmem3.py` builds both paths in two layouts and
rejects 29 mutants. The access classes are plain page, null page, IDENTITY
page, ALIAS page, MIXED page, EA bit 31, raw SPU problem-state register, GCM
ref-poll address, out of bounds and each diagnostic bit, for reads and
writes of each width.

Measured result of step 3 (lead, game HEAD `5d88051`): no gain. Race
frames over the same race time: 213, 204, 201 against 208, 212, 209 (race
time 10 to 40 seconds), three runs each. Static cost: 52.1 x86
instructions at each `lwz` site of `0xCAFF28`, against 4 plus 34 (call
site plus callee) before. Exe size 360,416,768 bytes against 148,481,536
bytes.

## PPU fast memory step 4: lean gate

The gate of step 3 makes three exact tests at each call site before the
inline path: the bounds test, the compare with the GCM ref-poll address
(`read32`) and the test of the read sync. The lean gate moves these three
decisions into the page byte. The page byte gets two route bits:
`PPU_FM_K_READ` (`0x08`) and `PPU_FM_K_WRITE` (`0x10`). `PPU_FM4` is 1 by
default and selects the lean gate. `--ppu-fastmem3 0` (the path before
step 3) forces it off. No build option is new: the header default applies
to the runtime and to each lifted unit.

The call site computes `(page byte | ppu_fm_slow) & (read mask or write
mask)`. A nonzero result sends the access to the out-of-line function.
That function keeps each exact test: the bounds test with the width of
the access, the ref-poll compare, and for an access of a marked page
`vm_cpu_read_sync` (a read) or `vm_cpu_write_sync` (a store).

`ppu_fm_arm` fills the page byte at boot. It flags each page that is not
entirely inside `ppu_vm_size`, and the page before the end. The read sync
and the alias table are the two writers at run time.
`vm_read_sync_mark_range` calls the hook
`ppu_fm_mark_sync` after its marks and after its flag. The hook sets
`PPU_FM_K_READ | PPU_FM_K_WRITE | PPU_FM_K_SYNC` on the pages of its range
and `PPU_FM_K_READ | PPU_FM_K_WRITE` on the page before the range. Each
writer changes the
byte with one atomic operation.

Move 2 puts the answer of the alias window into the page byte. The bit
`PPU_FM_K_ALIAS` (`0x40`) marks a window page with the page answer ALIAS.
The first test of the call site has the bit in its mask. A plain page
costs no instruction more. The access then subtracts `0x05000000` and
tests the page byte of the primary address. A MIXED page keeps the route
bits, so its access goes to the out-of-line function. The writer is
`spu_alias_page_update` (`runtime/syscalls/spu_ea_alias.c`). It calls
`ppu_fm_window_begin` before it stores the page answer, and
`ppu_fm_window_end` after it. The first call sets the route bits. So each
access of the page goes out of line until the page byte holds the new
answer. The second call sets the final form with one compare-and-swap
loop.

`python scripts/check_ppu_fastmem3.py` builds three paths in two layouts:
the lean gate, step 3 (`PPU_FM4=0`) and the path before step 3
(`PPU_FM3=0`). It rejects 55 mutants: 29 of step 3 and 26 of this step.
The lean path has three more modes. `leanbits` checks each bit of the page
byte after the arm. `leansync` checks the read sync and the order of its
hook. `leanalias` checks the answer of the window in the page byte.

Measured result of step 4: none. No run yet.

## SPU lane trace gate

`SPU_LANE_TRACE` controls the diagnostic lines of the SPU lane hot paths.
The default run prints no line of these nine kinds: `[pm-fetch]`,
`[spurs-pm] poll`, `[pm-fill]`, `[modspan-w]`, `[spurs-pm] DMA`,
`[taskset] built`, the `[spu_workload] dispatch HIT` and async `RETURNED`
lines, and `[WAIT] semaphore_wait`. The variable is on when it is set, not
empty and not `0`. `SPU_LANE_TRACE=1` prints all nine kinds. The probes
`SPU_LS_LOWREAD`, `SPU_SMC_WATCH` and `SPU_LS_WATCH` work without it.
Error lines, halt lines, `[pm-end]` lines and `[svc-fail]` lines stay
unconditional.

The clean run `20261125T001941.414142Z` wrote 11,384 `[WAIT] semaphore`
lines and 4,096 `[spurs-pm] DMA` lines to `native.err` before the gate.

`python scripts/check_spu_lane_trace.py` builds the fixture with the
production runtime. It runs 10 environment cases and rejects 21 mutants.

Measured result: none. No run yet.

## SPU SIMD helper forms

The lifted SPU units compile with SSSE3 enabled. With the build switch
`SPU_SIMD=1` (default), `rotqby`, `rotqbyi`, `shufb`, `cwd`, `cwx`, `fm`
and the local store quadword swap of `spu_ls_read128` and `spu_ls_write128`
use x86 SIMD forms. Each form is bit-exact to its scalar body. The forms
change no guest state. `fm` uses integer code only: no floating-point
instruction and no change of MXCSR. The commits are in
[vendor provenance](VENDOR.md#spu-simd-helper-forms).

`python scripts/project.py build --no-spu-simd` builds the scalar bodies for
a comparison run. The launch record holds `spu_simd` (`0` or `1`).
`python scripts/check_spu_simd.py` runs the oracle.

Measured result: none. No run yet.

## SPU float fast forms

Inside a float scope, `fa`, `fs`, `fm`, `fma`, `fms` and `fnms` use one x86
operation on the default path. The form applies when a scope is active, the
host mode is the mode of the scope and no result lane reaches 2^127. An input
with exponent field 255 gives such a host result and takes the earlier path.
The fused family also needs FMA3 in the host, admitted by CPUID.
Each other call takes the earlier path. The result is bit-exact to the
earlier path for every input. The forms change no guest state. The probe of
the host mode raises the underflow and inexact flags of the MXCSR inside the
scope. The scope restores the MXCSR of the caller at leave. The commits are
in [vendor provenance](VENDOR.md#spu-float-fast-forms).

`python scripts/project.py build --no-spu-float-fast` builds the earlier path
for a comparison run. The launch record holds `spu_float_fast` (`0` or `1`).
`python scripts/check_spu_float_fast.py` runs the oracle.

Measured result: none. No run yet.

## Compressor block loop leaf (SPU image 20)

The mstream DSP compressor (`mstream_dsp_dbg_compressor`, SPU lift image 20) has a
block loop that the interpreter runs when a stage-probe miss ends lifted dispatch.
The loop is LS `0x2F078..0x2F340` of the staged image (image base `0x2EF80`, module
offset `0xF8`). `compressor_block_leaf.c` runs it as one native leaf through the seam
of the particle threshold scan (`vendor/ps3recomp/runtime/spu/spu_native_leaf.h`).
The leaf covers the 32 iterations of one block (90 instructions each) and the exit
block (87 instructions). The call `bi $r0` at `0x2F338` stays with the dispatcher:
the leaf sets the resume pc from the link register.

Identity: the module is the private capture `mstream_dsp_dbg_compressor.pic` (sha256
`d12836c68f68a920f151dd45a4e1af1ec91db61d7547a0529d73e57711d0bb25`). Its PT_LOAD of
3328 bytes at LS `0x2F000` has FNV-1a-64 `0x3F57764801E41780`, the registered
stage-probe fingerprint of image 20. The extent is 712 bytes with FNV-1a-64
`0x27428AB310A9FC48`. The leaf computes this hash of LS `0x2F078..0x2F340` at every
call and declines on any other byte. The repository holds no guest bytes:
`compressor_block_body.inc` is the C transcription of the extent that
`scripts/spu/transcribe_spu_leaf.py` makes from the private image.

The guard declines, and the interpreter keeps the step, when the mode is reference,
the pc is not `0x2F078`, an interrupt return is pending, the link register points
inside the extent, the code identity differs, the loop counter r36 is not on the
lattice of 8 below 256 (the loop then never ends), a store of the loop would write
into the extent, or the step count exceeds the instruction budget. The dispatcher
declines before the guard on a channel stall, a pending unmasked interrupt, a stop pc
inside the extent or an active trace option.

Build: `python scripts/project.py build --native-compressor-block` sets
`PORT_NATIVE_COMPRESSOR_BLOCK`, which adds `compressor_block_leaf.c` and
`compressor_block_adapter.cpp` to the target (`src/motorstorm/native_world.cmake`).
The runtime mode is the environment variable `MS_NATIVE_COMPRESSOR_BLOCK`. Unset,
`0` or `reference` keeps the interpreter. `shadow` runs the interpreter and the leaf
on two copies of the context, compares all bytes and aborts with
`NATIVE_COMPRESSOR_BLOCK_DIFF byte=%zu native=%02x reference=%02x`. `1` or `native`
runs the leaf. `scripts/run.py` has no flag for this mode: set the variable in the
environment of the run. An invalid value aborts with `NATIVE_COMPRESSOR_BLOCK_ERROR`.
The leaf prints `[native-compressor-block] mode=%s` at the first call,
`completed=%llu instructions=%llu instructions_total=%llu` at the first call and
every 1024th, and `INTERPRETER fallback=%llu reason=%s` at the first decline and
every 1024th.

Check: `python scripts/check_compressor_block.py`. It needs `MV_CLANG` and the
private image (`--image`, `MV_COMPRESSOR_IMAGE`, or
`build/extracted/debug_dsp/mstream_dsp_dbg_compressor.pic`); without the image it
prints SKIP. It binds the committed files to the image, compiles the interpreter and
the leaf with the production compile options of the Debug build, and runs
`scripts/fixtures/compressor_block_fixture.c`: the real prologue at `0x2F010` with
the leaf behind it; 5 input shapes with 6 counters and 6 parameters; 11 local
budgets; 4 legacy ceilings; the state guards; resume at the leaf entry; a stop inside
the extent; four patched words; self-modifying stores; a link inside the extent; a
link at the call site `0x2F95C`; four counter values at the entry. Every case runs
in 4 host rounding modes and in reference, native and shadow mode. It then rejects
23 mutant runs: kernel statements, loop condition, last pc, step count, resume pc,
every guard, the identity constant and the shadow comparison. Two mutants survive by
design (`no-pc-guard`, `no-remaining-check`): the dispatcher enforces both.

Measured result: none. No game run with the leaf exists. The cost share of the loop
is an inference from the offline samples of the audio thread; no interpreter pc
histogram exists.

## Native memory copy

The lifted `memcpy` (`func_00C1F8F8`) costs 0.25 ms of each frame on the main
thread. The lifted `FwMemcpy` (`func_00C7C724`) has an expected cost of 0.23
ms of each frame on the main thread, from the profile of one race run. The
opt-in binding `src/motorstorm/memory_copy.cpp` replaces the two functions.
The entry `motorstorm_memcpy` runs one host `memmove` for each call that it
proves equal to the lifted `memcpy`. The entry `motorstorm_fw_memcpy` does the
same for `FwMemcpy`. Each other call goes to the renamed lifted function:
`game_original_memcpy` or `game_original_fw_memcpy`.

Admission rule. The count must fit in 32 bits. The source range and the
destination range must not wrap the 32-bit space. Each page of the two ranges
must be a plain page: no route bit in `ppu_fm_kind`, no diagnostic route
(`ppu_fm_slow`, `ppu_fm_spin_det`), inside `ppu_vm_size`, and outside the
alias window `0x45000000..0x50000000`. Before PPU_FM4 the destination must not
hold a reserved line of the store: a set bit of `g_spu_coh_bitmap` while
`g_spu_coh_armed` is set. A count of zero is always native. For `memcpy` the
two ranges must also not overlap. The lifted function keeps each other call.

`memcpy`. The native copy calls `vm_cpu_read_sync` with the source and the
count, copies the bytes and sets r3 to the destination with 32 bits. The
lifted function returns the same value: a byte loop below 7 bytes, then loops
in one of two directions. The admitted ranges do not overlap, so each
direction gives the result of `memmove`.

`FwMemcpy`. The native copy calls `vm_cpu_read_sync` with the source and the
count, copies the bytes with `memmove` and sets r3 to the destination plus the
count without its low 4 bits, with 32 bits. A count of zero writes no byte and
keeps each bit of r3. Deviation: an overlap with the destination above the
source is not bit-identical. There the result of the lifted function depends
on the alignment of the destination and on the distance. With the destination
below the source, the lifted function gives the bytes of `memmove`.

Switches. The runtime mode is `MS_NATIVE_MEMORY_COPY`: unset or `1` uses the
native copy, `0` keeps the lifted function. Each other value throws
`MS_NATIVE_MEMORY_COPY must be 0 or 1`. `MS_NATIVE_MEMORY_COPY_PROFILE` is `0`
or `1`. Each other value throws `MS_NATIVE_MEMORY_COPY_PROFILE must be 0 or 1`.
With the profile on, the adapter counts the native copies and the calls of the
lifted function. It writes `[native-memory-copy] enabled=<n> profile=<n>` to
`native.err` at the first use, and `[native-memory-copy] native=<n>
reference=<n>` at the first counted call, after each 4194304 counted calls of
a counter, and at exit. A bounded run ends with a terminate and has no line
at exit. Its last line of the count holds the counts. The counts stay at 0
with the profile off.

Build: `python scripts/project.py build --native-memory-copy` sets
`PORT_NATIVE_MEMORY_COPY=ON` only for the verified production ELF. The build
adds `src/motorstorm/memory_copy.cpp` to the target. The binding script
renames `func_00C1F8F8` to `game_original_memcpy` and binds the entry
`motorstorm_memcpy`. It renames `func_00C7C724` to `game_original_fw_memcpy`
and binds the entry `motorstorm_fw_memcpy`. The two contracts pin the lifted
bodies of the tree `build/generated/ppu5-mainlift-20261204`. Build identity
records the flag `memory_copy`. The launcher option is
`--native-memory-copy {0,1}`; see
[Native memory copy](OPERATIONS.md#native-memory-copy).

Proof: a local private harness compared the lifted `memcpy` with the adapter
on 12,410 cases, in two fast memory layouts and three page states. It found 0
mismatches. A second local private harness ran the lifted `FwMemcpy`. It
gave the bytes of a plain copy in 224 of 224 cases without overlap, with
counts up to 8000. The rule of r3 held in 432 cases. An overlap with the
destination below the source gave the bytes of `memmove` in 208 of 208 cases,
with a distance of 1 to 80. Both harnesses are not in the repository.
The second harness ran on the lift before 2026-12-04. The body of `FwMemcpy`
in the lift of the production tree has the same 123 lines. Its 7 inline
`vperm` expansions are `ppu_vx_perm` calls there.

Check: `python scripts/check_native_memory_copy.py`. It audits each launcher
line and each registration line of the two bindings and rejects a mutant of
each line. It compiles the adapter with an authored model of each guest
function, in the default build and in the build with `PPU_FM4=0`. The model
of `memcpy` checks the bytes, r3, the read sync and the route of each case: 7
counts with each alignment of the source and of the destination; overlap in
both orders; a range that wraps; a page with a route bit; each flag of the
diagnostic route; a count above 32 bits; the bounds; the alias window; a
reserved store line. The model of `FwMemcpy` checks the bytes, the bytes
after the destination range and r3: 14 counts with each alignment of the
source and of the destination, and an overlap with the destination below the
source. The check rejects each mutant of a rule of the adapter. With a lifted
tree below `build/generated`, it also verifies the identity of the two lifted
bodies and compiles the adapter with the real generated header.

Measured result: none. No run yet.

## Native vehicle batch shadow verification

`VehicleSystemBase::ProcessAllVehiclesSPU` (`func_008A5F38`) submits a batch of
vehicle physics jobs to SPURS image 219, and
`VehicleSystemBase::WaitForCompletionSPU` (`func_008A5F78`) waits for them and
restores PPU vtables. The opt-in binding
`src/motorstorm/vehicle_batch_adapter.cpp` wraps both functions for shadow
verification before any live SPURS bypass is enabled.

Mode switch. `MS_VEHICLE_BATCH` is `0` (or unset/empty) by default, which
passes directly through to `game_original_vehicle_batch_process` and
`game_original_vehicle_batch_wait`. `MS_VEHICLE_BATCH=verify` enables shadow
verification. Any other value throws
`MS_VEHICLE_BATCH must be 0 or verify`.

Template capture. On the first verified SPU entry into image 219 in
`src/motorstorm/vehicle_update_adapter.cpp`, the adapter snapshots the static
image range `[0x04000..0x21400)` and initial ABI registers (`r1`, `r3`, `r5`,
`r7`) once and publishes them with release semantics. When `MS_VEHICLE_BATCH`
is off, capture returns immediately on a cached boolean.

Verification flow. At `ProcessAllVehiclesSPU`, the adapter stages all `0x50`-byte
job descriptors and `0x1E20`-byte `Vehicle` inputs from guest RAM (including
addresses in the `[0x45000000, 0x50000000)` alias window), invokes the lifted
SPURS submit untouched, and runs `motorstorm_vehicle_update` on a thread-local
256 KB scratch local store with `ctx = nullptr` after patching SPU vtables and
internal LS pointers (`motorstorm_vehicle_patch_spu_vtables`). After the kernel
finishes, it restores the saved pre-SPU PPU vtable and internal pointer words
(`motorstorm_vehicle_restore_ppu_words`). At `WaitForCompletionSPU`, it runs
the lifted wait first and compares all `0x1E20` bytes of each vehicle against
guest RAM.

Build and check. Build with `python scripts/project.py build --native-vehicle-batch`
and run with `python scripts/run.py --vehicle-batch verify`. Check with
`python scripts/check_native_vehicle_batch.py`.

## Native BindAutoParams

The lifted `renderer::Technique::BindAutoParams` (`func_007BC040`) and its
eight in-slice callees in units 003 and 006 have an upper bound of 0.478 ms
per frame on the main thread. The opt-in binding `src/motorstorm/bind_auto.cpp`
replaces `func_007BC040` with `native_bind_auto` and renames the lifted entry
to `game_original_bind_auto`.

In-slice callees ported to C++: `func_007BBB24` (`SetMatrix`), `func_007BB774`
(`SetVector`), `func_007BADD4` (`SetParameter`), `func_00C8DE50`
(`SetVertexProgramConstants`), `func_00C8E008` (reserve retry), `func_00C7E1FC`
(`SetFragmentProgramConstants`), and the two import veneers `func_007B86AC` and
`func_007B869C`. Guest memory scalars go through the `ppu_fastmem.h` lean
accessors, and 16-byte vectors use the big-endian VMX helpers matching unit
003. Side-effect callees outside the slice (`func_00C87D3C`, `func_007B868C`,
`func_007B85FC`, `func_00010E94`, and `ps3_indirect_call` for unknown jump
targets) remain lifted calls.

Switches. `MS_NATIVE_BIND_AUTO` selects `off`, `native`, or `shadow` (unset or
empty defaults to `native` when built in; the launcher passes `off` by
default). Any other value throws `MS_NATIVE_BIND_AUTO must be off, native or
shadow`. The adapter writes `[native-bind-auto] mode=<mode>` on first use and
`[native-bind-auto] completed=<n> compared=<c> mismatches=<e> fallbacks=<k>
unstable=<u>` at call 1, each power of two, and exit.

Active frames at call-outs. Fast paths write no dead guest frames below the
caller stack pointer. Before any lifted call-out (`func_00C87D3C`,
`func_007B868C`, `func_007B85FC`, `func_00010E94`, or `ps3_indirect_call`),
`materialize_frames` spills every active frame's back chain, saved registers,
saved `CR` (`SetParameterValuefc`), saved `LR`, veneer TOC slot (`+0x28`),
and live stack payloads (`kind 11` time slots and transformed vector or matrix
rows). At `func_007B868C`, the adapter passes the `r4` value left by
`SetVertexProgramConstants` (`index + 8 * (count >> 3)`, or `index` on reserve
failure). The differential fixture excludes only dead stack bytes in
`[STACK_TOP - 0x340, STACK_TOP)` and hashes the active frame slots at call-out
events 6..10.

Register contract. Both the shadow comparator (`contract_equal`) and the
differential fixture compare `r1`, `r2`, `r13`..`r31`, `LR`, `XER`,
`CR1`..`CR7` (bits 4..31), `f14`..`f31`, `vr20`..`vr31`, `FPSCR`, `VSCR`,
`CIA`, `thread_id`, `reserve_addr`, `reserve_value`, and `reserve_valid`. The
native code maintains `CR1` in `set_vector`, `CR7` in `set_vertex_constants`,
and `CR0` before each `set_parameter` entry so the saved `CR` word matches the
lifted code. The allowlist omits only volatile registers `r0`, `r3`..`r12`,
`CTR`, `CR0` (bits 0..3), `f0`..`f13`, and `vr0`..`vr19`. Caller evidence
comes from the sole production caller `func_007BD740` (unit 003, after the
call at line 443330 through function end at line 443515): it overwrites `r0`,
`CR0`, `r9`, `r10`, `r5`, `r4`, `r3`, `r8`, `r11`, and `CTR` before any read,
and never reads `r6`, `r7`, `r12`, `fpr`, `vr`, `FPSCR`, `VSCR`, `XER`, or
reservation state.

Shadow memory policy and comparison. In `shadow` mode, the native run stores
its writes in thread-local copies of up to 64 guest pages (4 KiB each) and
keeps guest memory at the entry state until the lifted body runs. The shadow
refuses entry up front when `ppu_fm_slow != 0` (it does not refuse
`ppu_fm_spin_det` or slow route bits `PPU_FM_K_SLOW_R` and `PPU_FM_K_SLOW_W`).
Per page, `plain_page` refuses addresses `< 0x10000`, addresses `>= 0xE0000000`,
pages past `ppu_vm_size`, the LV1 alias window `[0x45000000, 0x50000000)`, the
GCM ref-poll page `((ppu_hle_inject_base + 0x2008) & ~0xFFF)`, `PPU_FM4` kind
bits `PPU_FM_K_SYNC | PPU_FM_K_ALIAS`, read-sync pages
(`vm_read_sync_any && vm_read_sync_page(page)`), and pages with an armed SPU
coherence line (`spu_coh_bitmap_test`) when `g_spu_coh_armed` is set. A write
past the command buffer window `[put, min(limit, put + 0x10000))` also stops
the shadow run. When a shadow run stops before a lifted callee, exceeds 64
pages, hits a refused page, or writes past the command buffer window, nothing
of that run is kept, the lifted body runs once on the entry state, and the call
counts as a fallback.

Each shadow page tracks per-byte `read`, `written`, and `output` bitmaps and
stores the entry value of every read byte and every output byte. The output
set holds the bytes that the lifted operation owns: the lazy flags and the
lazy products in the state object, the use count of the vertex shader, byte
`+0xEC` of the technique, the put word of the command buffer, and the command
buffer window up to `0x10000` bytes. The adapter declares each of them next to
the lifted store site, before the branch on the native value. A missing native
store stays in the output set. Before `game_original_bind_auto` runs, the
adapter checks that every read byte still equals its entry value. After
`game_original_bind_auto` runs, it checks that every read byte outside the
output set still equals its entry value. The check does not read the native
write set. If any read byte changed, the call counts as `unstable` (neither
`compared` nor `mismatches`) and keeps the lifted state. Otherwise the adapter
compares every written byte against live guest memory, reports each output
byte that the lifted body changed and the native run did not write, and
checks `contract_equal`. A write of another writer to a byte outside the
output set is not a mismatch. A refused read of the shadow stops the walk at
the list boundary: no refused value controls a loop. Native mode does not
refuse pages.

Build: `python scripts/project.py build --native-bind-auto` sets
`PORT_NATIVE_BIND_AUTO=ON` only for the verified production ELF. The build adds
`src/motorstorm/bind_auto.cpp` and pins the body hashes of `func_007BC040` and
all eight companion functions in `scripts/native_game_binding.py`. The build
compiles `bind_auto.cpp` without floating-point contraction
(`-ffp-contract=off`, or `/clang:-ffp-contract=off` with clang-cl). A compiler
with FMA then keeps the two roundings of each vector product and sum. Build
identity records `native_bind_auto`. The launcher option is
`--native-bind-auto {off,native,shadow}`; see
[Native BindAutoParams](OPERATIONS.md#native-bindautoparams).

Check: `python scripts/check_native_bind_auto.py`. It audits the launcher,
CMake, build script, contract companion pinning, adapter, and workflow with
mutants, then compiles and runs `scripts/fixtures/native_bind_auto.cpp` in
both `PPU_FM4=1` and `PPU_FM4=0` builds with adapter mutants. Each build is
without floating-point contraction (`/fp:strict` or `-ffp-contract=off`).
Ordinary CI verifies the non-lifted native digests against
`scripts/fixtures/native_bind_auto_expected.json` (generated from the verified
lifted run with `--lifted <tree>/ppu --write-expected`) and checks that a
changed or missing digest fails. With `--lifted <tree>/ppu`, it compiles the
adapter with the real generated header of that tree, extracts the nine lifted
functions from units 003 and 006, and runs differential `compare` and `shadow`
across all five fastmem routes. Pass `--lifted-only` locally to skip Part 2
during iteration. With `--time`, it measures `lifted_us`, `native_us`, and
`ratio` on the `big` case.

Limits. The differential fixture checks final guest memory and call-out traces,
not individual scalar store order. The reserve stub extends `limit` in place
and does not relocate the command buffer pointer. The register allowlist relies
on `func_007BD740` being the sole caller. Shadow output checks cover only the
declared output set. The stack bytes of the lifted frames are not in the
output set: a missing native store to the stack is not caught.

Measured result: no frame time is measured on this commit alone.

## Object lists on helper threads

`SceneObjectList` renders the shadow objects (`func_006C379C`) and the world
objects (`func_006C6C5C`). `AmbOccVolRenderManager::Render` (`func_0074ED74`)
draws the occlusion volumes that these lists registered: the dark patches under
the vehicles. The calls write RSX command words and little else, but they take
a large part of the main thread. `src/motorstorm/list_worker.cpp` runs them on
helper threads.

The copy. `scripts/gen_list_worker.py` reads the bound PPU units and writes a
second copy of each function that the lists can call. The addresses are in
`src/motorstorm/list_worker_functions.txt`. In the copy, each load and store goes
through a page map (`list_worker_memory.h`). The first store to a page makes an
own page for this list, in a second 4 GB reservation. So the copy changes no
guest memory. Its command words go to a buffer of 1 MB at `0x70000000` that the
RSX can read. A frame has 64 places for lists, and three frames have their own
buffers.

The order. The main thread puts a JUMP to the buffer into its command list. The
first word of the buffer is a JUMP to itself, which holds the FIFO walker until
the copy is ready. The buffer ends with a JUMP back. The hook of the frame submit
waits for all lists of the frame before `put` moves.

The visibility job. An SPU job writes the visible objects of a list, and the game
waits for it when it draws the list (`PVSPPUThread::Wait`, `0x87D278`). A list
whose job still runs goes to a helper thread at once, and that thread waits: it
reads the counters of the job queue until they reach the marker of the job, and
only then counts the objects. The main thread still calls the wait of the game,
at the end of the frame. Without it the game keeps the job as running, and a
frame that draws the list again without a new job waits for a marker of the
frame before. `evo::kernel::frameStart` (`0x673918`) has started the counters
again by then, so that wait never ends. For the same reason all lists end before
the game starts a frame, also when it did not submit the last one.

The state. The main thread unbinds the technique before a list and forgets the
remembered streams, index buffer and textures. The copy ends unbound and with the
cull face of its start. So neither side depends on the state that the other one
leaves on the GPU. This costs some repeated state commands.

The volumes. A list registers its volumes in its own pages. The render call of
the volumes goes to a helper thread as well. It waits for the lists before it and
reads their entries in the order of the lists.

The end of a race. The game gives the table of the volumes up
(`MotorStormRender::preUnLoad`), draws the world once more, and makes a new, empty table
behind the lists of that frame (`AmbOccVolRenderManager::GetRenderManager`). What the old
table had, and what these lists registered, is gone with it, as in the game. A helper that
runs into an error does not end the game: the main thread runs the list, and a `[listw]`
line names the error.

The stores of the main thread. The main thread continues with the next work of
the frame, and it can change a technique that a running list has still to read.
The `guard` lines of the function file name 99 functions: the storing members of
`Technique`, `TechniqueBase`, `TechniqueTranslate*` and `PixelBuffer`, and the
functions that a trace of the game saw writing to a page that a list used. In
these functions each store first looks if a running list used the page
(`list_worker_guard.h`). If so, the list gets its own page with the old contents.
If not, one copy of the old contents is kept, and a list that uses the page later
takes it. The test is one compare for a page that was seen since the last start
of a list.

Pages that held a surface. The runtime marks each page where a surface of the RSX
with CPU reads lay, and the marks stay. The lifted code asks the renderer for
pending pixels before each load from such a page (`ps3emu/guest_read_sync.h`).
The copy does the same, also when it takes a whole page. It sees a mark when it
first uses the page, else from the next frame on. Other data can lie there later:
on Coyote Rage the lists read stored command words from 12 marked pages in one
run, and from none in another.

A function outside of the set ends the copy. The main thread then runs the
lifted list into the same buffer at the end of the frame.

Limits:

- Only the guarded functions protect a running list. A store by another function
  of the main thread, or by another thread, reaches a list that has not read the
  page yet. `--list-worker verify` looks for this case. It cannot prove that it
  never happens on a track that nobody has tested.
- `verify` and `compare` do not find a change that a later step of the title
  needs from the list, because the lifted list also runs. The occlusion volumes
  were such a case. Compare the picture as well.
- A list that runs again after a stop reads the memory of the end of the frame.
- The host needs free cores. The helper threads spin for 0.2 ms before they sleep.
- `BindAutoParams` in native code (`bind_auto.cpp`) sends each of its stores through the same guard: it
  clears the dirty byte of a parameter before it writes the matrix, and a list must see both or none.
  `check_list_worker.py` refuses another native wrapper of a guarded function until it has a guard too.
- A load or store of a copy over the border of two pages has two parts, because one of the pages can be
  the own one of the copy.
- The guarded stores belong to the main thread. When another thread reaches one, for example
  to release a resource, it goes on at once: the lists of pages are not touched.
- A copy has only the body of the game for each function. When another module binds a wrapper to
  one of them, `list_worker_functions.txt` says what the copy does. `same`: the wrapper gives what the
  body gives (`BindAutoParams` in native code, `memcpy` and `FwMemcpy` with `memmove`), and the copy
  runs the body. `stop`: it does not (the tone map setup with the exposure for the time of the frame),
  and the generator leaves the function out. A copy that reaches it
  stops, and the main thread runs that list with the wrapper (`stopped=` in the report). A wrapper
  without a name stops the copy too, and `check_list_worker.py` asks for the name: nearly every list
  calls `BindAutoParams`, so one missing name can cost the whole gain.
- At the end of the process an `atexit` handler waits until each helper is out of its copy, two
  seconds at most.
- With `MS_LIST_WORKER=0` the guarded stores still test one word. So mode 0 of a build with the
  helpers is not the same as a build without them.
- The copy does not follow the alias window of `ppu_fastmem.h`. The lists read no
  such page in the tested races. `--list-worker compare` counts them.
