// The pre-test of the particle box loop (MS_PARTICLE_BOX_REJECT) against the kernel of the native
// batch, which reproduces the arithmetic of the original loop.
#include "../../src/motorstorm/particle_box_collision_adapter.cpp"
#include <cassert>
#include <cmath>
#include <cstdlib>
#include <initializer_list>

static const char* reject_text = "0";
static unsigned generation, loop_records;
static uint32_t bits_of(float value) { uint32_t result; std::memcpy(&result, &value, 4); return result; }

// Stands in for the lifted symbols. The loop handles one record in one call and then transfers to
// the bound symbol, as the miss path of the lifted loop does, or to the epilogue.
extern "C" {
void bound_loop(spu_context* c) { motorstorm_particle_collision_batch(c); }
void jobmod_556b30b5e654_e12e20_spu_func_0000ABEC(spu_context* c) { c->pc = c->gpr[0]._u32[0]; g_spu_trampoline_fn = nullptr; }
void game_original_particle_collision_loop(spu_context* c) {
    ++loop_records;
    uint8_t* ls = c->ls;
    const uint32_t header = c->gpr[81]._u32[0], shape = c->gpr[82]._u32[0], stack = c->gpr[1]._u32[0];
    const uint32_t records = stage_be32(ls + header + 4), record = records + c->gpr[80]._u32[0];
    MotorstormCollisionParticle particle = {load_vector(ls, record), load_vector(ls, record + 48), stage_be32(ls + record + 100)};
    MotorstormCollisionBox box;
    for (unsigned i = 0; i < 4; ++i)
        for (unsigned lane = 0; lane < 4; ++lane) box.columns[i].component[lane] = c->gpr[91 - i]._u32[lane];
    box.half_extent = load_vector(ls, shape + 80); box.motion = load_vector(ls, shape + 96);
    box.step = stage_be32(ls + header + 1780); box.contact_metadata = stage_be32(ls + shape + 112);
    static MotorstormCollisionResult result;
    // The SPU reads a denormal as zero; the kernel declines it.
    for (auto* vector : {&particle.position, &particle.motion})
        for (uint32_t& word : vector->component) if (!(word & 0x7f800000u)) word &= 0x80000000u;
    // The kernel declines numbers that only the SPU counts as numbers. Such a record belongs to the
    // loop, so it leaves a mark here: a hit with its own offset as the contact.
    if (!motorstorm_particle_box_contacts(&particle, 1, &box, &result)) {
        result.hit[0] = 1;
        for (uint32_t& word : result.contact[0].component) word = record;
    }
    if (result.hit[0]) {
        for (unsigned lane = 0; lane < 4; ++lane) store(ls, stack + 32 + lane * 4, result.contact[0].component[lane]);
        const uint32_t used = stage_be32(ls + header + 684);
        if (used < stage_be32(ls + header + 688)) {
            std::memcpy(ls + stage_be32(ls + header + 692) + used * 16, ls + stack + 32, 16);
            store(ls, header + 684, used + 1);
        }
        if (ls[shape + 116]) {
            const uint32_t remaining = stage_be32(ls + header + 8) - 1;
            store(ls, header + 8, remaining);
            std::memmove(ls + record, ls + records + remaining * 128, 128);
        }
    }
    for (unsigned lane = 0; lane < 4; ++lane) { c->gpr[85]._u32[lane] += 1; c->gpr[80]._u32[lane] -= 128; }
    const bool end = c->gpr[85]._u32[0] == c->gpr[86]._u32[0];
    c->pc = end ? 0xabec : 0xa87c;
    g_spu_trampoline_fn = end ? jobmod_556b30b5e654_e12e20_spu_func_0000ABEC : bound_loop;
}
int game_particle_collision_code_matches(const spu_context*) { return 1; }
const char* motorstorm_particle_fixture_option(const char* name) {
    return !std::strcmp(name, REJECT_OPTION) ? reject_text : nullptr;
}
unsigned motorstorm_particle_fixture_generation() { return generation; }
thread_local void (*g_spu_trampoline_fn)(spu_context*) = nullptr;
int g_spu_ls_watch_n = 0;
void spu_indirect_branch(spu_context*) { std::abort(); }
}

static uint64_t state = 88172645463325252ull;
static uint32_t random_bits() { state ^= state << 13; state ^= state >> 7; state ^= state << 17; return uint32_t(state >> 16); }
static double unit() { return random_bits() / 4294967296.0; }
static double spread(double range) { return range * (2 * unit() - 1); }

constexpr uint32_t HEADER = 0x24000, SHAPE = 0x20000, STACK = 0x3e000, EVENTS = 0x30000, RECORDS = 0x26000;
static spu_context source, reference, candidate;

// A batch with a turned box and records around it. Every second batch puts the records at the
// limit of the reach of the box, where rounding decides.
static uint32_t setup(unsigned sample) {
    std::memset(&source, 0, sizeof source);
    source.ls = source.ls_store;
    uint8_t* ls = source.ls;
    const uint32_t count = 1 + random_bits() % 200;
    double q[4], length = 0;
    for (double& x : q) { x = spread(1); length += x * x; }
    for (double& x : q) x /= std::sqrt(length);
    const double a = q[0], b = q[1], c = q[2], d = q[3];
    const double axis[3][3] = {{1 - 2 * (c * c + d * d), 2 * (b * c - a * d), 2 * (b * d + a * c)},
                               {2 * (b * c + a * d), 1 - 2 * (b * b + d * d), 2 * (c * d - a * b)},
                               {2 * (b * d - a * c), 2 * (c * d + a * b), 1 - 2 * (b * b + c * c)}};
    const double center[3] = {spread(2000), spread(200), spread(2000)}, extent[3] = {3 * unit(), 2 * unit(), 4 * unit()};
    const double box_motion[3] = {spread(40), spread(5), spread(40)}, step = random_bits() % 4 ? 1 / 60.0 : unit() * .1;
    for (unsigned k = 0; k < 3; ++k) {
        store(ls, SHAPE + 80 + k * 4, bits_of(float(extent[k])));
        store(ls, SHAPE + 96 + k * 4, bits_of(float(box_motion[k])));
        // Column k holds the world axis k in the space of the box, column 3 the origin.
        for (unsigned row = 0; row < 3; ++row) source.gpr[91 - k]._u32[row] = bits_of(float(axis[row][k]));
        source.gpr[88]._u32[k] = bits_of(float(-(axis[k][0] * center[0] + axis[k][1] * center[1] + axis[k][2] * center[2])));
    }
    // A box with one very large number: sums of the host then reach their limit.
    static const uint32_t large[] = {0x7f7fffff, 0x7e800000, 0x5f000000, 0xff7fffff, 0xfe800000};
    if (sample % 7 == 3) source.gpr[88 + random_bits() % 4]._u32[random_bits() % 3] = large[random_bits() % 5];
    source.gpr[88]._u32[3] = 0x3f800000;
    store(ls, SHAPE + 112, random_bits()); ls[SHAPE + 116] = random_bits() & 1;
    for (uint32_t i = 0; i < count; ++i) {
        double origin[3], motion[3];
        for (unsigned k = 0; k < 3; ++k) { origin[k] = spread(extent[k] * (i % 3 ? 1.6 : 20) + .5); motion[k] = spread(i % 2 ? 30 : 3); }
        if (sample % 2) {
            const unsigned k = random_bits() % 3;
            origin[k] = (random_bits() & 1 ? 1 : -1) * (extent[k] + std::fabs(motion[k] * step)) * (1 + spread(i % 2 ? 2e-5 : 1e-3));
            motion[k] = (origin[k] > 0 ? -1 : 1) * std::fabs(motion[k]);
        }
        const uint32_t record = RECORDS + i * 128;
        for (unsigned word = 0; word < 128; word += 4) store(ls, record + word, random_bits());
        for (unsigned k = 0; k < 3; ++k) {
            const double moved = box_motion[k] + motion[0] * axis[0][k] + motion[1] * axis[1][k] + motion[2] * axis[2][k];
            store(ls, record + k * 4, bits_of(float(center[k] + origin[0] * axis[0][k] + origin[1] * axis[1][k] + origin[2] * axis[2][k])));
            store(ls, record + 48 + k * 4, bits_of(float(i % 11 ? moved : box_motion[k])));
        }
        store(ls, record + 100, random_bits() % 5 ? 1 + random_bits() % 7 : 0);
        // Numbers that the host reads as infinity or NaN, the largest numbers and denormals.
        static const uint32_t odd[] = {0x7f800000, 0xff800001, 0x7fffffff, 0x7f7fffff, 1, 0x80000000, 0x5f000000};
        if (sample % 5 == 0 && i % 4 == 0) store(ls, record + (random_bits() & 1 ? 48 : 0) + 4 * (random_bits() % 3), odd[random_bits() % 7]);
    }
    const uint32_t capacity = random_bits() % 3 ? 64 : random_bits() % 4, used = capacity ? random_bits() % (capacity + 1) : 0;
    store(ls, HEADER + 4, RECORDS); store(ls, HEADER + 8, count); store(ls, HEADER + 12, 256);
    store(ls, HEADER + 684, used); store(ls, HEADER + 688, capacity); store(ls, HEADER + 692, EVENTS);
    store(ls, HEADER + 1780, bits_of(float(step))); store(ls, STACK + 416, 0x12188);
    source.gpr[81]._u32[0] = HEADER; source.gpr[82]._u32[0] = SHAPE; source.gpr[1]._u32[0] = STACK;
    source.gpr[86] = spu_splat_u32(count); source.gpr[85] = spu_splat_u32(0); source.gpr[80] = spu_splat_u32((count - 1) * 128);
    source.gpr[0] = spu_splat_u32(0x12188); source.pc = 0xa87c;
    source.status = SPU_STATUS_RUNNING; source.int_enable = 1; source.event_mask = 2;
    return count;
}
static void run(spu_context& target, const char* mode) {
    reject_text = mode; ++generation;
    std::memcpy(&target, &source, sizeof source);
    target.ls = target.ls_store;
    g_spu_trampoline_fn = bound_loop;
    while (auto next = g_spu_trampoline_fn) { g_spu_trampoline_fn = nullptr; next(&target); }
}
static bool same() {
    return !std::memcmp(reference.ls_store, candidate.ls_store, sizeof reference.ls_store) && reference.pc == candidate.pc &&
           !std::memcmp(reference.gpr, candidate.gpr, sizeof reference.gpr);
}

int main() {
#ifdef MOTORSTORM_BOX_REJECT
    if (!motorstorm::game::supports_native_world_transforms()) { std::puts("SKIP particle box pre-test: no AVX2 and FMA on this host"); return 0; }
    unsigned long long all = 0, looped = 0, hits = 0;
    for (unsigned sample = 0; sample < 4000; ++sample) {
        const uint32_t count = setup(sample);
        loop_records = 0; run(reference, "0"); assert(loop_records == count);
        loop_records = 0; run(candidate, "1");
        if (!same()) { std::printf("FAIL sample %u: the pre-test skipped a record that hits\n", sample); return 1; }
        all += count; looped += loop_records;
        hits += stage_be32(reference.ls + HEADER + 684) - stage_be32(source.ls + HEADER + 684);
        if (sample % 40 == 0) {
            const auto before = reject_compared.load();
            run(candidate, "shadow"); assert(same());
            assert(reject_compared.load() == before + 1);
        }
    }
    assert(reject_batches.load() >= 4000 && !reject_fallbacks.load());
    assert(hits > 1000 && looped * 2 < all);
    // An extent of the box that is not a number of the host, and a list that load_frame() declines:
    // the loop gets every record.
    for (unsigned sample = 0; sample < 2; ++sample) {
        const uint32_t count = setup(1);
        if (sample) store(source.ls, HEADER + 692, RECORDS); else store(source.ls, SHAPE + 80, 0x7f800000);
        loop_records = 0; run(candidate, "1"); assert(loop_records == count);
        assert(reject_fallbacks.load() == sample + 1);
    }
    std::printf("PASS particle box pre-test: %llu records, %llu in the loop, %llu contacts, same local store and registers\n", all, looped, hits);
#else
    std::puts("SKIP particle box pre-test: not in this build");
#endif
}
