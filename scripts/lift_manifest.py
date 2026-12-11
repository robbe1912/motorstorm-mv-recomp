"""Record which lifter made a lifted tree, and refuse a build from a tree of another lifter (#424).

`project.py generate` writes `<tree>/lift.json` after a lift. `project.py build`
reads it for the PPU and the SPU tree and stops before the compile when the
lifter code differs from this checkout. `--allow-stale-lift` permits a stale
manifest. A missing manifest gives a warning by default.
`--require-lift-manifest` makes a missing manifest fatal.

The gate compares the code that turns guest bytes into C: each stage's lifter
and the modules it imports or runs, plus the PPU patch table. The other fields
(game commit, ELF, time) are a record only.
"""
import datetime
import hashlib
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS = 'vendor/ps3recomp/tools'
NAME = 'lift.json'
VERSION = 1

# Files whose content decides the lifted C of each stage, relative to ROOT.
STAGE_FILES = {
    'ppu': (f'{TOOLS}/ppu_lifter.py', f'{TOOLS}/ppu_disasm.py',
            f'{TOOLS}/elf_parser.py', f'{TOOLS}/ppu_loader.py',
            'scripts/analysis/debug_elf_functions.py', 'scripts/project.py'),
    'spu': (f'{TOOLS}/spu_lifter.py', f'{TOOLS}/spu_disasm.py',
            f'{TOOLS}/find_spu_functions.py', f'{TOOLS}/elf_parser.py',
            f'{TOOLS}/build_spu_workloads.py', f'{TOOLS}/lift_jobmods.py',
            f'{TOOLS}/wrap_spu_elf.py', f'{TOOLS}/extract_spu_images.py',
            'scripts/spu/extract_ms1_named.py', 'scripts/spu/lift_ms1_jobmods.py',
            'scripts/spu/jobmod_meta.json', 'scripts/spu/jobmod_extra_funcs.json',
            'scripts/project.py'),
}


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def lifter_hashes(stage, root=ROOT):
    """{relative path: sha256} of the lifter code of one stage in a checkout."""
    return {rel: sha256(Path(root) / rel) for rel in STAGE_FILES[stage]}


def lifter_digest(hashes):
    """One hash over the per-file hashes, for messages and the build identity."""
    text = '\n'.join(f'{rel} {digest}' for rel, digest in sorted(hashes.items()))
    return hashlib.sha256(text.encode()).hexdigest()


def game_commit(root=ROOT):
    try:
        head = subprocess.run(['git', '-C', str(root), 'rev-parse', 'HEAD'], capture_output=True, text=True, check=True).stdout.strip()
        dirty = subprocess.run(['git', '-C', str(root), 'status', '--porcelain', '--', TOOLS, 'scripts/spu', 'scripts/analysis/patches'],
                               capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None
    return head + ('+dirty' if dirty else '')


def manifest(stage, elf=None, patches=None, root=ROOT, now=None):
    """The manifest of a lift of `stage` made by this checkout."""
    hashes = lifter_hashes(stage, root)
    record = {
        'version': VERSION,
        'stage': stage,
        'lifter_sha256': lifter_digest(hashes),
        'lifter_files': hashes,
        'patches_sha256': sha256(patches) if patches else None,
        'patches_name': Path(patches).name if patches else None,
        'elf_sha256': sha256(elf) if elf else None,
        'game_commit': game_commit(root),
        'time': (now or datetime.datetime.now(datetime.timezone.utc)).strftime('%Y-%m-%dT%H:%M:%SZ'),
    }
    return record


def write(tree, record):
    path = Path(tree) / NAME
    path.write_text(json.dumps(record, indent=2) + '\n', encoding='utf-8')
    return path


def read(tree):
    path = Path(tree) / NAME
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding='utf-8'))


def problems(tree, stage, patches=None, root=ROOT, require_manifest=False):
    """Return stale-tree problems. Warn for an absent manifest unless required.

    `patches` is the patch table the generate step would apply now (PPU only;
    None when it applies none)."""
    record = read(tree)
    if record is None:
        message = (f'{stage.upper()} tree {tree} has no {NAME}: it was lifted before the manifest existed, '
                   f'or by hand. Run: python scripts/project.py generate --stage {stage} --stamp-existing')
        if require_manifest:
            return [message]
        print('Warning:', message)
        return []
    found = []
    if record.get('stage') != stage:
        found.append(f'{tree}/{NAME} is a {record.get("stage")} manifest, expected {stage}')
        return found
    now = lifter_hashes(stage, root)
    if record.get('lifter_sha256') != lifter_digest(now):
        changed = sorted(rel for rel in set(now) | set(record.get('lifter_files', {}))
                         if record.get('lifter_files', {}).get(rel) != now.get(rel))
        found.append(f'{stage.upper()} tree {tree} was lifted by lifter {str(record.get("lifter_sha256"))[:16]} '
                     f'({record.get("game_commit")}, {record.get("time")}); this checkout has lifter '
                     f'{lifter_digest(now)[:16]}. Changed: {", ".join(changed)}')
    if stage == 'ppu':
        want = sha256(patches) if patches else None
        if record.get('patches_sha256') != want:
            found.append(f'PPU tree {tree} was lifted with patch table {record.get("patches_name")} '
                         f'({str(record.get("patches_sha256"))[:16]}); generate would apply '
                         f'{Path(patches).name if patches else "none"} ({str(want)[:16]})')
    return found


def identity(tree, stage):
    """Build identity fields of a tree: its manifest hashes, or None."""
    record = read(tree)
    if record is None:
        return None
    return {key: record.get(key) for key in ('lifter_sha256', 'patches_sha256', 'elf_sha256', 'game_commit', 'time')}


def same_tree(a, b):
    """Byte comparison of two lifted trees, ignoring the manifest. Returns the differing relative paths."""
    a, b = Path(a), Path(b)
    files = lambda d: {p.relative_to(d).as_posix() for p in d.rglob('*') if p.is_file() and p.name != NAME}
    fa, fb = files(a), files(b)
    differ = sorted(fa ^ fb)
    differ += sorted(rel for rel in fa & fb if (a / rel).read_bytes() != (b / rel).read_bytes())
    return differ
