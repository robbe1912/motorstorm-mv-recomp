# Setup and build

Developer tooling, not a ready-to-play distribution. The SPU stage recreates the embedded images 1-3 and job modules 210-219 from the named debug EBOOT, but **not** all 24 private images currently used. Firmware codecs and captured DSP modules need separate inputs/stages. An automated clean-clone boot has not been verified.

## Target and native architecture

The current diagnostic target is named-US debug `EBOOT_MSMVdbgUS.ELF` with authentic launch-US BCUS98137 PS3_GAME data (VERSION 01.00/FW 1.80). ELF SHA256: `3e68c72f8fbd6a30ef30d4535462cf70f1cc86d111f56574adb7dd2c255e0706`. BCES00006 Complete APP_VER 03.10 is a separate revision; do not mix generated trees or assume address/data compatibility. External original inputs remain at their configured paths and need not be duplicated.

The port is moving toward native x86 game operations, with translated code and interpretation retained for unreplaced work. [Native game operations](NATIVE_GAME.md) documents the hierarchy rewrite and its verified binding. Compatible host services include real host media decoding. Original binary patches, title-specific toolkit bypasses, fabricated assets or suppressed errors do not establish acceptance. The current fatal/resource evidence belongs to [Havok/reference](research/HAVOK_REFERENCE.md); pending work belongs in [GitHub issues](https://github.com/robbe1912/motorstorm-mv-recomp/issues).

## Dependencies

Windows x64; Visual Studio 2022 Build Tools Desktop C++/Windows SDK; LLVM/clang-cl, Ninja and CMake 3.20 or newer on PATH; Python 3.10+ and `python -m pip install -r requirements.txt`. The wrapper imports vcvars64 through vswhere. Supply an LGPL **shared** FFmpeg development distribution with matching `include/`, import libraries in `lib/`, DLLs in `bin/` (avcodec, avutil, swscale). D3D12/DXGI/D3DCompiler/DXGUID and Windows audio libraries are linked.

RPCS3 and Ghidra are optional research/reference dependencies, not the native runner. The asset-name audit requires an explicitly supplied RA/LZH reader; it is not bundled.

## Private inputs

Supply your own decrypted executable, matching PS3_GAME, firmware and keys where applicable. No acquisition service/payload is included. External paths work; originals need not be copied.

| Ignored location | Contents |
|---|---|
| `game/elf/`, `game/disc/` | Optional local original inputs |
| `game/private_keys/` | Private C headers and Python key JSON |
| `game/userdata/` | Isolated writable native HDD/save tree |
| `build/generated/named/ppu/`, `spu/` | Generated translations/registrations |
| `build/metadata/`, `build/spu-inputs/` | Loader data/extracted inputs |
| `build/native/`, `build/preserved/` | Current and preserved EXE/PDB |
| `temp/deps/`, `temp/runs/`, `temp/builds/` | Dependencies, captures and diagnostics |
| `temp/legacy/` | Local migrated history, tools and fixtures |

Also ignored: `config/local.json`. Generated registry source stays private even when named differently from spu_recomp.c.

## Private key interface

C builds require two user-supplied headers in `game/private_keys/` or `--keys-dir`:

- `ps3_sdata_keys.h`: guarded definitions of `static const uint8_t SDAT_KEY[16]` and `EDAT_KEY_0[16]`.
- `ps3_edat_keys.h`: guarded `static const uint8_t` definitions of `EDAT_KEY_0[16]`, `EDAT_KEY_1[16]`, `SDAT_KEY[16]`, `NP_OMAC_KEY_2[16]`, `NP_OMAC_KEY_3[16]`; `static const uint8_t KLIC_CANDIDATES[][16]` with your own supported candidates; `static const size_t NUM_KLIC_CANDIDATES = sizeof(KLIC_CANDIDATES) / sizeof(KLIC_CANDIDATES[0])`.

Provide actual private bytes; no placeholder keys are distributed. Missing headers intentionally fail configure. Content may also require its own EDAT license key via the original interface.

Python extraction reads `PS3_KEYS_FILE`: an absolute path to private JSON with `SDAT_KEY`, `EDAT_KEY_0`, `PS3_GPKG_KEY`, `PSP_PKG_KEY`, each holding your own 32 hexadecimal characters (16 bytes). Set `$env:PS3_KEYS_FILE` before invoking vendor tools. Missing/invalid keys fail explicitly. Captured instruction fixtures are not needed to compile.

## Configure

From the repository root, replacing these example paths with your own:

```powershell
python scripts/project.py setup --elf 'D:/YourDump/EBOOT_MSMVdbgUS.ELF' --disc 'D:/YourDump/PS3_GAME' --ffmpeg 'temp/deps/ffmpeg' --keys-dir 'game/private_keys'
```

This validates ELF/disc/FFmpeg presence and writes local.json. The public example describes the schema. Presence is not executable/disc compatibility; verify identities.

Install the local staged-source protection once: `python scripts/install_hooks.py`. Before committing, run `python scripts/check_repository.py`, `python scripts/check_docs.py` and `python scripts/list_switches.py --check`; the hook runs the three. A new script goes into the index before `python scripts/list_switches.py` writes the page, because the scan reads tracked files only. See [repository audit](REPOSITORY.md).

## Generate

Generation refuses overwriting existing trees. Preserve a baseline and select a fresh ignored tree in local config for regeneration.

```powershell
python scripts/project.py generate --stage ppu
python scripts/project.py generate --stage spu
```

PPU: loader/import metadata, named executable .symtab bounds, preserved lifter with HLE imports and C++ nonlocal jumps. Stripped retail needs independently validated function metadata. SPU: embedded ELF extraction, symtab-named job/policy extraction (`scripts/spu/extract_ms1_named.py`, identity-checked against `scripts/spu/jobmod_meta.json`), build_spu_workloads and the job-module lift. Review unsupported-instruction diagnostics and registration; firmware codecs (9-13) and DSP captures (14, 15, 20, 21, 24) remain outside this stage.

`generate --stage ppu` applies the instruction patches of this game before the
lift. The table for an ELF is `scripts/analysis/patches/<ELF stem>.json`
(`EBOOT_MSMVdbgUS.json` for the debug build, `EBOOT.json` for the retail
build). An ELF with the SHA256 of the debug build gets `EBOOT_MSMVdbgUS.json`
under any file name, so a debug dump saved as `EBOOT.elf` does not get the
retail table. Each entry holds the `address`, the word of the ELF (`expect`), the new
`word` and a `name`. The lifter reads these four fields. It stops when the ELF
holds a different word at the address, so a table cannot patch a wrong build.
The lifted tree holds the comment `/* patch <name>: was 0x........ */` before
each patched statement. `--no-patches` lifts the ELF words as they are. The key
`"no_patches": true` of `config/local.json` has the same effect for the generate
and the build of that checkout.

An entry can also name its instructions for the check: `was` is the
instruction of `expect` and `now` is the instruction of `word`, in the text of
capstone.

The debug table holds four entries for the frame time step (#341). The main
game timer uses a fixed step of 33,333 us for each frame in the game play
states. The game time is then `frames x step`, not the wall clock time: at
52 FPS it runs at 1.73x. Entries 1, 3 and 4 set a time mode to the measured
frame time. Entry 2 sets the fixed step count of time mode A to 1. The fixed
step of that mode is then 16,666 us.

Measured result (2026-12-07): 4 alternating pairs at the race start, last 60 s
of each run, against the build without the table. Race p50 difference of the
pairs: +1.09, +0.98, +1.58 and +1.73 ms (mean +1.35 ms). With the table the
game clock follows the frame time: one write-watch run shows a `Timer::Step`
delta of 80 to 166 ms at 11.7 FPS. At equal game time the logged work counters
of the two arms agree within 5 %. The base windows hold less of the pack near
the player than the windows with the table, because the base game runs 1.5x
faster. A cost of the measured timer path itself is not shown and not excluded
(#341, #430).

The main timer gets its time mode from three time modes of the game:

- Time mode at `Config + 0x08` (entry 3): the mode from the boot to the race
  start, thus the mode of the main menu and of the vehicle preview.
  `Config::Config` builds it. `Config::ExecuteAsync` and `Config::Execute`
  select it.
- Time mode at `Config + 0x30` (entry 4): the mode of the transition of
  `Config::GoAsync` only.
- Time mode A (entries 1 and 2): the mode of the race. `Config::Execute`
  selects it at the race start.

`Config::C2` (0x46E4B4) builds the same two fixed modes at 0x46E4E8 and at
0x46E534. It has no caller in the ELF, so the table does not patch it.
`Config::C1` (0x46DFE4) has one caller: `Server::Initialise`.

| # | Debug address | Retail address | Site | Change | Purpose |
| --- | --- | --- | --- | --- | --- |
| 1 | 0x131C0 | 0x13030 | `func_000130C4` (`main`), time mode A | step mode 0 to 1 | Race timer: the frame time is measured |
| 2 | 0x131C4 | 0x13034 | `func_000130C4` (`main`), time mode A | fixed step count 2 to 1 | The value of the retail patch |
| 3 | 0x46E018 | 0x400400 | `func_0046DFE4` (`Config::Config`), time mode at `Config + 0x08` | step mode 0 to 1 | Menu and vehicle preview timer: the frame time is measured |
| 4 | 0x46E064 | 0x40044C | `func_0046DFE4` (`Config::Config`), time mode at `Config + 0x30` | step mode 0 to 1 | `Config::GoAsync` transition timer: the frame time is measured |

`HavokUpdate` (`0x4F0BF0`) runs one `HavokSystem::Update(frame time)` call for
each frame. The data byte `forceOneIteration` (`0x10066028`) is 1 in the ELF,
and no code writes it. The loop with `ceil(frame time x 59)` substeps is in
the function and is not reached. The table does not change this logic: at
30 FPS the game runs one Havok step of 33.3 ms and two vehicle half steps for
each frame. See
[Vehicle Step Rate and the Frame Time](research/VEHICLE_STEP_RATE.md).

Limits of the four entries:

- The countdown is frame based: 180 frames, thus 4.5 s at 40 FPS.
- The six 1/30 s sites are not time accumulators. Each multiplies a rate by
  the time of one frame, so the frame time natives write the time that T1
  advances in the frame into their two TOC words ("Native frame time" in
  `docs/OPERATIONS.md`). The table does not change them:
  - 0x26DAC0 (`MotorStormRender::EvaluateWorldTransforms`) computes the size
    of one spray plume: `a x 0.01 + a x b x frame time`, stored to
    `SprayInstance + 0x94`.
  - 0x6DCA50, 0x6DD464, 0x6DDAA4, 0x6DE0E8 and 0x6DE730 (the wheel command
    list callbacks) compute a blur angle, `spring constant x blur scale x
    frame time`, for a vector `sincos`.
- The five 1/60 s sites (0x3EB098, 0x57C9C8, 0x57C460, 0x2CAA70 and
  0x2E46C8) are time accumulators. The table does not change them. The
  frame time natives (on by default) write their five TOC words for each frame
  ("Native frame time" in `docs/OPERATIONS.md`).

`TimeMode::updateValues` (0x672CC8) stores the step of a time mode as
`fixed step count x 1,000,000 / refresh rate`, independent of the step mode.
The step is 16,666 us for one step of 60 Hz and 33,333 us for two steps and
for the 30 Hz mode of `ProgressUpdate`. It is the frame time of the console
state. The frame time build uses it as the baseline of the five 1/60 s words.

The frame time natives ("Native frame time" in `docs/OPERATIONS.md`) set the
three step words of entries 1, 3 and 4 at run time. Before each call of
`ApplicationProcessing` (0x11238) the wrapper sets the step mode of the time
mode that T1 holds to 1. A PPU tree of any date then runs the race and the menus
at the true game speed. The table stays in the generate step: a new tree gets
the retail words when the game builds the time modes. The cost numbers above are
the cost of the measured game time, so they apply to the natives in the same
way. Limits that stay:

- `HavokUpdate` keeps its rule of `ceil(frame time x 59)` substeps for each
  frame, at most 16.95 ms for one substep.
- The six 1/30 s sites get the time that T1 advances in one frame from the
  natives: the size of one spray plume (0x26DAC0) and the wheel blur angle
  (0x6DCA50, 0x6DD464, 0x6DDAA4, 0x6DE0E8 and 0x6DE730). The value is the time
  of the host between two calls, times the time rate of T1 (`TimeMode + 0x14`).
  It is truncated to microseconds and stopped at the clamp of `HavokUpdate`.
  The rate comes before the clamp, as in `Timer::Step` (0x6737FC) and
  `HavokUpdate` (0x4F0C50).
- The natives do not set entry 2, the fixed step count of time mode A.
  `VehicleMenuState::ExitAction` (0x55C6B8) sets it to 1 at the start of the
  race, so the race has one step of 16,666 us with the table and with the
  natives.
- `ProgressUpdate` (0x11450) steps T1 at 0x1152C before it calls
  `ApplicationProcessing`. With the natives and a tree without the table, that
  one step keeps the fixed step of the mode. The callers of `ProgressUpdate`
  load levels and resources.

The retail table `EBOOT.json` holds the same four entries. A static analysis
mapped the debug sites to the retail ELF by instruction words. The
`TimeMode::TimeMode` constructor is 0x6730BC in the debug ELF and 0x605E08 in
the retail ELF. All 49 words are equal. `Config::Config` is 0x46DFE4 in the
debug ELF and 0x4003CC in the retail ELF. Of 308 words, 260 are equal and the
other 48 differ only in addresses: TOC offsets, branch targets and `Config`
member offsets. The function has one caller in each ELF: `Server::Initialise`
calls it at 0x4DEC18 (debug) and at 0x470084 (retail).
The argument setup of the two constructor calls is the same in both ELFs:
`li r6, 0`, `li r8, 1`, `li r9, 0` before each call. The second constructor
copy (debug 0x46E4B4, retail 0x40089C) has no caller in both ELFs.
The retail words of entries 1 and 2 are the words of the RPCS3 community
patch. Nobody built, lifted or ran the retail table.

`python scripts/check_ppu_lifter_patches.py` proves the lifter option and both
tables without the game. It runs the lifter on 16 bytes of guest code and
rejects seven wrong lists. Capstone decodes each word of each table. For an
entry with `was` and `now`, a wrong `expect` and a wrong `word` stop the
check. With `--elf ELF`, the check also proves that the ELF holds `expect`
at each address of the table of that ELF. The fork commit of the lifter
option is in [vendor provenance](VENDOR.md#ppu-lifter-instruction-patches-341).

The PPU lifter admits each call target in an executable section of the ELF
and takes the function names from the ELF symbol table. Two checks prove a
lifted PPU tree. `python scripts/check_ppu_lift_coverage.py --tree DIR` finds
a dropped call and a missing `setjmp` or `longjmp` lowering.
`python scripts/check_ppu_jumptables.py --tree DIR` finds a jump table that
the lift did not emit. A regenerated tree has no hand-patched probe line: the
`bike_probe_entry` and `havok_record_raw_oct10` calls of the first tree are
not in it, so those captures record nothing.

The named extractor requires `--out` to be absent or completely empty. Its
`--images` directory may contain the class-A ELFs, but an existing policy ELF
is preserved by refusing extraction. All named inputs are validated before
publication; a write failure removes only files and directories created by
that invocation. Move previous outputs aside before regenerating.

Additional scripts accept explicit inputs/outputs; inspect `--help`:

- `scripts/spu/lift_ms1_jobmods.py`: original job-module extraction/lifting; retain unique IDs and staged span identity.
- `scripts/spu/lift_coverage.py report --tree TREE --jobmods DIR --check` checks static branch targets in the ten debug-US job modules. Use `diff OLD NEW --check` to detect changed or removed function bodies. A coverage pass is not a replay result. Keep the selected tree until the replacement passes replay.
- `scripts/spu/lift_flash_codec_at_base.py --elf INPUT --base BASE --prefix NAME --code-end END --out OUTPUT`: observed link-base codec lift, fixed-low-LS extern restoration; `--module-lift` is the separate module-relative form.
- `scripts/spu/lift_ms1_debug_dsp.py --dump INPUT --trees OUTPUT_TREE[,OUTPUT_TREE] [--modules NAME[,NAME]]`: capture-based reconstruction; trees need existing target-specific workload files. The script prints the lines to add to `<tree>/spu_workloads.c`. Observed bases/content provenance remain necessary.
- `scripts/analysis/debug_elf_functions.py ELF --out OUTPUT`: executable function bounds, rejects empty/overlapping spans.
- `scripts/analysis/audit_ms1_asset_names.py`: requires `--ra-tool`, `--index`, `--elf`; optional `--dat`, `--cnk`, `--extract`, `--out-dir` for explicit read-only extraction.

Guest inputs/output belong in ignored folders. Debug and retail modules are not interchangeable. Firmware/PM/DSP extraction is not yet one automated pipeline: the archived private recipes and [translation evidence](research/TRANSLATION.md) provide context, not a clean-clone completeness claim.

### Lift manifest

Each generation step writes `lift.json` into its tree. It records the
SHA-256 of the stage inputs, the patch table (PPU), the ELF, the game commit
and the time.

The PPU input hash covers `ppu_lifter.py`, `ppu_disasm.py`, `elf_parser.py`,
`ppu_loader.py` and `scripts/analysis/debug_elf_functions.py`.
The SPU input hash covers `spu_lifter.py`, `spu_disasm.py`,
`find_spu_functions.py`, `elf_parser.py`, `build_spu_workloads.py`,
`lift_jobmods.py`, `wrap_spu_elf.py`, `extract_spu_images.py`,
`scripts/spu/extract_ms1_named.py`, `scripts/spu/lift_ms1_jobmods.py`,
`scripts/spu/jobmod_meta.json` and `scripts/spu/jobmod_extra_funcs.json`.
Tool names without a path are under `vendor/ps3recomp/tools`.
Both stages also hash `scripts/project.py`, which sets generation arguments.
`STAGE_FILES` in `scripts/lift_manifest.py` lists these inputs.

`build` reads the manifest of the PPU and the SPU tree before the compile. It
warns once per tree when a manifest is absent and continues. This keeps
existing unstamped trees usable. `--require-lift-manifest` makes an absent
manifest fatal, even with `--allow-stale-lift`.
An existing manifest stops the build when its input hash differs from this
checkout, or when the PPU patch table differs from the table that
`generate --stage ppu` would apply now. The message names both input hashes
and the changed files. `--allow-stale-lift` permits a stale manifest for a
trial tree or a `--no-patches` lift. The build identity records both tree
manifests and the gate options in `lift`. An unstamped tree records `null`.

A tree from before the manifest gets one without a new tree:

```powershell
python scripts/project.py generate --stage ppu --stamp-existing
```

This lifts into `temp/lift-stamp-<stage>-<time>/` and compares every file with
the existing tree. When all are equal it writes `lift.json` into the existing
tree; otherwise it names the files that differ and writes nothing. The
comparison lift stays in `temp/`.

`python scripts/check_lift_manifest.py` proves the gate without the game.
It checks changed lifter and metadata inputs, changed patch tables, and
byte comparisons for `--stamp-existing`. Its build cases replace CMake.
They check default warnings, required manifests, stale manifests and the
explicit stale-manifest override.

## Build

For an additional checkout, follow [private worktree setup](WORKTREES.md) before building. Required ignored inputs are not copied by Git.

```powershell
python scripts/project.py build
```

The wrapper kills ms1_recomp.exe before relinking, configures root CMake into build/native, uses clang-cl and at most eight jobs. Full warnings/errors go to unique temp/builds/TIMESTAMP/configure.log and build.log. Failure prints a bounded tail and full log path; no warning suppression added. Success records EXE/ELF hashes/tree paths/log directory in build_identity.json.

It also records selected runtime capabilities, the capability-source SHA256 and
the toolkit checkout's revision/dirty status when available. The default remains
the curated `vendor/ps3recomp`; `build --ps3recomp-dir PATH` explicitly selects
another source root through the existing CMake `PS3RECOMP_DIR` interface. This
does not make arbitrary runtime/generated-tree combinations compatible. A change
to the recorded capability source or revision during compilation rejects the
new identity. Launching requires a matching recorded build; see
[runtime profile admission](OPERATIONS.md#runtime-profile-admission-issue-149).


The selected debug-US build binds native hierarchy work and cooperative job waits by default. Its original ELF and reference functions must match the verified contracts; the build copies generated inputs locally and changes only the copied binding TUs. See [native binding and reference mode](NATIVE_GAME.md#build-and-scene-bridge). Use `--no-native-world-transforms --no-native-job-wait --no-native-visibility` for an unbound reference build. Other targets require their own verified bindings.

The visibility prototype is opt-in: `--native-visibility` binds its verified SPU module, while runtime `MS_NATIVE_VISIBILITY=0` remains the default reference mode. `shadow` compares current operations and `1` selects native work; checked normal-PLAY shadow and native invocation are validated, with remaining performance limits in [Native game operations](NATIVE_GAME.md). Stable 30 FPS is unachieved. Direct CMake uses `PORT_NATIVE_VISIBILITY=ON`. Keep `--no-native-visibility` for a fully unbound reference build.

Public vendor tests exclude unreviewed guest fixtures. PS3RECOMP_BUILD_TESTS=ON fails clearly; review upstream synthetic tests separately. Build success establishes compilation, not native gameplay. Use [operations](OPERATIONS.md) for live work.

For performance evaluation, `python scripts/project.py build --optimize` enables
`PORT_OPTIMIZE_NATIVE`: native O1 for the PPU/application and shared runtime,
with Debug symbols and assertions retained. Explicit aliasing and floating-point
contraction flags preserve guest numeric behavior; generated SPU units keep O2.
On Windows this mode requires the configured clang-cl toolchain. The ordinary
build command explicitly disables the option again. Inspect actual compiler
commands rather than inferring optimization from the CMake cache: checked mode
removes `/Od` and `/Ob0` in directory scope while retaining cached defaults.
Build identity records `optimized_checked`. A configured or compiled optimized
binary is not evidence of a speedup, correct graphics or an achieved FPS target.

`python scripts/project.py build --preset race` builds the executable for the launch preset
`--preset race` of [operations](OPERATIONS.md#measured-launch-preset): the checked optimization
flags, the release CRT, the native kernels of the particle, vehicle and visibility batch, and the
depth observer. The preset sets only the options that the command line does not give; a build
without `--preset` keeps each default. Build identity records `build_preset`.


Renderer evaluation can additionally use `--optimize-renderer` with `--optimize`.
This defaults off and selects O2 (plus automatic `/Ob2` inlining on clang-cl)
only for eight native video/FIFO translation units. Guest PPU/SPU compilation,
assertions, Debug CRT, strict arithmetic and GPU retirement checks retain their
existing settings. `renderer_optimization` in build identity records the selected
source list, and the helper hash is retained. This is an experimental build
comparison under issue #296; compilation alone proves no frame-rate improvement.

Guest evaluation can additionally use `--optimize-guest` with `--optimize`.
This defaults off. It gives O2 (plus automatic `/Ob2` inlining on clang-cl) to
the lifted PPU translation units only; the runtime keeps checked O1. The flags
are in `src/guest_optimization.cmake`; `scripts/check_guest_optimization.py`
configures a fixture with the actual flags and rejects eight mutants. Build
identity records `guest_optimization`. Measured on the diagnostic race run
`20261124T010716.205010Z` against `20261124T002840.355595Z` (same switches,
O1 and O2 guest units): median frame interval 184.7 ms against 241.8 ms; main
thread CPU 30.0 ms per frame against 43.4 ms. The memory helpers of
`ppu_fastmem.h` stay out of line in the largest guest functions at both levels.
With `--ppu-fastmem3 0`, the read accessors stay out of line in that way.

The PPU fast memory step is on by default: `python scripts/project.py build
--ppu-fastmem3 0` builds the path before that step, for a comparison build.
The switch sets `PORT_PPU_FM3` and the compile definition `PPU_FM3=1` or
`PPU_FM3=0` for each unit. Value 1 removes the label address from the read
accessors of `ppu_fastmem.h`, so Clang inlines them, and the gate gives the
alias answer of a page of the alias window inline. Build identity records
`ppu_fastmem3`, and the launch record of `scripts/run.py` holds that value.
`python scripts/check_ppu_fastmem3.py` builds both paths and rejects 29
mutants. See [PPU fast memory step 3](NATIVE_GAME.md#ppu-fast-memory-step-3-alias-window-and-gate).

The Havok worker count switch is opt-in: `python scripts/project.py build
--havok-threads`. This defaults off. It sets `PORT_HAVOK_THREADS=ON` only for
the verified production ELF. The build binds the lifted
`hkMultithreadingUtil::initMultithreading` (`0xA01220`) to
`src/motorstorm/havok_threads.cpp` through the existing native binding. Build
identity records the flag `havok_threads` and the binding manifest. The build
does not change the worker count. The count changes only when the launcher sets
`MS_HAVOK_THREADS`; see [Havok worker threads](OPERATIONS.md#havok-worker-threads).
`python scripts/check_havok_threads.py` checks the registration, the hook and
the identity of the lifted body.

The native copy of the lifted `memcpy` and of the lifted `FwMemcpy` is opt-in:
`python scripts/project.py build --native-memory-copy`. This defaults off. It
sets `PORT_NATIVE_MEMORY_COPY=ON` only for the verified production ELF. The
build binds the lifted functions `func_00C1F8F8` (`0xC1F8F8`) and
`func_00C7C724` (`0xC7C724`) to `src/motorstorm/memory_copy.cpp` through the
existing native binding. Build identity records the flag `memory_copy` and
the binding manifest. The build does not change the route of a call. The route
changes only when the launcher sets `MS_NATIVE_MEMORY_COPY`; see
[Native memory copy](OPERATIONS.md#native-memory-copy).
`python scripts/check_native_memory_copy.py` checks the registration, the
adapter and the identity of the two lifted bodies.

The frame time natives are on by default: `python scripts/project.py build
--no-frame-time` builds the base arm without them, for a comparison build. The
build sets `PORT_NATIVE_FRAME_TIME=ON` only for the verified production ELF.
The CMake option defaults to OFF, as the other native binding options do. Only
the build script turns it on, because the check of the ELF identity is in the
build script. Build identity records the flag `frame_time`. `MS_FRAME_TIME=0`
is the base arm of the default build in one executable. See
[Native frame time](OPERATIONS.md#native-frame-time).
`python scripts/check_frame_time.py` checks the step mode of the main game
timer, the countdown, the five words, the three 1/30 s words, the accelerator
ramp and the T1 log.

The vehicle step observers are off by default: `python scripts/project.py
build --vehicle-step-log` binds six lifted functions to
`src/motorstorm/vehicle_step_log.cpp`. The build sets
`PORT_VEHICLE_STEP_LOG=ON` only for the verified production ELF. Build
identity records the flag `vehicle_step_log`. See
[Vehicle step log](OPERATIONS.md#vehicle-step-log).
`python scripts/check_vehicle_step_log.py` checks the registration, the hook
and the identity of the six lifted bodies.

`python scripts/check_death_cam.py` checks the switch that keeps the time rate
of TimeMode A at 1.0 and the `[dc]` log of the death cam.

`--optimize-runtime` (with `--optimize`; CMake `PORT_OPTIMIZE_RUNTIME`, default off)
applies O2, plus `/Ob2` on clang-cl, to the whole `ps3recomp_runtime` library:
renderer, GCM/FIFO, SPU runtime and HLE. The toolkit asks for `-O2` in non-Debug
builds only, and under clang-cl the forwarded `/clang:-O1` wins over it, so the
level is appended last; a Debug build has no toolkit level to lose. Guest PPU/SPU
compilation, assertions, aliasing and floating-point contraction settings are
unchanged. `runtime_optimization` in build identity records the mode, and the
helper hash is retained. `check_runtime_optimization.py` checks the scope in
Debug and RelWithDebInfo. It compiles only authored targets. It does not call
the game build wrapper. Measured result (2026-11-26): no gain outside run
noise, so the option stays off. Build `021a9dcc` (runtime O2) against `f7d90152`
(runtime O1), same tree, three race runs each, race time 25 to 105 s. Median
91.0, 85.5 and 85.6 ms against 87.5, 85.0 and 90.7 ms; p95 130 to 142 ms
against 133 to 136 ms. The boot run of `021a9dcc` is equal to the one of
`f7d90152` (0 unresolved calls, 2 null reads).

`--optimize-native-game` (with `--optimize`; CMake `PORT_OPTIMIZE_NATIVE_GAME`,
default off) applies O2, plus `/Ob2` on clang-cl, to the authored sources of the
game target under `src/motorstorm/` only. The runtime, the guest PPU/SPU units
and the lifted sources keep their levels. `native_game_optimization` in build
identity records the mode and the source count, and the helper hash is retained.
`check_build_levels.py` checks the scope on a fixture with a subdirectory and
rejects 7 mutants. Measured result (2026-11-26): no gain outside run noise, so
the option stays off. The authored sources of that date are a small share of
the frame. Build `dd5fd6f6` against `4089966d` (baseline), same tree, three
interleaved race runs each, race time 25 to 105 s. Median 80.4, 91.4 and
82.6 ms against 80.0, 84.4 and 98.7 ms; p95 105 to 132 ms against 105 to
146 ms.

`--release-crt` (CMake `PORT_RELEASE_CRT`, default off) builds the Debug
configuration with the release CRT (`/MD`) in every target, also in the
subdirectories of the toolkit. Assertions stay on: no `NDEBUG` is defined, and
`/UNDEBUG` stays on the native sources. `release_crt` in build identity records
the mode. A second build directory comes from `--build-dir` of
`scripts/project.py`: absolute, or relative to the project root; the default
is `build/native`. Measured result (2026-11-26): no gain outside run noise, so
the option stays off. Build `170f1d44` (`build/native-rcrt`) against `4089966d`
(baseline), three interleaved race runs each, race time 25 to 105 s. Median
83.9, 83.7 and 86.7 ms against 80.0, 84.4 and 98.7 ms; p95 112 to 120 ms
against 105 to 146 ms.

`--lto` (CMake `PORT_LTO`, default off) compiles every unit of the game
executable and of `ps3recomp_runtime` as ThinLTO bitcode
(`/clang:-flto=thin`). `lld-link` runs ThinLTO at the link step. `--jobs`
also bounds the codegen jobs of that step (CMake `PORT_LTO_JOBS`). `lto` in
build identity records the mode. [src/lto_pgo.cmake](../src/lto_pgo.cmake)
holds the flags of both options. Measured result: none. No run yet.

`--pgo-generate DIR` (CMake `PORT_PGO_MODE=generate`, `PORT_PGO_DIR=DIR`)
compiles every unit with `/clang:-fprofile-instr-generate` and links the
profile runtime of the LLVM directory of Visual Studio. DIR is absolute, or
relative to the current directory. `--pgo-use DIR` (`PORT_PGO_MODE=use`)
compiles every unit with `/clang:-fprofile-instr-use=DIR/default.profdata`.
The build stops when that file does not exist. The two options exclude each
other. `pgo` in build identity records the mode, the directory and the
SHA-256 of the merged profile. The order is: generate build, one run, merge,
use build. See
[profile-guided optimization](OPERATIONS.md#profile-guided-optimization).
Measured result: none. No run yet.

Both options change the complete executable. Measure each against the same
baseline build. ThinLTO needs more memory and more time for the ten large
PPU units; `--jobs` bounds the link step. A ThinLTO link of the lifted
chunks failed on 2026-10-09 with `Load operand is not a pointer type` (LLVM
17.0.3); see the note at `LINKER_LANGUAGE` in
[CMakeLists.txt](../CMakeLists.txt). A `--lto` build on the same toolchain
can fail in the same way. `scripts/check_lto_pgo.py` compiles, links and
runs a small C and C++ program in each mode and rejects 24 mutants of the
option block, the helper, the wrapper and the launcher. It needs the Visual
Studio LLVM tools, CMake and Ninja.

The renderer option's first native evaluation changed exactly eight object commands, leaving 207
others unchanged. With matching executable/PDB identity, normal gated PLAY
reached original menu/bike assets and a race. Its unsuspended diagnostic window
still ended at about 3.81 successful API Presents/s; no controlled game gain was
established and the option remains off by default. Assertions, Debug CRT and
strict arithmetic stayed enabled. The actual O2 backend passed GPU readback,
descriptor, blocked-fence and historical negative controls on an RTX 3080 with
zero validation messages. Native graphics defects and the 30 FPS goal remain
unresolved; matched alternating trials are required before promoting a speedup.

`python scripts/check_spurs_guest_fields.py` compiles the complete affected
SPURS API definitions and the real BE taskset builder against an authored
guest-header fixture. Dispatch is stubbed; no game or SPU execution occurs.
It checks CreateTask, DestroyTaskset and ShutdownTaskset writes, neighboring
bits, guards, returned slot and null-pointer errors. `--baseline REV
--expect-failure` checks the three original-store failures from a Git revision.
Each run preserves source and binary hashes plus build/run logs under
`temp/checks`. Both CI platforms run the corrected contract.

`python scripts/check_task_dispatch_identity.py` compiles complete actual async
dispatch APIs with an authored fingerprint adapter that publishes another
caller's identity before capture. It checks 256 owner-preserving dispatches,
unowned generic work, copied arguments, invalid slots, registry misses and
spawn refusal. The owned dispatcher calls the real task-image fingerprint
owner, so the check extracts its definitions from the same production file into
the link set and runs a second case with `SPU_TASK_FINGERPRINT_MEMO=1`: the
fingerprint of the image must equal the value the check computes on its own,
an unchanged image must reuse it, and a changed image must never reuse the
stored hash. The first run keeps `SPU_TASK_FINGERPRINT_MEMO` off, so the
authored adapter still exercises the interleaving. Thread creation, phantom
registration and diagnostic timing are adapters; no guest code or real host
threads execute. Raw source, fixture and executable hashes and build/run logs
remain under `temp/checks`. This checks dispatcher ownership, without proving
task recycling or race entry.
`--baseline f8d6a35 --expect-failure` reproduces both old ownership failures.

The authored lifecycle regression, `python scripts/check_task_lifecycle.py`, links
actual lifecycle code for 512 recycled and 1024 concurrent lifetimes, neighbor
bits, stale/duplicate ownership, dispatch cancellation and generation-based LS
reset. Its second fixture uses the actual inline runner to distinguish EXIT,
ordinary return and generic STOP, checking fresh context and no-entry handling.
`python scripts/check_task_exit_source.py` extracts the complete actual cleanup
API. Baseline `--baseline fc0322b --expect-failure` reproduces retained ENABLED
and stale-cleanup damage; corrected source passes. Fixtures use empty authored
VM/header data and host adapters, with no original instructions. Logs and
source/fixture/executable hashes are retained under `temp/checks`; source-only
lifetimes do not establish executed game work or native race entry.

The authored scalar-u64 policy-entry regression,
`python scripts/check_spurs_policy_arguments.py`, compiles the actual four r4
stores with authored register/context adapters. Five zero/low/high/mixed/all-ones
cases check the preferred high32/low32 pair. Production also clears the trailing
words; that clearing is not an assertion in this fixture. Old packing fails
three preferred-pair cases. This checks entry representation, not guest execution
or native menu/race acceptance; hashes and logs remain private.


`python scripts/check_spu_iret_progress.py` compiles the actual interpreter and
`scripts/fixtures/spu_iret_progress.c`, an authored CPU program that increments
a register and IRETs to one continuation seven times before its own STOP. The
old curated idle classifier halts after five increments; the corrected runtime
reaches eight and STOP. Unused channel/lift/recovery hooks trap. This tests
productive returns, not native assets/race acceptance; source/executable hashes
and full build/run logs remain in ignored `temp/checks/iret-progress-*`.

On Windows, `python scripts/check_rsx_texture_alias.py` uses actual production
packed-XY16F shader adaptation and authored texels for D3D float readback.
Unpatched sampling must fail; WARP must pass. `--device hardware` explicitly
selects hardware without fallback. The fixture covers signed half pairs,
decoding before filtering, clamp/wrap, remapping, named units and LOD/bias;
it also rejects insufficient source capacity and cube overlap. Logs and hashes
remain in ignored `temp/checks/rsx-alias-*`. This is a sampling-contract test,
not native race or performance acceptance.

## VP upload capacity regression

`python scripts/check_rsx_vp_upload.py` compiles the six actual VP upload
functions, the shared two-parity growth helper and the actual retirement gate
against authored vertex/storage/fence adapters. It checks 128 complete uploads
over 16 schedules, preserving earlier bytes in both halves across repeated
growth. It also covers allocation/retirement rollback and arithmetic limits,
and requires independently broken parity-copy and unchecked-retirement controls
to fail. `--baseline 614798b9f2348e08e9e54c95fb1b4c111409fe2f` must reproduce
the original strip returning zero where six vertices are required; that revision
must exist locally. The ordinary command requires no historical Git objects.

Windows uses the normal clang-cl setup. For a GNU-style compiler, including
MinGW on Windows, set `CC=clang` or use `--cc clang`. On Linux, the default is
`CC` or `cc`. Python 3.10+ and a C11 compiler suffice; no game inputs, native
game executable or GPU are used. Source/executable hashes and full logs stay
under `temp/checks/vp-upload-*`. The Windows/Linux source workflow runs the
ordinary command, but wiring a job is not a hosted test result.

The existing `check_rsx_restart.py` and `check_rsx_indexed_strip.py` also accept
GNU-style `CC` on Windows. Their original restart, decoded-attribute, winding,
split-packet and cache-work checks remain; the indexed boundary check now
requires the full draw and preserved prior bytes after growth. These tests do
not prove GPU resource lifetime or presentation; see the qualified
[vendor adoption](VENDOR.md#vp-upload-capacity-adoption-issue-129).

## SPU lane trace

The SPU runtime prints its lane diagnostic lines only when the environment
variable `SPU_LANE_TRACE` is set, is not empty and is not `0`. The default
run prints no line of the nine gated kinds. Set `SPU_LANE_TRACE=1` for a
diagnosis run. Error lines and halt lines do not change. The kinds and the
commits are in [vendor provenance](VENDOR.md#spu-lane-print-gate-step-0).
`python scripts/check_spu_lane_trace.py` runs the check.

Measured result: none. No run yet.

## SPU SIMD helper forms and SSSE3

The build compiles the lifted SPU units with SSSE3 enabled:
`/clang:-mssse3` with clang-cl, `-mssse3` with a GNU-style compiler.
SSSE3 is a host requirement from now on. The forms make no CPUID test.
The option `PORT_SPU_SIMD` (ON) defines `SPU_SIMD=1`. With it, `rotqby`,
`rotqbyi`, `shufb`, `cwd`, `cwx`, `fm` and the local store quadword swap use
x86 SIMD forms. Each form is bit-exact to its scalar body. The commits are
in [vendor provenance](VENDOR.md#spu-simd-helper-forms).

Build with `--no-spu-simd` for a comparison build with the scalar bodies:

    python scripts/project.py build --no-spu-simd

The switch sets `PORT_SPU_SIMD` to `OFF` and the compile definition
`SPU_SIMD=0` for each unit. The build identity holds `spu_simd` `0` or `1`.
Without SSSE3 in a unit, only the SSE2 forms (`cwd`, `cwx`, `fm`) are
active, and `shufb` keeps its checked dispatch.

`python scripts/quiet_run.py --timeout 900 -- python scripts/check_spu_simd.py`
runs the oracle of the forms. It needs no game input.

Measured result: none. No run yet.

## PPU units with AVX2 and FMA

The build compiles the lifted PPU units with AVX2 and FMA enabled:
`/arch:AVX2` with clang-cl, `-mavx2 -mfma` with a GNU-style compiler
(`src/guest_optimization.cmake`). AVX2 and FMA are host requirements from now
on. `src/motorstorm/native_world.cmake` already compiles its native math
sources with `/arch:AVX2`. The native math sources call `fmaf`. With FMA,
the compiler makes one `vfmadd` instruction. Without FMA, each call goes to
the C runtime. The lifted VMX code of `main` uses a separate product and sum
and does not call `fmaf`. The global option `-ffp-contract=off` keeps an ordinary
product and sum at two roundings, so only `fmaf` fuses.

Measured result (exe `338a91753ec52a98`). The build also holds the regenerated
PPU tree and the SPU float fast forms; the runs cannot separate the three
changes. Thread profile, window 80 to 240 s, against exe `87f5f3c3ca97ca6e`
(no AVX2): mean frame 105.3 against 124.9 ms, 1523 against 1283 frames, main
thread 47.3 against 69.0 core ms per frame. In the diagnostic run of that
earlier exe, `fmaf` was 22 percent of the run time of the main thread. Clean
race runs (on-screen race time 25 to 105 s): medians 93.9, 94.7 and 89.6 ms
against 91.3 to 94.0 ms. The race proper does not change.

## SPU float fast forms

Inside a float scope, the helpers `fa`, `fs`, `fm`, `fma`, `fms` and `fnms`
use one x86 operation on the default path. The result is bit-exact to the
path before the change for every input. A call of another input class takes
the earlier path. The option `PORT_SPU_FLOAT_FAST` (ON) defines
`SPU_FLOAT_FAST=1`. The commits are in
[vendor provenance](VENDOR.md#spu-float-fast-forms).

Build with `--no-spu-float-fast` for a comparison build with the earlier path:

    python scripts/project.py build --no-spu-float-fast

The switch sets `PORT_SPU_FLOAT_FAST` to `OFF` and the compile definition
`SPU_FLOAT_FAST=0` for each unit. The build identity and the launch record
hold `spu_float_fast` `0` or `1`. A compiler that is not clang or GCC keeps
the earlier path. No unit uses `-mfma`. The fused family uses the FMA3
instruction in inline assembly. A CPUID test admits it.
`python scripts/quiet_run.py --timeout 900 -- python scripts/check_spu_float_fast.py`
runs the oracle of the forms. It needs no game input.

Measured result (exe `338a91753ec52a98`, with the regenerated PPU tree and the
AVX2 units): one SPU lane uses 28.9 to 31.1 core ms per frame in the thread
profile against 28.6 to 30.1 for exe `87f5f3c3ca97ca6e`. The clean race runs
have medians of 89.6 to 94.7 ms against 91.3 to 94.0 ms. The race frame time
and the lane CPU per frame show no measurable change. The full oracle of the
fast forms passes on the game files (`temp/checks/spu-float-fast-1795654048182753800`:
4 builds, 21 mutants rejected).

## SPU float trust scope

The switch `SPU_FLOAT_TRUST_SCOPE` of the SPU float fast forms is off by
default: each call of a fast form probes MXCSR. The vendor provenance has the
description:
[vendor provenance](VENDOR.md#spu-float-fast-forms-the-spu_float_trust_scope-switch).

Build with `--spu-float-trust-scope 1` for a build whose fast forms trust
the mode of a float scope:

    python scripts/project.py build --spu-float-trust-scope 1

The option takes `0` or `1`. The default is `0`. The option sets the CMake
cache variable `PORT_SPU_FLOAT_TRUST_SCOPE`. The root `CMakeLists.txt`
defines `SPU_FLOAT_TRUST_SCOPE=1` for each unit of the build only when the
option is `1`, so that one program holds one definition of the always-inline
functions of `spu_float_simd.h` and `spu_helpers.h`. The default `0` adds no
definition. The headers compile the code before the switch, and the compile
command of no unit changes at the default. The build identity and the launch
record hold `spu_float_trust_scope` `0` or `1`. A change from `0` to `1`, or
from `1` to `0`, compiles each unit of the build again.
`python scripts/check_spu_float_trust_scope_build.py` checks the option. It
needs no game input.

Measured result: none. A/B pending.
