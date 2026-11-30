/* Harness of the native kernel of the particle command interpreter of SPU image 213
   (ParticleKernel-5). It links with the bound translation unit of jobmod_556b30b5e654_e12e20, the
   kernel (src/motorstorm/particle_kernel.c) and its adapter. The engine is
   scripts/fixtures/particle_kernel_engine.c: lifted code, the interpreter for the rest, and the
   channel model of the dump.

   job <dump> --seed X [--passes N] [--cpu N] [--pairs <file>] [--cost <file>]
       One dumped job runs as the game runs it, with the kernel in mode 0, in mode 1 and in
       shadow mode. Each run must pass the dump records. The final registers and local store of
       mode 1 and of shadow mode must equal those of mode 0. --passes N measures mode 0 against
       mode 1 over the whole job: the sides alternate each pass, and each run holds the float scope
       of the game. --pairs and --cost need the build with the traced unit (PARTICLE_KERNEL_TRACE):
       --pairs writes the registers and the local store at the entry of 0x12030 and at its return
       address of each call, --cost the time of each lifted function.
   collision <dump>... --pairs <file>
       Constructed particle batches run through the lifted function 0xA700 from the local stores
       of the dumped jobs. No dumped job holds that command. --pairs writes the state at the entry
       of 0xA700 and at its return address of each batch.

   A pair record is 32 bytes (magic "PKP1", entry, return address, job number, index, r0, r1,
   padding), then the 128 registers of the entry, the 128 registers of the return, the local store
   of the entry and the local store of the return.
*/
#include <setjmp.h>
#include "particle_kernel_engine.c"
#undef main
#include <intrin.h>
#include "particle_kernel.h"
#include "spu_float_simd.h"

extern void jobmod_556b30b5e654_e12e20_spu_recomp_register(void);
extern void jobmod_556b30b5e654_e12e20_spu_func_0000A700(spu_context*);

/* ---- the mode switch of the kernel, and the channel model for lifted code ---- */
static const char* kernel_mode = "0";
typedef struct { unsigned long long native_calls, compared, fallbacks, mismatches; } MotorstormParticleKernelCounts;
extern void motorstorm_particle_kernel_counts(MotorstormParticleKernelCounts* out);

const char* motorstorm_particle_fixture_option(const char* name) {
    if (!strcmp(name, "MS_NATIVE_PARTICLE_KERNEL")) return kernel_mode;
    return getenv(name);
}
/* The lifted code keeps the address of its last transfer in ctx->pc, so the address does not
   identify the seed read. With a seed, every decrementer read returns the seed. */
static uint32_t model_pc(const spu_context* c, uint32_t channel) {
    const uint32_t pc = c->pc & 0x3ffff;
    if (channel == SPU_RdDec && seed_set) return 0x1695c;
    return pc;
}
void harness_wrch(spu_context* c, uint32_t channel, u128 value) {
    if (c != &ctx) fail("channel write on a copy", c->pc);
    const uint32_t saved = c->pc;
    wrch_value(channel, spu_preferred_u32(&value), model_pc(c, channel));
    c->pc = saved;
}
u128 harness_rdch(spu_context* c, uint32_t channel) {
    if (c != &ctx) fail("channel read on a copy", c->pc);
    const uint32_t saved = c->pc;
    const uint32_t value = rdch_value(channel, model_pc(c, channel));
    c->pc = saved;
    return spu_make_preferred_u32(value);
}
uint32_t harness_rchcnt(spu_context* c, uint32_t channel) {
    if (c != &ctx) fail("channel count on a copy", c->pc);
    return rchcnt_value(channel, model_pc(c, channel));
}
void harness_stop(spu_context* c) { ++stop_n; }

static void finish_job(spu_context* c) {
    c->status = SPU_STATUS_STOPPED_BY_STOP;
    spu_halt(c);
}
static void runtime_ready(void) {
    spu_context_init(&ctx, 0);
    spu_begin_image(213);
    jobmod_556b30b5e654_e12e20_spu_recomp_register();
    spu_register_function(0x3098, finish_job);
}
static void ready(void) {
    ctx.status = SPU_STATUS_RUNNING;
    ctx.irq_saved = 0;
    ctx.list_stall_mask = 0;
    ctx.int_enable = 1;
    ctx.event_mask = 2;
    ctx.event_status = 0;
    ctx.host_depth = 0;
    ctx.resv_valid = 0;
    ctx.image_id = 213;
    ctx.policy_mode = 1; /* the state of a job context in the game; the engine sets it too */
    g_spu_trampoline_fn = 0;
}
static long long now_ns(void) {
    LARGE_INTEGER t;
    QueryPerformanceCounter(&t);
    return (long long)(t.QuadPart * 1000000000ll / freq.QuadPart);
}

/* ---- the trace hooks of the traced unit ---- */
#ifdef PARTICLE_KERNEL_TRACE
#define TFRAMES 512
#define TSLOTS 4096
extern const unsigned pk_stmt_function_n;
extern const unsigned pk_stmt_function[];
extern const unsigned char pk_stmt_kind[]; /* 0 other, 1 float helper, 2 local store read, 3 local store write,
                                              4 byte permute, 5 channel, 6 control transfer, 7 call */
extern int pk_is_head(unsigned address);
typedef struct { unsigned key; unsigned long long entries, own, incl, stmts, x_entries, x_own, x_incl; } TraceFn;
typedef struct { unsigned address; unsigned long long t0, child; } TraceFrame;
typedef struct { unsigned site, target, lifted; unsigned long long count; } TraceTarget;
static TraceFn tfn[TSLOTS];
static TraceFrame tframe[TFRAMES];
static unsigned tdepth, toverflow;
static unsigned long long trace_overhead, tsc_num; /* nanoseconds = ticks * tsc_num >> 16 */
static unsigned long long extent_ns, extent_calls, stmt_total, extent_t0, trace_job_ns;
static unsigned extent_depth, extent_ret;
static TraceTarget ttargets[2048];
static unsigned ttarget_n;
static FILE* pairs_file;
static const char* pairs_path;
static unsigned pairs_n;
static uint32_t pair_entry_gpr[512];
static uint8_t* pair_entry_ls;
unsigned long long pk_stmt_counts[1 << 18];
unsigned long long pk_xstmt_counts[1 << 18];
unsigned char pk_extent_flag; /* 1 while the command interpreter 0x12030 is active */

static unsigned long long ticks_ns(unsigned long long ticks) { return ticks * tsc_num >> 16; }

static void tsc_calibrate(void) {
    LARGE_INTEGER a, b;
    unsigned long long r0, r1;
    QueryPerformanceCounter(&a);
    r0 = __rdtsc();
    do QueryPerformanceCounter(&b);
    while (b.QuadPart - a.QuadPart < freq.QuadPart / 20); /* 50 ms */
    r1 = __rdtsc();
    tsc_num = (unsigned long long)((b.QuadPart - a.QuadPart) * 65536.0 * 1e9 / freq.QuadPart / (double)(r1 - r0));
}

static unsigned tfn_slot(unsigned address) {
    unsigned i = (((address + 1) * 2654435761u) & 0xffffffffu) >> 20;
    while (tfn[i].key && tfn[i].key != address + 1) i = (i + 1) & (TSLOTS - 1);
    tfn[i].key = address + 1;
    return i;
}

/* A pair record: the state of the entry of 0x12030 and the state of its return. */
static void write_pair(const spu_context* c) {
    uint32_t h[8];
    if (!pairs_file) pairs_file = fopen(pairs_path, "wb");
    FIXTURE_CHECK(pairs_file);
    memset(h, 0, sizeof h);
    memcpy(h, "PKP1", 4);
    h[1] = MOTORSTORM_PARTICLE_ENTRY;
    h[2] = extent_ret;
    h[3] = head.seq;
    h[4] = pairs_n;
    h[5] = pair_entry_gpr[0];
    h[6] = pair_entry_gpr[4];
    FIXTURE_CHECK(fwrite(h, sizeof h, 1, pairs_file) == 1);
    FIXTURE_CHECK(fwrite(pair_entry_gpr, 2048, 1, pairs_file) == 1);
    FIXTURE_CHECK(fwrite(c->gpr, 2048, 1, pairs_file) == 1);
    FIXTURE_CHECK(fwrite(pair_entry_ls, 0x40000, 1, pairs_file) == 1);
    FIXTURE_CHECK(fwrite(c->ls, 0x40000, 1, pairs_file) == 1);
    ++pairs_n;
}

void pk_trace_enter(spu_context* c, unsigned address) {
    const unsigned long long t0 = __rdtsc();
    if (address == MOTORSTORM_PARTICLE_ENTRY) {
        if (!extent_depth && pairs_path) {
            memcpy(pair_entry_gpr, c->gpr, sizeof pair_entry_gpr);
            memcpy(pair_entry_ls, c->ls, 0x40000);
            extent_ret = c->gpr[0]._u32[0] & 0x3ffff;
        }
        ++extent_depth;
        extent_t0 = t0;
        pk_extent_flag = 1;
    }
    if (tdepth >= TFRAMES) {
        ++toverflow;
    } else {
        const unsigned slot = tfn_slot(address);
        ++tfn[slot].entries;
        if (extent_depth) ++tfn[slot].x_entries;
        tframe[tdepth].address = address;
        tframe[tdepth].child = 0;
        tframe[tdepth].t0 = __rdtsc();
        if (tdepth) tframe[tdepth - 1].child += tframe[tdepth].t0 - t0;
        trace_overhead += tframe[tdepth].t0 - t0;
        ++tdepth;
    }
}

/* is_return: the function returned through r0 (SPU_RET). target: the address that the code
   takes next. */
void pk_trace_exit(spu_context* c, unsigned address, unsigned target, int is_return) {
    const unsigned long long t0 = __rdtsc();
    (void)c;
    if (tdepth && tframe[tdepth - 1].address == address) {
        TraceFrame* f = &tframe[tdepth - 1];
        const unsigned long long elapsed = t0 - f->t0;
        const unsigned slot = tfn_slot(address);
        --tdepth;
        tfn[slot].own += elapsed - f->child;
        tfn[slot].incl += elapsed;
        if (extent_depth) {
            tfn[slot].x_own += elapsed - f->child;
            tfn[slot].x_incl += elapsed;
        }
        if (tdepth) tframe[tdepth - 1].child += elapsed;
    }
    if (extent_depth && is_return && (target & 0x3ffff) == extent_ret) {
        extent_ns += t0 - extent_t0;
        ++extent_calls;
        if (pairs_path) write_pair(c);
        pk_extent_flag = 0;
        extent_depth = 0;
    }
    trace_overhead += __rdtsc() - t0;
}

/* A call or a jump through a register: site is the address of the instruction (a call) or of the
   lifted function (a jump). */
void pk_trace_target(spu_context* c, unsigned target, unsigned site) {
    unsigned i;
    const unsigned a = target & 0x3ffff;
    (void)c;
    for (i = 0; i < ttarget_n; ++i)
        if (ttargets[i].site == site && ttargets[i].target == a) break;
    if (i == ttarget_n) {
        if (ttarget_n == 2048) return;
        ttargets[i].site = site;
        ttargets[i].target = a;
        ttargets[i].lifted = pk_is_head(a) != 0;
        ttarget_n = i + 1;
    }
    ++ttargets[i].count;
}

static void trace_reset(void) {
    tdepth = toverflow = 0;
    trace_overhead = extent_ns = extent_calls = stmt_total = 0;
    extent_depth = 0;
    ttarget_n = 0;
    memset(tfn, 0, sizeof tfn);
    memset(pk_stmt_counts, 0, sizeof pk_stmt_counts);
    pk_extent_flag = 0;
    memset(pk_xstmt_counts, 0, sizeof pk_xstmt_counts);
}

static void trace_begin(const char* pairs) {
    pairs_path = pairs;
    pairs_file = 0;
    pairs_n = 0;
    if (pairs) FIXTURE_CHECK(pair_entry_ls = (uint8_t*)malloc(0x40000));
}

static void trace_end(const char* cost) {
    FILE* f;
    unsigned i;
    unsigned long long entries = 0, own = 0, xown = 0, kinds[8] = {0, 0, 0, 0, 0, 0, 0, 0},
                  xkinds[8] = {0, 0, 0, 0, 0, 0, 0, 0};
    static const char* const names[8] = {"other", "float", "lsread", "lswrite", "permute", "channel", "control",
                                         "call"};
    if (pairs_file) fclose(pairs_file);
    if (!cost) return;
    f = fopen(cost, "w");
    FIXTURE_CHECK(f);
    for (i = 0; i < pk_stmt_function_n; ++i) {
        const unsigned char k = pk_stmt_kind[i] & 7;
        tfn[tfn_slot(pk_stmt_function[i])].stmts += pk_stmt_counts[i] + pk_xstmt_counts[i];
        stmt_total += pk_stmt_counts[i] + pk_xstmt_counts[i];
        kinds[k] += pk_stmt_counts[i];
        xkinds[k] += pk_xstmt_counts[i];
    }
    for (i = 0; i < TSLOTS; ++i)
        if (tfn[i].key) {
            entries += tfn[i].entries;
            own += tfn[i].own;
            xown += tfn[i].x_own;
        }
    fprintf(f, "COST seq=%u extent_calls=%llu extent_ns=%llu overhead_ns=%llu entries=%llu own_ns=%llu "
               "extent_own_ns=%llu stmts=%llu overflow=%u job_ns=%llu\n",
            head.seq, extent_calls, ticks_ns(extent_ns), ticks_ns(trace_overhead), entries, ticks_ns(own),
            ticks_ns(xown), stmt_total, toverflow, trace_job_ns);
    for (i = 0; i < 8; ++i)
        fprintf(f, "KIND %s stmts=%llu\n", names[i], kinds[i]);
    for (i = 0; i < 8; ++i)
        fprintf(f, "XKIND %s stmts=%llu\n", names[i], xkinds[i]);
    for (i = 0; i < TSLOTS; ++i)
        if (tfn[i].key)
            fprintf(f, "FN %05X entries=%llu own_ns=%llu incl_ns=%llu stmts=%llu x_entries=%llu x_own_ns=%llu\n",
                    tfn[i].key - 1, tfn[i].entries, ticks_ns(tfn[i].own), ticks_ns(tfn[i].incl), tfn[i].stmts,
                    tfn[i].x_entries, ticks_ns(tfn[i].x_own));
    for (i = 0; i < ttarget_n; ++i)
        fprintf(f, "TG site=%05X target=%05X lifted=%u count=%llu\n", ttargets[i].site, ttargets[i].target,
                ttargets[i].lifted, ttargets[i].count);
    fclose(f);
}
#else
static void trace_reset(void) {}
static void trace_begin(const char* pairs) { (void)pairs; }
static void trace_end(const char* cost) { (void)cost; }
#endif

/* ---- a dumped job ---- */
static uint32_t seed_wanted;
static int seed_given, failed_run;
static unsigned long long kernel_calls_run, kernel_fallbacks_run, kernel_mismatches_run;

/* The engine counts from the first record of the dump again. */
static void engine_reset(void) {
    seed_value = seed_wanted;
    seed_set = seed_given;
    tag_status = atomic_stat = stall_stat = 0;
    memset(wr_other, 0, sizeof wr_other);
    memset(lines, 0, sizeof lines);
    dec_reads = put_diff_n = put_diff_bytes = stop_n = 0;
    getllar_n = getllar_norec = putllc_n = putlluc_n = unrecorded_pass = exit_checked = 0;
    next_dma = next_exit = 0;
    step_no = 0;
    total_ns = 0;
    failed = 0;
    depth = 0;
    resv_valid = 0;
    bucket_n = 0;
}

/* One run of the dumped job. Returns the wall time of the run in ns. The run holds the float
   scope of the game. */
static long long run_job(void) {
    unsigned lane;
    uint64_t scope;
    long long t0, t1;
    MotorstormParticleKernelCounts before, after;
    runtime_ready();
    memcpy(ctx.ls, entry_ls, 0x40000);
    memset(ctx.gpr, 0, sizeof ctx.gpr);
    for (lane = 0; lane < 4; ++lane) {
        ctx.gpr[3]._u32[lane] = head.r3[lane];
        ctx.gpr[4]._u32[lane] = head.r4[lane];
    }
    ctx.gpr[0] = spu_splat_u32(0x3098);
    ctx.gpr[1] = spu_splat_u32(0x3ffd0);
    ctx.pc = head.entry;
    ready();
    engine_reset();
    trace_reset();
    motorstorm_particle_kernel_counts(&before);
    scope = spu_sf_simd_enter();
    t0 = now_ns();
    failed_run = 0;
    if (!setjmp(fail_jmp)) spu_run_with_halt(spu_indirect_branch, &ctx);
    else failed_run = 1;
    t1 = now_ns();
#ifdef PARTICLE_KERNEL_TRACE
    trace_job_ns = t1 - t0;
#endif
    spu_sf_simd_leave(scope);
    motorstorm_particle_kernel_counts(&after);
    kernel_calls_run = after.native_calls - before.native_calls;
    kernel_fallbacks_run = after.fallbacks - before.fallbacks;
    kernel_mismatches_run = after.mismatches - before.mismatches;
    return t1 - t0;
}

/* The dump exit local store is the state of the hardware at the stop address. The allowed set
   is the set of the replay engine. Returns the number of bytes outside the allowed set. */
static unsigned outside_bytes(unsigned* first) {
    uint32_t address;
    unsigned outside = 0;
    *first = 0;
    for (address = 0; address < 0x40000 && exit_ls; ++address)
        if (ctx.ls[address] != exit_ls[address] && !(address >= 0x24000 && (address & 15) >= 4) &&
            !(address >= 0x80 && address < 0x180) && !(address >= 0x3ff40 && address < 0x3ff44) &&
            !(address >= 0x3fc90 && address < 0x3fc94) && !(address >= 0x14d0 && address < 0x14d4)) {
            if (!outside) *first = address;
            ++outside;
        }
    return outside;
}

typedef struct { uint32_t gpr[512]; uint8_t ls[0x40000]; } Final;
static Final final_lifted, final_now;

static int same_final(void) {
    return !memcmp(final_now.gpr, final_lifted.gpr, sizeof final_now.gpr) &&
           !memcmp(final_now.ls, final_lifted.ls, 0x40000);
}

/* The run must pass the dump records and must end at the stop address. */
static int run_ok(void) {
    unsigned first;
    return !failed_run && put_diff_n == 0 && outside_bytes(&first) == 0 && ctx.pc == 0x3098 && !g_spu_trampoline_fn;
}

static int job_command(int argc, char** argv) {
    const char *pairs = 0, *cost = 0;
    const char* names[3] = {"lifted", "native", "shadow"};
    const char* modes[3] = {"0", "1", "shadow"};
    unsigned passes = 0, cpu = 3, pass, bad = 0;
    long long ns[3] = {0, 0, 0};
    uint8_t* data;
    size_t size;
    int i, run;
    FIXTURE_CHECK(argc >= 3);
    for (i = 3; i < argc; ++i) {
        if (!strcmp(argv[i], "--seed") && i + 1 < argc) {
            seed_wanted = (uint32_t)strtoul(argv[++i], 0, 16);
            seed_given = 1;
        } else if (!strcmp(argv[i], "--passes") && i + 1 < argc) passes = (unsigned)strtoul(argv[++i], 0, 10);
        else if (!strcmp(argv[i], "--cpu") && i + 1 < argc) cpu = (unsigned)strtoul(argv[++i], 0, 10);
        else if (!strcmp(argv[i], "--pairs") && i + 1 < argc) pairs = argv[++i];
        else if (!strcmp(argv[i], "--cost") && i + 1 < argc) cost = argv[++i];
        else { fprintf(stderr, "bad argument %s\n", argv[i]); return 2; }
    }
    load_dump(argv[2], &data, &size);
    SetThreadAffinityMask(GetCurrentThread(), 1ull << cpu);
    SetPriorityClass(GetCurrentProcess(), ABOVE_NORMAL_PRIORITY_CLASS);
    for (run = 0; run < 3; ++run) {
        unsigned first, outside, equal = 1;
        int ok;
        kernel_mode = modes[run];
        trace_begin(run == 0 ? pairs : 0);
        ns[run] = run_job();
        outside = outside_bytes(&first);
        ok = run_ok();
        if (run == 0) {
            memcpy(final_lifted.gpr, ctx.gpr, sizeof final_lifted.gpr);
            memcpy(final_lifted.ls, ctx.ls, 0x40000);
        } else {
            memcpy(final_now.gpr, ctx.gpr, sizeof final_now.gpr);
            memcpy(final_now.ls, ctx.ls, 0x40000);
            equal = same_final();
        }
        if (run > 0 && (kernel_fallbacks_run || kernel_mismatches_run || !equal || (run == 1 && !kernel_calls_run)))
            ok = 0;
        bad += !ok;
        printf("JOB seq=%u mode=%s ok=%d failed=%d dma=%d/%d put_diff=%u outside=%u first_outside=%05X final_pc=%05X "
               "wall_ns=%lld kernel_calls=%llu kernel_fallbacks=%llu kernel_mismatches=%llu equal_final=%u\n",
               head.seq, names[run], ok, failed_run, next_dma, dma_n, put_diff_n, outside, first, ctx.pc, ns[run],
               kernel_calls_run, kernel_fallbacks_run, kernel_mismatches_run, equal);
        if (run == 0) trace_end(cost);
    }
    for (pass = 0; pass < passes; ++pass) {
        long long t[2];
        int ok[2];
        int side;
        for (side = 0; side < 2; ++side) {
            const int native = (side ^ pass) & 1; /* an even pass runs lifted first */
            kernel_mode = native ? "1" : "0";
            t[native] = run_job();
            ok[native] = run_ok();
            memcpy(final_now.gpr, ctx.gpr, sizeof final_now.gpr);
            memcpy(final_now.ls, ctx.ls, 0x40000);
            if (!same_final() || kernel_fallbacks_run || kernel_mismatches_run || (native && !kernel_calls_run)) ok[native] = 0;
            bad += !ok[native];
        }
        printf("BENCH seq=%u pass=%u order=%s lifted_ns=%lld native_ns=%lld lifted_ok=%d native_ok=%d\n", head.seq, pass,
               (pass & 1) ? "native,lifted" : "lifted,native", t[0], t[1], ok[0], ok[1]);
    }
    return bad != 0;
}

/* ---- constructed particle batches ---- */
#define HEADER 0x24000
#define SHAPE 0x20000
#define RECORDS 0x28000
#define EVENTS 0x38000
#define STACK 0x3e000
#define MAX_JOBS 24
#define SHAPES 4
#define PROBES 64

typedef struct { uint32_t count, used, capacity; int remove, inactive, nan; } Variant;
/* The same variants as the check of the collision batch port (particle_bind_harness.c). */
static const Variant variants[] = {
    {1, 0, 1024, 0, 0, 0}, {8, 3, 1024, 0, 0, 0}, {64, 100, 1024, 1, 0, 0}, {256, 64, 64, 1, 0, 0},
    {16, 5, 1024, 0, 1, 0}, {32, 31, 32, 1, 0, 0}, {257, 0, 1024, 1, 0, 0}, {8, 0, 1024, 0, 0, 1},
};
typedef struct { uint32_t position[4], motion[4], enabled; } Probe;
typedef struct { uint32_t gpr[512], pc; } Regs;
static Probe particles[PROBES];
static uint32_t random_word;
static const uint32_t* shapes[SHAPES];
static uint8_t job_base[MAX_JOBS][0x40000];
static unsigned job_n;
static Regs regs_entry;
static uint8_t* ls_entry;
static FILE* batch_file;
static unsigned batch_n;

static float next_float(float lo, float hi) {
    random_word = random_word * 1664525u + 1013904223u;
    return lo + (hi - lo) * (float)(random_word >> 8) * (1.0f / 16777216.0f);
}
static uint32_t bits_of(float value) {
    uint32_t w;
    memcpy(&w, &value, 4);
    return w;
}
static void put32(spu_context* c, uint32_t address, uint32_t value) {
    uint8_t* p = c->ls + address;
    p[0] = (uint8_t)(value >> 24); p[1] = (uint8_t)(value >> 16); p[2] = (uint8_t)(value >> 8); p[3] = (uint8_t)value;
}
/* The shape holds a 4x4 rigid transform in rows at +0x10 (X axis), +0x20 (Y axis), +0x30 (Z axis)
   and +0x40 (translation). */
static void write_shape(spu_context* c, const uint32_t* matrix) {
    unsigned i;
    for (i = 0; i < 16; ++i) put32(c, SHAPE + 0x10 + 4 * i, matrix[i]);
    for (i = 0; i < 4; ++i) {
        put32(c, SHAPE + 80 + 4 * i, i < 3 ? 0x3f800000u : 0); /* half extent (1, 1, 1) */
        put32(c, SHAPE + 96 + 4 * i, 0);                       /* motion of the box */
    }
}
static void write_record(spu_context* c, uint32_t index, const Probe* p) {
    unsigned i;
    for (i = 0; i < 4; ++i) {
        put32(c, RECORDS + index * 128 + 4 * i, p->position[i]);
        put32(c, RECORDS + index * 128 + 48 + 4 * i, p->motion[i]);
    }
    put32(c, RECORDS + index * 128 + 100, p->enabled);
}
static void setup(const uint8_t* base, const uint32_t* rows, const Variant* v) {
    uint32_t i;
    unsigned r, lane;
    memcpy(ctx.ls, base, 0x40000);
    write_shape(&ctx, rows);
    put32(&ctx, SHAPE + 112, 0x1234abcdu);
    put32(&ctx, SHAPE + 116, v->remove ? 1u : 0u);
    put32(&ctx, HEADER + 4, RECORDS);
    put32(&ctx, HEADER + 8, v->count);
    put32(&ctx, HEADER + 12, 256);
    put32(&ctx, HEADER + 684, v->used);
    put32(&ctx, HEADER + 688, v->capacity);
    put32(&ctx, HEADER + 692, EVENTS);
    put32(&ctx, HEADER + 1780, 0x40800000u); /* step 4.0 */
    for (i = 0; i < v->capacity * 16; i += 4) put32(&ctx, EVENTS + i, 0x50000000u + i);
    for (i = 0; i < v->count; ++i) {
        Probe p = particles[i % PROBES];
        if (v->inactive && (i & 1)) p.enabled = 0;
        write_record(&ctx, i, &p);
    }
    if (v->nan) put32(&ctx, RECORDS, 0x7fc00000u);
    for (r = 0; r < 128; ++r)
        for (lane = 0; lane < 4; ++lane) ctx.gpr[r]._u32[lane] = 0xd1000000u + r * 16 + lane;
    ctx.gpr[0] = spu_splat_u32(0x12188);
    ctx.gpr[1] = spu_splat_u32(STACK);
    ctx.gpr[3] = spu_splat_u32(HEADER);
    ctx.gpr[4] = spu_splat_u32(SHAPE);
    ctx.pc = 0xa700;
    ready();
}
/* The lifted call site of bisl with target 0xA700. The function returns to the caller, or it
   leaves a transfer to the lifted code of the batch (a tail jump to 0xA87C). The drain ends the
   batch at the return address. */
static void run_batch(void) {
    void (*next)(spu_context*);
    ctx.host_depth++;
    ctx.drain_ret_pc = 0x12188;
    ctx.pc = 0xa700;
    g_spu_trampoline_fn = spu_indirect_branch;
    spu_indirect_branch(&ctx);
    next = g_spu_trampoline_fn;
    if (ctx.pc != 0x12188 && !(next && next != spu_indirect_branch && ctx.pc >= 0xa700 && ctx.pc < 0xabec))
        fail("batch left a wrong return state", ctx.pc);
    spu_drain_call(&ctx, 0x12188);
    if (ctx.pc != 0x12188 || g_spu_trampoline_fn) fail("batch drain left a wrong return state", ctx.pc);
    ctx.host_depth--;
}
static void write_batch_record(void) {
    uint32_t h[8];
    memset(h, 0, sizeof h);
    memcpy(h, "PKP1", 4);
    h[1] = 0xa700;
    h[2] = 0x12188;
    h[3] = 0;
    h[4] = batch_n;
    h[5] = regs_entry.gpr[0];
    h[6] = regs_entry.gpr[4];
    FIXTURE_CHECK(fwrite(h, sizeof h, 1, batch_file) == 1);
    FIXTURE_CHECK(fwrite(regs_entry.gpr, 2048, 1, batch_file) == 1);
    FIXTURE_CHECK(fwrite(ctx.gpr, 2048, 1, batch_file) == 1);
    FIXTURE_CHECK(fwrite(ls_entry, 0x40000, 1, batch_file) == 1);
    FIXTURE_CHECK(fwrite(ctx.ls, 0x40000, 1, batch_file) == 1);
    ++batch_n;
}
static int collision_command(int argc, char** argv) {
    /* Four rigid transforms: identity, a 90 degree rotation about Z with a translation, a rotation
       of about 53 degrees about Z with a translation, and a 90 degree rotation about X with a
       translation. */
    static const uint32_t matrix[SHAPES][16] = {
        {0x3f800000u, 0, 0, 0, 0, 0x3f800000u, 0, 0, 0, 0, 0x3f800000u, 0, 0, 0, 0, 0x3f800000u},
        {0, 0x3f800000u, 0, 0, 0xbf800000u, 0, 0, 0, 0, 0, 0x3f800000u, 0, 0x3f000000u, 0xbe800000u, 0x3e000000u,
         0x3f800000u},
        {0x3f19999au, 0x3f4ccccdu, 0, 0, 0xbf4ccccdu, 0x3f19999au, 0, 0, 0, 0, 0x3f800000u, 0, 0xbf400000u,
         0x3f000000u, 0x3e800000u, 0x3f800000u},
        {0x3f800000u, 0, 0, 0, 0, 0, 0x3f800000u, 0, 0, 0xbf800000u, 0, 0, 0x3f000000u, 0x3e800000u, 0xbf400000u,
         0x3f800000u},
    };
    const char* path = 0;
    unsigned s, v, k, w, bases = 0;
    int i;
    for (i = 2; i < argc; ++i) {
        if (!strcmp(argv[i], "--pairs") && i + 1 < argc) path = argv[++i];
        else {
            uint8_t* data;
            size_t size;
            FIXTURE_CHECK(job_n < MAX_JOBS);
            load_dump(argv[i], &data, &size);
            memcpy(job_base[job_n++], entry_ls, 0x40000);
            bases = 1;
        }
    }
    FIXTURE_CHECK(path && bases);
    for (s = 0; s < SHAPES; ++s) shapes[s] = matrix[s];
    runtime_ready();
    random_word = 0x12345;
    for (k = 0; k < PROBES; ++k) {
        for (w = 0; w < 3; ++w) {
            particles[k].position[w] = bits_of(next_float(-2.0f, 2.0f));
            particles[k].motion[w] = bits_of(next_float(-0.5f, 0.5f));
        }
        particles[k].position[3] = 0;
        particles[k].motion[3] = 0;
        particles[k].enabled = 1;
    }
    ls_entry = (uint8_t*)malloc(0x40000);
    FIXTURE_CHECK(ls_entry);
    batch_file = fopen(path, "wb");
    FIXTURE_CHECK(batch_file);
    kernel_mode = "0";
    for (s = 0; s < SHAPES; ++s)
        for (v = 0; v < sizeof variants / sizeof variants[0]; ++v) {
            setup(job_base[(s + v) % job_n], shapes[s], &variants[v]);
            memcpy(regs_entry.gpr, ctx.gpr, sizeof regs_entry.gpr);
            memcpy(ls_entry, ctx.ls, 0x40000);
            run_batch();
            write_batch_record();
        }
    fclose(batch_file);
    printf("COLLISION batches=%u shapes=%u jobs=%u\n", batch_n, SHAPES, job_n);
    return 0;
}

/* Calibration for the limiter: the cost of one helper call inside the float scope of the game.
   Each loop is a chain of dependent calls, so the cost is the latency of one call. */
typedef u128 (*FloatOp)(u128, u128);
static u128 rsqrt_op(u128 x, u128 y) { (void)y; return spu_frsqest(x); }
static u128 float_chain(FloatOp op, u128 x, u128 y, unsigned n) {
    while (n--) x = op(x, y);
    return x;
}

static int floatcost_command(void) {
    static const struct { const char* name; FloatOp op; uint32_t x, y; } ops[] = {
        {"mul", spu_fm, 0x3f7fffffu, 0x3f800001u}, {"add", spu_fa, 0x3f000000u, 0x33800000u},
        {"rsqrt", rsqrt_op, 0x40800000u, 0}, {"rotqby", spu_rotqby, 0x01020304u, 0x00010203u}};
    const uint64_t scope = spu_sf_simd_enter();
    u128 keep = {0};
    unsigned k;
    for (k = 0; k < 4; ++k) {
        unsigned n;
        unsigned long long best = ~0ull, sum = 0;
        for (n = 0; n < 9; ++n) {
            u128 a = spu_ila(ops[k].x), b = spu_ila(ops[k].y);
            const unsigned long long t0 = now_ns();
            u128 r = float_chain(ops[k].op, a, b, 1u << 22);
            const unsigned long long dt = now_ns() - t0;
            keep._u32[0] ^= r._u32[0];
            if (n) {
                if (dt < best) best = dt;
                sum += dt;
            }
        }
        printf("FLOATCOST op=%s ns_per_call=%llu best_ns_per_call=%llu\n", ops[k].name,
               (sum * 1000) / (8 * (1u << 22)), (best * 1000) / (1u << 22));
    }
    spu_sf_simd_leave(scope);
    fprintf(stderr, "floatcost keep=%u\n", keep._u32[0]);
    return 0;
}

int main(int argc, char** argv) {
    _set_error_mode(_OUT_TO_STDERR);
    _set_abort_behavior(0, _WRITE_ABORT_MSG | _CALL_REPORTFAULT);
    FIXTURE_CHECK(argc >= 2);
    QueryPerformanceFrequency(&freq);
    total_steps_limit = 4000000000ull;
    if (setjmp(fail_jmp)) return 3;
#ifdef PARTICLE_KERNEL_TRACE
    tsc_calibrate();
#endif
    if (!strcmp(argv[1], "job")) return job_command(argc, argv);
    if (!strcmp(argv[1], "floatcost")) return floatcost_command();
    if (!strcmp(argv[1], "collision")) return collision_command(argc, argv);
    fprintf(stderr, "bad command %s\n", argv[1]);
    return 2;
}
