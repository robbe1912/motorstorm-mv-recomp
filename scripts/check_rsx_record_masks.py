"""RSX record masks (issue 333, item 2): the masks of the flag arrays of a draw record.

A D3D12DrawRecord holds three flag arrays of 16 units: tex[u].set,
depth_view[u].enabled and tex_rt[u] >= 0. RSX_RECORD_MASKS=1 makes the walks of
render_frame and guest_sampler_bind read a u32 mask of the set units in the
place of the 16 flags. The flags stay the source of truth: each writer of a
flag writes the mask bit in the same step (rsx_record_masks.h).

Part 1 audits the production text: the three mask fields, the writers (no
direct write of a flag), the one copy helper of the three record creators, the
loops of the mask arm, the check pass, the prefetch calls and the bound rule.
Part 2 builds scripts/fixtures/rsx_record_masks.c around production text
(the texture unit, the current texture units, record_tex_copy,
record_rt_copy, record_mask_diff) with the production header, and runs each
case in both arms: arm 0 (RSX_RECORD_MASKS=0, the old loops) is the reference.
Part 3 runs the audit mutants and the compiled mutants.
"""
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
VIDEO = ROOT / 'vendor/ps3recomp/libs/video'
FIX = ROOT / 'scripts/fixtures'
HEADER = VIDEO / 'rsx_record_masks.h'
FIXTURE = FIX / 'rsx_record_masks.c'
RECORD_START = 'typedef struct {\n    u32 vb_byte_offset;'
# The two writers of a target in the resolve loop: the 2D binding and the cube
# path of RSX_RT_CUBE (#537). Each line names its site through the next line.
RT_WRITE = 'rsx_record_rt_write(&dr->tex_rt[_u], &dr->tex_rt_mask, (unsigned)_u, rt);'
BINDING_WRITE = RT_WRITE + '\n                    ID3D12Resource* _src = s_d3d.off_rt[rt].res;'
CUBE_WRITE = ('if (_c >= 0) {\n'
              '                        ' + RT_WRITE + '\n'
              '                        srv_write_ex(wslot, s_rt_cube[_c].res,')
CASES = ('copy', 'stale', 'writers', 'memo', 'planted', 'prefetch')
ARMS = (0, 1)

# The text of a function from its signature to its closing brace (comments and
# strings hold no braces for the count).
def function(source, signature):
    start = source.index(signature)
    opening = source.index('{', start)
    clean = re.sub(r'/\*[\s\S]*?\*/|//[^\n]*|"(?:\\.|[^"\\])*"',
                   lambda match: ' ' * len(match[0]), source)
    depth, end = 1, opening + 1
    while depth:
        depth += (clean[end] == '{') - (clean[end] == '}')
        end += 1
    return source[start:end]


def between(text, first, last):
    start = text.index(first)
    return text[start:text.index(last, start) + len(last)]


def audit(backend, header, samplers, depth):
    """The rules of the production text. A list of failures; empty: the text holds."""
    failures = []

    def need(ok, why):
        if not ok:
            failures.append(why)

    record = between(backend, RECORD_START, '} D3D12DrawRecord;')
    for field in ('u32 tex_set_mask;', 'u32 tex_rt_mask;', 'u32 depth_view_mask;'):
        need(record.count(field) == 1, f'the record declares {field} once')
    need('#include "rsx_record_masks.h"' in backend, 'the backend includes rsx_record_masks.h')
    # Every writer of a flag writes the mask bit of its unit in the same step.
    direct = re.compile(r'->tex\[[^\]\n]+\]\.set\s*=[^=]|->tex_rt\[[^\]\n]+\]\s*=[^=]'
                        r'|->depth_view\[[^\]\n]+\]\.enabled\s*=[^=]')
    for part, text in (('the backend', backend), ('the sampler tables', samplers), ('the native depth', depth)):
        hits = direct.findall(text)
        need(not hits, f'a flag of {part} is written without its mask bit: {hits[0].strip() if hits else ""}')
    # One copy helper, three call sites.
    copy = function(backend, 'static void record_tex_copy(')
    need(backend.count('static void record_tex_copy(') == 1, 'one record copy helper')
    need(backend.count('record_tex_copy(dr);') == 3, 'the three record creators call the copy helper')
    need('        memset(dr->tex, 0, sizeof dr->tex);\n        dr->tex_set_mask = 0;\n' in copy,
         'the copy helper zeroes the units and the set mask of a used record in the mask arm')
    need('        if (masked && !s_d3d.cur_texs[_u].set) continue;\n' in copy,
         'the copy helper copies the set units only in the mask arm')
    need(copy.count('rsx_record_flag_write(&dr->tex[_u].set, &dr->tex_set_mask, (unsigned)_u, '
                    's_d3d.cur_texs[_u].set);') == 1, 'the copy helper writes each set flag with its mask bit')
    need('    memset(dr->tex_rt, 0xFF, sizeof dr->tex_rt);' in copy and '    dr->tex_rt_mask = 0;\n' in copy,
         'the copy helper sets the targets to -1 with a zero mask')
    rt_copy = function(backend, 'static void record_rt_copy(')
    need('    memcpy(dr->tex_rt, src->tex_rt, sizeof dr->tex_rt);\n    dr->tex_rt_mask = src->tex_rt_mask;\n'
         in rt_copy, 'the memo path copies the targets with their mask')
    need(backend.count('record_rt_copy(dr, _pdr);') == 1 and backend.count('record_rt_copy(dr, _odr);') == 1,
         'the two memo paths copy the targets through the helper')
    # The walks of the mask arm.
    render = function(backend, 'static void render_frame(')
    for what, line in (('the pin loop', 'if (rsx_record_masks_on()) _tm = dr->tex_set_mask;'),
                       ('the feedback test', 'if (rsx_record_masks_on()) _fm = _fb_units & dr->tex_set_mask;'),
                       ('the set mask', 'if (rsx_record_masks_on()) _set_mask = dr->tex_set_mask;')):
        need(render.count(line) == 1, f'{what} walks the set mask of the record in the mask arm')
    need(render.count('if (rsx_record_masks_on()) _rtm = dr->tex_rt_mask;') == 2,
         'the two target loops of the replay walk the target mask in the mask arm')
    # The two writers of a target: the 2D binding and the cube path of RSX_RT_CUBE (#537).
    need(render.count('rsx_record_rt_write(&dr->tex_rt[_u], &dr->tex_rt_mask, (unsigned)_u, -1);') == 1 and
         render.count(RT_WRITE) == 2 and BINDING_WRITE in render and CUBE_WRITE in render,
         'the resolve loop writes the targets with their mask')
    need('rsx_record_flag_write(&dr->tex[0].set, &dr->tex_set_mask, 0, 1);' in render,
         'the RTT_VIEWRT block writes the set flag with its mask bit')
    # The check pass.
    pas = function(backend, 'static void record_masks_check_pass(')
    need('d < s_d3d.draw_count && d < MAX_DRAWS; d++' in pas and
         'if (!dr->is_vp || dr->is_clear) continue;\n' in pas and
         'if (record_mask_diff(dr)) s_recmask_differ++;\n' in pas,
         'the check pass compares each draw record of the batch')
    need('"[recmask] masks=%d records=%llu differ=%llu\\n"' in pas, 'the line of the check pass')
    call = 'if (rsx_record_masks_check_on()) record_masks_check_pass();'
    need(render.count(call) == 1 and render.index(call) < render.index('phase_draw_batch_begin();'),
         'the check pass runs once per batch before the replay')
    diff = function(backend, 'static unsigned record_mask_diff(')
    need('v.tex_set_mask = dr->tex_set_mask;\n    v.tex_rt_mask = dr->tex_rt_mask;\n'
         '    v.depth_view_mask = dr->depth_view_mask;\n    return rsx_record_mask_diff(&v);\n' in diff,
         'the compare of the check pass reads the three masks and the three flag arrays')
    # The prefetch: three walks, behind the switch, with the array bound.
    prefetch = 'rsx_record_prefetch(s_d3d.draws, sizeof(D3D12DrawRecord), s_d3d.draw_count, MAX_DRAWS, '
    need(render.count(prefetch) == 3, 'the three walks prefetch the record ahead')
    need(render.count('if (rsx_record_prefetch_on())\n') == 3, 'each prefetch stands behind the switch')
    # The depth views.
    clear = function(depth, 'static void native_depth_clear(')
    need('    memset(dr->depth_view, 0, sizeof(dr->depth_view));\n    dr->depth_view_mask = 0;\n' in clear,
         'the depth clear zeroes the views and their mask')
    prepare = function(depth, 'static void native_depth_prepare(')
    need('                memset(&dr->depth_view[u], 0, sizeof(dr->depth_view[u]));\n'
         '                rsx_record_depth_write(&dr->depth_view_mask, u, 0);\n' in prepare,
         'a cleared depth view clears its mask bit')
    need('            dr->depth_sample_mask |= 1u << u;\n'
         '            rsx_record_depth_write(&dr->depth_view_mask, u, 1);\n' in prepare,
         'a filled depth view sets its mask bit')
    # The sampler bind.
    bind = function(samplers, 'static int guest_sampler_bind(')
    need('        for (unsigned u = 0; u < 16; ++u) set[u] = (int)((dr->tex_set_mask >> u) & 1u);\n'
         '        dmask = mask & dr->depth_view_mask;\n'
         '    } else for (unsigned u = 0; u < 16; ++u) {\n'
         '        set[u] = dr->tex[u].set;\n' in bind,
         'the sampler bind reads the masks in the mask arm and the flags in the old arm')
    # The header: the bound rule and its code.
    need('Bound rule of the prefetch' in header and 'RSX_RECORD_MASKS=0 (the default)' in header,
         'the header states the bound rule and the default')
    index = function(header, 'static inline uint32_t rsx_record_prefetch_index(')
    need('    if (d >= capacity) return RSX_RECORD_NO_INDEX;\n' in index and
         '    if (at >= count || at >= capacity) return RSX_RECORD_NO_INDEX;\n' in index,
         'the prefetch index stops at the count and at the capacity')
    address = function(header, 'static inline const void* rsx_record_prefetch_address(')
    need('    if (at == RSX_RECORD_NO_INDEX) return NULL;\n'
         '    return (const char*)records + (size_t)at * stride;\n' in address,
         'no address without an index of the array')
    prefetch_function = function(header, 'static inline void rsx_record_prefetch(')
    need('rsx_record_prefetch_address(records, stride, count, capacity, d)' in prefetch_function and
         '    if (!address) return;\n' in prefetch_function and '_mm_prefetch(address, _MM_HINT_T0);' in prefetch_function,
         'the prefetch names the address of the bound function only')
    return failures


def copy_sites(backend):
    return [line for line in backend.split('\n') if line.strip() == 'record_tex_copy(dr);']


def audit_mutants(backend):
    """Each defect, put into the production text, must fail the audit."""
    second = copy_sites(backend)[1]
    return [
        ('helper-keeps-the-old-mask', 'backend', '        dr->tex_set_mask = 0;\n', '',
         'zeroes the units and the set mask'),
        ('memo-copy-without-mask', 'backend', '    dr->tex_rt_mask = src->tex_rt_mask;\n', '',
         'copies the targets with their mask'),
        ('flag-write-without-mask', 'backend',
         'rsx_record_flag_write(&dr->tex[0].set, &dr->tex_set_mask, 0, 1);', 'dr->tex[0].set = 1;',
         'written without its mask bit'),
        ('target-write-without-mask', 'backend', BINDING_WRITE,
         BINDING_WRITE.replace(RT_WRITE, 'dr->tex_rt[_u] = rt;'), 'written without its mask bit'),
        ('cube-path-write-without-mask', 'backend', CUBE_WRITE,
         CUBE_WRITE.replace(RT_WRITE, 'dr->tex_rt[_u] = rt;'), 'written without its mask bit'),
        ('second-creator-copies-alone', 'backend', '\n' + second + '\n', '\n' + second.replace('record_tex_copy(dr);', '(void)dr;') + '\n',
         'three record creators call the copy helper'),
        ('pin-loop-reads-the-flags', 'backend', 'if (rsx_record_masks_on()) _tm = dr->tex_set_mask;\n', '',
         'the pin loop walks the set mask'),
        ('feedback-test-reads-the-flags', 'backend', 'if (rsx_record_masks_on()) _fm = _fb_units & dr->tex_set_mask;\n', '',
         'the feedback test walks the set mask'),
        ('replay-target-loop-reads-the-flags', 'backend', 'if (rsx_record_masks_on()) _rtm = dr->tex_rt_mask;\n', '',
         'target loops of the replay walk the target mask'),
        ('check-pass-counts-clear-records', 'backend', 'if (!dr->is_vp || dr->is_clear) continue;\n        s_recmask_records++;',
         'if (!dr->is_vp) continue;\n        s_recmask_records++;', 'compares each draw record'),
        ('check-pass-removed', 'backend', 'if (rsx_record_masks_check_on()) record_masks_check_pass();\n', '',
         'the check pass runs once per batch'),
        ('check-pass-ignores-the-flags', 'backend', 'return rsx_record_mask_diff(&v);\n}', 'return 0;\n}',
         'reads the three masks and the three flag arrays'),
        ('prefetch-without-switch', 'backend', 'if (rsx_record_prefetch_on())\n            rsx_record_prefetch(',
         'if (0)\n            rsx_record_prefetch(', 'each prefetch stands behind the switch'),
        ('prefetch-past-the-array', 'backend', 's_d3d.draw_count, MAX_DRAWS, _d);', 's_d3d.draw_count, MAX_DRAWS + 8u, _d);',
         'the three walks prefetch the record ahead'),
        ('depth-clear-keeps-the-view-mask', 'depth', '    dr->depth_view_mask = 0;\n', '',
         'the depth clear zeroes the views and their mask'),
        ('depth-view-without-mask', 'depth', '            rsx_record_depth_write(&dr->depth_view_mask, u, 1);\n', '',
         'a filled depth view sets its mask bit'),
        ('sampler-bind-reads-the-set-flags', 'samplers', 'set[u] = (int)((dr->tex_set_mask >> u) & 1u);', 'set[u] = dr->tex[u].set;',
         'the sampler bind reads the masks'),
        ('sampler-bind-reads-the-depth-flags', 'samplers', 'dmask = mask & dr->depth_view_mask;', 'dmask = mask;',
         'the sampler bind reads the masks'),
        ('header-without-the-bound-rule', 'header', 'Bound rule of the prefetch', 'Rule of the prefetch',
         'states the bound rule'),
        ('prefetch-index-ignores-the-count', 'header', '    if (at >= count || at >= capacity) return RSX_RECORD_NO_INDEX;\n', '',
         'stops at the count and at the capacity'),
        ('prefetch-index-ignores-the-capacity', 'header', '    if (d >= capacity) return RSX_RECORD_NO_INDEX;\n',
         '    if (d > capacity) return RSX_RECORD_NO_INDEX;\n', 'stops at the count and at the capacity'),
        ('prefetch-address-without-the-index', 'header',
         '    if (at == RSX_RECORD_NO_INDEX) return NULL;\n    return (const char*)records', '    return (const char*)records',
         'no address without an index'),
        ('prefetch-names-the-array', 'header', '    if (!address) return;\n', '', 'the address of the bound function only'),
    ]


# name, part, old, new, arms, cases, the words of the FAIL line
def compiled_mutants():
    return [
        ('writer-wrong-bit', 'header',
         'static inline void rsx_record_flag_write(int* flag, uint32_t* mask, unsigned u, int value)\n'
         '{\n    const uint32_t bit = 1u << u;',
         'static inline void rsx_record_flag_write(int* flag, uint32_t* mask, unsigned u, int value)\n'
         '{\n    const uint32_t bit = 1u << ((u + 1u) & 15u);',
         ARMS, ('copy', 'writers'), 'the set mask is'),
        ('writer-keeps-a-cleared-bit', 'header',
         '    if (value) *mask |= bit;\n    else *mask &= ~bit;\n    *flag = value != 0;',
         '    if (value) *mask |= bit;\n    *flag = value != 0;',
         ARMS, ('stale', 'writers'), 'a cleared unit keeps its mask bit'),
        ('copy-site-missing-mask', 'backend', '        dr->tex_set_mask = 0;\n', '',
         (1,), ('copy', 'stale'), 'the set mask is'),
        ('memo-copy-without-mask', 'backend', '    dr->tex_rt_mask = src->tex_rt_mask;\n', '',
         ARMS, ('memo',), 'the target mask is'),
        ('prefetch-out-of-bound', 'header', '    if (at >= count || at >= capacity) return RSX_RECORD_NO_INDEX;\n', '',
         ARMS, ('prefetch',), 'names a record outside the array'),
        ('check-pass-reports-zero', 'backend', '    return rsx_record_mask_diff(&v);\n', '    return 0;\n',
         ARMS, ('planted',), 'the check pass reports 0 with one set flag without its mask bit'),
        ('diff-ignores-set-flags', 'header',
         "        if ((*(const int*)tex_set != 0) != ((v->tex_set_mask & bit) != 0)) differ++;\n", '',
         ARMS, ('planted',), 'the check pass reports 0 with one set flag without its mask bit'),
        ('diff-ignores-targets', 'header',
         '        if ((v->tex_rt[u] >= 0) != ((v->tex_rt_mask & bit) != 0)) differ++;\n', '',
         ARMS, ('planted',), 'the check pass reports 1 with a target index without its mask bit'),
    ]


def unit_text(backend):
    """The fixture with the production parts in the place of the placeholders."""
    record = between(backend, RECORD_START, '} D3D12DrawRecord;')
    masks = ''.join(line + '\n' for line in record.split('\n')
                    if re.search(r'\bu32 (tex_set_mask|tex_rt_mask|depth_view_mask);', line))
    cur = next(line for line in backend.split('\n')
               if 'struct { u32 off, raw, w, h, fmt, ctrl1, mips, depth; int cube; int set; } cur_texs[16];' in line)
    parts = (('@MASKS@', masks.rstrip('\n')), ('@UNIT@', between(record, '    struct {', '} tex[16];')), ('@CUR@', cur),
             ('@COPY@', function(backend, 'static void record_tex_copy(')),
             ('@RTCOPY@', function(backend, 'static void record_rt_copy(')),
             ('@DIFF@', function(backend, 'static unsigned record_mask_diff(')))
    text = FIXTURE.read_text(encoding='utf-8')
    for placeholder, body in parts:
        text = text.replace(placeholder, body)
    assert re.search(r'@[A-Z]+@', text) is None
    return text


def main():
    texts = {'backend': (VIDEO / 'rsx_d3d12_backend.c').read_text(encoding='utf-8'),
             'header': HEADER.read_text(encoding='utf-8'),
             'samplers': (VIDEO / 'rsx_d3d12_sampler_tables.inc').read_text(encoding='utf-8'),
             'depth': (VIDEO / 'rsx_d3d12_native_depth.inc').read_text(encoding='utf-8')}
    env = os.environ.copy()
    if os.name == 'nt':
        from project import build_environment
        env = build_environment()
    for name in ('RSX_RECORD_MASKS', 'RSX_RECORD_MASKS_CHECK', 'RSX_RECORD_PREFETCH'):
        env.pop(name, None)

    failures = audit(**texts)
    if failures:
        raise SystemExit('FAIL rsx record masks audit:\n  ' + '\n  '.join(failures))
    audited = audit_mutants(texts['backend'])
    for name, part, old, new, expected in audited:
        changed = dict(texts)
        assert changed[part].count(old) >= 1, name
        changed[part] = changed[part].replace(old, new, 1)
        found = audit(**changed)
        if not any(expected in failure for failure in found):
            raise SystemExit(f'FAIL rsx record masks: audit mutant {name} survived')
        print(f'mutant {name}: FAIL audit: {next(f for f in found if expected in f)}')
    print(f'audit: {len(audited)} mutants rejected')

    with tempfile.TemporaryDirectory(prefix='rsx-record-masks-') as directory:
        out = Path(directory)

        def build(name, parts):
            """A unit of the fixture with the production parts; a mutated part by its name."""
            include = out / (name + '-include')
            include.mkdir()
            (include / 'rsx_record_masks.h').write_text(parts['header'], encoding='utf-8')
            for header in ('rsx_env_once.h', 'rsx_depth_sample.h'):
                shutil.copy(VIDEO / header, include / header)
            unit = out / (name + '.c')
            unit.write_text(unit_text(parts['backend']), encoding='utf-8')
            exe = out / (name + ('.exe' if os.name == 'nt' else ''))
            if os.name == 'nt':
                command = [env['MV_CLANG'], '/nologo', '/std:c11', '/O2', '/W3', '/I' + str(include), str(unit),
                           '/Fe' + str(exe), '/Fo' + str(out) + os.sep]
            else:
                # A mutant deletes code and can leave a name unused or set. The
                # mutant is judged by its FAIL line, so its build keeps warnings
                # as warnings.
                command = [env.get('CC', 'cc'), '-std=gnu11', '-O2', '-Wall', '-Wextra', '-Werror', '-Wno-unused-function',
                           *(['-Wno-error'] if name.startswith('mutant-') else []),
                           '-I' + str(include), str(unit), '-o', str(exe)]
            compiled = subprocess.run(command, cwd=out, env=env, capture_output=True, text=True, timeout=180)
            if compiled.returncode:
                raise SystemExit(compiled.stdout + compiled.stderr)
            return exe

        def run(exe, case, arm):
            arm_env = dict(env, RSX_RECORD_MASKS=str(arm))
            return subprocess.run([str(exe), case], capture_output=True, text=True, timeout=60, env=arm_env)

        def passed(case, arm, result):
            """None when the case passes in the arm; else the first FAIL line or the exit."""
            lines = [line for line in (result.stdout + result.stderr).splitlines() if line.strip()]
            if result.returncode or not any(line.startswith(f'PASS {case} masks={arm}') for line in lines):
                return f'exit {result.returncode}: ' + (lines[0] if lines else 'no output')
            return None

        actual = build('actual', texts)
        for case in CASES:
            outputs = []
            for arm in ARMS:
                result = run(actual, case, arm)
                why = passed(case, arm, result)
                if why:
                    raise SystemExit(f'FAIL rsx record masks: {case} (masks={arm}): {why}')
                outputs.append(result.stdout.replace(f'masks={arm}', 'masks=X'))
                print(result.stdout.strip())
            if outputs[0] != outputs[1]:
                raise SystemExit(f'FAIL rsx record masks: {case} differs between the old arm and the mask arm')
        mutants = compiled_mutants()
        for name, part, old, new, arms, cases, expected in mutants:
            changed = dict(texts)
            assert changed[part].count(old) == 1, name
            changed[part] = changed[part].replace(old, new)
            exe = build('mutant-' + name, changed)
            exposed = [(case, arm, why) for case in cases for arm in arms
                       for why in [passed(case, arm, run(exe, case, arm))] if why and expected in why]
            if not exposed:
                raise SystemExit(f'FAIL rsx record masks: mutant {name} survived')
            case, arm, why = exposed[0]
            print(f'mutant {name} ({case}, masks={arm}): {why}')
    print(f'PASS rsx record masks: {len(CASES)} cases in {len(ARMS)} arms, {len(audited)} audit mutants, '
          f'{len(mutants)} compiled mutants')


if __name__ == '__main__':
    main()
