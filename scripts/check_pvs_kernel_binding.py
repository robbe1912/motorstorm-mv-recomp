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
    'stop-log-binding',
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
    'return-inside-initializer': (
        'stop-log-reach',
        'const char* text = std::getenv("MS_NATIVE_PVS_STOP_LOG");',
        'return 0u;\n        const char* text = std::getenv("MS_NATIVE_PVS_STOP_LOG");',
    ),
    'uninvoked-env-lambda': (
        'stop-log-reach',
        'static const uint32_t on = [] {\n'
        '        const char* text = std::getenv("MS_NATIVE_PVS_STOP_LOG");\n'
        '        return text && !std::strcmp(text, "1") ? 1u : 0u;\n'
        '    }();',
        'static const uint32_t on = [] {\n'
        '        auto unused = [] {\n'
        '            const char* text = std::getenv("MS_NATIVE_PVS_STOP_LOG");\n'
        '            return text && !std::strcmp(text, "1") ? 1u : 0u;\n'
        '        };\n'
        '        return 0u;\n'
        '    }();',
    ),
    'unused-env-local-class': (
        'stop-log-reach',
        'static const uint32_t on = [] {\n'
        '        const char* text = std::getenv("MS_NATIVE_PVS_STOP_LOG");\n'
        '        return text && !std::strcmp(text, "1") ? 1u : 0u;\n'
        '    }();',
        'static const uint32_t on = [] {\n'
        '        struct Unused { static uint32_t read() {\n'
        '            const char* text = std::getenv("MS_NATIVE_PVS_STOP_LOG");\n'
        '            return text && !std::strcmp(text, "1") ? 1u : 0u;\n'
        '        }};\n'
        '        return 0u;\n'
        '    }();',
    ),
    'wrong-stop-log-function': (
        'stop-log-reach',
        'uint32_t stop_log() {\n'
        '    static const uint32_t on = [] {\n'
        '        const char* text = std::getenv("MS_NATIVE_PVS_STOP_LOG");\n'
        '        return text && !std::strcmp(text, "1") ? 1u : 0u;\n'
        '    }();\n'
        '    return on;\n'
        '}',
        'unsigned stop_log() { return 0; }\n'
        'struct UnusedSwitch {\n'
        '    uint32_t stop_log() {\n'
        '        static const uint32_t on = [] {\n'
        '            const char* text = std::getenv("MS_NATIVE_PVS_STOP_LOG");\n'
        '            return text && !std::strcmp(text, "1") ? 1u : 0u;\n'
        '        }();\n'
        '        return on;\n'
        '    }\n'
        '};',
    ),
    'inverted-switch-values': (
        'stop-log-exact-1',
        'return text && !std::strcmp(text, "1") ? 1u : 0u;',
        'return text && !std::strcmp(text, "1") ? 0u : 1u;',
    ),
    'switch-trailing-or-true': (
        'stop-log-exact-1',
        'return text && !std::strcmp(text, "1") ? 1u : 0u;',
        'return text && !std::strcmp(text, "1") || true ? 1u : 0u;',
    ),
    'return-before-print': (
        'print-stop-sites-guard',
        'void report() {',
        'void report() {\n    return;',
    ),
    'return-before-note': (
        'note-stop-guard',
        'void ran(const spu_context* ctx, const MotorstormPvsState& state) {',
        'void ran(const spu_context* ctx, const MotorstormPvsState& state) {\n    return;',
    ),
    'uninvoked-print-lambda': (
        'print-stop-sites-guard',
        'if (stop_log()) print_stop_sites();',
        'auto unused = [] { if (stop_log()) print_stop_sites(); };',
    ),
    'unused-print-local-class': (
        'print-stop-sites-guard',
        'if (stop_log()) print_stop_sites();',
        'struct Unused { static void emit() { if (stop_log()) print_stop_sites(); } };',
    ),
    'uninvoked-note-lambda': (
        'note-stop-guard',
        'if (stop_log()) note_stop(*ctx, state);',
        'auto unused = [&] { if (stop_log()) note_stop(*ctx, state); };',
    ),
    'note-branch-in-other-function': (
        'note-stop-guard',
        'void ran(const spu_context* ctx, const MotorstormPvsState& state) {',
        'void ran(const spu_context*, const MotorstormPvsState&) {}\n'
        'void unused_ran(const spu_context* ctx, const MotorstormPvsState& state) {',
    ),
    'constant-guard-macro': (
        'stop-log-binding',
        'void print_stop_sites();',
        '#define stop_log() 0\nvoid print_stop_sites();',
    ),
    'constant-guard-local': (
        'stop-log-binding',
        'if (stop_log()) print_stop_sites();',
        'const auto stop_log = [] { return true; };\n        if (stop_log()) print_stop_sites();',
    ),
    'preprocessor-disables-note': (
        'stop-log-binding',
        'if (stop_log()) note_stop(*ctx, state);',
        '\n#if 0\n        if (stop_log()) note_stop(*ctx, state);\n#endif',
    ),
    'while-false-hides-note': (
        'note-stop-guard',
        'if (stop_log()) note_stop(*ctx, state);',
        'while (false) { if (stop_log()) note_stop(*ctx, state); }',
    ),
    'constexpr-false-hides-note': (
        'note-stop-guard',
        'if (stop_log()) note_stop(*ctx, state);',
        'if constexpr (false) { if (stop_log()) note_stop(*ctx, state); }',
    ),
    'parenthesized-false-hides-note': (
        'note-stop-guard',
        'if (stop_log()) note_stop(*ctx, state);',
        'if ((false)) { if (stop_log()) note_stop(*ctx, state); }',
    ),
    'extra-parenthesized-note-call': (
        'note-stop-guard',
        'if (stop_log()) note_stop(*ctx, state);',
        'if (stop_log()) note_stop(*ctx, state);\n        (note_stop)(*ctx, state);',
    ),
    'wrong-note-arguments': (
        'note-stop-guard',
        'if (stop_log()) note_stop(*ctx, state);',
        'if (stop_log()) note_stop(*ctx, MotorstormPvsState{});',
    ),
    'repeat-key-wrong': (
        'stop-table-record',
        'site.address == state.bail_pc',
        'site.address != state.bail_pc',
    ),
    'repeat-updates-wrong-slot': (
        'stop-table-record',
        '++g_stop_sites[i].count;',
        '++g_stop_sites[0].count;',
    ),
    'free-slot-never-selected': (
        'stop-table-record',
        'if (i < free) free = i;',
        '(void)0;',
    ),
    'copy-erases-table': (
        'stop-table-record',
        'copy[i] = g_stop_sites[i];',
        'copy[i] = {};',
    ),
    'record-count-narrowed': (
        'stop-table-record',
        'uint64_t count;',
        'uint32_t count;',
    ),
    'row-uses-first-site': (
        'stop-site-print',
        'const StopSite& site = copy[order[i]];',
        'const StopSite& site = copy[0];',
    ),
    'row-never-runs': (
        'stop-site-print',
        'for (unsigned i = 0; i < n; ++i) {',
        'for (unsigned i = 0; false; ++i) {',
    ),
    'sort-reverses-operands': (
        'stop-site-order',
        'copy[order[b - 1]].count < copy[key].count',
        'copy[key].count < copy[order[b - 1]].count',
    ),
    'sort-drops-move': (
        'stop-site-order',
        'order[b] = order[b - 1];',
        '(void)0;',
    ),
    'overflow-else-not-insert-else': (
        'stop-table-overflow',
        'else ++g_stop_other;',
        'if (true) {} else ++g_stop_other;',
    ),
    'summary-other-is-zero': (
        'stop-table-overflow',
        'static_cast<unsigned long long>(other)',
        'static_cast<unsigned long long>(0)',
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
    'harmless-stop-log-overload': [(
        'void print_stop_sites();',
        'uint32_t stop_log(int) { return 0; }\nvoid print_stop_sites();')],
    'renamed-scan-local': [(
        'for (unsigned i = 0; i < 64; ++i) {\n'
        '        const StopSite& site = g_stop_sites[i];\n'
        '        if (site.count == 0) {\n'
        '            if (i < free) free = i;\n'
        '        } else if (site.address == state.bail_pc && site.reason == state.stop_reason && site.events == events) {\n'
        '            ++g_stop_sites[i].count;',
        'for (unsigned slot = 0; slot < 64; ++slot) {\n'
        '        const StopSite& site = g_stop_sites[slot];\n'
        '        if (site.count == 0) {\n'
        '            if (slot < free) free = slot;\n'
        '        } else if (site.address == state.bail_pc && site.reason == state.stop_reason && site.events == events) {\n'
        '            ++g_stop_sites[slot].count;')],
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


AUDITED_MACRO_NAMES = frozenset({
    'stop_log', 'note_stop', 'print_stop_sites', 'stop_name', 'ran', 'report',
    'StopSite', 'g_stop_sites', 'g_stop_other', 'MOTORSTORM_PVS_EXIT_STOP',
    'fprintf', 'stderr', 'getenv', 'strcmp', 'std', 'if', 'else', 'for', 'while', 'return',
})
CONDITIONAL_DIRECTIVES = frozenset({'if', 'ifdef', 'ifndef', 'elif', 'else', 'endif'})


def scan_preprocessor(lexed):
    """Extract preprocessor directives from lexed tokens and the set of token indices they occupy."""
    directives, pp_indices = [], set()
    at_line_start = True
    i, n = 0, len(lexed)
    while i < n:
        kind, text, _, _ = lexed[i]
        if kind == 'space':
            if '\n' in LINE_SPLICE.sub('', text):
                at_line_start = True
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
                if k2 == 'space' and '\n' in LINE_SPLICE.sub('', t2):
                    at_line_start = True
                    i += 1
                    break
                pp_indices.add(i)
                if k2 not in ('space', 'comment'):
                    words.append(t2)
                i += 1
            directives.append(words)
            continue
        at_line_start = False
        i += 1
    return directives, pp_indices


def assert_preprocessor(directives):
    """Reject conditional preprocessing and any macro redefining an audited name."""
    for words in directives:
        if not words:
            continue
        cmd = words[0]
        assert cmd not in CONDITIONAL_DIRECTIVES, (
            f'stop-log-binding: conditional preprocessing #{cmd} is not allowed in the audited adapter')
        if cmd in ('define', 'undef') and len(words) >= 2:
            assert words[1] not in AUDITED_MACRO_NAMES, (
                f'stop-log-binding: preprocessor #{cmd} replaces audited name {words[1]}')


def code_tokens_from_lexed(lexed, pp_indices):
    """The C++ code tokens and their (start, end) spans, excluding whitespace, comments and directives."""
    tokens, spans = [], []
    for idx, (kind, text, start, end) in enumerate(lexed):
        if kind not in ('space', 'comment') and idx not in pp_indices:
            tokens.append(text)
            spans.append((start, end))
    return tokens, spans


def code_tokens_with_spans(source):
    """The code tokens of source and their (start, end) spans in source."""
    lexed = lex_cpp(source)
    _, pp_indices = scan_preprocessor(lexed)
    return code_tokens_from_lexed(lexed, pp_indices)


def code_tokens(source):
    """The code tokens of source: whitespace and comments dropped, every literal kept as one token."""
    return code_tokens_with_spans(source)[0]


def strip_cpp_comments(source):
    """Adapter source with every C/C++ comment replaced by one space. Literal bytes stay untouched."""
    return ''.join(' ' if kind == 'comment' else source[start:end] for kind, _, start, end in lex_cpp(source))


IDENT_RE = re.compile(r'^(?:[^\W\d])\w*$')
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
    return bool(IDENT_RE.match(tok)) and tok not in CPP_KEYWORDS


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
    for s in range(start, limit - len(pattern) + 1):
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


def statement_end(tokens, start):
    """The index just after the statement that begins at start.

    A brace block ends at its matching '}'. An if/while/for/switch statement ends with its body
    (including any else chain for if). A do-while ends after its closing ';'. Any other statement
    ends at the first ';' at depth zero.
    """
    tok = tokens[start]
    if tok == '{':
        return match_brace(tokens, start)
    if tok == 'do':
        end = statement_end(tokens, start + 1)
        assert tokens[end:end + 2] == ['while', '('], 'unterminated do-while statement'
        close = skip_parens(tokens, end + 1)
        assert tokens[close:close + 1] == [';'], 'unterminated do-while statement'
        return close + 1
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


def match_statement(tokens, stmt_lo, stmt_hi, pattern, bound=None):
    """Return bindings when tokens[stmt_lo:stmt_hi] is exactly pattern, else None."""
    if stmt_hi - stmt_lo != len(pattern):
        return None
    return match_at(tokens, pattern, stmt_lo, bound)


def namespace_opener(tokens, open_index):
    """True when the '{' at open_index opens a namespace or extern linkage block."""
    j = open_index - 1
    while j >= 0 and tokens[j] not in (';', '}', '{'):
        j -= 1
    head = tokens[j + 1:open_index]
    if not head:
        return False
    if head[0] == 'namespace':
        return True
    return head[0] == 'extern' and len(head) == 2 and head[1].startswith('"')


def namespace_flat(tokens):
    """Boolean mask: True for each token directly inside namespace/extern-linkage scopes only."""
    flat, stack = [], []
    for k, tok in enumerate(tokens):
        if tok == '{':
            flat.append(all(stack))
            stack.append(namespace_opener(tokens, k))
        elif tok == '}':
            if stack:
                stack.pop()
            flat.append(all(stack))
        else:
            flat.append(all(stack))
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


def free_definitions(tokens, flat, return_type, name, param_specs):
    """All namespace-level definitions of `return_type name(param_specs) { ... }`.

    return_type may be a list of tokens or None to match any return type. param_specs is a list of
    (type_tokens, bind_name_or_None) pairs. Returns ((body_lo, body_hi), bound_param_names) pairs.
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
        raw_params = split_args(tokens, i + 2, close - 1)
        if raw_params == [['void']]:
            raw_params = []
        parsed = [parse_param(p) for p in raw_params]
        if [t for t, _ in parsed] != [list(t) for t, _ in param_specs]:
            continue
        j = i - 1
        while j >= 0 and tokens[j] not in (';', '}', '{'):
            j -= 1
        head = strip_specifiers(tokens[j + 1:i])
        if return_type is not None and head != list(return_type):
            continue
        names = {bind: got_name for (_, bind), (_, got_name) in zip(param_specs, parsed) if bind}
        found.append(((k + 1, match_brace(tokens, k) - 1), names))
    return found


def one_free_definition(tokens, flat, return_type, name, param_specs, tag, label):
    """The single namespace-level definition matching return_type name(param_specs)."""
    found = free_definitions(tokens, flat, return_type, name, param_specs)
    assert len(found) == 1, f'{tag}: expected one free definition of {label}, found {len(found)}'
    return found[0]


ZERO_LITERALS = frozenset({'false', '0', '0u', '0U', '0l', '0L', '0ul', '0UL', '0ull', '0ULL', 'nullptr'})
INT_LITERAL_RE = re.compile(r'^(?:0[xX][0-9a-fA-F\']+|[0-9][0-9\']*)[uUlL]*$')


def paren_free(cond):
    """Strip matching outer parentheses from a token list."""
    while len(cond) > 1 and cond[0] == '(' and cond[-1] == ')' and skip_parens(cond, 0) == len(cond):
        cond = cond[1:-1]
    return cond


def is_nonzero_int(tok):
    """True when tok is an integer literal with a nonzero value."""
    if not INT_LITERAL_RE.match(tok):
        return False
    digits = tok.rstrip('uUlL').replace("'", '')
    try:
        return int(digits, 0) != 0
    except ValueError:
        return False


def is_always_false(cond):
    """True when cond is a constant false expression (`false`, `0`, `((false))`, `!true`)."""
    c = paren_free(list(cond))
    if len(c) == 1 and c[0] in ZERO_LITERALS:
        return True
    return len(c) >= 2 and c[0] == '!' and is_always_true(c[1:])


def is_always_true(cond):
    """True when cond is a constant true expression (`true`, `1`, `!false`)."""
    c = paren_free(list(cond))
    if len(c) == 1 and (c[0] == 'true' or is_nonzero_int(c[0])):
        return True
    return len(c) >= 2 and c[0] == '!' and is_always_false(c[1:])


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


def compound_sub_ranges(tokens, start):
    """The (lo, hi, is_dead) body ranges of a compound statement at start; empty for other statements."""
    tok = tokens[start]
    if tok == '{':
        return [(start + 1, match_brace(tokens, start) - 1, False)]
    if tok == 'do':
        return [(start + 1, statement_end(tokens, start + 1), False)]
    k = start + 1
    if tok == 'if' and tokens[k:k + 1] == ['constexpr']:
        k += 1
    if tok not in ('if', 'while', 'for') or tokens[k:k + 1] != ['(']:
        return []
    close = skip_parens(tokens, k)
    cond = tokens[k + 1:close - 1]
    body_end = statement_end(tokens, close)
    if tok == 'if':
        ranges = [(close, body_end, is_always_false(cond))]
        if tokens[body_end:body_end + 1] == ['else']:
            else_end = statement_end(tokens, body_end + 1)
            ranges.append((body_end + 1, else_end, is_always_true(cond)))
        return ranges
    if tok == 'while':
        return [(close, body_end, is_always_false(cond))]
    clauses = split_clauses(tokens, k + 1, close - 1, ';')
    dead = len(clauses) >= 2 and bool(clauses[1]) and is_always_false(clauses[1])
    return [(close, body_end, dead)]


def assert_stmt_on_path(tokens, body, target_start, tag, what):
    """Require target_start to be a reachable statement on the control-flow path of body (lo, hi)."""
    lo, hi = body
    while True:
        for s, e in statements(tokens, lo, hi):
            if s <= target_start < e:
                break
            if tokens[s] in JUMPS:
                raise AssertionError(f'{tag}: {what} comes after a {tokens[s]} statement')
        else:
            raise AssertionError(f'{tag}: {what} is not on the statement path of its function')
        if s == target_start:
            return
        sub = [r for r in compound_sub_ranges(tokens, s) if r[0] <= target_start < r[1]]
        if not sub:
            raise AssertionError(
                f'{tag}: {what} sits inside a lambda, local class or expression, not on the statement path')
        sub_lo, sub_hi, dead = sub[0]
        if dead:
            raise AssertionError(f'{tag}: {what} sits under an always-false condition')
        lo, hi = sub_lo, sub_hi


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


def helper_uses(tokens, flat, name):
    """Every non-declaration, non-definition reference to free helper name in tokens.

    Counts direct calls, parenthesized calls `(name)(...)`, and address-of references.
    """
    uses = []
    for i, tok in enumerate(tokens):
        if tok != name:
            continue
        if flat[i] and tokens[i - 1:i] == ['void'] and tokens[i + 1:i + 2] == ['(']:
            close = skip_parens(tokens, i + 1)
            k = close
            while k < len(tokens) and tokens[k] in ('const', 'noexcept'):
                k += 1
            if k < len(tokens) and tokens[k] in ('{', ';'):
                continue
        uses.append(i)
    return uses


def split_args(tokens, lo, hi):
    """The comma-separated arguments of tokens[lo:hi] at depth one, as a list of token lists."""
    return [arg for arg in split_clauses(tokens, lo, hi, ',') if arg]


def assert_no_stop_log_shadowing(tokens, body, fn_name):
    """Reject any non-guard occurrence (such as a local variable or lambda) of stop_log in body."""
    lo, hi = body
    for k in range(lo, hi):
        if tokens[k] != 'stop_log':
            continue
        if tokens[k - 2:k + 4] != GUARD:
            raise AssertionError(
                f'stop-log-binding: local declaration or non-guard use shadows stop_log() in {fn_name}()')


def guarded_call_on_path(tokens, flat, name, expected_args, func_body, required_range, tag):
    """Verify the single call of name() is directly guarded by if (stop_log()), has expected_args,
    lies inside required_range, and is reachable on the statement path of func_body."""
    uses = helper_uses(tokens, flat, name)
    assert len(uses) == 1, f'{tag}: {name}() has {len(uses)} call sites, expected one'
    at = uses[0]
    assert func_body[0] <= at < func_body[1], f'{tag}: the call of {name}() is not in its expected function'
    assert required_range[0] <= at < required_range[1], f'{tag}: the call of {name}() left its block'
    assert tokens[at + 1:at + 2] == ['('], f'{tag}: {name} is not called directly'
    close = skip_parens(tokens, at + 1)
    got_args = split_args(tokens, at + 2, close - 1)
    assert got_args == expected_args and tokens[close:close + 1] == [';'], (
        f'{tag}: {name}() arguments {got_args} != {expected_args}')
    if tokens[at - len(GUARD):at] == GUARD:
        guard_start = at - len(GUARD)
    elif tokens[at - len(GUARD) - 1:at] == GUARD + ['{'] and tokens[close + 1:close + 2] == ['}']:
        guard_start = at - len(GUARD) - 1
    else:
        raise AssertionError(f'{tag}: {name}() does not run only when stop_log() is on')
    assert_stmt_on_path(tokens, func_body, guard_start, tag, f'guarded {name}() call')
    return at


def assert_stop_log(tokens, flat):
    """The free uint32_t stop_log() switch: invoked cache initializer, exact env read and return."""
    all_zero = free_definitions(tokens, flat, None, 'stop_log', [])
    (lo, hi), _ = one_free_definition(
        tokens, flat, ['uint32_t'], 'stop_log', [], 'stop-log-reach', 'uint32_t stop_log()')
    assert len(all_zero) == 1, 'stop-log-reach: ambiguous free 0-arg stop_log() definitions'
    stmts = statements(tokens, lo, hi)
    assert len(stmts) >= 2, 'stop-log-reach: stop_log() does not cache and return the switch'
    ret_env = match_statement(tokens, stmts[-1][0], stmts[-1][1], ['return', ('v', 'on'), ';'])
    assert ret_env, 'stop-log-reach: stop_log() does not end by returning the cached switch'
    for s, _ in stmts[:-1]:
        assert tokens[s] not in JUMPS, 'stop-log-reach: stop_log() returns before it reads the environment'
    cache_head = ['static', 'const', 'uint32_t', ('v', 'on'), '=', '[', ']', '{']
    caches = []
    for s, e in stmts[:-1]:
        m = match_at(tokens, cache_head, s, ret_env)
        if not m:
            continue
        brace = s + len(cache_head) - 1
        close = match_brace(tokens, brace)
        if tokens[close:close + 3] == ['(', ')', ';'] and close + 3 == e:
            caches.append((brace + 1, close - 1))
    assert len(caches) == 1, 'stop-log-reach: stop_log() does not initialize the cache with one invoked lambda'
    inner = statements(tokens, caches[0][0], caches[0][1])
    assert len(inner) >= 2, 'stop-log-reach: the stop_log() initializer does not read and return the switch'
    for s, _ in inner[:-1]:
        assert tokens[s] not in JUMPS, 'stop-log-reach: the stop_log() initializer exits before reading the environment'
    env_pat = ['const', 'char', '*', ('v', 'guard'), '=', 'std', '::', 'getenv', '(', ('lit', 'env'), ')', ';']
    reads = [m for s, e in inner[:-1] if (m := match_statement(tokens, s, e, env_pat))]
    assert len(reads) == 1, (
        'stop-log-reach: the environment read is not a direct statement of the invoked stop_log() initializer')
    env = reads[0]
    assert env['env'] == '"MS_NATIVE_PVS_STOP_LOG"', (
        f'stop-log-env: stop_log() reads {env["env"]}, not "MS_NATIVE_PVS_STOP_LOG"')
    switch_ret = ['return', ('v', 'guard'), '&&', '!', 'std', '::', 'strcmp', '(',
                  ('v', 'guard'), ',', '"1"', ')', '?', '1u', ':', '0u', ';']
    assert match_statement(tokens, inner[-1][0], inner[-1][1], switch_ret, env), (
        'stop-log-exact-1: stop_log() does not return 1u only for exact "1" and 0u otherwise')


def body_statements(tokens, start):
    """The direct statements of a brace block or a single non-block statement starting at start."""
    if tokens[start] == '{':
        return statements(tokens, start + 1, match_brace(tokens, start) - 1)
    return [(start, statement_end(tokens, start))]


def assert_stop_table(tokens, flat, capacity):
    """The fixed capacity of the stop table, the record it writes, and the row and order it prints."""
    _, decl = one_token(tokens, ['StopSite', 'g_stop_sites', '[', ('num', 'cap'), ']', '=', '{', '}'],
                        tag='stop-table-capacity')
    assert decl['cap'] == str(capacity), f'stop-table-capacity: g_stop_sites declares {decl["cap"]}'
    note_range, note_params = one_free_definition(
        tokens, flat, ['void'], 'note_stop', NOTE_PARAM_SPECS, 'stop-table-record',
        'void note_stop(const spu_context&, const MotorstormPvsState&)')
    assert note_params.get('ctx') and note_params.get('state'), (
        'stop-table-record: note_stop() does not bind its context and state parameters')
    prnt_range, _ = one_free_definition(
        tokens, flat, ['void'], 'print_stop_sites', [], 'stop-site-print', 'void print_stop_sites()')

    struct = body_of(tokens, ['struct', 'StopSite'])
    struct_stmts = statements(struct, 0, len(struct))
    fields = tuple((struct[s], struct[s + 1]) for s, e in struct_stmts if e - s == 3 and struct[s + 2] == ';')
    assert len(struct_stmts) == len(STOP_SITE_DECL) and fields == STOP_SITE_DECL, (
        f'stop-table-record: StopSite fields {fields} != {STOP_SITE_DECL}')

    note_stmts = statements(tokens, note_range[0], note_range[1])
    ctx_name, state_name = note_params['ctx'], note_params['state']
    events_pat = ['const', 'uint32_t', ('v', 'events'), '=', ctx_name, '.', 'event_status',
                  '&', ctx_name, '.', 'event_mask', ';']
    events_hits = [m for s, e in note_stmts if (m := match_statement(tokens, s, e, events_pat))]
    assert len(events_hits) == 1, 'stop-table-record: note_stop() does not compute pending event bits'
    events = events_hits[0]

    free_pat = ['unsigned', ('v', 'free'), '=', ('num', 'cap'), ';']
    free_hits = [(s, m) for s, e in note_stmts if (m := match_statement(tokens, s, e, free_pat, decl))]
    assert len(free_hits) == 1, (
        f'stop-table-capacity: note_stop() does not initialize the free slot to {capacity}')
    free_at, free_decl = free_hits[0]

    scan_pat = ['for', '(', 'unsigned', ('v', 'i'), '=', '0', ';', ('v', 'i'), '<', ('num', 'cap'), ';', '++', ('v', 'i'), ')']
    note_loops = [(s, e) for s, e in note_stmts if tokens[s] == 'for']
    assert len(note_loops) == 1, f'stop-table-capacity: note_stop() does not scan the {capacity} slots once'
    scan_start, _ = note_loops[0]
    scan_env = match_at(tokens, scan_pat, scan_start, {**free_decl, **events})
    assert scan_env and free_at < scan_start, (
        f'stop-table-capacity: note_stop() does not scan the {capacity} slots once after free initialization')
    scan_inner = body_statements(tokens, scan_start + len(scan_pat))
    assert len(scan_inner) == 2, 'stop-table-record: note_stop() scan does not read and match each slot'
    site_env = match_statement(
        tokens, scan_inner[0][0], scan_inner[0][1],
        ['const', 'StopSite', '&', ('v', 'site'), '=', 'g_stop_sites', '[', ('v', 'i'), ']', ';'], scan_env)
    assert site_env, 'stop-table-record: note_stop() scan does not bind the current slot'
    if_start = scan_inner[1][0]
    free_head = ['if', '(', ('v', 'site'), '.', 'count', '==', '0', ')']
    assert match_at(tokens, free_head, if_start, site_env), (
        'stop-table-record: note_stop() scan does not check for a free slot')
    then_start = if_start + len(free_head)
    then_stmts = body_statements(tokens, then_start)
    assert len(then_stmts) == 1 and match_statement(
        tokens, then_stmts[0][0], then_stmts[0][1],
        ['if', '(', ('v', 'i'), '<', ('v', 'free'), ')', ('v', 'free'), '=', ('v', 'i'), ';'], site_env), (
        'stop-table-record: note_stop() scan does not select the first free slot')
    else_at = statement_end(tokens, then_start)
    key_head = ['else', 'if', '(', ('v', 'site'), '.', 'address', '==', state_name, '.', 'bail_pc', '&&',
                ('v', 'site'), '.', 'reason', '==', state_name, '.', 'stop_reason', '&&',
                ('v', 'site'), '.', 'events', '==', ('v', 'events'), ')']
    assert match_at(tokens, key_head, else_at, site_env), (
        'stop-table-record: note_stop() scan does not match address, reason and event bits')
    hit_stmts = body_statements(tokens, else_at + len(key_head))
    assert hit_stmts and match_statement(
        tokens, hit_stmts[0][0], hit_stmts[0][1],
        ['++', 'g_stop_sites', '[', ('v', 'i'), ']', '.', 'count', ';'], site_env), (
        'stop-table-record: a repeat hit does not increment the matching slot count')

    insert_pat = ['if', '(', ('v', 'free'), '<', ('num', 'cap'), ')', 'g_stop_sites', '[',
                  ('v', 'free'), ']', '=', 'StopSite', '{']
    insert_stmts = [(s, e) for s, e in note_stmts if match_at(tokens, insert_pat, s, free_decl)]
    assert len(insert_stmts) == 1, 'stop-table-capacity: note_stop() does not guard insertion by free < capacity'
    ins_start, ins_end = insert_stmts[0]
    record_tail = [state_name, '.', 'bail_pc', ',', state_name, '.', 'stop_reason', ',',
                   ('v', 'events'), ',', '1', '}', ';']
    assert match_at(tokens, insert_pat + record_tail, ins_start, {**decl, **free_decl, **events}), (
        'stop-table-record: note_stop() insertion does not store {bail_pc, stop_reason, events, 1}')
    else_pos = ins_start + len(insert_pat) + len(record_tail)
    else_stmts = body_statements(tokens, else_pos + 1) if tokens[else_pos:else_pos + 1] == ['else'] else []
    assert (len(else_stmts) == 1
            and tokens[else_stmts[0][0]:else_stmts[0][1]] == ['++', 'g_stop_other', ';']
            and statement_end(tokens, else_pos + 1) == ins_end), (
        'stop-table-overflow: overflow increment is not the else branch of free-slot insertion')
    one_token(tokens, ['uint64_t', 'g_stop_other', '=', '0', ';'], tag='stop-table-overflow')

    # print_stop_sites(): snapshot copy, active-slot selection, sort, rows and summary.
    prnt_stmts = statements(tokens, prnt_range[0], prnt_range[1])
    copy_hits = [m for s, e in prnt_stmts if (m := match_statement(
        tokens, s, e, ['StopSite', ('v', 'copy'), '[', ('num', 'cap'), ']', ';'], decl))]
    assert len(copy_hits) == 1, f'stop-table-capacity: print_stop_sites() does not declare a {capacity}-slot copy'
    order_hits = [m for s, e in prnt_stmts if (m := match_statement(
        tokens, s, e, ['unsigned', ('v', 'order'), '[', ('num', 'cap'), ']', ',', ('v', 'n'), '=', '0', ';'], decl))]
    assert len(order_hits) == 1, f'stop-table-capacity: print_stop_sites() does not declare a {capacity}-slot order'
    prnt_env = {**copy_hits[0], **order_hits[0]}

    prnt_loops = [(s, e) for s, e in prnt_stmts if tokens[s] == 'for']
    assert len(prnt_loops) == 4, 'stop-site-print: print_stop_sites() does not have copy, select, sort and row loops'
    copy_env = match_at(tokens, scan_pat, prnt_loops[0][0], prnt_env)
    assert copy_env, f'stop-table-capacity: print_stop_sites() does not copy the {capacity} slots'
    copy_body = body_statements(tokens, prnt_loops[0][0] + len(scan_pat))
    assert len(copy_body) == 1 and match_statement(
        tokens, copy_body[0][0], copy_body[0][1],
        [('v', 'copy'), '[', ('v', 'i'), ']', '=', 'g_stop_sites', '[', ('v', 'i'), ']', ';'], copy_env), (
        'stop-table-record: print_stop_sites() does not copy each stored stop site')

    sel_env = match_at(tokens, scan_pat, prnt_loops[1][0], prnt_env)
    assert sel_env, f'stop-table-capacity: print_stop_sites() does not scan the {capacity} slots to number active sites'
    sel_body = body_statements(tokens, prnt_loops[1][0] + len(scan_pat))
    assert len(sel_body) == 1 and match_statement(
        tokens, sel_body[0][0], sel_body[0][1],
        ['if', '(', ('v', 'copy'), '[', ('v', 'i'), ']', '.', 'count', ')',
         ('v', 'order'), '[', ('v', 'n'), '++', ']', '=', ('v', 'i'), ';'], sel_env), (
        'stop-site-print: print_stop_sites() does not collect each active slot index')

    # The sort loop: insertion sort by descending count with bound operands, shift, decrement, and store.
    sort_head = ['for', '(', 'unsigned', ('v', 'a'), '=', '1', ';', ('v', 'a'), '<', ('v', 'n'), ';', '++', ('v', 'a'), ')']
    sort_env = match_at(tokens, sort_head, prnt_loops[2][0], prnt_env)
    assert sort_env, 'stop-site-order: sort loop does not iterate from 1 to n'
    sort_stmts = body_statements(tokens, prnt_loops[2][0] + len(sort_head))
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
    other_hits = [m for s, e in prnt_stmts if (m := match_statement(
        tokens, s, e, ['const', 'uint64_t', ('v', 'other'), '=', 'g_stop_other', ';'], prnt_env))]
    assert len(other_hits) == 1, 'stop-table-overflow: print_stop_sites() does not snapshot g_stop_other'
    other_env = other_hits[0]
    summary_pat = ['fprintf', '(', 'stderr', ',', STOP_SUMMARY_FORMAT, ',', ('v', 'n'), ',', 'static_cast',
                   '<', 'unsigned', 'long', 'long', '>', '(', ('v', 'other'), ')', ')', ';']
    summary_hits = [m for s, e in prnt_stmts if (m := match_statement(tokens, s, e, summary_pat, other_env))]
    assert len(summary_hits) == 1, (
        'stop-table-overflow: summary line does not print the bound snapshot of g_stop_other')

    # The row loop: cover all n selected sites, bind copy[order[i]], and print the four fields in order.
    row_head = ['for', '(', 'unsigned', ('v', 'i'), '=', '0', ';', ('v', 'i'), '<', ('v', 'n'), ';', '++', ('v', 'i'), ')']
    row_env = match_at(tokens, row_head, prnt_loops[3][0], prnt_env)
    assert row_env, 'stop-site-print: row loop does not iterate over all selected stop sites'
    row_stmts = body_statements(tokens, prnt_loops[3][0] + len(row_head))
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


RAN_PARAM_SPECS = (
    (['const', 'spu_context', '*'], 'ctx'),
    (['const', 'MotorstormPvsState', '&'], 'state'),
)


def audit_pvs_stop_log(source):
    """Audit the MS_NATIVE_PVS_STOP_LOG switch and stop table in pvs_kernel_adapter.cpp.

    Returns the fixed stop-table capacity.
    """
    lexed = lex_cpp(source)
    directives, pp_indices = scan_preprocessor(lexed)
    assert_preprocessor(directives)
    tokens, _ = code_tokens_from_lexed(lexed, pp_indices)
    flat = namespace_flat(tokens)
    assert_stop_log(tokens, flat)

    report_body, _ = one_free_definition(
        tokens, flat, ['void'], 'report', [], 'print-stop-sites-guard', 'void report()')
    ran_body, ran_names = one_free_definition(
        tokens, flat, ['void'], 'ran', RAN_PARAM_SPECS, 'note-stop-guard',
        'void ran(const spu_context*, const MotorstormPvsState&)')
    assert ran_names.get('ctx') and ran_names.get('state'), (
        'note-stop-guard: ran() does not bind its context and state parameters')
    assert_no_stop_log_shadowing(tokens, ran_body, 'ran')
    assert_no_stop_log_shadowing(tokens, report_body, 'report')

    # The stop branch of ran(): note_stop() must sit on the execution path inside the stop branch.
    branch_pat = ['if', '(', ran_names['state'], '.', 'exit_kind', '==', 'MOTORSTORM_PVS_EXIT_STOP', ')']
    branch_hits = find_tokens(tokens, branch_pat, start=ran_body[0], stop=ran_body[1])
    assert len(branch_hits) == 1, 'note-stop-guard: ran() does not have one stop exit branch'
    branch = branch_hits[0][0]
    assert_stmt_on_path(tokens, ran_body, branch, 'note-stop-guard', 'the stop branch of ran()')
    branch_then = (branch + len(branch_pat), statement_end(tokens, branch + len(branch_pat)))
    guarded_call_on_path(
        tokens, flat, 'note_stop', [['*', ran_names['ctx']], [ran_names['state']]],
        ran_body, branch_then, 'note-stop-guard')
    guarded_call_on_path(
        tokens, flat, 'print_stop_sites', [], report_body, report_body, 'print-stop-sites-guard')

    caps = [env['cap'] for _, env in find_tokens(
        tokens, ['StopSite', 'g_stop_sites', '[', ('num', 'cap'), ']', '=', '{', '}'])]
    assert len(caps) == 1 and caps[0].isdigit() and int(caps[0]) > 0, (
        'stop-table-capacity: g_stop_sites does not declare a fixed positive capacity')
    capacity = int(caps[0])
    assert_stop_table(tokens, flat, capacity)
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
