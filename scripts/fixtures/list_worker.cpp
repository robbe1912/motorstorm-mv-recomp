/* An authored game for scripts/check_list_worker.py: four frames with object
 * lists, occlusion volumes, stores of the main thread and a reader of the
 * command words. The lifted code comes from list_worker_unit.cpp, through
 * scripts/gen_list_worker.py. The output has one line per draw with the state
 * that the reader had then, so it must not depend on MS_LIST_WORKER. */
#include "ppu_recomp.h"
#include <atomic>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <map>
#include <mutex>
#include <new>
#include <string>
#include <thread>
#include <vector>
#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#else
#include <sys/mman.h>
#include <unistd.h>
#endif

extern "C" uint8_t* vm_base;
uint8_t* vm_base;
extern "C" PPU_THREAD_LOCAL void (*g_trampoline_fn)(void*);
PPU_THREAD_LOCAL void (*g_trampoline_fn)(void*);
PPU_THREAD_LOCAL ppu_context* g_active_ctx;
volatile unsigned char vm_read_sync_pages[1u << 20];
volatile uint32_t vm_read_sync_any;
void motorstorm_shadow_objects(ppu_context*);
void motorstorm_world_objects(ppu_context*);
void motorstorm_occlusion_render(ppu_context*);
void func_007C0000(ppu_context*); /* sets one parameter of a technique, guarded */
void list_worker_join();
void list_worker_share(uint32_t page);
extern "C" uint32_t list_worker_seen[1u << 20];
void list_worker_frame_start();

namespace {
constexpr uint32_t kSystem = 0x408C3000u, kCommands = 0x10276F24u, kBuffer = 0x20000000u, kIo = 0x0A000000u;
constexpr uint32_t kOcclusion = 0x101A9260u, kOcclusionManager = 0x101A9864u, kStack = 0x0FEFF000u, kArena = 0x70000000u;
constexpr uint32_t kScene = 0x30000000u, kTechniques = 0x31000000u, kLate = 0x32000000u;
uint32_t bufferOffset = 0x01000000u; /* IO offset of kBuffer */
std::atomic<uint32_t> get{0}, put{0}, kicks{0}, steps{0};
std::atomic<bool> submitted{false};
std::thread::id mainThread;
std::string draws;
const bool counts = getenv("FIXTURE_COUNT") != nullptr;

void store(uint32_t ea, uint32_t v) { v = __builtin_bswap32(v); memcpy(vm_base + ea, &v, 4); }
uint32_t load(uint32_t ea) { uint32_t v; memcpy(&v, vm_base + ea, 4); return __builtin_bswap32(v); }
uint32_t address(uint32_t offset) { return offset >= kIo ? offset - kIo + kArena : offset - bufferOffset + kBuffer; }
void commit(uint32_t ea, uint32_t bytes) {
#ifdef _WIN32
    if (!VirtualAlloc(vm_base + ea, bytes, MEM_COMMIT, PAGE_READWRITE)) abort();
#else
    (void)ea; (void)bytes;
#endif
}

/* The reader: it follows the jumps, keeps the registers and notes each draw. The
 * main thread moves `put` after each list, as the title submits parts of a frame
 * early, so the reader often stands at a buffer that is not ready. */
void read_commands(uint32_t from) {
    /* Never destroyed: with FIXTURE_EXIT the process ends while this thread still reads. */
    static std::map<uint32_t, uint32_t>& registers = *new std::map<uint32_t, uint32_t>;
    uint32_t at = from, last = 0;
    std::chrono::steady_clock::time_point moved = std::chrono::steady_clock::now();
    for (;;) {
        if (at != last) { last = at; moved = std::chrono::steady_clock::now(); }
        else if (std::chrono::steady_clock::now() - moved > std::chrono::seconds(6)) {
            fprintf(stderr, "[fixture] the reader stands at %08X\n", at);
            fflush(stderr);
            std::_Exit(3);
        }
        get.store(at);
        std::atomic_thread_fence(std::memory_order_seq_cst);
        if (at == put.load()) {
            if (submitted.load() && at == put.load()) return;
            std::this_thread::yield();
            continue;
        }
        uint32_t word = load(address(at));
        if ((word & 0xE0000000u) == 0x20000000u) {
            const uint32_t to = word & 0x1FFFFFFFu;
            if (to == at) std::this_thread::yield();
            at = to;
            continue;
        }
        if (!word) { at += 4; continue; }
        const uint32_t count = word >> 18 & 0x7FFu, method = word & 0x3FFFCu;
        for (uint32_t i = 0; i < count; i++) registers[method + 4 * i] = load(address(at + 4 + 4 * i));
        at += 4 + 4 * count;
        if (method == 0x1814u) {
            char text[32];
            for (const auto& entry : registers) { snprintf(text, sizeof text, " %X=%X", entry.first, entry.second); draws += text; }
            draws += '\n';
        }
    }
}

void call(void (*function)(ppu_context*), ppu_context c) {
    ppu_context* const active = g_active_ctx;
    function(&c);
    while (g_trampoline_fn) { void (*f)(void*) = g_trampoline_fn; g_trampoline_fn = nullptr; f(&c); }
    if (g_active_ctx != active && g_active_ctx != &c) {
        fprintf(stderr, "[fixture] the registers of a call that is over are still the active ones\n");
        exit(1);
    }
    g_active_ctx = active;
}
ppu_context context(uint32_t object, uint32_t executor = 0) {
    ppu_context c{};
    c.gpr[1] = kStack;
    c.gpr[3] = object;
    c.gpr[4] = executor;
    return c;
}
void emit(uint32_t method, uint32_t value) {
    const uint32_t at = load(kCommands + 8);
    store(at, 0x40000u | method);
    store(at + 4, value);
    store(kCommands + 8, at + 8);
}
void stencil(uint32_t mode) {
    if (load(kSystem + 0x398) == mode) return;
    store(kSystem + 0x398, mode);
    emit(0x1348, mode);
}
/* A surface of the RSX: its pages have a mark, and the renderer writes the pixel
 * into the guest memory only when a load asks for it. */
struct Surface { uint32_t begin, at, pixel; };
std::vector<Surface> pending;
std::mutex pendingLock;
void mark(uint32_t begin) {
    vm_read_sync_pages[begin >> 12] = 1;
    vm_read_sync_any = 1;
}
void surface(uint32_t begin, uint32_t at, uint32_t pixel) {
    std::lock_guard<std::mutex> guard(pendingLock);
    mark(begin);
    pending.push_back({begin, at, pixel});
}
/* The visibility jobs: one queue, whose counters start again in each frame. A job
 * gives the number of the objects of a list when it ends. */
constexpr uint32_t kThread = 0x800u, kQueue = 0x301E0000u, kOwner = 0x301E0040u;
uint32_t jobs = 0;
std::atomic<uint32_t> ended{0};
std::vector<std::thread> workers;
void half(uint32_t ea, uint32_t v) { vm_base[ea] = static_cast<uint8_t>(v >> 8); vm_base[ea + 1] = static_cast<uint8_t>(v); }
void counters(uint32_t v, uint32_t lanes) {
    half(kOwner + 18, v);
    for (uint32_t lane = 0; lane < lanes; lane++) half(kOwner + 20 + 2 * lane, v);
}
void visibility(uint32_t scene, uint32_t objects, unsigned micros) {
    const uint32_t thread = scene + kThread, list = scene + 0x200u, marker = ++jobs;
    store(list + 0x10, 0); /* nobody may use it before the job ends */
    store(kQueue + 4, kOwner);
    half(thread + 0x38, marker);
    store(thread + 0x3C, kQueue);
    store(thread + 0x20, 1);
    workers.emplace_back([=] {
        while (ended.load() != marker - 1) std::this_thread::yield();
        std::this_thread::sleep_for(std::chrono::microseconds(micros / 2));
        counters(marker, 5); /* the last lane still works */
        std::this_thread::sleep_for(std::chrono::microseconds(micros / 2));
        store(list + 0x10, objects);
        std::atomic_thread_fence(std::memory_order_seq_cst);
        counters(marker, 6);
        ended.store(marker);
    });
}
/* evo::kernel::frameStart: all jobs have ended, and the counters start again. */
std::atomic<bool> starting{false}; /* the copies that fixture_hold holds go on */
void frame_start() {
    starting.store(true);
    list_worker_frame_start();
    starting.store(false);
    for (std::thread& worker : workers) worker.join();
    workers.clear();
    counters(0, 6);
    jobs = 0;
    ended.store(0);
}
/* One scene object list: technique, stream, cull face, volume, kind, late page. */
struct Object { uint32_t technique, stream, cull, volume, kind, late; };
uint32_t scene(uint32_t number, const std::vector<Object>& objects) {
    const uint32_t at = kScene + number * 0x4000u, visible = at + 0x100u, list = at + 0x200u;
    store(at + 4, kSystem);
    store(at + 0x58, visible);
    store(visible, at + kThread);
    store(visible + 0x28, list);
    store(list + 0x10, static_cast<uint32_t>(objects.size()));
    store(list + 0x18, 0);
    for (uint32_t i = 0; i < objects.size(); i++) {
        const uint32_t object = at + 0x1000u + i * 0x20u;
        store(list + 0x20 + 4 * i, object);
        store(object, kTechniques + objects[i].technique * 0x1000u);
        store(object + 4, objects[i].stream);
        store(object + 8, objects[i].cull);
        store(object + 12, objects[i].volume);
        store(object + 16, objects[i].kind);
        store(object + 20, objects[i].late);
    }
    return at;
}
/* The main thread changes a parameter of a technique. The next draw has to bind it again. */
void parameter(uint32_t technique, uint32_t value) {
    ppu_context c = context(kTechniques + technique * 0x1000u);
    if (load(kSystem + 0x24) == static_cast<uint32_t>(c.gpr[3])) {
        call(func_007BC87C, c);
        store(kSystem + 0x24, 0);
    }
    c.gpr[4] = value;
    call(func_007C0000, c);
}
} // namespace

extern "C" void vm_read_sync_dispatch(uint32_t ea, uint32_t bytes) {
    std::lock_guard<std::mutex> guard(pendingLock);
    for (size_t i = pending.size(); i-- > 0;) {
        if (ea >= pending[i].begin + 0x1000u || ea + bytes <= pending[i].begin) continue;
        store(pending[i].at, pending[i].pixel);
        pending.erase(pending.begin() + static_cast<std::ptrdiff_t>(i));
    }
}
extern "C" int32_t cellGcmMapMainMemory(uint32_t ea, uint32_t size, uint32_t* offset) {
    if (ea != kArena || getenv("FIXTURE_NO_IO")) return -1;
    commit(ea, size);
    store(static_cast<uint32_t>(reinterpret_cast<uintptr_t>(offset)), kIo);
    return 0;
}
extern "C" int32_t cellGcmAddressToOffset(uint32_t ea, uint32_t* offset) {
    store(static_cast<uint32_t>(reinterpret_cast<uintptr_t>(offset)), ea - kBuffer + bufferOffset);
    return 0;
}
extern "C" void cellGcm_put_kick(void) { kicks++; }
extern "C" uint32_t cellGcm_fifo_get(void) { return get.load(); }

/* An object of kind 1 holds the copy on a helper thread until the main thread
 * has made its next stores, so the check does not depend on the timing. */
void fixture_hold(void) {
    static const bool waits = [] { const char* mode = getenv("MS_LIST_WORKER"); return mode && *mode > '2'; }();
    if (!waits || std::this_thread::get_id() == mainThread) return;
    const auto end = std::chrono::steady_clock::now() + std::chrono::seconds(5);
    while (!(steps.load() & 1u) && !starting.load() && std::chrono::steady_clock::now() < end) std::this_thread::yield();
}
/* An object of kind 4: a copy on a helper thread runs out of memory, or the process ends while it runs. */
std::atomic<int> inside{0};
void fixture_error(void) {
    static const bool ends = getenv("FIXTURE_EXIT") != nullptr;
    if (ends && std::this_thread::get_id() != mainThread) {
        inside++;
        std::this_thread::sleep_for(std::chrono::milliseconds(150));
        inside--;
    }
    if (getenv("FIXTURE_ERROR") && std::this_thread::get_id() != mainThread) throw std::bad_alloc();
}
/* PVSPPUThread::Wait on the main thread. */
void fixture_wait(uint32_t thread) {
    if (std::this_thread::get_id() != mainThread) { fprintf(stderr, "[fixture] a helper waits as the game\n"); std::_Exit(4); }
    const uint32_t marker = static_cast<uint32_t>(vm_base[thread + 0x38]) << 8 | vm_base[thread + 0x39];
    for (uint32_t lane = 0; lane < 6; lane++)
        while ((static_cast<uint32_t>(vm_base[kOwner + 20 + 2 * lane]) << 8 | vm_base[kOwner + 21 + 2 * lane]) < marker) std::this_thread::yield();
    std::atomic_thread_fence(std::memory_order_seq_cst);
}
/* An object of kind 3 draws another value in each call: mode 1 must report it. */
uint32_t fixture_count(void) { static uint32_t n = 0; return ++n; }

/* The address space of this process, in GB. */
unsigned reserved() {
    unsigned long long bytes = 0;
#ifdef _WIN32
    MEMORY_BASIC_INFORMATION region;
    for (const char* at = nullptr; VirtualQuery(at, &region, sizeof region); at = static_cast<const char*>(region.BaseAddress) + region.RegionSize)
        if (region.State != MEM_FREE) bytes += region.RegionSize;
#else
    if (std::FILE* file = std::fopen("/proc/self/statm", "r")) {
        if (std::fscanf(file, "%llu", &bytes) != 1) bytes = ~0ull;
        std::fclose(file);
        bytes *= static_cast<unsigned long long>(sysconf(_SC_PAGESIZE));
    }
#endif
    return static_cast<unsigned>(bytes >> 30);
}

int main() {
#ifdef _WIN32
    vm_base = static_cast<uint8_t*>(VirtualAlloc(nullptr, 0x100010000ull, MEM_RESERVE, PAGE_READWRITE));
#else
    vm_base = static_cast<uint8_t*>(mmap(nullptr, 0x100010000ull, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS | MAP_NORESERVE, -1, 0));
#endif
    mainThread = std::this_thread::get_id();
    if (getenv("FIXTURE_EXIT")) std::atexit([] { /* the first one to be registered is the last one to run */
        const bool busy = inside.load() != 0;
        std::this_thread::sleep_for(std::chrono::milliseconds(300));
        fprintf(stderr, busy || inside.load() ? "[fixture] the process ends in the middle of a copy\n" : "[fixture] the helpers are at rest\n");
        fflush(stderr);
        std::_Exit(busy || inside.load() ? 6 : 0);
    });
    commit(0x0FE00000u, 0x400000u);
    commit(0x10276000u, 0x1000u);
    commit(kSystem & ~0xFFFFu, 0x20000u);
    commit(kBuffer, 0x400000u);
    commit(kScene, 0x200000u);
    commit(kTechniques, 0x40000u);
    commit(kLate, 0x40000u);
    for (uint32_t t = 0; t < 8; t++)
        for (uint32_t p = 0; p < 4; p++) store(kTechniques + t * 0x1000u + 0x10 + 4 * p, 0x100u * t + p);
    store(kSystem + 0x360, 0x404);
    store(kOcclusionManager, kOcclusion);
    for (uint32_t frame = 0; frame < 4; frame++) {
        /* The command words of a frame start behind those of the frame before it. */
        const uint32_t begin = kBuffer + frame * 0x40000u;
        store(kCommands, begin);
        store(kCommands + 4, begin + 0x3F000u);
        store(kCommands + 8, begin);
        put.store(begin - kBuffer + bufferOffset);
        submitted.store(false);
        std::thread reader(read_commands, begin - kBuffer + bufferOffset);
        const uint32_t executor = kScene + 0x1F0000u;
        store(executor + 8, kSystem);
        uint32_t number = 0;
        auto start = [&](void (*function)(ppu_context*), const std::vector<Object>& objects) {
            call(function, context(scene(number++, objects)));
            put.store(load(kCommands + 8) - kBuffer + bufferOffset);
        };
        steps.store(0);
        emit(0x1800, frame);
        stencil(1);
        /* Kind 1 waits, so its techniques are read after the stores below. */
        start(motorstorm_shadow_objects, {{1, 5, 0x404, 1, 1, 0}, {2, 5, 0x405, 0, 0, 0}, {2, 6, 0x405, 1, 0, 0}});
        parameter(1, 0xA000u + frame);
        parameter(2, 0xB000u + frame);
        emit(0x1804, 7 + frame);
        /* A list below the smallest size, then one with the technique and the stream of the list before. */
        start(motorstorm_world_objects, {{2, 6, 0x404, 1, 0, 0}});
        start(motorstorm_world_objects, {{2, 6, 0x404, 0, 0, 0}, {3, 6, 0x404, 1, 0, 0}});
        /* The game itself registers a volume between two lists. */
        const uint32_t have = load(kOcclusion + 0x5A4);
        for (uint32_t w = 0; w < 3; w++) store(kOcclusion + 4 + 12 * have + 4 * w, 0x7770u * (w + 1) + frame);
        store(kOcclusion + 0x5A4, have + 1);
        start(motorstorm_shadow_objects, {{4, 7, 0x405, 1, 0, 0}, {4, 7, 0x404, 1, 0, 0}});
        steps.fetch_add(1); /* before the volumes: the check of mode 4 waits for the lists here */
        /* A guarded store of another thread is none of the lists' business. */
        list_worker_seen[0x4444u] = 0xABCDu;
        std::thread([] { list_worker_share(0x4444u); }).join();
        if (list_worker_seen[0x4444u] != 0xABCDu) { fprintf(stderr, "[fixture] another thread shares a page\n"); return 7; }
        call(motorstorm_occlusion_render, context(0, executor));
        stencil(1);
        parameter(3, 0xC000u + frame);
        parameter(4, 0xD000u + frame);
        /* A new page per frame: the copy uses it first after the store of the main thread. */
        steps.store(0);
        const uint32_t late = kLate + (frame + 1) * 0x1000u;
        store(late + 0x10, 0x1000u + frame);
        if (frame > 1) surface(late, late + 0x10, 0x5000u + frame);
        start(motorstorm_world_objects, {{5, 1, 0x404, 1, 1, late}, {5, 1, 0x404, 0, 0, 0}});
        {
            ppu_context c = context(late);
            c.gpr[4] = 0x2000u + frame;
            call(func_007C0000, c);
        }
        steps.fetch_add(1);
        /* Pages that hold a surface. `film` gets its mark after its first use, `fresh` before it.
         * The load from `edge` starts on a page without a mark and ends on one with it. */
        const uint32_t film = kLate + 0x8000u, fresh = kLate + 0x10000u + frame * 0x2000u, edge = kLate + 0x20FEEu + frame * 0x4000u;
        steps.store(0);
        if (!frame) store(film + 0x10, 0x3000u);
        else surface(film, film + 0x10, 0x6000u + frame);
        surface(fresh, fresh + 0x10, 0x7000u + frame);
        surface(edge + 0x12, edge + 0x12, 0x99990000u + frame);
        start(motorstorm_world_objects, {{5, 1, 0x404, 0, 1, film}, {5, 1, 0x404, 0, 0, fresh}, {5, 1, 0x404, 0, 0, edge}});
        mark(film);
        if (frame == 2) {
            ppu_context c = context(film);
            c.gpr[4] = 0x4000u + frame;
            call(func_007C0000, c);
        }
        steps.fetch_add(1);
        /* A function outside of the set: the main thread runs this list. */
        start(motorstorm_world_objects, {{6, 1, 0x405, 1, 0, 0}, {6, 2, 0x404, 1, 2, 0}});
        call(motorstorm_occlusion_render, context(0, executor));
        if (counts) start(motorstorm_world_objects, {{7, 1, 0x404, 0, 3, 0}, {7, 1, 0x404, 0, 0, 0}});
        /* Lists whose visibility job still runs, one of them again in the next frame without
         * a new job. Every second time a frame also starts before the lists are submitted. */
        {
            const std::vector<Object> some = {{1, 7, 0x404, 1, 0, 0}, {2, 7, 0x405, 0, 0, 0}, {3, 7, 0x404, 0, 0, 0}};
            const auto draw = [&](uint32_t at) { call(motorstorm_world_objects, context(at)); put.store(load(kCommands + 8) - kBuffer + bufferOffset); };
            const uint32_t a = scene(number++, some), b = scene(number++, some), c = scene(number++, some);
            visibility(a, 3, 300);
            visibility(b, 2, 0);
            visibility(c, 3, 2000);
            draw(a);
            draw(b);
            draw(c);
            list_worker_join();
            frame_start();
            draw(c); /* the next frame draws it again without a new job */
            if (frame & 1u) {
                const uint32_t d = scene(number++, some);
                steps.store(0);
                start(motorstorm_world_objects, {{4, 8, 0x404, 0, 1, 0}, {4, 8, 0x404, 0, 0, 0}}); /* the helpers are busy */
                start(motorstorm_world_objects, {{5, 8, 0x404, 0, 1, 0}, {5, 8, 0x404, 0, 0, 0}});
                visibility(d, 3, 100);
                draw(d);
                frame_start(); /* a frame that was not submitted */
                steps.fetch_add(1);
                draw(d);       /* again, without a new job */
                draw(a);
            }
        }
        /* The end of a race. The game gives the table of the volumes up, draws the world once more, and makes a new
         * table behind the lists. What the old table had and what these lists registered is gone with it.
         * Round 0: the old table is empty. Round 1: it is not. Round 2: it goes and comes back behind the lists. */
        call(motorstorm_occlusion_render, context(0, executor));
        stencil(1);
        for (uint32_t round = 0; round < 3; round++) {
            const auto volume = [&](uint32_t word) {
                const uint32_t at = load(kOcclusion + 0x5A4);
                for (uint32_t w = 0; w < 3; w++) store(kOcclusion + 4 + 12 * at + 4 * w, word + w);
                store(kOcclusion + 0x5A4, at + 1);
            };
            if (round) for (uint32_t i = 0; i < 3; i++) volume(0x1110u * (i + 1) + frame);
            if (round < 2) store(kOcclusionManager, 0);
            start(motorstorm_world_objects, {{1, 3, 0x404, 1, 0, 0}, {2, 3, 0x404, 1, 0, 0}});
            start(motorstorm_shadow_objects, {{3, 3, 0x404, 1, 0, 0}, {4, 3, 0x405, 0, 0, 0}});
            store(kOcclusion + 0x5A4, 0);
            store(kOcclusionManager, kOcclusion);
            volume(0x6660u + frame);
            start(motorstorm_world_objects, {{5, 3, 0x404, 1, 0, 0}, {5, 3, 0x404, 0, 0, 0}});
            call(motorstorm_occlusion_render, context(0, executor));
            stencil(1);
        }
        /* Every second frame has more lists than places. */
        for (uint32_t i = 0; i < (frame & 1u ? 70u : 3u); i++) start(motorstorm_world_objects, {{i & 7u, i + 1, 0x404, i % 9 == 0, i ? 0u : 4u, 0}, {i & 3u, i + 1, 0x405, 0, 0, 0}});
        if (frame == 1 && getenv("FIXTURE_EXIT")) {
            for (int i = 0; i < 300 && !inside.load(); i++) std::this_thread::sleep_for(std::chrono::milliseconds(1));
            for (std::thread& worker : workers) worker.join();
            workers.clear();
            std::exit(inside.load() ? 0 : 8);
        }
        emit(0x1808, frame);
        call(motorstorm_occlusion_render, context(0, executor));
        list_worker_join();
        frame_start();
        put.store(load(kCommands + 8) - kBuffer + bufferOffset);
        submitted.store(true);
        reader.join();
        draws += "volumes left " + std::to_string(load(kOcclusion + 0x5A4)) + "\n";
    }
    fputs(draws.c_str(), stdout);
    fflush(stdout);
    fprintf(stderr, "[fixture] kicks=%u\n", kicks.load());
    if (getenv("FIXTURE_NO_IO")) fprintf(stderr, "[fixture] %s\n", reserved() < 64u ? "the address space is free again" : "the copies keep their address space");
    fflush(stderr);
    std::_Exit(0); /* the helper threads wait for work */
}
