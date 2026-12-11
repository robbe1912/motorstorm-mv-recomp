/* Execute mfc_do_transfer_mode of spu_dma.h on the M49 FF-composite case
 * (#468). scripts/check_spu_ff_composite_guard.py compiles it against the
 * production header and against mutants of it. A policy GET of image 200
 * whose EA high word (MFC_EAH) is 0xFFFFFFFF is consumed: it moves no data.
 * Every neighbour case (another image, not policy mode, another high word, a
 * PUT) still transfers through the low word. The stubs are those of
 * fixtures/spu_mfc_registers.c. Exit 0 = every case holds; 1 = a case failed. */
#ifndef _WIN32
#include <pthread.h>
#endif
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "spu_dma.h"
#include "spu_inplace_merge_runtime.inc"
#include "spu_mfc_registry.h"

static uint8_t memory[0x40000];

static SPU_THREAD_LOCAL mfc_engine* active_mfc;
spu_ipm_state* spu_ipm_for(spu_context* ctx) { (void)ctx; return &active_mfc->ipm; }
uint8_t* vm_base = memory;
uint8_t g_vm_page_bitmap[65536 / 8];
int g_cri_video_dma;
uint32_t g_spu_image_src_ea, g_spu_image_ls_start, g_spu_image_span;
uint32_t g_barrier_sync_watch;
void (*g_spu_put_hook)(uint32_t, uint32_t);
void* volatile g_sn_defer_ctx;
volatile unsigned g_sn_defer;
unsigned long long ps3_ms_now(void) { return 0; }
unsigned spu_sn_defer_ticks(void) { return 0; }
unsigned* spu_ls_watch_list(int* n) { *n = 0; return NULL; }
void spu_overlay_note_get(spu_context* c, uint32_t ea, const uint8_t* p, uint32_t n)
{ (void)c; (void)ea; (void)p; (void)n; }
int spu_coh_is_reserved(uint32_t ea) { (void)ea; return 0; }
void spu_coh_notify_write(uint32_t ea) { (void)ea; }
int g_spu_job_dump = -1;
void spu_job_dump_dma(const struct spu_context* ctx, uint32_t lsa, uint32_t ea,
                      uint32_t size, uint32_t cmd, int is_get, const uint8_t* bytes)
{ (void)ctx; (void)lsa; (void)ea; (void)size; (void)cmd; (void)is_get; (void)bytes; }
void spu_coh_notify_write_except(uint32_t ea, const void* c) { (void)ea; (void)c; }
void spu_lockline_lock(void) {}
void spu_lockline_unlock(void) {}
void spu_lockguard_check(spu_context* c, uint32_t ea, const uint8_t* p, uint32_t n, const char* what)
{ (void)c; (void)ea; (void)p; (void)n; (void)what; }
void spu_ch_wake(spu_context* c) { (void)c; }
/* Curated-runtime observation hooks do not affect these ordered byte checks. */
uint32_t g_ms_last_lsa, g_ms_last_size;
unsigned g_ms_last_img, g_ms_last_seq;
int g_spu_dma_log;
uint32_t g_ydkj_real_taskset_ea;   /* a global of cellSpurs.c */
SPU_THREAD_LOCAL volatile unsigned g_wws_batch_gets;   /* defined in spurs_policy.c */
uint32_t sysmem_spu_alias_fixup(uint32_t ea) { return ea; }
void spu_gread_note(uint32_t ea) { (void)ea; }
void spu_pm_fill_note(spu_context* c, uint32_t lsa, const void* p, const char* why)
{ (void)c; (void)lsa; (void)p; (void)why; }
void spu_pm_store_note(spu_context* c, uint32_t ea, uint32_t lsa, const char* why)
{ (void)c; (void)ea; (void)lsa; (void)why; }
void spu_wp_note(const spu_context* c, uint32_t ea, uint32_t n, const void* p, const char* why)
{ (void)c; (void)ea; (void)n; (void)p; (void)why; }
unsigned mainspin_watch_n(void) { return 0; }
unsigned mainspin_watch_at(int i) { (void)i; return 0; }
void spu_halt(spu_context* c) { (void)c; abort(); }
/* The rest of spu_channels.c is not part of this fixture. */
static uint64_t spu_host_ns(void) { return 0; }
static int spu_mfc_atomic(spu_context* c, uint32_t cmd) { (void)c; (void)cmd; return 0; }
int (*g_spu_user_event_hook)(spu_context*, uint32_t) = NULL;
void (*g_spu_out_mbox_hook)(uint32_t, uint32_t, int, uint32_t) = NULL;


static int failures;

static void check(int ok, const char* what)
{
    if (!ok) { failures++; fprintf(stderr, "FAIL %s\n", what); }
    else printf("ok %s\n", what);
}

enum { T_LSA = 0x2000, T_EAL = 0x20000, T_SIZE = 256, T_GET = 0x40, T_PUT = 0x20 };

/* One transfer of 256 bytes between LS 0x2000 and guest 0x20000 with the
 * given high word. Returns 1 when data moved in the direction of cmd. */
static int moved(spu_context* c, int policy, uint32_t image, uint32_t ea_hi, uint32_t cmd, int* rc)
{
    for (unsigned i = 0; i < T_SIZE; i++) {
        memory[T_EAL + i] = (uint8_t)(0xA0u ^ i);
        c->ls[T_LSA + i] = (uint8_t)(0x50u ^ i);
    }
    c->policy_mode = policy;
    c->image_id = image;
    *rc = mfc_do_transfer_mode(c, T_LSA, ((uint64_t)ea_hi << 32) | T_EAL, T_SIZE, cmd, 1, 0);
    int all = 1;
    for (unsigned i = 0; i < T_SIZE; i++) {
        if (cmd == T_GET) all &= c->ls[T_LSA + i] == (uint8_t)(0xA0u ^ i);
        else all &= memory[T_EAL + i] == (uint8_t)(0x50u ^ i);
    }
    return all;
}

/* No byte changed on either side. */
static int untouched(const spu_context* c)
{
    for (unsigned i = 0; i < T_SIZE; i++)
        if (c->ls[T_LSA + i] != (uint8_t)(0x50u ^ i) || memory[T_EAL + i] != (uint8_t)(0xA0u ^ i))
            return 0;
    return 1;
}

int main(void)
{
    memset(g_vm_page_bitmap, 0xFF, sizeof g_vm_page_bitmap);
    mfc_engine engine;
    mfc_engine_init(&engine);
    active_mfc = &engine;
    spu_context* c = (spu_context*)calloc(1, sizeof *c);
    if (!c) return 1;
    spu_context_init(c, 0);
    int rc;
    int m = moved(c, 1, 200, 0xFFFFFFFFu, T_GET, &rc);
    check(rc == 0 && !m && untouched(c), "image 200 policy GET with EAH 0xFFFFFFFF is consumed, no data moves");
    check(moved(c, 1, 201, 0xFFFFFFFFu, T_GET, &rc), "image 201 policy GET with EAH 0xFFFFFFFF transfers the low word");
    check(moved(c, 0, 200, 0xFFFFFFFFu, T_GET, &rc), "image 200 GET outside policy mode transfers");
    check(moved(c, 1, 200, 0, T_GET, &rc), "image 200 policy GET with EAH 0 transfers");
    check(moved(c, 1, 200, 0xFFFFFFFEu, T_GET, &rc), "image 200 policy GET with EAH 0xFFFFFFFE transfers");
    check(moved(c, 1, 200, 0xFFFFFFFFu, T_PUT, &rc), "image 200 policy PUT with EAH 0xFFFFFFFF transfers");
    /* A consumed GET must not abort the list before a later stall element. */
    spu_ls_write32(c, 0x3000, T_SIZE);
    spu_ls_write32(c, 0x3004, T_EAL);
    spu_ls_write32(c, 0x3008, 0x80000000u);
    spu_ls_write32(c, 0x300c, T_EAL);
    spu_ls_write32(c, 0x3010, 0);
    spu_ls_write32(c, 0x3014, T_EAL);
    rc = mfc_run_list_mode(c, 0x3000, 3, T_LSA, 0xFFFFFFFF00000000ull, T_GET, 1, 0);
    check(rc == 0 && c->list_stall_mask == 2 && c->list_stall_remaining[1] == 1,
          "consumed list GET reaches the next stall and preserves the remaining element");
    return failures ? 1 : 0;
}
