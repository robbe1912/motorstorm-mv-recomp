"""Differential check of the staged-codec probe (spu_workload_stage_probe).

Compiles the PRODUCTION fingerprint and probe code next to an independent
statement of the original two-pass first-match semantics, then drives both
with the same random tables, local stores and branch targets. Every call must
return the same verdict and outputs, and leave the same hit_once flags.
Two probes with one entry and lift base (two images that stage at one base)
hash at every evaluation: the first hit of either one does not stand for the
bytes of a later branch.

Byte accounting proves the optimization, not only its safety:
  reference  = original semantics, one hash per evaluated probe
  model 1    = reference plus "a window hashed once per call misses again"
  model 2    = model 1 plus "a window byte-equal to the copy of an earlier
               miss misses again" (two ways per probe, same replacement rule)
  production = the shipped code
Production must hash exactly the bytes of the model it carries, and each
model must hash fewer bytes than the one below it.

Three process modes:
  default    allocations work: hashed bytes == model 2 (model 1 when the
             source has no memo)
  failalloc  every allocation fails: hashed bytes == model 1, verdicts equal
  pristine   (not a mode) the unpatched source hashes more than model 1 and
             fails with "hashed bytes differ from the model"

Usage:
  python check_spu_stage_probe.py [--source PATH] [--iterations N]
  python check_spu_stage_probe.py --mutants [--source PATH]
"""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time


def repo_root(*starts):
    for start in starts:
        here = Path(start).resolve()
        for base in [here] + list(here.parents):
            if (base / 'vendor/ps3recomp/runtime/spu/spu_workload.c').is_file():
                return base
    raise SystemExit('run from the repository or pass --source')


def extract(text, start_marker, end_marker):
    a = text.index(start_marker)
    b = text.index(end_marker, a)
    return text[a:b]


MUTANTS = [
    # verdict bugs: the check must report a differing verdict or outputs
    ('dedup-key-ignores-fp',
     'return a->fp == b->fp && a->entry == b->entry &&',
     'return a->entry == b->entry &&'),
    ('dedup-state-across-calls',
     'uint32_t missed = 0;',
     'static uint32_t missed = 0;'),
    ('latch-shared-entry',
     'int hit = p->hit_once && !p->shared_entry && pass == 0 && base == p->lift_base;',
     'int hit = p->hit_once && pass == 0 && base == p->lift_base;'),
    ('shared-entry-ignores-lift-base',
     's_probes[j].lift_base == s_probes[i].lift_base) shared = 1;',
     's_probes[j].fp == s_probes[i].fp) shared = 1;'),
    ('memo-before-hit-once', [
     ('        if (!hit) {\n', '        if (1) {\n'),
     ('if (hit || (!miss &&', 'if ((!miss && hit) || (!miss &&')]),
    ('memo-compares-16-bytes',
     'memcmp(window, m->bytes, p->seg_size) == 0) return 1;',
     'memcmp(window, m->bytes, 16) == 0) return 1;'),
    ('memo-key-ignores-fp',
     'return m->fp == p->fp && m->base == base &&',
     'return m->base == base &&'),
    ('memo-store-keeps-short-buffer',
     'if (m->bytes && m->seg_size != p->seg_size) { free(m->bytes); m->bytes = NULL; }\n    if (!m->bytes) m->bytes = (uint8_t*)malloc(p->seg_size);',
     'if (!m->bytes) m->bytes = (uint8_t*)malloc(p->seg_size);'),
    # byte-accounting bugs: verdicts stay right, the saving is gone
    ('dedup-no-skip',
     'if (missed & p->same_win) miss = 1;',
     'if (missed & p->same_win) miss = 0;'),
    ('dedup-never-marked',
     'missed |= 1u << i;\n        if (!miss',
     'if (!miss'),
    ('dedup-mask-own-bit-only',
     'if (spu_probe_same_window(&s_probes[i], &s_probes[j])) mask |= 1u << j;',
     'if (j == i) mask |= 1u << j;'),
    ('memo-stores-nothing',
     'spu_probe_memo_store(memo, i, p, base, ls + base + p->seg_vaddr);',
     '(void)memo;'),
    ('memo-one-way',
     '#define SPU_PROBE_MEMO_WAYS 2',
     '#define SPU_PROBE_MEMO_WAYS 1'),
]

HARNESS = r'''
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
/* The production block uses the platform thread-storage API that
   spu_workload.c includes at its top. */
#ifdef _WIN32
#include <windows.h>
#else
#include <pthread.h>
#endif
#define SPU_LS_SIZE (256 * 1024)
#define PROBE_MAX 16
#define WAYS 2

/* ---- production ---- */
/* PRODUCTION_RAW */
static unsigned long long g_hash_bytes;
uint64_t spu_workload_fingerprint(const void* data, size_t n)
{
    g_hash_bytes += n;
    return spu_workload_fingerprint_raw(data, n);
}

/* Counting wrappers around the allocation and byte routines the production
   block uses; g_alloc_fail makes every allocation return NULL. */
static unsigned long long g_cmp_bytes, g_cpy_bytes, g_alloc_bytes;
static int g_alloc_fail;
static void* t_malloc(size_t n) { if (g_alloc_fail) return NULL; g_alloc_bytes += n; return malloc(n); }
static void* t_calloc(size_t a, size_t b) { if (g_alloc_fail) return NULL; g_alloc_bytes += a * b; return calloc(a, b); }
static int t_memcmp(const void* a, const void* b, size_t n) { g_cmp_bytes += n; return memcmp(a, b, n); }
static void* t_memcpy(void* d, const void* s, size_t n) { g_cpy_bytes += n; return memcpy(d, s, n); }
#define malloc  t_malloc
#define calloc  t_calloc
#define memcmp  t_memcmp
#define memcpy  t_memcpy
/* PRODUCTION_BLOCK */
#undef malloc
#undef calloc
#undef memcmp
#undef memcpy

/* ---- reference: the original semantics, stated independently ---- */
typedef struct {
    uint64_t fp; int image_id; uint32_t lift_base, entry, seg_vaddr, seg_size;
    int hit_once, shared_entry;
} ref_probe;
static ref_probe R[PROBE_MAX];
static unsigned Rn;

/* Same flags as spu_probe_link_windows: an entry that another probe has at
 * the same lift base. */
static void ref_link(void)
{
    unsigned i, j;
    for (i = 0; i < Rn; i++) {
        R[i].shared_entry = 0;
        for (j = 0; j < Rn; j++)
            if (j != i && R[j].entry == R[i].entry && R[j].lift_base == R[i].lift_base)
                R[i].shared_entry = 1;
    }
}

static void ref_register(uint64_t fp, int image_id, uint32_t lift_base,
                         uint32_t entry, uint32_t seg_vaddr, uint32_t seg_size)
{
    unsigned i;
    if (!fp || !seg_size) return;
    for (i = 0; i < Rn; i++)
        if (R[i].fp == fp && R[i].lift_base == lift_base) {
            R[i].image_id = image_id; R[i].entry = entry;
            R[i].seg_vaddr = seg_vaddr; R[i].seg_size = seg_size;
            ref_link();
            return;
        }
    if (Rn == PROBE_MAX) return;
    R[Rn].fp = fp; R[Rn].image_id = image_id; R[Rn].lift_base = lift_base;
    R[Rn].entry = entry; R[Rn].seg_vaddr = seg_vaddr; R[Rn].seg_size = seg_size;
    R[Rn].hit_once = 0;
    Rn++;
    ref_link();
}

static uint64_t ref_fnv(const uint8_t* p, size_t n)
{
    uint64_t h = 1469598103934665603ULL;
    size_t i;
    for (i = 0; i < n; i++) { h = (h ^ p[i]) * 1099511628211ULL; }
    return h;
}

typedef struct { const uint8_t* p; size_t n; uint64_t fp; } win;
static win seen[PROBE_MAX];
static unsigned seen_n;

/* Model 2 state: per probe, two copies of windows that missed. */
typedef struct { uint8_t* bytes; uint64_t fp; uint32_t base, seg_vaddr, seg_size; } mm;
static mm M[PROBE_MAX][WAYS];
static uint8_t Mnext[PROBE_MAX];

static int mkey(const mm* m, const ref_probe* p, uint32_t base)
{
    return m->bytes && m->fp == p->fp && m->base == base &&
           m->seg_vaddr == p->seg_vaddr && m->seg_size == p->seg_size;
}

static int memo_same(unsigned i, const ref_probe* p, uint32_t base, const uint8_t* w)
{
    for (unsigned k = 0; k < WAYS; k++)
        if (mkey(&M[i][k], p, base) && memcmp(w, M[i][k].bytes, p->seg_size) == 0) return 1;
    return 0;
}

static void memo_store(unsigned i, const ref_probe* p, uint32_t base, const uint8_t* w)
{
    mm* m = &M[i][Mnext[i]];
    Mnext[i] = (uint8_t)((Mnext[i] + 1) % WAYS);
    if (m->bytes && m->seg_size != p->seg_size) { free(m->bytes); m->bytes = NULL; }
    if (!m->bytes) m->bytes = (uint8_t*)malloc(p->seg_size);
    if (!m->bytes) return;
    memcpy(m->bytes, w, p->seg_size);
    m->fp = p->fp; m->base = base; m->seg_vaddr = p->seg_vaddr; m->seg_size = p->seg_size;
}

static void out(ref_probe* p, uint32_t base, uint32_t* b, int* img, uint32_t* lb, uint32_t* sp)
{
    if (b) *b = base;
    if (img) *img = p->image_id;
    if (lb) *lb = p->lift_base;
    if (sp) *sp = p->seg_vaddr + p->seg_size;
}

/* mode 0: original. mode 1: plus per-call window dedup. mode 2: plus memo. */
static int ref_run(int mode, const uint8_t* ls, uint32_t pc, uint32_t* base_out,
                   int* image_id_out, uint32_t* lift_base_out, uint32_t* span_out,
                   unsigned long long* bytes)
{
    unsigned i, s;
    if (!ls) return 0;
    seen_n = 0;
    for (int pass = 0; pass < 2; pass++)
    for (i = 0; i < Rn; i++) {
        ref_probe* p = &R[i];
        if (pc < p->entry) continue;
        uint32_t base = pc - p->entry;
        if ((uint64_t)base + p->seg_vaddr + p->seg_size > SPU_LS_SIZE) continue;
        if (pass == 0 && base != p->lift_base) continue;
        if (p->hit_once && !p->shared_entry && pass == 0 && base == p->lift_base) {
            out(p, base, base_out, image_id_out, lift_base_out, span_out);
            return 1;
        }
        const uint8_t* w = ls + base + p->seg_vaddr;
        if (mode >= 1) {
            int again = 0;
            for (s = 0; s < seen_n; s++)
                if (seen[s].p == w && seen[s].n == p->seg_size && seen[s].fp == p->fp) again = 1;
            if (again) continue;
            seen[seen_n].p = w; seen[seen_n].n = p->seg_size; seen[seen_n].fp = p->fp; seen_n++;
        }
        if (mode >= 2 && memo_same(i, p, base, w)) continue;
        *bytes += p->seg_size;
        if (ref_fnv(w, p->seg_size) == p->fp) {
            p->hit_once = 1;
            out(p, base, base_out, image_id_out, lift_base_out, span_out);
            return 1;
        }
        if (mode >= 2) memo_store(i, p, base, w);
    }
    return 0;
}

/* ---- driver ---- */
static uint8_t LS[SPU_LS_SIZE];
static uint8_t blob[8][4096];
static uint64_t blob_fp[8];
static uint32_t blob_n[8];
static unsigned long long rng_state = 0x9E3779B97F4A7C15ULL;
static uint32_t rnd(void)
{
    rng_state ^= rng_state << 13; rng_state ^= rng_state >> 7; rng_state ^= rng_state << 17;
    return (uint32_t)(rng_state >> 16);
}
static unsigned calls;
static unsigned long long ref_bytes, m1_bytes, m2_bytes, prod_bytes;
static int expect_memo;       /* default: 1; failalloc: 0 */

static void fail(const char* what, unsigned i, uint32_t pc)
{
    fprintf(stdout, "FAIL: %s (call %u, probe %u, pc=0x%X)\n", what, calls, i, pc);
    exit(1);
}

static void random_ls(void);
static void reset(void)
{
    s_probe_count = 0;
    memset(s_probes, 0, sizeof s_probes);
    Rn = 0;
    memset(R, 0, sizeof R);
}

static void register_both(uint64_t fp, int image_id, uint32_t lift_base,
                          uint32_t entry, uint32_t seg_vaddr, uint32_t seg_size)
{
    spu_workload_register_stage_probe(fp, image_id, lift_base, entry, seg_vaddr, seg_size, "t");
    ref_register(fp, image_id, lift_base, entry, seg_vaddr, seg_size);
    if (s_probe_count != Rn) fail("registration count", 0, 0);
    for (unsigned i = 0; i < Rn; i++)
        if (s_probes[i].fp != R[i].fp || s_probes[i].entry != R[i].entry ||
            s_probes[i].seg_vaddr != R[i].seg_vaddr || s_probes[i].seg_size != R[i].seg_size ||
            s_probes[i].lift_base != R[i].lift_base || s_probes[i].image_id != R[i].image_id ||
            !!s_probes[i].hit_once != !!R[i].hit_once ||
            !!s_probes[i].shared_entry != !!R[i].shared_entry)
            fail("registration tables differ", i, 0);
}

/* One branch target through the reference, both models and the production. */
static void probe(uint32_t pc)
{
    uint32_t rb = 0xAAAAAAAA, pb = 0xAAAAAAAA, mb = 0xAAAAAAAA, nb = 0xAAAAAAAA;
    int ri = -1, pi = -1, mi = -1, ni = -1;
    uint32_t rl = 0xBBBBBBBB, pl = 0xBBBBBBBB, ml = 0xBBBBBBBB, nl = 0xBBBBBBBB;
    uint32_t rs = 0xCCCCCCCC, ps = 0xCCCCCCCC, ms = 0xCCCCCCCC, ns = 0xCCCCCCCC;
    unsigned long long rb_bytes = 0, mb_bytes = 0, nb_bytes = 0, before = g_hash_bytes;
    uint8_t save[PROBE_MAX], after_ref[PROBE_MAX];
    for (unsigned i = 0; i < Rn; i++) save[i] = (uint8_t)R[i].hit_once;
    /* Each run starts from the flags the production will see. */
    int rr = ref_run(0, LS, pc, &rb, &ri, &rl, &rs, &rb_bytes);
    for (unsigned i = 0; i < Rn; i++) { after_ref[i] = (uint8_t)R[i].hit_once; R[i].hit_once = save[i]; }
    int mr = ref_run(1, LS, pc, &mb, &mi, &ml, &ms, &mb_bytes);
    for (unsigned i = 0; i < Rn; i++) R[i].hit_once = save[i];
    int nr = ref_run(2, LS, pc, &nb, &ni, &nl, &ns, &nb_bytes);
    for (unsigned i = 0; i < Rn; i++) R[i].hit_once = save[i];
    int pr = spu_workload_stage_probe(LS, pc, &pb, &pi, &pl, &ps);
    for (unsigned i = 0; i < Rn; i++) R[i].hit_once = after_ref[i];   /* keep the post-call state */
    calls++;
    unsigned long long pb_bytes = g_hash_bytes - before;
    ref_bytes += rb_bytes; m1_bytes += mb_bytes; m2_bytes += nb_bytes; prod_bytes += pb_bytes;
    if (mr != rr || nr != rr) fail("model verdict differs from the reference", 0, pc);
    if (pr != rr) fail("verdict differs from the reference", 0, pc);
    if (pr && (pb != rb || pi != ri || pl != rl || ps != rs)) fail("outputs differ from the reference", 0, pc);
    if (s_probe_count != Rn) fail("probe count differs from the reference", 0, pc);
    for (unsigned i = 0; i < Rn; i++)
        if (!!s_probes[i].hit_once != !!after_ref[i])
            fail("hit_once differs from the reference", i, pc);
    if (mb_bytes > rb_bytes || nb_bytes > mb_bytes) fail("a model hashes more than the model below it", 0, pc);
    if (pb_bytes != (expect_memo ? nb_bytes : mb_bytes))
        fail("hashed bytes differ from the model", 0, pc);
}

static void random_ls(void)
{
    for (unsigned i = 0; i < SPU_LS_SIZE; i += 4) {
        uint32_t v = rnd();
        memcpy(LS + i, &v, 4);
    }
}

static void scenario(unsigned probes)
{
    unsigned codecs = 1 + rnd() % 6;
    for (unsigned k = 0; k < codecs; k++) {
        blob_n[k] = 16 + rnd() % 3000;
        for (uint32_t i = 0; i < blob_n[k]; i++) blob[k][i] = (uint8_t)rnd();
        blob_fp[k] = ref_fnv(blob[k], blob_n[k]);
    }
    reset();
    random_ls();
    uint64_t last_fp = 0; uint32_t last_entry = 0, last_vaddr = 0, last_size = 0;
    for (unsigned i = 0; i < probes; i++) {
        unsigned k = rnd() % codecs;
        uint64_t fp = blob_fp[k];
        uint32_t entry = (rnd() % 3 == 0) ? 0x90 + rnd() % 0x100 : rnd() % 0x3F000;
        uint32_t vaddr = (rnd() % 2) ? 0x80 : (rnd() % 3 ? 0 : rnd() % 0x40);
        uint32_t size = blob_n[k];
        int twin = 0;
        if (last_fp && rnd() % 2) {
            fp = last_fp; entry = last_entry; vaddr = last_vaddr; size = last_size; twin = 1;
        }
        if (rnd() % 5 == 0) size = 16 + rnd() % 2000;   /* different length: can never match */
        uint32_t lift_base = (rnd() % 2) ? 0 : 0x10000 + rnd() % 0x20000;
        if (rnd() % 4 == 0 && twin) lift_base = 0;      /* module-relative twin */
        if (i && rnd() % 4 == 0) {    /* another image at an earlier probe's entry and lift base */
            const ref_probe* q = &R[rnd() % i];
            if (q->lift_base) { entry = q->entry; lift_base = q->lift_base; }
        }
        register_both(fp, (int)(i + 1), lift_base, entry, vaddr, size);
        last_fp = fp; last_entry = entry; last_vaddr = vaddr; last_size = size;
    }
    for (unsigned ev = 0; ev < 24; ev++) {
        unsigned i = rnd() % Rn;
        ref_probe* p = &R[i];
        uint32_t r = rnd() % 7;
        if (r == 0) {                                   /* stage the codec at its base */
            uint32_t base = p->lift_base;
            if ((uint64_t)base + p->seg_vaddr + p->seg_size <= SPU_LS_SIZE && p->seg_size <= 4096)
                for (unsigned k = 0; k < codecs; k++)
                    if (blob_fp[k] == p->fp && blob_n[k] == p->seg_size)
                        memcpy(LS + base + p->seg_vaddr, blob[k], p->seg_size);
        } else if (r == 1) {                            /* clobber a random window */
            uint32_t off = rnd() % (SPU_LS_SIZE - 64);
            for (uint32_t b = 0; b < 64; b++) LS[off + b] = (uint8_t)rnd();
        } else if (r == 2 && Rn) {                      /* idempotent update */
            register_both(p->fp, p->image_id, p->lift_base, rnd() % 0x3F000,
                          (rnd() % 2) ? 0x80 : 0, 16 + rnd() % 3000);
        } else if (r == 3) {                            /* flip one staged byte */
            uint32_t off = rnd() % SPU_LS_SIZE;
            LS[off] ^= (uint8_t)(1u << (rnd() % 8));
        } else if (r == 4) {                            /* restore an earlier clobber: same bytes again */
            uint32_t off = rnd() % (SPU_LS_SIZE - 64);
            memset(LS + off, (int)(rnd() & 0xFF), 64);
        }
        uint32_t pc;
        unsigned c = rnd() % 5;
        if (c <= 1 && Rn) pc = R[rnd() % Rn].lift_base + R[rnd() % Rn].entry;
        else if (c == 2 && Rn) pc = R[rnd() % Rn].lift_base + R[rnd() % Rn].entry + (rnd() % 7) - 3;
        else if (c == 3 && Rn) pc = rnd() % 0x40000;
        else pc = rnd() % 0x1000;
        probe(pc & 0x3FFFC);
    }
}

static int g_img;                 /* image id of the last bytes_of verdict */
static unsigned long long bytes_of(uint32_t pc, int* verdict)
{
    unsigned long long before = g_hash_bytes;
    uint32_t b, l, s; int img = -1;
    *verdict = spu_workload_stage_probe(LS, pc, &b, &img, &l, &s);
    g_img = img;
    return g_hash_bytes - before;
}

#define CASE_L 0x30000
#define CASE_S 0x400
/* Authored cases with fixed tables: the numbers are the specification. */
static void authored(void)
{
    static const uint64_t F = 0x1234567890ABCDEFULL;
    static uint8_t codec[CASE_S], last_miss[CASE_S];
    const uint64_t FC = ref_fnv(codec, CASE_S);        /* the "real codec" content */
    const unsigned long long again = expect_memo ? 0ULL : CASE_S;
    int v;
    unsigned long long b;
    /* A: twin probes, one at a link base and one module-relative. */
    reset();
    random_ls();
    register_both(FC, 7, CASE_L, 0x100, 0x80, CASE_S);
    register_both(FC, 7, 0, 0x100, 0x80, CASE_S);
    b = bytes_of(CASE_L + 0x100, &v);
    if (v || b != CASE_S) fail("A1: first miss hashes the window once", 0, CASE_L + 0x100);
    b = bytes_of(CASE_L + 0x100, &v);
    if (v || b != again) fail("A2: repeated miss", 0, CASE_L + 0x100);
    /* B: one changed byte re-hashes; then the memo answers again. */
    LS[CASE_L + 0x80 + CASE_S - 1] ^= 0x5A;
    b = bytes_of(CASE_L + 0x100, &v);
    if (v || b != CASE_S) fail("B1: changed window hashes", 0, CASE_L + 0x100);
    b = bytes_of(CASE_L + 0x100, &v);
    if (v || b != again) fail("B2: repeated changed miss", 0, CASE_L + 0x100);
    memcpy(last_miss, LS + CASE_L + 0x80, CASE_S);
    /* C: the real codec arrives: full hash, hit, hit_once set. */
    memcpy(LS + CASE_L + 0x80, codec, CASE_S);
    reset();
    register_both(FC, 7, CASE_L, 0x100, 0x80, CASE_S);
    register_both(FC, 7, 0, 0x100, 0x80, CASE_S);
    b = bytes_of(CASE_L + 0x100, &v);
    if (!v || b != CASE_S || !s_probes[0].hit_once) fail("C1: staged codec hits with one hash", 0, CASE_L + 0x100);
    b = bytes_of(CASE_L + 0x100, &v);
    if (!v || b != 0) fail("C2: hit_once answers without a hash", 0, CASE_L + 0x100);
    /* D: hit_once wins: the memo'd miss content is back, the probe still hits. */
    reset();
    register_both(FC, 7, CASE_L, 0x100, 0x80, CASE_S);
    register_both(FC, 7, 0, 0x100, 0x80, CASE_S);
    s_probes[0].hit_once = 1; R[0].hit_once = 1;
    memcpy(LS + CASE_L + 0x80, last_miss, CASE_S);
    b = bytes_of(CASE_L + 0x100, &v);
    if (!v || b != 0) fail("D: hit_once answers before the memo", 0, CASE_L + 0x100);
    /* E: two branch targets at different implied bases keep a copy each. */
    reset();
    random_ls();
    register_both(F, 9, 0, 0x100, 0x80, CASE_S);
    static const uint32_t pcs[2] = { 0x20100, 0x30100 };
    for (unsigned round = 0; round < 2; round++)
    for (unsigned k = 0; k < 2; k++) {
        b = bytes_of(pcs[k], &v);
        unsigned long long want = (round == 0 || !expect_memo) ? CASE_S : 0;
        if (v || b != want) fail("E: two bases, two ways", k, pcs[k]);
    }
    /* F: a probe re-registered with another fp does not reuse the copy. */
    reset();
    register_both(F, 9, 0, 0x100, 0x80, CASE_S);
    bytes_of(0x20100, &v);
    reset();
    register_both(ref_fnv(LS + 0x20080, CASE_S), 9, 0, 0x100, 0x80, CASE_S);   /* fp of the CURRENT bytes */
    b = bytes_of(0x20100, &v);
    if (!v || b != CASE_S) fail("F: new fp re-hashes and hits", 0, 0x20100);
    /* G: two probes on one window with different fps: the second one can hit. */
    reset();
    register_both(F, 9, 0, 0x100, 0x80, CASE_S);                                 /* misses on these bytes */
    register_both(ref_fnv(LS + 0x20080, CASE_S), 9, 0, 0x100, 0x80, CASE_S);   /* matches them */
    b = bytes_of(0x20100, &v);
    if (!v || b != (expect_memo ? CASE_S : 2 * CASE_S)) fail("G: same window, other fp hashes and hits", 1, 0x20100);
    /* H: two images at one entry and lift base. The first hit of either one
     * does not stand for the bytes of a later branch. */
    reset();
    random_ls();
    static uint8_t other[CASE_S];
    for (unsigned i = 0; i < CASE_S; i++) other[i] = (uint8_t)(codec[i] ^ 0xFF);
    register_both(FC, 7, CASE_L, 0x100, 0x80, CASE_S);
    register_both(ref_fnv(other, CASE_S), 8, CASE_L, 0x100, 0x80, CASE_S);
    if (!s_probes[0].shared_entry || !s_probes[1].shared_entry) fail("H0: both probes share the entry", 0, 0);
    memcpy(LS + CASE_L + 0x80, codec, CASE_S);
    b = bytes_of(CASE_L + 0x100, &v);
    if (!v || g_img != 7 || b != CASE_S) fail("H1: the first image hits on its own hash", 0, CASE_L + 0x100);
    b = bytes_of(CASE_L + 0x100, &v);
    if (!v || g_img != 7 || b != CASE_S) fail("H2: a shared entry hashes at every branch", 0, CASE_L + 0x100);
    memcpy(LS + CASE_L + 0x80, other, CASE_S);
    b = bytes_of(CASE_L + 0x100, &v);
    if (!v || g_img != 8 || b != 2 * CASE_S) fail("H3: the other image hits after the first one misses", 1, CASE_L + 0x100);
    memcpy(LS + CASE_L + 0x80, codec, CASE_S);
    b = bytes_of(CASE_L + 0x100, &v);
    if (!v || g_img != 7 || b != CASE_S) fail("H4: the first image hits again", 0, CASE_L + 0x100);
}

/* The MotorStorm table (build/native/native-world-input/spu/spu_workloads.c):
 * per-base codec twins share fp, entry and segment. */
static void run_table(void)
{
    static const uint64_t fp_atrac = 0x4787E96D1AC1C41AULL;
    static const uint64_t fp_mp3 = 0xDC18E4EBD06A8047ULL;
    static const uint64_t fp_comp = 0x3F57764801E41780ULL;
    static const uint64_t fp_rev = 0x9D123B5450D8248FULL;
    reset();
    random_ls();
    register_both(fp_atrac, 9, 0, 0x90, 0x80, 0x7D40);
    register_both(fp_mp3, 10, 0, 0x74A0, 0x80, 0xFF10);
    register_both(fp_atrac, 11, 0x32880, 0x90, 0x80, 0x7D40);
    register_both(fp_atrac, 12, 0x33880, 0x90, 0x80, 0x7D40);
    register_both(fp_atrac, 13, 0x2F780, 0x90, 0x80, 0x7D40);
    register_both(fp_comp, 14, 0x0, 0x4B0, 0x80, 0xD00);
    register_both(fp_rev, 15, 0x0, 0xA0, 0x80, 0x2180);
    register_both(fp_comp, 20, 0x2EF80, 0x4B0, 0x80, 0xD00);
    register_both(0xD914E0BA5E335B97ULL, 20, 0x2EF80, 0x888, 0xA0, 0xCE0);
    register_both(0x38CD8C6DEF40C80BULL, 20, 0x2EF80, 0x90, 0xC0, 0xCC0);
    register_both(0x76CE4809164391DFULL, 20, 0x2EF80, 0x3C0, 0xE0, 0xCA0);
    register_both(fp_rev, 21, 0x2FD00, 0xA0, 0x80, 0x2180);
    /* Race module (id 24): entry 0x90 is also image 20's helper entry, 0xF8 is its process entry. */
    register_both(0x8B06A1CF24001C90ULL, 24, 0x2EF80, 0xF8, 0x80, 0x740);
    register_both(0x2411651744D8A4F3ULL, 24, 0x2EF80, 0x90, 0xA0, 0x720);
    if (s_probe_count != 14 || Rn != 14) { printf("FAIL: run table registration\n"); exit(1); }
    static const uint32_t pcs[] = { 0x3C50, 0x43D0, 0x2F010, 0x2F078, 0x2F340, 0x2F618, 0x2F8B0, 0x2FD10, 0x32910, 0x33910 };
    for (unsigned k = 0; k < sizeof pcs / sizeof *pcs; k++) {
        uint32_t rb; int ri, pi; uint32_t rl, rs;
        unsigned long long rb_bytes = 0, mb_bytes = 0;
        ref_run(0, LS, pcs[k], &rb, &ri, &rl, &rs, &rb_bytes);
        ref_run(1, LS, pcs[k], &rb, &ri, &rl, &rs, &mb_bytes);
        unsigned long long b1 = bytes_of(pcs[k], &pi);
        unsigned long long b2 = bytes_of(pcs[k], &pi);
        if (pi) { printf("FAIL: run table pc=0x%X must miss\n", pcs[k]); exit(1); }
        if (b1 != mb_bytes) { printf("FAIL: run table pc=0x%X first miss\n", pcs[k]); exit(1); }
        if (b2 != (expect_memo ? 0ULL : mb_bytes)) { printf("FAIL: run table pc=0x%X repeat\n", pcs[k]); exit(1); }
        printf("RUNTABLE pc=0x%05X reference=%llu dedup=%llu repeat=%llu\n", pcs[k], rb_bytes, b1, b2);
    }
}

int main(int argc, char** argv)
{
    int has_memo = 0;
#ifdef SPU_PROBE_MEMO_WAYS
    has_memo = 1;
#endif
    expect_memo = has_memo && !(argc > 1 && !strcmp(argv[1], "failalloc"));
    g_alloc_fail = has_memo && !expect_memo;
    unsigned iterations = argc > 2 ? (unsigned)atoi(argv[2]) : 400;
    run_table();
    authored();
    for (unsigned it = 0; it < iterations; it++)
        scenario(1 + rnd() % PROBE_MAX);
    if (!(m1_bytes < ref_bytes)) { printf("FAIL: model 1 never saved a hash\n"); return 1; }
    if (expect_memo && !(m2_bytes < m1_bytes)) { printf("FAIL: model 2 never saved a hash\n"); return 1; }
    if (expect_memo && !(prod_bytes < m1_bytes)) { printf("FAIL: production memo never saved a hash\n"); return 1; }
    printf("PASS %s: %u calls, hashed bytes reference=%llu dedup=%llu memo=%llu production=%llu; "
           "compared=%llu copied=%llu allocated=%llu\n",
           expect_memo ? "default" : "failalloc", calls, ref_bytes, m1_bytes, m2_bytes, prod_bytes,
           g_cmp_bytes, g_cpy_bytes, g_alloc_bytes);
    return 0;
}
'''


def compile_fixture(text, out, mutant=False):
    raw = extract(text, 'static uint64_t spu_workload_fingerprint_raw(const void* data, size_t n)',
                  '/* ---- registry ')
    raw = raw[:raw.index('\n}\n') + 3]          # the hash function only
    block = extract(text, '#ifndef SPU_STAGE_PROBE_MAX', '/* ---- SPU ELF loader')
    assert 'spu_workload_fingerprint(' in block
    fixture = HARNESS.replace('/* PRODUCTION_RAW */', raw).replace('/* PRODUCTION_BLOCK */', block)
    out.mkdir(parents=True)
    (out / 'fixture.c').write_text(fixture, newline='\n')
    compiler = os.environ.get('MV_CLANG') or os.environ.get('CC') or shutil.which('clang-cl' if os.name == 'nt' else 'cc')
    assert compiler, 'Set MV_CLANG/CC or install a C compiler'
    exe = out / ('fixture.exe' if os.name == 'nt' else 'fixture')
    if os.name == 'nt':
        command = [compiler, '/nologo', '/TC', '/O2', '/UNDEBUG', '/D_CRT_SECURE_NO_WARNINGS',
                   str(out / 'fixture.c'), '/Fo' + str(out / 'fixture.obj'), '/Fe:' + str(exe)]
    else:
        # A mutant can remove the only call of a static helper of the harness; gcc
        # alone rejects that. The source build and all other warnings stay strict.
        unused = ['-Wno-unused-function'] if mutant else []
        command = [compiler, '-std=c11', '-O2', '-UNDEBUG', '-Wall', '-Wextra', '-Werror', *unused,
                   str(out / 'fixture.c'), '-o', str(exe)]
    result = subprocess.run(command, text=True, capture_output=True)
    (out / 'build.log').write_text(result.stdout + result.stderr)
    assert result.returncode == 0, result.stdout + result.stderr
    return exe


def run_check(text, label, iterations):
    """Returns (exit_code, output). Exit 0 = the source passes."""
    root = repo_root(Path(__file__), Path.cwd())
    if os.name == 'nt' and not os.environ.get('VCINSTALLDIR'):
        # vcvars prepends to PATH on every call: run it once per process.
        sys.path.insert(0, str(root / 'scripts'))
        from project import build_environment
        os.environ.update(build_environment())
    out = root / 'temp/checks' / ('stage-probe-' + label + '-' + str(time.time_ns()))
    exe = compile_fixture(text, out, mutant=label != 'source')
    output = ''
    code = 0
    for mode in ('default', 'failalloc'):
        result = subprocess.run([str(exe), mode, str(iterations)], text=True, capture_output=True)
        (out / ('run-' + mode + '.log')).write_text(result.stdout + result.stderr)
        output += result.stdout + result.stderr
        code = code or result.returncode
    return code, output + 'checks: ' + str(out) + '\n'


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--source', type=Path)
    parser.add_argument('--iterations', type=int, default=400)
    parser.add_argument('--mutants', action='store_true', help='run the mutant table; each must fail')
    args = parser.parse_args()
    source = args.source or repo_root(Path.cwd()) / 'vendor/ps3recomp/runtime/spu/spu_workload.c'
    text = source.read_text()
    code, output = run_check(text, 'source', args.iterations)
    print(output, end='')
    assert code == 0, 'the source does not pass'
    if not args.mutants:
        return
    survived = []
    for entry in MUTANTS:
        name, old = entry[0], entry[1]
        pairs = old if isinstance(old, list) else [(old, entry[2])]
        mutant = text
        for o, n in pairs:
            assert text.count(o) == 1, f'mutant {name}: anchor found {text.count(o)} times'
            mutant = mutant.replace(o, n)
        code, output = run_check(mutant, name, args.iterations)
        first = next((line for line in output.splitlines() if line.startswith('FAIL')), output.strip()[-200:])
        print(f'MUTANT {name}: exit={code} {first}')
        if code == 0:
            survived.append(name)
    assert not survived, 'mutants survived: ' + ', '.join(survived)
    print(f'PASS mutants: {len(MUTANTS)} of {len(MUTANTS)} fail the check')


if __name__ == '__main__':
    main()
