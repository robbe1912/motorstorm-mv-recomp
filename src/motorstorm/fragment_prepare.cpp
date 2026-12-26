// The game reads every shader of a track, a vehicle or a menu while it loads
// (evo::renderer::Shader::Variant::Program::Read, 0x7A8B58). This hook hands the
// microcode of each fragment and vertex program to the renderer, which compiles it in the
// background before the first draw. RSX_SHADER_PREPARE=1 enables it.
// Guest addresses are those of the debug ELF.
#include "ppu_recomp.h"
#include <cstdint>
#include <cstdlib>
#include <cstring>

void game_original_program_read(ppu_context*);
extern "C" uint8_t* vm_base;
struct rsx_shader_prepare_depth { std::uint32_t unit, width, height, resource_width, resource_height; };
extern "C" int rsx_shader_prepare_fragment(const void* ucode, std::uint32_t max_bytes, std::uint32_t ctrl,
                                           std::uint32_t cube_mask, const rsx_shader_prepare_depth* depth);
extern "C" int rsx_shader_prepare_vertex(const void* ucode, std::uint32_t max_bytes, std::uint32_t slot);

namespace {
bool enabled() {
    static const bool value = [] {
        const char* mode = std::getenv("RSX_SHADER_PREPARE");
        return mode && !std::strcmp(mode, "1");
    }();
    return value;
}

// The renderer reads shadow maps as depth textures only with RSX_DEPTH_TEXTURE=1.
bool depth_textures() {
    static const bool value = [] {
        const char* mode = std::getenv("RSX_DEPTH_TEXTURE");
        return mode && !std::strcmp(mode, "1");
    }();
    return value;
}

std::uint32_t be16(const std::uint8_t* p) { return std::uint32_t(p[0]) << 8 | p[1]; }
std::uint32_t be32(const std::uint8_t* p) { return be16(p) << 16 | be16(p + 2); }

// The title's own program format, "SHO" 8, all offsets from its start:
//   +0x04 u32 kind, 0 = vertex program, 1 = fragment program
//   +0x0E u16 number of samplers
//   +0x14 u16 offset of the samplers, 8 bytes each: u32 name hash, u16 0, u16 texture unit
//   +0x16 u16 offset of the GPU part: u32 microcode bytes, u32 input mask, u32 shader control,
//         u32 0, u32 offset of the microcode from the GPU part
//         of a vertex program: u16 instructions, u16 first store slot, u32 registers, u32 input mask,
//         u32 output mask, u16 end and u16 offset of the microcode from the GPU part
enum : std::uint32_t { kMagic = 0x53484F08, kVertex = 0, kFragment = 1, kHeaderBytes = 0x18, kGpuBytes = 0x14 };

// The name hash is the inverted CRC-32 of the sampler name. The format does not
// say which samplers are cube or volume textures; in this title the name does.
constexpr std::uint32_t kCubeNames[] = {
    0x779FE08A,  // diffuseMap (light probe)
    0xBDC2AFC4,  // specularMap (light probe)
    0x0DEF1D51,  // mudDistributionMap
};
constexpr std::uint32_t kVolumeNames[] = {
    0x9F7BF7D4,  // particleNormalMap3D
    0x22AC0F24,  // particleDiffuseMap3D
    0xC27673C0,  // ambOccVol
};
constexpr std::uint32_t kShadowName = 0x1F036CE0;  // shadMap
// Every shadow pass draws 1024x1024 into a surface that the renderer keeps at 2048x2048.
constexpr std::uint32_t kShadowSize = 1024, kShadowSurface = 2048;

template <std::size_t N> bool among(const std::uint32_t (&names)[N], std::uint32_t name) {
    for (std::uint32_t candidate : names)
        if (candidate == name) return true;
    return false;
}

void prepare_vertex(const std::uint8_t* gpu, std::uint32_t size) {
    const std::uint32_t bytes = 16 * be16(gpu), slot = be16(gpu + 2), end = be16(gpu + 16), ucode = be16(gpu + 18);
    // Two fields give the length; a program where they differ is not in this format.
    if (!bytes || end > size || ucode + bytes != end) return;
    rsx_shader_prepare_vertex(gpu + ucode, bytes, slot);
}

void prepare(const std::uint8_t* blob, std::uint32_t size) {
    if (size < kHeaderBytes || be32(blob) != kMagic) return;
    const std::uint32_t kind = be32(blob + 4), gpu = be16(blob + 0x16);
    if (gpu > size || size - gpu < kGpuBytes) return;
    if (kind == kVertex) return prepare_vertex(blob + gpu, size - gpu);
    if (kind != kFragment) return;
    const std::uint32_t samplers = be16(blob + 0x0E), list = be16(blob + 0x14);
    if (list > size || samplers > (size - list) / 8) return;
    const std::uint32_t bytes = be32(blob + gpu), ctrl = be32(blob + gpu + 8), ucode = be32(blob + gpu + 16);
    if (ucode > size - gpu || bytes > size - gpu - ucode || bytes < 16) return;
    std::uint32_t cube = 0;
    rsx_shader_prepare_depth shadow = {};
    for (std::uint32_t i = 0; i < samplers; ++i) {
        const std::uint8_t* sampler = blob + list + 8 * i;
        const std::uint32_t name = be32(sampler), unit = be16(sampler + 6);
        if (unit >= 16) continue;
        if (among(kCubeNames, name)) cube |= 1u << unit;
        if (among(kVolumeNames, name)) cube |= 1u << (16 + unit);
        if (name == kShadowName && depth_textures())
            shadow = {unit, kShadowSize, kShadowSize, kShadowSurface, kShadowSurface};
    }
    rsx_shader_prepare_fragment(blob + gpu + ucode, bytes, ctrl, cube, shadow.width ? &shadow : nullptr);
}
}

void motorstorm_program_read(ppu_context* context) {
    const std::uint32_t program = static_cast<std::uint32_t>(context->gpr[3]);
    game_original_program_read(context);
    if (!enabled() || !program) return;
    // Program: +4 the loaded bytes, +8 their size.
    const std::uint32_t blob = be32(vm_base + program + 4), size = be32(vm_base + program + 8);
    if (blob && size <= 0x100000u && blob <= 0xFFFFFFFFu - size) prepare(vm_base + blob, size);
}
