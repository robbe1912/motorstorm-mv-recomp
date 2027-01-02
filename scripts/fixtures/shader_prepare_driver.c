/* Each program of the background workers goes to the driver once (rsx_shader_prepare_driver.h): the real headers, FXC
 * and the disk cache, a D3D12 device on the software adapter that records every pipeline, authored microcode. */
#define COBJMACROS
#include <windows.h>
#include <d3d12.h>
#include <dxgi1_4.h>
#include <d3dcompiler.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "rsx_fp_decompiler.h"
#include "rsx_d3d12_guest_sampler.h"

static volatile LONG compiles;
static HRESULT authored_compile(LPCVOID source,SIZE_T bytes,LPCSTR name,const D3D_SHADER_MACRO* defines,
 ID3DInclude* include,LPCSTR entry,LPCSTR target,UINT flags1,UINT flags2,ID3DBlob** code,ID3DBlob** error)
{ InterlockedIncrement(&compiles);return D3DCompile(source,bytes,name,defines,include,entry,target,flags1,flags2,code,error); }
#define D3DCompile authored_compile
#include "rsx_shader_prepare_backend.h"
#include "rsx_shader_prepare_driver.h"
#undef D3DCompile
static int compact=1;static int vp_compact_on(void){return compact;}
#define CHECK(x) do{if(!(x)){fprintf(stderr,"FAIL driver line=%d %s\n",__LINE__,#x);exit(1);}}while(0)

/* The pipelines that the device was asked for. */
typedef struct {unsigned char given[32];int vertex;u32 inputs;DWORD thread;HRESULT hr;} Asked;
static Asked asked[256];static volatile LONG asked_count;static ID3D12RootSignature* root;
static HRESULT (STDMETHODCALLTYPE *real_create)(ID3D12Device*,const D3D12_GRAPHICS_PIPELINE_STATE_DESC*,REFIID,void**);
static HANDLE entered,release_driver;static volatile LONG hold,refuse;
static HRESULT STDMETHODCALLTYPE create(ID3D12Device* device,const D3D12_GRAPHICS_PIPELINE_STATE_DESC* d,REFIID iid,void** out)
{
 const LONG n=InterlockedIncrement(&asked_count)-1;CHECK(n<256);Asked* a=&asked[n];
 CHECK(d->pRootSignature==root && d->SampleMask==UINT_MAX && d->PrimitiveTopologyType==D3D12_PRIMITIVE_TOPOLOGY_TYPE_TRIANGLE);
 /* The authored partner is the program of the other stage. */
 a->vertex=d->PS.pShaderBytecode==s_driver_prepare.fragment->lpVtbl->GetBufferPointer(s_driver_prepare.fragment);
 if(!a->vertex)CHECK(d->VS.pShaderBytecode==s_driver_prepare.vertex->lpVtbl->GetBufferPointer(s_driver_prepare.vertex));
 const D3D12_SHADER_BYTECODE* given=a->vertex?&d->VS:&d->PS;CHECK(rsx_shader_digest(given->pShaderBytecode,given->BytecodeLength,a->given));
 for(UINT i=0;i<d->InputLayout.NumElements;i++){
  const D3D12_INPUT_ELEMENT_DESC* e=&d->InputLayout.pInputElementDescs[i];
  CHECK(!strcmp(e->SemanticName,"ATTR") && e->Format==DXGI_FORMAT_R32G32B32A32_FLOAT && e->AlignedByteOffset==16u*i);a->inputs|=1u<<e->SemanticIndex;
 }
 a->thread=GetCurrentThreadId();
 if(hold){SetEvent(entered);WaitForSingleObject(release_driver,10000);}
 a->hr=refuse?E_OUTOFMEMORY:real_create(device,d,iid,out);return a->hr;
}
static ID3D12Device* software_device(void)
{
 IDXGIFactory4* factory=NULL;IDXGIAdapter* adapter=NULL;ID3D12Device* device=NULL;
 CHECK(SUCCEEDED(CreateDXGIFactory2(0,&IID_IDXGIFactory4,(void**)&factory)));
 CHECK(SUCCEEDED(IDXGIFactory4_EnumWarpAdapter(factory,&IID_IDXGIAdapter,(void**)&adapter)));
 CHECK(SUCCEEDED(D3D12CreateDevice((IUnknown*)adapter,D3D_FEATURE_LEVEL_11_0,&IID_ID3D12Device,(void**)&device)));
 IDXGIAdapter_Release(adapter);IDXGIFactory4_Release(factory);
 static ID3D12DeviceVtbl table;table=*device->lpVtbl;real_create=table.CreateGraphicsPipelineState;table.CreateGraphicsPipelineState=create;device->lpVtbl=&table;
 return device;
}
/* The root signature of the draws: constants of both stages, a table of 16 textures, one of 16 samplers. */
static ID3D12RootSignature* draws_root(ID3D12Device* device)
{
 D3D12_DESCRIPTOR_RANGE textures={D3D12_DESCRIPTOR_RANGE_TYPE_SRV,16,0,0,D3D12_DESCRIPTOR_RANGE_OFFSET_APPEND},
                        samplers={D3D12_DESCRIPTOR_RANGE_TYPE_SAMPLER,16,0,0,D3D12_DESCRIPTOR_RANGE_OFFSET_APPEND};
 D3D12_ROOT_PARAMETER p[4];memset(p,0,sizeof p);
 p[0].ParameterType=p[2].ParameterType=D3D12_ROOT_PARAMETER_TYPE_CBV;p[2].Descriptor.ShaderRegister=1;
 p[1].ParameterType=p[3].ParameterType=D3D12_ROOT_PARAMETER_TYPE_DESCRIPTOR_TABLE;p[1].DescriptorTable.NumDescriptorRanges=p[3].DescriptorTable.NumDescriptorRanges=1;
 p[1].DescriptorTable.pDescriptorRanges=&textures;p[3].DescriptorTable.pDescriptorRanges=&samplers;
 D3D12_ROOT_SIGNATURE_DESC d={4,p,0,NULL,D3D12_ROOT_SIGNATURE_FLAG_ALLOW_INPUT_ASSEMBLER_INPUT_LAYOUT};
 ID3DBlob *text=NULL,*error=NULL;ID3D12RootSignature* r=NULL;CHECK(SUCCEEDED(D3D12SerializeRootSignature(&d,D3D_ROOT_SIGNATURE_VERSION_1,&text,&error)));
 CHECK(SUCCEEDED(device->lpVtbl->CreateRootSignature(device,0,text->lpVtbl->GetBufferPointer(text),text->lpVtbl->GetBufferSize(text),&IID_ID3D12RootSignature,(void**)&r)));
 text->lpVtbl->Release(text);return r;
}
static ULONG references(IUnknown* u){u->lpVtbl->AddRef(u);return u->lpVtbl->Release(u);}

static u8 code[4096];
static void fragment_word(u8*p,u32 w){w=(w<<16)|(w>>16);p[0]=(u8)(w>>24);p[1]=(u8)(w>>16);p[2]=(u8)(w>>8);p[3]=(u8)w;}
/* One MOV for each register of `half`: from the input `source`, or from a read of texture `unit`. */
static u32 fragment(const unsigned* half,unsigned count,unsigned source,int unit)
{
 u32 off=0;memset(code,0,sizeof code);
 if(unit>=0){fragment_word(code,0x17001E28u|((u32)unit<<17)|(4u<<13));   /* into R20 */fragment_word(code+4,1u|0x1C9DC000u);off=16;}
 for(unsigned i=0;i<count;i++,off+=16){
  fragment_word(code+off,0x01001E80u|source<<13|half[i]<<1|(i+1==count));fragment_word(code+off+4,(unit>=0?20u<<2:1u)|0x1C9DC000u);
 }
 return off;
}
static void vertex_word(u8*p,u32 w){p[0]=(u8)(w>>24);p[1]=(u8)(w>>16);p[2]=(u8)(w>>8);p[3]=(u8)w;}
/* MOV o0,v[input] for each input of the mask. */
static u32 vertex(u32 inputs)
{
 u32 off=0;memset(code,0,sizeof code);
 for(u32 i=0;i<16;i++){
  if(!((inputs>>i)&1u))continue;
  vertex_word(code+off,0x401F9C6Cu);vertex_word(code+off+4,0x0040000Du|i<<8);vertex_word(code+off+8,0x8106C083u);vertex_word(code+off+12,0x6041FF80u);off+=16;
 }
 code[off-1]|=1;return off;
}
static void drain(unsigned programs)
{
 for(int i=0;i<4000;i++){
  EnterCriticalSection(&s_shader_prepare.lock);unsigned n=s_shader_prepare.driver_programs+s_shader_prepare.driver_failed;LeaveCriticalSection(&s_shader_prepare.lock);
  if(n>=programs)return;
  Sleep(5);
 }
 CHECK(!"the workers finish");
}
int main(int argc,char** argv)
{
 CHECK(argc==3);const int first=!strcmp(argv[2],"first"),off=!strcmp(argv[2],"off"),none=!strcmp(argv[2],"no-prepare");
 CHECK(SetEnvironmentVariableA("RSX_SHADER_DISK_CACHE",argv[1]));
 CHECK(!_putenv_s("RSX_FP_DEPTH_EXPORT","1"));
 CHECK(!_putenv_s("RSX_SHADER_PREPARE",none?"":"1") && !_putenv_s("RSX_SHADER_PREPARE_DRIVER",off?"0":""));
 entered=CreateEventA(NULL,FALSE,FALSE,NULL);release_driver=CreateEventA(NULL,FALSE,FALSE,NULL);
 ID3D12Device* device=software_device();root=draws_root(device);const ULONG device_references=references((IUnknown*)device),root_references=references((IUnknown*)root);
 static const unsigned targets[4]={0,4,6,8};static const rsx_shader_prepare_depth shadow={13,64,64,128,128};
 u32 bytes=fragment(targets,1,1,-1);
 driver_prepare_start(device,root);driver_prepare_start(device,root);                 /* the second call does nothing */
 if(off || none){
  CHECK(!s_driver_prepare.device && references((IUnknown*)device)==device_references);
  CHECK(rsx_shader_prepare_fragment(code,bytes,0x400u,0,NULL)==off);
  for(int i=0;off && i<4000 && s_shader_prepare.cached+s_shader_prepare.compiled==0;i++)Sleep(5);
  shader_prepare_finish();driver_prepare_finish();CHECK(!asked_count && !s_shader_prepare.driver_programs);
  printf("PASS shader prepare driver %s\n",argv[2]);return 0;
 }
 CHECK(references((IUnknown*)device)==device_references+1 && references((IUnknown*)root)==root_references+1);
 unsigned n=0;
 CHECK(rsx_shader_prepare_fragment(code,bytes,0x400u,0,NULL));n++;                    /* one target */
 bytes=fragment(targets,2,2,-1);CHECK(rsx_shader_prepare_fragment(code,bytes,0x400u,0,NULL));n++;
 bytes=fragment(targets,4,4,-1);CHECK(rsx_shader_prepare_fragment(code,bytes,0x400u,0,NULL));n++;
 bytes=fragment(targets,1,1,-1);CHECK(rsx_shader_prepare_fragment(code,bytes,0x40Eu,0,NULL));n++;   /* a depth of its own */
 bytes=fragment(targets,1,14,-1);CHECK(rsx_shader_prepare_fragment(code,bytes,0x400u,0,NULL));n++;  /* the side of the triangle */
 bytes=fragment(targets,1,4,3);CHECK(rsx_shader_prepare_fragment(code,bytes,0x400u,0,NULL));n++;    /* textures: flat, cube, volume, shadow map */
 CHECK(rsx_shader_prepare_fragment(code,bytes,0x400u,1u<<3,NULL));n++;
 CHECK(rsx_shader_prepare_fragment(code,bytes,0x400u,1u<<19,NULL));n++;
 bytes=fragment(targets,1,4,13);CHECK(rsx_shader_prepare_fragment(code,bytes,0x400u,0,&shadow));n++;
 const unsigned fragments=n;
 static const u32 masks[]={1u,0x109u,0x8000u,0xFFFFu,0x70Du};
 for(unsigned i=0;i<5;i++){bytes=vertex(masks[i]);CHECK(rsx_shader_prepare_vertex(code,bytes,0));n++;}
 drain(n);CHECK(s_shader_prepare.driver_programs==n && !s_shader_prepare.driver_failed && !s_shader_prepare.failed && asked_count==(LONG)n);
 /* The first start compiles them and the two partners, a later one the partners only; the driver gets all of them both times. */
 CHECK(compiles==(LONG)(first?n+2:2));CHECK(s_shader_prepare.cached==(first?0:n));
 unsigned found[5]={0},of_fragments=0;
 for(unsigned i=0;i<n;i++){
  CHECK(asked[i].hr==S_OK && asked[i].thread!=GetCurrentThreadId());
  for(unsigned k=0;k<i;k++)CHECK(memcmp(asked[k].given,asked[i].given,32));           /* each program once */
  if(!asked[i].vertex){of_fragments++;continue;}
  for(unsigned k=0;k<5;k++)found[k]+=asked[i].inputs==masks[k];
 }
 CHECK(of_fragments==fragments);for(unsigned k=0;k<5;k++)CHECK(found[k]==1);
 /* While the driver works on a program, the renderer can already read it from the disk cache. */
 hold=1;bytes=vertex(0x31u);CHECK(rsx_shader_prepare_vertex(code,bytes,0));n++;CHECK(WaitForSingleObject(entered,10000)==WAIT_OBJECT_0);
 for(unsigned i=0;i<s_shader_prepare.count;i++)CHECK(!s_shader_prepare.compiling[i]);
 CHECK(s_shader_prepare.cached+s_shader_prepare.compiled==n && s_shader_prepare.driver_programs==n-1);
 hold=0;SetEvent(release_driver);drain(n);
 /* A refusal of the driver changes nothing else. */
 refuse=1;bytes=vertex(0x32u);CHECK(rsx_shader_prepare_vertex(code,bytes,0));n++;drain(n);refuse=0;
 CHECK(s_shader_prepare.driver_failed==1 && s_shader_prepare.cached+s_shader_prepare.compiled==n);
 shader_prepare_finish();CHECK(s_shader_prepare_ended);driver_prepare_finish();
 CHECK(references((IUnknown*)device)==device_references && references((IUnknown*)root)==root_references);
 printf("PASS shader prepare driver %s\n",argv[2]);return 0;
}
