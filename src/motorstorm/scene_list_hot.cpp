// Native implementations of SceneObjectList::RigidBodyTransformsSet (0x006BFB38)
// and SceneObjectList::GenerateCullList (0x006BF098).
// Both inline hot-path RigidBodyBindings::BindingGet, Hierarchy::GetLocalToWorld,
// Hierarchy::SetLocalToWorld (root nodes), and hkTransform::isOk checks, and fall
// back atomically to the lifted functions when any touched guest range is non-plain.
#ifdef MOTORSTORM_SCENE_LIST_HOT_FIXTURE
#include "native_scene_list_hot_api.h"
#else
#include "ppu_recomp.h"
#endif

#include <atomic>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <stdexcept>

extern "C" PPU_THREAD_LOCAL void (*g_trampoline_fn)(void*);

void game_original_scene_rigid_body_transforms_set(ppu_context*);
void game_original_scene_generate_cull_list(ppu_context*);
void func_006BE480(ppu_context*); // hkRigidBody::setTransform TOC stub
void func_006BE4D0(ppu_context*); // f_tanf TOC stub
void func_00679C38(ppu_context*); // evo::math::Plane::Plane
void func_0085BCE8(ppu_context*); // evo::sceneresources::Hierarchy::GetLocalToWorld
void func_0085CB10(ppu_context*); // evo::sceneresources::Hierarchy::SetLocalToWorld

namespace {

struct State {
    bool enabled = false;
    std::atomic<unsigned long long> rb_native_calls{0};
    std::atomic<unsigned long long> rb_fallbacks{0};
    std::atomic<unsigned long long> cull_native_calls{0};
    std::atomic<unsigned long long> cull_fallbacks{0};

    State() {
        std::string value;
        bool present = false;
#if defined(_MSC_VER)
        char* raw = nullptr;
        std::size_t len = 0;
        if (_dupenv_s(&raw, &len, "MS_NATIVE_SCENE_LIST_HOT") == 0 && raw != nullptr) {
            value.assign(raw);
            present = true;
            std::free(raw);
        }
#else
        if (const char* raw = std::getenv("MS_NATIVE_SCENE_LIST_HOT")) {
            value.assign(raw);
            present = true;
        }
#endif
        if (present && value != "0" && value != "1") {
            throw std::invalid_argument("MS_NATIVE_SCENE_LIST_HOT must be 0 or 1");
        }
        enabled = present && value == "1";
        std::fprintf(stderr, "[native-scene-list-hot] enabled=%u\n",
                     static_cast<unsigned>(enabled));
    }
};

State& state() {
    static State value;
    return value;
}

inline void drain_trampoline(ppu_context* ctx) {
    while (g_trampoline_fn) {
        void (*next)(void*) = g_trampoline_fn;
        g_trampoline_fn = nullptr;
        next(ctx);
    }
}

inline std::uint32_t bswap32(std::uint32_t x) {
#if defined(_MSC_VER) && !defined(__clang__)
    return _byteswap_ulong(x);
#else
    return __builtin_bswap32(x);
#endif
}

inline std::uint64_t bswap64(std::uint64_t x) {
#if defined(_MSC_VER) && !defined(__clang__)
    return _byteswap_uint64(x);
#else
    return __builtin_bswap64(x);
#endif
}

inline std::uint32_t rd32_raw(const std::uint8_t* p) {
    std::uint32_t v;
    std::memcpy(&v, p, 4);
    return bswap32(v);
}

inline void wr32_raw(std::uint8_t* p, std::uint32_t v) {
    const std::uint32_t be = bswap32(v);
    std::memcpy(p, &be, 4);
}

inline void wr64_raw(std::uint8_t* p, std::uint64_t v) {
    const std::uint64_t be = bswap64(v);
    std::memcpy(p, &be, 8);
}

inline bool add32_no_wrap(std::uint32_t base, std::uint64_t offset, std::uint32_t& out) {
    const std::uint64_t sum = static_cast<std::uint64_t>(base) + offset;
    if (sum > 0xFFFFFFFFull) return false;
    out = static_cast<std::uint32_t>(sum);
    return true;
}

inline bool overlaps(std::uint32_t a, std::uint32_t alen, std::uint32_t b, std::uint32_t blen) {
    if (alen == 0 || blen == 0) return false;
    const std::uint64_t a_end = static_cast<std::uint64_t>(a) + alen;
    const std::uint64_t b_end = static_cast<std::uint64_t>(b) + blen;
    return static_cast<std::uint64_t>(a) < b_end && static_cast<std::uint64_t>(b) < a_end;
}

/* True when each access inside [ea, ea + n) is an inline access to vm_base + ea:
 * no diagnostic route, no SPU coherency store hit (before PPU_FM4), inside VM
 * bounds, outside the RSX alias window, and on pages without a route bit. */
bool plain(std::uint32_t ea, std::uint32_t n, bool store) {
    if (n == 0) return true;
    if (ppu_fm_slow || ppu_fm_spin_det) return false;
    const std::uint64_t end = static_cast<std::uint64_t>(ea) + static_cast<std::uint64_t>(n);
    if (end > 0x100000000ull) return false;
    if (ppu_vm_size && end > ppu_vm_size) return false;
    if (ea < 0x50000000u && end > 0x45000000u) return false;
#if !PPU_FM4
    if (store && g_spu_coh_armed) {
        const std::uint64_t last_line = (end - 1) >> PPU_FM_COH_LINE_SHIFT;
        for (std::uint64_t line = ea >> PPU_FM_COH_LINE_SHIFT; line <= last_line; ++line) {
            if (spu_coh_bitmap_test(static_cast<std::uint32_t>(line << PPU_FM_COH_LINE_SHIFT))) {
                return false;
            }
        }
    }
#else
    (void)store;
#endif
    const std::uint64_t last_page = (end - 1) >> PPU_FM_PAGE_SHIFT;
    for (std::uint64_t page = ea >> PPU_FM_PAGE_SHIFT; page <= last_page; ++page) {
        if (ppu_fm_kind[page]) return false;
    }
#if !PPU_FM4
    if (!store) {
        vm_cpu_read_sync(ea, n);
    }
#endif
    return true;
}

inline bool is_nan_or_inf_be(const std::uint8_t* p) {
    return (rd32_raw(p) & 0x7F800000u) == 0x7F800000u;
}

inline void write_identity_rotation(std::uint8_t* dst) {
    std::memset(dst, 0, 48);
    wr32_raw(dst + 0x00, 0x3F800000u);
    wr32_raw(dst + 0x14, 0x3F800000u);
    wr32_raw(dst + 0x28, 0x3F800000u);
}

inline double ppu_fp_quiet(double x) {
    std::uint64_t b;
    std::memcpy(&b, &x, 8);
    b |= 0x0008000000000000ull;
    std::memcpy(&x, &b, 8);
    return x;
}

inline double ppu_fp_default_qnan() {
    const std::uint64_t q = 0x7FF8000000000000ull;
    double d;
    std::memcpy(&d, &q, 8);
    return d;
}

inline float ppu_fdiv_single(double a, double b) {
    double r;
    if (a != a) {
        r = ppu_fp_quiet(a);
    } else if (b != b) {
        r = ppu_fp_quiet(b);
    } else {
        r = a / b;
        if (r != r) r = ppu_fp_default_qnan();
    }
    return static_cast<float>(r);
}

bool rb_preflight(std::uint32_t this_ea, std::uint32_t sp, std::uint32_t toc_ea,
                  std::uint32_t& out_begin, std::uint32_t& out_end,
                  std::uint32_t& out_const_ea) {
    if (!plain(sp - 0x20u, 0x250u, true) || !plain(sp - 0x20u, 0x250u, false)) return false;
    if (!plain(this_ea, 0x64u, false)) return false;

    std::uint32_t toc_slot = 0;
    if (!add32_no_wrap(toc_ea, 0x4A68u, toc_slot) || !plain(toc_slot, 4u, false)) return false;

    const std::uint32_t begin = rd32_raw(vm_base + this_ea + 0x08u);
    const std::uint32_t end = rd32_raw(vm_base + this_ea + 0x0Cu);
    out_begin = begin;
    out_end = end;
    if (begin == end) {
        out_const_ea = 0;
        return true;
    }
    if (begin > end || ((end - begin) % 0xCu) != 0) return false;
    const std::uint32_t list_bytes = end - begin;
    if (!plain(begin, list_bytes, false)) return false;

    const std::uint32_t const_ea = rd32_raw(vm_base + toc_slot) & ~0xFu;
    if (!plain(const_ea, 16u, false)) return false;
    out_const_ea = const_ea;

    const std::uint32_t table_ea = rd32_raw(vm_base + this_ea + 0x60u);
    for (std::uint32_t it = begin; it != end; it += 0xCu) {
        const std::uint32_t obj_idx = rd32_raw(vm_base + it);
        std::uint32_t obj_slot = 0;
        if (!add32_no_wrap(table_ea, static_cast<std::uint64_t>(obj_idx) << 2, obj_slot) ||
            !plain(obj_slot, 4u, false)) {
            return false;
        }
        const std::uint32_t obj_ea = rd32_raw(vm_base + obj_slot);
        if (!plain(obj_ea, 0x2Cu, false)) return false;

        const std::uint32_t bindings_ea = rd32_raw(vm_base + obj_ea + 0x08u);
        if (!plain(bindings_ea, 0x14u, false)) return false;
        const std::uint32_t count = rd32_raw(vm_base + bindings_ea + 0x10u);
        if (count == 0) continue;

        const std::uint64_t bind_bytes = static_cast<std::uint64_t>(count) * 12ull;
        if (bind_bytes > 0xFFFFFFFFull) return false;
        const std::uint32_t bindings_arr = rd32_raw(vm_base + bindings_ea + 0x0Cu);
        if (!plain(bindings_arr, static_cast<std::uint32_t>(bind_bytes), false)) return false;

        const std::uint32_t hier_ea = obj_ea + 0x0Cu;
        const std::uint32_t res_ptr = rd32_raw(vm_base + hier_ea + 0x04u);
        const std::uint32_t local_arr = rd32_raw(vm_base + hier_ea + 0x0Cu);
        const std::uint32_t world_arr = rd32_raw(vm_base + hier_ea + 0x10u);
        const std::uint32_t parent_arr = rd32_raw(vm_base + hier_ea + 0x18u);
        const std::uint8_t dirty = vm_base[hier_ea + 0x1Cu];

        for (std::uint32_t i = 0; i < count; ++i) {
            const std::uint32_t binding_ea = bindings_arr + i * 12u;
            const std::uint32_t rb_ea = rd32_raw(vm_base + binding_ea + 0x04u);
            if (rb_ea == 0 || vm_base[binding_ea + 0x08u] == 0) continue;

            const std::uint32_t node_idx = rd32_raw(vm_base + binding_ea);
            const std::uint8_t dynamic = vm_base[binding_ea + 0x09u];
            if (dynamic == 0) {
                std::uint32_t rb_mat = 0;
                if (!add32_no_wrap(rb_ea, 0xB0u, rb_mat)) return false;
                const std::uint32_t rb_mat_aligned = rb_mat & ~0xFu;
                if (!plain(rb_mat_aligned, 64u, false)) return false;

                std::uint32_t p_slot = 0;
                if (!add32_no_wrap(parent_arr, static_cast<std::uint64_t>(node_idx) << 2, p_slot) ||
                    !plain(p_slot, 4u, false)) {
                    return false;
                }
                if (rd32_raw(vm_base + p_slot) == node_idx) {
                    std::uint32_t local_ea = 0;
                    if (!add32_no_wrap(local_arr, static_cast<std::uint64_t>(node_idx) << 6, local_ea)) {
                        return false;
                    }
                    const std::uint32_t local_aligned = local_ea & ~0xFu;
                    if (!plain(local_aligned, 64u, true) ||
                        overlaps(local_aligned, 64u, sp - 0x20u, 0x250u)) {
                        return false;
                    }
                    std::uint32_t res_slot = 0;
                    if (!add32_no_wrap(res_ptr, 0x20u, res_slot) || !plain(res_slot, 4u, false)) {
                        return false;
                    }
                    if (!plain(hier_ea + 0x1Cu, 1u, true) ||
                        overlaps(hier_ea + 0x1Cu, 1u, sp - 0x20u, 0x250u)) {
                        return false;
                    }
                    if (rd32_raw(vm_base + res_slot) == 1u) {
                        std::uint32_t world_ea = 0;
                        if (!add32_no_wrap(world_arr, static_cast<std::uint64_t>(node_idx) << 6, world_ea)) {
                            return false;
                        }
                        const std::uint32_t world_aligned = world_ea & ~0xFu;
                        if (!plain(world_aligned, 64u, true) ||
                            overlaps(world_aligned, 64u, sp - 0x20u, 0x250u)) {
                            return false;
                        }
                    }
                }
            } else {
                if (dirty == 0) {
                    std::uint32_t world_ea = 0;
                    if (!add32_no_wrap(world_arr, static_cast<std::uint64_t>(node_idx) << 6, world_ea) ||
                        !plain(world_ea & ~0xFu, 64u, false)) {
                        return false;
                    }
                } else {
                    std::uint32_t p_slot = 0;
                    if (!add32_no_wrap(parent_arr, static_cast<std::uint64_t>(node_idx) << 2, p_slot) ||
                        !plain(p_slot, 4u, false)) {
                        return false;
                    }
                    if (rd32_raw(vm_base + p_slot) == node_idx) {
                        std::uint32_t local_ea = 0;
                        if (!add32_no_wrap(local_arr, static_cast<std::uint64_t>(node_idx) << 6, local_ea) ||
                            !plain(local_ea & ~0xFu, 64u, false)) {
                            return false;
                        }
                    }
                }
            }
        }
    }
    return true;
}

bool cull_preflight(std::uint32_t this_ea, std::uint32_t view_ea, std::uint32_t sp,
                    std::uint32_t toc_ea, std::uint32_t& out_begin, std::uint32_t& out_end,
                    std::uint32_t& out_neg_mask_ea) {
    if (!plain(sp - 0x20u, 0x100u, true) || !plain(sp - 0x20u, 0x100u, false)) return false;
    if (!plain(this_ea, 0x74u, true) || !plain(this_ea, 0x74u, false)) return false;
    if (!plain((this_ea + 0x40u) & ~0xFu, 16u, true)) return false;

    std::uint32_t angle_ea = 0;
    std::uint32_t view_dir_ea = 0;
    std::uint32_t view_pos_ea = 0;
    if (!add32_no_wrap(view_ea, 0x3F0u, angle_ea) || !plain(angle_ea, 4u, false)) return false;
    if (!add32_no_wrap(view_ea, 0xD0u, view_dir_ea) || !plain(view_dir_ea & ~0xFu, 16u, false)) return false;
    if (!add32_no_wrap(view_ea, 0xE0u, view_pos_ea) || !plain(view_pos_ea & ~0xFu, 16u, false)) return false;

    std::uint32_t toc_slot = 0;
    if (!add32_no_wrap(toc_ea, 0x4A50u, toc_slot) || !plain(toc_slot, 8u, false)) return false;
    const std::uint32_t neg_mask_ea = rd32_raw(vm_base + toc_slot) & ~0xFu;
    if (!plain(neg_mask_ea, 16u, false)) return false;
    out_neg_mask_ea = neg_mask_ea;

    const std::uint32_t begin = rd32_raw(vm_base + this_ea + 0x08u);
    const std::uint32_t end = rd32_raw(vm_base + this_ea + 0x0Cu);
    out_begin = begin;
    out_end = end;
    if (begin == end) return true;
    if (begin > end || ((end - begin) % 0xCu) != 0) return false;

    const std::uint32_t list_bytes = end - begin;
    if (!plain(begin, list_bytes, false)) return false;

    const std::uint32_t table_ea = rd32_raw(vm_base + this_ea + 0x60u);
    const std::uint32_t cull_arr = rd32_raw(vm_base + this_ea + 0x34u);
    const std::uint32_t dst_mats = rd32_raw(vm_base + this_ea + 0x70u);

    for (std::uint32_t it = begin; it != end; it += 0xCu) {
        const std::uint32_t obj_idx = rd32_raw(vm_base + it);
        const std::uint32_t idx_begin = rd32_raw(vm_base + it + 0x04u);
        const std::uint32_t idx_end = rd32_raw(vm_base + it + 0x08u);

        std::uint32_t obj_slot = 0;
        if (!add32_no_wrap(table_ea, static_cast<std::uint64_t>(obj_idx) << 2, obj_slot) ||
            !plain(obj_slot, 4u, false)) {
            return false;
        }
        const std::uint32_t obj_ea = rd32_raw(vm_base + obj_slot);
        if (idx_end <= idx_begin) continue;

        if (static_cast<std::uint64_t>(idx_end) * 64ull > 0xFFFFFFFFull) return false;
        const std::uint32_t n_items = idx_end - idx_begin;
        if (!plain(obj_ea, 0x38u, false)) return false;

        const std::uint32_t flags_arr = rd32_raw(vm_base + obj_ea + 0x34u);
        const std::uint32_t flags_bytes = n_items * 4u;
        if (!plain(flags_arr, flags_bytes, false)) return false;

        std::uint32_t cull_slice = 0;
        const std::uint32_t cull_bytes = n_items * 20u;
        if (!add32_no_wrap(cull_arr, static_cast<std::uint64_t>(idx_begin) * 20ull, cull_slice) ||
            !plain(cull_slice, cull_bytes, true) || !plain(cull_slice, cull_bytes, false)) {
            return false;
        }
        if (overlaps(cull_slice, cull_bytes, this_ea, 0x74u) ||
            overlaps(cull_slice, cull_bytes, begin, list_bytes) ||
            overlaps(cull_slice, cull_bytes, obj_ea, 0x38u) ||
            overlaps(cull_slice, cull_bytes, flags_arr, flags_bytes) ||
            overlaps(cull_slice, cull_bytes, sp - 0x20u, 0x100u)) {
            return false;
        }

        bool any_active = false;
        for (std::uint32_t k = 0; k < n_items; ++k) {
            if (rd32_raw(vm_base + flags_arr + static_cast<std::size_t>(k) * 4u) == 0u) {
                any_active = true;
                break;
            }
        }
        if (!any_active) continue;

        const std::uint32_t model_ptr = rd32_raw(vm_base + obj_ea);
        std::uint32_t model_slot = 0;
        if (!add32_no_wrap(model_ptr, 0x24u, model_slot) || !plain(model_slot, 4u, false)) {
            return false;
        }
        const std::uint32_t mesh_arr = rd32_raw(vm_base + model_slot);
        const std::uint32_t mesh_bytes = n_items * 32u;
        if (!plain(mesh_arr, mesh_bytes, false)) return false;

        std::uint32_t dst_slice = 0;
        const std::uint32_t dst_bytes = n_items * 64u;
        if (!add32_no_wrap(dst_mats, static_cast<std::uint64_t>(idx_begin) * 64ull, dst_slice)) {
            return false;
        }
        const std::uint32_t dst_aligned = dst_slice & ~0xFu;
        if (!plain(dst_aligned, dst_bytes, true)) return false;
        if (overlaps(dst_aligned, dst_bytes, this_ea, 0x74u) ||
            overlaps(dst_aligned, dst_bytes, begin, list_bytes) ||
            overlaps(dst_aligned, dst_bytes, obj_ea, 0x38u) ||
            overlaps(dst_aligned, dst_bytes, flags_arr, flags_bytes) ||
            overlaps(dst_aligned, dst_bytes, mesh_arr, mesh_bytes) ||
            overlaps(dst_aligned, dst_bytes, cull_slice, cull_bytes) ||
            overlaps(dst_aligned, dst_bytes, sp - 0x20u, 0x100u)) {
            return false;
        }

        const std::uint32_t hier_ea = obj_ea + 0x0Cu;
        const std::uint8_t dirty = vm_base[hier_ea + 0x1Cu];
        const std::uint32_t node_count = rd32_raw(vm_base + hier_ea + 0x08u);
        const std::uint32_t local_arr = rd32_raw(vm_base + hier_ea + 0x0Cu);
        const std::uint32_t world_arr = rd32_raw(vm_base + hier_ea + 0x10u);
        const std::uint32_t parent_arr = rd32_raw(vm_base + hier_ea + 0x18u);

        if (dirty == 0u) {
            const std::uint64_t world_bytes = static_cast<std::uint64_t>(node_count) * 64ull;
            const std::uint32_t world_aligned = world_arr & ~0xFu;
            const bool bulk_ok = node_count > 0u && world_bytes <= 0xFFFFFFFFull &&
                plain(world_aligned, static_cast<std::uint32_t>(world_bytes), false) &&
                !overlaps(dst_aligned, dst_bytes, world_aligned, static_cast<std::uint32_t>(world_bytes));
            if (!bulk_ok) {
                for (std::uint32_t k = 0; k < n_items; ++k) {
                    if (rd32_raw(vm_base + flags_arr + static_cast<std::size_t>(k) * 4u) != 0u) {
                        continue;
                    }
                    const std::uint32_t node_idx =
                        rd32_raw(vm_base + mesh_arr + static_cast<std::size_t>(k) * 32u);
                    std::uint32_t src_ea = 0;
                    if (!add32_no_wrap(world_arr, static_cast<std::uint64_t>(node_idx) << 6, src_ea)) {
                        return false;
                    }
                    const std::uint32_t src_aligned = src_ea & ~0xFu;
                    if (!plain(src_aligned, 64u, false) ||
                        overlaps(dst_aligned, dst_bytes, src_aligned, 64u)) {
                        return false;
                    }
                }
            }
        } else {
            for (std::uint32_t k = 0; k < n_items; ++k) {
                if (rd32_raw(vm_base + flags_arr + static_cast<std::size_t>(k) * 4u) != 0u) {
                    continue;
                }
                const std::uint32_t node_idx =
                    rd32_raw(vm_base + mesh_arr + static_cast<std::size_t>(k) * 32u);
                std::uint32_t p_slot = 0;
                if (!add32_no_wrap(parent_arr, static_cast<std::uint64_t>(node_idx) << 2, p_slot) ||
                    !plain(p_slot, 4u, false)) {
                    return false;
                }
                if (rd32_raw(vm_base + p_slot) == node_idx) {
                    std::uint32_t src_ea = 0;
                    if (!add32_no_wrap(local_arr, static_cast<std::uint64_t>(node_idx) << 6, src_ea)) {
                        return false;
                    }
                    const std::uint32_t src_aligned = src_ea & ~0xFu;
                    if (!plain(src_aligned, 64u, false) ||
                        overlaps(dst_aligned, dst_bytes, src_aligned, 64u)) {
                        return false;
                    }
                }
            }
        }
    }
    return true;
}

} // namespace

void motorstorm_scene_rigid_body_transforms_set(ppu_context* ctx) {
    State& current = state();
    if (!current.enabled ||
        ctx->gpr[3] > 0xFFFFFFFFull ||
        ctx->gpr[2] > 0xFFFFFFFFull ||
        ctx->gpr[1] < 0x250ull ||
        ctx->gpr[1] > 0xFFFFFFFFull ||
        (ctx->gpr[1] & 0xFu) != 0) {
        current.rb_fallbacks.fetch_add(1, std::memory_order_relaxed);
        game_original_scene_rigid_body_transforms_set(ctx);
        return;
    }

    const std::uint32_t this_ea = static_cast<std::uint32_t>(ctx->gpr[3]);
    const std::uint64_t orig_sp = ctx->gpr[1];
    const std::uint64_t orig_toc = ctx->gpr[2];
    const std::uint64_t orig_lr = ctx->lr;
    const std::uint32_t sp = static_cast<std::uint32_t>(orig_sp - 0x230ull);

    std::uint32_t begin = 0;
    std::uint32_t end = 0;
    std::uint32_t const_ea = 0;
    if (!rb_preflight(this_ea, sp, static_cast<std::uint32_t>(orig_toc), begin, end, const_ea)) {
        current.rb_fallbacks.fetch_add(1, std::memory_order_relaxed);
        game_original_scene_rigid_body_transforms_set(ctx);
        return;
    }

    current.rb_native_calls.fetch_add(1, std::memory_order_relaxed);
    if (begin == end) return;

    std::uint8_t one_be[4];
    std::memcpy(one_be, vm_base + const_ea, 4);
    wr64_raw(vm_base + sp, orig_sp);

    const std::uint32_t list_vec_ea = this_ea + 0x04u;
    std::uint32_t it = begin;
    while (it != end) {
        const std::uint32_t obj_idx = rd32_raw(vm_base + it);
        const std::uint32_t table_ea = rd32_raw(vm_base + this_ea + 0x60u);
        const std::uint32_t obj_ea = rd32_raw(vm_base + table_ea + (obj_idx << 2));
        const std::uint32_t hier_ea = obj_ea + 0x0Cu;
        const std::uint32_t bindings_ea = rd32_raw(vm_base + obj_ea + 0x08u);
        const std::uint32_t count = rd32_raw(vm_base + bindings_ea + 0x10u);

        if (count == 0u) {
            it += 0xCu;
            continue;
        }

        for (std::uint32_t i = 0; i < count; ++i) {
            const std::uint32_t bindings_arr = rd32_raw(vm_base + bindings_ea + 0x0Cu);
            const std::uint32_t binding_ea = bindings_arr + i * 12u;
            const std::uint32_t rb_ea = rd32_raw(vm_base + binding_ea + 0x04u);
            if (rb_ea == 0u) continue;
            if (vm_base[binding_ea + 0x08u] == 0u) continue;

            const std::uint32_t node_idx = rd32_raw(vm_base + binding_ea);
            const std::uint8_t dynamic = vm_base[binding_ea + 0x09u];

            if (dynamic == 0u) {
                // Physics -> Hierarchy (Hierarchy::SetLocalToWorld).
                std::uint8_t mat[64];
                const std::uint32_t src_aligned = (rb_ea + 0xB0u) & ~0xFu;
                std::memcpy(mat, vm_base + src_aligned, 64);
                std::memcpy(mat + 60, one_be, 4);

                const std::uint32_t parent_arr = rd32_raw(vm_base + hier_ea + 0x18u);
                const std::uint32_t parent_idx = rd32_raw(vm_base + parent_arr + (node_idx << 2));
                if (parent_idx == node_idx) {
                    const std::uint32_t local_arr = rd32_raw(vm_base + hier_ea + 0x0Cu);
                    const std::uint32_t dst_local = (local_arr + (node_idx << 6)) & ~0xFu;
                    std::memcpy(vm_base + dst_local, mat, 64);

                    const std::uint32_t res_ptr = rd32_raw(vm_base + hier_ea + 0x04u);
                    const std::uint32_t num_nodes = rd32_raw(vm_base + res_ptr + 0x20u);
                    if (num_nodes == 1u) {
                        vm_base[hier_ea + 0x1Cu] = 0u;
                        const std::uint32_t world_arr = rd32_raw(vm_base + hier_ea + 0x10u);
                        const std::uint32_t dst_world = (world_arr + (node_idx << 6)) & ~0xFu;
                        std::memcpy(vm_base + dst_world, mat, 64);
                    } else {
                        vm_base[hier_ea + 0x1Cu] = 1u;
                    }
                } else {
                    std::memcpy(vm_base + sp + 0xF0u, mat, 64);
                    ctx->gpr[1] = sp;
                    ctx->gpr[2] = orig_toc;
                    ctx->gpr[3] = hier_ea;
                    ctx->gpr[4] = node_idx;
                    ctx->gpr[5] = sp + 0xF0u;
                    ctx->lr = 0x006BFF0Cu;
                    func_0085CB10(ctx);
                    drain_trampoline(ctx);
                    ctx->gpr[2] = orig_toc;
                }
            } else {
                // Hierarchy -> Physics (Hierarchy::GetLocalToWorld -> finite check -> hkRigidBody::setTransform).
                std::uint8_t mat[64];
                const std::uint8_t dirty = vm_base[hier_ea + 0x1Cu];
                bool loaded = false;
                if (dirty == 0u) {
                    const std::uint32_t world_arr = rd32_raw(vm_base + hier_ea + 0x10u);
                    std::uint32_t src_ea = 0;
                    if (add32_no_wrap(world_arr, static_cast<std::uint64_t>(node_idx) << 6, src_ea) &&
                        plain(src_ea & ~0xFu, 64u, false)) {
                        std::memcpy(mat, vm_base + (src_ea & ~0xFu), 64);
                        loaded = true;
                    }
                } else {
                    const std::uint32_t parent_arr = rd32_raw(vm_base + hier_ea + 0x18u);
                    std::uint32_t p_slot = 0;
                    if (add32_no_wrap(parent_arr, static_cast<std::uint64_t>(node_idx) << 2, p_slot) &&
                        plain(p_slot, 4u, false) &&
                        rd32_raw(vm_base + p_slot) == node_idx) {
                        const std::uint32_t local_arr = rd32_raw(vm_base + hier_ea + 0x0Cu);
                        std::uint32_t src_ea = 0;
                        if (add32_no_wrap(local_arr, static_cast<std::uint64_t>(node_idx) << 6, src_ea) &&
                            plain(src_ea & ~0xFu, 64u, false)) {
                            std::memcpy(mat, vm_base + (src_ea & ~0xFu), 64);
                            loaded = true;
                        }
                    }
                }
                if (!loaded) {
                    ctx->gpr[1] = sp;
                    ctx->gpr[2] = orig_toc;
                    ctx->gpr[3] = hier_ea;
                    ctx->gpr[4] = sp + 0xF0u;
                    ctx->gpr[5] = node_idx;
                    ctx->lr = 0x006BFC8Cu;
                    func_0085BCE8(ctx);
                    drain_trampoline(ctx);
                    ctx->gpr[2] = orig_toc;
                    std::memcpy(mat, vm_base + sp + 0xF0u, 64);
                }

                std::uint8_t* const hk_dst = vm_base + sp + 0xB0u;
                const bool trans_bad = is_nan_or_inf_be(mat + 48) ||
                                       is_nan_or_inf_be(mat + 52) ||
                                       is_nan_or_inf_be(mat + 56);
                if (trans_bad) {
                    write_identity_rotation(hk_dst);
                    std::memset(hk_dst + 48, 0, 16);
                } else {
                    bool all_finite = true;
                    for (std::size_t off = 0; off < 64; off += 4) {
                        if (is_nan_or_inf_be(mat + off)) {
                            all_finite = false;
                            break;
                        }
                    }
                    if (!all_finite) {
                        write_identity_rotation(hk_dst);
                        std::memcpy(hk_dst + 48, mat + 48, 16);
                    } else {
                        std::memcpy(hk_dst, mat, 64);
                    }
                }

                ctx->gpr[1] = sp;
                ctx->gpr[2] = orig_toc;
                ctx->gpr[3] = rb_ea;
                ctx->gpr[4] = sp + 0xB0u;
                ctx->lr = 0x006BFE5Cu;
                func_006BE480(ctx);
                drain_trampoline(ctx);
                ctx->gpr[2] = orig_toc;
            }
        }

        end = rd32_raw(vm_base + list_vec_ea + 0x08u);
        it += 0xCu;
    }

    ctx->gpr[1] = orig_sp;
    ctx->gpr[2] = orig_toc;
    ctx->lr = orig_lr;
}

void motorstorm_scene_generate_cull_list(ppu_context* ctx) {
    State& current = state();
    if (!current.enabled ||
        ctx->gpr[3] > 0xFFFFFFFFull ||
        ctx->gpr[4] > 0xFFFFFFFFull ||
        ctx->gpr[2] > 0xFFFFFFFFull ||
        ctx->gpr[1] < 0x100ull ||
        ctx->gpr[1] > 0xFFFFFFFFull ||
        (ctx->gpr[1] & 0xFu) != 0) {
        current.cull_fallbacks.fetch_add(1, std::memory_order_relaxed);
        game_original_scene_generate_cull_list(ctx);
        return;
    }

    const std::uint32_t this_ea = static_cast<std::uint32_t>(ctx->gpr[3]);
    const std::uint32_t view_ea = static_cast<std::uint32_t>(ctx->gpr[4]);
    const std::uint64_t orig_sp = ctx->gpr[1];
    const std::uint64_t orig_toc = ctx->gpr[2];
    const std::uint64_t orig_lr = ctx->lr;
    const std::uint32_t sp = static_cast<std::uint32_t>(orig_sp - 0xE0ull);

    std::uint32_t begin = 0;
    std::uint32_t end = 0;
    std::uint32_t neg_mask_ea = 0;
    if (!cull_preflight(this_ea, view_ea, sp, static_cast<std::uint32_t>(orig_toc),
                        begin, end, neg_mask_ea)) {
        current.cull_fallbacks.fetch_add(1, std::memory_order_relaxed);
        game_original_scene_generate_cull_list(ctx);
        return;
    }

    current.cull_native_calls.fetch_add(1, std::memory_order_relaxed);
    wr64_raw(vm_base + sp, orig_sp);

    // Prologue: tanf(view->ViewSpaceConeGet()->GetAngle()), inverse scale at this+0x3C,
    // and near-view Plane at this+0x40.
    const std::uint32_t angle_bits = rd32_raw(vm_base + view_ea + 0x3F0u);
    float angle_f = 0.0f;
    std::memcpy(&angle_f, &angle_bits, 4);
    ctx->gpr[1] = sp;
    ctx->gpr[2] = orig_toc;
    ctx->gpr[3] = view_ea + 0x3C0u;
    ctx->fpr[1] = static_cast<double>(angle_f);
    ctx->lr = 0x006BF0F0u;
    func_006BE4D0(ctx);
    drain_trampoline(ctx);
    ctx->gpr[2] = orig_toc;

    const std::uint32_t num_bits = rd32_raw(vm_base + static_cast<std::uint32_t>(orig_toc) + 0x4A54u);
    float num_f = 0.0f;
    std::memcpy(&num_f, &num_bits, 4);
    const float inv_tan = ppu_fdiv_single(static_cast<double>(num_f), ctx->fpr[1]);
    std::uint32_t inv_tan_bits = 0;
    std::memcpy(&inv_tan_bits, &inv_tan, 4);
    wr32_raw(vm_base + this_ea + 0x3Cu, inv_tan_bits);

    const std::uint8_t* const view_dir = vm_base + ((view_ea + 0xD0u) & ~0xFu);
    const std::uint8_t* const neg_mask = vm_base + neg_mask_ea;
    std::uint8_t* const neg_dir_dst = vm_base + sp + 0x70u;
    for (std::size_t b = 0; b < 16; ++b) {
        neg_dir_dst[b] = static_cast<std::uint8_t>(view_dir[b] ^ neg_mask[b]);
    }

    ctx->gpr[1] = sp;
    ctx->gpr[2] = orig_toc;
    ctx->gpr[3] = sp + 0x80u;
    ctx->gpr[4] = view_ea + 0xE0u;
    ctx->gpr[5] = sp + 0x70u;
    ctx->lr = 0x006BF134u;
    func_00679C38(ctx);
    drain_trampoline(ctx);
    ctx->gpr[2] = orig_toc;

    std::memcpy(vm_base + ((this_ea + 0x40u) & ~0xFu), vm_base + sp + 0x80u, 16);

    if (begin == end) {
        ctx->gpr[1] = orig_sp;
        ctx->gpr[2] = orig_toc;
        ctx->lr = orig_lr;
        return;
    }

    const std::uint32_t table_ea = rd32_raw(vm_base + this_ea + 0x60u);
    const std::uint32_t cull_arr = rd32_raw(vm_base + this_ea + 0x34u);
    const std::uint32_t dst_mats = rd32_raw(vm_base + this_ea + 0x70u);

    for (std::uint32_t it = begin; it != end; it += 0xCu) {
        const std::uint32_t obj_idx = rd32_raw(vm_base + it);
        const std::uint32_t idx_begin = rd32_raw(vm_base + it + 0x04u);
        const std::uint32_t idx_end = rd32_raw(vm_base + it + 0x08u);
        if (idx_end <= idx_begin) continue;

        const std::uint32_t obj_ea = rd32_raw(vm_base + table_ea + (obj_idx << 2));
        const std::uint32_t hier_ea = obj_ea + 0x0Cu;
        const std::uint32_t flags_arr = rd32_raw(vm_base + obj_ea + 0x34u);
        const std::uint32_t n_items = idx_end - idx_begin;

        const std::uint8_t* const flags_p = vm_base + flags_arr;
        std::uint8_t* const cull_p =
            vm_base + cull_arr + static_cast<std::size_t>(idx_begin) * 20u + 0x0Cu;

        const std::uint32_t model_ptr = rd32_raw(vm_base + obj_ea);
        const std::uint8_t* mesh_p = nullptr;
        std::uint32_t model_slot = 0;
        if (add32_no_wrap(model_ptr, 0x24u, model_slot) && plain(model_slot, 4u, false)) {
            const std::uint32_t mesh_arr = rd32_raw(vm_base + model_slot);
            if (plain(mesh_arr, n_items * 32u, false)) {
                mesh_p = vm_base + mesh_arr;
            }
        }

        const std::uint8_t dirty = vm_base[hier_ea + 0x1Cu];
        const std::uint32_t node_count = rd32_raw(vm_base + hier_ea + 0x08u);
        const std::uint32_t local_arr = rd32_raw(vm_base + hier_ea + 0x0Cu);
        const std::uint32_t world_arr = rd32_raw(vm_base + hier_ea + 0x10u);
        const std::uint32_t parent_arr = rd32_raw(vm_base + hier_ea + 0x18u);

        for (std::uint32_t k = 0; k < n_items; ++k) {
            const std::uint32_t flag = rd32_raw(flags_p + static_cast<std::size_t>(k) * 4u);
            std::uint8_t* const cword = cull_p + static_cast<std::size_t>(k) * 20u;
            if (flag != 0u) {
                cword[3] = static_cast<std::uint8_t>(cword[3] & ~1u);
                continue;
            }
            cword[3] = static_cast<std::uint8_t>(cword[3] | 1u);

            const std::uint32_t node_idx = rd32_raw(mesh_p + static_cast<std::size_t>(k) * 32u);
            const std::uint32_t dst_ea = dst_mats + (idx_begin + k) * 64u;
            const std::uint32_t dst_aligned = dst_ea & ~0xFu;

            if (dirty == 0u) {
                std::uint32_t src_ea = 0;
                if (add32_no_wrap(world_arr, static_cast<std::uint64_t>(node_idx) << 6, src_ea) &&
                    (node_idx < node_count || plain(src_ea & ~0xFu, 64u, false))) {
                    std::memcpy(vm_base + dst_aligned, vm_base + (src_ea & ~0xFu), 64);
                    continue;
                }
            } else {
                std::uint32_t p_slot = 0;
                if (add32_no_wrap(parent_arr, static_cast<std::uint64_t>(node_idx) << 2, p_slot) &&
                    plain(p_slot, 4u, false) &&
                    rd32_raw(vm_base + p_slot) == node_idx) {
                    std::uint32_t src_ea = 0;
                    if (add32_no_wrap(local_arr, static_cast<std::uint64_t>(node_idx) << 6, src_ea) &&
                        plain(src_ea & ~0xFu, 64u, false)) {
                        std::memcpy(vm_base + dst_aligned, vm_base + (src_ea & ~0xFu), 64);
                        continue;
                    }
                }
            }

            ctx->gpr[1] = sp;
            ctx->gpr[2] = orig_toc;
            ctx->gpr[3] = hier_ea;
            ctx->gpr[4] = dst_ea;
            ctx->gpr[5] = node_idx;
            ctx->lr = 0x006BF244u;
            func_0085BCE8(ctx);
            drain_trampoline(ctx);
            ctx->gpr[2] = orig_toc;
        }
    }

    ctx->gpr[1] = orig_sp;
    ctx->gpr[2] = orig_toc;
    ctx->lr = orig_lr;
}
