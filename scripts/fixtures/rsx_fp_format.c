/* The fast formatter gives what snprintf gives: every call shape. Then it translates random
 * programs and prints the hash of all texts; the check builds this file once with each
 * formatter in the decompiler and compares the hashes. */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <limits.h>
#include <time.h>
#include "rsx_fp_format.h"
#include "rsx_fp_decompiler.h"
#define CHECK(x) do{if(!(x)){fprintf(stderr,"FAIL format line=%d %s\n",__LINE__,#x);exit(1);}}while(0)
#define SAME(size,...) do{char a[64],b[64];memset(a,7,sizeof a);memset(b,7,sizeof b);\
 int m=snprintf(a,size,__VA_ARGS__),n=rsx_fp_format(b,size,__VA_ARGS__);\
 if(m!=n || memcmp(a,b,size) || b[size]!=7){fprintf(stderr,"FAIL format size=%u %d/%d\n",(unsigned)(size),m,n);exit(1);}}while(0)
static uint32_t state=1;static uint32_t next(void){state^=state<<13;state^=state>>17;state^=state<<5;return state;}
static u8 code[1040];
/* Random words; the end bit only in the last instruction. */
static u32 program(void)
{
 u32 n=1+next()%24,off=0;
 static const u8 often[]={1,2,3,4,5,6,7,8,9,0xA,0xB,0xC,0xD,0xE,0xF,0x10,0x17,0x18,0x1A,0x1C,0x2E,0x31,0x38,0x39,0x3A,0x40};
 for(u32 i=0;i<n;i++){
  u32 w[4]={next(),next(),next(),next()};
  w[0]=(w[0]&~(1u|0x3F000000u))|((u32)often[next()%sizeof often]<<24&0x3F000000u);
  if(next()&3u)w[1]=(w[1]&~(7u<<18|31u<<13))|(7u<<18);     /* mostly without a condition */
  if(i+1==n)w[0]|=1u;
  for(u32 k=0;k<4;k++){u32 v=(w[k]<<16)|(w[k]>>16);for(u32 b=0;b<4;b++)code[off+4*k+b]=(u8)(v>>(24-8*b));}
  off+=16;
 }
 for(u32 k=off;k<sizeof code;k++)code[k]=(u8)next();
 return sizeof code;
}
int main(void)
{
 static const char* words[]={"","x","float4(0,0,0,0)","rsx_samp"};
 for(unsigned size=0;size<=48;size++){
  for(unsigned i=0;i<4;i++){SAME(size,"%s",words[i]);SAME(size,"(%s).%s",words[i],words[3-i]);SAME(size,"a%%%s%c;",words[i],'q');}
  SAME(size,"plain text with no conversion");SAME(size,"%u,%u,%u",0u,10u,UINT_MAX);SAME(size,"%d %d %d",0,INT_MIN,INT_MAX);
  SAME(size,"%d%u",-1,4294967295u);SAME(size,"%.9g %s",1.0/3.0,"k");SAME(size,"0x%08Xu %2d",0xABCu,5);SAME(size,"%c%c",'x','%');
 }
 static char a[1u<<20];static rsx_fp_constant_block block;unsigned long long bytes=0,hash=14695981039346656037ull;unsigned good=0;
 double spent=0;
 for(unsigned i=0;i<6000;i++){
  u32 max=program(),constants=0,ctrl=next()&0x4Eu,cube=next()&next()&next()&0xFFFFu,func=0x200u+next()%7u;int n;clock_t t;
  rsx_depth_sample_view view[16];memset(view,0,sizeof view);
  unsigned unit=next()&15u;view[unit].enabled=1;view[unit].compare=next()&1u;view[unit].unnormalized=next()&1u;
  view[unit].width=view[unit].height=64;view[unit].resource_width=view[unit].resource_height=64u<<(next()&1u);cube&=~(1u<<unit);
  a[0]=0;t=clock();
  n=i&1u?rsx_fp_decompile_buffered_native_depth(code,max,ctrl,cube,view,a,sizeof a,&constants,&block)
        :rsx_fp_decompile_buffered_ex(code,max,ctrl,cube,a,sizeof a,&constants,&block);
  if(n>0)rsx_fp_apply_alpha_test_buffered(a,sizeof a,func);
  spent+=(double)(clock()-t);
  hash=(hash^(unsigned)n)*1099511628211ull;hash=(hash^constants)*1099511628211ull;
  if(n<=0)continue;
  good++;bytes+=strlen(a);for(const char* c=a;*c;c++)hash=(hash^(unsigned char)*c)*1099511628211ull;
 }
 CHECK(good>1000);
 printf("programs=%u text=%llu hash=%016llX\n",good,bytes,hash);
 fprintf(stderr,"%.0f ms\n",spent*1000/CLOCKS_PER_SEC);
 return 0;
}
