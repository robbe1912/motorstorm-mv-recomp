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
 *    function: the native entry writes its command and calls the lifted
 *    function for its reserve path.
 *  - After each lifted call the entry reads the guest pointers again, as the
 *    lifted function does.
 *
 * MS_NATIVE_BIND_VARYING selects the mode. Without a value, or with 0, the
 * lifted function runs. With 1 the native entry runs. With shadow the lifted
 * function runs, then the native entry runs on the same input, and the two
 * results are compared. The result of the lifted function is the result of
 * the call. A call with a reserve path has no comparison: the native entry
 * stops before the first command that does not fit, so a handler of the guest
 * runs one time only.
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

enum class Mode { off, native, shadow };
const char* const mode_text[] = {"0", "1", "shadow"};

struct State;
State& state();

struct State {
    Mode mode = Mode::off;
    std::atomic<std::uint64_t> completed{0}, fallbacks{0}, shadow{0}, mismatch{0};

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
    void account(bool fallback, bool compared, bool differs) {
        if (fallback) fallbacks.fetch_add(1, std::memory_order_relaxed);
        if (compared) shadow.fetch_add(1, std::memory_order_relaxed);
        if (differs) mismatch.fetch_add(1, std::memory_order_relaxed);
        const std::uint64_t calls = completed.fetch_add(1, std::memory_order_relaxed) + 1;
        if ((calls & (calls - 1)) == 0) report();
    }

    static void report() {
        const State& current = state();
        std::fprintf(stderr, "[native-bind-varying] completed=%llu fallbacks=%llu shadow=%llu mismatch=%llu\n",
            static_cast<unsigned long long>(current.completed.load()),
            static_cast<unsigned long long>(current.fallbacks.load()),
            static_cast<unsigned long long>(current.shadow.load()),
            static_cast<unsigned long long>(current.mismatch.load()));
    }
};
State& state() { static State value; return value; }

/* The body. Every guest memory access runs through ppu_fm_read8, ppu_fm_read32
 * and ppu_fm_write32 (the lean gate of ppu_fastmem.h). `compare` is on in the
 * shadow mode: the body stops before the first command that does not fit, so a
 * reserve handler of the guest runs one time only. `stopped` tells that the
 * body stopped. */
struct Body {
    ppu_context* ctx;
    std::uint64_t toc;
    bool compare = false;
    bool stopped = false;

    /* srawi. of the lifted function: the count of elements and XER[CA]. */
    std::uint32_t elements(std::int32_t bytes) {
        const std::uint32_t carry = (bytes < 0 && (static_cast<std::uint32_t>(bytes) & 3u)) ? 1u : 0u;
        ctx->xer = (ctx->xer & ~(1u << 29)) | (carry << 29);
        return static_cast<std::uint32_t>(static_cast<std::int64_t>(bytes >> 2) * 0xAAAAAAAB);
    }

    /* The guest call path of an import stub: adds import_toc_delta to r2,
     * sets LR, drains g_trampoline_fn, and restores r2. */
    void call_stub(std::uint64_t back, void (*target)(ppu_context*)) {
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

    /* True when `count` commands of 8 bytes fit in the command buffer from the
     * write pointer. The sum has no wrap. */
    bool fits(std::uint32_t commands, std::uint32_t count) {
        const std::uint64_t pointer = ppu_fm_read32(commands + 8);
        return pointer + 8ull * count <= ppu_fm_read32(commands + 4);
    }

    /* InvalidatePostTransformCache (0xC8D710), one command. When the command
     * does not fit, the lifted function runs its own reserve path. */
    void invalidate_one(std::uint32_t commands, std::uint64_t back) {
        const std::uint32_t pointer = ppu_fm_read32(commands + 8);
        const std::uint32_t next = pointer + 8u;
        if (next > ppu_fm_read32(commands + 4)) {
            if (compare) {
                stopped = true;
                return;
            }
            ctx->gpr[3] = commands;
            call_stub(back, func_00C8D710);
            return;
        }
        ppu_fm_write32(pointer + 4u, 0);
        ppu_fm_write32(commands + 8u, next);
        ppu_fm_write32(pointer, invalid_opcode);
    }

    /* StreamFormat::SetVertexAttribute (0x7B788C). Returns the frequency flag
     * and sets called=true when a lifted callee ran. */
    std::uint32_t attribute(std::uint32_t state, std::uint32_t stream, std::uint32_t slot,
                            std::uint32_t usage, std::uint32_t usage_index, bool& called) {
        /* The state byte of the attribute is at the signed offset usage * 8 +
         * usage index + 0x20. */
        const std::int32_t offset = static_cast<std::int32_t>((usage << 3) + usage_index + 0x20u);
        const std::uint64_t field_at = static_cast<std::uint64_t>(static_cast<std::int64_t>(state) + offset);
        const std::uint32_t field = ppu_fm_read8(field_at);
        if (field == 0xFF) {
            called = false;
            return 0;
        }
        const std::uint32_t base = ppu_fm_read32(state + 0x70);
        const std::uint32_t records = ppu_fm_read32(state + 0x80);
        const std::uint32_t stride = ppu_fm_read32(state + 0x78);
        const std::uint32_t commands = ppu_fm_read32(toc + 0x6228);
        const std::uint32_t at = base + stream * 8u + 0x2B4u;
        const std::uint32_t record = records + field * 24u;
        const std::uint32_t argument8 = ppu_fm_read32(record + 0x10);
        const std::uint32_t buffer = ppu_fm_read32(at);
        const std::uint32_t offset_data = ppu_fm_read32(at + 4) * stride;
        const std::uint32_t data = buffer + (ppu_fm_read32(buffer + 0x4C) << 2) + 0x58u;
        if (compare && !fits(commands, 2)) {
            stopped = true;
            called = false;
            return 0;
        }
        called = true;
        /* The arguments of the lifted call: command context, slot, data, field,
         * data offset, argument 8. */
        ctx->gpr[3] = commands;
        ctx->gpr[4] = slot;
        ctx->gpr[5] = data;
        ctx->gpr[6] = field;
        ctx->gpr[7] = offset_data;
        ctx->gpr[8] = argument8;
        call_stub(0x007B7930, func_00C7DFE0);
        /* Fast path for the three consecutive InvalidatePostTransformCache
         * commands when all three fit without wrapping. */
        const std::uint32_t pointer = ppu_fm_read32(commands + 8);
        const std::uint32_t limit = ppu_fm_read32(commands + 4);
        if (static_cast<std::uint64_t>(pointer) + 24u <= limit) {
            ppu_fm_write32(pointer + 4u, 0);
            ppu_fm_write32(pointer + 0u, invalid_opcode);
            ppu_fm_write32(pointer + 12u, 0);
            ppu_fm_write32(pointer + 8u, invalid_opcode);
            ppu_fm_write32(pointer + 20u, 0);
            ppu_fm_write32(pointer + 16u, invalid_opcode);
            ppu_fm_write32(commands + 8u, pointer + 24u);
        } else {
            for (const std::uint64_t back : {0x007B793Cu, 0x007B7948u, 0x007B7954u}) {
                invalidate_one(commands, back);
                if (stopped) return 0;
            }
        }
        const std::uint32_t flag = ppu_fm_read32(record + 0xC);
        ctx->gpr[3] = flag;
        return flag;
    }

    /* Technique::BindVaryingParams (0x7B9A08) without stack frame or
     * callee-save spills. */
    void run() {
        const std::uint32_t self = static_cast<std::uint32_t>(ctx->gpr[3]);
        const std::uint32_t varying = self + 0xDCu;
        const std::uint32_t render = ppu_fm_read32(ctx->gpr[3] + 0x20) + 0x10u;
        std::uint32_t mask = 0;
        for (std::uint32_t stream = 0; stream != 2; ++stream) {
            const std::uint32_t record = render + stream * 8u + record_offset;
            const std::uint32_t object = ppu_fm_read32(record);
            if (object) {
                std::uint32_t begin = ppu_fm_read32(varying + 4);
                const std::uint32_t state = ppu_fm_read32(object + 0x54);
                if (begin) {
                    const std::int32_t bytes = static_cast<std::int32_t>(ppu_fm_read32(varying + 8) - begin);
                    const std::uint32_t count = elements(bytes);
                    for (std::uint32_t element = 0; element != count; ++element) {
                        const std::uint32_t entry = begin + element * 12u;
                        const std::uint32_t descriptor = ppu_fm_read32(entry + 8);
                        const std::uint32_t slot = ppu_fm_read32(entry + 4);
                        const std::uint32_t usage_index = ppu_fm_read32(descriptor + 0x3C);
                        const std::uint32_t usage = ppu_fm_read32(descriptor + 0x38);
                        bool called = false;
                        const std::uint32_t flag = attribute(state, stream, slot, usage, usage_index, called);
                        if (stopped) return;
                        if (called) {
                            /* The lifted call can change the binding vector:
                             * re-read begin and the slot word after the call. */
                            begin = ppu_fm_read32(varying + 4);
                            const std::uint32_t bits = ppu_fm_read32(begin + element * 12u + 4);
                            mask |= (bits & 0x20u) ? 0u : (flag << (bits & 0x1Fu));
                        }
                    }
                }
            }
            const std::uint32_t word4 = ppu_fm_read32(record + 4);
            const std::uint32_t word0 = ppu_fm_read32(record);
            ppu_fm_write32(record + 0x14, word4);
            ppu_fm_write32(record + 0x10, word0);
        }
        const std::uint32_t commands = ppu_fm_read32(toc + 0x6268);
        if (compare && !fits(commands, 1)) {
            stopped = true;
            return;
        }
        ctx->gpr[4] = mask;
        ctx->gpr[3] = commands;
        call_stub(0x007B9AF0, func_00C8CA20);
    }
};

/* The shadow mode keeps the bytes of one call in the memory of the thread:
 * the command buffer from its write pointer to its limit, the bytes of the
 * stream records and the last command. */
struct Buffer {
    std::unique_ptr<std::uint8_t[]> before{new std::uint8_t[shadow_cap]};
    std::unique_ptr<std::uint8_t[]> after{new std::uint8_t[shadow_cap]};
    std::uint32_t context = 0, pointer = 0, bytes = 0, count = 0;
};
struct Shadow {
    Buffer main, last;
    std::uint8_t records_before[record_bytes], records_after[record_bytes];
};
Shadow& shadow() {
    thread_local Shadow value;
    return value;
}

/* Guest bytes to a host buffer and back. The buffer keeps the byte order of
 * the guest. */
void copy_in(std::uint32_t ea, std::uint32_t bytes, std::uint8_t* out) {
    std::uint32_t done = 0;
    for (; done + 4 <= bytes; done += 4) {
        const std::uint32_t word = ppu_fm_read32(ea + done);
        out[done] = static_cast<std::uint8_t>(word >> 24);
        out[done + 1] = static_cast<std::uint8_t>(word >> 16);
        out[done + 2] = static_cast<std::uint8_t>(word >> 8);
        out[done + 3] = static_cast<std::uint8_t>(word);
    }
    for (; done < bytes; ++done) out[done] = ppu_fm_read8(ea + done);
}

void copy_out(std::uint32_t ea, std::uint32_t bytes, const std::uint8_t* in) {
    std::uint32_t done = 0;
    for (; done + 4 <= bytes; done += 4)
        ppu_fm_write32(ea + done, static_cast<std::uint32_t>(in[done]) << 24 | static_cast<std::uint32_t>(in[done + 1]) << 16
            | static_cast<std::uint32_t>(in[done + 2]) << 8 | static_cast<std::uint32_t>(in[done + 3]));
    for (; done < bytes; ++done) ppu_fm_write8(ea + done, in[done]);
}

bool same_bytes(std::uint32_t ea, std::uint32_t bytes, const std::uint8_t* expected) {
    std::uint32_t done = 0;
    for (; done + 4 <= bytes; done += 4) {
        const std::uint32_t word = static_cast<std::uint32_t>(expected[done]) << 24
            | static_cast<std::uint32_t>(expected[done + 1]) << 16
            | static_cast<std::uint32_t>(expected[done + 2]) << 8 | static_cast<std::uint32_t>(expected[done + 3]);
        if (ppu_fm_read32(ea + done) != word) return false;
    }
    for (; done < bytes; ++done)
        if (ppu_fm_read8(ea + done) != expected[done]) return false;
    return true;
}

/* The registers of the entry contract: r1, r2, r13 to r31, lr, xer, and the
 * eight fields of CR. */
bool same_contract(const ppu_context& left, const ppu_context& right) {
    if (left.gpr[1] != right.gpr[1] || left.gpr[2] != right.gpr[2]
        || left.lr != right.lr || left.xer != right.xer || left.cr != right.cr) return false;
    for (std::uint32_t r = 13; r != 32; ++r)
        if (left.gpr[r] != right.gpr[r]) return false;
    return true;
}

struct Outcome { bool fallback, mismatch; };

/* The proof on game data. The lifted function runs first. The native entry
 * then runs on the same input, and the results are compared. The lifted result
 * is restored: it is the result of the call. A call with a reserve path is not
 * compared: the body of the native entry stops before the first command that
 * does not fit, so the handler of the guest runs one time only. */
/* Read the context word, the write pointer and the bytes from the pointer to
 * the limit of the command buffer. The comparison keeps these bytes. A buffer
 * with a wrap, or one above the cap, has no comparison: the result is false. */
bool keep_buffer(Buffer& buffer, std::uint32_t word) {
    buffer.context = ppu_fm_read32(word);
    buffer.pointer = ppu_fm_read32(buffer.context + 8);
    const std::uint32_t limit = ppu_fm_read32(buffer.context + 4);
    buffer.bytes = buffer.pointer <= limit && limit - buffer.pointer <= shadow_cap ? limit - buffer.pointer : 0;
    if (buffer.bytes == 0) return false;
    copy_in(buffer.pointer, buffer.bytes, buffer.before.get());
    return true;
}

/* The result of the lifted call: the bytes and the write pointer. */
void copy_after(Buffer& buffer) {
    copy_in(buffer.pointer, buffer.bytes, buffer.after.get());
    buffer.count = ppu_fm_read32(buffer.context + 8);
}

void restore(const Buffer& buffer) {
    ppu_fm_write32(buffer.context + 8, buffer.pointer);
}

bool same_buffer(const Buffer& buffer) {
    return ppu_fm_read32(buffer.context + 8) == buffer.count
        && same_bytes(buffer.pointer, buffer.bytes, buffer.after.get());
}

Outcome run_shadow(ppu_context* ctx) {
    const ppu_context entry = *ctx;
    const std::uint64_t toc = entry.gpr[2];
    /* The comparison keeps the bytes of a command buffer from its write
     * pointer to its limit. A buffer with a wrap, or one above the cap, ends
     * the comparison. The last command has its own context when the word at
     * TOC + 0x6268 is not the word at TOC + 0x6228. Without this range the
     * native body writes the last command a second time into that context. */
    const std::uint32_t render = ppu_fm_read32(static_cast<std::uint32_t>(entry.gpr[3]) + 0x20) + 0x10u;
    Shadow& saved = shadow();
    /* A buffer with a wrap, or one above the cap, makes a fallback: the
     * lifted function runs and nothing is compared. */
    const bool keep_main = keep_buffer(saved.main, toc + 0x6228);
    const bool separate_last = keep_main && saved.main.context != ppu_fm_read32(toc + 0x6268);
    const bool last = separate_last && keep_buffer(saved.last, toc + 0x6268);
    const bool keep = keep_main && (!separate_last || last);
    if (keep) copy_in(render + record_offset, record_bytes, saved.records_before);
    game_original_bind_varying(ctx);
    if (!keep) return {true, false};
    const ppu_context lifted = *ctx;
    copy_in(render + record_offset, record_bytes, saved.records_after);
    copy_after(saved.main);
    copy_out(saved.main.pointer, saved.main.bytes, saved.main.before.get());
    if (last) {
        copy_after(saved.last);
        copy_out(saved.last.pointer, saved.last.bytes, saved.last.before.get());
    }
    copy_out(render + record_offset, record_bytes, saved.records_before);
    restore(saved.main);
    if (last) restore(saved.last);
    *ctx = entry;
    Body body{ctx, toc, true};
    body.run();
    /* The entry of the mode 1 puts LR back after the body. */
    ctx->lr = lifted.lr;
    bool differs = false;
    if (!body.stopped) {
        differs = !same_contract(*ctx, lifted)
            || !same_buffer(saved.main) || (last && !same_buffer(saved.last))
            || !same_bytes(render + record_offset, record_bytes, saved.records_after);
        if (differs) {
            static std::atomic<std::uint32_t> printed{0};
            if (printed.fetch_add(1, std::memory_order_relaxed) < 16) {
                const bool ptr_ok = ppu_fm_read32(saved.main.context + 8) == saved.main.count
                    && (!last || ppu_fm_read32(saved.last.context + 8) == saved.last.count);
                const bool buf_ok = same_bytes(saved.main.pointer, saved.main.bytes, saved.main.after.get())
                    && (!last || same_bytes(saved.last.pointer, saved.last.bytes, saved.last.after.get()));
                std::fprintf(stderr, "[native-bind-varying] mismatch at call=%llu registers=%d pointer=%d buffer=%d records=%d\n",
                    static_cast<unsigned long long>(state().completed.load() + 1), same_contract(*ctx, lifted) ? 0 : 1,
                    ptr_ok ? 0 : 1, buf_ok ? 0 : 1,
                    same_bytes(render + record_offset, record_bytes, saved.records_after) ? 0 : 1);
            }
        }
    }
    /* The lifted result is the result of the call. */
    *ctx = lifted;
    copy_out(saved.main.pointer, saved.main.bytes, saved.main.after.get());
    ppu_fm_write32(saved.main.context + 8, saved.main.count);
    if (last) {
        copy_out(saved.last.pointer, saved.last.bytes, saved.last.after.get());
        ppu_fm_write32(saved.last.context + 8, saved.last.count);
    }
    copy_out(render + record_offset, record_bytes, saved.records_after);
    return {body.stopped, differs};
}
}

void native_bind_varying(ppu_context* ctx) {
    State& current = state();
    if (current.mode == Mode::off) {
        current.account(true, false, false);
        game_original_bind_varying(ctx);
        return;
    }
    if (current.mode == Mode::shadow) {
        const Outcome outcome = run_shadow(ctx);
        current.account(outcome.fallback, !outcome.fallback, outcome.mismatch);
        return;
    }
    if (ppu_fm_slow || ppu_fm_spin_det) {
        current.account(true, false, false);
        game_original_bind_varying(ctx);
        return;
    }
    const std::uint64_t lr = ctx->lr;
    Body body{ctx, ctx->gpr[2]};
    body.run();
    ctx->lr = lr;
    current.account(false, false, false);
}
