/* Depth export (SHADER_CONTROL 0x0E) through the production decompiler on a
 * real depth buffer: a quad at z=0.5 whose program moves f[TEX0].z = 0.25
 * into R1.z. With RSX_FP_DEPTH_EXPORT on the depth buffer must hold 0.25
 * for both colour-export widths (0x4E: R0, 0x0E: H0), and a program
 * without the bits keeps the quad's 0.5; off, every program leaves 0.5. */
#define WIN32_LEAN_AND_MEAN
#include "rsx_fp_decompiler.h"
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <d3d11.h>
#include <d3dcompiler.h>
#include <string>
#include <windows.h>
#include <wrl/client.h>
using Microsoft::WRL::ComPtr;
static void checked(HRESULT hr, const char *what) {
    if (FAILED(hr)) {
        fprintf(stderr, "%s: %08X\n", what, (unsigned)hr);
        exit(2);
    }
}
static ComPtr<ID3DBlob> compile(const std::string &text, const char *target) {
    ComPtr<ID3DBlob> code, error;
    HRESULT hr = D3DCompile(text.data(), text.size(), nullptr, nullptr, nullptr, "main", target, 0,
                            0, &code, &error);
    if (FAILED(hr) && error)
        fwrite(error->GetBufferPointer(), 1, error->GetBufferSize(), stderr);
    checked(hr, "compile");
    return code;
}
static void word(u8 *p, u32 v) {
    v = (v << 16) | (v >> 16);
    p[0] = v >> 24;
    p[1] = v >> 16;
    p[2] = v >> 8;
    p[3] = v;
}
/* MOV R1.z, f[TEX0]; MOV R0/H0, f[COL0]; END. */
static std::string program(u32 ctrl) {
    u8 code[32] = {};
    const u32 mov = 1u << 24, input = 1u, swizzle = 0xE4u << 9, exec = 7u << 18;
    const u32 half = (ctrl & 0x40u) ? 0u : (1u << 7);
    word(code, mov | (1u << 1) | (1u << 11) | (4u << 13));
    word(code + 4, input | swizzle | exec);
    word(code + 16, mov | half | (15u << 9) | (1u << 13) | 1u);
    word(code + 20, input | swizzle | exec);
    static char hlsl[65536];
    if (rsx_fp_decompile(code, sizeof code, ctrl, hlsl, sizeof hlsl) != 2) {
        fprintf(stderr, "decompile failed\n");
        exit(2);
    }
    return hlsl;
}
int main(int argc, char **argv) {
    bool hardware = false;
    for (int i = 1; i < argc; ++i)
        hardware |= !strcmp(argv[i], "--hardware");
    const char *e = getenv("RSX_FP_DEPTH_EXPORT");
    const bool on = e && *e && strcmp(e, "0") != 0;
    ComPtr<ID3D11Device> device;
    ComPtr<ID3D11DeviceContext> ctx;
    D3D_FEATURE_LEVEL level;
    checked(D3D11CreateDevice(nullptr, hardware ? D3D_DRIVER_TYPE_HARDWARE : D3D_DRIVER_TYPE_WARP,
                              nullptr, 0, nullptr, 0, D3D11_SDK_VERSION, &device, &level, &ctx),
            "device");
    /* The decompiler's PSInput, written by a full-screen triangle at z=0.5
     * with TEXCOORD0.z = 0.25. */
    auto vs_code = compile(
        "struct O { float4 position : SV_POSITION; float4 col0 : COLOR0; float4 col1 : COLOR1;"
        " float4 fog : FOG; float4 tc0:TEXCOORD0; float4 tc1:TEXCOORD1; float4 tc2:TEXCOORD2;"
        " float4 tc3:TEXCOORD3; float4 tc4:TEXCOORD4; float4 tc5:TEXCOORD5; float4 tc6:TEXCOORD6;"
        " float4 tc7:TEXCOORD7; };"
        "O main(uint i:SV_VertexID) { O o = (O)0;"
        " o.position=float4(i==2?3:-1,i==1?3:-1,0.5,1); o.col0=float4(1,0,0,1);"
        " o.tc0=float4(0,0,0.25,1); return o; }",
        "vs_5_0");
    ComPtr<ID3D11VertexShader> vs;
    checked(device->CreateVertexShader(vs_code->GetBufferPointer(), vs_code->GetBufferSize(),
                                       nullptr, &vs),
            "VS");
    D3D11_TEXTURE2D_DESC td = {};
    td.Width = td.Height = 1;
    td.MipLevels = td.ArraySize = 1;
    td.Format = DXGI_FORMAT_R32G32B32A32_FLOAT;
    td.SampleDesc.Count = 1;
    td.BindFlags = D3D11_BIND_RENDER_TARGET;
    ComPtr<ID3D11Texture2D> rt, depth, readback;
    checked(device->CreateTexture2D(&td, nullptr, &rt), "target");
    td.Format = DXGI_FORMAT_D32_FLOAT;
    td.BindFlags = D3D11_BIND_DEPTH_STENCIL;
    checked(device->CreateTexture2D(&td, nullptr, &depth), "depth");
    td.BindFlags = 0;
    td.Usage = D3D11_USAGE_STAGING;
    td.CPUAccessFlags = D3D11_CPU_ACCESS_READ;
    checked(device->CreateTexture2D(&td, nullptr, &readback), "readback");
    ComPtr<ID3D11RenderTargetView> rtv;
    checked(device->CreateRenderTargetView(rt.Get(), nullptr, &rtv), "RTV");
    ComPtr<ID3D11DepthStencilView> dsv;
    checked(device->CreateDepthStencilView(depth.Get(), nullptr, &dsv), "DSV");
    D3D11_DEPTH_STENCIL_DESC dd = {};
    dd.DepthEnable = TRUE;
    dd.DepthWriteMask = D3D11_DEPTH_WRITE_MASK_ALL;
    dd.DepthFunc = D3D11_COMPARISON_ALWAYS;
    ComPtr<ID3D11DepthStencilState> ds;
    checked(device->CreateDepthStencilState(&dd, &ds), "depth state");
    D3D11_RASTERIZER_DESC rd = {};
    rd.FillMode = D3D11_FILL_SOLID;
    rd.CullMode = D3D11_CULL_NONE;
    rd.DepthClipEnable = TRUE;
    ComPtr<ID3D11RasterizerState> raster;
    checked(device->CreateRasterizerState(&rd, &raster), "raster");
    D3D11_VIEWPORT vp = {0, 0, 1, 1, 0, 1};
    ctx->RSSetViewports(1, &vp);
    ctx->RSSetState(raster.Get());
    ctx->OMSetDepthStencilState(ds.Get(), 0);
    ctx->IASetPrimitiveTopology(D3D11_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
    ctx->VSSetShader(vs.Get(), nullptr, 0);
    ID3D11RenderTargetView *target = rtv.Get();
    ctx->OMSetRenderTargets(1, &target, dsv.Get());
    unsigned checks = 0, failures = 0;
    static const unsigned words[] = {0x4Eu, 0x0Eu, 0x40u, 0x00u};
    for (unsigned w : words) {
        auto ps_code = compile(program(w), "ps_5_0");
        ComPtr<ID3D11PixelShader> ps;
        checked(device->CreatePixelShader(ps_code->GetBufferPointer(), ps_code->GetBufferSize(),
                                          nullptr, &ps),
                "PS");
        ctx->PSSetShader(ps.Get(), nullptr, 0);
        ctx->ClearDepthStencilView(dsv.Get(), D3D11_CLEAR_DEPTH, 1.0f, 0);
        ctx->Draw(3, 0);
        ctx->CopyResource(readback.Get(), depth.Get());
        D3D11_MAPPED_SUBRESOURCE mapped;
        checked(ctx->Map(readback.Get(), 0, D3D11_MAP_READ, 0, &mapped), "map");
        float actual;
        memcpy(&actual, mapped.pData, 4);
        ctx->Unmap(readback.Get(), 0);
        const float want = (on && (w & 0x0Eu)) ? 0.25f : 0.5f;
        const bool ok = actual == want;
        ++checks;
        failures += !ok;
        printf("%s ctrl=0x%02X switch=%d depth=%g expected %g\n", ok ? "PASS" : "FAIL", w,
               on ? 1 : 0, actual, want);
    }
    printf("checks=%u failures=%u\n", checks, failures);
    return failures ? 1 : 0;
}
