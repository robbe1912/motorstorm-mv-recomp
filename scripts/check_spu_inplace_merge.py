"""Check SPU_INPLACE_MERGE: compile the production merge helpers from
spu_inplace_merge.h (and its runtime include) into
fixtures/spu_inplace_merge.c.in, which replays a job's
GET / PPU store / SPU change / PUT order with the production helpers, and
reject source mutants that drop a guard. Also check the DMA call sites, the
context fields, the atomic call site and the snapshot release.

The source tree is the one that holds the given --source header, so a fork
worktree can be checked before a vendor sync.
"""
import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
SPU = ROOT / 'vendor/ps3recomp/runtime/spu'
FIXTURE = ROOT / 'scripts/fixtures/spu_inplace_merge.c.in'

FLAG_AT = '    if (!spu_ipm_context_eligible(spu)) return;\n'
OLD_PATH = ('    if (spu->policy_mode || spu->module_img_a00 || spu->resident_task || spu->resident_ovl ||\n')

# The broken versions of spu_inplace_merge_runtime.inc.
TABLE_MUTANTS = ('image-filter-ignored', 'noncanonical-switch-enabled', 'learned-for-any-image',
                 'learned-stops-at-first')

# Each removes one guard; the fixture must fail on every one.
MUTANTS = [
    ('copy-every-chunk', 'if (memcmp(ls + o, snap + o, 16)) memcpy(dst + o, ls + o, 16);',
     'memcpy(dst + o, ls + o, 16); if (0) {}'),
    ('changed-chunk-dropped', 'if (memcmp(ls + o, snap + o, 16)) memcpy(dst + o, ls + o, 16);',
     'if (memcmp(ls + o, snap + o, 16)) {}'),
    ('overwritten-record-kept', '        if (r->has && lsa < r->lsa + r->size && r->lsa < lsa + size) {\n            r->has = 0;\n            state->active_mask &= ~(1ULL << i);\n        }',
     '        if (r->has && lsa < r->lsa + r->size && r->lsa < lsa + size) {\n        }'),
    ('address-offset-unchecked', '            ea - r->ea == lsa - r->lsa) {',
     '            1) {'),
    ('snapshot-offset-dropped', '            if (learned && !overlap) return r->snap + offset;',
     '            if (learned && !overlap) return r->snap;'),
    ('image-filter-ignored', '    if (!s_ipm_config.count) return 1;',
     '    return 1;'),
    ('never-learned', '        if (allowed && !learned) spu_ipm_learn(key, image);',
     '        if (0) spu_ipm_learn(key, image);'),
    ('noncanonical-switch-enabled', 's_ipm_config.on = e && strcmp(e, "1") == 0;',
     's_ipm_config.on = e && *e;'),
    # Guards added with the fork contract.
    ('consumed-bitmap-ignored', '            if (learned && !overlap) return r->snap + offset;',
     '            if (learned) return r->snap + offset;'),
    ('alias-put-keeps-record', '        } else if ((lsa < r->lsa + r->size && r->lsa < lsa + size) ||\n'
     '                   ((uint64_t)ea < (uint64_t)r->ea + r->size &&\n'
     '                    (uint64_t)r->ea < (uint64_t)ea + size)) {\n'
     '            r->has = 0;\n'
     '            state->active_mask &= ~(1ULL << idx);\n'
     '        }',
     '        } else if ((lsa < r->lsa + r->size && r->lsa < lsa + size) ||\n'
     '                   ((uint64_t)ea < (uint64_t)r->ea + r->size &&\n'
     '                    (uint64_t)r->ea < (uint64_t)ea + size)) {\n'
     '        }'),
    ('exposed-context-merges', '    if (!spu_ipm_on() || spu->ls != spu->ls_store ||\n'
     '        __atomic_load_n(&spu->ipm_ls_exposed, __ATOMIC_ACQUIRE)) return NULL;',
     '    if (!spu_ipm_on() || spu->ls != spu->ls_store) return NULL;'),
    ('exposed-at-get-ignored', '    if (!spu_ipm_on() || spu->ls != spu->ls_store || size < 16 || size > 0x10000u ||\n'
     '        __atomic_load_n(&spu->ipm_ls_exposed, __ATOMIC_ACQUIRE)) return;',
     '    if (!spu_ipm_on() || spu->ls != spu->ls_store || size < 16 || size > 0x10000u) return;'),
    ('mode-0-merges', '    int image = allow_merge ? spu_ipm_issuing_image(spu) : -1;\n'
     '    int allowed = allow_merge && spu_ipm_image_allowed(image);',
     '    int image = spu_ipm_issuing_image(spu);\n'
     '    int allowed = spu_ipm_image_allowed(image);'),
    ('no-span-issuer-merges', '    if (spu->resident_task || spu->resident_ovl || spu->image_id == 0) return -1;',
     '    if (0) return -1;'),
    ('invalidate-removed', '    spu_ipm_invalidate(spu, lsa, size);\n    if (spu_ipm_foreign_job(spu)) return;\n',
     '    if (spu_ipm_foreign_job(spu)) return;\n'),
    # The GETs of a job outside of the filter, and the table without a lock.
    ('foreign-job-recorded', '    if (spu_ipm_foreign_job(spu)) return;\n', ''),
    ('foreign-job-before-invalidate', '    spu_ipm_invalidate(spu, lsa, size);\n    if (spu_ipm_foreign_job(spu)) return;\n',
     '    if (spu_ipm_foreign_job(spu)) return;\n    spu_ipm_invalidate(spu, lsa, size);\n'),
    ('every-job-foreign', '            return !spu_ipm_image_allowed(spu->resident_code[r].image_id);', '            return 1;'),
    ('kernel-foreign', '            return !spu_ipm_image_allowed(spu->resident_code[r].image_id);\n    return 0;',
     '            return !spu_ipm_image_allowed(spu->resident_code[r].image_id);\n    return 1;'),
    ('first-span-only', '        if (spu->resident_code[r].image_id && pc >= spu->resident_code[r].lsa &&\n'
     '            pc - spu->resident_code[r].lsa < spu->resident_code[r].size)\n            return !spu_ipm_image_allowed',
     '        if (spu->resident_code[r].image_id)\n            return !spu_ipm_image_allowed'),
    ('learned-for-any-image', '        if (held == key && (any_image ||', '        if (held == key && (1 ||'),
    ('learned-stops-at-first', '        if (!held) return 0;\n', '        if (held != key) return 0;\n'),
    ('resumed-get-trains', '            if (allow_merge)\n'
     '                spu_ipm_note_get',
     '            if (1)\n'
     '                spu_ipm_note_get'),
    # The flag of a context: one guard per entry point, one term per case.
    ('flag-at-get-ignored',
     FLAG_AT + '    spu_ipm_invalidate(spu, lsa, size);',
     '    spu_ipm_invalidate(spu, lsa, size);'),
    ('flag-at-put-ignored',
     '        __atomic_load_n(&spu->ipm_ls_exposed, __ATOMIC_ACQUIRE)) return NULL;\n'
     '    if (!spu_ipm_context_eligible(spu)) return NULL;',
     '        __atomic_load_n(&spu->ipm_ls_exposed, __ATOMIC_ACQUIRE)) return NULL;'),
    ('flag-at-invalidate-ignored',
     FLAG_AT + '    spu_ipm_state* state = spu_ipm_for(spu);\n'
     '    uint64_t mask = state->active_mask;\n'
     '    while (mask) {\n'
     '        uint32_t i = spu_ipm_ctz64(mask);\n'
     '        mask &= mask - 1u;\n'
     '        spu_ipm_record* r = &state->records[i];\n'
     '        if (r->has && lsa < r->lsa + r->size && r->lsa < lsa + size) {',
     '    spu_ipm_state* state = spu_ipm_for(spu);\n'
     '    uint64_t mask = state->active_mask;\n'
     '    while (mask) {\n'
     '        uint32_t i = spu_ipm_ctz64(mask);\n'
     '        mask &= mask - 1u;\n'
     '        spu_ipm_record* r = &state->records[i];\n'
     '        if (r->has && lsa < r->lsa + r->size && r->lsa < lsa + size) {'),
    ('flag-at-invalidate-ea-ignored',
     FLAG_AT + '    spu_ipm_state* state = spu_ipm_for(spu);\n'
     '    uint64_t mask = state->active_mask;\n'
     '    while (mask) {\n'
     '        uint32_t i = spu_ipm_ctz64(mask);\n'
     '        mask &= mask - 1u;\n'
     '        spu_ipm_record* r = &state->records[i];\n'
     '        if (r->has && (uint64_t)ea < (uint64_t)r->ea + r->size &&',
     '    spu_ipm_state* state = spu_ipm_for(spu);\n'
     '    uint64_t mask = state->active_mask;\n'
     '    while (mask) {\n'
     '        uint32_t i = spu_ipm_ctz64(mask);\n'
     '        mask &= mask - 1u;\n'
     '        spu_ipm_record* r = &state->records[i];\n'
     '        if (r->has && (uint64_t)ea < (uint64_t)r->ea + r->size &&'),
    ('flag-read-once', '    if (spu->ipm_image != spu->image_id) {',
     '    if (!spu->ipm_image) {'),
    ('policy-context-flagged', OLD_PATH,
     '    if (spu->module_img_a00 || spu->resident_task || spu->resident_ovl ||\n'),
    ('module-context-flagged', OLD_PATH,
     '    if (spu->policy_mode || spu->resident_task || spu->resident_ovl ||\n'),
    ('task-context-flagged', OLD_PATH,
     '    if (spu->policy_mode || spu->module_img_a00 || spu->resident_ovl ||\n'),
    ('overlay-context-flagged', OLD_PATH,
     '    if (spu->policy_mode || spu->module_img_a00 || spu->resident_task ||\n'),
    ('image-zero-context-flagged', '        spu->image_id == 0)\n        return 1;',
     '        0)\n        return 1;'),
    ('span-context-flagged', '        if (spu->resident_code[r].image_id) return 1;',
     '        if (0) return 1;'),
    ('active-mask-not-set', '    state->active_mask |= (1ULL << idx);',
     '    (void)idx;'),
    ('active-mask-wrong-order',
     '        uint32_t k = spu_ipm_clz64(rot);\n'
     '        rot &= ~(1ULL << (63u - k));\n'
     '        uint32_t idx = (newest - k) & (SPU_IPM_RING - 1u);',
     '        uint32_t idx = spu_ipm_ctz64(rot);\n'
     '        rot &= rot - 1u;'),
    ('ea-invalidate-kept',
     '        if (r->has && (uint64_t)ea < (uint64_t)r->ea + r->size &&\n'
     '            (uint64_t)r->ea < (uint64_t)ea + size) {\n'
     '            r->has = 0;\n'
     '            state->active_mask &= ~(1ULL << i);\n'
     '        }',
     '        if (r->has && (uint64_t)ea < (uint64_t)r->ea + r->size &&\n'
     '            (uint64_t)r->ea < (uint64_t)ea + size) {\n'
     '        }'),
]


def require(cond, what):
    if not cond:
        raise SystemExit('FAIL source: ' + what)


def table_checks(inc):
    """The table of learned ranges: a reader takes no lock, and it never sees a key without its image."""
    reader = inc[inc.index('int spu_ipm_learned('):inc.index('void spu_ipm_learn(')]
    writer = inc[inc.index('void spu_ipm_learn('):]
    require('SRWLock' not in reader, 'a look at the learned ranges takes no lock')
    require('__atomic_load_n(&s_ipm_keys[i].key, __ATOMIC_ACQUIRE)' in reader, 'the reader acquires the key')
    image = writer.find('__atomic_store_n(&s_ipm_keys[i].image_id, image_id, __ATOMIC_RELAXED);')
    key = writer.find('__atomic_store_n(&s_ipm_keys[i].key, key, __ATOMIC_RELEASE);')
    require(0 < image < key, 'the image of a pair is there before its key')
    require('s_ipm_keys[i].key = ' not in inc and 'memset(s_ipm_keys' not in inc, 'a pair is only added')
    require(writer.index('AcquireSRWLockExclusive') < image and key < writer.index('ReleaseSRWLockExclusive'),
            'one writer at a time')


def source_checks(spu, inc, ctx, reg, chan, dma):
    table_checks(inc)
    require(dma.count('            if (allow_merge)\n'
                      '                spu_ipm_note_get(spu, lsa, (uint32_t)ea, size, ls_ptr);') == 1,
            'only an initial GET can establish a merge baseline')
    require(dma.count('spu_ipm_put_snap_mode(spu, lsa, (uint32_t)ea, size, allow_merge)') == 1,
            'the PUT path selects the snapshot once, only with the switch, with allow_merge')
    # SPU_DMA_FAST adds a second PUT body (mfc_submit_fast). A plain PUT merges
    # there too, so each of the two PUT bodies must hold both copies.
    COPY = 'spu_ipm_copy(ea_ptr, ls_ptr, size, ipm_snap);'
    require(dma.count(COPY) == 4,
            'every PUT body copies through spu_ipm_copy twice '
            '(reserved-line and plain), on the ordinary and the fast path')
    slow, fast = dma[:dma.index('static inline int mfc_submit_fast')], \
        dma[dma.index('static inline int mfc_submit_fast'):]
    for where, part in (('ordinary', slow), ('fast', fast)):
        require(part.count(COPY) == 2,
                'the ' + where + ' PUT path copies through spu_ipm_copy for the '
                'reserved-line and the plain span')
        require('memcpy(ea_ptr, ls_ptr, size);' not in part,
                'no ' + where + ' PUT copy bypasses the merge')
    require('spu_ipm_put_snap_mode(spu, lsa, ea32, size, 1)' in fast,
            'the fast PUT path selects the snapshot with merge allowed, as a plain PUT may')
    require(spu.count('#define SPU_IPM_RING 64u') == 1, 'ring size is defined once')
    require('ipm_ls_exposed' in ctx, 'context holds ipm_ls_exposed')
    require('spu_ipm_state ipm;' in dma, 'the MFC engine owns the merge state')
    require(dma.count('spu_ipm_release(&mfc->ipm);') == 1, 'engine destruction releases the snapshots')
    require('mfc_engine_destroy(' in reg, 'registry teardown destroys private engine state')
    require(chan.count('(void)spu_ipm_put_snap_mode(ctx, lsa, ea, MFC_ATOMIC_LINE, 0)') == 2,
            'both atomic commit paths consume merge eligibility (PUTLLC and PUTLLUC/PUTQLLUC)')
    require('if (cmd == MFC_GETLLAR_CMD) spu_ipm_invalidate(ctx, lsa, MFC_ATOMIC_LINE);' in chan,
            'GETLLAR invalidates the line')
    require(chan.index('spu_ipm_state* spu_ipm_for(spu_context* spu)') < chan.index('#include "spu_inplace_merge_runtime.inc"'),
            'the channel runtime defines spu_ipm_for before the runtime include')
    require('long long g_spu_ipm_stat[4];' in inc,
            'spu_inplace_merge_runtime.inc defines the merge counters')
    require('#define SPU_IPM_KEYS 4096u' in spu, 'key table size matches its definition')
    require(ctx.count('int ipm_image;\n    int ipm_image_ok;') == 1,
            'context holds the image of the flag and the flag')
    require(spu.count(FLAG_AT) == 3,
            'invalidate, invalidate_ea and note_get test the flag first')
    require(spu.count('    if (!spu_ipm_context_eligible(spu)) return NULL;') == 1,
            'put_snap_mode tests the flag first')
    for name, first in (('spu_ipm_invalidate(', 'if (r->has && lsa < r->lsa + r->size'),
                        ('spu_ipm_invalidate_ea(', 'if (r->has && (uint64_t)ea < (uint64_t)r->ea'),
                        ('spu_ipm_note_get(', 'spu_ipm_invalidate(spu, lsa, size);')):
        at = spu.index('static inline void ' + name)
        require(FLAG_AT in spu[at:spu.index(first, at)],
                name + ' returns before its first record loop when the flag is clear')


def build_run(out, name, mutation, spu_dir, platform_dir, env):
    d = out / name
    d.mkdir()
    src, exe = d / 'check.c', d / ('check.exe' if os.name == 'nt' else 'check')
    # Copy only the header chain that reaches spu_inplace_merge.h so mutated
    # helpers shadow the tree while spu_context.h keeps its ../../include path.
    for header in ('spu_inplace_merge.h', 'spu_inplace_merge_runtime.inc', 'spu_dma.h'):
        (d / header).write_bytes((spu_dir / header).read_bytes())
    if mutation is not None:
        old, new = mutation
        target = d / ('spu_inplace_merge_runtime.inc' if name in TABLE_MUTANTS
                      else 'spu_dma.h' if name == 'resumed-get-trains'
                      else 'spu_inplace_merge.h')
        text = target.read_text(encoding='utf-8').replace('\r\n', '\n')
        target.write_text(text.replace(old, new, 1), encoding='utf-8')
    src.write_text(FIXTURE.read_text(encoding='utf-8').replace(
        '@IPM_INCLUDES@', '#include "spu_inplace_merge_runtime.inc"'), encoding='utf-8')
    if os.name == 'nt' and not os.environ.get('CC'):
        cmd = [env['MV_CLANG'], '/nologo', '/std:c17', '/TC', '/O2', '/UNDEBUG', '/D_CRT_SECURE_NO_WARNINGS',
               '/I' + str(d), '/I' + str(spu_dir), '/I' + str(platform_dir),
               str(src), '/Fe' + str(exe), '/Fo' + str(d) + os.sep]
    else:
        cmd = [env.get('CC', 'cc'), '-std=c11', '-D_GNU_SOURCE', '-O2', '-UNDEBUG', '-pthread',
               '-I' + str(d), '-I' + str(spu_dir), '-I' + str(platform_dir),
               str(src), str(platform_dir / 'win32_compat.c'), '-o', str(exe)]
    with (d / 'build.log').open('wb') as log:
        build = subprocess.run(cmd, env=env, cwd=d, stdout=log, stderr=subprocess.STDOUT, timeout=30)
    if build.returncode:
        return dict(name=name, build=build.returncode, log=(d / 'build.log').read_text(encoding='utf-8', errors='replace')[-3000:])
    clean_env = {k: v for k, v in env.items() if not k.startswith('SPU_')}
    runs = [subprocess.run([str(exe)], capture_output=True, text=True, timeout=10,
                           env=clean_env, cwd=d)]
    # Each child publishes its configuration once. Test disabled and invalid
    # settings in separate processes, not by resetting production state.
    for selection in ({}, {'SPU_INPLACE_MERGE': '0'}, {'SPU_INPLACE_MERGE': 'true'},
                      {'SPU_INPLACE_MERGE': '1', 'SPU_INPLACE_MERGE_IMAGES': '211,'},
                      {'SPU_INPLACE_MERGE': '1', 'SPU_INPLACE_MERGE_IMAGES': '211x'},
                      {'SPU_INPLACE_MERGE': '1', 'SPU_INPLACE_MERGE_IMAGES': '-1'}):
        runs.append(subprocess.run([str(exe), '--off'], capture_output=True, text=True,
                                   timeout=10, env={**clean_env, **selection}, cwd=d))
    return dict(name=name, build=0, run=next((r.returncode for r in runs if r.returncode), 0),
                out='\n'.join(r.stdout + r.stderr for r in runs).strip()[-3000:],
                exe_sha256=hashlib.sha256(exe.read_bytes()).hexdigest())

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=SPU / 'spu_inplace_merge.h',
                        help='spu_inplace_merge.h of the runtime tree to check')
    args = parser.parse_args()
    spu_dir = args.source.resolve().parent
    runtime = spu_dir.parent
    read = lambda p: p.read_text(encoding='utf-8').replace('\r\n', '\n')
    spu, inc, ctx, reg, chan, dma = (read(spu_dir / n) for n in
                                     ('spu_inplace_merge.h', 'spu_inplace_merge_runtime.inc',
                                      'spu_context.h', 'spu_mfc_registry.h', 'spu_channels.c', 'spu_dma.h'))
    source_checks(spu, inc, ctx, reg, chan, dma)
    env = os.environ.copy()
    if os.name == 'nt' and not env.get('CC'):
        sys.path.insert(0, str(ROOT / 'scripts'))
        from project import build_environment
        env = build_environment()
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ')
    out = ROOT / 'temp/checks' / ('spu-inplace-merge-' + stamp)
    out.mkdir(parents=True)
    platform_dir = runtime / 'platform'
    results = [build_run(out, 'current', None, spu_dir, platform_dir, env)]
    ok = results[0].get('build') == 0 and results[0].get('run') == 0
    first_log = str(results[0].get('out') or results[0].get('log') or '')
    print(('PASS ' if ok else 'FAIL ') + 'current: ' + first_log[-300:])
    for name, old, new in MUTANTS:
        source = (inc if name in TABLE_MUTANTS
                  else dma if name == 'resumed-get-trains' else spu)
        if source.count(old) != 1:
            print(f'FAIL mutant {name}: anchor found {source.count(old)} times'); ok = False; continue
        r = build_run(out, name, (old, new), spu_dir, platform_dir, env)
        results.append(r)
        caught = r.get('build') == 0 and r.get('run') == 1
        log_text = str(r.get('out') or r.get('log') or '')
        print(f"{'mutant' if caught else 'FAIL mutant'} {name} {'caught' if caught else 'NOT caught'}: "
              f"{[l for l in log_text.splitlines() if l.startswith('FAIL')][:2]}")
        ok = ok and caught
    inputs = [spu_dir / n for n in ('spu_inplace_merge.h', 'spu_context.h', 'spu_mfc_registry.h',
                                    'spu_channels.c', 'spu_dma.h', 'spu_inplace_merge_runtime.inc')]
    inputs += [FIXTURE, Path(__file__)]
    (out / 'result.json').write_text(json.dumps(dict(ok=ok, game_inputs=False, results=results,
        source_hashes={str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in inputs}), indent=2), encoding='utf-8')
    print('Evidence:', out)
    if not ok:
        sys.exit(1)
    print('PASS: SPU in-place merge contract and', len(MUTANTS), 'mutants rejected')


if __name__ == '__main__':
    main()
