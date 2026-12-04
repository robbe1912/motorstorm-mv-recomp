#!/usr/bin/env python3
"""Verify SPU interpreter 2048-entry decode table, SPU_LS_PROBES=0,
spu_drain_call fast return, and O(1) s_flat_exact dispatch table."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import time

ROOT = Path(__file__).resolve().parents[1]
SPU_DIR = ROOT / 'vendor/ps3recomp/runtime/spu'
INC_DIR = ROOT / 'vendor/ps3recomp/include'


def compiler_cmd(src_files, out_exe, out_dir, extra_defs=None, extra_inc=None, extra_libs=None, strict=True):
    extra_defs = extra_defs or []
    extra_inc = extra_inc or []
    extra_libs = extra_libs or []
    incs = [str(x) for x in extra_inc] + [str(SPU_DIR), str(INC_DIR)]
    if os.name == 'nt':
        cc = os.environ.get('MV_CLANG') or os.environ.get('CC') or shutil.which('clang-cl')
        assert cc, 'clang-cl is required on Windows'
        cmd = [cc, '/nologo', '/TC', '/O2', '/UNDEBUG', '/W3', '/D_CRT_SECURE_NO_WARNINGS']
        for d in extra_defs:
            cmd.append('/D' + d)
        for inc in incs:
            cmd.append('/I' + inc)
        cmd += [str(s) for s in src_files]
        cmd += ['/Fo' + str(out_dir) + '/', '/Fe:' + str(out_exe)]
        return cmd
    cc = os.environ.get('CC') or shutil.which('cc') or shutil.which('clang') or shutil.which('gcc')
    assert cc, 'A C compiler is required'
    cmd = [cc, '-std=gnu17', '-O2', '-UNDEBUG']
    if strict:
        cmd += ['-Wall', '-Wextra', '-Werror']
    for d in extra_defs:
        cmd.append('-D' + d)
    for inc in incs:
        cmd.append('-I' + inc)
    cmd += [str(s) for s in src_files]
    cmd += list(extra_libs) + ['-o', str(out_exe)]
    return cmd


def run_build_and_exec(cmd, exe, work_dir, env=None, expect_pass=True, label=''):
    build = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    (work_dir / f'{label}_build.log').write_text(build.stdout + build.stderr, encoding='utf-8')
    if build.returncode != 0:
        raise AssertionError(f'{label} build failed:\n{build.stdout}\n{build.stderr}')
    run = subprocess.run([str(exe)], capture_output=True, text=True, env=env, timeout=20)
    (work_dir / f'{label}_run.log').write_text(run.stdout + run.stderr, encoding='utf-8')
    ok = (run.returncode == 0)
    if expect_pass and not ok:
        raise AssertionError(f'{label} failed (rc={run.returncode}):\n{run.stdout}\n{run.stderr}')
    return ok, (run.stdout + run.stderr).strip()


# ---------------------------------------------------------------------------
# Suite A: 2048-entry decode table (spu_interp.c + spu_interp_tables.inc)
# ---------------------------------------------------------------------------
SUITE_A_C = r'''
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "spu_interp.c"

/* Minimal external stubs required by spu_interp.c */
u128 spu_rdch(spu_context* ctx, uint32_t ch) { (void)ctx; (void)ch; u128 z = {{0}}; return z; }
void spu_wrch(spu_context* ctx, uint32_t ch, u128 v) { (void)ctx; (void)ch; (void)v; }
uint32_t spu_rchcnt(spu_context* ctx, uint32_t ch) { (void)ctx; (void)ch; return 0; }
void spu_spurs_taskset_syscall(spu_context* ctx) { (void)ctx; }
void spu_indirect_branch(spu_context* ctx) { (void)ctx; }
spu_lifted_fn spu_lifted_lookup(const spu_context* ctx, uint32_t lsa) { (void)ctx; (void)lsa; return NULL; }
void spu_halt(spu_context* ctx) { ctx->status = SPU_STATUS_STOPPED_BY_HALT; }
uint8_t* vm_base;
int g_spu_ls_watch_n;
SPU_THREAD_LOCAL void (*g_spu_trampoline_fn)(spu_context*);
volatile unsigned g_spu_iret_bails;
void spu_ls_watch_slow(uint32_t a, int w, const uint8_t* p, uint32_t pc, uint32_t lr) {
    (void)a; (void)w; (void)p; (void)pc; (void)lr;
}
void (*spu_take_interrupt(spu_context* c, void (*fn)(spu_context*)))(spu_context*) { (void)c; (void)fn; return NULL; }
int spu_walkin_lift(uint32_t p, int i, int r) { (void)p; (void)i; (void)r; return 0; }
int spu_pm_recoverable_bail(spu_context* c, uint32_t p, int s) { (void)c; (void)p; (void)s; return 0; }
void spu_pm_fill_note(spu_context* c, uint32_t l, const void* b, const char* s) { (void)c; (void)l; (void)b; (void)s; }
void spu_lockline_lock(void) {}
void spu_lockline_unlock(void) {}
void spu_coh_notify_write(uint32_t a) { (void)a; }

static void put_be32(spu_context* ctx, uint32_t addr, uint32_t insn) {
    uint32_t a = addr & SPU_LS_MASK;
    ctx->ls[a + 0] = (uint8_t)(insn >> 24);
    ctx->ls[a + 1] = (uint8_t)(insn >> 16);
    ctx->ls[a + 2] = (uint8_t)(insn >> 8);
    ctx->ls[a + 3] = (uint8_t)(insn);
}

static uint32_t enc_rrr(uint32_t op4, uint32_t rc, uint32_t rb, uint32_t ra, uint32_t rt) {
    return (op4 << 28) | ((rc & 0x7Fu) << 21) | ((rb & 0x7Fu) << 14) | ((ra & 0x7Fu) << 7) | (rt & 0x7Fu);
}
static uint32_t enc_ri18(uint32_t op7, uint32_t i18, uint32_t rt) {
    return (op7 << 25) | ((i18 & 0x3FFFFu) << 7) | (rt & 0x7Fu);
}
static uint32_t enc_ri16(uint32_t op9, uint32_t i16, uint32_t rt) {
    return (op9 << 23) | ((i16 & 0xFFFFu) << 7) | (rt & 0x7Fu);
}
static uint32_t enc_ri10(uint32_t op8, uint32_t i10, uint32_t ra, uint32_t rt) {
    return (op8 << 24) | ((i10 & 0x3FFu) << 14) | ((ra & 0x7Fu) << 7) | (rt & 0x7Fu);
}
static uint32_t enc_ri8(uint32_t op10, uint32_t i8, uint32_t ra, uint32_t rt) {
    return (op10 << 22) | ((i8 & 0xFFu) << 14) | ((ra & 0x7Fu) << 7) | (rt & 0x7Fu);
}
static uint32_t enc_rr(uint32_t op11, uint32_t rb, uint32_t ra, uint32_t rt) {
    return (op11 << 21) | ((rb & 0x7Fu) << 14) | ((ra & 0x7Fu) << 7) | (rt & 0x7Fu);
}

#define CHECK(expr) do { if (!(expr)) { fprintf(stderr, "FAIL Suite A: %s (line %d)\n", #expr, __LINE__); exit(1); } } while (0)

int main(void) {
    /* 1. Verify every one of the 2048 table entries is well-formed and
     *    matches spu_decode1(top11 << 21 | field_pattern). */
    unsigned form_seen[16] = {0};
    for (uint32_t top = 0; top < 2048u; ++top) {
        const spu_decode_ent e = spu_decode_tab[top];
        CHECK(e.op < SPU_OP_COUNT);
        CHECK(e.form <= SPU_F_I7U);
        form_seen[e.form]++;
        uint32_t insn = (top << 21) | 0x0015A5A5u;
        spu_ins d;
        spu_decode1(insn, 0x1000u, &d);
        CHECK(d.op == (spu_op)e.op);
        CHECK(d.rt == (uint8_t)(insn & 0x7Fu));
        CHECK(d.ra == (uint8_t)((insn >> 7) & 0x7Fu));
        CHECK(d.rb == (uint8_t)((insn >> 14) & 0x7Fu));
        CHECK(d.rc == (uint8_t)((insn >> 21) & 0x7Fu));
    }
    for (unsigned f = 0; f <= (unsigned)SPU_F_I7U; ++f)
        CHECK(form_seen[f] > 0);

    /* 2. Decode assertions covering every one of the 15 spu_decode_form kinds. */
    {
        spu_ins d;
        /* SPU_F_NONE (RRR: selb op4=0x8, RR: a op11=0x0C0, lnop op11=0x001) */
        spu_decode1(enc_rrr(0x8, 12, 11, 10, 9), 0x1000u, &d);
        CHECK(d.op == SPU_selb && d.rc == 12 && d.rb == 11 && d.ra == 10 && d.rt == 9);
        spu_decode1(enc_rr(0x0C0, 7, 6, 5), 0x1000u, &d);
        CHECK(d.op == SPU_a && d.rb == 7 && d.ra == 6 && d.rt == 5);
        spu_decode1(enc_rr(0x001, 0, 0, 0), 0x1000u, &d);
        CHECK(d.op == SPU_lnop);

        /* SPU_F_I18 (ila op7=0x21): unsigned 18-bit */
        spu_decode1(enc_ri18(0x21, 0x3ABCDu, 4), 0x1000u, &d);
        CHECK(d.op == SPU_ila && d.imm == 0x3ABCD && d.rt == 4);

        /* SPU_F_I18LO: verify every SPU_F_I18LO entry decodes low 16 bits unsigned */
        for (uint32_t top = 0; top < 2048u; ++top) {
            if (spu_decode_tab[top].form == SPU_F_I18LO) {
                uint32_t w = (top << 21) | (0x25555u << 7) | 3u;
                spu_ins dlo;
                spu_decode1(w, 0x1000u, &dlo);
                CHECK(dlo.imm == (int32_t)((w >> 7) & 0xFFFFu));
            }
        }

        /* SPU_F_LQA (lqa op9=0x061): (i16 << 2) & 0x3FFF0 */
        spu_decode1(enc_ri16(0x061, 0x0104u, 8), 0x1000u, &d);
        CHECK(d.op == SPU_lqa && d.tgt == 0x410u && d.rt == 8);
        spu_decode1(enc_ri16(0x061, 0xFFFFu, 8), 0x1000u, &d);
        CHECK(d.op == SPU_lqa && d.tgt == 0x3FFF0u);

        /* SPU_F_LQR (lqr op9=0x067): (sext16*4 + pc) & 0x3FFF0 */
        spu_decode1(enc_ri16(0x067, 0xFFFCu, 8), 0x1000u, &d);
        CHECK(d.op == SPU_lqr && d.tgt == 0x0FF0u);

        /* SPU_F_BREL (br op9=0x064): (sext16*4 + pc) & 0x3FFFF */
        spu_decode1(enc_ri16(0x064, 0x0002u, 0), 0x1000u, &d);
        CHECK(d.op == SPU_br && d.tgt == 0x1008u);
        spu_decode1(enc_ri16(0x064, 0xFFFEu, 0), 0x1000u, &d);
        CHECK(d.op == SPU_br && d.tgt == 0x0FF8u);

        /* SPU_F_BABS (bra op9=0x060): (sext16*4) & 0x3FFFF */
        spu_decode1(enc_ri16(0x060, 0x0080u, 0), 0x1000u, &d);
        CHECK(d.op == SPU_bra && d.tgt == 0x200u);

        /* SPU_F_I16S (il op9=0x081): sext16 */
        spu_decode1(enc_ri16(0x081, 0xFFFEu, 3), 0x1000u, &d);
        CHECK(d.op == SPU_il && d.imm == -2 && d.rt == 3);

        /* SPU_F_I16U (ilhu op9=0x082, iohl op9=0x0C1): unsigned 16-bit */
        spu_decode1(enc_ri16(0x082, 0xBEEFu, 3), 0x1000u, &d);
        CHECK(d.op == SPU_ilhu && d.imm == 0xBEEF);
        spu_decode1(enc_ri16(0x0C1, 0xDEADu, 3), 0x1000u, &d);
        CHECK(d.op == SPU_iohl && d.imm == 0xDEAD);

        /* SPU_F_I10 (ai op8=0x1C): sext10 */
        spu_decode1(enc_ri10(0x1C, 0x3FFu, 2, 1), 0x1000u, &d);
        CHECK(d.op == SPU_ai && d.imm == -1 && d.ra == 2 && d.rt == 1);

        /* SPU_F_I10Q (lqd op8=0x34, stqd op8=0x24): sext10 << 4 */
        spu_decode1(enc_ri10(0x34, 0x002u, 1, 5), 0x1000u, &d);
        CHECK(d.op == SPU_lqd && d.imm == 32);
        spu_decode1(enc_ri10(0x24, 0x3FFu, 1, 5), 0x1000u, &d);
        CHECK(d.op == SPU_stqd && d.imm == -16);

        /* SPU_F_I8 (cflts op10=0x1D8): unsigned 8-bit */
        spu_decode1(enc_ri8(0x1D8, 0xADu, 4, 5), 0x1000u, &d);
        CHECK(d.op == SPU_cflts && d.imm == 0xAD);

        /* SPU_F_STOP (stop op11=0x000): low 14 bits */
        spu_decode1(0x00001234u, 0x1000u, &d);
        CHECK(d.op == SPU_stop && d.imm == 0x1234);

        /* SPU_F_I7S (rotmi op11=0x079): signed 7-bit (-1 = 0x7F) */
        spu_decode1(enc_rr(0x079, 0x7Fu, 2, 3), 0x1000u, &d);
        CHECK(d.op == SPU_rotmi && d.imm == -1 && d.ra == 2 && d.rt == 3);

        /* SPU_F_I7U (cwd op11=0x1F6): unsigned 7-bit (0x7F = 127) */
        spu_decode1(enc_rr(0x1F6, 0x7Fu, 2, 3), 0x1000u, &d);
        CHECK(d.op == SPU_cwd && d.imm == 127 && d.ra == 2 && d.rt == 3);
    }

    /* 3. Execute a real SPU program exercising immediate, load/store, rotate,
     *    arithmetic, branch, and stop decode classes through spu_interp_run_until. */
    spu_context* ctx = (spu_context*)calloc(1, sizeof(*ctx));
    CHECK(ctx != NULL);
    spu_context_init(ctx, 0);
    ctx->status = SPU_STATUS_RUNNING;
    ctx->pc = 0x100;

    /* 0x100: ilhu r2, 0x1234 (SPU_F_I16U) */
    put_be32(ctx, 0x100, enc_ri16(0x082, 0x1234u, 2));
    /* 0x104: iohl r2, 0x5678 (SPU_F_I16U) -> r2 = 0x12345678 */
    put_be32(ctx, 0x104, enc_ri16(0x0C1, 0x5678u, 2));
    /* 0x108: ai r3, r2, -8 (SPU_F_I10) -> r3 = 0x12345670 */
    put_be32(ctx, 0x108, enc_ri10(0x1C, 0x3F8u, 2, 3));
    /* 0x10C: rotmi r4, r3, -4 (SPU_F_I7S: signed -4 -> logical right shift 4) -> 0x01234567 */
    put_be32(ctx, 0x10C, enc_rr(0x079, 0x7Cu, 3, 4));
    /* 0x110: shli r5, r4, 4 (SPU_F_I7S) -> 0x12345670 */
    put_be32(ctx, 0x110, enc_rr(0x07B, 0x04u, 4, 5));
    /* 0x114: ila r1, 0x400 (SPU_F_I18) */
    put_be32(ctx, 0x114, enc_ri18(0x21, 0x400u, 1));
    /* 0x118: stqd r5, 16(r1) (SPU_F_I10Q) -> LS[0x410] = r5 */
    put_be32(ctx, 0x118, enc_ri10(0x24, 0x001u, 1, 5));
    /* 0x11C: lqa r6, 0x410 (SPU_F_LQA: 0x410 >> 2 = 0x104) */
    put_be32(ctx, 0x11C, enc_ri16(0x061, 0x0104u, 6));
    /* 0x120: br +8 -> 0x128 (SPU_F_BREL) */
    put_be32(ctx, 0x120, enc_ri16(0x064, 0x0002u, 0));
    /* 0x124: il r6, -1 (must be skipped by br) */
    put_be32(ctx, 0x124, enc_ri16(0x081, 0xFFFFu, 6));
    /* 0x128: a r7, r6, r4 (SPU_F_NONE) -> 0x12345670 + 0x01234567 = 0x13579BD7 */
    put_be32(ctx, 0x128, enc_rr(0x0C0, 4, 6, 7));
    /* 0x12C: stop 0x2222 (SPU_F_STOP) */
    put_be32(ctx, 0x12C, 0x00002222u);

    uint32_t stop = spu_interp_run_until(ctx, 0x100u, 0xFFFFFFFFu);
    CHECK(stop == 0x2222u && ctx->stop_code == 0x2222u && ctx->status == SPU_STATUS_STOPPED_BY_STOP);
    CHECK(ctx->gpr[2]._u32[0] == 0x12345678u);
    CHECK(ctx->gpr[3]._u32[0] == 0x12345670u);
    CHECK(ctx->gpr[4]._u32[0] == 0x01234567u);
    CHECK(ctx->gpr[5]._u32[0] == 0x12345670u);
    CHECK(ctx->gpr[6]._u32[0] == 0x12345670u);
    CHECK(ctx->gpr[7]._u32[0] == 0x13579BD7u);

    free(ctx);
    printf("PASS Suite A: 2048-entry decode table and 15 forms verified\n");
    return 0;
}
'''


# ---------------------------------------------------------------------------
# Suite B: SPU_LS_PROBES=0 vs default SPU_LS_PROBES=1
# ---------------------------------------------------------------------------
SUITE_B_C = r'''
#include "spu_context.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int watch_read_calls = 0;
static int watch_write_calls = 0;
static int lock_calls = 0;
static int unlock_calls = 0;
static int coh_calls = 0;
uint8_t* vm_base = NULL;
int g_spu_ls_watch_n = 1;
void spu_ls_watch_slow(uint32_t a, int w, const uint8_t* p, uint32_t pc, uint32_t lr) {
    (void)a; (void)p; (void)pc; (void)lr;
    if (w) watch_write_calls++; else watch_read_calls++;
}
void spu_pm_fill_note(spu_context* c, uint32_t l, const void* b, const char* s) {
    (void)c; (void)l; (void)b; (void)s;
}
void spu_lockline_lock(void) { lock_calls++; }
void spu_lockline_unlock(void) { unlock_calls++; }
void spu_coh_notify_write(uint32_t a) { (void)a; coh_calls++; }

#define CHECK(expr) do { if (!(expr)) { fprintf(stderr, "FAIL Suite B (SPU_LS_PROBES=%d): %s (line %d)\n", SPU_LS_PROBES, #expr, __LINE__); exit(1); } } while (0)

int main(void) {
    spu_context* ctx = (spu_context*)calloc(1, sizeof(*ctx));
    CHECK(ctx != NULL);
    spu_context_init(ctx, 0);

    /* Arm watch gate bit to observe whether read/write probes execute. */
    g_spu_ls_gate = SPU_LS_GATE_WATCH;
    g_spu_ls_watch_n = 1;

    u128 v;
    v._u32[0] = 0x11223344u;
    v._u32[1] = 0x55667788u;
    v._u32[2] = 0x99AABBCCu;
    v._u32[3] = 0xDDEEFF00u;

    /* Unaligned write at 0x2004 wraps/aligns to 0x2000. */
    spu_ls_write128(ctx, 0x2004u, v);
    u128 r = spu_ls_read128(ctx, 0x2008u);
    CHECK(memcmp(&r, &v, sizeof(v)) == 0);

#if EXPECT_PROBES_OFF
    CHECK(SPU_LS_PROBES == 0);
    CHECK(watch_write_calls == 0);
    CHECK(watch_read_calls == 0);
#else
    CHECK(SPU_LS_PROBES == 1);
    CHECK(watch_write_calls == 1);
    CHECK(watch_read_calls == 1);
#endif

    /* M42 PM commit bridge at policy_mode=1, image_id=200, lsa=0x12F0 MUST
     * remain active regardless of SPU_LS_PROBES. */
    uint8_t* fake_vm = (uint8_t*)calloc(1, 0x20000u);
    CHECK(fake_vm != NULL);
    vm_base = fake_vm;
    uint32_t qea = 0x10100u;
    ctx->ls[0x13F0] = (uint8_t)(qea >> 24);
    ctx->ls[0x13F1] = (uint8_t)(qea >> 16);
    ctx->ls[0x13F2] = (uint8_t)(qea >> 8);
    ctx->ls[0x13F3] = (uint8_t)(qea);
    /* pushed = 2 at +0x10 (BE u16), popped = 0 at +0x12 (BE u16) */
    fake_vm[qea + 0x10] = 0x00;
    fake_vm[qea + 0x11] = 0x02;
    fake_vm[qea + 0x12] = 0x00;
    fake_vm[qea + 0x13] = 0x00;
    ctx->policy_mode = 1;
    ctx->image_id = 200;
    u128 pmv;
    memset(&pmv, 0, sizeof(pmv));
    pmv._u32[3] = 0x00000001u;
    spu_ls_write128(ctx, 0x12F0u, pmv);
    CHECK(lock_calls == 1 && unlock_calls == 1 && coh_calls >= 1);
    uint16_t popped = (uint16_t)(((uint16_t)fake_vm[qea + 0x12] << 8) | fake_vm[qea + 0x13]);
    CHECK(popped == 1u);

    free(fake_vm);
    free(ctx);
    printf("PASS Suite B (SPU_LS_PROBES=%d)\n", SPU_LS_PROBES);
    return 0;
}
'''


# ---------------------------------------------------------------------------
# Suite C: spu_drain_call fast return (spu_drain.c)
# ---------------------------------------------------------------------------
SUITE_C_C = r'''
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "spu_context.h"
#include "spu_interp.h"

/* Instrument spu_sf_simd_enter/leave and spu_pm_svc_drain_done before including spu_drain.c */
static int simd_enter_calls = 0;
static int simd_leave_calls = 0;
static int pm_svc_done_calls = 0;
static uint32_t pm_svc_done_ret_pc = 0;
static int indirect_calls = 0;
static int target_calls = 0;
static int interp_calls = 0;

int g_spu_ls_watch_n = 0;
int g_spu_pm_svc_on = 0;
uint8_t* vm_base = NULL;
void spu_lockline_lock(void) {}
void spu_lockline_unlock(void) {}
void spu_coh_notify_write(uint32_t a) { (void)a; }
void spu_ls_watch_slow(uint32_t a, int w, const uint8_t* p, uint32_t pc, uint32_t lr) {
    (void)a; (void)w; (void)p; (void)pc; (void)lr;
}
void spu_pm_fill_note(spu_context* c, uint32_t l, const void* b, const char* s) {
    (void)c; (void)l; (void)b; (void)s;
}
uint64_t spu_sf_simd_enter(void) { simd_enter_calls++; return 0x12345678ull; }
void spu_sf_simd_leave(uint64_t saved) { (void)saved; simd_leave_calls++; }
void spu_pm_svc_drain_done(spu_context* ctx, uint32_t ret_pc) {
    (void)ctx;
    pm_svc_done_calls++;
    pm_svc_done_ret_pc = ret_pc;
}
void spu_halt(spu_context* ctx) { ctx->status = SPU_STATUS_STOPPED_BY_HALT; }
void spu_indirect_branch(spu_context* ctx);
typedef void (*spu_drain_stub_fn)(spu_context*);
spu_drain_stub_fn spu_lookup(uint32_t addr, int image_id) { (void)addr; (void)image_id; return NULL; }
spu_lifted_fn spu_lifted_lookup(const spu_context* ctx, uint32_t lsa) { (void)ctx; (void)lsa; return NULL; }
uint32_t spu_interp_run_until(spu_context* ctx, uint32_t start_lsa, uint32_t stop_lsa) {
    (void)start_lsa;
    interp_calls++;
    ctx->pc = stop_lsa & SPU_LS_MASK;
    return 0xFFFFFFFFu;
}
int g_spu_job_dump = 0;
void spu_job_dump_probe(const spu_context* ctx, uint32_t pc) { (void)ctx; (void)pc; }
int spu_native_owned_enabled(void) { return 0; }
int spu_native_owned_image(void) { return 0; }
int spu_native_owned_observed(void) { return 0; }
int spu_pm_svc_can_run(const spu_context* ctx, uint32_t pc) { (void)ctx; (void)pc; return 0; }
void spu_restart_dispatch(spu_context* ctx) { (void)ctx; }
void spu_check_stack_reset(spu_context* ctx, void (*fn)(spu_context*)) { (void)ctx; (void)fn; }
void yz_lockstep_tick(spu_context* ctx) { (void)ctx; }

#include "spu_drain.c"

void spu_indirect_branch(spu_context* ctx) {
    indirect_calls++;
    ctx->pc = 0x204;
    g_spu_trampoline_fn = NULL;
}
static void fake_trampoline_target(spu_context* ctx) {
    target_calls++;
    ctx->pc = 0x204;
    g_spu_trampoline_fn = NULL;
}

#define CHECK(expr) do { if (!(expr)) { fprintf(stderr, "FAIL Suite C: %s (line %d)\n", #expr, __LINE__); exit(1); } } while (0)

int main(void) {
    spu_context* ctx = (spu_context*)calloc(1, sizeof(*ctx));
    CHECK(ctx != NULL);
    spu_context_init(ctx, 0);
    ctx->status = SPU_STATUS_RUNNING;

    /* 1. Fast-return hit: pc == return_pc (masked), host_depth < dlim>>1, trampoline NULL */
    ctx->pc = 0x40204u; /* wraps to 0x204 under SPU_LS_MASK */
    ctx->drain_ret_pc = 0x204u;
    ctx->host_depth = 0;
    g_spu_trampoline_fn = NULL;
    g_spu_pm_svc_on = 1;
    spu_drain_call(ctx, 0x204u);
    CHECK(simd_enter_calls == 0 && simd_leave_calls == 0);
    CHECK(ctx->drain_ret_pc == 0);
    CHECK(g_spu_trampoline_fn == NULL);
    CHECK(pm_svc_done_calls == 1 && pm_svc_done_ret_pc == 0x204u);

    /* 2. Fast-return hit with g_spu_trampoline_fn == spu_indirect_branch */
    ctx->pc = 0x204u;
    ctx->drain_ret_pc = 0x204u;
    g_spu_trampoline_fn = spu_indirect_branch;
    g_spu_pm_svc_on = 0;
    spu_drain_call(ctx, 0x204u);
    CHECK(simd_enter_calls == 0 && simd_leave_calls == 0);
    CHECK(ctx->drain_ret_pc == 0);
    CHECK(g_spu_trampoline_fn == NULL);
    CHECK(pm_svc_done_calls == 1);

    /* 3. Bypass when explicit non-indirect trampoline target is queued */
    ctx->pc = 0x204u;
    ctx->drain_ret_pc = 0x204u;
    g_spu_trampoline_fn = fake_trampoline_target;
    spu_drain_call(ctx, 0x204u);
    CHECK(target_calls == 1);
    CHECK(simd_enter_calls == 1 && simd_leave_calls == 1);
    CHECK(ctx->drain_ret_pc == 0);

    /* 4. Bypass when pc != return_pc */
    ctx->pc = 0x300u;
    ctx->drain_ret_pc = 0x204u;
    g_spu_trampoline_fn = spu_indirect_branch;
    spu_drain_call(ctx, 0x204u);
    CHECK(indirect_calls == 1);
    CHECK(simd_enter_calls == 2 && simd_leave_calls == 2);
    CHECK(ctx->drain_ret_pc == 0);

    /* 5. Bypass when host_depth >= (dlim >> 1) */
    uint32_t dlim = spu_depth_limit();
    ctx->pc = 0x204u;
    ctx->drain_ret_pc = 0x204u;
    ctx->host_depth = (int)(dlim >> 1);
    g_spu_trampoline_fn = NULL;
    spu_drain_call(ctx, 0x204u);
    CHECK(simd_enter_calls == 3 && simd_leave_calls == 3);
    CHECK(ctx->drain_ret_pc == 0);

    free(ctx);
    printf("PASS Suite C: spu_drain_call fast return and bypasses verified\n");
    return 0;
}
'''


# ---------------------------------------------------------------------------
# Suite D: O(1) flat dispatch table s_flat_exact (spu_channels.c)
# ---------------------------------------------------------------------------
SUITE_D_TAIL_C = r'''
static volatile int s_fn_tag = 0;
static void fn_a(spu_context* c) { (void)c; s_fn_tag = 1; }
static void fn_b(spu_context* c) { (void)c; s_fn_tag = 2; }
static void fn_wild_before(spu_context* c) { (void)c; s_fn_tag = 3; }
static void fn_img_after_wild(spu_context* c) { (void)c; s_fn_tag = 4; }
static void fn_img_before_wild(spu_context* c) { (void)c; s_fn_tag = 5; }
static void fn_wild_after(spu_context* c) { (void)c; s_fn_tag = 6; }
static void fn_high_flat(spu_context* c) { (void)c; s_fn_tag = 7; }
static void fn_high_oob(spu_context* c) { (void)c; s_fn_tag = 8; }
static void fn_rc_owner(spu_context* c) { (void)c; s_fn_tag = 9; }
static void fn_pm(spu_context* c) { (void)c; s_fn_tag = 10; }

#define CHECK(expr) do { if (!(expr)) { fprintf(stderr, "FAIL Suite D: %s (line %d)\n", #expr, __LINE__); exit(1); } } while (0)

int main(void) {
    /* 1. First-registered-wins on image 213 at 0x400 */
    spu_begin_image(213);
    spu_register_function(0x400, fn_a);
    spu_register_function(0x400, fn_b);
    CHECK(spu_lookup(0x400, 213) == fn_a);
    if (spu_dispatch_cache_mode() == 1)
        CHECK(spu_flat_get(213, 0x400) == fn_a);

    /* 2. Image-0 wildcard registered BEFORE image 213 at 0x800 must still win */
    spu_begin_image(0);
    spu_register_function(0x800, fn_wild_before);
    spu_begin_image(213);
    spu_register_function(0x800, fn_img_after_wild);
    CHECK(spu_flat_get(213, 0x800) == NULL);
    CHECK(spu_lookup(0x800, 213) == fn_wild_before);

    /* 3. Image-0 wildcard registered AFTER image 213 at 0x900:
     *    image 213 keeps fn_img_before_wild; unregistered image 214 falls back to fn_wild_after */
    spu_begin_image(213);
    spu_register_function(0x900, fn_img_before_wild);
    spu_begin_image(0);
    spu_register_function(0x900, fn_wild_after);
    CHECK(spu_lookup(0x900, 213) == fn_img_before_wild);
    CHECK(spu_lookup(0x900, 214) == fn_wild_after);

    /* 4. Image 300 (>=256, <SPU_FLAT_MAX_IMG=512) hits flat; image 600 falls back to hash */
    spu_begin_image(300);
    spu_register_function(0x1000, fn_high_flat);
    CHECK(spu_flat_get(300, 0x1000) == fn_high_flat);
    CHECK(spu_lookup(0x1000, 300) == fn_high_flat);

    spu_begin_image(600);
    spu_register_function(0x1000, fn_high_oob);
    CHECK(spu_flat_get(600, 0x1000) == NULL);
    CHECK(spu_lookup(0x1000, 600) == fn_high_oob);

    /* 5. Unaligned and OOB addresses never fault and fall back cleanly */
    CHECK(spu_flat_get(213, 0x402) == NULL);
    CHECK(spu_flat_get(213, SPU_LS_SIZE) == NULL);
    CHECK(spu_flat_get(213, 0xFFFFFFFCu) == NULL);
    CHECK(spu_lookup(0x402, 213) == NULL);
    CHECK(spu_lookup(SPU_LS_SIZE, 213) == NULL);

    /* 6. spu_lifted_lookup: resident_code ownership + rel != 0 + no primary leak */
    spu_context* ctx = (spu_context*)calloc(1, sizeof(*ctx));
    CHECK(ctx != NULL);
    ctx->image_id = 213;
    spu_begin_image(213);
    spu_register_function(0x5080, fn_a);
    spu_register_function(0x5084, fn_a);
    spu_begin_image(220);
    spu_register_function(0x80, fn_rc_owner);

    CHECK(spu_lifted_lookup(ctx, 0x400) == fn_a);
    CHECK(spu_lifted_lookup(ctx, 0x800) == fn_wild_before);
    CHECK(spu_lifted_lookup(ctx, 0x900) == fn_img_before_wild);

    ctx->resident_code[0].image_id = 220;
    ctx->resident_code[0].lsa = 0x5000;
    ctx->resident_code[0].size = 0x100;
    ctx->resident_code[0].rel = 0x5000;
    CHECK(spu_lifted_lookup(ctx, 0x5080) == fn_rc_owner);
    CHECK(spu_lifted_lookup(ctx, 0x5084) == NULL); /* must NOT leak primary fn_a */

    /* 7. policy_mode + img_ls_base retry */
    spu_begin_image(200);
    spu_register_function(0x2C, fn_pm);
    spu_context* pm = (spu_context*)calloc(1, sizeof(*pm));
    CHECK(pm != NULL);
    pm->image_id = 200;
    pm->policy_mode = 1;
    pm->img_ls_base = 0xA00;
    CHECK(spu_lifted_lookup(pm, 0xA2C) == fn_pm);
    CHECK(spu_lifted_lookup(pm, 0x2C) == fn_pm);

    /* 8. Shadow mode must record zero disagreements */
    CHECK(s_flat_shadow_bad == 0);

    free(ctx);
    free(pm);
    printf("PASS Suite D (mode=%d, shadow_bad=%llu)\n",
           spu_dispatch_cache_mode(), s_flat_shadow_bad);
    return 0;
}
'''


def check_cmake_ls_probes_contract():
    cmake_text = (ROOT / 'CMakeLists.txt').read_text(encoding='utf-8')
    required_snippets = [
        'not PORT_ENABLE_JOB_CAPTURE',
        'NOT PS3RECOMP_EXECUTION_OBSERVATION',
        'NOT PS3RECOMP_ATOMIC_OBSERVATION',
        'NOT PS3RECOMP_SPURS_SCHEDULER_OBSERVATION',
        'SPU_LS_PROBES=0',
        'spu_recomp.c',
    ]
    for snippet in required_snippets:
        assert snippet.lower() in cmake_text.lower(), f'Missing CMakeLists.txt contract snippet: {snippet}'
    print('PASS CMakeLists.txt SPU_LS_PROBES=0 contract')


def stage_spu_dir(dest: Path, patches: dict):
    dest.mkdir(parents=True, exist_ok=True)
    for name in (
        'spu_interp.c', 'spu_interp.h', 'spu_interp_tables.inc',
        'spu_context.h', 'spu_helpers.h', 'spu_float.h',
        'spu_float_simd.h', 'spu_float_simd.c',
        'spu_native_owned.h', 'spu_native_leaf.h',
        'spu_drain.c', 'spu_channels.c',
    ):
        src = SPU_DIR / name
        if not src.exists():
            continue
        text = src.read_text(encoding='utf-8')
        if name in patches:
            old, new = patches[name]
            assert old in text, f'Mutant anchor not found in {name}: {old!r}'
            text = text.replace(old, new, 1)
        (dest / name).write_text(text, encoding='utf-8')


def run_suite_a(work: Path, src_dir: Path, expect_pass=True, label='suite_a'):
    from native_owned_fixture import write_owned_config
    d = work / label
    d.mkdir(parents=True, exist_ok=True)
    cfg, _ = write_owned_config(SPU_DIR, d)
    harness = d / 'suite_a.c'
    harness.write_text(SUITE_A_C, encoding='utf-8')
    exe = d / ('suite_a.exe' if os.name == 'nt' else 'suite_a')
    cmd = compiler_cmd(
        [harness, SPU_DIR / 'spu_float_simd.c'],
        exe, d, extra_inc=[src_dir],
        extra_libs=[] if os.name == 'nt' else ['-pthread', '-lm'],
        strict=False,
    )
    if cfg:
        cmd[1:1] = [str(cfg)]
    return run_build_and_exec(cmd, exe, d, expect_pass=expect_pass, label=label)


def run_suite_b(work: Path, src_dir: Path, probes_off: bool, expect_pass=True, label='suite_b'):
    d = work / label
    d.mkdir(parents=True, exist_ok=True)
    harness = d / 'suite_b.c'
    harness.write_text(SUITE_B_C, encoding='utf-8')
    exe = d / ('suite_b.exe' if os.name == 'nt' else 'suite_b')
    defs = ['SPU_LS_PROBES=0', 'EXPECT_PROBES_OFF=1'] if probes_off else ['EXPECT_PROBES_OFF=0']
    cmd = compiler_cmd([harness], exe, d, extra_defs=defs, extra_inc=[src_dir])
    return run_build_and_exec(cmd, exe, d, expect_pass=expect_pass, label=label)


def run_suite_c(work: Path, src_dir: Path, expect_pass=True, label='suite_c'):
    d = work / label
    d.mkdir(parents=True, exist_ok=True)
    harness = d / 'suite_c.c'
    harness.write_text(SUITE_C_C, encoding='utf-8')
    exe = d / ('suite_c.exe' if os.name == 'nt' else 'suite_c')
    cmd = compiler_cmd(
        [harness], exe, d, extra_inc=[src_dir],
        extra_libs=[] if os.name == 'nt' else ['-pthread'],
        strict=False,
    )
    env = {k: v for k, v in os.environ.items() if not k.startswith('SPU_')}
    return run_build_and_exec(cmd, exe, d, env=env, expect_pass=expect_pass, label=label)


def run_suite_d(work: Path, src_dir: Path, mode_env=None, expect_pass=True, label='suite_d'):
    d = work / label
    d.mkdir(parents=True, exist_ok=True)
    ch_text = (src_dir / 'spu_channels.c').read_text(encoding='utf-8')
    registry = ch_text[
        ch_text.index('typedef void (*spu_fn)(spu_context*);'):
        ch_text.index('/* ---- Swappable code overlays')
    ]
    harness = d / 'suite_d.c'
    harness.write_text(
        '#include "spu_context.h"\n#include "spu_interp.h"\n'
        '#include <stdint.h>\n#include <stdio.h>\n#include <stdlib.h>\n'
        + registry + SUITE_D_TAIL_C,
        encoding='utf-8',
    )
    exe = d / ('suite_d.exe' if os.name == 'nt' else 'suite_d')
    cmd = compiler_cmd([harness], exe, d, extra_inc=[src_dir])
    env = {k: v for k, v in os.environ.items() if k != 'SPU_DISPATCH_CACHE'}
    if mode_env is not None:
        env['SPU_DISPATCH_CACHE'] = mode_env
    return run_build_and_exec(cmd, exe, d, env=env, expect_pass=expect_pass, label=label)


def main():
    if os.name == 'nt':
        from project import build_environment
        os.environ.update(build_environment())
    ap = argparse.ArgumentParser()
    ap.add_argument('--no-mutants', action='store_true')
    args = ap.parse_args()

    work = ROOT / 'temp/checks' / f'spu-interp-dispatch-{time.time_ns()}'
    work.mkdir(parents=True)

    # Production checks
    check_cmake_ls_probes_contract()
    _, out_a = run_suite_a(work, SPU_DIR, expect_pass=True, label='prod_a')
    print(out_a)
    _, out_b0 = run_suite_b(work, SPU_DIR, probes_off=True, expect_pass=True, label='prod_b_off')
    print(out_b0)
    _, out_b1 = run_suite_b(work, SPU_DIR, probes_off=False, expect_pass=True, label='prod_b_on')
    print(out_b1)
    _, out_c = run_suite_c(work, SPU_DIR, expect_pass=True, label='prod_c')
    print(out_c)
    for mode_label, mode_val in (('default', None), ('off', '0'), ('shadow', 'shadow')):
        _, out_d = run_suite_d(work, SPU_DIR, mode_env=mode_val, expect_pass=True, label=f'prod_d_{mode_label}')
        print(out_d)

    mutants_killed = 0
    if not args.no_mutants:
        mutants = [
            ('A1-decode-wrong-shift', 'a', {'spu_interp.c': (
                'const spu_decode_ent e = spu_decode_tab[insn >> 21];',
                'const spu_decode_ent e = spu_decode_tab[(insn >> 21) ^ 1u];',
            )}),
            ('A2-decode-unsigned-i7', 'a', {'spu_interp.c': (
                'case SPU_F_I7S:   d->imm = sx(d->rb, 7); break;',
                'case SPU_F_I7S:   d->imm = d->rb; break;',
            )}),
            ('A3-decode-lqa-unshifted', 'a', {'spu_interp.c': (
                'd->tgt = ((((insn >> 7) & 0xFFFF) << 2)) & 0x3FFF0; break;',
                'd->tgt = (((insn >> 7) & 0xFFFF)) & 0x3FFF0; break;',
            )}),
            ('B1-ls-probes-default-zero', 'b_on', {'spu_context.h': (
                '#define SPU_LS_PROBES 1',
                '#define SPU_LS_PROBES 0',
            )}),
            ('B2-ls-probes-ignore-zero', 'b_off', {'spu_context.h': (
                '#ifndef SPU_LS_PROBES\n#define SPU_LS_PROBES 1\n#endif',
                '#undef SPU_LS_PROBES\n#define SPU_LS_PROBES 1',
            )}),
            ('C1-drain-fastret-drops-drain-ret-pc', 'c', {'spu_drain.c': (
                '        g_spu_trampoline_fn = 0;\n        ctx->drain_ret_pc = 0;',
                '        g_spu_trampoline_fn = 0;',
            )}),
            ('C2-drain-fastret-drops-pm-svc', 'c', {'spu_drain.c': (
                '        if (__builtin_expect(g_spu_pm_svc_on != 0, 0))\n            spu_pm_svc_drain_done(ctx, return_pc);',
                '        (void)return_pc;',
            )}),
            ('C3-drain-fastret-ignores-trampoline', 'c', {'spu_drain.c': (
                '(!g_spu_trampoline_fn || g_spu_trampoline_fn == spu_indirect_branch)',
                '1',
            )}),
            ('D1-flat-last-wins', 'd', {'spu_channels.c': (
                '                spu_fn empty = NULL;\n                __atomic_compare_exchange_n(&tab[slot], &empty, fn, 0,\n                                            __ATOMIC_RELEASE, __ATOMIC_RELAXED);',
                '                __atomic_store_n(&tab[slot], fn, __ATOMIC_RELEASE);',
            )}),
            ('D2-flat-ignores-img0-order', 'd', {'spu_channels.c': (
                '!(s_flat_blocked[slot >> 6] & bit)) {',
                '1) {',
            )}),
            ('D3-flat-leaks-past-resident', 'd', {'spu_channels.c': (
                '                return (spu_lifted_fn)spu_lookup_hash(target, img);',
                '                break;',
            )}),
        ]
        for mname, kind, patches in mutants:
            mdir = work / f'mut_{mname}'
            sdir = mdir / 'spu'
            stage_spu_dir(sdir, patches)
            if kind == 'a':
                ok, msg = run_suite_a(mdir, sdir, expect_pass=False, label=mname)
            elif kind == 'b_on':
                ok, msg = run_suite_b(mdir, sdir, probes_off=False, expect_pass=False, label=mname)
            elif kind == 'b_off':
                ok, msg = run_suite_b(mdir, sdir, probes_off=True, expect_pass=False, label=mname)
            elif kind == 'c':
                ok, msg = run_suite_c(mdir, sdir, expect_pass=False, label=mname)
            elif kind == 'd':
                ok, msg = run_suite_d(mdir, sdir, mode_env=None, expect_pass=False, label=mname)
            else:
                raise AssertionError(f'Unknown mutant kind {kind}')
            assert not ok, f'Mutant survived: {mname} ({msg})'
            mutants_killed += 1
            print(f'KILLED mutant {mname}: {msg.splitlines()[0] if msg else "failed"}')

    result = {
        'status': 'PASS',
        'mutants_killed': mutants_killed,
    }
    (work / 'result.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    print(f'PASS spu_interp_dispatch: all 4 suites + {mutants_killed} mutants killed')


if __name__ == '__main__':
    main()
