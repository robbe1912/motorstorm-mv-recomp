#include "rsx_vertex_fetch.h"
#include "rsx_vertex_decode_tables.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifdef _WIN32
#include <windows.h>
#else
#include <time.h>
#endif
#if defined(__x86_64__) && (defined(__clang__) || defined(__GNUC__))
#include <cpuid.h>
#endif
#define CHECK(x,m) do { if (!(x)) { fprintf(stderr,"FAIL %s\n",m); exit(2); } } while (0)
u8* vm_base;
u64 test_fetch_calls;
static unsigned resolves;
/* Page-table model of cellGcmSys.c: linear inside one 1 MiB page, pages
 * mapped non-contiguously (3*page + location + map_shift, mod 4). A test
 * changes map_shift between draws to catch a base kept across prepares. */
static u8 memory[5u<<20];   /* four mapped pages with distinct bytes, then a spill page a base used past its page reads */
static u32 map_shift;
static rsx_state state;
static volatile u64 sink;
u32 cellGcmResolveOffset(u32 off) { (void)off; abort(); }
u32 cellGcmResolveLocated(int location,u32 off) {
    resolves++;
    return ((((off>>20)*3u+(location?1u:0u)+map_shift)&3u)<<20)+(off&0xFFFFFu);
}
static void setup(unsigned active,unsigned type) {
    memset(&state,0,sizeof state); vm_base=memory;
    for(unsigned i=0;i<sizeof memory;i++) memory[i]=i<(4u<<20)?(u8)(i*31u+(i>>8)*17u+(i>>20)*0x5Bu):0xC3u;
    for(unsigned i=0;i<16;i++) {
        for(unsigned k=0;k<4;k++) { u32 v=(i%4==0?0x7fc00000u:i%4==1?0x80000000u:0x3f000000u)+i*0x100u+k;
            memcpy(&state.vertex_data4f[i][k],&v,4); }
        rsx_vertex_attrib* a=&state.vertex_attribs[i];
        a->offset=(i&1u?0x80000000u:0u)+i*37u+4090u;
        a->type=type; a->size=(i%5u); a->stride=24u;
        a->frequency=i%4u; a->enabled=i<active;
    }
    state.frequency_divider_op=0x5555u;
}
static void original(u32 vi,rsx_vertex_value out[16]) {
    for(int i=0;i<16;i++)rsx_fetch_attrib(&state,i,vi,out[i].v);
}
/* The slot fetch returns out[slot[k]] of the full fetch for each carried k.
 * Inside its first page a carried array needs no per-element resolve; an
 * unrecognised type takes the scalar fetch once per carried slot. */
static void slot_parity(rsx_vertex_fetch_batch* b,u32 vi,const rsx_vertex_value full[16]) {
    static const u32 masks[]={0x0001u,0x8000u,0x0109u,0xCF8Fu,0x7FFEu,0xFFFFu,0x0000u,0x00F0u};
    for(unsigned m=0;m<sizeof masks/sizeof masks[0];m++){
        u8 slot[16];s8 index_of[16];u32 n=0;rsx_vertex_value c[16],r[16];
        for(u32 a=0;a<16;a++){index_of[a]=-1;if(masks[m]>>a&1u){index_of[a]=(s8)n;slot[n++]=(u8)a;}}
        for(u32 k=0;k<n;k++)rsx_fetch_attrib(&state,(int)slot[k],vi,r[k].v);
        memset(c,0xA5,sizeof c);resolves=0;test_fetch_calls=0;
        rsx_fetch_vertex_slots(b,vi,slot,index_of,n,c);
        for(u32 k=0;k<n;k++)CHECK(memcmp(&c[k],&full[slot[k]],sizeof c[k])==0&&memcmp(&c[k],&r[k],sizeof c[k])==0,"slot fetch parity");
        for(u32 k=n;k<16;k++){u8 g[sizeof c[k]];memset(g,0xA5,sizeof g);CHECK(memcmp(&c[k],g,sizeof g)==0,"slot fetch wrote past its slots");}
#ifdef VERTEX_VERIFY_COUNTS
        u64 carried_active=0,carried_unknown=0;
        for(u32 k=0;k<n;k++){const rsx_vertex_attrib* a=&state.vertex_attribs[slot[k]];
            int act=a->enabled&&a->stride;carried_active+=act;carried_unknown+=act&&!(a->type>=1&&a->type<=7);}
        CHECK(test_fetch_calls==(b->count>8?n:vm_base?carried_unknown:0),"arrays nobody reads are not decoded");
        CHECK(resolves==(b->count>8?carried_active:carried_unknown)*(vm_base!=NULL),"per-vertex address resolution");
#endif
    }
}
/* Every table entry equals the division the scalar fetch performs. */
static void table_parity(void) {
    for(int r=0;r<256;r++){float d=(float)r/255.0f;CHECK(memcmp(&rsx_vtx_ub_unorm.f[r],&d,4)==0,"UB table entry");}
    for(int r=0;r<2048;r++){int s=r&0x400?r-0x800:r;float d=(float)s/1023.0f;CHECK(memcmp(&rsx_vtx_cmp11.f[r],&d,4)==0,"CMP 11-bit table entry");}
    for(int r=0;r<1024;r++){int s=r&0x200?r-0x400:r;float d=(float)s/511.0f;CHECK(memcmp(&rsx_vtx_cmp10.f[r],&d,4)==0,"CMP 10-bit table entry");}
}
/* Every UB byte and every CMP field value through the actual prepared
 * fetch, against the scalar fetch's division. */
static void exhaustive_decode(void) {
    static const u32 types[]={4,6};
    for(unsigned ti=0;ti<2;ti++){
        rsx_vertex_fetch_batch b;rsx_vertex_value a[16],c[16];
        setup(1,types[ti]);state.vertex_attribs[0].stride=4;rsx_vertex_fetch_prepare(&b,&state);
        const rsx_vertex_attrib* at=&state.vertex_attribs[0];
        for(u32 vi=0;vi<2048;vi++){
            u32 w=types[ti]==4?((vi*4u)&255u)<<24|((vi*4u+1)&255u)<<16|((vi*4u+2)&255u)<<8|((vi*4u+3)&255u)
                              :(vi&0x7FFu)|((vi*7u)&0x7FFu)<<11|(vi&0x3FFu)<<22;
            u8* q=memory+cellGcmResolveLocated(at->offset&0x80000000u?0:1,(at->offset&0x7FFFFFFFu)+vi*4u);
            q[0]=(u8)(w>>24);q[1]=(u8)(w>>16);q[2]=(u8)(w>>8);q[3]=(u8)w;
        }
        for(u32 vi=0;vi<2048;vi++){
            original(vi,a);rsx_fetch_vertex_prepared(&b,vi,c);
            CHECK(memcmp(a,c,sizeof a)==0,"exhaustive normalized decode parity");
        }
    }
}
/* Does this host give the production decode the F16C path? Same test as the
 * production cache: CPUID leaf 1 F16C and OSXSAVE bits, XCR0 XMM and YMM. */
static int host_f16c(void) {
#if defined(__x86_64__) && (defined(__clang__) || defined(__GNUC__))
    unsigned int a,b,c,d;
    if(!__get_cpuid(1,&a,&b,&c,&d)||!(c&(1u<<29))||!(c&(1u<<27))) return 0;
    u32 lo,hi; __asm__("xgetbv" : "=a"(lo), "=d"(hi) : "c"(0));
    return ((((u64)hi<<32)|lo)&6u)==6u;
#else
    return 0;
#endif
}
/* VERTEX_TEST_F16C: the script injects a call before the production cache is
 * read, pinning the decode to the hardware (1) or the model (0). */
#ifdef VERTEX_TEST_F16C
void vertex_test_f16c(int* choice) { *choice=VERTEX_TEST_F16C; }
#endif
/* Half decode model. rd_half_be returns a signed zero for every subnormal
 * and keeps a NaN payload as written; the hardware returns the subnormal's
 * value and quiets a signalling NaN. */
static u32 half_model(u32 h,int f16c) {
    u32 sign=(h&0x8000u)<<16,e=(h>>10)&31u,m=h&0x3FFu;
    if(!e) {
        if(!m||!f16c) return sign;
        float v=(float)m*0x1p-24f; if(sign) v=-v; u32 bits; memcpy(&bits,&v,4); return bits;
    }
    if(e==31u) { if(f16c&&m) m|=512u; return sign|0x7F800000u|(m<<13); }
    return sign|((e-15u+127u)<<23)|(m<<13);
}
/* Every half through the production decode of a half-float array, for array
 * sizes 1..4 (four convert at once), in the prepared and the scalar fetch;
 * then the exported software decode against the model with the hardware
 * off. The other three components of the element are 1, -1 and -0. */
static void half_decode(int f16c) {
    rsx_vertex_fetch_batch b;
    setup(1,3);
    u8* p=memory+cellGcmResolveLocated(1,state.vertex_attribs[0].offset&0x7FFFFFFFu);
    for(u32 size=1;size<=4;size++) {
        state.vertex_attribs[0].size=(u8)size;
        rsx_vertex_fetch_prepare(&b,&state);
        for(u32 h=0;h<65536u;h++) {
            const u32 halves[4]={h,0x3C00u,0xBC00u,0x8000u};
            for(u32 k=0;k<4;k++) { p[2*k]=(u8)(halves[k]>>8); p[2*k+1]=(u8)halves[k]; }
            rsx_vertex_value out[16]; rsx_fetch_vertex_prepared(&b,0,out);
            float scalar[4]; rsx_fetch_attrib(&state,0,0,scalar);
            for(u32 k=0;k<4;k++) {
                u32 want; memcpy(&want,&state.vertex_data4f[0][k],4);   /* past the array size: the constant register */
                if(k<size) want=half_model(halves[k],f16c);
                CHECK(memcmp(&out[0].v[k],&want,4)==0,"half decode value");
                CHECK(memcmp(&scalar[k],&want,4)==0,"half decode value");
            }
        }
    }
    for(u32 h=0;h<65536u;h++) {
        u8 q[2]={(u8)(h>>8),(u8)h}; float got=rsx_rd_half_be(q); u32 want=half_model(h,0);
        CHECK(memcmp(&got,&want,4)==0,"software half model");
    }
}
/* An element past the array's first page resolves its own offset: the next
 * page maps elsewhere in the model, so a base used past the page reads other
 * bytes. Both arrays have stride 24 and start near a page end. */
static void page_crossing(void) {
    const u32 starts[]={0xFFFFD0u,0xFFFFF0u,0xFFFFFFE8u},inside[]={2u,1u,1u};
    for(unsigned s=0;s<sizeof starts/sizeof starts[0];s++){
        rsx_vertex_fetch_batch b;rsx_vertex_value a[16],c[16];
        setup(2,2);
        state.vertex_attribs[0].offset=starts[s];               /* LOCAL */
        state.vertex_attribs[1].offset=0x80000000u|starts[s];     /* MAIN */
        state.vertex_attribs[1].size=4;                         /* every component from the array */
        rsx_vertex_fetch_prepare(&b,&state);
        for(u32 vi=0;vi<6;vi++){
            original(vi,a);
            resolves=0;rsx_fetch_vertex_prepared(&b,vi,c);
            CHECK(memcmp(a,c,2*sizeof a[0])==0,"page-crossing element parity");   /* the two arrays only */
            CHECK(resolves==(vi<inside[s]?0u:2u),"page-crossing element resolve");
        }
    }
}
static void parity(rsx_vertex_fetch_batch* b,u32 vi,const char* why) {
    rsx_vertex_value a[16],c[16];
    resolves=0;test_fetch_calls=0; original(vi,a);
    resolves=0;test_fetch_calls=0; rsx_fetch_vertex_prepared(b,vi,c);
    CHECK(memcmp(a,c,sizeof a)==0,why);
#ifdef VERTEX_VERIFY_COUNTS
    /* Prepared draws decode types 1..7 inline without a per-element resolve
     * inside the array's first page; other types take the scalar fetch, once
     * per active slot. Dense draws (>8 arrays) stay fully scalar. */
    u64 scalar=0;
    if(b->count>8)scalar=16;
    else if(vm_base)for(u32 i=0;i<b->count;i++){u32 t=state.vertex_attribs[b->active[i]].type;scalar+=!(t>=1&&t<=7);}
    CHECK(test_fetch_calls==scalar,"constant-only slots fetched individually");
    if(b->count<=8)CHECK(resolves==(vm_base?scalar:0),"per-vertex address resolution");
#endif
    slot_parity(b,vi,c);
}
static double now(void) {
#ifdef _WIN32
    LARGE_INTEGER a,b;CHECK(QueryPerformanceCounter(&a)&&QueryPerformanceFrequency(&b),"QPC");return(double)a.QuadPart/b.QuadPart;
#else
    struct timespec t;CHECK(clock_gettime(CLOCK_MONOTONIC,&t)==0,"clock");return t.tv_sec+t.tv_nsec*1e-9;
#endif
}
static double cpu_now(void) {
#ifdef _WIN32
    FILETIME c,e,k,u;CHECK(GetProcessTimes(GetCurrentProcess(),&c,&e,&k,&u),"CPU clock");ULARGE_INTEGER a,b;a.LowPart=k.dwLowDateTime;a.HighPart=k.dwHighDateTime;b.LowPart=u.dwLowDateTime;b.HighPart=u.dwHighDateTime;return(double)(a.QuadPart+b.QuadPart)*1e-7;
#else
    struct timespec t;CHECK(clock_gettime(CLOCK_PROCESS_CPUTIME_ID,&t)==0,"CPU clock");return t.tv_sec+t.tv_nsec*1e-9;
#endif
}
static u64 checksum(const rsx_vertex_value v[16],u32 vi) {
    u32 bits;memcpy(&bits,&v[(vi>>2)&15].v[vi&3],4);return bits^vi;
}
#ifdef _MSC_VER
#define NOINLINE __declspec(noinline)
#else
#define NOINLINE __attribute__((noinline))
#endif
static NOINLINE u64 old_draw(unsigned n) {
    rsx_vertex_value out[16];u64 sum=0;for(u32 i=0;i<n;i++){original(i,out);sum+=checksum(out,i);}return sum;
}
static NOINLINE u64 new_draw(unsigned n) {
    rsx_vertex_fetch_batch batch;rsx_vertex_fetch_prepare(&batch,&state);
    if(batch.count>8)return old_draw(n);
    rsx_vertex_value out[16];u64 sum=0;for(u32 i=0;i<n;i++){rsx_fetch_vertex_prepared(&batch,i,out);sum+=checksum(out,i);}return sum;
}
int main(int argc,char**argv) {
    if(argc==2&&!strcmp(argv[1],"--host-f16c")) { printf("%d\n",host_f16c()); return 0; }
    if(argc==5) {
        unsigned active=(unsigned)strtoul(argv[2],NULL,10),n=(unsigned)strtoul(argv[3],NULL,10),draws=(unsigned)strtoul(argv[4],NULL,10);
        CHECK(active<=16 && n && n<=4096 && draws,"benchmark args");setup(active,2);
        u64 expected=old_draw(n);CHECK(new_draw(n)==expected,"benchmark full draw checksum");
        CHECK(!strcmp(argv[1],"original")||!strcmp(argv[1],"candidate"),"benchmark side");
        u64(*volatile fn)(unsigned)=!strcmp(argv[1],"original")?old_draw:new_draw;
        for(unsigned i=0;i<100;i++)sink+=fn(n);sink=0;
        double cpu=cpu_now(),start=now();for(unsigned i=0;i<draws;i++)sink+=fn(n);double elapsed=now()-start;cpu=cpu_now()-cpu;
        CHECK(sink==expected*draws,"timed real work checksum");
        printf("{\"side\":\"%s\",\"active\":%u,\"vertices\":%u,\"draws\":%u,\"checksum\":%llu,\"seconds\":%.9f,\"cpu_seconds\":%.9f}\n",argv[1],active,n,draws,(unsigned long long)sink,elapsed,cpu);return 0;
    }
    page_crossing();   /* first: a base used past its page must fail here, not fault below */
    rsx_vertex_fetch_batch b;setup(4,7);rsx_vertex_fetch_prepare(&b,&state);
    parity(&b,0,"initial defaults and arrays");
    memory[cellGcmResolveLocated(1,state.vertex_attribs[0].offset)]^=1;
    parity(&b,0,"live vertex edits lost");
    const u32 indices[]={0,1,17,257,0xfffffffeu,0xffffffffu};
    unsigned cases=0;
    const u32 types[] = {0,1,2,3,4,5,6,7,8,0x101,0x102,0x103,0x104,0x105,0x106,0x107,0xffffff04u};
    for(unsigned ti=0;ti<sizeof types/sizeof types[0];ti++)for(unsigned active=0;active<=16;active++) {
        const u32 type = types[ti];
        setup(active,type);
        for(unsigned i=0;i<16;i++)if(i%7==0)state.vertex_attribs[i].stride=0;
        rsx_vertex_fetch_prepare(&b,&state);
        for(unsigned j=0;j<6;j++){parity(&b,indices[j],"exact scalar format/default/index parity");cases++;}
        vm_base=NULL;parity(&b,17,"missing VM constant parity");vm_base=memory;
        state.vertex_data4f[15][2]=-0.0f;state.vertex_attribs[15].enabled=1;
        /* Next draw: array 1 is rebound to other bytes and the page table
         * changed; a fresh prepare must see both. */
        state.vertex_attribs[1].offset=(state.vertex_attribs[1].offset&0x80000000u)+((state.vertex_attribs[1].offset&0x7FFFFFFFu)+0x1000u);
        map_shift^=1u;
        rsx_vertex_fetch_prepare(&b,&state);parity(&b,3,"next draw refreshed declarations/constants");
    }
#ifdef VERTEX_TEST_F16C
    half_decode(VERTEX_TEST_F16C);   /* the script pins the production choice */
#else
    half_decode(host_f16c());        /* the production choice on this host */
#endif
    table_parity();exhaustive_decode();
    printf("PASS actual prepared/scalar vertex fetch: %u cases; live bytes/mapping/frequencies/defaults; page-crossing resolves; every half decoded\n",cases);return 0;
}
