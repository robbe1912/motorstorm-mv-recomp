#!/usr/bin/env python3
"""Register promotion pass for one lifted PPU translation unit.

Each lifted function reads and writes its registers through the context in
memory. The pass gives each function a local copy of the context, rpp_c. Between
two calls that receive the context pointer, the compiler can keep the fields of
the local copy in host registers because the address of the copy never leaves
the function. The pass writes changed fields back to the context before each
call that receives the context, before each return, and at the end of the
function. The pass reads all used fields again after each call, or only the
fields that the callee can change when the build gives it the call effects
(ppu_call_effects.py). With the call uses (ppu_call_uses.py) it writes back only
the fields that someone can still read, and a changed field that the callee
neither reads nor changes stays in the local copy over the call.

The reservation fields (reserve_addr, reserve_value, reserve_valid) stay on the
context. ppu_stwcx32 and ppu_stdcx64 read reserve_addr of the active context
through the thread-local pointer g_active_ctx. Another thread can change
reserve_addr of this context between two write-backs (ppu_resv_break).

The pass skips three forms of function. A pinned function has a native binding
that replaces its body. A function without a context field needs no copy. A
function with a control form outside the goto model keeps its form.
"""
import collections
import re

LOCAL = 'rpp_c'
FIELD = r'(?:[A-Za-z_][A-Za-z_0-9]*(?:\[\d+\])?)'
SUFFIX = r'(?:\.[A-Za-z_][A-Za-z_0-9]*|\[[^\]]*\])*'
REF_RE = re.compile(r'ctx->(' + FIELD + r')(?![A-Za-z_0-9\[])')
OPEN_ARRAY_RE = re.compile(r'ctx->(?:gpr|fpr|vr)(?!\[\d+\])')
DIRECT_CALL_RE = re.compile(r'\b(func_[0-9A-Fa-f]{8})\(ctx\);\s*DRAIN_TRAMPOLINE\(ctx\);')
INDIRECT_CALL_RE = re.compile(r'\bps3_indirect_call\(ctx\);\s*DRAIN_TRAMPOLINE\(ctx\);')
COPY_RE = re.compile(r'^\s*uint64_t _cs_(\d+) = ctx->gpr\[\1\];\s*$')
RESTORE_RE = re.compile(r'^\s*ctx->gpr\[(\d+)\] = _cs_(\d+);\s*$')
BARE_RE = re.compile(r'\bctx\b(?!\s*->)')
WRITE_RE = re.compile(r'ctx->(' + FIELD + r')' + SUFFIX + r'\s*(?:\+\+|--|(?:[+\-*/%&|^]|<<|>>)?=(?!=))')
ADDR_RE = re.compile(r'&\s*ctx->(' + FIELD + r')')
READ_AFTER_RE = re.compile(r'\s*(?:$|[)\],;:?}%]|[+\-*/^&|]|<<|>>|==|!=|<=|>=|<|>)')
LABEL_RE = re.compile(r'^\s*([A-Za-z_][A-Za-z_0-9]*):\s*$')
GOTO_RE = re.compile(r'\bgoto\s+([A-Za-z_][A-Za-z_0-9]*)\s*;')
RETURN_RE = re.compile(r'\s*return\b')
STR_RE = re.compile(r'"(?:\\.|[^"\\])*"')
CMT_RE = re.compile(r'/\*.*?\*/|//[^\n]*')
SKIP_HARD_RE = re.compile(r'\b(try|catch|throw|setjmp|longjmp|break|continue|va_list)\b')
SKIP_LOOP_RE = re.compile(r'\b(while|for|do|switch|case|default)\b')
RETURN_WORD_RE = re.compile(r'\breturn\b')
CASE_RE = re.compile(r'^\s*(?:case\b[^;{}?]*|default)\s*:\s*$')
ELSE_RE = re.compile(r'^\s*else\b')
KNOWN_FIELDS = frozenset((
    'cr', 'lr', 'ctr', 'xer', 'fpscr', 'vscr', 'cia', 'thread_id',
    'reserve_addr', 'reserve_value', 'reserve_valid',
))
HOST_FIELDS = frozenset(('reserve_addr', 'reserve_value', 'reserve_valid'))


class Skip(Exception):
    """The function keeps its original form. The message states the reason."""


def mask(line):
    """Blank strings and comments while keeping character offsets."""
    def blank(match):
        return re.sub(r'[^\n]', ' ', match.group(0))
    return CMT_RE.sub(blank, STR_RE.sub(blank, line))


def statement_spans(line):
    """Return statement (start, end) spans with semicolons and the tail offset."""
    spans = []
    dep = 0
    start = 0
    for i, ch in enumerate(line):
        if ch in '([{':
            dep += 1
        elif ch in ')]}':
            dep -= 1
        elif ch == ';':
            spans.append((start, i + 1))
            start = i + 1
    return spans, start


def local(text):
    """Replace context references with the local copy, except host fields."""
    def one(match):
        return match.group(0) if match.group(1) in HOST_FIELDS else LOCAL + '.' + match.group(1)
    return REF_RE.sub(one, text)


def line_writes(line):
    """Return fields written into the local copy. Every other reference must be a read."""
    all_writes = set(WRITE_RE.findall(line))
    all_writes.update(ADDR_RE.findall(line))
    writes = {field for field in all_writes if field not in HOST_FIELDS}
    for match in REF_RE.finditer(line):
        field = match.group(1)
        if field in all_writes:
            continue
        if line[max(0, match.start() - 2):match.start()].rstrip().endswith('&'):
            if field not in HOST_FIELDS:
                writes.add(field)
            continue
        if not READ_AFTER_RE.match(line, match.end()):
            raise Skip('unknown reference form: ' + line.strip()[:120])
    return writes


def line_fields(line):
    """Return all promoted context fields referenced on one masked line."""
    if OPEN_ARRAY_RE.search(line):
        raise Skip('array field without a constant index')
    fields = set(REF_RE.findall(line))
    for field in fields:
        base = field.split('[')[0]
        if base not in ('gpr', 'fpr', 'vr') and base not in KNOWN_FIELDS:
            raise Skip('unknown context field: ' + field)
    return fields - HOST_FIELDS


def function_end(lines, start):
    """Return the line index after the closing brace of the function at start."""
    depth = 0
    k = start
    n = len(lines)
    while k < n:
        masked = mask(lines[k])
        depth += masked.count('{') - masked.count('}')
        k += 1
        if depth == 0:
            break
    return k


def promote_function(lines, start, end, effects=None, uses=None):
    """Promote one function slice and return (new_lines, stats).

    effects is the result of ppu_call_effects.call_effects, or None. After a
    line of direct calls only, the pass reads again just the fields that the
    callees can change. uses is a ppu_call_uses.Plans, or None: the write-back
    before the call is then complete.
    """
    header = lines[start]
    body = lines[start + 1:end - 1]
    n = len(body)
    masked = [mask(raw) for raw in body]
    if SKIP_HARD_RE.search('\n'.join(masked)):
        raise Skip('control form outside the goto model')
    for s in masked:
        if SKIP_LOOP_RE.search(s) and s.count('{') != s.count('}'):
            raise Skip('loop or switch over more than one line')
    if re.search(r'^\s*#', '\n'.join(masked), re.M):
        raise Skip('preprocessor line')
    fields = set()
    for m in masked:
        fields.update(line_fields(m))
    if not fields:
        raise Skip('no context field')
    order = sorted(fields)
    # Brace depth around each line.
    depth = 0
    before = []
    after = []
    for s in masked:
        before.append(depth)
        depth += s.count('{') - s.count('}')
        after.append(depth)
    if depth != 0:
        raise Skip('brace depth')
    label_line = {}
    for k, s in enumerate(masked):
        match = LABEL_RE.match(s)
        if match:
            if match.group(1) in label_line:
                raise Skip('two labels of one name')
            label_line[match.group(1)] = k
    kinds = []                           # 'plain', 'escape', 'return'
    writes = [set() for _ in range(n)]   # writes outside the call statements
    post = [set() for _ in range(n)]     # writes after the last call statement
    succ = []
    for k, s in enumerate(masked):
        if s.count('(') != s.count(')') or s.count('[') != s.count(']'):
            raise Skip('unbalanced line: ' + body[k].strip()[:100])
        if RETURN_RE.match(s):
            kinds.append('return')
            writes[k] = line_writes(s)
            if BARE_RE.search(s):
                raise Skip('call in a return line: ' + body[k].strip()[:100])
            succ.append([])
            continue
        spans, tail_start = statement_spans(s)
        esc = [i for i, (a, b) in enumerate(spans) if BARE_RE.search(s[a:b])]
        if esc:
            # Split the line into text before the calls, the call statements, and text after.
            first, last = spans[esc[0]][0], spans[esc[-1]][1]
            pre, tail = s[:first], s[last:]
            if LABEL_RE.match(s) or s.rstrip().endswith('{') or s[tail_start:].strip():
                raise Skip('call in a line of another form: ' + body[k].strip()[:100])
            # A return before the calls exits without the call write-back.
            # The line starts with a write-back of the dirty set, so pre may not write fields.
            if RETURN_WORD_RE.search(pre):
                for a, b in [sp for sp in spans if sp[1] <= first]:
                    if line_writes(s[a:b]):
                        raise Skip('write before a return in a line with a call: ' + body[k].strip()[:100])
            head = pre[max(pre.rfind(';'), pre.rfind('{'), pre.rfind('}')) + 1:]
            if head.strip() and not CASE_RE.match(head):
                raise Skip('call under a statement head: ' + body[k].strip()[:100])
            if ELSE_RE.match(tail):
                raise Skip('call before an else: ' + body[k].strip()[:100])
            w_pre, w_tail = set(), set()
            for i, (a, b) in enumerate(spans):
                if i in esc:
                    if REF_RE.search(s[a:b]):
                        raise Skip('call statement reads a field: ' + body[k].strip()[:100])
                    continue
                ww = line_writes(s[a:b])
                (w_pre if i < esc[0] else w_tail).update(ww)
            kinds.append('escape')
            writes[k] = w_pre
            post[k] = w_tail
            # Goto targets before the calls jump before the call write-back.
            # They receive the dirty set of the line.
            targets = GOTO_RE.findall(pre)
            for target in targets:
                if target not in label_line:
                    raise Skip('goto without a label')
            succ.append(sorted({label_line[target] for target in targets}))
            continue
        if BARE_RE.search(s):
            raise Skip('call without a statement end: ' + body[k].strip()[:100])
        kinds.append('plain')
        w = set()
        for a, b in spans:
            w.update(line_writes(s[a:b]))
        w.update(line_writes(s[tail_start:]))
        writes[k] = w
        out = []
        targets = GOTO_RE.findall(s)
        for target in targets:
            if target not in label_line:
                raise Skip('goto without a label')
        if re.match(r'\s*goto\s', s):
            out.extend(label_line[target] for target in targets)
        else:
            out.append(k + 1)
            out.extend(label_line[target] for target in targets)
            if s.rstrip().endswith('{'):
                close = next((j for j in range(k + 1, n) if after[j] == before[k]), None)
                if close is None:
                    raise Skip('block without a close')
                out.append(close + 1)
        succ.append(sorted(set(out)))
    plan = uses.plans.get(header.split('(')[0].split()[1]) if uses is not None else None

    def call_changes(text_mask):
        """The fields that the calls of one line can change, or None for every field."""
        if effects is None:
            return None
        names = DIRECT_CALL_RE.findall(text_mask)
        left = DIRECT_CALL_RE.sub(' ', text_mask)
        if '?' in effects and INDIRECT_CALL_RE.search(left):
            names.append('?')
            left = INDIRECT_CALL_RE.sub(' ', left)
        if BARE_RE.search(left):
            return None
        changed = set()
        for name in names:
            one = effects.get(name)
            if one is None:
                return None
            changed |= one
        return changed

    def exit_needs(k):
        """The fields that someone can read after an exit on line k, or None for every field."""
        if plan is None:
            return None
        mask_ = plan[2] if k == n else plan[1].get(k)
        return None if mask_ is None else uses.names(mask_) - restored(k)

    def restored(k):
        held = entry_in[k] or set()
        return held if k == n else held - writes[k] - post[k]

    def needed(fs, needs):
        return set(fs) if needs is None else set(fs) & needs

    # at_call[k]: (fields that the call can change, fields to write back before it). None means every field.
    at_call = {}
    for k, s in enumerate(masked):
        if kinds[k] != 'escape':
            continue
        spans, _ = statement_spans(s)
        esc = [i for i, (a, b) in enumerate(spans) if BARE_RE.search(s[a:b])]
        changed_ = call_changes(s[spans[esc[0]][0]:spans[esc[-1]][1]])
        stores = None
        if plan is not None and plan[0].get(k) is not None:
            use, after_ = (uses.names(m) for m in plan[0][k])
            stores = use | (after_ if changed_ is None else after_ & changed_)
        elif plan is not None:
            changed_ = None
        at_call[k] = (changed_, stores)

    def kept(k):
        """Changed fields that stay in the local copy over the call of line k."""
        changed_, stores = at_call[k]
        if changed_ is None or stores is None:
            return set()
        return (dirty_in[k] | writes[k]) - changed_ - stores

    # dirty_in[k]: fields that differ from ctx at the start of line k.
    # dirty_in[n]: fields that differ when the function ends without a return.
    dirty_in = [set() for _ in range(n + 1)]
    changed = True
    while changed:
        changed = False
        for k in range(n):
            if kinds[k] == 'return':
                continue
            dirty = set(dirty_in[k]) | writes[k] | post[k]
            for target in succ[k]:
                if not dirty <= dirty_in[target]:
                    dirty_in[target] |= dirty
                    changed = True
            if kinds[k] == 'escape' and not kept(k) <= dirty_in[k + 1]:
                dirty_in[k + 1] |= kept(k)
                changed = True

    # A register that the function saved at its entry and restored: when no store and no callee
    # touched its context field in between, the field still holds the value and needs no store.
    # entry_in[k]: registers whose local copy holds the value of the entry at the start of line k.
    entry_in = [None] * (n + 1)
    if plan is not None:
        saved = {'gpr[%s]' % m.group(1) for m in map(COPY_RE.match, body) if m}
        for k, (changed_, stores) in at_call.items():
            saved &= saved if changed_ is not None else set()
            saved -= changed_ or set()
            saved -= needed(dirty_in[k] | writes[k], stores)
            if uses.poison:                # the junk replaces the value in the context
                saved -= dirty_in[k] | writes[k]
            if RETURN_WORD_RE.search(masked[k]):
                saved -= dirty_in[k]
        entry_in[0] = saved
        work = [0] if saved else []
        while work:
            k = work.pop()
            if k >= n or kinds[k] == 'return':
                continue
            m = RESTORE_RE.match(body[k])
            held = entry_in[k] - writes[k] - post[k]
            if m and m.group(1) == m.group(2) and 'gpr[%s]' % m.group(1) in saved:
                held = held | {'gpr[%s]' % m.group(1)}
            for target in succ[k] + ([k + 1] if kinds[k] == 'escape' else []):
                new = held if entry_in[target] is None else entry_in[target] & held
                if new != entry_in[target]:
                    entry_in[target] = new
                    work.append(target)

    def flush(fs):
        if not fs:
            return []
        return ['    ' + ' '.join('ctx->%s = %s.%s;' % (f, LOCAL, f) for f in sorted(fs)) + ' /* rpp write-back */']

    def junk(fs, stored, needs):
        """Test build: overwrite the context fields that the analysis says nobody reads."""
        if uses is None or not uses.poison or needs is None:
            return []
        fs = sorted(set(fs) - set(stored) - HOST_FIELDS)
        return ['    ' + ' '.join('memset(&ctx->%s, 0xBA, sizeof ctx->%s);' % (f, f) for f in fs) + ' /* rpp junk */'] if fs else []

    def reload(changed=None):
        fs = order if changed is None else [f for f in order if f in changed]
        if not fs:
            return []
        return ['    ' + ' '.join('%s.%s = ctx->%s;' % (LOCAL, f, f) for f in fs) + ' /* rpp read-back */']

    def exits(text_raw, text_mask, base, needs=None):
        """Wrap each inline return with a write-back of base and earlier writes on the line."""
        rets = [m.start() for m in RETURN_WORD_RE.finditer(text_mask)]
        if not rets:
            return local(text_raw)
        spans, _ = statement_spans(text_mask)
        parts = []
        w = set(base)
        pos = 0
        for r in rets:
            if r < pos:
                continue
            w.update(line_writes(text_mask[pos:r]))
            parts.append(local(text_raw[pos:r]))
            end_pos = next((b for a, b in spans if a <= r < b), None)
            if end_pos is None:
                raise Skip('return without a statement end: ' + text_raw.strip()[:100])
            stmt = local(text_raw[r:end_pos])
            store = needed(w, needs)
            if store:
                parts.append('{ ' + ' '.join('ctx->%s = %s.%s;' % (f, LOCAL, f) for f in sorted(store)) + ' /* rpp exit */ ' + stmt + '}')
            else:
                parts.append(stmt)
            pos = end_pos
        parts.append(local(text_raw[pos:]))
        return ''.join(parts)

    out = [header, '    ppu_context %s;' % LOCAL]
    out.extend(reload())
    n_flush = 0
    n_flush_fields = 0
    n_escapes = 0
    for k, raw in enumerate(body):
        s = masked[k]
        lead = raw[:len(raw) - len(raw.lstrip())]
        if kinds[k] == 'return':
            fs = needed(dirty_in[k] | writes[k], exit_needs(k))
            out.extend(flush(fs))
            if exit_needs(k) is not None:
                out.extend(junk((dirty_in[k] | writes[k]) - restored(k), fs, exit_needs(k)))
            out.append(local(raw))
            n_flush += 1
            n_flush_fields += len(fs)
        elif kinds[k] == 'escape':
            spans, _ = statement_spans(s)
            esc = [i for i, (a, b) in enumerate(spans) if BARE_RE.search(s[a:b])]
            pre = raw[:spans[esc[0]][0]]
            mid = raw[spans[esc[0]][0]:spans[esc[-1]][1]]
            tail = raw[spans[esc[-1]][1]:]
            if RETURN_WORD_RE.search(pre):
                out.extend(flush(set(dirty_in[k])))
                n_flush += 1
                n_flush_fields += len(dirty_in[k])
            if pre.strip():
                out.append(lead + local(pre.strip()))
            fs = needed(dirty_in[k] | writes[k], at_call[k][1])
            out.extend(flush(fs))
            out.extend(junk(dirty_in[k] | writes[k], fs, at_call[k][1]))
            n_flush += 1
            n_flush_fields += len(fs)
            out.append(lead + mid.strip())
            out.extend(reload(at_call[k][0]))
            n_escapes += 1
            if tail.strip():
                out.append(lead + exits(tail.strip(), s[spans[esc[-1]][1]:].strip(), kept(k), exit_needs(k)))
            out.extend(flush(post[k]))
        else:
            out.append(exits(raw, s, dirty_in[k], exit_needs(k)))
    if n and kinds[n - 1] != 'return':
        fs = needed(dirty_in[n], exit_needs(n))
        out.extend(flush(fs))
        n_flush += 1
        n_flush_fields += len(fs)
    out.append(lines[end - 1])
    return out, (n, len(fields), n_escapes, n_flush, n_flush_fields)


WB_STMT_RE = re.compile(r'^ctx->([A-Za-z_0-9]+(?:\[\d+\])?)=rpp_c\.\1$')
RB_STMT_RE = re.compile(r'^rpp_c\.([A-Za-z_0-9]+(?:\[\d+\])?)=ctx->\1$')
DECL_STMT_RE = re.compile(r'^ppu_contextrpp_c$')
EXIT_FLUSH_RE = re.compile(r'\{ (?:ctx->\S+ = rpp_c\.\S+; )+/\* rpp exit \*/ ')


def statement_stream(lines):
    """Return statements without whitespace and without lines inserted by the pass."""
    out = []
    for raw in lines:
        if '/* rpp junk */' in raw:
            continue
        added = '/* rpp write-back */' in raw or '/* rpp read-back */' in raw
        clean = raw.replace('/* rpp write-back */', '').replace('/* rpp read-back */', '')
        clean = EXIT_FLUSH_RE.sub('', clean)
        for st in clean.split(';'):
            key = ''.join(st.split()).replace('{', '').replace('}', '')
            if not key:
                continue
            if added:
                if not (WB_STMT_RE.match(key) or RB_STMT_RE.match(key)):
                    raise AssertionError('inserted line holds another statement: ' + raw[:120])
                continue
            if DECL_STMT_RE.match(key):
                continue
            out.append(key.replace('rpp_c.', 'ctx->'))
    return out


def roundtrip(old_lines, new_lines):
    """Assert that the statements of the promoted function match the original."""
    a = statement_stream(old_lines)
    b = statement_stream(new_lines)
    if a != b:
        for i, (x, y) in enumerate(zip(a, b)):
            if x != y:
                raise AssertionError('round-trip fails at statement %d: %s | %s' % (i, x[:100], y[:100]))
        raise AssertionError('round-trip fails in the count: %d | %d' % (len(a), len(b)))


def promote_text(text, keep=frozenset(), effects=None, uses=None):
    """Promote the lifted functions of LF-normalized unit text.

    Returns the new text, the statistics of each promoted function, the count
    of the skipped functions by reason, and one sample line of each reason.
    """
    lines = text.split('\n')
    starts = [k for k, line in enumerate(lines) if line.startswith('void func_') and line.rstrip().endswith('{')]
    keep_set = set(keep)
    out = []
    pos = 0
    done = []
    skipped = collections.Counter()
    samples = {}
    for s in starts:
        e = function_end(lines, s)
        out.extend(lines[pos:s])
        try:
            name = lines[s].split('(')[0].split()[1]
            if name in keep_set:
                raise Skip('pinned by the native binding')
            new, stats = promote_function(lines, s, e, effects, uses)
            roundtrip(lines[s:e], new)
            done.append(stats)
        except Skip as ex:
            key = str(ex).split(':')[0]
            skipped[key] += 1
            samples.setdefault(key, str(ex)[:170])
            new = lines[s:e]
        out.extend(new)
        pos = e
    out.extend(lines[pos:])
    return '\n'.join(out), done, skipped, samples


def promote_unit(source: bytes, keep=frozenset(), effects=None, uses=None) -> bytes:
    """Promote one lifted PPU translation unit while preserving line endings.

    keep holds the pinned functions. The result is `source` when the pass
    promotes no function, so the identity of an unchanged unit is stable.
    """
    text = source.decode('utf-8', errors='surrogateescape')
    crlf = '\r\n' in text
    if crlf:
        text = text.replace('\r\n', '\n')
    new_text, done, _, _ = promote_text(text, keep, effects, uses)
    if not done:
        return source
    if crlf:
        new_text = new_text.replace('\n', '\r\n')
    return new_text.encode('utf-8', errors='surrogateescape')
