"""Checks the build-time binding of the native kernel of the PVS job through the real lifted entry
of SPU image 210 (jobmod_056ac0eea1a6_e12270).

scripts/native_game_binding.py renames the lifted function jobmod_056ac0eea1a6_e12270_spu_func_00004030
to game_original_pvs_4030. The lifted name becomes a wrapper of motorstorm_pvs_entry_00004030.
This check applies the same script, with the contract of the visibility batch and the contract of
the kernel entry, to the generated unit on a private tree. It compiles the unit with the SPU
runtime, the adapter, the kernel and the visibility batch (the engines of temp/pvskernel/k5_build.py).

It replays the complete dumped jobs (temp/jobdump/pvs-race) from the entry of the job to its
return address. The replay engine compares every job with its dump: exit points, DMA records,
PUT bytes, guest memory and the local store. The dump holds the commands of the lifted path.
It runs five passes:
  native          the kernel runs. Kernel runs must be more than 0. The kernel must return from
                  the job main and must go on natively after lifted code. Every job must equal
                  its dump.
  control         the kernel runs, and a test hook stops it at 0x4208. That is after a lifted leaf
                  that sends a DMA GET with channel writes. The kernel must hand the code to the
                  lifted drain at the stop address. Every job must equal its dump.
  restart mutant  the control on an adapter mutant. The mutant puts the local store of the entry
                  back and runs the lifted entry again after the stop. Every stopped job must
                  differ from its dump. The check must reject the mutant.
  shadow          the kernel runs on a private copy of the context, the lifted code on the live
                  context. The kernel copy stops before the first lifted code. Every job must
                  equal its dump.
  shadow control  mode shadow, and the test hook stops the kernel copy at 0x4098.

The check needs local inputs: config/local.json (key elf), the generated lifted unit, the runtime
objects of temp/pvs/p2_build and the dumped jobs. Windows with clang-cl only.

The first part needs no local input. It audits the identity windows of the PVS_JOB contract of
scripts/native_game_binding.py and the MS_NATIVE_PVS_STOP_LOG switch of
src/motorstorm/pvs_kernel_adapter.cpp. The stop-log audit reads the adapter as C++ tokens, so a
literal, a comment, a local rename or a line break cannot hide a defect or cause a false failure. It
rejects each mutant of the adapter and accepts each harmless edit. --self-test runs that part only.

Usage: python scripts/check_pvs_kernel_binding.py [--jobs N] [--chunk N] [--parallel N] [--build] [--self-test]
"""
import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
sys.path.insert(0, str(ROOT / 'temp/pvskernel'))
import native_game_binding as binding  # noqa: E402

BINDING = ROOT / 'scripts/native_game_binding.py'
ADAPTER = ROOT / 'src/motorstorm/pvs_kernel_adapter.cpp'
# The staged image of SPU image 210 in the local store.
IMAGE_BASE, IMAGE_END = 0x4000, 0x16660
# The mutable 16-byte slot of the module, and the two words the job writes while it runs: the
# arg-block pointer and the status flag. A window over one of them breaks the code identity from
# the second job on. The adapter then refuses every later job and the kernel never runs.
SLOT_BASE, SLOT_END = 0x16580, 0x16590
RUNTIME_DATA = (('arg-block pointer', 0x16640), ('status flag', 0x16650))
# The windows line of the contract. The block of PVS_JOB holds it once.
PVS_WINDOWS_LINE = '    windows=((0xf76f80, 0x4000, 0x12580), (0xf89510, 0x16590, 0xb0)))\n'
PVS_WINDOW_MUTANTS = {
    'window-runtime-data': '    windows=((0xf76f80, 0x4000, 0x12660),))\n',
    'window-mutable-slot': '    windows=((0xf76f80, 0x4000, 0x12590),))\n',
}
WINDOW = re.compile(r'\(\s*(0x[0-9a-f]+)\s*,\s*(0x[0-9a-f]+)\s*,\s*(0x[0-9a-f]+)\s*\)')
STOP_LOG_ASSERTIONS = (
    'stop-log-env',
    'stop-log-exact-1',
    'stop-log-reach',
    'note-stop-guard',
    'print-stop-sites-guard',
    'stop-table-capacity',
    'stop-table-record',
    'stop-table-overflow',
    'stop-site-print',
    'stop-site-order',
)
# Mutants of src/motorstorm/pvs_kernel_adapter.cpp: (assertion name, current anchor, mutant text).
PVS_STOP_LOG_MUTANTS = {
    'stop-log-wrong-env': (
        'stop-log-env',
        'const char* text = std::getenv("MS_NATIVE_PVS_STOP_LOG");',
        'const char* text = std::getenv("MS_NATIVE_PVS_LOG");',
    ),
    'stop-log-default-on': (
        'stop-log-exact-1',
        'return text && !std::strcmp(text, "1") ? 1u : 0u;',
        'return !text || !std::strcmp(text, "1") ? 1u : 0u;',
    ),
    'stop-log-any-nonempty': (
        'stop-log-exact-1',
        'return text && !std::strcmp(text, "1") ? 1u : 0u;',
        'return text && *text ? 1u : 0u;',
    ),
    'note-stop-unguarded': (
        'note-stop-guard',
        'if (stop_log()) note_stop(*ctx, state);',
        'note_stop(*ctx, state);',
    ),
    'note-stop-outside-stop': (
        'note-stop-guard',
        '        if (stop_log()) note_stop(*ctx, state);\n    }\n}',
        '    }\n    if (stop_log()) note_stop(*ctx, state);\n}',
    ),
    'print-stop-sites-unguarded': (
        'print-stop-sites-guard',
        'if (stop_log()) print_stop_sites();',
        'print_stop_sites();',
    ),
    'print-stop-sites-extra-call': (
        'print-stop-sites-guard',
        '        if (stop_log()) print_stop_sites();\n    }\n}',
        '        if (stop_log()) print_stop_sites();\n    }\n    print_stop_sites();\n}',
    ),
    'stop-table-unbounded': (
        'stop-table-capacity',
        'StopSite g_stop_sites[64] = {};',
        'std::vector<StopSite> g_stop_sites;',
    ),
    'stop-table-capacity-mismatch': (
        'stop-table-capacity',
        'if (free < 64) g_stop_sites[free]',
        'if (free < 128) g_stop_sites[free]',
    ),
    'stop-overflow-dropped': (
        'stop-table-overflow',
        'else ++g_stop_other;',
        'else {}',
    ),
    'stop-summary-no-other': (
        'stop-table-overflow',
        'fprintf(stderr, "[native-pvs] stop sites=%u other=%llu\\n", n, static_cast<unsigned long long>(other));',
        'fprintf(stderr, "[native-pvs] stop sites=%u\\n", n);',
    ),
    'wrong-record-field-order': (
        'stop-table-record',
        'StopSite{state.bail_pc, state.stop_reason, events, 1}',
        'StopSite{state.stop_reason, state.bail_pc, events, 1}',
    ),
    'missing-record-update': (
        'stop-table-record',
        '++g_stop_sites[i].count;',
        '(void)0;',
    ),
    'removed-site-print': (
        'stop-site-print',
        '        fprintf(stderr, "[native-pvs] stop site=%05X reason=%s events=%03X count=%llu\\n", site.address,\n'
        '                stop_name(site.reason), site.events, static_cast<unsigned long long>(site.count));\n',
        '',
    ),
    'wrong-print-field-order': (
        'stop-site-print',
        'site.address,\n                stop_name(site.reason), site.events,',
        'site.events,\n                stop_name(site.reason), site.address,',
    ),
    'reversed-sort-comparison': (
        'stop-site-order',
        'while (b > 0 && copy[order[b - 1]].count < copy[key].count) {',
        'while (b > 0 && copy[order[b - 1]].count > copy[key].count) {',
    ),
    'early-return-disables-log': (
        'stop-log-reach',
        'uint32_t stop_log() {\n    static const uint32_t on = [] {',
        'uint32_t stop_log() {\n    return 0;\n    // Keep the original body after this return.\n'
        '    static const uint32_t on = [] {',
    ),
    'disabled-stop-collection': (
        'note-stop-guard',
        'if (stop_log()) note_stop(*ctx, state);',
        'if (false) { if (stop_log()) note_stop(*ctx, state); }',
    ),
    'disabled-stop-printing': (
        'print-stop-sites-guard',
        'if (stop_log()) print_stop_sites();',
        'if (false) { if (stop_log()) print_stop_sites(); }',
    ),
    'continued-comment-hides-note': (
        'note-stop-guard',
        'if (stop_log()) note_stop(*ctx, state);',
        '// removed call \\\n        if (stop_log()) note_stop(*ctx, state);',
    ),
}
# Harmless edits of the adapter: renames of local names, whitespace, comments and literals that
# mention a helper. Each must still pass the stop-log audit. One entry is a list of
# (current anchor, edited text) pairs. Each anchor must appear once in the source.
PVS_STOP_LOG_POSITIVE = {
    'raw-line-comment-in-literal': [(
        'const char* text = std::getenv("MS_NATIVE_PVS_STOP_LOG");',
        'const char* raw = R"tag(raw " // literal\nend)tag";\n'
        '    const char* text = std::getenv("MS_NATIVE_PVS_STOP_LOG");')],
    'raw-block-comment-in-literal': [(
        'const char* text = std::getenv("MS_NATIVE_PVS_STOP_LOG");',
        'const char* raw = R"tag(raw " /* literal */ end)tag";\n'
        '    const char* text = std::getenv("MS_NATIVE_PVS_STOP_LOG");')],
    'raw-brace-in-stop-log': [(
        'uint32_t stop_log() {\n    static const uint32_t on = [] {',
        'uint32_t stop_log() {\n    const char* unused = R"tag(raw " } )tag";\n'
        '    static const uint32_t on = [] {')],
    'rename-env-local': [(
        'const char* text = std::getenv("MS_NATIVE_PVS_STOP_LOG");\n'
        '        return text && !std::strcmp(text, "1") ? 1u : 0u;',
        'const char* env_value = std::getenv("MS_NATIVE_PVS_STOP_LOG");\n'
        '        return env_value && !std::strcmp(env_value, "1") ? 1u : 0u;')],
    'rename-free-local': [
        ('unsigned free = 64;', 'unsigned free_slot = 64;'),
        ('if (i < free) free = i;', 'if (i < free_slot) free_slot = i;'),
        ('if (free < 64) g_stop_sites[free] =', 'if (free_slot < 64) g_stop_sites[free_slot] ='),
    ],
    'comment-in-env-declaration': [(
        'const char* text = std::getenv("MS_NATIVE_PVS_STOP_LOG");',
        'const char* /* name */ text = std::getenv("MS_NATIVE_PVS_STOP_LOG");')],
    'split-note-stop-guard': [(
        'if (stop_log()) note_stop(*ctx, state);',
        'if (stop_log())\n\n            note_stop(*ctx, state);')],
    'literal-mentions-helper': [(
        'void print_stop_sites();',
        'void print_stop_sites();\n'
        '[[maybe_unused]] const char* diagnostic = "note_stop("; // keeps a } and a // inside text')],
    'blank-line-before-env-declaration': [(
        'const char* text = std::getenv("MS_NATIVE_PVS_STOP_LOG");',
        '\n        const char* text = std::getenv("MS_NATIVE_PVS_STOP_LOG");')],
    'valid-line-splice': [(
        'const char* text = std::getenv("MS_NATIVE_PVS_STOP_LOG");',
        'const char* text = std::get\\\nenv("MS_NATIVE_PVS_STOP_LOG");')],
    'valid-digraph-braces': [(
        'uint32_t stop_log() {\n'
        '    static const uint32_t on = [] {\n'
        '        const char* text = std::getenv("MS_NATIVE_PVS_STOP_LOG");\n'
        '        return text && !std::strcmp(text, "1") ? 1u : 0u;\n'
        '    }();\n'
        '    return on;\n'
        '}',
        'uint32_t stop_log() <%\n'
        '    static const uint32_t on = [] <%\n'
        '        const char* text = std::getenv("MS_NATIVE_PVS_STOP_LOG");\n'
        '        return text && !std::strcmp(text, "1") ? 1u : 0u;\n'
        '    %>();\n'
        '    return on;\n'
        '%>')],
}


def pvs_block(source):
    """The source text of the PVS_JOB contract declaration."""
    match = re.search(r'PVS_JOB = Contract\(.*?windows=\(.*?\n', source, re.S)
    assert match, 'PVS_JOB contract not found'
    return match.group(0)


def mutant_source(source, name):
    """The binding script with the identity windows of PVS_JOB replaced by one mutant."""
    block = pvs_block(source)
    assert block.count(PVS_WINDOWS_LINE) == 1, 'the windows line of PVS_JOB changed shape'
    assert source.count(block) == 1, 'the block of PVS_JOB is not unique'
    return source.replace(block, block.replace(PVS_WINDOWS_LINE, PVS_WINDOW_MUTANTS[name]))


def audit_pvs_window(source):
    """Every identity window of PVS_JOB lies inside the staged image and holds code or constant
    data only: no runtime word and no part of the mutable slot. Returns the parsed windows."""
    windows = tuple(tuple(int(value, 16) for value in group) for group in WINDOW.findall(pvs_block(source)))
    assert windows, 'PVS_JOB declares no identity window'
    for _, address, count in windows:
        span = f'0x{address:x} + 0x{count:x}'
        assert IMAGE_BASE <= address and address + count <= IMAGE_END, (
            f'{span} leaves the staged image [0x{IMAGE_BASE:x}, 0x{IMAGE_END:x})')
        for what, data in RUNTIME_DATA:
            assert not address <= data < address + count, f'{span} covers the {what} 0x{data:x}'
        assert address + count <= SLOT_BASE or address >= SLOT_END, (
            f'{span} covers the mutable slot [0x{SLOT_BASE:x}, 0x{SLOT_END:x})')
    return windows


def audit_window():
    """The contract of the tree passes the audit, and each window mutant fails it."""
    source = BINDING.read_text(encoding='utf-8')
    windows = audit_pvs_window(source)
    assert windows == binding.PVS_JOB.windows, f'parsed {windows} != contract {binding.PVS_JOB.windows}'
    for name in sorted(PVS_WINDOW_MUTANTS):
        try:
            audit_pvs_window(mutant_source(source, name))
        except AssertionError as error:
            print('PVS_WINDOW_MUTANT_REJECTED', name, str(error))
        else:
            raise AssertionError(f'mutant survived: {name}')
    return windows


# C++ line continuation: backslash, optional horizontal spaces and a line end.
LINE_SPLICE = re.compile(r'\\[ \t]*(?:\r\n|\n)')
# The opener of a C++ raw string: an optional encoding prefix, R, a delimiter of at most 16
# characters with no space, parenthesis, backslash or line end, then '('.
RAW_OPEN = re.compile(r'(?:u8|u|U|L)?R"([^ \t()\\\r\n]{0,16})\(')
DIGRAPHS = {'<%': '{', '%>': '}', '<:': '[', ':>': ']', '%:': '#', '%:%:': '##'}
CPP_LEX = re.compile(
    r'(?P<space>(?:[ \t\r\n\f\v]|\\[ \t]*(?:\r\n|\n))+)'
    r'|(?P<linecomment>//(?:\\[ \t]*(?:\r\n|\n)|[^\n])*)'
    r'|(?P<blockcomment>/\*(?:[^*]|\*(?!/))*\*/)'
    r'|(?P<raw>(?:u8|u|U|L)?R"(?P<delim>[^ \t()\\\r\n]{0,16})\(.*?\)(?P=delim)")'
    r'|(?P<literal>(?:u8|u|U|L)?(?:"(?:\\[ \t]*(?:\r\n|\n)|\\[^\r\n]|[^"\\\n])*"'
    r'|\'(?:\\[ \t]*(?:\r\n|\n)|\\[^\r\n]|[^\'\\\n])*\'))'
    r'|(?P<number>(?:\.\d|\d)(?:\\[ \t]*(?:\r\n|\n)|[eEpP][+-]|\'[0-9A-Za-z_]|[\w.])*)'
    r'|(?P<ident>(?:[^\W\d])(?:\\[ \t]*(?:\r\n|\n)|\w)*)'
    r'|(?P<punct>%:%:|<<=|>>=|\.\.\.|->\*|->|\.\*|::|\+\+|--|<<|>>|<=|>=|==|!=|&&|\|\|'
    r'|\+=|-=|\*=|/=|%=|&=|\|=|\^=|<%|%>|<:|:>|%:'
    r'|[{}()\[\];,:?.+\-*/%&|^!=<>~#])',
    re.S,
)


def skip_splice(source, pos):
    """Advance pos past any C++ line continuations."""
    while pos < len(source) and source[pos] == '\\':
        hit = LINE_SPLICE.match(source, pos)
        if not hit:
            break
        pos = hit.end()
    return pos


def lex_cpp(source):
    """Every C++ token of source as (kind, text, start, end) tuples, in order.

    Applies C++ line continuations outside raw strings, normalizes C++ digraphs to their primary
    punctuation tokens, accepts C++14 digit separators in numbers, and keeps each ordinary or raw
    literal as one token. start and end are exact character offsets in source.
    """
    out = []
    pos, n = 0, len(source)
    while pos < n:
        match = CPP_LEX.match(source, pos)
        if not match:
            if source[pos] in '"\'':
                raise AssertionError(f'unterminated literal at offset {pos}')
            raise AssertionError(f'unlexed character {source[pos]!r} at offset {pos}')
        kind, raw, end = match.lastgroup, match.group(), match.end()
        if kind in ('raw', 'delim'):
            out.append(('literal', raw, pos, end))
            pos = end
            continue
        if kind == 'linecomment':
            out.append(('comment', LINE_SPLICE.sub('', raw), pos, end))
            pos = end
            continue
        if kind == 'blockcomment':
            out.append(('comment', raw, pos, end))
            pos = end
            continue
        if kind == 'punct' and raw == '/':
            nxt = skip_splice(source, pos + 1)
            if nxt < n and source[nxt] == '*':
                j = nxt + 1
                while True:
                    j = skip_splice(source, j)
                    assert j < n, f'unterminated block comment at offset {pos}'
                    if source[j] == '*':
                        after = skip_splice(source, j + 1)
                        if after < n and source[after] == '/':
                            end = after + 1
                            out.append(('comment', source[pos:end], pos, end))
                            pos = end
                            break
                    j += 1
                continue
            if nxt > pos + 1 and nxt < n and source[nxt] == '/':
                j = nxt + 1
                while j < n:
                    j = skip_splice(source, j)
                    if j >= n or source[j] == '\n':
                        break
                    j += 1
                out.append(('comment', LINE_SPLICE.sub('', source[pos:j]), pos, j))
                pos = j
                continue
        if kind == 'ident':
            logical = LINE_SPLICE.sub('', raw)
            if logical in ('R', 'u8R', 'uR', 'UR', 'LR') and RAW_OPEN.match(source, pos):
                raise AssertionError(f'unterminated raw string at offset {pos}')
            if logical in ('u8', 'u', 'U', 'L') and end < n and source[end] in '"\'':
                raise AssertionError(f'unterminated literal at offset {pos}')
            out.append(('ident', logical, pos, end))
            pos = end
            continue
        if kind in ('literal', 'number'):
            out.append((kind, LINE_SPLICE.sub('', raw), pos, end))
            pos = end
            continue
        if kind == 'punct' and raw == '<:' and source[pos:pos + 3] == '<::' and source[pos + 3:pos + 4] not in (':', '>'):
            out.append(('punct', '<', pos, pos + 1))
            pos += 1
            continue
        if kind == 'punct':
            out.append(('punct', DIGRAPHS.get(raw, raw), pos, end))
            pos = end
            continue
        out.append((kind, raw, pos, end))
        pos = end
    return out


def cpp_tokens(source):
    """Every C++ token of source as (kind, text) pairs, in order.

    Kinds: 'space' for whitespace, 'comment' for a // or a /* */ comment, 'literal' for an ordinary
    string or char literal and for a raw string literal R"delim(...)delim" with an optional
    u8/u/U/L prefix, 'ident' for a name, 'number' for a number, 'punct' for an operator or delimiter.
    """
    return [(kind, text) for kind, text, _, _ in lex_cpp(source)]


def code_tokens_with_spans(source):
    """The code tokens of source and their (start, end) spans in source."""
    tokens, spans = [], []
    for kind, text, start, end in lex_cpp(source):
        if kind not in ('space', 'comment'):
            tokens.append(text)
            spans.append((start, end))
    return tokens, spans


def code_tokens(source):
    """The code tokens of source: whitespace and comments dropped, every literal kept as one token."""
    return code_tokens_with_spans(source)[0]


def strip_cpp_comments(source):
    """Adapter source with every C/C++ comment replaced by one space. Literal bytes stay untouched."""
    return ''.join(' ' if kind == 'comment' else source[start:end] for kind, _, start, end in lex_cpp(source))


def find_tokens(tokens, pattern, bound=None, start=0):
    """Every match of pattern in tokens[start:] as (index, bindings) pairs.

    A pattern item is a token string that must match, or ('v', name) for one token that the name
    binds. One name binds one text: a second use of the name must equal the first. The bindings let
    one check follow a local name of the source instead of hardcoding it.
    """
    hits = []
    for s in range(start, len(tokens) - len(pattern) + 1):
        env = dict(bound or {})
        ok = True
        for off, item in enumerate(pattern):
            tok = tokens[s + off]
            if isinstance(item, str):
                if item != tok:
                    ok = False
                    break
                continue
            if env.setdefault(item[1], tok) != tok:
                ok = False
                break
        if ok:
            hits.append((s, env))
    return hits


def one_token(tokens, pattern, bound=None, start=0, tag=''):
    """The single match of pattern as (index, bindings); raises when the count is not one."""
    hits = find_tokens(tokens, pattern, bound, start)
    assert len(hits) == 1, f'{tag}: expected one match of {pattern}, found {len(hits)}'
    return hits[0]


def match_brace(tokens, open_index):
    """The index just after the '}' that closes the '{' at open_index."""
    depth = 0
    for k in range(open_index, len(tokens)):
        if tokens[k] == '{':
            depth += 1
        elif tokens[k] == '}':
            depth -= 1
            if depth == 0:
                return k + 1
    raise AssertionError('unterminated { block')


def skip_parens(tokens, open_index):
    """The index just after the ')' that closes the '(' at open_index."""
    depth = 0
    for k in range(open_index, len(tokens)):
        if tokens[k] == '(':
            depth += 1
        elif tokens[k] == ')':
            depth -= 1
            if depth == 0:
                return k + 1
    raise AssertionError('unbalanced ( )')


def statement_end(tokens, start):
    """The index just after the statement that begins at start: its block, or its closing ';'.

    The header parentheses of an if, while or for come before the body, so a statement that starts
    with one of those keywords ends with its body, not with a ';'.
    """
    k = start
    if tokens[start] in ('if', 'while', 'for') and tokens[start + 1:start + 2] == ['(']:
        k = skip_parens(tokens, start + 1)
    if tokens[k] == '{':
        return match_brace(tokens, k)
    depth = 0
    for k in range(start, len(tokens)):
        tok = tokens[k]
        if tok in ('(', '[', '{'):
            depth += 1
        elif tok in (')', ']', '}'):
            depth -= 1
        elif tok == ';' and depth == 0:
            return k + 1
    raise AssertionError('unterminated statement')


DISABLED_CONDITIONS = ('false', '0', '0u', '0ul')


def disabled_hit(tokens, target):
    """True when a statement with an always-false condition (`if (false)`, `if (0)`) encloses target."""
    for k, tok in enumerate(tokens):
        if tok != 'if' or k + 4 > len(tokens):
            continue
        if tokens[k + 1] != '(' or tokens[k + 3] != ')' or tokens[k + 2] not in DISABLED_CONDITIONS:
            continue
        stmt = k + 4
        if stmt <= target < statement_end(tokens, stmt):
            return True
    return False


def block_of(tokens, header):
    """The token index range (lo, hi) inside the brace block of one unique header.

    The header is a token sequence: a function header up to its '(' or a whole if header. A
    parameter list and a const or noexcept suffix between the header and the body stay outside.
    """
    header = list(header)
    starts = [s for s in range(len(tokens) - len(header) + 1) if tokens[s:s + len(header)] == header]
    bodies = []
    for s in starts:
        k = s + len(header)
        if k < len(tokens) and tokens[k] == '(':
            depth = 0
            while k < len(tokens):
                if tokens[k] == '(':
                    depth += 1
                elif tokens[k] == ')':
                    depth -= 1
                    if depth == 0:
                        k += 1
                        break
                k += 1
            else:
                raise AssertionError(f'unbalanced parameter list: {header}')
        while k < len(tokens) and tokens[k] not in ('{', ';'):
            k += 1
        if k >= len(tokens) or tokens[k] != '{':
            continue
        bodies.append((match_brace(tokens, k), k))
    assert len(bodies) == 1, f'C++ block header not unique: {header} ({len(starts)} matches)'
    _, open_index = bodies[0]
    return open_index + 1, match_brace(tokens, open_index) - 1


def edited_source(source, edits, label):
    """The PVS adapter source with one list of (anchor, replacement) edits applied in order.

    An anchor must match once. An exact match wins. Without one, the anchor may still match the
    source with other whitespace between its words, so a mutant or a positive control does not
    depend on the indentation of the line it edits.
    """
    for old, new in edits:
        span = None
        count = source.count(old)
        if count == 1:
            span = (source.index(old), source.index(old) + len(old))
        else:
            assert count == 0, f'stop-log anchor not unique: {label}: {old[:40]}'
            flexible = re.compile(r'\s+'.join(re.escape(word) for word in old.split()))
            hits = list(flexible.finditer(source))
            assert len(hits) == 1, f'stop-log anchor not found: {label}: {old[:40]}'
            span = hits[0].span()
        source = source[:span[0]] + new + source[span[1]:]
    return source


# The documented row of the stop-site table: the label of each field in the format, then the field
# of StopSite that fills it. The order of the two is the printed contract.
STOP_SITE_FIELDS = ('address', 'reason', 'events', 'count')
STOP_ROW_LABELS = ('site=%05X', 'reason=%s', 'events=%03X', 'count=%llu')
STOP_ROW_FORMAT = '"[native-pvs] stop site=%05X reason=%s events=%03X count=%llu\\n"'
STOP_SUMMARY_FORMAT = '"[native-pvs] stop sites=%u other=%llu\\n"'
# The record of a new site: address, reason, the pending events, count 1, in the field order of
# StopSite. `events` binds the local name of the event bits in note_stop().
STOP_RECORD = ['state', '.', 'bail_pc', ',', 'state', '.', 'stop_reason', ',', ('v', 'events'), ',', '1', '}']
GUARD = ['if', '(', 'stop_log', '(', ')', ')']
CMP_OPS = ('<', '<=', '>', '>=')


# Fixtures of the shared C++ lexer: (source, code tokens). A literal keeps its bytes, so a comment
# marker, a quote or a brace inside a literal is never code.
LEXER_FIXTURES = (
    ('const char* s = R"tag(raw " // literal\nend)tag";',
     ['const', 'char', '*', 's', '=', 'R"tag(raw " // literal\nend)tag"', ';']),
    ('const char* s = R"tag(raw " /* literal */ end)tag";',
     ['const', 'char', '*', 's', '=', 'R"tag(raw " /* literal */ end)tag"', ';']),
    ('const char* s = u8R"x(a } b)x";', ['const', 'char', '*', 's', '=', 'u8R"x(a } b)x"', ';']),
    ("""const char c = '}'; char* t = "a\\"b // c";""",
     ['const', 'char', 'c', '=', "'}'", ';', 'char', '*', 't', '=', '"a\\"b // c"', ';']),
    ('if (stop_log()) /* gate */ note_stop(*ctx, state);',
     ['if', '(', 'stop_log', '(', ')', ')', 'note_stop', '(', '*', 'ctx', ',', 'state', ')', ';']),
    ('// hidden \\\nif (stop_log()) note_stop(*ctx, state);', []),
    ('const char* text = std::get\\\nenv("MS_NATIVE_PVS_STOP_LOG");',
     ['const', 'char', '*', 'text', '=', 'std', '::', 'getenv', '(', '"MS_NATIVE_PVS_STOP_LOG"', ')', ';']),
    ('"a\\\r\nb"', ['"ab"']),
    ("1'000", ["1'000"]),
    ('uint32_t f() <% return 0; %>', ['uint32_t', 'f', '(', ')', '{', 'return', '0', ';', '}']),
    ('"<% :> //"', ['"<% :> //"']),
    ('L"note_stop( } //"', ['L"note_stop( } //"']),
    ('u8R"xyz(a )x\\" } /* b)xyz"', ['u8R"xyz(a )x\\" } /* b)xyz"']),
    ('R"tag(a \\\nb)tag"', ['R"tag(a \\\nb)tag"']),
)
# Unterminated inputs that must raise AssertionError in the shared lexer.
LEXER_ERROR_FIXTURES = (
    ('/*', 'unterminated block comment'),
    ('"never closes', 'unterminated literal'),
    ('R"tag(never closes', 'unterminated raw string'),
)
# Fixtures of strip_cpp_comments: (source, stripped source). Comment bytes become one space; the
# bytes of every literal stay as they are.
LEXER_STRIP_FIXTURES = (
    ('a; // tail\nb;', 'a;  \nb;'),
    ('a; /* mid } */ b;', 'a;   b;'),
    ('const char* s = R"tag(raw " // literal\nend)tag";', 'const char* s = R"tag(raw " // literal\nend)tag";'),
    ('const char* s = R"tag(raw " /* literal */ end)tag";',
     'const char* s = R"tag(raw " /* literal */ end)tag";'),
    ('// hidden \\\nif (stop_log()) note_stop(*ctx, state);', ' '),
)
# Fixtures of block extraction: (source, body tokens). A brace inside a literal or a comment does
# not close the block.
LEXER_BLOCK_FIXTURES = (
    ('void f() { if (x) { y(); } /* } */ z(); }',
     ['if', '(', 'x', ')', '{', 'y', '(', ')', ';', '}', 'z', '(', ')', ';']),
    ('void f() { const char* s = R"tag(} )tag"; g(); }',
     ['const', 'char', '*', 's', '=', 'R"tag(} )tag"', ';', 'g', '(', ')', ';']),
    ('void f() { const char* s = "}"; g(); }',
     ['const', 'char', '*', 's', '=', '"}"', ';', 'g', '(', ')', ';']),
)


def assert_lexer():
    """The shared lexer, the comment strip and the block scan on one fixture set."""
    for source, want in LEXER_FIXTURES:
        got = code_tokens(source)
        assert got == want, f'lexer tokens {got} != {want}'
    for source, want in LEXER_ERROR_FIXTURES:
        try:
            code_tokens(source)
        except AssertionError as error:
            assert want in str(error), f'lexer error for {source!r}: {error}'
        else:
            raise AssertionError(f'lexer accepted invalid input: {source!r}')
    for source, want in LEXER_STRIP_FIXTURES:
        got = strip_cpp_comments(source)
        assert got == want, f'strip damaged {source!r}: {got!r} != {want!r}'
    for source, want in LEXER_BLOCK_FIXTURES:
        got = body_of(code_tokens(source), ['void', 'f', '('])
        assert got == want, f'block scan of {source!r}: {got} != {want}'


def body_of(tokens, header):
    """The tokens inside the brace block of one unique header."""
    lo, hi = block_of(tokens, header)
    return tokens[lo:hi]


def call_sites(tokens, name):
    """Every call of name: name followed by '(' and not the 'void name' of a declaration."""
    return [i for i, tok in enumerate(tokens)
            if tok == name and tokens[i + 1:i + 2] == ['('] and tokens[i - 1:i] != ['void']]


def split_args(tokens, lo, hi):
    """The comma-separated arguments of tokens[lo:hi] at depth one, as a list of token lists."""
    args, depth, start = [], 0, lo
    for k in range(lo, hi):
        tok = tokens[k]
        if tok in ('(', '[', '{'):
            depth += 1
        elif tok in (')', ']', '}'):
            depth -= 1
        elif tok == ',' and depth == 0:
            args.append(tokens[start:k])
            start = k + 1
    args.append(tokens[start:hi])
    return [arg for arg in args if arg]


def guarded_call(tokens, name, tag, inside=None):
    """The index of the single call of name, guarded by `if (stop_log())` and reachable.

    inside is an optional (lo, hi) range that must hold the call. Rejects a second call of name, a
    call without the guard, and a call under an always-false condition.
    """
    sites = call_sites(tokens, name)
    assert len(sites) == 1, f'{tag}: {name}() has {len(sites)} call sites, expected one'
    at = sites[0]
    direct = tokens[at - len(GUARD):at + 1] == GUARD + [name]
    blocked = tokens[at - len(GUARD) - 1:at + 1] == GUARD + ['{', name]
    assert direct or blocked, f'{tag}: {name}() does not run only when stop_log() is on'
    assert not disabled_hit(tokens, at), f'{tag}: {name}() sits under an always-false condition'
    if inside is not None:
        assert inside[0] <= at < inside[1], f'{tag}: the call of {name}() left its block'
    return at


def assert_stop_log(tokens):
    """The MS_NATIVE_PVS_STOP_LOG switch: the exact environment test, and it must be reachable."""
    body = body_of(tokens, ['uint32_t', 'stop_log', '('])
    env_get = ['const', 'char', '*', ('v', 'guard'), '=', 'std', '::', 'getenv', '(',
               '"MS_NATIVE_PVS_STOP_LOG"', ')']
    get_index, env = one_token(body, env_get, tag='stop-log-env')
    # Reachability first: no return may precede the getenv statement in the body of stop_log(), and
    # the getenv statement may not sit under an always-false condition.
    at = 0
    while at < get_index:
        if body[at] == 'return':
            raise AssertionError('stop-log-reach: stop_log() returns before it reads the environment')
        at = statement_end(body, at)
    assert not disabled_hit(body, get_index), (
        'stop-log-reach: the environment read of stop_log() sits under an always-false condition')
    # The guard is on for the exact text "1" only: strcmp of the name against the literal "1".
    one_token(body, ['return', ('v', 'guard'), '&&', '!', 'std', '::', 'strcmp', '(',
                     ('v', 'guard'), ',', '"1"', ')'], env, tag='stop-log-exact-1')
    _, cache = one_token(body, ['static', 'const', 'uint32_t', ('v', 'on'), '=', '[', ']', '{'],
                         tag='stop-log-exact-1')
    one_token(body, ['return', ('v', 'on'), ';'], cache, tag='stop-log-exact-1')
    # An edit that drops strcmp and returns the pointer as a truth value must not pass.
    assert not find_tokens(body, ['return', '!', ('v', 'guard')], env), (
        'stop-log-exact-1: stop_log() selects on when the variable is set, not only for exact "1"')
    assert not find_tokens(body, ['return', ('v', 'guard'), '&&', '*', ('v', 'guard')], env), (
        'stop-log-exact-1: stop_log() selects on for any non-empty text, not only for exact "1"')


def assert_stop_table(tokens, capacity):
    """The fixed capacity of the stop table, the record it writes, and the row and order it prints."""
    _, decl = one_token(tokens, ['StopSite', 'g_stop_sites', '[', ('v', 'cap'), ']', '=', '{', '}'],
                       tag='stop-table-capacity')
    assert decl['cap'] == str(capacity), f'stop-table-capacity: g_stop_sites declares {decl["cap"]}'
    note = body_of(tokens, ['void', 'note_stop', '('])
    prnt = body_of(tokens, ['void', 'print_stop_sites', '('])
    struct = body_of(tokens, ['struct', 'StopSite'])
    fields = [env['name'] for _, env in find_tokens(struct, [('v', 'type'), ('v', 'name'), ';'])]
    assert tuple(fields) == STOP_SITE_FIELDS, f'stop-table-record: StopSite fields {fields}'

    _, free_decl = one_token(note, ['unsigned', ('v', 'free'), '=', ('v', 'cap'), ';'], decl,
                            tag='stop-table-capacity')
    scan = ['for', '(', 'unsigned', 'i', '=', '0', ';', 'i', '<', ('v', 'cap'), ';', '++', 'i', ')']
    assert len(find_tokens(note, scan, free_decl)) == 1, (
        f'stop-table-capacity: note_stop() does not scan the {capacity} slots once')
    assert len(find_tokens(prnt, scan, decl)) == 2, (
        f'stop-table-capacity: print_stop_sites() does not copy and number the {capacity} slots')
    one_token(prnt, ['StopSite', ('v', 'copy'), '[', ('v', 'cap'), ']', ';'], decl,
              tag='stop-table-capacity')
    _, order_decl = one_token(
        prnt, ['unsigned', ('v', 'order'), '[', ('v', 'cap'), ']', ',', ('v', 'n'), '=', '0', ';'], decl,
        tag='stop-table-capacity')
    insert = ['if', '(', ('v', 'free'), '<', ('v', 'cap'), ')', 'g_stop_sites', '[',
              ('v', 'free'), ']', '=', 'StopSite', '{']
    one_token(note, insert, free_decl, tag='stop-table-capacity')

    # A repeat hit must add to the stored count.
    one_token(note, ['++', 'g_stop_sites', '[', ('v', 'i'), ']', '.', 'count', ';'], tag='stop-table-record')

    # The record of a new site: address, reason, events, count 1, in the field order of StopSite.
    _, events = one_token(note, ['const', 'uint32_t', ('v', 'events'), '=', 'ctx', '.', 'event_status',
                                 '&', 'ctx', '.', 'event_mask', ';'], tag='stop-table-record')
    one_token(note, insert + STOP_RECORD, {**decl, **free_decl, **events}, tag='stop-table-record')
    one_token(note, ['else', '++', 'g_stop_other', ';'], tag='stop-table-overflow')
    one_token(tokens, ['uint64_t', 'g_stop_other', '=', '0', ';'], tag='stop-table-overflow')

    # The summary line keeps the count of the stops beyond capacity.
    one_token(prnt, ['const', 'uint64_t', ('v', 'other'), '=', 'g_stop_other', ';'],
              tag='stop-table-overflow')
    one_token(prnt, ['fprintf', '(', 'stderr', ',', STOP_SUMMARY_FORMAT, ',', ('v', 'n'), ',', 'static_cast',
                     '<', 'unsigned', 'long', 'long', '>', '(', ('v', 'other'), ')', ')', ';'],
              {**decl, **order_decl}, tag='stop-table-overflow')

    # The row line: one format, then the four fields in the order of the labels.
    row_index, _ = one_token(prnt, ['fprintf', '(', 'stderr', ',', STOP_ROW_FORMAT], tag='stop-site-print')
    close = skip_parens(prnt, row_index + 1)
    _, site = one_token(prnt, ['const', 'StopSite', '&', ('v', 'site'), '='], tag='stop-site-print')
    name = site['site']
    args = split_args(prnt, row_index + 5, close - 1)
    want = [
        [name, '.', 'address'],
        ['stop_name', '(', name, '.', 'reason', ')'],
        [name, '.', 'events'],
        ['static_cast', '<', 'unsigned', 'long', 'long', '>', '(', name, '.', 'count', ')'],
    ]
    assert len(args) == 4 and args == want, (
        f'stop-site-print: the row does not print {STOP_ROW_LABELS} of {STOP_SITE_FIELDS} in order: {args}')

    # The order: the comparison of two .count values must put the larger count first. The copy of
    # the table and the count field keep the search away from every other comparison.
    cmps = [i for i in range(len(prnt) - 2)
            if prnt[i] == '.' and prnt[i + 1] == 'count' and prnt[i + 2] in CMP_OPS
            and prnt[i - 1] == ']']
    assert len(cmps) == 1, f'stop-site-order: the stop sites have {len(cmps)} count comparisons'
    assert prnt[cmps[0] + 2] == '<', (
        'stop-site-order: the sort does not put the largest count first')


def audit_pvs_stop_log(source):
    """Audit the MS_NATIVE_PVS_STOP_LOG switch and stop table in pvs_kernel_adapter.cpp.

    Returns the fixed stop-table capacity.
    """
    tokens = code_tokens(source)
    assert_stop_log(tokens)

    report = block_of(tokens, ['void', 'report', '('])
    # The stop branch of ran(): note_stop() must sit inside the branch on the stop exit, so an edit
    # that moves the call out of the branch, or that drops the branch, fails here.
    branch, _ = one_token(
        tokens, ['if', '(', 'state', '.', 'exit_kind', '==', 'MOTORSTORM_PVS_EXIT_STOP', ')'],
        tag='note-stop-guard')
    guarded_call(tokens, 'note_stop', 'note-stop-guard', inside=(branch, statement_end(tokens, branch)))
    guarded_call(tokens, 'print_stop_sites', 'print-stop-sites-guard', inside=report)

    caps = [env['cap'] for _, env in find_tokens(
        tokens, ['StopSite', 'g_stop_sites', '[', ('v', 'cap'), ']', '=', '{', '}'])]
    assert len(caps) == 1 and caps[0].isdigit() and int(caps[0]) > 0, (
        'stop-table-capacity: g_stop_sites does not declare a fixed positive capacity')
    capacity = int(caps[0])
    assert_stop_table(tokens, capacity)
    return capacity


def audit_stop_log():
    """The adapter of the tree passes the stop-log audit, and each mutant fails its assertion."""
    covered = {spec[0] for spec in PVS_STOP_LOG_MUTANTS.values()}
    assert covered == set(STOP_LOG_ASSERTIONS), (
        f'uncovered stop-log assertions: {set(STOP_LOG_ASSERTIONS) ^ covered}')
    assert_lexer()
    source = ADAPTER.read_text(encoding='utf-8')
    capacity = audit_pvs_stop_log(source)
    for name in sorted(PVS_STOP_LOG_MUTANTS):
        expected = PVS_STOP_LOG_MUTANTS[name][0]
        try:
            audit_pvs_stop_log(edited_source(source, [PVS_STOP_LOG_MUTANTS[name][1:]], name))
        except AssertionError as error:
            message = str(error)
            assert message.startswith(f'{expected}:'), (
                f'mutant {name} failed wrong assertion: expected {expected}, got {message}')
            print('PVS_STOP_LOG_MUTANT_REJECTED', name, message)
        else:
            raise AssertionError(f'mutant survived: {name}')
    for name in sorted(PVS_STOP_LOG_POSITIVE):
        audit_pvs_stop_log(edited_source(source, PVS_STOP_LOG_POSITIVE[name], name))
        print('PVS_STOP_LOG_POSITIVE_PASS', name)
    return capacity


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--jobs', type=int, default=100000, help='number of complete jobs (default: all)')
    parser.add_argument('--chunk', type=int, default=25, help='jobs per engine process')
    parser.add_argument('--parallel', type=int, default=3)
    parser.add_argument('--build', action='store_true', help='compile the engine before the check')
    parser.add_argument(
        '--self-test',
        action='store_true',
        help='audit the identity windows and stop-site log switch and stop',
    )
    args = parser.parse_args(argv)
    windows = audit_window()
    print('PVS_WINDOW_CHECK', 'PASS',
          ' '.join(f'0x{address:x}+0x{count:x}' for _, address, count in windows))
    capacity = audit_stop_log()
    print('PVS_STOP_LOG_CHECK', 'PASS', f'capacity={capacity}')
    if args.self_test:
        print('PVS_KERNEL_BINDING_CHECK', 'PASS')
        return 0
    import k5_build  # noqa: E402
    k5_build.generate()
    engines = ROOT / 'temp/pvskernel/build'
    names = ('check', 'check-restart')
    if args.build or not all((engines / name / (name + '.exe')).exists() for name in names):
        args.engines, args.force = ','.join(names), ''
        k5_build.build(args)
    ok = k5_build.binding_check(args)
    print('PVS_KERNEL_BINDING_CHECK', 'PASS' if ok else 'FAIL')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
