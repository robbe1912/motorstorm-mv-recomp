/* Parity tests and interleaved A/B micro-benchmark for
 * motorstorm_approx_us_visibility_classify versus exact
 * motorstorm_us_visibility_classify. */
#if !defined(_WIN32) && !defined(_POSIX_C_SOURCE)
#define _POSIX_C_SOURCE 200809L
#endif

#include "visibility_batch.h"
#include "approx/visibility_batch_fast.h"
#include "spu_float_simd.h"

#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#else
#include <time.h>
#endif

enum {
    LS_SIZE = 256 * 1024,
    LS_FLUSH_INDEX = 0x167c0,
    LS_OUTPUT_TAG = 0x167d0,
    LS_OUTPUT_DEST = 0x16854,
    LS_PRIMARY_COUNT = 0x16870,
    LS_STATS_PTR = 0x16880,
    LS_SECONDARY_PTR = 0x16890,
    LS_AUXILIARY_PTR = 0x168a0,
    LS_PRIMARY_PTR = 0x168b0,
    LS_LOD_MODE = 0x168c0,
    LS_SCREEN_WEIGHT = 0x16900,
    LS_SIZE_ENABLED = 0x16910,
    LS_FRUSTUM_ENABLED = 0x16920,
    LS_OCCLUSION_ENABLED = 0x16930,
    LS_LOD_PLANE = 0x16940,
    LS_PROJ_SCALE = 0x16950,
    LS_FRUSTUM_ORIGIN = 0x16960,
    LS_FRUSTUM_AXIS = 0x16970,
    LS_FRUSTUM_CONE = 0x16980,
    LS_FRUSTUM_CAP = 0x16990,
    LS_FRUSTUM_PLANES = 0x169a0,
    LS_DEPTH_PLANE = 0x169f0,
    LS_SECONDARY_LIMIT = 0x16a00,
    LS_SIZE_LIMIT = 0x16a10,
    LS_DEPTH_ENABLED = 0x16a20,
    LS_PROJ_MATRIX = 0x16a70,
    LS_VIEW_MATRIX = 0x16ab0,
    LS_PROJ_AXIS_B = 0x16490,
    LS_PROJ_AXIS_A = 0x164a0,
    LS_SIZE_KIND = 0x16500,
    LS_LOD2_KIND = 0x165c0,
    LS_LOD1_KIND = 0x165f0,
    LS_RECORDS_PTR = 0x16b30,
    LS_BOXES_PTR = 0x16b40,
    LS_SPHERES_PTR = 0x16b50,
    LS_MATRICES_PTR = 0x16b60,
    LS_SPECIAL_COUNT = 0x16bb0,
    LS_SPECIAL_LIST = 0x16bc0,
    LS_SECONDARY_COUNT = 0x17bc0,
    LS_AUXILIARY_COUNT = 0x17bd0,
    LS_SECONDARY_DEPTH = 0x17be0,
    LS_AUXILIARY_DEPTH = 0x19be0,
    LS_OCCLUDERS = 0x1bbe0,
    LS_OCCLUDER_COUNT = 0x266e0,
    LS_OCCLUDER_INDICES = 0x266f0,
    LS_OBJECT_BASE = 0x27000,

    /* Default non-overlapping span layout inside [0x28930, 0x3b000). */
    ADDR_STATS = 0x28940,
    ADDR_RECORDS = 0x28980,    /* up to 256 * 20 = 5120 = 0x1400 -> 0x29d80 */
    ADDR_SPHERES = 0x29e00,    /* up to 256 * 16 = 4096 = 0x1000 -> 0x2ae00 */
    ADDR_BOXES = 0x2ae00,      /* up to 256 * 64 = 16384 = 0x4000 -> 0x2ee00 */
    ADDR_MATRICES = 0x2ee00,   /* up to 256 * 64 = 16384 = 0x4000 -> 0x32e00 */
    ADDR_PRIMARY = 0x33000,    /* 16384 = 0x4000 -> 0x37000 */
    ADDR_SECONDARY = 0x37000,  /* 8192 = 0x2000 -> 0x39000 */
    ADDR_AUXILIARY = 0x39000   /* 8192 = 0x2000 -> 0x3b000 */
};

static uint32_t g_rng = 0x13579bdfu;

static uint32_t rng_u32(void) {
    uint32_t x = g_rng;
    x ^= x << 13;
    x ^= x >> 17;
    x ^= x << 5;
    g_rng = x;
    return x;
}

static float rng_range(float lo, float hi) {
    const float u = (float)(rng_u32() & 0x00ffffffu) / (float)0x01000000u;
    return lo + (hi - lo) * u;
}

static double now_seconds(void) {
#ifdef _WIN32
    static LARGE_INTEGER freq;
    static int init = 0;
    LARGE_INTEGER counter;
    if (!init) {
        QueryPerformanceFrequency(&freq);
        init = 1;
    }
    QueryPerformanceCounter(&counter);
    return (double)counter.QuadPart / (double)freq.QuadPart;
#else
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (double)ts.tv_sec + (double)ts.tv_nsec * 1e-9;
#endif
}

static uint32_t f2u(float f) {
    uint32_t u;
    memcpy(&u, &f, 4);
    return u;
}

static float u2f(uint32_t u) {
    float f;
    memcpy(&f, &u, 4);
    return f;
}

static uint32_t rd_be32(const uint8_t* ls, unsigned addr) {
    return ((uint32_t)ls[addr] << 24) | ((uint32_t)ls[addr + 1] << 16) |
           ((uint32_t)ls[addr + 2] << 8) | (uint32_t)ls[addr + 3];
}

static void wr_be32(uint8_t* ls, unsigned addr, uint32_t v) {
    ls[addr] = (uint8_t)(v >> 24);
    ls[addr + 1] = (uint8_t)(v >> 16);
    ls[addr + 2] = (uint8_t)(v >> 8);
    ls[addr + 3] = (uint8_t)v;
}

static void wr_f32(uint8_t* ls, unsigned addr, float f) {
    wr_be32(ls, addr, f2u(f));
}

static void wr_vec4(uint8_t* ls, unsigned addr, float x, float y, float z, float w) {
    wr_f32(ls, addr, x);
    wr_f32(ls, addr + 4, y);
    wr_f32(ls, addr + 8, z);
    wr_f32(ls, addr + 12, w);
}

static void wr_mat_identity(uint8_t* ls, unsigned addr, float tx, float ty, float tz, float scale) {
    wr_vec4(ls, addr, scale, 0.0f, 0.0f, 0.0f);
    wr_vec4(ls, addr + 16, 0.0f, scale, 0.0f, 0.0f);
    wr_vec4(ls, addr + 32, 0.0f, 0.0f, scale, 0.0f);
    wr_vec4(ls, addr + 48, tx, ty, tz, 1.0f);
}

static void wr_box_local(uint8_t* ls, unsigned addr,
                         float cx, float cy, float cz,
                         float hx, float hy, float hz) {
    wr_vec4(ls, addr, cx, cy, cz, 1.0f);
    wr_vec4(ls, addr + 16, 1.0f, 0.0f, 0.0f, hx);
    wr_vec4(ls, addr + 32, 0.0f, 1.0f, 0.0f, hy);
    wr_vec4(ls, addr + 48, 0.0f, 0.0f, 1.0f, hz);
}

static void wr_object(uint8_t* ls, unsigned idx,
                      float obj_radius, float weight, unsigned type_word, unsigned flags,
                      float tx, float ty, float tz, float scale,
                      float sx, float sy, float sz, float sr,
                      float bx, float by, float bz, float hx, float hy, float hz) {
    const unsigned rec = ADDR_RECORDS + 20 * idx;
    wr_f32(ls, rec, obj_radius);
    wr_f32(ls, rec + 4, weight);
    wr_be32(ls, rec + 8, type_word);
    wr_be32(ls, rec + 12, flags);
    wr_be32(ls, rec + 16, 0);
    wr_mat_identity(ls, ADDR_MATRICES + 64 * idx, tx, ty, tz, scale);
    wr_vec4(ls, ADDR_SPHERES + 16 * idx, sx, sy, sz, sr);
    wr_box_local(ls, ADDR_BOXES + 64 * idx, bx, by, bz, hx, hy, hz);
}

static void wr_occluder_box(uint8_t* ls, unsigned slot,
                            float xmin, float xmax,
                            float ymin, float ymax,
                            float zmin, float zmax,
                            unsigned extra_planes) {
    const unsigned base = LS_OCCLUDERS + 304 * slot;
    /* Plane convention in vis_occluded: a point is INSIDE the occluder when
     * plane_dist >= 0 for EVERY plane. */
    wr_vec4(ls, base + 0 * 16,  1.0f,  0.0f,  0.0f, -xmin);
    wr_vec4(ls, base + 1 * 16, -1.0f,  0.0f,  0.0f,  xmax);
    wr_vec4(ls, base + 2 * 16,  0.0f,  1.0f,  0.0f, -ymin);
    wr_vec4(ls, base + 3 * 16,  0.0f, -1.0f,  0.0f,  ymax);
    wr_vec4(ls, base + 4 * 16,  0.0f,  0.0f,  1.0f, -zmin);
    wr_vec4(ls, base + 5 * 16,  0.0f,  0.0f, -1.0f,  zmax);
    unsigned count = 6;
    const float inv_s2 = 0.70710678f;
    for (unsigned e = 0; e < extra_planes && count < 18; ++e) {
        const float cx = 0.5f * (xmin + xmax);
        const float cy = 0.5f * (ymin + ymax);
        const float cz = 0.5f * (zmin + zmax);
        const float r = 0.5f * ((xmax - xmin) + (ymax - ymin) + (zmax - zmin)) + 5.0f;
        const float sx = (e & 1) ? inv_s2 : -inv_s2;
        const float sy = (e & 2) ? inv_s2 : -inv_s2;
        const float sz = (e & 4) ? 0.5f : -0.5f;
        const float d = -(sx * cx + sy * cy + sz * cz) + r;
        wr_vec4(ls, base + count * 16, sx, sy, sz, d);
        ++count;
    }
    wr_be32(ls, base + 288, count);
}

static void init_scene(uint8_t* ls) {
    memset(ls, 0, LS_SIZE);
    wr_be32(ls, LS_RECORDS_PTR, ADDR_RECORDS);
    wr_be32(ls, LS_MATRICES_PTR, ADDR_MATRICES);
    wr_be32(ls, LS_SPHERES_PTR, ADDR_SPHERES);
    wr_be32(ls, LS_BOXES_PTR, ADDR_BOXES);
    wr_be32(ls, LS_STATS_PTR, ADDR_STATS);
    wr_be32(ls, LS_PRIMARY_PTR, ADDR_PRIMARY);
    wr_be32(ls, LS_SECONDARY_PTR, ADDR_SECONDARY);
    wr_be32(ls, LS_AUXILIARY_PTR, ADDR_AUXILIARY);
    wr_be32(ls, LS_OBJECT_BASE, 1000);
    wr_be32(ls, LS_OUTPUT_DEST, 0x00400000u);
    wr_be32(ls, LS_OUTPUT_TAG, 7u);

    /* Camera at origin looking along +Z. */
    wr_be32(ls, LS_LOD_MODE, 0);
    wr_vec4(ls, LS_LOD_PLANE, 0.0f, 0.0f, 1.0f, 0.0f);
    wr_f32(ls, LS_PROJ_SCALE, 1.0f);
    for (unsigned k = 0; k < 12; ++k) {
        wr_f32(ls, LS_LOD1_KIND + 4 * k, 80.0f + 5.0f * (float)k);
        wr_f32(ls, LS_LOD2_KIND + 4 * k, 20.0f + 2.0f * (float)k);
        wr_f32(ls, LS_SIZE_KIND + 4 * k, 35.0f + 2.0f * (float)k);
    }

    ls[LS_SIZE_ENABLED] = 1;
    ls[LS_DEPTH_ENABLED] = 1;
    wr_vec4(ls, LS_DEPTH_PLANE, 0.0f, 0.0f, 1.0f, 0.0f);
    wr_f32(ls, LS_SECONDARY_LIMIT, 0.02f);
    wr_f32(ls, LS_SIZE_LIMIT, 0.005f);
    wr_f32(ls, LS_SCREEN_WEIGHT, 0.02f);

    /* Projected size matrices + axes for !depth_enabled tests. */
    wr_mat_identity(ls, LS_VIEW_MATRIX, 0.0f, 0.0f, 0.0f, 1.0f);
    wr_vec4(ls, LS_PROJ_MATRIX + 0,  1.2f, 0.0f, 0.0f, 0.0f);
    wr_vec4(ls, LS_PROJ_MATRIX + 16, 0.0f, 1.6f, 0.0f, 0.0f);
    wr_vec4(ls, LS_PROJ_MATRIX + 32, 0.0f, 0.0f, 1.0f, 1.0f);
    wr_vec4(ls, LS_PROJ_MATRIX + 48, 0.0f, 0.0f, 0.0f, 0.0f);
    wr_vec4(ls, LS_PROJ_AXIS_A,  1.0f, 0.0f, 0.0f, 0.0f);
    wr_vec4(ls, LS_PROJ_AXIS_B, -1.0f, 0.0f, 0.0f, 0.0f);

    /* Frustum: cone along +Z, half-angle ~60 deg (cos ~0.5), 5 planes where
     * plane_dist > 0 means OUTSIDE the frustum. */
    ls[LS_FRUSTUM_ENABLED] = 1;
    wr_vec4(ls, LS_FRUSTUM_ORIGIN, 0.0f, 0.0f, 0.0f, 1.0f);
    wr_vec4(ls, LS_FRUSTUM_AXIS, 0.0f, 0.0f, 1.0f, 0.0f);
    wr_vec4(ls, LS_FRUSTUM_CONE, 0.0f, 0.0f, 0.45f, 0.85f);
    wr_f32(ls, LS_FRUSTUM_CAP, 1.2f);
    /* Left, right, bottom, top, far planes (outside when dist > 0). */
    wr_vec4(ls, LS_FRUSTUM_PLANES + 0 * 16, -0.70710678f,  0.0f, -0.70710678f, 0.0f);
    wr_vec4(ls, LS_FRUSTUM_PLANES + 1 * 16,  0.70710678f,  0.0f, -0.70710678f, 0.0f);
    wr_vec4(ls, LS_FRUSTUM_PLANES + 2 * 16,  0.0f, -0.70710678f, -0.70710678f, 0.0f);
    wr_vec4(ls, LS_FRUSTUM_PLANES + 3 * 16,  0.0f,  0.70710678f, -0.70710678f, 0.0f);
    wr_vec4(ls, LS_FRUSTUM_PLANES + 4 * 16,  0.0f,  0.0f,  1.0f, -500.0f);

    ls[LS_OCCLUSION_ENABLED] = 1;
    wr_be32(ls, LS_OCCLUDER_COUNT, 0);
}

typedef struct {
    unsigned calls;
    uint32_t local_address[4];
    uint32_t high_address[4];
    uint32_t low_address[4];
    uint32_t tag[4];
    uint32_t first_word[4];
    uint32_t last_word[4];
} PublishLog;

static void record_publish(const MotorstormVisibilityFlush* flush, void* user) {
    PublishLog* log = (PublishLog*)user;
    if (log->calls < 4) {
        const unsigned i = log->calls;
        log->local_address[i] = flush->local_address;
        log->high_address[i] = flush->high_address;
        log->low_address[i] = flush->low_address;
        log->tag[i] = flush->tag;
        log->first_word[i] = rd_be32(flush->payload, 0);
        log->last_word[i] = rd_be32(flush->payload, 4095 * 4);
    }
    ++log->calls;
}

static int float_close(uint32_t a_bits, uint32_t b_bits) {
    if (a_bits == b_bits) return 1;
    const float a = u2f(a_bits);
    const float b = u2f(b_bits);
    const float diff = fabsf(a - b);
    const float mag = fmaxf(fabsf(a), fabsf(b));
    return diff <= 1e-4f + 1e-4f * mag;
}

static int compare_classification(const char* name,
                                  const uint8_t* exact_ls,
                                  const uint8_t* approx_ls,
                                  unsigned count,
                                  const PublishLog* exact_pub,
                                  const PublishLog* approx_pub) {
    const unsigned stats = rd_be32(exact_ls, LS_STATS_PTR);
    for (unsigned s = 0; s < 5; ++s) {
        const uint32_t e = rd_be32(exact_ls, stats + 4 * s);
        const uint32_t a = rd_be32(approx_ls, stats + 4 * s);
        if (e != a) {
            fprintf(stderr, "FAIL [%s]: stats[%u] exact=%u approx=%u\n", name, s, e, a);
            return 0;
        }
    }
    const unsigned counters[5] = {
        LS_PRIMARY_COUNT, LS_SECONDARY_COUNT, LS_AUXILIARY_COUNT,
        LS_SPECIAL_COUNT, LS_FLUSH_INDEX
    };
    for (unsigned c = 0; c < 5; ++c) {
        for (unsigned lane = 0; lane < 16; lane += 4) {
            const uint32_t e = rd_be32(exact_ls, counters[c] + lane);
            const uint32_t a = rd_be32(approx_ls, counters[c] + lane);
            if (e != a) {
                fprintf(stderr, "FAIL [%s]: counter 0x%x+%u exact=%u approx=%u\n",
                        name, counters[c], lane, e, a);
                return 0;
            }
        }
    }
    const unsigned primary_ptr = rd_be32(exact_ls, LS_PRIMARY_PTR);
    const unsigned primary_n = rd_be32(exact_ls, LS_PRIMARY_COUNT);
    for (unsigned i = 0; i < primary_n; ++i) {
        const uint32_t e = rd_be32(exact_ls, primary_ptr + 4 * i);
        const uint32_t a = rd_be32(approx_ls, primary_ptr + 4 * i);
        if (e != a) {
            fprintf(stderr, "FAIL [%s]: primary[%u] exact=%u approx=%u\n", name, i, e, a);
            return 0;
        }
    }
    const unsigned secondary_ptr = rd_be32(exact_ls, LS_SECONDARY_PTR);
    const unsigned secondary_n = rd_be32(exact_ls, LS_SECONDARY_COUNT);
    if (secondary_ptr) {
        for (unsigned i = 0; i < secondary_n; ++i) {
            const uint32_t e = rd_be32(exact_ls, secondary_ptr + 4 * i);
            const uint32_t a = rd_be32(approx_ls, secondary_ptr + 4 * i);
            if (e != a) {
                fprintf(stderr, "FAIL [%s]: secondary[%u] exact=%u approx=%u\n", name, i, e, a);
                return 0;
            }
            const uint32_t ed = rd_be32(exact_ls, LS_SECONDARY_DEPTH + 4 * i);
            const uint32_t ad = rd_be32(approx_ls, LS_SECONDARY_DEPTH + 4 * i);
            if (!float_close(ed, ad)) {
                fprintf(stderr, "FAIL [%s]: secondary_depth[%u] exact=%.6g approx=%.6g\n",
                        name, i, u2f(ed), u2f(ad));
                return 0;
            }
        }
    }
    const unsigned auxiliary_ptr = rd_be32(exact_ls, LS_AUXILIARY_PTR);
    const unsigned auxiliary_n = rd_be32(exact_ls, LS_AUXILIARY_COUNT);
    if (auxiliary_ptr) {
        for (unsigned i = 0; i < auxiliary_n; ++i) {
            const uint32_t e = rd_be32(exact_ls, auxiliary_ptr + 4 * i);
            const uint32_t a = rd_be32(approx_ls, auxiliary_ptr + 4 * i);
            if (e != a) {
                fprintf(stderr, "FAIL [%s]: auxiliary[%u] exact=%u approx=%u\n", name, i, e, a);
                return 0;
            }
            const uint32_t ed = rd_be32(exact_ls, LS_AUXILIARY_DEPTH + 4 * i);
            const uint32_t ad = rd_be32(approx_ls, LS_AUXILIARY_DEPTH + 4 * i);
            if (!float_close(ed, ad)) {
                fprintf(stderr, "FAIL [%s]: auxiliary_depth[%u] exact=%.6g approx=%.6g\n",
                        name, i, u2f(ed), u2f(ad));
                return 0;
            }
        }
    }
    const unsigned special_n = rd_be32(exact_ls, LS_SPECIAL_COUNT);
    for (unsigned i = 0; i < special_n; ++i) {
        const uint32_t e = rd_be32(exact_ls, LS_SPECIAL_LIST + 4 * i);
        const uint32_t a = rd_be32(approx_ls, LS_SPECIAL_LIST + 4 * i);
        if (e != a) {
            fprintf(stderr, "FAIL [%s]: special[%u] exact=%u approx=%u\n", name, i, e, a);
            return 0;
        }
    }
    const unsigned records_ptr = rd_be32(exact_ls, LS_RECORDS_PTR);
    for (unsigned i = 0; i < count; ++i) {
        const uint32_t er = rd_be32(exact_ls, records_ptr + 20 * i);
        const uint32_t ar = rd_be32(approx_ls, records_ptr + 20 * i);
        if (!float_close(er, ar)) {
            fprintf(stderr, "FAIL [%s]: obj_radius[%u] exact=%.6g approx=%.6g\n",
                    name, i, u2f(er), u2f(ar));
            return 0;
        }
    }
    if (exact_pub && approx_pub) {
        if (exact_pub->calls != approx_pub->calls) {
            fprintf(stderr, "FAIL [%s]: publish calls exact=%u approx=%u\n",
                    name, exact_pub->calls, approx_pub->calls);
            return 0;
        }
        for (unsigned i = 0; i < exact_pub->calls && i < 4; ++i) {
            if (exact_pub->local_address[i] != approx_pub->local_address[i] ||
                exact_pub->high_address[i] != approx_pub->high_address[i] ||
                exact_pub->low_address[i] != approx_pub->low_address[i] ||
                exact_pub->tag[i] != approx_pub->tag[i] ||
                exact_pub->first_word[i] != approx_pub->first_word[i] ||
                exact_pub->last_word[i] != approx_pub->last_word[i]) {
                fprintf(stderr, "FAIL [%s]: publish[%u] mismatch\n", name, i);
                return 0;
            }
        }
    }
    return 1;
}

static int run_parity_case(const char* name, const uint8_t* template_ls, unsigned count,
                           uint32_t output_high, int with_publish) {
    uint8_t* exact_ls = (uint8_t*)malloc(LS_SIZE);
    uint8_t* approx_ls = (uint8_t*)malloc(LS_SIZE);
    if (!exact_ls || !approx_ls) {
        free(exact_ls);
        free(approx_ls);
        return 0;
    }
    memcpy(exact_ls, template_ls, LS_SIZE);
    memcpy(approx_ls, template_ls, LS_SIZE);
    PublishLog exact_pub = {0};
    PublishLog approx_pub = {0};
    const int e_ok = motorstorm_us_visibility_classify(
        exact_ls, count, output_high, with_publish ? record_publish : NULL,
        with_publish ? &exact_pub : NULL);
    const int a_ok = motorstorm_approx_us_visibility_classify(
        approx_ls, count, output_high, with_publish ? record_publish : NULL,
        with_publish ? &approx_pub : NULL);
    int ok = 1;
    if (e_ok != a_ok) {
        fprintf(stderr, "FAIL [%s]: return exact=%d approx=%d\n", name, e_ok, a_ok);
        ok = 0;
    } else if (!e_ok) {
        if (memcmp(exact_ls, template_ls, LS_SIZE) != 0 ||
            memcmp(approx_ls, template_ls, LS_SIZE) != 0) {
            fprintf(stderr, "FAIL [%s]: rejected call mutated LS\n", name);
            ok = 0;
        }
    } else {
        ok = compare_classification(name, exact_ls, approx_ls, count,
                                    with_publish ? &exact_pub : NULL,
                                    with_publish ? &approx_pub : NULL);
    }
    free(exact_ls);
    free(approx_ls);
    return ok;
}

static int test_invalid_layouts(uint8_t* ls) {
    /* 0 count */
    init_scene(ls);
    if (!run_parity_case("count_zero", ls, 0, 0, 0)) return 0;

    /* count > 256 */
    init_scene(ls);
    if (!run_parity_case("count_257", ls, 257, 0, 0)) return 0;

    /* misaligned records pointer */
    init_scene(ls);
    wr_be32(ls, LS_RECORDS_PTR, ADDR_RECORDS + 4);
    if (!run_parity_case("misaligned_records", ls, 1, 0, 0)) return 0;

    /* below 0x28930 */
    init_scene(ls);
    wr_be32(ls, LS_STATS_PTR, 0x28920);
    if (!run_parity_case("below_min_addr", ls, 1, 0, 0)) return 0;

    /* overlapping ranges */
    init_scene(ls);
    wr_be32(ls, LS_SPHERES_PTR, ADDR_RECORDS);
    if (!run_parity_case("overlapping_spans", ls, 1, 0, 0)) return 0;

    /* kind > 11 */
    init_scene(ls);
    wr_object(ls, 0, 2.0f, 1.0f, 0x70000u | 12u, 1u, 0, 0, 20.0f, 1.0f, 0, 0, 0, 2.0f, 0, 0, 0, 1, 1, 1);
    if (!run_parity_case("kind_12", ls, 1, 0, 0)) return 0;

    /* occluder_count > 64 */
    init_scene(ls);
    wr_be32(ls, LS_OCCLUDER_COUNT, 65);
    if (!run_parity_case("occ_count_65", ls, 1, 0, 0)) return 0;

    /* occluder index >= 144 */
    init_scene(ls);
    wr_be32(ls, LS_OCCLUDER_COUNT, 1);
    wr_be32(ls, LS_OCCLUDER_INDICES, 144);
    if (!run_parity_case("occ_index_144", ls, 1, 0, 0)) return 0;

    /* occluder plane_count > 18 */
    init_scene(ls);
    wr_be32(ls, LS_OCCLUDER_COUNT, 1);
    wr_be32(ls, LS_OCCLUDER_INDICES, 0);
    wr_be32(ls, LS_OCCLUDERS + 288, 19);
    if (!run_parity_case("occ_planes_19", ls, 1, 0, 0)) return 0;

    /* flushing without publish callback */
    init_scene(ls);
    wr_be32(ls, LS_PRIMARY_COUNT, 4095);
    wr_object(ls, 0, 2.0f, 1.0f, 0x70000u, 1u, 0, 0, 20.0f, 1.0f, 0, 0, 0, 2.0f, 0, 0, 0, 1, 1, 1);
    if (!run_parity_case("flush_no_publish", ls, 1, 0, 0)) return 0;

    /* flushing with misaligned output destination */
    init_scene(ls);
    wr_be32(ls, LS_PRIMARY_COUNT, 4095);
    wr_be32(ls, LS_OUTPUT_DEST, 0x00400004u);
    wr_object(ls, 0, 2.0f, 1.0f, 0x70000u, 1u, 0, 0, 20.0f, 1.0f, 0, 0, 0, 2.0f, 0, 0, 0, 1, 1, 1);
    if (!run_parity_case("flush_misaligned_dest", ls, 1, 0, 1)) return 0;

    return 1;
}

static int test_feature_cases(uint8_t* ls) {
    /* 1. LOD 0, LOD 1, LOD 2, LOD <= 0 depth, plus fixed lod_mode. */
    init_scene(ls);
    /* obj 0: close -> LOD 0 (0x10000) accepted */
    wr_object(ls, 0, 3.0f, 0.5f, 0x10000u | 0u, 1u, 0.0f, 0.0f, 10.0f, 1.0f, 0, 0, 0, 3.0f, 0, 0, 0, 1, 1, 1);
    /* obj 1: medium -> LOD 1 (0x20000) accepted */
    wr_object(ls, 1, 2.0f, 0.5f, 0x20000u | 1u, 1u, 0.0f, 0.0f, 50.0f, 1.0f, 0, 0, 0, 2.0f, 0, 0, 0, 1, 1, 1);
    /* obj 2: far -> LOD 2 (0x40000) accepted */
    wr_object(ls, 2, 1.5f, 0.5f, 0x40000u | 2u, 1u, 0.0f, 0.0f, 180.0f, 1.0f, 0, 0, 0, 2.0f, 0, 0, 0, 1, 1, 1);
    /* obj 3: wrong LOD bit -> rejected */
    wr_object(ls, 3, 1.5f, 0.5f, 0x10000u | 2u, 1u, 0.0f, 0.0f, 180.0f, 1.0f, 0, 0, 0, 2.0f, 0, 0, 0, 1, 1, 1);
    /* obj 4: depth <= 0 -> LOD 0 (0x10000) and depth == 0.0f edge in size_reject */
    wr_object(ls, 4, 2.0f, 0.5f, 0x10000u | 0u, 1u, 0.0f, 0.0f, 0.0f, 1.0f, 0, 0, 0, 5.0f, 0, 0, 0, 1, 1, 1);
    /* obj 5: negative depth within -world_radius -> survives size_reject */
    wr_object(ls, 5, 2.0f, 0.5f, 0x10000u | 0u, 1u, 0.0f, 0.0f, -1.5f, 1.0f, 0, 0, 0, 4.0f, 0, 0, 0, 1, 1, 1);
    /* obj 6: negative depth beyond -world_radius -> rejected by size_reject */
    wr_object(ls, 6, 2.0f, 0.5f, 0x10000u | 0u, 1u, 0.0f, 0.0f, -10.0f, 1.0f, 0, 0, 0, 4.0f, 0, 0, 0, 1, 1, 1);
    /* obj 7: positive depth tiny relative radius -> rejected by size_reject */
    wr_object(ls, 7, 1.0f, 10.0f, 0x70000u | 3u, 1u, 0.0f, 0.0f, 200.0f, 1.0f, 0, 0, 0, 0.5f, 0, 0, 0, 0.5f, 0.5f, 0.5f);
    if (!run_parity_case("lod_and_depth_size", ls, 8, 0, 0)) return 0;

    /* Fixed lod_mode = 2 (0x20000) and lod_mode = 17 (0 -> all reject) */
    wr_be32(ls, LS_LOD_MODE, 2);
    if (!run_parity_case("lod_mode_2", ls, 8, 0, 0)) return 0;
    wr_be32(ls, LS_LOD_MODE, 17);
    if (!run_parity_case("lod_mode_17", ls, 8, 0, 0)) return 0;

    /* 2. Projected size reject (size_enabled=1, depth_enabled=0). */
    init_scene(ls);
    ls[LS_DEPTH_ENABLED] = 0;
    ls[LS_FRUSTUM_ENABLED] = 0;
    ls[LS_OCCLUSION_ENABLED] = 0;
    wr_object(ls, 0, 3.0f, 1.0f, 0x70000u, 1u, 0.0f, 0.0f, 15.0f, 1.0f, 0, 0, 0, 3.0f, 0, 0, 0, 1, 1, 1);
    wr_object(ls, 1, 0.2f, 50.0f, 0x70000u, 1u, 0.0f, 0.0f, 200.0f, 1.0f, 0, 0, 0, 0.2f, 0, 0, 0, 0.2f, 0.2f, 0.2f);
    wr_object(ls, 2, 1.5f, 1.0f, 0x70000u, 1u, 4.0f, -2.0f, 40.0f, 2.0f, 0.5f, 0.0f, 0.0f, 1.2f, 0, 0, 0, 1, 1, 1);
    if (!run_parity_case("projected_size_reject", ls, 3, 0, 0)) return 0;

    /* 3. Frustum sphere reject (cone, back-cone, planes) and frustum box reject + zero-length axis. */
    init_scene(ls);
    ls[LS_SIZE_ENABLED] = 0;
    ls[LS_OCCLUSION_ENABLED] = 0;
    /* obj 0: well inside frustum */
    wr_object(ls, 0, 2.0f, 1.0f, 0x70000u, 1u, 0.0f, 0.0f, 30.0f, 1.0f, 0, 0, 0, 2.0f, 0, 0, 0, 1, 1, 1);
    /* obj 1: outside cone side */
    wr_object(ls, 1, 2.0f, 1.0f, 0x70000u, 1u, 120.0f, 0.0f, 10.0f, 1.0f, 0, 0, 0, 2.0f, 0, 0, 0, 1, 1, 1);
    /* obj 2: behind camera (back cone) */
    wr_object(ls, 2, 2.0f, 1.0f, 0x70000u, 1u, 0.0f, 0.0f, -30.0f, 1.0f, 0, 0, 0, 2.0f, 0, 0, 0, 1, 1, 1);
    /* obj 3: beyond far plane (z > 500) */
    wr_object(ls, 3, 2.0f, 1.0f, 0x70000u, 1u, 0.0f, 0.0f, 520.0f, 1.0f, 0, 0, 0, 2.0f, 0, 0, 0, 1, 1, 1);
    /* obj 4: sphere straddles right plane (x = z), box shifted outside right plane -> frustum box reject */
    wr_object(ls, 4, 2.0f, 1.0f, 0x70000u, 1u, 32.0f, 0.0f, 30.0f, 1.0f, 0, 0, 0, 10.0f, 4.0f, 0.0f, 0.0f, 0.5f, 0.5f, 0.5f);
    /* obj 5: sphere straddles right plane, box crosses back inside -> survives */
    wr_object(ls, 5, 2.0f, 1.0f, 0x70000u, 1u, 32.0f, 0.0f, 30.0f, 1.0f, 0, 0, 0, 10.0f, -5.0f, 0.0f, 0.0f, 1.0f, 1.0f, 1.0f);
    /* obj 6: zero-length box axis (hx == 0) inside frustum */
    wr_object(ls, 6, 2.0f, 1.0f, 0x70000u, 1u, 0.0f, 0.0f, 25.0f, 1.0f, 0, 0, 0, 2.0f, 0, 0, 0, 0.0f, 1.0f, 1.0f);
    if (!run_parity_case("frustum_sphere_and_box", ls, 7, 0, 0)) return 0;

    /* 4. Occluder sphere reject, box reject, and miss across non-sequential indices. */
    init_scene(ls);
    ls[LS_SIZE_ENABLED] = 0;
    ls[LS_FRUSTUM_ENABLED] = 0;
    wr_occluder_box(ls, 5, -10.0f, 10.0f, -10.0f, 10.0f, 20.0f, 60.0f, 6);
    wr_occluder_box(ls, 19, 15.0f, 30.0f, -5.0f, 5.0f, 30.0f, 50.0f, 4);
    wr_be32(ls, LS_OCCLUDER_COUNT, 2);
    wr_be32(ls, LS_OCCLUDER_INDICES + 0, 5);
    wr_be32(ls, LS_OCCLUDER_INDICES + 4, 19);
    /* obj 0: sphere completely inside occluder 5 -> sphere occluded */
    wr_object(ls, 0, 2.0f, 1.0f, 0x70000u, 1u, 0.0f, 0.0f, 40.0f, 1.0f, 0, 0, 0, 3.0f, 0, 0, 0, 2, 2, 2);
    /* obj 1: sphere pokes out of occluder 5, box strictly inside occluder 5 -> box occluded */
    wr_object(ls, 1, 2.0f, 1.0f, 0x70000u, 1u, 8.0f, 0.0f, 40.0f, 1.0f, 0, 0, 0, 6.0f, -2.0f, 0.0f, 0.0f, 1.0f, 1.0f, 1.0f);
    /* obj 2: sphere and box poke out of occluder 5 -> visible */
    wr_object(ls, 2, 2.0f, 1.0f, 0x70000u, 1u, 8.0f, 0.0f, 40.0f, 1.0f, 0, 0, 0, 6.0f, 1.0f, 0.0f, 0.0f, 3.0f, 1.0f, 1.0f);
    /* obj 3: sphere inside occluder 19 -> sphere occluded */
    wr_object(ls, 3, 2.0f, 1.0f, 0x70000u, 1u, 22.0f, 0.0f, 40.0f, 1.0f, 0, 0, 0, 2.0f, 0, 0, 0, 1, 1, 1);
    /* obj 4: completely clear -> visible */
    wr_object(ls, 4, 2.0f, 1.0f, 0x70000u, 1u, -40.0f, 0.0f, 40.0f, 1.0f, 0, 0, 0, 2.0f, 0, 0, 0, 1, 1, 1);
    if (!run_parity_case("occluder_sphere_box_miss", ls, 5, 0, 0)) return 0;

    /* 5. Routing: inactive, primary, auxiliary, special, secondary, non-uniform counter lanes, flush. */
    init_scene(ls);
    ls[LS_FRUSTUM_ENABLED] = 0;
    ls[LS_OCCLUSION_ENABLED] = 0;
    /* Set non-uniform lanes 1..3 in counters and set primary_count near 4096 to force flush. */
    wr_be32(ls, LS_PRIMARY_COUNT + 0, 4094);
    wr_be32(ls, LS_PRIMARY_COUNT + 4, 100);
    wr_be32(ls, LS_PRIMARY_COUNT + 8, 200);
    wr_be32(ls, LS_PRIMARY_COUNT + 12, 300);
    wr_be32(ls, LS_FLUSH_INDEX + 0, 3);
    wr_be32(ls, LS_FLUSH_INDEX + 4, 30);
    wr_be32(ls, LS_FLUSH_INDEX + 8, 300);
    wr_be32(ls, LS_FLUSH_INDEX + 12, 3000);
    wr_be32(ls, ADDR_PRIMARY, 0xdeadbeefu);
    /* obj 0: inactive (flags & 1 == 0) */
    wr_object(ls, 0, 3.0f, 0.5f, 0x70000u, 0u, 0, 0, 20.0f, 1.0f, 0, 0, 0, 3.0f, 0, 0, 0, 1, 1, 1);
    /* obj 1: primary (fills slot 4094) */
    wr_object(ls, 1, 3.0f, 0.5f, 0x70000u, 1u, 0, 0, 20.0f, 1.0f, 0, 0, 0, 3.0f, 0, 0, 0, 1, 1, 1);
    /* obj 2: auxiliary only (flags = 3, flags>>1 = 1) */
    wr_object(ls, 2, 3.0f, 0.5f, 0x70000u, 3u, 0, 0, 25.0f, 1.0f, 0, 0, 0, 3.0f, 0, 0, 0, 1, 1, 1);
    /* obj 3: auxiliary + special (flags = 5, flags>>1 = 2) */
    wr_object(ls, 3, 3.0f, 0.5f, 0x70000u, 5u, 0, 0, 30.0f, 1.0f, 0, 0, 0, 3.0f, 0, 0, 0, 1, 1, 1);
    /* obj 4: primary (fills slot 4095 -> triggers publish flush!) */
    wr_object(ls, 4, 3.0f, 0.5f, 0x70000u, 1u, 0, 0, 18.0f, 1.0f, 0, 0, 0, 3.0f, 0, 0, 0, 1, 1, 1);
    /* obj 5: primary after flush (goes to slot 0 of fresh primary buffer) */
    wr_object(ls, 5, 3.0f, 0.5f, 0x70000u, 1u, 0, 0, 22.0f, 1.0f, 0, 0, 0, 3.0f, 0, 0, 0, 1, 1, 1);
    if (!run_parity_case("routing_and_flush", ls, 6, 0x12345678u, 1)) return 0;

    return 1;
}

static void build_heavy_batch(uint8_t* ls, unsigned obj_count, unsigned occ_count, unsigned occ_planes) {
    init_scene(ls);
    wr_be32(ls, LS_OCCLUDER_COUNT, occ_count);
    for (unsigned o = 0; o < occ_count; ++o) {
        const unsigned slot = (o * 3u + 1u) % 144u;
        const float cx = -90.0f + 6.0f * (float)(o % 32u);
        const float cy = -20.0f + 10.0f * (float)(o % 5u);
        const float cz = 35.0f + 12.0f * (float)(o % 16u);
        const float half = 9.0f;
        wr_occluder_box(ls, slot, cx - half, cx + half, cy - half, cy + half,
                        cz - half, cz + half, occ_planes > 6 ? occ_planes - 6 : 0);
        wr_be32(ls, LS_OCCLUDER_INDICES + 4 * o, slot);
    }
    for (unsigned i = 0; i < obj_count; ++i) {
        const unsigned bucket = i % 8u;
        float x, y, z, sr, hr;
        unsigned type_word = 0x70000u | (i % 12u);
        unsigned flags = (i % 11u == 0u) ? 3u : ((i % 19u == 0u) ? 5u : 1u);
        if (bucket == 0) {
            /* Likely occluded by one of the occluders. */
            const unsigned o = i % occ_count;
            x = -90.0f + 6.0f * (float)(o % 32u);
            y = -20.0f + 10.0f * (float)(o % 5u);
            z = 35.0f + 12.0f * (float)(o % 16u);
            sr = 3.0f;
            hr = 1.5f;
        } else if (bucket == 1) {
            /* Frustum-rejected outside cone/planes. */
            x = (i & 1) ? 240.0f : -240.0f;
            y = 10.0f;
            z = 40.0f + (float)(i % 30u);
            sr = 2.0f;
            hr = 1.0f;
        } else if (bucket == 2) {
            /* LOD-rejected (asks for LOD 0 only at far distance). */
            x = 0.0f;
            y = 0.0f;
            z = 260.0f + (float)(i % 40u);
            sr = 2.0f;
            hr = 1.0f;
            type_word = 0x10000u | (i % 12u);
        } else {
            /* Surviving objects tested against frustum AND all 32 occluders. */
            x = -45.0f + 1.5f * (float)(i % 60u);
            y = 18.0f + 0.5f * (float)(i % 20u);
            z = 80.0f + 1.2f * (float)(i % 150u);
            sr = 3.5f;
            hr = 1.8f;
        }
        /* scale=1.0f so repeated benchmark iterations preserve input radius. */
        wr_object(ls, i, 4.0f, 0.25f, type_word, flags,
                  x, y, z, 1.0f,
                  0.0f, 0.0f, 0.0f, sr,
                  0.0f, 0.0f, 0.0f, hr, hr, hr);
    }
}

static int test_random_batches(uint8_t* ls) {
    for (unsigned b = 0; b < 40; ++b) {
        init_scene(ls);
        const unsigned count = 8u + (rng_u32() % 48u);
        const unsigned occ_n = rng_u32() % 12u;
        wr_be32(ls, LS_OCCLUDER_COUNT, occ_n);
        for (unsigned o = 0; o < occ_n; ++o) {
            const unsigned slot = (o * 7u + b) % 144u;
            const float cx = rng_range(-60.0f, 60.0f);
            const float cy = rng_range(-40.0f, 40.0f);
            const float cz = rng_range(20.0f, 200.0f);
            const float h = rng_range(5.0f, 20.0f);
            wr_occluder_box(ls, slot, cx - h, cx + h, cy - h, cy + h, cz - h, cz + h, rng_u32() % 7u);
            wr_be32(ls, LS_OCCLUDER_INDICES + 4 * o, slot);
        }
        ls[LS_SIZE_ENABLED] = (uint8_t)(rng_u32() & 1u);
        ls[LS_DEPTH_ENABLED] = (uint8_t)(rng_u32() & 1u);
        ls[LS_FRUSTUM_ENABLED] = (uint8_t)((rng_u32() % 4u) != 0u);
        ls[LS_OCCLUSION_ENABLED] = (uint8_t)((rng_u32() % 4u) != 0u);
        for (unsigned i = 0; i < count; ++i) {
            const float x = rng_range(-100.0f, 100.0f);
            const float y = rng_range(-60.0f, 60.0f);
            const float z = rng_range(10.0f, 300.0f);
            const float sr = rng_range(1.0f, 6.0f);
            const float hr = rng_range(0.5f, 3.0f);
            const float sc = rng_range(0.5f, 2.5f);
            const unsigned kind = rng_u32() % 12u;
            const unsigned lod_bits = (1u + (rng_u32() % 7u)) << 16;
            const unsigned flags_sel = rng_u32() % 4u;
            const unsigned flags = flags_sel == 0 ? 0u : (flags_sel == 1 ? 1u : (flags_sel == 2 ? 3u : 5u));
            wr_object(ls, i, rng_range(1.0f, 8.0f), rng_range(0.1f, 2.0f),
                      lod_bits | kind, flags,
                      x, y, z, sc,
                      rng_range(-1.0f, 1.0f), rng_range(-1.0f, 1.0f), rng_range(-1.0f, 1.0f), sr,
                      rng_range(-0.5f, 0.5f), rng_range(-0.5f, 0.5f), rng_range(-0.5f, 0.5f), hr, hr, hr);
        }
        char label[32];
        snprintf(label, sizeof(label), "random_%u", b);
        if (!run_parity_case(label, ls, count, 0, 0)) return 0;
    }
    return 1;
}

static void reset_batch_outputs(uint8_t* ls) {
    memset(ls + LS_PRIMARY_COUNT, 0, 16);
    memset(ls + LS_SECONDARY_COUNT, 0, 16);
    memset(ls + LS_AUXILIARY_COUNT, 0, 16);
    memset(ls + LS_SPECIAL_COUNT, 0, 16);
    memset(ls + ADDR_STATS, 0, 32);
}

static int cmp_double(const void* a, const void* b) {
    const double da = *(const double*)a;
    const double db = *(const double*)b;
    return (da > db) - (da < db);
}

static volatile uint64_t g_bench_sink = 0;

static int run_benchmark(uint8_t* ls_template, unsigned iters) {
    const unsigned obj_count = 256;
    const unsigned occ_count = 32;
    const unsigned occ_planes = 12;
    build_heavy_batch(ls_template, obj_count, occ_count, occ_planes);

    /* Verify exact and approx match on the heavy benchmark batch first. */
    if (!run_parity_case("heavy_256x32x12", ls_template, obj_count, 0, 0)) return 0;

    uint8_t* ls_exact = (uint8_t*)malloc(LS_SIZE);
    uint8_t* ls_approx = (uint8_t*)malloc(LS_SIZE);
    if (!ls_exact || !ls_approx) {
        free(ls_exact);
        free(ls_approx);
        return 0;
    }
    memcpy(ls_exact, ls_template, LS_SIZE);
    memcpy(ls_approx, ls_template, LS_SIZE);

    /* One-shot inspect of workload counts so we verify work happened. */
    {
        unsigned scope = spu_sf_simd_enter();
        int ok = motorstorm_us_visibility_classify(ls_exact, obj_count, 0, NULL, NULL);
        spu_sf_simd_leave(scope);
        if (!ok) {
            fprintf(stderr, "FAIL: heavy batch exact returned 0\n");
            free(ls_exact);
            free(ls_approx);
            return 0;
        }
        printf("BENCH_WORKLOAD objects=%u occluders=%u planes=%u "
               "occluded=%u frustum=%u lod_size=%u visible=%u primary=%u secondary=%u auxiliary=%u special=%u\n",
               obj_count, occ_count, occ_planes,
               rd_be32(ls_exact, ADDR_STATS + 0),
               rd_be32(ls_exact, ADDR_STATS + 4),
               rd_be32(ls_exact, ADDR_STATS + 8),
               rd_be32(ls_exact, ADDR_STATS + 12),
               rd_be32(ls_exact, LS_PRIMARY_COUNT),
               rd_be32(ls_exact, LS_SECONDARY_COUNT),
               rd_be32(ls_exact, LS_AUXILIARY_COUNT),
               rd_be32(ls_exact, LS_SPECIAL_COUNT));
    }

    enum { RUNS = 7 };
    double exact_us[RUNS];
    double approx_us[RUNS];
    uint64_t sink = 0;

    /* Warmup pair. */
    for (unsigned i = 0; i < 16; ++i) {
        reset_batch_outputs(ls_exact);
        unsigned scope = spu_sf_simd_enter();
        (void)motorstorm_us_visibility_classify(ls_exact, obj_count, 0, NULL, NULL);
        spu_sf_simd_leave(scope);
        reset_batch_outputs(ls_approx);
        (void)motorstorm_approx_us_visibility_classify(ls_approx, obj_count, 0, NULL, NULL);
    }

    /* Interleaved A/B runs (exact under active SPU float scope vs approx). */
    for (unsigned r = 0; r < RUNS; ++r) {
        double t0 = now_seconds();
        unsigned scope = spu_sf_simd_enter();
        for (unsigned i = 0; i < iters; ++i) {
            reset_batch_outputs(ls_exact);
            int ok = motorstorm_us_visibility_classify(ls_exact, obj_count, 0, NULL, NULL);
            if (!ok) {
                spu_sf_simd_leave(scope);
                fprintf(stderr, "FAIL: exact bench call returned 0\n");
                free(ls_exact);
                free(ls_approx);
                return 0;
            }
            sink += rd_be32(ls_exact, LS_PRIMARY_COUNT) + rd_be32(ls_exact, ADDR_STATS + 0);
        }
        spu_sf_simd_leave(scope);
        double t1 = now_seconds();
        exact_us[r] = (t1 - t0) * 1e6 / (double)iters;

        double t2 = now_seconds();
        for (unsigned i = 0; i < iters; ++i) {
            reset_batch_outputs(ls_approx);
            int ok = motorstorm_approx_us_visibility_classify(ls_approx, obj_count, 0, NULL, NULL);
            if (!ok) {
                fprintf(stderr, "FAIL: approx bench call returned 0\n");
                free(ls_exact);
                free(ls_approx);
                return 0;
            }
            sink += rd_be32(ls_approx, LS_PRIMARY_COUNT) + rd_be32(ls_approx, ADDR_STATS + 0);
        }
        double t3 = now_seconds();
        approx_us[r] = (t3 - t2) * 1e6 / (double)iters;
    }
    g_bench_sink = sink;

    /* Final post-benchmark output verification. */
    if (!compare_classification("post_bench_heavy", ls_exact, ls_approx, obj_count, NULL, NULL)) {
        free(ls_exact);
        free(ls_approx);
        return 0;
    }

    qsort(exact_us, RUNS, sizeof(double), cmp_double);
    qsort(approx_us, RUNS, sizeof(double), cmp_double);
    const double exact_med = exact_us[RUNS / 2];
    const double approx_med = approx_us[RUNS / 2];
    const double speedup = approx_med > 0.0 ? exact_med / approx_med : 0.0;
    printf("BENCH_RESULT runs=%u iters=%u exact_med_us=%.2f exact_range_us=%.2f..%.2f "
           "approx_med_us=%.2f approx_range_us=%.2f..%.2f speedup=%.2fx sink=%llu\n",
           (unsigned)RUNS, iters,
           exact_med, exact_us[0], exact_us[RUNS - 1],
           approx_med, approx_us[0], approx_us[RUNS - 1],
           speedup, (unsigned long long)g_bench_sink);

    free(ls_exact);
    free(ls_approx);
    return 1;
}

int main(int argc, char** argv) {
    unsigned iters = 200;
    if (argc > 1) {
        long v = strtol(argv[1], NULL, 10);
        if (v > 0 && v <= 100000) iters = (unsigned)v;
    }
    uint8_t* ls = (uint8_t*)malloc(LS_SIZE);
    if (!ls) return 1;

    if (!test_invalid_layouts(ls)) { free(ls); return 1; }
    if (!test_feature_cases(ls)) { free(ls); return 1; }
    if (!test_random_batches(ls)) { free(ls); return 1; }
    if (!run_benchmark(ls, iters)) { free(ls); return 1; }

    printf("PASS approx_visibility parity=100%% (invalid+features+40_random+heavy_256x32x12)\n");
    free(ls);
    return 0;
}
