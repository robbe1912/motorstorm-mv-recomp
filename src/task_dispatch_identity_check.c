/* Authored dispatcher-boundary fixture; no guest code or real host threads. */
#include "spu_workload.h"
#include "win32_compat.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <errno.h>
#ifndef _WIN32
#include <pthread.h>
#endif
#ifdef POOL_API
#include "spu_task_pool.h"   /* the job type embeds a pool item */
#endif
#ifdef TASK_MEMO_API
#include "spu_fingerprint_cache.h"   /* the actual task-image fingerprint owner */
#endif

/* ACTUAL_JOB_TYPE */

uint8_t *vm_base;
uint32_t g_ydkj_real_taskset_ea, g_ydkj_real_taskid;
uint32_t spu_thread_register_phantom(void) { return 17; }
static unsigned s_async_disp[64], s_async_ret[64];
#ifdef LIFECYCLE_API
static void ts_lock(void) {}
static void ts_unlock(void) {}
int spu_task_claim_locked(uint32_t ea, uint8_t* h, uint32_t id, spu_task_owner* o) {
    static uint64_t sequence; (void)h;
    *o = (spu_task_owner){ea, id, 1, ++sequence}; return 1;
}
int spu_task_cancel_locked(const spu_task_owner* o, uint8_t* h) { (void)o; (void)h; return 1; }
#endif
static void entry(spu_context *c) { (void)c; abort(); }
/* Slot 2 holds the fingerprint of the memo image, filled in by the memo case
 * from the value the check computed independently of this fixture. */
static struct { uint64_t fp; spu_lifted_entry_fn fn; int image_id; }
    s_registry[] = {{42, entry, 1}, {0, entry, 0}};
static unsigned s_registry_count = 1;
static spu_async_job captured;
static unsigned spawns;
static int refuse_spawn;
uint64_t spu_workload_fingerprint(const void *data, size_t size) {
    const uint8_t *image = data;
    (void)size;
    /* Deterministic legal interleaving: caller B publishes before A captures. */
    g_ydkj_real_taskset_ea = 0x20000;
    g_ydkj_real_taskid = 7;
    return image[0];
}
static unsigned long long loadtime_us(void) { return 0; }
static int loadtime_on(void) { return 0; }
static void loadtime_event(const char *a, const char *b) { (void)a; (void)b; }
static void fixture_setname(uintptr_t t, const char *n) { (void)t; (void)n; }
#define ps3_thread_setname fixture_setname
static void capture_job(void *p) {
    captured = *(spu_async_job *)p;
    spawns++;
    free(p);
}
#ifdef _WIN32
static DWORD WINAPI spu_async_thread(LPVOID p) { (void)p; abort(); }
static HANDLE WINAPI fixture_create(LPSECURITY_ATTRIBUTES a, SIZE_T s,
        LPTHREAD_START_ROUTINE f, LPVOID p, DWORD flags, LPDWORD id) {
    (void)a; (void)s; (void)flags; (void)id;
    if (f != spu_async_thread) abort();
    if (refuse_spawn) return NULL;
    capture_job(p);
    return (HANDLE)1;
}
static BOOL WINAPI fixture_close(HANDLE h) { return h == (HANDLE)1; }
#define CreateThread fixture_create
#define CloseHandle fixture_close
#else
static void *spu_async_thread(void *p) { (void)p; abort(); }
static int fixture_create(pthread_t *t, const pthread_attr_t *a,
        void *(*f)(void *), void *p) {
    (void)a; if (f != spu_async_thread) abort();
    if (refuse_spawn) return EAGAIN;
    capture_job(p); *t = (pthread_t)1; return 0;
}
static int fixture_detach(pthread_t t) { (void)t; return 0; }
#define pthread_create fixture_create
#define pthread_detach fixture_detach
#endif
static int pool_on;   /* PS3RECOMP_SPU_TASK_POOL=1: hand the job to the pool */
#ifdef POOL_API
/* Pool stand-ins: a hand-off captures the job as a spawn does. */
static spu_task_pool s_spu_task_pool;
static int spu_task_pool_enabled(void) { return pool_on; }
static void spu_task_pool_report(void) {}
static void spu_async_pool_run(void *p) { (void)p; abort(); }
static int fixture_pool_submit(spu_task_pool *pool, spu_task_pool_item *it,
        void (*run)(void *), void *arg) {
    if (pool != &s_spu_task_pool || run != spu_async_pool_run ||
        it != &((spu_async_job *)arg)->pool_item) abort();
    if (refuse_spawn) return 0;
    capture_job(arg);
    return 1;
}
#define spu_task_pool_submit fixture_pool_submit
#ifdef _WIN32
static int fixture_pool_submit_ex(spu_task_pool *pool, spu_task_pool_item *it,
        void (*run)(void *), void *arg, HANDLE *new_thread) {
    *new_thread = NULL;
    return fixture_pool_submit(pool, it, run, arg);
}
#define spu_task_pool_submit_ex fixture_pool_submit_ex
#endif
#endif

/* ACTUAL_FINGERPRINT_OWNER */

/* ACTUAL_DISPATCH_APIS */

static int generic(const uint8_t *image) {
#ifdef ASYNC_HAS_ARGUMENT
    return spu_workload_dispatch_async(image, 1, 0, NULL);
#else
    return spu_workload_dispatch_async(image, 1, 0);
#endif
}
static int owned_dispatch(const uint8_t *image, uint32_t size, uint32_t ts, uint32_t id) {
    g_ydkj_real_taskset_ea = ts; g_ydkj_real_taskid = id;
#ifdef EXPLICIT_TASK_API
    return spu_workload_dispatch_task(image, size, 0, NULL, ts, id);
#else
    (void)size;
    return generic(image);
#endif
}
#ifdef TASK_MEMO_API
/* The real task-image fingerprint owner, hashed as the image it is given. A
 * wrong identity, a stale memo or a memo switch ignored by the wrapper all fail
 * here: the registry only holds the fingerprint of the unchanged image. */
static int memo_cases(uint64_t expect) {
    static uint8_t image[4096];
    int failures = 0;
    for (size_t i = 0; i < sizeof image; i++) image[i] = (uint8_t)(i * 37 + 19);
    if (!spu_fp_task_memo_on()) { fprintf(stderr, "FAIL memo switch off\n"); return 1; }
    if (spu_workload_fingerprint_task(image, sizeof image) != expect) {
        fprintf(stderr, "FAIL memo identity: wrong image fingerprint\n"); failures++;
    }
    s_registry[1].fp = expect;
    s_registry_count = 2;
    refuse_spawn = 0;
    for (unsigned i = 0; i < 3; i++) {   /* unchanged image: one hash, reused */
        unsigned before = spawns;
        if (!owned_dispatch(image, sizeof image, 0x10000, 9) || spawns != before + 1 ||
            captured.taskset_ea != 0x10000 || captured.taskid != 9) {
            fprintf(stderr, "FAIL memo dispatch: round=%u got=%08X/%u\n",
                    i, captured.taskset_ea, captured.taskid);
            failures++; break;
        }
    }
    /* A changed image must never reuse the stored hash, so a stale memo cannot
     * authorize a dispatch under the old identity. */
    image[10] ^= 0xa5;
    unsigned before = spawns;
    if (owned_dispatch(image, sizeof image, 0x10000, 9) || spawns != before) {
        fprintf(stderr, "FAIL memo stale: changed image reused the stored hash\n"); failures++;
    }
    s_registry[1].fp = 0; s_registry_count = 1;
    return failures;
}
#endif
static int cases(void) {
    const uint8_t image[] = {42}, missing[] = {43};
    int failures = 0;
    refuse_spawn = 0;
    for (unsigned i = 0; i < 256; i++) {
        unsigned before = spawns;
        if (!owned_dispatch(image, 1, 0x10000, i % 128) || spawns != before + 1 ||
            captured.taskset_ea != 0x10000 || captured.taskid != i % 128) {
            fprintf(stderr, "FAIL explicit identity: iteration=%u got=%08X/%u\n",
                    i, captured.taskset_ea, captured.taskid);
            failures++; break;
        }
    }
    if (!generic(image) || captured.taskset_ea != 0 || captured.taskid != 0) {
        fprintf(stderr, "FAIL generic dispatch inherited another task\n"); failures++;
    }
    unsigned before = spawns;
    if (generic(missing) || spawns != before) { failures++; }
#ifdef EXPLICIT_TASK_API
    if (spu_workload_dispatch_task(image, 1, 0, NULL, 0x10000, 128) ||
        spu_workload_dispatch_task(image, 1, 0, NULL, 0, 7) || spawns != before)
        failures++;
    uint32_t arg[4] = {0x11, 0x22, 0x33, 0x44};
    if (!spu_workload_dispatch_task(image, 1, 0, arg, 0x10000, 3) ||
        !captured.have_r3 || memcmp(captured.r3, arg, sizeof arg)) failures++;
    arg[0] = 0;
    if (captured.r3[0] != 0x11) failures++;
    before = spawns;
#endif
    refuse_spawn = 1;
    if (owned_dispatch(image, 1, 0x10000, 3) || spawns != before) { failures++; }
    return failures;
}
int main(int argc, char **argv) {
#ifdef TASK_MEMO_API
    /* The memo run: argv[1] is the fingerprint of the memo image that the check
     * computed on its own, so the fixture never agrees with a wrong product. */
    if (argc > 1) {
        int failures = memo_cases(strtoull(argv[1], NULL, 10));
        printf("task memo fixture failures=%d spawns=%u\n", failures, spawns);
        return failures ? 1 : 0;
    }
#endif
    int failures = cases();
#ifdef POOL_API
    /* The same cases with the async task pool switched on. */
    pool_on = 1;
    failures += cases();
#endif
    printf("task identity fixture failures=%d spawns=%u\n", failures, spawns);
    return failures ? 1 : 0;
}
