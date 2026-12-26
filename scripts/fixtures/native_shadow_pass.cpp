/* Fixture of scripts/check_native_shadow_pass.py: the native shadow pass
 * producer in src/motorstorm/shadow_pass.cpp.
 *
 * Links the producer (MOTORSTORM_SHADOW_PASS_FIXTURE), the production decoder
 * (vendor/ps3recomp/libs/video/rsx_commands.c) and the production state keys
 * of rsx_d3d12_backend.c. The check writes the keys into
 * native_shadow_pass_backend_keys.h in the build directory.
 *
 * Reference result, independent of the producer:
 *  - The decoder rsx_process_method gives the guest state after each method.
 *  - A group starts at a draw when a group register gets its first write of
 *    the pass, when a write gives a register a new value, or when the guest
 *    stores a VP word since the previous draw.
 *  - Two TRIANGLES chunks merge when they are in the same BEGIN..END, have
 *    the same indexed flag, are contiguous, have no state change since the
 *    previous chunk, and keep the count limit.
 */
#include "motorstorm/native_draw_list.h"
#include "rsx_commands.h"

#include <atomic>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <thread>
#include <vector>

extern "C" {
#include "rsx_mrt_masks.h"
#include "native_shadow_pass_backend_keys.h"
}

struct ppu_context {
    int unused;
};

/* Entry points of the producer: the lifted originals call them. */
void native_shadow_pass_scope(ppu_context* ctx);
void native_shadow_pass_list(ppu_context* ctx);

/* Exports of the producer under MOTORSTORM_SHADOW_PASS_FIXTURE. */
extern "C" {
void ms_shadow_pass_fixture_reset(const char* mode_override, uint32_t context_addr,
                                  uint32_t ctrl_ptr_addr);
int ms_shadow_pass_fixture_parse_mode(const char* value, int* out_mode);
int ms_shadow_pass_fixture_benign(uint32_t method);
uint32_t ms_shadow_pass_fixture_scalar_count(void);
int ms_shadow_pass_fixture_scalar_method(uint32_t scalar_id, uint32_t* out_method);
void ms_shadow_pass_fixture_group_key(const uint32_t* present, const uint32_t* value,
                                      MsNativeGroupKey* out);
}

namespace {

int g_failures = 0;

#define CHECK(cond)                                                                  \
    do {                                                                             \
        if (!(cond)) {                                                               \
            std::fprintf(stderr, "FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond);     \
            ++g_failures;                                                            \
            return 1;                                                                \
        }                                                                            \
    } while (0)

constexpr uint32_t kGuestBytes = 0x00100000u;
uint8_t g_guest[kGuestBytes];

/* Addresses inside the guest memory of the fixture. vm_base is byte 0. */
constexpr uint32_t kCtxAddr = 0x100u;     /* CellGcmContext: begin, end, current */
constexpr uint32_t kCtrlPtrAddr = 0x110u; /* holds the address of the control block */
constexpr uint32_t kCtrlAddr = 0x120u;    /* CellGcmControl: put, get, ref */
constexpr uint32_t kFifoBegin = 0x1000u;
constexpr uint32_t kFifoEnd = 0x80000u;

constexpr uint32_t kPrimTriangles = 5u;
constexpr uint32_t kPrimStrip = 6u;
constexpr uint32_t kPrimFan = 7u;
constexpr uint32_t kPrimQuads = 8u;
constexpr uint32_t kPrimPolygon = 10u;

/* Method addresses without a name in rsx_commands.h. */
constexpr uint32_t M_VIEWPORT_OFFSET = 0x0A20u;
constexpr uint32_t M_VIEWPORT_SCALE = 0x0A30u;
constexpr uint32_t M_FOG_MODE = 0x08CCu;
constexpr uint32_t M_FOG_PARAM0 = 0x08D0u;
constexpr uint32_t M_FOG_PARAM1 = 0x08D4u;
constexpr uint32_t M_VDATA_2F = 0x1880u;
constexpr uint32_t M_VDATA_2S = 0x1900u;
constexpr uint32_t M_VDATA_4UB = 0x1940u;
constexpr uint32_t M_VDATA_4S = 0x1980u;
constexpr uint32_t M_VDATA_4F = 0x1C00u;
constexpr uint32_t M_FREQ_DIVIDER = 0x1FC0u;

/* What the lifted RenderList::Render does in the fixture. */
struct ListPlan {
    const std::vector<uint8_t>* span = nullptr; /* FIFO bytes that the original appends */
    uint32_t cur_delta = 0u;                    /* extra change of current after the append */
    uint32_t begin_delta = 0u;                  /* change of begin by the original */
    uint32_t end_delta = 0u;                    /* change of end by the original */
    uint32_t put_delta = 0u;                    /* change of put by the original */
    bool scope_calls_list = true;
    uint32_t list_calls = 0u;
};
ListPlan g_plan;

} // namespace

extern "C" {
uint8_t* vm_base = g_guest;
uint32_t ppu_hle_inject_base = 0u;

void ps3_ms(const char* key) { (void)key; }

uint32_t vm_read32(uint64_t addr) {
    if (addr > static_cast<uint64_t>(kGuestBytes - 4u)) {
        std::fprintf(stderr, "vm_read32 outside guest memory: 0x%llx\n",
                     static_cast<unsigned long long>(addr));
        std::abort();
    }
    const uint8_t* p = g_guest + addr;
    return (static_cast<uint32_t>(p[0]) << 24) | (static_cast<uint32_t>(p[1]) << 16) |
           (static_cast<uint32_t>(p[2]) << 8) | static_cast<uint32_t>(p[3]);
}

void vm_write32(uint64_t addr, uint32_t val) {
    if (addr > static_cast<uint64_t>(kGuestBytes - 4u)) {
        std::fprintf(stderr, "vm_write32 outside guest memory: 0x%llx\n",
                     static_cast<unsigned long long>(addr));
        std::abort();
    }
    uint8_t* p = g_guest + addr;
    p[0] = static_cast<uint8_t>(val >> 24);
    p[1] = static_cast<uint8_t>(val >> 16);
    p[2] = static_cast<uint8_t>(val >> 8);
    p[3] = static_cast<uint8_t>(val);
}
} // extern "C"

void game_original_shadow_pass_list(ppu_context* ctx) {
    (void)ctx;
    ++g_plan.list_calls;
    const uint32_t cur = vm_read32(kCtxAddr + 8u);
    uint32_t size = 0u;
    if (g_plan.span) {
        size = static_cast<uint32_t>(g_plan.span->size());
        for (uint32_t i = 0u; i < size; ++i) {
            g_guest[static_cast<size_t>(cur) + i] = (*g_plan.span)[i];
        }
    }
    vm_write32(kCtxAddr + 8u, cur + size + g_plan.cur_delta);
    vm_write32(kCtxAddr + 0u, vm_read32(kCtxAddr + 0u) + g_plan.begin_delta);
    vm_write32(kCtxAddr + 4u, vm_read32(kCtxAddr + 4u) + g_plan.end_delta);
    vm_write32(kCtrlAddr + 0u, vm_read32(kCtrlAddr + 0u) + g_plan.put_delta);
}

void game_original_shadow_pass_scope(ppu_context* ctx) {
    /* ShadowMapModule::GenShadowMap calls RenderList::Render. */
    if (g_plan.scope_calls_list) native_shadow_pass_list(ctx);
}

namespace {

/* ----------------------------------------------------------------- FIFO --- */

struct Fifo {
    std::vector<uint8_t> bytes;
    /* Supported method words in FIFO order. One entry per draw word. */
    std::vector<uint32_t> log_method;
    std::vector<uint32_t> log_data;

    uint32_t word_count() const { return static_cast<uint32_t>(bytes.size() / 4u); }
    size_t byte_count() const { return bytes.size(); }

    void word(uint32_t w) {
        bytes.push_back(static_cast<uint8_t>(w >> 24));
        bytes.push_back(static_cast<uint8_t>(w >> 16));
        bytes.push_back(static_cast<uint8_t>(w >> 8));
        bytes.push_back(static_cast<uint8_t>(w));
    }
    /* type 0 (increasing) or type 2 (non-increasing) packet, subchannel 0 */
    void packet(uint32_t method, const uint32_t* data, uint32_t n, bool increasing) {
        word((increasing ? 0u : 0x40000000u) | (n << 18) | method);
        for (uint32_t i = 0u; i < n; ++i) word(data[i]);
    }
    void log(uint32_t method, uint32_t data) {
        log_method.push_back(method);
        log_data.push_back(data);
    }
    void write(uint32_t method, uint32_t data) {
        packet(method, &data, 1u, true);
        log(method, data);
    }
    void write_inc(uint32_t method, const uint32_t* data, uint32_t n) {
        packet(method, data, n, true);
        for (uint32_t i = 0u; i < n; ++i) log(method + 4u * i, data[i]);
    }
    void write_ni(uint32_t method, const uint32_t* data, uint32_t n) {
        packet(method, data, n, false);
        for (uint32_t i = 0u; i < n; ++i) log(method, data[i]);
    }
    void begin(uint32_t prim) { write(NV4097_SET_BEGIN_END, prim); }
    void end() { write(NV4097_SET_BEGIN_END, 0u); }
    /* The packet shape of Ice::Render::DrawElements: one word per 256 indices. */
    void draw(bool indexed, uint32_t first, uint32_t count, bool one_packet) {
        const uint32_t method = indexed ? NV4097_DRAW_INDEX_ARRAY : NV4097_DRAW_ARRAYS;
        std::vector<uint32_t> words;
        uint32_t n = count;
        while (n > 256u) {
            words.push_back((255u << 24) | (first & 0xFFFFFFu));
            first += 256u;
            n -= 256u;
        }
        words.push_back(((n - 1u) << 24) | (first & 0xFFFFFFu));
        if (one_packet) {
            packet(method, words.data(), static_cast<uint32_t>(words.size()), false);
            for (uint32_t w : words) log(method, w);
        } else {
            for (uint32_t w : words) write(method, w);
        }
    }
};

uint32_t be32(const uint8_t* p) {
    return (static_cast<uint32_t>(p[0]) << 24) | (static_cast<uint32_t>(p[1]) << 16) |
           (static_cast<uint32_t>(p[2]) << 8) | static_cast<uint32_t>(p[3]);
}

uint32_t float_bits(float f) {
    uint32_t b;
    std::memcpy(&b, &f, 4u);
    return b;
}

/* ------------------------------------------------------------- tracker --- */

/* Keys of the registers that the producer tracks. */
constexpr uint32_t kKeyCount = 0x4400u;
constexpr uint32_t kKeyConst = 0x0000u;     /* slot * 4 + lane */
constexpr uint32_t kKeyScalar = 0x1000u;    /* method / 4 */
constexpr uint32_t kKeyFragTex = 0x2000u;   /* unit * 16 + register; 8 = control3 */
constexpr uint32_t kKeyVertexTex = 0x3000u; /* unit * 16 + register */
constexpr uint32_t kKeyAttrOffset = 0x4000u;
constexpr uint32_t kKeyAttrFormat = 0x4100u;
constexpr uint32_t kKeyInline = 0x4200u; /* attr * 4 + lane */
constexpr uint32_t kKeyGeometry = 0x4300u;

/* Independent rule for group boundaries and per-draw state deltas. A register
 * is pending when the pass writes it for the first time or with a new value.
 * A constant word is always pending: the list keeps each word. */
struct Tracker {
    std::vector<uint8_t> seen;
    std::vector<uint32_t> last;
    std::vector<uint8_t> is_scalar;
    bool const_load_known = false;
    uint32_t const_load = 0u;
    uint32_t vp_write = 0u;
    bool group_event = false; /* group register pending since the previous draw */
    bool draw_event = false;  /* per-draw register pending since the previous draw */

    Tracker() : seen(kKeyCount, 0u), last(kKeyCount, 0u), is_scalar(0x800u, 0u) {
        const uint32_t n = ms_shadow_pass_fixture_scalar_count();
        for (uint32_t id = 0u; id < n; ++id) {
            uint32_t m = 0u;
            if (ms_shadow_pass_fixture_scalar_method(id, &m)) is_scalar[m >> 2] = 1u;
        }
    }

    void touch(uint32_t key, uint32_t value, bool group) {
        if (!seen[key] || last[key] != value) {
            if (group) {
                group_event = true;
            } else {
                draw_event = true;
            }
        }
        seen[key] = 1u;
        last[key] = value;
    }

    void on_write(uint32_t m, uint32_t d) {
        if (m >= NV4097_SET_TRANSFORM_CONSTANT && m < 0x1F80u) {
            if (!const_load_known) return;
            const uint32_t r = (m - NV4097_SET_TRANSFORM_CONSTANT) >> 2;
            const uint32_t slot = const_load + (r >> 2);
            if (slot < 512u) {
                group_event = true;
                touch(kKeyConst + slot * 4u + (r & 3u), d, true);
            }
        } else if (m == NV4097_SET_TRANSFORM_CONSTANT_LOAD) {
            const_load_known = true;
            const_load = d;
            group_event = true;
        } else if (m == NV4097_SET_TRANSFORM_PROGRAM_LOAD) {
            vp_write = d * 16u;
        } else if (m >= NV4097_SET_TRANSFORM_PROGRAM && m < 0x0C00u) {
            /* The decoder stores a word while the cursor and the word fit. */
            if (vp_write + 4u <= 16384u) {
                vp_write += 4u;
                group_event = true;
            }
        } else if (m >= NV4097_SET_VERTEX_DATA_ARRAY_OFFSET &&
                   m < NV4097_SET_VERTEX_DATA_ARRAY_OFFSET + 16u * 4u) {
            touch(kKeyAttrOffset + ((m - NV4097_SET_VERTEX_DATA_ARRAY_OFFSET) >> 2), d, false);
        } else if (m >= NV4097_SET_VERTEX_DATA_ARRAY_FORMAT &&
                   m < NV4097_SET_VERTEX_DATA_ARRAY_FORMAT + 16u * 4u) {
            touch(kKeyAttrFormat + ((m - NV4097_SET_VERTEX_DATA_ARRAY_FORMAT) >> 2), d, false);
        } else if (m == NV4097_SET_INDEX_ARRAY_ADDRESS) {
            touch(kKeyGeometry + 0u, d, false);
        } else if (m == NV4097_SET_INDEX_ARRAY_DMA) {
            touch(kKeyGeometry + 1u, d, false);
        } else if (m == NV4097_SET_RESTART_INDEX_ENABLE) {
            touch(kKeyGeometry + 2u, d, false);
        } else if (m == NV4097_SET_RESTART_INDEX) {
            touch(kKeyGeometry + 3u, d, false);
        } else if (m == M_FREQ_DIVIDER) {
            touch(kKeyGeometry + 4u, d, false);
        } else if (m >= M_VDATA_4F && m < M_VDATA_4F + 16u * 16u) {
            touch(kKeyInline + ((m - M_VDATA_4F) >> 2), d, false);
        } else if (m >= M_VDATA_2F && m < M_VDATA_2F + 16u * 8u) {
            const uint32_t rel = m - M_VDATA_2F;
            touch(kKeyInline + ((rel >> 3) << 2) + ((rel >> 2) & 1u), d, false);
        } else if (m >= M_VDATA_2S && m < M_VDATA_2S + 16u * 4u) {
            const uint32_t attr = (m - M_VDATA_2S) >> 2;
            touch(kKeyInline + attr * 4u + 0u, float_bits(static_cast<float>(static_cast<int16_t>(d & 0xFFFFu))), false);
            touch(kKeyInline + attr * 4u + 1u, float_bits(static_cast<float>(static_cast<int16_t>(d >> 16))), false);
        } else if (m >= M_VDATA_4UB && m < M_VDATA_4UB + 16u * 4u) {
            const uint32_t attr = (m - M_VDATA_4UB) >> 2;
            for (uint32_t c = 0u; c < 4u; ++c) {
                const float f = static_cast<float>((d >> (8u * c)) & 0xFFu) / 255.0f;
                touch(kKeyInline + attr * 4u + c, float_bits(f), false);
            }
        } else if (m >= M_VDATA_4S && m < M_VDATA_4S + 16u * 8u) {
            const uint32_t rel = m - M_VDATA_4S;
            const uint32_t attr = rel >> 3;
            const uint32_t half = (rel >> 2) & 2u;
            touch(kKeyInline + attr * 4u + half, float_bits(static_cast<float>(static_cast<int16_t>(d & 0xFFFFu))), false);
            touch(kKeyInline + attr * 4u + half + 1u, float_bits(static_cast<float>(static_cast<int16_t>(d >> 16))), false);
        } else if ((m >> 2) < 0x800u && is_scalar[m >> 2]) {
            touch(kKeyScalar + (m >> 2), d, true);
        } else if (m >= NV4097_SET_TEXTURE_OFFSET && m < NV4097_SET_TEXTURE_OFFSET + 16u * 0x20u) {
            const uint32_t rel = m - NV4097_SET_TEXTURE_OFFSET;
            touch(kKeyFragTex + (rel / 0x20u) * 16u + ((rel % 0x20u) >> 2), d, true);
        } else if (m >= NV4097_SET_TEXTURE_CONTROL3 && m < NV4097_SET_TEXTURE_CONTROL3 + 16u * 4u) {
            touch(kKeyFragTex + ((m - NV4097_SET_TEXTURE_CONTROL3) >> 2) * 16u + 8u, d, true);
        } else if (m >= NV4097_SET_VERTEX_TEXTURE_OFFSET &&
                   m < NV4097_SET_VERTEX_TEXTURE_OFFSET + 4u * 0x20u) {
            const uint32_t rel = m - NV4097_SET_VERTEX_TEXTURE_OFFSET;
            touch(kKeyVertexTex + (rel / 0x20u) * 16u + ((rel % 0x20u) >> 2), d, true);
        }
        /* Benign methods, NOP words and SET_BEGIN_END change no state. */
    }
};

/* ----------------------------------------------------------- reference --- */

struct RefDraw {
    bool indexed;
    bool same_begin; /* the previous draw word is in the same BEGIN..END */
    uint32_t restart_local; /* last SET_RESTART_INDEX_ENABLE value written in the pass, else 0 */
    uint32_t prim;
    uint32_t first;
    uint32_t count;
    rsx_state snap; /* decoder state at the draw callback */
};

struct RefMerged {
    bool indexed;
    uint32_t prim;
    uint32_t first;
    uint32_t count;
    uint32_t first_raw; /* index into Ref::raw */
    uint32_t group;
};

struct Ref {
    std::vector<RefDraw> raw;    /* one entry per draw word */
    std::vector<RefMerged> merged; /* one entry per expected MsNativeDraw */
    rsx_state pre;               /* decoder state before the span */
    rsx_state final;             /* decoder state after the span */
};

struct Recorder {
    Ref* ref = nullptr;
    const rsx_state* st = nullptr;
    uint32_t prev_epoch = 0u;
    bool prev_valid = false;
};
Recorder g_rec;

void rec_draw(uint32_t prim, uint32_t first, uint32_t count, bool indexed) {
    RefDraw d{};
    d.indexed = indexed;
    d.prim = prim;
    d.first = first;
    d.count = count;
    d.same_begin = g_rec.prev_valid && g_rec.prev_epoch == g_rec.st->begin_epoch;
    g_rec.prev_valid = true;
    g_rec.prev_epoch = g_rec.st->begin_epoch;
    d.snap = *g_rec.st;
    g_rec.ref->raw.push_back(d);
}

void rec_arrays(void*, uint32_t prim, uint32_t first, uint32_t count) {
    rec_draw(prim, first, count, false);
}

void rec_indexed(void*, uint32_t prim, uint32_t first, uint32_t count) {
    rec_draw(prim, first, count, true);
}

void decode(const Fifo& f, rsx_state* st) {
    const uint32_t n = f.word_count();
    std::vector<uint32_t> words(n);
    for (uint32_t i = 0u; i < n; ++i) {
        words[i] = be32(f.bytes.data() + static_cast<size_t>(i) * 4u);
    }
    (void)rsx_process_command_buffer(st, words.data(), n * 4u);
}

/* Decodes the span with the production decoder and applies the reference rule. */
void build_reference(const Fifo& pre, const Fifo& span, Ref* ref) {
    rsx_state st;
    rsx_state_init(&st);
    decode(pre, &st);
    ref->pre = st;

    Tracker tr;
    g_rec = Recorder{};
    g_rec.ref = ref;
    g_rec.st = &st;
    rsx_backend backend{};
    backend.draw_arrays = rec_arrays;
    backend.draw_indexed = rec_indexed;
    rsx_set_backend(&backend);
    decode(span, &st);
    rsx_set_backend(nullptr);
    ref->final = st;

    size_t k = 0u;
    uint32_t group = 0u;
    for (size_t i = 0u; i < span.log_method.size(); ++i) {
        const uint32_t m = span.log_method[i];
        if (m != NV4097_DRAW_INDEX_ARRAY && m != NV4097_DRAW_ARRAYS) {
            tr.on_write(m, span.log_data[i]);
            continue;
        }
        const bool group_pending = tr.group_event;
        const bool draw_pending = tr.draw_event;
        tr.group_event = false;
        tr.draw_event = false;
        const RefDraw& d = ref->raw[k];
        /* The bit is the last value written in the pass, as the header says. */
        ref->raw[k].restart_local =
            tr.seen[kKeyGeometry + 2u] ? tr.last[kKeyGeometry + 2u] : 0u;
        bool merge = false;
        if (k > 0u) {
            const RefDraw& p = ref->raw[k - 1u];
            merge = p.prim == kPrimTriangles && d.prim == kPrimTriangles &&
                    p.indexed == d.indexed && d.same_begin && !group_pending && !draw_pending &&
                    p.first + p.count == d.first &&
                    ref->merged.back().count + d.count <= MS_NDL_MAX_VERTICES_PER_DRAW;
        }
        if (merge) {
            ref->merged.back().count += d.count;
        } else {
            if (k > 0u && (group_pending || ref->raw[k - 1u].prim != d.prim)) ++group;
            RefMerged mm{};
            mm.indexed = d.indexed;
            mm.prim = d.prim;
            mm.first = d.first;
            mm.count = d.count;
            mm.first_raw = static_cast<uint32_t>(k);
            mm.group = group;
            ref->merged.push_back(mm);
        }
        ++k;
    }
}

/* ---------------------------------------------------------- comparison --- */

/* Fields that the walk does not reproduce: the dirty flags of the families
 * that keep one delta per register, and the epoch of the vertex program.
 * The vertex constants are not here. The walk applies each constant word of
 * the span, so their counters, load cursor, dirty range and dirty flag are
 * compared exactly. */
void clear_excluded(rsx_state* s, bool per_draw) {
    s->surface_dirty = 0;
    s->viewport_dirty = 0;
    s->blend_dirty = 0;
    s->depth_dirty = 0;
    s->stencil_dirty = 0;
    s->texture_dirty = 0;
    s->vertex_dirty = 0;
    s->shader_dirty = 0;
    s->vp_dirty = 0;
    s->color_mask_dirty = 0;
    s->alpha_dirty = 0;
    s->vp_ucode_epoch = 0u;
    for (uint32_t i = 0u; i < 16u; ++i) s->textures[i].dirty = 0;
    for (uint32_t i = 0u; i < 4u; ++i) s->vertex_textures[i].dirty = 0;
    if (per_draw) {
        /* The write cursor of the vertex program. It is equal again after
         * ms_ndl_replay_end_state. */
        s->transform_program_load = 0u;
    }
}

struct FieldName {
    const char* name;
    size_t offset;
};
#define FIELD(n) {#n, offsetof(rsx_state, n)}
const FieldName kFields[] = {
    FIELD(surface_format),       FIELD(viewport_x),            FIELD(scissor_x),
    FIELD(blend_enable),         FIELD(depth_test_enable),     FIELD(depth_func),
    FIELD(depth_mask),           FIELD(stencil_test_enable),   FIELD(stencil_func),
    FIELD(stencil_ref),          FIELD(cull_face_enable),      FIELD(cull_face),
    FIELD(front_face),           FIELD(poly_offset_factor),    FIELD(color_mask),
    FIELD(color_mask_mrt),       FIELD(alpha_test_enable),     FIELD(alpha_func),
    FIELD(alpha_ref),            FIELD(fog_mode),              FIELD(fog_param0),
    FIELD(fog_param1),           FIELD(textures),              FIELD(vertex_textures),
    FIELD(vertex_attribs),       FIELD(vertex_data4f),         FIELD(frequency_divider_op),
    FIELD(primitive_type),       FIELD(in_begin_end),          FIELD(begin_epoch),
    FIELD(index_array_offset),   FIELD(index_array_dma),       FIELD(restart_index_enable),
    FIELD(restart_index),        FIELD(viewport_offset),       FIELD(viewport_scale),
    FIELD(shader_program),       FIELD(shader_control),        FIELD(fragment_program_addr),
    FIELD(vertex_attrib_output_mask), FIELD(vertex_attrib_input_mask),
    FIELD(transform_branch_bits), FIELD(transform_program_load),
    FIELD(transform_program_start), FIELD(transform_constant_load), FIELD(shader_dirty),
    FIELD(vertex_constants),     FIELD(vertex_constants_lo),   FIELD(vertex_constants_hi),
    FIELD(vertex_constants_seq), FIELD(vertex_constants_slot_seq),
    FIELD(vp_ucode),             FIELD(vp_ucode_write),        FIELD(vp_ucode_bytes),
    FIELD(vp_ucode_epoch),       FIELD(vp_dirty),              FIELD(surface_dirty),
    FIELD(viewport_dirty),       FIELD(blend_dirty),           FIELD(depth_dirty),
    FIELD(stencil_dirty),        FIELD(texture_dirty),         FIELD(vertex_dirty),
};
#undef FIELD

ptrdiff_t first_diff(const rsx_state& a, const rsx_state& b) {
    const uint8_t* pa = reinterpret_cast<const uint8_t*>(&a);
    const uint8_t* pb = reinterpret_cast<const uint8_t*>(&b);
    for (size_t i = 0u; i < sizeof(rsx_state); ++i) {
        if (pa[i] != pb[i]) return static_cast<ptrdiff_t>(i);
    }
    return -1;
}

void describe_diff(const char* what, uint32_t index, const rsx_state& a, const rsx_state& b,
                   ptrdiff_t off, char* why, size_t why_len) {
    const char* name = "?";
    size_t best = 0u;
    bool any = false;
    for (const FieldName& f : kFields) {
        if (f.offset <= static_cast<size_t>(off) && (!any || f.offset >= best)) {
            best = f.offset;
            name = f.name;
            any = true;
        }
    }
    const uint8_t* pa = reinterpret_cast<const uint8_t*>(&a);
    const uint8_t* pb = reinterpret_cast<const uint8_t*>(&b);
    uint32_t wa = 0u;
    uint32_t wb = 0u;
    std::memcpy(&wa, pa + static_cast<size_t>(off), 4u);
    std::memcpy(&wb, pb + static_cast<size_t>(off), 4u);
    std::snprintf(why, why_len, "%s %u: rsx_state.%s differs (guest 0x%08x, walk 0x%08x)",
                  what, index, name, wa, wb);
}

void apply_method(void* userdata, uint32_t method, uint32_t data) {
    rsx_process_method(static_cast<rsx_state*>(userdata), method, data);
}

/* The bits when `on` is set, else 0. */
uint16_t flag_bits(bool on, uint16_t bits) {
    return on ? bits : 0u;
}

/* The consumer walk that the header comment of ms_ndl_replay_end_state gives.
 * A backend with no callback makes SET_BEGIN_END clear the dirty flags as in
 * the guest decode. No draw word is sent. */
void walk_pass(const MsNativeDrawPass* pass, const rsx_state& pre, std::vector<rsx_state>* snaps,
               rsx_state* out) {
    rsx_backend clear_backend{};
    rsx_backend* saved = rsx_get_backend();
    rsx_set_backend(&clear_backend);
    rsx_state walk = pre;
    uint32_t last_epoch = 0u;
    uint32_t replayed = 0u;
    snaps->clear();
    for (uint32_t g = 0u; g < pass->group_count; ++g) {
        const MsNativeGroup& grp = pass->groups[g];
        ms_ndl_replay_group_state(pass, g, apply_method, &walk);
        for (uint32_t i = 0u; i < grp.draw_count; ++i) {
            const uint32_t di = grp.first_draw + i;
            const MsNativeDraw& d = pass->draws[di];
            ms_ndl_replay_draw_state(pass, di, apply_method, &walk);
            if (d.begin_epoch_offset != last_epoch) {
                if (last_epoch != 0u) rsx_process_method(&walk, NV4097_SET_BEGIN_END, 0u);
                rsx_process_method(&walk, NV4097_SET_BEGIN_END, d.prim_type);
                last_epoch = d.begin_epoch_offset;
                ++replayed;
            }
            snaps->push_back(walk);
        }
    }
    if (last_epoch != 0u) rsx_process_method(&walk, NV4097_SET_BEGIN_END, 0u);
    uint32_t extra = 0u;
    ms_ndl_replay_end_state(pass, apply_method, &walk, replayed, &extra);
    walk.begin_epoch += extra;
    rsx_set_backend(saved);
    *out = walk;
}

/* Compiles the span and compares the pass with the reference. */
bool check_span(const Fifo& pre, const Fifo& span, char* why, size_t why_len) {
    Ref ref;
    build_reference(pre, span, &ref);

    static MsNativeDrawPass pass;
    uint32_t partial = 0u;
    const uint32_t words = span.word_count();
    const MsNativeFallbackReason reason = ms_ndl_compile_fifo_span(
        span.bytes.data(), words, kFifoBegin,
        kFifoBegin + static_cast<uint32_t>(span.byte_count()), 2u, 77u, 5u, &pass, &partial);
    if (ref.raw.empty()) {
        /* A span without a draw gives no pass. Malformed words keep their
         * own reason. */
        if (reason != MS_NDL_FB_EMPTY_SPAN || partial != 0u) {
            std::snprintf(why, why_len, "span without a draw: compile returned %s (partial %u)",
                          ms_ndl_fallback_reason_name(reason), partial);
            return false;
        }
        return true;
    }
    if (reason != MS_NDL_FB_NONE) {
        std::snprintf(why, why_len, "compile returned %s (partial draws %u)",
                      ms_ndl_fallback_reason_name(reason), partial);
        return false;
    }
    if (pass.abi_version != MS_NDL_ABI_VERSION || pass.pass_id != 77u ||
        pass.frame_index != 5u || pass.slot_index != 2u ||
        pass.fifo_start_ea != kFifoBegin ||
        pass.fifo_end_ea != kFifoBegin + static_cast<uint32_t>(span.byte_count()) ||
        pass.fifo_word_count != words ||
        pass.fifo_hash != ms_ndl_span_hash(span.bytes.data(), words) ||
        partial != pass.draw_count) {
        std::snprintf(why, why_len, "header fields");
        return false;
    }
    if (pass.draw_count != ref.merged.size() || ref.raw.size() < ref.merged.size()) {
        std::snprintf(why, why_len, "draw count %u, reference %u", pass.draw_count,
                      static_cast<uint32_t>(ref.merged.size()));
        return false;
    }
    const uint32_t groups = ref.merged.empty() ? 0u : ref.merged.back().group + 1u;
    if (pass.group_count != groups) {
        std::snprintf(why, why_len, "group count %u, reference %u", pass.group_count, groups);
        return false;
    }
    std::vector<uint32_t> gfirst(groups, 0u);
    std::vector<uint32_t> gcount(groups, 0u);
    for (uint32_t i = 0u; i < ref.merged.size(); ++i) {
        const uint32_t g = ref.merged[i].group;
        if (++gcount[g] == 1u) gfirst[g] = i;
    }
    /* The groups take the VP uploads in FIFO order from the first one. An
     * upload after the last draw belongs to the end state only. */
    uint32_t vp_seen = 0u;
    for (uint32_t g = 0u; g < groups; ++g) {
        const MsNativeGroup& grp = pass.groups[g];
        if (grp.first_draw != gfirst[g] || grp.draw_count != gcount[g] ||
            grp.key.prim_type != ref.merged[gfirst[g]].prim || grp.vp_upload_first != vp_seen) {
            std::snprintf(why, why_len, "group %u: draws %u+%u, reference %u+%u, prim %u", g,
                          grp.first_draw, grp.draw_count, gfirst[g], gcount[g], grp.key.prim_type);
            return false;
        }
        vp_seen += grp.vp_upload_count;
    }

    std::vector<rsx_state> snaps;
    rsx_state walk_end{};
    walk_pass(&pass, ref.pre, &snaps, &walk_end);
    for (uint32_t i = 0u; i < pass.draw_count; ++i) {
        const MsNativeDraw& d = pass.draws[i];
        const RefMerged& m = ref.merged[i];
        const RefDraw& r0 = ref.raw[m.first_raw];
        const uint16_t record_flags = MS_NDL_DRAW_INDEXED | MS_NDL_DRAW_PRIM_CONTINUATION |
                                      MS_NDL_DRAW_RESTART_ENABLE;
        const uint16_t want_flags = static_cast<uint16_t>(
            flag_bits(m.indexed, MS_NDL_DRAW_INDEXED) |
            flag_bits(r0.same_begin, MS_NDL_DRAW_PRIM_CONTINUATION) |
            /* The bit is the last value written in the pass, as the header says. */
            flag_bits(r0.restart_local != 0u, MS_NDL_DRAW_RESTART_ENABLE));
        if (d.first_index != m.first || d.count != m.count || d.prim_type != m.prim ||
            d.group_index != m.group ||
            d.begin_epoch_offset != r0.snap.begin_epoch - ref.pre.begin_epoch ||
            (d.flags & record_flags) != want_flags) {
            std::snprintf(why, why_len,
                          "draw %u: first %u count %u prim %u group %u epoch %u flags 0x%x; "
                          "reference first %u count %u prim %u group %u flags 0x%x "
                          "(raw %u of %u, same_begin %d, words %u)",
                          i, d.first_index, d.count, d.prim_type, d.group_index,
                          d.begin_epoch_offset, d.flags & record_flags, m.first, m.count, m.prim,
                          m.group, want_flags, m.first_raw,
                          static_cast<uint32_t>(ref.raw.size()), r0.same_begin ? 1 : 0, words);
            return false;
        }
        /* An empty BEGIN..END raises begin_epoch of the guest. The walk adds
         * it at the end only, so the walk count is at most the guest count. */
        if (snaps[i].begin_epoch > r0.snap.begin_epoch ||
            snaps[i].begin_epoch <= ref.pre.begin_epoch ||
            r0.snap.begin_epoch <= ref.pre.begin_epoch) {
            std::snprintf(why, why_len, "draw %u: begin count %u, guest %u, entry %u", i,
                          snaps[i].begin_epoch, r0.snap.begin_epoch, ref.pre.begin_epoch);
            return false;
        }
        rsx_state a = r0.snap;
        rsx_state b = snaps[i];
        clear_excluded(&a, true);
        clear_excluded(&b, true);
        /* The count of BEGIN..END pairs is compared above and at the end. */
        a.begin_epoch = 0u;
        b.begin_epoch = 0u;
        const ptrdiff_t off = first_diff(a, b);
        if (off >= 0) {
            describe_diff("state at draw", i, a, b, off, why, why_len);
            return false;
        }
    }

    {
        rsx_state a = ref.final;
        rsx_state b = walk_end;
        clear_excluded(&a, false);
        clear_excluded(&b, false);
        const ptrdiff_t off = first_diff(a, b);
        if (off >= 0) {
            describe_diff("end state", 0u, a, b, off, why, why_len);
            return false;
        }
        const int* guest_flags[] = {
            &ref.final.surface_dirty, &ref.final.viewport_dirty, &ref.final.blend_dirty,
            &ref.final.depth_dirty,   &ref.final.stencil_dirty,  &ref.final.texture_dirty,
            &ref.final.vertex_dirty,  &ref.final.shader_dirty,   &ref.final.color_mask_dirty,
            &ref.final.alpha_dirty};
        const int* walk_flags[] = {
            &walk_end.surface_dirty, &walk_end.viewport_dirty, &walk_end.blend_dirty,
            &walk_end.depth_dirty,   &walk_end.stencil_dirty,  &walk_end.texture_dirty,
            &walk_end.vertex_dirty,  &walk_end.shader_dirty,   &walk_end.color_mask_dirty,
            &walk_end.alpha_dirty};
        for (size_t i = 0u; i < sizeof(guest_flags) / sizeof(guest_flags[0]); ++i) {
            if (*guest_flags[i] && !*walk_flags[i]) {
                std::snprintf(why, why_len, "dirty flag %u is clear after the walk",
                              static_cast<unsigned>(i));
                return false;
            }
        }
        for (uint32_t u = 0u; u < 16u; ++u) {
            if (ref.final.textures[u].dirty && !walk_end.textures[u].dirty) {
                std::snprintf(why, why_len, "texture %u dirty flag is clear after the walk", u);
                return false;
            }
        }
        if (walk_end.in_begin_end != 0) {
            std::snprintf(why, why_len, "walk ends inside BEGIN..END");
            return false;
        }
    }

    /* Table totals. */
    uint64_t attrs = 0u;
    uint64_t inl = 0u;
    for (uint32_t i = 0u; i < pass.draw_count; ++i) {
        attrs += pass.draws[i].attr_count;
        inl += pass.draws[i].inline_vdata_count;
    }
    uint64_t regs = 0u;
    uint64_t tex = 0u;
    uint64_t vp = 0u;
    uint64_t consts = 0u;
    for (uint32_t g = 0u; g < pass.group_count; ++g) {
        const MsNativeGroup& grp = pass.groups[g];
        regs += grp.reg_count;
        tex += grp.tex_count;
        vp += grp.vp_upload_count;
        if (grp.const_block_id != MS_NDL_NO_CONST_BLOCK) {
            consts += pass.const_blocks[grp.const_block_id].word_count;
        }
    }
    uint64_t vp_words = 0u;
    for (uint32_t i = 0u; i < pass.vp_upload_count; ++i) {
        vp_words += pass.vp_uploads[i].word_count;
    }
    if (attrs != pass.draw_attr_count || inl != pass.inline_vdata_count ||
        regs != pass.group_reg_write_count || tex != pass.tex_desc_count ||
        vp > pass.vp_upload_count ||
        consts + pass.end_state.const_write_count != pass.const_word_count ||
        vp_words != pass.vp_ucode_word_count ||
        pass.end_state.begin_end_count != ref.final.begin_epoch - ref.pre.begin_epoch ||
        pass.end_state.reg_write_count > MS_NDL_MAX_END_REG_WRITES) {
        std::snprintf(why, why_len,
                      "table totals: attrs %llu/%u inline %llu/%u regs %llu/%u tex %llu/%u "
                      "vp %llu/%u const %llu/%u vp words %llu/%u begins %u/%u end regs %u "
                      "end consts %u",
                      static_cast<unsigned long long>(attrs), pass.draw_attr_count,
                      static_cast<unsigned long long>(inl), pass.inline_vdata_count,
                      static_cast<unsigned long long>(regs), pass.group_reg_write_count,
                      static_cast<unsigned long long>(tex), pass.tex_desc_count,
                      static_cast<unsigned long long>(vp), pass.vp_upload_count,
                      static_cast<unsigned long long>(consts), pass.const_word_count,
                      static_cast<unsigned long long>(vp_words), pass.vp_ucode_word_count,
                      pass.end_state.begin_end_count,
                      ref.final.begin_epoch - ref.pre.begin_epoch, pass.end_state.reg_write_count,
                      pass.end_state.const_write_count);
        return false;
    }
    return true;
}

bool expect_reason(const Fifo& span, MsNativeFallbackReason want, char* why, size_t why_len) {
    static MsNativeDrawPass pass;
    uint32_t partial = 0u;
    const uint32_t words = span.word_count();
    const MsNativeFallbackReason reason = ms_ndl_compile_fifo_span(
        span.bytes.data(), words, kFifoBegin,
        kFifoBegin + static_cast<uint32_t>(span.byte_count()), 0u, 1u, 0u, &pass, &partial);
    if (reason != want) {
        std::snprintf(why, why_len, "compile returned %s, expected %s",
                      ms_ndl_fallback_reason_name(reason), ms_ndl_fallback_reason_name(want));
        return false;
    }
    return true;
}

/* ---------------------------------------------------------- generator --- */

struct Rng {
    uint32_t s;
    explicit Rng(uint32_t seed) : s(seed ? seed : 1u) {}
    uint32_t next() {
        s ^= s << 13;
        s ^= s >> 17;
        s ^= s << 5;
        return s;
    }
    uint32_t below(uint32_t n) { return n ? next() % n : 0u; }
    bool chance(uint32_t percent) { return below(100u) < percent; }
};

/* Word values with repeats, to hit writes with the same value. */
struct Values {
    std::vector<uint32_t> pool{0u,        1u,        0x0201u,   0x0207u,  0x0300u,
                               0x8006u,   0x800Au,   0x3F800000u, 0xBF800000u, 0u,
                               0x0404u,   0x0901u,   0x1E00u,   0x1500u,  0xFFFFFFFFu,
                               0x00FF0000u, 0x7F7F7F7Fu};
    uint32_t pick(Rng& rng) {
        if (rng.chance(60u)) return pool[rng.below(static_cast<uint32_t>(pool.size()))];
        return rng.next() >> (4u * rng.below(5u));
    }
};

/* Group registers of the producer with a value kind for the generator. */
struct ScalarGen {
    uint32_t method;
    uint32_t kind;
};
const ScalarGen kScalarGens[] = {
    {NV4097_SET_DEPTH_TEST_ENABLE, 1u},      {NV4097_SET_DEPTH_FUNC, 2u},
    {NV4097_SET_DEPTH_MASK, 1u},             {NV4097_SET_ALPHA_TEST_ENABLE, 1u},
    {NV4097_SET_ALPHA_FUNC, 2u},             {NV4097_SET_ALPHA_REF, 0u},
    {NV4097_SET_BLEND_ENABLE, 1u},          {NV4097_SET_BLEND_ENABLE_MRT, 3u},
    {NV4097_SET_BLEND_FUNC_SFACTOR, 4u},    {NV4097_SET_BLEND_FUNC_DFACTOR, 4u},
    {NV4097_SET_BLEND_EQUATION, 4u},
    {NV4097_SET_STENCIL_TEST_ENABLE, 1u},   {NV4097_SET_STENCIL_MASK, 0u},
    {NV4097_SET_STENCIL_FUNC, 2u},          {NV4097_SET_STENCIL_FUNC_REF, 0u},
    {NV4097_SET_STENCIL_FUNC_MASK, 0u},     {NV4097_SET_STENCIL_OP_FAIL, 5u},
    {NV4097_SET_STENCIL_OP_ZFAIL, 5u},      {NV4097_SET_STENCIL_OP_ZPASS, 5u},
    {NV4097_SET_CULL_FACE_ENABLE, 1u},      {NV4097_SET_CULL_FACE, 6u},
    {NV4097_SET_FRONT_FACE, 7u},            {NV4097_SET_POLY_OFFSET_FILL_ENABLE, 1u},
    {NV4097_SET_POLYGON_OFFSET_SCALE_FACTOR, 0u},
    {NV4097_SET_POLYGON_OFFSET_BIAS, 0u},   {NV4097_SET_COLOR_MASK, 0u},
    {NV4097_SET_COLOR_MASK_MRT, 0u},        {NV4097_SET_VIEWPORT_HORIZONTAL, 0u},
    {NV4097_SET_VIEWPORT_VERTICAL, 0u},     {M_VIEWPORT_OFFSET, 9u},
    {M_VIEWPORT_SCALE, 9u},                 {NV4097_SET_SCISSOR_HORIZONTAL, 0u},
    {NV4097_SET_SCISSOR_VERTICAL, 0u},      {M_FOG_MODE, 0u},
    {M_FOG_PARAM0, 0u},                     {M_FOG_PARAM1, 0u},
    {NV4097_SET_SHADER_PROGRAM, 0u},        {NV4097_SET_SHADER_CONTROL, 0u},
    {NV4097_SET_TRANSFORM_PROGRAM_START, 8u},
    {NV4097_SET_VERTEX_ATTRIB_INPUT_MASK, 0u},
    {NV4097_SET_VERTEX_ATTRIB_OUTPUT_MASK, 0u},
    {NV4097_SET_TRANSFORM_BRANCH_BITS, 0u},
};

/* Method addresses of the benign list of the producer. */
const uint32_t kBenign[] = {
    0x0100u, 0x0234u, 0x0238u, 0x023Cu, 0x031Cu, 0x0368u, 0x0378u, 0x037Cu,
    0x0384u, 0x0388u, 0x0394u, 0x0398u, 0x03B8u, 0x1710u, 0x1714u, 0x1828u,
    0x182Cu, 0x1D78u, 0x1D7Cu, 0x1E98u, 0x1EA4u, 0x1EA8u, 0x1EACu, 0x1EE0u,
    0x1EE8u, 0x1EECu, 0x1EF8u, 0x1FD8u, 0x034Cu, 0x0B04u, 0x0B44u, 0x1D04u,
};

uint32_t blend_half(Rng& rng) {
    static const uint32_t f[] = {0x0000u, 0x0001u, 0x0300u, 0x0301u, 0x0302u, 0x0303u,
                                 0x0304u, 0x0305u, 0x0306u, 0x0307u, 0x0308u, 0x8001u,
                                 0x8002u, 0x8003u, 0x8004u, 0x8006u, 0x8007u, 0x8008u,
                                 0x800Au, 0x800Bu, 0x0309u, 0x8000u, 0x8005u};
    return rng.chance(85u) ? f[rng.below(static_cast<uint32_t>(sizeof(f) / sizeof(f[0])))]
                           : rng.next() & 0xFFFFu;
}

uint32_t stencil_half(Rng& rng) {
    /* Values of rsx_stencil_op_d3d in rsx_d3d12_backend.c: KEEP, REPLACE,
     * INCR_SAT, DECR_SAT, INVERT, INCR, DECR, ZERO. */
    static const uint32_t o[] = {0x1E00u, 0x1E01u, 0x1E02u, 0x1E03u,
                                 0x150Au, 0x8507u, 0x8508u, 0x0000u};
    return rng.chance(85u) ? o[rng.below(static_cast<uint32_t>(sizeof(o) / sizeof(o[0])))]
                           : rng.next() & 0xFFF0u;
}

uint32_t scalar_value(Rng& rng, Values& v, uint32_t kind) {
    switch (kind) {
    case 1u: {
        const uint32_t r = rng.below(12u);
        return r < 10u ? (r & 1u) : r;
    }
    case 2u:
        return 0x0200u | rng.below(8u) | (rng.chance(20u) ? (rng.below(256u) << 16) : 0u);
    case 3u:
        return rng.below(16u) | (rng.chance(10u) ? 0xFFFFFFF0u : 0u);
    case 4u:
        return blend_half(rng) | (blend_half(rng) << 16);
    case 5u:
        return stencil_half(rng) | (stencil_half(rng) << 16);
    case 6u: {
        static const uint32_t c[] = {0x0404u, 0x0405u, 0x0408u, 0x040Bu};
        return c[rng.below(static_cast<uint32_t>(sizeof(c) / sizeof(c[0])))];
    }
    case 7u:
        return rng.chance(50u) ? 0x0900u : 0x0901u;
    case 8u:
        return rng.below(4u);
    case 9u: {
        const float f = static_cast<float>(static_cast<int32_t>(rng.next() & 0xFFFFu)) / 256.0f;
        return float_bits(f);
    }
    default:
        return v.pick(rng);
    }
}

void gen_scalar(Rng& rng, Values& v, Fifo& f) {
    const ScalarGen& g = kScalarGens[rng.below(static_cast<uint32_t>(sizeof(kScalarGens) /
                                                                   sizeof(kScalarGens[0])))];
    if (g.kind == 9u) {
        uint32_t d[4];
        for (uint32_t i = 0u; i < 4u; ++i) d[i] = scalar_value(rng, v, 9u);
        f.write_inc(g.method, d, 4u);
        return;
    }
    f.write(g.method, scalar_value(rng, v, g.kind));
}

void gen_constants(Rng& rng, Values& v, Fifo& f) {
    const uint32_t slot = rng.below(500u);
    f.write(NV4097_SET_TRANSFORM_CONSTANT_LOAD, slot);
    uint32_t d[16];
    const uint32_t k = 1u + rng.below(4u);
    for (uint32_t i = 0u; i < 4u * k; ++i) d[i] = v.pick(rng);
    switch (rng.below(4u)) {
    case 0u:
        f.write_inc(NV4097_SET_TRANSFORM_CONSTANT, d, 4u * k);
        break;
    case 1u:
        f.write_ni(NV4097_SET_TRANSFORM_CONSTANT + 4u * rng.below(4u), d, 4u * k);
        break;
    case 2u:
        for (uint32_t i = 0u; i < 4u * k; ++i) {
            f.write(NV4097_SET_TRANSFORM_CONSTANT + 4u * (i & 3u), d[i]);
        }
        break;
    default:
        for (uint32_t i = 0u; i < k; ++i) {
            f.write_inc(NV4097_SET_TRANSFORM_CONSTANT, d + 4u * i, 4u);
        }
        break;
    }
}

void gen_textures(Rng& rng, Values& v, Fifo& f) {
    for (uint32_t n = 1u + rng.below(3u); n > 0u; --n) {
        const uint32_t kind = rng.below(3u);
        if (kind == 0u) {
            const uint32_t u = rng.below(16u);
            f.write(NV4097_SET_TEXTURE_OFFSET + u * 0x20u + rng.below(8u) * 4u, v.pick(rng));
        } else if (kind == 1u) {
            f.write(NV4097_SET_TEXTURE_CONTROL3 + rng.below(16u) * 4u, v.pick(rng));
        } else {
            const uint32_t u = rng.below(4u);
            f.write(NV4097_SET_VERTEX_TEXTURE_OFFSET + u * 0x20u + rng.below(8u) * 4u,
                    v.pick(rng));
        }
    }
}

void gen_vp(Rng& rng, Values& v, Fifo& f) {
    f.write(NV4097_SET_TRANSFORM_PROGRAM_LOAD, rng.below(1024u));
    const uint32_t n = 4u + rng.below(61u);
    uint32_t emitted = 0u;
    while (emitted < n) {
        uint32_t d[32];
        const uint32_t c = (n - emitted < 32u) ? (n - emitted) : 32u;
        for (uint32_t i = 0u; i < c; ++i) d[i] = v.pick(rng);
        f.write_inc(NV4097_SET_TRANSFORM_PROGRAM, d, c);
        emitted += c;
    }
}

void gen_inline(Rng& rng, Values& v, Fifo& f) {
    switch (rng.below(5u)) {
    case 0u:
        f.write(M_VDATA_4F + rng.below(16u * 4u) * 4u, v.pick(rng));
        break;
    case 1u:
        f.write(M_VDATA_2F + rng.below(16u * 2u) * 4u, v.pick(rng));
        break;
    case 2u:
        f.write(M_VDATA_2S + rng.below(16u) * 4u, v.pick(rng));
        break;
    case 3u:
        f.write(M_VDATA_4UB + rng.below(16u) * 4u, v.pick(rng));
        break;
    default:
        f.write(M_VDATA_4S + rng.below(16u * 2u) * 4u, v.pick(rng));
        break;
    }
}

void gen_draw_state(Rng& rng, Values& v, Fifo& f) {
    switch (rng.below(6u)) {
    case 0u:
        f.write(NV4097_SET_VERTEX_DATA_ARRAY_OFFSET + rng.below(16u) * 4u,
                v.pick(rng) & 0x00FFFFFFu);
        break;
    case 1u:
        f.write(NV4097_SET_VERTEX_DATA_ARRAY_FORMAT + rng.below(16u) * 4u,
                (rng.below(5u) << 9u) | (rng.below(256u) << 8u) |
                    (rng.chance(30u) ? 0xFFFF0000u : 0u));
        break;
    case 2u:
        f.write(NV4097_SET_INDEX_ARRAY_ADDRESS, v.pick(rng) & 0x00FFFFFFu);
        if (rng.chance(50u)) f.write(NV4097_SET_INDEX_ARRAY_DMA, rng.below(2u));
        break;
    case 3u:
        f.write(NV4097_SET_RESTART_INDEX_ENABLE, rng.below(2u));
        if (rng.chance(50u)) f.write(NV4097_SET_RESTART_INDEX, 0xFFFFu);
        if (rng.chance(50u)) f.write(M_FREQ_DIVIDER, v.pick(rng));
        break;
    default:
        gen_inline(rng, v, f);
        break;
    }
}

void gen_pre(Rng& rng, Values& v, Fifo& f) {
    for (uint32_t i = 0u; i < 3u; ++i) gen_constants(rng, v, f);
    gen_vp(rng, v, f);
    gen_textures(rng, v, f);
    for (uint32_t i = 0u; i < 8u; ++i) gen_scalar(rng, v, f);
    for (uint32_t i = 0u; i < 4u; ++i) gen_draw_state(rng, v, f);
}

/* A span of the method families that the shadow pass uses. */
void gen_span(Rng& rng, Values& v, Fifo& f) {
    const uint32_t rounds = 3u + rng.below(8u);
    const uint32_t prims[] = {kPrimTriangles, kPrimStrip, kPrimFan, kPrimQuads};
    for (uint32_t round = 0u; round < rounds; ++round) {
        const uint32_t op = rng.below(100u);
        if (op < 15u) {
            gen_constants(rng, v, f);
        } else if (op < 35u) {
            for (uint32_t i = 1u + rng.below(3u); i > 0u; --i) gen_scalar(rng, v, f);
        } else if (op < 45u) {
            gen_textures(rng, v, f);
        } else if (op < 55u) {
            gen_vp(rng, v, f);
        } else if (op < 63u) {
            gen_draw_state(rng, v, f);
        } else if (op < 68u) {
            if (rng.chance(50u)) {
                f.word(0u);
            } else {
                f.write(kBenign[rng.below(static_cast<uint32_t>(sizeof(kBenign) /
                                                                sizeof(kBenign[0])))],
                        v.pick(rng));
            }
        } else {
            f.begin(prims[rng.below(4u)]);
            const uint32_t draws = rng.below(4u);
            uint32_t first = rng.below(0x10000u);
            uint32_t count = 1u + rng.below(700u);
            for (uint32_t d = 0u; d < draws; ++d) {
                if (d > 0u) {
                    if (rng.chance(40u)) {
                        if (rng.chance(50u)) {
                            gen_draw_state(rng, v, f);
                        } else {
                            gen_scalar(rng, v, f);
                        }
                    }
                    if (!rng.chance(60u)) first = rng.below(0x10000u);
                }
                f.draw(rng.chance(50u), first, count, rng.chance(50u));
                first += count;
                count = 1u + rng.below(700u);
            }
            f.end();
        }
    }
    /* Writes after the last END, as the shadow pass does. */
    if (rng.chance(40u)) gen_scalar(rng, v, f);
    if (rng.chance(30u)) f.write(NV4097_SET_TRANSFORM_PROGRAM_START, rng.below(4u));
    if (rng.chance(20u)) f.write(NV4097_SET_TRANSFORM_CONSTANT_LOAD, rng.below(512u));
}

/* -------------------------------------------------------------- tests --- */

std::vector<uint32_t> series(uint32_t n, uint32_t base) {
    std::vector<uint32_t> w(n);
    for (uint32_t i = 0u; i < n; ++i) w[i] = base + 0x01010101u * (i + 1u);
    return w;
}

int run_case(const char* name, const Fifo& pre, const Fifo& span) {
    char why[512];
    if (!check_span(pre, span, why, sizeof(why))) {
        std::fprintf(stderr, "FAIL %s: %s\n", name, why);
        ++g_failures;
        return 1;
    }
    return 0;
}

/* Compiles the span and returns the pass, or nullptr on a fallback. */
const MsNativeDrawPass* shape_of(const Fifo& span) {
    static MsNativeDrawPass pass;
    uint32_t partial = 0u;
    const uint32_t words = span.word_count();
    if (ms_ndl_compile_fifo_span(span.bytes.data(), words, kFifoBegin,
                                kFifoBegin + static_cast<uint32_t>(span.byte_count()), 0u, 1u,
                                0u, &pass, &partial) != MS_NDL_FB_NONE) {
        return nullptr;
    }
    return &pass;
}

int test_scalar_table() {
    Tracker tr;
    for (const ScalarGen& g : kScalarGens) {
        if (!tr.is_scalar[g.method >> 2]) {
            std::fprintf(stderr,
                         "FAIL method 0x%04X of the fixture is not a group scalar of the producer\n",
                         g.method);
            ++g_failures;
            return 1;
        }
    }
    return 0;
}

/* The group key encoders of the producer equal the production backend keys. */
int test_keys() {
    const uint32_t n = ms_shadow_pass_fixture_scalar_count();
    std::vector<uint32_t> methods(n);
    std::vector<uint32_t> kind(n, 0u);
    std::vector<uint32_t> present(n);
    std::vector<uint32_t> value(n);
    for (uint32_t id = 0u; id < n; ++id) {
        CHECK(ms_shadow_pass_fixture_scalar_method(id, &methods[id]) != 0);
        for (const ScalarGen& g : kScalarGens) {
            if (g.method == methods[id]) kind[id] = g.kind;
        }
    }
    Rng rng(0x5EED1234u);
    Values v;
    uint64_t nonzero_blend = 0u;
    for (uint32_t iter = 0u; iter < 40000u; ++iter) {
        rsx_state st;
        rsx_state_init(&st);
        for (uint32_t id = 0u; id < n; ++id) {
            present[id] = rng.chance(65u) ? 1u : 0u;
            value[id] = scalar_value(rng, v, kind[id]);
            if (present[id]) (void)rsx_process_method(&st, methods[id], value[id]);
        }
        MsNativeGroupKey key{};
        ms_shadow_pass_fixture_group_key(present.data(), value.data(), &key);
        if (key.cull_key != rsx_cull_key(&st) || key.bias_key != rsx_polygon_offset_key(&st) ||
            key.blend_key != rsx_blend_key(&st, st.blend_enable) ||
            key.ds_key != rsx_depth_stencil_key(&st) ||
            key.cmask != rsx_mrt_color_masks(st.color_mask, st.color_mask_mrt) ||
            key.stencil_ref != (st.stencil_ref & 0xFFu)) {
            std::fprintf(stderr, "FAIL test_keys: iteration %u\n", iter);
            ++g_failures;
            return 1;
        }
        nonzero_blend += (key.blend_key != 0u) ? 1u : 0u;
        /* The consumer reads the enable bits back from the key. */
        CHECK(rsx_mrt_blend_key_enables(key.blend_key) ==
              rsx_mrt_blend_enables(st.blend_enable, st.blend_enable_mrt));
    }
    CHECK(nonzero_blend > 1000u);
    return 0;
}

/* Every method of the benign list leaves rsx_state unchanged. */
int test_benign() {
    rsx_state a;
    rsx_state b;
    rsx_state_init(&a);
    /* Non-default state, so that a rewrite of a default value is visible. */
    for (const ScalarGen& g : kScalarGens) (void)rsx_process_method(&a, g.method, 0x13579BDFu);
    (void)rsx_process_method(&a, NV4097_SET_TEXTURE_OFFSET + 3u * 0x20u + 4u, 7u);
    uint32_t count = 0u;
    const uint32_t data[] = {0u, 0xFFFFFFFFu, 0x12345678u};
    for (uint32_t m = 0u; m < 0x2000u; m += 4u) {
        if (!ms_shadow_pass_fixture_benign(m)) continue;
        ++count;
        for (uint32_t d : data) {
            b = a;
            (void)rsx_process_method(&b, m, d);
            if (std::memcmp(&a, &b, sizeof(rsx_state)) != 0) {
                std::fprintf(stderr, "FAIL benign method 0x%04X changes rsx_state\n", m);
                ++g_failures;
                return 1;
            }
        }
    }
    CHECK(count > 20u);
    for (const uint32_t m : kBenign) CHECK(ms_shadow_pass_fixture_benign(m) != 0);
    return 0;
}

int test_deterministic() {
    Fifo pre;
    Fifo s;
    int rc = 0;
    const auto run = [&](const char* name, const Fifo& span) { rc |= run_case(name, pre, span); };
    const std::vector<uint32_t> w = series(16u, 0x1000u);

    s = Fifo();
    s.write(NV4097_SET_TRANSFORM_PROGRAM_START, 4u);
    s.begin(kPrimTriangles);
    s.draw(true, 0u, 6u, true);
    s.end();
    s.write(NV4097_SET_TRANSFORM_PROGRAM_START, 8u);
    run("vp start after the last END", s);

    s = Fifo();
    s.write(NV4097_SET_TRANSFORM_PROGRAM_LOAD, 0u);
    s.write_inc(NV4097_SET_TRANSFORM_PROGRAM, w.data(), 12u);
    s.begin(kPrimTriangles);
    s.draw(true, 0u, 6u, true);
    s.end();
    s.write_inc(NV4097_SET_TRANSFORM_PROGRAM, w.data(), 4u);
    s.begin(kPrimTriangles);
    s.draw(true, 0u, 6u, true);
    s.end();
    run("vp continuation after a draw", s);

    s = Fifo();
    s.write(NV4097_SET_TRANSFORM_CONSTANT_LOAD, 96u);
    s.write_inc(NV4097_SET_TRANSFORM_CONSTANT, w.data(), 8u);
    s.begin(kPrimTriangles);
    s.draw(true, 0u, 6u, true);
    s.end();
    s.write(NV4097_SET_TRANSFORM_CONSTANT_LOAD, 32u);
    run("constant load after the last END", s);

    /* The program start changes twice after the last END. The end state has
     * the last value. */
    s = Fifo();
    s.write(NV4097_SET_TRANSFORM_PROGRAM_START, 4u);
    s.begin(kPrimTriangles);
    s.draw(true, 0u, 6u, true);
    s.end();
    s.write(NV4097_SET_TRANSFORM_PROGRAM_START, 0u);
    s.write(NV4097_SET_TRANSFORM_PROGRAM_START, 4u);
    run("vp start with two values after the last END", s);

    s = Fifo();
    s.begin(kPrimTriangles);
    s.end();
    s.begin(kPrimTriangles);
    s.draw(true, 0u, 6u, true);
    s.end();
    run("empty BEGIN..END", s);
    {
        const MsNativeDrawPass* p = shape_of(s);
        CHECK(p != nullptr && p->draw_count == 1u && p->draws[0].begin_epoch_offset == 2u &&
              p->end_state.begin_end_count == 2u);
    }

    /* An empty BEGIN..END after the last draw of another primitive. The end
     * state keeps the primitive of that BEGIN. */
    s = Fifo();
    s.begin(kPrimTriangles);
    s.draw(true, 0u, 6u, true);
    s.end();
    s.begin(kPrimFan);
    s.end();
    s.write(NV4097_SET_TRANSFORM_PROGRAM_LOAD, 32u);
    run("empty BEGIN..END after the last draw", s);
    {
        const MsNativeDrawPass* p = shape_of(s);
        CHECK(p != nullptr && p->end_state.begin_end_count == 2u &&
              p->end_state.final_prim_type == kPrimFan);
    }
    s = Fifo();
    s.begin(kPrimTriangles);
    s.draw(true, 0u, 6u, true);
    s.end();
    s.begin(kPrimFan);
    s.end();
    s.begin(kPrimQuads);
    s.end();
    run("two empty BEGIN..END after the last draw", s);

    s = Fifo();
    s.write(M_VDATA_4UB, 0x00FF8001u);
    s.write(M_VDATA_2S + 4u, 0xFF7F8001u);
    s.write(M_VDATA_2F + 8u, 0x3F800000u);
    s.write(M_VDATA_4S + 4u, 0x00018000u);
    s.write(M_VDATA_4F + 4u * 16u + 2u * 4u, 0xBF000000u);
    s.begin(kPrimTriangles);
    s.draw(false, 0u, 6u, true);
    s.end();
    run("inline vertex data normalization", s);

    s = Fifo();
    s.begin(kPrimStrip);
    s.draw(true, 0u, 10u, true);
    s.draw(true, 10u, 5u, true);
    s.end();
    run("strip continuation", s);
    {
        const MsNativeDrawPass* p = shape_of(s);
        CHECK(p != nullptr && p->draw_count == 2u && p->group_count == 1u);
    }

    s = Fifo();
    s.begin(kPrimQuads);
    s.draw(true, 0u, 300u, true);
    s.draw(true, 300u, 7u, true);
    s.end();
    run("quads chunks stay separate", s);
    {
        const MsNativeDrawPass* p = shape_of(s);
        CHECK(p != nullptr && p->draw_count == 3u && p->group_count == 1u);
    }

    s = Fifo();
    s.begin(kPrimTriangles);
    s.draw(true, 0u, 256u, false);
    s.write(NV4097_SET_INDEX_ARRAY_ADDRESS, 0x2000u);
    s.draw(true, 256u, 100u, false);
    s.end();
    run("triangles chunks with a draw state write", s);
    {
        const MsNativeDrawPass* p = shape_of(s);
        CHECK(p != nullptr && p->draw_count == 2u);
    }

    s = Fifo();
    s.begin(kPrimTriangles);
    for (uint32_t i = 0u; i < 1540u; ++i) s.draw(true, i * 256u, 256u, false);
    s.end();
    run("triangles merge limit", s);
    {
        const MsNativeDrawPass* p = shape_of(s);
        CHECK(p != nullptr && p->draw_count == 2u && p->draws[0].count == 393216u &&
              p->draws[1].count == 1024u);
    }

    s = Fifo();
    s.begin(kPrimTriangles);
    s.draw(true, 0u, 4u, true);
    s.draw(true, 1000u, 4u, true);
    s.draw(true, 1004u, 8u, true);
    s.end();
    run("triangles chunks that are not contiguous", s);
    {
        const MsNativeDrawPass* p = shape_of(s);
        CHECK(p != nullptr && p->draw_count == 2u && p->draws[1].first_index == 1000u &&
              p->draws[1].count == 12u);
    }

    s = Fifo();
    s.write(NV4097_SET_DEPTH_FUNC, 2u);
    s.begin(kPrimTriangles);
    s.draw(true, 0u, 4u, true);
    s.write(NV4097_SET_DEPTH_FUNC, 2u);
    s.draw(true, 4u, 4u, true);
    s.end();
    run("write with the same value between chunks", s);
    {
        const MsNativeDrawPass* p = shape_of(s);
        CHECK(p != nullptr && p->draw_count == 1u && p->draws[0].count == 8u &&
              p->group_count == 1u);
    }

    /* Constant words with the bytes that are already in the slot. The decoder
     * counts each word: seq grows by 8. The list keeps each word, so the
     * counters of the walk equal the counters of the guest. */
    s = Fifo();
    {
        const std::vector<uint32_t> m = series(4u, 0x3F000000u);
        s.write(NV4097_SET_TRANSFORM_CONSTANT_LOAD, 300u);
        s.write_inc(NV4097_SET_TRANSFORM_CONSTANT, m.data(), 4u);
        s.begin(kPrimTriangles);
        s.draw(true, 0u, 4u, true);
        s.write(NV4097_SET_TRANSFORM_CONSTANT_LOAD, 300u);
        s.write_inc(NV4097_SET_TRANSFORM_CONSTANT, m.data(), 4u);
        s.draw(true, 4u, 4u, true);
        s.end();
    }
    run("constant words with the same bytes, increasing packet", s);
    {
        const MsNativeDrawPass* p = shape_of(s);
        Ref ref;
        build_reference(pre, s, &ref);
        CHECK(p != nullptr && p->group_count == 2u && p->const_word_count == 10u &&
              p->end_state.const_write_count == 0u);
        CHECK(ref.final.vertex_constants_seq - ref.pre.vertex_constants_seq == 8u);
        CHECK(ref.final.transform_constant_load == 300u);
    }

    /* One constant word three times in one non-increasing packet. */
    s = Fifo();
    {
        const uint32_t same[3] = {0x40000000u, 0x40000000u, 0x40000000u};
        s.write(NV4097_SET_TRANSFORM_CONSTANT_LOAD, 8u);
        s.write_ni(NV4097_SET_TRANSFORM_CONSTANT, same, 3u);
        s.begin(kPrimTriangles);
        s.draw(true, 0u, 3u, true);
        s.end();
    }
    run("the same constant word three times, non-increasing packet", s);
    {
        const MsNativeDrawPass* p = shape_of(s);
        Ref ref;
        build_reference(pre, s, &ref);
        CHECK(p != nullptr && p->group_count == 1u && p->groups[0].const_block_id == 0u &&
              p->const_word_count == 4u && p->const_blocks[0].word_count == 4u);
        CHECK(ref.final.vertex_constants_seq - ref.pre.vertex_constants_seq == 3u);
    }

    /* A second LOAD word in the span moves the cursor. Each LOAD word is in
     * the list, also the one after the last END. */
    s = Fifo();
    s.write(NV4097_SET_TRANSFORM_CONSTANT_LOAD, 4u);
    s.write(NV4097_SET_TRANSFORM_CONSTANT, 1u);
    s.begin(kPrimTriangles);
    s.draw(true, 0u, 3u, true);
    s.write(NV4097_SET_TRANSFORM_CONSTANT_LOAD, 9u);
    s.write(NV4097_SET_TRANSFORM_CONSTANT, 2u);
    s.draw(true, 3u, 3u, true);
    s.end();
    s.write(NV4097_SET_TRANSFORM_CONSTANT_LOAD, 20u);
    s.write(NV4097_SET_TRANSFORM_CONSTANT, 3u);
    run("a second LOAD word in the span", s);
    {
        const MsNativeDrawPass* p = shape_of(s);
        Ref ref;
        build_reference(pre, s, &ref);
        CHECK(p != nullptr && p->group_count == 2u && p->const_word_count == 6u &&
              p->end_state.const_write_count == 2u);
        CHECK(ref.final.transform_constant_load == 20u);
    }

    s = Fifo();
    s.begin(kPrimTriangles);
    s.draw(true, 0u, 4u, true);
    s.word(0u);
    s.write(kBenign[0], 5u);
    s.draw(true, 4u, 4u, true);
    s.end();
    run("NOP and benign method between chunks", s);
    {
        const MsNativeDrawPass* p = shape_of(s);
        CHECK(p != nullptr && p->draw_count == 1u && p->draws[0].count == 8u);
    }

    s = Fifo();
    s.begin(kPrimTriangles);
    s.draw(true, 0u, 3u, true);
    s.write(NV4097_SET_VERTEX_TEXTURE_OFFSET + 0x20u + 4u, 5u);
    s.draw(true, 3u, 3u, true);
    s.end();
    run("vertex texture between chunks", s);
    {
        const MsNativeDrawPass* p = shape_of(s);
        CHECK(p != nullptr && p->group_count == 2u);
    }

    s = Fifo();
    s.begin(kPrimTriangles);
    s.draw(true, 0u, 3u, true);
    s.write(NV4097_SET_TEXTURE_OFFSET + 3u * 0x20u, 5u);
    s.draw(true, 3u, 3u, true);
    s.write(NV4097_SET_TEXTURE_OFFSET + 4u * 0x20u, 5u);
    s.draw(true, 6u, 3u, true);
    s.end();
    run("first write of a second texture unit", s);
    {
        const MsNativeDrawPass* p = shape_of(s);
        CHECK(p != nullptr && p->group_count == 3u);
    }

    /* A register of a texture unit is not known before its first write in the
     * pass. This holds also when the pass wrote another register of the unit
     * before, and when the value equals the value of an earlier pass. Each
     * second span writes a value that the earlier pass left in the compiler. */
    {
        s = Fifo();
        s.write(NV4097_SET_TEXTURE_OFFSET + 14u * 0x20u, 9u);
        s.begin(kPrimTriangles);
        s.draw(true, 0u, 3u, true);
        s.end();
        run("texture offset primed by an earlier pass", s);
        s = Fifo();
        s.write(NV4097_SET_TEXTURE_FORMAT + 14u * 0x20u, 0x001081u);
        s.write(NV4097_SET_TEXTURE_OFFSET + 14u * 0x20u, 9u);
        s.begin(kPrimTriangles);
        s.draw(true, 0u, 3u, true);
        s.end();
        run("texture offset equal to the value of an earlier pass", s);
    }
    {
        s = Fifo();
        s.write(NV4097_SET_TEXTURE_CONTROL3 + 14u * 4u, 9u);
        s.begin(kPrimTriangles);
        s.draw(true, 0u, 3u, true);
        s.end();
        run("texture control3 primed by an earlier pass", s);
        s = Fifo();
        s.write(NV4097_SET_TEXTURE_FILTER + 14u * 0x20u, 0x00001740u);
        s.write(NV4097_SET_TEXTURE_CONTROL3 + 14u * 4u, 9u);
        s.begin(kPrimTriangles);
        s.draw(true, 0u, 3u, true);
        s.end();
        run("texture control3 equal to the value of an earlier pass", s);
    }
    {
        s = Fifo();
        s.write(NV4097_SET_VERTEX_TEXTURE_OFFSET + 3u * 0x20u, 9u);
        s.begin(kPrimTriangles);
        s.draw(true, 0u, 3u, true);
        s.end();
        run("vertex texture offset primed by an earlier pass", s);
        s = Fifo();
        s.write(NV4097_SET_VERTEX_TEXTURE_FORMAT + 3u * 0x20u, 0x001081u);
        s.write(NV4097_SET_VERTEX_TEXTURE_OFFSET + 3u * 0x20u, 9u);
        s.begin(kPrimTriangles);
        s.draw(true, 0u, 3u, true);
        s.end();
        run("vertex texture offset equal to the value of an earlier pass", s);
    }

    s = Fifo();
    s.write(NV4097_SET_TRANSFORM_PROGRAM_LOAD, 600u);
    s.write_inc(NV4097_SET_TRANSFORM_PROGRAM, w.data(), 4u);
    s.begin(kPrimTriangles);
    s.draw(true, 0u, 3u, true);
    s.end();
    run("vp load above half the ucode store", s);

    s = Fifo();
    s.write(NV4097_SET_TRANSFORM_PROGRAM_LOAD, 4u);
    s.write_inc(NV4097_SET_TRANSFORM_PROGRAM, w.data(), 8u);
    s.write(NV4097_SET_TRANSFORM_PROGRAM_LOAD, 9u);
    s.write_inc(NV4097_SET_TRANSFORM_PROGRAM, w.data(), 8u);
    s.begin(kPrimTriangles);
    s.draw(true, 0u, 3u, true);
    s.end();
    s.write(NV4097_SET_TRANSFORM_PROGRAM_LOAD, 20u);
    run("two vp loads and a load after the last word", s);

    s = Fifo();
    s.write(NV4097_SET_TRANSFORM_CONSTANT_LOAD, 510u);
    s.write_inc(NV4097_SET_TRANSFORM_CONSTANT, w.data(), 16u);
    s.begin(kPrimTriangles);
    s.draw(true, 0u, 3u, true);
    s.end();
    run("constants above slot 511", s);

    s = Fifo();
    s.write(NV4097_SET_TRANSFORM_PROGRAM_LOAD, 1023u);
    s.write_inc(NV4097_SET_TRANSFORM_PROGRAM, w.data(), 8u);
    s.begin(kPrimTriangles);
    s.draw(true, 0u, 3u, true);
    s.end();
    run("vp words at the end of the ucode store", s);

    s = Fifo();
    s.begin(kPrimTriangles);
    s.draw(true, 0u, 4u, true);
    s.end();
    s.begin(kPrimTriangles);
    s.draw(true, 4u, 4u, true);
    s.end();
    run("new BEGIN..END with the same state", s);
    {
        const MsNativeDrawPass* p = shape_of(s);
        CHECK(p != nullptr && p->draw_count == 2u && p->group_count == 1u);
        if (p != nullptr) {
            CHECK((p->draws[1].flags & MS_NDL_DRAW_PRIM_CONTINUATION) == 0u &&
                  p->draws[1].begin_epoch_offset == 2u);
        }
    }

    s = Fifo();
    s.begin(kPrimTriangles);
    s.draw(true, 0u, 4u, true);
    s.draw(false, 4u, 4u, true);
    s.end();
    run("indexed and array chunks in one BEGIN", s);
    {
        const MsNativeDrawPass* p = shape_of(s);
        CHECK(p != nullptr && p->draw_count == 2u);
    }

    s = Fifo();
    s.begin(kPrimStrip);
    s.draw(true, 0u, 4u, true);
    s.end();
    s.begin(kPrimTriangles);
    s.draw(true, 0u, 4u, true);
    s.end();
    s.begin(kPrimFan);
    s.draw(true, 0u, 4u, true);
    s.end();
    run("three primitives in one pass", s);
    {
        const MsNativeDrawPass* p = shape_of(s);
        CHECK(p != nullptr && p->group_count == 3u);
    }

    pre = Fifo();
    pre.write(NV4097_SET_INDEX_ARRAY_ADDRESS, 0x100u);
    s = Fifo();
    s.begin(kPrimTriangles);
    s.draw(true, 0u, 4u, true);
    s.write(NV4097_SET_INDEX_ARRAY_ADDRESS, 0x100u);
    s.draw(true, 4u, 4u, true);
    s.end();
    run("first write of the pass equals the entry value", s);
    {
        const MsNativeDrawPass* p = shape_of(s);
        CHECK(p != nullptr && p->draw_count == 2u);
    }
    return rc;
}

int test_random() {
    char why[512];
    for (uint32_t seed = 1u; seed <= 300u; ++seed) {
        Rng rng(seed * 2654435761u + 12345u);
        Values v;
        Fifo pre;
        Fifo span;
        gen_pre(rng, v, pre);
        gen_span(rng, v, span);
        if (!check_span(pre, span, why, sizeof(why))) {
            std::fprintf(stderr, "FAIL random span seed %u: %s\n", seed, why);
            ++g_failures;
            return 1;
        }
    }
    return 0;
}

/* -------------------------------------------------- compiler fallbacks --- */

int test_compiler_fallbacks() {
    char why[512];
    Fifo f;
    const std::vector<uint32_t> w = series(32u, 0x1000u);
    static MsNativeDrawPass pass;
    uint32_t partial = 0u;

    /* Empty spans. */
    CHECK(expect_reason(Fifo(), MS_NDL_FB_EMPTY_SPAN, why, sizeof(why)));
    f = Fifo();
    f.word(0u);
    f.word(0u);
    CHECK(expect_reason(f, MS_NDL_FB_EMPTY_SPAN, why, sizeof(why)));
    f = Fifo();
    f.write(kBenign[0], 1u);
    CHECK(expect_reason(f, MS_NDL_FB_EMPTY_SPAN, why, sizeof(why)));
    partial = 7u;
    CHECK(ms_ndl_compile_fifo_span(nullptr, 0u, kFifoBegin, kFifoBegin, 0u, 1u, 0u, &pass,
                                  &partial) == MS_NDL_FB_EMPTY_SPAN &&
              partial == 0u);

    /* Unsupported content inside the span. */
    f = Fifo();
    f.write(NV4097_SET_TRANSFORM_CONSTANT, 1u);
    CHECK(expect_reason(f, MS_NDL_FB_BAD_HEADER, why, sizeof(why)));
    f = Fifo();
    f.write(NV4097_SET_TRANSFORM_PROGRAM, 1u);
    CHECK(expect_reason(f, MS_NDL_FB_BAD_HEADER, why, sizeof(why)));
    f = Fifo();
    f.draw(true, 0u, 1u, true);
    CHECK(expect_reason(f, MS_NDL_FB_BAD_HEADER, why, sizeof(why)));
    f = Fifo();
    f.end();
    CHECK(expect_reason(f, MS_NDL_FB_BAD_HEADER, why, sizeof(why)));
    f = Fifo();
    f.begin(kPrimTriangles);
    f.begin(kPrimTriangles);
    CHECK(expect_reason(f, MS_NDL_FB_BAD_HEADER, why, sizeof(why)));
    f = Fifo();
    f.begin(kPrimTriangles);
    CHECK(expect_reason(f, MS_NDL_FB_BAD_HEADER, why, sizeof(why)));
    const uint32_t prims[] = {1u, 2u, 3u, 4u, 9u, kPrimPolygon};
    for (uint32_t prim : prims) {
        f = Fifo();
        f.begin(prim);
        f.end();
        CHECK(expect_reason(f, MS_NDL_FB_UNSUPPORTED_PRIM, why, sizeof(why)));
    }
    /* 0x2070 surface format, 0x1438 clear surface, 0x0210 surface color offset */
    const uint32_t methods[] = {0x2070u, 0x1438u, 0x0210u, 0x3000u};
    for (uint32_t m : methods) {
        f = Fifo();
        f.write(m, 1u);
        CHECK(expect_reason(f, MS_NDL_FB_UNSUPPORTED_METHOD, why, sizeof(why)));
    }

    /* Words that are not a type 0 or type 2 packet on subchannel 0. */
    const uint32_t headers[][3] = {
        {0xFEAD0100u, 0u, MS_NDL_FB_WRAP_OR_JUMP},         /* flip marker */
        {MS_NDL_MARKER_BASE | 1u, 0u, MS_NDL_FB_WRAP_OR_JUMP}, /* marker of this pass */
        {0x20000000u | 0x400u, 0u, MS_NDL_FB_WRAP_OR_JUMP}, /* jump */
        {0x60000002u, 0u, MS_NDL_FB_WRAP_OR_JUMP},         /* call */
        {0x00020000u, 0u, MS_NDL_FB_WRAP_OR_JUMP},         /* return */
        {0x40000000u | (1u << 13) | (1u << 18) | NV4097_SET_BEGIN_END, 5u,
         MS_NDL_FB_UNSUPPORTED_METHOD},                    /* subchannel 1 */
        {(3u << 18) | NV4097_SET_BEGIN_END, 5u, MS_NDL_FB_BAD_HEADER}, /* count past the end */
        {NV4097_SET_BEGIN_END, 0u, MS_NDL_FB_BAD_HEADER},  /* count 0, header not 0 */
        {0x80000000u, 0u, MS_NDL_FB_BAD_HEADER},           /* type 4 */
        {0xE0000000u, 0u, MS_NDL_FB_BAD_HEADER},           /* type 7 */
    };
    for (const auto& h : headers) {
        f = Fifo();
        f.word(h[0]);
        f.word(h[1]);
        if (!expect_reason(f, static_cast<MsNativeFallbackReason>(h[2]), why, sizeof(why))) {
            std::fprintf(stderr, "header 0x%08x: %s\n", h[0], why);
            CHECK(false);
        }
    }

    /* Capacity limits. */
    f = Fifo();
    f.begin(kPrimTriangles);
    for (uint32_t i = 0u; i <= MS_NDL_MAX_DRAWS; ++i) f.draw(true, i * 8u, 4u, false);
    CHECK(expect_reason(f, MS_NDL_FB_OVERFLOW, why, sizeof(why)));
    f = Fifo();
    f.begin(kPrimTriangles);
    for (uint32_t i = 0u; i <= MS_NDL_MAX_GROUPS; ++i) {
        f.write(NV4097_SET_DEPTH_FUNC, 0x0200u | (i & 1u));
        f.draw(true, i * 8u, 4u, false);
    }
    CHECK(expect_reason(f, MS_NDL_FB_OVERFLOW, why, sizeof(why)));
    f = Fifo();
    for (uint32_t i = 0u; i <= MS_NDL_MAX_VP_UPLOADS; ++i) {
        f.write(NV4097_SET_TRANSFORM_PROGRAM_LOAD, 2u * i);
        f.write(NV4097_SET_TRANSFORM_PROGRAM, i);
    }
    CHECK(expect_reason(f, MS_NDL_FB_OVERFLOW, why, sizeof(why)));
    f = Fifo();
    f.write(NV4097_SET_TRANSFORM_PROGRAM_LOAD, 0u);
    for (uint32_t i = 0u; i <= MS_NDL_MAX_VP_UCODE_WORDS; ++i) {
        f.write(NV4097_SET_TRANSFORM_PROGRAM, w[i & 31u]);
    }
    CHECK(expect_reason(f, MS_NDL_FB_OVERFLOW, why, sizeof(why)));
    f = Fifo();
    f.write(NV4097_SET_TRANSFORM_PROGRAM_LOAD, 0u);
    for (uint32_t i = 0u; i < MS_NDL_MAX_VP_UCODE_WORDS; ++i) {
        f.write(NV4097_SET_TRANSFORM_PROGRAM, w[i & 31u]);
    }
    f.begin(kPrimTriangles);
    f.draw(true, 0u, 4u, true);
    f.end();
    CHECK(shape_of(f) != nullptr);
    f = Fifo();
    /* 2100 draws with 16 attribute deltas give 33600 entries. The limit is
     * MS_NDL_MAX_DRAW_ATTRS (32768). */
    f.begin(kPrimTriangles);
    for (uint32_t d = 0u; d < 2100u; ++d) {
        for (uint32_t a = 0u; a < 16u; ++a) {
            f.write(NV4097_SET_VERTEX_DATA_ARRAY_OFFSET + a * 4u, d * 16u + a);
            f.write(NV4097_SET_VERTEX_DATA_ARRAY_FORMAT + a * 4u, 0x00000601u + d);
        }
        f.draw(true, d * 8u, 4u, false);
    }
    if (!expect_reason(f, MS_NDL_FB_OVERFLOW, why, sizeof(why))) {
        std::fprintf(stderr, "attribute entries: %s\n", why);
        CHECK(false);
    }
    f = Fifo();
    f.begin(kPrimTriangles);
    for (uint32_t d = 0u; d < 33u; ++d) {
        for (uint32_t lane = 0u; lane < 64u; ++lane) {
            f.write(M_VDATA_4F + lane * 4u, d * 64u + lane);
        }
        f.draw(true, d * 8u, 4u, false);
    }
    CHECK(expect_reason(f, MS_NDL_FB_OVERFLOW, why, sizeof(why)));
    f = Fifo();
    f.begin(kPrimTriangles);
    for (uint32_t g = 0u; g < 300u; ++g) {
        for (const ScalarGen& sg : kScalarGens) f.write(sg.method, 0x100u + g);
        f.draw(true, g * 8u, 4u, false);
    }
    CHECK(expect_reason(f, MS_NDL_FB_OVERFLOW, why, sizeof(why)));
    f = Fifo();
    f.begin(kPrimTriangles);
    for (uint32_t g = 0u; g < 103u; ++g) {
        for (uint32_t u = 0u; u < 16u; ++u) {
            f.write(NV4097_SET_TEXTURE_OFFSET + u * 0x20u, g);
        }
        for (uint32_t u = 0u; u < 4u; ++u) {
            f.write(NV4097_SET_VERTEX_TEXTURE_OFFSET + u * 0x20u, g);
        }
        f.draw(true, g * 8u, 4u, false);
    }
    CHECK(expect_reason(f, MS_NDL_FB_OVERFLOW, why, sizeof(why)));
    return 0;
}

/* ---------------------------------------------------------------- hook --- */

void set_context(uint32_t begin, uint32_t end, uint32_t current) {
    vm_write32(kCtrlPtrAddr, kCtrlAddr);
    vm_write32(kCtxAddr + 0u, begin);
    vm_write32(kCtxAddr + 4u, end);
    vm_write32(kCtxAddr + 8u, current);
    vm_write32(kCtrlAddr + 0u, 0x40u);
    vm_write32(kCtrlAddr + 4u, 0u);
    vm_write32(kCtrlAddr + 8u, 0u);
}

/* One in-scope list render. The stub appends the span, then the hook runs. */
void run_list(const Fifo& span, const ListPlan& plan) {
    g_plan = plan;
    g_plan.span = &span.bytes;
    std::memset(g_guest + kFifoBegin, 0xA5, 0x10000u);
    set_context(kFifoBegin, kFifoEnd, kFifoBegin);
    ppu_context ctx{};
    native_shadow_pass_scope(&ctx);
}

bool guest_fifo_equals(const Fifo& span) {
    return std::memcmp(g_guest + kFifoBegin, span.bytes.data(), span.bytes.size()) == 0;
}

Fifo hook_span() {
    Fifo f;
    const std::vector<uint32_t> w = series(8u, 0x1000u);
    f.write(NV4097_SET_TRANSFORM_CONSTANT_LOAD, 96u);
    f.write_inc(NV4097_SET_TRANSFORM_CONSTANT, w.data(), 8u);
    f.begin(kPrimTriangles);
    f.draw(true, 0u, 300u, true);
    f.end();
    f.write(NV4097_SET_TRANSFORM_CONSTANT_LOAD, 32u);
    return f;
}

ListPlan plan_with(uint32_t begin, uint32_t end, uint32_t cur, uint32_t put) {
    ListPlan p{};
    p.begin_delta = begin;
    p.end_delta = end;
    p.cur_delta = cur;
    p.put_delta = put;
    return p;
}

int test_hook() {
    const Fifo span = hook_span();
    const uint32_t size = static_cast<uint32_t>(span.bytes.size());
    const uint32_t words = size / 4u;
    MsNativePassCounters c{};
    MsNativeCompareSpan entry{};
    int mode = 99;

    /* Mode strings. */
    CHECK(ms_shadow_pass_fixture_parse_mode("off", &mode) != 0 && mode == MS_NDL_MODE_OFF);
    CHECK(ms_shadow_pass_fixture_parse_mode("", &mode) != 0 && mode == MS_NDL_MODE_OFF);
    CHECK(ms_shadow_pass_fixture_parse_mode(nullptr, &mode) != 0 && mode == MS_NDL_MODE_OFF);
    CHECK(ms_shadow_pass_fixture_parse_mode("native", &mode) != 0 && mode == MS_NDL_MODE_NATIVE);
    CHECK(ms_shadow_pass_fixture_parse_mode("compare", &mode) != 0 && mode == MS_NDL_MODE_COMPARE);
    CHECK(ms_shadow_pass_fixture_parse_mode("Native", &mode) == 0);
    CHECK(ms_shadow_pass_fixture_parse_mode("shadow", &mode) == 0);
    for (uint32_t r = 0u; r < MS_NDL_FB_COUNT; ++r) {
        CHECK(ms_ndl_fallback_reason_name(static_cast<MsNativeFallbackReason>(r)) != nullptr);
    }
    CHECK(std::strcmp(ms_ndl_fallback_reason_name(MS_NDL_FB_NONE), "none") == 0);

    /* Mode off: the original path only. */
    ms_shadow_pass_fixture_reset("off", kCtxAddr, kCtrlPtrAddr);
    CHECK(ms_shadow_pass_mode() == MS_NDL_MODE_OFF);
    run_list(span, ListPlan{});
    CHECK(g_plan.list_calls == 1u);
    CHECK(guest_fifo_equals(span) && vm_read32(kCtxAddr + 8u) == kFifoBegin + size);
    ms_ndl_get_counters(&c);
    CHECK(c.fallback_passes == 1u && c.fb_reasons[MS_NDL_FB_MODE_OFF] == 1u);
    CHECK(c.native_passes == 0u && c.compare_passes == 0u);
    CHECK(ms_ndl_compare_peek(&entry) == 0);

    /* Compare mode: the guest FIFO and current stay untouched, the queue holds the span. */
    ms_shadow_pass_fixture_reset("compare", kCtxAddr, kCtrlPtrAddr);
    CHECK(ms_shadow_pass_mode() == MS_NDL_MODE_COMPARE);
    run_list(span, ListPlan{});
    CHECK(guest_fifo_equals(span) && vm_read32(kCtxAddr + 8u) == kFifoBegin + size);
    ms_ndl_get_counters(&c);
    CHECK(c.native_passes == 1u && c.compare_passes == 1u && c.native_draws == 1u);
    CHECK(c.native_groups == 1u && c.fallback_passes == 0u);
    CHECK(ms_ndl_compare_peek(&entry) == 1);
    CHECK(ms_ndl_compare_pop(&entry) == 1);
    CHECK(entry.fifo_start_ea == kFifoBegin && entry.fifo_end_ea == kFifoBegin + size);
    CHECK(entry.pass_id == 1u && entry.frame_index == 0u && entry.slot_index < MS_NDL_RING_SLOTS);
    const MsNativeDrawPass* p = ms_ndl_acquire_slot(entry.slot_index);
    CHECK(p != nullptr);
    if (p == nullptr) return 1;
    const uint64_t hash0 = p->fifo_hash;
    CHECK(p->pass_id == entry.pass_id && p->slot_index == entry.slot_index);
    CHECK(p->fifo_word_count == words && p->fifo_start_ea == kFifoBegin);
    CHECK(hash0 == ms_ndl_span_hash(g_guest + kFifoBegin, words));
    CHECK(ms_ndl_acquire_slot(entry.slot_index) == nullptr);
    ms_ndl_release_slot(entry.slot_index);
    CHECK(ms_ndl_acquire_slot(entry.slot_index) == nullptr);
    CHECK(ms_ndl_compare_pop(&entry) == 0);

    /* A modified guest byte changes the span hash. */
    g_guest[kFifoBegin + 12u] ^= 0xFFu;
    CHECK(ms_ndl_span_hash(g_guest + kFifoBegin, words) != hash0);

    /* Native mode: the marker replaces word 0, current is at saved_cur + 4. */
    ms_shadow_pass_fixture_reset("native", kCtxAddr, kCtrlPtrAddr);
    CHECK(ms_shadow_pass_mode() == MS_NDL_MODE_NATIVE);
    run_list(span, ListPlan{});
    const uint32_t marker = vm_read32(kFifoBegin);
    CHECK((marker & MS_NDL_MARKER_MASK) == MS_NDL_MARKER_BASE);
    const uint32_t slot = marker & MS_NDL_MARKER_SLOT_MASK;
    CHECK(slot < MS_NDL_RING_SLOTS);
    CHECK(std::memcmp(g_guest + kFifoBegin + 4u, span.bytes.data() + 4u, size - 4u) == 0);
    CHECK(vm_read32(kCtxAddr + 8u) == kFifoBegin + 4u);
    const MsNativeDrawPass* n = ms_ndl_acquire_slot(slot);
    CHECK(n != nullptr);
    if (n != nullptr) {
        CHECK(n->slot_index == slot && n->draw_count == 1u);
        CHECK(n->fifo_hash == ms_ndl_span_hash(g_guest + kFifoBegin, words));
        ms_ndl_release_slot(slot);
    }
    ms_ndl_get_counters(&c);
    CHECK(c.native_passes == 1u && c.compare_passes == 0u);
    CHECK(ms_ndl_compare_peek(&entry) == 0);

    /* Out of scope: the hook passes through and counts. */
    ms_shadow_pass_fixture_reset("compare", kCtxAddr, kCtrlPtrAddr);
    g_plan = ListPlan{};
    g_plan.span = &span.bytes;
    set_context(kFifoBegin, kFifoEnd, kFifoBegin);
    {
        ppu_context ctx{};
        native_shadow_pass_list(&ctx);
    }
    CHECK(g_plan.list_calls == 1u && guest_fifo_equals(span));
    ms_ndl_get_counters(&c);
    CHECK(c.out_of_scope_calls == 1u && c.native_passes == 0u && c.fallback_passes == 0u);
    CHECK(ms_ndl_compare_peek(&entry) == 0);

    /* A changed begin, end or put, a misaligned current and a backward current. */
    const uint32_t backward = 0u - size - 4u;
    const ListPlan guards[] = {
        plan_with(4u, 0u, 0u, 0u),  plan_with(0u, 4u, 0u, 0u), plan_with(0u, 0u, 0u, 4u),
        plan_with(0u, 0u, 1u, 0u),  plan_with(0u, 0u, 2u, 0u), plan_with(0u, 0u, backward, 0u)};
    for (const ListPlan& g : guards) {
        ms_shadow_pass_fixture_reset("compare", kCtxAddr, kCtrlPtrAddr);
        run_list(span, g);
        ms_ndl_get_counters(&c);
        CHECK(c.fallback_passes == 1u && c.fb_reasons[MS_NDL_FB_WRAP_OR_JUMP] == 1u);
        CHECK(c.native_passes == 0u && ms_ndl_compare_peek(&entry) == 0);
        CHECK(guest_fifo_equals(span));
    }

    /* Empty span. */
    ms_shadow_pass_fixture_reset("compare", kCtxAddr, kCtrlPtrAddr);
    run_list(Fifo(), ListPlan{});
    ms_ndl_get_counters(&c);
    CHECK(c.fallback_passes == 1u && c.fb_reasons[MS_NDL_FB_EMPTY_SPAN] == 1u);

    /* Ring full: four passes hold the four slots. The fifth falls back. */
    ms_shadow_pass_fixture_reset("compare", kCtxAddr, kCtrlPtrAddr);
    for (uint32_t i = 0u; i < MS_NDL_RING_SLOTS; ++i) run_list(span, ListPlan{});
    run_list(span, ListPlan{});
    CHECK(guest_fifo_equals(span) && vm_read32(kCtxAddr + 8u) == kFifoBegin + size);
    ms_ndl_get_counters(&c);
    CHECK(c.native_passes == MS_NDL_RING_SLOTS && c.compare_passes == MS_NDL_RING_SLOTS);
    CHECK(c.fallback_passes == 1u && c.fb_reasons[MS_NDL_FB_RING_BUSY] == 1u);
    for (uint32_t i = 0u; i < MS_NDL_RING_SLOTS; ++i) {
        CHECK(ms_ndl_compare_pop(&entry) == 1);
        CHECK(entry.pass_id == i + 1u);
        CHECK(ms_ndl_acquire_slot(entry.slot_index) != nullptr);
        ms_ndl_release_slot(entry.slot_index);
    }
    CHECK(ms_ndl_compare_pop(&entry) == 0);
    run_list(span, ListPlan{});
    ms_ndl_get_counters(&c);
    CHECK(c.native_passes == MS_NDL_RING_SLOTS + 1u && c.compare_passes == MS_NDL_RING_SLOTS + 1u);

    /* A compile failure frees its slot and keeps the guest FIFO. */
    Fifo bad = hook_span();
    bad.write(0x2070u, 1u);
    ms_shadow_pass_fixture_reset("compare", kCtxAddr, kCtrlPtrAddr);
    run_list(bad, ListPlan{});
    CHECK(guest_fifo_equals(bad));
    ms_ndl_get_counters(&c);
    CHECK(c.fallback_passes == 1u && c.fb_reasons[MS_NDL_FB_UNSUPPORTED_METHOD] == 1u);
    for (uint32_t i = 0u; i < MS_NDL_RING_SLOTS; ++i) run_list(span, ListPlan{});
    ms_ndl_get_counters(&c);
    CHECK(c.native_passes == MS_NDL_RING_SLOTS && c.fallback_passes == 1u);

    /* An unexpected primitive and a malformed header inside the span. */
    Fifo poly;
    poly.begin(kPrimPolygon);
    poly.draw(true, 0u, 4u, true);
    poly.end();
    ms_shadow_pass_fixture_reset("compare", kCtxAddr, kCtrlPtrAddr);
    run_list(poly, ListPlan{});
    ms_ndl_get_counters(&c);
    CHECK(c.fallback_passes == 1u && c.fb_reasons[MS_NDL_FB_UNSUPPORTED_PRIM] == 1u);
    CHECK(guest_fifo_equals(poly));
    Fifo jump = hook_span();
    jump.word(0x20000400u);
    ms_shadow_pass_fixture_reset("native", kCtxAddr, kCtrlPtrAddr);
    run_list(jump, ListPlan{});
    ms_ndl_get_counters(&c);
    if (!(c.fallback_passes == 1u && c.fb_reasons[MS_NDL_FB_WRAP_OR_JUMP] == 1u)) {
        std::fprintf(stderr, "jump word in the span: fallback %llu, wrap %llu, native %llu\n",
                     static_cast<unsigned long long>(c.fallback_passes),
                     static_cast<unsigned long long>(c.fb_reasons[MS_NDL_FB_WRAP_OR_JUMP]),
                     static_cast<unsigned long long>(c.native_passes));
        CHECK(false);
    }
    CHECK(guest_fifo_equals(jump) && vm_read32(kCtxAddr + 8u) == kFifoBegin + jump.bytes.size());
    return 0;
}

/* A producer thread and a consumer thread share the ring and the compare queue.
 * Every entry that the consumer reads holds the pass of its own pass_id. */
int test_threads() {
    const Fifo span = hook_span();
    const uint32_t size = static_cast<uint32_t>(span.bytes.size());
    const uint32_t words = size / 4u;
    const uint32_t passes = 4000u;
    std::atomic<uint32_t> bad{0u};
    std::atomic<uint32_t> consumed{0u};
    std::atomic<bool> producer_done{false};

    ms_shadow_pass_fixture_reset("compare", kCtxAddr, kCtrlPtrAddr);
    g_plan = ListPlan{};
    g_plan.span = &span.bytes;

    std::thread producer([&]() {
        ppu_context ctx{};
        for (uint32_t i = 0u; i < passes; ++i) {
            vm_write32(kCtxAddr + 8u, kFifoBegin);
            native_shadow_pass_scope(&ctx);
        }
    });
    std::thread consumer([&]() {
        uint32_t last_id = 0u;
        MsNativeCompareSpan e{};
        for (;;) {
            if (ms_ndl_compare_pop(&e)) {
                const MsNativeDrawPass* p = ms_ndl_acquire_slot(e.slot_index);
                if (p == nullptr) {
                    ++bad;
                } else {
                    if (p->pass_id != e.pass_id || p->slot_index != e.slot_index ||
                        p->draw_count != 1u || p->group_count != 1u ||
                        p->draws[0].count != 300u || p->draws[0].first_index != 0u ||
                        p->fifo_word_count != words || p->fifo_end_ea != kFifoBegin + size) {
                        ++bad;
                    }
                    ms_ndl_release_slot(e.slot_index);
                }
                if (e.pass_id != last_id + 1u) ++bad;
                last_id = e.pass_id;
                ++consumed;
            } else if (producer_done.load()) {
                break;
            } else {
                std::this_thread::yield();
            }
        }
    });
    producer.join();
    producer_done.store(true);
    consumer.join();

    CHECK(bad.load() == 0u);
    MsNativePassCounters c{};
    ms_ndl_get_counters(&c);
    CHECK(consumed.load() == c.compare_passes);
    CHECK(c.native_passes == c.compare_passes && c.compare_passes > 0u);
    CHECK(c.native_passes + c.fallback_passes == passes);
    CHECK(c.fallback_passes == c.fb_reasons[MS_NDL_FB_RING_BUSY]);
    return 0;
}

} // namespace

int main() {
    int rc = 0;
    rc |= test_scalar_table();
    rc |= test_keys();
    rc |= test_benign();
    rc |= test_deterministic();
    rc |= test_random();
    rc |= test_compiler_fallbacks();
    rc |= test_hook();
    rc |= test_threads();
    if (rc != 0) {
        std::fprintf(stderr, "FAIL native shadow pass producer\n");
        return 1;
    }
    std::puts("PASS native shadow pass producer: keys, benign methods, spans, fallbacks, hook, threads");
    return 0;
}
