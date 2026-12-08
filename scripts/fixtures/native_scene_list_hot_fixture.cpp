#define MOTORSTORM_SCENE_LIST_HOT_FIXTURE 1
#include "native_scene_list_hot_api.h"

#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <vector>

extern "C" {
uint8_t* vm_base = nullptr;
uint64_t ppu_vm_size = 0;
uint32_t ppu_fm_slow = 0;
int      ppu_fm_spin_det = 0;
uint8_t  ppu_fm_kind[65536] = {};
int      g_spu_coh_armed = 0;
PPU_THREAD_LOCAL void (*g_trampoline_fn)(void*) = nullptr;
}

static std::uint32_t g_coh_hit_line = 0xFFFFFFFFu;

extern "C" int spu_coh_bitmap_test(uint32_t ea) {
    return (ea >> PPU_FM_COH_LINE_SHIFT) == g_coh_hit_line ? 1 : 0;
}

extern "C" void vm_cpu_read_sync(uint32_t, uint32_t) {}

void motorstorm_scene_rigid_body_transforms_set(ppu_context* ctx);
void motorstorm_scene_generate_cull_list(ppu_context* ctx);

namespace {

inline std::uint32_t bswap32(std::uint32_t x) {
#if defined(_MSC_VER) && !defined(__clang__)
    return _byteswap_ulong(x);
#else
    return __builtin_bswap32(x);
#endif
}

inline std::uint32_t rd32(const std::uint8_t* mem, std::uint32_t ea) {
    std::uint32_t v;
    std::memcpy(&v, mem + ea, 4);
    return bswap32(v);
}

inline void wr32(std::uint8_t* mem, std::uint32_t ea, std::uint32_t v) {
    const std::uint32_t be = bswap32(v);
    std::memcpy(mem + ea, &be, 4);
}

inline float rd_f32(const std::uint8_t* mem, std::uint32_t ea) {
    const std::uint32_t bits = rd32(mem, ea);
    float f;
    std::memcpy(&f, &bits, 4);
    return f;
}

inline void wr_f32(std::uint8_t* mem, std::uint32_t ea, float f) {
    std::uint32_t bits;
    std::memcpy(&bits, &f, 4);
    wr32(mem, ea, bits);
}

struct XorShift32 {
    std::uint32_t s;
    explicit XorShift32(std::uint32_t seed) : s(seed) {}
    std::uint32_t next() {
        std::uint32_t x = s;
        x ^= x << 13;
        x ^= x >> 17;
        x ^= x << 5;
        s = x;
        return x;
    }
    float next_float() {
        const std::int32_t v = static_cast<std::int32_t>(next() % 2001u) - 1000;
        return static_cast<float>(v) * 0.01f;
    }
};

struct SetTransformCall {
    std::uint32_t rb_ea;
    std::uint8_t  mat[64];
    bool operator==(const SetTransformCall& o) const {
        return rb_ea == o.rb_ea && std::memcmp(mat, o.mat, 64) == 0;
    }
};

struct SetLocalCall {
    std::uint32_t hier_ea;
    std::uint32_t node_idx;
    std::uint8_t  mat[64];
    bool operator==(const SetLocalCall& o) const {
        return hier_ea == o.hier_ea && node_idx == o.node_idx && std::memcmp(mat, o.mat, 64) == 0;
    }
};

struct GetLocalCall {
    std::uint32_t hier_ea;
    std::uint32_t node_idx;
    bool operator==(const GetLocalCall& o) const {
        return hier_ea == o.hier_ea && node_idx == o.node_idx;
    }
};

struct PlaneCall {
    std::uint8_t pos[16];
    std::uint8_t neg_dir[16];
    bool operator==(const PlaneCall& o) const {
        return std::memcmp(pos, o.pos, 16) == 0 && std::memcmp(neg_dir, o.neg_dir, 16) == 0;
    }
};

struct CallLog {
    std::vector<SetTransformCall> set_transforms;
    std::vector<SetLocalCall>     set_locals;
    std::vector<GetLocalCall>     get_locals;
    std::vector<PlaneCall>        planes;
    int                           tanf_calls = 0;

    void clear() {
        set_transforms.clear();
        set_locals.clear();
        get_locals.clear();
        planes.clear();
        tanf_calls = 0;
    }
};

CallLog* g_active_log = nullptr;
int g_orig_rb_calls = 0;
int g_orig_cull_calls = 0;
bool g_use_trampoline = true;

// Deterministic synthetic matrix for dirty non-root GetLocalToWorld.
void fill_dirty_child_matrix(std::uint8_t* dst, std::uint32_t hier_ea, std::uint32_t node_idx) {
    for (std::uint32_t i = 0; i < 16; ++i) {
        const float v = static_cast<float>((hier_ea & 0xFFu) + node_idx * 17u + i) * 0.25f;
        wr_f32(dst, i * 4u, v);
    }
}

void trampoline_set_transform(void* raw) {
    auto* ctx = static_cast<ppu_context*>(raw);
    SetTransformCall c{};
    c.rb_ea = static_cast<std::uint32_t>(ctx->gpr[3]);
    const std::uint32_t mat_ea = static_cast<std::uint32_t>(ctx->gpr[4]);
    std::memcpy(c.mat, vm_base + mat_ea, 64);
    if (g_active_log) g_active_log->set_transforms.push_back(c);
}

void trampoline_tanf(void* raw) {
    auto* ctx = static_cast<ppu_context*>(raw);
    if (g_active_log) g_active_log->tanf_calls += 1;
    const float x = static_cast<float>(ctx->fpr[1]);
    ctx->fpr[1] = static_cast<double>(std::tan(x));
}

void ref_plane_ctor(std::uint8_t* mem, std::uint32_t dst_ea,
                    std::uint32_t pos_ea, std::uint32_t dir_ea, CallLog* log) {
    PlaneCall c{};
    std::memcpy(c.pos, mem + (pos_ea & ~0xFu), 16);
    std::memcpy(c.neg_dir, mem + (dir_ea & ~0xFu), 16);
    if (log) log->planes.push_back(c);
    // Exact Plane(pos, dir): xyz = dir.xyz, w = -dot(pos.xyz, dir.xyz).
    const float px = rd_f32(mem, (pos_ea & ~0xFu) + 0);
    const float py = rd_f32(mem, (pos_ea & ~0xFu) + 4);
    const float pz = rd_f32(mem, (pos_ea & ~0xFu) + 8);
    const float dx = rd_f32(mem, (dir_ea & ~0xFu) + 0);
    const float dy = rd_f32(mem, (dir_ea & ~0xFu) + 4);
    const float dz = rd_f32(mem, (dir_ea & ~0xFu) + 8);
    const float w = -(px * dx + py * dy + pz * dz);
    wr_f32(mem, (dst_ea & ~0xFu) + 0, dx);
    wr_f32(mem, (dst_ea & ~0xFu) + 4, dy);
    wr_f32(mem, (dst_ea & ~0xFu) + 8, dz);
    wr_f32(mem, (dst_ea & ~0xFu) + 12, w);
}

void ref_set_local_to_world_nonroot(std::uint8_t* mem, std::uint32_t hier_ea,
                                    std::uint32_t node_idx, const std::uint8_t* mat,
                                    CallLog* log) {
    SetLocalCall c{};
    c.hier_ea = hier_ea;
    c.node_idx = node_idx;
    std::memcpy(c.mat, mat, 64);
    if (log) log->set_locals.push_back(c);
    // Mark dirty and stamp local slot with an XORed tag to prove non-root path ran identically.
    const std::uint32_t local_arr = rd32(mem, hier_ea + 0x0Cu);
    const std::uint32_t dst_ea = (local_arr + (node_idx << 6)) & ~0xFu;
    for (std::size_t i = 0; i < 64; ++i) {
        mem[dst_ea + i] = static_cast<std::uint8_t>(mat[i] ^ 0x5Au);
    }
    mem[hier_ea + 0x1Cu] = 1u;
}

void ref_get_local_to_world(std::uint8_t* mem, std::uint32_t hier_ea,
                            std::uint32_t dst_ea, std::uint32_t node_idx, CallLog* log) {
    if (mem[hier_ea + 0x1Cu] == 0u) {
        const std::uint32_t world_arr = rd32(mem, hier_ea + 0x10u);
        const std::uint32_t src_ea = (world_arr + (node_idx << 6)) & ~0xFu;
        std::memcpy(mem + (dst_ea & ~0xFu), mem + src_ea, 64);
        return;
    }
    const std::uint32_t parent_arr = rd32(mem, hier_ea + 0x18u);
    if (rd32(mem, parent_arr + (node_idx << 2)) == node_idx) {
        const std::uint32_t local_arr = rd32(mem, hier_ea + 0x0Cu);
        const std::uint32_t src_ea = (local_arr + (node_idx << 6)) & ~0xFu;
        std::memcpy(mem + (dst_ea & ~0xFu), mem + src_ea, 64);
        return;
    }
    if (log) log->get_locals.push_back({hier_ea, node_idx});
    fill_dirty_child_matrix(mem + (dst_ea & ~0xFu), hier_ea, node_idx);
}

void ref_set_local_to_world(std::uint8_t* mem, std::uint32_t hier_ea,
                            std::uint32_t node_idx, const std::uint8_t* mat, CallLog* log) {
    const std::uint32_t parent_arr = rd32(mem, hier_ea + 0x18u);
    if (rd32(mem, parent_arr + (node_idx << 2)) == node_idx) {
        const std::uint32_t local_arr = rd32(mem, hier_ea + 0x0Cu);
        std::memcpy(mem + ((local_arr + (node_idx << 6)) & ~0xFu), mat, 64);
        const std::uint32_t res_ptr = rd32(mem, hier_ea + 0x04u);
        if (rd32(mem, res_ptr + 0x20u) == 1u) {
            mem[hier_ea + 0x1Cu] = 0u;
            const std::uint32_t world_arr = rd32(mem, hier_ea + 0x10u);
            std::memcpy(mem + ((world_arr + (node_idx << 6)) & ~0xFu), mat, 64);
        } else {
            mem[hier_ea + 0x1Cu] = 1u;
        }
    } else {
        ref_set_local_to_world_nonroot(mem, hier_ea, node_idx, mat, log);
    }
}

bool ref_is_nan_or_inf(const std::uint8_t* p) {
    std::uint32_t v;
    std::memcpy(&v, p, 4);
    return (bswap32(v) & 0x7F800000u) == 0x7F800000u;
}

void ref_rigid_body_transforms_set(std::uint8_t* mem, std::uint32_t this_ea,
                                   std::uint32_t toc_ea, CallLog* log) {
    std::uint32_t it = rd32(mem, this_ea + 0x08u);
    std::uint32_t end = rd32(mem, this_ea + 0x0Cu);
    if (it == end) return;
    const std::uint32_t const_ea = rd32(mem, toc_ea + 0x4A68u) & ~0xFu;
    std::uint8_t one_be[4];
    std::memcpy(one_be, mem + const_ea, 4);

    while (it != end) {
        const std::uint32_t obj_idx = rd32(mem, it);
        const std::uint32_t table_ea = rd32(mem, this_ea + 0x60u);
        const std::uint32_t obj_ea = rd32(mem, table_ea + (obj_idx << 2));
        const std::uint32_t hier_ea = obj_ea + 0x0Cu;
        const std::uint32_t bindings_ea = rd32(mem, obj_ea + 0x08u);
        const std::uint32_t count = rd32(mem, bindings_ea + 0x10u);
        if (count == 0u) {
            it += 0xCu;
            continue;
        }
        for (std::uint32_t i = 0; i < count; ++i) {
            const std::uint32_t arr = rd32(mem, bindings_ea + 0x0Cu);
            const std::uint32_t b_ea = arr + i * 12u;
            const std::uint32_t rb_ea = rd32(mem, b_ea + 0x04u);
            if (rb_ea == 0u || mem[b_ea + 0x08u] == 0u) continue;
            const std::uint32_t node_idx = rd32(mem, b_ea);
            if (mem[b_ea + 0x09u] == 0u) {
                std::uint8_t mat[64];
                std::memcpy(mat, mem + ((rb_ea + 0xB0u) & ~0xFu), 64);
                std::memcpy(mat + 60, one_be, 4);
                ref_set_local_to_world(mem, hier_ea, node_idx, mat, log);
            } else {
                std::uint8_t mat[64];
                std::uint32_t scratch = 0x180000u;
                ref_get_local_to_world(mem, hier_ea, scratch, node_idx, log);
                std::memcpy(mat, mem + scratch, 64);
                std::uint8_t out[64];
                if (ref_is_nan_or_inf(mat + 48) || ref_is_nan_or_inf(mat + 52) ||
                    ref_is_nan_or_inf(mat + 56)) {
                    std::memset(out, 0, 64);
                    wr32(out, 0x00, 0x3F800000u);
                    wr32(out, 0x14, 0x3F800000u);
                    wr32(out, 0x28, 0x3F800000u);
                } else {
                    bool ok = true;
                    for (std::size_t off = 0; off < 64; off += 4) {
                        if (ref_is_nan_or_inf(mat + off)) { ok = false; break; }
                    }
                    if (!ok) {
                        std::memset(out, 0, 48);
                        wr32(out, 0x00, 0x3F800000u);
                        wr32(out, 0x14, 0x3F800000u);
                        wr32(out, 0x28, 0x3F800000u);
                        std::memcpy(out + 48, mat + 48, 16);
                    } else {
                        std::memcpy(out, mat, 64);
                    }
                }
                SetTransformCall c{};
                c.rb_ea = rb_ea;
                std::memcpy(c.mat, out, 64);
                if (log) log->set_transforms.push_back(c);
            }
        }
        end = rd32(mem, this_ea + 0x0Cu);
        it += 0xCu;
    }
}

void ref_generate_cull_list(std::uint8_t* mem, std::uint32_t this_ea,
                            std::uint32_t view_ea, std::uint32_t toc_ea, CallLog* log) {
    if (log) log->tanf_calls += 1;
    const float angle = rd_f32(mem, view_ea + 0x3F0u);
    const double t = static_cast<double>(std::tan(angle));
    const double num = static_cast<double>(rd_f32(mem, toc_ea + 0x4A54u));
    double r;
    if (num != num) {
        std::uint64_t b; std::memcpy(&b, &num, 8); b |= 0x0008000000000000ull; std::memcpy(&r, &b, 8);
    } else if (t != t) {
        std::uint64_t b; std::memcpy(&b, &t, 8); b |= 0x0008000000000000ull; std::memcpy(&r, &b, 8);
    } else {
        r = num / t;
        if (r != r) {
            const std::uint64_t q = 0x7FF8000000000000ull;
            std::memcpy(&r, &q, 8);
        }
    }
    wr_f32(mem, this_ea + 0x3Cu, static_cast<float>(r));

    const std::uint32_t neg_mask_ea = rd32(mem, toc_ea + 0x4A50u) & ~0xFu;
    const std::uint32_t view_dir_ea = (view_ea + 0xD0u) & ~0xFu;
    const std::uint32_t scratch_neg = 0x180100u;
    const std::uint32_t scratch_pln = 0x180110u;
    for (std::size_t i = 0; i < 16; ++i) {
        mem[scratch_neg + i] = static_cast<std::uint8_t>(mem[view_dir_ea + i] ^ mem[neg_mask_ea + i]);
    }
    ref_plane_ctor(mem, scratch_pln, view_ea + 0xE0u, scratch_neg, log);
    std::memcpy(mem + ((this_ea + 0x40u) & ~0xFu), mem + scratch_pln, 16);

    const std::uint32_t begin = rd32(mem, this_ea + 0x08u);
    const std::uint32_t end = rd32(mem, this_ea + 0x0Cu);
    for (std::uint32_t it = begin; it != end; it += 0xCu) {
        const std::uint32_t obj_idx = rd32(mem, it);
        const std::uint32_t idx_begin = rd32(mem, it + 0x04u);
        const std::uint32_t idx_end = rd32(mem, it + 0x08u);
        if (idx_end <= idx_begin) continue;
        const std::uint32_t table_ea = rd32(mem, this_ea + 0x60u);
        const std::uint32_t obj_ea = rd32(mem, table_ea + (obj_idx << 2));
        const std::uint32_t hier_ea = obj_ea + 0x0Cu;
        for (std::uint32_t j = idx_begin; j < idx_end; ++j) {
            const std::uint32_t k = j - idx_begin;
            const std::uint32_t flags_arr = rd32(mem, obj_ea + 0x34u);
            const std::uint32_t flag = rd32(mem, flags_arr + k * 4u);
            const std::uint32_t cull_arr = rd32(mem, this_ea + 0x34u);
            const std::uint32_t c_ea = cull_arr + j * 20u + 0x0Cu;
            const std::uint32_t cw = rd32(mem, c_ea);
            if (flag != 0u) {
                wr32(mem, c_ea, cw & ~1u);
            } else {
                wr32(mem, c_ea, cw | 1u);
                const std::uint32_t model_ptr = rd32(mem, obj_ea);
                const std::uint32_t mesh_arr = rd32(mem, model_ptr + 0x24u);
                const std::uint32_t node_idx = rd32(mem, mesh_arr + k * 32u);
                const std::uint32_t dst_mats = rd32(mem, this_ea + 0x70u);
                ref_get_local_to_world(mem, hier_ea, dst_mats + j * 64u, node_idx, log);
            }
        }
    }
}

void fail(const char* msg) {
    std::fprintf(stderr, "FAIL: %s\n", msg);
    std::exit(1);
}

void reset_guards() {
    ppu_fm_slow = 0;
    ppu_fm_spin_det = 0;
    g_spu_coh_armed = 0;
    g_coh_hit_line = 0xFFFFFFFFu;
    std::memset(ppu_fm_kind, 0, sizeof(ppu_fm_kind));
}

struct Arena {
    std::uint32_t cursor;
    explicit Arena(std::uint32_t start) : cursor(start) {}
    std::uint32_t alloc(std::uint32_t size, std::uint32_t align = 16u) {
        cursor = (cursor + align - 1u) & ~(align - 1u);
        const std::uint32_t out = cursor;
        cursor += size;
        return out;
    }
};

constexpr std::uint32_t kMemSize = 0x200000u; // 2 MiB
constexpr std::uint32_t kStackTop = 0x1F0000u;
constexpr std::uint32_t kTocEa = 0x010000u;
constexpr std::uint32_t kCompareLimit = 0x170000u; // Below scratch/stack

void init_toc(std::uint8_t* mem) {
    const std::uint32_t neg_mask_ea = 0x018000u;
    const std::uint32_t one_vec_ea = 0x018010u;
    for (std::uint32_t i = 0; i < 4; ++i) {
        wr32(mem, neg_mask_ea + i * 4u, 0x80000000u);
    }
    wr32(mem, one_vec_ea + 0u, 0x3F800000u); // 1.0f
    wr32(mem, one_vec_ea + 4u, 0x00000000u);
    wr32(mem, one_vec_ea + 8u, 0x00000000u);
    wr32(mem, one_vec_ea + 12u, 0x00000000u);

    wr32(mem, kTocEa + 0x4A50u, neg_mask_ea);
    wr_f32(mem, kTocEa + 0x4A54u, 1.0f);
    wr32(mem, kTocEa + 0x4A68u, one_vec_ea);
}

void build_rb_scene(std::uint8_t* mem, XorShift32& rng, std::uint32_t& out_this_ea,
                    bool force_empty = false, int bad_mode = 0) {
    std::memset(mem, 0, kMemSize);
    init_toc(mem);
    Arena a(0x020000u);

    const std::uint32_t this_ea = a.alloc(0x80u, 16u);
    out_this_ea = this_ea;
    const std::uint32_t n_objs = force_empty ? 0u : (1u + (rng.next() % 5u));
    const std::uint32_t table_ea = a.alloc(64u * 4u, 16u);
    const std::uint32_t vec_ea = a.alloc(n_objs * 0xCu + 16u, 16u);
    wr32(mem, this_ea + 0x08u, vec_ea);
    wr32(mem, this_ea + 0x0Cu, vec_ea + n_objs * 0xCu);
    wr32(mem, this_ea + 0x60u, table_ea);

    for (std::uint32_t o = 0; o < n_objs; ++o) {
        const std::uint32_t obj_idx = o * 4u + (rng.next() % 4u);
        wr32(mem, vec_ea + o * 0xCu, obj_idx);

        const std::uint32_t obj_ea = a.alloc(0x40u, 16u);
        wr32(mem, table_ea + obj_idx * 4u, obj_ea);

        const std::uint32_t hier_ea = obj_ea + 0x0Cu;
        const std::uint32_t num_nodes = (rng.next() % 3u == 0u) ? 1u : (2u + (rng.next() % 4u));
        const std::uint32_t res_ptr = a.alloc(0x30u, 16u);
        wr32(mem, res_ptr + 0x20u, num_nodes);

        // Occasionally unalign local/world arrays by +4/+8 to test & ~0xF alignment masking.
        const std::uint32_t align_jitter = (rng.next() % 4u) * 4u;
        const std::uint32_t local_arr = a.alloc(num_nodes * 64u + 16u, 16u) + align_jitter;
        const std::uint32_t world_arr = a.alloc(num_nodes * 64u + 16u, 16u) + align_jitter;
        const std::uint32_t parent_arr = a.alloc(num_nodes * 4u, 16u);

        wr32(mem, hier_ea + 0x04u, res_ptr);
        wr32(mem, hier_ea + 0x08u, num_nodes);
        wr32(mem, hier_ea + 0x0Cu, local_arr);
        wr32(mem, hier_ea + 0x10u, world_arr);
        wr32(mem, hier_ea + 0x18u, parent_arr);
        mem[hier_ea + 0x1Cu] = static_cast<std::uint8_t>(rng.next() & 1u);

        for (std::uint32_t n = 0; n < num_nodes; ++n) {
            const std::uint32_t parent = (n == 0u || (rng.next() % 2u == 0u)) ? n : 0u;
            wr32(mem, parent_arr + n * 4u, parent);
            for (std::uint32_t f = 0; f < 16u; ++f) {
                wr_f32(mem, ((local_arr + n * 64u) & ~0xFu) + f * 4u, rng.next_float());
                wr_f32(mem, ((world_arr + n * 64u) & ~0xFu) + f * 4u, rng.next_float());
            }
            if (bad_mode == 1 && o == 0u && n == 0u) {
                // NaN in translation y
                wr32(mem, ((world_arr + n * 64u) & ~0xFu) + 52u, 0x7FC00001u);
                wr32(mem, ((local_arr + n * 64u) & ~0xFu) + 52u, 0x7FC00001u);
            } else if (bad_mode == 2 && o == 0u && n == 0u) {
                // +Inf in translation x
                wr32(mem, ((world_arr + n * 64u) & ~0xFu) + 48u, 0x7F800000u);
                wr32(mem, ((local_arr + n * 64u) & ~0xFu) + 48u, 0x7F800000u);
            } else if (bad_mode == 3 && o == 0u && n == 0u) {
                // NaN in rotation row 1 with finite translation
                wr32(mem, ((world_arr + n * 64u) & ~0xFu) + 20u, 0xFFC00002u);
                wr32(mem, ((local_arr + n * 64u) & ~0xFu) + 20u, 0xFFC00002u);
            } else if (bad_mode == 4 && o == 0u && n == 0u) {
                // -Inf in row 3 w with finite translation x/y/z -> hkTransform::isOk fails!
                wr32(mem, ((world_arr + n * 64u) & ~0xFu) + 60u, 0xFF800000u);
                wr32(mem, ((local_arr + n * 64u) & ~0xFu) + 60u, 0xFF800000u);
            }
        }

        const std::uint32_t bindings_ea = a.alloc(0x20u, 16u);
        wr32(mem, obj_ea + 0x08u, bindings_ea);
        const std::uint32_t count = (bad_mode != 0 && o == 0u) ? 2u : (rng.next() % 5u);
        const std::uint32_t arr_ea = a.alloc(count * 12u + 16u, 16u);
        wr32(mem, bindings_ea + 0x0Cu, arr_ea);
        wr32(mem, bindings_ea + 0x10u, count);

        for (std::uint32_t i = 0; i < count; ++i) {
            const std::uint32_t b_ea = arr_ea + i * 12u;
            const std::uint32_t node_idx = (bad_mode != 0 && o == 0u && i == 0u)
                                               ? 0u
                                               : (rng.next() % num_nodes);
            wr32(mem, b_ea + 0x00u, node_idx);
            const bool null_rb = (bad_mode == 0) && (rng.next() % 6u == 0u);
            const std::uint32_t rb_ea = null_rb ? 0u : (a.alloc(0x100u, 16u) + ((rng.next() % 4u) * 4u));
            wr32(mem, b_ea + 0x04u, rb_ea);
            mem[b_ea + 0x08u] = (bad_mode != 0 && o == 0u && i == 0u)
                                    ? 1u
                                    : static_cast<std::uint8_t>((rng.next() % 5u) != 0u ? 1u : 0u);
            mem[b_ea + 0x09u] = (bad_mode != 0 && o == 0u && i == 0u)
                                    ? 1u
                                    : static_cast<std::uint8_t>(rng.next() & 1u);
            if (rb_ea != 0u) {
                for (std::uint32_t f = 0; f < 16u; ++f) {
                    wr_f32(mem, ((rb_ea + 0xB0u) & ~0xFu) + f * 4u, rng.next_float());
                }
                // Non-1.0f sentinel in row3.w to verify TOC 0x4A68 patch overwrites it!
                wr_f32(mem, ((rb_ea + 0xB0u) & ~0xFu) + 60u, 99.5f);
            }
        }
    }
}

void build_cull_scene(std::uint8_t* mem, XorShift32& rng, std::uint32_t& out_this_ea,
                      std::uint32_t& out_view_ea, bool force_empty = false,
                      float angle_override = 0.78539816f, bool use_override = false) {
    std::memset(mem, 0, kMemSize);
    init_toc(mem);
    Arena a(0x020000u);

    const std::uint32_t this_ea = a.alloc(0x80u, 16u);
    const std::uint32_t view_ea = a.alloc(0x410u, 16u);
    out_this_ea = this_ea;
    out_view_ea = view_ea;

    const float angle = use_override ? angle_override : (0.1f + (rng.next() % 130u) * 0.01f);
    wr_f32(mem, view_ea + 0x3F0u, angle);
    for (std::uint32_t i = 0; i < 4u; ++i) {
        wr_f32(mem, view_ea + 0xD0u + i * 4u, rng.next_float());
        wr_f32(mem, view_ea + 0xE0u + i * 4u, rng.next_float());
    }

    const std::uint32_t n_objs = force_empty ? 0u : (1u + (rng.next() % 5u));
    const std::uint32_t table_ea = a.alloc(64u * 4u, 16u);
    const std::uint32_t vec_ea = a.alloc(n_objs * 0xCu + 16u, 16u);
    const std::uint32_t cull_arr = a.alloc(128u * 20u, 16u);
    const std::uint32_t dst_mats = a.alloc(128u * 64u, 16u);

    // Pre-fill cull words with non-zero upper bits so clobbering upper bits is caught!
    for (std::uint32_t j = 0; j < 128u; ++j) {
        wr32(mem, cull_arr + j * 20u + 0x0Cu, 0xA5A5A500u | (rng.next() & 0xFFu));
    }

    wr32(mem, this_ea + 0x08u, vec_ea);
    wr32(mem, this_ea + 0x0Cu, vec_ea + n_objs * 0xCu);
    wr32(mem, this_ea + 0x34u, cull_arr);
    wr32(mem, this_ea + 0x60u, table_ea);
    wr32(mem, this_ea + 0x70u, dst_mats);

    std::uint32_t cursor_j = 0u;
    for (std::uint32_t o = 0; o < n_objs; ++o) {
        const std::uint32_t obj_idx = o * 4u + (rng.next() % 4u);
        const std::uint32_t n_items = (o == 2u) ? 0u : (1u + (rng.next() % 6u));
        wr32(mem, vec_ea + o * 0xCu + 0x00u, obj_idx);
        wr32(mem, vec_ea + o * 0xCu + 0x04u, cursor_j);
        wr32(mem, vec_ea + o * 0xCu + 0x08u, cursor_j + n_items);
        cursor_j += n_items;

        const std::uint32_t obj_ea = a.alloc(0x40u, 16u);
        wr32(mem, table_ea + obj_idx * 4u, obj_ea);

        const std::uint32_t hier_ea = obj_ea + 0x0Cu;
        const std::uint32_t num_nodes = 1u + (rng.next() % 5u);
        const std::uint32_t align_jitter = (rng.next() % 4u) * 4u;
        const std::uint32_t local_arr = a.alloc(num_nodes * 64u + 16u, 16u) + align_jitter;
        const std::uint32_t world_arr = a.alloc(num_nodes * 64u + 16u, 16u) + align_jitter;
        const std::uint32_t parent_arr = a.alloc(num_nodes * 4u, 16u);

        wr32(mem, hier_ea + 0x08u, num_nodes);
        wr32(mem, hier_ea + 0x0Cu, local_arr);
        wr32(mem, hier_ea + 0x10u, world_arr);
        wr32(mem, hier_ea + 0x18u, parent_arr);
        mem[hier_ea + 0x1Cu] = static_cast<std::uint8_t>((rng.next() % 3u) == 0u ? 1u : 0u);

        for (std::uint32_t n = 0; n < num_nodes; ++n) {
            const std::uint32_t parent = (n == 0u || (rng.next() % 2u == 0u)) ? n : 0u;
            wr32(mem, parent_arr + n * 4u, parent);
            for (std::uint32_t f = 0; f < 16u; ++f) {
                wr_f32(mem, ((local_arr + n * 64u) & ~0xFu) + f * 4u, rng.next_float());
                wr_f32(mem, ((world_arr + n * 64u) & ~0xFu) + f * 4u, rng.next_float());
            }
        }

        const std::uint32_t model_ptr = a.alloc(0x30u, 16u);
        const std::uint32_t mesh_arr = a.alloc(n_items * 32u + 16u, 16u);
        const std::uint32_t flags_arr = a.alloc(n_items * 4u + 16u, 16u);
        wr32(mem, obj_ea + 0x00u, model_ptr);
        wr32(mem, model_ptr + 0x24u, mesh_arr);
        wr32(mem, obj_ea + 0x34u, flags_arr);

        for (std::uint32_t k = 0; k < n_items; ++k) {
            const std::uint32_t flag = (rng.next() % 3u == 0u) ? (1u + (rng.next() % 7u)) : 0u;
            wr32(mem, flags_arr + k * 4u, flag);
            wr32(mem, mesh_arr + k * 32u, rng.next() % num_nodes);
        }
    }
}

void run_rb_parity_case(std::vector<std::uint8_t>& mem_nat,
                        std::vector<std::uint8_t>& mem_ref,
                        std::uint32_t this_ea, const char* label) {
    mem_ref = mem_nat;
    CallLog nat_log;
    CallLog ref_log;

    vm_base = mem_nat.data();
    ppu_vm_size = kMemSize;
    reset_guards();
    g_active_log = &nat_log;
    const int orig_before = g_orig_rb_calls;

    ppu_context ctx{};
    ctx.gpr[1] = kStackTop;
    ctx.gpr[2] = kTocEa;
    ctx.gpr[3] = this_ea;
    ctx.lr = 0x00123456u;
    motorstorm_scene_rigid_body_transforms_set(&ctx);
    g_active_log = nullptr;

    if (g_orig_rb_calls != orig_before) fail(label);
    if (ctx.gpr[1] != kStackTop || ctx.gpr[2] != kTocEa || ctx.lr != 0x00123456u) {
        fail("RB context register restore mismatch");
    }

    ref_rigid_body_transforms_set(mem_ref.data(), this_ea, kTocEa, &ref_log);

    if (std::memcmp(mem_nat.data(), mem_ref.data(), kCompareLimit) != 0) {
        fail(label);
    }
    if (nat_log.set_transforms != ref_log.set_transforms ||
        nat_log.set_locals != ref_log.set_locals ||
        nat_log.get_locals != ref_log.get_locals) {
        fail(label);
    }
}

void run_cull_parity_case(std::vector<std::uint8_t>& mem_nat,
                          std::vector<std::uint8_t>& mem_ref,
                          std::uint32_t this_ea, std::uint32_t view_ea,
                          const char* label) {
    mem_ref = mem_nat;
    CallLog nat_log;
    CallLog ref_log;

    vm_base = mem_nat.data();
    ppu_vm_size = kMemSize;
    reset_guards();
    g_active_log = &nat_log;
    const int orig_before = g_orig_cull_calls;

    ppu_context ctx{};
    ctx.gpr[1] = kStackTop;
    ctx.gpr[2] = kTocEa;
    ctx.gpr[3] = this_ea;
    ctx.gpr[4] = view_ea;
    ctx.lr = 0x00654321u;
    motorstorm_scene_generate_cull_list(&ctx);
    g_active_log = nullptr;

    if (g_orig_cull_calls != orig_before) fail(label);
    if (ctx.gpr[1] != kStackTop || ctx.gpr[2] != kTocEa || ctx.lr != 0x00654321u) {
        fail("Cull context register restore mismatch");
    }

    ref_generate_cull_list(mem_ref.data(), this_ea, view_ea, kTocEa, &ref_log);

    if (std::memcmp(mem_nat.data(), mem_ref.data(), kCompareLimit) != 0) {
        fail(label);
    }
    if (nat_log.planes != ref_log.planes ||
        nat_log.get_locals != ref_log.get_locals ||
        nat_log.tanf_calls != ref_log.tanf_calls) {
        fail(label);
    }
}

} // namespace

void game_original_scene_rigid_body_transforms_set(ppu_context*) {
    g_orig_rb_calls += 1;
}

void game_original_scene_generate_cull_list(ppu_context*) {
    g_orig_cull_calls += 1;
}

void func_006BE480(ppu_context* ctx) {
    if (g_use_trampoline) {
        g_trampoline_fn = trampoline_set_transform;
    } else {
        trampoline_set_transform(ctx);
    }
}

void func_006BE4D0(ppu_context* ctx) {
    if (g_use_trampoline) {
        g_trampoline_fn = trampoline_tanf;
    } else {
        trampoline_tanf(ctx);
    }
}

void func_00679C38(ppu_context* ctx) {
    ref_plane_ctor(vm_base,
                   static_cast<std::uint32_t>(ctx->gpr[3]),
                   static_cast<std::uint32_t>(ctx->gpr[4]),
                   static_cast<std::uint32_t>(ctx->gpr[5]),
                   g_active_log);
}

void func_0085BCE8(ppu_context* ctx) {
    ref_get_local_to_world(vm_base,
                           static_cast<std::uint32_t>(ctx->gpr[3]),
                           static_cast<std::uint32_t>(ctx->gpr[4]),
                           static_cast<std::uint32_t>(ctx->gpr[5]),
                           g_active_log);
}

void func_0085CB10(ppu_context* ctx) {
    const std::uint32_t mat_ea = static_cast<std::uint32_t>(ctx->gpr[5]);
    ref_set_local_to_world_nonroot(vm_base,
                                   static_cast<std::uint32_t>(ctx->gpr[3]),
                                   static_cast<std::uint32_t>(ctx->gpr[4]),
                                   vm_base + (mat_ea & ~0xFu),
                                   g_active_log);
}

int main() {
    std::vector<std::uint8_t> mem_nat(kMemSize, 0);
    std::vector<std::uint8_t> mem_ref(kMemSize, 0);
    vm_base = mem_nat.data();
    ppu_vm_size = kMemSize;

    const char* mode = std::getenv("MS_NATIVE_SCENE_LIST_HOT");
    const bool enabled = mode && std::strcmp(mode, "1") == 0;

    if (!enabled) {
        // Mode 0 (or unset): must route both functions to game_original_*.
        // Invalid env (e.g. "2") must throw std::invalid_argument before returning.
        ppu_context ctx{};
        ctx.gpr[1] = kStackTop;
        ctx.gpr[2] = kTocEa;
        ctx.gpr[3] = 0x020000u;
        ctx.gpr[4] = 0x020100u;
        motorstorm_scene_rigid_body_transforms_set(&ctx);
        motorstorm_scene_generate_cull_list(&ctx);
        if (g_orig_rb_calls != 1 || g_orig_cull_calls != 1) {
            fail("reference mode did not delegate to game_original_*");
        }
        std::printf("OK reference-mode PPU_FM4=%d\n", PPU_FM4);
        return 0;
    }

    XorShift32 rng(0xC0FFEE42u);

    // 1. RigidBodyTransformsSet edge cases + 64 randomized scenes.
    {
        std::uint32_t this_ea = 0;
        build_rb_scene(mem_nat.data(), rng, this_ea, true, 0);
        run_rb_parity_case(mem_nat, mem_ref, this_ea, "RB empty list");

        for (int bad = 1; bad <= 4; ++bad) {
            build_rb_scene(mem_nat.data(), rng, this_ea, false, bad);
            run_rb_parity_case(mem_nat, mem_ref, this_ea, "RB NaN/Inf sanitization");
        }
        for (int trial = 0; trial < 64; ++trial) {
            g_use_trampoline = (trial & 1) == 0;
            build_rb_scene(mem_nat.data(), rng, this_ea, false, 0);
            run_rb_parity_case(mem_nat, mem_ref, this_ea, "RB randomized parity");
        }
    }

    // 2. GenerateCullList edge cases + 64 randomized scenes.
    {
        std::uint32_t this_ea = 0;
        std::uint32_t view_ea = 0;
        build_cull_scene(mem_nat.data(), rng, this_ea, view_ea, true);
        run_cull_parity_case(mem_nat, mem_ref, this_ea, view_ea, "Cull empty list");

        // Zero angle -> tan(0) = 0 -> 1.0f / 0.0f = +Inf.
        build_cull_scene(mem_nat.data(), rng, this_ea, view_ea, false, 0.0f, true);
        run_cull_parity_case(mem_nat, mem_ref, this_ea, view_ea, "Cull zero angle");

        // NaN angle -> quiet NaN propagation.
        const float qnan = std::nanf("");
        build_cull_scene(mem_nat.data(), rng, this_ea, view_ea, false, qnan, true);
        run_cull_parity_case(mem_nat, mem_ref, this_ea, view_ea, "Cull NaN angle");

        for (int trial = 0; trial < 64; ++trial) {
            g_use_trampoline = (trial & 1) == 0;
            build_cull_scene(mem_nat.data(), rng, this_ea, view_ea, false);
            run_cull_parity_case(mem_nat, mem_ref, this_ea, view_ea, "Cull randomized parity");
        }
    }

    // 3. Fallback guards for RigidBodyTransformsSet.
    {
        std::uint32_t this_ea = 0;
        build_rb_scene(mem_nat.data(), rng, this_ea, false, 0);
        // Ensure first binding is active root dynamic==0 so local store is hit.
        const std::uint32_t vec_ea = rd32(mem_nat.data(), this_ea + 0x08u);
        const std::uint32_t obj_idx = rd32(mem_nat.data(), vec_ea);
        const std::uint32_t table_ea = rd32(mem_nat.data(), this_ea + 0x60u);
        const std::uint32_t obj_ea = rd32(mem_nat.data(), table_ea + obj_idx * 4u);
        const std::uint32_t hier_ea = obj_ea + 0x0Cu;
        const std::uint32_t bindings_ea = rd32(mem_nat.data(), obj_ea + 0x08u);
        wr32(mem_nat.data(), bindings_ea + 0x10u, 1u);
        const std::uint32_t b_ea = rd32(mem_nat.data(), bindings_ea + 0x0Cu);
        wr32(mem_nat.data(), b_ea, 0u);
        wr32(mem_nat.data(), b_ea + 4u, 0x050000u);
        mem_nat[b_ea + 8u] = 1u;
        mem_nat[b_ea + 9u] = 0u;
        const std::uint32_t parent_arr = rd32(mem_nat.data(), hier_ea + 0x18u);
        wr32(mem_nat.data(), parent_arr, 0u);
        const std::uint32_t local_arr = rd32(mem_nat.data(), hier_ea + 0x0Cu);

        auto call_rb = [&](std::uint64_t r3, std::uint64_t r1) -> bool {
            const int before = g_orig_rb_calls;
            ppu_context ctx{};
            ctx.gpr[1] = r1;
            ctx.gpr[2] = kTocEa;
            ctx.gpr[3] = r3;
            motorstorm_scene_rigid_body_transforms_set(&ctx);
            return g_orig_rb_calls > before;
        };

        reset_guards();
        ppu_fm_slow = 1;
        if (!call_rb(this_ea, kStackTop)) fail("RB ppu_fm_slow fallback");

        reset_guards();
        ppu_fm_spin_det = 1;
        if (!call_rb(this_ea, kStackTop)) fail("RB ppu_fm_spin_det fallback");

        reset_guards();
        ppu_fm_kind[this_ea >> PPU_FM_PAGE_SHIFT] = 1;
        if (!call_rb(this_ea, kStackTop)) fail("RB ppu_fm_kind(this) fallback");

        reset_guards();
        ppu_fm_kind[0x050000u >> PPU_FM_PAGE_SHIFT] = 1;
        if (!call_rb(this_ea, kStackTop)) fail("RB ppu_fm_kind(rb) fallback");

        reset_guards();
        ppu_fm_kind[(local_arr & ~0xFu) >> PPU_FM_PAGE_SHIFT] = 1;
        if (!call_rb(this_ea, kStackTop)) fail("RB ppu_fm_kind(local) fallback");

        reset_guards();
        if (!call_rb(this_ea, kStackTop + 4u)) fail("RB unaligned stack fallback");

        reset_guards();
        ppu_vm_size = 0x60000000ull;
        if (!call_rb(0x46000000u, kStackTop)) fail("RB RSX alias window fallback");
        ppu_vm_size = kMemSize;

        reset_guards();
        g_spu_coh_armed = 1;
        g_coh_hit_line = (local_arr & ~0xFu) >> PPU_FM_COH_LINE_SHIFT;
        const bool coh_fb = call_rb(this_ea, kStackTop);
#if PPU_FM4
        if (coh_fb) fail("RB PPU_FM4=1 should not fall back on bitmap alone");
#else
        if (!coh_fb) fail("RB PPU_FM4=0 must fall back on SPU coherency store hit");
#endif
    }

    // 4. Fallback guards for GenerateCullList.
    {
        std::uint32_t this_ea = 0;
        std::uint32_t view_ea = 0;
        build_cull_scene(mem_nat.data(), rng, this_ea, view_ea, false);
        const std::uint32_t cull_arr = rd32(mem_nat.data(), this_ea + 0x34u);
        const std::uint32_t dst_mats = rd32(mem_nat.data(), this_ea + 0x70u);

        auto call_cull = [&](std::uint64_t r3, std::uint64_t r4, std::uint64_t r1) -> bool {
            const int before = g_orig_cull_calls;
            ppu_context ctx{};
            ctx.gpr[1] = r1;
            ctx.gpr[2] = kTocEa;
            ctx.gpr[3] = r3;
            ctx.gpr[4] = r4;
            motorstorm_scene_generate_cull_list(&ctx);
            return g_orig_cull_calls > before;
        };

        reset_guards();
        ppu_fm_slow = 1;
        if (!call_cull(this_ea, view_ea, kStackTop)) fail("Cull ppu_fm_slow fallback");

        reset_guards();
        ppu_fm_spin_det = 1;
        if (!call_cull(this_ea, view_ea, kStackTop)) fail("Cull ppu_fm_spin_det fallback");

        reset_guards();
        ppu_fm_kind[view_ea >> PPU_FM_PAGE_SHIFT] = 1;
        if (!call_cull(this_ea, view_ea, kStackTop)) fail("Cull ppu_fm_kind(view) fallback");

        reset_guards();
        ppu_fm_kind[cull_arr >> PPU_FM_PAGE_SHIFT] = 1;
        if (!call_cull(this_ea, view_ea, kStackTop)) fail("Cull ppu_fm_kind(cull) fallback");

        reset_guards();
        ppu_fm_kind[dst_mats >> PPU_FM_PAGE_SHIFT] = 1;
        if (!call_cull(this_ea, view_ea, kStackTop)) fail("Cull ppu_fm_kind(dst) fallback");

        reset_guards();
        if (!call_cull(this_ea, view_ea, kStackTop + 8u)) fail("Cull unaligned stack fallback");

        reset_guards();
        ppu_vm_size = 0x60000000ull;
        if (!call_cull(0x46000000u, view_ea, kStackTop)) fail("Cull RSX alias window fallback");
        ppu_vm_size = kMemSize;

        reset_guards();
        g_spu_coh_armed = 1;
        g_coh_hit_line = cull_arr >> PPU_FM_COH_LINE_SHIFT;
        const bool coh_fb = call_cull(this_ea, view_ea, kStackTop);
#if PPU_FM4
        if (coh_fb) fail("Cull PPU_FM4=1 should not fall back on bitmap alone");
#else
        if (!coh_fb) fail("Cull PPU_FM4=0 must fall back on SPU coherency store hit");
#endif

        // Aliasing overlap: point dst_mats at cull_arr -> must fall back cleanly!
        reset_guards();
        wr32(mem_nat.data(), this_ea + 0x70u, cull_arr);
        if (!call_cull(this_ea, view_ea, kStackTop)) fail("Cull dst/cull overlap fallback");
    }

    std::printf("OK native-mode PPU_FM4=%d\n", PPU_FM4);
    return 0;
}
