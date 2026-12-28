"""Generate the launcher switch inventory page from the source scan.

Flags: the long options of the argparse add_argument calls under scripts/, read
from the ast call nodes, plus the negative option of BooleanOptionalAction, the
options that a loop over a literal name list builds, and the automatic --help.
Environment switches: the literal environment names read in the C, C++ and
Objective-C source of src/ and vendor/ps3recomp/, including the local wrapper
functions and macros that hand their name parameter to getenv, directly or
through another such reader, plus the literal os.environ reads of the vendor
Python tools and of the host build scripts. The page lists what the scan finds;
it is a source inventory, not a proven complete reference.

The scan reads tracked source text only. It takes the file list from
`git ls-files`, selects the file type before it reads, and skips a path where
the working tree holds a link in the file itself or in one of its parent
directories. It stops on a read failure of a selected file. It never opens an
ignored or untracked file, never imports a scanned file, and never prints a key.

Default mode writes docs/reference/SWITCHES.md. --check compares the page with
the scan, prints the first 20 different lines, and exits 1 on any difference.
Source-audit CI runs --check, so a changed switch requires a regenerated page.
The page prints no line numbers: rows sort by name, so a merge of main moves
no row, and two changes that add different switches do not conflict in the page.

Run: python scripts/list_switches.py [--check]
"""
import argparse
import ast
import os
import re
import stat
import subprocess
from pathlib import Path
from typing import NoReturn

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / 'docs' / 'reference' / 'SWITCHES.md'
PAGE_REL = PAGE.relative_to(ROOT).as_posix()
FLAG_ROOT = 'scripts'
ENV_ROOTS = ('src', 'vendor/ps3recomp')
TOOL_ROOT = 'vendor/ps3recomp/tools'
DOC_ROOT = 'docs'
FLAG_SUFFIXES = ('.py',)
CF_SUFFIXES = ('.c', '.h', '.cpp', '.hpp', '.inl', '.inc', '.m', '.mm')
DOC_SUFFIXES = ('.md',)
MAX_HELP = 240

# Token characters for the documentation lookup. '.' and '-' count as token
# characters, so a name inside a file name or inside a longer name is no match.
# A terminal '.' is the one exception: see `token_hit`.
TOKEN_CHARS = set('abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-.')
ENV_NAME = re.compile(r'[A-Z][A-Z0-9_]{1,62}')
WINDOWS_NAME = re.compile(r'[A-Z][A-Za-z0-9_()]{1,62}')
CF_INCLUDE = re.compile(r'^[ \t]*#[ \t]*include[ \t]+"([^"]+)"', re.M)
HEADER_SUFFIXES = ('.h', '.hpp', '.inl', '.inc')
CF_DIRECT_ENV = re.compile(r'\b(?:getenv|std::getenv)\s*\(\s*"([A-Z][A-Z0-9_]{1,62})"')
CF_WINDOWS_ENV = re.compile(r'\bGetEnvironmentVariable[ABW]\s*\(\s*L?"([A-Z][A-Za-z0-9_()]{1,62})"')
CF_CODE_SPAN = re.compile(r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'', re.S)
CF_BRACE = re.compile(r'[{}]')
# The environment readers of the C family. The value is the position of the
# argument that carries the name.
CF_DIRECT_READERS = {'getenv': 0, 'std::getenv': 0, 'GetEnvironmentVariableA': 0,
                     'GetEnvironmentVariableW': 0}
CF_ANY_CALL = re.compile(r'\b([A-Za-z_]\w*(?:::[A-Za-z_]\w*)?)[ \t]*\(')
CF_ARGUMENT_NAME = re.compile(r'[ \t]*([A-Za-z_]\w*)[ \t]*(?:\[[ \t]*[^\]]*\])?[ \t]*')
CF_NAME_ARG = re.compile(r'[ \t]*([A-Za-z_]\w*)[ \t]*')
CF_SUBSCRIPT_ARG = re.compile(r'[ \t]*([A-Za-z_]\w*)[ \t]*\[[ \t]*[^\]]*\][ \t]*')
CF_LITERAL_ARG = re.compile(r'[ \t]*L?"([A-Z][A-Z0-9_()]{1,62})"[ \t]*')
CF_RANGE_FOR = re.compile(r'\bfor[ \t]*\([ \t]*(?:const[ \t]+)?char[ \t]*\*[ \t]*'
                          r'(\w+)[ \t]*:[ \t]*([^)]*)\)')
CF_FUNCTION_DEF = re.compile(r'(?m)^[A-Za-z_][A-Za-z0-9_ \*&]*?\b([A-Za-z_][A-Za-z0-9_]*)\s*\('
                             r'([^;{]*\bconst\s+char\s*\*\s*\w+[^;{]*)\)\s*\{')
CF_MACRO_DEF = re.compile(r'(?m)^[ \t]*#[ \t]*define[ \t]+([A-Za-z_][A-Za-z0-9_]*)'
                         r'[ \t]*(?:\([^()]*\))?[ \t]*')
CF_CONST_OPTION = re.compile(r'(?m)^[ \t]*(?:constexpr|static)[ \t]+const[ \t]+char[ \t]*\*[ \t]*'
                             r'(\w+)[ \t]*=[ \t]*L?"([A-Z][A-Z0-9_]{1,62})"[ \t]*;')
CF_ARRAY_BODY = re.compile(r'(?ms)\bconst[ \t]+char[ \t]*\*[ \t]*(?:const[ \t]*)?(\w+)[ \t]*'
                           r'\[[ \t]*\][ \t]*=[ \t]*\{(?P<body>.*?)\}')
CF_ARRAY_ITEM = re.compile(r'[ \t]*L?"([A-Z][A-Z0-9_()]{1,62})"[ \t]*,?[ \t]*')
CF_KEYWORDS = frozenset(('if', 'while', 'for', 'switch', 'return', 'defined', 'sizeof', 'case', 'do', 'else'))
GIT = ['git', '-c', 'core.quotePath=false', '-C', str(ROOT)]


def fail(message) -> NoReturn:
    raise SystemExit('scripts/list_switches.py: ' + message)


def is_link(path):
    """True for a symlink or a Windows junction. `os.stat` follows both on Windows.

    `os.lstat` keeps the reparse-point attribute of the link itself, so a
    junction reads as a link and never as the directory it points at.
    """
    try:
        info = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(info.st_mode):
        return True
    return os.name == 'nt' and bool(getattr(info, 'st_file_attributes', 0) & 0x400)


def tracked_files(root):
    """Every file that Git tracks below a root, in repository path order."""
    if not (ROOT / root).is_dir():
        fail(f'required scan root is missing: {root}')
    out = subprocess.run(GIT + ['ls-files', '--', root], capture_output=True)
    if out.returncode != 0:
        fail('git ls-files failed for {}: {}'.format(root, out.stderr.decode(errors='replace')))
    return sorted(line for line in out.stdout.decode('utf-8').splitlines() if line)


def below_root(path):
    """True when `path` is inside ROOT, so ROOT itself is never a scan input."""
    try:
        path.relative_to(ROOT)
    except ValueError:
        return False
    return True


def read_tracked(rel, why):
    """Read one selected file as text, or None when a path component is a link.

    Git can list a path that the working tree holds as a symlink or a junction,
    and a parent directory of a tracked file can be such a link too. The scan
    skips both: it never reads through a link, so it cannot leave the repository
    through a directory junction. A path that is gone or undecodable is an error,
    because the scan would otherwise drop rows in silence.
    """
    path = ROOT / rel
    component = path
    while below_root(component):
        if is_link(component):
            return None
        parent = component.parent
        if parent == component:
            break
        component = parent
    if not path.is_file():
        fail(f'{rel}: selected as {why} but it is not a regular file')
    try:
        return path.read_text(encoding='utf-8')
    except (OSError, UnicodeDecodeError) as exc:
        fail(f'{rel}: cannot read as {why}: {exc}')


def clip(text):
    text = ' '.join(text.split())
    return text if len(text) <= MAX_HELP else text[:MAX_HELP - 3] + '...'


# ---------------------------------------------------------------- flags (ast)


def loop_names(tree):
    """Loop variables whose iterable is a literal list or tuple of strings."""
    values = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.For) and isinstance(node.target, ast.Name) \
                and isinstance(node.iter, (ast.Tuple, ast.List)):
            items = [e.value for e in node.iter.elts
                     if isinstance(e, ast.Constant) and isinstance(e.value, str)]
            if items:
                values[node.target.id] = items
    return values


def help_cell(node):
    """The help column text for the `help=` value of one call.

    A plain literal string prints as help. A formatted or computed value prints as its
    source expression with a marker, so a reader cannot mistake the text for the real
    `--help` output of the script. The scan never executes the scanned file, so it
    cannot know the value of an expression.
    """
    if node is None:
        return ''
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return clip(node.value)
    return clip(ast.unparse(node)) + ' (source expression)'


def callee_name(node):
    """The short name of the function or method that a call node calls."""
    if isinstance(node.func, ast.Attribute):
        return node.func.attr
    if isinstance(node.func, ast.Name):
        return node.func.id
    return ''


def boolean_optional(node):
    """True when the call has action=argparse.BooleanOptionalAction.

    Only the `action` keyword is inspected, and only as an AST name or
    attribute. A help text that merely contains the class name is no action, so
    it cannot invent a `--no-` option that the parser does not build.
    """
    for keyword in node.keywords:
        if keyword.arg != 'action':
            continue
        value = keyword.value
        if isinstance(value, ast.Name) and value.id == 'BooleanOptionalAction':
            return True
        if isinstance(value, ast.Attribute) and value.attr == 'BooleanOptionalAction':
            return True
    return False


def option_strings(node, loops):
    """The literal option strings of an add_argument call, and a dynamic flag."""
    names = []
    dynamic = False
    for arg in node.args:
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            names.append(arg.value)
            continue
        if isinstance(arg, ast.BinOp) and isinstance(arg.op, ast.Add) \
                and isinstance(arg.left, ast.Constant) and isinstance(arg.left.value, str) \
                and isinstance(arg.right, ast.Name) and arg.right.id in loops:
            names += [arg.left.value + item for item in loops[arg.right.id]]
            continue
        dynamic = True
    return names, dynamic


def scan_flags():
    """One row per long option, at its first definition in repository path order."""
    rows = {}
    dynamic_calls = 0
    automatic_help = False
    for rel in tracked_files(FLAG_ROOT):
        if not rel.endswith(FLAG_SUFFIXES):
            continue
        text = read_tracked(rel, 'a flag source')
        if text is None:
            continue
        try:
            tree = ast.parse(text)
        except SyntaxError as exc:
            fail(f'{rel}: ast.parse failed: {exc}')
        loops = loop_names(tree)
        # ast.walk has a breadth-first order, so a later nested call can come
        # before an earlier top-level call. Sort by source position: the first
        # row of a name must be its first call in the file.
        calls = sorted((node for node in ast.walk(tree) if isinstance(node, ast.Call)),
                       key=lambda node: (node.lineno, node.col_offset))
        for node in calls:
            name = callee_name(node)
            if name == 'ArgumentParser':
                automatic_help = automatic_help or not any(
                    keyword.arg == 'add_help' and isinstance(keyword.value, ast.Constant)
                    and keyword.value.value is False for keyword in node.keywords)
                continue
            if name != 'add_argument':
                continue
            options, dynamic = option_strings(node, loops)
            dynamic_calls += dynamic
            help_value = help_cell(next((keyword.value for keyword in node.keywords
                                         if keyword.arg == 'help'), None))
            where = rel
            negative = boolean_optional(node)
            for option in options:
                if not option.startswith('--'):
                    continue
                rows.setdefault(option, [option, 'flag', where, help_value, ''])
                if negative:
                    alias = '--no-' + option[2:]
                    rows.setdefault(alias, [alias, 'flag', where, help_value, ''])
    if automatic_help:
        rows.setdefault('--help', ['--help', 'flag', 'argparse (automatic option)',
                                   'show this help message and exit', ''])
    return rows, dynamic_calls


# ------------------------------------------------- environment: C/C++ runtime


def macro_body(text, start):
    """The text of a macro definition, with backslash continuations joined."""
    lines = []
    for line in text[start:].splitlines()[1:]:
        lines.append(line)
        if not line.rstrip().endswith('\\'):
            break
    return '\n'.join(lines)


def split_arguments(text):
    """The text of a call's arguments, split at top-level commas."""
    return [text[start:stop] for start, stop in argument_spans(text, 0, len(text))]


def argument_spans(text, open_paren, stop):
    """The absolute (start, stop) span of each argument of one call."""
    spans = []
    depth = 0
    start = open_paren
    i = open_paren
    while i < stop:
        char = text[i]
        if char == '"':
            i += 1
            while i < stop and text[i] != '"':
                i += 2 if text[i] == '\\' else 1
        elif char in '([{':
            depth += 1
        elif char in ')]}':
            depth -= 1
        elif char == ',' and depth == 0:
            spans.append((start, i))
            start = i + 1
        i += 1
    spans.append((start, stop))
    return spans


def strip_strings_and_comments(text):
    """A copy of `text` where every string, character literal and comment is
    replaced by spaces of the same width.

    Offsets stay valid, so a brace, a call or a name found in the copy sits at
    the same offset in the original. Structural walks use the copy, so a brace
    or a call written inside a string or a comment cannot be read as code.
    """
    parts = []
    last = 0
    for match in CF_CODE_SPAN.finditer(text):
        parts.append(text[last:match.start()])
        parts.append(''.join('\n' if char == '\n' else ' ' for char in match.group(0)))
        last = match.end()
    parts.append(text[last:])
    return ''.join(parts)


def brace_body(code, open_brace):
    """The (start, stop) of the block that the '{' at `open_brace` opens, or None.

    The walk starts at depth one, right after the consumed opening brace, and
    stops when the depth comes back to zero, so a nested block inside the body
    cannot close it. Braces inside a string or a comment do not count.
    """
    depth = 0
    for match in CF_BRACE.finditer(code, open_brace):
        depth += 1 if match.group(0) == '{' else -1
        if depth == 0:
            return (open_brace + 1, match.start())
    return None


def call_argument(code, open_paren, index):
    """The (text, start, stop) of argument `index` of the call at `open_paren`.

    `code` has no string or comment content, so a bracket or a comma written in
    a literal cannot move an argument boundary.
    """
    closing = matching_paren(code, open_paren)
    spans = argument_spans(code, open_paren + 1, closing)
    if index >= len(spans):
        return None
    start, stop = spans[index]
    return (code[start:stop], start, stop)


def macro_definition(code, text, match):
    """The (parameters, body) of the macro defined at `match`, or None.

    The body keeps the line continuations joined, so a `getenv` call on a
    continued line is visible.
    """
    end = code.find('\n', match.start())
    head = code[match.start():end if end > 0 else len(code)]
    params = re.match(r'#[ \t]*define[ \t]+\w+[ \t]*\(([^)]*)\)', head)
    if params is None:
        return None
    return (params.group(1),
            (head + macro_body(code, match.start()),
             text[match.start():end if end > 0 else len(text)] + macro_body(text, match.start())))


def name_list_candidates(code, text, variable):
    """The (offset, name) pairs of a `const char* ...[] = { "NAME", ... }` array.

    Only a name list that a reader really indexes reaches the environment, so the
    caller has already proved that this variable is indexed at a read.
    """
    found = []
    for match in CF_ARRAY_BODY.finditer(code):
        if match.group(1) != variable:
            continue
        # `finditer` with a start position reports offsets relative to the whole
        # string, so no offset of the search range is added.
        for literal in CF_ARRAY_ITEM.finditer(text, match.start('body'), match.end('body')):
            if literal.group(1):
                found.append((literal.start(1), literal.group(1)))
    return found


def literal_list_candidates(text, start, stop):
    """The (offset, name) pairs of the string literals of a brace-enclosed list."""
    return [(match.start(1), match.group(1))
            for match in CF_ARRAY_ITEM.finditer(text, start, stop) if match.group(1)]


def scalar_name_candidate(text, variable):
    """The (offset, name) pair of a `const char* name = "NAME";` constant, or none."""
    for match in CF_CONST_OPTION.finditer(text):
        if match.group(1) == variable:
            return [(match.start(2), match.group(2))]
    return []


def forwarded_parameter(parameters, body, readers):
    """The index of the `const char*` parameter that the body gives to a reader.

    Only such a function is an environment switch reader: a helper that calls
    getenv with its own literal is no wrapper, and a literal in one of its other
    arguments is a label, not a switch name. A body that hands its parameter to
    another recognized reader counts too, so a wrapper of a wrapper reads the
    environment as well. `readers` maps a reader name to the argument position
    that carries the name.
    """
    names = [part.strip().split()[-1].lstrip('*') if part.strip() else ''
             for part in split_arguments(parameters)]
    for match in CF_ANY_CALL.finditer(body):
        position = readers.get(match.group(1))
        if position is None:
            continue
        used = call_argument(body, match.end() - 1, position)
        if used is None:
            continue
        passed = CF_ARGUMENT_NAME.fullmatch(used[0])
        if passed and passed.group(1) in names:
            return names.index(passed.group(1))
    return None


def env_helpers(text, code=None):
    """The functions and macros of this file that read the name they are given.

    A definition counts when its body hands its own `const char*` parameter to
    `getenv`, to a Windows environment read, or to another reader that this file
    recognizes. The second rule is applied until no new reader appears, so a
    wrapper that calls a wrapper of `getenv` is a reader as well.
    """
    if code is None:
        code = strip_strings_and_comments(text)
    readers = dict(CF_DIRECT_READERS)
    helpers = {}
    definitions = []
    for match in CF_MACRO_DEF.finditer(text):
        found = macro_definition(code, text, match)
        if found is not None:
            definitions.append((match.group(1), found[0], found[1][0], found[1][1]))
    for match in CF_FUNCTION_DEF.finditer(text):
        block = brace_body(code, match.end() - 1)
        if block is None:
            continue
        definitions.append((match.group(1), match.group(2),
                            code[block[0]:block[1]], text[block[0]:block[1]]))
    for _ in range(len(definitions) + 1):
        changed = False
        for name, parameters, body, _source in definitions:
            if name in helpers or name in CF_KEYWORDS:
                continue
            if not any(reader in body for reader in readers):
                continue
            index = forwarded_parameter(parameters, body, readers)
            if index is not None:
                helpers[name] = index
                readers[name] = index
                changed = True
        if not changed:
            break
    return helpers


def header_helpers(text, helpers_by_header):
    """The helpers of this file plus the helpers of each header it includes."""
    helpers = env_helpers(text)
    for path in CF_INCLUDE.findall(text):
        for name, index in helpers_by_header.get(path.split('/')[-1], {}).items():
            helpers.setdefault(name, index)
    return helpers


def matching_paren(text, start):
    """The offset of the ')' that closes the '(' at start, or the file end."""
    depth = 0
    i = start
    while i < len(text):
        char = text[i]
        if char == '"':
            i += 1
            while i < len(text) and text[i] != '"':
                i += 2 if text[i] == '\\' else 1
        elif char == '(':
            depth += 1
        elif char == ')':
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return len(text)


def reader_call_sites(code, readers):
    """The (reader, argument text, argument start, argument stop) of every call.

    `readers` maps a reader name to the position of the argument that carries the
    environment name. The argument boundaries come from `code`, so a bracket or a
    comma inside a string or a comment cannot move them.
    """
    sites = []
    for reader, position in readers.items():
        if reader in CF_KEYWORDS:
            continue
        for match in re.finditer(r'\b' + re.escape(reader) + r'[ \t]*\(', code):
            if code[match.end():match.end() + 1] == ';':      # a declaration, not a call
                continue
            found = call_argument(code, match.end() - 1, position)
            if found is not None:
                sites.append((reader, code[found[1]:found[2]], found[1], found[2]))
    return sites


def helper_name_reads(text, helpers):
    """Every literal name given to one of these helpers, with its offset.

    Only the argument that the helper forwards to a reader counts. A literal in
    another argument is a label, as in `spu_lockguard_check(ctx, ea, ls, 64,
    "PUTLLC")`, which reads `SPU_LOCKGUARD` from its own literal instead.
    """
    code = strip_strings_and_comments(text)
    found = []
    for _reader, _argument, start, stop in reader_call_sites(code, helpers):
        literal = CF_LITERAL_ARG.fullmatch(text[start:stop])
        if literal:
            found.append((literal.group(1), start + literal.start(1)))
    return found


def scan_runtime_env():
    """Environment names read in the C, C++ and Objective-C source of the runtime."""
    rows = {}
    sources = {}
    for root in ENV_ROOTS:
        for rel in tracked_files(root):
            if not rel.endswith(CF_SUFFIXES) or rel.startswith(TOOL_ROOT):
                continue
            text = read_tracked(rel, 'a runtime environment reader')
            if text is not None:
                sources[rel] = text
    helpers_by_header = {}
    for rel, text in sources.items():
        if rel.endswith(HEADER_SUFFIXES):
            name = rel.split('/')[-1]
            merged = dict(helpers_by_header.get(name, {}))
            merged.update(env_helpers(text))
            helpers_by_header[name] = merged
    for rel, text in sources.items():
        code = strip_strings_and_comments(text)
        helpers = header_helpers(text, helpers_by_header)
        # One candidate per literal name the file reads, with its source offset.
        # The earliest offset wins, so the row shows the first read in the file,
        # not the first pass that found the name. Repository path order still
        # decides between two files.
        candidates = [(match.start(1), match.group(1)) for match in CF_DIRECT_ENV.finditer(text)]
        candidates += [(match.start(1), match.group(1)) for match in CF_WINDOWS_ENV.finditer(text)]
        readers = dict(CF_DIRECT_READERS)
        readers.update(helpers)
        if readers:
            for _reader, argument, start, stop in reader_call_sites(code, readers):
                literal = CF_LITERAL_ARG.fullmatch(text[start:stop])
                if literal:
                    candidates.append((start + literal.start(1), literal.group(1)))
                    continue
                # A name can also reach a read through a constant or an array.
                # Both count only when this call really consumes that variable:
                # a label that no reader reads is not a switch.
                indexed = CF_SUBSCRIPT_ARG.fullmatch(argument)
                used = None if indexed else CF_NAME_ARG.fullmatch(argument)
                if indexed:
                    candidates += name_list_candidates(code, text, indexed.group(1))
                elif used:
                    candidates += scalar_name_candidate(text, used.group(1))
                    for loop in CF_RANGE_FOR.finditer(code):
                        # A range-for over a name list reads each name of the list.
                        if loop.group(1) != used.group(1):
                            continue
                        start, stop = loop.span(2)
                        if code[start:stop].lstrip().startswith('{'):
                            candidates += literal_list_candidates(text, start, stop)
                        else:
                            candidates += name_list_candidates(code, text, loop.group(2).strip())
        best = {}
        for offset, name in candidates:
            if ENV_NAME.fullmatch(name) and (name not in best or offset < best[name]):
                best[name] = offset
        for name in best:
            rows.setdefault(name, [name, 'env', rel, '', ''])
    return rows


def os_aliases(tree):
    """The names that hold the os module and the names that hold os.environ.

    `import os`, `import os as _os`, `from os import environ` and
    `from os import environ as env` all give a name that reads the process
    environment. An alias that the file never imports is no environment read.
    """
    modules, mappings, getters = set(), set(), set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == 'os':
                    modules.add(alias.asname or 'os')
        elif isinstance(node, ast.ImportFrom) and node.module == 'os':
            for alias in node.names:
                target = alias.asname or alias.name
                if alias.name == 'environ':
                    mappings.add(target)
                elif alias.name == 'getenv':
                    getters.add(target)
    return modules, mappings, getters


def env_read(node, modules, mappings, getters):
    """(lookup kind, key node) for one literal environment read, else None.

    A subscript counts only in Load context. `os.environ['X'] = '1'` is a Store
    and `del os.environ['X']` is a Del: both name a key but neither reads the
    environment, so neither is a switch.
    """
    if isinstance(node, ast.Subscript):
        if not isinstance(node.ctx, ast.Load):
            return None
        base = node.value
        if isinstance(base, ast.Name) and base.id in mappings:
            return 'index', node.slice
        if isinstance(base, ast.Attribute) and base.attr == 'environ' \
                and isinstance(base.value, ast.Name) and base.value.id in modules:
            return 'index', node.slice
        return None
    if not isinstance(node, ast.Call) or not node.args:
        return None
    func = node.func
    if isinstance(func, ast.Name) and func.id in getters:
        return 'call', node.args[0]
    if not isinstance(func, ast.Attribute):
        return None
    base = func.value
    if isinstance(base, ast.Attribute) and base.attr == 'environ' and func.attr == 'get' \
            and isinstance(base.value, ast.Name) and base.value.id in modules:
        return 'call', node.args[0]
    if isinstance(base, ast.Name) and base.id in modules and func.attr == 'getenv':
        return 'call', node.args[0]
    return None


def scan_python_env(root, kind):
    """Environment names read by a literal os.environ or os.getenv in Python files.

    The scan uses ast, so a C fixture string that embeds getenv inside a Python
    file adds no name: only a real lookup call counts.
    """
    rows = {}
    for rel in tracked_files(root):
        if not rel.endswith(FLAG_SUFFIXES):
            continue
        text = read_tracked(rel, f'a {kind} environment reader')
        if text is None:
            continue
        try:
            tree = ast.parse(text)
        except SyntaxError as exc:
            fail(f'{rel}: ast.parse failed: {exc}')
        modules, mappings, getters = os_aliases(tree)
        for node in ast.walk(tree):
            found = env_read(node, modules, mappings, getters)
            if found is None:
                continue
            key = found[1]
            if not (isinstance(key, ast.Constant) and isinstance(key.value, str)):
                continue
            name = key.value
            if WINDOWS_NAME.fullmatch(name):
                rows.setdefault(name, [name, kind, rel, '', ''])
    return rows


# --------------------------------------------------------- documentation scan


def doc_blob():
    """Every tracked documentation page except this one, and where each page starts."""
    pages = []
    offsets = []
    position = 0
    for rel in tracked_files(DOC_ROOT):
        if rel == PAGE_REL or not rel.endswith(DOC_SUFFIXES):
            continue
        text = read_tracked(rel, 'a documentation page')
        if text is None:
            continue
        offsets.append((position, rel))
        pages.append(text + '\0')
        position += len(text) + 1
    return ''.join(pages), offsets


def token_hit(blob, index, name):
    """True when the copy of `name` at `index` is one complete token.

    A character before or after the name that can continue a name makes it part
    of a longer name, so it is no match. A terminal '.' is different: it can end
    a sentence, as in "Six known probes are zeroed: SPU_WP, SPU_PM_YIELD_RESUME."
    The '.' counts as the end of the token when nothing that can continue a name
    follows it. `SECOND_NAME.md` keeps its rejection, because 'm' continues there.
    """
    after = index + len(name)
    before = blob[index - 1] if index else ''
    if before in TOKEN_CHARS:
        return False
    if after >= len(blob):
        return True
    following = blob[after]
    if following != '.':
        return following not in TOKEN_CHARS
    if after + 1 >= len(blob):
        return True
    return blob[after + 1] not in TOKEN_CHARS


def first_page(blob, offsets, name):
    """The first page that holds the name as one complete token."""
    start = 0
    while True:
        index = blob.find(name, start)
        if index < 0:
            return ''
        if token_hit(blob, index, name):
            page = ''
            for offset, rel in offsets:
                if offset > index:
                    break
                page = rel
            return page
        start = index + 1


def attach_docs(rows, blob, offsets):
    for row in rows.values():
        row[4] = first_page(blob, offsets, row[0])


# ----------------------------------------------------------------- page build


def cell(text):
    """Markdown cell text: a pipe cannot break the table."""
    return text.replace('|', '\\|')


def code_span(text):
    """Markdown code span; doubled delimiters keep a text that has a backtick."""
    text = cell(text)
    pad = ' ' if '`' in text else ''
    fence = '``' if '`' in text else '`'
    return f'{fence}{pad}{text}{pad}{fence}'


def row_line(row):
    """One table row. Help text goes in a code span, so a source `<` or `*` stays text."""
    cells = [code_span(row[0]), row[1], cell(row[2]),
             code_span(row[3]) if row[3] else '',
             code_span(row[4]) if row[4] else '']
    return '| ' + ' | '.join(cells) + ' |'


HEADER = ['| Name | Kind | First read | Help | First mention |', '|---|---|---|---|---|']


def table(title, intro, rows):
    return ['', '## ' + title, ''] + intro + [''] + HEADER + [row_line(row) for row in rows]


def render(tables, dynamic_calls):
    all_rows = [row for rows in tables.values() for row in rows.values()]
    documented = sum(1 for row in all_rows if row[4])
    lines = [
        '# Launcher flags and environment switches',
        '',
        'Generated page. Do not edit it by hand.',
        'Regenerate the page from the repository root: `python scripts/list_switches.py`.',
        'This page is a source inventory. It lists the switch names that the scan finds in the',
        'tracked source text. It is not a manual and it is not proven to be complete.',
        'The scan reads tracked regular files only: it takes the file list from `git ls-files`,',
        'selects the file type before it reads, and skips a path where the working tree holds a',
        'link in the file itself or in one of its parent directories. It stops when a selected',
        'file cannot be read. It never opens an ignored or untracked file, never imports a',
        'scanned file, and never reads an environment value of this process. An empty cell means:',
        'no help text, or no mention.',
        '',
        'The `First mention` column gives the first page under `docs/` that holds the switch',
        'name as one complete token, in repository path order. A mention only helps you',
        'navigate. It can belong to another command that uses the same flag name, and it does',
        'not establish that the page documents the switch, its default, or its effect.',
        '',
        'The `First read` column names the file of the first read or of the first call. It',
        'prints no line number. A line number changes with every edit above it, so a merge of',
        'main would change rows that the change did not touch, and two changes would conflict',
        'in this page. Search the switch name in the named file to find its read.',
        '',
        'Scan result: {} switch names in {} tables.'.format(len(all_rows), len(tables)),
        '{} rows have a complete mention. {} rows have none.'.format(documented, len(all_rows) - documented),
        '',
        'Exclusions of the scan:',
        '',
        '- A flag whose option string is a variable or a computed expression is missed, except',
        '  a loop over a literal list of names. {} scanned `add_argument` call has such an'.format(dynamic_calls),
        '  option string.',
        '- Short options such as `-f` are not listed. The scan lists long options, the negative',
        '  form of `argparse.BooleanOptionalAction`, and the automatic `--help` of `argparse`.',
        '  The negative form comes only from the `action=` argument of the call, never from the',
        '  help text.',
        '- `--help` is one row for every parser, not one row per script.',
        '- A flag of a vendor tool under `vendor/ps3recomp/tools/` is not listed.',
        '- A Python assignment such as `os.environ["X"] = "1"` or a `del` of a key is a write, not',
        '  a read, so it is not listed.',
        '- An environment name built at runtime, or read through a variable or an array that the',
        '  scan cannot follow to a literal, is not listed. A C, C++ or Objective-C wrapper counts',
        '  when the same file or an included header defines it and its body hands its own',
        '  `const char*` parameter to `getenv`, to `GetEnvironmentVariable`, or to another such',
        '  wrapper. Only the argument in that parameter position counts: a literal in another',
        '  argument is a label, not a switch name. A name held by a `const char*` constant or by',
        '  an array of names counts only when an actual read consumes that variable, so a label',
        '  that no read reaches is not a switch.',
        '- A Python environment read of a vendor tool is its own table. A Python environment',
        '  read under `scripts/` selects a host build tool or a local path, not a game switch.',
        '- `SDL_getenv` does not occur in this repository.',
        '- A help text longer than {} characters is cut with `...`.'.format(MAX_HELP),
        '- Only a plain literal `help=` value prints as plain help text. A formatted or',
        '  computed value prints as its source expression with the marker',
        '  `(source expression)`. The scan never runs a scanned script, so it cannot know the',
        '  value of an expression. That marker is not part of real `--help` output.',
        '',
    ]
    lines += table(
        'Launcher flags',
        ['Long options of `argparse`, read from the `add_argument` call nodes under `scripts/`',
         'with `ast`. Several scripts can define one name. A row shows the first call in source',
         'order of the first file in repository path order, and the `help=` text of that call.'],
        sorted(tables['flag'].values()))
    lines += table(
        'Runtime environment switches',
        ['Environment names read in the C, C++ and Objective-C source of `src/` and',
         '`vendor/ps3recomp/`, in the scanned file types {}.'.format(
             ', '.join('`' + suffix + '`' for suffix in CF_SUFFIXES)),
         '`getenv`, `GetEnvironmentVariable`, the wrapper functions and macros that hand their',
         'own name parameter to a read, such as `rsx_env_once`, `startup_option`, `option` and',
         '`flag`, and the names held by a `const char*` constant or a name array that such a',
         'read consumes. A row gives the earliest read of the name in its file.'],
        sorted(tables['env'].values()))
    lines += table(
        'Vendor tool environment switches',
        ['Literal `os.environ` and `os.getenv` reads in the Python tools under',
         '`vendor/ps3recomp/tools/`.'],
        sorted(tables['env tool'].values()))
    lines += table(
        'Host build variables of the scripts',
        ['Literal `os.environ` and `os.getenv` reads in the Python files under `scripts/`.',
         'These select a host build tool or a local path of a check. They are not launcher',
         'switches of the game.'],
        sorted(tables['env host'].values()))
    lines.append('')
    return '\n'.join(lines), len(all_rows), documented


def scan():
    flags, dynamic_calls = scan_flags()
    runtime = scan_runtime_env()
    # A category that cannot be empty in this repository proves that the scan
    # stopped finding rows. Fail instead of writing a page that only checks itself.
    if not flags:
        fail(f'no flag found under {FLAG_ROOT}/; the scan is broken')
    if not runtime:
        fail(f'no environment switch found in {" and ".join(ENV_ROOTS)}; the scan is broken')
    tables = {'flag': flags,
              'env': runtime,
              'env tool': scan_python_env(TOOL_ROOT, 'env tool'),
              'env host': scan_python_env(FLAG_ROOT, 'env host')}
    blob, offsets = doc_blob()
    for rows in tables.values():
        attach_docs(rows, blob, offsets)
    return render(tables, dynamic_calls)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true',
                        help='compare docs/reference/SWITCHES.md with the scan and exit 1 on a difference')
    args = parser.parse_args()
    text, total, documented = scan()
    print(f'{total} switch names; {documented} rows have a complete documentation mention')
    hint = 'run: python scripts/list_switches.py'
    if not args.check:
        PAGE.parent.mkdir(parents=True, exist_ok=True)
        PAGE.write_bytes(text.encode('utf-8'))
        print(f'wrote {PAGE_REL}')
        return
    if not PAGE.is_file():
        print(f'missing page: {PAGE_REL}; {hint}')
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
        print(f'the page differs from the scan; {hint}')
        raise SystemExit(1)
    print('PASS: docs/reference/SWITCHES.md matches the scan')


if __name__ == '__main__':
    main()
