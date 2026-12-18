/*
 * Native draw list ABI for issue #333 work package C (shadow pass producer -> RSX consumer).
 *
 * Producer: src/motorstorm/shadow_pass.cpp (PPU main thread).
 * Consumer: RSX FIFO walker / D3D12 backend on the frame_clock thread.
 *
 * Ownership rule:
 *   - The PPU thread never touches s_state or D3D12 state.
 *   - The PPU thread compiles one contiguous shadow RenderList::Render FIFO span
 *     into a ring slot, publishes it with release semantics, and either:
 *       * native mode: replaces [saved_cur, end_cur) with one sideband word
 *         (MS_NDL_MARKER_BASE | (slot & MS_NDL_MARKER_SLOT_MASK)) and rewinds
 *         ms_context.current to saved_cur + 4; or
 *       * compare mode: leaves guest FIFO bytes and ms_context.current untouched
 *         and enqueues a MsNativeCompareSpan on the SPSC compare queue.
 *   - The consumer creates one backend draw record per MsNativeGroup (splitting
 *     only if a vertex cache arena switch changes vb_buf mid-group), with one
 *     vertex segment {start_vertex = vb_byte_offset / vb_stride, vertex_count}
 *     per MsNativeDraw, and issues one ExecuteIndirect per multi-segment record.
 *   - At pass end, the consumer replays MsNativeEndState through the real
 *     rsx_process_method() decoder so post-pass s_state matches the guest FIFO.
 *
 * C11 and C++17 compatible; compiles clean under -Wall -Wextra -Werror -pedantic
 * and MSVC /W4 /WX.
 */
#ifndef MOTORSTORM_NATIVE_DRAW_LIST_H
#define MOTORSTORM_NATIVE_DRAW_LIST_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Version 2: the vertex constants are a list of the words of the span. */
#define MS_NDL_ABI_VERSION              2u

/* Sideband FIFO marker written at saved_cur in native mode.
 * Sits next to cellGcmSys.c's 0xFEADxxxx flip marker. */
#define MS_NDL_MARKER_BASE              0xFEAE0000u
#define MS_NDL_MARKER_MASK              0xFFFF0000u
#define MS_NDL_MARKER_SLOT_MASK         0x00007FFFu

#define MS_NDL_NO_CONST_BLOCK           0xFFFFFFFFu
#define MS_NDL_NO_GROUP                 0xFFFFFFFFu

/* Fixed per-pass capacities (zero heap allocation on the render path). */
#define MS_NDL_MAX_DRAWS                4096u
#define MS_NDL_MAX_GROUPS               1024u
#define MS_NDL_MAX_DRAW_ATTRS           32768u
#define MS_NDL_MAX_INLINE_VDATA         2048u
#define MS_NDL_MAX_GROUP_REG_WRITES     8192u
#define MS_NDL_MAX_CONST_BLOCKS         1024u
#define MS_NDL_MAX_CONST_WORDS          65536u
#define MS_NDL_MAX_TEX_DESCS            2048u
#define MS_NDL_MAX_VP_UPLOADS           64u
#define MS_NDL_MAX_VP_UCODE_WORDS       2048u
#define MS_NDL_MAX_END_REG_WRITES       384u
#define MS_NDL_RING_SLOTS               4u
#define MS_NDL_COMPARE_QUEUE_SLOTS      8u
#define MS_NDL_MAX_VERTICES_PER_DRAW    393216u

/* Runtime mode selected by MS_NATIVE_SHADOW_PASS (default: off). */
typedef enum MsNativeShadowMode {
    MS_NDL_MODE_OFF     = 0,
    MS_NDL_MODE_NATIVE  = 1,
    MS_NDL_MODE_COMPARE = 2
} MsNativeShadowMode;

/* Fallback reason codes. Non-zero means the guest FIFO span stays untouched. */
typedef enum MsNativeFallbackReason {
    MS_NDL_FB_NONE               = 0,
    MS_NDL_FB_MODE_OFF           = 1,
    MS_NDL_FB_OUT_OF_SCOPE       = 2,
    MS_NDL_FB_EMPTY_SPAN         = 3,
    MS_NDL_FB_WRAP_OR_JUMP       = 4,
    MS_NDL_FB_UNSUPPORTED_METHOD = 5,
    MS_NDL_FB_BAD_HEADER         = 6,
    MS_NDL_FB_OVERFLOW           = 7,
    MS_NDL_FB_RING_BUSY          = 8,
    MS_NDL_FB_UNSUPPORTED_PRIM   = 9,
    MS_NDL_FB_COUNT              = 10
} MsNativeFallbackReason;

/* Bitmask of group-level state categories written inside [saved_cur, end_cur). */
typedef enum MsNativeStatePresentBits {
    MS_NDL_ST_VP_START     = (1u << 0),
    MS_NDL_ST_FP_ADDR      = (1u << 1),
    MS_NDL_ST_FP_CTRL      = (1u << 2),
    MS_NDL_ST_VP_MASKS     = (1u << 3),
    MS_NDL_ST_DEPTH        = (1u << 4),
    MS_NDL_ST_STENCIL      = (1u << 5),
    MS_NDL_ST_CULL         = (1u << 6),
    MS_NDL_ST_POLY_OFFSET  = (1u << 7),
    MS_NDL_ST_BLEND        = (1u << 8),
    MS_NDL_ST_COLOR_MASK   = (1u << 9),
    MS_NDL_ST_ALPHA        = (1u << 10),
    MS_NDL_ST_FOG          = (1u << 11),
    MS_NDL_ST_VIEWPORT     = (1u << 12),
    MS_NDL_ST_SCISSOR      = (1u << 13),
    MS_NDL_ST_TEXTURES     = (1u << 14),
    MS_NDL_ST_VTEXTURES    = (1u << 15)
} MsNativeStatePresentBits;

/* Per-draw flags on MsNativeDraw.
 *
 * The fields index_offset, index_dma, restart_index and frequency_divider, and
 * the bit MS_NDL_DRAW_RESTART_ENABLE, hold the last value that the pass wrote
 * before the draw. They are 0 when the pass wrote nothing. The consumer
 * applies a field only when its MS_NDL_DRAW_HAS_* flag is set. Before the
 * first such write, the decoder state at the marker is valid. */
typedef enum MsNativeDrawFlags {
    MS_NDL_DRAW_INDEXED           = (1u << 0),
    MS_NDL_DRAW_RESTART_ENABLE    = (1u << 1),
    MS_NDL_DRAW_HAS_INDEX_OFFSET  = (1u << 2),
    MS_NDL_DRAW_HAS_INDEX_DMA     = (1u << 3),
    MS_NDL_DRAW_HAS_RESTART_EN    = (1u << 4),
    MS_NDL_DRAW_HAS_RESTART_IDX   = (1u << 5),
    MS_NDL_DRAW_HAS_FREQ_DIV      = (1u << 6),
    MS_NDL_DRAW_PRIM_CONTINUATION = (1u << 7)
} MsNativeDrawFlags;

/* Flags on MsNativeDrawAttr. */
typedef enum MsNativeAttrFlags {
    MS_NDL_ATTR_HAS_OFFSET = (1u << 0),
    MS_NDL_ATTR_HAS_FORMAT = (1u << 1)
} MsNativeAttrFlags;

/* Per-draw vertex attribute delta (12 bytes). */
typedef struct MsNativeDrawAttr {
    uint8_t  slot;    /* 0..15 */
    uint8_t  flags;   /* MsNativeAttrFlags */
    uint16_t pad0;
    uint32_t offset;  /* raw NV4097_SET_VERTEX_DATA_ARRAY_OFFSET word */
    uint32_t format;  /* raw NV4097_SET_VERTEX_DATA_ARRAY_FORMAT word */
} MsNativeDrawAttr;

/* Per-draw inline vertex_data4f lane delta (8 bytes). */
typedef struct MsNativeInlineVData {
    uint8_t  attr;    /* 0..15 */
    uint8_t  lane;    /* 0..3 */
    uint16_t pad0;
    uint32_t bits;    /* IEEE-754 float32 bits for 0x1C00 + attr*16 + lane*4 */
} MsNativeInlineVData;

/* One canonical NV4097 register write for replay via rsx_process_method (12 bytes). */
typedef struct MsNativeRegWrite {
    uint32_t method;      /* NV4097 method address (subch 0) */
    uint32_t data;        /* host-endian u32 word */
    uint32_t write_order; /* 1-based monotonic write index inside the span */
} MsNativeRegWrite;

/* One vertex constant word of the span as the guest wrote it (8 bytes): a
 * NV4097_SET_TRANSFORM_CONSTANT_LOAD word (0x1EFC) or a
 * NV4097_SET_TRANSFORM_CONSTANT word (0x1F00..0x1F7C) of slot 0..511. The walk
 * applies the words in FIFO order through the decoder. So the three write
 * counters of the vertex constants, the load cursor, the dirty range and the
 * dirty flag of the walk equal those of the guest FIFO. The list keeps a word
 * that stores the bytes that are there, because the decoder counts it. */
typedef struct MsNativeConstWord {
    uint32_t method;      /* NV4097 method address (subch 0) */
    uint32_t data;        /* host-endian u32 word */
} MsNativeConstWord;

/* The constant words since the previous group, in FIFO order (8 bytes). */
typedef struct MsNativeConstBlock {
    uint32_t first_word;  /* index into pass->const_words */
    uint32_t word_count;  /* number of MsNativeConstWord entries */
} MsNativeConstBlock;

/* One texture unit delta for fragment (0..15) or vertex (0..3) units (40 bytes).
 * reg_mask bits 0..7 correspond to unit offsets +0x00..+0x1C; bit 8 corresponds
 * to fragment NV4097_SET_TEXTURE_CONTROL3 (0x1840 + unit*4). */
typedef struct MsNativeTexDesc {
    uint8_t  unit;         /* 0..15 (fragment) or 0..3 (vertex) */
    uint8_t  is_vertex;    /* 0 = fragment, 1 = vertex */
    uint16_t reg_mask;     /* bitmask of registers written since previous group */
    uint32_t offset;       /* +0x00 */
    uint32_t format;       /* +0x04 */
    uint32_t address;      /* +0x08 */
    uint32_t control0;     /* +0x0C */
    uint32_t control1;     /* +0x10 (fragment control1, or vertex control3) */
    uint32_t filter;       /* +0x14 */
    uint32_t image_rect;   /* +0x18 */
    uint32_t border_color; /* +0x1C */
    uint32_t control3;     /* fragment 0x1840 + unit*4 (bit 8) */
} MsNativeTexDesc;

/* Flags on MsNativeVpUpload. */
typedef enum MsNativeVpUploadFlags {
    /* The first word follows its own SET_TRANSFORM_PROGRAM_LOAD of this span,
     * so a replay loads `load_slot` first. Without the flag the words continue
     * the preceding upload at the cursor that it left. */
    MS_NDL_VP_UPLOAD_AT_LOAD = (1u << 0)
} MsNativeVpUploadFlags;

/* One vertex program microcode upload slice (20 bytes). */
typedef struct MsNativeVpUpload {
    uint32_t load_slot;   /* NV4097_SET_TRANSFORM_PROGRAM_LOAD word */
    uint32_t word_offset; /* index into pass->vp_ucode_words */
    uint32_t word_count;  /* count of u32 words written via 0x0B80..0x0BFC */
    uint32_t write_order; /* 1-based monotonic write index of last word */
    uint32_t flags;       /* MsNativeVpUploadFlags */
} MsNativeVpUpload;

/*
 * State-equality key for one MsNativeGroup (152 bytes).
 * Excludes per-draw vertex buffer addresses, vertex attribute layouts, index
 * buffer offsets, and vertex cache arena placement so all state-equal draws
 * coalesce into one backend draw record with multiple ExecuteIndirect segments.
 */
typedef struct MsNativeGroupKey {
    uint32_t state_present_mask; /* MsNativeStatePresentBits written so far */
    uint32_t prim_type;          /* RSX_PRIMITIVE_* (5=TRIANGLES, 6=STRIP, 7=FAN, 8=QUADS) */
    uint32_t vp_start;           /* NV4097_SET_TRANSFORM_PROGRAM_START */
    uint32_t vp_ucode_gen;       /* monotonic count of VP ucode uploads in this pass */
    uint32_t fp_addr;            /* NV4097_SET_SHADER_PROGRAM */
    uint32_t fp_ctrl;            /* NV4097_SET_SHADER_CONTROL */
    uint32_t vp_input_mask;      /* NV4097_SET_VERTEX_ATTRIB_INPUT_MASK (0x1FF0) */
    uint32_t vp_output_mask;     /* NV4097_SET_VERTEX_ATTRIB_OUTPUT_MASK (0x1FF4) */
    uint32_t vp_branch_bits;     /* NV4097_SET_TRANSFORM_BRANCH_BITS (0x1FF8) */
    uint32_t cull_key;           /* rsx_cull_key encoding */
    uint64_t bias_key;           /* rsx_polygon_offset_key encoding */
    uint64_t ds_key;             /* rsx_depth_stencil_key encoding */
    uint32_t stencil_ref;        /* NV4097_SET_STENCIL_FUNC_REF & 0xFF */
    uint32_t blend_key;          /* rsx_blend_key encoding */
    uint32_t cmask;              /* rsx_mrt_color_masks encoding */
    uint32_t alpha_ctl;          /* (en<<16)|((func&7)<<8)|(ref&0xFF) */
    uint32_t alpha_ref_raw;      /* raw NV4097_SET_ALPHA_REF */
    uint32_t fog_mode;           /* NV4097_SET_FOG_MODE */
    uint32_t fog_p0;             /* raw float bits of fog_param0 */
    uint32_t fog_p1;             /* raw float bits of fog_param1 */
    uint32_t vp_horiz;           /* NV4097_SET_VIEWPORT_HORIZONTAL */
    uint32_t vp_vert;            /* NV4097_SET_VIEWPORT_VERTICAL */
    uint32_t vp_offset[4];       /* raw float bits of 0x0A20..0x0A2C */
    uint32_t vp_scale[4];        /* raw float bits of 0x0A30..0x0A3C */
    uint32_t scissor_horiz;      /* NV4097_SET_SCISSOR_HORIZONTAL */
    uint32_t scissor_vert;       /* NV4097_SET_SCISSOR_VERTICAL */
    uint64_t const_state_hash;   /* hash of the constant words of the block (0 if none) */
    uint64_t tex_state_hash;     /* hash of texture deltas in this group (0 if unchanged) */
} MsNativeGroupKey;

/* One sequential run of state-equal draws -> one backend record (192 bytes). */
typedef struct MsNativeGroup {
    MsNativeGroupKey key;
    uint32_t first_draw;         /* index into pass->draws */
    uint32_t draw_count;         /* count of contiguous draws in this group */
    uint32_t reg_first;          /* index into pass->group_reg_writes */
    uint32_t reg_count;          /* scalar NV4097 register writes since prior group */
    uint32_t const_block_id;     /* index into pass->const_blocks, or MS_NDL_NO_CONST_BLOCK */
    uint32_t tex_first;          /* index into pass->tex_descs */
    uint32_t tex_count;          /* texture unit deltas since prior group */
    uint32_t vp_upload_first;    /* index into pass->vp_uploads */
    uint32_t vp_upload_count;    /* VP ucode uploads before this group */
    uint32_t pad0;
} MsNativeGroup;

/* One compact draw record -> one ExecuteIndirect segment inside its group (48 bytes). */
typedef struct MsNativeDraw {
    uint32_t first_index;        /* first index (indexed) or first vertex (arrays) */
    uint32_t count;              /* coalesced index/vertex count */
    uint32_t index_offset;       /* NV4097_SET_INDEX_ARRAY_ADDRESS (when HAS_INDEX_OFFSET) */
    uint32_t index_dma;          /* NV4097_SET_INDEX_ARRAY_DMA (when HAS_INDEX_DMA) */
    uint32_t attr_first;         /* index into pass->draw_attrs */
    uint32_t inline_vdata_first; /* index into pass->inline_vdata */
    uint32_t restart_index;      /* NV4097_SET_RESTART_INDEX (when HAS_RESTART_IDX) */
    uint32_t frequency_divider;  /* NV4097_SET_FREQUENCY_DIVIDER_OPERATION (when HAS_FREQ_DIV) */
    uint32_t group_index;        /* owning MsNativeGroup index */
    uint32_t begin_epoch_offset; /* 1-based SET_BEGIN_END count within this pass */
    uint16_t attr_count;         /* vertex attribute deltas since prior draw */
    uint16_t inline_vdata_count; /* inline vertex_data4f lane deltas since prior draw */
    uint16_t flags;              /* MsNativeDrawFlags */
    uint16_t prim_type;          /* RSX_PRIMITIVE_* */
} MsNativeDraw;

/* Consumer-side indirect draw segment resolved after vc_upload (16 bytes).
 * start_vertex = vb_byte_offset / vb_stride (exact because vc_fill aligns to vb_stride). */
typedef struct MsNativeIndirectSegment {
    uint32_t vertex_count;
    uint32_t start_vertex;
    uint32_t vb_buf;
    uint32_t vb_stride;
} MsNativeIndirectSegment;

/*
 * Post-pass end-state summary for Change 2:
 * Replayed through the real rsx_process_method() decoder via
 * ms_ndl_replay_end_state() so no second state implementation exists.
 */
typedef struct MsNativeEndState {
    uint32_t begin_end_count;      /* number of SET_BEGIN_END(prim != 0) in span */
    uint32_t final_vp_load;        /* final 0x1E9C word */
    uint32_t final_vp_load_order;  /* write_order of final 0x1E9C */
    uint32_t last_vp_word_order;   /* write_order of last 0x0B80..0x0BFC word */
    uint32_t reg_write_count;      /* entries in pass->end_reg_writes[] (ascending order) */
    uint32_t const_write_count;    /* constant words after the last group: the last
                                    * entries of pass->const_words[] (FIFO order) */
    uint8_t  has_final_vp_load;    /* 1 if 0x1E9C was written after last 0x0B80 */
    uint8_t  final_prim_type;      /* last SET_BEGIN_END(prim != 0) value, 0 when none */
    uint8_t  pad0[2];
} MsNativeEndState;

/* Complete compiled pass held in one slot of the producer->consumer ring. */
typedef struct MsNativeDrawPass {
    uint32_t abi_version;
    uint32_t pass_id;
    uint64_t frame_index;
    uint32_t slot_index;
    uint32_t fifo_start_ea;
    uint32_t fifo_end_ea;
    uint32_t fifo_word_count;
    uint64_t fifo_hash;        /* ms_ndl_span_hash() of the span words */

    uint32_t draw_count;
    uint32_t group_count;
    uint32_t draw_attr_count;
    uint32_t inline_vdata_count;
    uint32_t group_reg_write_count;
    uint32_t const_block_count;
    uint32_t const_word_count;
    uint32_t tex_desc_count;
    uint32_t vp_upload_count;
    uint32_t vp_ucode_word_count;

    MsNativeEndState    end_state;

    MsNativeDraw        draws[MS_NDL_MAX_DRAWS];
    MsNativeGroup       groups[MS_NDL_MAX_GROUPS];
    MsNativeDrawAttr    draw_attrs[MS_NDL_MAX_DRAW_ATTRS];
    MsNativeInlineVData inline_vdata[MS_NDL_MAX_INLINE_VDATA];
    MsNativeRegWrite    group_reg_writes[MS_NDL_MAX_GROUP_REG_WRITES];
    MsNativeConstBlock  const_blocks[MS_NDL_MAX_CONST_BLOCKS];
    MsNativeConstWord   const_words[MS_NDL_MAX_CONST_WORDS];
    MsNativeTexDesc     tex_descs[MS_NDL_MAX_TEX_DESCS];
    MsNativeVpUpload    vp_uploads[MS_NDL_MAX_VP_UPLOADS];
    uint32_t            vp_ucode_words[MS_NDL_MAX_VP_UCODE_WORDS];
    MsNativeRegWrite    end_reg_writes[MS_NDL_MAX_END_REG_WRITES];
} MsNativeDrawPass;

/* Out-of-band compare queue entry (PPU -> frame_clock in compare mode). */
typedef struct MsNativeCompareSpan {
    uint32_t fifo_start_ea;
    uint32_t fifo_end_ea;
    uint32_t slot_index;
    uint32_t pass_id;
    uint64_t frame_index;
} MsNativeCompareSpan;

/* Per-draw row emitted by compare mode alongside rsx_draws.csv. */
typedef struct MsNativeCompareRow {
    uint32_t draw_index;
    uint32_t group_index;
    uint32_t verts;
    uint32_t prim;
    uint32_t vs_hash;
    uint32_t fp_addr;
    uint64_t vc_sig;
    uint64_t fc_sig;
    uint32_t cmd;
    uint32_t state_eq;
    uint32_t rt0;
    uint32_t zeta;
    uint32_t vp_w;
    uint32_t vp_h;
} MsNativeCompareRow;

/* Producer and compare counters logged under [native-shadow]. */
typedef struct MsNativePassCounters {
    uint64_t native_passes;
    uint64_t fallback_passes;
    uint64_t native_draws;
    uint64_t native_groups;
    uint64_t fallback_draws;
    uint64_t out_of_scope_calls;
    uint64_t compare_passes;
    uint64_t compare_draws;
    uint64_t compare_mismatches;
    uint64_t compare_end_state_mismatches;
    uint64_t fb_reasons[MS_NDL_FB_COUNT];
} MsNativePassCounters;

/* Decoder callback signature matching rsx_process_method(state, method, data). */
typedef void (*MsNativeMethodApplyFn)(void* userdata, uint32_t method, uint32_t data);

/* Runtime mode and ring/compare bridge API (implemented in shadow_pass.cpp). */
MsNativeShadowMode ms_shadow_pass_mode(void);
const char* ms_ndl_fallback_reason_name(MsNativeFallbackReason reason);

const MsNativeDrawPass* ms_ndl_acquire_slot(uint32_t slot_index);
void ms_ndl_release_slot(uint32_t slot_index);

int ms_ndl_compare_peek(MsNativeCompareSpan* out);
int ms_ndl_compare_pop(MsNativeCompareSpan* out);
void ms_ndl_record_compare_result(uint32_t compared_draws,
                                  uint32_t mismatched_draws,
                                  uint32_t end_state_mismatches);

void ms_ndl_get_counters(MsNativePassCounters* out);
void ms_ndl_log_counters(void);

/* FNV-1a 64 over FIFO words 1..word_count-1 in FIFO order. Word 0 is left out
 * because the native mode marker replaces it. The producer stores the value in
 * MsNativeDrawPass.fifo_hash. The consumer computes it again over the guest
 * bytes at walk time. A different value means that the span changed after the
 * producer compiled it. */
uint64_t ms_ndl_span_hash(const uint8_t* fifo_bytes_be, uint32_t word_count);

/* Pure FIFO span compiler (reads big-endian guest FIFO words). */
MsNativeFallbackReason ms_ndl_compile_fifo_span(const uint8_t* fifo_bytes_be,
                                                uint32_t word_count,
                                                uint32_t fifo_start_ea,
                                                uint32_t fifo_end_ea,
                                                uint32_t slot_index,
                                                uint32_t pass_id,
                                                uint64_t frame_index,
                                                MsNativeDrawPass* out_pass,
                                                uint32_t* out_partial_draws);

/* Replay helpers driving the caller's real rsx_process_method() decoder. */
void ms_ndl_replay_group_state(const MsNativeDrawPass* pass,
                               uint32_t group_index,
                               MsNativeMethodApplyFn apply_fn,
                               void* userdata);

void ms_ndl_replay_draw_state(const MsNativeDrawPass* pass,
                              uint32_t draw_index,
                              MsNativeMethodApplyFn apply_fn,
                              void* userdata);

/* Consumer walk of one pass. `walk` is the decoder state at the marker.
 *   last_epoch = 0
 *   for each group g in order:
 *     ms_ndl_replay_group_state(pass, g, apply, &walk)
 *     for each draw d of g in order:
 *       ms_ndl_replay_draw_state(pass, d, apply, &walk)
 *       if d.begin_epoch_offset != last_epoch:
 *         if last_epoch != 0: apply(NV4097_SET_BEGIN_END, 0)
 *         apply(NV4097_SET_BEGIN_END, d.prim_type)
 *         last_epoch = d.begin_epoch_offset; ++replayed_begins
 *   if last_epoch != 0: apply(NV4097_SET_BEGIN_END, 0)
 *   ms_ndl_replay_end_state(pass, apply, &walk, replayed_begins, &extra)
 *   walk.begin_epoch += extra
 * A BEGIN..END that spans two groups keeps one SET_BEGIN_END pair, so a strip
 * or a fan does not restart at a group boundary. At each draw the value fields
 * of `walk` equal the decoder state of the guest FIFO at that draw, with one
 * exception. `transform_program_load` is a write cursor. It can differ between
 * the loads of the pass. It is equal again after ms_ndl_replay_end_state.
 * The vertex constants are exact at each draw: the walk applies each
 * SET_TRANSFORM_CONSTANT_LOAD word and each constant word of the span through
 * the decoder in FIFO order, so `transform_constant_load`,
 * `vertex_constants_seq`, `vertex_constants_slot_seq[]`,
 * `vertex_constants_lo`, `vertex_constants_hi` and `vertex_constants_dirty`
 * equal the guest state.
 *
 * ms_ndl_replay_end_state applies every last register write, every constant
 * word after the last group and every VP upload of the pass in FIFO order and
 * performs no SET_BEGIN_END. The value fields of the decoder state then equal
 * the state after the guest FIFO, with these exceptions. The replay does not
 * reproduce the *_dirty flags of the other families or vp_ucode_epoch. It does
 * not reproduce vp_dirty when the guest changes the program start and returns
 * to the value of the walk; no code reads vp_dirty. After the replay each other
 * dirty flag that the guest FIFO leaves set is also set. The walk performed
 * `replayed_begins` SET_BEGIN_END begins; the guest FIFO performed
 * end_state.begin_end_count. When the guest FIFO performed more begins, the
 * replay sends one SET_BEGIN_END(final_prim_type) and SET_BEGIN_END(0) pair
 * before the end writes. The pair sets primitive_type to the final value and
 * raises begin_epoch by 1. The caller adds `*out_begin_epoch_extra` to its
 * rsx_state.begin_epoch for the remaining begins. */
void ms_ndl_replay_end_state(const MsNativeDrawPass* pass,
                             MsNativeMethodApplyFn apply_fn,
                             void* userdata,
                             uint32_t replayed_begins,
                             uint32_t* out_begin_epoch_extra);

#ifdef __cplusplus
}
#endif

#endif /* MOTORSTORM_NATIVE_DRAW_LIST_H */
