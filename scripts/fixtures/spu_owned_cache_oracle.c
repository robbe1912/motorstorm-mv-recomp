/* Oracle of the admission cache design (lever A of the SPU host diet). No game input.
 *
 * One random run feeds spu_native_owned_run_ok and spu_owned_cached_run_ok with the same
 * state and asks for the same answer. The run makes registration sequences (random
 * slots, random LSAs and sizes, with ranges that end above SPU_LS_SIZE and ranges that
 * pass 2^32), changes every switch and the admission word, changes every state field of
 * the admission tests, and asks the pcs of the boundaries of each range, of the
 * boundaries of each interval, and random pcs. A part of the steps queries the pcs of
 * the last step again, so that a hit follows a write or a change of the state.
 *
 * scripts/check_spu_host_diet.py --mutants changes one rule of the cache in a copy of
 * the fixture. The mutant is rejected when this oracle fails.
 *
 * Argument: the seed. The exit code is 1 on the first different answer.
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "spu_owned_cache.h"

uint64_t g_spu_owned_generation = 0;
/* The process-wide words that spu_native_owned.h declares. The defaults hold the state
 * of a run without launch options: no job dump, native services on, no LS watch. */
int g_spu_job_dump = -1;
int g_spu_ls_watch_n = 0;
int g_spu_pm_svc_on = 1;
long g_spu_owned_cache_hits[2];

static int t_jobs = 1, t_image = 0, t_observed = 0;
int spu_native_owned_enabled(void) { return t_jobs; }
int spu_native_owned_image(void) { return t_image; }
int spu_native_owned_observed(void) { return t_observed; }
static long t_probe_calls, t_svc_calls, t_svc_answer;
void spu_job_dump_probe(const struct spu_context* ctx, uint32_t pc) { (void)ctx; (void)pc; t_probe_calls++; }
int spu_pm_svc_can_run(const spu_context* ctx, uint32_t pc) { (void)ctx; (void)pc; t_svc_calls++; return t_svc_answer; }

static uint32_t s_seed;
static uint32_t rnd(void)
{
    s_seed ^= s_seed << 13; s_seed ^= s_seed >> 17; s_seed ^= s_seed << 5;
    return s_seed;
}
static uint32_t pick(const uint32_t* pool, int n) { return pool[rnd() % (uint32_t)n]; }
static const uint32_t P_LSA[] = {0, 4, 0x100, 0x1000, 0x1FFC, 0x2000, 0x2040, 0x2100, 0x3FFF0, 0x3FFFC,
                                 0x40000, 0x40004, 0x7FFF0, 0xFFFFFFF0u, 0xFFFFFFFCu, 0xFFFFFFFFu};
static const uint32_t P_SIZE[] = {0, 4, 8, 0x40, 0x100, 0x1000, 0x4000, 0x20000, 0x3E000, 0x40000, 0x7FFFFFFFu,
                                  0x80000000u, 0xFFFFFFF0u, 0xFFFFFFFFu};
static const int P_IMAGE[] = {0, 0, -1, 1, 200, 210, -200};

static uint8_t       t_frame[64];   /* an interrupt frame that is not ours */
static spu_context    t_ctx;
static uint8_t        t_ls[SPU_LS_SIZE];
static spu_owned_cache t_cache;

/* Writers of the resident list, in the form of the runtime (spu_channels.c). Each
 * makes the generation +1. */
static void w_register(int slot, uint32_t lsa, uint32_t size, int image_id)
{
    t_ctx.resident_code[slot].lsa = lsa;
    t_ctx.resident_code[slot].size = size;
    t_ctx.resident_code[slot].source_ea = 0;
    t_ctx.resident_code[slot].rel = 0;
    t_ctx.resident_code[slot].image_id = image_id;
    g_spu_owned_generation++; }   /* bump: register */
static void w_clear(int slot)
{
    t_ctx.resident_code[slot].image_id = 0;
    g_spu_owned_generation++; }   /* bump: clear */
static void w_clear_all(void)
{
    memset(t_ctx.resident_code, 0, sizeof t_ctx.resident_code);
    g_spu_owned_generation++; }   /* bump: clear all */

static const char* slots(char* line)
{
    int n = 0;
    for (int i = 0; i < SPU_OWNED_SLOTS; i++)
        n += snprintf(line + n, 512 - (size_t)n, " [%d] lsa=0x%X size=0x%X image=%d", i,
                      t_ctx.resident_code[i].lsa, t_ctx.resident_code[i].size, t_ctx.resident_code[i].image_id);
    return line;
}

int main(int argc, char** argv)
{
    unsigned seed = argc > 1 ? (unsigned)strtoul(argv[1], 0, 0) : 1u;
    long steps = argc > 2 ? atol(argv[2]) : 40000L;
    s_seed = seed ? seed : 1u;
    spu_context_init(&t_ctx, 0);
    t_ctx.ls = t_ls;
    w_clear_all();
    long calls = 0, prev_n = 0, action_counts[4] = {0, 0, 0, 0};
    uint32_t prev[128];
    memset(&t_cache, 0, sizeof t_cache);
    for (long step = 0; step < steps; step++) {
        uint32_t pcs[128];
        int n = 0;
        /* A registration sequence. The switch words go back to "not read": the next
         * admission takes the word again. */
        if (rnd() % 100 < 45) {
            int action = (int)(rnd() % 4);
            action_counts[action]++;
            if (action == 0) w_register((int)(rnd() % (uint32_t)SPU_OWNED_SLOTS), pick(P_LSA, 15), pick(P_SIZE, 13),
                                        P_IMAGE[rnd() % 6]);
            else if (action == 1) w_register((int)(rnd() % (uint32_t)SPU_OWNED_SLOTS), rnd(), rnd(), (int)(rnd() % 500) - 250);
            else if (action == 2) w_clear((int)(rnd() % (uint32_t)SPU_OWNED_SLOTS));
            else w_clear_all();
            /* One time in four the option words go back to "not read": the next
             * admission takes the word again. The other times the word stays taken, so
             * that a hit can follow a write. */
            if (rnd() % 4 == 0) {
                g_spu_native_owned_image = 0; g_spu_native_owned_observed = 0;
                g_spu_native_owned_mode = 0;
            }
            t_image = rnd() % 2 ? 0 : (int)(rnd() % 3 == 0 ? 200 : 1);
            t_observed = (int)(rnd() % 8 == 0);
            spu_admission_retake();
        }
        /* The switches and the admission word. An option word holds the option value
         * plus one after the read. A word of 0 holds "not read": the admission word has
         * no SPU_ADM_GATE bit then, and the production call reads the stop list. */
        if (rnd() % 100 < 35) {
            t_image = rnd() % 2 ? 0 : (int)(rnd() % 3 == 0 ? 200 : 1);
            t_observed = (int)(rnd() % 8 == 0);
            g_spu_native_owned_image = rnd() % 8 == 0 ? 0 : t_image + 1;
            g_spu_native_owned_observed = rnd() % 8 == 0 ? 0 : t_observed + 1;
            g_spu_job_dump = rnd() % 6 == 0 ? 1 : (rnd() % 8 == 0 ? 0 : -1);
            g_spu_ls_watch_n = rnd() % 8 == 0 ? 1 : (rnd() % 8 == 0 ? -1 : 0);
            g_spu_ls_probe = rnd() % 8 == 0 ? 1 : (rnd() % 8 == 0 ? -1 : 0);
            g_spu_smc_watch = rnd() % 8 == 0 ? 1 : (rnd() % 8 == 0 ? -1 : 0);
            if (rnd() % 4 == 0) {
                g_spu_native_owned_image = 0; g_spu_native_owned_observed = 0;
                g_spu_native_owned_mode = 0;
            }
            spu_admission_retake();
        }
        if (rnd() % 100 < 40) g_spu_pm_svc_on = (int)(rnd() % 2);
        if (rnd() % 100 < 40) t_jobs = (int)(rnd() % 2);
        /* The state of the admission tests. */
        t_ctx.image_id = rnd() % 8 == 0 ? -1 : (int)(rnd() % 3 == 0 ? 200 : (rnd() % 3 == 0 ? 210 : 0));
        t_ctx.ls = rnd() % 16 ? t_ls : 0;
        t_ctx.irq_frame = rnd() % 8 == 0 ? t_frame : 0;
        t_ctx.irq_saved = rnd() % 8 == 0 ? 1 : 0;
        t_ctx.int_enable = (int)(rnd() % 4 == 0);
        t_ctx.event_status = rnd() & 0xF;
        t_ctx.event_mask = rnd() & 0xF;
        t_ctx.policy_mode = (int)(rnd() % 2);
        t_ctx.img_ls_base = pick((uint32_t[]){0, 0xA00, 0x1700, 0x2A00, 0x3FF700}, 5);
        t_ctx.pm_pass_end = pick((uint32_t[]){0, 0x2100, 0x3000, 0x3400, 0x3FFFFC}, 5);
        t_ctx.pm_home_hash = rnd() % 2 && t_ctx.img_ls_base + SPU_PM_POLICY_PASS_HOME <= SPU_LS_SIZE
                             ? spu_pm_home_hash(t_ls + t_ctx.img_ls_base) : (rnd() % 4 == 0 ? 1 : 0);
        g_spu_svc_scope.ctx = rnd() % 3 == 0 ? &t_ctx : 0;
        g_spu_svc_scope.ret = rnd();
        g_spu_svc_scope.depth = (int)(rnd() % 4);
        t_svc_answer = (int)(rnd() % 2);
        /* The pcs. */
        for (int i = 0; i < SPU_OWNED_SLOTS && n < 60; i++) {
            const uint32_t lsa = t_ctx.resident_code[i].lsa, size = t_ctx.resident_code[i].size;
            if (!t_ctx.resident_code[i].image_id) continue;
            pcs[n++] = lsa & SPU_LS_MASK; pcs[n++] = (lsa + 4) & SPU_LS_MASK;
            pcs[n++] = (lsa + size) & SPU_LS_MASK; pcs[n++] = (lsa + size - 4) & SPU_LS_MASK;
            pcs[n++] = (lsa - 4) & SPU_LS_MASK; pcs[n++] = (lsa | 2) & SPU_LS_MASK;
            if ((uint64_t)lsa + size > 0x100000000ull) { pcs[n++] = (uint32_t)(lsa + size) & SPU_LS_MASK; }
        }
        if (t_cache.base != t_cache.end && prev_n) {
            pcs[n++] = t_cache.base; pcs[n++] = (t_cache.end - 4) & SPU_LS_MASK;
            pcs[n++] = (t_cache.base + 4) & SPU_LS_MASK;
            pcs[n++] = t_cache.end & SPU_LS_MASK; pcs[n++] = (t_cache.base - 4) & SPU_LS_MASK;
        }
        pcs[n++] = t_ctx.img_ls_base; pcs[n++] = (t_ctx.img_ls_base + SPU_PM_POLICY_PASS_HOME) & SPU_LS_MASK;
        pcs[n++] = t_ctx.img_ls_base & 0x3FFFC; pcs[n++] = t_ctx.pm_pass_end & SPU_LS_MASK;
        for (int k = 0; k < 12 && n < 100; k++) {
            const uint32_t r = rnd();
            pcs[n++] = k < 6 ? r & (SPU_LS_SIZE - 1) & ~(uint32_t)3 : (k < 9 ? r : (r & 0x3FFFC) | (r & 3));
        }
        /* The pcs of the last step: a hit follows a write or a change of the state. */
        if (rnd() % 100 < 40) {
            const long take = prev_n < 20 ? prev_n : 20;
            for (long k = 0; k < take; k++) pcs[n++] = prev[(rnd() % (uint32_t)take)];
        }
        memcpy(prev, pcs, (size_t)n * sizeof pcs[0]);
        prev_n = n;
        for (int k = 0; k < n; k++) {
            const int a = spu_native_owned_run_ok(&t_ctx, pcs[k]);
            const int b = spu_owned_cached_run_ok(&t_ctx, pcs[k], &t_cache);
            calls++;
            if (a != b) {
                char line[512];
                printf("FAIL oracle: seed=%u step=%ld pc=0x%X production=%d cache=%d\n", seed, step, pcs[k], a, b);
                printf("  admission=0x%X image_id=%d ls=%p irq_frame=%p irq_saved=%d int_enable=%d status=0x%X mask=0x%X\n",
                       spu_admission(), t_ctx.image_id, (void*)t_ctx.ls, (void*)t_ctx.irq_frame, t_ctx.irq_saved,
                       t_ctx.int_enable, t_ctx.event_status, t_ctx.event_mask);
                printf("  policy=%d img_ls_base=0x%X pm_pass_end=0x%X home=0x%llX svc_on=%d svc_ctx=%p jobs=%d\n",
                       t_ctx.policy_mode, t_ctx.img_ls_base, t_ctx.pm_pass_end, (unsigned long long)t_ctx.pm_home_hash,
                       g_spu_pm_svc_on, (void*)g_spu_svc_scope.ctx, t_jobs);
                printf("  slots:%s\n", slots(line));
                printf("  cache: kind=%d answer=%d base=0x%X end=0x%X image=%d stamp=%llu generation=%llu\n",
                       t_cache.kind, t_cache.answer, t_cache.base, t_cache.end, t_cache.image,
                       (unsigned long long)t_cache.stamp, (unsigned long long)g_spu_owned_generation);
                return 1;
            }
        }
    }
    printf("oracle: seed=%u steps=%ld calls=%ld hits_owner=%ld hits_none=%ld writers=%ld,%ld,%ld,%ld probe=%ld svc=%ld\n",
           seed, steps, calls, g_spu_owned_cache_hits[1], g_spu_owned_cache_hits[0], action_counts[0], action_counts[1],
           action_counts[2], action_counts[3], t_probe_calls, t_svc_calls);
    if (!g_spu_owned_cache_hits[1] || !g_spu_owned_cache_hits[0] || !action_counts[0] || !action_counts[1] ||
        !action_counts[2] || !action_counts[3]) {
        printf("FAIL oracle: seed=%u does not reach every kind and every writer\n", seed);
        return 1;
    }
    return 0;
}
