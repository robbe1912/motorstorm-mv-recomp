"""Writes a second copy of the lifted functions of the object lists.

The copy (list_worker_code.cpp) reads and writes guest memory through a page
map (src/motorstorm/list_worker_memory.h), so a second thread can run a list
while the main thread continues. The input is the PPU units after the native
binding. A call to a function outside of the set ends the copy
(list_worker_miss).

The `guard` lines of the function file name functions of the main thread. They
get a copy of their unit in list_worker_units, in which each store that is not
on the own stack goes through src/motorstorm/list_worker_guard.h.

A copy has only the body of the game. The `same` lines name functions with a
wrapper of another module that gives what this body gives. The `stop` lines name
those whose wrapper gives something else: the copy ends there."""
import argparse
import re
import sys
from pathlib import Path

HEAD = re.compile(r'^void (\w+)\(ppu_context\* ctx\) \{\n', re.M)
WAIT = '0087D278'  # PVSPPUThread::Wait: the main thread waits before it starts the copy.


def bodies(units, wanted, originals):
    """The body text per guest address, and the prelude of the first unit."""
    found, prelude = {}, None
    for unit in units:
        text = unit.read_text(encoding='latin-1')
        first = HEAD.search(text)
        if prelude is None and first:
            head = text[:first.start()]
            cut = head.rfind('\n}\n') + 3
            prelude = head[:cut]
        for match in HEAD.finditer(text):
            name = match[1]
            address = name[5:] if name.startswith('func_') else originals.get(name)
            if address not in wanted or address in found:
                continue
            found[address] = text[match.end():text.index('\n}\n', match.end()) + 1]
    return found, prelude


def convert(address, body, wanted, missing):
    def name(match):
        target = match[1]
        if target in wanted and target != WAIT:
            return 'lw_' + target
        missing.add(target)
        return 'lw_miss_' + target
    body = re.sub(r'\bfunc_([0-9A-F]{8})\b', name, body)
    body = body.replace('ps3_indirect_call(ctx)', 'list_worker_indirect(ctx)')
    body = re.sub(r'\b(?:lv2_syscall|ps3_hle_call)\(([^;]*)\);', 'list_worker_miss(ctx, 0x%su);' % address, body)
    body = re.sub(r'memcpy\((&[^;]*?), vm_base \+ ', r'memcpy(\1, LW_READ ', body)
    body = re.sub(r'memcpy\(vm_base \+ \(uint32_t\)(\w+), ', r'memcpy(LW_WRITE (uint32_t)\1), ', body)
    body = re.sub(r'LW_READ \(uint32_t\)(\w+)', r'LW_READ (uint32_t)\1)', body)
    body = re.sub(r'memcpy\((&[^;]*?), LW_READ (\(uint32_t\)\w+)\), (\d+)\)', r'lw_load(ctx, \1, \2, \3)', body)
    body = body.replace('LW_WRITE ', 'lw_write(ctx, ')
    if 'vm_base' in body or 'LW_READ' in body or re.search(r'ppu_st[wd]cx', body):
        raise SystemExit('gen_list_worker: unknown memory access in ' + address)
    return body


def guard(units, wanted, originals, output):
    """Copies of the units whose functions in `wanted` store through list_worker_guard."""
    output.mkdir(exist_ok=True)
    left = set(wanted)
    for unit in units:
        text = unit.read_text(encoding='latin-1')
        parts, last = [], 0
        for match in HEAD.finditer(text):
            name = match[1]
            address = name[5:] if name.startswith('func_') else originals.get(name)
            if address not in wanted:
                continue
            left.discard(address)
            end = text.index('\n}\n', match.end())
            body = re.sub(r'\bvm_write(8|16|32|64)\((?!(?:rpp_c\.|ctx->)gpr\[1\])', r'lwg_write\1(', text[match.end():end])
            body = re.sub(r'memcpy\(vm_base \+ \(uint32_t\)(\w+), ', r'memcpy(vm_base + list_worker_guard(\1), ', body)
            parts += [text[last:match.end()], body]
            last = end
        if not parts:
            continue
        parts.append(text[last:])
        first = HEAD.search(text).start()
        new = ''.join(parts)
        new = new[:first] + '\n#include "motorstorm/list_worker_guard.h"\n' + new[first:]
        target = output / unit.name
        if not target.is_file() or target.read_text(encoding='latin-1') != new:
            target.write_text(new, encoding='latin-1', newline='\n')
    if left:
        raise SystemExit('gen_list_worker: no lifted body to guard for ' + ' '.join(sorted(left)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, required=True, help='folder of the bound PPU units')
    parser.add_argument('--functions', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    lines = [line.split('#')[0].split() for line in args.functions.read_text(encoding='utf-8').splitlines()]
    wanted = {w for line in lines if line and line[0] not in ('guard', 'same', 'stop') for w in line}
    guarded, same, stop = ({w for line in lines if line and line[0] == kind for w in line[1:]} for kind in ('guard', 'same', 'stop'))
    if (same | stop) - wanted or same & stop:
        raise SystemExit('gen_list_worker: same or stop for functions outside of the set, or both for one: '
                         + ' '.join(sorted((same | stop) - wanted | same & stop)))
    originals = {}
    for unit in args.input.glob('ppu_recomp.cpp_*.cpp'):
        # `void func_X(ppu_context* ctx) { native(ctx); }` marks a bound function.
        for match in re.finditer(r'^void func_([0-9A-F]{8})\(ppu_context\* ctx\) \{ (\w+)\(ctx\); \}', unit.read_text(encoding='latin-1'), re.M):
            if match[1] in wanted | guarded:
                originals[match[1]] = match[2]
    names, foreign = {}, set()
    if originals:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import native_game_binding as binding
        for value in vars(binding).values():
            for contract in value if isinstance(value, tuple) else (value,):
                if isinstance(contract, binding.Contract) and contract.symbol[5:] in originals:
                    names[contract.original] = contract.symbol[5:]
        # The copy has only the body of the game. With a wrapper of another module it can draw something else than
        # the game's list, so the copy stops there, and the main thread runs the list with the wrapper. A wrapper
        # with the same result, such as a faster memcpy, needs no stop. Without a decision the copy stops.
        own = {contract.symbol[5:] for contract in binding.LIST_WORKER}
        foreign = {address for address in names.values() if address in wanted and address not in own} - same
        wanted -= foreign
    found, prelude = bodies(sorted(args.input.glob('ppu_recomp.cpp_*.cpp')), wanted, names)
    absent = sorted(wanted - set(found))
    if absent:
        raise SystemExit('gen_list_worker: no lifted body for ' + ' '.join(absent))
    missing, parts = set(), []
    for address in sorted(found):
        parts.append('static void lw_%s(ppu_context* ctx) {\n%s}\n' % (address, convert(address, found[address], wanted, missing)))
    out = [prelude, '#define LIST_WORKER_CODE 1\n#include "motorstorm/list_worker_memory.h"\n']
    out += ['static void lw_%s(ppu_context* ctx);\n' % a for a in sorted(found)]
    out += ['static void lw_miss_%s(ppu_context* ctx) { %s }\n' % (a, '(void)ctx;' if a == WAIT else 'list_worker_miss(ctx, 0x%su);' % a) for a in sorted(missing)]
    out += parts
    out.append('extern "C" const list_worker_entry list_worker_functions[] = {\n')
    out += ['    { 0x%su, lw_%s },\n' % (a, a) for a in sorted(found) if a != WAIT]
    out.append('};\nextern "C" const unsigned list_worker_function_count = sizeof(list_worker_functions) / sizeof(list_worker_functions[0]);\n')
    text = ''.join(out)
    if not args.output.is_file() or args.output.read_text(encoding='latin-1') != text:
        args.output.write_text(text, encoding='latin-1', newline='\n')
    guard(sorted(args.input.glob('ppu_recomp.cpp_*.cpp')), guarded, names, args.output.parent / 'list_worker_units')
    print('list worker: %d functions, %d outside, %d KB' % (len(found), len(missing), len(text) // 1024))
    if foreign:
        print('list worker: a copy stops at a function with a wrapper of another module: ' + ' '.join(sorted(foreign)))
    if foreign - stop:
        print('list worker: neither same nor stop in %s: %s' % (args.functions.name, ' '.join(sorted(foreign - stop))))


if __name__ == '__main__':
    main()
