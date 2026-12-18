/*
 * Native shadow pass producer for issue #333 work package C.
 *
 * Two-level PPU hook (production ELF 3e68c72f8fbd6a30ef30d4535462cf70f1cc86d111f56574adb7dd2c255e0706):
 *   - Outer scope:  native_shadow_pass_scope -> func_00259880 (ShadowMapModule::GenShadowMap)
 *   - Inner list:   native_shadow_pass_list  -> func_00778E08 (evo::renderer::RenderList::Render)
 *
 * Thread ownership:
 *   - Runs exclusively on the PPU main render thread.
 *   - Never touches rsx_state (s_state) or D3D12 command list state.
 *   - Compiles [saved_cur, end_cur) into a ring slot, publishes with release
 *     semantics, and communicates with frame_clock via the sideband FIFO marker
 *     (native mode) or SPSC compare queue (compare mode).
 */
#include "main_split.h"          /* MS_RENDER_SPLIT: the parts of the render section */
#include "native_draw_list.h"
#ifndef MOTORSTORM_SHADOW_PASS_FIXTURE
#include "ppu_recomp.h"
#else
/* scripts/check_native_shadow_pass.py compiles this file without the lifted
 * guest tree. The fixture supplies its own ppu_context and guest memory. The
 * production build takes these from ppu_recomp.h (vm_read32 and vm_write32
 * are the fast memory accessors there). */
struct ppu_context;
extern "C" {
extern uint8_t* vm_base;
uint32_t vm_read32(uint64_t addr);
void vm_write32(uint64_t addr, uint32_t val);
}
#endif

#include <algorithm>
#include <atomic>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <memory>

void game_original_shadow_pass_scope(ppu_context* ctx);
void game_original_shadow_pass_list(ppu_context* ctx);

namespace {

/* Pinned guest addresses in production ELF (verified via elf_probe.py). */
constexpr uint32_t kDefaultMsContextAddr = 0x10276F24u; /* GcKernel::ms_context (+0 begin, +4 end, +8 current, +12 cb) */
constexpr uint32_t kDefaultMsCtrlPtrAddr = 0x102770C0u; /* GcKernel::ms_ctrl -> CellGcmControl { put, get, ref } */

/* RSX primitive constants (vendor/ps3recomp/libs/video/rsx_commands.h). */
constexpr uint32_t kRsxPrimTriangles     = 5u;
constexpr uint32_t kRsxPrimTriangleStrip = 6u;
constexpr uint32_t kRsxPrimTriangleFan   = 7u;
constexpr uint32_t kRsxPrimQuads     = 8u;

/* Size of rsx_state.vp_ucode. The decoder stores a word while cursor + 4 fits. */
constexpr uint32_t kVpUcodeBytes = 1024u * 16u;

/* NV4097 method constants (matching vendor/ps3recomp/libs/video/rsx_commands.h/.c). */
constexpr uint32_t kM_SetAlphaTestEnable      = 0x0304u;
constexpr uint32_t kM_SetAlphaFunc            = 0x0308u;
constexpr uint32_t kM_SetAlphaRef             = 0x030Cu;
constexpr uint32_t kM_SetBlendEnable          = 0x0310u;
constexpr uint32_t kM_SetBlendFuncSfactor     = 0x0314u;
constexpr uint32_t kM_SetBlendFuncDfactor     = 0x0318u;
constexpr uint32_t kM_SetBlendEquation        = 0x0320u;
constexpr uint32_t kM_SetColorMask            = 0x0324u;
constexpr uint32_t kM_SetStencilTestEnable    = 0x0328u;
constexpr uint32_t kM_SetStencilMask          = 0x032Cu;
constexpr uint32_t kM_SetStencilFunc          = 0x0330u;
constexpr uint32_t kM_SetStencilFuncRef       = 0x0334u;
constexpr uint32_t kM_SetStencilFuncMask      = 0x0338u;
constexpr uint32_t kM_SetStencilOpFail        = 0x033Cu;
constexpr uint32_t kM_SetStencilOpZfail       = 0x0340u;
constexpr uint32_t kM_SetStencilOpZpass       = 0x0344u;
constexpr uint32_t kM_SetBlendEnableMrt       = 0x036Cu;
constexpr uint32_t kM_SetColorMaskMrt         = 0x0370u;
constexpr uint32_t kM_SetScissorHoriz         = 0x08C0u;
constexpr uint32_t kM_SetScissorVert          = 0x08C4u;
constexpr uint32_t kM_SetFogMode              = 0x08CCu;
constexpr uint32_t kM_SetFogParam0            = 0x08D0u;
constexpr uint32_t kM_SetFogParam1            = 0x08D4u;
constexpr uint32_t kM_SetShaderProgram        = 0x08E4u;
constexpr uint32_t kM_SetVertexTexBase        = 0x0900u;
constexpr uint32_t kM_SetViewportHoriz        = 0x0A00u;
constexpr uint32_t kM_SetViewportVert         = 0x0A04u;
constexpr uint32_t kM_SetViewportOffsetBase   = 0x0A20u;
constexpr uint32_t kM_SetViewportScaleBase    = 0x0A30u;
constexpr uint32_t kM_SetPolyOffsetFillEnable = 0x0A68u;
constexpr uint32_t kM_SetDepthFunc            = 0x0A6Cu;
constexpr uint32_t kM_SetDepthMask            = 0x0A70u;
constexpr uint32_t kM_SetDepthTestEnable      = 0x0A74u;
constexpr uint32_t kM_SetPolyOffsetFactor     = 0x0A78u;
constexpr uint32_t kM_SetPolyOffsetBias       = 0x0A7Cu;
constexpr uint32_t kM_SetTransformProgramBase = 0x0B80u;
constexpr uint32_t kM_SetVertexAttrOffsetBase = 0x1680u;
constexpr uint32_t kM_SetVertexAttrFormatBase = 0x1740u;
constexpr uint32_t kM_SetBeginEnd             = 0x1808u;
constexpr uint32_t kM_DrawArrays              = 0x1814u;
constexpr uint32_t kM_SetIndexArrayAddress    = 0x181Cu;
constexpr uint32_t kM_SetIndexArrayDma        = 0x1820u;
constexpr uint32_t kM_DrawIndexArray          = 0x1824u;
constexpr uint32_t kM_SetCullFace             = 0x1830u;
constexpr uint32_t kM_SetFrontFace            = 0x1834u;
constexpr uint32_t kM_SetCullFaceEnable       = 0x183Cu;
constexpr uint32_t kM_SetTexControl3Base      = 0x1840u;
constexpr uint32_t kM_SetVertexData2FBase     = 0x1880u;
constexpr uint32_t kM_SetVertexData2SBase     = 0x1900u;
constexpr uint32_t kM_SetVertexData4UBBase    = 0x1940u;
constexpr uint32_t kM_SetVertexData4SBase     = 0x1980u;
constexpr uint32_t kM_SetFragTexBase          = 0x1A00u;
constexpr uint32_t kM_SetVertexData4FBase     = 0x1C00u;
constexpr uint32_t kM_SetShaderControl        = 0x1D60u;
constexpr uint32_t kM_SetRestartIndexEnable   = 0x1DACu;
constexpr uint32_t kM_SetRestartIndex         = 0x1DB0u;
constexpr uint32_t kM_SetTransformProgLoad    = 0x1E9Cu;
constexpr uint32_t kM_SetTransformProgStart   = 0x1EA0u;
constexpr uint32_t kM_SetTransformConstLoad   = 0x1EFCu;
constexpr uint32_t kM_SetTransformConstBase   = 0x1F00u;
constexpr uint32_t kM_SetFreqDividerOp        = 0x1FC0u;
constexpr uint32_t kM_InvalidateL2            = 0x1FD8u;
constexpr uint32_t kM_SetVertexAttribInMask   = 0x1FF0u;
constexpr uint32_t kM_SetVertexAttribOutMask  = 0x1FF4u;
constexpr uint32_t kM_SetTransformBranchBits  = 0x1FF8u;

/* Canonical scalar register IDs (0..52). Order matches kScalarMethods[]. */
enum ScalarId : uint32_t {
    kSc_ShaderProgram = 0,
    kSc_ShaderControl,
    kSc_VpStart,
    kSc_VpInMask,
    kSc_VpOutMask,
    kSc_VpBranchBits,
    kSc_DepthTestEnable,
    kSc_DepthFunc,
    kSc_DepthMask,
    kSc_StencilTestEnable,
    kSc_StencilMask,
    kSc_StencilFunc,
    kSc_StencilFuncRef,
    kSc_StencilFuncMask,
    kSc_StencilOpFail,
    kSc_StencilOpZfail,
    kSc_StencilOpZpass,
    kSc_CullFaceEnable,
    kSc_CullFace,
    kSc_FrontFace,
    kSc_PolyOffsetFill,
    kSc_PolyOffsetFactor,
    kSc_PolyOffsetBias,
    kSc_BlendEnable,
    kSc_BlendEnableMrt,
    kSc_BlendSfactor,
    kSc_BlendDfactor,
    kSc_BlendEquation,
    kSc_ColorMask,
    kSc_ColorMaskMrt,
    kSc_AlphaTestEnable,
    kSc_AlphaFunc,
    kSc_AlphaRef,
    kSc_FogMode,
    kSc_FogParam0,
    kSc_FogParam1,
    kSc_VpHoriz,
    kSc_VpVert,
    kSc_VpOff0,
    kSc_VpOff1,
    kSc_VpOff2,
    kSc_VpOff3,
    kSc_VpScale0,
    kSc_VpScale1,
    kSc_VpScale2,
    kSc_VpScale3,
    kSc_ScissorHoriz,
    kSc_ScissorVert,
    /* Group-level scalars end at kSc_GroupScalarCount (48). */
    kSc_GroupScalarCount,
    /* Per-draw geometry scalars (included in end_reg_writes, excluded from group key). */
    kSc_IndexOffset = kSc_GroupScalarCount,
    kSc_IndexDma,
    kSc_RestartEnable,
    kSc_RestartIndex,
    kSc_FreqDividerOp,
    kSc_TotalScalars /* 53 */
};

/* Dense canonical end-state register slots (0..324, strictly < MS_NDL_MAX_END_REG_WRITES). */
constexpr uint32_t kEndRegBaseAttrOffset = kSc_TotalScalars;               /* 53..68  (16) */
constexpr uint32_t kEndRegBaseAttrFormat = kEndRegBaseAttrOffset + 16u;    /* 69..84  (16) */
constexpr uint32_t kEndRegBaseInline     = kEndRegBaseAttrFormat + 16u;    /* 85..148 (64) */
constexpr uint32_t kEndRegBaseFragTex    = kEndRegBaseInline + 64u;        /* 149..276 (128) */
constexpr uint32_t kEndRegBaseFragTexC3  = kEndRegBaseFragTex + 128u;      /* 277..292 (16) */
constexpr uint32_t kEndRegBaseVertTex    = kEndRegBaseFragTexC3 + 16u;     /* 293..324 (32) */
constexpr uint32_t kEndRegTotalSlots     = kEndRegBaseVertTex + 32u;       /* 325 */

static_assert(kEndRegTotalSlots <= MS_NDL_MAX_END_REG_WRITES,
              "end_reg_writes capacity must exceed total canonical register slots");

inline uint32_t bswap32(uint32_t v) {
    return ((v & 0x000000FFu) << 24) |
           ((v & 0x0000FF00u) << 8)  |
           ((v & 0x00FF0000u) >> 8)  |
           ((v & 0xFF000000u) >> 24);
}

inline uint32_t read_be32(const uint8_t* ptr) {
    uint32_t raw = 0;
    std::memcpy(&raw, ptr, 4);
    return bswap32(raw);
}

inline uint32_t float_to_bits(float f) {
    uint32_t bits = 0;
    std::memcpy(&bits, &f, 4);
    return bits;
}

inline uint64_t fnv1a_u32(uint64_t h, uint32_t v) {
    h ^= static_cast<uint64_t>(v);
    return h * 1099511628211ull;
}

/* Exact backend key encoders matching vendor/ps3recomp/libs/video/rsx_d3d12_backend.c
 * and rsx_mrt_masks.h. */
uint32_t encode_cull_key(uint32_t enable, uint32_t cull_face, uint32_t front_face) {
    uint32_t k = (front_face == 0x0901u) ? 4u : 0u;
    if (enable) {
        k |= 1u;
        if (cull_face == 0x0404u || cull_face == 0x0408u) {
            k |= 2u;
        }
    }
    return k;
}

uint64_t encode_bias_key(uint32_t fill_enable, uint32_t factor_bits, uint32_t bias_bits) {
    if (!fill_enable) return 0ull;
    return (static_cast<uint64_t>(factor_bits) << 32) | static_cast<uint64_t>(bias_bits);
}

uint32_t encode_stencil_op(uint32_t gl_op) {
    switch (gl_op) {
    case 0x1E00u: return 1u; /* KEEP */
    case 0x0000u: return 2u; /* ZERO */
    case 0x1E01u: return 3u; /* REPLACE */
    case 0x1E02u: return 4u; /* INCR_SAT */
    case 0x1E03u: return 5u; /* DECR_SAT */
    case 0x150Au: return 6u; /* INVERT */
    case 0x8507u: return 7u; /* INCR */
    case 0x8508u: return 8u; /* DECR */
    default:      return 1u;
    }
}

uint64_t encode_ds_key(uint32_t depth_en, uint32_t depth_func, uint32_t depth_mask,
                       uint32_t stencil_en, uint32_t stencil_func, uint32_t stencil_mask,
                       uint32_t sfail, uint32_t szfail, uint32_t szpass,
                       uint32_t stencil_write_mask) {
    uint64_t k = (depth_en ? 1ull : 0ull)
        | (static_cast<uint64_t>(depth_func & 7u) << 1)
        | ((depth_mask ? 1ull : 0ull) << 4)
        | ((stencil_en ? 1ull : 0ull) << 5)
        | (static_cast<uint64_t>(stencil_func & 7u) << 6)
        | (static_cast<uint64_t>(stencil_mask & 0xFFu) << 9)
        | (static_cast<uint64_t>(encode_stencil_op(sfail)) << 17)
        | (static_cast<uint64_t>(encode_stencil_op(szfail)) << 21)
        | (static_cast<uint64_t>(encode_stencil_op(szpass)) << 25);
    if (stencil_en) {
        k |= static_cast<uint64_t>(~stencil_write_mask & 0xFFu) << 29;
    }
    return k;
}

uint32_t encode_blend_factor(uint32_t f, bool is_alpha) {
    switch (f) {
    case 0x0000u: return 1u;
    case 0x0001u: return 2u;
    case 0x0300u: return is_alpha ? 5u : 3u;
    case 0x0301u: return is_alpha ? 6u : 4u;
    case 0x0302u: return 5u;
    case 0x0303u: return 6u;
    case 0x0304u: return 7u;
    case 0x0305u: return 8u;
    case 0x0306u: return is_alpha ? 7u : 9u;
    case 0x0307u: return is_alpha ? 8u : 10u;
    case 0x0308u: return 11u;
    case 0x8001u: case 0x8003u: return 14u;
    case 0x8002u: case 0x8004u: return 15u;
    default:      return 2u;
    }
}

/* gl_blend_op_d3d: D3D12_BLEND_OP ADD 1, SUBTRACT 2, MIN 3, MAX 4, REV_SUBTRACT 5. */
uint32_t encode_blend_op(uint32_t o) {
    switch (o & 0xFFFFu) {
    case 0x8007u: return 3u; /* MIN */
    case 0x8008u: return 4u; /* MAX */
    case 0x800Au: return 2u; /* SUBTRACT */
    case 0x800Bu: return 5u; /* REV_SUBTRACT */
    default:      return 1u; /* ADD, 0x8006 or not set */
    }
}

uint32_t encode_blend_key(uint32_t blend_en, uint32_t blend_mrt,
                          uint32_t sfactor, uint32_t dfactor, uint32_t eq) {
    const uint32_t enables = (blend_en ? 1u : 0u) | (blend_mrt & 14u);
    if (!enables) return 0u;
    const uint32_t mask = (enables & 1u) | ((enables & 14u) << 26);
    if (!sfactor && !dfactor) {
        /* Factors never programmed: the legacy straight-alpha tuple. */
        return mask | (5u << 1) | (6u << 6) | (2u << 11) | (6u << 16) | (1u << 21) |
               (1u << 24);
    }
    const uint32_t src_c = encode_blend_factor(sfactor & 0xFFFFu, false);
    const uint32_t dst_c = encode_blend_factor(dfactor & 0xFFFFu, false);
    /* An unset alpha field (zero) is D3D12_BLEND_ZERO or BLEND_OP_ADD, as in the
     * backend. It does not repeat the colour field. */
    const uint32_t src_a = encode_blend_factor(sfactor >> 16, true);
    const uint32_t dst_a = encode_blend_factor(dfactor >> 16, true);
    return mask | (src_c << 1) | (dst_c << 6) | (src_a << 11) | (dst_a << 16) |
           (encode_blend_op(eq) << 21) | (encode_blend_op(eq >> 16) << 24);
}

uint32_t encode_cmask(uint32_t primary, uint32_t mrt) {
    uint32_t m0 = 0u;
    if (primary & 0x00010000u) m0 |= 1u;
    if (primary & 0x00000100u) m0 |= 2u;
    if (primary & 0x00000001u) m0 |= 4u;
    if (primary & 0x01000000u) m0 |= 8u;
    uint32_t packed = m0;
    for (unsigned rt = 1u; rt < 4u; ++rt) {
        const uint32_t argb = (mrt >> (rt * 4u)) & 0xFu;
        const uint32_t rgba = ((argb & 0xEu) >> 1) | ((argb & 1u) << 3);
        packed |= (rgba << (rt * 4u));
    }
    return packed;
}

uint32_t encode_alpha_ctl(uint32_t en, uint32_t func, uint32_t ref) {
    return ((en ? 1u : 0u) << 16) | ((func & 7u) << 8) | (ref & 0xFFu);
}

/* Classify benign hardware no-op methods emitted by Ice::Render::CommandContext
 * that rsx_process_method() explicitly ignores (returns -1) or treats as a no-op. */
bool is_benign_noop_method(uint32_t m) {
    if (m == 0x0100u || m == 0x0234u || m == 0x0238u || m == 0x023Cu ||
        m == 0x031Cu || m == 0x0368u || m == 0x0378u || m == 0x037Cu ||
        m == 0x0384u || m == 0x0388u || m == 0x0394u || m == 0x0398u ||
        m == 0x03B8u || m == 0x1710u || m == 0x1714u || m == 0x1828u ||
        m == 0x182Cu || m == 0x1D78u || m == 0x1D7Cu || m == 0x1E98u ||
        m == 0x1EA4u || m == 0x1EA8u || m == 0x1EACu || m == 0x1EE0u ||
        m == 0x1EE8u || m == 0x1EECu || m == 0x1EF8u || m == kM_InvalidateL2) {
        return true;
    }
    if (m >= 0x0348u && m <= 0x0364u) return true; /* back-face stencil */
    if (m >= 0x0B00u && m <= 0x0B3Cu) return true; /* texture control2 (16 units) */
    if (m >= 0x0B40u && m <= 0x0B64u) return true; /* tex coord control (10 words) */
    if (m >= 0x1D00u && m <= 0x1D3Cu) return true; /* texture color key (16 units) */
    return false;
}

/* Map a scalar NV4097 method to its ScalarId + StatePresentBit (returns -1 if not a scalar). */
int lookup_scalar_method(uint32_t m, uint32_t* out_present_bit) {
    *out_present_bit = 0u;
    switch (m) {
    case kM_SetShaderProgram:        *out_present_bit = MS_NDL_ST_FP_ADDR;     return kSc_ShaderProgram;
    case kM_SetShaderControl:        *out_present_bit = MS_NDL_ST_FP_CTRL;     return kSc_ShaderControl;
    case kM_SetTransformProgStart:   *out_present_bit = MS_NDL_ST_VP_START;    return kSc_VpStart;
    case kM_SetVertexAttribInMask:   *out_present_bit = MS_NDL_ST_VP_MASKS;    return kSc_VpInMask;
    case kM_SetVertexAttribOutMask:  *out_present_bit = MS_NDL_ST_VP_MASKS;    return kSc_VpOutMask;
    case kM_SetTransformBranchBits:  *out_present_bit = MS_NDL_ST_VP_MASKS;    return kSc_VpBranchBits;
    case kM_SetDepthTestEnable:      *out_present_bit = MS_NDL_ST_DEPTH;       return kSc_DepthTestEnable;
    case kM_SetDepthFunc:            *out_present_bit = MS_NDL_ST_DEPTH;       return kSc_DepthFunc;
    case kM_SetDepthMask:            *out_present_bit = MS_NDL_ST_DEPTH;       return kSc_DepthMask;
    case kM_SetStencilTestEnable:    *out_present_bit = MS_NDL_ST_STENCIL;     return kSc_StencilTestEnable;
    case kM_SetStencilMask:          *out_present_bit = MS_NDL_ST_STENCIL;     return kSc_StencilMask;
    case kM_SetStencilFunc:          *out_present_bit = MS_NDL_ST_STENCIL;     return kSc_StencilFunc;
    case kM_SetStencilFuncRef:       *out_present_bit = MS_NDL_ST_STENCIL;     return kSc_StencilFuncRef;
    case kM_SetStencilFuncMask:      *out_present_bit = MS_NDL_ST_STENCIL;     return kSc_StencilFuncMask;
    case kM_SetStencilOpFail:        *out_present_bit = MS_NDL_ST_STENCIL;     return kSc_StencilOpFail;
    case kM_SetStencilOpZfail:       *out_present_bit = MS_NDL_ST_STENCIL;     return kSc_StencilOpZfail;
    case kM_SetStencilOpZpass:       *out_present_bit = MS_NDL_ST_STENCIL;     return kSc_StencilOpZpass;
    case kM_SetCullFaceEnable:       *out_present_bit = MS_NDL_ST_CULL;        return kSc_CullFaceEnable;
    case kM_SetCullFace:             *out_present_bit = MS_NDL_ST_CULL;        return kSc_CullFace;
    case kM_SetFrontFace:            *out_present_bit = MS_NDL_ST_CULL;        return kSc_FrontFace;
    case kM_SetPolyOffsetFillEnable: *out_present_bit = MS_NDL_ST_POLY_OFFSET; return kSc_PolyOffsetFill;
    case kM_SetPolyOffsetFactor:     *out_present_bit = MS_NDL_ST_POLY_OFFSET; return kSc_PolyOffsetFactor;
    case kM_SetPolyOffsetBias:       *out_present_bit = MS_NDL_ST_POLY_OFFSET; return kSc_PolyOffsetBias;
    case kM_SetBlendEnable:          *out_present_bit = MS_NDL_ST_BLEND;       return kSc_BlendEnable;
    case kM_SetBlendEnableMrt:       *out_present_bit = MS_NDL_ST_BLEND;       return kSc_BlendEnableMrt;
    case kM_SetBlendFuncSfactor:     *out_present_bit = MS_NDL_ST_BLEND;       return kSc_BlendSfactor;
    case kM_SetBlendFuncDfactor:     *out_present_bit = MS_NDL_ST_BLEND;       return kSc_BlendDfactor;
    case kM_SetBlendEquation:        *out_present_bit = MS_NDL_ST_BLEND;       return kSc_BlendEquation;
    case kM_SetColorMask:            *out_present_bit = MS_NDL_ST_COLOR_MASK;  return kSc_ColorMask;
    case kM_SetColorMaskMrt:         *out_present_bit = MS_NDL_ST_COLOR_MASK;  return kSc_ColorMaskMrt;
    case kM_SetAlphaTestEnable:      *out_present_bit = MS_NDL_ST_ALPHA;       return kSc_AlphaTestEnable;
    case kM_SetAlphaFunc:            *out_present_bit = MS_NDL_ST_ALPHA;       return kSc_AlphaFunc;
    case kM_SetAlphaRef:             *out_present_bit = MS_NDL_ST_ALPHA;       return kSc_AlphaRef;
    case kM_SetFogMode:              *out_present_bit = MS_NDL_ST_FOG;         return kSc_FogMode;
    case kM_SetFogParam0:            *out_present_bit = MS_NDL_ST_FOG;         return kSc_FogParam0;
    case kM_SetFogParam1:            *out_present_bit = MS_NDL_ST_FOG;         return kSc_FogParam1;
    case kM_SetViewportHoriz:        *out_present_bit = MS_NDL_ST_VIEWPORT;    return kSc_VpHoriz;
    case kM_SetViewportVert:         *out_present_bit = MS_NDL_ST_VIEWPORT;    return kSc_VpVert;
    case kM_SetViewportOffsetBase + 0u:  *out_present_bit = MS_NDL_ST_VIEWPORT; return kSc_VpOff0;
    case kM_SetViewportOffsetBase + 4u:  *out_present_bit = MS_NDL_ST_VIEWPORT; return kSc_VpOff1;
    case kM_SetViewportOffsetBase + 8u:  *out_present_bit = MS_NDL_ST_VIEWPORT; return kSc_VpOff2;
    case kM_SetViewportOffsetBase + 12u: *out_present_bit = MS_NDL_ST_VIEWPORT; return kSc_VpOff3;
    case kM_SetViewportScaleBase + 0u:   *out_present_bit = MS_NDL_ST_VIEWPORT; return kSc_VpScale0;
    case kM_SetViewportScaleBase + 4u:   *out_present_bit = MS_NDL_ST_VIEWPORT; return kSc_VpScale1;
    case kM_SetViewportScaleBase + 8u:   *out_present_bit = MS_NDL_ST_VIEWPORT; return kSc_VpScale2;
    case kM_SetViewportScaleBase + 12u:  *out_present_bit = MS_NDL_ST_VIEWPORT; return kSc_VpScale3;
    case kM_SetScissorHoriz:         *out_present_bit = MS_NDL_ST_SCISSOR;     return kSc_ScissorHoriz;
    case kM_SetScissorVert:          *out_present_bit = MS_NDL_ST_SCISSOR;     return kSc_ScissorVert;
    default: return -1;
    }
}

/* Generation-stamped compiler working state (~48 KB, L1/L2 resident, zero heap allocs). */
struct CompilerScratch {
    uint32_t gen = 0;

    /* Scalar group-level state (0..47) + geometry scalars (48..52). */
    uint32_t scalar_gen[kSc_TotalScalars]{};
    uint32_t scalar_val[kSc_TotalScalars]{};
    uint32_t scalar_method[kSc_GroupScalarCount]{};
    uint32_t scalar_pending_gen[kSc_GroupScalarCount]{};
    uint32_t scalar_pending_order[kSc_GroupScalarCount]{};
    uint8_t  scalar_pending_list[kSc_GroupScalarCount]{};
    uint32_t scalar_pending_count = 0;
    uint32_t state_present_mask = 0;

    /* Vertex constants. Each LOAD word and each constant word of the span goes
     * to pass->const_words[] as the guest wrote it. The walk applies the words
     * through the decoder, so no table of known values exists here. */
    uint32_t const_pending_words = 0; /* words since the last block */

    /* Fragment textures (16 x 9) and vertex textures (4 x 8). */
    uint32_t ftex_known_gen[16]{};
    uint16_t ftex_known_mask[16]{};
    uint32_t ftex_val[16][9]{};
    uint32_t ftex_pending_gen[16]{};
    uint16_t ftex_pending_mask[16]{};
    uint8_t  ftex_pending_list[16]{};
    uint32_t ftex_pending_count = 0;

    uint32_t vtex_known_gen[4]{};
    uint16_t vtex_known_mask[4]{};
    uint32_t vtex_val[4][8]{};
    uint32_t vtex_pending_gen[4]{};
    uint16_t vtex_pending_mask[4]{};
    uint8_t  vtex_pending_list[4]{};
    uint32_t vtex_pending_count = 0;

    /* Per-draw vertex attributes (16 slots) and inline vdata (16 x 4). */
    uint32_t attr_off_gen[16]{};
    uint32_t attr_off_val[16]{};
    uint32_t attr_fmt_gen[16]{};
    uint32_t attr_fmt_val[16]{};
    uint32_t attr_pending_gen[16]{};
    uint8_t  attr_pending_flags[16]{};
    uint8_t  attr_pending_list[16]{};
    uint32_t attr_pending_count = 0;

    uint32_t inline_gen[64]{};
    uint32_t inline_val[64]{};
    uint32_t inline_pending_gen[64]{};
    uint8_t  inline_pending_list[64]{};
    uint32_t inline_pending_count = 0;

    /* Per-draw pending geometry scalar flags. */
    uint16_t draw_pending_flags = 0;

    /* End-state last-write table (canonical slots 0..324). The constant words
     * after the last draw stay in pass->const_words[] in FIFO order. */
    uint32_t end_reg_gen[kEndRegTotalSlots]{};
    MsNativeRegWrite end_reg_slot[kEndRegTotalSlots]{};
    uint16_t end_reg_list[kEndRegTotalSlots]{};
    uint32_t end_reg_count = 0;

    void reset_for_pass() {
        ++gen;
        if (gen == 0u) {
            std::memset(this, 0, sizeof(*this));
            gen = 1u;
        }
        scalar_pending_count = 0;
        state_present_mask = 0;
        const_pending_words = 0;
        ftex_pending_count = 0;
        vtex_pending_count = 0;
        attr_pending_count = 0;
        inline_pending_count = 0;
        draw_pending_flags = 0;
        end_reg_count = 0;
    }

    uint32_t scalar_or(ScalarId id, uint32_t fallback) const {
        return (scalar_gen[id] == gen) ? scalar_val[id] : fallback;
    }

    void record_end_reg(uint32_t slot, uint32_t method, uint32_t data, uint32_t order) {
        if (end_reg_gen[slot] != gen) {
            end_reg_gen[slot] = gen;
            end_reg_list[end_reg_count++] = static_cast<uint16_t>(slot);
        }
        end_reg_slot[slot].method = method;
        end_reg_slot[slot].data = data;
        end_reg_slot[slot].write_order = order;
    }

    void record_inline_lane(uint32_t attr, uint32_t lane, uint32_t bits, uint32_t order) {
        const uint32_t idx = (attr << 2) | lane;
        const uint32_t canonical_method = kM_SetVertexData4FBase + attr * 16u + lane * 4u;
        record_end_reg(kEndRegBaseInline + idx, canonical_method, bits, order);
        const bool same = (inline_gen[idx] == gen && inline_val[idx] == bits);
        inline_gen[idx] = gen;
        inline_val[idx] = bits;
        if (!same) {
            if (inline_pending_gen[idx] != gen) {
                inline_pending_gen[idx] = gen;
                inline_pending_list[inline_pending_count++] = static_cast<uint8_t>(idx);
            }
        }
    }
};

thread_local int tl_shadow_scope_depth = 0;

struct ScopeGuard {
    ScopeGuard() { ++tl_shadow_scope_depth; }
    ~ScopeGuard() { --tl_shadow_scope_depth; }
};

enum SlotState : uint32_t {
    kSlotFree  = 0u,
    kSlotBusy  = 1u, /* owned by producer while compiling */
    kSlotReady = 2u, /* published for consumer */
    kSlotInUse = 3u  /* acquired by consumer */
};

struct Runtime {
    MsNativeShadowMode mode = MS_NDL_MODE_OFF;
    uint32_t context_addr = kDefaultMsContextAddr;
    uint32_t ctrl_ptr_addr = kDefaultMsCtrlPtrAddr;

    std::atomic<uint32_t> slot_state[MS_NDL_RING_SLOTS]{};
    std::unique_ptr<MsNativeDrawPass[]> ring;
    std::atomic<uint32_t> next_slot{0};
    std::atomic<uint32_t> next_pass_id{1};
    std::atomic<uint64_t> next_frame_index{0};

    /* Lock-free SPSC compare queue (power-of-two capacity MS_NDL_COMPARE_QUEUE_SLOTS). */
    static_assert((MS_NDL_COMPARE_QUEUE_SLOTS & (MS_NDL_COMPARE_QUEUE_SLOTS - 1u)) == 0u,
                  "compare queue size must be a power of two");
    MsNativeCompareSpan compare_q[MS_NDL_COMPARE_QUEUE_SLOTS]{};
    std::atomic<uint32_t> compare_head{0};
    std::atomic<uint32_t> compare_tail{0};

    /* Counters. */
    std::atomic<uint64_t> native_passes{0};
    std::atomic<uint64_t> fallback_passes{0};
    std::atomic<uint64_t> native_draws{0};
    std::atomic<uint64_t> native_groups{0};
    std::atomic<uint64_t> fallback_draws{0};
    std::atomic<uint64_t> out_of_scope_calls{0};
    std::atomic<uint64_t> compare_passes{0};
    std::atomic<uint64_t> compare_draws{0};
    std::atomic<uint64_t> compare_mismatches{0};
    std::atomic<uint64_t> compare_end_state_mismatches{0};
    std::atomic<uint64_t> fb_reasons[MS_NDL_FB_COUNT]{};

    std::unique_ptr<CompilerScratch> scratch;

    Runtime() {
        init_from_env();
        std::atexit(ms_ndl_log_counters);
    }

    Runtime(const Runtime&) = delete;
    Runtime& operator=(const Runtime&) = delete;

    static bool parse_mode_string(const char* val, MsNativeShadowMode* out) {
        if (!val || val[0] == '\0' || std::strcmp(val, "off") == 0) {
            *out = MS_NDL_MODE_OFF;
            return true;
        }
        if (std::strcmp(val, "native") == 0) {
            *out = MS_NDL_MODE_NATIVE;
            return true;
        }
        if (std::strcmp(val, "compare") == 0) {
            *out = MS_NDL_MODE_COMPARE;
            return true;
        }
        return false;
    }

    void init_from_env() {
        const char* env = std::getenv("MS_NATIVE_SHADOW_PASS");
        MsNativeShadowMode parsed = MS_NDL_MODE_OFF;
        if (parse_mode_string(env, &parsed)) {
            mode = parsed;
        } else {
            /* An unknown value keeps the pass off. The file does not throw:
             * clang-cl treats each function as non-throwing. */
            std::fprintf(stderr, "[native-shadow] MS_NATIVE_SHADOW_PASS value '%s' is not "
                                 "off, native or compare; the pass is off\n",
                         env ? env : "");
        }
    }

    void ensure_buffers() {
        if (!ring) {
            /* Four passes of about 1.4 MB each. An allocation failure must not
             * throw through the PPU hook: the pass then stays on the guest FIFO
             * and counts as MS_NDL_FB_RING_BUSY. */
            ring.reset(new (std::nothrow) MsNativeDrawPass[MS_NDL_RING_SLOTS]);
        }
        if (!scratch) {
            scratch.reset(new (std::nothrow) CompilerScratch);
        }
    }

    bool buffers_ready() const { return ring && scratch; }

    void record_fallback(MsNativeFallbackReason reason, uint32_t partial_draws) {
        fallback_passes.fetch_add(1, std::memory_order_relaxed);
        fallback_draws.fetch_add(partial_draws, std::memory_order_relaxed);
        if (static_cast<uint32_t>(reason) < MS_NDL_FB_COUNT) {
            fb_reasons[reason].fetch_add(1, std::memory_order_relaxed);
        }
    }

    bool compare_queue_has_space() const {
        const uint32_t tail = compare_tail.load(std::memory_order_relaxed);
        const uint32_t head = compare_head.load(std::memory_order_acquire);
        return (tail - head) < MS_NDL_COMPARE_QUEUE_SLOTS;
    }

    bool compare_queue_push(const MsNativeCompareSpan& span) {
        const uint32_t tail = compare_tail.load(std::memory_order_relaxed);
        const uint32_t head = compare_head.load(std::memory_order_acquire);
        if ((tail - head) >= MS_NDL_COMPARE_QUEUE_SLOTS) {
            return false;
        }
        compare_q[tail & (MS_NDL_COMPARE_QUEUE_SLOTS - 1u)] = span;
        compare_tail.store(tail + 1u, std::memory_order_release);
        return true;
    }
};

Runtime& runtime() {
    static Runtime rt;
    return rt;
}

void build_group_key(const CompilerScratch& sc, uint32_t prim_type,
                     uint32_t vp_ucode_gen, uint64_t const_hash, uint64_t tex_hash,
                     MsNativeGroupKey* out) {
    out->state_present_mask = sc.state_present_mask;
    out->prim_type = prim_type;
    out->vp_start = sc.scalar_or(kSc_VpStart, 0u);
    out->vp_ucode_gen = vp_ucode_gen;
    out->fp_addr = sc.scalar_or(kSc_ShaderProgram, 0u);
    out->fp_ctrl = sc.scalar_or(kSc_ShaderControl, 0x40u);
    out->vp_input_mask = sc.scalar_or(kSc_VpInMask, 0u);
    out->vp_output_mask = sc.scalar_or(kSc_VpOutMask, 0u);
    out->vp_branch_bits = sc.scalar_or(kSc_VpBranchBits, 0u);
    out->cull_key = encode_cull_key(
        sc.scalar_or(kSc_CullFaceEnable, 0u),
        sc.scalar_or(kSc_CullFace, 1u),
        sc.scalar_or(kSc_FrontFace, 0u));
    out->bias_key = encode_bias_key(
        sc.scalar_or(kSc_PolyOffsetFill, 0u),
        sc.scalar_or(kSc_PolyOffsetFactor, 0u),
        sc.scalar_or(kSc_PolyOffsetBias, 0u));
    out->ds_key = encode_ds_key(
        sc.scalar_or(kSc_DepthTestEnable, 0u),
        sc.scalar_or(kSc_DepthFunc, 1u),
        sc.scalar_or(kSc_DepthMask, 1u),
        sc.scalar_or(kSc_StencilTestEnable, 0u),
        sc.scalar_or(kSc_StencilFunc, 0x0207u),
        sc.scalar_or(kSc_StencilFuncMask, 0xFFu),
        sc.scalar_or(kSc_StencilOpFail, 0x1E00u),
        sc.scalar_or(kSc_StencilOpZfail, 0x1E00u),
        sc.scalar_or(kSc_StencilOpZpass, 0x1E00u),
        sc.scalar_or(kSc_StencilMask, 0xFFu));
    out->stencil_ref = sc.scalar_or(kSc_StencilFuncRef, 0u) & 0xFFu;
    out->blend_key = encode_blend_key(
        sc.scalar_or(kSc_BlendEnable, 0u),
        sc.scalar_or(kSc_BlendEnableMrt, 0u),
        sc.scalar_or(kSc_BlendSfactor, 0u),
        sc.scalar_or(kSc_BlendDfactor, 0u),
        sc.scalar_or(kSc_BlendEquation, 0u));
    out->cmask = encode_cmask(
        sc.scalar_or(kSc_ColorMask, 0x01010101u),
        sc.scalar_or(kSc_ColorMaskMrt, 0u));
    out->alpha_ctl = encode_alpha_ctl(
        sc.scalar_or(kSc_AlphaTestEnable, 0u),
        sc.scalar_or(kSc_AlphaFunc, 0x0207u),
        sc.scalar_or(kSc_AlphaRef, 0u));
    out->alpha_ref_raw = sc.scalar_or(kSc_AlphaRef, 0u);
    out->fog_mode = sc.scalar_or(kSc_FogMode, 0x2601u);
    out->fog_p0 = sc.scalar_or(kSc_FogParam0, 0u);
    out->fog_p1 = sc.scalar_or(kSc_FogParam1, 0u);
    out->vp_horiz = sc.scalar_or(kSc_VpHoriz, 0u);
    out->vp_vert = sc.scalar_or(kSc_VpVert, 0u);
    out->vp_offset[0] = sc.scalar_or(kSc_VpOff0, 0u);
    out->vp_offset[1] = sc.scalar_or(kSc_VpOff1, 0u);
    out->vp_offset[2] = sc.scalar_or(kSc_VpOff2, 0u);
    out->vp_offset[3] = sc.scalar_or(kSc_VpOff3, 0u);
    out->vp_scale[0] = sc.scalar_or(kSc_VpScale0, 0u);
    out->vp_scale[1] = sc.scalar_or(kSc_VpScale1, 0u);
    out->vp_scale[2] = sc.scalar_or(kSc_VpScale2, 0u);
    out->vp_scale[3] = sc.scalar_or(kSc_VpScale3, 0u);
    out->scissor_horiz = sc.scalar_or(kSc_ScissorHoriz, 0u);
    out->scissor_vert = sc.scalar_or(kSc_ScissorVert, 0u);
    out->const_state_hash = const_hash;
    out->tex_state_hash = tex_hash;
}

MsNativeFallbackReason compile_span_impl(const uint8_t* fifo_bytes_be,
                                         uint32_t word_count,
                                         uint32_t fifo_start_ea,
                                         uint32_t fifo_end_ea,
                                         uint32_t slot_index,
                                         uint32_t pass_id,
                                         uint64_t frame_index,
                                         CompilerScratch& sc,
                                         MsNativeDrawPass* pass,
                                         uint32_t* out_partial_draws) {
    if (out_partial_draws) *out_partial_draws = 0u;
    if (!fifo_bytes_be || !pass || word_count == 0u) {
        return MS_NDL_FB_EMPTY_SPAN;
    }

    sc.reset_for_pass();

    /* Initialize only the compact pass header (never memset the 1.4 MB arrays). */
    pass->abi_version = MS_NDL_ABI_VERSION;
    pass->pass_id = pass_id;
    pass->frame_index = frame_index;
    pass->slot_index = slot_index;
    pass->fifo_start_ea = fifo_start_ea;
    pass->fifo_end_ea = fifo_end_ea;
    pass->fifo_word_count = word_count;
    pass->fifo_hash = ms_ndl_span_hash(fifo_bytes_be, word_count);
    pass->draw_count = 0u;
    pass->group_count = 0u;
    pass->draw_attr_count = 0u;
    pass->inline_vdata_count = 0u;
    pass->group_reg_write_count = 0u;
    pass->const_block_count = 0u;
    pass->const_word_count = 0u;
    pass->tex_desc_count = 0u;
    pass->vp_upload_count = 0u;
    pass->vp_ucode_word_count = 0u;
    std::memset(&pass->end_state, 0, sizeof(pass->end_state));

    uint32_t write_order = 0u;
    bool in_begin_end = false;
    uint32_t cur_prim = 0u;
    uint32_t draws_in_this_begin = 0u;
    uint32_t begin_end_count = 0u;

    /* Vertex constant load tracking. */
    bool const_load_known = false;
    uint32_t cur_const_load = 0u;

    /* VP microcode load/upload tracking. */
    bool vp_load_known = false;
    uint32_t cur_vp_write = 0u;
    uint32_t final_vp_load = 0u;
    uint32_t final_vp_load_order = 0u;
    uint32_t last_vp_word_order = 0u;
    uint32_t vp_ucode_gen = 0u;
    int32_t open_vp_upload = -1;
    /* Set by a LOAD write and cleared by the first word that follows it. */
    bool vp_load_fresh = false;
    uint32_t group_vp_upload_start = 0u;

    auto fail = [&](MsNativeFallbackReason reason) -> MsNativeFallbackReason {
        if (out_partial_draws) *out_partial_draws = pass->draw_count;
        return reason;
    };

    uint32_t pos = 0u;
    while (pos < word_count) {
        const uint32_t hdr = read_be32(fifo_bytes_be + static_cast<size_t>(pos) * 4u);
        ++pos;

        if ((hdr & 0xFFFF0000u) == 0xFEAD0000u ||
            (hdr & 0xFFFF0000u) == MS_NDL_MARKER_BASE) {
            return fail(MS_NDL_FB_WRAP_OR_JUMP);
        }
        const uint32_t type = (hdr >> 29) & 0x7u;
        if (type == 1u) {
            return fail(MS_NDL_FB_WRAP_OR_JUMP); /* JUMP */
        }
        if ((hdr & 3u) == 2u) {
            return fail(MS_NDL_FB_WRAP_OR_JUMP); /* CALL */
        }
        if (hdr == 0x00020000u) {
            return fail(MS_NDL_FB_WRAP_OR_JUMP); /* RET */
        }
        if (type != 0u && type != 2u) {
            return fail(MS_NDL_FB_BAD_HEADER);
        }
        if ((hdr & 3u) != 0u) {
            return fail(MS_NDL_FB_BAD_HEADER);
        }

        const uint32_t count = (hdr >> 18) & 0x7FFu;
        const uint32_t subch = (hdr >> 13) & 0x7u;
        const uint32_t base_method = hdr & 0x1FFCu;

        if (count == 0u) {
            if (hdr == 0u) {
                continue; /* 0-word NOP padding */
            }
            return fail(MS_NDL_FB_BAD_HEADER);
        }
        if (subch != 0u) {
            return fail(MS_NDL_FB_UNSUPPORTED_METHOD);
        }
        if (count > word_count - pos) {
            return fail(MS_NDL_FB_BAD_HEADER);
        }

        const bool inc = (type == 0u);
        for (uint32_t i = 0u; i < count; ++i) {
            const uint32_t m = inc ? (base_method + i * 4u) : base_method;
            const uint32_t data = read_be32(fifo_bytes_be + static_cast<size_t>(pos + i) * 4u);

            if (m >= 0x2000u) {
                return fail(MS_NDL_FB_UNSUPPORTED_METHOD);
            }

            /* 1. Hot path: vertex transform constants (0x1F00..0x1F7C, 0x1EFC).
             * The list keeps each LOAD word and each constant word as the guest
             * wrote it. The walk applies the words through the decoder in this
             * order. So the write counters of the constants, the load cursor, the
             * dirty range and the dirty flag of the walk equal those of the
             * guest FIFO. A word that stores the bytes that are there counts
             * there too, so it must stay in the list. */
            if (m == kM_SetTransformConstLoad ||
                (m >= kM_SetTransformConstBase && m < kM_SetTransformConstBase + 32u * 4u)) {
                bool stored = true;
                if (m == kM_SetTransformConstLoad) {
                    const_load_known = true;
                    cur_const_load = data;
                } else {
                    if (!const_load_known) {
                        return fail(MS_NDL_FB_BAD_HEADER);
                    }
                    const uint32_t reg_off = (m - kM_SetTransformConstBase) >> 2;
                    /* The decoder ignores a constant word above slot 511. */
                    stored = cur_const_load + (reg_off >> 2) < 512u;
                }
                ++write_order;
                if (stored) {
                    if (pass->const_word_count >= MS_NDL_MAX_CONST_WORDS) {
                        return fail(MS_NDL_FB_OVERFLOW);
                    }
                    MsNativeConstWord& cw = pass->const_words[pass->const_word_count++];
                    cw.method = m;
                    cw.data = data;
                    ++sc.const_pending_words;
                }
                continue;
            }

            /* 2. Hot path: vertex attribute offset (0x1680..0x16BC) and format (0x1740..0x177C). */
            if (m >= kM_SetVertexAttrOffsetBase && m < kM_SetVertexAttrOffsetBase + 16u * 4u) {
                const uint32_t a = (m - kM_SetVertexAttrOffsetBase) >> 2;
                const uint32_t ord = ++write_order;
                sc.record_end_reg(kEndRegBaseAttrOffset + a, m, data, ord);
                const bool same = (sc.attr_off_gen[a] == sc.gen && sc.attr_off_val[a] == data);
                sc.attr_off_gen[a] = sc.gen;
                sc.attr_off_val[a] = data;
                if (!same) {
                    if (sc.attr_pending_gen[a] != sc.gen) {
                        sc.attr_pending_gen[a] = sc.gen;
                        sc.attr_pending_flags[a] = 0u;
                        sc.attr_pending_list[sc.attr_pending_count++] = static_cast<uint8_t>(a);
                    }
                    sc.attr_pending_flags[a] |= MS_NDL_ATTR_HAS_OFFSET;
                }
                continue;
            }
            if (m >= kM_SetVertexAttrFormatBase && m < kM_SetVertexAttrFormatBase + 16u * 4u) {
                const uint32_t a = (m - kM_SetVertexAttrFormatBase) >> 2;
                const uint32_t ord = ++write_order;
                sc.record_end_reg(kEndRegBaseAttrFormat + a, m, data, ord);
                const bool same = (sc.attr_fmt_gen[a] == sc.gen && sc.attr_fmt_val[a] == data);
                sc.attr_fmt_gen[a] = sc.gen;
                sc.attr_fmt_val[a] = data;
                if (!same) {
                    if (sc.attr_pending_gen[a] != sc.gen) {
                        sc.attr_pending_gen[a] = sc.gen;
                        sc.attr_pending_flags[a] = 0u;
                        sc.attr_pending_list[sc.attr_pending_count++] = static_cast<uint8_t>(a);
                    }
                    sc.attr_pending_flags[a] |= MS_NDL_ATTR_HAS_FORMAT;
                }
                continue;
            }

            /* 3. Hot path: index array & draw commands (0x181C, 0x1820, 0x1808, 0x1824, 0x1814). */
            if (m == kM_SetIndexArrayAddress) {
                const uint32_t ord = ++write_order;
                sc.record_end_reg(kSc_IndexOffset, m, data, ord);
                const bool same = (sc.scalar_gen[kSc_IndexOffset] == sc.gen &&
                                   sc.scalar_val[kSc_IndexOffset] == data);
                sc.scalar_gen[kSc_IndexOffset] = sc.gen;
                sc.scalar_val[kSc_IndexOffset] = data;
                if (!same) sc.draw_pending_flags |= MS_NDL_DRAW_HAS_INDEX_OFFSET;
                continue;
            }
            if (m == kM_SetIndexArrayDma) {
                const uint32_t ord = ++write_order;
                sc.record_end_reg(kSc_IndexDma, m, data, ord);
                const bool same = (sc.scalar_gen[kSc_IndexDma] == sc.gen &&
                                   sc.scalar_val[kSc_IndexDma] == data);
                sc.scalar_gen[kSc_IndexDma] = sc.gen;
                sc.scalar_val[kSc_IndexDma] = data;
                if (!same) sc.draw_pending_flags |= MS_NDL_DRAW_HAS_INDEX_DMA;
                continue;
            }
            if (m == kM_SetBeginEnd) {
                if (data != 0u) {
                    if (in_begin_end) {
                        return fail(MS_NDL_FB_BAD_HEADER);
                    }
                    if (data != kRsxPrimTriangles && data != kRsxPrimTriangleStrip &&
                        data != kRsxPrimTriangleFan && data != kRsxPrimQuads) {
                        return fail(MS_NDL_FB_UNSUPPORTED_PRIM);
                    }
                    in_begin_end = true;
                    cur_prim = data;
                    draws_in_this_begin = 0u;
                    ++begin_end_count;
                    ++write_order;
                } else {
                    if (!in_begin_end) {
                        return fail(MS_NDL_FB_BAD_HEADER);
                    }
                    in_begin_end = false;
                }
                continue;
            }
            if (m == kM_DrawIndexArray || m == kM_DrawArrays) {
                if (!in_begin_end) {
                    return fail(MS_NDL_FB_BAD_HEADER);
                }
                const bool is_indexed = (m == kM_DrawIndexArray);
                const uint32_t first = data & 0x00FFFFFFu;
                const uint32_t draw_cnt = ((data >> 24) & 0xFFu) + 1u;

                /* Close any open VP microcode upload before a draw consumes it. */
                open_vp_upload = -1;

                const bool any_group_pending =
                    (sc.scalar_pending_count > 0u) ||
                    (sc.const_pending_words > 0u) ||
                    (sc.ftex_pending_count > 0u) ||
                    (sc.vtex_pending_count > 0u) ||
                    (pass->vp_upload_count > group_vp_upload_start);
                const bool any_draw_pending =
                    (sc.attr_pending_count > 0u) ||
                    (sc.inline_pending_count > 0u) ||
                    (sc.draw_pending_flags != 0u);

                /* Coalesce contiguous TRIANGLES chunks inside the same BEGIN..END,
                 * matching d3d12_draw_indexed / d3d12_draw_arrays. */
                if (draws_in_this_begin > 0u &&
                    cur_prim == kRsxPrimTriangles &&
                    !any_group_pending &&
                    !any_draw_pending &&
                    pass->draw_count > 0u) {
                    MsNativeDraw* prev = &pass->draws[pass->draw_count - 1u];
                    const bool prev_indexed = (prev->flags & MS_NDL_DRAW_INDEXED) != 0u;
                    if (prev_indexed == is_indexed &&
                        prev->first_index + prev->count == first &&
                        prev->count + draw_cnt <= MS_NDL_MAX_VERTICES_PER_DRAW) {
                        prev->count += draw_cnt;
                        continue;
                    }
                }

                /* Determine whether a new MsNativeGroup is required. */
                const bool need_new_group =
                    (pass->group_count == 0u) ||
                    any_group_pending ||
                    (pass->groups[pass->group_count - 1u].key.prim_type != cur_prim);

                if (need_new_group) {
                    if (pass->group_count >= MS_NDL_MAX_GROUPS) {
                        return fail(MS_NDL_FB_OVERFLOW);
                    }
                    MsNativeGroup* grp = &pass->groups[pass->group_count];

                    /* Flush group scalar register deltas in ascending write_order. */
                    grp->reg_first = pass->group_reg_write_count;
                    if (sc.scalar_pending_count > 0u) {
                        if (pass->group_reg_write_count + sc.scalar_pending_count >
                            MS_NDL_MAX_GROUP_REG_WRITES) {
                            return fail(MS_NDL_FB_OVERFLOW);
                        }
                        for (uint32_t k = 0u; k < sc.scalar_pending_count; ++k) {
                            const uint8_t sid = sc.scalar_pending_list[k];
                            MsNativeRegWrite& rw =
                                pass->group_reg_writes[pass->group_reg_write_count++];
                            rw.method = sc.scalar_method[sid];
                            rw.data = sc.scalar_val[sid];
                            rw.write_order = sc.scalar_pending_order[sid];
                            sc.scalar_pending_gen[sid] = 0u;
                        }
                        std::sort(
                            pass->group_reg_writes + grp->reg_first,
                            pass->group_reg_writes + pass->group_reg_write_count,
                            [](const MsNativeRegWrite& a, const MsNativeRegWrite& b) {
                                return a.write_order < b.write_order;
                            });
                        sc.scalar_pending_count = 0u;
                    }
                    grp->reg_count = pass->group_reg_write_count - grp->reg_first;

                    /* The constant words since the previous group are one block. */
                    uint64_t const_hash = 0ull;
                    if (sc.const_pending_words > 0u) {
                        if (pass->const_block_count >= MS_NDL_MAX_CONST_BLOCKS) {
                            return fail(MS_NDL_FB_OVERFLOW);
                        }
                        const uint32_t blk_idx = pass->const_block_count++;
                        MsNativeConstBlock* blk = &pass->const_blocks[blk_idx];
                        blk->first_word = pass->const_word_count - sc.const_pending_words;
                        blk->word_count = sc.const_pending_words;
                        uint64_t h = 14695981039346656037ull;
                        for (uint32_t k = 0u; k < sc.const_pending_words; ++k) {
                            const MsNativeConstWord& cw = pass->const_words[blk->first_word + k];
                            h = fnv1a_u32(h, cw.method);
                            h = fnv1a_u32(h, cw.data);
                        }
                        const_hash = h;
                        grp->const_block_id = blk_idx;
                        sc.const_pending_words = 0u;
                    } else {
                        grp->const_block_id = MS_NDL_NO_CONST_BLOCK;
                    }

                    /* Flush texture deltas (fragment then vertex). */
                    grp->tex_first = pass->tex_desc_count;
                    uint64_t tex_hash = 0ull;
                    if (sc.ftex_pending_count > 0u || sc.vtex_pending_count > 0u) {
                        const uint32_t total_t = sc.ftex_pending_count + sc.vtex_pending_count;
                        if (pass->tex_desc_count + total_t > MS_NDL_MAX_TEX_DESCS) {
                            return fail(MS_NDL_FB_OVERFLOW);
                        }
                        uint64_t h = 14695981039346656037ull;
                        std::sort(sc.ftex_pending_list,
                                  sc.ftex_pending_list + sc.ftex_pending_count);
                        for (uint32_t k = 0u; k < sc.ftex_pending_count; ++k) {
                            const uint8_t u = sc.ftex_pending_list[k];
                            const uint16_t rmask = sc.ftex_pending_mask[u];
                            MsNativeTexDesc& td = pass->tex_descs[pass->tex_desc_count++];
                            td.unit = u;
                            td.is_vertex = 0u;
                            td.reg_mask = rmask;
                            td.offset       = (rmask & (1u << 0)) ? sc.ftex_val[u][0] : 0u;
                            td.format       = (rmask & (1u << 1)) ? sc.ftex_val[u][1] : 0u;
                            td.address      = (rmask & (1u << 2)) ? sc.ftex_val[u][2] : 0u;
                            td.control0     = (rmask & (1u << 3)) ? sc.ftex_val[u][3] : 0u;
                            td.control1     = (rmask & (1u << 4)) ? sc.ftex_val[u][4] : 0u;
                            td.filter       = (rmask & (1u << 5)) ? sc.ftex_val[u][5] : 0u;
                            td.image_rect   = (rmask & (1u << 6)) ? sc.ftex_val[u][6] : 0u;
                            td.border_color = (rmask & (1u << 7)) ? sc.ftex_val[u][7] : 0u;
                            td.control3     = (rmask & (1u << 8)) ? sc.ftex_val[u][8] : 0u;
                            h = fnv1a_u32(h, (static_cast<uint32_t>(u) << 16) | rmask);
                            for (uint32_t r = 0u; r < 9u; ++r) {
                                if (rmask & (1u << r)) h = fnv1a_u32(h, sc.ftex_val[u][r]);
                            }
                            sc.ftex_pending_gen[u] = 0u;
                        }
                        sc.ftex_pending_count = 0u;

                        std::sort(sc.vtex_pending_list,
                                  sc.vtex_pending_list + sc.vtex_pending_count);
                        for (uint32_t k = 0u; k < sc.vtex_pending_count; ++k) {
                            const uint8_t u = sc.vtex_pending_list[k];
                            const uint16_t rmask = sc.vtex_pending_mask[u];
                            MsNativeTexDesc& td = pass->tex_descs[pass->tex_desc_count++];
                            td.unit = u;
                            td.is_vertex = 1u;
                            td.reg_mask = rmask;
                            td.offset       = (rmask & (1u << 0)) ? sc.vtex_val[u][0] : 0u;
                            td.format       = (rmask & (1u << 1)) ? sc.vtex_val[u][1] : 0u;
                            td.address      = (rmask & (1u << 2)) ? sc.vtex_val[u][2] : 0u;
                            td.control0     = (rmask & (1u << 3)) ? sc.vtex_val[u][3] : 0u;
                            td.control1     = (rmask & (1u << 4)) ? sc.vtex_val[u][4] : 0u;
                            td.filter       = (rmask & (1u << 5)) ? sc.vtex_val[u][5] : 0u;
                            td.image_rect   = (rmask & (1u << 6)) ? sc.vtex_val[u][6] : 0u;
                            td.border_color = (rmask & (1u << 7)) ? sc.vtex_val[u][7] : 0u;
                            td.control3     = 0u;
                            h = fnv1a_u32(h, 0x80000000u | (static_cast<uint32_t>(u) << 16) | rmask);
                            for (uint32_t r = 0u; r < 8u; ++r) {
                                if (rmask & (1u << r)) h = fnv1a_u32(h, sc.vtex_val[u][r]);
                            }
                            sc.vtex_pending_gen[u] = 0u;
                        }
                        sc.vtex_pending_count = 0u;
                        tex_hash = h;
                    }
                    grp->tex_count = pass->tex_desc_count - grp->tex_first;

                    grp->vp_upload_first = group_vp_upload_start;
                    grp->vp_upload_count = pass->vp_upload_count - group_vp_upload_start;
                    group_vp_upload_start = pass->vp_upload_count;

                    build_group_key(sc, cur_prim, vp_ucode_gen, const_hash, tex_hash, &grp->key);
                    grp->first_draw = pass->draw_count;
                    grp->draw_count = 0u;
                    grp->pad0 = 0u;
                    ++pass->group_count;
                }

                /* Emit one MsNativeDraw record. */
                if (pass->draw_count >= MS_NDL_MAX_DRAWS) {
                    return fail(MS_NDL_FB_OVERFLOW);
                }
                MsNativeDraw* dr = &pass->draws[pass->draw_count++];
                dr->first_index = first;
                dr->count = draw_cnt;
                dr->index_offset = sc.scalar_or(kSc_IndexOffset, 0u);
                dr->index_dma = sc.scalar_or(kSc_IndexDma, 0u);
                dr->restart_index = sc.scalar_or(kSc_RestartIndex, 0u);
                dr->frequency_divider = sc.scalar_or(kSc_FreqDividerOp, 0u);
                dr->group_index = pass->group_count - 1u;
                dr->begin_epoch_offset = begin_end_count;
                dr->prim_type = static_cast<uint16_t>(cur_prim);

                uint16_t dflags = sc.draw_pending_flags;
                if (is_indexed) dflags |= MS_NDL_DRAW_INDEXED;
                if (sc.scalar_or(kSc_RestartEnable, 0u) != 0u) dflags |= MS_NDL_DRAW_RESTART_ENABLE;
                if (draws_in_this_begin > 0u) dflags |= MS_NDL_DRAW_PRIM_CONTINUATION;
                dr->flags = dflags;
                sc.draw_pending_flags = 0u;

                /* Flush per-draw vertex attribute deltas. */
                dr->attr_first = pass->draw_attr_count;
                if (sc.attr_pending_count > 0u) {
                    if (pass->draw_attr_count + sc.attr_pending_count > MS_NDL_MAX_DRAW_ATTRS) {
                        return fail(MS_NDL_FB_OVERFLOW);
                    }
                    std::sort(sc.attr_pending_list, sc.attr_pending_list + sc.attr_pending_count);
                    for (uint32_t k = 0u; k < sc.attr_pending_count; ++k) {
                        const uint8_t a = sc.attr_pending_list[k];
                        const uint8_t af = sc.attr_pending_flags[a];
                        MsNativeDrawAttr& da = pass->draw_attrs[pass->draw_attr_count++];
                        da.slot = a;
                        da.flags = af;
                        da.pad0 = 0u;
                        da.offset = (af & MS_NDL_ATTR_HAS_OFFSET) ? sc.attr_off_val[a] : 0u;
                        da.format = (af & MS_NDL_ATTR_HAS_FORMAT) ? sc.attr_fmt_val[a] : 0u;
                        sc.attr_pending_gen[a] = 0u;
                    }
                    sc.attr_pending_count = 0u;
                }
                dr->attr_count = static_cast<uint16_t>(pass->draw_attr_count - dr->attr_first);

                /* Flush per-draw inline vertex_data4f lane deltas. */
                dr->inline_vdata_first = pass->inline_vdata_count;
                if (sc.inline_pending_count > 0u) {
                    if (pass->inline_vdata_count + sc.inline_pending_count >
                        MS_NDL_MAX_INLINE_VDATA) {
                        return fail(MS_NDL_FB_OVERFLOW);
                    }
                    std::sort(sc.inline_pending_list,
                              sc.inline_pending_list + sc.inline_pending_count);
                    for (uint32_t k = 0u; k < sc.inline_pending_count; ++k) {
                        const uint8_t idx = sc.inline_pending_list[k];
                        MsNativeInlineVData& iv = pass->inline_vdata[pass->inline_vdata_count++];
                        iv.attr = static_cast<uint8_t>(idx >> 2);
                        iv.lane = static_cast<uint8_t>(idx & 3u);
                        iv.pad0 = 0u;
                        iv.bits = sc.inline_val[idx];
                        sc.inline_pending_gen[idx] = 0u;
                    }
                    sc.inline_pending_count = 0u;
                }
                dr->inline_vdata_count =
                    static_cast<uint16_t>(pass->inline_vdata_count - dr->inline_vdata_first);

                ++pass->groups[pass->group_count - 1u].draw_count;
                ++draws_in_this_begin;
                continue;
            }

            /* 4. Fragment textures (0x1A00..0x1BFF, 0x1840..0x187C) and vertex textures (0x0900..0x097C). */
            if (m >= kM_SetFragTexBase && m < kM_SetFragTexBase + 16u * 0x20u) {
                const uint32_t rel = m - kM_SetFragTexBase;
                const uint32_t u = rel / 0x20u;
                const uint32_t r = (rel % 0x20u) >> 2;
                const uint32_t ord = ++write_order;
                sc.record_end_reg(kEndRegBaseFragTex + u * 8u + r, m, data, ord);
                sc.state_present_mask |= MS_NDL_ST_TEXTURES;
                const uint16_t rbit = static_cast<uint16_t>(1u << r);
                const bool known = (sc.ftex_known_gen[u] == sc.gen) &&
                                   ((sc.ftex_known_mask[u] & rbit) != 0u);
                const bool same = known && (sc.ftex_val[u][r] == data);
                if (sc.ftex_known_gen[u] != sc.gen) {
                    sc.ftex_known_gen[u] = sc.gen;
                    sc.ftex_known_mask[u] = 0u;
                }
                sc.ftex_known_mask[u] |= rbit;
                sc.ftex_val[u][r] = data;
                if (!same) {
                    if (sc.ftex_pending_gen[u] != sc.gen) {
                        sc.ftex_pending_gen[u] = sc.gen;
                        sc.ftex_pending_mask[u] = 0u;
                        sc.ftex_pending_list[sc.ftex_pending_count++] = static_cast<uint8_t>(u);
                    }
                    sc.ftex_pending_mask[u] |= rbit;
                }
                continue;
            }
            if (m >= kM_SetTexControl3Base && m < kM_SetTexControl3Base + 16u * 4u) {
                const uint32_t u = (m - kM_SetTexControl3Base) >> 2;
                const uint32_t r = 8u;
                const uint32_t ord = ++write_order;
                sc.record_end_reg(kEndRegBaseFragTexC3 + u, m, data, ord);
                sc.state_present_mask |= MS_NDL_ST_TEXTURES;
                const uint16_t rbit = static_cast<uint16_t>(1u << r);
                const bool known = (sc.ftex_known_gen[u] == sc.gen) &&
                                   ((sc.ftex_known_mask[u] & rbit) != 0u);
                const bool same = known && (sc.ftex_val[u][r] == data);
                if (sc.ftex_known_gen[u] != sc.gen) {
                    sc.ftex_known_gen[u] = sc.gen;
                    sc.ftex_known_mask[u] = 0u;
                }
                sc.ftex_known_mask[u] |= rbit;
                sc.ftex_val[u][r] = data;
                if (!same) {
                    if (sc.ftex_pending_gen[u] != sc.gen) {
                        sc.ftex_pending_gen[u] = sc.gen;
                        sc.ftex_pending_mask[u] = 0u;
                        sc.ftex_pending_list[sc.ftex_pending_count++] = static_cast<uint8_t>(u);
                    }
                    sc.ftex_pending_mask[u] |= rbit;
                }
                continue;
            }
            if (m >= kM_SetVertexTexBase && m < kM_SetVertexTexBase + 4u * 0x20u) {
                const uint32_t rel = m - kM_SetVertexTexBase;
                const uint32_t u = rel / 0x20u;
                const uint32_t r = (rel % 0x20u) >> 2;
                const uint32_t ord = ++write_order;
                sc.record_end_reg(kEndRegBaseVertTex + u * 8u + r, m, data, ord);
                sc.state_present_mask |= MS_NDL_ST_VTEXTURES;
                const uint16_t rbit = static_cast<uint16_t>(1u << r);
                const bool known = (sc.vtex_known_gen[u] == sc.gen) &&
                                   ((sc.vtex_known_mask[u] & rbit) != 0u);
                const bool same = known && (sc.vtex_val[u][r] == data);
                if (sc.vtex_known_gen[u] != sc.gen) {
                    sc.vtex_known_gen[u] = sc.gen;
                    sc.vtex_known_mask[u] = 0u;
                }
                sc.vtex_known_mask[u] |= rbit;
                sc.vtex_val[u][r] = data;
                if (!same) {
                    if (sc.vtex_pending_gen[u] != sc.gen) {
                        sc.vtex_pending_gen[u] = sc.gen;
                        sc.vtex_pending_mask[u] = 0u;
                        sc.vtex_pending_list[sc.vtex_pending_count++] = static_cast<uint8_t>(u);
                    }
                    sc.vtex_pending_mask[u] |= rbit;
                }
                continue;
            }

            /* 5. VP microcode load & upload (0x1E9C, 0x0B80..0x0BFC). */
            if (m == kM_SetTransformProgLoad) {
                vp_load_known = true;
                cur_vp_write = data * 16u;
                final_vp_load = data;
                final_vp_load_order = ++write_order;
                open_vp_upload = -1;
                vp_load_fresh = true;
                continue;
            }
            if (m >= kM_SetTransformProgramBase && m < kM_SetTransformProgramBase + 32u * 4u) {
                if (!vp_load_known) {
                    return fail(MS_NDL_FB_BAD_HEADER);
                }
                if (cur_vp_write + 4u <= kVpUcodeBytes) {
                    if (open_vp_upload < 0) {
                        if ((cur_vp_write & 15u) != 0u) {
                            return fail(MS_NDL_FB_BAD_HEADER);
                        }
                        if (pass->vp_upload_count >= MS_NDL_MAX_VP_UPLOADS) {
                            return fail(MS_NDL_FB_OVERFLOW);
                        }
                        open_vp_upload = static_cast<int32_t>(pass->vp_upload_count++);
                        MsNativeVpUpload& u = pass->vp_uploads[open_vp_upload];
                        u.load_slot = cur_vp_write / 16u;
                        u.word_offset = pass->vp_ucode_word_count;
                        u.word_count = 0u;
                        u.write_order = 0u;
                        u.flags = vp_load_fresh ? static_cast<uint8_t>(MS_NDL_VP_UPLOAD_AT_LOAD) : 0u;
                        vp_load_fresh = false;
                    }
                    if (pass->vp_ucode_word_count >= MS_NDL_MAX_VP_UCODE_WORDS) {
                        return fail(MS_NDL_FB_OVERFLOW);
                    }
                    const uint32_t ord = ++write_order;
                    pass->vp_ucode_words[pass->vp_ucode_word_count++] = data;
                    MsNativeVpUpload& u = pass->vp_uploads[open_vp_upload];
                    ++u.word_count;
                    u.write_order = ord;
                    cur_vp_write += 4u;
                    last_vp_word_order = ord;
                    ++vp_ucode_gen;
                }
                continue;
            }

            /* 6. Per-draw geometry scalars (restart index, frequency divider). */
            if (m == kM_SetRestartIndexEnable) {
                const uint32_t ord = ++write_order;
                sc.record_end_reg(kSc_RestartEnable, m, data, ord);
                const uint32_t norm = data ? 1u : 0u;
                const bool same = (sc.scalar_gen[kSc_RestartEnable] == sc.gen &&
                                   sc.scalar_val[kSc_RestartEnable] == norm);
                sc.scalar_gen[kSc_RestartEnable] = sc.gen;
                sc.scalar_val[kSc_RestartEnable] = norm;
                if (!same) sc.draw_pending_flags |= MS_NDL_DRAW_HAS_RESTART_EN;
                continue;
            }
            if (m == kM_SetRestartIndex) {
                const uint32_t ord = ++write_order;
                sc.record_end_reg(kSc_RestartIndex, m, data, ord);
                const bool same = (sc.scalar_gen[kSc_RestartIndex] == sc.gen &&
                                   sc.scalar_val[kSc_RestartIndex] == data);
                sc.scalar_gen[kSc_RestartIndex] = sc.gen;
                sc.scalar_val[kSc_RestartIndex] = data;
                if (!same) sc.draw_pending_flags |= MS_NDL_DRAW_HAS_RESTART_IDX;
                continue;
            }
            if (m == kM_SetFreqDividerOp) {
                const uint32_t ord = ++write_order;
                sc.record_end_reg(kSc_FreqDividerOp, m, data, ord);
                const bool same = (sc.scalar_gen[kSc_FreqDividerOp] == sc.gen &&
                                   sc.scalar_val[kSc_FreqDividerOp] == data);
                sc.scalar_gen[kSc_FreqDividerOp] = sc.gen;
                sc.scalar_val[kSc_FreqDividerOp] = data;
                if (!same) sc.draw_pending_flags |= MS_NDL_DRAW_HAS_FREQ_DIV;
                continue;
            }

            /* 7. Inline vertex attribute data (4F/2F/2S/4UB/4S -> canonical vertex_data4f). */
            if (m >= kM_SetVertexData4FBase && m < kM_SetVertexData4FBase + 16u * 16u) {
                const uint32_t attr = (m - kM_SetVertexData4FBase) >> 4;
                const uint32_t lane = ((m - kM_SetVertexData4FBase) >> 2) & 3u;
                sc.record_inline_lane(attr, lane, data, ++write_order);
                continue;
            }
            if (m >= kM_SetVertexData2FBase && m < kM_SetVertexData2FBase + 16u * 8u) {
                const uint32_t attr = (m - kM_SetVertexData2FBase) >> 3;
                const uint32_t lane = ((m - kM_SetVertexData2FBase) >> 2) & 1u;
                sc.record_inline_lane(attr, lane, data, ++write_order);
                continue;
            }
            if (m >= kM_SetVertexData2SBase && m < kM_SetVertexData2SBase + 16u * 4u) {
                const uint32_t attr = (m - kM_SetVertexData2SBase) >> 2;
                const uint32_t ord = ++write_order;
                const float f0 = static_cast<float>(static_cast<int16_t>(data & 0xFFFFu));
                const float f1 = static_cast<float>(static_cast<int16_t>(data >> 16));
                sc.record_inline_lane(attr, 0u, float_to_bits(f0), ord);
                sc.record_inline_lane(attr, 1u, float_to_bits(f1), ord);
                continue;
            }
            if (m >= kM_SetVertexData4UBBase && m < kM_SetVertexData4UBBase + 16u * 4u) {
                const uint32_t attr = (m - kM_SetVertexData4UBBase) >> 2;
                const uint32_t ord = ++write_order;
                for (uint32_t c = 0u; c < 4u; ++c) {
                    const float fc = static_cast<float>((data >> (c * 8u)) & 0xFFu) / 255.0f;
                    sc.record_inline_lane(attr, c, float_to_bits(fc), ord);
                }
                continue;
            }
            if (m >= kM_SetVertexData4SBase && m < kM_SetVertexData4SBase + 16u * 8u) {
                const uint32_t attr = (m - kM_SetVertexData4SBase) >> 3;
                const uint32_t half = ((m - kM_SetVertexData4SBase) >> 2) & 2u;
                const uint32_t ord = ++write_order;
                const float f0 = static_cast<float>(static_cast<int16_t>(data & 0xFFFFu));
                const float f1 = static_cast<float>(static_cast<int16_t>(data >> 16));
                sc.record_inline_lane(attr, half, float_to_bits(f0), ord);
                sc.record_inline_lane(attr, half + 1u, float_to_bits(f1), ord);
                continue;
            }

            /* 8. Group-level scalar NV4097 state registers. */
            uint32_t present_bit = 0u;
            const int sid = lookup_scalar_method(m, &present_bit);
            if (sid >= 0) {
                const uint32_t ord = ++write_order;
                sc.record_end_reg(static_cast<uint32_t>(sid), m, data, ord);
                sc.state_present_mask |= present_bit;
                const bool same = (sc.scalar_gen[sid] == sc.gen && sc.scalar_val[sid] == data);
                sc.scalar_gen[sid] = sc.gen;
                sc.scalar_val[sid] = data;
                sc.scalar_method[sid] = m;
                if (!same) {
                    if (sc.scalar_pending_gen[sid] != sc.gen) {
                        sc.scalar_pending_gen[sid] = sc.gen;
                        sc.scalar_pending_list[sc.scalar_pending_count++] =
                            static_cast<uint8_t>(sid);
                    }
                    sc.scalar_pending_order[sid] = ord;
                }
                continue;
            }

            /* 9. Benign hardware no-ops emitted by Ice::Render::CommandContext. */
            if (is_benign_noop_method(m)) {
                continue;
            }

            /* Anything else (surfaces, clears, labels, reports, semaphores,
             * immediate/instanced draws, unknown methods) aborts to guest FIFO. */
            return fail(MS_NDL_FB_UNSUPPORTED_METHOD);
        }

        pos += count;
    }

    if (in_begin_end) {
        return fail(MS_NDL_FB_BAD_HEADER);
    }
    if (pass->draw_count == 0u) {
        return fail(MS_NDL_FB_EMPTY_SPAN);
    }

    /* Finalize the end-state last-write table (sorted ascending write_order)
     * and the count of the constant words after the last group. */
    pass->end_state.begin_end_count = begin_end_count;
    pass->end_state.final_vp_load = final_vp_load;
    pass->end_state.final_vp_load_order = final_vp_load_order;
    pass->end_state.last_vp_word_order = last_vp_word_order;
    pass->end_state.has_final_vp_load =
        (vp_load_known && final_vp_load_order > last_vp_word_order) ? 1u : 0u;
    pass->end_state.final_prim_type = static_cast<uint8_t>(cur_prim);

    pass->end_state.reg_write_count = sc.end_reg_count;
    for (uint32_t k = 0u; k < sc.end_reg_count; ++k) {
        pass->end_reg_writes[k] = sc.end_reg_slot[sc.end_reg_list[k]];
    }
    std::sort(pass->end_reg_writes,
              pass->end_reg_writes + pass->end_state.reg_write_count,
              [](const MsNativeRegWrite& a, const MsNativeRegWrite& b) {
                  return a.write_order < b.write_order;
              });

    pass->end_state.const_write_count = sc.const_pending_words;

    if (out_partial_draws) *out_partial_draws = pass->draw_count;
    return MS_NDL_FB_NONE;
}

void replay_vp_upload_item(const MsNativeDrawPass* pass, const MsNativeVpUpload& u,
                           MsNativeMethodApplyFn apply_fn, void* userdata) {
    if (u.flags & MS_NDL_VP_UPLOAD_AT_LOAD) {
        apply_fn(userdata, kM_SetTransformProgLoad, u.load_slot);
    }
    for (uint32_t i = 0u; i < u.word_count; ++i) {
        apply_fn(userdata, kM_SetTransformProgramBase + (i & 31u) * 4u,
                 pass->vp_ucode_words[u.word_offset + i]);
    }
}

void replay_tex_desc_item(const MsNativeTexDesc& td,
                          MsNativeMethodApplyFn apply_fn, void* userdata) {
    const uint32_t vals[9] = {
        td.offset, td.format, td.address, td.control0,
        td.control1, td.filter, td.image_rect, td.border_color, td.control3
    };
    const uint32_t base = td.is_vertex
        ? (kM_SetVertexTexBase + static_cast<uint32_t>(td.unit) * 0x20u)
        : (kM_SetFragTexBase + static_cast<uint32_t>(td.unit) * 0x20u);
    for (uint32_t r = 0u; r < 8u; ++r) {
        if (td.reg_mask & (1u << r)) {
            apply_fn(userdata, base + r * 4u, vals[r]);
        }
    }
    if (!td.is_vertex && (td.reg_mask & (1u << 8))) {
        apply_fn(userdata, kM_SetTexControl3Base + static_cast<uint32_t>(td.unit) * 4u,
                 td.control3);
    }
}

/* Applies the last writes of the pass in FIFO order. The families touch
 * different registers, so their order against each other is free. */
void replay_end_writes(const MsNativeDrawPass* pass,
                       MsNativeMethodApplyFn apply_fn,
                       void* userdata) {
    const MsNativeEndState& es = pass->end_state;
    for (uint32_t i = 0u; i < pass->vp_upload_count; ++i) {
        replay_vp_upload_item(pass, pass->vp_uploads[i], apply_fn, userdata);
    }
    for (uint32_t i = 0u; i < es.reg_write_count; ++i) {
        const MsNativeRegWrite& rw = pass->end_reg_writes[i];
        apply_fn(userdata, rw.method, rw.data);
    }
    /* The constant words after the last group are the last words of the list. */
    const uint32_t first = pass->const_word_count - es.const_write_count;
    for (uint32_t i = first; i < pass->const_word_count; ++i) {
        apply_fn(userdata, pass->const_words[i].method, pass->const_words[i].data);
    }
    if (es.has_final_vp_load) {
        apply_fn(userdata, kM_SetTransformProgLoad, es.final_vp_load);
    }
}

} /* namespace */

/* ---------------------------------------------------------------------------
 * Two-level PPU hook entries (bound by scripts/native_game_binding.py)
 * -------------------------------------------------------------------------*/

void native_shadow_pass_scope(ppu_context* ctx) {
    const MainSplitPart main_split_part(MS_PART_SHADOW);   /* MS_RENDER_SPLIT */
    Runtime& rt = runtime();
    if (rt.mode == MS_NDL_MODE_OFF) {
        rt.record_fallback(MS_NDL_FB_MODE_OFF, 0u);
        game_original_shadow_pass_scope(ctx);
        return;
    }
    ScopeGuard guard;
    game_original_shadow_pass_scope(ctx);
}

void native_shadow_pass_list(ppu_context* ctx) {
    const MainSplitPart main_split_part(MS_PART_SHADOW);   /* MS_RENDER_SPLIT */
    Runtime& rt = runtime();
    if (tl_shadow_scope_depth <= 0) {
        rt.out_of_scope_calls.fetch_add(1, std::memory_order_relaxed);
        game_original_shadow_pass_list(ctx);
        return;
    }
    if (rt.mode == MS_NDL_MODE_OFF) {
        game_original_shadow_pass_list(ctx);
        return;
    }

    const uint32_t ctx_ea = rt.context_addr;
    const uint32_t ctrl_ptr_ea = rt.ctrl_ptr_addr;

    const uint32_t saved_begin = vm_read32(ctx_ea + 0u);
    const uint32_t saved_end   = vm_read32(ctx_ea + 4u);
    const uint32_t saved_cur   = vm_read32(ctx_ea + 8u);
    const uint32_t ctrl_ea     = vm_read32(ctrl_ptr_ea);
    const uint32_t saved_put   = ctrl_ea ? vm_read32(ctrl_ea + 0u) : 0u;

    /* Run lifted RenderList::Render verbatim so all guest RAM mutations stay identical. */
    game_original_shadow_pass_list(ctx);

    const uint32_t end_begin = vm_read32(ctx_ea + 0u);
    const uint32_t end_end   = vm_read32(ctx_ea + 4u);
    const uint32_t end_cur   = vm_read32(ctx_ea + 8u);
    const uint32_t end_ctrl  = vm_read32(ctrl_ptr_ea);
    const uint32_t end_put   = end_ctrl ? vm_read32(end_ctrl + 0u) : 0u;

    /* Span guard: single contiguous forward FIFO segment, no wrap, no mid-span kick. */
    if (saved_begin == 0u || saved_end <= saved_begin ||
        (saved_cur & 3u) != 0u || (end_cur & 3u) != 0u ||
        end_begin != saved_begin || end_end != saved_end ||
        saved_cur < saved_begin || saved_cur > saved_end ||
        end_cur < saved_cur || end_cur > saved_end ||
        end_ctrl != ctrl_ea || end_put != saved_put) {
        rt.record_fallback(MS_NDL_FB_WRAP_OR_JUMP, 0u);
        return;
    }

    if (end_cur == saved_cur) {
        rt.record_fallback(MS_NDL_FB_EMPTY_SPAN, 0u);
        return;
    }

    rt.ensure_buffers();
    if (!rt.buffers_ready()) {
        rt.record_fallback(MS_NDL_FB_RING_BUSY, 0u);
        return;
    }

    if (rt.mode == MS_NDL_MODE_COMPARE && !rt.compare_queue_has_space()) {
        rt.record_fallback(MS_NDL_FB_RING_BUSY, 0u);
        return;
    }

    /* Acquire one free ring slot. */
    uint32_t slot = MS_NDL_RING_SLOTS;
    const uint32_t start = rt.next_slot.load(std::memory_order_relaxed);
    for (uint32_t attempt = 0u; attempt < MS_NDL_RING_SLOTS; ++attempt) {
        const uint32_t cand = (start + attempt) % MS_NDL_RING_SLOTS;
        uint32_t expected = kSlotFree;
        if (rt.slot_state[cand].compare_exchange_strong(
                expected, kSlotBusy, std::memory_order_acquire, std::memory_order_relaxed)) {
            slot = cand;
            rt.next_slot.store((cand + 1u) % MS_NDL_RING_SLOTS, std::memory_order_relaxed);
            break;
        }
    }
    if (slot >= MS_NDL_RING_SLOTS) {
        rt.record_fallback(MS_NDL_FB_RING_BUSY, 0u);
        return;
    }

    const uint32_t word_count = (end_cur - saved_cur) / 4u;
    const uint32_t pass_id = rt.next_pass_id.fetch_add(1u, std::memory_order_relaxed);
    const uint64_t frame_index = rt.next_frame_index.fetch_add(1u, std::memory_order_relaxed);
    uint32_t partial_draws = 0u;

    const MsNativeFallbackReason reason = compile_span_impl(
        vm_base + saved_cur, word_count, saved_cur, end_cur,
        slot, pass_id, frame_index, *rt.scratch, &rt.ring[slot], &partial_draws);

    if (reason != MS_NDL_FB_NONE) {
        rt.slot_state[slot].store(kSlotFree, std::memory_order_release);
        rt.record_fallback(reason, partial_draws);
        return;
    }

    const MsNativeDrawPass& compiled = rt.ring[slot];
    rt.slot_state[slot].store(kSlotReady, std::memory_order_release);
    rt.native_passes.fetch_add(1, std::memory_order_relaxed);
    rt.native_draws.fetch_add(compiled.draw_count, std::memory_order_relaxed);
    rt.native_groups.fetch_add(compiled.group_count, std::memory_order_relaxed);

    if (rt.mode == MS_NDL_MODE_NATIVE) {
        /* Replace [saved_cur, end_cur) with one sideband marker word and rewind current. */
        const uint32_t marker = MS_NDL_MARKER_BASE | (slot & MS_NDL_MARKER_SLOT_MASK);
        vm_write32(saved_cur, marker);
        vm_write32(ctx_ea + 8u, saved_cur + 4u);
    } else {
        /* Compare mode: leave guest FIFO bytes and current untouched; push compare entry. */
        MsNativeCompareSpan span{};
        span.fifo_start_ea = saved_cur;
        span.fifo_end_ea = end_cur;
        span.slot_index = slot;
        span.pass_id = pass_id;
        span.frame_index = frame_index;
        if (!rt.compare_queue_push(span)) {
            /* Should not occur because compare_queue_has_space() succeeded above. */
            rt.slot_state[slot].store(kSlotFree, std::memory_order_release);
            rt.record_fallback(MS_NDL_FB_RING_BUSY, compiled.draw_count);
            return;
        }
        rt.compare_passes.fetch_add(1, std::memory_order_relaxed);
    }
}

/* ---------------------------------------------------------------------------
 * C ABI exports (declared in native_draw_list.h)
 * -------------------------------------------------------------------------*/

extern "C" {

MsNativeShadowMode ms_shadow_pass_mode(void) {
    return runtime().mode;
}

const char* ms_ndl_fallback_reason_name(MsNativeFallbackReason reason) {
    switch (reason) {
    case MS_NDL_FB_NONE:               return "none";
    case MS_NDL_FB_MODE_OFF:           return "mode_off";
    case MS_NDL_FB_OUT_OF_SCOPE:       return "out_of_scope";
    case MS_NDL_FB_EMPTY_SPAN:         return "empty_span";
    case MS_NDL_FB_WRAP_OR_JUMP:       return "wrap_or_jump";
    case MS_NDL_FB_UNSUPPORTED_METHOD: return "unsupported_method";
    case MS_NDL_FB_BAD_HEADER:         return "bad_header";
    case MS_NDL_FB_OVERFLOW:           return "overflow";
    case MS_NDL_FB_RING_BUSY:          return "ring_busy";
    case MS_NDL_FB_UNSUPPORTED_PRIM:   return "unsupported_prim";
    default:                           return "unknown";
    }
}

const MsNativeDrawPass* ms_ndl_acquire_slot(uint32_t slot_index) {
    Runtime& rt = runtime();
    if (slot_index >= MS_NDL_RING_SLOTS || !rt.ring) {
        return nullptr;
    }
    uint32_t expected = kSlotReady;
    if (!rt.slot_state[slot_index].compare_exchange_strong(
            expected, kSlotInUse, std::memory_order_acquire, std::memory_order_relaxed)) {
        return nullptr;
    }
    return &rt.ring[slot_index];
}

void ms_ndl_release_slot(uint32_t slot_index) {
    Runtime& rt = runtime();
    if (slot_index >= MS_NDL_RING_SLOTS) {
        return;
    }
    rt.slot_state[slot_index].store(kSlotFree, std::memory_order_release);
}

int ms_ndl_compare_peek(MsNativeCompareSpan* out) {
    Runtime& rt = runtime();
    const uint32_t head = rt.compare_head.load(std::memory_order_relaxed);
    const uint32_t tail = rt.compare_tail.load(std::memory_order_acquire);
    if (head == tail) {
        return 0;
    }
    if (out) {
        *out = rt.compare_q[head & (MS_NDL_COMPARE_QUEUE_SLOTS - 1u)];
    }
    return 1;
}

int ms_ndl_compare_pop(MsNativeCompareSpan* out) {
    Runtime& rt = runtime();
    const uint32_t head = rt.compare_head.load(std::memory_order_relaxed);
    const uint32_t tail = rt.compare_tail.load(std::memory_order_acquire);
    if (head == tail) {
        return 0;
    }
    if (out) {
        *out = rt.compare_q[head & (MS_NDL_COMPARE_QUEUE_SLOTS - 1u)];
    }
    rt.compare_head.store(head + 1u, std::memory_order_release);
    return 1;
}

void ms_ndl_record_compare_result(uint32_t compared_draws,
                                  uint32_t mismatched_draws,
                                  uint32_t end_state_mismatches) {
    Runtime& rt = runtime();
    rt.compare_draws.fetch_add(compared_draws, std::memory_order_relaxed);
    rt.compare_mismatches.fetch_add(mismatched_draws, std::memory_order_relaxed);
    rt.compare_end_state_mismatches.fetch_add(end_state_mismatches, std::memory_order_relaxed);
}

void ms_ndl_get_counters(MsNativePassCounters* out) {
    if (!out) return;
    Runtime& rt = runtime();
    out->native_passes = rt.native_passes.load(std::memory_order_relaxed);
    out->fallback_passes = rt.fallback_passes.load(std::memory_order_relaxed);
    out->native_draws = rt.native_draws.load(std::memory_order_relaxed);
    out->native_groups = rt.native_groups.load(std::memory_order_relaxed);
    out->fallback_draws = rt.fallback_draws.load(std::memory_order_relaxed);
    out->out_of_scope_calls = rt.out_of_scope_calls.load(std::memory_order_relaxed);
    out->compare_passes = rt.compare_passes.load(std::memory_order_relaxed);
    out->compare_draws = rt.compare_draws.load(std::memory_order_relaxed);
    out->compare_mismatches = rt.compare_mismatches.load(std::memory_order_relaxed);
    out->compare_end_state_mismatches = rt.compare_end_state_mismatches.load(std::memory_order_relaxed);
    for (uint32_t i = 0u; i < MS_NDL_FB_COUNT; ++i) {
        out->fb_reasons[i] = rt.fb_reasons[i].load(std::memory_order_relaxed);
    }
}

void ms_ndl_log_counters(void) {
    MsNativePassCounters c{};
    ms_ndl_get_counters(&c);
    if (runtime().mode == MS_NDL_MODE_OFF && c.native_passes == 0u && c.fallback_passes == 0u) {
        return;
    }
    std::fprintf(
        stderr,
        "[native-shadow] mode=%u native_passes=%llu fallback_passes=%llu "
        "native_draws=%llu native_groups=%llu fallback_draws=%llu "
        "compare_passes=%llu compare_draws=%llu compare_mismatches=%llu "
        "end_state_mismatches=%llu fb_empty=%llu fb_wrap=%llu fb_method=%llu "
        "fb_header=%llu fb_overflow=%llu fb_ring=%llu fb_prim=%llu\n",
        static_cast<unsigned>(runtime().mode),
        static_cast<unsigned long long>(c.native_passes),
        static_cast<unsigned long long>(c.fallback_passes),
        static_cast<unsigned long long>(c.native_draws),
        static_cast<unsigned long long>(c.native_groups),
        static_cast<unsigned long long>(c.fallback_draws),
        static_cast<unsigned long long>(c.compare_passes),
        static_cast<unsigned long long>(c.compare_draws),
        static_cast<unsigned long long>(c.compare_mismatches),
        static_cast<unsigned long long>(c.compare_end_state_mismatches),
        static_cast<unsigned long long>(c.fb_reasons[MS_NDL_FB_EMPTY_SPAN]),
        static_cast<unsigned long long>(c.fb_reasons[MS_NDL_FB_WRAP_OR_JUMP]),
        static_cast<unsigned long long>(c.fb_reasons[MS_NDL_FB_UNSUPPORTED_METHOD]),
        static_cast<unsigned long long>(c.fb_reasons[MS_NDL_FB_BAD_HEADER]),
        static_cast<unsigned long long>(c.fb_reasons[MS_NDL_FB_OVERFLOW]),
        static_cast<unsigned long long>(c.fb_reasons[MS_NDL_FB_RING_BUSY]),
        static_cast<unsigned long long>(c.fb_reasons[MS_NDL_FB_UNSUPPORTED_PRIM]));
}

uint64_t ms_ndl_span_hash(const uint8_t* fifo_bytes_be, uint32_t word_count) {
    uint64_t h = 14695981039346656037ull;
    if (!fifo_bytes_be || word_count < 2u) return h;
    for (uint32_t i = 1u; i < word_count; ++i) {
        h = fnv1a_u32(h, read_be32(fifo_bytes_be + static_cast<size_t>(i) * 4u));
    }
    return h;
}

MsNativeFallbackReason ms_ndl_compile_fifo_span(const uint8_t* fifo_bytes_be,
                                                uint32_t word_count,
                                                uint32_t fifo_start_ea,
                                                uint32_t fifo_end_ea,
                                                uint32_t slot_index,
                                                uint32_t pass_id,
                                                uint64_t frame_index,
                                                MsNativeDrawPass* out_pass,
                                                uint32_t* out_partial_draws) {
    Runtime& rt = runtime();
    rt.ensure_buffers();
    if (!rt.buffers_ready()) {
        if (out_partial_draws) *out_partial_draws = 0u;
        return MS_NDL_FB_RING_BUSY;
    }
    return compile_span_impl(fifo_bytes_be, word_count, fifo_start_ea, fifo_end_ea,
                             slot_index, pass_id, frame_index,
                             *rt.scratch, out_pass, out_partial_draws);
}

void ms_ndl_replay_group_state(const MsNativeDrawPass* pass,
                               uint32_t group_index,
                               MsNativeMethodApplyFn apply_fn,
                               void* userdata) {
    if (!pass || !apply_fn || group_index >= pass->group_count) {
        return;
    }
    const MsNativeGroup& grp = pass->groups[group_index];

    for (uint32_t i = 0u; i < grp.vp_upload_count; ++i) {
        replay_vp_upload_item(pass, pass->vp_uploads[grp.vp_upload_first + i],
                              apply_fn, userdata);
    }
    for (uint32_t i = 0u; i < grp.reg_count; ++i) {
        const MsNativeRegWrite& rw = pass->group_reg_writes[grp.reg_first + i];
        apply_fn(userdata, rw.method, rw.data);
    }
    if (grp.const_block_id != MS_NDL_NO_CONST_BLOCK &&
        grp.const_block_id < pass->const_block_count) {
        const MsNativeConstBlock& blk = pass->const_blocks[grp.const_block_id];
        for (uint32_t i = 0u; i < blk.word_count; ++i) {
            const MsNativeConstWord& cw = pass->const_words[blk.first_word + i];
            apply_fn(userdata, cw.method, cw.data);
        }
    }
    for (uint32_t i = 0u; i < grp.tex_count; ++i) {
        replay_tex_desc_item(pass->tex_descs[grp.tex_first + i], apply_fn, userdata);
    }
}

void ms_ndl_replay_draw_state(const MsNativeDrawPass* pass,
                              uint32_t draw_index,
                              MsNativeMethodApplyFn apply_fn,
                              void* userdata) {
    if (!pass || !apply_fn || draw_index >= pass->draw_count) {
        return;
    }
    const MsNativeDraw& dr = pass->draws[draw_index];
    for (uint32_t i = 0u; i < dr.attr_count; ++i) {
        const MsNativeDrawAttr& da = pass->draw_attrs[dr.attr_first + i];
        if (da.flags & MS_NDL_ATTR_HAS_OFFSET) {
            apply_fn(userdata, kM_SetVertexAttrOffsetBase + static_cast<uint32_t>(da.slot) * 4u,
                     da.offset);
        }
        if (da.flags & MS_NDL_ATTR_HAS_FORMAT) {
            apply_fn(userdata, kM_SetVertexAttrFormatBase + static_cast<uint32_t>(da.slot) * 4u,
                     da.format);
        }
    }
    for (uint32_t i = 0u; i < dr.inline_vdata_count; ++i) {
        const MsNativeInlineVData& iv = pass->inline_vdata[dr.inline_vdata_first + i];
        apply_fn(userdata,
                 kM_SetVertexData4FBase + static_cast<uint32_t>(iv.attr) * 16u +
                     static_cast<uint32_t>(iv.lane) * 4u,
                 iv.bits);
    }
    if (dr.flags & MS_NDL_DRAW_HAS_INDEX_OFFSET) {
        apply_fn(userdata, kM_SetIndexArrayAddress, dr.index_offset);
    }
    if (dr.flags & MS_NDL_DRAW_HAS_INDEX_DMA) {
        apply_fn(userdata, kM_SetIndexArrayDma, dr.index_dma);
    }
    if (dr.flags & MS_NDL_DRAW_HAS_RESTART_EN) {
        apply_fn(userdata, kM_SetRestartIndexEnable,
                 (dr.flags & MS_NDL_DRAW_RESTART_ENABLE) ? 1u : 0u);
    }
    if (dr.flags & MS_NDL_DRAW_HAS_RESTART_IDX) {
        apply_fn(userdata, kM_SetRestartIndex, dr.restart_index);
    }
    if (dr.flags & MS_NDL_DRAW_HAS_FREQ_DIV) {
        apply_fn(userdata, kM_SetFreqDividerOp, dr.frequency_divider);
    }
}

void ms_ndl_replay_end_state(const MsNativeDrawPass* pass,
                             MsNativeMethodApplyFn apply_fn,
                             void* userdata,
                             uint32_t replayed_begins,
                             uint32_t* out_begin_epoch_extra) {
    if (out_begin_epoch_extra) *out_begin_epoch_extra = 0u;
    if (!pass || !apply_fn) {
        return;
    }
    const uint32_t count = pass->end_state.begin_end_count;
    uint32_t extra = (count > replayed_begins) ? count - replayed_begins : 0u;
    if (extra != 0u) {
        /* An empty BEGIN..END of the guest FIFO has no draw, so the walk did
         * not send it. One pair restores primitive_type and one begin count.
         * The pair comes first: the end writes must leave their flags set. */
        apply_fn(userdata, kM_SetBeginEnd, pass->end_state.final_prim_type);
        apply_fn(userdata, kM_SetBeginEnd, 0u);
        --extra;
    }
    replay_end_writes(pass, apply_fn, userdata);
    if (out_begin_epoch_extra) *out_begin_epoch_extra = extra;
}

#ifdef MOTORSTORM_SHADOW_PASS_FIXTURE
void ms_shadow_pass_fixture_reset(const char* mode_override,
                                  uint32_t context_addr,
                                  uint32_t ctrl_ptr_addr) {
    Runtime& rt = runtime();
    MsNativeShadowMode parsed = MS_NDL_MODE_OFF;
    /* An unknown value sets the off mode. The fixture tests the parser alone. */
    (void)Runtime::parse_mode_string(mode_override, &parsed);
    rt.mode = parsed;
    rt.context_addr = context_addr;
    rt.ctrl_ptr_addr = ctrl_ptr_addr;
    tl_shadow_scope_depth = 0;
    for (uint32_t i = 0u; i < MS_NDL_RING_SLOTS; ++i) {
        rt.slot_state[i].store(kSlotFree, std::memory_order_relaxed);
    }
    rt.next_slot.store(0u, std::memory_order_relaxed);
    rt.next_pass_id.store(1u, std::memory_order_relaxed);
    rt.next_frame_index.store(0u, std::memory_order_relaxed);
    rt.compare_head.store(0u, std::memory_order_relaxed);
    rt.compare_tail.store(0u, std::memory_order_relaxed);
    rt.native_passes.store(0u, std::memory_order_relaxed);
    rt.fallback_passes.store(0u, std::memory_order_relaxed);
    rt.native_draws.store(0u, std::memory_order_relaxed);
    rt.native_groups.store(0u, std::memory_order_relaxed);
    rt.fallback_draws.store(0u, std::memory_order_relaxed);
    rt.out_of_scope_calls.store(0u, std::memory_order_relaxed);
    rt.compare_passes.store(0u, std::memory_order_relaxed);
    rt.compare_draws.store(0u, std::memory_order_relaxed);
    rt.compare_mismatches.store(0u, std::memory_order_relaxed);
    rt.compare_end_state_mismatches.store(0u, std::memory_order_relaxed);
    for (uint32_t i = 0u; i < MS_NDL_FB_COUNT; ++i) {
        rt.fb_reasons[i].store(0u, std::memory_order_relaxed);
    }
}

int ms_shadow_pass_fixture_parse_mode(const char* value, int* out_mode) {
    MsNativeShadowMode m = MS_NDL_MODE_OFF;
    if (!Runtime::parse_mode_string(value, &m)) return 0;
    if (out_mode) *out_mode = static_cast<int>(m);
    return 1;
}

int ms_shadow_pass_fixture_benign(uint32_t method) {
    return is_benign_noop_method(method) ? 1 : 0;
}

uint32_t ms_shadow_pass_fixture_scalar_count(void) {
    return kSc_GroupScalarCount;
}

int ms_shadow_pass_fixture_scalar_method(uint32_t scalar_id, uint32_t* out_method) {
    uint32_t present_bit = 0u;
    if (scalar_id >= kSc_GroupScalarCount || !out_method) return 0;
    for (uint32_t m = 0u; m < 0x2000u; m += 4u) {
        if (lookup_scalar_method(m, &present_bit) == static_cast<int>(scalar_id)) {
            *out_method = m;
            return 1;
        }
    }
    return 0;
}

void ms_shadow_pass_fixture_group_key(const uint32_t* present, const uint32_t* value,
                                      MsNativeGroupKey* out) {
    Runtime& rt = runtime();
    rt.ensure_buffers();
    CompilerScratch& sc = *rt.scratch;
    sc.reset_for_pass();
    for (uint32_t id = 0u; id < kSc_GroupScalarCount; ++id) {
        if (present[id]) {
            sc.scalar_gen[id] = sc.gen;
            sc.scalar_val[id] = value[id];
        }
    }
    build_group_key(sc, kRsxPrimTriangles, 0u, 0ull, 0ull, out);
}
#endif

} /* extern "C" */
