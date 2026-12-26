# Checked shader disk cache

Race-start compilation can hold the renderer long enough for a guest GPU wait
to expire. This cache reuses successful FXC output without changing source,
compile flags, draw order or pipeline-state identity.

RSX_SHADER_DISK_CACHE=0 disables disk reuse. With no override the cache uses
LocalAppData/ps3recomp/shader-cache-v2; an explicit local directory selects another
cache. This preserves the validated R48 default. Failure to initialize or write
is a miss, and the first attempted store failure reports its path, stage and
Win32 error once. Explicit disablement stays quiet.

Version 2 keys include the exact source, source name, entry, target, both flags
and SHA256 of the DLL containing the loaded D3DCompile export. The executable's
import thunk is rejected. Every read checks the complete key, file lengths,
DXBC bounds and payload SHA256. Missing, damaged, stale or incompatible entries
fall back to original compilation. Stores use unique temporary files and a
same-directory replacement; reader/removal/replacement operations share a lock.
Directory recreation preserves the reparse-point refusal. There is currently
no total directory quota; per-entry limits are 1 MiB source and 16 MiB bytecode.

The renderer coordinator owns disk access, bytecode caches and PSO creation.
A PSO rejection involving disk-origin bytecode invalidates those entries,
compiles the affected original sources and retries once. Device loss and
out-of-memory do not trigger that retry. A disk-loaded VS retains its original
HLSL within a 32 MiB budget; when that source cannot be retained, the disk blob
is refused and compilation proceeds normally.

Run the authored Windows checks with Python and a configured Windows compiler:
python tests/check_shader_pipeline.py --cc clang-cl in the runtime, or
python scripts/check_shader_pipeline.py --cc clang-cl in the curated game.
They cover exact keys, compiler changes, corrupt entries, concurrent replacement,
a 65 MiB authored executable and a distinct executable sharing one compiler,
once-only failure logs, quiet disablement, actual coordinator provenance and
PSO recovery, and deliberately broken import-thunk/integrity/recovery controls.
The complete backend translation unit is checked. No game inputs are required.
The runtime exposes this through its Windows CTest suite as well.

These tests establish storage/recovery behavior, not a native game deadline or
minimum FPS. The prior R48 owner runs motivate this port; the new public source
candidate still requires owner acceptance. Readable-span caching and unrelated
renderer fixes are outside this change.

## Only sampled textures are inputs of a program

A texture unit stays bound until the title sets it again, so a draw can carry
cube, volume, texel-space or aliased textures that its program never samples.
The renderer reduces these masks to the units that the microcode samples
(rsx_fp_texture_units, one walk per program) before it derives the HLSL text and
the pipeline key. Without this, each such leftover gave the same program another
text, another compile and another pipeline. Cached entries of the former texts
stay valid but unused.

## Programs compiled while the title loads

RSX_SHADER_PREPARE=1 compiles fragment and vertex programs before their first
draw. It is off by default, it needs the disk cache, and each build with the native frame
time has it. No launcher flag sets it.

The game reads all shaders of a track, a vehicle or a menu while it loads them
(Shader::Variant::Program::Read, 0x7A8B58), in its own "SHO" format. The hook in
src/motorstorm/fragment_prepare.cpp takes the microcode and the shader-control
word of each loaded program. The format does not say which samplers are cube or
volume textures, so the hook knows them by the hash of their names. With
RSX_DEPTH_TEXTURE=1 it also passes the view of the shadow map (shadMap). All of
this goes to rsx_shader_prepare_fragment(). Low-priority workers (the count of
rsx_fxc_default_threads) translate and compile each different program once and
store the bytecode in the disk cache. The workers never touch the bytecode
cache of the renderer, a PSO or the device. At the first draw the renderer finds
an ordinary, fully checked disk entry. If a worker is compiling that same text
at that moment, the renderer waits for it instead of compiling it again.

A vertex program goes to rsx_shader_prepare_vertex() with the store slot it is
linked for. Its text depends on nothing else, so each loaded one is found. The
renderer and the workers make the text with one function (vp_renderer_text), and
the decompiler keeps its working state per thread.

The HLSL text of a fragment program also depends on draw state that the loader does not know: the
alpha test, texel-space coordinates, render-target aliases and depth textures
other than the shadow map. Such a variant compiles at its first draw, as before.

RSX_SHADER_CACHE_STATS=1 writes a [SHADERPREP] line for each program that still
compiles at a draw, with its time and the draw state. A line with the totals
appears each time the queue is empty.

## Translated texts kept in memory

RSX_FP_TEXT_STORE=1 keeps the HLSL text and the bytecode of each translated fragment
program in memory. It is off by default. A pipeline miss needs the text again: another
blend state, write mask or vertex program gives another pipeline, and the disk cache is
keyed by the text. Translating a program takes milliseconds of the renderer thread, and a
scene that shows many new surfaces at once has many misses in one frame.

The workers of RSX_SHADER_PREPARE=1 put each program into the store
(rsx_fp_text_store.h) while the title loads it, and the renderer adds its own
translations. An entry is found by the structural hash, the export bits of the shader
control word, the cube and volume units and the depth view, and is used only if the
instruction words are equal. The inline constants are not part of the text: the renderer
reads them from the program of the draw. The kept bytecode is used only if nothing
rewrites the text (alpha test, texel-space coordinates, aliases). The store holds at most
2048 programs and 96 MiB; the oldest leave first.

RSX_FP_TEXT_STORE=verify translates each program anyway and compares text, constants and
bytecode. The [FPTEXT] line gives the counts. With RSX_SHADER_CACHE_STATS=1 a
"[FPTEXT] miss" line names each program that was not found, and what is kept of it.

The translator itself writes its text with rsx_fp_format.h, a replacement of snprintf for
the few conversions that it needs. The text is the same.

## Compile-only workers and prefetch

RSX_FXC_THREADS defaults to min(8, logical processors minus one), matching R48.
One logical processor uses synchronous compilation. The valid override is
0..16; 0 disables the pool. Compile flags remain 0/0. This default reduces cold
race-start serialization while retaining an explicit synchronous fallback.

Workers receive complete deep-copied compiler inputs, and return only compiler
blobs. They do not read guest memory, modify renderer/disk caches or call D3D12
device functions. The pool bounds itself to 192 jobs, 16 MiB source and 32 MiB
completed blobs. Exact source/name/entry/target/flags comparisons resolve hash
collisions. Failed compilation or capacity refusal uses the synchronous path.
The renderer claims results and creates PSOs in the original draw order.

The existing view-resolution walk queues compile-only work. A second owner
walk creates any missing PSOs after the views are resolved and before command
replay. Speculative mode is scoped to one owner helper call, so an early frame
exit cannot leave it enabled. Prefetch cannot insert a failed/negative PSO or
create a PSO. It can warm successful bytecode. A 4096-slot/16 MiB exact-key table
bounds duplicate suppression; full/oversized keys never suppress work.

The combined fork still emits literal fragment constants, so its prefetch
identity includes the original program payloads. This curated game uses buffered
constants: canonical instruction bytes preserve inline-constant positions but
zero those payloads, and exact rewrite state (including alias masks/remaps,
dimensions and shader controls) completes the key. The existing 4096-byte
program admission limit and both decompiler ABIs are unchanged. Shader extent
and other renderer corrections require separate changes.

Shutdown stops new work and joins workers/claimants. A timed-out join retains
pool storage and immutable keys for any still-running callback; no device or
renderer state is passed to workers. Backend teardown may safely retain this
compile-only storage until process exit. No compiler deadline is guaranteed.

The standalone checks add real Windows worker ordering, lease/reclamation and
shutdown tests; actual coordinator callbacks with real FXC and an authored
owner/device spy; pool-disabled fallback; exact-prefetch collision/overflow
controls; and a wrong-owner negative control. The spy checks the actual owner
helper, while source checks bound the production worker callbacks and place the
prefetch exit before PSO creation. This is not a WARP/native race acceptance run.

The compile-only preparation pass and explicit owner-resolution walk run
independently of the optional legacy duplicate-lookup setting. In the curated
game, RSX_PSO_SINGLE_LOOKUP still defaults to 1; with the pool disabled it
continues to select replay-only lookup (0 retains the old extra prepass).
It cannot suppress required pool work. The integration fixture executes the
actual preparation/draw functions with the production default lookup and
worker settings, real FXC and an authored device spy. Restoring the former
consumer gate must fail the queued-work assertion. Disk storage is disabled
in that cold-source fixture to make a compile miss deterministic.
