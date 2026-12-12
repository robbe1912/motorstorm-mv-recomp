#!/usr/bin/env python3
"""Verify spu_ls_read128 / spu_ls_write128 semantics, M42 PM commit bridge,
inlining at -O2, clean -O0 unused include link, and mutant rejection."""
import argparse
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
VENDOR = ROOT / "vendor/ps3recomp"
SPU_DIR = VENDOR / "runtime/spu"
INC_DIR = VENDOR / "include"

FUNC_FIXTURE_SRC = r"""
#include "spu_context.h"

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static uint8_t g_fake_vm[0x40000];
uint8_t* vm_base = g_fake_vm;

int g_spu_ls_watch_n = 0;

static int g_watch_reads = 0;
static int g_watch_writes = 0;
static uint32_t g_last_watch_lsa = 0xFFFFFFFFu;
static uint8_t g_last_watch_bytes[4] = {0, 0, 0, 0};

static int g_lock_held = 0;
static int g_lock_calls = 0;
static int g_unlock_calls = 0;
static int g_coh_calls = 0;
static int g_coh_under_lock = 0;
static uint32_t g_last_coh_ea = 0;

void spu_ls_watch_slow(uint32_t lsa, int is_write, const uint8_t* p,
                       uint32_t pc, uint32_t lr)
{
    (void)pc;
    (void)lr;
    if (is_write) {
        g_watch_writes++;
    } else {
        g_watch_reads++;
    }
    g_last_watch_lsa = lsa;
    if (p) {
        memcpy(g_last_watch_bytes, p, 4);
    }
}

void spu_pm_fill_note(spu_context* ctx, uint32_t lsa,
                      const void* bytes16, const char* src)
{
    (void)ctx;
    (void)lsa;
    (void)bytes16;
    (void)src;
}

void spu_lockline_lock(void)
{
    g_lock_calls++;
    g_lock_held++;
}

void spu_lockline_unlock(void)
{
    g_unlock_calls++;
    if (g_lock_held > 0) {
        g_lock_held--;
    }
}

void spu_coh_notify_write(uint32_t ea)
{
    g_coh_calls++;
    if (g_lock_held == 1) {
        g_coh_under_lock++;
    }
    g_last_coh_ea = ea;
}

static int g_failures = 0;

#define CHECK(expr)                                                            \
    do {                                                                       \
        if (!(expr)) {                                                         \
            fprintf(stderr, "FAIL (probes=%d simd=%d) line %d: %s\n",          \
                    SPU_LS_PROBES, SPU_LS_SSSE3, __LINE__, #expr);             \
            g_failures++;                                                      \
        }                                                                      \
    } while (0)

static u128 make_u128(uint32_t w0, uint32_t w1, uint32_t w2, uint32_t w3)
{
    u128 v;
    v._u32[0] = w0;
    v._u32[1] = w1;
    v._u32[2] = w2;
    v._u32[3] = w3;
    return v;
}

static void reset_bridge_counters(void)
{
    g_lock_held = 0;
    g_lock_calls = 0;
    g_unlock_calls = 0;
    g_coh_calls = 0;
    g_coh_under_lock = 0;
    g_last_coh_ea = 0;
}

static uint16_t rd_be16(const uint8_t* p)
{
    return (uint16_t)(((uint16_t)p[0] << 8) | p[1]);
}

static void wr_be16(uint8_t* p, uint16_t v)
{
    p[0] = (uint8_t)(v >> 8);
    p[1] = (uint8_t)v;
}

static void wr_be32(uint8_t* p, uint32_t v)
{
    p[0] = (uint8_t)(v >> 24);
    p[1] = (uint8_t)(v >> 16);
    p[2] = (uint8_t)(v >> 8);
    p[3] = (uint8_t)v;
}

int main(void)
{
    spu_context* ctx = (spu_context*)calloc(1, sizeof(*ctx));
    CHECK(ctx != NULL);
    if (!ctx) return 1;
    spu_context_init(ctx, 0);

    g_spu_ls_gate = 0;
    g_spu_ls_watch_n = 0;

    /* 1. Big-endian byte order on store and load. */
    {
        u128 src = make_u128(0x01020304u, 0x11223344u, 0x89ABCDEFu, 0xFEDCBA98u);
        const uint8_t expected_be[16] = {
            0x01, 0x02, 0x03, 0x04,
            0x11, 0x22, 0x33, 0x44,
            0x89, 0xAB, 0xCD, 0xEF,
            0xFE, 0xDC, 0xBA, 0x98
        };
        spu_ls_write128(ctx, 0x2000u, src);
        CHECK(memcmp(&ctx->ls[0x2000u], expected_be, 16) == 0);
        u128 got = spu_ls_read128(ctx, 0x2000u);
        CHECK(memcmp(&got, &src, sizeof(src)) == 0);
    }

    /* 2. 16-byte alignment mask (~0xFu) on both write and read. */
    {
        memset(&ctx->ls[0x2100u], 0xAA, 48);
        u128 val = make_u128(0xA1B2C3D4u, 0x55667788u, 0xCAFEBABEu, 0x0BADF00Du);
        spu_ls_write128(ctx, 0x2117u, val);
        for (unsigned i = 0; i < 16; i++) {
            CHECK(ctx->ls[0x2100u + i] == 0xAA);
            CHECK(ctx->ls[0x2120u + i] == 0xAA);
        }
        CHECK(ctx->ls[0x2110u] == 0xA1 && ctx->ls[0x211Fu] == 0x0D);
        for (uint32_t off = 0; off < 16; off++) {
            u128 got = spu_ls_read128(ctx, 0x2110u + off);
            CHECK(memcmp(&got, &val, sizeof(val)) == 0);
        }
    }

    /* 3. SPU_LS_MASK (256 KB) wrap on high addresses and top quadword. */
    {
        u128 hi = make_u128(0x13579BDFu, 0x2468ACE0u, 0x31415926u, 0x27182818u);
        spu_ls_write128(ctx, SPU_LS_SIZE + 0x23450u + 0x9u, hi);
        u128 got = spu_ls_read128(ctx, 0x23450u + 0xEu);
        CHECK(memcmp(&got, &hi, sizeof(hi)) == 0);

        u128 top = make_u128(0xDEADBEEFu, 0x01234567u, 0x89ABCDEFu, 0x76543210u);
        spu_ls_write128(ctx, 0x7FFFFu, top);
        CHECK(ctx->ls[0x3FFF0u] == 0xDE && ctx->ls[0x3FFFFu] == 0x10);
        u128 got_top = spu_ls_read128(ctx, (uint32_t)(3u * SPU_LS_SIZE + 0x3FFF4u));
        CHECK(memcmp(&got_top, &top, sizeof(top)) == 0);
    }

    /* 4. SPU_LS_PROBES=0 vs SPU_LS_PROBES=1 watch hook behavior. */
    {
        g_watch_reads = 0;
        g_watch_writes = 0;
        g_spu_ls_gate = 0;
        g_spu_ls_watch_n = 1;
        u128 quiet_v = make_u128(0x12345678u, 0x9ABCDEF0u, 0x0F1E2D3Cu, 0x4B5A6978u);
        spu_ls_write128(ctx, 0x3000u, quiet_v);
        (void)spu_ls_read128(ctx, 0x3000u);
        CHECK(g_watch_writes == 0 && g_watch_reads == 0);

        g_spu_ls_gate = SPU_LS_GATE_WATCH;
        u128 armed_v = make_u128(0x55AA33CCu, 0x10203040u, 0x50607080u, 0x90A0B0C0u);
        spu_ls_write128(ctx, 0x310Cu, armed_v);
        u128 armed_r = spu_ls_read128(ctx, 0x3104u);
        CHECK(memcmp(&armed_r, &armed_v, sizeof(armed_v)) == 0);
#if SPU_LS_PROBES
        CHECK(g_watch_writes == 1 && g_watch_reads == 1);
        CHECK(g_last_watch_lsa == 0x3100u);
        CHECK(g_last_watch_bytes[0] == 0x55 && g_last_watch_bytes[3] == 0xCC);
#else
        CHECK(g_watch_writes == 0 && g_watch_reads == 0);
#endif
        g_spu_ls_gate = 0;
    }

    /* 5. M42 PM store-commit bridge semantics. */
    {
        const uint32_t qea = 0x20000u;
        uint8_t* q = g_fake_vm + qea;
        memset(g_fake_vm, 0, sizeof(g_fake_vm));
        wr_be32(&ctx->ls[0x13F0u], qea);

        /* 5a. Non-reset commit advances 0xFFFF sentinel -> 1 -> 2 -> capped at 2. */
        wr_be16(&q[0x10], 2u);       /* pushed = 2 */
        wr_be16(&q[0x12], 0xFFFFu);  /* popped = kick-armed sentinel */
        for (unsigned o = 0x14; o < 0x20; o += 2) wr_be16(&q[o], 0xFFFFu);

        ctx->policy_mode = 1;
        ctx->image_id = 200;
        reset_bridge_counters();
        spu_ls_write128(ctx, 0x12F8u, make_u128(0x00000001u, 2u, 3u, 4u));
        CHECK(g_lock_calls == 1 && g_unlock_calls == 1 && g_lock_held == 0);
        CHECK(g_coh_calls == 1 && g_coh_under_lock == 1 && g_last_coh_ea == qea);
        CHECK(rd_be16(&q[0x12]) == 1u);
        for (unsigned o = 0x14; o < 0x20; o += 2) CHECK(rd_be16(&q[o]) == 1u);

        /* Second commit: 1 -> 2. */
        reset_bridge_counters();
        spu_ls_write128(ctx, 0x12F0u, make_u128(0x00000002u, 0u, 0u, 0u));
        CHECK(g_lock_calls == 1 && g_unlock_calls == 1 && g_coh_under_lock == 1);
        CHECK(rd_be16(&q[0x12]) == 2u);
        for (unsigned o = 0x14; o < 0x20; o += 2) CHECK(rd_be16(&q[o]) == 2u);

        /* Third commit: capped at pushed == 2. */
        reset_bridge_counters();
        spu_ls_write128(ctx, 0x12F0u, make_u128(0x00000003u, 0u, 0u, 0u));
        CHECK(g_lock_calls == 1 && g_unlock_calls == 1 && g_coh_under_lock == 1);
        CHECK(rd_be16(&q[0x12]) == 2u);

        /* 5b. 0xFFFFFFFF reset value must still update LS and skip bridge. */
        reset_bridge_counters();
        spu_ls_write128(ctx, 0x12F0u, make_u128(0xFFFFFFFFu, 0x11223344u, 0u, 0u));
        CHECK(ctx->ls[0x12F0u] == 0xFF && ctx->ls[0x12F3u] == 0xFF);
        CHECK(ctx->ls[0x12F4u] == 0x11 && ctx->ls[0x12F7u] == 0x44);
        CHECK(g_lock_calls == 0 && g_unlock_calls == 0 && g_coh_calls == 0);
        CHECK(rd_be16(&q[0x12]) == 2u);

        /* 5c. pushed == 0 (drained) takes lockline but makes no queue write or coh notify. */
        wr_be16(&q[0x10], 0u);
        wr_be16(&q[0x12], 0xFFFFu);
        reset_bridge_counters();
        spu_ls_write128(ctx, 0x12F0u, make_u128(0x00000007u, 0u, 0u, 0u));
        CHECK(g_lock_calls == 1 && g_unlock_calls == 1 && g_coh_calls == 0);
        CHECK(rd_be16(&q[0x12]) == 0xFFFFu);

        /* 5d. Non-policy, wrong image_id, or other lsa must NOT fire bridge. */
        wr_be16(&q[0x10], 4u);
        wr_be16(&q[0x12], 0xFFFFu);

        ctx->policy_mode = 0;
        ctx->image_id = 200;
        reset_bridge_counters();
        spu_ls_write128(ctx, 0x12F0u, make_u128(0x00000005u, 0u, 0u, 0u));
        CHECK(g_lock_calls == 0 && g_coh_calls == 0 && rd_be16(&q[0x12]) == 0xFFFFu);

        ctx->policy_mode = 1;
        ctx->image_id = 201;
        reset_bridge_counters();
        spu_ls_write128(ctx, 0x12F0u, make_u128(0x00000005u, 0u, 0u, 0u));
        CHECK(g_lock_calls == 0 && g_coh_calls == 0 && rd_be16(&q[0x12]) == 0xFFFFu);

        ctx->policy_mode = 1;
        ctx->image_id = 200;
        reset_bridge_counters();
        spu_ls_write128(ctx, 0x12E0u, make_u128(0x00000005u, 0u, 0u, 0u));
        spu_ls_write128(ctx, 0x1300u, make_u128(0x00000005u, 0u, 0u, 0u));
        CHECK(g_lock_calls == 0 && g_coh_calls == 0 && rd_be16(&q[0x12]) == 0xFFFFu);
    }

    free(ctx);
    printf("spu_ls_inline probes=%d ssse3=%d failures=%d\n",
           SPU_LS_PROBES, SPU_LS_SSSE3, g_failures);
    return g_failures == 0 ? 0 : 1;
}
"""

ASM_PROBE_SRC = r"""
#include "spu_context.h"

void lifted_dynamic_ls(spu_context* ctx)
{
    uint32_t sp = ctx->gpr[1]._u32[0];
    uint32_t base = ctx->gpr[2]._u32[0];
    for (uint32_t i = 0; i < 4; i++) {
        uint32_t off = i * 64u;
        u128 a = spu_ls_read128(ctx, sp + off);
        u128 b = spu_ls_read128(ctx, sp + off + 16u);
        u128 c = spu_ls_read128(ctx, base + off);
        u128 d = spu_ls_read128(ctx, base + off + 16u);
        spu_ls_write128(ctx, sp + off + 32u, a);
        spu_ls_write128(ctx, sp + off + 48u, b);
        spu_ls_write128(ctx, base + off + 32u, c);
        spu_ls_write128(ctx, base + off + 48u, d);
    }
}

void lifted_const_ls(spu_context* ctx)
{
    spu_ls_write128(ctx, 0x2000u, ctx->gpr[3]);
    spu_ls_write128(ctx, 0x2010u, ctx->gpr[4]);
    spu_ls_write128(ctx, 0x2020u, ctx->gpr[5]);
    spu_ls_write128(ctx, 0x2030u, ctx->gpr[6]);
    ctx->gpr[7] = spu_ls_read128(ctx, 0x2040u);
    ctx->gpr[8] = spu_ls_read128(ctx, 0x2050u);
}
"""

# Must compile AND link at -O0 without defining vm_base or spu_lockline_*.
UNUSED_LINK_P0_SRC = r"""
#include "spu_context.h"

int main(void)
{
    return (int)(sizeof(spu_context) > 0 ? 0 : 1);
}
"""

UNUSED_LINK_P1_SRC = r"""
#include "spu_context.h"

int g_spu_ls_watch_n = 0;
void spu_ls_watch_slow(uint32_t lsa, int is_write, const uint8_t* p, uint32_t pc, uint32_t lr)
{
    (void)lsa; (void)is_write; (void)p; (void)pc; (void)lr;
}
void spu_pm_fill_note(spu_context* ctx, uint32_t lsa, const void* bytes16, const char* src)
{
    (void)ctx; (void)lsa; (void)bytes16; (void)src;
}

int main(void)
{
    return (int)(sizeof(spu_context) > 0 ? 0 : 1);
}
"""

CALL_HOT_RE = re.compile(
    r"\b(?:callq?|jmp|bl|b)\s+_?spu_ls_(?:write128|read128|load16|store16)\b"
)
CALL_PM_RE = re.compile(
    r"\b(?:callq?|jmp|bl|b)\s+_?spu_ls_write_pm_commit\b"
)
DEF_PM_RE = re.compile(r"^_?spu_ls_write_pm_commit\b[^\n]*:", re.M)
CONST_M42_RE = re.compile(r"\b4848\b|0x12[fF]0|12[fF]0h|spu_ls_write_pm_commit|spu_lockline_lock|spu_coh_notify_write")

# name -> (old_text, new_text, mode)
MUTANTS = {
    "m42-commit-removed": (
        "        spu_ls_write_pm_commit(ctx, p);",
        "        (void)p;",
        "func_probes0_scalar",
    ),
    "m42-reset-not-skipped": (
        "    if (commit != 0xFFFFFFFFu) {",
        "    if (1) {",
        "func_probes0_scalar",
    ),
    "lsa-align-mask-dropped": (
        "    lsa &= SPU_LS_MASK & ~0xFu;\n    uint8_t* p = &ctx->ls[lsa];",
        "    lsa &= SPU_LS_MASK;\n    uint8_t* p = &ctx->ls[lsa];",
        "func_probes0_scalar",
    ),
    "m42-lockline-removed": (
        "            spu_lockline_lock();",
        "            (void)0;",
        "func_probes0_scalar",
    ),
    "m42-helper-forced-inline": (
        "static inline SPU_NOINLINE_COLD void spu_ls_write_pm_commit(",
        "SPU_ALWAYS_INLINE void spu_ls_write_pm_commit(",
        "asm_probes0",
    ),
    "write128-forced-noinline": (
        "SPU_ALWAYS_INLINE void spu_ls_write128(",
        "static SPU_NOINLINE_COLD void spu_ls_write128(",
        "asm_probes0",
    ),
    "read128-forced-noinline": (
        "SPU_ALWAYS_INLINE u128 spu_ls_read128(",
        "static SPU_NOINLINE_COLD u128 spu_ls_read128(",
        "asm_probes0",
    ),
    "m42-guard-lsa-dropped": (
        "    if (__builtin_expect(lsa == 0x12F0u && ctx->policy_mode &&",
        "    if (__builtin_expect(ctx->policy_mode &&",
        "asm_probes0",
    ),
}


def is_x86():
    return platform.machine().lower() in ("x86_64", "amd64", "i386", "i686", "x86")


def resolve_compiler(compiler_arg, env):
    cc = compiler_arg or env.get("MV_CLANG") or env.get("CC")
    if not cc:
        cc = "clang-cl" if os.name == "nt" else "cc"
    found = shutil.which(cc, path=env.get("PATH"))
    return found or cc


def is_msvc_driver(cc):
    return Path(cc).name.lower() in ("cl", "cl.exe", "clang-cl", "clang-cl.exe")


def is_clang_cl_driver(cc):
    return Path(cc).name.lower() in ("clang-cl", "clang-cl.exe")


def run_cmd(cmd, env, cwd):
    res = subprocess.run(
        cmd, cwd=cwd, env=env, capture_output=True, text=True,
        errors="replace", timeout=120
    )
    if res.returncode != 0:
        raise RuntimeError(
            "command failed (%d): %s\n%s\n%s"
            % (res.returncode, " ".join(map(str, cmd)),
               res.stdout[-3000:], res.stderr[-3000:])
        )
    return res


def make_include_dirs(override_spu_dir=None):
    dirs = []
    if override_spu_dir is not None:
        dirs.append(override_spu_dir)
    dirs += [INC_DIR, SPU_DIR]
    return dirs


def compile_and_run_c(cc, env, workdir, name, src_text, defines, extra_flags,
                      override_spu_dir=None, opt="O2"):
    msvc = is_msvc_driver(cc)
    clang_cl = is_clang_cl_driver(cc)
    src = workdir / (name + ".c")
    src.write_text(src_text, encoding="utf-8")
    exe = workdir / (name + (".exe" if os.name == "nt" else ""))
    includes = make_include_dirs(override_spu_dir)
    if msvc:
        obj_dir = workdir / (name + "_obj")
        obj_dir.mkdir(exist_ok=True)
        opt_flag = "/Od" if opt == "O0" else "/O2"
        cmd = [cc, "/nologo", "/TC", opt_flag, "/std:c11", "/D_CRT_SECURE_NO_WARNINGS"]
        if clang_cl:
            cmd += ["/clang:-Wall", "/clang:-Wextra", "/clang:-Werror"]
        else:
            cmd += ["/W4", "/WX"]
        cmd += ["/I" + str(p) for p in includes]
        cmd += ["/D" + d for d in defines]
        cmd += [("/clang:" + f if clang_cl and f.startswith("-") else f)
                for f in extra_flags]
        cmd += [str(src), "/Fe" + str(exe), "/Fo" + str(obj_dir) + os.sep]
    else:
        opt_flag = "-O0" if opt == "O0" else "-O2"
        cmd = [cc, opt_flag, "-std=c11", "-Wall", "-Wextra", "-Werror"]
        cmd += ["-I" + str(p) for p in includes]
        cmd += ["-D" + d for d in defines]
        cmd += list(extra_flags)
        cmd += [str(src), "-o", str(exe)]
    run_cmd(cmd, env, workdir)
    return run_cmd([str(exe)], env, workdir).stdout.strip()


def compile_asm(cc, env, workdir, name, defines, extra_flags,
                override_spu_dir=None, src_text=ASM_PROBE_SRC):
    msvc = is_msvc_driver(cc)
    clang_cl = is_clang_cl_driver(cc)
    src = workdir / (name + ".c")
    src.write_text(src_text, encoding="utf-8")
    asm_path = workdir / (name + ".s")
    includes = make_include_dirs(override_spu_dir)
    if msvc:
        cmd = [cc, "/nologo", "/TC", "/O2", "/std:c11",
               "/D_CRT_SECURE_NO_WARNINGS", "/Fa" + str(asm_path), "/c"]
        if clang_cl:
            cmd += ["/clang:-Wall", "/clang:-Wextra", "/clang:-Werror"]
        else:
            cmd += ["/W4", "/WX"]
        cmd += ["/I" + str(p) for p in includes]
        cmd += ["/D" + d for d in defines]
        cmd += [("/clang:" + f if clang_cl and f.startswith("-") else f)
                for f in extra_flags]
        cmd += [str(src), "/Fo" + str(workdir / (name + ".obj"))]
    else:
        cmd = [cc, "-O2", "-std=c11", "-Wall", "-Wextra", "-Werror", "-S"]
        cmd += ["-I" + str(p) for p in includes]
        cmd += ["-D" + d for d in defines]
        cmd += list(extra_flags)
        cmd += [str(src), "-o", str(asm_path)]
    run_cmd(cmd, env, workdir)
    return asm_path.read_text(encoding="utf-8", errors="replace")


def extract_function_asm(asm_text, func_name):
    lines = asm_text.splitlines()
    start_re = re.compile(
        r"^(?:_?" + re.escape(func_name) + r"(?:\.cold)?:\s*(?:[#;@].*)?|"
        + re.escape(func_name) + r"\s+PROC\b.*)$"
    )
    stop_re = re.compile(
        r"^\s*(?:\.seh_endproc|\.cfi_endproc|\.size\s+_?" + re.escape(func_name)
        + r"(?:\.cold)?,|" + re.escape(func_name)
        + r"\s+ENDP\b|\.section\b|\.data\b|\.bss\b|# -- End function|; -- End function)"
    )
    chunks = []
    i = 0
    while i < len(lines):
        if start_re.match(lines[i]):
            chunk = [lines[i]]
            i += 1
            while i < len(lines) and not stop_re.match(lines[i]):
                chunk.append(lines[i])
                i += 1
            chunks.append("\n".join(chunk))
        else:
            i += 1
    if not chunks:
        raise RuntimeError("assembly missing function %s" % func_name)
    return "\n".join(chunks)


def check_asm_text(asm_text, probes):
    bad_calls = CALL_HOT_RE.findall(asm_text)
    if bad_calls:
        raise RuntimeError(
            "out-of-line call to hot LS helper in probes=%d asm: %s"
            % (probes, bad_calls[:5])
        )
    pm_defs = DEF_PM_RE.findall(asm_text)
    if len(pm_defs) != 1:
        raise RuntimeError(
            "expected exactly 1 out-of-line spu_ls_write_pm_commit definition, found %d"
            % len(pm_defs)
        )
    dyn_body = extract_function_asm(asm_text, "lifted_dynamic_ls")
    if not CALL_PM_RE.search(dyn_body):
        raise RuntimeError(
            "lifted_dynamic_ls does not call out-of-line spu_ls_write_pm_commit"
        )
    for inlined_cold in ("spu_lockline_lock", "spu_coh_notify_write"):
        if inlined_cold in dyn_body:
            raise RuntimeError(
                "lifted_dynamic_ls unexpectedly inlined %s from M42 bridge"
                % inlined_cold
            )
    const_body = extract_function_asm(asm_text, "lifted_const_ls")
    bad_const = CONST_M42_RE.findall(const_body)
    if bad_const:
        raise RuntimeError(
            "lifted_const_ls (lsa != 0x12F0) kept M42 check/symbols: %s"
            % bad_const[:5]
        )
    if probes == 0:
        for body_name, body in (("lifted_dynamic_ls", dyn_body), ("lifted_const_ls", const_body)):
            for sym in ("g_spu_ls_gate", "spu_ls_read_probes", "spu_ls_write_probes"):
                if sym in body:
                    raise RuntimeError(
                        "SPU_LS_PROBES=0 %s unexpectedly references %s"
                        % (body_name, sym)
                    )
    else:
        for sym in ("spu_ls_read_probes", "spu_ls_write_probes"):
            if sym not in asm_text:
                raise RuntimeError(
                    "SPU_LS_PROBES=1 asm missing cold helper %s" % sym
                )


def stage_mutant(workdir, name, old_text, new_text):
    spu_src = SPU_DIR / "spu_context.h"
    orig = spu_src.read_bytes().decode("utf-8").replace("\r\n", "\n")
    count = orig.count(old_text)
    if count != 1:
        raise RuntimeError(
            "mutant %s anchor occurred %d times in spu_context.h" % (name, count)
        )
    mroot = workdir / ("tree_" + name)
    mspu = mroot / "runtime/spu"
    mspu.mkdir(parents=True)
    shutil.copytree(INC_DIR, mroot / "include")
    (mspu / "spu_context.h").write_bytes(orig.replace(old_text, new_text, 1).encode("utf-8"))
    return mspu


def run_mutants(cc, env, workdir):
    x86_flags = ["-mssse3"] if is_x86() and (not is_msvc_driver(cc) or is_clang_cl_driver(cc)) else []
    survivors = []
    for name, (old_text, new_text, mode) in MUTANTS.items():
        mspu = stage_mutant(workdir, name, old_text, new_text)
        if mode == "func_probes0_scalar":
            try:
                compile_and_run_c(
                    cc, env, workdir, "bin_" + name, FUNC_FIXTURE_SRC,
                    ["SPU_LS_PROBES=0", "SPU_SIMD=0"], [],
                    override_spu_dir=mspu,
                )
                survivors.append(name)
            except RuntimeError as exc:
                if "FAIL (" not in str(exc):
                    raise RuntimeError(
                        "mutant %s failed to build instead of failing test: %s"
                        % (name, exc)
                    )
                print("mutant %-26s KILLED (func probes=0)" % name)
        elif mode == "asm_probes0":
            asm = compile_asm(
                cc, env, workdir, "asm_" + name,
                ["SPU_LS_PROBES=0", "SPU_SIMD=1"], x86_flags,
                override_spu_dir=mspu,
            )
            try:
                check_asm_text(asm, 0)
                survivors.append(name)
            except RuntimeError:
                print("mutant %-26s KILLED (asm probes=0)" % name)
        else:
            raise RuntimeError("unknown mutant mode: %s" % mode)
    if survivors:
        raise RuntimeError("surviving mutants: %s" % ", ".join(survivors))
    print("mutants: PASS (%d/%d killed)" % (len(MUTANTS), len(MUTANTS)))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--compiler", help="C compiler to test (default: MV_CLANG / CC / clang-cl / cc)")
    ap.add_argument("--no-mutants", action="store_true", help="skip mutant checks")
    args = ap.parse_args()

    env = dict(os.environ)
    if os.name == "nt":
        vs_llvm = r"C:\Program Files\Microsoft Visual Studio\2022\Community\VC\Tools\Llvm\x64\bin"
        if os.path.isdir(vs_llvm) and vs_llvm.lower() not in env.get("PATH", "").lower():
            env["PATH"] = vs_llvm + os.pathsep + env.get("PATH", "")
        if not env.get("CL"):
            env["CL"] = "/D_ALLOW_COMPILER_AND_STL_VERSION_MISMATCH"
    cc = resolve_compiler(args.compiler, env)
    x86_flags = ["-mssse3"] if is_x86() and (not is_msvc_driver(cc) or is_clang_cl_driver(cc)) else []

    with tempfile.TemporaryDirectory(prefix="check_spu_ls_inline_") as tmp:
        workdir = Path(tmp)
        # 1. Functional runs across SPU_LS_PROBES={0,1} and SPU_SIMD={0,1}.
        configs = [
            ("probes0_scalar", ["SPU_LS_PROBES=0", "SPU_SIMD=0"], []),
            ("probes1_scalar", ["SPU_LS_PROBES=1", "SPU_SIMD=0"], []),
            ("probes0_simd",   ["SPU_LS_PROBES=0", "SPU_SIMD=1"], x86_flags),
            ("probes1_simd",   ["SPU_LS_PROBES=1", "SPU_SIMD=1"], x86_flags),
        ]
        for label, defines, flags in configs:
            out = compile_and_run_c(
                cc, env, workdir, label, FUNC_FIXTURE_SRC, defines, flags
            )
            print("%-16s %s" % (label + ":", out))
            if "failures=0" not in out:
                raise RuntimeError("unexpected output for %s: %s" % (label, out))

        # 2. Emitted-code checks at -O2.
        for probes in (0, 1):
            asm = compile_asm(
                cc, env, workdir, "asm_p%d" % probes,
                ["SPU_LS_PROBES=%d" % probes, "SPU_SIMD=1"], x86_flags,
            )
            check_asm_text(asm, probes)
        print("asm check:       PASS (zero hot LS calls, out-of-line M42, const-lsa folded)")

        # 3. Unused -O0 include must compile and link without vm_base or lockline hooks.
        compile_and_run_c(
            cc, env, workdir, "unused_o0_p0", UNUSED_LINK_P0_SRC,
            ["SPU_LS_PROBES=0", "SPU_SIMD=0"], [], opt="O0",
        )
        compile_and_run_c(
            cc, env, workdir, "unused_o0_p1", UNUSED_LINK_P1_SRC,
            ["SPU_LS_PROBES=1", "SPU_SIMD=0"], [], opt="O0",
        )
        print("unused -O0 link: PASS (probes=0/1 without M42 hooks)")

        # 4. Mutant checks.
        if not args.no_mutants:
            run_mutants(cc, env, workdir)

    print("PASS: check_spu_ls_inline (%s)" % cc)


if __name__ == "__main__":
    main()
