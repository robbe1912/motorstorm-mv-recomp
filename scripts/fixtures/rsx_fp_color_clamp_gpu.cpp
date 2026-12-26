/* Fragment reads of COL0/COL1 clamp to 0..1 before the source modifiers; the cases
 * follow sp00nznet/ps3recomp libs/video/tests/test_color_input_metal.m (pull request 303). */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <d3d11.h>
#include <d3dcompiler.h>
#include <wrl/client.h>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <cmath>
#include <string>
#include "rsx_fp_decompiler.h"
using Microsoft::WRL::ComPtr;
static void checked(HRESULT hr,const char* what) {
    if(FAILED(hr)){fprintf(stderr,"%s: %08X\n",what,(unsigned)hr);exit(2);}
}
static ComPtr<ID3DBlob> compile(const std::string& text,const char* target) {
    ComPtr<ID3DBlob> code,error;
    HRESULT hr=D3DCompile(text.data(),text.size(),nullptr,nullptr,nullptr,"main",target,
                         0,0,&code,&error);
    if(FAILED(hr)&&error)fwrite(error->GetBufferPointer(),1,error->GetBufferSize(),stderr);
    checked(hr,"compile");return code;
}
static void word(u8* p,u32 v) {
    v=(v<<16)|(v>>16);p[0]=v>>24;p[1]=v>>16;p[2]=v>>8;p[3]=v;
}
/* One MOV, MUL or MAD of COL0, COL1, FOG or TC0 (source modifier on the first
 * operand) with an fp32 export. The four inputs all hold the test value. */
static const u32 inputs[]={1u,2u,3u,4u};
static std::string shader(unsigned input,unsigned op,unsigned modifier,bool reversed,bool legacy) {
    static const u32 opcodes[]={1u,2u,4u};
    u8 code[16]={};const u32 swz=(reversed?0x1Bu:0xE4u)<<9,exec=7u<<18;
    word(code,(opcodes[op]<<24)|(15u<<9)|(inputs[input]<<13)|1u);
    word(code+4,1u|swz|exec|(modifier?1u<<17:0)|(modifier==2?1u<<29:0));
    word(code+8,1u|swz);word(code+12,1u|swz);
    static char hlsl[65536];
    if(rsx_fp_decompile(code,sizeof code,0x40,hlsl,sizeof hlsl)!=1)exit(2);
    std::string s=hlsl;const std::string entry="float4 main(PSInput input) : SV_TARGET";
    auto at=s.find(entry);if(at==s.npos)exit(2);
    at=s.find('{',at);s.insert(at+1,"\n input.col0=test_value; input.col1=test_value;"
        " input.tc0=test_value; input.fog=test_value;\n");
    if(legacy)for(const char* name:{"input.col0","input.col1"}){    /* the text before the clamp */
        const std::string from="saturate("+std::string(name)+")";
        for(at=s.find(from);at!=s.npos;at=s.find(from,at))s.replace(at,from.size(),name);
    }
    return "cbuffer TestValues : register(b2) { float4 test_value; };\n"+s;
}
int main(int argc,char** argv) {
    bool hardware=false,legacy=false;
    for(int i=1;i<argc;++i){hardware|=!strcmp(argv[i],"--hardware");legacy|=!strcmp(argv[i],"--legacy-color");}
    ComPtr<ID3D11Device> device;ComPtr<ID3D11DeviceContext> ctx;D3D_FEATURE_LEVEL level;
    checked(D3D11CreateDevice(nullptr,hardware?D3D_DRIVER_TYPE_HARDWARE:D3D_DRIVER_TYPE_WARP,
        nullptr,0,nullptr,0,D3D11_SDK_VERSION,&device,&level,&ctx),"device");
    auto vs_code=compile("struct O { float4 p:SV_POSITION; }; O main(uint i:SV_VertexID) { O o; "
        "o.p=float4(i==2?3:-1,i==1?3:-1,0,1);return o;}","vs_5_0");
    ComPtr<ID3D11VertexShader> vs;checked(device->CreateVertexShader(vs_code->GetBufferPointer(),vs_code->GetBufferSize(),nullptr,&vs),"VS");
    D3D11_TEXTURE2D_DESC td={};td.Width=td.Height=1;td.MipLevels=td.ArraySize=1;
    td.Format=DXGI_FORMAT_R32G32B32A32_FLOAT;td.SampleDesc.Count=1;td.BindFlags=D3D11_BIND_RENDER_TARGET;
    ComPtr<ID3D11Texture2D> rt,readback;checked(device->CreateTexture2D(&td,nullptr,&rt),"target");
    td.BindFlags=0;td.Usage=D3D11_USAGE_STAGING;td.CPUAccessFlags=D3D11_CPU_ACCESS_READ;
    checked(device->CreateTexture2D(&td,nullptr,&readback),"readback");
    ComPtr<ID3D11RenderTargetView> rtv;checked(device->CreateRenderTargetView(rt.Get(),nullptr,&rtv),"RTV");
    D3D11_BUFFER_DESC bd={};bd.ByteWidth=16;bd.Usage=D3D11_USAGE_DEFAULT;bd.BindFlags=D3D11_BIND_CONSTANT_BUFFER;
    ComPtr<ID3D11Buffer> values;checked(device->CreateBuffer(&bd,nullptr,&values),"values");
    D3D11_RASTERIZER_DESC rd={};rd.FillMode=D3D11_FILL_SOLID;rd.CullMode=D3D11_CULL_NONE;rd.DepthClipEnable=TRUE;
    ComPtr<ID3D11RasterizerState> raster;checked(device->CreateRasterizerState(&rd,&raster),"raster");
    D3D11_VIEWPORT vp={0,0,1,1,0,1};ctx->RSSetViewports(1,&vp);ctx->RSSetState(raster.Get());
    ctx->IASetPrimitiveTopology(D3D11_PRIMITIVE_TOPOLOGY_TRIANGLELIST);ctx->VSSetShader(vs.Get(),nullptr,0);
    ID3D11RenderTargetView* target=rtv.Get();ctx->OMSetRenderTargets(1,&target,nullptr);
    ID3D11Buffer* cb=values.Get();ctx->PSSetConstantBuffers(2,1,&cb);
    const float cases[][4]={{-2,.25f,1.25f,-128},{0,.75f,1,2},{2,2,2,2},{-.25f,-.5f,-.75f,-1}};
    unsigned checks=0,failures=0;
    for(unsigned input=0;input<4;++input)for(unsigned op=0;op<3;++op)for(unsigned modifier=0;modifier<3;++modifier)for(unsigned rev=0;rev<2;++rev){
        auto ps_code=compile(shader(input,op,modifier,rev!=0,legacy),"ps_5_0");
        ComPtr<ID3D11PixelShader> ps;checked(device->CreatePixelShader(ps_code->GetBufferPointer(),ps_code->GetBufferSize(),nullptr,&ps),"PS");ctx->PSSetShader(ps.Get(),nullptr,0);
        for(const auto& value:cases){
            ctx->UpdateSubresource(values.Get(),0,nullptr,value,0,0);
            ctx->Draw(3,0);ctx->CopyResource(readback.Get(),rt.Get());D3D11_MAPPED_SUBRESOURCE mapped;
            checked(ctx->Map(readback.Get(),0,D3D11_MAP_READ,0,&mapped),"map");float actual[4];memcpy(actual,mapped.pData,16);ctx->Unmap(readback.Get(),0);
            bool ok=true;
            for(unsigned lane=0;lane<4;++lane){
                float base=value[rev?3-lane:lane];if(input<2)base=fminf(1.f,fmaxf(0.f,base));
                float want=modifier==2?-fabsf(base):modifier?-base:base;
                if(op)want*=base;
                if(op==2)want+=base;
                ok&=fabsf(actual[lane]-want)<1e-5f*(1.f+fabsf(want));
            }
            ++checks;if(!ok){++failures;printf("FAIL input=%u op=%u modifier=%u reversed=%u value=%g,%g,%g,%g actual=%g,%g,%g,%g\n",
                inputs[input],op,modifier,rev,value[0],value[1],value[2],value[3],actual[0],actual[1],actual[2],actual[3]);}
        }
    }
    printf("checks=%u failures=%u\n",checks,failures);return failures?1:0;
}
