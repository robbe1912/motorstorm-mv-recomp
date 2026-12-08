#include "visibility_batch_fast.h"
#include <math.h>
#include <stdlib.h>
#include <string.h>

#if defined(__SSE2__) || defined(_M_X64)
#define VIS_APPROX_SSE2 1
#include <emmintrin.h>
#ifdef __FMA__
#include <immintrin.h>
#endif
#else
#define VIS_APPROX_SSE2 0
#endif

#if defined(_MSC_VER) && !defined(__clang__)
#define VIS_BSWAP32 _byteswap_ulong
#else
#define VIS_BSWAP32 __builtin_bswap32
#endif

// Opt-in non-bit-identical host IEEE-754 float classifier for the debug-US
// visibility batch. Hoists batch-invariant state once and tests transformed
// box corners in SoA SSE2 vectors.

enum {
    pvs_flush_index = 0x167c0, pvs_output_tag = 0x167d0, pvs_output_destination = 0x16854,
    pvs_primary_count = 0x16870, pvs_stats_pointer = 0x16880,
    pvs_secondary_pointer = 0x16890, pvs_auxiliary_pointer = 0x168a0,
    pvs_primary_pointer = 0x168b0, pvs_lod_mode = 0x168c0,
    pvs_screen_weight = 0x16900, pvs_size_enabled = 0x16910,
    pvs_frustum_enabled = 0x16920, pvs_occlusion_enabled = 0x16930,
    pvs_lod_plane = 0x16940, pvs_projection_scale = 0x16950,
    pvs_frustum_origin = 0x16960, pvs_frustum_axis = 0x16970,
    pvs_frustum_cone = 0x16980, pvs_frustum_cap_scale = 0x16990,
    pvs_frustum_planes = 0x169a0, pvs_depth_plane = 0x169f0,
    pvs_secondary_limit = 0x16a00, pvs_size_limit = 0x16a10,
    pvs_depth_enabled = 0x16a20,
    pvs_projection_matrix = 0x16a70, pvs_view_matrix = 0x16ab0,
    pvs_proj_axis_b = 0x16490, pvs_proj_axis_a = 0x164a0,
    pvs_size_kind_table = 0x16500, pvs_lod2_kind_table = 0x165c0,
    pvs_lod1_kind_table = 0x165f0,
    pvs_records = 0x16b30, pvs_boxes = 0x16b40,
    pvs_spheres = 0x16b50, pvs_matrices = 0x16b60,
    pvs_special_count = 0x16bb0, pvs_special_list = 0x16bc0,
    pvs_secondary_count = 0x17bc0, pvs_auxiliary_count = 0x17bd0,
    pvs_secondary_depth = 0x17be0, pvs_auxiliary_depth = 0x19be0,
    pvs_occluders = 0x1bbe0, pvs_occluder_count = 0x266e0,
    pvs_occluder_indices = 0x266f0, pvs_object_base = 0x27000
};

typedef struct { float x, y, z, w; } VisVec4;
typedef struct { VisVec4 c[4]; } VisMat4;
typedef struct { unsigned address, size; } VisRange;

typedef struct {
    const VisMat4* matrix;
    const uint8_t* ls;
    unsigned address;
    int ready;
#if VIS_APPROX_SSE2
    __m128 cx0, cx1, cy0, cy1, cz0, cz1;
#else
    float cx[8], cy[8], cz[8];
#endif
} VisBoxFast;

static inline uint32_t ls_word(const uint8_t* ls, unsigned address) {
    uint32_t big;
    memcpy(&big, ls + address, sizeof(big));
    return VIS_BSWAP32(big);
}

static inline void store_ls_word(uint8_t* ls, unsigned address, uint32_t word) {
    const uint32_t big = VIS_BSWAP32(word);
    memcpy(ls + address, &big, sizeof(big));
}

static inline float ls_f32(const uint8_t* ls, unsigned address) {
    const uint32_t bits = ls_word(ls, address);
    float value;
    memcpy(&value, &bits, sizeof(value));
    return value;
}

static inline uint32_t f32_bits(float value) {
    uint32_t bits;
    memcpy(&bits, &value, sizeof(bits));
    return bits;
}

static inline VisVec4 ls_vec4(const uint8_t* ls, unsigned offset) {
    VisVec4 v;
    v.x = ls_f32(ls, offset);
    v.y = ls_f32(ls, offset + 4);
    v.z = ls_f32(ls, offset + 8);
    v.w = ls_f32(ls, offset + 12);
    return v;
}

static inline VisMat4 ls_mat4(const uint8_t* ls, unsigned offset) {
    VisMat4 m;
    m.c[0] = ls_vec4(ls, offset);
    m.c[1] = ls_vec4(ls, offset + 16);
    m.c[2] = ls_vec4(ls, offset + 32);
    m.c[3] = ls_vec4(ls, offset + 48);
    return m;
}

static inline float vis_plane_dist(VisVec4 p, float x, float y, float z) {
    return p.x * x + p.y * y + p.z * z + p.w;
}

static inline VisVec4 vis_transform_point(const VisMat4* m, float x, float y, float z) {
    VisVec4 r;
    r.x = m->c[0].x * x + m->c[1].x * y + m->c[2].x * z + m->c[3].x;
    r.y = m->c[0].y * x + m->c[1].y * y + m->c[2].y * z + m->c[3].y;
    r.z = m->c[0].z * x + m->c[1].z * y + m->c[2].z * z + m->c[3].z;
    r.w = m->c[0].w * x + m->c[1].w * y + m->c[2].w * z + m->c[3].w;
    return r;
}

#if VIS_APPROX_SSE2
static inline __m128 vis_madd_ps(__m128 a, __m128 b, __m128 c) {
#ifdef __FMA__
    return _mm_fmadd_ps(a, b, c);
#else
    return _mm_add_ps(_mm_mul_ps(a, b), c);
#endif
}
#endif

static void vis_make_corners_fast(VisBoxFast* box) {
    if (box->ready) return;
    const VisMat4 local = ls_mat4(box->ls, box->address);
    const VisMat4* m = box->matrix;
    const VisVec4 center = vis_transform_point(m, local.c[0].x, local.c[0].y, local.c[0].z);
    float ex[3], ey[3], ez[3];
    for (unsigned i = 0; i < 3; ++i) {
        const VisVec4 a = local.c[i + 1];
        const float ax = a.x * a.w;
        const float ay = a.y * a.w;
        const float az = a.z * a.w;
        float dx = m->c[0].x * ax + m->c[1].x * ay + m->c[2].x * az;
        float dy = m->c[0].y * ax + m->c[1].y * ay + m->c[2].y * az;
        float dz = m->c[0].z * ax + m->c[1].z * ay + m->c[2].z * az;
        // Preserve zero-length direction behavior from the original normalize-and-rescale.
        if (dx * dx + dy * dy + dz * dz == 0.0f) {
            dx = 0.0f;
            dy = 0.0f;
            dz = 0.0f;
        }
        ex[i] = dx;
        ey[i] = dy;
        ez[i] = dz;
    }
#if VIS_APPROX_SSE2
    const __m128 sign0 = _mm_setr_ps(0.0f, -0.0f, 0.0f, -0.0f);
    const __m128 sign1 = _mm_setr_ps(0.0f, 0.0f, -0.0f, -0.0f);
    {
        const __m128 xy = _mm_add_ps(_mm_add_ps(_mm_set1_ps(center.x), _mm_xor_ps(_mm_set1_ps(ex[0]), sign0)),
                                     _mm_xor_ps(_mm_set1_ps(ex[1]), sign1));
        const __m128 e2 = _mm_set1_ps(ex[2]);
        box->cx0 = _mm_add_ps(xy, e2);
        box->cx1 = _mm_sub_ps(xy, e2);
    }
    {
        const __m128 xy = _mm_add_ps(_mm_add_ps(_mm_set1_ps(center.y), _mm_xor_ps(_mm_set1_ps(ey[0]), sign0)),
                                     _mm_xor_ps(_mm_set1_ps(ey[1]), sign1));
        const __m128 e2 = _mm_set1_ps(ey[2]);
        box->cy0 = _mm_add_ps(xy, e2);
        box->cy1 = _mm_sub_ps(xy, e2);
    }
    {
        const __m128 xy = _mm_add_ps(_mm_add_ps(_mm_set1_ps(center.z), _mm_xor_ps(_mm_set1_ps(ez[0]), sign0)),
                                     _mm_xor_ps(_mm_set1_ps(ez[1]), sign1));
        const __m128 e2 = _mm_set1_ps(ez[2]);
        box->cz0 = _mm_add_ps(xy, e2);
        box->cz1 = _mm_sub_ps(xy, e2);
    }
#else
    static const float s0[8] = { 1, -1,  1, -1,  1, -1,  1, -1 };
    static const float s1[8] = { 1,  1, -1, -1,  1,  1, -1, -1 };
    static const float s2[8] = { 1,  1,  1,  1, -1, -1, -1, -1 };
    for (unsigned j = 0; j < 8; ++j) {
        box->cx[j] = center.x + s0[j] * ex[0] + s1[j] * ex[1] + s2[j] * ex[2];
        box->cy[j] = center.y + s0[j] * ey[0] + s1[j] * ey[1] + s2[j] * ey[2];
        box->cz[j] = center.z + s0[j] * ez[0] + s1[j] * ez[1] + s2[j] * ez[2];
    }
#endif
    box->ready = 1;
}

static inline int vis_box_all_positive(const VisBoxFast* box, VisVec4 p) {
#if VIS_APPROX_SSE2
    const __m128 px = _mm_set1_ps(p.x);
    const __m128 py = _mm_set1_ps(p.y);
    const __m128 pz = _mm_set1_ps(p.z);
    const __m128 pw = _mm_set1_ps(p.w);
    const __m128 zero = _mm_setzero_ps();
    const __m128 d0 = vis_madd_ps(pz, box->cz0, vis_madd_ps(py, box->cy0, vis_madd_ps(px, box->cx0, pw)));
    if (_mm_movemask_ps(_mm_cmpgt_ps(d0, zero)) != 0xf) return 0;
    const __m128 d1 = vis_madd_ps(pz, box->cz1, vis_madd_ps(py, box->cy1, vis_madd_ps(px, box->cx1, pw)));
    return _mm_movemask_ps(_mm_cmpgt_ps(d1, zero)) == 0xf;
#else
    for (unsigned j = 0; j < 8; ++j)
        if (!(vis_plane_dist(p, box->cx[j], box->cy[j], box->cz[j]) > 0.0f)) return 0;
    return 1;
#endif
}

static inline int vis_box_any_negative(const VisBoxFast* box, VisVec4 p) {
#if VIS_APPROX_SSE2
    const __m128 px = _mm_set1_ps(p.x);
    const __m128 py = _mm_set1_ps(p.y);
    const __m128 pz = _mm_set1_ps(p.z);
    const __m128 pw = _mm_set1_ps(p.w);
    const __m128 zero = _mm_setzero_ps();
    const __m128 d0 = vis_madd_ps(pz, box->cz0, vis_madd_ps(py, box->cy0, vis_madd_ps(px, box->cx0, pw)));
    if (_mm_movemask_ps(_mm_cmplt_ps(d0, zero))) return 1;
    const __m128 d1 = vis_madd_ps(pz, box->cz1, vis_madd_ps(py, box->cy1, vis_madd_ps(px, box->cx1, pw)));
    return _mm_movemask_ps(_mm_cmplt_ps(d1, zero)) != 0;
#else
    for (unsigned j = 0; j < 8; ++j)
        if (0.0f > vis_plane_dist(p, box->cx[j], box->cy[j], box->cz[j])) return 1;
    return 0;
#endif
}

static int vis_disjoint(VisRange a, VisRange b) {
    return !a.size || !b.size || a.address + a.size <= b.address || b.address + b.size <= a.address;
}

static int vis_validate(const uint8_t* ls, unsigned count, const VisRange* ranges, unsigned length) {
    for (unsigned i = 0; i < length; ++i) {
        const VisRange current = ranges[i];
        if (!current.size) continue;
        if ((current.address & 15) || current.address < 0x28930 ||
            current.address > 0x3b000 || current.size > 0x3b000 - current.address) return 0;
        for (unsigned j = 0; j < i; ++j)
            if (!vis_disjoint(current, ranges[j])) return 0;
    }
    const unsigned primary_count = ls_word(ls, pvs_primary_count);
    const unsigned secondary_count = ls_word(ls, pvs_secondary_count);
    const unsigned special_count = ls_word(ls, pvs_special_count);
    const unsigned occluder_count = ls_word(ls, pvs_occluder_count);
    if (primary_count >= 4096 ||
        secondary_count > 2048 || count > 2048 - secondary_count ||
        ls_word(ls, pvs_auxiliary_count) > 2048 ||
        special_count > 1024 || count > 1024 - special_count || occluder_count > 64) return 0;
    for (unsigned i = 0; i < count; ++i)
        if ((ls_word(ls, ranges[0].address + i * 20 + 8) & 0xffff) > 11) return 0;
    for (unsigned i = 0; i < occluder_count; ++i) {
        const unsigned index = ls_word(ls, pvs_occluder_indices + 4 * i);
        if (index >= 144 || ls_word(ls, pvs_occluders + index * 304 + 288) > 18) return 0;
    }
    return 1;
}

static int vis_layout(const uint8_t* ls, unsigned count, int can_publish, VisRange ranges[8]) {
    if (count > 256) return 0;
    const unsigned secondary = ls_word(ls, pvs_secondary_pointer);
    const unsigned auxiliary = ls_word(ls, pvs_auxiliary_pointer);
    const VisRange spans[8] = {
        {ls_word(ls, pvs_records), (20 * count + 15) & ~15u},
        {ls_word(ls, pvs_matrices), 64 * count},
        {ls_word(ls, pvs_spheres), 16 * count},
        {ls_word(ls, pvs_boxes), 64 * count},
        {ls_word(ls, pvs_stats_pointer), 32},
        {ls_word(ls, pvs_primary_pointer), 16384},
        {secondary, secondary ? 8192 : 0},
        {auxiliary, auxiliary ? 8192 : 0}
    };
    if (!vis_validate(ls, count, spans, 8)) return 0;
    if (count >= 4096 - ls_word(ls, pvs_primary_count) &&
        (!can_publish || (ls_word(ls, pvs_output_destination) & 15))) return 0;
    memcpy(ranges, spans, sizeof(spans));
    return 1;
}

static inline unsigned vis_append(uint8_t* ls, unsigned counter, unsigned list, unsigned id) {
    const unsigned index = ls_word(ls, counter);
    for (unsigned lane = 0; lane < 16; lane += 4)
        store_ls_word(ls, counter + lane, ls_word(ls, counter + lane) + 1u);
    store_ls_word(ls, list + index * 4, id);
    return index;
}

static inline void vis_stat(uint8_t* ls, unsigned address) {
    store_ls_word(ls, address, ls_word(ls, address) + 1u);
}

int motorstorm_approx_us_visibility_classify(uint8_t* ls, unsigned count, uint32_t output_high,
                                             MotorstormVisibilityPublish publish,
                                             void* publication) {
    if (!count) return 1;
    VisRange ranges[8];
    if (!vis_layout(ls, count, publish != NULL, ranges)) return 0;
    const unsigned records_addr = ranges[0].address;
    const unsigned matrices_addr = ranges[1].address;
    const unsigned spheres_addr = ranges[2].address;
    const unsigned boxes_addr = ranges[3].address;
    const unsigned stats = ranges[4].address;
    const unsigned primary = ranges[5].address;
    const unsigned secondary = ranges[6].address;
    const unsigned auxiliary = ranges[7].address;

    // Hoist and byte-swap all batch-invariant parameters once.
    const unsigned lod_mode = ls_word(ls, pvs_lod_mode);
    const unsigned lod_fixed_mask = lod_mode < 17 ? (1u << (lod_mode + 15)) : 0u;
    const float proj_scale_1080 = ls_f32(ls, pvs_projection_scale) * 1080.0f;
    VisVec4 lod_plane = {0, 0, 0, 0};
    float lod1_table[12];
    float lod2_table[12];
    if (!lod_mode) {
        lod_plane = ls_vec4(ls, pvs_lod_plane);
        for (unsigned k = 0; k < 12; ++k) {
            lod1_table[k] = ls_f32(ls, pvs_lod1_kind_table + 4 * k);
            lod2_table[k] = ls_f32(ls, pvs_lod2_kind_table + 4 * k);
        }
    }

    const int size_enabled = ls[pvs_size_enabled] != 0;
    const int depth_enabled = ls[pvs_depth_enabled] != 0;
    VisVec4 depth_plane = {0, 0, 0, 0};
    float secondary_limit = 0.0f;
    float size_limit = 0.0f;
    float size_kind_table[12];
    VisMat4 view_mat;
    VisMat4 proj_mat;
    VisVec4 proj_axis_a = {0, 0, 0, 0};
    VisVec4 proj_axis_b = {0, 0, 0, 0};
    float screen_weight = 0.0f;
    if (size_enabled) {
        if (depth_enabled) {
            depth_plane = ls_vec4(ls, pvs_depth_plane);
            secondary_limit = ls_f32(ls, pvs_secondary_limit);
            size_limit = ls_f32(ls, pvs_size_limit);
            for (unsigned k = 0; k < 12; ++k)
                size_kind_table[k] = ls_f32(ls, pvs_size_kind_table + 4 * k);
        } else {
            view_mat = ls_mat4(ls, pvs_view_matrix);
            proj_mat = ls_mat4(ls, pvs_projection_matrix);
            proj_axis_a = ls_vec4(ls, pvs_proj_axis_a);
            proj_axis_b = ls_vec4(ls, pvs_proj_axis_b);
            screen_weight = ls_f32(ls, pvs_screen_weight);
        }
    }

    const int frustum_enabled = ls[pvs_frustum_enabled] != 0;
    VisVec4 frustum_origin = {0, 0, 0, 0};
    VisVec4 frustum_axis = {0, 0, 0, 0};
    float frustum_opening = 0.0f;
    float frustum_back_opening = 0.0f;
    float frustum_cap_scale = 0.0f;
    VisVec4 frustum_planes[5];
    if (frustum_enabled) {
        frustum_origin = ls_vec4(ls, pvs_frustum_origin);
        frustum_axis = ls_vec4(ls, pvs_frustum_axis);
        const VisVec4 cone = ls_vec4(ls, pvs_frustum_cone);
        frustum_opening = cone.z * cone.z;
        frustum_back_opening = cone.w * cone.w;
        frustum_cap_scale = ls_f32(ls, pvs_frustum_cap_scale);
        for (unsigned p = 0; p < 5; ++p)
            frustum_planes[p] = ls_vec4(ls, pvs_frustum_planes + 16 * p);
    }

    const int occlusion_enabled = ls[pvs_occlusion_enabled] != 0;
    unsigned occluder_count = 0;
    VisVec4 occ_planes[64 * 18];
    uint16_t occ_offset[64];
    uint8_t occ_pcount[64];
    if (occlusion_enabled) {
        occluder_count = ls_word(ls, pvs_occluder_count);
        unsigned flat = 0;
        for (unsigned o = 0; o < occluder_count; ++o) {
            const unsigned index = ls_word(ls, pvs_occluder_indices + 4 * o);
            const unsigned base = pvs_occluders + 304 * index;
            const unsigned pcount = ls_word(ls, base + 288);
            occ_offset[o] = (uint16_t)flat;
            occ_pcount[o] = (uint8_t)pcount;
            for (unsigned p = 0; p < pcount; ++p)
                occ_planes[flat++] = ls_vec4(ls, base + 16 * p);
        }
    }

    const unsigned object_base = ls_word(ls, pvs_object_base);
    const uint32_t output_dest = ls_word(ls, pvs_output_destination);
    const uint32_t output_tag = ls_word(ls, pvs_output_tag) & 31u;

    uint32_t depth_bits = 0;
    int omit_secondary = 0;
    for (unsigned i = 0; i < count; ++i) {
        const unsigned address = records_addr + 20 * i;
        const unsigned flags = ls_word(ls, address + 12);
        if (!(flags & 1u)) continue;

        const unsigned type = ls_word(ls, address + 8);
        const unsigned kind = type & 0xffffu;
        const VisMat4 matrix = ls_mat4(ls, matrices_addr + 64 * i);
        const VisVec4 raw_sphere = ls_vec4(ls, spheres_addr + 16 * i);
        const float raw_obj_radius = ls_f32(ls, address);

        const float scale = sqrtf(matrix.c[2].x * matrix.c[2].x +
                                  matrix.c[2].y * matrix.c[2].y +
                                  matrix.c[2].z * matrix.c[2].z);
        const float world_radius = raw_sphere.w * scale;
        const float obj_radius = raw_obj_radius * scale;
        const float cx = matrix.c[0].x * raw_sphere.x + matrix.c[1].x * raw_sphere.y +
                         matrix.c[2].x * raw_sphere.z + matrix.c[3].x;
        const float cy = matrix.c[0].y * raw_sphere.x + matrix.c[1].y * raw_sphere.y +
                         matrix.c[2].y * raw_sphere.z + matrix.c[3].y;
        const float cz = matrix.c[0].z * raw_sphere.x + matrix.c[1].z * raw_sphere.y +
                         matrix.c[2].z * raw_sphere.z + matrix.c[3].z;
        store_ls_word(ls, address, f32_bits(obj_radius));

        unsigned lod;
        if (lod_mode) {
            lod = lod_fixed_mask;
        } else {
            const float lod_depth = vis_plane_dist(lod_plane, cx, cy, cz);
            if (!(lod_depth > 0.0f)) {
                lod = 0x10000u;
            } else {
                const float size = (obj_radius / lod_depth) * proj_scale_1080;
                if (size > lod1_table[kind]) lod = 0x10000u;
                else lod = (size > lod2_table[kind]) ? 0x20000u : 0x40000u;
            }
        }
        if (!(type & lod)) {
            vis_stat(ls, stats + 8);
            continue;
        }

        if (size_enabled) {
            const float weight = ls_f32(ls, address + 4);
            int size_reject = 0;
            if (depth_enabled) {
                const float d = vis_plane_dist(depth_plane, cx, cy, cz);
                depth_bits = f32_bits(d);
                const float limit = size_kind_table[kind];
                if (d > 0.0f) {
                    const float inv_d = 1.0f / d;
                    const float size = (obj_radius * inv_d) * proj_scale_1080;
                    const float rel_radius = world_radius * inv_d;
                    omit_secondary = (limit > size) || (secondary_limit > rel_radius);
                    size_reject = (weight * size_limit) > rel_radius;
                } else {
                    size_reject = !(d > -world_radius);
                    if (size_reject) {
                        omit_secondary = 1;
                    } else if (d == 0.0f) {
                        omit_secondary = (obj_radius == 0.0f || proj_scale_1080 == 0.0f)
                            ? (limit > 0.0f) : 0;
                    } else {
                        const float size = (obj_radius / d) * proj_scale_1080;
                        omit_secondary = (limit > -size);
                    }
                }
            } else {
                const VisVec4 vc = vis_transform_point(&view_mat, cx, cy, cz);
                const VisVec4 pa = vis_transform_point(&proj_mat,
                    vc.x + proj_axis_a.x * world_radius,
                    vc.y + proj_axis_a.y * world_radius,
                    vc.z + proj_axis_a.z * world_radius);
                const VisVec4 pb = vis_transform_point(&proj_mat,
                    vc.x + proj_axis_b.x * world_radius,
                    vc.y + proj_axis_b.y * world_radius,
                    vc.z + proj_axis_b.z * world_radius);
                const float inv_wa = 1.0f / pa.w;
                const float inv_wb = 1.0f / pb.w;
                const float dx = pa.x * inv_wa - pb.x * inv_wb;
                const float dy = pa.y * inv_wa - pb.y * inv_wb;
                const float limit = weight * screen_weight;
                size_reject = (limit * limit) > (dx * dx + dy * dy);
            }
            if (size_reject) {
                vis_stat(ls, stats + 8);
                continue;
            }
        }

        VisBoxFast box;
        box.matrix = &matrix;
        box.ls = ls;
        box.address = boxes_addr + 64 * i;
        box.ready = 0;

        if (frustum_enabled) {
            int frustum_reject = 0;
            const float cap = world_radius * frustum_cap_scale;
            const float ox = cx - (frustum_origin.x - frustum_axis.x * cap);
            const float oy = cy - (frustum_origin.y - frustum_axis.y * cap);
            const float oz = cz - (frustum_origin.z - frustum_axis.z * cap);
            const float proj = frustum_axis.x * ox + frustum_axis.y * oy + frustum_axis.z * oz;
            const float dist2 = ox * ox + oy * oy + oz * oz;
            if (!(proj > 0.0f) || (frustum_opening * dist2) > (proj * proj)) {
                frustum_reject = 1;
            } else {
                const float bx = cx - frustum_origin.x;
                const float by = cy - frustum_origin.y;
                const float bz = cz - frustum_origin.z;
                const float back_proj = -(frustum_axis.x * bx + frustum_axis.y * by + frustum_axis.z * bz);
                const float back_dist2 = bx * bx + by * by + bz * bz;
                if ((back_proj > 0.0f) &&
                    !((frustum_back_opening * back_dist2) > (back_proj * back_proj)) &&
                    (back_dist2 > (world_radius * world_radius))) {
                    frustum_reject = 1;
                } else {
                    for (unsigned p = 0; p < 5; ++p) {
                        const float dist = vis_plane_dist(frustum_planes[p], cx, cy, cz);
                        if (!(0.0f > (dist - world_radius))) {
                            frustum_reject = 1;
                            break;
                        }
                    }
                }
            }
            if (!frustum_reject) {
                vis_make_corners_fast(&box);
                for (unsigned p = 0; p < 5; ++p) {
                    if (vis_box_all_positive(&box, frustum_planes[p])) {
                        frustum_reject = 1;
                        break;
                    }
                }
            }
            if (frustum_reject) {
                vis_stat(ls, stats + 4);
                continue;
            }
        }

        if (occlusion_enabled && occluder_count) {
            int occluded = 0;
            for (unsigned o = 0; o < occluder_count; ++o) {
                const unsigned pcount = occ_pcount[o];
                const VisVec4* planes = occ_planes + occ_offset[o];
                unsigned p = 0;
                for (; p < pcount; ++p) {
                    const float dist = vis_plane_dist(planes[p], cx, cy, cz);
                    if (0.0f > (dist - world_radius)) break;
                }
                if (p == pcount) {
                    occluded = 1;
                    break;
                }
                vis_make_corners_fast(&box);
                for (p = 0; p < pcount; ++p) {
                    if (vis_box_any_negative(&box, planes[p])) break;
                }
                if (p == pcount) {
                    occluded = 1;
                    break;
                }
            }
            if (occluded) {
                vis_stat(ls, stats);
                continue;
            }
        }

        vis_stat(ls, stats + 12);
        const unsigned id = object_base + i;
        if (auxiliary && (flags >> 1)) {
            if (ls_word(ls, pvs_auxiliary_count) < 2048) {
                const unsigned index = vis_append(ls, pvs_auxiliary_count, auxiliary, id);
                store_ls_word(ls, pvs_auxiliary_depth + 4 * index, depth_bits);
            }
            if ((flags >> 1) == 2u) vis_append(ls, pvs_special_count, pvs_special_list, id);
        } else {
            vis_append(ls, pvs_primary_count, primary, id);
            vis_stat(ls, stats + 16);
        }
        if (secondary && !omit_secondary) {
            const unsigned index = vis_append(ls, pvs_secondary_count, secondary, id);
            store_ls_word(ls, pvs_secondary_depth + 4 * index, depth_bits);
        }
        if (ls_word(ls, pvs_primary_count) == 4096) {
            const uint32_t flush_idx = ls_word(ls, pvs_flush_index);
            const MotorstormVisibilityFlush flush = {
                primary, output_high, output_dest + (flush_idx << 14),
                output_tag, ls + primary
            };
            publish(&flush, publication);
            memset(ls + pvs_primary_count, 0, 16);
            for (unsigned lane = 0; lane < 16; lane += 4)
                vis_stat(ls, pvs_flush_index + lane);
        }
    }
    return 1;
}
