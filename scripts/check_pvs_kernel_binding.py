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
literal, a comment, a local rename or a line break cannot hide a defect or cause a false failure.
The adapter may hold #include directives only. It rejects each mutant of the adapter and accepts
each harmless edit. --self-test runs that part only.

Usage: python scripts/check_pvs_kernel_binding.py [--jobs N] [--chunk N] [--parallel N] [--build] [--self-test]
"""
import argparse
from bisect import bisect_left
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
    'stop-log-binding',
    'note-stop-guard',
    'note-stop-path',
    'print-stop-sites-guard',
    'stop-site-path',
    'stop-table-capacity',
    'stop-table-record',
    'stop-table-overflow',
    'stop-site-print',
    'stop-site-order',
)
# Negative and positive controls of src/motorstorm/pvs_kernel_adapter.cpp are built below from
# audited token spans and bound local names (see PVS_STOP_LOG_MUTANTS and PVS_STOP_LOG_POSITIVE).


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


# C++ line splice (translation phase 2): a backslash, optional horizontal spaces and a line end.
LINE_SPLICE = re.compile(r'\\[ \t]*(?:\r\n|\n)')
# The quote-and-delimiter opener of a C++ raw string in physical source: '"' followed by a
# delimiter of at most 16 characters with no space, parenthesis, backslash or line end, then '('.
RAW_OPEN_QUOTE = re.compile(r'"([^ \t()\\\r\n]{0,16})\(')
DIGRAPHS = {'<%': '{', '%>': '}', '<:': '[', ':>': ']', '%:': '#', '%:%:': '##'}
CPP_LEX = re.compile(
    r'(?P<space>[ \t\r\n\f\v]+)'
    r'|(?P<linecomment>//[^\r\n]*)'
    r'|(?P<blockcomment>/\*(?:[^*]|\*(?!/))*\*/)'
    r'|(?P<rawprefix>(?:u8|u|U|L)?R")'
    r'|(?P<literal>(?:u8|u|U|L)?(?:"(?:\\[^\r\n]|[^"\\\r\n])*"|\'(?:\\[^\r\n]|[^\'\\\r\n])*\'))'
    r'|(?P<number>(?:\.\d|\d)(?:[eEpP][+-]|\'[0-9A-Za-z_]|[\w.])*)'
    r'|(?P<ident>[A-Za-z_][A-Za-z0-9_]*)'
    r'|(?P<punct>%:%:|<<=|>>=|\.\.\.|->\*|->|\.\*|::|\+\+|--|<<|>>|<=|>=|==|!=|&&|\|\|'
    r'|\+=|-=|\*=|/=|%=|&=|\|=|\^=|<%|%>|<:|:>|%:'
    r'|[{}()\[\];,:?.+\-*/%&|^!=<>~#])',
    re.S | re.ASCII,
)


def splice_lines(source):
    """Apply C++ translation phase 2 to source, returning (logical, offsets).

    offsets maps each logical index to its exact character offset in source and ends with the
    sentinel len(source). Returns (source, None) when source contains no line splice.
    """
    if '\\' not in source:
        return source, None
    hits = list(LINE_SPLICE.finditer(source))
    if not hits:
        return source, None
    out, offsets, pos = [], [], 0
    for hit in hits:
        s = hit.start()
        if s > pos:
            out.append(source[pos:s])
            offsets.extend(range(pos, s))
        pos = hit.end()
    if pos < len(source):
        out.append(source[pos:])
        offsets.extend(range(pos, len(source)))
    offsets.append(len(source))
    return ''.join(out), offsets


def lex_cpp(source):
    """Every C++ token of source as (kind, text, start, end) tuples, in order.

    Applies C++ translation phase-2 line splicing outside raw string literals (reverting phase 2
    between the opening and closing quotes of a raw string per [lex.string]), normalizes C++
    digraphs to their primary punctuators, handles `<::`, and keeps each ordinary or raw literal as
    one token. start and end are exact character offsets in source.
    """
    logical, offsets = splice_lines(source)
    out = []
    lex_match = CPP_LEX.match
    pos, n = 0, len(logical)
    while pos < n:
        match = lex_match(logical, pos)
        tok_start = offsets[pos] if offsets else pos
        if not match:
            if logical[pos] in '"\'':
                raise AssertionError(f'unterminated literal at offset {tok_start}')
            raise AssertionError(f'unlexed character {logical[pos]!r} at offset {tok_start}')
        kind, raw, end = match.lastgroup, match.group(), match.end()
        if kind == 'rawprefix':
            quote_src = offsets[end - 1] if offsets else (end - 1)
            open_m = RAW_OPEN_QUOTE.match(source, quote_src)
            if not open_m:
                raise AssertionError(f'unterminated raw string at offset {tok_start}')
            delim = open_m.group(1)
            close_seq = f'){delim}"'
            close_idx = source.find(close_seq, open_m.end())
            if close_idx < 0:
                raise AssertionError(f'unterminated raw string at offset {tok_start}')
            raw_end_src = close_idx + len(close_seq)
            out.append(('literal', raw[:-1] + source[quote_src:raw_end_src], tok_start, raw_end_src))
            pos = bisect_left(offsets, raw_end_src - 1) + 1 if offsets else raw_end_src
            continue
        if kind == 'punct' and raw == '/' and logical[pos + 1:pos + 2] == '*':
            raise AssertionError(f'unterminated block comment at offset {tok_start}')
        if kind == 'ident' and raw in ('u8', 'u', 'U', 'L') and logical[end:end + 1] in ('"', "'"):
            raise AssertionError(f'unterminated literal at offset {tok_start}')
        if kind == 'punct' and raw == '<:' and logical[pos:pos + 3] == '<::' and logical[pos + 3:pos + 4] not in (':', '>'):
            out.append(('punct', '<', tok_start, tok_start + 1))
            pos += 1
            continue
        if kind == 'linecomment':
            tok_end = offsets[end] if offsets else end
            out.append(('comment', raw, tok_start, tok_end))
        elif kind == 'blockcomment':
            tok_end = (offsets[end - 1] + 1) if offsets else end
            out.append(('comment', raw, tok_start, tok_end))
        else:
            tok_end = (offsets[end - 1] + 1) if offsets else end
            out.append((kind, DIGRAPHS.get(raw, raw) if kind == 'punct' else raw, tok_start, tok_end))
        pos = end
    return out


def cpp_tokens(source):
    """Every C++ token of source as (kind, text) pairs, in order."""
    return [(kind, text) for kind, text, _, _ in lex_cpp(source)]


def scan_preprocessor(lexed):
    """Extract preprocessor directives from lexed tokens and the set of token indices they occupy.

    A directive is every token from a '#' at the start of a logical line to the end of that line.
    Each directive is its list of words: the directive name and its arguments.
    """
    directives, pp_indices = [], set()
    at_line_start = True
    i, n = 0, len(lexed)
    while i < n:
        kind, text, _, _ = lexed[i]
        if kind == 'space':
            at_line_start = at_line_start or '\n' in text
            i += 1
            continue
        if kind == 'comment':
            i += 1
            continue
        if at_line_start and kind == 'punct' and text == '#':
            words = []
            pp_indices.add(i)
            i += 1
            while i < n:
                k2, t2, _, _ = lexed[i]
                pp_indices.add(i)
                if k2 == 'space' and '\n' in t2:
                    at_line_start = True
                    i += 1
                    break
                if k2 not in ('space', 'comment'):
                    words.append(t2)
                i += 1
            directives.append(words)
            continue
        at_line_start = False
        i += 1
    return directives, pp_indices


CONDITIONAL_DIRECTIVES = frozenset({'if', 'ifdef', 'ifndef', 'elif', 'else', 'endif'})


def assert_preprocessor(directives):
    """The audited adapter holds #include directives only.

    A macro can replace the switch, a function or a local of a stop-log function, and a
    conditional directive can remove a required statement. The audit does not read headers.
    """
    for words in directives:
        cmd = words[0] if words else ''
        assert cmd not in CONDITIONAL_DIRECTIVES, (
            f'stop-log-binding: conditional preprocessing #{cmd} is not allowed in the audited adapter')
        assert cmd == 'include', (
            f'stop-log-binding: preprocessor #{cmd} is not allowed in the audited adapter, only #include is')


STRING_PREFIX = re.compile(r'(?:u8|u|U|L)?')


def string_literal_inner(text):
    """(prefix, inner) of a C++ string literal token, or None for any other token.

    inner is the text between the quotes. The inner of a raw string is its content with each
    backslash, quote and line end escaped, so prefix + '"' + inner + '"' is an ordinary literal
    with the same characters.
    """
    hit = STRING_PREFIX.match(text)
    prefix = hit.group() if hit else ''
    body = text[len(prefix):]
    if body.startswith('"'):
        return prefix, body[1:-1]
    if not body.startswith('R"'):
        return None
    paren = body.index('(')
    delim = body[2:paren]
    content = body[paren + 1:len(body) - len(delim) - 2]
    escaped = (content.replace('\\', '\\\\').replace('"', '\\"')
               .replace('\r', '\\r').replace('\n', '\\n'))
    return prefix, escaped


def code_tokens_from_lexed(lexed, pp_indices):
    """The C++ code tokens and their (start, end) spans, excluding whitespace, comments and directives.

    Adjacent string literals are one token (C++ translation phase 6). Its span goes from the first
    quote to the last.
    """
    tokens, spans = [], []
    last_string = None
    for idx, (kind, text, start, end) in enumerate(lexed):
        if idx in pp_indices:
            last_string = None
            continue
        if kind in ('space', 'comment'):
            continue
        piece = string_literal_inner(text) if kind == 'literal' else None
        if piece and last_string and (not last_string[0] or not piece[0] or last_string[0] == piece[0]):
            merged_prefix = last_string[0] or piece[0]
            merged_inner = last_string[1] + piece[1]
            tokens[-1] = merged_prefix + '"' + merged_inner + '"'
            spans[-1] = (spans[-1][0], end)
            last_string = (merged_prefix, merged_inner)
            continue
        tokens.append(text)
        spans.append((start, end))
        last_string = piece
    return tokens, spans


def code_tokens_with_spans(source):
    """The code tokens of source and their (start, end) spans in source."""
    lexed = lex_cpp(source)
    _, pp_indices = scan_preprocessor(lexed)
    return code_tokens_from_lexed(lexed, pp_indices)


def code_tokens(source):
    """The code tokens of source: whitespace, comments and directives dropped, every literal kept
    as one token and adjacent string literals joined."""
    return code_tokens_with_spans(source)[0]


def strip_cpp_comments(source):
    """Adapter source with every C/C++ comment replaced by one space. Literal bytes stay untouched."""
    edits = [(start, end, ' ') for kind, _, start, end in lex_cpp(source) if kind == 'comment']
    return apply_edits(source, edits)


CPP_KEYWORDS = frozenset({
    'auto', 'bool', 'break', 'case', 'catch', 'char', 'class', 'const', 'constexpr', 'continue',
    'default', 'delete', 'do', 'double', 'else', 'enum', 'extern', 'false', 'float', 'for', 'goto',
    'if', 'inline', 'int', 'long', 'namespace', 'new', 'noexcept', 'nullptr', 'operator', 'private',
    'protected', 'public', 'return', 'short', 'signed', 'sizeof', 'static', 'static_cast', 'struct',
    'switch', 'template', 'this', 'throw', 'true', 'try', 'typedef', 'typename', 'union', 'unsigned',
    'using', 'virtual', 'void', 'volatile', 'while',
})
TYPE_KEYWORDS = frozenset({
    'auto', 'bool', 'char', 'class', 'const', 'double', 'enum', 'float', 'int', 'long', 'short',
    'signed', 'struct', 'typename', 'union', 'unsigned', 'void', 'volatile',
})
JUMPS = frozenset({'return', 'throw', 'break', 'continue', 'goto'})


def is_ident(tok):
    """True when tok is a C++ identifier and not a keyword."""
    return tok.isascii() and tok.isidentifier() and tok not in CPP_KEYWORDS


def match_item(item, tok, env):
    """Match one pattern item against tok, updating env.

    item is a literal token string, ('v', name) for an identifier token, ('num', name) for a
    number token, ('lit', name) for a string literal token, or ('any', name) for any token.
    """
    if isinstance(item, str):
        return item == tok
    kind, name = item
    if kind == 'v' and not is_ident(tok):
        return False
    if kind == 'num' and not tok[0].isdigit():
        return False
    if kind == 'lit' and not (tok.startswith('"') or tok.endswith('"')):
        return False
    return env.setdefault(name, tok) == tok


def match_at(tokens, pattern, at, bound=None):
    """Return updated bindings when tokens[at:] starts with pattern, else None."""
    if at + len(pattern) > len(tokens):
        return None
    env = dict(bound or {})
    for off, item in enumerate(pattern):
        if not match_item(item, tokens[at + off], env):
            return None
    return env


def find_tokens(tokens, pattern, bound=None, start=0, stop=None):
    """Every match of pattern in tokens[start:stop] as (index, bindings) pairs."""
    hits = []
    limit = len(tokens) if stop is None else stop
    first = pattern[0] if pattern and isinstance(pattern[0], str) else None
    for s in range(start, limit - len(pattern) + 1):
        if first is not None and tokens[s] != first:
            continue
        env = match_at(tokens, pattern, s, bound)
        if env is not None:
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


def label_end(tokens, start):
    """The index after the label at start (`name:`, `case ...:` or `default:`), or start without a label."""
    tok = tokens[start]
    if tok == 'default' and tokens[start + 1:start + 2] == [':']:
        return start + 2
    if tok == 'case':
        depth, k = 0, start + 1
        while k < len(tokens) and (depth or tokens[k] != ':'):
            if tokens[k] in ('(', '[', '{'):
                depth += 1
            elif tokens[k] in (')', ']', '}'):
                depth -= 1
            k += 1
        assert k < len(tokens), 'unterminated case label'
        return k + 1
    if is_ident(tok) and tokens[start + 1:start + 2] == [':']:
        return start + 2
    return start


def skip_labels(tokens, start):
    """The start of the statement after the labels at start."""
    while True:
        after = label_end(tokens, start)
        if after == start:
            return start
        start = after


def try_blocks(tokens, start):
    """The indexes of the '{' blocks of the try statement at start: its try block and each catch block."""
    assert tokens[start + 1:start + 2] == ['{'], 'unterminated try statement'
    blocks, end = [start + 1], match_brace(tokens, start + 1)
    while tokens[end:end + 1] == ['catch']:
        assert tokens[end + 1:end + 2] == ['('], 'unterminated try statement'
        block = skip_parens(tokens, end + 1)
        assert tokens[block:block + 1] == ['{'], 'unterminated try statement'
        blocks.append(block)
        end = match_brace(tokens, block)
    assert len(blocks) >= 2, 'try statement without catch'
    return blocks


def statement_end(tokens, start):
    """The index just after the statement that begins at start.

    A label (`name:`, `case ...:` or `default:`) belongs to the statement after it. A brace block
    ends at its matching '}'. A try block ends after its last catch block. An if/while/for/switch
    statement ends with its body (including any else chain for if). A do-while ends after its
    closing ';'. Any other statement ends at the first ';' at depth zero.
    """
    tok = tokens[start]
    if tok == '{':
        return match_brace(tokens, start)
    after_label = label_end(tokens, start)
    if after_label != start:
        return statement_end(tokens, after_label)
    if tok == 'do':
        end = statement_end(tokens, start + 1)
        assert tokens[end:end + 2] == ['while', '('], 'unterminated do-while statement'
        close = skip_parens(tokens, end + 1)
        assert tokens[close:close + 1] == [';'], 'unterminated do-while statement'
        return close + 1
    if tok == 'try':
        return match_brace(tokens, try_blocks(tokens, start)[-1])
    k = start + 1
    if tok == 'if' and tokens[k:k + 1] == ['constexpr']:
        k += 1
    if tok in ('if', 'while', 'for', 'switch') and tokens[k:k + 1] == ['(']:
        body = skip_parens(tokens, k)
        end = statement_end(tokens, body)
        if tok == 'if' and tokens[end:end + 1] == ['else']:
            end = statement_end(tokens, end + 1)
        return end
    depth = 0
    for k in range(start, len(tokens)):
        t = tokens[k]
        if t in ('(', '[', '{'):
            depth += 1
        elif t in (')', ']', '}'):
            depth -= 1
        elif t == ';' and depth == 0:
            return k + 1
    raise AssertionError('unterminated statement')


def statements(tokens, lo, hi):
    """The (start, end) ranges of the direct statements in tokens[lo:hi], in order."""
    out, at = [], lo
    while at < hi:
        end = statement_end(tokens, at)
        out.append((at, end))
        at = end
    return out


def body_statements(tokens, start):
    """The direct statements of a brace block or of a single non-block statement starting at start."""
    if tokens[start] == '{':
        return statements(tokens, start + 1, match_brace(tokens, start) - 1)
    return [(start, statement_end(tokens, start))]


def compound_bodies(tokens, start):
    """The (lo, hi) ranges of the direct bodies of the compound statement at start.

    A body is a brace block or one statement. A condition, a header or an initializer is not a
    body. The result is empty for any other statement.
    """
    tok = tokens[start]
    if tok == '{':
        return [(start + 1, match_brace(tokens, start) - 1)]
    if tok == 'do':
        return [(start + 1, statement_end(tokens, start + 1))]
    if tok == 'try':
        return [(block + 1, match_brace(tokens, block) - 1) for block in try_blocks(tokens, start)]
    k = start + 1
    if tok == 'if' and tokens[k:k + 1] == ['constexpr']:
        k += 1
    if tok not in ('if', 'while', 'for', 'switch') or tokens[k:k + 1] != ['(']:
        return []
    body = skip_parens(tokens, k)
    bodies = [(body, statement_end(tokens, body))]
    if tok == 'if' and tokens[bodies[0][1]:bodies[0][1] + 1] == ['else']:
        bodies.append((bodies[0][1] + 1, statement_end(tokens, bodies[0][1] + 1)))
    return bodies


def if_header(tokens, start):
    """(cond, body) of the if statement at start: its condition tokens and the index of its then-statement."""
    k = start + 1
    if tokens[k:k + 1] == ['constexpr']:
        k += 1
    assert tokens[k:k + 1] == ['('], 'unterminated if statement'
    close = skip_parens(tokens, k)
    return tokens[k + 1:close - 1], close


def then_statement(tokens, start, head, bound):
    """(body, end, has_else) of the if statement at start, or None when its header is not head.

    head is the if header through its ')'. body is the list of the statements of the then-branch:
    one statement, or the statements of its brace block. end is the token index right after the
    then-branch (the index of 'else' when has_else is True).
    """
    if not match_at(tokens, head, start, bound):
        return None
    end = statement_end(tokens, start + len(head))
    return body_statements(tokens, start + len(head)), end, tokens[end:end + 1] == ['else']


def match_statement(tokens, stmt_lo, stmt_hi, pattern, bound=None):
    """Return bindings when tokens[stmt_lo:stmt_hi] is exactly pattern, else None."""
    if stmt_hi - stmt_lo != len(pattern):
        return None
    return match_at(tokens, pattern, stmt_lo, bound)


def namespace_opener(tokens, open_index):
    """True when the '{' at open_index opens an anonymous namespace or an extern linkage block.

    A named namespace is a nested scope: its names are not the names of the enclosing scope.
    """
    j = open_index - 1
    while j >= 0 and tokens[j] not in (';', '}', '{'):
        j -= 1
    head = tokens[j + 1:open_index]
    if not head:
        return False
    if head[0] == 'namespace':
        return head == ['namespace']
    return head[0] == 'extern' and len(head) == 2 and head[1].startswith('"')


def namespace_flat(tokens):
    """Boolean mask: True for each token directly inside namespace/extern-linkage scopes only."""
    flat, stack, blocked = [], [], 0
    append = flat.append
    for k, tok in enumerate(tokens):
        if tok == '{':
            append(blocked == 0)
            is_ns = namespace_opener(tokens, k)
            stack.append(is_ns)
            if not is_ns:
                blocked += 1
        elif tok == '}':
            if stack and not stack.pop():
                blocked -= 1
            append(blocked == 0)
        else:
            append(blocked == 0)
    return flat


def strip_specifiers(head):
    """Remove leading C++ attributes [[...]] and storage/inline specifiers from a declaration head."""
    k = 0
    while k < len(head):
        if head[k:k + 2] == ['[', '[']:
            depth = 0
            while k < len(head):
                if head[k] == '[':
                    depth += 1
                elif head[k] == ']':
                    depth -= 1
                    if depth == 0:
                        k += 1
                        break
                k += 1
            continue
        if head[k] in ('static', 'inline', 'constexpr'):
            k += 1
            continue
        break
    return head[k:]


def parse_param(arg):
    """Split one parameter token list into (type_tokens, param_name_or_None)."""
    if (len(arg) > 1 and is_ident(arg[-1]) and arg[-1] not in TYPE_KEYWORDS
            and arg[-2] not in ('::', 'const', 'volatile', 'struct', 'class', 'enum', 'union')):
        return arg[:-1], arg[-1]
    return arg, None


def raw_function_params(tokens, open_index):
    """The raw parameter token lists of the function whose '(' is at open_index."""
    close = skip_parens(tokens, open_index)
    raw = split_args(tokens, open_index + 1, close - 1)
    return [] if raw == [['void']] else raw


def function_params(tokens, open_index):
    """The parsed parameter list of the function whose '(' is at open_index: (type_tokens, name)
    pairs. An empty list stands for both () and (void)."""
    return [parse_param(p) for p in raw_function_params(tokens, open_index)]


def declaration_head(tokens, name_index):
    """The declaration tokens preceding name_index back to the prior statement or block boundary."""
    j = name_index - 1
    while j >= 0 and tokens[j] not in (';', '}', '{'):
        j -= 1
    return j + 1, strip_specifiers(tokens[j + 1:name_index])


def assert_no_namespace_injection(tokens):
    """Reject inline namespaces and `using namespace` directives targeting a local named namespace or alias."""
    defined = set()
    for i, tok in enumerate(tokens):
        if tok != 'namespace':
            continue
        if tokens[i - 1:i] == ['inline']:
            raise AssertionError('stop-log-binding: inline namespace is not allowed in the audited adapter')
        if tokens[i + 1:i + 2] and is_ident(tokens[i + 1]) and tokens[i + 2:i + 3] in (['{'], ['::'], ['=']):
            defined.add(tokens[i + 1])
    for i, tok in enumerate(tokens):
        if tok == 'using' and tokens[i + 1:i + 2] == ['namespace']:
            k = i + 2
            while tokens[k:k + 1] == ['::']:
                k += 1
            if tokens[k:k + 1] and tokens[k] in defined:
                raise AssertionError(
                    f'stop-log-binding: using namespace {tokens[k]} injects a named namespace into lookup')


def free_definitions(tokens, flat, return_type, name, param_specs):
    """All namespace-level definitions of `return_type name(param_specs) { ... }`.

    return_type may be a list of tokens or None to match any return type. param_specs is a list of
    (type_tokens, bind_name_or_None) pairs. Returns ((body_lo, body_hi), bound_param_names,
    fn_span, name_index) tuples.
    """
    found = []
    for i, tok in enumerate(tokens):
        if tok != name or not flat[i] or tokens[i + 1:i + 2] != ['(']:
            continue
        close = skip_parens(tokens, i + 1)
        k = close
        while k < len(tokens) and tokens[k] in ('const', 'noexcept'):
            k += 1
        if k >= len(tokens) or tokens[k] != '{':
            continue
        parsed = function_params(tokens, i + 1)
        if [t for t, _ in parsed] != [list(t) for t, _ in param_specs]:
            continue
        decl_start, head = declaration_head(tokens, i)
        if return_type is not None and head != list(return_type):
            continue
        names = {bind: got_name for (_, bind), (_, got_name) in zip(param_specs, parsed) if bind}
        fn_end = match_brace(tokens, k)
        found.append(((k + 1, fn_end - 1), names, (decl_start, fn_end), i))
    return found


def in_initializer(tokens, i):
    """True when the token at i lies in the initializer of a namespace-level declaration.

    That is when an '=' at depth zero comes before it in its declaration, or when it sits inside
    an enclosing '(', '[' or '{' or directly follows ','.
    """
    if tokens[i - 1:i] and tokens[i - 1] in ('=', '{', '(', ','):
        return True
    depth, k = 0, i - 1
    while k >= 0:
        tok = tokens[k]
        if tok in (')', ']') or (tok == '}' and depth):
            depth += 1
        elif tok in ('(', '['):
            if depth == 0:
                return True
            depth -= 1
        elif tok == '{' and depth:
            depth -= 1
        elif tok in ('{', '}'):
            return False
        elif not depth and tok in ('=', ';'):
            return tok == '='
        k -= 1
    return False


def is_declaration(tokens, flat, i):
    """True when the name token at i is the declarator of a namespace-level function declaration."""
    return bool(flat[i]) and tokens[i + 1:i + 2] == ['('] and not in_initializer(tokens, i)


def one_free_definition(tokens, flat, return_type, name, param_specs, tag, label):
    """The single namespace-level definition matching return_type name(param_specs).

    The name holds no other namespace-level declaration that its call can reach: no variable, type,
    alias or using-declaration, and no overload callable with the audited argument count (whether
    by equal arity, default arguments, or variadic/pack parameters). A call in the initializer of a
    namespace-level object is not a declaration.
    """
    arity = len(param_specs)
    want_types = [list(t) for t, _ in param_specs]
    for i, tok in enumerate(tokens):
        if tok != name or not flat[i] or (tokens[i + 1:i + 2] == ['('] and in_initializer(tokens, i)):
            continue
        assert tokens[i + 1:i + 2] == ['('], (
            f'{tag}: {name} is declared at namespace scope as a variable, type, alias or member name')
        raw_params = raw_function_params(tokens, i + 1)
        parsed = [parse_param(p) for p in raw_params]
        close = skip_parens(tokens, i + 1)
        k = close
        while k < len(tokens) and tokens[k] in ('const', 'noexcept'):
            k += 1
        if [t for t, _ in parsed] == want_types:
            _, head = declaration_head(tokens, i)
            if return_type is not None:
                assert head == list(return_type), (
                    f'{tag}: {label} has a conflicting namespace-level declaration')
            assert tokens[k:k + 1] in (['{'], [';']), (
                f'{tag}: {label} has a conflicting namespace-level declaration')
            continue
        assert tokens[k:k + 1] == ['{'], (
            f'{tag}: {label} has another namespace-level declaration that may shadow it')
        min_args = sum(1 for p in raw_params if '=' not in p and '...' not in p)
        max_args = None if any('...' in p for p in raw_params) else len(raw_params)
        callable_at_arity = min_args <= arity and (max_args is None or arity <= max_args)
        assert not callable_at_arity, (
            f'{tag}: {label} has another namespace-level declaration that its call can reach')
    found = free_definitions(tokens, flat, return_type, name, param_specs)
    assert len(found) == 1, f'{tag}: expected one free definition of {label}, found {len(found)}'
    return found[0]


def helper_uses(tokens, flat, name):
    """Every occurrence of free helper name in tokens except its namespace-level declarations."""
    return [i for i, tok in enumerate(tokens) if tok == name and not is_declaration(tokens, flat, i)]


def split_args(tokens, lo, hi):
    """The comma-separated arguments of tokens[lo:hi] at depth one, as a list of token lists."""
    return [arg for arg in split_clauses(tokens, lo, hi, ',') if arg]


INT_LITERAL = re.compile(r"(?:0[xX][0-9a-fA-F']+|0[bB][01']+|[0-9][0-9']*)[uUlLzZ]*")
FLOAT_LITERAL = re.compile(
    r"(?:[0-9][0-9']*\.(?:[0-9][0-9']*)?|\.[0-9][0-9']*)(?:[eE][+-]?[0-9][0-9']*)?[fFlL]?"
    r"|[0-9][0-9']*[eE][+-]?[0-9][0-9']*[fFlL]?"
    r"|0[xX](?:[0-9a-fA-F']+(?:\.[0-9a-fA-F']*)?|\.[0-9a-fA-F']+)[pP][+-]?[0-9][0-9']*[fFlL]?")


def number_value(tok):
    """The value of an integer or floating literal token, or None for any other token.

    Accepts the prefixes 0x, 0b and 0 (octal), digit separators and each integer or float suffix.
    """
    if INT_LITERAL.fullmatch(tok):
        digits = tok.rstrip('uUlLzZ').replace("'", '')
        base = 16 if digits[:2] in ('0x', '0X') else 2 if digits[:2] in ('0b', '0B') else 10
        try:
            return int(digits, base) if base != 10 or len(digits) < 2 or digits[0] != '0' else int(digits[1:] or '0', 8)
        except ValueError:
            return None
    if FLOAT_LITERAL.fullmatch(tok):
        digits = tok.rstrip('fFlL').replace("'", '')
        try:
            return float.fromhex(digits.replace('0x.', '0x0.', 1).replace('0X.', '0X0.', 1)) \
                if digits[:2] in ('0x', '0X') else float(digits)
        except ValueError:
            return None
    return None


def paren_free(cond):
    """Strip matching outer parentheses from a token list."""
    while len(cond) > 1 and cond[0] == '(' and cond[-1] == ')' and skip_parens(cond, 0) == len(cond):
        cond = cond[1:-1]
    return cond


def const_number(expr):
    """The numeric value of a constant numeric expression, or None."""
    c = paren_free(list(expr))
    if not c:
        return None
    if len(c) == 1:
        if c[0] in ('true', 'false', 'nullptr'):
            return 1 if c[0] == 'true' else 0
        return number_value(c[0])
    for ops in (('|',), ('^',), ('&',), ('<<', '>>'), ('+', '-'), ('*',)):
        parts, seps, depth, start = [], [], 0, 0
        for k, tok in enumerate(c):
            if tok in ('(', '[', '{'):
                depth += 1
            elif tok in (')', ']', '}'):
                depth -= 1
            elif depth == 0 and tok in ops and k > start:
                if tok in ('+', '-') and c[k - 1] in ('+', '-', '*', '&', '|', '^', '<<', '>>', '!', '~'):
                    continue
                parts.append(c[start:k])
                seps.append(tok)
                start = k + 1
        if seps:
            parts.append(c[start:])
            acc = const_number(parts[0])
            if acc is None:
                return None
            for op, part in zip(seps, parts[1:]):
                rhs = const_number(part)
                if rhs is None:
                    return None
                if op == '+':
                    acc = acc + rhs
                elif op == '-':
                    acc = acc - rhs
                elif op == '*':
                    acc = acc * rhs
                elif isinstance(acc, int) and isinstance(rhs, int):
                    if op == '|':
                        acc = acc | rhs
                    elif op == '^':
                        acc = acc ^ rhs
                    elif op == '&':
                        acc = acc & rhs
                    elif op == '<<' and 0 <= rhs <= 64:
                        acc = acc << rhs
                    elif op == '>>' and 0 <= rhs <= 64:
                        acc = acc >> rhs
                    else:
                        return None
                else:
                    return None
            return acc
    if c[0] in ('+', '-', '~', '!'):
        inner = const_number(c[1:])
        if inner is None:
            return None
        if c[0] == '+':
            return inner
        if c[0] == '-':
            return -inner
        if c[0] == '~':
            return ~inner if isinstance(inner, int) else None
        return 0 if inner else 1
    return None


def const_truth(cond):
    """True, False or None: the value of cond when cond is a constant condition.

    A constant condition is made of number and boolean literals, constant arithmetic, comparisons
    of two constant numbers, `!`, `&&` and `||`. An init-statement before `;` is ignored. The
    value is None when it depends on a name or on another operator.
    """
    c = paren_free(split_clauses(list(cond), 0, len(cond), ';')[-1])
    if not c:
        return None
    or_clauses = split_clauses(c, 0, len(c), '||')
    if len(or_clauses) > 1:
        parts = [const_truth(part) for part in or_clauses]
        return True if True in parts else None if None in parts else False
    and_clauses = split_clauses(c, 0, len(c), '&&')
    if len(and_clauses) > 1:
        parts = [const_truth(part) for part in and_clauses]
        return False if False in parts else None if None in parts else True
    for op in ('==', '!=', '<=', '>=', '<', '>'):
        sides = split_clauses(c, 0, len(c), op)
        if len(sides) == 2:
            left, right = const_number(sides[0]), const_number(sides[1])
            if left is not None and right is not None:
                return {'==': left == right, '!=': left != right, '<': left < right, '<=': left <= right,
                        '>': left > right, '>=': left >= right}[op]
    if len(c) == 1:
        if c[0] in ('true', 'false', 'nullptr'):
            return c[0] == 'true'
        value = number_value(c[0])
        return None if value is None else value != 0
    if c[0] == '!':
        inner = const_truth(c[1:])
        return None if inner is None else not inner
    num = const_number(c)
    return None if num is None else num != 0


def is_always_false(cond):
    """True when the value of cond is the constant false: `false`, `nullptr`, a number literal
    with the value 0 in each notation (`0`, `0x0`, `0b0`, `00`, `0LL`, `0.0`), a comparison of two
    number literals that does not hold, the `!` of an always-true condition, or an `&&` or `||`
    chain of such conditions."""
    return const_truth(cond) is False


def split_clauses(tokens, lo, hi, sep=';'):
    """Split tokens[lo:hi] at depth zero by sep, keeping empty clauses."""
    clauses, depth, start = [], 0, lo
    for k in range(lo, hi):
        tok = tokens[k]
        if tok in ('(', '[', '{'):
            depth += 1
        elif tok in (')', ']', '}'):
            depth -= 1
        elif tok == sep and depth == 0:
            clauses.append(tokens[start:k])
            start = k + 1
    clauses.append(tokens[start:hi])
    return clauses


def assert_no_jumps(tokens, lo, hi, tag, what):
    """No jump statement or unconditional loop in tokens[lo:hi], at any depth of compound bodies.

    The body of a lambda or of a local class is another function: its jumps do not count.
    """
    for s, _ in statements(tokens, lo, hi):
        core = skip_labels(tokens, s)
        tok = tokens[core]
        assert tok not in JUMPS, f'{tag}: a {tok} statement comes before {what}'
        if tok == 'while' and tokens[core + 1:core + 2] == ['(']:
            close = skip_parens(tokens, core + 1)
            assert const_truth(tokens[core + 2:close - 1]) is not True, (
                f'{tag}: an unconditional loop comes before {what}')
        elif tok == 'for' and tokens[core + 1:core + 2] == ['(']:
            close = skip_parens(tokens, core + 1)
            clauses = split_clauses(tokens, core + 2, close - 1, ';')
            if len(clauses) == 3 and (not clauses[1] or const_truth(clauses[1]) is True):
                raise AssertionError(f'{tag}: an unconditional loop comes before {what}')
        for sub_lo, sub_hi in compound_bodies(tokens, core):
            assert_no_jumps(tokens, sub_lo, sub_hi, tag, what)


def assert_no_jumps_before(tokens, stmt_list, target, tag, what):
    """assert_no_jumps() for each statement in stmt_list before the one that holds target."""
    for s, e in stmt_list:
        if s <= target < e:
            return
        assert_no_jumps(tokens, s, e, tag, what)


def assert_inert(tokens, lo, hi, tracked, tag, what):
    """The statements in tokens[lo:hi] do not change the audited data: no token is a tracked name
    and no statement has a jump at any depth of its compound bodies."""
    hit = next((k for k in range(lo, hi) if tokens[k] in tracked), None)
    assert hit is None, f'{tag}: an unlisted statement before {what} uses {tokens[hit]}'
    assert_no_jumps(tokens, lo, hi, tag, what)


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


class StopLogAudit:
    """Bound local names and token ranges collected while auditing pvs_kernel_adapter.cpp."""

    def __init__(self, source, tokens, spans, flat):
        self.source = source
        self.tokens = tokens
        self.spans = spans
        self.flat = flat
        self.capacity = 0
        self.names = {}
        self.ranges = {}

    def span(self, key):
        lo, hi = self.ranges[key]
        assert lo < hi, f'empty token range: {key}'
        return self.spans[lo][0], self.spans[hi - 1][1]

    def text(self, key):
        s, e = self.span(key)
        return self.source[s:e]

    def sub(self, key, new_text):
        s, e = self.span(key)
        return (s, e, new_text)

    def before(self, key, new_text):
        s, _ = self.span(key)
        return (s, s, new_text)

    def after(self, key, new_text):
        _, e = self.span(key)
        return (e, e, new_text)

    def rename_in(self, key, old_name, new_name):
        lo, hi = self.ranges[key]
        edits = []
        for idx in range(lo, hi):
            if self.tokens[idx] != old_name:
                continue
            if idx > 0 and self.tokens[idx - 1] in ('.', '->', '::'):
                continue
            s, e = self.spans[idx]
            edits.append((s, e, new_name))
        assert edits, f'no token {old_name!r} in {key}'
        return edits

    def replace_tokens_in(self, key, mapping):
        lo, hi = self.ranges[key]
        edits = []
        for idx in range(lo, hi):
            tok = self.tokens[idx]
            if tok in mapping:
                s, e = self.spans[idx]
                edits.append((s, e, mapping[tok]))
        assert edits, f'no tokens matching {sorted(mapping)} in {key}'
        return edits


def apply_edits(source, edits):
    """Apply non-overlapping (start, end, replacement) char edits to source."""
    ordered = sorted(edits, key=lambda item: (item[0], item[1]))
    for prev, curr in zip(ordered, ordered[1:]):
        assert prev[1] <= curr[0], f'overlapping source edits: {prev} and {curr}'
    out = source
    for s, e, text in reversed(ordered):
        out = out[:s] + text + out[e:]
    return out


def fresh_name(current, preferred):
    """Return preferred unless current already equals preferred, in which case append _alt."""
    return preferred if current != preferred else f'{preferred}_alt'


def unused_ident(ctx, base):
    """Return an identifier derived from base that does not appear in ctx.tokens."""
    used = set(ctx.tokens)
    name = base
    suffix = 2
    while name in used:
        name = f'{base}_{suffix}'
        suffix += 1
    return name


# The documented row of the stop-site table: the label of each field in the format, then the field
# of StopSite that fills it. The order of the two is the printed contract.
STOP_SITE_FIELDS = ('address', 'reason', 'events', 'count')
STOP_SITE_DECL = (
    ('uint32_t', 'address'),
    ('uint32_t', 'reason'),
    ('uint32_t', 'events'),
    ('uint64_t', 'count'),
)
NOTE_PARAM_SPECS = (
    (['const', 'spu_context', '&'], 'ctx'),
    (['const', 'MotorstormPvsState', '&'], 'state'),
)
STOP_ROW_LABELS = ('site=%05X', 'reason=%s', 'events=%03X', 'count=%llu')
STOP_ROW_FORMAT = '"[native-pvs] stop site=%05X reason=%s events=%03X count=%llu\\n"'
# The same format as two adjacent string literals, as the counters line of report() is written.
SPLIT_ROW_FORMAT = '"[native-pvs] stop site=%05X reason=%s "\n                "events=%03X count=%llu\\n"'
STOP_SUMMARY_FORMAT = '"[native-pvs] stop sites=%u other=%llu\\n"'
# The counters line of report() (docs/OPERATIONS.md): the stop sites print below it.
COUNTERS_LINE_PREFIX = '"[native-pvs] calls='
# The guard of each call that reads the switch: if (stop_log()).
GUARD = ['if', '(', 'stop_log', '(', ')', ')']


# Fixtures of the shared C++ lexer: (source, code tokens). A literal keeps its bytes, so a comment
# marker, a quote or a brace inside a literal is never code. A line splice is gone before the
# lexer runs, as in C++ translation phase 2, except inside a raw string.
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
    ('R\\\n"tag(a \\\nb)tag"', ['R"tag(a \\\nb)tag"']),
    ('/* hide *\\\n/ return 0u; /* end */', ['return', '0u', ';']),
    ('%\\\n:define stop_log() 0\nuint32_t x = 1;', ['uint32_t', 'x', '=', '1', ';']),
    ('std:\\\n:getenv("MS_NATIVE_PVS_STOP_LOG")', ['std', '::', 'getenv', '(', '"MS_NATIVE_PVS_STOP_LOG"', ')']),
    ('"a\\\\\nb"', ['"a\\b"']),
    ('R"tag(a)ta\\\ng" b)tag"', ['R"tag(a)ta\\\ng" b)tag"']),
    ('!true || true', ['!', 'true', '||', 'true']),
    ('int x = 1 +\\\n+ 2;', ['int', 'x', '=', '1', '++', '2', ';']),
    ('"[native-pvs] calls=%llu " "kernel=%llu\\n"', ['"[native-pvs] calls=%llu kernel=%llu\\n"']),
    ('R"(ab)" "\\n"', ['"ab\\n"']),
)
# Unterminated inputs that must raise AssertionError in the shared lexer.
LEXER_ERROR_FIXTURES = (
    ('/*', 'unterminated block comment'),
    ('"never closes', 'unterminated literal'),
    ('R"tag(never closes', 'unterminated raw string'),
)
# Fixtures of the directive scan: (source, directives). A spliced or digraph '#' opens a directive.
PP_FIXTURES = (
    ('#include <atomic>\n#include "spu_context.h"\n',
     [['include', '<', 'atomic', '>'], ['include', '"spu_context.h"']]),
    ('%\\\n:define stop_log() 0', [['define', 'stop_log', '(', ')', '0']]),
    ('#define X \\\n1', [['define', 'X', '1']]),
)
# Fixtures of strip_cpp_comments: (source, stripped source). Comment bytes become one space; the
# bytes of every literal stay as they are.
LEXER_STRIP_FIXTURES = (
    ('a; // tail\nb;', 'a;  \nb;'),
    ('a; /* mid } */ b;', 'a;   b;'),
    ('a; /* c *\\\n/ b;', 'a;   b;'),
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
# Number literals with the value 0 and with a nonzero value: is_always_false reads them by value.
ZERO_NUMBERS = ('false', 'nullptr', '0', '0u', '00', "0'0", '0LL', '0ull', '0x0', '0b0',
                '0.0', '0.0f', '0.', '.0', '0.f', '0e0', '0x0p0')
NONZERO_NUMBERS = ('true', '1', '2u', '012', "1'000", '1LL', '0x10', '0b1', '1.5', '0x1p3')
# Constant conditions that are false and that are not false.
FALSE_CONDITIONS = (('1', '==', '2'), ('true', '==', 'false'), ('1', '-', '1'), ('!', 'true'),
                    ('false', '&&', 'calls'), ('0', '||', '0LL'), ('2', '>', '3'),
                    ('int', 'x', '=', '0', ';', '0x0'))
UNKNOWN_CONDITIONS = (('calls', '==', '1'), ('calls', '%', '4096', '==', '0'), ('x', '||', 'false'), ('0', '+', 'calls'))


def assert_lexer():
    """The shared lexer, the directive scan, the number literals and the comment strip on one fixture set."""
    for source, want in LEXER_FIXTURES:
        got = code_tokens(source)
        assert got == want, f'lexer tokens {got} != {want}'
    for source, want in PP_FIXTURES:
        got, _ = scan_preprocessor(lex_cpp(source))
        assert got == want, f'directives {got} != {want}'
    for source, want in LEXER_ERROR_FIXTURES:
        try:
            code_tokens(source)
        except AssertionError as error:
            assert want in str(error), f'lexer error for {source!r}: {error}'
        else:
            raise AssertionError(f'lexer accepted invalid input: {source!r}')
    for tok in ZERO_NUMBERS:
        assert is_always_false([tok]), f'{tok} is not read as 0'
    for tok in NONZERO_NUMBERS:
        assert const_truth([tok]) is True, f'{tok} is not read as nonzero'
    for cond in FALSE_CONDITIONS:
        assert is_always_false(list(cond)), f'{cond} is not read as always false'
    for cond in UNKNOWN_CONDITIONS:
        assert const_truth(list(cond)) is None, f'{cond} is read as a constant'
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


def is_counters_line(tokens, lo, hi):
    """True for the statement `fprintf(stderr, "[native-pvs] calls=..." ...);`, the counters line."""
    core = skip_labels(tokens, lo)
    return (tokens[core:core + 4] == ['fprintf', '(', 'stderr', ','] and hi - core > 5
            and tokens[core + 4].startswith(COUNTERS_LINE_PREFIX) and tokens[hi - 1] == ';')


def guarded_call(tokens, flat, name, expected_args, func_body, block, tag, where):
    """Bind the single call of name() in func_body and its guard `if (stop_log())`.

    The call has expected_args. Its guard is one statement: `if (stop_log()) call;` or
    `if (stop_log()) { call; }`, with no else branch. The guard is a direct statement of block,
    the index of a brace block or of one statement. Returns ((guard_start, guard_end),
    (call_start, call_end)).
    """
    uses = helper_uses(tokens, flat, name)
    assert len(uses) == 1, f'{tag}: {name}() has {len(uses)} call sites, expected one'
    at = uses[0]
    assert func_body[0] <= at < func_body[1], f'{tag}: the call of {name}() is not in its expected function'
    assert tokens[at + 1:at + 2] == ['('], f'{tag}: {name} is not called directly'
    close = skip_parens(tokens, at + 1)
    got_args = split_args(tokens, at + 2, close - 1)
    assert got_args == expected_args and tokens[close:close + 1] == [';'], (
        f'{tag}: {name}() arguments {got_args} != {expected_args}')
    guard_start = at - len(GUARD)
    if tokens[guard_start:at] != GUARD:
        guard_start -= 1
        assert tokens[guard_start:at] == GUARD + ['{'] and tokens[close + 1:close + 2] == ['}'], (
            f'{tag}: {name}() does not run only when stop_log() is on')
    guard_end = statement_end(tokens, guard_start + len(GUARD))
    assert tokens[guard_end:guard_end + 1] != ['else'], f'{tag}: the guard of {name}() has an else branch'
    assert any(skip_labels(tokens, s) == guard_start and e == guard_end
               for s, e in body_statements(tokens, block)), (
        f'{tag}: the guarded {name}() call is not a direct statement of {where}')
    return (guard_start, guard_end), (at, close + 1)


def assert_stop_log(ctx):
    """The free uint32_t stop_log() switch: invoked cache initializer, exact env read and return.

    The function ends by returning the cache. The initializer reads the environment in its second
    to last statement and returns the switch value in its last. Every other statement of the
    function and of the initializer is inert: it has no jump and does not name the cache, the
    environment local or the switch.
    """
    tokens, flat = ctx.tokens, ctx.flat
    all_zero = free_definitions(tokens, flat, None, 'stop_log', [])
    (lo, hi), _, fn_span, _ = one_free_definition(
        tokens, flat, ['uint32_t'], 'stop_log', [], 'stop-log-reach', 'uint32_t stop_log()')
    assert len(all_zero) == 1, 'stop-log-reach: ambiguous free 0-arg stop_log() definitions'
    tag, what = 'stop-log-reach', 'the return of the cached switch'
    stmts = statements(tokens, lo, hi)
    assert len(stmts) >= 2, 'stop-log-reach: stop_log() does not cache and return the switch'
    ret_env = match_statement(tokens, stmts[-1][0], stmts[-1][1], ['return', ('v', 'on'), ';'])
    assert ret_env, 'stop-log-reach: stop_log() does not end by returning the cached switch'
    cache_head = ['static', 'const', 'uint32_t', ('v', 'on'), '=', '[', ']']
    caches = []
    for s, e in stmts[:-1]:
        for tail in (['{'], ['(', ')', '{'], ['(', ')', '->', 'uint32_t', '{']):
            if not match_at(tokens, cache_head + tail, s, ret_env):
                continue
            brace = s + len(cache_head) + len(tail) - 1
            close = match_brace(tokens, brace)
            if tokens[close:close + 3] == ['(', ')', ';'] and close + 3 == e:
                caches.append(((s, e), brace, (brace + 1, close - 1)))
    assert len(caches) == 1, 'stop-log-reach: stop_log() does not initialize the cache with one invoked lambda'
    cache_stmt, cache_brace, (init_lo, init_hi) = caches[0]
    for s, e in stmts[:-1]:
        if (s, e) != cache_stmt:
            assert_inert(tokens, s, e, {'stop_log', ret_env['on']}, tag, what)
    inner = statements(tokens, init_lo, init_hi)
    assert len(inner) >= 2, 'stop-log-reach: the stop_log() initializer does not read and return the switch'
    env_prefixes = (
        ['const', 'char', '*'],
        ['const', 'char', '*', 'const'],
        ['char', 'const', '*'],
        ['char', 'const', '*', 'const'],
    )
    env_tail = [('v', 'guard'), '=', 'std', '::', 'getenv', '(', ('lit', 'env'), ')', ';']
    reads = []
    for s, e in inner[:-1]:
        for pref in env_prefixes:
            pat = pref + env_tail
            m = match_statement(tokens, s, e, pat)
            if m:
                reads.append(((s, e), pat, m))
                break
    assert len(reads) == 1, (
        'stop-log-reach: the environment read is not a direct statement of the invoked stop_log() initializer')
    env_stmt, env_pat, env = reads[0]
    assert env['env'] == '"MS_NATIVE_PVS_STOP_LOG"', (
        f'stop-log-env: stop_log() reads {env["env"]}, not "MS_NATIVE_PVS_STOP_LOG"')
    switch_ret = ['return', ('v', 'guard'), '&&', '!', 'std', '::', 'strcmp', '(',
                  ('v', 'guard'), ',', '"1"', ')', '?', '1u', ':', '0u', ';']
    assert match_statement(tokens, inner[-1][0], inner[-1][1], switch_ret, env), (
        'stop-log-exact-1: stop_log() does not return 1u only for exact "1" and 0u otherwise')
    for s, e in inner[:-1]:
        if (s, e) != env_stmt:
            assert_inert(tokens, s, e, {'stop_log', env['guard']}, tag, 'the switch return of stop_log()')

    ctx.names['on'] = ret_env['on']
    ctx.names['text'] = env['guard']
    base = env_stmt[0]
    ctx.ranges['stop_log_fn'] = fn_span
    ctx.ranges['stop_log_open'] = (lo - 1, lo)
    ctx.ranges['stop_log_cache'] = cache_stmt
    ctx.ranges['stop_log_lambda_head'] = (cache_stmt[0] + cache_head.index('['), cache_brace)
    ctx.ranges['stop_log_return_fn'] = stmts[-1]
    ctx.ranges['stop_log_env_decl'] = env_stmt
    ctx.ranges['stop_log_env_type'] = (base, base + env_pat.index(('v', 'guard')))
    ctx.ranges['stop_log_env_var'] = (base + env_pat.index(('v', 'guard')), base + env_pat.index(('v', 'guard')) + 1)
    ctx.ranges['stop_log_colons'] = (base + env_pat.index('::'), base + env_pat.index('::') + 1)
    ctx.ranges['stop_log_getenv'] = (base + env_pat.index('getenv'), base + env_pat.index('getenv') + 1)
    ctx.ranges['stop_log_env_lit'] = (base + env_pat.index(('lit', 'env')), base + env_pat.index(('lit', 'env')) + 1)
    ctx.ranges['stop_log_return'] = inner[-1]


def assert_stop_table(ctx, capacity):
    """The fixed capacity of the stop table, the record it writes, and the row and order it prints.

    note_stop() and print_stop_sites() hold listed statements on the table, its overflow count and
    the printed rows. Each listed statement is bound token by token, and the listed statements keep
    their order. Every other statement of the two functions is inert: it has no jump at any depth
    and it names no local of a listed statement, the switch, the table or the overflow count. The
    table and the overflow count have no accessor outside the listed statements.
    """
    tokens, flat = ctx.tokens, ctx.flat
    sites_pat = ['StopSite', 'g_stop_sites', '[', ('num', 'cap'), ']', '=', '{', '}', ';']
    sites_at, decl = one_token(tokens, sites_pat, tag='stop-table-capacity')
    assert flat[sites_at], 'stop-table-capacity: g_stop_sites is not declared at anonymous namespace scope'
    assert decl['cap'] == str(capacity), f'stop-table-capacity: g_stop_sites declares {decl["cap"]}'
    other_pat = ['uint64_t', 'g_stop_other', '=', '0', ';']
    other_at, _ = one_token(tokens, other_pat, tag='stop-table-overflow')
    assert flat[other_at], 'stop-table-overflow: g_stop_other is not declared at anonymous namespace scope'
    note_range, note_params, note_fn, _ = one_free_definition(
        tokens, flat, ['void'], 'note_stop', NOTE_PARAM_SPECS, 'stop-table-record',
        'void note_stop(const spu_context&, const MotorstormPvsState&)')
    assert note_params.get('ctx') and note_params.get('state'), (
        'stop-table-record: note_stop() does not bind its context and state parameters')
    prnt_range, _, prnt_fn, _ = one_free_definition(
        tokens, flat, ['void'], 'print_stop_sites', [], 'stop-site-print', 'void print_stop_sites()')

    struct_lo, struct_hi = block_of(tokens, ['struct', 'StopSite'])
    assert flat[struct_lo - 1], 'stop-table-record: StopSite is not declared at anonymous namespace scope'
    struct_stmts = statements(tokens, struct_lo, struct_hi)
    fields = tuple((tokens[s], tokens[s + 1]) for s, e in struct_stmts if e - s == 3 and tokens[s + 2] == ';')
    assert len(struct_stmts) == len(STOP_SITE_DECL) and fields == STOP_SITE_DECL, (
        f'stop-table-record: StopSite fields {fields} != {STOP_SITE_DECL}')

    # note_stop(): the events, the free slot, the scan and then the insert or the overflow count.
    tag, what = 'note-stop-path', 'the end of note_stop()'
    note_stmts = statements(tokens, note_range[0], note_range[1])
    ctx_name, state_name = note_params['ctx'], note_params['state']
    events_hits = [(s, e, m) for s, e in note_stmts if (m := match_statement(
        tokens, s, e,
        ['const', 'uint32_t', ('v', 'events'), '=', ctx_name, '.', 'event_status', '&', ctx_name, '.', 'event_mask', ';']))]
    assert len(events_hits) == 1, 'stop-table-record: note_stop() does not compute pending event bits'
    events_decl, events = events_hits[0][:2], events_hits[0][2]
    free_hits = [(s, e, m) for s, e in note_stmts if (m := match_statement(
        tokens, s, e, ['unsigned', ('v', 'free'), '=', ('num', 'cap'), ';'], decl))]
    assert len(free_hits) == 1, (
        f'stop-table-capacity: note_stop() does not initialize the free slot to {capacity}')
    free_decl, free = free_hits[0][:2], free_hits[0][2]

    scan_pat = ['for', '(', 'unsigned', ('v', 'i'), '=', '0', ';', ('v', 'i'), '<', ('num', 'cap'), ';', '++', ('v', 'i'), ')']
    note_loops = [(s, e) for s, e in note_stmts if tokens[s] == 'for']
    assert len(note_loops) == 1, f'stop-table-capacity: note_stop() does not scan the {capacity} slots once'
    scan_decl = note_loops[0]
    scan_env = match_at(tokens, scan_pat, scan_decl[0], {**free, **events})
    assert scan_env and free_decl[1] <= scan_decl[0], (
        f'stop-table-capacity: note_stop() does not scan the {capacity} slots once after free initialization')
    scan_inner = body_statements(tokens, scan_decl[0] + len(scan_pat))
    assert len(scan_inner) == 2, 'stop-table-record: note_stop() scan does not read and match each slot'
    site_env = match_statement(
        tokens, scan_inner[0][0], scan_inner[0][1],
        ['const', 'StopSite', '&', ('v', 'site'), '=', 'g_stop_sites', '[', ('v', 'i'), ']', ';'], scan_env)
    assert site_env, 'stop-table-record: note_stop() scan does not bind the current slot'
    count_if = then_statement(
        tokens, scan_inner[1][0], ['if', '(', ('v', 'site'), '.', 'count', '==', '0', ')'], site_env)
    assert count_if and len(count_if[0]) == 1 and count_if[2], (
        'stop-table-record: note_stop() scan does not check for a free slot')
    count_body, else_at, _ = count_if
    free_if = then_statement(tokens, count_body[0][0], ['if', '(', ('v', 'i'), '<', ('v', 'free'), ')'], site_env)
    assert free_if and len(free_if[0]) == 1 and not free_if[2] and match_statement(
        tokens, free_if[0][0][0], free_if[0][0][1], [('v', 'free'), '=', ('v', 'i'), ';'], site_env), (
        'stop-table-record: note_stop() scan does not select the first free slot')
    key_head = ['else', 'if', '(', ('v', 'site'), '.', 'address', '==', state_name, '.', 'bail_pc', '&&',
                ('v', 'site'), '.', 'reason', '==', state_name, '.', 'stop_reason', '&&',
                ('v', 'site'), '.', 'events', '==', ('v', 'events'), ')']
    assert match_at(tokens, key_head, else_at, site_env), (
        'stop-table-record: note_stop() scan does not match address, reason and event bits')
    assert statement_end(tokens, else_at + len(key_head)) == scan_inner[1][1], (
        'note-stop-path: note_stop() scan has an unexpected else branch')
    hit_stmts = body_statements(tokens, else_at + len(key_head))
    assert hit_stmts and match_statement(
        tokens, hit_stmts[0][0], hit_stmts[0][1],
        ['++', 'g_stop_sites', '[', ('v', 'i'), ']', '.', 'count', ';'], site_env), (
        'stop-table-record: a repeat hit does not increment the matching slot count')
    assert tokens[hit_stmts[-1][0]:hit_stmts[-1][1]] == ['return', ';'], (
        'note-stop-path: a repeat hit of note_stop() does not return after it counts the stop')
    note_tracked = {'stop_log', 'g_stop_sites', 'g_stop_other', ctx_name, state_name,
                    events['events'], free['free'], scan_env['i'], site_env['site']}
    for s, e in hit_stmts[1:-1]:
        assert_inert(tokens, s, e, note_tracked, tag, 'the return of a repeat hit')

    insert_head = ['if', '(', ('v', 'free'), '<', ('num', 'cap'), ')']
    inserts = [(s, e, got) for s, e in note_stmts
               if (got := then_statement(tokens, s, insert_head, free))]
    assert len(inserts) == 1, 'stop-table-capacity: note_stop() does not guard one insertion by free < capacity'
    ins_stmt, (ins_body, else_pos, ins_else) = inserts[0][:2], inserts[0][2]
    ins_assign_pat = ['g_stop_sites', '[', ('v', 'free'), ']', '=', 'StopSite', '{',
                      state_name, '.', 'bail_pc', ',', state_name, '.', 'stop_reason', ',',
                      ('v', 'events'), ',', '1', '}', ';']
    assert len(ins_body) == 1 and match_statement(
        tokens, ins_body[0][0], ins_body[0][1], ins_assign_pat, {**decl, **free, **events}), (
        'stop-table-record: note_stop() insertion does not store {bail_pc, stop_reason, events, 1}')
    overflow = body_statements(tokens, else_pos + 1) if ins_else else []
    assert (ins_else and len(overflow) == 1
            and tokens[overflow[0][0]:overflow[0][1]] == ['++', 'g_stop_other', ';']
            and statement_end(tokens, else_pos + 1) == ins_stmt[1]), (
        'stop-table-overflow: overflow increment is not the else branch of free-slot insertion')

    note_sites = [events_decl, free_decl, scan_decl, ins_stmt]
    assert all(a[1] <= b[0] for a, b in zip(note_sites, note_sites[1:])), (
        'note-stop-path: note_stop() does not compute the events, find the free slot, scan and then '
        'insert or count the overflow, in that order')
    for s, e in note_stmts:
        if (s, e) not in note_sites:
            assert_inert(tokens, s, e, note_tracked, tag, what)

    # print_stop_sites(): snapshot copy, active-slot selection, sort, rows and summary.
    tag, what = 'stop-site-path', 'the end of print_stop_sites()'
    prnt_stmts = statements(tokens, prnt_range[0], prnt_range[1])
    copy_hits = [(s, e, m) for s, e in prnt_stmts if (m := match_statement(
        tokens, s, e, ['StopSite', ('v', 'copy'), '[', ('num', 'cap'), ']', ';'], decl))]
    assert len(copy_hits) == 1, f'stop-table-capacity: print_stop_sites() does not declare a {capacity}-slot copy'
    copy_decl, prnt_env = copy_hits[0][:2], {**decl, **copy_hits[0][2]}
    order_pat = ['unsigned', ('v', 'order'), '[', ('num', 'cap'), ']']
    n_pat = ['unsigned', ('v', 'n'), '=', '0', ';']
    order_n_forms = (
        (('order', 'n'), order_pat + [','] + n_pat[1:]),
        (('n', 'order'), n_pat[:-1] + [','] + order_pat[1:] + [';']),
        (('order',), order_pat + [';']),
        (('n',), n_pat),
    )
    decls = {'order': [], 'n': []}
    for s, e in prnt_stmts:
        for names, pat in order_n_forms:
            m = match_statement(tokens, s, e, pat, prnt_env)
            if m:
                prnt_env.update(m)
                for name in names:
                    decls[name].append((s, e))
                break
    assert len(decls['order']) == 1, f'stop-table-capacity: print_stop_sites() does not declare a {capacity}-slot order'
    assert len(decls['n']) == 1, 'stop-table-capacity: print_stop_sites() does not count the active slots from 0'

    prnt_loops = [(s, e) for s, e in prnt_stmts if tokens[s] == 'for']
    assert len(prnt_loops) == 4, 'stop-site-print: print_stop_sites() does not have copy, select, sort and row loops'
    copy_loop, select_loop, sort_loop, row_loop = prnt_loops
    copy_env = match_at(tokens, scan_pat, copy_loop[0], prnt_env)
    assert copy_env, f'stop-table-capacity: print_stop_sites() does not copy the {capacity} slots'
    copy_body = body_statements(tokens, copy_loop[0] + len(scan_pat))
    assert len(copy_body) == 1 and match_statement(
        tokens, copy_body[0][0], copy_body[0][1],
        [('v', 'copy'), '[', ('v', 'i'), ']', '=', 'g_stop_sites', '[', ('v', 'i'), ']', ';'], copy_env), (
        'stop-table-record: print_stop_sites() does not copy each stored stop site')

    select_env = match_at(tokens, scan_pat, select_loop[0], prnt_env)
    assert select_env, f'stop-table-capacity: print_stop_sites() does not scan the {capacity} slots to number active sites'
    select_body = body_statements(tokens, select_loop[0] + len(scan_pat))
    assert len(select_body) == 1, 'stop-site-print: print_stop_sites() does not hold one selection statement'
    select_if = then_statement(
        tokens, select_body[0][0],
        ['if', '(', ('v', 'copy'), '[', ('v', 'i'), ']', '.', 'count', ')'], select_env)
    assert select_if and len(select_if[0]) == 1 and not select_if[2] and match_statement(
        tokens, select_if[0][0][0], select_if[0][0][1],
        [('v', 'order'), '[', ('v', 'n'), '++', ']', '=', ('v', 'i'), ';'], select_env), (
        'stop-site-print: print_stop_sites() does not collect each active slot index')
    select_stmt = select_body[0]

    # The sort loop: insertion sort by descending count with bound operands, shift, decrement, and store.
    sort_head = ['for', '(', 'unsigned', ('v', 'a'), '=', '1', ';', ('v', 'a'), '<', ('v', 'n'), ';', '++', ('v', 'a'), ')']
    sort_env = match_at(tokens, sort_head, sort_loop[0], prnt_env)
    assert sort_env, 'stop-site-order: sort loop does not iterate from 1 to n'
    sort_stmts = body_statements(tokens, sort_loop[0] + len(sort_head))
    assert len(sort_stmts) == 4, 'stop-site-order: sort loop does not hold key, cursor, shift loop and final store'
    key_env = match_statement(
        tokens, sort_stmts[0][0], sort_stmts[0][1],
        ['const', 'unsigned', ('v', 'key'), '=', ('v', 'order'), '[', ('v', 'a'), ']', ';'], sort_env)
    assert key_env, 'stop-site-order: sort loop does not load order[a] into key'
    b_env = match_statement(
        tokens, sort_stmts[1][0], sort_stmts[1][1],
        ['unsigned', ('v', 'b'), '=', ('v', 'a'), ';'], key_env)
    assert b_env, 'stop-site-order: sort loop does not initialize the inner cursor to a'
    while_head = ['while', '(', ('v', 'b'), '>', '0', '&&',
                  ('v', 'copy'), '[', ('v', 'order'), '[', ('v', 'b'), '-', '1', ']', ']', '.', 'count',
                  '<', ('v', 'copy'), '[', ('v', 'key'), ']', '.', 'count', ')']
    assert match_at(tokens, while_head, sort_stmts[2][0], b_env), (
        'stop-site-order: the sort does not put the largest count first')
    shift_stmts = body_statements(tokens, sort_stmts[2][0] + len(while_head))
    assert len(shift_stmts) == 2 and match_statement(
        tokens, shift_stmts[0][0], shift_stmts[0][1],
        [('v', 'order'), '[', ('v', 'b'), ']', '=', ('v', 'order'), '[', ('v', 'b'), '-', '1', ']', ';'],
        b_env) and match_statement(
        tokens, shift_stmts[1][0], shift_stmts[1][1], ['--', ('v', 'b'), ';'], b_env), (
        'stop-site-order: sort shift loop does not move order[b - 1] to order[b] and decrement b')
    assert match_statement(
        tokens, sort_stmts[3][0], sort_stmts[3][1],
        [('v', 'order'), '[', ('v', 'b'), ']', '=', ('v', 'key'), ';'], b_env), (
        'stop-site-order: sort loop does not store key at order[b]')

    # The summary line keeps the bound snapshot of g_stop_other.
    other_hits = [(s, e, m) for s, e in prnt_stmts if (m := match_statement(
        tokens, s, e, ['const', 'uint64_t', ('v', 'other'), '=', 'g_stop_other', ';'], prnt_env))]
    assert len(other_hits) == 1, 'stop-table-overflow: print_stop_sites() does not snapshot g_stop_other'
    other_decl, other_env = other_hits[0][:2], other_hits[0][2]
    summary_pat = ['fprintf', '(', 'stderr', ',', STOP_SUMMARY_FORMAT, ',', ('v', 'n'), ',', 'static_cast',
                   '<', 'unsigned', 'long', 'long', '>', '(', ('v', 'other'), ')', ')', ';']
    summary_hits = [(s, e) for s, e in prnt_stmts if match_statement(tokens, s, e, summary_pat, other_env)]
    assert len(summary_hits) == 1, (
        'stop-table-overflow: summary line does not print the bound snapshot of g_stop_other')
    sum_s, sum_e = summary_hits[0]

    # The row loop: cover all n selected sites, bind copy[order[i]], and print the four fields in order.
    row_head = ['for', '(', 'unsigned', ('v', 'i'), '=', '0', ';', ('v', 'i'), '<', ('v', 'n'), ';', '++', ('v', 'i'), ')']
    row_env = match_at(tokens, row_head, row_loop[0], prnt_env)
    assert row_env, 'stop-site-print: row loop does not iterate over all selected stop sites'
    row_stmts = body_statements(tokens, row_loop[0] + len(row_head))
    assert len(row_stmts) == 2, 'stop-site-print: row loop does not bind and print each selected site'
    row_site = match_statement(
        tokens, row_stmts[0][0], row_stmts[0][1],
        ['const', 'StopSite', '&', ('v', 'site'), '=', ('v', 'copy'), '[', ('v', 'order'), '[', ('v', 'i'), ']', ']', ';'],
        row_env)
    assert row_site, 'stop-site-print: row does not read copy[order[i]]'
    row_print = ['fprintf', '(', 'stderr', ',', STOP_ROW_FORMAT, ',',
                 ('v', 'site'), '.', 'address', ',',
                 'stop_name', '(', ('v', 'site'), '.', 'reason', ')', ',',
                 ('v', 'site'), '.', 'events', ',',
                 'static_cast', '<', 'unsigned', 'long', 'long', '>', '(', ('v', 'site'), '.', 'count', ')', ')', ';']
    assert match_statement(tokens, row_stmts[1][0], row_stmts[1][1], row_print, row_site), (
        f'stop-site-print: the row does not print {STOP_ROW_LABELS} of {STOP_SITE_FIELDS} in order')

    pipeline = [copy_decl, copy_loop, select_loop, sort_loop, row_loop, (sum_s, sum_e)]
    assert all(a[1] <= b[0] for a, b in zip(pipeline, pipeline[1:])), (
        'stop-site-path: print_stop_sites() does not copy, select, sort, print the rows and then print '
        'the summary, in that order')
    assert other_decl[1] <= sum_s, 'stop-site-path: the summary of print_stop_sites() prints before its snapshot of g_stop_other'
    assert decls['order'][0][1] <= select_loop[0] and decls['n'][0][1] <= select_loop[0], (
        'stop-site-path: the order and the count of print_stop_sites() are declared after the selection')
    prnt_sites = set(pipeline) | {other_decl} | set(decls['order']) | set(decls['n'])
    prnt_tracked = {'stop_log', 'g_stop_sites', 'g_stop_other', prnt_env['copy'], prnt_env['order'], prnt_env['n'],
                    other_env['other'], copy_env['i'], select_env['i'], sort_env['a'], key_env['key'],
                    b_env['b'], row_env['i'], row_site['site']}
    for s, e in prnt_stmts:
        if (s, e) not in prnt_sites:
            assert_inert(tokens, s, e, prnt_tracked, tag, what)

    # The table and the overflow count have no accessor outside the listed statements.
    table_sites = [
        (sites_at, sites_at + len(sites_pat)),
        (other_at, other_at + len(other_pat)),
        scan_decl,
        ins_stmt,
        copy_loop,
        other_decl,
    ]
    for i, tok in enumerate(tokens):
        if tok in ('g_stop_sites', 'g_stop_other') and not any(lo <= i < hi for lo, hi in table_sites):
            raise AssertionError(
                f'stop-table-record: {tok} is used outside the listed statements of note_stop() and print_stop_sites()')

    sort_cmp_off = while_head.index('&&') + 1
    sort_op_off = while_head.index('<')
    ctx.names.update({
        'note_ctx': ctx_name, 'note_state': state_name, 'events': events['events'],
        'free': free['free'], 'scan_i': scan_env['i'], 'scan_site': site_env['site'],
        'copy': prnt_env['copy'], 'order': prnt_env['order'], 'n': prnt_env['n'],
        'other': other_env['other'], 'copy_i': copy_env['i'], 'select_i': select_env['i'], 'sort_a': sort_env['a'],
        'sort_key': key_env['key'], 'sort_b': b_env['b'], 'row_i': row_env['i'],
        'row_site': row_site['site'],
    })
    ctx.ranges.update({
        'stop_sites_decl': (sites_at, sites_at + len(sites_pat)),
        'stop_site_count_type': (struct_stmts[3][0], struct_stmts[3][0] + 1),
        'note_stop_fn': note_fn,
        'note_open': (note_range[0] - 1, note_range[0]),
        'note_events_decl': events_decl,
        'note_free_decl': free_decl,
        'note_scan_loop': scan_decl,
        'note_free_if': count_body[0],
        'note_key_eq_addr': (else_at + key_head.index('=='), else_at + key_head.index('==') + 1),
        'note_repeat_inc': hit_stmts[0],
        'note_hit_return': hit_stmts[-1],
        'note_insert_cap': (ins_stmt[0] + insert_head.index(('num', 'cap')), ins_stmt[0] + insert_head.index(('num', 'cap')) + 1),
        'note_insert_record': (ins_body[0][0] + ins_assign_pat.index('StopSite'), ins_body[0][1] - 1),
        'note_insert_else': (else_pos, ins_stmt[1]),
        'note_insert_stmt': ins_stmt,
        'print_stop_fn': prnt_fn,
        'print_open': (prnt_range[0] - 1, prnt_range[0]),
        'print_copy_stmt': copy_body[0],
        'print_order_decl': decls['order'][0],
        'print_n_decl': decls['n'][0],
        'print_select_if': select_stmt,
        'print_sort_cmp': (sort_stmts[2][0] + sort_cmp_off, sort_stmts[2][0] + len(while_head) - 1),
        'print_sort_op': (sort_stmts[2][0] + sort_op_off, sort_stmts[2][0] + sort_op_off + 1),
        'print_sort_shift': shift_stmts[0],
        'print_row_loop': row_loop,
        'print_row_head': (row_loop[0], row_loop[0] + len(row_head)),
        'print_row_site_decl': row_stmts[0],
        'print_row_print_stmt': row_stmts[1],
        'print_row_format': (row_stmts[1][0] + row_print.index(STOP_ROW_FORMAT), row_stmts[1][0] + row_print.index(STOP_ROW_FORMAT) + 1),
        'print_summary_stmt': (sum_s, sum_e),
        'print_summary_other': (sum_s + summary_pat.index(('v', 'other')), sum_s + summary_pat.index(('v', 'other')) + 1),
    })
    assert ctx.text('print_sort_op') == '<', (
        f'stop-site-order: print_sort_op selected {ctx.text("print_sort_op")!r}, not "<"')


RAN_PARAM_SPECS = (
    (['const', 'spu_context', '*'], 'ctx'),
    (['const', 'MotorstormPvsState', '&'], 'state'),
)


def inspect_pvs_stop_log(source):
    """Audit pvs_kernel_adapter.cpp and return (capacity, StopLogAudit) with bound names and spans."""
    lexed = lex_cpp(source)
    directives, pp_indices = scan_preprocessor(lexed)
    assert_preprocessor(directives)
    tokens, spans = code_tokens_from_lexed(lexed, pp_indices)
    flat = namespace_flat(tokens)
    assert_no_namespace_injection(tokens)
    ctx = StopLogAudit(source, tokens, spans, flat)
    assert_stop_log(ctx)

    # report(): the guarded print_stop_sites() is a direct statement of the counters line branch.
    tag = 'print-stop-sites-guard'
    report_body, _, report_fn, _ = one_free_definition(
        tokens, flat, ['void'], 'report', [], tag, 'void report()')
    branches = []
    for s, _ in statements(tokens, report_body[0], report_body[1]):
        core = skip_labels(tokens, s)
        if tokens[core] != 'if':
            continue
        cond, block = if_header(tokens, core)
        if tokens[block:block + 1] == ['{'] and any(
                is_counters_line(tokens, cs, ce)
                for cs, ce in statements(tokens, block + 1, match_brace(tokens, block) - 1)):
            branches.append((core, cond, block))
    assert len(branches) == 1, f'{tag}: report() does not have one counters line branch'
    report_branch, report_cond, report_block = branches[0]
    assert not is_always_false(report_cond), f'{tag}: the counters line branch of report() never runs'
    report_block_end = match_brace(tokens, report_block)
    print_stmt, print_call = guarded_call(
        tokens, flat, 'print_stop_sites', [], report_body, report_block, tag, 'the counters line branch of report()')
    lines = [line for line in statements(tokens, report_block + 1, report_block_end - 1)
             if is_counters_line(tokens, *line)]
    assert len(lines) == 1 and lines[0][1] <= print_stmt[0], (
        f'{tag}: the stop sites of report() do not print below the counters line')
    assert_no_jumps_before(tokens, statements(tokens, report_body[0], report_body[1]), report_branch, tag,
                           'the counters line branch of report()')
    assert_no_jumps_before(tokens, body_statements(tokens, report_block), print_stmt[0], tag,
                           'the guarded print_stop_sites() call')

    # ran(): the guarded note_stop() is a direct statement of the stop exit branch.
    tag = 'note-stop-guard'
    ran_body, ran_names, ran_fn, ran_name_idx = one_free_definition(
        tokens, flat, ['void'], 'ran', RAN_PARAM_SPECS, tag, 'void ran(const spu_context*, const MotorstormPvsState&)')
    assert ran_names.get('ctx') and ran_names.get('state'), (
        f'{tag}: ran() does not bind its context and state parameters')
    branch_pat = ['if', '(', ran_names['state'], '.', 'exit_kind', '==', 'MOTORSTORM_PVS_EXIT_STOP', ')']
    branch_hits = find_tokens(tokens, branch_pat, start=ran_body[0], stop=ran_body[1])
    assert len(branch_hits) == 1, f'{tag}: ran() does not have one stop exit branch'
    branch = branch_hits[0][0]
    assert any(s <= branch < e and skip_labels(tokens, s) == branch
               for s, e in statements(tokens, ran_body[0], ran_body[1])), (
        f'{tag}: the stop branch of ran() is not a direct statement of ran()')
    ran_then = branch + len(branch_pat)
    branch_end = statement_end(tokens, ran_then)
    note_stmt, note_call = guarded_call(
        tokens, flat, 'note_stop', [['*', ran_names['ctx']], [ran_names['state']]],
        ran_body, ran_then, tag, 'the stop branch of ran()')
    assert_no_jumps_before(tokens, statements(tokens, ran_body[0], ran_body[1]), branch, tag,
                           'the stop branch of ran()')
    assert_no_jumps_before(tokens, body_statements(tokens, ran_then), note_stmt[0], tag,
                           'the guarded note_stop() call')

    # The switch has two reads only: the guards of the two calls. Each other occurrence of the name
    # outside its declaration is a local, a macro or a read that reaches no listed site.
    guards = {note_stmt[0] + GUARD.index('stop_log'), print_stmt[0] + GUARD.index('stop_log')}
    assert all(i in guards or is_declaration(tokens, flat, i)
               for i, tok in enumerate(tokens) if tok == 'stop_log'), (
        'stop-log-binding: stop_log() has a local declaration or a use outside its two guards')

    caps = [env['cap'] for _, env in find_tokens(
        tokens, ['StopSite', 'g_stop_sites', '[', ('num', 'cap'), ']', '=', '{', '}'])]
    assert len(caps) == 1 and caps[0].isdigit() and int(caps[0]) > 0, (
        'stop-table-capacity: g_stop_sites does not declare a fixed positive capacity')
    capacity = int(caps[0])
    ctx.capacity = capacity
    assert_stop_table(ctx, capacity)

    ctx.names.update({'ran_ctx': ran_names['ctx'], 'ran_state': ran_names['state']})
    ctx.ranges.update({
        'ran_fn': ran_fn,
        'ran_name': (ran_name_idx, ran_name_idx + 1),
        'ran_open': (ran_body[0] - 1, ran_body[0]),
        'ran_stop_branch': (branch, branch_end),
        'ran_note_stmt': note_stmt,
        'ran_note_call': note_call,
        'report_fn': report_fn,
        'report_open': (report_body[0] - 1, report_body[0]),
        'report_close': (report_fn[1] - 1, report_fn[1]),
        'report_branch_cond': (report_block - 1 - len(report_cond), report_block - 1),
        'report_print_stmt': print_stmt,
        'report_print_call': print_call,
    })
    return capacity, ctx


def audit_pvs_stop_log(source):
    """Audit the MS_NATIVE_PVS_STOP_LOG switch and stop table in pvs_kernel_adapter.cpp.

    Returns the fixed stop-table capacity.
    """
    capacity, _ = inspect_pvs_stop_log(source)
    return capacity


# Negative controls: each entry is (expected_tag, edit_builder(ctx)) built from audited token spans
# and bound local names, so every control works even after harmless local renames or comments.
PVS_STOP_LOG_MUTANTS = {
    'stop-log-wrong-env': ('stop-log-env', lambda c: [c.sub('stop_log_env_lit', '"MS_NATIVE_PVS_LOG"')]),
    'stop-log-default-on': ('stop-log-exact-1', lambda c: [
        c.sub('stop_log_return', f'return !{c.names["text"]} || !std::strcmp({c.names["text"]}, "1") ? 1u : 0u;')]),
    'stop-log-any-nonempty': ('stop-log-exact-1', lambda c: [
        c.sub('stop_log_return', f'return {c.names["text"]} && *{c.names["text"]} ? 1u : 0u;')]),
    'inverted-switch-values': ('stop-log-exact-1', lambda c: [
        c.sub('stop_log_return', f'return {c.names["text"]} && !std::strcmp({c.names["text"]}, "1") ? 0u : 1u;')]),
    'switch-trailing-or-true': ('stop-log-exact-1', lambda c: [
        c.sub('stop_log_return', f'return {c.names["text"]} && !std::strcmp({c.names["text"]}, "1") || true ? 1u : 0u;')]),
    'early-return-disables-log': ('stop-log-reach', lambda c: [
        c.after('stop_log_open', '\n    return 0;\n    // Keep the original body after this return.')]),
    'return-inside-initializer': ('stop-log-reach', lambda c: [
        c.before('stop_log_env_decl', 'return 0u;\n        ')]),
    'stop-log-mutates-env-local': ('stop-log-reach', lambda c: [
        c.after('stop_log_env_decl', f'\n        {c.names["text"]} = nullptr;')]),
    'stop-log-braced-early-return': ('stop-log-reach', lambda c: [
        c.after('stop_log_open', '\n    { return 0u; }')]),
    'spliced-block-comment-early-return': ('stop-log-reach', lambda c: [
        c.after('stop_log_open', '\n    /* hide *\\\n/ return 0u; /* end */')]),
    'uninvoked-env-lambda': ('stop-log-reach', lambda c: [
        c.sub('stop_log_cache',
              f'static const uint32_t {c.names["on"]} = [] {{\n'
              f'        auto unused = [] {{\n'
              f'            {c.text("stop_log_env_decl")}\n'
              f'            {c.text("stop_log_return")}\n'
              f'        }};\n        return 0u;\n    }}();')]),
    'unused-env-local-class': ('stop-log-reach', lambda c: [
        c.sub('stop_log_cache',
              f'static const uint32_t {c.names["on"]} = [] {{\n'
              f'        struct Unused {{ static uint32_t read() {{\n'
              f'            {c.text("stop_log_env_decl")}\n'
              f'            {c.text("stop_log_return")}\n'
              f'        }}}};\n        return 0u;\n    }}();')]),
    'wrong-stop-log-function': ('stop-log-reach', lambda c: [
        c.sub('stop_log_fn',
              f'unsigned stop_log() {{ return 0; }}\nstruct UnusedSwitch {{\n    {c.text("stop_log_fn")}\n}};')]),
    'named-ns-stop-log-default-arg': ('stop-log-reach', lambda c: [
        c.sub('stop_log_fn',
              f'uint32_t stop_log(int = 0) {{ return 0; }}\nnamespace dead {{\n{c.text("stop_log_fn")}\n}}\n')]),
    'namespace-lambda-shadows-stop-log': ('stop-log-reach', lambda c: [
        c.sub('stop_log_fn',
              f'const auto stop_log = [] {{ return 0u; }};\nnamespace dead {{\n{c.text("stop_log_fn")}\n}}\n')]),
    'direct-init-shadows-stop-log': ('stop-log-reach', lambda c: [
        c.sub('stop_log_fn',
              f'const auto stop_log([] {{ return 0u; }});\nnamespace dead {{\n{c.text("stop_log_fn")}\n}}\n')]),
    'inline-namespace-injects-stop-log': ('stop-log-binding', lambda c: [
        c.before('stop_log_fn', 'inline namespace dead { uint32_t dead_fn() { return 0; } }\n')]),
    'note-stop-unguarded': ('note-stop-guard', lambda c: [c.sub('ran_note_stmt', c.text('ran_note_call'))]),
    'note-stop-outside-stop': ('note-stop-guard', lambda c: [
        c.sub('ran_note_stmt', ''),
        c.after('ran_stop_branch', f'\n    {c.text("ran_note_stmt")}'),
    ]),
    'disabled-stop-collection': ('note-stop-guard', lambda c: [
        c.sub('ran_note_stmt', f'if (false) {{ {c.text("ran_note_stmt")} }}')]),
    'hex-zero-hides-note': ('note-stop-guard', lambda c: [
        c.sub('ran_note_stmt', f'if (0x0) {{\n            {c.text("ran_note_stmt")}\n        }}')]),
    'contradictory-else-if-note': ('note-stop-guard', lambda c: [
        c.sub('ran_note_stmt', f'if (stop_log()) {{}} else {c.text("ran_note_stmt")}')]),
    'continued-comment-hides-note': ('note-stop-guard', lambda c: [
        c.sub('ran_note_stmt',
              f'// removed call \\\n        if (stop_log()) note_stop(*{c.names["ran_ctx"]}, {c.names["ran_state"]});\n')]),
    'return-before-note': ('note-stop-guard', lambda c: [c.after('ran_open', '\n    return;')]),
    'ran-braced-early-return': ('note-stop-guard', lambda c: [c.after('ran_open', '\n    { return; }')]),
    'uninvoked-note-lambda': ('note-stop-guard', lambda c: [
        c.sub('ran_note_stmt', f'auto unused = [&] {{ {c.text("ran_note_stmt")} }};')]),
    'note-branch-in-other-function': ('note-stop-guard', lambda c: [
        c.before('ran_fn', 'void ran(const spu_context*, const MotorstormPvsState&) {}\n'),
        c.sub('ran_name', 'unused_ran'),
    ]),
    'named-ns-ran-default-arg': ('note-stop-guard', lambda c: [
        c.sub('ran_fn',
              f'void ran(const spu_context*, const MotorstormPvsState&, int = 0) {{}}\n'
              f'namespace dead {{\n{c.text("ran_fn")}\n}}\n')]),
    'while-false-hides-note': ('note-stop-guard', lambda c: [
        c.sub('ran_note_stmt', f'while (false) {{ {c.text("ran_note_stmt")} }}')]),
    'constexpr-false-hides-note': ('note-stop-guard', lambda c: [
        c.sub('ran_note_stmt', f'if constexpr (false) {{ {c.text("ran_note_stmt")} }}')]),
    'parenthesized-false-hides-note': ('note-stop-guard', lambda c: [
        c.sub('ran_note_stmt', f'if ((false)) {{ {c.text("ran_note_stmt")} }}')]),
    'extra-parenthesized-note-call': ('note-stop-guard', lambda c: [
        c.after('ran_note_stmt', f'\n        (note_stop)(*{c.names["ran_ctx"]}, {c.names["ran_state"]});')]),
    'wrong-note-arguments': ('note-stop-guard', lambda c: [
        c.sub('ran_note_call', f'note_stop(*{c.names["ran_ctx"]}, MotorstormPvsState{{}});')]),
    'note-stop-early-return': ('note-stop-path', lambda c: [c.after('note_open', '\n    return;')]),
    'note-stop-repeat-missing-return': ('note-stop-path', lambda c: [c.sub('note_hit_return', '')]),
    'note-stop-repeat-undoes-count': ('note-stop-path', lambda c: [
        c.before('note_hit_return', f'--g_stop_sites[{c.names["scan_i"]}].count;\n            ')]),
    'note-stop-insert-before-scan': ('note-stop-path', lambda c: [
        c.after('note_free_decl', f'\n    {c.text("note_insert_stmt")}'),
        c.sub('note_insert_stmt', ''),
    ]),
    'print-stop-sites-unguarded': ('print-stop-sites-guard', lambda c: [
        c.sub('report_print_stmt', c.text('report_print_call'))]),
    'print-stop-sites-extra-call': ('print-stop-sites-guard', lambda c: [
        c.before('report_close', '\n    print_stop_sites();\n')]),
    'disabled-stop-printing': ('print-stop-sites-guard', lambda c: [
        c.sub('report_print_stmt', f'if (false) {{ {c.text("report_print_stmt")} }}')]),
    'return-before-print': ('print-stop-sites-guard', lambda c: [c.after('report_open', '\n    return;')]),
    'report-conditional-early-return': ('print-stop-sites-guard', lambda c: [
        c.after('report_open', '\n    if (true) return;')]),
    'report-hex-zero-condition': ('print-stop-sites-guard', lambda c: [c.sub('report_branch_cond', '0x0')]),
    'report-binary-zero-condition': ('print-stop-sites-guard', lambda c: [c.sub('report_branch_cond', '0b0')]),
    'report-ll-zero-condition': ('print-stop-sites-guard', lambda c: [c.sub('report_branch_cond', '0LL')]),
    'report-octal-zero-condition': ('print-stop-sites-guard', lambda c: [c.sub('report_branch_cond', '00')]),
    'report-sep-zero-condition': ('print-stop-sites-guard', lambda c: [c.sub('report_branch_cond', "0'0")]),
    'report-float-zero-condition': ('print-stop-sites-guard', lambda c: [c.sub('report_branch_cond', '0.0')]),
    'report-false-comparison-condition': ('print-stop-sites-guard', lambda c: [c.sub('report_branch_cond', '1 == 2')]),
    'uninvoked-print-lambda': ('print-stop-sites-guard', lambda c: [
        c.sub('report_print_stmt', f'auto unused = [] {{ {c.text("report_print_stmt")} }};')]),
    'unused-print-local-class': ('print-stop-sites-guard', lambda c: [
        c.sub('report_print_stmt', f'struct Unused {{ static void emit() {{ {c.text("report_print_stmt")} }} }};')]),
    'print-stop-sites-early-return': ('stop-site-path', lambda c: [c.after('print_open', '\n    return;')]),
    'print-stop-sites-zeros-n': ('stop-site-path', lambda c: [
        c.before('print_row_loop', f'{c.names["n"]} = 0;\n    ')]),
    'print-stop-sites-summary-before-select': ('stop-site-path', lambda c: [
        c.after('print_n_decl', f'\n    {c.text("print_summary_stmt")}'),
        c.sub('print_summary_stmt', ''),
    ]),
    'constant-guard-macro': ('stop-log-binding', lambda c: [c.after('stop_log_fn', '\n#define stop_log() 0\n')]),
    'define-local-on-zero': ('stop-log-binding', lambda c: [
        c.sub('stop_log_return_fn',
              f'\n#define {c.names["on"]} 0u\n    {c.text("stop_log_return_fn")}\n#undef {c.names["on"]}\n')]),
    'define-local-other-zero': ('stop-log-binding', lambda c: [
        c.sub('print_summary_stmt',
              f'\n#define {c.names["other"]} 0\n    {c.text("print_summary_stmt")}\n#undef {c.names["other"]}\n')]),
    'spliced-digraph-define': ('stop-log-binding', lambda c: [
        c.after('stop_log_fn', '\n%\\\n:define stop_log() 0\n')]),
    'constant-guard-local': ('stop-log-binding', lambda c: [
        c.before('report_print_stmt', 'const auto stop_log = [] { return true; };\n        ')]),
    'preprocessor-disables-note': ('stop-log-binding', lambda c: [
        c.sub('ran_note_stmt', f'\n#if 0\n        {c.text("ran_note_stmt")}\n#endif\n')]),
    'stop-table-unbounded': ('stop-table-capacity', lambda c: [
        c.sub('stop_sites_decl', 'std::vector<StopSite> g_stop_sites;')]),
    'stop-table-capacity-mismatch': ('stop-table-capacity', lambda c: [
        c.sub('note_insert_cap', str(c.capacity * 2))]),
    'stop-overflow-dropped': ('stop-table-overflow', lambda c: [c.sub('note_insert_else', 'else {}')]),
    'overflow-else-not-insert-else': ('stop-table-overflow', lambda c: [
        c.sub('note_insert_else', 'if (true) {} else ++g_stop_other;')]),
    'stop-summary-no-other': ('stop-table-overflow', lambda c: [
        c.sub('print_summary_stmt', f'fprintf(stderr, "[native-pvs] stop sites=%u\\n", {c.names["n"]});')]),
    'summary-other-is-zero': ('stop-table-overflow', lambda c: [c.sub('print_summary_other', '0')]),
    'wrong-record-field-order': ('stop-table-record', lambda c: [
        c.sub('note_insert_record',
              f'StopSite{{{c.names["note_state"]}.stop_reason, {c.names["note_state"]}.bail_pc, '
              f'{c.names["events"]}, 1}}')]),
    'missing-record-update': ('stop-table-record', lambda c: [c.sub('note_repeat_inc', '(void)0;')]),
    'repeat-key-wrong': ('stop-table-record', lambda c: [c.sub('note_key_eq_addr', '!=')]),
    'repeat-updates-wrong-slot': ('stop-table-record', lambda c: [
        c.sub('note_repeat_inc', '++g_stop_sites[0].count;')]),
    'free-slot-never-selected': ('stop-table-record', lambda c: [c.sub('note_free_if', '(void)0;')]),
    'copy-erases-table': ('stop-table-record', lambda c: [
        c.sub('print_copy_stmt', f'{c.names["copy"]}[{c.names["copy_i"]}] = {{}};')]),
    'record-count-narrowed': ('stop-table-record', lambda c: [c.sub('stop_site_count_type', 'uint32_t')]),
    'removed-site-print': ('stop-site-print', lambda c: [c.sub('print_row_print_stmt', '')]),
    'wrong-print-field-order': ('stop-site-print', lambda c: [
        c.sub('print_row_print_stmt',
              f'fprintf(stderr, {STOP_ROW_FORMAT}, {c.names["row_site"]}.events, '
              f'stop_name({c.names["row_site"]}.reason), {c.names["row_site"]}.address, '
              f'static_cast<unsigned long long>({c.names["row_site"]}.count));')]),
    'row-uses-first-site': ('stop-site-print', lambda c: [
        c.sub('print_row_site_decl', f'const StopSite& {c.names["row_site"]} = {c.names["copy"]}[0];')]),
    'row-never-runs': ('stop-site-print', lambda c: [
        c.sub('print_row_head', f'for (unsigned {c.names["row_i"]} = 0; false; ++{c.names["row_i"]})')]),
    'reversed-sort-comparison': ('stop-site-order', lambda c: [c.sub('print_sort_op', '>')]),
    'sort-reverses-operands': ('stop-site-order', lambda c: [
        c.sub('print_sort_cmp',
              f'{c.names["copy"]}[{c.names["sort_key"]}].count < '
              f'{c.names["copy"]}[{c.names["order"]}[{c.names["sort_b"]} - 1]].count')]),
    'sort-drops-move': ('stop-site-order', lambda c: [c.sub('print_sort_shift', '(void)0;')]),
}


def overload_snippet(ctx):
    """Return a harmless stop_log overload signature not already declared in ctx."""
    if free_definitions(ctx.tokens, ctx.flat, ['uint32_t'], 'stop_log', [(['int'], None)]):
        return '\nuint32_t stop_log(int, int) { return 0; }\n'
    return '\nuint32_t stop_log(int) { return 0; }\n'


def collapse_whitespace(text):
    """Format a multi-line C++ statement onto one line for the single-line stop-branch control."""
    return ' '.join(strip_cpp_comments(text).split())


def split_order_n_edits(c):
    """Emit split `order` and `n` declarations whether the source combines or splits them."""
    if c.ranges['print_order_decl'] == c.ranges['print_n_decl']:
        return [c.sub('print_order_decl',
                      f'unsigned {c.names["order"]}[{c.capacity}];\n    unsigned {c.names["n"]} = 0;')]
    return [c.sub('print_order_decl', f'unsigned {c.names["order"]}[{c.capacity}];'),
            c.sub('print_n_decl', f'unsigned {c.names["n"]} = 0;')]


# Harmless edits of the adapter: local renames, whitespace, comments, digraphs, line splices,
# overloads, braced branches, split declarations, and literals. Each runs through both the direct
# audit and all negative controls.
PVS_STOP_LOG_POSITIVE = {
    'raw-line-comment-in-literal': lambda c: [
        c.before('stop_log_env_decl',
                 f'const char* {unused_ident(c, "raw_line")} = R"tag(raw " // literal\nend)tag";\n        ')],
    'raw-block-comment-in-literal': lambda c: [
        c.before('stop_log_env_decl',
                 f'const char* {unused_ident(c, "raw_block")} = R"tag(raw " /* literal */ end)tag";\n        ')],
    'raw-brace-in-stop-log': lambda c: [
        c.after('stop_log_open',
                f'\n    const char* {unused_ident(c, "raw_brace")} = R"tag(raw " }} )tag";')],
    'rename-env-local': lambda c: c.rename_in(
        'stop_log_fn', c.names['text'], fresh_name(c.names['text'], 'env_value')),
    'rename-free-local': lambda c: c.rename_in(
        'note_stop_fn', c.names['free'], fresh_name(c.names['free'], 'free_slot')),
    'comment-in-env-declaration': lambda c: [c.before('stop_log_env_var', '/* name */ ')],
    'split-note-stop-guard': lambda c: [
        c.sub('ran_note_stmt',
              f'if (stop_log())\n\n            note_stop(*{c.names["ran_ctx"]}, {c.names["ran_state"]});')],
    'braced-note-stop-guard': lambda c: [
        c.sub('ran_note_stmt',
              f'if (stop_log()) {{\n            note_stop(*{c.names["ran_ctx"]}, {c.names["ran_state"]});\n        }}')],
    'single-line-stop-branch': lambda c: [
        c.sub('ran_stop_branch', collapse_whitespace(c.text('ran_stop_branch')))],
    'literal-mentions-helper': lambda c: [
        c.after('stop_log_fn',
                f'\n[[maybe_unused]] const char* {unused_ident(c, "diagnostic")} = '
                f'"note_stop("; // keeps a }} and a // inside text\n')],
    'blank-line-before-env-declaration': lambda c: [c.before('stop_log_env_decl', '\n\n        ')],
    'valid-line-splice': lambda c: [c.sub('stop_log_getenv', 'get\\\nenv')],
    'spliced-scope-operator': lambda c: [c.sub('stop_log_colons', ':\\\n:')],
    'spliced-block-comment-close': lambda c: [c.before('report_print_stmt', '/* note *\\\n/ ')],
    'valid-digraph-braces': lambda c: c.replace_tokens_in('stop_log_fn', {'{': '<%', '}': '%>'}),
    'harmless-stop-log-overload': lambda c: [c.after('stop_log_fn', overload_snippet(c))],
    'lambda-empty-parens': lambda c: [c.sub('stop_log_lambda_head', '[]()')],
    'const-pointer-env-local': lambda c: [c.sub('stop_log_env_type', 'const char* const')],
    'renamed-scan-local': lambda c: c.rename_in(
        'note_scan_loop', c.names['scan_i'], fresh_name(c.names['scan_i'], 'slot')),
    'renamed-site-reference': lambda c: c.rename_in(
        'print_row_loop', c.names['row_site'], fresh_name(c.names['row_site'], 'row')),
    'renamed-events-local': lambda c: c.rename_in(
        'note_stop_fn', c.names['events'], fresh_name(c.names['events'], 'pending')),
    'renamed-other-local': lambda c: c.rename_in(
        'print_stop_fn', c.names['other'], fresh_name(c.names['other'], 'overflow_count')),
    'braced-free-slot-if': lambda c: [
        c.sub('note_free_if',
              f'if ({c.names["scan_i"]} < {c.names["free"]}) {{ {c.names["free"]} = {c.names["scan_i"]}; }}')],
    'braced-insert-if-else': lambda c: [
        c.sub('note_insert_stmt',
              f'if ({c.names["free"]} < {c.capacity}) {{\n'
              f'        g_stop_sites[{c.names["free"]}] = {c.text("note_insert_record")};\n'
              f'    }} else {{\n'
              f'        ++g_stop_other;\n'
              f'    }}')],
    'braced-select-if': lambda c: [
        c.sub('print_select_if',
              f'if ({c.names["copy"]}[{c.names["select_i"]}].count) {{\n'
              f'            {c.names["order"]}[{c.names["n"]}++] = {c.names["select_i"]};\n'
              f'        }}')],
    'split-order-and-n-decl': split_order_n_edits,
    'adjacent-row-format-literals': lambda c: [c.sub('print_row_format', SPLIT_ROW_FORMAT)],
    'try-catch-before-print': lambda c: [c.before('report_print_stmt', 'try {} catch (...) {}\n        ')],
    'label-before-print': lambda c: [
        c.before('report_print_stmt', f'{unused_ident(c, "emit_stops")}:\n        ')],
    'multi-line-row-arguments': lambda c: [
        c.sub('print_row_print_stmt',
              f'fprintf(stderr, {STOP_ROW_FORMAT},\n'
              f'                {c.names["row_site"]}.address,\n'
              f'                stop_name({c.names["row_site"]}.reason),\n'
              f'                {c.names["row_site"]}.events,\n'
              f'                static_cast<unsigned long long>({c.names["row_site"]}.count));')],
}


def assert_sort_op_mutant(source, ctx):
    """Named self-test check `sort-comparison-operator-span`: print_sort_op binds '<' and the
    reversed-sort-comparison mutant rewrites only '<' to '>'."""
    assert ctx.text('print_sort_op') == '<', (
        f'sort-comparison-operator-span: expected "<", got {ctx.text("print_sort_op")!r}')
    _, build_edits = PVS_STOP_LOG_MUTANTS['reversed-sort-comparison']
    mutated = apply_edits(source, build_edits(ctx))
    tokens = code_tokens(mutated)
    want = [
        ctx.names['copy'], '[', ctx.names['order'], '[', ctx.names['sort_b'], '-', '1', ']', ']', '.', 'count',
        '>', ctx.names['copy'], '[', ctx.names['sort_key'], ']', '.', 'count',
    ]
    assert find_tokens(tokens, want), (
        'sort-comparison-operator-span: reversed-sort-comparison did not produce a valid ">" comparison')


def check_stop_log_mutants(source, ctx, verbose=True):
    """Verify every negative control built from ctx fails with its expected assertion tag."""
    assert_sort_op_mutant(source, ctx)
    for name in sorted(PVS_STOP_LOG_MUTANTS):
        expected, build_edits = PVS_STOP_LOG_MUTANTS[name]
        mutated = apply_edits(source, build_edits(ctx))
        try:
            audit_pvs_stop_log(mutated)
        except AssertionError as error:
            message = str(error)
            assert message.startswith(f'{expected}:'), (
                f'mutant {name} failed wrong assertion: expected {expected}, got {message}')
            if verbose:
                print('PVS_STOP_LOG_MUTANT_REJECTED', name, message)
        else:
            raise AssertionError(f'mutant survived: {name}')


def audit_stop_log():
    """The adapter of the tree passes the stop-log audit, and each control behaves as expected."""
    covered = {spec[0] for spec in PVS_STOP_LOG_MUTANTS.values()}
    assert covered == set(STOP_LOG_ASSERTIONS), (
        f'uncovered stop-log assertions: {set(STOP_LOG_ASSERTIONS) ^ covered}')
    assert_lexer()
    source = ADAPTER.read_text(encoding='utf-8')
    capacity, ctx = inspect_pvs_stop_log(source)
    check_stop_log_mutants(source, ctx, verbose=True)
    for name in sorted(PVS_STOP_LOG_POSITIVE):
        edited = apply_edits(source, PVS_STOP_LOG_POSITIVE[name](ctx))
        pos_cap, pos_ctx = inspect_pvs_stop_log(edited)
        assert pos_cap == capacity, f'positive {name}: capacity {pos_cap} != {capacity}'
        check_stop_log_mutants(edited, pos_ctx, verbose=False)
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
