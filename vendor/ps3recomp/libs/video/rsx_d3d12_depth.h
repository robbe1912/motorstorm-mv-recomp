/* ps3recomp - Address-keyed D24S8 attachments for the D3D12 backend. */
#ifndef PS3RECOMP_RSX_D3D12_DEPTH_H
#define PS3RECOMP_RSX_D3D12_DEPTH_H

#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <windows.h>
#include <d3d12.h>
#include "rsx_res_scale.h"

#define RSX_D3D12_DEPTH_CAPACITY 128

typedef struct rsx_d3d12_depth_surface {
    ID3D12Resource* resource;
    uint32_t offset, width, height;   /* in pixels of the title */
    rsx_res_scale scale;              /* pixels of the resource per pixel of the title */
    int initialized;
} rsx_d3d12_depth_surface;

typedef struct rsx_d3d12_depth_cache {
    rsx_d3d12_depth_surface surfaces[RSX_D3D12_DEPTH_CAPACITY];
    uint32_t count;
} rsx_d3d12_depth_cache;

/* A color-only operation must not allocate or initialize a zeta attachment.
 * Draws need it for either test, even if writes are masked off. Clears use
 * their explicit Z/S bits independently of the current test enables. */
static int rsx_d3d12_depth_required(int is_clear, uint32_t clear_flags,
    uint32_t depth_stencil_key)
{
    return is_clear ? (clear_flags & 3u) != 0 :
        (depth_stencil_key & ((1u << 0) | (1u << 5))) != 0;
}

/* Slot zero belongs to the legacy attachment. Guest surfaces use slots 1..128. */
static D3D12_CPU_DESCRIPTOR_HANDLE rsx_d3d12_depth_handle(
    ID3D12DescriptorHeap* heap, uint32_t step, uint32_t slot)
{
    D3D12_CPU_DESCRIPTOR_HANDLE handle;
    heap->lpVtbl->GetCPUDescriptorHandleForHeapStart(heap, &handle);
    handle.ptr += (SIZE_T)step * slot;
    return handle;
}

/* Call before recording commands, after all earlier GPU work completes.
 * The caller prepares every draw first. A later size request in that batch
 * can then grow a surface without discarding commands or changing its slot.
 * width and height are pixels of the title. A surface has one scale: a request
 * with another one makes it again, without its contents, in the size asked for. */
/* 1 when rsx_d3d12_depth_prepare_scaled will release the surface at `offset`,
 * because it is smaller than the size asked for or has another scale. Keep the
 * test the same as there. */
static int rsx_d3d12_depth_replaces(const rsx_d3d12_depth_cache* cache, uint32_t offset,
                                    uint32_t width, uint32_t height, rsx_res_scale scale)
{
    for (uint32_t index = 0; index < cache->count; ++index) {
        if (cache->surfaces[index].offset != offset) continue;
        return cache->surfaces[index].resource &&
            (cache->surfaces[index].width < width || cache->surfaces[index].height < height ||
             !rsx_res_scale_same(cache->surfaces[index].scale, scale));
    }
    return 0;
}

static HRESULT rsx_d3d12_depth_prepare_scaled(rsx_d3d12_depth_cache* cache,
    ID3D12Device* device, ID3D12DescriptorHeap* heap, uint32_t step,
    uint32_t offset, uint32_t width, uint32_t height, rsx_res_scale scale, uint32_t* out_slot)
{
    uint32_t index;
    rsx_d3d12_depth_surface* surface;
    D3D12_HEAP_PROPERTIES properties = {0};
    D3D12_RESOURCE_DESC description = {0};
    D3D12_DEPTH_STENCIL_VIEW_DESC view = {0};
    D3D12_CLEAR_VALUE clear = {0};
    ID3D12Resource* resource = NULL;
    D3D12_CPU_DESCRIPTOR_HANDLE handle;
    HRESULT result;
    if (!width || !height) return E_INVALIDARG;
    for (index = 0; index < cache->count; ++index)
        if (cache->surfaces[index].offset == offset) break;
    if (index == RSX_D3D12_DEPTH_CAPACITY) {
        fprintf(stderr, "[D3D12DEPTH] cache capacity offset=%08X size=%ux%u count=%u capacity=%u\n",
            offset, width, height, cache->count, RSX_D3D12_DEPTH_CAPACITY);
        return E_OUTOFMEMORY;
    }
    surface = &cache->surfaces[index];
    *out_slot = index + 1;
    if (surface->resource && surface->width >= width && surface->height >= height &&
        rsx_res_scale_same(surface->scale, scale))
        return S_OK;
    if (surface->resource && !rsx_res_scale_same(surface->scale, scale)) {
        static unsigned changes;
        if (changes++ < 8)
            fprintf(stderr, "[D3D12DEPTH] offset=%08X %ux%u: scale %.4gx%.4g becomes %.4gx%.4g\n", offset, surface->width, surface->height,
                rsx_res_scale_factor(surface->scale.x), rsx_res_scale_factor(surface->scale.y),
                rsx_res_scale_factor(scale.x), rsx_res_scale_factor(scale.y));
        surface->width = surface->height = 0;   /* a large scale of a roomy surface would pass the limits of D3D12 */
    }
    if (surface->width > width) width = surface->width;
    if (surface->height > height) height = surface->height;
    properties.Type = D3D12_HEAP_TYPE_DEFAULT;
    description.Dimension = D3D12_RESOURCE_DIMENSION_TEXTURE2D;
    description.Width = rsx_res_scale_px(scale.x, width);
    description.Height = rsx_res_scale_px(scale.y, height);
    description.DepthOrArraySize = 1;
    description.MipLevels = 1;
    /* Typeless so the attachment can also be read as R24_UNORM_X8 (native
     * depth textures); the DSV and clear value name the typed format. */
    description.Format = DXGI_FORMAT_R24G8_TYPELESS;
    description.SampleDesc.Count = 1;
    description.Flags = D3D12_RESOURCE_FLAG_ALLOW_DEPTH_STENCIL;
    clear.Format = DXGI_FORMAT_D24_UNORM_S8_UINT;
    clear.DepthStencil.Depth = 1.0f;
    result = device->lpVtbl->CreateCommittedResource(device, &properties,
        D3D12_HEAP_FLAG_NONE, &description, D3D12_RESOURCE_STATE_DEPTH_WRITE,
        &clear, &IID_ID3D12Resource, (void**)&resource);
    if (FAILED(result)) {
        fprintf(stderr, "[D3D12DEPTH] CreateCommittedResource offset=%08X size=%ux%u count=%u slot=%u HRESULT=%08X\n",
            offset, width, height, cache->count, *out_slot, (unsigned)result);
        return result;
    }
    view.Format = DXGI_FORMAT_D24_UNORM_S8_UINT;
    view.ViewDimension = D3D12_DSV_DIMENSION_TEXTURE2D;
    handle = rsx_d3d12_depth_handle(heap, step, *out_slot);
    device->lpVtbl->CreateDepthStencilView(device, resource, &view, handle);
    if (surface->resource) surface->resource->lpVtbl->Release(surface->resource);
    surface->resource = resource;
    surface->offset = offset;
    surface->width = width;
    surface->height = height;
    surface->scale = scale;
    surface->initialized = 0;
    if (index == cache->count) ++cache->count;
    return S_OK;
}

static HRESULT rsx_d3d12_depth_prepare(rsx_d3d12_depth_cache* cache,
    ID3D12Device* device, ID3D12DescriptorHeap* heap, uint32_t step,
    uint32_t offset, uint32_t width, uint32_t height, uint32_t* out_slot)
{
    return rsx_d3d12_depth_prepare_scaled(cache, device, heap, step, offset, width, height,
                                          rsx_res_scale_one(), out_slot);
}

static void rsx_d3d12_depth_release(rsx_d3d12_depth_cache* cache)
{
    uint32_t index;
    for (index = 0; index < cache->count; ++index)
        cache->surfaces[index].resource->lpVtbl->Release(cache->surfaces[index].resource);
    memset(cache, 0, sizeof(*cache));
}

#endif
