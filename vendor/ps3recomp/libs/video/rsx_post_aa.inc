/* RSX_POST_AA=fxaa or smaa: smooth the edges of the picture on its way to the display.
 * Included by rsx_d3d12_backend.c after the offscreen targets.
 *
 * The title has a smoothing of its own: it draws the scene with two samples a
 * pixel. RSX_POST_AA=none leaves it out (rsx_res_scale_single), and fxaa-only
 * and smaa-only have this pass in its place. 0 is the title as it is.
 *
 * A title draws its scene to an offscreen target, copies the finished picture
 * from a target of the size of the display to the display buffer, and draws its
 * HUD over it. With the switch, a draw to the display buffer that reads such a
 * target reads a smoothed copy of it. The HUD comes later, so text and dials
 * stay sharp, and the target keeps its own pixels for the passes that read it.
 *
 * A compute pass makes the copy just before the draw that needs it, once for
 * each state of the target. Its pixels are those of the host, also with
 * RSX_RES_SCALE.
 *
 * smaa is SMAA 1x with the preset HIGH and edges by brightness (third_party/smaa,
 * MIT License, the files of sp00nznet/ps3recomp#470). Three passes: the edges, the
 * shape of each edge as a share of the neighbour, and the blend.
 *
 * The shader of fxaa is adapted from sp00nznet/ps3recomp#938 (rsx_vk_post_aa.comp, MIT
 * License), a compact filter in the way of FXAA: the contrast of the brightness
 * around a pixel finds edges, a short search along the edge finds its two ends,
 * and the pixel is read again across the edge, by its distance to the nearer
 * end. A second term softens single pixels. */
static const char post_aa_cs[] =
    "Texture2D<float4> src : register(t0);\n"
    "RWTexture2D<unorm float4> dst : register(u0);\n"
    "SamplerState lin : register(s0);\n"
    "cbuffer Size : register(b0) { uint2 size; };\n"
    "static const int STEPS = 10;\n"
    "static const float pace[10] = { 1.0, 1.0, 1.0, 1.0, 1.0, 1.5, 2.0, 2.0, 4.0, 8.0 };\n"
    "float luma(float3 c) { return dot(c, float3(0.299, 0.587, 0.114)); }\n"
    "float at(float2 uv) { return luma(src.SampleLevel(lin, uv, 0.0).rgb); }\n"
    "float near(int2 p, int x, int y) { return luma(src.Load(int3(clamp(p + int2(x, y), int2(0, 0), int2(size) - 1), 0)).rgb); }\n"
    "[numthreads(8,8,1)] void main(uint3 id : SV_DispatchThreadID) {\n"
    "    if (any(id.xy >= size)) return;\n"
    "    int2 p = int2(id.xy); float2 rcp = 1.0 / float2(size); float2 uv = (float2(id.xy) + 0.5) * rcp;\n"
    "    float4 c = src.Load(int3(p, 0)); float lC = luma(c.rgb);\n"
    "    float lS = near(p, 0, 1), lN = near(p, 0, -1), lW = near(p, -1, 0), lE = near(p, 1, 0);\n"
    "    float lo = min(lC, min(min(lS, lN), min(lW, lE))), hi = max(lC, max(max(lS, lN), max(lW, lE)));\n"
    "    float range = hi - lo;\n"
    "    if (range < max(0.0312, hi * 0.125)) { dst[p] = c; return; }\n"   /* no edge, or one that nobody sees */
    "    float lSW = near(p, -1, 1), lNE = near(p, 1, -1), lNW = near(p, -1, -1), lSE = near(p, 1, 1);\n"
    "    float edgeH = abs(-2.0 * lW + lSW + lNW) + 2.0 * abs(-2.0 * lC + lN + lS) + abs(-2.0 * lE + lSE + lNE);\n"
    "    float edgeV = abs(-2.0 * lN + lNE + lNW) + 2.0 * abs(-2.0 * lC + lW + lE) + abs(-2.0 * lS + lSW + lSE);\n"
    "    bool horz = edgeH >= edgeV;\n"
    "    float l1 = horz ? lN : lW, l2 = horz ? lS : lE;\n"                /* the side of the edge */
    "    float g1 = abs(l1 - lC), g2 = abs(l2 - lC);\n"
    "    float across = horz ? rcp.y : rcp.x, middle;\n"
    "    if (g1 >= g2) { across = -across; middle = 0.5 * (l1 + lC); } else middle = 0.5 * (l2 + lC);\n"
    "    float limit = 0.25 * max(g1, g2);\n"
    "    float2 along = horz ? float2(rcp.x, 0.0) : float2(0.0, rcp.y);\n"
    "    float2 line_uv = uv + (horz ? float2(0.0, 0.5 * across) : float2(0.5 * across, 0.0));\n"
    "    float2 uv1 = line_uv - along, uv2 = line_uv + along;\n"
    "    float e1 = at(uv1) - middle, e2 = at(uv2) - middle;\n"
    "    bool r1 = abs(e1) >= limit, r2 = abs(e2) >= limit;\n"
    "    if (!r1) uv1 -= along; if (!r2) uv2 += along;\n"
    "    for (int i = 2; i < STEPS && !(r1 && r2); i++) {\n"
    "        if (!r1) e1 = at(uv1) - middle;\n"
    "        if (!r2) e2 = at(uv2) - middle;\n"
    "        r1 = abs(e1) >= limit; r2 = abs(e2) >= limit;\n"
    "        if (!r1) uv1 -= along * pace[i];\n"
    "        if (!r2) uv2 += along * pace[i];\n"
    "    }\n"
    "    float d1 = horz ? uv.x - uv1.x : uv.y - uv1.y, d2 = horz ? uv2.x - uv.x : uv2.y - uv.y;\n"
    "    bool good = ((d1 < d2 ? e1 : e2) < 0.0) != (lC < middle);\n"
    "    float shift = good ? 0.5 - min(d1, d2) / (d1 + d2) : 0.0;\n"
    "    float mean = (2.0 * (lN + lS + lW + lE) + lSW + lNW + lSE + lNE) / 12.0;\n"
    "    float s = saturate(abs(mean - lC) / range); s = (3.0 - 2.0 * s) * s * s;\n"
    "    shift = max(shift, s * s * 0.75);\n"
    "    uv += horz ? float2(0.0, shift * across) : float2(shift * across, 0.0);\n"
    "    dst[p] = float4(src.SampleLevel(lin, uv, 0.0).rgb, c.a);\n"
    "}\n";

#include "../../third_party/smaa/AreaTex.h"
#include "../../third_party/smaa/SearchTex.h"
/* SMAA is written for pixel shaders. A compute shader has no derivatives and no discard: each read names
 * level 0, and a pixel without an edge returns none. */
static const char smaa_cs[] =
    "Texture2D colorTex : register(t0); Texture2D edgesTex : register(t1); Texture2D areaTex : register(t2);\n"
    "Texture2D searchTex : register(t3); Texture2D blendTex : register(t4);\n"
    "RWTexture2D<unorm float4> dst : register(u0); RWTexture2D<unorm float2> edgesOut : register(u1); RWTexture2D<unorm float4> blendOut : register(u2);\n"
    "SamplerState LinearSampler : register(s0); SamplerState PointSampler : register(s1);\n"
    "cbuffer Size : register(b0) { uint2 size; };\n"
    "#define SMAA_RT_METRICS float4(1.0 / float2(size), float2(size))\n"
    "#define SMAA_PRESET_HIGH 1\n"
    "#define SMAA_CUSTOM_SL 1\n"
    "#define SMAATexture2D(tex) Texture2D tex\n"
    "#define SMAATexturePass2D(tex) tex\n"
    "#define SMAASampleLevelZero(tex, coord) tex.SampleLevel(LinearSampler, coord, 0)\n"
    "#define SMAASampleLevelZeroPoint(tex, coord) tex.SampleLevel(PointSampler, coord, 0)\n"
    "#define SMAASampleLevelZeroOffset(tex, coord, offset) tex.SampleLevel(LinearSampler, coord, 0, offset)\n"
    "#define SMAASample(tex, coord) tex.SampleLevel(LinearSampler, coord, 0)\n"
    "#define SMAASamplePoint(tex, coord) tex.SampleLevel(PointSampler, coord, 0)\n"
    "#define SMAASampleOffset(tex, coord, offset) tex.SampleLevel(LinearSampler, coord, 0, offset)\n"
    "#define SMAA_FLATTEN [flatten]\n"
    "#define SMAA_BRANCH [branch]\n"
    "#define discard return float2(0.0, 0.0)\n"
#include "../../third_party/smaa/smaa_hlsl.h"
    "float2 place(uint3 id) { return (float2(id.xy) + 0.5) * SMAA_RT_METRICS.xy; }\n"
    "[numthreads(8,8,1)] void smaa_edges(uint3 id : SV_DispatchThreadID) {\n"
    "    if (any(id.xy >= size)) return;\n"
    "    float2 uv = place(id); float4 o[3]; SMAAEdgeDetectionVS(uv, o);\n"
    "    edgesOut[id.xy] = SMAALumaEdgeDetectionPS(uv, o, colorTex);\n"
    "}\n"
    "[numthreads(8,8,1)] void smaa_weights(uint3 id : SV_DispatchThreadID) {\n"
    "    if (any(id.xy >= size)) return;\n"
    "    float2 uv = place(id), pixel; float4 o[3]; SMAABlendingWeightCalculationVS(uv, pixel, o);\n"
    "    blendOut[id.xy] = SMAABlendingWeightCalculationPS(uv, pixel, o, edgesTex, areaTex, searchTex, float4(0.0, 0.0, 0.0, 0.0));\n"
    "}\n"
    "[numthreads(8,8,1)] void smaa_blend(uint3 id : SV_DispatchThreadID) {\n"
    "    if (any(id.xy >= size)) return;\n"
    "    float2 uv = place(id); float4 o; SMAANeighborhoodBlendingVS(uv, o);\n"
    "    dst[id.xy] = float4(SMAANeighborhoodBlendingPS(uv, o, colorTex, blendTex).rgb, colorTex.Load(int3(id.xy, 0)).a);\n"
    "}\n";

typedef struct {
    ID3D12Resource* src;          /* the target that the views name */
    ID3D12Resource* res;          /* its smoothed copy */
    ID3D12Resource *edges, *weights;   /* smaa: what its first two passes write */
    D3D12_RESOURCE_STATES st;
    u32 w, h;                     /* in pixels of the host */
    u64 gen;                      /* gpu_generation of the target at the last pass */
    int taken, filter;
} PostAA;
static PostAA s_post_aa[POST_AA_CAPACITY];
static ID3D12RootSignature* s_post_aa_root;
static ID3D12PipelineState* s_post_aa_pso;
static int s_post_aa_broken;
static u64 s_post_aa_passes;
/* smaa: its passes and the two tables that they read, with the memory that fills them. */
static struct {
    ID3D12RootSignature* root;
    ID3D12PipelineState* pso[3];
    ID3D12Resource *table[2], *upload[2];
    int broken, filled;
} s_smaa;

/* -1: not read yet. The host can change it while the title runs. */
enum { POST_AA_FXAA = 1, POST_AA_SINGLE = 2, POST_AA_SMAA = 4 };
static volatile LONG s_post_aa_switch = -1;
static int post_aa_parse(const char* text)
{
    if (!text || !*text || !strcmp(text, "0")) return 0;
    if (!strcmp(text, "fxaa")) return POST_AA_FXAA;
    if (!strcmp(text, "none")) return POST_AA_SINGLE;
    if (!strcmp(text, "fxaa-only")) return POST_AA_FXAA | POST_AA_SINGLE;
    if (!strcmp(text, "smaa")) return POST_AA_SMAA;
    if (!strcmp(text, "smaa-only")) return POST_AA_SMAA | POST_AA_SINGLE;
    return -1;
}
int rsx_d3d12_set_post_aa(const char* text)
{
    const int choice = post_aa_parse(text);
    if (choice < 0) return -1;
    InterlockedExchange(&s_post_aa_switch, choice);
    return 0;
}
static int post_aa_choice(void)
{
    if (s_post_aa_switch < 0) {
        const char* text = rsx_env_once("RSX_POST_AA");
        const int choice = post_aa_parse(text);
        if (choice < 0) fprintf(stderr, "[POSTAA] RSX_POST_AA must be 0, none, fxaa, fxaa-only, smaa or smaa-only, got '%s'; it is off\n", text);
        InterlockedCompareExchange(&s_post_aa_switch, choice > 0 ? choice : 0, -1);
    }
    return (int)s_post_aa_switch;
}
static int post_aa_on(void) { return post_aa_choice() & (POST_AA_FXAA | POST_AA_SMAA); }   /* the filter, 0: none */
static int post_aa_single(void) { return (post_aa_choice() & POST_AA_SINGLE) != 0; }

static D3D12_CPU_DESCRIPTOR_HANDLE post_aa_view(unsigned entry, unsigned view)
{
    D3D12_CPU_DESCRIPTOR_HANDLE h;
    s_d3d.srv_heap->lpVtbl->GetCPUDescriptorHandleForHeapStart(s_d3d.srv_heap, &h);
    h.ptr += (SIZE_T)(SRV_HEAP_SIZE + DEPTH_ALIAS_DESCRIPTORS + entry * POST_AA_VIEWS + view) * s_d3d.srv_inc;
    return h;
}

/* One table of descriptors: t0 and u0 (fxaa), and for smaa t1 to t4, u1 and u2 after them. */
static HRESULT post_aa_root(int smaa, ID3D12RootSignature** root)
{
    D3D12_DESCRIPTOR_RANGE ranges[4]; memset(ranges, 0, sizeof ranges);
    ranges[0].RangeType = D3D12_DESCRIPTOR_RANGE_TYPE_SRV; ranges[0].NumDescriptors = 1;
    ranges[1].RangeType = D3D12_DESCRIPTOR_RANGE_TYPE_UAV; ranges[1].NumDescriptors = 1;
    ranges[1].OffsetInDescriptorsFromTableStart = 1;
    ranges[2].RangeType = D3D12_DESCRIPTOR_RANGE_TYPE_SRV; ranges[2].NumDescriptors = 4; ranges[2].BaseShaderRegister = 1;
    ranges[2].OffsetInDescriptorsFromTableStart = 2;
    ranges[3].RangeType = D3D12_DESCRIPTOR_RANGE_TYPE_UAV; ranges[3].NumDescriptors = 2; ranges[3].BaseShaderRegister = 1;
    ranges[3].OffsetInDescriptorsFromTableStart = 6;
    D3D12_ROOT_PARAMETER param[2]; memset(param, 0, sizeof param);
    param[0].ParameterType = D3D12_ROOT_PARAMETER_TYPE_DESCRIPTOR_TABLE;
    param[0].DescriptorTable.NumDescriptorRanges = smaa ? 4 : 2; param[0].DescriptorTable.pDescriptorRanges = ranges;
    param[1].ParameterType = D3D12_ROOT_PARAMETER_TYPE_32BIT_CONSTANTS;
    param[1].Constants.Num32BitValues = 2;
    D3D12_STATIC_SAMPLER_DESC sampler[2]; memset(sampler, 0, sizeof sampler);
    sampler[0].Filter = D3D12_FILTER_MIN_MAG_LINEAR_MIP_POINT;
    sampler[0].AddressU = sampler[0].AddressV = sampler[0].AddressW = D3D12_TEXTURE_ADDRESS_MODE_CLAMP;
    sampler[0].ComparisonFunc = D3D12_COMPARISON_FUNC_NEVER;
    sampler[0].MaxLOD = D3D12_FLOAT32_MAX;
    sampler[1] = sampler[0];
    sampler[1].Filter = D3D12_FILTER_MIN_MAG_MIP_POINT; sampler[1].ShaderRegister = 1;
    D3D12_ROOT_SIGNATURE_DESC rd; memset(&rd, 0, sizeof rd);
    rd.NumParameters = 2; rd.pParameters = param; rd.NumStaticSamplers = smaa ? 2 : 1; rd.pStaticSamplers = sampler;
    ID3DBlob *sig = NULL, *err = NULL;
    HRESULT hr = D3D12SerializeRootSignature(&rd, D3D_ROOT_SIGNATURE_VERSION_1, &sig, &err);
    if (err) err->lpVtbl->Release(err);
    if (FAILED(hr)) return hr;
    hr = s_d3d.device->lpVtbl->CreateRootSignature(s_d3d.device, 0, sig->lpVtbl->GetBufferPointer(sig),
        sig->lpVtbl->GetBufferSize(sig), &IID_ID3D12RootSignature, (void**)root);
    sig->lpVtbl->Release(sig);
    return hr;
}
static HRESULT post_aa_program(const char* text, size_t size, const char* entry, ID3D12RootSignature* root, ID3D12PipelineState** pso)
{
    ID3DBlob *cs = NULL, *err = NULL;
    HRESULT hr = D3DCompile(text, size, "post_aa", NULL, NULL, entry, "cs_5_0", 0, 0, &cs, &err);
    if (err) {
        if (FAILED(hr)) fprintf(stderr, "[POSTAA] %s\n", (const char*)err->lpVtbl->GetBufferPointer(err));
        err->lpVtbl->Release(err);
    }
    if (FAILED(hr)) return hr;
    D3D12_COMPUTE_PIPELINE_STATE_DESC pd; memset(&pd, 0, sizeof pd);
    pd.pRootSignature = root;
    pd.CS.pShaderBytecode = cs->lpVtbl->GetBufferPointer(cs);
    pd.CS.BytecodeLength = cs->lpVtbl->GetBufferSize(cs);
    hr = s_d3d.device->lpVtbl->CreateComputePipelineState(s_d3d.device, &pd, &IID_ID3D12PipelineState, (void**)pso);
    cs->lpVtbl->Release(cs);
    return hr;
}
static int post_aa_pipeline(void)
{
    if (s_post_aa_pso) return 1;
    if (s_post_aa_broken) return 0;
    s_post_aa_broken = 1;
    HRESULT hr = post_aa_root(0, &s_post_aa_root);
    if (SUCCEEDED(hr)) hr = post_aa_program(post_aa_cs, sizeof(post_aa_cs) - 1, "main", s_post_aa_root, &s_post_aa_pso);
    if (FAILED(hr)) {
        fprintf(stderr, "[POSTAA] no pipeline (0x%08lX); edges stay as they are\n", (unsigned long)hr);
        s_post_aa_pso = NULL;
        return 0;
    }
    s_post_aa_broken = 0;
    return 1;
}
static HRESULT post_aa_texture(u32 w, u32 h, DXGI_FORMAT format, D3D12_RESOURCE_STATES state, ID3D12Resource** out)
{
    D3D12_HEAP_PROPERTIES hp = {0}; hp.Type = D3D12_HEAP_TYPE_DEFAULT;
    D3D12_RESOURCE_DESC td = {0};
    td.Dimension = D3D12_RESOURCE_DIMENSION_TEXTURE2D; td.Width = w; td.Height = h;
    td.DepthOrArraySize = 1; td.MipLevels = 1; td.Format = format; td.SampleDesc.Count = 1;
    if (state != D3D12_RESOURCE_STATE_COPY_DEST) td.Flags = D3D12_RESOURCE_FLAG_ALLOW_UNORDERED_ACCESS;
    return s_d3d.device->lpVtbl->CreateCommittedResource(s_d3d.device, &hp, D3D12_HEAP_FLAG_NONE, &td,
        state, NULL, &IID_ID3D12Resource, (void**)out);
}
/* The tables of smaa: the share of a pixel for each shape of an edge, and the end of a search. */
static const struct { u32 w, h, pitch; DXGI_FORMAT format; const unsigned char* bytes; } k_smaa_table[2] = {
    {AREATEX_WIDTH, AREATEX_HEIGHT, AREATEX_PITCH, DXGI_FORMAT_R8G8_UNORM, areaTexBytes},
    {SEARCHTEX_WIDTH, SEARCHTEX_HEIGHT, SEARCHTEX_PITCH, DXGI_FORMAT_R8_UNORM, searchTexBytes}};
static u32 smaa_table_row(int i)
{
    return (k_smaa_table[i].pitch + D3D12_TEXTURE_DATA_PITCH_ALIGNMENT - 1u) & ~(D3D12_TEXTURE_DATA_PITCH_ALIGNMENT - 1u);
}
static HRESULT smaa_table_make(int i)
{
    HRESULT hr = post_aa_texture(k_smaa_table[i].w, k_smaa_table[i].h, k_smaa_table[i].format, D3D12_RESOURCE_STATE_COPY_DEST, &s_smaa.table[i]);
    if (FAILED(hr)) return hr;
    D3D12_HEAP_PROPERTIES hp = {0}; hp.Type = D3D12_HEAP_TYPE_UPLOAD;
    D3D12_RESOURCE_DESC bd = {0};
    bd.Dimension = D3D12_RESOURCE_DIMENSION_BUFFER; bd.Width = (UINT64)smaa_table_row(i) * k_smaa_table[i].h; bd.Height = 1;
    bd.DepthOrArraySize = 1; bd.MipLevels = 1; bd.SampleDesc.Count = 1; bd.Layout = D3D12_TEXTURE_LAYOUT_ROW_MAJOR;
    hr = s_d3d.device->lpVtbl->CreateCommittedResource(s_d3d.device, &hp, D3D12_HEAP_FLAG_NONE, &bd,
        D3D12_RESOURCE_STATE_GENERIC_READ, NULL, &IID_ID3D12Resource, (void**)&s_smaa.upload[i]);
    unsigned char* p = NULL;
    if (SUCCEEDED(hr)) hr = s_smaa.upload[i]->lpVtbl->Map(s_smaa.upload[i], 0, NULL, (void**)&p);
    if (FAILED(hr)) return hr;
    for (u32 y = 0; y < k_smaa_table[i].h; y++)
        memcpy(p + (size_t)y * smaa_table_row(i), k_smaa_table[i].bytes + (size_t)y * k_smaa_table[i].pitch, k_smaa_table[i].pitch);
    s_smaa.upload[i]->lpVtbl->Unmap(s_smaa.upload[i], 0, NULL);
    return S_OK;
}
static void smaa_release(void)
{
    if (s_smaa.root) s_smaa.root->lpVtbl->Release(s_smaa.root);
    for (int i = 0; i < 3; i++) if (s_smaa.pso[i]) s_smaa.pso[i]->lpVtbl->Release(s_smaa.pso[i]);
    for (int i = 0; i < 2; i++) {
        if (s_smaa.table[i]) s_smaa.table[i]->lpVtbl->Release(s_smaa.table[i]);
        if (s_smaa.upload[i]) s_smaa.upload[i]->lpVtbl->Release(s_smaa.upload[i]);
    }
    memset(&s_smaa, 0, sizeof s_smaa);
}
static int smaa_pipeline(void)
{
    static const char* const entry[3] = {"smaa_edges", "smaa_weights", "smaa_blend"};
    if (s_smaa.root) return 1;
    if (s_smaa.broken) return 0;
    HRESULT hr = post_aa_root(1, &s_smaa.root);
    for (int i = 0; i < 3 && SUCCEEDED(hr); i++) hr = post_aa_program(smaa_cs, sizeof(smaa_cs) - 1, entry[i], s_smaa.root, &s_smaa.pso[i]);
    for (int i = 0; i < 2 && SUCCEEDED(hr); i++) hr = smaa_table_make(i);
    if (SUCCEEDED(hr)) return 1;
    fprintf(stderr, "[POSTAA] no smaa (0x%08lX); edges stay as they are\n", (unsigned long)hr);
    smaa_release();
    s_smaa.broken = 1;
    return 0;
}

/* Pre-pass: 1 when a unit of the draw that reads target rt shows the finished
 * picture: from a target of the size of the display, also on its side, to the
 * display buffer. */
static int post_aa_reads(const D3D12DrawRecord* dr, int rt)
{
    if (!srv_draw_smooths(dr)) return 0;
    const OffRT* r = &s_d3d.off_rt[rt];
    return r->dxgi == (u32)DXGI_FORMAT_R8G8B8A8_UNORM &&
        ((r->w == s_d3d.width && r->h == s_d3d.height) || (r->w == s_d3d.height && r->h == s_d3d.width));
}

static void post_aa_drop(PostAA* e)
{
    ID3D12Resource** const all[3] = {&e->res, &e->edges, &e->weights};
    for (int i = 0; i < 3; i++) if (*all[i]) { (*all[i])->lpVtbl->Release(*all[i]); *all[i] = NULL; }
}

/* Pre-pass: the smoothed copy of target rt, or NULL when there is none. The
 * GPU has passed every earlier use here: render_frame drains first, and with
 * batches in flight the wait below covers all of them. */
static ID3D12Resource* post_aa_res(int rt)
{
    OffRT* r = &s_d3d.off_rt[rt];
    const u32 w = off_rt_host_w(r), h = off_rt_host_h(r);
    unsigned i, unused = POST_AA_CAPACITY;
    for (i = 0; i < POST_AA_CAPACITY; i++) {
        if (s_post_aa[i].src == r->res) break;
        if (!s_post_aa[i].taken) unused = i;
    }
    if (i == POST_AA_CAPACITY) {
        i = unused;
        if (i == POST_AA_CAPACITY) return NULL;
    }
    PostAA* e = &s_post_aa[i];
    const int smaa = s_post_aa_batch == POST_AA_SMAA;
    if (!(smaa ? smaa_pipeline() : post_aa_pipeline())) return NULL;
    if (e->src != r->res || e->w != w || e->h != h) {
        if (e->res) { wait_for_gpu_required(); post_aa_drop(e); }
        e->src = NULL;
        const HRESULT hr = post_aa_texture(w, h, DXGI_FORMAT_R8G8B8A8_UNORM, D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE, &e->res);
        if (FAILED(hr)) {
            fprintf(stderr, "[POSTAA] no texture of %ux%u (0x%08lX)\n", w, h, (unsigned long)hr);
            e->res = NULL;
            return NULL;
        }
        s_srv_res_gen++;
        e->st = D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE; e->w = w; e->h = h; e->src = r->res; e->gen = ~0ull;
        s_d3d.device->lpVtbl->CreateShaderResourceView(s_d3d.device, r->res, NULL, post_aa_view(i, 0));
        s_d3d.device->lpVtbl->CreateUnorderedAccessView(s_d3d.device, e->res, NULL, NULL, post_aa_view(i, 1));
        fprintf(stderr, "[POSTAA] smoothed copy of 0x%08X, %ux%u\n", r->off, w, h);
    }
    if (smaa && !e->weights) {   /* the steps of smaa; the first use of an entry for it, or of its size */
        HRESULT hr = post_aa_texture(w, h, DXGI_FORMAT_R8G8_UNORM, D3D12_RESOURCE_STATE_UNORDERED_ACCESS, &e->edges);
        if (SUCCEEDED(hr)) hr = post_aa_texture(w, h, DXGI_FORMAT_R8G8B8A8_UNORM, D3D12_RESOURCE_STATE_UNORDERED_ACCESS, &e->weights);
        if (FAILED(hr)) {
            fprintf(stderr, "[POSTAA] no smaa textures of %ux%u (0x%08lX)\n", w, h, (unsigned long)hr);
            if (e->edges) e->edges->lpVtbl->Release(e->edges);
            e->edges = e->weights = NULL;
            return NULL;
        }
        ID3D12Resource* const reads[4] = {e->edges, s_smaa.table[0], s_smaa.table[1], e->weights};
        for (unsigned v = 0; v < 4; v++) s_d3d.device->lpVtbl->CreateShaderResourceView(s_d3d.device, reads[v], NULL, post_aa_view(i, 2 + v));
        s_d3d.device->lpVtbl->CreateUnorderedAccessView(s_d3d.device, e->edges, NULL, NULL, post_aa_view(i, 6));
        s_d3d.device->lpVtbl->CreateUnorderedAccessView(s_d3d.device, e->weights, NULL, NULL, post_aa_view(i, 7));
    }
    if (e->filter != s_post_aa_batch) { e->filter = s_post_aa_batch; e->gen = ~0ull; }   /* a copy of the other filter */
    e->taken = 1;
    return e->res;
}
/* off_rt_drop releases a target: the views of its copy name it. */
static void post_aa_forget(const ID3D12Resource* target)
{
    for (unsigned i = 0; i < POST_AA_CAPACITY; i++)
        if (s_post_aa[i].src == target) s_post_aa[i].src = NULL;
}
static void post_aa_batch_begin(void)
{
    s_post_aa_batch = post_aa_on();
    for (unsigned i = 0; i < POST_AA_CAPACITY; i++) s_post_aa[i].taken = 0;
}

static void post_aa_barrier(ID3D12Resource* r, D3D12_RESOURCE_STATES from, D3D12_RESOURCE_STATES to)
{
    D3D12_RESOURCE_BARRIER b; memset(&b, 0, sizeof b);
    b.Type = D3D12_RESOURCE_BARRIER_TYPE_TRANSITION; b.Transition.pResource = r;
    b.Transition.Subresource = D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES;
    b.Transition.StateBefore = from; b.Transition.StateAfter = to;
    s_d3d.cmd_list->lpVtbl->ResourceBarrier(s_d3d.cmd_list, 1, &b);
}

/* The first smaa pass of a run fills the tables. */
static void smaa_fill(void)
{
    if (s_smaa.filled) return;
    for (int i = 0; i < 2; i++) {
        D3D12_TEXTURE_COPY_LOCATION to = {0}, from = {0};
        to.pResource = s_smaa.table[i]; to.Type = D3D12_TEXTURE_COPY_TYPE_SUBRESOURCE_INDEX;
        from.pResource = s_smaa.upload[i]; from.Type = D3D12_TEXTURE_COPY_TYPE_PLACED_FOOTPRINT;
        from.PlacedFootprint.Footprint.Format = k_smaa_table[i].format;
        from.PlacedFootprint.Footprint.Width = k_smaa_table[i].w; from.PlacedFootprint.Footprint.Height = k_smaa_table[i].h;
        from.PlacedFootprint.Footprint.Depth = 1; from.PlacedFootprint.Footprint.RowPitch = smaa_table_row(i);
        s_d3d.cmd_list->lpVtbl->CopyTextureRegion(s_d3d.cmd_list, &to, 0, 0, 0, &from, NULL);
        post_aa_barrier(s_smaa.table[i], D3D12_RESOURCE_STATE_COPY_DEST, D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE);
    }
    s_smaa.filled = 1;
}
static void post_aa_pass(const PostAA* e, ID3D12PipelineState* pso)
{
    s_d3d.cmd_list->lpVtbl->SetPipelineState(s_d3d.cmd_list, pso);
    s_d3d.cmd_list->lpVtbl->Dispatch(s_d3d.cmd_list, (e->w + 7u) / 8u, (e->h + 7u) / 8u, 1);
}

/* Draw time: bring the copies that the units of the draw read up to date.
 * `graphics` is the pipeline of the draw: compute and graphics share the slot. */
static void post_aa_take(const D3D12DrawRecord* dr, u32 units, ID3D12PipelineState* graphics)
{
    int passes = 0;
    for (unsigned u = 0; u < 16; u++) {
        if (!(units & (1u << u))) continue;
        const int rt = dr->tex_rt[u];
        OffRT* r = &s_d3d.off_rt[rt];
        unsigned i = 0;
        while (i < POST_AA_CAPACITY && s_post_aa[i].src != r->res) i++;
        if (i == POST_AA_CAPACITY) continue;
        PostAA* e = &s_post_aa[i];
        if (e->gen == r->gpu_generation) continue;
        e->gen = r->gpu_generation;
        off_rt_transition(rt, D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE);
        post_aa_barrier(e->res, e->st, D3D12_RESOURCE_STATE_UNORDERED_ACCESS);
        D3D12_GPU_DESCRIPTOR_HANDLE g;
        s_d3d.srv_heap->lpVtbl->GetGPUDescriptorHandleForHeapStart(s_d3d.srv_heap, &g);
        g.ptr += (UINT64)(SRV_HEAP_SIZE + DEPTH_ALIAS_DESCRIPTORS + i * POST_AA_VIEWS) * s_d3d.srv_inc;
        const UINT size[2] = {e->w, e->h};
        const int smaa = e->filter == POST_AA_SMAA;
        if (smaa) smaa_fill();
        s_d3d.cmd_list->lpVtbl->SetComputeRootSignature(s_d3d.cmd_list, smaa ? s_smaa.root : s_post_aa_root);
        s_d3d.cmd_list->lpVtbl->SetComputeRootDescriptorTable(s_d3d.cmd_list, 0, g);
        s_d3d.cmd_list->lpVtbl->SetComputeRoot32BitConstants(s_d3d.cmd_list, 1, 2, size, 0);
        if (smaa) {
            ID3D12Resource* const step[2] = {e->edges, e->weights};
            for (int k = 0; k < 2; k++) {
                post_aa_pass(e, s_smaa.pso[k]);
                post_aa_barrier(step[k], D3D12_RESOURCE_STATE_UNORDERED_ACCESS, D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE);
            }
            post_aa_pass(e, s_smaa.pso[2]);
            for (int k = 0; k < 2; k++) post_aa_barrier(step[k], D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE, D3D12_RESOURCE_STATE_UNORDERED_ACCESS);
        } else post_aa_pass(e, s_post_aa_pso);
        post_aa_barrier(e->res, D3D12_RESOURCE_STATE_UNORDERED_ACCESS, D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE);
        e->st = D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE;
        off_rt_transition(rt, D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE);
        passes++;
        s_post_aa_passes++;
    }
    if (passes) s_d3d.cmd_list->lpVtbl->SetPipelineState(s_d3d.cmd_list, graphics);
}

static void post_aa_shutdown(void)
{
    for (unsigned i = 0; i < POST_AA_CAPACITY; i++) post_aa_drop(&s_post_aa[i]);
    memset(s_post_aa, 0, sizeof s_post_aa);
    if (s_post_aa_pso) s_post_aa_pso->lpVtbl->Release(s_post_aa_pso);
    if (s_post_aa_root) s_post_aa_root->lpVtbl->Release(s_post_aa_root);
    s_post_aa_pso = NULL; s_post_aa_root = NULL; s_post_aa_broken = 0;
    smaa_release();
}
