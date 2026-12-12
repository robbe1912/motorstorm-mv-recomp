"""Generate the launcher switch reference page from the source scan.

Flags: every long option of add_argument under scripts/. Environment switches:
every getenv("NAME") under src/ and vendor/ps3recomp/. One row per name, with
the first read site, the help text of the flag, and the first page under docs/
that names the switch. The scan reads source text only; it never opens a
private input and never prints a key.

Default mode writes docs/reference/SWITCHES.md. --check compares the page with
the scan, prints the first 20 different lines, and exits 1 on any difference.
Source-audit CI runs --check, so a changed switch requires a regenerated page.

Run: python scripts/list_switches.py [--check]
"""
import argparse
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / 'docs' / 'reference' / 'SWITCHES.md'
FLAG_ROOTS = ('scripts',)
ENV_ROOTS = ('src', 'vendor/ps3recomp')
DOC_ROOTS = ('docs',)

FLAG_RE = re.compile(r"""add_argument\(\s*['"](--[a-z0-9-]+)""")
ENV_RE = re.compile(r'getenv\(\s*"([A-Z][A-Z0-9_]+)"')
HELP_RE = re.compile(r'(?:^|[\s,(])help\s*=\s*')
QUOTES = ('"""', "'''", '"', "'")
PREFIXES = 'rRbBuUfF'
MAX_HELP = 240


def text_files(roots):
    """Every readable text file below the scan roots, in repository path order."""
    for root in roots:
        base = ROOT / root
        for path in sorted(base.rglob('*'), key=lambda p: p.relative_to(ROOT).as_posix()):
            if not path.is_file():
                continue
            try:
                data = path.read_text(encoding='utf-8')
            except (UnicodeDecodeError, OSError):
                continue
            yield path.relative_to(ROOT).as_posix(), data


def line_of(text, start):
    """The one-based line number of a character offset."""
    return text.count('\n', 0, start) + 1


def string_end(text, i):
    """The offset just past the string literal at i, or -1 when none starts there."""
    j = i
    while j < len(text) and text[j] in PREFIXES:
        j += 1
    for quote in QUOTES:
        if text.startswith(quote, j):
            k = j + len(quote)
            while k < len(text):
                if text[k] == '\\':
                    k += 2
                    continue
                if text.startswith(quote, k):
                    return k + len(quote)
                k += 1
            return len(text)
    return -1


def call_text(text, start):
    """The source text of the add_argument call that opens at an offset."""
    depth = 0
    i = start
    while i < len(text):
        ch = text[i]
        if ch == '#':
            end = text.find('\n', i)
            return text[start:(len(text) if end < 0 else end)]
        end = string_end(text, i)
        if end > 0:
            i = end
            continue
        if ch == '(':
            depth += 1
        elif ch == ')':
            depth -= 1
            if depth == 0:
                return text[start:i + 1]
        i += 1
    return text[start:]


def help_text(segment):
    """The help= text of an add_argument call, or an empty string."""
    match = HELP_RE.search(segment)
    if not match:
        return ''
    i = match.end()
    parts = []
    while i < len(segment):
        if segment[i] in ' \t\r\n(':
            i += 1
            continue
        end = string_end(segment, i)
        if end < 0:
            break
        parts.append(literal_body(segment[i:end]))
        i = end
    joined = ' '.join(' '.join(part.split()) for part in parts)
    if len(joined) > MAX_HELP:
        joined = joined[:MAX_HELP - 3] + '...'
    return joined


def literal_body(literal):
    """The text inside one string literal, with escape sequences unwrapped."""
    body = literal.lstrip(PREFIXES)
    prefixes = literal[:len(literal) - len(body)].lower()
    for quote in QUOTES:
        if body.startswith(quote) and body.endswith(quote) and len(body) >= 2 * len(quote):
            body = body[len(quote):-len(quote)]
            break
    else:
        return body
    if 'b' in prefixes or 'r' in prefixes:
        return body
    out = []
    i = 0
    while i < len(body):
        if body[i] == '\\' and i + 1 < len(body):
            nxt = body[i + 1]
            out.append({'n': ' ', 't': ' ', 'r': '', '"': '"', "'": "'", '\\': '\\'}.get(nxt, nxt))
            i += 2
            continue
        out.append(body[i])
        i += 1
    return ''.join(out)


def scan_names(roots, pattern, kind, with_help):
    """One row per name at its first read site: name, kind, path:line, help, page."""
    rows = {}
    for rel, text in text_files(roots):
        for match in pattern.finditer(text):
            name = match.group(1)
            if name in rows:
                continue
            rows[name] = [name, kind, f'{rel}:{line_of(text, match.start())}',
                          help_text(call_text(text, match.start())) if with_help else '', '']
    return rows


def doc_blob():
    """Every documentation page except this generated one, and where each page starts."""
    pages = []
    offsets = []
    position = 0
    skip = PAGE.relative_to(ROOT).as_posix()
    for rel, text in text_files(DOC_ROOTS):
        if rel == skip or not rel.endswith('.md'):
            continue
        offsets.append((position, rel))
        pages.append(text + '\0')
        position += len(text) + 1
    return ''.join(pages), offsets


def attach_docs(rows, blob, offsets):
    """Record the first page that names each switch; a NUL separator blocks cross-page hits."""
    for name, row in rows.items():
        index = blob.find(name)
        if index < 0:
            continue
        for start, rel in offsets:
            if start > index:
                break
            row[4] = rel


def cell(text):
    """Markdown cell text: a pipe cannot break the table."""
    return text.replace('|', '\\|')


def code_span(text):
    """Markdown code span; double delimiters keep a help text that has a backtick."""
    text = cell(text)
    pad = ' ' if '`' in text else ''
    fence = '``' if '`' in text else '`'
    return f'{fence}{pad}{text}{pad}{fence}'


def row_line(row):
    """One table row. Help text goes in a code span so a source `<` or `*` stays text."""
    cells = [code_span(row[0]), row[1], cell(row[2]),
             code_span(row[3]) if row[3] else '',
             code_span(row[4]) if row[4] else '']
    return '| ' + ' | '.join(cells) + ' |'


def render(flag_rows, env_rows):
    flags = sorted(flag_rows.values())
    env = sorted(env_rows.values())
    documented = sum(1 for row in flags + env if row[4])
    header = ['| Name | Kind | First read | Help | Documented in |',
              '|---|---|---|---|---|']
    lines = [
        '# Launcher flags and environment switches',
        '',
        'Generated page. Do not edit it by hand.',
        'Regenerate the page from the repository root: `python scripts/list_switches.py`.',
        'The scan reads source text under `scripts/`, `src/` and `vendor/ps3recomp/` only.',
        'Each row names one switch, the first source line that reads it, and the first',
        ' page under `docs/` that names it. An empty cell means: no help text, or no page.',
        'Source-audit CI runs `python scripts/list_switches.py --check`.',
        'A switch change fails that check until this page is regenerated.',
        '',
        'Scan result: {} launcher flags and {} environment switches.'.format(len(flags), len(env)),
        '{} rows name a documentation page. {} rows name none.'.format(
            documented, len(flags) + len(env) - documented),
        '',
        '## Launcher flags',
        '',
        'Long `argparse` options under `scripts/`. Several scripts can define one name.',
        'A row shows the first definition in repository path order and its `help=` text.',
        '',
        *header,
    ]
    lines += [row_line(row) for row in flags]
    lines += ['', '## Environment switches', '',
              'Names read with `getenv` in `src/` and `vendor/ps3recomp/`.',
              'A row shows the first read in repository path order. The Help column stays',
              'empty: a switch read with `getenv` has no help text in the source.',
              '`docs/OPERATIONS.md` explains the effect of each documented name.',
              '',
              *header]
    lines += [row_line(row) for row in env]
    lines.append('')
    return '\n'.join(lines), len(flags), len(env), documented


def scan():
    flags = scan_names(FLAG_ROOTS, FLAG_RE, 'flag', True)
    env = scan_names(ENV_ROOTS, ENV_RE, 'env', False)
    blob, offsets = doc_blob()
    attach_docs(flags, blob, offsets)
    attach_docs(env, blob, offsets)
    return render(flags, env)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true',
                        help='compare docs/reference/SWITCHES.md with the scan and exit 1 on a difference')
    args = parser.parse_args()
    text, flags, env, documented = scan()
    print(f'{flags} flags; {env} environment switches; {documented} rows with a documentation page')
    if not args.check:
        PAGE.parent.mkdir(parents=True, exist_ok=True)
        PAGE.write_bytes(text.encode('utf-8'))
        print(f'wrote {PAGE.relative_to(ROOT).as_posix()}')
        return
    if not PAGE.is_file():
        print(f'missing page: {PAGE.relative_to(ROOT).as_posix()}')
        raise SystemExit(1)
    page = PAGE.read_bytes().decode('utf-8').replace('\r\n', '\n').splitlines()
    wanted = text.splitlines()
    diffs = []
    for index in range(max(len(page), len(wanted))):
        current = page[index] if index < len(page) else '<missing line>'
        expect = wanted[index] if index < len(wanted) else '<missing line>'
        if current != expect:
            diffs.append(f'{index + 1}: page: {current}\n   scan: {expect}')
            if len(diffs) == 20:
                break
    if diffs:
        print('\n'.join(diffs))
        print('the page differs from the scan; run: python scripts/list_switches.py')
        raise SystemExit(1)
    print('PASS: docs/reference/SWITCHES.md matches the scan')


if __name__ == '__main__':
    main()
