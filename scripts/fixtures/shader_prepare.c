/* Actual background preparation of loaded fragment and vertex programs with real FXC and
 * the real disk cache. Authored microcode only; no graphics device. */
#include <windows.h>
#include <d3dcompiler.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <d3d12.h>
#include "rsx_fp_decompiler.h"
#include "rsx_d3d12_guest_sampler.h"

static size_t text_limit=1u<<20;
#define RSX_FP_TEXT_ENTRIES 8u
#define RSX_FP_TEXT_BYTES text_limit
static DWORD owner_thread;static volatile LONG worker_compiles,owner_compiles;
static HANDLE entered,release_worker;static volatile LONG hold;
static HRESULT authored_compile(LPCVOID source,SIZE_T bytes,LPCSTR name,const D3D_SHADER_MACRO* defines,
 ID3DInclude* include,LPCSTR entry,LPCSTR target,UINT flags1,UINT flags2,ID3DBlob** code,ID3DBlob** error)
{
 if(GetCurrentThreadId()==owner_thread)InterlockedIncrement(&owner_compiles);
 else{
  InterlockedIncrement(&worker_compiles);
  if(hold){SetEvent(entered);WaitForSingleObject(release_worker,10000);}
 }
 return D3DCompile(source,bytes,name,defines,include,entry,target,flags1,flags2,code,error);
}
#define D3DCompile authored_compile
#include "rsx_shader_prepare_backend.h"
#include "rsx_shader_bytecode_backend.h"
#undef D3DCompile

#define CHECK(x) do{if(!(x)){fprintf(stderr,"FAIL prepare line=%d %s\n",__LINE__,#x);exit(1);}}while(0)
static u8 code[4096];
static void word(u8*p,u32 w){w=(w<<16)|(w>>16);p[0]=(u8)(w>>24);p[1]=(u8)(w>>16);p[2]=(u8)(w>>8);p[3]=(u8)w;}
static u32 program(unsigned instructions,int constant,int value)
{
 memset(code,0,sizeof code);u32 off=0;
 for(unsigned i=0;i<instructions;i++){
  word(code+off,0x01001E00u|(i+1==instructions));
  word(code+off+4,(constant?2u:1u)|0x1C9DC000u);
  word(code+off+8,0);word(code+off+12,0);off+=16;
  if(constant){memset(code+off,value,16);off+=16;}
 }
 return off;
}
static int compact;static int vp_compact_on(void){return compact;}
static char text[262144];static rsx_fp_constant_block block;
static const char* renderer_text(void)
{ u32 n=0;CHECK(rsx_fp_decompile_buffered_ex(code,sizeof code,0x440u,0,text,sizeof text,&n,&block)>0);return text; }
/* One texture read of `unit` with the first texture coordinates. */
static u32 sampler(unsigned unit)
{
 memset(code,0,sizeof code);word(code,0x17000000u|(unit<<17)|(4u<<13)|0x1E01u);
 word(code+4,1u|0x1C9DC000u);word(code+8,0);word(code+12,0);return 16;
}
static const rsx_shader_prepare_depth shadow={13,64,64,128,128};
static const char* typed_text(u32 cube,const rsx_depth_sample_view* view)
{
 u32 n=0;int k=view?rsx_fp_decompile_buffered_native_depth(code,sizeof code,0x440u,cube,view,text,sizeof text,&n,&block)
                   :rsx_fp_decompile_buffered_ex(code,sizeof code,0x440u,cube,text,sizeof text,&n,&block);
 CHECK(k>0);CHECK(strstr(text,view?"SampleCmpLevelZero":"TextureCube"));return text;
}
static void drain(unsigned done)
{
 for(int i=0;i<2000;i++){
  EnterCriticalSection(&s_shader_prepare.lock);
  unsigned n=s_shader_prepare.cached+s_shader_prepare.compiled+s_shader_prepare.failed;
  LeaveCriticalSection(&s_shader_prepare.lock);
  if(n>=done)return;
  Sleep(5);
 }
 CHECK(!"the workers finish");
}
static DWORD WINAPI let_go(LPVOID arg){(void)arg;Sleep(200);SetEvent(release_worker);return 0;}
/* Guest words of a vertex program: MOV o0,v[input]; more moves; an optional
 * branch to the last instruction, linked for a store slot. */
static u8 vertex_code[4096];
static void vertex_word(u8*p,u32 w){p[0]=(u8)(w>>24);p[1]=(u8)(w>>16);p[2]=(u8)(w>>8);p[3]=(u8)w;}
static u32 vertex_program(unsigned instructions,unsigned input,int branch,u32 slot)
{
 memset(vertex_code,0,sizeof vertex_code);
 for(unsigned i=0;i<instructions;i++){
  u8* p=vertex_code+16*i;u32 to=slot+instructions-1;
  if(branch && !i){
   vertex_word(p,0x401F9C6Cu|((to>>9)&1u)<<23);vertex_word(p+4,0x09u<<27);
   vertex_word(p+8,(to>>3)&0x3Fu);vertex_word(p+12,(to&7u)<<29);continue;
  }
  vertex_word(p,0x401F9C6Cu);vertex_word(p+4,0x0040000Du|input<<8);
  vertex_word(p+8,0x8106C083u);vertex_word(p+12,0x6041FF80u|(i+1==instructions));
 }
 return instructions*16;
}
/* What the renderer translates: little-endian words from the start slot of its store. */
static const char* vertex_text(u32 slot,u32* mask)
{
 static u8 store[8192+4096];memset(store,0xA5,sizeof store);
 for(u32 i=0;i<4096 && slot*16+i<8192;i+=4)for(u32 k=0;k<4;k++)store[slot*16+i+k]=vertex_code[i+3-k];
 u32 n=rsx_vp_program_extent_instrs(store+slot*16,8192-slot*16,slot);CHECK(n);
 CHECK(vp_renderer_text(store+slot*16,n*16,slot,text,sizeof text,mask)>0);return text;
}
static void owner_gets_vertex(const char* source,int compiles)
{
 ID3DBlob *blob=NULL,*error=NULL,*direct=NULL;LONG before=owner_compiles;char* kept=NULL;
 CHECK(SUCCEEDED(shader_compile_vs(source,&blob,&error,&kept)) && blob);
 CHECK(owner_compiles-before==compiles);CHECK(compiles?!kept:(kept && !strcmp(kept,source)));shader_forget_vs_source(kept);
 CHECK(SUCCEEDED(D3DCompile(source,strlen(source),"guest_vp2",NULL,NULL,"main","vs_5_0",0,0,&direct,&error)));
 CHECK(blob->lpVtbl->GetBufferSize(blob)==direct->lpVtbl->GetBufferSize(direct));
 CHECK(!memcmp(blob->lpVtbl->GetBufferPointer(blob),direct->lpVtbl->GetBufferPointer(direct),direct->lpVtbl->GetBufferSize(direct)));
 blob->lpVtbl->Release(blob);direct->lpVtbl->Release(direct);
}
static void vertex_programs(void)
{
 u32 mask;unsigned done=s_shader_prepare.cached+s_shader_prepare.compiled+s_shader_prepare.failed;
 u32 bytes=vertex_program(3,2,0,0);
 CHECK(rsx_shader_prepare_vertex(vertex_code,bytes,0));CHECK(!rsx_shader_prepare_vertex(vertex_code,bytes,0));
 drain(++done);owner_gets_vertex(vertex_text(0,&mask),0);CHECK(mask==0xFFFFu);
 /* Another input is another program. A program that was not handed over compiles as before. */
 vertex_program(3,5,0,0);owner_gets_vertex(vertex_text(0,&mask),1);
 /* A branch counts from the slot the program is linked for. */
 bytes=vertex_program(5,3,1,40);CHECK(rsx_shader_prepare_vertex(vertex_code,bytes,40));drain(++done);
 CHECK(strstr(vertex_text(40,&mask),"_pc"));owner_gets_vertex(text,0);
 {char* moved=_strdup(text);CHECK(moved);vertex_program(5,3,1,0);CHECK(!strcmp(moved,vertex_text(0,&mask)));free(moved);}
 /* The bytes after the end instruction are not part of the program. */
 bytes=vertex_program(4,6,0,0);CHECK(rsx_shader_prepare_vertex(vertex_code,bytes+64,0));
 CHECK(!rsx_shader_prepare_vertex(vertex_code,bytes,0));drain(++done);owner_gets_vertex(vertex_text(0,&mask),0);
 /* Compact inputs give another text; both sides follow the same switch. */
 compact=1;bytes=vertex_program(4,7,0,0);CHECK(rsx_shader_prepare_vertex(vertex_code,bytes,0));drain(++done);
 owner_gets_vertex(vertex_text(0,&mask),0);CHECK(mask==1u<<7);compact=0;
 /* The renderer needs a program while a worker compiles it: one compile in all. */
 unsigned waits=s_shader_prepare.waits;bytes=vertex_program(6,1,0,0);hold=1;
 CHECK(rsx_shader_prepare_vertex(vertex_code,bytes,0));CHECK(WaitForSingleObject(entered,10000)==WAIT_OBJECT_0);
 HANDLE t=CreateThread(NULL,0,let_go,NULL,0,NULL);
 owner_gets_vertex(vertex_text(0,&mask),0);CHECK(s_shader_prepare.waits==waits+1);
 WaitForSingleObject(t,INFINITE);CloseHandle(t);hold=0;
 /* Many at once on several threads, each with its own translation. */
 for(unsigned i=8;i<40;i++){bytes=vertex_program(i,i&15u,1,i);CHECK(rsx_shader_prepare_vertex(vertex_code,bytes,i));}
 drain(done+33);CHECK(!s_shader_prepare.failed);
 for(unsigned i=8;i<40;i++){vertex_program(i,i&15u,1,i);owner_gets_vertex(vertex_text(i,&mask),0);}
 /* Refusals: no bytes, no such slot, no end instruction. */
 bytes=vertex_program(9,1,0,0);CHECK(!rsx_shader_prepare_vertex(NULL,bytes,0));CHECK(!rsx_shader_prepare_vertex(vertex_code,15,0));
 CHECK(!rsx_shader_prepare_vertex(vertex_code,bytes,512));CHECK(!rsx_shader_prepare_vertex(vertex_code,bytes-16,0));
 CHECK(!rsx_shader_prepare_vertex(vertex_code,bytes,508));
}
static void owner_gets(const char* source,int compiles)
{
 ID3DBlob *blob=NULL,*error=NULL,*direct=NULL;LONG before=owner_compiles;
 CHECK(SUCCEEDED(fp_compile_cached(1,source,&blob,&error)) && blob);
 CHECK(owner_compiles-before==compiles);CHECK(compiles || s_fp_disk_origin==1);
 CHECK(SUCCEEDED(D3DCompile(source,strlen(source),"guest_fp",NULL,NULL,"main","ps_5_0",0,0,&direct,&error)));
 CHECK(blob->lpVtbl->GetBufferSize(blob)==direct->lpVtbl->GetBufferSize(direct));
 CHECK(!memcmp(blob->lpVtbl->GetBufferPointer(blob),direct->lpVtbl->GetBufferPointer(direct),direct->lpVtbl->GetBufferSize(direct)));
 blob->lpVtbl->Release(blob);direct->lpVtbl->Release(direct);
}
/* The kept text of the program in `code`: found or not, equal to a fresh translation. */
static char kept[262144];
static int kept_text(u32 ctrl,u32 cube,const rsx_depth_sample_view* view,int with_code)
{
 u32 bytes=0,mask=0,n=0;void* bytecode=NULL;size_t count=0;
 rsx_fp_text_key key={rsx_fp_structural_hash_sized(code,sizeof code,0,&bytes),view?rsx_fp_text_depth_key(view):0,ctrl,cube};
 int k=fp_text_load(&key,code,bytes,kept,sizeof kept,&mask,&bytecode,&count);
 if(!k){CHECK(!bytecode && !count);return 0;}
 int m=view?rsx_fp_decompile_buffered_native_depth(code,sizeof code,ctrl,cube,view,text,sizeof text,&n,&block)
           :rsx_fp_decompile_buffered_ex(code,sizeof code,ctrl,cube,text,sizeof text,&n,&block);
 CHECK(k==m && !strcmp(kept,text) && mask==rsx_guest_sampler_mask(text));
 {rsx_fp_constant_block own;CHECK(rsx_fp_collect_constants(code,sizeof code,&own)==(int)n);CHECK(!memcmp(own.values,block.values,n*16u));}
 CHECK((bytecode!=NULL)==with_code);
 if(bytecode){
  ID3DBlob *direct=NULL,*error=NULL;
  CHECK(SUCCEEDED(D3DCompile(text,strlen(text),"guest_fp",NULL,NULL,"main","ps_5_0",0,0,&direct,&error)));
  CHECK(count==direct->lpVtbl->GetBufferSize(direct) && !memcmp(bytecode,direct->lpVtbl->GetBufferPointer(direct),count));
  direct->lpVtbl->Release(direct);free(bytecode);
 }
 return 1;
}
static size_t kept_bytes(void)
{ size_t n=0;for(unsigned i=0;i<s_fp_text.count;i++)n+=rsx_fp_text_size(s_fp_text.entries[i]);return n; }
static void own_text(unsigned instructions,const void* bytecode,size_t count)
{
 u32 bytes=0;program(instructions,1,1);const char* source=renderer_text();
 rsx_fp_text_key key={rsx_fp_structural_hash_sized(code,sizeof code,0,&bytes),0,0x440u,0};
 fp_text_keep(&key,code,bytes,source,(int)instructions,0,bytecode,count,NULL);
}
static void kept_texts(void)
{
 rsx_depth_sample_view view[16];memset(view,0,sizeof view);
 view[13].enabled=view[13].compare=1;view[13].width=view[13].height=64;view[13].resource_width=view[13].resource_height=128;
 unsigned done=0;
 for(int again=0;again<2;again++){ /* compiled by the worker, then read from the disk cache */
  while(s_fp_text.count)rsx_fp_text_drop(&s_fp_text,0);
  CHECK(!s_fp_text.bytes);memset(s_shader_prepare.seen,0,sizeof s_shader_prepare.seen);s_shader_prepare.seen_count=0;
  u32 bytes=program(3,1,7);CHECK(!kept_text(0x440u,0,NULL,1));
  CHECK(rsx_shader_prepare_fragment(code,bytes,0x440u,0,NULL));drain(++done);
  program(3,1,9);CHECK(kept_text(0x440u,0,NULL,1));                 /* constants are no part of the text */
  CHECK(kept_text(0x540u,0,NULL,1));CHECK(!kept_text(0x400u,0,NULL,1));
  program(4,1,9);CHECK(!kept_text(0x440u,0,NULL,1));
  bytes=sampler(2);CHECK(rsx_shader_prepare_fragment(code,bytes,0x440u,4u,NULL));drain(++done);
  CHECK(kept_text(0x440u,4u,NULL,1));CHECK(!kept_text(0x440u,0,NULL,1));
  bytes=sampler(13);CHECK(rsx_shader_prepare_fragment(code,bytes,0x440u,0,&shadow));drain(++done);
  CHECK(kept_text(0x440u,0,view,1));CHECK(!kept_text(0x440u,0,NULL,1));
  view[13].func=3;view[13].linear=1;CHECK(kept_text(0x440u,0,view,1)); /* the sampler has these */
  view[13].width=32;CHECK(!kept_text(0x440u,0,view,1));view[13].width=64;
  view[13].compare=0;CHECK(!kept_text(0x440u,0,view,1));view[13].compare=1;
  CHECK(s_shader_prepare.cached==(again?3u:0u));
 }
 u32 bytes=vertex_program(3,1,0,0);CHECK(rsx_shader_prepare_vertex(vertex_code,bytes,0));drain(++done);
 CHECK(s_fp_text.count==3 && s_fp_text.bytes==kept_bytes()); /* vertex programs are not kept */
 /* The renderer keeps its own: first the text, later the bytecode. */
 own_text(5,NULL,0);CHECK(kept_text(0x440u,0,NULL,0));CHECK(s_fp_text.count==4);
 /* The text fits. Adding the bytecode would exceed the limit by one byte. */
 {size_t saved=text_limit,used=s_fp_text.bytes;
  unsigned long long refused=s_fp_text.refused;
  text_limit=used+15;own_text(5,kept,16);
  CHECK(s_fp_text.refused==refused+1 && s_fp_text.bytes==used && kept_text(0x440u,0,NULL,0));
  text_limit=saved;}
 {ID3DBlob *blob=NULL,*error=NULL;const char* source=renderer_text();
  CHECK(SUCCEEDED(D3DCompile(source,strlen(source),"guest_fp",NULL,NULL,"main","ps_5_0",0,0,&blob,&error)));
  own_text(5,blob->lpVtbl->GetBufferPointer(blob),blob->lpVtbl->GetBufferSize(blob));blob->lpVtbl->Release(blob);}
 CHECK(kept_text(0x440u,0,NULL,1));CHECK(s_fp_text.count==4 && s_fp_text.bytes==kept_bytes());
 /* The same hash is not enough: the instructions must be equal. */
 {u32 size=0,mask=0;void* b=NULL;size_t n=0;program(5,1,1);
  rsx_fp_text_key key={rsx_fp_structural_hash_sized(code,sizeof code,0,&size),0,0x440u,0};
  word(code+4,2u|0x1C9DC000u|1u<<17);CHECK(!fp_text_load(&key,code,size,kept,sizeof kept,&mask,&b,&n));
  /* A text that does not fit is a miss. */
  program(5,1,1);CHECK(!fp_text_load(&key,code,size,kept,16,&mask,&b,&n));CHECK(!b);}
 /* The oldest leave at the limits. */
 unsigned long long evicted=s_fp_text.evicted;
 for(unsigned i=10;i<18;i++)own_text(i,NULL,0);
 CHECK(s_fp_text.count==8 && s_fp_text.evicted==evicted+4 && s_fp_text.bytes==kept_bytes());
 program(5,1,1);CHECK(!kept_text(0x440u,0,NULL,0));program(10,1,1);CHECK(kept_text(0x440u,0,NULL,0));
 text_limit=s_fp_text.bytes;own_text(30,NULL,0);
 CHECK(s_fp_text.bytes<=text_limit && s_fp_text.count<8 && s_fp_text.bytes==kept_bytes());
 program(30,1,1);CHECK(kept_text(0x440u,0,NULL,0));program(10,1,1);CHECK(!kept_text(0x440u,0,NULL,0));
 text_limit=400;{unsigned n=s_fp_text.count;own_text(31,NULL,0);CHECK(s_fp_text.count==n && s_fp_text.refused);}
 while(s_fp_text.count)rsx_fp_text_drop(&s_fp_text,0);
 unsigned long long refused=s_fp_text.refused;
 text_limit=sizeof kept;own_text(31,kept,sizeof kept);
 CHECK(!s_fp_text.count && !s_fp_text.bytes && s_fp_text.refused==refused+1);
 /* Text alone takes one quarter of this store. The whole entry fits. */
 text_limit=4*strlen(renderer_text());own_text(31,NULL,0);
 CHECK(!s_fp_text.count && !s_fp_text.bytes && s_fp_text.refused==refused+2);
}
/* Programs that were found ahead of time wait for those that the title loads.
 * The slots of the waiting programs, those of the first list first. */
static const char* waiting(int first,int last)
{
 static char order[512];char* at=order;*at=0;EnterCriticalSection(&s_shader_prepare.lock);
 for(int late=first;late<=last;late++){
  shader_prepare_job* tail=NULL;
  for(shader_prepare_job* j=s_shader_prepare.list[late].head;j;tail=j,j=j->next)at+=sprintf(at,"%u ",j->slot);
  CHECK(s_shader_prepare.list[late].tail==tail);
 }
 LeaveCriticalSection(&s_shader_prepare.lock);return order;
}
/* The text does not name the slot, so each program has another length and input. */
static u32 numbered(u32 slot){return vertex_program(7+(slot&31u),slot&15u,1,slot);}
static int give(u32 slot){const u32 bytes=numbered(slot);return rsx_shader_prepare_vertex(vertex_code,bytes,slot);}
static int give_long(u32 i){const u32 bytes=vertex_program(60+i,1,1,i);return rsx_shader_prepare_vertex(vertex_code,bytes,i);}
static void ahead_of_time(void)
{
 u32 mask;const unsigned all=s_shader_prepare.count;const unsigned done=s_shader_prepare.cached+s_shader_prepare.compiled+s_shader_prepare.failed;
 hold=1;for(unsigned i=0;i<all;i++)CHECK(give_long(i));         /* each worker has one, and stays in it */
 for(int i=0;i<2000 && s_shader_prepare.busy!=all;i++)Sleep(5);
 CHECK(s_shader_prepare.busy==all && !*waiting(0,1));
 CHECK(!rsx_shader_prepare_ahead(1) && rsx_shader_prepare_ahead(1)==1);CHECK(give(201) && give(202) && give(203) && give(204));CHECK(!give(201));
 CHECK(!*waiting(0,0) && !strcmp(waiting(1,1),"201 202 203 204 "));
 rsx_shader_prepare_ahead(0);CHECK(give(205));
 CHECK(!give(204));CHECK(!give(202));CHECK(!give(202));CHECK(!give_long(0)); /* the title loads two of them now */
 CHECK(!strcmp(waiting(0,0),"205 204 202 ") && !strcmp(waiting(1,1),"201 203 "));
 rsx_shader_prepare_ahead(1);CHECK(give(206));rsx_shader_prepare_ahead(0);CHECK(!strcmp(waiting(1,1),"201 203 206 "));
 CHECK(!give(201));CHECK(!strcmp(waiting(0,1),"205 204 202 201 203 206 ") && !strcmp(waiting(1,1),"203 206 "));
 rsx_shader_prepare_ahead(1);CHECK(give(207));rsx_shader_prepare_ahead(0);CHECK(!give(207) && !strcmp(waiting(1,1),"203 206 "));
 rsx_shader_prepare_ahead(1);CHECK(give(208));rsx_shader_prepare_ahead(0);
 /* Each finished program lets one worker take the next: the first list in its order, then the second one. */
 static const char wanted[]="205 204 202 201 207 203 206 208 ";CHECK(!strcmp(waiting(0,1),wanted));
 for(const char* rest=wanted+4;;rest+=4){
  SetEvent(release_worker);
  for(int i=0;i<2000 && strlen(waiting(0,1))>strlen(rest);i++)Sleep(1);
  CHECK(!strcmp(waiting(0,1),rest));if(!*rest)break;
 }
 CHECK(!s_shader_prepare.list[0].tail && !s_shader_prepare.list[1].tail);
 hold=0;for(int i=0;i<4000 && s_shader_prepare.busy;i++){SetEvent(release_worker);Sleep(1);}
 ResetEvent(release_worker);ResetEvent(entered);drain(done+all+8);
 for(u32 slot=201;slot<209;slot++){numbered(slot);owner_gets_vertex(vertex_text(slot,&mask),0);}
 wchar_t directory[1024],little[4];CHECK(rsx_shader_prepare_directory(directory,1024) && !wcscmp(directory,s_shader_disk.directory));
 CHECK(!rsx_shader_prepare_directory(little,4) && !rsx_shader_prepare_directory(directory,(unsigned)wcslen(s_shader_disk.directory)));
}
int main(int argc,char** argv)
{
 CHECK(argc==3);owner_thread=GetCurrentThreadId();
 int keep=!strcmp(argv[2],"keep"),on=keep || !strcmp(argv[2],"on"),disk=strcmp(argv[2],"no-disk")!=0;
 CHECK(SetEnvironmentVariableA("RSX_SHADER_DISK_CACHE",disk?argv[1]:"0"));
 CHECK(_putenv_s("RSX_SHADER_PREPARE",!strcmp(argv[2],"off")?"":"1")==0);
 entered=CreateEventA(NULL,FALSE,FALSE,NULL);release_worker=CreateEventA(NULL,FALSE,FALSE,NULL);
 CHECK(_putenv_s("RSX_FP_TEXT_STORE",keep?"1":"")==0);
 u32 bytes=program(2,1,7);
 if(keep){kept_texts();shader_prepare_finish();printf("PASS shader prepare keep\n");return 0;}
 if(!on){
  CHECK(!rsx_shader_prepare_fragment(code,bytes,0x440u,0,NULL));CHECK(!s_shader_prepare.count);
  CHECK(!rsx_shader_prepare_vertex(vertex_code,vertex_program(3,1,0,0),0));
  {wchar_t directory[1024];CHECK(!rsx_shader_prepare_directory(directory,1024));}
  owner_gets(renderer_text(),1);CHECK(worker_compiles==0);shader_prepare_finish();
  printf("PASS shader prepare %s\n",argv[2]);return 0;
 }
 /* A handed-over program is an ordinary disk hit at its first draw. */
 CHECK(rsx_shader_prepare_fragment(code,bytes,0x440u,0,NULL));
 /* The caller may change the bytes at once. Other constants are the same program. */
 bytes=program(2,1,9);CHECK(!rsx_shader_prepare_fragment(code,bytes,0x440u,0,NULL));
 drain(1);CHECK(worker_compiles==1 && s_shader_prepare.compiled==1);owner_gets(renderer_text(),0);
 CHECK(shader_prepare_was_seen(rsx_fp_structural_hash(code,sizeof code,0),0x440u,0,0));
 CHECK(!shader_prepare_was_seen(rsx_fp_structural_hash(code,sizeof code,0),0x440u,4,0));
 CHECK(!shader_prepare_was_seen(rsx_fp_structural_hash(code,sizeof code,0),0x440u,0,1));
 /* Another shader control is another program. */
 CHECK(rsx_shader_prepare_fragment(code,bytes,0x400u,0,NULL));drain(2);CHECK(s_shader_prepare.compiled==2);
 /* The renderer needs a program while a worker compiles it: one compile in all. */
 bytes=program(5,1,3);hold=1;CHECK(rsx_shader_prepare_fragment(code,bytes,0x440u,0,NULL));
 CHECK(WaitForSingleObject(entered,10000)==WAIT_OBJECT_0);
 HANDLE t=CreateThread(NULL,0,let_go,NULL,0,NULL);
 owner_gets(renderer_text(),0);CHECK(worker_compiles==3 && s_shader_prepare.waits==1);
 WaitForSingleObject(t,INFINITE);CloseHandle(t);hold=0;
 /* Cube and depth marks count only for units that the program samples, as in the renderer. */
 bytes=program(3,1,5);CHECK(rsx_shader_prepare_fragment(code,bytes,0x440u,0xC004u|1u<<17,&shadow));
 drain(4);CHECK(!rsx_shader_prepare_fragment(code,bytes,0x440u,0,NULL));owner_gets(renderer_text(),0);
 bytes=sampler(2);CHECK(rsx_shader_prepare_fragment(code,bytes,0x440u,0xC004u,NULL));drain(5);
 owner_gets(typed_text(4u,NULL),0);
 bytes=sampler(13);CHECK(rsx_shader_prepare_fragment(code,bytes,0x440u,0xC004u,&shadow));drain(6);
 {rsx_depth_sample_view view[16];memset(view,0,sizeof view);
  view[13].enabled=view[13].compare=1;view[13].width=view[13].height=64;view[13].resource_width=view[13].resource_height=128;
  owner_gets(typed_text(0,view),0);
  /* What the text does not hold does not matter: comparison function and filter. */
  view[13].func=3;view[13].linear=1;owner_gets(typed_text(0,view),0);
  view[13].width=32;owner_gets(typed_text(0,view),1);}
 CHECK(shader_prepare_was_seen(rsx_fp_structural_hash(code,sizeof code,0),0x440u,0,1));
 {rsx_shader_prepare_depth bad=shadow;bad.unit=16;CHECK(!rsx_shader_prepare_fragment(code,bytes,0x400u,0,&bad));}
 /* A program that never came through the loader compiles as before. */
 program(7,1,1);owner_gets(renderer_text(),1);
 vertex_programs();
 ahead_of_time();
 /* Refusals: no bytes, no end instruction. */
 CHECK(!rsx_shader_prepare_fragment(NULL,16,0x440u,0,NULL));CHECK(!rsx_shader_prepare_fragment(code,0,0x440u,0,NULL));
 program(9,1,1);CHECK(!rsx_shader_prepare_fragment(code,32,0x440u,0,NULL));
 for(unsigned i=20;i<60;i++){bytes=program(i,1,1);rsx_shader_prepare_ahead(i&1);CHECK(rsx_shader_prepare_fragment(code,bytes,0x440u,0,NULL));}
 rsx_shader_prepare_ahead(0);
 /* Fill the program table while workers finish the last batch. */
 EnterCriticalSection(&s_shader_prepare.lock);
 const unsigned limit=RSX_SHADER_PREPARE_SEEN*3u/4u;
 for(unsigned i=1;s_shader_prepare.seen_count<limit && i<=RSX_SHADER_PREPARE_SEEN;i++)
  shader_prepare_remember(i);
 CHECK(s_shader_prepare.seen_count==limit && !shader_prepare_remember(UINT64_MAX));
 --s_shader_prepare.seen_count; /* Leave room for the submission after stop. */
 LeaveCriticalSection(&s_shader_prepare.lock);
 shader_prepare_finish();CHECK(!s_shader_prepare.list[0].head && !s_shader_prepare.list[1].head);CHECK(!s_fp_text.count);
 CHECK(!rsx_shader_prepare_fragment(code,program(80,1,1),0x440u,0,NULL));
 printf("PASS shader prepare on\n");return 0;
}
