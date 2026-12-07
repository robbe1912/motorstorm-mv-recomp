#!/usr/bin/env python3
"""Fold of the SPU admission checks (issue #391): one word holds the decisions of the
switches that have one value for a job.

1. Audits the production sources: spu_native_owned_run_ok and the two hop hooks read
   no switch on a call. The stop list and spu_task_launch_check keep their per-call tests.
   spu_task_launch_check makes the stack-reset scan only while an entry is registered.
   Each launch option is read from the environment one time. SPU_LAUNCH_QUIET_IMAGES is
   read one time: the list is written before its flag is published, and the hop tests the
   list for a job context only.
2. Compiles scripts/fixtures/spu_admission_fold.c with the production headers and with
   the production spu_task_launch_check (the text of spu_drain.c that holds it). For on,
   off and mixed switches the fixture holds:
   - spu_native_owned_run_ok gives the result of the retained per-call test
     (!spu_native_owned_stop_reason) on each state of the context;
   - spu_hop_lockstep and spu_hop_launch have the effect of the calls that they replace,
     and make no call when the word permits the skip; with SPU_ADM_LAUNCH_JOB_STEPS the
     launch hook makes the call only at the step where the LS-0 job end can hold;
   - the word holds no switch that the runtime did not read;
   - a job image of SPU_LAUNCH_QUIET_IMAGES skips the LS-0 job end while no trace option
     is on and no entry is registered. Mode "env-quiet" holds that the list is read one
     time. An image ID outside 0 to 255 stops the process.
3. --mutants builds one mutant of the production text for each rule. The audit and the
   fixture both run on each mutant. A mutant is rejected when the audit names it or when
   the fixture fails: a switch read on each call, a folded check that ignores one switch,
   a check of mutable state that the word holds in its place, a word taken before a
   switch was read, a publication that does not take the word again, the skip for every
   image, the launch check on a listed image, a list read on each call.
No game input; no performance claim.
"""
import argparse
import datetime
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import hashlib

root = Path(__file__).resolve().parents[1]
sdk = root / 'vendor/ps3recomp'
sys.path.insert(0, str(sdk / 'tools'))
if os.name == 'nt':
    from project import build_environment
    os.environ.update(build_environment())

GATE = 'runtime/spu/spu_native_owned.h'
HOP = 'runtime/spu/spu_context.h'
DRAIN = 'runtime/spu/spu_drain.c'
LOCK = 'runtime/spu/spu_lockstep.c'
CHANNELS = 'runtime/spu/spu_channels.c'
FILES = [GATE, HOP, DRAIN, LOCK, CHANNELS]
FIXTURE = root / 'scripts/fixtures/spu_admission_fold.c'
ENV_MODE = {'SPU_EXITTRACE': '7', 'SPU_NO_LS0_END': '1', 'SPU_STEPTRACE': '3', 'SPU_JOBDRAIN': '1'}
LAUNCH_OPTIONS = ['SPU_EXITTRACE', 'SPU_NO_LS0_END', 'SPU_STEPTRACE', 'SPU_STEPTRACE_FROM', 'SPU_JOBDRAIN',
                  'SPU_LAUNCH_QUIET_IMAGES']
INVALID_LIST = 'invalid SPU_LAUNCH_QUIET_IMAGES'
# mode -> (argument of the fixture, environment of the run, text that stops the process)
MODES = {
    'env': ('env', ENV_MODE, None), 'fold': ('fold', {}, None),
    'env-quiet': ('env-quiet', {'SPU_LAUNCH_QUIET_IMAGES': '7'}, None),
    'env-quiet-above': ('env-quiet', {'SPU_LAUNCH_QUIET_IMAGES': '300'}, INVALID_LIST),
    'env-quiet-negative': ('env-quiet', {'SPU_LAUNCH_QUIET_IMAGES': '-1'}, INVALID_LIST),
    'env-quiet-text': ('env-quiet', {'SPU_LAUNCH_QUIET_IMAGES': '7 x'}, INVALID_LIST),
}
# The reads of a switch that the folded gate and the hop hooks must not make.
SWITCH_READS = ['g_spu_ls_watch_n', 'g_spu_ls_probe', 'g_spu_smc_watch', 'g_spu_pm_svc_on', 'spu_owned_observed(',
                'getenv(', 'g_yz_lockstep_on', 'g_spu_launch_options', 'g_spu_stack_reset_n', 'spu_admission_read(']
LAUNCH_SKIP = '@launch_skip@'   # the skip blocks of spu_hop_launch
JOB_STEPS_SKIP = '@job_steps_skip@'   # the block of spu_hop_launch that holds the step count and the LS-0 job end
MUTANTS = {
    # A switch that a call reads again: the fold is undone.
    'tick-call-per-hop': [(HOP, '    if (__builtin_expect(g_spu_admission & SPU_ADM_NO_LOCKSTEP, 1)) return;\n', '')],
    'launch-call-per-hop': [(HOP, LAUNCH_SKIP, '')],
    'job-steps-call-per-hop': [(HOP, JOB_STEPS_SKIP, '')],
    'job-steps-switch-ignored': [(GATE, '        if (!(trace | stack)) admission |= SPU_ADM_LAUNCH_JOB_STEPS;\n', '')],
    'service-switch-per-call': [(GATE, '    return ((admission & SPU_ADM_SVC) && g_spu_svc_scope.ctx == ctx && spu_pm_svc_can_run(ctx,pc)) ||\n'
                                '           spu_pm_policy_pass_ok(ctx,pc) || spu_pm_home_ok(ctx,pc);\n',
                                '    return g_spu_pm_svc_on && spu_pm_svc_can_run(ctx,pc) || spu_pm_policy_pass_ok(ctx,pc) ||\n'
                                '           spu_pm_home_ok(ctx,pc);\n')],
    'stop-switches-per-call': [(GATE, '        (admission & SPU_ADM_STOP)) return 0;\n',
                               '        g_spu_ls_watch_n > 0 || g_spu_ls_probe > 0 || g_spu_smc_watch > 0 ||\n'
                               '        spu_owned_observed()) return 0;\n')],
    # A folded check that ignores one switch.
    'lockstep-switch-ignored': [(GATE, '    if (lockstep == 0) admission |= SPU_ADM_NO_LOCKSTEP;\n',
                                 '    admission |= SPU_ADM_NO_LOCKSTEP;\n')],
    'ls0-end-switch-ignored': [(GATE, '    if (launch & SPU_LAUNCH_NO_LS0_END) admission |= SPU_ADM_NO_LS0_END;\n', '')],
    'trace-option-ignored': [(GATE, '    if (!(trace | (launch & SPU_LAUNCH_JOBDRAIN))) admission |= SPU_ADM_LAUNCH_QUIET_POLICY;\n',
                             '    admission |= SPU_ADM_LAUNCH_QUIET_POLICY;\n')],
    'stack-entry-ignored': [(GATE, '    if (!(trace | stack) && (launch & SPU_LAUNCH_NO_LS0_END)) admission |= SPU_ADM_LAUNCH_QUIET_JOB;\n',
                            '    if (launch & SPU_LAUNCH_NO_LS0_END) admission |= SPU_ADM_LAUNCH_QUIET_JOB;\n')],
    'probe-switch-ignored': [(GATE, '        if (g_spu_job_dump > 0) admission |= SPU_ADM_PROBE;\n', '')],
    'observed-switch-ignored': [(GATE, '            spu_owned_observed()) admission |= SPU_ADM_STOP;',
                                '            0) admission |= SPU_ADM_STOP;')],
    'image-switch-ignored': [(GATE, '        if (spu_owned_image()) admission |= SPU_ADM_IMAGE;\n', '')],
    'service-switch-ignored': [(GATE, '        if (g_spu_pm_svc_on) admission |= SPU_ADM_SVC;\n', '')],
    # A check of mutable state that the word holds in its place.
    'interrupt-registers-not-per-call': [(GATE, '        ((ctx->irq_frame || ctx->irq_saved) && !spu_pm_home_pass(ctx)) ||\n', '')],
    'pending-interrupt-not-per-call': [(GATE, '        (ctx->int_enable && (ctx->event_status & ctx->event_mask)) ||\n', '')],
    'policy-fixed-for-job': [(HOP, '(ctx->policy_mode ? SPU_ADM_LAUNCH_QUIET_POLICY', '(1 ? SPU_ADM_LAUNCH_QUIET_POLICY')],
    'flow-record-not-per-hop': [(HOP, '    if (__builtin_expect(quiet && g_pm_flow_ctx != (void*)ctx, 1)) {\n', '    if (__builtin_expect(quiet && 1, 1)) {\n')],
    'steps-not-counted': [(HOP, '        if (!(admission & SPU_ADM_NO_LS0_END)) ++ctx->steps;\n', '')],
    'job-steps-end-skipped': [(HOP, '        if (__builtin_expect(ctx->steps && !((uint32_t)ctx->pc & SPU_LS_MASK) && ctx->image_id > 0, 0))\n            spu_task_launch_check(ctx, fn);\n',
                               '        if (0)\n            spu_task_launch_check(ctx, fn);\n')],
    'job-steps-end-counted-twice': [(HOP, '            spu_task_launch_check(ctx, fn);\n        else\n            ++ctx->steps;\n',
                                    '            ++ctx->steps, spu_task_launch_check(ctx, fn);\n        else\n            ++ctx->steps;\n')],
    'job-steps-not-counted': [(HOP, '        else\n            ++ctx->steps;\n', '        else\n            (void)0;\n')],
    # A word taken before a switch was read.
    'word-before-probes-read': [(GATE, 'g_spu_ls_watch_n >= 0 && g_spu_ls_probe >= 0 && g_spu_smc_watch >= 0 &&', '1 &&')],
    'word-before-dump-read': [(GATE, '    if (g_spu_job_dump && g_spu_ls_watch_n >= 0', '    if (1 && g_spu_ls_watch_n >= 0')],
    'word-before-owned-read': [(GATE, '        spu_owned_word_load(&g_spu_native_owned_observed) && spu_owned_word_load(&g_spu_native_owned_image)) {\n',
                               '        1) {\n')],
    'word-before-lockstep-read': [(GATE, '    if (lockstep == 0) admission |= SPU_ADM_NO_LOCKSTEP;\n',
                                   '    if (lockstep <= 0) admission |= SPU_ADM_NO_LOCKSTEP;\n')],
    'word-before-launch-read': [(GATE, '    if (launch) {\n', '    if (1) {\n')],
    # A publication that does not take the word again.
    'launch-options-not-published': [(DRAIN, '    spu_admission_retake();\n    return flags;\n', '    return flags;\n')],
    'lockstep-not-published': [(LOCK, '    g_yz_lockstep_on = on;\n    spu_admission_retake();', '    g_yz_lockstep_on = on;')],
    'stack-entry-not-published': [(CHANNELS, '    /* The entry is stored: the admission word is taken again after the count. */\n    spu_admission_retake();\n', '')],
    'service-switch-not-published': [(CHANNELS, '    g_spu_pm_svc_on = on;\n    spu_admission_retake();\n', '    g_spu_pm_svc_on = on;\n')],
    # The resolver tail of spu_indirect_branch and the job start.
    'resolver-stack-reset-always-skipped': [(CHANNELS, 'if (!(g_spu_admission & SPU_ADM_NO_STACK_RESET)) spu_check_stack_reset(ctx, fn);',
                                            'if (0) spu_check_stack_reset(ctx, fn);')],
    'job-start-take-removed': [(CHANNELS, '    (void)spu_admission();\n', '')],
    # The scan of the launch check runs only while a stack-reset entry is registered.
    'launch-stack-reset-always-skipped': [(DRAIN, 'if (!(g_spu_admission & SPU_ADM_NO_STACK_RESET)) spu_check_stack_reset(ctx, (void (*)(spu_context*))fn);',
                                          'if (0) spu_check_stack_reset(ctx, (void (*)(spu_context*))fn);')],
    'launch-stack-reset-always-called': [(DRAIN, 'if (!(g_spu_admission & SPU_ADM_NO_STACK_RESET)) spu_check_stack_reset(ctx, (void (*)(spu_context*))fn);',
                                         '{ spu_check_stack_reset(ctx, (void (*)(spu_context*))fn); }')],
    # SPU_LAUNCH_QUIET_IMAGES: the skip is for the named job images only.
    'quiet-image-skip-for-every-image': [(HOP, '        quiet = spu_launch_image_quiet(ctx->image_id);\n', '        quiet = 1;\n')],
    'quiet-image-check-still-runs': [(HOP, '        quiet = spu_launch_image_quiet(ctx->image_id);\n', '        quiet = 0;\n')],
    'quiet-image-other-image-read': [(HOP, 'quiet = spu_launch_image_quiet(ctx->image_id);', 'quiet = spu_launch_image_quiet(7);')],
    'quiet-image-list-read-per-call': [(HOP, '    const int admission = g_spu_admission;\n',
                                        '    const int admission = g_spu_admission | (getenv("SPU_LAUNCH_QUIET_IMAGES") ? 0 : 0);\n')],
    'quiet-image-reader-read-per-call': [(GATE, '        if (!(trace | stack) && (launch & SPU_LAUNCH_QUIET_IMAGES)) admission |= SPU_ADM_LAUNCH_QUIET_IMAGE;\n',
                                          '        if (!(trace | stack) && getenv("SPU_LAUNCH_QUIET_IMAGES")) admission |= SPU_ADM_LAUNCH_QUIET_IMAGE;\n')],
    'quiet-image-trace-ignored': [(GATE, 'if (!(trace | stack) && (launch & SPU_LAUNCH_QUIET_IMAGES)) admission',
                                  'if ((launch & SPU_LAUNCH_QUIET_IMAGES)) admission')],
    'quiet-image-stack-entry-ignored': [(GATE, 'if (!(trace | stack) && (launch & SPU_LAUNCH_QUIET_IMAGES)) admission',
                                        'if (!(trace) && (launch & SPU_LAUNCH_QUIET_IMAGES)) admission')],
    'quiet-image-list-applied-to-policy': [(HOP, 'admission & SPU_ADM_LAUNCH_QUIET_IMAGE) && !ctx->policy_mode, 0))',
                                            'admission & SPU_ADM_LAUNCH_QUIET_IMAGE), 0))')],
    'quiet-image-bit-ignored': [(HOP, 'g_spu_launch_quiet[id >> 6]) >> (id & 63)) & 1u);', 'g_spu_launch_quiet[id >> 6]) >> 0) & 1u);')],
    'quiet-image-word-ignored': [(HOP, 'g_spu_launch_quiet[id >> 6]', 'g_spu_launch_quiet[0]')],
    'quiet-image-range-not-checked': [(HOP, 'return id < SPU_LAUNCH_QUIET_MAX &&', 'return id < 16 * SPU_LAUNCH_QUIET_MAX &&')],
    'quiet-image-parser-accepts-high-id': [(DRAIN, 'if (end == list || id < 0 || id >= SPU_LAUNCH_QUIET_MAX) {', 'if (end == list || id < 0) {')],
    'quiet-image-parser-accepts-negative': [(DRAIN, 'if (end == list || id < 0 || id >= SPU_LAUNCH_QUIET_MAX) {', 'if (end == list || id >= SPU_LAUNCH_QUIET_MAX) {')],
    'quiet-image-parser-accepts-text': [(DRAIN, 'if (end == list || id < 0 || id >= SPU_LAUNCH_QUIET_MAX) {', 'if (id < 0 || id >= SPU_LAUNCH_QUIET_MAX) {')],
    'quiet-image-list-not-read': [(DRAIN, '    if (spu_launch_quiet_read(getenv("SPU_LAUNCH_QUIET_IMAGES"))) flags |= SPU_LAUNCH_QUIET_IMAGES;\n', '')],
    'quiet-image-list-read-after-publish': [(DRAIN, '    if (spu_launch_quiet_read(getenv("SPU_LAUNCH_QUIET_IMAGES"))) flags |= SPU_LAUNCH_QUIET_IMAGES;\n', ''),
                                           (DRAIN, '#endif\n    /* The admission word takes these options',
                                            '#endif\n    if (spu_launch_quiet_read(getenv("SPU_LAUNCH_QUIET_IMAGES"))) flags |= SPU_LAUNCH_QUIET_IMAGES;\n'
                                            '    /* The admission word takes these options')],
    'quiet-image-empty-list-sets-flag': [(DRAIN, 'spu_launch_quiet_store(&g_spu_launch_quiet[i], bits[i]);\n    return any;\n',
                                          'spu_launch_quiet_store(&g_spu_launch_quiet[i], bits[i]);\n    return 1;\n')],
}


def function_body(text, name):
    m = re.search(r'^[^\n;]*\b' + re.escape(name) + r'\s*\([^;{]*\)\s*\{', text, re.M)
    if not m:
        return None
    i = m.end(); depth = 1; n = len(text)
    while depth and i < n:            # skip comments and string literals
        c = text[i]
        if text.startswith('//', i):
            i = text.find('\n', i); i = n if i < 0 else i
        elif text.startswith('/*', i):
            i = text.find('*/', i + 2) + 2
        elif c in '"\'':
            i += 1
            while i < n and text[i] != c:
                i += 2 if text[i] == '\\' else 1
            i += 1
        else:
            depth += (c == '{') - (c == '}'); i += 1
    return text[m.start():i]


def hop_launch_body(text):
    return function_body(text, 'spu_hop_launch')

def launch_skip(text):
    """The blocks of spu_hop_launch that skip the call."""
    body = hop_launch_body(text)
    start = body.index('    int quiet = admission & (ctx->policy_mode ? SPU_ADM_LAUNCH_QUIET_POLICY')
    return body[start:body.rindex('    spu_task_launch_check(ctx, fn);\n')]

def job_steps_skip(text):
    """The block of spu_hop_launch that holds the step count and the LS-0 job end
    of a job context (SPU_ADM_LAUNCH_JOB_STEPS)."""
    body = hop_launch_body(text)
    start = body.index('    if (__builtin_expect((admission & SPU_ADM_LAUNCH_JOB_STEPS) && !ctx->policy_mode &&\n')
    return body[start:body.rindex('    spu_task_launch_check(ctx, fn);\n')]


def launch_block(drain):
    """The production spu_task_launch_check with its options: from the step ring to
    the end of the function."""
    body = function_body(drain, 'spu_task_launch_check')
    assert body, 'spu_task_launch_check not found'
    start = drain.index('static _Thread_local uint32_t t_recent[32];')
    return drain[start:drain.index(body) + len(body)]


def audit(sources):
    bad = []
    body = function_body(sources[GATE], 'spu_native_owned_run_ok')
    if body is None:
        bad.append(GATE + ': spu_native_owned_run_ok not found')
    else:
        bad += [GATE + ': spu_native_owned_run_ok reads ' + s + ' on a call' for s in SWITCH_READS if s in body]
    for name in ('spu_hop_lockstep', 'spu_hop_launch', 'spu_launch_image_quiet'):
        body = function_body(sources[HOP], name)
        if body is None:
            bad.append(HOP + ': ' + name + ' not found')
            continue
        bad += [HOP + ': ' + name + ' holds ' + s for s in ('getenv(', 'spu_admission(', 'spu_admission_read(', 'spu_native_owned_') if s in body]
    body = function_body(sources[HOP], 'spu_launch_image_quiet')
    if body is None:
        bad.append(HOP + ': spu_launch_image_quiet not found')
    else:
        bad += [HOP + ': spu_launch_image_quiet lost ' + s
                for s in ('id < SPU_LAUNCH_QUIET_MAX', 'g_spu_launch_quiet[id >> 6]) >> (id & 63)') if s not in body]
    body = function_body(sources[GATE], 'spu_native_owned_stop_reason')
    if body is None:
        bad.append(GATE + ': spu_native_owned_stop_reason not found')
    else:
        kept = ['g_spu_ls_watch_n > 0', 'g_spu_ls_probe > 0', 'g_spu_smc_watch > 0', 'spu_owned_observed()',
                'spu_owned_image()', 'g_spu_pm_svc_on']
        bad += [GATE + ': spu_native_owned_stop_reason lost its per-call test ' + s for s in kept if s not in body]
    body = function_body(sources[DRAIN], 'spu_task_launch_check')
    if body is None:
        bad.append(DRAIN + ': spu_task_launch_check not found')
    else:
        bad += [DRAIN + ': spu_task_launch_check lost ' + s
                for s in ('spu_launch_flags()', 'ctx->steps++',
                          'if (!(g_spu_admission & SPU_ADM_NO_STACK_RESET)) spu_check_stack_reset(ctx, (void (*)(spu_context*))fn);')
                if s not in body]
        if 'getenv(' in body:
            bad.append(DRAIN + ': spu_task_launch_check reads the environment on a call')
    bad += [DRAIN + ': getenv("%s") is read %d times' % (name, sources[DRAIN].count('getenv("%s")' % name))
            for name in LAUNCH_OPTIONS if sources[DRAIN].count('getenv("%s")' % name) != 1]
    m = re.search(r'#define SPU_DRAIN\(ctx\) do \{(.*?)\n\} while \(0\)', sources[HOP], re.S)
    if not m:
        bad.append(HOP + ': SPU_DRAIN not found')
    else:
        bad += [HOP + ': SPU_DRAIN lost ' + s for s in ('spu_hop_lockstep(ctx);', 'spu_hop_launch((ctx), (void*)_tf);')
                if s not in m.group(1)]
        bad += [HOP + ': SPU_DRAIN calls ' + s for s in ('yz_lockstep_tick(', 'spu_task_launch_check(') if s in m.group(1)]
    body = function_body(sources[GATE], 'spu_admission_read')
    if body is None:
        bad.append(GATE + ': spu_admission_read not found')
    else:
        bad += [GATE + ': spu_admission_read reads a switch ' + s for s in ('getenv(', 'spu_native_owned_policy(', 'spu_native_owned_can_run(', 'spu_native_owned_run_ok(', 'spu_native_owned_enabled(', 'spu_ls_gate_init(') if s in body]
        if 'if (!(trace | stack) && (launch & SPU_LAUNCH_QUIET_IMAGES)) admission |= SPU_ADM_LAUNCH_QUIET_IMAGE;' not in body:
            bad.append(GATE + ': spu_admission_read lost the bit of the image list')
    for name, source, write in (('spu_launch_flags_init', DRAIN, 'g_spu_launch_options, flags'),
                                ('ls_arm_now', LOCK, 'g_yz_lockstep_on = on;'),
                                ('spu_register_stack_reset_entry', CHANNELS, 's_stack_reset[g_spu_stack_reset_n++].image_id'),
                                ('spu_pm_services_register', CHANNELS, 'g_spu_pm_svc_on = on;')):
        body = function_body(sources[source], name)
        if body is None:
            bad.append(source + ': ' + name + ' not found')
        elif body.count('spu_admission_retake();') != (3 if name == 'spu_pm_services_register' else 1):
            bad.append(source + ': ' + name + ' writes a switch and does not take the admission word again')
        elif name != 'spu_pm_services_register' and body.index('spu_admission_retake();') < body.index(write):
            bad.append(source + ': ' + name + ' takes the admission word again before its last write')
    body = function_body(sources[DRAIN], 'spu_launch_flags_init')
    if body and 'spu_launch_quiet_read(' in body and body.index('spu_launch_quiet_read(') > body.index('g_spu_launch_options, flags'):
        bad.append(DRAIN + ': spu_launch_flags_init publishes the options before the list is read')
    if body is not None and 'if (spu_launch_quiet_read(getenv("SPU_LAUNCH_QUIET_IMAGES"))) flags |= SPU_LAUNCH_QUIET_IMAGES;' not in body:
        bad.append(DRAIN + ': spu_launch_flags_init lost the read of SPU_LAUNCH_QUIET_IMAGES')
    body = function_body(sources[DRAIN], 'spu_launch_quiet_read')
    if body is None:
        bad.append(DRAIN + ': spu_launch_quiet_read not found')
    else:
        bad += [DRAIN + ': spu_launch_quiet_read lost ' + s
                for s in ('if (end == list || id < 0 || id >= SPU_LAUNCH_QUIET_MAX) {', 'invalid SPU_LAUNCH_QUIET_IMAGES', 'abort();',
                          'spu_launch_quiet_store(&g_spu_launch_quiet[i], bits[i]);')
                if s not in body]
    if sources[HOP].count('SPU_GATE uint64_t g_spu_launch_quiet[SPU_LAUNCH_QUIET_MAX / 64] = {0, 0, 0, 0};') != 1:
        bad.append(HOP + ': the list of SPU_LAUNCH_QUIET_IMAGES is not one merged definition')
    body = function_body(sources[DRAIN], 'spu_drain_call_scoped_body_impl')
    if body is not None:
        bad += [DRAIN + ': spu_drain_call_scoped_body_impl lost ' + s
                for s in ('spu_hop_lockstep(ctx);', 'spu_hop_launch(ctx, (void*)fn);') if s not in body]
        bad += [DRAIN + ': spu_drain_call_scoped_body_impl calls ' + s
                for s in ('yz_lockstep_tick(', 'spu_task_launch_check(') if s in body]
    if sources[HOP].count('SPU_GATE volatile int g_yz_lockstep_on = -1;') != 1 or 'int g_yz_lockstep_on = -1' in sources[LOCK]:
        bad.append('the lockstep switch is not one merged definition in ' + HOP)
    if sources[CHANNELS].count('if (!(g_spu_admission & SPU_ADM_NO_STACK_RESET)) spu_check_stack_reset(ctx, fn);') != 1:
        bad.append(CHANNELS + ': spu_indirect_branch must call spu_check_stack_reset unless no entry is registered')
    body = function_body(sources[CHANNELS], 'spu_run_with_halt')
    if body is None or '(void)spu_admission();' not in body:
        bad.append(CHANNELS + ': spu_run_with_halt does not take the admission word')
    return bad


def stage(out, label, sources):
    """A copy of the production SPU sources with the changed texts and the launch block."""
    d = out / label
    shutil.copytree(sdk / 'runtime/spu', d / 'runtime/spu')
    shutil.copytree(sdk / 'include', d / 'include')
    shutil.copytree(sdk / 'runtime/platform', d / 'runtime/platform')
    for name in FILES:
        (d / name).write_text(sources[name], encoding='utf-8', newline='\n')
    (d / 'runtime/spu/launch_block.inc').write_text(launch_block(sources[DRAIN]), encoding='utf-8', newline='\n')
    (d / 'runtime/spu/lockstep_arm.inc').write_text(function_body(sources[LOCK], 'ls_arm_now') + '\n', encoding='utf-8', newline='\n')
    return d


def build(d):
    exe = d / ('fixture.exe' if os.name == 'nt' else 'fixture')
    if os.name == 'nt':
        compiler = os.environ.get('MV_CLANG') or shutil.which('clang-cl')
        if not compiler:
            raise SystemExit('clang-cl plus the Visual Studio developer environment is required')
        command = [compiler, '/nologo', '/TC', '/std:c17', '/O2', '/UNDEBUG', '/I' + str(d / 'runtime/spu'),
                   '/Fo' + str(d) + os.sep, '/Fe' + str(exe), str(FIXTURE)]
    else:
        compiler = os.environ.get('CC') or shutil.which('cc')
        if not compiler:
            raise SystemExit('C compiler required')
        command = [compiler, '-std=gnu17', '-O2', '-UNDEBUG', '-I' + str(d / 'runtime/spu'), str(FIXTURE), '-o', str(exe)]
    result = subprocess.run(command, capture_output=True, text=True, timeout=300)
    log = result.stdout + result.stderr
    (d / 'build.log').write_text(log, encoding='utf-8')
    return exe, result.returncode, log


def run(exe, mode):
    """One mode of the fixture. A mode with a stop text passes when the process stops
    with that text on stderr and a nonzero exit."""
    argument, switches, stop = MODES[mode]
    env = {k: v for k, v in os.environ.items() if not k.startswith('SPU_')}
    env.update(switches)
    try:
        result = subprocess.run([str(exe), argument], capture_output=True, text=True, timeout=30, env=env)
    except subprocess.TimeoutExpired:
        return dict(mode=mode, returncode='timeout', passed=False, text=[], stop=[], fail=['FAIL ' + mode + ': timeout'])
    lines = (result.stdout + result.stderr).splitlines()
    if stop:
        passed = result.returncode != 0 and stop in result.stderr
        return dict(mode=mode, returncode=result.returncode, passed=passed, text=[], stop=[line for line in lines if stop in line][:1],
                    fail=[] if passed else ['FAIL ' + mode + ': the process did not stop'])
    return dict(mode=mode, returncode=result.returncode, passed=result.returncode == 0,
                text=[line for line in lines if line.startswith('PASS')][:1], stop=[],
                fail=[line for line in lines if line.startswith('FAIL')][:2])


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--mutants', action='store_true',
                        help='also build one mutant of the production text per rule and require that it is rejected')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ')
    out = (args.output or root / 'temp/checks' / ('spu-admission-fold-' + stamp)).resolve()
    out.mkdir(parents=True, exist_ok=False)
    sources = {name: (sdk / name).read_text(encoding='utf-8') for name in FILES}
    report = dict(game_inputs=False, fixture_sha256=hashlib.sha256(FIXTURE.read_bytes()).hexdigest(),
                  sources={name: hashlib.sha256((sdk / name).read_bytes()).hexdigest() for name in FILES})
    ok = True
    bad = audit(sources)
    report['audit'] = bad
    print('audit: ' + ('the folded checks read no switch on a call' if not bad else 'FAIL ' + '; '.join(bad)))
    ok &= not bad
    exe, code, log = build(stage(out, 'production', sources))
    report['production'] = dict(build=code)
    if code:
        print('production: BUILD FAILED\n' + '\n'.join(x for x in log.splitlines() if 'error' in x.lower())[-1500:])
        ok = False
    else:
        for mode in MODES:
            rec = run(exe, mode)
            report['production'][mode] = rec
            print('production ' + mode + ': ' + ((' '.join(rec['text']) or ' '.join(rec['stop'])) if rec['passed']
                                                  else 'FAIL ' + ' | '.join(rec['fail'])))
            ok &= rec['passed']
    if args.mutants:
        report['mutants'] = {}
        for name, patches in MUTANTS.items():
            changed = dict(sources)
            try:
                for target, old, new in patches:
                    if old in (LAUNCH_SKIP, JOB_STEPS_SKIP):
                        old = launch_skip(changed[HOP]) if old == LAUNCH_SKIP else job_steps_skip(changed[HOP])
                    assert changed[target].count(old) == 1, (target, old)
                    changed[target] = changed[target].replace(old, new)
            except AssertionError as error:
                report['mutants'][name] = dict(killed=False, by='patch', error=str(error)[:300])
                print(f'mutant {name}: PATCH TEXT NOT UNIQUE: {str(error)[:200]}')
                ok = False
                continue
            # The audit and the fixture both run on each mutant: the audit names the
            # text, the fixture holds the behavior.
            named = audit(changed)
            exe, code, log = build(stage(out, 'mutant-' + name, changed))
            if code:
                report['mutants'][name] = dict(killed=False, by='build', problems=named, log=log[-1500:])
                print(f'mutant {name}: BUILD FAILED')
                print('\n'.join(x for x in log.splitlines() if 'error' in x.lower())[-800:])
                ok = False
                continue
            runs = [run(exe, mode) for mode in MODES]
            killed = any(not rec['passed'] for rec in runs)
            by = [word for word, hit in (('audit', named), ('fixture', killed)) if hit]
            report['mutants'][name] = dict(killed=bool(by), by=' and '.join(by) or None, problems=named, runs=runs)
            print(f'mutant {name}: ' + ('rejected by the ' + ' and the '.join(by) if by else 'SURVIVED') +
                  ' ' + ' | '.join(line for rec in runs for line in rec['fail']))
            ok &= bool(by)
    report['status'] = 'PASS' if ok else 'FAIL'
    (out / 'result.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(report['status'] + ' spu_admission_fold ' + str(out))
    return 0 if ok else 1


if __name__ == '__main__':
    raise SystemExit(main())
