"""Check the edge refresh of the read sync memo against the mark it skips, no GPU.

The CPU surface bind marks each surface for the read sync at every draw
(rsx_read_sync_memo_mark). The marks, the flag and the page bytes of a marked
range stay set. A second mark of a range changes one thing only: the page byte
of the page before the range, which the alias table can clear
(ppu_fm_window_end). vm_read_sync_mark_edge runs the edge hook of the PPU for
that page, and the memo skips a range it holds when that page is inside a
marked range or when the edge hook ran.

Compiles the production runtime/memory/guest_read_sync.c, the production
rsx_read_sync_memo.h and the production text of ppu_fm_page_or,
ppu_fm_mark_sync, ppu_fm_mark_sync_edge and ppu_fm_window_end over authored
page tables. A reference runs the memo rule of before the change (skip only
when the page before the range is inside a marked range). Directed steps and a
random schedule of binds (repeated, adjacent, isolated, at address 0, empty,
replaced slots) and alias window ends compare, after each bind, the result,
the marks, the flag, every page byte of the window and both memos. Four hook
modes: both hooks (ppu_fm_arm installs both), the mark hook only, the edge
hook only, none. With the edge hook, a repeated bind must not mark the range
again and must call the page-or function once, for the page before the range.
Without it, the calls must be those of the reference. A window end keeps the
route bits of ppu_fm_arm. A static audit checks the installer, the edge
function and the runtime rule. Mutants must fail.
No game input; no performance claim.
Run: python scripts/check_rsx_read_sync_edge.py
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VENDOR = ROOT / 'vendor/ps3recomp'
HEADER = VENDOR / 'include/ps3emu/ppu_fastmem.h'
SYNC_H = VENDOR / 'include/ps3emu/guest_read_sync.h'
LOADER = VENDOR / 'runtime/ppu/ppu_loader.cpp'
SYNC_C = VENDOR / 'runtime/memory/guest_read_sync.c'
MEMO = VENDOR / 'libs/video/rsx_read_sync_memo.h'
WINDOWS = os.name == 'nt'
MODES = ('edge', 'mark-only', 'edge-only', 'none')


def read(path):
    return path.read_text(encoding='utf-8').replace('\r\n', '\n')


def function(text, signature):
    start = text.index(signature)
    opening = text.index('{', start)
    clean = re.sub(r"/\*[\s\S]*?\*/|//[^\n]*|\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'",
                   lambda m: ' ' * len(m[0]), text)
    depth, i = 1, opening + 1
    while depth:
        depth += (clean[i] == '{') - (clean[i] == '}')
        i += 1
    return text[start:i]


def compact(text):
    return ' '.join(re.sub(r"/\*[\s\S]*?\*/|//[^\n]*", '', text).split())


def mutate(name, text, old, new):
    assert text.count(old) == 1, (name, text.count(old), old)
    return text.replace(old, new)


def compiler():
    if WINDOWS:
        if (ROOT / 'scripts/project.py').exists():
            sys.path.insert(0, str(ROOT / 'scripts'))
            from project import build_environment
            os.environ.update(build_environment())
        cc = os.environ.get('MV_CLANG') or shutil.which('clang-cl')
    else:
        cc = os.environ.get('CC') or shutil.which('cc') or shutil.which('clang')
    if not cc:
        raise SystemExit('C compiler required')
    return cc


# ------------------------------------------------------------------- the C fixture
FIXTURE = r'''
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#define vm_read_sync_mark_range production_mark_range
#include "ps3emu/guest_read_sync.h"
#undef vm_read_sync_mark_range

/* Every call of the production mark, from the memo and from the reference,
 * is counted. The mark hook is not installed in every mode, so its calls
 * cannot be the counter. */
static unsigned mark_calls;
static int vm_read_sync_mark_range(uint32_t address, uint64_t bytes);
static int vm_read_sync_mark_range(uint32_t address, uint64_t bytes)
{
    mark_calls++;
    return production_mark_range(address, bytes);
}

#define PPU_FM_PAGE_SHIFT 12
#define PPU_FM_PAGES      (1u << (32 - PPU_FM_PAGE_SHIFT))
#define PPU_FM_K_READ     @K_READ@
#define PPU_FM_K_WRITE    @K_WRITE@
#define PPU_FM_K_SYNC     @K_SYNC@
#define PPU_FM_K_ALIAS    @K_ALIAS@
#define PPU_FM_K_COH      @K_COH@
#define PPU_FM_K_SLOW_R   @K_SLOW_R@
#define PPU_FM_K_SLOW_W   @K_SLOW_W@
#define PPU_FM_ALIAS_IDENTITY 0u
#define PPU_FM_ALIAS_ALIAS    1u
#define PPU_FM_ALIAS_MIXED    2u

/* The page table of the fast memory path, authored: every page is plain. */
unsigned char ppu_fm_kind[PPU_FM_PAGES];
static unsigned char ppu_fm_page_kind(uint32_t e) { (void)e; return 0; }

/* Every call of the production page-or function, in order. */
static struct { uint32_t page; unsigned char bits; } calls[1u << 15];
static unsigned calls_n, edge_calls;
static void ppu_fm_page_or(uint32_t page, unsigned char bits);
static void log_call(uint32_t page, unsigned char bits)
{
    if (calls_n < sizeof calls / sizeof calls[0]) { calls[calls_n].page = page; calls[calls_n].bits = bits; }
    calls_n++;
}

#define ppu_fm_page_or production_page_or
@PAGE_OR@
#undef ppu_fm_page_or

/* The production hooks. Their page-or calls go through the counter above. */
#define ppu_fm_mark_sync production_mark_sync
#define ppu_fm_mark_sync_edge production_mark_sync_edge
@MARK@
@EDGE@
#undef ppu_fm_mark_sync
#undef ppu_fm_mark_sync_edge
@WINDOW_END@

static void ppu_fm_page_or(uint32_t page, unsigned char bits)
{
    log_call(page, bits);
    production_page_or(page, bits);
}
static void counting_mark_sync(unsigned first, unsigned last)
{
    production_mark_sync(first, last);
}
static void counting_edge(unsigned first)
{
    edge_calls++;
    production_mark_sync_edge(first);
}

#define RSX_READ_SYNC_MEMO_ENTRIES 16u   /* the fixture: slot replacements are frequent */
#include "rsx_read_sync_memo.h"

/* The memo rule of before the change: a range is skipped only when the page
 * before it is inside a marked range. */
static int reference_mark(rsx_read_sync_memo *memo, uint32_t address, uint64_t bytes)
{
    const uint32_t first = address >> 12;
    rsx_read_sync_memo_entry *slot = &memo->entry[rsx_read_sync_memo_slot(first)];
    if (slot->address == address && slot->bytes == bytes && slot->bytes
        && (!first || rsx_read_sync_memo_inside(memo, first - 1u)))
        return 0;
    const int result = vm_read_sync_mark_range(address, bytes);
    if (!result) rsx_read_sync_memo_record(memo, address, bytes);
    return result;
}

static int fails;
#define CHECK(c) do { if (!(c)) { printf("FAIL %s (line %d)\n", #c, __LINE__); if (++fails > 20) exit(1); } } while (0)

enum { W0 = 0x300u, WN = 1024u };        /* the window of the schedule: pages W0 .. W0 + WN - 1 */
enum { KP = 8u + WN + 2u };
static rsx_read_sync_memo prod_memo, ref_memo;
static unsigned total, edge_skips, old_skips, full_marks, ends;
static int edge_mode, mark_mode;

/* The marks and the page bytes of the pages of the schedule: 0 .. 7 and the
 * page before the window .. the page after it. */
static void snap(unsigned char *kinds, unsigned char *marks)
{
    unsigned n = 0;
    for (uint32_t p = 0; p < 8; p++) { kinds[n] = ppu_fm_kind[p]; marks[n] = (unsigned char)vm_read_sync_pages[p]; n++; }
    for (uint32_t p = W0 - 1; p < W0 + WN + 1; p++) {
        kinds[n] = ppu_fm_kind[p]; marks[n] = (unsigned char)vm_read_sync_pages[p]; n++;
    }
}

/* One bind of a range: the production memo, then the reference. */
static void step(uint32_t address, uint64_t bytes)
{
    unsigned char kp[KP], mp[KP], kr[KP], mr[KP];
    const uint32_t first = address >> 12;
    const int inside = first && rsx_read_sync_memo_inside(&prod_memo, first - 1u);
    calls_n = mark_calls = edge_calls = 0;
    const int rp = rsx_read_sync_memo_mark(&prod_memo, address, bytes);
    const unsigned mark_p = mark_calls, edge_p = edge_calls, calls_p = calls_n;
    const uint32_t page_p = calls_n ? calls[0].page : 0;
    const unsigned char bits_p = calls_n ? calls[0].bits : 0;
    const unsigned flag_p = vm_read_sync_any;
    snap(kp, mp);
    calls_n = mark_calls = edge_calls = 0;
    const int rr = reference_mark(&ref_memo, address, bytes);
    const unsigned mark_r = mark_calls, calls_r = calls_n;
    const unsigned flag_r = vm_read_sync_any;
    snap(kr, mr);
    total++;
    CHECK(rp == rr);
    if (rp) return;                        /* the range is not markable: nothing changed */
    /* The same state after the bind: flag, marks, page bytes, memo. */
    CHECK(flag_p == flag_r && flag_p != 0);
    CHECK(!memcmp(kp, kr, sizeof kp) && !memcmp(mp, mr, sizeof mp));
    CHECK(!memcmp(&prod_memo, &ref_memo, sizeof prod_memo));
    if (!mark_p) { if (mark_r) edge_skips++; else old_skips++; }
    else full_marks++;
    if (!edge_mode) {
        /* The behavior of before the change: the same calls as the reference. */
        CHECK(mark_p == mark_r && edge_p == 0 && calls_p == calls_r);
    } else if (!mark_p) {
        /* Skipped. The reference skips too, or this is the new case. A skipped
         * bind touches the page before the range only, once. */
        CHECK(calls_p == (inside ? 0u : (first ? 1u : 0u)));
        if (calls_p) CHECK(page_p == first - 1u && bits_p == (PPU_FM_K_READ | PPU_FM_K_WRITE));
    } else {
        /* Marked again: the reference marks again too, with the same calls. */
        CHECK(mark_r == 1 && calls_p == calls_r);
    }
}

static void window_end(uint32_t page, int state)
{
    ppu_fm_window_end(page, state);
    ends++;
}

static unsigned seed = 20261129u;
static unsigned rnd(void) { seed = seed * 1103515245u + 12345u; return seed >> 8; }

int main(int argc, char **argv)
{
    const char *mode = argc > 1 ? argv[1] : "edge";
    if (!strcmp(mode, "edge")) {
        vm_read_sync_set_mark_hook(counting_mark_sync);
        vm_read_sync_set_edge_hook(counting_edge);
        edge_mode = mark_mode = 1;
    } else if (!strcmp(mode, "mark-only")) {
        vm_read_sync_set_mark_hook(counting_mark_sync);
        mark_mode = 1;
    } else if (!strcmp(mode, "edge-only")) {
        vm_read_sync_set_edge_hook(counting_edge);   /* the runtime must answer 0: no mark hook */
    } else if (strcmp(mode, "none")) {
        printf("FAIL mode %s\n", mode);
        return 1;
    }
    CHECK(vm_read_sync_mark_edge(0) == 0);     /* no page before page 0 */
    CHECK(vm_read_sync_mark_edge(5) == edge_mode);

    /* 1. An isolated range of four pages: the page before it is in no marked range. */
    const uint32_t iso = (W0 + 16u) << 12;
    step(iso, 4u << 12);
    step(iso, 4u << 12);
    if (edge_mode) CHECK(edge_skips == 1 && old_skips == 0 && full_marks == 1);   /* the new case */
    else CHECK(edge_skips == 0 && old_skips == 0 && full_marks == 2);
    /* 2. The alias table clears the route bits of the page before the range.
     *    The next bind sets the route bits again: by the edge hook, or by the mark. */
    window_end(W0 + 15u, PPU_FM_ALIAS_IDENTITY);
    CHECK(!(ppu_fm_kind[W0 + 15u] & PPU_FM_K_READ));
    step(iso, 4u << 12);
    if (mark_mode) CHECK(ppu_fm_kind[W0 + 15u] & PPU_FM_K_READ);
    if (edge_mode) CHECK(edge_skips == 2 && full_marks == 1);
    else CHECK(edge_skips == 0 && full_marks == 3);
    /* The page bytes of the range stay: a page with PPU_FM_K_SYNC keeps them. */
    window_end(W0 + 17u, PPU_FM_ALIAS_ALIAS);
    if (mark_mode)
        CHECK((ppu_fm_kind[W0 + 17u] & (PPU_FM_K_READ | PPU_FM_K_SYNC)) == (PPU_FM_K_READ | PPU_FM_K_SYNC));
    /* 2b. The route bits of ppu_fm_arm stay through a window end too. */
    ppu_fm_kind[W0 + 17u] |= (unsigned char)(PPU_FM_K_SLOW_R | PPU_FM_K_SLOW_W);
    window_end(W0 + 17u, PPU_FM_ALIAS_MIXED);
    CHECK((ppu_fm_kind[W0 + 17u] & (PPU_FM_K_SLOW_R | PPU_FM_K_SLOW_W)) == (PPU_FM_K_SLOW_R | PPU_FM_K_SLOW_W));
    CHECK((ppu_fm_kind[W0 + 17u] & (PPU_FM_K_READ | PPU_FM_K_WRITE)) == (PPU_FM_K_READ | PPU_FM_K_WRITE));
    /* 3. A range at address 0 has no page before it: both rules skip it. */
    step(0, 2u << 12);
    step(0, 2u << 12);
    CHECK(old_skips == 1);
    if (edge_mode) CHECK(edge_skips == 2); else CHECK(edge_skips == 0);
    /* 4. Adjacent ranges: the page before the second is inside the first. Both skip. */
    step((W0 + 32u) << 12, 4u << 12);
    step((W0 + 36u) << 12, 4u << 12);
    step((W0 + 36u) << 12, 4u << 12);
    CHECK(old_skips == 2);
    /* 5. An empty range fails for both and marks nothing. */
    step(iso, 0);
    /* 6. A range past the end of the guest space fails for both. */
    step(0xFFFFF000u, 0x2000u);

    /* 7. Random schedule: surfaces, slot replacements, alias window ends. */
    enum { SURF = 20 };
    uint32_t page[SURF];
    uint64_t bytes[SURF];
    for (unsigned i = 0; i < 6; i++) { page[i] = W0 + 48u + 3u * i; bytes[i] = 3u << 12; }        /* a chain */
    for (unsigned i = 0; i < 6; i++) { page[6 + i] = W0 + 96u + 7u * i; bytes[6 + i] = (2u + i % 3u) << 12; }
    for (unsigned i = 0; i < 8; i++) { page[12 + i] = W0 + 160u + 17u * i; bytes[12 + i] = (1u + i % 2u) << 12; }
    for (int s = 0; s < 4000; ++s) {
        const unsigned r = rnd() % 10u;
        if (r < 7u) {
            if (rnd() % 5u) { const unsigned i = rnd() % SURF; step(page[i] << 12, bytes[i]); }
            else {   /* two zones: over the gaps of the surfaces, and far from them */
                const unsigned p = rnd() % 2u ? W0 + 200u + rnd() % 180u : W0 + 400u + rnd() % 600u;
                step(p << 12, (1u + rnd() % 6u) << 12);
            }
        } else {
            window_end(W0 - 1u + rnd() % (WN + 1u), (int)(rnd() % 3u));
        }
    }
    printf("%s: read sync edge, hooks %s: %u binds, %u skipped by the edge hook, %u skipped as before, "
           "%u marked again, %u window ends\n", fails ? "COUNTS" : "PASS", mode, total, edge_skips, old_skips,
           full_marks, ends);
    if (edge_mode) CHECK(edge_skips > 300u && old_skips > 30u);
    if (mark_mode) CHECK(full_marks > 40u);
    CHECK(ends > 900u && total > 2500u);
    if (fails) return 1;
    return 0;
}
'''

INSTALLER = ('    vm_read_sync_set_mark_hook(ppu_fm_mark_sync);\n'
             '    vm_read_sync_set_edge_hook(ppu_fm_mark_sync_edge);\n')
RUNTIME = ('    if(!first_page||!s_mark_hook||!s_edge_hook) return 0;\n'
           '    s_edge_hook(first_page);\n'
           '    return 1;\n')
MEMO_EDGE = ('        && (!first || rsx_read_sync_memo_inside(memo, first - 1u)\n'
             '            || vm_read_sync_mark_edge(first)))\n')
EDGE_BODY = ('{\n'
             '    if (!first) return;   /* the runtime does not call the hook for page 0 */\n'
             '    ppu_fm_page_or(first - 1u, (unsigned char)(PPU_FM_K_READ | PPU_FM_K_WRITE));\n'
             '}\n')
MARK_BODY = ('{\n'
             '    if (first > 0) ppu_fm_page_or(first - 1u, (unsigned char)(PPU_FM_K_READ | PPU_FM_K_WRITE));\n'
             '    for (unsigned p = first; p <= last; p++)\n'
             '        ppu_fm_page_or(p, (unsigned char)(PPU_FM_K_READ | PPU_FM_K_WRITE | PPU_FM_K_SYNC));\n'
             '}\n')
EDGE_LINE = '    if (first > 0) ppu_fm_page_or(first - 1u, (unsigned char)(PPU_FM_K_READ | PPU_FM_K_WRITE));\n'


def parts():
    """The production texts: the functions of the page bytes, the memo, the runtime."""
    header, loader, sync_c = read(HEADER), read(LOADER), read(SYNC_C)

    def constant(name):
        match = re.search(r'#define\s+%s\s+(0x[0-9A-Fa-f]+u|\d+u)\b' % name, header)
        assert match, name
        return match.group(1)

    names = ('PPU_FM_K_READ', 'PPU_FM_K_WRITE', 'PPU_FM_K_SYNC', 'PPU_FM_K_ALIAS', 'PPU_FM_K_COH',
             'PPU_FM_K_SLOW_R', 'PPU_FM_K_SLOW_W')
    return {'page_or': function(header, 'static __inline void ppu_fm_page_or('),
            'mark': function(loader, 'static void ppu_fm_mark_sync('),
            'edge': function(loader, 'static void ppu_fm_mark_sync_edge('),
            'window_end': function(loader, 'extern "C" void ppu_fm_window_end(unsigned page, int state)'
                           ).replace('extern "C" ', ''),
            'memo': read(MEMO), 'sync_c': sync_c, 'sync_h': read(SYNC_H), 'loader': loader,
            'kinds': {name: constant(name) for name in names}}


def audit(texts):
    """The installer, the two PPU functions, the runtime rule and the memo text."""
    arm = function(texts['loader'], 'extern "C" void ppu_fm_arm(void)')
    assert arm.count('#if PPU_FM4\n' + INSTALLER + '#endif\n') == 1, \
        'ppu_fm_arm installs the edge hook next to the mark hook, in the PPU_FM4 block'
    assert texts['loader'].count('vm_read_sync_set_edge_hook(') == 1, 'one installer of the edge hook'
    for name, body in (('mark', MARK_BODY), ('edge', EDGE_BODY)):
        text = texts[name]
        assert compact(text[text.index('{'):]) == compact(body), 'ppu_fm_%s changed' % name
    sync_c = texts['sync_c']
    assert sync_c.count(RUNTIME) == 1, 'vm_read_sync_mark_edge: both hooks, or answer 0'
    assert sync_c.count('void vm_read_sync_set_edge_hook(vm_read_sync_edge_hook hook) {\n'
                        '    s_edge_hook=hook;\n') == 1, 'the edge hook setter'
    mark = function(sync_c, 'int vm_read_sync_mark_range(uint32_t address, uint64_t bytes) ')
    assert mark.count('if(!bytes || bytes>UINT64_C(0x100000000)-(uint64_t)address) return -1;') == 1 \
        and mark.index('for(unsigned page=first;page<=last;page++)') < mark.index('vm_read_sync_any,1') \
        < mark.index('if(s_mark_hook)s_mark_hook(first,last);'), 'the mark range order: pages, flag, hook'
    assert texts['sync_h'].count('typedef void (*vm_read_sync_edge_hook)(unsigned first_page);\n'
                                 'void vm_read_sync_set_edge_hook(vm_read_sync_edge_hook hook);') == 1 \
        and texts['sync_h'].count('int vm_read_sync_mark_edge(unsigned first_page);') == 1, 'the header declares the API'
    assert texts['memo'].count(MEMO_EDGE) == 1, 'the memo consults the edge after the inside test'
    inside = function(texts['memo'], 'static int rsx_read_sync_memo_mark(')
    assert inside.count('    const int result = vm_read_sync_mark_range(address, bytes);\n'
                        '    if (!result) rsx_read_sync_memo_record(memo, address, bytes);\n') == 1, \
        'a range that is not skipped is marked and recorded'


AUDIT_MUTANTS = [
    ('installer-removed', 'loader', INSTALLER, '    vm_read_sync_set_mark_hook(ppu_fm_mark_sync);\n'),
    ('installer-outside-fm4', 'loader', '#if PPU_FM4\n' + INSTALLER, INSTALLER),
    ('edge-sets-sync', 'edge', '(unsigned char)(PPU_FM_K_READ | PPU_FM_K_WRITE));\n}', '(unsigned char)(PPU_FM_K_READ | PPU_FM_K_SYNC));\n}'),
    ('edge-sets-first-page', 'edge', 'ppu_fm_page_or(first - 1u,', 'ppu_fm_page_or(first,'),
    ('mark-loses-the-edge', 'mark', EDGE_LINE, ''),
    ('runtime-without-mark-rule', 'sync_c', RUNTIME, RUNTIME.replace('!s_mark_hook||', '')),
    ('runtime-answers-yes', 'sync_c', RUNTIME.replace('    s_edge_hook(first_page);\n    return 1;\n', ''),
                            RUNTIME.replace('    s_edge_hook(first_page);\n    return 1;\n', '    return 1;\n')),
    ('memo-without-edge', 'memo', MEMO_EDGE, MEMO_EDGE.replace('            || vm_read_sync_mark_edge(first)))\n', '))\n')),
]

RUNTIME_MUTANTS = [
    # (name, part, anchor, replacement, mode, failure)
    ('edge-call-removed', 'memo', MEMO_EDGE, MEMO_EDGE.replace('            || vm_read_sync_mark_edge(first)))\n', '))\n'),
     'edge', 'edge_skips == 1 && old_skips == 0 && full_marks == 1'),
    ('edge-marks-whole-range', 'edge', '    ppu_fm_page_or(first - 1u, (unsigned char)(PPU_FM_K_READ | PPU_FM_K_WRITE));',
     '    production_mark_sync(first, first + 4095u);', 'edge',
     'calls_p == (inside ? 0u : (first ? 1u : 0u))'),
    ('edge-sets-first-page', 'edge', 'ppu_fm_page_or(first - 1u,', 'ppu_fm_page_or(first,', 'edge',
     '!memcmp(kp, kr, sizeof kp) && !memcmp(mp, mr, sizeof mp)'),
    ('runtime-without-mark-rule', 'sync_c', RUNTIME, RUNTIME.replace('!s_mark_hook||', ''), 'edge-only',
     'mark_p == mark_r && edge_p == 0 && calls_p == calls_r'),
    ('runtime-answers-yes', 'sync_c',
     RUNTIME.replace('    s_edge_hook(first_page);\n    return 1;\n', ''),
     RUNTIME.replace('    s_edge_hook(first_page);\n    return 1;\n', '    return 1;\n'), 'edge',
     'calls_p == (inside ? 0u : (first ? 1u : 0u))'),
    ('memo-skips-without-refresh', 'memo', MEMO_EDGE,
     MEMO_EDGE.replace('|| vm_read_sync_mark_edge(first)))', '|| 1))'), 'edge',
     '!memcmp(kp, kr, sizeof kp) && !memcmp(mp, mr, sizeof mp)'),
    ('memo-drops-the-inside-test', 'memo', MEMO_EDGE,
     '        && (!first || vm_read_sync_mark_edge(first)))\n', 'edge',
     'calls_p == (inside ? 0u : (first ? 1u : 0u))'),
    ('window-end-loses-the-route-bits-of-the-arm', 'window_end',
     '        next |= (unsigned char)(old & (PPU_FM_K_SLOW_R | PPU_FM_K_SLOW_W));\n', '', 'edge',
     '(ppu_fm_kind[W0 + 17u] & (PPU_FM_K_SLOW_R | PPU_FM_K_SLOW_W)) == (PPU_FM_K_SLOW_R | PPU_FM_K_SLOW_W)'),
]


def source(texts):
    text = FIXTURE
    for name, value in texts['kinds'].items():
        text = text.replace('@K_%s@' % name[len('PPU_FM_K_'):], value)
    assert '@K_' not in text
    return (text.replace('@PAGE_OR@\n', texts['page_or'] + '\n').replace('@MARK@\n', texts['mark'] + '\n')
            .replace('@EDGE@\n', texts['edge'] + '\n').replace('@WINDOW_END@\n', texts['window_end'] + '\n'))


def build(cc, texts, out, name):
    out.mkdir(parents=True, exist_ok=True)
    (out / 'guest_read_sync.c').write_text(texts['sync_c'], encoding='utf-8')
    (out / 'fixture.c').write_text(source(texts), encoding='utf-8')
    (out / 'rsx_read_sync_memo.h').write_text(texts['memo'], encoding='utf-8')   # the fixture finds this copy first
    exe = out / (name + ('.exe' if WINDOWS else ''))
    include = [str(VENDOR / 'include'), str(VENDOR / 'libs' / 'video')]   # the memo header sits in libs/video
    if WINDOWS:
        command = [cc, '/nologo', '/TC', '/O2', '/UNDEBUG', '/D_CRT_SECURE_NO_WARNINGS', '/Dvm_read_sync_mark_range=production_mark_range'] + [
                   '/I' + p for p in include] + [str(out / 'fixture.c'), str(out / 'guest_read_sync.c'),
                   '/Fo' + str(out) + os.sep, '/Fe' + str(exe)]
    else:
        command = [cc, '-std=c11', '-O2', '-UNDEBUG', '-Dvm_read_sync_mark_range=production_mark_range'] + [
            '-I' + p for p in include] + [str(out / 'fixture.c'), str(out / 'guest_read_sync.c'), '-o', str(exe)]
    result = subprocess.run(command, capture_output=True, text=True, errors='replace', timeout=300)
    if result.returncode:
        raise AssertionError('compile failed: %s\n%s%s' % (command, result.stdout, result.stderr))
    return exe


def run(exe, mode):
    return subprocess.run([str(exe), mode], capture_output=True, text=True, errors='replace', timeout=120)


def main():
    cc = compiler()
    texts = parts()
    audit(texts)
    print('audit: installer, ppu_fm_mark_sync, ppu_fm_mark_sync_edge, runtime rule, memo')
    for name, part, before, after in AUDIT_MUTANTS:
        changed = dict(texts)
        changed[part] = mutate(name, texts[part], before, after)
        try:
            audit(changed)
        except (AssertionError, ValueError):
            print('audit mutant', name, 'caught')
            continue
        raise AssertionError('audit mutant survived: ' + name)
    with tempfile.TemporaryDirectory(prefix='rsx-read-sync-edge-') as directory:
        out = Path(directory)
        exe = build(cc, texts, out / 'actual', 'fixture')
        for mode in MODES:
            result = run(exe, mode)
            assert result.returncode == 0 and result.stdout.startswith('PASS'), (mode, result)
            print(result.stdout.strip())
        for name, part, before, after, mode, failure in RUNTIME_MUTANTS:
            changed = dict(texts)
            changed[part] = mutate(name, texts[part], before, after)
            result = run(build(cc, changed, out / name, 'mutant'), mode)
            assert result.returncode != 0 and 'FAIL ' + failure in result.stdout, (name, result)
            print('mutant', name, 'caught:', failure)
    print('PASS: read sync edge refresh answers as the mark it skips; hooks, runtime, memo and mutants')


if __name__ == '__main__':
    main()
