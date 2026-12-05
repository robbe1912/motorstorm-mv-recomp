"""Check the end of GUEST_TIME_WARP in the frame clock (src/main.cpp).

A run with the replay stop marker (RSX_CAP_STOP, set by --menu-replay) must
end the warp on that file only. The present-count rule stays for a run without
the marker. The check reads the warp block and rejects changed forms of it.
It proves no frame time and no game behavior; a game run shows the two
[WARP] lines.
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

READ = 'const char* warp_stop = warp_on ? getenv("RSX_CAP_STOP") : NULL;'
GUARD = 'if (warp_on && ps3_time_warp_n() > 1) {'
BLOCK = [
    'if (warp_stop) {',
    'if (GetFileAttributesA(warp_stop) != INVALID_FILE_ATTRIBUTES) {',
    'fprintf(stderr, "[WARP] replay result marker; race runs at the normal rate\\n");',
    'ps3_time_warp_end();',
    '}',
    '} else if ((long long)(now - turbo_second_end) >= 0) {',
]


def structure(text):
    """Return the violations of the warp block in the frame clock text."""
    bad = []
    if text.count(READ) != 1:
        bad.append('marker read: one read, only while the warp is on')
    at = text.rfind(GUARD)
    if at < 0:
        return bad + ['guard: the warp block of the frame clock']
    lines = [line.strip() for line in text[at:].splitlines()[1:]]
    for n, want in enumerate(BLOCK):
        if n >= len(lines) or lines[n] != want:
            bad.append(f'line {n + 1} of the warp block: {want}')
    return bad


def replace_once(text, old, new):
    assert text.count(old) == 1, old
    return text.replace(old, new)


def line(n, indent):
    return ' ' * indent + BLOCK[n] + '\n'


def mutants(text):
    head = line(0, 12)
    body = line(1, 16) + line(2, 20) + line(3, 20) + line(4, 16)
    rule = line(5, 12)
    plain = ' ' * 12 + 'if ((long long)(now - turbo_second_end) >= 0) {\n'

    def swap(new):
        return replace_once(text, head + body + rule, new)

    return {
        # The marker is ignored; the present-count rule ends the warp.
        'marker-branch-removed': swap(plain),
        # The present-count rule also runs with the marker.
        'rule-also-with-marker': swap(head + body + ' ' * 12 + '}\n' + plain),
        # The marker is read for a run without the warp.
        'marker-read-without-warp': replace_once(text, READ,
                                                 'const char* warp_stop = getenv("RSX_CAP_STOP");'),
        # The marker is seen but the warp stays on.
        'marker-without-end': swap(head + line(1, 16) + line(2, 20) + line(4, 16) + rule),
        # The warp ends while the marker is absent.
        'marker-test-inverted': swap(head + body.replace('!=', '==') + rule),
        # The present-count rule comes first; the marker is the fallback.
        'marker-branch-last': swap(plain + ' ' * 12 + '} else ' + BLOCK[0] + '\n' + body),
    }


def main():
    text = (ROOT / 'src/main.cpp').read_text(encoding='utf-8')
    bad = structure(text)
    for name, changed in mutants(text).items():
        found = structure(changed)
        print(f'REJECT {name}: {found[0] if found else "NOT REJECTED"}')
        bad += [] if found else [f'mutant {name} is not rejected']
    for line in bad:
        print('FAIL', line)
    if not bad:
        print(f'PASS warp stop: production block, {len(mutants(text))} mutants rejected')
    raise SystemExit(1 if bad else 0)


if __name__ == '__main__':
    main()
