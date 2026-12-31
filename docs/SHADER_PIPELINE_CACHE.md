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
Directory recreation preserves the reparse-point refusal. Wine shows a mount
point of the host as a reparse point, /home of a Steam Deck for example, so on
Wine the path may go through one. There is currently no total directory quota; per-entry limits are 1 MiB source and 16 MiB bytecode.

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
the files in memory (nine broken rules are rejected),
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
 time has it. Use `scripts/run.py --rsx-switch RSX_SHADER_PREPARE=1`.

The game reads all shaders of a track, a vehicle or a menu while it loads them
(Shader::Variant::Program::Read, 0x7A8B58), in its own "SHO" format. The hook in
src/motorstorm/fragment_prepare.cpp takes the microcode and the shader-control
word of each loaded program. The format does not say which samplers are cube or
volume textures, so the hook knows them by the hash of their names. With
RSX_DEPTH_TEXTURE=1 it also passes the view of the shadow map (shadMap). All of
this goes to rsx_shader_prepare_fragment(). Low-priority workers (the count of
 rsx_fxc_default_threads) skip duplicate jobs and put compiled programs
 in the disk cache. They do not use the renderer's bytecode cache, a PSO
 or the device. At the first draw the renderer checks the disk entry as
 usual. If a worker is compiling that same text
at that moment, the renderer waits up to two seconds before it checks the
cache again. After 6144 different programs, `[SHADERPREP] program limit=`
reports that the queue accepts no new programs. The renderer can still
compile at a draw. At shutdown the game drops queued work and waits up to
five seconds for the workers.

A vertex program goes to rsx_shader_prepare_vertex() with the store slot it is
 linked for. The renderer can reuse the result when it is ready. The
renderer and the workers make the text with one function (vp_renderer_text), and
the decompiler keeps its working state per thread.

The HLSL text of a fragment program also depends on draw state that the loader does not know: the
alpha test, texel-space coordinates, render-target aliases and depth textures
other than the shadow map. Such a variant compiles at its first draw, as before.

RSX_SHADER_CACHE_STATS=1 writes a [SHADERPREP] line for each program that still
compiles at a draw, with its time and the draw state. A line with the totals
appears each time the queue is empty.

## The files in memory (RSX_SHADER_PRELOAD)

The first open of a cache file in a session can take several milliseconds. The
file system reads its directory entry and the file, and a virus scanner may
look at it. The load happens on the render thread, in the frame that draws the
program for the first time. At a race start several programs come together.

RSX_SHADER_PRELOAD=1 (default off) starts a thread of low priority with the
cache. It reads every file of this compiler into memory, at most 4096 files and
64 MiB. A load then copies its bytes from memory and opens no file. It makes the
same checks as for a file: the complete key, the lengths, the DXBC bounds and
the payload SHA256. Bytes that fail a check do not answer, and the load reads the
file. A program that a file has, but memory does not, comes from the file too.

A store and a removal drop the image of their file, so a program that the driver
refused does not come back from memory. That holds as well when its file cannot be
deleted: the cache blocks such a file, and the preload does not enter it. A file that changed between its read and
its entry is not entered. One line reports the result:

    [SHADERPRELOAD] files=357 bytes=10874877 ms=414

Measured with the cache of MotorStorm (i7-12700K, 357 files, 10.9 MB): 0.41 s in
the first run of a test program, 0.02 s in the second one, and
0.018 ms for a load from memory.

## Pipelines of earlier sessions (RSX_PIPELINE_PRELOAD)

A cached program still needs a pipeline state object, and the driver makes that
one on the render thread, in the frame that draws with it for the first time.
One pipeline takes 0.05 to 0.1 ms when the driver has it in its own cache, and
much longer when it has not, for example after a driver update. The first picture
of a race needs several hundred at once.

RSX_PIPELINE_PRELOAD=1 (default off) makes the pipelines of earlier sessions at
the start, on a thread of low priority. It turns on the files in memory (above),
because it takes the bytecode from there.

- The recipe of a pipeline is a list of plain words: the SHA256 of its two
  programs, the input layout and every state field (rsx_pipeline_recipe.h). It has
  no pointer and no padding. A description that a recipe cannot hold, such as one
  with another shader stage, stays outside.
- The renderer asks the store with the recipe before it creates a pipeline. A
  hit is an equal recipe, never an equal guest address. A pipeline that is not
  ready yet is created as before: the renderer never waits for the thread.
- The recipes that draws asked for go to the file pipelines.rsx beside the
  programs, once a second and at the end. Each record carries a check sum. The head
  of the file names the format and the SHA256 of the root signature, and a list for
  another one is not used.
- At the next start the thread reads the list from its end, so the store holds
  the recipes that were used last: at most 3072 of its 4096 places, the others stay
  free for new ones. The recipes of the last session come first. A recipe leaves the
  list when no draw asked for it in 64 sessions, or when its program is not in the
  cache.

Two lines report the result:

    [PIPELINEPRELOAD] recipes=694 made=694 left=0 ms=180
    [PIPELINEPRELOAD] for draws: 690 ready, 12 created

python scripts/check_rsx_pipeline_store.py runs whole sessions on a D3D12 device
(WARP, or the graphics card with --hardware). The pipelines of the store must draw
the same picture as new ones. It covers damaged and torn lists, another root
signature, a program that is gone, old recipes, a full store and the references,
and it rejects 32 broken copies of the code.

Related work: sp00nznet/ps3recomp#932 by xuxinsss saves the cached blob of each
pipeline and gives it to the driver when a draw needs it.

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

## Translated texts kept in memory

RSX_FP_TEXT_STORE=1 keeps the HLSL text and the bytecode of each translated fragment
 program in memory. It is off by default. Use `scripts/run.py --rsx-switch RSX_FP_TEXT_STORE=1`.
 A pipeline miss needs the text again: another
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
2048 programs and 96 MiB; the oldest leave first. If the bytecode of a
stored text does not fit, the renderer keeps only the text. `[FPTEXT] limits`
shows the first full store, eviction or refusal. `[FPTEXT] programs=` gives
the counts once per second in the game window and at shutdown.

RSX_FP_TEXT_STORE=verify translates on a pipeline miss and checks saved text and
constants. Before pipeline creation it compares cached fragment bytecode with a
fresh FXC result. This includes memory and disk hits without saved bytecode.
The draw uses the fresh result. A new compile needs no second compile.
A pipeline hit skips these checks. `[FPTEXT]` gives the counts. With
RSX_SHADER_CACHE_STATS=1 a `[FPTEXT] miss` line names each missing program.
The store treats automatic export selection separately from explicit control bits.

With `1` or `verify`, a rejected cached fragment or a bytecode mismatch can
leave a locked file on disk. The cache refuses reads of up to 16 such keys
until it can remove or replace each file. A further distinct failure or an
unknown removal key stops **all disk reads** in this cache instance, including
vertex and unrelated shaders. Writes can continue. Replacement does not lift
this global stop. These restrictions do not survive a restart. Another process
can still read the old file. With the text store off, removal remains best
effort. If both stages come from disk and the vertex retry fails, the renderer
leaves the fragment caches intact in that mode.

The translator itself writes its text with rsx_fp_format.h, a replacement of snprintf for
the few conversions that it needs. The text is the same.
