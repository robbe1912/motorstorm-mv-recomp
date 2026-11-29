"""Compile the production RSX_DRAWS record-capacity parser and init
(rsx_record_capacity.h) against authored values.

RSX_DRAWS=<n> sets the records a batch holds before a capacity drain. The
switch is opt-in: unset keeps the caller's default and prints nothing; a
malformed or out-of-range value is reported once and keeps the default.
Header mutants must be exposed. No game input; no performance claim."""
import os
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parent.parent
VIDEO = ROOT / 'vendor/ps3recomp/libs/video'
HEADER = VIDEO / 'rsx_record_capacity.h'

# Stand-in for rsx_env_once.h, which has its own check: the fixture picks the
# value and every lookup must name the switch.
ENV_ONCE = r'''#include <stdio.h>
#include <stdlib.h>
#include <string.h>
static const char* s_env_value;
static int s_env_lookups;
static const char* rsx_env_once(const char* name)
{
    if (!name || strcmp(name, "RSX_DRAWS")) { fprintf(stderr, "wrong switch\n"); exit(9); }
    s_env_lookups++;
    return s_env_value;
}
'''

# parse <value|-> <limit>: prints "1 n" or "0 <untouched out>"
# init   <value|-> <limit> <default>: runs the init once and prints the capacity
FIXTURE = r'''#include "rsx_record_capacity.h"
int main(int argc, char** argv)
{
    if (argc < 4) return 8;
    s_env_value = strcmp(argv[2], "-") ? argv[2] : NULL;
    uint32_t limit = (uint32_t)strtoul(argv[3], NULL, 10);
    if (!strcmp(argv[1], "parse")) {
        uint32_t n = 12345u;
        int ok = rsx_record_capacity_parse(s_env_value, limit, &n);
        printf("%d %u\n", ok, n);
        return 0;
    }
    if (argc == 5 && !strcmp(argv[1], "init")) {
        rsx_record_capacity_init((uint32_t)strtoul(argv[4], NULL, 10), limit);
        printf("cap=%u lookups=%d\n", s_record_capacity, s_env_lookups);
        return 0;
    }
    return 8;
}
'''

# value, ceiling, parsed capacity: a decimal power of two, 16 up to the caller's ceiling.
ACCEPTED = (('16', 8192, 16), ('32', 8192, 32), ('2048', 8192, 2048), ('4096', 8192, 4096),
            ('8192', 8192, 8192), ('04096', 8192, 4096), ('2048', 2048, 2048), ('16384', 16384, 16384),
            ('32768', 32768, 32768))
# value, ceiling. 4294971392 is 2^32 + 4096: a 32-bit wrap would make it valid.
REJECTED = (('-', 8192), ('', 8192), ('0', 8192), ('00', 8192), ('8', 8192), ('15', 8192), ('3000', 8192),
            ('4095', 8192), ('4096x', 8192), (' 4096', 8192), ('4096 ', 8192), ('-4096', 8192), ('+4096', 8192),
            ('0x1000', 8192), ('4096.0', 8192),
            ('16384', 8192), ('81920', 8192), ('99999999999', 8192),   # above the ceiling
            ('4294971392', 8192),
            ('65536', 32768))                                             # above a lower ceiling

# old, new: each must occur exactly once in the header
MUTANTS = {
    'no-ceiling': (' || n > limit', ''),
    'no-power-of-two': (' || (n & (n - 1u))', ''),
    'no-floor': ('n < RSX_RECORD_CAPACITY_MIN || ', ''),
    'digit-string-wraps': (' && n <= limit', ''),
    'init-keeps-no-default': ('    s_record_capacity = default_capacity;\n', ''),
    'init-ignores-value': ('        s_record_capacity = n;\n', ''),
    'init-silent': ('        fprintf(stderr, "[D3D12] RSX_DRAWS=%u: %u records per batch before a capacity drain\\n",\n'
                    '                (unsigned)n, (unsigned)n);\n', ''),
    'init-unreported': ('        fprintf(stderr, "[D3D12] RSX_DRAWS must be a power of two in %u..%u, got \'%s\'; '
                        'the capacity stays at %u\\n",\n'
                        '                RSX_RECORD_CAPACITY_MIN, (unsigned)limit, value, (unsigned)default_capacity);\n', ''),
}


def build(out, header):
    """Copy the production header next to the stand-in and compile the fixture."""
    (out / 'rsx_record_capacity.h').write_text(header, encoding='utf-8', newline='\n')
    (out / 'rsx_env_once.h').write_text(ENV_ONCE, encoding='utf-8', newline='\n')
    unit, exe = out / 'check.c', out / ('check.exe' if os.name == 'nt' else 'check')
    unit.write_text(FIXTURE, encoding='utf-8', newline='\n')
    if os.name == 'nt':
        from project import build_environment
        command = [build_environment()['MV_CLANG'], '/nologo', '/std:c11', str(unit),
                   '/Fe' + str(exe), '/Fo' + str(out / 'check.obj')]
    else:
        command = [os.environ.get('CC', 'cc'), '-std=c11', '-Wall', '-Wextra', '-Werror', str(unit), '-o', str(exe)]
    r = subprocess.run(command, cwd=out, capture_output=True, text=True, timeout=120)
    if r.returncode:
        raise RuntimeError('fixture build failed: ' + (r.stdout + r.stderr)[-1500:])
    return exe


def failures(exe):
    """Observed results that differ from the specified RSX_DRAWS behavior."""
    bad = []

    def run(*args):
        r = subprocess.run([str(exe), *args], capture_output=True, text=True, timeout=10)
        return r.returncode, r.stdout.strip(), r.stderr

    def parse(value, limit, ok, n):
        code, out, err = run('parse', value, str(limit))
        if code or out != f'{ok} {n}' or err:
            bad.append(f'parse {value!r} limit {limit}: exit {code}, {out!r}, {err!r}')

    def init(value, cap, lines, reported):
        code, out, err = run('init', value, '8192', '2048')
        if code or out != f'cap={cap} lookups=1' or err.count('\n') != lines or not reported(err):
            bad.append(f'init {value!r}: exit {code}, {out!r}, {err!r}')

    for value, limit, n in ACCEPTED:
        parse(value, limit, 1, n)
    for value, limit in REJECTED:
        parse(value, limit, 0, 12345)          # malformed or out of range: *out unchanged
    init('-', 2048, 0, lambda err: err == '')   # unset: the default, nothing printed
    for value in ('8192', '4096', '16'):
        init(value, int(value), 1, lambda err, v=value: err ==
             f'[D3D12] RSX_DRAWS={v}: {v} records per batch before a capacity drain\n')
    for value in ('', '0', '15', '3000', '16384', '99999999999', '4096x'):
        init(value, 2048, 1, lambda err: err.count('RSX_DRAWS must be') == 1 and 'the capacity stays at 2048' in err)
    return bad


def main():
    header = HEADER.read_text(encoding='utf-8')
    with tempfile.TemporaryDirectory(prefix='rsx-record-capacity-') as directory:
        out = Path(directory)
        bad = failures(build(out, header))
        if bad:
            raise RuntimeError('production header: ' + '; '.join(bad))
        cases = len(ACCEPTED) + len(REJECTED) + 11
        for name, (old, new) in MUTANTS.items():
            assert header.count(old) == 1, name
            bad = failures(build(out, header.replace(old, new)))
            if not bad:
                raise RuntimeError(name + ' mutant was not exposed')
            print(f'mutant {name}: exposed by {bad[0].split(":")[0]}')
    print(f'PASS: RSX_DRAWS parse accepts {len(ACCEPTED)} powers of two up to the caller ceiling and rejects '
          f'{len(REJECTED)} other values; init keeps the default when unset or rejected, prints nothing when unset, '
          f'and sets the capacity otherwise ({cases} cases); {len(MUTANTS)} header mutants exposed')


if __name__ == '__main__':
    main()
