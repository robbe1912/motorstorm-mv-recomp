#ifdef _WIN32
#include <windows.h>
#else
#include <sys/mman.h>
#include <unistd.h>
#endif
#include "native_scene_api.h"
#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <stdexcept>
#include <vector>
#include <immintrin.h>
#include "native_cpu.h"
static std::vector<std::uint8_t> bytes(1024*1024),before;
std::uint8_t* vm_base=bytes.data();
static unsigned calls=0,csr_before=0;
void motorstorm_scene_evaluate(ppu_context*);
void check(bool ok,const char* label){if(!ok)throw std::runtime_error(label);}
void bounds(std::uint64_t a,std::size_t n){check(a<=bytes.size()&&n<=bytes.size()-a,"Fixture bounds");}
std::uint8_t vm_read8(std::uint64_t a){bounds(a,1);return bytes[a];}
std::uint32_t vm_read32(std::uint64_t a){bounds(a,4);return(std::uint32_t(bytes[a])<<24)|(std::uint32_t(bytes[a+1])<<16)|(std::uint32_t(bytes[a+2])<<8)|bytes[a+3];}
void word(unsigned a,std::uint32_t v){bounds(a,4);for(unsigned i=0;i<4;++i)bytes[a+i]=std::uint8_t(v>>(24-8*i));}
void scalar(unsigned a,float f){std::uint32_t v;std::memcpy(&v,&f,4);word(a,v);}
void matrix(unsigned a,float x,float y,float z){for(unsigned r=0;r<4;++r)for(unsigned c=0;c<4;++c)scalar(a+16*r+4*c,r==c?1.f:0.f);scalar(a+48,x);scalar(a+52,y);scalar(a+56,z);}
void prepare(ppu_context& ctx){
 std::fill(bytes.begin(),bytes.end(),0);ctx={};ctx.gpr[2]=0x20000;ctx.gpr[3]=0x1000;
 word(0x24a40,0x30000);bytes[0x30000]=1;
 word(0x1014,0);word(0x105c,1);word(0x1060,0x1800);word(0x1800,0x2000);bytes[0x203c]=1;
 const unsigned h=0x200c;word(h+8,2);word(h+12,0x4000);word(h+16,0x5000);word(h+20,0x6000);word(h+24,0x7000);word(h+32,0x8000);bytes[h+28]=1;
 word(0x6000,0);word(0x6004,0);word(0x7000,0);word(0x7004,0);
 matrix(0x4000,3,5,7);matrix(0x4040,11,13,17);matrix(0x5000,99,98,97);matrix(0x5040,96,95,94);
 calls=0;
}
void (*shadow_original)()=nullptr;
void game_original_scene_list_evaluate(ppu_context*){
 check(bytes==before,"No partial native commit before original fallback");
 check(_mm_getcsr()==csr_before,"FP state at original fallback");++calls;
 if(shadow_original)shadow_original();
}
void invoke(ppu_context& ctx){before=bytes;csr_before=_mm_getcsr();auto prior=ctx;motorstorm_scene_evaluate(&ctx);check(_mm_getcsr()==csr_before,"Adapter FP restoration");check(!std::memcmp(&prior,&ctx,sizeof ctx),"Context preservation");}
int main(int argc,char** argv){try{

 constexpr unsigned required=(1u<<12)|(1u<<26)|(1u<<27)|(1u<<28);
 check(motorstorm::game::world_transform_features(7,required,32,6),"Complete native CPU features");
 for(unsigned bit:{12u,26u,27u,28u})check(!motorstorm::game::world_transform_features(7,required^(1u<<bit),32,6),"Missing CPU feature rejected");
 for(unsigned state:{0u,2u,4u})check(!motorstorm::game::world_transform_features(7,required,32,state),"Missing OS vector state rejected");
 check(!motorstorm::game::world_transform_features(6,required,32,6),"Missing CPUID leaf rejected");
 check(!motorstorm::game::world_transform_features(7,required,0,6),"Missing AVX2 rejected");
 const bool supports=motorstorm::game::supports_native_world_transforms();
 check(supports,"Host supports native fixture");

 // Byte-swapping copy and word compare: every whole-word length to 4096, every source and
// destination alignment, with the scalar variant and with the AVX2 variant of the host.
 // The reference loop is the earlier adapter code: one 4-byte memcpy, one swap, one 4-byte memcpy per word.
 // The compare must report equal words as equal and a changed word as different.
 // Each buffer uses two mapped pages and ends at a third page that the process cannot read or write.
 // A read past the source or a store past the target then stops the process with a fault exit code.
 {
 constexpr std::size_t limit=4096;
 #ifdef _WIN32
 SYSTEM_INFO info;GetSystemInfo(&info);const std::size_t page=info.dwPageSize;
 auto reserve=[&](){return static_cast<unsigned char*>(VirtualAlloc(nullptr,3*page,MEM_RESERVE|MEM_COMMIT,PAGE_READWRITE));};
 auto protect=[&](unsigned char* p){DWORD old=0;return VirtualProtect(p+2*page,page,PAGE_NOACCESS,&old)!=0;};
 auto release=[&](unsigned char* p){VirtualFree(p,0,MEM_RELEASE);};
 #else
 const std::size_t page=std::size_t(sysconf(_SC_PAGESIZE));
 auto reserve=[&](){void* p=mmap(nullptr,3*page,PROT_READ|PROT_WRITE,MAP_PRIVATE|MAP_ANONYMOUS,-1,0);return p==MAP_FAILED?nullptr:static_cast<unsigned char*>(p);};
 auto protect=[&](unsigned char* p){return mprotect(p+2*page,page,PROT_NONE)==0;};
 auto release=[&](unsigned char* p){munmap(p,3*page);};
 #endif
 check(page>=limit,"Fixture page size");
 unsigned char* source_page=reserve();unsigned char* target_page=reserve();
 check(source_page&&target_page,"Fixture page allocation");
 check(protect(source_page)&&protect(target_page),"Fixture page protection");
 std::vector<unsigned char> expected(limit),actual(limit),changed(limit);
 std::uint64_t random=0x9E3779B97F4A7C15ull;
 auto next=[&](){random^=random<<13;random^=random>>7;random^=random<<17;return random;};
 auto run=[&](const char* variant){
 std::size_t cases=0;
 for(std::size_t bytes=0;bytes<=limit;bytes+=4)for(unsigned sa=0;sa<4;++sa)for(unsigned da=0;da<4;++da) {
  // Align the start as requested and keep the end at the protected page.
  auto place=[&](unsigned char* base,std::size_t size,unsigned alignment){
   const std::size_t pad=(std::size_t(base+2*page)-size-alignment)%4;
   return base+2*page-size-pad;
  };
  unsigned char* from=place(source_page,bytes,sa);unsigned char* to=place(target_page,bytes,da);
  check(std::size_t(from)%4==sa&&std::size_t(to)%4==da,"Fixture alignment");
  for(std::size_t i=0;i<bytes;++i) {
   const unsigned kind=unsigned(next()&3);   // 0: random, 1: high bit set, 2: all ones, 3: zero
   from[i]=kind==3?0:kind==2?0xff:kind==1?unsigned(next())|0x80:unsigned(next());
  }
  std::fill(to,to+bytes,0x5A);
  for(std::size_t i=0;i<bytes;i+=4) {
   std::uint32_t word;std::memcpy(&word,from+i,4);
   word=(word>>24)|((word>>8)&0xff00)|((word<<8)&0xff0000)|(word<<24);
   std::memcpy(expected.data()+i,&word,4);
  }
  motorstorm_scene_fixture_swap_copy(from,to,bytes);
  std::memcpy(actual.data(),to,bytes);
  check(std::memcmp(actual.data(),expected.data(),bytes)==0,"Swap copy bytes differ from the reference loop");
  check(!motorstorm_scene_fixture_swap_differs(from,expected.data(),bytes),"Equal words compare different");
  if(bytes) {
   // The first byte of the last word changes: the swap moves it to the other end of the word.
   std::memcpy(changed.data(),expected.data(),bytes);
   changed[bytes-1]^=0x5A;
   check(motorstorm_scene_fixture_swap_differs(from,changed.data(),bytes),"Changed word compares equal");
  }
  ++cases;
 }
 std::printf("PASS swap copy and compare (%s): %zu whole-word length and alignment cases equal the reference loop\n",variant,cases);
 };
 motorstorm_scene_fixture_select(false);
 run("scalar");
 motorstorm_scene_fixture_select(true);
 run("vector");
 motorstorm_scene_fixture_select(supports);
 release(source_page);release(target_page);
 }
 ppu_context ctx;prepare(ctx);auto saved=bytes;
 if(argc>1&&!std::strcmp(argv[1],"shadow")) {
  // The original runs each time and its result stays. First it leaves the worlds as they are, then
  // it writes the right ones; the caller reads the difference lines.
  invoke(ctx);check(calls==1&&bytes==saved,"Shadow mode writes nothing");
  prepare(ctx);shadow_original=[]{matrix(0x5000,3,5,7);matrix(0x5040,14,18,24);bytes[0x2028]=0;};
  before=bytes;csr_before=_mm_getcsr();motorstorm_scene_evaluate(&ctx);
  check(calls==1&&vm_read32(0x5070)==0x41600000,"Shadow mode keeps the original worlds");
  // Check two different worlds on the same thread. Neither comparison must report a difference.
  prepare(ctx);shadow_original=[]{
   ppu_context nested{};nested.gpr[2]=0x20000;nested.gpr[3]=0x1000;
   word(0x7004,1);
   shadow_original=[]{matrix(0x5000,3,5,7);matrix(0x5040,11,13,17);bytes[0x2028]=0;};
   invoke(nested);
   word(0x7004,0);matrix(0x5040,14,18,24);
  };
  invoke(ctx);check(calls==2&&vm_read32(0x5070)==0x41600000,"Nested shadow keeps the outer world");
  prepare(ctx);shadow_original=[]{throw std::runtime_error("original failed");};
  bool failed=false;
  try{invoke(ctx);}catch(const std::runtime_error& error){failed=!std::strcmp(error.what(),"original failed");}
  check(failed&&calls==1,"Shadow propagates original failure without a second submission");
  std::puts("PASS shadow mode");return 0;
 }
 if(argc>1){invoke(ctx);check(calls==1&&bytes==saved,"Disabled native path retains original");std::puts("PASS original reference mode");return 0;}
 matrix(0x5000,3,5,7);matrix(0x5040,14,18,24);bytes[0x2028]=0;auto expected=bytes;bytes=saved;vm_base=bytes.data();
 invoke(ctx);check(calls==0&&bytes==expected,"Native world/flag transaction");
 prepare(ctx);bytes[0x2028]=0;word(0x2014,200000);word(0x2018,0);word(0x201c,0);saved=bytes;
 invoke(ctx);check(!calls&&bytes==saved,"Clean hierarchy does no matrix work");
 prepare(ctx);bytes[0x203c]=0;saved=bytes;invoke(ctx);check(!calls&&bytes==saved,"Inactive object preserved");
 prepare(ctx);word(0x1014,2);word(0x105c,1);word(0x1060,0);saved=bytes;invoke(ctx);check(!calls&&bytes==saved,"Empty range requires no object array");
 prepare(ctx);word(0x105c,2);word(0x1804,0x2400);bytes[0x243c]=1;bytes[0x2428]=1;bytes[0x2429]=1;saved=bytes;
 invoke(ctx);check(calls==1&&bytes==saved,"Whole-list topology fallback without writes");
 prepare(ctx);bytes[0x2028]=0;bytes[0x2029]=1;saved=bytes;invoke(ctx);
 check(calls==1&&bytes==saved,"Topology-only dirty work must retain original execution");
 prepare(ctx);word(0x202c,0x5000);saved=bytes;invoke(ctx);check(calls==1&&bytes==saved,"Overlapping scratch fallback without writes");
 prepare(ctx);word(0x105c,2);word(0x1804,0x2400);word(0x201c,0x2400);saved=bytes;
 invoke(ctx);check(calls==1&&bytes==saved,"Inactive object metadata cannot overlap world writes");
 // An SPU result below the smallest normal number is +0, also a negative one; no fallback.
 prepare(ctx);scalar(0x4000,0x1p-100f);scalar(0x4040,0x1p-100f);scalar(0x4014,-0x1p-100f);scalar(0x4054,0x1p-100f);invoke(ctx);
 check(!calls&&vm_read32(0x5040)==0&&vm_read32(0x5054)==0&&vm_read32(0x5000)==0x0d800000&&!bytes[0x2028],"Underflow gives +0 without fallback");
 // The translation of the root cancels the child up to a tiny negative rest.
 prepare(ctx);matrix(0x4000,-0x1.000002p-126f,0,0);matrix(0x4040,0x1p-126f,0,0);invoke(ctx);
 check(!calls&&vm_read32(0x5070)==0,"Tiny negative translation gives +0");
 // A loose part is its own root, but the clean root table still names the old root. The world uses
 // the root from the parents; the table keeps its bytes.
 prepare(ctx);word(0x7004,1);invoke(ctx);
 check(!calls&&vm_read32(0x6004)==0&&vm_read32(0x5070)==0x41300000&&!bytes[0x2028],"Stale root table does not fall back or change");
 prepare(ctx);word(0x4000,0x7f800000);saved=bytes;invoke(ctx);check(calls==1&&bytes==saved,"Numeric range fallback without writes");
 prepare(ctx);bytes[0x30000]=0;saved=bytes;invoke(ctx);check(calls==1&&bytes==saved,"Original CPU mode preserved");
 std::puts("PASS native adapter: real world/flag commit, no original on supported work, whole-list fallbacks without writes, clean/inactive/empty cases, context/FP preservation");return 0;
}catch(const std::exception& e){std::fprintf(stderr,"FAIL: %s\n",e.what());return 1;}}
