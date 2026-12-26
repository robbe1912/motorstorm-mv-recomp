/* Native entry of Technique::BindVaryingParams (0x7B9A08).
 *
 * The lifted function reads the two stream records of the technique. For each
 * element of the binding vector of a stream it calls StreamFormat::
 * SetVertexAttribute (0x7B788C). Then it copies two words of each record. At
 * the end it calls SetVertexAttribFrequencyMode (0xC8CA20) with the mask of
 * the frequency flags.
 *
 * The native entry keeps four rules.
 *  - Each access goes through the lean gate of the lifted code (ppu_fm_read8,
 *    ppu_fm_read32, ppu_fm_write32). The entry makes no range test and no
 *    call of vm_cpu_read_sync.
 *  - A fallback happens only at the entry, before the first write, when the
 *    mode is 0 or when a global fast-memory diagnostic or spin detector is on
 *    (ppu_fm_slow or ppu_fm_spin_det). Every other page (including the alias
 *    window [0x45000000, 0x50000000), route-bit pages, coherent pages, and
 *    alias pages) goes through the per-access lean gate ppu_fm_read8,
 *    ppu_fm_read32, and ppu_fm_write32, as in the lifted code.
 *  - The functions with side effects stay lifted. SetVertexAttributeInternal
 *    (0xC7DFE0) and SetVertexAttribFrequencyMode (0xC8CA20) run through the
 *    guest call path of their import stubs: the TOC of the stub, the lifted
 *    return address in LR, then the drain of the trampoline. The stubs keep
 *    r2 in the guest stack. The native entry keeps it in a host variable.
 *    InvalidatePostTransformCache (0xC8D710) is inline code of the lifted
 *    function: each command writes payload, advances the command pointer, then
 *    writes its opcode, and delegates its reserve path to func_00C8D710.
 *  - After each lifted call the entry reads the guest pointers again, as the
 *    lifted function does. The epilogue sets r0 and lr to the caller LR, as
 *    the lifted epilogue does.
 *
 * MS_NATIVE_BIND_VARYING selects the mode. Without a value, or with 0, the
 * lifted function runs. With 1 the native entry runs and counts calls whose
 * command buffer write pointer advances past shadow_cap as overflow while
 * keeping the native result. With shadow the lifted function runs once on live
 * guest memory, then the native candidate runs on isolated host storage with
 * thread-private stack scratch and zero writes to live shared memory. Each
 * command buffer captures a bounded window of min(limit - pointer, shadow_cap)
 * bytes. Calls with diagnostic routes, invalid metadata, unsafe stack scratch,
 * aliased or overlapping shadow regions, changed post-call metadata, writes
 * past the captured window, or isolated replay stops count as fallbacks under
 * their reason counter and keep the lifted result without replaying live
 * memory.
 */
#ifdef MOTORSTORM_BIND_VARYING_FIXTURE
#include "native_bind_varying_api.h"
#else
#include "ppu_recomp.h"
#endif
#include <atomic>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <memory>
#include <stdexcept>

void game_original_bind_varying(ppu_context*);
void func_00C7DFE0(ppu_context*);  // GcContext::SetVertexAttributeInternal
void func_00C8D710(ppu_context*);  // CommandContext::InvalidatePostTransformCache
void func_00C8CA20(ppu_context*);  // CommandContext::SetVertexAttribFrequencyMode

extern "C" PPU_THREAD_LOCAL void (*g_trampoline_fn)(void*);

namespace {
constexpr std::uint64_t import_toc_delta = 0xFA68;  // the import stubs add 0x10000 - 1432
constexpr std::uint32_t shadow_cap = 64u * 1024u;   // bytes of the command buffer of the shadow mode
constexpr std::uint32_t record_bytes = 0x20;        // the two stream records, with the copy targets
constexpr std::uint32_t record_offset = 0x2A4;      // first stream record above render + 0x10
constexpr std::uint32_t invalid_opcode = 0x00041714u;  // InvalidatePostTransformCache command
constexpr std::uint32_t shadow_stack_reserve = 0x120u;  // thread stack bytes below r1 for shadow callee scratch
constexpr std::uint32_t shadow_stack_above = 0x18u;     // caller linkage save area above r1

enum class Mode { off, native, shadow };
const char* const mode_text[] = {"0", "1", "shadow"};

enum class Reason : std::uint8_t {
    none = 0,
    off,
    diag,
    meta,
    stack,
    alias,
    overlap,
    post,
    shadow_overflow,
    stop,
    count
};

struct State;
State& state();

struct State {
    Mode mode = Mode::off;
    std::atomic<std::uint64_t> completed{0}, compared{0}, mismatches{0}, fallbacks{0}, overflow{0};
    std::atomic<std::uint64_t> reasons[static_cast<std::size_t>(Reason::count)]{};

    State() {
        const char* value = std::getenv("MS_NATIVE_BIND_VARYING");
        mode = Mode::native;
        if (!value || !std::strcmp(value, "0")) mode = Mode::off;
        else if (!std::strcmp(value, "1")) mode = Mode::native;
        else if (!std::strcmp(value, "shadow")) mode = Mode::shadow;
        else throw std::invalid_argument("MS_NATIVE_BIND_VARYING must be 0, 1 or shadow");
        std::atexit(report);
        std::fprintf(stderr, "[native-bind-varying] enabled=%s\n", mode_text[static_cast<int>(mode)]);
    }

    /* The counter line comes at the first call and at each power of two of the
     * call count. A bounded run ends with a terminate, so the line at exit
     * alone does not show the counts. */
    void account(Reason reason, bool was_compared, bool differs, bool mode1_overflow = false) {
        if (reason != Reason::none) {
            fallbacks.fetch_add(1, std::memory_order_relaxed);
            reasons[static_cast<std::size_t>(reason)].fetch_add(1, std::memory_order_relaxed);
        }
        if (was_compared) compared.fetch_add(1, std::memory_order_relaxed);
        if (differs) mismatches.fetch_add(1, std::memory_order_relaxed);
        if (mode1_overflow) overflow.fetch_add(1, std::memory_order_relaxed);
        const std::uint64_t calls = completed.fetch_add(1, std::memory_order_relaxed) + 1;
        if ((calls & (calls - 1)) == 0) report();
    }

    static void report() {
        const State& current = state();
        const auto reason_of = [&](Reason r) {
            return static_cast<unsigned long long>(current.reasons[static_cast<std::size_t>(r)].load());
        };
        std::fprintf(stderr,
            "[native-bind-varying] completed=%llu compared=%llu mismatches=%llu fallbacks=%llu overflow=%llu"
            " roff=%llu rdiag=%llu rmeta=%llu rstack=%llu ralias=%llu roverlap=%llu rpost=%llu"
            " rshadow_overflow=%llu rstop=%llu\n",
            static_cast<unsigned long long>(current.completed.load()),
            static_cast<unsigned long long>(current.compared.load()),
            static_cast<unsigned long long>(current.mismatches.load()),
            static_cast<unsigned long long>(current.fallbacks.load()),
            static_cast<unsigned long long>(current.overflow.load()),
            reason_of(Reason::off),
            reason_of(Reason::diag),
            reason_of(Reason::meta),
            reason_of(Reason::stack),
            reason_of(Reason::alias),
            reason_of(Reason::overlap),
            reason_of(Reason::post),
            reason_of(Reason::shadow_overflow),
            reason_of(Reason::stop));
    }
};
State& state() { static State value; return value; }

unsigned char page_kind(std::uint32_t page) {
#if PPU_FM4
    return ppu_fm_page(page);
#else
    return ppu_fm_kind[page];
#endif
}

struct Range {
    std::uint32_t base;
    std::uint32_t bytes;
};

bool valid_range(Range range) {
    return range.bytes != 0
        && static_cast<std::uint64_t>(range.base) + range.bytes <= 0x100000000ull;
}

bool overlaps(Range a, Range b) {
    const std::uint64_t a_end = static_cast<std::uint64_t>(a.base) + a.bytes;
    const std::uint64_t b_end = static_cast<std::uint64_t>(b.base) + b.bytes;
    return a.base < b_end && b.base < a_end;
}

bool range_has_alias(Range range) {
#if PPU_FM4
    const std::uint32_t first = range.base >> PPU_FM_PAGE_SHIFT;
    const std::uint32_t last = (range.base + range.bytes - 1u) >> PPU_FM_PAGE_SHIFT;
    for (std::uint32_t page = first; page <= last; ++page) {
        const unsigned char kind = page_kind(page);
        if (kind & PPU_FM_K_ALIAS) return true;
        /* A MIXED or transitioning page in the LV1 dual-mapping window
         * [0x45000000, 0x50000000) carries READ/WRITE route bits without
         * PPU_FM_K_ALIAS. Reject it as a possible alias. */
        const std::uint32_t page_ea = page << PPU_FM_PAGE_SHIFT;
        if (page_ea >= 0x45000000u && page_ea < 0x50000000u
            && (kind & (PPU_FM_K_READ | PPU_FM_K_WRITE)))
            return true;
    }
    return false;
#else
    /* Before PPU_FM4, ppu_fm_kind does not define PPU_FM_K_ALIAS. Reject any
     * shadow range touching the LV1 dual-mapping window [0x45000000, 0x50000000). */
    return range.base < 0x50000000u
        && static_cast<std::uint64_t>(range.base) + range.bytes > 0x45000000ull;
#endif
}

/* True when a private stack scratch range holds temporary callee command bytes
 * with zero out-of-line routes, coherency notifications, or bounds checks. */
bool plain_private_range(Range range) {
    if (!valid_range(range)) return false;
    if (range.base < 0x10000u) return false;
    const std::uint64_t end = static_cast<std::uint64_t>(range.base) + range.bytes;
    if (end > 0xE0000000ull) return false;
    if (ppu_vm_size && end > ppu_vm_size) return false;
    const std::uint32_t first = range.base >> PPU_FM_PAGE_SHIFT;
    const std::uint32_t last = (range.base + range.bytes - 1u) >> PPU_FM_PAGE_SHIFT;
    for (std::uint32_t page = first; page <= last; ++page)
        if (page_kind(page) != 0) return false;
    if (g_spu_coh_armed) {
        const std::uint32_t first_line = range.base >> PPU_FM_COH_LINE_SHIFT;
        const std::uint32_t last_line = (range.base + range.bytes - 1u) >> PPU_FM_COH_LINE_SHIFT;
        for (std::uint32_t line = first_line; line <= last_line; ++line)
            if (spu_coh_bitmap_test(line << PPU_FM_COH_LINE_SHIFT)) return false;
    }
    return true;
}

/* The shadow mode keeps private thread-local snapshots of one call: pre-call
 * bytes, lifted post-call bytes, and isolated candidate bytes. */
struct Buffer {
    std::unique_ptr<std::uint8_t[]> before{new std::uint8_t[shadow_cap]};
    std::unique_ptr<std::uint8_t[]> after{new std::uint8_t[shadow_cap]};
    std::unique_ptr<std::uint8_t[]> candidate{new std::uint8_t[shadow_cap]};
    std::uint32_t context = 0;
    std::uint32_t pointer = 0;
    std::uint32_t limit = 0;
    std::uint32_t bytes = 0;
    std::uint32_t lifted_pointer = 0;
    std::uint32_t cursor = 0;
};
struct Shadow {
    Buffer main, last;
    std::uint8_t records_before[record_bytes]{};
    std::uint8_t records_after[record_bytes]{};
    std::uint8_t records_candidate[record_bytes]{};
};
Shadow& shadow() {
    thread_local Shadow value;
    return value;
}

/* Guest bytes to a host buffer. The buffer keeps big-endian guest order. */
void copy_in(std::uint32_t ea, std::uint32_t bytes, std::uint8_t* out) {
    std::uint32_t done = 0;
    for (; done + 4u <= bytes; done += 4u) {
        const std::uint32_t word = ppu_fm_read32(ea + done);
        out[done] = static_cast<std::uint8_t>(word >> 24);
        out[done + 1] = static_cast<std::uint8_t>(word >> 16);
        out[done + 2] = static_cast<std::uint8_t>(word >> 8);
        out[done + 3] = static_cast<std::uint8_t>(word);
    }
    for (; done < bytes; ++done) out[done] = ppu_fm_read8(ea + done);
}

/* Live guest memory backend for mode 1. Every access goes through the lean
 * gate of ppu_fastmem.h with zero shadow overhead. */
struct LiveMemory {
    static constexpr bool isolated = false;

    std::uint8_t read8(std::uint64_t ea) const { return ppu_fm_read8(ea); }
    std::uint32_t read32(std::uint64_t ea) const { return ppu_fm_read32(ea); }
    void write32(std::uint64_t ea, std::uint32_t value) const { ppu_fm_write32(ea, value); }

    /* Call a lifted command emitter through its import stub guest path. */
    void call_emitter(ppu_context* ctx, std::uint64_t toc, std::uint32_t commands,
                      std::uint32_t /*command_count*/, std::uint64_t back,
                      void (*target)(ppu_context*), bool& /*stopped*/) const {
        ctx->gpr[3] = commands;
        ctx->gpr[2] = toc + import_toc_delta;
        ctx->lr = back;
        target(ctx);
        while (g_trampoline_fn) {
            void (*next)(void*) = g_trampoline_fn;
            g_trampoline_fn = nullptr;
            next(ctx);
        }
        ctx->gpr[2] = toc;
    }
};

/* Isolated shadow backend. Writes stay in host candidate buffers and in the
 * calling thread's validated plain stack scratch; live shared memory is never
 * modified or rolled back. */
struct ShadowMemory {
    static constexpr bool isolated = true;

    Shadow* saved;
    bool separate_last;
    std::uint32_t records_ea;
    std::uint32_t scratch_ctx;
    std::uint32_t scratch_buf;
    std::uint32_t call_sp;
    std::uint64_t entry_sp;
    mutable bool stopped_flag = false;

    Buffer* buffer_for_context(std::uint32_t commands) const {
        if (commands == saved->main.context) return &saved->main;
        if (separate_last && commands == saved->last.context) return &saved->last;
        return nullptr;
    }

    static std::uint32_t load_be32(const std::uint8_t* p) {
        return static_cast<std::uint32_t>(p[0]) << 24 | static_cast<std::uint32_t>(p[1]) << 16
            | static_cast<std::uint32_t>(p[2]) << 8 | static_cast<std::uint32_t>(p[3]);
    }

    static void store_be32(std::uint8_t* p, std::uint32_t value) {
        p[0] = static_cast<std::uint8_t>(value >> 24);
        p[1] = static_cast<std::uint8_t>(value >> 16);
        p[2] = static_cast<std::uint8_t>(value >> 8);
        p[3] = static_cast<std::uint8_t>(value);
    }

    bool read_private_byte(std::uint32_t ea, std::uint8_t& out) const {
        if (ea >= records_ea && ea - records_ea < record_bytes) {
            out = saved->records_candidate[ea - records_ea];
            return true;
        }
        const auto from_buffer = [&](const Buffer& buf) {
            if (ea >= buf.pointer && ea - buf.pointer < buf.bytes) {
                out = buf.candidate[ea - buf.pointer];
                return true;
            }
            if (ea >= buf.context + 4u && ea - (buf.context + 4u) < 4u) {
                const std::uint32_t shift = (3u - (ea - (buf.context + 4u))) * 8u;
                out = static_cast<std::uint8_t>(buf.limit >> shift);
                return true;
            }
            if (ea >= buf.context + 8u && ea - (buf.context + 8u) < 4u) {
                const std::uint32_t shift = (3u - (ea - (buf.context + 8u))) * 8u;
                out = static_cast<std::uint8_t>(buf.cursor >> shift);
                return true;
            }
            return false;
        };
        return from_buffer(saved->main) || (separate_last && from_buffer(saved->last));
    }

    std::uint8_t read8(std::uint64_t a) const {
        std::uint8_t value = 0;
        if (read_private_byte(static_cast<std::uint32_t>(a), value)) return value;
        return ppu_fm_read8(a);
    }

    std::uint32_t read32(std::uint64_t a) const {
        const std::uint32_t ea = static_cast<std::uint32_t>(a);
        if (ea >= records_ea && ea - records_ea + 4u <= record_bytes)
            return load_be32(saved->records_candidate + (ea - records_ea));
        if (ea == saved->main.context + 8u) return saved->main.cursor;
        if (ea == saved->main.context + 4u) return saved->main.limit;
        if (separate_last) {
            if (ea == saved->last.context + 8u) return saved->last.cursor;
            if (ea == saved->last.context + 4u) return saved->last.limit;
        }
        if (ea >= saved->main.pointer
            && static_cast<std::uint64_t>(ea - saved->main.pointer) + 4u <= saved->main.bytes)
            return load_be32(saved->main.candidate.get() + (ea - saved->main.pointer));
        if (separate_last && ea >= saved->last.pointer
            && static_cast<std::uint64_t>(ea - saved->last.pointer) + 4u <= saved->last.bytes)
            return load_be32(saved->last.candidate.get() + (ea - saved->last.pointer));
        std::uint8_t bytes[4]{};
        bool hit = false;
        for (std::uint32_t i = 0; i != 4u; ++i)
            if (read_private_byte(ea + i, bytes[i])) hit = true;
        if (hit) {
            for (std::uint32_t i = 0; i != 4u; ++i)
                if (!read_private_byte(ea + i, bytes[i])) bytes[i] = ppu_fm_read8(a + i);
            return load_be32(bytes);
        }
        return ppu_fm_read32(a);
    }

    void write32(std::uint64_t a, std::uint32_t value) const {
        const std::uint32_t ea = static_cast<std::uint32_t>(a);
        if (ea >= records_ea && ea - records_ea + 4u <= record_bytes) {
            store_be32(saved->records_candidate + (ea - records_ea), value);
            return;
        }
        if (ea == saved->main.context + 8u) { saved->main.cursor = value; return; }
        if (separate_last && ea == saved->last.context + 8u) { saved->last.cursor = value; return; }
        if (ea >= saved->main.pointer
            && static_cast<std::uint64_t>(ea - saved->main.pointer) + 4u <= saved->main.bytes) {
            store_be32(saved->main.candidate.get() + (ea - saved->main.pointer), value);
            return;
        }
        if (separate_last && ea >= saved->last.pointer
            && static_cast<std::uint64_t>(ea - saved->last.pointer) + 4u <= saved->last.bytes) {
            store_be32(saved->last.candidate.get() + (ea - saved->last.pointer), value);
            return;
        }
        stopped_flag = true;
    }

    /* Emit commands through the lifted callee into the thread-private stack
     * scratch context, then copy the emitted bytes into the host candidate
     * buffer. Live command contexts and buffers are never written. */
    void call_emitter(ppu_context* ctx, std::uint64_t toc, std::uint32_t commands,
                      std::uint32_t command_count, std::uint64_t back,
                      void (*target)(ppu_context*), bool& stopped) const {
        Buffer* buf = buffer_for_context(commands);
        const std::uint32_t bytes = 8u * command_count;
        if (!buf || static_cast<std::uint64_t>(buf->cursor) + bytes > buf->limit
            || buf->cursor < buf->pointer
            || static_cast<std::uint64_t>(buf->cursor - buf->pointer) + bytes > buf->bytes) {
            stopped = true;
            return;
        }
        /* Match the exact-fit vs strict-room CR0 result of the live buffer. */
        const bool exact_fit = static_cast<std::uint64_t>(buf->cursor) + bytes == buf->limit;
        const std::uint32_t scratch_limit = scratch_buf + (exact_fit ? bytes : bytes + 8u);
        ppu_fm_write32(scratch_ctx + 4u, scratch_limit);
        ppu_fm_write32(scratch_ctx + 8u, scratch_buf);
        ctx->gpr[1] = call_sp;
        ctx->gpr[3] = scratch_ctx;
        ctx->gpr[2] = toc + import_toc_delta;
        ctx->lr = back;
        target(ctx);
        while (g_trampoline_fn) {
            void (*next)(void*) = g_trampoline_fn;
            g_trampoline_fn = nullptr;
            next(ctx);
        }
        ctx->gpr[2] = toc;
        ctx->gpr[1] += (entry_sp - call_sp);
        const std::uint32_t written = ppu_fm_read32(scratch_ctx + 8u) - scratch_buf;
        if (written != bytes) {
            stopped = true;
            return;
        }
        const std::uint32_t offset = buf->cursor - buf->pointer;
        for (std::uint32_t i = 0; i != bytes; i += 4u)
            store_be32(buf->candidate.get() + offset + i, ppu_fm_read32(scratch_buf + i));
        buf->cursor += bytes;
    }
};

/* Native epilogue. The lifted epilogue (func_007B9A08, ppu_recomp.cpp_003.cpp:
 * 438946-438949) loads the caller LR into r0 and then writes r0 into lr. */
void finish_native(ppu_context* ctx, std::uint64_t lr) {
    ctx->gpr[0] = lr;
    ctx->lr = lr;
}

/* The body. In mode 1 (`LiveMemory`), every guest memory access runs through
 * ppu_fm_read8, ppu_fm_read32, and ppu_fm_write32. In shadow mode
 * (`ShadowMemory`), writes stay in private host storage and stack scratch, and
 * the body stops before the first command that does not fit. */
template <typename Memory>
struct Body {
    ppu_context* ctx;
    std::uint64_t toc;
    Memory mem;
    bool stopped = false;

    /* srawi. of the lifted function: the count of elements and XER[CA]. */
    std::uint32_t elements(std::int32_t bytes) {
        const std::uint32_t carry = (bytes < 0 && (static_cast<std::uint32_t>(bytes) & 3u)) ? 1u : 0u;
        ctx->xer = (ctx->xer & ~(1u << 29)) | (carry << 29);
        return static_cast<std::uint32_t>(static_cast<std::int64_t>(bytes >> 2) * 0xAAAAAAAB);
    }

    /* InvalidatePostTransformCache (0xC8D710), one command. Preserves the
     * exact lifted store sequence: payload at pointer + 4, pointer advance at
     * commands + 8, then opcode at pointer. */
    void invalidate_one(std::uint32_t commands, std::uint64_t back) {
        const std::uint32_t pointer = mem.read32(commands + 8u);
        const std::uint32_t limit = mem.read32(commands + 4u);
        const std::uint32_t next = pointer + 8u;
        if (static_cast<std::uint64_t>(pointer) + 8u > limit) {
            if constexpr (Memory::isolated) {
                stopped = true;
            } else {
                mem.call_emitter(ctx, toc, commands, 1u, back, func_00C8D710, stopped);
            }
            return;
        }
        mem.write32(pointer + 4u, 0);
        mem.write32(commands + 8u, next);
        mem.write32(pointer, invalid_opcode);
    }

    /* StreamFormat::SetVertexAttribute (0x7B788C). Returns the frequency flag
     * and sets called=true when a lifted callee ran. */
    std::uint32_t attribute(std::uint32_t state, std::uint32_t stream, std::uint32_t slot,
                            std::uint32_t usage, std::uint32_t usage_index, bool& called) {
        /* The state byte of the attribute is at the signed offset usage * 8 +
         * usage index + 0x20. */
        const std::int32_t offset = static_cast<std::int32_t>((usage << 3) + usage_index + 0x20u);
        const std::uint64_t field_at = static_cast<std::uint64_t>(static_cast<std::int64_t>(state) + offset);
        const std::uint32_t field = mem.read8(field_at);
        if (field == 0xFF) {
            called = false;
            return 0;
        }
        const std::uint32_t base = mem.read32(state + 0x70);
        const std::uint32_t records = mem.read32(state + 0x80);
        const std::uint32_t stride = mem.read32(state + 0x78);
        const std::uint32_t commands = mem.read32(toc + 0x6228);
        const std::uint32_t at = base + stream * 8u + 0x2B4u;
        const std::uint32_t record = records + field * 24u;
        const std::uint32_t argument8 = mem.read32(record + 0x10);
        const std::uint32_t buffer = mem.read32(at);
        const std::uint32_t offset_data = mem.read32(at + 4) * stride;
        const std::uint32_t data = buffer + (mem.read32(buffer + 0x4C) << 2) + 0x58u;
        called = true;
        /* The arguments of the lifted call: command context, slot, data, field,
         * data offset, argument 8. */
        ctx->gpr[4] = slot;
        ctx->gpr[5] = data;
        ctx->gpr[6] = field;
        ctx->gpr[7] = offset_data;
        ctx->gpr[8] = argument8;
        mem.call_emitter(ctx, toc, commands, 2u, 0x007B7930, func_00C7DFE0, stopped);
        if (stopped) return 0;
        for (const std::uint64_t back : {0x007B793Cu, 0x007B7948u, 0x007B7954u}) {
            invalidate_one(commands, back);
            if (stopped) return 0;
        }
        const std::uint32_t flag = mem.read32(record + 0xC);
        ctx->gpr[3] = flag;
        return flag;
    }

    /* Technique::BindVaryingParams (0x7B9A08) without stack frame or
     * callee-save spills. */
    void run() {
        const std::uint32_t self = static_cast<std::uint32_t>(ctx->gpr[3]);
        const std::uint32_t varying = self + 0xDCu;
        const std::uint32_t render = mem.read32(ctx->gpr[3] + 0x20) + 0x10u;
        std::uint32_t mask = 0;
        for (std::uint32_t stream = 0; stream != 2; ++stream) {
            const std::uint32_t record = render + stream * 8u + record_offset;
            const std::uint32_t object = mem.read32(record);
            if (object) {
                std::uint32_t begin = mem.read32(varying + 4);
                const std::uint32_t state = mem.read32(object + 0x54);
                if (begin) {
                    const std::int32_t bytes = static_cast<std::int32_t>(mem.read32(varying + 8) - begin);
                    const std::uint32_t count = elements(bytes);
                    for (std::uint32_t element = 0; element != count; ++element) {
                        const std::uint32_t entry = begin + element * 12u;
                        const std::uint32_t descriptor = mem.read32(entry + 8);
                        const std::uint32_t slot = mem.read32(entry + 4);
                        const std::uint32_t usage_index = mem.read32(descriptor + 0x3C);
                        const std::uint32_t usage = mem.read32(descriptor + 0x38);
                        bool called = false;
                        const std::uint32_t flag = attribute(state, stream, slot, usage, usage_index, called);
                        if (stopped) return;
                        if (called) {
                            /* The lifted call can change the binding vector:
                             * re-read begin and the slot word after the call. */
                            begin = mem.read32(varying + 4);
                            const std::uint32_t bits = mem.read32(begin + element * 12u + 4);
                            mask |= (bits & 0x20u) ? 0u : (flag << (bits & 0x1Fu));
                        }
                    }
                }
            }
            const std::uint32_t word4 = mem.read32(record + 4);
            const std::uint32_t word0 = mem.read32(record);
            mem.write32(record + 0x14, word4);
            mem.write32(record + 0x10, word0);
        }
        const std::uint32_t commands = mem.read32(toc + 0x6268);
        ctx->gpr[4] = mask;
        mem.call_emitter(ctx, toc, commands, 1u, 0x007B9AF0, func_00C8CA20, stopped);
    }
};

/* Observable-state contract of Technique::BindVaryingParams (func_007B9A08).
 *  - r0: compared. The lifted epilogue (ppu_recomp.cpp_003.cpp:438946-438949)
 *    loads the caller LR into r0 before restoring lr; finish_native sets r0
 *    and lr to the same caller LR.
 *  - r1, r2, r13 to r31: compared (stack pointer, TOC, non-volatile GPRs).
 *  - r3 to r12: not compared. BindVaryingParams returns void, and the PS3
 *    PPC64 ABI defines r3 to r12 as volatile scratch registers. The lifted
 *    binary has two direct call sites, both in func_007BD740
 *    (evo::renderer::Technique::Start, ppu_recomp.cpp_003.cpp):
 *      * loc_007BDAFC (line 443507) jumps to loc_007BD7C8 (line 443287), which
 *        overwrites r3 (line 443288) and CR0 (line 443289), then overwrites
 *        r9, r11, r0, ctr, and lr (lines 443291-443297) or jumps to
 *        loc_007BD7F4 (line 443299) and overwrites r0, r9, r3 to r5, r10, and
 *        r11 without reading prior r3 to r12.
 *      * loc_007BDB04 (line 443511) jumps to loc_007BD9C0 (line 443423), which
 *        overwrites r0 (line 443424), CR0 (line 443425), r9, and r3 (lines
 *        443429, 443432) or jumps to loc_007BDA0C (line 443443) and overwrites
 *        r4, r3, r0, and r9 without reading prior r3 to r12.
 *    In isolated shadow mode, func_00C8CA20 also runs against the private
 *    stack scratch context, so r3, r9, r11, and r12 hold scratch addresses.
 *  - lr: compared directly without masking; finish_native restores entry LR.
 *  - ctr: compared (no-reserve execution never modifies CTR).
 *  - xer: compared (XER[CA] records the element-count shift; other bits stay).
 *  - cr: compared (CR0 matches the final command compare; CR1 to CR7 stay).
 *  - fpr[0..31], vr[0..31], fpscr, vscr: compared bit-for-bit via memcmp for
 *    FPRs and VRs so NaN payloads and signed zeros match.
 *  - cia, thread_id, reserve_addr, reserve_value, reserve_valid: compared
 *    (untouched on the no-reserve path). */
bool same_contract(const ppu_context& left, const ppu_context& right) {
    if (left.gpr[0] != right.gpr[0] || left.gpr[1] != right.gpr[1] || left.gpr[2] != right.gpr[2]
        || left.lr != right.lr || left.ctr != right.ctr || left.xer != right.xer || left.cr != right.cr
        || left.fpscr != right.fpscr || left.vscr != right.vscr
        || left.cia != right.cia || left.thread_id != right.thread_id
        || left.reserve_addr != right.reserve_addr || left.reserve_value != right.reserve_value
        || left.reserve_valid != right.reserve_valid)
        return false;
    for (std::uint32_t r = 13; r != 32; ++r)
        if (left.gpr[r] != right.gpr[r]) return false;
    if (std::memcmp(left.fpr, right.fpr, sizeof left.fpr) != 0) return false;
    if (std::memcmp(left.vr, right.vr, sizeof left.vr) != 0) return false;
    return true;
}

struct Outcome { Reason reason; bool mismatch; };

/* Read the pre-call context word, write pointer, and limit. Reject wraps and
 * inverted pointers, and clamp the captured window to shadow_cap. An empty
 * suffix leaves bytes == 0 and fails valid_range. */
bool keep_buffer_meta(Buffer& buffer, std::uint32_t word) {
    buffer.context = ppu_fm_read32(word);
    if (buffer.context > 0xFFFFFFF4u) return false;
    buffer.pointer = ppu_fm_read32(buffer.context + 8u);
    buffer.limit = ppu_fm_read32(buffer.context + 4u);
    if (buffer.pointer > buffer.limit) return false;
    const std::uint32_t room = buffer.limit - buffer.pointer;
    buffer.bytes = room <= shadow_cap ? room : shadow_cap;
    return true;
}

bool buffer_overflowed(std::uint32_t context, std::uint32_t before, std::uint32_t before_limit) {
    if (context > 0xFFFFFFF4u) return false;
    const std::uint32_t after_limit = ppu_fm_read32(context + 4u);
    const std::uint32_t after = ppu_fm_read32(context + 8u);
    return after_limit == before_limit && after >= before && after - before > shadow_cap;
}

/* Verify that a reserve handler did not replace the buffer limit or move the
 * write pointer outside the pre-call suffix. */
bool buffer_metadata_unchanged(Buffer& buffer) {
    const std::uint32_t limit = ppu_fm_read32(buffer.context + 4u);
    const std::uint32_t pointer = ppu_fm_read32(buffer.context + 8u);
    if (limit != buffer.limit) return false;
    if (pointer < buffer.pointer || pointer > buffer.limit) return false;
    if (((pointer - buffer.pointer) & 7u) != 0u) return false;
    buffer.lifted_pointer = pointer;
    return true;
}

void copy_after(Buffer& buffer) {
    copy_in(buffer.pointer, buffer.bytes, buffer.after.get());
}

/* Shadow proof. The lifted function runs once on live guest memory and its
 * result is never rolled back or rewritten. If pre-call regions are disjoint,
 * unaliased, within shadow_cap, and the thread stack scratch is plain, and if
 * post-call metadata shows no reserve replacement, the native candidate runs
 * against isolated host storage and compares with the lifted result. */
Outcome run_shadow(ppu_context* ctx) {
    if (ppu_fm_slow || ppu_fm_spin_det) {
        game_original_bind_varying(ctx);
        return {Reason::diag, false};
    }
    const ppu_context entry = *ctx;
    const std::uint64_t toc = entry.gpr[2];
    const std::uint32_t self = static_cast<std::uint32_t>(entry.gpr[3]);
    const std::uint32_t varying = self + 0xDCu;
    const std::uint32_t render = ppu_fm_read32(self + 0x20u) + 0x10u;
    const std::uint32_t main_ctx_ea = static_cast<std::uint32_t>(toc + 0x6228u);
    const std::uint32_t last_ctx_ea = static_cast<std::uint32_t>(toc + 0x6268u);
    const std::uint32_t varying_begin = ppu_fm_read32(varying + 4u);
    const std::uint32_t varying_end = ppu_fm_read32(varying + 8u);
    Shadow& saved = shadow();

    Reason reject = Reason::none;
    if (render > 0xFFFFFFFFu - record_offset - record_bytes
        || !keep_buffer_meta(saved.main, main_ctx_ea)) {
        reject = Reason::meta;
    }
    const std::uint32_t last_context_val = ppu_fm_read32(last_ctx_ea);
    const bool separate_last = reject == Reason::none && saved.main.context != last_context_val;
    if (separate_last && !keep_buffer_meta(saved.last, last_ctx_ea)) {
        reject = Reason::meta;
    }

    std::uint32_t scratch_ctx = 0;
    std::uint32_t scratch_buf = 0;
    std::uint32_t call_sp = 0;
    Range stack_range{0, 0};
    if (reject == Reason::none) {
        if (entry.gpr[1] < shadow_stack_reserve || entry.gpr[1] > 0x100000000ull - shadow_stack_above) {
            reject = Reason::stack;
        } else {
            const std::uint32_t sp = static_cast<std::uint32_t>(entry.gpr[1]);
            const std::uint32_t scratch_base = (sp - 0x40u) & ~0xFu;
            scratch_ctx = scratch_base;
            scratch_buf = scratch_base + 0x10u;
            call_sp = scratch_base - 0x20u;
            const std::uint32_t stack_lo = call_sp - 0xB0u;
            stack_range = Range{stack_lo, sp + shadow_stack_above - stack_lo};
            if (!plain_private_range(stack_range)
                || overlaps(stack_range, Range{self, 0x100u})
                || overlaps(stack_range, Range{main_ctx_ea, 4u})
                || overlaps(stack_range, Range{last_ctx_ea, 4u})) {
                reject = Reason::stack;
            }
        }
    }

    const Range records_range{render + record_offset, record_bytes};
    if (reject == Reason::none) {
        Range regions[6] = {
            records_range,
            Range{saved.main.context + 4u, 8u},
            Range{saved.main.pointer, saved.main.bytes},
            stack_range,
            Range{0, 0},
            Range{0, 0},
        };
        std::size_t region_count = 4;
        if (separate_last) {
            regions[region_count++] = Range{saved.last.context + 4u, 8u};
            regions[region_count++] = Range{saved.last.pointer, saved.last.bytes};
        }
        for (std::size_t i = 0; reject == Reason::none && i != region_count; ++i)
            if (!valid_range(regions[i])) reject = Reason::meta;
        for (std::size_t i = 0; reject == Reason::none && i != region_count; ++i)
            if (range_has_alias(regions[i])) reject = Reason::alias;
        for (std::size_t i = 0; reject == Reason::none && i != region_count; ++i)
            for (std::size_t j = i + 1; reject == Reason::none && j != region_count; ++j)
                if (overlaps(regions[i], regions[j])) reject = Reason::overlap;
    }

    if (reject == Reason::none) {
        copy_in(records_range.base, record_bytes, saved.records_before);
        copy_in(saved.main.pointer, saved.main.bytes, saved.main.before.get());
        if (separate_last) copy_in(saved.last.pointer, saved.last.bytes, saved.last.before.get());
    }

    game_original_bind_varying(ctx);
    if (reject != Reason::none) return {reject, false};
    const ppu_context lifted = *ctx;

    const std::uint32_t post_render = ppu_fm_read32(self + 0x20u) + 0x10u;
    const std::uint32_t post_main_ctx = ppu_fm_read32(main_ctx_ea);
    const std::uint32_t post_last_ctx = ppu_fm_read32(last_ctx_ea);
    const std::uint32_t expected_last_ctx = separate_last ? saved.last.context : saved.main.context;
    const std::uint32_t post_varying_begin = ppu_fm_read32(varying + 4u);
    const std::uint32_t post_varying_end = ppu_fm_read32(varying + 8u);
    if (post_render != render || post_main_ctx != saved.main.context || post_last_ctx != expected_last_ctx
        || post_varying_begin != varying_begin || post_varying_end != varying_end
        || !buffer_metadata_unchanged(saved.main)
        || (separate_last && !buffer_metadata_unchanged(saved.last))) {
        return {Reason::post, false};
    }
    if (saved.main.lifted_pointer - saved.main.pointer > saved.main.bytes
        || (separate_last && saved.last.lifted_pointer - saved.last.pointer > saved.last.bytes)) {
        return {Reason::shadow_overflow, false};
    }

    /* Capture every lifted-output snapshot together before candidate replay. */
    copy_in(records_range.base, record_bytes, saved.records_after);
    copy_after(saved.main);
    if (separate_last) copy_after(saved.last);

    std::memcpy(saved.records_candidate, saved.records_before, record_bytes);
    std::memcpy(saved.main.candidate.get(), saved.main.before.get(), saved.main.bytes);
    saved.main.cursor = saved.main.pointer;
    if (separate_last) {
        std::memcpy(saved.last.candidate.get(), saved.last.before.get(), saved.last.bytes);
        saved.last.cursor = saved.last.pointer;
    }

    ShadowMemory shadow_mem{
        &saved, separate_last, records_range.base, scratch_ctx, scratch_buf, call_sp, entry.gpr[1], false};
    *ctx = entry;
    Body<ShadowMemory> body{ctx, toc, shadow_mem};
    body.run();
    const bool stopped = body.stopped || body.mem.stopped_flag;
    finish_native(ctx, entry.lr);

    bool differs = false;
    if (!stopped) {
        const bool reg_ok = same_contract(*ctx, lifted);
        const bool ptr_ok = saved.main.cursor == saved.main.lifted_pointer
            && (!separate_last || saved.last.cursor == saved.last.lifted_pointer);
        const bool buf_ok = std::memcmp(saved.main.candidate.get(), saved.main.after.get(), saved.main.bytes) == 0
            && (!separate_last
                || std::memcmp(saved.last.candidate.get(), saved.last.after.get(), saved.last.bytes) == 0);
        const bool rec_ok = std::memcmp(saved.records_candidate, saved.records_after, record_bytes) == 0;
        differs = !reg_ok || !ptr_ok || !buf_ok || !rec_ok;
        if (differs) {
            static std::atomic<std::uint32_t> printed{0};
            if (printed.fetch_add(1, std::memory_order_relaxed) < 16) {
                std::fprintf(stderr,
                    "[native-bind-varying] mismatch at call=%llu registers=%d pointer=%d buffer=%d records=%d\n",
                    static_cast<unsigned long long>(state().completed.load() + 1),
                    reg_ok ? 0 : 1, ptr_ok ? 0 : 1, buf_ok ? 0 : 1, rec_ok ? 0 : 1);
            }
        }
    }
    /* The lifted result is the result of the call. */
    *ctx = lifted;
    return {stopped ? Reason::stop : Reason::none, differs};
}
}

void native_bind_varying(ppu_context* ctx) {
    State& current = state();
    if (current.mode == Mode::off) {
        current.account(Reason::off, false, false);
        game_original_bind_varying(ctx);
        return;
    }
    if (current.mode == Mode::shadow) {
        const Outcome outcome = run_shadow(ctx);
        current.account(outcome.reason, outcome.reason == Reason::none, outcome.mismatch);
        return;
    }
    if (ppu_fm_slow || ppu_fm_spin_det) {
        current.account(Reason::diag, false, false);
        game_original_bind_varying(ctx);
        return;
    }
    const std::uint64_t lr = ctx->lr;
    const std::uint64_t toc = ctx->gpr[2];
    const std::uint32_t main_ctx = ppu_fm_read32(toc + 0x6228u);
    const std::uint32_t main_before = main_ctx <= 0xFFFFFFF4u ? ppu_fm_read32(main_ctx + 8u) : 0u;
    const std::uint32_t main_limit = main_ctx <= 0xFFFFFFF4u ? ppu_fm_read32(main_ctx + 4u) : 0u;
    const std::uint32_t last_ctx = ppu_fm_read32(toc + 0x6268u);
    const bool separate_last = last_ctx != main_ctx;
    const std::uint32_t last_before = separate_last && last_ctx <= 0xFFFFFFF4u ? ppu_fm_read32(last_ctx + 8u) : 0u;
    const std::uint32_t last_limit = separate_last && last_ctx <= 0xFFFFFFF4u ? ppu_fm_read32(last_ctx + 4u) : 0u;
    Body<LiveMemory> body{ctx, toc, LiveMemory{}};
    body.run();
    finish_native(ctx, lr);
    const bool overflow = buffer_overflowed(main_ctx, main_before, main_limit)
        || (separate_last && buffer_overflowed(last_ctx, last_before, last_limit));
    current.account(Reason::none, false, false, overflow);
}
