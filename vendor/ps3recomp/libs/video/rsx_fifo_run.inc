/* rsx_fifo_run.inc -- part of rsx_commands.c.
 *
 * RSX_FIFO_RUN=1: the drain of the FIFO passes the packets of one 4 KiB guest
 * page in one call. Two savings:
 *   - one address translation and one read sync check for the page, in place
 *     of two for each packet;
 *   - a packet that writes the values the registers hold already is dropped.
 *     A title sets most of its state again for each draw. In MotorStorm about
 *     half of the words of a frame change nothing.
 * A dropped packet sets no dirty flag, so the flush at SET_BEGIN_END does not
 * give the backend a state it has. It raises no write counter of the vertex
 * constants and no epoch of the vertex microcode, so the readers of those
 * counters skip their compares too.
 *
 * RSX_FIFO_RUN=2 checks: each packet that mode 1 drops runs in full, and the
 * state after it must equal the state before it, the dirty flags aside. One
 * [fiforun] line each 600 flips holds the counts. RSX_FIFO_RUN=0 (default):
 * the drain reads packet by packet as before.
 *
 * The register file s_run_word keeps the last word of each plain register in
 * guest byte order. A register is plain when its handler only stores the
 * word: the order and the count of equal writes do not matter. Not plain:
 *   - draws, begin/end, clears, semaphores, references and reports;
 *   - the vertex program cursor, which each microcode word moves;
 *   - the inline vertex data (0x1880..0x1CFF): five encodings write one
 *     register file, so an equal word can follow a write of another encoding.
 * The packet by packet path takes its registers out of the file
 * (rsx_fifo_run_forget). A flip, a change of the IO map and a native pass
 * take all of them out (rsx_fifo_run_reset). */

#define RSX_RUN_SLOTS 2048u   /* 0x2000 bytes of methods */
static u32 s_run_word[RSX_RUN_SLOTS];
static u64 s_run_known[RSX_RUN_SLOTS / 64u];   /* s_run_word holds the register */
static u64 s_run_plain[RSX_RUN_SLOTS / 64u];
static unsigned long long s_run_packets, s_run_dropped, s_run_wrong, s_run_flips;

static u64 rsx_run_mask(u32 slot, u32 count, u32* n)
{
    const u32 bit = slot & 63u;
    *n = count < 64u - bit ? count : 64u - bit;
    return (*n == 64u ? ~0ull : (1ull << *n) - 1ull) << bit;
}
static void rsx_run_plain_range(u32 method, u32 words)
{
    for (u32 slot = method >> 2; words; words--, slot++) s_run_plain[slot >> 6] |= 1ull << (slot & 63u);
}
static void rsx_run_plain_init(void)
{
    static const u32 single[] = {
        NV4097_SET_CONTEXT_DMA_COLOR_A, NV4097_SET_CONTEXT_DMA_COLOR_B,
        NV4097_SET_CONTEXT_DMA_COLOR_C, NV4097_SET_CONTEXT_DMA_COLOR_D,
        NV4097_SET_VIEWPORT_HORIZONTAL, NV4097_SET_VIEWPORT_VERTICAL,
        NV4097_SET_SCISSOR_HORIZONTAL, NV4097_SET_SCISSOR_VERTICAL,
        NV4097_SET_COLOR_MASK, NV4097_SET_COLOR_MASK_MRT,
        NV4097_SET_ALPHA_TEST_ENABLE, NV4097_SET_ALPHA_FUNC, NV4097_SET_ALPHA_REF,
        0x08CCu, 0x08D0u, 0x08D4u,   /* fog mode and params */
        NV4097_SET_COLOR_CLEAR_VALUE, NV4097_SET_ZSTENCIL_CLEAR_VALUE,
        NV4097_SET_BLEND_ENABLE, NV4097_SET_BLEND_ENABLE_MRT, NV4097_SET_BLEND_FUNC_SFACTOR,
        NV4097_SET_BLEND_FUNC_DFACTOR, NV4097_SET_BLEND_EQUATION,
        NV4097_SET_DEPTH_TEST_ENABLE, NV4097_SET_DEPTH_FUNC, NV4097_SET_DEPTH_MASK,
        NV4097_SET_STENCIL_TEST_ENABLE, NV4097_SET_STENCIL_MASK, NV4097_SET_STENCIL_FUNC,
        NV4097_SET_STENCIL_FUNC_REF, NV4097_SET_STENCIL_FUNC_MASK, NV4097_SET_STENCIL_OP_FAIL,
        NV4097_SET_STENCIL_OP_ZFAIL, NV4097_SET_STENCIL_OP_ZPASS,
        NV4097_SET_CULL_FACE_ENABLE, NV4097_SET_CULL_FACE, NV4097_SET_FRONT_FACE,
        NV4097_SET_POLY_OFFSET_FILL_ENABLE, NV4097_SET_POLYGON_OFFSET_SCALE_FACTOR,
        NV4097_SET_POLYGON_OFFSET_BIAS,
        NV4097_SET_SHADER_PROGRAM, NV4097_SET_SHADER_CONTROL,
        NV4097_SET_VERTEX_ATTRIB_OUTPUT_MASK, NV4097_SET_VERTEX_ATTRIB_INPUT_MASK,
        NV4097_SET_TRANSFORM_BRANCH_BITS, NV4097_SET_TRANSFORM_PROGRAM_START,
        NV4097_SET_RESTART_INDEX_ENABLE, NV4097_SET_RESTART_INDEX,
        NV4097_SET_INDEX_ARRAY_ADDRESS, NV4097_SET_INDEX_ARRAY_DMA,
        0x1FC0u,                     /* SET_FREQUENCY_DIVIDER_OPERATION */
    };
    for (u32 i = 0; i < sizeof single / sizeof single[0]; i++) rsx_run_plain_range(single[i], 1u);
    rsx_run_plain_range(0x0200u, 16u);   /* surface registers */
    rsx_run_plain_range(0x0280u, 4u);
    rsx_run_plain_range(NV4097_SET_VERTEX_TEXTURE_OFFSET, RSX_MAX_VERTEX_TEXTURES * 8u);
    rsx_run_plain_range(0x0A20u, 8u);    /* viewport offset and scale */
    rsx_run_plain_range(NV4097_SET_VERTEX_DATA_ARRAY_OFFSET, RSX_MAX_VERTEX_ATTRIBS);
    rsx_run_plain_range(NV4097_SET_VERTEX_DATA_ARRAY_FORMAT, RSX_MAX_VERTEX_ATTRIBS);
    rsx_run_plain_range(NV4097_SET_TEXTURE_OFFSET, RSX_MAX_TEXTURES * 8u);
    rsx_run_plain_range(NV4097_SET_TEXTURE_CONTROL3, RSX_MAX_TEXTURES);
}
/* A debug switch that prints or counts each word needs each word. TEX_PROBE
 * and TEX_RESOLVE_AUTO choose the memory of a texture at its bind, so an
 * equal bind can have another result. */
static int rsx_run_mode_read(void)
{
    static const char* const each_word[] = { "RSX_TRACE", "RSX_METHOD_STATS", "TCONST_DBG", "SEQ_DBG",
        "LOAD_DBG", "GCM_FIFO_COUNT", "TEX_PROBE", "TEX_RESOLVE_AUTO", "SURFDBG", "VDATA_DBG" };
    const char* e = getenv("RSX_FIFO_RUN");
    const int mode = e && (e[0] == '1' || e[0] == '2') && !e[1] ? e[0] - '0' : 0;
    if (!mode) return 0;
    for (u32 i = 0; i < sizeof each_word / sizeof each_word[0]; i++) {
        if (!getenv(each_word[i])) continue;
        fprintf(stderr, "[fiforun] off: %s is set\n", each_word[i]);
        return 0;
    }
    fprintf(stderr, "[fiforun] mode %d\n", mode);
    return mode;
}
int rsx_fifo_run_on(void)
{
    if (s_run_mode < 0) {
        rsx_run_plain_init();
        s_run_mode = s_decode_table ? rsx_run_mode_read() : 0;
    }
    return s_run_mode;
}
void rsx_fifo_run_reset(int flip)
{
    if (s_run_mode <= 0) return;
    memset(s_run_known, 0, sizeof s_run_known);
    if (flip && ++s_run_flips % 600ull == 0) {
        if (s_run_mode == 2)
            fprintf(stderr, "[fiforun] flips=%llu packets=%llu dropped=%llu wrong=%llu\n",
                    s_run_flips, s_run_packets, s_run_dropped, s_run_wrong);
    }
}
void rsx_fifo_run_forget(u32 method, u32 words)
{
    if (s_run_mode <= 0) return;
    u32 slot = method >> 2, n;
    while (words && slot < RSX_RUN_SLOTS) {
        s_run_known[slot >> 6] &= ~rsx_run_mask(slot, words, &n);
        slot += n; words -= n;
    }
}
/* 1 when the registers from slot on hold the words at p. */
static inline int rsx_run_equal(u32 slot, const unsigned char* p, u32 count)
{
    u32 n;
    const u64 mask = rsx_run_mask(slot, count, &n);
    if ((s_run_known[slot >> 6] & mask) != mask) return 0;
    if (n < count) {
        u32 more;
        const u64 next = rsx_run_mask(slot + n, count - n, &more);
        if (more < count - n || (s_run_known[(slot + n) >> 6] & next) != next) return 0;
    }
    for (u32 i = 0; i < count; i++) {
        u32 raw;
        memcpy(&raw, p + i * 4u, 4);
        if (raw != s_run_word[slot + i]) return 0;
    }
    return 1;
}
static inline void rsx_run_store(u32 slot, const unsigned char* p, u32 count)
{
    memcpy(&s_run_word[slot], p, count * 4u);
    while (count) {
        u32 n;
        const u64 mask = rsx_run_mask(slot, count, &n);
        s_run_known[slot >> 6] |= mask & s_run_plain[slot >> 6];
        slot += n; count -= n;
    }
}
static void rsx_run_clear_dirty(rsx_state* s)
{
    for (u32 i = 0; i < RSX_MAX_TEXTURES; i++) s->textures[i].dirty = 0;
    for (u32 i = 0; i < RSX_MAX_VERTEX_TEXTURES; i++) s->vertex_textures[i].dirty = 0;
    s->color_mask_dirty = s->alpha_dirty = s->shader_dirty = s->vp_dirty = 0;
    s->surface_dirty = s->viewport_dirty = s->blend_dirty = s->depth_dirty = s->stencil_dirty = 0;
    s->texture_dirty = s->vertex_dirty = 0;
}
/* Mode 2: the packet that mode 1 drops, in full. The part of the state
 * before the constants is compared for each packet, all of it for one packet
 * in 64: the constants and the microcode are 25 KiB. */
static RSX_COLD_NOINLINE void rsx_run_check(rsx_state* state, u32 method, const unsigned char* p, u32 count)
{
    static rsx_state before, after;
    static u32 turn;
    const size_t bytes = (turn++ & 63u) ? offsetof(rsx_state, vertex_constants) : sizeof *state;
    const u32 generation = g_rsx_state_generation;
    memcpy(&before, state, bytes);
    for (u32 i = 0; i < count; i++) rsx_process_method(state, method + i * 4u, rsx_fifo_block_word(p + i * 4u));
    memcpy(&after, state, bytes);
    g_rsx_state_generation = generation;
    if (bytes != sizeof *state) {
        memcpy((char*)&before + bytes, (char*)&after + bytes, sizeof before - bytes);
    }
    rsx_run_clear_dirty(&before);
    rsx_run_clear_dirty(&after);
    if (memcmp(&before, &after, sizeof before)) {
        if (++s_run_wrong <= 32ull)
            fprintf(stderr, "[fiforun] WRONG: method 0x%04X, %u words change the state\n", method, count);
    }
}

/* The packets from off on: p is the word at off, end the offset after the
 * last word that p can read, put the end of the commands. *getoff is the
 * offset of the packet in work, as the drain keeps it. Stops before a word
 * that needs the drain: a control word, another subchannel, a semaphore, a
 * reference, a report, a packet across end. Returns the offset of that word. */
u32 rsx_fifo_run(rsx_state* state, const unsigned char* p, u32 off, u32 end, u32 put, int* budget, u32* getoff)
{
    const unsigned char* const base = p - off;
    u32 words[NV4097_SET_TRANSFORM_CONSTANT_DWORDS];
    int left = *budget;
    while (off != put && off < end && left > 0) {
        p = base + off;
        const u32 w = rsx_fifo_block_word(p);
        /* Type 0 or 2, subchannel 0, no control bits. */
        if (w & 0xA003E003u) break;
        const u32 count = (w >> 18) & 0x7FFu;
        u32 method = w & 0x1FFCu;
        if (!count) { off += 4u; left--; continue; }
        const u32 bytes = 4u + count * 4u;
        if (bytes > end - off) break;
        p += 4u;
        if (w & 0x40000000u) {
            if (method != NV4097_DRAW_INDEX_ARRAY && method != NV4097_DRAW_ARRAYS) break;
            *getoff = off;
            for (u32 i = 0; i < count; i++) rsx_process_method(state, method, rsx_fifo_block_word(p + i * 4u));
        } else if (method >= NV4097_SET_TRANSFORM_CONSTANT_LOAD &&
                   method + count * 4u <= NV4097_SET_TRANSFORM_CONSTANT + NV4097_SET_TRANSFORM_CONSTANT_DWORDS * 4u) {
            /* Vertex constants, with or without their first slot in front. */
            u32 n = count;
            if (method == NV4097_SET_TRANSFORM_CONSTANT_LOAD) {
                state->transform_constant_load = rsx_fifo_block_word(p);
                method += 4u; p += 4u; n--;
            }
            for (u32 i = 0; i < n; i++) words[i] = rsx_fifo_block_word(p + i * 4u);
            if (n && !rsx_transform_constant_packet(state, method, words, n))
                for (u32 i = 0; i < n; i++) rsx_process_method(state, method + i * 4u, words[i]);
        } else if (method >= NV4097_SET_TRANSFORM_PROGRAM &&
                   method + count * 4u <= NV4097_SET_TRANSFORM_PROGRAM + NV4097_SET_TRANSFORM_PROGRAM_DWORDS * 4u) {
            for (u32 i = 0; i < count; i++) words[i] = rsx_fifo_block_word(p + i * 4u);
            if (!rsx_transform_program_packet(state, method, words, count))
                for (u32 i = 0; i < count; i++) rsx_process_method(state, method + i * 4u, words[i]);
        } else {
            const u32 last = method + (count - 1u) * 4u;
            if (method < 0x100u || last >= 0x2000u || (method <= 0x1800u && last >= 0x1800u)) break;
            s_run_packets++;
            if (rsx_run_equal(method >> 2, p, count)) {
                s_run_dropped++;
                if (s_run_mode == 2) rsx_run_check(state, method, p, count);
            } else {
                *getoff = off;
                for (u32 i = 0; i < count; i++)
                    if (s_kind[(method >> 2) + i] != K_NONE)
                        rsx_process_method(state, method + i * 4u, rsx_fifo_block_word(p + i * 4u));
                rsx_run_store(method >> 2, p, count);
            }
        }
        off += bytes;
        left--;
    }
    *budget = left;
    return off;
}
