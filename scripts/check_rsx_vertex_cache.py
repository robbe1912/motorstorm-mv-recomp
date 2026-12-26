"""Check the RSX_VC_CACHE vertex cache: compile the production vc_upload and
vc_frame with the real attribute prepare and an authored guest memory, write
watch, uploaders and arenas; reject source mutants that drop a guard.
Three probes (fixtures/rsx_vertex_cache_probe.c.in, from the #363 review)
cover a restart-valued vertex in TRIANGLES, a MAIN window remap with
unchanged LOCAL indices, and a noncontiguous interior MAIN page: each must
miss with fresh bytes, and each fails when its guard is removed.
The persist fixture (fixtures/rsx_vertex_cache_persist.c.in) runs with
RSX_VC_PERSIST at 0 and at 1: the same range in two presented frames, a guest
write between the frames, overlapping unequal ranges, the byte bound with
eviction of the least recently used entry, a layout mask change, and the stats
line. Each rule of the persist heap has one mutant that must fail."""
import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
VIDEO = ROOT / 'vendor/ps3recomp/libs/video'

# Each removes one guard; the fixture must fail on every one.
MUTANTS = [
    ('index-span-unchecked', 'int clean = vm_clean_since(e->idx_ea, e->idx_len, e->ep_idx);', 'int clean = 1;'),
    ('vertex-spans-unchecked', 'if (clean && e->nspan)', 'if (0 && clean && e->nspan)'),
    ('held-vertices-unwatched', 'if (kind) {   /* held strip/fan vertices', 'if (0) {   /* held strip/fan vertices'),
    ('generation-ignored', 'e->gen == s_vca[e->arena].gen && ', ''),
    ('switch-without-drain', '        wait_for_gpu_required();\n        s_vc_last_switch = s_vc_frame;\n', '        s_vc_last_switch = s_vc_frame;\n'),
    ('switch-with-records-pending', ' && s_d3d.draw_count == 0) {', ') {'),
    ('switch-unthrottled', ' && s_vc_frame - s_vc_last_switch >= VC_SWITCH_GAP', ''),
    ('cursor-not-restored', '            if (kind) s_vc_io.cursor = e->cur_out;\n', ''),
    ('constants-not-keyed', '            if (n < 4u && type != 6u) {\n                if (n <= 1u) { memcpy(kp, &state->vertex_data4f[a][1], 4); kp++; }\n                if (n <= 2u) { memcpy(kp, &state->vertex_data4f[a][2], 4); kp++; }\n                memcpy(kp, &state->vertex_data4f[a][3], 4); kp++;\n            }\n', ''),
    ('disabled-constants-not-keyed', '        } else {\n            memcpy(kp, state->vertex_data4f[a], 16);\n            kp += 4;\n        }\n', '        }\n'),
    ('room-unchecked', 'if (at + need > s_vca_bytes)', 'if (0)'),
    ('verify-into-ring', 's_vc_io.dst = scratch; s_vc_io.room = vneed;', ''),
    ('verify-never-compares', 'n != e->out || memcmp(scratch,', 'n != e->out && memcmp(scratch,'),
    ('array-span-unchecked', 'if (ent->nspan) {', 'if (0 && ent->nspan) {'),
    ('array-dynamic-not-bypassed', 'if (was_dirty && ent->streak >= 2u) {', 'if (0 && was_dirty && ent->streak >= 2u) {'),
]

# RSX_VC_PERSIST: (name, value of the switch, anchor, replacement). The persist
# fixture is built at that value; it must fail on every one.
PERSIST_MUTANTS = [
    ('persist-array-span-unchecked', 1, 'ok = vm_clean_since(ent->ea0, ent->len0, ent->ep0);', 'ok = 1;'),
    ('persist-vertex-span-unchecked', 1, 'clean = vm_clean_since(e->ea0, e->len0, e->ep0);', 'clean = 1;'),
    ('persist-count-not-keyed', 1, '    keybuf[1] = first;\n    keybuf[2] = count;', '    keybuf[1] = first;\n    keybuf[2] = 0;'),
    ('persist-slot-addresses-not-keyed', 1,
     'u64 key = XXH3_64bits(keybuf, (size_t)(kp - keybuf) * sizeof(u32)); if (!key) key = 1;\n    vc_ent* ent = NULL; vc_ent* victim = NULL;',
     'u64 key = XXH3_64bits(keybuf, 4 * sizeof(u32)); if (!key) key = 1;\n    vc_ent* ent = NULL; vc_ent* victim = NULL;'),
    ('persist-block-without-eviction', 1, 'if (!vc_persist_evict(keep1, keep2)) return VC_NONE;',
     'if (!vc_persist_evict(keep1, keep2)) return 0;'),
    ('persist-never-evicts', 1, '        if (!vc_persist_evict(keep1, keep2)) return VC_NONE;',
     '        return VC_NONE;'),
    ('persist-hit-not-recent', 1, 'if (s_vcp_mru != i) { vc_persist_unlink(i); vc_persist_link(i); }',
     'if (0) { vc_persist_unlink(i); vc_persist_link(i); }'),
    ('persist-hit-use-not-stamped', 1, '    e->use_sub = s_vc_submit;\n    if (s_vcp_mru != i) {', '    if (s_vcp_mru != i) {'),
    ('persist-evicts-in-flight', 1, 'if (!vc_persist_passed(e->use_sub)) return 0;',
     'if (0 && !vc_persist_passed(e->use_sub)) return 0;'),
    ('persist-drops-in-flight', 1, 'if (vc_persist_passed(sub)) vc_persist_release_block(b, k);',
     'if (1) vc_persist_release_block(b, k);'),
    ('persist-switch-still-resets', 1, 'if (!s_vc_persist && a->top > s_vca_bytes / 4 * 3',
     'if (a->top > s_vca_bytes / 4 * 3'),
    ('persist-cross-counted-intra', 1, 's_vcst.cross_hits++; }\n    else s_vcst.intra_hits++;',
     's_vcst.intra_hits++; }\n    else s_vcst.cross_hits++;'),
]
PERSIST_FIXTURE = 'rsx_vertex_cache_persist.c.in'

# Probe case -> (name, mutant anchor, replacement). The probe must exit 0 on
# the source and 1 (reuses outdated data) on its mutant.
PROBES = {
    1: ('restart-skipped-in-triangles',
        'const int skip_restart = kind && state->restart_index_enable;',
        'const int skip_restart = state->restart_index_enable;'),
    2: ('main-remap-unchecked',
        'if (clean && main_mask && e->mn <= e->mx)',
        'if (0 && clean && main_mask && e->mn <= e->mx)'),
    3: ('interior-pages-unchecked',
        'for (u64 p = p0 + 0x100000u; p < end; p += 0x100000u)',
        'for (u64 p = (end - 1u) & ~0xFFFFFu; p < end; p += 0x100000u)'),
}


def function(text, signature, after=0):
    start = text.index(signature, after)
    return text[start:text.index('\n}\n', start) + 3]


def source_checks(text):
    """The parts the fixture does not compile: replay binding, merge, records."""
    render = text[text.index('static void render_frame(void)'):]
    assert 'if (dr->vb_buf) vc_arena_view(dr->vb_buf - 1, &want_loc, &want_size);' in render, 'replay binds a cached record\'s arena'
    assert 'dr->vb_stride != bound_vb_stride || want_loc != vbv.BufferLocation' in render, 'replay rebinds on a buffer change'
    merge = function(text, 'static int vp_triangle_can_merge(')
    assert 'pv->vb_buf == buf' in merge, 'a merge never spans two buffers'
    indexed = function(text, 'static void d3d12_draw_indexed(')
    assert 'const int bypass = vc_cont && s_d3d.draws[s_d3d.draw_count - 1].vb_buf == 0;' in indexed, 'ring continuations stay in the ring'
    assert 'dr->vb_byte_offset = rec; dr->vb_buf = rec_buf;' in indexed, 'indexed records carry their buffer'
    assert text.count('dr->vb_byte_offset = rec; dr->vb_buf = 0;') == 1, 'quad array records name the ring'
    assert text.count('dr->vb_byte_offset = rec; dr->vb_buf = rec_buf;') == 2, 'indexed and array triangle/strip records carry their buffer'
    present = text.index('rsx_fps_stats_on_present();')
    assert text.index('vc_frame();', present) - present < 64, 'arena switch at the counted present'
    # RSX_VC_PERSIST: a heap block goes back when the GPU passed the submit of
    # its last reader. The two counters come from these three sites only.
    for signature, call in (('static void submit_recorded_commands(void)\n{', 'vc_records_submitted();'),
                            ('static void gpu_pso_retire(void)\n{', 'vc_gpu_retired();'),
                            ('static void record_batch_retire(void)\n{', 'vc_gpu_retired();')):
        body = function(text, signature)
        assert body.endswith('    ' + call + '\n}\n'), signature + ' feeds the vertex cache lifetime rule after its work'
    assert text.count('vc_records_submitted();') == 1 and text.count('vc_gpu_retired();') == 2, \
        'the vertex cache lifetime counters have these call sites only'


def build_run(out, name, text, env, fixture='rsx_vertex_cache.c.in', define=''):
    t = text.replace('\r\n', '\n')
    first = t.index('enum { VC_N')
    decls = t[first:t.index('static void vc_arena_view(', first)]
    template = (ROOT / 'scripts/fixtures' / fixture).read_text(encoding='utf-8')
    if define:
        template = f'#define {define}\n' + template
    c = template.replace('@VC_DECLS@', decls).replace('@VC_FRAME@', function(t, 'static void vc_frame(void)\n{', first)) \
        .replace('@VC_RING@', function(t, 'static u32 vc_ring(', first)).replace('@VC_UPLOAD@', function(t, 'static u32 vc_upload(', first)) \
        .replace('@VC_RING_ARRAYS@', function(t, 'static u32 vc_ring_arrays(', first)).replace('@VC_UPLOAD_ARRAYS@', function(t, 'static u32 vc_upload_arrays(', first))
    d = out / name
    d.mkdir()
    src, exe = d / 'check.c', d / ('check.exe' if os.name == 'nt' else 'check')
    src.write_text(c, encoding='utf-8')
    fetch = VIDEO / 'rsx_vertex_fetch.c'
    include = ROOT / 'vendor/ps3recomp/include'
    if os.name == 'nt' and not os.environ.get('CC'):
        cmd = [env['MV_CLANG'], '/nologo', '/O1', '/I' + str(include), '/I' + str(VIDEO), str(src), str(fetch),
               '/Fe' + str(exe), '/Fo' + str(d) + os.sep]
    else:
        cmd = [env.get('CC', 'cc'), '-std=c11', '-O1', '-I' + str(include), '-I' + str(VIDEO), '-o', str(exe), str(src), str(fetch), '-lm']
    with (d / 'build.log').open('wb') as log:
        build = subprocess.run(cmd, env=env, stdout=log, stderr=subprocess.STDOUT, timeout=300)
    if build.returncode:
        return dict(name=name, build=build.returncode, log=(d / 'build.log').read_text(encoding='utf-8', errors='replace')[-3000:])
    run = subprocess.run([str(exe)], capture_output=True, text=True, timeout=60)
    return dict(name=name, build=0, run=run.returncode, out=(run.stdout + run.stderr).strip()[-600:],
                exe_sha256=hashlib.sha256(exe.read_bytes()).hexdigest())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=VIDEO / 'rsx_d3d12_backend.c')
    args = parser.parse_args()
    text = args.source.resolve().read_text(encoding='utf-8')
    source_checks(text.replace('\r\n', '\n'))
    env = os.environ.copy()
    if os.name == 'nt' and not env.get('CC'):
        from project import build_environment
        env = build_environment()
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ')
    out = ROOT / 'temp/checks' / ('rsx-vertex-cache-' + stamp)
    out.mkdir(parents=True)
    results = [build_run(out, 'current', text, env)]
    ok = results[0].get('build') == 0 and results[0].get('run') == 0
    print(('PASS ' if ok else 'FAIL ') + 'current: ' + (results[0].get('out') or results[0].get('log', '')))
    t = text.replace('\r\n', '\n')
    for name, old, new in MUTANTS:
        if t.count(old) != 1:
            print(f'FAIL mutant {name}: anchor found {t.count(old)} times'); ok = False; continue
        r = build_run(out, name, t.replace(old, new), env)
        results.append(r)
        caught = r.get('build') == 0 and r.get('run') != 0
        print(f"{'mutant' if caught else 'FAIL mutant'} {name} {'caught' if caught else 'NOT caught'}: {r.get('out', r.get('log', ''))[-160:]}")
        ok = ok and caught
    for case, (name, old, new) in PROBES.items():
        r = build_run(out, f'probe{case}', t, env, 'rsx_vertex_cache_probe.c.in', f'VC_PROBE_CASE {case}')
        results.append(r)
        good = r.get('build') == 0 and r.get('run') == 0
        print(f"{'PASS' if good else 'FAIL'} probe {case}: {r.get('out', r.get('log', ''))[-200:]}")
        ok = ok and good
        if t.count(old) != 1:
            print(f'FAIL probe mutant {name}: anchor found {t.count(old)} times'); ok = False; continue
        r = build_run(out, f'probe{case}-{name}', t.replace(old, new), env, 'rsx_vertex_cache_probe.c.in', f'VC_PROBE_CASE {case}')
        results.append(r)
        caught = r.get('build') == 0 and r.get('run') == 1
        print(f"{'probe mutant' if caught else 'FAIL probe mutant'} {name} {'caught' if caught else 'NOT caught'}: {r.get('out', r.get('log', ''))[-160:]}")
        ok = ok and caught
    for mode in (0, 1):
        r = build_run(out, f'persist{mode}', t, env, PERSIST_FIXTURE, f'VC_PERSIST_FIXTURE {mode}')
        results.append(r)
        good = r.get('build') == 0 and r.get('run') == 0
        print(f"{'PASS' if good else 'FAIL'} persist fixture, RSX_VC_PERSIST={mode}: {r.get('out', r.get('log', ''))[-300:]}")
        ok = ok and good
    for name, mode, old, new in PERSIST_MUTANTS:
        if t.count(old) != 1:
            print(f'FAIL mutant {name}: anchor found {t.count(old)} times'); ok = False; continue
        r = build_run(out, name, t.replace(old, new), env, PERSIST_FIXTURE, f'VC_PERSIST_FIXTURE {mode}')
        results.append(r)
        caught = r.get('build') == 0 and r.get('run') != 0
        print(f"{'mutant' if caught else 'FAIL mutant'} {name} {'caught' if caught else 'NOT caught'}: {r.get('out', r.get('log', ''))[-160:]}")
        ok = ok and caught
    inputs = [args.source.resolve(), ROOT / 'scripts/fixtures/rsx_vertex_cache.c.in',
              ROOT / 'scripts/fixtures' / PERSIST_FIXTURE,
              ROOT / 'scripts/fixtures/rsx_vertex_cache_probe.c.in', VIDEO / 'rsx_vertex_fetch.c',
              VIDEO / 'rsx_vertex_fetch.h', VIDEO / 'rsx_index_strip.h', VIDEO / 'rsx_vp_layout.h', Path(__file__)]
    (out / 'result.json').write_text(json.dumps(dict(ok=ok, game_inputs=False, results=results,
        source_hashes={str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in inputs}), indent=2), encoding='utf-8')
    print('Evidence:', out)
    if not ok:
        sys.exit(1)
    print('PASS: production vertex cache contract,', len(PROBES), 'probes and', len(MUTANTS) + len(PROBES),
          'mutants rejected; persist fixture in 2 modes and', len(PERSIST_MUTANTS), 'mutants rejected')


if __name__ == '__main__':
    main()
