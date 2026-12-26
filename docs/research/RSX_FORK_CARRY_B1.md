# Fork carry B1: the D3D12 renderer chain into ps3recomp

Issue: [#333](https://github.com/robbe1912/motorstorm-mv-recomp/issues/333),
P1. The game tree copies `vendor/ps3recomp` from the fork
`robbe1912/ps3recomp`. Nobody edits the copy by hand
([`docs/VENDOR.md`](../VENDOR.md)). The runtime changes of the game must
therefore exist in the fork before the game tree can keep them.

This page is the handoff for one open part: the file
`libs/video/rsx_d3d12_backend.c` of game commit `c93956c399`
(`perf(rsx): cut the renderer chain`, 2026-12-15). The fork branch
`carry/issue-333-runtime` carries 13 other files of that commit. It does not
carry the backend file. All numbers below come from `git` and from GNU
`patch` on the two revisions of section 1. Section 11 gives the commands.

## 1. Revisions

| Side | Repository | Revision | Backend file |
|---|---|---|---|
| Game head | `robbe1912/motorstorm-mv-recomp` | [`c93956c399`](https://github.com/robbe1912/motorstorm-mv-recomp/commit/c93956c399) | 14193 lines |
| Game base | same | `c93956c399^` | 12408 lines |
| Fork base | `robbe1912/ps3recomp` | `combined` at [`a9585cf7`](https://github.com/robbe1912/ps3recomp/commit/a9585cf7) | 7930 lines |

- The fork holds the file at `libs/video/rsx_d3d12_backend.c`. The game holds
  it at `vendor/ps3recomp/libs/video/rsx_d3d12_backend.c`.
- The fork backend file at the head of the carry branch is byte-equal to the
  file at `a9585cf7` (`git diff --stat a9585cf7 3e4955d4 -- libs/video/rsx_d3d12_backend.c`
  prints nothing). Line numbers of the fork file below are those of
  `a9585cf7`.
- The game file is 6263 lines longer than the fork file.

## 2. State of the fork branch

Branch `carry/issue-333-runtime` in `robbe1912/ps3recomp`, based on
`combined` at `a9585cf7`. Head
[`3e4955d4`](https://github.com/robbe1912/ps3recomp/commit/3e4955d43d88590fe359dfad5a900cc8b4c47acd).
One fork commit matches one game commit. No pull request is open.

| Fork commit | Game commit | Files | Size |
|---|---|---|---|
| `bbdbccc4` perf(rsx): cut the renderer chain | `c93956c399` | 13 | +614 / -4 |
| `20e7e1f2` perf(spu): block in lock line waits | `82db367846` | 6 | +344 / -10 |
| `0c73e9af` fix(spu): float trust scope for helpers | `60f3906a78` | 0 | empty; records the game commit |
| `3e4955d4` perf(rsx): decode table and cold method ladder | `23a7285f` | 1 | +138 / -40 |

Diff from `a9585cf7`: 19 files, +1095 / -53.

Files of `bbdbccc4`: `libs/video/cellGcmSys.c`, `rsx_bytes.h` (new),
`rsx_commands.c`, `rsx_commands.h`, `rsx_d3d12_backend.h`,
`rsx_d3d12_batch_targets.inc` (new), `rsx_draw_window.h` (new),
`rsx_fp_decompiler.c`, `rsx_fp_decompiler.h`, `rsx_fp_snapshot.h`,
`runtime/platform/tests/test_native_short_sleep.c`, `runtime/syscalls/sys_timer.c`,
`runtime/syscalls/sys_timer.h`.

Two limits of `bbdbccc4` matter for the backend port:

- `rsx_d3d12_batch_targets.inc` is in the fork, but no fork file includes it.
  It calls `off_rt_get` with the game signature of five arguments. The fork
  `off_rt_get` takes six.
- The fork has no `rsx_d3d12_native_depth.inc` and no
  `rsx_d3d12_sampler_tables.inc`. Three base names of section 4 stand in the
  missing second file.

## 3. What `c93956c399` changes in the backend file

- 68 hunks, +1885 / -100 lines (`git show --numstat`, unified context 3).
- The added lines use 168 identifiers that do not occur in the fork tree.
- 124 of the 168 are defined inside the 68 hunks: 77 static functions, 36
  macros, 4 types, 4 globals, 2 functions and 1 table. They come with the
  hunks.
- 44 are defined outside the hunks. 25 stand in game code under
  `src/motorstorm/` (hunk 68 only). 19 stand under `vendor/ps3recomp`. Two of
  the 19 are false matches: `epilogue` and `columns` are local variables.
- The vendor-side base is therefore 18 names in five files (section 4).

## 4. The 18 base names the fork lacks

| Name | Kind | File and line in the game head | Game commit that added it |
|---|---|---|---|
| `RSX_DRAWS_LIMIT` | macro | `rsx_d3d12_backend.c:108` | `d096adf9` |
| `s_fp_snap_memo` | global | `rsx_d3d12_backend.c:4198` | `d096adf9` |
| `vp_raw_on` | static function | `rsx_d3d12_backend.c:2780` | `d096adf9` |
| `submit_record_capacity_full` | static function | `rsx_d3d12_backend.c:10206` | `d096adf9` |
| `deform_on` | static function | `rsx_deform_surface.inc:220` | `d096adf9` |
| `rsx_deform_capture` | static function | `rsx_deform_surface.inc:1843` | `d096adf9` |
| `s_deform` | global | `rsx_deform_surface.inc:154` | `d096adf9` |
| `VP_FPSNAP_MAX` | macro | `rsx_d3d12_backend.c:4073` | `332a6596` |
| `phase_on` | static function | `rsx_d3d12_backend.c:790` | `332a6596` |
| `vp_fp_snap_take` | static function | `rsx_d3d12_backend.c:4131` | `332a6596` |
| `gpu_pso_draw` | static function | `rsx_d3d12_backend.c:2741` | `59fa78c8` |
| `s_vp_layout` | global | `rsx_d3d12_backend.c:136` | `b528958d` |
| `vp_vs_unref` | static function | `rsx_d3d12_backend.c:3650` | `b528958d` |
| `rsx_fp_structural_hash_sized` | function | `rsx_fp_decompiler.c:228` | `b2624761` |
| `vp_fp_snap_entry` | static function | `rsx_d3d12_backend.c:4229` | `b2624761` |
| `native_depth_clear` | static function | `rsx_d3d12_native_depth.inc:39` | `3b7afa25` |
| `guest_sampler_record` | static function | `rsx_d3d12_sampler_tables.inc:98` | `3b7afa25` |
| `guest_sampler_record_mask` | static function | `rsx_d3d12_sampler_tables.inc:116` | `3b7afa25` |

The six game commits:

| Commit | Date | Subject |
|---|---|---|
| `d096adf9` | 2026-12-04 | perf(runtime,ppu,spu): fastmem4 coherency, fused stage FNV, and PR #342 runtime stack (#372) |
| `332a6596` | 2026-10-10 | chore: initialize source-only MV tooling |
| `3b7afa25` | 2026-11-11 | Read guest depth attachments as textures: shadow maps and packed depth (#137) (#271) |
| `b2624761` | 2026-11-13 | Reuse fragment-program snapshot identity instead of rehashing (#155) (#314) |
| `b528958d` | 2026-11-26 | perf(rsx): add compact vertex uploads |
| `59fa78c8` | 2026-11-03 | Retain PSO, texture and pipeline working sets for races (#251) |

- None of the six is an ancestor of fork `combined`
  (`git merge-base --is-ancestor <sha> combined` exits 1 for each).
- `d096adf9`, `b528958d` and `c93956c399` are absent as objects in a clone of
  the fork. `332a6596`, `3b7afa25`, `b2624761` and `59fa78c8` exist there
  outside `combined`.
- The base changes reach the fork as patches from the game tree.

## 5. Hunk test: one hunk at a time on the fork file

Method: GNU `patch`, dry run, `-p2 --fuzz=3 -N`, each hunk alone on the fork
file at `a9585cf7`. A result shows that the context lines exist in the fork
file. It does not show that the hunk compiles there.

| Result | Hunks | Count |
|---|---|---:|
| clean: context found, no fuzz | 2, 6, 7, 8, 37, 57, 59, 62, 65, 66, 67 | 11 |
| applies with fuzz 1 to 3 | 3, 4, 5, 9, 10, 11, 15, 16, 17, 19, 24, 25, 26, 34, 35, 36, 44, 46, 47, 49, 50, 51, 52, 54, 55, 61, 68 | 27 |
| FAIL: context not in the fork file | 1, 12, 13, 14, 18, 20, 21, 22, 23, 27, 28, 29, 30, 31, 32, 33, 38, 39, 40, 41, 42, 43, 45, 48, 53, 56, 58, 60, 63, 64 | 30 |

A clean or fuzz result does not prove a build. For example, hunk 62 calls
`pass_profile_on()`, which the fork does not have. Hunks 57 and 59 write the
record fields `seg_first`, `seg_count` and `seg_verts`, which the fork record
does not have.

Hunks by enclosing function. The counts are approximate: the definition scan
sees single-line signatures only.

| State of the enclosing function | Hunks | Count |
|---|---|---:|
| function missing in the fork | 4, 10, 11, 12, 13, 14, 17, 18, 19, 20, 21, 22, 23, 24, 27, 28, 29, 30, 31, 32, 33, 34, 35, 38, 39, 54, 68, and the file-scope hunks 2, 3, 5, 6, 9, 15, 16, 65 | 36 |
| function exists and is byte-equal | 8, 67 | 2 |
| function exists and differs | 1 (include line), 25, 26, 36, 37, 40 to 51 (12 hunks in `render_frame`), 52, 53, 55, 56 to 60, 61, 62, 63, 64, 66 | 30 |

## 6. Hunks by topic

| Topic | Hunks | Lines added | Needs first |
|---|---|---:|---|
| A include and record fields | 1 to 6 | 62 | `rsx_draw_window.h` for hunk 1; it is in the fork since `bbdbccc4` |
| B sub-viewport RTT note | 7, 8 | 8 | nothing (both clean) |
| C phase timers, draw CSV | 9 to 23 | 435 | phase draw CSV of `d096adf9`; diagnostic only |
| D indirect draw signature | 24 | 19 | `gpu_pso_draw` (`59fa78c8`) |
| E VP constant extent | 4, 25, 26, 32 to 35 | 70 | `vp_record_slot_write` and `vp_serve_pso_consts`; neither function is in the fork |
| F FP snapshot memo | 29 to 31 | 126 | snapshot code of `332a6596`, `b2624761`, `d096adf9` |
| G constant slot reuse, state-equal draw merge | 36 | 491 | E, F, `rsx_deform_capture`, `s_vp_layout`, `vp_vs_unref`, `gpu_pso_draw` |
| H batch color targets, RT feedback | 27, 28, 37, 39, 40, 41, 45, 46 | 63 | `rsx_d3d12_batch_targets.inc` (include line applies clean) |
| I extra vertex segments, indirect replay | 3, 48, 49, 56 to 60, 63 | 159 | D, G |
| J record capacity | 52, 53 | 10 | `submit_record_capacity_full`, `RSX_DRAWS_LIMIT` |
| K pass timer, timed draw callbacks | 42, 43, 44, 47, 50, 51, 54, 61, 62, 64 | 62 | C; diagnostic only |
| L vertex cache stats | 65, 66, 67 | 29 | nothing (all clean) |
| M native pass consumer (`MOTORSTORM_NATIVE_SHADOW_PASS`) | 68 | 693 | game code: `src/motorstorm/native_draw_list.h`, `shadow_pass.cpp` |

Topic M is game code. It stays in the game tree.

## 7. The fork draw path at `a9585cf7`

Facts from the fork file at that revision.

- `D3D12DrawRecord` is defined at lines 97 to 165. It has no `seg_*`,
  `vp_epilogue`, `cb_stable` or `c_extent` fields.
- `d3d12_draw_indexed` is at lines 7004 to 7131, `d3d12_draw_arrays` at
  line 6772. A draw calls `ensure_draw_record_capacity()` (line 5802),
  uploads vertices (`vc_upload` or `upload_*_vp_indexed`), fills one record
  from `s_d3d.current_rsx_state`, calls `cpu_surface_capture(dr)`, sets
  `dr->cb_slot = s_d3d.draw_count` and calls `vp_record_cb(slot, vs_idx, dr)`
  (line 3538).
- `render_frame` is at line 4358 (1418 lines). `submit_record_capacity` is at
  line 5776.
- The fork file has no `ExecuteIndirect`, no `ID3D12CommandSignature`, no
  `vp_record_slot_write`, no `vp_serve_pso_consts`, no pass profile and no
  phase timer.
- Nine definitions occur only in the fork: `gpu_submission_fail`,
  `gpu_submission_begin`, `gpu_submission_record`, `gpu_pso_hold`,
  `rsx_capture_frame`, `hlsl_replace_all`, `read_vp_vertex`, `vc_arena_cpu`,
  `vc_shutdown`.

## 8. Two ways to carry, with size estimates

The sizes are estimates. They count lines of the fork diff.

| Way | Method | Size (estimate) | Risk |
|---|---|---|---|
| 1, by step | Port the 68 hunks in the eight steps of section 9. Each step takes the base names that its hunks need. | About 2100 changed lines (+1950 / -150), plus about 300 lines for the two `.inc` files that the fork lacks. Eight to ten fork commits. | 30 hunks need a manual merge. The fork keeps a file that differs from the game file in structure. |
| 2, base first | Carry the six game commits of section 4 first, each as one fork commit with its backend hunks. Then apply the 68 hunks of `c93956c399`. | Larger than way 1: the six commits change more than the 18 names. Not counted. | Probably fewer manual merges at the end, because the six commits bring the functions that 36 hunks edit. More conflicts in the six commits, because the fork file differs from the game file of those dates. Not tested. |

Way 1 is the plan of this page. Way 2 is open for a reader who wants a fork
file that follows the history of the game file.

## 9. Carry order (way 1)

One fork commit per step. The steps stack on `carry/issue-333-runtime`.

| Step | Content | Source | Acceptance |
|---|---|---|---|
| 1 | hunks 7, 8, 65, 66, 67 | `c93956c399` | patch applies clean; build with `-Wall -Wextra -Werror`; the `RSX_VCACHE_EVERY` line appears |
| 2 | base names `gpu_pso_draw`, `guest_sampler_record`, `guest_sampler_record_mask`, `native_depth_clear` | `59fa78c8`, `3b7afa25` | same build; `check_rsx_pso_retention`, `check_rsx_native_depth`, `check_rt_feedback_copy` on the fork tree |
| 3 | snapshot code: `VP_FPSNAP_MAX`, `vp_fp_snap_take`, `vp_fp_snap_entry`, `s_fp_snap_memo`, `rsx_fp_structural_hash_sized` | `332a6596`, `b2624761`, `d096adf9` | `check_rsx_fp_snap_cache` on the fork tree |
| 4 | `s_vp_layout`, `vp_vs_unref`, `RSX_DRAWS_LIMIT`, `vp_raw_on`, `deform_on`, `rsx_deform_capture`, `s_deform`, `submit_record_capacity_full` | `b528958d`, `d096adf9` | `check_rsx_vp_raw`, `check_rsx_vertex_continuation`, `check_deform_cpu_buffer`, `check_rsx_record_sizing` |
| 5 | hunks 1 to 6 and E (4, 25, 26, 32 to 35), then G (36) | `c93956c399` | `check_rsx_draw_merge`, `check_rsx_triangle_capacity` |
| 6 | hunks H (27, 28, 37, 39 to 41, 45, 46) and J (52, 53) | `c93956c399` | `check_rsx_restart`, `check_rsx_record_retire` |
| 7 | hunks D (24) and I (3, 48, 49, 56 to 60, 63) | `c93956c399` | `check_rsx_draw_profile`, `check_rsx_depth_contract` |
| 8 | optional, diagnostic: hunks C and K | `c93956c399` | `check_rsx_draw_profile` |
| not carried | hunk 68 | game code | stays in the game tree under `MOTORSTORM_NATIVE_SHADOW_PASS` |

Rules for every step:

- Read each fuzz hunk by hand after it applies. Compare the result with the
  game file at the same place.
- Take line numbers of multi-line signatures from the file. A definition scan
  with single-line signatures reports approximate counts only.
- The `check_*` scripts of the table are scripts of the game tree
  (`scripts/check_*.py`). Run them on the fork tree after the copy of each
  step.
- Do not carry `src/motorstorm/` names into the fork.

## 10. Limits of this analysis

- Identifier presence is a word match over the fork tree. A name that exists
  in the fork with another meaning is not reported.
- The hunk test uses one hunk alone. Hunks that touch the same function
  interact after the first one applies.
- The hunk test does not compile. The acceptance of each step needs the build
  and the checks of section 9.
- No timing claim. The port has the correctness of the game code as its only
  goal until a Deck run measures it.

## 11. Reproduce the tables

In a clone of the game tree:

```
git show --numstat c93956c399 -- vendor/ps3recomp/libs/video/rsx_d3d12_backend.c
git show c93956c399:vendor/ps3recomp/libs/video/rsx_d3d12_backend.c | wc -l
git show c93956c399^:vendor/ps3recomp/libs/video/rsx_d3d12_backend.c | wc -l
git show c93956c399 -- vendor/ps3recomp/libs/video/rsx_d3d12_backend.c > backend.patch
```

In a clone of the fork at `a9585cf7` (GNU `patch`, for example the copy in
Git for Windows):

```
git show a9585cf7:libs/video/rsx_d3d12_backend.c | wc -l
patch --dry-run -p2 --fuzz=3 -N < backend.patch
```

`-p2` removes `vendor/ps3recomp/` from the paths. For one hunk, split the
patch with `filterdiff --hunks=N` of `patchutils`, then run the same command.
Hunk numbers are those of `backend.patch`, first to last.

Sources:

- Issue 333: https://github.com/robbe1912/motorstorm-mv-recomp/issues/333
- Game commit `c93956c399`: https://github.com/robbe1912/motorstorm-mv-recomp/commit/c93956c399
- Fork base `a9585cf7`: https://github.com/robbe1912/ps3recomp/commit/a9585cf7
- Fork branch head `3e4955d4`: https://github.com/robbe1912/ps3recomp/commit/3e4955d43d88590fe359dfad5a900cc8b4c47acd
- [`docs/VENDOR.md`](../VENDOR.md)
