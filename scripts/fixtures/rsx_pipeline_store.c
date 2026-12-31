/* RSX_PIPELINE_PRELOAD on a D3D12 device (WARP, or the graphics card with
 * --hardware). Authored shaders and states only. Each run of this program is
 * one session of the store: rsx_pipeline_store <folder> <mode> [--hardware]. */
#define COBJMACROS
#include <windows.h>
#include <stdint.h>
#include <stddef.h>
#include <d3d12.h>
#include <dxgi1_6.h>
#include <d3dcompiler.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef uint32_t u32; typedef uint64_t u64;
static struct { ID3D12Device* device; } s_d3d;
static double perf_now(void) { LARGE_INTEGER t, f; QueryPerformanceCounter(&t); QueryPerformanceFrequency(&f); return (double)t.QuadPart / (double)f.QuadPart; }
#include "rsx_shader_disk_cache.h"
#include "rsx_shader_disk_backend.h"
static void* store_malloc(size_t n);
static BOOL store_read(HANDLE file, void* bytes, DWORD n, DWORD* got, OVERLAPPED* overlapped);
#define malloc store_malloc
#define ReadFile store_read
#include "rsx_d3d12_pipeline_store.inc"
#undef malloc
#undef ReadFile
/* The modes no-memory and no-read: the list of the store gets no memory, or its bytes do not arrive.
   A recipe that a draw asks for later comes through: the read is over when the session number is set. */
static int s_fail_malloc, s_fail_read;
static void* store_malloc(size_t n) { return s_fail_malloc && !s_pipelines.session ? NULL : malloc(n); }
static BOOL store_read(HANDLE file, void* bytes, DWORD n, DWORD* got, OVERLAPPED* overlapped)
{
    if (s_fail_read && !s_pipelines.session) { memset(bytes, 0xFF, n); *got = 0; return FALSE; }   /* no byte of the list, and no zero buffer */
    return ReadFile(file, bytes, n, got, overlapped);
}

#define CHECK(x) do { checks++; if (!(x)) { fprintf(stderr, "FAIL line=%d %s\n", __LINE__, #x); exit(1); } } while (0)
#define PIPELINES 12
#define SIDE 4u
static unsigned checks;
static ID3D12RootSignature* root; static ID3DBlob* root_bytes;
static ID3DBlob *vs[2], *ps[3];
static char vs_text[2][256], ps_text[3][256];
static unsigned created_for_draws;

static ID3DBlob* shader(const char* text, const char* target)
{
    rsx_shader_key key = { text, strlen(text), "authored", "main", target, 0, 0 };
    ID3DBlob *blob = NULL, *error = NULL;
    if (shader_disk_load(&key, &blob)) return blob;
    CHECK(SUCCEEDED(D3DCompile(text, strlen(text), "authored", NULL, NULL, "main", target, 0, 0, &blob, &error)) && blob);
    if (error) ID3D10Blob_Release(error);
    shader_disk_store(&key, blob);
    return blob;
}
/* Pipeline i: its own colour, blending, mask, bias and depth state. */
static void describe(unsigned i, D3D12_GRAPHICS_PIPELINE_STATE_DESC* d, D3D12_INPUT_ELEMENT_DESC il[16])
{
    memset(d, 0, sizeof *d); memset(il, 0, 16 * sizeof *il);
    const unsigned elements = 1u + (i & 1u);
    for (unsigned e = 0; e < elements; e++) {
        il[e].SemanticName = "ATTR"; il[e].SemanticIndex = e * 3u; il[e].Format = DXGI_FORMAT_R32G32B32A32_FLOAT;
        il[e].AlignedByteOffset = e * 16u; il[e].InputSlotClass = D3D12_INPUT_CLASSIFICATION_PER_VERTEX_DATA;
    }
    d->pRootSignature = root; d->InputLayout.pInputElementDescs = il; d->InputLayout.NumElements = elements;
    d->VS.pShaderBytecode = ID3D10Blob_GetBufferPointer(vs[i & 1u]); d->VS.BytecodeLength = ID3D10Blob_GetBufferSize(vs[i & 1u]);
    d->PS.pShaderBytecode = ID3D10Blob_GetBufferPointer(ps[i % 3u]); d->PS.BytecodeLength = ID3D10Blob_GetBufferSize(ps[i % 3u]);
    d->RasterizerState.FillMode = D3D12_FILL_MODE_SOLID; d->RasterizerState.CullMode = i & 2u ? D3D12_CULL_MODE_NONE : D3D12_CULL_MODE_BACK;
    d->RasterizerState.FrontCounterClockwise = (i & 4u) != 0; d->RasterizerState.DepthBias = (INT)i; d->RasterizerState.SlopeScaledDepthBias = 0.5f * (float)i;
    D3D12_RENDER_TARGET_BLEND_DESC* b = &d->BlendState.RenderTarget[0];
    b->BlendEnable = i >= 6u; b->SrcBlend = D3D12_BLEND_ONE; b->DestBlend = i >= 6u ? D3D12_BLEND_ONE : D3D12_BLEND_ZERO; b->BlendOp = D3D12_BLEND_OP_ADD;
    b->SrcBlendAlpha = D3D12_BLEND_ONE; b->DestBlendAlpha = D3D12_BLEND_ZERO; b->BlendOpAlpha = D3D12_BLEND_OP_ADD;
    b->RenderTargetWriteMask = (UINT8)(i % 5u == 4u ? 7u : 15u);
    d->SampleMask = UINT_MAX; d->PrimitiveTopologyType = D3D12_PRIMITIVE_TOPOLOGY_TYPE_TRIANGLE;
    d->NumRenderTargets = 1; d->RTVFormats[0] = DXGI_FORMAT_R8G8B8A8_UNORM; d->SampleDesc.Count = 1;
}
/* The site of the backend: from the store, or created and kept. */
static ID3D12PipelineState* pipeline(unsigned i)
{
    D3D12_GRAPHICS_PIPELINE_STATE_DESC d; D3D12_INPUT_ELEMENT_DESC il[16]; rsx_pipeline_recipe recipe; ID3D12PipelineState* pso = NULL;
    describe(i, &d, il);
    if (pipeline_store_recipe(&d, &recipe) && (pso = pipeline_store_take(&recipe)) != NULL) return pso;
    created_for_draws++;
    CHECK(SUCCEEDED(ID3D12Device_CreateGraphicsPipelineState(s_d3d.device, &d, &IID_ID3D12PipelineState, (void**)&pso)));
    if (pipeline_store_recipe(&d, &recipe)) pipeline_store_keep(&recipe, pso);
    return pso;
}
static ID3D12Resource* buffer(D3D12_HEAP_TYPE type, UINT64 bytes, D3D12_RESOURCE_STATES state)
{
    D3D12_HEAP_PROPERTIES hp = {0}; hp.Type = type; D3D12_RESOURCE_DESC rd = {0}; ID3D12Resource* r = NULL;
    rd.Dimension = D3D12_RESOURCE_DIMENSION_BUFFER; rd.Width = bytes; rd.Height = 1; rd.DepthOrArraySize = 1; rd.MipLevels = 1; rd.SampleDesc.Count = 1; rd.Layout = D3D12_TEXTURE_LAYOUT_ROW_MAJOR;
    CHECK(SUCCEEDED(ID3D12Device_CreateCommittedResource(s_d3d.device, &hp, D3D12_HEAP_FLAG_NONE, &rd, state, NULL, &IID_ID3D12Resource, (void**)&r)));
    return r;
}
/* Draws one triangle with a pipeline over a grey target: the texels. */
static void draw(ID3D12PipelineState* pso, u32 out[SIDE * SIDE])
{
    static ID3D12CommandQueue* queue; static ID3D12CommandAllocator* allocator; static ID3D12GraphicsCommandList* list; static ID3D12Fence* fence;
    static ID3D12Resource *target, *readback, *vertices; static ID3D12DescriptorHeap* heap; static UINT64 value;
    if (!queue) {
        D3D12_COMMAND_QUEUE_DESC q = {0}; CHECK(SUCCEEDED(ID3D12Device_CreateCommandQueue(s_d3d.device, &q, &IID_ID3D12CommandQueue, (void**)&queue)));
        CHECK(SUCCEEDED(ID3D12Device_CreateCommandAllocator(s_d3d.device, D3D12_COMMAND_LIST_TYPE_DIRECT, &IID_ID3D12CommandAllocator, (void**)&allocator)));
        CHECK(SUCCEEDED(ID3D12Device_CreateCommandList(s_d3d.device, 0, D3D12_COMMAND_LIST_TYPE_DIRECT, allocator, NULL, &IID_ID3D12GraphicsCommandList, (void**)&list)));
        CHECK(SUCCEEDED(ID3D12GraphicsCommandList_Close(list)));
        CHECK(SUCCEEDED(ID3D12Device_CreateFence(s_d3d.device, 0, D3D12_FENCE_FLAG_NONE, &IID_ID3D12Fence, (void**)&fence)));
        D3D12_HEAP_PROPERTIES hp = {0}; hp.Type = D3D12_HEAP_TYPE_DEFAULT; D3D12_RESOURCE_DESC td = {0};
        td.Dimension = D3D12_RESOURCE_DIMENSION_TEXTURE2D; td.Width = SIDE; td.Height = SIDE; td.DepthOrArraySize = 1; td.MipLevels = 1; td.Format = DXGI_FORMAT_R8G8B8A8_UNORM; td.SampleDesc.Count = 1; td.Flags = D3D12_RESOURCE_FLAG_ALLOW_RENDER_TARGET;
        CHECK(SUCCEEDED(ID3D12Device_CreateCommittedResource(s_d3d.device, &hp, D3D12_HEAP_FLAG_NONE, &td, D3D12_RESOURCE_STATE_RENDER_TARGET, NULL, &IID_ID3D12Resource, (void**)&target)));
        readback = buffer(D3D12_HEAP_TYPE_READBACK, 256u * SIDE, D3D12_RESOURCE_STATE_COPY_DEST); vertices = buffer(D3D12_HEAP_TYPE_UPLOAD, 4096, D3D12_RESOURCE_STATE_GENERIC_READ);
        D3D12_DESCRIPTOR_HEAP_DESC hd = {0}; hd.NumDescriptors = 1; hd.Type = D3D12_DESCRIPTOR_HEAP_TYPE_RTV; CHECK(SUCCEEDED(ID3D12Device_CreateDescriptorHeap(s_d3d.device, &hd, &IID_ID3D12DescriptorHeap, (void**)&heap)));
        static const float corners[6][4] = { {-1,-1,0,1},{0.75f,0,0,0},{-1,1,0,1},{0.75f,0,0,0},{1,1,0,1},{0.75f,0,0,0} };   /* place, shift */
        void* at = NULL; CHECK(SUCCEEDED(ID3D12Resource_Map(vertices, 0, NULL, &at))); memcpy(at, corners, sizeof corners); ID3D12Resource_Unmap(vertices, 0, NULL);
    }
    D3D12_CPU_DESCRIPTOR_HANDLE rtv; ID3D12DescriptorHeap_GetCPUDescriptorHandleForHeapStart(heap, &rtv); ID3D12Device_CreateRenderTargetView(s_d3d.device, target, NULL, rtv);
    CHECK(SUCCEEDED(ID3D12CommandAllocator_Reset(allocator))); CHECK(SUCCEEDED(ID3D12GraphicsCommandList_Reset(list, allocator, pso)));
    static const float grey[4] = { 0.25f, 0.25f, 0.25f, 0.25f }; D3D12_VIEWPORT vp = { 0, 0, SIDE, SIDE, 0, 1 }; D3D12_RECT box = { 0, 0, SIDE, SIDE };
    D3D12_VERTEX_BUFFER_VIEW view = { ID3D12Resource_GetGPUVirtualAddress(vertices), 96, 32 };
    ID3D12GraphicsCommandList_ClearRenderTargetView(list, rtv, grey, 0, NULL); ID3D12GraphicsCommandList_OMSetRenderTargets(list, 1, &rtv, FALSE, NULL);
    ID3D12GraphicsCommandList_RSSetViewports(list, 1, &vp); ID3D12GraphicsCommandList_RSSetScissorRects(list, 1, &box);
    ID3D12GraphicsCommandList_SetGraphicsRootSignature(list, root); ID3D12GraphicsCommandList_IASetPrimitiveTopology(list, D3D_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
    ID3D12GraphicsCommandList_IASetVertexBuffers(list, 0, 1, &view); ID3D12GraphicsCommandList_DrawInstanced(list, 3, 1, 0, 0);
    D3D12_RESOURCE_BARRIER b = {0}; b.Transition.pResource = target; b.Transition.StateBefore = D3D12_RESOURCE_STATE_RENDER_TARGET; b.Transition.StateAfter = D3D12_RESOURCE_STATE_COPY_SOURCE;
    ID3D12GraphicsCommandList_ResourceBarrier(list, 1, &b);
    D3D12_TEXTURE_COPY_LOCATION from = {0}, to = {0}; from.pResource = target; from.Type = D3D12_TEXTURE_COPY_TYPE_SUBRESOURCE_INDEX; to.pResource = readback; to.Type = D3D12_TEXTURE_COPY_TYPE_PLACED_FOOTPRINT;
    to.PlacedFootprint.Footprint.Format = DXGI_FORMAT_R8G8B8A8_UNORM; to.PlacedFootprint.Footprint.Width = SIDE; to.PlacedFootprint.Footprint.Height = SIDE; to.PlacedFootprint.Footprint.Depth = 1; to.PlacedFootprint.Footprint.RowPitch = 256;
    ID3D12GraphicsCommandList_CopyTextureRegion(list, &to, 0, 0, 0, &from, NULL);
    b.Transition.StateBefore = D3D12_RESOURCE_STATE_COPY_SOURCE; b.Transition.StateAfter = D3D12_RESOURCE_STATE_RENDER_TARGET; ID3D12GraphicsCommandList_ResourceBarrier(list, 1, &b);
    CHECK(SUCCEEDED(ID3D12GraphicsCommandList_Close(list))); ID3D12CommandList* lists[1] = { (ID3D12CommandList*)list }; ID3D12CommandQueue_ExecuteCommandLists(queue, 1, lists);
    CHECK(SUCCEEDED(ID3D12CommandQueue_Signal(queue, fence, ++value))); while (ID3D12Fence_GetCompletedValue(fence) < value) Sleep(0);
    void* at = NULL; CHECK(SUCCEEDED(ID3D12Resource_Map(readback, 0, NULL, &at))); for (u32 y = 0; y < SIDE; y++) memcpy(out + y * SIDE, (char*)at + y * 256u, SIDE * 4u); ID3D12Resource_Unmap(readback, 0, NULL);
}

static u32 made(void)
{
    u32 n = 0; AcquireSRWLockShared(&s_pipelines.lock);
    for (u32 i = 0; i < s_pipelines.count; i++) n += s_pipelines.entries[i].pso != NULL;
    ReleaseSRWLockShared(&s_pipelines.lock); return n;
}
static ULONG references(ID3D12PipelineState* pso) { ID3D12PipelineState_AddRef(pso); return ID3D12PipelineState_Release(pso); }
/* Asks for a pipeline as a draw does, and compares its picture with a new one. */
static void ask(unsigned i)
{
    D3D12_GRAPHICS_PIPELINE_STATE_DESC d; D3D12_INPUT_ELEMENT_DESC il[16]; ID3D12PipelineState *direct = NULL, *pso = pipeline(i);
    describe(i, &d, il); CHECK(SUCCEEDED(ID3D12Device_CreateGraphicsPipelineState(s_d3d.device, &d, &IID_ID3D12PipelineState, (void**)&direct)));
    u32 a[SIDE * SIDE], b[SIDE * SIDE]; draw(pso, a); draw(direct, b); CHECK(!memcmp(a, b, sizeof a));
    ID3D12PipelineState_Release(direct); ID3D12PipelineState_Release(pso);
}
/* The words of a description, without a device. */
static int words(void)
{
    static const unsigned char va[32] = {1}, pa[32] = {2};
    D3D12_GRAPHICS_PIPELINE_STATE_DESC d, e; D3D12_INPUT_ELEMENT_DESC il[16], im[16]; rsx_pipeline_recipe a, b;
    root = (ID3D12RootSignature*)(uintptr_t)16; for (int i = 0; i < 2; i++) CHECK(SUCCEEDED(D3DCreateBlob(4, &vs[i]))); for (int i = 0; i < 3; i++) CHECK(SUCCEEDED(D3DCreateBlob(4, &ps[i])));
    describe(7, &d, il); CHECK(rsx_pipeline_recipe_of(&d, va, pa, &a));
    /* There and back, for a description with a different value in every field. */
    u32 n = 1; for (u32 i = 17u + RSX_PIPELINE_ELEMENTS; i < RSX_PIPELINE_WORDS; i++) a.word[i] = n++;
    CHECK(rsx_pipeline_recipe_desc(&a, &e, im)); CHECK(rsx_pipeline_recipe_of(&e, va, pa, &b)); CHECK(!memcmp(&a, &b, sizeof a));
    /* Each byte that a description has beside pointers and lengths changes the words. */
    describe(7, &d, il); CHECK(rsx_pipeline_recipe_of(&d, va, pa, &a));
    static const struct { size_t at, size; } part[] = { {offsetof(D3D12_GRAPHICS_PIPELINE_STATE_DESC, BlendState), 8}, {offsetof(D3D12_GRAPHICS_PIPELINE_STATE_DESC, SampleMask), 4},
        {offsetof(D3D12_GRAPHICS_PIPELINE_STATE_DESC, RasterizerState), sizeof(D3D12_RASTERIZER_DESC)}, {offsetof(D3D12_GRAPHICS_PIPELINE_STATE_DESC, DepthStencilState), offsetof(D3D12_DEPTH_STENCIL_DESC, StencilWriteMask) + 1},
        {offsetof(D3D12_GRAPHICS_PIPELINE_STATE_DESC, DepthStencilState) + offsetof(D3D12_DEPTH_STENCIL_DESC, FrontFace), 32},
        {offsetof(D3D12_GRAPHICS_PIPELINE_STATE_DESC, IBStripCutValue), offsetof(D3D12_GRAPHICS_PIPELINE_STATE_DESC, NodeMask) - offsetof(D3D12_GRAPHICS_PIPELINE_STATE_DESC, IBStripCutValue)} };
    for (size_t p = 0; p < sizeof part / sizeof *part; p++) for (size_t i = 0; i < part[p].size; i++) {
        e = d; ((unsigned char*)&e)[part[p].at + i] ^= 1; CHECK(rsx_pipeline_recipe_of(&e, va, pa, &b)); CHECK(memcmp(&a, &b, sizeof a)); }
    for (int r = 0; r < 8; r++) for (size_t i = 0; i < offsetof(D3D12_RENDER_TARGET_BLEND_DESC, RenderTargetWriteMask) + 1; i++) {
        e = d; ((unsigned char*)&e.BlendState.RenderTarget[r])[i] ^= 1; CHECK(rsx_pipeline_recipe_of(&e, va, pa, &b)); CHECK(memcmp(&a, &b, sizeof a)); }
    CHECK(rsx_pipeline_recipe_of(&d, pa, pa, &b) && memcmp(&a, &b, sizeof a)); CHECK(rsx_pipeline_recipe_of(&d, va, va, &b) && memcmp(&a, &b, sizeof a));
    il[1].SemanticIndex = 4; CHECK(rsx_pipeline_recipe_of(&d, va, pa, &b) && memcmp(&a, &b, sizeof a)); il[1].SemanticIndex = 3;
    d.InputLayout.NumElements = 1; CHECK(rsx_pipeline_recipe_of(&d, va, pa, &b) && memcmp(&a, &b, sizeof a)); d.InputLayout.NumElements = 2;
    /* What a recipe does not know. */
#define REFUSED(change) do { describe(7, &d, il); change; CHECK(!rsx_pipeline_recipe_of(&d, va, pa, &b)); } while (0)
    REFUSED(d.GS.BytecodeLength = 4); REFUSED(d.HS.BytecodeLength = 4); REFUSED(d.DS.BytecodeLength = 4); REFUSED(d.StreamOutput.NumEntries = 1); REFUSED(d.StreamOutput.NumStrides = 1);
    REFUSED(d.NodeMask = 1); REFUSED(d.CachedPSO.CachedBlobSizeInBytes = 4); REFUSED(d.Flags = D3D12_PIPELINE_STATE_FLAG_TOOL_DEBUG); REFUSED(d.InputLayout.NumElements = 17);
    REFUSED(il[1].SemanticName = "POSITION"); REFUSED(il[1].Format = DXGI_FORMAT_R32_FLOAT); REFUSED(il[1].InputSlot = 1); REFUSED(il[1].AlignedByteOffset = 32);
    REFUSED(il[1].InputSlotClass = D3D12_INPUT_CLASSIFICATION_PER_INSTANCE_DATA); REFUSED(il[1].InstanceDataStepRate = 1);
    a.word[16] = 17; CHECK(!rsx_pipeline_recipe_desc(&a, &e, im));
    printf("PASS words of a pipeline: %u words, checks=%u\n", (unsigned)RSX_PIPELINE_WORDS, checks); return 0;
}
/* rsx_pipeline_store <folder> <mode> <ready> <first> <last> [--hardware]: one session. ready: the
 * pipelines that the thread must make. The draws ask for first..last. */
int main(int argc, char** argv)
{
    if (argc == 2 && !strcmp(argv[1], "words")) return words();
    CHECK(argc >= 6); const char* mode = argv[2]; const unsigned ready = (unsigned)atoi(argv[3]), first = (unsigned)atoi(argv[4]), last = (unsigned)atoi(argv[5]);
    CHECK(SetEnvironmentVariableA("RSX_SHADER_DISK_CACHE", argv[1])); CHECK(!_putenv_s("RSX_PIPELINE_PRELOAD", strcmp(mode, "off") ? "1" : "")); CHECK(!_putenv_s("RSX_SHADER_PRELOAD", ""));
    IDXGIFactory4* factory = NULL; IDXGIAdapter* adapter = NULL; CHECK(SUCCEEDED(CreateDXGIFactory2(0, &IID_IDXGIFactory4, (void**)&factory)));
    if (argc == 6) CHECK(SUCCEEDED(IDXGIFactory4_EnumWarpAdapter(factory, &IID_IDXGIAdapter, (void**)&adapter)));
    CHECK(SUCCEEDED(D3D12CreateDevice((IUnknown*)adapter, D3D_FEATURE_LEVEL_11_0, &IID_ID3D12Device, (void**)&s_d3d.device)));
    D3D12_ROOT_PARAMETER extra = {0}; extra.ParameterType = D3D12_ROOT_PARAMETER_TYPE_CBV; D3D12_ROOT_SIGNATURE_DESC rd = {0}; rd.Flags = D3D12_ROOT_SIGNATURE_FLAG_ALLOW_INPUT_ASSEMBLER_INPUT_LAYOUT;
    if (!strcmp(mode, "other-root")) { rd.NumParameters = 1; rd.pParameters = &extra; }
    CHECK(SUCCEEDED(D3D12SerializeRootSignature(&rd, D3D_ROOT_SIGNATURE_VERSION_1, &root_bytes, NULL)));
    CHECK(SUCCEEDED(ID3D12Device_CreateRootSignature(s_d3d.device, 0, ID3D10Blob_GetBufferPointer(root_bytes), ID3D10Blob_GetBufferSize(root_bytes), &IID_ID3D12RootSignature, (void**)&root)));
    snprintf(vs_text[0], 256, "float4 main(float4 p:ATTR0):SV_Position{return p;}"); snprintf(vs_text[1], 256, "float4 main(float4 p:ATTR0,float4 s:ATTR3):SV_Position{return p+s;}");
    for (int i = 0; i < 3; i++) snprintf(ps_text[i], 256, "float4 main():SV_Target{return float4(%d,32,64,128)/255;}", 16 + 16 * i);
    if (!strcmp(mode, "no-memory")) s_fail_malloc = 1;
    if (!strcmp(mode, "no-read")) s_fail_read = 1;
    pipeline_store_start(root, ID3D10Blob_GetBufferPointer(root_bytes), ID3D10Blob_GetBufferSize(root_bytes));
    for (int i = 0; i < 2; i++) vs[i] = shader(vs_text[i], "vs_5_0");
    for (int i = 0; i < 3; i++) ps[i] = shader(ps_text[i], "ps_5_0");
    if (!strcmp(mode, "off")) CHECK(!s_pipelines.on && !s_shader_disk.images);
    else {
        CHECK(s_pipelines.on);
        if (strcmp(mode, "busy")) { for (int i = 0; i < 1000 && (made() < ready || !*(volatile u32*)&s_pipelines.session); i++) Sleep(5); Sleep(30); CHECK(made() == ready); }
    }
    ID3D12PipelineState* held = NULL;
    for (int round = 0; round < (strcmp(mode, "busy") ? 1 : 20); round++) for (unsigned i = first; i < last; i++) {
        ID3D12PipelineState* pso = pipeline(i);
        if (s_pipelines.on && strcmp(mode, "busy") && PIPELINE_STORE_MAX >= PIPELINES) CHECK(references(pso) == 2);
        if (!held) held = pso; else ID3D12PipelineState_Release(pso);
        if (!strcmp(mode, "once")) continue;     /* one draw for each */
        if (round || (s_pipelines.on && PIPELINE_STORE_MAX >= PIPELINES)) { const unsigned now = created_for_draws; ask(i); CHECK(created_for_draws == now); }   /* the same content again */
        else ask(i);
    }
    if (!strcmp(mode, "slow")) Sleep(3300);
    const unsigned created = created_for_draws; pipeline_store_shutdown(); CHECK(!s_pipelines.on);
    if (held) { CHECK(references(held) == 1); ID3D12PipelineState_Release(held); }
    printf("PASS session %s: ready=%u created=%u checks=%u\n", mode, ready, created, checks); return 0;
}
