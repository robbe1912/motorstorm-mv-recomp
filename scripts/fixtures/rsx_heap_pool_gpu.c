/* The production heap pool (rsx_d3d12_heap_pool.inc) on a real D3D12 device.
 * scripts/check_rsx_heap_pool.py compiles it with the production file and with
 * changed copies. No window and no game data. */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <initguid.h>
#include <d3d12.h>
#include <d3d12sdklayers.h>
#include <dxgi1_4.h>
typedef uint32_t u32;
typedef uint64_t u64;
static struct {
    ID3D12Device* device;
    ID3D12CommandQueue* queue;
    ID3D12CommandAllocator* allocator;
    ID3D12GraphicsCommandList* cmd_list;
    ID3D12Fence* fence;
    u64 fence_value;
} s_d3d;
#include "rsx_d3d12_heap_pool.inc"

#define REQUIRE(c) do { if (!(c)) { printf("FAIL line %d: %s\n", __LINE__, #c); fflush(stdout); exit(7); } } while (0)
#define HR(c) do { const HRESULT h_ = (c); if (FAILED(h_)) { printf("FAIL line %d: %08lX\n", __LINE__, (unsigned long)h_); fflush(stdout); exit(8); } } while (0)

static void open_list(void)
{
    HR(s_d3d.allocator->lpVtbl->Reset(s_d3d.allocator));
    HR(s_d3d.cmd_list->lpVtbl->Reset(s_d3d.cmd_list, s_d3d.allocator, NULL));
}
static void run_list(void)
{
    HR(s_d3d.cmd_list->lpVtbl->Close(s_d3d.cmd_list));
    ID3D12CommandList* list = (ID3D12CommandList*)s_d3d.cmd_list;
    s_d3d.queue->lpVtbl->ExecuteCommandLists(s_d3d.queue, 1, &list);
    HR(s_d3d.queue->lpVtbl->Signal(s_d3d.queue, s_d3d.fence, ++s_d3d.fence_value));
    if (s_d3d.fence->lpVtbl->GetCompletedValue(s_d3d.fence) < s_d3d.fence_value)
        HR(s_d3d.fence->lpVtbl->SetEventOnCompletion(s_d3d.fence, s_d3d.fence_value, NULL));
}
static D3D12_HEAP_PROPERTIES heap_of(D3D12_HEAP_TYPE type) { D3D12_HEAP_PROPERTIES hp = {0}; hp.Type = type; return hp; }
static D3D12_RESOURCE_DESC buffer_of(u64 bytes)
{
    D3D12_RESOURCE_DESC d = {0};
    d.Dimension = D3D12_RESOURCE_DIMENSION_BUFFER; d.Width = bytes; d.Height = 1; d.DepthOrArraySize = 1;
    d.MipLevels = 1; d.SampleDesc.Count = 1; d.Layout = D3D12_TEXTURE_LAYOUT_ROW_MAJOR;
    return d;
}
static D3D12_RESOURCE_DESC image_of(u32 side, D3D12_RESOURCE_FLAGS flags)
{
    D3D12_RESOURCE_DESC d = {0};
    d.Dimension = D3D12_RESOURCE_DIMENSION_TEXTURE2D; d.Width = side; d.Height = side; d.DepthOrArraySize = 1;
    d.MipLevels = 1; d.Format = DXGI_FORMAT_R8G8B8A8_UNORM; d.SampleDesc.Count = 1; d.Flags = flags;
    return d;
}
static void barrier(ID3D12Resource* r, D3D12_RESOURCE_STATES before, D3D12_RESOURCE_STATES after)
{
    D3D12_RESOURCE_BARRIER b = {0};
    b.Type = D3D12_RESOURCE_BARRIER_TYPE_TRANSITION; b.Transition.pResource = r;
    b.Transition.StateBefore = before; b.Transition.StateAfter = after;
    b.Transition.Subresource = D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES;
    s_d3d.cmd_list->lpVtbl->ResourceBarrier(s_d3d.cmd_list, 1, &b);
}
static void copy_between(ID3D12Resource* image, ID3D12Resource* buffer, u32 side, int to_buffer)
{
    D3D12_TEXTURE_COPY_LOCATION a = {0}, b = {0};
    a.pResource = image; a.Type = D3D12_TEXTURE_COPY_TYPE_SUBRESOURCE_INDEX;
    b.pResource = buffer; b.Type = D3D12_TEXTURE_COPY_TYPE_PLACED_FOOTPRINT;
    b.PlacedFootprint.Footprint.Format = DXGI_FORMAT_R8G8B8A8_UNORM;
    b.PlacedFootprint.Footprint.Width = side; b.PlacedFootprint.Footprint.Height = side;
    b.PlacedFootprint.Footprint.Depth = 1; b.PlacedFootprint.Footprint.RowPitch = side * 4u;
    s_d3d.cmd_list->lpVtbl->CopyTextureRegion(s_d3d.cmd_list, to_buffer ? &b : &a, 0, 0, 0, to_buffer ? &a : &b, NULL);
}
static u32 texel(u32 id, u32 i) { return id * 0x01000193u ^ i * 0x9E3779B1u; }

typedef struct { ID3D12Resource *image, *up; u32 id; } Tex;
/* As the renderer makes a texture: image, upload buffer, copy, shader state. */
static Tex make(u32 id, u32 side, int want_placed)
{
    Tex t = {0}; t.id = id;
    int placed = -1;
    D3D12_HEAP_PROPERTIES hp = heap_of(D3D12_HEAP_TYPE_DEFAULT), hu = heap_of(D3D12_HEAP_TYPE_UPLOAD);
    D3D12_RESOURCE_DESC d = image_of(side, D3D12_RESOURCE_FLAG_NONE), b = buffer_of((u64)side * side * 4u);
    HR(heap_pool_create(&hp, &d, D3D12_RESOURCE_STATE_COPY_DEST, NULL, &t.image, &placed));
    REQUIRE(placed == want_placed);
    if (placed) heap_pool_first_use(t.image);
    HR(heap_pool_create(&hu, &b, D3D12_RESOURCE_STATE_GENERIC_READ, NULL, &t.up, NULL));
    u32* p = NULL; D3D12_RANGE none = {0, 0};
    HR(t.up->lpVtbl->Map(t.up, 0, &none, (void**)&p));
    for (u32 i = 0; i < side * side; i++) p[i] = texel(id, i);
    t.up->lpVtbl->Unmap(t.up, 0, NULL);
    copy_between(t.image, t.up, side, 0);
    barrier(t.image, D3D12_RESOURCE_STATE_COPY_DEST, D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE);
    return t;
}
static void drop(Tex* t) { t->image->lpVtbl->Release(t->image); t->up->lpVtbl->Release(t->up); t->image = t->up = NULL; }
static ID3D12Resource* readback(u64 bytes)
{
    ID3D12Resource* r = NULL; int placed = -1;
    D3D12_HEAP_PROPERTIES hp = heap_of(D3D12_HEAP_TYPE_READBACK); D3D12_RESOURCE_DESC d = buffer_of(bytes);
    HR(heap_pool_create(&hp, &d, D3D12_RESOURCE_STATE_COPY_DEST, NULL, &r, &placed));
    REQUIRE(placed == 1);
    return r;
}
static void expect(const Tex* t, u32 side, ID3D12Resource* rb)
{
    open_list();
    barrier(t->image, D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE, D3D12_RESOURCE_STATE_COPY_SOURCE);
    copy_between(t->image, rb, side, 1);
    barrier(t->image, D3D12_RESOURCE_STATE_COPY_SOURCE, D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE);
    run_list();
    const u32* p = NULL; D3D12_RANGE all = {0, (SIZE_T)side * side * 4u}, none = {0, 0};
    HR(rb->lpVtbl->Map(rb, 0, &all, (void**)&p));
    for (u32 i = 0; i < side * side; i++) if (p[i] != texel(t->id, i)) {
        printf("FAIL texture %u texel %u: %08X, not %08X\n", t->id, i, p[i], texel(t->id, i)); fflush(stdout); exit(7); }
    rb->lpVtbl->Unmap(rb, 0, &none);
}
static u32 units_free(int kind)
{
    u32 n = 0; AcquireSRWLockShared(&s_heap_pool.lock);
    for (u32 i = 0; i < s_heap_pool.count[kind]; i++) n += s_heap_pool.heaps[kind][i]->map.free_units;
    ReleaseSRWLockShared(&s_heap_pool.lock);
    return n;
}
static void empty(int kind) { REQUIRE(units_free(kind) == s_heap_pool.count[kind] * s_heap_pool_units[kind]); }
/* The worker has an unused heap ready for every class. */
static void unused_heaps(void)
{
    for (int kind = 0; kind < HEAP_POOL_CLASSES; kind++) {
        for (int wait = 0; wait < 400 && !s_heap_pool.spare[kind]; wait++) Sleep(5);
        if (!s_heap_pool.spare[kind]) { printf("FAIL class %d: no unused heap\n", kind); fflush(stdout); exit(7); }
    }
}

static void targets(void)
{
    enum { SIDE = 64 };
    ID3D12DescriptorHeap* views = NULL; D3D12_DESCRIPTOR_HEAP_DESC hd = {0};
    hd.Type = D3D12_DESCRIPTOR_HEAP_TYPE_RTV; hd.NumDescriptors = 1;
    HR(s_d3d.device->lpVtbl->CreateDescriptorHeap(s_d3d.device, &hd, &IID_ID3D12DescriptorHeap, (void**)&views));
    D3D12_CPU_DESCRIPTOR_HANDLE view; views->lpVtbl->GetCPUDescriptorHandleForHeapStart(views, &view);
    ID3D12Resource* rb = readback((u64)SIDE * SIDE * 4u);
    const float dirty[4] = {1, 1, 1, 1}, zero[4] = {0};
    D3D12_CLEAR_VALUE cv = {0}; cv.Format = DXGI_FORMAT_R8G8B8A8_UNORM;
    D3D12_HEAP_PROPERTIES hp = heap_of(D3D12_HEAP_TYPE_DEFAULT);
    D3D12_RESOURCE_DESC d = image_of(SIDE, D3D12_RESOURCE_FLAG_ALLOW_RENDER_TARGET);
    /* The second target gets the bytes of the first one, and the clear of the renderer's unfilled path. */
    for (int round = 0; round < 2; round++) {
        ID3D12Resource* r = NULL; int placed = -1;
        HR(heap_pool_create(&hp, &d, D3D12_RESOURCE_STATE_COPY_DEST, &cv, &r, &placed));
        REQUIRE(placed == 1);
        REQUIRE(rsx_heap_map_is_taken(&s_heap_pool.heaps[HEAP_POOL_TARGET][0]->map, 0));
        open_list();
        heap_pool_first_use(r);
        s_d3d.device->lpVtbl->CreateRenderTargetView(s_d3d.device, r, NULL, view);
        barrier(r, D3D12_RESOURCE_STATE_COPY_DEST, D3D12_RESOURCE_STATE_RENDER_TARGET);
        s_d3d.cmd_list->lpVtbl->ClearRenderTargetView(s_d3d.cmd_list, view, round ? zero : dirty, 0, NULL);
        barrier(r, D3D12_RESOURCE_STATE_RENDER_TARGET, D3D12_RESOURCE_STATE_COPY_SOURCE);
        copy_between(r, rb, SIDE, 1);
        run_list();
        const u32* p = NULL; D3D12_RANGE all = {0, SIDE * SIDE * 4u}, none = {0, 0};
        HR(rb->lpVtbl->Map(rb, 0, &all, (void**)&p));
        for (u32 i = 0; i < SIDE * SIDE; i++) REQUIRE(p[i] == (round ? 0u : 0xFFFFFFFFu));
        rb->lpVtbl->Unmap(rb, 0, &none);
        r->lpVtbl->Release(r);
        empty(HEAP_POOL_TARGET);
    }
    rb->lpVtbl->Release(rb); views->lpVtbl->Release(views);
}
/* One resource as large as a heap gets the unused one. */
static void whole_heap(void)
{
    D3D12_HEAP_PROPERTIES hp = heap_of(D3D12_HEAP_TYPE_DEFAULT), hu = heap_of(D3D12_HEAP_TYPE_UPLOAD);
    ID3D12Resource *image = NULL, *up = NULL; int placed = -1;
    unused_heaps();
    const u32 images = s_heap_pool.count[HEAP_POOL_TEXTURE], buffers = s_heap_pool.count[HEAP_POOL_UPLOAD];
    D3D12_RESOURCE_DESC d = image_of(4096, D3D12_RESOURCE_FLAG_NONE), b = buffer_of((u64)s_heap_pool_units[HEAP_POOL_UPLOAD] * RSX_HEAP_UNIT);
    D3D12_RESOURCE_ALLOCATION_INFO need;
    s_d3d.device->lpVtbl->GetResourceAllocationInfo(s_d3d.device, &need, 0, 1, &d);
    HR(heap_pool_create(&hu, &b, D3D12_RESOURCE_STATE_GENERIC_READ, NULL, &up, &placed)); REQUIRE(placed == 1);
    REQUIRE(s_heap_pool.count[HEAP_POOL_UPLOAD] == buffers + 1u);
    HR(heap_pool_create(&hp, &d, D3D12_RESOURCE_STATE_COPY_DEST, NULL, &image, &placed));
    REQUIRE(placed == (need.SizeInBytes <= (u64)RSX_HEAP_UNITS * RSX_HEAP_UNIT));          /* 64 MiB, more on some cards */
    REQUIRE(s_heap_pool.count[HEAP_POOL_TEXTURE] == images + (u32)placed && !s_heap_pool.waited);
    image->lpVtbl->Release(image); up->lpVtbl->Release(up);
    unused_heaps();
}
/* What the pool does not take still works, with its own memory, and adds no heap. */
static void own_memory(void)
{
    D3D12_HEAP_PROPERTIES hp = heap_of(D3D12_HEAP_TYPE_DEFAULT), hu = heap_of(D3D12_HEAP_TYPE_UPLOAD);
    ID3D12Resource* r = NULL; int placed = -1; u32 before = 0, after = 0;
    for (int k = 0; k < HEAP_POOL_CLASSES; k++) before += s_heap_pool.count[k];
    D3D12_RESOURCE_DESC d = image_of(128, D3D12_RESOURCE_FLAG_ALLOW_DEPTH_STENCIL); d.Format = DXGI_FORMAT_D32_FLOAT;
    HR(heap_pool_create(&hp, &d, D3D12_RESOURCE_STATE_DEPTH_WRITE, NULL, &r, &placed)); REQUIRE(!placed); r->lpVtbl->Release(r); r = NULL;
    d = image_of(128, D3D12_RESOURCE_FLAG_ALLOW_RENDER_TARGET); d.SampleDesc.Count = 4;
    HR(heap_pool_create(&hp, &d, D3D12_RESOURCE_STATE_RENDER_TARGET, NULL, &r, &placed)); REQUIRE(!placed); r->lpVtbl->Release(r); r = NULL;
    d = buffer_of((u64)s_heap_pool_units[HEAP_POOL_UPLOAD] * RSX_HEAP_UNIT + 1u);
    HR(heap_pool_create(&hu, &d, D3D12_RESOURCE_STATE_GENERIC_READ, NULL, &r, &placed)); REQUIRE(!placed); r->lpVtbl->Release(r); r = NULL;
    d = image_of(4096 + 512, D3D12_RESOURCE_FLAG_NONE);
    HR(heap_pool_create(&hp, &d, D3D12_RESOURCE_STATE_COPY_DEST, NULL, &r, &placed)); REQUIRE(!placed); r->lpVtbl->Release(r);
    for (int k = 0; k < HEAP_POOL_CLASSES; k++) after += s_heap_pool.count[k];
    REQUIRE(before == after);
}

int main(int argc, char** argv)
{
    const int warp = argc > 1 && !strcmp(argv[1], "warp");
    setvbuf(stdout, NULL, _IONBF, 0);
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
    HR(s_d3d.device->lpVtbl->CreateCommandQueue(s_d3d.device, &q, &IID_ID3D12CommandQueue, (void**)&s_d3d.queue));
    HR(s_d3d.device->lpVtbl->CreateCommandAllocator(s_d3d.device, D3D12_COMMAND_LIST_TYPE_DIRECT, &IID_ID3D12CommandAllocator, (void**)&s_d3d.allocator));
    HR(s_d3d.device->lpVtbl->CreateCommandList(s_d3d.device, 0, D3D12_COMMAND_LIST_TYPE_DIRECT, s_d3d.allocator, NULL, &IID_ID3D12GraphicsCommandList, (void**)&s_d3d.cmd_list));
    HR(s_d3d.cmd_list->lpVtbl->Close(s_d3d.cmd_list));
    HR(s_d3d.device->lpVtbl->CreateFence(s_d3d.device, 0, D3D12_FENCE_FLAG_NONE, &IID_ID3D12Fence, (void**)&s_d3d.fence));

    enum { SIDE = 128, SMALL = 40, BIG = 64 };          /* 64 KiB each; 1 MiB each */
    static Tex tile[SMALL], wide[BIG];
    ID3D12Resource* rb = NULL;

    /* 1. Every other value of the switch: a committed resource, no heap. */
    SetEnvironmentVariableA("RSX_HEAP_POOL", "0"); _putenv("RSX_HEAP_POOL=0");
    heap_pool_init();
    REQUIRE(!s_heap_pool.on);
    open_list(); tile[0] = make(1, SIDE, 0); run_list();
    REQUIRE(!s_heap_pool.count[HEAP_POOL_TEXTURE] && s_heap_pool.committed == 2 && !s_heap_pool.placed);
    drop(&tile[0]);

    /* 2. The pool: every texture keeps its own bytes, also when ranges are used again. */
    _putenv("RSX_HEAP_POOL=1");
    heap_pool_init();
    REQUIRE(s_heap_pool.on && s_heap_pool.worker);
    unused_heaps();
    for (int k = 0; k < HEAP_POOL_CLASSES; k++) REQUIRE(s_heap_pool.count[k] == 0);
    whole_heap();
    rb = readback((u64)512 * 512 * 4u);
    open_list(); for (u32 i = 0; i < SMALL; i++) tile[i] = make(100 + i, SIDE, 1); run_list();
    REQUIRE(units_free(HEAP_POOL_TEXTURE) == RSX_HEAP_UNITS - SMALL && units_free(HEAP_POOL_UPLOAD) == RSX_HEAP_UNITS / 2u - SMALL);
    REQUIRE(!s_heap_pool.waited);
    for (u32 i = 0; i < SMALL; i++) expect(&tile[i], SIDE, rb);
    for (u32 i = 0; i < SMALL; i += 2) drop(&tile[i]);
    REQUIRE(units_free(HEAP_POOL_TEXTURE) == RSX_HEAP_UNITS - SMALL / 2 && units_free(HEAP_POOL_UPLOAD) == RSX_HEAP_UNITS / 2u - SMALL / 2);
    open_list(); for (u32 i = 0; i < SMALL; i += 2) tile[i] = make(200 + i, SIDE, 1); run_list();
    REQUIRE(units_free(HEAP_POOL_TEXTURE) == RSX_HEAP_UNITS - SMALL && s_heap_pool.count[HEAP_POOL_TEXTURE] == 1);
    for (u32 i = 0; i < SMALL; i++) expect(&tile[i], SIDE, rb);

    /* 3. More than one heap. The worker had each next one ready. */
    for (u32 i = 0; i < BIG; i++) { open_list(); wide[i] = make(300 + i, 512, 1); run_list(); unused_heaps(); }
    REQUIRE(s_heap_pool.count[HEAP_POOL_TEXTURE] == 2 && s_heap_pool.count[HEAP_POOL_UPLOAD] == 3 && !s_heap_pool.waited);
    for (u32 i = 0; i < BIG; i++) expect(&wide[i], 512, rb);
    for (u32 i = 0; i < SMALL; i++) expect(&tile[i], SIDE, rb);
    for (u32 i = 0; i < BIG; i++) drop(&wide[i]);
    for (u32 i = 0; i < SMALL; i++) drop(&tile[i]);
    empty(HEAP_POOL_TEXTURE); empty(HEAP_POOL_UPLOAD);

    targets();
    own_memory();
    rb->lpVtbl->Release(rb);
    for (int k = 0; k < HEAP_POOL_CLASSES; k++) empty(k);
    printf("placed=%llu committed=%llu heaps=%u+%u+%u+%u\n", (unsigned long long)s_heap_pool.placed, (unsigned long long)s_heap_pool.committed,
           s_heap_pool.count[0], s_heap_pool.count[1], s_heap_pool.count[2], s_heap_pool.count[3]);
    heap_pool_shutdown();
    REQUIRE(!s_heap_pool.on && !s_heap_pool.worker && !s_heap_pool.count[0]);

    if (info) {
        const u64 n = info->lpVtbl->GetNumStoredMessagesAllowedByRetrievalFilter(info); u32 bad = 0;
        for (u64 i = 0; i < n; i++) {
            SIZE_T size = 0; HR(info->lpVtbl->GetMessage(info, i, NULL, &size));
            D3D12_MESSAGE* m = (D3D12_MESSAGE*)malloc(size); REQUIRE(m); HR(info->lpVtbl->GetMessage(info, i, m, &size));
            /* targets() clears to ones on purpose, which is not the value of the creation */
            if (m->Severity <= D3D12_MESSAGE_SEVERITY_WARNING && m->ID != D3D12_MESSAGE_ID_CLEARRENDERTARGETVIEW_MISMATCHINGCLEARVALUE) { bad++; printf("D3D12 validation severity=%d id=%d: %s\n", (int)m->Severity, (int)m->ID, m->pDescription); }
            free(m);
        }
        REQUIRE(!bad); info->lpVtbl->Release(info);
        printf("D3D12 validation: %llu messages, no other warning\n", (unsigned long long)n);
    } else printf("D3D12 validation: no debug layer on this machine\n");
    s_d3d.fence->lpVtbl->Release(s_d3d.fence); s_d3d.cmd_list->lpVtbl->Release(s_d3d.cmd_list);
    s_d3d.allocator->lpVtbl->Release(s_d3d.allocator); s_d3d.queue->lpVtbl->Release(s_d3d.queue);
    REQUIRE(s_d3d.device->lpVtbl->Release(s_d3d.device) == 0);   /* no resource and no heap is left */
    printf("PASS heap pool on %s\n", warp ? "WARP" : "the graphics card");
    return 0;
}
