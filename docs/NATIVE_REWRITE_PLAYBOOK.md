# Native rewrite playbook

This page shows how to replace one interpreted SPU function with native C, and how to prove the replacement without a game run. It is for any teammate who does one leaf rewrite. Follow the steps in order. Do not skip a check.

- Branch: `codex/pvs-job-timeline`. The scratch pipeline ran at HEAD `0251ed0`. The committed form of the worked example is in the tree since commit `9a02255`.
- Static work only. This page does not build the game and does not run `ms1_recomp.exe`.
- The worked example is the compressor block loop at LS `0x2F078`. All numbers in this page come from runs of the scratch pipeline on this host.
- Use the committed files for a new leaf. The transcriber is `scripts/spu/transcribe_spu_leaf.py`. The check is `scripts/check_compressor_block.py` with `scripts/fixtures/compressor_block_fixture.c`. The kernel is `src/motorstorm/compressor_block_leaf.c` with `src/motorstorm/compressor_block_adapter.cpp`. The section "Compressor block loop leaf (SPU image 20)" in `docs/NATIVE_GAME.md` describes what is bound and what is verified. Without the private image the check prints `SKIP` and exits 0. Set `MV_COMPRESSOR_IMAGE` to the image path and count the `SKIP` lines.
- The scratch files of the first run are local and ignored. They live in `temp/LeafPlaybook/` of one worktree. Section 4, sections 6.5 to 6.8 and Appendix C describe that scratch run. See [Appendix C](#appendix-c-scratch-file-map).

## 1. What the pipeline proves

The pipeline proves byte equivalence. It does not prove gameplay.

| The check proves | The check does not prove |
|---|---|
| The native kernel gives the same 128 registers, the same local store and the same context fields as the interpreter on the fixture inputs. | That the game reaches the leaf in a real race. |
| The step count and the last PC of the plan are correct. | That the leaf is hot. |
| The guard declines on every unsafe input: changed code, pending interrupt, list stall, stop inside the extent, self-modifying stores. | That the audio output of the game is unchanged. |
| The kernel does not change the host floating-point control register. | That the frame time improves. |
| Wrong kernels and wrong guards fail the check (mutants). | Anything about other functions of the module. |

A speed claim needs a game run. See [section 7](#7-what-a-native-run-must-still-confirm).

## 2. Rules

1. Never build the game, never run `ms1_recomp.exe` and never take a run lock for static work. The run-lock owner does the A/B run.
2. Shared inputs are read-only: the game ELF, the disc, the generated trees under `build/generated/reused-target` and the staged module dumps. Read `docs/WORKTREES.md` and `docs/REPOSITORY.md` first.
3. Never put game bytes in git. The fixture reads the private image at test time. The identity header holds only a hash and the extent in the committed form.
4. Put scratch files under `temp/<YourName>/`. The directory `temp/` is ignored.
5. Mark every statement that no tool observed with `[INFERENCE]`.
6. Write the check before the kernel: `scripts/check_<topic>.py` with a fixture in `scripts/fixtures/`. It compiles the production interpreter and rejects mutants (`docs/RUNTIME_CHANGES.md:74`).

## 3. How the native leaf seam works

### 3.1 Registration

The seam is SPU-only. The PPU runtime has no interpreter (`vendor/ps3recomp/runtime/ppu` holds only loader, HLE and sysprx code).

```c
/* vendor/ps3recomp/runtime/spu/spu_native_leaf.h:26-38 */
struct spu_native_leaf_plan {
    uint64_t instructions;   /* guest instruction count of the plan; 0 = unbudgeted */
    uint32_t resume_pc, last_pc;
    void (*execute)(spu_context*, const spu_native_leaf_plan*);
    const void* cookie;
};
typedef struct {
    uint32_t begin, end;     /* aligned, half-open instruction extent in LS */
    int (*prepare)(const spu_context*, uint64_t remaining, spu_native_leaf_plan*);
} spu_native_leaf;
int spu_native_leaf_register(const spu_native_leaf* leaf);
int spu_native_leaf_register_unbudgeted(const spu_native_leaf* leaf);   /* :44 */
```

- Register before the first interpreter run. The first run calls `native_freeze()` (`spu_interp.c:527`) and freezes the registry.
- The registry holds 32 leaves (`spu_interp.c:34`). `native_register` (`:49`) returns -1 for a frozen registry, a bad extent (null callback, unaligned begin or end, `begin >= end`, `end > 0x40000`), a full registry and a duplicate. It prints `[spu-native-leaf] registration rejected: <reason>`.
- Register at static init and abort on failure. Existing examples: `src/motorstorm/threshold_adapter.cpp` (`struct Register`), `src/motorstorm/visibility_adapter.cpp`, `src/motorstorm/visibility_batch_adapter.cpp` (`spu_native_leaf_register_unbudgeted` for the occluder), `src/motorstorm/particle_surfaces_adapter.cpp`.
- A budgeted leaf returns `instructions > 0`. An unbudgeted leaf returns `instructions = 0` and `last_pc = 0` and runs only without a budget and without a stop.

### 3.2 The guard keeps the interpreter as the fallback

`native_try` (`spu_interp.c:100-144`) calls every leaf whose `begin` equals the current PC. The protocol:

| Event | Result |
|---|---|
| `prepare` returns 0 | The leaf declines. The interpreter steps the instruction. Nothing changes. |
| `prepare` returns 1 | The dispatcher runs `plan.execute(ctx, &plan)`. |
| `prepare` returns another value, or changes `ctx->pc` | Fatal: `native_error("prepare result")`, `native_error("prepare changed entry PC")` (`:116-117`). |
| Plan is bad (null `execute`, unaligned or out-of-range `resume_pc`, `resume_pc` inside the extent, zero `instructions` for a budgeted leaf, `last_pc` outside the extent) | Fatal: `native_error("invalid plan")` (`:124`). |
| Two leaves accept the same PC | Fatal: `native_error("ambiguous guards")` (`:126`). |
| After `execute`: `pc != resume_pc`, status not running, `ls` moved, list stall, host depth, `int_enable` or `event_mask` changed | Fatal: `native_error("continuation/status")` (`:137`). |

Decline rules that the dispatcher applies before `prepare`: the leaf runs only when `leaf->begin == pc`, when the stop PC is not inside the extent, and when the context is ready (`native_ready`, `:95`: `ctx->ls == ctx->ls_store`, status running, no list stall, no pending unmasked interrupt).

The dispatcher also declines for you: when `plan.instructions > remaining` (`:125`) and when a trace variable is set. The dispatch site (`spu_interp.c:1062-1077`) requires: `native_count != 0`, PC below `0x40000` and 4-aligned, the bitmap bit, and no instrumentation (`!native_instrumented`). `native_freeze` (`:76-93`) sets `native_instrumented` when one of these variables is set: `SPU_CALLTRACE`, `SPU_LS_LOWREAD`, `SPU_LS_WATCH`, `SPU_SMC_WATCH`, `SPU_PCHIST`, `SPU_TRACE_CALLS`, `SPU_BOUNDARY_DIR`. `YDKJ_SPU_TRACE`, `SPU_STEPCAP`, `YDKJ_CRI_GATE1TRACE` and `SPU_KH_TRACE` also disable the seam at the dispatch site.

A decline must leave every register, the local store, the host FP state and the TLS telemetry unchanged. The guard may read the context. The guard may not write it.

### 3.3 Budget and telemetry

- The dispatcher passes `remaining` = the local budget (or `UINT64_MAX`) minus the steps, lowered to the legacy `g_spu_interp_budget` ceiling (`spu_interp.c:1067-1071`).
- After an accepted plan, the dispatcher sets `g_spu_interp_last_pc = plan.last_pc` and adds `plan.instructions` to the step count (`:1073-1075`, `:140-141`).
- The interpreter sets `g_spu_interp_last_pc = ctx->pc` before each step (`:1103`). A return at a budget boundary (`:549`) does not refresh it. So `last_pc` is observable: test a budget equal to the exact step count.
- `spu_step` has no delay slot. Every word counts as one step, including `lnop` and `nop`.

### 3.4 What `scripts/check_native_leaf_dispatch.py` proves

The script builds the production `spu_interp.c` with an authored two-instruction leaf and checks the dispatcher, not a game function (`scripts/fixtures/native_leaf_dispatch.c`):

- Mode `normal`: state, stop, budget, IRQ, TLS queue, FP and thread cases. Two contexts run the same program, one with the leaf disabled (reference) and one enabled. The check requires the same result, the same `g_spu_interp_steps`, the same `g_spu_interp_last_pc`, the same `g_spu_interp_budget_hit`, the same `g_spu_trampoline_fn`, `memcmp(actual, ref, sizeof *ref) == 0`, and an unchanged host FP control word (`native_leaf_dispatch.c:164-183`).
- Mode `instrumented`: each trace variable disables the seam.
- Modes `bad`, `plan`, `ambiguous`: the dispatcher aborts with exit 86 and `[spu-native-leaf] invalid execution: ` plus `continuation/status`, `invalid plan` or `ambiguous guards`.
- Mode `tls`: exit 1 with `FAIL caller TLS queue`.
- `legacy-record`: the pre-port interpreter (sha256 `45115b8e…`) and production give the same 56-case record.
- Seven mutants of the dispatcher must fail: `hot-environment-scan`, `missing-seam`, `stop-bypass`, `zero-stop-sentinel`, `budget-bypass`, `legacy-budget-bypass`, `unbudgeted-ceiling-bypass` (`check_native_leaf_dispatch.py:186-199` in the HEAD version).

Result on this host: the HEAD `0251ed0` version exits 0 in 26.5 s and prints `PASS actual interpreter native-leaf state/stop/budget/IRQ/TLS/FP/thread tests and hash-pinned pre-port equivalence; seven unsafe dispatch/environment mutants and faulty TLS callback rejected`. Log: `temp/LeafPlaybook/results/production_dispatch_check_HEAD.log`. See [section 8](#8-observed-breakage) for the staged variant.

## 4. Tools on this host

Every row was run. The exit code is the exit code of the command.

| Need | Command that works | Result |
|---|---|---|
| REA server status | `mcp__rea_binary_session` | Exit 0. Provider `ghidra` available. `hopper` unavailable (`unsupported_host`). `ida` not configured. |
| PPU decompile of the game ELF | `python temp/LeafPlaybook/rea/query_compressor.py --addresses 5da3c0 5d8e94` (Ghidra 12.1.4 headless through the REA bridge `ReaGhidraBridge.java`) | Exit 0 in 16.7 s. Ghidra exit 0. Original project hashes unchanged. |
| SPU disassembly | `python temp/LeafPlaybook/tools/image_check.py 0x2F078 0x2F340` (uses `vendor/ps3recomp/tools/spu_disasm.py`) | Exit 0. |
| Opcode census per function | `python temp/LeafPlaybook/tools/opcode_census.py <image.pic> <base> <spu_recomp.c>` | Exit 0. |
| Identity header | `python temp/LeafPlaybook/tools/gen_leaf_words.py <image.pic> 2EF80 2F078 2F340 <out.h> COMPRESSOR_BLOCK` | Exit 0. |
| Kernel body | `python temp/LeafPlaybook/tools/transcribe_leaf.py <image.pic> 2EF80 2F078 2F340 <out.inc> COMPRESSOR_BLOCK compressor_block` | Exit 0. |
| Dispatch check, HEAD version | `python temp/LeafPlaybook/tools/run_head_check.py` with `MV_CLANG` set | Exit 0 in 26.5 s. |
| Leaf check | `python temp/LeafPlaybook/tools/check_compressor_leaf.py` with `MV_CLANG` set | Exit 0 in 38.9 s. All 12 `clang-cl` builds exit 0. |
| Offline samples | `python temp/frame60/thread_sites.py temp/runs/20261129T203435.574748Z --tid 26300 --depth 9 --top 16` | Exit 0 in 2.8 s. |

### 4.1 What does not work, and the fallback

| Tool | Failure | Fallback |
|---|---|---|
| `mcp__rea_open_binary --path <game ELF>` | Exit 1 in 0.01 s: `{"error":{"code":"target_unavailable","message":"Cannot open artifact: unsupported ELF architecture."}}`. The Windows CLI provider admits x86/x64 PE only (`docs/research/TRANSLATION.md:29-30`). | Ghidra headless through the REA bridge, on a copy of the saved project. Pattern: `docs/research/TRANSLATION.md:20-62` and `temp/frame60/GROUNDING.md`. The script `temp/LeafPlaybook/rea/query_compressor.py` is the working copy. |
| Ghidra for SPU code | Ghidra 12.1.4 has no SPU processor (`temp/frame60/GROUNDING.md:41`). | `vendor/ps3recomp/tools/spu_disasm.py` on the image bytes, and the lifted C of the generated tree. |
| `MV_CLANG` | Not set in a new shell. `clang-cl` is not on `PATH`. | `set MV_CLANG=C:\Program Files\Microsoft Visual Studio\2022\Community\VC\Tools\Llvm\x64\bin\clang-cl.exe`. The scripts take `--compiler`, then `MV_CLANG`, then `CC`. |
| `pwd -W` for `MS_SYMBOL_DIR` | Not accepted by this bash. | Use `$(cygpath -w "$(pwd)")` or a literal Windows path. |

The Ghidra bridge script keeps the rules of the lead: it copies the saved project into a fresh ignored directory, runs with `-process EBOOT_MSMVdbgUS.ELF -noanalysis -readOnly`, checks the ELF sha256 `3e68c72f…`, calls `shutdown`, and compares the file hashes of the original project before and after (`original-preserved.json` has `"equal": true`). Never open the saved project for writing.

Working bridge methods: `ping`, `search_procedures`, `procedure_info`, `procedure_pseudo_code`, `procedure_references` (incoming, outgoing), `read_bytes`, `shutdown`.

## 5. Steps for any function

### Step 1. Choose the function from the ranking

1. Read the committed ranking first. `docs/research/NATIVE_JOB_TIMELINE.md` (section "Native SPU kernels in the race: wait split and lane split") gives the lane-time classes: policy module interpreter 22.3 lane-ms, float helpers 11.6 lane-ms, `spu_csflt` alone 8.0 lane-ms. The interpreted consumers are the policy module interpreter and the float helpers.
2. Read the local re-rank for the current build. At the time of writing: `temp/frame60/BOARD.md:116` (Yd re-rank) and `temp/SpuHot/REPORT.md` (spu_async = 37.87 ms/frame; interpreter stepping plus float helpers = 21 of 72 samples = 11.1 ms/frame). These files are ignored and local.
3. Symbolize the samples offline: `python temp/frame60/thread_sites.py <run-dir> --tid <lane tid> --depth 9 --top 16`. The output shows the nearest lifted symbol under the interpreter frames. The stack scan is a hint and not an unwind.
4. Do not trust an LS address alone. The log line `[spu] img=%d branched into unlifted LS 0x%05X (lr=0x%05X)` (`vendor/ps3recomp/runtime/spu/spu_channels.c:3919-3920`) prints 8 words at the target (`:3931-3938`). Compare these words with the image before you choose. See the trap in [section 6.1](#61-evidence-and-choice).
5. The per-function cost share needs an interpreter PC histogram. No such histogram exists in the runtime at this commit (`SPU_PCHIST` only marks instrumentation, `spu_interp.c:83`). Ask the run-lock owner for a diagnostic run with a histogram before you spend days on a leaf. Mark the share `[INFERENCE]` until then.
6. A function that starts with a DMA transfer or a channel read, or that lies in a region with channel access, is not a leaf candidate with this pipeline. The first sprint found this for the policy module interpreter (22.3 lane-ms per frame, the largest class): each pass starts with DMA and a blocking `rdch`. About 90 percent of its time is per-step overhead (decode and dispatch, and the per-step native gate). For such a class, the lever is the interpreter loop, not a leaf.

### Step 2. Prove the identity of the bytes

1. Find the module: the generated tree registers each image and its stage probes (`build/generated/reused-target/spu/spu_workloads.c`). Note the base, the span and the fingerprints.
2. Find a byte source that you can read offline: the ELF (for embedded jobmods), a `.pic` rebuilt from a staged dump (for runtime-staged modules), or a staged LS dump `spu_staged_miss_<pc>.bin`. Record the sha256 of the source.
3. Verify the binding: compute the production FNV-1a-64 over the segment (basis 1469598103934665603, prime 1099511628211, `spu_workload_fingerprint_raw` in `vendor/ps3recomp/runtime/spu/spu_workload.c`) and compare it with the registered fingerprints. For the example: `python temp/LeafPlaybook/tools/image_check.py 0x2F078 0x2F340`. It printed the four registered fingerprints and the equality of the dump with the `.pic` segment (3328 of 3328 bytes).
4. Disassemble the candidate extent and the functions around it. The lifted tree gives the function extents: `spu_function_table[]` in `build/generated/reused-target/spu/<module>/spu_recomp.c`.

### Step 3. Read the contract

Write down, with the listing as evidence:

- The entry: fall-through from a prologue, a call (`brsl`/`bisl` with a link in r0), or a branch into the middle.
- The registers that the entry state holds, and which code sets them.
- The memory that the function reads and writes, with addresses and sizes.
- The side effects: channels (`rdch`, `wrch`, `rchcnt`), DMA (`lqd`/`stqd` through MFC), `stop`, `sync`. A leaf with channel or DMA side effects needs a different guard and a different fixture. Start with a leaf that has none.
- The exit: `bi r0` (return), `iret`, `stop`, or a tail branch.
- The floating-point operations and their helper functions (`vendor/ps3recomp/runtime/spu/spu_helpers.h`).

### Step 4. Define the extent, the step count and the budget rule

- The extent is `[begin, end)`: the entry PC and the PC after the last word of the function. `begin` must be the PC at which the dispatcher sees the context.
- Count the words per path. For a loop: `steps = loop_steps * trip_count + exit_steps`. The fixture confirms the count through an equal `g_spu_interp_steps`.
- Decide when the guard can compute the trip count. If the guard cannot bound the execution, decline, or use an unbudgeted leaf with the dispatcher limits.
- Choose `last_pc`: the PC of the last executed word, inside the extent.

### Step 5. Generate the identity header and the kernel body

```
python temp/LeafPlaybook/tools/gen_leaf_words.py <image.pic> <base_ls> <begin_ls> <end_ls> <out.h> <PREFIX>
python temp/LeafPlaybook/tools/transcribe_leaf.py <image.pic> <base_ls> <begin_ls> <end_ls> <out.inc> <PREFIX> <fn_prefix>
```

- `gen_leaf_words.py` writes `#define <PREFIX>_IMAGE_SHA256`, `_BEGIN_PC`, `_END_PC` and the word table `<PREFIX>_WORDS[]`.
- `transcribe_leaf.py` writes the kernel as C statements that call the same helpers as the interpreter. The rules are in [Appendix B](#appendix-b-transcription-rules). It stops with `no table entry ... transcribe by hand` for an opcode outside its tables.
- A function with an opcode outside the tables, more than one branch site, or channel calls is transcribed by hand from the listing.

### Step 6. Review the kernel against the listing

Read every generated line next to the disassembly comment on the same line. Check:

- Register numbers, operand order, immediates (RI10 immediates live in bits 14..23, RI16 in bits 7..22).
- The loop condition and the trip count.
- The load and store offsets.
- The exit sequence: the kernel does not execute `bi r0`. The guard computes `resume_pc = gpr[0]._u32[0] & 0x3FFFC` and `execute` sets `c->pc = plan->resume_pc`.

### Step 7. Write the guard

The guard is `prepare`. It returns 0 to decline and 1 to accept. The guards of the example, in order (`temp/LeafPlaybook/kernel/compressor_block_leaf.c:59-77`):

1. Mode switch (an `atomic_int` set from an environment variable): reference mode returns 0.
2. `c->pc == BEGIN_PC`.
3. `c->irq_saved == 0`: with a saved interrupt, `bi r0` is an interrupt return (`SPU_IRET_BAIL`, `spu_interp.c:424-431`).
4. `resume_pc` outside the extent (the dispatcher makes a violation fatal).
5. Code identity: every word of the extent equals the table (`code_matches`, `:31-37`).
6. Bounded execution: the trip count is computable (`trip_count`, `:40-45`).
7. No self-modifying code: the store range of the kernel does not intersect the extent (`stores_hit_code`, `:50-55`).
8. `steps <= remaining`.

Then fill the plan: `instructions`, `last_pc`, `resume_pc`, `execute`, `cookie`. Decline means: return 0 before you write anything.

### Step 8. Write the fixture (the equivalence test)

Copy `scripts/fixtures/native_leaf_dispatch.c`. Keep the stub block (`:53-80`) and the FP helpers (`:21-41`). Copy `compare()` (`:164-183`) and extend it.

Input set:

- Load the private image into local store at its base. Use `argv` for the path.
- Enter through the real prologue with realistic register values. Use a link register that points to a `STOP`.
- Fill the input block with a deterministic generator (splitmix64, reset per program). Use several patterns: audio-like values (magnitude below 1, exponents down to denormals), specials (plus and minus zero, denormals, plus and minus infinity, NaN, 1.0, 3.0, 512.0), loud values, all zero, unrestricted 32-bit patterns.
- Iterate the input arguments: for the example 6 block counters × 6 parameters × 5 patterns = 180 full runs.
- Poison the output block (for example `0xDEADBEEF`), so that a missing store shows.
- Run every case under the 4 host rounding modes.

Cases that must decline (planned leaf executions = 0):

- A budget below the step count, around the prologue and around the loop head. Include a budget equal to the exact step count: it exposes `last_pc`.
- A resume at the leaf entry after a budget stop (two run steps).
- A legacy `g_spu_interp_budget` ceiling below the step count.
- `list_stall_mask` set.
- A pending unmasked interrupt (a real handler: `BRA` at LS 0 to a `STOP`).
- `irq_saved` with `irq_resume_pc` equal to the link.
- A stop PC inside the extent.
- A patched word in the extent (same behavior: `lnop` to `nop`; different behavior: an immediate changed).
- Stores that overlap the extent (self-modifying code).

Assertions per case, reference against candidate:

| Compare | Meaning |
|---|---|
| Return value of `spu_interp_run_until_budget` | Same stop or same budget end. |
| Sum of `g_spu_interp_steps` over the run steps | Same instruction count. |
| `g_spu_interp_last_pc` | Same last executed PC. |
| `g_spu_interp_budget_hit` | Same legacy ceiling report. |
| `g_spu_trampoline_fn` | Same caller TLS queue. |
| `memcmp(actual, ref, sizeof *ref) == 0` after `actual->ls = ref->ls` | Same 128 registers, same local store, same context fields. Print the first differing byte. |
| Host FP control word (`_mm_getcsr`) | Unchanged by the kernel. |
| Leaf call counter | Equal to the planned number of accepted plans. |

The reference is the same program with the leaf in reference mode. Exit codes: 0 on PASS, 1 on FAIL, 86 on a dispatcher abort.

### Step 9. Write the check script

Copy the build function of `scripts/check_native_leaf_dispatch.py` (`:37-55` in the HEAD version). Keep:

- The link line of the HEAD `0251ed0` version: instrumented `spu_interp.c`, the fixture, the kernel, `spu_drain.c`, `spu_float_simd.c`, the generated `owned-config-boundary.c`, and `owned-job-dump.c`.
- The flags: `/nologo /std:c17 /Gy /Gw /O2 /UNDEBUG /D_CRT_SECURE_NO_WARNINGS /Ivendor/ps3recomp/include /I<spu dir> /Fo<dir>\ /Fe<exe> /link /OPT:REF`.
- The environment without `SPU_`, `SPURS_`, `YDKJ_`, `LBP_`, `GH3_` variables.
- The `getenv` counting shim, inserted before the anchor comment `/* Work descriptor for the next SYS_SPU_THREAD_STOP_RECEIVE_EVENT service`.

Add for a leaf:

- Two runs of the production binary: mode `normal` and mode `reference`. Mode `reference` must plan 0 leaf executions and must still pass the parity.
- A mutant list. Each mutant replaces one text in one unit and must make the fixture fail. Cover: one kernel statement, the step count, `last_pc`, `resume_pc`, every guard, and one identity word.
- Write all units into the build directory of each mutant. `#include "..."` searches the directory of the including file first. A mutated body that lies elsewhere is not compiled.
- A record JSON with every command, every exit code and the first FAIL line.

### Step 10. Run the check and read the record

```
set MV_CLANG=C:\Program Files\Microsoft Visual Studio\2022\Community\VC\Tools\Llvm\x64\bin\clang-cl.exe
python temp/LeafPlaybook/tools/check_compressor_leaf.py
```

The check passes when: every build exits 0, both modes exit 0 with a `PASS` line, every mutant with `must_fail` exits 1, and a documented survivor exits 0.

### Step 11. Bind the leaf into the game build

This step changes tracked files. Follow `docs/REPOSITORY.md` before you stage.

1. Put the kernel (`.c` or generated units) and the guard (`<name>_adapter.cpp`) under `src/motorstorm/`.
2. Add a `PORT_NATIVE_<NAME>` option in `src/motorstorm/native_world.cmake`. The option appends the sources to `baseline_sources` and sets `INCLUDE_DIRECTORIES "${PS3RECOMP_DIR}/runtime/spu"` (`native_world.cmake:197-203`). `SPU_SIMD` is a global compile definition of the game build (`CMakeLists.txt:79-83`, option `PORT_SPU_SIMD`). `spu_float_simd.h` sets `SPU_SF_FAST`. The interpreter and the kernel see the same helper forms.
3. For an embedded jobmod, generate the identity at configure time as `PORT_NATIVE_PARTICLE_THRESHOLDS` does (`native_world.cmake:204-220`, `scripts/native_particle_binding.py`: a `Contract` with ELF sha256, offset, address, size and code sha256). For a runtime-staged module, the identity comes from the staged dump. Never copy game bytes into a committed file.
4. Register at static init. Abort when `spu_native_leaf_register` returns -1.
5. Add a mode variable (reference, shadow, native) as `threshold_adapter.cpp` does with `MS_NATIVE_PARTICLE_THRESHOLDS`. Shadow mode runs both and logs `NATIVE_<NAME>_DIFF byte=%zu native=%02x reference=%02x`.
6. Run `python scripts/check_repository.py` and `python scripts/check_docs.py` before you stage.
7. Add a section to `docs/NATIVE_GAME.md`: what is bound, what is verified, what is not.

### Step 12. Hand off the A/B run to the run-lock owner

Give the owner:

- The commit hash and the options: `PORT_NATIVE_<NAME>=ON`, mode `reference` for arm A and mode `native` for arm B.
- The build rule: a build without `--capture-jobs`, run options `--native-owned-jobs --jobmod-header-fnv` (`docs/RUNTIME_CHANGES.md:78-79`). A capture build keeps all SPU jobs in the interpreter.
- The comparison rule: the same race frames for both arms, race frames 1100 to 1400 and 1500 to 1800, median and p95 of each range, count of frames above 150 ms (`docs/OPERATIONS.md:1128-1141`).
- The run rule: one owned run at a time (`docs/RUNTIME_CHANGES.md:77`).
- The acceptance: zero `NATIVE_<NAME>_DIFF` lines in shadow mode, zero `[spu-native-leaf] invalid execution` lines, a leaf call count above 0.

### Step 13. Documentation and provenance

- `docs/NATIVE_GAME.md`: one section per native leaf, with the address, the extent, the identity hash and the check command.
- `docs/VENDOR.md`: add a section only when a fork runtime file changes (`vendor/ps3recomp/runtime/...`). The rule is "one source of edits: the fork" (`docs/VENDOR.md:3-13`, `docs/RUNTIME_CHANGES.md:44-82`): branch from `combined`, atomic Conventional Commits, check in the fork, draft PR, carry into `vendor/ps3recomp` with `fork <hash>`, add `scripts/check_<topic>.py`, measure, write the `combined` hash. A leaf in `src/motorstorm/` does not change a runtime file. It needs no VENDOR section.

## 6. Worked example: the compressor block loop at LS 0x2F078

### 6.1 Evidence and choice

- The function is the body of the mstream DSP compressor of the audio system. The PPU owner is `evo::audio::DspEffectCompressor` (see [section 6.9](#69-ppu-owner-through-ghidra)).
- The module is runtime-staged. The debug EBOOT does not embed it. The byte source is the rebuilt image `mstream_dsp_dbg_compressor.pic` (sha256 `d12836c68f68a920f151dd45a4e1af1ec91db61d7547a0529d73e57711d0bb25`, 3652 bytes, ELF32 big-endian, machine 23 "SPU", one executable `PT_LOAD` of 0xD00 bytes at module offset 0x80). A staged LS dump `spu_staged_miss_2F010.bin` (sha256 `852462ee…`) holds the same bytes (3328 of 3328 equal).
- Image 20 is staged at LS `0x2EF80` with span `[0x2EF80, 0x2FD00)`. The Yd run logged `[spu-ovl] staged-codec probe HIT: image 20 staged at LS 0x2EF80 span 0xD80 -- dispatching natively (link-base lift 0x32880)` 15 times.
- The local ranking names the class, not the function: interpreter stepping plus interpreter float helpers = 11.1 ms/frame of the 37.87 ms/frame of `spu_async` (`temp/SpuHot/REPORT.md`). The samples under `interp_run_until_impl` show the nearest lifted symbol `mstream_dsp_dbg_compressor_b2EF80_spu_func_0002FB10` (a stale stack value, a hint).
- **Trap.** The Yd log also has `[spu] img=1 branched into unlifted LS 0x2F078 (lr=0x043D0)` once and `[spu] img=1 interpreting unlifted LS 0x2F078 (runtime-loaded code)` 7 times. The log prints the "branched" line once per site. It prints at most 8 "interpreting" lines in total, over all sites. The 7 lines are not an event count. The 8 words that the "branched" line prints at the target are not the words of the compressor image at that address. A search of 9297 `.pic`, `.bin` and ELF files under `temp/legacy/recomp/spu` and `temp/legacy/recomp/out/debug_feasibility` found no match. Another module occupied LS `0x2F078` at that moment. The log line is not evidence that the compressor function ran in the interpreter.
- **Decision.** This function is the worked example for mechanical reasons: 178 words, one loop with one backward branch, float-heavy (fm, fma, fa, fnms, frest, fi, frsqest, cgt, selb, shufb), no channel, DMA, `stop` or `sync` operation. Its cost share is `[INFERENCE]`. The run-lock owner must confirm it with an interpreter PC histogram before a measured build.

### 6.2 Address and extent

| Item | Value | Evidence |
|---|---|---|
| Module | `mstream_dsp_dbg_compressor`, image 20 | `build/generated/reused-target/spu/spu_workloads.c` |
| Staging base | LS `0x2EF80`, span `[0x2EF80, 0x2FD00)` | same |
| Registered stage probe for this module | fingerprint `0x3F57764801E41780`, entry `+0x4B0`, segment `+0x80`, size `0xD00` | same; `image_check.py` reproduced the fingerprint |
| Function entry | LS `0x2F078`, module offset `+0xF8` | `spu_recomp.c:44` (`..._spu_func_0002F078`) |
| Extent | `[0x2F078, 0x2F340)`, 178 words; the next entry is `0x2F340` | `spu_recomp.c` function table; `temp/LeafPlaybook/compressor_2F078_disasm.txt` |
| Prologue | `0x2F010..0x2F074`, 26 words, falls through to `0x2F078` | `spu_recomp.c:14` |
| Loop body | `0x2F078..0x2F1DC`, 90 words per iteration | listing; `transcribe_leaf.py` |
| Loop branch | `0x2F1DC brz r2, 0x2F078` (the only branch site) | listing |
| Exit block | `0x2F1E0..0x2F338`, 87 words, ends with `0x2F338 bi r0` | listing |
| Never executed | `0x2F33C lnop` | listing |
| Callers of the prologue | the lifted `..._spu_func_0002F908` (`spu_link(0x2F95C)`, `spu_recomp.c:647`) is the only lifted caller | generated tree |
| Observed link | `lr=0x043D0` (the call site of entry `+0x888`, LS `0x2F808`) | `spu_workloads.c` comment; Yd log |

### 6.3 Register and memory contract

Entry of the prologue `0x2F010`: r3 = input block pointer, r4 = output block pointer, r5 = block counter, r6 = compare parameter, r0 = link.

The prologue sets the state for the loop head `0x2F078`:

| Register | Value at `0x2F078` |
|---|---|
| r22 | input pointer (copy of r3) |
| r21 | output pointer (copy of r4) |
| r36 | 0 (loop counter, lane 0) |
| r37 | 0 (accumulator) |
| r25 | 0 |
| r26 | `ilhu 0x4040` = 3.0f in each lane |
| r23 | word-splat of (r5 lane 0 minus 1) |
| r24 | word-splat of r6 lane 0 |
| r20, r35, r19, r33, r18, r28, r27 | `lqr` loads from `0x2FC00, 0x2FC10, 0x2FC20, 0x2FC30, 0x2FC40, 0x2FC50, 0x2FC60` (constant table inside the image data) |
| r34, r32, r31, r30, r29 | `lqr` loads from `0x2FBF0, 0x2FC70, 0x2FC80, 0x2FC90, 0x2FCA0` |
| r1 | r1 minus 48 (the exit block adds 48 back) |

Per iteration:

- Reads 8 quadwords with `lqd` from `[r22+0x00, 0x10, 0x20, 0x30, 0x40, 0x50, 0x60, 0x70]`.
- Writes the same 8 quadwords with `stqd` to `[r21+0x00..0x70]`.
- r22 and r21 increase by 128. r32, r31, r30, r29 increase by 16. r36 increases by 8.
- The accumulator r37 takes the sum of the four `fma` results of the iteration.
- The loop repeats while lane 0 of r36 is not 256: 32 iterations from r36 = 0. The function reads 4096 bytes and writes 4096 bytes.

Exit:

- The exit block computes reciprocal and reciprocal-square-root estimates (`frest`, `frsqest`, `fi`, Newton steps with `fnms` and `fma`), inserts the four lane results into r37 with `cwd` masks and `shufb`, and forms horizontal sums.
- `ai r1, r1, 48` restores the stack pointer. `bi r0` returns. The result register is r3.

### 6.4 What the native C replacement must reproduce

| Topic | Requirement | How the example meets it |
|---|---|---|
| ABI | The leaf starts at `begin` with the context as the only state. It returns with `pc = gpr[0]._u32[0] & 0x3FFFC`. | Guard computes `resume_pc`; `execute` sets `c->pc`. |
| Endianness | Local store holds big-endian words. Register lanes are `_u32[0..3]` in guest lane order. The kernel never converts bytes itself. | Loads and stores go through `spu_ls_read128` and `spu_ls_write128` (`spu_context.h`), as in the interpreter (`spu_interp.c:245-252`). |
| Address masking | `lqd`/`stqd` mask the address with `SPU_LS_MASK & ~0xF` and route through the `g_spu_ls_gate` probes. | The helpers do both. |
| FP behavior | Bit-exact results, also for zero, denormal, infinity and NaN inputs. | The kernel calls the same helpers as the interpreter: `spu_fm`, `spu_fma`, `spu_fa`, `spu_fnms`, `spu_frest`, `spu_fi`, `spu_frsqest` (`spu_helpers.h`; slow forms in `spu_float_simd.c`). |
| Host FP state | The host control register is unchanged. | The fixture asserts `_mm_getcsr` under 4 rounding modes. |
| Side effects | Only the 128 register file, the stack pointer and the output block. No channel, DMA, `stop` or `sync`. | The opcode census shows `cgt`, `lqd`, `stqd`, `fm`, `fma`, `fa`, `fnms`, `selb`, `shlqbyi`, `rotqbyi`, `shufb`, `frest`, `fi`, `frsqest`, `cwd`, `ceqi`, `ai`, `ilhu`, `iohl`, `ori`, `brz`, `bi`, `lnop` only. |
| Step count | 26 (prologue) + 90 × 32 + 87 = 2993. | Observed: `[pm-iret] interp bail -> pc=0x043D0 ... steps=2993`; fixture compares the summed steps. |
| Last PC | `0x2F338` (`bi r0`). | Plan `last_pc`; tested by budget 2993. |
| Self-modifying code | The interpreter would execute stored bytes. The kernel executes the reviewed words. | Guard `stores_hit_code`. |
| Interrupt return | With `irq_saved`, `bi r0` returns from an interrupt. | Guard declines. |

### 6.5 Kernel

Three units in `temp/LeafPlaybook/kernel/`:

- `compressor_block_words.h` (generated): image sha256, `BEGIN_PC`, `END_PC`, the 178 words.
- `compressor_block_body.inc` (generated, 198 lines): `compressor_block_iteration(c)` (the 90-word loop body) and `compressor_block_exit(c)` (the 87-word exit block). Each line carries the address, the opcode word and the disassembly in a comment. Example of the form: `g[12] = spu_cgt(g[20], g[23]); /* 0x2F078 cgt $r12, $r20, $r23 */`.
- `compressor_block_leaf.c` (hand-written, 96 lines): guards, `execute`, `compressor_block_leaf_register()`.

`execute` (`compressor_block_leaf.c:79-86`):

```c
static void execute(spu_context* c, const spu_native_leaf_plan* plan) {
    atomic_fetch_add(&calls, 1);
    do {
        compressor_block_iteration(c);
    } while (COMPRESSOR_BLOCK_LOOP_CONDITION);   /* c->gpr[2]._u32[0] == 0u */
    compressor_block_exit(c);                    /* ends with bi r0 */
    c->pc = plan->resume_pc;
}
```

The plan (`:71-75`): `instructions = 90 * n + 87` (n = trip count), `last_pc = 0x2F338`, `resume_pc = gpr[0]._u32[0] & 0x3FFFC`, `execute`, `cookie = NULL`.

### 6.6 Guard details

`trip_count` (`compressor_block_leaf.c:40-45`): k = lane 0 of r36 as int32. k = 256 gives n = 1 (a do/while runs once, then 264). 0 <= k < 256 with k mod 8 = 0 gives n = (256 - k) / 8. Other values decline.

`stores_hit_code` (`:50-55`): lo = r21 lane 0 masked to 256 KiB and 16-byte aligned; hi = lo + 128 × n; a range that wraps at `0x40000` is split. The guard declines when the range intersects `[0x2F078, 0x2F340)`.

### 6.7 Fixture

`temp/LeafPlaybook/fixture/compressor_block_fixture.c` (284 lines). Usage: `fixture.exe <normal|reference> <image.pic>`.

- Loads the executable segment of the `.pic` (0xD00 bytes) at LS `0x2F000`.
- Input block at LS `0x01000`, output block at LS `0x02000` (poison `0xDEADBEEF`), stack pointer `0x3FF00`.
- Entry at `0x2F010` through the real prologue, stop at `LINK_PC = 0x043D0` (`STOP 0x2000`).
- 180 full runs; budgets 1, 25, 26, 27, 116, 656, 992, 2992, 2993, 2994, 100000; legacy ceilings 100, 2992, 2993, 5000; the decline cases of [step 8](#step-8-write-the-fixture-the-equivalence-test); 4 rounding modes.
- The fixture sets `LEAF_FIXTURE_VERBOSE=1` to print `case <name>` lines. The check does not set it.

Result of the production binary in mode `normal`: `PASS normal mode: 824 compares, 752 leaf executions, whole-context parity against the interpreter, 4 host rounding modes`. Mode `reference`: 824 compares, 0 leaf executions.

### 6.8 Check script, commands and exit codes

`temp/LeafPlaybook/tools/check_compressor_leaf.py` (168 lines). It generates the two units, builds the production binary with the HEAD `0251ed0` link line, runs both modes, builds 11 mutants, and writes `temp/LeafPlaybook/results/check_compressor_leaf.json`.

Production command (from `temp/LeafPlaybook/build/production/command.json`), exit 0:

```
clang-cl.exe temp\LeafPlaybook\build\instrumented-interpreter.c temp\LeafPlaybook\fixture\compressor_block_fixture.c temp\LeafPlaybook\build\production\compressor_block_leaf.c vendor\ps3recomp\runtime\spu\spu_drain.c vendor\ps3recomp\runtime\spu\spu_float_simd.c temp\LeafPlaybook\build\owned-config-boundary.c temp\LeafPlaybook\build\owned-job-dump.c /nologo /std:c17 /Gy /Gw /O2 /UNDEBUG /D_CRT_SECURE_NO_WARNINGS /Ivendor\ps3recomp\include /Ivendor\ps3recomp\runtime\spu /Itemp\LeafPlaybook\build\production /Fotemp\LeafPlaybook\build\production\ /Fetemp\LeafPlaybook\build\production\fixture.exe /link /OPT:REF
```

Full run (2026-11-30): exit 0 in 38.9 s.

| Build | Exit |
|---|---|
| `gen_leaf_words.py` | 0 |
| `transcribe_leaf.py` | 0 |
| production | 0 |
| 11 mutants | 0 each |

The only compiler warning is the existing one in `spu_drain.c(497)`.

Mutants:

| Mutant | Unit | Change | Result |
|---|---|---|---|
| `no-code-identity` | leaf | remove the identity guard | Exit 1: `FAIL patched ai +16 (16 iterations): leaf executions (got 1, planned 0)` |
| `swapped-selb-operands` | body | swap two operands of the first `selb` at `0x2F078` | Exit 1: `FAIL complete context parity: first differing byte 32 (native CA reference 3B)` |
| `loop-counter-16` | body | `ai r36, 8` becomes `ai r36, 16` | Exit 1: `first differing byte 289 (native 01 reference 02)` |
| `accumulator-fm` | body | `fa r37` becomes `fm` | Exit 1: `first differing byte 32 (native 00 reference 15)` |
| `steps-plus-one` | leaf | `instructions = steps + 1` | Exit 1: `steps 2994/2993` |
| `no-smc-guard` | leaf | remove `stores_hit_code` | Exit 1: `FAIL stores overwrite the exit (SMC): leaf executions (got 1, planned 0)` |
| `no-irq-guard` | leaf | remove the `irq_saved` decline | Exit 1: `FAIL irq_saved at the link: leaf executions (got 1, planned 0)` |
| `resume-plus-four` | leaf | `resume_pc + 4` | Exit 1: `result 0000/43D0 steps 2994/2993 last 043D4/043D0` |
| `wrong-identity-word` | words | one identity word changed | Exit 1: `leaf executions (got 0, planned 1)` |
| `last-pc-lnop` | leaf | `last_pc = 0x2F33C` | Exit 1: `FAIL budget 2993: ... last 2F33C/2F338` |
| `no-remaining-check` | leaf | remove `steps > remaining` | Survives, exit 0, by design: the dispatcher enforces the budget (`plan.instructions > remaining`, `spu_interp.c:125`). |

Final line: `PASS compressor block leaf: interpreter parity on ... 824 compares, 752 leaf executions ...; 10 kernel/guard/identity mutants rejected, 1 documented survivor`.

Lessons from the scratch runs:

1. RI10 immediates live in bits 14..23 (`spu_interp.c:167`). A fixture patch that adds `8 << 7` changes the register field, not the immediate.
2. A mutated unit must sit next to the file that includes it.
3. Mode `reference` plans 0 leaf executions. The fixture must use that number.
4. The budget equal to the step count is the case that exposes `last_pc`.

### 6.9 PPU owner through Ghidra

Command: `python temp/LeafPlaybook/rea/query_compressor.py --addresses 5da3c0 5d8e94`. Output directory: `temp/LeafPlaybook/rea/compressor-20261130T014821/`.

| Query | Result |
|---|---|
| `search_procedures` "DspEffectCompressor" | `DestroyEffect` `0x5d8e44`, `SetAnalysis` `0x5d8e88`, `Enable` `0x5d8e94`, `Disable` `0x5d9178`, `CreateEffect` `0x5da3c0`, constructors `0x5dc5fc`, `0x5dc780`, destructor `0x5dc904` |
| `search_procedures` "cellMSFXCompressor" | `cellMSFXCompressorInitCalc` `0xc50cc0`, `cellMSFXCompressorInitApply` `0xc50d64` |
| `procedure_info` `0x5da3c0` | `CreateEffect`, 232 bytes, 1 basic block, body `0x5da3c0..0x5da4a7` |
| `procedure_pseudo_code` `0x5da3c0` | Allocates 0x30 bytes for the effect, constructs `DspEffect` with a name at `0x100136e0`, sets the vtable, allocates 0x30 bytes aligned to 0x80 for the parameters, copies 12 parameter words, stores the parameter pointer at word 9. |
| `procedure_references` incoming | `0x601720`, `0x601980`, `0xe5dc20` |
| `procedure_references` outgoing | `AudioSystemBase::MemMalloc` `0x5c21a8`, `DspEffect` constructor `0x5d6390`, `AudioSystemBase::MemMallocAlign` `0x5c21ec` |
| `procedure_info` `0x5d8e94` | `Enable(int,int)`, 740 bytes, 5 basic blocks |
| `procedure_pseudo_code` `0x5d8e94` | Reads the PIC module for the effect: `func_0x005d60a0(voice, index, DspEffect::picModules[this->module])`, then sets two parameter blocks and the output format. |
| `read_bytes` | 64 bytes at each entry |

`[INFERENCE]` The SPU job is issued by the mstream DSP job code, not by `CreateEffect` or `Enable`. `Enable` binds the module through `DspEffect::picModules`. The SPU entry `+0x888` (LS `0x2F808`) is the job entry with the call site `0x043D0`.

## 7. What a native run must still confirm

The checks prove byte equivalence on fixture inputs. A native run must confirm:

1. **Reach.** The leaf executes in a real race: the leaf call counter is above 0, and the run log has no `[spu-native-leaf] registration rejected` line.
2. **Cost share.** The leaf is hot. The run-lock owner needs an interpreter PC histogram (a diagnostic build; no histogram exists at this commit). Compare the lane-ms of the function before and after.
3. **In-game equivalence.** Shadow mode compares native against interpreter on the real inputs of the game. The log must have zero `NATIVE_<NAME>_DIFF` lines over a full race. For an audio function, also confirm that the audio output is unchanged. The fixture covers the function on authored inputs. It does not cover the DMA that feeds the input block.
4. **Dispatcher health.** The log has no `[spu-native-leaf] invalid execution` line (abort). The log has no `ambiguous guards` line.
5. **Speed.** Arm A (reference) and arm B (native) over the same race frames. State the median and the p95 of frames 1100 to 1400 and 1500 to 1800 and the count of frames above 150 ms (`docs/OPERATIONS.md:1128-1141`). The race spread is about 12 ms in the median. A leaf below that band needs more than one pair of runs.
6. **Determinism.** The race state after the run is the same for both arms, as the team compares runs today.

A leaf with channel or DMA side effects needs one more item: the order and the timing of the side effects relative to the job. The fixture of this page does not model time.

## 8. Lesson: sync the worktree after a commit made outside it

The lead commits with a scratch archive and `git commit-tree`, without a checkout. The working copies in the shared worktree then stay at the old content, and the index holds the old blobs. `git status` shows the files as staged changes. A normal `git commit` in that worktree commits the old content and reverts the change.

- Observed on 2026-11-30: seven files of commits `0251ed0` and `44d201f` showed this state in `E:/GitRepos/motorstorm-deformation-depth`. The old copy of `scripts/check_native_leaf_dispatch.py` did not link `owned-job-dump.c` and exited 1 at link on `g_spu_job_dump`.
- Repair: confirm that the index blob equals the blob before the commit (`git rev-parse :<path>` against `<commit>^:<path>`), then run `git checkout HEAD -- <paths>` in that worktree.
- For a check that fails in a worktree, compare the file with HEAD first. The failure can be a stale copy.

## Appendix A: Interpreter rules a kernel must honor

| Rule | Evidence |
|---|---|
| No delay slot. A branch sets the next PC at once. | `case SPU_brz: if (PREF(DST) == 0) next = d.tgt;` (`spu_interp.c:412`) |
| `bi` sets `next = PREF(A) & 0x3FFFC` and then `SPU_IRET_BAIL`. | `:431`, `:424` |
| An interrupt return (`bi` with `irq_saved` and the target equal to `irq_resume_pc`) returns 2 from `spu_step`. The loop arms `g_spu_trampoline_fn = spu_indirect_branch` and returns. | `:1160-1192` |
| `stop` sets `stop_code` and returns 1. The loop returns the stop code. | `:444` |
| RRR instructions write the `rc` register: `DSTC = spu_fma(A,B,T)` (`dest = rc`, sources `ra`, `rb`, `rt`). | `:374`, `:376`, `:326` |
| RI10: `i10 = sx((insn >> 14) & 0x3FF, 10)`. RI16: bits 7..22. RI18: bits 7..24. `lqd`/`stqd` use `i10 << 4`. | `:167-169`, `:245-252` |
| `lqd` and `stqd` mask the address with `SPU_LS_MASK & ~0xF` and pass the `g_spu_ls_gate` probes. | `spu_context.h` |
| Every word is one step, including `lnop` and `nop`. | `spu_step` |
| `g_spu_interp_last_pc = ctx->pc` before each step. A budget return does not refresh it. | `:1103`, `:549` |
| `selb(a, b, c)` = `(a & ~c) \| (b & c)`. `shlqbyi(a, sh)` with `sh &= 0x1F`, zero fill. | `spu_helpers.h` |
| The helpers are `static inline` in `spu_helpers.h`. Conditional SIMD forms (`SPU_SIMD`, `SPU_SF_FAST`) are bit-exact to the scalar bodies. Slow forms: `spu_float_simd.c`. | `spu_helpers.h` |
| `frest` of zero or a denormal gives the sign bit plus `0x7FFFFFFF`. | `spu_helpers.h` |
| The interpreter and the kernel compile with the same helper definitions in one build. A fixture must do the same. | `native_world.cmake` pairs a kernel with its adapter; `CMakeLists.txt:79-83` |

## Appendix B: Transcription rules

`transcribe_leaf.py` turns each decoded word into one C statement. `g` is `c->gpr`.

| Form | Opcodes | Statement |
|---|---|---|
| RR | `fa`, `fm`, `cgt`, `fi`, `frest`, `frsqest`, `shufb`, `selb`, `rotqbyi`, `cwd`, `ceqi`, `ai`, `ori` | `g[rt] = spu_<op>(g[ra], g[rb])` or the immediate form of the interpreter |
| RRR | `fma`, `fnms`, `selb`, `shufb` | `g[rc] = spu_<op>(g[ra], g[rb], g[rt])` |
| RI10 / RI16 / RI18 | `ai`, `ilhu`, `iohl`, `ori`, `cwd`, `shlqbyi`, `rotqbyi` | immediate from the decode fields of the interpreter |
| Memory | `lqd`, `stqd` | `spu_ls_read128(c, g[ra]._u32[0] + (uint32_t)I)`, `spu_ls_write128(...)` |
| Pure immediate | `ilhu`, `il`, `ila` | `g[rt] = spu_splat_u32(imm << 16)` and similar |
| No operation | `lnop`, `nop`, `hbr`, `hbra`, `hbrr`, `sync`, `dsync` | comment only |
| Loop | one backward `brz` or `brnz` | `do { ... } while (g[r]._u32[0] == 0u)` or `!= 0u` |

The transcriber stops with an assertion when it finds a second branch site, a forward branch, or an opcode outside the tables. Then transcribe by hand from the listing, one statement per word, with the address and the disassembly in a comment.

## Appendix C: Scratch file map

All paths are relative to the worktree root. The directory is ignored.

| Path | Content |
|---|---|
| `temp/LeafPlaybook/tools/image_check.py` | image binding check and disassembly; usage `image_check.py <begin> <end>` |
| `temp/LeafPlaybook/tools/opcode_census.py` | opcodes per lifted function of one image |
| `temp/LeafPlaybook/tools/gen_leaf_words.py` | identity header generator |
| `temp/LeafPlaybook/tools/transcribe_leaf.py` | kernel body generator |
| `temp/LeafPlaybook/tools/check_compressor_leaf.py` | leaf check (build, modes, mutants, record) |
| `temp/LeafPlaybook/tools/check_native_leaf_dispatch_HEAD.py`, `run_head_check.py` | HEAD copy of the dispatch check and its runner |
| `temp/LeafPlaybook/kernel/compressor_block_words.h`, `compressor_block_body.inc`, `compressor_block_leaf.c` | the three kernel units |
| `temp/LeafPlaybook/fixture/compressor_block_fixture.c` | the fixture |
| `temp/LeafPlaybook/rea/query_compressor.py` | Ghidra-through-REA bridge query |
| `temp/LeafPlaybook/rea/compressor-20261130T014821/` | bridge results (JSON per query, `original-preserved.json`) |
| `temp/LeafPlaybook/rea/open_binary_ppc.*` | the failed `mcp__rea_open_binary` call |
| `temp/LeafPlaybook/build/<binary>/command.json`, `build.log` | every clang-cl command and its log |
| `temp/LeafPlaybook/results/check_compressor_leaf.{json,log,time}` | record of the last full check |
| `temp/LeafPlaybook/results/production_dispatch_check_HEAD.{log,time}` | HEAD dispatch check |
| `temp/LeafPlaybook/production_dispatch_check.log` | staged dispatch check (failure) |
| `temp/LeafPlaybook/compressor_2F078_disasm.txt` | listing of the extent |
| `temp/LeafPlaybook/yd_tid26300_sites.txt` | symbolized samples of the Yd lane thread |
