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

The admission accepts the context status of the lifted job runner
(`SPU_STATUS_STOPPED`) as well as `SPU_STATUS_RUNNING`. A halted, stopped or
channel-waiting context stays refused. A context whose local store is not its
private one stays refused. `python scripts/check_pcm_cubic.py` holds these
cases and one mutant for each wrong admission.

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

Compile this operation separately with AVX2/FMA and strict floating-point behavior. Its paired fused products use toward-zero rounding and flush subnormal results. The complete caller MXCSR is restored on normal and exceptional exits. Parent/root ownership, non-finite inputs and arithmetic range violations throw. Callers must use pending host outputs and discard them on failure; the kernel does not provide a transaction over caller buffers. A production adapter must check host instruction support before entering this compiled operation.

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

The copy of a translation unit may hold three texts. They are the wanted text, the original text, and the text that the manifest of the run before records (`copied_tu_sha256` in `native-world-binding.json`). Any other text fails preparation with `changed or stale`. A manifest that is not valid JSON, or that has no `bindings` list, fails the same way. The walk applies one transform per selected function, in the order of the contract list. It does not enumerate the combinations of the recipes, which doubled per function. One unit holds at most 64 bound functions. The same copy serves a feature switch: the text of the selection before is the recorded one.

[`scene_hierarchy.cpp`](../src/motorstorm/scene_hierarchy.cpp) converts active, dirty hierarchy inputs into pending host buffers. It checks list/object/layout/data ownership and buffer overlaps before committing world matrices and dirty flags. Inactive, clean and empty work avoids unnecessary matrix access. Topology-dirty or unsupported numeric inputs visibly execute the retained original operation before any native guest writes. The adapter does not change root indices, CPU-only translation scratch, job markers or the original implementation flag. This synchronous game operation replaces its original submission and wait for supported work.

The adapter moves each array between guest memory and host buffers as whole 4-byte words. The scalar form loads up to 8 words, swaps each word's bytes once, then stores the words in rising address order. The result is the same byte sequence as one `std::memcpy` call per word with a byte swap. The read of the five input arrays, the check that the guest inputs did not change, and the commit use the same word functions. On a host with AVX2 and FMA (`supports_native_world_transforms()`), a vector form swaps four words per instruction and leaves the last words to the scalar form. Other hosts use the scalar form. Source and destination are different memories (host buffer and guest VM), so they never overlap. `python scripts/check_native_scene.py` proves both forms with a fixture over 16400 cases (lengths 0 to 4096 in steps of 4, source and destination alignments 0 to 3): the copy equals the reference loop, and the compare reports equal words as equal and one changed word as different. The fixture places each buffer at the end of a mapped page and must reject seven broken forms: a missing byte swap, a wrong tail length and a read past the source in the scalar copy; a missing byte swap in the two vector copy steps; a blind compare in the scalar form and in the vector form. The budget report (`temp/framerate/out/budget_ride/report.md`, section 5.3) lists 1.33 ms of `memcpy` and 0.32 ms of adapter time per riding frame on the guest main thread. No frame time was measured for this change.

[`native_cpu.cpp`](../src/motorstorm/native_cpu.cpp) is compiled without AVX flags and checks AVX2/FMA, XSAVE/OSXSAVE and enabled XMM/YMM OS state before entering the separately compiled kernel. Unsupported hosts retain original execution. `MS_NATIVE_HIERARCHY=0` selects that reference path in a bound build; `1` enables native work, which is the bound default. Native-operation counters and visible fallback records describe coverage; they are not FPS measurements.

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
the access, the ref-poll compare and `vm_cpu_read_sync` for a read of a
marked page.

`ppu_fm_arm` fills the page byte at boot. It flags each page that is not
entirely inside `ppu_vm_size`, and the page before the end. The read sync
and the alias table are the two writers at run time.
`vm_read_sync_mark_range` calls the hook
`ppu_fm_mark_sync` after its marks and after its flag. The hook sets
`PPU_FM_K_READ | PPU_FM_K_SYNC` on the pages of its range and
`PPU_FM_K_READ` on the page before the range. Each writer changes the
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

## Native render pose interpolation

Issue 333, fix A. `src/motorstorm/pose_interpolation.cpp` binds nine lifted
bodies of the production ELF: `MotorStormRender::SyncWorldTransforms`
(0x0026C4F8), `VehicleComponent::onMsgSyncTransforms` (0x003304E8),
`Character::UpdatePosition` (0x002340CC), `Hierarchy::SetLocalToWorld`
(0x0085CB10), `Hierarchy::SetLocalToParent` (0x0085BCA0),
`CharacterSystem::Update` (0x005BB7A4), `CameraSystem::Update` (0x00217168),
`ModuleManager::EvaluateWorldTransforms` (0x00268724) and
`MotorStormRender::Render` (0x00284564). The contracts `POSE_SYNC` to
`POSE_RENDER` in `scripts/native_game_binding.py` hold the body identity of
each. `POSE_SYNC` and the two setters pin the companions that the module
reads, among them `evo::sceneresources::Hierarchy::Evaluate` (0x0085BEE0).

The CMake option is `PORT_NATIVE_POSE_INTERPOLATION`. It needs
`PORT_NATIVE_FRAME_TIME`. `python scripts/project.py build --pose-interp 1`
sets it for the production ELF and writes `pose_interpolation` into the build
identity.

Check: `python scripts/check_pose_interpolation.py`. It audits the launcher
lines, the registration lines of the CMake module, of the build wrapper and
of the binding script, the module with its fixture, and the identity of the
nine lifted bodies with a lifted tree. The option `--out DIR` moves the
fixture build out of `build/self-tests/pose-interpolation`. The option
`--module FILE` audits another text of the module, for the proof that the
check fails on the text before a change.

### Pose interpolation at every present (mode 2)

`MS_POSE_INTERPOLATION=2` shows the pose between two ticks at every present,
with or without a tick in the frame. It is for a Steam Deck at 17 to 25
presents per second, where a present holds 1.5 to 1.7 ticks and the rule of
mode 1 stays off. Mode 1 keeps the rule of today. Mode 0 is off.

The Havok entry of a frame runs the plan of the frame before. So the pose at
a present holds the ticks of the plan of the previous frame, and the phase of
the current plan is not the time since the last tick that ran. Deck rides
`play-20261217T181515Z` and `play-20261217T182049Z` show it: the shown tick
of slot 0 advances by the `ticks=` of the earlier present on 697 of 715 pairs
of consecutive presents. With the phase of the current plan the time since the
last tick that ran is the tick count of the current plan plus that phase. The
weight is 1 or above at each present, so the clamp shows the true pose and the
mode does nothing.

Mode 2 blends with the phase of the plan whose ticks the entry ran, which the
module keeps from its previous sync. The shown pose is `lerp(P0, P1, a)` with
`a = clamp((phase + span - 1) / span, 0, 1)`. `span` is the count of the
ticks that the entry ran, or the count of the last entry with a tick when the
entry ran none. `P0` is the pose before these ticks and `P1` the pose after
them. The last tick boundary is at `(span - 1) / span` on the segment. The
shown pose is the position of the plan clock of the previous frame, one tick
back: it moves with the wall time and it lags the true pose by 0 to one tick.

| Ticks that the entry ran | `span` | `a` | Shown pose |
| --- | --- | --- | --- |
| 0 | the last span `s` | `clamp((phase + s - 1) / s)` | `K - 1 + phase` |
| 1 | 1 | `phase` | `K - 1 + phase` |
| 2 | 2 | `(phase + 1) / 2` | between the end of the first tick and the end of the second |
| 3 or more | `s` | `(phase + s - 1) / s` | between the end of tick `s - 1` and the end of tick `s` |

`K` is the count of the ticks that ran. In all cases the shown position is
`K - 1 + phase` in ticks. The clamp below 0 acts when the phase is negative,
which a frame of exactly 33333 us leaves. The clamp above 1 is a guard: the
plan clock keeps the phase below one tick.

The camera window uses the same weight: it blends the state transform of
each vehicle and the two matrices of each rider with `a` of the frame, as the
character, evaluate and render windows do. The order of the windows in a
frame is character, camera, evaluate and render.

The rider. The windows blend the two base matrices of each rider (R) and
restore them at the end of the window. `CharacterSystem::Update` runs inside
the character window, so the bones follow the blended base matrices. With
`MS_CHARACTER_PER_TICK=1` the lifted update runs per tick in the tick loop,
outside the windows: the bones then stay at the true pose while the two base
matrices blend.

A frame without a sync. The module blends from the end of the pose sync of a
frame to the end of its Render. There it restores the live bytes. A frame
without the pose sync blends nothing and shows the live bytes. The load of a
race is such a frame: Render runs alone. Chain P2 on the Deck (issue 333)
found the defect. Rides `play-20261217T211254Z` and `play-20261217T212505Z`
ran mode 2. The memory of the vehicle of the menu held other data (the word
177265920.0 in its state transform). The module blended it at each present of
the load, with the render window alone (`w=8`). The game then exited with
`sys_process_exit(code=0)` during the load of the first race. [INFERENCE] The
blend into that memory causes the exit. The fix ends the blend with the
Render of the frame.

The node of the component. The two setters write the local matrices of the
nodes of the parts. In a race the pose of the vehicle is the local matrix of
its component node (`VehicleComponent + 0x220`, node 0 of the hierarchy of
the race). No setter writes it, so the module did not blend it. The arm adds
that node as a member after the lifted vehicle sync, and the evaluate gives
the blended matrix to the parts. Ride `play-20261217T211818Z` shows the
defect: the shown world of node 85 was the world of node 0 plus a constant
local offset, and mode 2 showed the true pose of each tick. The coefficient
of variation of the shown step was 1.3087 against 1.3121 for the step per
tick (ride `play-20261217T211016Z` without the module: 0.4011 against
0.4015). The two rides differ: the vehicle of the ride with mode 2 stopped
for 15 s, and its step per tick has the coefficient 1.1526 against 0.2418.
One ride is no verdict on the roughness.

`MS_UPDATE_PER_TICK=1` (`src/motorstorm/update_per_tick.cpp`) runs the game
update once per tick in a pass, in the window of the race (the countdown and
the race). The pose sync, the character update and the
camera update then run once per tick, and a frame whose plan holds no tick
runs one sync outside a pass. The first sync of a frame keys the plan and
moves `P1` to `P0`. A later sync of the frame keeps `P0`, `span` and the
weight, and it takes the new pose into `P1`. A frame with 2 ticks shows the
poses from the one before its first tick to the one after its second tick,
as a frame without the switch. The cases of mode 2 with
`MS_UPDATE_PER_TICK=1` are in the check.

Ride `play-20261217T181515Z`, slot 0, the presents after GO. The entry of
present 2426 ran 2 ticks (6 to 8) with phase 0.1031: `a` = 0.5515 and the
shown position is 0.5515 of the way from tick 6 to tick 8. The entry of
present 2427 ran 1 tick with phase 0.8107: `a` = 0.8107. The true step per
present of those two presents is 0.1196 m and 0.0714 m. The step of mode 2 is
0.0747 m and 0.1115 m.

The risks of the mode:
- The shown pose lags the true pose by 0 to one tick (33 ms), and the plan
  clock of the previous frame by one tick.
- The blend crosses a respawn or a teleport as a line from the old position
  to the new one, for the presents of one plan.
- The death cam and the cuts of the camera put the camera at a new place in
  one frame. The window blends the target of the camera, not a cut. The
  camera pose of a cut does not lerp. [INFERENCE] from the call list of
  `CameraSystem::Update` (0x00217168): it reads the state block transform of
  the vehicle and no hierarchy node.
- The render of a rider blends the two base matrices. The bones follow the
  blend inside the character window. With `MS_CHARACTER_PER_TICK=1` the bones
  stay at the true pose while the base matrices blend, so a rider can lean
  between the two poses for one present.

The reader `scripts/pose_uniformity.py` gives the coefficient of variation of
the displayed step per present against the step per tick:
`python scripts/pose_uniformity.py RUN`. `python scripts/pose_uniformity.py
--test` runs its test.

### One presentation time (mode 3)

`MS_POSE_INTERPOLATION=3` (`--pose-interp 3`) shows the vehicle, the rider and
the chase camera at the same time of the simulation. It continues mode 2 for
issue 561: with mode 2 the bike moved against the rider and the camera.

Three causes in the code of modes 1 and 2:

- The base matrix of a rider is in place at `Character + 0x10`
  (`Character::UpdatePosition` 0x002340CC writes 64 bytes there and
  `Character::SetSceneObjectTransforms` 0x005B3614 reads them there). The
  module read the first word of the matrix as an address, so it never blended
  the base. The fix of the address applies to each mode.
- The windows around `CharacterSystem::Update` and `CameraSystem::Update` put
  the blended pose of the vehicle into the inputs of the simulation: the rider
  ragdoll, the arm IK and the springs of the camera then step from a pose that
  was only for the screen.
- The outputs of these two updates (the scene nodes and the bone matrices of
  the rider, and the matrix and the field of view of the camera) were not
  blended. They stepped once per tick while the vehicle moved at each present.

Mode 3 has no window around the two updates. They read true poses, and the
bytes of the simulation are the same with the switch on and off. The module
records the outputs per tick and blends them only for the evaluate of the scene
and for the Render, with the span and the weight of the vehicle (the table of
mode 2). It then restores each word.

| Pose | Address | Window |
| --- | --- | --- |
| Vehicle and rider base | as in mode 2 | evaluate and Render |
| Scene nodes of the rider | hierarchy at `*(Character + 0x90) + 0xC` | evaluate |
| Bone matrices of the rider | `*(Character + 0x68)`, count at `+0x70` | in the Render, after `CharacterSystem::PrepareForRender` 0x005BB924 |
| Camera | view record `*(*(TOC - 0x3040))`: field of view at `+0`, matrix at `+0x10` | Render |

Rotations use a slerp on the shorter way, with a lerp of the scale and of the
translation. A wheel turns above 90 degrees in one tick at race speed, and a
lerp of its axes makes it thin. A step above 8 m per tick of the span, a cut of
the camera and another view record show the new pose at once.

A frame between two ticks. The lifted update runs no sync and no evaluate in a
frame whose plan has no tick. At 120 presents per second these are three of four
frames, and modes 1 and 2 show the live pose there: one blended present, then a
jump to the pose of the last tick. Mode 3 needs `MS_UPDATE_PER_TICK=1` and
blends these frames too. `update_per_tick::between_ticks()` names them: the race
runs, no pause, a plan without a tick. The pair of the last sync still holds.
Render first writes the blended nodes and calls the lifted
`Hierarchy::Evaluate` 0x0085BEE0 for each hierarchy, and the final restore ends
the window as usual. A Render without an update of its own ends the pair.

Five more rules of mode 3:

- The evaluate of the game places the exhaust flames on their vehicles
  (`MotorStormRender::EvaluateWorldTransforms` 0x0026D0A8). The module keeps
  the place of each flame on its vehicle and moves the flame with it.
- The count of the ticks, and the weight of mode 2, come from the plan of the frame before
  (`physics_clock::Clock::before`), not from the plan of the last sync.
- Pacing. The shown time has its own clock (`advance_shown`). The clock of the
  ticks gets the time of a frame one frame later, and a frame with a tick takes
  longer than a frame between two ticks: a shown time from that clock runs too
  fast in one present and too slow in the next. The presents follow the end of
  `Render`, so the shown time moves on by the time between the ends of two
  Renders. At the first blend of a frame that end is not known: the clock adds
  the mean time from there to the end of `Render`, for each place after a tick. A
  pull of 5 percent per frame keeps the shown time behind the clock of the ticks
  by the mean time of a frame. The time rate has no part: slow motion makes a
  tick shorter, not rarer. In two races each at about 135 presents per second the
  place of a picture in the shown time missed its present by 1.7 and 1.9 ms (rms)
  with the rule before, and by 1.5 and 1.6 ms with this one.
- A thrown rider. The sync puts the base of the rider on the bike, and the
  character update then moves it to the ragdoll. The pair of the base comes
  from after the character update.
- `CameraSystem::Update` is the one system that the lifted update still calls
  without a tick. Its springs then took a step per frame. With
  `MS_UPDATE_PER_TICK=1` the hook leaves this call out, so the camera runs once
  per tick as each other system. The camera of a paused game still runs.

Check: `python scripts/check_pose_presentation.py`. Its fixture has a small
simulation (a bike that speeds up, a rider that leans, a camera on a spring, a
wheel with 2.2 rad per tick). Each shown value must be the value at one time,
and the hash of the simulation must equal the run with the switch off. Mode 2
fails both tests there.

`MS_POSE_INTERPOLATION_LOG=1` adds one `[pose-camera]` line per Render.

### Guest proof of the model of the pose module

The first host run of the module printed no `[pose]` line while the fixture
passed (issue 333, run `20261215T111235Z`). Four fields of the model were
wrong. Two stopped the members, and one gave state 0 for each vehicle (run
`20261215T124116Z`). The fourth loaded a word at the address that `GetState`
returns: host run `20261215T154015Z` gave the object 3E4CCCCD, the transform
000012A0 and the position 000000E0. The fixture now takes each field below
from a guest instruction, and its case `live samples` holds the live words of
host run `20261215T112758Z`. The rows from the state lookup to the position
hold the proof of the chain state, object, transform and position.
The mutants `hierarchy-vtable-word`, `vehicle-id-as-slot`, `state-loaded-word`,
`state-bias-ignores-id-base`, `state-object-not-loaded`,
`action-transform-word`, `action-position-word`, `transform-offset` and
`position-offset` of the check must fail. The lifted C lines are in
`ppu_recomp.cpp_000.cpp` (the chase camera update), `ppu_recomp.cpp_001.cpp`
(the vehicle sync), `ppu_recomp.cpp_003.cpp` and `ppu_recomp.cpp_004.cpp` of
the generated tree. A call site is the address that the lifted line assigns to
`lr`, less 4. An address with "count" comes from the count of the lifted lines
after a `loc_` label.

| Field | Module constant | Guest proof | Lifted C line | Live sample |
| --- | --- | --- | --- | --- |
| Component to vehicle | `component_vehicle = 0x130` | `VehicleComponent::onMsgSyncTransforms` 0x003304E8: `lwz r0, 0x130(r3)` at 0x00330518 (count) | `ctx->gpr[0] = vm_read32(ctx->gpr[3] + 0x130);` | component 403B7500, vehicle 4D284F70 |
| Vehicle to hierarchy | `vehicle_hierarchy = 0x314`, `scene_hierarchy = 0xC` | the getter 0x006D73FC of `evo::motorstorm::Vehicle`: `lwz r3, 0x314(r3)` at 0x006D73FC, `addi r3, r3, 0xC` at 0x006D7400 | `ctx->gpr[3] = vm_read32(ctx->gpr[3] + 0x314); ctx->gpr[3] = ctx->gpr[3] + (int64_t)(0xC);` (`_003.cpp:182081`) | scene 4D28B7D0, setter `r3` 4D28B7DC. The first word of the embedded Hierarchy is the vtable pointer 1006A200 |
| Vehicle ID | `component_vehicle_id = 0xEC`, `vehicle_id_base = 0x00F0C0FF` | 0x003304E8: `lwz r4, 0xEC(r26)` at 0x00330604 (count). The ID is the `r4` of `GetState` | `ctx->gpr[4] = vm_read32(ctx->gpr[26] + 0xEC);` (`_001.cpp:310889`) | 00F0C0FF at 403B7500, 00F0C103 at 403BB500 |
| State lookup | `toc_vehicle_owner = 0x1888`, `state_stride = 0x58`, `state_bias = -0x52C257A0` | `GameVehicleSystem::GetState` 0x0064DFDC: `mulli r4, r4, 0x58` at 0x0064DFDC, `addis r4, r4, 0xAD3E` at 0x0064DFE0, `add r4, r4, r3` at 0x0064DFE4, `addi r4, r4, -22432` at 0x0064DFE8, `clrldi r3, r4, 32` at 0x0064DFEC. The function loads no word. It returns the address `(uint32)(this + ID * 0x58 - 0x52C257A0)`, because the addis is sign-extended. For ID = 0x00F0C0FF + slot, ID * 0x58 - 0x52C257A0 is 0x8 + slot * 0x58: the state is the slot record + 8, and the slot records start at `this`. Call at 0x00330618 with `this = *(*(TOC - 0x1888))`. The chase camera update 0x0020AD84 calls it at 0x0020AE30 with its vehicle argument and reads the chassis at state + 4 | `ctx->gpr[4] = ctx->gpr[4] + (int64_t)(int32_t)((uint32_t)0xAD3E << 16);` (`_003.cpp:25039`); `ctx->gpr[3] = ppc_rldicl(ctx->gpr[4], 0, 32);` (`_003.cpp:25042`); call `ctx->lr = 0x0033061C; func_0064DFDC(ctx);` (`_001.cpp:310901`); call `ctx->lr = 0x0020AE34; func_0064DFDC(ctx);` (`_000.cpp:577257`) | host run `20261215T154015Z`: `this` 4DE91930 for the ID 00F0C104. The old load read 4DEA91A0 at `this` + 0x1C0, which is the state address of slot 5, and gave the object 3E4CCCCD. [INFERENCE] `*(TOC + 0x19BC)` of the `[vtraj]` reader is `this`. host ride `20261215T175730.812256Z` on build 10 with the new chain (`MS_POSE_INTERPOLATION_DEBUG=1`): slot 9 has system 4DE91930, state 4DE91C50 = system + 9 * 0x58 + 8 and object 536F9AA0. Slot 0 has system 4C9BFB80 and state 4C9BFB88. `px` equals `tx`, the x of the translation of the transform, in 45 of 45 printed rows. `tx` ranges from 92.733 to 219.252. A ride with `[pose-debug]` and `[vtraj]` together was not run |
| Action of a slot | `state_object = 0xC` (the state + 0xC is the slot record + 0x14) | `GameVehicleSystem::GetPosition` 0x0064EF58 and `GameVehicleSystem::GetTransform` 0x00652154: `mulli r4, r4, 0x58`, `addis r4, r4, 0xAD3E`, `addi r4, r4, -22440`, `add r4, r4, r3` (the slot record, 8 below the state), then `lwz r9, 0x14(r4)` at 0x0064EF6C and at 0x006521B4. `cmpwi cr7, r9, 0` at 0x0064EF70 and at 0x006521B8 with `bne cr7` at 0x0064EF74 and at 0x006521BC returns early when the slot has no action | `ctx->gpr[9] = vm_read32(ctx->gpr[4] + 0x14);` (`_003.cpp:26228`, `_003.cpp:29825`) | object 536F9AA0 at slot 9 and 4D28F960 at slot 0 in host ride `20261215T175730.812256Z` on build 10. The loaded object differs from the state address |
| Action to transform | `object_transform = 0x4`, `transform_offset = 0x12A0` | `GetTransform` 0x00652154: `lwz r9, 4(r9)` at 0x006521C0, `addi r9, r9, 0x12A0` at 0x006521C8. It copies four rows of 16 bytes from + 0, + 0x10, + 0x20 and + 0x30 to the caller. With no action it writes the identity rows at TOC + 0x3C64, TOC + 0x3C68, TOC + 0x3C6C and TOC + 0x3C70 | `ctx->gpr[9] = vm_read32(ctx->gpr[9] + 0x4);` (`_003.cpp:29828`); `ctx->gpr[9] = ctx->gpr[9] + (int64_t)(0x12A0);` (`_003.cpp:29830`); `memcpy(vm_base + (uint32_t)ea, &ctx->vr[0], 16)` (`_003.cpp:29833`, `29836`, `29839`, `29841`) | transform 4DEA1800 at slot 9 and 4CAEA3B0 at slot 0 in host ride `20261215T175730.812256Z` on build 10. `[pose-nodes]` prints the matrix at `vr`. Its translation moves from (0, 0.6015, -0.0004) at the frontend to (275.7697, -43.0475, 341.9313) in the race. 694 of 3588 pairs of consecutive rows differ |
| Action to position | `object_position = 0x8`, `position_offset = 0xE0` | `GetPosition` 0x0064EF58: `lwz r9, 8(r9)` at 0x0064EF78, `li r0, 0x30` at 0x0064EF7C, `addi r9, r9, 0xB0` at 0x0064EF80. It copies 16 bytes from the rigid body + 0xB0 + 0x30 to the caller | `ctx->gpr[9] = vm_read32(ctx->gpr[9] + 0x8);` (`_003.cpp:26231`); `ctx->gpr[9] = ctx->gpr[9] + (int64_t)(0xB0);` (`_003.cpp:26233`); `memcpy(vm_base + (uint32_t)ea, &ctx->vr[0], 16)` (`_003.cpp:26236`) | position 4BA2EF60 at slot 9 and 4B82F8E0 at slot 0 in host ride `20261215T175730.812256Z` on build 10. `px` equals `tx` in 45 of 45 printed rows of slot 9 |
| Node entries of the component | `component_entry_count = 0x11C`, `component_entries = 0x170`, `entry_stride = 0x18` | 0x003304E8: `lwz r11, 0x11C(r26)`, `addi r14, r26, 0x170` then `mr r31, r14`. `lwz r4, 0(r31)` at 0x00330A6C and at 0x00330B24. `addi r9, r31, 0x18` then `mr r31, r9` at `loc_00330A54` and at `loc_00330B0C` step to the next entry while the count at + 0x11C lasts. The value -1 means no node | `ctx->gpr[31] = ppc_rldicl(ctx->gpr[14], 0, 32);` (`_001.cpp:310910`), `ctx->gpr[4] = vm_read32(ctx->gpr[31] + 0x0);` (`_001.cpp:311192`, `311241`), `ctx->gpr[9] = ctx->gpr[31] + (int64_t)(0x18);` (`_001.cpp:311186`, `311235`) | pending: the `[pose-debug-entry]` lines of a host ride |
| Kind byte of an entry | `entry_kind = -4` | 0x003304E8: `lbz r0, -4(r31)` after each node load, at 0x00330A78 and at 0x00330B44 (count). The value 0 goes to `SetLocalToParent` at 0x00330A48 (wheel) or at 0x00331130 (steered wheel). A value not 0 goes to `SetLocalToWorld` at 0x00330B00 with a matrix of the object at entry - 8 | `ctx->gpr[9] = ctx->gpr[31] + (int64_t)(-4);`, `ctx->gpr[0] = vm_read8(ctx->gpr[9] + 0x0);` (`_001.cpp:311195`, `311197`), `ctx->gpr[0] = vm_read8(ctx->gpr[10] + 0x0);` (`_001.cpp:311249`) | pending: the `[pose-debug-entry]` lines of a host ride |
| Attachment nodes | `component_attach_nodes = 0x1C8`, `attach_count = 4` | 0x003304E8: `addi r0, r26, 0x1C8` then `mr r28, r0`. `lwz r0, 0(r28)` at 0x00330C9C. `addi r9, r28, 4` in the loop of 4. `lwz r4, 0(r28)` at 0x00330D20 (count). Both setters are `SetLocalToWorld`: 0x00330D34 and 0x003311AC | `ctx->gpr[0] = ctx->gpr[26] + (int64_t)(0x1C8);` (`_001.cpp:310914`), `ctx->gpr[28] = ppc_rldicl(ctx->gpr[0], 0, 32);` (`_001.cpp:310917`), `ctx->gpr[0] = vm_read32(ctx->gpr[28] + 0x0);` (`_001.cpp:311340`), `ctx->gpr[4] = vm_read32(ctx->gpr[28] + 0x0);` (`_001.cpp:311377`) | pending: the `[pose-debug-members]` lines of a host ride |
| Word at component + 0x220 | `component_node = 0x220` | 0x003304E8: `lwz r5, 0x220(r26)` at 0x003305BC (count) is the argument of `func_0085BCE8`. `lwz r4, 0x220(r26)` at `loc_00330794` is the argument of the call before the list at vehicle + 0x34C. No setter takes its node from this word | `ctx->gpr[5] = vm_read32(ctx->gpr[26] + 0x220);` (`_001.cpp:310881`), `ctx->gpr[4] = vm_read32(ctx->gpr[26] + 0x220);` (`_001.cpp:311007`) | 0 for all 15 vehicles (run `20261215T124116Z`) |
| Node matrix and dirty flag | `hierarchy_local = 0xC`, `matrix_bytes = 64`, `hierarchy_flag = 0x1C` | `Hierarchy::SetLocalToWorld` 0x0085CB10 and `Hierarchy::SetLocalToParent` 0x0085BCA0: 64 bytes at `*(r3 + 0xC) + node * 64`, then `stb ..., 0x1C(r3)` | body at `_004.cpp:25399` | 5 and 13 setters per sync |
| Member kinds | `kind_world = 1`, `kind_parent = 2` | call sites in 0x003304E8: `SetLocalToWorld` at 0x00330B00, 0x00330BE0, 0x00330D34, 0x0033115C, 0x003311AC; `SetLocalToParent` at 0x00330A48, 0x00330F4C, 0x00331130 | `ctx->lr = 0x00330B04; func_0085CB10(ctx);` | world 1 and parent 4 (sample 1); world 1 and parent 12 (sample 2) |
| Node count | `resource_node_count = 0x20` of `*(hierarchy + 4)` | [INFERENCE] from the lifted `Hierarchy::Evaluate` 0x0085BEE0; no live line prints it | | |

## Native vehicle batch shadow verification

`VehicleSystemBase::ProcessAllVehiclesSPU` (`func_008A5F38`) submits a batch of
vehicle physics jobs to SPURS image 219, and
`VehicleSystemBase::WaitForCompletionSPU` (`func_008A5F78`) waits for them and
restores PPU vtables. The opt-in binding
`src/motorstorm/vehicle_batch_adapter.cpp` wraps both functions for verification
and direct execution.

Mode switch. `MS_VEHICLE_BATCH` is `0` (or unset/empty) by default, which
passes directly through to `game_original_vehicle_batch_process` and
`game_original_vehicle_batch_wait`. `MS_VEHICLE_BATCH=verify` enables shadow
verification. `MS_VEHICLE_BATCH=direct` runs eligible batches on the host
instead of SPURS. The launcher rejects other values.

Direct mode keeps the original order of the vehicle stages. Only independent
vehicles in the same stage can run in parallel. Each job uses the original
time step and iteration count. The host keeps results private until the
matching wait. It restores the vehicle pointers and clears the job count
after it writes all results. Unsupported batches use the original path.
`direct_jobs` counts published jobs, not attempts or shadow comparisons.

`MS_VEHICLE_WORKERS=<0..11>` sets how many helper threads share the vehicles
of a batch with the game thread. The default is 3, and there is never more
than one thread per logical processor. With 12 vehicles, 3 helpers give each
thread three vehicles in turn and 5 helpers give two. The log line
`[vehicle-batch] direct workers=` shows the count.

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

## Native shadow pass producer

Problem (issue 333). The shadow map pass of a race frame is one render
list of the game. The lifted game writes each packet of the pass into the
GCM command buffer. The RSX thread decodes the packets, prepares the draws
and records them. The Deck capture of work package A
(`temp/issue333/summary.json`, key `passcost`) gives 15.865 ms median CPU
per frame on the starting grid (1,392 frames), and 11.91 ms CPU with 1.04 ms
GPU for 1,736 draws of a traced driving frame. 79.7% of 6,064 traced draws
have the same state as the draw before them.

Change. `src/motorstorm/shadow_pass.cpp` compiles the packets of the pass
into a native draw list. `src/motorstorm/native_draw_list.h` is the ABI of
the list (ABI version 2, C11 and C++17). The consumer is in
`vendor/ps3recomp/libs/video/cellGcmSys.c` and
`vendor/ps3recomp/libs/video/rsx_d3d12_backend.c`. The binding replaces two
lifted functions:

| Contract | Lifted TU | Symbol | Original name | Native entry | Body SHA-256 |
|---|---|---|---|---|---|
| `SHADOW_PASS_SCOPE` | `ppu_recomp.cpp_001.cpp` | `func_00259880` | `game_original_shadow_pass_scope` | `native_shadow_pass_scope` | `2a9a98a13191c734db296611d97d957c81fc6508bfa7a5c045060e53585df51d` |
| `SHADOW_PASS_LIST` | `ppu_recomp.cpp_003.cpp` | `func_00778E08` | `game_original_shadow_pass_list` | `native_shadow_pass_list` | `c6a2143fd5ff1c8b14a7b7bba4832e128116b9031ed4218d34a740cd34f00c78` |

Production ELF SHA-256:
`3e68c72f8fbd6a30ef30d4535462cf70f1cc86d111f56574adb7dd2c255e0706`.
`SHADOW_PASS_LIST` pins three lifted companions of unit 003: `func_007974F0`
(`View::Render`) `7caba658438f8b61ca3b69c46c51fe26e8da844a432833ed0adf9c8adac7b8cb`,
`func_00776750` (`RenderCommandExecutor::Execute`)
`51277f94f5ebdc51d305c813306f94968fe86f22920e55610c52617987bb45e5`, and
`func_0079E8A8` (`RenderSystemATG::DrawIndexed`)
`906045f7dd19cc313c86d5ac4f47b9d4f826fcda81e98b8ea17119f3ea6135f3`.
The build stops when the ELF, a body or a companion body has another hash.

Producer steps. `native_shadow_pass_scope` calls the original
`ShadowMapModule::GenShadowMap` and counts the depth of the scope.
`native_shadow_pass_list` does these steps:

1. It reads `begin`, `end` and `current` of `GcKernel::ms_context`
   (`0x10276F24`) and `put` of the control block (`0x102770C0`).
2. It calls the original `evo::renderer::RenderList::Render`. The original
   writes the packets of the pass after `current`.
3. It reads the four words again.
4. It compiles the words of the span into one `MsNativeDrawPass`. A ring of
   four slots holds the passes. One pass holds at most 4,096 draws in at
   most 1,024 groups.

A fallback leaves the guest words in the FIFO. The pass then runs as
before. The reasons are:

- `MS_NDL_FB_MODE_OFF`: the mode is `off`.
- `MS_NDL_FB_OUT_OF_SCOPE`: the list runs outside `GenShadowMap`.
- `MS_NDL_FB_EMPTY_SPAN`: the original wrote no word.
- `MS_NDL_FB_WRAP_OR_JUMP`: the span holds a jump, a call or a return
  packet, or a packet that ends past the span.
- `MS_NDL_FB_UNSUPPORTED_METHOD`: the span holds a semaphore or timestamp
  method (`0x1D6C`, `0x1D70`, `0x1D74`, `0x1800`), a subchannel other than
  0, or an NV406E method.
- `MS_NDL_FB_BAD_HEADER`: a packet header has a form that the producer
  does not read.
- `MS_NDL_FB_UNSUPPORTED_PRIM`: a draw has a primitive that the list does
  not hold.
- `MS_NDL_FB_OVERFLOW`: the pass needs more draws, groups or constant
  words than one slot holds (65,536 constant words).
- `MS_NDL_FB_RING_BUSY`: the consumer holds each of the four slots.

Vertex constants. The list keeps each `SET_TRANSFORM_CONSTANT_LOAD` word
and each vertex constant word of the span as one word, in the order of
the FIFO. The walk of the consumer applies each word through
`rsx_process_method`, the store function of the FIFO decoder. The
decoder counts each constant word. So the write counters, the load
cursor and the dirty range of the vertex constants are equal after the
span on the native path and on the guest path. A constant word with the
bytes that are already in the slot is also in the list. The other
register families keep one delta for each register. The walk does not
reproduce their dirty flags.

Sideband word. In `native` mode the producer publishes the slot, then
writes one word `0xFEAE0000 | slot` at the saved `current` and sets
`current` to the saved value plus 4. Bits 31..29 of the word are 7, so the
word is no packet of the FIFO walker. The consumer reads the slot index
with the mask `0x7FFF`, takes the slot, submits the list and replays the
end state of the pass onto its RSX state. `compare` mode leaves the guest
FIFO unchanged. The producer queues the span (`fifo_start_ea`,
`fifo_end_ea` as guest addresses, `slot_index`) for the consumer. The
consumer then compares each replayed draw with the list.

Switches. `MS_NATIVE_SHADOW_PASS` selects `off`, `native` or `compare`.
An unknown value keeps the pass off and prints one line. The producer
writes `[native-shadow] mode=<mode>` on first use. At exit it writes one
line `[native-shadow] mode=<m> native_passes=<n> fallback_passes=<n>
native_draws=<n> native_groups=<n> fallback_draws=<n> compare_passes=<n>
compare_draws=<n> compare_mismatches=<n> end_state_mismatches=<n>
fb_empty=<n> fb_wrap=<n> fb_method=<n> fb_header=<n> fb_overflow=<n>
fb_ring=<n> fb_prim=<n>`.

Build: `python scripts/project.py build --native-shadow-pass 1` sets
`PORT_NATIVE_SHADOW_PASS=ON` only for the verified production ELF. The
build adds `src/motorstorm/shadow_pass.cpp`, and defines
`MOTORSTORM_NATIVE_SHADOW_PASS=1` with the include path of `src` for
`cellGcmSys.c` and `rsx_d3d12_backend.c`. The default `0` adds no source
and changes no compile command. Build identity records
`native_shadow_pass`. The launcher option is `--native-shadow-pass
{off,native,compare}`; see
[Native shadow pass](OPERATIONS.md#native-shadow-pass).

Check: `python scripts/check_native_shadow_pass.py`. It audits the
producer, the header, the method addresses and the wiring, then compiles
and runs `scripts/fixtures/native_shadow_pass.cpp` with the production
decoder and mutants of the producer. With `--lifted <tree>/ppu`, it
checks the body SHA-256 of the five lifted functions in that tree.

Measured result: no frame time is measured on this commit alone.

## GCM sync wait

Problem (issue 333). The main game thread polls `ctrl->ref` in
`GcKernel::SyncPreviousFrameInternal`. It calls `sys_timer_usleep(30)` 330 to 400
times per frame while the renderer thread is behind. `sys_timer_usleep_untraced`
spins for that call. That costs about 10 ms of main thread CPU per frame on the
Steam Deck.

Change:

- `gcm_ref_publish_one` in `libs/video/cellGcmSys.c` calls `lv2_sync_wake()`. The
  call stands after the write of the new reference and before the queue advance.
- `runtime/syscalls/sys_timer.c`: a `sys_timer_usleep` call that returns to the
  bound address waits on an event and on the waitable timer of the thread. The
  timeout is `max(usec, 200)` us. The event ends the wait when the renderer
  publishes a reference. A publish since the last wait of the thread ends the
  call at once. Other callers keep the old code. The wait is on by default.
  `GCM_SYNC_WAIT=0` turns it off. The launcher flag is `--gcm-sync-wait 0`.
- `scripts/native_game_binding.py` reads the three words of the call site at
  `0x00C7EFDC` from the original ELF. It does so only when the SHA-256 of the
  ELF is `PRODUCTION.elf_sha256`. It writes `ms_sync_wait_site.h` with the
  return address `0x00C7F7C0` into `native-world-input` of the build tree. For
  another ELF it removes an old header.
- `sys_timer.c` includes that header when it exists. It compares the three words
  with the loaded guest code. Without the header, or with other words, the old
  code runs.

The guest loop still reads `ctrl->ref` and decides. The wait changes timing only.

Risk:

- A lost wake ends at the timeout. One call costs then `max(usec, 200)` us.
- Wake storm: each publish of a FIFO chunk wakes one parked waiter. The waiter
  reads `ctrl->ref` once and calls again. The wake does nothing when no thread
  is parked.
- A wrong return address takes the old code. The check of the three words covers
  a loaded program that is not the bound one.

Build and run. The header exists only in a build with the native game binding of
the production ELF. The wait is on by default.

Measured result (Steam Deck, A/B of build 3, exe `e035c0c57278`, arm `sync`
with `GCM_SYNC_WAIT=1` against arm `base`): main thread CPU 40.71 to 26.31 ms
per fresh frame (-14.40 ms), process CPU -23.40 ms, frame time 46.69 to
45.56 ms (-1.13 ms), p90 frame time -1.86 ms, +0.53 FPS. The pixel check is
inside the noise floor. This result made the wait the default.

Check: `python scripts/check_gcm_sync_wait.py` (9 modes, 19 mutants).
`check_runtime_profile.py` tests the launcher flag.

## Frame time with whole ticks

Problem (issue 333). With the measured step, two clocks give the time of a
frame. T1 gets the time between two frames. The Havok wrapper runs 30 Hz ticks
from its own accumulator. Animation, IK and camera then step with another time
than the vehicle. That is the limb quiver.

Change. `src/motorstorm/physics_clock.h` holds one clock for the two wrappers.
`physics_clock::planFrame` gives the plan of a frame.
`physics_clock::takePrevious` hands the plan of the frame before to the Havok
wrapper. The clock is one object for each thread. The three source files of
the change are `src/motorstorm/frame_time.cpp`,
`src/motorstorm/physics_clock.h` and `src/motorstorm/vehicle_step_log.cpp`.
This page is the only description of the rule.

One source of the tick count. The frame wrapper measures the frame and plans
it before the original `ApplicationProcessing` runs.

- `plan.ticks` is the count of whole 1/30 s ticks of the frame. The clock keeps
  the unfinished tick for the next frame.
- T1 gets `plan.frameUs`: `plan.ticks` times 33,333 us. The wrapper puts that
  time in the fixed step of the time mode of T1 for the time of the call. The
  clock carries the third of a microsecond of each tick, so T1 takes whole
  microseconds. The sum of the steps of T1 equals the wall time within one
  tick, minus the time above the cap.
- The Havok wrapper takes the plan of the frame before and runs its
  `plan.ticks` calls of `HavokUpdate` with the world time of that plan. A
  second `HavokUpdate` in the same frame, or one whose previous plan is empty,
  runs no tick. See "Lost ticks" below.
- A pause (`SetGamePause` 0x38DD88) resets the clock.

Lost ticks (issue 333). `Timer::Step` runs at the end of the frame function,
after the update (`docs/OPERATIONS.md`). In frame N the game reads the step of
T1 of frame N - 1: the time of the plan of that frame. The gate of
`MotorStorm::Update` and the first test of `HavokUpdate` pass when that step
holds a tick. Before this change the hook took the plan of its own frame. A
frame with a tick and a frame without a tick then alternated at 60 presents
per second: the entry came in the frame without a tick, ran no tick, and the
tick of the frame before was never stepped.
Proof, host ride `20261215T174723.976633Z` on build 10 (`--frame-ticks 1`,
60 presents per second): all 1195 `[vskip]` lines have `plan=0`. The step word
of T1 at the entry (`t1_s`) was 33333 or 33334 us in 1171 lines, 66667 us in 10
and 100000 us in 3. In 15 s of the race Havok ran 347 of the 450 planned ticks.
The skipped entries read 107 ticks. The sum 454 is 1 percent above 450. So each
lost entry sits in a frame with an empty plan and reads the time of a plan of
the frame before that no entry stepped.
The fix keeps the plan of a frame for the entry of the next frame: the entry of
frame N runs the plan of frame N - 1, exactly the ticks whose time the game
read. An entry does not take the plan of its own frame. The plan of the current
frame stays in the clock. The frontend calls `HavokUpdate` from `0x004ED72C` in
each frame. There the entry of the frame before steps its plan, and the rule
takes each plan once as well.

- Frame N plans 1 tick and frame N + 1 plans 0: an entry in frame N + 1 runs 1
  tick.
- An entry in a frame whose previous plan is empty runs no tick.
- A second entry in the same frame runs no tick.
- A pause drops the plan of the frame and the plan of the frame before.
- The `[vskip]` line of the vehicle step log prints `plan` (the ticks of the
  plan of the frame at the entry) and `prev` and `left` (the ticks of the plan
  of the frame before, at the entry and after the hook).
- The pose module (`src/motorstorm/pose_interpolation.cpp`) in mode 1 reads
  the phase of the current plan for its blend. With this rule the world is one
  plan behind that phase. Mode 2 reads the phase of the plan whose ticks the
  entry ran. The module is off by default.

Chase camera per tick. `UpdateFinalChaseCamera` (0x0020AD84) steps 1/60 s per
call and has no time input. With one clock for all, a present without a tick
runs the update with dt = 0. The world does not move, but the camera stepped.
On build 12 at 60 presents per second, 39 of 54 pairs of consecutive chase
calls with 0 then 1 ticks showed a scenery shift. The measured step
(`MS_FRAME_TICKS=0`) had 0 of 35. The wrapper of the chase update runs the
body only when the plan of the present holds one tick or more. That plan is
the plan of the frame before, which the Havok entry of the present took
(`physics_clock::takePrevious`, the lost-tick rule above). A present without
a tick returns at once: the springs and the look target keep their values and
the call leaves no last chase call. With `MS_FRAME_TICKS=0` the body always
runs. The `[vcam]` line prints `body=run` or `body=skip`. Contract
`CHASE_UPDATE` in `scripts/native_game_binding.py` holds the body hash
`3fae582007c0c0b7e3ea67251ce7d3decc74b488bab8f270d19a163d2419fc37`.

Check: `python scripts/check_vehicle_step_log.py` (19 cases, 55 hook mutants,
3 clock mutants). Mutant `hook reads the current plan` must fail. Mutants
`chase body runs on 0 ticks`, `chase body skips a present with a tick` and
`chase reads the plan of its own frame` must fail.
`python scripts/check_frame_time.py` runs the frame wrapper with the hook that
takes the plan of the frame before.

Arm trace. `MS_ARM_TRACE=1` prints one `[arm]` line for each call of
`Character::IKFixUp` (0x00236920) that runs an arm IK for the rider of the
vehicle of the player. The line holds the present `f` and the tick `k` of the
thread, and `hf` and `hk`, the Havok frame and the tick of the last entry of
any thread that completed a tick (a thread that runs no Havok entry has zeros
in `f` and `k`). The observers of `IKController::DoArmIK` (0x0023D638)
and `IKController::DoFootIK` (0x0023D070) keep the targets and the positions
of the bones of each arm before and after the body. The line also holds the
four node numbers of the Character (+0xAC, +0xB4, +0xBC, +0xC0) with the
world positions from the vehicle hierarchy (`Vehicle::HierarchyGet`
0x006D73FC), the last rows of five matrices of the Character (+0x110,
+0x150, +0x1D0, +0x250, +0x2D0), and the counts of finished transform
evaluations before and after the IK: the native scene evaluation
(`transform_jobs.h`, counted in `scene_hierarchy.cpp`) and the lifted
`Hierarchy::Evaluate` (0x0085BEE0), each with the thread of the last one.
The rider is the `Character` with the EID of the player at +0x310: the word
+0x78 of the driver entry of the player
(`AIRACEMANAGER::GetPlayerOrFakePlayerEID` 0x001583CC), which
`Character::SetAttachedVehicle` (0x00238AD8) stores. The EID is not the
vehicleID at +0x7C of the same entry.
The end of the line holds the ragdoll around the IK. `bs=` is the bone
state of the four chain bones (`IKController::GetBoneState` 0x0023EBFC), `q=`
the model-space rotation of the mid bone. `havok` holds the ticks, the calls
of `HavokSystem::Update` and the frame time f1 of the last Havok entry of the
thread. `rag` holds the flags of the `RagDollController` (+0x8D active, +0x8C
feedback, +0x84 teleport countdown), the blend weight, target and step of the
feedback (+0xB4, +0xB8, +0xBC), the weight after the body and the type of the
current animation state (`StateContext::GetCurrentState` 0x005A7C90). `R0`
and `R1` hold, for each arm, the position of the mid bone before and after
`Character::ApplyRagdoll` (0x00237FC4), the index of the rigid body of the
upper arm with its distance, and the position and the velocity of that body
before and after the body. The body is the one with its center of mass
nearest to the middle of the upper arm in the world; it keeps its index
while the distance stays below half a metre.
`MS_ARM_TRACE=2` prints the same line with one `rg` record at its end
(Ragdoll diagnostic switches). An empty value and 0 print nothing. Another
value throws at start-up.
The observers read guest memory and write none, with two exceptions:
`MS_ARM_RAGDOLL_BLEND_ZERO=1` makes the observer of `ApplyRagdoll` write 0
into the blend weight, target and step before the body runs, and
`MS_RAG_BASE_FIRST_TICK=1` and `MS_RAG_NEXT_NOW=1` write two matrices below
the stack pointer of the guest. The feedback
then blends with weight 0 and the pose stays the animated pose
(`RagDollController::DoRagdollFeedback` 0x002432B0, label 0x00243E14). An
unset value or 0 prints nothing. Contracts `ARM_IK_FIXUP`, `ARM_DO_ARM_IK`,
`ARM_DO_FOOT_IK`, `ARM_HIERARCHY_GET`, `ARM_EVALUATE` and `ARM_APPLY_RAGDOLL`
in `scripts/native_game_binding.py` hold the body hashes of the bound
functions. The lifted bodies are in units 001 (the three IK functions and
`ApplyRagdoll`), 003 (`Vehicle::HierarchyGet`) and 004 (`Hierarchy::Evaluate`).

Check: the `arm trace`, `arm trace blend zero` and `arm trace off` cases of
`python scripts/check_vehicle_step_log.py`. The `arm trace` case runs five
Havok entries with one clock for all before the IK. Mutants `arm trace on
without the switch`, `arm trace of another rider`, `arm trace prints a line
without an arm IK`, `arm trace keeps the hierarchy of another caller`, `arm
trace reads the bones after the body only`, `arm trace reads the bones before
the body only`, `arm trace drops the native evaluations before the IK`, `arm
trace drops the lifted evaluations before the IK`, `arm trace drops the native
job thread before the IK`, `arm trace drops the published tick`, `arm trace
prints the tick of its thread as the published tick`, `arm trace drops the
bone states`, `arm trace drops the rotation of the mid bone`, `arm trace drops
the ticks of the entry`, `arm trace drops the sub-steps of the entry`, `arm
trace drops the frame time of the entry`, `arm trace reads the ragdoll after
the body only`, `arm trace reads the ragdoll before the body only`, `arm trace
drops the blend target`, `arm trace drops the state type`, `arm trace takes
the nearest body without the limit`, `arm blend zero without the switch` and
`arm blend zero with the switch off`, `arm trace takes the vehicleID for the
EID`, `arm trace reads the EID at the vehicleID` and `ragdoll trace takes the
vehicleID for the EID` must fail.

Arm limit. `MS_ARM_RAGDOLL_POS_LIMIT` (metres per second) and
`MS_ARM_RAGDOLL_ROT_LIMIT` (degrees per second) limit the change of each
bone of the blended ragdoll pose of the player rider between two frames.
`RagDollController::DoRagdollFeedback` gives the array to
`hkSkeletonUtils::transformLocalPoseToWorldPose` at 0x002438EC. The observer
of that function (contract `ARM_TRANSFORM_LOCAL_TO_WORLD`, unit 004) holds
the translation of each bone below the rate times the frame time and turns
its quaternion toward the value of the frame before. The scale stays. The
limit starts again without a clamp after a ragdoll countdown above 0, a
blend of 0, another state type, another controller, a gap above 100 ms or
another count of bones. An unset value or 0 switches that limit off. One
`[armlim]` line per game second holds the calls, the bones, the clamped
bones and the largest translation and angle before the limit. The Havok
entry keeps the frame time for the limit, also with the arm trace off.

Check: the `arm limit` and `arm limit off` cases of
`python scripts/check_vehicle_step_log.py`. The fixture runs 19 rounds of
`ApplyRagdoll` with three bones. Mutants `arm limit without the frame time of the entry`, `arm limit without the position switch`, `arm limit without the turn switch`, `arm limit with the switches off`, `arm limit of another rider`, `arm limit at every call site`, `arm limit ignores the countdown`, `arm limit ignores the blend`, `arm limit ignores the gap`, `arm limit ignores the state type`, `arm limit ignores the controller`, `arm limit ignores the count of bones`, `arm limit skips the translation`, `arm limit skips the turn`, `arm limit without the hemisphere choice`, `arm limit keeps the pose of the frame before`, `arm limit ignores the frame time`, `arm limit counts two calls`, `arm limit drops the bones of the line`, `arm limit drops the clamped bones of the line`, `arm limit drops the largest translation`, `arm limit drops the largest angle`, `arm limit prints a line at the first frame`, `arm limit reads the array of the world transform` must fail.

Ragdoll feedback per tick. `MS_ARM_RAGDOLL_PER_TICK=1` runs the ragdoll
feedback of each character once per Havok tick. `Character::ApplyRagdoll`
0x237FC4 runs once per frame after the Havok entry and gives the frame time
to `RagDollController::DoRagdollFeedback` 0x2432B0. `applyKeyFrame` 0x9A4D3C
divides the position error and the rotation error by dt (0x9A53A8) and sets
the velocities of the bodies; its four limits take no dt. With the switch
on, the Havok wrapper runs the feedback again after each tick that is not
the last tick of the entry, with the time of that tick as dt. The natural
call of the frame runs with the time of the last tick as dt and does not
run in a frame without a tick. Only a character on the feedback path of
`ApplyRagdoll` gets an extra call: the crash ragdoll and the velocity
delta get none. The extra calls use the animation pose of the frame
before. The thread holds one record for each of at most 16 characters.
One `[armtick]` line per game second holds the calls, the skipped calls,
the extra calls, the frames with an extra call, the ticks and the frames
with a tick; the first line holds the gains and the limits of two bones.
An unset value or 0 switches it off.

Ragdoll drive refreshed at each further tick. `MS_ARM_RAGDOLL_TICK_DRIVE=1`
(launcher option `--arm-ragdoll-tick-drive 1`) makes the interval of the
ragdoll drive of the player rider one Havok tick. `DoRagdollFeedback` 0x2432B0
gives the frame time as dt to its call of
`hkRagdollRigidBodyController::driveToPose` 0x9A02E4 (the call at 0x243AD8).
The call comes after the Havok entry of the frame. Its command acts on the
ticks of the next line. With the switch on: (1) the natural call gets one tick
as dt, as `MS_ARM_RAGDOLL_DT_TICK=1` does; (2) from the second tick of a Havok
entry on, the entry calls `driveToPose` again with the saved arguments of the
last natural call and one tick as dt. The first tick of an entry gets no call.
At one tick per frame no extra call runs. `driveToPose` reads `r3`, `f1` and
`r6` only. `r6` points to the 0x30 bytes of the worldFromRoot transform. The
observer copies these bytes at the natural call: their place is the frame of
`DoRagdollFeedback`, which is dead at the next line. The extra call runs on a
copy of the context and writes the copy in a frame of that copy. The frame
starts at `r1 - 0x90` of the entry (rounded down to 16 bytes) with the back
chain to `r1`. The copy is the top 0x30 bytes of the frame. The frame of
`driveToPose` and the linkage area of the callee stay free. The first build
wrote the copy at `r1 - 0x40`, which is the frame of `driveToPose`: its store
at 0x9A0308 replaced word 0x24 of the target in each extra call. Risk: guest
code that runs in the call and writes in that frame changes the target of that
call. An extra call with a NaN or inf word in the copy does not run. The
switch applies to the rider of the player only. It needs `MS_PHYSICS_HZ=30`
(`--physics-hz 30`) and `MS_FRAME_TICKS=1`. It does not run together with
`MS_ARM_RAGDOLL_PER_TICK=1`: both on throw at start-up. An unset value or 0
switches it off. Measured rides: 0.

One `[armtdrive]` line per game second holds the counters of the second.
`calls`: saved natural calls. `extra`: extra calls. `frames_extra`: entries
with an extra call. `ticks_in_extra`: the ticks of those entries. `bones`: the
bone count of the last saved call. `pointer_mismatch`: natural calls of the
rider with another driver in `r3`. `saved_missing`: ticks from the second on
without a saved call of the line before. `nonfinite`: such ticks without an
extra call because the copy has a NaN or inf word. `other_calls`: calls from
the feedback of a character that is not the rider. `lr_miss`: calls from
another site. `bad_bones` and `bad_align`: calls of the rider that the
observer rejects without a save.

Check: the `arm tick drive` cases of
`python scripts/check_vehicle_step_log.py`. The fixture overwrites the
transform in the guest memory after each natural call: the extra call must use
the saved bytes. The case `arm tick drive frame` lets the stand-in of
`driveToPose` write its frame and the linkage area of the callee before it
reads the copy: the frame rule must hold and the bytes must be the saved
bytes. The case `arm tick drive non-finite` puts inf and NaN in the copy: the
extra call must not run.

Ragdoll drive with the tick as dt. `MS_ARM_RAGDOLL_DT_TICK=1` (launcher
option `--arm-ragdoll-dt-tick 1`) gives the time of one Havok tick as dt to
the natural call of `RagDollController::DoRagdollFeedback` 0x2432B0 of the
player rider. The call gets the tick seconds that the Havok wrapper gave
`game_original_havok_update` in the frame. The switch applies to a call
only when `r3` is the `RagDollController` of the player rider: the word at
+0x350 of the `Character`, which `ApplyRagdoll` loads there. A frame without
a tick keeps the frame time. Other characters keep the frame time. The
switch needs `MS_PHYSICS_HZ=30` (`--physics-hz 30`): with `MS_PHYSICS_HZ=0`
every call keeps the frame time and the switch does nothing. The switch
does not run together with `MS_ARM_RAGDOLL_PER_TICK=1`: both on throw at
start-up. Measured rides: 0.

One `[ardtc]` line per game second holds the counters of the path since the
previous line, then the same counters of the ride after `total`. `starts`:
calls of `Character::ApplyRagdoll`. `active_true`: calls of the player
rider. `feedback_calls`: calls of `DoRagdollFeedback`. `pointer_mismatch`:
calls of the player rider with another value in `r3`. `called_true`: calls
that got the tick dt. `end_runs`: calls of the player rider whose feedback
got the tick dt. `line_prints`: `[ardt]` lines. The line prints at the end
of a call of `ApplyRagdoll` of the player rider in the first tick of a game
second.

With `MS_ARM_TRACE=1` one `[ardt]` line prints after each `[arm]` line of a
frame whose `ApplyRagdoll` called the feedback: `f`, `k`, `hk`, `ticks`,
`frame_dt`, `tick_dt`, `err0` and `err1`. The dt values are in ms. `errN`
is the distance of the end bone and the mid bone of arm N in the pose after
the call, in mm.

Check: the `arm dt tick` and `arm dt counters` cases of
`python scripts/check_vehicle_step_log.py`. The counter test of the fixture
passes another controller in `r3` in 12 of its 60 rounds. Mutants `ragdoll
dt compares r3 with the address of the field`, `ragdoll dt accepts another
controller`, `ragdoll dt counters without the end of ApplyRagdoll`, `ragdoll
dt counters print no line`, `ragdoll dt counters print at the first call`,
`ragdoll dt counters without the pointer mismatch`, `ragdoll dt counters
count an inactive character`, `ragdoll dt counters keep the counts of the
second`, `ragdoll dt counters without the ride counts`, `ragdoll dt counters
without the line count` must fail. An unset value or 0 switches it off.

Ragdoll drive with the time of its tick plan. `MS_ARM_RAGDOLL_DT_PLAN=1`
(launcher option `--arm-ragdoll-dt-plan 1`) gives the time of the ticks that
the command acts on as dt to the same call of `DoRagdollFeedback` of the
player rider. The Havok entry of frame N runs the plan of frame N - 1. The
command of frame N therefore acts on the ticks of the Havok entry of frame
N + 1. Those ticks are the plan of frame N (`clock().plan`). The time is
`firstSeconds + (ticks - 1) * tickSeconds` of that plan
(`physics_clock::driveHorizonSeconds`). A plan without a tick gives no game
update in the next frame: the switch then predicts the plan of the frame
after with the wall time and the rate of the last plan, on a copy of the
clock of the thread. A predicted plan without a tick gives the time of one
tick. The time is never 0, because `applyKeyFrame` divides by the dt. The
switch applies to a call only when `r3` is the `RagDollController` of the
player rider. Other characters keep the frame time. The switch needs
`MS_FRAME_TICKS=1` and `MS_PHYSICS_HZ=30` (`--frame-ticks 1 --physics-hz
30`): without them it throws at start-up. With 0 every call keeps the frame
time and the switch does nothing. The switch does not run together with
`MS_ARM_RAGDOLL_DT_TICK=1`: both on throw at start-up. Measured rides: 0.

One `[ardtp]` line per game second holds the counters of the path since the
previous line, then the same counters of the ride after `total`. `calls`:
calls of `DoRagdollFeedback` of the player rider that got the time of the
plan. `ticks1` and `ticks2`: calls with a plan of one tick and of two
ticks; a plan of three or more ticks counts in `calls` only. `ticks0`:
calls with a predicted plan. `horizon_ms_min`, `horizon_ms_mean` and
`horizon_ms_max`: the time in ms. The line prints at the end of a call of
`ApplyRagdoll` of the player rider in the first tick of a game second.

Check: the `arm dt plan` cases of
`python scripts/check_vehicle_step_log.py`. The fixture rides 62 rounds:
the Deck plan of 1, 1, 1, 2 ticks at 41,667 us, 60 presents per second, a
stall above the cap and the death cam rate 0.5. The time is 33.333 ms for
one tick, 66.667 ms for two ticks and 266.667 ms for the stall, and never
0. Mutants `ragdoll dt plan passes the frame time`, `ragdoll dt plan gives
one tick`, `ragdoll dt plan changes a character that is not the player`,
`ragdoll dt plan counts every plan as one tick`, `ragdoll dt plan without a
start`, `ragdoll dt plan line dropped`, `ragdoll dt plan prints at the first
call`, `drive horizon of one tick`, `drive horizon without a prediction`,
`drive horizon predicts on the clock`, `drive horizon of no tick is zero`
and `plan clock keeps no wall time` must fail. An unset value or 0 switches
it off.

Character update per tick. `MS_CHARACTER_PER_TICK=1` (launcher option
`--character-per-tick 1`) runs `CharacterSystem::Update` 0x005BB7A4 once per
Havok tick with the time of that tick. Off, the game calls it once per frame
from `MotorStorm::Update` 0x004EBD10 (return address 0x004EBF04), after the
Havok entry of the frame. A frame of n ticks then has n world steps and one
character update: `SamplePose`, `ApplyRagdoll` 0x00237FC4,
`DoRagdollFeedback` 0x002432B0 and `driveToPose` 0x009A02E4 run once, and one
velocity command of `applyKeyFrame` 0x009A4D3C covers all n world steps. The
console has one tick in each frame. The module is
`src/motorstorm/character_tick.h`.

On, the tick loop of `vehicle_step_log.cpp` calls the lifted body after each
Havok step of the frame, with dt = the seconds of that tick. The call runs on
the entry context of the thread, never on a copy: a copy is not the active
context of the reservation emulation, and a `stwcx` of the call then fails
forever. The module saves and restores r1, r2, r3, lr and f1 of the entry.
The call of the game of that frame is then a no-op: the hook of
`CharacterSystem::Update` returns before the lifted body. A frame without a
tick keeps the call of the game. The two calls of
`VehicleViewer::HavokDependentUpdate` (return addresses 0x004ECE98 and
0x004ECEE8) keep their course. `this` (the `CharacterSystem`), the TOC and the
flag come from the last call of the game at the race site on the thread. Each
tick compares `this` with the game (`*(*(TOC + 0x18BC))`). A mismatch makes no
call and drops the capture: the call of the game of the frame then runs and
captures again. A tick with a dt of 0 makes no call, because `applyKeyFrame`
divides by the dt.

The switch needs `MS_FRAME_TICKS=1` and `MS_PHYSICS_HZ=30` (`--frame-ticks 1
--physics-hz 30`): without them it throws at start-up. The launcher refuses it
together with `--arm-ragdoll-dt-tick 1`, `--arm-ragdoll-dt-plan 1` and
`--arm-ragdoll-tick-drive 1`. `MS_ARM_RAGDOLL_PER_TICK=1` has no launcher
option: do not set it with this switch. The reader switches (`[arm]`,
`[ardt]`, `[vskip]`) stay on and see the per-tick calls.

One `[chartick]` line prints per session with the switch off (`mode=off`).
With the switch on one line prints at the first event and then one per second
of host time. `frames`: entries of `HavokUpdate`. `ticks`: per-tick entries of
the module. `calls`: calls of the lifted body. `skipped`: calls of the game
that were a no-op. `natural`: calls of the game at the race site that ran.
`stale`: captures dropped. `zero_dt`: ticks without a call. `self`: the
`CharacterSystem` of the capture. In a ride with one tick in each frame,
`calls` equals `ticks` and `skipped` equals `frames`.

Cost. `CharacterSystem::Update` is 1.86 ms per frame in a ride
(`docs/research/RIDE_FRAME_BUDGET.md`). The plan 1, 1, 2 of the distance rule
has 1.33 ticks per frame: the per-tick calls add 0.62 ms per frame on average
and 1.86 ms in a frame of two ticks. Risk. The targets of 14 indirect calls
and of 3 virtual calls of `Character::Update` 0x00238814 are not read: a
callee that writes outside the character tree (an event, audio) then runs once
per tick instead of once per frame.

Check: `python scripts/check_character_tick.py`. The fixture of
`scripts/fixtures/character_tick_fixture.cpp` rides nine scenarios without
the sync: `two ticks`, `first frame` (ticks before the first call of the
game), `viewer`, `stale`, `zero dt`, `no call of the game`, `eight ticks`,
`second thread` and
`off` (the plan 1, 1, 2 with the switch off). The modes `off`, `off with 0`
and `on` pass. `reject value 2`, `reject empty value`, `reject frame ticks 0`
and `reject physics rate 0` print the message. The mutants `switch on without
a value`, `value 2 accepted`, `switch without the clock`, `tick before the
first capture`, `tick keeps the frame time`, `tick keeps the stack of the
call`, `tick keeps r2 of the call`, `tick keeps r3 of the call`, `tick keeps
lr of the call`, `tick keeps f1 of the call`, `tick runs twice`, `tick counts
a tick without a call`, `tick calls with a zero dt`, `tick keeps a stale
capture`, `natural call captures no body`, `capture keeps the old character
system`, `natural call skipped without a tick`, `viewer call skipped`, `entry
keeps the count of the frame before`, `line prints ticks as calls`, `off line
per call`, the four `hook` mutants, the six `launcher` mutants and the five
`call site` mutants must fail. An unset value or 0 switches it off.

Character sync per tick. `MS_CHARACTER_SYNC_PER_TICK=1` (launcher option
`--character-sync-per-tick 1`) runs `MotorStormRender::SyncWorldTransforms`
0x0026C4F8 before the character update of each Havok tick. A tick then has
the order of the console: step, sync, update. The switch needs
`MS_CHARACTER_PER_TICK=1`. The launcher refuses it without
`--character-per-tick 1`. The environment variable alone, without
`MS_CHARACTER_PER_TICK=1`, prints one `[chartick] sync=ignored` line and does
nothing. The module is `src/motorstorm/character_tick.h`.

Off, the game runs the sync once per frame, from
`ModuleManager::SyncWorldTransforms` 0x002686D8 (return address 0x00268710).
It runs after the Havok entry of the frame and before the character update
of the frame. The sync writes the base matrices of the riders
(`Character::UpdatePosition` 0x002340CC). `Character::IKFixUp` 0x00236920
builds the hand and the elbow targets from them. With
`MS_CHARACTER_PER_TICK=1` alone, the character updates of the ticks run
before the sync of their frame: the IK targets of tick n come from the
vehicle state before tick 1 of the frame.

On, the tick loop calls the captured function before the character update of
a tick. Only a tick with a character update gets a sync. The call runs on
the entry context of the thread. The module saves and restores r1, r2, r3,
lr and f1 of the entry. The function, the instance (r3) and the TOC (r2)
come from the last call of the game at the entry of the hook of the sync
(`src/motorstorm/pose_interpolation.cpp`). A capture holds for two frames
after its frame: the sync of the game runs at the end of a frame, and the
ticks of the next frame use it. An older capture makes no sync and counts
it. The capture stays. The module does not test the instance. The game
reaches the hook with r3 = `[ModuleManager + 4]`, the `MotorStormRender`.
The `ModuleManager` is the word at the cell `*(TOC + 0x1878)`:
`MotorStorm::Update` 0x004EBD10 gives it to
`ModuleManager::SyncWorldTransforms` 0x002686D8, and the virtual slot +0x30
of `[ModuleManager + 4]` is the sync. The per-frame sync of the game does
not change.

The lifted sync and its two record hooks,
`VehicleComponent::onMsgSyncTransforms` 0x003304E8 and
`Character::UpdatePosition`, hold no reservation instruction in the ELF.
`python scripts/check_character_tick.py --generated DIR` audits the three
lifted bodies.

Pose interpolation. With `MS_POSE_INTERPOLATION=1` or `2`, or with its log,
the record hooks inside the sync run per tick too. The module counts no sync
for the per-tick call: `begin_sync` and `end_sync` run in the hook of the
game only, and its sync count stays one per frame. The per-tick call runs
the final restore of a pending evaluate window before the lifted body, as
the hook of the game does. The lifted sync then reads the true hierarchy
nodes. With `MS_CHARACTER_PER_TICK=1` the tick loop runs the character
update without the character window.

With `MS_UPDATE_PER_TICK=1` the sync of each pass is a sync of the pose
module (`src/motorstorm/pose_interpolation.cpp`). The first sync of a frame
keys the plan. A later sync keeps `P0`. That switch refuses
`MS_CHARACTER_PER_TICK=1`, so the per-tick record hooks do not meet it.

Lines. `syncs` in the `[chartick]` line counts the syncs of the tick loop.
`sync_stale` counts the ticks without a sync because the capture is older
than two frames. `sync_r3` and `sync_toc` are r3 and r2 of the capture.
`sync_ref` is the word of the game for r3 (`[ModuleManager + 4]`) at the
capture. In a ride `syncs` equals `calls` less the ticks before the first
sync of the game, `sync_r3` equals `sync_ref`, and `sync_stale` is 0.

Cost. `SyncWorldTransforms` is 0.43 ms per frame in a ride
(`docs/research/RIDE_FRAME_BUDGET.md`). The sync then runs once per tick
instead of once per frame: 0.43 ms more in a frame of two ticks, and 0.14 ms
per frame on average with the plan 1, 1, 2. Not measured on the Deck. Risk.
`hkEntity::activate` and `hkRigidBody::setTransform` then run once per tick.
Their effect on the bodies is not measured.

Check: `python scripts/check_character_tick.py`. With the sync on, the
fixture adds six scenarios: `sync order` (one sync before each update of the
ticks of a frame), `sync without a capture`, `sync of another instance` (the
tick loop syncs with the instance of the capture when it is not the word of
the game), `sync of an old capture` (a capture of three frames makes no
sync), `sync capture each frame` and `sync line fields` (r3, r2 and the word
of the game of the capture in the line). The modes `on with the sync`, `on
with sync 0` and `sync without the switch` pass. `reject sync value 2` and
`reject sync empty value` print the message. The 30 `sync` and `capture`
mutants of the header, the six `sync hook` and `tick sync` mutants and the
six `launcher sync` mutants must fail. The mutant `sync tests the address
of the game` is the first guard of the sync: it read the word after the cell
of the `ModuleManager` and made each tick of a ride stale. The fixture
models the three reads of the game. The `off` scenario writes stderr before
it reads the file: Linux buffers the reopened stream.

Ragdoll diagnostic switches. `MS_RAG_BASE_FIRST_TICK`, `MS_RAG_NEXT_NOW`
and `MS_RAG_ANIM_HOLD` are environment variables of the recomp. The
launcher has no option for them (diagnostic). An unset value or 0 is off, 1
is on, another value throws at start-up (`<name> must be 0 or 1`). Each
switch needs `MS_CHARACTER_PER_TICK=1`: a switch that is on without it
throws at its first read (`MS_RAG_BASE_FIRST_TICK, MS_RAG_NEXT_NOW and
MS_RAG_ANIM_HOLD need MS_CHARACTER_PER_TICK=1`). Each switch acts at tick
index 1 and more of a frame (index 0 is the first character update of the
frame) and only for the rider of the vehicle of the player. A switch that
acts prints one `[ragdiag] <name>=1` line per session on stderr. The module
is `src/motorstorm/vehicle_step_log.cpp`.

The base of the ragdoll feedback. `Character::ApplyRagdoll` (0x00237FC4)
gives `RagDollController::DoRagdollFeedback` (0x002432B0) two base matrices
in r6 and r7. r6 is the world matrix of the Character (+0x10). r7 is its
copy with the translation row `T + X * dt` (0x00238248). X is the linear
velocity of the vehicle body.

`MS_RAG_BASE_FIRST_TICK=1`. The call of tick index 1 and more gets the two
base matrices of tick index 0 of the frame. The observer keeps a scratch
frame of 0xE0 bytes below r1 of the call on the guest stack: the back chain
at +0x00, the linkage area of the callee (+0x08 to +0x58) free, and the two
copies at +0x60 and +0xA0. r1, r6 and r7 of the entry come back after the
body.

`MS_RAG_NEXT_NOW=1`. The copy of r7 keeps the translation row of r6: the
prediction `X * dt` is off. With `MS_RAG_BASE_FIRST_TICK=1` also on, this
switch runs last: r6 is the base of tick index 0 and r7 is the same.

`MS_RAG_ANIM_HOLD=1`. The call of `Character::Update` (0x00238814, return
address 0x00238978) from `AnimatedObject::Update` (0x005A6890) runs with
dt 0. The animation clock stops at tick index 1 and more.

`MS_ARM_TRACE=2`. The `[arm]` line of `MS_ARM_TRACE=1` gets one `rg` record
at its end for each call of `ApplyRagdoll` of the player rider. `A=` and
`A1=` are the position of the mid bone of arm 0 and arm 1 in the
model-space array of the pose (`hkPose::getPoseModelSpace` 0x009BF690),
after the body. `Rm=` and `Rm1=` are the same bone in the output array of
`hkRagdollInstance::getPoseModelSpace` (0x009A1F40), after the body. `Tn=`
and `Tx=` are the translation rows of r6 and r7. `X=` is `(Tx - Tn) / dt`;
dt 0 prints `X=-`. Positions are metres with 3 decimals; rows and X have 4
decimals. The record is `rg -` when the call does not run (`ApplyRagdoll`
takes its init branch). The trace reads memory and writes none. Contracts
`RAGDOLL_POSE_MODEL_SPACE`, `RAGDOLL_INSTANCE_POSE_MODEL_SPACE` and
`ANIMATED_UPDATE` in `scripts/native_game_binding.py` hold the body hashes
of the three bound functions (units 004, 004 and 002). The bodies of the
ELF (0x009BF690, 0x009A1F40, 0x005A6890, 0x00237FC4, 0x002432B0,
0x00238814) have no `lwarx`, `ldarx`, `stwcx.` or `stdcx.`: the scratch
frame holds plain stores only. Measured rides: 0.

Check: the `ragdoll` cases of
`python scripts/check_vehicle_step_log.py`. The fixture test `ragdiag`
plays four calls of `ApplyRagdoll` of the rider: the natural call of frame
0 with dt 0, tick index 0 and tick index 1 of frame 1 with dt 0.5, and the
natural call of frame 2 without the call of `DoRagdollFeedback`. The
stand-ins print r1, its back chain word, r6, r7 and the translation rows.
`ragdoll trace level 1` and `ragdoll trace level 2` (the fixture test
`ragdiagarms`) compare the `[arm]` lines with and without the record.
`ragdoll base of the first tick`, `ragdoll base of the tick`, `ragdoll base
of the tick after the first`, `ragdoll animation hold` and `ragdoll
switches with the trace` pass. `ragdoll base switch two`, `ragdoll next
switch text`, `ragdoll hold switch empty`, `ragdoll trace level three` and
the three `ragdoll switch without the tick` cases print the messages. The
53 `ragdoll` mutants of the hook must fail. The mutant `ragdoll diagnostic
does not restore r6 and r7` puts back a defect of the first version of the
hook: at trace level 2 without a switch the exit restored r6 and r7 as 0.

Blend cap of the ragdoll feedback. `MS_ARM_RAGDOLL_BLEND` (launcher option
`--arm-ragdoll-blend N`) holds the blend weight, the target and the step of
the ragdoll feedback of the player rider at N / 100: the three fields
+0xB4, +0xB8 and +0xBC of the `RagDollController`. The observer of
`Character::ApplyRagdoll` writes the three fields before the body runs. A
value below the cap stays. 0 to 79 act. 80 to 100 and an empty value keep
the game values. The cap does not run together with
`MS_ARM_RAGDOLL_BLEND_ZERO=1`: both on throw at start-up. One `[armblend]`
line per game second holds the cap, the calls of the player rider, the
lowest and the highest weight before the cap and the calls with a value
above the cap. The line needs `MS_PHYSICS_HZ=30`. Measured rides: 0.

Check: the `arm blend` cases of
`python scripts/check_vehicle_step_log.py`. The fixture caps the fields of
the rider of the player only, with the arm trace on and off. Mutants `blend
cap without the switch`, `blend cap of 80 and above acts`, `blend cap takes
a tenth`, `blend cap keeps the game values`, `blend cap keeps the target`,
`blend cap keeps the step`, `blend cap on a character that is not the
player`, `blend cap runs with blend zero`, `blend cap accepts a text`,
`blend line prints no line`, `blend line prints at each call`, `blend line
without the capped calls`, `blend line without the lowest weight`, `blend
line without the calls of the second` must fail.

Check: the `arm per tick`, `arm per tick measured clock` and `arm per tick
off` cases of `python scripts/check_vehicle_step_log.py`. The fixture runs
40 frames with three characters, a frame without a tick after a frame with
two ticks, a character on the crash ragdoll path and a character without a
call for two frames. Mutants `per tick with the switch off`, `per tick keeps the frame time of the natural call`, `per tick runs after the last tick`, `per tick runs with a stale record`, `per tick on the crash ragdoll path`, `per tick on the path of the velocity delta`, `per tick runs the natural call of a frame without a tick`, `per tick gives the frame time to the extra call`, `per tick prints no line`, `per tick without the gains`, `per tick prints the gains on each line`, `per tick gains of a character without a driver`, `per tick reads c18 at c14`, `per tick keeps one character`, `per tick counts each tick as a frame`, `per tick loses the frame of the record`, `per tick keeps the record of another path`, `per tick without the measured clock`, `per tick drops the extra calls of the line`, `per tick extra call with the TOC of HavokUpdate`, `per tick extra call without the bool argument` must fail.

Switch. `MS_FRAME_TICKS` selects the path. The launcher option is
`--frame-ticks {0,1}`. `launch.json` records the value.

- `1` is the default with the clock on (`--physics-hz 30`, `MS_PHYSICS_HZ=30`).
- `0` is the measured path. T1 holds the time between two frames. The Havok
  wrapper owns an accumulator.
- Without the clock (`MS_PHYSICS_HZ=0`) the switch has no effect. T1 keeps the
  measured step.
- Another value stops the run with `MS_FRAME_TICKS must be 0 or 1`.
- A fixed timer grid (`MS_FIXED_STEP`) keeps its own path.

Frame words with the switch on:

- The five 1/60 s ticker words hold the measured frame time. The menus keep
  their speed above 30 presents per second.
- The three 1/30 s words (wheel blur, spray plume size, accelerator) and the
  vehicle sub-step word hold the time of the ticks with the time rate of T1.

Cap. `physics_clock::maxTicks` is 8 ticks for each path. A longer frame gives 8
ticks (266,667 us). `plan.droppedUs` holds the time above the cap. The hook
prints `[physics] dropped_us=<n>` when that time is 1 us or more. The `[dt5]`
line holds it in `dropped_us`.

dt = 0. Above 30 presents per second, a frame without a whole tick gives T1
the step 0. Each reader of the step of T1 gets 0 in that frame, and Havok runs
no tick. Static scan of the lifted tree: within two call levels below
`MotorStorm::Update` (0x4EBD10), 20 functions receive dt in a float argument
that they read. 2 of them have a floating point division, with 20 sites. No
divisor comes from dt. Stores of dt into memory (16) and indirect calls with dt
(32) are not followed. The runtime proof is part of the build 5 test plan: the
Deck menu path passes every screen gate, and the ride has no NaN and no
teleport in the vehicle step log.

Countdown. The race countdown keeps the measured time on each path without
`MS_TICK_PATTERN`. `GAMEFLOWMANAGER::onMsgUpdate` (0x390BD4) steps its own
timer (GAMEFLOWMANAGER + 0x30) with its own time mode (GAMEFLOWMANAGER
+ 0x08). The step mode of that mode is measured. The countdown does not read
the time mode of T1. Its target stays 3.00 s at each frame rate.
With `MS_TICK_PATTERN` the wrapper of that function
(`motorstorm_countdown_time`) gives the timer the time of the plan after each
call: the step and the total of the timer take the plan time of the frame
with the time rate of the mode of the manager. A paused timer and a frame
without plan time take none. [INFERENCE] The wrapper runs on the thread of
the plan (`MotorStorm::Update`), so the list of the pattern starts again at
the first frame of the countdown. The countdown then ends after a fixed
number of ticks after `[dt5] countdown start`, for each list and each frame
time. Without the pattern the measured path is unchanged: the wrapper writes
the start value only.

Hash rule. The build binds the two natives only when three hashes match: the
production ELF SHA-256, the body SHA-256 of `func_00390BD4`
(`54378b3d16dbea3295edb165dbd3359f02b592c6645e4109fa6ae9e61de047b2`) and the
body SHA-256 of `func_00011238`
(`f8053fc18bfb9a8a0a86290504c1db792dad89a624878263bde18fd606544470`). The build
stops at another hash. A review of the three source files holds for the
SHA-256 of each file. `python scripts/check_frame_time.py` writes the hashes
to `build/self-tests/frame-time/result.json`.

Check: `python scripts/check_frame_time.py` builds the fixture of
`scripts/fixtures/frame_time_fixture.cpp` with the native and with a fake
clock. It checks the ticker words, the three 1/30 s words, the grids, and the
whole ticks of T1 with one clock for all: 30, 60 and 20 presents per second,
a 500 ms frame at the cap, a pause, slow motion and the switch 0. The
countdown cases with the fake clock: with `MS_TICK_PATTERN=1` the countdown
ends in the same call for three wall times of a frame, a pause of the timer
holds it, half the time rate needs twice the calls, and a call before the
first plan keeps the measured step; the list `1,2` gives the same end for
each number of frames before the start; without the pattern the countdown
keeps the measured time and writes the start value only.
`python scripts/check_vehicle_step_log.py` checks that the Havok wrapper runs
the count of the plan on each path. Mutants of each rule must fail: a T1 time
that is not a multiple of ticks, a Havok count that differs from the frame
words, no cap, a switch 0 that changes T1, and ticker words that follow the
ticks.

Measured result: no frame time is measured on this commit alone. See
[Native frame time](OPERATIONS.md#native-frame-time).

Update per tick. `MS_UPDATE_PER_TICK=1` (launcher option
`--update-per-tick 1`) runs `MotorStorm::Update` 0x004EBD10 once per tick of
the plan of the frame. Off, the game calls it once per frame with the time of
all the ticks of the frame, and only the Havok step and the two character
hooks run once per tick. The console ran one tick in each game frame. The
module is `src/motorstorm/update_per_tick.cpp` with the header
`src/motorstorm/update_per_tick.h`. The header holds the pass of the wrapper
and the counters of the line. It needs no guest context, so the checks of the
host files compile it with their stand-in `ppu_recomp.h`.

On, the binding row of 0x004EBD10 (`update_tick` in
`scripts/native_game_binding.py`) wraps the lifted body. The wrapper takes the
plan of the frame before the Havok entry does. A plan with n ticks gives n
passes. Each pass sets the time words of T1 to one tick (the step word at
`GlobalVars + 0x60` and the three 1/30 s words 0xE87558, 0xE8F2B8 and
0xE8E314), sets f1 to `firstSeconds` in the first pass or `tickSeconds` in a
later pass, and calls the lifted body once on the entry context of the thread.
The wrapper puts the construct in r3 before each pass (the cause paragraph of
the window below). One pass runs the order of a console frame: damage flush,
the Havok entry with one world step, damage, the start of the AI thread,
`Vehicle::ProcessConstraints`, debris, level objects, the wait for the AI
thread, `AIRACEMANAGER::Update`, `ModuleManager::SyncWorldTransforms`,
`CharacterSystem::Update`, `GameManager::Update`, `GameManager::ApplyInputs`,
`CameraSystem::Update`, the wait for the constraints,
`ModuleManager::EvaluateWorldTransforms`, `AIHelperSystems::update`,
`AIRaceGod::Update`, `AIGagSystem::Update` and `GAMEFLOWMANAGER::onMsgUpdate`.
After the last pass the wrapper restores the time words of the frame and
publishes the present plan once. The frame number of the trajectory increases
once, before the first pass. The chase camera body runs once in each pass.

The window of the race. The loop runs from the countdown start to the end of
the race only. The `MotorStorm` construct holds `GAMEFLOWMANAGER` at `+0x48`
(row 23 of the body reads it). The state word of the manager at `+0x68` is 12
(Load) from the start of the load to the end of its streams, with the vehicles
on the grid and T1 unpaused; `onMsgUpdate` writes 13 (Countdown) at 0x00391E08
and 14 (Race) at 0x00391FB8. The wrapper loops when the state is 13 or 14.
The menus, the preview of the vehicle, the load of the level and the placement
of the vehicles keep the update once per frame.
Cause of the null call of builds cand30 (7d036588) and cand32 (71d736f2): the
loop did not put the construct in r3 before a pass. The lifted body returns
void and leaves the r3 of its last call in the context. The last call is
`GAMEFLOWMANAGER::onMsgUpdate` 0x00390BD4 (return address 0x004EBFA0). Its
last call is `Timer::Step` 0x00673704 with the Timer of the manager
(`manager + 0x30`, return address 0x00390D54), and the epilogue
`loc_00390E58` restores no r3. So the body of a pass returns with
`manager + 0x30` in r3. Without the fix, the body of the second pass of a
frame took that word as `this`. In the rides of cand32
(`play-20261218T185705Z`, `play-20261218T190000Z`) the manager is 0x538BBA70:
0x538BBAA0 is its Timer, not a construct. The tail of
`HavokUpdate(Construct*)` 0x004F0BF0 read the vtable word of the Timer (0),
then `+0x14` of address 0, and called NULL (return address 0x004F0CD4).
Build cand30 stopped at its first frame of two ticks (ride
`play-20261218T124246Z`, the fifth tick of the loop, in the state Load) and
cand32 at the first frame of two ticks after the countdown start (frame 327,
pass 1). The window did not remove the cause. With the switch off the body
runs once per frame: `ConstructManager::Update` 0x004E78F0 loads the
construct (`*(this + 4)`, unit 002 lines 213570 to 213578) and passes it in r3
at each frame. The game never calls the update twice in a frame. The wrapper
now sets r3 to the construct before each pass, and `argfix` in the `[update]`
line counts the passes whose r3 was not the construct. [inference] The null
reads of the rows after the crash (`DebrisSystem::Evolve` 0x00292584,
`GameObjectManager::UpdateLevel` 0x00107E80) are the members of `MotorStorm`
read from the Timer. No ride has run with the fix.

Outside the window, a paused game, a time rate that is not positive, a plan
without a tick, or a session without the plan (`MS_FRAME_TICKS=0`) passes the
lifted body once with its dt and keeps the plan for the Havok entry. The
lifted units hold no direct call of 0x004EBD10. The only caller is the virtual
call of `ConstructManager::Update` (return address 0x004E795C), so the wrapper
runs for the `MotorStorm` construct only.

What stays per frame: the render record (`MotorStormRender::Render`
0x00284564), the flip and the five ticker words (the wall time of the frame).
The pad gives one sample per frame.

The audio runs on the frames with a tick only. `MotorStormRender::audioUpdate`
0x00271168 takes its dt from the step of T1, which is 0 on a frame between two
ticks. `AudioSystem::Render` then gives 0 to `Listener::SetFrameTime`
0x005D0860, which divides by it for the doppler of the sounds: the effects
crackled, and the music, a stream, did not. The lifted Render reaches
`audioUpdate` with a tail call, so the hook of Render drops it there. In the
modes of `MS_POSE_INTERPOLATION` the hook also takes this tail call before its
final restore and gives it back at its end. The restore calls lifted code and
ran the audio update early, with another r3 than the render object.

A button press is a flag of one frame: `ClientHandler::updateInput` 0x00456DA4
writes `GlobalVars + 0x1EC` (reset to the track, read by `DRIVER::Update`) and
`GlobalVars + 0x1F4` (the button that ends the view of a crash, read by
`GagActionDeathCam::Update`). Both readers run once per tick, so most presses
were lost at a high frame rate. A press on a frame between two ticks now waits
for the next tick, and one tick sees it. A pause and the end of the race drop
it. `presses` in the `[update]` line counts the presses that waited.

The switch needs `MS_FRAME_TICKS=1` with `MS_PHYSICS_HZ=30`. It does not run
together with `MS_CHARACTER_PER_TICK=1`, `MS_CHARACTER_SYNC_PER_TICK=1` or the
arm ragdoll tick switches: a pass runs the sync and the character update of
the game, and `character_tick::tick` does not run. The countdown timer of
`GAMEFLOWMANAGER::onMsgUpdate` takes one tick in a pass.

`MS_UPDATE_LOG=1` (environment only) prints one line per second of host time,
after the loop and after the plain body:
`[update] passes= ticks= havok= sync= char= cam= flow= publish= tid= loops= fallback= paused= rate= prev_ticks= pass= flow_state= argfix= presses=`.
`passes` counts the calls of the lifted body through the wrapper, `ticks` the
ticks of the plans that the Havok entries ran, `havok` the calls of
`HavokSystem::Update` 0x004F05D0, `sync` the calls of
`MotorStormRender::SyncWorldTransforms` 0x0026C4F8, `char` the calls of the
lifted `CharacterSystem::Update` 0x005BB7A4, `cam` the calls of the lifted
`CameraSystem::Update` 0x00217168, `flow` the calls of
`GAMEFLOWMANAGER::onMsgUpdate` 0x00390BD4, and `publish` the publications of
the present plan. `loops` counts the frames of the loop and `fallback` the
frames with the plain body while the switch is on. The last fields hold the
state of the last call of the wrapper: `paused` is the pause byte at
`GlobalVars + 0x6C`, `rate` is the time rate of T1 in thousandths,
`prev_ticks` is the ticks of the plan that the call took, `pass` is -1 outside
the loop, and `flow_state` is the state of `GAMEFLOWMANAGER` (12 Load, 13
Countdown, 14 Race; -1 without a flow manager). `argfix` counts the passes that
did not start with the construct in r3: each pass after the first of a frame,
because the lifted body leaves the r3 of its last call. The line does not print in the
menus and in the preview: the construct there is not `MotorStorm`. The
contract "once per tick" reads from this line: with the
switch on, `passes`, `ticks`, `havok`, `sync`, `char`, `cam` and `flow` are
equal in a ride, and `publish` is lower because a frame can hold two ticks.

The other logs with the switch on. `[fid]` and `[fidv]` stay one per tick.
`[vstep]` and `[vskip]` count one entry per frame; a later pass adds its
sub-steps to the entry and prints nothing. `[vcamf]` stays one line per frame;
its `calls` counts the passes of the frame. `[pose]` stays one line per
vehicle and present. `[chartick]` prints `mode=off` once per session.

Risks. R1: the AI thread hand-shake runs once more in a frame of two ticks;
the main thread waits for the AI thread in each pass. R2: a frame of two ticks
runs the constraint evaluation and the transform job twice; the console ran
them the same number of times. R3: the `[fid]` hashes differ from the ones
without the switch in each frame of two ticks; that is the purpose of the
change, not a proof of a gain or of a regression. R4: both ticks of a frame
read the same pad sample. R5: UI clocks keep the wall time.

`python scripts/check_update_per_tick.py` proves the switch with a fixture
and a stand-in `ppu_recomp.h`: the switch off is the behavior of before; a
plan of two ticks gives two passes with f1 = one tick each and the words of
one tick in each pass; the first pass gets `firstSeconds`; a plan without a
tick makes no body call; a paused game and a time rate of 0 pass the body
once; the publication comes once after the last pass; the state Load with a
plan of two ticks passes the body once; the loop runs in the states Countdown
and Race only, not without a flow manager; each pass of a frame of three
ticks starts with the construct in r3 although the stand-in of the body
leaves a foreign r3; the `[update]` line counts a frame of two ticks, and the
line of the plain body holds the state of the last call; bad values and bad
combinations throw. Mutants
of the header, the module, the call sites, the binding row, the cmake source
list, the launcher and the workflow step must fail. With `--generated DIR` the
check compiles the header and the module with the lifted `ppu_recomp.h` and
compares the sha256 of the lifted body of 0x004EBD10 with the binding row.

## Main thread split

Problem (issue 333). A race frame of the Deck is about 42 ms with 24 presents
per second. The main thread of the guest is 26 ms on the CPU in a frame. No
line of a ride measures where the other 16 ms goes. No line splits the 26 ms
between the game logic, the Havok step and the render record. A sampling
profile of `perf` gives the CPU part. It needs a reader script, and it gives no
wall time.

Change. `MS_MAIN_SPLIT=1` prints one `[mainsplit]` line per second of host
time. The line holds the wall time and the CPU time of six sections of the
race frame on the main thread. The module is the header
`src/motorstorm/main_split.h`. It has no source file. An unset value or 0
switches it off: no line prints, and a mark then costs one load and one
branch. A value other than 0 or 1 prints
`[mainsplit] MS_MAIN_SPLIT must be 0 or 1, got '<value>'; the split is off`
and switches it off. The launcher has no option: set the environment variable.

Sections. Each pair of numbers in the line is `wall_us/cpu_us`. The values are
the sums of the second, from the enter to the leave of the section. The time of
a section is inclusive: the inner sections ran inside it. Wall minus CPU of a
section is the time of the main thread off the CPU in that section.

| Section | Guest code | Hook of the host code |
|---|---|---|
| `frame` | `ApplicationProcessing` 0x00011238, one per game frame | `motorstorm_frame_time` in `src/motorstorm/frame_time.cpp` |
| `logic` | from the call of `HavokUpdate` 0x004F0BF0 in `MotorStorm::Update` 0x004EBD10 (return address 0x004EBE68) to the enter of `render` | `motorstorm_observe_havok_update` in `src/motorstorm/vehicle_step_log.cpp` |
| `havok` | `HavokUpdate` 0x004F0BF0: all the world steps of the frame | `motorstorm_observe_havok_update` |
| `step` | `HavokSystem::Update` 0x004F05D0: one world step | `motorstorm_observe_havok_system_update` in `src/motorstorm/vehicle_step_log.cpp` |
| `render` | `MotorStormRender::Render` 0x00284564: the command record of the RSX | `motorstorm_pose_render` in `src/motorstorm/pose_interpolation.cpp` |
| `flip` | `cellGcmSetWaitFlip`: the wait of the guest for the flip | `cellGcmSetWaitFlip` in `vendor/ps3recomp/libs/video/cellGcmSys.c` |

The lifted tree reaches the first five hooks through the bound stubs of
`scripts/native_game_binding.py`: `func_00011238` in `ppu_recomp.cpp_000.cpp`,
`func_004F0BF0` and `func_004F05D0` in `ppu_recomp.cpp_002.cpp`, and
`func_00284564` in `ppu_recomp.cpp_001.cpp`. The lifted import stub of
`cellGcmSetWaitFlip` is `func_00D2A800` in `ppu_recomp.cpp_006.cpp`. Its one
caller is `Ice::Render::KickAndDisplayRenderTarget` 0x00C8F9F0 (return address
0x00C8FAB8). `MotorStorm::Update` 0x004EBD10 and `MotorStormRender::Render`
0x00284564 have no direct call in the lifted tree: a vtable or a function
pointer reaches them.

Rule of the sections. `logic` starts only at the race site, with lr
0x004EBE68. The other caller of `HavokUpdate`, `VehicleViewer::Update`
0x004ED6E4 (return address 0x004ED72C), starts no `logic`. `logic` ends at the
enter of `render` or at the end of the frame. A section ends at its leave, or
when a section that is not its child starts. Parent of each section: `frame`
has none; `logic`, `render` and `flip` have `frame`; `havok` has `logic` or
`frame`; `step` has `havok`. A new frame closes the sections of the frame
before. The first thread that enters a frame is the owner. The marks of the
other threads do nothing. The scope of C++ (`MainSplitScope`) ends on each
return path.

Lines. One line prints at the end of a frame that ends one second of host
time or more after the last line. The first frame only starts the second.

```
[mainsplit] frames=24 havok=24 steps=30 flips=24 wall_us=1002132 frame=1002100/625200 logic=204000/146900 havok=146400/115200 step=150000/131700 render=487400/302900 flip=31000/24 tid=348
```

The line above is an example of the format, not a measurement. `frames`,
`havok`, `steps` and `flips` are the closes of each section in the second.
`steps` divided by `havok` is the number of world steps per Havok entry of the
frame. `wall_us` is the length of the second. `tid` is the owner thread.

Cost. About 9 clock readings per frame at 1.25 ticks per frame: one reading
of the monotonic clock and one of the CPU clock of the thread at each enter
and each leave. Windows reads `QueryPerformanceCounter` and `GetThreadTimes`.
Linux reads `clock_gettime` with `CLOCK_MONOTONIC` and
`CLOCK_THREAD_CPUTIME_ID`, the calls of the vendor tree, and prints the kernel
tid of the thread. The CPU time has the resolution of the host. Risk. The flip
mark is in
a unit of `vendor/ps3recomp`. `src/motorstorm/native_world.cmake` gives that
unit the compile definition `MOTORSTORM_MAIN_SPLIT=1` and the include path of
`src`. A build of the runtime without this project compiles the unit without
the marks.

Check: `python scripts/check_main_split.py`. The fixture of
`scripts/fixtures/main_split_fixture.cpp` with
`scripts/fixtures/main_split_fixture_flip.c` rides the frames of two seconds
with a fake clock. The modes `off`, `off with 0` and `on` pass. `reject value
2` and `reject empty value` print the message. The C file without
`MOTORSTORM_MAIN_SPLIT` builds and counts no flip. The mutants `switch on by
default`, `bad value accepted`, `line before one second`, `second not reset`,
`line start not moved`, `render under the logic`, `step under the frame`,
`havok under the logic only`, `frame keeps the sections open`, `closes not
counted`, `section time not summed`, `enter of another thread counts`, `leave
of another thread closes`, `leave closes nothing`, `line at a flip outside a
frame`, `scope does not close`, `state per translation unit` and `switch not read`
must fail a mode. Each mark removed from a hook of the fixture must
fail the on mode. The call sites in the five files are `pending` or `applied`.
The mutants of the call sites must fail the audit.

Measured result: no ride has the line on this commit.

### Parts of the render record (MS_RENDER_SPLIT)

Problem (issue 333). The `render` section is the largest CPU part of the race
frame on the Deck: 6.3 ms of the 17 ms of the main thread in ride 997, 8.1 ms
in ride 40. The `[mainsplit]` line does not say how much of it is lifted guest
code and how much is host code or a wait.

Change. `MS_RENDER_SPLIT=1` prints one `[rendersplit]` line after each
`[mainsplit]` line. The parts need `MS_MAIN_SPLIT=1`. Without it a hook of a
part costs one load and one branch. An unset value or 0 switches the parts
off. A value other than 0 or 1 prints
`[rendersplit] MS_RENDER_SPLIT must be 0 or 1, got '<value>'; the parts are off`
and switches them off. The launcher has no option: set the environment
variable.

Parts. A part is host code that runs inside the `render` section of the owner
thread. The parts do not overlap: the time of a part inside another part
belongs to the inner part. `guest` is the `render` section minus the five
parts: lifted guest code and the PPU runtime. A part has the wall clock only.

| Part | Guest code of the part | Hook of the host code |
|---|---|---|
| `shadow` | `ShadowMapModule::GenShadowMap` 0x00259880 and `RenderList::Render` 0x00778E08 through the bindings of the native shadow pass producer | `native_shadow_pass_scope` and `native_shadow_pass_list` in `src/motorstorm/shadow_pass.cpp` |
| `bindauto` | `Technique::BindAutoParams` 0x007BC040 through its binding, in each mode of the module | `native_bind_auto` in `src/motorstorm/bind_auto.cpp` |
| `wait` | the wait for a job marker, with its poll loop and its `cooperate` | `motorstorm_job_marker_wait` in `src/motorstorm/job_wait_adapter.cpp` |
| `hle` | the HLE calls of the guest | `ps3_hle_call` in `vendor/ps3recomp/runtime/ppu/ppu_hle.cpp` |
| `host` | the FIFO walker on the calling thread and the guest handlers that the pump delivers | `ppu_gcm_pump` and `cellGcm_with_fifo_boundary` in `vendor/ps3recomp/libs/video/cellGcmSys.c` |

The hooks of `shadow` and `bindauto` exist only in a build with the options of
`scripts/project.py build`: `--native-shadow-pass 1` and `--native-bind-auto`.
The hook of `wait` is in a default build (`--native-job-wait`). A binding that
is not in the build gives its part 0: that time stays in `guest`. The mode `off`
of the two modules still passes through the hook, so a ride with the modes `off`
measures the lifted code of the parts. A wait with no part stays in `guest`: the
read of a CPU surface (`cpu_surface_request` in
`vendor/ps3recomp/libs/video/rsx_cpu_surface.inc`). `RSX_CPU_SURFACE_PROFILE=1`
prints one line per request of that read.

Rule of the parts. A hook starts a part only when the main split is on, the
`render` section is open, the thread is the owner and fewer than
`MS_PART_DEPTH_MAX` (8) parts are open. Otherwise the token is 0 and the hook
does nothing. A part that is still open ends with its `render` section. The
C++ scope (`MainSplitPart`) ends on each return path. A unit of C uses the
token: `main_split_part_enter` gives it and `main_split_part_leave` takes it.

Lines. One line prints after each `[mainsplit]` line. `frames` is the closes
of the `frame` section in the second. `render` is the `render` section of that
second. The values are the sums of the second.

```
[mainsplit] frames=4 havok=0 steps=0 flips=0 wall_us=1097900 frame=2750/2270 logic=0/0 havok=0/0 step=0/0 render=2600/2200 flip=0/0 tid=1
[rendersplit] frames=4 render=2600/2200 shadow=270,4 bindauto=120,3 wait=520,4 hle=150,5 host=70,2 guest=1470 tid=1
```

The lines above are the output of the fixture, not a measurement. `render` is
the pair `wall_us/cpu_us` of the `render` section. A part and `guest` hold the
wall time of the second. A part is followed by the number of its closes in the
second. The microseconds of a field divided by `frames` give the time of a
frame. The parts have no CPU time. Wall minus CPU of the `render` section is
the time of the main thread off the CPU in the section, the parts included.

Cost. One reading of the wall clock per hook that starts a part and one per
close, and one thread check per hook that does not start a part. The hook of
`bindauto` runs once per call of `Technique::BindAutoParams` (1000 to 3800
calls in a race frame, 55 in a menu frame) and the hook of `hle` runs once per
HLE call. A part reads no CPU clock. The first version read the CPU time of
the thread two times per part. That cost changed the frame that the line
measured (Measured result).

Risk. The marks of `hle` and `host` are in units of `vendor/ps3recomp`.
`src/motorstorm/native_world.cmake` gives `cellGcmSys.c` and `ppu_hle.cpp` the
compile definition `MOTORSTORM_MAIN_SPLIT=1` and the include path of `src`. A
build of the runtime without this project compiles the units without the marks.

Check: `python scripts/check_render_split.py`. The fixtures
`scripts/fixtures/render_split_fixture.cpp` (C++17) and
`scripts/fixtures/render_split_fixture_c.c` (C11) ride the frames of the
fixture of the main split with a fake clock and share one state object. The
modes `off`, `off with 0` and `on` pass. `reject value 2` and `reject empty
value` print the message. `main split off` prints no line. The 20 mutants of
the header (the switch, the enter rules, the exclusive time, the close at the
end of the render section, the line, the state per translation unit) must fail
a mode or the link. The 2 text mutants (a reading of the CPU clock in the enter
or in the leave of a part) must fail the audit. The 26 mutants of the call
sites in the six files and the 3 mutants of the workflow step must fail the
audit.

Measured result (2026-12-18, Deck, build cand32, 19 rides with
`MS_RENDER_SPLIT=1` and 950 race windows; the parts had the CPU clock then).
One reading of the CPU clock of the thread costs about 22 us on the Deck. The
regression of the frame time outside the `logic` section is 7.67 ms + 46.9 us x
timed hooks of the frame (R2 0.997). The own time of `bindauto` is 22.07 us per
call (R2 0.999). A race frame has 1000 to 3800 timed hooks. The race frame took
128 to 180 ms (5 to 8 frames per second). Probe R on cand32 (bind-auto `off`,
memory copy 0, no present limit) gave a race frame of 33.0 ms with
`MS_MAIN_SPLIT=1` and `MS_RENDER_SPLIT=0` (ride R2) and 142.7 ms with
`MS_RENDER_SPLIT=1` (ride R3): the parts cost 110 ms per frame there. The
rides without the parts on the builds cand28 and cand31 took 29 to 31 ms. The
menu frame took 20.4 ms against 16.7 ms. The tick plan of the slow frame ran 4
to 6 steps per frame, so `logic` took 42 ms per frame against 14 ms. The mode
`off` of `MS_NATIVE_BIND_AUTO` costs the same: the hook is in every mode. The
parts with the wall clock only have no ride on this commit.

## Physics fidelity test

The reference. There is no PlayStation 3. The reference is the lifted game
code itself under the console cadence: one 1/30 s tick per frame, 30 updates
per second, every native replacement off. Two classes of defects exist. The
Deck presents 25 frames per second with the plan 1,1,1,2, so the per-frame
game logic and the ragdoll drive run outside that cadence. And a native
replacement can change a physics result. This test measures both classes.

`MS_TICK_PATTERN=<list>` (default off), for example `1` or `1,1,1,2`. With it
`planFrame` takes the ticks of each frame from the list, cycling, and the
wall time does not take part in the plan: `frameUs` is ticks x tickUs,
`droppedUs` is 0, and `firstSeconds` and `tickSeconds` are one tick of the
time rate. The simulation is then a function of the inputs and the pattern,
not of the frame time. The switch needs `MS_FRAME_TICKS=1` and
`MS_PHYSICS_HZ=30`. Another state stops with an error that names the switch.
A 0 in the list and a value above 8 are refused. An empty value is the switch
off. The first plan prints one line `[physics] pattern=1,1,1,2`. Source:
`src/motorstorm/physics_clock.h`.
The launcher sets the switch with `--tick-pattern 1` (an empty value removes
the switch from the environment) and stops before the launch when
`--physics-hz 30` or `--frame-ticks 1` is missing.

`MS_FIDELITY_LOG=1` (default off). After each tick of the world step
(`advanceWorld` and `advancePlannedWorld` of `src/motorstorm/vehicle_step_log.cpp`)
the Havok wrapper prints the state of the tick with raw floats (`%.9g`), so
that the compare is exact:

- `[fid] k=<tick> h=<hash>`: the tick and FNV-1a 64 over the raw bytes of
  the fields of the lines below, in their order.
- `[fidv] k= id= px py pz qx qy qz qw vx vy vz wx wy wz`: one line for each
  vehicle of the vehicle batch (each active slot of the vehicle system:
  player and AI). The position is in m. The orientation is the quaternion of
  the rotation matrix of the body. The linear velocity is in m/s and the
  angular velocity in rad/s.
- `[fidb] k= id= ch= b0 b1 b2 b3`: one line for each rider, a Character on a
  vehicle of the batch. `b0` and `b1` are the mid bone and the end bone of
  the first arm, `b2` and `b3` those of the second arm, in the pose, in m.
  The Havok wrapper collects the riders when `Character::IKFixUp` (0x236920)
  runs inside the world step. The word +0x310 of the Character is the EID of
  its vehicle: the driver entry with that EID (`+0x78`) names the vehicle
  (`+0x7C`). The lines are the same with `MS_ARM_TRACE` off and on.
- `[fidc] k= px py pz dx dy dz`: the chase camera after its last update.
  [INFERENCE] `px py pz` is the second spring of the camera (`+0x3D0`) and
  `dx dy dz` goes from there to the look target (`+0x3C0`).

`k` is 0 at the first tick after the `[dt5] countdown end` line: the frame
wrapper (`src/motorstorm/frame_time.cpp`) sets the tick counter to 0 there
and the Havok wrapper takes one count for each tick. With the pattern the
countdown takes the time of the plan (section Frame time with whole ticks,
Countdown), so [INFERENCE] GO has the same `k` in each ride. The lines come
from one thread-local buffer: there is no heap allocation per tick. Source:
`src/motorstorm/fidelity_log.h`. The launcher sets the switch with
`--fidelity-log 1`.

Compare. `python scripts/fid_compare.py RUN_A RUN_B
[--align go|countdown|block] [--pos-m 0.001] [--speed-m 0.001] [--deg 0.01]
[--dead-m 0.002 0.01] [--brief] [--json FILE]`. A run is a folder that holds
`native.err`, or a file. The tool uses the last block of each log (the ticks
after the last `[dt5] countdown end` marker) and aligns the two runs in one
of three modes. `go`: `k` is 0 at GO, the first tick of the last block at
which the median speed of the vehicles is above 0.2 m/s. `countdown`: `k` is
0 at the countdown end before the race. `block`: `k` as logged. Per field
group (vehicle position in m, vehicle speed in m/s, vehicle orientation in
degrees, rider bones in m, camera in m) the tool prints the maximum and the
mean absolute difference, the first `k` above the limit and the count of the
equal ticks. The chaos report prints the largest difference over the 80
ticks before GO, the difference over the 10 ticks before GO, the position
difference of each vehicle at GO, the growth of the mean difference per tick
(least squares of log10 over GO+3 to GO+30) and the first ticks at which the
mean difference passes 0.01 m, 0.1 m and 1 m. Per run it prints one jitter
summary line and one jitter table per dead band: the sign reversals of the
second difference per 100 ticks for each vehicle position component and each
rider bone component, in m. `python scripts/fid_compare.py --test` runs ten
cases with authored logs.

Matrix of the runs on the Deck:

| run | switches | result read |
|---|---|---|
| T0 determinism | `MS_TICK_PATTERN=1`, `PAD_SCRIPT_CLOCK=plan`, `MS_RNG_PIN_AT_COUNTDOWN=1`, two rides, same exe and the same pad script | the two logs are equal tick by tick (section Input clock by the plan) |
| T1 cadence | `MS_TICK_PATTERN=1` against `1,1,1,2`, and against the measured plan (switch off) | the deviation per tick and the jitter tables |
| T2 native replacements | `MS_TICK_PATTERN=1`, each switch on against off: `MS_NATIVE_VEHICLE_UPDATE`, `MS_NATIVE_VISIBILITY_BATCH`, `MS_NATIVE_PARTICLE_KERNEL`, `MS_ARM_RAGDOLL_DT_PLAN` | bit-identical for a module that must not change physics |

Check: `python scripts/check_frame_time.py` runs `scripts/fixtures/physics_pattern.cpp`
with `physics_clock.h` and `scripts/fixtures/fidelity_log.cpp` with
`fidelity_log.h`, then one text mutant of a header at a time. The pattern
fixture covers the list `1`, the list `1,1,1,2`, the wall time that does not
take part, the plan of the switch off against the wall-time planner, a 0, a
value above 8, the switch without the clock, and the one pattern line.
`python scripts/check_vehicle_step_log.py` runs the Havok wrapper with the
pattern `1` and the fidelity log (case `fidelity log`): the frames 2, 3 and
4 run one tick each, with the tick numbers 7, 8 and 9, and the lines hold
the two vehicles with a body. The cases `fidelity riders in the step` and
`fidelity riders, arm trace` run `IKFixUp` inside each world step, with
`MS_ARM_TRACE` off and on: each tick prints the rider of the car and the
rider of the bike, and a rider whose vehicle is not in the batch prints no
line.

### Input clock by the plan and seed pin at the countdown start

Two rides with one profile do not give equal logs for three reasons. The
menu driver sends its presses at wall-clock times (`scripts/menu_replay.py`
and `scripts/race_restart.py` use `time.monotonic()`), so the race starts at
a different tick of each ride. `PAD_SCRIPT` fires its events at wall-clock
seconds from the first pad poll (`GetTickCount64()` in
`vendor/ps3recomp/libs/input/cellPad.c`). And `main` seeds the random
generator of Evolution once (`ppu_recomp.cpp_000.cpp` lines 3895 to 3900:
`GetHiResTime_Ticks` 0x0067319C, then `evo::math::SeedRandomNumberGenerator`
0x0067A8BC), so the generator starts a race with the state after the draws
of the menu and of the races before.

`PAD_SCRIPT_CLOCK=plan` (default `wall`) puts `PAD_SCRIPT` on the clock of
the plan. With `wall` the script is unchanged: `<sec>:<mask>,...` at
wall-clock seconds from the first poll. With `plan` each event is
`@<field>=<n>[,r=<race>]:<mask>[:<hold>]` and fires on the first pad poll at
or after the tick `n` of its field:

- `k=<n>`: tick `n` of the race block, the `k` of the `[fid]` line. The
  clock reads `k` after the tick with that number ran. `k=0` fires in the
  frame of GO, also before the first tick of the race.
- `c=<n>`: tick `n` of the countdown. The clock reads 1 after the first tick
  of the countdown ran.
- `f=<n>`: frame `n` of the plan, counted from the first frame that the
  frame wrapper plans. Use it in the menu. The receipt of `PAD_FILE` prints
  the frame of its poll.
- `r=<race>`: only in race `<race>`. The count starts at 1 with the first
  countdown of the process. An event without `r` fires in each race.
- `<hold>`: the number of ticks of the same field that the button stays
  pressed. The default is 1. The hold ends when the field has no value: at
  the countdown end for `c`, at the countdown start for `k`.

The clock is on only with `MS_FRAME_TIME=1`, `MS_PHYSICS_HZ=30` with
`MS_FRAME_TICKS=1`, and `MS_FIDELITY_LOG=1`: the frame wrapper must plan
its frames, and `k` is the counter of the `[fid]` lines. The launcher sets
these with `--physics-hz 30 --frame-ticks 1 --fidelity-log 1`. The clock is
on from the first planned frame of the process, with a `MS_TICK_PATTERN`
and with the measured plan. Without them the pad prints one line
`[cellPad] PAD_SCRIPT plan: the plan clock is off; no event fires` and
`PAD_FILE` stays available. The pad reads the clock through one hook,
`motorstorm_plan_clock()` in
`vendor/ps3recomp/include/ps3emu/plan_clock.h`. `src/motorstorm/frame_time.cpp`
provides the hook. The default of the runtime
(`vendor/ps3recomp/libs/input/plan_clock_weak.c`) returns -1. The lines of
the pad are `[cellPad] PAD_SCRIPT plan: <n> event(s)` and
`[cellPad] PAD_SCRIPT plan k=30 race=1 press 0x0200`. A malformed event
prints `[cellPad] PAD_SCRIPT plan: event <n> is malformed; PAD_SCRIPT is
off`. These events are malformed: a field that is not `k`, `c`, `f` or `r`,
two time fields, a value below 0 for `k` or below 1 for `c`, `f` and `r`, a
mask of 0, a hold below 1, and a character after an event. The launcher
sets the three switches with `--pad-script "<events>"`,
`--pad-script-clock plan` and `--rng-pin-at-countdown 1`, and records them.

Pattern and measured plan. With `MS_TICK_PATTERN=1` each frame plans one
tick, so each event fires at the same tick in each ride of one build: the
events are wall-deterministic. With a list that has a frame of two ticks or
more, and with the measured plan (no pattern), the pad can poll after the
counter has stepped over the value of an event. The event then fires at
that poll, one or more ticks after its value. With a pattern that step is
the same in each ride. With the measured plan the plan takes the frame time
of the host, so the step can differ between two rides. There `@c` and `@k`
count the ticks from the countdown start and from GO, so they fire after a
fixed number of ticks, within that step. `@f` counts the frames of the
process, and that count follows the frame pacing of the host: `@f` is not
repeatable between rides.

`MS_RNG_PIN_AT_COUNTDOWN=1` (default 0). At each countdown start (the state
of `GAMEFLOWMANAGER` goes from Load to Countdown, section Frame time with
whole ticks, Countdown) the frame wrapper calls the lifted
`evo::math::SeedRandomNumberGenerator` (0x0067A8BC,
`ppu_recomp.cpp_003.cpp` line 77010) with the seed of `PS3_TIMEBASE_PIN=1`.
The time base pin holds the time at 79800000 ticks (`LV2_TIMEBASE_PIN_BASE`
in `vendor/ps3recomp/runtime/syscalls/sys_timer.c`) until the first guest
frame, so `main` passes the low word 79800000 and the high word 0. The
wrapper passes the words in r3 and r4 with the TOC of the game in r2, and
puts r2, r3, r4 and r9 back after the call. The line
`[dt5] rng pin race=<n> seed=0000000004C1A6C0` shows each call.

State that a race takes from the wall time and from the race before. The
generator is one part. The compare of two rides with one profile
(`PS3_TIMEBASE_PIN=1`, `MS_TICK_PATTERN=1`, Deck, 2026-12-17 19:25 and 19:27
UTC) shows these other parts:

- The 15 vehicles are bit-identical at the placement on the grid and for the
  first 150 ticks after it.
- The countdown starts 152 ticks after the placement in one ride and 401
  ticks after it in the other, because the load takes the wall time. At the
  first tick of the countdown the vehicles differ: position up to 6.1e-5 m,
  quaternion up to 1.0e-2 (AI vehicles 00F0C101 and 00F0C105), speed up to
  2.1e-3 m/s. The differences at GO are the same.
- The arm bones of some AI riders differ from the third tick after the
  placement (0.02 m to 0.03 m, 0.1 m after 150 ticks). The camera line
  differs at each tick. [INFERENCE] An animation and the camera run on the
  wall time or on the frame count.
- The restart places the vehicles two ticks before the countdown start. The
  pin is after the placement.

So the pin gives the same draws to each race. [INFERENCE] Equal `[fid]` lines
for 600 ticks need also a countdown start at the same tick after the
placement. The gate of two rides is
`python scripts/fid_compare.py RUN_A RUN_B --align block`.

The pause menu stops the plan: the main timer is paused and the fields `f`
and `k` stop there. So no event of the plan can time Continue and Restart
after a pause. The driver keeps these two presses behind their screens. Set
`race_restart.pause_by_script` to `true` in the profile when the pad script
presses START (`@k=<n>:0x0008`). Then `scripts/race_restart.py` does not
press START. It waits for the Continue screen, then sends Continue and
Restart through `PAD_FILE`.

Limits. The section above shows that two rides do not give equal `[fid]`
lines with these two switches alone. The load between the grid placement and
the countdown start takes the wall time, so the countdown starts 152 ticks
after the placement in one ride and 401 ticks after it in the other. [INFERENCE]
The vehicles settle on the grid during that phase, so the lean at the first
countdown tick differs (quaternion up to 1.0e-2). The arm bones of some AI
riders and the camera differ from the third tick after the placement and
carry the difference through the countdown. The `f` values of the menu
presses differ from ride to ride until a calibration ride prints them: the
frames of the menu are wall-clock frames. So the first ride with plan-timed
input is a calibration ride ([OPERATIONS.md](OPERATIONS.md), section Race
input on the clock of the plan).

Check: `python scripts/check_plan_input.py` builds the real `cellPad.c` with
`scripts/fixtures/plan_pad_harness.c` and a fake plan clock. The eleven modes
cover the script text, the fire tick, the race filter, the end of a hold,
the counters of the measured plan (a frame without a tick holds `c`, the
frame of GO counts one tick), the clock that is off and the clock that
comes late, the receipt of
`PAD_FILE` with the clock, a wrong value of the switch, and the wall clock
with and without `PAD_SCRIPT_CLOCK`. Fifteen malformed scripts must print
the malformed line. The text audits cover the header and the default of the
hook, the hook and the seed pin in `src/motorstorm/frame_time.cpp`, the
launcher, the receipts of `scripts/native_pad.py`, and the seed against
`sys_timer.c`. With `--generated DIR` the script also compares the lifted
body of the seeder and the call in `main`. `python scripts/check_frame_time.py`
runs the hook of `src/motorstorm/frame_time.cpp` in its fixture with the
pattern, with the measured plan (frames of 70000 us and 25000 us), without
the log, without the wrappers and with `MS_FRAME_TICKS=0`: the clock is on
from the first planned frame in the first two arms and is off in the other
three.

### Load hold of the intro (MS_LOAD_HOLD_TICKS, MS_LOAD_HOLD_UNTIL)

The wait between the grid placement and the countdown is `GAME_MODE_INTRO`,
state 9 of `GAMEFLOWMANAGER`. It is not `INIT_COUNTDOWN` (state 12).
`GAMEFLOWMANAGER::onMsgUpdate` (0x390BD4) runs one state step per call. INTRO
stays while `CameraSystem::CurrentCameraIsAtEndOfPath()` (0x1ECB98) returns
0 and the skip byte at GAMEFLOWMANAGER + 0xAE is 0 (0x392028 to 0x39203C).
The exit (0x392044 to 0x392074) writes 1 to the byte at + 0x6C, 10 to the
state word at + 0x68, 0 to the skip byte and 1 to the byte at CameraSystem
+ 0x900. `INIT_COUNTDOWN` lasts one call. It leaves when the byte at
GlobalVars + 0x209 is 0 (0x391E0C). `MotorStorm::Update` (0x4EBD84) writes
that 0 once per process, ten updates after `MotorStorm::Finalise`
(0x4EB698). No write of that byte ends a load. [INFERENCE] The path of the
intro camera takes the time of the host: the two rides of the section above
start the countdown 152 and 401 ticks after the placement, and INTRO ends
two calls before the countdown.

`MS_LOAD_HOLD_TICKS=<n>` (default off) holds the end of INTRO in the host.
The wrapper of `onMsgUpdate` (`motorstorm_countdown_time` in
`src/motorstorm/frame_time.cpp`) reads the four values before each call. A
call that leaves INTRO puts them back when the plan tick is before the
release tick. base is the plan tick of the call that enters INTRO (the
store of 9 at 0x391704). The plan tick is the counter of the `[fid]` lines
(`MS_FIDELITY_LOG=1`), so the hold needs that log. The guest writes the four
values again at its next call, so the hold loses no write: the exit that
stays is an exit of the guest. `src/motorstorm/load_hold.h` holds the rule.
The release tick has two forms:

- `MS_LOAD_HOLD_TICKS=<n>`: base + n. The form makes the length of INTRO
  equal in two rides.
- `MS_LOAD_HOLD_UNTIL=<tick>` (default off): the plan tick `<tick>`. The form
  does not depend on the entry into INTRO.
- With both switches: the larger of base + n and `<tick>`.

When the guest leaves INTRO at the release tick or later, nothing is
delayed. An unset switch and 0 are off: the wrapper does not read. Each end
of INTRO prints one line to stderr:

```
[loadhold] signal_tick=20 release_tick=40 held_ticks=20 state=10 until=0 entry_tick=10
```

`signal_tick` is the plan tick of the first exit of the guest.
`release_tick` is the tick of the exit that stays. `held_ticks` is their
difference. `state` is the state after that call. `until` is the value of
`MS_LOAD_HOLD_UNTIL`. `entry_tick` is the base. `POST_INTRO`,
`INIT_COUNTDOWN` and `COUNTDOWN_321` follow in the next three calls.

A restart of the race goes from `PRE_INTRO` to `POST_INTRO` without INTRO
(the mode lines of `native.log` after `GAME_MODE_PRE_RESTART_RACE`), so the
switches do nothing there. The restart places the vehicles two ticks before
the countdown start.

The hold runs with and without `MS_FRAME_TIME`. The launcher sets the
switches with `--load-hold-ticks <n>` and `--load-hold-until <tick>`. Each
value must be 0 or more. A value of 1 or more requires `--fidelity-log 1`
and a matching `--frame-time` build, as for `--rng-pin-at-countdown 1`. The
launcher records each switch in the environment of the run.

Equal rides. Plan ticks run during INTRO (cand32 ride: `ticks=90` at the
countdown start; the two rides above: 563 and 814), so the vehicles settle
for a number of ticks that differs between two rides. `base + n` keeps the
length of INTRO equal. It does not keep the number of ticks since the
spawn of the vehicles equal, when the entry into INTRO is at a different
plan tick in the two rides. The absolute form makes two rides equal when the
spawn of the vehicles is at a fixed plan tick. [INFERENCE] A pad script on
the plan clock (`PAD_SCRIPT_CLOCK=plan`) puts the input that starts the race
at a fixed tick of the plan. So use the absolute form for two rides with a
plan-timed pad script. Take `<tick>` above the largest `signal_tick` of the
rides, so that each ride is held.

Limits. [INFERENCE] The audio of the load end and the camera cut follow the
time of the host. They can still differ between two rides. No ride with a
switch ran at the time of this section.

Check: `python scripts/check_load_hold.py` builds
`scripts/fixtures/load_hold_harness.cpp` with `src/motorstorm/load_hold.h`
on a fake guest memory. The sixteen modes cover both switches off, the value
0 of each switch, an exit before base + n, an exit at base + n, an exit after
base + n, a second race with INTRO and a plan tick that starts again, a
restart without INTRO, the skip byte, an entry that the wrapper did not see,
an exit outside the wrapper, the absolute form alone, the absolute form with
a later exit of the guest, both switches with the later form, and the text of
the switches. A bad value of a switch stops the harness with its message.
Each mutant of the header must fail a mode or the build. The text audits
cover the wiring in `src/motorstorm/frame_time.cpp`,
the launcher, the step `Load hold ticks (MS_LOAD_HOLD_TICKS)` of the two jobs
of `source-audit.yml` after `Input by the plan clock (PAD_SCRIPT_CLOCK)`,
the adjacency in `scripts/check_update_per_tick.py`, this section and the
switch page. `--generated DIR` also compares the lifted code of the exit of
INTRO, of the entry into INTRO, of `INIT_COUNTDOWN` and of the writers of
the byte at GlobalVars + 0x209. `--old-tree DIR` runs the text audits on the
files of another tree. The text of `959a6363` has no `MS_LOAD_HOLD_UNTIL`
and the text of `71d736f2` has no switch, so those runs exit with 1.
