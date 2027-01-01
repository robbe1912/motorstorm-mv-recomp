#include "visibility_batch.h"
#include "spu_float.h"
#include "spu_float_simd.h"
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum {
    stats = 0x28930, primary = 0x28950, auxiliary = 0x2c950, secondary = 0x2e950,
    records = 0x30950, matrices = 0x30a00, spheres = 0x30b00, boxes = 0x30c00
};
static uint8_t ls[0x40000], original[sizeof(ls)];

static void require(int condition, const char* description) {
    if (condition) return;
    fprintf(stderr, "FAIL: %s\n", description);
    exit(1);
}

static void write_word(unsigned address, uint32_t value) {
    for (unsigned i = 0; i < 4; ++i)
        ls[address + i] = (uint8_t)(value >> (24 - 8 * i));
}

static uint32_t read_word(const uint8_t* bytes, unsigned address) {
    return (uint32_t)bytes[address] << 24 | (uint32_t)bytes[address + 1] << 16 |
           (uint32_t)bytes[address + 2] << 8 | bytes[address + 3];
}

static void configure(void) {
    memset(ls, 0, sizeof(ls));
    write_word(0x16880, stats);
    write_word(0x16890, secondary);
    write_word(0x168a0, auxiliary);
    write_word(0x168b0, primary);
    write_word(0x16b30, records);
    write_word(0x16b40, boxes);
    write_word(0x16b50, spheres);
    write_word(0x16b60, matrices);
    write_word(0x27000, 100);
    write_word(0x168c0, 1);
    for (unsigned i = 0; i < 4; ++i) {
        write_word(records + i * 20, 0x3f800000);
        write_word(records + i * 20 + 8, 0x10000);
        for (unsigned lane = 0; lane < 4; ++lane)
            write_word(matrices + i * 64 + lane * 20, 0x3f800000);
        write_word(matrices + i * 64 + 40, 0x40000000);
    }
    write_word(records + 12, 1);
    write_word(records + 32, 5);
    write_word(records + 52, 1);
    write_word(records + 48, 0x20000);
}

static void output_order(void) {
    configure();
    require(motorstorm_us_visibility_classify(ls, 4, 0, NULL, NULL), "valid batch accepted");
    require(read_word(ls, records) == 0x40000000 && read_word(ls, records + 20) == 0x40000000 &&
            read_word(ls, records + 40) == 0x40000000 && read_word(ls, records + 60) == 0x3f800000,
            "radius writeback for enabled records");
    require(read_word(ls, stats + 8) == 1 && read_word(ls, stats + 12) == 2 &&
            read_word(ls, stats + 16) == 1, "LOD and output statistics");
    require(read_word(ls, 0x16870) == 1 && read_word(ls, primary) == 100 &&
            read_word(ls, 0x17bd0) == 1 && read_word(ls, auxiliary) == 101 &&
            read_word(ls, 0x16bb0) == 1 && read_word(ls, 0x16bc0) == 101,
            "primary, auxiliary and special identities");
    require(read_word(ls, 0x17bc0) == 2 && read_word(ls, secondary) == 100 &&
            read_word(ls, secondary + 4) == 101 && read_word(ls, 0x17be0) == 0 &&
            read_word(ls, 0x17be4) == 0 && read_word(ls, 0x19be0) == 0,
            "ordered secondary IDs and companion depths");
}

static void reject(unsigned count) {
    memcpy(original, ls, sizeof(ls));
    require(!motorstorm_us_visibility_classify(ls, count, 0, NULL, NULL), "invalid batch rejected");
    require(memcmp(ls, original, sizeof(ls)) == 0, "rejection left local store unchanged");
}

static void publication(const MotorstormVisibilityFlush* flush, void* opaque) {
    unsigned* calls = opaque;
    ++*calls;
    require(flush->local_address == primary && flush->high_address == 7 &&
            flush->low_address == 0x14000 && flush->tag == 2, "flush descriptor");
    require(read_word(flush->payload, 0) == 19 &&
            read_word(flush->payload, 16380) == 100 && read_word(ls, 0x16870) == 4096,
            "full ordered payload before counter reset");
}

static float read_float(unsigned address) {
    const uint32_t bits = read_word(ls, address);
    float value;
    memcpy(&value, &bits, sizeof(value));
    return value;
}

static void authored_occluder(unsigned camera_z) {
    memset(ls, 0, sizeof(ls));
    write_word(0x166a0, 0x27400); write_word(0x166b0, 1);
    write_word(0x166c0, 0x1bbe0); write_word(0x166e0, 0x28000);
    write_word(0x166f0, 0x28100); write_word(0x16700, 0x28200);
    write_word(0x16710, 0x28300);
    write_word(0x27400, 1); write_word(0x27404, 3); write_word(0x27408, 3);
    write_word(0x16688, camera_z);
    // One triangle in z=1, with three boundary edges and a +z face normal.
    write_word(0x28000, 0xbf800000); write_word(0x28004, 0xbf800000);
    write_word(0x28008, 0x3f800000); write_word(0x28010, 0x3f800000);
    write_word(0x28014, 0xbf800000); write_word(0x28018, 0x3f800000);
    write_word(0x28024, 0x3f800000); write_word(0x28028, 0x3f800000);
    write_word(0x28108, 0x3f800000);
    write_word(0x28200, 0); write_word(0x28204, 1);
    write_word(0x28208, 1); write_word(0x2820c, 2);
    write_word(0x28210, 2); write_word(0x28214, 0);
    write_word(0x28300, 0); write_word(0x28304, 1); write_word(0x28308, 2);
    ls[0x1675f] = 0x80;
    write_word(0x1bd04, 0x12345678);
}

static void occluder_geometry(unsigned camera_z) {
    authored_occluder(camera_z);
    require(motorstorm_us_visibility_occluder(ls, 0, 0x3f000), "triangle preparation admitted");
    require(read_word(ls, 0x1bd00) == 4 && read_word(ls, 0x16760) == 4 &&
            read_word(ls, 0x16770) == 1, "three edge planes and one face plane");
    require(ls[0x16740] == 1 && ls[0x16741] == 1 && ls[0x16742] == 1 &&
            ls[0x1675f] == 0x80 && read_word(ls, 0x1bd04) == 0x12345678,
            "edge parity, reserved sentinel and metadata neighbor preserved");
    const float z = camera_z ? -1.0f : 1.0f;
    for (unsigned plane = 0; plane < 4; ++plane) {
        const unsigned address = 0x1bbe0 + plane * 16;
        const float x = read_float(address), y = read_float(address + 4);
        const float nz = read_float(address + 8), d = read_float(address + 12);
        const float length = x*x + y*y + nz*nz;
        require(length > .99999f && length < 1.00001f, "unit plane normal");
        require(nz * (1.0f + z) + d > 0, "shadow-side point inside every plane");
        if (plane < 3) {
            const unsigned vertex = plane == 0 ? 0 : plane == 1 ? 1 : 2;
            const unsigned point = 0x28000 + vertex * 16;
            const float distance = x*read_float(point) + y*read_float(point+4) +
                                   nz*read_float(point+8) + d;
            require(distance > -.00001f && distance < .00001f, "edge point lies on its plane");
        }
    }
    require(read_word(ls, 0x16580) == (camera_z ? 0xbf800000u : 0x3f800000u),
            "orientation follows camera side");
}

static void reject_occluder(void) {
    memcpy(original, ls, sizeof(ls));
    require(!motorstorm_us_visibility_occluder(ls, 0, 0x3f000), "unsupported occluder rejected");
    require(!memcmp(ls, original, sizeof(ls)), "occluder rejection is transactional");
}

extern unsigned long long vis_fast_used, vis_fast_declined, vis_scope_batches;

static uint32_t random_state;

static uint32_t next_random(void) {
    random_state = random_state * 1664525u + 1013904223u;
    return random_state;
}

// One value in eight is a special value: both zeros, one and minus one,
// both infinities, a NaN, denormals, 2^127 and 2^-127.
static uint32_t random_float(void) {
    static const uint32_t special[] = { 0, 0x80000000, 0x3f800000, 0xbf800000, 0x7f800000, 0xff800000,
                                        0x7fc00000, 1, 0x80000001, 0x00800000, 0x7f000000, 0x4e800000,
                                        0x0e800000 };
    if (next_random() % 8 == 0) return special[next_random() % 13];
    return (next_random() & 0x807fffffu) | ((next_random() % 253u + 1u) << 23);
}

extern uint32_t (*vis_test_mul)(uint32_t, uint32_t);
extern uint32_t (*vis_test_add)(uint32_t, uint32_t);
extern uint32_t (*vis_test_madd)(uint32_t, uint32_t, uint32_t, uint32_t);

static void require_same(uint32_t scoped, uint32_t plain, uint32_t scalar, const char* name, uint32_t a,
                         uint32_t b, uint32_t c, uint32_t negate_product) {
    if (scoped == plain && plain == scalar) return;
    fprintf(stderr, "FAIL: %s(0x%08x, 0x%08x, 0x%08x, 0x%08x): scoped 0x%08x, plain 0x%08x, scalar path 0x%08x\n",
            name, a, b, c, negate_product, scoped, plain, scalar);
    exit(1);
}

// Each wrapper three times: in a float scope, outside a scope, and as the
// scalar path of the runtime. The three values must be the same bits.
static void compare_operands(uint32_t a, uint32_t b, uint32_t c, uint32_t negate_product) {
    const uint32_t plain_mul = vis_test_mul(a, b), plain_add = vis_test_add(a, b);
    const uint32_t plain_madd = vis_test_madd(a, b, c, negate_product);
    const uint64_t scope = spu_sf_simd_enter();
    const uint32_t scoped_mul = vis_test_mul(a, b), scoped_add = vis_test_add(a, b);
    const uint32_t scoped_madd = vis_test_madd(a, b, c, negate_product);
    spu_sf_simd_leave(scope);
    require_same(scoped_mul, plain_mul, spu_sf_mul(a, b), "mul", a, b, c, negate_product);
    require_same(scoped_add, plain_add, spu_sf_add(a, b), "add", a, b, c, negate_product);
    require_same(scoped_madd, plain_madd, spu_sf_madd(a, b, c, negate_product), "madd", a, b, c, negate_product);
}

static void op_differential(void) {
    // Zeros, denormals, the smallest and the largest normal value, values
    // next to 2^127, infinities, NaN, and common sizes.
    static const uint32_t boundary[] = {
        0x00000000, 0x80000000, 0x00000001, 0x80000001, 0x007fffff, 0x807fffff, 0x00800000, 0x80800000,
        0x00800001, 0x3f800000, 0xbf800000, 0x3f000000, 0x40000000, 0x7effffff, 0xfeffffff, 0x7f000000,
        0xff000000, 0x7f000001, 0x7f7fffff, 0xff7fffff, 0x7f7ffffe, 0x7f800000, 0xff800000, 0x7fc00000,
        0xffc00000, 0x4effffff, 0x4f000000, 0x0effffff, 0x0f000000, 0x3a83126e, 0x42c80000, 0x4479c000,
        0xc479c000, 0x4b18967f, 0x34000000, 0x4e6e0000 };
    const unsigned n = sizeof(boundary) / sizeof(boundary[0]);
    const unsigned long long used_before = vis_fast_used, declined_before = vis_fast_declined;
    static const uint32_t negations[] = { 0, 0x80000000u };   // no sign bit, and the sign bit of the product
    for (unsigned i = 0; i < n; ++i)
        for (unsigned j = 0; j < n; ++j)
            for (unsigned k = 0; k < n; ++k)
                for (unsigned q = 0; q < 2; ++q)
                    compare_operands(boundary[i], boundary[j], boundary[k], negations[q]);
    const unsigned long long boundary_used = vis_fast_used - used_before;
    enum { rounds = 2000000 };
    random_state = 0x1234567u;
    for (unsigned i = 0; i < rounds; ++i)
        compare_operands(random_float(), random_float(), random_float(), (next_random() & 1u) * 0x80000000u);
    require(boundary_used > 0 && vis_fast_declined > declined_before, "the fast form was used and declined");
    printf("fast forms used %llu times, declined %llu times\n", vis_fast_used, vis_fast_declined);
    puts("PASS boundary values and 2000000 random operands: scoped, plain and scalar path give the same bits");
}

// Float inputs only: the radii, the matrices, the planes and the limits.
static void randomize(unsigned seed) {
    static const unsigned regions[][2] = {
        { 0x16940, 0x16a00 }, { 0x16a10, 0x16a14 },
        { records, records + 4 }, { records + 20, records + 24 },
        { records + 40, records + 44 }, { records + 60, records + 64 },
        { matrices, matrices + 256 }, { spheres, spheres + 256 }, { boxes, boxes + 128 } };
    random_state = seed;
    for (unsigned r = 0; r < sizeof(regions) / sizeof(regions[0]); ++r)
        for (unsigned address = regions[r][0]; address < regions[r][1]; address += 4)
            write_word(address, random_float());
    write_word(0x16910, next_random() % 2);
    write_word(0x16920, next_random() % 2);
    write_word(0x16930, next_random() % 2);
    write_word(0x16a20, next_random() % 2);
    write_word(0x168c0, next_random() % 3);
}

/* 2 when the last batch took the fast form, else 1. */
static int form_since(unsigned long long scopes_before) { return vis_scope_batches > scopes_before ? 2 : 1; }

static int classify(int scoped) {
    int result;
    if (!scoped) return motorstorm_us_visibility_classify(ls, 4, 0, NULL, NULL);
    const uint64_t scope = spu_sf_simd_enter();
    result = motorstorm_us_visibility_classify(ls, 4, 0, NULL, NULL);
    spu_sf_simd_leave(scope);
    return result;
}

/* The occluder table of the job has 144 entries, and a track uses more than 64
   of them at a time. Only the last one of the list hides the objects. */
static void occluder_count(unsigned count, uint32_t last_distance) {
    configure();
    write_word(0x16930, 0x01010101);
    write_word(0x266e0, count);
    for (unsigned i = 0; i < count; ++i) {
        const unsigned index = (count - 1 - i) % 144, planes = 0x1bbe0 + 304 * index;
        write_word(0x266f0 + 4 * i, index);
        write_word(planes + 12, i + 1 == count ? last_distance : 0xc2c80000);   // -100: hides nothing
        write_word(planes + 288, 1);
    }
}

static void occluder_counts(void) {
    static const unsigned counts[] = {1, 64, 65, 90, 144};
    for (unsigned i = 0; i < sizeof(counts) / sizeof(counts[0]); ++i)
        for (unsigned hides = 0; hides < 2; ++hides) {
            const uint32_t distance = hides ? 0x42c80000 : 0xc2c80000;
            occluder_count(counts[i], distance);
            require(classify(0), "batch with this number of occluders accepted");
            require((read_word(ls, 0x16870) == 0) == hides, "the last occluder of the list decides");
            memcpy(original, ls, sizeof(ls));
            occluder_count(counts[i], distance);
            require(classify(1) && !memcmp(ls, original, sizeof(ls)), "scoped and plain path agree on the occluders");
        }
    occluder_count(145, 0xc2c80000);
    reject(4);
    puts("PASS 1 to 144 occluders, 145 refused");
}

static void differential(void) {
    const unsigned rounds = 400;
    unsigned used = 0, declined = 0;
    for (unsigned seed = 1; seed <= rounds; ++seed) {
        configure();
        randomize(seed);
        const unsigned long long used_before_plain = vis_fast_used;
        const int plain = classify(0);
        require(vis_fast_used == used_before_plain, "a round outside a float scope used the fast form");
        memcpy(original, ls, sizeof(ls));
        configure();
        randomize(seed);
        const unsigned long long used_before = vis_fast_used, declined_before = vis_fast_declined;
        const unsigned long long scopes_before = vis_scope_batches;
        const int fast = classify(1);
        require(plain == 1, "a round outside a float scope reports the plain form");
        require(fast == form_since(scopes_before), "the result names the form that ran");
        if ( memcmp(ls, original, sizeof(ls)) != 0) {
            unsigned address = 0;
            while (address + 4 <= sizeof(ls) && read_word(ls, address) == read_word(original, address)) address += 4;
            fprintf(stderr, "FAIL: seed %u, result %d against %d, first difference at 0x%x: 0x%08x against 0x%08x\n",
                    seed, fast, plain, address, read_word(ls, address), read_word(original, address));
            exit(1);
        }
        used += vis_fast_used > used_before;
        declined += vis_fast_declined > declined_before;
    }
    require(used == rounds, "every scoped round used the fast form");
    require(declined > 0, "a special value made the fast form decline");
    printf("fast forms used %llu times, declined %llu times\n", vis_fast_used, vis_fast_declined);
    puts("PASS 400 random batches: the scoped fast forms give the bits of the scalar path");
}

/* One of n. The low bits of the generator repeat after a few numbers. */
static unsigned pick(unsigned n) { return (next_random() >> 12) % n; }
static float between(float low, float high) { return low + (high - low) * (float)(next_random() >> 8) / 16777215.0f; }
static void write_float(unsigned address, float value) {
    uint32_t bits;
    memcpy(&bits, &value, sizeof(bits));
    write_word(address, bits);
}
static void write_plane(unsigned address, float low, float high) {
    const float x = between(-1, 1), y = between(-1, 1), z = between(-1, 1);
    write_float(address, x); write_float(address + 4, y); write_float(address + 8, z);
    write_float(address + 12, between(low, high));
}

/* Objects, a camera and occluders of the size that a race has, so that each
   test keeps some objects and drops others. The values of randomize() end
   nearly every object at its first test. With many_planes the occluders have
   8 to 18 planes, the largest number that the job admits. */
static void scene(unsigned seed, int many_planes) {
    configure();
    random_state = seed * 2654435761u | 1u;
    ls[0x16910] = pick(2);       // size test
    ls[0x16920] = pick(4) != 0;  // frustum
    ls[0x16930] = 1;                       // occluders
    ls[0x16a20] = pick(2);       // size by depth
    write_word(0x168c0, pick(2));   // 0: LOD by the size on the screen
    for (unsigned kind = 0; kind < 12; ++kind) {
        write_float(0x165f0 + 4 * kind, between(200, 2000));
        write_float(0x165c0 + 4 * kind, between(20, 200));
        write_float(0x16500 + 4 * kind, between(1, 200));
    }
    write_float(0x16950, between(.5f, 2)); write_float(0x16900, between(.01f, .5f));
    write_float(0x16a00, between(.01f, .3f)); write_float(0x16a10, between(.01f, .3f));
    static const unsigned towards[] = { 0x16940, 0x169f0 };   // the planes of the LOD and of the depth
    for (unsigned i = 0; i < 2; ++i) {
        write_float(towards[i] + 8, 1); write_float(towards[i] + 12, between(0, 20));
    }
    for (unsigned lane = 0; lane < 4; ++lane) {
        write_float(0x16ab0 + 20 * lane, 1); write_float(0x16a70 + 20 * lane, 1);
    }
    write_float(0x164a0, 1); write_float(0x16494, 1);
    write_float(0x16968, between(-30, -10)); write_float(0x16978, 1);   // the cone of the camera
    write_float(0x16988, between(.3f, .9f)); write_float(0x1698c, between(.3f, .9f));
    write_float(0x16990, between(.3f, .9f));
    for (unsigned i = 0; i < 5; ++i) write_plane(0x169a0 + 16 * i, -30, -4);
    const unsigned occluders = 1 + pick(6);
    write_word(0x266e0, occluders);
    for (unsigned i = 0; i < occluders; ++i) {
        const unsigned planes = many_planes ? 8 + pick(11) : 1 + pick(7);
        write_word(0x266f0 + 4 * i, i);
        write_word(0x1bbe0 + 304 * i + 288, planes);
        for (unsigned j = 0; j < planes; ++j) 
            write_plane(0x1bbe0 + 304 * i + 16 * j, many_planes ? 4 : -2, 14);
    }
    for (unsigned i = 0; i < 4; ++i) {
        write_float(records + 20 * i, between(.1f, 5)); write_float(records + 20 * i + 4, between(0, 1));
        write_word(records + 20 * i + 8, (1 + pick(7)) << 16 | pick(12));
        write_word(records + 20 * i + 12, 1 | (pick(3)) << 1);
        for (unsigned column = 0; column < 4; ++column)
            for (unsigned lane = 0; lane < 3; ++lane)
                write_float(matrices + 64 * i + 16 * column + 4 * lane,
                            column == 3 ? between(-8, 8) : (column == lane) + between(-.4f, .4f));
        for (unsigned lane = 0; lane < 3; ++lane) write_float(spheres + 16 * i + 4 * lane, between(-1, 1));
        write_float(spheres + 16 * i + 12, between(.1f, 4));
        for (unsigned lane = 0; lane < 3; ++lane) write_float(boxes + 64 * i + 4 * lane, between(-1, 1));
        for (unsigned axis = 0; axis < 3; ++axis) {
            write_float(boxes + 64 * i + 16 * (axis + 1) + 4 * axis, 1);
            write_float(boxes + 64 * i + 16 * (axis + 1) + 12, between(.05f, 3));
        }
    }
}

static void scenes(int many_planes) {
    enum { rounds = 20000 };
    unsigned total[5] = {0};
    for (unsigned seed = 1; seed <= rounds; ++seed) {
        scene(seed, many_planes);
        const int plain = classify(0);
        memcpy(original, ls, sizeof(ls));
        for (unsigned i = 0; i < 5; ++i) total[i] += read_word(ls, stats + 4 * i);
        scene(seed, many_planes);
        const unsigned long long scopes_before = vis_scope_batches;
        const int fast = classify(1);
        if (plain != 1 || fast != form_since(scopes_before) || memcmp(ls, original, sizeof(ls))) {
            fprintf(stderr, "FAIL: scene %u with %s planes, result %d against %d\n", seed,
                    many_planes ? "8 to 18" : "1 to 7", fast, plain);
            exit(1);
        }
    }
    // Occluded, outside of the view, too small, visible: each of them often.
    for (unsigned i = 0; i < 4; ++i) require(total[i] > rounds / 20, "each result of the job comes up");
    printf("PASS %u scenes, occluders of %s planes: the fast path equals the plain one "
           "(%u occluded, %u outside, %u too small, %u visible)\n",
           (unsigned)rounds, many_planes ? "8 to 18" : "1 to 7", total[0], total[1], total[2], total[3]);
}

typedef struct { unsigned calls; MotorstormVisibilityFlush flush; uint8_t payload[16384]; } Published;

static void keep_publication(const MotorstormVisibilityFlush* flush, void* opaque) {
    Published* kept = opaque;
    ++kept->calls;
    kept->flush = *flush;
    memcpy(kept->payload, flush->payload, sizeof(kept->payload));
}

/* The primary list is one entry short of full, so the first object that enters
   it publishes the list in the middle of the batch. */
static int publish_scene(unsigned seed, int scoped, Published* kept) {
    memset(kept, 0, sizeof(*kept));
    scene(seed, 0);
    write_word(0x16870, 4095);
    write_word(0x16854, 0x10000);
    write_word(0x167c0, 1);
    write_word(0x167d0, 34);
    write_word(primary, seed);
    const uint64_t scope = scoped ? spu_sf_simd_enter() : 0;
    const int result = motorstorm_us_visibility_classify(ls, 4, 7, keep_publication, kept);
    if (scoped) spu_sf_simd_leave(scope);
    return result;
}

static void publications(void) {
    enum { rounds = 5000 };
    static Published plain, fast;
    unsigned published = 0, continued = 0;
    for (unsigned seed = 1; seed <= rounds; ++seed) {
        require(publish_scene(seed, 0, &plain) == 1, "batch with a nearly full list accepted");
        memcpy(original, ls, sizeof(ls));
        const unsigned long long scopes_before = vis_scope_batches;
        const int form = publish_scene(seed, 1, &fast);   /* before form_since, which reads its counter */
        require(form == form_since(scopes_before), "batch with a nearly full list accepted inside the float scope");
        require(fast.calls == plain.calls && fast.flush.local_address == plain.flush.local_address &&
                fast.flush.high_address == plain.flush.high_address &&
                fast.flush.low_address == plain.flush.low_address && fast.flush.tag == plain.flush.tag &&
                !memcmp(fast.payload, plain.payload, sizeof(plain.payload)),
                "the fast path publishes the list of the plain one");
        require(!memcmp(ls, original, sizeof(ls)), "the fast path continues the batch after a publication");
        published += plain.calls;
        continued += plain.calls && read_word(ls, 0x16870);
    }
    require(published > rounds / 20 && continued > rounds / 50, "publications in the middle of a batch come up");
    printf("PASS %u publications inside and outside the float scope, %u with entries after them\n",
           published, continued);
}

/* The authored case of a publication: object 0 fills the list, object 1 follows. */
static void authored_publication(int scoped) {
    configure();
    write_word(0x16870, 4095);
    write_word(0x16854, 0x10000);
    write_word(0x167c0, 1);
    write_word(0x167d0, 34);
    write_word(primary, 19);
    if (!scoped) reject(4);
    unsigned calls = 0;
    const uint64_t scope = scoped ? spu_sf_simd_enter() : 0;
    const int accepted = motorstorm_us_visibility_classify(ls, 4, 7, publication, &calls);
    if (scoped) spu_sf_simd_leave(scope);
    require(accepted, "flush batch accepted");
    require(calls == 1 && read_word(ls, 0x16870) == 0 && read_word(ls, 0x167c0) == 2 &&
            read_word(ls, secondary + 4) == 101,
            scoped ? "counter reset and continued classification inside the float scope"
                   : "counter reset and continued classification");
}

static void refused(unsigned count, const char* reason) {
    const char* actual = motorstorm_us_visibility_refusal(ls, count);
    require(actual && !strcmp(actual, reason), reason);
}

/* The job places its buffers after its fixed data, at an address that differs
   from track to track. The lowest one gives the same results; a buffer over
   the fixed data is refused. */
static void buffer_position(void) {
    enum { end = 0x3b000, lowest = 0x27010, distance = stats - lowest };
    static const unsigned pointers[] = {0x16880, 0x16890, 0x168a0, 0x168b0, 0x16b30, 0x16b40, 0x16b50, 0x16b60};
    static uint8_t expected[sizeof(ls)];
    for (unsigned seed = 1; seed <= 100; ++seed) {
        configure();
        randomize(seed);
        require(classify(0), "batch at the first position");
        memcpy(expected, ls, sizeof(ls));
        configure();
        randomize(seed);
        memmove(ls + lowest, ls + stats, end - stats);
        for (unsigned i = 0; i < 8; ++i) {
            write_word(pointers[i], read_word(ls, pointers[i]) - distance);
            memcpy(expected + pointers[i], ls + pointers[i], 4);
        }
        require(!motorstorm_us_visibility_refusal(ls, 4), "batch at the lowest position is supported");
        require(classify(0), "batch at the lowest position");
        require(!memcmp(ls, expected, lowest) && !memcmp(ls + lowest, expected + stats, end - stats),
                "results do not depend on the position of the buffers");
    }
    write_word(0x16880, lowest - 16);
    refused(4, "batch layout");
    configure();
    refused(0, "empty batch");
    write_word(0x16870, 4095);
    refused(4, "flushing batch");
    puts("PASS 100 random batches at the lowest buffer position, named refusals");
}

int main(void) {
    occluder_geometry(0);
    occluder_geometry(0x40000000);
    output_order();
    const uint64_t scope = spu_sf_simd_enter();
    output_order();
    occluder_geometry(0);
    occluder_geometry(0x40000000);
    spu_sf_simd_leave(scope);
    occluder_counts();
    op_differential();
    differential();
    scenes(0);
    scenes(1);
    publications();
    buffer_position();

    configure();
    reject(257);
    write_word(0x16b50, records);
    reject(4);
    configure();
    write_word(0x17bc0, 2047);
    reject(4);
    configure();
    write_word(records + 8, 0x1000c);
    reject(4);
    authored_publication(0);
    authored_publication(1);
    authored_occluder(0); write_word(0x27400, 16); reject_occluder();
    authored_occluder(0); write_word(0x27404, 18); reject_occluder();
    authored_occluder(0); write_word(0x28200, 3); reject_occluder();
    authored_occluder(0); write_word(0x28300, 3); reject_occluder();
    authored_occluder(0); write_word(0x166e0, 0x3f000); reject_occluder();
    puts("PASS authored occluder geometry, orientation, edge parity and transactional rejection");
    puts("PASS native visibility batch order, radius, transactional admission and 16 KiB publication");
    // The check tests the broken forms of the fast path only where this path runs.
    printf("fast path took %llu batches\n", vis_scope_batches);
    return 0;
}
