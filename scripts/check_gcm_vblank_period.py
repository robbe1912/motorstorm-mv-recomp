"""Source check for the emulated vblank period (GCM_VBLANK_PERIOD_NS).

No compiler and no game input: this reads the vendored libs/video/cellGcmSys.c
and asserts the shape of the read-once override of the vblank period, the
minimum interval the frame clock keeps between flip completions taken for
present (GCM_FLIP_AT_TAKE). The contract is:

1. the default is the constant every run had before, 16683333 ns (59.94 Hz);
2. the accepted window is 8000000 ns to 100000000 ns, inclusive on both ends,
   so a typo cannot park a completion for minutes or spin it at kilohertz;
3. the variable is read one time (getenv + strtoull) and cached, so a take does
   not walk the environment block;
4. a value with a tail (33ms, 0x2000000, 33366667 ns) is not accepted: the
   parse must consume the whole string;
5. no use of the period goes through a bare macro any more: the one call site
   of gcm_flip_complete_taken passes the accessor;
6. an accepted override prints one line at the first use.

Six mutants of the source must be rejected: wrong default, missing lower
bound, macro still used, missing log line, getenv read at every call, and a
value with a trailing tail accepted. Same rules and same mutants as
tools/test_gcm_vblank_period.py of the fork.

Measured result: none. This check reads text; it makes no frame-rate claim."""
import datetime
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / 'vendor/ps3recomp/libs/video/cellGcmSys.c'

DEFAULT_NS = 16683333
MIN_NS = 8000000
MAX_NS = 100000000
LOG_LINE = 'fprintf(stderr, "[gcm] vblank period %llu ns (GCM_VBLANK_PERIOD_NS)%c"'

TOKEN = re.compile(r'\bGCM_VBLANK_PERIOD_NS\b')


def check_number(source, name, want, bad):
    """Assert one #define <name> <value>ull line and read its value back."""
    m = re.search(r'^#define %s (\d+)ull' % name, source, re.M)
    if not m:
        bad.append('missing #define ' + name)
        return
    if int(m.group(1)) != want:
        bad.append('%s is %s, want %d' % (name, m.group(1), want))


def check_source(source):
    """Every rule of the contract; returns the list of violations."""
    bad = []
    check_number(source, 'GCM_VBLANK_PERIOD_DEFAULT_NS', DEFAULT_NS, bad)
    check_number(source, 'GCM_VBLANK_PERIOD_MIN_NS', MIN_NS, bad)
    check_number(source, 'GCM_VBLANK_PERIOD_MAX_NS', MAX_NS, bad)

    # The accessor reads the variable one time and caches the answer.
    fn = re.search(r'static u64 gcm_vblank_period_ns\(void\)\n\{(.*?)\n\}', source, re.S)
    if not fn:
        bad.append('missing static u64 gcm_vblank_period_ns(void)')
    else:
        body = fn.group(1)
        if 'getenv("GCM_VBLANK_PERIOD_NS")' not in body:
            bad.append('accessor does not read GCM_VBLANK_PERIOD_NS')
        if 'strtoull(' not in body:
            bad.append('accessor does not parse with strtoull')
        if not re.search(r'if \(!s_vblank_period_ns\)', body):
            bad.append('accessor reads the environment on every call')
        if 'GCM_VBLANK_PERIOD_MIN_NS' not in body or 'GCM_VBLANK_PERIOD_MAX_NS' not in body:
            bad.append('accessor does not test both bounds')
        elif not re.search(r'v >= GCM_VBLANK_PERIOD_MIN_NS && v <= GCM_VBLANK_PERIOD_MAX_NS', body):
            bad.append('bounds are not inclusive on both ends')
        if "*end == '\\0'" not in body:
            bad.append('accessor accepts a value with a trailing tail')
        if LOG_LINE not in source:
            bad.append('no log line at the first accepted override')

    # No period use through a bare macro: the token may appear only inside a
    # string literal or a comment line, never as a C identifier.
    for line in source.splitlines():
        if not TOKEN.search(line):
            continue
        code = re.sub(r'"[^"]*"', '""', line)
        if TOKEN.search(code) and not re.match(r'\s*(/\*|\*|//|#define GCM_VBLANK_PERIOD_)', line):
            bad.append('bare GCM_VBLANK_PERIOD_NS used as an identifier: ' + line.strip())

    # The one call site of the take passes the accessor.
    if source.count('gcm_flip_complete_taken(gcm_vblank_period_ns());') != 1:
        bad.append('the take does not pass gcm_vblank_period_ns()')
    return bad


MUTANTS = {  # name: (original, replacement)
    'wrong-default': ('#define GCM_VBLANK_PERIOD_DEFAULT_NS 16683333ull',
                      '#define GCM_VBLANK_PERIOD_DEFAULT_NS 16666667ull'),
    'missing-lower-bound': ('v >= GCM_VBLANK_PERIOD_MIN_NS && v <= GCM_VBLANK_PERIOD_MAX_NS',
                            'v <= GCM_VBLANK_PERIOD_MAX_NS'),
    'macro-still-used': ('gcm_flip_complete_taken(gcm_vblank_period_ns());',
                         'gcm_flip_complete_taken(GCM_VBLANK_PERIOD_NS);'),
    'missing-log-line': ('                fprintf(stderr, "[gcm] vblank period %llu ns (GCM_VBLANK_PERIOD_NS)%c",\n'
                         '                        (unsigned long long)v, 10);\n', ''),
    'getenv-every-call': ('    if (!s_vblank_period_ns) {\n', '    {\n'),
    'accepts-trailing-tail': ("            if (end != e && *end == '\\0' &&\n",
                              '            if (1 &&\n'),
}


def main():
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ')
    out = ROOT / 'temp/checks' / ('gcm-vblank-period-' + stamp)
    out.mkdir(parents=True)
    report: dict = dict(game_inputs=False, compiler=False)
    ok = True
    source = SOURCE.read_text(encoding='utf-8')
    bad = check_source(source)
    report['production'] = dict(violations=bad)
    for reason in bad:
        print('PRODUCTION REJECTED: ' + reason)
    ok = not bad
    print('production source: ' + ('contract holds' if ok else 'CONTRACT VIOLATED'))

    report['mutants'] = {}
    for name, (old, new) in MUTANTS.items():
        assert source.count(old) == 1, 'mutant %s: anchor found %d times' % (name, source.count(old))
        killed = check_source(source.replace(old, new))
        report['mutants'][name] = dict(killed=bool(killed), violations=killed)
        print('mutant %s: %s' % (name, ('rejected (' + killed[0] + ')') if killed else 'SURVIVED'))
        ok &= bool(killed)
    (out / 'result.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print('PASS' if ok else 'FAIL', out)
    return 0 if ok else 1


if __name__ == '__main__':
    raise SystemExit(main())
