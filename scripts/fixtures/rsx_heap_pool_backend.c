/* The real texture upload and target creation of the D3D12 backend with
 * RSX_HEAP_POOL=1, on memory that earlier resources have written.
 * scripts/check_rsx_heap_pool.py compiles it. Authored bytes, no window. */
#include "backend-static.c"
#include <crtdbg.h>

#define GUEST_BYTES 0x400000u
#define NO_GUEST    0x500000u                          /* a target offset without guest memory */
uint8_t* vm_base;
u32 rsx_find_vram_upload(u32 bytes) { (void)bytes; abort(); }
int vm_watch_enable(void) { return 0; }
uint64_t vm_watch(uint32_t ea, uint32_t len) { (void)ea; (void)len; return 0; }
int vm_clean_since(uint32_t ea, uint32_t len, uint64_t epoch) { (void)ea; (void)len; (void)epoch; return 0; }
u32 cellGcmResolveOffset(u32 off) { return off < GUEST_BYTES ? off : 0xFFFFFFFFu; }

#define REQUIRE(c) do { if (!(c)) { printf("FAIL line %d: %s\n", __LINE__, #c); fflush(stdout); exit(7); } } while (0)
#define HR(c) do { const HRESULT h_ = (c); if (FAILED(h_)) { printf("FAIL line %d: %08lX\n", __LINE__, (unsigned long)h_); fflush(stdout); exit(8); } } while (0)

enum { SIDE = 64, TEXTURES = 24 };
static ID3D12Resource* rb;

static void open_list(void)
{
    HR(s_d3d.cmd_allocators[0]->lpVtbl->Reset(s_d3d.cmd_allocators[0]));
    HR(s_d3d.cmd_list->lpVtbl->Reset(s_d3d.cmd_list, s_d3d.cmd_allocators[0], NULL));
}
static void run_list(void)
{
    HR(s_d3d.cmd_list->lpVtbl->Close(s_d3d.cmd_list));
    ID3D12CommandList* list = (ID3D12CommandList*)s_d3d.cmd_list;
    s_d3d.cmd_queue->lpVtbl->ExecuteCommandLists(s_d3d.cmd_queue, 1, &list);
    wait_for_gpu_required();
}
static u32 texel(u32 id, u32 i) { return id * 0x01000193u ^ i * 0x9E3779B1u; }   /* the guest word, big endian */
static void guest_fill(u32 at, u32 id)
{
    for (u32 i = 0; i < SIDE * SIDE; i++) {
        const u32 v = texel(id, i);
        u8* p = vm_base + at + i * 4u;
        p[0] = (u8)(v >> 24); p[1] = (u8)(v >> 16); p[2] = (u8)(v >> 8); p[3] = (u8)v;
    }
}
/* The texels of one slice of `r`, which is in shader state: side x side, tight rows of R, G, B, A. */
static u8 got[SIDE * SIDE * 4];
static void read_slice(ID3D12Resource* r, UINT slice, UINT side)
{
    const UINT pitch = (side * 4u + 255u) & ~255u;
    D3D12_RESOURCE_BARRIER b = {0};
    b.Type = D3D12_RESOURCE_BARRIER_TYPE_TRANSITION; b.Transition.pResource = r;
    b.Transition.StateBefore = D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE; b.Transition.StateAfter = D3D12_RESOURCE_STATE_COPY_SOURCE;
    b.Transition.Subresource = D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES;
    open_list();
    s_d3d.cmd_list->lpVtbl->ResourceBarrier(s_d3d.cmd_list, 1, &b);
    D3D12_TEXTURE_COPY_LOCATION to = {0}, from = {0};
    from.pResource = r; from.Type = D3D12_TEXTURE_COPY_TYPE_SUBRESOURCE_INDEX; from.SubresourceIndex = slice;
    to.pResource = rb; to.Type = D3D12_TEXTURE_COPY_TYPE_PLACED_FOOTPRINT;
    to.PlacedFootprint.Footprint.Format = DXGI_FORMAT_R8G8B8A8_UNORM; to.PlacedFootprint.Footprint.Width = side;
    to.PlacedFootprint.Footprint.Height = side; to.PlacedFootprint.Footprint.Depth = 1; to.PlacedFootprint.Footprint.RowPitch = pitch;
    s_d3d.cmd_list->lpVtbl->CopyTextureRegion(s_d3d.cmd_list, &to, 0, 0, 0, &from, NULL);
    b.Transition.StateBefore = D3D12_RESOURCE_STATE_COPY_SOURCE; b.Transition.StateAfter = D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE;
    s_d3d.cmd_list->lpVtbl->ResourceBarrier(s_d3d.cmd_list, 1, &b);
    run_list();
    const u8* p = NULL; D3D12_RANGE all = {0, SIDE * SIDE * 4u}, none = {0, 0};
    HR(rb->lpVtbl->Map(rb, 0, &all, (void**)&p));
    for (UINT y = 0; y < side; y++) memcpy(got + y * side * 4u, p + y * pitch, side * 4u);
    rb->lpVtbl->Unmap(rb, 0, &none);
}
static void same(const char* what, u32 id, u32 i, const u8 want[4])
{
    if (!memcmp(got + i * 4u, want, 4)) return;
    printf("FAIL %s %u texel %u: %02X%02X%02X%02X, not %02X%02X%02X%02X\n", what, id, i, got[i * 4u], got[i * 4u + 1],
           got[i * 4u + 2], got[i * 4u + 3], want[0], want[1], want[2], want[3]);
    fflush(stdout); exit(7);
}
/* Slice `slice` holds the bytes R, G, B, A of guest texture `id`; 0 = all zeros. */
static void expect_slice(const char* what, ID3D12Resource* r, UINT slice, UINT side, u32 id)
{
    read_slice(r, slice, side);
    for (u32 i = 0; i < side * side; i++) {
        const u32 v = id ? texel(id, i) : 0u;
        const u8 want[4] = { (u8)(v >> 16), (u8)(v >> 8), (u8)v, (u8)(v >> 24) };
        same(what, id, i, want);
    }
}
static void expect(ID3D12Resource* r, u32 id) { expect_slice("resource", r, 0, SIDE, id); }
/* All ones on the whole target, as a draw would leave it. */
static void dirty(int slot)
{
    const float ones[4] = {1, 1, 1, 1};
    open_list();
    off_rt_transition(slot, D3D12_RESOURCE_STATE_RENDER_TARGET);
    s_d3d.cmd_list->lpVtbl->ClearRenderTargetView(s_d3d.cmd_list, off_rt_rtv(slot), ones, 0, NULL);
    off_rt_transition(slot, D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE);
    run_list();
}
static void drop_target(int slot)
{
    OffRT* r = &s_d3d.off_rt[slot];
    r->res->lpVtbl->Release(r->res); r->res = NULL; off_rt_changed();
    if (r->up) { r->up->lpVtbl->Release(r->up); r->up = NULL; }
}

/* A guest surface with one value needs no upload buffer, one with two values does. */
static void fills(int clears)
{
    static const struct { u32 format, bytes, odd, clear; u8 texel[4], want[4]; } cases[] = {
        { 9, 1, 0, 1, { 0x3C }, { 0x3C, 0x3C, 0x3C, 0xFF } },                       /* B8, as a mud map */
        { 9, 1, 1, 0, { 0x3C }, { 0x3C, 0x3C, 0x3C, 0xFF } },
        { 8, 4, 0, 1, { 0x11, 0x22, 0x33, 0x44 }, { 0x22, 0x33, 0x44, 0x11 } },     /* A8R8G8B8 */
        { 8, 4, 1, 0, { 0x11, 0x22, 0x33, 0x44 }, { 0x22, 0x33, 0x44, 0x11 } },
        { 9, 1, 0, 1, { 0 }, { 0, 0, 0, 0xFF } },
    };
    for (u32 c = 0; c < sizeof cases / sizeof cases[0]; c++) {
        const u32 at = 0x240000u + c * 0x8000u, bytes = SIDE * SIDE * cases[c].bytes;
        for (u32 i = 0; i < bytes; i++) vm_base[at + i] = cases[c].texel[i % cases[c].bytes];
        if (cases[c].odd) vm_base[at + bytes - 1u] ^= 0x80u;                          /* the last byte of the last row */
        open_list(); const int slot = off_rt_get(at, SIDE, SIDE, cases[c].format, SIDE * cases[c].bytes, 0); run_list();
        REQUIRE(slot >= 0 && !s_d3d.off_rt[slot].up == (cases[c].clear && clears));
        REQUIRE(s_d3d.off_rt[slot].st == D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE);
        read_slice(s_d3d.off_rt[slot].res, 0, SIDE);
        for (u32 i = 0; i + 1u < SIDE * SIDE; i++) same("fill", c, i, cases[c].want);
        u8 end[4]; memcpy(end, cases[c].want, 4);
        if (cases[c].odd) { if (cases[c].bytes == 1u) end[0] ^= 0x80u, end[1] ^= 0x80u, end[2] ^= 0x80u; else end[2] ^= 0x80u; }
        same("fill", c, SIDE * SIDE - 1u, end);
        dirty(slot); drop_target(slot);
    }
    /* Half floats: only zeros are a clear. */
    for (u32 c = 0; c < 2; c++) {
        const u32 at = 0x280000u + c * 0x10000u;
        for (u32 i = 0; i < SIDE * SIDE * 8u; i++) vm_base[at + i] = c && !(i & 1u) ? 0x3C : 0;
        open_list(); const int slot = off_rt_get(at, SIDE, SIDE, 0x0B, SIDE * 8u, 0); run_list();
        REQUIRE(slot >= 0 && !s_d3d.off_rt[slot].up == (!c && clears));
        drop_target(slot);
    }
}
/* The snapshot of a target and a cube of six targets, both in the memory of earlier textures. */
static void copies(void)
{
    enum { FACE = 32 };
    guest_fill(0x2C0000u, 21);
    open_list(); int slot = off_rt_get(0x2C0000u, SIDE, SIDE, 8, 0, 0);
    const u64 placed = s_heap_pool.placed;
    REQUIRE(off_rt_snapshot_res(slot) && s_heap_pool.placed == placed + 1u);
    off_rt_snapshot_take(slot); run_list();
    expect(s_d3d.off_rt[slot].snap, 21); expect(s_d3d.off_rt[slot].res, 21);
    s_d3d.off_rt[slot].snap->lpVtbl->Release(s_d3d.off_rt[slot].snap); s_d3d.off_rt[slot].snap = NULL;
    drop_target(slot);

    const u32 at = 0x2D0000u; int face[6];
    open_list();
    for (u32 f = 0; f < 6; f++) {
        for (u32 i = 0; i < FACE * FACE; i++) {
            const u32 v = texel(30u + f, i); u8* p = vm_base + at + f * 0x1000u + i * 4u;
            p[0] = (u8)(v >> 24); p[1] = (u8)(v >> 16); p[2] = (u8)(v >> 8); p[3] = (u8)v;
        }
        face[f] = off_rt_get(at + f * 0x1000u, FACE, FACE, 8, 0, 0); REQUIRE(face[f] >= 0);
    }
    const int c = rt_cube_get(at, face[0]); REQUIRE(c >= 0 && s_heap_pool.placed == placed + 1u + 13u);
    /* No refresh: these are the faces of a draw into all six targets. */
    rt_cube_state(&s_rt_cube[c], D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE);
    run_list();
    for (u32 f = 0; f < 6; f++) { expect_slice("cube face", s_rt_cube[c].res, f, FACE, 30u + f); expect_slice("target", s_d3d.off_rt[face[f]].res, 0, FACE, 30u + f); }
    s_rt_cube[c].res->lpVtbl->Release(s_rt_cube[c].res); s_rt_cube[c].res = NULL;
    for (u32 f = 0; f < 6; f++) drop_target(face[f]);
}

int main(int argc, char** argv)
{
    const int warp = argc > 1 && !strcmp(argv[1], "warp");
    setvbuf(stdout, NULL, _IONBF, 0);
    _set_error_mode(_OUT_TO_STDERR); _set_abort_behavior(0, _WRITE_ABORT_MSG | _CALL_REPORTFAULT);
    rsx_record_capacity_init(RSX_MAX_DRAWS, RSX_DRAWS_LIMIT);
    ID3D12Debug* debug = NULL; ID3D12InfoQueue* info = NULL;
    if (SUCCEEDED(D3D12GetDebugInterface(&IID_ID3D12Debug, (void**)&debug))) { debug->lpVtbl->EnableDebugLayer(debug); debug->lpVtbl->Release(debug); }
    IDXGIAdapter* adapter = NULL;
    if (warp) {
        IDXGIFactory4* factory = NULL; HR(CreateDXGIFactory1(&IID_IDXGIFactory4, (void**)&factory));
        HR(factory->lpVtbl->EnumWarpAdapter(factory, &IID_IDXGIAdapter, (void**)&adapter)); factory->lpVtbl->Release(factory);
    }
    HR(D3D12CreateDevice((IUnknown*)adapter, D3D_FEATURE_LEVEL_11_0, &IID_ID3D12Device, (void**)&s_d3d.device));
    if (adapter) adapter->lpVtbl->Release(adapter);
    if (FAILED(s_d3d.device->lpVtbl->QueryInterface(s_d3d.device, &IID_ID3D12InfoQueue, (void**)&info))) info = NULL;
    D3D12_COMMAND_QUEUE_DESC q = {0};
    HR(s_d3d.device->lpVtbl->CreateCommandQueue(s_d3d.device, &q, &IID_ID3D12CommandQueue, (void**)&s_d3d.cmd_queue));
    HR(s_d3d.device->lpVtbl->CreateCommandAllocator(s_d3d.device, D3D12_COMMAND_LIST_TYPE_DIRECT, &IID_ID3D12CommandAllocator, (void**)&s_d3d.cmd_allocators[0]));
    HR(s_d3d.device->lpVtbl->CreateCommandList(s_d3d.device, 0, D3D12_COMMAND_LIST_TYPE_DIRECT, s_d3d.cmd_allocators[0], NULL, &IID_ID3D12GraphicsCommandList, (void**)&s_d3d.cmd_list));
    HR(s_d3d.cmd_list->lpVtbl->Close(s_d3d.cmd_list));
    HR(s_d3d.device->lpVtbl->CreateFence(s_d3d.device, 0, D3D12_FENCE_FLAG_NONE, &IID_ID3D12Fence, (void**)&s_d3d.fence));
    s_d3d.fence_event = CreateEventA(NULL, FALSE, FALSE, NULL); REQUIRE(s_d3d.fence_event);
    D3D12_DESCRIPTOR_HEAP_DESC hd = {0};
    hd.Type = D3D12_DESCRIPTOR_HEAP_TYPE_CBV_SRV_UAV; hd.NumDescriptors = 64;
    HR(s_d3d.device->lpVtbl->CreateDescriptorHeap(s_d3d.device, &hd, &IID_ID3D12DescriptorHeap, (void**)&s_d3d.srv_heap));
    D3D12_HEAP_PROPERTIES hp = {0}; hp.Type = D3D12_HEAP_TYPE_READBACK;
    D3D12_RESOURCE_DESC d = {0};
    d.Dimension = D3D12_RESOURCE_DIMENSION_BUFFER; d.Width = SIDE * SIDE * 4u; d.Height = 1; d.DepthOrArraySize = 1;
    d.MipLevels = 1; d.SampleDesc.Count = 1; d.Layout = D3D12_TEXTURE_LAYOUT_ROW_MAJOR;
    HR(s_d3d.device->lpVtbl->CreateCommittedResource(s_d3d.device, &hp, D3D12_HEAP_FLAG_NONE, &d, D3D12_RESOURCE_STATE_COPY_DEST, NULL, &IID_ID3D12Resource, (void**)&rb));
    vm_base = (uint8_t*)calloc(1, GUEST_BYTES); REQUIRE(vm_base);
    s_d3d.vp_tex_capacity = 64; s_d3d.vp_tex = (VPTexSlot*)calloc(64, sizeof(VPTexSlot)); REQUIRE(s_d3d.vp_tex);
    heap_pool_init();
    REQUIRE(s_heap_pool.on);

    /* Textures: twice the same ranges, with other bytes. */
    for (u32 round = 0; round < 2; round++) {
        int slot[TEXTURES];
        open_list();
        for (u32 i = 0; i < TEXTURES; i++) {
            const u32 at = 0x10000u + i * 0x8000u;
            guest_fill(at, 100u + round * 100u + i);
            slot[i] = vp_upload_tex_slot_impl(at, SIDE, SIDE, 0xa5, 0, 1, 1, NULL);
            REQUIRE(slot[i] >= 0);
        }
        run_list();
        for (u32 i = 0; i < TEXTURES; i++) expect(s_d3d.vp_tex[slot[i]].res, 100u + round * 100u + i);
        REQUIRE(s_heap_pool.placed == (round + 1u) * TEXTURES * 2u && !s_heap_pool.committed);
        gpu_pso_retire(); texture_retention_begin_batch();
        for (u32 i = 0; i < s_d3d.vp_tex_capacity; i++) texture_slot_release(&s_d3d.vp_tex[i]);
    }

    /* Targets. The second and the third one get memory that holds ones. */
    REQUIRE(off_rt_grow() == 0);
    guest_fill(0x200000u, 7);
    open_list(); int slot = off_rt_get(0x200000u, SIDE, SIDE, 8, 0, 0); run_list();
    REQUIRE(slot >= 0); expect(s_d3d.off_rt[slot].res, 7);
    dirty(slot); drop_target(slot);
    guest_fill(0x208000u, 9);
    open_list(); slot = off_rt_get(0x208000u, SIDE, SIDE, 8, 0, 0); run_list();
    REQUIRE(slot >= 0); expect(s_d3d.off_rt[slot].res, 9);
    dirty(slot); drop_target(slot);
    open_list(); slot = off_rt_get(NO_GUEST, SIDE, SIDE, 8, 0, 0); run_list();
    REQUIRE(slot >= 0 && !s_d3d.off_rt[slot].up); expect(s_d3d.off_rt[slot].res, 0);
    REQUIRE(s_d3d.off_rt[slot].st == D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE);
    drop_target(slot);
    REQUIRE(s_heap_pool.placed == TEXTURES * 4u + 5u);
    fills(!(argc > 2 && !strcmp(argv[2], "uploads")));
    copies();
    REQUIRE(!s_heap_pool.committed && s_heap_pool.count[HEAP_POOL_TARGET] == 1);
    REQUIRE(s_heap_pool.heaps[HEAP_POOL_TARGET][0]->map.free_units == RSX_HEAP_UNITS);
    heap_pool_shutdown();

    if (info) {
        const u64 n = info->lpVtbl->GetNumStoredMessagesAllowedByRetrievalFilter(info); u32 bad = 0;
        for (u64 i = 0; i < n; i++) {
            SIZE_T size = 0; HR(info->lpVtbl->GetMessage(info, i, NULL, &size));
            D3D12_MESSAGE* m = (D3D12_MESSAGE*)malloc(size); REQUIRE(m); HR(info->lpVtbl->GetMessage(info, i, m, &size));
            if (m->Severity <= D3D12_MESSAGE_SEVERITY_ERROR) { bad++; printf("D3D12 validation severity=%d id=%d: %s\n", (int)m->Severity, (int)m->ID, m->pDescription); }
            free(m);
        }
        REQUIRE(!bad); info->lpVtbl->Release(info);
        printf("D3D12 validation: %llu messages, no error\n", (unsigned long long)n);
    } else printf("D3D12 validation: no debug layer on this machine\n");
    printf("PASS backend with the heap pool on %s\n", warp ? "WARP" : "the graphics card");
    return 0;
}
