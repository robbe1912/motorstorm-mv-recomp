#pragma once
// Pre-test for the particle-box collision loop of SPU image 213: which records of a batch are
// certain to miss the box. It reads the records in the local store and writes nothing.
//
// The loop (0xA87C) moves a particle by motion * step in the space of the box and tests that
// segment against the half extents. A record that misses changes no byte of the local store: the
// loop only advances its index and record offset. So a certain miss may be skipped, and every
// other record goes to the original loop, which alone decides hits, contacts and removal.
//
// On one axis the loop computes near = (+-extent - origin) / direction and compares it with zero,
// with the far side and with the length of the travel. When |origin| > extent + |travel| on an
// axis, near is behind the particle or beyond the end of the travel, so one of those tests fails.
// The test here adds a margin of KEEP times the sum of the magnitudes of all terms. The rounding
// of the original (single precision toward zero, two reciprocal estimates with one correction
// step) stays below 1/10 of it. A term above LIMIT, an infinity or a NaN of the host (numbers of
// exponent field 255, which the SPU still counts as numbers) or a motion so small that its square
// underflows keeps the record for the original.
#include <stdint.h>
#include <string.h>

#if (defined(__x86_64__) || defined(_M_X64)) && (defined(__clang__) || defined(__GNUC__))
#define MOTORSTORM_BOX_REJECT 1
#include <immintrin.h>
#if defined(__clang__) && defined(_MSC_VER)
// clang-cl omits these declarations at the baseline ISA. Only the target functions use them.
#include <avxintrin.h>
#include <avx2intrin.h>
#include <fmaintrin.h>
#endif

struct MotorstormBoxReject {
    float column[4][3];   // world-to-box columns: X, Y, Z axis and origin
    float extent[3], motion[3];
    float step;
};

// The box can be used: extents that are numbers and not negative.
inline bool motorstorm_box_reject_ready(const MotorstormBoxReject& box) {
    for (float extent : box.extent)
        if (!(extent >= 0.0f && extent < 1e18f)) return false;
    return true;
}

#define MOTORSTORM_BOX_REJECT_TARGET __attribute__((target("avx2,fma"))) inline

// 16 bytes at `offset` of the records k and k + 4, as host words.
MOTORSTORM_BOX_REJECT_TARGET __m256 motorstorm_box_reject_pair(const uint8_t* last, int k, int offset) {
    const __m256i swap = _mm256_broadcastsi128_si256(
        _mm_set_epi8(12, 13, 14, 15, 8, 9, 10, 11, 4, 5, 6, 7, 0, 1, 2, 3));
    const __m128i low = _mm_loadu_si128(reinterpret_cast<const __m128i*>(last - 128 * k + offset));
    const __m128i high = _mm_loadu_si128(reinterpret_cast<const __m128i*>(last - 128 * (k + 4) + offset));
    return _mm256_castsi256_ps(_mm256_shuffle_epi8(
        _mm256_inserti128_si256(_mm256_castsi128_si256(low), high, 1), swap));
}

// The first three words at `offset` of eight records, one vector for each word.
MOTORSTORM_BOX_REJECT_TARGET void motorstorm_box_reject_gather(const uint8_t* last, int offset, __m256* out) {
    const __m256 a = motorstorm_box_reject_pair(last, 0, offset), b = motorstorm_box_reject_pair(last, 1, offset),
                 c = motorstorm_box_reject_pair(last, 2, offset), d = motorstorm_box_reject_pair(last, 3, offset);
    const __m256 ab = _mm256_unpacklo_ps(a, b), cd = _mm256_unpacklo_ps(c, d);
    out[0] = _mm256_shuffle_ps(ab, cd, 0x44);
    out[1] = _mm256_shuffle_ps(ab, cd, 0xee);
    out[2] = _mm256_shuffle_ps(_mm256_unpackhi_ps(a, b), _mm256_unpackhi_ps(c, d), 0x44);
}

// Bit k of the result: the record at last - 128 * k needs the original loop. Reads the 16 bytes
// at +0 (position), +48 (motion) and +96 (enabled at +100) of eight records.
MOTORSTORM_BOX_REJECT_TARGET unsigned motorstorm_box_reject_eight(const MotorstormBoxReject& box, const uint8_t* last) {
    constexpr float KEEP = 1e-5f, LIMIT = 1e18f, BIAS = 1e-7f, SMALLEST = 1e-30f;
    const __m256 sign = _mm256_set1_ps(-0.0f);
    __m256 position[3], motion[3], speed[3], flags[3];
    motorstorm_box_reject_gather(last, 0, position);
    motorstorm_box_reject_gather(last, 48, motion);
    motorstorm_box_reject_gather(last, 96, flags);
    for (int i = 0; i < 3; ++i) {
        const __m256 other = _mm256_set1_ps(box.motion[i]), bias = _mm256_set1_ps(BIAS);
        speed[i] = _mm256_add_ps(_mm256_add_ps(_mm256_andnot_ps(sign, motion[i]), _mm256_andnot_ps(sign, other)), bias);
        motion[i] = _mm256_add_ps(_mm256_sub_ps(motion[i], other), bias);
    }
    const __m256 step = _mm256_andnot_ps(sign, _mm256_set1_ps(box.step)), keep = _mm256_set1_ps(KEEP);
    __m256 miss = _mm256_setzero_ps(), usable = _mm256_castsi256_ps(_mm256_set1_epi32(-1)), length = _mm256_setzero_ps();
    for (int axis = 0; axis < 3; ++axis) {
        const __m256 x = _mm256_set1_ps(box.column[0][axis]), y = _mm256_set1_ps(box.column[1][axis]),
                     z = _mm256_set1_ps(box.column[2][axis]), w = _mm256_set1_ps(box.column[3][axis]);
        const __m256 ax = _mm256_andnot_ps(sign, x), ay = _mm256_andnot_ps(sign, y), az = _mm256_andnot_ps(sign, z);
        const __m256 origin = _mm256_fmadd_ps(x, position[0], _mm256_fmadd_ps(y, position[1], _mm256_fmadd_ps(z, position[2], w)));
        const __m256 terms = _mm256_fmadd_ps(ax, _mm256_andnot_ps(sign, position[0]),
            _mm256_fmadd_ps(ay, _mm256_andnot_ps(sign, position[1]),
                _mm256_fmadd_ps(az, _mm256_andnot_ps(sign, position[2]), _mm256_andnot_ps(sign, w))));
        const __m256 move = _mm256_fmadd_ps(x, motion[0], _mm256_fmadd_ps(y, motion[1], _mm256_mul_ps(z, motion[2])));
        const __m256 moves = _mm256_fmadd_ps(ax, speed[0], _mm256_fmadd_ps(ay, speed[1], _mm256_mul_ps(az, speed[2])));
        const __m256 extent = _mm256_set1_ps(box.extent[axis]);
        const __m256 size = _mm256_fmadd_ps(moves, step, _mm256_add_ps(terms, extent));
        const __m256 reach = _mm256_fmadd_ps(size, keep, _mm256_fmadd_ps(_mm256_andnot_ps(sign, move), step, extent));
        miss = _mm256_or_ps(miss, _mm256_cmp_ps(_mm256_andnot_ps(sign, origin), reach, _CMP_GT_OQ));
        usable = _mm256_and_ps(usable, _mm256_and_ps(_mm256_cmp_ps(size, _mm256_set1_ps(LIMIT), _CMP_LT_OQ),
                                                     _mm256_cmp_ps(moves, _mm256_set1_ps(LIMIT), _CMP_LT_OQ)));
        length = _mm256_fmadd_ps(move, move, length);
    }
    usable = _mm256_and_ps(usable, _mm256_cmp_ps(length, _mm256_set1_ps(SMALLEST), _CMP_GT_OQ));
    const __m256i disabled = _mm256_cmpeq_epi32(_mm256_castps_si256(flags[1]), _mm256_setzero_si256());
    const __m256 skip = _mm256_or_ps(_mm256_and_ps(miss, usable), _mm256_castsi256_ps(disabled));
    return static_cast<unsigned>(_mm256_movemask_ps(skip)) ^ 0xffu;
}
#endif
