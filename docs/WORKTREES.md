# Private inputs in worktrees

Git worktrees contain tracked source only. Before a native build/run, reuse the selected target's ignored inputs from the established source checkout. Read [setup](BUILDING.md) for input compatibility and [operations](OPERATIONS.md) for ownership and capture rules.

| Local material | Worktree setup |
|---|---|
| Original ELF/disc | Preserve the configured external paths. Resolve relative paths against the source checkout. |
| FFmpeg development distribution | Directory link at `temp/deps/ffmpeg`, or its existing absolute configured path. |
| Private key headers/optional keys.json | Directory link at `game/private_keys`; contents stay private. |
| Selected PPU/SPU generated tree | Directory link at `build/generated/reused-target`; treat its contents as read-only. Preserve the debug/retail target identity. |
| `config/local.json` | Write a worktree-local configuration with the resolved input/link paths. Do not link the source configuration. |
| Saves/HDD userdata | Copy the baseline into worktree-local `game/userdata`; never share the live save directory. |
| Native builds, logs, captures, PAD_FILE | Worktree-local `build/native` and `temp/`; never link them to another task's output. |
| Archived private evidence | Link only a needed input subtree, read-only by discipline. Inspect/rebase historical scripts before use; write new evidence locally. |

## Windows setup

Use directory junctions on Windows (`New-Item -ItemType Junction`); they support directory links without symlink elevation. The following recipe runs **from the new worktree root**, with the source checkout selected explicitly. It refuses existing destinations and does not overwrite evidence or configuration.

```powershell
$ErrorActionPreference = 'Stop'
$sourceRepo = (Resolve-Path 'E:\GitRepos\motorstorm-mv-recomp').Path
$worktreeRepo = (Resolve-Path '.').Path
if ($sourceRepo -eq $worktreeRepo) { throw 'Run from the new worktree' }
if (Test-Path -LiteralPath 'config/local.json') { throw 'Local config already exists; inspect it first' }
$inputConfig = Get-Content -LiteralPath (Join-Path $sourceRepo 'config/local.json') -Raw | ConvertFrom-Json
function Resolve-SourceInput([string] $value) {
    if ([IO.Path]::IsPathRooted($value)) { return (Resolve-Path -LiteralPath $value).Path }
    return (Resolve-Path -LiteralPath (Join-Path $sourceRepo $value)).Path
}
function Link-PrivateDirectory([string] $relativePath, [string] $targetPath) {
    $linkPath = Join-Path $worktreeRepo $relativePath
    if (Test-Path -LiteralPath $linkPath) { throw "Destination exists: $relativePath" }
    New-Item -ItemType Directory -Path (Split-Path -Parent $linkPath) -Force | Out-Null
    New-Item -ItemType Junction -Path $linkPath -Target $targetPath | Out-Null
}
$ffmpegInput = Resolve-SourceInput $inputConfig.ffmpeg
$generatedInput = Resolve-SourceInput $inputConfig.generated
$keyInput = if ($inputConfig.keys) { Resolve-SourceInput $inputConfig.keys } else { Resolve-SourceInput 'game/private_keys' }
$userdataInput = Resolve-SourceInput $inputConfig.userdata
Link-PrivateDirectory 'temp/deps/ffmpeg' $ffmpegInput
Link-PrivateDirectory 'game/private_keys' $keyInput
Link-PrivateDirectory 'build/generated/reused-target' $generatedInput
if (Test-Path -LiteralPath 'game/userdata') { throw 'Userdata exists; preserve it and inspect before copying' }
Copy-Item -LiteralPath $userdataInput -Destination (Join-Path $worktreeRepo 'game/userdata') -Recurse
$localConfig = [ordered]@{
    elf = Resolve-SourceInput $inputConfig.elf
    disc = Resolve-SourceInput $inputConfig.disc
    ffmpeg = 'temp/deps/ffmpeg'
    keys = 'game/private_keys'
    userdata = 'game/userdata'
    generated = 'build/generated/reused-target'
}
[IO.File]::WriteAllText((Join-Path $worktreeRepo 'config/local.json'), ($localConfig | ConvertTo-Json), [Text.UTF8Encoding]::new($false))
git check-ignore config/local.json game/private_keys game/userdata build/generated/reused-target temp/deps/ffmpeg
```

Verify every required input exists, junction targets match the selected source configuration, and the copied userdata is a real local directory. Record ELF/disc/generated-input identities for the issue before running. Do not stage any private directory or link.

## Editing and cleanup

Directory links write through to their targets. Treat shared generated code, dependencies, keys and archived evidence as read-only. If the task needs hooks or generation changes, copy the required tree into a **new local ignored directory**, set `generated` to that copy in the local config, and modify only the copy. Never regenerate, move or replace the linked source tree. Copying a preserved tree is development reuse, not the clean-input proof required by #29.

Before removing a worktree, identify its junctions and verify their targets. Remove only the links themselves without recursive deletion; preserve the source checkout and its input directories. Keep needed local evidence before cleanup.

After merging a task branch into `main`, the merging agent retires its completed
worktree in the same workflow. Preserve active work and required evidence, and
unlink the inspected private-input junction entries before removal. Run these
commands from a surviving checkout, supplying the completed worktree's path.

```powershell
git worktree remove <completed-worktree>
git worktree prune
```

Serialize native builds and runs on the same host: the build wrapper uses an image-wide taskkill, while the launcher rejects another native instance. Other tasks can inspect source or existing evidence concurrently. Use a separate host or agree on an idle window for runtime verification.

## SPU tree relink

The lifted SPU tree is a local and ignored input, as every generated tree. `config/local.json` key `spu_generated` selects the tree. Without the key the build uses `<generated>/spu`, the tree below the selected PPU tree. With the key, `<generated>` may hold a `spu` directory too; that directory is then not an input. Do not stage or link a lifted tree.

To replace one unit with a new lift and keep all other units byte-equal, run these steps from the worktree root. `<tree>` is the new tree. `<unit>` is the unit directory, for example `spu_0001_at_00F06000`.

1. Copy the selected tree into a **new local ignored directory**. Make a real copy, not a junction.
2. Extract the SPU images with `vendor/ps3recomp/tools/extract_spu_images.py <elf> --output <dir>`. `<elf>` is key `elf` of `config/local.json`. The image of a unit is `<dir>/<unit>.elf`.
3. Lift the image again with the options that `vendor/ps3recomp/tools/build_spu_workloads.py` uses for each image:
   ```powershell
   python vendor/ps3recomp/tools/spu_lifter.py <elf> --auto-functions <elf> --symbol-prefix <unit>_ -o <tree>/<unit>
   ```
4. Rebase the include lines. The lifter writes `#include "../../runtime/spu/<name>.h"`. The build script changes each to `#include "<name>.h"` with `debase_includes`:
   ```powershell
   python -c "import sys; sys.path.insert(0, 'vendor/ps3recomp/tools'); import build_spu_workloads as b; [b.debase_includes(p) for p in sys.argv[1:]]" <tree>/<unit>/spu_recomp.h <tree>/<unit>/spu_recomp.c
   ```
5. Compare the other units with the source tree, one hash per file. Only the two files of the unit may differ.
6. Set `"spu_generated"` in `config/local.json` to `<tree>`.
7. Run `python scripts/check_spu_tree.py <tree>`. Exit 1 means that a unit is missing or stale. The table with the minimum function count of each unit is in the script.

Reference for unit `spu_0001_at_00F06000` (Havok `hkspursconstraint`, 2026-11-28): the steps give 910 lifted functions. `spu_recomp.c` has SHA-256 `65269c0dfde72727a946f0f9164c20fe4f61eefdaa4d3ca1988053e3b011b39a` and 1,685,170 bytes. `spu_recomp.h` has SHA-256 `db2ad2d83954225580a90d9341fcd0a45543d26c8618d65803150f38a4efd801`. A different hash means that the lifter or the image changed. Explain the difference before a build uses the unit.
