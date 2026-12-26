/* Game-free harness of the FIFO walker of the vendored cellGcmSys.c (issue
 * 333). rsx_fifo_trace.c and bench_rsx_fifo.c include it. Windows only.
 *
 * The build passes /DGCM_SOURCE="<cellGcmSys.c>". The harness maps the IO
 * pages 0 to 15 to the guest pages 0x10000000 to 0x10FFFFFF (1 MB each), so
 * the IO offset of a word is its byte offset from 0x10000000. It writes an
 * authored stream there and drains it through cellGcm_rsx_process_fifo.
 *
 * FIFO_HARNESS_REAL_DECODER: define it before this include when the build
 * links rsx_commands.c. Without it the harness holds stubs for
 * rsx_process_method, rsx_transform_constant_packet,
 * rsx_transform_program_packet and rsx_state_init.
 * With it, ppu_memory.h gives cellGcmSys.c a static inline vm_write32 under
 * another name, and the external vm_write32 that rsx_commands.c calls is the
 * one below. */
#ifndef RSX_FIFO_HARNESS_H
#define RSX_FIFO_HARNESS_H

#include <windows.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "../../runtime/platform/win32_compat.h"
/* sys_timer.h declares lv2_sync_wake under _WIN32 only. */
void lv2_sync_wake(void);
#ifdef FIFO_HARNESS_REAL_DECODER
#define vm_write32 fifo_harness_vm_write32
#endif
#include GCM_SOURCE
#ifdef FIFO_HARNESS_REAL_DECODER
#undef vm_write32
#endif

/* Walker stubs: the same set as scripts/fixtures/gcm_flip_prompt.c. */
uint8_t* vm_base;
uint32_t ppu_vm_size;
int g_resv_store_active;
uint32_t g_ww_lo, g_ww_hi;
volatile int g_spu_coh_armed;
void ppu_resv_break_store(uint64_t ea) { (void)ea; }
void ps3_ww_report_inline(uint32_t a, uint64_t v, int w) { (void)a; (void)v; (void)w; }
int spu_coh_is_reserved(uint32_t a) { (void)a; return 0; }
void spu_coh_notify_write(uint32_t a) { (void)a; }
void spu_lockline_lock(void) {}
void spu_lockline_unlock(void) {}
uint32_t sysmem_spu_alias_fixup(uint32_t ea) { return ea; }
void rsx_fps_stats_on_flip(void) {}
void lv2_sync_wake(void) {}
void lv2_timebase_frame(void) {}   /* PS3_TIMEBASE_PIN: sys_timer.c is not part of this fixture */
#ifndef FIFO_HARNESS_REAL_DECODER
u32 g_rsx_last_reference;
#endif
void rsx_d3d12_composite_from_offscreen(u32 raw_off) { (void)raw_off; }
int rsx_draw_engine_enabled(void) { return 0; }
void rsx_draw_engine_method(u32 method, u32 arg) { (void)method; (void)arg; }
int rsx_live_draw_enabled(void) { return 0; }
void rsx_live_draw_method(u32 method, u32 arg) { (void)method; (void)arg; }
void rsx_live_draw_note_resolve(u32 a, u32 b, u32 c, u32 d) { (void)a; (void)b; (void)c; (void)d; }
int rsx_live_draw_blit(u32 a, u32 b, u32 c, u32 d, u32 e, u32 f, u32 w, u32 h)
{ (void)a; (void)b; (void)c; (void)d; (void)e; (void)f; (void)w; (void)h; return 0; }
int rsx_live_draw_resolve_blit(u32 a, u32 b, u32 c, u32 d, u32 e, u32 f, u32 g, u32 h,
                               u32 x, u32 y, u32 w, u32 hh)
{ (void)a; (void)b; (void)c; (void)d; (void)e; (void)f; (void)g; (void)h; (void)x; (void)y; (void)w; (void)hh; return 0; }
void rsx_raise_user_cmd(u32 arg) { (void)arg; }
ps3_guest_caller_fn g_ps3_guest_caller;
PPU_THREAD_LOCAL ppu_context* g_active_ctx;
void ppu_dump_guest_stack(ppu_context* c, const char* t) { (void)c; (void)t; }
void ppu_dump_bctrl_ring(uint32_t id, const char* t) { (void)id; (void)t; }
#ifndef FIFO_HARNESS_REAL_DECODER
#include "rsx_fifo_run_off.h"
void rsx_state_init(rsx_state* state) { memset(state, 0, sizeof *state); }
int rsx_process_method(rsx_state* state, u32 method, u32 data)
{
    (void)state; (void)method; (void)data;
    return 0;
}
/* Refused: the FIFO runs the per-word path (the stub above). */
int rsx_transform_constant_packet(rsx_state* state, u32 method, const u32* words, u32 count)
{ (void)state; (void)method; (void)words; (void)count; return 0; }
int rsx_transform_program_packet(rsx_state* state, u32 method, const u32* words, u32 count)
{ (void)state; (void)method; (void)words; (void)count; return 0; }
/* The FIFO block decode (issue 333) with the stub decoder. The kind table
 * has one slot for each method (RSX_METHOD_SLOTS of the decoder is 8192); a
 * test sets a slot to 1 to make the block path skip that method. The block
 * path then makes the calls of the per-word path, without the skipped
 * words. */
#define FIFO_HARNESS_KIND_SLOTS 8192u
static unsigned char fifo_harness_kinds[FIFO_HARNESS_KIND_SLOTS];
const unsigned char* rsx_method_kinds(void) { return fifo_harness_kinds; }
u32 rsx_method_none_kind(void) { return 1u; }
u32 rsx_process_block(rsx_state* state, u32 method, u32 step, const unsigned char* words, u32 count, u32* none)
{
    u32 skipped = 0;
    for (u32 i = 0; i < count; i++, method += step, words += 4u) {
        if (fifo_harness_kinds[method >> 2]) skipped++;
        else rsx_process_method(state, method, rsx_fifo_block_word(words));
    }
    *none = skipped;
    return count - skipped;
}
#else
void vm_write32(uint32_t a, uint32_t v) { fifo_harness_vm_write32(a, v); }
void ps3_ms(const char* key) { (void)key; }
#endif

#define FIFO_EA 0x10000000u
#define FIFO_PAGES 16u
#define FIFO_CALL_LIMIT 100000u

static u32 fifo_put;

/* Returns 0. Exits with a message when the guest memory does not map. */
static void fifo_init(void)
{
    vm_base = VirtualAlloc(NULL, 1ull << 32, MEM_RESERVE, PAGE_NOACCESS);
    if (!vm_base) { fprintf(stdout, "FAIL vm reservation\n"); exit(1); }
    if (!VirtualAlloc(vm_base, 0x10000, MEM_COMMIT, PAGE_READWRITE) ||
        !VirtualAlloc(vm_base + FIFO_EA, FIFO_PAGES << 20, MEM_COMMIT, PAGE_READWRITE) ||
        !VirtualAlloc(vm_base + VM_HLE_INJECT_BASE, 0x10000, MEM_COMMIT, PAGE_READWRITE)) {
        fprintf(stdout, "FAIL guest memory\n");
        exit(1);
    }
    for (u32 page = 0; page < FIFO_PAGES; page++) s_ea_address_table[page] = (u16)(0x100u + page);
    s_gcm_syscall_mode = 1;
}

/* Writes n words as the FIFO, sets put behind the last word and get to 0. */
static void fifo_stream(const u32* w, u32 n)
{
    for (u32 i = 0; i < n; i++) vm_write32(FIFO_EA + 4u * i, w[i]);
    fifo_put = 4u * n;
    vm_write32(GCM_CONTROL_GUEST_ADDR + 0, fifo_put);
    s_fifo_getoff = 0;
}

/* Drains the stream. Returns the number of walker calls. */
static u32 fifo_drain(void)
{
    u32 calls = 0;
    while (s_fifo_getoff != fifo_put && calls < FIFO_CALL_LIMIT) {
        cellGcm_rsx_process_fifo();
        calls++;
    }
    return calls;
}

#define CHECK(cond, what) do { if (!(cond)) { printf("FAIL %s\n", what); return 1; } } while (0)

#endif
