/* Harness of PvsKernel-5 (native kernel of the PVS job, SPU image 210).
   temp/pvskernel/k5_build.py composes the main of each engine from temp/pvs/p2_oracle_main.cpp
   (the replay engine of PvsPort-2) and includes this file after the definitions of that file.
   The names Dump, Dma, Engine, LS_SIZE, oracle_context, p2_entry and spu_run_with_halt come
   from it.

   K5_HOOKS 1: the lifted unit calls p5_enter, p5_call, p5_after and p5_ret. The hooks make the
                cost table (frames by host depth and return address, self time per block, call
                edges) and capture the pairs (entry state, exit state) of the kernel entries.
   K5_ADAPTER 1: the engine links pvs_kernel.c and pvs_kernel_adapter.cpp.

   A pair is the state of the lifted path when it dispatches an entry (A) and the state at the
   return of the entry (B): a return at the host depth of A. Between A and B the lifted path
   puts a mark at each dispatch of lifted code that the kernel does not hold (a DMA helper, a
   channel wait, a stop leaf). The kernel pass puts A into the context and calls the bound entry
   with mode native. A stop of the kernel hands the code to the lifted drain. The pass compares
   the context outside the local store at each mark and at B, the local store at B, and the DMA
   records with the lifted replay. A second lifted run from A (the witness run) shows the bytes
   that change from run to run. The decrementer reads the host clock, so the instrumented lifted
   unit reads a clock with a fixed step instead (p5_rddec). */
#pragma once
#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <map>
#include <memory>
#include <string>
#include <vector>
#include <intrin.h>
#include "pvs_kernel.h"
#include "spu_float_simd.h"

#ifndef K5_ADAPTER
#define K5_ADAPTER 0
#endif
#ifndef K5_HOOKS
#define K5_HOOKS 0
#endif

namespace k5 {

constexpr uint32_t kMask = 0x3ffffu;

inline uint64_t ticks() { return __rdtsc(); }

inline std::vector<uint32_t> parse_hex(const std::string& text) {
    std::vector<uint32_t> out;
    size_t p = 0;
    while (p < text.size()) {
        size_t q = text.find(',', p);
        if (q == std::string::npos) q = text.size();
        if (q > p) out.push_back((uint32_t)strtoul(text.substr(p, q - p).c_str(), nullptr, 16));
        p = q + 1;
    }
    return out;
}

/* One hexadecimal number. */
inline uint32_t hex1(const std::string& text) {
    const std::vector<uint32_t> values = parse_hex(text);
    return values.empty() ? 0 : values[0];
}

struct Config {
    std::vector<uint32_t> marks, pair_entries;
    std::string tables, pairs_out, pairs_in;
    uint32_t pair_every = 1, pair_max = 2, passes = 7;
    bool capture = false; /* the lifted run captures pairs */
    int kernel = 0;       /* the kernel pass runs on each captured pair */
    uint32_t stop = 0;     /* test hook: the kernel stops at the first jump to this address (0: off) */
} cfg;

int pass = 0; /* 0: the lifted job runs; 1: a kernel pass or a bench run is in progress */
uint32_t seq = 0;
inline bool trace = getenv("K5_TRACE") != nullptr; /* K5_TRACE=1: one line per lifted dispatch of a job */

#if K5_HOOKS
struct Frame {
    uint32_t entry, cur, ret, h;
    uint64_t start, self, leaf, pm, bstart;
    uint32_t dma;
    int bchild, leaf_on;
};

#if K5_HOOKS && K5_ADAPTER
/* A lifted block is dispatched in a job (not in a kernel pass): the state and the counters of the
   kernel so far. The adapter is on. */
inline void step(const spu_context& c, uint32_t a) {
    uint64_t l[2 + MOTORSTORM_PVS_STOP_COUNT];
    motorstorm_pvs_leaf_counters(l);
    uint32_t bail = 0;
    const uint32_t exit = motorstorm_pvs_last_exit(&bail);
    fprintf(stderr, "[k5] %05X depth=%u drain=%05X r0=%08X r1=%05X pc=%05X leaves=%llu follows=%llu exit=%u bail=%05X\n", a,
            c.host_depth, c.drain_ret_pc & kMask, c.gpr[0]._u32[0], c.gpr[1]._u32[0] & kMask, c.pc & kMask,
            (unsigned long long)l[0], (unsigned long long)l[1], exit, bail & kMask);
}
#endif
struct Row {
    uint64_t n = 0, self = 0, incl = 0, leaf = 0, pm = 0, dma = 0;
};
std::vector<Frame> stack;
uint64_t last = 0, ms1000 = 0;
uint32_t jobs = 0, jobs_ok = 0;
std::map<uint64_t, Row> frames; /* key: entry | ret << 20 | h << 40 */
std::map<uint32_t, Row> fns;    /* dispatches and self time per block */
std::map<std::string, uint32_t> edges;

/* 1: the kernel holds the block. 2: lifted leaf with one exit (the kernel goes on after it).
   0: lifted code that ends the kernel at depth 0. */
extern const unsigned char k5_blocks[0x40000 / 4];

inline int block_kind(uint32_t a) {
    const uint32_t i = a >> 2;
    return i < 0x40000 / 4 ? k5_blocks[i] : 0;
}

inline bool is_mark(uint32_t a) { return std::find(cfg.marks.begin(), cfg.marks.end(), a) != cfg.marks.end(); }

inline void charge(uint64_t now) {
    if (stack.empty()) {
        last = now;
        return;
    }
    Frame& f = stack.back();
    if (f.leaf_on)
        f.leaf += now - last;
    else
        f.self += now - last;
    fns[f.cur].self += now - last;
    last = now;
}

/* A call bracket of the top frame ran lifted code of another unit (the policy module) and no
   lifted block of this unit. Its whole time is service time of the block that made the call.
   charge() put that time into the own time of the block. */
inline void service(uint64_t now, uint64_t bstart) {
    Frame& f = stack.back();
    const uint64_t dt = now - bstart;
    f.pm += dt;
    fns[f.cur].pm += dt;
    if (f.leaf_on)
        f.leaf -= dt;
    else
        f.self -= dt;
    fns[f.cur].self -= dt;
}

inline void open(uint32_t a, uint32_t ret, uint32_t h, uint64_t now) {
    const int leaf = block_kind(a) != 1;
    stack.push_back(Frame{a, a, ret, h, now, 0, 0, 0, 0, 0, 0, leaf});
}

inline void close(uint64_t now) {
    const Frame f = stack.back();
    stack.pop_back();
    Row& row = frames[(uint64_t)f.entry | ((uint64_t)f.ret << 20) | ((uint64_t)f.h << 40)];
    ++row.n;
    row.incl += now - f.start;
    row.self += f.self;
    row.leaf += f.leaf;
    row.pm += f.pm;
    row.dma += f.dma;
    if (!stack.empty() && block_kind(f.entry) != 1) {
        Frame& p = stack.back(); /* a lifted leaf: its whole time is leaf time of the caller */
        p.leaf += now - f.start;
        p.dma += f.dma;
    }
}

inline void dma_note() {
    if (pass == 0 && !stack.empty()) ++stack.back().dma;
}
#endif /* K5_HOOKS */

/* One run of the entry from A: the lifted path, the witness run of the lifted path, or the kernel.
   `end` holds the context without the local store at the return of the entry, with the return
   address in pc. `marks` holds the same bytes at each dispatch of lifted code that the kernel
   does not hold. `ls` and `dma` are the local store and the DMA records at the return. */
struct RunResult {
    uint32_t h0 = 0;
    bool returned = false;
    std::vector<std::vector<uint8_t>> marks;
    std::vector<uint8_t> end, ls;
    std::vector<Dma> dma;
};

struct Pair {
    uint32_t seq = 0, entry = 0, n = 0, h0 = 0, r0 = 0, dec = 0; /* dec: reads of the decrementer clock at A */
    spu_context a;              /* the entry state */
    RunResult ref;              /* the lifted path between A and B */
};
std::vector<std::unique_ptr<Pair>> pairs;
struct Cap {
    bool on = false;
    uint32_t seq = 0, entry = 0, h0 = 0, r0 = 0, dec = 0;
    size_t d0 = 0;
    std::vector<std::vector<uint8_t>> marks;
} cap;
inline RunResult* sink = nullptr; /* the run in progress records its marks and its end here */
inline thread_local uint32_t dec_reads = 0; /* reads of the decrementer clock of the pair check */
inline void finish(RunResult& r, const spu_context& c, uint32_t n, bool raw_pc);
std::map<uint64_t, uint32_t> hits; /* seq << 32 | entry: dispatches of the entry in the job */
uint64_t pair_total = 0;

#if K5_HOOKS
inline void pair_finish(uint32_t n, spu_context* ctx) {
    std::unique_ptr<Pair> p(new Pair);
    memcpy(&p->a, ctx, sizeof(spu_context));
    p->seq = cap.seq;
    p->entry = cap.entry;
    p->h0 = cap.h0;
    p->r0 = cap.r0;
    p->n = n;
    p->dec = cap.dec;
    finish(p->ref, *ctx, n, false);
    p->ref.h0 = cap.h0;
    p->ref.marks = std::move(cap.marks);
    p->ref.dma.assign(g.dma.begin() + cap.d0, g.dma.end());
    pairs.push_back(std::move(p));
    cap.on = false;
}

inline void pair_enter(spu_context* ctx, uint32_t a) {
    /* A capture stays open when the lifted path did not return from the entry. That capture has
       no exit state. The next dispatch of an entry starts a new capture. */
    if (cap.on) cap.on = false;
    if (cap.on || !cfg.capture || std::find(cfg.pair_entries.begin(), cfg.pair_entries.end(), a) == cfg.pair_entries.end()) return;
    uint32_t& count = hits[((uint64_t)seq << 32) | a];
    ++count;
    size_t mine = 0;
    for (const auto& p : pairs) mine += p->seq == seq;
    if ((count - 1) % cfg.pair_every != 0 || mine >= cfg.pair_max) return;
    cap.on = true;
    cap.dec = dec_reads;
    cap.marks.clear();
    cap.seq = seq;
    cap.entry = a;
    cap.h0 = ctx->host_depth;
    cap.r0 = ctx->drain_ret_pc & kMask;
    cap.d0 = g.dma.size();
}

inline void pair_ret(spu_context* ctx, uint32_t n) {
    if (cap.on && ctx->host_depth == cap.h0) pair_finish(n, ctx);
}
#endif

inline void restore(spu_context* c, const Pair& p) {
    uint8_t* ls = c->ls;
    memcpy(c, &p.a, sizeof(spu_context));
    c->ls = ls;
    memcpy(ls, p.a.ls_store, LS_SIZE);
    g_spu_trampoline_fn = 0; /* the lifted loop spent the trampoline before it called the function */
    dec_reads = p.dec;       /* the decrementer clock starts as it was when A was captured */
}

/* The context without the local store, the pointer ls and the counter steps: the bytes before
   ls_store, then the bytes from the end of the pointer ls up to steps, then the bytes after
   steps. */
constexpr size_t kStore = offsetof(spu_context, ls_store), kLsPtr = offsetof(spu_context, ls), kSteps = offsetof(spu_context, steps);

/* The index of the field at offset `off` of spu_context in the compact form. */
inline constexpr size_t compact_offset(size_t off) {
    return off < kStore ? off : off - (kLsPtr + sizeof(void*) - kStore) - (off < kSteps ? 0 : sizeof(uint32_t));
}
static_assert(!(offsetof(spu_context, pc) >= kStore && offsetof(spu_context, pc) < kLsPtr + sizeof(void*)) && offsetof(spu_context, pc) != kSteps,
              "pc is not in the local store, in the pointer ls or at steps");

inline void compact(const spu_context& c, std::vector<uint8_t>& out) {
    const auto* p = reinterpret_cast<const uint8_t*>(&c);
    out.clear();
    out.insert(out.end(), p, p + kStore);
    out.insert(out.end(), p + kLsPtr + sizeof(void*), p + kSteps);
    out.insert(out.end(), p + kSteps + sizeof(uint32_t), p + sizeof(spu_context));
}

inline void mark(const spu_context& c, std::vector<std::vector<uint8_t>>& list) {
    std::vector<uint8_t> m;
    compact(c, m);
    list.push_back(std::move(m));
}

/* The run reached the return of the entry at the host depth of A. n: the register of the
   return. The lifted path stops before SPU_RET, so its pc comes from the register. The kernel
   returns with its own pc (raw_pc): the lifted drain goes on at that address. */
inline void finish(RunResult& r, const spu_context& c, uint32_t n, bool raw_pc) {
    if (r.returned) return;
    r.returned = true;
    compact(c, r.end);
    if (!raw_pc) {
        const uint32_t pc = c.gpr[n]._u32[0];
        memcpy(r.end.data() + compact_offset(offsetof(spu_context, pc)), &pc, sizeof pc);
    }
    r.ls.assign(c.ls_store, c.ls_store + LS_SIZE);
}

struct Diff {
    size_t ctx_bytes = 0, ls_bytes = 0, dma_bad = 0, marks = 0, mark_bad = 0, noise = 0;
    uint32_t kind = 0, bail = 0;
    uint64_t fallbacks = 0;
};

/* Bytes of `a` that differ from `base`. A byte that the witness run of the lifted path reads
   differently too is noise: the state depends on the time of the run. `witness` is null when the
   witness run has no mark with the same index. */
inline size_t strict_diff(const std::vector<uint8_t>& base, const std::vector<uint8_t>& a, const std::vector<uint8_t>* witness,
                          size_t& noise) {
    if (base.size() != a.size()) return base.size() > a.size() ? base.size() - a.size() : a.size() - base.size();
    size_t bad = 0;
    for (size_t i = 0; i < base.size(); ++i) {
        if (a[i] == base[i]) continue;
        if (witness && i < witness->size() && (*witness)[i] != base[i]) {
            ++noise;
            continue;
        }
        ++bad;
    }
    return bad;
}

/* The kernel run `k` against the witness runs `w` and `w2` of the lifted path. The runs start
   at A through the driver of the engine and end where the engine ends the job. The kernel run
   must agree with `w` at every mark, at the end, in the local store and in the DMA records. A
   byte that differs between `w` and `w2` is noise: the state depends on the time of the run. */
inline bool compare(const RunResult& k, const RunResult& w, const RunResult& w2, Diff& d) {
    const bool same_marks = w.marks.size() == w2.marks.size();
    const std::vector<uint8_t>* none = nullptr;
    d.ctx_bytes = strict_diff(w.end, k.end, &w2.end, d.noise);
    d.ls_bytes = strict_diff(w.ls, k.ls, &w2.ls, d.noise);
    d.marks = w.marks.size();
    d.mark_bad = k.marks.size() != w.marks.size();
    const size_t n = std::min(w.marks.size(), k.marks.size());
    for (size_t i = 0; i < n; ++i) d.mark_bad += strict_diff(w.marks[i], k.marks[i], same_marks ? &w2.marks[i] : none, d.noise);
    d.dma_bad = w.dma.size() != k.dma.size() ? (w.dma.size() > k.dma.size() ? w.dma.size() - k.dma.size() : k.dma.size() - w.dma.size()) : 0;
    const size_t m = std::min(w.dma.size(), k.dma.size());
    for (size_t i = 0; i < m; ++i) {
        const Dma& x = w.dma[i];
        const Dma& y = k.dma[i];
        /* The bytes of a GET can differ: the guest memory changed after the lifted run. */
        const bool same = x.is_get == y.is_get && x.cmd == y.cmd && x.lsa == y.lsa && x.ea == y.ea && x.size == y.size &&
                          (x.is_get || x.bytes == y.bytes);
        if (!same) ++d.dma_bad;
    }
    return k.returned && w.returned && d.fallbacks == 0 && d.ctx_bytes == 0 && d.ls_bytes == 0 && d.dma_bad == 0 && d.mark_bad == 0;
}

inline bool write_pairs(const std::string& folder, uint32_t job) {
    char name[64];
    snprintf(name, sizeof name, "/pairs_%u.bin", job);
    FILE* f = fopen((folder + name).c_str(), "wb");
    if (!f) return false;
    for (const auto& p : pairs) {
        if (p->seq != job) continue;
        const uint32_t head[8] = {0x4b355052u, p->seq, p->entry, MOTORSTORM_PVS_EXIT_RETURN, p->h0, p->r0, p->n, (uint32_t)sizeof(spu_context)};
        if (fwrite(head, 1, sizeof head, f) != sizeof head || fwrite(&p->a, 1, sizeof(spu_context), f) != sizeof(spu_context)) break;
    }
    fclose(f);
    return true;
}

inline std::vector<std::unique_ptr<Pair>> read_pairs(const std::string& folder, uint32_t job) {
    std::vector<std::unique_ptr<Pair>> out;
    char name[64];
    snprintf(name, sizeof name, "/pairs_%u.bin", job);
    FILE* f = fopen((folder + name).c_str(), "rb");
    if (!f) return out;
    for (;;) {
        std::unique_ptr<Pair> p(new Pair);
        uint32_t head[8];
        if (fread(head, 1, sizeof head, f) != sizeof head || head[0] != 0x4b355052u || head[7] != sizeof(spu_context)) break;
        p->seq = head[1];
        p->entry = head[2];
        p->h0 = head[4];
        p->r0 = head[5];
        p->n = head[6];
        if (fread(&p->a, 1, sizeof(spu_context), f) != sizeof(spu_context)) break;
        out.push_back(std::move(p));
    }
    fclose(f);
    return out;
}

/* One run from A in the given mode through the driver of the engine. The interpreter dispatches
   the entry at pc. The wrapper of the binding starts the lifted path or the kernel. The run ends
   where the engine ends the job. pass is 1: the hooks record the marks only. The result closes at
   the end of the run. The caller restores A before the call. */
inline void run_from(spu_context* c, const Pair& p, RunResult& out, uint32_t mode) {
    out.h0 = p.h0;
    sink = &out;
    pass = 1;
    motorstorm_pvs_set_mode(mode);
    g.dma.clear();
    g.in_span = false;
    c->pc = p.entry;
    const uint64_t scope = spu_sf_simd_enter();
    spu_run_with_halt(p2_entry, c);
    spu_sf_simd_leave(scope);
    pass = 0;
    sink = nullptr;
    g_spu_trampoline_fn = 0;
    finish(out, *c, p.n, true);
    out.dma.assign(g.dma.begin(), g.dma.end());
}

/* The kernel pass of one pair. The kernel runs from A with mode native. Then the lifted path runs
   from A two times (the witness runs). Every run goes through the driver of the engine. */
inline bool kernel_pass(Pair& p, Diff& d) {
#if K5_ADAPTER
    spu_context* c = oracle_context();
    const uint32_t mode0 = motorstorm_pvs_mode();
    RunResult k, w, w2;
    uint64_t c0[7], c1[7]; /* calls, kernel runs, comparisons, fallbacks, stops, mismatches, shadow stops */
    restore(c, p);
    motorstorm_pvs_counters(c0);
    run_from(c, p, k, MOTORSTORM_PVS_NATIVE);
    motorstorm_pvs_counters(c1);
    d.kind = motorstorm_pvs_last_exit(&d.bail);
    d.fallbacks = c1[3] - c0[3];
    restore(c, p);
    run_from(c, p, w, MOTORSTORM_PVS_REFERENCE);
    restore(c, p);
    run_from(c, p, w2, MOTORSTORM_PVS_REFERENCE);
    motorstorm_pvs_set_mode(mode0); /* the lifted replay of the next job captures its pairs on the lifted path */
    return compare(k, w, w2, d);
#else
    (void)p;
    (void)d;
    return false;
#endif
}

/* Called after the comparisons of one job. */
inline void job_end(uint32_t job, int ok, double ms) {
    seq = job;
#if K5_HOOKS
    if (!stack.empty()) {
        const uint64_t now = ticks();
        charge(now);
        while (!stack.empty()) close(now);
    }
    ++jobs;
    jobs_ok += ok != 0;
    ms1000 += (uint64_t)(ms * 1000.0);
    size_t good = 0, bad = 0;
    if (cfg.kernel)
        for (auto& p : pairs) {
            Diff d;
            const bool same = kernel_pass(*p, d);
            good += same;
            bad += !same;
            printf("K5 PAIR seq=%u entry=%05X h0=%u kind=%u ok=%d kind_kernel=%u fallbacks=%llu bail=%05X ctx_bytes=%zu ls_bytes=%zu dma_bad=%zu ref_dma=%zu marks=%zu mark_bad=%zu noise=%zu\n",
                   p->seq, p->entry, p->h0, p->ref.returned ? MOTORSTORM_PVS_EXIT_RETURN : 0, same ? 1 : 0, d.kind, (unsigned long long)d.fallbacks, d.bail,
                   d.ctx_bytes, d.ls_bytes, d.dma_bad, p->ref.dma.size(), d.marks, d.mark_bad, d.noise);
        }
    pair_total += pairs.size();
    if (cfg.capture && !cfg.pairs_out.empty()) write_pairs(cfg.pairs_out, job);
    printf("K5 JOB seq=%u ok=%d pairs=%zu good=%zu bad=%zu ms=%.3f\n", job, ok, pairs.size(), good, bad, ms);
#else
    (void)ok;
    (void)ms;
#endif
    pairs.clear();
    hits.clear();
    cap.on = false;
}

inline void dump(const std::string& folder) {
#if K5_HOOKS
    const auto write = [&](const char* name, const auto& body) {
        const std::string path = folder + "/" + name;
        if (FILE* f = fopen(path.c_str(), "wb")) {
            body(f);
            fclose(f);
        }
    };
    write("frames.txt", [&](FILE* f) {
        for (const auto& [key, r] : frames)
            fprintf(f, "%05X %05X %u %llu %llu %llu %llu %llu %llu\n", (uint32_t)(key & 0xfffffu), (uint32_t)((key >> 20) & 0xfffffu),
                    (uint32_t)(key >> 40), (unsigned long long)r.n, (unsigned long long)r.incl, (unsigned long long)r.self,
                    (unsigned long long)r.leaf, (unsigned long long)r.pm, (unsigned long long)r.dma);
    });
    write("fn.txt", [&](FILE* f) {
        for (const auto& [a, r] : fns)
            fprintf(f, "%05X %llu %llu %llu\n", a, (unsigned long long)r.n, (unsigned long long)r.self, (unsigned long long)r.pm);
    });
    write("edges.txt", [&](FILE* f) {
        for (const auto& [k, n] : edges) fprintf(f, "%s %u\n", k.c_str(), n);
    });
    write("sum.txt", [&](FILE* f) {
        fprintf(f, "jobs %u ok %u ms1000 %llu pairs %llu\n", jobs, jobs_ok, (unsigned long long)ms1000, (unsigned long long)pair_total);
    });
#else
    (void)folder;
#endif
}

/* Bench of one job from its first pair: the pair starts at the first dispatch of the entry, so
   it holds the whole code of the entry. Sides: 0 lifted, 1 kernel. The float scope is on both
   sides. The order of the sides changes with every pass and from job to job. */
inline void bench_job(uint32_t job) {
#if K5_ADAPTER && !K5_HOOKS
    const auto list = read_pairs(cfg.pairs_in, job);
    if (list.empty()) {
        printf("K5 BENCH seq=%u error=no_pairs\n", job);
        return;
    }
    const Pair& p = *list[0];
    spu_context* c = oracle_context();
    void (*fn)(spu_context*) = spu_lifted_lookup(c, p.entry);
    if (!fn) {
        printf("K5 BENCH seq=%u error=no_entry\n", job);
        return;
    }
    for (uint32_t i = 0; i < cfg.passes; ++i) {
        const int first = (int)((i + job) & 1u);
        uint64_t sum[2] = {0, 0}, falls[2] = {0, 0};
        for (int k = 0; k != 2; ++k) {
            const int side = first ^ k;
            restore(c, p);
            pass = 1;
            motorstorm_pvs_set_mode(side ? MOTORSTORM_PVS_NATIVE : MOTORSTORM_PVS_REFERENCE);
            uint64_t c0[7], c1[7]; /* calls, kernel runs, comparisons, fallbacks, stops, mismatches, shadow stops */
            motorstorm_pvs_counters(c0);
            c->pc = p.entry;
            const uint64_t scope = spu_sf_simd_enter();
            const uint64_t t0 = ticks();
            spu_run_with_halt(p2_entry, c);
            const uint64_t t1 = ticks();
            spu_sf_simd_leave(scope);
            pass = 0;
            motorstorm_pvs_counters(c1);
            sum[side] = t1 - t0;
            falls[side] = c1[3] - c0[3];
        }
        printf("K5 BENCH seq=%u entry=%05X pass=%u lifted=%llu kernel=%llu lifted_fallbacks=%llu kernel_fallbacks=%llu status=%X\n", job,
               p.entry, i, (unsigned long long)sum[0], (unsigned long long)sum[1], (unsigned long long)falls[0],
               (unsigned long long)falls[1], (unsigned)c->status);
    }
#else
    (void)job;
#endif
}

} // namespace k5

#if K5_HOOKS
extern "C" void p5_enter(spu_context* ctx, uint32_t a) {
    /* A mark: lifted code that the kernel does not hold is dispatched. */
    if (k5::sink && k5::block_kind(a) != 1) k5::mark(*ctx, k5::sink->marks);
    if (k5::cap.on && k5::block_kind(a) != 1) k5::mark(*ctx, k5::cap.marks);
    if (k5::pass) return;
#if K5_HOOKS && K5_ADAPTER
    if (k5::trace && !k5::pass) k5::step(*ctx, a);
#endif
    const uint64_t now = k5::ticks();
    bool plain = false; /* the bracket of the top frame ran no lifted block of this unit before this one */
    uint64_t bstart = 0;
    if (!k5::stack.empty()) {
        const k5::Frame& top = k5::stack.back();
        plain = !top.bchild && k5::last == top.bstart;
        bstart = top.bstart;
    }
    k5::charge(now);
    const uint32_t h = ctx->host_depth, ret = ctx->drain_ret_pc & k5::kMask;
    bool again = false;
    if (k5::stack.empty()) {
        k5::open(a, ret, h, now);
    } else {
        k5::Frame& top = k5::stack.back();
        if (h > top.h || (h == top.h && ret != top.ret)) {
            if (plain) k5::service(now, bstart);
            top.bchild = 1; /* the bracket of this frame called into the job image */
            k5::open(a, ret, h, now);
        } else if (a != top.cur && k5::is_mark(a)) {
            k5::close(now); /* a marked entry splits the frame */
            k5::open(a, ret, h, now);
        } else {
            /* The wrapper of the bound entry calls the lifted original: the same frame goes on. */
            again = a == top.cur && top.entry == a;
            top.cur = a;
            top.leaf_on = k5::block_kind(a) != 1;
        }
    }
    if (!again) ++k5::fns[a].n;
    k5::pair_enter(ctx, a);
    k5::last = now;
}

extern "C" void p5_call(spu_context* ctx, uint32_t target, uint32_t ret) {
    if (k5::pass || k5::stack.empty()) return;
    const uint64_t now = k5::ticks();
    k5::charge(now);
    k5::Frame& top = k5::stack.back();
    top.bstart = now;
    top.bchild = 0;
    char key[64];
    snprintf(key, sizeof key, "%05X>%05X %05X", top.cur, target, ret);
    ++k5::edges[key];
    k5::last = now;
    (void)ctx;
}

extern "C" void p5_after(spu_context* ctx, uint32_t callee, uint32_t ret) {
    if (k5::pass || k5::stack.empty()) return;
    const uint64_t now = k5::ticks();
    const bool plain = !k5::stack.back().bchild && k5::last == k5::stack.back().bstart;
    const uint64_t bstart = k5::stack.back().bstart;
    k5::charge(now);
    if (plain) k5::service(now, bstart); /* lifted code of another unit: the policy module */
    while (k5::stack.size() > 1) {
        const k5::Frame& top = k5::stack.back();
        const k5::Frame& below = k5::stack[k5::stack.size() - 2];
        if (top.h > below.h || (top.h == below.h && top.ret != below.ret))
            k5::close(now); /* the frames of the bracket end here */
        else
            break;
    }
    (void)bstart;
    k5::last = now;
    (void)ctx;
    (void)callee;
    (void)ret;
}

extern "C" void p5_ret(spu_context* ctx, uint32_t n) {
    if (k5::sink && ctx->host_depth == k5::sink->h0) k5::finish(*k5::sink, *ctx, n, false);
    if (k5::pass) return;
    const uint64_t now = k5::ticks();
    k5::charge(now);
    k5::pair_ret(ctx, n);
}

/* The bound entry of the kernel returns: the wrapper of the kernel, or the lifted original that
   the wrapper called. In the lifted job pass this hook charges the time and closes the capture
   of the pair check. A kernel pass closes its own result (kernel_pass). */
extern "C" void p5_back(spu_context* ctx) {
    if (k5::pass) return;
    const uint64_t now = k5::ticks();
    k5::charge(now);
    k5::pair_ret(ctx, 0);
}
#endif

#if K5_HOOKS
extern "C" u128 spu_rdch(spu_context* ctx, uint32_t channel); /* spu_channels.c is C */

/* The decrementer of the pair check. SPU_RdDec of the runtime reads the host clock: the lifted
   path and the kernel path run in different times and read different values. The instrumented
   lifted unit calls this function for each read of SPU_RdDec. With --kernel the clock goes down
   a fixed step at each read (2 ms at 79.8 MHz). Without --kernel the engine keeps the clock of
   the runtime. */
#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wreturn-type-c-linkage" /* the lifted unit is C and returns u128 in the same way */
extern "C" u128 p5_rddec(spu_context* ctx) {
    if (!k5::cfg.kernel) return spu_rdch(ctx, SPU_RdDec);
    return spu_make_preferred_u32(ctx->decrementer - (79800000u / 500u) * ++k5::dec_reads);
}
#pragma clang diagnostic pop
#endif
