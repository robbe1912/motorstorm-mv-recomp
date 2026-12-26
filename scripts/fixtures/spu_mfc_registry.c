/* Actual registry, authored opaque contexts/engine payloads. No guest bytes. */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "win32_compat.h"
#ifdef _MSC_VER
#define SPU_THREAD_LOCAL __declspec(thread)
#else
#define SPU_THREAD_LOCAL __thread
#endif
static volatile LONG snapshots_freed;
static void snapshot_free(void* p) {
    if (p) InterlockedIncrement(&snapshots_freed);
    free(p);
}
#define free snapshot_free
#include "spu_inplace_merge.h"
#undef free
typedef struct { unsigned tag_mask, queue_count; spu_ipm_state ipm; } mfc_engine;
static void mfc_engine_init(mfc_engine *e) { memset(e, 0, sizeof(*e)); }
static void mfc_engine_destroy(mfc_engine *e) { spu_ipm_release(&e->ipm); }
static unsigned snapshots_allocated;
static void retain_snapshot(mfc_engine* e) {
    spu_ipm_record* r = &e->ipm.records[snapshots_allocated % SPU_IPM_RING];
    r->snap = (uint8_t*)malloc(32);
    if (!r->snap) abort();
    r->cap = 32; r->has = 2;
    e->ipm.active_mask |= (1ULL << (snapshots_allocated % SPU_IPM_RING));
    ++snapshots_allocated;
}
static volatile LONG locks;
static void counted_lock(SRWLOCK *lock) {
    InterlockedIncrement(&locks);
    AcquireSRWLockExclusive(lock);
}
#define AcquireSRWLockExclusive counted_lock
#include "spu_mfc_registry.h"
#undef AcquireSRWLockExclusive
static unsigned checks, failures;
static void check(int ok, const char *name) {
    ++checks;
    if (!ok) { ++failures; fprintf(stderr, "FAIL %s\n", name); }
}
#ifdef SPU_MFC_SPLIT_OWNERS
#define TEST_CTX_COUNT (SPU_MAX_CONTEXTS + 8u)
static int is_inline_engine(const mfc_engine *e) {
    for (unsigned j = 0; j < SPU_MAX_CONTEXTS; ++j)
        if (e == &s_mfc_engines[j].mfc) return 1;
    return 0;
}
static int inline_owners_empty(void) {
    for (unsigned i = 0; i < SPU_MAX_CONTEXTS; ++i)
        if (s_mfc_owners[i] != NULL) return 0;
    return 1;
}
#else
#define TEST_CTX_COUNT 32u
static int is_inline_engine(const mfc_engine *e) {
    for (unsigned j = 0; j < SPU_MAX_CONTEXTS; ++j)
        if (e == &s_mfc_slots[j].mfc) return 1;
    return 0;
}
static int inline_owners_empty(void) {
    for (unsigned i = 0; i < SPU_MAX_CONTEXTS; ++i)
        if (s_mfc_slots[i].ctx) return 0;
    return 1;
}
#endif
static spu_context contexts[TEST_CTX_COUNT];
static mfc_engine *engines[TEST_CTX_COUNT];
static volatile LONG ready, start;
static DWORD WINAPI claim(void *arg) {
    unsigned i = (unsigned)(uintptr_t)arg;
    InterlockedIncrement(&ready);
    ULONGLONG deadline = GetTickCount64() + 5000;
    while (!InterlockedCompareExchange(&start, 0, 0)) {
        if (GetTickCount64() > deadline) return 1;
        SwitchToThread();
    }
    engines[i] = mfc_for(&contexts[i]);
    return 0;
}
static DWORD WINAPI release_other_thread(void *ctx) {
    spu_mfc_release((spu_context *)ctx); return 0;
}
int main(void) {
    HANDLE threads[TEST_CTX_COUNT];
    for (unsigned i = 0; i < TEST_CTX_COUNT; ++i) {
        threads[i] = CreateThread(NULL, 0, claim, (void *)(uintptr_t)i, 0, NULL);
        if (!threads[i]) return 2;
    }
    ULONGLONG deadline = GetTickCount64() + 5000;
    while (InterlockedCompareExchange(&ready, 0, 0) != (LONG)TEST_CTX_COUNT) {
        if (GetTickCount64() > deadline) return 2;
        SwitchToThread();
    }
    InterlockedExchange(&start, 1);
    int joined = 1;
    for (unsigned i = 0; i < TEST_CTX_COUNT; ++i) {
        DWORD code = 1;
        if (WaitForSingleObject(threads[i], 10000) != WAIT_OBJECT_0 ||
            !GetExitCodeThread(threads[i], &code) || code) joined = 0;
        CloseHandle(threads[i]);
    }
    check(joined, "concurrent claims complete");
    int unique = 1, fresh = 1;
    unsigned inline_count = 0, overflow_count = 0;
    for (unsigned i = 0; i < TEST_CTX_COUNT; ++i) {
        if (!engines[i]) return 2;
        if (engines[i]->queue_count || engines[i]->tag_mask) fresh = 0;
        for (unsigned j = 0; j < i; ++j) if (engines[i] == engines[j]) unique = 0;
        if (is_inline_engine(engines[i])) ++inline_count;
        else ++overflow_count;
    }
    check(unique, "retained contexts own distinct engines");
    check(fresh, "new engines start with empty queues and tags");
#ifdef SPU_MFC_SPLIT_OWNERS
    check(inline_count == SPU_MAX_CONTEXTS && overflow_count == 8u,
          "32 inline slots filled and 8 overflow contexts retained");
#endif
    for (unsigned i = 0; i < TEST_CTX_COUNT; ++i) {
        engines[i]->tag_mask = 0x100 + i;
        retain_snapshot(engines[i]);
    }
    int stable = 1, private_ok = 1, warm_locks = 0;
    for (unsigned i = 0; i < TEST_CTX_COUNT; ++i) {
        if (mfc_for(&contexts[i]) != engines[i]) stable = 0; /* warm this host */
        LONG before = locks;
        for (unsigned n = 0; n < 1000; ++n)
            if (mfc_for(&contexts[i]) != engines[i]) stable = 0;
        warm_locks += locks - before;
        if (engines[i]->tag_mask != 0x100 + i) private_ok = 0;
    }
    check(stable, "warm lookups preserve engine identity");
    check(private_ok, "queue and tag ownership stays private");
    check(warm_locks == 0, "warm lookups acquire no registry locks");
    /* This thread holds a cached overflow pointer; another releases it while
     * its SPU is stopped. Reusing the same context address must be fresh. */
    unsigned victim = 0;
    for (unsigned i = 0; i < TEST_CTX_COUNT; ++i) {
        if (!is_inline_engine(engines[i])) { victim = i; break; }
    }
    (void)mfc_for(&contexts[victim]);
    HANDLE releaser = CreateThread(NULL, 0, release_other_thread, &contexts[victim], 0, NULL);
    if (!releaser || WaitForSingleObject(releaser, 10000) != WAIT_OBJECT_0) return 2;
    CloseHandle(releaser);
#ifdef SPU_MFC_SPLIT_OWNERS
    /* The cross-thread release bumped generation; all inline owners refresh
     * lock-free via s_mfc_owners[] without taking s_mfc_claim_lock. */
    LONG before_gen = locks;
    int inline_refresh_ok = 1;
    for (unsigned i = 0; i < TEST_CTX_COUNT; ++i) {
        if (i == victim || !is_inline_engine(engines[i])) continue;
        if (mfc_for(&contexts[i]) != engines[i]) inline_refresh_ok = 0;
    }
    check(inline_refresh_ok && locks == before_gen,
          "generation refresh of all 32 inline owners acquires zero locks");
#endif
    mfc_engine *reused = mfc_for(&contexts[victim]);
    check(reused->tag_mask == 0 && reused->queue_count == 0,
          "cross-thread release invalidates cached pointer and address reuse");
    reused->tag_mask = 0x800;
    retain_snapshot(reused);
    unsigned last = TEST_CTX_COUNT - 1u;
    spu_mfc_release(&contexts[last]); /* also invalidate an unrelated cache */
    if (victim != last)
        check(mfc_for(&contexts[victim])->tag_mask == 0x800,
              "unrelated release preserves live engine payload");
    unsigned inline_owner = TEST_CTX_COUNT, overflow_owner = TEST_CTX_COUNT;
    mfc_engine *overflow_engine = NULL;
    for (unsigned i = 0; i < last; ++i) {
        if (i == victim) continue;
        mfc_engine *e = mfc_for(&contexts[i]);
        if (is_inline_engine(e)) inline_owner = i;
        else { overflow_owner = i; overflow_engine = e; }
    }
    if (inline_owner == TEST_CTX_COUNT || overflow_owner == TEST_CTX_COUNT) return 2;
    spu_mfc_release(&contexts[inline_owner]);
    check(mfc_for(&contexts[overflow_owner]) == overflow_engine &&
          overflow_engine->tag_mask == 0x100 + overflow_owner,
          "free inline slot does not migrate an existing overflow owner");
    for (unsigned i = 0; i < TEST_CTX_COUNT; ++i) spu_mfc_release(&contexts[i]);
    check(inline_owners_empty(), "all inline owners released");
    check(s_mfc_overflow == NULL, "all private overflow engines released");
    check((unsigned)snapshots_freed == snapshots_allocated,
          "registry releases snapshot ownership");
    /* A stopped stack owner can be unreadable. The range operation must use
     * only its address, and must preserve owners at and beyond the upper bound. */
    for (unsigned i = 0; i < TEST_CTX_COUNT; ++i) {
        engines[i] = mfc_for(&contexts[i]);
        engines[i]->tag_mask = 0x900 + i;
        retain_snapshot(engines[i]);
    }
    (void)mfc_for(&contexts[0]);
    unsigned half = TEST_CTX_COUNT / 2u;
    memset(contexts, 0xA5, sizeof(contexts[0]) * half);
    unsigned before = (unsigned)snapshots_freed;
    spu_mfc_forget_range((uintptr_t)&contexts[0], (uintptr_t)&contexts[half]);
    check((unsigned)snapshots_freed == before + half,
          "range cleanup frees inline and overflow snapshots");
    int preserved = 1, reset = 1;
    for (unsigned i = half; i < TEST_CTX_COUNT; ++i)
        if (mfc_for(&contexts[i]) != engines[i] || engines[i]->tag_mask != 0x900 + i)
            preserved = 0;
    check(preserved, "range upper bound and disjoint owners remain live");
    for (unsigned i = 0; i < half; ++i) {
        mfc_engine* e = mfc_for(&contexts[i]);
        if (e->tag_mask || e->queue_count || e->ipm.next || e->ipm.active_mask) reset = 0;
        for (unsigned j = 0; j < SPU_IPM_RING; ++j)
            if (e->ipm.records[j].snap) reset = 0;
    }
    check(reset, "range cleanup invalidates cached state before address reuse");
    for (unsigned i = 0; i < TEST_CTX_COUNT; ++i) spu_mfc_release(&contexts[i]);
    check((unsigned)snapshots_freed == snapshots_allocated,
          "all snapshot allocations leave registry ownership");
    printf("checks=%u failures=%u warm_locks=%d\n", checks, failures, warm_locks);
    return failures ? 1 : 0;
}
