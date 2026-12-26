"""Compared pages of the guest write watch (PS3RECOMP_VM_WATCH_COMPARE): game-free checks.

Static data often shares its first or last host page with a value that the
title writes every frame. With the switch on, a page that faults often is no
longer protected: the watch compares the bytes of the asking span with a copy.

Compiles the vendored runtime/memory/vm_watch.c and drives it:
- after the set number of faults the neighbour's writes fault no more, and the
  static span stays clean on its first epoch;
- a write to any byte of the span dirties it, one to the byte before or after
  it does not;
- a new watch by one reader does not turn an older reader of the same bytes
  clean;
- a span over several pages has its other pages protected as before;
- a decommit, a commit, an announced OS write and a preserving watch take the
  page out of the comparison;
- a page goes back to the normal watch after its time;
- more hot pages than the copy pool holds stay correct;
- a concurrent writer is never missed;
- without the switch nothing changes: every write after a watch faults.
Mutants of the source must fail.

No GPU, no game data, no performance claim. Run: python scripts/check_vm_watch_compare.py
"""
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_rsx_texture_watch as base  # noqa: E402

TEST = r'''
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "vm_watch.h"
#ifdef _WIN32
  #include <windows.h>
  static void nap(unsigned ms) { Sleep(ms); }
#else
  #include <pthread.h>
  #include <sys/mman.h>
  #include <time.h>
  #include <unistd.h>
  static void nap(unsigned ms) { usleep(ms * 1000u); }
#endif
uint8_t* vm_base;
static int fails;
#define CHECK(c) do { if (!(c)) { printf("FAIL line %d: %s\n", __LINE__, #c); fails++; } } while (0)
static uint32_t PG;                                   /* host page */
static uint64_t faults(void) { vm_watch_stats_t s; vm_watch_stats(&s); return s.faults; }
static uint64_t compared(void) { vm_watch_stats_t s; vm_watch_stats(&s); return s.compared; }
static void put(uint32_t ea, uint8_t v) { *(volatile uint8_t*)(vm_base + ea) = v; }
/* Frames of a title: the neighbour byte at `hot` changes, then the span is
 * asked for and watched again when it is not clean. */
static uint64_t frames(uint32_t ea, uint32_t len, uint32_t hot, int n)
{
    uint64_t e = vm_watch(ea, len);
    for (int i = 0; i < n; i++) {
        put(hot, (uint8_t)(vm_base[hot] + 1));
        if (!vm_clean_since(ea, len, e)) e = vm_watch(ea, len);
    }
    return e;
}

static volatile int stop;
#ifdef _WIN32
static DWORD WINAPI writer(void* a)
#else
static void* writer(void* a)
#endif
{
    const uint32_t ea = *(uint32_t*)a; uint32_t i = 0;
    while (!stop) {   /* each value is new: no write is undone */
        ++i; *(volatile uint32_t*)(vm_base + ea + ((i * 64u) & 0xFFFu)) = i;
        if (!(i & 1023u)) nap(0);
    }
    return 0;
}

int main(void)
{
#ifdef _WIN32
    SYSTEM_INFO si; GetSystemInfo(&si); PG = si.dwPageSize;
    vm_base = (uint8_t*)VirtualAlloc(NULL, 0x100000000ull, MEM_RESERVE, PAGE_READWRITE);
    if (!vm_base || !VirtualAlloc(vm_base + 0x100000, 0x2000000, MEM_COMMIT, PAGE_READWRITE)) return 2;
#else
    PG = (uint32_t)sysconf(_SC_PAGESIZE);
    vm_base = (uint8_t*)mmap(NULL, 0x100000000ull, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS | MAP_NORESERVE, -1, 0);
    if (vm_base == MAP_FAILED) return 2;
#endif
    if (!vm_watch_enable()) return 2;
    const uint32_t a = 0x100000u, len = 0x900u, lo = a + 0x210u, hot = a + 0xF00u;
    for (uint32_t i = 0; i < 4u * PG; i++) vm_base[a + i] = (uint8_t)(i * 7u);

    uint64_t e = frames(lo, len, hot, 40);
    uint64_t f = faults();
    if (!getenv("PS3RECOMP_VM_WATCH_COMPARE")) {      /* off: a fault for each frame */
        CHECK(f == 40 && compared() == 0);
        printf("off: faults=%llu\n", (unsigned long long)f); puts(fails ? "FAILED" : "PASS"); return fails ? 3 : 0;
    }
#ifdef KEEP_TEST
    CHECK(compared() == 1);
    const uint64_t other = vm_watch(a + 0xB00u, 0x80);
    CHECK(vm_clean_since(a + 0xB00u, 0x80, other));
    put(a + 0xB10u, (uint8_t)(vm_base[a + 0xB10u] ^ 1));
    nap(CMP_KEEP_MS + 150u);
    CHECK(!vm_clean_since(lo, len, e));               /* back to the watch */
    e = vm_watch(lo, len);
    /* Another reader's bytes changed during the comparison. The new
     * protection of the page must not hide that. */
    CHECK(vm_clean_since(lo, len, e) && !vm_clean_since(a + 0xB00u, 0x80, other));
    f = faults(); put(hot, 9); CHECK(faults() == f + 1 && !vm_clean_since(lo, len, e));
    e = frames(lo, len, hot, 40);
    CHECK(compared() == 2 && vm_clean_since(lo, len, e));
#else
    CHECK(f == 8 && compared() == 1);
    /* The neighbour writes on: no fault, and the first epoch stays good. */
    for (int i = 0; i < 1000; i++) { put(hot, (uint8_t)i); if (i % 10 == 0) CHECK(vm_clean_since(lo, len, e)); }
    CHECK(faults() == f);
    /* Every byte of the span counts, and only those. */
    CHECK(vm_clean_since(lo, len, e));
    put(lo - 1, 1); put(lo + len, 1);
    CHECK(vm_clean_since(lo, len, e));
    unsigned missed = 0;
    for (uint32_t i = 0; i < len; i++) {
        const uint8_t v = vm_base[lo + i];
        put(lo + i, (uint8_t)(v ^ 1));
        missed += vm_clean_since(lo, len, e) != 0;
        put(lo + i, v);
    }
    CHECK(missed == 0 && vm_clean_since(lo, len, e));  /* put back: the same content */
    /* Two readers of the same bytes. The second sees new bytes and watches:
     * the first one still holds the old ones. */
    uint64_t e2 = vm_watch(lo + 0x100, 0x80);
    CHECK(vm_clean_since(lo + 0x100, 0x80, e2));
    put(lo + 0x140, (uint8_t)(vm_base[lo + 0x140] ^ 0xFF));
    CHECK(!vm_clean_since(lo, len, e) && !vm_clean_since(lo + 0x100, 0x80, e2));
    e2 = vm_watch(lo + 0x100, 0x80);
    CHECK(vm_clean_since(lo + 0x100, 0x80, e2) && !vm_clean_since(lo, len, e));
    CHECK(vm_clean_since(lo + 0x400, 0x100, e));       /* bytes far from it */
    e = vm_watch(lo, len);
    CHECK(vm_clean_since(lo, len, e) && vm_clean_since(lo + 0x100, 0x80, e2));

    /* A long span: its first page is compared, the others are protected. */
    const uint32_t end = a + 3u * PG + 0x40u;
    e = vm_watch(lo, end - lo);
    f = faults();
    CHECK(e && vm_clean_since(lo, end - lo, e));
    put(hot - 0xE00u, 1);                              /* below lo, in the first page */
    CHECK(vm_clean_since(lo, end - lo, e) && faults() == f);
    put(a + 2u * PG + 5u, 77);
    CHECK(!vm_clean_since(lo, end - lo, e) && faults() == f + 1);

    /* An announced OS write: the page is refused from then on. */
    const uint32_t b = 0x200000u; memset(vm_base + b, 3, PG);
    e = frames(b, 0x100, b + 0x800, 20);
    CHECK(compared() == 2 && vm_clean_since(b, 0x100, e));
    vm_note_write(b + 0x900, 4);
    CHECK(!vm_clean_since(b, 0x100, e) && vm_watch(b, 0x100) == 0);

    /* A protection change: out of the comparison before the call, and a page
     * without memory is never read. */
    const uint32_t c = 0x300000u; memset(vm_base + c, 4, PG);
    e = frames(c, 0x100, c + 0x800, 20);
    CHECK(compared() == 3 && vm_clean_since(c, 0x100, e));
    vm_watch_change_begin(vm_base + c, PG);
#ifdef _WIN32
    VirtualFree(vm_base + c, PG, MEM_DECOMMIT);
#else
    mprotect(vm_base + c, PG, PROT_NONE);
#endif
    vm_watch_change_end(vm_base + c, PG, 0);
    CHECK(!vm_clean_since(c, 0x100, e) && vm_watch(c, 0x100) == 0);
#ifdef _WIN32
    VirtualAlloc(vm_base + c, PG, MEM_COMMIT, PAGE_READWRITE);
#else
    mprotect(vm_base + c, PG, PROT_READ | PROT_WRITE);
#endif
    vm_watch_change_begin(vm_base + c, PG); vm_watch_change_end(vm_base + c, PG, 1);
    CHECK(!vm_clean_since(c, 0x100, e));

    /* A preserving watch needs the fault. */
    const uint32_t d = 0x400000u; memset(vm_base + d, 5, PG);
    e = frames(d, 0x100, d + 0x800, 20);
    CHECK(compared() == 4 && vm_clean_since(d, 0x100, e));
    int s = vm_preserve_begin(); CHECK(s != 0);
    CHECK(vm_watch_preserve(d, 0x1000) != 0);
    CHECK(vm_preserve_seal(s) != 0);
    f = faults(); put(d + 0x20, 99); CHECK(faults() == f + 1);
    uint8_t was = 0; CHECK(vm_preserve_read(s, d + 0x20, &was, 1, NULL) == 0 && was == 5);
    vm_preserve_end(s);
    CHECK(!vm_clean_since(d, 0x100, e));

    /* More hot pages than copies: the rest keep the normal watch. */
    enum { MANY = 1200 };
    const uint32_t m = 0x800000u; static uint64_t me[MANY];
    memset(vm_base + m, 6, (size_t)MANY * PG);
    for (int k = 0; k < 12; k++)
        for (uint32_t i = 0; i < MANY; i++) { me[i] = vm_watch(m + i * PG, 0x100); put(m + i * PG + 0x800u, (uint8_t)k); }
    for (uint32_t i = 0; i < MANY; i++) me[i] = vm_watch(m + i * PG, 0x100);
    unsigned wrong = 0, stay = 0;
    f = faults();
    for (uint32_t i = 0; i < MANY; i++) {
        wrong += !vm_clean_since(m + i * PG, 0x100, me[i]);
        put(m + i * PG + 0x800u, 200); stay += vm_clean_since(m + i * PG, 0x100, me[i]) != 0;
        put(m + i * PG + 0x20u, 201); wrong += vm_clean_since(m + i * PG, 0x100, me[i]) != 0;
    }
    CHECK(wrong == 0 && stay > 900 && stay <= 1024 && faults() - f == MANY - stay);

    /* A concurrent writer of the span itself. */
    static uint8_t snap[0x1000]; uint32_t w = 0x1F00000u; unsigned clean = 0, dirty = 0, late = 0;
    memset(vm_base + w, 0, PG);
#ifdef _WIN32
    HANDLE th = CreateThread(NULL, 0, writer, &w, 0, NULL);
#else
    pthread_t th; pthread_create(&th, NULL, writer, &w);
#endif
    for (int k = 0; k < 20000; k++) {
        const uint64_t h = vm_watch(w, 0x1000);
        memcpy(snap, vm_base + w, sizeof snap);
        for (volatile int z = 0; z < (k & 255) * 20; z++) {}
        /* Read before the question: a write after the answer is not its fault. */
        const int changed = memcmp(snap, vm_base + w, sizeof snap) != 0;
        if (!vm_clean_since(w, 0x1000, h)) { dirty++; continue; }
        clean++; late += changed;
    }
    stop = 1;
#ifdef _WIN32
    WaitForSingleObject(th, INFINITE);
#else
    pthread_join(th, NULL);
#endif
    CHECK(late == 0 && dirty > 1000);
    printf("faults=%llu compared=%llu stay=%u clean=%u dirty=%u\n", (unsigned long long)faults(),
           (unsigned long long)compared(), stay, clean, dirty);
#endif
    puts(fails ? "FAILED" : "PASS");
    return fails ? 3 : 0;
}
'''

# name: (old text, new text, ...); each must make the test fail.
MUTANTS = {
    'an older reader turns clean after a new watch': (
        's_cmp_epoch[slot * (s_page / CMP_BLOCK) + at / CMP_BLOCK] = BUMP();', '(void)slot;'),
    'the bytes are not compared': ('same = same && !memcmp(', 'same = same && !(0) && 1 + (int)memcmp('),
    'the last byte of the span is left out': (
        '(const void*)(host_of((uint64_t)p << s_shift) + lo), hi - lo)',
        '(const void*)(host_of((uint64_t)p << s_shift) + lo), hi - lo - 1u)'),
    'the whole page is compared': ('*lo = ea > start ? (size_t)(ea - start) : 0;', '*lo = 0; (void)ea;'),
    'an OS write or a protection change leaves the page compared': (
        '~(WATCHED | PRESERVE | COMPARED | clear)', '~(WATCHED | PRESERVE | clear)',
        'if (st & COMPARED) cmp_retire(p);\n    if (!(st & WATCHED))', 'if (!(st & WATCHED))'),
    'a preserving watch leaves the page compared': (
        'if (LOAD8(&s_state[p]) & COMPARED) cmp_retire(p);\n', ''),
    'a compared page is not watched again': ('(WATCHED | COMPARED))) return 0;', 'WATCHED)) return 0;'),
    'writes during the comparison are forgotten at its end': (
        'if (s_cmp_at[p]) __atomic_store_n(&s_epoch[p], BUMP(), __ATOMIC_RELEASE);', ''),
    'the time in the comparison has no end': ('now_ms() - s_cmp_born[slot] > CMP_KEEP_MS', '0'),
}


def main():
    source = (base.MEMORY / 'vm_watch.c').read_text(encoding='utf-8')
    variants = {'production': source}
    for name, edits in MUTANTS.items():
        text = source
        for old, new in zip(edits[::2], edits[1::2]):
            if text.count(old) != 1:
                raise SystemExit(f'FAIL mutant anchor found {text.count(old)} times: {name}')
            text = text.replace(old, new)
        variants[name] = text
    with tempfile.TemporaryDirectory(prefix='vm-watch-compare-', ignore_cleanup_errors=True) as tmp:
        cc = base.compiler()
        for name, text in variants.items():
            caught, lines = False, []
            for short in (False, True):
                d = Path(tmp) / f"{re.sub(r'[^a-z]+', '-', name.lower())}{'-keep' if short else ''}"
                d.mkdir(parents=True)
                head = '#define CMP_KEEP_MS 300u\n#define KEEP_TEST 1\n' if short else '#define CMP_KEEP_MS 600000u\n'
                (d / 'vm_watch.c').write_text(head + text, encoding='utf-8')
                (d / 'test.c').write_text(head + TEST, encoding='utf-8')
                exe = d / ('test.exe' if base.WINDOWS else 'test')
                base.build(cc, [d / 'test.c', d / 'vm_watch.c'], exe, [d, base.MEMORY], d)
                runs = [{'PS3RECOMP_VM_WATCH_COMPARE': '8'}]
                if name == 'production' and not short:
                    runs.append({})
                for extra in runs:
                    r = base.run(exe, {'PS3RECOMP_VM_WRITE_WATCH': '1', **extra})
                    out = (r.stdout + r.stderr).strip()
                    if r.returncode:
                        caught = True
                        if name == 'production':
                            raise SystemExit(f'FAIL production (short={short}, {extra}):\n{out}')
                    lines += [l for l in out.splitlines() if 'faults=' in l]
                if caught:
                    break
            if name == 'production':
                print('ok   production:', '; '.join(lines))
            elif not caught:
                raise SystemExit(f'FAIL mutant not exposed: {name}')
            else:
                print(f'ok   mutant exposed: {name}')
    print(f'PASS: compared pages of the guest write watch, {len(MUTANTS)} mutants exposed')


if __name__ == '__main__':
    main()
