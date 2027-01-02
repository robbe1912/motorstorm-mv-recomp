// Authored program blobs in the title's "SHO" layout for src/motorstorm/fragment_prepare.cpp. No game data.
#include "ppu_recomp.h"
#include <cstdio>
#include <cstring>
#include <vector>

void motorstorm_program_read(ppu_context*);
static std::vector<std::uint8_t> memory(0x10000);
extern "C" { std::uint8_t* vm_base = memory.data(); }

static const std::uint32_t kProgram = 0x100, kBlob = 0x1000;
static std::vector<std::uint8_t> loaded;
static int originals, calls, vertices, starts;
void motorstorm_disc_shaders_start() { ++starts; }   // src/motorstorm/disc_shaders.cpp has its own check
static std::uint32_t seen_slot;
struct rsx_shader_prepare_depth { std::uint32_t unit, width, height, resource_width, resource_height; };
static std::uint32_t seen_offset, seen_bytes, seen_ctrl, seen_cube;
static rsx_shader_prepare_depth seen_depth;
static int ahead, plain_calls;
static bool plain_good = true;
extern "C" int rsx_shader_prepare_ahead(int on) { const int before = ahead; ahead = on; return before; }

static void put32(std::uint8_t* p, std::uint32_t v) {
    p[0] = std::uint8_t(v >> 24); p[1] = std::uint8_t(v >> 16); p[2] = std::uint8_t(v >> 8); p[3] = std::uint8_t(v);
}
static void put16(std::uint8_t* p, std::uint32_t v) { p[0] = std::uint8_t(v >> 8); p[1] = std::uint8_t(v); }
// The game function reads the blob, stores its address and size, and may change r3.
void game_original_program_read(ppu_context* context) {
    ++originals;
    std::memcpy(memory.data() + kBlob, loaded.data(), loaded.size());
    put32(memory.data() + kProgram + 4, kBlob);
    put32(memory.data() + kProgram + 8, std::uint32_t(loaded.size()));
    context->gpr[3] = 0xDEAD;
}
extern "C" int rsx_shader_prepare_fragment(const void* ucode, std::uint32_t bytes, std::uint32_t ctrl, std::uint32_t cube,
                                           const rsx_shader_prepare_depth* depth) {
    if (ahead) {   // the version without the shadow map, right after the one with it
        ++plain_calls; plain_good = plain_good && !depth && bytes == seen_bytes && ctrl == seen_ctrl && cube == seen_cube &&
            std::uint32_t(static_cast<const std::uint8_t*>(ucode) - memory.data() - kBlob) == seen_offset;
        return 1;
    }
    ++calls; seen_depth = depth ? *depth : rsx_shader_prepare_depth{};
    seen_offset = std::uint32_t(static_cast<const std::uint8_t*>(ucode) - memory.data() - kBlob);
    seen_bytes = bytes; seen_ctrl = ctrl; seen_cube = cube;
    return 1;
}
extern "C" int rsx_shader_prepare_vertex(const void* ucode, std::uint32_t bytes, std::uint32_t slot) {
    ++vertices; seen_bytes = bytes; seen_slot = slot;
    seen_offset = std::uint32_t(static_cast<const std::uint8_t*>(ucode) - memory.data() - kBlob);
    return 1;
}
struct Sampler { std::uint32_t name, unit; };
static const std::uint32_t kConstants = 2;
static std::vector<std::uint8_t> blob(std::uint32_t kind, const std::vector<Sampler>& samplers, std::uint32_t ctrl) {
    const std::uint32_t count = std::uint32_t(samplers.size()), list = 0x18 + 12 * kConstants, gpu = list + 8 * count, size = 48;
    std::vector<std::uint8_t> b(gpu + 0x20 + size);
    put32(&b[0], 0x53484F08); put32(&b[4], kind); put32(&b[8], 0x20000);
    put16(&b[0x0C], kConstants); put16(&b[0x0E], count);
    put16(&b[0x10], 0x18); put16(&b[0x12], 0x18); put16(&b[0x14], list); put16(&b[0x16], gpu);
    for (std::uint32_t i = 0; i < count; ++i) { put32(&b[list + 8 * i], samplers[i].name); put16(&b[list + 8 * i + 6], samplers[i].unit); }
    put32(&b[gpu], size); put32(&b[gpu + 4], 0xFFFE); put32(&b[gpu + 8], ctrl); put32(&b[gpu + 16], 0x20);
    return b;
}
// Vertex program: `count` instructions for store slot `slot`, after one literal constant.
static std::vector<std::uint8_t> vertex_blob(std::uint32_t count, std::uint32_t slot) {
    const std::uint32_t gpu = 0x20, ucode = 0x30;
    std::vector<std::uint8_t> b(gpu + ucode + 16 * count);
    put32(&b[0], 0x53484F08); put32(&b[4], 0); put32(&b[8], 0x20001); put32(&b[0x10], 0x00180020); put32(&b[0x14], 0x00200020);
    put16(&b[gpu], count); put16(&b[gpu + 2], slot); put32(&b[gpu + 4], 1); put32(&b[gpu + 8], 0x4000);
    put16(&b[gpu + 16], ucode + 16 * count); put16(&b[gpu + 18], ucode);
    return b;
}
static bool load(const std::vector<std::uint8_t>& data) {
    loaded = data; calls = vertices = originals = starts = plain_calls = 0;
    ppu_context context{}; context.gpr[3] = kProgram;
    motorstorm_program_read(&context);
    return originals == 1 && context.gpr[3] == 0xDEAD;
}
#define CHECK(x) do { if (!(x)) { std::printf("line %d: %s\n", __LINE__, #x); return 1; } } while (0)

static const std::uint32_t kDiffuse = 0x779FE08A, kSpecular = 0xBDC2AFC4, kMud = 0x0DEF1D51, kNormal3D = 0x9F7BF7D4,
                           kDiffuse3D = 0x22AC0F24, kOcclusion = 0xC27673C0, kShadow = 0x1F036CE0, kBase = 0x5B3909D5,
                           kMudSampler = 0xCD039FAA, kUnnamed = 0x69072034;

int main(int argc, char** argv) {
    const auto plain = blob(1, {{kBase, 0}, {kDiffuse, 14}, {kSpecular, 15}, {kMud, 2}, {kNormal3D, 1}, {kDiffuse3D, 4},
                                {kOcclusion, 5}, {kShadow, 13}, {kDiffuse, 100}}, 0x03008440u);
    if (argc > 1 && !std::strcmp(argv[1], "off")) {
        CHECK(load(plain) && calls == 0 && starts == 0);
        CHECK(load(vertex_blob(5, 0)) && vertices == 0);
        std::puts("fragment prepare: passed"); return 0;
    }
    CHECK(load(plain) && calls == 1 && starts == 1);
    CHECK(seen_offset == 0x18 + 24 + 8 * 9 + 0x20 && seen_bytes == 48);
    CHECK(seen_cube == 0x0032C004u);                     // cube 2, 14, 15; volume 1, 4, 5; unit 100 is ignored
    CHECK(seen_ctrl == 0x03008440u);
    const bool depth = argc > 1 && !std::strcmp(argv[1], "depth");
    CHECK(plain_calls == depth && plain_good && !ahead);
    ahead = 1;                                           // the scan of the disc has no hurry, and keeps that
    { ppu_context context{}; context.gpr[3] = kProgram; motorstorm_program_read(&context); }
    CHECK(ahead == 1 && plain_calls == (depth ? 3 : 1));
    ahead = 0;
    CHECK(load(plain));
    if (depth)
        CHECK(seen_depth.unit == 13 && seen_depth.width == 1024 && seen_depth.height == 1024 &&
              seen_depth.resource_width == 2048 && seen_depth.resource_height == 2048);
    else
        CHECK(seen_depth.width == 0);
    CHECK(load(blob(1, {{kMudSampler, 3}, {kUnnamed, 6}}, 0x02000400u)) && calls == 1 && seen_cube == 0x48u && plain_calls == 0);
    CHECK(load(blob(1, {{kBase, 0}}, 0x0200040Eu)) && calls == 1 && seen_ctrl == 0x0200040Eu && seen_cube == 0 && seen_depth.width == 0);
    CHECK(load(blob(1, {}, 0x02000400u)) && calls == 1 && seen_cube == 0);
    CHECK(load(blob(2, {}, 0x02000400u)) && calls == 0 && vertices == 0);   // no such kind
    CHECK(load(vertex_blob(5, 7)) && calls == 0 && vertices == 1 && seen_offset == 0x50 && seen_bytes == 80 && seen_slot == 7);
    CHECK(load(vertex_blob(0, 0)) && vertices == 0);
    auto odd = vertex_blob(5, 0); put16(&odd[0x20], 4); CHECK(load(odd) && vertices == 0);        // the two lengths differ
    odd = vertex_blob(5, 0); odd.resize(odd.size() - 1); CHECK(load(odd) && vertices == 0);        // cut short
    auto bad = plain; bad[3] = 7; CHECK(load(bad) && calls == 0);
    // A field that points outside the blob gives no call.
    for (std::uint32_t at : {0x0Eu, 0x14u, 0x16u}) { bad = plain; put16(&bad[at], 0xFFF0); CHECK(load(bad) && calls == 0); }
    const std::uint32_t gpu = 0x18 + 24 + 8 * 9;
    for (std::uint32_t at : {gpu, gpu + 16})
        for (std::uint32_t value : {0x7FFFFFF0u, 0xFFFFFFF0u}) { bad = plain; put32(&bad[at], value); CHECK(load(bad) && calls == 0); }
    CHECK(vertices == 0);
    bad = plain; put32(&bad[gpu], 0); CHECK(load(bad) && calls == 0);
    auto cut = plain; cut.resize(cut.size() - 1); CHECK(load(cut) && calls == 0);
    cut.resize(0x17); CHECK(load(cut) && calls == 0);
    std::puts("fragment prepare: passed");
    return 0;
}
