#include "visibility_batch.h"
#include "spu_helpers.h"
#include "spu_float_simd.h"
#include <string.h>

#if defined(_MSC_VER) && !defined(__clang__)
#define VIS_BSWAP32 _byteswap_ulong
#else
#define VIS_BSWAP32 __builtin_bswap32
#endif

#ifdef VISIBILITY_FLOAT_COUNTS
unsigned long long vis_fast_used, vis_fast_declined, vis_scope_batches;
#define VIS_COUNT(used) ((void)((used) ? ++vis_fast_used : ++vis_fast_declined))
#define VIS_COUNT_SCOPE() ((void)++vis_scope_batches)
#else
#define VIS_COUNT(used) ((void)0)
#define VIS_COUNT_SCOPE() ((void)0)
#endif

// Debug US classification slice after the input DMA wait. The arithmetic
// order retains the original thresholds and ordered output lists. The caller
// owns DMA, interrupt handling, and entry to the original epilogue.

static uint32_t ls_word(const uint8_t* ls, unsigned address) {
    uint32_t big;
    memcpy(&big, ls + address, sizeof(big));
    return VIS_BSWAP32(big);
}

static void store_ls_word(uint8_t* ls, unsigned address, uint32_t word) {
    for (unsigned i = 0; i < 4; ++i)
        ls[address + i] = (uint8_t)(word >> (24 - 8 * i));
}

/* SPU float operations of one value through the scoped SIMD forms of the
   runtime. Lanes 1 to 3 repeat lane 0, so the fast form admits the vector
   exactly when it admits lane 0, and it gives the bits of the scalar path.
   Without a float scope, and for a value that the fast form declines, the
   scalar path of the runtime computes the value. */
static uint32_t vis_binary(uint32_t a, uint32_t b, int operation) {
    const uint32_t av[4] = { a, a, a, a }, bv[4] = { b, b, b, b };
    uint32_t out[4];
    const int fast = spu_sf_fast_binary(out, av, bv, operation);
    VIS_COUNT(fast == 1);
    if (fast == 1) return out[0];
    return operation == 2 ? spu_sf_mul(a, b) : spu_sf_add(a, b);
}

static uint32_t vis_mul(uint32_t a, uint32_t b) { return vis_binary(a, b, 2); }

static uint32_t vis_add(uint32_t a, uint32_t b) { return vis_binary(a, b, 0); }

static uint32_t vis_madd(uint32_t a, uint32_t b, uint32_t c, uint32_t negate_product) {
    const uint32_t av[4] = { a, a, a, a }, bv[4] = { b, b, b, b }, cv[4] = { c, c, c, c };
    const uint32_t mask = negate_product ? 0x80000000u : 0u;   // the sign bit of the product
    uint32_t out[4];
    const int fast = spu_sf_fast_fused(out, av, bv, cv, mask, 0);
    VIS_COUNT(fast == 1);
    if (fast == 1) return out[0];
    return spu_sf_madd(a, b, c, mask);
}

#ifdef VISIBILITY_FLOAT_COUNTS
uint32_t (*vis_test_mul)(uint32_t, uint32_t) = vis_mul;
uint32_t (*vis_test_add)(uint32_t, uint32_t) = vis_add;
uint32_t (*vis_test_madd)(uint32_t, uint32_t, uint32_t, uint32_t) = vis_madd;
#endif

static uint32_t scaled_radius(uint32_t radius, const uint32_t axis[3]) {
    const uint32_t xy = vis_madd(axis[1], axis[1], vis_mul(axis[0], axis[0]), 0);
    const uint32_t squared_length = vis_madd(axis[2], axis[2], xy, 0);
    const u128 length_bits = spu_splat_u32(squared_length);
    const uint32_t reciprocal = spu_fi(length_bits, spu_frsqest(length_bits))._u32[0];
    const uint32_t estimate = vis_mul(reciprocal, squared_length);
    const uint32_t correction = vis_madd(reciprocal, estimate, 0x3f800001, 0x80000000);
    const uint32_t scale = vis_madd(correction, vis_mul(estimate, 0x3f000000), estimate, 0);
    return vis_mul(radius, scale);
}

typedef uint32_t VisibilityScalar;
typedef u128 VisibilityVector;
typedef struct { VisibilityVector columns[4]; } VisibilityMatrix;
typedef struct {
    VisibilityVector center;
    VisibilityScalar world_radius;
    VisibilityScalar object_radius;
} VisibilitySphere;

enum {
    pvs_flush_index = 0x167c0, pvs_output_tag = 0x167d0, pvs_output_destination = 0x16854,
    pvs_primary_count = 0x16870, pvs_stats_pointer = 0x16880,
    pvs_secondary_pointer = 0x16890, pvs_auxiliary_pointer = 0x168a0,
    pvs_primary_pointer = 0x168b0, pvs_lod_mode = 0x168c0,
    pvs_screen_weight = 0x16900, pvs_size_enabled = 0x16910,
    pvs_frustum_enabled = 0x16920, pvs_occlusion_enabled = 0x16930,
    pvs_lod_plane = 0x16940, pvs_projection_scale = 0x16950,
    pvs_frustum_planes = 0x169a0, pvs_depth_plane = 0x169f0,
    pvs_secondary_limit = 0x16a00, pvs_size_limit = 0x16a10,
    pvs_depth_enabled = 0x16a20,
    pvs_records = 0x16b30, pvs_boxes = 0x16b40,
    pvs_spheres = 0x16b50, pvs_matrices = 0x16b60,
    pvs_special_count = 0x16bb0, pvs_special_list = 0x16bc0,
    pvs_secondary_count = 0x17bc0, pvs_auxiliary_count = 0x17bd0,
    pvs_secondary_depth = 0x17be0, pvs_auxiliary_depth = 0x19be0,
    pvs_occluder_limit = (0x266e0 - 0x1bbe0) / 304,   // the table of the job: 144 entries
    pvs_occluders = 0x1bbe0, pvs_occluder_count = 0x266e0,
    pvs_occluder_indices = 0x266f0, pvs_object_base = 0x27000,
    pvs_fixed_end = 0x27010, pvs_buffer_end = 0x3b000,
    pvs_unit = 0x3f800000, pvs_refinement = 0x3f800001
};

static VisibilityScalar vis_fma(VisibilityScalar a, VisibilityScalar b, VisibilityScalar c) {
    return vis_madd(a, b, c, 0);
}

static VisibilityScalar vis_negate(VisibilityScalar x) {
    return x ^ UINT32_C(0x80000000);
}

static VisibilityScalar vis_sub(VisibilityScalar a, VisibilityScalar b) {
    return vis_add(a, vis_negate(b));
}

static VisibilityScalar vis_residual(VisibilityScalar a, VisibilityScalar b, VisibilityScalar c) {
    return vis_madd(a, b, c, UINT32_C(0x80000000));
}

static int vis_greater(VisibilityScalar a, VisibilityScalar b) {
    u128 x = spu_splat_u32(a), y = spu_splat_u32(b);
    return x._f32[0] > y._f32[0];
}

static VisibilityVector vis_vector(const uint8_t* data, unsigned offset) {
    VisibilityVector value;
    for (unsigned i = 0; i < 4; ++i) value._u32[i] = ls_word(data, offset + i * 4);
    return value;
}

static VisibilityMatrix vis_matrix(const uint8_t* data, unsigned offset) {
    VisibilityMatrix matrix;
    for (unsigned i = 0; i < 4; ++i) matrix.columns[i] = vis_vector(data, offset + 16 * i);
    return matrix;
}

static VisibilityScalar vis_dot(VisibilityVector a, VisibilityVector b) {
    const VisibilityScalar xy =
        vis_fma(a._u32[1], b._u32[1], vis_mul(a._u32[0], b._u32[0]));
    return vis_fma(a._u32[2], b._u32[2], xy);
}

static VisibilityScalar vis_distance(VisibilityVector plane, VisibilityVector center) {
    return vis_add(vis_dot(plane, center), plane._u32[3]);
}

static VisibilityVector vis_transform(const VisibilityMatrix* matrix, VisibilityVector point) {
    const VisibilityVector x = spu_splat_u32(point._u32[0]), y = spu_splat_u32(point._u32[1]);
    const VisibilityVector z = spu_splat_u32(point._u32[2]), w = spu_splat_u32(point._u32[3]);
    const VisibilityVector* c = matrix->columns;
    return spu_fa(spu_fma(c[2], z, spu_fm(c[0], x)), spu_fma(c[3], w, spu_fm(c[1], y)));
}

static VisibilityScalar vis_inverse(VisibilityScalar value) {
    const VisibilityVector operand = spu_splat_u32(value);
    return spu_fi(operand, spu_frest(operand))._u32[0];
}

static VisibilityScalar vis_length(VisibilityVector axis) {
    return scaled_radius(pvs_unit, axis._u32);
}

static VisibilitySphere vis_sphere(const VisibilityMatrix* matrix, VisibilityVector sphere,
                                   VisibilityScalar object_radius) {
    const VisibilityScalar scale = vis_length(matrix->columns[2]);
    const VisibilityScalar world_radius = vis_mul(sphere._u32[3], scale);
    sphere._u32[3] = pvs_unit;
    return (VisibilitySphere){vis_transform(matrix, sphere), world_radius,
                              vis_mul(object_radius, scale)};
}

static unsigned vis_lod(const uint8_t* ls, VisibilitySphere sphere, unsigned kind) {
    const unsigned mode = ls_word(ls, pvs_lod_mode);
    if (mode) return mode < 17 ? 1u << (mode + 15) : 0;
    const VisibilityScalar depth = vis_distance(vis_vector(ls, pvs_lod_plane), sphere.center);
    if (!vis_greater(depth, 0)) return 0x10000;
    const VisibilityScalar inverse = vis_inverse(depth);
    const VisibilityScalar estimated = vis_mul(sphere.object_radius, inverse);
    const VisibilityScalar scaled = vis_fma(vis_residual(estimated, depth, sphere.object_radius),
                                              inverse, estimated);
    const VisibilityScalar size = vis_mul(
        vis_mul(scaled, ls_word(ls, pvs_projection_scale)), 0x44870000);
    if (vis_greater(size, ls_word(ls, 0x165f0 + 4 * kind))) return 0x10000;
    return vis_greater(size, ls_word(ls, 0x165c0 + 4 * kind)) ? 0x20000 : 0x40000;
}

/* Project the two endpoints of a sphere diameter into screen space. */
static VisibilityVector vis_project(const VisibilityMatrix* projection, VisibilityVector center,
                                    VisibilityVector axis, VisibilityScalar radius) {
    VisibilityVector endpoint = spu_fma(axis, spu_splat_u32(radius), center);
    endpoint._u32[3] = pvs_unit;
    endpoint = vis_transform(projection, endpoint);
    const VisibilityScalar w = endpoint._u32[3], inverse = vis_inverse(w);
    endpoint = spu_fm(endpoint, spu_splat_u32(inverse));
    endpoint = spu_fma(endpoint, spu_splat_u32(vis_residual(w, inverse, pvs_refinement)), endpoint);
    endpoint._u32[2] = 0;
    return endpoint;
}

static int vis_projected_size_reject(const uint8_t* ls, VisibilitySphere sphere,
                                     VisibilityScalar weight) {
    const VisibilityMatrix view = vis_matrix(ls, 0x16ab0);
    const VisibilityMatrix projection = vis_matrix(ls, 0x16a70);
    sphere.center._u32[3] = pvs_unit;
    const VisibilityVector center = vis_transform(&view, sphere.center);
    const VisibilityVector a = vis_project(&projection, center, vis_vector(ls, 0x164a0), sphere.world_radius);
    const VisibilityVector b = vis_project(&projection, center, vis_vector(ls, 0x16490), sphere.world_radius);
    const VisibilityVector diameter = spu_fs(a, b);
    const VisibilityScalar limit = vis_mul(weight, ls_word(ls, pvs_screen_weight));
    return vis_greater(vis_mul(limit, limit), vis_dot(diameter, diameter));
}

static int vis_size_reject(const uint8_t* ls, VisibilitySphere sphere, unsigned kind,
                           VisibilityScalar weight, uint32_t* depth, int* omit_secondary) {
    if (!ls[pvs_size_enabled]) return 0;
    if (!ls[pvs_depth_enabled]) return vis_projected_size_reject(ls, sphere, weight);

    *depth = vis_distance(vis_vector(ls, pvs_depth_plane), sphere.center);
    const VisibilityScalar inverse = vis_inverse(*depth);
    const VisibilityScalar estimate = vis_mul(pvs_unit, inverse);
    const VisibilityScalar refined = vis_fma(vis_residual(estimate, *depth, pvs_unit), inverse, estimate);
    const VisibilityScalar size = vis_mul(
        vis_mul(vis_mul(sphere.object_radius, refined), ls_word(ls, pvs_projection_scale)),
        0x44870000);
    const VisibilityScalar limit = ls_word(ls, 0x16500 + 4 * kind);
    if (vis_greater(*depth, 0)) {
        const VisibilityScalar relative_radius = vis_mul(sphere.world_radius, refined);
        *omit_secondary = vis_greater(limit, size) ||
                          vis_greater(ls_word(ls, pvs_secondary_limit), relative_radius);
        return vis_greater(vis_mul(weight, ls_word(ls, pvs_size_limit)), relative_radius);
    }
    const int reject = !vis_greater(*depth, vis_negate(sphere.world_radius));
    *omit_secondary = reject || vis_greater(limit, vis_negate(size));
    return reject;
}

static int vis_frustum_sphere_reject(const uint8_t* ls, VisibilitySphere sphere) {
    const VisibilityVector origin = vis_vector(ls, 0x16960), axis = vis_vector(ls, 0x16970);
    const VisibilityVector cone = vis_vector(ls, 0x16980);
    const VisibilityScalar radius = sphere.world_radius;
    const VisibilityScalar cap = vis_mul(radius, ls_word(ls, 0x16990));
    const VisibilityVector expanded_origin = spu_fnms(axis, spu_splat_u32(cap), origin);
    VisibilityVector offset = spu_fs(sphere.center, expanded_origin);
    VisibilityScalar projection = vis_dot(axis, offset);
    const VisibilityScalar opening = vis_mul(cone._u32[2], cone._u32[2]);
    if (!vis_greater(projection, 0) ||
        vis_greater(vis_mul(opening, vis_dot(offset, offset)), vis_mul(projection, projection)))
        return 1;

    offset = spu_fs(sphere.center, origin);
    projection = vis_negate(vis_dot(axis, offset));
    const VisibilityScalar back_opening = vis_mul(cone._u32[3], cone._u32[3]);
    const VisibilityScalar distance_squared = vis_dot(offset, offset);
    if (vis_greater(projection, 0) &&
        !vis_greater(vis_mul(back_opening, distance_squared), vis_mul(projection, projection)) &&
        vis_greater(distance_squared, vis_mul(radius, radius)))
        return 1;

    for (unsigned i = 0; i < 5; ++i) {
        const VisibilityScalar distance = vis_distance(vis_vector(ls, pvs_frustum_planes + 16 * i),
                                                       sphere.center);
        if (!vis_greater(0, vis_sub(distance, radius))) return 1;
    }
    return 0;
}

typedef struct {
    const VisibilityMatrix* matrix;
    const uint8_t* ls;
    unsigned address;
    int ready;
    VisibilityVector corners[8];
} VisibilityBoxCache;

static void vis_make_corners(VisibilityBoxCache* box) {
    if (box->ready) return;
    VisibilityMatrix local = vis_matrix(box->ls, box->address);
    local.columns[0]._u32[3] = pvs_unit;
    const VisibilityVector center = vis_transform(box->matrix, local.columns[0]);
    VisibilityVector extent[3];
    for (unsigned i = 0; i < 3; ++i) {
        VisibilityVector axis = local.columns[i + 1];
        axis = spu_fm(axis, spu_splat_u32(axis._u32[3]));
        axis._u32[3] = 0;
        const VisibilityVector direction = vis_transform(box->matrix, axis);
        const VisibilityScalar length = vis_length(direction), inverse = vis_inverse(length);
        const VisibilityScalar error = vis_residual(length, inverse, pvs_refinement);
        const VisibilityVector unit = spu_fm(direction, spu_splat_u32(inverse));
        extent[i] = spu_fm(spu_fma(unit, spu_splat_u32(error), unit), spu_splat_u32(length));
    }
    const VisibilityVector lower = spu_fs(center, extent[0]), upper = spu_fa(center, extent[0]);
    const VisibilityVector diagonal = spu_fa(extent[1], extent[2]);
    const VisibilityVector difference = spu_fs(extent[2], extent[1]);
    box->corners[0] = spu_fa(upper, diagonal);
    box->corners[1] = spu_fa(lower, diagonal);
    box->corners[2] = spu_fa(upper, difference);
    box->corners[3] = spu_fa(lower, difference);
    box->corners[4] = spu_fs(upper, difference);
    box->corners[5] = spu_fs(lower, difference);
    box->corners[6] = spu_fs(upper, diagonal);
    box->corners[7] = spu_fs(lower, diagonal);
    box->ready = 1;
}

static int vis_frustum_box_reject(VisibilityBoxCache* box) {
    vis_make_corners(box);
    for (unsigned i = 0; i < 5; ++i) {
        const VisibilityVector plane = vis_vector(box->ls, pvs_frustum_planes + 16 * i);
        unsigned outside = 0;
        for (unsigned j = 0; j < 8; ++j) outside += vis_greater(vis_distance(plane, box->corners[j]), 0);
        if (outside == 8) return 1;
    }
    return 0;
}

static int vis_occluded(const uint8_t* ls, VisibilitySphere sphere, VisibilityBoxCache* box) {
    const unsigned count = ls_word(ls, pvs_occluder_count);
    for (unsigned i = 0; i < count; ++i) {
        const unsigned index = ls_word(ls, pvs_occluder_indices + 4 * i);
        const unsigned planes = pvs_occluders + 304 * index;
        const unsigned plane_count = ls_word(ls, planes + 288);
        unsigned j = 0;
        for (; j < plane_count; ++j) {
            const VisibilityScalar distance = vis_distance(vis_vector(ls, planes + 16 * j), sphere.center);
            if (vis_greater(0, vis_sub(distance, sphere.world_radius))) break;
        }
        if (j == plane_count) return 1;
        vis_make_corners(box);
        for (j = 0; j < plane_count; ++j) {
            const VisibilityVector plane = vis_vector(ls, planes + 16 * j);
            unsigned corner = 0;
            while (corner < 8 && !vis_greater(0, vis_distance(plane, box->corners[corner]))) ++corner;
            if (corner < 8) break;
        }
        if (j == plane_count) return 1;
    }
    return 0;
}

typedef struct { unsigned address, size; } VisibilityRange;
static int vis_disjoint(VisibilityRange a, VisibilityRange b) {
    return !a.size || !b.size || a.address + a.size <= b.address || b.address + b.size <= a.address;
}

static int vis_validate(const uint8_t* ls, unsigned count, const VisibilityRange* ranges,
                        unsigned length) {
    for (unsigned i = 0; i < length; ++i) {
        VisibilityRange current = ranges[i];
        if (!current.size) continue;
        // The job places its buffers after its fixed data. The first address differs
        // from track to track. Coyote Rage has the first one at 0x27C20.
        if ((current.address & 15) || current.address < pvs_fixed_end ||
            current.address > pvs_buffer_end || current.size > pvs_buffer_end - current.address) return 0;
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
        special_count > 1024 || count > 1024 - special_count || occluder_count > pvs_occluder_limit) return 0;
    for (unsigned i = 0; i < count; ++i)
        if ((ls_word(ls, ranges[0].address + i * 20 + 8) & 0xffff) > 11) return 0;
    for (unsigned i = 0; i < occluder_count; ++i) {
        const unsigned index = ls_word(ls, pvs_occluder_indices + 4 * i);
        if (index >= pvs_occluder_limit || ls_word(ls, pvs_occluders + index * 304 + 288) > 18) return 0;
    }
    return 1;
}

static unsigned vis_append(uint8_t* ls, unsigned counter, unsigned list, unsigned id) {
    const unsigned index = ls_word(ls, counter);
    for (unsigned lane = 0; lane < 16; lane += 4)
        store_ls_word(ls, counter + lane, ls_word(ls, counter + lane) + 1);
    store_ls_word(ls, list + index * 4, id);
    return index;
}

static void vis_stat(uint8_t* ls, unsigned address) {
    store_ls_word(ls, address, ls_word(ls, address) + 1);
}

static int vis_layout(const uint8_t* ls, unsigned count, int can_publish, VisibilityRange ranges[8]) {
    if (count > 256) return 0;
    const unsigned secondary = ls_word(ls, pvs_secondary_pointer);
    const unsigned auxiliary = ls_word(ls, pvs_auxiliary_pointer);
    const VisibilityRange spans[] = {
        {ls_word(ls, pvs_records), (20 * count + 15) & ~15u},
        {ls_word(ls, pvs_matrices), 64 * count},
        {ls_word(ls, pvs_spheres), 16 * count},
        {ls_word(ls, pvs_boxes), 64 * count},
        {ls_word(ls, pvs_stats_pointer), 32}, {ls_word(ls, pvs_primary_pointer), 16384},
        {secondary, secondary ? 8192 : 0},
        {auxiliary, auxiliary ? 8192 : 0}
    };
    if (!vis_validate(ls, count, spans, sizeof(spans) / sizeof(*spans))) return 0;
    if (count >= 4096 - ls_word(ls, pvs_primary_count) &&
        (!can_publish || (ls_word(ls, pvs_output_destination) & 15))) return 0;
    memcpy(ranges, spans, sizeof(spans));
    return 1;
}

const char* motorstorm_us_visibility_refusal(const uint8_t* ls, unsigned count) {
    VisibilityRange ranges[8];
    if (!count) return "empty batch";
    if (vis_layout(ls, count, 0, ranges)) return NULL;
    return count < 4096 && count >= 4096 - ls_word(ls, pvs_primary_count) ? "flushing batch" : "batch layout";
}

/* The end of an output flush: the primary list is empty and the flush index
   counts one step on all four lanes. */
static void vis_flushed(uint8_t* ls) {
    memset(ls + pvs_primary_count, 0, 16);
    for (unsigned lane = 0; lane < 16; lane += 4) vis_stat(ls, pvs_flush_index + lane);
}

/* The plain path proves the host mode before each float operation. `first` and
   the two carried values continue a batch after a publication of the scope
   path. */
static int classify_plain(uint8_t* ls, unsigned first, unsigned count, uint32_t output_high,
                          MotorstormVisibilityPublish publish, void* publication,
                          const VisibilityRange* ranges, VisibilityScalar depth,
                          int omit_secondary) {
    const unsigned stats = ranges[4].address, primary = ranges[5].address;
    const unsigned secondary = ranges[6].address, auxiliary = ranges[7].address;
    for (unsigned i = first; i < count; ++i) {
        const unsigned address = ranges[0].address + 20 * i;
        const unsigned flags = ls_word(ls, address + 12);
        if (!(flags & 1)) continue;
        const unsigned type = ls_word(ls, address + 8), kind = type & 0xffff;
        const VisibilityMatrix matrix = vis_matrix(ls, ranges[1].address + 64 * i);
        const VisibilitySphere sphere = vis_sphere(&matrix, vis_vector(ls, ranges[2].address + 16 * i),
                                                   ls_word(ls, address));
        store_ls_word(ls, address, sphere.object_radius);
        if (!(type & vis_lod(ls, sphere, kind)) ||
            vis_size_reject(ls, sphere, kind, ls_word(ls, address + 4), &depth, &omit_secondary)) {
            vis_stat(ls, stats + 8);
            continue;
        }
        VisibilityBoxCache box = {.matrix = &matrix, .ls = ls, .address = ranges[3].address + 64 * i};
        if (ls[pvs_frustum_enabled] &&
            (vis_frustum_sphere_reject(ls, sphere) || vis_frustum_box_reject(&box))) {
            vis_stat(ls, stats + 4);
            continue;
        }
        if (ls[pvs_occlusion_enabled] && vis_occluded(ls, sphere, &box)) {
            vis_stat(ls, stats);
            continue;
        }
        vis_stat(ls, stats + 12);
        const unsigned id = ls_word(ls, pvs_object_base) + i;
        if (auxiliary && flags >> 1) {
            if (ls_word(ls, pvs_auxiliary_count) < 2048) {
                const unsigned index = vis_append(ls, pvs_auxiliary_count, auxiliary, id);
                store_ls_word(ls, pvs_auxiliary_depth + 4 * index, depth);
            }
            if ((flags >> 1) == 2) vis_append(ls, pvs_special_count, pvs_special_list, id);
        } else {
            vis_append(ls, pvs_primary_count, primary, id);
            vis_stat(ls, stats + 16);
        }
        if (secondary && !omit_secondary) {
            const unsigned index = vis_append(ls, pvs_secondary_count, secondary, id);
            store_ls_word(ls, pvs_secondary_depth + 4 * index, depth);
        }
        if (ls_word(ls, pvs_primary_count) == 4096) {
            const uint32_t index = ls_word(ls, pvs_flush_index);
            const MotorstormVisibilityFlush flush = {
                primary, output_high, ls_word(ls, pvs_output_destination) + (index << 14),
                ls_word(ls, pvs_output_tag) & 31, ls + primary
            };
            publish(&flush, publication);
            vis_flushed(ls);
        }
    }
    return 1;
}

#if SPU_SF_FAST
/* ---- Scope path -------------------------------------------------------------
   The lifted job calls the classifier inside a float scope. A host with FMA3
   gives the scope the value 2 and holds MXCSR in SPU mode. The plain path
   proves the host mode before each float operation. The scope path proves it
   once per batch: the batch makes no host call, so MXCSR keeps the mode of the
   scope.
   The publisher is the one host call of a batch. It can change MXCSR and the
   local store. After a publication the plain path classifies the rest of the
   batch with the values that the loop carries over.
   Each host operation keeps the result test of the runtime: a result of
   exponent field 254 or 255 sends the operation to the scalar helpers. A host
   result that passes the test has the bits of the scalar path. The dot product
   tests its three results, and one declined result repeats all three
   operations with the scalar helpers. The plain path falls back per operation,
   and a host operation on a value of the scalar path gives the bits of the
   scalar path, so the two paths give the same bits.
   The scope path reads each batch parameter once. The classifier writes only
   the counters, the output lists and the object records, so the parameters
   keep their values in a batch. */

/* One value in lane 0. The operation, then "+ (+0)", as in the runtime. */
#define VIS_OPERATION(instruction, target, operand) \
    __asm__ __volatile__(instruction " %[other], %[value]\n\taddss %[zero], %[value]" \
                         : [value] "+x"(target) : [other] "x"(operand), [zero] "x"(_mm_setzero_ps()))
#define VIS_FUSED(instruction, target, factor_operand, other_operand) \
    __asm__ __volatile__(instruction " %[other], %[factor], %[value]\n\taddss %[zero], %[value]" \
                         : [value] "+x"(target) : [factor] "x"(factor_operand), \
                           [other] "x"(other_operand), [zero] "x"(_mm_setzero_ps()))
/* The four lanes of the result hold lane `lane` of `value`. */
#define VIS_LANE(value, lane) \
    _mm_shuffle_ps(_mm_castsi128_ps(value), _mm_castsi128_ps(value), _MM_SHUFFLE(lane, lane, lane, lane))

static inline __m128 scope_lane(VisibilityScalar value) {
    return _mm_castsi128_ps(_mm_cvtsi32_si128((int)value));
}

static inline VisibilityScalar scope_bits(__m128 value) {
    return (uint32_t)_mm_cvtsi128_si32(_mm_castps_si128(value));
}

/* The result test of the fast forms of the runtime. */
static inline int scope_declined(VisibilityScalar result) {
    return (result & 0x7fffffffu) > 0x7effffffu;
}

/* Four words of the local store, in word order. */
static __attribute__((always_inline)) inline __m128i scope_vector(const uint8_t* ls, unsigned address) {
    return _mm_set_epi32((int)ls_word(ls, address + 12), (int)ls_word(ls, address + 8),
                         (int)ls_word(ls, address + 4), (int)ls_word(ls, address));
}

static __attribute__((always_inline)) inline __m128i scope_splat(VisibilityScalar value) {
    return _mm_set1_epi32((int)value);
}

static __attribute__((noinline, cold)) VisibilityScalar scope_mul_scalar(VisibilityScalar a,
                                                                        VisibilityScalar b) {
    VIS_COUNT(0);
    return spu_sf_mul(a, b);
}

static __attribute__((noinline, cold)) VisibilityScalar scope_add_scalar(VisibilityScalar a,
                                                                        VisibilityScalar b) {
    VIS_COUNT(0);
    return spu_sf_add(a, b);
}

static __attribute__((noinline, cold)) VisibilityScalar scope_madd_scalar(VisibilityScalar a,
                                                                         VisibilityScalar b,
                                                                         VisibilityScalar c,
                                                                         uint32_t negate_product) {
    VIS_COUNT(0);
    return spu_sf_madd(a, b, c, negate_product ? 0x80000000u : 0u);
}

static __attribute__((noinline, cold)) VisibilityScalar scope_dot_scalar(__m128i a, __m128i b) {
    VIS_COUNT(0);
    const VisibilityVector x = spu__sf_st(a), y = spu__sf_st(b);
    return spu_sf_madd(x._u32[2], y._u32[2],
                       spu_sf_madd(x._u32[1], y._u32[1], spu_sf_mul(x._u32[0], y._u32[0]), 0), 0);
}

static __attribute__((always_inline)) inline VisibilityScalar scope_mul(VisibilityScalar a,
                                                                       VisibilityScalar b) {
    __m128 target = scope_lane(a);
    VIS_OPERATION("mulss", target, scope_lane(b));
    const VisibilityScalar result = scope_bits(target);
    if (__builtin_expect(scope_declined(result), 0)) return scope_mul_scalar(a, b);
    VIS_COUNT(1);
    return result;
}

static __attribute__((always_inline)) inline VisibilityScalar scope_add(VisibilityScalar a,
                                                                       VisibilityScalar b) {
    __m128 target = scope_lane(a);
    VIS_OPERATION("addss", target, scope_lane(b));
    const VisibilityScalar result = scope_bits(target);
    if (__builtin_expect(scope_declined(result), 0)) return scope_add_scalar(a, b);
    VIS_COUNT(1);
    return result;
}

/* c + a*b, or c - a*b, with one rounding. */
static __attribute__((always_inline)) inline VisibilityScalar scope_madd(VisibilityScalar a,
                                                                        VisibilityScalar b,
                                                                        VisibilityScalar c,
                                                                        uint32_t negate_product) {
    __m128 target = scope_lane(a);
    if (negate_product)
        VIS_FUSED("vfnmadd213ss", target, scope_lane(b), scope_lane(c));
    else
        VIS_FUSED("vfmadd213ss", target, scope_lane(b), scope_lane(c));
    const VisibilityScalar result = scope_bits(target);
    if (__builtin_expect(scope_declined(result), 0)) return scope_madd_scalar(a, b, c, negate_product);
    VIS_COUNT(1);
    return result;
}

static __attribute__((always_inline)) inline __m128 scope_normalize(__m128 target) {
    __asm__ __volatile__("addss %[zero], %[target]" : [target] "+x"(target) : [zero] "x"(_mm_setzero_ps()));
    return target;
}

/* One operation in lane 0 on a value that only a comparison reads. The
   operation has no "+ (+0)": a comparison does not tell -0 from +0. */
#define VIS_COMPARE_OPERATION(instruction, target, operand) \
    __asm__ __volatile__(instruction " %[other], %[value]" : [value] "+x"(target) : [other] "x"(operand))

/* The three operations of the dot product. The two first operations have no
   "+ (+0)": an intermediate -0 changes only the sign of a zero result. */
static __attribute__((always_inline)) inline __m128 scope_dot_chain(__m128i a, __m128i b, uint32_t* first,
                                                                   uint32_t* second) {
    __m128 target = VIS_LANE(a, 0);
    VIS_COMPARE_OPERATION("mulss", target, VIS_LANE(b, 0));
    *first = scope_bits(target);
    __asm__ __volatile__("vfmadd231ss %[b1], %[a1], %[target]"
                         : [target] "+x"(target) : [a1] "x"(VIS_LANE(a, 1)), [b1] "x"(VIS_LANE(b, 1)));
    *second = scope_bits(target);
    __asm__ __volatile__("vfmadd231ss %[b2], %[a2], %[target]"
                         : [target] "+x"(target) : [a2] "x"(VIS_LANE(a, 2)), [b2] "x"(VIS_LANE(b, 2)));
    return target;
}

/* a[0]*b[0] + a[1]*b[1] + a[2]*b[2] in lane 0. The addition after the last
   operation sets the sign of a zero result to +. */
static __attribute__((always_inline)) inline VisibilityScalar scope_dot(__m128i a, __m128i b) {
    uint32_t first, second;
    const VisibilityScalar result = scope_bits(scope_normalize(scope_dot_chain(a, b, &first, &second)));
    if (__builtin_expect(scope_declined(first) | scope_declined(second) | scope_declined(result), 0))
        return scope_dot_scalar(a, b);
    VIS_COUNT(3);
    return result;
}

static __attribute__((always_inline)) inline VisibilityScalar scope_distance(__m128i plane,
                                                                            __m128i center) {
    return scope_add(scope_dot(plane, center), scope_bits(VIS_LANE(plane, 3)));
}

static __attribute__((noinline, cold)) VisibilityScalar scope_distance_scalar(__m128i plane, __m128i center) {
    VIS_COUNT(0);
    return spu_sf_add(scope_dot_scalar(plane, center), scope_bits(VIS_LANE(plane, 3)));
}

/* The distance of a plane for a comparison with 0 (vis_greater). The three
   operations have no "+ (+0)": an intermediate -0 changes only the sign of a
   zero result, and a comparison does not tell -0 from +0. */
static __attribute__((always_inline)) inline __m128 scope_distance_chain(__m128i plane, __m128i center,
                                                                        uint32_t* first, uint32_t* second,
                                                                        uint32_t* third, uint32_t* distance) {
    __m128 target = scope_dot_chain(plane, center, first, second);
    *third = scope_bits(target);
    VIS_COMPARE_OPERATION("addss", target, VIS_LANE(plane, 3));
    *distance = scope_bits(target);
    return target;
}

static __attribute__((noinline, cold)) int scope_sphere_before_scalar(__m128i plane, __m128i center,
                                                                      VisibilityScalar radius) {
    VIS_COUNT(0);
    return vis_greater(0, spu_sf_add(scope_distance_scalar(plane, center), radius ^ 0x80000000u));
}

/* 1 when the plane is more than the radius before the center: 0 > distance - radius. */
static __attribute__((always_inline)) inline int scope_sphere_before(__m128i plane, __m128i center,
                                                                    VisibilityScalar radius) {
    uint32_t first, second, third, distance;
    __m128 target = scope_distance_chain(plane, center, &first, &second, &third, &distance);
    VIS_COMPARE_OPERATION("addss", target, scope_lane(vis_negate(radius)));
    const VisibilityScalar result = scope_bits(target);
    if (__builtin_expect(scope_declined(first) | scope_declined(second) | scope_declined(third) |
                         scope_declined(distance) | scope_declined(result), 0))
        return scope_sphere_before_scalar(plane, center, radius);
    VIS_COUNT(5);
    return vis_greater(0, result);
}

/* Four parallel plane distances or sphere-plane margins for comparisons with 0.
   Each intermediate lane vector is tested with spu_sf_fast_bad; any declined
   lane falls back to exact scalar SPU arithmetic. */
static __attribute__((noinline, cold)) __m128i scope_distance4_scalar(
    __m128i result, int bad, __m128i px, __m128i py, __m128i pz, __m128i pw,
    __m128i cx, __m128i cy, __m128i cz) {
    VIS_COUNT(0);
    VisibilityVector r = spu__sf_st(result), vx = spu__sf_st(px), vy = spu__sf_st(py),
                     vz = spu__sf_st(pz), vw = spu__sf_st(pw),
                     ax = spu__sf_st(cx), ay = spu__sf_st(cy), az = spu__sf_st(cz);
    for (int lane = 0; lane < 4; ++lane) {
        if (!(bad & (1 << lane))) continue;
        const uint32_t xy = spu_sf_madd(vy._u32[lane], ay._u32[lane],
                                        spu_sf_mul(vx._u32[lane], ax._u32[lane]), 0);
        const uint32_t dot = spu_sf_madd(vz._u32[lane], az._u32[lane], xy, 0);
        r._u32[lane] = spu_sf_add(dot, vw._u32[lane]);
    }
    return spu__sf_ld(r);
}

static __attribute__((always_inline)) inline __m128i scope_distance4_compare(
    __m128i px, __m128i py, __m128i pz, __m128i pw, __m128i cx, __m128i cy, __m128i cz) {
    __m128i first = px, second = py, third = pz;
    __asm__ __volatile__("mulps %[other], %[value]" : [value] "+x"(first) : [other] "x"(cx));
    __asm__ __volatile__("vfmadd213ps %[other], %[factor], %[value]"
                         : [value] "+x"(second) : [factor] "x"(cy), [other] "x"(first));
    __asm__ __volatile__("vfmadd213ps %[other], %[factor], %[value]"
                         : [value] "+x"(third) : [factor] "x"(cz), [other] "x"(second));
    __m128i distance = third;
    __asm__ __volatile__("addps %[other], %[value]" : [value] "+x"(distance) : [other] "x"(pw));
    const __m128i declined = _mm_or_si128(_mm_or_si128(spu_sf_fast_bad(first), spu_sf_fast_bad(second)),
                                          _mm_or_si128(spu_sf_fast_bad(third), spu_sf_fast_bad(distance)));
    const int bad = _mm_movemask_ps(_mm_castsi128_ps(declined));
    if (__builtin_expect(bad != 0, 0))
        return scope_distance4_scalar(distance, bad, px, py, pz, pw, cx, cy, cz);
    VIS_COUNT(1);
    return distance;
}

static __attribute__((noinline, cold)) __m128i scope_sphere4_scalar(
    __m128i result, int bad, __m128i px, __m128i py, __m128i pz, __m128i pw,
    __m128i cx, __m128i cy, __m128i cz, __m128i neg_radius) {
    VIS_COUNT(0);
    VisibilityVector r = spu__sf_st(result), vx = spu__sf_st(px), vy = spu__sf_st(py),
                     vz = spu__sf_st(pz), vw = spu__sf_st(pw),
                     ax = spu__sf_st(cx), ay = spu__sf_st(cy), az = spu__sf_st(cz),
                     nr = spu__sf_st(neg_radius);
    for (int lane = 0; lane < 4; ++lane) {
        if (!(bad & (1 << lane))) continue;
        const uint32_t xy = spu_sf_madd(vy._u32[lane], ay._u32[lane],
                                        spu_sf_mul(vx._u32[lane], ax._u32[lane]), 0);
        const uint32_t dot = spu_sf_madd(vz._u32[lane], az._u32[lane], xy, 0);
        r._u32[lane] = spu_sf_add(spu_sf_add(dot, vw._u32[lane]), nr._u32[lane]);
    }
    return spu__sf_ld(r);
}

static __attribute__((always_inline)) inline __m128i scope_sphere4_compare(
    __m128i px, __m128i py, __m128i pz, __m128i pw, __m128i cx, __m128i cy, __m128i cz,
    __m128i neg_radius) {
    __m128i first = px, second = py, third = pz;
    __asm__ __volatile__("mulps %[other], %[value]" : [value] "+x"(first) : [other] "x"(cx));
    __asm__ __volatile__("vfmadd213ps %[other], %[factor], %[value]"
                         : [value] "+x"(second) : [factor] "x"(cy), [other] "x"(first));
    __asm__ __volatile__("vfmadd213ps %[other], %[factor], %[value]"
                         : [value] "+x"(third) : [factor] "x"(cz), [other] "x"(second));
    __m128i distance = third;
    __asm__ __volatile__("addps %[other], %[value]" : [value] "+x"(distance) : [other] "x"(pw));
    __m128i margin = distance;
    __asm__ __volatile__("addps %[other], %[value]" : [value] "+x"(margin) : [other] "x"(neg_radius));
    const __m128i declined = _mm_or_si128(
        _mm_or_si128(spu_sf_fast_bad(first), spu_sf_fast_bad(second)),
        _mm_or_si128(_mm_or_si128(spu_sf_fast_bad(third), spu_sf_fast_bad(distance)),
                     spu_sf_fast_bad(margin)));
    const int bad = _mm_movemask_ps(_mm_castsi128_ps(declined));
    if (__builtin_expect(bad != 0, 0))
        return scope_sphere4_scalar(margin, bad, px, py, pz, pw, cx, cy, cz, neg_radius);
    VIS_COUNT(1);
    return margin;
}

static __attribute__((always_inline)) inline void scope_transpose4(
    __m128i v0, __m128i v1, __m128i v2, __m128i v3,
    __m128i* ox, __m128i* oy, __m128i* oz, __m128i* ow) {
    __m128 f0 = _mm_castsi128_ps(v0), f1 = _mm_castsi128_ps(v1);
    __m128 f2 = _mm_castsi128_ps(v2), f3 = _mm_castsi128_ps(v3);
    _MM_TRANSPOSE4_PS(f0, f1, f2, f3);
    *ox = _mm_castps_si128(f0);
    *oy = _mm_castps_si128(f1);
    *oz = _mm_castps_si128(f2);
    if (ow) *ow = _mm_castps_si128(f3);
}

static __attribute__((always_inline)) inline unsigned scope_ctz(unsigned mask) {
#if defined(_MSC_VER) && !defined(__clang__)
    unsigned long bit;
    _BitScanForward(&bit, mask);
    return (unsigned)bit;
#else
    return (unsigned)__builtin_ctz(mask);
#endif
}

enum { VIS_ADD_LANES, VIS_SUBTRACT_LANES, VIS_MULTIPLY_LANES, VIS_FUSED_LANES,
       VIS_NEGATIVE_FUSED_LANES };

/* The four lanes of one operation of spu_fa, spu_fs, spu_fm, spu_fma or
   spu_fnms. A lane that the result test declines goes to the per-lane helpers
   of the runtime. */
static __attribute__((noinline, cold)) __m128i scope_vector_fix(int operation, __m128i value, int bad,
                                                                __m128i a, __m128i b, __m128i c) {
    VIS_COUNT(0);
    switch (operation) {
        case VIS_ADD_LANES: return spu__fa_fix(value, bad, a, b);
        case VIS_SUBTRACT_LANES: return spu__fs_fix(value, bad, a, b);
        case VIS_MULTIPLY_LANES: return spu__fm_fix(value, bad, a, b);
        case VIS_FUSED_LANES: return spu__fma_fix(value, bad, a, b, c);
        default: return spu__fnms_fix(value, bad, a, b, c);
    }
}

static __attribute__((always_inline)) inline __m128i scope_vector_operation(int operation,
                                                                           __m128i value,
                                                                           __m128i a, __m128i b,
                                                                           __m128i c) {
    const int bad = _mm_movemask_ps(_mm_castsi128_ps(spu_sf_fast_bad(value)));
    if (__builtin_expect(bad != 0, 0)) return scope_vector_fix(operation, value, bad, a, b, c);
    VIS_COUNT(1);
    return value;
}

static __attribute__((always_inline)) inline __m128i scope_fa(__m128i a, __m128i b) {
    return scope_vector_operation(VIS_ADD_LANES, spu_sf_fast_add(a, b), a, b, b);
}

static __attribute__((always_inline)) inline __m128i scope_fs(__m128i a, __m128i b) {
    return scope_vector_operation(VIS_SUBTRACT_LANES, spu_sf_fast_sub(a, b), a, b, b);
}

static __attribute__((always_inline)) inline __m128i scope_fm(__m128i a, __m128i b) {
    return scope_vector_operation(VIS_MULTIPLY_LANES, spu_sf_fast_mul(a, b), a, b, b);
}

static __attribute__((always_inline)) inline __m128i scope_fma(__m128i a, __m128i b, __m128i c) {
    return scope_vector_operation(VIS_FUSED_LANES, spu_sf_fast_fma(a, b, c), a, b, c);
}

static __attribute__((always_inline)) inline __m128i scope_fnms(__m128i a, __m128i b, __m128i c) {
    return scope_vector_operation(VIS_NEGATIVE_FUSED_LANES, spu_sf_fast_fnma(a, b, c), a, b, c);
}

typedef struct { __m128i columns[4]; } ScopeMatrix;

static inline ScopeMatrix scope_matrix(const uint8_t* ls, unsigned address) {
    ScopeMatrix matrix;
    for (unsigned i = 0; i < 4; ++i) matrix.columns[i] = scope_vector(ls, address + 16 * i);
    return matrix;
}

static __attribute__((always_inline)) inline __m128i scope_transform(const ScopeMatrix* matrix,
                                                                    __m128i point) {
    return scope_fa(
        scope_fma(matrix->columns[2], _mm_castps_si128(VIS_LANE(point, 2)),
                  scope_fm(matrix->columns[0], _mm_castps_si128(VIS_LANE(point, 0)))),
        scope_fma(matrix->columns[3], _mm_castps_si128(VIS_LANE(point, 3)),
                  scope_fm(matrix->columns[1], _mm_castps_si128(VIS_LANE(point, 1)))));
}

/* Lane 0 of spu_frsqest, of spu_frest and of spu_fi. */
static inline VisibilityScalar scope_sqrt_estimate(VisibilityScalar value) {
    const uint32_t exponent = (value >> 23) & 0xffu;
    const uint32_t result_exponent = exponent ? 190u - (exponent + 1u) / 2u : 0xffu;
    return (result_exponent << 23) | (spu_frsqest_fraction_lut[(value >> 18) & 0x3fu] & 0x7fffffu);
}

static inline VisibilityScalar scope_reciprocal_estimate(VisibilityScalar value) {
    const uint32_t sign = value & 0x80000000u, exponent = (value >> 23) & 0xffu;
    if (!exponent) return sign | 0x7fffffffu;
    const uint32_t result_exponent = exponent >= 253u ? 0u : 253u - exponent;
    return sign | (result_exponent << 23) | (spu_frest_fraction_lut[(value >> 18) & 0x1fu] & 0x7fffffu);
}

static inline VisibilityScalar scope_refine(VisibilityScalar value, VisibilityScalar estimate) {
    const uint32_t exponent = (estimate >> 23) & 0xffu;
    if (!exponent) return 0;
    const uint32_t base = ((estimate >> 10) & 0x1fffu) << 19;
    const uint32_t product = (estimate & 0x3ffu) * (value & 0x7ffffu);
    const int small = product > base;
    const uint32_t difference = base - product, result_exponent = exponent - (unsigned)small;
    if (!result_exponent) return 0;
    return (estimate & 0x80000000u) | (result_exponent << 23) |
           ((difference >> (small ? 8 : 9)) & 0x7fffffu);
}

static __attribute__((always_inline)) inline VisibilityScalar scope_inverse(VisibilityScalar value) {
    return scope_refine(value, scope_reciprocal_estimate(value));
}

static __attribute__((always_inline)) inline VisibilityScalar scope_length(__m128i axis) {
    const VisibilityScalar squared_length = scope_dot(axis, axis);
    const VisibilityScalar reciprocal = scope_refine(squared_length, scope_sqrt_estimate(squared_length));
    const VisibilityScalar estimate = scope_mul(reciprocal, squared_length);
    const VisibilityScalar correction = scope_madd(reciprocal, estimate, pvs_refinement, 1);
    const VisibilityScalar scale = scope_madd(correction, scope_mul(estimate, 0x3f000000u), estimate, 0);
    return scope_mul(pvs_unit, scale);
}

typedef struct {
    unsigned address, plane_count, pack_count, loaded;
    unsigned pack_mask[5];
    __m128i planes[18];
    __m128i px[5], py[5], pz[5], pw[5];
} ScopeOccluder;

/* The parameters of one batch. The planes of an occluder load at the first use
   of the occluder in the batch. */
typedef struct {
    unsigned mode, fixed_lod, object_base, occluder_count;
    uint8_t size_enabled, depth_enabled, frustum_enabled;
    VisibilityScalar projection_scale, screen_weight, secondary_limit, size_limit;
    VisibilityScalar lod_high[12], lod_low[12], depth_limit[12];
    __m128i lod_plane, depth_plane;
    ScopeMatrix view, projection;
    __m128i screen_axis[2], cone_origin, cone_axis;
    VisibilityScalar cone_sine, cone_opening, cone_back_opening;
    __m128i frustum_planes[5];
    __m128i frustum_x, frustum_y, frustum_z, frustum_w;
    ScopeOccluder occluders[pvs_occluder_limit];
} ScopeBatch;

static void scope_load_batch(const uint8_t* ls, ScopeBatch* batch) {
    batch->mode = ls_word(ls, pvs_lod_mode);
    batch->fixed_lod = batch->mode < 17 ? 1u << (batch->mode + 15) : 0;
    batch->object_base = ls_word(ls, pvs_object_base);
    batch->size_enabled = ls[pvs_size_enabled];
    batch->depth_enabled = ls[pvs_depth_enabled];
    batch->frustum_enabled = ls[pvs_frustum_enabled];
    batch->projection_scale = ls_word(ls, pvs_projection_scale);
    batch->screen_weight = ls_word(ls, pvs_screen_weight);
    batch->secondary_limit = ls_word(ls, pvs_secondary_limit);
    batch->size_limit = ls_word(ls, pvs_size_limit);
    batch->lod_plane = scope_vector(ls, pvs_lod_plane);
    batch->depth_plane = scope_vector(ls, pvs_depth_plane);
    for (unsigned kind = 0; kind < 12; ++kind) {
        batch->lod_high[kind] = ls_word(ls, 0x165f0 + 4 * kind);
        batch->lod_low[kind] = ls_word(ls, 0x165c0 + 4 * kind);
        batch->depth_limit[kind] = ls_word(ls, 0x16500 + 4 * kind);
    }
    batch->view = scope_matrix(ls, 0x16ab0);
    batch->projection = scope_matrix(ls, 0x16a70);
    batch->screen_axis[0] = scope_vector(ls, 0x164a0);
    batch->screen_axis[1] = scope_vector(ls, 0x16490);
    batch->cone_origin = scope_vector(ls, 0x16960);
    batch->cone_axis = scope_vector(ls, 0x16970);
    const __m128i cone = scope_vector(ls, 0x16980);
    batch->cone_sine = ls_word(ls, 0x16990);
    batch->cone_opening = scope_mul(scope_bits(VIS_LANE(cone, 2)), scope_bits(VIS_LANE(cone, 2)));
    batch->cone_back_opening = scope_mul(scope_bits(VIS_LANE(cone, 3)), scope_bits(VIS_LANE(cone, 3)));
    for (unsigned i = 0; i < 5; ++i)
        batch->frustum_planes[i] = scope_vector(ls, pvs_frustum_planes + 16 * i);
    scope_transpose4(batch->frustum_planes[0], batch->frustum_planes[1],
                     batch->frustum_planes[2], batch->frustum_planes[3],
                     &batch->frustum_x, &batch->frustum_y, &batch->frustum_z, &batch->frustum_w);
    batch->occluder_count = ls[pvs_occlusion_enabled] ? ls_word(ls, pvs_occluder_count) : 0;
    for (unsigned i = 0; i < batch->occluder_count; ++i) {
        const unsigned index = ls_word(ls, pvs_occluder_indices + 4 * i);
        batch->occluders[i].address = pvs_occluders + 304 * index;
        batch->occluders[i].plane_count = ls_word(ls, pvs_occluders + 304 * index + 288);
        batch->occluders[i].loaded = 0;
    }
}

typedef struct {
    __m128i center;
    VisibilityScalar world_radius, object_radius;
} ScopeSphere;

static inline unsigned scope_lod(const ScopeBatch* batch, const ScopeSphere* sphere, unsigned kind) {
    if (batch->mode) return batch->fixed_lod;
    const VisibilityScalar depth = scope_distance(batch->lod_plane, sphere->center);
    if (!vis_greater(depth, 0)) return 0x10000;
    const VisibilityScalar inverse = scope_inverse(depth);
    const VisibilityScalar estimated = scope_mul(sphere->object_radius, inverse);
    const VisibilityScalar residual = scope_madd(estimated, depth, sphere->object_radius, 1);
    const VisibilityScalar scaled = scope_madd(residual, inverse, estimated, 0);
    const VisibilityScalar size = scope_mul(scope_mul(scaled, batch->projection_scale), 0x44870000u);
    if (vis_greater(size, batch->lod_high[kind])) return 0x10000;
    return vis_greater(size, batch->lod_low[kind]) ? 0x20000 : 0x40000;
}

/* Project the two endpoints of a sphere diameter into screen space. */
static inline __m128i scope_project(const ScopeMatrix* projection, __m128i center, __m128i axis,
                                    VisibilityScalar radius) {
    __m128i endpoint = scope_fma(axis, scope_splat(radius), center);
    VisibilityVector point = spu__sf_st(endpoint);
    point._u32[3] = pvs_unit;
    point = spu__sf_st(scope_transform(projection, spu__sf_ld(point)));
    const VisibilityScalar w = point._u32[3], inverse = scope_inverse(w);
    endpoint = scope_fm(spu__sf_ld(point), scope_splat(inverse));
    endpoint = scope_fma(endpoint, scope_splat(scope_madd(w, inverse, pvs_refinement, 1)), endpoint);
    point = spu__sf_st(endpoint);
    point._u32[2] = 0;
    return spu__sf_ld(point);
}

static int scope_projected_size_reject(const ScopeBatch* batch, const ScopeSphere* sphere,
                                       VisibilityScalar weight) {
    VisibilityVector point = spu__sf_st(sphere->center);
    point._u32[3] = pvs_unit;
    const __m128i center = scope_transform(&batch->view, spu__sf_ld(point));
    const __m128i a = scope_project(&batch->projection, center, batch->screen_axis[0], sphere->world_radius);
    const __m128i b = scope_project(&batch->projection, center, batch->screen_axis[1], sphere->world_radius);
    const __m128i diameter = scope_fs(a, b);
    const VisibilityScalar limit = scope_mul(weight, batch->screen_weight);
    return vis_greater(scope_mul(limit, limit), scope_dot(diameter, diameter));
}

static int scope_size_reject(const ScopeBatch* batch, const ScopeSphere* sphere, unsigned kind,
                             VisibilityScalar weight, VisibilityScalar* depth, int* omit_secondary) {
    if (!batch->size_enabled) return 0;
    if (!batch->depth_enabled) return scope_projected_size_reject(batch, sphere, weight);

    *depth = scope_distance(batch->depth_plane, sphere->center);
    const VisibilityScalar inverse = scope_inverse(*depth);
    const VisibilityScalar estimate = scope_mul(pvs_unit, inverse);
    const VisibilityScalar residual = scope_madd(estimate, *depth, pvs_unit, 1);
    const VisibilityScalar refined = scope_madd(residual, inverse, estimate, 0);
    const VisibilityScalar size = scope_mul(
        scope_mul(scope_mul(sphere->object_radius, refined), batch->projection_scale), 0x44870000u);
    const VisibilityScalar limit = batch->depth_limit[kind];
    if (vis_greater(*depth, 0)) {
        const VisibilityScalar relative_radius = scope_mul(sphere->world_radius, refined);
        *omit_secondary = vis_greater(limit, size) || vis_greater(batch->secondary_limit, relative_radius);
        return vis_greater(scope_mul(weight, batch->size_limit), relative_radius);
    }
    const int reject = !vis_greater(*depth, vis_negate(sphere->world_radius));
    *omit_secondary = reject || vis_greater(limit, vis_negate(size));
    return reject;
}

static __attribute__((always_inline)) inline int scope_frustum_sphere_reject(const ScopeBatch* batch,
                                                                            const ScopeSphere* sphere) {
    const VisibilityScalar radius = sphere->world_radius;
    const VisibilityScalar cap = scope_mul(radius, batch->cone_sine);
    const __m128i expanded_origin = scope_fnms(batch->cone_axis, scope_splat(cap), batch->cone_origin);
    const __m128i center = sphere->center, axis = batch->cone_axis;
    __m128i offset = scope_fs(center, expanded_origin);
    VisibilityScalar projection = scope_dot(axis, offset);
    if (!vis_greater(projection, 0) ||
        vis_greater(scope_mul(batch->cone_opening, scope_dot(offset, offset)),
                    scope_mul(projection, projection)))
        return 1;

    offset = scope_fs(center, batch->cone_origin);
    projection = vis_negate(scope_dot(axis, offset));
    const VisibilityScalar distance_squared = scope_dot(offset, offset);
    if (vis_greater(projection, 0) &&
        !vis_greater(scope_mul(batch->cone_back_opening, distance_squared), scope_mul(projection, projection)) &&
        vis_greater(distance_squared, scope_mul(radius, radius)))
        return 1;

    const __m128i sx = _mm_castps_si128(VIS_LANE(center, 0));
    const __m128i sy = _mm_castps_si128(VIS_LANE(center, 1));
    const __m128i sz = _mm_castps_si128(VIS_LANE(center, 2));
    const __m128i neg_radius = scope_splat(vis_negate(radius));
    const __m128i margin4 = scope_sphere4_compare(
        batch->frustum_x, batch->frustum_y, batch->frustum_z, batch->frustum_w,
        sx, sy, sz, neg_radius);
    if (_mm_movemask_ps(_mm_cmplt_ps(_mm_castsi128_ps(margin4), _mm_setzero_ps())) != 0xf)
        return 1;
    return !scope_sphere_before(batch->frustum_planes[4], center, radius);
}

typedef struct {
    const ScopeMatrix* matrix;
    const uint8_t* ls;
    unsigned address;
    int ready;
    __m128i cx[2], cy[2], cz[2];
} ScopeBoxCache;

static void scope_make_corners(ScopeBoxCache* box) {
    if (box->ready) return;
    ScopeMatrix local = scope_matrix(box->ls, box->address);
    VisibilityVector center_word = spu__sf_st(local.columns[0]);
    center_word._u32[3] = pvs_unit;
    local.columns[0] = spu__sf_ld(center_word);
    const __m128i center = scope_transform(box->matrix, local.columns[0]);
    __m128i extent[3];
    for (unsigned i = 0; i < 3; ++i) {
        const VisibilityVector axis = spu__sf_st(local.columns[i + 1]);
        __m128i scaled = scope_fm(local.columns[i + 1], scope_splat(axis._u32[3]));
        scaled = _mm_and_si128(scaled, _mm_set_epi32(0, -1, -1, -1));
        const __m128i direction = scope_transform(box->matrix, scaled);
        const VisibilityScalar length = scope_length(direction), inverse = scope_inverse(length);
        const VisibilityScalar error = scope_madd(length, inverse, pvs_refinement, 1);
        const __m128i unit = scope_fm(direction, scope_splat(inverse));
        extent[i] = scope_fm(scope_fma(unit, scope_splat(error), unit), scope_splat(length));
    }
    const __m128i lower = scope_fs(center, extent[0]), upper = scope_fa(center, extent[0]);
    const __m128i diagonal = scope_fa(extent[1], extent[2]);
    const __m128i difference = scope_fs(extent[2], extent[1]);
    scope_transpose4(scope_fa(upper, diagonal), scope_fa(lower, diagonal),
                     scope_fa(upper, difference), scope_fa(lower, difference),
                     &box->cx[0], &box->cy[0], &box->cz[0], NULL);
    scope_transpose4(scope_fs(upper, difference), scope_fs(lower, difference),
                     scope_fs(upper, diagonal), scope_fs(lower, diagonal),
                     &box->cx[1], &box->cy[1], &box->cz[1], NULL);
    box->ready = 1;
}

static int scope_frustum_box_reject(const ScopeBatch* batch, ScopeBoxCache* box) {
    scope_make_corners(box);
    const __m128 zero = _mm_setzero_ps();
    for (unsigned i = 0; i < 5; ++i) {
        const __m128i px = _mm_castps_si128(VIS_LANE(batch->frustum_planes[i], 0));
        const __m128i py = _mm_castps_si128(VIS_LANE(batch->frustum_planes[i], 1));
        const __m128i pz = _mm_castps_si128(VIS_LANE(batch->frustum_planes[i], 2));
        const __m128i pw = _mm_castps_si128(VIS_LANE(batch->frustum_planes[i], 3));
        const __m128i d0 = scope_distance4_compare(px, py, pz, pw, box->cx[0], box->cy[0], box->cz[0]);
        if (_mm_movemask_ps(_mm_cmpgt_ps(_mm_castsi128_ps(d0), zero)) != 0xf) continue;
        const __m128i d1 = scope_distance4_compare(px, py, pz, pw, box->cx[1], box->cy[1], box->cz[1]);
        if (_mm_movemask_ps(_mm_cmpgt_ps(_mm_castsi128_ps(d1), zero)) == 0xf) return 1;
    }
    return 0;
}

/* 1 when no corner of the box is before the plane. */
static __attribute__((always_inline)) inline int scope_box_inside(__m128i plane, const ScopeBoxCache* box) {
    const __m128 zero = _mm_setzero_ps();
    const __m128i px = _mm_castps_si128(VIS_LANE(plane, 0));
    const __m128i py = _mm_castps_si128(VIS_LANE(plane, 1));
    const __m128i pz = _mm_castps_si128(VIS_LANE(plane, 2));
    const __m128i pw = _mm_castps_si128(VIS_LANE(plane, 3));
    const __m128i d0 = scope_distance4_compare(px, py, pz, pw, box->cx[0], box->cy[0], box->cz[0]);
    if (_mm_movemask_ps(_mm_cmplt_ps(_mm_castsi128_ps(d0), zero)) != 0) return 0;
    const __m128i d1 = scope_distance4_compare(px, py, pz, pw, box->cx[1], box->cy[1], box->cz[1]);
    return _mm_movemask_ps(_mm_cmplt_ps(_mm_castsi128_ps(d1), zero)) == 0;
}

static void scope_load_occluder(ScopeOccluder* occluder, const uint8_t* ls) {
    const unsigned pc = occluder->plane_count;
    for (unsigned j = 0; j < pc; ++j)
        occluder->planes[j] = scope_vector(ls, occluder->address + 16 * j);
    const unsigned groups = (pc + 3u) >> 2;
    occluder->pack_count = groups;
    for (unsigned g = 0; g < groups; ++g) {
        const unsigned base = g * 4u;
        const unsigned remaining = pc - base;
        const __m128i zero = _mm_setzero_si128();
        const __m128i p0 = occluder->planes[base];
        const __m128i p1 = remaining > 1 ? occluder->planes[base + 1] : zero;
        const __m128i p2 = remaining > 2 ? occluder->planes[base + 2] : zero;
        const __m128i p3 = remaining > 3 ? occluder->planes[base + 3] : zero;
        scope_transpose4(p0, p1, p2, p3,
                         &occluder->px[g], &occluder->py[g], &occluder->pz[g], &occluder->pw[g]);
        occluder->pack_mask[g] = remaining >= 4 ? 0xfu : ((1u << remaining) - 1u);
    }
    occluder->loaded = 1;
}

static int scope_occluded(ScopeBatch* batch, const ScopeSphere* sphere, ScopeBoxCache* box) {
    const unsigned count = batch->occluder_count;
    if (!count) return 0;
    const __m128 zero = _mm_setzero_ps();
    const __m128i sx = _mm_castps_si128(VIS_LANE(sphere->center, 0));
    const __m128i sy = _mm_castps_si128(VIS_LANE(sphere->center, 1));
    const __m128i sz = _mm_castps_si128(VIS_LANE(sphere->center, 2));
    const __m128i neg_radius = scope_splat(vis_negate(sphere->world_radius));
    for (unsigned i = 0; i < count; ++i) {
        ScopeOccluder* occluder = &batch->occluders[i];
        if (!occluder->loaded) scope_load_occluder(occluder, box->ls);
        const unsigned pc = occluder->plane_count;
        unsigned j = pc;
        for (unsigned g = 0; g < occluder->pack_count; ++g) {
            const __m128i m4 = scope_sphere4_compare(
                occluder->px[g], occluder->py[g], occluder->pz[g], occluder->pw[g],
                sx, sy, sz, neg_radius);
            const unsigned fail =
                (unsigned)_mm_movemask_ps(_mm_cmplt_ps(_mm_castsi128_ps(m4), zero)) & occluder->pack_mask[g];
            if (fail) { j = g * 4u + scope_ctz(fail); break; }
        }
        if (j == pc) return 1;
        scope_make_corners(box);
        /* All planes must hold. The plane that failed the sphere test fails the
           box test most often, so it goes first. */
        if (!scope_box_inside(occluder->planes[j], box)) continue;
        unsigned k = 0;
        for (; k < pc; ++k) {
            if (k == j) continue;
            if (!scope_box_inside(occluder->planes[k], box)) break;
        }
        if (k == pc) return 1;
    }
    return 0;
}

/* A list counter of the local store: one word per lane. */
typedef struct { uint32_t lane[4]; } ScopeCounter;

static inline void scope_load_counter(ScopeCounter* counter, const uint8_t* ls, unsigned address) {
    for (unsigned lane = 0; lane < 4; ++lane) counter->lane[lane] = ls_word(ls, address + 4 * lane);
}

static inline void scope_store_counter(uint8_t* ls, unsigned address, const ScopeCounter* counter) {
    for (unsigned lane = 0; lane < 4; ++lane)
        store_ls_word(ls, address + 4 * lane, counter->lane[lane]);
}

/* The index of lane 0. All four lanes count one step. */
static __attribute__((always_inline)) inline unsigned scope_take(ScopeCounter* counter) {
    const unsigned index = counter->lane[0];
    for (unsigned lane = 0; lane < 4; ++lane) ++counter->lane[lane];
    return index;
}

/* The counters and the five statistic words. The scope path holds them in
   registers and writes them before a publication and at the end of the batch. */
typedef struct {
    ScopeCounter primary, secondary, auxiliary, special;
    VisibilityScalar statistic[5];
} ScopeOutputs;

static void scope_load_outputs(const uint8_t* ls, unsigned stats, ScopeOutputs* outputs) {
    scope_load_counter(&outputs->primary, ls, pvs_primary_count);
    scope_load_counter(&outputs->secondary, ls, pvs_secondary_count);
    scope_load_counter(&outputs->auxiliary, ls, pvs_auxiliary_count);
    scope_load_counter(&outputs->special, ls, pvs_special_count);
    for (unsigned i = 0; i < 5; ++i) outputs->statistic[i] = ls_word(ls, stats + 4 * i);
}

static void scope_store_outputs(uint8_t* ls, unsigned stats, const ScopeOutputs* outputs) {
    scope_store_counter(ls, pvs_primary_count, &outputs->primary);
    scope_store_counter(ls, pvs_secondary_count, &outputs->secondary);
    scope_store_counter(ls, pvs_auxiliary_count, &outputs->auxiliary);
    scope_store_counter(ls, pvs_special_count, &outputs->special);
    for (unsigned i = 0; i < 5; ++i) store_ls_word(ls, stats + 4 * i, outputs->statistic[i]);
}

static int classify_scope(uint8_t* ls, unsigned count, uint32_t output_high,
                          MotorstormVisibilityPublish publish, void* publication,
                          const VisibilityRange* ranges) {
    VIS_COUNT_SCOPE();
    ScopeBatch batch;
    scope_load_batch(ls, &batch);
    const unsigned stats = ranges[4].address, primary = ranges[5].address;
    const unsigned secondary = ranges[6].address, auxiliary = ranges[7].address;
    ScopeOutputs outputs;
    scope_load_outputs(ls, stats, &outputs);
    VisibilityScalar depth = 0;
    int omit_secondary = 0;
    for (unsigned i = 0; i < count; ++i) {
        const unsigned address = ranges[0].address + 20 * i, flags = ls_word(ls, address + 12);
        if (!(flags & 1)) continue;
        const unsigned type = ls_word(ls, address + 8), kind = type & 0xffff;
        const ScopeMatrix matrix = scope_matrix(ls, ranges[1].address + 64 * i);
        const VisibilityScalar scale = scope_length(matrix.columns[2]);
        VisibilityVector center = spu__sf_st(scope_vector(ls, ranges[2].address + 16 * i));
        const VisibilityScalar world_radius = scope_mul(center._u32[3], scale);
        center._u32[3] = pvs_unit;
        const ScopeSphere classified = {scope_transform(&matrix, spu__sf_ld(center)), world_radius,
                                        scope_mul(ls_word(ls, address), scale)};
        store_ls_word(ls, address, classified.object_radius);
        if (!(type & scope_lod(&batch, &classified, kind)) ||
            scope_size_reject(&batch, &classified, kind, ls_word(ls, address + 4), &depth,
                              &omit_secondary)) {
            ++outputs.statistic[2];
            continue;
        }
        ScopeBoxCache box = {.matrix = &matrix, .ls = ls, .address = ranges[3].address + 64 * i};
        if (batch.frustum_enabled &&
            (scope_frustum_sphere_reject(&batch, &classified) || scope_frustum_box_reject(&batch, &box))) {
            ++outputs.statistic[1];
            continue;
        }
        if (batch.occluder_count && scope_occluded(&batch, &classified, &box)) {
            ++outputs.statistic[0];
            continue;
        }
        ++outputs.statistic[3];
        const unsigned id = batch.object_base + i;
        if (auxiliary && flags >> 1) {
            if (outputs.auxiliary.lane[0] < 2048) {
                const unsigned index = scope_take(&outputs.auxiliary);
                store_ls_word(ls, auxiliary + 4 * index, id);
                store_ls_word(ls, pvs_auxiliary_depth + 4 * index, depth);
            }
            if ((flags >> 1) == 2) {
                const unsigned index = scope_take(&outputs.special);
                store_ls_word(ls, pvs_special_list + 4 * index, id);
            }
        } else {
            const unsigned index = scope_take(&outputs.primary);
            store_ls_word(ls, primary + 4 * index, id);
            ++outputs.statistic[4];
        }
        if (secondary && !omit_secondary) {
            const unsigned index = scope_take(&outputs.secondary);
            store_ls_word(ls, secondary + 4 * index, id);
            store_ls_word(ls, pvs_secondary_depth + 4 * index, depth);
        }
        if (outputs.primary.lane[0] == 4096) {
            scope_store_outputs(ls, stats, &outputs);
            const uint32_t index = ls_word(ls, pvs_flush_index);
            const MotorstormVisibilityFlush flush = {
                primary, output_high, ls_word(ls, pvs_output_destination) + (index << 14),
                ls_word(ls, pvs_output_tag) & 31, ls + primary
            };
            publish(&flush, publication);
            vis_flushed(ls);
            return classify_plain(ls, i + 1, count, output_high, publish, publication, ranges, depth,
                                  omit_secondary);
        }
    }
    scope_store_outputs(ls, stats, &outputs);
    return 1;
}
#endif

int motorstorm_us_visibility_classify(uint8_t* ls, unsigned count, uint32_t output_high,
                                     MotorstormVisibilityPublish publish, void* publication) {
    if (!count) return 1;
    VisibilityRange ranges[8];
    if (!vis_layout(ls, count, publish != NULL, ranges)) return 0;
#if SPU_SF_FAST
    if (g_spu_sf_simd_scope == 2 && spu_sf_in_held_spu_mode())
        return classify_scope(ls, count, output_high, publish, publication, ranges) ? 2 : 0;
#endif
    return classify_plain(ls, 0, count, output_high, publish, publication, ranges, 0, 0);
}


static int occluder_input(unsigned address, unsigned bytes, unsigned temporary) {
    return address >= 0x27010 && !(address & 15) && address <= 0x40000 &&
           bytes <= 0x40000 - address &&
           (address >= temporary + 16 || address + bytes <= temporary);
}

int motorstorm_us_visibility_occluder_supported(const uint8_t* ls, unsigned index,
                                               unsigned temporary_normal) {
    if (!ls || index >= 144 || (temporary_normal & 15) || temporary_normal < 0x27010 ||
        temporary_normal > 0x40000 - 16 || ls_word(ls, 0x166c0) != pvs_occluders ||
        index >= ls_word(ls, 0x166b0)) return 0;
    const unsigned records = ls_word(ls, 0x166a0);
    if (!occluder_input(records, (index + 1) * 28, temporary_normal)) return 0;
    const unsigned record = records + index * 28;
    const unsigned faces = ls_word(ls, record), edges = ls_word(ls, record + 4);
    const unsigned vertices = ls_word(ls, record + 8);
    // Eighteen planes fit before the existing output record's metadata.
    // Retain larger edge lists in the original implementation.
    if (faces > 15 || edges > 17 || vertices > 0x40000 / 16) return 0;
    const unsigned face_edges = ls_word(ls, 0x16710), edge_vertices = ls_word(ls, 0x16700);
    if (!occluder_input(face_edges, faces * 12, temporary_normal) ||
        !occluder_input(edge_vertices, edges * 8, temporary_normal) ||
        !occluder_input(ls_word(ls, 0x166f0), faces * 16, temporary_normal) ||
        !occluder_input(ls_word(ls, 0x166e0), vertices * 16, temporary_normal)) return 0;
    for (unsigned edge = 0; edge < edges; ++edge)
        if (ls_word(ls, edge_vertices + edge * 8) >= vertices ||
            ls_word(ls, edge_vertices + edge * 8 + 4) >= vertices) return 0;
    for (unsigned face = 0; face < faces; ++face)
        for (unsigned corner = 0; corner < 3; ++corner)
            if (ls_word(ls, face_edges + face * 12 + corner * 4) >= edges) return 0;
    return 1;
}

static void vis_store_vector(uint8_t* ls, unsigned address, VisibilityVector value) {
    for (unsigned lane = 0; lane < 4; ++lane)
        store_ls_word(ls, address + lane * 4, value._u32[lane]);
}

static VisibilityVector occluder_unit(VisibilityVector normal) {
    const VisibilityVector length = spu_splat_u32(vis_dot(normal, normal));
    const VisibilityVector inverse = spu_fi(length, spu_frsqest(length));
    const VisibilityVector half = spu_fm(inverse, spu_splat_u32(0x3f000000));
    const VisibilityVector residual = spu_fnms(inverse, spu_fm(inverse, length),
                                              spu_splat_u32(pvs_refinement));
    const VisibilityVector scale = spu_fma(residual, half, inverse);
    const uint32_t fourth = normal._u32[3];
    normal = spu_fm(normal, scale);
    normal._u32[3] = fourth;
    return normal;
}

static VisibilityVector occluder_plane(VisibilityVector normal, VisibilityVector point) {
    normal._u32[3] = vis_negate(vis_dot(normal, point));
    return normal;
}

int motorstorm_us_visibility_occluder(uint8_t* ls, unsigned index,
                                     unsigned temporary_normal) {
    if (!motorstorm_us_visibility_occluder_supported(ls, index, temporary_normal)) return 0;
    const unsigned record = ls_word(ls, 0x166a0) + index * 28;
    const unsigned face_count = ls_word(ls, record), edge_count = ls_word(ls, record + 4);
    const unsigned face_edges = ls_word(ls, 0x16710), edges = ls_word(ls, 0x16700);
    const unsigned vertices = ls_word(ls, 0x166e0), normals = ls_word(ls, 0x166f0);
    const VisibilityVector origin = vis_vector(ls, 0x16680);
    VisibilityVector accumulated = spu_splat_u32(0), planes[18], last_edge_normal;
    VisibilityVector farthest = vis_vector(ls, 0x16730);
    VisibilityScalar orientation = pvs_unit, farthest_squared = 0;
    uint8_t enabled[32] = {0};
    const VisibilityVector sentinel = spu_and(vis_vector(ls, 0x16750), spu_fsmbi(1));
    vis_store_vector(enabled, 16, sentinel);
    unsigned plane_count = 0, edge_planes = 0;
    // Shared triangle edges cancel, leaving the polygon boundary. Preserve
    // the original face order, orientation selection and fused accumulation.
    for (unsigned face = 0; face < face_count; ++face) {
        const VisibilityVector normal = vis_vector(ls, normals + face * 16);
        const unsigned first_edge = ls_word(ls, face_edges + face * 12);
        const unsigned vertex = ls_word(ls, edges + first_edge * 8);
        const VisibilityVector relative = spu_fs(vis_vector(ls, vertices + vertex * 16), origin);
        if (vis_greater(0, vis_dot(relative, normal))) orientation = 0xbf800000;
        accumulated = spu_fma(normal, spu_splat_u32(orientation), accumulated);
        for (unsigned corner = 0; corner < 3; ++corner)
            enabled[ls_word(ls, face_edges + face * 12 + corner * 4)] ^= 1;
    }
    for (unsigned edge = 0; edge < edge_count; ++edge) {
        if (!enabled[edge]) continue;
        const unsigned first = ls_word(ls, edges + edge * 8);
        const unsigned second = ls_word(ls, edges + edge * 8 + 4);
        const VisibilityVector point_a = vis_vector(ls, vertices + first * 16);
        const VisibilityVector point_b = vis_vector(ls, vertices + second * 16);
        const VisibilityVector a = spu_fs(point_a, origin), b = spu_fs(point_b, origin);
        VisibilityVector cross = spu_splat_u32(0);
        for (unsigned lane = 0; lane < 3; ++lane) {
            const unsigned y = (lane + 1) % 3, z = (lane + 2) % 3;
            cross._u32[lane] = vis_residual(a._u32[z], b._u32[y],
                                           vis_mul(a._u32[y], b._u32[z]));
        }
        cross = spu_fm(cross, spu_splat_u32(orientation));
        last_edge_normal = occluder_unit(cross);
        planes[plane_count++] = occluder_plane(last_edge_normal, origin);
        ++edge_planes;
        const VisibilityScalar length_a = vis_dot(a, a), length_b = vis_dot(b, b);
        const int choose_a = vis_greater(length_a, length_b);
        const VisibilityScalar length = choose_a ? length_a : length_b;
        if (vis_greater(length, farthest_squared)) {
            farthest_squared = length;
            farthest = choose_a ? point_a : point_b;
        }
    }
    const VisibilityVector normal = occluder_unit(accumulated);
    planes[plane_count++] = occluder_plane(normal, farthest);
    // All inputs have been validated and consumed before the first write.
    const unsigned output = pvs_occluders + index * 304;
    for (unsigned plane = 0; plane < plane_count; ++plane)
        vis_store_vector(ls, output + plane * 16, planes[plane]);
    store_ls_word(ls, output + 0x120, plane_count);
    vis_store_vector(ls, 0x16580, spu_splat_u32(orientation));
    vis_store_vector(ls, 0x16720, normal);
    if (edge_planes) {
        vis_store_vector(ls, 0x16730, farthest);
        vis_store_vector(ls, temporary_normal, last_edge_normal);
    }
    memcpy(ls + 0x16740, enabled, sizeof(enabled));
    vis_store_vector(ls, 0x16760, spu_splat_u32(plane_count));
    vis_store_vector(ls, 0x16770, spu_splat_u32(face_count));
    for (unsigned face = 0; face < face_count; ++face)
        store_ls_word(ls, 0x16780 + face * 4, face);
    return 1;
}
