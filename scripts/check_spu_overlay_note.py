#!/usr/bin/env python3
"""SPU GET overlay note: O(1) reject and staging hash memo (issue 390).

Compiles the production overlay registry, the staging accumulator, the reject
test and spu_overlay_note_get from spu_channels.c with an authored fixture.
Images are synthetic C0DEC0DE headers over pseudo-random bytes; nothing is
read from a game. The fixture runs a corpus in two views: through
spu_overlay_note_get (decisions and state) and through spu_stage_accumulate
transfers, a burst longer than a way, a copy of a context mid-burst, a burst
that began on another host thread, a second host thread with its own ways, the
EA, size and window boundaries of the reject, and both header modes. The
traces of the production build must equal those of the reference build (hash
without the memo, reject call removed). With --mutants, eight source mutants
must each fail a rule or change a trace. No native execution or speed claim.

--bench builds the reference and the production code with optimization and
prints nanoseconds per module load and per data GET. It measures this host
only."""
import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
SDK = ROOT / 'vendor/ps3recomp'
SOURCE = SDK / 'runtime/spu/spu_channels.c'
HEADER = SDK / 'runtime/spu/spu_jobmod_identity.h'

PRELUDE = r'''
#include "spu_context.h"
#include "spu_jobmod_identity.h"
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifdef _WIN32
#include <windows.h>
#else
#include <pthread.h>
#endif
#if defined(_MSC_VER)
#define SPU_TLS __declspec(thread)
#else
#define SPU_TLS __thread
#endif
/* spu_context.h declares the out-of-line LS diagnostics that spu_channels.c
 * defines. This fixture does not build that unit. A call is an error. */
int g_spu_ls_watch_n;
void spu_ls_watch_slow(uint32_t lsa,int is_write,const uint8_t* p,uint32_t pc,uint32_t lr) {
    (void)lsa;(void)is_write;(void)p;(void)pc;(void)lr;abort();
}
void spu_pm_fill_note(spu_context* ctx,uint32_t lsa,const void* bytes16,const char* src) {
    (void)ctx;(void)lsa;(void)bytes16;(void)src;abort();
}
/* State of spu_channels.c and the memory unit that the extracted code reads. */
uint8_t* vm_base = NULL;
uint32_t g_ms_last_lsa, g_ms_last_size;
unsigned g_ms_last_img, g_ms_last_seq;
volatile unsigned g_spu_jobmod_staged;
/* The workload registry as spu_workload.c serves it: the first entry with
 * the key wins. The game registers its job images after its base images. */
static struct { uint64_t key; int img; uint32_t base; } s_wl[64];
static unsigned s_wl_n;
static void wl(uint64_t key, int img, uint32_t base) {
    s_wl[s_wl_n].key = key; s_wl[s_wl_n].img = img; s_wl[s_wl_n].base = base; s_wl_n++;
}
static void* spu_workload_find_img(uint64_t fingerprint, int* image_id_out) {
    for (unsigned i = 0; i < s_wl_n; i++)
        if (s_wl[i].key == fingerprint) { *image_id_out = s_wl[i].img; return &s_wl[i]; }
    *image_id_out = 0;
    return NULL;
}
static uint32_t spu_workload_img_base(uint64_t fingerprint) {
    for (unsigned i = 0; i < s_wl_n; i++)
        if (s_wl[i].key == fingerprint) return s_wl[i].base;
    return 0;
}
'''

# Authored helpers that follow the production blocks in every fixture.
COMMON = r'''
static uint64_t fnv(const uint8_t* p, uint32_t n) {
    uint64_t h = 1469598103934665603ULL;
    for (uint32_t i = 0; i < n; i++) h = (h ^ p[i]) * 1099511628211ULL;
    return h;
}
static void put(uint8_t* p, uint32_t v) { p[0]=v>>24;p[1]=v>>16;p[2]=v>>8;p[3]=(uint8_t)v; }
static void body(uint8_t* dst, uint32_t size, uint32_t seed) {
    memset(dst, 0, 0x40000); uint32_t s = seed;
    for (uint32_t i = 0; i < size; i++) { s = s*1103515245u+12345u; dst[i] = (uint8_t)(s>>16); }
}
/* Authored image: image size at +0x14, magic at +0x20, link base at +0x28. */
static void image(uint8_t* dst, uint32_t size, uint32_t base, uint32_t seed) {
    body(dst, size, seed); put(dst+0x14, size); put(dst+0x20, 0xC0DEC0DEu); put(dst+0x28, base);
}
'''

# The corpus. mark() and hashed() see the accounting counter of the production blocks.
FIXTURE = r'''
#define CHECK(x) do{if(!(x)){fprintf(stderr,"FAIL line %d: %s\n",__LINE__,#x);exit(1);}}while(0)
/* Bytes hashed since the last mark(). Assertions run in the production build,
 * in the note_get view, and where the step says so. */
static int g_view, g_header, g_count, g_off;
#if SPU_STAGE_MEMO && defined(SPU_STAGE_HASH_ACCOUNTING)
static uint64_t g_mark;
static void mark(void) { g_mark = s_stage_hash_account; }
static void hashed(uint64_t n) {
    if (g_count && !g_off && s_stage_hash_account - g_mark != n) {
        fprintf(stderr, "FAIL line %d: hashed %llu bytes, expected %llu\n", __LINE__,
                (unsigned long long)(s_stage_hash_account - g_mark), (unsigned long long)n);
        exit(1);
    }
}
#else
static void mark(void) {}
static void hashed(uint64_t n) { (void)n; }
#endif

static uint8_t A[0x40000], B[0x40000], C[0x40000], D[0x40000], E[0x40000], F[0x40000];
static uint8_t G[0x40000], H[0x40000], X[0x40000], Y[0x40000], G2[0x40000];
#define A_STAGED 0x12640u
static spu_context* fresh(int policy) {
    spu_context* c = calloc(1, sizeof *c); CHECK(c);
    c->ls = calloc(1, SPU_LS_SIZE); CHECK(c->ls); c->policy_mode = policy; return c;
}
static void reset(spu_context* c) {
    c->resident_ovl = 0; memset(c->resident_code, 0, sizeof c->resident_code);
    c->stage_hashed = 0; c->stage_lo = 0; c->stage_ea0 = 0; c->stage_fnv = 0;
    c->stage_hdr_span = 0; c->stage_hdr_len = 0; c->stage_hdr_fnv = 0;
}
/* One GET as the DMA path issues it: the bytes land in LS, then the hook. */
static void get(spu_context* c, uint32_t lsa, const void* src, uint32_t n, uint32_t ea) {
    memcpy(c->ls + lsa, src, n);
    if (!g_view) {
        spu_overlay_note_get(c, ea, c->ls + lsa, n);
        printf("N ovl=%d", c->resident_ovl);
        for (unsigned i = 0; i < 4; ++i)
            printf(" %X:%X:%X:%d:%X", c->resident_code[i].lsa, c->resident_code[i].size,
                   c->resident_code[i].source_ea, c->resident_code[i].image_id, c->resident_code[i].rel);
        /* A rejected transfer leaves the stage fields of an ended burst as
         * they were, so they count only while a burst is in progress. */
        printf(" sh=%X", c->stage_hashed);
        if (c->stage_hashed)
            printf(" lo=%X ea0=%X fnv=%016llX span=%X hlen=%X hfnv=%016llX", c->stage_lo, c->stage_ea0,
                   (unsigned long long)c->stage_fnv, c->stage_hdr_span, c->stage_hdr_len,
                   (unsigned long long)c->stage_hdr_fnv);
        printf(" st=%u last=%X:%X:%u:%u\n", g_spu_jobmod_staged, g_ms_last_lsa, g_ms_last_size,
               g_ms_last_img, g_ms_last_seq);
    } else {
        uint64_t keys[2] = {0, 0};
        unsigned k = spu_stage_accumulate(c, c->ls + lsa, lsa, ea, n, g_header, keys);
        CHECK(k <= 2);
        printf("A k=%u %016llX %016llX lo=%X ea0=%X hashed=%X fnv=%016llX span=%X hlen=%X hfnv=%016llX\n",
               k, (unsigned long long)keys[0], (unsigned long long)keys[1], c->stage_lo, c->stage_ea0,
               c->stage_hashed, (unsigned long long)c->stage_fnv, c->stage_hdr_span, c->stage_hdr_len,
               (unsigned long long)c->stage_hdr_fnv);
        for (unsigned i = 0; i < k; ++i) {   /* the caller ends the burst on a hit */
            int img = 0; spu_workload_find_img(keys[i], &img);
            if (img) { c->stage_hashed = 0; break; }
        }
    }
}
/* Stage [0, total) of img at lsa in chunks of `chunk` bytes. */
static void load(spu_context* c, const uint8_t* img, uint32_t lsa, uint32_t total, uint32_t chunk, uint32_t ea) {
    for (uint32_t off = 0; off < total; ) {
        uint32_t n = total - off < chunk ? total - off : chunk;
        get(c, lsa + off, img + off, n, ea + off);
        off += n;
    }
}
static spu_context *L0, *L1, *L2, *N0, *M0;
/* Memo behavior: loads on one context and one host thread. */
static void steps_memo(void) {
    /* 1. First load, then the repeat load. */
    mark(); load(L0, A, 0x4000, A_STAGED, 0x4000, 0x10000000u); hashed(A_STAGED);
    mark(); load(L0, A, 0x4000, A_STAGED, 0x4000, 0x10000000u); hashed(0);
    /* 2. The same image with other transfer sizes: other records. */
    mark(); load(L0, A, 0x4000, A_STAGED, 0x2340, 0x10000000u); hashed(A_STAGED);
    mark(); load(L0, A, 0x4000, A_STAGED, 0x2340, 0x10000000u); hashed(0);
    /* 3. Padded load and the largest image. */
    mark(); load(L0, B, 0x4000, 0x17A00, 0x4000, 0x10010000u); hashed(0x17A00);
    mark(); load(L0, B, 0x4000, 0x17A00, 0x4000, 0x10010000u); hashed(0);
    mark(); load(L0, D, 0x4000, 0x1DDC0, 0x4000, 0x10020000u); hashed(0x1DDC0);
    mark(); load(L0, D, 0x4000, 0x1DDC0, 0x4000, 0x10020000u); hashed(0);
    /* 4. The ways hold more than four images. A fifth image is new, and
     *    the first one is still there. */
    mark(); load(L0, C, 0x4000, A_STAGED, 0x4000, 0x10030000u); hashed(A_STAGED);
    mark(); load(L0, A, 0x4000, A_STAGED, 0x4000, 0x10000000u); hashed(0);
    /* 5. The same address with one changed byte in the third transfer: the
     *    first two records hold, the rest is hashed. Then the first bytes
     *    again. */
    mark(); load(L0, G, 0x4000, A_STAGED, 0x4000, 0x10000000u); hashed(A_STAGED - 0x8000);
    mark(); load(L0, A, 0x4000, A_STAGED, 0x4000, 0x10000000u); hashed(A_STAGED - 0x8000);
    /* 6. A short image at the 0x800 offer threshold. */
    mark(); load(L0, E, 0x4000, 0x900, 0x480, 0x10040000u); hashed(0x900);
    mark(); load(L0, E, 0x4000, 0x900, 0x480, 0x10040000u); hashed(0);
    /* 7. A burst that another transfer interrupts, then the full load. */
    mark(); load(L0, A, 0x4000, 0x8000, 0x4000, 0x10000000u); hashed(0);
    mark(); get(L0, 0x20000, X, 0x4000, 0x60000000u); hashed(0);
    mark(); load(L0, A, 0x4000, A_STAGED, 0x4000, 0x10000000u); hashed(0);
    /* 8. An image with no identity, then contiguous data after it: the
     *    records grow, then they hold. */
    mark(); load(L0, C, 0x4000, A_STAGED, 0x4000, 0x10030000u);
    get(L0, 0x4000 + A_STAGED, X, 0x400, 0x61000000u); get(L0, 0x4000 + A_STAGED + 0x400, X + 0x400, 0x400, 0x61000400u);
    hashed(0x800);
    mark(); load(L0, C, 0x4000, A_STAGED, 0x4000, 0x10030000u);
    get(L0, 0x4000 + A_STAGED, X, 0x400, 0x61000000u); get(L0, 0x4000 + A_STAGED + 0x400, X + 0x400, 0x400, 0x61000400u);
    hashed(0);
    /* 9. A copy of the context continues the burst: it hashes and it does
     *    not take the cursor. The original then continues with the memo. */
    { spu_context* copy = malloc(sizeof *copy); CHECK(copy);
      mark(); load(L0, A, 0x4000, 0x8000, 0x4000, 0x10000000u); hashed(0);
      *copy = *L0; copy->ls = malloc(SPU_LS_SIZE); CHECK(copy->ls); memcpy(copy->ls, L0->ls, SPU_LS_SIZE);
      mark(); load(copy, A + 0x8000, 0x4000 + 0x8000, A_STAGED - 0x8000, 0x4000, 0x10008000u); hashed(A_STAGED - 0x8000);
      mark(); load(L0, A + 0x8000, 0x4000 + 0x8000, A_STAGED - 0x8000, 0x4000, 0x10008000u); hashed(0);
      free(copy->ls); free(copy); }
    /* 10. Transfers of 0x10 bytes: more records than a way holds. The
     *     header key hits at 0x8A0 and ends the burst. The repeat load
     *     replays 64 records (0x20 + 63 * 0x10 bytes). */
    mark(); load(L0, F, 0x4000, 0x8C0, 0x10, 0x10050000u); hashed(0x8A0);
    mark(); load(L0, F, 0x4000, 0x8C0, 0x10, 0x10050000u); hashed(0x8A0 - 0x410);
    /* 11. A burst longer than a way: 8 records of 0x4000, then no record. */
    mark(); load(L0, H, 0x4000, 0x20040, 0x4000, 0x10060000u); hashed(0x20040);
    mark(); load(L0, H, 0x4000, 0x20040, 0x4000, 0x10060000u); hashed(0x40);
}
/* Boundaries of the reject. */
static void steps_reject(void) {
    /* A rejected transfer changes no stage field. The GET runs in each
     * build; only the production build holds the rule. */
    reset(L1);
    L1->stage_lo = 0x1234; L1->stage_ea0 = 0x5678; L1->stage_fnv = 0xABULL;
    L1->stage_hdr_span = 0x999; L1->stage_hdr_len = 7; L1->stage_hdr_fnv = 0xCDULL;
    get(L1, 0x4000, X, 0x4000, 0x70000000u);
#if SPU_STAGE_MEMO
    if (!g_view && g_header) {
        CHECK(L1->stage_lo == 0x1234 && L1->stage_ea0 == 0x5678 && L1->stage_fnv == 0xABULL);
        CHECK(L1->stage_hdr_span == 0x999 && L1->stage_hdr_len == 7 && L1->stage_hdr_fnv == 0xCDULL);
    }
#endif
    reset(L1);
    /* In the window, below it, at its end, and past its end. */
    mark(); get(L1, 0x4000, X, 0x4000, 0x70000000u); hashed(g_header ? 0 : 0x4000);
    mark(); get(L1, 0x3F00, X, 0x100, 0x70000000u); hashed(0);
    mark(); get(L1, 0x3A000, X, 0x4000, 0x70000000u); hashed(g_header ? 0 : 0x4000);
    mark(); get(L1, 0x3A001, X, 0x4000, 0x70000000u); hashed(0);
    /* 0x2F bytes wait for the header. The next 0x30 bytes make the burst data. */
    mark(); get(L1, 0x8000, X, 0x2F, 0x70000000u); hashed(0);
    mark(); get(L1, 0x802F, X, 0x30, 0x70000000u); hashed(0);
    mark(); get(L1, 0x9000, X, 0x30, 0x70000000u); hashed(g_header ? 0 : 0x30);
    mark(); get(L1, 0x9030, X + 0x30, 0x30, 0x70000000u); hashed(g_header ? 0 : 0x30);
    /* A context that is not a policy context never stages. */
    mark(); get(N0, 0x4000, X, 0x4000, 0x70000000u); hashed(0);
    /* A burst in progress is not rejected: its second transfer has no magic
     * and is hashed. The image then has other bytes, then its own again. */
    mark(); load(L1, A, 0x4000, 0x4000, 0x4000, 0x10000000u); hashed(0);
    mark(); load(L1, X, 0x8000, 0x4000, 0x4000, 0x70008000u); hashed(0x4000);
    mark(); load(L1, A + 0x8000, 0xC000, A_STAGED - 0x8000, 0x4000, 0x10008000u); hashed(A_STAGED - 0x8000);
    mark(); load(L1, A, 0x4000, A_STAGED, 0x4000, 0x10000000u); hashed(A_STAGED - 0x4000);
}
/* The registry path: EA, signature and resident span boundaries. */
static void steps_registry(void) {
    spu_overlay_register_source(0x20000000u, 7);
    get(L2, 0x30000, X, 0x100, 0x20000000u);
    get(L2, 0x30100, X, 0x100, 0x20000004u);
    spu_overlay_register_source(0x20001000u, 8);
    get(L2, 0x30000, X, 0x100, 0x20001000u);
    spu_overlay_register_source(0x1FFFFF00u, 9);
    get(L2, 0x30000, X, 0x100, 0x1FFFFF00u);
    spu_overlay_register_region(0x21000000u, 0x800, 10);
    get(L2, 0x10000, X, 0x100, 0x21000000u);
    get(L2, 0x3FC00, X, 0x100, 0x21000000u);
    get(L2, 0x107F0, X, 0x20, 0x22000000u);      /* past the end of the source: invalidated */
    get(L2, 0x10000, X, 0x100, 0x21000000u);
    get(L2, 0x10800, X, 0x10, 0x23000000u);      /* starts at the end of the span */
    get(L2, 0xFF00, X, 0x100, 0x23000000u);      /* ends at the start of the span */
    get(L2, 0x10040, X, 0x10, 0x21000040u);      /* the same bytes from the same source */
    get(L2, 0x10040, X, 0x10, 0x24000000u);      /* other bytes over the span: invalidated */
    spu_overlay_register_sig(X, 5);
    get(L2, 0x30000, X, 0x100, 0x20000000u);
    get(L2, 0x2C820, X, 511, 0x30000000u);       /* one byte below the signature size */
    get(L2, 0x2C820, X, 512, 0x30000000u);
    get(L2, 0x2C820, X, 0x1000, 0x30000000u);
}
/* A second host thread has its own ways: its first load hashes. */
static void other_thread(void) {
    spu_context* c = fresh(1); int save = g_count;
    g_count = !g_view && g_header;
    mark(); load(c, A, 0x4000, A_STAGED, 0x4000, 0x50000000u); hashed(A_STAGED);
    mark(); load(c, A, 0x4000, A_STAGED, 0x4000, 0x50000000u); hashed(0);
    mark(); load(c, A, 0x4000, A_STAGED, 0x2340, 0x50000000u); hashed(A_STAGED);
    mark(); load(c, A, 0x4000, A_STAGED, 0x2340, 0x50000000u); hashed(0);
    /* The first half of G2 on M0, as L0 holds the first half of A. G2
     * differs from A in its first 0x4000 bytes only. The main thread
     * continues this burst at the offset where L0's burst continues. */
    mark(); load(M0, G2, 0x4000, 0x8000, 0x4000, 0x51000000u); hashed(0x8000);
    g_count = save; free(c->ls); free(c);
}
/* Capacity: a third host thread starts with empty ways. Each way holds one
 * image. A new image takes the way that was used least recently. */
static void capacity_thread(void) {
#if SPU_STAGE_MEMO
    enum { N = SPU_STAGE_MEMO_WAYS };
#else
    enum { N = 16 };
#endif
    enum { IMAGE = 0x900 };
    static uint8_t img[N][0x40000], more[2][0x40000];    /* image() clears 0x40000 bytes */
    const uint32_t ea = 0x72000000u;
    spu_context* c = fresh(1); int save = g_count;
    g_count = !g_view && g_header;
    for (unsigned k = 0; k < N; ++k) image(img[k], IMAGE, 0x4000, 101 + k);
    image(more[0], IMAGE, 0x4000, 201); image(more[1], IMAGE, 0x4000, 202);
    /* Each image hashes at its first load and not at its repeat load. */
    for (unsigned k = 0; k < N; ++k) {
        mark(); load(c, img[k], 0x4000, IMAGE, 0x4000, ea + k * 0x10000u); hashed(IMAGE);
        mark(); load(c, img[k], 0x4000, IMAGE, 0x4000, ea + k * 0x10000u); hashed(0);
    }
    /* The next image takes the way of image 0, the least recently used one.
     * Image 0 loads again and takes the way of image 1. */
    mark(); load(c, more[0], 0x4000, IMAGE, 0x4000, 0x73000000u); hashed(IMAGE);
    mark(); load(c, img[0], 0x4000, IMAGE, 0x4000, ea); hashed(IMAGE);
    /* A load of image 2 makes it the most recent one. The next new image
     * takes the way of image 3, not of image 2. The reload of image 3 then
     * takes the way of image 4. */
    mark(); load(c, img[2], 0x4000, IMAGE, 0x4000, ea + 2u * 0x10000u); hashed(0);
    mark(); load(c, more[1], 0x4000, IMAGE, 0x4000, 0x74000000u); hashed(IMAGE);
    mark(); load(c, img[2], 0x4000, IMAGE, 0x4000, ea + 2u * 0x10000u); hashed(0);
    mark(); load(c, img[3], 0x4000, IMAGE, 0x4000, ea + 3u * 0x10000u); hashed(IMAGE);
    /* The other ways hold. */
    for (unsigned k = 5; k < N; ++k) {
        mark(); load(c, img[k], 0x4000, IMAGE, 0x4000, ea + k * 0x10000u); hashed(0);
    }
    mark(); load(c, more[0], 0x4000, IMAGE, 0x4000, 0x73000000u); hashed(0);
    mark(); load(c, more[1], 0x4000, IMAGE, 0x4000, 0x74000000u); hashed(0);
    mark(); load(c, img[0], 0x4000, IMAGE, 0x4000, ea); hashed(0);
    /* Image 1 and image 4 lost their ways. */
    mark(); load(c, img[4], 0x4000, IMAGE, 0x4000, ea + 4u * 0x10000u); hashed(IMAGE);
    mark(); load(c, img[1], 0x4000, IMAGE, 0x4000, ea + 0x10000u); hashed(IMAGE);
    g_count = save; free(c->ls); free(c);
}
#ifdef _WIN32
static DWORD WINAPI capacity(void* p) { (void)p; capacity_thread(); return 0; }
#else
static void* capacity(void* p) { (void)p; capacity_thread(); return NULL; }
#endif
#ifdef _WIN32
static DWORD WINAPI other(void* p) { (void)p; other_thread(); return 0; }
#else
static void* other(void* p) { (void)p; other_thread(); return NULL; }
#endif
static void corpus(void) {
    reset(L0); reset(L1); reset(L2); reset(N0); reset(M0);
    g_count = !g_view && g_header;
    steps_memo();
    steps_reject();
    /* The first half of a load on L0. The other host thread then begins
     * image G2 on M0. This thread continues both bursts (below). */
    mark(); load(L0, A, 0x4000, 0x8000, 0x4000, 0x10000000u); hashed(0);
#ifdef _WIN32
    { HANDLE t = CreateThread(NULL, 0, other, NULL, 0, NULL); CHECK(t);
      CHECK(WaitForSingleObject(t, INFINITE) == WAIT_OBJECT_0); CHECK(CloseHandle(t)); }
#else
    { pthread_t t; CHECK(pthread_create(&t, NULL, other, NULL) == 0); CHECK(pthread_join(t, NULL) == 0); }
#endif
    /* The ways of a new thread: the capacity and the replacement. */
#ifdef _WIN32
    { HANDLE t = CreateThread(NULL, 0, capacity, NULL, 0, NULL); CHECK(t);
      CHECK(WaitForSingleObject(t, INFINITE) == WAIT_OBJECT_0); CHECK(CloseHandle(t)); }
#else
    { pthread_t t; CHECK(pthread_create(&t, NULL, capacity, NULL) == 0); CHECK(pthread_join(t, NULL) == 0); }
#endif
    /* M0's burst began on the other thread. Its next transfer equals the
     * next transfer of A, but the bytes before it were not proved on this
     * thread: the burst hashes to its end and misses. L0 then continues
     * with the memo. */
    mark(); load(M0, G2 + 0x8000, 0x4000 + 0x8000, A_STAGED - 0x8000, 0x4000, 0x51008000u);
    hashed(A_STAGED - 0x8000);
    mark(); load(L0, A + 0x8000, 0x4000 + 0x8000, A_STAGED - 0x8000, 0x4000, 0x10008000u); hashed(0);
    /* In legacy mode each burst hashes, and the memo holds a data burst. */
    if (!g_view) {
        g_count = !g_header;
        mark(); load(L0, Y, 0x2C820, 0x1E20, 0x400, 0x62000000u); hashed(0x1E20);
        mark(); load(L0, Y, 0x2C820, 0x1E20, 0x400, 0x62000000u); hashed(0);
        mark(); load(L0, Y, 0x2C820, 0x1E20, 0x800, 0x62000000u); hashed(0x1E20);
        mark(); load(L0, Y, 0x2C820, 0x1E20, 0x800, 0x62000000u); hashed(0);
        g_count = 0;
    }
    steps_registry();
}
int main(int argc, char** argv) {
    g_off = argc > 1;   /* "no-account": the byte accounting is not checked */
    g_header = spu_jobmod_header_fnv_enabled();
    image(A, 0x12660, 0x4000, 7); image(B, 0x179B0, 0x4000, 11); image(C, 0x12660, 0x4000, 23);
    image(D, 0x1DDC0, 0x4000, 29); image(E, 0x900, 0x4000, 31); image(F, 0x8C0, 0x4000, 37);
    image(H, 0x20040, 0x4000, 41); body(X, 0x21000, 43); put(X + 0x20, 0x12345678u); body(Y, 0x1E20, 47);
    put(Y + 0x20, 0x87654321u);
    memcpy(G, A, 0x40000); G[0x9000] ^= 0xFF;
    memcpy(G2, A, 0x40000); G2[0x100] ^= 0xFF;
    for (unsigned i = 0; i < 28; i++) wl(0x5A5A000000000000ULL + i, 0, 0);
    wl(fnv(A, 0x12640), 210, 0x4000); wl(fnv(B, 0x17990), 218, 0x4000); wl(fnv(D, 0x1DDA0), 219, 0x4000);
    wl(fnv(E, 0x8E0), 211, 0x4000); wl(fnv(F, 0x8A0), 212, 0x4000); wl(fnv(H, 0x20020), 213, 0x4000);
    L0 = fresh(1); L1 = fresh(1); L2 = fresh(1); N0 = fresh(0); M0 = fresh(1);
    corpus();          /* through spu_overlay_note_get */
    g_view = 1;
    corpus();          /* through spu_stage_accumulate */
    puts("PASS overlay note corpus");
    return 0;
}
'''

BENCH = r'''
#include <time.h>
#define NMODULES 10
/* Image sizes of the ten lifted job images (jobmods_manifest.json). */
static const uint32_t sizes[NMODULES] = {75360, 122288, 9008, 31376, 60112, 96688, 79088, 119440, 5936, 45360};
static uint32_t span[NMODULES];   /* bytes that stage one image: its size minus the 0x20 trailer */
static uint8_t images[NMODULES][0x40000], data[0x40000];
static spu_context* c;
#ifdef _WIN32
static LARGE_INTEGER freq;
static double now(void) { LARGE_INTEGER t; QueryPerformanceCounter(&t); return (double)t.QuadPart / (double)freq.QuadPart; }
#else
static double now(void) { struct timespec ts; timespec_get(&ts, TIME_UTC); return ts.tv_sec + ts.tv_nsec * 1e-9; }
#endif
static int less(const void* a, const void* b) { double x = *(const double*)a, y = *(const double*)b; return x < y ? -1 : x > y; }
static double median(double* v, unsigned n) { qsort(v, n, sizeof *v, less); return v[n / 2]; }
/* The DMA copy is outside the timing: the hook reads the bytes in LS. A load
 * is the row of 0x4000-byte GETs that stages one image into the policy
 * window at LS 0x4000. */
static double hook_load(unsigned i) {
    double t0 = now();
    for (uint32_t off = 0; off < span[i]; ) {
        uint32_t n = span[i] - off < 0x4000 ? span[i] - off : 0x4000;
        spu_overlay_note_get(c, 0x10000000u + off, c->ls + 0x4000 + off, n);
        off += n;
    }
    return (now() - t0) * 1e9;
}
static void load(unsigned i) { memcpy(c->ls + 0x4000, images[i], span[i]); hook_load(i); }
int main(void) {
    enum { R = 201, CALLS = 1000, BATCHES = 200 };
    static const uint32_t get_sizes[4] = {0x4000, 0x800, 0x100, 0x40};
    static double t[R], tt[BATCHES];
#ifdef _WIN32
    freopen("nul", "w", stderr); QueryPerformanceFrequency(&freq);
#else
    freopen("/dev/null", "w", stderr);
#endif
    spu_jobmod_header_fnv_enabled();
    for (unsigned i = 0; i < NMODULES; i++) {
        span[i] = sizes[i] - 0x20;
        image(images[i], sizes[i], 0x4000, 7 + i); wl(fnv(images[i], span[i]), 210 + (int)i, 0x4000);
    }
    body(data, 0x4000, 43); put(data + 0x20, 0x12345678u);
    for (unsigned i = 0; i < 28; i++) wl(0x5A5A000000000000ULL + i, 0, 0);
    c = calloc(1, sizeof *c); c->ls = calloc(1, SPU_LS_SIZE); c->policy_mode = 1;
    for (unsigned r = 0; r < 20; r++) for (unsigned i = 0; i < NMODULES; i++) load(i);
    for (unsigned i = 0; i < NMODULES; i++) {
        for (unsigned r = 0; r < R; r++) {   /* nine other images, then image i: no way holds it */
            for (unsigned j = 0; j < NMODULES; j++) if (j != i) load(j);
            memcpy(c->ls + 0x4000, images[i], span[i]); t[r] = hook_load(i);
        }
        printf("first %u %u %.0f\n", sizes[i], (span[i] + 0x3FFF) / 0x4000, median(t, R));
    }
    for (unsigned i = 0; i < NMODULES; i++) {
        for (unsigned r = 0; r < R; r++) { load(i); memcpy(c->ls + 0x4000, images[i], span[i]); t[r] = hook_load(i); }
        printf("repeat %u %u %.0f\n", sizes[i], (span[i] + 0x3FFF) / 0x4000, median(t, R));
    }
    memcpy(c->ls + 0x20000, data, 0x4000);
    for (unsigned k = 0; k < 4; k++) {
        for (unsigned q = 0; q < CALLS; q++) spu_overlay_note_get(c, 0x60000000u, c->ls + 0x20000, get_sizes[k]);
        for (unsigned b = 0; b < BATCHES; b++) {
            double t0 = now();
            for (unsigned q = 0; q < CALLS; q++) spu_overlay_note_get(c, 0x60000000u, c->ls + 0x20000, get_sizes[k]);
            tt[b] = (now() - t0) * 1e9 / CALLS;   /* nanoseconds per GET */
        }
        printf("get %u %.1f\n", get_sizes[k], median(tt, BATCHES));
    }
    return 0;
}
'''

REJECT_CALL = '    if (spu_overlay_get_reject(ctx, ea, ls, lsa, size)) return;\n'
SELECT = 'w->rec[0].n == size &&\n                memcmp(w->bytes, ls, size) == 0)'
MUTANTS = {
    # The reject test is gone: a data GET in the window runs the accumulator.
    'reject-removed': [(REJECT_CALL, '')],
    # Too wide: a transfer that continues a burst is rejected too, and the load is lost.
    'reject-too-wide': [('return ctx->stage_hashed == 0u && size >= 0x30u && stage_be32(ls + 0x20) != 0xC0DEC0DEu &&',
                         'return size >= 0x30u && stage_be32(ls + 0x20) != 0xC0DEC0DEu &&')],
    # The registry summary is held across a registration: a new source EA is rejected.
    'summary-held-across-registry-change': [(
        '    /* The summary precedes the count: a GET on another thread that sees the\n'
        '     * count sees the summary of this entry too. */\n'
        '    if (has_sig) s_ovl_sig_n++;\n'
        '    else {\n'
        '        if (content_ea < s_ovl_ea_lo) s_ovl_ea_lo = content_ea;\n'
        '        if (content_ea > s_ovl_ea_hi) s_ovl_ea_hi = content_ea;\n'
        '    }\n', '')],
    # The bytes are not compared: a changed byte at the same address keeps the old key.
    'memo-compare-removed': [(SELECT, 'w->rec[0].n == size)'),
                             ('r->n == size && memcmp(w->bytes + off, ls, size) == 0)', 'r->n == size)')],
    # The record is taken without its length: other transfer sizes keep the old key.
    'memo-key-without-size': [(SELECT, 'memcmp(w->bytes, ls, size) == 0)'),
                              ('r->off == off && r->n == size && memcmp', 'r->off == off && memcmp')],
    # Each thread starts its scan at the first set: the cursor of one thread
    # overwrites the cursor of the other.
    'memo-shared-across-threads': [(
        '(int)(__atomic_fetch_add(&s_stage_memo_next, 1u, __ATOMIC_RELAXED) % SPU_STAGE_MEMO_POOL)', '0')],
    # The cursor ignores the burst state: a burst with other bytes before the
    # call takes the records of the burst of another context.
    'memo-cursor-state-ignored': [(
        's->ctx != ctx || off != s->off_next || ctx->stage_fnv != s->fnv ||\n'
        '               ctx->stage_hdr_fnv != s->hdr_fnv || ctx->stage_hdr_len != s->hdr_len', '0')],
    # The set stays leased: each later call loses the cursor and hashes.
    'memo-lease-kept': [('__atomic_clear(&s->leased, __ATOMIC_RELEASE);', ';')],
    # A burst that matches no way takes the first way each time.
    'memo-least-recently-used-ignored': [(
        '            for (unsigned i = 1; i < SPU_STAGE_MEMO_WAYS; ++i)\n'
        '                if (s->ways[i].used < s->way->used)\n'
        '                    s->way = &s->ways[i];\n', '')],
    # The use of a way is not stamped: every way keeps the stamp 0.
    'memo-way-use-not-stamped': [('        s->way->used = ++s->used;\n', '')],
    # A set of four ways.
    'memo-four-ways': [('#define SPU_STAGE_MEMO_WAYS  16u', '#define SPU_STAGE_MEMO_WAYS  4u ')],
}
MODES = ('1', '0')
PARTS = ('registry', 'register_sig', 'dump', 'good', 'identity', 'reject', 'note_get')


def between(text, begin, end):
    i = text.index(begin)
    return text[i:text.index(end, i)]


def function(text, signature):
    i = text.index(signature)
    return text[i:text.index('\n}\n', i) + 3]


def production_text():
    text = SOURCE.read_text(encoding='utf-8')
    end = '/* ---- end staged jobmod identity ---- */'
    return dict(
        registry=between(text, '/* ---- Swappable code overlays', '/* Register one-way runtime entries'),
        register_sig=function(text, 'void spu_overlay_register_sig('),
        dump=function(text, 'static void spu_ovl_dump('),
        good='static uint32_t s_stage_good_src[8];\nstatic unsigned s_stage_good_n;\n',
        identity=between(text, '/* ---- Staged jobmod identity ----', end) + end + '\n',
        reject=function(text, 'static inline int spu_overlay_get_reject('),
        note_get=function(text, 'void spu_overlay_note_get('))


def apply(parts, pairs):
    """A copy of the production parts with each (old, new) pair applied once."""
    out = dict(parts)
    for old, new in pairs:
        hits = [k for k, v in out.items() if old in v]
        assert len(hits) == 1 and out[hits[0]].count(old) == 1, old
        out[hits[0]] = out[hits[0]].replace(old, new)
    return out


def compile_fixture(out, label, parts, fixture, defines, optimize=False):
    """Build one executable from the production parts and a fixture. Returns
    the build exit code, the executable and the compiler log."""
    target = out / label
    target.mkdir()
    c = target / 'check.c'
    c.write_text(PRELUDE + ''.join(parts[k] for k in PARTS) + COMMON + fixture, encoding='utf-8')
    exe = target / ('check.exe' if os.name == 'nt' else 'check')
    includes = [SDK / 'include', SDK / 'runtime/spu', SDK / 'runtime/platform']
    env = os.environ.copy()
    if os.name == 'nt':
        sys.path.insert(0, str(ROOT / 'scripts'))
        from project import build_environment
        env = build_environment()
        cmd = [env['MV_CLANG'], '/nologo', '/D_CRT_SECURE_NO_WARNINGS', '/UNDEBUG', *('/D' + d for d in defines),
               *('/I' + str(p) for p in includes), str(c), '/Fe' + str(exe), '/Fo' + str(target) + os.sep]
        if optimize:
            cmd.insert(1, '/O2')
    else:
        cmd = [env.get('CC') or shutil.which('cc'), '-std=gnu11', '-pthread', '-UNDEBUG', '-Wall',
               '-Wno-unused-function', *('-D' + d for d in defines),
               *('-I' + str(p) for p in includes), '-o', str(exe), str(c)]
        if optimize:
            cmd.insert(1, '-O2')
    build = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=300)
    log = build.stdout + build.stderr
    (target / 'build.log').write_text(log, encoding='utf-8')
    return dict(build=build.returncode, exe=str(exe), log=log[-2500:])


def run(built, mode, account=True):
    """Run one executable with SPU_JOBMOD_HEADER_FNV set to mode. Returns the
    exit code, the stdout trace and the last stderr line."""
    env = {k: v for k, v in os.environ.items() if k != 'SPU_JOBMOD_HEADER_FNV'}
    env['SPU_JOBMOD_HEADER_FNV'] = mode
    done = subprocess.run([built['exe']] + ([] if account else ['no-account']), env=env,
                          capture_output=True, text=True, timeout=300)
    return dict(returncode=done.returncode, stdout=done.stdout,
                stderr=done.stderr.strip()[-600:])


def first_difference(a, b):
    """1-based number of the first line that differs, or None when equal."""
    x, y = a.splitlines(), b.splitlines()
    for i in range(max(len(x), len(y))):
        if i >= len(x) or i >= len(y) or x[i] != y[i]:
            return i + 1
    return None


def build_run(out, label, parts, memo):
    """Build the corpus fixture and run it in both header modes."""
    built = compile_fixture(out, label, parts, FIXTURE, ['SPU_STAGE_HASH_ACCOUNTING', 'SPU_STAGE_MEMO=%d' % memo])
    if built['build']:
        errors = '\n'.join(x for x in built['log'].splitlines() if 'error' in x.lower())
        print(f'{label}: compile failed')
        print(errors[-2000:] or built['log'])
        return None
    modes = {mode: run(built, mode) for mode in MODES}
    print(f'{label}: header mode exit {modes["1"]["returncode"]}, legacy mode exit {modes["0"]["returncode"]}')
    for mode in MODES:
        if modes[mode]['returncode']:
            print('  ' + (modes[mode]['stderr'].splitlines()[-1] if modes[mode]['stderr'] else 'no output'))
    return dict(build=0, modes=modes)


def check(out, report):
    """The production trace equals the reference trace in both header modes."""
    parts = production_text()
    reference = build_run(out, 'reference', apply(parts, MUTANTS['reject-removed']), 0)
    if reference is None or any(reference['modes'][m]['returncode'] for m in MODES):
        print('FAIL reference build')
        return False, None
    traces = {m: reference['modes'][m]['stdout'] for m in MODES}
    production = build_run(out, 'production', parts, 1)
    if production is None:
        return False, traces
    report.update(reference=reference, production=production)
    ok = True
    for mode in MODES:
        mine = production['modes'][mode]
        if mine['returncode']:
            print(f'FAIL production build in mode {mode}')
            ok = False
            continue
        line = first_difference(mine['stdout'], traces[mode])
        if line is None:
            print(f'PASS mode {mode}: production and reference traces agree, {len(mine["stdout"].splitlines())} lines')
        else:
            ok = False
            print(f'FAIL mode {mode}: trace differs at line {line}')
            print('  production: ' + mine['stdout'].splitlines()[line - 1])
            print('  reference:  ' + traces[mode].splitlines()[line - 1])
    return ok, traces


def mutants(out, report, traces):
    """Each source mutant changes a decision or fails a rule, in at least one
    header mode. A mutant runs twice per mode: with the byte accounting, and
    with it off, so that the report names the mutants that change a decision."""
    parts = production_text()
    ok = True
    for name, pairs in MUTANTS.items():
        built = compile_fixture(out, 'mutant-' + name, apply(parts, pairs), FIXTURE,
                                ['SPU_STAGE_HASH_ACCOUNTING', 'SPU_STAGE_MEMO=1'])
        if built['build']:
            print(f'mutant {name}: rejected (compile error)')
            report['mutants'][name] = dict(rejected=True, why=['compile error'])
            continue
        why, rules = [], []
        for mode in MODES:
            done = run(built, mode)
            if done['returncode']:
                rules.append(f'mode {mode}: ' + (done['stderr'].splitlines()[-1] if done['stderr'] else 'no output'))
            free = run(built, mode, account=False)
            if free['returncode']:
                rules.append(f'mode {mode} without byte accounting: exit {free["returncode"]}')
            line = first_difference(free['stdout'], traces[mode])
            if free['returncode'] == 0 and line is not None:
                why.append(f'mode {mode}: decisions differ from the reference at trace line {line}')
        why += rules
        report['mutants'][name] = dict(rejected=bool(why), why=why)
        print(f'mutant {name}: {"rejected" if why else "SURVIVED"}')
        for line in why:
            print('  ' + line)
        ok &= bool(why)
    return ok


def bench(out):
    """Nanoseconds per call of the reference (before) and of the production code (after)."""
    parts = production_text()
    rows = {}
    for label, text, memo in (('before', apply(parts, MUTANTS['reject-removed']), 0), ('after', parts, 1)):
        built = compile_fixture(out, 'bench-' + label, text, BENCH, ['SPU_STAGE_MEMO=%d' % memo], optimize=True)
        if built['build']:
            print(label, 'compile failed')
            print(built['log'])
            return False
        env = dict(os.environ, SPU_JOBMOD_HEADER_FNV='1')
        done = subprocess.run([built['exe']], env=env, capture_output=True, text=True, timeout=900)
        (out / ('bench-' + label + '.txt')).write_text(done.stdout + done.stderr, encoding='utf-8')
        if done.returncode:
            print(label, 'failed', done.stderr[-500:])
            return False
        rows[label] = [line.split() for line in done.stdout.splitlines()]
    if [(r[0], r[1]) for r in rows['before']] != [(r[0], r[1]) for r in rows['after']]:
        print('bench outputs differ in shape')
        return False
    before = {(r[0], r[1]): r for r in rows['before']}
    after = {(r[0], r[1]): r for r in rows['after']}
    print('Micro-benchmark of this host. Nanoseconds per call, median of 201 loads or of 200 batches.')
    print('Header mode (SPU_JOBMOD_HEADER_FNV=1), one policy context, one thread, empty overlay registry,')
    print('38 workload entries (10 job images after 28 base images). The DMA copy is outside the timing.')
    print('A load is the row of 0x4000-byte GETs that stages one job image: its size minus 0x20.')
    print('image size  GETs   before   after first load   after repeat load   before ns/byte')
    for (kind, size), b in before.items():
        if kind != 'first':
            continue
        a, rep = after[('first', size)], after[('repeat', size)]
        ns = float(b[3])
        print(f'{int(size):10d} {int(b[2]):5d} {ns:9.0f} {float(a[3]):18.0f} {float(rep[3]):19.0f} {ns / int(size):13.3f}')
    print('data GET into the staging window, bytes   before   after')
    for (kind, size), b in before.items():
        if kind == 'get':
            print(f'{int(size):40d} {float(b[2]):9.1f} {float(after[(kind, size)][2]):7.1f}')
    return True


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--mutants', action='store_true', help='also build each source mutant; each must fail a rule or change a trace')
    ap.add_argument('--bench', action='store_true', help='also measure nanoseconds per call on this host')
    ap.add_argument('--output', type=Path)
    args = ap.parse_args()
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ')
    out = (args.output or ROOT / 'temp/checks' / ('spu-overlay-note-' + stamp)).resolve()
    out.mkdir(parents=True, exist_ok=True)
    report = dict(game_inputs=False, source_sha256=hashlib.sha256(SOURCE.read_bytes()).hexdigest(),
                  header_sha256=hashlib.sha256(HEADER.read_bytes()).hexdigest(),
                  checker_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(), mutants={})
    for name, pairs in MUTANTS.items():
        apply(production_text(), pairs)
    ok, traces = check(out, report)
    if args.mutants and traces is not None:
        ok &= mutants(out, report, traces)
    if args.bench:
        ok &= bench(out)
    (out / 'result.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print('PASS' if ok else 'FAIL', out)
    return 0 if ok else 1


if __name__ == '__main__':
    raise SystemExit(main())
