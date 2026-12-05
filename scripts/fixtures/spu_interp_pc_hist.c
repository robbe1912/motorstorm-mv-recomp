/* SPU_INTERP_PC_HIST: the histogram of the interpreted guest pcs, on the real
 * runtime files. One process per mode, because the switch reads the
 * environment once.
 *   unit  the helpers of spu_interp_pc_hist.h: the masked index, the entry
 *         rows and the order of the most counted lines.
 *   off   the switch off: the interpreter runs seven instructions twice and
 *         no table holds a step.
 *   on    the switch on: two step counts, two entries and one output line. */
#include "spu_helpers.h"
#include "spu_workload.h"
#include "spu_interp.h"
#include "spu_interp_pc_hist.h"
/* The fork runner defines SPU_INTERP_COUNT_STUBS: that build links a part of
 * the runtime, and spu_interp_count_stubs.h holds the other boundaries. */
#ifdef SPU_INTERP_COUNT_STUBS
#include "spu_interp_count_stubs.h"
#endif
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define HIST_CHECK(x) do { if (!(x)) { fprintf(stderr, "FAIL %s:%d: %s\n", __FILE__, __LINE__, #x); exit(2); } } while (0)

extern void spu_interp_pc_hist_write(const char* why);
extern const spu_pc_hist* spu_interp_pc_hist_table(void);

/* The table with words after it: a step outside the table changes them. */
typedef struct { spu_pc_hist h; uint32_t guard[8]; } guarded_hist;

static guarded_hist g;

static void unit(void)
{
    memset(&g, 0, sizeof g); memset(g.guard, 0x5A, sizeof g.guard);
    /* A pc above the local store counts in the line of its low bits. */
    spu_pc_hist_step(&g.h, 0x40010u); spu_pc_hist_step(&g.h, 0x10u);
    spu_pc_hist_step(&g.h, 0x20u); spu_pc_hist_step(&g.h, 0x20u);
    spu_pc_hist_step(&g.h, 0x30u); spu_pc_hist_step(&g.h, 0x30u); spu_pc_hist_step(&g.h, 0x30u);
    HIST_CHECK(g.h.line[1] == 2 && g.h.line[2] == 2 && g.h.line[3] == 3);
    for (unsigned i = 0; i < SPU_PC_HIST_ENTRIES; i++) HIST_CHECK(!g.h.entry_pc[i] && !g.h.entry_count[i]);
    for (unsigned i = 0; i < 8; i++) HIST_CHECK(g.guard[i] == 0x5A5A5A5Au);
    /* The first rows hold the first distinct pcs. The last row holds the rest. */
    for (unsigned i = 0; i <= SPU_PC_HIST_ENTRIES + 2; i++) spu_pc_hist_enter(&g.h, 0x1000u + 16u * i);
    spu_pc_hist_enter(&g.h, 0x1000u);
    HIST_CHECK(g.h.entry_pc[0] == 0x1000u && g.h.entry_count[0] == 2);
    HIST_CHECK(g.h.entry_pc[SPU_PC_HIST_ENTRIES - 2] == 0x1000u + 16u * (SPU_PC_HIST_ENTRIES - 2));
    HIST_CHECK(g.h.entry_pc[SPU_PC_HIST_ENTRIES - 1] == 0xFFFFFFFFu);
    HIST_CHECK(g.h.entry_count[SPU_PC_HIST_ENTRIES - 1] == 4);
    /* The most counted lines come first. */
    uint32_t best[2][2];
    HIST_CHECK(spu_pc_hist_top(&g.h, best, 2) == 3);
    HIST_CHECK(best[0][0] == 0x30u && best[0][1] == 3 && best[1][0] == 0x10u && best[1][1] == 2);
}

/* Seven instructions at LS 0x4000: lnop, lnop, il $r5,1, lnop, ai $r4,$r4,1,
 * lnop, brnz $r5,0x4020. The run stops at 0x4020. */
static const uint32_t program[7] = {0x00200000u, 0x00200000u, 0x40800085u, 0x00200000u,
                                    0x1C004204u, 0x00200000u, 0x21000105u};
static spu_context ctx;

static void run_program(void)
{
    HIST_CHECK(spu_interp_run_until(&ctx, 0x4000, 0x4020) == 0x4020);
}

int main(int argc, char** argv)
{
#ifdef _WIN32
    _set_error_mode(_OUT_TO_STDERR); _set_abort_behavior(0, _WRITE_ABORT_MSG | _CALL_REPORTFAULT);
#endif
    HIST_CHECK(argc == 2); const char* mode = argv[1];
    if (!strcmp(mode, "unit")) { unit(); puts("unit PASS"); return 0; }
    HIST_CHECK(!strcmp(mode, "off") || !strcmp(mode, "on"));
    spu_context_init(&ctx, 0);
    ctx.image_id = 77; ctx.pc = 0x4000; ctx.status = SPU_STATUS_RUNNING;
    for (unsigned i = 0; i < 7; i++) {
        const uint32_t w = program[i]; uint8_t* p = ctx.ls + 0x4000 + 4 * i;
        p[0] = (uint8_t)(w >> 24); p[1] = (uint8_t)(w >> 16); p[2] = (uint8_t)(w >> 8); p[3] = (uint8_t)w;
    }
    run_program(); run_program();
    HIST_CHECK(ctx.gpr[4]._u32[0] == 2);
    const spu_pc_hist* h = spu_interp_pc_hist_table();
    if (!strcmp(mode, "off")) HIST_CHECK(h == NULL);
    else {
        /* Line 0x4000 holds four instructions, line 0x4010 holds three. */
        HIST_CHECK(h && h->line[0x4000 >> 4] == 8 && h->line[0x4010 >> 4] == 6);
        HIST_CHECK(h->entry_pc[0] == 0x4000u && h->entry_count[0] == 2 && !h->entry_count[1]);
    }
    spu_interp_pc_hist_write("test");
    printf("%s PASS r4=%u\n", mode, ctx.gpr[4]._u32[0]);
    return 0;
}
