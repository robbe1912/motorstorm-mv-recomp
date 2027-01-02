"""Game-free check: the sound follows the output device chosen in Windows (libs/audio/cellAudio.c).

1. Windows: cellAudio.c with devices made of memory (fixtures/audio_output_follow.c). Another device is chosen,
   the device is unplugged, none is left, one cannot be opened at first or changes its format. Check submission
   order during a slow switch and guest timing without a device. This does not prove gapless playback.
2. Fail output event creation, event setup, buffer size, start and callback registration. Check numbered
   blocks across retries. Exercise enumeration errors and an empty list without opening real devices.
3. Force mute, startup, packet, notification and shutdown failures on memory devices. Check clock pacing,
   rejected frames, stream replacement, handle ownership and restart. Check numbered playback on temporary
   refusals and a switch with a queued tail. Stop the clock and lose individual wakes. Publish a replacement
   during a failed call. Repeat failures on fresh streams of the same endpoint.
4. Choose an output as the menu and AUDIO_OUTPUT do (--output): another default device, one that is unplugged and
   comes back, one that is not there, the list of the names, and a restart of the sound.
5. --devices: the same code on the real output devices of this PC, in silence and without touching a setting.
"""
import argparse, os, shutil, subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PS3 = ROOT / 'vendor/ps3recomp'
AUDIO = PS3 / 'libs/audio'
SYNC = PS3 / 'runtime/memory/guest_read_sync.c'
FIXTURE = ROOT / 'scripts/fixtures/audio_output_follow.c'
WORK = ROOT / 'build/self-tests/audio-output-follow'

BROKEN = {
    'does-not-listen': [('return flow == eRender ? device_news() : S_OK;', 'return S_OK;')],
    'listens-to-microphones': [('return flow == eRender ? device_news() : S_OK;', 'return device_news();')],
    'looks-at-each-state': [('return chosen ? device_news() : S_OK;', 'return device_news();')],
    'keeps-the-old-device': [('if (!s_out_next || (s_out && s_out_done)) return 0;', 'if (!s_out_next || s_out) return 0;')],
    'opens-the-same-device-again': [('!(current && wcscmp(current->id, id) == 0)', '1')],
    'never-closes': [('        audio_output_close(done);\n', '        (void)done;\n')],
    'forgets-an-unused-one': [('audio_output_close((AudioOutput*)InterlockedExchangePointer(&s_out_next, out));',
                               'InterlockedExchangePointer(&s_out_next, out);')],
    'lost-device-not-reported': [('        s_out = NULL;\n        SetEvent(s_device_wake);\n', '        s_out = NULL;\n')],
    'tries-only-once': [('        wait = 1000;', '        wait = FAILED(hr) ? INFINITE : 1000;')],
    'no-conversion': [('AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM | AUDCLNT_STREAMFLAGS_SRC_DEFAULT_QUALITY |', '')],
    'clock-counts-from-the-start': [('            if (!on_clock)\n', '            if (0)\n')],
    'quit-leaves-the-callback': [('    audio_devices_close(&devices);\n    audio_output_close(s_out);', '    audio_output_close(s_out);')],
}


# The output that the player chose (--output).
OUTPUT = {
    'ignores-the-start-value': [('if (text) MultiByteToWideChar(CP_UTF8, 0, text, -1, s_wanted, 127);', '')],
    'ignores-the-choice': [('if (id) MultiByteToWideChar(CP_UTF8, 0, id, -1, s_wanted, 127);', '')],
    'keeps-the-start-value': [('    s_wanted_read = 1;\n    s_wanted[0] = 0;\n', '    s_wanted[0] = 0;\n'),
                              ('        s_wanted_read = 1;\n', '')],
    'keeps-the-last-choice': [('    s_wanted[0] = 0;\n', '    if (!id || *id) s_wanted[0] = 0;\n'),
                              ('if (id) MultiByteToWideChar(', 'if (id && *id) MultiByteToWideChar(')],
    'choice-without-a-wake': [('    if (s_notify_wake) SetEvent(s_notify_wake);\n', '')],
    'waits-for-an-unplugged-one': [(' || state != DEVICE_STATE_ACTIVE)', ')')],
    'no-news-of-the-chosen-one': [('return chosen ? device_news() : S_OK;', 'return S_OK;')],
    'news-of-the-others': [('return chosen ? device_news() : S_OK;', 'return device_news();')],
    'nothing-behind-the-chosen-one': [('            if (!device) {\n', '            if (!device && wanted[0]) hr = E_FAIL;\n            else if (!device) {\n')],
    'lists-nameless-ones': [(' && name.vt == VT_LPWSTR &&', ' &&'),
                            ('name.pwszVal, -1, list[n].name', 'name.vt == VT_LPWSTR ? name.pwszVal : L"", -1, list[n].name')],
    'lists-too-many': [('i < count && n < max', 'i < count')],
    'keeps-the-properties': [('        if (store) store->lpVtbl->Release(store);\n', '')],
}

# Each copy ignores one failure when opening B. A must stay open and B must close.
STREAM_FAULTS = {
    'CreateEventW': [('if (!out->event) {', 'if (0) {')],
    'SetEventHandle': [('hr = out->client->lpVtbl->SetEventHandle(', '(void)out->client->lpVtbl->SetEventHandle(')],
    'GetBufferSize': [('hr = out->client->lpVtbl->GetBufferSize(', '(void)out->client->lpVtbl->GetBufferSize(')],
    'short-buffer': [('if (SUCCEEDED(hr) && out->frames < CELL_AUDIO_BLOCK_SAMPLES) hr = E_FAIL;', '')],
    'Start': [('hr = out->client->lpVtbl->Start(', '(void)out->client->lpVtbl->Start(')],
}

REGISTER = 'RegisterEndpointNotificationCallback'
MUTE_FAULTS = ('VolumeService', 'SetMute')
IGNORE_MUTE = [('        if (FAILED(hr)) {\n            audio_output_release(out);\n            return hr;\n        }\n'
                '    }\n\n    s_device_step = "GetService";', '    }\n\n    s_device_step = "GetService";')]
# Fault, minimum injections before failure, exact assertion, edits to the test copy.
FAULTS = {
    **{name: (name, 1, '!b->streams', changes) for name, changes in STREAM_FAULTS.items()},
    **{name: (name, 1, '!g_mute || s->muted', IGNORE_MUTE) for name in MUTE_FAULTS},
    REGISTER: (REGISTER, 1, '!g_enumerators', [
        ('*registration = (*devices)->lpVtbl->RegisterEndpointNotificationCallback(',
         '(void)(*devices)->lpVtbl->RegisterEndpointNotificationCallback(')]),
    'skips-default-on-retry': (REGISTER, 2, 'b->opened == 1', [
        ('audio_devices_open(&devices, &registration);',
         'audio_devices_open(&devices, &registration);\n        if (current && FAILED(registration)) hr = registration;')]),
    'writes-silence': (REGISTER, 1, 's->buffer[i] == tag', [
        ('memcpy(buf, stereo_samples, num_samples * 2 * sizeof(float));',
         'memset(buf, 0, num_samples * 2 * sizeof(float));')]),
    'pauses-at-handoff': (REGISTER, 2, 'now - last < 200', [
        ('InterlockedExchangePointer(&s_out_done, old);', 'Sleep(300); InterlockedExchangePointer(&s_out_done, old);')]),
}


# Operation, expected rejection and the defect to plant after the good run.
# For cold start the original story already plants a missing retry.
UNINIT = '#if AUDIO_BACKEND_WASAPI\n    if (SUCCEEDED(com)) CoUninitialize();'
JOIN = [('if (wait != WAIT_OBJECT_0) {', 'if (0) {')]
QUIT_ERROR = 'cellAudioQuit() == CELL_AUDIO_ERROR_AUDIOSYSTEM'
KEEP_CALLBACK = [('    audio_notify_wake(NULL);', '')]
NO_POLL = [('        wait = 1000;', '        wait = SUCCEEDED(hr) ? INFINITE : 1000;')]
NO_RETRY = [('if (s_out->failed || !s_mix_thread_running) break;', 'break;')]
NO_RECOVERY = 'a->blocks > before + 20'
MISSED_CHANGE = 'b->blocks > 20 && !a->streams'
FIRST_PLAYED = 'b->first_played == (next + released) % 8192'
CARRY = 'if (!switched && s_mix_thread_running && audio_take_ready())'
RETRY_LIMIT = '!retry || now >= retry_at'
NO_LIMIT = [('retry_at = retry ? GetTickCount64() + 1000 : 0;', 'retry_at = 0;')]
INJECTIONS = {'BufferFull': 12, 'BufferBusy': 12, 'AlreadyCOM': 2, 'RepeatPadding': 3, 'RepeatFull': 3,
              'RetryStart': 3, 'RetryQuit': 2}
GUARDS = {
    '--startup': {
        'ColdStart': None,
        'MixerThread': ('cellAudioInit() == CELL_AUDIO_ERROR_AUDIOSYSTEM', [
            ('mutex_destroy(&s_audio_mutex);\n        return CELL_AUDIO_ERROR_AUDIOSYSTEM;', 'return CELL_OK;')]),
        'DeviceThread': ('!g_handles', [('        CloseHandle(s_device_wake);', '')]),
        'DeviceWake': ('!g_workers', [('if (!s_device_wake) return -1;', '')]),
        'MixerCOM': ('g_com', [(UNINIT, UNINIT.replace('if (SUCCEEDED(com)) ', ''))]),
        'DeviceCOM': ('g_com && !g_mixer', [('if (FAILED(com)) {', 'if (0) {')]),
        'AlreadyCOM': ('!g_com', [(UNINIT, UNINIT.replace('SUCCEEDED(com)', 'com == S_OK'))]),
        'DeviceWait': ('!a->opened && !g_client', [('polling = 1;', 'polling = 0;')]),
        'Polling': ('!s->initialized', [
            ('        out->client->lpVtbl->Release(out->client);\n        out->client = NULL;', ''),
            ('hr = device->lpVtbl->Activate(device, &IID_IAudioClient, CLSCTX_ALL,\n'
             '                                      NULL, (void**)&out->client);', 'hr = S_OK;')]),
    },
    '--write': {
        'GetCurrentPadding': ('!s->invalid', [('        audio_output_lost(hr);\n        return -1;', '        return -1;')]),
        'GetBuffer': ('!s->invalid', [('hr != AUDCLNT_E_BUFFER_TOO_LARGE && hr != AUDCLNT_E_BUFFER_ERROR', '0')]),
        'ReleaseBuffer': ('!s->invalid', [('            audio_output_lost(hr);\n            break;', '            return;')]),
        'OutputWait': ('a->opened == (transient ? 1 : 2) && a->streams == 1', [
            ('audio_output_lost(HRESULT_FROM_WIN32(GetLastError()));', '(void)0;')]),
        'BufferFull': ('!a->gaps', NO_RETRY),
        'BufferBusy': ('!a->gaps', NO_RETRY),
        'BufferStuck': (NO_RECOVERY, [(' || attempt >= 16', '')]),
        'ProbeBuffer': ('t - g_probe_refused_at < 50', [('if (s_out->probing ||\n            (hr !=', 'if ((hr !=')]),
        'PaddingStuck': (NO_RECOVERY, [('if (GetTickCount64() >= s_out->room_deadline)', 'if (0)')]),
    },
    '--ready': {
        'ReadyBusy': ('++s->refusing <= 2', [(CARRY, 'if (0)')]),
        'ReadyGet': (FIRST_PLAYED, [(CARRY, 'if (!s_out->failed && !switched && audio_take_ready())')]),
        'ReadyRelease': (FIRST_PLAYED, [('            audio_output_lost(hr);\n            break;',
                                        '            audio_output_lost(hr);')]),
        'ReadyPadding': (FIRST_PLAYED, [('if (room < 0 && audio_take_ready()) room = audio_backend_room();', '')]),
    },
    '--repeat': {
        'RepeatPadding': ('now - previous >= 800', NO_LIMIT),
        'RepeatFull': ('now - previous >= 800', NO_LIMIT),
        'RetryStart': ('now >= retry_after', [('if (retry || SUCCEEDED(hr))', 'if (SUCCEEDED(hr))')]),
        'RetryQuit': ('cellAudioQuit() == CELL_OK', [('wait = (DWORD)(retry_at - now);', 'Sleep(3000);')]),
    },
    '--tail': {
        'Tail': ('a->played == a->tagged', [('if (!out->failed) {', 'if (0) {')]),
        'StalledTail': ('!a->streams', [('if (GetTickCount64() >= deadline) break;', '')]),
    },
    '--shutdown': {
        'MixerTimeout': (QUIT_ERROR, JOIN),
        'DeviceTimeout': (QUIT_ERROR, JOIN),
        'MixerJoin': (QUIT_ERROR, JOIN),
        'DeviceJoin': (QUIT_ERROR, JOIN),
        'CallbackQuit': (QUIT_ERROR, KEEP_CALLBACK),
        'Unregister': ('!g_signals', KEEP_CALLBACK),
        'CallbackSignal': ('notify(listener) == HRESULT_FROM_WIN32(ERROR_INVALID_HANDLE)', [
            ('if (s_notify_wake && !SetEvent(s_notify_wake)) hr = HRESULT_FROM_WIN32(GetLastError());',
             'if (s_notify_wake) SetEvent(s_notify_wake);')]),
        'MissedNotification': (MISSED_CHANGE, NO_POLL),
        'ReturnSignal': ('a->opened == 2 && a->blocks > before + 20', NO_POLL),
        'ShutdownSignal': ('cellAudioQuit() == CELL_OK', NO_POLL),
    },
}


# The same injection can expose more than one defect.
EXTRA_GUARDS = {
    'ignores-callback-loss': ('--shutdown', 'CallbackSignal', 1, MISSED_CHANGE, NO_POLL),
    'unpaced-retry': ('--write', 'BufferFull', 12, 'now_ms() - t >= 50', [('audio_retry_delay(frequency);', '(void)0;')]),
    'short-retry': ('--write', 'BufferStuck', 1, 's->refusing == 16', [('attempt >= 16', 'attempt >= 15')]),
    'returns-before-switch': ('--ready', 'ReadyRelease', 1, 'b->tagged >= 8', [
        ('if (audio_take_ready()) return;', 'if ((!s_out || !s_out->failed) && audio_take_ready()) return;'),
        ('if (!s_out_next || (s_out && s_out_done)) return 0;', 'if (!s_out_next || s_out_done) return 0;')]),
    'trusts-a-write': ('--repeat', 'RepeatFull', 2, 'g_events >= s->full_at + 25', [
        ('s_out->probing && padding < s_out->probe_frames', 's_out->probe_frames != 0')]),
    'delays-new-default': ('--repeat', 'RepeatPadding', 3, 'b->blocks > 20', [(RETRY_LIMIT, '(now >= retry_at)')]),
    'never-retries-again': ('--repeat', 'RepeatPadding', 2, 'g_rejected >= 3 && !a->streams', [
        (RETRY_LIMIT, '(!retry || !retry_at)')]),
    'uncounted-drop': ('--write', 'BufferStuck', 1,
                       'g_audio_dropped == (unsigned long long)consumed * g_rejected * CELL_AUDIO_BLOCK_SAMPLES',
                       [('g_audio_dropped += num_samples;', '')]),
    'spins-on-full': ('--write', 'PaddingStuck', 1, '++s->full_checks < 4096', [
        ('else Sleep(1);\n        return;\n    }\n    s_out->room_deadline', 'return;\n    }\n    s_out->room_deadline')]),
    'spins-on-tail': ('--tail', 'StalledTail', 1, '++g_tail_probes < 4096', [
        ('if (GetTickCount64() >= deadline) break;\n            Sleep(1);', 'if (GetTickCount64() >= deadline) break;')]),
}


def build(name, clang, env, changes=()):
    out = WORK / name
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    text = (AUDIO / 'cellAudio.c').read_text(encoding='utf-8')
    for old, new in changes:
        assert text.count(old) == 1, f'{name}: {text.count(old)} times: {old}'
        text = text.replace(old, new)
    (out / 'cellAudio.c').write_text(text, encoding='utf-8')
    exe = out / 'follow.exe'
    command = [clang, '/nologo', '/TC', '/std:c17', '/O1', '/W3', '/D_CRT_SECURE_NO_WARNINGS', '/D_WIN32_WINNT=0x0A00',
               '/I' + str(out), '/I' + str(AUDIO), '/I' + str(PS3 / 'include'), str(FIXTURE), str(SYNC),
               '/Fe' + str(exe), '/Fo' + str(out) + os.sep, '/link', 'ole32.lib', 'user32.lib', 'winmm.lib']
    run = subprocess.run(command, cwd=out, env=env, capture_output=True, text=True, errors='replace')
    if run.returncode:
        raise AssertionError(f'{name}: build failed: ' + (run.stdout + run.stderr)[-2500:])
    return exe


def play(exe, env, *args):
    run = subprocess.run([str(exe), *args], cwd=exe.parent, env=env, capture_output=True, text=True, errors='replace', timeout=120)
    log = run.stdout + run.stderr
    if run.returncode == 1 and 'FAIL line ' in run.stdout and 'PASS audio output' not in run.stdout:
        return False, log
    if run.returncode != 0 or 'PASS audio output' not in run.stdout:
        raise AssertionError(f'{exe.parent.name} {args}: unexpected exit {run.returncode}: {log[-2500:]}')
    return True, log


def require_rejection(exe, env, args, operation, count, reason):
    passed, log = play(exe, env, *args)
    lines = log.splitlines()
    first = next((i for i, line in enumerate(lines) if line.startswith('FAIL line ')), len(lines))
    marker = f'INJECT {operation}'
    injected = sum(lines[i] == marker for i in range(first))
    if passed or first == len(lines) or injected < count or lines[first].partition(': ')[2] != reason:
        raise AssertionError(f'{exe.parent.name} {args}: expected {count} injection(s) of {operation} '
                             f'before failure at {reason}: {log[-2500:]}')
    return lines[first]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--devices', action='store_true', help='also use the real output devices of this PC (silent)')
    args = parser.parse_args()
    if os.name != 'nt':
        print('SKIP audio output follow: the WASAPI output is for Windows')
        return 0
    from project import build_environment
    env = build_environment()
    for key in ('AUDIO_MUTE', 'AUDIO_OUTPUT', 'AUDIO_PEAK', 'AUDIO_WAV', 'AUDIO_RATE', 'PS3_NO_AUDIO', 'WWS_KICK'):
        env.pop(key, None)
    clang = env['MV_CLANG']
    good = build('good', clang, env)
    # Several different failures exercise the same missing guard.
    copies = {}

    def broken(name, changes):
        key = tuple(changes)
        if key not in copies:
            copies[key] = build(name, clang, env, changes)
        return copies[key]

    # The story has deadlines, and a busy PC can miss one: three tries.
    for _ in range(3):
        passed, log = play(good, env)
        if passed:
            break
        print('\n'.join(x for x in log.splitlines() if x.startswith('FAIL')))
    if not passed:
        print(log[-3000:])
        print('FAIL audio output follow')
        return 1
    print('PASS devices made of memory')
    for _ in range(3):
        passed, log = play(good, env, '--output')
        if passed:
            break
        print('\n'.join(x for x in log.splitlines() if x.startswith('FAIL')))
    if not passed:
        print(log[-3000:])
        print('FAIL chosen output')
        return 1
    print('PASS chosen output')
    for name, changes in OUTPUT.items():
        passed, log = play(broken(name, changes), env, '--output')
        if passed:
            print(f'FAIL the broken copy {name} was not noticed')
            return 1
        print(f'PASS broken copy {name}: ' + next(x for x in log.splitlines() if 'FAIL line ' in x))
    muted = dict(env, AUDIO_MUTE='1')
    for operation in (*STREAM_FAULTS, REGISTER, *MUTE_FAULTS):
        passed, log = play(good, muted if operation in MUTE_FAULTS else env, '--fault', operation)
        injections = log.splitlines().count(f'INJECT {operation}')
        if not passed or injections < (2 if operation == REGISTER else 1):
            print(log[-3000:])
            print(f'FAIL retry after {operation}')
            return 1
        print(f'PASS retry after {operation}: {injections} injection(s)')
    for option, cases in GUARDS.items():
        for operation, fault in cases.items():
            case_env = muted if operation == 'Polling' or option == '--tail' else env
            count = INJECTIONS.get(operation, 1)
            passed, log = play(good, case_env, option, operation)
            if not passed or log.splitlines().count(f'INJECT {operation}') != count:
                raise AssertionError(f'{operation}: expected {count} injection(s): {log[-2500:]}')
            if operation == 'Unregister' and 'Cannot remove output listener: 0x80004005' not in log:
                raise AssertionError(f'{operation}: missing removal error: {log[-2500:]}')
            print(f'PASS {operation}: {count} injection(s)')
            if fault:
                reason, changes = fault
                exe = broken('broken-' + operation, changes)
                line = require_rejection(exe, case_env, (option, operation), operation, count, reason)
                print(f'PASS broken copy {operation}: {line}')
    for name, (option, operation, count, reason, changes) in EXTRA_GUARDS.items():
        exe = broken(name, changes)
        case_env = muted if option == '--tail' else env
        line = require_rejection(exe, case_env, (option, operation), operation, count, reason)
        print(f'PASS broken copy {name}: {line}')
    for option in ('--no-enumerator', '--enum-failed', '--count-failed', '--no-devices'):
        reason = 'n > 0' if option == '--no-devices' else 'SUCCEEDED(status)'
        require_rejection(good, env, (option,), option, 1, reason)
        print(f'PASS refused {option}')
    for name, (operation, count, reason, changes) in FAULTS.items():
        exe = broken(name, changes)
        case_env = muted if operation in MUTE_FAULTS else env
        line = require_rejection(exe, case_env, ('--fault', operation), operation, count, reason)
        print(f'PASS broken copy {name}: {line}')
    for name, changes in BROKEN.items():
        passed, log = play(broken(name, changes), env)
        if passed:
            print(f'FAIL the broken copy {name} was not noticed')
            return 1
        line = next(x for x in log.splitlines() if 'FAIL line ' in x)
        print(f'PASS broken copy {name}: {line}')
    if args.devices:
        passed, log = play(good, env, '--devices')
        print('\n'.join(x for x in log.splitlines() if x.startswith(('device', 'FAIL')) or 'real output' in x))
        if not passed or not any(x.startswith('device ') for x in log.splitlines()):
            print('FAIL real devices')
            return 1
    print('PASS audio output follow')
    return 0


if __name__ == '__main__':
    sys.exit(main())
