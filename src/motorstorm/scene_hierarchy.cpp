// Game-side ABI bridge; world-transform computation lives in typed host buffers.
#ifdef MOTORSTORM_SCENE_FIXTURE
#include "native_scene_api.h"
#else
#include "ppu_recomp.h"
#endif
#include "world_transforms.h"
#include "native_cpu.h"
#include <algorithm>
#include <atomic>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <memory>
#include <stdexcept>
#if defined(_M_X64) || defined(__x86_64__)
#include <tmmintrin.h>
#endif
#include <vector>

// The vector variants of the word functions run only on a host that passed
// supports_native_world_transforms (AVX2 and FMA enabled by the system).
#if (defined(__x86_64__) || defined(_M_X64)) && (defined(__clang__) || defined(__GNUC__))
#define MOTORSTORM_SCENE_VECTOR __attribute__((target("avx2")))
#define MOTORSTORM_SCENE_HAS_VECTOR 1
#else
#define MOTORSTORM_SCENE_VECTOR
#define MOTORSTORM_SCENE_HAS_VECTOR 0
#endif

void game_original_scene_list_evaluate(ppu_context*);
namespace {
void select_word_functions(bool vector);
using motorstorm::game::Matrix4;
using motorstorm::game::Float4;
struct State {
    bool enabled=true;
    bool shadow=false;   // run the original and compare its worlds with the native ones
    bool host_supported=motorstorm::game::supports_native_world_transforms();
    std::atomic<unsigned long long> native_calls{0},native_nodes{0},native_ns{0},original_cpu{0},fallbacks{0};
    State() {
        select_word_functions(host_supported);
        if(const char* mode=std::getenv("MS_NATIVE_HIERARCHY")) {
            shadow=std::strcmp(mode,"shadow")==0;
            if(std::strcmp(mode,"0") && std::strcmp(mode,"1") && !shadow)
                throw std::invalid_argument("MS_NATIVE_HIERARCHY must be 0, 1 or shadow");
            enabled=std::strcmp(mode,"0")!=0;
        }
        std::fprintf(stderr,"[native-world] enabled=%u host_avx2_fma=%u\n",unsigned(enabled),unsigned(host_supported));
    }
};
State& state() { static State value; return value; }
void range(std::uint64_t address,std::size_t bytes) {
    if ((bytes && !address) || address>0xffffffffULL || bytes>0x100000000ULL-address)
        throw std::out_of_range("Native hierarchy probe guest range");
}
std::uint32_t bswap32(std::uint32_t x) {
#if defined(_MSC_VER)
    return _byteswap_ulong(x);
#else
    return __builtin_bswap32(x);
#endif
}
// Byte-swapping copy of whole words between a host buffer and guest memory.
// Source and destination are different memories (host vector, guest VM), so
// they cannot overlap. Words are stored in ascending address order, as before.
void swap_copy_words(const unsigned char* source,unsigned char* target,std::size_t bytes) {
    std::size_t i=0;
    for(;i+32<=bytes;i+=32) {
        std::uint32_t words[8];
        for(unsigned k=0;k<8;++k){std::memcpy(words+k,source+i+4*k,4);words[k]=bswap32(words[k]);}
        for(unsigned k=0;k<8;++k)std::memcpy(target+i+4*k,words+k,4);
    }
    for(;i<bytes;i+=4) {
        std::uint32_t word;std::memcpy(&word,source+i,4);word=bswap32(word);
        std::memcpy(target+i,&word,4);
    }
}
// True when one word of the guest range differs from the host buffer after
// the byte swap of the guest word.
bool swap_differs_words(const unsigned char* guest,const unsigned char* host,std::size_t bytes) {
    for(std::size_t i=0;i<bytes;i+=4) {
        std::uint32_t gword,eword;
        std::memcpy(&gword,guest+i,4);
        std::memcpy(&eword,host+i,4);
        if(bswap32(gword)!=eword)return true;
    }
    return false;
}
#if MOTORSTORM_SCENE_HAS_VECTOR
// One instruction swaps the bytes of four words. The last words go through
// the scalar function.
void swap_copy_words_vector(const unsigned char* source,unsigned char* target,std::size_t bytes) MOTORSTORM_SCENE_VECTOR;
void swap_copy_words_vector(const unsigned char* source,unsigned char* target,std::size_t bytes) {
    const __m128i order=_mm_setr_epi8(3,2,1,0,7,6,5,4,11,10,9,8,15,14,13,12);
    std::size_t i=0;
    // Two independent 16-byte blocks per round. The second load does not wait for the first store.
    for(;bytes-i>=32;i+=32) {
        const __m128i low=_mm_shuffle_epi8(_mm_loadu_si128(reinterpret_cast<const __m128i*>(source+i)),order);
        const __m128i high=_mm_shuffle_epi8(_mm_loadu_si128(reinterpret_cast<const __m128i*>(source+i+16)),order);
        _mm_storeu_si128(reinterpret_cast<__m128i*>(target+i),low);
        _mm_storeu_si128(reinterpret_cast<__m128i*>(target+i+16),high);
    }
    for(;bytes-i>=16;i+=16) {
        const __m128i words=_mm_shuffle_epi8(_mm_loadu_si128(reinterpret_cast<const __m128i*>(source+i)),order);
        _mm_storeu_si128(reinterpret_cast<__m128i*>(target+i),words);
    }
    swap_copy_words(source+i,target+i,bytes-i);
}
bool swap_differs_words_vector(const unsigned char* guest,const unsigned char* host,std::size_t bytes) MOTORSTORM_SCENE_VECTOR;
bool swap_differs_words_vector(const unsigned char* guest,const unsigned char* host,std::size_t bytes) {
    const __m128i order=_mm_setr_epi8(3,2,1,0,7,6,5,4,11,10,9,8,15,14,13,12);
    std::size_t i=0;
    for(;bytes-i>=16;i+=16) {
        const __m128i words=_mm_shuffle_epi8(_mm_loadu_si128(reinterpret_cast<const __m128i*>(guest+i)),order);
        const __m128i equal=_mm_cmpeq_epi8(words,_mm_loadu_si128(reinterpret_cast<const __m128i*>(host+i)));
        if(_mm_movemask_epi8(equal)!=0xffff)return true;
    }
    return swap_differs_words(guest+i,host+i,bytes-i);
}
#endif
// The variant of the host, selected once. Both variants give the same bytes.
void (*copy_words)(const unsigned char*,unsigned char*,std::size_t)=swap_copy_words;
bool (*words_differ)(const unsigned char*,const unsigned char*,std::size_t)=swap_differs_words;
void select_word_functions(bool vector) {
#if MOTORSTORM_SCENE_HAS_VECTOR
    if(vector) {
        copy_words=swap_copy_words_vector;
        words_differ=swap_differs_words_vector;
        return;
    }
#else
    (void)vector;
#endif
    copy_words=swap_copy_words;
    words_differ=swap_differs_words;
}
// Host buffers of one native_scene call. The memory stays allocated for the
// next call of the thread; reset makes all of it free again.
class Scratch {
public:
    void reset() {
        if(total_>keep_bytes) {chunks_.clear();total_=0;}
        chunk_=0;used_=0;
    }
    // Memory without a defined content. It is valid until the next reset.
    void* take(std::size_t bytes) {
        bytes=(bytes+63)&~std::size_t(63);
        while(chunk_<chunks_.size() && chunks_[chunk_].size-used_<bytes) {++chunk_;used_=0;}
        if(chunk_==chunks_.size()) {
            const auto size=std::max(bytes,chunk_bytes);
            chunks_.push_back({std::unique_ptr<unsigned char[]>(new unsigned char[size]),size});
            total_+=size;
        }
        void* out=chunks_[chunk_].memory.get()+used_;
        used_+=bytes;
        return out;
    }
private:
    static constexpr std::size_t chunk_bytes=std::size_t(1)<<20,keep_bytes=std::size_t(16)<<20;
    struct Chunk{std::unique_ptr<unsigned char[]> memory;std::size_t size;};
    std::vector<Chunk> chunks_;
    std::size_t chunk_=0,used_=0,total_=0;
};
// An array in a Scratch.
template<class T> struct Array {
    T* values=nullptr;
    std::size_t length=0;
    T* data() const {return values;}
    std::size_t size() const {return length;}
};
template<class T> Array<T> read_array(Scratch& scratch,std::uint32_t address,std::size_t count) {
    static_assert(sizeof(T)%4==0);
    range(address,count*sizeof(T));
    Array<T> out{static_cast<T*>(scratch.take(count*sizeof(T))),count};
    copy_words(vm_base+address,reinterpret_cast<unsigned char*>(out.data()),count*sizeof(T));
    return out;
}
template<class T> Array<T> copy_array(Scratch& scratch,const Array<T>& source) {
    Array<T> out{static_cast<T*>(scratch.take(source.size()*sizeof(T))),source.size()};
    std::memcpy(out.data(),source.data(),source.size()*sizeof(T));
    return out;
}
struct Snapshot {
    std::uint32_t object=0,hierarchy=0,count=0;
    std::uint32_t local_ea=0,world_ea=0,parent_ea=0,root_ea=0,translation_ea=0;
    bool dirty=false,topology=false,expected_dirty=false,expected_topology=false,stale_roots=false;
    Array<Matrix4> local,before_world,expected_world;
    Array<std::uint32_t> parent,before_root,expected_root;
    Array<Float4> before_translation;
};
Snapshot capture(Scratch& scratch,std::uint32_t object) {
    Snapshot s;s.object=object;s.hierarchy=object+12;range(s.hierarchy,36);
    const auto h=s.hierarchy;
    s.count=vm_read32(h+8);
    if (s.count>4096) throw std::out_of_range("Native hierarchy probe node budget");
    s.local_ea=vm_read32(h+12);s.world_ea=vm_read32(h+16);
    s.root_ea=vm_read32(h+20);s.parent_ea=vm_read32(h+24);
    s.dirty=vm_read8(h+28)!=0;s.topology=vm_read8(h+29)!=0;
    s.translation_ea=vm_read32(h+32);
    s.local=read_array<Matrix4>(scratch,s.local_ea,s.count);
    s.before_world=read_array<Matrix4>(scratch,s.world_ea,s.count);
    s.parent=read_array<std::uint32_t>(scratch,s.parent_ea,s.count);
    s.before_root=read_array<std::uint32_t>(scratch,s.root_ea,s.count);
    s.before_translation=read_array<Float4>(scratch,s.translation_ea,s.count);
    s.expected_world=copy_array(scratch,s.before_world);s.expected_root=copy_array(scratch,s.before_root);
    motorstorm::game::WorldTransforms view{s.count,s.local.data(),s.expected_world.data(),s.parent.data(),
        s.expected_root.data(),s.dirty,s.topology};
    motorstorm::game::evaluate_world_transforms(view);
    s.stale_roots=view.stale_roots;s.expected_dirty=view.transforms_dirty;s.expected_topology=view.topology_dirty;
    return s;
}
template<class T> std::size_t different_words(const Array<T>& a,const Array<T>& b) {
    if(a.size()!=b.size()) throw std::logic_error("Native hierarchy output shape");
    std::size_t different=0;
    for(std::size_t i=0;i<a.size()*sizeof(T);i+=4)
        different+=std::memcmp(reinterpret_cast<const char*>(a.data())+i,
                              reinterpret_cast<const char*>(b.data())+i,4)!=0;
    return different;
}
template<class T> bool guest_array_differs(const Array<T>& expected,std::uint32_t address) {
    static_assert(sizeof(T)%4==0);
    const std::size_t bytes=expected.size()*sizeof(T);
    range(address,bytes);
    const auto* exp=reinterpret_cast<const unsigned char*>(expected.data());
    return words_differ(vm_base+address,exp,bytes);
}
template<class T> void native_commit_array(std::uint32_t address,const Array<T>& values) {
    static_assert(sizeof(T)%4==0);
    copy_words(reinterpret_cast<const unsigned char*>(values.data()),vm_base+address,values.size()*sizeof(T));
}
struct NativeWork {unsigned dirty=0;unsigned long long nodes=0;};
struct Guard{std::uint32_t object;unsigned char active,dirty,topology;};
struct Span{std::uint64_t first,last;bool write;};
// Each pending snapshot reads arrays in this workspace's scratch memory.
struct Workspace {
    Scratch scratch;
    std::vector<Guard> guards;
    std::vector<Snapshot> pending;
    std::vector<Span> spans;
    std::vector<std::uint64_t> order;
};
NativeWork native_scene(std::uint32_t list,Workspace& workspace,bool commit) {
    range(list,112);
    const auto first=vm_read32(list+20),end=vm_read32(list+92),table=vm_read32(list+96);
    if(first>=end)return {};
    if(end>262144)throw std::out_of_range("Native scene object budget");
    range(table,std::size_t(end)*4);
    auto& scratch=workspace.scratch;auto& guards=workspace.guards;auto& pending=workspace.pending;
    auto& spans=workspace.spans;auto& order=workspace.order;
    scratch.reset();guards.clear();pending.clear();spans.clear();order.clear();
    NativeWork work;
    for(auto i=first;i<end;++i) {
        const auto object=vm_read32(table+4*i);range(object,64);
        const auto active=vm_read8(object+60),dirty=vm_read8(object+40),topology=vm_read8(object+41);
        guards.push_back({object,active,dirty,topology});
        if(!active)continue;
        if(topology)throw std::runtime_error("Topology-dirty scene requires original reference coverage");
        if(!dirty)continue;
        pending.push_back(capture(scratch,object));
        work.nodes+=pending.back().count;++work.dirty;
    }
    auto span=[&](std::uint32_t address,std::size_t size,bool write){range(address,size);if(size)spans.push_back({address,address+std::uint64_t(size),write});};
    span(list,112,false);span(table,std::size_t(end)*4,false);
    for(const auto& g:guards) {
        if(g.active && g.dirty) {
            span(g.object,40,false);span(g.object+42,22,false);span(g.object+40,2,true);
        } else span(g.object,64,false);
    }
    for(const auto& h:pending) {
        span(h.world_ea,h.count*64ull,true);span(h.local_ea,h.count*64ull,false);
        span(h.parent_ea,h.count*4ull,false);span(h.root_ea,h.count*4ull,false);span(h.translation_ea,h.count*16ull,false);
    }
    // Sort by the start address: it is in the upper half of the key, the index of the span is in the lower half.
    for(std::size_t i=0;i<spans.size();++i)order.push_back(spans[i].first<<32|i);
    std::sort(order.begin(),order.end());
    std::uint64_t any_end=0,write_end=0;
    for(const auto key:order) {
        const auto& item=spans[std::uint32_t(key)];
        if(item.first<(item.write?any_end:write_end))throw std::runtime_error("Native scene buffer overlap");
        any_end=std::max(any_end,item.last);if(item.write)write_end=std::max(write_end,item.last);
    }
    // Complete all host work, then recheck ownership before any guest write.
    if(vm_read32(list+20)!=first||vm_read32(list+92)!=end||vm_read32(list+96)!=table)
        throw std::runtime_error("Native scene list ownership changed");
    for(unsigned i=0;i<guards.size();++i) {
        const auto& g=guards[i];
        if(vm_read32(table+4*(first+i))!=g.object||vm_read8(g.object+60)!=g.active||
           vm_read8(g.object+40)!=g.dirty||vm_read8(g.object+41)!=g.topology)
            throw std::runtime_error("Native scene object ownership changed");
    }
    for(const auto& h:pending) {
        if(vm_read32(h.hierarchy+8)!=h.count||vm_read32(h.hierarchy+12)!=h.local_ea||
           vm_read32(h.hierarchy+16)!=h.world_ea||vm_read32(h.hierarchy+20)!=h.root_ea||
           vm_read32(h.hierarchy+24)!=h.parent_ea||vm_read32(h.hierarchy+32)!=h.translation_ea)
            throw std::runtime_error("Native scene hierarchy ownership changed");
        if(guest_array_differs(h.local,h.local_ea)||
           guest_array_differs(h.parent,h.parent_ea)||
           guest_array_differs(h.before_world,h.world_ea)||
           guest_array_differs(h.before_root,h.root_ea)||
           guest_array_differs(h.before_translation,h.translation_ea))
            throw std::runtime_error("Native scene data ownership changed");
        if(!h.stale_roots && different_words(h.before_root,h.expected_root))
            throw std::logic_error("Native clean topology changed roots");
    }
    if(!commit)return work;
    for(const auto& h:pending) {
        native_commit_array(h.world_ea,h.expected_world);
        vm_base[h.hierarchy+28]=0;vm_base[h.hierarchy+29]=0;
    }
    std::atomic_thread_fence(std::memory_order_release);
    return work;
}
// MS_NATIVE_HIERARCHY=shadow: the original has run. Its worlds and flags must be the native ones.
void compare_with_original(const Workspace& work) {
    static thread_local unsigned long long hierarchies=0,stale=0,different=0,moved=0;
    for(const auto& h:work.pending) {
        ++hierarchies;stale+=h.stale_roots;
        std::size_t words=0,first=0;
        for(std::size_t i=0;i<h.count*sizeof(Matrix4)/4;++i) {
            std::uint32_t host;std::memcpy(&host,reinterpret_cast<const unsigned char*>(h.expected_world.data())+4*i,4);
            if(vm_read32(h.world_ea+4*std::uint32_t(i))!=host && !words++)first=i;
        }
        const bool flags=vm_read8(h.hierarchy+28)!=h.expected_dirty||vm_read8(h.hierarchy+29)!=h.expected_topology;
        // Another thread can write a pose between the native read and the job.
        if((words||flags) && guest_array_differs(h.local,h.local_ea)) {++moved;continue;}
        if((words||flags) && (++different<=32 || different%256==0)) {
            std::uint32_t host=0;if(words)std::memcpy(&host,reinterpret_cast<const unsigned char*>(h.expected_world.data())+4*first,4);
            std::fprintf(stderr,"[native-world] SHADOW difference=%llu hierarchy=%08X nodes=%u stale_roots=%u words=%zu first=%zu native=%08X original=%08X flags=%u\n",
                different,h.hierarchy,h.count,unsigned(h.stale_roots),words,first,host,words?vm_read32(h.world_ea+4*std::uint32_t(first)):0u,unsigned(flags));
        }
        if(hierarchies%4096==0)
            std::fprintf(stderr,"[native-world] SHADOW hierarchies=%llu stale_roots=%llu different=%llu inputs_moved=%llu\n",hierarchies,stale,different,moved);
    }
}
}

#ifdef MOTORSTORM_SCENE_FIXTURE
void motorstorm_scene_fixture_swap_copy(const unsigned char* source,unsigned char* target,std::size_t bytes) {
    copy_words(source,target,bytes);
}
bool motorstorm_scene_fixture_swap_differs(const unsigned char* guest,const unsigned char* host,std::size_t bytes) {
    return words_differ(guest,host,bytes);
}
void motorstorm_scene_fixture_select(bool avx2) {
    select_word_functions(avx2);
}
#endif

void motorstorm_scene_evaluate(ppu_context* ctx) {
    State* runtime_state=nullptr;
    bool original_started=false;
    try {
        auto& runtime=state();runtime_state=&runtime;
        if(runtime.enabled && runtime.host_supported) {
            if(vm_read8(vm_read32(ctx->gpr[2]+0x4A40))) {
                const auto list=static_cast<std::uint32_t>(ctx->gpr[3]);
                if(runtime.shadow) {
                    // A nested guest call must not reset the outer comparison's arrays.
                    Workspace shadow;
                    native_scene(list,shadow,false);
                    original_started=true;
                    game_original_scene_list_evaluate(ctx);
                    compare_with_original(shadow);
                    return;
                }
                const auto begin=std::chrono::steady_clock::now();
                static thread_local Workspace workspace;
                const auto work=native_scene(list,workspace,true);
                const auto ns=std::chrono::duration_cast<std::chrono::nanoseconds>(std::chrono::steady_clock::now()-begin).count();
                const auto calls=++runtime.native_calls;
                runtime.native_nodes+=work.nodes;runtime.native_ns+=ns;
                if(calls<=16 || calls%256==0) {
                    std::fprintf(stderr,"[native-world] completed=%llu dirty=%u nodes=%llu total_nodes=%llu total_ns=%llu cpu_original=%llu fallbacks=%llu\n",calls,work.dirty,work.nodes,runtime.native_nodes.load(),runtime.native_ns.load(),runtime.original_cpu.load(),runtime.fallbacks.load());
                    std::fflush(stderr);
                }
                return;
            }
            ++runtime.original_cpu;
        }
    } catch(const std::exception& error) {
        // Never submit the original twice if it or the comparison fails.
        if(original_started)throw;
        // The first 16 and then each 256th: a list can fall back in each frame.
        const auto fallbacks=runtime_state?++runtime_state->fallbacks:1;
        if(fallbacks<=16 || fallbacks%256==0) {
            std::fprintf(stderr,"[native-world] ORIGINAL fallback=%llu list=%08X: %s\n",fallbacks,static_cast<unsigned>(ctx->gpr[3]),error.what());
            std::fflush(stderr);
        }
    }
    // All fallible preparation precedes commits; the retained original owns
    // unsupported work, including its jobs and completion synchronization.
    game_original_scene_list_evaluate(ctx);
}
