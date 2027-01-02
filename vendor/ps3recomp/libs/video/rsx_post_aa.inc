/* RSX_POST_AA=fxaa: smooth the edges of the picture on its way to the display.
 * Included by rsx_d3d12_backend.c after the offscreen targets.
 *
 * The title has a smoothing of its own: it draws the scene with two samples a
 * pixel. RSX_POST_AA=none leaves it out (rsx_res_scale_single), and fxaa-only
 * has this pass in its place. 0 is the title as it is.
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
 * The shader is adapted from sp00nznet/ps3recomp#938 (rsx_vk_post_aa.comp, MIT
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

typedef struct {
    ID3D12Resource* src;          /* the target that the views name */
    ID3D12Resource* res;          /* its smoothed copy */
    D3D12_RESOURCE_STATES st;
    u32 w, h;                     /* in pixels of the host */
    u64 gen;                      /* gpu_generation of the target at the last pass */
    int taken;
} PostAA;
static PostAA s_post_aa[POST_AA_CAPACITY];
static ID3D12RootSignature* s_post_aa_root;
static ID3D12PipelineState* s_post_aa_pso;
static int s_post_aa_broken;
static u64 s_post_aa_passes;

/* -1: not read yet. The host can change it while the title runs. */
enum { POST_AA_FXAA = 1, POST_AA_SINGLE = 2 };
static volatile LONG s_post_aa_switch = -1;
static int post_aa_parse(const char* text)
{
    if (!text || !*text || !strcmp(text, "0")) return 0;
    if (!strcmp(text, "fxaa")) return POST_AA_FXAA;
    if (!strcmp(text, "none")) return POST_AA_SINGLE;
    if (!strcmp(text, "fxaa-only")) return POST_AA_FXAA | POST_AA_SINGLE;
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
        if (choice < 0) fprintf(stderr, "[POSTAA] RSX_POST_AA must be 0, none, fxaa or fxaa-only, got '%s'; it is off\n", text);
        InterlockedCompareExchange(&s_post_aa_switch, choice > 0 ? choice : 0, -1);
    }
    return (int)s_post_aa_switch;
}
static int post_aa_on(void) { return (post_aa_choice() & POST_AA_FXAA) != 0; }
static int post_aa_single(void) { return (post_aa_choice() & POST_AA_SINGLE) != 0; }

static D3D12_CPU_DESCRIPTOR_HANDLE post_aa_view(unsigned entry, unsigned view)
{
    D3D12_CPU_DESCRIPTOR_HANDLE h;
    s_d3d.srv_heap->lpVtbl->GetCPUDescriptorHandleForHeapStart(s_d3d.srv_heap, &h);
    h.ptr += (SIZE_T)(SRV_HEAP_SIZE + DEPTH_ALIAS_DESCRIPTORS + entry * 2u + view) * s_d3d.srv_inc;
    return h;
}

static int post_aa_pipeline(void)
{
    if (s_post_aa_pso) return 1;
    if (s_post_aa_broken) return 0;
    s_post_aa_broken = 1;
    D3D12_DESCRIPTOR_RANGE ranges[2]; memset(ranges, 0, sizeof ranges);
    ranges[0].RangeType = D3D12_DESCRIPTOR_RANGE_TYPE_SRV; ranges[0].NumDescriptors = 1;
    ranges[1].RangeType = D3D12_DESCRIPTOR_RANGE_TYPE_UAV; ranges[1].NumDescriptors = 1;
    ranges[1].OffsetInDescriptorsFromTableStart = 1;
    D3D12_ROOT_PARAMETER param[2]; memset(param, 0, sizeof param);
    param[0].ParameterType = D3D12_ROOT_PARAMETER_TYPE_DESCRIPTOR_TABLE;
    param[0].DescriptorTable.NumDescriptorRanges = 2; param[0].DescriptorTable.pDescriptorRanges = ranges;
    param[1].ParameterType = D3D12_ROOT_PARAMETER_TYPE_32BIT_CONSTANTS;
    param[1].Constants.Num32BitValues = 2;
    D3D12_STATIC_SAMPLER_DESC sampler; memset(&sampler, 0, sizeof sampler);
    sampler.Filter = D3D12_FILTER_MIN_MAG_LINEAR_MIP_POINT;
    sampler.AddressU = sampler.AddressV = sampler.AddressW = D3D12_TEXTURE_ADDRESS_MODE_CLAMP;
    sampler.ComparisonFunc = D3D12_COMPARISON_FUNC_NEVER;
    sampler.MaxLOD = D3D12_FLOAT32_MAX;
    D3D12_ROOT_SIGNATURE_DESC rd; memset(&rd, 0, sizeof rd);
    rd.NumParameters = 2; rd.pParameters = param; rd.NumStaticSamplers = 1; rd.pStaticSamplers = &sampler;
    ID3DBlob *sig = NULL, *err = NULL, *cs = NULL;
    HRESULT hr = D3D12SerializeRootSignature(&rd, D3D_ROOT_SIGNATURE_VERSION_1, &sig, &err);
    if (err) { err->lpVtbl->Release(err); err = NULL; }
    if (SUCCEEDED(hr)) {
        hr = s_d3d.device->lpVtbl->CreateRootSignature(s_d3d.device, 0, sig->lpVtbl->GetBufferPointer(sig),
            sig->lpVtbl->GetBufferSize(sig), &IID_ID3D12RootSignature, (void**)&s_post_aa_root);
        sig->lpVtbl->Release(sig);
    }
    if (SUCCEEDED(hr))
        hr = D3DCompile(post_aa_cs, sizeof(post_aa_cs) - 1, "post_aa", NULL, NULL, "main", "cs_5_0", 0, 0, &cs, &err);
    if (err) {
        if (FAILED(hr)) fprintf(stderr, "[POSTAA] %s\n", (const char*)err->lpVtbl->GetBufferPointer(err));
        err->lpVtbl->Release(err);
    }
    if (SUCCEEDED(hr)) {
        D3D12_COMPUTE_PIPELINE_STATE_DESC pd; memset(&pd, 0, sizeof pd);
        pd.pRootSignature = s_post_aa_root;
        pd.CS.pShaderBytecode = cs->lpVtbl->GetBufferPointer(cs);
        pd.CS.BytecodeLength = cs->lpVtbl->GetBufferSize(cs);
        hr = s_d3d.device->lpVtbl->CreateComputePipelineState(s_d3d.device, &pd, &IID_ID3D12PipelineState, (void**)&s_post_aa_pso);
        cs->lpVtbl->Release(cs);
    }
    if (FAILED(hr)) {
        fprintf(stderr, "[POSTAA] no pipeline (0x%08lX); edges stay as they are\n", (unsigned long)hr);
        s_post_aa_pso = NULL;
        return 0;
    }
    s_post_aa_broken = 0;
    return 1;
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
        if (i == POST_AA_CAPACITY || !post_aa_pipeline()) return NULL;
    }
    PostAA* e = &s_post_aa[i];
    if (e->src != r->res || e->w != w || e->h != h) {
        if (e->res) { wait_for_gpu_required(); e->res->lpVtbl->Release(e->res); e->res = NULL; }
        e->src = NULL;
        D3D12_HEAP_PROPERTIES hp = {0}; hp.Type = D3D12_HEAP_TYPE_DEFAULT;
        D3D12_RESOURCE_DESC td = {0};
        td.Dimension = D3D12_RESOURCE_DIMENSION_TEXTURE2D; td.Width = w; td.Height = h;
        td.DepthOrArraySize = 1; td.MipLevels = 1; td.Format = DXGI_FORMAT_R8G8B8A8_UNORM; td.SampleDesc.Count = 1;
        td.Flags = D3D12_RESOURCE_FLAG_ALLOW_UNORDERED_ACCESS;
        const HRESULT hr = s_d3d.device->lpVtbl->CreateCommittedResource(s_d3d.device, &hp, D3D12_HEAP_FLAG_NONE, &td,
            D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE, NULL, &IID_ID3D12Resource, (void**)&e->res);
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
        g.ptr += (UINT64)(SRV_HEAP_SIZE + DEPTH_ALIAS_DESCRIPTORS + i * 2u) * s_d3d.srv_inc;
        const UINT size[2] = {e->w, e->h};
        s_d3d.cmd_list->lpVtbl->SetComputeRootSignature(s_d3d.cmd_list, s_post_aa_root);
        s_d3d.cmd_list->lpVtbl->SetPipelineState(s_d3d.cmd_list, s_post_aa_pso);
        s_d3d.cmd_list->lpVtbl->SetComputeRootDescriptorTable(s_d3d.cmd_list, 0, g);
        s_d3d.cmd_list->lpVtbl->SetComputeRoot32BitConstants(s_d3d.cmd_list, 1, 2, size, 0);
        s_d3d.cmd_list->lpVtbl->Dispatch(s_d3d.cmd_list, (e->w + 7u) / 8u, (e->h + 7u) / 8u, 1);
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
    for (unsigned i = 0; i < POST_AA_CAPACITY; i++)
        if (s_post_aa[i].res) s_post_aa[i].res->lpVtbl->Release(s_post_aa[i].res);
    memset(s_post_aa, 0, sizeof s_post_aa);
    if (s_post_aa_pso) s_post_aa_pso->lpVtbl->Release(s_post_aa_pso);
    if (s_post_aa_root) s_post_aa_root->lpVtbl->Release(s_post_aa_root);
    s_post_aa_pso = NULL; s_post_aa_root = NULL; s_post_aa_broken = 0;
}
